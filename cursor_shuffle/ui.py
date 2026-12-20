from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QRunnable,
    QSize,
    QThread,
    QThreadPool,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QDesktopServices,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionSpinBox,
    QStyleOptionViewItem,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import APP_ID, APP_NAME, APP_VERSION
from .archive_safe import export_theme_zip, extract_themes_safely, validate_internal_symlinks
from .backup import create_backup, inspect_backup, restore_backup
from .distro_info import distro_label, distro_setup_key
from .i18n import Translator, set_default_language
from .update_checker import (
    check_latest_release,
    download_release_installer,
    launch_windows_installer,
)
from .platform_backend import (
    GlobalMouseClickListener,
    IPC_SERVER_NAME,
    apply_theme,
    current_cursor_theme,
    reset_to_default,
    restore_cursor_theme,
    supports_desktop_cursor_preview,
    build_cli_command,
    can_listen_global_mouse_clicks,
    detect_gnome_tray_support,
    is_autostart_enabled,
    is_desktop_launcher_installed,
    is_flatpak_cursor_override_enabled,
    is_flatpak_override_supported,
    is_gnome_shortcut_registered,
    register_gnome_custom_shortcut,
    supports_global_shortcut,
    session_display_info,
    set_autostart_enabled,
    set_desktop_launcher_installed,
    set_flatpak_cursor_override,
    unregister_gnome_custom_shortcut,
    update_ini_section,
)
from .cursor_customization import (
    cleanup_stale_mixed_cursor_themes,
    create_preview_cursor_theme,
    generate_custom_cursor_theme,
    generate_mixed_cursor_theme,
    remove_preview_cursor_themes,
)
from .randomizer import (
    CANONICAL_ROLES,
    CONFIG_DIR,
    CONFIG_FILE,
    LEGACY_MODE_TO_TRIGGERS,
    ensure_pool_initialized,
    MIXED_THEME_ID,
    TRIGGER_IDS,
    detect_conflicts,
    get_shuffle_pool,
    idle_seconds,
    idle_supported,
    is_generated_theme,
    is_generated_theme_id,
    is_mixed_theme,
    load_settings_file,
    parse_schedule_times,
    plan_mixed_shuffle,
    plan_shuffle,
    record_shuffle_outcome,
    sanitize_pinned_roles,
    sanitize_triggers,
    save_settings_file,
)
from .windows_cursor import (
    WIN2XCUR_DISTRO_IDS,
    WIN2XCUR_SETUP_COMMANDS,
    WindowsImportCancelled,
    build_windows_theme,
    find_win2xcur,
    win2xcur_search_paths,
)
from .xcursor import (
    IS_FLATPAK,
    USER_THEMES,
    evict_theme_cache,
    get_cached_xcursor_images,
    get_thumbnail_if_cached,
    load_theme_info,
    prime_thumbnail_cache,
    get_system_theme_dirs,
    get_user_theme_dirs,
    is_preview_theme_id,
    missing_cursor_roles,
    parse_xcursor,
    resolve_theme_inheritance_chain,
    scan_themes,
)

# The GNOME/gsettings shortcut panel is Linux-only.  Windows has no native
# WM_HOTKEY handler, so showing the control there would promise something the
# backend cannot deliver (it used to register a bare "R" key system-wide).
GLOBAL_SHORTCUT_SUPPORTED = sys.platform != "win32"


class SettingsComboBox(QComboBox):
    """Keep wheel scrolling on the settings page from changing selections."""

    def wheelEvent(self, event) -> None:
        event.ignore()


class SettingsSpinBox(QSpinBox):
    """Allow page scrolling over numeric settings and show clear +/- controls."""

    def wheelEvent(self, event) -> None:
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)

        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        style = self.style()
        plus_rect = style.subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxUp,
            self,
        )
        minus_rect = style.subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxDown,
            self,
        )

        painter = QPainter(self)
        color = QColor("#cbd5e1" if self.isEnabled() else "#626b79")
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        half_length = 4
        for rect, draw_vertical in ((plus_rect, True), (minus_rect, False)):
            if not rect.isValid():
                continue
            center = rect.center()
            painter.drawLine(center.x() - half_length, center.y(),
                             center.x() + half_length, center.y())
            if draw_vertical:
                painter.drawLine(center.x(), center.y() - half_length,
                                 center.x(), center.y() + half_length)
        painter.end()


CURSOR_FRIENDLY_NAMES: dict[str, str] = {
    "left_ptr": "Default",
    "default": "Default",
    "hand2": "Pointer",
    "hand1": "Pointer",
    "pointer": "Pointer",
    "question_arrow": "Help",
    "help": "Help",
    "watch": "Working",
    "left_ptr_watch": "Working",
    "progress": "Working",
    "wait": "Busy",
    "xterm": "Text Select",
    "text": "Text Select",
    "cross": "Precision",
    "crosshair": "Precision",
    "pencil": "Handwriting",
    "not-allowed": "Unavailable",
    "crossed_circle": "Unavailable",
    "sb_v_double_arrow": "Vertical Resize",
    "ns-resize": "Vertical Resize",
    "sb_h_double_arrow": "Horizontal Resize",
    "ew-resize": "Horizontal Resize",
    "fd_double_arrow": "Diagonal 1",
    "nesw-resize": "Diagonal 1",
    "bd_double_arrow": "Diagonal 2",
    "nwse-resize": "Diagonal 2",
    "fleur": "Move",
    "move": "Move",
    "all-scroll": "Move",
    "grab": "Grab",
    "grabbing": "Grabbing",
    "dnd-move": "Grabbing",
    "copy": "Copy",
    "link": "Link",
    "alias": "Link",
}

CURSOR_FRIENDLY_TRANSLATION_KEYS = {
    "left_ptr": "role_default",
    "default": "role_default",
    "hand2": "role_pointer",
    "hand1": "role_pointer",
    "pointer": "role_pointer",
    "question_arrow": "role_help",
    "help": "role_help",
    "watch": "cursor_working",
    "left_ptr_watch": "cursor_working",
    "progress": "cursor_working",
    "wait": "cursor_busy",
    "xterm": "role_text",
    "text": "role_text",
    "cross": "cursor_precision",
    "crosshair": "cursor_precision",
    "pencil": "cursor_handwriting",
    "not-allowed": "cursor_unavailable",
    "crossed_circle": "cursor_unavailable",
    "sb_v_double_arrow": "role_size_ver",
    "ns-resize": "role_size_ver",
    "sb_h_double_arrow": "role_size_hor",
    "ew-resize": "role_size_hor",
    "fd_double_arrow": "cursor_diagonal_1",
    "nesw-resize": "cursor_diagonal_1",
    "bd_double_arrow": "cursor_diagonal_2",
    "nwse-resize": "cursor_diagonal_2",
    "fleur": "role_fleur",
    "move": "role_fleur",
    "all-scroll": "role_fleur",
    "grab": "cursor_grab",
    "grabbing": "cursor_grabbing",
    "dnd-move": "cursor_grabbing",
    "copy": "cursor_copy",
    "link": "cursor_link",
    "alias": "cursor_link",
}

CURSOR_SHUFFLE_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #16181d;
    color: #eef0f4;
    font-family: "Cantarell", "Noto Sans", "Inter", system-ui, sans-serif;
    font-size: 13px;
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}
QFrame#headerBar {
    background-color: #1b1e24;
    border-bottom: 1px solid #2a2f3a;
}
QLabel#appTitle {
    font-size: 15px;
    font-weight: 700;
    color: #f8fafc;
}
QLabel#versionPill {
    background-color: #232730;
    border: 1px solid #323846;
    border-radius: 6px;
    padding: 2px 8px;
    color: #9ca3af;
    font-size: 11px;
    font-weight: 600;
}
QFrame#viewSwitcher, QFrame#segmentedControl {
    background-color: #131519;
    border: 1px solid #2c313c;
    border-radius: 9px;
    padding: 2px;
}
QPushButton#viewTabBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 8px 18px;
    color: #9ca3af;
    font-weight: 600;
    font-size: 13px;
}
QPushButton#viewTabBtn:checked {
    background-color: #26384f;
    border: 1px solid #3b6ea5;
    color: #f0f6fc;
}
QPushButton#viewTabBtn:hover {
    color: #f8fafc;
    background-color: #222833;
    border-color: #343c4b;
}
QPushButton#viewTabBtn:checked:hover {
    background-color: #324d6d;
    border-color: #649bd4;
    color: #ffffff;
}
QPushButton#viewTabBtn:pressed {
    background-color: #161b23;
    border-color: #4c8ed9;
    color: #ffffff;
    padding: 9px 18px 7px 18px;
}
QPushButton#viewTabBtn:checked:pressed {
    background-color: #192b40;
    border-color: #5ca2eb;
    padding: 9px 18px 7px 18px;
}
QPushButton#viewTabBtn:focus {
    border-color: #4c8ed9;
}
QPushButton#segBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 10px;
    color: #8b94a5;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#segBtn:checked {
    background-color: #272c36;
    border: 1px solid #3c4454;
    color: #f3f4f6;
}
QPushButton#segBtn:hover {
    background-color: #222731;
    border-color: #323846;
    color: #f8fafc;
}
QPushButton#segBtn:checked:hover {
    background-color: #364357;
    border-color: #596984;
    color: #ffffff;
}
QPushButton#segBtn:pressed {
    background-color: #151920;
    border-color: #4c8ed9;
    color: #ffffff;
    padding: 4px 10px 2px 10px;
}
QPushButton#segBtn:checked:pressed {
    background-color: #1c2430;
    border-color: #5ca2eb;
    padding: 4px 10px 2px 10px;
}
QPushButton#segBtn:focus {
    border-color: #4c8ed9;
}
QLabel#activeBadge {
    background-color: #1c2838;
    border: 1px solid #335c8a;
    border-radius: 8px;
    padding: 7px 14px;
    color: #cbdcf0;
    font-size: 12px;
    font-weight: 600;
}
QLabel#sectionTitle {
    font-size: 14px;
    font-weight: 700;
    color: #eef0f4;
}
QLabel#mutedText {
    font-size: 12px;
    color: #8b94a5;
    font-weight: 400;
}
QLabel#animatedBadge {
    background-color: #272219;
    border: 1px solid #594827;
    border-radius: 6px;
    padding: 2px 8px;
    color: #d8b46c;
    font-size: 11px;
    font-weight: 600;
}
QFrame#sidebarPanel {
    background-color: #191c22;
    border-right: 1px solid #2a2f3a;
}
QFrame#card {
    background-color: #1d2026;
    border: 1px solid #2c313c;
    border-radius: 12px;
}
QFrame#previewWell {
    background-color: #16181d;
    border: 1px solid #282d37;
    border-radius: 10px;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #232730;
    border: 1px solid #353b48;
    border-radius: 8px;
    padding: 8px 12px;
    color: #f3f4f6;
    selection-background-color: #3584e4;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #4c8ed9;
    background-color: #272c36;
}
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 25px;
    background-color: #2a3039;
    border-left: 1px solid #353b48;
}
QSpinBox::up-button {
    subcontrol-position: right top;
    border-top-right-radius: 7px;
    border-bottom: 1px solid #353b48;
}
QSpinBox::down-button {
    subcontrol-position: right bottom;
    border-bottom-right-radius: 7px;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background-color: #384252;
}
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {
    background-color: #1e2c3e;
}
QSpinBox::up-arrow, QSpinBox::down-arrow {
    image: none;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView, QMenu {
    background-color: #20242c;
    border: 1px solid #363d4b;
    border-radius: 8px;
    padding: 4px;
    color: #eef0f4;
    selection-background-color: #284263;
    selection-color: #ffffff;
}
QMenu::item {
    padding: 6px 14px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: #284263;
}
QListWidget {
    background-color: transparent;
    border: none;
    outline: none;
}
QListWidget::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #525b6c;
    background-color: #16181d;
}
QListWidget::indicator:hover {
    border-color: #7c879c;
}
QListWidget::indicator:checked {
    background-color: #3584e4;
    border-color: #4c8ed9;
}
QPushButton {
    background-color: #242832;
    border: 1px solid #363d4b;
    border-radius: 8px;
    padding: 8px 16px;
    color: #e5e7eb;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2f3644;
    border-color: #556178;
    color: #f8fafc;
}
QPushButton:pressed {
    background-color: #181c24;
    border-color: #4c8ed9;
    color: #ffffff;
    padding: 9px 16px 7px 16px;
}
QPushButton:focus {
    border-color: #4c8ed9;
}
QPushButton:disabled {
    background-color: #1b1e24;
    border-color: #262a33;
    color: #5c6473;
}
QPushButton[btnSize="sm"] {
    padding: 7px 13px;
    font-size: 12px;
}
QPushButton[btnSize="sm"]:pressed {
    padding: 8px 13px 6px 13px;
}
QPushButton[btnSize="xs"] {
    padding: 5px 12px;
    font-size: 12px;
}
QPushButton[btnSize="xs"]:pressed {
    padding: 6px 12px 4px 12px;
}
QPushButton#infoBtn {
    border-radius: 12px;
    padding: 0px;
    font-weight: 700;
    font-size: 12px;
    background-color: #232730;
    border: 1px solid #353b48;
    color: #9ca3af;
}
QPushButton#infoBtn:hover {
    background-color: #2f3644;
    border-color: #5a96d6;
    color: #f8fafc;
}
QPushButton#infoBtn:pressed {
    background-color: #181c24;
    border-color: #4c8ed9;
    color: #ffffff;
}
QPushButton#infoBtn:focus {
    border-color: #4c8ed9;
}
QPushButton#infoBtn:disabled {
    background-color: #1b1e24;
    border-color: #262a33;
    color: #5c6473;
}
QPushButton#primaryBtn {
    background-color: #3584e4;
    border: 1px solid #4a93eb;
    color: #ffffff;
    font-weight: 700;
}
QPushButton#primaryBtn:hover {
    background-color: #4895f0;
    border-color: #74b4f8;
    color: #ffffff;
}
QPushButton#primaryBtn:pressed {
    background-color: #2061b0;
    border-color: #1b4f8f;
    color: #e8f1fc;
}
QPushButton#primaryBtn:focus {
    border-color: #93c5fd;
}
QPushButton#primaryBtn:disabled {
    background-color: #1f2b3a;
    border-color: #2a394c;
    color: #63748a;
}
QPushButton#accentGhostBtn {
    background-color: #1e2c3e;
    border: 1px solid #355f8f;
    color: #d6e6f8;
    font-weight: 600;
}
QPushButton#accentGhostBtn:hover {
    background-color: #283e58;
    border-color: #5a96d6;
    color: #ffffff;
}
QPushButton#accentGhostBtn:pressed {
    background-color: #152438;
    border-color: #4c8ed9;
    color: #ffffff;
}
QPushButton#accentGhostBtn:focus {
    border-color: #6db0f7;
}
QPushButton#presetBtn {
    background-color: #222630;
    border: 1px solid #323846;
    border-radius: 7px;
    padding: 7px 12px;
    color: #b0b8c5;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#presetBtn:checked {
    background-color: #1e2e42;
    border: 1px solid #3b6ea5;
    color: #dcebfa;
}
QPushButton#presetBtn:hover {
    background-color: #2d3442;
    border-color: #4c576e;
    color: #f8fafc;
}
QPushButton#presetBtn:checked:hover {
    background-color: #2b4563;
    border-color: #649bd4;
    color: #ffffff;
}
QPushButton#presetBtn:pressed {
    background-color: #151a22;
    border-color: #4c8ed9;
    color: #ffffff;
    padding: 8px 12px 6px 12px;
}
QPushButton#presetBtn:checked:pressed {
    background-color: #16293d;
    border-color: #5ca2eb;
    padding: 8px 12px 6px 12px;
}
QPushButton#presetBtn:focus {
    border-color: #4c8ed9;
}
QPushButton#dangerBtn {
    background-color: #242024;
    color: #e28a90;
    border: 1px solid #4d3034;
}
QPushButton#dangerBtn:hover {
    border-color: #c24b54;
    color: #ffffff;
    background-color: #7d2b32;
}
QPushButton#dangerBtn:pressed {
    border-color: #e06c75;
    color: #ffffff;
    background-color: #491a20;
}
QPushButton#dangerBtn:focus {
    border-color: #d46a72;
}
QPushButton#dangerBtn:disabled {
    color: #5c6473;
    border-color: #262a33;
    background-color: #1b1e24;
}
QCheckBox {
    spacing: 10px;
    color: #d8dde6;
    background-color: transparent;
}
QCheckBox:hover {
    color: #f8fafc;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #525b6c;
    background-color: #16181d;
}
QCheckBox::indicator:hover {
    border-color: #7c93b5;
    background-color: #1d222c;
}
QCheckBox::indicator:checked {
    background-color: #3584e4;
    border-color: #4c8ed9;
}
QCheckBox::indicator:checked:hover {
    background-color: #4895f0;
    border-color: #74b4f8;
}
QCheckBox::indicator:disabled {
    background-color: #1b1e24;
    border-color: #2a2f3a;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #2c313c;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #3584e4;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #f3f4f6;
    border: 2px solid #3584e4;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}
QSlider::handle:horizontal:hover {
    background: #ffffff;
    border: 2px solid #64a8f5;
}
QSlider::handle:horizontal:pressed {
    background: #dcebfa;
    border: 2px solid #2264b5;
}
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.16);
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.28);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
    height: 0px;
}
QStatusBar {
    background-color: #131519;
    color: #8b94a5;
    border-top: 1px solid #262b35;
    padding: 6px 18px;
    font-size: 12px;
}
QToolTip {
    background-color: #181b20;
    color: #f3f4f6;
    border: 1px solid #3a4150;
    border-radius: 6px;
    padding: 4px 8px;
}
QFrame#toastBar {
    background-color: #182b27;
    border: 1px solid #357561;
    border-radius: 8px;
    margin: 8px 16px 0 16px;
}
QFrame#toastBar[kind="error"] {
    background-color: #3a2027;
    border: 1px solid #8a4152;
}
QFrame#toastBar[kind="info"] {
    background-color: #1c2838;
    border: 1px solid #355f8f;
}
QLabel#toastIcon {
    font-size: 13px;
    font-weight: 800;
    color: #54b882;
    padding: 0px 2px 0px 10px;
    background-color: transparent;
}
QFrame#toastBar[kind="error"] QLabel#toastIcon {
    color: #f08a92;
}
QFrame#toastBar[kind="info"] QLabel#toastIcon {
    color: #7ab3f0;
}
QLabel#toastText {
    color: #eafbf3;
    font-size: 12.5px;
    font-weight: 600;
    padding: 7px 4px 7px 4px;
    background-color: transparent;
}
QFrame#toastBar[kind="error"] QLabel#toastText {
    color: #fbe3e7;
}
QFrame#toastBar[kind="info"] QLabel#toastText {
    color: #eaf2fd;
}
QPushButton#toastCloseBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: #9db8d6;
    font-size: 14px;
    font-weight: 700;
    padding: 4px 9px;
}
QPushButton#toastCloseBtn:hover {
    background-color: rgba(255, 255, 255, 0.12);
    border-color: rgba(255, 255, 255, 0.18);
    color: #ffffff;
}
QPushButton#toastCloseBtn:pressed {
    background-color: rgba(0, 0, 0, 0.25);
    border-color: #4c8ed9;
    color: #ffffff;
    padding: 5px 9px 3px 9px;
}
QPushButton#toastCloseBtn:focus {
    border-color: #4c8ed9;
}
QProgressDialog {
    background-color: #1b1e24;
    color: #eef0f4;
}
QProgressDialog QLabel {
    color: #c8d0dd;
}
QProgressBar {
    background-color: #131519;
    border: 1px solid #323846;
    border-radius: 6px;
    height: 18px;
    text-align: center;
    color: #eef0f4;
}
QProgressBar::chunk {
    background-color: #3584e4;
    border-radius: 5px;
}
"""

# Narrow windows keep the same visual hierarchy but use tighter controls so
# labels and action rows do not clip.  The application stylesheet remains the
# source for colors and the rest of the visual design.
COMPACT_CURSOR_SHUFFLE_STYLESHEET = """
QPushButton {
    padding: 5px 9px;
    font-size: 12px;
}
QPushButton:pressed {
    padding: 6px 9px 4px 9px;
}
QPushButton#viewTabBtn {
    padding: 6px 12px;
}
QPushButton#viewTabBtn:pressed, QPushButton#viewTabBtn:checked:pressed {
    padding: 7px 12px 5px 12px;
}
QPushButton#segBtn {
    padding: 4px 8px;
}
QPushButton#segBtn:pressed, QPushButton#segBtn:checked:pressed {
    padding: 5px 8px 3px 8px;
}
QPushButton#presetBtn {
    padding: 5px 7px;
    font-size: 11px;
}
QPushButton#presetBtn:pressed, QPushButton#presetBtn:checked:pressed {
    padding: 6px 7px 4px 7px;
}
QPushButton#toastCloseBtn {
    padding: 2px 8px;
}
QPushButton#toastCloseBtn:pressed {
    padding: 3px 8px 1px 8px;
}
QLineEdit, QComboBox, QSpinBox {
    padding: 5px 8px;
}
QComboBox {
    padding: 4px 6px;
    font-size: 11px;
}
"""


def _button_corner_radius(button: QPushButton) -> float:
    name = button.objectName()
    if name == "infoBtn":
        return min(button.width(), button.height()) / 2.0
    if name in ("viewTabBtn", "presetBtn"):
        return 7.0
    if name in ("segBtn", "toastCloseBtn"):
        return 6.0
    return 8.0


def _pulse_palette(kind: str) -> tuple[QColor, QColor]:
    if kind == "error":
        return QColor("#e06c75"), QColor(224, 108, 117, 52)
    if kind == "info":
        return QColor("#5aa2f0"), QColor(90, 162, 240, 48)
    return QColor("#54b882"), QColor(84, 184, 130, 52)


class _ButtonRippleOverlay(QWidget):
    """Non-invasive transient overlay for hover sheen, click ripple, pulse & busy shimmer.

    Sits over a ``QPushButton`` with ``WA_TransparentForMouseEvents`` so it never
    alters layout geometry, intercepts clicks, mutates button text, or conflicts
    with ``QGraphicsEffect``.  Hides itself automatically whenever idle.
    """

    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setGeometry(button.rect())
        self.hide()

        self._hover_level = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(140)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_value)
        self._hover_anim.finished.connect(self._maybe_hide)

        self._ripple_progress = 0.0
        self._ripple_opacity = 0.0
        self._ripple_center = QPointF(0.0, 0.0)
        self._ripple_expand = QVariantAnimation(self)
        self._ripple_expand.setDuration(260)
        self._ripple_expand.setStartValue(0.0)
        self._ripple_expand.setEndValue(1.0)
        self._ripple_expand.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._ripple_expand.valueChanged.connect(self._on_ripple_expand)
        self._ripple_expand.finished.connect(self._maybe_hide)

        self._ripple_fade = QVariantAnimation(self)
        self._ripple_fade.setDuration(320)
        self._ripple_fade.setStartValue(1.0)
        self._ripple_fade.setEndValue(0.0)
        self._ripple_fade.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._ripple_fade.valueChanged.connect(self._on_ripple_fade)
        self._ripple_fade.finished.connect(self._maybe_hide)

        self._pulse_strength = 0.0
        self._pulse_kind = "success"
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setDuration(460)
        self._pulse_anim.setStartValue(1.0)
        self._pulse_anim.setEndValue(0.0)
        self._pulse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pulse_anim.valueChanged.connect(self._on_pulse_value)
        self._pulse_anim.finished.connect(self._maybe_hide)

        self._busy = False
        self._busy_pos = -0.35
        self._busy_anim = QVariantAnimation(self)
        self._busy_anim.setDuration(900)
        self._busy_anim.setStartValue(-0.35)
        self._busy_anim.setEndValue(1.35)
        self._busy_anim.setLoopCount(-1)
        self._busy_anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._busy_anim.valueChanged.connect(self._on_busy_value)

    def _ensure_visible(self) -> None:
        self.setGeometry(self._button.rect())
        if self._button.isVisible() and not self.isVisible():
            self.show()
            self.raise_()
        self.update()

    def _is_active(self) -> bool:
        return (
            self._busy
            or self._hover_level > 0.005
            or self._ripple_opacity > 0.005
            or self._pulse_strength > 0.005
            or self._hover_anim.state() == QVariantAnimation.State.Running
            or self._ripple_expand.state() == QVariantAnimation.State.Running
            or self._ripple_fade.state() == QVariantAnimation.State.Running
            or self._pulse_anim.state() == QVariantAnimation.State.Running
        )

    def _maybe_hide(self) -> None:
        if not self._is_active():
            self.hide()

    def _on_hover_value(self, value) -> None:
        self._hover_level = float(value)
        self.update()

    def _on_ripple_expand(self, value) -> None:
        self._ripple_progress = float(value)
        self.update()

    def _on_ripple_fade(self, value) -> None:
        self._ripple_opacity = float(value)
        self.update()

    def _on_pulse_value(self, value) -> None:
        self._pulse_strength = float(value)
        self.update()

    def _on_busy_value(self, value) -> None:
        self._busy_pos = float(value)
        self.update()

    def set_hovered(self, hovered: bool) -> None:
        if not self._button.isEnabled() and hovered:
            return
        self._hover_anim.stop()
        target = 1.0 if hovered else 0.0
        if abs(self._hover_level - target) < 0.01:
            self._hover_level = target
            self._maybe_hide()
            return
        self._hover_anim.setDuration(120 if hovered else 160)
        self._hover_anim.setStartValue(self._hover_level)
        self._hover_anim.setEndValue(target)
        if hovered:
            self._ensure_visible()
        self._hover_anim.start()

    def trigger_ripple(self, pos: QPointF | None = None) -> None:
        if not self._button.isEnabled():
            return
        rect = self._button.rect()
        if pos is None:
            self._ripple_center = QPointF(rect.width() / 2.0, rect.height() / 2.0)
        else:
            self._ripple_center = QPointF(pos)
        self._ripple_progress = 0.0
        self._ripple_opacity = 1.0
        self._ripple_expand.stop()
        self._ripple_fade.stop()
        self._ensure_visible()
        self._ripple_expand.start()
        self._ripple_fade.start()

    def pulse(self, kind: str = "success") -> None:
        if not self._button.isEnabled():
            return
        self._pulse_kind = kind
        self._pulse_strength = 1.0
        self._pulse_anim.stop()
        self._ensure_visible()
        self._pulse_anim.start()

    def set_busy(self, busy: bool) -> None:
        if self._busy == busy:
            return
        self._busy = busy
        if busy:
            self._ensure_visible()
            self._busy_anim.start()
        else:
            self._busy_anim.stop()
            self._maybe_hide()
            self.update()

    def stop_all(self) -> None:
        self._busy = False
        self._hover_level = 0.0
        self._ripple_opacity = 0.0
        self._pulse_strength = 0.0
        for anim in (
            self._hover_anim,
            self._ripple_expand,
            self._ripple_fade,
            self._pulse_anim,
            self._busy_anim,
        ):
            anim.stop()
        self.hide()

    def paintEvent(self, event) -> None:
        if not self._is_active():
            return
        w = float(self.width())
        h = float(self.height())
        if w <= 1.0 or h <= 1.0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = _button_corner_radius(self._button)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
        painter.setClipPath(clip_path)

        # 1. Soft hover sheen from top edge
        if self._hover_level > 0.005:
            sheen = QLinearGradient(0.0, 0.0, 0.0, h)
            alpha_top = int(34 * self._hover_level)
            alpha_bot = int(8 * self._hover_level)
            sheen.setColorAt(0.0, QColor(255, 255, 255, alpha_top))
            sheen.setColorAt(1.0, QColor(255, 255, 255, alpha_bot))
            painter.fillRect(QRectF(0.0, 0.0, w, h), sheen)

        # 2. Expanding radial ripple on press / click
        if self._ripple_opacity > 0.005:
            max_radius = max(w, h) * 0.95
            cur_radius = max(8.0, max_radius * (0.12 + 0.88 * self._ripple_progress))
            name = self._button.objectName()
            if name == "dangerBtn":
                base_rgb = (255, 195, 200)
            elif name in ("primaryBtn", "accentGhostBtn"):
                base_rgb = (210, 232, 255)
            else:
                base_rgb = (255, 255, 255)
            alpha = int(88 * self._ripple_opacity)
            grad = QRadialGradient(self._ripple_center, cur_radius)
            grad.setColorAt(0.0, QColor(base_rgb[0], base_rgb[1], base_rgb[2], alpha))
            grad.setColorAt(0.7, QColor(base_rgb[0], base_rgb[1], base_rgb[2], int(alpha * 0.55)))
            grad.setColorAt(1.0, QColor(base_rgb[0], base_rgb[1], base_rgb[2], 0))
            painter.setBrush(grad)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(self._ripple_center, cur_radius, cur_radius)

        # 3. Busy shimmer sweep while async work is running
        if self._busy:
            cx = w * self._busy_pos
            band = max(28.0, w * 0.42)
            shimmer = QLinearGradient(cx - band, 0.0, cx + band, 0.0)
            shimmer.setColorAt(0.0, QColor(120, 180, 255, 0))
            shimmer.setColorAt(0.5, QColor(160, 210, 255, 58))
            shimmer.setColorAt(1.0, QColor(120, 180, 255, 0))
            painter.fillRect(QRectF(0.0, 0.0, w, h), shimmer)

        # 4. Action confirmation glow / ring (success, error, info)
        if self._pulse_strength > 0.005:
            border_color, tint_color = _pulse_palette(self._pulse_kind)
            tint = QColor(tint_color)
            tint.setAlpha(int(tint_color.alpha() * self._pulse_strength))
            painter.fillRect(QRectF(0.0, 0.0, w, h), tint)

            painter.setClipping(False)
            glow = QColor(border_color)
            glow.setAlpha(int(230 * self._pulse_strength))
            pen = QPen(glow, 1.8)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), radius, radius)

        painter.end()


class ButtonFeedbackController(QObject):
    """Installs pointing-hand cursor and smooth hover/press/pulse feedback on buttons."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._overlays: dict[int, _ButtonRippleOverlay] = {}
        self._hovered: set[int] = set()

    def _overlay_for(self, button: QPushButton, *, create: bool = True) -> _ButtonRippleOverlay | None:
        btn_id = id(button)
        overlay = self._overlays.get(btn_id)
        if overlay is None and create:
            overlay = _ButtonRippleOverlay(button)
            self._overlays[btn_id] = overlay
            button.destroyed.connect(
                lambda _obj=None, bid=btn_id: (
                    self._overlays.pop(bid, None),
                    self._hovered.discard(bid),
                )
            )
        return overlay

    @staticmethod
    def _sync_cursor(widget: QWidget) -> None:
        if widget.isEnabled():
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            widget.unsetCursor()

    def _on_button_pressed(self) -> None:
        button = self.sender()
        if not isinstance(button, QPushButton) or not button.isEnabled():
            return
        overlay = self._overlay_for(button, create=True)
        if overlay is None:
            return
        # MouseButtonPress already starts a ripple at the exact pointer position.
        if (
            overlay._ripple_expand.state() == QVariantAnimation.State.Running
            and overlay._ripple_progress < 0.25
        ):
            return
        overlay.trigger_ripple(None)

    def attach(self, root: QWidget) -> None:
        """Attach feedback behavior to all interactive controls under ``root``."""
        buttons = list(root.findChildren(QPushButton))
        if isinstance(root, QPushButton):
            buttons.insert(0, root)
        for btn in buttons:
            if btn.property("_cs_feedback_installed"):
                continue
            btn.setProperty("_cs_feedback_installed", True)
            btn.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            self._sync_cursor(btn)
            btn.installEventFilter(self)
            btn.pressed.connect(self._on_button_pressed)

        for control_cls in (QCheckBox, QSlider):
            for ctrl in root.findChildren(control_cls):
                if ctrl.property("_cs_cursor_installed"):
                    continue
                ctrl.setProperty("_cs_cursor_installed", True)
                self._sync_cursor(ctrl)
                ctrl.installEventFilter(self)

    def pulse(self, button: QPushButton | None, kind: str = "success") -> None:
        if button is None or not button.isEnabled():
            return
        overlay = self._overlay_for(button, create=True)
        if overlay is not None:
            overlay.pulse(kind)

    def set_busy(self, button: QPushButton | None, busy: bool) -> None:
        if button is None:
            return
        overlay = self._overlay_for(button, create=busy)
        if overlay is not None:
            overlay.set_busy(busy)

    def stop_all(self) -> None:
        for overlay in list(self._overlays.values()):
            try:
                overlay.stop_all()
            except RuntimeError:
                pass
        self._hovered.clear()

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if isinstance(obj, QPushButton):
            bid = id(obj)
            if etype in (QEvent.Type.HoverEnter, QEvent.Type.Enter):
                if bid not in self._hovered:
                    self._hovered.add(bid)
                    overlay = self._overlay_for(obj, create=True)
                    if overlay is not None:
                        overlay.set_hovered(True)
            elif etype in (QEvent.Type.HoverLeave, QEvent.Type.Leave):
                if bid in self._hovered:
                    self._hovered.discard(bid)
                    overlay = self._overlay_for(obj, create=False)
                    if overlay is not None:
                        overlay.set_hovered(False)
            elif etype == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton and obj.isEnabled():
                    overlay = self._overlay_for(obj, create=True)
                    if overlay is not None:
                        overlay.trigger_ripple(event.position())
            elif etype == QEvent.Type.KeyPress:
                if event.key() in (
                    Qt.Key.Key_Space,
                    Qt.Key.Key_Return,
                    Qt.Key.Key_Enter,
                ) and obj.isEnabled():
                    overlay = self._overlay_for(obj, create=True)
                    if overlay is not None:
                        overlay.trigger_ripple(None)
            elif etype == QEvent.Type.Show:
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None and overlay._is_active():
                    overlay._ensure_visible()
            elif etype == QEvent.Type.Resize:
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None:
                    overlay.setGeometry(obj.rect())
            elif etype == QEvent.Type.Hide:
                self._hovered.discard(bid)
                overlay = self._overlay_for(obj, create=False)
                if overlay is not None:
                    overlay.stop_all()
            elif etype == QEvent.Type.EnabledChange:
                self._sync_cursor(obj)
                if not obj.isEnabled():
                    self._hovered.discard(bid)
                    overlay = self._overlay_for(obj, create=False)
                    if overlay is not None:
                        overlay.stop_all()
        elif isinstance(obj, (QCheckBox, QSlider)) and etype == QEvent.Type.EnabledChange:
            self._sync_cursor(obj)
        return False


def _make_card() -> QFrame:
    """Create a clean dark flat card."""
    card = QFrame()
    card.setObjectName("card")
    return card


def _make_section_title(text: str) -> QLabel:
    """Create a clean section header label."""
    lbl = QLabel(text)
    lbl.setObjectName("sectionTitle")
    return lbl


def _make_info_btn(tooltip: str, on_click) -> QPushButton:
    """Create a subtle circular info button."""
    btn = QPushButton("i")
    btn.setObjectName("infoBtn")
    btn.setFixedSize(24, 24)
    btn.setToolTip(tooltip)
    btn.clicked.connect(on_click)
    return btn


def _make_clamped_scroll(max_width: int = 760) -> tuple[QScrollArea, QVBoxLayout]:
    """Create a centered, horizontally clamped scroll page."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)

    outer = QWidget()
    outer_hbox = QHBoxLayout(outer)
    outer_hbox.setContentsMargins(32, 28, 32, 32)
    outer_hbox.addStretch(1)

    col_widget = QWidget()
    col_widget.setMaximumWidth(max_width)
    col_widget.setMinimumWidth(520)
    col_vbox = QVBoxLayout(col_widget)
    col_vbox.setContentsMargins(0, 0, 0, 0)
    col_vbox.setSpacing(20)

    outer_hbox.addWidget(col_widget, 10)
    outer_hbox.addStretch(1)
    scroll.setWidget(outer)
    return scroll, col_vbox


class ThemeItemDelegate(QStyledItemDelegate):
    """Minimalist 2-line theme list item renderer with checkbox, icon, and status badge."""

    ROW_HEIGHT = 64
    CHECKBOX_SIZE = 18
    CHECKBOX_LEFT = 12

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        base = super().sizeHint(option, index)
        return QSize(base.width(), self.ROW_HEIGHT)

    def _checkbox_rect(self, row_rect: QRect) -> QRect:
        return QRect(
            row_rect.left() + self.CHECKBOX_LEFT,
            row_rect.center().y() - (self.CHECKBOX_SIZE // 2),
            self.CHECKBOX_SIZE,
            self.CHECKBOX_SIZE,
        )

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = option.rect.adjusted(2, 2, -2, -2)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if is_selected:
            painter.setBrush(QColor("#1c2b3d"))
            painter.setPen(QPen(QColor("#386fa8"), 1))
            painter.drawRoundedRect(rect, 8, 8)
        elif is_hover:
            painter.setBrush(QColor("#21252e"))
            painter.setPen(QPen(QColor("#2e3440"), 1))
            painter.drawRoundedRect(rect, 8, 8)

        is_mixed = bool(index.data(Qt.ItemDataRole.UserRole + 5))
        cb_rect = self._checkbox_rect(rect)
        is_checked = False
        if not is_mixed:
            check_state = index.data(Qt.ItemDataRole.CheckStateRole)
            is_checked = check_state == Qt.CheckState.Checked.value
            painter.setBrush(QColor("#3584e4") if is_checked else QColor("#16181d"))
            painter.setPen(QPen(QColor("#4c8ed9") if is_checked else QColor("#525b6c"), 1))
            painter.drawRoundedRect(cb_rect, 4, 4)
            if is_checked:
                painter.setPen(QPen(QColor("#ffffff"), 2))
                painter.drawLine(cb_rect.left() + 4, cb_rect.center().y(), cb_rect.left() + 7, cb_rect.bottom() - 4)
                painter.drawLine(cb_rect.left() + 7, cb_rect.bottom() - 4, cb_rect.right() - 3, cb_rect.top() + 4)

        icon: QIcon | None = index.data(Qt.ItemDataRole.DecorationRole)
        icon_x = cb_rect.right() + 10 if not is_mixed else rect.left() + 12
        icon_y = rect.center().y() - 14
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(painter, QRect(icon_x, icon_y, 28, 28))

        is_active = bool(index.data(Qt.ItemDataRole.UserRole + 3))
        badges: list[tuple[str, str]] = []
        mixed_tag = str(index.data(Qt.ItemDataRole.UserRole + 7) or "")
        missing_tag = str(index.data(Qt.ItemDataRole.UserRole + 8) or "")
        if mixed_tag:
            badges.append((mixed_tag, "mixed"))
        if missing_tag:
            badges.append((missing_tag, "missing"))
        active_tag = str(index.data(Qt.ItemDataRole.UserRole + 12) or "ACTIVE")
        pool_tag = str(index.data(Qt.ItemDataRole.UserRole + 13) or "Pool")
        if is_active:
            badges.append((active_tag, "active"))
        elif is_checked:
            badges.append((pool_tag, "pool"))

        badge_space = 0
        if badges:
            badge_font = QFont(option.font)
            badge_font.setPointSize(8)
            painter.setFont(badge_font)
            fm_b = QFontMetrics(badge_font)
            badge_height = 18
            badge_gap = 4
            widths = [fm_b.horizontalAdvance(text) + 12 for text, _kind in badges]
            total_width = sum(widths) + badge_gap * (len(badges) - 1)
            badge_space = total_width + 20
            bx = rect.right() - 10 - total_width
            by = rect.center().y() - (badge_height // 2)
            for (badge_text, kind), bw in zip(badges, widths):
                badge_rect = QRect(bx, by, bw, badge_height)
                if kind == "active":
                    brush, border, foreground = "#1f3652", "#3c74b0", "#cfe3fc"
                elif kind == "mixed":
                    brush, border, foreground = "#2d2545", "#7058a8", "#e2d7ff"
                elif kind == "missing":
                    brush, border, foreground = "#3a2927", "#a85d4d", "#ffd5c9"
                else:
                    brush, border, foreground = "#232731", "#353c4a", "#9ca3af"
                painter.setBrush(QColor(brush))
                painter.setPen(QPen(QColor(border), 1))
                painter.drawRoundedRect(badge_rect, 6, 6)
                painter.setPen(QColor(foreground))
                painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
                bx += bw + badge_gap

        text_left = icon_x + 34
        text_right = rect.right() - max(10, badge_space)
        text_width = max(40, text_right - text_left)

        title_text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        is_user = bool(index.data(Qt.ItemDataRole.UserRole + 1))
        count = int(index.data(Qt.ItemDataRole.UserRole + 2) or 0)
        sub_text = str(index.data(Qt.ItemDataRole.UserRole + 11) or "")
        if not sub_text:
            if is_mixed:
                sub_text = f"{count} cursors"
            else:
                source_label = "User" if is_user else "System"
                sub_text = f"{source_label}  ·  {count} cursors"

        title_font = QFont(option.font)
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#f3f4f6"))
        elided_title = QFontMetrics(title_font).elidedText(title_text, Qt.TextElideMode.ElideRight, text_width)
        painter.drawText(QRect(text_left, rect.top() + 10, text_width, 19), Qt.AlignmentFlag.AlignVCenter, elided_title)

        sub_font = QFont(option.font)
        sub_font.setPointSize(9)
        sub_font.setBold(False)
        painter.setFont(sub_font)
        painter.setPen(QColor("#8b94a5"))
        elided_sub = QFontMetrics(sub_font).elidedText(sub_text, Qt.TextElideMode.ElideRight, text_width)
        painter.drawText(QRect(text_left, rect.top() + 32, text_width, 17), Qt.AlignmentFlag.AlignVCenter, elided_sub)

        if is_mixed:
            # Mixed is pinned separately from the ordinary pack list.  Use a
            # real divider rather than adding another descriptive label.
            divider_y = option.rect.bottom() - 1
            painter.setPen(QPen(QColor("#46505f"), 1))
            painter.drawLine(
                option.rect.left() + 12,
                divider_y,
                option.rect.right() - 12,
                divider_y,
            )

        painter.restore()


class ThemeLibraryList(QListWidget):
    """Library list with one explicit checkbox hit-area and toggle path."""

    def _checkbox_item_at(self, pos: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(pos)
        if item is None or item.data(Qt.ItemDataRole.UserRole + 5):
            return None
        row_rect = self.visualItemRect(item).adjusted(2, 2, -2, -2)
        cb_rect = ThemeItemDelegate._checkbox_rect(self.itemDelegate(), row_rect).adjusted(-4, -4, 4, 4)
        return item if cb_rect.contains(pos) else None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            item = self._checkbox_item_at(event.position().toPoint())
            if item is not None:
                # Keep the row stationary while the checkbox is pressed.  If
                # selection scrolls a partially visible row into view here,
                # the release event no longer lands on the same checkbox.
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            item = self._checkbox_item_at(event.position().toPoint())
            if item is not None:
                checked = (
                    Qt.CheckState.Unchecked
                    if item.checkState() == Qt.CheckState.Checked
                    else Qt.CheckState.Checked
                )
                item.setCheckState(checked)
                self.setCurrentItem(item)
                event.accept()
                return
        super().mouseReleaseEvent(event)


# Original channels and direct support. The VSThemes entry is explicitly a
# community/sample link, not a full-version download.
BLZ_KOFI_SHOP_URL = "https://ko-fi.com/blz_404/shop"
VS_THEMES_VIVIAN_URL = "https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html"
BLZ_DOWNLOAD_LINKS: tuple[tuple[str, str], ...] = (
    ("blz_link_x", "https://x.com/BLZ_pixel"),
    ("blz_link_pixiv", "https://www.pixiv.net/users/5180178"),
    ("blz_link_kofi_shop", BLZ_KOFI_SHOP_URL),
    ("blz_link_kofi", "https://ko-fi.com/blz_404"),
    ("blz_link_vsthemes", VS_THEMES_VIVIAN_URL),
)
BLZ_OFFICIAL_LINK_KEYS = frozenset({"blz_link_x", "blz_link_pixiv"})
BLZ_KOFI_LINK_KEYS = frozenset({"blz_link_kofi_shop", "blz_link_kofi"})
BLZ_VSTHEMES_LINK_KEYS = frozenset({"blz_link_vsthemes"})


class BlzGuideDialog(QDialog):
    """First-run guide: where to download BLZ cursor packs + how to import.

    Shown once on first launch (the owner persists ``blz_guide_seen`` when
    it closes) and re-openable any time from the library / tray.
    """

    def __init__(self, parent=None, i18n=None):
        super().__init__(parent)
        self.i18n = i18n
        self._translation_bindings: list[tuple[object, str]] = []
        self.setWindowTitle(self._tr("blz_guide_title"))
        self.setModal(False)
        self.resize(560, 0)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        intro = self._track_translation(QLabel(self._tr("blz_guide_intro")), "blz_guide_intro")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        ownership_note = self._track_translation(
            QLabel(self._tr("blz_guide_ownership_note")), "blz_guide_ownership_note"
        )
        ownership_note.setObjectName("mutedText")
        ownership_note.setWordWrap(True)
        layout.addWidget(ownership_note)

        def _section(key: str) -> None:
            lbl = self._track_translation(QLabel(self._tr(key)), key)
            lbl.setStyleSheet("font-weight: 600;")
            layout.addWidget(lbl)

        def _link_row(name_key: str, url: str) -> None:
            row = QHBoxLayout()
            text_col = QVBoxLayout()
            name_lbl = self._track_translation(QLabel(self._tr(name_key)), name_key)
            name_lbl.setStyleSheet("font-weight: 600;")
            desc_key = f"{name_key}_desc"
            desc_lbl = self._track_translation(QLabel(self._tr(desc_key)), desc_key)
            desc_lbl.setObjectName("mutedText")
            desc_lbl.setWordWrap(True)
            text_col.addWidget(name_lbl)
            text_col.addWidget(desc_lbl)
            row.addLayout(text_col, 1)
            button_key = "blz_guide_open"
            if name_key == "blz_link_vsthemes":
                button_key = "blz_link_vsthemes_button"
                btn_open = QPushButton(self._tr(button_key))
                btn_open.setObjectName("accentGhostBtn")
            elif name_key in BLZ_KOFI_LINK_KEYS:
                button_key = f"{name_key}_button"
                btn_open = QPushButton(self._tr(button_key))
                btn_open.setObjectName("primaryBtn" if name_key == "blz_link_kofi_shop" else "accentGhostBtn")
            else:
                btn_open = QPushButton(self._tr(button_key))
            self._track_translation(btn_open, button_key)
            btn_open.setToolTip(url)
            btn_open.clicked.connect(lambda _checked=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            row.addWidget(btn_open)
            layout.addLayout(row)

        for section, keys in (
            ("blz_section_kofi", BLZ_KOFI_LINK_KEYS),
            ("blz_section_third_party", BLZ_VSTHEMES_LINK_KEYS),
            ("blz_section_official", BLZ_OFFICIAL_LINK_KEYS),
        ):
            _section(section)
            for name_key, url in BLZ_DOWNLOAD_LINKS:
                if name_key in keys:
                    _link_row(name_key, url)

        howto = self._track_translation(QLabel(self._tr("blz_howto")), "blz_howto")
        howto.setWordWrap(True)
        layout.addWidget(howto)

        btn_close = self._track_translation(
            QPushButton(self._tr("blz_guide_close")), "blz_guide_close"
        )
        btn_close.setObjectName("accentGhostBtn")
        btn_close.clicked.connect(self.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        # Give word-wrapped descriptions enough initial height. With a zero
        # height, Qt can show the guide at minimumSizeHint and clip the text.
        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)
        self.resize(560, self.sizeHint().height())

    def _track_translation(self, widget, key: str):
        self._translation_bindings.append((widget, key))
        return widget

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self._tr("blz_guide_title"))
        for widget, key in self._translation_bindings:
            widget.setText(self._tr(key))

    def _tr(self, key: str, **kwargs) -> str:
        return self.i18n.tr(key, **kwargs) if self.i18n is not None else key


class MissingCursorImportDialog(QDialog):
    """A polished missing-cursor warning with an optional technical log."""

    def __init__(
        self,
        parent=None,
        i18n: Translator | None = None,
        pack_name: str = "",
        warnings: list[str] | None = None,
    ):
        super().__init__(parent)
        self.i18n = i18n or Translator("en")
        self.setWindowTitle(self._tr("missing_import_title"))
        self.setModal(True)
        self.setMinimumWidth(560)
        self.resize(560, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        # One cohesive panel keeps the missing-cursor message as the focus.
        panel = QFrame()
        panel.setObjectName("missingPanel")
        panel.setStyleSheet(
            "QFrame#missingPanel { background-color: #1d2026; "
            "border: 1px solid #343a46; border-radius: 12px; }"
        )
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 16, 18, 16)
        panel_layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        icon = QLabel("!")
        icon.setObjectName("missingIcon")
        icon.setFixedSize(38, 38)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setStyleSheet(
            "QLabel#missingIcon { background-color: #8a5a24; color: #fff7e6; "
            "border-radius: 19px; font-size: 21px; font-weight: 700; }"
        )
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel(self._tr("missing_import_title"))
        title.setObjectName("missingTitle")
        title.setWordWrap(True)
        title.setStyleSheet(
            "background-color: transparent; border: none; font-size: 19px; "
            "font-weight: 700; color: #f8fafc;"
        )
        title_col.addWidget(title)
        header.addLayout(title_col, 1)
        panel_layout.addLayout(header)

        summary = QLabel(self._tr("missing_import_summary"))
        summary.setObjectName("missingSummary")
        summary.setWordWrap(True)
        summary.setStyleSheet(
            "background-color: transparent; border: none; color: #d8dde6; font-size: 14px;"
        )
        panel_layout.addWidget(summary)

        self.details_button = QPushButton(self._tr("missing_import_show_log"))
        self.details_button.setObjectName("missingDetailsBtn")
        self.details_button.setCheckable(True)
        self.details_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.details_button.setStyleSheet(
            "QPushButton#missingDetailsBtn { background: transparent; border: none; "
            "color: #8cb8ea; padding: 4px 0; font-size: 12px; font-weight: 600; "
            "text-align: left; } "
            "QPushButton#missingDetailsBtn:hover { color: #b7d4ff; background-color: #232730; } "
            "QPushButton#missingDetailsBtn:pressed { color: #ffffff; background-color: #1e222a; }"
        )
        self.details_button.toggled.connect(self._toggle_log)
        panel_layout.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setObjectName("missingLog")
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumHeight(170)
        self.log_edit.setStyleSheet(
            "QPlainTextEdit#missingLog { background-color: #15181d; "
            "border: 1px solid #343a46; border-radius: 8px; color: #d8dde6; "
            "font-family: monospace; font-size: 12px; padding: 10px; }"
        )
        log_lines = [self._tr("missing_import_log_title"), ""]
        log_lines.extend(f"• {warning}" for warning in (warnings or []))
        self.log_edit.setPlainText("\n".join(log_lines))
        panel_layout.addWidget(self.log_edit)
        self.log_edit.hide()
        layout.addWidget(panel)

        # A single rounded label avoids nested-layout sizing artifacts while
        # keeping the sample-link disclaimer visually separate and explicit.
        badge = self._tr("missing_import_sample_badge")
        self.vivian_link = QLabel(
            f'<b style="color: #b7d4ff;">[{badge}]</b> '
            f'{self._tr("missing_import_trial_note")} '
            f'<a href="{VS_THEMES_VIVIAN_URL}" style="color: #8cb8ea;">'
            f'{self._tr("missing_import_vivian_link")}</a>'
        )
        self.vivian_link.setTextFormat(Qt.TextFormat.RichText)
        self.vivian_link.setOpenExternalLinks(True)
        self.vivian_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.vivian_link.setWordWrap(True)
        self.vivian_link.setObjectName("missingSampleLink")
        self.vivian_link.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.vivian_link.setStyleSheet(
            "QLabel#missingSampleLink { background-color: #1b1e24; "
            "border: 1px solid #2c313c; border-radius: 8px; padding: 10px 12px; "
            "color: #9ca3af; font-size: 12px; }"
        )
        self.vivian_link.setToolTip(VS_THEMES_VIVIAN_URL)
        layout.addWidget(self.vivian_link)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_close = QPushButton(self._tr("blz_guide_close"))
        btn_close.setObjectName("accentGhostBtn")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)
        # Recalculate after hiding the log so the first shown dialog is not clipped.
        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)
        layout.activate()
        self.adjustSize()
        self._fit_sample_link()
        self.adjustSize()

    def _fit_sample_link(self) -> None:
        """Use the wrapped label's actual width instead of its default size hint."""
        width = self.vivian_link.width()
        if width <= 0:
            return
        height = self.vivian_link.heightForWidth(width)
        if height > 0:
            self.vivian_link.setFixedHeight(max(44, height))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.layout().activate()
        self._fit_sample_link()
        self.adjustSize()

    def _tr(self, key: str, **kwargs) -> str:
        return self.i18n.tr(key, **kwargs)

    def _toggle_log(self, visible: bool) -> None:
        self.log_edit.setVisible(visible)
        self.details_button.setText(
            self._tr("missing_import_hide_log" if visible else "missing_import_show_log")
        )
        self.adjustSize()
        self._fit_sample_link()
        self.adjustSize()


class Win2xcurSetupDialog(QDialog):
    """In-app guide to install win2xcur (one-time prerequisite).

    Shows per-distro two-step install commands (system ImageMagick/pipx,
    then ``pipx install win2xcur``) with copy buttons, a Browse button for an
    already-installed binary, plus a Re-check button that rescans the known
    win2xcur locations immediately. On success ``win2xcur_path`` holds the
    executable and the dialog can be accepted via Continue.
    """

    def __init__(self, parent=None, i18n: Translator | None = None, error_detail: str | None = None):
        super().__init__(parent)
        self.i18n = i18n or Translator("en")
        self.win2xcur_path: Path | None = None
        self.setWindowTitle(self.i18n.tr("win2xcur_setup_title"))
        self.setModal(True)
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        intro = QLabel(self.i18n.tr("win2xcur_setup_intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        if IS_FLATPAK:
            flatpak_note = QLabel(self.i18n.tr("win2xcur_flatpak_unsupported"))
            flatpak_note.setWordWrap(True)
            flatpak_note.setStyleSheet("color: #d8b46c;")
            layout.addWidget(flatpak_note)

        self._error_lbl: QLabel | None = None
        if error_detail:
            self._error_lbl = QLabel(error_detail)
            self._error_lbl.setWordWrap(True)
            self._error_lbl.setStyleSheet("color: #e28a90;")
            layout.addWidget(self._error_lbl)

        distro_row = QHBoxLayout()
        distro_row.setSpacing(8)
        distro_row.addWidget(QLabel(self.i18n.tr("win2xcur_lbl_distro")))
        self.distro_combo = QComboBox()
        for distro_id in WIN2XCUR_DISTRO_IDS:
            self.distro_combo.addItem(self.i18n.tr(f"distro_{distro_id}"), distro_id)
        detected = distro_setup_key()
        detected_idx = self.distro_combo.findData(detected)
        if detected_idx >= 0:
            self.distro_combo.setCurrentIndex(detected_idx)
        self.distro_combo.currentIndexChanged.connect(self._update_commands)
        distro_row.addWidget(self.distro_combo, 1)
        layout.addLayout(distro_row)

        self.step1_lbl = QLabel(self.i18n.tr("win2xcur_step1"))
        layout.addWidget(self.step1_lbl)
        self.step1_edit = self._make_command_edit()
        layout.addWidget(self.step1_edit)
        row1 = QHBoxLayout()
        self.copy1_btn = QPushButton(self.i18n.tr("win2xcur_copy"))
        self.copy1_btn.clicked.connect(lambda _c=False: self._copy(self.step1_edit))
        row1.addStretch()
        row1.addWidget(self.copy1_btn)
        layout.addLayout(row1)

        self.step2_lbl = QLabel(self.i18n.tr("win2xcur_step2"))
        layout.addWidget(self.step2_lbl)
        self.step2_edit = self._make_command_edit()
        layout.addWidget(self.step2_edit)
        row2 = QHBoxLayout()
        self.copy2_btn = QPushButton(self.i18n.tr("win2xcur_copy"))
        self.copy2_btn.clicked.connect(lambda _c=False: self._copy(self.step2_edit))
        self.browse_btn = QPushButton(self.i18n.tr("win2xcur_browse"))
        self.browse_btn.clicked.connect(self._browse)
        row2.addStretch()
        row2.addWidget(self.browse_btn)
        row2.addWidget(self.copy2_btn)
        layout.addLayout(row2)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.recheck_btn = QPushButton(self.i18n.tr("win2xcur_recheck"))
        self.recheck_btn.clicked.connect(self.recheck)
        self.continue_btn = QPushButton(self.i18n.tr("win2xcur_continue"))
        self.continue_btn.setObjectName("primaryBtn")
        self.continue_btn.setEnabled(False)
        self.continue_btn.clicked.connect(self.accept)
        self.close_btn = QPushButton(self.i18n.tr("win2xcur_close"))
        self.close_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.recheck_btn)
        btn_row.addStretch()
        btn_row.addWidget(self.close_btn)
        btn_row.addWidget(self.continue_btn)
        layout.addLayout(btn_row)

        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)
        self._update_commands(self.distro_combo.currentIndex())

    @staticmethod
    def _make_command_edit() -> QPlainTextEdit:
        edit = QPlainTextEdit()
        edit.setReadOnly(True)
        edit.setMaximumHeight(52)
        edit.setStyleSheet("font-family: monospace; font-size: 12px;")
        return edit

    def _update_commands(self, _index: int = -1) -> None:
        distro_id = self.distro_combo.currentData() or "debian"
        step1, step2 = WIN2XCUR_SETUP_COMMANDS.get(distro_id, WIN2XCUR_SETUP_COMMANDS["debian"])
        self.step1_edit.setPlainText(step1)
        self.step2_edit.setPlainText(step2)

    def _copy(self, edit: QPlainTextEdit) -> None:
        QApplication.clipboard().setText(edit.toPlainText())
        self.status_lbl.setText(self.i18n.tr("win2xcur_copied"))
        btn = self.copy1_btn if edit is self.step1_edit else self.copy2_btn
        self._feedback.pulse(btn, "success")

    def _accept_path(self, path: Path, status_key: str) -> None:
        self.win2xcur_path = path
        self.status_lbl.setText(self.i18n.tr(status_key, path=str(path)))
        self.status_lbl.setStyleSheet("color: #54b882; font-weight: 600;")
        self.continue_btn.setEnabled(True)

    def _browse(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self, self.i18n.tr("win2xcur_browse_title"), str(Path.home() / ".local" / "bin"), "All files (*)"
        )
        if not chosen:
            return
        candidate = Path(chosen).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            self._accept_path(candidate, "win2xcur_found")
            return
        self.win2xcur_path = None
        self.continue_btn.setEnabled(False)
        self.status_lbl.setText(self.i18n.tr("win2xcur_browse_invalid"))
        self.status_lbl.setStyleSheet("color: #d8b46c;")

    def recheck(self) -> bool:
        """Rescan win2xcur locations now; unlock Continue when found."""
        found = find_win2xcur()
        if found is not None:
            self._accept_path(found, "win2xcur_found")
            self._feedback.pulse(self.recheck_btn, "success")
            return True
        self.win2xcur_path = None
        self.continue_btn.setEnabled(False)
        searched = ", ".join(["$PATH", *[str(p) for p in win2xcur_search_paths()]])
        self.status_lbl.setText(self.i18n.tr("win2xcur_not_found_yet", paths=searched))
        self.status_lbl.setStyleSheet("color: #d8b46c;")
        self._feedback.pulse(self.recheck_btn, "info")
        return False


class _BackgroundTask(QThread):
    """Run a callable on a worker thread with progress + cancellation.

    ``fn`` receives a ``progress(percent, message)`` callable it may invoke
    from the worker thread; the callable raises
    :class:`WindowsImportCancelled` (or any exception, treated as cancel when
    cancellation was requested) once :meth:`request_cancel` was called.
    """

    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel_requested = False

    def request_cancel(self) -> None:
        self._cancel_requested = True

    def is_cancel_requested(self) -> bool:
        return self._cancel_requested

    def _progress(self, percent: int, message: str) -> None:
        if self._cancel_requested:
            raise WindowsImportCancelled(message)
        self.progressChanged.emit(int(percent), str(message))

    progressChanged = Signal(int, str)

    def run(self) -> None:
        try:
            result = self._fn(self._progress)
        except WindowsImportCancelled:
            self.cancelled.emit()
            return
        except Exception as exc:  # worker must never die silently
            if self._cancel_requested:
                self.cancelled.emit()
            else:
                self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class _UpdateCheckTask(QThread):
    """Perform the GitHub release request without blocking the UI thread."""

    succeeded = Signal(object)
    failed = Signal(str)

    def run(self) -> None:
        try:
            self.succeeded.emit(check_latest_release())
        except Exception as exc:  # network errors should never crash the app
            self.failed.emit(str(exc))


class _UpdateDownloadTask(QThread):
    """Download and verify a GitHub installer without blocking the UI."""

    succeeded = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, asset: dict):
        super().__init__()
        self._asset = asset

    def run(self) -> None:
        try:
            path = download_release_installer(
                self._asset, progress=lambda received, total: self.progress.emit(received, total)
            )
            self.succeeded.emit(str(path))
        except Exception as exc:
            self.failed.emit(str(exc))


_ACTIVE_UPDATE_TASKS: set[QThread] = set()


def _release_update_check_task(task: QThread) -> None:
    # Keep a task alive if the main window is closed during its bounded request.
    _ACTIVE_UPDATE_TASKS.discard(task)
    task.deleteLater()


class _PreviewDecodeSignals(QObject):
    # (generation, index, payload-dict, [(QImage, xhot, yhot, delay), ...])
    decoded = Signal(int, int, object, object)


class _PreviewDecodeTask(QRunnable):
    """Decode one tile's Xcursor frames (QImage only) off the GUI thread."""

    def __init__(self, signals: _PreviewDecodeSignals, generation: int, index: int,
                 payload: dict, cursor_path: Path, preferred_size: int,
                 cancel_event: threading.Event | None = None):
        super().__init__()
        self._signals = signals
        self._generation = generation
        self._index = index
        self._payload = payload
        self._cursor_path = cursor_path
        self._preferred_size = preferred_size
        self._cancel_event = cancel_event

    def _cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    def run(self) -> None:
        if self._cancelled():
            return
        try:
            if self._cancel_event is None:
                frames = get_cached_xcursor_images(self._cursor_path, self._preferred_size)
            else:
                frames = get_cached_xcursor_images(
                    self._cursor_path,
                    self._preferred_size,
                    should_cancel=self._cancelled,
                )
        except Exception:
            frames = []
        if not self._cancelled():
            self._signals.decoded.emit(self._generation, self._index, self._payload, frames)


class _ThumbnailPrimeSignals(QObject):
    primed = Signal(str)  # theme path


class _ThumbnailPrimeTask(QRunnable):
    def __init__(self, signals: _ThumbnailPrimeSignals, theme_path: Path, size: int = 26,
                 cancel_event: threading.Event | None = None):
        super().__init__()
        self._signals = signals
        self._theme_path = theme_path
        self._size = size
        self._cancel_event = cancel_event

    def _cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    def run(self) -> None:
        if self._cancelled():
            return
        try:
            if self._cancel_event is None:
                prime_thumbnail_cache(self._theme_path, self._size)
            else:
                prime_thumbnail_cache(
                    self._theme_path, self._size, should_cancel=self._cancelled
                )
        except Exception:
            pass
        if not self._cancelled():
            self._signals.primed.emit(str(self._theme_path))


class CheckerboardCanvas(QLabel):
    """Preview tile that paints one cursor frame on a checkerboard.

    Preview is click-driven: hovering a tile installs nothing. A per-widget
    cursor only covered the tile itself, so the pointer fell back to the
    desktop default (Adwaita on Linux) as soon as it left the tile. The
    owning ``CursorPreviewWidget`` now applies one application-wide override
    cursor, and this widget only paints visual state (hover highlight and the
    ring around the cursor currently being previewed).
    """

    def __init__(self, size: int = 50):
        super().__init__()
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)
        self._pixmap: QPixmap | None = None
        self._xhot = 0
        self._yhot = 0
        self._light_bg = False
        self._hovering = False
        self._preview_active = False

    def set_light_background(self, light: bool) -> None:
        self._light_bg = light
        self.update()

    def set_preview_active(self, active: bool) -> None:
        """Mark the tile whose cursor is currently previewed app-wide."""
        if self._preview_active == active:
            return
        self._preview_active = active
        self.update()

    def _scaled_for_display(self) -> tuple[QPixmap | None, int, int]:
        """Return (pixmap, xhot, yhot) exactly as painted: fit tile, scale hotspot."""
        if self._pixmap is None or self._pixmap.isNull():
            return None, 0, 0
        max_dim = max(1, self.width() - 10)
        src_w, src_h = self._pixmap.width(), self._pixmap.height()
        if src_w <= max_dim and src_h <= max_dim:
            return self._pixmap, self._xhot, self._yhot
        scaled = self._pixmap.scaled(
            max_dim, max_dim,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        hx = int(round(self._xhot * scaled.width() / max(1, src_w)))
        hy = int(round(self._yhot * scaled.height() / max(1, src_h)))
        hx = max(0, min(hx, scaled.width() - 1))
        hy = max(0, min(hy, scaled.height() - 1))
        return scaled, hx, hy

    def cursor_for_display(self) -> QCursor | None:
        """Build a native cursor from the frame currently painted on the tile.

        The tile paints a scaled copy of the decoded frame, so the preview
        cursor must be built from that *same* scaled image with a
        proportionally scaled hotspot; handing Qt the full-size pixmap and
        hotspot produced an oversized, offset cursor.
        """
        pixmap, hx, hy = self._scaled_for_display()
        if pixmap is None or pixmap.isNull():
            return None
        # QCursor images want unpremultiplied ARGB32; Xcursor frames arrive
        # premultiplied, which some compositors render with dark fringes.
        image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
        if image.isNull():
            return None
        cursor_pix = QPixmap.fromImage(image)
        if cursor_pix.isNull():
            return None
        # Hand Qt a 1:1 image: the tile already scaled for the current screen.
        # A device-pixel-ratio tag here made some Linux compositors reject the
        # image, which is what fell back to the default Adwaita pointer.
        cursor_pix.setDevicePixelRatio(1.0)
        hx = max(0, min(int(hx), max(0, cursor_pix.width() - 1)))
        hy = max(0, min(int(hy), max(0, cursor_pix.height() - 1)))
        return QCursor(cursor_pix, hx, hy)

    def set_cursor_frame(self, pixmap: QPixmap | None, xhot: int = 0, yhot: int = 0) -> None:
        self._pixmap = pixmap
        self._xhot = xhot
        self._yhot = yhot
        self.update()

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovering = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovering = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        tile = 7
        if self._light_bg:
            c1, c2, border = QColor("#e5e7eb"), QColor("#d6dae2"), QColor("#9ca3af")
        else:
            c1, c2, border = QColor("#191c22"), QColor("#20242c"), QColor("#303642")

        for y in range(0, self.height(), tile):
            for x in range(0, self.width(), tile):
                painter.fillRect(x, y, tile, tile, c1 if ((x // tile + y // tile) % 2 == 0) else c2)

        painter.setPen(border)
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)

        scaled, _hx, _hy = self._scaled_for_display()
        if scaled is not None and not scaled.isNull():
            px = (self.width() - scaled.width()) // 2
            py = (self.height() - scaled.height()) // 2
            painter.drawPixmap(px, py, scaled)

        # Click affordance without touching the native cursor: the tile under
        # the pointer gets a soft ring, the previewed tile a solid one.
        if self._preview_active:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#3584e4"), 2))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)
        elif self._hovering:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(53, 132, 228, 120), 1))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)
        painter.end()


class CursorPreviewWidget(QFrame):
    """Displays static and animated Xcursor previews with Dark/Light switch & parent fallback.

    Previewing is click-driven: clicking a tile installs one
    application-wide override cursor with that tile's image, clicking another
    tile switches to it, and any other click (or Escape) restores the normal
    pointer.  Hovering never changes the cursor, so the pointer can no longer
    snap back to the desktop default (Adwaita on Linux) while it moves between
    tiles or leaves the preview.
    """

    mappingChanged = Signal(str, str)
    restoreRequested = Signal()
    # Emitted whenever a tile preview cursor is (re)applied, so the window can
    # show the one-time "click to dismiss" hint and mirror the preview on the
    # desktop.
    previewCursorActivated = Signal(str)
    # Emitted once when the app-wide preview cursor is removed.
    previewCursorReleased = Signal()

    def __init__(self, i18n: Translator, inherit_enabled: bool = True):
        super().__init__()
        self.setObjectName("card")
        self.i18n = i18n
        self._inherit_enabled = inherit_enabled
        self._current_theme_path: Path | None = None
        self._current_size = 32
        self._tiles: list[tuple[CheckerboardCanvas, QLabel]] = []
        self._tile_widgets: list[QWidget] = []
        self._tile_cursor_names: list[str] = []
        self._cursor_files: dict[str, tuple[Path, str]] = {}
        self._mappings: dict[str, str] = {}
        self._animations: list[tuple[int, list[tuple[QPixmap, int, int, int]]]] = []
        self._frame_idx = 0
        # Async decode state: generation discards stale worker results when
        # the user switches theme/size before decoding finished.
        self._generation = 0
        self._pending_decodes = 0
        self._blocking_decode = False
        self._decode_cancel_event = threading.Event()
        self._decode_requests: dict[int, int] = {}
        self._next_decode_request = 0
        self._deferred_decodes: list[tuple[int, str, str]] = []
        self._loaded_key: tuple | None = None
        self._suspended = False
        # No QObject parent: a running QRunnable can outlive the widget during
        # teardown.  The pool is explicitly cancelled before the widget dies.
        self._decode_signals = _PreviewDecodeSignals()
        self._decode_signals.decoded.connect(self._on_tile_decoded)
        self._decode_pool = QThreadPool(self)
        self._decode_pool.setMaxThreadCount(2)
        self._compact_mode = False
        # App-wide preview cursor state (see class docstring).
        self._preview_cursor_active = False
        self._active_tile_index: int | None = None
        self._override_applied = False
        self._swallow_release = False
        app = QApplication.instance()
        if app is not None:
            # Watches the whole application so the preview cursor can be
            # switched/dismissed from anywhere, not just inside the tiles.
            app.installEventFilter(self)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 16)
        outer.setSpacing(14)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        self.title_lbl = QLabel(i18n.tr("preview_title"))
        self.title_lbl.setObjectName("sectionTitle")

        self.anim_badge = QLabel(i18n.tr("preview_anim_badge"))
        self.anim_badge.setObjectName("animatedBadge")
        self.anim_badge.setVisible(False)

        bg_seg = QFrame()
        bg_seg.setObjectName("segmentedControl")
        seg_lay = QHBoxLayout(bg_seg)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)
        self._bg_group = QButtonGroup(self)
        self._bg_group.setExclusive(True)

        self.btn_bg_dark = QPushButton(i18n.tr("dark"))
        self.btn_bg_dark.setObjectName("segBtn")
        self.btn_bg_dark.setCheckable(True)
        self.btn_bg_dark.setChecked(True)

        self.btn_bg_light = QPushButton(i18n.tr("preview_light_bg"))
        self.btn_bg_light.setObjectName("segBtn")
        self.btn_bg_light.setCheckable(True)

        self._bg_group.addButton(self.btn_bg_dark, 0)
        self._bg_group.addButton(self.btn_bg_light, 1)
        seg_lay.addWidget(self.btn_bg_dark)
        seg_lay.addWidget(self.btn_bg_light)
        self.btn_bg_light.toggled.connect(self._toggle_bg)

        self.inherit_toggle = QCheckBox(i18n.tr("preview_inherit_chk"))
        self.inherit_toggle.setChecked(inherit_enabled)
        self.inherit_toggle.setStyleSheet("font-size: 12px; color: #9ca3af;")
        self.inherit_toggle.toggled.connect(self._on_inherit_toggled)

        self.restore_btn = QPushButton(i18n.tr("preview_restore"))
        self.restore_btn.setToolTip(i18n.tr("preview_restore_hint"))
        self.restore_btn.clicked.connect(self.restore_original)

        header_row.addWidget(self.title_lbl)
        header_row.addWidget(self.anim_badge)
        header_row.addStretch()
        header_row.addWidget(self.restore_btn)
        header_row.addWidget(bg_seg)
        header_row.addWidget(self.inherit_toggle)
        outer.addLayout(header_row)

        well = QFrame()
        well.setObjectName("previewWell")
        well_lay = QVBoxLayout(well)
        well_lay.setContentsMargins(10, 10, 10, 10)
        well_lay.setSpacing(8)

        selection_row = QHBoxLayout()
        selection_row.setContentsMargins(8, 8, 8, 8)
        selection_row.setSpacing(8)

        target_col = QVBoxLayout()
        target_col.setSpacing(6)
        target_col.addStretch(1)
        self.target_label = QLabel(i18n.tr("preview_cursor_type"))
        self.target_label.setStyleSheet("font-size: 11px; color: #7f8794;")
        self.target_selector = QComboBox()
        self.target_selector.setEditable(True)
        self.target_selector.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.target_selector.setMaximumHeight(34)
        self.target_selector.setMaximumWidth(220)
        self.target_selector.setMinimumContentsLength(8)
        self.target_selector.setMaxVisibleItems(8)
        self.target_selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target_selector.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.target_selector.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.target_selector.completer().setMaxVisibleItems(8)
        self.target_selector.lineEdit().setClearButtonEnabled(True)
        self.target_selector.lineEdit().setPlaceholderText(i18n.tr("preview_search"))
        self.target_selector.setToolTip(i18n.tr("preview_cursor_type_hint"))
        self.target_selector.currentIndexChanged.connect(self._on_target_changed)
        target_col.addWidget(self.target_label)
        target_col.addWidget(self.target_selector)
        target_col.addStretch(1)
        selection_row.addLayout(target_col, 1)

        source_col = QVBoxLayout()
        source_col.setSpacing(6)
        source_col.addStretch(1)
        self.source_label = QLabel(i18n.tr("preview_use_cursor"))
        self.source_label.setStyleSheet("font-size: 11px; color: #7f8794;")
        self.source_selector = QComboBox()
        self.source_selector.setEditable(True)
        self.source_selector.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.source_selector.setMaximumHeight(34)
        self.source_selector.setMaximumWidth(220)
        self.source_selector.setMinimumContentsLength(8)
        self.source_selector.setMaxVisibleItems(8)
        self.source_selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.source_selector.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.source_selector.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.source_selector.completer().setMaxVisibleItems(8)
        self.source_selector.lineEdit().setClearButtonEnabled(True)
        self.source_selector.lineEdit().setPlaceholderText(i18n.tr("preview_search"))
        self.source_selector.setToolTip(i18n.tr("preview_use_cursor_hint"))
        self.source_selector.currentIndexChanged.connect(self._on_source_changed)
        source_col.addWidget(self.source_label)
        source_col.addWidget(self.source_selector)
        source_col.addStretch(1)
        selection_row.addLayout(source_col, 1)

        self.default_btn = QPushButton(i18n.tr("preview_default"))
        self.default_btn.setMaximumHeight(34)
        self.default_btn.setMaximumWidth(120)
        self.default_btn.setToolTip(i18n.tr("preview_default_hint"))
        self.default_btn.clicked.connect(self.restore_selected_cursor)
        self.default_btn.setEnabled(False)
        selection_row.addWidget(self.default_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

        well_lay.addLayout(selection_row)

        self._preview_content = QWidget()
        self._preview_grid = QGridLayout(self._preview_content)
        self._preview_grid.setContentsMargins(8, 8, 8, 8)
        self._preview_grid.setSpacing(14)

        self._preview_scroll = QScrollArea()
        self._preview_scroll.setWidgetResizable(True)
        self._preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._preview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._preview_scroll.setMinimumHeight(200)
        self._preview_scroll.setWidget(self._preview_content)
        self._preview_scroll.verticalScrollBar().valueChanged.connect(
            lambda _value: self._drain_deferred_decodes()
        )
        well_lay.addWidget(self._preview_scroll, 1)

        self.hint_lbl = QLabel(i18n.tr("preview_hint"))
        self.hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_lbl.setStyleSheet("font-size: 11px; color: #6e7685; padding: 4px 0;")
        well_lay.addWidget(self.hint_lbl)

        outer.addWidget(well, 1)

        # Keep the layout handles together so compact mode can adjust spacing
        # without changing the preview's behavior or signal wiring.
        self._outer_layout = outer
        self._header_row = header_row
        self._well_layout = well_lay
        self._selection_row = selection_row
        self._target_col = target_col
        self._source_col = source_col

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._advance_animation)
        self._feedback = ButtonFeedbackController(self)
        self._feedback.attach(self)

    def retranslate_ui(self) -> None:
        """Refresh preview controls and labels without rebuilding decoded frames."""
        self.title_lbl.setText(self.i18n.tr("preview_title"))
        self.anim_badge.setText(self.i18n.tr("preview_anim_badge"))
        self.btn_bg_dark.setText(self.i18n.tr("dark"))
        self.btn_bg_light.setText(self.i18n.tr("preview_light_bg"))
        self.inherit_toggle.setText(self.i18n.tr("preview_inherit_chk"))
        self.restore_btn.setText(self.i18n.tr("preview_restore"))
        self.restore_btn.setToolTip(self.i18n.tr("preview_restore_hint"))
        self.target_label.setText(self.i18n.tr("preview_cursor_type"))
        self.source_label.setText(self.i18n.tr("preview_use_cursor"))
        self._update_hint()
        self.target_selector.setToolTip(self.i18n.tr("preview_cursor_type_hint"))
        self.source_selector.setToolTip(self.i18n.tr("preview_use_cursor_hint"))
        self.target_selector.lineEdit().setPlaceholderText(self.i18n.tr("preview_search"))
        self.source_selector.lineEdit().setPlaceholderText(self.i18n.tr("preview_search"))
        self.default_btn.setText(self.i18n.tr("preview_default"))
        self.default_btn.setToolTip(self.i18n.tr("preview_default_hint"))

        for selector in (self.target_selector, self.source_selector):
            current_data = selector.currentData()
            line_text = selector.lineEdit().text()
            index = selector.currentIndex()
            selected_item_text = selector.itemText(index) if index >= 0 else ""
            is_editing_search = line_text != selected_item_text
            was_blocked = selector.blockSignals(True)
            for index in range(selector.count()):
                name = selector.itemData(index)
                if isinstance(name, str):
                    selector.setItemText(index, self._cursor_option_label(name))
            if is_editing_search:
                selector.lineEdit().setText(line_text)
            elif isinstance(current_data, str):
                current_index = selector.findData(current_data)
                if current_index >= 0:
                    selector.setCurrentIndex(current_index)
            selector.blockSignals(was_blocked)
            selector.lineEdit().setCursorPosition(0)

        for name, (_canvas, label) in zip(self._tile_cursor_names, self._tiles):
            label.setText(self._cursor_option_label(name))

    def _arrange_preview_tiles(self) -> None:
        """Wrap tiles for the available preview width without losing widgets."""
        while self._preview_grid.count():
            self._preview_grid.takeAt(0)
        columns = 4 if self._compact_mode else 6
        for index, tile in enumerate(self._tile_widgets):
            self._preview_grid.addWidget(tile, index // columns, index % columns)
        QTimer.singleShot(0, self._drain_deferred_decodes)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._suspended and self.parent() is None:
            self.set_suspended(False)
        QTimer.singleShot(0, self._drain_deferred_decodes)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._drain_deferred_decodes)

    def set_compact_density(self, compact: bool) -> None:
        """Use a shorter preview and tighter inner spacing in narrow windows."""
        self._compact_mode = compact
        self.setMinimumHeight(250 if compact else 280)
        self._preview_scroll.setMinimumHeight(90 if compact else 120)

        outer_margins = (14, 12, 14, 10) if compact else (20, 18, 20, 16)
        well_margins = (6, 6, 6, 6) if compact else (10, 10, 10, 10)
        selection_margins = (4, 4, 4, 4) if compact else (8, 8, 8, 8)
        grid_margins = (2, 2, 2, 2) if compact else (8, 8, 8, 8)
        self._outer_layout.setContentsMargins(*outer_margins)
        self._outer_layout.setSpacing(8 if compact else 14)
        self._header_row.setSpacing(8 if compact else 12)
        self._well_layout.setContentsMargins(*well_margins)
        self._well_layout.setSpacing(4 if compact else 8)
        self._selection_row.setContentsMargins(*selection_margins)
        self._selection_row.setSpacing(6 if compact else 8)
        self._target_col.setSpacing(4 if compact else 6)
        self._source_col.setSpacing(4 if compact else 6)
        self._preview_grid.setContentsMargins(*grid_margins)
        self._preview_grid.setSpacing(10 if compact else 14)
        self._arrange_preview_tiles()

    def _toggle_bg(self, light_checked: bool) -> None:
        for canvas, _label in self._tiles:
            canvas.set_light_background(light_checked)

    # --- Click-driven preview cursor ---------------------------------------
    def is_preview_cursor_active(self) -> bool:
        return self._preview_cursor_active

    def _update_hint(self) -> None:
        if not hasattr(self, "hint_lbl"):
            return
        key = "preview_hint_active" if self._preview_cursor_active else "preview_hint"
        self.hint_lbl.setText(self.i18n.tr(key))

    def _tile_index_for(self, widget: QWidget | None) -> int | None:
        """Return the preview tile that owns ``widget`` (canvas, label or tile)."""
        node = widget
        while node is not None:
            for index, tile in enumerate(self._tile_widgets):
                if node is tile:
                    return index
            node = node.parentWidget()
        return None

    def _apply_override_cursor(self, cursor: QCursor) -> None:
        if self._override_applied:
            QApplication.changeOverrideCursor(cursor)
            return
        QApplication.setOverrideCursor(cursor)
        self._override_applied = True

    def refresh_preview_cursor(self) -> None:
        """Re-apply the preview cursor for the active tile's current frame."""
        if not self._preview_cursor_active:
            return
        index = self._active_tile_index
        if index is None or not 0 <= index < len(self._tiles):
            self.dismiss_preview_cursor()
            return
        cursor = self._tiles[index][0].cursor_for_display()
        if cursor is not None:
            self._apply_override_cursor(cursor)

    def active_preview_cursor_path(self) -> Path | None:
        """Return the cursor file shown by the active preview tile, if any."""
        index = self._active_tile_index
        if index is None or not 0 <= index < len(self._tile_cursor_names):
            return None
        name = self._tile_cursor_names[index]
        source = self._mappings.get(name, name)
        info = self._cursor_files.get(source)
        return info[0] if info else None

    def activate_preview_cursor(self, index: int) -> bool:
        """Show ``index``'s cursor for the whole app; any click dismisses it."""
        if not 0 <= index < len(self._tiles):
            return False
        canvas = self._tiles[index][0]
        cursor = canvas.cursor_for_display()
        if cursor is None:
            return False
        if (
            self._active_tile_index is not None
            and self._active_tile_index < len(self._tiles)
        ):
            self._tiles[self._active_tile_index][0].set_preview_active(False)
        self._active_tile_index = index
        self._preview_cursor_active = True
        canvas.set_preview_active(True)
        self._apply_override_cursor(cursor)
        self._update_hint()
        name = self._tile_cursor_names[index] if index < len(self._tile_cursor_names) else ""
        self.previewCursorActivated.emit(name)
        return True

    def dismiss_preview_cursor(self) -> None:
        """Restore the normal pointer and clear the active tile ring."""
        was_active = self._preview_cursor_active
        index = self._active_tile_index
        if index is not None and 0 <= index < len(self._tiles):
            self._tiles[index][0].set_preview_active(False)
        self._active_tile_index = None
        self._preview_cursor_active = False
        self._swallow_release = False
        if self._override_applied:
            self._override_applied = False
            QApplication.restoreOverrideCursor()
        if hasattr(self, "hint_lbl"):
            self._update_hint()
        if was_active:
            self.previewCursorReleased.emit()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Turn preview clicks into app-wide cursor preview without extra UI.

        Clicks land here before any widget sees them, so a click that only
        dismisses (or starts) the preview never triggers the widget underneath.
        """
        etype = event.type()
        if etype == QEvent.Type.KeyPress:
            key = event.key() if hasattr(event, "key") else None
            if self._preview_cursor_active and key == Qt.Key.Key_Escape:
                self.dismiss_preview_cursor()
                return True
            return False
        if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            widget = watched if isinstance(watched, QWidget) else None
            if widget is None:
                return False
            index = self._tile_index_for(widget)
            if self._preview_cursor_active:
                # Any click removes the preview; a click on a different tile
                # switches to that tile's cursor in the same gesture.
                if index is None or index == self._active_tile_index:
                    self.dismiss_preview_cursor()
                else:
                    self.activate_preview_cursor(index)
                self._swallow_release = event.button() == Qt.MouseButton.LeftButton
                return True
            if index is not None and event.button() == Qt.MouseButton.LeftButton:
                self._swallow_release = self.activate_preview_cursor(index)
                return self._swallow_release
            return False
        if etype == QEvent.Type.MouseButtonRelease and self._swallow_release:
            self._swallow_release = False
            return True
        return False

    def _on_inherit_toggled(self, checked: bool) -> None:
        self._inherit_enabled = checked
        if self._current_theme_path is not None:
            self.load_theme(self._current_theme_path, self._current_size, self._mappings)

    def _cancel_pending_decodes(self) -> None:
        """Cancel queued work and cooperatively stop running decode workers."""
        self._decode_cancel_event.set()
        self._decode_pool.clear()
        self._decode_cancel_event = threading.Event()
        self._pending_decodes = 0
        self._decode_requests.clear()
        self._deferred_decodes.clear()

    def clear_preview(self) -> None:
        # The previewed cursor belongs to the tiles being dropped below.
        self.dismiss_preview_cursor()
        self._generation += 1
        self._cancel_pending_decodes()
        self._loaded_key = None
        self._anim_timer.stop()
        self._animations.clear()
        self.anim_badge.setVisible(False)
        while self._preview_grid.count():
            item = self._preview_grid.takeAt(0)
            tile = item.widget()
            if tile is not None:
                tile.deleteLater()
        self._tiles.clear()
        self._tile_widgets.clear()
        self._tile_cursor_names.clear()
        self._cursor_files.clear()
        for selector in (self.target_selector, self.source_selector):
            selector.blockSignals(True)
            selector.clear()
            selector.blockSignals(False)
            selector.setEnabled(False)
        self._preview_scroll.verticalScrollBar().setValue(0)
        self.default_btn.setEnabled(False)

    def set_suspended(self, suspended: bool, *, reload: bool = True) -> None:
        """Release preview resources while hidden and reload only on return."""
        if self._suspended == suspended:
            return
        self._suspended = suspended
        if suspended:
            self.clear_preview()
        elif reload and self._current_theme_path is not None:
            self.load_theme(
                self._current_theme_path,
                self._current_size,
                self._mappings,
                force=True,
            )

    def shutdown(self) -> None:
        """Stop timers/work before the owning window is destroyed."""
        self._suspended = True
        self.dismiss_preview_cursor()
        if hasattr(self, "_feedback"):
            self._feedback.stop_all()
        self.clear_preview()
        self._decode_pool.clear()

    def load_theme(
        self,
        theme_path: Path,
        preferred_size: int = 32,
        mappings: dict[str, str] | None = None,
        *,
        blocking: bool = False,
        force: bool = False,
    ) -> None:
        theme_path = Path(theme_path)
        mappings = dict(mappings or {})
        load_key = (
            str(theme_path),
            int(preferred_size),
            tuple(sorted(mappings.items())),
            bool(self._inherit_enabled),
            bool(blocking),
        )
        if self._suspended:
            # Remember the request, but do not decode until the window is shown.
            self._current_theme_path = theme_path
            self._current_size = preferred_size
            self._mappings = mappings
            self.clear_preview()
            return
        if not force and load_key == self._loaded_key:
            return

        # blocking=True decodes tiles synchronously (tests / tiny themes);
        # the UI path stays async so selecting a heavy theme never freezes.
        self._blocking_decode = blocking
        selected_target = self.target_selector.currentData()
        self._current_theme_path = theme_path
        self._current_size = preferred_size
        self._mappings = mappings
        self.clear_preview()
        self._loaded_key = load_key
        self._frame_idx = 0

        cursors_dir = theme_path / "cursors"
        if not cursors_dir.is_dir():
            self._loaded_key = None
            return

        chain = resolve_theme_inheritance_chain(theme_path) if self._inherit_enabled else [theme_path]
        for dir_idx, theme_dir in enumerate(chain):
            cursor_dir = theme_dir / "cursors"
            if not cursor_dir.is_dir():
                continue
            try:
                entries = sorted(cursor_dir.iterdir(), key=lambda path: path.name)
            except OSError:
                continue
            for path in entries:
                if path.is_file():
                    self._cursor_files.setdefault(
                        path.name, (path, "" if dir_idx == 0 else theme_dir.name)
                    )

        self._mappings = {
            target: source
            for target, source in self._mappings.items()
            if target in self._cursor_files and source in self._cursor_files and target != source
        }
        if not isinstance(selected_target, str) or selected_target not in self._cursor_files:
            selected_target = next(iter(sorted(self._cursor_files)), None)
        selected_source = (
            self._mappings.get(selected_target, selected_target)
            if isinstance(selected_target, str)
            else None
        )

        for index, name in enumerate(sorted(self._cursor_files)):
            tile = QWidget()
            cell = QVBoxLayout(tile)
            cell.setContentsMargins(4, 4, 4, 4)
            cell.setSpacing(6)
            cell.setAlignment(Qt.AlignmentFlag.AlignCenter)

            canvas = CheckerboardCanvas(56)
            canvas.set_light_background(self.btn_bg_light.isChecked())
            label = QLabel(self._cursor_option_label(name))
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMaximumWidth(112)
            label.setStyleSheet("font-size: 11px; color: #9ca3af;")
            cell.addWidget(canvas, alignment=Qt.AlignmentFlag.AlignCenter)
            cell.addWidget(label, alignment=Qt.AlignmentFlag.AlignCenter)

            self._tile_widgets.append(tile)
            self._tiles.append((canvas, label))
            self._tile_cursor_names.append(name)
            source = self._mappings.get(name, name)
            if self._blocking_decode or self._tile_should_decode(index):
                self._load_tile_cursor(index, name, source, restart_timer=False)
            else:
                self._deferred_decodes.append((index, name, source))
        self._arrange_preview_tiles()
        QTimer.singleShot(0, self._drain_deferred_decodes)
        self.target_selector.blockSignals(True)
        self.source_selector.blockSignals(True)
        for name in sorted(self._cursor_files):
            option = self._cursor_option_label(name)
            self.target_selector.addItem(option, name)
            self.source_selector.addItem(option, name)
        target_index = self.target_selector.findData(selected_target)
        source_index = self.source_selector.findData(selected_source)
        self.target_selector.setCurrentIndex(target_index)
        self.source_selector.setCurrentIndex(source_index)
        self.target_selector.blockSignals(False)
        self.source_selector.blockSignals(False)
        # Editable combo boxes otherwise scroll to the cursor at the end of
        # the text, hiding the beginning when the compact layout is narrow.
        self.target_selector.lineEdit().setCursorPosition(0)
        self.source_selector.lineEdit().setCursorPosition(0)
        self.target_selector.setEnabled(bool(self._cursor_files))
        self.source_selector.setEnabled(bool(self._cursor_files))
        self.default_btn.setEnabled(bool(self._cursor_files))
        self._restart_animation()

    def _cursor_option_label(self, name: str) -> str:
        key = CURSOR_FRIENDLY_TRANSLATION_KEYS.get(name)
        friendly = self.i18n.tr(key) if key else CURSOR_FRIENDLY_NAMES.get(name, name)
        return friendly if friendly == name else f"{friendly} ({name})"

    def _on_target_changed(self, _index: int) -> None:
        target = self.target_selector.currentData()
        if not isinstance(target, str) or target not in self._cursor_files:
            self.default_btn.setEnabled(False)
            return
        source = self._mappings.get(target, target)
        source_index = self.source_selector.findData(source)
        self.source_selector.blockSignals(True)
        self.source_selector.setCurrentIndex(source_index)
        self.source_selector.blockSignals(False)
        self.source_selector.lineEdit().setCursorPosition(0)
        self.target_selector.lineEdit().setCursorPosition(0)
        self.default_btn.setEnabled(True)

    def _on_source_changed(self, _index: int) -> None:
        self.source_selector.lineEdit().setCursorPosition(0)
        target = self.target_selector.currentData()
        source = self.source_selector.currentData()
        if isinstance(target, str) and isinstance(source, str):
            self._on_mapping_changed(target, source)

    def _on_mapping_changed(self, target: str, source: str) -> None:
        if source == target:
            self._mappings.pop(target, None)
        else:
            self._mappings[target] = source
        if self._current_theme_path is not None:
            self._loaded_key = (
                str(self._current_theme_path),
                int(self._current_size),
                tuple(sorted(self._mappings.items())),
                bool(self._inherit_enabled),
                bool(self._blocking_decode),
            )

        try:
            target_index = self._tile_cursor_names.index(target)
        except ValueError:
            target_index = -1
        if target_index >= 0:
            self._load_tile_cursor(target_index, target, source)
        self.default_btn.setEnabled(True)
        self.mappingChanged.emit(target, source)

    def restore_selected_cursor(self) -> None:
        target = self.target_selector.currentData()
        if isinstance(target, str) and target in self._cursor_files:
            source_index = self.source_selector.findData(target)
            if source_index >= 0:
                self.source_selector.setCurrentIndex(source_index)
                self._feedback.pulse(self.default_btn, "info")

    @staticmethod
    def _pixmap_for_tile(frame_img, xhot: int, yhot: int) -> tuple[QPixmap, int, int]:
        pix = QPixmap.fromImage(frame_img) if isinstance(frame_img, QImage) else frame_img
        if pix.width() > 128 or pix.height() > 128:
            old_width, old_height = pix.width(), pix.height()
            pix = pix.scaled(
                128, 128,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            xhot = int(round(xhot * pix.width() / max(1, old_width)))
            yhot = int(round(yhot * pix.height() / max(1, old_height)))
        pix.setDevicePixelRatio(1.0)
        return pix, xhot, yhot

    def _load_tile_cursor(
        self,
        index: int,
        name: str,
        source: str,
        restart_timer: bool = True,
    ) -> None:
        self._animations = [item for item in self._animations if item[0] != index]
        if not self._blocking_decode:
            self._schedule_tile_decode(index, name, source)
            if restart_timer:
                self._restart_animation()
            return
        canvas, label = self._tiles[index]
        cursor_info = self._cursor_files.get(source)
        if cursor_info is None:
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} (source cursor not found)")
            label.setToolTip(canvas.toolTip())
            if restart_timer:
                self._restart_animation()
            return

        cursor_path, inherited_from = cursor_info
        raw_frames = parse_xcursor(cursor_path, self._current_size)
        frames: list[tuple[QPixmap, int, int, int]] = []
        for frame_img, xhot, yhot, delay in raw_frames:
            pix, scaled_xhot, scaled_yhot = self._pixmap_for_tile(frame_img, xhot, yhot)
            if not pix.isNull():
                frames.append((pix, scaled_xhot, scaled_yhot, int(delay)))
        if not frames:
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} uses {source} (unsupported or invalid Xcursor file)")
            label.setToolTip(canvas.toolTip())
            if restart_timer:
                self._restart_animation()
            return

        pix, xhot, yhot, _delay = frames[0]
        canvas.set_cursor_frame(pix, xhot, yhot)
        if index == self._active_tile_index:
            self.refresh_preview_cursor()
        friendly = CURSOR_FRIENDLY_NAMES.get(name, name)
        source_friendly = CURSOR_FRIENDLY_NAMES.get(source, source)
        tip = f"{friendly} ({name}) uses {source_friendly} ({source}) · {pix.width()}x{pix.height()}px"
        if inherited_from:
            tip += f" · Inherits: {inherited_from}"
        canvas.setToolTip(tip)
        label.setToolTip(tip)
        if len(frames) > 1:
            self._remember_animation(index, frames)
        if restart_timer:
            self._restart_animation()

    def _schedule_tile_decode(self, index: int, name: str, source: str) -> None:
        if self._suspended:
            return
        # A mapping change supersedes an older request for the same tile.
        self._deferred_decodes = [item for item in self._deferred_decodes if item[0] != index]
        cursor_info = self._cursor_files.get(source)
        payload = {"name": name, "source": source}
        if cursor_info is None:
            self._next_decode_request += 1
            self._decode_requests[index] = self._next_decode_request
            canvas, label = self._tiles[index]
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} (source cursor not found)")
            label.setToolTip(canvas.toolTip())
            return
        cursor_path, inherited_from = cursor_info
        payload["inherited_from"] = inherited_from
        # Keep queued task retention bounded.  Deferred tiles are drained as
        # workers finish, rather than queuing an entire large cursor pack.
        if self._pending_decodes >= 48:
            self._deferred_decodes.append((index, name, source))
            return
        self._next_decode_request += 1
        request_id = self._next_decode_request
        self._decode_requests[index] = request_id
        payload["request_id"] = request_id
        self._pending_decodes += 1
        task = _PreviewDecodeTask(
            self._decode_signals, self._generation, index, payload,
            cursor_path, self._current_size, self._decode_cancel_event,
        )
        self._decode_pool.start(task)

    def _tile_should_decode(self, index: int) -> bool:
        """Return whether a tile is in the preview's current visible rows."""
        if self._blocking_decode:
            return True
        if index < 0 or index >= len(self._tile_widgets):
            return False
        viewport = self._preview_scroll.viewport()
        # Before the first layout there is no useful geometry.  Decode a small
        # initial batch so async previews still populate as soon as shown.
        if viewport.height() <= 0 or self._preview_content.height() <= 0:
            return index < 24
        tile = self._tile_widgets[index]
        top = self._preview_scroll.verticalScrollBar().value()
        return tile.y() < top + viewport.height() and tile.y() + tile.height() > top

    def _drain_deferred_decodes(self) -> None:
        if self._suspended:
            return
        remaining: list[tuple[int, str, str]] = []
        for index, name, source in list(self._deferred_decodes):
            if self._pending_decodes >= 48 or not self._tile_should_decode(index):
                remaining.append((index, name, source))
                continue
            self._schedule_tile_decode(index, name, source)
        self._deferred_decodes = remaining

    def _on_tile_decoded(self, generation: int, index: int, payload: dict, qimages) -> None:
        if generation != self._generation or self._suspended:
            return  # stale result from a previous theme/size or a hidden window
        self._pending_decodes = max(0, self._pending_decodes - 1)
        if not isinstance(payload, dict):
            self._drain_deferred_decodes()
            return
        request_id = payload.get("request_id")
        if index >= len(self._tiles) or request_id != self._decode_requests.get(index):
            # A newer mapping request owns this tile; do not overwrite it.
            self._drain_deferred_decodes()
            return
        self._decode_requests.pop(index, None)
        name = payload.get("name", "")
        source = payload.get("source", name)
        inherited_from = payload.get("inherited_from", "")
        canvas, label = self._tiles[index]
        frames_pix: list[tuple[QPixmap, int, int, int]] = []
        for img, xhot, yhot, delay in (qimages or []):
            # Tiles are at most 56 px; retaining full-size animation frames
            # wastes memory without improving what the user can see.
            pix, scaled_xhot, scaled_yhot = self._pixmap_for_tile(img, xhot, yhot)
            if not pix.isNull():
                frames_pix.append((pix, scaled_xhot, scaled_yhot, int(delay)))
        if not frames_pix:
            canvas.set_cursor_frame(None)
            canvas.setToolTip(f"{name} uses {source} (unsupported or invalid Xcursor file)")
            label.setToolTip(canvas.toolTip())
        else:
            pix, xhot, yhot, _delay = frames_pix[0]
            canvas.set_cursor_frame(pix, xhot, yhot)
            if index == self._active_tile_index:
                self.refresh_preview_cursor()
            friendly = CURSOR_FRIENDLY_NAMES.get(name, name)
            source_friendly = CURSOR_FRIENDLY_NAMES.get(source, source)
            tip = f"{friendly} ({name}) uses {source_friendly} ({source}) · {pix.width()}x{pix.height()}px"
            if inherited_from:
                tip += f" · Inherits: {inherited_from}"
            canvas.setToolTip(tip)
            label.setToolTip(tip)
            if len(frames_pix) > 1:
                self._remember_animation(index, frames_pix)
        self._drain_deferred_decodes()
        if self._pending_decodes == 0:
            self._restart_animation()

    def _remember_animation(self, index: int, frames: list[tuple[QPixmap, int, int, int]]) -> None:
        """Bound animation retention while preserving a representative loop."""
        if len(frames) > 32:
            frames = [frames[(i * (len(frames) - 1)) // 31] for i in range(32)]
        self._animations = [item for item in self._animations if item[0] != index]
        self._animations.append((index, frames))
        total_pixels = sum(
            pix.width() * pix.height()
            for _tile_index, animation_frames in self._animations
            for pix, _xhot, _yhot, _delay in animation_frames
        )
        while self._animations and total_pixels > 4_000_000:
            _old_index, old_frames = self._animations.pop(0)
            total_pixels -= sum(
                pix.width() * pix.height() for pix, _xhot, _yhot, _delay in old_frames
            )

    def _restart_animation(self) -> None:
        self._anim_timer.stop()
        self._animations = [item for item in self._animations if item[1]]
        has_animation = bool(self._animations)
        self.anim_badge.setVisible(has_animation)
        if has_animation:
            min_delay = min(frames[0][3] for _index, frames in self._animations)
            self._anim_timer.start(max(40, min_delay))

    def restore_original(self) -> None:
        self._mappings.clear()
        if self._current_theme_path is not None:
            self.load_theme(self._current_theme_path, self._current_size)
        self._feedback.pulse(self.restore_btn, "info")
        self.restoreRequested.emit()

    def _advance_animation(self) -> None:
        if self._suspended or not self._animations:
            self._anim_timer.stop()
            return
        self._frame_idx += 1
        for tile_idx, frames in list(self._animations):
            if not frames or tile_idx >= len(self._tiles):
                continue
            pix, xhot, yhot, _delay = frames[self._frame_idx % len(frames)]
            self._tiles[tile_idx][0].set_cursor_frame(pix, xhot, yhot)
            if tile_idx == self._active_tile_index:
                self.refresh_preview_cursor()


class MainWindow(QMainWindow):
    _globalClickDetected = Signal()

    def __init__(self, start_hidden: bool = False):
        super().__init__()
        self._globalClickDetected.connect(self._on_global_mouse_click)
        self._mouse_listener = GlobalMouseClickListener(self._globalClickDetected.emit)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self.settings = load_settings_file()
        self.i18n = Translator(self.settings.get("language", "auto"))
        set_default_language(self.settings.get("language", "auto"))

        self.setWindowTitle(APP_NAME)
        self.resize(1220, 820)
        self.setMinimumSize(900, 620)

        self.themes: list[dict] = []
        self._default_mode = bool(self.settings.get("default_mode", False))
        saved_theme = self.settings.get("active_theme", "")
        # ``current_id`` always describes a cursor actually applied by the app.
        # Keep the saved selection separately while Default overrides the OS.
        self.current_id: str = "" if self._default_mode else saved_theme
        self._default_saved_theme_id: str = saved_theme if self._default_mode else ""
        # Click preview on the real desktop: the cursor theme read before the
        # preview is kept here so the exact previous state can be restored.
        self._desktop_preview_snapshot: dict | None = None
        self._desktop_preview_theme_id: str = ""
        self._quitting = False
        self._populating_list = False
        self._syncing_toggles = False
        self._next_random_ts: float = 0.0
        self._start_hidden = start_hidden
        self._compact_mode: bool | None = None
        self._update_check_task: _UpdateCheckTask | None = None
        self._update_download_task: _UpdateDownloadTask | None = None
        self._update_progress_dialog: QProgressDialog | None = None
        self._update_check_manual = False
        self._pending_update = None

        self.de_name, self.display_proto = session_display_info()
        self.tray_supported, self.tray_status_msg = detect_gnome_tray_support()

        self._background_tasks: list[_BackgroundTask] = []
        self._apply_in_progress = False
        self._scan_running = False
        self._toggle_sync_running = False
        self._toggle_sync_revision = 0
        self._library_revision = 0
        self._pending_refresh_after = None
        self._pending_refresh_preview_force = False
        self._button_feedback = ButtonFeedbackController(self)
        self._toast_anim_group: QParallelAnimationGroup | None = None
        self._page_fade_anim: QVariantAnimation | None = None
        self._page_fade_widget: QWidget | None = None
        self._pending_size_preview: tuple[Path, int, dict[str, str]] | None = None
        self._size_preview_timer = QTimer(self)
        self._size_preview_timer.setSingleShot(True)
        self._size_preview_timer.setInterval(60)
        self._size_preview_timer.timeout.connect(self._flush_size_preview)
        self._thumb_signals = _ThumbnailPrimeSignals(self)
        self._thumb_signals.primed.connect(self._on_thumbnail_primed)
        self._thumb_pool = QThreadPool(self)
        self._thumb_pool.setMaxThreadCount(2)
        self._thumb_cancel_event = threading.Event()
        self._thumb_theme_paths: tuple[tuple[str, int, int], ...] = ()

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._on_scheduled_shuffle)
        self._schedule_fired_key = ""
        self._schedule_ticker = QTimer(self)
        self._schedule_ticker.setInterval(15000)
        self._schedule_ticker.timeout.connect(self._check_schedule_and_idle)
        self._schedule_ticker.start()

        self.countdown_ticker = QTimer(self)
        self.countdown_ticker.setInterval(1000)
        self.countdown_ticker.timeout.connect(self._tick_countdown)
        self.countdown_ticker.start()

        self.build_ui()
        # A crash or force-quit during a desktop preview would otherwise leave
        # the throwaway theme applied; clean that up before anything else.
        self._cleanup_interrupted_desktop_preview()
        # The window is not visible during construction.  Defer all image
        # decoding until showEvent; automation can still rotate in the tray.
        self.preview.set_suspended(not self.isVisible())
        self.setup_ipc_server()
        self.setup_tray()
        self._sync_system_toggles()
        self.refresh()

        self.shortcut = QShortcut(QKeySequence(self.settings.get("hotkey", "Ctrl+Alt+R")), self)
        self.shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.shortcut.activated.connect(self.randomize)
        self._blz_guide_dialog = None
        self.restore_schedule()
        QTimer.singleShot(600, self._maybe_show_blz_guide_first_run)
        if sys.platform == "win32":
            QTimer.singleShot(2500, lambda: self.check_for_updates(manual=False))

    def tr_key(self, key: str, **kwargs) -> str:
        return self.i18n.tr(key, **kwargs)

    def check_for_updates(self, *, manual: bool = True) -> None:
        """Check GitHub Releases on Windows without blocking the interface."""
        if sys.platform != "win32":
            return
        if self._update_check_task is not None:
            if manual:
                self._update_check_manual = True
            return

        self._update_check_manual = manual
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(False)
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(self.tr_key("update_checking"))
        task = _UpdateCheckTask()
        _ACTIVE_UPDATE_TASKS.add(task)
        self._update_check_task = task
        task.succeeded.connect(self._on_update_check_succeeded)
        task.failed.connect(self._on_update_check_failed)
        task.finished.connect(lambda task=task: _release_update_check_task(task))
        task.finished.connect(lambda: self._finish_update_check(task))
        task.start()

    def _finish_update_check(self, task: _UpdateCheckTask) -> None:
        if self._update_check_task is task:
            self._update_check_task = None
        if hasattr(self, "check_updates_btn"):
            self.check_updates_btn.setEnabled(True)

    def _on_update_check_succeeded(self, release) -> None:
        manual = self._update_check_manual
        self._update_check_manual = False
        if not release:
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText(self.tr_key("update_up_to_date"))
            if manual:
                QMessageBox.information(self, self.tr_key("update_dialog_title"),
                                        self.tr_key("update_up_to_date"))
            return

        self._pending_update = release
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(
                self.tr_key("update_available_status", version=release["version"])
            )
        if self.isVisible():
            self._show_update_available(release)
        elif self.tray is not None and self.tray.isVisible():
            self.tray.showMessage(
                self.tr_key("update_notification_title"),
                self.tr_key("update_notification_body", version=release["version"]),
                QSystemTrayIcon.MessageIcon.Information,
                10000,
            )
        else:
            self._show_update_available(release)

    def _on_update_check_failed(self, error: str) -> None:
        manual = self._update_check_manual
        self._update_check_manual = False
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(self.tr_key("update_check_failed"))
        if manual:
            QMessageBox.warning(
                self, self.tr_key("update_dialog_title"),
                self.tr_key("update_check_failed_detail", error=error),
            )

    def _show_update_available(self, release: dict) -> None:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setWindowTitle(self.tr_key("update_dialog_title"))
        dialog.setText(self.tr_key("update_available_body", version=release["version"]))
        installer_asset = release.get("installer_asset")
        if installer_asset:
            update_now = dialog.addButton(
                self.tr_key("update_install_now"), QMessageBox.ButtonRole.AcceptRole
            )
        else:
            update_now = None
        dialog.addButton(self.tr_key("update_later"), QMessageBox.ButtonRole.RejectRole)
        if not installer_asset:
            dialog.setInformativeText(self.tr_key("update_installer_unavailable"))
        dialog.exec()
        if update_now is not None and dialog.clickedButton() is update_now:
            self._download_and_install_update(release)

    def _offer_pending_update(self) -> None:
        if self._pending_update:
            self._show_update_available(self._pending_update)

    def _download_and_install_update(self, release: dict) -> None:
        asset = release.get("installer_asset")
        if not asset:
            QMessageBox.warning(
                self, self.tr_key("update_dialog_title"),
                self.tr_key("update_installer_unavailable"),
            )
            return
        if self._update_download_task is not None:
            return
        progress = QProgressDialog(
            self.tr_key("update_download_progress"), "", 0, 100, self
        )
        progress.setWindowTitle(self.tr_key("update_dialog_title"))
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        self._update_progress_dialog = progress

        task = _UpdateDownloadTask(asset)
        _ACTIVE_UPDATE_TASKS.add(task)
        self._update_download_task = task
        task.progress.connect(self._on_update_download_progress)
        task.succeeded.connect(self._on_update_download_succeeded)
        task.failed.connect(self._on_update_download_failed)
        task.finished.connect(lambda task=task: _release_update_check_task(task))
        task.finished.connect(lambda: self._finish_update_download(task))
        task.start()

    def _on_update_download_progress(self, received: int, total: int) -> None:
        dialog = self._update_progress_dialog
        if dialog is None:
            return
        if total > 0:
            dialog.setRange(0, total)
            dialog.setValue(min(received, total))
            dialog.setLabelText(
                self.tr_key("update_download_progress_size", received=received, total=total)
            )
        else:
            dialog.setRange(0, 0)

    def _finish_update_download(self, task: _UpdateDownloadTask) -> None:
        if self._update_download_task is task:
            self._update_download_task = None
        if self._update_progress_dialog is not None:
            self._update_progress_dialog.close()
            self._update_progress_dialog.deleteLater()
            self._update_progress_dialog = None

    def _on_update_download_succeeded(self, installer_path: str) -> None:
        try:
            app_executable = self._get_update_target_executable()
            launch_windows_installer(installer_path, os.getpid(), app_executable)
        except Exception as exc:
            Path(installer_path).unlink(missing_ok=True)
            QMessageBox.warning(
                self, self.tr_key("update_dialog_title"),
                self.tr_key("update_install_launch_failed", error=str(exc)),
            )
            return
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(self.tr_key("update_install_started"))
        QTimer.singleShot(400, self._quit_application)

    @staticmethod
    def _get_update_target_executable() -> Path:
        running_executable = Path(sys.executable)
        if getattr(sys, "frozen", False) and running_executable.name.lower() == "cursor-shuffle.exe":
            return running_executable.resolve()

        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        install_dir = local_app_data / APP_NAME
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\{APP_ID}") as key:
                configured_dir, _ = winreg.QueryValueEx(key, "InstallDir")
            if configured_dir:
                install_dir = Path(configured_dir)
        except (ImportError, OSError, ValueError):
            pass
        return install_dir / "cursor-shuffle.exe"

    def _on_update_download_failed(self, error: str) -> None:
        QMessageBox.warning(
            self, self.tr_key("update_dialog_title"),
            self.tr_key("update_download_failed", error=error),
        )

    def _bind_translation(self, target, key: str, *, setter: str = "setText", formatter=None):
        """Remember an explicit translation key for an already-created widget."""
        if not hasattr(self, "_translation_bindings"):
            self._translation_bindings = []
        self._translation_bindings.append((target, key, setter, formatter))
        return target

    def _bind_combo_item_translation(self, combo: QComboBox, index: int, key: str) -> None:
        if not hasattr(self, "_combo_translation_bindings"):
            self._combo_translation_bindings = []
        self._combo_translation_bindings.append((combo, index, key))

    def _translated_label(self, key: str, parent=None) -> QLabel:
        return self._bind_translation(QLabel(self.tr_key(key), parent), key)

    def _translated_section_title(self, key: str) -> QLabel:
        return self._bind_translation(_make_section_title(self.tr_key(key)), key)

    def _translated_button(self, key: str, parent=None) -> QPushButton:
        return self._bind_translation(QPushButton(self.tr_key(key), parent), key)

    def _translated_checkbox(self, key: str, parent=None) -> QCheckBox:
        return self._bind_translation(QCheckBox(self.tr_key(key), parent), key)

    def _add_translated_form_row(self, form: QFormLayout, key: str, field) -> QLabel:
        label = self._translated_label(key, form.parentWidget())
        form.addRow(label, field)
        return label

    def _retranslate_ui(self) -> None:
        """Retranslate existing widgets after the selected language is applied."""
        for target, key, setter, formatter in getattr(self, "_translation_bindings", ()):
            try:
                value = self.tr_key(key)
                if formatter is not None:
                    value = formatter(value)
                getattr(target, setter)(value)
            except RuntimeError:
                # Ignore a widget that was already deleted by Qt during teardown.
                continue

        for combo, index, key in getattr(self, "_combo_translation_bindings", ()):
            if index < combo.count():
                was_blocked = combo.blockSignals(True)
                combo.setItemText(index, self.tr_key(key))
                combo.blockSignals(was_blocked)

        if hasattr(self, "view_tab_buttons"):
            for button, key in zip(
                self.view_tab_buttons, ("tab_library", "tab_automation", "tab_about")
            ):
                button.setText(self.tr_key(key))
        if hasattr(self, "size_title_lbl"):
            self.size_title_lbl.setText(self._format_size_title(self.size.value()))
        if hasattr(self, "_preset_buttons") and 32 in self._preset_buttons:
            self._preset_buttons[32].setText(self.tr_key("size_default_preset", size=32))
        for name in ("interval", "idle_minutes_spin"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setSuffix(self.tr_key("suffix_minutes"))
        for name in ("startup_delay_spin", "auto_cooldown_spin"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setSuffix(self.tr_key("suffix_seconds"))
        # The platform capability is still valid, but the stored status detail
        # was formatted by the previous global translator at startup.
        self.tray_status_msg = self.tr_key(
            "tray_available" if self.tray_supported else "tray_unavailable"
        )
        if hasattr(self, "tray_info_lbl"):
            self.tray_info_lbl.setText(
                f"{self.tr_key('lbl_tray_status')}: {self.tray_status_msg}"
            )
        if hasattr(self, "about_flatpak_value_lbl"):
            self.about_flatpak_value_lbl.setText(
                self.tr_key(self._about_flatpak_value_key)
            )
        if hasattr(self, "about_tray_value_lbl"):
            self.about_tray_value_lbl.setText(self.tray_status_msg)
        if hasattr(self, "pin_role_labels"):
            for role, label in self.pin_role_labels.items():
                label.setText(self._role_display_name(role))
        if hasattr(self, "pin_combos"):
            for combo in self.pin_combos.values():
                if combo.count():
                    combo.setItemText(0, self.tr_key("pin_none"))
        if hasattr(self, "btn_desktop_launcher") and not IS_FLATPAK:
            key = "btn_remove_desktop" if is_desktop_launcher_installed() else "btn_install_desktop"
            self.btn_desktop_launcher.setText(self.tr_key(key))

        self.setWindowTitle(self.tr_key("app_name"))
        self.hide_toast(animated=False)
        if hasattr(self, "preview"):
            self.preview.retranslate_ui()
        guide = getattr(self, "_blz_guide_dialog", None)
        if guide is not None:
            try:
                guide.retranslate_ui()
            except RuntimeError:
                pass
        self._retranslate_tray_menu()
        self.statusBar().clearMessage()
        if hasattr(self, "themes") and hasattr(self, "list"):
            for theme in self.themes:
                if theme.get("virtual"):
                    theme["name"] = self.tr_key("mixed_pack_name")
                    theme["comment"] = self.tr_key("mixed_pack_hint")
            # Rebuild just the existing library records so item badges,
            # summaries, tooltips, and selected-pack details use the new locale.
            self._populate_themes(self.themes)
        else:
            self._update_status_indicator()
        self._tick_countdown()

    def _t(self, key: str, fallback: str, **kwargs) -> str:
        res = self.tr_key(key, **kwargs)
        if res == key:
            return fallback.format(**kwargs) if kwargs else fallback
        return res

    def save_settings(self) -> None:
        save_settings_file(self.settings)

    # --- Feedback Helpers ---
    def _pulse_button(self, button: QPushButton | None, kind: str = "success") -> None:
        if hasattr(self, "_button_feedback") and button is not None:
            self._button_feedback.pulse(button, kind)

    def _set_button_busy(self, button: QPushButton | None, busy: bool) -> None:
        if hasattr(self, "_button_feedback") and button is not None:
            self._button_feedback.set_busy(button, busy)

    def _stop_toast_animation(self) -> None:
        if self._toast_anim_group is not None:
            group = self._toast_anim_group
            self._toast_anim_group = None
            group.stop()
            group.deleteLater()
        if hasattr(self, "toast_bar"):
            self.toast_bar.setMaximumHeight(16777215)
        if hasattr(self, "_toast_opacity"):
            self._toast_opacity.setOpacity(1.0)

    # --- Toast / banner feedback ---
    def show_toast(self, message: str, kind: str = "success", timeout_ms: int = 4500) -> None:
        if not hasattr(self, "toast_bar"):
            self.statusBar().showMessage(message, timeout_ms)
            return
        was_visible = self.toast_bar.isVisible()
        self._stop_toast_animation()
        self.toast_bar.setProperty("kind", kind)
        self.toast_bar.style().unpolish(self.toast_bar)
        self.toast_bar.style().polish(self.toast_bar)
        if hasattr(self, "toast_icon_lbl"):
            icon_glyph = {"error": "!", "info": "i"}.get(kind, "\u2713")
            self.toast_icon_lbl.setText(icon_glyph)
            self.toast_icon_lbl.style().unpolish(self.toast_icon_lbl)
            self.toast_icon_lbl.style().polish(self.toast_icon_lbl)
        self.toast_lbl.setText(message)
        self.toast_bar.setMaximumHeight(16777215)
        self.toast_bar.setVisible(True)

        if hasattr(self, "_toast_opacity") and self.isVisible():
            group = QParallelAnimationGroup(self)
            opacity_anim = QVariantAnimation(group)
            if was_visible:
                opacity_anim.setDuration(180)
                opacity_anim.setStartValue(0.62)
                opacity_anim.setEndValue(1.0)
                opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                self._toast_opacity.setOpacity(0.62)
            else:
                if self.toast_bar.layout() is not None:
                    self.toast_bar.layout().activate()
                avail_w = max(220, self.width() - 32)
                hfw = self.toast_bar.heightForWidth(avail_w)
                target_h = max(36, self.toast_bar.sizeHint().height(), hfw if hfw > 0 else 0)
                self.toast_bar.setMaximumHeight(0)
                self._toast_opacity.setOpacity(0.0)
                height_anim = QVariantAnimation(group)
                height_anim.setDuration(190)
                height_anim.setStartValue(0)
                height_anim.setEndValue(target_h)
                height_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                height_anim.valueChanged.connect(
                    lambda v: self.toast_bar.setMaximumHeight(max(0, int(v)))
                )
                group.addAnimation(height_anim)

                opacity_anim.setDuration(180)
                opacity_anim.setStartValue(0.0)
                opacity_anim.setEndValue(1.0)
                opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

            opacity_anim.valueChanged.connect(
                lambda v: self._toast_opacity.setOpacity(float(v))
            )
            group.addAnimation(opacity_anim)

            def _on_reveal_done() -> None:
                if self._toast_anim_group is group:
                    self._toast_anim_group = None
                self.toast_bar.setMaximumHeight(16777215)
                self._toast_opacity.setOpacity(1.0)
                group.deleteLater()

            group.finished.connect(_on_reveal_done)
            self._toast_anim_group = group
            group.start()
        elif hasattr(self, "_toast_opacity"):
            self._toast_opacity.setOpacity(1.0)

        self._toast_timer.start(timeout_ms)
        self.statusBar().showMessage(message, timeout_ms)

    def hide_toast(self, *, animated: bool = False) -> None:
        if hasattr(self, "_toast_timer"):
            self._toast_timer.stop()
        if not hasattr(self, "toast_bar"):
            return
        start_h = max(0, self.toast_bar.height())
        start_op = float(self._toast_opacity.opacity()) if hasattr(self, "_toast_opacity") else 1.0
        self._stop_toast_animation()
        if (
            not animated
            or not self.isVisible()
            or not self.toast_bar.isVisible()
            or not hasattr(self, "_toast_opacity")
        ):
            self.toast_bar.setMaximumHeight(16777215)
            self.toast_bar.setVisible(False)
            if hasattr(self, "_toast_opacity"):
                self._toast_opacity.setOpacity(1.0)
            return

        if start_h <= 0:
            start_h = max(36, self.toast_bar.sizeHint().height())
        group = QParallelAnimationGroup(self)

        height_anim = QVariantAnimation(group)
        height_anim.setDuration(160)
        height_anim.setStartValue(start_h)
        height_anim.setEndValue(0)
        height_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        height_anim.valueChanged.connect(
            lambda v: self.toast_bar.setMaximumHeight(max(0, int(v)))
        )
        group.addAnimation(height_anim)

        opacity_anim = QVariantAnimation(group)
        opacity_anim.setDuration(140)
        opacity_anim.setStartValue(start_op)
        opacity_anim.setEndValue(0.0)
        opacity_anim.setEasingCurve(QEasingCurve.Type.InQuad)
        opacity_anim.valueChanged.connect(
            lambda v: self._toast_opacity.setOpacity(float(v))
        )
        group.addAnimation(opacity_anim)

        def _on_hide_done() -> None:
            if self._toast_anim_group is group:
                self._toast_anim_group = None
            self.toast_bar.setVisible(False)
            self.toast_bar.setMaximumHeight(16777215)
            self._toast_opacity.setOpacity(1.0)
            group.deleteLater()

        group.finished.connect(_on_hide_done)
        self._toast_anim_group = group
        group.start()

    def _set_label_if_changed(self, label, text: str) -> None:
        """Avoid relayout when the label already has the requested text."""
        if label.text() != text:
            label.setText(text)

    # --- Trigger situations (Cursor Shuffle 2.1) ---
    def _collect_triggers(self) -> list[str]:
        if not hasattr(self, "trigger_checks"):
            return sanitize_triggers(self.settings.get("shuffle_triggers"))
        return [tid for tid in TRIGGER_IDS if self.trigger_checks[tid].isChecked()]

    def _preview_settings(self) -> dict:
        """Settings-shaped dict reflecting the *unsaved* checkbox states."""
        cfg = dict(self.settings)
        cfg["shuffle_triggers"] = self._collect_triggers()
        if hasattr(self, "interval"):
            cfg["interval_minutes"] = self.interval.value()
        if hasattr(self, "clicks_per_shuffle"):
            cfg["clicks_per_shuffle"] = self.clicks_per_shuffle.value()
        return cfg

    def _sync_mouse_listener(self, enabled: bool) -> None:
        if enabled and not getattr(self, "_default_mode", False):
            self._mouse_listener.start()
        else:
            self._mouse_listener.stop()

    def _on_global_mouse_click(self) -> None:
        if hasattr(self, "trigger_checks") and self.trigger_checks.get("clicks") and self.trigger_checks["clicks"].isChecked():
            self.randomize(trigger="manual")

    def _on_triggers_changed(self, _on: bool = False) -> None:
        """Live-preview: enable dependent controls + flag conflicting situations."""
        if not hasattr(self, "trigger_checks"):
            return
        paused = getattr(self, "_default_mode", False)
        on = {tid: chk.isChecked() and not paused for tid, chk in self.trigger_checks.items()}
        if hasattr(self, "interval"):
            self.interval.setEnabled(on.get("timer", False))
        if hasattr(self, "clicks_per_shuffle"):
            self.clicks_per_shuffle.setEnabled(on.get("clicks", False))
            counter = int(self.settings.get("shuffle_click_counter", 0) or 0)
            self.click_counter_lbl.setText(
                f"{counter}/{self.clicks_per_shuffle.value()}" if on.get("clicks") else ""
            )
        self._sync_mouse_listener(on.get("clicks", False))
        if hasattr(self, "schedule_times_edit"):
            self.schedule_times_edit.setEnabled(on.get("schedule", False))
        if hasattr(self, "idle_minutes_spin"):
            self.idle_minutes_spin.setEnabled(on.get("idle", False))
        if hasattr(self, "startup_delay_spin"):
            self.startup_delay_spin.setEnabled(on.get("startup", False))
        if hasattr(self, "per_role_percent_spin"):
            self.per_role_percent_spin.setEnabled(on.get("per_role", False))
        if hasattr(self, "per_role_avoid_check"):
            self.per_role_avoid_check.setEnabled(on.get("per_role", False))
        if hasattr(self, "reset_on_manual_check"):
            self.reset_on_manual_check.setEnabled(on.get("timer", False))
        if hasattr(self, "gnome_shortcut_toggle"):
            self.gnome_shortcut_toggle.setEnabled(not paused)
        if hasattr(self, "gnome_accel"):
            self.gnome_accel.setEnabled(not paused)
        conflicts = [] if paused else detect_conflicts(self._preview_settings())
        flagged: set[str] = set()
        for entry in conflicts:
            flagged.update(entry["triggers"])
        for tid, chk in self.trigger_checks.items():
            chk.setText(self.tr_key(f"trig_{tid}") + (" \u26a0" if tid in flagged else ""))
        if hasattr(self, "conflict_lbl"):
            lines = [self.tr_key(c["key"]) for c in conflicts]
            self.conflict_lbl.setText("\n".join(lines))
            self.conflict_lbl.setVisible(bool(lines))

    def _arm_timer(self) -> None:
        """(Re)arm the single-shot interval timer from settings + last rotation."""
        if getattr(self, "_default_mode", False) or "timer" not in sanitize_triggers(self.settings.get("shuffle_triggers")):
            self.timer.stop()
            self._next_random_ts = 0.0
            return
        minutes = max(1, int(self.settings.get("interval_minutes", 30) or 30))
        interval_sec = minutes * 60
        last_ts = float(self.settings.get("last_random_at", 0.0) or 0.0)
        elapsed = time.time() - last_ts if last_ts > 0 else 0.0
        rem_sec = (
            max(5.0, interval_sec - elapsed)
            if 0 < elapsed < interval_sec
            else float(interval_sec)
        )
        self.timer.start(int(rem_sec * 1000))
        self._next_random_ts = time.time() + rem_sec

    def _on_scheduled_shuffle(self) -> None:
        """Interval-timer rotation (the 'timer' trigger situation)."""
        self.randomize(trigger="timer")
        self._arm_timer()

    def _check_schedule_and_idle(self) -> None:
        """15 s ticker for the 'schedule' and 'idle' trigger situations."""
        if getattr(self, "_default_mode", False):
            return
        triggers = sanitize_triggers(self.settings.get("shuffle_triggers"))
        if "schedule" in triggers:
            from datetime import datetime

            now = datetime.now()
            if (now.hour, now.minute) in parse_schedule_times(self.settings.get("schedule_times")):
                key = now.strftime("%Y-%m-%d %H:%M")
                if key != self._schedule_fired_key:
                    self._schedule_fired_key = key
                    self.randomize(trigger="schedule")
        if "idle" in triggers:
            secs = idle_seconds()
            idle_needed = max(1, int(self.settings.get("idle_minutes", 5) or 5)) * 60
            if secs is not None and secs >= idle_needed:
                self.randomize(trigger="idle")

    # --- Background task plumbing (scan / import / convert) ---
    def _run_background_with_progress(self, title: str, fn, on_done, on_cancelled=None, on_failed=None):
        task = _BackgroundTask(fn, self)
        self._background_tasks.append(task)
        dialog = QProgressDialog(title, self.tr_key("btn_cancel"), 0, 100, self)
        dialog.setWindowTitle(title)
        dialog.setModal(True)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setValue(0)
        dialog.setLabelText(title)
        dialog.show()

        def _cleanup():
            dialog.close()
            dialog.deleteLater()
            if task in self._background_tasks:
                self._background_tasks.remove(task)

        def _on_progress(pct: int, message: str) -> None:
            dialog.setValue(max(0, min(100, pct)))
            if message:
                dialog.setLabelText(message)

        def _on_succeeded(result) -> None:
            _cleanup()
            on_done(result)

        def _on_failed(message: str) -> None:
            _cleanup()
            if on_failed is not None:
                on_failed(message)
            else:
                QMessageBox.critical(self, APP_NAME, message)

        def _on_cancelled() -> None:
            _cleanup()
            if on_cancelled is not None:
                on_cancelled()
            else:
                self.show_toast(self.tr_key("import_windows_cancelled"), kind="info")

        task.progressChanged.connect(_on_progress)
        task.succeeded.connect(_on_succeeded)
        task.failed.connect(_on_failed)
        task.cancelled.connect(_on_cancelled)
        dialog.canceled.connect(task.request_cancel)
        task.start()
        return task

    def _cancel_thumbnail_priming(self) -> None:
        self._thumb_cancel_event.set()
        self._thumb_pool.clear()
        self._thumb_cancel_event = threading.Event()
        self._thumb_theme_paths = ()

    @staticmethod
    def _thumbnail_request_key(theme: dict) -> tuple[str, int, int]:
        path = Path(theme["path"])
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
        return str(path), mtime_ns, int(theme.get("count") or 0)

    def _prime_thumbnails_async(self, themes: list[dict]) -> None:
        """Decode only needed, visible-library thumbnails on worker threads."""
        if not self.isVisible() or (hasattr(self, "preview") and self.preview._suspended):
            return
        hidden_paths: set[str] = set()
        if hasattr(self, "list"):
            for row in range(self.list.count()):
                item = self.list.item(row)
                if item.isHidden():
                    hidden_paths.add(str(item.data(Qt.ItemDataRole.UserRole + 4) or ""))
        requested_items: list[tuple[str, int, int]] = []
        for theme in themes:
            if len(requested_items) >= 48:
                break
            if not theme.get("path") or not self._theme_path_exists(theme):
                continue
            if str(Path(theme["path"])) in hidden_paths:
                continue
            requested_items.append(self._thumbnail_request_key(theme))
        requested = tuple(requested_items)
        if requested == self._thumb_theme_paths:
            return
        self._cancel_thumbnail_priming()
        self._thumb_theme_paths = requested
        for theme_path, _mtime_ns, _count in requested:
            if get_thumbnail_if_cached(Path(theme_path), 26) is not None:
                continue
            self._thumb_pool.start(
                _ThumbnailPrimeTask(
                    self._thumb_signals,
                    Path(theme_path),
                    26,
                    self._thumb_cancel_event,
                )
            )

    def _on_thumbnail_primed(self, theme_path: str) -> None:
        if not hasattr(self, "list") or not self.isVisible():
            return
        for i in range(self.list.count()):
            item = self.list.item(i)
            if str(item.data(Qt.ItemDataRole.UserRole + 4) or "") == theme_path:
                icon = get_thumbnail_if_cached(Path(theme_path), 26)
                if icon is not None and not icon.isNull():
                    item.setIcon(icon)
                break
        self.list.viewport().update()

    def _select_theme_by_id(self, theme_id: str) -> bool:
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == theme_id:
                self.list.setCurrentRow(i)
                return True
        return False

    def _update_compact_density(self) -> None:
        """Use a compact layout when horizontal space is tight."""
        required = (
            "view_group", "preview", "_details_layout", "_details_header_layout",
            "_pack_actions_layout", "_size_card_layout", "random_btn", "apply_btn",
        )
        if not all(hasattr(self, name) for name in required):
            return
        compact = self.width() < 1050
        if compact == self._compact_mode:
            return
        self._compact_mode = compact

        right_margins = (16, 12, 16, 12) if compact else (26, 22, 26, 20)
        size_margins = (14, 10, 14, 10) if compact else (20, 16, 20, 16)
        self._details_layout.setContentsMargins(*right_margins)
        self._details_layout.setSpacing(8 if compact else 18)
        self._details_header_layout.setSpacing(4 if compact else 8)
        self._pack_actions_layout.setContentsMargins(0, 4 if compact else 10, 0, 0)
        self._size_card_layout.setContentsMargins(*size_margins)
        self._size_card_layout.setSpacing(8 if compact else 14)
        self.random_btn.setMinimumHeight(32 if compact else 40)
        self.apply_btn.setMinimumHeight(32 if compact else 40)
        self.preview.set_compact_density(compact)

        self.setStyleSheet(COMPACT_CURSOR_SHUFFLE_STYLESHEET if compact else "")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_compact_density()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if hasattr(self, "countdown_ticker") and self.timer.isActive():
            self.countdown_ticker.setInterval(1000)
        if hasattr(self, "preview"):
            theme = self.selected() if hasattr(self, "list") else None
            if theme and not theme.get("virtual"):
                self.preview.set_suspended(False)
            else:
                self.preview.set_suspended(True)
            self._prime_thumbnails_async(self.themes)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._stop_toast_animation()
        self._stop_page_fade()
        if hasattr(self, "_button_feedback"):
            self._button_feedback.stop_all()
        if hasattr(self, "countdown_ticker") and self.countdown_ticker.isActive():
            # Hidden (tray/background): tick lazily to save CPU/battery.
            self.countdown_ticker.setInterval(5000)
        if hasattr(self, "preview"):
            self.preview.set_suspended(True)
        self._cancel_thumbnail_priming()


    # --- Single-Instance IPC Server ---
    def setup_ipc_server(self) -> None:
        QLocalServer.removeServer(IPC_SERVER_NAME)
        self.ipc_server = QLocalServer(self)
        if self.ipc_server.listen(IPC_SERVER_NAME):
            self.ipc_server.newConnection.connect(self._on_ipc_connection)

    def _on_ipc_connection(self) -> None:
        while self.ipc_server.hasPendingConnections():
            sock = self.ipc_server.nextPendingConnection()
            if not sock:
                continue
            sock.waitForReadyRead(200)
            cmd = bytes(sock.readAll()).decode("utf-8", errors="replace").strip()
            reply = "OK"
            if cmd == "DEFAULT":
                reply = "DEFAULT" if self.apply_default_cursor() else "DEFAULT_ERROR"
            elif cmd == "RANDOM":
                triggered = self.randomize(trigger="manual")
                if self._default_mode:
                    reply = "DEFAULT_PAUSED"
                elif triggered:
                    reply = f"APPLIED:{self.current_id}"
                else:
                    reply = (
                        f"COUNTED:{int(self.settings.get('shuffle_click_counter', 0) or 0)}"
                        f"/{int(self.settings.get('clicks_per_shuffle', 5) or 5)}"
                    )
            elif cmd == "RANDOM_FORCE":
                self.randomize(trigger="timer")
                reply = "DEFAULT_PAUSED" if self._default_mode else f"APPLIED:{self.current_id}"
            elif cmd.startswith("APPLY:"):
                tid = cmd.split(":", 1)[1].strip()
                if tid:
                    self._apply_by_id(tid, show_dialog=False)
                    reply = f"APPLIED:{tid}"
            elif cmd.startswith("SIZE:"):
                raw_sz = cmd.split(":", 1)[1].strip()
                if raw_sz.isdigit():
                    clamped = max(16, min(64, int(raw_sz)))
                    self.size.setValue(clamped)
                    if self._default_mode:
                        self.settings["size"] = clamped
                        self.save_settings()
                    elif self.current_id:
                        self._apply_by_id(self.current_id, show_dialog=False)
                    reply = f"SIZE:{clamped}"
            elif cmd.startswith("SETMODE:"):
                # Legacy 2.0 compat: an old mode id maps onto trigger situations.
                mode_id = cmd.split(":", 1)[1].strip()
                mapped = LEGACY_MODE_TO_TRIGGERS.get(mode_id)
                if mapped is not None:
                    self.settings["shuffle_triggers"] = list(mapped)
                    self.settings["random_enabled"] = "timer" in mapped
                    self.settings["shuffle_click_counter"] = 0
                    self.settings["shuffle_bag"] = []
                    self.save_settings()
                    self._arm_timer()
                    self._on_triggers_changed()
                    self._update_status_indicator()
                    reply = "TRIGGERS:" + ",".join(mapped)
                else:
                    reply = "ERROR:unknown-mode"
            elif cmd.startswith("SETTRIGGERS:"):
                raw = cmd.split(":", 1)[1].strip()
                wanted = sanitize_triggers([part.strip() for part in raw.split(",") if part.strip()])
                self.settings["shuffle_triggers"] = wanted
                self.settings["random_enabled"] = "timer" in wanted
                self.settings["random_on_start"] = "startup" in wanted
                self.save_settings()
                self._arm_timer()
                self._on_triggers_changed()
                self._update_status_indicator()
                reply = "TRIGGERS:" + ",".join(wanted)
            elif cmd.startswith("SETPIN:"):
                # SETPIN:<role>=<theme_id> to pin, SETPIN:<role>= to unpin.
                spec = cmd.split(":", 1)[1].strip()
                role, _, pin_theme = spec.partition("=")
                role, pin_theme = role.strip(), pin_theme.strip()
                pins = sanitize_pinned_roles(self.settings.get("pinned_roles"))
                if role not in CANONICAL_ROLES:
                    reply = "ERROR:unknown-role"
                elif pin_theme:
                    pins[role] = pin_theme
                    self.settings["pinned_roles"] = pins
                    self.save_settings()
                    self._rebuild_pin_combos()
                    self._on_triggers_changed()
                    reply = f"PIN:{role}={pin_theme}"
                else:
                    pins.pop(role, None)
                    self.settings["pinned_roles"] = pins
                    self.save_settings()
                    self._rebuild_pin_combos()
                    self._on_triggers_changed()
                    reply = f"UNPIN:{role}"
            elif cmd == "STATUS":
                bag_len = len(self.settings.get("shuffle_bag", []))
                trig_str = ",".join(sanitize_triggers(self.settings.get("shuffle_triggers"))) or "-"
                reply = (
                    f"THEME={('none' if self._default_mode else self.current_id) or 'none'} SIZE={self.size.value()} BAG={bag_len} "
                    f"AUTO={int(self.timer.isActive())} TRIGGERS={trig_str} "
                    f"CLICK={int(self.settings.get('shuffle_click_counter', 0) or 0)}"
                    f"/{int(self.settings.get('clicks_per_shuffle', 5) or 5)} "
                    f"DEFAULT={int(self._default_mode)}"
                )
            elif cmd == "SHOW":
                self._restore_from_tray()
                reply = "SHOWN"
            elif cmd == "QUIT":
                reply = "QUIT"
                QTimer.singleShot(250, self._quit_application)
            sock.write(reply.encode("utf-8"))
            sock.flush()
            sock.disconnectFromServer()

    # --- UI Construction ---
    def build_ui(self) -> None:
        root_container = QWidget()
        root_vbox = QVBoxLayout(root_container)
        root_vbox.setContentsMargins(0, 0, 0, 0)
        root_vbox.setSpacing(0)
        self.setCentralWidget(root_container)

        header = QFrame()
        header.setObjectName("headerBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 14, 24, 14)
        hl.setSpacing(14)

        lbl_title = QLabel(APP_NAME)
        lbl_title.setObjectName("appTitle")

        hl.addWidget(lbl_title)
        hl.addStretch(1)

        switcher_frame = QFrame()
        switcher_frame.setObjectName("viewSwitcher")
        sw_layout = QHBoxLayout(switcher_frame)
        sw_layout.setContentsMargins(4, 4, 4, 4)
        sw_layout.setSpacing(4)

        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        self.view_tab_buttons = []
        tab_keys = ("tab_library", "tab_automation", "tab_about")
        for idx, key in enumerate(tab_keys):
            btn = self._translated_button(key)
            self.view_tab_buttons.append(btn)
            btn.setObjectName("viewTabBtn")
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            self.view_group.addButton(btn, idx)
            sw_layout.addWidget(btn)

        hl.addWidget(switcher_frame)
        hl.addStretch(1)

        self.active_badge = QLabel(f"{self.tr_key('active_prefix')}: —")
        self.active_badge.setObjectName("activeBadge")

        hdr_rand_btn = self._translated_button("btn_random_now")
        hdr_rand_btn.setObjectName("accentGhostBtn")
        hdr_rand_btn.clicked.connect(self.randomize)
        self.header_random_btn = hdr_rand_btn

        self.default_cursor_btn = self._translated_button("btn_default_cursor")
        self._bind_translation(
            self.default_cursor_btn, "default_cursor_hint", setter="setToolTip"
        )
        self.default_cursor_btn.setToolTip(self.tr_key("default_cursor_hint"))
        self.default_cursor_btn.clicked.connect(self.apply_default_cursor)

        hl.addWidget(self.active_badge)
        hl.addWidget(self.default_cursor_btn)
        hl.addWidget(hdr_rand_btn)
        root_vbox.addWidget(header)

        # Toast / banner feedback (apply & import success, per-click counts…)
        self.toast_bar = QFrame()
        self.toast_bar.setObjectName("toastBar")
        self.toast_bar.setProperty("kind", "success")
        toast_layout = QHBoxLayout(self.toast_bar)
        toast_layout.setContentsMargins(6, 4, 6, 4)
        toast_layout.setSpacing(6)
        self.toast_icon_lbl = QLabel("\u2713")
        self.toast_icon_lbl.setObjectName("toastIcon")
        self.toast_icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast_lbl = QLabel("")
        self.toast_lbl.setObjectName("toastText")
        self.toast_lbl.setWordWrap(True)
        self.toast_close_btn = QPushButton("\u00d7")
        self.toast_close_btn.setObjectName("toastCloseBtn")
        self._bind_translation(self.toast_close_btn, "close", setter="setToolTip")
        self.toast_close_btn.setToolTip(self.tr_key("close"))
        self.toast_close_btn.clicked.connect(lambda _c=False: self.hide_toast(animated=True))
        toast_layout.addWidget(self.toast_icon_lbl, 0)
        toast_layout.addWidget(self.toast_lbl, 1)
        toast_layout.addWidget(self.toast_close_btn)
        self._toast_opacity = QGraphicsOpacityEffect(self.toast_bar)
        self._toast_opacity.setOpacity(1.0)
        self.toast_bar.setGraphicsEffect(self._toast_opacity)
        self.toast_bar.setVisible(False)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(lambda: self.hide_toast(animated=True))
        root_vbox.addWidget(self.toast_bar)

        self.pages = QStackedWidget()
        root_vbox.addWidget(self.pages, 1)

        # === PAGE 1: LIBRARY ===
        home = QWidget()
        home_layout = QHBoxLayout(home)
        home_layout.setContentsMargins(0, 0, 0, 0)
        home_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebarPanel")
        sidebar.setMinimumWidth(360)
        sidebar.setMaximumWidth(420)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(20, 20, 20, 18)
        left.setSpacing(14)

        lib_heading = self._translated_section_title("theme_library")
        left.addWidget(lib_heading)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr_key("search_placeholder"))
        self._bind_translation(self.search, "search_placeholder", setter="setPlaceholderText")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_themes)

        self.source_filter = QComboBox()
        filter_keys = ("filter_all", "filter_user", "filter_system", "filter_pool")
        self.source_filter.addItems([self.tr_key(key) for key in filter_keys])
        for index, key in enumerate(filter_keys):
            self._bind_combo_item_translation(self.source_filter, index, key)
        self.source_filter.currentIndexChanged.connect(lambda _: self.filter_themes(self.search.text()))
        filter_row.addWidget(self.search, 3)
        filter_row.addWidget(self.source_filter, 2)
        left.addLayout(filter_row)

        self.list = ThemeLibraryList()
        self.list.setItemDelegate(ThemeItemDelegate(self.list))
        self.list.setIconSize(QSize(28, 28))
        self.list.setSpacing(6)
        self.list.currentItemChanged.connect(self.show_details)
        self.list.itemChanged.connect(self._on_list_item_checked)
        self.list.itemDoubleClicked.connect(lambda _: self.apply_selected())
        left.addWidget(self.list, 1)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        btn_import = QPushButton(f"+ {self.tr_key('btn_import')}")
        self._bind_translation(
            btn_import, "btn_import", formatter=lambda text: f"+ {text}"
        )
        btn_import.setObjectName("accentGhostBtn")
        import_menu = QMenu(btn_import)
        if sys.platform != "win32":
            section = import_menu.addSection(self.tr_key("import_section_xcursor"))
            self._bind_translation(section, "import_section_xcursor")
            action = import_menu.addAction(
                self.tr_key("act_import_archive"), self.import_pack_archive
            )
            self._bind_translation(action, "act_import_archive")
            action = import_menu.addAction(
                self.tr_key("act_import_folder"), self.import_pack_folder
            )
            self._bind_translation(action, "act_import_folder")
        section = import_menu.addSection(self.tr_key("import_section_windows"))
        self._bind_translation(section, "import_section_windows")
        for kind in ("zip", "folder", "file"):
            key = f"act_import_windows_{kind}"
            action = import_menu.addAction(
                self.tr_key(key),
                lambda _checked=False, source_kind=kind: self.import_windows_pack(kind=source_kind),
            )
            self._bind_translation(action, key)
        btn_import.setMenu(import_menu)

        btn_backup = self._translated_button("btn_backup")
        backup_menu = QMenu(btn_backup)
        action = backup_menu.addAction(
            self.tr_key("act_backup_create"), self.create_backup_archive
        )
        self._bind_translation(action, "act_backup_create")
        action = backup_menu.addAction(
            self.tr_key("act_backup_restore"), self.restore_backup_archive
        )
        self._bind_translation(action, "act_backup_restore")
        btn_backup.setMenu(backup_menu)

        btn_blz = self._translated_button("blz_guide_menu")
        btn_blz.clicked.connect(lambda _checked=False: self.show_blz_guide())

        btn_refresh = self._translated_button("btn_refresh")
        btn_refresh.clicked.connect(self.refresh)
        self.btn_refresh = btn_refresh

        btn_pool = self._translated_button("btn_pool_menu")
        pool_menu = QMenu(btn_pool)
        act_check_user = QAction(self.tr_key("btn_select_all_user"), pool_menu)
        self._bind_translation(act_check_user, "btn_select_all_user")
        act_check_user.triggered.connect(self._select_all_user_in_pool)
        act_uncheck_all = QAction(self.tr_key("btn_uncheck_all"), pool_menu)
        self._bind_translation(act_uncheck_all, "btn_uncheck_all")
        act_uncheck_all.triggered.connect(self._clear_all_in_pool)
        pool_menu.addAction(act_check_user)
        pool_menu.addAction(act_uncheck_all)
        btn_pool.setMenu(pool_menu)

        row1.addWidget(btn_import, 2)
        row1.addWidget(btn_refresh, 1)
        row1.addWidget(btn_pool, 1)
        left.addLayout(row1)

        resources_row = QHBoxLayout()
        resources_row.setSpacing(10)
        resources_row.addWidget(btn_blz, 2)
        resources_row.addWidget(btn_backup, 1)
        left.addLayout(resources_row)

        home_layout.addWidget(sidebar)

        right_scroll = QScrollArea()
        right_scroll.setObjectName("detailsScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        right_wrap = QWidget()
        right = QVBoxLayout(right_wrap)
        right.setContentsMargins(26, 22, 26, 20)
        right.setSpacing(18)
        self._details_layout = right

        header_block = QVBoxLayout()
        header_block.setSpacing(8)
        self._details_header_layout = header_block

        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        self.title = self._translated_label("select_pack_title")
        self.title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f8fafc;")
        self.btn_pack_info = _make_info_btn(
            self.tr_key("pack_info_hint"), self._show_pack_details_dialog
        )
        self._bind_translation(self.btn_pack_info, "pack_info_hint", setter="setToolTip")
        self.btn_pack_info.setEnabled(False)
        title_row.addWidget(self.title, 1)
        title_row.addWidget(self.btn_pack_info)
        header_block.addLayout(title_row)

        self.info = self._translated_label("scan_hint")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: #8b94a5; font-size: 12px;")
        header_block.addWidget(self.info)

        pack_actions = QHBoxLayout()
        pack_actions.setSpacing(10)
        pack_actions.setContentsMargins(0, 10, 0, 0)
        self._pack_actions_layout = pack_actions
        self.btn_open_dir = self._translated_button("btn_open_dir")
        self.btn_open_dir.setProperty("btnSize", "sm")
        self.btn_open_dir.clicked.connect(self.open_selected_folder)

        self.btn_mixed_random = self._translated_button("btn_mixed_random")
        self.btn_mixed_random.setObjectName("accentGhostBtn")
        self.btn_mixed_random.setProperty("btnSize", "sm")
        self.btn_mixed_random.setToolTip(self.tr_key("mixed_pack_hint"))
        self._bind_translation(self.btn_mixed_random, "mixed_pack_hint", setter="setToolTip")
        self.btn_mixed_random.clicked.connect(self.randomize_mixed)
        self.btn_mixed_random.setVisible(False)

        self.btn_rename = self._translated_button("btn_rename")
        self.btn_rename.setProperty("btnSize", "sm")
        self.btn_rename.clicked.connect(self.rename_pack)

        self.btn_export = self._translated_button("btn_export")
        self.btn_export.setProperty("btnSize", "sm")
        self.btn_export.clicked.connect(self.export_pack)

        self.btn_delete = self._translated_button("btn_delete")
        self.btn_delete.setObjectName("dangerBtn")
        self.btn_delete.setProperty("btnSize", "sm")
        self.btn_delete.clicked.connect(self.delete_pack)

        for b in (self.btn_mixed_random, self.btn_open_dir, self.btn_rename, self.btn_export, self.btn_delete):
            pack_actions.addWidget(b)
        pack_actions.addStretch()
        header_block.addLayout(pack_actions)
        right.addLayout(header_block)

        self.preview = CursorPreviewWidget(
            self.i18n, inherit_enabled=bool(self.settings.get("preview_inherit_parent", True))
        )
        # Let the details panel shrink the preview before it forces the whole
        # panel into a scroll area on larger windows.
        self.preview.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        self.preview.setMinimumHeight(280)
        self.preview.inherit_toggle.toggled.connect(self._on_preview_inherit_saved)
        self.preview.previewCursorActivated.connect(self._on_preview_cursor_activated)
        self.preview.previewCursorReleased.connect(self._on_preview_cursor_released)
        self.preview.mappingChanged.connect(self._on_cursor_mapping_changed)
        self.preview.restoreRequested.connect(self._on_restore_cursor_mappings)
        right.addWidget(self.preview, 1)
        self._preview_layout_index = right.count() - 1

        size_card = _make_card()
        self.size_card = size_card
        size_vbox = QVBoxLayout(size_card)
        size_vbox.setContentsMargins(20, 16, 20, 16)
        size_vbox.setSpacing(14)
        self._size_card_layout = size_vbox

        size_hdr = QHBoxLayout()
        self.size_title_lbl = _make_section_title(self._format_size_title(int(self.settings.get("size", 24))))
        self.instant_size_chk = self._translated_checkbox("chk_instant_size")
        self.instant_size_chk.setStyleSheet("font-size: 12px; color: #9ca3af;")
        self.instant_size_chk.setChecked(bool(self.settings.get("instant_size_apply", True)))
        self.instant_size_chk.toggled.connect(self._on_instant_size_toggled)
        size_hdr.addWidget(self.size_title_lbl)
        size_hdr.addStretch()
        size_hdr.addWidget(self.instant_size_chk)
        size_vbox.addLayout(size_hdr)

        self.size = QSlider(Qt.Orientation.Horizontal)
        self.size.setRange(16, 64)
        self.size.setTickInterval(8)
        self.size.setValue(int(self.settings.get("size", 24)))
        self.size.valueChanged.connect(self._on_size_changed)
        self.size.sliderReleased.connect(self._on_size_released)
        size_vbox.addWidget(self.size)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        self._preset_buttons: dict[int, QPushButton] = {}
        for px_val, label in ((16, "16px"), (24, "24px"), (32, ""), (48, "48px"), (64, "64px")):
            if px_val == 32:
                label = self.tr_key("size_default_preset", size=px_val)
            pbtn = QPushButton(label)
            pbtn.setObjectName("presetBtn")
            pbtn.setCheckable(True)
            pbtn.setChecked(self.size.value() == px_val)
            pbtn.clicked.connect(lambda _checked=False, v=px_val: self._select_preset_size(v))
            self._preset_buttons[px_val] = pbtn
            preset_row.addWidget(pbtn)

        preset_row.addStretch()

        self.btn_apply_size = self._translated_button("btn_apply_size")
        self.btn_apply_size.setProperty("btnSize", "sm")
        self.btn_apply_size.clicked.connect(lambda _c=False: self._apply_current_size_now(notify=True))
        preset_row.addWidget(self.btn_apply_size)
        size_vbox.addLayout(preset_row)

        right.addWidget(size_card)

        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        self.library_summary_lbl = QLabel("0 packs found")
        self.library_summary_lbl.setObjectName("mutedText")

        hotkey_str = self.settings.get("hotkey", "Ctrl+Alt+R")
        self.random_btn = QPushButton(f"{self.tr_key('btn_random_now')} ({hotkey_str})")
        self._bind_translation(
            self.random_btn,
            "btn_random_now",
            formatter=lambda text: f"{text} ({self.settings.get('hotkey', 'Ctrl+Alt+R')})",
        )
        self.random_btn.setMinimumHeight(40)
        self.random_btn.clicked.connect(self.randomize)

        self.apply_btn = self._translated_button("btn_apply_selected")
        self.apply_btn.setObjectName("primaryBtn")
        self.apply_btn.setMinimumHeight(40)
        self.apply_btn.clicked.connect(self.apply_selected)

        action_row.addWidget(self.library_summary_lbl)
        action_row.addStretch()
        action_row.addWidget(self.random_btn)
        action_row.addWidget(self.apply_btn)
        right.addLayout(action_row)
        right.addStretch(0)
        self._virtual_details_stretch_index = right.count() - 1

        right_scroll.setWidget(right_wrap)
        home_layout.addWidget(right_scroll, 1)
        self.pages.addWidget(home)

        # === PAGE 2: AUTOMATION & SYSTEM INTEGRATION TOGGLES ===
        auto_scroll, auto_vbox = _make_clamped_scroll(760)

        auto_vbox.addWidget(self._translated_section_title("grp_shuffle"))
        g_rand = _make_card()
        f_rand = QFormLayout(g_rand)
        f_rand.setContentsMargins(22, 20, 22, 20)
        f_rand.setSpacing(16)

        # --- Trigger situations (Cursor Shuffle 2.1) ---
        self.trigger_checks: dict[str, QCheckBox] = {}

        def _trig_row(trig_id: str, label_key: str) -> QCheckBox:
            chk = self._translated_checkbox(label_key)
            if trig_id in sanitize_triggers(self.settings.get("shuffle_triggers")):
                chk.setChecked(True)
            chk.toggled.connect(lambda _on, _tid=trig_id: self._on_triggers_changed())
            self.trigger_checks[trig_id] = chk
            return chk

        hint_lbl = self._translated_label("lbl_triggers_hint")
        hint_lbl.setObjectName("mutedText")
        hint_lbl.setWordWrap(True)
        per_role_hint_lbl = self._translated_label("trig_per_role_hint")
        per_role_hint_lbl.setObjectName("mutedText")
        per_role_hint_lbl.setWordWrap(True)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(12)
        self.interval = SettingsSpinBox()
        self.interval.setRange(1, 1440)
        self.interval.setSuffix(self.tr_key("suffix_minutes"))
        self._bind_translation(self.interval, "suffix_minutes", setter="setSuffix")
        self.interval.setValue(max(1, int(self.settings.get("interval_minutes", 30))))
        self.interval.valueChanged.connect(lambda _v: self._on_triggers_changed())
        self.countdown_lbl = QLabel(self.tr_key("status_off"))
        self.countdown_lbl.setStyleSheet("color: #8cb8ea; font-weight: 600;")
        interval_row.addWidget(self.interval)
        interval_row.addWidget(self.countdown_lbl)
        interval_row.addStretch()

        clicks_row = QHBoxLayout()
        clicks_row.setSpacing(12)
        self.clicks_per_shuffle = SettingsSpinBox()
        self.clicks_per_shuffle.setRange(1, 100)
        self.clicks_per_shuffle.setValue(max(1, int(self.settings.get("clicks_per_shuffle", 5))))
        self.clicks_per_shuffle.valueChanged.connect(lambda _v: self._on_triggers_changed())
        self.click_counter_lbl = QLabel("")
        self.click_counter_lbl.setObjectName("mutedText")
        self.clicks_unsupported_lbl = QLabel("")
        self.clicks_unsupported_lbl.setObjectName("mutedText")
        clicks_supported, _ = can_listen_global_mouse_clicks()
        self._bind_translation(self.clicks_unsupported_lbl, "clicks_unsupported_note")
        self.clicks_unsupported_lbl.setText(self.tr_key("clicks_unsupported_note"))
        clicks_row.addWidget(self.clicks_per_shuffle)
        clicks_row.addWidget(self.click_counter_lbl)
        clicks_row.addStretch()

        schedule_row = QHBoxLayout()
        schedule_row.setSpacing(12)
        self.schedule_times_edit = QLineEdit(str(self.settings.get("schedule_times", "08:00,12:00,18:00")))
        self.schedule_times_edit.setPlaceholderText("08:00,12:00,18:00")
        schedule_row.addWidget(self.schedule_times_edit, 1)

        idle_row = QHBoxLayout()
        idle_row.setSpacing(12)
        self.idle_minutes_spin = SettingsSpinBox()
        self.idle_minutes_spin.setRange(1, 480)
        self.idle_minutes_spin.setSuffix(self.tr_key("suffix_minutes"))
        self._bind_translation(self.idle_minutes_spin, "suffix_minutes", setter="setSuffix")
        self.idle_minutes_spin.setValue(max(1, int(self.settings.get("idle_minutes", 5))))
        idle_row.addWidget(self.idle_minutes_spin)
        idle_row.addStretch()

        startup_delay_row = QHBoxLayout()
        startup_delay_row.setSpacing(12)
        self.startup_delay_spin = SettingsSpinBox()
        self.startup_delay_spin.setRange(0, 60)
        self.startup_delay_spin.setSuffix(self.tr_key("suffix_seconds"))
        self._bind_translation(self.startup_delay_spin, "suffix_seconds", setter="setSuffix")
        self.startup_delay_spin.setValue(
            max(0, min(60, int(self.settings.get("startup_delay_seconds", 1))))
        )
        startup_delay_row.addWidget(self.startup_delay_spin)
        startup_delay_row.addStretch()

        per_role_row = QHBoxLayout()
        per_role_row.setSpacing(12)
        self.per_role_percent_spin = SettingsSpinBox()
        self.per_role_percent_spin.setRange(10, 100)
        self.per_role_percent_spin.setSuffix(" %")
        self.per_role_percent_spin.setValue(
            max(10, min(100, int(self.settings.get("per_role_random_percent", 100))))
        )
        per_role_row.addWidget(self.per_role_percent_spin)
        per_role_row.addStretch()

        self.per_role_avoid_check = self._translated_checkbox("chk_per_role_avoid_last")
        self.per_role_avoid_check.setChecked(bool(self.settings.get("per_role_avoid_last", True)))

        cooldown_row = QHBoxLayout()
        cooldown_row.setSpacing(12)
        self.auto_cooldown_spin = SettingsSpinBox()
        self.auto_cooldown_spin.setRange(0, 600)
        self.auto_cooldown_spin.setSuffix(self.tr_key("suffix_seconds"))
        self._bind_translation(self.auto_cooldown_spin, "suffix_seconds", setter="setSuffix")
        self.auto_cooldown_spin.setValue(
            max(0, min(600, int(self.settings.get("auto_cooldown_seconds", 20))))
        )
        cooldown_row.addWidget(self.auto_cooldown_spin)
        cooldown_row.addStretch()

        self.conflict_lbl = QLabel("")
        self.conflict_lbl.setWordWrap(True)
        self.conflict_lbl.setStyleSheet("color: #e8a33d; font-weight: 600;")

        self.pool_mode_combo = SettingsComboBox()
        for key, data in (
            ("pool_selected", "selected"),
            ("pool_user_only", "user_only"),
            ("pool_all", "all"),
        ):
            self.pool_mode_combo.addItem(self.tr_key(key), data)
            self._bind_combo_item_translation(
                self.pool_mode_combo, self.pool_mode_combo.count() - 1, key
            )
        saved_mode = self.settings.get("random_pool_mode", "selected")
        idx_mode = self.pool_mode_combo.findData(saved_mode)
        if idx_mode >= 0:
            self.pool_mode_combo.setCurrentIndex(idx_mode)

        bag_row = QHBoxLayout()
        bag_row.setSpacing(10)
        self.bag_status_lbl = QLabel("Shuffle Bag: \u2014")
        self.bag_status_lbl.setObjectName("mutedText")
        btn_reset_bag = self._translated_button("btn_reset_bag")
        btn_reset_bag.setProperty("btnSize", "xs")
        btn_reset_bag.clicked.connect(self._reset_shuffle_bag)
        self.btn_reset_bag = btn_reset_bag
        bag_row.addWidget(self.bag_status_lbl, 1)
        bag_row.addWidget(btn_reset_bag)

        self.reset_on_manual_check = self._translated_checkbox("chk_reset_manual")
        self.reset_on_manual_check.setChecked(bool(self.settings.get("reset_timer_on_manual", True)))

        f_rand.addRow(hint_lbl)
        f_rand.addRow(_trig_row("timer", "trig_timer"))
        self._add_translated_form_row(f_rand, "lbl_interval", interval_row)
        f_rand.addRow(_trig_row("clicks", "trig_clicks"))
        self._add_translated_form_row(f_rand, "lbl_clicks_per", clicks_row)
        if not clicks_supported:
            self.clicks_unsupported_lbl.setWordWrap(True)
            f_rand.addRow(self.clicks_unsupported_lbl)
        f_rand.addRow(_trig_row("startup", "trig_startup"))
        self._add_translated_form_row(f_rand, "lbl_startup_delay", startup_delay_row)
        f_rand.addRow(_trig_row("schedule", "trig_schedule"))
        self._add_translated_form_row(f_rand, "lbl_schedule_times", schedule_row)
        f_rand.addRow(_trig_row("per_role", "trig_per_role"))
        f_rand.addRow(per_role_hint_lbl)
        self._add_translated_form_row(f_rand, "lbl_per_role_percent", per_role_row)
        f_rand.addRow(self.per_role_avoid_check)
        idle_chk = _trig_row("idle", "trig_idle")
        f_rand.addRow(idle_chk)
        if not idle_supported():
            idle_chk.setChecked(False)
            idle_chk.setEnabled(False)
            idle_note = self._translated_label("trig_idle_unavailable")
            idle_note.setObjectName("mutedText")
            idle_note.setWordWrap(True)
            f_rand.addRow(idle_note)
        self._add_translated_form_row(f_rand, "lbl_idle_minutes", idle_row)
        self._add_translated_form_row(f_rand, "lbl_cooldown", cooldown_row)
        f_rand.addRow(self.conflict_lbl)
        self._add_translated_form_row(f_rand, "lbl_pool_source", self.pool_mode_combo)
        self._add_translated_form_row(f_rand, "lbl_bag_progress", bag_row)
        f_rand.addRow(self.reset_on_manual_check)
        auto_vbox.addWidget(g_rand)

        # --- Pin a fixed pack per cursor role ---
        auto_vbox.addWidget(self._translated_section_title("grp_pin_roles"))
        g_pin = _make_card()
        f_pin = QFormLayout(g_pin)
        f_pin.setContentsMargins(22, 20, 22, 20)
        f_pin.setSpacing(16)
        pin_hint = self._translated_label("lbl_pin_hint")
        pin_hint.setObjectName("mutedText")
        pin_hint.setWordWrap(True)
        f_pin.addRow(pin_hint)
        pin_grid = QGridLayout()
        pin_grid.setHorizontalSpacing(16)
        pin_grid.setVerticalSpacing(10)
        pin_grid.addWidget(self._translated_label("lbl_pin_role"), 0, 0)
        pin_grid.addWidget(self._translated_label("lbl_pin_theme"), 0, 1)
        self.pin_combos: dict[str, QComboBox] = {}
        self.pin_role_labels: dict[str, QLabel] = {}
        self._populating_pins = False
        for row_idx, role in enumerate(CANONICAL_ROLES, start=1):
            role_label = self._translated_label(self._role_translation_key(role))
            self.pin_role_labels[role] = role_label
            pin_grid.addWidget(role_label, row_idx, 0)
            combo = SettingsComboBox()
            combo.currentIndexChanged.connect(lambda _i, _r=role: self._on_pin_changed(_r))
            self.pin_combos[role] = combo
            pin_grid.addWidget(combo, row_idx, 1)
        pin_grid.setColumnStretch(1, 1)
        pin_widget = QWidget()
        pin_widget.setLayout(pin_grid)
        f_pin.addRow(pin_widget)
        auto_vbox.addWidget(g_pin)

        self._on_triggers_changed()

        auto_vbox.addWidget(self._translated_section_title("grp_toggles"))
        g_toggles = _make_card()
        f_toggles = QFormLayout(g_toggles)
        f_toggles.setContentsMargins(22, 20, 22, 20)
        f_toggles.setSpacing(16)

        self.autostart_toggle = self._translated_checkbox("chk_autostart")
        self.autostart_toggle.toggled.connect(self._on_autostart_toggled)

        self.gnome_shortcut_toggle = self._translated_checkbox("chk_global_shortcut")
        self.gnome_shortcut_toggle.toggled.connect(self._on_gnome_shortcut_toggled)

        gnome_sc_row = QHBoxLayout()
        gnome_sc_row.setSpacing(8)
        gnome_sc_row.setContentsMargins(0, 0, 0, 0)
        self.gnome_accel = QLineEdit(self.settings.get("gnome_shortcut", "<Primary><Alt>r"))
        self.gnome_accel.setPlaceholderText("<Primary><Alt>r")
        btn_update_gnome = self._translated_button("btn_update_accel")
        btn_update_gnome.setObjectName("accentGhostBtn")
        btn_update_gnome.clicked.connect(self._on_update_gnome_accel)
        gnome_sc_row.addWidget(self.gnome_accel, 1)
        gnome_sc_row.addWidget(btn_update_gnome)
        # QFormLayout hides labels and fields separately, so the accelerator row
        # needs its own container to disappear with the checkbox on Windows.
        self.gnome_accel_row = QWidget()
        self.gnome_accel_row.setLayout(gnome_sc_row)

        self.flatpak_override_toggle = self._translated_checkbox("chk_flatpak_override")
        self.flatpak_override_toggle.setEnabled(is_flatpak_override_supported())
        self.flatpak_override_toggle.toggled.connect(self._on_flatpak_override_toggled)

        self.hotkey = QLineEdit(self.settings.get("hotkey", "Ctrl+Alt+R"))
        self.hotkey.setPlaceholderText("Ctrl+Alt+R")

        cli_row = QHBoxLayout()
        cli_row.setSpacing(8)
        cli_hint = QLineEdit(build_cli_command("--random"))
        cli_hint.setReadOnly(True)
        cli_hint.setStyleSheet("color: #8b94a5; font-family: monospace; font-size: 12px;")
        self.btn_desktop_launcher = self._translated_button("btn_install_desktop")
        self.btn_desktop_launcher.setVisible(not IS_FLATPAK)
        self.btn_desktop_launcher.clicked.connect(self._on_toggle_desktop_launcher)
        cli_row.addWidget(cli_hint, 1)
        cli_row.addWidget(self.btn_desktop_launcher)

        f_toggles.addRow(self.autostart_toggle)
        f_toggles.addRow(self.gnome_shortcut_toggle)
        self._gnome_accel_label = self._add_translated_form_row(
            f_toggles, "lbl_gnome_accel", self.gnome_accel_row
        )
        if not GLOBAL_SHORTCUT_SUPPORTED:
            # No system-wide shortcut backend: hide instead of failing on toggle.
            for widget in (
                self.gnome_shortcut_toggle,
                self._gnome_accel_label,
                self.gnome_accel_row,
            ):
                widget.setVisible(False)
        f_toggles.addRow(self.flatpak_override_toggle)
        self._add_translated_form_row(f_toggles, "lbl_app_hotkey", self.hotkey)
        self._add_translated_form_row(f_toggles, "lbl_cli_cmd", cli_row)
        auto_vbox.addWidget(g_toggles)

        auto_vbox.addWidget(self._translated_section_title("grp_tray"))
        g_tray = _make_card()
        f_tray = QFormLayout(g_tray)
        f_tray.setContentsMargins(22, 20, 22, 20)
        f_tray.setSpacing(16)

        self.tray_info_lbl = QLabel(f"{self.tr_key('lbl_tray_status')}: {self.tray_status_msg}")
        self.tray_info_lbl.setStyleSheet("color: #54b882;" if self.tray_supported else "color: #d8b46c;")

        self.close_behavior_combo = SettingsComboBox()
        for key, data in (
            ("close_auto", "auto"),
            ("close_tray", "tray"),
            ("close_minimize", "minimize"),
            ("close_quit", "quit"),
        ):
            self.close_behavior_combo.addItem(self.tr_key(key), data)
            self._bind_combo_item_translation(
                self.close_behavior_combo, self.close_behavior_combo.count() - 1, key
            )
        cb_idx = self.close_behavior_combo.findData(self.settings.get("close_behavior", "auto"))
        if cb_idx >= 0:
            self.close_behavior_combo.setCurrentIndex(cb_idx)

        self.lang_combo = SettingsComboBox()
        self.lang_combo.addItem(self.tr_key("lang_auto"), "auto")
        self._bind_combo_item_translation(self.lang_combo, 0, "lang_auto")
        self.lang_combo.addItem("Tiếng Việt", "vi")
        self.lang_combo.addItem("English", "en")
        l_idx = self.lang_combo.findData(self.settings.get("language", "auto"))
        if l_idx >= 0:
            self.lang_combo.setCurrentIndex(l_idx)
        f_tray.addRow(self.tray_info_lbl)
        self._add_translated_form_row(f_tray, "lbl_close_action", self.close_behavior_combo)
        self._add_translated_form_row(f_tray, "lbl_language", self.lang_combo)
        auto_vbox.addWidget(g_tray)

        save_row = QHBoxLayout()
        self.save_btn = self._translated_button("btn_save_all")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.setMinimumHeight(40)
        self.save_btn.clicked.connect(self.save_preferences)
        save_row.addStretch()
        save_row.addWidget(self.save_btn)
        auto_vbox.addLayout(save_row)
        auto_vbox.addStretch()

        self.pages.addWidget(auto_scroll)

        # === PAGE 3: ABOUT & DIAGNOSTICS ===
        about_scroll, al = _make_clamped_scroll(760)

        hero = QWidget()
        hero_vbox = QVBoxLayout(hero)
        hero_vbox.setContentsMargins(0, 10, 0, 10)
        hero_vbox.setSpacing(10)
        hero_vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)

        h_about = QLabel(APP_NAME)
        h_about.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h_about.setStyleSheet("font-size: 20px; font-weight: 700; color: #f8fafc;")
        hero_vbox.addWidget(h_about)

        ver_pill = QLabel(f"v{APP_VERSION}  ·  {APP_ID}")
        ver_pill.setObjectName("versionPill")
        ver_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_vbox.addWidget(ver_pill, alignment=Qt.AlignmentFlag.AlignCenter)

        self.check_updates_btn = self._translated_button("check_for_updates")
        self.check_updates_btn.setVisible(sys.platform == "win32")
        self.check_updates_btn.clicked.connect(lambda: self.check_for_updates(manual=True))
        self.update_status_lbl = QLabel("")
        self.update_status_lbl.setObjectName("mutedText")
        self.update_status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_status_lbl.setWordWrap(True)
        self.update_status_lbl.setVisible(sys.platform == "win32")
        hero_vbox.addWidget(self.check_updates_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        hero_vbox.addWidget(self.update_status_lbl)

        sub_about = self._translated_label("app_subtitle")
        sub_about.setObjectName("mutedText")
        sub_about.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_vbox.addWidget(sub_about)
        al.addWidget(hero)

        al.addWidget(self._translated_section_title("about_diag_title"))
        diag_box = _make_card()
        df = QFormLayout(diag_box)
        df.setContentsMargins(22, 20, 22, 20)
        df.setSpacing(14)
        self._add_translated_form_row(df, "about_diag_distro", QLabel(distro_label()))
        self._add_translated_form_row(
            df, "about_diag_desktop", QLabel(f"{self.de_name} ({self.display_proto})")
        )
        self._about_flatpak_value_key = "about_flatpak_active" if IS_FLATPAK else "about_host_native"
        self.about_flatpak_value_lbl = QLabel(self.tr_key(self._about_flatpak_value_key))
        self._add_translated_form_row(df, "about_diag_flatpak", self.about_flatpak_value_lbl)
        self.about_tray_value_lbl = QLabel(self.tray_status_msg)
        self._add_translated_form_row(df, "about_diag_tray", self.about_tray_value_lbl)
        self._add_translated_form_row(
            df, "about_diag_user_dirs", QLabel(", ".join(str(path) for path in get_user_theme_dirs()))
        )
        self._add_translated_form_row(
            df, "about_diag_system_dirs", QLabel(", ".join(str(p) for p in get_system_theme_dirs()))
        )
        self._add_translated_form_row(df, "about_diag_config", QLabel(str(CONFIG_FILE)))
        al.addWidget(diag_box)

        how_row = QHBoxLayout()
        btn_how = self._translated_button("how_it_works_btn")
        btn_how.clicked.connect(self._show_how_it_works_dialog)
        how_row.addStretch()
        how_row.addWidget(btn_how)
        how_row.addStretch()
        al.addLayout(how_row)
        al.addStretch()
        self.pages.addWidget(about_scroll)

        self.status_left_lbl = QLabel()
        self.status_left_lbl.setStyleSheet("color: #9ca3af;")
        self.statusBar().addWidget(self.status_left_lbl, 1)

        self.status_right_lbl = QLabel()
        self.status_right_lbl.setStyleSheet("color: #7c8596;")
        self.statusBar().addPermanentWidget(self.status_right_lbl)

        self._update_status_indicator()
        self.view_group.idClicked.connect(self._on_view_switched)
        self._update_compact_density()
        self._button_feedback.attach(self)

    def _stop_page_fade(self) -> None:
        if self._page_fade_anim is not None:
            self._page_fade_anim.stop()
            self._page_fade_anim.deleteLater()
            self._page_fade_anim = None
        if self._page_fade_widget is not None:
            try:
                self._page_fade_widget.setGraphicsEffect(None)
            except RuntimeError:
                pass
            self._page_fade_widget = None

    def _animate_page_enter(self, page: QWidget | None) -> None:
        self._stop_page_fade()
        if page is None or not self.isVisible():
            return
        effect = QGraphicsOpacityEffect(page)
        effect.setOpacity(0.72)
        page.setGraphicsEffect(effect)
        anim = QVariantAnimation(self)
        anim.setDuration(140)
        anim.setStartValue(0.72)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _on_fade_value(v) -> None:
            if self._page_fade_anim is not anim:
                return
            try:
                effect.setOpacity(float(v))
            except RuntimeError:
                pass

        anim.valueChanged.connect(_on_fade_value)

        def _cleanup() -> None:
            if self._page_fade_anim is anim:
                self._page_fade_anim = None
            if self._page_fade_widget is page:
                try:
                    page.setGraphicsEffect(None)
                except RuntimeError:
                    pass
                self._page_fade_widget = None
            anim.deleteLater()

        anim.finished.connect(_cleanup)
        self._page_fade_anim = anim
        self._page_fade_widget = page
        anim.start()

    def _on_view_switched(self, idx: int) -> None:
        previous_idx = self.pages.currentIndex()
        self.pages.setCurrentIndex(idx)
        if idx != previous_idx:
            self._animate_page_enter(self.pages.widget(idx))
        # Only Automation displays system integration toggles; run subprocess
        # probes off-thread so tab clicks never stall the UI.
        if idx == 1:
            self._sync_system_toggles_async()

    # --- 2-Way System Toggle Sync & Handlers ---
    def _apply_local_toggles(self) -> None:
        self._syncing_toggles = True
        try:
            self.autostart_toggle.setChecked(is_autostart_enabled())
            if not IS_FLATPAK:
                installed = is_desktop_launcher_installed()
                self.btn_desktop_launcher.setText(
                    self.tr_key("btn_remove_desktop") if installed else self.tr_key("btn_install_desktop")
                )
        finally:
            self._syncing_toggles = False
        self._update_status_indicator()

    def _sync_system_toggles(self) -> None:
        self._toggle_sync_revision += 1
        self._syncing_toggles = True
        try:
            self.autostart_toggle.setChecked(is_autostart_enabled())
            self.gnome_shortcut_toggle.setChecked(is_gnome_shortcut_registered())
            if is_flatpak_override_supported():
                self.flatpak_override_toggle.setChecked(is_flatpak_cursor_override_enabled())
            if not IS_FLATPAK:
                installed = is_desktop_launcher_installed()
                self.btn_desktop_launcher.setText(
                    self.tr_key("btn_remove_desktop") if installed else self.tr_key("btn_install_desktop")
                )
        finally:
            self._syncing_toggles = False
        self._update_status_indicator()

    def _sync_system_toggles_async(self) -> None:
        self._apply_local_toggles()
        if self._toggle_sync_running or getattr(self, "_quitting", False):
            return
        self._toggle_sync_running = True
        revision = self._toggle_sync_revision
        check_flatpak = is_flatpak_override_supported()

        def _probe(_progress):
            return (
                is_gnome_shortcut_registered(),
                is_flatpak_cursor_override_enabled() if check_flatpak else None,
            )

        task = _BackgroundTask(_probe, self)
        self._background_tasks.append(task)

        def _finish(result=None) -> None:
            self._toggle_sync_running = False
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            if (
                result is None
                or getattr(self, "_quitting", False)
                or revision != self._toggle_sync_revision
            ):
                return
            shortcut_on, flatpak_on = result
            self._syncing_toggles = True
            try:
                self.gnome_shortcut_toggle.setChecked(bool(shortcut_on))
                if flatpak_on is not None:
                    self.flatpak_override_toggle.setChecked(bool(flatpak_on))
            finally:
                self._syncing_toggles = False
            self._update_status_indicator()

        task.succeeded.connect(_finish)
        task.failed.connect(lambda _msg: _finish(None))
        task.cancelled.connect(lambda: _finish(None))
        task.start()

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        ok, msg = set_autostart_enabled(checked)
        self.statusBar().showMessage(msg, 4500)
        if not ok:
            self._syncing_toggles = True
            self.autostart_toggle.setChecked(not checked)
            self._syncing_toggles = False
            QMessageBox.warning(self, APP_NAME, msg)
        self._update_status_indicator()

    def _on_gnome_shortcut_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        if checked and not supports_global_shortcut():
            self._syncing_toggles = True
            self.gnome_shortcut_toggle.setChecked(False)
            self._syncing_toggles = False
            QMessageBox.warning(self, APP_NAME, self.tr_key("gnome_gsettings_missing"))
            return
        if checked:
            accel = self.gnome_accel.text().strip() or "<Primary><Alt>r"
            self.settings["gnome_shortcut"] = accel
            self.save_settings()
            ok, msg = register_gnome_custom_shortcut(accel)
        else:
            ok, msg = unregister_gnome_custom_shortcut()
        self.statusBar().showMessage(msg, 4500)
        if not ok:
            self._syncing_toggles = True
            self.gnome_shortcut_toggle.setChecked(not checked)
            self._syncing_toggles = False
            QMessageBox.warning(self, APP_NAME, msg)

    def _on_update_gnome_accel(self) -> None:
        accel = self.gnome_accel.text().strip() or "<Primary><Alt>r"
        self.settings["gnome_shortcut"] = accel
        self.save_settings()
        ok, msg = register_gnome_custom_shortcut(accel)
        if ok:
            self._syncing_toggles = True
            self.gnome_shortcut_toggle.setChecked(True)
            self._syncing_toggles = False
            QMessageBox.information(self, APP_NAME, msg)
        else:
            QMessageBox.warning(self, APP_NAME, msg)

    def _on_flatpak_override_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        ok, msg = set_flatpak_cursor_override(checked)
        self.statusBar().showMessage(msg, 4500)
        if not ok:
            self._syncing_toggles = True
            self.flatpak_override_toggle.setChecked(not checked)
            self._syncing_toggles = False
            QMessageBox.warning(self, APP_NAME, msg)

    def _on_toggle_desktop_launcher(self) -> None:
        currently = is_desktop_launcher_installed()
        ok, msg = set_desktop_launcher_installed(not currently)
        self._sync_system_toggles()
        if ok:
            QMessageBox.information(self, APP_NAME, msg)
        else:
            QMessageBox.warning(self, APP_NAME, msg)

    def _on_preview_inherit_saved(self, checked: bool) -> None:
        self.settings["preview_inherit_parent"] = checked
        self.save_settings()

    def _cursor_mappings_for(self, theme_id: str) -> dict[str, str]:
        all_mappings = self.settings.get("cursor_mappings", {})
        if not isinstance(all_mappings, dict):
            return {}
        mappings = all_mappings.get(theme_id, {})
        if not isinstance(mappings, dict):
            return {}
        return {
            target: source
            for target, source in mappings.items()
            if isinstance(target, str) and isinstance(source, str)
        }

    def _on_preview_cursor_activated(self, name: str) -> None:
        """Mirror the clicked cursor on the desktop and explain the flow once."""
        if not self.settings.get("preview_click_hint_seen", False):
            self.settings["preview_click_hint_seen"] = True
            self.save_settings()
            self.show_toast(
                self.tr_key("toast_preview_cursor_hint"), kind="info", timeout_ms=7000
            )
        self._start_desktop_cursor_preview(name)

    def _on_preview_cursor_released(self) -> None:
        self._stop_desktop_cursor_preview()

    # --- Desktop cursor preview -------------------------------------------
    def _preview_cursor_size(self) -> int:
        try:
            return max(8, int(self.settings.get("size", 24) or 24))
        except (TypeError, ValueError):
            return 24

    def _start_desktop_cursor_preview(self, name: str) -> None:
        """Temporarily apply the previewed cursor to the whole desktop.

        The preview must never cost the user their real cursor, so the current
        desktop theme is snapshotted first; when it cannot be read confidently
        the preview stays inside the app instead of guessing a restore value.
        """
        try:
            if not supports_desktop_cursor_preview():
                return
            cursor_path = self.preview.active_preview_cursor_path()
            if cursor_path is None:
                return
            if self._desktop_preview_snapshot is None:
                snapshot = current_cursor_theme()
                if not snapshot or not snapshot.get("theme"):
                    return
                self._desktop_preview_snapshot = snapshot
            size = self._preview_cursor_size()
            try:
                theme_id, _theme_path = create_preview_cursor_theme(
                    cursor_path,
                    USER_THEMES,
                    inherits=self.current_id,
                    display_label=name or "Preview",
                )
            except (OSError, ValueError):
                self._restore_desktop_cursor_preview()
                return
            if theme_id == self._desktop_preview_theme_id:
                return  # same source cursor: the desktop already shows it
            ok, _errors = apply_theme(theme_id, size)
            if not ok:
                self._restore_desktop_cursor_preview()
                return
            self._desktop_preview_theme_id = theme_id
        except Exception:
            # A preview is a nicety: never let a backend hiccup break the UI.
            self._restore_desktop_cursor_preview()

    def _stop_desktop_cursor_preview(self) -> None:
        self._restore_desktop_cursor_preview()

    def _restore_desktop_cursor_preview(self) -> None:
        """Put the pre-preview cursor theme back and drop the throwaway theme."""
        snapshot = self._desktop_preview_snapshot
        self._desktop_preview_theme_id = ""
        if snapshot is not None:
            restored = False
            try:
                ok, _errors = restore_cursor_theme(snapshot)
                restored = bool(ok)
            except Exception:
                restored = False
            if not restored:
                # Keep both the snapshot and the theme: the desktop may still
                # reference it, and the next attempt (or launch) retries.
                return
            self._desktop_preview_snapshot = None
        try:
            remove_preview_cursor_themes(USER_THEMES)
        except Exception:
            pass

    def _cleanup_interrupted_desktop_preview(self) -> None:
        """Repair a desktop left on a preview theme by a crash or force-quit."""
        try:
            stale = remove_preview_cursor_themes(USER_THEMES)
        except Exception:
            return
        if not stale:
            return
        try:
            current = current_cursor_theme()
            active = str(current.get("theme") or "")
            if not is_preview_theme_id(active):
                return
            size = self._preview_cursor_size()
            saved = str(self.settings.get("active_theme") or "")
            if saved and not self._default_mode:
                apply_theme(saved, size)
            else:
                reset_to_default(size)
        except Exception:
            pass

    def _on_cursor_mapping_changed(self, target: str, source: str) -> None:
        theme = self.selected()
        if theme is None:
            return
        all_mappings = self.settings.setdefault("cursor_mappings", {})
        if not isinstance(all_mappings, dict):
            all_mappings = {}
            self.settings["cursor_mappings"] = all_mappings
        mappings = all_mappings.setdefault(theme["id"], {})
        if not isinstance(mappings, dict):
            mappings = {}
            all_mappings[theme["id"]] = mappings
        if target == source:
            mappings.pop(target, None)
        else:
            mappings[target] = source
        if not mappings:
            all_mappings.pop(theme["id"], None)
        self.save_settings()
        self.statusBar().showMessage(self.tr_key("preview_mapping_pending"), 4000)

    def _on_restore_cursor_mappings(self) -> None:
        theme = self.selected()
        if theme is None:
            return
        all_mappings = self.settings.get("cursor_mappings", {})
        if isinstance(all_mappings, dict):
            all_mappings.pop(theme["id"], None)
        self.save_settings()
        if self._default_mode:
            self.show_toast(self.tr_key("toast_default_mode_active"), kind="info")
            return
        self._apply_by_id(theme["id"], show_dialog=False)

    def _on_instant_size_toggled(self, checked: bool) -> None:
        self.settings["instant_size_apply"] = checked
        self.save_settings()

    # --- Size & Status Helpers ---
    def _format_size_title(self, px: int) -> str:
        if px <= 24:
            scale_key = "size_scale_compact"
        elif px <= 36:
            scale_key = "size_scale_standard"
        elif px <= 48:
            scale_key = "size_scale_large"
        else:
            scale_key = "size_scale_extra_large"
        return f"{self.tr_key('size_group')}: {px} px ({self.tr_key(scale_key)})"

    def _sync_preset_buttons(self, px: int) -> None:
        for val, btn in self._preset_buttons.items():
            btn.setChecked(val == px)

    def _select_preset_size(self, px: int) -> None:
        self.size.setValue(px)
        self._sync_preset_buttons(px)
        btn = self._preset_buttons.get(px)
        if self.settings.get("instant_size_apply", True):
            self._apply_current_size_now(notify=True, trigger_button=btn)
        else:
            self._pulse_button(btn, "info")

    def _flush_size_preview(self) -> None:
        pending = self._pending_size_preview
        self._pending_size_preview = None
        if pending is None or getattr(self, "_quitting", False):
            return
        theme_path, px, mappings = pending
        self.preview.load_theme(theme_path, px, mappings)

    def _on_size_changed(self, value: int) -> None:
        self.size_title_lbl.setText(self._format_size_title(value))
        self._sync_preset_buttons(value)
        t = self.selected()
        if not t:
            return
        payload = (Path(t["path"]), value, self._cursor_mappings_for(t["id"]))
        if self.size.isSliderDown():
            # Coalesce rapid drag steps so the decode pool stays responsive.
            self._pending_size_preview = payload
            self._size_preview_timer.start()
        else:
            self._size_preview_timer.stop()
            self._pending_size_preview = None
            self.preview.load_theme(*payload)

    def _on_size_released(self) -> None:
        if self._pending_size_preview is not None:
            self._size_preview_timer.stop()
            self._flush_size_preview()
        if self.settings.get("instant_size_apply", True):
            self._apply_current_size_now()

    def _apply_current_size_now(
        self,
        *_args,
        notify: bool = False,
        trigger_button: QPushButton | None = None,
    ) -> None:
        px = self.size.value()
        pulse_target = trigger_button or getattr(self, "btn_apply_size", None)
        if getattr(self, "_default_mode", False):
            self.settings["size"] = px
            self.save_settings()
            self._update_status_indicator()
            self._pulse_button(pulse_target, "info")
            if notify:
                self.show_toast(
                    self.tr_key("toast_size_applied", size=px), kind="info", timeout_ms=2500
                )
            return
        target_id = self.current_id
        if not target_id:
            t = self.selected()
            if t:
                target_id = t["id"]
        if target_id:
            custom_base_id = (
                self.settings.get("custom_cursor_base_id", "")
                if target_id == self.current_id
                else ""
            )
            ok = self._apply_by_id(
                target_id,
                show_dialog=False,
                custom_base_id=custom_base_id,
            )
            self._pulse_button(pulse_target, "success" if ok else "error")
            if trigger_button is not None and trigger_button is not getattr(self, "btn_apply_size", None):
                self._pulse_button(getattr(self, "btn_apply_size", None), "success" if ok else "error")
            if ok and notify:
                self.show_toast(
                    self.tr_key("toast_size_applied", size=px), kind="success", timeout_ms=2500
                )
        else:
            self.settings["size"] = px
            self.save_settings()
            self._update_status_indicator()
            self._pulse_button(pulse_target, "success")
            if notify:
                self.show_toast(
                    self.tr_key("toast_size_applied", size=px), kind="success", timeout_ms=2500
                )

    def _format_countdown_short(self) -> str:
        if not self.timer.isActive() or self._next_random_ts <= 0:
            return self.tr_key("status_off")
        rem = max(0, int(self._next_random_ts - time.time()))
        mins, secs = divmod(rem, 60)
        hours, mins = divmod(mins, 60)
        if hours > 0:
            return f"{hours:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    def _shuffle_status_text(self) -> str:
        """Short trigger-aware progress string for the bag row + status bar."""
        triggers = sanitize_triggers(self.settings.get("shuffle_triggers"))
        bag = self.settings.get("shuffle_bag", []) or []
        parts: list[str] = []
        if "clicks" in triggers:
            needed = int(self.settings.get("clicks_per_shuffle", 5) or 5)
            counter = int(self.settings.get("shuffle_click_counter", 0) or 0)
            parts.append(f"{counter}/{needed}")
        if "per_role" in triggers:
            assignments = self.settings.get("per_role_last_assignments", {}) or {}
            distinct = len(set(assignments.values())) if isinstance(assignments, dict) else 0
            parts.append(
                self.tr_key("mixed_theme_count", count=distinct) if distinct else "\u2014"
            )
        parts.append(self.tr_key("bag_remaining", n=len(bag)))
        return " \u00b7 ".join(parts)

    def _update_status_indicator(self) -> None:
        paused = getattr(self, "_default_mode", False)
        theme_txt = self.tr_key("status_default") if paused else self.current_id or self.tr_key("active_unset")
        px = self.size.value()
        active_text = self.tr_key("status_default") if paused else f"{self.tr_key('active_prefix')}: {theme_txt} · {px}px"
        self._set_label_if_changed(self.active_badge, active_text)

        self._set_label_if_changed(self.bag_status_lbl, self._shuffle_status_text())
        if hasattr(self, "trigger_checks"):
            self._on_triggers_changed()

        total_packs = len(self.themes)
        pool_count = len(get_shuffle_pool(self.themes, self.settings)) if self.themes else len(
            self.settings.get("random_included", [])
        )
        self._set_label_if_changed(
            self.library_summary_lbl,
            self.tr_key("library_summary", total=total_packs, in_pool=pool_count),
        )

        if hasattr(self, "source_filter") and self.source_filter.count() > 0:
            base_all = self.tr_key("filter_all")
            label = f"{base_all} ({total_packs})"
            if self.source_filter.itemText(0) != label:
                self.source_filter.setItemText(0, label)

        if getattr(self, "_scan_running", False):
            status_text = self.tr_key("status_scanning")
        elif paused:
            status_text = f"● {self.tr_key('status_default')}   |   {self.tr_key('status_default_paused')}"
        else:
            cd_str = self._format_countdown_short()
            status_text = (
                f"● {self.tr_key('active_prefix')}: {theme_txt} ({px} px)   |   "
                f"{self._shuffle_status_text()}   |   "
                f"{self.tr_key('status_next_rotation', time=cd_str)}"
            )
        self._set_label_if_changed(self.status_left_lbl, status_text)
        autostart_key = (
            "status_autostart_enabled"
            if is_autostart_enabled()
            else "status_autostart_disabled"
        )
        autostart_str = self.tr_key(autostart_key)
        hotkey_str = self.tr_key("status_off") if paused else self.settings.get("hotkey", "Ctrl+Alt+R")
        self._set_label_if_changed(
            self.status_right_lbl,
            "   |   ".join(
                (
                    self.tr_key(
                        "status_platform", name=self.de_name, protocol=self.display_proto
                    ),
                    self.tr_key("status_autostart", state=autostart_str),
                    self.tr_key("status_hotkey", hotkey=hotkey_str),
                )
            ),
        )

    def _tick_countdown(self) -> None:
        if not self.timer.isActive() or self._next_random_ts <= 0:
            self._set_label_if_changed(self.countdown_lbl, self.tr_key("status_off"))
            if self.countdown_ticker.interval() != 5000:
                self.countdown_ticker.setInterval(5000)
        else:
            prefix = self.tr_key("status_next_in")
            self._set_label_if_changed(
                self.countdown_lbl, f"{prefix}: {self._format_countdown_short()}"
            )
            if self.countdown_ticker.interval() != 1000 and self.isVisible():
                self.countdown_ticker.setInterval(1000)
        self._update_status_indicator()

    def _reset_shuffle_bag(self) -> None:
        self.settings["shuffle_bag"] = []
        self.settings["role_bags"] = {}
        self.settings["shuffle_click_counter"] = 0
        self.save_settings()
        self._update_status_indicator()
        self._pulse_button(getattr(self, "btn_reset_bag", None), "info")
        self.show_toast(self.tr_key("toast_bag_reshuffled"), kind="info", timeout_ms=3000)

    # --- Pinned roles: one fixed pack per cursor function ---
    @staticmethod
    def _role_translation_key(role: str) -> str:
        """Return the explicit i18n key for a canonical cursor role."""
        return {
            "default": "role_default",
            "help": "role_help",
            "progress": "role_progress",
            "wait": "role_wait",
            "crosshair": "role_crosshair",
            "text": "role_text",
            "pencil": "role_pencil",
            "not-allowed": "role_not_allowed",
            "size_ver": "role_size_ver",
            "size_hor": "role_size_hor",
            "size_fdiag": "role_size_fdiag",
            "size_bdiag": "role_size_bdiag",
            "fleur": "role_fleur",
            "up-arrow": "role_up_arrow",
            "pointer": "role_pointer",
        }.get(role, "")

    def _role_display_name(self, role: str) -> str:
        """Return the translated, human-readable name for a canonical cursor role."""
        key = self._role_translation_key(role)
        return self.tr_key(key) if key else role

    def _rebuild_pin_combos(self) -> None:
        """Refresh the pin dropdowns from the current theme library."""
        if not hasattr(self, "pin_combos"):
            return
        self._populating_pins = True
        pins = sanitize_pinned_roles(self.settings.get("pinned_roles"))
        for role, combo in self.pin_combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(self.tr_key("pin_none"), "")
            for theme in self.themes:
                if not is_generated_theme(theme):
                    combo.addItem(theme["name"], theme["id"])
            idx = combo.findData(pins.get(role, ""))
            combo.setCurrentIndex(max(0, idx))
            combo.blockSignals(False)
        self._populating_pins = False

    def _on_pin_changed(self, role: str) -> None:
        if getattr(self, "_populating_pins", False) or not hasattr(self, "pin_combos"):
            return
        combo = self.pin_combos.get(role)
        if combo is None:
            return
        theme_id = combo.currentData() or ""
        pins = sanitize_pinned_roles(self.settings.get("pinned_roles"))
        if theme_id:
            pins[role] = theme_id
        else:
            pins.pop(role, None)
        self.settings["pinned_roles"] = pins
        self.save_settings()
        self._on_triggers_changed()
        if self._default_mode:
            self.show_toast(self.tr_key("toast_default_mode_active"), kind="info")
        elif theme_id:
            name = next((th["name"] for th in self.themes if th["id"] == theme_id), theme_id)
            role_name = self._role_display_name(role)
            message = self.tr_key("pin_applied_toast", role=role_name, name=name)
            self.show_toast(message, kind="success")
        else:
            role_name = self._role_display_name(role)
            self.show_toast(self.tr_key("pin_cleared_toast", role=role_name), kind="info")
        if pins and self.themes and not self._default_mode:
            self._apply_pins_now()

    def _apply_pins_now(self) -> bool:
        """Materialise base + pinned roles as a mixed theme and apply it now."""
        if getattr(self, "_default_mode", False):
            return False
        by_id_all = {
            th["id"]: Path(th["path"])
            for th in self.themes
            if not is_generated_theme(th) and th.get("path")
        }
        pins = {r: tid for r, tid in sanitize_pinned_roles(self.settings.get("pinned_roles")).items()
                if tid in by_id_all}
        if not pins or not by_id_all:
            return False
        pool = [
            th for th in get_shuffle_pool(self.themes, self.settings)
            if th["id"] in by_id_all
        ] or [th for th in self.themes if th["id"] in by_id_all]
        base_id = self.current_id if self.current_id in by_id_all else pool[0]["id"]
        assignments = {role: base_id for role in CANONICAL_ROLES}
        assignments.update(pins)
        sources = {base_id: by_id_all[base_id]}
        for tid in pins.values():
            sources[tid] = by_id_all[tid]
        try:
            mixed_id, _mixed_path = generate_mixed_cursor_theme(
                sources, assignments, USER_THEMES, display_label="Pinned",
            )
        except (OSError, ValueError) as exc:
            self.show_toast(str(exc), kind="error")
            return False
        self.settings["per_role_last_assignments"] = dict(assignments)
        return self._apply_by_id(mixed_id, show_dialog=False, custom_base_id=base_id)

    # --- System Tray ---
    def setup_tray(self) -> None:
        self.tray: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray = QSystemTrayIcon(self._build_tray_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._offer_pending_update)

        self.tray_menu = QMenu(self)
        act_show = QAction(self.tr_key("tray_open_app"), self)
        act_show.triggered.connect(self._restore_from_tray)
        self.tray_show_action = act_show

        act_rand = QAction(self.tr_key("btn_random_now"), self)
        act_rand.triggered.connect(self.randomize)
        self.tray_random_action = act_rand

        act_default = QAction(self.tr_key("btn_default_cursor"), self)
        act_default.triggered.connect(self.apply_default_cursor)
        self.tray_default_action = act_default

        self.tray_quick_menu = QMenu(self.tr_key("tray_quick_apply"), self.tray_menu)

        act_quit = QAction(self.tr_key("tray_quit"), self)
        act_quit.triggered.connect(self._quit_application)
        self.tray_quit_action = act_quit

        self.tray_menu.addAction(act_show)
        self.tray_menu.addAction(act_rand)
        self.tray_menu.addAction(act_default)
        act_blz_guide = QAction(self.tr_key("blz_guide_menu"), self)
        act_blz_guide.triggered.connect(lambda _checked=False: self.show_blz_guide())
        self.tray_blz_action = act_blz_guide
        self.tray_menu.addAction(act_blz_guide)
        self.tray_menu.addMenu(self.tray_quick_menu)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(act_quit)

        self.tray.setContextMenu(self.tray_menu)
        self.tray.show()

    def _retranslate_tray_menu(self) -> None:
        """Update tray-only actions when the interface language changes."""
        for attribute, key in (
            ("tray_show_action", "tray_open_app"),
            ("tray_random_action", "btn_random_now"),
            ("tray_default_action", "btn_default_cursor"),
            ("tray_blz_action", "blz_guide_menu"),
            ("tray_quit_action", "tray_quit"),
        ):
            action = getattr(self, attribute, None)
            if action is not None:
                action.setText(self.tr_key(key))
        quick_menu = getattr(self, "tray_quick_menu", None)
        if quick_menu is not None:
            quick_menu.setTitle(self.tr_key("tray_quick_apply"))

    def _build_tray_icon(self) -> QIcon:
        if self.current_id and not getattr(self, "_default_mode", False):
            for root in (*get_user_theme_dirs(), *get_system_theme_dirs()):
                cfile = root / self.current_id / "cursors" / "left_ptr"
                if cfile.is_file():
                    frames = parse_xcursor(cfile, 32)
                    if frames:
                        return QIcon(QPixmap.fromImage(frames[0][0]))

        pix = QPixmap(32, 32)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#3584e4"))
        p.setPen(QColor("#1c1c1c"))
        p.drawPolygon(
            [
                QPoint(7, 4),
                QPoint(7, 25),
                QPoint(13, 20),
                QPoint(18, 28),
                QPoint(21, 26),
                QPoint(16, 18),
                QPoint(24, 18),
            ]
        )
        p.end()
        return QIcon(pix)

    def _rebuild_tray_quick_menu(self) -> None:
        if not self.tray:
            return
        self.tray_quick_menu.clear()
        source_themes = [t for t in self.themes if not is_generated_theme(t)]
        user_list = [t for t in source_themes if t["user"]]
        display_list = user_list if user_list else source_themes[:12]
        for t in display_list[:15]:
            act = QAction(t["name"], self.tray_quick_menu)
            act.setCheckable(True)
            act.setChecked(
                not getattr(self, "_default_mode", False)
                and (
                    t["id"] == self.current_id
                    or t["id"] == self.settings.get("custom_cursor_base_id")
                )
            )
            tid = t["id"]
            act.triggered.connect(lambda _checked=False, theme_id=tid: self._apply_by_id(theme_id))
            self.tray_quick_menu.addAction(act)
        self.tray.setIcon(self._build_tray_icon())

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _shutdown_preview_workers(self) -> None:
        self._stop_toast_animation()
        self._stop_page_fade()
        if hasattr(self, "_size_preview_timer"):
            self._size_preview_timer.stop()
            self._pending_size_preview = None
        if hasattr(self, "_button_feedback"):
            self._button_feedback.stop_all()
        if hasattr(self, "preview"):
            self.preview.shutdown()
        if hasattr(self, "_thumb_pool"):
            self._cancel_thumbnail_priming()

    def _cancel_background_tasks(self, wait_ms: int = 3000) -> None:
        """Ask worker threads to stop and give them a bounded moment to do so.

        ``_BackgroundTask`` objects are parented to the window; destroying a
        running QThread aborts the process, so an import in flight must be
        cancelled before the window goes away.
        """
        tasks = list(self._background_tasks)
        for task in tasks:
            try:
                task.request_cancel()
            except RuntimeError:  # C++ object already deleted
                continue
        deadline = time.monotonic() + (wait_ms / 1000)
        for task in tasks:
            try:
                if task.isRunning():
                    task.wait(max(0, int((deadline - time.monotonic()) * 1000)))
            except RuntimeError:
                continue
        self._background_tasks.clear()

    def _quit_application(self) -> None:
        self._quitting = True
        self._cancel_background_tasks()
        self._shutdown_preview_workers()
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self._quitting:
            self._cancel_background_tasks()
            self._shutdown_preview_workers()
            super().closeEvent(event)
            return

        behavior = self.settings.get("close_behavior", "auto")
        if behavior == "auto":
            if self.tray is not None and self.tray.isVisible() and self.tray_supported:
                behavior = "tray"
            elif self.timer.isActive():
                behavior = "minimize"
            else:
                behavior = "quit"

        if behavior == "tray" and self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            return
        if behavior == "minimize":
            event.ignore()
            self.showMinimized()
            return

        self._cancel_background_tasks()
        self._shutdown_preview_workers()
        super().closeEvent(event)

    # --- Theme Library & Pool Checkboxes ---
    def refresh(self, *, blocking: bool = False, after=None, preview_force: bool = False) -> None:
        """Rescan the library and synchronize the selected preview once.

        Non-blocking scans run in a worker.  ``preview_force`` is used after a
        rotation, when a pack may have been replaced at the same path.
        """
        if blocking:
            self._populate_themes(scan_themes(), preview_force=preview_force)
            if after is not None:
                after()
            return
        if self._scan_running:
            if after is not None:
                self._pending_refresh_after = after
            self._pending_refresh_preview_force = (
                self._pending_refresh_preview_force or preview_force
            )
            return
        self._scan_running = True
        self._pending_refresh_after = after
        self._pending_refresh_preview_force = preview_force
        self._set_button_busy(getattr(self, "btn_refresh", None), True)
        if hasattr(self, "status_left_lbl"):
            self._set_label_if_changed(self.status_left_lbl, self.tr_key("status_scanning"))
        scan_revision = self._library_revision
        task = _BackgroundTask(lambda _progress: scan_themes(), self)
        self._background_tasks.append(task)

        def _done(themes) -> None:
            self._scan_running = False
            self._set_button_busy(getattr(self, "btn_refresh", None), False)
            self._pulse_button(getattr(self, "btn_refresh", None), "success")
            callback, self._pending_refresh_after = self._pending_refresh_after, None
            force, self._pending_refresh_preview_force = (
                self._pending_refresh_preview_force, False
            )
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            if scan_revision != self._library_revision:
                # A rotation or another library update completed while this
                # scan was running.  Never restore its stale Mixed record.
                live_mixed = next(
                    (
                        theme for theme in self.themes
                        if is_mixed_theme(theme) and not theme.get("virtual")
                    ),
                    None,
                )
                if live_mixed is not None:
                    themes = [
                        theme for theme in themes if not is_mixed_theme(theme)
                    ] + [live_mixed]
            self._populate_themes(themes, preview_force=force)
            if callback is not None:
                callback()

        def _failed(message: str) -> None:
            self._scan_running = False
            self._set_button_busy(getattr(self, "btn_refresh", None), False)
            if message != "cancelled":
                self._pulse_button(getattr(self, "btn_refresh", None), "error")
            self._pending_refresh_after = None
            self._pending_refresh_preview_force = False
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            if hasattr(self, "status_left_lbl"):
                self._update_status_indicator()
            self.statusBar().showMessage(self.tr_key("toast_scan_failed", message=message), 6000)

        task.succeeded.connect(_done)
        task.failed.connect(_failed)
        task.cancelled.connect(lambda: _failed("cancelled"))
        task.start()

    @staticmethod
    def _theme_path_exists(theme: dict) -> bool:
        try:
            return bool(theme.get("path")) and Path(theme["path"]).is_dir()
        except (OSError, TypeError, ValueError):
            return False

    def _prepare_theme(self, theme: dict) -> dict:
        """Add display metadata without changing the scanned source record."""
        prepared = dict(theme)
        raw_roles = prepared.get("missing_roles")
        if raw_roles is None and self._theme_path_exists(prepared):
            raw_roles = missing_cursor_roles(Path(prepared["path"]))
        if isinstance(raw_roles, str) or not isinstance(raw_roles, (list, tuple, set)):
            raw_roles = [raw_roles] if raw_roles else []
        roles = [str(role) for role in raw_roles]
        raw_missing = prepared.get("missing")
        if isinstance(raw_missing, (list, tuple, set)):
            roles.extend(str(role) for role in raw_missing)
        prepared["missing_roles"] = list(dict.fromkeys(roles))
        prepared["missing"] = bool(raw_missing or prepared["missing_roles"])
        if is_mixed_theme(prepared):
            prepared["is_mixed"] = True
        return prepared

    def _virtual_mixed_theme(self) -> dict:
        """A library entry that materialises on the first Mixed randomisation."""
        return {
            "id": MIXED_THEME_ID,
            "name": self.tr_key("mixed_pack_name"),
            "comment": self.tr_key("mixed_pack_hint"),
            "path": str(USER_THEMES / MIXED_THEME_ID),
            "count": 0,
            "user": True,
            "customized": True,
            "custom": True,
            "is_mixed": True,
            "virtual": True,
            "missing": False,
            "missing_roles": [],
            "inherits": "",
        }

    @staticmethod
    def _mixed_mtime(theme: dict) -> int:
        try:
            return Path(theme["path"]).stat().st_mtime_ns
        except (OSError, KeyError, TypeError, ValueError):
            return 0

    def _library_current_id(self) -> str:
        """Return the saved selection without treating Default as an active cursor."""
        if getattr(self, "_default_mode", False):
            return getattr(self, "_default_saved_theme_id", "") or self.settings.get("active_theme", "")
        return self.current_id

    def _choose_mixed_theme(self, candidates: list[dict]) -> dict | None:
        if not candidates:
            return None
        preferred_ids = (self._library_current_id(), self.settings.get("mixed_theme_id", ""))
        for theme_id in preferred_ids:
            if not theme_id:
                continue
            match = next((t for t in candidates if t.get("id") == theme_id), None)
            if match is not None:
                return match
        return max(candidates, key=self._mixed_mtime)

    def _populate_themes(self, themes: list[dict], *, preview_force: bool = False) -> None:
        self._library_revision += 1
        library_current_id = self._library_current_id()
        # Generated packs are normally artifacts.  The live Mixed pack is the
        # one exception: keep a single instance pinned above the real library.
        mixed_candidates: list[dict] = []
        visible: list[dict] = []
        preferred_mixed_id = str(self.settings.get("mixed_theme_id", "") or "")
        for original in themes:
            theme = self._prepare_theme(original)
            theme_id = str(theme.get("id", ""))
            if is_mixed_theme(theme):
                if self._theme_path_exists(theme) or theme_id in {library_current_id, preferred_mixed_id}:
                    mixed_candidates.append(theme)
                continue
            if is_generated_theme(theme) and theme_id != library_current_id:
                continue
            visible.append(theme)

        mixed = self._choose_mixed_theme(mixed_candidates)
        if mixed is not None:
            mixed = dict(mixed)
            mixed["is_mixed"] = True
            mixed["virtual"] = False
            visible = [mixed, *visible]
        else:
            # Do not create an empty virtual pack for a fake/empty scan.  A
            # real library gets a placeholder until its first Random press.
            real_sources = [
                t for t in visible
                if not is_generated_theme(t) and self._theme_path_exists(t)
            ]
            if real_sources:
                visible = [self._virtual_mixed_theme(), *visible]
        self.themes = visible

        if ensure_pool_initialized(self.settings, self.themes):
            self.save_settings()

        included_set = set(self.settings.get("random_included", []))

        self._populating_list = True
        # Do not let list.clear()/setCurrentRow() trigger a transient empty
        # details panel and a second preview decode.  Details are synchronized
        # explicitly once after the new row has been selected.
        signals_were_blocked = self.list.blockSignals(True)
        self.list.clear()
        for theme_index, t in enumerate(self.themes):
            is_mixed = bool(t.get("is_mixed") or is_mixed_theme(t))
            is_virtual = bool(t.get("virtual"))
            missing_roles = [str(role) for role in (t.get("missing_roles") or [])]
            has_missing = bool(t.get("missing") or missing_roles)
            item = QListWidgetItem(t["name"])
            source_label = self.tr_key("tag_mixed") if is_mixed else self.tr_key(
                "filter_user" if t["user"] else "filter_system"
            )
            tooltip = f"{t['id']} ({source_label})"
            if is_mixed:
                tooltip += f"\n{self.tr_key('mixed_pack_hint')}"
            if has_missing:
                tooltip += "\n" + (
                    self.tr_key("missing_roles", roles=", ".join(missing_roles))
                    if missing_roles else self.tr_key("missing_files")
                )
            item.setToolTip(tooltip)
            item.setData(Qt.ItemDataRole.UserRole, t["id"])
            item.setData(Qt.ItemDataRole.UserRole + 1, t["user"])
            item.setData(Qt.ItemDataRole.UserRole + 2, t["count"])
            item.setData(
                Qt.ItemDataRole.UserRole + 3,
                not getattr(self, "_default_mode", False)
                and (
                    t["id"] == self.current_id
                    or t["id"] == self.settings.get("custom_cursor_base_id")
                ),
            )
            item.setData(Qt.ItemDataRole.UserRole + 4, t["path"])
            item.setData(Qt.ItemDataRole.UserRole + 5, is_mixed)
            item.setData(Qt.ItemDataRole.UserRole + 6, missing_roles)
            item.setData(
                Qt.ItemDataRole.UserRole + 7,
                self.tr_key("tag_mixed") if is_mixed else "",
            )
            item.setData(
                Qt.ItemDataRole.UserRole + 8,
                self.tr_key("tag_missing") if has_missing else "",
            )
            item.setData(Qt.ItemDataRole.UserRole + 9, is_virtual)
            item.setData(Qt.ItemDataRole.UserRole + 10, is_generated_theme(t))
            item.setData(
                Qt.ItemDataRole.UserRole + 11,
                self.tr_key(
                    "mixed_pack_subtitle" if is_mixed else "summary_short",
                    kind=source_label,
                    count=t["count"],
                ),
            )
            item.setData(Qt.ItemDataRole.UserRole + 12, self.tr_key("tag_active"))
            item.setData(Qt.ItemDataRole.UserRole + 13, self.tr_key("tag_pool"))
            if is_generated_theme(t):
                # A generated mix is an output, never another shuffle source.
                item.setCheckState(Qt.CheckState.Unchecked)
                if is_mixed:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if t["id"] in included_set else Qt.CheckState.Unchecked
                )
            icon = (
                get_thumbnail_if_cached(Path(t["path"]), 26)
                if t.get("path") and theme_index < 48
                else None
            )
            if icon is not None and not icon.isNull():
                item.setIcon(icon)
            self.list.addItem(item)
        self._populating_list = False

        self.filter_themes(self.search.text())
        selected_row = -1
        preferred_id = library_current_id
        if preferred_id not in {theme["id"] for theme in self.themes}:
            preferred_id = "" if self._default_mode else self.settings.get("custom_cursor_base_id", "")
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == preferred_id:
                selected_row = i
                break
        if selected_row >= 0:
            self.list.setCurrentRow(selected_row)
        elif self.list.count() > 0:
            self.list.setCurrentRow(0)
        self.list.blockSignals(signals_were_blocked)
        self.show_details(self.list.currentItem(), force_preview=preview_force)
        if not self.themes:
            self.info.setText(self.tr_key("no_themes_found"))
        self._rebuild_tray_quick_menu()
        self._rebuild_pin_combos()
        self._update_status_indicator()
        self._prime_thumbnails_async(self.themes)

    def _on_list_item_checked(self, item: QListWidgetItem) -> None:
        if self._populating_list:
            return
        included: list[str] = []
        self._populating_list = True
        for i in range(self.list.count()):
            it = self.list.item(i)
            theme_id = it.data(Qt.ItemDataRole.UserRole)
            if bool(it.data(Qt.ItemDataRole.UserRole + 10)) or is_generated_theme_id(theme_id):
                it.setCheckState(Qt.CheckState.Unchecked)
                continue
            if it.checkState() == Qt.CheckState.Checked:
                included.append(theme_id)
        self._populating_list = False
        self.settings["random_included"] = included
        self.save_settings()
        self.list.viewport().update()
        self._update_status_indicator()
        if self.source_filter.currentIndex() == 3:
            self.filter_themes(self.search.text())

    def _select_all_user_in_pool(self) -> None:
        self._populating_list = True
        included: list[str] = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            theme_id = it.data(Qt.ItemDataRole.UserRole)
            is_user = (
                bool(it.data(Qt.ItemDataRole.UserRole + 1))
                and not bool(it.data(Qt.ItemDataRole.UserRole + 10))
                and not is_generated_theme_id(theme_id)
            )
            it.setCheckState(Qt.CheckState.Checked if is_user else Qt.CheckState.Unchecked)
            if is_user:
                included.append(theme_id)
        self._populating_list = False
        self.settings["random_included"] = included
        self.settings["shuffle_bag"] = []
        self.save_settings()
        self.list.viewport().update()
        self._update_status_indicator()
        self.filter_themes(self.search.text())

    def _clear_all_in_pool(self) -> None:
        self._populating_list = True
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.CheckState.Unchecked)
        self._populating_list = False
        self.settings["random_included"] = []
        self.settings["shuffle_bag"] = []
        self.save_settings()
        self.list.viewport().update()
        self._update_status_indicator()
        self.filter_themes(self.search.text())

    def filter_themes(self, text: str) -> None:
        q = text.lower().strip()
        mode = self.source_filter.currentIndex()
        for i in range(self.list.count()):
            item = self.list.item(i)
            # Mixed is generated by the app, not a user-imported pack.
            is_mixed = bool(item.data(Qt.ItemDataRole.UserRole + 5))
            is_user = bool(item.data(Qt.ItemDataRole.UserRole + 1)) and not is_mixed
            is_checked = item.checkState() == Qt.CheckState.Checked
            match_source = (
                mode == 0
                or (mode == 1 and is_user)
                or (mode == 2 and not is_user)
                or (mode == 3 and is_checked)
            )
            match_text = q in item.text().lower() or q in str(item.data(Qt.ItemDataRole.UserRole) or "").lower()
            item.setHidden(not (match_source and match_text))

    def selected(self) -> dict | None:
        item = self.list.currentItem()
        if not item:
            return None
        tid = item.data(Qt.ItemDataRole.UserRole)
        return next((t for t in self.themes if t["id"] == tid), None)

    def _set_virtual_details(self, is_virtual: bool) -> None:
        """Show only actions that have a real target for a virtual Mixed pack."""
        self.preview.setVisible(not is_virtual)
        self.size_card.setVisible(not is_virtual)
        self.random_btn.setVisible(not is_virtual)
        self.apply_btn.setVisible(not is_virtual)
        self.library_summary_lbl.setVisible(not is_virtual)
        self._details_layout.setStretch(
            self._preview_layout_index, 0 if is_virtual else 1
        )
        self._details_layout.setStretch(
            self._virtual_details_stretch_index, 1 if is_virtual else 0
        )

    def _reload_selected_preview(self, *, force: bool = False) -> None:
        """Load the actual selected pack, including a same-row rotation."""
        theme = self.selected()
        if not theme or theme.get("virtual"):
            self.preview.clear_preview()
            return
        if self.isVisible() and getattr(self.preview, "_suspended", False):
            # Selecting a real pack while visible also resumes a preview that
            # was suspended because the window or a virtual Mixed row was hidden.
            self.preview.set_suspended(False, reload=False)
        load_options = {"force": True} if force else {}
        self.preview.load_theme(
            Path(theme["path"]),
            self.size.value(),
            self._cursor_mappings_for(theme["id"]),
            **load_options,
        )

    def show_details(
        self,
        current: QListWidgetItem | None,
        previous: QListWidgetItem | None = None,
        *,
        force_preview: bool = False,
    ) -> None:
        t = self.selected()
        if not t:
            self.preview.clear_preview()
            self._set_virtual_details(False)
            for btn in (self.btn_pack_info, self.btn_open_dir, self.btn_export, self.btn_rename, self.btn_delete):
                btn.setVisible(True)
                btn.setEnabled(False)
            self.btn_mixed_random.setVisible(False)
            self.btn_mixed_random.setEnabled(False)
            return
        is_mixed = bool(t.get("is_mixed") or is_mixed_theme(t))
        is_virtual = bool(t.get("virtual"))
        self._set_virtual_details(is_virtual)
        self.btn_pack_info.setVisible(not is_virtual)
        self.btn_pack_info.setEnabled(not is_virtual)
        self.btn_mixed_random.setVisible(is_mixed)
        self.btn_mixed_random.setEnabled(
            is_mixed and not getattr(self, "_default_mode", False)
        )
        for btn in (self.btn_open_dir, self.btn_rename, self.btn_export, self.btn_delete):
            # Generated Mixed packs are outputs, not editable user packs.
            btn.setVisible(not is_mixed)
        self.btn_open_dir.setEnabled(not is_virtual and not is_mixed)
        self.btn_export.setEnabled(not is_virtual and not is_mixed)
        self.btn_rename.setEnabled(bool(t["user"]) and not is_mixed and not is_virtual)
        self.btn_delete.setEnabled(bool(t["user"]) and not is_mixed and not is_virtual)
        self.title.setText(t["name"])

        # Keep the main panel concise; the full path, inheritance and role
        # names remain available in the pack information dialog.
        kind = self.tr_key("tag_mixed") if is_mixed else (
            self.tr_key("kind_user") if t["user"] else self.tr_key("kind_system")
        )
        if is_mixed:
            details = self.tr_key("mixed_pack_hint")
        else:
            details = self.tr_key("summary_short", kind=kind, count=t["count"])
        missing_roles = [str(role) for role in (t.get("missing_roles") or [])]
        if t.get("missing") or missing_roles:
            details += "\n" + (
                f"{self.tr_key('tag_missing')}: {len(missing_roles)}"
                if missing_roles else self.tr_key("missing_files")
            )
        self.info.setText(details)
        self._reload_selected_preview(force=force_preview)

    def _show_pack_details_dialog(self) -> None:
        t = self.selected()
        if not t:
            return
        is_mixed = bool(t.get("is_mixed") or is_mixed_theme(t))
        kind = self.tr_key("tag_mixed") if is_mixed else (
            self.tr_key("kind_user") if t["user"] else self.tr_key("kind_system")
        )
        comment_block = f"\n{self.tr_key('detail_desc')}: {t['comment']}" if t["comment"] else ""
        line1 = self.tr_key(
            "detail_line1",
            id=t["id"],
            count=t["count"],
            inherits=t["inherits"] or self.tr_key("none"),
        )
        line2 = self.tr_key("detail_line2", kind=kind, path=t["path"])
        missing_roles = [str(role) for role in (t.get("missing_roles") or [])]
        missing_block = ""
        if t.get("missing") or missing_roles:
            missing_block = "\n" + (
                self.tr_key("missing_roles", roles=", ".join(missing_roles))
                if missing_roles else self.tr_key("missing_files")
            )
        QMessageBox.information(self, t["name"], f"{line1}\n{line2}{missing_block}{comment_block}")

    def _show_how_it_works_dialog(self) -> None:
        apply_line = self.tr_key(
            "how_works_apply_dconf" if IS_FLATPAK else "how_works_apply"
        )
        if sys.platform == "win32":
            import_line = self.tr_key("how_works_import_windows")
        else:
            import_line = self.tr_key("how_works_import_flatpak" if IS_FLATPAK else "how_works_import")
        QMessageBox.information(
            self,
            self.tr_key("how_it_works_btn"),
            "\n\n".join(
                [
                    self.tr_key("how_works_apply_header", detail=apply_line),
                    self.tr_key("how_works_modes"),
                    self.tr_key("how_works_import_header", detail=import_line),
                    self.tr_key("how_works_cli"),
                ]
            ),
        )

    def open_selected_folder(self) -> None:
        t = self.selected()
        if not t:
            return
        target = Path(t["path"])
        if not target.exists():
            # A theme deleted outside the app would otherwise give no feedback.
            QMessageBox.warning(
                self,
                APP_NAME,
                self.tr_key("folder_missing", path=target),
            )
            self.refresh()
            return
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            return
        opener = shutil.which("xdg-open")
        if opener:
            try:
                subprocess.Popen([opener, str(target)])
                return
            except OSError:
                pass
        QMessageBox.warning(self, APP_NAME, self.tr_key("folder_open_failed", path=target))

    def _update_list_active_labels(self) -> None:
        self._populating_list = True
        for i in range(self.list.count()):
            it = self.list.item(i)
            tid = it.data(Qt.ItemDataRole.UserRole)
            it.setData(
                Qt.ItemDataRole.UserRole + 3,
                not getattr(self, "_default_mode", False)
                and (
                    tid == self.current_id
                    or tid == self.settings.get("custom_cursor_base_id")
                ),
            )
        self._populating_list = False
        self.list.viewport().update()

    def _set_default_mode(self, enabled: bool) -> None:
        """Pause automatic cursor changes without discarding user preferences."""
        self._default_mode = enabled
        self.settings["default_mode"] = enabled
        if hasattr(self, "shortcut"):
            self.shortcut.setEnabled(not enabled)
        selected = self.selected() if hasattr(self, "list") else None
        mixed_selected = bool(
            selected and (selected.get("is_mixed") or is_mixed_theme(selected))
        )
        for button in (
            getattr(self, "header_random_btn", None),
            getattr(self, "random_btn", None),
        ):
            if button is not None:
                button.setEnabled(not enabled)
        if hasattr(self, "btn_mixed_random"):
            self.btn_mixed_random.setEnabled(not enabled and mixed_selected)
        if hasattr(self, "tray_random_action"):
            self.tray_random_action.setEnabled(not enabled)
        if hasattr(self, "timer"):
            if enabled:
                self.timer.stop()
                self._next_random_ts = 0.0
            else:
                self._arm_timer()
        if hasattr(self, "_schedule_ticker"):
            if enabled:
                self._schedule_ticker.stop()
            else:
                self._schedule_ticker.start()
        if enabled:
            self._sync_mouse_listener(False)
        self._update_status_indicator()

    def apply_default_cursor(self, *_args) -> bool:
        """Restore the OS pointer and pause conflicting shuffle features."""
        self._default_saved_theme_id = (
            self.current_id
            or self._default_saved_theme_id
            or self.settings.get("active_theme", "")
        )
        self.current_id = ""
        self._set_default_mode(True)
        self.save_settings()
        try:
            _ok, errors = reset_to_default(self.size.value())
        except Exception as exc:
            _ok, errors = False, [str(exc)]

        self._update_list_active_labels()
        self._rebuild_tray_quick_menu()
        self._update_status_indicator()

        if not _ok or errors:
            detail = "\n".join(errors[:5]) or self.tr_key("default_reset_unknown_error")
            self._pulse_button(getattr(self, "default_cursor_btn", None), "error")
            self.show_toast(
                self.tr_key("toast_default_failed", detail=detail),
                kind="error",
                timeout_ms=7000,
            )
            return False
        self._pulse_button(getattr(self, "default_cursor_btn", None), "success")
        self.show_toast(self.tr_key("toast_default_applied"), kind="success", timeout_ms=7000)
        return True

    def _apply_by_id(
        self,
        theme_id: str,
        show_dialog: bool = False,
        custom_base_id: str = "",
        defer_preview: bool = False,
    ) -> bool:
        if self._apply_in_progress:
            # A slow backend (dconf/gsettings timeouts) must not let a timer
            # tick or a second click interleave two applies and two saves.
            return False
        self._apply_in_progress = True
        busy_message = self.tr_key("apply_busy")
        self.statusBar().showMessage(busy_message, 0)
        try:
            ok, errors = apply_theme(theme_id, self.size.value())
        except Exception as exc:
            ok, errors = False, [str(exc)]
        finally:
            self._apply_in_progress = False
            # Keep the "active: … (N px)" message the happy path just posted.
            if self.statusBar().currentMessage() == busy_message:
                self.statusBar().clearMessage()
        errors = list(errors or [])
        if not ok:
            detail = "\n".join(errors[:5]) or self.tr_key("default_reset_unknown_error")
            self.show_toast(
                f"{self.tr_key('theme_apply_failed')}: {detail}",
                kind="error",
                timeout_ms=7000,
            )
            if show_dialog:
                QMessageBox.warning(
                    self,
                    self.tr_key("msg_applied_title"),
                    f"{self.tr_key('theme_apply_failed')}\n\n{detail}",
                )
            return False

        self.current_id = theme_id
        self._default_saved_theme_id = ""
        self.settings["custom_cursor_base_id"] = custom_base_id
        self.settings["active_theme"] = self.current_id
        self.settings["size"] = self.size.value()
        if self._default_mode:
            self._set_default_mode(False)
        self.save_settings()
        self._update_list_active_labels()
        self._rebuild_tray_quick_menu()
        self._update_status_indicator()

        signals_were_blocked = self.list.blockSignals(True) if defer_preview else False
        try:
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.ItemDataRole.UserRole) == theme_id:
                    self.list.setCurrentRow(i)
                    break
        finally:
            if defer_preview:
                self.list.blockSignals(signals_were_blocked)

        self.statusBar().showMessage(f"{self.tr_key('active_prefix')}: {theme_id} ({self.size.value()} px)", 5000)
        if errors:
            detail = "\n".join(errors[:5])
            self.show_toast(f"{self.tr_key('msg_applied_title')}: {detail}", kind="error")
            if show_dialog:
                QMessageBox.warning(
                    self, self.tr_key("msg_applied_title"),
                    self.tr_key("msg_applied_body") + "\n\n" + detail,
                )
        elif show_dialog:
            self.show_toast(self.tr_key("toast_applied", name=theme_id), kind="success")
        return True

    def apply_selected(self, *_args) -> None:
        """Apply the selected pack without letting a Qt slot exception escape.

        QPushButton.clicked includes a checked-state argument on some Qt
        bindings.  Accept it explicitly, and report unexpected failures at
        this UI boundary so a malformed pack or settings value cannot close
        the application from a button callback.
        """
        try:
            t = self.selected()
            if not t:
                return
            if (t.get("virtual") or t["id"] == MIXED_THEME_ID) and is_mixed_theme(t):
                # The placeholder has no on-disk theme to apply yet.  Materialise
                # a real mixed pack first, just like the pack's Random button.
                self.randomize_mixed(allow_default_exit=True)
                return
            mappings = self._cursor_mappings_for(t["id"])
            if mappings:
                custom_id, _custom_path = generate_custom_cursor_theme(
                    Path(t["path"]),
                    mappings,
                    USER_THEMES,
                    CONFIG_DIR / "cursor-originals",
                )
                ok = self._apply_by_id(
                    custom_id,
                    show_dialog=True,
                    custom_base_id=t["id"],
                )
            else:
                ok = self._apply_by_id(t["id"], show_dialog=True)
            self._pulse_button(getattr(self, "apply_btn", None), "success" if ok else "error")
        except Exception as exc:
            self._pulse_button(getattr(self, "apply_btn", None), "error")
            self.show_toast(
                f"{self.tr_key('theme_apply_failed')}: {exc}",
                kind="error",
                timeout_ms=7000,
            )

    def _refresh_mixed_after_rotation(
        self,
        mixed_id: str,
        mixed_path: Path,
        old_paths: list[Path],
    ) -> None:
        """Update only the generated Mixed record, not the whole theme scan."""
        self._cancel_thumbnail_priming()
        for old_path in old_paths:
            evict_theme_cache(old_path)
        info = load_theme_info(Path(mixed_path))
        if info is None:
            # Fall back to a full scan for an unusual generated layout.
            self.refresh(preview_force=True)
            return
        for stale_path in cleanup_stale_mixed_cursor_themes(USER_THEMES, Path(mixed_path)):
            evict_theme_cache(stale_path)
        records = [theme for theme in self.themes if not is_mixed_theme(theme)]
        records.append(info)
        self._populate_themes(records, preview_force=True)

    def randomize_mixed(self, *_args, allow_default_exit: bool = False) -> bool:
        """Re-roll every eligible component of the pinned Mixed pack.

        This is deliberately independent of the automatic trigger settings:
        pressing the pack's Random button always performs a fresh per-role
        draw, while explicit role pins continue to take precedence.
        """
        if self._default_mode and not allow_default_exit:
            self._pulse_button(getattr(self, "btn_mixed_random", None), "info")
            self.show_toast(self.tr_key("toast_default_mode_active"), kind="info")
            return False
        if not self.themes:
            self._pulse_button(getattr(self, "btn_mixed_random", None), "info")
            self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False
        old_mixed_paths = [
            Path(theme["path"])
            for theme in self.themes
            if is_mixed_theme(theme) and theme.get("path")
        ]
        plan = plan_mixed_shuffle(self.themes, self.settings)
        self.settings["shuffle_bag"] = plan["shuffle_bag"]
        self.settings["role_bags"] = plan["role_bags"]
        self.settings["shuffle_click_counter"] = plan["click_counter"]
        if not plan["pool_size"] or plan["reason"] == "empty_pool":
            self.save_settings()
            self._update_status_indicator()
            self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False
        assignments = plan.get("role_assignments")
        if not plan.get("triggered") or not assignments:
            self.save_settings()
            self._update_status_indicator()
            return False

        by_id = {
            theme["id"]: Path(theme["path"])
            for theme in self.themes
            if not is_generated_theme(theme) and theme.get("path")
        }
        sources = {
            theme_id: by_id[theme_id]
            for theme_id in set(assignments.values())
            if theme_id in by_id
        }
        try:
            mixed_id, _mixed_path = generate_mixed_cursor_theme(
                sources,
                assignments,
                USER_THEMES,
                display_label="Mixed",
            )
        except (OSError, ValueError) as exc:
            self.save_settings()
            self._pulse_button(getattr(self, "btn_mixed_random", None), "error")
            self.show_toast(str(exc), kind="error")
            return False

        self.settings["mixed_theme_id"] = mixed_id
        self.settings["per_role_last_assignments"] = dict(assignments)
        record_shuffle_outcome(self.settings, mixed_id)
        base_id = plan["choice"]["id"] if plan.get("choice") else ""
        if not self._apply_by_id(
            mixed_id, show_dialog=False, custom_base_id=base_id, defer_preview=True
        ):
            self._pulse_button(getattr(self, "btn_mixed_random", None), "error")
            return False
        self.save_settings()
        self._refresh_mixed_after_rotation(mixed_id, _mixed_path, old_mixed_paths)
        self._update_status_indicator()
        self._pulse_button(getattr(self, "btn_mixed_random", None), "success")
        self.show_toast(self.tr_key("toast_mixed_shuffled"), kind="success", timeout_ms=3500)
        return True

    def randomize(
        self,
        *_args,
        manual_trigger: bool = True,
        trigger: str | None = None,
    ) -> bool:
        """Fire THE shuffle mechanism for one trigger situation.

        ``trigger`` is one of TRIGGER_IDS or ``"manual"`` (Shuffle button /
        tray / hotkey / ``--random``). When omitted it derives from
        ``manual_trigger`` for back-compat. Manual presses feed the clicks
        counter when that trigger is enabled; automatic triggers respect
        the cooldown enforced inside :func:`plan_shuffle`. Extra positional
        args (Qt ``clicked`` checked-state) are accepted and ignored.
        Returns True when a rotation actually happened.
        """
        if trigger is None:
            trigger = "manual" if manual_trigger else "timer"
        is_manual = trigger == "manual"
        sender = self.sender() if is_manual else None
        if sender is getattr(self, "header_random_btn", None):
            feedback_btn = sender
        elif is_manual:
            btn_rand = getattr(self, "random_btn", None)
            btn_hdr = getattr(self, "header_random_btn", None)
            feedback_btn = btn_rand if (btn_rand is not None and btn_rand.isVisible()) else btn_hdr
        else:
            feedback_btn = None
        if getattr(self, "_default_mode", False):
            if is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(self.tr_key("toast_default_mode_active"), kind="info")
            return False
        if not self.themes:
            if is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False

        plan = plan_shuffle(self.themes, self.settings, trigger=trigger)
        self.settings["shuffle_bag"] = plan["shuffle_bag"]
        self.settings["role_bags"] = plan["role_bags"]
        self.settings["shuffle_click_counter"] = plan["click_counter"]

        if not plan["pool_size"] or plan["reason"] == "empty_pool":
            self.save_settings()
            self._update_status_indicator()
            if is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False

        if not plan["triggered"]:
            # clicks situation: press counted, not yet time to rotate.
            self.save_settings()
            self._update_status_indicator()
            self._on_triggers_changed()
            if plan["reason"] == "counted" and is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(
                    self.tr_key(
                        "toast_shuffle_counted",
                        n=plan["click_counter"],
                        total=plan["clicks_needed"],
                    ),
                    kind="info",
                )
            return False

        self.settings["last_random_at"] = time.time()
        old_mixed_paths = [
            Path(theme["path"])
            for theme in self.themes
            if is_mixed_theme(theme) and theme.get("path")
        ]

        if plan.get("role_assignments"):
            by_id = {
                x["id"]: Path(x["path"])
                for x in self.themes
                if not is_generated_theme(x) and x.get("path")
            }
            assignments = plan["role_assignments"]
            sources = {tid: by_id[tid] for tid in set(assignments.values()) if tid in by_id}
            try:
                mixed_id, _mixed_path = generate_mixed_cursor_theme(
                    sources, assignments, USER_THEMES, display_label="Mixed",
                )
            except (OSError, ValueError) as exc:
                self.save_settings()
                self._pulse_button(feedback_btn, "error")
                self.show_toast(str(exc), kind="error")
                return False
            self.settings["per_role_last_assignments"] = dict(assignments)
            self.settings["mixed_theme_id"] = mixed_id
            base_id = plan["choice"]["id"] if plan.get("choice") else ""
            record_shuffle_outcome(self.settings, mixed_id)
            if not self._apply_by_id(
                mixed_id, show_dialog=False, custom_base_id=base_id, defer_preview=True
            ):
                self._pulse_button(feedback_btn, "error")
                return False
            self._refresh_mixed_after_rotation(mixed_id, _mixed_path, old_mixed_paths)
            choice_name = mixed_id
        else:
            choice = plan.get("choice")
            if not choice:
                self.save_settings()
                if is_manual:
                    self._pulse_button(feedback_btn, "info")
                    self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
                return False
            record_shuffle_outcome(self.settings, choice["id"])
            self._apply_by_id(choice["id"], show_dialog=False, defer_preview=True)
            # _apply_by_id deliberately deferred the row signal.  Synchronize
            # details and force one preview reload even if the row did not move.
            self.show_details(self.list.currentItem(), force_preview=True)
            choice_name = choice.get("name", choice["id"])

        remaining = len(plan["shuffle_bag"])
        if trigger == "timer" or (is_manual and self.settings.get("reset_timer_on_manual", True)):
            self._arm_timer()

        self._update_status_indicator()
        self._on_triggers_changed()
        if is_manual:
            self._pulse_button(feedback_btn, "success")
            self.show_toast(
                self.tr_key("toast_shuffled", name=choice_name), kind="success", timeout_ms=3500
            )
        else:
            self.statusBar().showMessage(f"{choice_name} ({remaining} left)", 5000)
        return True

    def restore_schedule(self) -> None:
        if getattr(self, "_default_mode", False):
            self._set_default_mode(True)
            self._tick_countdown()
            return
        triggers = sanitize_triggers(self.settings.get("shuffle_triggers"))
        if "startup" in triggers:
            delay_ms = max(0, int(self.settings.get("startup_delay_seconds", 1) or 0)) * 1000
            QTimer.singleShot(delay_ms, lambda: self.randomize(trigger="startup"))

        self._arm_timer()
        self._update_status_indicator()
        self._tick_countdown()

    def save_preferences(self) -> None:
        old_lang = self.settings.get("language", "auto")
        old_effective_lang = self.i18n.lang
        new_lang = self.lang_combo.currentData()
        new_hotkey = self.hotkey.text().strip() or "Ctrl+Alt+R"
        new_triggers = self._collect_triggers()
        triggers_changed = new_triggers != sanitize_triggers(self.settings.get("shuffle_triggers"))
        self.settings.update(
            {
                "shuffle_triggers": new_triggers,
                "random_enabled": "timer" in new_triggers,
                "random_on_start": "startup" in new_triggers,
                "interval_minutes": self.interval.value(),
                "clicks_per_shuffle": self.clicks_per_shuffle.value(),
                "schedule_times": self.schedule_times_edit.text().strip() or "08:00,12:00,18:00",
                "idle_minutes": self.idle_minutes_spin.value(),
                "startup_delay_seconds": self.startup_delay_spin.value(),
                "per_role_random_percent": self.per_role_percent_spin.value(),
                "per_role_avoid_last": self.per_role_avoid_check.isChecked(),
                "auto_cooldown_seconds": self.auto_cooldown_spin.value(),
                "random_pool_mode": self.pool_mode_combo.currentData(),
                "reset_timer_on_manual": self.reset_on_manual_check.isChecked(),
                "close_behavior": self.close_behavior_combo.currentData(),
                "hotkey": new_hotkey,
                "gnome_shortcut": self.gnome_accel.text().strip() or "<Primary><Alt>r",
                "size": self.size.value(),
                "language": new_lang,
            }
        )
        if triggers_changed:
            self.settings["shuffle_click_counter"] = 0
        self.save_settings()
        set_default_language(new_lang)
        self.i18n.set_language(new_lang)
        language_changed = new_lang != old_lang or self.i18n.lang != old_effective_lang
        self.random_btn.setText(f"{self.tr_key('btn_random_now')} ({new_hotkey})")

        if self._default_mode:
            self._set_default_mode(True)
        else:
            self._arm_timer()

        try:
            self.shortcut.setKey(QKeySequence(self.settings["hotkey"]))
        except Exception:
            pass

        if language_changed:
            self._retranslate_ui()
        else:
            self._update_status_indicator()
            self._tick_countdown()
            self._on_triggers_changed()

        msg = self.tr_key("msg_saved_body")
        if language_changed:
            msg += "\n" + self.tr_key("msg_language_applied")
        self._pulse_button(getattr(self, "save_btn", None), "success")
        self.show_toast(f"{self.tr_key('msg_saved_title')}: {msg}", kind="success")

    # --- Import / Rename / Delete / Export ---
    def _install_theme_dirs(
        self,
        candidates: list[Path],
        *,
        interactive: bool = True,
        progress=None,
        installing_label: str | None = None,
    ) -> list[str]:
        """Copy Xcursor theme dirs into USER_THEMES and return their ids.

        This method is filesystem-only on purpose: it runs on import worker
        threads, so it must never touch ``self.settings``, the translator, or
        the settings file.  Pool bookkeeping happens on the GUI thread in
        :meth:`_register_imported_themes` once the worker reports back.

        ``interactive=True`` (legacy GUI path) asks before overwriting a
        duplicate name. Worker-thread callers must pass ``interactive=False``
        — duplicates then receive a unique ``-2``/``-3``… suffix instead of
        popping a dialog from the wrong thread.
        """
        USER_THEMES.mkdir(parents=True, exist_ok=True)
        installed: list[str] = []
        total = max(1, len(candidates))
        label = installing_label or ""
        for idx, src in enumerate(candidates):
            if progress is not None:
                progress(
                    20 + int(70 * idx / total),
                    label.format(name=src.name) if label else src.name,
                )
            validate_internal_symlinks(src)
            dest_name = src.name
            dest = USER_THEMES / dest_name
            if dest.exists() and interactive:
                new_name, ok = QInputDialog.getText(
                    self,
                    self.tr_key("dup_theme_title"),
                    self.tr_key("dup_theme_prompt", name=dest_name, path=USER_THEMES),
                    text=f"{dest_name}-imported",
                )
                if not ok:
                    continue
                cleaned = new_name.strip().replace("/", "_").replace("\\", "_")
                if not cleaned or cleaned in (".", ".."):
                    continue
                dest_name = cleaned
                dest = USER_THEMES / dest_name
                if dest.exists():
                    shutil.rmtree(dest)
            elif dest.exists():
                suffix = 2
                while (USER_THEMES / f"{dest_name}-{suffix}").exists():
                    suffix += 1
                dest_name = f"{dest_name}-{suffix}"
                dest = USER_THEMES / dest_name

            shutil.copytree(src, dest, symlinks=True)
            installed.append(dest_name)

        return installed

    def _register_imported_themes(self, installed_ids: list[str]) -> None:
        """Add freshly imported packs to the shuffle pool (GUI thread only)."""
        if not installed_ids:
            return
        included = list(self.settings.get("random_included", []))
        changed = False
        for theme_id in installed_ids:
            if theme_id not in included:
                included.append(theme_id)
                changed = True
        if changed:
            self.settings["random_included"] = included
            self.save_settings()

    def _after_import_done(self, installed_ids: list[str]) -> None:
        if not installed_ids:
            return
        if self._default_mode:
            self._default_saved_theme_id = installed_ids[0]
        else:
            self.current_id = installed_ids[0]
        first_id = installed_ids[0]

        def _select() -> None:
            self._select_theme_by_id(first_id)
            self.show_toast(
                self.tr_key("toast_imported", name=first_id, n=len(installed_ids)),
                kind="success",
            )

        self.refresh(after=_select)

    def import_pack_archive(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr_key("act_import_archive"),
            "",
            "Archive (*.zip *.tar *.tar.gz *.tgz *.tar.xz *.tar.bz2)",
        )
        if not path:
            return
        archive_path = Path(path)
        # A per-import directory: a crashed run can never leave packs behind
        # that the next import would silently install.
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix="import-staging-", dir=CONFIG_DIR))
        # Translator access stays on the GUI thread; the worker only formats
        # these pre-built strings.
        reading_label = self.tr_key("import_progress_reading")
        extracting_label = self.tr_key("import_progress_extracting")
        installing_label = self.tr_key("import_progress_installing_theme", name="{name}")

        def _work(progress):
            progress(5, reading_label)
            candidates = extract_themes_safely(archive_path, staging)
            progress(15, extracting_label)
            return self._install_theme_dirs(
                candidates,
                interactive=False,
                progress=progress,
                installing_label=installing_label,
            )

        def _cleanup(_result=None) -> None:
            shutil.rmtree(staging, ignore_errors=True)

        def _done(installed: list[str]) -> None:
            _cleanup()
            self._register_imported_themes(installed)
            if installed:
                self._after_import_done(installed)

        def _failed(message: str) -> None:
            _cleanup()
            self._handle_import_failure(message)

        def _cancelled() -> None:
            _cleanup()
            self.show_toast(self.tr_key("import_windows_cancelled"), kind="info")

        self._run_background_with_progress(
            self.tr_key("btn_import"), _work, _done, on_cancelled=_cancelled, on_failed=_failed
        )

    def import_pack_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr_key("act_import_folder"))
        if not folder:
            return
        fp = Path(folder)
        candidates: list[Path] = []
        if (fp / "index.theme").is_file() and (fp / "cursors").is_dir():
            candidates.append(fp)
        else:
            for child in fp.iterdir():
                if child.is_dir() and (child / "index.theme").is_file() and (child / "cursors").is_dir():
                    candidates.append(child)

        if not candidates:
            QMessageBox.warning(self, APP_NAME, self.tr_key("no_themes_found"))
            return

        installing_label = self.tr_key("import_progress_installing_theme", name="{name}")
        installing_message = self.tr_key("import_progress_installing")

        def _work(progress):
            progress(15, installing_message)
            return self._install_theme_dirs(
                candidates,
                interactive=False,
                progress=progress,
                installing_label=installing_label,
            )

        def _done(installed: list[str]) -> None:
            self._register_imported_themes(installed)
            if installed:
                self._after_import_done(installed)

        self._run_background_with_progress(
            self.tr_key("btn_import"), _work, _done,
            on_cancelled=lambda: self.show_toast(self.tr_key("import_windows_cancelled"), kind="info"),
        )

    def import_windows_pack(self, kind: str = "zip") -> None:
        """Pick a Windows cursor ZIP, folder, or individual CUR/ANI file."""
        title = self.tr_key(f"act_import_windows_{kind}")
        if kind == "folder":
            chosen = QFileDialog.getExistingDirectory(
                self, title, "", QFileDialog.Option.ShowDirsOnly,
            )
        else:
            filter_key = "import_windows_file_filter" if kind == "file" else "import_windows_zip_filter"
            chosen, _filter = QFileDialog.getOpenFileName(self, title, "", self.tr_key(filter_key))
        if chosen:
            self._import_windows_from_path(Path(chosen))

    def show_blz_guide(self) -> None:
        """Show the BLZ download guide (non-modal); closing it marks it seen."""
        existing = getattr(self, "_blz_guide_dialog", None)
        if existing is not None:
            existing.show()
            existing.raise_()
            return
        dialog = BlzGuideDialog(self, i18n=self.i18n)
        self._blz_guide_dialog = dialog

        def _mark_seen(*_args) -> None:
            if not self.settings.get("blz_guide_seen", False):
                self.settings["blz_guide_seen"] = True
                self.save_settings()
            self._blz_guide_dialog = None

        dialog.finished.connect(_mark_seen)
        dialog.show()

    def _maybe_show_blz_guide_first_run(self) -> None:
        if not self.settings.get("blz_guide_seen", False):
            self.show_blz_guide()

    def ensure_win2xcur(self) -> Path | None:
        """Return win2xcur path, or show the setup guide and return its result.

        Called before converting a selected Windows pack on Linux.
        """
        found = find_win2xcur()
        if found is not None:
            return found
        return self.show_win2xcur_setup_dialog()

    def show_win2xcur_setup_dialog(self, error_detail: str | None = None) -> Path | None:
        dialog = Win2xcurSetupDialog(self, i18n=self.i18n, error_detail=error_detail)
        dialog.exec()
        return dialog.win2xcur_path

    def _handle_import_failure(self, message: str) -> None:
        """Route win2xcur problems to the setup guide; everything else as a dialog."""
        lowered = (message or "").lower()
        if "win2xcur" in lowered or "magickwand" in lowered or "libmagick" in lowered:
            self.show_win2xcur_setup_dialog(error_detail=message)
        else:
            QMessageBox.critical(self, APP_NAME, message)

    def _import_windows_from_path(self, source: Path, win2xcur_path: Path | None = None) -> None:
        win2xcur_exe = win2xcur_path
        if sys.platform != "win32" and win2xcur_exe is None:
            win2xcur_exe = self.ensure_win2xcur()
            if win2xcur_exe is None:
                return

        def _work(progress):
            return build_windows_theme(
                source, USER_THEMES, progress=progress, win2xcur_path=win2xcur_exe
            )

        def _done(result) -> None:
            included = list(self.settings.get("random_included", []))
            if result.theme_id not in included:
                included.append(result.theme_id)
                self.settings["random_included"] = included
                self.save_settings()
            if self._default_mode:
                self._default_saved_theme_id = result.theme_id
            else:
                self.current_id = result.theme_id
            theme_id = result.theme_id
            display = result.display_name
            roles_n = len(getattr(result, "roles_found", []) or [])

            def _select() -> None:
                self._select_theme_by_id(theme_id)
                self.show_toast(
                    self.tr_key("toast_imported", name=display, n=roles_n), kind="success"
                )

            self.refresh(after=_select)
            warnings = getattr(result, "warnings", []) or []
            if warnings:
                dialog = MissingCursorImportDialog(
                    self,
                    i18n=self.i18n,
                    pack_name=display,
                    warnings=warnings,
                )
                dialog.exec()

        self._run_background_with_progress(
            self.tr_key("import_windows_title"), _work, _done,
            on_failed=self._handle_import_failure,
        )

    def rename_pack(self) -> None:
        t = self.selected()
        if not t or not t["user"]:
            return
        new_title, ok = QInputDialog.getText(
            self,
            self.tr_key("rename_prompt_title"),
            self.tr_key("rename_prompt_body"),
            text=t["name"],
        )
        if not ok or not new_title.strip():
            return
        try:
            idx_path = Path(t["path"]) / "index.theme"
            update_ini_section(idx_path, "[Icon Theme]", {"Name": new_title.strip()})
            self.refresh()
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, APP_NAME, str(e))

    def _forget_theme_state(self, theme_id: str) -> None:
        """Drop every persisted reference to a deleted theme.

        Only ``random_included`` and ``shuffle_bag`` used to be cleaned, so a
        deleted pack kept reappearing as a pinned role, inside role bags, in the
        history/stats panels, and as a per-role last assignment.
        """

        def without(values) -> list:
            return [value for value in values if value != theme_id]

        self.settings["random_included"] = without(self.settings.get("random_included", []))
        self.settings["shuffle_bag"] = without(self.settings.get("shuffle_bag", []))
        self.settings["shuffle_history"] = without(
            [entry for entry in self.settings.get("shuffle_history", []) if isinstance(entry, str)]
        )
        bags = self.settings.get("role_bags")
        if isinstance(bags, dict):
            self.settings["role_bags"] = {
                role: without(theme_ids)
                for role, theme_ids in bags.items()
                if isinstance(theme_ids, list)
            }
        stats = self.settings.get("shuffle_stats")
        if isinstance(stats, dict):
            stats.pop(theme_id, None)
        for key in ("pinned_roles", "per_role_last_assignments"):
            mapping = self.settings.get(key)
            if isinstance(mapping, dict):
                self.settings[key] = {
                    role: value for role, value in mapping.items() if value != theme_id
                }

    def delete_pack(self) -> None:
        t = self.selected()
        if not t or not t["user"]:
            return
        answer = QMessageBox.question(
            self,
            self.tr_key("delete_confirm_title"),
            self.tr_key(
                "delete_confirm_body",
                name=t["name"],
                id=t["id"],
                path=Path(t["path"]).parent,
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            shutil.rmtree(Path(t["path"]))
            if self.current_id == t["id"] or (
                self._default_mode and self._default_saved_theme_id == t["id"]
            ):
                self.current_id = ""
                self._default_saved_theme_id = ""
                self.settings["active_theme"] = ""
            self._forget_theme_state(t["id"])
            self.save_settings()
            self.refresh()
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, APP_NAME, str(e))

    def export_pack(self) -> None:
        t = self.selected()
        if not t:
            return
        dest, _ = QFileDialog.getSaveFileName(self, self.tr_key("btn_export"), f"{t['id']}.zip", "ZIP (*.zip)")
        if not dest:
            return
        try:
            export_theme_zip(Path(t["path"]), Path(dest))
            QMessageBox.information(
                self,
                self.tr_key("export_done_title"),
                self.tr_key("export_done_body", path=dest),
            )
        except (OSError, ValueError) as e:
            # export_theme_zip() rejects external symlinks with ValueError; the
            # user must see that message instead of a lost callback exception.
            QMessageBox.critical(self, APP_NAME, str(e))

    # --- Backup / Restore (portable across distros and machines) ---
    def create_backup_archive(self) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        default_path = str(Path.home() / f"cursor-shuffle-backup-{stamp}.zip")
        dest, _ = QFileDialog.getSaveFileName(
            self, self.tr_key("act_backup_create"), default_path, "ZIP (*.zip)"
        )
        if not dest:
            return
        dest_path = Path(dest)
        settings_snapshot = dict(self.settings)
        active_theme = self.current_id
        backup_label = self.tr_key("import_progress_backup")

        def _work(progress):
            progress(5, backup_label)
            return create_backup(
                USER_THEMES,
                settings_snapshot,
                dest_path,
                active_theme=active_theme,
                app_version=APP_VERSION,
                progress=progress,
            )

        def _done(manifest) -> None:
            QMessageBox.information(
                self,
                self.tr_key("backup_done_title"),
                self.tr_key(
                    "backup_done_body",
                    path=dest_path,
                    themes=len(manifest.get("themes", [])),
                ),
            )

        def _failed(message: str) -> None:
            QMessageBox.critical(self, self.tr_key("backup_error_title"), message)

        self._run_background_with_progress(
            self.tr_key("act_backup_create"), _work, _done, on_failed=_failed
        )

    def _apply_restored_settings_to_ui(self) -> None:
        """Push restored settings into widgets that were built once at startup."""
        if hasattr(self, "size"):
            self.size.setValue(max(16, min(64, int(self.settings.get("size", 24) or 24))))
        if hasattr(self, "instant_size_chk"):
            self.instant_size_chk.setChecked(bool(self.settings.get("instant_size_apply", True)))
        if hasattr(self, "interval"):
            self.interval.setValue(max(1, int(self.settings.get("interval_minutes", 30) or 30)))
        if hasattr(self, "clicks_per_shuffle"):
            self.clicks_per_shuffle.setValue(
                max(1, int(self.settings.get("clicks_per_shuffle", 5) or 5))
            )
        if hasattr(self, "schedule_times_edit"):
            self.schedule_times_edit.setText(
                str(self.settings.get("schedule_times", "08:00,12:00,18:00"))
            )
        if hasattr(self, "idle_minutes_spin"):
            self.idle_minutes_spin.setValue(max(1, int(self.settings.get("idle_minutes", 5) or 5)))
        if hasattr(self, "startup_delay_spin"):
            self.startup_delay_spin.setValue(
                max(0, min(60, int(self.settings.get("startup_delay_seconds", 1) or 0)))
            )
        if hasattr(self, "per_role_percent_spin"):
            self.per_role_percent_spin.setValue(
                max(10, min(100, int(self.settings.get("per_role_random_percent", 100) or 100)))
            )
        if hasattr(self, "per_role_avoid_check"):
            self.per_role_avoid_check.setChecked(bool(self.settings.get("per_role_avoid_last", True)))
        if hasattr(self, "auto_cooldown_spin"):
            self.auto_cooldown_spin.setValue(
                max(0, min(600, int(self.settings.get("auto_cooldown_seconds", 20) or 0)))
            )
        if hasattr(self, "pool_mode_combo"):
            idx = self.pool_mode_combo.findData(self.settings.get("random_pool_mode", "selected"))
            if idx >= 0:
                self.pool_mode_combo.setCurrentIndex(idx)
        if hasattr(self, "reset_on_manual_check"):
            self.reset_on_manual_check.setChecked(
                bool(self.settings.get("reset_timer_on_manual", True))
            )
        if hasattr(self, "close_behavior_combo"):
            idx = self.close_behavior_combo.findData(
                self.settings.get("close_behavior", "auto")
            )
            if idx >= 0:
                self.close_behavior_combo.setCurrentIndex(idx)
        if hasattr(self, "hotkey"):
            hotkey_val = self.settings.get("hotkey", "Ctrl+Alt+R")
            self.hotkey.setText(hotkey_val)
            try:
                self.shortcut.setKey(QKeySequence(hotkey_val))
            except Exception:
                pass
            if hasattr(self, "random_btn"):
                self.random_btn.setText(f"{self.tr_key('btn_random_now')} ({hotkey_val})")
        if hasattr(self, "gnome_accel"):
            self.gnome_accel.setText(self.settings.get("gnome_shortcut", "<Primary><Alt>r"))
        if hasattr(self, "lang_combo"):
            idx = self.lang_combo.findData(self.settings.get("language", "auto"))
            if idx >= 0:
                self.lang_combo.setCurrentIndex(idx)
                set_default_language(self.settings.get("language", "auto"))
                self.i18n.set_language(self.settings.get("language", "auto"))
        if hasattr(self, "trigger_checks"):
            active_triggers = set(sanitize_triggers(self.settings.get("shuffle_triggers")))
            for tid, chk in self.trigger_checks.items():
                chk.blockSignals(True)
                chk.setChecked(tid in active_triggers)
                chk.blockSignals(False)
        if hasattr(self, "preview") and hasattr(self.preview, "inherit_toggle"):
            self.preview.inherit_toggle.blockSignals(True)
            self.preview.inherit_toggle.setChecked(
                bool(self.settings.get("preview_inherit_parent", True))
            )
            self.preview.inherit_toggle.blockSignals(False)
            self.preview._inherit_enabled = bool(
                self.settings.get("preview_inherit_parent", True)
            )
        self._retranslate_ui()

    def restore_backup_archive(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr_key("act_backup_restore"),
            str(Path.home()),
            "Cursor Shuffle backup (*.zip);;All files (*)",
        )
        if not chosen:
            return
        archive_path = Path(chosen)
        try:
            manifest = inspect_backup(archive_path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, self.tr_key("backup_error_title"), str(exc))
            return
        theme_count = len(manifest.get("themes") or [])
        answer = QMessageBox.question(
            self,
            self.tr_key("backup_restore_confirm_title"),
            self.tr_key(
                "backup_restore_confirm_body",
                themes=theme_count,
                size=self.size.value(),
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        settings_snapshot = dict(self.settings)
        active_theme = self.current_id
        restoring_label = self.tr_key("import_progress_restoring")

        def _work(progress):
            # Safety copy of the current setup, taken off the GUI thread.
            try:
                safety_zip = (
                    CONFIG_DIR
                    / "backups"
                    / f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}.zip"
                )
                create_backup(
                    USER_THEMES,
                    settings_snapshot,
                    safety_zip,
                    active_theme=active_theme,
                    app_version=APP_VERSION,
                )
            except (OSError, ValueError):
                pass
            progress(5, restoring_label)
            return restore_backup(archive_path, USER_THEMES, progress=progress)

        def _done(result) -> None:
            restored = result.get("restored_themes") or []
            restored_settings = result.get("settings") or {}
            for key, value in restored_settings.items():
                if key in (
                    "active_theme",
                    "default_mode",
                    "shuffle_bag",
                    "role_bags",
                    "shuffle_click_counter",
                    "last_random_at",
                    "per_role_last_assignments",
                ):
                    continue
                self.settings[key] = value
            pool = list(self.settings.get("random_included") or [])
            for tid in restored:
                if tid not in pool:
                    pool.append(tid)
            self.settings["random_included"] = pool
            self.save_settings()
            if restored:
                body = self.tr_key("backup_restored", themes=len(restored))
            else:
                body = self.tr_key("backup_restore_no_themes")
            QMessageBox.information(self, self.tr_key("act_backup_restore"), body)
            self._apply_restored_settings_to_ui()
            self._on_triggers_changed()
            self._sync_system_toggles()
            self.restore_schedule()
            self.refresh(blocking=True)

        def _failed(message: str) -> None:
            QMessageBox.critical(self, self.tr_key("backup_error_title"), message)

        self._run_background_with_progress(
            self.tr_key("act_backup_restore"), _work, _done, on_failed=_failed
        )
