"""Top header bar (56 px): brand, view switcher, active pill, Shuffle Now."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ... import APP_NAME
from .. import tokens
from ..icons import icon as svg_icon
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

        # One-click appearance toggle (dark <-> light).  The full Dark/Light/
        # System switch lives in Automation ▸ Window & Interface.
        self.appearance_btn = QPushButton()
        self.appearance_btn.setObjectName("iconBtn")
        self.appearance_btn.setFixedSize(32, 32)
        self.appearance_btn.setIconSize(QSize(16, 16))
        self.appearance_btn.setToolTip(window.tr_key("appearance_toggle_hint"))
        window._bind_translation(
            self.appearance_btn, "appearance_toggle_hint", setter="setToolTip"
        )
        self.appearance_btn.clicked.connect(window._on_header_appearance_toggle)
        window.header_appearance_btn = self.appearance_btn
        row.addWidget(self.appearance_btn)

        self.active_badge = QLabel(f"{window.tr_key('active_prefix')}: —")
        self.active_badge.setObjectName("activeBadge")
        row.addWidget(self.active_badge)

        hdr_rand = window._translated_button("btn_random_now")
        hdr_rand.setObjectName("accentGhostBtn")
        hdr_rand.setToolTip(window.tr_key("btn_random_now_hint"))
        hdr_rand.clicked.connect(window.randomize)
        window.header_random_btn = hdr_rand
        row.addWidget(hdr_rand)
        self._refresh_appearance_button()

    # --- Updates ----------------------------------------------------------
    def refresh_icons(self) -> None:
        pal = tokens.palette()
        mark = self.findChild(QLabel, "brandMark")
        if mark is not None:
            mark.setPixmap(svg_pixmap("cursor", pal.accent, 20))
        self._refresh_appearance_button()

    def _refresh_appearance_button(self) -> None:
        """Show the icon for the appearance a click would switch *to*."""
        pal = tokens.palette()
        target = "moon" if pal.mode == "light" else "sun"
        self.appearance_btn.setIcon(svg_icon(target, pal.text_secondary, 16))
        self.appearance_btn.setProperty("_iconName", target)

    def set_active_badge(self, text: str) -> None:
        if self.active_badge.text() != text:
            self.active_badge.setText(text)

    def set_shuffle_enabled(self, enabled: bool, tooltip: str = "") -> None:
        btn = self._window.header_random_btn
        btn.setEnabled(bool(enabled))
        if tooltip:
            btn.setToolTip(tooltip)


__all__ = ["HeaderView"]
