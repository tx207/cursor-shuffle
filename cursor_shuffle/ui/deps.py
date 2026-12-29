"""Indirection for patchable collaborators of the UI package.

Tests (and a couple of older call sites) monkeypatch names on
``cursor_shuffle.ui`` — e.g. ``patch("cursor_shuffle.ui.apply_theme")`` or
``patch.object(ui_module, "sys", SimpleNamespace(platform="win32"))``.  The
package ``__init__`` re-exports these names, and every call inside the UI
package goes through :func:`dep` so replacing the attribute on the package
takes effect at call time.
"""

from __future__ import annotations

import sys as _sys
from typing import Any

from PySide6.QtWidgets import QFileDialog, QMessageBox

from cursor_shuffle.core.archive_safe import export_theme_zip, extract_themes_safely, validate_internal_symlinks
from ..platforms.linux import (
    appimage_launcher_entry,
    apply_theme,
    build_cli_command,
    can_listen_global_mouse_clicks,
    current_cursor_theme,
    detect_gnome_tray_support,
    ensure_autostart_functional,
    is_autostart_enabled,
    is_desktop_launcher_installed,
    is_flatpak_cursor_override_enabled,
    is_flatpak_override_supported,
    is_gnome_shortcut_registered,
    register_gnome_custom_shortcut,
    remove_appimage_launcher,
    reset_to_default,
    restore_cursor_theme,
    session_display_info,
    set_autostart_enabled,
    set_desktop_launcher_installed,
    set_flatpak_cursor_override,
    supports_desktop_cursor_preview,
    supports_global_shortcut,
    unregister_gnome_custom_shortcut,
)
if _sys.platform == "win32":
    from ..platforms.windows import GlobalMouseClickListener
else:
    from ..platforms.linux import GlobalMouseClickListener
from ..cursors.cursor_customization import (
    cleanup_stale_mixed_cursor_themes,
    create_preview_cursor_theme,
    generate_custom_cursor_theme,
    generate_mixed_cursor_theme,
    remove_preview_cursor_themes,
)
from cursor_shuffle.core.randomizer import (
    load_settings_file,
    plan_shuffle,
    sanitize_appearance,
    sanitize_triggers,
    sanitize_typing_cursor_delay_ms,
    save_settings_file,
)
from ..services.update_checker import (
    check_latest_release,
    download_release_appimage,
    download_release_installer,
    launch_windows_installer,
    load_pending_update,
    update_checks_supported,
)
from cursor_engines.windows_pack import build_windows_theme
from .components.widgets import make_section_title
from ..cursors.xcursor import (
    IS_FLATPAK,
    USER_THEMES,
    get_system_theme_dirs,
    get_user_theme_dirs,
    parse_xcursor,
    scan_themes,
)

__all__ = [
    "GlobalMouseClickListener",
    "IS_FLATPAK",
    "QFileDialog",
    "QMessageBox",
    "USER_THEMES",
    "appimage_launcher_entry",
    "apply_theme",
    "build_cli_command",
    "build_windows_theme",
    "can_listen_global_mouse_clicks",
    "check_latest_release",
    "cleanup_stale_mixed_cursor_themes",
    "create_preview_cursor_theme",
    "current_cursor_theme",
    "dep",
    "detect_gnome_tray_support",
    "download_release_appimage",
    "download_release_installer",
    "ensure_autostart_functional",
    "export_theme_zip",
    "extract_themes_safely",
    "generate_custom_cursor_theme",
    "generate_mixed_cursor_theme",
    "get_system_theme_dirs",
    "get_user_theme_dirs",
    "is_autostart_enabled",
    "is_desktop_launcher_installed",
    "is_flatpak_cursor_override_enabled",
    "is_flatpak_override_supported",
    "is_gnome_shortcut_registered",
    "is_windows",
    "launch_windows_installer",
    "load_pending_update",
    "load_settings_file",
    "make_section_title",
    "parse_xcursor",
    "plan_shuffle",
    "register_gnome_custom_shortcut",
    "remove_appimage_launcher",
    "remove_preview_cursor_themes",
    "reset_to_default",
    "restore_cursor_theme",
    "sanitize_appearance",
    "sanitize_triggers",
    "sanitize_typing_cursor_delay_ms",
    "save_settings_file",
    "scan_themes",
    "session_display_info",
    "set_autostart_enabled",
    "set_desktop_launcher_installed",
    "set_flatpak_cursor_override",
    "supports_desktop_cursor_preview",
    "supports_global_shortcut",
    "sys_module",
    "unregister_gnome_custom_shortcut",
    "update_checks_supported",
    "validate_internal_symlinks",
]

# Fallback resolution: the imported collaborators above are the canonical
# objects, used when the package attribute is absent or was deleted by a
# ``patch.dict`` teardown.  ``sys`` is exposed under its public name.
_DEFAULTS: dict[str, Any] = {
    name: globals()[name]
    for name in __all__
    if name in globals()
}
_DEFAULTS.setdefault("sys", _sys)


_PACKAGE = "cursor_shuffle.ui"


def dep(name: str) -> Any:
    """Resolve ``name`` through the ``cursor_shuffle.ui`` namespace at call time."""
    package = _sys.modules.get(_PACKAGE)
    if package is not None and name in vars(package):
        return vars(package)[name]
    return _DEFAULTS[name]


def sys_module() -> Any:
    """Return the ``sys`` object currently exposed as ``cursor_shuffle.ui.sys``."""
    return dep("sys")


def is_windows() -> bool:
    platform = getattr(sys_module(), "platform", _sys.platform)
    return platform == "win32"
