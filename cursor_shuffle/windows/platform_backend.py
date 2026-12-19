"""Windows platform backend for Cursor Shuffle.

Implements cursor theme management via Windows Registry, global hotkeys,
system tray, autostart, and idle detection using Win32 APIs.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import getpass
import os
import subprocess
import sys
from pathlib import Path

try:
    import winreg
except ImportError:  # Allows parser/unit tests on non-Windows hosts.
    winreg = None  # type: ignore[assignment]

from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QSystemTrayIcon

from .. import APP_ID, APP_NAME
from ..i18n import tr
from ..randomizer import CANONICAL_ROLES


# ---------------------------------------------------------------------------
# Win32 Constants & Structures
# ---------------------------------------------------------------------------

# Registry paths
CURSOR_REGISTRY_KEY = r"Control Panel\Cursors"
USER_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

# SystemParametersInfo
SPI_SETCURSORS = 0x0057
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

# Global hotkey
WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_ALT = 0x0001
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

VK_R = 0x52

# Idle detection
class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]


# ---------------------------------------------------------------------------
# Windows Registry cursor key mapping
# ---------------------------------------------------------------------------

# Windows Registry cursor value names -> Canonical Xcursor role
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
}


# Reverse map for applying
CANONICAL_TO_WIN: dict[str, str] = {v: k for k, v in WIN_CURSOR_MAP.items()}


# ---------------------------------------------------------------------------
# Windows Backend Implementation
# ---------------------------------------------------------------------------

class WindowsBackend:
    """Windows platform backend using Registry and Win32 APIs."""

    # Class attribute for IPC (matches Linux backend)
    IPC_SERVER_NAME = f"cursor-shuffle-{getpass.getuser()}"

    def __init__(self) -> None:
        self._hotkey_id = 1
        self._hotkey_registered = False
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

    def _get_settings_dir(self) -> Path:
        """Return the settings directory (%APPDATA%)."""
        appdata = os.environ.get("APPDATA")
        if not appdata:
            appdata = str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "cursor-shuffle"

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
            return False, [f"Theme directory not found: {theme_path}"]

        # Imported themes live in cursors/ and may mix .cur and .ani files.
        # Use the same inheritance/alias resolver as scan and preview.
        from ..xcursor import find_cursor_file, load_theme_info

        resolved: dict[str, Path] = {}
        for role in CANONICAL_ROLES:
            cursor = find_cursor_file(theme_path, role)
            if cursor is not None and cursor.suffix.lower() in (".cur", ".ani"):
                resolved[role] = cursor.resolve()
        default_cursor = resolved.get("default") or next(iter(resolved.values()), None)
        if default_cursor is None:
            return False, [f"No native cursor files found in theme: {theme_id}"]

        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CURSOR_REGISTRY_KEY) as key:
                for role, win_name in CANONICAL_TO_WIN.items():
                    cursor_file = resolved.get(role, default_cursor)
                    winreg.SetValueEx(key, win_name, 0, winreg.REG_SZ, str(cursor_file))
                info = load_theme_info(theme_path) or {}
                display_name = info.get("name", theme_id)
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, display_name)
                winreg.SetValueEx(key, "Scheme Source", 0, winreg.REG_SZ, display_name)
            self._refresh_cursors()
            return True, errors
        except OSError as exc:
            return False, [f"Registry write failed: {exc}"]

    def reset_to_default(self, size: int = 24) -> tuple[bool, list[str]]:
        """Remove the cursor scheme values written by ``apply_theme``."""
        if winreg is None:
            return False, ["Windows Registry is unavailable on this platform"]
        errors: list[str] = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CURSOR_REGISTRY_KEY) as key:
                for value_name in (*CANONICAL_TO_WIN.values(), "", "Scheme Source"):
                    try:
                        winreg.DeleteValue(key, value_name)
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        errors.append(f"Registry reset {value_name or '(default)'}: {exc}")
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(f"Registry reset failed: {exc}")
        self._refresh_cursors()
        return not errors, errors

    def _refresh_cursors(self) -> None:
        """Call SystemParametersInfo to refresh system cursors."""
        try:
            user32 = ctypes.windll.user32
            user32.SystemParametersInfoW.argtypes = [
                ctypes.wintypes.UINT, ctypes.wintypes.UINT,
                ctypes.wintypes.LPVOID, ctypes.wintypes.UINT,
            ]
            user32.SystemParametersInfoW.restype = ctypes.wintypes.BOOL
            if not user32.SystemParametersInfoW(
                SPI_SETCURSORS, 0, None, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
            ):
                raise ctypes.WinError(ctypes.get_last_error())
        except (OSError, AttributeError):
            # Registry values are still persisted; the next login will reload.
            pass

    # -----------------------------------------------------------------------
    # Session & Environment Info
    # -----------------------------------------------------------------------

    def session_display_info(self) -> tuple[str, str]:
        """Return (DE name, display protocol) for Windows."""
        return "Windows", "Win32"

    # -----------------------------------------------------------------------
    # System Tray
    # -----------------------------------------------------------------------

    def detect_tray_support(self) -> tuple[bool, str]:
        """Check if system tray is available on Windows."""
        # Windows always supports system tray
        avail = QSystemTrayIcon.isSystemTrayAvailable()
        return avail, tr("tray_available") if avail else tr("tray_unavailable")

    # -----------------------------------------------------------------------
    # CLI Command Building
    # -----------------------------------------------------------------------

    def build_cli_command(self, args: str, entry_script: Path | None = None) -> str:
        """Build the command line to launch the app."""
        if entry_script:
            script_path = entry_script.resolve()
        else:
            # Try to find the executable
            if getattr(sys, "frozen", False):
                # Running from PyInstaller bundle
                script_path = Path(sys.executable)
            else:
                script_path = Path(sys.argv[0]).resolve()

        # Windows uses CommandLineToArgvW quoting, not POSIX shell quoting.
        quoted = subprocess.list2cmdline([str(script_path)])
        if args:
            return f"{quoted} {args}"
        return quoted

    # -----------------------------------------------------------------------
    # Autostart (Registry Run key)
    # -----------------------------------------------------------------------

    def set_autostart_enabled(self, enabled: bool, entry_script: str | None = None) -> tuple[bool, str]:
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

    def is_autostart_enabled(self) -> bool:
        """Check if autostart is enabled."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, USER_RUN_KEY) as key:
                winreg.QueryValueEx(key, APP_ID)
                return True
        except FileNotFoundError:
            return False
        except OSError:
            return False

    # -----------------------------------------------------------------------
    # Desktop Launcher (Start Menu shortcut)
    # -----------------------------------------------------------------------

    def set_desktop_launcher_installed(self, enabled: bool, entry_script: str | None = None) -> tuple[bool, str]:
        """Create/remove a Start Menu shortcut using PowerShell."""
        try:
            if enabled:
                if entry_script:
                    target = Path(entry_script).resolve()
                elif getattr(sys, "frozen", False):
                    target = Path(sys.executable).resolve()
                else:
                    target = Path(sys.argv[0]).resolve()
                arguments = "" if target.suffix.lower() != ".py" else f'"{target}"'
                if target.suffix.lower() == ".py":
                    target = Path(sys.executable).resolve()
                script = f"""
$shortcutPath = "$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\\{APP_NAME}.lnk"
$wsh = New-Object -ComObject WScript.Shell
$shortcut = $wsh.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $env:CURSOR_SHUFFLE_TARGET
$shortcut.Arguments = $env:CURSOR_SHUFFLE_ARGUMENTS
$shortcut.Description = "Manage and rotate Windows cursor themes"
$shortcut.Save()
"""
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", script],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env={**os.environ, "CURSOR_SHUFFLE_TARGET": str(target), "CURSOR_SHUFFLE_ARGUMENTS": arguments},
                )
                if result.returncode == 0:
                    return True, tr("launcher_installed")
                return False, result.stderr
            else:
                # Remove shortcut
                script = f"""
$shortcutPath = "$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\\{APP_NAME}.lnk"
if (Test-Path $shortcutPath) {{ Remove-Item $shortcutPath }}
"""
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", script],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return True, tr("launcher_removed")
        except Exception as e:
            return False, str(e)

    def is_desktop_launcher_installed(self) -> bool:
        """Check if Start Menu shortcut exists."""
        shortcut_path = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"
        return shortcut_path.is_file()

    # -----------------------------------------------------------------------
    # IPC (Single Instance)
    # -----------------------------------------------------------------------

    def send_ipc_command(self, command: str, timeout_ms: int = 350) -> tuple[bool, str]:
        """Send command to running instance via local socket."""
        sock = QLocalSocket()
        sock.connectToServer(self.IPC_SERVER_NAME)
        if not sock.waitForConnected(timeout_ms):
            return False, ""
        sock.write(command.encode("utf-8"))
        sock.flush()
        if sock.waitForReadyRead(1000):
            resp = bytes(sock.readAll()).decode("utf-8", errors="replace").strip()
        else:
            resp = "OK"
        sock.disconnectFromServer()
        return True, resp

    # -----------------------------------------------------------------------
    # Global Hotkey (RegisterHotKey)
    # -----------------------------------------------------------------------

    def set_global_shortcut(self, shortcut: str) -> tuple[bool, str]:
        """Register a global hotkey (e.g., 'Ctrl+Alt+R')."""
        # Parse shortcut string
        mods = 0
        vk = 0
        parts = [p.strip().lower() for p in shortcut.split("+")]

        # Virtual key codes
        VK_MAP = {
            # Letters
            "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45, "f": 0x46,
            "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A, "k": 0x4B, "l": 0x4C,
            "m": 0x4D, "n": 0x4E, "o": 0x4F, "p": 0x50, "q": 0x51, "r": 0x52,
            "s": 0x53, "t": 0x54, "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58,
            "y": 0x59, "z": 0x5A,
            # Digits
            "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
            "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
            # Function keys
            "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
            "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79,
            "f11": 0x7A, "f12": 0x7B,
            # Arrow keys
            "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
            # Special keys
            "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
            "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
            "insert": 0x2D, "delete": 0x2E,
        }

        key_map = {
            "ctrl": MOD_CONTROL,
            "control": MOD_CONTROL,
            "alt": MOD_ALT,
            "shift": MOD_SHIFT,
            "win": MOD_WIN,
            "windows": MOD_WIN,
            **VK_MAP,
        }

        for part in parts:
            if part in key_map:
                if part in ("ctrl", "control", "alt", "shift", "win", "windows"):
                    mods |= key_map[part]
                else:
                    vk = key_map[part]

        if vk == 0:
            return False, "Invalid key"

        try:
            user32 = ctypes.windll.user32
            hwnd = getattr(self, "_hotkey_hwnd", None)
            # Unregister any existing hotkey first
            user32.UnregisterHotKey(hwnd, self._hotkey_id)

            user32.RegisterHotKey.argtypes = [
                ctypes.wintypes.HWND, ctypes.c_int, ctypes.wintypes.UINT, ctypes.wintypes.UINT,
            ]
            user32.RegisterHotKey.restype = ctypes.wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
            user32.UnregisterHotKey.restype = ctypes.wintypes.BOOL
            if user32.RegisterHotKey(hwnd, self._hotkey_id, mods | 0x4000, vk):  # MOD_NOREPEAT
                self._hotkey_registered = True
                return True, tr("hotkey_registered")
            return False, f"{tr('hotkey_failed')} (Win32 error {ctypes.get_last_error()})"
        except Exception as e:
            return False, str(e)

    def remove_global_shortcut(self) -> tuple[bool, str]:
        """Unregister the global hotkey."""
        try:
            user32 = ctypes.windll.user32
            if self._hotkey_registered:
                user32.UnregisterHotKey(getattr(self, "_hotkey_hwnd", None), self._hotkey_id)
                self._hotkey_registered = False
            return True, tr("hotkey_removed")
        except Exception as e:
            return False, str(e)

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
            get_tick_count64 = getattr(user32, "GetTickCount64", None)
            if get_tick_count64:
                get_tick_count64.restype = ctypes.c_uint64
                tick_count = get_tick_count64()
            else:
                user32.GetTickCount.restype = ctypes.wintypes.DWORD
                tick_count = user32.GetTickCount()
            if user32.GetLastInputInfo(ctypes.byref(lii)):
                idle_ms = tick_count - lii.dwTime
                # Handle potential wraparound (shouldn't happen with GetTickCount64)
                if idle_ms < 0:
                    idle_ms = 0
                return max(0.0, idle_ms / 1000.0)
        except Exception:
            pass
        return None

    def idle_supported(self) -> bool:
        """Windows always supports idle detection via GetLastInputInfo."""
        return True

    # -----------------------------------------------------------------------
    # Global Mouse Click Listener (Raw Input / Hook)
    # -----------------------------------------------------------------------

    def can_listen_global_mouse_clicks(self) -> tuple[bool, str]:
        """Report capability honestly; shuffle presses are not global mouse hooks."""
        return False, "global-mouse-hook-not-implemented"


__all__ = ["WindowsBackend", "WIN_CURSOR_MAP", "CANONICAL_TO_WIN"]
