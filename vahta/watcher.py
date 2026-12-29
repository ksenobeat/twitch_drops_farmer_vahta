"""Выбор канала и эмуляция просмотра.

Плейлист HLS опрашивается каждые 20 секунд, сегменты проверяются через HEAD.
Видео не скачивается. Минуты подтверждаются только ответами Twitch.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from time import monotonic

from . import constants as c
from . import drops as dr
from .api import Twitch, TwitchError
from .messages import Message, english
from .store import Store
from .playback import Playback

log = logging.getLogger("vahta")

# Чем кончился просмотр канала
CLAIMED, STALLED, OVER = "claimed", "stalled", "over"
# счётчик стоял: канал тот же, а минуты не капают — стоит попробовать другой
STALE = "stale"
# чем кончился заход по игре целиком
NO_CHANNEL, NOTHING = "no-channel", "nothing"
# ломоть времени вышел: пусть автопилот решит заново, кому теперь окно
SLICE = "slice"

# Сколько держать одну игру, прежде чем отдать решение автопилоту. Раньше
# обходчик не отдавал его вовсе, пока по игре был живой канал, — и в ночь
# на 30 июля Arena Breakout с дедлайном 18 августа продержала окно семь часов,
# пока сгорали кампании, кончавшиеся в тот же день.
#
# Двадцать минут, потому что платим мы не временем, а запросами: переключение
# теряет только недосчитанную минуту, что была в полёте (накопленное живёт
# на стороне Twitch), и теряет её лишь когда цель правда меняется. Если наверху
# очереди всё та же игра, мы просто продолжаем.
SLICE_MINUTES = 20

# Сколько раз подряд терпеть «время досмотрено, а дроп не отдали» и на сколько
# откладывать такую кампанию. Пара минут — это нормальная задержка инвентаря
# Twitch; дальше начинается то, что чинить нам нечем, и час ожидания дешевле,
# чем час просмотра впустую: слот тем временем достаётся другой кампании.
STALL_LIMIT = 3
STALL_HOLD_MINUTES = 60

# Сколько тиков подряд терпеть стоящий счётчик при живом и здоровом стриме.
# Twitch засчитывает минуту в минуту, но одиночные пропуски бывают, поэтому
# не один и не два. Ушедший стример, сменённая игра и перезапущенный эфир сюда
# не относятся — они видны сразу, потому что состояние стрима переспрашивается
# каждый круг; здесь остаётся только «стрим идёт, а Twitch не считает».
STALE_LIMIT = 5

# Сколько кругов ждать, пока Twitch переведёт дроп-сессию на наш канал.
# Сессия у аккаунта одна (см. `current_progress`), и после смены канала она
# ещё минуту-другую показывает прежний — это норма, а не беда.
#
# Ноль терпения обходился дорого: в ночь на 31 июля «Вахта» уходила с канала
# через секунду после захода, потому что спрашивала сессию сразу после первого
# пинга, когда открыться она ещё не успела. В логе это 239 заходов на каналы
# за двадцать часов и 193 сессии, не давшие ни одной засчитанной минуты.
ADOPT_LIMIT = 3

# При неполном ответе Twitch даём шанс другому каналу, но не занимаем
# очередь всей сотней из каталога, если минуты так и не пошли.
MAX_UNCONFIRMED = 2


@dataclass
class Channel:
    id: str
    login: str
    display_name: str
    viewers: int = 0
    unconfirmed: bool = field(default=False, compare=False)


@dataclass
class Stream:
    channel: Channel
    broadcast_id: str
    game: str
    game_id: str


async def game_slug(tw: Twitch, game: str) -> str:
    data = await tw.gql(c.slug_redirect(game))
    node = data.get("game")
    if not node:
        raise LookupError(Message("watcher.unknown_game", game=game))
    return node["slug"]


async def live_channels(tw: Twitch, slug: str, limit: int = 30) -> list[Channel]:
    """Живые каналы по игре, в порядке выдачи каталога."""
    data = await tw.gql(c.game_directory(slug, limit))
    edges = ((data.get("game") or {}).get("streams") or {}).get("edges") or []
    result = []
    for edge in edges:
        node = edge.get("node") or {}
        caster = node.get("broadcaster") or {}
        if not caster.get("login"):
            continue
        result.append(
            Channel(
                id=str(caster["id"]),
                login=caster["login"],
                display_name=caster.get("displayName") or caster["login"],
                viewers=node.get("viewersCount") or 0,
            )
        )
    return result


# Сколько каналов из списка кампании проверять поодиночке — и это запасной
# путь, а не основной: список бывает на 744 канала, и спрашивать про каждый
# «ты в эфире?» ради ответа «нет» — то самое, чего делать не надо.
MAX_ALLOWED_PROBES = 25

# Сколько живых каналов брать из каталога игры. Сотня, а не тридцать: этим же
# списком теперь ищутся каналы кампаний со списком, и чем он длиннее, тем реже
# приходится опрашивать логины поодиночке.
DIRECTORY_LIMIT = 100


async def channel_campaigns(tw: Twitch, channel: Channel) -> set[str] | None:
    """id кампаний, по которым на этом канале сейчас капает."""
    data = await tw.gql(c.available_drops(channel.id))
    node = data.get("channel")
    if not isinstance(node, dict) or "viewerDropCampaigns" not in node:
        raise TwitchError(Message("watcher.check_failed"))
    campaigns = node["viewerDropCampaigns"]
    if campaigns is None:
        return None  # unavailable check, not an authoritative empty list
    return {item["id"] for item in campaigns if item.get("id")}


async def pick_channel(
    tw: Twitch, slug: str, campaigns: list[dr.Campaign], avoid: set[str] = frozenset(),
    *, prefer_session: bool = False,
) -> tuple[Channel, dr.Campaign] | None:
    """Выбрать канал и кампанию. Неполный список требует проверки просмотром.

    Из доступного берём кампанию, которая кончается раньше — она рискует
    больше остальных. `avoid` — логины, на которых счёт только что стоял:
    выдача каталога стабильна, и без этого мы возвращались бы на тот же канал
    круг за кругом.
    """
    if not campaigns:
        return None
    game = campaigns[0].game
    skip = {login.casefold() for login in avoid}

    # Каталог спрашивается один раз и служит обоим случаям. Раньше кампании
    # со списком разбирались до него — по одному запросу на логин, — и когда
    # из списка не было в эфире никого, это стоило двадцати пяти запросов
    # ради ответа «нет». В ночном логе такое случалось 210 раз.
    live = await live_channels(tw, slug, DIRECTORY_LIMIT)
    listed = [ch for ch in live if ch.login.casefold() not in skip]

    # Канал из списка кампании, который прямо сейчас в эфире по этой игре.
    # Спрашивать про него `available_drops` незачем: список — это и есть
    # разрешение, а каталог уже сказал, что канал живой и в нужной категории.
    for camp in campaigns:
        if not camp.allowed_channels:
            continue
        allowed = {login.casefold() for login in camp.allowed_channels}
        for channel in listed:
            if channel.login.casefold() in allowed:
                return channel, camp

    # Кампании без списка: тут канал разрешён любой, но капает не на каждом —
    # по замеру 31 июля дропсы шли на 8–10 каналов из первых десяти выдачи.
    # Один запрос на кандидата дешевле трёх минут просмотра впустую, поэтому
    # проверка остаётся; обычно она же и последняя — первый кандидат подходит.
    partial: list[Channel] = []
    open_campaigns = [item for item in campaigns if not item.allowed_channels]
    open_campaigns.sort(key=lambda item: item.ends_at or dr.FAR_FUTURE)
    if open_campaigns:
        for channel in listed:
            available = await channel_campaigns(tw, channel)
            if available is None:
                # Directory is filtered by DROPS_ENABLED and this game's slug.
                # Only unrestricted campaigns qualify; _watch_channel verifies
                # the actual channel/drop session and abandons stalled streams.
                log.warning("Twitch did not list campaigns for %s. Checking the Drops catalog.", channel.login)
                return channel, open_campaigns[0]
            for camp in open_campaigns:
                if camp.id in available:
                    return channel, camp
            if available:
                # На Winter Drops Twitch показывал только кампанию за подписки,
                # хотя минуты обычной кампании в инвентаре росли. Пустой список
                # по-прежнему означает, что дропсов на канале нет.
                partial.append(channel)

    # Каталог показывает не всех: канал из списка кампании бывает мелким
    # и в выдачу не попадает. Тогда — и только тогда — спрашиваем поодиночке
    allowed_probe = None
    for camp in campaigns:
        for login in camp.allowed_channels[:MAX_ALLOWED_PROBES]:
            if login.casefold() in skip:
                continue
            stream = await stream_of(tw, login)
            if stream is None or stream.game_id != camp.game_id:
                continue
            available = await channel_campaigns(tw, stream.channel)
            if available is not None and camp.id in available:
                return stream.channel, camp
            if available and allowed_probe is None:
                allowed_probe = stream.channel, camp

    # Сначала исчерпали точные совпадения. Для закрытой кампании пробовать
    # можно только канал из её списка, проверенный выше по игре и логину.
    if allowed_probe:
        channel, camp = allowed_probe
        return replace(channel, unconfirmed=True), camp
    if partial:
        channel = partial[0]
        if prefer_session and len(partial) > 1:
            # Если на аккаунте уже идёт просмотр, стараемся его продолжить.
            # Сессия общая для всех каналов. Сама по себе она не доказывает,
            # что минуты идут в нужную кампанию.
            session = await current_progress(tw, channel.id)
            if session:
                channel = next((ch for ch in partial if ch.id == session[3]), channel)
        return replace(channel, unconfirmed=True), open_campaigns[0]

    if not open_campaigns:
        log.warning("All campaigns for %s restrict viewing to channels that are currently offline", game)
    else:
        log.warning(
            "No live channel for %s is running the requested campaign", game
        )
    return None


async def stream_of(tw: Twitch, login: str) -> Stream | None:
    data = await tw.gql(c.stream_info(login))
    user = data.get("user") or {}
    live = user.get("stream")
    if not live:
        return None
    settings = user.get("broadcastSettings") or {}
    game = settings.get("game") or {}
    return Stream(
        channel=Channel(
            id=str(user["id"]),
            login=login,
            display_name=user.get("displayName") or login,
            viewers=live.get("viewersCount") or 0,
        ),
        broadcast_id=str(live["id"]),
        game=game.get("displayName") or game.get("name") or "",
        game_id=str(game.get("id") or ""),
    )


async def current_progress(tw: Twitch, channel_id: str) -> tuple[str, int, int, str] | None:
    """(id дропа, текущие минуты, требуется минут, **чей это канал**).

    Twitch отдаёт объект сессии даже когда ничего не засчитывает — тогда он
    пустой (dropID == ""). Это и означает «прогресс не идёт».

    **Сессия у аккаунта одна на все каналы, и `channelID` в запросе на ответ
    не влияет.** Проверено 31 июля 2026 на живом аккаунте: три разных id
    (наш канал, чужой канал, заведомо несуществующий) дают один и тот же
    ответ — сессию того канала, который Twitch считает сейчас. Поэтому
    прочитанные минуты могут оказаться чужими, и последним элементом едет
    хозяин сессии: без него «Вахта» принимала чужой стоящий счётчик за свой.
    """
    data = await tw.gql(c.current_drop(channel_id))
    session = (data.get("currentUser") or {}).get("dropCurrentSession") or {}
    if not session.get("dropID"):
        return None
    return (
        session["dropID"],
        session.get("currentMinutesWatched") or 0,
        session.get("requiredMinutesWatched") or 0,
        str((session.get("channel") or {}).get("id") or ""),
    )


async def inventory_progress(tw: Twitch, campaign: dr.Campaign) -> tuple[str, int, int] | None:
    """(веха, минуты, требуется) нашей кампании — по инвентарю, а не по сессии.

    Ближайшая незабранная веха: минуты в кампании общие, поэтому досмотренная,
    но не забранная окажется первой и уйдёт на клейм. None — кампании в
    инвентаре нет или забирать в ней нечего. Сбой Twitch — исключением:
    «не прочитал» и «минут ноль» путать нельзя.
    """
    for camp in (await dr.inventory(tw)).campaigns:
        if camp.id != campaign.id:
            continue
        pending = [d for d in camp.drops if not d.claimed]
        if not pending:
            return None
        drop = min(pending, key=lambda d: d.required_minutes)
        return drop.id, drop.current_minutes, drop.required_minutes
    return None


async def _watch_channel(
    tw: Twitch,
    channel: Channel,
    campaign: dr.Campaign,
    store: Store | None = None,
    on_tick=None,
    on_claim=None,
    until: float | None = None,
    siblings: list[dr.Campaign] = (),
) -> str:
    """Держать канал, пока он жив и по нему идёт прогресс.

    `siblings` — другие кампании этой же игры, которые мы готовы фармить.
    Twitch засчитывает просмотр во все подходящие кампании разом, а в сессии
    показывает веху только одной из них — не обязательно той, что выбрали мы.
    28 ноября 2026 у Escape from Tarkov было две кампании «Golden Coin 2
    day 1» (на 1 и на 5 дропов): минуты шли в обе, сессия показывала веху
    второй, и «Вахта» полчаса меняла канал каждые две минуты с «чужой вехой»,
    а в Telegram ушла тревога «Twitch не подтвердил прогресс». Веха кампании-
    соседки — это наш прогресс: переключаемся на неё, а не уходим.

    Бывает, что веха в сессии не принадлежит ни одной кампании, которую Twitch
    нам показывает. 8 декабря 2026 у Overwatch «S6: Chasing Shadows» сессия
    полчаса держала веху 56d12006…, которой не было ни в каталоге, ни в
    деталях кампании, ни в инвентаре, — а минуты S6 в инвентаре шли. «Вахта»
    каждые две минуты меняла канал и опять слала ложную тревогу. Поэтому
    перед уходом из-за чужой вехи спрашиваем инвентарь: если минуты нашей
    кампании растут, сессия наша, и дальше прогресс читаем оттуда.

    `until` — момент (по `monotonic`), после которого ломоть кончился и решать,
    кому окно, должен снова автопилот.

    Возвращает, чем кончилось: `CLAIMED` — дроп забран, `STALLED` — время
    досмотрено, но Twitch дроп не отдал, `STALE` — счётчик стоял или нас тут
    не считают, `SLICE` — вышел ломоть времени, `OVER` — пора пересмотреть
    выбор по другой причине (стрим упал, сменил игру).

    **Минуты принимаются, только если дроп-сессия про наш канал.** Сессия
    у аккаунта одна на все каналы (`current_progress`), поэтому на канале,
    который нас не считает, виден чужой счётчик — стоящий, потому что того
    канала мы не смотрим. Ночь на 31 июля прошла ровно так: 239 заходов,
    193 сессии без единой засчитанной минуты и 212 минут за двадцать часов.
    """
    stream = await stream_of(tw, channel.login)
    if stream is None or (channel.unconfirmed and stream.game_id != campaign.game_id):
        return OVER
    playback = Playback(tw, channel.login)
    log.info(
        "Watching %s (%d viewers) — %s",
        channel.display_name,
        channel.viewers,
        campaign.name,
    )
    session = store.session_start(campaign, channel.login) if store else 0
    earned_from: int | None = None
    seen: int | None = None  # что счётчик показывал в прошлый тик
    stale = 0
    adopt = 0  # кругов подряд, что сессия дропа не про нас
    # Минуты нашей кампании по инвентарю на заходе — точка отсчёта на случай
    # неизвестной вехи (см. docstring) — и признали ли мы такую веху своей.
    # Отсчёт берём сразу, а не на первом круге с этой вехой: сессия после
    # смены канала круг-другой показывает прежний канал, и к первой вехе
    # терпение уже на исходе — сравнить было бы не с чем
    по_инвентарю = False
    инвентарь_был: int | None = None
    try:
        по_инв = await inventory_progress(tw, campaign)
        инвентарь_был = по_инв[1] if по_инв else 0
    except TwitchError as exc:
        log.warning("Could not read inventory: %s", english(exc))
    наши_вехи = {d.id for d in campaign.drops}
    соседи = {
        d.id: item
        for item in siblings
        if item.id != campaign.id and item.game_id == campaign.game_id
        for d in item.drops
    }

    while True:
        if not await playback.tick(stream.broadcast_id):
            log.warning("HLS playback could not be confirmed. Switching channels.")
            return OVER

        progress = await current_progress(tw, channel.id)
        # пустой хозяин — Twitch не назвал канал; считаем сессию своей, чтобы
        # не спорить с ним об умолчаниях
        свой_канал = progress is not None and progress[3] in ("", str(channel.id))
        if свой_канал and progress[0] not in наши_вехи and progress[0] in соседи:
            # Twitch ведёт сессию по соседней кампании той же игры — минуты
            # капают и в неё, и в нашу. Берём её вехи, иначе ушли бы с канала
            # и не видели бы прогресса вовсе
            прежняя = campaign
            campaign = соседи.pop(progress[0])
            for d in прежняя.drops:
                соседи[d.id] = прежняя
            for d in campaign.drops:
                соседи.pop(d.id, None)
            наши_вехи = {d.id for d in campaign.drops}
            log.info(
                "Twitch is tracking another campaign for this game. Continuing with %s (%s).",
                campaign.name, campaign.id,
            )
        # Веха не наша и не соседки, а канал наш. Это либо правда чужая
        # кампания (тогда уйдём, как раньше), либо веха, которой Twitch нам
        # не показывает, при том что минуты идут к нам. Решает инвентарь:
        # к последнему кругу терпения минуты должны вырасти против отсчёта
        # на заходе. Не прочитали отсчёт тогда — берём его сейчас
        if свой_канал and наши_вехи and progress[0] not in наши_вехи:
            if инвентарь_был is None or по_инвентарю or adopt + 1 >= ADOPT_LIMIT:
                try:
                    по_инв = await inventory_progress(tw, campaign)
                except TwitchError as exc:
                    # не прочитали — не повод ни оставаться, ни уходить раньше
                    # срока: круг просто считается чужим
                    log.warning("Could not read inventory: %s", english(exc))
                else:
                    if инвентарь_был is None:
                        # кампании ещё нет в инвентаре — значит, минут в ней ноль
                        инвентарь_был = по_инв[1] if по_инв else 0
                    elif по_инв is not None and (по_инвентарю or по_инв[1] > инвентарь_был):
                        if not по_инвентарю:
                            log.info(
                                "Unknown drop %s in the session, but inventory watch time for %s "
                                "increased from %d to %d min. Staying on this channel and tracking "
                                "progress through the inventory.",
                                progress[0], campaign.name, инвентарь_был, по_инв[1],
                            )
                            по_инвентарю = True
                        progress = (*по_инв, progress[3])
        # Второй вопрос того же рода: та ли это кампания. Канал совпасть может,
        # а веха в сессии оказаться от совсем другой игры — 31 июля на канале
        # Emongg (Overwatch) приехала веха SMITE 2 на 720 минут при 1405
        # набранных, и «Вахта» показала «1405 / 720», решила, что дроп готов,
        # не нашла его в инвентаре и отложила OWCS MSC Day 3 на час с причиной
        # «Twitch не отдаёт дроп». У самой кампании вехи 60/120/180/240/300,
        # и первая так и осталась незабранной.
        # Вех своей кампании мы можем не знать (обход не дошёл) — тогда
        # не спорим, иначе отказ был бы построен на нашем незнании
        своя_веха = not наши_вехи or (progress is not None and progress[0] in наши_вехи)
        mine = свой_канал and своя_веха

        if not mine:
            # Сессия дропа у аккаунта одна на все каналы, и сейчас она не наша:
            # либо Twitch ещё не успел её перевести (норма первые минуты),
            # либо на этом канале нас не считают вовсе. Чужие минуты читать
            # как свои нельзя — именно так «Вахта» ночью сидела на канале,
            # который ей ничего не давал, и видела чужой стоящий счётчик.
            adopt += 1
            if adopt >= ADOPT_LIMIT:
                if progress is None:
                    log.warning(
                        "No Drops session after %d min. Switching away from %s. This account may be "
                        "watching Twitch elsewhere, or the campaign may have just ended on this "
                        "channel.",
                        adopt, channel.display_name,
                    )
                elif not свой_канал:
                    log.warning(
                        "Twitch has credited another channel for %d min while watching %s. "
                        "Switching channels.",
                        adopt, channel.display_name,
                    )
                else:
                    log.warning(
                        "After watching %s for %d min, Twitch is tracking drop %s outside campaign "
                        "%s. Switching channels.",
                        channel.display_name, adopt, progress[0], campaign.name,
                    )
                return STALE
        else:
            adopt = 0
            drop_id, current, required = progress[:3]
            if store:
                for drop in campaign.drops:
                    if drop.id == drop_id:
                        drop.current_minutes = max(drop.current_minutes, current)
                store.remember_progress(campaign)
            # Пишем в лог только когда счётчик двинулся. Одинаковая строчка раз
            # в минуту — это 700 строк за ночь, в которых не видно главного:
            # стоит счётчик или идёт. Простой теперь называет себя сам, ниже
            if seen is not None and current <= seen:
                stale += 1
            else:
                stale = 0
                log.info("Progress: %d/%d min — %s", current, required, campaign.name)
            seen = current
            if on_tick:
                on_tick(campaign, channel, current, required)

            # в базу пишем минуты, которые Twitch реально засчитал, а не по часам:
            # первое чтение возвращает уже накопленный прогресс, он не наш
            if store:
                if earned_from is None:
                    earned_from = current
                elif current > earned_from:
                    store.session_tick(session, current - earned_from)
                    earned_from = current

            outcome = await _milestone(
                tw, campaign, drop_id, current, required, store, on_claim
            )
            if outcome is not None:
                return outcome

            if stale >= STALE_LIMIT:
                # Раз состояние стрима переспрашивается каждый круг, здесь уже
                # известно, что эфир идёт, игра та же и номер тот же, а сессия
                # дропа — наша. Значит остаётся единственная причина
                log.warning(
                    "Progress stalled at %d/%d min for %d min while the stream was live. Switching "
                    "away from %s.",
                    current, required, stale, channel.display_name,
                )
                return STALE

        if until is not None and monotonic() >= until:
            # Ломоть кончился. Уходим на границе минуты, а не посреди неё:
            # недосчитанная минута — единственное, что теряется на переключении
            return SLICE

        await playback.wait(c.WATCH_INTERVAL, stream.broadcast_id)

        # Пинг — это односторонняя аналитика: он ничего не возвращает и после
        # ухода стримера продолжает приниматься как ни в чём не бывало.
        # Единственный способ знать, что эфир жив, — спросить, и спрашивать
        # надо каждый круг, а не один раз при выборе канала. Один запрос
        # в минуту рядом с обходом каталога, который делает их сотни.
        fresh = await stream_of(tw, channel.login)
        if fresh is None:
            log.info("%s went offline. Switching channels.", channel.display_name)
            return OVER
        if fresh.game_id != stream.game_id:
            log.info(
                "%s switched to %s. Switching channels.",
                channel.display_name,
                fresh.game or "?",
            )
            return OVER
        if fresh.broadcast_id != stream.broadcast_id:
            # Перезапуск эфира — не повод уходить: канал тот же и кампания та
            # же, просто пинги с прежним номером больше не считаются. Раньше
            # это выглядело как вставший счётчик, и хороший канал терялся
            log.info(
                "%s restarted the stream. Continuing with the new broadcast ID.",
                channel.display_name,
            )
        stream = fresh
        # зрителей показывает окно, и до этого число стояло с момента выбора
        channel.viewers = fresh.channel.viewers


async def _milestone(
    tw: Twitch,
    campaign: dr.Campaign,
    drop_id: str,
    current: int,
    required: int,
    store: Store | None,
    on_claim,
) -> str | None:
    """Веха досмотрена — забрать дроп. None, если смотреть ещё есть что.

    Вынесено из `_watch_channel` не ради красоты: цикл там оброс проверкой
    «а нам ли засчитывают», и вместе с этим куском он перестал помещаться
    в голову целиком.
    """
    if current < required or required <= 0:
        return None

    # claim id появляется в инвентаре не мгновенно
    await asyncio.sleep(5)
    taken = await dr.claim_pending(tw)
    for camp, drop in taken:
        # Twitch держит уже забранные дропы в `dropCampaignsInProgress` с
        # `isClaimed: false` и прежним `dropInstanceID`, а повторный клейм
        # отвечает непустым статусом. 12.12.2026 так каждая веха Tarkov
        # заново «забирала» Subnautica 2 и Rogue Trader — по два десятка
        # сообщений в час. Говорим только о том, чего в базе ещё не было
        fresh = store.record_claim(camp, drop) if store else True
        if not fresh:
            log.debug("Already claimed: %s (%s)", drop.name, camp.game)
            continue
        log.info("Claimed: %s (%s)", drop.name, camp.game)
        if on_claim:
            on_claim(camp, drop)
    if not taken:
        # Забирать бывает нечего по хорошей причине: награда пришла сама
        # (`DIRECT_ENTITLEMENT`). Спрашиваем инвентарь ещё раз — теперь
        # вместе с наградами, — и если веха закрыта ими, дроп получен,
        # а не потерян. Запрос здесь не дорог: он случается раз
        # на досмотренную веху, а не раз в минуту
        await dr.merge_progress(tw, [campaign])
        done = next((d for d in campaign.drops if d.id == drop_id), None)
        if done is not None and done.claimed:
            # Молчать о таком дропе нельзя: для человека он ничем
            # не отличается от забранного, кроме того, что мы его
            # не забирали, — а часы на него ушли наши
            log.info("Twitch granted %s automatically", done.name)
            fresh = store.record_claim(campaign, done) if store else True
            if on_claim and fresh:
                on_claim(campaign, done)
            return CLAIMED
        log.warning("The drop is ready but Twitch has not granted it yet. Retrying later.")
        return STALLED
    return CLAIMED


async def watch(
    tw: Twitch,
    game: str,
    store: Store | None = None,
    on_tick=None,
    on_claim=None,
    minutes: float | None = SLICE_MINUTES,
    unlinked: bool = False,
) -> str:
    """Фармить игру ломтём в `minutes` минут, а потом отдать решение автопилоту.

    Один канал за раз. После каждого дропа выбор кампании и канала
    пересматривается — по одной игре кампаний обычно несколько, и доступна
    из них та, которую крутит живой стример.

    Ломоть нужен потому, что выбор «кому окно» принимает не обходчик, а план:
    очередь строится по дедлайну и вотчлисту, и правильное поведение получается
    само, если решение принимается регулярно. Без ломтя обходчик держал игру,
    пока по ней есть живой канал, — то есть чем популярнее игра, тем прочнее
    она блокировала остальные. `None` — держать без ограничения (для `cli`).

    `unlinked` — фармить и кампании без привязанного игрового аккаунта. По
    умолчанию нет, см. отказ ниже.
    """
    announced: set[str] = set()
    # сколько раз подряд кампания досмотрена, но дроп не выдан
    stalled: dict[str, int] = {}
    # каналы, на которых счёт стоял: пробуем других, прежде чем возвращаться
    avoid: set[str] = set()
    failed_probes = 0
    until = monotonic() + minutes * 60 if minutes else None
    slug = await game_slug(tw, game)

    while True:
        found = [
            item for item in await dr.find_campaigns(tw, game, store=store) if item.remaining_minutes > 0
        ]
        if not found:
            log.info("Nothing to farm for %s", game)
            return NOTHING

        # Кампанию без привязанного игрового аккаунта по умолчанию не берём:
        # один раз мы видели, что Twitch по такой не открывает дроп-сессию
        # вовсе. Но это одно наблюдение против документации Twitch («claim
        # Drop Rewards before linking their account») и против 21 награды
        # в инвентаре Ксена без привязки — поэтому выбор оставлен человеку,
        # а не зашит. Отложенные пропускаем по причине попроще: время идёт,
        # а дроп не отдают.
        held = store.held() if store else {}
        campaigns = [
            item
            for item in found
            if (item.account_linked or unlinked) and item.id not in held
        ]
        for item in found:
            if item.id in announced:
                continue
            announced.add(item.id)
            if item.account_linked or unlinked:
                link = "" if item.account_linked else " (unlinked campaigns enabled)"
                log.info(
                    "Campaign: %s — %d min remaining%s", item, item.remaining_minutes, link
                )
            else:
                log.warning(
                    "Skipping %s. The game account must be linked to receive the reward. Progress "
                    "without linking is unconfirmed. Enable unlinked campaigns in Settings or link "
                    "your account at %s",
                    item.name,
                    item.account_link_url or "https://www.twitch.tv/drops/campaigns",
                )

        if not campaigns:
            if any(item.id in held for item in found):
                log.info("All campaigns for %s are on hold. Retrying when the hold expires.", game)
            else:
                log.error("All campaigns for %s require a linked game account", game)
            return NOTHING

        if store:
            for item in campaigns:
                store.remember(item)

        picked = await pick_channel(tw, slug, campaigns, avoid, prefer_session=True)
        if picked is None and avoid and not failed_probes:
            # Может быть, дело было не в канале: Twitch случается не считает
            # никому. Отказаться фармить вовсе — хуже, чем вернуться к тому,
            # у кого в прошлый раз не пошло.
            log.info("All channels for %s have failed. Retrying from the start.", game)
            avoid.clear()
            picked = await pick_channel(tw, slug, campaigns)
        if store and (picked is None or not picked[0].unconfirmed):
            store.record_uptime(campaigns[0].game_id, picked is not None)
        if picked is None:
            # Раньше здесь спали пять минут и пробовали ту же игру снова. Это
            # и был простой на ровном месте: пока по «Assassin's Creed» никто
            # не стримил с дропсами, THE FINALS с живыми каналами ждала своей
            # очереди. Уходим сразу — окно отдаст автопилот следующей задаче,
            # а к этой вернётся, когда канал появится.
            log.info("No suitable channel for %s is live", game)
            return NO_CHANNEL

        channel, campaign = picked
        started = monotonic()
        if channel.unconfirmed:
            log.info(
                "Twitch listed other campaigns on %s. Checking progress for %s.",
                channel.login, campaign.name,
            )
        outcome = await _watch_channel(
            tw, *picked, store=store, on_tick=on_tick, on_claim=on_claim, until=until,
            siblings=campaigns,
        )
        if store and channel.unconfirmed:
            store.record_uptime(campaign.game_id, outcome not in (STALE, OVER))
        if outcome == SLICE:
            return SLICE
        if outcome == STALE or (channel.unconfirmed and outcome == OVER):
            avoid.add(channel.login)
        if channel.unconfirmed and outcome in (STALE, OVER):
            failed_probes += 1
            if failed_probes >= MAX_UNCONFIRMED:
                log.info("Could not confirm progress for %s. Retrying later.", game)
                return NO_CHANNEL
        elif outcome == CLAIMED:
            failed_probes = 0

        # «Время досмотрено, а дроп не отдали» — это норма минуту-другую, пока
        # обновляется инвентарь Twitch. Но если повторяется, смотреть дальше
        # бессмысленно: счётчик просмотра растёт, забирать нечего. Так и было
        # с THE FINALS — восемь кругов подряд по 266/240 мин.
        if outcome == STALLED:
            stalled[campaign.id] = stalled.get(campaign.id, 0) + 1
            if stalled[campaign.id] >= STALL_LIMIT and store:
                until = store.hold(
                    campaign.id, STALL_HOLD_MINUTES, "watcher.stalled"
                )
                # Совет про привязку — только когда привязки правда нет.
                # Он стоял в этой строке всегда, и 31 июля она вышла такой:
                # «Twitch дроп не отдаёт… стоит проверить привязку» — при том,
                # что аккаунт привязан, а дроп не отдавался потому, что веха
                # в сессии была вообще от другой игры. Совет чинить исправное
                # уводит от настоящей причины, а не помогает
                log.error(
                    "%s has enough watch time, but Twitch has not granted the drop after %d "
                    "consecutive attempts. On hold until %s. Switching campaigns.%s",
                    campaign.name,
                    stalled[campaign.id],
                    until,
                    "" if campaign.account_linked else
                    " Check the game account link on the publisher's website.",
                )
                return NOTHING
        else:
            stalled.pop(campaign.id, None)

        if monotonic() - started < 30:
            # канал отвалился сразу — не крутиться вхолостую
            await asyncio.sleep(60)
