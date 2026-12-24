"""Automation view: shuffle triggers, pool and role pins."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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

from ...core.randomizer import (
    CANONICAL_ROLES,
    default_settings,
    idle_supported,
    normalize_schedule_times,
)
from ..deps import dep
from ..theme.tokens import AUTO_VIEW_MAX_WIDTH
from ..components.widgets import SettingsComboBox, SettingsSpinBox, make_card

_NUMBER_WIDTH = 120


class AutoView:
    """Builds the Automation page. All behaviour lives on ``MainWindow``."""

    def __init__(self, window):
        self._window = window
        self.public_shortcuts = None
        self.cli_hint = None
        self.page, self.column = self._make_scroll()
        self._build_scheduler_card()
        self._build_pin_card()
        self.column.addStretch()

    @staticmethod
    def _make_scroll() -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setObjectName("autoScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        outer = QWidget()
        outer.setObjectName("autoPageRoot")
        outer_hbox = QHBoxLayout(outer)
        outer_hbox.setContentsMargins(20, 16, 20, 20)
        outer_hbox.addStretch(1)

        col_widget = QWidget()
        col_widget.setObjectName("autoColumn")
        col_widget.setMaximumWidth(AUTO_VIEW_MAX_WIDTH)
        col_widget.setMinimumWidth(480)
        col_vbox = QVBoxLayout(col_widget)
        col_vbox.setContentsMargins(0, 0, 0, 0)
        col_vbox.setSpacing(12)

        outer_hbox.addWidget(col_widget, 10)
        outer_hbox.addStretch(1)
        scroll.setWidget(outer)
        return scroll, col_vbox

    def _number_box(self, key: str, minimum: int, maximum: int) -> SettingsSpinBox:
        """A plain number that is saved as it changes; its label names the unit."""
        window = self._window
        spin = SettingsSpinBox()
        spin.setRange(minimum, maximum)
        spin.setFixedWidth(_NUMBER_WIDTH)
        spin.setValue(int(window.settings.get(key, default_settings()[key])))
        spin.valueChanged.connect(lambda value: window._change_setting(key, value))
        return spin

    def _build_scheduler_card(self) -> None:
        window = self._window
        trigs = dep("sanitize_triggers")(window.settings.get("shuffle_triggers"))

        card = make_card()
        form = QFormLayout(card)
        form.setContentsMargins(12, 12, 12, 12)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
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
            chk.toggled.connect(lambda _on: window._on_trigger_toggled())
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
        window.interval = self._number_box("interval_seconds", 30, 86400)
        window.interval.valueChanged.connect(lambda _v: window._on_interval_changed())
        window.countdown_lbl = QLabel(window.tr_key("status_off"))
        window.countdown_lbl.setObjectName("infoPill")
        interval_row.addWidget(window.interval)
        interval_row.addWidget(window.countdown_lbl)
        interval_row.addStretch()

        clicks_row = QHBoxLayout()
        clicks_row.setSpacing(10)
        window.clicks_per_shuffle = self._number_box("clicks_per_shuffle", 1, 100)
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
        clicks_hint = window.tr_key("trig_clicks_hint")
        window.clicks_per_shuffle.setToolTip(clicks_hint)
        window._bind_translation(
            window.clicks_per_shuffle, "trig_clicks_hint", setter="setToolTip"
        )
        window.click_counter_lbl.setToolTip(clicks_hint)
        window._bind_translation(
            window.click_counter_lbl, "trig_clicks_hint", setter="setToolTip"
        )

        schedule_row = QHBoxLayout()
        schedule_row.setSpacing(10)
        times, _wrong = normalize_schedule_times(str(window.settings.get("schedule_times", "")))
        window.schedule_times_edit = QLineEdit(times.replace(",", ", "))
        window.schedule_times_edit.setPlaceholderText("08:00, 12:00, 18:00")
        window.schedule_times_edit.setObjectName("monoEdit")
        window.schedule_times_edit.textEdited.connect(window._on_schedule_times_typed)
        window.schedule_times_edit.editingFinished.connect(window._commit_schedule_times)
        schedule_row.addWidget(window.schedule_times_edit, 1)

        idle_row = QHBoxLayout()
        idle_row.setSpacing(10)
        window.idle_minutes_spin = self._number_box("idle_minutes", 1, 480)
        idle_row.addWidget(window.idle_minutes_spin)
        idle_row.addStretch()

        per_role_row = QHBoxLayout()
        per_role_row.setSpacing(10)
        window.per_role_percent_spin = self._number_box("per_role_random_percent", 10, 100)
        per_role_row.addWidget(window.per_role_percent_spin)
        per_role_row.addStretch()
        window.per_role_avoid_check = window._translated_checkbox("chk_per_role_avoid_last")
        window.per_role_avoid_check.setChecked(bool(window.settings.get("per_role_avoid_last", True)))
        window.per_role_avoid_check.toggled.connect(
            lambda checked: window._change_setting("per_role_avoid_last", checked)
        )

        cooldown_row = QHBoxLayout()
        cooldown_row.setSpacing(10)
        window.auto_cooldown_spin = self._number_box("auto_cooldown_seconds", 0, 600)
        cooldown_row.addWidget(window.auto_cooldown_spin)
        cooldown_row.addStretch()

        window.conflict_lbl = QLabel("")
        window.conflict_lbl.setObjectName("warningPill")
        window.conflict_lbl.setWordWrap(True)
        window.conflict_lbl.setVisible(False)

        form.addRow(hint_lbl)
        form.addRow(_trig_row("timer", "trig_timer"))
        window._add_translated_form_row(form, "lbl_interval", interval_row)
        clicks_chk = _trig_row("clicks", "trig_clicks")
        clicks_chk.setToolTip(clicks_hint)
        window._bind_translation(clicks_chk, "trig_clicks_hint", setter="setToolTip")
        form.addRow(clicks_chk)
        window._add_translated_form_row(form, "lbl_clicks_per", clicks_row)
        if not clicks_supported:
            window.clicks_unsupported_lbl.setWordWrap(True)
            form.addRow(window.clicks_unsupported_lbl)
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
        window.pool_mode_combo.currentIndexChanged.connect(lambda _i: window._on_pool_mode_changed())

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
        window.reset_on_manual_check.toggled.connect(
            lambda checked: window._change_setting("reset_timer_on_manual", checked)
        )

        window._add_translated_form_row(form, "lbl_pool_source", window.pool_mode_combo)
        window._add_translated_form_row(form, "lbl_bag_progress", bag_row)
        form.addRow(window.reset_on_manual_check)

        # Do not leave a seemingly active trigger that cannot receive global
        # events. All checkboxes now exist, so changing this is safe.
        if not clicks_supported:
            # This is a capability gate during construction, not a user toggle.
            # Do not emit toggled: doing so would reset a resumed click count
            # and update status before ``views.auto`` has been assigned.
            was_blocked = clicks_chk.blockSignals(True)
            try:
                clicks_chk.setChecked(False)
            finally:
                clicks_chk.blockSignals(was_blocked)
            clicks_chk.setEnabled(False)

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

    def set_bag_status(self, text: str) -> None:
        window = self._window
        if window.bag_status_lbl.text() != text:
            window.bag_status_lbl.setText(text)

__all__ = ["AutoView"]
