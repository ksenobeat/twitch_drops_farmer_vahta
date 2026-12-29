"""English command-line interface for Vahta."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timedelta

from .api import LoginRequired, Twitch, TwitchError
from .messages import english
from .store import Store
from . import drops as dr
from . import i18n
from . import planner
from . import scanner
from . import watcher as w

from .paths import DATA_DIR, DB_PATH


def setup_logging(verbose: bool) -> None:
    # Preserve Unicode game, reward and account names on Windows.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s  %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def cmd_login(args) -> None:
    async with Twitch(DATA_DIR) as tw:
        if args.forget:
            tw.forget()
            print("Saved Twitch token removed.")
            return
        await tw.ensure_login()
        print(f"Signed in as {tw.login_name} (ID {tw.user_id})")


async def cmd_campaigns(args) -> None:
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        campaigns = [item for item in await dr.list_campaigns(tw) if item.active]
        campaigns.sort(key=lambda x: (x.game, x.ends_at or dr.now()))
        if not campaigns:
            print("No active campaigns.")
            return
        for item in campaigns:
            link = "" if item.account_linked else "   [game account not linked]"
            print(f"{item}{link}")
        print(f"\nTotal: {len(campaigns)}")


async def cmd_inventory(args) -> None:
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        inv = await dr.inventory(tw)
        for item in inv.campaigns:
            print(f"\n{item}")
            for drop in item.drops:
                print(f"    {drop}")
        if not inv.campaigns:
            print("No campaigns in progress.")
        print(f"\nAll-time rewards: {len(inv.rewards)}")
        if args.rewards:
            for item in sorted(
                inv.rewards, key=lambda r: r.awarded_at or dr.LONG_AGO, reverse=True
            ):
                when = item.awarded_at.astimezone().date().isoformat() if item.awarded_at else "?"
                count = f" ×{item.count}" if item.count > 1 else ""
                print(f"  {when}  {item.name}{count}")


async def cmd_claim(args) -> None:
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        taken = await dr.claim_pending(tw)
        with Store(DB_PATH) as store:
            for campaign, drop in taken:
                store.record_claim(campaign, drop)
                print(f"  {drop.name} — {campaign.game}")
        print(f"Drops claimed: {len(taken)}")


def _hours(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


async def cmd_history(args) -> None:
    """Show claimed drops by game."""
    with Store(DB_PATH) as store:
        if args.game:
            rows = [
                row
                for row in store.claims()
                if args.game.casefold() in row["game_name"].casefold()
            ]
            if not rows:
                print(f'No drops claimed for "{args.game}" yet.')
                return
            for row in rows:
                when = _when(datetime.fromisoformat(row["claimed_at"]))
                print(f"  {when}  {row['drop_name']}  ({row['campaign_name']})")
            print(f"\nTotal: {len(rows)}")
            return

        totals = store.totals()
        games = store.games()
        if not games:
            print("No history yet. Run 'watch' to start recording drops.")
            return

        for row in games:
            drops = _count(row["drops"], "drop")
            campaigns = _count(row["campaigns"], "campaign")
            print(
                f"  {row['name']:<30} {drops:<12} "
                f"{_hours(row['minutes']):>12}   {campaigns}"
            )
        print(
            f"\nTotal: {_count(totals['drops'], 'drop')}, "
            f"{_hours(totals['minutes'])} across {_count(totals['games'], 'game')}. "
            f"Last 7 days: {_hours(totals['minutes_week'])}"
        )


async def cmd_uptime(args) -> None:
    """Show how often drops-enabled channels are live."""
    with Store(DB_PATH) as store:
        for row in store.games():
            share = store.availability(row["id"], args.days)
            value = "no data" if share < 0 else f"{share:.0%} of the time"
            print(f"  {row['name']:<32} {value}")


async def cmd_channels(args) -> None:
    """List live channels and the campaigns they carry."""
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        slug = await w.game_slug(tw, args.game)
        campaigns = await dr.find_campaigns(tw, args.game)
        if not campaigns:
            print(f'No active campaigns for "{args.game}".')
            return

        names = {item.id: item.name for item in campaigns}
        print(f'Active campaigns for "{args.game}": {len(campaigns)}')
        for item in campaigns:
            limit = (
                f", limited to {_count(len(item.allowed_channels), 'channel')}"
                if item.allowed_channels
                else ""
            )
            print(f"    {item.name} — ends {_when(item.ends_at)}, {item.remaining_minutes} min left{limit}")

        print("\nLive channels:")
        for channel in await w.live_channels(tw, slug, args.limit):
            live = await w.channel_campaigns(tw, channel)
            if live is None:
                status = "Campaign data unavailable"
            else:
                status = ", ".join(sorted(names[i] for i in live if i in names)) or "—"
            print(f"    {channel.display_name:<26} {channel.viewers:>7}  {status}")


async def cmd_watchlist(args) -> None:
    """Show games in priority order."""
    with Store(DB_PATH) as store:
        rows = store.watchlist()
        if not rows:
            print('Your watchlist is empty. Try python -m vahta.cli watchlist-add "Rust".')
            return
        for row in rows:
            share = store.availability(row["game_id"], args.days)
            uptime = "—" if share < 0 else f"live {share:.0%}"
            print(f"  {row['priority']:>2}. {row['game_name']:<30} {uptime}")


async def cmd_watchlist_add(args) -> None:
    async with Twitch(DATA_DIR) as tw:
        game_id, name, slug = await scanner.resolve_game(tw, args.game)
        if not game_id:
            print(f'Twitch could not find a game called "{args.game}".', file=sys.stderr)
            return
        with Store(DB_PATH) as store:
            if store.watch_add(game_id, name, slug):
                print(f"Added to watchlist: {name}")
            else:
                print(f"{name} is already on your watchlist.")


async def cmd_watchlist_rm(args) -> None:
    with Store(DB_PATH) as store:
        row = store.watch_find(args.game)
        if row is None:
            print(f'"{args.game}" is not on your watchlist.', file=sys.stderr)
            return
        store.watch_remove(row["game_id"])
        print(f"Removed from watchlist: {row['game_name']}")


async def cmd_watchlist_move(args) -> None:
    with Store(DB_PATH) as store:
        row = store.watch_find(args.game)
        if row is None:
            print(f'"{args.game}" is not on your watchlist.', file=sys.stderr)
            return
        store.watch_move(row["game_id"], args.position)
        print(f"Moved {row['game_name']} to position {args.position}.")


async def cmd_scan(args) -> None:
    """Find campaigns and sample stream availability for the watchlist."""
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        with Store(DB_PATH) as store:
            if args.loop:
                await scanner.scan_loop(tw, store, args.interval)
                return

            statuses = await scanner.scan(tw, store)
            if not statuses:
                print("Your watchlist is empty.")
                return
            for item in statuses:
                if not item.campaigns:
                    print(f"  {item.name:<30} no campaigns")
                    continue
                mark = "live" if item.available else "offline"
                blocked = len(item.campaigns) - len(item.farmable)
                note = f", {blocked} unlinked" if blocked else ""
                print(
                    f"  {item.name:<30} {_count(len(item.campaigns), 'campaign')}"
                    f"{note}, {item.remaining_minutes} min left — {mark}"
                )
                for fresh in item.fresh:
                    print(f"       New: {fresh.name} (ends {_when(fresh.ends_at)})")


def _when(moment: datetime | None) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M") if moment else "?"


async def cmd_plan(args) -> None:
    """Plan watch time and explain deadline conflicts."""
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        with Store(DB_PATH) as store:
            statuses = await scanner.scan(tw, store)
            if not statuses:
                print("Your watchlist is empty.")
                return
            tasks = planner.make_tasks(statuses, store)
            plan = planner.build(tasks, timedelta(days=args.days))

        if not plan.tasks:
            print("No active campaigns to farm on your watchlist.")
            return

        print(f"Plan for {_count(args.days, 'day')} starting {_when(plan.starts_at)}\n")
        # Overlapping blocks share a time slot when channels go offline.
        for block in plan.blocks:
            print(
                f"  {_when(block.start)} – {_when(block.end)}  "
                f"{block.task.game:<20} {block.task.campaign[:34]:<34} "
                f"{round(block.minutes):>5} min of watch time ({block.share:.0%} of this slot)"
            )

        total = sum(t.minutes for t in plan.tasks)
        print(f"\n  Total watch time: {total} min across {_count(len(plan.tasks), 'campaign')}")

        if plan.feasible:
            print("  All campaigns fit before their deadlines.")
        else:
            print(f"\n  Deadline conflicts: {len(plan.shortfalls)}")
            for gap in plan.shortfalls:
                print(
                    f"    {gap.task.game} — {gap.task.campaign}: "
                    f"short by {round(gap.missing_minutes)} min of watch time "
                    f"before {_when(gap.task.deadline)}"
                )
                for option in planner.resolutions(gap, plan):
                    outcome = (
                        f"earn {_count(option.gain, 'drop')} instead of {option.keep} "
                        f"(out of {option.total})"
                        if option.total else "free up watch time"
                    )
                    cost = (
                        f", giving up {_count(option.rival_keeps, 'drop')}"
                        if option.rival_keeps else ""
                    )
                    print(f"        Skip {option.drop_game} — {option.drop_campaign} "
                          f"to {outcome}{cost}.")

        if plan.unconfident:
            names = sorted({t.game for t in plan.unconfident})
            print(
                f"\n  Too few samples for {', '.join(names)}. "
                "This estimate assumes streams are always live and may be too optimistic. "
                "Keep 'scan --loop' running to collect more samples."
            )


async def cmd_telegram(args) -> None:
    """Save the bot token. The first person to send /start becomes the owner."""
    from .telegram import Config

    config = Config(DATA_DIR / "telegram.json")
    if args.forget:
        (DATA_DIR / "telegram.json").unlink(missing_ok=True)
        print("Telegram settings removed.")
        return
    if args.token:
        config.token = args.token
        config.chat_id = None
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        config.save()
        print("Token saved. Run 'serve' and send /start to your bot. "
              "The first person to send /start becomes the owner.")
        return
    if not config.token:
        print("No token configured. Get one from @BotFather and run 'telegram <token>'.")
        return
    print(f"Token configured. Owner: {config.chat_id or 'not assigned yet'}")


async def _ensure_login() -> None:
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login()
        print(f"Twitch: {tw.login_name}")


def cmd_serve(args) -> None:
    """Start the service and its web interface."""
    import threading
    import webbrowser

    from . import web
    from .service import Service

    # Show the Twitch login code in the terminal before starting the service.
    asyncio.run(_ensure_login())

    service = Service()
    service.start()
    web.attach(service)

    url = f"http://{args.host}:{args.port}"
    print(f"Vahta is running at {url}  (press Ctrl+C to quit)")
    if args.open:
        # Give the web server a moment to start.
        threading.Timer(3.0, lambda: webbrowser.open(url)).start()
    try:
        web.serve(args.host, args.port)
    finally:
        service.stop()


async def cmd_watch(args) -> None:
    async with Twitch(DATA_DIR) as tw:
        await tw.ensure_login(interactive=False)
        with Store(DB_PATH) as store:
            # A single game does not need to share watch time with a queue.
            await w.watch(
                tw, args.game, store=store, minutes=None, unlinked=args.unlinked
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vahta", description="Track and claim Twitch Drops.")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    sub = parser.add_subparsers(dest="cmd", title="commands", metavar="COMMAND", required=True)

    p = sub.add_parser("login", help="sign in to Twitch")
    p.add_argument("--forget", action="store_true", help="remove the saved Twitch token")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("campaigns", help="list active campaigns")
    p.set_defaults(func=cmd_campaigns)

    p = sub.add_parser("inventory", help="show progress for ongoing campaigns")
    p.add_argument("--rewards", action="store_true", help="also list every reward received")
    p.set_defaults(func=cmd_inventory)

    p = sub.add_parser("claim", help="claim all available drops")
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser("channels", help="list live channels and their campaigns")
    p.add_argument("game", help="Twitch game name")
    p.add_argument("--limit", type=int, default=15, help="maximum channels to check (default: %(default)s)")
    p.set_defaults(func=cmd_channels)

    p = sub.add_parser("watch", help="farm drops for one game")
    p.add_argument("game", help="Twitch game name")
    p.add_argument(
        "--unlinked",
        action="store_true",
        help="include campaigns without a linked game account",
    )
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("history", help="show claimed drops by game")
    p.add_argument("game", nargs="?", help="show drops for one game")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("uptime", help="show how often drops-enabled channels are live")
    p.add_argument("--days", type=int, default=14, help="days of samples to use (default: %(default)s)")
    p.set_defaults(func=cmd_uptime)

    p = sub.add_parser("watchlist", help="list games in priority order")
    p.add_argument("--days", type=int, default=14, help="days of samples to use (default: %(default)s)")
    p.set_defaults(func=cmd_watchlist)

    p = sub.add_parser("watchlist-add", help="add a game to the watchlist")
    p.add_argument("game", help="Twitch game name")
    p.set_defaults(func=cmd_watchlist_add)

    p = sub.add_parser("watchlist-rm", help="remove a game from the watchlist")
    p.add_argument("game", help="game name")
    p.set_defaults(func=cmd_watchlist_rm)

    p = sub.add_parser("watchlist-move", help="change a game's priority")
    p.add_argument("game", help="game name")
    p.add_argument("position", type=int, help="new position (1 is highest)")
    p.set_defaults(func=cmd_watchlist_move)

    p = sub.add_parser("scan", help="check the watchlist for campaigns and live streams")
    p.add_argument("--loop", action="store_true", help="repeat until stopped")
    p.add_argument("--interval", type=float, default=scanner.SCAN_INTERVAL,
                   help="seconds between scans in loop mode (default: %(default)g)")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("plan", help="show the schedule and deadline conflicts")
    p.add_argument("--days", type=int, default=14, help="days to plan ahead (default: %(default)s)")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("telegram", help="configure the Telegram bot")
    p.add_argument("token", nargs="?", help="bot token from @BotFather")
    p.add_argument("--forget", action="store_true", help="remove Telegram settings")
    p.set_defaults(func=cmd_telegram)

    p = sub.add_parser("serve", help="start automatic farming and the web interface")
    p.add_argument("--port", type=int, default=8420, help="HTTP port (default: %(default)s)")
    p.add_argument("--host", default="127.0.0.1", help="address to listen on (default: %(default)s)")
    p.add_argument("--open", action="store_true", help="open the web interface in your browser")
    p.set_defaults(func=cmd_serve, sync=True)

    args = parser.parse_args(argv)
    setup_logging(args.verbose)
    # CLI calls to shared modules use English. With 'serve', Service.start()
    # loads the user's language for the web interface and the bot as usual.
    previous = i18n.lang()
    i18n.set_lang("en")
    try:
        if getattr(args, "sync", False):
            args.func(args)  # uvicorn starts its own event loop
        else:
            asyncio.run(args.func(args))
    except KeyboardInterrupt:
        print("\nStopped.")
    except LoginRequired as e:
        print(english(e), file=sys.stderr)
        return 2
    except (TwitchError, LookupError) as e:
        print(f"Error: {english(e)}", file=sys.stderr)
        return 1
    finally:
        i18n.set_lang(previous)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
