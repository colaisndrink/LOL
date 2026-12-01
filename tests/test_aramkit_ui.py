"""Native UI regression tests; skip gracefully on machines without Tcl/Tk."""
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock

from app.ui.aramkit import AramKitPopup
from test_aramkit import fixture


class PopupTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)

    def tearDown(self):
        if hasattr(self, "root"):
            self.root.destroy()

    def wait_for(self, condition):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            self.root.update()
            if self.errors:
                self.fail(str(self.errors))
            if condition():
                return
            time.sleep(.02)
        self.fail("UI result timeout")

    def test_failure_is_visible_and_retry_recovers(self):
        data = fixture()
        client = Mock()
        client.load.side_effect = [RuntimeError("network unavailable"), data]
        client.load_single_augments.return_value = data.single
        popup = AramKitPopup(self.root, client, 22)
        self.wait_for(lambda: "network unavailable" in popup.status.get())
        self.assertFalse(popup.notebook.tabs())
        popup.load(22)
        self.wait_for(lambda: len(popup.notebook.tabs()) == 5)
        self.assertEqual(len(popup.core_table.rows), 1)
        popup.destroy()

    def test_detect_button_calls_client_detection_not_old_hero_reload(self):
        data = fixture()
        client = Mock()
        client.load.return_value = data
        client.load_single_augments.return_value = data.single
        detect = Mock()
        popup = AramKitPopup(self.root, client, 22, on_detect=detect)
        self.wait_for(lambda: len(popup.notebook.tabs()) == 5)
        popup.detect_button.invoke()
        detect.assert_called_once()
        self.assertEqual(client.load.call_count, 1)
        popup.set_detection_status("正在检测", busy=True)
        popup.detect_button.invoke()
        self.assertEqual(detect.call_count, 1)
        popup.set_detection_status("已同步")
        self.assertFalse(popup.detect_button.instate(["disabled"]))
        popup.destroy()

    def test_slow_old_hero_cannot_overwrite_new_hero(self):
        gate = threading.Event()
        started = threading.Event()
        old = fixture()
        old.detail["champion"]["id"] = 1
        new = fixture()
        client = Mock()

        def load(champion_id):
            if champion_id == 1:
                started.set()
                gate.wait(3)
                return old
            return new

        client.load.side_effect = load
        client.load_single_augments.return_value = new.single
        popup = AramKitPopup(self.root, client, 1)
        self.wait_for(started.is_set)
        popup.load(22)
        self.wait_for(lambda: popup.data is new)
        gate.set()
        self.wait_for(lambda: client.load_single_augments.call_count == 2)
        # Let the UI drain the stale worker result.
        self.wait_for(lambda: popup._results.empty())
        self.assertEqual(popup.data.champion_id, 22)
        self.assertEqual(len(popup.notebook.tabs()), 5)
        popup.destroy()

    def test_missing_single_augment_data_does_not_hide_main_stats(self):
        data = fixture()
        data.single = None
        client = Mock()
        client.load.return_value = data
        client.load_single_augments.side_effect = RuntimeError("offline")
        popup = AramKitPopup(self.root, client, 22)
        self.wait_for(lambda: popup.data is not None and hasattr(popup, "search_hint")
                      and "加载失败" in popup.search_hint.get())
        self.assertEqual(len(popup.notebook.tabs()), 5)
        self.assertEqual(len(popup.aug_table.rows), 2)
        popup.destroy()


if __name__ == "__main__":
    unittest.main()
