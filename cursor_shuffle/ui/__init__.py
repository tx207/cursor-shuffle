"""Cursor Shuffle user interface package.

The GUI is split into small modules:

* :mod:`.tokens` — palette/design tokens, dark, light & cute appearances
* :mod:`.icons` — inline SVG icon set rendered to pixmaps/icons
* :mod:`.stylesheet` — generated QSS for the whole interface
* :mod:`.widgets` — shared widgets and button feedback
* :mod:`.library_list` — theme list widget and item delegate
* :mod:`.preview` — cursor preview panel
* :mod:`.dialogs` — BLZ guide, and missing-import dialogs
* :mod:`.state` — pure state → view-state derivation
* :mod:`.views` — header, library, automation, about, status bar and toast
* :mod:`.main_window` — :class:`MainWindow`

This package ``__init__`` re-exports every collaborator that tests and the
application patch on ``cursor_shuffle.ui``; internal code resolves those
names through :func:`cursor_shuffle.ui.deps.dep` at call time.
"""

from __future__ import annotations

from .deps import (  # noqa: F401 - re-exported for patching
    GlobalMouseClickListener,
    QFileDialog,
    QMessageBox,
    USER_THEMES,
    appimage_launcher_entry,
    apply_theme,
    build_cli_command,
    build_windows_theme,
    can_listen_global_mouse_clicks,
    check_latest_release,
    current_cursor_theme,
    dep,
    detect_gnome_tray_support,
    download_release_appimage,
    download_release_installer,
    ensure_autostart_functional,
    get_system_theme_dirs,
    get_user_theme_dirs,
    is_autostart_enabled,
    is_desktop_launcher_installed,
    is_flatpak_cursor_override_enabled,
    is_flatpak_override_supported,
    is_gnome_shortcut_registered,
    is_windows,
    launch_windows_installer,
    load_pending_update,
    load_settings_file,
    parse_xcursor,
    plan_shuffle,
    register_gnome_custom_shortcut,
    remove_appimage_launcher,
    reset_to_default,
    restore_cursor_theme,
    sanitize_appearance,
    sanitize_triggers,
    sanitize_typing_cursor_delay_ms,
    save_settings_file,
    scan_themes,
    session_display_info,
    set_autostart_enabled,
    set_desktop_launcher_installed,
    set_flatpak_cursor_override,
    supports_desktop_cursor_preview,
    supports_global_shortcut,
    unregister_gnome_custom_shortcut,
    update_checks_supported,
)
from ..cursors.cursor_customization import (  # noqa: F401 - patched via ui_module
    cleanup_stale_mixed_cursor_themes,
    create_preview_cursor_theme,
    generate_custom_cursor_theme,
    generate_mixed_cursor_theme,
    remove_preview_cursor_themes,
)
from cursor_shuffle.core.archive_safe import (  # noqa: F401 - dialogs/main window use them
    export_theme_zip,
    extract_themes_safely,
    validate_internal_symlinks,
)
from .components.dialogs import (  # noqa: F401
    BLZ_DOWNLOAD_LINKS,
    BLZ_KOFI_LINK_KEYS,
    BLZ_KOFI_SHOP_URL,
    BLZ_OFFICIAL_LINK_KEYS,
    BLZ_VSTHEMES_LINK_KEYS,
    VS_THEMES_VIVIAN_URL,
    BlzGuideDialog,
    MissingCursorImportDialog,
)
from .components.library_list import ThemeItemDelegate, ThemeLibraryList  # noqa: F401
from .main_window import MainWindow  # noqa: F401
from .components.cursor_overrides import (  # noqa: F401
    CursorOverrideManager,
    ShakeCursorEnlarger,
    ShakeDetector,
    TypingCursorHider,
)
from .components.preview import CursorPreviewWidget  # noqa: F401
from .components.preview import CheckerboardCanvas  # noqa: F401
from .components.preview import (  # noqa: F401 - patched by tests / used by dialogs
    CURSOR_FRIENDLY_NAMES,
    CURSOR_FRIENDLY_TRANSLATION_KEYS,
)
from .theme.stylesheet import (  # noqa: F401
    CUTE_STYLESHEET,
    CURSOR_SHUFFLE_STYLESHEET,
    DARK_STYLESHEET,
    LIGHT_STYLESHEET,
    RETRO_STYLESHEET,
    apply_appearance,
    apply_stylesheet,
    build_stylesheet,
)
from .components.widgets import ButtonFeedbackController, SettingsComboBox, SettingsSpinBox  # noqa: F401
from ..platforms.linux import IPC_SERVER_NAME, update_ini_section  # noqa: F401

# ``sys`` is deliberately the real module; tests patch it with
# ``patch.object(ui_module, "sys", SimpleNamespace(platform="win32"))``.
import sys  # noqa: E402,F401


# Keep deps in sync with every patchable attribute defined on the package:
# ``deps.dep()`` reads ``vars(cursor_shuffle.ui)`` first, so the names above
# are the single source of truth.
__all__ = [
    "BLZ_DOWNLOAD_LINKS", "BLZ_KOFI_LINK_KEYS", "BLZ_KOFI_SHOP_URL", "BLZ_OFFICIAL_LINK_KEYS",
    "BLZ_VSTHEMES_LINK_KEYS", "BlzGuideDialog", "ButtonFeedbackController", "CursorOverrideManager",
    "CURSOR_FRIENDLY_NAMES", "CURSOR_FRIENDLY_TRANSLATION_KEYS", "CURSOR_SHUFFLE_STYLESHEET", "CheckerboardCanvas",
    "CUTE_STYLESHEET", "CursorPreviewWidget", "DARK_STYLESHEET", "GlobalMouseClickListener",
    "IPC_SERVER_NAME", "LIGHT_STYLESHEET", "MainWindow", "MissingCursorImportDialog", "RETRO_STYLESHEET",
    "QFileDialog", "QMessageBox", "SettingsComboBox", "SettingsSpinBox",
    "ThemeItemDelegate", "ThemeLibraryList", "USER_THEMES", "VS_THEMES_VIVIAN_URL",
    "appimage_launcher_entry", "apply_appearance", "apply_stylesheet", "apply_theme",
    "build_cli_command", "build_stylesheet", "build_windows_theme", "can_listen_global_mouse_clicks",
    "check_latest_release", "cleanup_stale_mixed_cursor_themes", "create_preview_cursor_theme", "current_cursor_theme",
    "dep", "detect_gnome_tray_support", "download_release_appimage", "download_release_installer",
    "ensure_autostart_functional", "export_theme_zip", "extract_themes_safely", "generate_custom_cursor_theme",
    "generate_mixed_cursor_theme", "get_system_theme_dirs", "get_user_theme_dirs", "is_autostart_enabled",
    "is_desktop_launcher_installed", "is_flatpak_cursor_override_enabled", "is_flatpak_override_supported", "is_gnome_shortcut_registered",
    "is_windows", "launch_windows_installer", "load_pending_update", "load_settings_file",
    "parse_xcursor", "plan_shuffle", "register_gnome_custom_shortcut", "remove_appimage_launcher", "remove_preview_cursor_themes",
    "reset_to_default", "restore_cursor_theme", "sanitize_appearance", "sanitize_triggers", "sanitize_typing_cursor_delay_ms", "save_settings_file",
    "scan_themes", "session_display_info", "set_autostart_enabled", "set_desktop_launcher_installed", "ShakeCursorEnlarger", "ShakeDetector", "TypingCursorHider",
    "set_flatpak_cursor_override", "supports_desktop_cursor_preview", "supports_global_shortcut",
    "sys", "unregister_gnome_custom_shortcut", "update_checks_supported", "update_ini_section", "validate_internal_symlinks",
]

