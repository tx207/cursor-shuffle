"""Platform backend factory — selects Linux/Windows implementation at runtime."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Protocol


class PlatformBackend(Protocol):
    """Protocol defining the platform backend interface."""

    def apply_theme(self, theme_id: str, size: int) -> tuple[bool, list[str]]: ...

    def reset_to_default(self, size: int = 24) -> tuple[bool, list[str]]: ...

    def supports_desktop_cursor_preview(self) -> bool: ...

    def current_cursor_theme(self) -> dict[str, Any]: ...

    def restore_cursor_theme(self, snapshot: dict[str, Any]) -> tuple[bool, list[str]]: ...

    def session_display_info(self) -> tuple[str, str]: ...

    def detect_tray_support(self) -> tuple[bool, str]: ...

    def build_cli_command(self, args: str, entry_script: Path | None = None) -> str: ...

    def set_autostart_enabled(self, enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]: ...

    def is_autostart_enabled(self) -> bool: ...

    def ensure_autostart_functional(self) -> tuple[bool, str]: ...

    def set_desktop_launcher_installed(self, enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]: ...

    def is_desktop_launcher_installed(self) -> bool: ...

    def send_ipc_command(self, command: str, timeout_ms: int = 350) -> tuple[bool, str]: ...

    def can_listen_global_mouse_clicks(self) -> tuple[bool, str]: ...

    def idle_seconds(self) -> float | None: ...

    def idle_supported(self) -> bool: ...

    def supports_global_shortcut(self) -> bool: ...

    def set_global_shortcut(
        self, shortcut: str, entry_script: Path | None = None
    ) -> tuple[bool, str]: ...

    def remove_global_shortcut(self) -> tuple[bool, str]: ...

    def set_pack_shortcut(
        self, theme_id: str, shortcut: str, name: str = "", entry_script: Path | None = None
    ) -> tuple[bool, str]: ...

    def remove_pack_shortcut(self, theme_id: str) -> tuple[bool, str]: ...

    def foreground_app_id(self) -> str | None:
        """Stable id of the focused app (window class / executable), or None.

        Per-app cursor rules match on this value; ``None`` means the session
        cannot report a focused window (e.g. GNOME on Wayland).
        """

    def foreground_app_id_status(self) -> tuple[str | None, str]:
        """``(app_id, status)`` for the focused app, without raising.

        ``status`` is one of ``"ok"``, ``"wayland_unsupported"``,
        ``"self_window"``, ``"no_window"`` or ``"unavailable"`` (see
        ``core/app_picker.py``).  The app picker uses it to show the real
        reason — a Wayland session, its own window, or nothing focused —
        instead of a generic failure.
        """


# Runtime backend instance (set by get_backend)
_backend_instance: PlatformBackend | None = None


def get_backend() -> PlatformBackend:
    """Return the platform-appropriate backend instance (singleton)."""
    global _backend_instance
    if _backend_instance is not None:
        return _backend_instance

    if sys.platform == "win32":
        from .windows import WindowsBackend
        _backend_instance = WindowsBackend()
    else:
        from .linux import LinuxBackend
        _backend_instance = LinuxBackend()

    return _backend_instance


def reset_backend_for_testing() -> None:
    """Reset the cached backend (for tests only)."""
    global _backend_instance
    _backend_instance = None
