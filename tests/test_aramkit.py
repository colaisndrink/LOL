import copy
import unittest
from unittest.mock import Mock

from app.aramkit import ChampionData, AramKitClient, AramKitError, benefit, page_slice
from app.ui.desktop import LolDesktopApp, _live_context, _selected_champion_id


def fixture():
    row = {"rank": 1, "id": 101, "winRate": .55, "pickRate": .1, "sampleCount": 100}
    profile = {"rank": 1, "winRate": .60, "itemSet": [{"id": 1}], "routes": []}
    return ChampionData({"version": "test"}, {
        "champion": {"id": 22, "stats": {"winRate": .5}},
        "augments": {"all": [dict(row), dict(row, rank=2, id=102)],
                     "stages": {"1": [dict(row, winRate=.57)], "2": []}},
        "builds": {"unfiltered": {"archetypes": [{"key": "ad", "rank": 1, "profiles": [profile]}]}},
        "items": {"unfiltered": {"all": [dict(row)]}},
    }, {"champions": {"22": {"name": "艾希", "balance": {"modifiers": [
        {"key": "damageTaken", "unit": "percent", "value": -.1}],
        "abilityChanges": [{"key": "W", "ability": "万箭齐发", "lines": ["冷却时间调整"]}]}}},
        "augments": {"101": {"name": "黄金海克斯", "rarity": "gold"},
                     "102": {"name": "棱彩海克斯", "rarity": "prismatic"}},
        "items": {"1": {"name": "装备"}}, "archetypes": {"ad": {"name": "AD"}}},
        {"builds": [{"augmentId": 101, "archetypes": [{"key": "ap", "rank": 1,
            "profiles": [dict(profile, itemSet=[{"id": 2}])]}]}]})


class DataTests(unittest.TestCase):
    def test_stage_rarity_uses_stage_specific_rates(self):
        data = fixture()
        self.assertEqual(data.augments("gold", "1")[0]["winRate"], .57)
        self.assertEqual(data.augments("prismatic", "1"), [])
        self.assertEqual(data.augments("gold", "2"), [])
        self.assertEqual(len(data.augments()), 2)

    def test_pagination_clamps_after_filter(self):
        rows, page, pages = page_slice(list(range(23)), 3)
        self.assertEqual((rows, page, pages), ([20, 21, 22], 3, 3))
        self.assertEqual(page_slice([], 50), ([], 1, 1))
        self.assertEqual(page_slice(list(range(3)), 4), ([0, 1, 2], 1, 1))

    def test_augment_scope_does_not_fall_back_to_all_samples(self):
        data = fixture()
        self.assertEqual(data.profiles("ap", "101")[0]["itemSet"], [{"id": 2}])
        self.assertEqual(data.profiles("ad", "101"), [])
        self.assertEqual(data.profiles("ad", "999"), [])
        self.assertEqual(data.search_augments("黄金"), [("101", "黄金海克斯")])
        self.assertEqual(data.search_augments("不存在"), [])

    def test_benefit_and_balance(self):
        self.assertEqual(benefit({"winRate": .55}, .5), "+5.00")
        self.assertEqual(benefit({"winRate": .55}, .6), "-5.00")
        self.assertEqual(benefit({}, .5), "—")
        self.assertIn("承受伤害：-10%", fixture().balance_text())
        self.assertIn("冷却时间调整", fixture().balance_text())

    def test_latest_version_selected_by_name(self):
        client = AramKitClient()
        client._get = Mock(return_value={"latest": "new", "versions": [
            {"version": "old"}, {"version": "new", "dataPath": "data/new", "resourcePath": "resources/new"}]})
        self.assertEqual(client.version()["version"], "new")
        client.version()
        self.assertEqual(client._get.call_count, 1)

    def test_unsafe_paths_rejected(self):
        for path in ("../secret", "https://example.com", "/secret"):
            with self.assertRaises(AramKitError):
                AramKitClient()._get(path)


class DetectionTests(unittest.TestCase):
    def setUp(self):
        self.flow = {"phase": "ChampSelect", "gameData": {"queue": {"id": 2400}, "gameId": 12}}
        self.select = {"localPlayerCellId": 2, "myTeam": [
            {"cellId": 1, "puuid": "other", "championId": 1},
            {"cellId": 2, "puuid": "me", "championId": 22}]}

    def test_queue_fallback_even_with_champ_select_participants(self):
        context = _live_context(self.flow, self.select, "me")
        self.assertEqual(context["queue_id"], 2400)
        self.assertEqual(context["selected_champion_id"], 22)

    def test_in_game_selection_and_end(self):
        flow = copy.deepcopy(self.flow)
        flow["phase"] = "InProgress"
        flow["gameData"]["teamOne"] = [{"puuid": "me", "championId": 0}]
        flow["gameData"]["playerChampionSelections"] = [{"puuid": "me", "championId": 22}]
        self.assertEqual(_live_context(flow, {"error": "404"}, "me")["selected_champion_id"], 22)
        flow["phase"] = "EndOfGame"
        self.assertIsNone(_live_context(flow, self.select, "me"))
        self.assertIsNone(_live_context({"error": "offline"}, {"error": "404"}, "me"))

    def test_missing_identity_never_selects_first_teammate(self):
        self.assertIsNone(_selected_champion_id({"myTeam": [{"championId": 99}]}, ""))

    def test_active_game_ignores_old_champ_select_and_team_roster(self):
        self.flow["phase"] = "InProgress"
        self.flow["gameData"]["teamOne"] = [{"puuid": "me", "championId": 22}]
        self.flow["gameData"]["playerChampionSelections"] = [{"puuid": "me", "championId": 99}]
        context = _live_context(self.flow, self.select, "me")
        self.assertEqual(context["selected_champion_id"], 99)

    def test_selecting_prefers_current_selection_over_previous_game(self):
        self.flow["gameData"]["playerChampionSelections"] = [{"puuid": "me", "championId": 99}]
        self.assertEqual(_live_context(self.flow, self.select, "me")["selected_champion_id"], 22)

    def test_manual_detect_waits_for_busy_poll_then_makes_fresh_request(self):
        app = Mock()
        app._client = object()
        app._live_poll_busy = True
        app._manual_hero_pending = False
        LolDesktopApp._detect_current_hero(app)
        self.assertTrue(app._manual_hero_pending)
        app._request_live_context.assert_not_called()
        LolDesktopApp._handle_live_result(app, {"client": app._client, "failed": True})
        app._detect_current_hero.assert_called_once()
        self.assertFalse(app._manual_hero_pending)
        LolDesktopApp._detect_current_hero(app)
        app._request_live_context.assert_called_once_with(manual=True)

    def test_manual_failure_keeps_existing_hero_data(self):
        app = Mock()
        app._manual_hero_pending = False
        LolDesktopApp._handle_live_result(app, {"client": app._client, "failed": True, "manual": True})
        app._apply_live_context.assert_not_called()
        app._open_aramkit.assert_not_called()
        self.assertIn("检测失败", app._set_hero_detection_status.call_args.args[0])

    def test_manual_result_applies_current_hero_and_opens_data(self):
        app = Mock()
        app._manual_hero_pending = False
        app._champion_names = {22: "艾希"}
        context = _live_context(self.flow, self.select, "me")
        LolDesktopApp._handle_live_result(app, {"client": app._client, "failed": False,
                                               "manual": True, "context": context})
        app._apply_live_context.assert_called_once_with(context)
        app._open_aramkit.assert_called_once()
        self.assertIn("艾希", app._set_hero_detection_status.call_args.args[0])

    def test_popup_dedup_change_champion_and_new_game(self):
        # Exercise the real dispatch method without Tk or an actual League client.
        app = Mock()
        app._aramkit_key = None
        context = _live_context(self.flow, self.select, "me")
        app._live_signature = ""
        LolDesktopApp._apply_live_context(app, context)
        LolDesktopApp._apply_live_context(app, dict(context, phase="InProgress"))
        self.assertEqual(app._open_aramkit.call_count, 1)
        LolDesktopApp._apply_live_context(app, dict(context, selected_champion_id=1))
        self.assertEqual(app._open_aramkit.call_count, 2)
        LolDesktopApp._apply_live_context(app, None)
        LolDesktopApp._apply_live_context(app, context)
        self.assertEqual(app._open_aramkit.call_count, 3)

    def test_game_id_becomes_known_without_reopening(self):
        app = Mock()
        context = _live_context(self.flow, self.select, "me")
        app._aramkit_key = (None, 22)
        from app.ui.desktop import _live_signature
        app._live_signature = _live_signature(context)
        LolDesktopApp._apply_live_context(app, context)
        app._open_aramkit.assert_not_called()
        self.assertEqual(app._aramkit_key, (12, 22))

    def test_normal_aram_never_opens_stats_popup(self):
        app = Mock()
        context = dict(_live_context(self.flow, self.select, "me"), queue_id=450)
        from app.ui.desktop import _live_signature
        app._live_signature = _live_signature(context)
        LolDesktopApp._apply_live_context(app, context)
        app._open_aramkit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
