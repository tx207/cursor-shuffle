"""App picker helpers: installed-app discovery and manual-id validation.

Pure logic only (no Qt, no platform calls at import time) so the parsing,
filtering and validation can be unit-tested headlessly, mirroring
:mod:`cursor_shuffle.core.app_cursor`.  The dialog in
``ui/components/app_picker.py`` owns the widgets and the background thread;
this module owns the data.

Identifiers returned here are the same strings the per-app rules match on:
the focused app's id as reported by the platform backends
(``foreground_app_id``) — window class (``WM_CLASS``) on Linux X11/Hyprland,
executable basename without ``.exe`` on Windows.  Everything is normalized
through :func:`normalize_app_id` (trimmed, lower-cased) so ``Code.exe``,
``code`` and ``CODE`` all resolve to the ``code`` rule.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .. import APP_ID, APP_NAME, APP_SLUG
from .app_cursor import normalize_app_id

# Foreground-reporting statuses, mirroring the backend protocol's
# ``foreground_app_id_status``.  ``wayland_unsupported`` and
# ``self_window`` are the ones the picker treats specially: the first means
# "this session cannot report a focused window", the second means the report
# named Cursor Shuffle itself, and both point at the list/manual paths
# instead of an error.
FOREGROUND_OK = "ok"
FOREGROUND_WAYLAND_UNSUPPORTED = "wayland_unsupported"
FOREGROUND_SELF_WINDOW = "self_window"
FOREGROUND_NO_WINDOW = "no_window"
FOREGROUND_UNAVAILABLE = "unavailable"

# Characters that can never appear in an executable basename or a window
# class.  Path separators are handled separately (basename extraction).
_FORBIDDEN_ID_CHARS = frozenset('/\\:*?"<>|')
_MAX_APP_ID_LENGTH = 128
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PATH_SPLIT = re.compile(r"[/\\]+")


@dataclass(frozen=True)
class InstalledApp:
    """One installed application the picker can offer.

    ``display_name`` is what the user recognizes, ``app_id`` is the rule
    identifier (normalized, matching ``foreground_app_id``), and ``detail``
    is a tooltip/search aid (desktop file, shortcut or executable path).
    """

    display_name: str
    app_id: str
    detail: str = ""


def _basename(value: str) -> str:
    """Last path component of ``value`` across ``/`` and ``\\`` separators."""
    parts = [part for part in _PATH_SPLIT.split(value.strip()) if part]
    return parts[-1] if parts else ""


def validate_manual_app_id(raw: object) -> str:
    """Normalize a hand-typed app identifier, or ``""`` when unusable.

    Accepts a bare name (``code``, ``Firefox``), a quoted name, or a full
    path (only the basename is kept).  A trailing ``.exe`` is stripped
    because the Windows foreground report never includes it.  Empty,
    over-long, path-only, ``.``/``..`` and control-character inputs are
    rejected so the dialog can show a hint instead of storing a dead rule.
    """
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    if "/" in text or "\\" in text:
        text = _basename(text)
    if text.lower().endswith(".exe"):
        text = text[:-4].strip()
    if not text or text in (".", "..") or len(text) > _MAX_APP_ID_LENGTH:
        return ""
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        return ""
    if any(char in _FORBIDDEN_ID_CHARS for char in text):
        return ""
    return normalize_app_id(text)


def app_id_from_exe_path(path: object) -> str:
    """Rule identifier for a browsed ``.exe`` path (basename, no suffix)."""
    if not isinstance(path, (str, Path)):
        return ""
    return validate_manual_app_id(str(path))


def app_id_from_desktop_exec(exec_line: object) -> str:
    """Binary name from a desktop entry's ``Exec=`` line, or ``""``.

    Field codes (``%F``, ``%U``, …), leading ``env``/``VAR=value`` prefixes
    and arguments are dropped.  ``flatpak run <id>`` yields the flatpak id
    itself (the ``StartupWMClass`` path normally covers flatpaks first).
    """
    if not isinstance(exec_line, str):
        return ""
    text = exec_line.strip()
    if not text:
        return ""
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError:
        tokens = text.split()
    tokens = [token for token in tokens if token and not token.startswith("%")]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "env" or _ENV_ASSIGNMENT.match(token):
            index += 1
            continue
        break
    tokens = tokens[index:]
    if not tokens:
        return ""
    if _basename(tokens[0]).lower() == "flatpak":
        rest = [token for token in tokens[1:] if token != "run"]
        for token in rest:
            if token.startswith("-"):
                continue
            if _ENV_ASSIGNMENT.match(token):
                continue
            return normalize_app_id(token)
        return ""
    binary = _basename(tokens[0])
    if binary.endswith("%F") or binary.endswith("%U"):
        binary = binary[:-2]
    return normalize_app_id(binary)


def _desktop_bool(value: str) -> bool:
    return value.strip().lower() in ("true", "1", "yes")


def parse_desktop_entry(text: object, desktop_id: str = "") -> InstalledApp | None:
    """Parse one ``.desktop`` file's ``[Desktop Entry]`` section.

    Returns ``None`` for hidden (``NoDisplay``/``Hidden``), link entries,
    and entries with no usable identifier.  ``StartupWMClass`` wins when
    present because it is what the X11 foreground report matches on; the
    ``Exec=`` binary is the fallback.  Localized keys (``Name[vi]``) are
    ignored in favour of the plain key.
    """
    if not isinstance(text, str):
        return None
    fields: dict[str, str] = {}
    in_entry = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_entry = stripped == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if "[" in key or key in fields:
            continue
        fields[key] = value.strip()
    if _desktop_bool(fields.get("NoDisplay", "")) or _desktop_bool(fields.get("Hidden", "")):
        return None
    if fields.get("Type", "").strip().lower() == "link":
        return None
    name = fields.get("Name", "").strip()
    if not name and desktop_id:
        name = Path(desktop_id).stem
    if not name:
        return None
    wm_class = fields.get("StartupWMClass", "").strip()
    app_id = ""
    if wm_class and not any(char in _FORBIDDEN_ID_CHARS for char in wm_class):
        app_id = normalize_app_id(wm_class)
    if not app_id:
        app_id = app_id_from_desktop_exec(fields.get("Exec", ""))
    if not app_id:
        return None
    return InstalledApp(display_name=name, app_id=app_id, detail=desktop_id)


def dedupe_installed_apps(apps: Iterable[InstalledApp]) -> list[InstalledApp]:
    """Sort by display name and keep one entry per ``app_id``."""
    ordered = sorted(
        (app for app in apps if app.app_id),
        key=lambda app: (app.display_name.lower(), app.app_id),
    )
    seen: set[str] = set()
    out: list[InstalledApp] = []
    for app in ordered:
        if app.app_id in seen:
            continue
        seen.add(app.app_id)
        out.append(app)
    return out


def filter_installed_apps(
    apps: Iterable[InstalledApp], query: object
) -> list[InstalledApp]:
    """Case-insensitive substring filter over name, id and detail.

    An empty query returns every app (sorted).  The input is never mutated.
    """
    ordered = dedupe_installed_apps(apps)
    needle = query.strip().lower() if isinstance(query, str) else ""
    if not needle:
        return ordered
    return [
        app
        for app in ordered
        if needle in app.display_name.lower()
        or needle in app.app_id.lower()
        or needle in app.detail.lower()
    ]


def scan_desktop_apps(directories: Iterable[str | Path]) -> list[InstalledApp]:
    """Scan ``.desktop`` files under ``directories`` (in priority order).

    Earlier directories win for the same desktop id (the user's
    ``~/.local/share/applications`` overrides the system copy, including a
    ``NoDisplay`` override).  Missing/unreadable directories and files are
    skipped; this never raises for filesystem problems.
    """
    collected: list[InstalledApp] = []
    seen_files: set[str] = set()
    for directory in directories:
        root = Path(directory)
        try:
            entries = sorted(root.glob("*.desktop"))
        except OSError:
            continue
        for entry in entries:
            if entry.name in seen_files:
                continue
            seen_files.add(entry.name)
            try:
                text = entry.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            app = parse_desktop_entry(text, desktop_id=entry.name)
            if app is not None:
                collected.append(app)
    return dedupe_installed_apps(collected)


def default_desktop_dirs(
    *, home: str | Path | None = None, environ: Mapping[str, str] | None = None
) -> list[Path]:
    """User then system application directories, honouring XDG variables."""
    env = os.environ if environ is None else environ
    if home is not None:
        home_path = Path(home)
    elif env.get("HOME"):
        home_path = Path(env["HOME"])
    else:
        home_path = Path.home()
    data_home = env.get("XDG_DATA_HOME", "").strip()
    user_dir = Path(data_home) / "applications" if data_home else home_path / ".local" / "share" / "applications"
    data_dirs = env.get("XDG_DATA_DIRS", "").strip()
    if data_dirs:
        system_dirs = [
            Path(part) / "applications" for part in data_dirs.split(":") if part.strip()
        ]
    else:
        system_dirs = [Path("/usr/share/applications")]
    return [user_dir, *system_dirs]


def _exe_path_from_candidate(candidate: str) -> str:
    """First ``.exe`` path inside a registry value, or ``""``.

    Handles ``DisplayIcon`` (``path,0``), quoted uninstall strings with
    arguments, and bare paths.  Directory-only values yield ``""``.
    """
    text = candidate.strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 0:
            text = text[1:end]
    else:
        text = text.split(",", 1)[0].strip()
        # Unquoted uninstall strings: the executable is the first token.
        if " " in text and not text.lower().endswith(".exe"):
            text = text.split()[0]
    text = text.strip().strip('"').strip()
    return text if text.lower().endswith(".exe") else ""


def windows_app_from_uninstall_values(
    display_name: object,
    display_icon: object = "",
    install_location: object = "",
    uninstall_string: object = "",
) -> InstalledApp | None:
    """Build an :class:`InstalledApp` from one Uninstall registry entry.

    The identifier is the executable basename (no ``.exe``), matching the
    Windows foreground report.  ``DisplayIcon`` is the most reliable field
    (it usually points at the app executable); ``UninstallString`` points at
    the uninstaller (``unins000.exe``, ``msiexec.exe``, …) and is only
    trusted when it names an installer-looking binary, so real apps never
    resolve to ``unins000``.  Entries with no discoverable executable are
    skipped — a display name alone cannot become a working rule.
    """
    name = display_name.strip() if isinstance(display_name, str) else ""
    if not name:
        return None
    icon_exe = _exe_path_from_candidate(display_icon) if isinstance(display_icon, str) else ""
    if icon_exe:
        app_id = app_id_from_exe_path(icon_exe)
        if app_id:
            return InstalledApp(display_name=name, app_id=app_id, detail=icon_exe)
    location_exe = _exe_path_from_candidate(install_location) if isinstance(install_location, str) else ""
    if location_exe:
        app_id = app_id_from_exe_path(location_exe)
        if app_id:
            return InstalledApp(display_name=name, app_id=app_id, detail=location_exe)
    uninstall_exe = _exe_path_from_candidate(uninstall_string) if isinstance(uninstall_string, str) else ""
    if uninstall_exe and not _is_installer_exe(uninstall_exe):
        app_id = app_id_from_exe_path(uninstall_exe)
        if app_id:
            return InstalledApp(display_name=name, app_id=app_id, detail=uninstall_exe)
    return None


_INSTALLER_EXE_PATTERN = re.compile(
    r"^(unins|uninstall|msiexec|setup|install|installer|wix|msi)", re.IGNORECASE
)


def _is_installer_exe(exe_path: str) -> bool:
    """True when the executable is an uninstaller bundle, not the app itself."""
    return bool(_INSTALLER_EXE_PATTERN.match(_basename(exe_path)[:-4].lower()))


def _windows_lnk_targets(paths: list[Path]) -> dict[Path, str]:
    """Resolve Start Menu ``.lnk`` targets via PowerShell (Windows only).

    Best-effort: any failure (no PowerShell, timeout, parse error) yields
    an empty mapping and callers fall back to the shortcut filename.  One
    PowerShell invocation resolves every shortcut so the scan stays fast.
    """
    if sys.platform != "win32" or not paths:
        return {}
    import subprocess

    script = (
        "$shell = New-Object -ComObject WScript.Shell; "
        "foreach ($p in $env:CURSOR_SHUFFLE_LNK_PATHS -split [Environment]::NewLine) {"
        " if ($p) { try { $sc = $shell.CreateShortcut($p); Write-Output ($p + \"`t\" + $sc.TargetPath) } catch {} } }"
    )
    env = dict(os.environ)
    env["CURSOR_SHUFFLE_LNK_PATHS"] = "\n".join(str(path) for path in paths)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    targets: dict[Path, str] = {}
    for line in proc.stdout.splitlines():
        source, _, target = line.partition("\t")
        if source and target:
            targets[Path(source)] = target
    return targets


def scan_windows_installed_apps(
    *,
    registry_reader=None,
    start_menu_dirs: Iterable[str | Path] | None = None,
    lnk_resolver=None,
) -> list[InstalledApp]:
    """Installed apps on Windows: Uninstall registry + Start Menu shortcuts.

    No admin rights are needed (``HKCU``/``HKLM`` reads and shortcut
    enumeration only).  ``registry_reader``/``lnk_resolver`` are test seams;
    in production the registry is read with ``winreg`` and shortcuts are
    resolved with PowerShell.  On non-Windows hosts without a reader this
    returns ``[]`` instead of raising.
    """
    collected: list[InstalledApp] = []
    if registry_reader is not None:
        collected.extend(registry_reader())
    elif sys.platform == "win32":
        collected.extend(_read_windows_uninstall_registry())
    else:
        return []

    if start_menu_dirs is None:
        start_menu_dirs = _default_start_menu_dirs()
    shortcuts: list[Path] = []
    for directory in start_menu_dirs:
        root = Path(directory)
        try:
            shortcuts.extend(sorted(root.rglob("*.lnk")))
        except OSError:
            continue
    if shortcuts:
        resolver = lnk_resolver if lnk_resolver is not None else _windows_lnk_targets
        try:
            targets = resolver(shortcuts) or {}
        except Exception:
            targets = {}
        seen = {app.app_id for app in collected}
        for shortcut in shortcuts:
            target = targets.get(shortcut, "")
            app_id = app_id_from_exe_path(target) if target else ""
            if not app_id:
                app_id = validate_manual_app_id(shortcut.stem)
            if not app_id or app_id in seen:
                continue
            seen.add(app_id)
            collected.append(
                InstalledApp(
                    display_name=shortcut.stem,
                    app_id=app_id,
                    detail=target or str(shortcut),
                )
            )
    return dedupe_installed_apps(collected)


def _read_windows_uninstall_registry() -> list[InstalledApp]:
    """Read ``HKCU``/``HKLM`` Uninstall keys (Windows only, best-effort)."""
    import winreg

    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
    ]
    apps: list[InstalledApp] = []
    for hive, key_path in roots:
        try:
            with winreg.OpenKey(hive, key_path) as key:
                index = 0
                while True:
                    try:
                        subkey_name = winreg.EnumKey(key, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(key, subkey_name) as subkey:
                            values = {}
                            for value_name in ("DisplayName", "DisplayIcon", "InstallLocation", "UninstallString"):
                                try:
                                    values[value_name] = winreg.QueryValueEx(subkey, value_name)[0]
                                except OSError:
                                    values[value_name] = ""
                    except OSError:
                        continue
                    app = windows_app_from_uninstall_values(
                        values.get("DisplayName", ""),
                        values.get("DisplayIcon", ""),
                        values.get("InstallLocation", ""),
                        values.get("UninstallString", ""),
                    )
                    if app is not None:
                        apps.append(app)
        except OSError:
            continue
    return apps


def _default_start_menu_dirs() -> list[Path]:
    dirs: list[Path] = []
    app_data = os.environ.get("APPDATA", "").strip()
    program_data = os.environ.get("PROGRAMDATA", "").strip()
    if app_data:
        dirs.append(Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if program_data:
        dirs.append(Path(program_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return dirs


def load_installed_apps() -> list[InstalledApp]:
    """Platform dispatcher used by the dialog's background loader."""
    if sys.platform == "win32":
        return scan_windows_installed_apps()
    return scan_desktop_apps(default_desktop_dirs())


def session_is_wayland(env: Mapping[str, str] | None = None) -> bool:
    """Whether this process runs on a Wayland session.

    ``DISPLAY`` is *not* part of the test: GNOME and KDE export it on Wayland
    too (that is XWayland), so checking it alone makes a Wayland session look
    like X11.  ``WAYLAND_DISPLAY`` and ``XDG_SESSION_TYPE`` are the reliable
    signals; ``QT_QPA_PLATFORM`` covers launches that force the Qt Wayland
    backend (GNOME's application launcher, the AppImage runner).
    """
    values = os.environ if env is None else env
    if str(values.get("WAYLAND_DISPLAY", "")).strip():
        return True
    if str(values.get("XDG_SESSION_TYPE", "")).strip().lower() == "wayland":
        return True
    return str(values.get("QT_QPA_PLATFORM", "")).strip().lower().startswith("wayland")


def self_app_ids() -> frozenset[str]:
    """Identifiers that name Cursor Shuffle's own windows.

    The backends reject the picker's own window by comparing the focused
    window's pid with :func:`os.getpid`; this list is the fallback for windows
    that publish no pid, and it covers the window class Qt derives from
    ``APP_NAME``/``APP_ID``/the executable name.
    """
    ids = {APP_SLUG, APP_ID, "cursor_shuffle", "cursorshuffle", normalize_app_id(APP_NAME)}
    executable = _basename(sys.executable).lower()
    if executable.endswith(".exe"):
        ids.add(executable[:-4])
    elif executable and "python" not in executable:
        # Frozen builds (PyInstaller/AppImage) run as the app binary itself;
        # a source checkout runs as "python3", which must not be listed here
        # or an unrelated Python app could never be picked.
        ids.add(executable)
    return frozenset(ids)


def is_self_app_id(app_id: object) -> bool:
    """Whether ``app_id`` identifies Cursor Shuffle rather than a target app."""
    normalized = normalize_app_id(app_id)
    return bool(normalized) and normalized in self_app_ids()


def classify_foreground_failure(
    *, is_wayland: bool, has_display: bool, is_hyprland: bool = False
) -> str:
    """Status for a ``None`` foreground report (pure, unit-testable).

    Hyprland (Wayland with ``hyprctl``) and X11 sessions that simply have
    no focused window report ``no_window``.  Any other Wayland session reports
    ``wayland_unsupported`` — even when ``DISPLAY`` is set, because XWayland
    cannot see native Wayland windows and ``XGetInputFocus`` either returns
    nothing or a stale XWayland window, so "no window" would be a lie.  A
    headless session without any display reports ``unavailable``.
    """
    if is_hyprland:
        return FOREGROUND_NO_WINDOW
    if is_wayland:
        return FOREGROUND_WAYLAND_UNSUPPORTED
    if not has_display:
        return FOREGROUND_UNAVAILABLE
    return FOREGROUND_NO_WINDOW


__all__ = [
    "FOREGROUND_NO_WINDOW",
    "FOREGROUND_OK",
    "FOREGROUND_SELF_WINDOW",
    "FOREGROUND_UNAVAILABLE",
    "FOREGROUND_WAYLAND_UNSUPPORTED",
    "InstalledApp",
    "app_id_from_desktop_exec",
    "app_id_from_exe_path",
    "classify_foreground_failure",
    "dedupe_installed_apps",
    "default_desktop_dirs",
    "filter_installed_apps",
    "is_self_app_id",
    "load_installed_apps",
    "parse_desktop_entry",
    "scan_desktop_apps",
    "scan_windows_installed_apps",
    "self_app_ids",
    "session_is_wayland",
    "validate_manual_app_id",
    "windows_app_from_uninstall_values",
]
