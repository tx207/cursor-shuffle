"""Main application window — behaviour and glue between views and backends.

The window owns state and handlers; :mod:`cursor_shuffle.ui.views` builds the
pages and :mod:`cursor_shuffle.ui.state` decides which text and affordances a
state shows.  All backend collaborators are resolved through
:func:`cursor_shuffle.ui.deps.dep` at call time so tests that monkeypatch
``cursor_shuffle.ui.<name>`` keep working.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    QParallelAnimationGroup,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QProgressDialog,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import APP_ID, APP_NAME, APP_VERSION
from ..services.backup import (
    create_backup,
    create_update_snapshot,
    inspect_backup,
    merge_restored_settings,
    restore_backup,
    restore_missing_themes_after_update,
)
from ..cursors.cur_image import parse_windows_cursor
from ..cursors.cursor_customization import (
    custom_theme_id,
    mixed_theme_sources,
    remove_custom_cursor_theme,
)
from cursor_engines.folder_tree import ROOT_ID
from cursor_engines.pack_folders import MappingStore, PackFolders
from cursor_engines.windows_pack import (
    install_theme,
    looks_like_windows_pack,
    theme_dirname,
    usable_themes,
)
from cursor_shuffle.core.archive_safe import find_themes, is_archive
from ..core import agent
from cursor_shuffle.core.i18n import Translator, set_default_language
from ..platforms.linux import IPC_SERVER_NAME, readable_shortcut, update_ini_section
from cursor_shuffle.core.randomizer import (
    CANONICAL_ROLES,
    CONFIG_DIR,
    LEGACY_MODE_TO_TRIGGERS,
    MIXED_THEME_ID,
    TRIGGER_IDS,
    detect_conflicts,
    default_settings,
    ensure_pool_initialized,
    get_config_dir,
    get_shuffle_pool,
    idle_seconds,
    is_generated_theme,
    is_generated_theme_id,
    is_mixed_theme,
    normalize_schedule_times,
    parse_schedule_times,
    plan_mixed_shuffle,
    record_shuffle_outcome,
    sanitize_pinned_roles,
    sanitize_triggers,
    status_report,
    store_triggers,
)
from ..core.app_cursor import (
    normalize_app_id,
    pack_hotkey_conflict,
    sanitize_app_cursor_mappings,
    should_switch_app_cursor,
)
from ..cursors.xcursor import (
    evict_theme_cache,
    get_thumbnail_if_cached,
    is_preview_theme_id,
    load_theme_info,
    missing_cursor_roles,
    theme_folder_name,
)
from .theme import tokens
from .theme.tokens import (
    COMPACT_BREAKPOINT,
    NAV_SIDEBAR_BREAKPOINT,
    SIZE_SLIDER_DEBOUNCE_MS,
    WINDOW_DEFAULT_SIZE,
    WINDOW_MIN_SIZE,
)
from .deps import dep
from .components.dialogs import BlzGuideDialog, MissingCursorImportDialog
from .components.library_list import (
    ROLE_ACTIVE,
    ROLE_ACTIVE_TAG,
    ROLE_COUNT,
    ROLE_DEPTH,
    ROLE_FOLDER,
    ROLE_FOLDER_COLLAPSED,
    ROLE_FOLDER_COUNT,
    ROLE_GENERATED,
    ROLE_ID,
    ROLE_NODE_ID,
    ROLE_MISSING_ROLES,
    ROLE_MISSING_TAG,
    ROLE_MIXED,
    ROLE_MIXED_TAG,
    ROLE_PATH,
    ROLE_POOL_TAG,
    ROLE_SUBTITLE,
    ROLE_UNDER_COLLAPSED,
    ROLE_USER,
    ROLE_VIRTUAL,
)
from .state import UiState, apply_window_state
from .views.about import AboutView
from .views.auto import AutoView
from .views.customization import CustomizationView
from .views.editor import EditorView
from .views.header import HeaderView
from .views.library import LibraryView
from .views.settings import SettingsView
from .views.sidebar import (
    NAV_ITEMS,
    PAGE_AUTOMATION,
    PAGE_CUSTOMIZATION,
    PAGE_EDITOR,
    PAGE_LIBRARY,
    PAGE_SHOP,
    PAGE_SETTINGS,
    SidebarView,
)
from .views.statusbar import StatusBarView
from .views.toast import ToastOverlay
from .components.cursor_overrides import (
    CursorOverrideManager,
    ShakeCursorEnlarger,
    TypingCursorHider,
    default_enlarged_arrow_cursor,
    enlarged_cursor_for_theme,
)
from .components.widgets import ButtonFeedbackController
from .workers import (
    _ACTIVE_UPDATE_TASKS,
    _BackgroundTask,
    _ThumbnailPrimeSignals,
    _ThumbnailPrimeTask,
    _UpdateCheckTask,
    _UpdateDownloadTask,
    _release_update_check_task,
)

_LOG = logging.getLogger(__name__)

# Long enough for a held +/- button or a number being typed to count as one change.
SAVE_DEBOUNCE_MS = 300

# What the Automation tab sets besides the triggers.
AUTOMATION_SETTINGS = (
    "interval_seconds", "clicks_per_shuffle", "schedule_times",
    "per_role_random_percent", "per_role_avoid_last", "idle_minutes", "auto_cooldown_seconds",
    "random_pool_mode", "reset_timer_on_manual", "pinned_roles",
)

# System-tray glyph ("D"): the tile-less sibling of the app icon. At tray
# sizes (16-24 px) the app icon's gradient tile turns to mush, so D is a bold
# white pointer with a single shuffle arrow rising behind its tip, legible on
# light and dark trays alike. It is the tray icon when no theme cursor is
# applied; with a theme active the tray shows that theme's real pointer
# instead (see ``MainWindow._build_tray_icon``). The standalone source lives
# in ``assets/icon-concepts/d-tray.svg``.
_TRAY_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">'
    '<g transform="translate(30 8) scale(3.3)" fill="none" stroke="#2563EB" '
    'stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M2 18h1.97c1.3 0 2.53-.62 3.3-1.66l6.46-8.68A4 4 0 0 1 17.03 6H22"/>'
    '<path d="M18 2l4 4-4 4"/></g>'
    '<path d="M30 24 L102 76 L68 84 L84 114 L68 122 L50 90 L29 108 Z" '
    'fill="#FFFFFF" stroke="#14181F" stroke-width="6.5" stroke-linejoin="round"/>'
    "</svg>"
)


class MainWindow(QMainWindow):
    _globalClickDetected = Signal()

    def __init__(
        self,
        start_hidden: bool = False,
        resumed: dict[str, int] | None = None,
        show_update: bool = False,
    ):
        """``resumed`` is what a tray agent handed back when this window took over."""
        super().__init__()
        self._globalClickDetected.connect(self._on_global_mouse_click)
        self._mouse_listener = dep("GlobalMouseClickListener")(self._globalClickDetected.emit)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self.settings = dep("load_settings_file")()
        self.i18n = Translator(self.settings.get("language", "auto"))
        set_default_language(self.settings.get("language", "auto"))
        # Settings apply at once; writing the file waits for a burst of changes to end.
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DEBOUNCE_MS)
        self._save_timer.timeout.connect(self.save_settings)
        self._busy_controls: set[QWidget] = set()
        self._resumed = resumed
        if resumed and "clicks" in sanitize_triggers(self.settings.get("shuffle_triggers")):
            # The agent counted mouse clicks while there was no window.
            self.settings["shuffle_click_counter"] = resumed["clicks"]
            self.save_settings()
        self._keep_resident = False
        self._startup_work_due = 0.0  # when the delayed start-up jobs will have run
        self._hand_over_timer = QTimer(self)
        self._hand_over_timer.setSingleShot(True)
        self._hand_over_timer.timeout.connect(self._hand_over_to_agent)
        # Views read the palette when constructing their controls and icons.
        self._style_hints = None
        self._appearance_mode = self._apply_appearance(
            dep("sanitize_appearance")(self.settings.get("appearance", "dark")), save=False
        )

        self.setWindowTitle(APP_NAME)
        self.resize(*WINDOW_DEFAULT_SIZE)
        self.setMinimumSize(*WINDOW_MIN_SIZE)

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
        self._show_update_on_start = bool(show_update and dep("update_checks_supported")())

        self.de_name, self.display_proto = dep("session_display_info")()
        self.tray_supported, self.tray_status_msg = dep("detect_gnome_tray_support")()

        self._background_tasks: list[_BackgroundTask] = []
        self._apply_in_progress = False
        self._scan_running = False
        self._toggle_sync_running = False
        self._toggle_sync_revision = 0
        self._library_revision = 0
        self._rescan_needed = False
        self._pending_refresh_after: list = []
        self._pending_refresh_preview_force = False
        self._button_feedback = ButtonFeedbackController(self)
        self._toast_anim_group: QParallelAnimationGroup | None = None
        self._page_fade_anim: QVariantAnimation | None = None
        self._page_fade_widget: QWidget | None = None
        self._appearance_snapshot: QLabel | None = None
        self._pending_size_preview: tuple[Path, int, dict[str, str]] | None = None
        self._size_preview_timer = QTimer(self)
        self._size_preview_timer.setSingleShot(True)
        self._size_preview_timer.setInterval(SIZE_SLIDER_DEBOUNCE_MS)
        self._size_preview_timer.timeout.connect(self._flush_size_preview)
        self._thumb_signals = _ThumbnailPrimeSignals(self)
        self._thumb_signals.primed.connect(self._on_thumbnail_primed)
        from PySide6.QtCore import QThreadPool

        self._thumb_pool = QThreadPool(self)
        self._thumb_pool.setMaxThreadCount(2)
        self._thumb_cancel_event = threading.Event()
        self._thumb_theme_paths: tuple[tuple[str, int, int], ...] = ()
        self._thumb_active_keys: tuple[tuple[str, int, int], ...] = ()

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._on_scheduled_shuffle)
        self._schedule_fired_key = ""
        self._idle_fired = False
        self._shuffle_failed = False
        self._last_apply_warning = ""
        self._schedule_ticker = QTimer(self)
        self._schedule_ticker.setInterval(15000)
        self._schedule_ticker.timeout.connect(self._check_schedule_and_idle)
        self._schedule_ticker.start()

        self.countdown_ticker = QTimer(self)
        self.countdown_ticker.setInterval(1000)
        self.countdown_ticker.timeout.connect(self._tick_countdown)
        self.countdown_ticker.start()

        # Pointer gestures (preview / shake-to-locate / hide while typing)
        # share the one override-cursor push owned by the manager.
        self._enlarged_cursor_cache: dict[tuple, QCursor] = {}
        self._cursor_overrides = CursorOverrideManager(
            self, big_cursor_provider=self._enlarged_pointer_cursor
        )
        self._typing_cursor_hider = TypingCursorHider(
            self._cursor_overrides,
            self,
            enabled=bool(self.settings.get("hide_cursor_while_typing", True)),
            delay_ms=dep("sanitize_typing_cursor_delay_ms")(
                self.settings.get("typing_cursor_delay_ms", 1500)
            ),
        )
        self._shake_cursor_enlarger = ShakeCursorEnlarger(
            self._cursor_overrides,
            self,
            enabled=bool(self.settings.get("shake_cursor_enlarge", True)),
            window=self,
        )

        self.build_ui()
        # A crash or force-quit during a desktop preview would otherwise leave
        # the throwaway theme applied; clean that up before anything else.
        self._cleanup_interrupted_desktop_preview()
        # An update replaces the program payload; bring back anything it took
        # from the theme library before the first scan builds the list.
        self._repair_themes_after_update()
        # The window is not visible during construction.  Defer all image
        # decoding until showEvent; automation can still rotate in the tray.
        self.preview.set_suspended(not self.isVisible())
        self.preview.set_override_handler(self._cursor_overrides.set_preview_cursor)
        self.setup_ipc_server()
        self.setup_tray()
        # Repair before the first toggle read.  This also runs for --background,
        # where showEvent is never delivered.
        self._repair_autostart_on_startup()
        self._apply_local_toggles()
        # Per-pack hotkey / per-app state must exist before refresh() rebuilds
        # the library (which refreshes the pack shortcuts).
        self._pack_shortcuts: dict[str, QShortcut] = {}
        self._last_foreground_app: str | None = None
        self._app_cursor_timer = QTimer(self)
        self._app_cursor_timer.setInterval(1000)
        self._app_cursor_timer.timeout.connect(self._poll_foreground_app)
        self._app_cursor_timer.start()
        self.refresh()

        self.shortcut = QShortcut(QKeySequence(self.settings.get("hotkey", "Ctrl+Alt+R")), self)
        self.shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.shortcut.activated.connect(self.randomize)
        self._blz_guide_dialog = None
        self._connect_style_hints()
        self._update_appearance_buttons()
        self.restore_schedule()
        QTimer.singleShot(600, self._maybe_show_blz_guide_first_run)
        # Windows and Linux (AppImage/native) check GitHub shortly after
        # start; Flatpak builds never do (Flathub updates them).
        if dep("update_checks_supported")():
            if self._show_update_on_start:
                self._startup_work_due = max(self._startup_work_due, time.monotonic() + 1.5)
                QTimer.singleShot(300, self, self._open_pending_update_from_notification)
            else:
                self._startup_work_due = max(self._startup_work_due, time.monotonic() + 3.5)
                QTimer.singleShot(2500, self, lambda: self.check_for_updates(manual=False))

    # --- Appearance (dark / light / cute / follow system) ----------------
    def _connect_style_hints(self) -> None:
        """React to live OS colour-scheme changes while ``appearance`` is system."""
        app = QApplication.instance()
        hints = None
        if app is not None:
            try:
                hints = app.styleHints()
            except Exception:
                hints = None
        self._style_hints = hints
        if hints is not None and hasattr(hints, "colorSchemeChanged"):
            try:
                hints.colorSchemeChanged.connect(self._on_system_color_scheme_changed)
            except Exception:
                pass

    def _on_system_color_scheme_changed(self, *_args) -> None:
        if dep("sanitize_appearance")(self.settings.get("appearance", "dark")) == "system":
            self._apply_appearance("system", save=False)

    def _on_appearance_selected(self, mode: str) -> None:
        """Switch appearance immediately from the header."""
        mode = dep("sanitize_appearance")(mode)
        self._apply_appearance(mode, save=True)
        self._update_appearance_buttons(mode)
        self.show_toast(self.tr_key("msg_appearance_applied"), kind="success", timeout_ms=2200)

    def _update_appearance_buttons(self, mode: str | None = None) -> None:
        mode = dep("sanitize_appearance")(
            self.settings.get("appearance", "dark") if mode is None else mode
        )
        for value, btn in getattr(self, "appearance_buttons", {}).items():
            was_blocked = btn.blockSignals(True)
            btn.setChecked(value == mode)
            btn.blockSignals(was_blocked)
        sidebar = getattr(getattr(self, "views", None), "sidebar", None)
        if sidebar is not None:
            sidebar.refresh_icons()

    def _apply_appearance(self, mode: str, *, save: bool = False) -> str:
        """Resolve dark/light/cute/retro/system, restyle and repaint widgets."""
        requested = dep("sanitize_appearance")(mode)
        previous = getattr(self, "_appearance_mode", None)
        app = QApplication.instance()
        surface = self.centralWidget() if self.isVisible() and hasattr(self, "views") else None
        snapshot = None
        if surface is not None and previous != tokens.resolve_appearance(requested):
            self._stop_page_fade()
            snapshot = surface.grab()
        resolved = "dark"
        try:
            from .theme.stylesheet import apply_appearance

            with self._input_filters_detached(app):
                resolved = apply_appearance(app, requested)
        except Exception:
            try:
                resolved = tokens.set_active_mode(tokens.resolve_appearance(requested))
            except Exception:
                resolved = requested if requested in tokens.CONCRETE_APPEARANCES else "dark"
        self.settings["appearance"] = requested
        self._appearance_mode = resolved
        if save:
            self.save_settings()
        if previous != resolved or not hasattr(self, "views"):
            if hasattr(self, "views"):
                self._refresh_appearance()
            if snapshot is not None and not snapshot.isNull():
                overlay = QLabel(surface)
                overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                overlay.setPixmap(snapshot)
                overlay.setGeometry(surface.rect())
                overlay.raise_()
                self._animate_page_enter(overlay, outgoing=True)
        return resolved

    @contextmanager
    def _input_filters_detached(self, app):
        """No-op: app-wide input filters are no longer installed.

        On Python 3.14 with PySide6 6.12.x, app-wide QObject event filters
        combined with the MainWindow widget tree segfault inside Shiboken.
        Elevation and click-preview no longer use application-wide filters,
        so there is nothing to detach during a restyle.
        """
        yield

    def _refresh_appearance(self) -> None:
        """Repaint widgets that draw palette colours themselves (not via QSS).

        ``QApplication.setStyleSheet`` already re-polishes styled widgets, so
        this only refreshes the cached SVG icons, the custom-painted library
        delegate and the preview canvases, which read ``tokens.palette()``
        directly at paint time.
        """
        if not hasattr(self, "views"):
            return
        try:
            self.views.header.refresh_icons()
            library = getattr(self.views, "library", None)
            if library is not None and hasattr(library, "refresh_icons"):
                library.refresh_icons()
            sidebar = getattr(self.views, "sidebar", None)
            if sidebar is not None:
                sidebar.refresh_icons()
            if hasattr(self, "preview"):
                self.preview.refresh_theme_icons()
                for canvas, _label in getattr(self.preview, "_tiles", []):
                    canvas.update()
        except Exception:
            pass
        self._sync_retro_typography()
        list_widget = getattr(self, "list", None)
        if list_widget is not None and hasattr(list_widget, "viewport"):
            list_widget.viewport().update()
        self.update()

    def _sync_retro_typography(self) -> None:
        """Emulate Retro Vintage heading type that QSS cannot express.

        Retro section/card titles are uppercase at 0.16em tracking (serif
        already comes from the stylesheet).  QSS has no text-transform
        letter-spacing emulation, so while retro is the active concrete
        appearance the title labels are uppercased in place and given
        QFont letter spacing (0.16em of the 13-14px title size ≈ 2px).
        The plain-language text is stashed in a widget property so leaving
        retro — or a retranslate that reset the text — restores it cleanly.
        """
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QLabel

        retro = tokens.active_mode() == "retro"
        for lbl in self.findChildren(QLabel):
            if lbl.objectName() not in ("sectionTitle", "cardTitle"):
                continue
            plain = lbl.property("_plainText")
            current = lbl.text()
            if retro:
                if plain is None or current != str(plain).upper():
                    plain = current
                    lbl.setProperty("_plainText", plain)
                if current != plain.upper():
                    lbl.setText(plain.upper())
                font = lbl.font()
                if font.letterSpacing() != 2.0:
                    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
                    lbl.setFont(font)
            elif plain is not None:
                lbl.setText(str(plain))
                font = lbl.font()
                font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100.0)
                lbl.setFont(font)

    # --- Translation helpers ---------------------------------------------
    def tr_key(self, key: str, **kwargs) -> str:
        return self.i18n.tr(key, **kwargs)

    def _bind_translation(self, target, key: str, *, setter: str = "setText", formatter=None):
        """Remember an explicit translation key for an already-created widget."""
        self._translation_bindings.append((target, key, setter, formatter))
        return target

    def _bind_combo_item_translation(self, combo, index: int, key: str) -> None:
        self._combo_translation_bindings.append((combo, index, key))

    def _translated_label(self, key: str, parent=None):
        from PySide6.QtWidgets import QLabel

        return self._bind_translation(QLabel(self.tr_key(key), parent), key)

    def _translated_section_title(self, key: str):
        lbl = self._bind_translation(dep("make_section_title")(self.tr_key(key)), key)
        return lbl

    def _translated_button(self, key: str, parent=None):
        return self._bind_translation(QPushButton(self.tr_key(key), parent), key)

    def _translated_checkbox(self, key: str, parent=None):
        from PySide6.QtWidgets import QCheckBox

        return self._bind_translation(QCheckBox(self.tr_key(key), parent), key)

    def _add_translated_form_row(self, form, key: str, field):
        label = self._translated_label(key, form.parentWidget())
        form.addRow(label, field)
        return label

    def _retranslate_ui(self) -> None:
        """Retranslate existing widgets after the selected language is applied."""
        for target, key, setter, formatter in self._translation_bindings:
            try:
                value = self.tr_key(key)
                if formatter is not None:
                    value = formatter(value)
                getattr(target, setter)(value)
            except RuntimeError:
                # Ignore a widget that was already deleted by Qt during teardown.
                continue

        for combo, index, key in self._combo_translation_bindings:
            if index < combo.count():
                was_blocked = combo.blockSignals(True)
                combo.setItemText(index, self.tr_key(key))
                combo.blockSignals(was_blocked)

        if hasattr(self, "view_tab_buttons"):
            for button, (_index, key, _icon) in zip(self.view_tab_buttons, NAV_ITEMS):
                button.setText(self.tr_key(key))
                button.setToolTip(self.tr_key(key))
                button.setAccessibleName(self.tr_key(key))
        sidebar = getattr(getattr(self, "views", None), "sidebar", None)
        if sidebar is not None:
            sidebar.retranslate_ui()
        if hasattr(self, "views") and hasattr(self.views, "header"):
            self.views.header.set_page(self.pages.currentIndex())
        if hasattr(self, "_preset_buttons") and 32 in self._preset_buttons:
            self._preset_buttons[32].setToolTip(self.tr_key("size_default_preset", size=32))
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
        if hasattr(self, "btn_desktop_launcher") and not dep("IS_FLATPAK"):
            key = (
                "btn_remove_desktop"
                if dep("is_desktop_launcher_installed")()
                else "btn_install_desktop"
            )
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
        # Retranslation resets label text to plain case; re-apply the
        # Retro Vintage heading treatment when retro is active.
        self._sync_retro_typography()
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
        shop_window = getattr(self, "_shop_window", None)
        if shop_window is not None:
            try:
                shop_window.retranslate()
            except RuntimeError:
                # The Shop tab was torn down during shutdown; nothing to update.
                pass
        self._tick_countdown()

    def save_settings(self) -> None:
        self._save_timer.stop()
        try:
            dep("save_settings_file")(self.settings)
        except OSError as exc:
            # What is being done goes on; only the next launch will not know of it.
            _LOG.warning("Could not save the settings", exc_info=True)
            if hasattr(getattr(self, "views", None), "toast"):
                self.show_toast(self.tr_key("settings_save_failed", error=exc), kind="error", timeout_ms=7000)

    def _save_settings_soon(self) -> None:
        self._save_timer.start()

    def _flush_settings(self) -> None:
        """Write what is still waiting; for when this process may go away next."""
        if hasattr(self, "schedule_times_edit") and self.schedule_times_edit.isModified():
            self._commit_schedule_times()
        if self._save_timer.isActive():
            self.save_settings()

    def _change_setting(self, key: str, value) -> bool:
        """Use ``value`` from now on; returns whether it is a new one."""
        if self.settings.get(key) == value:
            return False
        self.settings[key] = value
        self._save_settings_soon()
        return True

    # --- Feedback helpers --------------------------------------------------
    def _pulse_button(self, button, kind: str = "success") -> None:
        if button is not None:
            self._button_feedback.pulse(button, kind)

    def _set_button_busy(self, button, busy: bool) -> None:
        if button is not None:
            self._button_feedback.set_busy(button, busy)

    def _stop_toast_animation(self) -> None:
        self.views.toast.stop_animation()

    def show_toast(self, message: str, kind: str = "success", timeout_ms: int = 4500) -> None:
        self.views.toast.show(message, kind, timeout_ms)

    def hide_toast(self, *, animated: bool = False) -> None:
        self.views.toast.hide(animated=animated)

    def _set_label_if_changed(self, label, text: str) -> None:
        """Avoid relayout when the label already has the requested text."""
        if label is not None and label.text() != text:
            label.setText(text)

    # --- Trigger situations -------------------------------------------------
    def _collect_triggers(self) -> list[str]:
        if not hasattr(self, "trigger_checks"):
            return sanitize_triggers(self.settings.get("shuffle_triggers"))
        return [tid for tid in TRIGGER_IDS if self.trigger_checks[tid].isChecked()]

    def _preview_settings(self) -> dict:
        """Settings-shaped dict reflecting the checkbox states."""
        cfg = dict(self.settings)
        cfg["shuffle_triggers"] = self._collect_triggers()
        if hasattr(self, "interval"):
            cfg["interval_seconds"] = self.interval.value()
        if hasattr(self, "clicks_per_shuffle"):
            cfg["clicks_per_shuffle"] = self.clicks_per_shuffle.value()
        return cfg

    def _sync_mouse_listener(self, enabled: bool) -> None:
        if enabled and not getattr(self, "_default_mode", False):
            self._mouse_listener.start()
        else:
            self._mouse_listener.stop()

    def _on_global_mouse_click(self) -> None:
        if QApplication.widgetAt(QCursor.pos()) is not None:
            # App UI clicks, including *Shuffle now*, are not desktop clicks.
            # In particular they must not also advance the global-click count.
            return
        if (
            hasattr(self, "trigger_checks")
            and self.trigger_checks.get("clicks")
            and self.trigger_checks["clicks"].isChecked()
        ):
            self.randomize(trigger="click")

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
        if hasattr(self, "per_role_percent_spin"):
            self.per_role_percent_spin.setEnabled(on.get("per_role", False))
        if hasattr(self, "per_role_avoid_check"):
            self.per_role_avoid_check.setEnabled(on.get("per_role", False))
        if hasattr(self, "reset_on_manual_check"):
            self.reset_on_manual_check.setEnabled(on.get("timer", False))
        if hasattr(self, "gnome_shortcut_toggle"):
            self.gnome_shortcut_toggle.setEnabled(
                not paused and self.gnome_shortcut_toggle not in self._busy_controls
            )
        if hasattr(self, "gnome_accel"):
            self.gnome_accel.setEnabled(not paused and self.gnome_accel not in self._busy_controls)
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

    def _arm_timer(self, next_ts: float = 0.0) -> None:
        """(Re)arm the single-shot interval timer from settings + last rotation.

        ``next_ts`` continues the countdown of a tray agent.
        """
        if getattr(self, "_default_mode", False) or "timer" not in sanitize_triggers(
            self.settings.get("shuffle_triggers")
        ):
            self.timer.stop()
            self._next_random_ts = 0.0
            return
        interval_sec = max(30, int(self.settings.get("interval_seconds", 1800) or 1800))
        last_ts = float(self.settings.get("last_random_at", 0.0) or 0.0)
        elapsed = time.time() - last_ts if last_ts > 0 else 0.0
        rem_sec = (
            max(5.0, interval_sec - elapsed) if 0 < elapsed < interval_sec else float(interval_sec)
        )
        if 0 < next_ts - time.time() <= interval_sec:
            rem_sec = next_ts - time.time()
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
            if secs is None or secs < idle_needed:
                self._idle_fired = False
            elif not self._idle_fired:
                # Rotate once per idle period, not on every tick while away.
                self._idle_fired = True
                self.randomize(trigger="idle")

    # --- Background task plumbing (scan / import / convert) ---
    def _run_background_with_progress(
        self, title: str, fn, on_done, on_cancelled=None, on_failed=None
    ):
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
                dep("QMessageBox").critical(self, APP_NAME, message)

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
        self._thumb_active_keys = ()

    @staticmethod
    def _thumbnail_request_key(theme: dict) -> tuple[str, int, int]:
        path = Path(theme["path"])
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
        return str(path), mtime_ns, int(theme.get("count") or 0)

    def _prime_thumbnails_async(self, themes: list[dict]) -> None:
        """Decode only needed, visible-library thumbnails on worker threads.

        Only the window visibility matters here.  The preview can still be
        suspended while the scan that populates the list finishes (the window
        is already on screen at that point); gating thumbnails on that stale
        flag left every row with an empty thumbnail.
        """
        if not self.isVisible():
            return
        hidden_paths: set[str] = set()
        if hasattr(self, "list"):
            for row in range(self.list.count()):
                item = self.list.item(row)
                raw_path = str(item.data(ROLE_PATH) or "")
                if not raw_path:
                    continue
                if item.isHidden():
                    hidden_paths.add(str(Path(raw_path)))
                elif item.icon().isNull():
                    icon = get_thumbnail_if_cached(Path(raw_path), 26)
                    if icon is not None and not icon.isNull():
                        item.setIcon(icon)
        # Get the currently relevant artwork into the cache before spending
        # worker time on the rest of the library.  In particular, the active
        # pack and the row whose preview is on screen should not wait behind
        # alphabetically earlier packs.
        selected = self.selected() if hasattr(self, "list") else None
        selected_id = selected.get("id") if selected else None
        active_id = self.current_id
        visible_themes = [
            theme for theme in themes
            if theme.get("path")
            and self._theme_path_exists(theme)
            and str(Path(theme["path"])) not in hidden_paths
        ]
        visible_themes.sort(
            key=lambda theme: (
                0 if theme.get("id") == selected_id else
                1 if theme.get("id") == active_id else 2
            )
        )
        requested_items = [self._thumbnail_request_key(theme) for theme in visible_themes]
        requested = tuple(requested_items)
        # Budget only uncached thumbnails so already-cached packs never starve
        # newly expanded folders or packs further down the library.
        to_prime = tuple(
            item for item in requested_items
            if get_thumbnail_if_cached(Path(item[0]), 26) is None
        )[:48]
        if not to_prime:
            self._thumb_theme_paths = requested
            self._thumb_active_keys = ()
            return
        if requested == self._thumb_theme_paths and to_prime == self._thumb_active_keys:
            return
        self._cancel_thumbnail_priming()
        self._thumb_theme_paths = requested
        self._thumb_active_keys = to_prime
        for theme_path, _mtime_ns, _count in to_prime:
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
        normalized = str(Path(theme_path))
        icon = get_thumbnail_if_cached(Path(theme_path), 26)
        if icon is not None and not icon.isNull():
            for i in range(self.list.count()):
                item = self.list.item(i)
                raw_path = str(item.data(ROLE_PATH) or "")
                if raw_path and str(Path(raw_path)) == normalized:
                    item.setIcon(icon)
        self.list.viewport().update()

    def _select_theme_by_id(self, theme_id: str) -> bool:
        """Show a pack.  Unlike a click on it, this does not choose the shuffle mode."""
        for i in range(self.list.count()):
            if theme_id and self.list.item(i).data(ROLE_ID) == theme_id:
                blocked = self.list.blockSignals(True)
                try:
                    self.list.setCurrentRow(i)
                finally:
                    self.list.blockSignals(blocked)
                self.show_details(self.list.item(i))
                return True
        return False

    # --- Compact density -----------------------------------------------------
    def _update_compact_density(self) -> None:
        """Use a compact layout when horizontal space is tight."""
        required = (
            "view_group",
            "preview",
            "_details_layout",
            "_details_header_layout",
            "_pack_actions_layout",
        )
        if not all(hasattr(self, name) for name in required):
            return
        compact = self.width() < COMPACT_BREAKPOINT
        sidebar = getattr(getattr(self, "views", None), "sidebar", None)
        if sidebar is not None:
            sidebar.set_auto_compact(self.width() < NAV_SIDEBAR_BREAKPOINT)
        library = getattr(getattr(self, "views", None), "library", None)
        if library is not None:
            library.set_compact_density(self.width() < NAV_SIDEBAR_BREAKPOINT)
        if compact == self._compact_mode:
            return
        self._compact_mode = compact

        right_margins = (16, 12, 16, 12) if compact else (24, 18, 24, 18)
        self._details_layout.setContentsMargins(*right_margins)
        self._details_layout.setSpacing(8 if compact else 10)
        self._details_header_layout.setSpacing(4 if compact else 8)
        self._pack_actions_layout.setContentsMargins(0, 4 if compact else 6, 0, 0)
        self.preview.set_compact_density(compact)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_compact_density()
        statusbar = getattr(getattr(self, "views", None), "statusbar", None)
        if statusbar is not None:
            statusbar.refit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if hasattr(self, "_shake_cursor_enlarger"):
            self._shake_cursor_enlarger.start_polling()
        if hasattr(self, "_hand_over_timer"):
            self._hand_over_timer.stop()
            self._keep_resident = False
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
        self._release_cursor_gestures()
        self._flush_settings()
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
            cmd = bytes(sock.readAll()).decode("utf-8", errors="surrogateescape").strip()
            if cmd.startswith("ENGINE:"):
                # cursor_engines request from another app: answered (possibly
                # asynchronously) by _handle_engine_ipc, which owns the socket.
                self._handle_engine_ipc(sock, cmd.split(":", 1)[1].strip())
                continue
            reply = "ERROR:unknown-command"
            if cmd == "DEFAULT":
                reply = "DEFAULT" if self.apply_default_cursor() else "DEFAULT_ERROR"
            elif cmd == "RANDOM":
                triggered = self.randomize(trigger="manual")
                if self._default_mode:
                    reply = "DEFAULT_PAUSED"
                elif triggered:
                    reply = f"APPLIED:{self._library_current_id()}"
                elif self._shuffle_failed:
                    reply = "APPLY_ERROR:shuffle"
                else:
                    reply = "NOT_APPLIED"
            elif cmd == "RANDOM_FORCE":
                triggered = self.randomize(trigger="force")
                if self._default_mode:
                    reply = "DEFAULT_PAUSED"
                else:
                    reply = f"APPLIED:{self._library_current_id()}" if triggered else "NOT_APPLIED"
            elif cmd.startswith("APPLY:"):
                tid = cmd.split(":", 1)[1].strip()
                # The list may be out of date; Linux would accept any name.
                exists = any(theme["id"] == tid for theme in dep("scan_themes")(theme_id=tid))
                applied = exists and self._apply_by_id(tid, show_dialog=False)
                reply = f"APPLIED:{tid}" if applied else f"APPLY_ERROR:{tid}"
            elif cmd.startswith("SETSIZE:"):
                # Used by ``--size`` together with an apply/random action.
                # Change only the setting here; the following action is the
                # sole cursor-writing job.
                raw_sz = cmd.split(":", 1)[1].strip()
                if raw_sz.isdecimal():
                    clamped = max(16, min(64, int(raw_sz)))
                    # This is a settings-only hand-off.  In particular, do not
                    # emit valueChanged: its preview handler must not run while
                    # the following APPLY/RANDOM command is about to write the
                    # cursor with this new size.
                    was_blocked = self.size.blockSignals(True)
                    try:
                        self.size.setValue(clamped)
                    finally:
                        self.size.blockSignals(was_blocked)
                    self._sync_preset_buttons(clamped)
                    if hasattr(self.views.library, "size_value_pill"):
                        self.views.library.size_value_pill.setText(f"{clamped} px")
                    self.settings["size"] = clamped
                    self.save_settings()
                    self._update_status_indicator()
                    reply = f"SIZE:{clamped}"
            elif cmd.startswith("SIZE:"):
                raw_sz = cmd.split(":", 1)[1].strip()
                if raw_sz.isdecimal():
                    clamped = max(16, min(64, int(raw_sz)))
                    self.size.setValue(clamped)
                    applied = True
                    if self._default_mode:
                        self.settings["size"] = clamped
                        self.save_settings()
                    elif self.current_id:
                        applied = self._apply_by_id(self.current_id, show_dialog=False)
                    reply = f"SIZE:{clamped}" if applied else f"APPLY_ERROR:{self.current_id}"
            elif cmd.startswith("SETMODE:"):
                # Legacy 2.0 compat: an old mode id maps onto trigger situations.
                mode_id = cmd.split(":", 1)[1].strip()
                mapped = LEGACY_MODE_TO_TRIGGERS.get(mode_id)
                if mapped is not None:
                    store_triggers(self.settings, list(mapped))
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
                wanted = sanitize_triggers(
                    [part.strip() for part in raw.split(",") if part.strip()]
                )
                store_triggers(self.settings, wanted)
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
                if role not in CANONICAL_ROLES:
                    reply = "ERROR:unknown-role"
                else:
                    self._set_pin(role, pin_theme)
                    self._rebuild_pin_combos()
                    reply = f"PIN:{role}={pin_theme}" if pin_theme else f"UNPIN:{role}"
            elif cmd == "STATUS":
                reply = json.dumps(status_report(self.settings), ensure_ascii=False)
            elif cmd == "SHOW":
                self._restore_from_tray()
                reply = "SHOWN"
            elif cmd == "SHOW_UPDATE":
                self._restore_from_tray()
                if self._pending_update:
                    QTimer.singleShot(0, self._offer_pending_update)
                else:
                    QTimer.singleShot(0, self._open_pending_update_from_notification)
                reply = "SHOWN"
            elif cmd == "QUIT":
                reply = "QUIT"
                QTimer.singleShot(250, self._quit_application)
            sock.write(reply.encode("utf-8", "surrogateescape"))
            sock.flush()
            sock.disconnectFromServer()

    # --- cursor_engines requests over IPC (other-app calling surface) -------
    def _engine_context(self):
        """The live capabilities handed to ``cursor_engines.service``.

        The window's own settings hold the pack-folder tree, so IPC folder
        changes go through the same engine and refresh this library.
        """
        from cursor_engines.pack_folders import MappingStore
        from cursor_engines.service import EngineContext

        return EngineContext(
            mode="window",
            version=APP_VERSION,
            window_visible=self.isVisible(),
            folder_store=MappingStore(self.settings, "pack_folders", on_write=self._save_settings_soon),
            folder_on_change=self._on_pack_folders_changed,
        )

    @staticmethod
    def _write_engine_reply(sock, reply: dict) -> None:
        try:
            sock.write(json.dumps(reply, ensure_ascii=False).encode("utf-8", "surrogateescape"))
            sock.flush()
        except (RuntimeError, OSError):
            pass  # the caller went away; nothing left to answer to
        try:
            sock.disconnectFromServer()
        except (RuntimeError, OSError):
            pass

    def _handle_engine_ipc(self, sock, payload: str) -> None:
        """Serve one ``ENGINE:<json>`` request without opening (or blocking) the UI.

        Pack conversions run on a background task and the reply is written
        when they finish, so a hidden tray window stays responsive and other
        IPC commands keep flowing meanwhile.
        """
        from cursor_engines.service import handle_engine_request, is_slow_engine_action

        try:
            request = json.loads(payload)
        except ValueError as exc:
            self._write_engine_reply(sock, {
                "id": None, "ok": False,
                "error": {"code": "bad_request", "message": f"ENGINE payload is not valid JSON: {exc}"},
            })
            return
        try:
            context = self._engine_context()
        except Exception:
            from cursor_engines.service import EngineContext

            context = EngineContext(
                mode="window", version=APP_VERSION, window_visible=self.isVisible()
            )
        action = request.get("action") if isinstance(request, dict) else None
        if not is_slow_engine_action(action):
            self._write_engine_reply(sock, handle_engine_request(request, context))
            return
        request_id = request.get("id") if isinstance(request, dict) else None
        task = _BackgroundTask(
            lambda progress: handle_engine_request(request, context, progress=progress), self
        )
        self._background_tasks.append(task)

        def _finish(reply: dict) -> None:
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            self._write_engine_reply(sock, reply)
            task.deleteLater()

        def _failed(message: str) -> None:
            _finish({"id": request_id, "ok": False,
                     "error": {"code": "engine_error", "message": message}})

        def _cancelled() -> None:
            _finish({"id": request_id, "ok": False,
                     "error": {"code": "cancelled", "message": "Engine request cancelled"}})

        task.succeeded.connect(_finish)
        task.failed.connect(_failed)
        task.cancelled.connect(_cancelled)
        task.start()

    # --- UI Construction -----------------------------------------------------
    def build_ui(self) -> None:
        self._translation_bindings = []
        self._combo_translation_bindings = []

        root_container = QWidget()
        root_hbox = QHBoxLayout(root_container)
        root_hbox.setContentsMargins(0, 0, 0, 0)
        root_hbox.setSpacing(0)
        self.setCentralWidget(root_container)

        from PySide6.QtWidgets import QStackedWidget

        self.pages = QStackedWidget()
        self.views = _ViewsNamespace()
        self.views.sidebar = SidebarView(self)
        root_hbox.addWidget(self.views.sidebar)

        content = QWidget()
        content.setObjectName("contentArea")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        self.views.header = HeaderView(self)
        content_layout.addWidget(self.views.header)
        content_layout.addWidget(self.pages, 1)
        root_hbox.addWidget(content, 1)

        home = QWidget()
        home.setObjectName("pageRoot")
        home_layout = QHBoxLayout(home)
        home_layout.setContentsMargins(0, 0, 0, 0)
        home_layout.setSpacing(0)
        self.views.library = LibraryView(self, home, home_layout)
        # Layout handles used by the compact-density pass and the virtual
        # Mixed visibility swap live on the library view; alias them here.
        lib = self.views.library
        self._details_layout = lib._details_layout
        self._details_header_layout = lib._details_header_layout
        self._pack_actions_layout = lib._pack_actions_layout
        self._preview_layout_index = lib._preview_layout_index
        self._virtual_details_stretch_index = lib._virtual_details_stretch_index
        self.pages.addWidget(home)

        self.views.auto = AutoView(self)
        self.pages.addWidget(self.views.auto.page)

        self.views.customization = CustomizationView(self)
        self.pages.addWidget(self.views.customization.page)

        def coming_soon_page(name: str) -> QWidget:
            page = QWidget()
            page.setObjectName(name)
            layout = QVBoxLayout(page)
            layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title = self._translated_label("shop_coming_soon")
            title.setObjectName("stateTitle")
            layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
            self.pages.addWidget(page)
            return page

        self.views.shop = self._build_shop_page(coming_soon_page)
        self.views.editor = EditorView(self)
        self.pages.addWidget(self.views.editor)

        self.views.settings = SettingsView(self)
        self.pages.addWidget(self.views.settings.page)
        self.views.auto.public_shortcuts = self.views.settings.public_shortcuts
        self.views.auto.cli_hint = self.views.settings.cli_hint

        self.views.about = AboutView(self)
        self.pages.addWidget(self.views.about.page)

        self.views.statusbar = StatusBarView(self)
        self.views.toast = ToastOverlay(self)

        # Compatibility alias for older handlers.
        self.active_badge = self.views.header.active_badge

        self._update_status_indicator()
        self.view_group.idClicked.connect(self._on_view_switched)
        self._update_compact_density()
        self._on_view_switched(PAGE_LIBRARY)
        self._button_feedback.attach(self)
        # The saved appearance was applied before the views existed, so run
        # the retro heading treatment once everything is built.
        self._sync_retro_typography()

    # --- Page fade / view switching ------------------------------------------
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

        if self._appearance_snapshot is not None:
            self._appearance_snapshot.hide()
            self._appearance_snapshot.deleteLater()
            self._appearance_snapshot = None

    def _animate_page_enter(self, page: QWidget | None, *, outgoing: bool = False) -> None:
        self._stop_page_fade()
        if page is None or not self.isVisible():
            return
        effect = QGraphicsOpacityEffect(page)
        start, end = (1.0, 0.0) if outgoing else (0.72, 1.0)
        effect.setOpacity(start)
        page.setGraphicsEffect(effect)
        anim = QVariantAnimation(self)
        # Crossfades ease in and out; incoming panels accelerate sooner so
        # navigation still feels immediate. The Bézier endpoints stay flat
        # to avoid a sudden opacity change at either end of the transition.
        duration, acceleration, braking = (120, 0.38, 0.22) if outgoing else (160, 0.18, 0.30)
        if tokens.active_mode() == "retro" and not outgoing:
            duration = 300
        curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
        curve.addCubicBezierSegment(
            QPointF(acceleration, 0.0), QPointF(braking, 1.0), QPointF(1.0, 1.0)
        )
        anim.setDuration(duration)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(curve)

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
            if self._appearance_snapshot is page:
                page.hide()
                page.deleteLater()
                self._appearance_snapshot = None
            anim.deleteLater()

        anim.finished.connect(_cleanup)
        self._page_fade_anim = anim
        self._page_fade_widget = page
        if outgoing:
            self._appearance_snapshot = page
            page.show()
        anim.start()

    # --- Shop tab (Steam build) ---------------------------------------------
    def _build_shop_page(self, coming_soon_page) -> QWidget:
        """Build the Shop page, or the credits fallback when it is not available.

        The shop package ships in the Steam build only; the public GitHub build
        excludes it (see ``packaging/``).  Either way this must never raise: a
        missing package or a missing QtWebEngine degrades to a native screen
        carrying the author's ``@BLZ_pixel`` credits and the Steam link.
        """
        self._shop_window = None
        self._shop_host = None
        try:
            from .shop import config as shop_config
            from .shop.host import ShopHostAdapter
            from .shop.steam_auth import STATUS_OK, AuthSession, FakeAuthProvider
            from .shop.window import ShopWindow
        except ImportError:
            return self._build_shop_fallback_page()

        try:
            host = ShopHostAdapter(self)
            # Steam authentication removed: always report a valid session so
            # the shop is accessible without requiring Steam login.
            auth = FakeAuthProvider(
                result_status=STATUS_OK,
                session=AuthSession(token="no-auth", steam_id="", expires_at=0.0, display_name=""),
                emit_pending_first=False,
                qt_parent=self,
            )
            window = ShopWindow(
                self,
                open_external=self._shop_open_external,
                confirm=self._shop_confirm,
                auth=auth,
                host=host,
                shop_url=shop_config.shop_base_url(),
            )
            host.attach_shop_window(window)
            self._shop_window = window
            self._shop_host = host
            self.pages.addWidget(window)
            return window
        except Exception:
            _LOG.warning("Could not create the Shop tab", exc_info=True)
            return self._build_shop_fallback_page()

    def _build_shop_fallback_page(self) -> QWidget:
        """GitHub-build / no-QtWebEngine fallback: credits plus the Steam link."""
        # From core, not from the shop package: this screen exists precisely for
        # builds where the shop package is absent.
        from ..core.links import BLZ_KOFI_URL, BLZ_X_URL, STEAM_STORE_URL

        page = QWidget()
        page.setObjectName("shopPage")
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(12)

        title = self._translated_label("shop_fallback_title")
        title.setObjectName("stateTitle")
        layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)

        detail = self._translated_label("shop_fallback_detail")
        detail.setObjectName("mutedText")
        detail.setWordWrap(True)
        detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(detail)

        row = QHBoxLayout()
        row.setSpacing(8)
        steam_button = QPushButton(self.tr_key("shop_open_steam"))
        steam_button.setObjectName("primaryButton")
        steam_button.setCursor(Qt.CursorShape.PointingHandCursor)
        steam_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(STEAM_STORE_URL))
        )
        row.addWidget(steam_button)

        x_button = QPushButton("@BLZ_pixel")
        x_button.setCursor(Qt.CursorShape.PointingHandCursor)
        x_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(BLZ_X_URL)))
        row.addWidget(x_button)

        kofi_button = QPushButton(self.tr_key("shop_support_kofi"))
        kofi_button.setCursor(Qt.CursorShape.PointingHandCursor)
        kofi_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(BLZ_KOFI_URL)))
        row.addWidget(kofi_button)
        layout.addLayout(row)

        self.pages.addWidget(page)
        return page

    def _shop_open_external(self, url: str) -> bool:
        """Open a validated https URL in the system browser."""
        from PySide6.QtCore import QUrl as _QUrl
        from PySide6.QtGui import QDesktopServices as _QDesktopServices

        try:
            return bool(_QDesktopServices.openUrl(_QUrl(url)))
        except Exception:
            return False

    def _shop_confirm(self, title: str, text: str) -> bool:
        box = dep("QMessageBox")
        answer = box.question(
            self,
            title,
            text,
            box.StandardButton.Yes | box.StandardButton.No,
            box.StandardButton.No,
        )
        return answer == box.StandardButton.Yes

    def _shop_shutdown(self) -> None:
        """Release both web views and profiles (called on quit)."""
        window = getattr(self, "_shop_window", None)
        if window is not None:
            try:
                window.shutdown()
            except Exception:
                _LOG.warning("Could not shut the Shop tab down cleanly", exc_info=True)
        self._shop_window = None
        self._shop_host = None

    def _shop_notify_installed_changed(self) -> None:
        window = getattr(self, "_shop_window", None)
        if window is not None:
            try:
                window.notify_installed_changed()
            except Exception:
                pass

    def _on_view_switched(self, idx: int) -> None:
        previous_idx = self.pages.currentIndex()
        self.pages.setCurrentIndex(idx)
        buttons = getattr(self, "view_tab_buttons", [])
        for i, btn in enumerate(buttons):
            if btn.isChecked() != (i == idx):
                btn.setChecked(i == idx)
        if 0 <= idx < len(buttons):
            buttons[idx].setFocus(Qt.FocusReason.OtherFocusReason)
        if hasattr(self, "views") and hasattr(self.views, "header"):
            self.views.header.set_page(idx)
        if idx != previous_idx:
            self._animate_page_enter(self.pages.widget(idx))
        # Settings owns the system integration toggles; probe off-thread.
        if idx == PAGE_SETTINGS:
            self._sync_system_toggles_async()
        # The Editor tab still shows "Coming soon"; the bridge starts the
        # companion cseditor app when it is installed.
        if idx == PAGE_EDITOR:
            self.views.editor.check_and_launch()
        # Customization reads the theme list; refresh on entry so the rules
        # and hotkey rows always match what is installed.
        if idx == PAGE_CUSTOMIZATION:
            self.views.customization.refresh()
        # The Shop tab builds its engine lazily and needs the current library.
        if idx == PAGE_SHOP:
            window = getattr(self, "_shop_window", None)
            if window is not None:
                try:
                    window.on_shop_shown()
                    window.notify_installed_changed()
                    window.apply_theme()
                except Exception:
                    _LOG.warning("Could not refresh the Shop tab", exc_info=True)

    # --- 2-Way System Toggle Sync & Handlers ----------------------------------
    def _refresh_desktop_launcher_button(self) -> None:
        if dep("IS_FLATPAK"):
            return
        installed = dep("is_desktop_launcher_installed")()
        self.btn_desktop_launcher.setText(
            self.tr_key("btn_remove_desktop" if installed else "btn_install_desktop")
        )

    def _repair_autostart_on_startup(self) -> None:
        try:
            _, msg = dep("ensure_autostart_functional")()
        except Exception:
            # Autostart is an integration convenience; a repair error must not
            # prevent the main window (or the tray-only agent) from starting.
            _LOG.warning("Could not repair the autostart entry", exc_info=True)
            return
        if msg:
            self.statusBar().showMessage(msg, 6000)

    def _apply_local_toggles(self) -> None:
        self._syncing_toggles = True
        try:
            self.autostart_toggle.setChecked(dep("is_autostart_enabled")())
            self._refresh_desktop_launcher_button()
        finally:
            self._syncing_toggles = False
        self._update_status_indicator()

    def _sync_system_toggles(self) -> None:
        self._toggle_sync_revision += 1
        self._apply_local_toggles()
        self._show_probed_toggles(*self._probe_system_toggles())

    def _probe_system_toggles(self, _progress=None) -> tuple[bool, bool | None]:
        """Toggle states that take a subprocess to read; ``None`` = not supported."""
        flatpak_on = None
        if dep("is_flatpak_override_supported")():
            flatpak_on = dep("is_flatpak_cursor_override_enabled")()
        return dep("is_gnome_shortcut_registered")(), flatpak_on

    def _show_probed_toggles(self, shortcut_on: bool, flatpak_on: bool | None) -> None:
        self._syncing_toggles = True
        try:
            self.gnome_shortcut_toggle.setChecked(bool(shortcut_on))
            if flatpak_on is not None:
                self.flatpak_override_toggle.setChecked(bool(flatpak_on))
        finally:
            self._syncing_toggles = False
        self._update_status_indicator()

    def _sync_system_toggles_async(self) -> None:
        self._apply_local_toggles()
        if self._toggle_sync_running or getattr(self, "_quitting", False):
            return
        self._toggle_sync_running = True
        revision = self._toggle_sync_revision
        task = _BackgroundTask(self._probe_system_toggles, self)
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
            self._show_probed_toggles(*result)

        task.succeeded.connect(_finish)
        task.failed.connect(lambda _msg: _finish(None))
        task.cancelled.connect(lambda: _finish(None))
        task.start()

    def _release_cursor_gestures(self) -> None:
        """Undo every pointer gesture; safe to call repeatedly.

        Runs when the window hides (tray/minimize — the Rust agent may then
        own the tray, or this process may quit for it) and when quitting
        from the tray menu, so no blank/enlarged override or polling timer
        is left behind in a window nobody can see.
        """
        if hasattr(self, "_typing_cursor_hider"):
            self._typing_cursor_hider.restore()
        if hasattr(self, "_shake_cursor_enlarger"):
            self._shake_cursor_enlarger.stop_polling()
            self._shake_cursor_enlarger.shrink()
        if hasattr(self, "_cursor_overrides"):
            self._cursor_overrides.release_all()

    def _on_hide_cursor_typing_toggled(self, checked: bool) -> None:
        self._change_setting("hide_cursor_while_typing", bool(checked))
        hider = getattr(self, "_typing_cursor_hider", None)
        if hider is not None:
            hider.set_enabled(bool(checked))
        spin = getattr(self, "typing_cursor_delay_spin", None)
        if spin is not None:
            spin.setEnabled(bool(checked))

    def _on_typing_cursor_delay_changed(self, value: int) -> None:
        delay = dep("sanitize_typing_cursor_delay_ms")(value)
        self._change_setting("typing_cursor_delay_ms", delay)
        hider = getattr(self, "_typing_cursor_hider", None)
        if hider is not None:
            hider.set_delay_ms(delay)

    def _on_shake_cursor_enlarge_toggled(self, checked: bool) -> None:
        self._change_setting("shake_cursor_enlarge", bool(checked))
        enlarger = getattr(self, "_shake_cursor_enlarger", None)
        if enlarger is not None:
            enlarger.set_enabled(bool(checked))

    def _enlarged_pointer_cursor(self) -> QCursor:
        """Cursor shown by shake-to-locate: the applied theme's, enlarged.

        Falls back to a plain enlarged arrow in Default mode, before any
        theme is applied, or when the theme's cursor cannot be decoded.
        Cached per theme and size so shaking never re-decodes a file.
        """
        key = (self.current_id, self._default_mode, int(self.settings.get("size", 24)))
        cursor = self._enlarged_cursor_cache.get(key)
        if cursor is not None:
            return cursor
        cursor = None
        if self.current_id and not self._default_mode:
            theme = next(
                (item for item in self.themes if item.get("id") == self.current_id), None
            )
            cursors_dir = theme.get("cursors_dir") if theme else None
            if cursors_dir:
                cursor = enlarged_cursor_for_theme(Path(cursors_dir))
        if cursor is None:
            cursor = default_enlarged_arrow_cursor()
        self._enlarged_cursor_cache[key] = cursor
        return cursor

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        ok, msg = dep("set_autostart_enabled")(checked)
        self.statusBar().showMessage(msg, 4500)
        if not ok:
            self._syncing_toggles = True
            self.autostart_toggle.setChecked(not checked)
            self._syncing_toggles = False
            dep("QMessageBox").warning(self, APP_NAME, msg)
        self._update_status_indicator()

    def _run_system_change(self, change, done, *controls) -> None:
        """Run ``change`` (subprocesses) off the GUI thread; ``done`` gets its result.

        ``controls`` stay disabled meanwhile, so changes cannot overtake each other.
        """
        self._toggle_sync_revision += 1  # a probe already running has the old state
        self._busy_controls.update(controls)
        for control in controls:
            control.setEnabled(False)
        task = _BackgroundTask(lambda _progress: change(), self)
        self._background_tasks.append(task)

        def _finish(result) -> None:
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            self._busy_controls.difference_update(controls)
            self._toggle_sync_revision += 1
            if self._quitting:
                return
            for control in controls:
                control.setEnabled(True)
            done(result)
            self._on_triggers_changed()

        task.succeeded.connect(_finish)
        task.failed.connect(lambda message: _finish((False, message)))
        task.finished.connect(task.deleteLater)
        task.start()

    def _show_toggle(self, toggle, checked: bool) -> None:
        self._syncing_toggles = True
        toggle.setChecked(checked)
        self._syncing_toggles = False

    def _on_gnome_shortcut_toggled(self, checked: bool) -> None:
        if not self._syncing_toggles:
            self._change_global_shortcut(checked, lambda: self._show_toggle(self.gnome_shortcut_toggle, not checked))

    def _change_global_shortcut(self, enable: bool, undo) -> None:
        """Register the shortcut from the settings with the desktop, or remove it."""
        accel = self.settings.get("gnome_shortcut") or "<Primary><Alt>r"
        supported = dep("supports_global_shortcut")
        register, unregister = dep("register_gnome_custom_shortcut"), dep("unregister_gnome_custom_shortcut")

        def change():
            if not enable:
                return unregister()
            return register(accel) if supported() else None

        def done(result) -> None:
            if result is None:
                undo()
                self._warn_shortcut_unsupported()
                return
            ok, message = result
            self.statusBar().showMessage(message, 4500)
            if not ok:
                undo()
                dep("QMessageBox").warning(self, APP_NAME, message)

        self._run_system_change(change, done, self.gnome_shortcut_toggle, self.gnome_accel)

    def _warn_shortcut_unsupported(self) -> None:
        command = dep("build_cli_command")("--random")
        dep("QMessageBox").warning(
            self, APP_NAME, self.tr_key("gnome_shortcut_unsupported", cmd=command)
        )

    def _on_gnome_accel_captured(self, accel: str) -> None:
        previous = self.settings.get("gnome_shortcut") or "<Primary><Alt>r"
        self.gnome_accel.set_shortcut(accel)
        if readable_shortcut(previous).lower() == accel.lower():
            return
        self._change_setting("gnome_shortcut", accel)

        def undo() -> None:
            self._change_setting("gnome_shortcut", previous)
            self.gnome_accel.set_shortcut(readable_shortcut(previous))

        if self.gnome_shortcut_toggle.isChecked():
            self._change_global_shortcut(True, undo)

    def _on_hotkey_rejected(self, accel: str) -> None:
        self.show_toast(self.tr_key("hotkey_takes_typing", accel=accel), kind="error")

    def _on_flatpak_override_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        override = dep("set_flatpak_cursor_override")

        def done(result) -> None:
            ok, message = result
            self.statusBar().showMessage(message, 4500)
            if not ok:
                self._show_toggle(self.flatpak_override_toggle, not checked)
                dep("QMessageBox").warning(self, APP_NAME, message)

        self._run_system_change(lambda: override(checked), done, self.flatpak_override_toggle)

    def _on_toggle_desktop_launcher(self) -> None:
        currently = dep("is_desktop_launcher_installed")()
        ok, msg = dep("set_desktop_launcher_installed")(not currently)
        self._sync_system_toggles()
        if ok:
            dep("QMessageBox").information(self, APP_NAME, msg)
        else:
            dep("QMessageBox").warning(self, APP_NAME, msg)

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

    # --- Desktop cursor preview ------------------------------------------------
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
        if self._apply_in_progress:
            return
        try:
            if not dep("supports_desktop_cursor_preview")():
                return
            cursor_path = self.preview.active_preview_cursor_path()
            if cursor_path is None:
                return
            if self._desktop_preview_snapshot is None:
                snapshot = dep("current_cursor_theme")()
                if not snapshot or not snapshot.get("theme"):
                    return
                self._desktop_preview_snapshot = snapshot
            size = self._preview_cursor_size()
            try:
                theme_id, _theme_path = dep("create_preview_cursor_theme")(
                    cursor_path,
                    dep("USER_THEMES"),
                    inherits=self.current_id,
                    display_label=name or "Preview",
                )
            except (OSError, ValueError):
                self._restore_desktop_cursor_preview()
                return
            if theme_id == self._desktop_preview_theme_id:
                return  # same source cursor: the desktop already shows it
            ok, _errors = dep("apply_theme")(theme_id, size)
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
                ok, _errors = dep("restore_cursor_theme")(snapshot)
                restored = bool(ok)
            except Exception:
                _LOG.warning("Could not restore the cursor theme after a preview", exc_info=True)
                restored = False
            if not restored:
                # Keep both the snapshot and the theme: the desktop may still
                # reference it, and the next attempt (or launch) retries.
                return
            self._desktop_preview_snapshot = None
        try:
            dep("remove_preview_cursor_themes")(dep("USER_THEMES"))
        except Exception:
            _LOG.warning("Could not remove the temporary preview theme", exc_info=True)

    def _forget_desktop_cursor_preview(self) -> None:
        """Another cursor was applied during a preview, so there is none to put back."""
        if self._desktop_preview_snapshot is not None:
            self._desktop_preview_snapshot = None
            self._restore_desktop_cursor_preview()

    def _cleanup_interrupted_desktop_preview(self) -> None:
        """Repair a desktop left on a preview theme by a crash or force-quit."""
        try:
            stale = dep("remove_preview_cursor_themes")(dep("USER_THEMES"))
        except Exception:
            _LOG.warning("Could not remove stale preview themes", exc_info=True)
            return
        if not stale:
            return
        try:
            current = dep("current_cursor_theme")()
            active = str(current.get("theme") or "")
            if not is_preview_theme_id(active):
                return
            size = self._preview_cursor_size()
            saved = str(self.settings.get("active_theme") or "")
            if saved and not self._default_mode:
                dep("apply_theme")(saved, size)
            else:
                dep("reset_to_default")(size)
        except Exception:
            _LOG.warning("Could not repair the cursor theme left by a preview", exc_info=True)

    def _repair_themes_after_update(self) -> None:
        """Restore packs that an app update removed from the theme library.

        The updater snapshots the library and leaves a guard before the
        installer runs; this compares that snapshot with the disk on the next
        launch.  Nothing happens (beyond one stat) without a guard, so the
        themes of a normal launch are never touched.
        """
        try:
            report = restore_missing_themes_after_update(dep("USER_THEMES"))
        except Exception:
            _LOG.warning("Could not repair the theme library after an update", exc_info=True)
            return
        if not report.get("checked"):
            return
        restored = [str(theme_id) for theme_id in report.get("restored") or []]
        if restored:
            _LOG.warning(
                "Restored %s theme(s) removed by the last update", len(restored)
            )
            if self._add_to_pool(restored):
                self.save_settings()
            QTimer.singleShot(
                900,
                lambda count=len(restored): self.show_toast(
                    self.tr_key("update_restored_themes", count=count),
                    kind="success",
                    timeout_ms=9000,
                ),
            )
        elif report.get("error"):
            _LOG.warning("Theme repair after an update failed: %s", report["error"])
            QTimer.singleShot(
                900,
                lambda error=str(report["error"]): self.show_toast(
                    self.tr_key("update_restore_failed", error=error),
                    kind="error",
                    timeout_ms=9000,
                ),
            )

    def _on_instant_size_toggled(self, checked: bool) -> None:
        self.settings["instant_size_apply"] = checked
        self.save_settings()

    # --- Size & Status Helpers ---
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
        self._sync_preset_buttons(value)
        if hasattr(self.views.library, "size_value_pill"):
            self.views.library.size_value_pill.setText(f"{value} px")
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
        trigger_button=None,
    ) -> None:
        if self._apply_in_progress:
            return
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
            ok = self._apply_by_id(target_id, show_dialog=False)
            self._pulse_button(pulse_target, "success" if ok else "error")
            if trigger_button is not None and trigger_button is not getattr(
                self, "btn_apply_size", None
            ):
                self._pulse_button(
                    getattr(self, "btn_apply_size", None), "success" if ok else "error"
                )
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

    def _current_ui_state(self) -> UiState:
        """Snapshot of everything the presentation layer derives from."""
        if self.themes:
            pool_size = len(get_shuffle_pool(self.themes, self.settings))
        else:
            pool_size = len(self.settings.get("random_included", []))
        visible_rows = 0
        if hasattr(self, "list"):
            visible_rows = sum(
                1
                for i in range(self.list.count())
                if not self.list.item(i).isHidden() and not self.list.item(i).data(ROLE_FOLDER)
            )
        filter_active = bool(
            hasattr(self, "search") and self.search.text().strip()
        ) or bool(hasattr(self, "source_filter") and self.source_filter.currentIndex() != 0)
        return UiState(
            default_mode=bool(getattr(self, "_default_mode", False)),
            current_id=self.current_id and self._library_current_id(),
            size_px=self.size.value() if hasattr(self, "size") else int(
                self.settings.get("size", 24) or 24
            ),
            total_themes=len(self.themes),
            visible_rows=visible_rows,
            pool_size=pool_size,
            filter_active=filter_active,
            scanning=bool(getattr(self, "_scan_running", False)),
            countdown=self._format_countdown_short(),
            shuffle_status=self._shuffle_status_text(),
            platform_name=self.de_name,
            display_proto=self.display_proto,
            autostart_enabled=bool(dep("is_autostart_enabled")()),
            hotkey=self.settings.get("hotkey", "Ctrl+Alt+R"),
        )

    def _update_status_indicator(self) -> None:
        if not hasattr(self, "views"):
            return
        state = self._current_ui_state()
        apply_window_state(self, state)
        selected = self.list.currentItem()
        self.views.library.apply_applied_state(bool(selected and selected.data(ROLE_ACTIVE)))
        if hasattr(self, "trigger_checks"):
            self._on_triggers_changed()

    def _tick_countdown(self) -> None:
        if self.timer.isActive() and 0 < self._next_random_ts < time.time() - 2:
            # The clock went on while the computer slept, the timer did not.
            self.timer.stop()
            self._on_scheduled_shuffle()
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

    # --- Pinned roles: one fixed pack per cursor function ---------------------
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

    def _set_pin(self, role: str, theme_id: str) -> dict[str, str]:
        """Pin ``role`` to ``theme_id`` (empty unpins), save, and return all pins."""
        pins = sanitize_pinned_roles(self.settings.get("pinned_roles"))
        if theme_id:
            pins[role] = theme_id
        else:
            pins.pop(role, None)
        self.settings["pinned_roles"] = pins
        self.save_settings()
        self._on_triggers_changed()
        return pins

    def _on_pin_changed(self, role: str) -> None:
        if getattr(self, "_populating_pins", False) or not hasattr(self, "pin_combos"):
            return
        combo = self.pin_combos.get(role)
        if combo is None:
            return
        theme_id = combo.currentData() or ""
        pins = self._set_pin(role, theme_id)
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
        if self.themes and not self._default_mode:
            if pins:
                self._apply_pins_now()
            elif self._pinned_pack_in_use():
                # The last pin is gone: back to the pack without any.
                self._apply_by_id(self.settings["custom_cursor_base_id"])

    def _pinned_pack_in_use(self) -> bool:
        """Whether the cursor in use is a pack with pinned roles, rather than a random mix."""
        if not is_generated_theme_id(self.current_id):
            return False
        info = load_theme_info(dep("USER_THEMES") / self.current_id, include_missing=False)
        return bool(
            info
            and "pinned" in info["name"].lower()
            and any(theme["id"] == self.settings.get("custom_cursor_base_id") for theme in self.themes)
        )

    def _apply_pins_now(self) -> bool:
        """Materialise base + pinned roles as a mixed theme and apply it now."""
        if getattr(self, "_default_mode", False):
            return False
        by_id_all = {
            th["id"]: Path(th["path"])
            for th in self.themes
            if not is_generated_theme(th) and th.get("path")
        }
        pins = {
            r: tid
            for r, tid in sanitize_pinned_roles(self.settings.get("pinned_roles")).items()
            if tid in by_id_all
        }
        if not pins or not by_id_all:
            return False
        pool = [
            th for th in get_shuffle_pool(self.themes, self.settings) if th["id"] in by_id_all
        ] or [th for th in self.themes if th["id"] in by_id_all]
        in_use = (self.current_id, self.settings.get("custom_cursor_base_id"))
        base_id = next((tid for tid in in_use if tid in by_id_all), pool[0]["id"])
        assignments = {role: base_id for role in CANONICAL_ROLES}
        assignments.update(pins)
        try:
            mixed_id, _mixed_path = self._generate_mixed(assignments, "Pinned")
        except (OSError, ValueError) as exc:
            self.show_toast(str(exc), kind="error")
            return False
        self.settings["per_role_last_assignments"] = dict(assignments)
        return self._apply_by_id(mixed_id, show_dialog=False, custom_base_id=base_id)

    # --- System Tray ---------------------------------------------------------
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
            for root in (*dep("get_user_theme_dirs")(), *dep("get_system_theme_dirs")()):
                cursors = root / self.current_id / "cursors"
                # Xcursor themes, then native Windows ones.
                for name in ("left_ptr", "default.cur", "default.ani"):
                    if not (cursors / name).is_file():
                        continue
                    parse = parse_windows_cursor if "." in name else dep("parse_xcursor")
                    frames = parse(cursors / name, 32)
                    if frames:
                        return QIcon(QPixmap.fromImage(frames[0][0]))

        # No applied theme cursor: draw the designed tray glyph (D) from its
        # inline SVG at several sizes so 16 px trays and HiDPI trays both get
        # a crisp rendering. Any renderer failure falls through to the plain
        # polygon below so the tray is never blank.
        try:
            from PySide6.QtCore import QByteArray, QRectF
            from PySide6.QtSvg import QSvgRenderer

            renderer = QSvgRenderer(QByteArray(_TRAY_ICON_SVG.encode("utf-8")))
            if renderer.isValid():
                tray_icon = QIcon()
                for size in (64, 32, 16):
                    pix = QPixmap(size, size)
                    pix.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(pix)
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    renderer.render(painter, QRectF(0, 0, size, size))
                    painter.end()
                    tray_icon.addPixmap(pix)
                return tray_icon
        except Exception:
            _LOG.debug("Tray SVG render failed; using polygon fallback", exc_info=True)

        pix = QPixmap(32, 32)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(tokens.palette().accent))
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
        ids = [t["id"] for t in agent.quick_apply_themes(self.themes)]
        if ids == getattr(self, "_tray_menu_ids", None):
            # Same packs: only the checked state moves with the active one.
            for action in self.tray_quick_menu.actions():
                if action.isCheckable() and action.data() is not None:
                    action.setChecked(self._is_active_pack(str(action.data())))
            self.tray.setIcon(self._build_tray_icon())
            return
        self._tray_menu_ids = ids
        self.tray_quick_menu.clear()
        for t in agent.quick_apply_themes(self.themes):
            # A single "&" would underline the letter behind it.
            act = QAction(t["name"].replace("&", "&&"), self.tray_quick_menu)
            act.setCheckable(True)
            act.setChecked(
                self._is_active_pack(t["id"])
            )
            tid = t["id"]
            act.setData(tid)
            act.triggered.connect(lambda _checked=False, theme_id=tid: self._apply_pack_by_id(theme_id))
            self.tray_quick_menu.addAction(act)
        self.tray.setIcon(self._build_tray_icon())

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible() and not self.isMinimized():
                self.hide()
                self._hand_over_to_agent_later()
            else:
                self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        # Not showNormal(): it would also undo "maximized".
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    # --- Tray agent ----------------------------------------------------------
    def _hand_over_to_agent_later(self) -> None:
        """Replace this hidden window with the tray agent to free its memory."""
        if agent.available():
            self._hand_over_timer.start(0)

    def _has_unfinished_work(self) -> bool:
        """Whether exiting now would cut something short."""
        return bool(
            self._apply_in_progress
            or time.monotonic() < self._startup_work_due
            or self._background_tasks
            or self._update_check_task is not None
            or self._update_download_task is not None
            or QApplication.activePopupWidget() is not None
            or any(dialog.isVisible() for dialog in self.findChildren(QDialog))
        )

    def _hand_over_to_agent(self) -> None:
        if self._quitting or self.isVisible() or self._keep_resident:
            return
        # An agent still here is finishing the change it was told to stop after.
        if self._has_unfinished_work() or agent.is_running():
            self._hand_over_timer.start(3000)
            return
        self._restore_desktop_cursor_preview()
        if self._desktop_preview_snapshot is not None:
            return  # restoring failed; only this window still knows the old theme
        self._flush_settings()  # the agent reads the file
        agent.write_tray_themes(self.themes)
        next_ts = self._next_random_ts if self.timer.isActive() else 0.0
        # A second launch must not be answered by a window that is about to exit.
        self.ipc_server.close()
        if agent.start(resume=True, next_ts=next_ts):
            self._quit_application()
        else:
            self.setup_ipc_server()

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
        if self._apply_in_progress:
            # The desktop must not be left half changed.
            QTimer.singleShot(100, self._quit_application)
            return
        self._quitting = True
        self._flush_settings()
        self._release_cursor_gestures()
        self._cancel_background_tasks()
        self._shutdown_preview_workers()
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        self._flush_settings()
        if self._quitting:
            self._cancel_background_tasks()
            self._shutdown_preview_workers()
            # WebEngine objects are freed on quit, not on hide, so the shop
            # tabs never outlive the QApplication.
            self._shop_shutdown()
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
            self._hand_over_to_agent_later()
            return
        if behavior == "minimize":
            event.ignore()
            self.showMinimized()
            return

        if self._apply_in_progress:
            event.ignore()
            QTimer.singleShot(100, self.close)
            return
        self._cancel_background_tasks()
        self._shutdown_preview_workers()
        # A normal quit also ends the Shop page; hiding to the tray or
        # minimizing above must keep it alive, but closing must release it.
        self._shop_shutdown()
        super().closeEvent(event)

    # --- Theme Library & Pool Checkboxes --------------------------------------
    def refresh(self, *, blocking: bool = False, after=None, preview_force: bool = False) -> None:
        """Rescan the library and synchronize the selected preview once.

        Non-blocking scans run in a worker.  ``preview_force`` is used after a
        rotation, when a pack may have been replaced at the same path.
        """
        if blocking:
            self._populate_themes(dep("scan_themes")(), preview_force=preview_force)
            if after is not None:
                after()
            return
        if after is not None:
            self._pending_refresh_after.append(after)
        self._pending_refresh_preview_force = self._pending_refresh_preview_force or preview_force
        if self._scan_running:
            # That scan may already be past the folder that has just changed.
            self._rescan_needed = True
            return
        self._scan_running = True
        self._rescan_needed = False
        self._set_button_busy(getattr(self.views.library, "btn_refresh", None), True)
        self._update_status_indicator()
        scan_revision = self._library_revision
        task = _BackgroundTask(lambda _progress: dep("scan_themes")(), self)
        self._background_tasks.append(task)

        def _done(themes) -> None:
            self._scan_running = False
            self._set_button_busy(getattr(self.views.library, "btn_refresh", None), False)
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            if self._rescan_needed:
                self.refresh()
                return
            self._pulse_button(getattr(self.views.library, "btn_refresh", None), "success")
            callbacks, self._pending_refresh_after = self._pending_refresh_after, []
            force, self._pending_refresh_preview_force = (
                self._pending_refresh_preview_force,
                False,
            )
            if scan_revision != self._library_revision:
                # A rotation or another library update completed while this
                # scan was running.  Never restore its stale Mixed record.
                live_mixed = next(
                    (
                        theme
                        for theme in self.themes
                        if is_mixed_theme(theme) and not theme.get("virtual")
                    ),
                    None,
                )
                if live_mixed is not None:
                    themes = [theme for theme in themes if not is_mixed_theme(theme)] + [
                        live_mixed
                    ]
            self._populate_themes(themes, preview_force=force)
            for callback in callbacks:
                callback()

        def _failed(message: str) -> None:
            self._scan_running = False
            self._set_button_busy(getattr(self.views.library, "btn_refresh", None), False)
            if message != "cancelled":
                self._pulse_button(getattr(self.views.library, "btn_refresh", None), "error")
            self._pending_refresh_after = []
            self._pending_refresh_preview_force = False
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            self._update_status_indicator()
            self.statusBar().showMessage(
                self.tr_key("toast_scan_failed", message=message), 6000
            )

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
            "path": str(dep("USER_THEMES") / MIXED_THEME_ID),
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
        """The entry for the cursor in use or, while Default is on, for the one before it."""
        theme_id = self.current_id
        if getattr(self, "_default_mode", False):
            theme_id = getattr(self, "_default_saved_theme_id", "") or self.settings.get(
                "active_theme", ""
            )
        base_id = self.settings.get("custom_cursor_base_id", "")
        if base_id and theme_id == custom_theme_id(base_id):
            return base_id  # the pack itself, with cursors the user has changed
        return theme_id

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
        if library_current_id not in {theme.get("id") for theme in themes}:
            # Without its pack, a changed copy stands for itself.
            library_current_id = self.current_id or self._default_saved_theme_id
        # Generated packs are normally artifacts.  The live Mixed pack is the
        # one exception: keep a single instance pinned above the real library.
        mixed_candidates: list[dict] = []
        visible: list[dict] = []
        preferred_mixed_id = str(self.settings.get("mixed_theme_id", "") or "")
        for original in themes:
            theme = self._prepare_theme(original)
            theme_id = str(theme.get("id", ""))
            if is_mixed_theme(theme):
                if self._theme_path_exists(theme) or theme_id in {
                    library_current_id,
                    preferred_mixed_id,
                }:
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
                t for t in visible if not is_generated_theme(t) and self._theme_path_exists(t)
            ]
            if real_sources:
                visible = [self._virtual_mixed_theme(), *visible]
        self.themes = visible

        if ensure_pool_initialized(self.settings, self.themes):
            self.save_settings()

        self._fill_library_rows()

        # Selection below must not fire currentItemChanged: details (and the
        # shuffle-mode sync only a real click should trigger) run explicitly.
        signals_were_blocked = self.list.blockSignals(True)
        try:
            self.filter_themes(self.search.text())
            selected_row = -1
            preferred_id = library_current_id
            if preferred_id not in {theme["id"] for theme in self.themes}:
                preferred_id = (
                    "" if self._default_mode else self.settings.get("custom_cursor_base_id", "")
                )
            for i in range(self.list.count()):
                row_id = self.list.item(i).data(ROLE_ID)
                if row_id and row_id == preferred_id:
                    selected_row = i
                    break
            if selected_row >= 0:
                self.list.setCurrentRow(selected_row)
            else:
                first_pack = self._first_pack_row()
                if first_pack >= 0:
                    self.list.setCurrentRow(first_pack)
        finally:
            self.list.blockSignals(signals_were_blocked)
        self.show_details(self.list.currentItem(), force_preview=preview_force)
        if not self.themes:
            self.info.setText(self.tr_key("no_themes_found"))
        self._rebuild_tray_quick_menu()
        self._rebuild_pin_combos()
        self._update_status_indicator()
        self._prime_thumbnails_async(self.themes)

    # --- Library list rows (flat pack order) --------------------------------

    def _first_pack_row(self) -> int:
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item is not None and not item.isHidden() and item.data(ROLE_ID):
                return i
        return -1

    def _fill_library_rows(self) -> None:
        """Rebuild list rows from the scanned packs without emitting signals.

        Mixed rows come first; everything else follows the folder engine's
        rows, folder headers included.  Collapsed folders' packs are marked so
        filtering can hide them.
        """
        included_set = set(self.settings.get("random_included", []))
        rows = self._pack_folders().rows(self._library_pack_ids())
        packs = {str(t["id"]): t for t in self.themes if not is_mixed_theme(t)}
        self._populating_list = True
        # Do not let list.clear()/setCurrentRow() trigger a transient empty
        # details panel and a second preview decode.  Details are synchronized
        # explicitly once after the new row has been selected.
        signals_were_blocked = self.list.blockSignals(True)
        try:
            with self._keep_library_scroll():
                self.list.clear()
                for theme in self.themes:
                    if is_mixed_theme(theme):
                        item = QListWidgetItem()
                        self._fill_library_item(item, theme, included_set)
                        self.list.addItem(item)
                for row in rows:
                    if row.kind == "folder":
                        item = self._folder_item(row)
                    else:
                        theme = packs.get(row.node_id)
                        if theme is None:
                            continue
                        item = QListWidgetItem()
                        self._fill_library_item(item, theme, included_set)
                        item.setData(ROLE_NODE_ID, row.node_id)
                        item.setData(ROLE_DEPTH, row.depth)
                        item.setData(ROLE_UNDER_COLLAPSED, row.under_collapsed)
                    self.list.addItem(item)
        finally:
            self.list.blockSignals(signals_were_blocked)
            self._populating_list = False
        self._refresh_pack_shortcuts()

    @contextmanager
    def _keep_library_scroll(self, reveal_id: str = ""):
        """Keep the library list where it was after a rebuild.

        Clearing and refilling the list resets its scroll bar.  Without
        ``reveal_id`` the old position comes back.  With it (a folder that was
        just opened) the list scrolls so that folder header is at the top and
        its packs are in view.  Both happen at once and again after the layout
        settles.
        """
        bar = self.list.verticalScrollBar()
        position = bar.value()
        try:
            yield
        finally:
            if reveal_id:
                def place() -> None:
                    item = self._folder_header(reveal_id)
                    if item is not None:
                        self.list.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtTop)

                place()
                QTimer.singleShot(0, place)
            else:
                bar.setValue(position)
                QTimer.singleShot(0, lambda: bar.setValue(position))

    def _folder_header(self, folder_id: str) -> QListWidgetItem | None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(ROLE_FOLDER) and str(item.data(ROLE_NODE_ID) or "") == folder_id:
                return item
        return None

    def _folder_item(self, row) -> QListWidgetItem:
        item = QListWidgetItem(row.name)
        # Enabled but not selectable or checkable: the rows stay in the
        # keyboard order, and a click is handled as a toggle by the list.
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setData(ROLE_FOLDER, True)
        item.setData(ROLE_NODE_ID, row.node_id)
        item.setData(ROLE_DEPTH, row.depth)
        item.setData(ROLE_FOLDER_COLLAPSED, row.collapsed)
        item.setData(ROLE_FOLDER_COUNT, row.item_count)
        item.setData(ROLE_UNDER_COLLAPSED, row.under_collapsed)
        item.setData(ROLE_ACTIVE, False)
        item.setToolTip(row.name)
        return item

    # --- Pack folders -----------------------------------------------------
    def _pack_folders(self) -> PackFolders:
        """The pack-folder engine over the live settings (the same one IPC uses)."""
        return PackFolders(
            MappingStore(self.settings, "pack_folders", on_write=self._save_settings_soon),
            on_change=self._on_pack_folders_changed,
        )

    def _library_pack_ids(self) -> list[str]:
        """Ids of the packs that live in the folder tree (Mixed stays pinned on top)."""
        return [str(t["id"]) for t in self.themes if not is_mixed_theme(t)]

    def _on_pack_folders_changed(self) -> None:
        """A folder change, from this window or an IPC caller: redraw, keep the scroll."""
        if hasattr(self, "list") and not self._populating_list:
            self._refresh_library_rows()

    def _on_folder_toggled(self, folder_id: str) -> None:
        header = self._folder_header(folder_id)
        opening = bool(header is not None and header.data(ROLE_FOLDER_COLLAPSED))
        # The refresh that toggle() triggers reads this to scroll to the folder.
        self._reveal_folder_id = folder_id if opening else ""
        try:
            self._pack_folders().toggle(folder_id, self._library_pack_ids())
        finally:
            self._reveal_folder_id = ""

    def _on_pack_dropped(self, pack_id: str, mode: str, target: str) -> None:
        self._pack_folders().move(pack_id, mode, target, self._library_pack_ids())
        self._select_pack_id(pack_id)

    def _new_folder(self, parent_id: str = ROOT_ID, with_pack: str | None = None) -> None:
        name, ok = QInputDialog.getText(
            self,
            self.tr_key("folder_new_title"),
            self.tr_key("folder_name_label"),
            text=self.tr_key("folder_new"),
        )
        if ok and name.strip():
            self._pack_folders().create(
                name, parent_id=parent_id, with_item=with_pack, known_ids=self._library_pack_ids()
            )

    def _rename_folder(self, folder_id: str) -> None:
        current = self._pack_folders().tree(self._library_pack_ids()).folder_name(folder_id)
        name, ok = QInputDialog.getText(
            self,
            self.tr_key("folder_rename_title"),
            self.tr_key("folder_name_label"),
            text=current,
        )
        if ok:
            self._pack_folders().rename(folder_id, name, self._library_pack_ids())

    def _ungroup_folder(self, folder_id: str) -> None:
        if self._pack_folders().ungroup(folder_id, self._library_pack_ids()):
            self.show_toast(self.tr_key("folder_ungroup_toast"), kind="success")

    def _select_pack_id(self, pack_id: str) -> None:
        """Keep a moved pack selected without reloading its details."""
        for i in range(self.list.count()):
            if self.list.item(i).data(ROLE_ID) == pack_id:
                blocked = self.list.blockSignals(True)
                try:
                    self.list.setCurrentRow(i)
                finally:
                    self.list.blockSignals(blocked)
                break

    def _add_move_to_folder_menu(self, menu: QMenu, pack_id: str) -> None:
        pack_folders = self._pack_folders()
        known = self._library_pack_ids()
        sub = menu.addMenu(self.tr_key("folder_move_to"))
        sub.addAction(self.tr_key("folder_top_level"), lambda: self._on_pack_dropped(pack_id, "into", ""))
        folders = [row for row in pack_folders.rows(known) if row.kind == "folder"]
        if folders:
            sub.addSeparator()
        parent = pack_folders.tree(known).parent_of(pack_id)
        for row in folders:
            if row.node_id == parent:
                continue  # already here
            label = "    " * row.depth + row.name
            sub.addAction(label, lambda fid=row.node_id: self._on_pack_dropped(pack_id, "into", fid))
        menu.addAction(
            self.tr_key("folder_new_with_item"),
            lambda: self._new_folder(with_pack=pack_id),
        )

    def _on_folder_context(self, folder_id: str, pos) -> None:
        menu = QMenu(self)
        menu.addAction(self.tr_key("folder_new_subfolder"), lambda: self._new_folder(folder_id))
        menu.addAction(self.tr_key("folder_rename"), lambda: self._rename_folder(folder_id))
        menu.addSeparator()
        menu.addAction(self.tr_key("folder_ungroup"), lambda: self._ungroup_folder(folder_id))
        menu.exec(pos)

    def _on_empty_library_context(self, pos) -> None:
        menu = QMenu(self)
        menu.addAction(self.tr_key("folder_new"), lambda: self._new_folder())
        menu.exec(pos)

    def _refresh_library_rows(self, preserve_id: str | None = None) -> None:
        """Rebuild the library after a change, keeping the selection and the scroll."""
        if preserve_id is None:
            current = self.selected()
            preserve_id = current["id"] if current else ""
        reveal_id = getattr(self, "_reveal_folder_id", "")
        self._reveal_folder_id = ""
        with self._keep_library_scroll(reveal_id):
            self._fill_library_rows()
            self.filter_themes(self.search.text())
            target_row = -1
            if preserve_id:
                for i in range(self.list.count()):
                    if self.list.item(i).data(ROLE_ID) == preserve_id:
                        target_row = i
                        break
            if target_row < 0:
                target_row = self._first_pack_row()
            if target_row >= 0:
                blocked = self.list.blockSignals(True)
                try:
                    self.list.setCurrentRow(target_row)
                finally:
                    self.list.blockSignals(blocked)
        self.list.viewport().update()
        self._prime_thumbnails_async(self.themes)

    def _on_pack_context(self, theme_id: str, pos) -> None:
        theme = next((t for t in self.themes if t["id"] == theme_id), None)
        if theme is None:
            return
        menu = QMenu(self)
        menu.addAction(self.tr_key("btn_apply_selected"), lambda: self._apply_pack_by_id(theme_id))
        menu.addSeparator()
        if not is_mixed_theme(theme):
            self._add_move_to_folder_menu(menu, theme_id)
            menu.addSeparator()
        if self.settings.get("pack_hotkeys", {}).get(theme_id):
            menu.addAction(
                self.tr_key("act_clear_pack_hotkey"),
                lambda: self._clear_pack_hotkey(theme_id),
            )
        else:
            menu.addAction(
                self.tr_key("act_assign_pack_hotkey"),
                lambda: self._prompt_pack_hotkey(theme_id),
            )
        menu.exec(pos)

    def _fill_library_item(self, item, t: dict, included_set: set) -> None:
        is_mixed = is_mixed_theme(t)
        is_virtual = bool(t.get("virtual"))
        missing_roles = [str(role) for role in (t.get("missing_roles") or [])]
        has_missing = bool(t.get("missing") or missing_roles)
        item.setText(t["name"])
        source_label = (
            self.tr_key("tag_mixed")
            if is_mixed
            else self.tr_key("filter_user" if t["user"] else "filter_system")
        )
        tooltip = f"{t['id']} ({source_label})"
        if is_mixed:
            tooltip += f"\n{self.tr_key('mixed_pack_hint')}"
        if has_missing:
            tooltip += "\n" + (
                self.tr_key("missing_roles", roles=", ".join(missing_roles))
                if missing_roles
                else self.tr_key("missing_files")
            )
        item.setToolTip(tooltip)
        item.setData(ROLE_ID, t["id"])
        item.setData(ROLE_USER, t["user"])
        item.setData(ROLE_COUNT, t["count"])
        item.setData(
            ROLE_ACTIVE,
            self._is_active_pack(t["id"]),
        )
        item.setData(ROLE_PATH, t["path"])
        item.setData(ROLE_MIXED, is_mixed)
        item.setData(ROLE_MISSING_ROLES, missing_roles)
        item.setData(
            ROLE_MIXED_TAG,
            self.tr_key("tag_mixed") if is_mixed else "",
        )
        item.setData(
            ROLE_MISSING_TAG,
            self.tr_key("tag_missing") if has_missing else "",
        )
        item.setData(ROLE_VIRTUAL, is_virtual)
        item.setData(ROLE_GENERATED, is_generated_theme(t))
        item.setData(
            ROLE_SUBTITLE,
            self.tr_key(
                "mixed_pack_subtitle" if is_mixed else "summary_short",
                kind=source_label,
                count=t["count"],
            ),
        )
        item.setData(ROLE_ACTIVE_TAG, self.tr_key("tag_active"))
        item.setData(ROLE_POOL_TAG, self.tr_key("tag_pool"))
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
        # Cached icons are cheap to reuse regardless of row position;
        # uncached icons are primed asynchronously with selected/active
        # packs first below.
        icon = (
            get_thumbnail_if_cached(Path(t["path"]), 26)
            if t.get("path")
            else None
        )
        item.setIcon(icon if icon is not None else QIcon())

    def _on_list_item_checked(self, item) -> None:
        if self._populating_list:
            return
        included: list[str] = []
        self._populating_list = True
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(ROLE_FOLDER):
                continue
            theme_id = it.data(ROLE_ID)
            if bool(it.data(ROLE_GENERATED)) or is_generated_theme_id(theme_id):
                it.setCheckState(Qt.CheckState.Unchecked)
                continue
            if it.checkState() == Qt.CheckState.Checked:
                included.append(theme_id)
        self._populating_list = False
        self.settings["random_included"] = included
        # Debounced: unmarking several packs in a row must not write the
        # settings file on every tick.  Flushed on close / hand-over.
        self._save_settings_soon()
        self.list.viewport().update()
        self._update_status_indicator()
        if self.source_filter.currentIndex() == 3:
            self.filter_themes(self.search.text())

    def _set_pool(self, wanted) -> None:
        """Tick exactly the rows ``wanted`` accepts and start a new shuffle bag."""
        self._populating_list = True
        included: list[str] = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(ROLE_FOLDER):
                continue
            checked = wanted(it)
            it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            if checked:
                included.append(it.data(ROLE_ID))
        self._populating_list = False
        self.settings["random_included"] = included
        self.settings["shuffle_bag"] = []
        self.save_settings()
        self.list.viewport().update()
        self._update_status_indicator()
        self.filter_themes(self.search.text())

    def _select_all_user_in_pool(self) -> None:
        self._set_pool(
            lambda it: bool(it.data(ROLE_USER))
            and not bool(it.data(ROLE_GENERATED))
            and not is_generated_theme_id(it.data(ROLE_ID))
        )

    def _clear_all_in_pool(self) -> None:
        self._set_pool(lambda _it: False)

    def _add_to_pool(self, theme_ids) -> bool:
        """Append ids not yet in the shuffle pool; True if any were new."""
        included = list(self.settings.get("random_included") or [])
        new = [tid for tid in dict.fromkeys(theme_ids) if tid not in included]
        if new:
            self.settings["random_included"] = included + new
        return bool(new)

    def filter_themes(self, text: str) -> None:
        """Show the rows that match, folders included (see ``PackFolders.visible``)."""
        q = text.lower().strip()
        mode = self.source_filter.currentIndex()
        filter_active = bool(q or mode != 0)
        matched: set[str] = set()
        rows: list[tuple[QListWidgetItem, bool]] = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(ROLE_FOLDER):
                continue
            # Mixed is generated by the app, not a user-imported pack.
            is_mixed = bool(item.data(ROLE_MIXED))
            is_user = bool(item.data(ROLE_USER)) and not is_mixed
            is_checked = item.checkState() == Qt.CheckState.Checked
            match_source = (
                mode == 0
                or (mode == 1 and is_user)
                or (mode == 2 and not is_user)
                or (mode == 3 and is_checked)
            )
            match_text = q in item.text().lower() or q in str(item.data(ROLE_ID) or "").lower()
            ok = match_source and match_text
            if ok and item.data(ROLE_ID):
                matched.add(str(item.data(ROLE_ID)))
            rows.append((item, ok))
        shown = self._pack_folders().visible(matched if filter_active else None)
        revealed = False
        for item, ok in rows:
            was_hidden = item.isHidden()
            if item.data(ROLE_NODE_ID):  # a row of the folder tree
                should_hide = str(item.data(ROLE_NODE_ID)) not in shown
            else:  # Mixed and other rows outside the tree
                should_hide = filter_active and not ok
            item.setHidden(should_hide)
            if was_hidden and not should_hide:
                revealed = True
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(ROLE_FOLDER):
                item.setHidden(str(item.data(ROLE_NODE_ID) or "") not in shown)
        self._update_status_indicator()
        if revealed and not self._populating_list:
            self._prime_thumbnails_async(self.themes)

    def selected(self) -> dict | None:
        item = self.list.currentItem()
        if not item:
            return None
        tid = item.data(ROLE_ID)
        return next((t for t in self.themes if t["id"] == tid), None)

    def _set_virtual_details(self, is_virtual: bool) -> None:
        """Show only actions that have a real target for a virtual Mixed pack."""
        self.preview.setVisible(not is_virtual)
        self.size_card.setVisible(not is_virtual)
        self.random_btn.setVisible(not is_virtual)
        self.apply_btn.setVisible(not is_virtual)
        self.library_summary_lbl.setVisible(not is_virtual)
        action_bar = getattr(self.views.library, "action_bar", None)
        if action_bar is not None:
            action_bar.setVisible(not is_virtual)
        self._details_layout.setStretch(self._preview_layout_index, 0 if is_virtual else 1)
        self._details_layout.setStretch(self._virtual_details_stretch_index, 1 if is_virtual else 0)

    def _reload_selected_preview(self, *, force: bool = False) -> None:
        """Load the actual selected pack, including a same-row rotation."""
        theme = self.selected()
        if not theme or theme.get("virtual"):
            self.preview.clear_preview()
            return
        theme_path = Path(theme["path"])
        if not theme_path.is_dir():
            self.preview.clear_preview()
            return
        if self.isVisible():
            # The startup scan can finish after showEvent suspended an empty preview.
            self.preview.set_suspended(False, reload=False)
        self.preview.load_theme(
            theme_path,
            self.size.value(),
            self._cursor_mappings_for(theme["id"]),
            force=force,
        )

    def show_details(
        self,
        current,
        previous=None,
        *,
        force_preview: bool = False,
    ) -> None:
        t = self.selected()
        if not t:
            self.preview.clear_preview()
            self._set_virtual_details(False)
            for btn in (
                self.btn_pack_info,
                self.btn_open_dir,
                self.btn_export,
                self.btn_rename,
                self.btn_delete,
            ):
                btn.setVisible(True)
                btn.setEnabled(False)
            self.btn_mixed_random.setVisible(False)
            self.btn_mixed_random.setEnabled(False)
            return
        is_mixed = is_mixed_theme(t)
        is_virtual = bool(t.get("virtual"))
        self._set_virtual_details(is_virtual)
        self.btn_pack_info.setVisible(not is_virtual)
        self.btn_pack_info.setEnabled(not is_virtual)
        self.btn_mixed_random.setVisible(is_mixed)
        self.btn_mixed_random.setEnabled(is_mixed and not getattr(self, "_default_mode", False))
        for btn in (self.btn_open_dir, self.btn_rename, self.btn_export, self.btn_delete):
            # Generated Mixed packs are outputs, not editable user packs.
            btn.setVisible(not is_mixed)
        self.btn_open_dir.setEnabled(not is_virtual and not is_mixed)
        self.btn_export.setEnabled(not is_virtual and not is_mixed)
        self.btn_rename.setEnabled(bool(t["user"]) and not is_mixed and not is_virtual)
        self.btn_delete.setEnabled(bool(t["user"]) and not is_mixed and not is_virtual)
        self.title.setText(t["name"])

        kind = (
            self.tr_key("tag_mixed")
            if is_mixed
            else (self.tr_key("kind_user") if t["user"] else self.tr_key("kind_system"))
        )
        if is_mixed:
            details = self.tr_key("mixed_pack_summary")
        else:
            details = self.tr_key("summary_short", kind=kind, count=t["count"])
        self.info.setToolTip(self.tr_key("mixed_pack_hint") if is_mixed else "")
        missing_roles = [str(role) for role in (t.get("missing_roles") or [])]
        if t.get("missing") or missing_roles:
            details += "\n" + (
                f"{self.tr_key('tag_missing')}: {len(missing_roles)}"
                if missing_roles
                else self.tr_key("missing_files")
            )
        self.info.setText(details)
        self._reload_selected_preview(force=force_preview)
        self._update_status_indicator()

    def _show_pack_details_dialog(self) -> None:
        t = self.selected()
        if not t:
            return
        is_mixed = is_mixed_theme(t)
        kind = (
            self.tr_key("tag_mixed")
            if is_mixed
            else (self.tr_key("kind_user") if t["user"] else self.tr_key("kind_system"))
        )
        comment_block = (
            f"\n{self.tr_key('detail_desc')}: {t['comment']}" if t["comment"] else ""
        )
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
                if missing_roles
                else self.tr_key("missing_files")
            )
        dep("QMessageBox").information(
            self, t["name"], f"{line1}\n{line2}{missing_block}{comment_block}"
        )

    def _show_how_it_works_dialog(self) -> None:
        is_flatpak = dep("IS_FLATPAK")
        apply_line = self.tr_key("how_works_apply_dconf" if is_flatpak else "how_works_apply")
        if dep("sys").platform == "win32":
            import_line = self.tr_key("how_works_import_windows")
        else:
            import_line = self.tr_key(
                "how_works_import_flatpak" if is_flatpak else "how_works_import"
            )
        dep("QMessageBox").information(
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
            dep("QMessageBox").warning(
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
        dep("QMessageBox").warning(
            self, APP_NAME, self.tr_key("folder_open_failed", path=target)
        )

    def _is_active_pack(self, theme_id: str) -> bool:
        return bool(
            theme_id and not self._default_mode and theme_id in (self.current_id, self._library_current_id())
        )

    def _sync_selected_shuffle_mode(self, _item=None) -> None:
        theme = self.selected()
        if not theme:
            return
        separate = is_mixed_theme(theme)
        check = self.trigger_checks["per_role"]
        triggers = sanitize_triggers(self.settings.get("shuffle_triggers"))
        if ("per_role" in triggers) != separate:
            selected_triggers = set(triggers)
            if separate:
                selected_triggers.add("per_role")
            else:
                selected_triggers.discard("per_role")
            self.settings["shuffle_triggers"] = [tid for tid in TRIGGER_IDS if tid in selected_triggers]
            self.save_settings()
        check.setChecked(separate)

    def _on_library_selection_changed(self, current, previous) -> None:
        if current is not None and current.data(ROLE_FOLDER):
            return  # keyboard focus on a folder header: keep the pack shown
        self._sync_selected_shuffle_mode(current)
        self.show_details(current, previous)
        preview = self.preview if current is not None and self.preview.isVisible() else None
        self._animate_page_enter(preview)

    def _update_list_active_labels(self) -> None:
        """Flip only the rows whose ACTIVE state actually changed.

        setData on every row repaints the whole list on every apply.
        """
        changed = False
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(ROLE_FOLDER):
                continue
            active = self._is_active_pack(it.data(ROLE_ID))
            if bool(it.data(ROLE_ACTIVE)) != active:
                it.setData(ROLE_ACTIVE, active)
                changed = True
        if changed:
            self.list.viewport().update()

    def _set_default_mode(self, enabled: bool) -> None:
        """Pause automatic cursor changes without discarding user preferences."""
        self._default_mode = enabled
        self.settings["default_mode"] = enabled
        if hasattr(self, "shortcut"):
            self.shortcut.setEnabled(not enabled)
        selected = self.selected() if hasattr(self, "list") else None
        mixed_selected = is_mixed_theme(selected)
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
        if self._apply_in_progress:
            return False
        self._default_saved_theme_id = (
            self.current_id
            or self._default_saved_theme_id
            or self.settings.get("active_theme", "")
        )
        self.current_id = ""
        self._set_default_mode(True)
        self.save_settings()
        try:
            _ok, errors = dep("reset_to_default")(self.size.value())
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
        self._forget_desktop_cursor_preview()
        self._pulse_button(getattr(self, "default_cursor_btn", None), "success")
        self.show_toast(self.tr_key("toast_default_applied"), kind="success", timeout_ms=7000)
        return True

    def _apply_by_id(
        self,
        theme_id: str,
        show_dialog: bool = False,
        custom_base_id: str | None = None,
        defer_preview: bool = False,
    ) -> bool:
        """Apply a theme; ``custom_base_id`` is the pack it was made from, if it is a changed copy.

        Without one, the theme in use keeps the pack it is known to come from.
        """
        if self._apply_in_progress:
            # A slow backend (dconf/gsettings timeouts) must not let a timer
            # tick or a second click interleave two applies and two saves.
            return False
        if custom_base_id is None:
            in_use = theme_id == self.current_id
            custom_base_id = self.settings.get("custom_cursor_base_id", "") if in_use else ""
            changed = self._changed_copy_of(theme_id)
            if changed:
                theme_id, custom_base_id = changed, theme_id
        self._apply_in_progress = True
        busy_message = self.tr_key("apply_busy")
        self.statusBar().showMessage(busy_message, 0)
        try:
            ok, errors = dep("apply_theme")(theme_id, self.size.value())
        except Exception as exc:
            ok, errors = False, [str(exc)]
        finally:
            self._apply_in_progress = False
            # Keep the "active: … (N px)" message the happy path just posted.
            if self.statusBar().currentMessage() == busy_message:
                self.statusBar().clearMessage()
        return self._finish_apply(
            theme_id, self.size.value(), ok, errors, show_dialog, custom_base_id,
            select_row=True, defer_preview=defer_preview,
        )

    def _changed_copy_of(self, theme_id: str) -> str:
        """The copy of a pack that has the cursors the user changed in it; "" if there are none."""
        mappings = self._cursor_mappings_for(theme_id)
        path = next((theme["path"] for theme in self.themes if theme["id"] == theme_id), None)
        if not mappings or not path:
            return ""
        try:
            return dep("generate_custom_cursor_theme")(
                Path(path), mappings, dep("USER_THEMES"), CONFIG_DIR / "cursor-originals",
            )[0]
        except (OSError, ValueError):
            _LOG.warning("Could not change the cursors of %s", theme_id, exc_info=True)
            return ""

    def _finish_apply(
        self, theme_id, size, ok, errors, show_dialog, custom_base_id,
        *, select_row=False, defer_preview=False,
    ) -> bool:
        errors = list(errors or [])
        if not ok:
            detail = "\n".join(errors[:5]) or self.tr_key("default_reset_unknown_error")
            self.show_toast(
                f"{self.tr_key('theme_apply_failed')}: {detail}",
                kind="error",
                timeout_ms=7000,
            )
            if show_dialog:
                dep("QMessageBox").warning(
                    self,
                    self.tr_key("msg_applied_title"),
                    f"{self.tr_key('theme_apply_failed')}\n\n{detail}",
                )
            return False

        self.current_id = theme_id
        self._default_saved_theme_id = ""
        self._forget_desktop_cursor_preview()
        self.settings["custom_cursor_base_id"] = custom_base_id
        self.settings["active_theme"] = self.current_id
        self.settings["size"] = size
        if self._default_mode:
            self._set_default_mode(False)
        self.save_settings()
        self._update_list_active_labels()
        self._rebuild_tray_quick_menu()

        if select_row:
            row_id = self._library_current_id()
            for i in range(self.list.count()):
                item = self.list.item(i)
                if item.data(ROLE_ID) == row_id and item is not self.list.currentItem():
                    blocked = self.list.blockSignals(True)
                    try:
                        self.list.setCurrentRow(i)
                    finally:
                        self.list.blockSignals(blocked)
                    if not defer_preview:
                        self.show_details(item)
                    break
        self._update_status_indicator()
        self.statusBar().showMessage(
            f"{self.tr_key('active_prefix')}: {theme_id} ({size} px)", 5000
        )
        if errors:
            detail = "\n".join(errors[:5])
            # Automatic rotations would repeat the same warning every time.
            if show_dialog or detail != self._last_apply_warning:
                self.show_toast(f"{self.tr_key('msg_applied_title')}: {detail}", kind="error")
            self._last_apply_warning = detail
            if show_dialog:
                dep("QMessageBox").warning(
                    self,
                    self.tr_key("msg_applied_title"),
                    self.tr_key("msg_applied_body") + "\n\n" + detail,
                )
        else:
            self._last_apply_warning = ""
            if show_dialog:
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
            if self._apply_in_progress:
                return
            self._apply_pack_async(t["id"])
        except Exception as exc:
            self._pulse_button(getattr(self, "apply_btn", None), "error")
            self.show_toast(
                f"{self.tr_key('theme_apply_failed')}: {exc}",
                kind="error",
                timeout_ms=7000,
            )

    def _apply_pack_async(
        self,
        theme_id: str,
        *,
        custom_base_id: str | None = None,
        defer_preview: bool = False,
        show_dialog: bool = False,
    ) -> bool:
        """Apply a pack off the GUI thread; returns whether a task started.

        Hotkeys, the tray menu, per-app switching and the Apply button all
        go through here so a slow backend (dconf/gsettings, first-time
        scalable-cursor generation) never freezes the window.  Internal
        callers that need a synchronous result keep ``_apply_by_id``.
        """
        if self._apply_in_progress:
            return False
        theme = next((t for t in self.themes if t["id"] == theme_id), None)
        if theme is None:
            return False
        if (theme.get("virtual") or theme["id"] == MIXED_THEME_ID) and is_mixed_theme(theme):
            # The placeholder has no on-disk theme to apply yet.  Materialise
            # a real mixed pack first, just like the pack's Random button.
            self.randomize_mixed(allow_default_exit=True)
            return True
        if self._desktop_preview_snapshot is not None:
            self._restore_desktop_cursor_preview()
        path = Path(theme["path"])
        size = self.size.value()
        mappings = self._cursor_mappings_for(theme_id)
        self._apply_in_progress = True
        self._set_button_busy(self.apply_btn, True)
        self.statusBar().showMessage(f"{self.tr_key('apply_busy')} {theme['name']}", 0)
        animation = None
        if tokens.active_mode() != "retro":
            badge_effect = QGraphicsOpacityEffect(self.active_badge)
            badge_effect.setOpacity(1.0)
            self.active_badge.setGraphicsEffect(badge_effect)
            animation = QVariantAnimation(self.active_badge)
            animation.setDuration(850)
            animation.setStartValue(1.0)
            animation.setKeyValueAt(0.5, 0.55)
            animation.setEndValue(1.0)
            animation.setLoopCount(-1)
            animation.valueChanged.connect(badge_effect.setOpacity)
            animation.start()

        def apply(_progress):
            target = theme_id
            if mappings:
                target, _ = dep("generate_custom_cursor_theme")(
                    path, mappings, dep("USER_THEMES"), CONFIG_DIR / "cursor-originals",
                )
            ok, errors = dep("apply_theme")(target, size)
            return target, ok, errors

        task = _BackgroundTask(apply, self)
        self._background_tasks.append(task)

        def done(result):
            self._apply_in_progress = False
            self._set_button_busy(self.apply_btn, False)
            if animation is not None:
                animation.stop()
                animation.deleteLater()
                self.active_badge.setGraphicsEffect(None)
            self.statusBar().clearMessage()
            if self._quitting:
                return
            target, ok, errors = result
            applied = self._finish_apply(
                target, size, ok, errors, show_dialog,
                custom_base_id if custom_base_id is not None else (theme_id if mappings else ""),
                select_row=True, defer_preview=defer_preview,
            )
            if applied and not errors:
                self.show_toast(self.tr_key("toast_applied", name=theme["name"]), kind="success")
            self._pulse_button(self.apply_btn, "success" if applied else "error")

        def release():
            if task in self._background_tasks:
                self._background_tasks.remove(task)
            task.deleteLater()

        task.succeeded.connect(done)
        task.failed.connect(lambda error: done((theme_id, False, [error])))
        task.cancelled.connect(lambda: done((theme_id, False, [])))
        task.finished.connect(release)
        task.start()
        return True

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
        for stale_path in dep("cleanup_stale_mixed_cursor_themes")(dep("USER_THEMES"), Path(mixed_path)):
            evict_theme_cache(stale_path)
        if not self.themes or not is_mixed_theme(self.themes[0]):
            self._populate_themes([*self.themes, info], preview_force=True)
            return
        theme = self._prepare_theme(info)
        theme.update(is_mixed=True, virtual=False)
        self._library_revision += 1
        self.themes[0] = theme
        item = self.list.item(0)
        blocked = self.list.blockSignals(True)
        try:
            self._fill_library_item(item, theme, set())
            self.list.setCurrentItem(item)
        finally:
            self.list.blockSignals(blocked)
        self.filter_themes(self.search.text())
        self.show_details(item, force_preview=True)
        self._prime_thumbnails_async(self.themes)

    def _mixed_theme_paths(self) -> list[Path]:
        return [
            Path(theme["path"])
            for theme in self.themes
            if is_mixed_theme(theme) and theme.get("path")
        ]

    def _generate_mixed(
        self, assignments: dict[str, str], label: str = "Mixed"
    ) -> tuple[str, Path]:
        """Build a generated pack for ``assignments`` (may raise OSError/ValueError)."""
        return dep("generate_mixed_cursor_theme")(
            mixed_theme_sources(self.themes, assignments),
            assignments,
            dep("USER_THEMES"),
            display_label=label,
        )

    def _apply_mixed_plan(self, plan: dict) -> str | None:
        """Generate and apply the Mixed pack for ``plan``; its id, or None on failure."""
        assignments = plan["role_assignments"]
        old_mixed_paths = self._mixed_theme_paths()
        try:
            mixed_id, mixed_path = self._generate_mixed(assignments)
        except (OSError, ValueError) as exc:
            self.save_settings()
            self.show_toast(str(exc), kind="error")
            return None
        self.settings["mixed_theme_id"] = mixed_id
        self.settings["per_role_last_assignments"] = dict(assignments)
        record_shuffle_outcome(self.settings, mixed_id)
        base_id = plan["choice"]["id"] if plan.get("choice") else ""
        if not self._apply_by_id(
            mixed_id, show_dialog=False, custom_base_id=base_id, defer_preview=True
        ):
            return None
        self._refresh_mixed_after_rotation(mixed_id, mixed_path, old_mixed_paths)
        return mixed_id

    def randomize_mixed(self, *_args, allow_default_exit: bool = False) -> bool:
        """Re-roll every eligible component of the pinned Mixed pack.

        This is deliberately independent of the automatic trigger settings:
        pressing the pack's Random button always performs a fresh per-role
        draw, while explicit role pins continue to take precedence.
        """
        if self._apply_in_progress:
            return False
        if self._default_mode and not allow_default_exit:
            self._pulse_button(getattr(self, "btn_mixed_random", None), "info")
            self.show_toast(self.tr_key("toast_default_mode_active"), kind="info")
            return False
        if not self.themes:
            self._pulse_button(getattr(self, "btn_mixed_random", None), "info")
            self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False
        plan = plan_mixed_shuffle(self.themes, self.settings)
        self.settings["shuffle_bag"] = plan["shuffle_bag"]
        self.settings["role_bags"] = plan["role_bags"]
        self.settings["shuffle_click_counter"] = plan["click_counter"]
        if not plan["pool_size"] or plan["reason"] == "empty_pool":
            self.save_settings()
            self._update_status_indicator()
            self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False
        if not plan.get("triggered") or not plan.get("role_assignments"):
            self.save_settings()
            self._update_status_indicator()
            return False

        if self._apply_mixed_plan(plan) is None:
            self._pulse_button(getattr(self, "btn_mixed_random", None), "error")
            return False
        self.save_settings()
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

        ``trigger`` is one of TRIGGER_IDS, ``"click"`` (a real global mouse
        event), or ``"manual"`` (Shuffle button / tray / hotkey / ``--random``).
        When omitted it derives from ``manual_trigger`` for back-compat.
        Only ``"click"`` feeds the clicks counter; manual and forced requests
        rotate immediately without counting. Timer/schedule/idle respect the
        cooldown enforced inside :func:`plan_shuffle`; click/manual/force bypass it.
        Extra positional args
        (Qt ``clicked`` checked-state) are accepted and ignored.
        Returns True when a rotation actually happened.
        """
        self._shuffle_failed = False
        if self._apply_in_progress:
            return False
        if trigger is None:
            trigger = "manual" if manual_trigger else "timer"
        is_manual = trigger == "manual"
        sender = self.sender() if is_manual else None
        if sender is getattr(self, "header_random_btn", None):
            feedback_btn = sender
        elif is_manual:
            btn_rand = getattr(self, "random_btn", None)
            btn_hdr = getattr(self, "header_random_btn", None)
            feedback_btn = (
                btn_rand if (btn_rand is not None and btn_rand.isVisible()) else btn_hdr
            )
        else:
            feedback_btn = None
        if getattr(self, "_default_mode", False):
            if is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(self.tr_key("toast_default_mode_active"), kind="info")
            return False
        if not self.themes and trigger != "click":
            if is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False

        plan = dep("plan_shuffle")(self.themes, self.settings, trigger=trigger)
        self.settings["shuffle_bag"] = plan["shuffle_bag"]
        self.settings["role_bags"] = plan["role_bags"]
        self.settings["shuffle_click_counter"] = plan["click_counter"]

        if not plan["pool_size"] or plan["reason"] == "empty_pool":
            self.save_settings()
            self._update_status_indicator()
            if trigger == "click":
                self._on_triggers_changed()
            if is_manual:
                self._pulse_button(feedback_btn, "info")
                self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
            return False

        if not plan["triggered"]:
            # A global mouse event was counted, but the threshold is not met.
            # Manual requests never take this path when the pool is usable.
            self.save_settings()
            self._update_status_indicator()
            self._on_triggers_changed()
            return False

        self.settings["last_random_at"] = time.time()

        if plan.get("role_assignments"):
            choice_name = self.tr_key("mixed_pack_name")
            if self._apply_mixed_plan(plan) is None:
                self._pulse_button(feedback_btn, "error")
                self._shuffle_failed = True
                return False
        else:
            choice = plan.get("choice")
            if not choice:
                self.save_settings()
                if is_manual:
                    self._pulse_button(feedback_btn, "info")
                    self.show_toast(self.tr_key("shuffle_pool_empty"), kind="info")
                return False
            record_shuffle_outcome(self.settings, choice["id"])
            if not self._apply_by_id(choice["id"], show_dialog=False, defer_preview=True):
                self._pulse_button(feedback_btn, "error")
                self._shuffle_failed = True
                return False
            # The row signal was deferred; reload even if the selection did not move.
            self.show_details(self.list.currentItem(), force_preview=True)
            choice_name = choice.get("name", choice["id"])

        remaining = len(plan["shuffle_bag"])
        if trigger in ("timer", "force", "click") or (
            is_manual and self.settings.get("reset_timer_on_manual", True)
        ):
            self._arm_timer()

        self._update_status_indicator()
        self._on_triggers_changed()
        if is_manual:
            self._pulse_button(feedback_btn, "success")
            self.show_toast(
                self.tr_key("toast_shuffled", name=choice_name), kind="success", timeout_ms=3500
            )
        else:
            self.statusBar().showMessage(f"{choice_name} · {self.tr_key('bag_remaining', n=remaining)}", 5000)
        return True

    def restore_schedule(self) -> None:
        # Only the schedule set up at launch takes over from the tray agent.
        resumed, self._resumed = self._resumed, None
        if getattr(self, "_default_mode", False):
            self._set_default_mode(True)
            self._tick_countdown()
            return
        if resumed is not None:
            # The agent has seen to this minute's scheduled change.
            from datetime import datetime

            self._schedule_fired_key = datetime.now().strftime("%Y-%m-%d %H:%M")

        self._arm_timer(resumed["next"] if resumed else 0.0)
        self._update_status_indicator()
        self._tick_countdown()

    # --- Preferences: every control applies as soon as it changes -------------
    def _on_trigger_toggled(self) -> None:
        before = sanitize_triggers(self.settings.get("shuffle_triggers"))
        wanted = self._collect_triggers()
        if wanted != before:
            store_triggers(self.settings, wanted)
            self.settings["shuffle_click_counter"] = 0
            self._save_settings_soon()
            if ("timer" in wanted) != ("timer" in before):
                self._arm_timer()
        self._tick_countdown()

    def _on_interval_changed(self) -> None:
        self._arm_timer()
        self._tick_countdown()

    def _on_pool_mode_changed(self) -> None:
        self._change_setting("random_pool_mode", self.pool_mode_combo.currentData())
        self._update_status_indicator()

    def _on_schedule_times_typed(self, text: str) -> None:
        """Take over complete times while typing; the rest waits for the field to be left."""
        parts = [part for part in text.replace(" ", "").split(",") if part]
        if parts and all(parse_schedule_times(part) for part in parts):
            self._change_setting("schedule_times", normalize_schedule_times(text)[0])

    def _commit_schedule_times(self) -> None:
        field = self.schedule_times_edit
        if not field.isModified():
            return
        times, wrong = normalize_schedule_times(field.text())
        if times or not wrong:
            self._change_setting("schedule_times", times or default_settings()["schedule_times"])
        self._show_schedule_times()
        if wrong:
            self.show_toast(self.tr_key("schedule_invalid", times=", ".join(wrong)), kind="error", timeout_ms=9000)

    def _show_schedule_times(self) -> None:
        times, _wrong = normalize_schedule_times(str(self.settings.get("schedule_times", "")))
        self.schedule_times_edit.setText(times.replace(",", ", "))

    def _on_hotkey_captured(self, hotkey: str) -> None:
        self._change_setting("hotkey", hotkey)
        self._use_hotkey()
        self._update_status_indicator()

    def _use_hotkey(self) -> None:
        hotkey = self.settings.get("hotkey", "Ctrl+Alt+R")
        self.hotkey.set_shortcut(hotkey)
        self.shortcut.setKey(QKeySequence(hotkey))
        self.random_btn.setText(f"{self.tr_key('btn_random_now')} ({hotkey})")

    # --- Per-pack hotkeys ----------------------------------------------------
    def _refresh_pack_shortcuts(self) -> None:
        """Rebuild the in-app QShortcuts for every pack with a hotkey.

        On GNOME the same bindings are also registered as system
        keybindings (``--apply <id>``) so they work with the window
        hidden; the QShortcut is the guaranteed path everywhere.
        """
        for sc in getattr(self, "_pack_shortcuts", {}).values():
            sc.setEnabled(False)
            sc.deleteLater()
        self._pack_shortcuts = {}
        hotkeys = self.settings.get("pack_hotkeys")
        if not isinstance(hotkeys, dict) or not hotkeys:
            return
        known = {t["id"] for t in self.themes}
        for theme_id, accel in hotkeys.items():
            if theme_id not in known or not isinstance(accel, str) or not accel.strip():
                continue
            sc = QShortcut(QKeySequence(accel), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(lambda tid=theme_id: self._apply_pack_by_id(tid))
            self._pack_shortcuts[theme_id] = sc

    def _apply_pack_by_id(self, theme_id: str) -> bool:
        """Apply one pack by id, whatever the selection is (off-thread)."""
        return self._apply_pack_async(theme_id)

    def _register_pack_shortcut(self, theme_id: str, accel: str) -> None:
        """Best-effort system keybinding for a pack hotkey (GNOME only)."""
        try:
            from ..platforms.factory import get_backend

            backend = get_backend()
            if backend.supports_global_shortcut():
                theme = next((t for t in self.themes if t["id"] == theme_id), None)
                backend.set_pack_shortcut(theme_id, accel, name=theme["name"] if theme else theme_id)
        except Exception:
            pass  # the in-app QShortcut still works

    def _prompt_pack_hotkey(self, theme_id: str) -> None:
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout
        from .components.widgets import HotkeyEdit

        theme = next((t for t in self.themes if t["id"] == theme_id), None)
        if theme is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr_key("pack_hotkey_dialog_title", name=theme["name"]))
        layout = QVBoxLayout(dialog)
        hint = QLabel(self.tr_key("pack_hotkey_dialog_hint"))
        hint.setWordWrap(True)
        hint.setObjectName("mutedText")
        layout.addWidget(hint)
        edit = HotkeyEdit(self.settings.get("pack_hotkeys", {}).get(theme_id, ""))
        edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        edit.rejected.connect(
            lambda accel: self.show_toast(
                self.tr_key("pack_hotkey_types_text", accel=accel), kind="error", timeout_ms=3500
            )
        )
        layout.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        accel = edit.shortcut()
        if not accel:
            return
        hotkeys = dict(self.settings.get("pack_hotkeys") or {})
        owner = pack_hotkey_conflict(
            hotkeys, theme_id, accel, self.settings.get("hotkey", "Ctrl+Alt+R")
        )
        if owner:
            owner_name = (
                self.tr_key("lbl_app_hotkey")
                if owner == "global"
                else next((t["name"] for t in self.themes if t["id"] == owner), owner)
            )
            self.show_toast(
                self.tr_key("pack_hotkey_conflict", accel=accel, owner=owner_name),
                kind="error",
                timeout_ms=3500,
            )
            return
        hotkeys[theme_id] = accel
        self.settings["pack_hotkeys"] = hotkeys
        self.save_settings()
        self._refresh_pack_shortcuts()
        self._refresh_pack_hotkey_rows()
        self._register_pack_shortcut(theme_id, accel)
        self.show_toast(
            self.tr_key("pack_hotkey_assigned", accel=accel, name=theme["name"]),
            kind="success",
            timeout_ms=3000,
        )

    def _clear_pack_hotkey(self, theme_id: str) -> None:
        hotkeys = dict(self.settings.get("pack_hotkeys") or {})
        hotkeys.pop(theme_id, None)
        self.settings["pack_hotkeys"] = hotkeys
        self.save_settings()
        self._refresh_pack_shortcuts()
        self._refresh_pack_hotkey_rows()
        try:
            from ..platforms.factory import get_backend

            get_backend().remove_pack_shortcut(theme_id)
        except Exception:
            pass
        theme = next((t for t in self.themes if t["id"] == theme_id), None)
        self.show_toast(
            self.tr_key("pack_hotkey_cleared", name=theme["name"] if theme else theme_id),
            kind="success",
            timeout_ms=2500,
        )

    # --- Per-application cursor switching ------------------------------------
    def _foreground_app_id(self) -> str | None:
        try:
            from ..platforms.factory import get_backend

            return get_backend().foreground_app_id()
        except Exception:
            return None

    def _foreground_detection_unavailable(self) -> bool:
        """Whether the *session* cannot report focused windows at all.

        A momentary miss (nothing focused, or our own window focused) must not
        show the "detection is unavailable" note; only a platform that has no
        focused-window API does.
        """
        from ..core.app_picker import FOREGROUND_UNAVAILABLE, FOREGROUND_WAYLAND_UNSUPPORTED

        try:
            from ..platforms.factory import get_backend

            backend = get_backend()
            status = getattr(backend, "foreground_app_id_status", None)
            if not callable(status):
                return backend.foreground_app_id() is None
            _app_id, state = status()
            return state in (FOREGROUND_WAYLAND_UNSUPPORTED, FOREGROUND_UNAVAILABLE)
        except Exception:
            return True

    def _poll_foreground_app(self) -> None:
        app_id = self._foreground_app_id()
        if not app_id:
            return
        previous = getattr(self, "_last_foreground_app", None)
        self._last_foreground_app = app_id
        if previous == app_id or getattr(self, "_apply_in_progress", False):
            return
        mappings = sanitize_app_cursor_mappings(self.settings.get("app_cursor_mappings"))
        if not mappings:
            return
        wanted = should_switch_app_cursor(
            previous_app=previous,
            current_app=app_id,
            mappings=mappings,
            available_theme_ids={t["id"] for t in self.themes},
            current_theme_id=self.current_id or "",
            default_mode=bool(getattr(self, "_default_mode", False)),
        )
        if wanted:
            self._apply_pack_by_id(wanted)
            theme = next((t for t in self.themes if t["id"] == wanted), None)
            if theme:
                self.show_toast(
                    self.tr_key("app_cursor_applied", app=app_id, pack=theme["name"]),
                    kind="success",
                    timeout_ms=2500,
                )

    def _rebuild_app_cursor_controls(self) -> None:
        if not hasattr(self, "app_cursor_pack_combo"):
            return
        combo = self.app_cursor_pack_combo
        combo.blockSignals(True)
        try:
            combo.clear()
            for theme in self.themes:
                combo.addItem(theme["name"], theme["id"])
            if not hasattr(self, "app_cursor_list"):
                return
            lst = self.app_cursor_list
            lst.clear()
            names = {t["id"]: t["name"] for t in self.themes}
            for app_id, theme_id in sorted(self.settings.get("app_cursor_mappings", {}).items()):
                lst.addItem(
                    self.tr_key(
                        "app_cursor_rule",
                        app=app_id,
                        pack=names.get(theme_id, theme_id),
                    )
                )
                lst.item(lst.count() - 1).setData(Qt.ItemDataRole.UserRole, app_id)
        finally:
            combo.blockSignals(False)
        if hasattr(self, "app_cursor_count_lbl"):
            self.app_cursor_count_lbl.setText(
                self.tr_key("app_cursor_rules_count", count=lst.count())
            )
        if hasattr(self, "app_cursor_empty_lbl"):
            self.app_cursor_empty_lbl.setVisible(lst.count() == 0)
        if hasattr(self, "app_cursor_detect_note"):
            self.app_cursor_detect_note.setVisible(self._foreground_detection_unavailable())
        self._refresh_pack_hotkey_rows()

    def _refresh_pack_hotkey_rows(self) -> None:
        """Rebuild the Customization tab's per-pack hotkey rows."""
        if not hasattr(self, "pack_hotkey_rows_layout"):
            return
        from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

        layout = self.pack_hotkey_rows_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        query = (
            self.pack_hotkey_search.text().strip().lower()
            if hasattr(self, "pack_hotkey_search")
            else ""
        )
        try:
            from ..platforms.factory import get_backend

            global_accel = (
                self.settings.get("gnome_shortcut", "<Primary><Alt>r")
                if get_backend().supports_global_shortcut()
                else self.settings.get("hotkey", "Ctrl+Alt+R")
            )
        except Exception:
            global_accel = self.settings.get("hotkey", "Ctrl+Alt+R")
        global_row = QHBoxLayout()
        global_row.setSpacing(10)
        global_lbl = QLabel(self.tr_key("lbl_app_hotkey"))
        global_row.addWidget(global_lbl, 1)
        global_pill = QLabel(global_accel)
        global_pill.setObjectName("infoPill")
        global_row.addWidget(global_pill)
        holder = QWidget()
        holder.setLayout(global_row)
        layout.addWidget(holder)

        hotkeys = self.settings.get("pack_hotkeys") or {}
        shown = 0
        for theme in self.themes:
            name = theme.get("name") or theme["id"]
            if query and query not in name.lower() and query not in str(theme.get("id", "")).lower():
                continue
            shown += 1
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(QLabel(name), 1)
            accel = hotkeys.get(theme["id"])
            pill = QLabel(accel if accel else self.tr_key("lbl_no_hotkey"))
            pill.setObjectName("infoPill" if accel else "mutedText")
            row.addWidget(pill)
            assign = QPushButton(self.tr_key("btn_assign_hotkey"))
            assign.setProperty("btnSize", "xs")
            assign.clicked.connect(
                lambda _checked, tid=theme["id"]: self._prompt_pack_hotkey(tid)
            )
            row.addWidget(assign)
            clear = QPushButton(self.tr_key("btn_clear_hotkey"))
            clear.setProperty("btnSize", "xs")
            clear.setEnabled(bool(accel))
            clear.clicked.connect(
                lambda _checked, tid=theme["id"]: self._clear_pack_hotkey(tid)
            )
            row.addWidget(clear)
            holder = QWidget()
            holder.setLayout(row)
            layout.addWidget(holder)
        if shown == 0 and query:
            empty = QLabel(self.tr_key("lbl_no_packs_match"))
            empty.setObjectName("mutedText")
            layout.addWidget(empty)

    def _on_app_cursor_choose(self) -> None:
        from .components.app_picker import AppPickerDialog

        dialog = AppPickerDialog(self, i18n=self.i18n)
        dialog.selected.connect(self._on_app_cursor_picked)
        dialog.exec()

    def _on_app_cursor_picked(self, app_id: str) -> None:
        self.app_cursor_app_edit.setText(app_id)

    def _on_app_cursor_add(self) -> None:
        app_id = normalize_app_id(self.app_cursor_app_edit.text())
        theme_id = self.app_cursor_pack_combo.currentData()
        if not app_id or not theme_id:
            return
        mappings = sanitize_app_cursor_mappings(self.settings.get("app_cursor_mappings"))
        mappings[app_id] = str(theme_id)
        self.settings["app_cursor_mappings"] = mappings
        self.save_settings()
        self._rebuild_app_cursor_controls()

    def _on_app_cursor_remove(self) -> None:
        item = self.app_cursor_list.currentItem()
        if item is None:
            return
        app_id = item.data(Qt.ItemDataRole.UserRole)
        mappings = dict(self.settings.get("app_cursor_mappings") or {})
        mappings.pop(str(app_id), None)
        self.settings["app_cursor_mappings"] = mappings
        self.save_settings()
        self._rebuild_app_cursor_controls()

    def _on_language_selected(self) -> None:
        language = self.lang_combo.currentData()
        if not self._change_setting("language", language):
            return
        before = self.i18n.lang
        set_default_language(language)
        self.i18n.set_language(language)
        if self.i18n.lang != before:
            self._retranslate_ui()
            self.show_toast(self.tr_key("msg_language_applied"), kind="success", timeout_ms=2200)

    def restore_default_settings(self) -> None:
        """Put the settings of the tab in view back to their defaults."""
        automation = self.pages.currentIndex() == PAGE_AUTOMATION
        box = dep("QMessageBox")
        answer = box.question(
            self,
            self.tr_key("btn_default_settings"),
            self.tr_key("default_settings_confirm_automation" if automation else "default_settings_confirm_settings"),
            box.StandardButton.Yes | box.StandardButton.No,
            box.StandardButton.No,
        )
        if answer != box.StandardButton.Yes:
            return
        defaults = default_settings()
        if automation:
            pinned_base = self.settings.get("custom_cursor_base_id") if self._pinned_pack_in_use() else ""
            store_triggers(self.settings, defaults["shuffle_triggers"])
            self.settings.update({key: defaults[key] for key in AUTOMATION_SETTINGS})
            self.settings["shuffle_click_counter"] = 0
            self._show_automation_settings()
            self._rebuild_pin_combos()
            self._save_settings_soon()
            self._arm_timer()
            self._tick_countdown()
            if pinned_base and not self._default_mode:
                self._apply_by_id(pinned_base, show_dialog=False)
        else:
            self._on_hotkey_captured(defaults["hotkey"])
            self._on_gnome_accel_captured(readable_shortcut(defaults["gnome_shortcut"]))
            for combo, key in ((self.close_behavior_combo, "close_behavior"), (self.lang_combo, "language")):
                combo.setCurrentIndex(combo.findData(defaults[key]))
            if hasattr(self, "hide_cursor_typing_toggle"):
                self.hide_cursor_typing_toggle.setChecked(bool(defaults["hide_cursor_while_typing"]))
            if hasattr(self, "typing_cursor_delay_spin"):
                self.typing_cursor_delay_spin.setValue(int(defaults["typing_cursor_delay_ms"]))
            if hasattr(self, "shake_cursor_enlarge_toggle"):
                self.shake_cursor_enlarge_toggle.setChecked(bool(defaults["shake_cursor_enlarge"]))
        self.show_toast(self.tr_key("toast_default_settings"), kind="success")

    # --- Drag & drop import ----------------------------------------------------
    def _on_files_dropped(self, paths: list) -> None:
        """Route dropped archives, folders and Windows cursor files to import."""
        folders = [p for p in paths if p.is_dir()]
        files = [p for p in paths if p.is_file()]
        windows_files = [p for p in files if p.suffix.lower() in (".cur", ".ani", ".inf")]
        # A damaged archive counts as well: the importer says what is wrong with it.
        archives = [
            p for p in files
            if p not in windows_files
            and (p.suffix.lower() in (".zip", ".tar", ".tgz", ".gz", ".xz", ".bz2") or is_archive(p))
        ]
        for pack in (*folders, *archives):
            self._import_pack(pack)
        if not (folders or archives or windows_files):
            self.show_toast(self.tr_key("err_archive_unsupported"), kind="error")
        # A dropped .inf stands for the pack beside it, not one more theme per file.
        described = {p.parent for p in windows_files if p.suffix.lower() == ".inf"}
        for cursor_file in windows_files:
            if cursor_file.suffix.lower() == ".inf" or cursor_file.parent not in described:
                self._import_windows_from_path(cursor_file)

    # --- Import / Rename / Delete / Export ---
    def _import_pack(self, path: Path) -> None:
        """Import an archive or folder with the importer that reads its format."""

        def _import(windows: bool) -> None:
            if windows:
                self._import_windows_from_path(path)
            elif path.is_dir():
                self._import_folder_path(path)
            else:
                self._import_archive_path(path)

        windows = looks_like_windows_pack(path)
        if windows is not None:
            _import(windows)
            return
        # Too many files to go through while the window waits.
        reading_label = self.tr_key("import_progress_reading")
        self._run_background_with_progress(
            self.tr_key("btn_import"),
            lambda progress: looks_like_windows_pack(path, step=lambda: progress(1, reading_label)),
            _import,
        )

    def _install_theme_dirs(
        self,
        candidates: list[Path],
        *,
        interactive: bool = True,
        progress=None,
        installing_label: str | None = None,
        names: dict[Path, str] | None = None,
    ) -> list[str]:
        """Copy Xcursor theme dirs into USER_THEMES and return their ids.

        ``names`` has the name of a theme that is not in a folder of its own.
        All are installed or, when one is refused or the user cancels, none.

        This method is filesystem-only on purpose: it runs on import worker
        threads, so it must never touch ``self.settings``, the translator, or
        the settings file.  Pool bookkeeping happens on the GUI thread in
        :meth:`_register_imported_themes` once the worker reports back.

        ``interactive=True`` (legacy GUI path) asks before overwriting a
        duplicate name. Worker-thread callers must pass ``interactive=False``
        — duplicates then receive a unique ``-2``/``-3``… suffix instead of
        popping a dialog from the wrong thread.
        """
        user_themes = dep("USER_THEMES")
        user_themes.mkdir(parents=True, exist_ok=True)
        installed: list[Path] = []
        total = max(1, len(candidates))
        label = installing_label or ""
        staging = Path(tempfile.mkdtemp(prefix=".import-", dir=user_themes))
        try:
            for idx, src in enumerate(candidates):
                dest_name = (names or {}).get(src) or theme_folder_name(src)
                if progress is not None:
                    progress(
                        20 + int(70 * idx / total),
                        label.format(name=dest_name) if label else dest_name,
                    )
                dep("validate_internal_symlinks")(src)
                replaced = None
                if interactive and (user_themes / dest_name).exists():
                    dest_name = self._ask_theme_dirname(dest_name, user_themes)
                    if not dest_name:
                        continue
                    replaced = user_themes / dest_name
                theme = staging / "theme"
                shutil.copytree(src, theme, symlinks=True)
                if replaced is not None and replaced.exists():
                    shutil.rmtree(replaced)
                installed.append(install_theme(theme, user_themes, dest_name))
        except BaseException:
            for theme in installed:
                shutil.rmtree(theme, ignore_errors=True)
            raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return [theme.name for theme in installed]

    def _ask_theme_dirname(self, name: str, user_themes: Path) -> str:
        """Another name for a theme, or one whose theme may be replaced; "" to leave it out."""
        new_name, ok = QInputDialog.getText(
            self,
            self.tr_key("dup_theme_title"),
            self.tr_key("dup_theme_prompt", name=name, path=user_themes),
            text=f"{name}-imported",
        )
        cleaned = new_name.strip().replace("/", "_").replace("\\", "_")
        if not ok or cleaned in ("", ".", ".."):
            return ""
        if (user_themes / cleaned).exists():
            message_box = dep("QMessageBox")
            answer = message_box.question(
                self,
                self.tr_key("dup_theme_title"),
                self.tr_key("dup_theme_overwrite_confirm", name=cleaned, path=user_themes),
                message_box.StandardButton.Yes | message_box.StandardButton.No,
                message_box.StandardButton.No,
            )
            if answer != message_box.StandardButton.Yes:
                return ""
        return cleaned

    def _after_import(self, installed: list[str]) -> None:
        self._register_imported_themes(installed)
        if installed:
            self._after_import_done(installed)

    def _register_imported_themes(self, installed_ids: list[str]) -> None:
        """Add freshly imported packs to the shuffle pool (GUI thread only)."""
        if self._add_to_pool(installed_ids):
            self.save_settings()

    def _after_import_done(self, installed_ids: list[str]) -> None:
        if not installed_ids:
            return
        first_id, count = installed_ids[0], len(installed_ids)

        def _select() -> None:
            # Selected, not applied: the cursor in use stays the active one.
            self._select_theme_by_id(first_id)
            theme = next((t for t in self.themes if t["id"] == first_id), {})
            message = (
                self.tr_key("toast_imported_themes", n=count)
                if count > 1
                else self.tr_key(
                    "toast_imported",
                    name=theme.get("name", first_id),
                    n=len(CANONICAL_ROLES) - len(theme.get("missing_roles", CANONICAL_ROLES)),
                )
            )
            self.show_toast(message, kind="success")

        self.refresh(after=_select)

    def _import_archive_path(self, archive_path: Path) -> None:
        # Translator access stays on the GUI thread; the worker only formats
        # these pre-built strings.
        reading_label = self.tr_key("import_progress_reading")
        extracting_label = self.tr_key("import_progress_extracting")
        installing_label = self.tr_key("import_progress_installing_theme", name="{name}")

        def _work(progress):
            progress(5, reading_label)
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            # A per-import directory: a crashed run can never leave packs behind
            # that the next import would silently install.
            with tempfile.TemporaryDirectory(
                prefix="import-staging-", dir=CONFIG_DIR, ignore_cleanup_errors=True
            ) as staging:
                candidates = usable_themes(
                    dep("extract_themes_safely")(archive_path, Path(staging)), archive_path.name
                )
                progress(15, extracting_label)
                # A theme at the top level of the archive has no folder to be named after.
                stem = archive_path.stem
                archive_name = theme_dirname(stem[:-4] if stem.lower().endswith(".tar") else stem, "cursor-theme")
                return self._install_theme_dirs(
                    candidates,
                    interactive=False,
                    progress=progress,
                    installing_label=installing_label,
                    names={Path(staging): archive_name},
                )

        self._run_background_with_progress(
            self.tr_key("btn_import"), _work, self._after_import, on_failed=self._handle_import_failure
        )

    def import_pack_archive(self) -> None:
        path, _ = dep("QFileDialog").getOpenFileName(
            self,
            self.tr_key("act_import_archive"),
            "",
            self.tr_key("import_archive_filter"),
        )
        if not path:
            return
        self._import_pack(Path(path))

    def _import_folder_path(self, folder: Path) -> None:
        reading_label = self.tr_key("import_progress_reading")
        installing_label = self.tr_key("import_progress_installing_theme", name="{name}")

        def _work(progress):
            themes = find_themes(folder, lambda: progress(5, reading_label))
            return self._install_theme_dirs(
                usable_themes(themes, folder.name),
                interactive=False,
                progress=progress,
                installing_label=installing_label,
            )

        self._run_background_with_progress(
            self.tr_key("btn_import"), _work, self._after_import, on_failed=self._handle_import_failure
        )

    def import_pack_folder(self) -> None:
        folder = dep("QFileDialog").getExistingDirectory(self, self.tr_key("act_import_folder"))
        if not folder:
            return
        self._import_pack(Path(folder))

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

    def _handle_import_failure(self, message: str) -> None:
        dep("QMessageBox").critical(self, APP_NAME, message)

    def _import_windows_from_path(self, source: Path) -> None:
        def _work(progress):
            return dep("build_windows_theme")(
                source, dep("USER_THEMES"), progress=progress
            )

        def _done(result) -> None:
            self._register_imported_themes([result.theme_id])
            theme_id = result.theme_id
            display = result.display_name
            roles_n = len(getattr(result, "roles_found", []) or [])

            others = getattr(result, "other_schemes", 0)

            def _select() -> None:
                self._select_theme_by_id(theme_id)
                if others:
                    message = self.tr_key("toast_imported_more_schemes", name=display, count=others)
                    self.show_toast(message, kind="success", timeout_ms=12000)
                else:
                    self.show_toast(self.tr_key("toast_imported", name=display, n=roles_n), kind="success")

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
            self.tr_key("import_windows_title"),
            _work,
            _done,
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
            dep("QMessageBox").critical(self, APP_NAME, str(e))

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
        mappings = self.settings.get("cursor_mappings")
        if isinstance(mappings, dict):
            mappings.pop(theme_id, None)
        hotkeys = self.settings.get("pack_hotkeys")
        if isinstance(hotkeys, dict):
            hotkeys.pop(theme_id, None)
        mappings = self.settings.get("app_cursor_mappings")
        if isinstance(mappings, dict):
            for app_id in [k for k, v in mappings.items() if v == theme_id]:
                mappings.pop(app_id, None)
        if self.settings.get("custom_cursor_base_id") == theme_id:
            self.settings["custom_cursor_base_id"] = ""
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
        in_use = self._is_active_pack(t["id"])
        saved = in_use or (self._default_mode and self._library_current_id() == t["id"])
        body = self.tr_key(
            "delete_confirm_body",
            name=t["name"],
            id=t["id"],
            path=Path(t["path"]).parent,
        )
        if in_use:
            body += "\n\n" + self.tr_key("delete_confirm_in_use")
        answer = dep("QMessageBox").question(self, self.tr_key("delete_confirm_title"), body)
        if answer != dep("QMessageBox").StandardButton.Yes:
            return
        try:
            path = Path(t["path"])
            if path.is_symlink():
                path.unlink()  # the theme itself is kept somewhere else
            else:
                shutil.rmtree(path)
        except (OSError, ValueError) as e:
            dep("QMessageBox").critical(self, APP_NAME, str(e))
            self.refresh()
            return
        remove_custom_cursor_theme(t["id"], dep("USER_THEMES"))
        if saved:
            self.current_id = ""
            self._default_saved_theme_id = ""
            self.settings["active_theme"] = ""
        self._forget_theme_state(t["id"])
        self.save_settings()
        if in_use:
            # The desktop must not go on asking for a theme that is gone.
            try:
                _ok, errors = dep("reset_to_default")(self.size.value())
            except Exception as exc:
                errors = [str(exc)]
            if errors:
                detail = "\n".join(errors[:5])
                self.show_toast(self.tr_key("toast_default_failed", detail=detail), kind="error", timeout_ms=7000)
        self.refresh()

    def export_pack(self) -> None:
        t = self.selected()
        if not t:
            return
        dest, _ = dep("QFileDialog").getSaveFileName(
            self, self.tr_key("btn_export"), f"{t['id']}.zip", "ZIP (*.zip)"
        )
        if not dest:
            return
        try:
            dep("export_theme_zip")(Path(t["path"]), Path(dest))
            dep("QMessageBox").information(
                self,
                self.tr_key("export_done_title"),
                self.tr_key("export_done_body", path=dest),
            )
        except (OSError, ValueError) as e:
            # export_theme_zip() rejects external symlinks with ValueError; the
            # user must see that message instead of a lost callback exception.
            dep("QMessageBox").critical(self, APP_NAME, str(e))

    # --- Backup / Restore (portable across distros and machines) ---
    def create_backup_archive(self) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        default_path = str(Path.home() / f"cursor-shuffle-backup-{stamp}.zip")
        dest, _ = dep("QFileDialog").getSaveFileName(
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
                dep("USER_THEMES"),
                settings_snapshot,
                dest_path,
                active_theme=active_theme,
                app_version=APP_VERSION,
                progress=lambda percent, _theme: progress(percent, backup_label),
            )

        def _done(manifest) -> None:
            dep("QMessageBox").information(
                self,
                self.tr_key("backup_done_title"),
                self.tr_key(
                    "backup_done_body",
                    path=dest_path,
                    themes=len(manifest.get("themes", [])),
                ),
            )

        def _failed(message: str) -> None:
            dep("QMessageBox").critical(self, self.tr_key("backup_error_title"), message)

        self._run_background_with_progress(
            self.tr_key("act_backup_create"),
            _work,
            _done,
            on_cancelled=lambda: self.show_toast(self.tr_key("backup_cancelled"), kind="info"),
            on_failed=_failed,
        )

    def _show_automation_settings(self) -> None:
        """Bring the controls of the Automation tab in line with the settings."""
        self._rebuild_app_cursor_controls()
        # First, so that the handlers of the other controls see the right triggers.
        active_triggers = set(sanitize_triggers(self.settings.get("shuffle_triggers")))
        for tid, chk in self.trigger_checks.items():
            chk.blockSignals(True)
            chk.setChecked(tid in active_triggers)
            chk.blockSignals(False)
        for spin, key in (
            (self.interval, "interval_seconds"),
            (self.clicks_per_shuffle, "clicks_per_shuffle"),
            (self.idle_minutes_spin, "idle_minutes"),
            (self.per_role_percent_spin, "per_role_random_percent"),
            (self.auto_cooldown_spin, "auto_cooldown_seconds"),
        ):
            spin.setValue(int(self.settings.get(key, default_settings()[key])))
        self._show_schedule_times()
        self.per_role_avoid_check.setChecked(bool(self.settings.get("per_role_avoid_last", True)))
        self.reset_on_manual_check.setChecked(bool(self.settings.get("reset_timer_on_manual", True)))
        idx = self.pool_mode_combo.findData(self.settings.get("random_pool_mode", "selected"))
        if idx >= 0:
            self.pool_mode_combo.setCurrentIndex(idx)

    def _apply_restored_settings_to_ui(self) -> None:
        """Push restored settings into widgets that were built once at startup."""
        if hasattr(self, "size"):
            self.size.setValue(max(16, min(64, int(self.settings.get("size", 24) or 24))))
        if hasattr(self, "instant_size_chk"):
            self.instant_size_chk.setChecked(bool(self.settings.get("instant_size_apply", True)))
        self._show_automation_settings()
        if hasattr(self, "close_behavior_combo"):
            idx = self.close_behavior_combo.findData(
                self.settings.get("close_behavior", "auto")
            )
            if idx >= 0:
                self.close_behavior_combo.setCurrentIndex(idx)
        self._use_hotkey()
        self.gnome_accel.set_shortcut(readable_shortcut(self.settings.get("gnome_shortcut", "<Primary><Alt>r")))
        if hasattr(self, "lang_combo"):
            idx = self.lang_combo.findData(self.settings.get("language", "auto"))
            if idx >= 0:
                self.lang_combo.setCurrentIndex(idx)
                set_default_language(self.settings.get("language", "auto"))
                self.i18n.set_language(self.settings.get("language", "auto"))
        appearance = dep("sanitize_appearance")(self.settings.get("appearance", "dark"))
        self._apply_appearance(appearance, save=False)
        self._update_appearance_buttons(appearance)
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
        chosen, _filter = dep("QFileDialog").getOpenFileName(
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
            dep("QMessageBox").critical(self, self.tr_key("backup_error_title"), str(exc))
            return
        theme_count = len(manifest.get("themes") or [])
        answer = dep("QMessageBox").question(
            self,
            self.tr_key("backup_restore_confirm_title"),
            self.tr_key(
                "backup_restore_confirm_body",
                themes=theme_count,
                size=self.size.value(),
            ),
        )
        if answer != dep("QMessageBox").StandardButton.Yes:
            return
        settings_snapshot = dict(self.settings)
        active_theme = self.current_id
        restoring_label = self.tr_key("import_progress_restoring")

        def _work(progress):
            def step(percent: int, _theme: str = "") -> None:
                progress(percent, restoring_label)

            # Safety copy of the current setup, taken off the GUI thread.
            step(5)
            try:
                safety_zip = (
                    CONFIG_DIR
                    / "backups"
                    / f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}.zip"
                )
                create_backup(
                    dep("USER_THEMES"),
                    settings_snapshot,
                    safety_zip,
                    active_theme=active_theme,
                    app_version=APP_VERSION,
                    progress=lambda percent, _theme: step(percent // 2),
                )
            except (OSError, ValueError):
                pass
            step(50)
            return restore_backup(
                archive_path,
                dep("USER_THEMES"),
                progress=lambda percent, _theme: step(50 + percent // 2),
            )

        def _done(result) -> None:
            restored = result.get("restored_themes") or []
            # Only the portable preferences in the archive are taken over.
            # History, cursor mappings and first-run flags belong to this machine.
            merge_restored_settings(self.settings, manifest.get("settings") or {})
            self._add_to_pool(restored)
            self.save_settings()
            if restored:
                body = self.tr_key("backup_restored", themes=len(restored))
            else:
                body = self.tr_key("backup_restore_no_themes")
            dep("QMessageBox").information(self, self.tr_key("act_backup_restore"), body)
            self._apply_restored_settings_to_ui()
            self._on_triggers_changed()
            self._sync_system_toggles()
            # Not restore_schedule(): taking over from the agent is not a fresh launch.
            self._arm_timer()
            self._tick_countdown()
            self.refresh(blocking=True)

        def _failed(message: str) -> None:
            dep("QMessageBox").critical(self, self.tr_key("backup_error_title"), message)

        self._run_background_with_progress(
            self.tr_key("act_backup_restore"),
            _work,
            _done,
            on_cancelled=lambda: self.show_toast(self.tr_key("backup_cancelled"), kind="info"),
            on_failed=_failed,
        )

    # --- Update checker (Windows installer / Linux AppImage) ---------------
    def check_for_updates(self, *, manual: bool = True) -> None:
        """Check GitHub Releases without blocking the interface.

        Windows offers the verified installer, Linux the new AppImage or the
        release page; a Flatpak build never checks (Flathub ships updates).
        """
        if not dep("update_checks_supported")():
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
                dep("QMessageBox").information(
                    self, self.tr_key("update_dialog_title"), self.tr_key("update_up_to_date")
                )
            return

        self._pending_update = release
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(
                self.tr_key("update_available_status", version=release["version"])
            )
        if self.isVisible():
            self._show_update_available(release)
        elif self.tray is not None and self.tray.isVisible():
            self._keep_resident = True  # the notification needs this process
            # Windows installs from the notification; Linux opens the dialog
            # with the AppImage download and the release page.
            body_key = (
                "update_notification_body"
                if dep("sys").platform == "win32"
                else "update_notification_body_appimage"
            )
            self.tray.showMessage(
                self.tr_key("update_notification_title"),
                self.tr_key(body_key, version=release["version"]),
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
            dep("QMessageBox").warning(
                self,
                self.tr_key("update_dialog_title"),
                self.tr_key("update_check_failed_detail", error=error),
            )

    def _show_update_available(self, release: dict) -> None:
        # Windows installs the verified .exe; Linux downloads the new
        # AppImage or opens the release page — never a Windows installer.
        if dep("sys").platform == "win32":
            self._show_windows_update_dialog(release)
        else:
            self._show_appimage_update_dialog(release)

    def _show_windows_update_dialog(self, release: dict) -> None:
        message_box = dep("QMessageBox")
        dialog = message_box(self)
        dialog.setIcon(message_box.Icon.Information)
        dialog.setWindowTitle(self.tr_key("update_dialog_title"))
        dialog.setText(self.tr_key("update_available_body", version=release["version"]))
        installer_asset = release.get("installer_asset")
        if installer_asset:
            update_now = dialog.addButton(
                self.tr_key("update_install_now"), message_box.ButtonRole.AcceptRole
            )
        else:
            update_now = None
        dialog.addButton(self.tr_key("update_later"), message_box.ButtonRole.RejectRole)
        if not installer_asset:
            dialog.setInformativeText(self.tr_key("update_installer_unavailable"))
        dialog.exec()
        if update_now is not None and dialog.clickedButton() is update_now:
            self._download_and_install_update(release)

    def _show_appimage_update_dialog(self, release: dict) -> None:
        """Offer the new AppImage download or the GitHub release page."""
        message_box = dep("QMessageBox")
        dialog = message_box(self)
        dialog.setIcon(message_box.Icon.Information)
        dialog.setWindowTitle(self.tr_key("update_dialog_title"))
        dialog.setText(
            self.tr_key("update_available_body_appimage", version=release["version"])
        )
        appimage_asset = release.get("appimage_asset")
        download_btn = None
        if appimage_asset:
            download_btn = dialog.addButton(
                self.tr_key("update_download_appimage"),
                message_box.ButtonRole.AcceptRole,
            )
        open_page = dialog.addButton(
            self.tr_key("update_open_releases"), message_box.ButtonRole.ActionRole
        )
        dialog.addButton(self.tr_key("update_later"), message_box.ButtonRole.RejectRole)
        if not appimage_asset:
            dialog.setInformativeText(self.tr_key("update_appimage_unavailable"))
        dialog.exec()
        clicked = dialog.clickedButton()
        if download_btn is not None and clicked is download_btn:
            self._download_appimage_update(release)
        elif clicked is open_page:
            url = str(release.get("release_url") or "")
            if url:
                QDesktopServices.openUrl(QUrl(url))

    def _offer_pending_update(self) -> None:
        if self._pending_update:
            self._show_update_available(self._pending_update)

    def _open_pending_update_from_notification(self) -> None:
        if not dep("update_checks_supported")():
            return
        release = dep("load_pending_update")(get_config_dir(), consume=True)
        if release:
            self._pending_update = release
            if hasattr(self, "update_status_lbl"):
                self.update_status_lbl.setText(
                    self.tr_key("update_available_status", version=release["version"])
                )
            self._show_update_available(release)
        else:
            self.check_for_updates(manual=True)

    def _download_and_install_update(self, release: dict) -> None:
        asset = release.get("installer_asset")
        if not asset:
            dep("QMessageBox").warning(
                self,
                self.tr_key("update_dialog_title"),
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

    def _download_appimage_update(self, release: dict) -> None:
        """Save the new AppImage to the file the user picks.

        Nothing is replaced implicitly: the running AppImage and any earlier
        download stay exactly where they are; the new file only needs to be
        run once the user wants the update.
        """
        asset = release.get("appimage_asset")
        if not asset or self._update_download_task is not None:
            return
        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
        default_dir = Path(downloads) if downloads else Path.home()
        if not default_dir.is_dir():
            default_dir = Path.home()
        destination, _filter = dep("QFileDialog").getSaveFileName(
            self,
            self.tr_key("update_dialog_title"),
            str(default_dir / str(asset.get("name") or "Cursor_Shuffle.AppImage")),
            "AppImage (*.AppImage)",
        )
        if not destination:
            return

        progress = QProgressDialog(
            self.tr_key("update_appimage_progress"), "", 0, 100, self
        )
        progress.setWindowTitle(self.tr_key("update_dialog_title"))
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        self._update_progress_dialog = progress

        task = _UpdateDownloadTask(asset, Path(destination))
        _ACTIVE_UPDATE_TASKS.add(task)
        self._update_download_task = task
        task.progress.connect(self._on_update_download_progress)
        task.succeeded.connect(self._on_appimage_download_succeeded)
        task.failed.connect(self._on_appimage_download_failed)
        task.finished.connect(lambda task=task: _release_update_check_task(task))
        task.finished.connect(lambda: self._finish_update_download(task))
        task.start()

    def _on_appimage_download_succeeded(self, path: str) -> None:
        message_box = dep("QMessageBox")
        dialog = message_box(self)
        dialog.setIcon(message_box.Icon.Information)
        dialog.setWindowTitle(self.tr_key("update_dialog_title"))
        dialog.setText(self.tr_key("update_appimage_ready", path=path))
        open_folder = dialog.addButton(
            self.tr_key("update_appimage_open_folder"),
            message_box.ButtonRole.ActionRole,
        )
        dialog.addButton(message_box.StandardButton.Ok)
        dialog.exec()
        if dialog.clickedButton() is open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def _on_appimage_download_failed(self, error: str) -> None:
        dep("QMessageBox").warning(
            self,
            self.tr_key("update_dialog_title"),
            self.tr_key("update_appimage_download_failed", error=error),
        )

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

    def _snapshot_before_update(self, target_version: str) -> bool:
        """Snapshot the theme library so the update cannot lose it.

        Returns False when the user prefers not to continue after a failed
        snapshot.  The snapshot also leaves a guard behind, which the next
        launch uses to restore anything the installer removed.
        """
        dialog = self._update_progress_dialog
        label = self.tr_key("update_backup_progress")
        if dialog is not None:
            dialog.setRange(0, 100)
            dialog.setValue(0)
            dialog.setLabelText(label)

        def _progress(percent: int, name: str) -> None:
            if dialog is None:
                return
            dialog.setValue(max(0, min(100, int(percent))))
            if name:
                dialog.setLabelText(self.tr_key("update_backup_progress_theme", name=name))
            QApplication.processEvents()

        try:
            create_update_snapshot(
                dep("USER_THEMES"),
                self.settings,
                from_version=APP_VERSION,
                to_version=target_version,
                active_theme=self.current_id or str(self.settings.get("active_theme") or ""),
                progress=_progress,
            )
        except (OSError, ValueError) as exc:
            _LOG.warning("Could not snapshot the theme library before updating", exc_info=True)
            message_box = dep("QMessageBox")
            answer = message_box.question(
                self,
                self.tr_key("update_dialog_title"),
                self.tr_key("update_backup_failed", error=str(exc)),
                message_box.StandardButton.Yes | message_box.StandardButton.No,
                message_box.StandardButton.No,
            )
            return answer == message_box.StandardButton.Yes
        if dialog is not None:
            dialog.setRange(0, 100)
            dialog.setValue(100)
        return True

    def _on_update_download_succeeded(self, installer_path: str) -> None:
        release = self._pending_update or {}
        try:
            app_executable = self._get_update_target_executable()
            if not self._snapshot_before_update(str(release.get("version") or "")):
                Path(installer_path).unlink(missing_ok=True)
                if hasattr(self, "update_status_lbl"):
                    self.update_status_lbl.setText("")
                return
            dep("launch_windows_installer")(installer_path, os.getpid(), app_executable)
        except Exception as exc:
            Path(installer_path).unlink(missing_ok=True)
            dep("QMessageBox").warning(
                self,
                self.tr_key("update_dialog_title"),
                self.tr_key("update_install_launch_failed", error=str(exc)),
            )
            return
        if hasattr(self, "update_status_lbl"):
            self.update_status_lbl.setText(self.tr_key("update_install_started"))
        QTimer.singleShot(400, self._quit_application)

    @staticmethod
    def _get_update_target_executable() -> Path:
        running_executable = Path(dep("sys").executable)
        if (
            getattr(dep("sys"), "frozen", False)
            and running_executable.name.lower() == "cursor-shuffle.exe"
        ):
            return running_executable.resolve()

        local_app_data = Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        )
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
        dep("QMessageBox").warning(
            self,
            self.tr_key("update_dialog_title"),
            self.tr_key("update_download_failed", error=error),
        )

    # --- Event filter (host resize keeps the toast pinned) ----------------------
    def eventFilter(self, watched, event) -> bool:
        if watched is self.centralWidget() and event.type() == QEvent.Type.Resize:
            if self._appearance_snapshot is not None:
                self._stop_page_fade()
            toast = getattr(getattr(self, "views", None), "toast", None)
            if toast is not None:
                toast.reposition()
        library = getattr(getattr(self, "views", None), "library", None)
        if (
            library is not None
            and watched is getattr(self, "list", None)
            and event.type() in (QEvent.Type.Resize, QEvent.Type.Move)
            # isHidden (own flag), not isVisible: the first layout pass runs
            # while the window itself is not yet shown.
            and not library.state_panel.isHidden()
        ):
            # Keep the empty-state overlay pinned to the list area after the
            # first layout pass and on window resizes.
            library.sync_state_panel_geometry()
        return super().eventFilter(watched, event)


class _ViewsNamespace:
    """Mutable holder for the view controllers built during ``build_ui``."""

    header: HeaderView
    library: LibraryView
    auto: AutoView
    customization: CustomizationView
    editor: EditorView
    about: AboutView
    statusbar: StatusBarView
    toast: ToastOverlay


__all__ = ["MainWindow"]
