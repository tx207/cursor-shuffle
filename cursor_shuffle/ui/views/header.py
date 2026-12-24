"""Content header: current page and shuffle actions."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

from ..theme.tokens import HEADER_HEIGHT
from ..components.widgets import ElidedLabel
from .sidebar import NAV_ITEMS, PAGE_AUTOMATION, PAGE_LIBRARY, PAGE_SETTINGS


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

        # A long theme name must not push the buttons out of a narrow window.
        self.active_badge = ElidedLabel(f"{window.tr_key('active_prefix')}: —")
        self.active_badge.setObjectName("activeBadge")
        row.addWidget(self.active_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        hdr_rand = window._translated_button("btn_random_now")
        hdr_rand.setObjectName("accentGhostBtn")
        hdr_rand.setToolTip(window.tr_key("btn_random_now_hint"))
        hdr_rand.clicked.connect(window.randomize)
        window.header_random_btn = hdr_rand
        row.addWidget(hdr_rand)

        self.default_settings_btn = window._translated_button("btn_default_settings")
        self.default_settings_btn.setToolTip(window.tr_key("btn_default_settings_hint"))
        window._bind_translation(
            self.default_settings_btn, "btn_default_settings_hint", setter="setToolTip"
        )
        self.default_settings_btn.clicked.connect(window.restore_default_settings)
        self.default_settings_btn.hide()
        row.addWidget(self.default_settings_btn)

    def set_page(self, index: int = PAGE_LIBRARY) -> None:
        for page_index, key, _icon in NAV_ITEMS:
            if index == page_index:
                self.title_lbl.setText(self._window.tr_key(key))
                break
        self.default_settings_btn.setVisible(index in (PAGE_AUTOMATION, PAGE_SETTINGS))

    def refresh_icons(self) -> None:
        pass

    def set_active_badge(self, text: str) -> None:
        if self.active_badge.text() != text:
            self.active_badge.setText(text)
            self.active_badge.setToolTip(text)

    def set_shuffle_enabled(self, enabled: bool, tooltip: str = "") -> None:
        btn = self._window.header_random_btn
        btn.setEnabled(bool(enabled))
        btn.setToolTip(tooltip or self._window.tr_key("btn_random_now_hint"))


__all__ = ["HeaderView"]
