"""Content header: current page, appearance shortcuts and shuffle actions."""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton

from ...core.randomizer import sanitize_appearance
from ..theme import tokens
from ..theme.icons import icon as svg_icon
from ..theme.tokens import HEADER_HEIGHT
from .sidebar import NAV_ITEMS, PAGE_LIBRARY


class HeaderView(QFrame):
    def __init__(self, window):
        super().__init__()
        self._window = window
        self.setObjectName("headerBar")
        self.setFixedHeight(HEADER_HEIGHT)

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 0, 18, 0)
        row.setSpacing(14)

        self.title_lbl = QLabel(window.tr_key("tab_library"))
        self.title_lbl.setObjectName("headerTitle")
        row.addWidget(self.title_lbl)
        row.addStretch(1)

        pal = tokens.palette()
        self.appearance_selector = QFrame()
        self.appearance_selector.setObjectName("segmentedControl")
        appearance_row = QHBoxLayout(self.appearance_selector)
        appearance_row.setContentsMargins(3, 3, 3, 3)
        appearance_row.setSpacing(2)
        window._header_appearance_group = QButtonGroup(self.appearance_selector)
        window._header_appearance_group.setExclusive(True)
        window.header_appearance_buttons = {}
        current_appearance = sanitize_appearance(window.settings.get("appearance", "dark"))
        for idx, (value, icon_name, hint_key) in enumerate(
            (
                ("dark", "moon", "appearance_dark_hint"),
                ("light", "sun", "appearance_light_hint"),
                ("corporate", "briefcase", "appearance_corporate_hint"),
                ("retro", "book", "appearance_retro_hint"),
                ("system", "monitor", "appearance_system_hint"),
            )
        ):
            btn = QPushButton()
            btn.setObjectName("segBtn")
            btn.setCheckable(True)
            btn.setFixedSize(32, 32)
            btn.setChecked(value == current_appearance)
            btn.setIcon(
                svg_icon(
                    icon_name,
                    pal.accent_fg if value == current_appearance else pal.text_secondary,
                    16,
                )
            )
            btn.setIconSize(QSize(16, 16))
            btn.setProperty("_iconName", icon_name)
            btn.setProperty("_appearanceValue", value)
            btn.setToolTip(window.tr_key(hint_key))
            window._bind_translation(btn, hint_key, setter="setToolTip")
            btn.clicked.connect(
                lambda _checked=False, mode=value: window._on_appearance_selected(mode)
            )
            window._header_appearance_group.addButton(btn, idx)
            window.header_appearance_buttons[value] = btn
            appearance_row.addWidget(btn)
        row.addWidget(self.appearance_selector)

        self.active_badge = QLabel(f"{window.tr_key('active_prefix')}: —")
        self.active_badge.setObjectName("activeBadge")
        row.addWidget(self.active_badge)

        hdr_rand = window._translated_button("btn_random_now")
        hdr_rand.setObjectName("accentGhostBtn")
        hdr_rand.setToolTip(window.tr_key("btn_random_now_hint"))
        hdr_rand.clicked.connect(window.randomize)
        window.header_random_btn = hdr_rand
        row.addWidget(hdr_rand)
        self._refresh_appearance_buttons()

    def set_page(self, index: int = PAGE_LIBRARY) -> None:
        for page_index, key, _icon in NAV_ITEMS:
            if index == page_index:
                self.title_lbl.setText(self._window.tr_key(key))
                break

    def refresh_icons(self) -> None:
        self._refresh_appearance_buttons()

    def _refresh_appearance_buttons(self) -> None:
        """Recolour header appearance glyphs; accent tint marks the active mode."""
        pal = tokens.palette()
        for btn in getattr(self._window, "header_appearance_buttons", {}).values():
            icon_name = str(btn.property("_iconName") or "sun")
            color = pal.accent_fg if btn.isChecked() else pal.text_secondary
            btn.setIcon(svg_icon(icon_name, color, 16))

    def set_active_badge(self, text: str) -> None:
        if self.active_badge.text() != text:
            self.active_badge.setText(text)

    def set_shuffle_enabled(self, enabled: bool, tooltip: str = "") -> None:
        btn = self._window.header_random_btn
        btn.setEnabled(bool(enabled))
        btn.setToolTip(tooltip or self._window.tr_key("btn_random_now_hint"))


__all__ = ["HeaderView"]
