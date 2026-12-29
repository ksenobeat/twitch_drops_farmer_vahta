"""Неполная выдача Twitch по каналу, как у Winter Drops в декабре 2026."""

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vahta import drops as dr
from vahta import watcher as w


class PartialCampaigns(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tw = AsyncMock()
        self.daily = dr.Campaign(
            id="daily", game_id="game", game="Game", name="Winter Drops",
            starts_at=None, ends_at=None, account_linked=True,
            drops=[dr.Drop("six", "Drop 6", 360, current_minutes=300)],
        )
        self.a = w.Channel("1", "first", "First")
        self.b = w.Channel("2", "second", "Second")
        self.live = self.enterContext(patch.object(w, "live_channels", return_value=[self.a]))
        self.available = self.enterContext(
            patch.object(w, "channel_campaigns", return_value={"subscription"})
        )

    async def pick(self, avoid=frozenset()):
        return await w.pick_channel(self.tw, "game", [self.daily], avoid)

    async def test_inventory_moves_while_session_shows_subscription(self):
        picked = await self.pick()
        self.assertIsNotNone(picked)
        channel, campaign = picked
        self.assertEqual((channel.id, campaign.id), ("1", "daily"))
        stream = w.Stream(channel, "broadcast", "Game", "game")
        ticks = []
        with (
            patch.object(w, "stream_of", return_value=stream),
            patch.object(w, "Playback", return_value=AsyncMock()),
            patch.object(w, "current_progress", return_value=("quest", 907, 15, "1")),
            patch.object(w, "inventory_progress", side_effect=[
                ("six", 300, 360), ("six", 301, 360), ("six", 302, 360),
            ]),
            patch.object(w, "monotonic", side_effect=[0, 0, 0, 1]),
        ):
            result = await w._watch_channel(
                self.tw, channel, campaign, until=1,
                on_tick=lambda *args: ticks.append(args[2:]),
            )
        self.assertEqual(result, w.SLICE)
        self.assertEqual(ticks, [(301, 360), (302, 360)])

    async def test_exact_match_beats_partial_and_avoided_channels_are_excluded(self):
        self.live.return_value = [self.a, self.b]
        self.available.side_effect = [{"subscription"}, {"daily"}, {"subscription"}]
        self.assertEqual(await self.pick(), (self.b, self.daily))
        self.assertEqual(await self.pick({"SECOND"}), (self.a, self.daily))

    async def test_empty_answer_does_not_qualify(self):
        self.available.return_value = set()
        self.assertIsNone(await self.pick())

    async def test_changed_game_is_rejected_before_playback(self):
        picked = await self.pick()
        self.assertIsNotNone(picked)
        other = w.Stream(self.a, "broadcast", "Other", "other")
        with patch.object(w, "stream_of", return_value=other), patch.object(w, "Playback") as play:
            self.assertEqual(await w._watch_channel(self.tw, *picked), w.OVER)
            play.assert_not_called()

    async def test_no_inventory_growth_does_not_loop_on_the_only_channel(self):
        store = Mock()
        store.held.return_value = {}
        stream = w.Stream(self.a, "broadcast", "Game", "game")
        with (
            patch.object(w, "game_slug", return_value="game"),
            patch.object(dr, "find_campaigns", return_value=[self.daily]),
            patch.object(w, "stream_of", return_value=stream),
            patch.object(w, "Playback", return_value=AsyncMock()) as play,
            patch.object(w, "current_progress", return_value=("quest", 907, 15, "1")),
            patch.object(w, "inventory_progress", return_value=("six", 300, 360)),
            patch.object(w.asyncio, "sleep"),
        ):
            self.assertEqual(await w.watch(self.tw, "Game", store=store), w.NO_CHANNEL)
        play.assert_called_once()
        store.session_tick.assert_not_called()
        self.assertTrue(all(not call.args[1] for call in store.record_uptime.call_args_list))

    async def test_allowlist_is_respected_even_when_the_directory_is_incomplete(self):
        self.daily.allowed_channels = ["second"]
        with patch.object(w, "stream_of") as stream:
            stream.return_value = None
            self.assertIsNone(await self.pick())
            stream.return_value = w.Stream(self.b, "broadcast", "Other", "other")
            self.assertIsNone(await self.pick())
            stream.return_value = w.Stream(self.b, "broadcast", "Game", "game")
            self.assertEqual(await self.pick(), (self.b, self.daily))
            self.assertIsNone(await self.pick({"Second"}))

    async def test_two_failed_probes_yield_to_planner_without_retrying_same_channel(self):
        self.live.return_value = [self.a, self.b, w.Channel("3", "third", "Third")]
        with (
            patch.object(w, "game_slug", return_value="game"),
            patch.object(dr, "find_campaigns", return_value=[self.daily]),
            patch.object(w, "current_progress", return_value=("quest", 907, 15, "2")),
            patch.object(w, "_watch_channel", side_effect=[w.STALE, w.STALE]) as watch,
            patch.object(w.asyncio, "sleep"),
        ):
            self.assertEqual(await w.watch(self.tw, "Game"), w.NO_CHANNEL)
        self.assertEqual([call.args[1].id for call in watch.await_args_list], ["2", "1"])


if __name__ == "__main__":
    unittest.main()
