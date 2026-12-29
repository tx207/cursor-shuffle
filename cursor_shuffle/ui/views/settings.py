"""Application preferences and desktop integration."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...core.randomizer import TYPING_CURSOR_DELAY_MAX_MS, TYPING_CURSOR_DELAY_MIN_MS
from ...platforms.linux import readable_shortcut
from ..deps import dep
from ..theme.tokens import AUTO_VIEW_MAX_WIDTH
from ..components.widgets import HotkeyEdit, SettingsComboBox, SettingsSpinBox, make_card


class SettingsView:
    def __init__(self, window):
        self._window = window
        self._global_shortcut_supported = dep("sys").platform != "win32"
        self.page, self.column = self._make_scroll()
        self._build_hotkey_card()
        self._build_startup_tray_card()
        self.column.addStretch()

    @staticmethod
    def _make_scroll() -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        outer = QWidget()
        outer.setObjectName("settingsPageRoot")
        outer_hbox = QHBoxLayout(outer)
        outer_hbox.setContentsMargins(28, 22, 28, 28)
        outer_hbox.addStretch(1)

        column_widget = QWidget()
        column_widget.setObjectName("settingsColumn")
        column_widget.setMaximumWidth(AUTO_VIEW_MAX_WIDTH)
        column_widget.setMinimumWidth(480)
        column = QVBoxLayout(column_widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        outer_hbox.addWidget(column_widget, 10)
        outer_hbox.addStretch(1)
        scroll.setWidget(outer)
        return scroll, column

    def _make_hotkey_edit(self, shortcut: str, on_captured) -> HotkeyEdit:
        window = self._window
        edit = HotkeyEdit(shortcut)
        for key, setter in (("hotkey_press_hint", "setPlaceholderText"), ("hotkey_edit_hint", "setToolTip")):
            getattr(edit, setter)(window.tr_key(key))
            window._bind_translation(edit, key, setter=setter)
        edit.captured.connect(on_captured)
        edit.rejected.connect(window._on_hotkey_rejected)
        return edit

    def _build_hotkey_card(self) -> None:
        window = self._window
        self.section_title = window._translated_section_title("grp_toggles")
        self.column.addWidget(self.section_title)
        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        window.gnome_shortcut_toggle = window._translated_checkbox("chk_global_shortcut")
        window.gnome_shortcut_toggle.toggled.connect(window._on_gnome_shortcut_toggled)

        window.gnome_accel = self._make_hotkey_edit(
            readable_shortcut(window.settings.get("gnome_shortcut", "<Primary><Alt>r")),
            window._on_gnome_accel_captured,
        )

        window.flatpak_override_toggle = window._translated_checkbox("chk_flatpak_override")
        window.flatpak_override_toggle.setEnabled(dep("is_flatpak_override_supported")())
        window.flatpak_override_toggle.toggled.connect(window._on_flatpak_override_toggled)

        window.hotkey = self._make_hotkey_edit(
            window.settings.get("hotkey", "Ctrl+Alt+R"), window._on_hotkey_captured
        )

        cli_row = QHBoxLayout()
        cli_row.setSpacing(6)
        cli_hint = QLineEdit(dep("build_cli_command")("--random"))
        cli_hint.setReadOnly(True)
        cli_hint.setObjectName("monoEdit")
        cli_hint.setToolTip(window.tr_key("lbl_cli_cmd"))
        window._bind_translation(cli_hint, "lbl_cli_cmd", setter="setToolTip")
        self.cli_hint = cli_hint
        window.btn_desktop_launcher = window._translated_button("btn_install_desktop")
        window.btn_desktop_launcher.setVisible(not dep("IS_FLATPAK"))
        window.btn_desktop_launcher.clicked.connect(window._on_toggle_desktop_launcher)
        cli_row.addWidget(cli_hint, 1)
        cli_row.addWidget(window.btn_desktop_launcher)

        form.addRow(window.gnome_shortcut_toggle)
        window._gnome_accel_label = window._add_translated_form_row(
            form, "lbl_gnome_accel", window.gnome_accel
        )
        if not self._global_shortcut_supported:
            for widget in (window.gnome_shortcut_toggle, window._gnome_accel_label, window.gnome_accel):
                widget.setVisible(False)
        form.addRow(window.flatpak_override_toggle)
        window._add_translated_form_row(form, "lbl_app_hotkey", window.hotkey)
        window._add_translated_form_row(form, "lbl_cli_cmd", cli_row)
        self.public_shortcuts = window._translated_label("wayland_public_shortcut_note")
        self.public_shortcuts.setObjectName("mutedText")
        self.public_shortcuts.setWordWrap(True)
        form.addRow(self.public_shortcuts)
        self.column.addWidget(card)

    def _build_startup_tray_card(self) -> None:
        window = self._window
        self.column.addWidget(window._translated_section_title("grp_tray"))
        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        window.autostart_toggle = window._translated_checkbox("chk_autostart")
        window.autostart_toggle.toggled.connect(window._on_autostart_toggled)

        window.tray_info_lbl = QLabel(f"{window.tr_key('lbl_tray_status')}: {window.tray_status_msg}")
        window.tray_info_lbl.setObjectName("infoPill" if window.tray_supported else "warningPill")
        window.tray_info_lbl.setWordWrap(True)

        window.close_behavior_combo = SettingsComboBox()
        for key, data in (
            ("close_auto", "auto"),
            ("close_tray", "tray"),
            ("close_minimize", "minimize"),
            ("close_quit", "quit"),
        ):
            window.close_behavior_combo.addItem(window.tr_key(key), data)
            window._bind_combo_item_translation(window.close_behavior_combo, window.close_behavior_combo.count() - 1, key)
        cb_idx = window.close_behavior_combo.findData(window.settings.get("close_behavior", "auto"))
        if cb_idx >= 0:
            window.close_behavior_combo.setCurrentIndex(cb_idx)
        window.close_behavior_combo.currentIndexChanged.connect(
            lambda _i: window._change_setting("close_behavior", window.close_behavior_combo.currentData())
        )

        window.lang_combo = SettingsComboBox()
        window.lang_combo.addItem(window.tr_key("lang_auto"), "auto")
        window._bind_combo_item_translation(window.lang_combo, 0, "lang_auto")
        window.lang_combo.addItem("Tiếng Việt", "vi")
        window.lang_combo.addItem("English", "en")
        l_idx = window.lang_combo.findData(window.settings.get("language", "auto"))
        if l_idx >= 0:
            window.lang_combo.setCurrentIndex(l_idx)
        window.lang_combo.currentIndexChanged.connect(lambda _i: window._on_language_selected())

        window.hide_cursor_typing_toggle = window._translated_checkbox("chk_hide_cursor_typing")
        window.hide_cursor_typing_toggle.setChecked(
            bool(window.settings.get("hide_cursor_while_typing", True))
        )
        window.hide_cursor_typing_toggle.toggled.connect(window._on_hide_cursor_typing_toggled)

        window.typing_cursor_delay_spin = SettingsSpinBox()
        window.typing_cursor_delay_spin.setRange(
            TYPING_CURSOR_DELAY_MIN_MS, TYPING_CURSOR_DELAY_MAX_MS
        )
        window.typing_cursor_delay_spin.setSingleStep(250)
        window.typing_cursor_delay_spin.setSuffix(" ms")
        window.typing_cursor_delay_spin.setFixedWidth(120)
        window.typing_cursor_delay_spin.setValue(
            dep("sanitize_typing_cursor_delay_ms")(
                window.settings.get("typing_cursor_delay_ms", 1500)
            )
        )
        window.typing_cursor_delay_spin.setEnabled(window.hide_cursor_typing_toggle.isChecked())
        window.typing_cursor_delay_spin.valueChanged.connect(window._on_typing_cursor_delay_changed)

        window.shake_cursor_enlarge_toggle = window._translated_checkbox("chk_shake_cursor_enlarge")
        window.shake_cursor_enlarge_toggle.setChecked(
            bool(window.settings.get("shake_cursor_enlarge", True))
        )
        window.shake_cursor_enlarge_toggle.toggled.connect(window._on_shake_cursor_enlarge_toggled)

        self.cursor_gestures_hint = window._translated_label("lbl_cursor_gestures_hint")
        self.cursor_gestures_hint.setObjectName("mutedText")
        self.cursor_gestures_hint.setWordWrap(True)

        form.addRow(window.autostart_toggle)
        form.addRow(window.tray_info_lbl)
        window._add_translated_form_row(form, "lbl_close_action", window.close_behavior_combo)
        window._add_translated_form_row(form, "lbl_language", window.lang_combo)
        form.addRow(window.hide_cursor_typing_toggle)
        window._add_translated_form_row(form, "lbl_typing_cursor_delay", window.typing_cursor_delay_spin)
        form.addRow(window.shake_cursor_enlarge_toggle)
        form.addRow(self.cursor_gestures_hint)
        self.column.addWidget(card)


__all__ = ["SettingsView"]
