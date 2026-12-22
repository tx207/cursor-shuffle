"""Build one Qt stylesheet per appearance from :mod:`cursor_shuffle.ui.tokens`."""

from __future__ import annotations

from .tokens import (
    CONTROL_HEIGHT,
    Palette,
    STATUS_BAR_HEIGHT,
    normalize_mode,
    palette,
    resolve_appearance,
    set_active_mode,
)

SANS_FONT_STACK = '"Inter", "Noto Sans", "Cantarell", "Segoe UI", "DejaVu Sans", sans-serif'
MONO_FONT_STACK = '"JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono", "Consolas", monospace'
SERIF_FONT_STACK = '"Playfair Display", Georgia, "Songti SC", serif'


def _badge(name: str, bg: str, border: str, fg: str) -> str:
    return (
        f"QLabel#{name} {{\n"
        f"    background-color: {bg};\n"
        f"    border: 1px solid {border};\n"
        f"    border-radius: 6px;\n"
        f"    padding: 1px 6px;\n"
        f"    color: {fg};\n"
        f"    font-size: 10px;\n"
        f"    font-weight: 700;\n"
        f"    letter-spacing: 0.4px;\n"
        f"}}\n"
    )


def build_stylesheet(mode: object = "dark") -> str:
    """Return the complete stylesheet for the requested appearance."""
    p: Palette = palette(normalize_mode(mode))
    return _BUILD(p)


def _BUILD(p: Palette) -> str:  # noqa: N802 - builder kept private-ish by convention
    parts: list[str] = []
    add = parts.append

    # --- Base -------------------------------------------------------------
    add(f"""
QMainWindow, QWidget {{
    background-color: {p.bg_app};
    color: {p.text};
    font-family: {SANS_FONT_STACK};
    font-size: 13px;
}}
QDialog {{
    background-color: {p.bg_app};
    color: {p.text};
}}
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}
QScrollArea#detailsScroll {{
    background-color: {p.bg_app};
}}
QWidget#pageRoot, QWidget#autoPageRoot, QWidget#aboutPageRoot, QWidget#settingsPageRoot {{
    background-color: {p.bg_app};
}}
QWidget#contentArea {{
    background-color: {p.bg_app};
}}
""")

    # --- Header and navigation -------------------------------------------
    add(f"""
QFrame#navigationSidebar {{
    background-color: {p.bg_surface};
    border-right: 1px solid {p.border};
}}
QFrame#sidebarBrand, QFrame#navigationItems {{
    background-color: transparent;
    border: none;
}}
QLabel#sidebarBrandIcon, QLabel#sidebarBrandTitle {{
    background-color: transparent;
}}
QLabel#sidebarBrandTitle {{
    color: {p.text};
    font-size: 15px;
    font-weight: 700;
}}
QFrame#sidebarDivider {{
    background-color: {p.divider};
    border: none;
}}
QFrame#headerBar {{
    background-color: {p.bg_surface};
    border-bottom: 1px solid {p.border};
}}
QFrame#headerBar QLabel {{
    background-color: transparent;
}}
QLabel#appTitle, QLabel#headerTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#versionPill {{
    background-color: {p.bg_surface_alt};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 2px 8px;
    color: {p.text_muted};
    font-size: 11px;
    font-weight: 600;
}}
QFrame#segmentedControl {{
    background-color: {p.bg_input};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QPushButton#viewTabBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 8px 12px;
    color: {p.text_secondary};
    font-weight: 600;
    font-size: 13px;
    text-align: left;
}}
QPushButton#viewTabBtn[compact="true"] {{
    padding: 8px 0px;
    text-align: center;
}}
QPushButton#viewTabBtn:hover {{
    background-color: {p.bg_hover};
    color: {p.text};
}}
QPushButton#viewTabBtn:checked {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent_border};
    color: {p.accent_fg};
}}
QPushButton#viewTabBtn:checked:hover {{
    background-color: {p.bg_selected};
    border-color: {p.accent};
    color: {p.accent_fg};
}}
QPushButton#viewTabBtn:pressed {{
    background-color: {p.bg_pressed};
    padding: 9px 12px 7px 12px;
}}
QPushButton#viewTabBtn:checked:pressed {{
    background-color: {p.accent_soft};
    padding: 9px 12px 7px 12px;
}}
QPushButton#viewTabBtn[compact="true"]:pressed {{
    padding: 9px 0px 7px 0px;
}}
QPushButton#viewTabBtn:focus {{
    border-color: {p.border_focus};
}}
QPushButton#sidebarToggle {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px;
    color: {p.text_secondary};
    text-align: center;
}}
QPushButton#sidebarToggle:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border};
    color: {p.accent_fg};
}}
QPushButton#sidebarToggle:pressed {{
    background-color: {p.bg_pressed};
    border-color: {p.border_focus};
}}
QPushButton#sidebarToggle:focus {{
    border-color: {p.border_focus};
}}
QPushButton#segBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 10px;
    color: {p.text_secondary};
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#segBtn:hover {{
    background-color: {p.bg_hover};
    color: {p.text};
}}
QPushButton#segBtn:checked {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_strong};
    color: {p.text};
}}
QPushButton#segBtn:checked:hover {{
    background-color: {p.accent_soft};
    border-color: {p.accent};
    color: {p.accent_fg};
}}
QPushButton#segBtn:pressed {{
    background-color: {p.bg_pressed};
    padding: 4px 10px 2px 10px;
}}
QPushButton#segBtn:checked:pressed {{
    background-color: {p.bg_pressed};
    padding: 4px 10px 2px 10px;
}}
QPushButton#segBtn:focus {{
    border-color: {p.border_focus};
}}
QPushButton#segBtn[swatch="true"], QPushButton#segBtn[swatch="true"]:pressed,
QPushButton#segBtn[swatch="true"]:checked:pressed {{
    padding: 0px;
}}
QPushButton#segBtn[swatch="true"]:checked {{
    border-color: {p.accent};
}}
QPushButton#toggleChip, QPushButton#animChip {{
    background-color: transparent;
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 0px 8px;
    color: {p.text_secondary};
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#animChip {{
    background-color: {p.badge_anim_bg};
    border-color: {p.badge_anim_border};
    color: {p.badge_anim_fg};
}}
QPushButton#toggleChip:hover, QPushButton#animChip:hover {{
    background-color: {p.bg_hover};
    border-color: {p.text_muted};
}}
QPushButton#toggleChip:checked {{
    background-color: {p.accent_soft};
    border-color: {p.accent_border};
    color: {p.accent_fg};
}}
QPushButton#toggleChip:checked:hover {{
    background-color: {p.accent_border};
    border-color: {p.accent};
}}
QPushButton#animChip:checked {{
    background-color: transparent;
    border-color: {p.border};
    color: {p.text_secondary};
}}
QPushButton#animChip:checked:hover {{
    background-color: {p.bg_hover};
    border-color: {p.text_muted};
}}
QPushButton#toggleChip:pressed, QPushButton#toggleChip:checked:pressed,
QPushButton#animChip:pressed, QPushButton#animChip:checked:pressed {{
    background-color: {p.bg_pressed};
}}
QPushButton#toggleChip:focus, QPushButton#animChip:focus {{
    border-color: {p.border_focus};
}}
QLabel#activeBadge {{
    background-color: {p.badge_active_bg};
    border: 1px solid {p.badge_active_border};
    border-radius: 13px;
    padding: 5px 12px;
    color: {p.badge_active_fg};
    font-size: 12px;
    font-weight: 600;
}}
""")

    # --- Text roles -------------------------------------------------------
    add(f"""
QLabel#sectionTitle {{
    font-size: 14px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#cardTitle {{
    font-size: 13px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#mutedText {{
    font-size: 12px;
    color: {p.text_secondary};
    font-weight: 400;
}}
QLabel#subtleText {{
    font-size: 11px;
    color: {p.text_muted};
}}
QLabel#monoText, QLineEdit#monoEdit, QPlainTextEdit#monoEdit {{
    font-family: {MONO_FONT_STACK};
    font-size: 12px;
}}
QLabel#stateTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {p.text};
}}
QLabel#stateBody {{
    font-size: 12.5px;
    color: {p.text_secondary};
}}
QLabel#warningPill {{
    background-color: {p.warning_bg};
    border: 1px solid {p.warning_border};
    border-radius: 6px;
    padding: 4px 8px;
    color: {p.warning};
    font-size: 11px;
    font-weight: 600;
}}
QLabel#infoPill {{
    background-color: {p.info_bg};
    border: 1px solid {p.info_border};
    border-radius: 6px;
    padding: 4px 8px;
    color: {p.info};
    font-size: 11px;
    font-weight: 600;
}}
QLabel#positionPill {{
    background-color: {p.bg_surface_alt};
    border: 1px solid {p.border};
    border-radius: 11px;
    padding: 4px 10px;
    color: {p.text_secondary};
    font-size: 11px;
    font-weight: 600;
}}
""")
    add(_badge("tagActive", p.badge_active_bg, p.badge_active_border, p.badge_active_fg))
    add(_badge("tagMixed", p.badge_mixed_bg, p.badge_mixed_border, p.badge_mixed_fg))
    add(_badge("tagPool", p.badge_pool_bg, p.badge_pool_border, p.badge_pool_fg))
    add(_badge("tagMissing", p.badge_missing_bg, p.badge_missing_border, p.badge_missing_fg))
    add(_badge("tagIncomplete", p.badge_incomplete_bg, p.badge_incomplete_border, p.badge_incomplete_fg))
    add(_badge("tagNeutral", p.badge_neutral_bg, p.badge_neutral_border, p.badge_neutral_fg))

    # --- Cards & panels ---------------------------------------------------
    add(f"""
QFrame#sidebarPanel {{
    background-color: {p.bg_surface};
    border-right: 1px solid {p.border};
}}
QFrame#sidebarPanel QLabel {{
    background-color: transparent;
}}
QFrame#card {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QFrame#card QLabel {{
    background-color: transparent;
}}
QFrame#previewWell {{
    background-color: {p.bg_well};
    border: 1px solid {p.border};
    border-radius: 8px;
}}
QFrame#previewWell QLabel {{
    background-color: transparent;
}}
QFrame#actionBar {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QFrame#actionBar QLabel {{
    background-color: transparent;
}}
QFrame#statePanel {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QFrame#statePanel QLabel {{
    background-color: transparent;
}}
QFrame#toastBar {{
    background-color: {p.toast_success_bg};
    border: 1px solid {p.toast_success_border};
    border-radius: 10px;
}}
QFrame#toastBar[kind="error"] {{
    background-color: {p.toast_error_bg};
    border: 1px solid {p.toast_error_border};
}}
QFrame#toastBar[kind="info"] {{
    background-color: {p.toast_info_bg};
    border: 1px solid {p.toast_info_border};
}}
QLabel#toastIcon {{
    font-size: 12px;
    font-weight: 800;
    color: {p.success};
    padding: 0px 2px 0px 4px;
    background-color: transparent;
}}
QFrame#toastBar[kind="error"] QLabel#toastIcon {{
    color: {p.danger};
}}
QFrame#toastBar[kind="info"] QLabel#toastIcon {{
    color: {p.info};
}}
QLabel#toastText {{
    color: {p.toast_success_fg};
    font-size: 12.5px;
    font-weight: 600;
    padding: 2px 2px 2px 2px;
    background-color: transparent;
}}
QFrame#toastBar[kind="error"] QLabel#toastText {{
    color: {p.toast_error_fg};
}}
QFrame#toastBar[kind="info"] QLabel#toastText {{
    color: {p.toast_info_fg};
}}
QPushButton#toastCloseBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {p.text_secondary};
    font-size: 14px;
    font-weight: 700;
    padding: 2px 7px;
}}
QPushButton#toastCloseBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_strong};
    color: {p.text};
}}
QPushButton#toastCloseBtn:pressed {{
    background-color: {p.bg_pressed};
    padding: 3px 7px 1px 7px;
}}
QPushButton#toastCloseBtn:focus {{
    border-color: {p.border_focus};
}}
""")

    # --- Inputs -----------------------------------------------------------
    add(f"""
QLineEdit, QComboBox, QSpinBox {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 7px 10px;
    min-height: {max(16, CONTROL_HEIGHT - 16)}px;
    color: {p.text};
    selection-background-color: {p.accent};
    selection-color: {p.text_on_accent};
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{
    border-color: {p.text_muted};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 1px solid {p.border_focus};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border};
    color: {p.text_disabled};
}}
QLineEdit#searchInput {{
    padding-left: 28px;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 24px;
    background-color: {p.bg_surface_alt};
    border-left: 1px solid {p.border_strong};
}}
QSpinBox::up-button {{
    subcontrol-position: right top;
    border-top-right-radius: 5px;
    border-bottom: 1px solid {p.border_strong};
}}
QSpinBox::down-button {{
    subcontrol-position: right bottom;
    border-bottom-right-radius: 5px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {p.bg_hover};
}}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
    background-color: {p.bg_pressed};
}}
QSpinBox::up-arrow, QSpinBox::down-arrow {{
    image: none;
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView, QMenu {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
    color: {p.text};
    outline: none;
    selection-background-color: {p.accent_soft};
    selection-color: {p.text};
}}
QMenu::item {{
    padding: 6px 14px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background-color: {p.accent_soft};
}}
QMenu::separator {{
    height: 1px;
    background: {p.divider};
    margin: 4px 6px;
}}
QMenu::section {{
    padding: 6px 12px 2px 12px;
    color: {p.text_muted};
    font-size: 11px;
    font-weight: 700;
}}
QPlainTextEdit {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 8px;
    color: {p.text};
    font-family: {MONO_FONT_STACK};
    font-size: 12px;
    selection-background-color: {p.accent};
}}
QTextEdit {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    color: {p.text};
}}
""")

    # --- Lists ------------------------------------------------------------
    add(f"""
QListWidget, QListView {{
    background-color: transparent;
    border: none;
    outline: none;
}}
QListWidget::indicator, QListView::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {p.border_strong};
    background-color: {p.bg_input};
}}
QListWidget::indicator:checked, QListView::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}
QListWidget#libraryList {{
    background-color: transparent;
}}
QListWidget#libraryList[dropActive="true"] {{
    background-color: {p.accent_soft};
}}
""")

    # --- Buttons ----------------------------------------------------------
    add(f"""
QPushButton {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 7px 14px;
    color: {p.text};
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: {p.bg_hover};
    border-color: {p.text_muted};
    color: {p.text};
}}
QPushButton:pressed {{
    background-color: {p.bg_pressed};
    border-color: {p.border_focus};
}}
QPushButton:focus {{
    border-color: {p.border_focus};
}}
QPushButton:disabled {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border};
    color: {p.text_disabled};
}}
QPushButton[btnSize="sm"] {{
    padding: 5px 10px;
    font-size: 12px;
}}
QPushButton[btnSize="xs"] {{
    padding: 3px 8px;
    font-size: 11.5px;
}}
QPushButton[flat="true"] {{
    background-color: transparent;
    border-color: transparent;
    color: {p.text_secondary};
}}
QPushButton[flat="true"]:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border};
    color: {p.text};
}}
QPushButton[flat="true"]:pressed {{
    background-color: {p.bg_pressed};
}}
QPushButton#infoBtn {{
    border-radius: 15px;
    padding: 0px;
    font-weight: 700;
    font-size: 12px;
    background-color: transparent;
    border: 1px solid {p.border};
    color: {p.text_secondary};
}}
QPushButton#infoBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.accent};
    color: {p.text};
}}
QPushButton#primaryBtn {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    color: {p.text_on_accent};
    font-weight: 700;
}}
QPushButton#primaryBtn:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
    color: {p.text_on_accent};
}}
QPushButton#primaryBtn:pressed {{
    background-color: {p.accent_pressed};
    border-color: {p.accent_pressed};
    color: {p.text_on_accent};
}}
QPushButton#primaryBtn:focus {{
    border-color: {p.text};
}}
QPushButton#primaryBtn:disabled {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border};
    color: {p.text_disabled};
}}
QPushButton#accentGhostBtn {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent_border};
    color: {p.accent_fg};
    font-weight: 600;
}}
QPushButton#accentGhostBtn:hover {{
    background-color: {p.accent_soft};
    border-color: {p.accent};
    color: {p.text};
}}
QPushButton#accentGhostBtn:pressed {{
    background-color: {p.bg_pressed};
    border-color: {p.accent};
}}
QPushButton#accentGhostBtn:disabled {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border};
    color: {p.text_disabled};
}}
QPushButton#presetBtn {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 5px 10px;
    color: {p.text_secondary};
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#presetBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.text_muted};
    color: {p.text};
}}
QPushButton#presetBtn:checked {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent};
    color: {p.accent_fg};
}}
QPushButton#presetBtn:checked:hover {{
    background-color: {p.accent_soft};
    border-color: {p.accent_hover};
    color: {p.text};
}}
QPushButton#presetBtn:pressed {{
    background-color: {p.bg_pressed};
    padding: 6px 10px 4px 10px;
}}
QPushButton#presetBtn:checked:pressed {{
    background-color: {p.bg_pressed};
    padding: 6px 10px 4px 10px;
}}
QPushButton#presetBtn:focus {{
    border-color: {p.border_focus};
}}
QPushButton#dangerBtn {{
    background-color: transparent;
    color: {p.danger};
    border: 1px solid {p.danger_border};
}}
QPushButton#dangerBtn:hover {{
    border-color: {p.danger};
    color: {p.text};
    background-color: {p.danger_bg};
}}
QPushButton#dangerBtn:pressed {{
    background-color: {p.danger_bg};
    border-color: {p.danger};
    color: {p.danger};
    padding: 8px 14px 6px 14px;
}}
QPushButton#dangerBtn:disabled {{
    color: {p.text_disabled};
    border-color: {p.border};
    background-color: {p.bg_surface_alt};
}}
QPushButton#iconBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 5px;
}}
QPushButton#iconBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border};
}}
QPushButton#iconBtn:checked {{
    background-color: {p.accent_soft};
    border-color: {p.accent_border};
}}
QPushButton#linkBtn {{
    background-color: transparent;
    border: none;
    padding: 2px 0;
    color: {p.accent};
    font-weight: 600;
    text-align: left;
}}
QPushButton#linkBtn:hover {{
    color: {p.accent_hover};
}}
QToolButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px;
    color: {p.text_secondary};
}}
QToolButton:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border};
}}
""")

    # --- Checkboxes & sliders --------------------------------------------
    add(f"""
QCheckBox {{
    spacing: 8px;
    color: {p.text};
    background-color: transparent;
}}
QCheckBox:disabled {{
    color: {p.text_disabled};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {p.border_strong};
    background-color: {p.bg_input};
}}
QCheckBox::indicator:hover {{
    border-color: {p.accent};
}}
QCheckBox::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}
QCheckBox::indicator:disabled {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {p.border_strong};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {p.accent};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {p.bg_elevated};
    border: 2px solid {p.accent};
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{
    border-color: {p.accent_hover};
}}
QSlider::handle:horizontal:pressed {{
    background: {p.accent_soft};
}}
QSlider::handle:horizontal:disabled {{
    border-color: {p.border_strong};
}}
""")

    # --- Scrollbars, status bar, tooltips ---------------------------------
    add(f"""
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {p.scrollbar_thumb};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p.scrollbar_thumb_hover};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
    margin: 0 2px;
}}
QScrollBar::handle:horizontal {{
    background: {p.scrollbar_thumb};
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
    width: 0px;
    height: 0px;
}}
QStatusBar {{
    background-color: {p.bg_statusbar};
    color: {p.text_secondary};
    border-top: 1px solid {p.border};
    padding: 0px 14px;
    font-size: 11.5px;
    min-height: {STATUS_BAR_HEIGHT}px;
    max-height: {STATUS_BAR_HEIGHT}px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QLabel {{
    background-color: transparent;
    color: {p.text_secondary};
    font-size: 11.5px;
}}
QStatusBar QLabel#statusMono {{
    font-family: {MONO_FONT_STACK};
    font-size: 11px;
}}
QToolTip {{
    background-color: {p.bg_elevated};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}
QProgressDialog {{
    background-color: {p.bg_surface};
    color: {p.text};
}}
QProgressDialog QLabel {{
    color: {p.text_secondary};
}}
QProgressBar {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    height: 16px;
    text-align: center;
    color: {p.text};
}}
QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 5px;
}}
QFrame#separator {{
    background-color: {p.divider};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
""")

    # Corporate overrides; shadows, lift and focus rings are handled by elevation.py.
    if p.mode == "corporate":
        add("""
QFrame#card, QFrame#actionBar, QFrame#statePanel, QFrame#toastBar,
QFrame#previewWell, QFrame#segmentedControl {
    border-radius: 12px;
}
QPushButton, QPushButton#primaryBtn, QPushButton#accentGhostBtn,
QPushButton#presetBtn, QPushButton#dangerBtn, QPushButton#iconBtn,
QPushButton#segBtn, QPushButton#toggleChip, QPushButton#animChip, QToolButton, QMenu::item {
    border-radius: 8px;
}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit, QToolTip {
    border-radius: 8px;
}
QPushButton#viewTabBtn, QPushButton#sidebarToggle {
    border-radius: 9px;
}
QLabel#tagActive, QLabel#tagMixed, QLabel#tagPool,
QLabel#tagMissing, QLabel#tagIncomplete, QLabel#tagNeutral,
QLabel#warningPill, QLabel#infoPill, QLabel#positionPill,
QLabel#versionPill, QLabel#activeBadge {
    border-radius: 999px;
}
""")

    # Retro overrides; QSS cannot express heading tracking, so MainWindow handles it.
    if p.mode == "retro":
        add(f"""
QFrame#card, QFrame#actionBar, QFrame#statePanel, QFrame#toastBar,
QFrame#previewWell, QFrame#segmentedControl {{
    border-radius: 4px;
}}
QPushButton, QPushButton#primaryBtn, QPushButton#accentGhostBtn,
QPushButton#presetBtn, QPushButton#dangerBtn, QPushButton#iconBtn,
QPushButton#segBtn, QPushButton#viewTabBtn, QPushButton#sidebarToggle, QToolButton, QMenu::item,
QPushButton#toggleChip, QPushButton#animChip {{
    border-radius: 4px;
}}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit, QToolTip {{
    border-radius: 4px;
}}
QLabel#tagActive, QLabel#tagMixed, QLabel#tagPool,
QLabel#tagMissing, QLabel#tagIncomplete, QLabel#tagNeutral,
QLabel#warningPill, QLabel#infoPill, QLabel#positionPill,
QLabel#versionPill, QLabel#activeBadge {{
    border-radius: 999px;
}}
QFrame#card, QFrame#actionBar, QFrame#statePanel, QFrame#previewWell,
QFrame#segmentedControl {{
    border: 2px solid {p.border};
}}
QPushButton#viewTabBtn:checked {{
    border: 2px solid {p.accent};
}}
QPushButton#segBtn {{
    border: 2px solid transparent;
}}
QPushButton#segBtn:checked {{
    border: 2px solid {p.border_strong};
}}
QPushButton#segBtn:checked:hover {{
    border: 2px solid {p.accent};
}}
QPushButton#animChip:hover {{
    background-color: {p.bg_selected};
}}
QPushButton#animChip:pressed {{
    background-color: {p.bg_pressed};
}}
QLineEdit, QComboBox, QSpinBox {{
    border: 2px solid {p.border_strong};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 2px solid {p.border_focus};
}}
QPushButton#primaryBtn {{
    border: 2px solid {p.accent};
}}
QPushButton#primaryBtn:hover {{
    border: 2px solid {p.accent_hover};
}}
QPushButton#primaryBtn:pressed {{
    background-color: transparent;
    border: 2px solid {p.accent};
    color: {p.accent_fg};
}}
QLabel#sectionTitle, QLabel#cardTitle {{
    font-family: {SERIF_FONT_STACK};
}}
""")
    return "".join(parts)


DARK_STYLESHEET = build_stylesheet("dark")
LIGHT_STYLESHEET = build_stylesheet("light")
CORPORATE_STYLESHEET = build_stylesheet("corporate")
RETRO_STYLESHEET = build_stylesheet("retro")
CURSOR_SHUFFLE_STYLESHEET = DARK_STYLESHEET
# Compatibility alias; compact spacing now comes from layout margins.
COMPACT_CURSOR_SHUFFLE_STYLESHEET = DARK_STYLESHEET


def stylesheet_for(mode: object) -> str:
    return build_stylesheet(normalize_mode(mode))


def _set_app_sheet(app, resolved: str) -> None:
    """Install the sheet only when it actually differs from the current one.

    ``QApplication.setStyleSheet`` re-polishes every live widget, so calling
    it with the already-active sheet makes repeated window construction
    needlessly expensive.
    """
    if app is None:
        return
    sheet = build_stylesheet(resolved)
    if app.styleSheet() != sheet:
        app.setStyleSheet(sheet)


def _sync_elevation(app) -> None:
    """Sync Corporate elevation emulation with the just-applied appearance.

    Imported lazily so this module stays free of QtWidgets imports (the
    headless CLI path relies on that); any failure here must never break
    applying the stylesheet itself.
    """
    if app is None:
        return
    try:
        from .elevation import sync_elevation

        sync_elevation(app)
    except Exception:
        pass


def apply_stylesheet(app, mode: object) -> str:
    """Apply the generated sheet for ``mode`` to ``app``; returns the mode."""
    resolved = normalize_mode(mode)
    set_active_mode(resolved)
    _set_app_sheet(app, resolved)
    _sync_elevation(app)
    return resolved


def apply_appearance(app, mode: object) -> str:
    """Resolve ``dark|light|corporate|retro|system``, select the palette, restyle.

    Returns the resolved concrete mode (``dark``, ``light``,
    ``corporate`` or ``retro``) so callers can record what was applied.
    """
    resolved = resolve_appearance(mode)
    set_active_mode(resolved)
    _set_app_sheet(app, resolved)
    _sync_elevation(app)
    return resolved
