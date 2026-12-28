"""Linux platform backend for Cursor Shuffle.

Desktop integration: GNOME dconf/gsettings, Flatpak sandbox, Autostart, Shortcuts & IPC.
"""

from __future__ import annotations

import ast
import getpass
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

from .. import APP_ID, APP_NAME, APP_SLUG
from ..core.host_env import frozen_executable, host_env, user_dir
from cursor_shuffle.core.i18n import tr
from ..core.ipc import IPC_SERVER_NAME as IPC_SERVER_NAME  # re-exported for the UI
from ..core.ipc import ipc_server_name_for_user
from ..core.ipc import send_ipc_command as _send_ipc_command
from .factory import PlatformBackend
from ..cursors.xcursor import (
    IS_FLATPAK,
    XDG_DATA_HOME as USER_XDG_DATA_HOME,
    get_system_theme_dirs,
    get_user_theme_dirs,
    scan_themes,
)

# Where each desktop keeps its cursor settings, as (schema, dconf directory).
_GNOME_STORE = ("org.gnome.desktop.interface", "/org/gnome/desktop/interface")
_CINNAMON_STORE = ("org.cinnamon.desktop.interface", "/org/cinnamon/desktop/interface")
_MATE_STORE = ("org.mate.peripherals-mouse", "/org/mate/desktop/peripherals/mouse")

# plasma-apply-cursortheme's built-in search path when XCURSOR_PATH is unset.
_PLASMA_XCURSOR_PATH = "~/.icons:/usr/share/icons:/usr/share/pixmaps:/usr/X11R6/lib/X11/icons"

# What GNOME calls the modifiers and keys that people, and Qt, name otherwise.
_GNOME_MODIFIERS = {
    "ctrl": "Primary", "control": "Primary", "primary": "Primary", "alt": "Alt", "shift": "Shift",
    "super": "Super", "meta": "Super", "win": "Super", "windows": "Super",
}
_GNOME_KEYS = {
    "space": "space", "tab": "Tab", "return": "Return", "enter": "Return", "esc": "Escape", "escape": "Escape",
    "backspace": "BackSpace", "del": "Delete", "delete": "Delete", "ins": "Insert", "insert": "Insert",
    "home": "Home", "end": "End", "pgup": "Page_Up", "page up": "Page_Up", "pageup": "Page_Up",
    "pgdown": "Page_Down", "page down": "Page_Down", "pagedown": "Page_Down",
    "left": "Left", "right": "Right", "up": "Up", "down": "Down", "print": "Print", "pause": "Pause",
    "+": "plus", "-": "minus", "=": "equal", ",": "comma", ".": "period", "/": "slash", "\\": "backslash",
    ";": "semicolon", "'": "apostrophe", "[": "bracketleft", "]": "bracketright", "`": "grave",
}
_GNOME_KEYS.update({name.lower(): name for name in _GNOME_KEYS.values()})



def readable_shortcut(shortcut: str) -> str:
    """``<Primary><Alt>r`` as ``Ctrl+Alt+R``; the reverse of GNOME's notation."""
    if "<" not in shortcut:
        return shortcut
    names = {"primary": "Ctrl", "control": "Ctrl", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "super": "Meta"}
    modifiers = [names.get(name.lower(), name) for name in re.findall(r"<([^>]+)>", shortcut)]
    key = re.sub(r"<[^>]+>", "", shortcut)
    # The first spelling in the table is the one Qt uses too.
    key = next((name for name, gnome in _GNOME_KEYS.items() if gnome == key), key)
    return "+".join([*modifiers, key[:1].upper() + key[1:]])


# Cursor loaders split ``Inherits`` at these, so it cannot name a theme that has
# one of them in its own name.
_NAME_SEPARATORS = re.compile(r"[\s,;:]+")

# Directories granted to every Flatpak app by the "Flatpak apps" toggle.
_FLATPAK_CURSOR_PATHS = ("~/.icons", "xdg-data/icons", "xdg-config/gtk-3.0", "xdg-config/gtk-4.0")


def _desktop_tokens(env: str) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", env))


def _extra_cursor_store(env: str) -> tuple[str, str] | None:
    """The store a desktop's settings daemon watches instead of GNOME's."""
    if "cinnamon" in env:
        return _CINNAMON_STORE
    if "mate" in _desktop_tokens(env):
        return _MATE_STORE
    return None


def _fixed_cursor_compositor(env: str) -> str:
    """Name a compositor whose own cursor this application cannot change."""
    if os.environ.get("NIRI_SOCKET") or "niri" in _desktop_tokens(env):
        return "niri"
    if "cosmic" in _desktop_tokens(env):
        return "COSMIC"
    return ""


def _sway_cursor_command(theme_id: str, size: int) -> str:
    quoted = theme_id.replace("\\", "\\\\").replace('"', '\\"')
    return f'seat * xcursor_theme "{quoted}" {int(size)}'


def _desktop_exec(command: str) -> str:
    """A shell command as the ``Exec`` value of a desktop entry, which has its own quoting."""
    words = []
    for word in shlex.split(command):
        if not re.fullmatch(r"[\w@%+=:,./-]+", word):
            word = '"' + re.sub(r'(["`$\\])', r"\\\1", word) + '"'
        words.append(word.replace("%", "%%"))
    # A backslash is an escape character of the file as well.
    return " ".join(words).replace("\\", "\\\\")


def _gvariant_string(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _links_to_theme(default: Path) -> bool:
    """Whether the ``default`` theme is a mere link to another theme."""
    return default.is_symlink() and (default / "cursors").is_dir() and default.resolve().name != "default"


def _links_to_cursors(path: Path) -> bool:
    """Whether ``path`` is a link to the ``cursors`` folder of a theme."""
    return path.is_symlink() and Path(os.readlink(path)).name == "cursors"


def _without_cursor_resources(lines: list[str]) -> list[str]:
    """Xresources lines minus the Xcursor settings this app writes."""
    keys = ("Xcursor.theme:", "Xcursor.size:", "Xcursor.theme=", "Xcursor.size=")
    return [line for line in lines if not line.startswith(keys)]


class LinuxBackend(PlatformBackend):
    """Linux platform backend using GNOME/KDE/XFCE/Hyprland configs."""

    IPC_SERVER_NAME = ipc_server_name_for_user(getpass.getuser())
    HOME = Path.home()
    XDG_CONFIG_HOME = user_dir("XDG_CONFIG_HOME", HOME / ".config")
    XDG_DATA_HOME = USER_XDG_DATA_HOME
    AUTOSTART_FILE = XDG_CONFIG_HOME / "autostart" / f"{APP_ID}.desktop"
    USER_APP_DESKTOP = XDG_DATA_HOME / "applications" / f"{APP_ID}.desktop"

    GNOME_MEDIA_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
    GNOME_CUSTOM_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
    GNOME_CUSTOM_SLOT = f"{GNOME_CUSTOM_BASE}/cursor-shuffle-random/"

    _DCONF_GIO_MODULE_PATHS = (
        "/app/lib/gio/modules/libdconfsettings.so",
        "/app/lib/x86_64-linux-gnu/gio/modules/libdconfsettings.so",
        "/app/lib/aarch64-linux-gnu/gio/modules/libdconfsettings.so",
    )

    def _flatpak_dconf_module_available(self) -> bool:
        return any(Path(p).is_file() for p in self._DCONF_GIO_MODULE_PATHS)

    def run(self, args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
        env = host_env()
        if args and Path(args[0]).name == "plasma-apply-cursortheme":
            # The tool does not search the user's data directory on its own, so
            # it would reject every theme imported by this application.
            current = env.get("XCURSOR_PATH") or _PLASMA_XCURSOR_PATH
            env["XCURSOR_PATH"] = f"{self.XDG_DATA_HOME / 'icons'}:{current}"
        if IS_FLATPAK and args:
            exe = Path(args[0]).name
            if exe == "gsettings":
                env["GSETTINGS_BACKEND"] = "dconf"
                env["XDG_CONFIG_HOME"] = str(self.HOME / ".config")
                if not self._flatpak_dconf_module_available():
                    return False, tr("msg_flatpak_dconf_missing")
            elif exe == "dconf":
                env["XDG_CONFIG_HOME"] = str(self.HOME / ".config")
        try:
            p = subprocess.run(
                args, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout, env=env
            )
            return p.returncode == 0, (p.stdout + p.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)

    def desktop_environment(self) -> str:
        return (
            os.environ.get("XDG_CURRENT_DESKTOP", "")
            + " "
            + os.environ.get("DESKTOP_SESSION", "")
        ).lower()

    def session_display_info(self) -> tuple[str, str]:
        env = self.desktop_environment()
        if "gnome" in env:
            de_name = "GNOME"
        elif "kde" in env or "plasma" in env:
            de_name = "KDE Plasma"
        elif "xfce" in env:
            de_name = "XFCE"
        elif "cinnamon" in env:
            de_name = "Cinnamon"
        elif "hyprland" in env:
            de_name = "Hyprland"
        else:
            raw = os.environ.get("XDG_CURRENT_DESKTOP", "").strip()
            de_name = raw if raw else "Linux Desktop"

        stype = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
        if stype == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
            proto = "Wayland"
        elif stype == "x11" or os.environ.get("DISPLAY"):
            proto = "X11"
        else:
            proto = "Headless"

        if IS_FLATPAK:
            proto = f"{proto} · Flatpak"
        return de_name, proto

    def detect_tray_support(self) -> tuple[bool, str]:
        from PySide6.QtWidgets import QSystemTrayIcon

        de_name, _ = self.session_display_info()
        if de_name != "GNOME":
            avail = QSystemTrayIcon.isSystemTrayAvailable()
            return avail, tr("tray_available") if avail else tr("tray_unavailable")

        if self._bus_name_has_owner("org.kde.StatusNotifierWatcher"):
            return True, tr("tray_gnome_indicator_active")

        if shutil.which("gsettings"):
            ok, out = self.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"], timeout=2.0)
            if ok and ("appindicator" in out.lower() or "tray" in out.lower()):
                return True, tr("tray_gnome_extension_enabled")

        return False, tr("tray_gnome_hidden")

    def update_ini_section(self, target: Path, section_header: str, updates: dict[str, str]) -> None:
        update_ini_section(target, section_header, updates)

    def _default_theme_roots(self) -> list[Path]:
        """Icon directories whose ``default`` theme selects the cursor."""
        user_dirs = () if IS_FLATPAK else get_user_theme_dirs()
        return list(dict.fromkeys([self.XDG_DATA_HOME / "icons", *user_dirs]))

    def _set_default_theme(self, default: Path, theme_id: str) -> None:
        """Let the ``default`` theme in an icon directory lead to ``theme_id``."""
        if _links_to_theme(default) or (default.is_symlink() and not default.exists()):
            # Older KDE releases chose the cursor with such a link.  Writing
            # through it would change the theme it leads to.
            default.unlink()
        self.update_ini_section(default / "index.theme", "[Icon Theme]", {"Inherits": theme_id})
        cursors = default / "cursors"
        if _links_to_cursors(cursors):
            cursors.unlink()  # it would hide the new theme
        if not _NAME_SEPARATORS.search(theme_id) or os.path.lexists(cursors):
            return
        theme = next((item for item in scan_themes(theme_id=theme_id) if item["id"] == theme_id), None)
        if theme and Path(theme["path"]).parent == default.parent:
            cursors.symlink_to(Path("..", theme_id, "cursors"))
        elif theme and not IS_FLATPAK:  # which has other paths than the desktop
            cursors.symlink_to(Path(theme["path"], "cursors"))

    def _reset_default_theme(self, default: Path) -> None:
        """Undo ``_set_default_theme``; links that somebody else made stay."""
        if _links_to_theme(default):
            return
        cursors = default / "cursors"
        inherits = self._read_ini_value(default / "index.theme", "[Icon Theme]", "Inherits")
        if inherits and _links_to_cursors(cursors) and Path(os.readlink(cursors)).parent.name == inherits:
            cursors.unlink()
        self._remove_ini_keys(default / "index.theme", "[Icon Theme]", ("Inherits",))

    def apply_theme(self, theme_id: str, size: int) -> tuple[bool, list[str]]:
        """Apply Xcursor theme across GNOME (Wayland/X11), GTK3/4, KDE, XFCE, Hyprland & Xresources."""
        ok_any = False
        errors: list[str] = []
        env = self.desktop_environment()

        config_root = self.XDG_CONFIG_HOME
        is_kde = "kde" in env or "plasma" in env
        is_xfce = "xfce" in env

        # 1. GNOME / Cinnamon / MATE via gsettings
        if any(de in env for de in ("gnome", "cinnamon", "mate")) or shutil.which("gsettings"):
            if "gnome" in env:
                # Re-applying the same pack must not re-scan every theme
                # directory; a cached path is used only while it still
                # points at a directory named after the theme.
                cached = getattr(self, "_theme_path_cache", {}).get(theme_id)
                if cached is None or not (Path(cached).is_dir() and Path(cached).name == theme_id):
                    found = next(
                        (item for item in scan_themes(theme_id=theme_id) if item["id"] == theme_id),
                        None,
                    )
                    cached = Path(found["path"]) if found else None
                    if not hasattr(self, "_theme_path_cache"):
                        self._theme_path_cache: dict[str, Path] = {}
                    if cached is not None:
                        self._theme_path_cache[theme_id] = cached
                if cached is not None:
                    from ..cursors.gnome_cursor_theme import ensure_scalable_cursor_theme

                    compatible, message = ensure_scalable_cursor_theme(
                        cached,
                        theme_id,
                        int(size),
                        self.XDG_DATA_HOME,
                    )
                    if not compatible:
                        errors.append(tr("gnome_scalable_failed", detail=message))

            # GTK apps read GNOME's keys everywhere; Cinnamon and MATE draw
            # the pointer from their own keys, so those are written as well.
            extra = _extra_cursor_store(env)
            for schema, directory in [_GNOME_STORE, *([extra] if extra else [])]:
                label = "gsettings" if schema == _GNOME_STORE[0] else schema
                if IS_FLATPAK and shutil.which("dconf"):
                    ok1, msg1 = self.run(
                        ["dconf", "write", f"{directory}/cursor-theme", _gvariant_string(theme_id)]
                    )
                    ok2, msg2 = self.run(["dconf", "write", f"{directory}/cursor-size", str(int(size))])
                else:
                    ok1, msg1 = self.run(["gsettings", "set", schema, "cursor-theme", theme_id])
                    ok2, msg2 = self.run(["gsettings", "set", schema, "cursor-size", str(int(size))])
                if ok1 or ok2:
                    ok_any = True
                if not ok1 and msg1:
                    errors.append(f"{label} theme: {msg1}")
                if not ok2 and msg2:
                    errors.append(f"{label} size: {msg2}")

        # 2. GTK 3 & GTK 4 settings.ini (standalone GTK apps and Flatpak GNOME)
        for gtk_ver in ("gtk-3.0", "gtk-4.0"):
            gtk_ini = config_root / gtk_ver / "settings.ini"
            try:
                if gtk_ini.exists() or "gnome" in env:
                    self.update_ini_section(
                        gtk_ini,
                        "[Settings]",
                        {
                            "gtk-cursor-theme-name": theme_id,
                            "gtk-cursor-theme-size": str(int(size)),
                        },
                    )
                    ok_any = True
            except OSError as e:
                errors.append(f"{gtk_ver}: {e}")

        # 3. XFCE
        if is_xfce or shutil.which("xfconf-query"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="XFCE"))
            else:
                for prop, val, typ in (
                    ("/Gtk/CursorThemeName", theme_id, "string"),
                    ("/Gtk/CursorThemeSize", str(int(size)), "int"),
                ):
                    ok, msg = self.run(["xfconf-query", "-c", "xsettings", "-p", prop, "-s", val])
                    if not ok:
                        ok, msg = self.run(
                            ["xfconf-query", "-c", "xsettings", "-p", prop, "--create", "-t", typ, "-s", val]
                        )
                    if ok:
                        ok_any = True
                    elif msg:
                        errors.append(f"xfconf {prop}: {msg}")

        # 4. KDE Plasma
        if is_kde or shutil.which("plasma-apply-cursortheme"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="KDE Plasma"))
            else:
                # Run the tool before writing the config: it does nothing when
                # the theme is already current. It cannot set the size.
                tool_error = ""
                if shutil.which("plasma-apply-cursortheme"):
                    ok, msg = self.run(["plasma-apply-cursortheme", theme_id])
                    if not ok:
                        tool_error = msg
                try:
                    self._repair_kde_icon_theme()
                    self.update_ini_section(
                        config_root / "kcminputrc",
                        "[Mouse]",
                        {"cursorTheme": theme_id, "cursorSize": str(int(size))},
                    )
                    self._notify_kde_cursor_changed()
                    ok_any = True
                except OSError as e:
                    if tool_error:
                        errors.append(f"plasma-apply-cursortheme: {tool_error}")
                    errors.append(f"KDE config: {e}")

        # 5. Hyprland (host-only tooling)
        if shutil.which("hyprctl") and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="Hyprland"))
            else:
                ok, msg = self.run(["hyprctl", "setcursor", theme_id, str(int(size))])
                if ok:
                    ok_any = True
                elif msg:
                    errors.append(f"hyprctl: {msg}")

        if shutil.which("swaymsg") and os.environ.get("SWAYSOCK"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="Sway"))
            else:
                ok, msg = self.run(["swaymsg", _sway_cursor_command(theme_id, size)])
                if ok:
                    ok_any = True
                elif msg:
                    errors.append(f"swaymsg: {msg}")

        compositor = _fixed_cursor_compositor(env)
        if compositor:
            errors.append(tr("backend_compositor_fixed", de=compositor))

        # 6. Standard Xcursor default fallbacks in the user icon directories
        for base_dir in self._default_theme_roots():
            try:
                self._set_default_theme(base_dir / "default", theme_id)
                ok_any = True
            except OSError as e:
                errors.append(f"{base_dir}/default: {e}")

        # 7. Xresources fallback for X11 / XWayland clients (skipped inside Flatpak: no home access)
        if not IS_FLATPAK:
            try:
                xr = self.HOME / ".Xresources"
                rows = _without_cursor_resources(_read_lines(xr) if xr.exists() else [])
                rows += [f"Xcursor.theme: {theme_id}", f"Xcursor.size: {int(size)}"]
                _write_text_atomic(xr, "\n".join(rows) + "\n")
                if shutil.which("xrdb") and os.environ.get("DISPLAY"):
                    self.run(["xrdb", "-merge", str(xr)])
                ok_any = True
            except OSError as e:
                errors.append(f"Xresources: {e}")

        os.environ["XCURSOR_THEME"] = theme_id
        os.environ["XCURSOR_SIZE"] = str(int(size))
        return ok_any, errors

    # --- Click-driven desktop cursor preview ------------------------------
    def supports_desktop_cursor_preview(self) -> bool:
        """Whether a preview can be shown on the whole desktop, not just the app."""
        return not _fixed_cursor_compositor(self.desktop_environment())

    @staticmethod
    def _read_ini_value(target: Path, section_header: str, key: str) -> str:
        """Return one value from an INI file, or "" when it cannot be read."""
        try:
            lines = _read_lines(target)
        except OSError:
            return ""
        in_section = False
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith(("#", ";")):
                continue
            if line.startswith("["):
                in_section = line == section_header
                continue
            if not in_section or "=" not in line:
                continue
            name, value = line.split("=", 1)
            if name.strip().lower() == key.lower():
                return value.strip()
        return ""

    def current_cursor_theme(self) -> dict[str, Any]:
        """Read the cursor theme the desktop is using right now.

        The snapshot is what ``restore_cursor_theme`` puts back after a
        preview.  An empty result means the desktop state could not be read
        confidently, in which case callers must not preview on the desktop.

        Each desktop is asked through its own store first: GNOME's key exists on
        most systems but usually holds an unused default outside GNOME.
        """
        env = self.desktop_environment()
        sources = [
            self._gsettings_cursor, self._kcminput_cursor,
            self._gtk_ini_cursor, self._index_theme_cursor,
        ]
        if "kde" in env or "plasma" in env:
            sources = [
                self._kcminput_cursor, self._gtk_ini_cursor,
                self._index_theme_cursor, self._gsettings_cursor,
            ]
        elif "xfce" in env:
            sources = [
                self._xfconf_cursor, self._gtk_ini_cursor,
                self._index_theme_cursor, self._gsettings_cursor,
            ]

        theme, size = "", 0
        for source in sources:
            theme, size = source(env)
            if theme:
                break

        # Sway and Hyprland are configured through XCURSOR_THEME; "Adwaita"
        # there is normally just the never-changed GSettings default.
        if theme == "Adwaita" and (
            os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or os.environ.get("SWAYSOCK")
        ):
            session_theme = os.environ.get("XCURSOR_THEME", "")
            if session_theme:
                theme = session_theme
                size = self._to_size(os.environ.get("XCURSOR_SIZE", "")) or size

        if not theme:
            return {}
        return {"theme": theme, "size": size}

    @staticmethod
    def _to_size(raw: str) -> int:
        try:
            return max(0, int(raw.strip()))
        except (TypeError, ValueError):
            return 0

    def _gsettings_cursor(self, env: str) -> tuple[str, int]:
        if not (any(de in env for de in ("gnome", "cinnamon", "mate")) or shutil.which("gsettings")):
            return "", 0
        schema, directory = _extra_cursor_store(env) or _GNOME_STORE
        values = []
        for key in ("cursor-theme", "cursor-size"):
            if IS_FLATPAK and shutil.which("dconf"):
                ok, out = self.run(["dconf", "read", f"{directory}/{key}"])
            else:
                ok, out = self.run(["gsettings", "get", schema, key])
            values.append(out.strip() if ok else "")
        try:
            theme = str(ast.literal_eval(values[0]))  # a quoted string, as GLib prints it
        except (ValueError, SyntaxError):
            theme = values[0].strip("'\"")
        if theme.lower() == "none":
            theme = ""
        return theme, self._to_size(values[1])

    def _kcminput_cursor(self, env: str) -> tuple[str, int]:
        target = self.XDG_CONFIG_HOME / "kcminputrc"
        return (
            self._read_ini_value(target, "[Mouse]", "cursorTheme"),
            self._to_size(self._read_ini_value(target, "[Mouse]", "cursorSize")),
        )

    def _xfconf_cursor(self, env: str) -> tuple[str, int]:
        if IS_FLATPAK or not shutil.which("xfconf-query"):
            return "", 0
        values = []
        for prop in ("/Gtk/CursorThemeName", "/Gtk/CursorThemeSize"):
            ok, out = self.run(["xfconf-query", "-c", "xsettings", "-p", prop])
            values.append(out.strip() if ok else "")
        return values[0], self._to_size(values[1])

    def _gtk_ini_cursor(self, env: str) -> tuple[str, int]:
        target = self.XDG_CONFIG_HOME / "gtk-3.0" / "settings.ini"
        return (
            self._read_ini_value(target, "[Settings]", "gtk-cursor-theme-name"),
            self._to_size(self._read_ini_value(target, "[Settings]", "gtk-cursor-theme-size")),
        )

    def _index_theme_cursor(self, env: str) -> tuple[str, int]:
        roots = list(dict.fromkeys([self.XDG_DATA_HOME / "icons", *get_user_theme_dirs()]))
        for default in (root / "default" for root in roots):
            if _links_to_theme(default):
                return default.resolve().name, 0
            if _links_to_cursors(default / "cursors"):
                return Path(os.readlink(default / "cursors")).parent.name, 0
            inherits = self._read_ini_value(default / "index.theme", "[Icon Theme]", "Inherits")
            # One name, which can have a space, or a list of names.
            names = [name for name in (inherits, *_NAME_SEPARATORS.split(inherits)) if name]
            for name in names:
                if any((root / name / "cursors").is_dir() for root in (*roots, *get_system_theme_dirs())):
                    return name, 0
            if names:
                return names[1] if len(names) > 1 else names[0], 0
        return "", 0

    # --- KDE Plasma -------------------------------------------------------
    def _notify_kde_cursor_changed(self) -> None:
        """Make KWin re-read kcminputrc (``reconfigure`` does not do that)."""
        if shutil.which("dbus-send"):
            self.run([
                "dbus-send", "--session", "--type=signal", "/KGlobalSettings",
                "org.kde.KGlobalSettings.notifyChange", "int32:5", "int32:0",
            ])
        elif shutil.which("gdbus"):
            self.run([
                "gdbus", "emit", "--session", "--object-path", "/KGlobalSettings",
                "--signal", "org.kde.KGlobalSettings.notifyChange", "5", "0",
            ])

    def _repair_kde_icon_theme(self) -> None:
        """Undo releases up to 1.1.1 storing a cursor theme as KDE's icon theme.

        The key is only removed when it names a theme that has cursors and no
        icon directories, so a real icon theme is never touched.
        """
        kdeglobals = self.XDG_CONFIG_HOME / "kdeglobals"
        name = self._read_ini_value(kdeglobals, "[Icons]", "Theme")
        if not name:
            return
        roots = [self.XDG_DATA_HOME / "icons", self.HOME / ".icons", *get_system_theme_dirs()]
        found = [root / name for root in roots if (root / name).is_dir()]
        if not any((path / "cursors").is_dir() for path in found):
            return
        if any(
            self._read_ini_value(path / "index.theme", "[Icon Theme]", "Directories")
            for path in found
        ):
            return
        self._remove_ini_keys(kdeglobals, "[Icons]", ("Theme",))

    def restore_cursor_theme(self, snapshot: dict[str, Any]) -> tuple[bool, list[str]]:
        """Put a ``current_cursor_theme`` snapshot back on the desktop."""
        theme = str(snapshot.get("theme") or "") if isinstance(snapshot, dict) else ""
        try:
            size = int(snapshot.get("size") or 0) if isinstance(snapshot, dict) else 0
        except (TypeError, ValueError):
            size = 0
        if size <= 0:
            size = 24
        if not theme:
            # Nothing readable beforehand: fall back to removing app overrides.
            return self.reset_to_default(size)
        return self.apply_theme(theme, size)

    @staticmethod
    def _remove_ini_keys(target: Path, section_header: str, keys: tuple[str, ...]) -> None:
        if not target.exists():
            return
        lines = _read_lines(target)
        header_index = next(
            (i for i, line in enumerate(lines) if line.strip() == section_header),
            None,
        )
        if header_index is None:
            return
        index = header_index + 1
        changed = False
        while index < len(lines) and not lines[index].startswith("["):
            key = lines[index].split("=", 1)[0].strip()
            if key in keys:
                lines.pop(index)
                changed = True
            else:
                index += 1
        if changed:
            _write_text_atomic(target, "\n".join(lines) + "\n")

    def reset_to_default(self, size: int = 24) -> tuple[bool, list[str]]:
        """Remove the cursor overrides written by ``apply_theme``."""
        errors: list[str] = []
        env = self.desktop_environment()
        config_root = self.XDG_CONFIG_HOME
        is_kde = "kde" in env or "plasma" in env
        is_xfce = "xfce" in env

        def run_reset(args: list[str], label: str, *, ignore_missing: bool = False) -> None:
            ok, message = self.run(args)
            if ok:
                return
            lowered = message.lower()
            if ignore_missing and ("does not exist" in lowered or "not exist" in lowered):
                return
            errors.append(f"{label}: {message or tr('default_reset_unknown_error')}")

        if any(de in env for de in ("gnome", "cinnamon", "mate")) or shutil.which("gsettings"):
            extra = _extra_cursor_store(env)
            for schema, directory in [_GNOME_STORE, *([extra] if extra else [])]:
                dconf = IS_FLATPAK and shutil.which("dconf")
                label = schema if schema != _GNOME_STORE[0] else ("dconf" if dconf else "gsettings")
                for part in ("theme", "size"):
                    if dconf:
                        command = ["dconf", "reset", f"{directory}/cursor-{part}"]
                    else:
                        command = ["gsettings", "reset", schema, f"cursor-{part}"]
                    run_reset(command, f"{label} {part}")

        for gtk_ver in ("gtk-3.0", "gtk-4.0"):
            try:
                self._remove_ini_keys(
                    config_root / gtk_ver / "settings.ini",
                    "[Settings]",
                    ("gtk-cursor-theme-name", "gtk-cursor-theme-size"),
                )
            except OSError as exc:
                errors.append(f"{gtk_ver}: {exc}")

        if is_xfce or shutil.which("xfconf-query"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="XFCE"))
            else:
                for prop in ("/Gtk/CursorThemeName", "/Gtk/CursorThemeSize"):
                    run_reset(
                        ["xfconf-query", "-c", "xsettings", "-p", prop, "-r"],
                        f"xfconf {prop}",
                        ignore_missing=True,
                    )

        if is_kde or shutil.which("plasma-apply-cursortheme"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="KDE Plasma"))
            else:
                # Without its own keys Plasma falls back to the system default.
                try:
                    self._repair_kde_icon_theme()
                    self._remove_ini_keys(
                        config_root / "kcminputrc",
                        "[Mouse]",
                        ("cursorTheme", "cursorSize"),
                    )
                    self._notify_kde_cursor_changed()
                except OSError as exc:
                    errors.append(f"KDE config: {exc}")

        if shutil.which("hyprctl") and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="Hyprland"))
            else:
                run_reset(
                    ["hyprctl", "setcursor", "default", str(int(size))],
                    "hyprctl",
                )

        if shutil.which("swaymsg") and os.environ.get("SWAYSOCK"):
            if IS_FLATPAK:
                errors.append(tr("backend_flatpak_unsupported", de="Sway"))
            else:
                run_reset(["swaymsg", _sway_cursor_command("default", size)], "swaymsg")

        for base_dir in self._default_theme_roots():
            try:
                self._reset_default_theme(base_dir / "default")
            except OSError as exc:
                errors.append(f"{base_dir}/default: {exc}")

        if not IS_FLATPAK:
            xr = self.HOME / ".Xresources"
            try:
                if xr.exists():
                    old_lines = _read_lines(xr)
                    rows = _without_cursor_resources(old_lines)
                    if rows != old_lines:
                        _write_text_atomic(xr, "\n".join(rows) + "\n")
                        if shutil.which("xrdb") and os.environ.get("DISPLAY"):
                            # -merge would retain the old Xcursor values in the
                            # server; -load applies the filtered resource file.
                            self.run(["xrdb", "-load", str(xr)])
            except OSError as exc:
                errors.append(f"Xresources: {exc}")

        os.environ.pop("XCURSOR_THEME", None)
        os.environ.pop("XCURSOR_SIZE", None)
        return not errors, errors

    def build_cli_command(self, args: str = "--random", entry_script: Path | None = None) -> str:
        """Return safe executable CLI command string for Flatpak, frozen, or native Python."""
        if IS_FLATPAK:
            flatpak_id = os.environ.get("FLATPAK_ID", APP_ID)
            return f"flatpak run {shlex.quote(flatpak_id)} {args}".strip()
        if getattr(sys, "frozen", False) and entry_script is None:
            return f"{shlex.quote(self._frozen_executable())} {args}".strip()
        if entry_script is None:
            entry_script = Path(__file__).resolve().parents[2] / "main.py"
            if not entry_script.is_file():  # installed with pip
                return f"{shlex.quote(sys.executable)} -m cursor_shuffle {args}".strip()
        return f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(entry_script).resolve()))} {args}".strip()

    _frozen_executable = staticmethod(frozen_executable)

    # --- GNOME Global Shortcut ---
    @staticmethod
    def _gnome_shortcut(shortcut: str) -> str:
        """``Ctrl+Alt+R`` in GNOME's notation, or "" if it makes no system shortcut."""
        if "<" in shortcut:
            return shortcut
        # A "+" at the end is the key itself.
        *names, key = (part.strip().lower() for part in re.split(r"\+(?=.)", shortcut.strip()))
        modifiers = [_GNOME_MODIFIERS.get(name) for name in names]
        if re.fullmatch(r"f([1-9]|[12]\d|3[0-5])", key):
            key = key.upper()
        elif not re.fullmatch(r"[a-z0-9]", key):
            key = _GNOME_KEYS.get(key)
        # On its own, or with Shift, any other key could no longer be used for typing.
        standalone = key and re.fullmatch(r"F\d+|Print|Pause", key)
        if not key or None in modifiers or not (standalone or set(modifiers) - {"Shift"}):
            return ""
        return "".join(f"<{name}>" for name in modifiers) + key

    def supports_global_shortcut(self) -> bool:
        """Whether something will act on a GNOME custom keybinding.

        ``gsettings`` accepts the keys on any desktop, but only GNOME's media
        keys service (also used by Budgie and Pantheon) turns them into a
        shortcut.
        """
        if not shutil.which("gsettings"):
            return False
        # A Flatpak's bus proxy hides names it was not granted, so only ask the
        # bus outside the sandbox.
        if not IS_FLATPAK:
            owned = self._bus_name_has_owner("org.gnome.SettingsDaemon.MediaKeys")
            if owned is not None:
                return owned
        tokens = _desktop_tokens(self.desktop_environment())
        return bool(tokens & {"gnome", "budgie", "pantheon", "unity"})

    def _bus_name_has_owner(self, name: str) -> bool | None:
        """Ask the session bus about ``name``; None when it cannot be asked."""
        if not shutil.which("gdbus"):
            return None
        ok, out = self.run(
            [
                "gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                "--object-path", "/org/freedesktop/DBus",
                "--method", "org.freedesktop.DBus.NameHasOwner", name,
            ],
            timeout=2.0,
        )
        return "true" in out.lower() if ok else None

    @staticmethod
    def pack_shortcut_slot(theme_id: str) -> str:
        """GNOME custom-keybinding path owned by one pack's hotkey."""
        slug = re.sub(r"[^A-Za-z0-9_-]", "-", str(theme_id or "")).strip("-") or "pack"
        return f"{LinuxBackend.GNOME_CUSTOM_BASE}/cursor-shuffle-pack-{slug}/"

    def _set_keybinding(
        self, slot: str, name: str, command: str, shortcut: str
    ) -> tuple[bool, str]:
        accel = self._gnome_shortcut(shortcut)
        if not accel:
            return False, tr("gnome_shortcut_invalid", accel=shortcut)
        ok, paths, error = self._read_custom_keybindings()
        if not ok:
            return False, error
        if slot not in paths:
            ok_set, err_set = self._write_custom_keybindings([*paths, slot])
            if not ok_set:
                return False, tr("gnome_shortcut_update_failed", detail=err_set)
        item_schema = f"{self.GNOME_MEDIA_SCHEMA}.custom-keybinding:{slot}"
        for key, val in (("name", name), ("command", command), ("binding", accel)):
            ok_k, err_k = self.run(["gsettings", "set", item_schema, key, val])
            if not ok_k:
                return False, tr("gnome_shortcut_key_failed", item=key, detail=err_k)
        return True, tr("gnome_shortcut_registered", accel=accel, cmd=command)

    def _remove_keybinding(self, slot: str) -> tuple[bool, str]:
        ok, paths, error = self._read_custom_keybindings()
        if not ok:
            return False, error
        if slot in paths:
            remaining = [path for path in paths if path != slot]
            ok_set, err_set = self._write_custom_keybindings(remaining)
            if not ok_set:
                return False, tr("gnome_shortcut_update_failed", detail=err_set)
        item_schema = f"{self.GNOME_MEDIA_SCHEMA}.custom-keybinding:{slot}"
        for key in ("name", "command", "binding"):
            self.run(["gsettings", "reset", item_schema, key])
        return True, tr("gnome_shortcut_removed")

    def set_global_shortcut(
        self, shortcut: str = "<Primary><Alt>r", entry_script: Path | None = None
    ) -> tuple[bool, str]:
        cmd = self.build_cli_command("--random", entry_script=entry_script)
        return self._set_keybinding(
            self.GNOME_CUSTOM_SLOT, tr("gnome_shortcut_name"), cmd, shortcut
        )

    def remove_global_shortcut(self) -> tuple[bool, str]:
        return self._remove_keybinding(self.GNOME_CUSTOM_SLOT)

    def set_pack_shortcut(
        self, theme_id: str, shortcut: str, name: str = "", entry_script: Path | None = None
    ) -> tuple[bool, str]:
        """Bind ``shortcut`` to applying ``theme_id`` via the CLI."""
        cmd = self.build_cli_command(f"--apply {shlex.quote(theme_id)}", entry_script=entry_script)
        return self._set_keybinding(
            self.pack_shortcut_slot(theme_id), name or theme_id, cmd, shortcut
        )

    def remove_pack_shortcut(self, theme_id: str) -> tuple[bool, str]:
        return self._remove_keybinding(self.pack_shortcut_slot(theme_id))

    # --- GNOME custom-keybinding helpers ---
    def _read_custom_keybindings(self) -> tuple[bool, list[str], str]:
        """Read the GNOME custom-keybindings list without ever guessing.

        Returning a cleared list on a parse error used to make the caller write
        ``@as []`` back to gsettings, deleting every custom shortcut the user
        had registered for *other* applications.  A failed read is now an
        error, and nothing is written.
        """
        if not shutil.which("gsettings"):
            return False, [], tr("gnome_gsettings_missing")
        ok, raw = self.run(["gsettings", "get", self.GNOME_MEDIA_SCHEMA, "custom-keybindings"])
        if not ok:
            return False, [], tr("gnome_shortcut_read_failed", detail=raw)

        cleaned = raw.strip()
        if cleaned.startswith("@as "):
            cleaned = cleaned[4:].strip()
        if not cleaned or cleaned == "[]":
            return True, [], ""
        try:
            parsed = ast.literal_eval(cleaned)
        except (ValueError, SyntaxError):
            return False, [], tr("gnome_shortcut_unreadable", detail=cleaned[:200])
        if not isinstance(parsed, (list, tuple)) or not all(isinstance(p, str) for p in parsed):
            return False, [], tr("gnome_shortcut_unreadable", detail=cleaned[:200])
        # Preserve every foreign entry, in order, and drop accidental duplicates
        # of our own slot.
        seen: list[str] = []
        for path in parsed:
            if path == self.GNOME_CUSTOM_SLOT and self.GNOME_CUSTOM_SLOT in seen:
                continue
            seen.append(path)
        return True, seen, ""

    def _write_custom_keybindings(self, paths: list[str]) -> tuple[bool, str]:
        formatted = "[" + ", ".join(f"'{path}'" for path in paths) + "]" if paths else "@as []"
        return self.run(
            ["gsettings", "set", self.GNOME_MEDIA_SCHEMA, "custom-keybindings", formatted]
        )

    # --- Autostart ---
    def _flatpak_autostart_portal(self, enable: bool) -> tuple[bool, str]:
        try:
            from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage
        except ImportError:
            return False, tr("autostart_gdbus_missing")

        if not QDBusConnection.sessionBus().isConnected():
            return False, tr("autostart_portal_error", detail="D-Bus session bus unavailable")
        message = QDBusMessage.createMethodCall(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Background",
            "RequestBackground",
        )
        message.setArguments(
            [
                "",
                {
                    "reason": "Rotate Xcursor themes in background",
                    "autostart": bool(enable),
                    "commandline": ["cursor-shuffle", "--background"],
                },
            ]
        )
        reply = QDBusConnection.sessionBus().call(message, QDBus.CallMode.Block, 5000)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            return False, tr("autostart_portal_error", detail="; ".join(str(a) for a in reply.arguments()))
        return True, tr("autostart_portal_sent")

    def is_autostart_enabled(self) -> bool:
        # A present ``.desktop`` is not enough: a stale ``Exec`` path (an
        # AppImage that moved, or a now-gone ``/tmp`` mount) means autostart is
        # effectively off, so report the truth the UI can act on.
        if IS_FLATPAK:
            return self.AUTOSTART_FILE.is_file()
        return self._is_autostart_functional(self._read_autostart_entry())

    def _read_autostart_entry(self) -> dict[str, str] | None:
        """Parse ``[Desktop Entry]``, or return None if it cannot be read."""
        entry: dict[str, str] = {}
        try:
            lines = _read_lines(self.AUTOSTART_FILE)
        except OSError:
            return None
        in_section = False
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith(("#", ";")):
                continue
            if line.startswith("["):
                in_section = line == "[Desktop Entry]"
                continue
            if not in_section or "=" not in line:
                continue
            name, value = line.split("=", 1)
            entry[name.strip()] = value.strip()
        return entry

    @staticmethod
    def _split_desktop_exec(value: str) -> list[str]:
        """Split a desktop ``Exec`` value after decoding its escapes.

        ``_desktop_exec`` writes a shell-style command into the desktop-file
        escaping layer.  Decode that layer first, then let ``shlex`` handle
        the quotes around paths containing spaces.
        """
        escapes = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}

        def unescape(match: re.Match[str]) -> str:
            char = match.group(1)
            return escapes.get(char, match.group(0))

        decoded = re.sub(r"\\(.)", unescape, value, flags=re.DOTALL)
        return shlex.split(decoded.replace("%%", "%"))

    def _autostart_target_executable(self) -> str:
        """The executable this app would launch from autostart today."""
        try:
            tokens = shlex.split(self.build_cli_command("--background"))
        except ValueError:
            return ""
        return tokens[0] if tokens else ""

    def _autostart_entry_target(self, entry: dict[str, str]) -> Path | None:
        try:
            tokens = self._split_desktop_exec(entry.get("Exec", ""))
            return Path(tokens[0]).expanduser() if tokens else None
        except (OSError, RuntimeError, ValueError):
            return None

    def _is_autostart_functional(self, entry: dict[str, str] | None) -> bool:
        """Whether the present entry launches the executable we would write now."""
        if entry is None:
            return False
        if entry.get("X-GNOME-Autostart-enabled", "true").lower() == "false":
            return False
        if entry.get("Hidden", "false").lower() == "true":
            return False
        target = self._autostart_entry_target(entry)
        current = self._autostart_target_executable()
        if target is None or not current:
            return False
        try:
            return target.is_file() and target.resolve() == Path(current).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            return False

    @staticmethod
    def _autostart_entry_is_ours(entry: dict[str, str]) -> bool:
        """Recognize entries written by this app, including older versions."""
        return entry.get("Icon") == APP_ID or entry.get("Name") == APP_NAME

    def ensure_autostart_functional(self) -> tuple[bool, str]:
        """Repair an enabled but stale entry without creating a new preference.

        A missing file means autostart was never enabled (or was deliberately
        removed), so it is left alone.  An explicitly disabled/Hidden entry is
        also left alone.  If an existing executable is a valid but different
        command, we do not overwrite that possible user customization.
        """
        if IS_FLATPAK or not self.AUTOSTART_FILE.is_file():
            return True, ""
        entry = self._read_autostart_entry()
        if entry is None:
            return False, tr("autostart_read_error", path=self.AUTOSTART_FILE)
        if entry.get("X-GNOME-Autostart-enabled", "true").lower() == "false":
            return True, ""
        if entry.get("Hidden", "false").lower() == "true":
            return True, ""
        if self._is_autostart_functional(entry):
            return True, ""
        target = self._autostart_entry_target(entry)
        if target is not None:
            try:
                target_exists = target.is_file()
            except (OSError, RuntimeError, ValueError):
                target_exists = False
            if target_exists and not self._autostart_entry_is_ours(entry):
                return True, ""
        # Broken but meant to be on: rebuild the file with the correct Exec.
        ok, msg = self.set_autostart_enabled(True)
        if not ok:
            return False, msg
        _LOGGER.info("Repaired stale autostart entry at %s", self.AUTOSTART_FILE)
        return True, tr("autostart_repaired", path=self.AUTOSTART_FILE)

    def set_autostart_enabled(self, enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]:
        if IS_FLATPAK:
            return self._flatpak_autostart_portal(enabled)

        try:
            if enabled:
                self.AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
                cmd = _desktop_exec(self.build_cli_command("--background", entry_script))
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    f"Name={APP_NAME}\n"
                    "Comment=Rotate Xcursor themes in background\n"
                    f"Exec={cmd}\n"
                    f"Icon={APP_ID}\n"
                    "Terminal=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                )
                self.AUTOSTART_FILE.write_text(content, encoding="utf-8")
                return True, tr("autostart_file_created", path=self.AUTOSTART_FILE)
            else:
                if self.AUTOSTART_FILE.exists():
                    self.AUTOSTART_FILE.unlink()
                return True, tr("autostart_disabled")
        except OSError as e:
            return False, str(e)

    # --- Desktop App Grid Launcher ---
    def is_desktop_launcher_installed(self) -> bool:
        if IS_FLATPAK:
            return True
        return self.USER_APP_DESKTOP.is_file()

    def set_desktop_launcher_installed(self, enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]:
        if IS_FLATPAK:
            return True, tr("launcher_flatpak_managed")
        try:
            if enabled:
                self.USER_APP_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
                cmd = _desktop_exec(self.build_cli_command("", entry_script))
                project_root = (entry_script or Path(__file__).resolve().parents[2] / "main.py").resolve().parent
                svg_src = project_root / "data" / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
                icon_val = APP_ID
                if svg_src.is_file():
                    icon_dest = self.XDG_DATA_HOME / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
                    icon_dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(svg_src, icon_dest)
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    f"Name={APP_NAME}\n"
                    "Comment=Manage and rotate Linux Xcursor themes\n"
                    f"Exec={cmd}\n"
                    f"Icon={icon_val}\n"
                    "Terminal=false\n"
                    "Categories=Settings;DesktopSettings;Utility;\n"
                    "Keywords=cursor;mouse;pointer;xcursor;theme;gnome;\n"
                )
                self.USER_APP_DESKTOP.write_text(content, encoding="utf-8")
                if shutil.which("update-desktop-database"):
                    self.run(["update-desktop-database", str(self.USER_APP_DESKTOP.parent)], timeout=2.0)
                return True, tr("launcher_installed", path=self.USER_APP_DESKTOP)
            else:
                if self.USER_APP_DESKTOP.exists():
                    self.USER_APP_DESKTOP.unlink()
                return True, tr("launcher_removed")
        except OSError as e:
            return False, str(e)

    # --- Flatpak User Override Toggle ---
    def is_flatpak_override_supported(self) -> bool:
        return (not IS_FLATPAK) and bool(shutil.which("flatpak"))

    def is_flatpak_cursor_override_enabled(self) -> bool:
        if not self.is_flatpak_override_supported():
            return False
        ok, out = self.run(["flatpak", "override", "--user", "--show"], timeout=3.0)
        if not ok:
            return False
        return "xdg-data/icons:ro" in out or "~/.icons:ro" in out

    def set_flatpak_cursor_override(self, enabled: bool) -> tuple[bool, str]:
        if not self.is_flatpak_override_supported():
            return False, tr("flatpak_cli_missing")
        if enabled:
            grants = [f"--filesystem={path}:ro" for path in _FLATPAK_CURSOR_PATHS]
            ok, out = self.run(["flatpak", "override", "--user", *grants], timeout=5.0)
            return ok, tr("flatpak_override_granted") if ok else out
        try:
            _remove_flatpak_cursor_grants()
        except OSError as exc:
            return False, str(exc)
        return True, tr("flatpak_override_revoked")

    # --- IPC ---
    def send_ipc_command(self, command: str, timeout_ms: int = 350) -> tuple[bool, str]:
        return _send_ipc_command(command, timeout_ms, server_name=self.IPC_SERVER_NAME)

    # --- Global Mouse Click Listener (X11 only) ---
    def can_listen_global_mouse_clicks(self) -> tuple[bool, str]:
        """Return whether this session exposes a usable X11 input connection.

        XWayland is not a workaround for native Wayland: X11 clients are
        isolated from Wayland clients, so its input stream is not a global
        desktop input stream.  Keep the trigger disabled on Wayland.  A
        Flatpak running in an X11 session can use the same listener when its
        sandbox grants access to the X11 socket.
        """
        wayland = self._is_wayland_session()
        if wayland:
            return False, "wayland"
        if not os.environ.get("DISPLAY"):
            return False, "unavailable"
        try:
            import ctypes
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            display = x11.XOpenDisplay(None)
            if not display:
                return False, "unavailable"
            x11.XCloseDisplay(display)
        except (OSError, AttributeError):
            return False, "unavailable"
        return True, "x11"

    def idle_seconds(self) -> float | None:
        """Seconds since the last input, or None when it cannot be measured.

        GNOME reports it over D-Bus on both session types.  ``xprintidle`` only
        sees X11 input, so on Wayland it would call a busy user idle.
        """
        if "gnome" in self.desktop_environment() and shutil.which("gdbus"):
            ok, out = self.run(
                [
                    "gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor",
                    "--object-path", "/org/gnome/Mutter/IdleMonitor/Core",
                    "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime",
                ],
                timeout=2.0,
            )
            found = re.search(r"uint64 (\d+)", out) if ok else None
            if found:
                return int(found.group(1)) / 1000.0
        if self._is_wayland_session() or not shutil.which("xprintidle"):
            return None
        ok, out = self.run(["xprintidle"], timeout=3.0)
        try:
            return max(0.0, float(out) / 1000.0) if ok else None
        except ValueError:
            return None

    def idle_supported(self) -> bool:
        return self.idle_seconds() is not None

    def foreground_app_id(self) -> str | None:
        """Window class of the focused app, when the session can report it.

        X11 sessions answer via libX11 (``XGetInputFocus`` plus the focused
        window's ``WM_CLASS`` property); Hyprland via ``hyprctl``.  Other
        Wayland desktops expose no focused-window API to an unprivileged
        app, so they return ``None`` and per-app rules stay dormant there.
        Cursor Shuffle's own windows are never reported, so a rule cannot be
        created for — or triggered by — the app itself.
        """
        app_id, _status = self.foreground_app_id_status()
        return app_id

    def _hyprland_foreground_app_id(self) -> str | None:
        """``hyprctl activewindow -j`` window class, or ``None``."""
        try:
            proc = subprocess.run(
                ["hyprctl", "activewindow", "-j"], text=True,
                capture_output=True, timeout=2,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                import json

                data = json.loads(proc.stdout)
                cls = str(data.get("class") or "").strip()
                if cls:
                    return cls.lower()
        except Exception:
            pass
        return None

    def _x11_foreground_report(self) -> tuple[str | None, int | None]:
        """``(WM_CLASS, pid)`` of the X11 focused window (empty when unknown)."""
        x11 = _open_x11_library()
        if x11 is None:
            return None, None
        display = x11.XOpenDisplay(None)
        if not display:
            return None, None
        try:
            return _x11_foreground_window(x11, display)
        except Exception:
            return None, None
        finally:
            try:
                x11.XCloseDisplay(display)
            except Exception:
                pass

    def foreground_app_id_status(self) -> tuple[str | None, str]:
        """``(app_id, status)``; Wayland without Hyprland/X11 is unsupported.

        The identifier itself comes from the ``WM_CLASS`` property of the
        focused X11 window (or ``hyprctl`` on Hyprland — the same
        report the Rust agent's ``linux/foreground.rs`` polls, so picker
        rules and tray rules agree).  ``_NET_WM_PID`` is used only to notice
        that the focused window belongs to this very process: a pid-derived
        binary name would not match the agent's ``WM_CLASS`` report and would
        silently break tray rules.
        """
        from ..core.app_picker import (
            FOREGROUND_OK,
            FOREGROUND_SELF_WINDOW,
            classify_foreground_failure,
            is_self_app_id,
        )

        wayland = self._is_wayland_session()
        has_display = bool(os.environ.get("DISPLAY"))
        is_hyprland = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))

        if is_hyprland:
            app_id = self._hyprland_foreground_app_id()
            if app_id:
                if is_self_app_id(app_id):
                    return None, FOREGROUND_SELF_WINDOW
                return app_id, FOREGROUND_OK

        # XWayland also exports DISPLAY on a Wayland session.  Probing X11
        # there still reports XWayland clients (and Hyprland falls back to it
        # when ``hyprctl`` fails), as long as a miss is classified as a
        # Wayland session rather than as "no window".
        app_id, pid = self._x11_foreground_report() if has_display else (None, None)
        if pid is not None and pid == os.getpid():
            return None, FOREGROUND_SELF_WINDOW
        if app_id:
            if is_self_app_id(app_id):
                return None, FOREGROUND_SELF_WINDOW
            return app_id, FOREGROUND_OK
        return None, classify_foreground_failure(
            is_wayland=wayland,
            has_display=has_display,
            is_hyprland=is_hyprland,
        )

    @staticmethod
    def _is_wayland_session() -> bool:
        from ..core.app_picker import session_is_wayland

        return session_is_wayland()


# --- X11 focus probe --------------------------------------------------------
#
# Xlib is called through ctypes, so ``restype``/``argtypes`` are declared for
# every function used here.  Without them ctypes assumes ``c_int`` returns: the
# 64-bit ``Display*`` is then truncated to 32 bits and the garbage pointer
# makes ``XGetInputFocus`` fail (or crashes the process).
#
# ``WM_CLASS`` is read as a property instead of through ``XGetWMClass``: that
# helper is missing from ``libX11.so.6`` on several distributions (Debian,
# Ubuntu), where the resulting ``AttributeError`` used to be swallowed and
# made "Pick active window" report "no focused window" on a healthy X11
# session.

_X11_POINTER_ROOT = 1  # 0 = None; 1 = PointerRoot, neither is a real window
_WM_CLASS = b"WM_CLASS"
_NET_WM_PID = b"_NET_WM_PID"


def _open_x11_library():
    """``libX11`` with the signatures the focus probe needs, or ``None``."""
    import ctypes

    try:
        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XCloseDisplay.restype = ctypes.c_int
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XGetInputFocus.restype = ctypes.c_int
        x11.XGetInputFocus.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
        ]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XGetWindowProperty.restype = ctypes.c_int
        x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
        ]
        x11.XFree.restype = ctypes.c_int
        x11.XFree.argtypes = [ctypes.c_void_p]
    except (OSError, AttributeError):
        return None
    return x11


def _x11_focused_window(x11, display) -> int:
    """Window that holds the X11 input focus, or ``0`` when none does.

    ``None`` and ``PointerRoot`` are both "nothing is focused"; XWayland
    reports them whenever a native Wayland window has the keyboard focus.
    """
    import ctypes

    focus = ctypes.c_ulong(0)
    revert = ctypes.c_int(0)
    if not x11.XGetInputFocus(display, ctypes.byref(focus), ctypes.byref(revert)):
        return 0
    window = int(focus.value)
    return 0 if window <= _X11_POINTER_ROOT else window


def _x11_window_property(x11, display, window: int, prop: bytes, length: int = 64):
    """``(format, data)`` of an X window property, or ``None``.

    ``data`` is ``bytes`` for 8-bit properties and a list of ints for 32-bit
    ones, which Xlib widens to one C ``long`` per item.
    """
    import ctypes

    atom = int(x11.XInternAtom(display, prop, 1))
    if not atom:
        return None
    actual_type = ctypes.c_ulong(0)
    actual_format = ctypes.c_int(0)
    nitems = ctypes.c_ulong(0)
    bytes_after = ctypes.c_ulong(0)
    data = ctypes.POINTER(ctypes.c_ubyte)()
    try:
        status = x11.XGetWindowProperty(
            display,
            window,
            atom,
            0,
            length,
            0,
            0,  # AnyPropertyType
            ctypes.byref(actual_type),
            ctypes.byref(actual_format),
            ctypes.byref(nitems),
            ctypes.byref(bytes_after),
            ctypes.byref(data),
        )
    except Exception:
        return None
    if status != 0 or not data:
        return None
    try:
        fmt = int(actual_format.value)
        count = int(nitems.value)
        if fmt == 8:
            return fmt, ctypes.string_at(data, count)
        if fmt == 32:
            values = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))
            return fmt, [int(values[index]) for index in range(count)]
        return fmt, b""
    finally:
        try:
            x11.XFree(ctypes.cast(data, ctypes.c_void_p))
        except Exception:
            pass


def _x11_window_pid(x11, display, window: int) -> int | None:
    """``_NET_WM_PID`` of ``window``, or ``None`` when it publishes none."""
    if not window:
        return None
    prop = _x11_window_property(x11, display, window, _NET_WM_PID, length=1)
    if not prop or prop[0] != 32 or not prop[1]:
        return None
    return int(prop[1][0])


def _x11_window_class(x11, display, window: int) -> str | None:
    """``WM_CLASS`` of ``window`` (the class half), or ``None``."""
    if not window:
        return None
    prop = _x11_window_property(x11, display, window, _WM_CLASS)
    if not prop or prop[0] != 8:
        return None
    parts = [part for part in bytes(prop[1]).split(b"\0") if part]
    if not parts:
        return None
    # WM_CLASS is (instance, class); the class half is the stable rule id.
    return parts[-1].decode("utf-8", "replace").strip().lower() or None


def _x11_foreground_window(x11, display) -> tuple[str | None, int | None]:
    """``(WM_CLASS, pid)`` of the focused X11 window (``None`` when unknown)."""
    window = _x11_focused_window(x11, display)
    if not window:
        return None, None
    return _x11_window_class(x11, display, window), _x11_window_pid(x11, display, window)


def _read_lines(path: Path) -> list[str]:
    """The lines of a file shared with other programs, to be written back.

    Bytes that are not UTF-8, and all line breaks but the usual ones, stay
    within the lines, so that a rewrite does not change them.
    """
    text = path.read_bytes().decode("utf-8", "surrogateescape")
    return text.removesuffix("\n").split("\n") if text else []


def _write_text_atomic(target: Path, text: str) -> None:
    """Replace ``target`` without ever leaving a half-written config file."""
    # Dotfile managers symlink these files; replacing the link would detach it.
    target = Path(os.path.realpath(target))
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if target.exists():
            shutil.copymode(target, tmp_name)
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            Path(tmp_name).unlink(missing_ok=True)


def update_ini_section(target: Path, section_header: str, updates: dict[str, str]) -> None:
    """Merge ``updates`` into one INI section atomically.

    These files (``gtk-3.0/settings.ini``, ``gtk-4.0/settings.ini``,
    ``kdeglobals``, ``kcminputrc``) are shared with every other GTK/KDE app, so
    the rewrite goes through a temp file + ``os.replace``: an interrupted write
    must never truncate the user's desktop configuration.
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = _read_lines(target) if target.exists() else []
    header_index = next(
        (index for index, line in enumerate(lines) if line.strip() == section_header),
        None,
    )
    if header_index is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(section_header)
        header_index = len(lines) - 1

    i = header_index + 1
    keys = {k.strip() for k in updates}
    while i < len(lines) and not lines[i].startswith("["):
        # GKeyFile and KConfig both allow spaces around "=".
        key, separator, _value = lines[i].partition("=")
        if separator and key.strip() in keys:
            lines.pop(i)
        else:
            i += 1
    lines[i:i] = [f"{k}={v}" for k, v in updates.items()]
    _write_text_atomic(target, "\n".join(lines) + "\n")


def _remove_flatpak_cursor_grants() -> None:
    """Delete our grants from the user's global Flatpak override.

    ``flatpak override --nofilesystem`` would instead record a deny that also
    takes these directories away from applications that ask for them.
    """
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    user_dir = Path(os.environ.get("FLATPAK_USER_DIR") or data_home / "flatpak")
    target = user_dir / "overrides" / "global"
    if not target.is_file():
        return
    ours = {f"{path}:ro" for path in _FLATPAK_CURSOR_PATHS}
    lines = []
    section = ""
    for line in _read_lines(target):
        if line.startswith("["):
            section = line.strip()
        key, separator, value = line.partition("=")
        if section == "[Context]" and separator and key.strip() == "filesystems":
            ending = "\r" if value.endswith("\r") else ""  # of a CRLF file
            kept = [item for item in value.removesuffix("\r").split(";") if item and item not in ours]
            if not kept:
                continue
            line = f"filesystems={';'.join(kept)};{ending}"
        lines.append(line)
    _write_text_atomic(target, "\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Legacy module-level API used by the release UI (restored from v1.0.1).
# Backend-backed calls delegate lazily through platforms.factory to avoid an
# import cycle at module load time.
# ---------------------------------------------------------------------------
def _backend():
    """Return the active platform backend (lazy: avoids an import cycle)."""
    from .factory import get_backend

    return get_backend()


# The UI asks these four on every platform. On Windows the tools they need are
# absent, so they just report False; hence LinuxBackend, not _backend().
def is_flatpak_override_supported() -> bool:
    return LinuxBackend().is_flatpak_override_supported()


def is_flatpak_cursor_override_enabled() -> bool:
    return LinuxBackend().is_flatpak_cursor_override_enabled()


def set_flatpak_cursor_override(enabled: bool) -> tuple[bool, str]:
    return LinuxBackend().set_flatpak_cursor_override(enabled)


def is_gnome_shortcut_registered() -> bool:
    return LinuxBackend().is_gnome_shortcut_registered()


def apply_theme(theme_id: str, size: int) -> tuple[bool, list[str]]:
    return _backend().apply_theme(theme_id, size)


def reset_to_default(size: int = 24) -> tuple[bool, list[str]]:
    return _backend().reset_to_default(size)


def supports_desktop_cursor_preview() -> bool:
    return _backend().supports_desktop_cursor_preview()


def current_cursor_theme() -> dict[str, Any]:
    return _backend().current_cursor_theme()


def restore_cursor_theme(snapshot: dict[str, Any]) -> tuple[bool, list[str]]:
    return _backend().restore_cursor_theme(snapshot)


def build_cli_command(args: str, entry_script: Path | None = None) -> str:
    return _backend().build_cli_command(args, entry_script)


def can_listen_global_mouse_clicks() -> tuple[bool, str]:
    return _backend().can_listen_global_mouse_clicks()


def detect_gnome_tray_support() -> tuple[bool, str]:
    return _backend().detect_tray_support()


def foreground_app_id() -> str | None:
    return _backend().foreground_app_id()


def set_pack_shortcut(
    theme_id: str, shortcut: str, name: str = "", entry_script: Path | None = None
) -> tuple[bool, str]:
    return _backend().set_pack_shortcut(theme_id, shortcut, name, entry_script)


def remove_pack_shortcut(theme_id: str) -> tuple[bool, str]:
    return _backend().remove_pack_shortcut(theme_id)


def is_autostart_enabled() -> bool:
    return _backend().is_autostart_enabled()


def ensure_autostart_functional() -> tuple[bool, str]:
    return _backend().ensure_autostart_functional()


def set_autostart_enabled(enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]:
    return _backend().set_autostart_enabled(enabled, entry_script)


def is_desktop_launcher_installed() -> bool:
    return _backend().is_desktop_launcher_installed()


def set_desktop_launcher_installed(enabled: bool, entry_script: Path | None = None) -> tuple[bool, str]:
    return _backend().set_desktop_launcher_installed(enabled, entry_script)


def appimage_launcher_entry() -> Path | None:
    """The desktop entry the AppImage's AppRun or the launcher toggle wrote.

    Flatpak installs and removes its own launcher, so a sandboxed build
    never has one of ours to show or remove.
    """
    if IS_FLATPAK:
        return None
    entry = LinuxBackend.USER_APP_DESKTOP
    return entry if entry.is_file() else None


def remove_appimage_launcher(*, remove_data: bool = False) -> tuple[bool, str]:
    """Remove the launcher files this app created — never the AppImage.

    Deletes the menu entry, its icon and the autostart entry. With
    ``remove_data`` the settings, backups and cache go as well; imported
    themes and the AppImage file itself always stay.
    """
    if IS_FLATPAK:
        return False, tr("launcher_flatpak_managed")
    removed = False
    try:
        entry = LinuxBackend.USER_APP_DESKTOP
        if entry.exists():
            entry.unlink()
            removed = True
        icon = LinuxBackend.XDG_DATA_HOME / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
        if icon.is_file():
            icon.unlink()
            removed = True
        autostart = LinuxBackend.AUTOSTART_FILE
        if autostart.exists():
            autostart.unlink()
            removed = True
        if remove_data:
            cache = user_dir("XDG_CACHE_HOME", LinuxBackend.HOME / ".cache") / APP_SLUG
            for path in (LinuxBackend.XDG_CONFIG_HOME / APP_SLUG, cache):
                if path.is_dir():
                    shutil.rmtree(path)
                    removed = True
    except OSError as exc:
        return False, str(exc)
    if not removed:
        return False, tr("uninstall_launcher_missing")
    if shutil.which("update-desktop-database"):
        try:
            subprocess.run(
                ["update-desktop-database", str(LinuxBackend.USER_APP_DESKTOP.parent)],
                timeout=2.0,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    return True, tr("uninstall_launcher_done")


def session_display_info() -> tuple[str, str]:
    return _backend().session_display_info()


def supports_global_shortcut() -> bool:
    return _backend().supports_global_shortcut()


def register_gnome_custom_shortcut(
    accel: str = "<Primary><Alt>r", entry_script: Path | None = None
) -> tuple[bool, str]:
    return _backend().set_global_shortcut(accel, entry_script)


def unregister_gnome_custom_shortcut() -> tuple[bool, str]:
    return _backend().remove_global_shortcut()


class GlobalMouseClickListener:
    """Polls X11 pointer button mask via libX11 to detect global mouse clicks."""

    _BUTTON_MASK = 0x100 | 0x200 | 0x400 | 0x800 | 0x1000  # Buttons 1–5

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
        # Its own event: a thread that is slow to stop must not go on with the next one's.
        self._thread = threading.Thread(target=self._run, args=(self._stop_event,), daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=0.3)
        self._thread = None
        self._stop_event = None

    def _run(self, stop_event: threading.Event) -> None:
        import ctypes

        try:
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XQueryPointer.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_uint),
            ]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        except Exception:
            return

        display = x11.XOpenDisplay(None)
        if not display:
            return

        root = x11.XDefaultRootWindow(display)
        root_ret = ctypes.c_ulong()
        child_ret = ctypes.c_ulong()
        rx, ry, wx, wy = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        mask = ctypes.c_uint()
        # The first successful query establishes the baseline.  This ignores a
        # button already held at startup without losing the first fresh press
        # when the mouse is initially released.
        prev_pressed: int | None = None

        try:
            while not stop_event.is_set():
                if x11.XQueryPointer(
                    display,
                    root,
                    ctypes.byref(root_ret),
                    ctypes.byref(child_ret),
                    ctypes.byref(rx),
                    ctypes.byref(ry),
                    ctypes.byref(wx),
                    ctypes.byref(wy),
                    ctypes.byref(mask),
                ):
                    pressed = mask.value & self._BUTTON_MASK
                    if prev_pressed is None:
                        prev_pressed = pressed
                    else:
                        # A second button can be pressed while another is held;
                        # compare masks rather than just "some button is down".
                        if pressed & ~prev_pressed:
                            try:
                                self._on_click()
                            except Exception:
                                # A UI callback must not kill the global listener.
                                pass
                        prev_pressed = pressed
                stop_event.wait(0.025)
        finally:
            x11.XCloseDisplay(display)
