"""English diagnostics stay independent of the user's interface language."""

import ast
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vahta import i18n, service, telegram, web  # noqa: E402
from vahta.api import Twitch, TwitchError  # noqa: E402
from vahta.messages import Message, english, localized  # noqa: E402


class DiagnosticTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(i18n.set_lang, i18n.lang())

    def test_message_and_exception_keep_their_key_across_language_changes(self):
        i18n.set_lang("ru")
        message = Message("api.rejected_token")
        error = TwitchError(message)
        nested = Message("api.offline", error=error)
        for code in i18n.LANGS:
            with self.subTest(code=code):
                i18n.set_lang(code)
                self.assertEqual(english(message), "Twitch rejected the token")
                self.assertEqual(english(error), english(message))
                self.assertEqual(english(nested), "Network unavailable: Twitch rejected the token")
                self.assertEqual(i18n.lang(), code)
                self.assertEqual(localized(message), i18n.catalog(code)["api.rejected_token"])

    def test_names_and_paths_are_data(self):
        i18n.set_lang("ru")
        name = "\N{CYRILLIC CAPITAL LETTER YA} Quest"
        message = Message("service.checking_game", game=name, number=2, total=3)
        self.assertEqual(english(message), f"checking {name} · 2 of 3")
        self.assertEqual(english(ValueError(f"{name}.txt")), f"{name}.txt")

    async def test_login_failure_is_english_in_the_log_and_localized_in_the_panel(self):
        for code in i18n.LANGS:
            with self.subTest(code=code):
                i18n.set_lang(code)
                device = {"expires_in": 60, "interval": 0}
                tw = Twitch.__new__(Twitch)
                tw.login_name = tw.user_id = ""
                tw.poll_device_login = AsyncMock(return_value=True)
                tw._validate = AsyncMock(return_value=False)
                app = SimpleNamespace(tw=tw, pending_login=device)
                with self.assertLogs("vahta", level="ERROR") as logs:
                    await service.await_login(app, device)
                self.assertEqual(logs.records[0].getMessage(),
                                 "Twitch sign-in failed: " + i18n.catalog("en")["api.invalid_token"])
                self.assertEqual(i18n.lang(), code)
                payload = web._twitch_payload(app)
                self.assertEqual(payload["error_key"], "api.invalid_token")
                self.assertEqual(payload["error"], i18n.catalog(code)["api.invalid_token"])

    def test_telegram_repetition_count_survives_language_changes(self):
        bot = telegram.Bot.__new__(telegram.Bot)
        bot.said, bot.repeats = None, 0
        for count, noun in ((1, "error"), (3, "errors")):
            i18n.set_lang("ru")
            with self.assertLogs("vahta", level="WARNING") as logs:
                bot._trouble("getUpdates", "Bad Gateway")
                i18n.set_lang("ja")
                for _ in range(count):
                    bot._trouble("getUpdates", "Bad Gateway")
                bot._recovered()
            self.assertEqual([record.getMessage() for record in logs.records], [
                "Telegram getUpdates: Bad Gateway",
                f"Telegram: {count} repeated {noun} suppressed",
            ])
            self.assertEqual(i18n.lang(), "ja")

    def test_diagnostic_literals_do_not_reintroduce_russian(self):
        # Inspect only diagnostic arguments. UI catalogs, comments, identifiers,
        # local file paths and values supplied at runtime can use any alphabet.
        russian = re.compile(r"[\u0410-\u044f\u0401\u0451]")
        levels = {"debug", "info", "warning", "error", "exception", "critical", "log"}
        violations = []
        for path in sorted((ROOT / "vahta").rglob("*.py")):
            tree = ast.parse(path.read_text("utf8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and node.exc:
                    args = [node.exc]
                elif isinstance(node, ast.Call):
                    fn = node.func
                    if isinstance(fn, ast.Name) and fn.id == "print":
                        args = node.args
                    elif (isinstance(fn, ast.Attribute) and fn.attr in levels
                          and isinstance(fn.value, ast.Name) and fn.value.id in {"log", "logging"}):
                        args = node.args
                    else:
                        continue
                else:
                    continue
                for arg in args:
                    for part in ast.walk(arg):
                        if (isinstance(part, ast.Constant) and isinstance(part.value, str)
                                and russian.search(part.value)):
                            violations.append(f"{path.name}:{part.lineno} {part.value!r}")
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
