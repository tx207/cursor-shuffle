"""The Customization tab: per-app cursor rules and per-pack hotkeys."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from cursor_shuffle.ui import MainWindow
from cursor_shuffle.ui.views.sidebar import PAGE_CUSTOMIZATION


def _row_texts(widget) -> list[str]:
    children = widget.findChildren(QLabel) + widget.findChildren(QPushButton)
    return [child.text() for child in children]


def _row_buttons(widget, text: str) -> list[QPushButton]:
    return [button for button in widget.findChildren(QPushButton) if button.text() == text]


class CustomizationViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_window(self):
        from cursor_shuffle.core.randomizer import default_settings

        settings = default_settings()
        settings.update(
            {
                "language": "en",
                "appearance": "dark",
                "random_included_initialized": True,
                "pack_hotkeys": {},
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
        window.themes = [
            {"id": "PackA", "name": "Pack A"},
            {"id": "PackB", "name": "Pack B"},
        ]
        return window

    def test_tab_is_wired_into_the_sidebar(self) -> None:
        window = self._make_window()
        self.addCleanup(window.close)
        self.assertEqual(
            window.pages.indexOf(window.views.customization.page), PAGE_CUSTOMIZATION
        )
        button = window.view_tab_buttons[PAGE_CUSTOMIZATION]
        self.assertEqual(button.text(), "Customization")
        button.click()
        self.assertIs(window.pages.currentWidget(), window.views.customization.page)
        # The per-app card moved out of Automation.
        self.assertTrue(
            window.views.customization.page.isAncestorOf(window.app_cursor_list)
        )
        self.assertFalse(window.views.auto.page.isAncestorOf(window.app_cursor_list))

    def test_adding_and_removing_a_per_app_rule(self) -> None:
        window = self._make_window()
        self.addCleanup(window.close)
        window._rebuild_app_cursor_controls()
        self.assertEqual(window.app_cursor_list.count(), 0)
        # The window itself stays hidden here, so judge the label's own
        # shown/hidden state rather than its effective visibility.
        self.assertFalse(window.app_cursor_empty_lbl.isHidden())

        window.app_cursor_app_edit.setText("Firefox")
        window.app_cursor_pack_combo.setCurrentIndex(0)
        window._on_app_cursor_add()
        self.assertEqual(window.app_cursor_list.count(), 1)
        self.assertEqual(window.app_cursor_count_lbl.text(), "1 rules")
        self.assertTrue(window.app_cursor_empty_lbl.isHidden())
        self.assertEqual(window.settings["app_cursor_mappings"], {"firefox": "PackA"})

        window.app_cursor_list.setCurrentRow(0)
        window._on_app_cursor_remove()
        self.assertEqual(window.app_cursor_list.count(), 0)
        self.assertEqual(window.settings["app_cursor_mappings"], {})

    def test_pack_hotkey_rows_show_assignments_and_filter(self) -> None:
        window = self._make_window()
        self.addCleanup(window.close)
        window.settings["pack_hotkeys"] = {"PackA": "Ctrl+Alt+1"}
        window._refresh_pack_hotkey_rows()
        # One global-hotkey row plus one row per pack.
        self.assertEqual(window.pack_hotkey_rows_layout.count(), 3)
        rows = [
            window.pack_hotkey_rows_layout.itemAt(i).widget()
            for i in range(window.pack_hotkey_rows_layout.count())
        ]
        self.assertIn("Pack A", _row_texts(rows[1]))
        self.assertIn("Ctrl+Alt+1", _row_texts(rows[1]))
        self.assertIn("Assign…", _row_texts(rows[1]))
        self.assertTrue(_row_buttons(rows[1], "Clear")[0].isEnabled())
        self.assertIn("Pack B", _row_texts(rows[2]))
        self.assertIn("No hotkey", _row_texts(rows[2]))
        self.assertFalse(_row_buttons(rows[2], "Clear")[0].isEnabled())

        window.pack_hotkey_search.setText("pack b")
        self.assertEqual(window.pack_hotkey_rows_layout.count(), 2)


if __name__ == "__main__":
    unittest.main()
