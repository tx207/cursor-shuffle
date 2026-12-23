"""The window leaving the tray and the schedule to the agent, and taking them back."""

from __future__ import annotations

import time
import unittest
from unittest.mock import Mock, patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication, QDialog

from cursor_shuffle.core.randomizer import default_settings
from cursor_shuffle.ui import MainWindow


class HandOverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def window(self, resumed: dict | None = None, **changes) -> MainWindow:
        settings = default_settings()
        settings.update(language="en", blz_guide_seen=True, random_included_initialized=True,
                        close_behavior="tray", **changes)
        self.settings = settings
        for patcher in (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh"),
            patch("cursor_shuffle.core.agent.available", return_value=True),
            patch("cursor_shuffle.core.agent.is_running", return_value=False),
            patch("cursor_shuffle.core.agent.write_tray_themes"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, patcher in (
            ("start", patch("cursor_shuffle.core.agent.start", return_value=True)),
            ("quit", patch.object(QApplication, "quit")),
        ):
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        window = MainWindow(start_hidden=True, resumed=resumed)

        def close() -> None:
            window._hand_over_timer.stop()
            window._quitting = True
            window.close()
            window.deleteLater()

        self.addCleanup(close)
        # Leftovers of the construction that the hand-over would wait for.
        window._background_tasks.clear()
        window._update_check_task = None
        window._startup_work_due = 0.0  # Windows also checks for updates
        return window

    def test_closing_to_the_tray_hands_over(self) -> None:
        window = self.window()
        window.tray = Mock(isVisible=Mock(return_value=True))
        window.show()
        window.close()
        self.assertFalse(window.isVisible())
        self.assertTrue(window._hand_over_timer.isActive())
        window._hand_over_to_agent()
        self.start.assert_called_once_with(resume=True, next_ts=window._next_random_ts)
        self.assertGreater(window._next_random_ts, time.time())
        self.assertTrue(window._quitting)
        self.quit.assert_called_once_with()

    def test_the_window_stays_when_the_agent_cannot_take_over(self) -> None:
        window = self.window()
        self.start.return_value = False
        window._hand_over_to_agent()
        self.quit.assert_not_called()
        self.assertFalse(window._quitting)
        self.assertTrue(window.ipc_server.isListening())

    def test_nothing_is_cut_short(self) -> None:
        window = self.window()
        window.show()
        window._hand_over_to_agent()  # visible again: nothing to do
        self.assertFalse(window._hand_over_timer.isActive())
        window.hide()
        dialog = QDialog(window)
        dialog.show()
        window._hand_over_to_agent()
        self.assertTrue(window._hand_over_timer.isActive())
        dialog.close()
        window._apply_in_progress = True
        window._hand_over_to_agent()
        window._apply_in_progress = False
        with patch("cursor_shuffle.core.agent.is_running", return_value=True):
            window._hand_over_to_agent()  # an old agent is still busy
        self.start.assert_not_called()

    def test_a_pending_startup_shuffle_keeps_the_window(self) -> None:
        with patch.object(MainWindow, "randomize"):
            window = self.window(shuffle_triggers=["startup"], startup_delay_seconds=0)
            window.restore_schedule()
            window._hand_over_to_agent()
            self.start.assert_not_called()
            self.assertTrue(window._hand_over_timer.isActive())
            self.app.processEvents()  # the shuffle runs
        window._startup_work_due = 0.0  # its margin has passed
        window._hand_over_to_agent()
        self.start.assert_called_once()

    def test_taking_over_continues_the_countdown_and_the_click_count(self) -> None:
        due = int(time.time()) + 100
        changes = {"shuffle_triggers": ["timer", "clicks", "startup"], "startup_delay_seconds": 0}
        # Earlier tests may leave timers behind, so look at which window calls.
        with patch.object(MainWindow, "randomize", autospec=True) as randomize:
            fresh = self.window(**changes)
            window = self.window(resumed={"next": due, "clicks": 4}, **changes)
            self.app.processEvents()
        started = [c.args[0] for c in randomize.call_args_list]
        self.assertIn(fresh, started)
        self.assertNotIn(window, started)
        self.assertEqual(self.settings["shuffle_click_counter"], 4)
        self.assertAlmostEqual(window._next_random_ts, due, delta=2)


if __name__ == "__main__":
    unittest.main()
