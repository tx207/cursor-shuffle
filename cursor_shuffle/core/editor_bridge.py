"""Bridge to the companion ``CsEditor`` app.

The Editor tab still shows "Coming soon": the editor itself is a separate
app, not part of Cursor Shuffle. This module is the only place that knows
how to find and start it, so the tab's backend can quietly turn the editor
on when it is installed. Pure logic only (no Qt), like ``core/app_cursor.py``,
so detection can be unit-tested headlessly.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable, Sequence

EDITOR_APP_NAME = "CsEditor"
# A lower-case twin is accepted as a fallback, but the app to turn on is
# CsEditor.


def _exe_name(platform: str | None = None) -> str:
    return "CsEditor.exe" if (platform or sys.platform) == "win32" else "CsEditor"


def _fallback_exe_name(platform: str | None = None) -> str:
    return "cseditor.exe" if (platform or sys.platform) == "win32" else "cseditor"


def _is_executable(path: Path) -> bool:
    """A file that can be started: the Windows check is existence alone."""
    try:
        if sys.platform == "win32":
            return path.is_file()
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def candidate_locations(
    home: Path | None = None,
    config_dir: Path | None = None,
    *,
    platform: str | None = None,
) -> list[Path]:
    """Where a companion install is expected, most specific first."""
    home = home or Path.home()
    name = _exe_name(platform)
    if (platform or sys.platform) == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        program_files = os.environ.get("ProgramFiles") or str(home / "AppData" / "Local")
        locations: Iterable[Path] = [
            Path(local_app_data) / "Programs" / "CsEditor" / name,
            Path(local_app_data) / "CsEditor" / name,
            Path(program_files) / "CsEditor" / name,
        ]
    else:
        locations = [
            home / ".local" / "bin" / name,
            home / ".local" / "bin" / f"{name}.AppImage",
            home / ".local" / "share" / "CsEditor" / name,
            home / "CsEditor" / name,
            home / "Applications" / name,
            home / "Applications" / f"{name}.AppImage",
            # Flatpak exports its apps into these bins; snap into /snap/bin.
            home / ".local" / "share" / "flatpak" / "exports" / "bin" / name,
            Path("/var/lib/flatpak/exports/bin") / name,
            Path("/snap/bin") / name,
            home / "snap" / "bin" / name,
            Path("/usr/local/bin") / name,
            Path("/usr/bin") / name,
        ]
    if config_dir is not None:
        locations = [config_dir / "CsEditor" / name, *locations]
    return list(locations)


def find_editor(
    explicit_path: str | Path | None = None,
    *,
    home: Path | None = None,
    config_dir: Path | None = None,
    platform: str | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
    is_executable_fn: Callable[[Path], bool] = _is_executable,
) -> Path | None:
    """The first usable ``CsEditor`` install, or ``None`` when not found.

    An explicitly configured path wins, then the ``PATH`` lookup, then the
    usual install locations. Candidates that are not executable are skipped,
    so a stray text file named ``CsEditor`` never counts as installed.
    """
    if explicit_path:
        candidate = Path(explicit_path)
        if is_executable_fn(candidate):
            return candidate
    found = (
        which_fn(_exe_name(platform))
        or which_fn(_fallback_exe_name(platform))
        or which_fn(EDITOR_APP_NAME)
    )
    if found:
        candidate = Path(found)
        if is_executable_fn(candidate):
            return candidate
    for candidate in candidate_locations(home, config_dir, platform=platform):
        if is_executable_fn(candidate):
            return candidate
    return None


def launch_editor(
    editor: str | Path,
    *,
    args: Sequence[str] = (),
    popen: Callable[..., object] = subprocess.Popen,
) -> bool:
    """Start ``CsEditor`` detached from Cursor Shuffle; ``False`` on failure."""
    command = [str(editor), *args]
    try:
        if sys.platform == "win32":
            popen(command)
        else:
            popen(command, start_new_session=True)
    except OSError:
        return False
    return True
