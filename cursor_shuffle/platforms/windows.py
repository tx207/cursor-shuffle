"""Windows platform backend for Cursor Shuffle.

Implements cursor theme management via Windows Registry, global hotkeys,
system tray, autostart, and idle detection using Win32 APIs.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import getpass
import os
import re
import shlex
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

try:
    import winreg
except ImportError:  # Allows parser/unit tests on non-Windows hosts.
    winreg = None  # type: ignore[assignment]

from .. import APP_ID, APP_NAME
from cursor_shuffle.core.i18n import tr
from ..core.ipc import ipc_server_name_for_user
from ..core.ipc import send_ipc_command as _send_ipc_command
from .factory import PlatformBackend
from cursor_shuffle.core.randomizer import CANONICAL_ROLES


# ---------------------------------------------------------------------------
# Win32 Constants & Structures
# ---------------------------------------------------------------------------

# Registry paths
CURSOR_REGISTRY_KEY = r"Control Panel\Cursors"
# Subkey of the above listing the user's saved schemes; ours is named APP_NAME.
SCHEMES_SUBKEY = "Schemes"
# "Scheme Source" of a scheme saved by the user (0 is Windows Default, 2 a system one).
SCHEME_SOURCE_USER = 1
USER_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

# Virtual-key codes for the accelerators the app documents.
VK_CODES: dict[str, int] = {
    **{chr(code).lower(): code for code in range(0x41, 0x5B)},   # A-Z
    **{str(digit): 0x30 + digit for digit in range(10)},          # 0-9
    **{f"f{index}": 0x6F + index for index in range(1, 13)},      # F1-F12
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "insert": 0x2D, "delete": 0x2E,
}

# SystemParametersInfo.  SPI_SETCURSORS reloads the cursor files, but Windows
# caches the pointer magnification separately; SPI_SETCURSORSIZE is the call
# used by the Settings app to apply CursorBaseSize to the running session.
SPI_SETCURSORS = 0x0057
SPI_SETCURSORSIZE = 0x2029
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
CURSOR_BASE_SIZE = "CursorBaseSize"

# Hotkey modifiers
MOD_CONTROL = 0x0002
MOD_ALT = 0x0001
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

# Idle detection
class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


# ---------------------------------------------------------------------------
# Windows Registry cursor key mapping
# ---------------------------------------------------------------------------

# Windows Registry cursor value names -> Canonical Xcursor role.  The order is
# the one Windows uses in a saved scheme's comma-separated list.
WIN_CURSOR_MAP: dict[str, str] = {
    "Arrow": "default",
    "Help": "help",
    "AppStarting": "progress",
    "Wait": "wait",
    "Crosshair": "crosshair",
    "IBeam": "text",
    "NWPen": "pencil",
    "No": "not-allowed",
    "SizeNS": "size_ver",
    "SizeWE": "size_hor",
    "SizeNWSE": "size_fdiag",
    "SizeNESW": "size_bdiag",
    "SizeAll": "fleur",
    "UpArrow": "up-arrow",
    "Hand": "pointer",
    "Pin": "pin",
    "Person": "person",
}


# Reverse map for applying
CANONICAL_TO_WIN: dict[str, str] = {v: k for k, v in WIN_CURSOR_MAP.items()}


# ---------------------------------------------------------------------------
# Foreground window probe
# ---------------------------------------------------------------------------

def _win32_foreground_window() -> tuple[str | None, int | None, bool]:
    """``(app_id, pid, is_self)`` for the foreground window.

    ``app_id`` is the owning executable's name without ``.exe`` (window class
    as a fallback), ``pid`` the owning process, and ``is_self`` whether that
    process is this one.  ``(None, None, False)`` when there is no foreground
    window or Win32 cannot answer.
    """
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None, None, False
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        owner = int(pid.value) or None
        app_id: str | None = None
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED
        if handle:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.wintypes.DWORD(len(buf))
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    name = Path(buf.value).name
                    if name:
                        app_id = name[:-4].lower() if name.lower().endswith(".exe") else name.lower()
            finally:
                kernel32.CloseHandle(handle)
        if app_id is None:
            cls = ctypes.create_unicode_buffer(256)
            if user32.GetClassNameW(hwnd, cls, len(cls)):
                app_id = cls.value.strip().lower() or None
        return app_id, owner, owner is not None and owner == os.getpid()
    except Exception:
        return None, None, False


# ---------------------------------------------------------------------------
# Windows Backend Implementation
# ---------------------------------------------------------------------------

class WindowsBackend(PlatformBackend):
    """Windows platform backend using Registry and Win32 APIs."""

    # Class attribute for IPC (matches Linux backend)
    IPC_SERVER_NAME = ipc_server_name_for_user(getpass.getuser())

    def __init__(self) -> None:
        self._theme_dir = self._get_theme_dir()
        self._theme_dir.mkdir(parents=True, exist_ok=True)

    # -----------------------------------------------------------------------
    # Paths & Theme Storage
    # -----------------------------------------------------------------------

    def _get_theme_dir(self) -> Path:
        """Return the directory where cursor themes are stored (%LOCALAPPDATA%)."""
        localappdata = os.environ.get("LOCALAPPDATA")
        if not localappdata:
            localappdata = str(Path.home() / "AppData" / "Local")
        return Path(localappdata) / "cursor-shuffle" / "themes"

    def _get_theme_path(self, theme_id: str) -> Path:
        """Get the path to a theme's cursor files."""
        return self._theme_dir / theme_id

    # -----------------------------------------------------------------------
    # Theme Application (Registry)
    # -----------------------------------------------------------------------

    def apply_theme(self, theme_id: str, size: int) -> tuple[bool, list[str]]:
        """Apply native CUR/ANI files from the shared theme layout via HKCU."""
        errors: list[str] = []
        if winreg is None:
            return False, ["Windows Registry is unavailable on this platform"]
        theme_path = self._get_theme_path(theme_id)
        if theme_path.is_symlink() or not theme_path.is_dir():
            return False, [tr("err_theme_not_found", name=theme_path)]

        # Imported themes live in cursors/ and may mix .cur and .ani files.
        # Use the same inheritance/alias resolver as scan and preview.
        from ..cursors.xcursor import find_cursor_file

        resolved: dict[str, Path] = {}
        for role in CANONICAL_TO_WIN:
            cursor = find_cursor_file(theme_path, role)
            if cursor is not None and cursor.suffix.lower() in (".cur", ".ani"):
                resolved[role] = cursor.resolve()
        default_cursor = resolved.get("default") or next(iter(resolved.values()), None)
        if default_cursor is None:
            return False, [tr("err_win_no_cursor_files", name=theme_id)]

        values: dict[str, str] = {}
        for win_name, role in WIN_CURSOR_MAP.items():
            # A theme without its own Pin/Person keeps Windows' ones (empty
            # value); the arrow would hide which of the two is meant.
            fallback = default_cursor if role in CANONICAL_ROLES else ""
            values[win_name] = str(resolved.get(role, fallback))

        try:
            # Save the scheme first so the selection below names one that exists.
            with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER, f"{CURSOR_REGISTRY_KEY}\\{SCHEMES_SUBKEY}"
            ) as key:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, ",".join(values.values()))
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CURSOR_REGISTRY_KEY) as key:
                for win_name, value in values.items():
                    winreg.SetValueEx(key, win_name, 0, winreg.REG_SZ, value)
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, APP_NAME)
                winreg.SetValueEx(key, "Scheme Source", 0, winreg.REG_DWORD, SCHEME_SOURCE_USER)
                # The native CUR/ANI files are scaled by Windows.  Writing
                # only the cursor paths leaves the pointer at its old size.
                winreg.SetValueEx(
                    key, CURSOR_BASE_SIZE, 0, winreg.REG_DWORD, int(size)
                )
        except OSError as exc:
            return False, [tr("err_win_registry", error=exc)]

        try:
            self._refresh_cursors(size)
        except (OSError, AttributeError) as exc:
            return False, [tr("err_win_cursor_refresh", error=exc)]
        return True, errors

    def reset_to_default(self, size: int = 24) -> tuple[bool, list[str]]:
        """Remove only the cursor scheme written by ``apply_theme``.

        ``CursorBaseSize`` is a user preference, not part of the saved scheme.
        In particular, do not delete it here or replace it with the app's
        default size: reset must not silently change the pointer magnification.
        The ``size`` argument remains in the shared backend signature for the
        other platforms.
        """
        if winreg is None:
            return False, ["Windows Registry is unavailable on this platform"]
        errors: list[str] = []
        try:
            # OpenKey() grants read access only unless asked for more.
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, CURSOR_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                for value_name in (
                    *CANONICAL_TO_WIN.values(),
                    "",
                    "Scheme Source",
                ):
                    try:
                        winreg.DeleteValue(key, value_name)
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        errors.append(tr("err_win_registry", error=f"{value_name or '(default)'}: {exc}"))
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(tr("err_win_registry", error=exc))
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                f"{CURSOR_REGISTRY_KEY}\\{SCHEMES_SUBKEY}",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.DeleteValue(key, APP_NAME)
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(tr("err_win_registry", error=exc))
        try:
            # Reload the scheme without changing CursorBaseSize.  The size was
            # applied by apply_theme's SPI_SETCURSORSIZE call; resetting the
            # scheme must not reset the user's magnification as a side effect.
            self._refresh_cursors()
        except (OSError, AttributeError) as exc:
            errors.append(tr("err_win_cursor_refresh", error=exc))
        return not errors, errors

    def _refresh_cursors(self, size: int | None = None) -> None:
        """Reload cursor files and, when requested, apply their pixel size.

        ``SPI_SETCURSORS`` only reloads the scheme.  Windows keeps the pointer
        magnification in its session cache, so ``SPI_SETCURSORSIZE`` must also
        be called with the pixel value in ``pvParam``.  Failures are deliberately
        returned to the caller: silently ignoring them made a registry write
        look successful while the visible pointer never changed.
        """
        user32 = ctypes.windll.user32
        user32.SystemParametersInfoW.argtypes = [
            ctypes.wintypes.UINT,
            ctypes.wintypes.UINT,
            ctypes.wintypes.LPVOID,
            ctypes.wintypes.UINT,
        ]
        user32.SystemParametersInfoW.restype = ctypes.wintypes.BOOL
        flags = SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
        if size is not None:
            if not user32.SystemParametersInfoW(
                SPI_SETCURSORSIZE, 0, ctypes.c_void_p(int(size)), flags
            ):
                raise OSError(
                    ctypes.get_last_error(),
                    "SystemParametersInfoW(SPI_SETCURSORSIZE) failed",
                )
        if not user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, flags):
            raise OSError(
                ctypes.get_last_error(),
                "SystemParametersInfoW(SPI_SETCURSORS) failed",
            )

    # -----------------------------------------------------------------------
    # Session & Environment Info
    # -----------------------------------------------------------------------

    def session_display_info(self) -> tuple[str, str]:
        """Return (DE name, display protocol) for Windows."""
        return "Windows", "Win32"

    # --- Desktop cursor preview -------------------------------------------
    def supports_desktop_cursor_preview(self) -> bool:
        """Windows previews stay inside the app window."""
        return False

    def current_cursor_theme(self) -> dict[str, Any]:
        return {}

    def restore_cursor_theme(self, snapshot: dict[str, Any]) -> tuple[bool, list[str]]:
        return False, []

    # -----------------------------------------------------------------------
    # System Tray
    # -----------------------------------------------------------------------

    def detect_tray_support(self) -> tuple[bool, str]:
        """Check if system tray is available on Windows."""
        from PySide6.QtWidgets import QSystemTrayIcon

        avail = QSystemTrayIcon.isSystemTrayAvailable()
        return avail, tr("tray_available") if avail else tr("tray_unavailable")

    # -----------------------------------------------------------------------
    # CLI Command Building
    # -----------------------------------------------------------------------

    @staticmethod
    def _launch_command(entry_script: Path | None = None) -> list[str]:
        """The program that starts the app and, when run from source, its script."""
        if entry_script:
            target = Path(entry_script).resolve()
        elif getattr(sys, "frozen", False):
            target = Path(sys.executable)
        else:
            target = Path(__file__).resolve().parents[2] / "main.py"
            if not target.is_file():  # installed with pip
                target = Path(sys.argv[0]).resolve()
        if target.suffix.lower() in (".py", ".pyw"):
            # Windows may open these with an editor, or another Python.
            return [sys.executable, str(target)]
        return [str(target)]

    def build_cli_command(self, args: str, entry_script: Path | None = None) -> str:
        """Build the command line to launch the app."""
        # Windows uses CommandLineToArgvW quoting, not POSIX shell quoting.
        return f"{subprocess.list2cmdline(self._launch_command(entry_script))} {args}".strip()

    # -----------------------------------------------------------------------
    # Autostart (Registry Run key)
    # -----------------------------------------------------------------------

    def set_autostart_enabled(self, enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]:
        """Enable/disable autostart via HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run."""
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, USER_RUN_KEY) as key:
                if enabled:
                    cmd = self.build_cli_command("--background", entry_script)
                    winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, cmd)
                    return True, tr("autostart_enabled")
                else:
                    try:
                        winreg.DeleteValue(key, APP_ID)
                    except FileNotFoundError:
                        pass
                    return True, tr("autostart_disabled")
        except OSError as e:
            return False, str(e)

    @staticmethod
    def _autostart_executable(command: str) -> str:
        """Return the first executable in a Windows command line.

        Non-POSIX ``shlex`` preserves backslashes in unquoted paths; remove
        the outer quotes that it deliberately keeps for quoted paths.
        """
        try:
            words = shlex.split(command, posix=False)
        except ValueError:
            return ""
        if not words:
            return ""
        word = words[0]
        if len(word) >= 2 and word[0] == word[-1] == '"':
            word = word[1:-1].replace('\\"', '"')
        return word

    def _autostart_target_executable(self) -> str:
        return self._autostart_executable(self.build_cli_command("--background"))

    def _autostart_command_status(self, command: str) -> tuple[bool, bool]:
        """Return ``(functional, executable_exists)`` for a Run value."""
        target = self._autostart_executable(command)
        current = self._autostart_target_executable()
        if not target or not current:
            return False, False
        try:
            target_path = Path(target).expanduser()
            if not target_path.is_file():
                return False, False
            return target_path.resolve() == Path(current).expanduser().resolve(), True
        except (OSError, RuntimeError, ValueError):
            return False, True

    def is_autostart_enabled(self) -> bool:
        """Check that the Run value still launches this app."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, USER_RUN_KEY) as key:
                command = winreg.QueryValueEx(key, APP_ID)[0]
        except (FileNotFoundError, OSError):
            return False
        return isinstance(command, str) and self._autostart_command_status(command)[0]

    def ensure_autostart_functional(self) -> tuple[bool, str]:
        """Repair a missing/stale Run value, but preserve a valid custom one."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, USER_RUN_KEY) as key:
                command = winreg.QueryValueEx(key, APP_ID)[0]
        except FileNotFoundError:
            return True, ""
        except OSError as exc:
            return False, str(exc)
        if not isinstance(command, str):
            return False, tr("autostart_read_error", path=USER_RUN_KEY)
        functional, target_exists = self._autostart_command_status(command)
        if functional:
            return True, ""
        if target_exists:
            # The value names another working program; do not overwrite a
            # possible deliberate user customization without being asked.
            return True, ""
        ok, msg = self.set_autostart_enabled(True)
        if not ok:
            return False, msg
        return True, tr("autostart_repaired", path=f"{USER_RUN_KEY}\\{APP_ID}")

    # -----------------------------------------------------------------------
    # Desktop Launcher (Start Menu shortcut)
    # -----------------------------------------------------------------------

    @staticmethod
    def _launcher_paths() -> tuple[Path, Path]:
        """The Start Menu shortcut this app creates, and the one of its installer."""
        app_data = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        programs = app_data / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        return programs / f"{APP_NAME}.lnk", programs / APP_NAME / f"{APP_NAME}.lnk"

    def set_desktop_launcher_installed(self, enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]:
        """Create/remove a Start Menu shortcut using PowerShell."""
        shortcut_path = self._launcher_paths()[0]
        try:
            if not enabled:
                for path in self._launcher_paths():
                    path.unlink(missing_ok=True)
                return True, tr("launcher_removed")
            target, *arguments = self._launch_command(entry_script)
            shortcut_path.parent.mkdir(parents=True, exist_ok=True)
            script = """
$wsh = New-Object -ComObject WScript.Shell
$shortcut = $wsh.CreateShortcut($env:CURSOR_SHUFFLE_SHORTCUT)
$shortcut.TargetPath = $env:CURSOR_SHUFFLE_TARGET
$shortcut.Arguments = $env:CURSOR_SHUFFLE_ARGUMENTS
$shortcut.Description = "Manage and rotate Windows cursor themes"
$shortcut.Save()
"""
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=30,
                env={
                    **os.environ,
                    "CURSOR_SHUFFLE_SHORTCUT": str(shortcut_path),
                    "CURSOR_SHUFFLE_TARGET": target,
                    "CURSOR_SHUFFLE_ARGUMENTS": subprocess.list2cmdline(arguments),
                },
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if shortcut_path.is_file():
                return True, tr("launcher_installed", path=shortcut_path)
            return False, result.stderr.strip() or tr("err_launcher_failed", path=shortcut_path)
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)

    def is_desktop_launcher_installed(self) -> bool:
        """Check if a Start Menu shortcut exists."""
        return any(path.is_file() for path in self._launcher_paths())

    # -----------------------------------------------------------------------
    # IPC (Single Instance)
    # -----------------------------------------------------------------------

    def send_ipc_command(self, command: str, timeout_ms: int = 350) -> tuple[bool, str]:
        """Send command to running instance via local socket."""
        return _send_ipc_command(command, timeout_ms, server_name=self.IPC_SERVER_NAME)

    # -----------------------------------------------------------------------
    # Global Hotkey (RegisterHotKey)
    # -----------------------------------------------------------------------

    def supports_global_shortcut(self) -> bool:
        """No native ``WM_HOTKEY`` handler exists yet, so nothing is registered."""
        return False

    def set_global_shortcut(
        self, shortcut: str = "Ctrl+Alt+R", entry_script: Path | None = None
    ) -> tuple[bool, str]:
        """Report that system-wide shortcuts are unavailable on Windows.

        ``RegisterHotKey`` would need a native ``WM_HOTKEY`` filter, which this
        backend does not install.  Registering anyway used to leave the key
        swallowed system-wide (an unmodified ``R`` for the GNOME-style
        accelerator) while nothing ever reacted to it, so the call now fails
        loudly instead.  The in-app ``QShortcut`` still works.
        """
        modifiers, vk, parse_error = self._parse_hotkey(shortcut)
        if parse_error:
            return False, parse_error
        if vk == 0:
            return False, tr("hotkey_needs_key", accel=shortcut)
        if not modifiers:
            return False, tr("hotkey_needs_modifier", accel=shortcut)
        return False, tr("hotkey_global_unsupported", accel=shortcut)

    def remove_global_shortcut(self) -> tuple[bool, str]:
        """No-op: nothing is registered without a native hotkey handler."""
        return True, tr("hotkey_removed")

    def set_pack_shortcut(
        self, theme_id: str, shortcut: str, name: str = "", entry_script: Path | None = None
    ) -> tuple[bool, str]:
        """No native global hotkey handler: in-app QShortcuts cover this."""
        return False, tr("hotkey_global_unsupported", accel=shortcut)

    def remove_pack_shortcut(self, theme_id: str) -> tuple[bool, str]:
        """No-op: nothing is registered without a native hotkey handler."""
        return True, tr("hotkey_removed")

    def _parse_hotkey(self, shortcut: str) -> tuple[int, int, str]:
        """Parse ``Ctrl+Alt+R`` or ``<Primary><Alt>r`` into (modifiers, vk, error).

        Both spellings reach this method: the in-app hotkey field uses the
        Windows form, while the GNOME accelerator stored for Linux does not use
        ``+`` separators at all.
        """
        parts = [
            part.lower()
            for part in re.split(r"[<>+]", str(shortcut))
            if part.strip()
        ]
        modifiers = 0
        vk = 0
        for part in parts:
            if part in ("ctrl", "control", "primary"):
                modifiers |= MOD_CONTROL
            elif part == "alt":
                modifiers |= MOD_ALT
            elif part == "shift":
                modifiers |= MOD_SHIFT
            elif part in ("win", "windows", "super", "meta"):
                modifiers |= MOD_WIN
            elif part in VK_CODES:
                vk = VK_CODES[part]
            else:
                return 0, 0, tr("hotkey_invalid", accel=shortcut)
        return modifiers, vk, ""

    # -----------------------------------------------------------------------
    # Idle Detection (GetLastInputInfo)
    # -----------------------------------------------------------------------

    def idle_seconds(self) -> float | None:
        """Return seconds since last user input."""
        try:
            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            user32 = ctypes.windll.user32
            user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
            user32.GetLastInputInfo.restype = ctypes.wintypes.BOOL
            kernel32 = ctypes.windll.kernel32
            kernel32.GetTickCount.restype = ctypes.wintypes.DWORD
            if user32.GetLastInputInfo(ctypes.byref(lii)):
                # dwTime is a 32-bit tick that wraps every 49.7 days, so it is
                # compared with the 32-bit counter, modulo 2**32.
                return ((kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0
        except Exception:
            pass
        return None

    def idle_supported(self) -> bool:
        """Windows always supports idle detection via GetLastInputInfo."""
        return True

    def foreground_app_id(self) -> str | None:
        """Executable name of the foreground window (``.exe`` stripped).

        Falls back to the window class when the owning process cannot be
        queried; returns ``None`` when there is no foreground window, or when
        the foreground window is Cursor Shuffle's own (so the picker and the
        per-app rules never target the app itself).
        """
        from ..core.app_picker import is_self_app_id

        app_id, _pid, is_self = _win32_foreground_window()
        if is_self or is_self_app_id(app_id):
            return None
        return app_id

    def foreground_app_id_status(self) -> tuple[str | None, str]:
        """``(app_id, status)`` via Win32 (``GetForegroundWindow`` chain).

        This is the same report the Rust agent's ``windows.rs``
        ``foreground_app_id`` polls (``GetForegroundWindow`` ->
        ``GetWindowThreadProcessId`` -> ``QueryFullProcessImageNameW``,
        ``.exe`` stripped, window-class fallback), so picker rules and
        tray rules agree.

        A foreground window owned by this process is reported as
        ``self_window``: a modal picker that still has the focus would
        otherwise hand back its own executable and create a rule for itself.
        """
        from ..core.app_picker import (
            FOREGROUND_NO_WINDOW,
            FOREGROUND_OK,
            FOREGROUND_SELF_WINDOW,
            is_self_app_id,
        )

        app_id, _pid, is_self = _win32_foreground_window()
        if is_self or is_self_app_id(app_id):
            return None, FOREGROUND_SELF_WINDOW
        if app_id:
            return app_id, FOREGROUND_OK
        return None, FOREGROUND_NO_WINDOW

    # -----------------------------------------------------------------------
    # Global Mouse Click Listener (Win32 button-state polling)
    # -----------------------------------------------------------------------

    def can_listen_global_mouse_clicks(self) -> tuple[bool, str]:
        """Global button-state polling is available through Win32."""
        return True, "windows"


class GlobalMouseClickListener:
    """Poll global mouse buttons without turning shuffle requests into clicks.

    The polling loop is deliberately independent of Qt and of the shuffle
    commands.  A rising button edge is one click; a button already held when
    listening starts is ignored until it is released and pressed again.
    """

    _BUTTON_VKS = (0x01, 0x02, 0x04, 0x05, 0x06)  # left/right/middle/X1/X2

    def __init__(self, on_click) -> None:
        self._on_click = on_click
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        from .factory import get_backend

        ok, _ = get_backend().can_listen_global_mouse_clicks()
        if not ok:
            return False
        self._stop_event = threading.Event()
        # Each listener owns its event; an old thread must not stop a new one.
        self._thread = threading.Thread(target=self._run, args=(self._stop_event,), daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        self._thread = None
        self._stop_event = None

    @classmethod
    def _button_mask(cls, user32) -> int:
        mask = 0
        for bit, vk in enumerate(cls._BUTTON_VKS):
            if user32.GetAsyncKeyState(vk) & 0x8000:
                mask |= 1 << bit
        return mask

    @staticmethod
    def _own_app_click(user32, kernel32) -> bool:
        """Whether the pointer is over a window owned by this process."""
        point = _POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return False
        hwnd = user32.WindowFromPoint(point)
        if not hwnd:
            return False
        process_id = ctypes.c_uint32()
        if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id)):
            return False
        return process_id.value == kernel32.GetCurrentProcessId()

    @staticmethod
    def _win32():
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        user32.GetCursorPos.restype = ctypes.c_int
        user32.WindowFromPoint.argtypes = [_POINT]
        user32.WindowFromPoint.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        kernel32.GetCurrentProcessId.argtypes = []
        kernel32.GetCurrentProcessId.restype = ctypes.c_uint32
        return user32, kernel32

    def _run(self, stop_event: threading.Event) -> None:
        try:
            user32, kernel32 = self._win32()
        except (AttributeError, OSError):
            return
        previous = self._button_mask(user32)
        while not stop_event.is_set():
            current = self._button_mask(user32)
            if current & ~previous and not self._own_app_click(user32, kernel32):
                try:
                    self._on_click()
                except Exception:
                    # A UI callback must not kill the global listener thread.
                    pass
            previous = current
            stop_event.wait(0.025)


__all__ = ["WindowsBackend", "GlobalMouseClickListener", "WIN_CURSOR_MAP", "CANONICAL_TO_WIN"]
