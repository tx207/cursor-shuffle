"""Application preferences, appearance and desktop integration."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..theme import tokens
from ..deps import dep
from ..theme.icons import icon as svg_icon
from ..theme.tokens import AUTO_VIEW_MAX_WIDTH
from ..components.widgets import SettingsComboBox, make_card


class SettingsView:
    def __init__(self, window):
        self._window = window
        self._global_shortcut_supported = dep("sys").platform != "win32"
        self.page, self.column = self._make_scroll()
        self._build_appearance_card()
        self._build_hotkey_card()
        self._build_startup_tray_card()
        self._build_save_row()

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

    def _build_appearance_card(self) -> None:
        window = self._window
        self.section_title = window._translated_section_title("lbl_appearance")
        self.column.addWidget(self.section_title)
        card = make_card()
        self.appearance_card = card
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        window.appearance_selector = QFrame()
        window.appearance_selector.setObjectName("segmentedControl")
        appearance_row = QHBoxLayout(window.appearance_selector)
        appearance_row.setContentsMargins(3, 3, 3, 3)
        appearance_row.setSpacing(2)
        window._appearance_group = QButtonGroup(window.appearance_selector)
        window._appearance_group.setExclusive(True)
        window.appearance_buttons = {}
        current_appearance = dep("sanitize_appearance")(window.settings.get("appearance", "dark"))
        pal = tokens.palette()
        for idx, (value, icon_name, label_key, hint_key) in enumerate(
            (
                ("dark", "moon", "appearance_dark", "appearance_dark_hint"),
                ("light", "sun", "appearance_light", "appearance_light_hint"),
                ("corporate", "briefcase", "appearance_corporate", "appearance_corporate_hint"),
                ("retro", "book", "appearance_retro", "appearance_retro_hint"),
                ("system", "monitor", "appearance_system", "appearance_system_hint"),
            )
        ):
            btn = window._translated_button(label_key)
            btn.setObjectName("segBtn")
            btn.setCheckable(True)
            btn.setChecked(value == current_appearance)
            btn.setIcon(svg_icon(icon_name, pal.accent_fg if value == current_appearance else pal.text_secondary, 14))
            btn.setIconSize(QSize(14, 14))
            btn.setProperty("_iconName", icon_name)
            btn.setProperty("_appearanceValue", value)
            btn.setToolTip(window.tr_key(hint_key))
            window._bind_translation(btn, hint_key, setter="setToolTip")
            btn.clicked.connect(lambda _checked=False, mode=value: window._on_appearance_selected(mode))
            window._appearance_group.addButton(btn, idx)
            window.appearance_buttons[value] = btn
            appearance_row.addWidget(btn)

        window._add_translated_form_row(form, "lbl_appearance", window.appearance_selector)
        self.column.addWidget(card)

    def _build_hotkey_card(self) -> None:
        window = self._window
        self.column.addWidget(window._translated_section_title("grp_toggles"))
        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        window.gnome_shortcut_toggle = window._translated_checkbox("chk_global_shortcut")
        window.gnome_shortcut_toggle.toggled.connect(window._on_gnome_shortcut_toggled)

        gnome_sc_row = QHBoxLayout()
        gnome_sc_row.setSpacing(6)
        gnome_sc_row.setContentsMargins(0, 0, 0, 0)
        window.gnome_accel = QLineEdit(window.settings.get("gnome_shortcut", "<Primary><Alt>r"))
        window.gnome_accel.setPlaceholderText("<Primary><Alt>r")
        window.gnome_accel.setObjectName("monoEdit")
        self.btn_update_gnome = window._translated_button("btn_update_accel")
        self.btn_update_gnome.setObjectName("accentGhostBtn")
        self.btn_update_gnome.clicked.connect(window._on_update_gnome_accel)
        gnome_sc_row.addWidget(window.gnome_accel, 1)
        gnome_sc_row.addWidget(self.btn_update_gnome)
        # QFormLayout hides labels and fields separately.
        window.gnome_accel_row = QWidget()
        window.gnome_accel_row.setLayout(gnome_sc_row)

        window.flatpak_override_toggle = window._translated_checkbox("chk_flatpak_override")
        window.flatpak_override_toggle.setEnabled(dep("is_flatpak_override_supported")())
        window.flatpak_override_toggle.toggled.connect(window._on_flatpak_override_toggled)

        window.hotkey = QLineEdit(window.settings.get("hotkey", "Ctrl+Alt+R"))
        window.hotkey.setPlaceholderText("Ctrl+Alt+R")
        window.hotkey.setObjectName("monoEdit")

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
            form, "lbl_gnome_accel", window.gnome_accel_row
        )
        if not self._global_shortcut_supported:
            for widget in (window.gnome_shortcut_toggle, window._gnome_accel_label, window.gnome_accel_row):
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

        window.lang_combo = SettingsComboBox()
        window.lang_combo.addItem(window.tr_key("lang_auto"), "auto")
        window._bind_combo_item_translation(window.lang_combo, 0, "lang_auto")
        window.lang_combo.addItem("Tiếng Việt", "vi")
        window.lang_combo.addItem("English", "en")
        l_idx = window.lang_combo.findData(window.settings.get("language", "auto"))
        if l_idx >= 0:
            window.lang_combo.setCurrentIndex(l_idx)

        form.addRow(window.autostart_toggle)
        form.addRow(window.tray_info_lbl)
        window._add_translated_form_row(form, "lbl_close_action", window.close_behavior_combo)
        window._add_translated_form_row(form, "lbl_language", window.lang_combo)
        self.column.addWidget(card)

    def _build_save_row(self) -> None:
        window = self._window
        save_row = QHBoxLayout()
        save_row.addStretch()
        window.save_btn = window._translated_button("btn_save_all")
        window.save_btn.setObjectName("primaryBtn")
        window.save_btn.setMinimumHeight(38)
        window.save_btn.setMinimumWidth(150)
        window.save_btn.clicked.connect(window.save_preferences)
        save_row.addWidget(window.save_btn)
        self.column.addLayout(save_row)
        self.column.addStretch()

    def refresh_appearance_icons(self) -> None:
        buttons = getattr(self._window, "appearance_buttons", {})
        pal = tokens.palette()
        for button in buttons.values():
            icon_name = str(button.property("_iconName") or "sun")
            color = pal.accent_fg if button.isChecked() else pal.text_secondary
            button.setIcon(svg_icon(icon_name, color, 14))


__all__ = ["SettingsView"]
