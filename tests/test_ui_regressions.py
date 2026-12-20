"""Regression tests for tray and preview widget lifecycle (release UI)."""
from __future__ import annotations

import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

# The GUI tests need the full Qt stack (QtWidgets plus the X11/OpenGL system
# libraries).  A missing Qt *package* and a Qt package whose shared libraries
# cannot load both have to skip, not error, so the Qt-free logic suite still
# runs on minimal machines and in containers.
try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QCursor, QIcon, QImage, QPainter, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionSpinBox,
    QSystemTrayIcon,
)

from cursor_shuffle.i18n import Translator
from cursor_shuffle.ui import (
    ButtonFeedbackController,
    CURSOR_SHUFFLE_STYLESHEET,
    CursorPreviewWidget,
    MainWindow,
    MissingCursorImportDialog,
    SettingsComboBox,
    SettingsSpinBox,
    VS_THEMES_VIVIAN_URL,
)


class UiRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_spinbox_step_buttons_render_plus_and_minus(self) -> None:
        spin = SettingsSpinBox()
        spin.setStyleSheet(CURSOR_SHUFFLE_STYLESHEET)
        spin.setRange(0, 10)
        spin.setValue(5)
        spin.resize(150, 48)
        spin.show()
        self.app.processEvents()
        try:
            image = QImage(spin.size(), QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            spin.render(painter, QPoint(0, 0))
            painter.end()

            option = QStyleOptionSpinBox()
            spin.initStyleOption(option)
            expected_glyph_color = QColor("#cbd5e1")
            for subcontrol in (
                QStyle.SubControl.SC_SpinBoxUp,
                QStyle.SubControl.SC_SpinBoxDown,
            ):
                rect = spin.style().subControlRect(
                    QStyle.ComplexControl.CC_SpinBox, option, subcontrol, spin
                )
                self.assertTrue(rect.isValid())
                self.assertEqual(image.pixelColor(rect.center()), expected_glyph_color)
        finally:
            spin.close()

    def test_settings_controls_ignore_wheel_but_keep_keyboard_selection(self) -> None:
        combo = SettingsComboBox()
        combo.addItems(["First", "Second"])
        spin = SettingsSpinBox()
        spin.setRange(0, 10)
        spin.setValue(5)
        for control in (combo, spin):
            control.show()
            control.setFocus()
            for delta in (120, -120):
                event = QWheelEvent(
                    QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, delta),
                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase, False,
                )
                QApplication.sendEvent(control, event)
                self.assertFalse(event.isAccepted())
            self.assertEqual(combo.currentIndex(), 0)
            self.assertEqual(spin.value(), 5)
        QTest.keyClick(combo, Qt.Key.Key_Down)
        QTest.keyClick(spin, Qt.Key.Key_Up)
        self.assertEqual(combo.currentIndex(), 1)
        self.assertEqual(spin.value(), 6)
        combo.close()
        spin.close()

    def test_automation_pin_roles_are_localized_and_click_note_wraps(self) -> None:
        settings = {"random_included_initialized": True, "language": "vi", "hotkey": ""}
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.can_listen_global_mouse_clicks", return_value=(False, "unsupported")),
            patch.object(MainWindow, "refresh"),
        ):
            window = MainWindow(start_hidden=True)
        try:
            pin_layout = window.pin_combos["default"].parentWidget().layout()
            self.assertEqual(pin_layout.itemAtPosition(1, 0).widget().text(), "Mặc định (mũi tên)")
            self.assertEqual(pin_layout.itemAtPosition(5, 0).widget().text(), "Tâm ngắm")

            note = window.clicks_unsupported_lbl
            self.assertTrue(note.wordWrap())
            form = note.parentWidget().layout()
            _row, role = form.getWidgetPosition(note)
            self.assertEqual(role, QFormLayout.ItemRole.SpanningRole)
        finally:
            window._quitting = True
            window.close()
            window.deleteLater()

    def test_appearance_switch_applies_light_and_persists(self) -> None:
        """Automation ▸ Appearance switches the sheet, icons and setting live."""
        from cursor_shuffle.ui import DARK_STYLESHEET, LIGHT_STYLESHEET, tokens
        from cursor_shuffle.randomizer import default_settings

        self.app.setStyleSheet(DARK_STYLESHEET)
        settings = default_settings()
        settings.update({"language": "en", "random_included_initialized": True})
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file") as save_file,
            patch.object(MainWindow, "refresh"),
        ):
            window = MainWindow(start_hidden=True)
            try:
                self.assertEqual(tokens.active_mode(), "dark")
                self.assertTrue(window.appearance_buttons["dark"].isChecked())
                self.assertEqual(self.app.styleSheet(), DARK_STYLESHEET)
                # Header quick toggle shows the mode a click would switch to.
                self.assertEqual(
                    window.header_appearance_btn.property("_iconName"), "sun"
                )

                with patch.object(window, "show_toast") as toast:
                    QTest.mouseClick(
                        window.appearance_buttons["light"], Qt.MouseButton.LeftButton
                    )
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "light")
                self.assertEqual(tokens.active_mode(), "light")
                self.assertEqual(self.app.styleSheet(), LIGHT_STYLESHEET)
                self.assertTrue(window.appearance_buttons["light"].isChecked())
                self.assertFalse(window.appearance_buttons["dark"].isChecked())
                self.assertEqual(
                    window.header_appearance_btn.property("_iconName"), "moon"
                )
                save_file.assert_called()
                self.assertIn("appearance", toast.call_args.args[0].lower())

                # The selected control survives a normal preferences save and
                # the header toggle flips back to dark.
                with patch.object(window, "show_toast"):
                    window.save_preferences()
                self.assertEqual(window.settings["appearance"], "light")
                window.header_appearance_btn.click()
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "dark")
                self.assertEqual(self.app.styleSheet(), DARK_STYLESHEET)
                self.assertEqual(tokens.active_mode(), "dark")
            finally:
                self.app.setStyleSheet(DARK_STYLESHEET)
                with patch.object(window, "show_toast"):
                    window._on_appearance_selected("dark")
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_appearance_retranslation_and_restore_follow_settings(self) -> None:
        """Appearance labels are localized and a restored backup reapplies it."""
        from cursor_shuffle.ui import DARK_STYLESHEET, LIGHT_STYLESHEET, tokens
        from cursor_shuffle.randomizer import default_settings

        self.app.setStyleSheet(DARK_STYLESHEET)
        settings = default_settings()
        settings.update({"language": "en", "random_included_initialized": True})
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh"),
        ):
            window = MainWindow(start_hidden=True)
            try:
                window.lang_combo.setCurrentIndex(window.lang_combo.findData("vi"))
                with patch.object(window, "show_toast"):
                    window.save_preferences()
                self.assertEqual(window.appearance_buttons["dark"].text(), "Tối")
                self.assertEqual(window.appearance_buttons["light"].text(), "Sáng")
                self.assertEqual(window.appearance_buttons["system"].text(), "Theo hệ thống")
                self.assertIn("giao diện", window.appearance_buttons["light"].toolTip().lower())

                # A restored backup setting switches the live appearance too.
                window.settings["appearance"] = "light"
                window._apply_restored_settings_to_ui()
                self.assertEqual(tokens.active_mode(), "light")
                self.assertEqual(self.app.styleSheet(), LIGHT_STYLESHEET)
                self.assertTrue(window.appearance_buttons["light"].isChecked())
            finally:
                self.app.setStyleSheet(DARK_STYLESHEET)
                with patch.object(window, "show_toast"):
                    window._on_appearance_selected("dark")
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_preview_light_tile_uses_light_checker_palette(self) -> None:
        """The preview's Light background must stay light in dark appearance."""
        from cursor_shuffle.ui import tokens
        from cursor_shuffle.ui.preview import CheckerboardCanvas

        tokens.set_active_mode("dark")
        canvas = CheckerboardCanvas()
        try:
            canvas.set_background_mode("dark")
            dark_colors = [c.name() for c in canvas._checker_colors()]
            canvas.set_background_mode("light")
            light_colors = [c.name() for c in canvas._checker_colors()]
            self.assertNotEqual(dark_colors, light_colors)
            self.assertEqual(light_colors, [
                QColor(tokens.palette("light").checker_a).name(),
                QColor(tokens.palette("light").checker_b).name(),
                QColor(tokens.palette("light").checker_border).name(),
            ])
            self.assertGreater(
                QColor(light_colors[0]).lightness(), QColor(dark_colors[0]).lightness()
            )
        finally:
            canvas.deleteLater()

    def test_language_selection_waits_for_save(self) -> None:
        from cursor_shuffle.i18n import get_translator, set_default_language
        from cursor_shuffle.randomizer import default_settings

        settings = default_settings()
        settings.update({"language": "en", "random_included_initialized": True})
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file") as save_file,
            patch.object(MainWindow, "refresh"),
        ):
            window = MainWindow(start_hidden=True)
            try:
                window.lang_combo.setCurrentIndex(window.lang_combo.findData("vi"))
                self.assertEqual(window.lang_combo.currentData(), "vi")
                self.assertEqual(window.settings["language"], "en")
                self.assertEqual(window.i18n.lang, "en")
                self.assertEqual(get_translator().lang, "en")
                save_file.assert_not_called()
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()
                set_default_language("auto")

    def test_save_language_retranslates_existing_ui_and_restore_updates_translator(self) -> None:
        from cursor_shuffle.i18n import get_translator, set_default_language
        from cursor_shuffle.randomizer import default_settings, load_settings_file, save_settings_file

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "settings.json"
            settings = default_settings()
            settings.update({"language": "en", "random_included_initialized": True})
            with (
                patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
                patch("cursor_shuffle.ui.save_settings_file", side_effect=lambda value: save_settings_file(value, config)),
                patch.object(MainWindow, "refresh"),
            ):
                window = MainWindow(start_hidden=True)
                try:
                    for combo in (window.lang_combo, window.close_behavior_combo,
                                  window.pool_mode_combo, *window.pin_combos.values()):
                        self.assertIsInstance(combo, SettingsComboBox)
                    for spin in (window.interval, window.clicks_per_shuffle,
                                 window.idle_minutes_spin, window.startup_delay_spin,
                                 window.per_role_percent_spin, window.auto_cooldown_spin):
                        self.assertIsInstance(spin, SettingsSpinBox)

                    central_widget = window.centralWidget()
                    save_button = window.save_btn
                    self.assertEqual(window.view_tab_buttons[0].text(), "Library")
                    self.assertEqual(window.save_btn.text(), "Save Settings")
                    self.assertEqual(window.preview.title_lbl.text(), "Preview")
                    self.assertEqual(window.search.placeholderText(), "Search themes...")

                    window.lang_combo.setCurrentIndex(window.lang_combo.findData("vi"))
                    with patch.object(window, "show_toast") as toast:
                        window.save_preferences()
                    self.assertEqual(load_settings_file(config)["language"], "vi")
                    self.assertEqual(window.settings["language"], "vi")
                    self.assertEqual(window.lang_combo.currentData(), "vi")
                    self.assertEqual(window.i18n.lang, "vi")
                    self.assertEqual(get_translator().lang, "vi")
                    self.assertEqual(window.centralWidget(), central_widget)
                    self.assertIs(window.save_btn, save_button)

                    self.assertEqual(window.view_tab_buttons[0].text(), "Thư viện")
                    self.assertEqual(window.view_tab_buttons[1].text(), "Tự động")
                    self.assertEqual(window.save_btn.text(), "Lưu thiết lập")
                    self.assertEqual(window.default_cursor_btn.text(), "Mặc định hệ thống")
                    self.assertEqual(window.preview.title_lbl.text(), "Xem trước")
                    if not window.themes:
                        self.assertEqual(window.title.text(), "Chọn một cursor pack")
                        self.assertEqual(window.info.text(), "Không tìm thấy theme hợp lệ.")
                    self.assertEqual(window.search.placeholderText(), "Tìm theme...")
                    self.assertEqual(window.close_behavior_combo.itemText(0), "Tự động (khay nếu có, nếu không thu nhỏ)")
                    self.assertEqual(window.pool_mode_combo.itemText(0), "Theme đã tick")
                    self.assertEqual(window.pin_combos["default"].itemText(0), "— Không ghim —")
                    self.assertEqual(window.interval.suffix(), " phút")
                    self.assertIn("Nền tảng:", window.status_right_lbl.text())
                    self.assertIn("Lưu thiết lập", window.save_btn.text())
                    self.assertEqual(Translator(load_settings_file(config)["language"]).lang, "vi")
                    self.assertEqual(toast.call_args.args[0].split(":", 1)[0], "Đã lưu")

                    # A second save without changing language remains successful.
                    with patch.object(window, "show_toast") as toast:
                        window.save_preferences()
                        toast.assert_called_once()

                    window.settings["language"] = "en"
                    window._apply_restored_settings_to_ui()
                    self.assertEqual(window.i18n.lang, "en")
                    self.assertEqual(get_translator().lang, "en")
                    self.assertEqual(window.save_btn.text(), "Save Settings")
                finally:
                    window._quitting = True
                    window.close()
                    window.deleteLater()
                    set_default_language("auto")

    def test_tray_activation_toggles_window(self) -> None:
        # Release UI: Trigger/DoubleClick hide a visible window, otherwise restore it.
        hidden = SimpleNamespace(
            isVisible=Mock(return_value=False),
            isMinimized=Mock(return_value=False),
            hide=Mock(),
            _restore_from_tray=Mock(),
        )
        MainWindow._on_tray_activated(hidden, QSystemTrayIcon.ActivationReason.DoubleClick)
        hidden._restore_from_tray.assert_called_once_with()
        hidden.hide.assert_not_called()

        visible = SimpleNamespace(
            isVisible=Mock(return_value=True),
            isMinimized=Mock(return_value=False),
            hide=Mock(),
            _restore_from_tray=Mock(),
        )
        MainWindow._on_tray_activated(visible, QSystemTrayIcon.ActivationReason.Trigger)
        visible.hide.assert_called_once_with()
        visible._restore_from_tray.assert_not_called()

        # Other activation reasons do nothing.
        MainWindow._on_tray_activated(visible, QSystemTrayIcon.ActivationReason.MiddleClick)
        visible.hide.assert_called_once_with()
        visible._restore_from_tray.assert_not_called()

    def test_tray_icon_converts_xcursor_image_to_pixmap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cursor = Path(tmp) / "Demo" / "cursors" / "left_ptr"
            cursor.parent.mkdir(parents=True)
            cursor.write_bytes(b"synthetic cursor placeholder")

            image = QImage(32, 32, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.white)
            window_stub = SimpleNamespace(current_id="Demo")
            frame = (image, 0, 0, 0)
            with (
                patch("cursor_shuffle.ui.get_user_theme_dirs", return_value=(Path(tmp),)),
                patch("cursor_shuffle.ui.get_system_theme_dirs", return_value=()),
                patch("cursor_shuffle.ui.parse_xcursor", return_value=[frame]),
            ):
                icon = MainWindow._build_tray_icon(window_stub)

        self.assertIsInstance(icon, QIcon)
        self.assertFalse(icon.isNull())

    def test_preview_animation_lifecycle(self) -> None:
        preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
        image = QImage(16, 16, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.red)
        frame = (QPixmap.fromImage(image), 0, 0, 10)

        preview._animations = [(0, [frame])]
        preview._restart_animation()
        self.assertTrue(preview._anim_timer.isActive())

        preview.clear_preview()
        self.assertFalse(preview._anim_timer.isActive())
        self.assertEqual(preview._animations, [])
        self.assertEqual(preview._tiles, [])
        preview.close()

    def test_generated_packs_hidden_from_library(self) -> None:
        from unittest.mock import patch

        from cursor_shuffle.ui import MainWindow

        stub_settings = {"random_included_initialized": True, "language": "en", "hotkey": ""}
        with patch("cursor_shuffle.ui.load_settings_file", return_value=dict(stub_settings)):
            window = MainWindow(start_hidden=False)
        try:
            ghosts = [
                {"id": "breeze", "name": "Breeze", "user": False, "count": 10, "path": "/x/breeze"},
                {
                    "id": "CursorShuffleMixed-abc123",
                    "name": "Cursor Shuffle - Mixed",
                    "user": True,
                    "count": 5,
                    "path": "/x/CursorShuffleMixed-abc123",
                },
                {
                    "id": "CursorShuffle-abc123",
                    "name": "Cursor Shuffle - Pinned",
                    "user": True,
                    "count": 5,
                    "path": "/x/CursorShuffle-abc123",
                },
            ]

            # Generated packs are hidden; only the real pack is listed.
            window.current_id = ""
            window._populate_themes(list(ghosts))
            self.assertEqual([t["id"] for t in window.themes], ["breeze"])

            # The currently applied generated pack stays visible (Active badge).
            window.current_id = "CursorShuffle-abc123"
            window._populate_themes(list(ghosts))
            self.assertEqual(
                [t["id"] for t in window.themes],
                ["breeze", "CursorShuffle-abc123"],
            )
        finally:
            window.close()
            window.deleteLater()

    def test_mixed_pack_is_pinned_and_has_random_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records = []
            for name in ("PackA", "PackB"):
                theme = root / name
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text(f"[Icon Theme]\nName={name}\n", encoding="utf-8")
                (theme / "cursors" / "default").write_bytes(b"cursor")
                records.append({
                    "id": name,
                    "name": name,
                    "user": True,
                    "count": 1,
                    "path": str(theme),
                })
            stub_settings = {
                "random_included_initialized": True,
                "random_included": ["PackA", "PackB"],
                "language": "en",
                "hotkey": "",
            }
            with (
                patch("cursor_shuffle.ui.load_settings_file", return_value=dict(stub_settings)),
                patch("cursor_shuffle.ui.save_settings_file"),
                patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            ):
                window = MainWindow(start_hidden=True)
            try:
                window._populate_themes(records)
                self.assertEqual(window.themes[0]["id"], "CursorShuffleMixed")
                self.assertEqual(
                    window.list.item(0).data(Qt.ItemDataRole.UserRole + 7), "MIXED"
                )
                translator = Translator("en")
                mixed_item = window.list.item(0)
                self.assertEqual(
                    mixed_item.data(Qt.ItemDataRole.UserRole + 11),
                    translator.tr("mixed_pack_subtitle"),
                )
                self.assertIn(translator.tr("tag_mixed"), mixed_item.toolTip())
                self.assertNotIn("App feature", mixed_item.toolTip())
                self.assertNotIn("Tính năng của app", mixed_item.toolTip())
                window.list.setCurrentRow(0)
                window.show_details(window.list.currentItem())
                self.assertEqual(window.info.text(), translator.tr("mixed_pack_hint"))
                self.assertNotIn("App feature", window.info.text())
                self.assertNotIn("Tính năng của app", window.info.text())
                self.assertTrue(window.preview.isHidden())
                self.assertTrue(window.size_card.isHidden())
                self.assertTrue(window.random_btn.isHidden())
                self.assertTrue(window.apply_btn.isHidden())
                self.assertTrue(window.library_summary_lbl.isHidden())
                self.assertTrue(window.btn_pack_info.isHidden())
                for button in (window.btn_open_dir, window.btn_rename, window.btn_export, window.btn_delete):
                    self.assertTrue(button.isHidden())
                self.assertFalse(mixed_item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
                window.source_filter.setCurrentIndex(1)  # User
                window.filter_themes("")
                self.assertTrue(mixed_item.isHidden())
                window.source_filter.setCurrentIndex(0)  # All
                window.filter_themes("")
                window.list.setCurrentRow(0)
                self.assertEqual(
                    window.list.item(1).data(Qt.ItemDataRole.UserRole + 8), "MISSING"
                )
                self.assertFalse(window.btn_mixed_random.isHidden())
                self.assertTrue(window.btn_mixed_random.isEnabled())
                window.list.setCurrentRow(1)
                self.assertTrue(window.btn_mixed_random.isHidden())
                self.assertFalse(window.preview.isHidden())
                self.assertFalse(window.size_card.isHidden())
                self.assertFalse(window.random_btn.isHidden())
                self.assertFalse(window.apply_btn.isHidden())
                self.assertFalse(window.library_summary_lbl.isHidden())
                self.assertFalse(window.btn_pack_info.isHidden())
                for button in (window.btn_open_dir, window.btn_rename, window.btn_export, window.btn_delete):
                    self.assertFalse(button.isHidden())
            finally:
                window.close()
                window.deleteLater()

    def test_quick_add_card_is_not_present(self) -> None:
        settings = {
            "random_included_initialized": True,
            "language": "en",
            "hotkey": "",
            "blz_guide_seen": True,
        }
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=dict(settings)),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
        ):
            window = MainWindow(start_hidden=True)
        try:
            translator = Translator("en")
            labels = [label.text() for label in window.findChildren(QLabel)]
            buttons = [button.text() for button in window.findChildren(QPushButton)]
            self.assertNotIn(translator.tr("library_quick_add"), labels)
            self.assertNotIn(translator.tr("library_quick_kofi"), buttons)
            self.assertNotIn(translator.tr("library_quick_zip"), buttons)
        finally:
            window._quitting = True
            window.close()
            window.deleteLater()

    def test_preview_resumes_when_scan_finishes_after_window_is_shown(self) -> None:
        """The startup scan usually finishes after showEvent already ran.

        showEvent parks the preview as suspended when the list is still empty.
        A pack selected afterwards must resume the preview and prime library
        thumbnails instead of leaving the whole details panel blank.
        """
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            for name in ("default", "left_ptr"):
                (theme / "cursors" / name).write_bytes(b"not a real cursor")
            record = {
                "id": "Demo",
                "name": "Demo",
                "comment": "",
                "user": True,
                "count": 2,
                "path": str(theme),
                "inherits": "",
            }
            settings = {
                "random_included_initialized": True,
                "random_included": ["Demo"],
                "language": "en",
                "hotkey": "",
                "blz_guide_seen": True,
            }
            with (
                patch("cursor_shuffle.ui.load_settings_file", return_value=dict(settings)),
                patch("cursor_shuffle.ui.save_settings_file"),
                patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            ):
                window = MainWindow(start_hidden=True)
            try:
                window.show()
                self.app.processEvents()
                # The background scan completes only now, with the window up.
                window._populate_themes([dict(record)])
                self.app.processEvents()
                self.assertTrue(window.preview._suspended)

                index = next(
                    row for row in range(window.list.count())
                    if window.list.item(row).data(Qt.ItemDataRole.UserRole) == "Demo"
                )
                window.list.setCurrentRow(index)
                window.show_details(window.list.currentItem())
                self.app.processEvents()

                self.assertFalse(window.preview._suspended)
                self.assertEqual(len(window.preview._tiles), 2)
                self.assertEqual(window.preview._preview_grid.count(), 2)
                # Thumbnail priming must not be skipped because of the stale
                # suspended flag; the window has been visible all along.
                self.assertTrue(window._thumb_theme_paths)
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_preview_load_populates_tiles_and_clear_releases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            (theme / "cursors" / "default").write_bytes(b"not a real cursor")
            (theme / "cursors" / "left_ptr").write_bytes(b"not a real cursor")

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            preview.resize(500, 400)
            preview.load_theme(theme, preferred_size=16, blocking=True)
            self.assertEqual(len(preview._tiles), 2)
            self.assertIsNotNone(preview._preview_scroll.widget())
            self.assertEqual(preview._preview_grid.count(), 2)

            preview.clear_preview()
            self.assertEqual(preview._tiles, [])
            self.assertEqual(preview._preview_grid.count(), 0)
            self.assertFalse(preview._anim_timer.isActive())
            preview.close()

    def test_preview_compact_density_rewraps_tiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            for name in ("default", "left_ptr", "hand2", "crosshair", "text", "wait", "help", "not-allowed"):
                (theme / "cursors" / name).write_bytes(b"not a real cursor")

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            try:
                preview.load_theme(theme, preferred_size=16, blocking=True)
                self.assertIsNotNone(preview._preview_grid.itemAtPosition(0, 5))

                preview.set_compact_density(True)
                self.assertEqual(preview.minimumHeight(), 250)
                self.assertIsNone(preview._preview_grid.itemAtPosition(0, 4))
                self.assertIsNotNone(preview._preview_grid.itemAtPosition(1, 0))

                preview.set_compact_density(False)
                self.assertEqual(preview.minimumHeight(), 280)
                self.assertIsNotNone(preview._preview_grid.itemAtPosition(0, 5))
            finally:
                preview.close()
                preview.deleteLater()

    def test_details_panel_is_concise_while_pack_info_keeps_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme_path = Path(tmp) / "Demo"
            theme_path.mkdir()
            record = {
                "id": "Demo",
                "name": "Demo pack",
                "user": True,
                "count": 3,
                "path": str(theme_path),
                "comment": "Demo comment",
                "inherits": "Parent pack",
                "missing": False,
                "missing_roles": [],
            }
            settings = {
                "random_included_initialized": True,
                "language": "en",
                "hotkey": "",
                "blz_guide_seen": True,
            }
            with (
                patch("cursor_shuffle.ui.load_settings_file", return_value=dict(settings)),
                patch("cursor_shuffle.ui.save_settings_file"),
                patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            ):
                window = MainWindow(start_hidden=True)
            try:
                with patch.object(window.preview, "load_theme"):
                    window._populate_themes([record])
                    row = next(
                        index
                        for index in range(window.list.count())
                        if window.list.item(index).data(Qt.ItemDataRole.UserRole) == "Demo"
                    )
                    window.list.setCurrentRow(row)
                    window.show_details(window.list.currentItem())

                translator = Translator("en")
                self.assertEqual(
                    window.info.text(),
                    translator.tr("summary_short", kind=translator.tr("kind_user"), count=3),
                )
                self.assertNotIn(str(theme_path), window.info.text())
                self.assertNotIn("Parent pack", window.info.text())

                with patch("cursor_shuffle.ui.QMessageBox.information") as information:
                    window._show_pack_details_dialog()
                full_details = information.call_args.args[2]
                self.assertIn("Demo", full_details)
                self.assertIn(str(theme_path), full_details)
                self.assertIn("3", full_details)
                self.assertIn("Parent pack", full_details)
                self.assertIn(translator.tr("kind_user"), full_details)
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_missing_import_dialog_collapses_log_and_links_vivian(self) -> None:
        for language in ("en", "vi"):
            translator = Translator(language)
            dialog = MissingCursorImportDialog(
                i18n=translator,
                pack_name="BLZ Demo",
                warnings=["Role help missing", "Role wait missing"],
            )
            try:
                self.assertTrue(dialog.log_edit.isHidden())
                self.assertEqual(dialog.windowTitle(), translator.tr("missing_import_title"))
                self.assertNotIn("BLZ Demo", [label.text() for label in dialog.findChildren(QLabel)])
                self.assertIn(translator.tr("missing_import_trial_note"), dialog.vivian_link.text())
                self.assertIn(VS_THEMES_VIVIAN_URL, dialog.vivian_link.text())
                self.assertEqual(dialog.vivian_link.toolTip(), VS_THEMES_VIVIAN_URL)
                self.assertIn("Role help missing", dialog.log_edit.toPlainText())

                dialog.details_button.setChecked(True)
                self.assertFalse(dialog.log_edit.isHidden())
                self.assertEqual(
                    dialog.details_button.text(),
                    translator.tr("missing_import_hide_log"),
                )
                dialog.details_button.setChecked(False)
                self.assertTrue(dialog.log_edit.isHidden())
            finally:
                dialog.close()
                dialog.deleteLater()


def _write_solid_xcursor(path: Path, pixel: bytes) -> None:
    """Write a tiny valid Xcursor with a solid, easy-to-identify color."""
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
    toc = struct.pack("<III", 0xFFFD0002, 16, 28)
    chunk = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, 16, 1, 16, 16, 0, 0, 50)
    path.write_bytes(header + toc + chunk + pixel * (16 * 16))


def _write_animated_xcursor(path: Path, pixels: tuple[bytes, ...], size: int = 16) -> None:
    """Write a valid multi-frame (animated) Xcursor with distinct frames."""
    count = len(pixels)
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, count)
    frame_bytes = 36 + size * size * 4
    base = 16 + 12 * count
    toc = b"".join(
        struct.pack("<III", 0xFFFD0002, size, base + index * frame_bytes) for index in range(count)
    )
    chunks = b"".join(
        struct.pack("<IIIIIIIII", 36, 0xFFFD0002, size, 1, size, size, 0, 0, 100)
        + pixel * (size * size)
        for pixel in pixels
    )
    path.write_bytes(header + toc + chunks)


class MixedRotationPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _wait_for_preview_color(self, window: MainWindow, path: Path, color: str) -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            self.app.processEvents()
            if window.preview._current_theme_path == path and "default" in window.preview._tile_cursor_names:
                index = window.preview._tile_cursor_names.index("default")
                pixmap = window.preview._tiles[index][0]._pixmap
                if pixmap is not None and not pixmap.isNull():
                    if pixmap.toImage().pixelColor(8, 8).name() == color:
                        return
            QTest.qWait(10)
        self.fail(f"preview did not display {color} for {path}")

    def test_due_mixed_rotation_updates_same_row_and_displayed_preview(self) -> None:
        from cursor_shuffle.cursor_customization import generate_mixed_cursor_theme

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "generated"
            source_paths = {}
            for name, pixel in (("PackA", b"\x00\x00\xff\xff"), ("PackB", b"\x00\xff\x00\xff")):
                theme = root / name
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text(f"[Icon Theme]\nName={name}\n", encoding="utf-8")
                for role in ("default", "pointer", "wait", "text", "fleur"):
                    _write_solid_xcursor(theme / "cursors" / role, pixel)
                source_paths[name] = theme

            old_id, old_path = generate_mixed_cursor_theme(
                source_paths,
                {"default": "PackA", "pointer": "PackA"},
                output,
                display_label="Mixed",
            )
            records = [
                {
                    "id": old_id,
                    "name": "Cursor Shuffle - Mixed",
                    "user": True,
                    "count": 5,
                    "path": str(old_path),
                    "comment": "",
                    "inherits": "PackA",
                    "missing": False,
                    "missing_roles": [],
                },
                *[
                    {
                        "id": name,
                        "name": name,
                        "user": True,
                        "count": 5,
                        "path": str(path),
                        "comment": "",
                        "inherits": "",
                        "missing": False,
                        "missing_roles": [],
                    }
                    for name, path in source_paths.items()
                ],
            ]
            settings = {
                "active_theme": old_id,
                "mixed_theme_id": old_id,
                "random_included_initialized": True,
                "random_included": ["PackA", "PackB"],
                "language": "en",
                "hotkey": "",
                "blz_guide_seen": True,
                "shuffle_triggers": [],
            }
            with (
                patch("cursor_shuffle.ui.load_settings_file", return_value=dict(settings)),
                patch("cursor_shuffle.ui.save_settings_file"),
                patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            ):
                window = MainWindow(start_hidden=True)
            try:
                with (
                    patch("cursor_shuffle.ui.USER_THEMES", output),
                    patch("cursor_shuffle.ui.apply_theme", return_value=(True, [])),
                    patch.object(window, "_prime_thumbnails_async"),
                ):
                    window._populate_themes(records)
                    window.show()
                    self.assertEqual(window.list.currentRow(), 0)
                    self._wait_for_preview_color(window, old_path, "#ff0000")

                    new_plan = {
                        "pool_size": 2,
                        "reason": "",
                        "triggered": True,
                        "shuffle_bag": [],
                        "role_bags": {},
                        "click_counter": 0,
                        "choice": {"id": "PackA", "name": "PackA"},
                        "role_assignments": {"default": "PackB", "pointer": "PackB"},
                    }
                    with (
                        patch("cursor_shuffle.ui.plan_shuffle", return_value=new_plan),
                        patch.object(window, "refresh", wraps=window.refresh) as refresh_library,
                    ):
                        self.assertTrue(window.randomize(trigger="timer"))
                        refresh_library.assert_not_called()

                    new_id = window.current_id
                    new_path = Path(window.selected()["path"])
                    self.assertNotEqual(new_id, old_id)
                    self.assertFalse(old_path.exists())
                    self.assertEqual(window.list.currentRow(), 0)
                    self.assertEqual(window.selected()["id"], new_id)
                    self._wait_for_preview_color(window, new_path, "#00ff00")

                    # A normal pack can also remain on the same row.  Deferring
                    # the row signal must not skip its mandatory preview reload.
                    window.list.setCurrentRow(1)
                    self._wait_for_preview_color(window, source_paths["PackA"], "#ff0000")
                    normal_plan = {
                        "pool_size": 2,
                        "reason": "",
                        "triggered": True,
                        "shuffle_bag": [],
                        "role_bags": {},
                        "click_counter": 0,
                        "choice": {"id": "PackA", "name": "PackA"},
                    }
                    with (
                        patch("cursor_shuffle.ui.plan_shuffle", return_value=normal_plan),
                        patch.object(window.preview, "load_theme", wraps=window.preview.load_theme) as load_theme,
                    ):
                        self.assertTrue(window.randomize(trigger="timer"))
                        self.assertEqual(window.list.currentRow(), 1)
                        self.assertEqual(window.current_id, "PackA")
                        self.assertTrue(
                            any(call.kwargs.get("force") for call in load_theme.call_args_list)
                        )
                    self._wait_for_preview_color(window, source_paths["PackA"], "#ff0000")
            finally:
                window._quitting = True
                window.preview.shutdown()
                window.close()
                window.deleteLater()
                self.app.processEvents()


class PreviewLifecycleAndDelegateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_preview_dedupes_load_and_suspend_cancels_workers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            _write_solid_xcursor(theme / "cursors" / "default", b"\x00\x00\xff\xff")
            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            try:
                preview.load_theme(theme, 16, blocking=True)
                with patch.object(preview, "_load_tile_cursor", wraps=preview._load_tile_cursor) as loader:
                    preview.load_theme(theme, 16, blocking=True)
                    self.assertEqual(loader.call_count, 0)
                    preview.load_theme(theme, 16, blocking=True, force=True)
                    self.assertEqual(loader.call_count, 1)

                preview.load_theme(theme, 16)
                cancel_event = preview._decode_cancel_event
                preview.set_suspended(True)
                self.assertTrue(cancel_event.is_set())
                self.assertEqual(preview._tiles, [])
                preview.load_theme(theme, 16)
                self.assertEqual(preview._tiles, [])
                preview.set_suspended(False)
                self.assertEqual(len(preview._tiles), 1)
            finally:
                preview.shutdown()
                preview.close()
                preview.deleteLater()
                self.app.processEvents()

    def test_preview_cursor_is_click_driven_and_app_wide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            _write_solid_xcursor(theme / "cursors" / "default", b"\x00\x00\xff\xff")
            _write_solid_xcursor(theme / "cursors" / "pointer", b"\x00\xff\x00\xff")

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            preview.resize(500, 400)
            try:
                preview.load_theme(theme, 16, blocking=True)
                preview.show()
                self.app.processEvents()
                first = preview._tiles[0][0]
                second = preview._tiles[1][0]
                self.assertIsNotNone(first._pixmap)
                self.assertIsNotNone(second._pixmap)

                # Hovering used to install a tile cursor that snapped back to
                # the desktop default (Adwaita on Linux) on the way out.
                QTest.mouseMove(first, first.rect().center())
                self.app.processEvents()
                self.assertFalse(preview.is_preview_cursor_active())
                self.assertIsNone(QApplication.overrideCursor())
                self.assertFalse(first.testAttribute(Qt.WidgetAttribute.WA_SetCursor))

                # One click previews the cursor across the whole application.
                QTest.mouseClick(first, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertTrue(preview.is_preview_cursor_active())
                override = QApplication.overrideCursor()
                self.assertIsNotNone(override)
                pixmap, hx, hy = first._scaled_for_display()
                self.assertEqual(override.hotSpot(), QPoint(hx, hy))
                self.assertEqual(override.pixmap().width(), pixmap.width())
                self.assertTrue(first._preview_active)

                # Clicking another tile switches the previewed image.
                second_pixmap, shx, shy = second._scaled_for_display()
                QTest.mouseClick(second, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertTrue(preview.is_preview_cursor_active())
                self.assertEqual(preview._active_tile_index, 1)
                self.assertEqual(QApplication.overrideCursor().hotSpot(), QPoint(shx, shy))
                self.assertEqual(
                    QApplication.overrideCursor().pixmap().width(), second_pixmap.width()
                )
                self.assertFalse(first._preview_active)
                self.assertTrue(second._preview_active)

                # Clicking the previewed tile only removes the preview.
                QTest.mouseClick(second, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertFalse(preview.is_preview_cursor_active())
                self.assertIsNone(QApplication.overrideCursor())
                self.assertFalse(second._preview_active)

                # ... and so does a click outside the tiles.
                QTest.mouseClick(first, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertTrue(preview.is_preview_cursor_active())
                QTest.mouseClick(preview.hint_lbl, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertFalse(preview.is_preview_cursor_active())
                self.assertIsNone(QApplication.overrideCursor())

                # Clearing the preview must never leave an override behind.
                QTest.mouseClick(first, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertTrue(preview.is_preview_cursor_active())
                preview.clear_preview()
                self.app.processEvents()
                self.assertFalse(preview.is_preview_cursor_active())
                self.assertIsNone(QApplication.overrideCursor())
            finally:
                preview.shutdown()
                preview.close()
                preview.deleteLater()
                self.app.processEvents()

    def test_preview_cursor_follows_animation_frames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Animated"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Animated\n", encoding="utf-8")
            _write_animated_xcursor(
                theme / "cursors" / "wait",
                (b"\xff\x00\x00\xff", b"\x00\xff\x00\xff"),
            )

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            preview.resize(500, 400)
            try:
                preview.load_theme(theme, 16, blocking=True)
                preview.show()
                self.app.processEvents()
                canvas = preview._tiles[0][0]
                QTest.mouseClick(canvas, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertTrue(preview.is_preview_cursor_active())

                def previewed_color() -> str:
                    cursor = QApplication.overrideCursor()
                    self.assertIsNotNone(cursor)
                    return cursor.pixmap().toImage().pixelColor(8, 8).name()

                first_color = previewed_color()
                preview._advance_animation()
                self.app.processEvents()
                # Animated previews keep playing while the cursor is applied.
                self.assertNotEqual(previewed_color(), first_color)
            finally:
                preview.shutdown()
                preview.close()
                preview.deleteLater()
                self.app.processEvents()

    def test_large_tile_frames_are_capped_with_scaled_hotspots(self) -> None:
        image = QImage(256, 128, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.red)
        pixmap, xhot, yhot = CursorPreviewWidget._pixmap_for_tile(image, 128, 64)
        self.assertEqual((pixmap.width(), pixmap.height()), (128, 64))
        self.assertEqual((xhot, yhot), (64, 32))

    def test_mixed_delegate_paints_a_visual_divider(self) -> None:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QPainter
        from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyleOptionViewItem

        from cursor_shuffle.ui import ThemeItemDelegate

        list_widget = QListWidget()
        item = QListWidgetItem("Mixed")
        item.setData(Qt.ItemDataRole.UserRole + 5, True)
        item.setData(Qt.ItemDataRole.UserRole + 11, "5 cursors")
        list_widget.addItem(item)
        image = QImage(320, 64, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, 320, 64)
        ThemeItemDelegate().paint(painter, option, list_widget.model().index(0, 0))
        painter.end()
        self.assertEqual(image.pixelColor(200, 60).alpha(), 0)
        self.assertGreater(image.pixelColor(200, 62).alpha(), 0)
        list_widget.close()
        list_widget.deleteLater()

    def test_frame_cache_has_byte_budget_and_theme_eviction(self) -> None:
        from cursor_shuffle import xcursor

        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            cursor = theme / "cursors" / "default"
            _write_solid_xcursor(cursor, b"\x00\x00\xff\xff")
            xcursor._FRAME_CACHE.clear()
            try:
                with patch.object(xcursor, "_FRAME_BYTE_LIMIT", 1):
                    self.assertTrue(xcursor.get_cached_xcursor_images(cursor, 16))
                    self.assertEqual(len(xcursor._FRAME_CACHE), 0)
                with patch.object(xcursor, "_FRAME_BYTE_LIMIT", 32 * 1024 * 1024):
                    self.assertTrue(xcursor.get_cached_xcursor_images(cursor, 16))
                    self.assertEqual(len(xcursor._FRAME_CACHE), 1)
                xcursor.evict_theme_cache(theme)
                self.assertEqual(len(xcursor._FRAME_CACHE), 0)
            finally:
                xcursor._FRAME_CACHE.clear()


class ButtonFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._old_stylesheet = self.app.styleSheet()
        self.app.setStyleSheet(CURSOR_SHUFFLE_STYLESHEET)

    def tearDown(self) -> None:
        self.app.setStyleSheet(self._old_stylesheet)

    @staticmethod
    def _image(button: QPushButton) -> QImage:
        QApplication.processEvents()
        return button.grab().toImage()

    @staticmethod
    def _changed_pixels(before: QImage, after: QImage) -> int:
        return sum(
            before.pixel(x, y) != after.pixel(x, y)
            for y in range(before.height())
            for x in range(before.width())
        )

    def test_hover_and_pressed_are_visible_for_button_variants(self) -> None:
        names = (
            "generic",
            "viewTabBtn",
            "segBtn",
            "presetBtn",
            "primaryBtn",
            "accentGhostBtn",
            "dangerBtn",
            "toastCloseBtn",
        )
        for name in names:
            with self.subTest(button=name):
                QCursor.setPos(600, 500)
                self.app.processEvents()
                button = QPushButton("Test")
                button.setObjectName(name)
                button.setCheckable(name in {"viewTabBtn", "segBtn", "presetBtn"})
                button.move(20, 20)
                button.resize(150, 45)
                button.show()
                try:
                    QCursor.setPos(600, 500)
                    self.app.processEvents()
                    normal = self._image(button)
                    QTest.mouseMove(button, QPoint(75, 22))
                    self.app.processEvents()
                    hover = self._image(button)
                    button.setDown(True)
                    pressed = self._image(button)
                    button.setDown(False)
                    self.assertGreater(
                        self._changed_pixels(normal, hover), 100,
                        "hover must change the rendered button",
                    )
                    self.assertGreater(
                        self._changed_pixels(hover, pressed), 100,
                        "pressed must change the rendered button",
                    )

                    QCursor.setPos(600, 500)
                    self.app.processEvents()
                    if button.isCheckable():
                        button.setChecked(True)
                        checked = self._image(button)
                        QTest.mouseMove(button, QPoint(75, 22))
                        self.app.processEvents()
                        checked_hover = self._image(button)
                        button.setDown(True)
                        checked_pressed = self._image(button)
                        button.setDown(False)
                        self.assertGreater(
                            self._changed_pixels(checked, checked_hover), 100,
                            "checked hover must remain visible",
                        )
                        self.assertGreater(
                            self._changed_pixels(checked_hover, checked_pressed), 100,
                            "checked pressed must remain visible",
                        )
                finally:
                    button.close()
                    button.deleteLater()
                    self.app.processEvents()


class RefreshStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_window(self) -> MainWindow:
        settings = {
            "random_included_initialized": True,
            "language": "en",
            "hotkey": "",
            "blz_guide_seen": True,
            "shuffle_triggers": [],
        }
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=dict(settings)),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
        ):
            return MainWindow(start_hidden=True)

    def test_click_preview_reaches_the_desktop_and_restores_it(self) -> None:
        window = self._make_window()
        try:
            applied: list[tuple[str, int]] = []
            restored: list[dict] = []
            snapshot = {"theme": "UserTheme", "size": 32}
            with tempfile.TemporaryDirectory() as tmp:
                theme = Path(tmp) / "Demo"
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text(
                    "[Icon Theme]\nName=Demo\n", encoding="utf-8"
                )
                _write_solid_xcursor(theme / "cursors" / "default", b"\x00\x00\xff\xff")
                icons = Path(tmp) / "icons"
                window.preview.set_suspended(False)
                window.preview.load_theme(theme, 16, blocking=True)
                window.preview.show()
                self.app.processEvents()

                with (
                    patch("cursor_shuffle.ui.USER_THEMES", icons),
                    patch(
                        "cursor_shuffle.ui.supports_desktop_cursor_preview",
                        return_value=True,
                    ),
                    patch(
                        "cursor_shuffle.ui.current_cursor_theme",
                        return_value=dict(snapshot),
                    ),
                    patch(
                        "cursor_shuffle.ui.apply_theme",
                        side_effect=lambda tid, size: applied.append((tid, size)) or (True, []),
                    ),
                    patch(
                        "cursor_shuffle.ui.restore_cursor_theme",
                        side_effect=lambda snap: restored.append(dict(snap)) or (True, []),
                    ),
                    patch(
                        "cursor_shuffle.ui.remove_preview_cursor_themes",
                        return_value=[],
                    ),
                ):
                    QTest.mouseClick(window.preview._tiles[0][0], Qt.MouseButton.LeftButton)
                    self.app.processEvents()
                    self.assertEqual(len(applied), 1)
                    desktop_theme, desktop_size = applied[0]
                    self.assertTrue(desktop_theme.startswith("CursorShufflePreview-"))
                    self.assertEqual(desktop_size, window._preview_cursor_size())
                    # Xcursor resolves themes by name, so the throwaway theme
                    # has to exist on disk while it is applied.
                    self.assertTrue(
                        (icons / desktop_theme / "cursors" / "default").is_file()
                    )
                    # Clicking again puts the user's own cursor theme back.
                    QTest.mouseClick(window.preview.hint_lbl, Qt.MouseButton.LeftButton)
                    self.app.processEvents()
                    self.assertEqual(restored, [snapshot])
                    self.assertFalse(window.preview.is_preview_cursor_active())
        finally:
            window._quitting = True
            window.close()
            window.deleteLater()

    def test_desktop_preview_is_skipped_when_the_desktop_is_unreadable(self) -> None:
        """No readable snapshot means no desktop writes at all."""
        window = self._make_window()
        try:
            applied: list[tuple[str, int]] = []
            with tempfile.TemporaryDirectory() as tmp:
                theme = Path(tmp) / "Demo"
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text(
                    "[Icon Theme]\nName=Demo\n", encoding="utf-8"
                )
                _write_solid_xcursor(theme / "cursors" / "default", b"\x00\x00\xff\xff")
                window.preview.set_suspended(False)
                window.preview.load_theme(theme, 16, blocking=True)
                window.preview.show()
                self.app.processEvents()
                with (
                    patch("cursor_shuffle.ui.USER_THEMES", Path(tmp) / "icons"),
                    patch(
                        "cursor_shuffle.ui.supports_desktop_cursor_preview",
                        return_value=True,
                    ),
                    patch("cursor_shuffle.ui.current_cursor_theme", return_value={}),
                    patch(
                        "cursor_shuffle.ui.apply_theme",
                        side_effect=lambda tid, size: applied.append((tid, size)) or (True, []),
                    ),
                ):
                    QTest.mouseClick(window.preview._tiles[0][0], Qt.MouseButton.LeftButton)
                    self.app.processEvents()
                    # The in-app preview still works; the desktop is untouched.
                    self.assertTrue(window.preview.is_preview_cursor_active())
                    self.assertEqual(applied, [])
                    QTest.mouseClick(window.preview.hint_lbl, Qt.MouseButton.LeftButton)
                    self.app.processEvents()
        finally:
            window._quitting = True
            window.close()
            window.deleteLater()

    def test_first_preview_click_shows_guidance_toast_once(self) -> None:
        window = self._make_window()
        try:
            saved: list[int] = []
            with patch.object(window, "save_settings", side_effect=lambda: saved.append(1)):
                window._on_preview_cursor_activated("default")
                self.assertTrue(window.settings["preview_click_hint_seen"])
                self.assertIn("preview", window.toast_lbl.text().lower())
                self.assertEqual(saved, [1])
                # Later previews stay quiet and never rewrite the settings file.
                window._on_preview_cursor_activated("pointer")
                self.assertEqual(saved, [1])
        finally:
            window._quitting = True
            window.close()
            window.deleteLater()

    def test_install_theme_dirs_leaves_settings_to_the_gui_thread(self) -> None:
        """Import workers must not mutate settings or write the settings file."""
        window = self._make_window()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "src" / "Pack"
                (source / "cursors").mkdir(parents=True)
                (source / "cursors" / "default").write_bytes(b"Xcur" + b"\x00" * 24)
                (source / "index.theme").write_text(
                    "[Icon Theme]\nName=Pack\nInherits=Adwaita\n", encoding="utf-8"
                )
                icons = root / "icons"
                icons.mkdir()
                saved: list[int] = []
                with (
                    patch("cursor_shuffle.ui.USER_THEMES", icons),
                    patch.object(window, "save_settings", side_effect=lambda: saved.append(1)),
                ):
                    installed = window._install_theme_dirs([source], interactive=False)
                    self.assertEqual(installed, ["Pack"])
                    self.assertEqual(saved, [], "worker path must not save settings")
                    self.assertNotIn("Pack", window.settings.get("random_included", []))
                    self.assertTrue((icons / "Pack" / "index.theme").is_file())

                    # Pool bookkeeping happens in the completion callback.
                    window._register_imported_themes(installed)
                self.assertEqual(saved, [1])
                self.assertIn("Pack", window.settings.get("random_included", []))
        finally:
            self._close_window(window)

    def test_install_theme_dirs_uses_unique_names_off_thread(self) -> None:
        window = self._make_window()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "src" / "Pack"
                (source / "cursors").mkdir(parents=True)
                (source / "index.theme").write_text(
                    "[Icon Theme]\nName=Pack\n", encoding="utf-8"
                )
                icons = root / "icons"
                (icons / "Pack").mkdir(parents=True)
                with patch("cursor_shuffle.ui.USER_THEMES", icons):
                    installed = window._install_theme_dirs([source], interactive=False)
                self.assertEqual(installed, ["Pack-2"])
                self.assertTrue((icons / "Pack-2" / "index.theme").is_file())
        finally:
            self._close_window(window)

    def _wait_for_scan(self, window: MainWindow) -> None:
        deadline = time.monotonic() + 5.0
        while window._scan_running and time.monotonic() < deadline:
            QTest.qWait(10)
        QTest.qWait(20)
        self.assertFalse(window._scan_running)

    def _close_window(self, window: MainWindow) -> None:
        window._quitting = True
        for task in list(window._background_tasks):
            task.request_cancel()
            task.wait(2000)
        window.preview.shutdown()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_refresh_keeps_scanning_until_worker_finishes(self) -> None:
        window = self._make_window()
        scan_started = threading.Event()
        finish_scan = threading.Event()

        def scan() -> list:
            scan_started.set()
            if not finish_scan.wait(5):
                raise RuntimeError("test scan was not released")
            return []

        try:
            window._update_status_indicator()
            with patch("cursor_shuffle.ui.scan_themes", side_effect=scan):
                window.refresh()
                self.assertTrue(scan_started.wait(1))
                window._tick_countdown()
                self.assertEqual(
                    window.status_left_lbl.text(), window.tr_key("status_scanning")
                )
                finish_scan.set()
                self._wait_for_scan(window)
            self.assertNotIn(
                window.tr_key("status_scanning"), window.status_left_lbl.text()
            )
        finally:
            finish_scan.set()
            self._close_window(window)

    def test_refresh_restores_status_after_worker_fails(self) -> None:
        window = self._make_window()
        try:
            window._update_status_indicator()
            with patch("cursor_shuffle.ui.scan_themes", side_effect=RuntimeError("scan boom")):
                window.refresh()
                self._wait_for_scan(window)
            self.assertNotIn(
                window.tr_key("status_scanning"), window.status_left_lbl.text()
            )
            self.assertIn("scan boom", window.statusBar().currentMessage())
        finally:
            self._close_window(window)

    @staticmethod
    def _render_button(widget: QPushButton) -> QImage:
        image = QImage(widget.size(), QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        widget.render(painter, QPoint(0, 0))
        painter.end()
        return image

    @staticmethod
    def _diff_pixels(before: QImage, after: QImage) -> int:
        changed = 0
        for y in range(min(before.height(), after.height())):
            for x in range(min(before.width(), after.width())):
                if before.pixel(x, y) != after.pixel(x, y):
                    changed += 1
        return changed

    def test_button_feedback_controller_cursor_ripple_pulse_and_busy(self) -> None:
        button = QPushButton("Action")
        button.setObjectName("primaryBtn")
        button.setStyleSheet(CURSOR_SHUFFLE_STYLESHEET)
        button.resize(140, 42)
        controller = ButtonFeedbackController(button)
        try:
            controller.attach(button)
            self.assertEqual(button.cursor().shape(), Qt.CursorShape.PointingHandCursor)

            # Busy started before show() must render once the button is shown.
            controller.set_busy(button, True)
            button.show()
            self.app.processEvents()
            overlay = controller._overlay_for(button, create=False)
            self.assertIsNotNone(overlay)
            self.assertTrue(overlay._busy)
            self.assertTrue(overlay.isVisible())
            controller.set_busy(button, False)
            overlay.stop_all()
            self.app.processEvents()
            self.assertFalse(overlay.isVisible())

            baseline = self._render_button(button)

            # Enter event must activate hover sheen even without HoverEnter.
            QApplication.sendEvent(button, QEvent(QEvent.Type.Enter))
            self.app.processEvents()
            self.assertTrue(overlay.isVisible())
            self.assertTrue(overlay._is_active())
            QApplication.sendEvent(button, QEvent(QEvent.Type.Leave))
            overlay.stop_all()
            self.app.processEvents()

            # Press ripple must be visible and change rendered pixels.
            QTest.mousePress(button, Qt.MouseButton.LeftButton, pos=QPoint(40, 20))
            self.app.processEvents()
            self.assertTrue(overlay.isVisible())
            self.assertTrue(overlay._is_active())
            rippled = self._render_button(button)
            self.assertGreater(self._diff_pixels(baseline, rippled), 50)
            QTest.mouseRelease(button, Qt.MouseButton.LeftButton, pos=QPoint(40, 20))

            # Wait for both expand and fade to finish and auto-hide overlay.
            deadline = time.monotonic() + 1.0
            while overlay.isVisible() and time.monotonic() < deadline:
                QTest.qWait(20)
            self.assertFalse(overlay.isVisible())

            # Action pulse must render border/tint glow without mutating button text.
            controller.pulse(button, "success")
            self.app.processEvents()
            self.assertEqual(button.text(), "Action")
            self.assertEqual(overlay._pulse_kind, "success")
            self.assertTrue(overlay.isVisible())
            pulsed = self._render_button(button)
            self.assertGreater(self._diff_pixels(baseline, pulsed), 50)

            button.setEnabled(False)
            self.app.processEvents()
            self.assertNotEqual(button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
            self.assertFalse(overlay._is_active())
            self.assertFalse(overlay.isVisible())
        finally:
            controller.stop_all()
            button.close()
            button.deleteLater()
            self.app.processEvents()

    def test_view_switch_syncs_toggles_only_on_automation_tab(self) -> None:
        window = self._make_window()
        probe_done = threading.Event()

        def fake_shortcut() -> bool:
            probe_done.set()
            return True

        try:
            with (
                patch("cursor_shuffle.ui.is_gnome_shortcut_registered", side_effect=fake_shortcut) as sc_mock,
                patch("cursor_shuffle.ui.is_flatpak_override_supported", return_value=False),
                patch("cursor_shuffle.ui.is_autostart_enabled", return_value=True),
                patch("cursor_shuffle.ui.is_desktop_launcher_installed", return_value=False),
            ):
                # Switching to About (2) or Library (0) must not invoke subprocess probes.
                window._on_view_switched(2)
                window._on_view_switched(0)
                self.assertEqual(sc_mock.call_count, 0)

                # Switching to Automation (1) syncs local state immediately and probes off-thread.
                window._on_view_switched(1)
                self.assertTrue(window.autostart_toggle.isChecked())
                self.assertTrue(probe_done.wait(2.0))
                deadline = time.monotonic() + 2.0
                while window._toggle_sync_running and time.monotonic() < deadline:
                    QTest.qWait(10)
                QTest.qWait(20)
                self.assertFalse(window._toggle_sync_running)
                self.assertTrue(window.gnome_shortcut_toggle.isChecked())
                self.assertEqual(sc_mock.call_count, 1)
        finally:
            self._close_window(window)

    def _wait_for_toast_reveal(self, window: MainWindow) -> None:
        """The reveal animation expands the bar from 0 px; wait for it to finish."""
        deadline = time.monotonic() + 5.0
        while getattr(window, "_toast_anim_group", None) is not None:
            if time.monotonic() > deadline:
                self.fail("toast reveal animation never finished")
            QTest.qWait(20)
        QTest.qWait(20)

    def test_toast_icon_tracks_kind_and_preserves_message_text(self) -> None:
        window = self._make_window()
        try:
            # QWidget.isVisible() is False for children of a hidden window, so
            # the window has to be shown before the toast assertions make sense.
            window.show()
            self.app.processEvents()
            for kind, expected_icon in (("success", "\u2713"), ("error", "!"), ("info", "i")):
                msg = f"Message for {kind}"
                window.show_toast(msg, kind=kind, timeout_ms=5000)
                self.assertTrue(window.toast_bar.isVisible())
                self.assertEqual(window.toast_bar.property("kind"), kind)
                self.assertEqual(window.toast_icon_lbl.text(), expected_icon)
                self.assertEqual(window.toast_lbl.text(), msg)
                self._wait_for_toast_reveal(window)
                self.assertEqual(
                    window.toast_bar.maximumHeight(),
                    16777215,
                    "expanded toast must not stay clamped after the reveal animation",
                )
                self.assertAlmostEqual(window._toast_opacity.opacity(), 1.0, places=2)
            # Stopping an in-flight animated hide must restore height and opacity.
            window.show_toast("Visible toast", kind="info", timeout_ms=5000)
            window.hide_toast(animated=True)
            window.show_toast("Interrupted", kind="success", timeout_ms=5000)
            self._wait_for_toast_reveal(window)
            self.assertEqual(window.toast_bar.maximumHeight(), 16777215)
            window.hide_toast(animated=False)
            self.assertFalse(window.toast_bar.isVisible())
        finally:
            self._close_window(window)


if __name__ == "__main__":
    unittest.main()
