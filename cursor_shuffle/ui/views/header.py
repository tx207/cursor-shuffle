"""Top header bar (56 px): brand, view switcher, active pill, Shuffle Now."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
)

from ... import APP_NAME
from .. import tokens
from ..icons import pixmap as svg_pixmap
from ..tokens import HEADER_HEIGHT


class HeaderView(QFrame):
    """Application header with the three-way view switcher."""

    viewChanged = Signal(int)

    def __init__(self, window):
        super().__init__()
        self._window = window
        self.setObjectName("headerBar")
        self.setFixedHeight(HEADER_HEIGHT)

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 0, 18, 0)
        row.setSpacing(14)

        # Brand: inline SVG mark + product name.
        pal = tokens.palette()
        mark = QLabel()
        mark.setObjectName("brandMark")
        mark.setFixedSize(28, 28)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(svg_pixmap("cursor", pal.accent, 20))
        row.addWidget(mark)

        brand_col = QVBoxLayout()
        brand_col.setContentsMargins(0, 0, 0, 0)
        brand_col.setSpacing(0)
        brand_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.title_lbl = QLabel(APP_NAME)
        self.title_lbl.setObjectName("appTitle")
        brand_col.addWidget(self.title_lbl)
        row.addLayout(brand_col)
        row.addStretch(1)

        # Segmented view switcher (Library / Automation / About).
        switcher = QFrame()
        switcher.setObjectName("viewSwitcher")
        sw_layout = QHBoxLayout(switcher)
        sw_layout.setContentsMargins(3, 3, 3, 3)
        sw_layout.setSpacing(2)
        window.view_group = QButtonGroup(window)
        window.view_group.setExclusive(True)
        window.view_tab_buttons = []
        self._tab_keys = ("tab_library", "tab_automation", "tab_shop", "tab_about")
        for idx, key in enumerate(self._tab_keys):
            btn = window._translated_button(key)
            btn.setObjectName("viewTabBtn")
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setProperty("tabIndex", idx)
            window.view_group.addButton(btn, idx)
            window.view_tab_buttons.append(btn)
            sw_layout.addWidget(btn)
        row.addWidget(switcher)
        row.addStretch(1)

        self.active_badge = QLabel(f"{window.tr_key('active_prefix')}: —")
        self.active_badge.setObjectName("activeBadge")
        row.addWidget(self.active_badge)

        hdr_rand = window._translated_button("btn_random_now")
        hdr_rand.setObjectName("accentGhostBtn")
        hdr_rand.setToolTip(window.tr_key("btn_random_now_hint"))
        hdr_rand.clicked.connect(window.randomize)
        window.header_random_btn = hdr_rand
        row.addWidget(hdr_rand)


    # --- Updates ----------------------------------------------------------
    def refresh_icons(self) -> None:
        pal = tokens.palette()
        mark = self.findChild(QLabel, "brandMark")
        if mark is not None:
            mark.setPixmap(svg_pixmap("cursor", pal.accent, 20))

    def set_active_badge(self, text: str) -> None:
        if self.active_badge.text() != text:
            self.active_badge.setText(text)

    def set_shuffle_enabled(self, enabled: bool, tooltip: str = "") -> None:
        btn = self._window.header_random_btn
        btn.setEnabled(bool(enabled))
        if tooltip:
            btn.setToolTip(tooltip)


__all__ = ["HeaderView"]
