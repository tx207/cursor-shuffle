"""The app picker dialog: three ways, one validated commit."""

from __future__ import annotations

import time
import unittest
import unittest.mock
from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication, QDialog

from cursor_shuffle.core.app_picker import InstalledApp
from cursor_shuffle.ui.components.app_picker import AppPickerDialog


def make_app(name: str, app_id: str, detail: str = "") -> InstalledApp:
    return InstalledApp(display_name=name, app_id=app_id, detail=detail)


def wait_for(predicate, timeout_ms=4000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if predicate():
            return True
        QApplication.processEvents()
        time.sleep(0.01)
    return predicate()


class AppPickerDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_dialog(self, **kwargs):
        kwargs.setdefault("load_apps", lambda: [])
        kwargs.setdefault("is_windows", False)
        kwargs.setdefault("count_seconds", 1)
        kwargs.setdefault("tick_ms", 10)
        dialog = AppPickerDialog(parent=None, **kwargs)
        # Mirror production (exec() shows the dialog): isVisible() on a child
        # of a never-shown QDialog is always False.
        dialog.show()
        return dialog

    def _teardown(self, dialog):
        dialog.close()
        dialog.deleteLater()

    # -- three ways -------------------------------------------------------
    def test_manual_entry_commits_a_valid_identifier(self):
        dialog = self._make_dialog()
        self.addCleanup(self._teardown, dialog)
        seen: list[str] = []
        dialog.selected.connect(seen.append)
        dialog.manual_edit.setText("Firefox")
        dialog.use_btn.click()
        self.assertEqual(seen, ["firefox"])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_manual_entry_rejects_garbage(self):
        dialog = self._make_dialog()
        self.addCleanup(self._teardown, dialog)
        seen: list[str] = []
        dialog.selected.connect(seen.append)
        dialog.manual_edit.setText("a:/bad*name")
        dialog.use_btn.click()
        self.assertEqual(seen, [])
        self.assertTrue(dialog.invalid_lbl.isVisible())

    def test_pick_active_window_fills_the_field_after_countdown(self):
        dialog = self._make_dialog(
            focus_reader=lambda: ("firefox", "ok"), count_seconds=1, tick_ms=5
        )
        self.addCleanup(self._teardown, dialog)
        dialog.btn_pick.click()
        self.assertTrue(
            wait_for(lambda: dialog._count_remaining == 0),
            "countdown did not finish",
        )
        self.assertEqual(dialog.manual_edit.text(), "firefox")
        self.assertIn("firefox", dialog.status_lbl.text())
        self.assertFalse(dialog.status_lbl.text().lower().startswith("switch"))

    def test_pick_active_window_wayland_hint(self):
        dialog = self._make_dialog(
            focus_reader=lambda: (None, "wayland_unsupported"), count_seconds=1, tick_ms=5
        )
        self.addCleanup(self._teardown, dialog)
        dialog.btn_pick.click()
        self.assertTrue(wait_for(lambda: dialog._count_remaining == 0))
        self.assertEqual(dialog.manual_edit.text(), "")
        self.assertIn("Wayland", dialog.status_lbl.text())

    def test_pick_active_window_no_window_note(self):
        dialog = self._make_dialog(
            focus_reader=lambda: (None, "no_window"), count_seconds=1, tick_ms=5
        )
        self.addCleanup(self._teardown, dialog)
        dialog.btn_pick.click()
        self.assertTrue(wait_for(lambda: dialog._count_remaining == 0))
        self.assertEqual(dialog.manual_edit.text(), "")
        self.assertIn("No focused window", dialog.status_lbl.text())

    def test_pick_active_window_self_window_hint(self):
        dialog = self._make_dialog(
            focus_reader=lambda: (None, "self_window"), count_seconds=1, tick_ms=5
        )
        self.addCleanup(self._teardown, dialog)
        dialog.btn_pick.click()
        self.assertTrue(wait_for(lambda: dialog._count_remaining == 0))
        self.assertEqual(dialog.manual_edit.text(), "")
        self.assertIn("Cursor Shuffle's own window", dialog.status_lbl.text())

    def test_pick_active_window_never_fills_its_own_identifier(self):
        """A backend that reports Cursor Shuffle itself must not create a rule."""
        dialog = self._make_dialog(
            focus_reader=lambda: ("cursor-shuffle", "ok"), count_seconds=1, tick_ms=5
        )
        self.addCleanup(self._teardown, dialog)
        dialog.btn_pick.click()
        self.assertTrue(wait_for(lambda: dialog._count_remaining == 0))
        self.assertEqual(dialog.manual_edit.text(), "")
        self.assertIn("Cursor Shuffle's own window", dialog.status_lbl.text())

    def test_pick_active_window_unavailable_hint(self):
        dialog = self._make_dialog(
            focus_reader=lambda: (None, "unavailable"), count_seconds=1, tick_ms=5
        )
        self.addCleanup(self._teardown, dialog)
        dialog.btn_pick.click()
        self.assertTrue(wait_for(lambda: dialog._count_remaining == 0))
        self.assertEqual(dialog.manual_edit.text(), "")
        self.assertIn("could not be read", dialog.status_lbl.text())

    def test_read_foreground_status_survives_a_failing_backend(self):
        class BrokenBackend:
            def foreground_app_id(self):
                raise RuntimeError("no display")

        dialog = self._make_dialog(backend=BrokenBackend())
        self.addCleanup(self._teardown, dialog)
        self.assertEqual(dialog._read_foreground_status(), (None, "unavailable"))

    def test_dialog_without_a_translator_still_shows_real_text(self):
        dialog = self._make_dialog(i18n=None, focus_reader=lambda: (None, "self_window"))
        self.addCleanup(self._teardown, dialog)
        dialog._finish_pick()
        text = dialog.status_lbl.text()
        self.assertTrue(text)
        self.assertNotIn("app_picker_", text)

    def test_installed_list_loads_filters_and_select_fills_field(self):
        apps = [
            make_app("Firefox", "firefox", "firefox.desktop"),
            make_app("Visual Studio Code", "code", "code.desktop"),
            make_app("Terminal", "gnome-terminal", "terminal.desktop"),
        ]
        dialog = self._make_dialog(load_apps=lambda: apps)
        self.addCleanup(self._teardown, dialog)
        self.assertTrue(wait_for(lambda: dialog._apps_loaded), "app list did not load")
        self.assertEqual(dialog.apps_list.count(), 3)
        self.assertIn("3 apps", dialog.count_lbl.text())

        dialog.search_edit.setText("fire")
        self.assertEqual(dialog.apps_list.count(), 1)
        self.assertEqual(dialog.apps_list.item(0).text(), "Firefox")

        dialog.search_edit.setText("")
        # The list is sorted by display name (see dedupe_installed_apps):
        # Firefox, Terminal, Visual Studio Code — find VS Code by label.
        labels = [
            dialog.apps_list.item(row).text()
            for row in range(dialog.apps_list.count())
        ]
        dialog.apps_list.setCurrentRow(labels.index("Visual Studio Code"))
        self.assertEqual(dialog.manual_edit.text(), "code")
        self.assertIn("code", dialog.status_lbl.text())

    def test_installed_list_empty_state_is_honest(self):
        dialog = self._make_dialog(load_apps=lambda: [])
        self.addCleanup(self._teardown, dialog)
        self.assertTrue(wait_for(lambda: dialog._apps_loaded))
        self.assertIn("No installed apps", dialog.empty_lbl.text())

    def test_browse_fills_the_manual_field(self):
        dialog = self._make_dialog(is_windows=True)
        self.addCleanup(self._teardown, dialog)
        with patch("cursor_shuffle.ui.QFileDialog") as qfiledialog:
            qfiledialog.getOpenFileName.return_value = (
                "C:\\Apps\\code-portable.exe",
                "",
            )
            dialog._on_browse()
        self.assertEqual(dialog.manual_edit.text(), "code-portable")

    def test_browse_does_not_set_field_on_cancel(self):
        dialog = self._make_dialog(is_windows=True)
        self.addCleanup(self._teardown, dialog)
        with patch("cursor_shuffle.ui.QFileDialog") as qfiledialog:
            qfiledialog.getOpenFileName.return_value = ("", "")
            dialog._on_browse()
        self.assertEqual(dialog.manual_edit.text(), "")

    def test_browse_button_hidden_on_linux(self):
        dialog = self._make_dialog(is_windows=False)
        self.addCleanup(self._teardown, dialog)
        self.assertFalse(dialog.browse_btn.isVisible())

    def test_use_commits_browsed_exe_as_rules(self):
        dialog = self._make_dialog(is_windows=True)
        self.addCleanup(self._teardown, dialog)
        seen: list[str] = []
        dialog.selected.connect(seen.append)
        with patch("cursor_shuffle.ui.QFileDialog") as qfiledialog:
            qfiledialog.getOpenFileName.return_value = (
                "C:\\Apps\\My Portable App.exe",
                "",
            )
            dialog._on_browse()
        self.assertEqual(dialog.manual_edit.text(), "my portable app")
        dialog.use_btn.click()
        self.assertEqual(seen, ["my portable app"])

    def test_close_while_loading_cancels_the_background_task(self):
        dialog = self._make_dialog(load_apps=lambda: {"app_id": "x"})  # not a list
        self.addCleanup(self._teardown, dialog)
        dialog.close()
        self.assertIsNone(dialog._task)
        self.assertTrue(dialog._closed)


class AppCursorChooseWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_window(self):
        from cursor_shuffle.core.randomizer import default_settings
        from cursor_shuffle.ui import MainWindow

        settings = default_settings()
        settings.update(
            {
                "language": "en",
                "appearance": "dark",
                "random_included_initialized": True,
                "app_cursor_mappings": {},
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
        window.themes = [{"id": "PackA", "name": "Pack A"}]
        return window

    def test_choose_button_exists_and_picker_fills_the_field(self):
        window = self._make_window()
        self.addCleanup(window.close)
        self.assertTrue(
            hasattr(window, "btn_app_cursor_choose"),
            "the picker entry button is missing",
        )
        self.assertFalse(hasattr(window, "btn_app_cursor_detect"))
        window._on_app_cursor_picked("firefox")
        self.assertEqual(window.app_cursor_app_edit.text(), "firefox")

    def test_detect_note_only_hides_for_unusable_sessions(self):
        window = self._make_window()
        self.addCleanup(window.close)
        backend = unittest.mock.Mock()
        with patch("cursor_shuffle.platforms.factory.get_backend", return_value=backend):
            backend.foreground_app_id_status.return_value = (None, "wayland_unsupported")
            self.assertTrue(window._foreground_detection_unavailable())
            backend.foreground_app_id_status.return_value = (None, "unavailable")
            self.assertTrue(window._foreground_detection_unavailable())
            # Our own window having the focus is a momentary miss, not a
            # session that cannot report focus.
            backend.foreground_app_id_status.return_value = (None, "self_window")
            self.assertFalse(window._foreground_detection_unavailable())
            backend.foreground_app_id_status.return_value = ("firefox", "ok")
            self.assertFalse(window._foreground_detection_unavailable())

    def test_choose_button_opens_the_picker_dialog(self):
        window = self._make_window()
        self.addCleanup(window.close)
        picker_calls = []

        class FakeDialog:
            def __init__(self, *args, **kwargs):
                self.selected = type("FakeSelected", (), {"connect": lambda self_, fn: None})()
                picker_calls.append((args, kwargs))

            def exec(self):
                return QDialog.DialogCode.Accepted

        import cursor_shuffle.ui.components.app_picker as picker_module

        with patch.object(picker_module, "AppPickerDialog", FakeDialog):
            window._on_app_cursor_choose()
        self.assertEqual(len(picker_calls), 1)


if __name__ == "__main__":
    unittest.main()
