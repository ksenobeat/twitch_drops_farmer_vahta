"""The terminal stays in English regardless of the language of the UI."""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vahta import cli, drops, i18n, planner, web
from vahta.messages import Message


class CLITests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_lang, i18n.lang())
        i18n.set_lang("ru")
        self.enterContext(patch.dict(os.environ, {"VAHTA_LANG": "ru"}))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(cli, "DATA_DIR", folder))
        self.enterContext(patch.object(cli, "DB_PATH", folder / "vahta.db"))
        self.enterContext(patch.object(cli, "setup_logging"))

    def invoke(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        before = i18n.lang()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                result = cli.main(list(args))
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, status, err.getvalue())
        self.assertEqual(i18n.lang(), before)
        return out.getvalue() + err.getvalue()

    def test_help_and_argument_errors(self):
        help_text = self.invoke("--help")
        self.assertIn("Twitch Drops", help_text)
        self.assertNotRegex(help_text, r"[А-Яа-яЁё]")
        for command in ("login campaigns inventory claim channels watch history uptime "
                        "watchlist watchlist-add watchlist-rm watchlist-move scan plan telegram serve").split():
            with self.subTest(command=command):
                self.assertIn(command, help_text)
                self.assertNotRegex(self.invoke(command, "--help"), r"[А-Яа-яЁё]")
        self.assertIn("invalid int", self.invoke("plan", "--days", "abc", status=2))

    def test_local_commands_preserve_game_names(self):
        self.assertIn("watchlist is empty", self.invoke("watchlist"))
        self.assertIn("No history", self.invoke("history"))
        self.assertIn("@BotFather", self.invoke("telegram"))
        self.assertIn('"星" is not on your watchlist', self.invoke("watchlist-rm", "星"))
        with cli.Store(cli.DB_PATH) as store:
            drop = drops.Drop("d", "Gift", 15)
            campaign = drops.Campaign("c", "Rewards", "星", "g", None, None, True, [drop])
            store.record_claim(campaign, drop)
        self.assertIn("1 drop, 0 min across 1 game.", self.invoke("history"))
        self.assertIn("Gift", self.invoke("history", "星"))
        self.assertEqual(cli._hours(90), "1 h 30 min")

    def test_errors_and_serve_preserve_the_ui_language(self):
        error = cli.TwitchError(Message("api.invalid_token"))
        with patch.object(cli, "cmd_watch", new=AsyncMock(side_effect=error)):
            self.assertEqual(self.invoke("watch", "Rust", status=1).strip(),
                             "Error: " + i18n.catalog("en")["api.invalid_token"])
        with patch.object(cli, "_ensure_login"), patch("vahta.service.Service") as service, \
                patch.object(web, "attach"), patch.object(web, "serve") as serve:
            service.return_value.start.side_effect = lambda: i18n.set_lang("ja")
            serve.side_effect = lambda *_: self.assertEqual(i18n.lang(), "ja")
            self.assertIn("Vahta is running", self.invoke("serve"))
            serve.assert_called_once()

    def test_channels_distinguishes_missing_data_from_no_matches(self):
        campaign = drops.Campaign("c", "Rewards", "Rust", "g", None, None, True)
        channels = [cli.w.Channel(str(i), name, name) for i, name in enumerate(("First", "Next", "Last"))]
        with (
            patch.object(cli, "Twitch") as client,
            patch.object(cli.w, "game_slug", return_value="rust"),
            patch.object(drops, "find_campaigns", return_value=[campaign]),
            patch.object(cli.w, "live_channels", return_value=channels),
            patch.object(cli.w, "channel_campaigns", side_effect=[None, set(), {"c"}]),
        ):
            client.return_value.__aenter__.return_value = AsyncMock()
            output = self.invoke("channels", "Rust")
        self.assertRegex(output, r"First\s+0\s+Campaign data unavailable")
        self.assertRegex(output, r"Next\s+0\s+—")
        self.assertRegex(output, r"Last\s+0\s+Rewards")

    def test_plan_explains_a_real_deadline_conflict(self):
        start = drops.now()
        tasks = [
            planner.Task(game, game, game, "Campaign " + game, 60, start,
                         start + timedelta(minutes=90), 1, True, pos, milestones=(30, 60))
            for pos, game in enumerate(["A", "B"], 1)
        ]
        with patch.object(cli, "Twitch") as client, patch.object(cli.scanner, "scan", return_value=[1]), \
                patch.object(planner, "make_tasks", return_value=tasks), patch.object(drops, "now", return_value=start):
            client.return_value.__aenter__.return_value = AsyncMock()
            output = self.invoke("plan", "--days", "1")
        self.assertIn("Plan for 1 day starting", output)
        self.assertIn("Deadline conflicts: 1", output)
        self.assertIn("earn 2 drops instead of 1", output)
        self.assertIn("giving up 2 drops", output)


if __name__ == "__main__":
    unittest.main()
