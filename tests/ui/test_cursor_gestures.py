"""Hide-while-typing and shake-to-locate pointer gestures."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QCursor, QKeyEvent, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from cursor_shuffle.ui import MainWindow
from cursor_shuffle.ui.components.cursor_overrides import (
    CursorOverrideManager,
    ShakeCursorEnlarger,
    ShakeDetector,
    TypingCursorHider,
    default_enlarged_arrow_cursor,
    enlarged_cursor_for_theme,
)


def _big_cursor(width: int = 112) -> QCursor:
    pixmap = QPixmap(width, width)
    pixmap.fill(Qt.GlobalColor.transparent)
    return QCursor(pixmap, 0, 0)


def _write_solid_xcursor(path: Path, size: int = 16) -> None:
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
    toc = struct.pack("<III", 0xFFFD0002, size, 28)
    chunk = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, size, 1, size, size, 2, 2, 50)
    path.write_bytes(header + toc + chunk + b"\x00\x80\xff\xff" * (size * size))


class ShakeDetectorTests(unittest.TestCase):
    def test_fast_straight_move_is_not_a_shake(self) -> None:
        detector = ShakeDetector()
        results = [detector.feed(i * 100, 0, i * 16) for i in range(12)]
        self.assertFalse(any(results))

    def test_vigorous_back_and_forth_is_a_shake(self) -> None:
        detector = ShakeDetector()
        result = False
        for index in range(10):
            result = detector.feed(200 if index % 2 else 0, 0, index * 16)
        self.assertTrue(result)

    def test_slow_back_and_forth_is_not_a_shake(self) -> None:
        detector = ShakeDetector()
        results = [
            detector.feed(150 if index % 2 else 0, 0, index * 150) for index in range(10)
        ]
        self.assertFalse(any(results))

    def test_time_going_backwards_starts_over(self) -> None:
        detector = ShakeDetector()
        detector.feed(0, 0, 1000)
        detector.feed(500, 0, 1016)
        detector.feed(0, 0, 100)  # clock moved backwards: samples are dropped
        self.assertEqual(len(detector), 1)


class _GestureCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        # A failed assertion must not leak an override into the next test.
        for _ in range(4):
            if QApplication.overrideCursor() is None:
                break
            QApplication.restoreOverrideCursor()
        super().tearDown()


class CursorOverrideManagerTests(_GestureCase):
    def test_owner_priorities_and_final_restore(self) -> None:
        manager = CursorOverrideManager(big_cursor_provider=lambda: _big_cursor())
        self.addCleanup(manager.release_all)

        manager.set_typing_hidden(True)
        self.assertEqual(QApplication.overrideCursor().shape(), Qt.CursorShape.BlankCursor)

        manager.set_shake_enlarged(True)
        self.assertEqual(QApplication.overrideCursor().pixmap().width(), 112)

        manager.set_preview_cursor(QCursor(Qt.CursorShape.ArrowCursor))
        self.assertEqual(QApplication.overrideCursor().shape(), Qt.CursorShape.ArrowCursor)
        self.assertTrue(QApplication.overrideCursor().pixmap().isNull())

        manager.set_preview_cursor(None)
        self.assertEqual(QApplication.overrideCursor().pixmap().width(), 112)

        manager.set_shake_enlarged(False)
        self.assertEqual(QApplication.overrideCursor().shape(), Qt.CursorShape.BlankCursor)

        manager.release_all()
        self.assertIsNone(QApplication.overrideCursor())


class TypingCursorHiderTests(_GestureCase):
    def _make_hider(self, *, delay_ms: int = 300, enabled: bool = True):
        host = QWidget()
        edit = QLineEdit(host)
        host.resize(300, 80)
        host.show()
        self.app.processEvents()
        manager = CursorOverrideManager(host)
        hider = TypingCursorHider(manager, host, enabled=enabled, delay_ms=delay_ms)
        self.addCleanup(host.close)
        self.addCleanup(manager.release_all)
        return host, edit, manager, hider

    def test_typing_hides_then_waits_before_showing_again(self) -> None:
        _host, edit, manager, _hider = self._make_hider()
        edit.setFocus()
        self.app.processEvents()

        QTest.keyClick(edit, Qt.Key.Key_A)
        self.assertTrue(manager.typing_hidden)
        self.assertEqual(QApplication.overrideCursor().shape(), Qt.CursorShape.BlankCursor)

        # Not back at once: the short wait runs from the last keypress.
        QTest.qWait(120)
        self.assertTrue(manager.typing_hidden)

        QTest.qWait(400)
        self.assertFalse(manager.typing_hidden)
        self.assertIsNone(QApplication.overrideCursor())

    def test_modifier_only_press_does_not_hide(self) -> None:
        _host, edit, manager, hider = self._make_hider()
        edit.setFocus()
        self.app.processEvents()
        hider.eventFilter(
            edit,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier),
        )
        self.assertFalse(manager.typing_hidden)

    def test_read_only_field_does_not_track_typing(self) -> None:
        _host, edit, manager, _hider = self._make_hider()
        edit.setReadOnly(True)
        edit.setFocus()
        self.app.processEvents()
        QTest.keyClick(edit, Qt.Key.Key_A)
        self.assertFalse(manager.typing_hidden)

    def test_disabling_restores_the_pointer_at_once(self) -> None:
        _host, _edit, manager, hider = self._make_hider()
        hider.note_typing()
        self.assertTrue(manager.typing_hidden)
        hider.set_enabled(False)
        self.assertFalse(manager.typing_hidden)
        self.assertIsNone(QApplication.overrideCursor())
        hider.note_typing()
        self.assertFalse(manager.typing_hidden)


class ShakeCursorEnlargerTests(_GestureCase):
    def _make_enlarger(self, *, enabled: bool = True):
        host = QWidget()
        manager = CursorOverrideManager(host, big_cursor_provider=lambda: _big_cursor())
        enlarger = ShakeCursorEnlarger(
            manager, host, enabled=enabled, window=host, hold_ms=150
        )
        self.addCleanup(manager.release_all)
        return manager, enlarger

    def _shake(self, enlarger: ShakeCursorEnlarger) -> bool:
        result = False
        for index in range(10):
            result = enlarger.feed_position(200 if index % 2 else 0, 0, index * 16)
        return result

    def test_shake_enlarges_then_shrinks_after_the_hold(self) -> None:
        manager, enlarger = self._make_enlarger()
        self.assertTrue(self._shake(enlarger))
        self.assertTrue(manager.shake_enlarged)
        self.assertEqual(QApplication.overrideCursor().pixmap().width(), 112)

        QTest.qWait(250)
        self.assertFalse(manager.shake_enlarged)
        self.assertEqual(len(enlarger.detector), 0)
        self.assertIsNone(QApplication.overrideCursor())

    def test_stationary_polling_does_not_keep_the_pointer_enlarged(self) -> None:
        manager, enlarger = self._make_enlarger()
        self.assertTrue(self._shake(enlarger))
        # Polling a pointer that has not moved must not restart the hold
        # timer forever; the enlarged pointer still shrinks on schedule.
        enlarger._last_poll_pos = (QCursor.pos().x(), QCursor.pos().y())
        for _ in range(12):
            QTest.qWait(30)
            enlarger._poll_cursor()
        self.assertFalse(manager.shake_enlarged)

    def test_polling_ignores_a_minimized_window(self) -> None:
        # The --background fallback starts minimized behind the tray, and a
        # minimized window still reports isVisible(); polling must not watch
        # pointer moves that belong to other applications.
        host = QWidget()
        host.resize(200, 100)
        host.showMinimized()
        self.app.processEvents()
        self.addCleanup(host.close)
        manager = CursorOverrideManager(host, big_cursor_provider=lambda: _big_cursor())
        self.addCleanup(manager.release_all)
        enlarger = ShakeCursorEnlarger(manager, host, window=host, hold_ms=150)
        for _ in range(5):
            enlarger._poll_cursor()
        self.assertEqual(len(enlarger.detector), 0)
        self.assertFalse(manager.shake_enlarged)

    def test_disabled_enlarger_ignores_shakes_and_shrinks_at_once(self) -> None:
        manager, enlarger = self._make_enlarger()
        self.assertTrue(self._shake(enlarger))
        enlarger.set_enabled(False)
        self.assertFalse(manager.shake_enlarged)

        other_manager, other = self._make_enlarger(enabled=False)
        self.addCleanup(other_manager.release_all)
        self.assertFalse(self._shake(other))
        self.assertFalse(other_manager.shake_enlarged)


class EnlargedCursorTests(_GestureCase):
    def test_fallback_arrow_has_the_requested_size(self) -> None:
        cursor = default_enlarged_arrow_cursor(96)
        self.assertEqual(cursor.pixmap().width(), 96)
        self.assertEqual(cursor.pixmap().height(), 96)
        self.assertLessEqual(cursor.hotSpot().x(), 96)
        self.assertLessEqual(cursor.hotSpot().y(), 96)

    def test_theme_cursor_is_scaled_with_its_hotspot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _write_solid_xcursor(Path(tmp) / "default")
            cursor = enlarged_cursor_for_theme(tmp)
        self.assertIsNotNone(cursor)
        self.assertEqual(cursor.pixmap().width(), 112)
        # The 16px frame's hotspot (2, 2) scales by the same 7x factor.
        self.assertEqual((cursor.hotSpot().x(), cursor.hotSpot().y()), (14, 14))

    def test_missing_theme_falls_back_to_none(self) -> None:
        self.assertIsNone(enlarged_cursor_for_theme("/definitely/not/a/theme"))


class TrayGestureStabilityTests(_GestureCase):
    """Hide to the tray (where the Rust agent takes over) and back again."""

    def _make_window(self) -> MainWindow:
        from cursor_shuffle.core.randomizer import default_settings

        settings = default_settings()
        settings.update(
            {
                "language": "en",
                "appearance": "dark",
                "random_included_initialized": True,
                "blz_guide_seen": True,
                "close_behavior": "tray",
            }
        )
        patchers = (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh"),
            patch.object(QApplication, "quit"),
        )
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        window = MainWindow(start_hidden=True)

        def close() -> None:
            window._hand_over_timer.stop()
            window._quitting = True
            window.close()
            window.deleteLater()

        self.addCleanup(close)
        window._background_tasks.clear()
        window._update_check_task = None
        window._startup_work_due = 0.0
        return window

    @staticmethod
    def _shake(window: MainWindow) -> None:
        for index in range(10):
            window._shake_cursor_enlarger.feed_position(200 if index % 2 else 0, 0)

    def test_hide_to_tray_and_back_leaves_no_stuck_cursor_or_timer(self) -> None:
        window = self._make_window()
        window.show()
        self.app.processEvents()
        enlarger = window._shake_cursor_enlarger
        self.assertTrue(enlarger._poll_timer.isActive())

        window._typing_cursor_hider.note_typing()
        self._shake(window)
        self.assertTrue(window._cursor_overrides.typing_hidden)
        self.assertTrue(window._cursor_overrides.shake_enlarged)
        self.assertIsNotNone(QApplication.overrideCursor())

        # Closing to the tray hands the tray to the Rust agent; nothing of
        # the gestures may survive into the hidden (or handed-over) process.
        window.hide()
        self.app.processEvents()
        self.assertIsNone(QApplication.overrideCursor())
        self.assertFalse(window._cursor_overrides.typing_hidden)
        self.assertFalse(window._cursor_overrides.shake_enlarged)
        self.assertFalse(enlarger._poll_timer.isActive())

        # Taking the window back from the tray restarts both gestures.
        window.show()
        self.app.processEvents()
        self.assertTrue(enlarger._poll_timer.isActive())
        window._typing_cursor_hider.note_typing()
        self.assertTrue(window._cursor_overrides.typing_hidden)
        self._shake(window)
        self.assertTrue(window._cursor_overrides.shake_enlarged)

    def test_quit_from_the_tray_releases_the_gestures(self) -> None:
        window = self._make_window()
        window.show()
        self.app.processEvents()
        window._typing_cursor_hider.note_typing()
        self._shake(window)
        self.assertIsNotNone(QApplication.overrideCursor())

        window._quit_application()
        self.assertIsNone(QApplication.overrideCursor())
        self.assertFalse(window._cursor_overrides.typing_hidden)
        self.assertFalse(window._cursor_overrides.shake_enlarged)
        self.assertFalse(window._shake_cursor_enlarger._poll_timer.isActive())


class MainWindowGestureSettingsTests(_GestureCase):
    def _make_window(self) -> MainWindow:
        from cursor_shuffle.core.randomizer import default_settings

        settings = default_settings()
        settings.update(
            {
                "language": "en",
                "appearance": "dark",
                "random_included_initialized": True,
            }
        )
        patchers = (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh"),
        )
        for patcher in patchers:
            patcher.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(patchers)])
        window = MainWindow(start_hidden=True)
        self.addCleanup(window.close)
        return window

    def test_both_gestures_default_on_and_are_wired_to_settings(self) -> None:
        window = self._make_window()
        self.assertTrue(window.hide_cursor_typing_toggle.isChecked())
        self.assertTrue(window.shake_cursor_enlarge_toggle.isChecked())
        self.assertEqual(window.typing_cursor_delay_spin.value(), 1500)
        self.assertTrue(window.typing_cursor_delay_spin.isEnabled())
        self.assertTrue(window._typing_cursor_hider.enabled)
        self.assertTrue(window._shake_cursor_enlarger.enabled)

        window.hide_cursor_typing_toggle.setChecked(False)
        self.assertIs(window.settings["hide_cursor_while_typing"], False)
        self.assertFalse(window.typing_cursor_delay_spin.isEnabled())
        self.assertFalse(window._typing_cursor_hider.enabled)

        window.typing_cursor_delay_spin.setValue(500)
        self.assertEqual(window.settings["typing_cursor_delay_ms"], 500)
        self.assertEqual(window._typing_cursor_hider.delay_ms, 500)

        window.shake_cursor_enlarge_toggle.setChecked(False)
        self.assertIs(window.settings["shake_cursor_enlarge"], False)
        self.assertFalse(window._shake_cursor_enlarger.enabled)


if __name__ == "__main__":
    unittest.main()
