"""Regression tests for tray and preview widget lifecycle (release UI)."""
from __future__ import annotations

import struct
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import DEFAULT, Mock, patch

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
    QFrame,
    QGraphicsDropShadowEffect,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyle,
    QStyleOptionSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from cursor_shuffle.core.i18n import Translator
from cursor_shuffle.ui import (
    ButtonFeedbackController,
    CURSOR_SHUFFLE_STYLESHEET,
    CursorPreviewWidget,
    MainWindow,
    apply_appearance,
    elevation_controller,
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
        """The header group switches the sheet, icons and setting live."""
        from cursor_shuffle.ui import (
            CORPORATE_STYLESHEET,
            DARK_STYLESHEET,
            LIGHT_STYLESHEET,
            RETRO_STYLESHEET,
        )
        from cursor_shuffle.ui.theme import tokens
        from cursor_shuffle.core.randomizer import default_settings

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
                self.assertEqual(self.app.styleSheet(), DARK_STYLESHEET)
                # The header icon group mirrors the active mode.
                self.assertTrue(window.header_appearance_buttons["dark"].isChecked())
                self.assertEqual(
                    set(window.header_appearance_buttons),
                    {"dark", "light", "corporate", "retro", "system"},
                )

                with patch.object(window, "show_toast") as toast:
                    QTest.mouseClick(
                        window.header_appearance_buttons["light"], Qt.MouseButton.LeftButton
                    )
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "light")
                self.assertEqual(tokens.active_mode(), "light")
                self.assertEqual(self.app.styleSheet(), LIGHT_STYLESHEET)
                self.assertTrue(window.header_appearance_buttons["light"].isChecked())
                self.assertFalse(window.header_appearance_buttons["dark"].isChecked())
                save_file.assert_called()
                self.assertIn("appearance", toast.call_args.args[0].lower())

                window.show()
                self.app.processEvents()
                window._on_appearance_selected("dark")
                first_snapshot = window._appearance_snapshot
                self.assertIsNotNone(first_snapshot)
                self.assertEqual(first_snapshot.geometry(), window.centralWidget().rect())
                self.assertTrue(first_snapshot.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
                window._on_appearance_selected("light")
                self.assertTrue(first_snapshot.isHidden())
                self.assertIsNotNone(window._appearance_snapshot)
                animation = window._page_fade_anim
                curve = animation.easingCurve()
                samples = [curve.valueForProgress(i / 20) for i in range(21)]
                self.assertEqual(samples[0], 0.0)
                self.assertEqual(samples[-1], 1.0)
                self.assertEqual(samples, sorted(samples))
                self.assertLess(samples[1], 0.05)  # gently leaves the old theme
                self.assertGreater(samples[-2], 0.95)  # settles without a snap
                animation.setCurrentTime(animation.duration())
                self.assertIsNone(window._appearance_snapshot)

                # Corporate Clean applies its own sheet and spec palette.
                with patch.object(window, "show_toast"):
                    QTest.mouseClick(
                        window.header_appearance_buttons["corporate"], Qt.MouseButton.LeftButton
                    )
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "corporate")
                self.assertEqual(tokens.active_mode(), "corporate")
                self.assertEqual(self.app.styleSheet(), CORPORATE_STYLESHEET)
                self.assertTrue(window.header_appearance_buttons["corporate"].isChecked())
                self.assertFalse(window.header_appearance_buttons["light"].isChecked())

                with patch.object(window, "show_toast"):
                    QTest.mouseClick(
                        window.header_appearance_buttons["retro"], Qt.MouseButton.LeftButton
                    )
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "retro")
                self.assertEqual(self.app.styleSheet(), RETRO_STYLESHEET)
                self.assertEqual(tokens.active_mode(), "retro")
                self.assertTrue(window.header_appearance_buttons["retro"].isChecked())
                with patch.object(window, "show_toast"):
                    QTest.mouseClick(
                        window.header_appearance_buttons["dark"], Qt.MouseButton.LeftButton
                    )
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "dark")
                self.assertEqual(self.app.styleSheet(), DARK_STYLESHEET)
                self.assertEqual(tokens.active_mode(), "dark")
                self.assertTrue(window.header_appearance_buttons["dark"].isChecked())
                with patch.object(window, "show_toast"):
                    QTest.mouseClick(
                        window.header_appearance_buttons["light"], Qt.MouseButton.LeftButton
                    )
                self.app.processEvents()
                self.assertEqual(window.settings["appearance"], "light")
                self.assertEqual(tokens.active_mode(), "light")
            finally:
                self.app.setStyleSheet(DARK_STYLESHEET)
                with patch.object(window, "show_toast"):
                    window._on_appearance_selected("dark")
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_appearance_retranslation_and_restore_follow_settings(self) -> None:
        """Appearance labels are localized and a restored backup reapplies it."""
        from cursor_shuffle.ui import DARK_STYLESHEET, LIGHT_STYLESHEET
        from cursor_shuffle.ui.theme import tokens
        from cursor_shuffle.core.randomizer import default_settings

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
                self.assertEqual(window.header_appearance_buttons["dark"].accessibleName(), "Tối")
                self.assertEqual(window.header_appearance_buttons["light"].accessibleName(), "Sáng")
                self.assertEqual(window.header_appearance_buttons["corporate"].accessibleName(), "Doanh nghiệp")
                self.assertEqual(window.header_appearance_buttons["retro"].accessibleName(), "Cổ điển")
                self.assertEqual(window.header_appearance_buttons["system"].accessibleName(), "Theo hệ thống")
                self.assertIn("giao diện", window.header_appearance_buttons["light"].toolTip().lower())

                # A restored backup setting switches the live appearance too.
                window.settings["appearance"] = "light"
                window._apply_restored_settings_to_ui()
                self.assertEqual(tokens.active_mode(), "light")
                self.assertEqual(self.app.styleSheet(), LIGHT_STYLESHEET)
                self.assertTrue(window.header_appearance_buttons["light"].isChecked())
            finally:
                self.app.setStyleSheet(DARK_STYLESHEET)
                with patch.object(window, "show_toast"):
                    window._on_appearance_selected("dark")
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_corporate_appearance_matches_clean_spec(self) -> None:
        """Corporate Clean palette carries the spec anchors and radii."""
        from cursor_shuffle.ui import (
            CORPORATE_STYLESHEET,
            DARK_STYLESHEET,
            LIGHT_STYLESHEET,
            build_stylesheet,
        )
        from cursor_shuffle.ui.theme import tokens

        pal = tokens.palette("corporate")
        self.assertEqual(pal.mode, "corporate")
        self.assertTrue(pal.is_light)
        self.assertEqual(pal.accent, "#1e40af")        # Corporate Blue
        self.assertEqual(pal.bg_app, "#f8fafc")        # Slate Mist canvas
        self.assertEqual(pal.bg_surface, "#ffffff")   # White Card
        self.assertEqual(pal.border, "#e5e7eb")       # spec card border
        self.assertEqual(pal.border_strong, "#d1d5db")  # spec input border
        self.assertEqual(pal.border_focus, "#3b82f6")  # Action Blue focus
        self.assertEqual(pal.text, "#0f172a")
        self.assertEqual(pal.text_muted, "#64748b")    # spec Slate
        self.assertEqual(pal.success, "#10b981")       # Confirm Green
        self.assertEqual(pal.purple, "#c559f0")        # Hint Violet
        self.assertEqual(tokens.normalize_mode("corporate"), "corporate")
        self.assertEqual(tokens.resolve_appearance("corporate"), "corporate")
        self.assertIn(tokens.resolve_appearance("system"), tokens.CONCRETE_APPEARANCES)

        sheet = CORPORATE_STYLESHEET
        self.assertIn("#1e40af", sheet)
        self.assertIn("#f8fafc", sheet)
        # Spec radii: 12px cards, 8px buttons/inputs, pill badges — and the
        # dark/light sheets must not inherit the corporate overrides.
        self.assertIn("border-radius: 12px", sheet)
        self.assertIn("border-radius: 8px", sheet)
        self.assertIn("border-radius: 999px", sheet)
        self.assertNotIn("border-radius: 999px", DARK_STYLESHEET)
        self.assertNotIn("border-radius: 999px", LIGHT_STYLESHEET)
        self.assertEqual(build_stylesheet("corporate"), sheet)
        self.assertNotEqual(sheet, LIGHT_STYLESHEET)
        tokens.set_active_mode("dark")

    def test_retro_appearance_matches_vintage_spec(self) -> None:
        """Retro Vintage palette carries the sepia/cream anchors and radii."""
        from cursor_shuffle.ui import (
            CORPORATE_STYLESHEET,
            DARK_STYLESHEET,
            LIGHT_STYLESHEET,
            RETRO_STYLESHEET,
            build_stylesheet,
        )
        from cursor_shuffle.ui.theme import tokens

        pal = tokens.palette("retro")
        self.assertEqual(pal.mode, "retro")
        self.assertTrue(pal.is_light)
        self.assertEqual(pal.accent, "#8b4513")       # Sepia primary
        self.assertEqual(pal.bg_app, "#f5e6d3")       # Cream canvas
        self.assertEqual(pal.bg_surface, "#faf0e2")   # Lifted Cream cards
        self.assertEqual(pal.text, "#8b4513")         # Spec text colour
        self.assertEqual(pal.text_on_accent, "#f5e6d3")
        self.assertEqual(pal.border, "#dabea3")       # Sepia at 25% over cream
        self.assertEqual(pal.border_focus, "#8b4513")
        self.assertEqual(pal.danger, "#c94c4c")       # Brick
        self.assertEqual(pal.success, "#2e4a3f")      # Forest
        self.assertEqual(pal.warning, "#816904")      # Olive
        self.assertEqual(tokens.normalize_mode("retro"), "retro")
        self.assertEqual(tokens.resolve_appearance("retro"), "retro")
        self.assertIn(tokens.resolve_appearance("system"), tokens.CONCRETE_APPEARANCES)

        sheet = RETRO_STYLESHEET
        self.assertIn("#8b4513", sheet)
        self.assertIn("#f5e6d3", sheet)
        self.assertIn("#faf0e2", sheet)
        # Spec radii/borders: 4px corners, 2px sepia borders, pill stamps —
        # and none of the Corporate 12px-card language leaks in.
        self.assertIn("border-radius: 4px", sheet)
        self.assertIn("border-radius: 999px", sheet)
        self.assertIn("border: 2px solid #8b4513", sheet)
        self.assertNotIn("border-radius: 12px", sheet)
        # Serif headings are retro-only.
        self.assertIn("Playfair Display", sheet)
        self.assertNotIn("Playfair Display", LIGHT_STYLESHEET)
        self.assertNotIn("Playfair Display", DARK_STYLESHEET)
        self.assertNotIn("Playfair Display", CORPORATE_STYLESHEET)
        # Letterpress primary: pressed goes transparent with a sepia border.
        # (The retro override is appended last, so take the final rule.)
        pressed = sheet.rsplit("QPushButton#primaryBtn:pressed", 1)[1].split("}", 1)[0]
        self.assertIn("background-color: transparent", pressed)
        self.assertIn("border: 2px solid #8b4513", pressed)
        self.assertEqual(build_stylesheet("retro"), sheet)
        self.assertNotEqual(sheet, LIGHT_STYLESHEET)
        tokens.set_active_mode("dark")

    def test_retro_appearance_detaches_elevation(self) -> None:
        """Antique Stillness: retro removes corporate shadow/lift entirely."""
        host = QWidget()
        host.resize(420, 320)
        card = QFrame(host)
        card.setObjectName("card")
        card.setGeometry(20, 20, 380, 280)
        btn = QPushButton("Apply", card)
        btn.setObjectName("primaryBtn")
        btn.setGeometry(24, 24, 200, 46)
        host.show()
        self.app.processEvents()
        try:
            apply_appearance(self.app, "corporate")
            self.app.processEvents()
            self.assertIsNotNone(card.graphicsEffect())
            self.assertIsNotNone(btn.graphicsEffect())

            # Switching to retro detaches every effect…
            apply_appearance(self.app, "retro")
            self.app.processEvents()
            self.assertIsNone(card.graphicsEffect())
            self.assertIsNone(btn.graphicsEffect())

            # …and hovering neither lifts nor scales anything.
            QTest.mouseMove(btn, QPoint(20, 10))
            QTest.qWait(220)
            self.app.processEvents()
            self.assertEqual(btn.geometry().y(), 24)
            self.assertEqual(card.geometry().y(), 20)
            self.assertEqual(btn.geometry().width(), 200)
        finally:
            apply_appearance(self.app, "dark")
            self.app.processEvents()
            host.close()
            host.deleteLater()

    def _make_appearance_window(self, appearance: str = "dark", sidebar_compact: bool | None = None):
        from cursor_shuffle.core.randomizer import default_settings

        settings = default_settings()
        settings.update(
            {
                "language": "en", "appearance": appearance,
                "sidebar_compact": sidebar_compact, "random_included_initialized": True,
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
        return MainWindow(start_hidden=True)

    def _close_appearance_window(self, window: MainWindow) -> None:
        from cursor_shuffle.ui import DARK_STYLESHEET

        self.app.setStyleSheet(DARK_STYLESHEET)
        with patch.object(window, "show_toast"):
            window._on_appearance_selected("dark")
        window._quitting = True
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_input_filters_survive_an_appearance_switch(self) -> None:
        """They are detached while the app restyles and must come back."""
        from cursor_shuffle.ui.theme import tokens

        window = self._make_appearance_window()
        self.addCleanup(self._close_appearance_window, window)
        window.show()
        self.app.processEvents()

        def assert_filters_work() -> None:
            window.preview._preview_cursor_active = True
            QTest.keyClick(window, Qt.Key.Key_Escape)  # the preview filter
            self.assertFalse(window.preview._preview_cursor_active)
            button = window.header_random_btn
            entry = elevation_controller(self.app)._entries[id(button)]
            entry.hovered = False
            QApplication.sendEvent(button, QEvent(QEvent.Type.Enter))  # elevation
            self.assertTrue(entry.hovered)

        with patch.object(window, "show_toast"):
            window._on_appearance_selected("corporate")
            assert_filters_work()
            with patch("cursor_shuffle.ui.theme.stylesheet.apply_appearance", side_effect=RuntimeError):
                window._on_appearance_selected("dark")
            tokens.set_active_mode("corporate")  # the sheet is still Corporate
            assert_filters_work()

    def test_retro_typography_uppercases_and_tracks_titles(self) -> None:
        """Retro headings: uppercase + 0.16em tracking, restored on exit."""
        from cursor_shuffle.ui import DARK_STYLESHEET

        self.app.setStyleSheet(DARK_STYLESHEET)
        window = self._make_appearance_window()
        try:
            title = window.views.auto.section_title
            plain = title.text()
            self.assertEqual(title.objectName(), "sectionTitle")
            self.assertNotEqual(plain, plain.upper())

            with patch.object(window, "show_toast"):
                window._on_appearance_selected("retro")
            self.app.processEvents()
            self.assertEqual(title.text(), plain.upper())
            self.assertEqual(title.font().letterSpacing(), 2.0)

            # A retranslate (language change) keeps the retro treatment.
            window._retranslate_ui()
            self.assertEqual(title.text(), plain.upper())
            self.assertEqual(title.font().letterSpacing(), 2.0)

            # Leaving retro restores plain case and default tracking.
            with patch.object(window, "show_toast"):
                window._on_appearance_selected("dark")
            self.app.processEvents()
            self.assertEqual(title.text(), plain)
            self.assertEqual(title.font().letterSpacing(), 100.0)
        finally:
            self._close_appearance_window(window)

    def test_retro_typography_applies_at_startup(self) -> None:
        """A saved retro appearance styles headings during construction."""
        from cursor_shuffle.ui import DARK_STYLESHEET
        from cursor_shuffle.ui.theme import tokens

        self.app.setStyleSheet(DARK_STYLESHEET)
        window = self._make_appearance_window(appearance="retro")
        try:
            self.assertEqual(tokens.active_mode(), "retro")
            title = window.views.auto.section_title
            self.assertEqual(title.text(), title.text().upper())
            self.assertNotEqual(title.text(), window.tr_key("grp_shuffle"))
            self.assertEqual(title.font().letterSpacing(), 2.0)
            # The header icon group reflects the saved mode at startup.
            self.assertTrue(window.header_appearance_buttons["retro"].isChecked())
            self.assertFalse(window.header_appearance_buttons["dark"].isChecked())
        finally:
            self._close_appearance_window(window)

    def test_sidebar_navigation_stays_left_and_about_stays_bottom(self) -> None:
        from cursor_shuffle.ui.theme.tokens import NAV_SIDEBAR_COMPACT_WIDTH, NAV_SIDEBAR_WIDTH
        from cursor_shuffle.ui.views.sidebar import (
            PAGE_ABOUT, PAGE_AUTOMATION, PAGE_EDITOR, PAGE_LIBRARY, PAGE_SETTINGS, PAGE_SHOP,
        )

        window = self._make_appearance_window()
        try:
            window.show()
            self.app.processEvents()
            sidebar = window.views.sidebar
            self.assertEqual(sidebar.width(), NAV_SIDEBAR_WIDTH)
            self.assertEqual(sidebar.mapTo(window.centralWidget(), QPoint(0, 0)).x(), 0)
            header_pos = window.views.header.mapTo(window.centralWidget(), QPoint(0, 0))
            self.assertEqual(header_pos.x(), sidebar.width())
            self.assertEqual(window.pages.currentIndex(), PAGE_LIBRARY)
            buttons = window.view_tab_buttons
            self.assertEqual(
                [button.text() for button in buttons],
                ["Library", "Automation", "Shop", "Editor", "Settings", "About"],
            )
            self.assertEqual(window.pages.count(), len(buttons))
            for button in buttons:
                self.assertFalse(button.icon().isNull())
                self.assertEqual(button.toolTip(), button.text())
            self.assertLess(buttons[PAGE_LIBRARY].y(), buttons[PAGE_AUTOMATION].y())
            self.assertLess(buttons[PAGE_AUTOMATION].y(), buttons[PAGE_SHOP].y())
            self.assertLess(buttons[PAGE_SHOP].y(), buttons[PAGE_EDITOR].y())
            self.assertLess(buttons[PAGE_EDITOR].y(), buttons[PAGE_SETTINGS].y())
            self.assertGreater(buttons[PAGE_ABOUT].mapTo(sidebar, QPoint()).y(), buttons[PAGE_SETTINGS].mapTo(sidebar, QPoint()).y() + 100)
            self.assertLessEqual(sidebar.height() - buttons[PAGE_ABOUT].geometry().bottom(), 16)

            with patch.object(window, "_sync_system_toggles_async") as sync:
                for index, page in (
                    (PAGE_AUTOMATION, window.views.auto.page), (PAGE_SHOP, window.views.shop),
                    (PAGE_EDITOR, window.views.editor), (PAGE_SETTINGS, window.views.settings.page),
                    (PAGE_ABOUT, window.views.about.page), (PAGE_LIBRARY, window.pages.widget(PAGE_LIBRARY)),
                ):
                    self.assertEqual(window.pages.indexOf(page), index)
                    buttons[index].click()
                    self.assertIs(window.pages.currentWidget(), page)
                    self.assertEqual(window.views.header.title_lbl.text(), buttons[index].text())
                    self.assertTrue(buttons[index].isChecked())
                    self.assertIs(window.focusWidget(), buttons[index])
                    self.assertEqual(sum(button.isChecked() for button in buttons), 1)
                sync.assert_called_once_with()

            window.resize(900, 620)
            self.app.processEvents()
            self.assertEqual(sidebar.width(), NAV_SIDEBAR_COMPACT_WIDTH)
            self.assertTrue(sidebar._brand_title.isHidden())
            self.assertTrue(buttons[PAGE_SETTINGS].property("compact"))
            self.assertEqual(buttons[PAGE_SETTINGS].accessibleName(), "Settings")
            self.assertEqual(window.views.library.sidebar.width(), 300)
            self.assertGreater(window.pages.width(), 800)
            self.assertLessEqual(sidebar.height() - buttons[PAGE_ABOUT].geometry().bottom(), 16)

            window.resize(1220, 820)
            self.app.processEvents()
            self.assertEqual(sidebar.width(), NAV_SIDEBAR_WIDTH)
            self.assertFalse(sidebar._brand_title.isHidden())
            self.assertFalse(buttons[PAGE_SETTINGS].property("compact"))
            self.assertEqual(window.views.library.sidebar.width(), 372)
        finally:
            self._close_appearance_window(window)

    def test_editor_placeholder_matches_shop_and_retranslates(self) -> None:
        from cursor_shuffle.ui.views.sidebar import PAGE_EDITOR, PAGE_SHOP

        window = self._make_appearance_window()
        try:
            window.show()
            self.app.processEvents()
            pages = (window.views.shop, window.views.editor)
            titles = [page.findChild(QLabel, "stateTitle") for page in pages]
            for page, title in zip(pages, titles):
                self.assertIsNotNone(title)
                self.assertEqual(page.layout().count(), 1)
                self.assertEqual(page.layout().alignment(), Qt.AlignmentFlag.AlignCenter)
                self.assertEqual(page.layout().itemAt(0).alignment(), Qt.AlignmentFlag.AlignCenter)
                self.assertEqual(title.text(), "Coming soon")
            self.assertEqual(titles[0].font(), titles[1].font())
            self.assertEqual(titles[0].palette(), titles[1].palette())
            self.assertNotEqual(window.view_tab_buttons[PAGE_SHOP].icon().cacheKey(),
                                window.view_tab_buttons[PAGE_EDITOR].icon().cacheKey())

            with patch.object(window, "_sync_system_toggles_async") as sync:
                window.view_tab_buttons[PAGE_EDITOR].click()
                self.assertIs(window.pages.currentWidget(), window.views.editor)
                self.assertEqual(window.views.header.title_lbl.text(), "Editor")
                self.assertLessEqual(abs(titles[1].geometry().center().x() - pages[1].rect().center().x()), 1)
                self.assertLessEqual(abs(titles[1].geometry().center().y() - pages[1].rect().center().y()), 1)
                sync.assert_not_called()

            window.i18n.set_language("vi")
            window._retranslate_ui()
            self.assertEqual(window.view_tab_buttons[PAGE_EDITOR].text(), "Editor")
            self.assertEqual(window.view_tab_buttons[PAGE_EDITOR].toolTip(), "Editor")
            self.assertEqual(window.view_tab_buttons[PAGE_EDITOR].accessibleName(), "Editor")
            self.assertEqual(window.views.header.title_lbl.text(), "Editor")
            self.assertEqual(window.view_tab_buttons[PAGE_SHOP].text(), "Cửa hàng")
            self.assertEqual([title.text() for title in titles], ["Sắp ra mắt", "Sắp ra mắt"])
        finally:
            self._close_appearance_window(window)

    def test_sidebar_toggle_collapses_and_expands_without_changing_page(self) -> None:
        from cursor_shuffle.ui.theme.tokens import NAV_SIDEBAR_COMPACT_WIDTH, NAV_SIDEBAR_WIDTH
        from cursor_shuffle.ui.views.sidebar import PAGE_SETTINGS

        window = self._make_appearance_window()
        try:
            window.show()
            self.app.processEvents()
            sidebar = window.views.sidebar
            toggle = sidebar.toggle_button
            self.assertTrue(sidebar.isAncestorOf(toggle))
            self.assertEqual(window.view_group.id(toggle), -1)
            self.assertEqual(toggle.focusPolicy(), Qt.FocusPolicy.StrongFocus)
            self.assertEqual((toggle.width(), toggle.height()), (30, 30))
            self.assertGreater(toggle.geometry().center().x(), sidebar.width() // 2)
            self.assertEqual(toggle.text(), "")
            self.assertEqual(toggle.toolTip(), "Collapse sidebar")
            self.assertEqual(toggle.accessibleName(), toggle.toolTip())
            self.assertFalse(toggle.icon().isNull())
            with patch.object(window, "_sync_system_toggles_async"):
                window._on_view_switched(PAGE_SETTINGS)
            with patch.object(window, "save_settings") as save:
                toggle.setFocus()
                QTest.keyClick(toggle, Qt.Key.Key_Space)
                self.app.processEvents()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_COMPACT_WIDTH)
                self.assertTrue(toggle.isChecked())
                self.assertTrue(toggle.property("compact"))
                self.assertLessEqual(abs(toggle.geometry().center().x() - sidebar.rect().center().x()), 1)
                self.assertTrue(sidebar._brand_title.isHidden())
                self.assertTrue(window.view_tab_buttons[PAGE_SETTINGS].property("compact"))
                self.assertEqual(window.view_tab_buttons[PAGE_SETTINGS].accessibleName(), "Settings")
                self.assertEqual(window.pages.currentIndex(), PAGE_SETTINGS)
                self.assertTrue(window.view_tab_buttons[PAGE_SETTINGS].isChecked())
                self.assertEqual(window.views.library.sidebar.width(), 372)
                self.assertEqual(toggle.text(), "")
                self.assertEqual(toggle.toolTip(), "Expand sidebar")
                self.assertEqual(toggle.accessibleName(), toggle.toolTip())
                self.assertIs(window.settings["sidebar_compact"], True)
                save.assert_called_once_with()

                QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_WIDTH)
                self.assertFalse(toggle.isChecked())
                self.assertFalse(toggle.property("compact"))
                self.assertFalse(sidebar._brand_title.isHidden())
                self.assertFalse(window.view_tab_buttons[PAGE_SETTINGS].property("compact"))
                self.assertEqual(window.pages.currentIndex(), PAGE_SETTINGS)
                self.assertEqual(toggle.text(), "")
                self.assertEqual(toggle.toolTip(), "Collapse sidebar")
                self.assertEqual(toggle.accessibleName(), toggle.toolTip())
                self.assertIsNone(window.settings["sidebar_compact"])
                self.assertEqual(save.call_count, 2)
        finally:
            self._close_appearance_window(window)

    def test_sidebar_toggle_keeps_manual_choice_and_restores_responsive_behavior(self) -> None:
        from cursor_shuffle.ui.theme.tokens import (
            NAV_SIDEBAR_BREAKPOINT,
            NAV_SIDEBAR_COMPACT_WIDTH,
            NAV_SIDEBAR_WIDTH,
        )

        window = self._make_appearance_window()
        try:
            window.show()
            self.app.processEvents()
            sidebar = window.views.sidebar
            toggle = sidebar.toggle_button
            with patch.object(window, "save_settings") as save:
                window.resize(NAV_SIDEBAR_BREAKPOINT - 1, 620)
                self.app.processEvents()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_COMPACT_WIDTH)
                self.assertTrue(toggle.isChecked())
                self.assertEqual(toggle.text(), "")
                self.assertEqual(toggle.toolTip(), "Expand sidebar")
                save.assert_not_called()

                toggle.click()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_WIDTH)
                self.assertIs(window.settings["sidebar_compact"], False)
                save.assert_called_once_with()
                window.resize(1220, 820)
                self.app.processEvents()
                window.resize(900, 620)
                self.app.processEvents()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_WIDTH)
                self.assertEqual(window.views.library.sidebar.width(), 300)
                self.assertEqual(save.call_count, 1)

                toggle.click()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_COMPACT_WIDTH)
                self.assertIsNone(window.settings["sidebar_compact"])
                window.resize(1220, 820)
                self.app.processEvents()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_WIDTH)
                self.assertEqual(save.call_count, 2)

                toggle.click()
                self.assertIs(window.settings["sidebar_compact"], True)
                window.resize(900, 620)
                self.app.processEvents()
                window.resize(1220, 820)
                self.app.processEvents()
                self.assertEqual(sidebar.width(), NAV_SIDEBAR_COMPACT_WIDTH)
                self.assertEqual(save.call_count, 3)
        finally:
            self._close_appearance_window(window)

    def test_sidebar_toggle_restores_saved_choice_at_startup(self) -> None:
        from cursor_shuffle.ui.theme.tokens import NAV_SIDEBAR_COMPACT_WIDTH, NAV_SIDEBAR_WIDTH

        for preference, size, width in (
            (True, (1220, 820), NAV_SIDEBAR_COMPACT_WIDTH),
            (False, (900, 620), NAV_SIDEBAR_WIDTH),
        ):
            with self.subTest(preference=preference):
                window = self._make_appearance_window(sidebar_compact=preference)
                try:
                    window.resize(*size)
                    window.show()
                    self.app.processEvents()
                    sidebar = window.views.sidebar
                    self.assertEqual(sidebar.width(), width)
                    self.assertEqual(sidebar.toggle_button.isChecked(), preference)
                    self.assertEqual(sidebar._brand_title.isHidden(), preference)
                    self.assertEqual(sidebar.toggle_button.text(), "")
                    self.assertEqual(
                        sidebar.toggle_button.toolTip(), "Expand sidebar" if preference else "Collapse sidebar"
                    )
                    self.assertEqual(sidebar.toggle_button.accessibleName(), sidebar.toggle_button.toolTip())
                finally:
                    self._close_appearance_window(window)

    def test_sidebar_toggle_retranslates_in_both_states(self) -> None:
        window = self._make_appearance_window()
        try:
            toggle = window.views.sidebar.toggle_button
            window.i18n.set_language("vi")
            window._retranslate_ui()
            self.assertEqual(toggle.text(), "")
            self.assertEqual(toggle.toolTip(), "Thu gọn thanh bên")
            self.assertEqual(toggle.accessibleName(), toggle.toolTip())
            toggle.click()
            self.assertEqual(toggle.text(), "")
            self.assertEqual(toggle.toolTip(), "Mở rộng thanh bên")
            self.assertEqual(toggle.accessibleName(), toggle.toolTip())
            window.i18n.set_language("en")
            window._retranslate_ui()
            self.assertEqual(toggle.text(), "")
            self.assertEqual(toggle.toolTip(), "Expand sidebar")
            self.assertEqual(toggle.accessibleName(), toggle.toolTip())
        finally:
            self._close_appearance_window(window)

    def test_sidebar_icons_and_settings_follow_every_appearance(self) -> None:
        from PySide6.QtCore import QSize
        from cursor_shuffle.ui.theme import tokens
        from cursor_shuffle.ui.theme.stylesheet import build_stylesheet
        from cursor_shuffle.ui.views.sidebar import PAGE_EDITOR, PAGE_LIBRARY

        window = self._make_appearance_window()
        try:
            for mode in ("dark", "light", "corporate", "retro"):
                with self.subTest(mode=mode):
                    window.view_tab_buttons[PAGE_LIBRARY].click()
                    with patch.object(window, "show_toast"):
                        window._on_appearance_selected(mode)
                    self.assertTrue(window.header_appearance_buttons[mode].isChecked())
                    palette = tokens.palette()
                    expected = QColor(palette.accent_fg)
                    image = window.view_tab_buttons[PAGE_LIBRARY].icon().pixmap(QSize(18, 18)).toImage()
                    colors = [image.pixelColor(x, y) for y in range(image.height()) for x in range(image.width())]
                    self.assertTrue(any(color.alpha() > 0 and color.rgb() == expected.rgb() for color in colors))
                    editor_button = window.view_tab_buttons[PAGE_EDITOR]
                    image = editor_button.icon().pixmap(QSize(18, 18)).toImage()
                    colors = [image.pixelColor(x, y) for y in range(image.height()) for x in range(image.width())]
                    inactive = QColor(palette.text_secondary)
                    self.assertTrue(any(color.alpha() > 0 and color.rgb() == inactive.rgb() for color in colors))
                    editor_button.click()
                    image = editor_button.icon().pixmap(QSize(18, 18)).toImage()
                    colors = [image.pixelColor(x, y) for y in range(image.height()) for x in range(image.width())]
                    self.assertTrue(any(color.alpha() > 0 and color.rgb() == expected.rgb() for color in colors))
                    self.assertIs(window.pages.currentWidget(), window.views.editor)
                    self.assertEqual(window.views.header.title_lbl.text(), "Editor")
                    shop_title = window.views.shop.findChild(QLabel, "stateTitle")
                    editor_title = window.views.editor.findChild(QLabel, "stateTitle")
                    shop_title.ensurePolished()
                    editor_title.ensurePolished()
                    self.assertEqual(editor_title.text(), shop_title.text())
                    self.assertEqual(editor_title.font(), shop_title.font())
                    self.assertEqual(editor_title.palette(), shop_title.palette())
                    window.view_tab_buttons[PAGE_LIBRARY].click()
                    toggle = window.views.sidebar.toggle_button
                    for collapsed in (False, True):
                        if toggle.isChecked() != collapsed:
                            toggle.click()
                        self.assertEqual(toggle.text(), "")
                        self.assertEqual(toggle.toolTip(), "Expand sidebar" if collapsed else "Collapse sidebar")
                        self.assertEqual(toggle.accessibleName(), toggle.toolTip())
                        image = toggle.icon().pixmap(QSize(16, 16)).toImage()
                        colors = [image.pixelColor(x, y) for y in range(image.height()) for x in range(image.width())]
                        self.assertTrue(any(color.alpha() > 0 and color.rgb() == expected.rgb() for color in colors))
                    toggle.click()
                    sheet = build_stylesheet(mode)
                    self.assertIn("QFrame#navigationSidebar", sheet)
                    self.assertIn("QPushButton#viewTabBtn:checked", sheet)
                    self.assertIn("QPushButton#sidebarToggle:focus", sheet)
        finally:
            self._close_appearance_window(window)

    def test_header_holds_the_theme_switch_and_the_default_settings_button(self) -> None:
        from cursor_shuffle.ui.views.sidebar import PAGE_AUTOMATION, PAGE_LIBRARY, PAGE_SETTINGS

        window = self._make_appearance_window()
        try:
            header = window.views.header
            window.settings["active_theme"] = window.current_id = "a-very-long-theme-name-" * 6
            window._update_status_indicator()
            window.show()
            window.resize(900, 620)
            for page in (PAGE_AUTOMATION, PAGE_SETTINGS):
                window._on_view_switched(page)
                self.app.processEvents()
                self.assertEqual(window.width(), 900)
                row = [
                    header.appearance_selector, header.title_lbl, header.active_badge,
                    window.header_random_btn, header.default_settings_btn,
                ]
                for left, right in zip(row, row[1:]):
                    self.assertLess(left.geometry().right(), right.x())
                self.assertLess(row[-1].geometry().right(), header.width())
            window._on_view_switched(PAGE_LIBRARY)
            self.assertFalse(header.default_settings_btn.isVisible())
            # Nothing is left to switch or to save on the pages themselves.
            for page in (window.views.settings.page, window.views.auto.page):
                self.assertFalse(page.findChildren(QPushButton, "segBtn"))
                self.assertFalse(page.findChildren(QPushButton, "primaryBtn"))
            self.assertTrue(window.views.auto.page.isAncestorOf(window.trigger_checks["timer"]))
            self.assertIs(window.views.auto.public_shortcuts, window.views.settings.public_shortcuts)
            self.assertIs(window.views.auto.cli_hint, window.views.settings.cli_hint)
        finally:
            self._close_appearance_window(window)

    def test_corporate_elevation_shadow_hover_lift_and_press_scale(self) -> None:
        """Corporate emulates box-shadow, hover lift and the active scale."""
        host = QWidget()
        host.resize(420, 320)
        card = QFrame(host)
        card.setObjectName("card")
        card.setGeometry(20, 20, 380, 280)
        btn = QPushButton("Apply", card)
        btn.setObjectName("primaryBtn")
        btn.setGeometry(24, 24, 200, 46)  # free geometry: no layout to reclaim it
        host.show()
        self.app.processEvents()
        try:
            # Flat appearances stay flat: no shadow is attached in dark.
            apply_appearance(self.app, "dark")
            self.assertIsNone(card.graphicsEffect())
            self.assertIsNone(btn.graphicsEffect())

            apply_appearance(self.app, "corporate")
            self.app.processEvents()
            card_fx = card.graphicsEffect()
            btn_fx = btn.graphicsEffect()
            self.assertIsInstance(card_fx, QGraphicsDropShadowEffect)
            self.assertIsInstance(btn_fx, QGraphicsDropShadowEffect)
            assert isinstance(card_fx, QGraphicsDropShadowEffect)
            assert isinstance(btn_fx, QGraphicsDropShadowEffect)
            # Rest step: 0 1px shadow, tight blur.
            self.assertEqual(card_fx.offset().y(), 1.0)
            self.assertEqual(btn_fx.blurRadius(), 4.0)

            # Hover: shadow deepens to the spec hover step and both the
            # button and its card lift by 2px.
            QTest.mouseMove(btn, QPoint(20, 10))
            QTest.qWait(220)
            self.app.processEvents()
            self.assertEqual(btn.geometry().y(), 22)
            self.assertEqual(card.geometry().y(), 18)
            self.assertEqual(btn_fx.offset().y(), 4.0)
            self.assertEqual(btn_fx.blurRadius(), 12.0)
            self.assertEqual(card_fx.offset().y(), 4.0)

            # Press: lift drops and the button scales to 98%.
            QTest.mousePress(btn, Qt.MouseButton.LeftButton, pos=QPoint(100, 23))
            self.app.processEvents()
            self.assertEqual(btn.geometry().width(), 196)
            self.assertEqual(btn.geometry().height(), 45)
            self.assertEqual(btn.geometry().y(), 24)  # lift dropped

            # Release restores the size and re-applies the lift (still hovered).
            QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, pos=QPoint(100, 23))
            self.app.processEvents()
            self.assertEqual(btn.geometry().width(), 200)
            self.assertEqual(btn.geometry().height(), 46)
            self.assertEqual(btn.geometry().y(), 22)

            # Leaving restores rest geometry and the rest shadow.
            QTest.mouseMove(host, QPoint(410, 310))
            QTest.qWait(220)
            self.app.processEvents()
            self.assertEqual(btn.geometry().y(), 24)
            self.assertEqual(card.geometry().y(), 20)
            self.assertEqual(btn_fx.offset().y(), 1.0)
        finally:
            apply_appearance(self.app, "dark")
            self.app.processEvents()
            host.close()
            host.deleteLater()

    def test_corporate_focus_ring_offsets_and_detaches(self) -> None:
        """The focus ring floats 2px off the widget and follows its geometry."""
        host = QWidget()
        host.resize(420, 220)
        card = QFrame(host)
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        edit = QLineEdit("search")
        card_layout.addWidget(edit)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(11, 11, 11, 11)
        layout.addWidget(card)
        host.show()
        self.app.processEvents()
        try:
            apply_appearance(self.app, "corporate")
            self.app.processEvents()
            self.assertIsInstance(card.graphicsEffect(), QGraphicsDropShadowEffect)

            edit.setFocus()
            self.app.processEvents()
            controller = elevation_controller(self.app)
            self.assertIsNotNone(controller)
            assert controller is not None
            ring = controller.focus_ring
            self.assertIsNotNone(ring)
            assert ring is not None
            self.assertTrue(ring.isVisible())
            self.assertIs(ring.parentWidget(), card)
            self.assertIs(self.app.focusWidget(), edit)  # ring never steals focus
            # Ring geometry = widget geometry grown by gap(2)+ring(2)+margin(1).
            self.assertEqual(ring.geometry().x(), edit.geometry().x() - 5)
            self.assertEqual(ring.geometry().y(), edit.geometry().y() - 5)
            self.assertEqual(ring.geometry().width(), edit.geometry().width() + 10)
            self.assertEqual(ring.geometry().height(), edit.geometry().height() + 10)

            # Painted bands: Action Blue at the ring, canvas colour in the gap.
            image = ring.grab().toImage()
            ring_px = image.pixelColor(image.width() // 2, 2)
            gap_px = image.pixelColor(image.width() // 2, 4)
            self.assertLess(abs(ring_px.red() - 0x3B), 40)
            self.assertGreater(ring_px.blue(), 200)
            self.assertEqual(gap_px.name(), "#f8fafc")

            # Moving the widget (layout) moves the ring with it.
            edit.setMinimumWidth(300)
            self.app.processEvents()
            self.assertEqual(ring.geometry().width(), edit.geometry().width() + 10)

            edit.clearFocus()
            self.app.processEvents()
            self.assertFalse(ring.isVisible())

            # Switching away from Corporate removes shadow and ring together.
            apply_appearance(self.app, "dark")
            self.app.processEvents()
            self.assertIsNone(card.graphicsEffect())
            self.assertFalse(ring.isVisible())
        finally:
            apply_appearance(self.app, "dark")
            self.app.processEvents()
            host.close()
            host.deleteLater()


    def test_state_panel_labels_wrap_within_panel_width(self) -> None:
        """Long empty-state text wraps inside the panel instead of overflowing."""
        from cursor_shuffle.ui.components.widgets import make_state_panel

        host = QWidget()
        host.resize(372, 600)
        panel, icon_lbl, title_lbl, body_lbl = make_state_panel(
            "library",
            "Không tìm thấy theme con trỏ nào trong thư mục này cả",
            "Hãy nhập cursor pack hoặc thả ZIP / thư mục vào đây để bắt đầu.",
        )
        panel.setParent(host)
        panel.setStyleSheet(CURSOR_SHUFFLE_STYLESHEET)
        panel.setGeometry(6, 6, 360, 588)
        host.show()
        self.app.processEvents()
        try:
            # Labels must stay inside the panel's layout content box
            # (contentsRect inset by the 24px layout margins).
            content = panel.contentsRect().adjusted(24, 0, -24, 0)
            for lbl in (title_lbl, body_lbl):
                self.assertGreaterEqual(lbl.geometry().x(), content.x())
                self.assertLessEqual(lbl.geometry().right(), content.right())
                self.assertEqual(lbl.geometry().width(), content.width())
            # At sidebar width both labels must wrap to more than one line…
            self.assertGreater(title_lbl.height(), title_lbl.fontMetrics().lineSpacing())
            self.assertGreater(body_lbl.height(), body_lbl.fontMetrics().lineSpacing())
            # …while the fixed-size icon stays horizontally centered.
            self.assertEqual(icon_lbl.geometry().x(), (panel.width() - 40) // 2)
        finally:
            host.close()
            host.deleteLater()

    def test_state_panel_stays_pinned_to_list_after_layout_and_resize(self) -> None:
        """The empty-state overlay follows the list geometry, never stale/default."""
        from cursor_shuffle.core.randomizer import default_settings
        from cursor_shuffle.ui.state import LIBRARY_EMPTY

        settings = default_settings()
        settings.update({"language": "vi", "random_included_initialized": True})
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch("cursor_shuffle.ui.can_listen_global_mouse_clicks", return_value=(False, "unsupported")),
            patch.object(MainWindow, "refresh"),
        ):
            window = MainWindow(start_hidden=True)
        try:
            window.resize(1220, 820)
            window.show()
            self.app.processEvents()
            library = window.views.library
            panel = library.state_panel
            library.set_state_card(LIBRARY_EMPTY)
            self.app.processEvents()

            def assert_pinned() -> None:
                self.assertTrue(panel.isVisible())
                self.assertEqual(
                    panel.geometry(), window.list.geometry().adjusted(6, 6, -6, -6)
                )
                content = panel.contentsRect().adjusted(24, 0, -24, 0)
                for lbl in (library._state_title, library._state_body):
                    self.assertGreaterEqual(lbl.geometry().x(), content.x())
                    self.assertLessEqual(lbl.geometry().right(), content.right())

            assert_pinned()
            window.resize(1100, 700)
            self.app.processEvents()
            assert_pinned()
        finally:
            window._quitting = True
            window.close()
            window.deleteLater()

    def test_preview_light_tile_uses_light_checker_palette(self) -> None:
        """The preview's Light background must stay light in dark appearance."""
        from cursor_shuffle.ui.theme import tokens
        from cursor_shuffle.ui.components.preview import CheckerboardCanvas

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

    def test_language_choice_retranslates_existing_ui_and_restore_updates_translator(self) -> None:
        from cursor_shuffle.core.i18n import get_translator, set_default_language
        from cursor_shuffle.core.randomizer import default_settings, load_settings_file, save_settings_file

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
                    default_button = window.views.header.default_settings_btn
                    self.assertEqual(window.view_tab_buttons[0].text(), "Library")
                    self.assertEqual(default_button.text(), "Default settings")
                    self.assertEqual(window.preview.title_lbl.text(), "Preview")
                    self.assertEqual(window.search.placeholderText(), "Search themes...")

                    with patch.object(window, "show_toast") as toast:
                        window.lang_combo.setCurrentIndex(window.lang_combo.findData("vi"))
                    window._flush_settings()
                    self.assertEqual(load_settings_file(config)["language"], "vi")
                    self.assertEqual(window.settings["language"], "vi")
                    self.assertEqual(window.lang_combo.currentData(), "vi")
                    self.assertEqual(window.i18n.lang, "vi")
                    self.assertEqual(get_translator().lang, "vi")
                    self.assertEqual(window.centralWidget(), central_widget)

                    self.assertEqual(window.view_tab_buttons[0].text(), "Thư viện")
                    self.assertEqual(window.view_tab_buttons[1].text(), "Tự động")
                    self.assertEqual(window.view_tab_buttons[2].text(), "Cửa hàng")
                    self.assertEqual(window.view_tab_buttons[3].text(), "Editor")
                    self.assertEqual(window.view_tab_buttons[4].text(), "Cài đặt")
                    self.assertEqual(window.view_tab_buttons[5].text(), "Thông tin")
                    self.assertEqual(default_button.text(), "Cài đặt mặc định")
                    self.assertEqual(window.default_cursor_btn.text(), "Mặc định hệ thống")
                    self.assertEqual(window.preview.title_lbl.text(), "Xem trước")
                    if not window.themes:
                        self.assertEqual(window.title.text(), "Chọn một cursor pack")
                        self.assertEqual(window.info.text(), "Không tìm thấy theme hợp lệ.")
                    self.assertEqual(window.search.placeholderText(), "Tìm theme...")
                    self.assertEqual(window.close_behavior_combo.itemText(0), "Tự động (khay nếu có, nếu không thu nhỏ)")
                    self.assertEqual(window.pool_mode_combo.itemText(0), "Theme đã tick")
                    self.assertEqual(window.pin_combos["default"].itemText(0), "— Không ghim —")
                    self.assertEqual(window.interval.suffix(), "")
                    self.assertIn("Nền tảng:", window.status_right_lbl.text())
                    self.assertEqual(Translator(load_settings_file(config)["language"]).lang, "vi")
                    self.assertEqual(toast.call_args.args[0], "Đã áp dụng ngôn ngữ giao diện.")

                    window.settings["language"] = "en"
                    window._apply_restored_settings_to_ui()
                    self.assertEqual(window.i18n.lang, "en")
                    self.assertEqual(get_translator().lang, "en")
                    self.assertEqual(default_button.text(), "Default settings")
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
            _hand_over_to_agent_later=Mock(),
        )
        MainWindow._on_tray_activated(visible, QSystemTrayIcon.ActivationReason.Trigger)
        visible.hide.assert_called_once_with()
        visible._hand_over_to_agent_later.assert_called_once_with()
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
                # The panel shows a one-line summary; the long text lives in the
                # tooltip so the preview keeps its height.
                self.assertEqual(window.info.text(), translator.tr("mixed_pack_summary"))
                self.assertEqual(window.info.toolTip(), translator.tr("mixed_pack_hint"))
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
                # default + left_ptr are aliases of one role: a single tile.
                self.assertEqual(len(window.preview._tiles), 1)
                self.assertEqual(window.preview._preview_grid.count(), 1)
                # Thumbnail priming must not be skipped because of the stale
                # suspended flag; the window has been visible all along.
                self.assertTrue(window._thumb_theme_paths)
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_preview_play_chip_only_shows_for_animated_themes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            static = Path(tmp) / "Static"
            animated = Path(tmp) / "Animated"
            for theme in (static, animated):
                (theme / "cursors").mkdir(parents=True)
                (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            _write_solid_xcursor(static / "cursors" / "default", b"\x00\x00\xff\xff")
            _write_animated_xcursor(
                animated / "cursors" / "wait", (b"\x00\x00\xff\xff", b"\x00\xff\x00\xff")
            )

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            try:
                preview.load_theme(static, preferred_size=16, blocking=True)
                self.assertTrue(preview.btn_play.isHidden())

                preview.load_theme(animated, preferred_size=16, blocking=True)
                self.assertFalse(preview.btn_play.isHidden())
                self.assertTrue(preview._anim_timer.isActive())

                preview.btn_play.click()
                self.assertFalse(preview._anim_timer.isActive())
                self.assertFalse(preview.btn_play.isHidden(), "paused themes keep the control")
            finally:
                preview.close()
                preview.deleteLater()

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
            # default and left_ptr alias the same role, so they share a tile.
            self.assertEqual(len(preview._tiles), 1)
            self.assertEqual(preview._tile_cursor_names, ["left_ptr"])
            self.assertIsNotNone(preview._preview_scroll.widget())
            self.assertEqual(preview._preview_grid.count(), 1)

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

    def test_preview_collapsed_strip_shows_only_main_cursors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            for name in (
                "default", "left_ptr", "hand2", "text", "wait", "help",
                "crosshair", "not-allowed", "fleur", "pencil", "watch",
            ):
                (theme / "cursors" / name).write_bytes(b"not a real cursor")

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            emitted: list[bool] = []
            preview.collapsedChanged.connect(emitted.append)
            try:
                preview.load_theme(theme, preferred_size=16, blocking=True)
                total = len(preview._tiles)
                self.assertGreater(total, 8)

                preview.set_collapsed(True)
                self.assertTrue(preview.is_collapsed())
                self.assertEqual(emitted, [True])
                self.assertTrue(preview._preview_scroll.isHidden())
                self.assertFalse(preview._strip_widget.isHidden())
                self.assertLessEqual(preview.maximumHeight(), 210)
                visible_in_strip = [
                    name for name, tile in zip(preview._tile_cursor_names, preview._tile_widgets)
                    if not tile.isHidden()
                ]
                self.assertLessEqual(len(visible_in_strip), 8)
                self.assertIn("left_ptr", visible_in_strip)  # the main cursor

                preview.set_collapsed(False)
                self.assertEqual(emitted, [True, False])
                self.assertFalse(preview._preview_scroll.isHidden())
                self.assertGreater(preview.maximumHeight(), 210)
            finally:
                preview.close()
                preview.deleteLater()

    def test_preview_cursor_folders_group_collapse_and_drop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            for name in ("default", "hand2", "text", "wait"):
                (theme / "cursors" / name).write_bytes(b"not a real cursor")

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            layouts: list[tuple[str, dict]] = []
            preview.foldersChanged.connect(lambda key, data: layouts.append((key, data)))
            try:
                preview.load_theme(theme, preferred_size=16, blocking=True)
                folder_id = preview.create_cursor_folder("Grouped")
                self.assertTrue(folder_id)
                self.assertTrue(preview.move_cursor("hand2", folder_id))
                self.assertEqual(preview._folder_tree.parent_of("hand2"), folder_id)
                self.assertIn(folder_id, preview._folder_headers)
                self.assertFalse(preview._folder_headers[folder_id].isHidden())
                # 4 tiles + 1 folder heading in the grid.
                self.assertEqual(preview._preview_grid.count(), 5)
                self.assertEqual(layouts[-1][0], "Demo")
                self.assertEqual(layouts[-1][1], preview.folder_layout())

                # Collapsing hides the grouped tile but keeps its heading.
                preview.toggle_cursor_folder(folder_id)
                hand_tile = preview._tile_widgets[preview._tile_cursor_names.index("hand2")]
                self.assertTrue(hand_tile.isHidden())
                self.assertEqual(preview._preview_grid.count(), 4)
                preview.toggle_cursor_folder(folder_id)

                # Dropping a tile payload onto the heading moves it inside.
                from PySide6.QtCore import QPointF

                class _Drop:
                    def __init__(self, mime):
                        self._mime = mime

                    def mimeData(self):
                        return self._mime

                    def position(self):
                        return QPointF(5, 5)

                header = preview._folder_headers[folder_id]
                mime = preview._drag_payload("cursor", "wait")
                self.assertEqual(preview._parse_drag_mime(mime), ("cursor", "wait"))
                self.assertTrue(preview._preview_drop(header, _Drop(mime)))
                self.assertEqual(preview._folder_tree.parent_of("wait"), folder_id)

                # Ungrouping promotes children back to the top level.
                self.assertTrue(preview.ungroup_cursor_folder(folder_id))
                self.assertEqual(preview._folder_tree.parent_of("hand2"), "")
                self.assertNotIn(folder_id, preview._folder_headers)
            finally:
                preview.close()
                preview.deleteLater()

    def test_preview_tiles_refit_when_window_narrows(self) -> None:
        """Tiles re-space to the preview width; none is cut off at the edge."""
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            for index in range(24):
                (theme / "cursors" / f"cursor-{index:02d}").write_bytes(b"not a real cursor")

            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            try:
                preview.resize(1000, 500)
                preview.show()
                self.app.processEvents()
                preview.load_theme(theme, preferred_size=16, blocking=True)
                self.app.processEvents()

                def first_row_tiles() -> list:
                    return sorted(
                        (t for t in preview._tile_widgets if t.y() == min(w.y() for w in preview._tile_widgets)),
                        key=lambda t: t.x(),
                    )

                wide = len(first_row_tiles())
                self.assertGreaterEqual(wide, 6)

                preview.resize(420, 500)
                for _ in range(3):
                    self.app.processEvents()
                viewport = preview._preview_scroll.viewport()
                row = first_row_tiles()
                self.assertLess(len(row), wide)
                self.assertEqual(
                    preview._preview_scroll.horizontalScrollBarPolicy(),
                    Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
                )
                for tile in preview._tile_widgets:
                    right = tile.mapTo(viewport, QPoint(0, 0)).x() + tile.width()
                    self.assertLessEqual(right, viewport.width())
                # The row fills the frame: its right gap is at most one margin.
                last = row[-1]
                gap = viewport.width() - (last.mapTo(viewport, QPoint(0, 0)).x() + last.width())
                self.assertLessEqual(gap, 16)
            finally:
                preview.close()
                preview.deleteLater()

    def test_size_pill_reflects_saved_size(self) -> None:
        """The pill shows the saved size, not the creation-time default."""
        settings = {
            "random_included_initialized": True,
            "language": "en",
            "hotkey": "",
            "blz_guide_seen": True,
            "size": 32,
        }
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=dict(settings)),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
        ):
            window = MainWindow(start_hidden=True)
        try:
            self.assertEqual(window.size.value(), 32)
            self.assertEqual(window.views.library.size_value_pill.text(), "32 px")
            # The title no longer repeats the value and scale.
            self.assertEqual(window.size_title_lbl.text(), Translator("en").tr("size_group"))
        finally:
            window.close()
            window.deleteLater()

    def test_pack_folders_group_collapse_filter_and_persist(self) -> None:
        from cursor_shuffle.ui.components.library_list import (
            ROLE_FOLDER_ID,
            ROLE_KIND,
        )

        with tempfile.TemporaryDirectory() as tmp:
            records = []
            for pack_id in ("PackA", "PackB", "PackC"):
                pack_path = Path(tmp) / pack_id
                pack_path.mkdir()
                records.append({
                    "id": pack_id,
                    "name": pack_id,
                    "comment": "",
                    "user": True,
                    "count": 1,
                    "path": str(pack_path),
                    "inherits": "",
                    "missing": False,
                    "missing_roles": [],
                })
            settings = {
                "random_included_initialized": True,
                "random_included": [pack["id"] for pack in records],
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
                with patch.object(window.preview, "load_theme"):
                    window._populate_themes([dict(r) for r in records])

                def row_kinds():
                    return [
                        (
                            window.list.item(i).data(ROLE_KIND),
                            window.list.item(i).data(Qt.ItemDataRole.UserRole)
                            or window.list.item(i).data(ROLE_FOLDER_ID),
                        )
                        for i in range(window.list.count())
                    ]

                self.assertEqual(
                    row_kinds(),
                    [
                        ("pack", "CursorShuffleMixed"),
                        ("pack", "PackA"),
                        ("pack", "PackB"),
                        ("pack", "PackC"),
                    ],
                )

                folder_id = window._pack_tree.create_folder("Favorites")
                window._on_pack_node_dropped("PackB", folder_id, False, True)
                self.assertEqual(window._pack_tree.parent_of("PackB"), folder_id)
                # The grouping persists into settings immediately.
                self.assertEqual(
                    window.settings["pack_folders"], window._pack_tree.to_dict()
                )
                self.assertEqual(
                    row_kinds(),
                    [
                        ("pack", "CursorShuffleMixed"),
                        ("pack", "PackA"),
                        ("pack", "PackC"),
                        ("folder", folder_id),
                        ("pack", "PackB"),
                    ],
                )

                # Collapsing hides the grouped pack but not its heading.
                window._on_pack_folder_toggled(folder_id)
                by_id = {
                    window.list.item(i).data(Qt.ItemDataRole.UserRole)
                    or window.list.item(i).data(ROLE_FOLDER_ID): window.list.item(i)
                    for i in range(window.list.count())
                }
                self.assertFalse(by_id["PackA"].isHidden())
                self.assertFalse(by_id[folder_id].isHidden())
                self.assertTrue(by_id["PackB"].isHidden())

                # Searching resurrects matches inside collapsed folders
                # (with their ancestor headings) and hides the rest.
                window.filter_themes("PackB")
                self.assertTrue(by_id["PackB"].isHidden() is False)
                self.assertFalse(by_id[folder_id].isHidden())
                self.assertTrue(by_id["PackA"].isHidden())
                window.filter_themes("")

                # Pool bulk actions must never absorb a folder row.
                window._select_all_user_in_pool()
                self.assertEqual(
                    sorted(window.settings["random_included"]),
                    ["PackA", "PackB", "PackC"],
                )

                # Ungrouping promotes the pack back to the top level.
                window._ungroup_pack_folder(folder_id)
                self.assertEqual(window._pack_tree.parent_of("PackB"), "")
                self.assertNotIn("folder", [kind for kind, _id in row_kinds()])
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()

    def test_engine_ipc_serves_hidden_window(self) -> None:
        """Another app can drive the engines over IPC while the window is
        hidden in the tray: ping answers at once, a conversion answers when
        its background task finishes — and the window never shows."""
        import json

        class _Sock:
            def __init__(self, command: str) -> None:
                self.command = command.encode()
                self.reply = b""

            def waitForReadyRead(self, _ms: int) -> bool:
                return True

            def readAll(self) -> bytes:
                return self.command

            def write(self, data: bytes) -> None:
                self.reply += data

            def flush(self) -> None:
                pass

            def disconnectFromServer(self) -> None:
                pass

        def ipc(window, command: str) -> _Sock:
            sock = _Sock(command)
            pending = iter([True, False])
            window.ipc_server = SimpleNamespace(
                hasPendingConnections=lambda: next(pending),
                nextPendingConnection=lambda: sock,
            )
            window._on_ipc_connection()
            return sock

        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
            _write_solid_xcursor(theme / "cursors" / "left_ptr", b"\x00\x00\xff\xff")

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
                window = MainWindow(start_hidden=True)
            try:
                self.assertFalse(window.isVisible())
                reply = json.loads(ipc(window, 'ENGINE:{"action": "ping"}').reply)
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(reply["result"]["mode"], "window")
                self.assertFalse(reply["result"]["window_visible"])

                request = json.dumps({"action": "convert.xcursor_to_windows", "params": {
                    "source": str(theme), "install_root": str(Path(tmp) / "installed"),
                }})
                sock = ipc(window, "ENGINE:" + request)
                for _ in range(200):
                    self.app.processEvents()
                    if sock.reply:
                        break
                    time.sleep(0.02)
                reply = json.loads(sock.reply)
                self.assertTrue(reply["ok"], reply)
                converted = Path(reply["result"]["theme_path"]) / "cursors" / "Arrow.cur"
                self.assertTrue(converted.is_file())
                self.assertFalse(window.isVisible())
            finally:
                window._quitting = True
                window.close()
                window.deleteLater()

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
            # The default role's tile may be represented by an alias name
            # (left_ptr) after alias grouping; find it by role when possible.
            names = window.preview._tile_cursor_names
            default_group = next(
                (g for g in window.preview._cursor_groups if g.role == "default"), None
            )
            default_name = default_group.representative if default_group else "default"
            if window.preview._current_theme_path == path and default_name in names:
                index = names.index(default_name)
                pixmap = window.preview._tiles[index][0]._pixmap
                if pixmap is not None and not pixmap.isNull():
                    if pixmap.toImage().pixelColor(8, 8).name() == color:
                        return
            QTest.qWait(10)
        self.fail(f"preview did not display {color} for {path}")

    def test_due_mixed_rotation_updates_same_row_and_displayed_preview(self) -> None:
        from cursor_shuffle.cursors.cursor_customization import generate_mixed_cursor_theme
        from cursor_shuffle.ui.components.library_list import ROLE_ACTIVE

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

                    mixed_row = window.list.item(0)
                    base_row = window.list.item(1)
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

                    self.assertIs(window.list.item(0), mixed_row)
                    self.assertIs(window.list.item(1), base_row)
                    self.assertTrue(mixed_row.data(ROLE_ACTIVE))
                    self.assertFalse(base_row.data(ROLE_ACTIVE))
                    self.assertEqual(window.settings["custom_cursor_base_id"], "PackA")
                    self.assertNotIn("per_role", window.settings["shuffle_triggers"])

                    # Clicking the already selected Mixed row must also enable separately.
                    window.list.itemClicked.emit(mixed_row)
                    self.assertTrue(window.trigger_checks["per_role"].isChecked())
                    self.assertIn("per_role", window.settings["shuffle_triggers"])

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
                    self.assertFalse(window.trigger_checks["per_role"].isChecked())
                    self.assertNotIn("per_role", window.settings["shuffle_triggers"])
                    self.assertTrue(mixed_row.data(ROLE_ACTIVE))
                    self.assertFalse(base_row.data(ROLE_ACTIVE))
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
        from cursor_shuffle.cursors import xcursor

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
            "toggleChip",
            "animChip",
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
                button.setCheckable(name in {"viewTabBtn", "segBtn", "toggleChip", "animChip", "presetBtn"})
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

    def test_import_menu_offers_zip_and_folder_and_detects_the_format(self) -> None:
        window = self._make_window()
        try:
            menu = window.views.library.btn_import.menu()
            # A section header would be listed too: there is no format to choose.
            self.assertEqual(
                [action.text() for action in menu.actions() if action.text()],
                [window.tr_key(key) for key in ("act_import_archive", "act_import_folder", "blz_guide_menu")],
            )
            pick_zip, pick_folder = menu.actions()[:2]
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name, members in (
                    ("windows", ("Pack/Arrow.cur", "Pack/install.inf")),
                    ("xcursor", ("Theme/index.theme", "Theme/cursors/left_ptr")),
                ):
                    with zipfile.ZipFile(root / f"{name}.zip", "w") as archive:
                        for member in members:
                            archive.writestr(member, b"x")
                    with zipfile.ZipFile(root / f"{name}.zip") as archive:
                        archive.extractall(root / name)
                for action, picked, importer in (
                    (pick_zip, root / "windows.zip", "_import_windows_from_path"),
                    (pick_zip, root / "xcursor.zip", "_import_archive_path"),
                    (pick_folder, root / "windows", "_import_windows_from_path"),
                    (pick_folder, root / "xcursor", "_import_folder_path"),
                ):
                    with (
                        self.subTest(picked=picked.name),
                        patch("cursor_shuffle.ui.QFileDialog") as dialog,
                        patch.multiple(
                            window,
                            _import_windows_from_path=DEFAULT,
                            _import_archive_path=DEFAULT,
                            _import_folder_path=DEFAULT,
                        ) as importers,
                    ):
                        dialog.getOpenFileName.return_value = (str(picked), "")
                        dialog.getExistingDirectory.return_value = str(picked)
                        action.trigger()
                        called = {name: run.call_args.args for name, run in importers.items() if run.called}
                        self.assertEqual(called, {importer: (picked,)})
                        if action is pick_zip:
                            # Xcursor themes are mostly shipped as TAR archives.
                            self.assertIn("*.zip *.tar *.tar.gz", dialog.getOpenFileName.call_args.args[3])
        finally:
            self._close_window(window)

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

    def test_theme_at_the_top_level_of_an_archive_is_named_after_the_archive(self) -> None:
        window = self._make_window()
        try:
            cursor = "default.cur" if sys.platform == "win32" else "left_ptr"
            for filename, expected in (
                ("Bibata-2.0.zip", "Bibata-2.0"),
                ("Bibata-2.0.tar.gz", "Bibata-2.0"),
                # Applying a theme writes its name where spaces and commas separate names.
                ("Bibata (1), v2.tar.gz", "Bibata-1-v2"),
                ("Con trỏ đẹp.zip", "Con-trỏ-đẹp"),
                ("Bibata.TAR.GZ", "Bibata"),
                ("...tar.gz", "cursor-theme"),  # never the parent folder ".."
            ):
                with self.subTest(filename), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    theme, archive, icons = root / "theme", root / filename, root / "icons"
                    (theme / "cursors").mkdir(parents=True)
                    (theme / "index.theme").write_text("[Icon Theme]\nName=Bibata\n", encoding="utf-8")
                    (theme / "cursors" / cursor).write_bytes(b"x")
                    if archive.suffix == ".zip":
                        with zipfile.ZipFile(archive, "w") as output:
                            for path in theme.rglob("*"):
                                output.write(path, path.relative_to(theme))
                    else:
                        with tarfile.open(archive, "w:gz") as output:
                            output.add(theme, ".")
                    progress = Mock()
                    with (
                        patch("cursor_shuffle.ui.USER_THEMES", icons),
                        patch("cursor_shuffle.ui.main_window.CONFIG_DIR", root / "config"),
                        patch.object(window, "_run_background_with_progress") as run,
                    ):
                        window._import_archive_path(archive)
                        installed = run.call_args.args[1](progress)
                    self.assertEqual(installed, [expected])
                    self.assertTrue((icons / expected / "cursors" / cursor).is_file())
                    self.assertNotIn("import-staging", str(progress.mock_calls))
        finally:
            self._close_window(window)

    def test_theme_in_the_folder_it_was_built_in_gets_its_own_name(self) -> None:
        window = self._make_window()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                # The ZIPs of GitHub repositories look like this, for example of WhiteSur or Vimix.
                for folder, name in (("dist", "Vimix Cursors"), ("dist-white", "Vimix (White)"), ("build", ""),
                                     ("Bibata Modern", "Other")):
                    (root / folder / "cursors").mkdir(parents=True)
                    (root / folder / "index.theme").write_text(f"[Icon Theme]\nName={name}\n", encoding="utf-8")
                sources = [root / name for name in ("dist", "dist-white", "build", "Bibata Modern")]
                with patch("cursor_shuffle.ui.USER_THEMES", root / "icons"):
                    installed = window._install_theme_dirs(sources, interactive=False)
                self.assertEqual(installed, ["Vimix-Cursors", "Vimix-White", "build", "Bibata Modern"])
        finally:
            self._close_window(window)

    def test_renaming_an_import_onto_another_theme_asks_before_deleting_it(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        window = self._make_window()
        try:
            for answer in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):
                with self.subTest(answer=answer), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    source = root / "src" / "Pack"
                    source.mkdir(parents=True)
                    icons = root / "icons"
                    (icons / "Pack").mkdir(parents=True)
                    (icons / "Other").mkdir()
                    (icons / "Other" / "mine").write_text("x", encoding="utf-8")
                    with (
                        patch("cursor_shuffle.ui.USER_THEMES", icons),
                        patch("cursor_shuffle.ui.main_window.QInputDialog.getText", return_value=("Other", True)),
                        patch.object(QMessageBox, "question", return_value=answer) as question,
                    ):
                        installed = window._install_theme_dirs([source])
                    question.assert_called_once()
                    accepted = answer == QMessageBox.StandardButton.Yes
                    self.assertEqual(installed, ["Other"] if accepted else [])
                    self.assertEqual((icons / "Other" / "mine").exists(), not accepted)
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

    def test_view_switch_syncs_toggles_only_on_settings_tab(self) -> None:
        from cursor_shuffle.ui.views.sidebar import PAGE_ABOUT, PAGE_AUTOMATION, PAGE_EDITOR, PAGE_LIBRARY, PAGE_SETTINGS, PAGE_SHOP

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
                # All other pages must not invoke subprocess probes.
                for index in (PAGE_ABOUT, PAGE_SHOP, PAGE_EDITOR, PAGE_LIBRARY, PAGE_AUTOMATION):
                    window._on_view_switched(index)
                self.assertEqual(sc_mock.call_count, 0)

                # Settings syncs local state immediately and probes off-thread.
                window._on_view_switched(PAGE_SETTINGS)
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


class ToastPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_a_visible_toast_stays_in_the_corner_when_the_window_is_resized(self) -> None:
        with patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None):
            window = MainWindow(start_hidden=True)

        def gaps() -> tuple[int, int]:
            host, bar = window.centralWidget(), window.toast_bar
            return host.width() - bar.geometry().right(), host.height() - bar.geometry().bottom()

        try:
            window.show()
            window.resize(1100, 760)
            self.app.processEvents()
            window.show_toast("hello", "success", 60_000)
            self.app.processEvents()
            expected = gaps()
            for size in ((1400, 900), (950, 660)):
                window.resize(*size)
                self.app.processEvents()
                self.assertEqual(gaps(), expected, size)
        finally:
            window._quitting = True
            window.preview.shutdown()
            window.close()
            window.deleteLater()
            self.app.processEvents()


class AboutUninstallButtonTests(unittest.TestCase):
    """The About page offers the installer uninstaller on Windows only."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _close_window(self, window: MainWindow) -> None:
        window._quitting = True
        for task in list(window._background_tasks):
            task.request_cancel()
            task.wait(2000)
        window.preview.shutdown()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_uninstall_button_hidden_without_windows_uninstaller(self) -> None:
        window = MainWindow(start_hidden=True)
        try:
            # Source/dev runs (and every non-Windows platform) have no
            # uninstall.exe next to the executable, so the button stays
            # hidden — the same rule as the Windows-only update button.
            self.assertTrue(window.uninstall_btn.isHidden())
            self.assertEqual(
                window.uninstall_btn.text(), window.tr_key("btn_uninstall_app")
            )
            # The button belongs to the About footer (bottom-right corner),
            # not to the version hero card.
            about = window.views.about
            self.assertIs(window.uninstall_btn.parent(), about.footer)
            self.assertIs(
                about.column.itemAt(about.column.count() - 1).widget(), about.footer
            )
        finally:
            self._close_window(window)

    def test_uninstall_button_shown_on_windows_with_uninstaller(self) -> None:
        from cursor_shuffle import ui as ui_module
        from cursor_shuffle.ui.views import about as about_module

        window = MainWindow(start_hidden=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                exe = root / "cursor-shuffle.exe"
                exe.touch()
                uninstaller = root / "uninstall.exe"
                uninstaller.touch()
                with patch.object(
                    ui_module, "sys", SimpleNamespace(platform="win32")
                ), patch.object(
                    about_module, "sys", SimpleNamespace(executable=str(exe))
                ):
                    window.views.about._build_footer()
                button = window.uninstall_btn
                self.assertFalse(button.isHidden())
                self.assertEqual(button.toolTip(), window.tr_key("btn_uninstall_app_hint"))

                # Clicking spawns the installer uninstaller, which closes
                # the running app itself before removing anything.
                with patch.object(about_module, "launch_uninstaller") as launch:
                    button.clicked.emit()
                    launch.assert_called_once_with(uninstaller)
        finally:
            self._close_window(window)


if __name__ == "__main__":
    unittest.main()
