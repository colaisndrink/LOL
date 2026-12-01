import gc
import queue
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from app.lcu.matches import extract_games
from app.ui.desktop import (LolDesktopApp, _normalize_matches, _extract_detail_participants,
                            _participant_name, _average_kda)


def game(game_id=12):
    return {"gameId": game_id, "gameCreation": 1700000000000, "gameDuration": 900, "queueId": 2400,
            "participants": [
                {"participantId": 1, "puuid": "other", "championId": 1, "kills": 1, "deaths": 2, "assists": 3},
                {"participantId": 2, "puuid": "target", "championId": 22, "teamId": 100,
                 "kills": 7, "deaths": 2, "assists": 9, "win": True, "totalDamageDealtToChampions": 12345}],
            "participantIdentities": [{"participantId": "2", "player": {"puuid": "target", "gameName": "Player", "tagLine": "CN"}}]}


class HistoryParsingTests(unittest.TestCase):
    def test_supported_list_shapes_and_flat_stats(self):
        for data in ([game()], {"games": [game()]}, {"matches": [game()]},
                     {"games": {"games": [game()]}}, {"data": {"games": [{"info": game()}]}}):
            rows = _normalize_matches(data, "target")
            self.assertEqual(rows[0]["kills"], 7)
            self.assertEqual(rows[0]["duration"], "15:00")
            self.assertTrue(rows[0]["win"])

    def test_no_identity_match_never_displays_teammate_stats(self):
        row = _normalize_matches({"games": [game()]}, "missing")[0]
        self.assertEqual(row["kills"], "—")
        self.assertIsNone(row["win"])
        self.assertIsNone(_average_kda([row]))

    def test_string_participant_id_and_nested_detail(self):
        data = game()
        for p in data["participants"]:
            p.pop("puuid", None)
        rows = _normalize_matches({"games": [data]}, "target")
        self.assertEqual(rows[0]["champion_id"], 22)
        players = _extract_detail_participants({"game": {"info": data}})
        self.assertEqual(_participant_name(players[1]), "Player#CN")
        self.assertEqual(players[1]["stats"]["totalDamageDealtToChampions"], 12345)

    def test_unsupported_format_is_error_not_empty_history(self):
        self.assertIn("error", _normalize_matches({"unexpected": []}, "target"))
        self.assertIn("error", _normalize_matches({"errorCode": "FORBIDDEN"}, "target"))

    def test_bad_date_does_not_hide_whole_match_list(self):
        data = game()
        data["gameCreation"] = 10**30
        self.assertEqual(_normalize_matches({"games": [data]}, "target")[0]["created_at"], "-")


class HistoryWindowTests(unittest.TestCase):
    def test_rank_history_opens_for_selected_account_and_clears_on_switch(self):
        self.app._render_account({"puuid": "target", "gameName": "Target", "tagLine": "CN"},
            {"queueMap": {"RANKED_SOLO_5x5": {"tier": "GOLD", "division": "IV",
                "highestTier": "DIAMOND", "highestDivision": "II", "wins": 3, "losses": 1}}})
        self.assertIn("钻石", self.app.rank_tree.item("rank-0", "values")[1])
        self.app.rank_tree.selection_set("rank-0")
        self.app._open_rank_history()
        popup = self.app._rank_history_popup
        self.assertTrue(popup.winfo_exists())
        self.assertIn("Target", popup.title())
        self.app._render_account({"puuid": "self"}, {})
        self.assertFalse(popup.winfo_exists())
        self.assertEqual(self.app.rank_tree.item("rank-0", "values")[1], "暂无段位记录")

    def setUp(self):
        gc.collect()
        gc.disable()
        self.addCleanup(gc.enable)
        startup = patch.object(LolDesktopApp, "refresh_all")
        startup.start()
        self.addCleanup(startup.stop)
        try:
            self.app = LolDesktopApp()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.app.withdraw()
        self.app._client = Mock()
        self.app._account_puuid = "target"
        self.app._champion_icon = Mock(return_value=None)
        self.app._champion_icons_dir_text = Mock(return_value="test")
        self.profile_client = Mock()
        self.profile_client.summoner_by_puuid.return_value = None
        probe = patch("app.ui.desktop.LcuClient", return_value=self.profile_client)
        probe.start()
        self.addCleanup(probe.stop)

    def tearDown(self):
        if hasattr(self, "app"):
            for timer in self.app.tk.splitlist(self.app.tk.call("after", "info")):
                self.app.after_cancel(timer)
            self.app._icon_pool.shutdown(wait=False)
            self.app.destroy()

    def test_history_and_clicked_detail_populate_real_tables(self):
        self.app._client.full_match_history.return_value = {"games": [game()]}
        self.app._load_account_matches("target", True, self.app._client, 0)
        _, payload = self.app._queue.get_nowait()
        self.app._render_player(payload)
        values = self.app.match_tree.item("0", "values")
        self.assertEqual(values[0], "胜利")
        self.assertEqual(values[1], "7 / 2 / 9")
        self.app._client.game_detail.return_value = {"info": game()}
        self.app._load_match_detail(self.app._match_rows["0"], self.app._client, 0)
        _, payload = self.app._queue.get_nowait()
        self.app._render_detail(payload)
        self.assertEqual(len(self.app.detail_tree.get_children()), 2)
        self.assertEqual(self.app.detail_tree.item("detail-1", "values")[2], "Player#CN")
        self.assertEqual(self.app.detail_tree.item("detail-1", "values")[4], "12345")

    def test_empty_detail_cannot_replace_existing_summary(self):
        rows = _normalize_matches({"games": [game()]}, "target")
        self.app._client.game_detail.return_value = {}
        self.app._load_match_detail(rows[0], self.app._client, 0)
        _, payload = self.app._queue.get_nowait()
        self.app._render_detail(payload)
        self.assertEqual(len(self.app.detail_tree.get_children()), 2)

    def test_late_detail_cannot_overwrite_latest_selection(self):
        self.app._detail_request_id = 2
        row = _normalize_matches({"games": [game()]}, "target")[0]
        self.app._render_detail({"row": row, "detail": game(), "request_id": 1, "client": self.app._client})
        self.assertEqual(len(self.app.detail_tree.get_children()), 0)

    def test_private_marker_and_public_reset_do_not_change_player_identity(self):
        row = _normalize_matches({"games": [game()]}, "target")[0]
        self.app._render_detail({"row": row, "detail": game(), "client": self.app._client, "request_id": 0})
        payload = {"client": self.app._client, "request_id": 0, "row_id": "detail-1", "privacy": "PRIVATE"}
        self.app._render_player_privacy(payload)
        self.assertEqual(self.app.detail_tree.set("detail-1", "summoner"), "🔒 Player#CN")
        self.app._render_player_privacy(payload)
        self.assertEqual(self.app.detail_tree.set("detail-1", "summoner"), "🔒 Player#CN")
        self.app._render_player_privacy({**payload, "privacy": "PUBLIC", "request_id": -1})
        self.assertEqual(self.app.detail_tree.set("detail-1", "summoner"), "🔒 Player#CN")
        self.app._render_player_privacy({**payload, "privacy": "PUBLIC"})
        self.assertEqual(self.app.detail_tree.set("detail-1", "summoner"), "Player#CN")
        self.assertEqual(self.app._detail_rows["detail-1"]["puuid"], "target")

    def test_profile_lookup_checks_identity_and_uses_private_flag(self):
        self.profile_client.summoner_by_puuid.side_effect = lambda p: {"puuid": p, "privacy": "PRIVATE"}
        self.app._load_detail_privacy(_extract_detail_participants(game()), self.app._client, 0)
        results = [self.app._queue.get_nowait()[1] for _ in range(2)]
        self.assertTrue(all(p["privacy"] == "PRIVATE" for p in results))
        self.profile_client.summoner_by_puuid.side_effect = lambda p: {"puuid": "wrong", "privacy": "PRIVATE"}
        self.app._load_detail_privacy(_extract_detail_participants(game()), self.app._client, 0)
        self.assertTrue(self.app._queue.empty())

    def test_search_success_opens_history_and_stale_search_is_ignored(self):
        self.app._client.search_summoner.return_value = {"puuid": "new", "gameName": "Test", "tagLine": "123"}
        self.app._client.ranked_stats.return_value = {}
        self.app._load_player_account("", self.app._client, 0, "Test#123", True)
        _, payload = self.app._queue.get_nowait()
        self.app._begin_history_query = Mock()
        self.app._render_player({**payload, "player_request_id": -1})
        self.app._begin_history_query.assert_not_called()
        self.app._render_player(payload)
        self.assertEqual(self.app._account_puuid, "new")
        self.app._begin_history_query.assert_called_once_with("new", True)

    def test_failed_search_preserves_previous_account(self):
        self.app._render_player({"kind": "account", "summoner": {"error": "not found"},
                                 "player_request_id": 0, "client": self.app._client})
        self.assertEqual(self.app._account_puuid, "target")
        self.assertIn("not found", self.app.account_status_var.get())

    def test_same_account_old_history_request_is_discarded(self):
        self.app._history_request_id = 2
        self.app._render_player({"kind": "matches", "matches": {"games": [game()]},
                                 "puuid": "target", "request_id": 1, "client": self.app._client})
        self.assertEqual(len(self.app.match_tree.get_children()), 0)

    def test_startup_passes_enhanced_setting_without_waiting_for_history(self):
        client = self.app._client
        client.current_summoner.return_value = {"puuid": "target"}
        client.connection_info.return_value = {}
        with patch("app.ui.desktop.find_lockfile"), patch("app.ui.desktop.LcuClient", return_value=client):
            self.app._load_lcu_data(enhanced=True)
        client.full_match_history.assert_not_called()
        _, connected = self.app._queue.get_nowait()
        _, success = self.app._queue.get_nowait()
        self.assertTrue(success["enhanced"])
        self.assertTrue(success["matches"]["pending"])
