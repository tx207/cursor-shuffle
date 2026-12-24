"""Persistent navigation sidebar and page identifiers."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
)

from ... import APP_NAME
from ..theme import tokens
from ..theme.icons import icon as svg_icon
from ..theme.icons import pixmap as svg_pixmap
from ..theme.tokens import NAV_SIDEBAR_COMPACT_WIDTH, NAV_SIDEBAR_WIDTH

PAGE_LIBRARY = 0
PAGE_AUTOMATION = 1
PAGE_CUSTOMIZATION = 2
PAGE_SHOP = 3
PAGE_EDITOR = 4
PAGE_SETTINGS = 5
PAGE_ABOUT = 6

NAV_ITEMS = (
    (PAGE_LIBRARY, "tab_library", "library"),
    (PAGE_AUTOMATION, "tab_automation", "auto"),
    (PAGE_CUSTOMIZATION, "tab_customization", "sliders"),
    (PAGE_SHOP, "tab_shop", "shop"),
    (PAGE_EDITOR, "tab_editor", "editor"),
    (PAGE_SETTINGS, "tab_settings", "settings"),
    (PAGE_ABOUT, "tab_about", "info"),
)


class _NavigationButton(QPushButton):
    def paintEvent(self, event) -> None:
        if not self.property("compact"):
            super().paintEvent(event)
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)


class SidebarView(QFrame):
    def __init__(self, window):
        super().__init__()
        self._window = window
        self._compact = False
        self._auto_compact = False
        settings = getattr(window, "settings", None)
        preference = settings.get("sidebar_compact") if isinstance(settings, dict) else None
        self._manual_compact = preference if isinstance(preference, bool) else None
        self.setObjectName("navigationSidebar")
        self.setFixedWidth(NAV_SIDEBAR_WIDTH)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 16, 12, 12)
        layout.setSpacing(8)

        self._brand = QFrame()
        self._brand.setObjectName("sidebarBrand")
        self._brand_layout = QHBoxLayout(self._brand)
        self._brand_layout.setContentsMargins(4, 0, 4, 0)
        self._brand_layout.setSpacing(9)
        self._brand_icon = QLabel()
        self._brand_icon.setObjectName("sidebarBrandIcon")
        self._brand_icon.setFixedSize(30, 30)
        self._brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._brand_layout.addWidget(self._brand_icon)
        self._brand_title = QLabel(APP_NAME)
        self._brand_title.setObjectName("sidebarBrandTitle")
        self._brand_layout.addWidget(self._brand_title, 1)
        layout.addWidget(self._brand)

        self.toggle_button = _NavigationButton()
        self.toggle_button.setObjectName("sidebarToggle")
        self.toggle_button.setProperty("compact", False)
        self.toggle_button.setCheckable(True)
        self.toggle_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle_button.setFixedSize(30, 30)
        self.toggle_button.setIconSize(QSize(16, 16))
        self.toggle_button.toggled.connect(self.toggle_compact)
        layout.addWidget(self.toggle_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addSpacing(4)

        self._navigation = QFrame()
        self._navigation.setObjectName("navigationItems")
        self._navigation_layout = QVBoxLayout(self._navigation)
        self._navigation_layout.setContentsMargins(0, 0, 0, 0)
        self._navigation_layout.setSpacing(4)
        layout.addWidget(self._navigation)
        layout.addStretch(1)

        self._divider = QFrame()
        self._divider.setObjectName("sidebarDivider")
        self._divider.setFixedHeight(1)
        layout.addWidget(self._divider)

        window.view_group = QButtonGroup(window)
        window.view_group.setExclusive(True)
        window.view_tab_buttons = []
        self.buttons = window.view_tab_buttons
        for index, key, icon_name in NAV_ITEMS:
            button = _NavigationButton(window.tr_key(key))
            button.setObjectName("viewTabBtn")
            button.setProperty("tabIndex", index)
            button.setProperty("_iconName", icon_name)
            button.setProperty("compact", False)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setChecked(index == PAGE_LIBRARY)
            button.setIconSize(QSize(18, 18))
            button.setMinimumHeight(42)
            button.setToolTip(window.tr_key(key))
            button.setAccessibleName(window.tr_key(key))
            window._bind_translation(button, key)
            window._bind_translation(button, key, setter="setToolTip")
            window._bind_translation(button, key, setter="setAccessibleName")
            window.view_group.addButton(button, index)
            self.buttons.append(button)
            button.toggled.connect(lambda _checked=False: self.refresh_icons())
            if index == PAGE_ABOUT:
                layout.addWidget(button)
            else:
                self._navigation_layout.addWidget(button)
        self.refresh_icons()
        if self._manual_compact is not None:
            self.set_compact(self._manual_compact)

    def set_auto_compact(self, compact: bool) -> None:
        """Follow window width unless the user chose a different layout."""
        self._auto_compact = bool(compact)
        self.set_compact(self._auto_compact if self._manual_compact is None else self._manual_compact)

    def toggle_compact(self, compact: bool | None = None) -> None:
        compact = not self._compact if compact is None else bool(compact)
        if compact == self._compact:
            return
        # Choosing the current automatic state restores responsive behavior.
        self._manual_compact = None if compact == self._auto_compact else compact
        self.set_compact(compact)
        settings = getattr(self._window, "settings", None)
        if isinstance(settings, dict):
            settings["sidebar_compact"] = self._manual_compact
            save = getattr(self._window, "save_settings", None)
            if callable(save):
                save()

    def set_compact(self, compact: bool) -> None:
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self.setFixedWidth(NAV_SIDEBAR_COMPACT_WIDTH if compact else NAV_SIDEBAR_WIDTH)
        self.layout().setContentsMargins(8 if compact else 12, 16, 8 if compact else 12, 12)
        self._brand_layout.setContentsMargins(0 if compact else 4, 0, 0 if compact else 4, 0)
        self._brand_layout.setSpacing(0 if compact else 9)
        self._brand_title.setVisible(not compact)
        self.layout().setAlignment(
            self.toggle_button, Qt.AlignmentFlag.AlignHCenter if compact else Qt.AlignmentFlag.AlignRight
        )
        was_blocked = self.toggle_button.blockSignals(True)
        self.toggle_button.setChecked(compact)
        self.toggle_button.blockSignals(was_blocked)
        for button in (*self.buttons, self.toggle_button):
            button.setProperty("compact", compact)
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        key = "sidebar_expand" if self._compact else "sidebar_collapse"
        label = self._window.tr_key(key)
        self.toggle_button.setText("")
        self.toggle_button.setToolTip(label)
        self.toggle_button.setAccessibleName(label)
        pal = tokens.palette()
        icon_name = "sidebar-expand" if self._compact else "sidebar-collapse"
        self.toggle_button.setIcon(svg_icon(icon_name, pal.accent_fg, 16))

    def refresh_icons(self) -> None:
        pal = tokens.palette()
        self._brand_icon.setPixmap(svg_pixmap("cursor", pal.accent, 22))
        for button in self.buttons:
            icon_name = str(button.property("_iconName") or "dot")
            color = pal.accent_fg if button.isChecked() else pal.text_secondary
            button.setIcon(svg_icon(icon_name, color, 18))
        self.retranslate_ui()


__all__ = [
    "NAV_ITEMS", "PAGE_ABOUT", "PAGE_AUTOMATION", "PAGE_CUSTOMIZATION", "PAGE_EDITOR",
    "PAGE_LIBRARY", "PAGE_SETTINGS", "PAGE_SHOP", "SidebarView",
]
