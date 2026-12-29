"""Смена языка в запущенной службе, без сети и нативных окон."""

import json
import sys
import unittest
from datetime import timedelta
from html import escape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vahta import i18n, remote, service, telegram, web
from vahta.i18n import L
from vahta.messages import Message


class LiveLanguageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(i18n.set_lang, i18n.lang())
        i18n.set_lang("ru")

    async def test_active_pause_and_expired_code_change_language(self):
        app = service.Service()
        app.tw = SimpleNamespace(login_name="", user_id="")
        until = app.pause(timedelta(hours=1))
        app.pending_login = {"expires_in": 0}
        await service.await_login(app, app.pending_login)
        i18n.set_lang("en")
        live = app.live.payload()
        self.assertEqual(live["note_key"], "service.paused")
        self.assertEqual(live["note"], L("service.paused"))
        self.assertEqual(until, app.paused_until)
        twitch = web._twitch_payload(app)
        self.assertEqual(twitch["error_key"], "service.code_expired")
        self.assertEqual(twitch["error"], L("service.code_expired"))

    async def test_alert_is_sent_once_per_cause_across_languages(self):
        alert = telegram.FarmErrorAlert()
        bot = SimpleNamespace(farm_error=AsyncMock(return_value=True))
        for code in i18n.LANGS:
            i18n.set_lang(code)
            await alert.notify(bot, Message("service.unreachable", host="spade.twitch.tv"))
        bot.farm_error.assert_awaited_once()
        await alert.notify(bot, Message("service.unreachable", host="gql.twitch.tv"))
        self.assertEqual(bot.farm_error.await_count, 2)

    async def test_inventory_error_uses_localized_summary(self):
        class LocalService(service.Service):
            async def call(self, fn):
                return await fn(self)

        i18n.set_lang("en")
        failure = AsyncMock(side_effect=ValueError("internal details"))
        with patch.object(web, "_service", LocalService()), patch.object(web, "_inventory", failure):
            with self.assertLogs("vahta", level="WARNING"):
                response = await web.inventory_games()
        self.assertEqual(json.loads(response.body)["error"], L("service.internal_error"))

    async def test_telegram_uses_status_code_and_escapes_dynamic_text(self):
        note = Message("service.login_needed")
        status = Message("service.checking_game", game="<game> & test", number=1, total=2)
        bot = telegram.Bot.__new__(telegram.Bot)
        bot.say = AsyncMock(return_value=True)
        bot.app = SimpleNamespace(live=service.Live(note=status), paused_until=None)
        for code in i18n.LANGS:
            with self.subTest(code=code):
                i18n.set_lang(code)
                await bot.farm_error(note)
                text = bot.say.await_args.args[0]
                self.assertIn(L("telegram.login_action"), text)
                self.assertIn(escape(L("service.login_needed")), text)
                self.assertIn("&lt;game&gt; &amp; test", await bot.handle("/status"))
                self.assertIn("/pause off", await bot.handle("/help"))

    def test_legacy_and_current_hold_reasons_are_translated(self):
        item = SimpleNamespace(id="1", name="A", remaining_minutes=10,
                               ends_at=None, account_linked=True)
        status = SimpleNamespace(name="B", game_id="2", campaigns=[item])
        store = Mock()
        app = SimpleNamespace(store=store, statuses=[status])
        i18n.set_lang("en")
        for reason in ("Twitch не отдаёт дроп", "watcher.stalled"):
            store.held.return_value = {"1": {"until": "", "reason": reason}}
            self.assertEqual(web._stuck(app)[0]["reason"], L("watcher.stalled"))

    def test_login_text_never_enters_javascript(self):
        sample = """Can't "connect" <script> & {title}"""
        with patch.object(remote, "L", return_value=sample):
            page = remote.login_page()
        self.assertIn(f'data-offline="{escape(sample)}"', page)
        self.assertEqual(page.count("<script>"), 1)
        self.assertNotIn("connect", page.split("<script>", 1)[1])

    @unittest.skipUnless(sys.platform == "win32", "Windows tray")
    def test_native_menu_is_rebuilt(self):
        from vahta.app import Tray

        tray = Tray.__new__(Tray)
        tray.icon, tray.window = Mock(), Mock()
        i18n.set_lang("en")
        tray.refresh_language()
        tray.icon.update_menu.assert_called_once_with()
        self.assertEqual(tray.icon.title, L("single.title"))
        tray.window.set_title.assert_called_once_with(L("single.title"))


if __name__ == "__main__":
    unittest.main()
