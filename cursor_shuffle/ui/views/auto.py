"""Automation view: 820 px column with scheduler, pool, hotkey and tray cards."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...randomizer import CANONICAL_ROLES, idle_supported
from .. import tokens
from ..deps import dep
from ..icons import icon as svg_icon
from ..tokens import AUTO_VIEW_MAX_WIDTH
from ..widgets import SettingsComboBox, SettingsSpinBox, make_card

GLOBAL_SHORTCUT_SUPPORTED = dep("sys").platform != "win32"


class AutoView:
    """Builds the Automation page. All behaviour lives on ``MainWindow``."""

    def __init__(self, window):
        self._window = window
        self.column: QVBoxLayout | None = None
        self.public_shortcuts: QLabel | None = None
        self._apply_platform_gating()
        self.page, self.column = self._make_scroll()
        self._build_appearance_card()
        self._build_scheduler_card()
        self._build_pin_card()
        self._build_hotkey_card()
        self._build_startup_tray_card()
        self._build_save_row()

    def _apply_platform_gating(self) -> None:
        # Computed from the (possibly patched) ui namespace so Windows tests
        # can import this module with ``sys.platform == "win32"``.
        global GLOBAL_SHORTCUT_SUPPORTED
        GLOBAL_SHORTCUT_SUPPORTED = dep("sys").platform != "win32"

    @staticmethod
    def _make_scroll() -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setObjectName("autoScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        outer = QWidget()
        outer.setObjectName("autoPageRoot")
        outer_hbox = QHBoxLayout(outer)
        outer_hbox.setContentsMargins(28, 22, 28, 28)
        outer_hbox.addStretch(1)

        col_widget = QWidget()
        col_widget.setObjectName("autoColumn")
        col_widget.setMaximumWidth(AUTO_VIEW_MAX_WIDTH)
        col_widget.setMinimumWidth(560)
        col_vbox = QVBoxLayout(col_widget)
        col_vbox.setContentsMargins(0, 0, 0, 0)
        col_vbox.setSpacing(14)

        outer_hbox.addWidget(col_widget, 10)
        outer_hbox.addStretch(1)
        scroll.setWidget(outer)
        return scroll, col_vbox

    # --- Card 1: appearance -------------------------------------------------
    def _build_appearance_card(self) -> None:
        window = self._window
        self.column.addWidget(window._translated_section_title("lbl_appearance"))
        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Appearance switch: Dark / Light / Corporate / Retro / follow the OS
        # scheme.  Built as a segmented control so the active look is visible
        # at a glance.  It leads the page: the look applies instantly, before
        # any shuffle scheduling is touched.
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
            btn.setIcon(svg_icon(icon_name, pal.text_secondary if value != current_appearance else pal.accent_fg, 14))
            btn.setIconSize(QSize(14, 14))
            btn.setProperty("_iconName", icon_name)
            btn.setProperty("_appearanceValue", value)
            btn.setToolTip(window.tr_key(hint_key))
            window._bind_translation(btn, hint_key, setter="setToolTip")
            btn.clicked.connect(
                lambda _checked=False, mode=value: window._on_appearance_selected(mode)
            )
            window._appearance_group.addButton(btn, idx)
            window.appearance_buttons[value] = btn
            appearance_row.addWidget(btn)

        window._add_translated_form_row(form, "lbl_appearance", window.appearance_selector)
        self.column.addWidget(card)

    # --- Card 2: scheduler ------------------------------------------------
    def _build_scheduler_card(self) -> None:
        window = self._window
        trigs = dep("sanitize_triggers")(window.settings.get("shuffle_triggers"))

        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.section_title = window._translated_section_title("grp_shuffle")
        self.column.addWidget(self.section_title)
        self.column.addWidget(card)

        window.trigger_checks = {}

        def _trig_row(trig_id: str, label_key: str) -> QCheckBox:
            chk = window._translated_checkbox(label_key)
            if trig_id in trigs:
                chk.setChecked(True)
            chk.toggled.connect(lambda _on, _tid=trig_id: window._on_triggers_changed())
            window.trigger_checks[trig_id] = chk
            return chk

        hint_lbl = window._translated_label("lbl_triggers_hint")
        hint_lbl.setObjectName("mutedText")
        hint_lbl.setWordWrap(True)
        per_role_hint_lbl = window._translated_label("trig_per_role_hint")
        per_role_hint_lbl.setObjectName("mutedText")
        per_role_hint_lbl.setWordWrap(True)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(10)
        window.interval = SettingsSpinBox()
        window.interval.setRange(1, 1440)
        window.interval.setSuffix(window.tr_key("suffix_minutes"))
        window._bind_translation(window.interval, "suffix_minutes", setter="setSuffix")
        window.interval.setValue(max(1, int(window.settings.get("interval_minutes", 30))))
        window.interval.valueChanged.connect(lambda _v: window._on_triggers_changed())
        window.countdown_lbl = QLabel(window.tr_key("status_off"))
        window.countdown_lbl.setObjectName("infoPill")
        interval_row.addWidget(window.interval)
        interval_row.addWidget(window.countdown_lbl)
        interval_row.addStretch()

        clicks_row = QHBoxLayout()
        clicks_row.setSpacing(10)
        window.clicks_per_shuffle = SettingsSpinBox()
        window.clicks_per_shuffle.setRange(1, 100)
        window.clicks_per_shuffle.setValue(max(1, int(window.settings.get("clicks_per_shuffle", 5))))
        window.clicks_per_shuffle.valueChanged.connect(lambda _v: window._on_triggers_changed())
        window.click_counter_lbl = QLabel("")
        window.click_counter_lbl.setObjectName("mutedText")
        clicks_row.addWidget(window.clicks_per_shuffle)
        clicks_row.addWidget(window.click_counter_lbl)
        clicks_row.addStretch()

        window.clicks_unsupported_lbl = window._translated_label("clicks_unsupported_note")
        window.clicks_unsupported_lbl.setObjectName("mutedText")
        window.clicks_unsupported_lbl.setWordWrap(True)
        clicks_supported, _reason = dep("can_listen_global_mouse_clicks")()

        schedule_row = QHBoxLayout()
        schedule_row.setSpacing(10)
        window.schedule_times_edit = QLineEdit(
            str(window.settings.get("schedule_times", "08:00,12:00,18:00"))
        )
        window.schedule_times_edit.setPlaceholderText("08:00,12:00,18:00")
        window.schedule_times_edit.setObjectName("monoEdit")
        schedule_row.addWidget(window.schedule_times_edit, 1)

        idle_row = QHBoxLayout()
        idle_row.setSpacing(10)
        window.idle_minutes_spin = SettingsSpinBox()
        window.idle_minutes_spin.setRange(1, 480)
        window.idle_minutes_spin.setSuffix(window.tr_key("suffix_minutes"))
        window._bind_translation(window.idle_minutes_spin, "suffix_minutes", setter="setSuffix")
        window.idle_minutes_spin.setValue(max(1, int(window.settings.get("idle_minutes", 5))))
        idle_row.addWidget(window.idle_minutes_spin)
        idle_row.addStretch()

        startup_delay_row = QHBoxLayout()
        startup_delay_row.setSpacing(10)
        window.startup_delay_spin = SettingsSpinBox()
        window.startup_delay_spin.setRange(0, 60)
        window.startup_delay_spin.setSuffix(window.tr_key("suffix_seconds"))
        window._bind_translation(window.startup_delay_spin, "suffix_seconds", setter="setSuffix")
        window.startup_delay_spin.setValue(
            max(0, min(60, int(window.settings.get("startup_delay_seconds", 1))))
        )
        startup_delay_row.addWidget(window.startup_delay_spin)
        startup_delay_row.addStretch()

        per_role_row = QHBoxLayout()
        per_role_row.setSpacing(10)
        window.per_role_percent_spin = SettingsSpinBox()
        window.per_role_percent_spin.setRange(10, 100)
        window.per_role_percent_spin.setSuffix(" %")
        window.per_role_percent_spin.setValue(
            max(10, min(100, int(window.settings.get("per_role_random_percent", 100))))
        )
        per_role_row.addWidget(window.per_role_percent_spin)
        per_role_row.addStretch()
        window.per_role_avoid_check = window._translated_checkbox("chk_per_role_avoid_last")
        window.per_role_avoid_check.setChecked(bool(window.settings.get("per_role_avoid_last", True)))

        cooldown_row = QHBoxLayout()
        cooldown_row.setSpacing(10)
        window.auto_cooldown_spin = SettingsSpinBox()
        window.auto_cooldown_spin.setRange(0, 600)
        window.auto_cooldown_spin.setSuffix(window.tr_key("suffix_seconds"))
        window._bind_translation(window.auto_cooldown_spin, "suffix_seconds", setter="setSuffix")
        window.auto_cooldown_spin.setValue(
            max(0, min(600, int(window.settings.get("auto_cooldown_seconds", 20))))
        )
        cooldown_row.addWidget(window.auto_cooldown_spin)
        cooldown_row.addStretch()

        window.conflict_lbl = QLabel("")
        window.conflict_lbl.setObjectName("warningPill")
        window.conflict_lbl.setWordWrap(True)
        window.conflict_lbl.setVisible(False)

        form.addRow(hint_lbl)
        form.addRow(_trig_row("timer", "trig_timer"))
        window._add_translated_form_row(form, "lbl_interval", interval_row)
        form.addRow(_trig_row("clicks", "trig_clicks"))
        window._add_translated_form_row(form, "lbl_clicks_per", clicks_row)
        if not clicks_supported:
            window.clicks_unsupported_lbl.setWordWrap(True)
            form.addRow(window.clicks_unsupported_lbl)
        form.addRow(_trig_row("startup", "trig_startup"))
        window._add_translated_form_row(form, "lbl_startup_delay", startup_delay_row)
        form.addRow(_trig_row("schedule", "trig_schedule"))
        window._add_translated_form_row(form, "lbl_schedule_times", schedule_row)
        form.addRow(_trig_row("per_role", "trig_per_role"))
        form.addRow(per_role_hint_lbl)
        window._add_translated_form_row(form, "lbl_per_role_percent", per_role_row)
        form.addRow(window.per_role_avoid_check)
        idle_chk = _trig_row("idle", "trig_idle")
        form.addRow(idle_chk)
        if not idle_supported():
            idle_chk.setChecked(False)
            idle_chk.setEnabled(False)
            idle_note = window._translated_label("trig_idle_unavailable")
            idle_note.setObjectName("mutedText")
            idle_note.setWordWrap(True)
            form.addRow(idle_note)
        window._add_translated_form_row(form, "lbl_idle_minutes", idle_row)
        window._add_translated_form_row(form, "lbl_cooldown", cooldown_row)
        form.addRow(window.conflict_lbl)

        window.pool_mode_combo = SettingsComboBox()
        for key, data in (
            ("pool_selected", "selected"),
            ("pool_user_only", "user_only"),
            ("pool_all", "all"),
        ):
            window.pool_mode_combo.addItem(window.tr_key(key), data)
            window._bind_combo_item_translation(
                window.pool_mode_combo, window.pool_mode_combo.count() - 1, key
            )
        saved_mode = window.settings.get("random_pool_mode", "selected")
        idx_mode = window.pool_mode_combo.findData(saved_mode)
        if idx_mode >= 0:
            window.pool_mode_combo.setCurrentIndex(idx_mode)

        bag_row = QHBoxLayout()
        bag_row.setSpacing(8)
        window.bag_status_lbl = QLabel("Shuffle Bag: \u2014")
        window.bag_status_lbl.setObjectName("mutedText")
        self.btn_reset_bag = window._translated_button("btn_reset_bag")
        self.btn_reset_bag.setProperty("btnSize", "xs")
        self.btn_reset_bag.clicked.connect(window._reset_shuffle_bag)
        window.btn_reset_bag = self.btn_reset_bag
        bag_row.addWidget(window.bag_status_lbl, 1)
        bag_row.addWidget(self.btn_reset_bag)

        window.reset_on_manual_check = window._translated_checkbox("chk_reset_manual")
        window.reset_on_manual_check.setChecked(
            bool(window.settings.get("reset_timer_on_manual", True))
        )

        window._add_translated_form_row(form, "lbl_pool_source", window.pool_mode_combo)
        window._add_translated_form_row(form, "lbl_bag_progress", bag_row)
        form.addRow(window.reset_on_manual_check)

    # --- Card 3: pin roles ---------------------------------------------------
    def _build_pin_card(self) -> None:
        window = self._window
        self.column.addWidget(window._translated_section_title("grp_pin_roles"))
        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setVerticalSpacing(10)
        pin_hint = window._translated_label("lbl_pin_hint")
        pin_hint.setObjectName("mutedText")
        pin_hint.setWordWrap(True)
        form.addRow(pin_hint)

        pin_grid = QGridLayout()
        pin_grid.setHorizontalSpacing(14)
        pin_grid.setVerticalSpacing(8)
        pin_grid.addWidget(window._translated_label("lbl_pin_role"), 0, 0)
        pin_grid.addWidget(window._translated_label("lbl_pin_theme"), 0, 1)
        window.pin_combos = {}
        window.pin_role_labels = {}
        window._populating_pins = False
        for row_idx, role in enumerate(CANONICAL_ROLES, start=1):
            role_label = window._translated_label(window._role_translation_key(role))
            role_label.setObjectName("mutedText")
            window.pin_role_labels[role] = role_label
            pin_grid.addWidget(role_label, row_idx, 0)
            combo = SettingsComboBox()
            combo.currentIndexChanged.connect(
                lambda _i, _r=role: window._on_pin_changed(_r)
            )
            window.pin_combos[role] = combo
            pin_grid.addWidget(combo, row_idx, 1)
        pin_grid.setColumnStretch(1, 1)
        pin_widget = QWidget()
        pin_widget.setLayout(pin_grid)
        form.addRow(pin_widget)
        self.pin_card = card
        self.column.addWidget(card)
        window._on_triggers_changed()

    # --- Card 4: hotkey, Wayland, integration --------------------------------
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
        # QFormLayout hides labels and fields separately, so the accelerator row
        # needs its own container to disappear with the checkbox on Windows.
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
        if not GLOBAL_SHORTCUT_SUPPORTED:
            # No system-wide shortcut backend: hide instead of failing on toggle.
            for widget in (
                window.gnome_shortcut_toggle,
                window._gnome_accel_label,
                window.gnome_accel_row,
            ):
                widget.setVisible(False)
        form.addRow(window.flatpak_override_toggle)
        window._add_translated_form_row(form, "lbl_app_hotkey", window.hotkey)
        window._add_translated_form_row(form, "lbl_cli_cmd", cli_row)
        self.public_shortcuts = window._translated_label("wayland_public_shortcut_note")
        self.public_shortcuts.setObjectName("mutedText")
        self.public_shortcuts.setWordWrap(True)
        form.addRow(self.public_shortcuts)
        self.column.addWidget(card)

    # --- Card 5: startup, tray, history --------------------------------------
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

        window.tray_info_lbl = QLabel(
            f"{window.tr_key('lbl_tray_status')}: {window.tray_status_msg}"
        )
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
            window._bind_combo_item_translation(
                window.close_behavior_combo, window.close_behavior_combo.count() - 1, key
            )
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

    # --- State updates ------------------------------------------------------
    def refresh_appearance_icons(self) -> None:
        """Recolour the appearance glyphs after an appearance change."""
        buttons = getattr(self._window, "appearance_buttons", None)
        if not buttons:
            return
        pal = tokens.palette()
        for btn in buttons.values():
            icon_name = str(btn.property("_iconName") or "sun")
            color = pal.accent_fg if btn.isChecked() else pal.text_secondary
            btn.setIcon(svg_icon(icon_name, color, 14))

    def set_bag_status(self, text: str) -> None:
        window = self._window
        if window.bag_status_lbl.text() != text:
            window.bag_status_lbl.setText(text)

__all__ = ["AutoView"]
