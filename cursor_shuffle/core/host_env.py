"""Keep bundle-only environment variables away from host programs.

A PyInstaller build (and therefore the AppImage) points ``LD_LIBRARY_PATH`` and
``QT_PLUGIN_PATH`` into its own bundle.  Host programs such as gsettings,
plasma-apply-cursortheme or xdg-open must not load from there: the
bundle was built on a different system and can be incompatible with the host.

Removing the variables from the running application is safe once Qt has
started: the dynamic loader and Qt have both cached their search paths.
"""

from __future__ import annotations

import os
import sys
from collections.abc import MutableMapping
from pathlib import Path

# Set by the AppImage's AppRun when it, not the user, chose QT_QPA_PLATFORM.
FORCED_QPA_MARKER = "CURSOR_SHUFFLE_FORCED_QPA"


def is_flatpak() -> bool:
    """Whether the app runs inside a Flatpak sandbox.

    Checked at call time so tests and packaging can flip the environment.
    Flathub delivers updates itself, so sandboxed builds must not offer the
    app's own update checker or uninstaller.
    """
    return bool(os.environ.get("FLATPAK_ID")) or Path("/.flatpak-info").is_file()


def user_dir(variable: str, default: Path) -> Path:
    """A folder set by an environment variable; empty and relative values do not count (XDG)."""
    value = os.environ.get(variable, "")
    return Path(value) if os.path.isabs(value) else default


def restore_host_environment(env: MutableMapping[str, str]) -> None:
    """Strip bundle-only variables from ``env``; a no-op outside a frozen build."""
    if sys.platform == "win32" or not getattr(sys, "frozen", False):
        return
    bundle = getattr(sys, "_MEIPASS", "")
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is not None:
        env["LD_LIBRARY_PATH"] = original
    elif bundle and env.get("LD_LIBRARY_PATH", "").startswith(bundle):
        env.pop("LD_LIBRARY_PATH")
    if bundle:
        for name in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            if env.get(name, "").startswith(bundle):
                env.pop(name)
    if env.pop(FORCED_QPA_MARKER, None):
        env.pop("QT_QPA_PLATFORM", None)


def frozen_executable() -> str:
    """A path to this build that still works after the process has exited.

    An AppImage runs from a temporary mount, so its ``sys.executable``
    disappears on exit.  ``APPIMAGE`` is only trusted when the executable
    lives in ``APPDIR``; another AppImage may have set it for its children.
    """
    appimage = os.environ.get("APPIMAGE", "")
    appdir = os.environ.get("APPDIR", "")
    if appimage and appdir:
        mounted = Path(appdir).resolve()
        if Path(sys.executable).resolve().is_relative_to(mounted):
            return appimage
    return sys.executable


def host_env() -> dict[str, str]:
    """Return a copy of the environment that is safe for a host program."""
    env = os.environ.copy()
    restore_host_environment(env)
    return env
