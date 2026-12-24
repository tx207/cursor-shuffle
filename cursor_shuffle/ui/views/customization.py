"""Customization view: per-app cursor rules and per-pack hotkeys.

Both features used to live outside a home of their own — the per-app card
sat in Automation and hotkeys were only reachable from the pack context
menu. All behaviour lives on ``MainWindow``; this view only builds the
controls and keeps the ``window`` attribute names the handlers expect.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..theme.tokens import AUTO_VIEW_MAX_WIDTH
from ..components.widgets import SettingsComboBox, make_card


class CustomizationView:
    """Builds the Customization page."""

    def __init__(self, window):
        self._window = window
        self.page, self.column = self._make_scroll()
        self._build_app_cursor_card()
        self._build_pack_hotkeys_card()
        self.column.addStretch()

    @staticmethod
    def _make_scroll() -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setObjectName("customizationScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        outer = QWidget()
        outer.setObjectName("customizationPageRoot")
        outer_hbox = QHBoxLayout(outer)
        outer_hbox.setContentsMargins(20, 16, 20, 20)
        outer_hbox.addStretch(1)

        col_widget = QWidget()
        col_widget.setObjectName("customizationColumn")
        col_widget.setMaximumWidth(AUTO_VIEW_MAX_WIDTH)
        col_widget.setMinimumWidth(480)
        col_vbox = QVBoxLayout(col_widget)
        col_vbox.setContentsMargins(0, 0, 0, 0)
        col_vbox.setSpacing(12)

        outer_hbox.addWidget(col_widget, 10)
        outer_hbox.addStretch(1)
        scroll.setWidget(outer)
        return scroll, col_vbox

    def _build_app_cursor_card(self) -> None:
        """Per-app cursor rules: focused app -> pack, applied automatically."""
        window = self._window
        card = make_card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.app_cursor_title = window._translated_section_title("grp_app_cursor")
        self.column.addWidget(self.app_cursor_title)
        self.column.addWidget(card)

        hint_lbl = window._translated_label("lbl_app_cursor_hint")
        hint_lbl.setObjectName("mutedText")
        hint_lbl.setWordWrap(True)
        layout.addWidget(hint_lbl)

        window.app_cursor_detect_note = window._translated_label(
            "app_cursor_detect_unavailable"
        )
        window.app_cursor_detect_note.setObjectName("mutedText")
        window.app_cursor_detect_note.setWordWrap(True)
        window.app_cursor_detect_note.setVisible(False)
        layout.addWidget(window.app_cursor_detect_note)

        app_row = QHBoxLayout()
        app_row.setSpacing(10)
        window.app_cursor_app_edit = QLineEdit()
        window.app_cursor_app_edit.setObjectName("monoEdit")
        window.app_cursor_app_edit.setPlaceholderText(window.tr_key("lbl_app_cursor_app"))
        window._bind_translation(
            window.app_cursor_app_edit, "lbl_app_cursor_app", setter="setPlaceholderText"
        )
        app_row.addWidget(window.app_cursor_app_edit, 1)
        window.btn_app_cursor_choose = QPushButton(window.tr_key("btn_app_cursor_choose"))
        window._bind_translation(window.btn_app_cursor_choose, "btn_app_cursor_choose")
        window.btn_app_cursor_choose.clicked.connect(window._on_app_cursor_choose)
        app_row.addWidget(window.btn_app_cursor_choose)
        layout.addLayout(app_row)

        pack_row = QHBoxLayout()
        pack_row.setSpacing(10)
        window.app_cursor_pack_combo = SettingsComboBox()
        window.app_cursor_pack_combo.setObjectName("filterCombo")
        pack_row.addWidget(window.app_cursor_pack_combo, 1)
        window.btn_app_cursor_add = QPushButton(window.tr_key("btn_app_cursor_add"))
        window._bind_translation(window.btn_app_cursor_add, "btn_app_cursor_add")
        window.btn_app_cursor_add.clicked.connect(window._on_app_cursor_add)
        pack_row.addWidget(window.btn_app_cursor_add)
        layout.addLayout(pack_row)

        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        window.app_cursor_count_lbl = QLabel("")
        window.app_cursor_count_lbl.setObjectName("infoPill")
        header_row.addWidget(window.app_cursor_count_lbl)
        header_row.addStretch()
        layout.addLayout(header_row)

        window.app_cursor_list = QListWidget()
        window.app_cursor_list.setObjectName("libraryList")
        window.app_cursor_list.setFixedHeight(132)
        layout.addWidget(window.app_cursor_list)

        window.app_cursor_empty_lbl = window._translated_label("app_cursor_empty")
        window.app_cursor_empty_lbl.setObjectName("mutedText")
        window.app_cursor_empty_lbl.setWordWrap(True)
        window.app_cursor_empty_lbl.setVisible(False)
        layout.addWidget(window.app_cursor_empty_lbl)

        remove_row = QHBoxLayout()
        remove_row.addStretch()
        window.btn_app_cursor_remove = QPushButton(window.tr_key("btn_app_cursor_remove"))
        window._bind_translation(window.btn_app_cursor_remove, "btn_app_cursor_remove")
        window.btn_app_cursor_remove.clicked.connect(window._on_app_cursor_remove)
        remove_row.addWidget(window.btn_app_cursor_remove)
        layout.addLayout(remove_row)

    def _build_pack_hotkeys_card(self) -> None:
        """Per-pack hotkeys: one shortcut per pack, applied instantly."""
        window = self._window
        card = make_card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.pack_hotkeys_title = window._translated_section_title("grp_pack_hotkeys")
        self.column.addWidget(self.pack_hotkeys_title)
        self.column.addWidget(card)

        hint_lbl = window._translated_label("lbl_pack_hotkeys_hint")
        hint_lbl.setObjectName("mutedText")
        hint_lbl.setWordWrap(True)
        layout.addWidget(hint_lbl)

        note_lbl = window._translated_label("pack_hotkeys_background_note")
        note_lbl.setObjectName("mutedText")
        note_lbl.setWordWrap(True)
        layout.addWidget(note_lbl)

        window.pack_hotkey_search = QLineEdit()
        window.pack_hotkey_search.setObjectName("monoEdit")
        window.pack_hotkey_search.setPlaceholderText(window.tr_key("lbl_pack_hotkeys_search"))
        window._bind_translation(
            window.pack_hotkey_search, "lbl_pack_hotkeys_search", setter="setPlaceholderText"
        )
        window.pack_hotkey_search.textChanged.connect(window._refresh_pack_hotkey_rows)
        layout.addWidget(window.pack_hotkey_search)

        rows = QWidget()
        rows.setObjectName("packHotkeyRows")
        window.pack_hotkey_rows = rows
        window.pack_hotkey_rows_layout = QVBoxLayout(rows)
        window.pack_hotkey_rows_layout.setContentsMargins(0, 0, 0, 0)
        window.pack_hotkey_rows_layout.setSpacing(6)
        layout.addWidget(rows)

    def refresh(self) -> None:
        """Rebuild both sections from the current settings and theme list."""
        window = self._window
        if hasattr(window, "app_cursor_pack_combo"):
            window._rebuild_app_cursor_controls()
        if hasattr(window, "pack_hotkey_rows"):
            window._refresh_pack_hotkey_rows()


__all__ = ["CustomizationView"]
