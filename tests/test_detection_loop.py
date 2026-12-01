"""Exercise real Tk timers, worker handoff and popup switching, with fake LCU I/O."""
import gc
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.ui.desktop import LolDesktopApp, _live_context
from test_aramkit import fixture


class DetectionLoopTests(unittest.TestCase):
    def test_lost_connection_rediscovers_once_and_ignores_old_client(self):
        payload = {"client": self.app._client, "connection_lost": True, "failed": True}
        self.app._handle_live_result(payload)
        self.app.refresh_all.assert_called_once_with("connect")
        self.app._handle_live_result(payload)
        self.app.refresh_all.assert_called_once()
        self.app._reconnect_after = 0
        self.app._client = object()
        self.app._handle_live_result(payload)
        self.app.refresh_all.assert_called_once()

    def setUp(self):
        gc.collect()
        # Tk variables from previous test roots must be collected on the UI thread.
        gc.disable()
        self.addCleanup(gc.enable)
        self.startup = patch.object(LolDesktopApp, "refresh_all")
        self.startup.start()
        self.addCleanup(self.startup.stop)
        try:
            self.app = LolDesktopApp()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.app.withdraw()
        self.app._client = SimpleNamespace(credentials=object())
        self.app._current_puuid = "me"
        self.hero = 22
        self.transport = Mock()
        self.transport.get.side_effect = self.reply
        self.probe = patch("app.ui.desktop.LcuClient", return_value=self.transport)
        self.probe.start()
        self.addCleanup(self.probe.stop)
        self.data_client = Mock()
        self.data_client.load.side_effect = self.data
        self.data_client.load_single_augments.return_value = {"builds": []}
        self.app._aramkit_client = self.data_client

    def tearDown(self):
        if hasattr(self, "app"):
            if self.app._aramkit_popup is not None:
                self.app._aramkit_popup.destroy()
                self.app._aramkit_popup = None
            for timer in self.app.tk.splitlist(self.app.tk.call("after", "info")):
                self.app.after_cancel(timer)
            self.app._icon_pool.shutdown(wait=False)
            self.app.destroy()

    def data(self, champion_id):
        data = fixture()
        data.detail["champion"]["id"] = champion_id
        data.resources["champions"][str(champion_id)] = {"name": f"Hero {champion_id}"}
        return data

    def reply(self, path):
        if path.endswith("current-summoner"):
            return {"summonerId": 7, "puuid": "me"}
        if path.endswith("current-champion"):
            return self.hero
        if "champ-select" in path:
            return {"myTeam": [{"cellId": 0, "championId": self.hero}], "localPlayerCellId": 0}
        return {"phase": "ChampSelect", "gameData": {"queue": {"id": 2400}, "gameId": 12}}

    def wait_for(self, predicate):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            self.app.update()
            if predicate():
                return
            time.sleep(.01)
        self.fail(self.app.status_var.get())

    def ready(self):
        popup = self.app._aramkit_popup
        return popup is not None and popup.data is not None and popup.data.champion_id == self.hero

    def test_timer_and_manual_button_switch_actual_popup(self):
        self.app._start_live_polling()
        self.wait_for(self.ready)
        self.hero = 99
        popup = self.app._aramkit_popup
        popup.detect_button.invoke()
        self.wait_for(lambda: self.ready() and not popup.detect_button.instate(["disabled"]))
        self.assertIs(self.app._aramkit_popup, popup)
        self.assertEqual(popup.champion_id, 99)
        self.hero = 55
        # Advance the scheduled poll without a five-second sleep.
        self.app.after_cancel(self.app._live_poll_after)
        self.app._poll_live_context()
        self.wait_for(self.ready)
        self.assertEqual(popup.champion_id, 55)

    def test_main_render_exception_does_not_stop_detection(self):
        self.app._render_detail = Mock(side_effect=ValueError("bad rendering payload"))
        self.app._queue.put(("detail", {}))
        self.app._detect_current_hero()
        self.wait_for(self.ready)
        self.hero = 99
        self.app._aramkit_popup.detect_button.invoke()
        self.wait_for(self.ready)
        self.assertEqual(self.app._aramkit_popup.champion_id, 99)

    def test_apply_failure_recovers_button_and_next_request(self):
        self.app._detect_current_hero()
        self.wait_for(self.ready)
        popup = self.app._aramkit_popup
        with patch.object(self.app, "_apply_live_context", side_effect=ValueError("bad context")):
            popup.detect_button.invoke()
            self.wait_for(lambda: "同步英雄失败" in popup.detection_status.get())
            self.assertFalse(popup.detect_button.instate(["disabled"]))
        self.hero = 99
        popup.detect_button.invoke()
        self.wait_for(self.ready)

    def test_timeout_releases_button_and_discards_late_result(self):
        self.app._detect_current_hero()
        self.wait_for(self.ready)
        popup = self.app._aramkit_popup
        gate = threading.Event()
        original = self.reply
        self.transport.get.side_effect = lambda p: (gate.wait(3), original(p))[1]
        try:
            popup.detect_button.invoke()
            request_id = self.app._live_request_id
            self.app.after_cancel(self.app._live_timeout_after)
            self.app._live_request_timeout(request_id)
            self.assertFalse(popup.detect_button.instate(["disabled"]))
            self.app._live_results.put({"request_id": request_id, "context": {"selected_champion_id": 999}})
            self.wait_for(lambda: self.app._live_results.empty())
            self.assertEqual(popup.champion_id, 22)
        finally:
            gate.set()
            self.wait_for(lambda: not self.app._live_results.empty())


class IdentityTests(unittest.TestCase):
    def test_missing_puuid_uses_summoner_id_in_game(self):
        flow = {"phase": "InProgress", "gameData": {"queue": {"id": 2400},
            "teamOne": [{"summonerId": 7, "championId": 22}],
            "playerChampionSelections": [{"summonerId": 7, "championId": 99}]}}
        self.assertEqual(_live_context(flow, None, "", "7")["selected_champion_id"], 99)

    def test_direct_champion_updates_stale_selection(self):
        flow = {"phase": "ChampSelect", "gameData": {"queue": {"id": 2400}}}
        select = {"myTeam": [{"championId": 22, "cellId": 0}], "localPlayerCellId": 0}
        self.assertEqual(_live_context(flow, select, "", None, 99)["selected_champion_id"], 99)


if __name__ == "__main__":
    unittest.main()
