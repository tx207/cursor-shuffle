"""Behaviour that differs between Linux desktops, sessions and packagings.

Every system command is faked: these tests pin which commands and files each
desktop needs, not that a real desktop reacts to them.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from cursor_shuffle.platforms import linux as pb
from cursor_shuffle.app import run_headless_cli
from cursor_shuffle.core.host_env import FORCED_QPA_MARKER, restore_host_environment
from cursor_shuffle.core.randomizer import default_settings
from cursor_shuffle.ui.main_window import MainWindow
from cursor_shuffle.cursors.xcursor import get_system_theme_dirs

ROOT = Path(__file__).resolve().parents[2]
BASH = None if sys.platform == "win32" else shutil.which("bash")

_SESSION_VARS = (
    "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "NIRI_SOCKET", "SWAYSOCK",
    "WAYLAND_DISPLAY", "XCURSOR_SIZE", "XCURSOR_THEME", "XDG_SESSION_TYPE",
)


@contextmanager
def linux_session(desktop: str, *tools: str, env: dict | None = None, reply=None):
    """A backend on a pretend desktop with only ``tools`` installed."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        backend = pb.LinuxBackend()
        calls: list[list[str]] = []

        def fake_run(args, timeout=5.0):
            calls.append(list(args))
            answer = reply(args) if reply else None
            return (True, "") if answer is None else answer

        with (
            patch.dict(os.environ),
            patch.object(pb, "IS_FLATPAK", False),
            patch.object(backend, "HOME", root),
            patch.object(backend, "XDG_CONFIG_HOME", root / "config"),
            patch.object(backend, "XDG_DATA_HOME", root / "data"),
            patch.object(backend, "desktop_environment", return_value=desktop),
            patch.object(backend, "run", side_effect=fake_run),
            patch.object(pb, "get_user_theme_dirs", return_value=(root / "data" / "icons",)),
            patch.object(pb, "get_system_theme_dirs", return_value=()),
            patch.object(pb, "scan_themes", return_value=[]),
            patch.object(
                pb.shutil, "which",
                side_effect=lambda name: f"/usr/bin/{name}" if name in tools else None,
            ),
        ):
            for name in _SESSION_VARS:
                os.environ.pop(name, None)
            os.environ.update(env or {})
            yield backend, calls, root


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class CinnamonAndMateTests(unittest.TestCase):
    CASES = (
        ("x-cinnamon cinnamon", "org.cinnamon.desktop.interface"),
        ("mate mate", "org.mate.peripherals-mouse"),
    )

    def test_apply_and_reset_use_the_desktops_own_schema(self) -> None:
        for desktop, schema in self.CASES:
            with self.subTest(desktop=desktop), linux_session(desktop, "gsettings") as (backend, calls, _):
                ok, errors = backend.apply_theme("Demo", 32)
                self.assertTrue(ok, errors)
                for store in (schema, "org.gnome.desktop.interface"):
                    self.assertIn(["gsettings", "set", store, "cursor-theme", "Demo"], calls)
                    self.assertIn(["gsettings", "set", store, "cursor-size", "32"], calls)
                calls.clear()
                backend.reset_to_default(24)
                self.assertIn(["gsettings", "reset", schema, "cursor-theme"], calls)
                self.assertIn(["gsettings", "reset", schema, "cursor-size"], calls)

    def test_snapshot_reads_the_desktops_own_schema(self) -> None:
        for desktop, schema in self.CASES:
            def reply(args, schema=schema):
                theme, size = ("'Bibata'", "32") if args[2] == schema else ("'Adwaita'", "24")
                return True, theme if args[-1] == "cursor-theme" else size

            with self.subTest(desktop=desktop), linux_session(desktop, "gsettings", reply=reply) as (backend, _, _):
                self.assertEqual(backend.current_cursor_theme(), {"theme": "Bibata", "size": 32})

    def test_gnome_only_writes_gnome_keys(self) -> None:
        with linux_session("ubuntu:gnome ubuntu", "gsettings") as (backend, calls, _):
            backend.apply_theme("Demo", 24)
        schemas = {call[2] for call in calls if call[0] == "gsettings"}
        self.assertEqual(schemas, {"org.gnome.desktop.interface"})


class KdePlasmaTests(unittest.TestCase):
    TOOLS = ("plasma-apply-cursortheme", "dbus-send")

    def test_apply_writes_config_and_notifies_kwin(self) -> None:
        state: dict[str, bool] = {}
        with linux_session("kde plasma", *self.TOOLS) as (backend, calls, root):
            kcminput = root / "config" / "kcminputrc"

            def fake_run(args, timeout=5.0):
                calls.append(list(args))
                if args[0] == "plasma-apply-cursortheme":
                    state["config_existed"] = kcminput.exists()
                    return False, "could not open display"
                return True, ""

            backend.run.side_effect = fake_run
            ok, errors = backend.apply_theme("Demo", 32)
            text = kcminput.read_text(encoding="utf-8")
        self.assertTrue(ok)
        # The config write is what matters; a failing helper is not reported.
        self.assertEqual(errors, [])
        # The helper is a no-op when the config already names the theme, and
        # it has no option that sets the size.
        self.assertFalse(state["config_existed"])
        self.assertIn(["plasma-apply-cursortheme", "Demo"], calls)
        self.assertIn("cursorTheme=Demo", text)
        self.assertIn("cursorSize=32", text)
        self.assertTrue(any("org.kde.KGlobalSettings.notifyChange" in call for call in calls))

    def test_cursor_theme_left_in_the_icon_theme_key_is_removed(self) -> None:
        with linux_session("kde plasma", *self.TOOLS) as (backend, _, root):
            (root / "data" / "icons" / "Demo" / "cursors").mkdir(parents=True)
            kdeglobals = _write(root / "config" / "kdeglobals", "[Icons]\nTheme=Demo\n[KDE]\nx=1\n")
            backend.apply_theme("Demo", 24)
            text = kdeglobals.read_text(encoding="utf-8")
        self.assertNotIn("Theme=Demo", text)
        self.assertIn("x=1", text)

    def test_real_icon_theme_is_kept_and_never_written(self) -> None:
        with linux_session("kde plasma", *self.TOOLS) as (backend, _, root):
            icons = root / "data" / "icons" / "Papirus"
            (icons / "cursors").mkdir(parents=True)
            _write(icons / "index.theme", "[Icon Theme]\nDirectories=48x48/apps\n")
            kdeglobals = _write(root / "config" / "kdeglobals", "[Icons]\nTheme=Papirus\n")
            backend.apply_theme("Demo", 24)
            backend.reset_to_default(24)
            self.assertEqual(kdeglobals.read_text(encoding="utf-8"), "[Icons]\nTheme=Papirus\n")

    def test_reset_removes_the_keys_without_the_helper(self) -> None:
        with linux_session("kde plasma", *self.TOOLS) as (backend, calls, root):
            kcminput = _write(root / "config" / "kcminputrc", "[Mouse]\ncursorTheme=Demo\nother=1\n")
            ok, errors = backend.reset_to_default(24)
            text = kcminput.read_text(encoding="utf-8")
        self.assertTrue(ok, errors)
        self.assertEqual(text, "[Mouse]\nother=1\n")
        self.assertFalse(any(call[0] == "plasma-apply-cursortheme" for call in calls))
        self.assertTrue(any("org.kde.KGlobalSettings.notifyChange" in call for call in calls))

    def test_snapshot_prefers_kde_config_over_gsettings(self) -> None:
        def reply(args):
            return True, "'Adwaita'" if args[-1] == "cursor-theme" else "24"

        with linux_session("kde plasma", "gsettings", reply=reply) as (backend, _, root):
            _write(root / "config" / "kcminputrc", "[Mouse]\ncursorTheme=Breeze\ncursorSize=36\n")
            self.assertEqual(backend.current_cursor_theme(), {"theme": "Breeze", "size": 36})

    def test_helper_can_find_user_themes(self) -> None:
        backend = pb.LinuxBackend()
        done = SimpleNamespace(returncode=0, stdout="", stderr="")
        with (
            patch.dict(os.environ),
            patch.object(pb, "IS_FLATPAK", False),
            patch.object(backend, "XDG_DATA_HOME", Path("/data")),
            patch.object(pb.subprocess, "run", return_value=done) as spawned,
        ):
            os.environ.pop("XCURSOR_PATH", None)
            backend.run(["plasma-apply-cursortheme", "Demo"])
            search = spawned.call_args.kwargs["env"]["XCURSOR_PATH"]
            backend.run(["gsettings", "get", "a", "b"])
            self.assertNotIn("XCURSOR_PATH", spawned.call_args.kwargs["env"])
        self.assertTrue(search.startswith(f"{Path('/data') / 'icons'}:"), search)
        self.assertIn("/usr/share/icons", search)


class OtherDesktopTests(unittest.TestCase):
    def test_xfce_snapshot_prefers_xfconf(self) -> None:
        def reply(args):
            if args[0] == "xfconf-query":
                return True, "Vanta" if args[-1].endswith("Name") else "48"
            return True, "'Adwaita'"

        with linux_session("xfce xfce", "gsettings", "xfconf-query", reply=reply) as (backend, _, _):
            self.assertEqual(backend.current_cursor_theme(), {"theme": "Vanta", "size": 48})

    def test_sway_is_told_to_change_its_pointer(self) -> None:
        with linux_session("sway", "swaymsg", env={"SWAYSOCK": "/run/sway.sock"}) as (backend, calls, _):
            ok, errors = backend.apply_theme("My Theme", 32)
            backend.reset_to_default(24)
        self.assertTrue(ok, errors)
        self.assertIn(["swaymsg", 'seat * xcursor_theme "My Theme" 32'], calls)
        self.assertIn(["swaymsg", 'seat * xcursor_theme "default" 24'], calls)

    def test_compositors_with_their_own_cursor_are_reported(self) -> None:
        for desktop, name, env in (
            ("cosmic cosmic", "COSMIC", {}),
            ("niri", "niri", {"NIRI_SOCKET": "/run/niri.sock"}),
        ):
            with self.subTest(desktop=desktop), linux_session(desktop, env=env) as (backend, _, _):
                ok, errors = backend.apply_theme("Demo", 24)
                self.assertTrue(ok)
                self.assertTrue(any(name in error for error in errors), errors)
                self.assertFalse(backend.supports_desktop_cursor_preview())


class ShortcutAndIdleTests(unittest.TestCase):
    def test_shortcut_needs_a_running_media_keys_service(self) -> None:
        for owned in (True, False):
            def reply(args, owned=owned):
                return True, f"({str(owned).lower()},)"

            with self.subTest(owned=owned), linux_session("kde", "gsettings", "gdbus", reply=reply) as (backend, _, _):
                self.assertEqual(backend.supports_global_shortcut(), owned)

    def test_shortcut_support_without_a_bus_query(self) -> None:
        for desktop, expected in (("ubuntu:gnome", True), ("budgie:gnome", True), ("kde", False), ("xfce", False)):
            with self.subTest(desktop=desktop), linux_session(desktop, "gsettings") as (backend, _, _):
                self.assertEqual(backend.supports_global_shortcut(), expected)
        # The Flatpak bus proxy hides the service, so the bus is not consulted.
        with linux_session("gnome", "gsettings", "gdbus") as (backend, calls, _):
            with patch.object(pb, "IS_FLATPAK", True):
                self.assertTrue(backend.supports_global_shortcut())
            self.assertEqual(calls, [])

    def test_gnome_idle_time_comes_from_mutter(self) -> None:
        def reply(args):
            return True, "(uint64 90500,)"

        with linux_session("gnome", "gdbus", env={"WAYLAND_DISPLAY": "wayland-0"}, reply=reply) as (backend, _, _):
            self.assertEqual(backend.idle_seconds(), 90.5)
            self.assertTrue(backend.idle_supported())

    def test_xprintidle_is_only_trusted_on_x11(self) -> None:
        def reply(args):
            return True, "12000"

        with linux_session("kde", "xprintidle", env={"WAYLAND_DISPLAY": "wayland-0"}, reply=reply) as (backend, _, _):
            self.assertIsNone(backend.idle_seconds())
            self.assertFalse(backend.idle_supported())
        with linux_session("kde", "xprintidle", env={"XDG_SESSION_TYPE": "x11"}, reply=reply) as (backend, _, _):
            self.assertEqual(backend.idle_seconds(), 12.0)


class FrozenLaunchCommandTests(unittest.TestCase):
    def test_appimage_commands_point_at_the_appimage_file(self) -> None:
        backend = pb.LinuxBackend()
        with tempfile.TemporaryDirectory() as tmp:
            appdir = Path(tmp) / ".mount_abc"
            inside = appdir / "usr" / "bin" / "cursor-shuffle"
            image = str(Path(tmp) / "Cursor_Shuffle.AppImage")
            with (
                patch.dict(os.environ, {"APPDIR": str(appdir), "APPIMAGE": image}),
                patch.object(pb, "IS_FLATPAK", False),
                patch.object(sys, "frozen", True, create=True),
            ):
                with patch.object(sys, "executable", str(inside)):
                    command = backend.build_cli_command("--random")
                self.assertIn("Cursor_Shuffle.AppImage", command)
                self.assertNotIn(".mount_abc", command)
                # APPIMAGE inherited from some other AppImage is not ours.
                with patch.object(sys, "executable", str(Path(tmp) / "opt" / "cursor-shuffle")):
                    self.assertNotIn("AppImage", backend.build_cli_command("--random"))


class SourceLaunchCommandTests(unittest.TestCase):
    @unittest.skipUnless(BASH, "needs bash")
    def test_desktop_entries_quote_the_path_of_the_app(self) -> None:
        with linux_session("gnome") as (backend, _, root):
            script = root / "100% \"my\" $apps `x` \\ it's" / "main.py"
            _write(script, "")
            for name, register in (
                ("autostart", backend.set_autostart_enabled), ("launcher", backend.set_desktop_launcher_installed),
            ):
                entry = root / f"{name}.desktop"
                with patch.multiple(backend, AUTOSTART_FILE=entry, USER_APP_DESKTOP=entry):
                    ok, message = register(True, script)
                self.assertTrue(ok, message)
                command = backend._read_ini_value(entry, "[Desktop Entry]", "Exec")
                # The file has its own escapes, and "%" starts a code; the rest is read like in a shell.
                command = command.replace("\\\\", "\\").replace("%%", "%")
                words = subprocess.run(
                    [BASH, "-c", f"printf '%s\\n' {command}"], capture_output=True, text=True, check=True,
                ).stdout.splitlines()
                self.assertEqual(words[:2], [sys.executable, str(script.resolve())])

    def test_copy_installed_with_pip_has_no_main_script(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(pb, "IS_FLATPAK", False),
            patch.object(pb, "__file__", str(Path(tmp) / "cursor_shuffle" / "platforms" / "linux.py")),
        ):
            command = pb.LinuxBackend().build_cli_command("--random")
        self.assertTrue(command.endswith(" -m cursor_shuffle --random"), command)
        done = subprocess.run(
            [sys.executable, "-m", "cursor_shuffle", "--version"], cwd=ROOT, capture_output=True, text=True,
        )
        self.assertIn("Cursor Shuffle", done.stdout, done.stderr)


class HostEnvironmentTests(unittest.TestCase):
    def _bundle_env(self) -> dict[str, str]:
        return {
            "LD_LIBRARY_PATH": "/tmp/bundle",
            "LD_LIBRARY_PATH_ORIG": "/opt/lib",
            "QT_PLUGIN_PATH": "/tmp/bundle/PySide6/Qt/plugins",
            "QT_QPA_PLATFORM": "xcb",
            FORCED_QPA_MARKER: "1",
            "PATH": "/usr/bin",
        }

    @contextmanager
    def _frozen(self):
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "_MEIPASS", "/tmp/bundle", create=True),
        ):
            yield

    def test_bundle_variables_are_removed(self) -> None:
        env = self._bundle_env()
        with self._frozen():
            restore_host_environment(env)
        self.assertEqual(env, {"LD_LIBRARY_PATH": "/opt/lib", "PATH": "/usr/bin"})

    def test_values_chosen_by_the_user_survive(self) -> None:
        env = {"QT_QPA_PLATFORM": "wayland", "QT_PLUGIN_PATH": "/opt/qt/plugins"}
        expected = dict(env)
        with self._frozen():
            restore_host_environment(env)
        self.assertEqual(env, expected)

    def test_source_runs_are_left_alone(self) -> None:
        env = self._bundle_env()
        restore_host_environment(env)
        self.assertEqual(env, self._bundle_env())

    @unittest.skipUnless(BASH, "needs bash")
    def test_apprun_marks_only_the_platform_it_forced(self) -> None:
        script = (ROOT / "packaging" / "linux" / "build-appimage.sh").read_text(encoding="utf-8")
        apprun = script.split("cat > \"$APPDIR/AppRun\" <<'EOF'\n", 1)[1].split("\nEOF\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "AppRun", apprun)
            binary = _write(
                root / "usr" / "bin" / "cursor-shuffle",
                f'#!/bin/sh\necho "$QT_QPA_PLATFORM:${{{FORCED_QPA_MARKER}:-}}"\n',
            )
            binary.chmod(0o755)

            def launch(**env: str) -> str:
                return subprocess.run(
                    [BASH, str(root / "AppRun")], env={"PATH": os.environ["PATH"], **env},
                    capture_output=True, text=True, check=True,
                ).stdout.strip()

            self.assertEqual(launch(), "xcb:1")
            self.assertEqual(launch(QT_QPA_PLATFORM="wayland"), "wayland:")
            self.assertEqual(launch(QT_QPA_PLATFORM="wayland", **{FORCED_QPA_MARKER: "1"}), "wayland:")

            # The menu entry is written for the user's launches, not for the
            # background commands of the tray agent.
            appimage = _write(root / "Cursor.AppImage", "")
            appimage.chmod(0o755)
            _write(root / "usr/share/icons/hicolor/scalable/apps/io.github.tx207.cursor-shuffle.svg", "<svg/>")
            entry = root / "data/applications/io.github.tx207.cursor-shuffle.desktop"
            installed = {"APPIMAGE": str(appimage), "XDG_DATA_HOME": str(root / "data"), "HOME": tmp}
            launch(**installed, CURSOR_SHUFFLE_FROM_AGENT="1")
            self.assertFalse(entry.exists())
            launch(**installed)
            self.assertTrue(entry.exists())


class GnomeShortcutTests(unittest.TestCase):
    def test_shortcuts_as_people_write_them(self) -> None:
        for written, expected in (
            ("<Primary><Alt>r", "<Primary><Alt>r"), ("Ctrl+Alt+R", "<Primary><Alt>r"), ("Meta+R", "<Super>r"),
            ("ctrl + Shift + PgUp", "<Primary><Shift>Page_Up"), ("Ctrl++", "<Primary>plus"), ("F12", "F12"),
            ("Ctrl+Page_Up", "<Primary>Page_Up"), ("Ctrl+Plus", "<Primary>plus"),
            # A typing mistake, or a key that is needed for typing.
            ("Ctr+R", ""), ("Ctrl+", ""), ("R", ""), ("Shift+R", ""), ("Space", ""), ("Ctrl+F99", ""),
        ):
            self.assertEqual(pb.LinuxBackend._gnome_shortcut(written), expected, written)

    def test_stored_shortcuts_are_shown_the_way_they_are_pressed(self) -> None:
        for stored, shown in (
            ("<Primary><Alt>r", "Ctrl+Alt+R"), ("<Super>F5", "Meta+F5"), ("Ctrl+Alt+R", "Ctrl+Alt+R"),
            ("<Control><Shift>Page_Up", "Ctrl+Shift+PgUp"), ("<Alt>plus", "Alt++"), ("<Alt>space", "Alt+Space"),
        ):
            # The field that shows it adjusts the case.
            self.assertEqual(pb.readable_shortcut(stored).lower(), shown.lower())
            self.assertTrue(pb.LinuxBackend._gnome_shortcut(shown))

    def test_nothing_is_registered_for_a_shortcut_with_a_mistake(self) -> None:
        with linux_session("gnome", "gsettings") as (backend, calls, _):
            ok, message = backend.set_global_shortcut("Ctr+R")
        self.assertFalse(ok)
        self.assertIn("Ctr+R", message)
        self.assertEqual(calls, [])


@unittest.skipIf(sys.platform == "win32", "symlinks need privileges")
class DefaultThemeTests(unittest.TestCase):
    """Programs that do not ask the desktop use the cursors of the theme ``default``."""

    @staticmethod
    def _theme(folder: Path) -> Path:
        _write(folder / "cursors" / "left_ptr", "x")
        _write(folder / "index.theme", "[Icon Theme]\nInherits=Adwaita\n")
        return folder

    def _apply(self, backend, *themes: Path) -> None:
        for theme in themes:
            with patch.object(pb, "scan_themes", return_value=[{"id": theme.name, "path": str(theme)}]):
                ok, errors = backend.apply_theme(theme.name, 24)
            self.assertTrue(ok, errors)

    def test_theme_with_a_name_that_programs_would_split(self) -> None:
        # libXcursor and libwayland-cursor split "Inherits" at spaces and commas.
        for name, elsewhere in (("Noir White", False), ("Kem, v2", False), ("Noir White", True)):
            with self.subTest(name, elsewhere=elsewhere), linux_session("sway") as (backend, _, root):
                icons = root / "data" / "icons"
                theme = self._theme((root / "usr" if elsewhere else icons) / name)
                default = icons / "default"
                self._apply(backend, theme)
                self.assertTrue((default / "cursors" / "left_ptr").samefile(theme / "cursors" / "left_ptr"))
                self.assertEqual(backend.current_cursor_theme()["theme"], name)

                self._apply(backend, self._theme(icons / "Plain"))
                self.assertEqual([path.name for path in default.iterdir()], ["index.theme"])
                self.assertEqual(backend.current_cursor_theme()["theme"], "Plain")

                self._apply(backend, theme)
                backend.reset_to_default(24)
                self.assertEqual([path.name for path in default.iterdir()], ["index.theme"])
                self.assertEqual(backend.current_cursor_theme(), {})
                self.assertTrue((theme / "cursors" / "left_ptr").is_file())

    def test_links_that_the_user_made(self) -> None:
        for link, target in (("default", "Old"), ("default/cursors", "../Old/cursors")):
            with self.subTest(link), linux_session("sway") as (backend, _, root):
                icons = root / "data" / "icons"
                old, new = self._theme(icons / "Old"), self._theme(icons / "New")
                (icons / link).parent.mkdir(exist_ok=True)
                (icons / link).symlink_to(target)
                self.assertEqual(backend.current_cursor_theme()["theme"], "Old")
                backend.reset_to_default(24)
                self.assertTrue((icons / link).is_symlink())

                self._apply(backend, new)
                self.assertEqual(backend.current_cursor_theme()["theme"], "New")
                self.assertFalse(os.path.lexists(icons / "default" / "cursors"))
                index = (old / "index.theme").read_text(encoding="utf-8")
                self.assertEqual(index, "[Icon Theme]\nInherits=Adwaita\n")

    def test_cursors_of_the_users_own_default_theme_are_kept(self) -> None:
        with linux_session("sway") as (backend, _, root):
            icons = root / "data" / "icons"
            own = _write(icons / "default" / "cursors" / "left_ptr", "mine")
            self._apply(backend, self._theme(icons / "Noir White"))
            backend.reset_to_default(24)
            self.assertEqual(own.read_text(encoding="utf-8"), "mine")

    def test_first_installed_theme_of_a_list_is_the_current_one(self) -> None:
        with linux_session("sway") as (backend, _, root):
            index = root / "data" / "icons" / "default" / "index.theme"
            for inherits, expected in (("Missing, Bibata;Adwaita", "Bibata"), ("Missing,Gone", "Missing")):
                self._theme(root / "data" / "icons" / "Bibata")
                _write(index, f"[Icon Theme]\nInherits={inherits}\n")
                self.assertEqual(backend.current_cursor_theme()["theme"], expected)


class SharedFileTests(unittest.TestCase):
    def test_rewriting_a_file_keeps_everything_else(self) -> None:
        # Not UTF-8, line breaks that only Python sees, and lines from Windows.
        rest = b"[Other]\nname=caf\xe9\nx=a\x0cb\xc2\x85c\n[Settings]\r\ngtk-theme-name=X\r\n"
        with linux_session("gnome") as (backend, _, root):
            settings, resources = root / "config" / "gtk-3.0" / "settings.ini", root / ".Xresources"
            settings.parent.mkdir(parents=True)
            settings.write_bytes(rest)
            resources.write_bytes(b"xterm*title: caf\xe9\n")
            backend.apply_theme("Demo", 32)
            self.assertEqual(settings.read_bytes(), rest + b"gtk-cursor-theme-name=Demo\ngtk-cursor-theme-size=32\n")
            self.assertIn(b"title: caf\xe9\nXcursor.theme: Demo\n", resources.read_bytes())
            backend.reset_to_default(24)
            self.assertEqual(settings.read_bytes(), rest)
            self.assertEqual(resources.read_bytes(), b"xterm*title: caf\xe9\n")

    def test_removing_flatpak_grants_keeps_crlf_line_endings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"FLATPAK_USER_DIR": tmp}):
            override = Path(tmp) / "overrides" / "global"
            override.parent.mkdir()
            override.write_bytes(
                b"[Context]\r\nfilesystems=~/.icons:ro;xdg-data/icons:ro;xdg-download;\r\nshared=network;\r\n"
            )
            pb._remove_flatpak_cursor_grants()
            self.assertEqual(
                override.read_bytes(),
                b"[Context]\r\nfilesystems=xdg-download;\r\nshared=network;\r\n",
            )

    def test_theme_names_with_quotes_survive_dconf(self) -> None:
        stored: list[str] = []
        name = "Kem's \\ theme"
        with (
            linux_session("gnome", "dconf", reply=lambda args: (True, stored[0]) if args[1] == "read" else None)
            as (backend, calls, _),
            patch.object(pb, "IS_FLATPAK", True),
        ):
            backend.apply_theme(name, 24)
            stored.extend(call[3] for call in calls if call[2].endswith("cursor-theme"))
            self.assertEqual(stored, ["'Kem\\'s \\\\ theme'"])
            self.assertEqual(backend._gsettings_cursor("gnome")[0], name)

    @unittest.skipIf(sys.platform == "win32", "symlinks need privileges")
    def test_symlinked_config_stays_a_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = _write(Path(tmp) / "dotfiles" / "settings.ini", "[Settings]\n")
            link = Path(tmp) / "settings.ini"
            link.symlink_to(real)
            pb.update_ini_section(link, "[Settings]", {"gtk-cursor-theme-name": "Demo"})
            self.assertTrue(link.is_symlink())
            self.assertIn("Demo", real.read_text(encoding="utf-8"))

    def test_system_theme_dirs_follow_xdg_data_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "icons").mkdir()
            data_dirs = os.pathsep.join([tmp, str(Path(tmp) / "missing"), "relative"])
            with (
                patch.object(sys, "platform", "linux"),
                patch("cursor_shuffle.cursors.xcursor.IS_FLATPAK", False),
                patch.dict(os.environ, {"XDG_DATA_DIRS": data_dirs}),
            ):
                found = get_system_theme_dirs()
        self.assertEqual(found[0], Path("/usr/share/icons"))
        self.assertEqual(found[-1], Path(tmp) / "icons")
        self.assertEqual(len(found), len(set(found)))

    @unittest.skipUnless(BASH, "needs bash")
    def test_run_script_removes_a_half_built_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(ROOT / "run.sh", root / "run.sh")
            # No PySide6, and ``-m venv`` dies half way like Debian without
            # python3-venv does.
            fake = _write(
                root / "bin" / "python3",
                "#!/bin/sh\n"
                'if [ "$2" = venv ]; then mkdir -p "$3/bin"; : > "$3/bin/python"; '
                'chmod +x "$3/bin/python"; exit 1; fi\n'
                'case "$2" in *version_info*) exit 0;; esac\n'
                "exit 1\n",
            )
            fake.chmod(0o755)
            result = subprocess.run(
                [BASH, str(root / "run.sh")],
                env={"PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"},
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / ".venv").exists())

    @unittest.skipUnless(BASH and os.name == "posix", "needs a POSIX shell")
    def test_run_script_picks_a_newer_interpreter_than_python3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(ROOT / "run.sh", root / "run.sh")
            # Enterprise Linux 9: python3 is too old, python3.12 sits next to it.
            old = _write(root / "bin" / "python3", "#!/bin/sh\nexit 1\n")
            new = _write(
                root / "bin" / "python3.14",
                "#!/bin/sh\n"
                'if [ "$2" = venv ]; then echo venv-from-3.14 >&2; exit 1; fi\n'
                'case "$2" in *version_info*) exit 0;; esac\n'
                "exit 1\n",
            )
            for fake in (old, new):
                fake.chmod(0o755)
            result = subprocess.run(
                [BASH, str(root / "run.sh")],
                env={"PATH": f"{old.parent}{os.pathsep}{os.environ['PATH']}"},
                capture_output=True, text=True,
            )
            self.assertIn("venv-from-3.14", result.stderr)


class CliResultTests(unittest.TestCase):
    def _run(self, args, *, result=(True, []), ipc=(False, "")):
        backend = Mock()
        backend.apply_theme.return_value = result
        settings = default_settings()
        settings.update(active_theme="Old", size=24)
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("cursor_shuffle.app.get_backend", return_value=backend),
            patch("cursor_shuffle.app.send_ipc_command", return_value=ipc),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file") as save,
            patch("cursor_shuffle.app._find_theme", lambda theme_id: None if theme_id == "Missing" else {"id": theme_id}),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = run_headless_cli(args)
        self.applied = backend.apply_theme.call_args_list
        return code, out.getvalue().strip(), err.getvalue().strip(), save

    def test_failed_apply_and_resize_are_not_reported_as_done(self) -> None:
        for args in (["--apply", "Demo"], ["--size", "32"]):
            with self.subTest(args=args):
                code, out, err, save = self._run(args, result=(False, ["boom"]))
                self.assertEqual((code, out, err), (1, "", "APPLY_ERROR:boom"))
                save.assert_not_called()

    def test_a_warning_does_not_undo_a_successful_apply(self) -> None:
        code, out, err, save = self._run(["--apply", "Demo"], result=(True, ["partial"]))
        self.assertEqual((code, out, err), (0, "APPLIED:Demo", "APPLY_WARNING:partial"))
        save.assert_called_once()

    def test_a_theme_that_does_not_exist_is_not_applied(self) -> None:
        code, out, err, save = self._run(["--apply", "Missing"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Missing", err)
        self.assertEqual(self.applied, [])
        save.assert_not_called()

    def test_theme_and_size_together(self) -> None:
        for args in (["--apply", "Demo", "--size", "32"], ["--size", "32", "--apply", "Demo"]):
            code, out, err, save = self._run(args)
            self.assertEqual((code, out, err), (0, "APPLIED:Demo", ""))
            self.assertEqual([call.args for call in self.applied], [("Demo", 32)])
            self.assertEqual(save.call_args.args[0]["size"], 32)

    def test_failure_reported_by_the_running_window_sets_the_exit_code(self) -> None:
        for args, reply in (
            (["--apply", "Demo"], "APPLY_ERROR:Demo"),
            (["--size", "32"], "APPLY_ERROR:Old"),
            (["--shuffle-force"], "NOT_APPLIED"),
        ):
            with self.subTest(args=args):
                code, out, err, _ = self._run(args, ipc=(True, reply))
                self.assertEqual((code, out, err), (1, "", reply))


class _FakeSocket:
    def __init__(self, command: str) -> None:
        self.command = command.encode("utf-8")
        self.reply = b""

    def waitForReadyRead(self, _ms: int) -> bool:
        return True

    def readAll(self) -> bytes:
        return self.command

    def write(self, data: bytes) -> None:
        self.reply += data

    def flush(self) -> None:
        pass

    def disconnectFromServer(self) -> None:
        pass


class WindowBehaviourTests(unittest.TestCase):
    def _ipc(self, window, command: str) -> str:
        socket = _FakeSocket(command)
        window.ipc_server.hasPendingConnections.side_effect = [True, False]
        window.ipc_server.nextPendingConnection.return_value = socket
        MainWindow._on_ipc_connection(window)
        return socket.reply.decode("utf-8")

    def test_forced_shuffle_skips_the_cooldown_and_reports_failure(self) -> None:
        window = MagicMock(_default_mode=False, current_id="Old")
        window.randomize.return_value = False
        self.assertEqual(self._ipc(window, "RANDOM_FORCE"), "NOT_APPLIED")
        window.randomize.assert_called_once_with(trigger="force")
        with patch("cursor_shuffle.ui.scan_themes", return_value=[{"id": "Demo"}]):
            window._apply_by_id.return_value = False
            self.assertEqual(self._ipc(window, "APPLY:Demo"), "APPLY_ERROR:Demo")
            window._apply_by_id.return_value = True
            self.assertEqual(self._ipc(window, "APPLY:Demo"), "APPLIED:Demo")
            # Linux takes any name, and then shows no cursor at all.
            self.assertEqual(self._ipc(window, "APPLY:Missing"), "APPLY_ERROR:Missing")

    def test_window_answers_status_as_the_command_line_does(self) -> None:
        settings = default_settings()
        settings.update(active_theme="Demo", shuffle_triggers=["timer"], shuffle_bag=["A"])
        reply = self._ipc(MagicMock(settings=settings), "STATUS")
        with (
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(run_headless_cli(["--status"]), 0)
        self.assertEqual(json.loads(reply), json.loads(out.getvalue()))
        self.assertEqual(json.loads(reply)["active_theme"], "Demo")

    def test_idle_rotates_once_per_idle_period(self) -> None:
        window = SimpleNamespace(
            _default_mode=False,
            _idle_fired=False,
            settings={"shuffle_triggers": ["idle"], "idle_minutes": 1},
            randomize=Mock(),
        )
        readings = [70.0, 85.0, 100.0, 2.0, 61.0, None]
        with patch("cursor_shuffle.ui.main_window.idle_seconds", side_effect=readings):
            for _ in readings:
                MainWindow._check_schedule_and_idle(window)
        self.assertEqual(window.randomize.call_count, 2)

    def test_repeated_integration_warning_is_shown_once(self) -> None:
        window = MagicMock(_last_apply_warning="", _default_mode=False)

        def finish(errors):
            MainWindow._finish_apply(window, "Demo", 24, True, errors, False, "")

        finish(["partial"])
        finish(["partial"])
        self.assertEqual(window.show_toast.call_count, 1)
        finish([])
        finish(["partial"])
        self.assertEqual(window.show_toast.call_count, 2)




if __name__ == "__main__":
    unittest.main()
