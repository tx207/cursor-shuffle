"""Regression tests for restoring the operating-system default cursor."""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from threading import Event
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

# The GUI tests need the full Qt stack (QtWidgets plus the X11/OpenGL system
# libraries).  A missing Qt *package* and a Qt package whose shared libraries
# cannot load both have to skip, not error, so the Qt-free logic suite still
# runs on minimal machines and in containers.
try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from cursor_shuffle.app import run_headless_cli
from cursor_shuffle.platforms.linux import LinuxBackend
from cursor_shuffle.core.randomizer import default_settings
from cursor_shuffle.ui import MainWindow
from cursor_shuffle.platforms.windows import CANONICAL_TO_WIN, WindowsBackend
import cursor_shuffle.platforms.windows as windows_platform


class LinuxDefaultResetTests(unittest.TestCase):
    def test_reset_removes_overrides_but_preserves_library_and_other_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / ".config"
            data = root / ".local" / "share"
            icons = data / "icons"
            theme = icons / "Demo"
            theme.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")

            gtk = config / "gtk-3.0" / "settings.ini"
            gtk.parent.mkdir(parents=True)
            gtk.write_text(
                "[Settings]\n"
                "gtk-cursor-theme-name=Demo\n"
                "gtk-cursor-theme-size=16\n"
                "gtk-font-name=Sans 10\n",
                encoding="utf-8",
            )
            default_ini = icons / "default" / "index.theme"
            default_ini.parent.mkdir(parents=True)
            default_ini.write_text(
                "[Icon Theme]\nName=Default\nInherits=Demo\nComment=keep\n",
                encoding="utf-8",
            )
            kcminput = config / "kcminputrc"
            kcminput.write_text(
                "[Mouse]\ncursorTheme=Demo\ncursorSize=16\nother=value\n",
                encoding="utf-8",
            )
            xresources = root / ".Xresources"
            xresources.write_text(
                "Xcursor.theme: Demo\nXcursor.size: 16\nXft.dpi: 96\n",
                encoding="utf-8",
            )

            backend = LinuxBackend()
            commands: list[list[str]] = []

            def fake_run(args: list[str], timeout: float = 5.0) -> tuple[bool, str]:
                commands.append(args)
                return True, ""

            with (
                patch("cursor_shuffle.platforms.linux.IS_FLATPAK", False),
                patch.object(backend, "HOME", root),
                patch.object(backend, "XDG_CONFIG_HOME", config),
                patch.object(backend, "XDG_DATA_HOME", data),
                patch.object(backend, "desktop_environment", return_value="gnome kde hyprland"),
                patch.object(backend, "run", side_effect=fake_run),
                patch("cursor_shuffle.platforms.linux.get_user_theme_dirs", return_value=(icons,)),
                patch(
                    "cursor_shuffle.platforms.linux.shutil.which",
                    side_effect=lambda command: (
                        f"/usr/bin/{command}"
                        if command in {"gsettings", "plasma-apply-cursortheme", "hyprctl", "xrdb", "qdbus6"}
                        else None
                    ),
                ),
                patch.dict(
                    os.environ,
                    {
                        "HYPRLAND_INSTANCE_SIGNATURE": "sig",
                        "DISPLAY": ":0",
                        "XCURSOR_THEME": "Demo",
                        "XCURSOR_SIZE": "16",
                    },
                ),
            ):
                ok, errors = backend.reset_to_default(24)
                self.assertTrue(ok, errors)
                self.assertEqual(errors, [])
                self.assertNotIn("XCURSOR_THEME", os.environ)
                self.assertNotIn("XCURSOR_SIZE", os.environ)

            self.assertTrue((theme / "index.theme").is_file())
            self.assertIn("Name=Demo", (theme / "index.theme").read_text(encoding="utf-8"))
            gtk_text = gtk.read_text(encoding="utf-8")
            self.assertNotIn("gtk-cursor-theme-name", gtk_text)
            self.assertNotIn("gtk-cursor-theme-size", gtk_text)
            self.assertIn("gtk-font-name=Sans 10", gtk_text)
            default_text = default_ini.read_text(encoding="utf-8")
            self.assertNotIn("Inherits=Demo", default_text)
            self.assertIn("Comment=keep", default_text)
            kc_text = kcminput.read_text(encoding="utf-8")
            self.assertNotIn("cursorTheme", kc_text)
            self.assertNotIn("cursorSize", kc_text)
            self.assertIn("other=value", kc_text)
            xresources_text = xresources.read_text(encoding="utf-8")
            self.assertNotIn("Xcursor.theme", xresources_text)
            self.assertNotIn("Xcursor.size", xresources_text)
            self.assertIn("Xft.dpi: 96", xresources_text)
            self.assertIn(
                ["gsettings", "reset", "org.gnome.desktop.interface", "cursor-theme"],
                commands,
            )
            self.assertIn(["hyprctl", "setcursor", "default", "24"], commands)
            self.assertIn(["xrdb", "-load", str(xresources)], commands)


class _FakeRegistryKey:
    def __init__(self, access: int) -> None:
        self.access = access

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None


class _FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002

    def __init__(self, values: set[str]) -> None:
        self.values = values
        self.deleted: list[str] = []

    def OpenKey(self, _root, _path, _reserved=0, access=KEY_READ):
        return _FakeRegistryKey(access)

    def DeleteValue(self, key, name: str) -> None:
        # Windows refuses to delete through a handle without write access.
        if not key.access & self.KEY_SET_VALUE:
            raise PermissionError(5, "Access is denied")
        if name not in self.values:
            raise FileNotFoundError(name)
        self.values.remove(name)
        self.deleted.append(name)


class WindowsDefaultResetTests(unittest.TestCase):
    def test_reset_deletes_only_cursor_scheme_values_and_refreshes(self) -> None:
        fake = _FakeWinreg(set(CANONICAL_TO_WIN.values()) | {"", "Scheme Source", "Unrelated"})
        backend = WindowsBackend.__new__(WindowsBackend)
        with (
            patch.object(windows_platform, "winreg", fake),
            patch.object(WindowsBackend, "_refresh_cursors") as refresh,
        ):
            ok, errors = backend.reset_to_default()
        self.assertTrue(ok, errors)
        self.assertEqual(errors, [])
        self.assertEqual(fake.values, {"Unrelated"})
        self.assertIn("Arrow", fake.deleted)
        self.assertIn("", fake.deleted)
        self.assertIn("Scheme Source", fake.deleted)
        for value_name in CANONICAL_TO_WIN.values():
            self.assertIn(value_name, fake.deleted)
        refresh.assert_called_once_with()


class _MemoryKey(_FakeRegistryKey):
    def __init__(self, path: str) -> None:
        super().__init__(0)
        self.path = path


class _MemoryWinreg:
    """The few ``winreg`` calls apply and reset make, over dictionaries."""

    HKEY_CURRENT_USER = object()
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, tuple[object, int]]] = {}

    def CreateKey(self, _root, path: str) -> _MemoryKey:
        self.keys.setdefault(path, {})
        return _MemoryKey(path)

    def OpenKey(self, _root, path: str, _reserved=0, _access=0) -> _MemoryKey:
        if path not in self.keys:
            raise FileNotFoundError(path)
        return _MemoryKey(path)

    def SetValueEx(self, key, name: str, _reserved, kind: int, value) -> None:
        self.keys[key.path][name] = (value, kind)

    def QueryValueEx(self, key, name: str) -> tuple[object, int]:
        if name not in self.keys[key.path]:
            raise FileNotFoundError(name)
        return self.keys[key.path][name]

    def DeleteValue(self, key, name: str) -> None:
        if self.keys[key.path].pop(name, None) is None:
            raise FileNotFoundError(name)


APPLY_TEST_KEY = r"Software\cursor-shuffle-apply-tests"


def _check_apply_then_reset(case: unittest.TestCase, registry) -> None:
    """Apply a theme through ``registry``, read it back, then reset it."""

    def read(path: str, name: str) -> tuple[object, int]:
        with registry.OpenKey(registry.HKEY_CURRENT_USER, path) as key:
            return registry.QueryValueEx(key, name)

    with tempfile.TemporaryDirectory() as tmp:
        cursors = Path(tmp) / "Demo" / "cursors"
        cursors.mkdir(parents=True)
        for name in ("default.cur", "wait.ani", "pin.cur"):
            (cursors / name).write_bytes(b"cursor")
        backend = WindowsBackend.__new__(WindowsBackend)
        backend._theme_dir = Path(tmp)
        arrow = str((cursors / "default.cur").resolve())
        with (
            patch.object(windows_platform, "winreg", registry),
            patch.object(windows_platform, "CURSOR_REGISTRY_KEY", APPLY_TEST_KEY),
            patch.object(WindowsBackend, "_refresh_cursors"),
        ):
            case.assertEqual(backend.apply_theme("Demo", 32), (True, []))

            expected = {name: arrow for name in CANONICAL_TO_WIN.values()}
            expected["Wait"] = str((cursors / "wait.ani").resolve())
            expected["Pin"] = str((cursors / "pin.cur").resolve())
            expected["Person"] = ""  # not in the theme: Windows keeps its own
            for name, value in expected.items():
                case.assertEqual(read(APPLY_TEST_KEY, name), (value, registry.REG_SZ), name)
            case.assertEqual(read(APPLY_TEST_KEY, ""), ("Cursor Shuffle", registry.REG_SZ))
            case.assertEqual(read(APPLY_TEST_KEY, "Scheme Source"), (1, registry.REG_DWORD))

            scheme, _kind = read(APPLY_TEST_KEY + "\\Schemes", "Cursor Shuffle")
            order = (
                "Arrow Help AppStarting Wait Crosshair IBeam NWPen No SizeNS SizeWE "
                "SizeNWSE SizeNESW SizeAll UpArrow Hand Pin Person"
            ).split()
            case.assertEqual(scheme.split(","), [expected[name] for name in order])

            case.assertEqual(backend.reset_to_default(), (True, []))
            for path, name in ((APPLY_TEST_KEY, "Pin"), (APPLY_TEST_KEY + "\\Schemes", "Cursor Shuffle")):
                with case.assertRaises(FileNotFoundError):
                    read(path, name)


class WindowsApplyTests(unittest.TestCase):
    def test_apply_saves_a_scheme_with_every_pointer_and_reset_removes_it(self) -> None:
        _check_apply_then_reset(self, _MemoryWinreg())


class WindowsIdleTimeTests(unittest.TestCase):
    def test_idle_time_reads_the_kernel_tick_and_survives_wraparound(self) -> None:
        def last_input(pointer) -> int:
            pointer._obj.dwTime = 0xFFFFFFFF - 999  # 1 s before the counter wrapped
            return 1

        windll = SimpleNamespace(
            user32=SimpleNamespace(GetLastInputInfo=Mock(side_effect=last_input)),
            kernel32=SimpleNamespace(GetTickCount=Mock(return_value=4000)),
        )
        with patch.object(windows_platform.ctypes, "windll", windll, create=True):
            seconds = WindowsBackend.__new__(WindowsBackend).idle_seconds()
        self.assertEqual(seconds, 5.0)


@unittest.skipUnless(sys.platform == "win32", "needs the real Win32 API")
class RealWindowsTests(unittest.TestCase):
    """The same calls against real Windows; the registry part uses a throwaway key."""

    KEY = r"Software\cursor-shuffle-tests"

    def test_reset_removes_the_scheme_values(self) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            for name in ("Arrow", "", "Unrelated"):
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, "x")
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, self.KEY)
        with (
            patch.object(windows_platform, "CURSOR_REGISTRY_KEY", self.KEY),
            patch.object(WindowsBackend, "_refresh_cursors"),
        ):
            ok, errors = WindowsBackend.__new__(WindowsBackend).reset_to_default()
        self.assertEqual(errors, [])
        self.assertTrue(ok)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            names = [winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])]
        self.assertEqual(names, ["Unrelated"])

    def test_apply_and_reset_round_trip(self) -> None:
        import winreg

        def remove_keys() -> None:
            for path in (APPLY_TEST_KEY + "\\Schemes", APPLY_TEST_KEY):
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)

        self.addCleanup(remove_keys)
        _check_apply_then_reset(self, winreg)

    def test_autostart_can_be_enabled_and_disabled(self) -> None:
        import winreg

        winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY).Close()
        self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, self.KEY)
        backend = WindowsBackend.__new__(WindowsBackend)
        with patch.object(windows_platform, "USER_RUN_KEY", self.KEY):
            for enabled in (True, False, False):
                ok, message = backend.set_autostart_enabled(enabled)
                self.assertTrue(ok, message)
                self.assertEqual(backend.is_autostart_enabled(), enabled)

    def test_idle_time_is_available(self) -> None:
        seconds = WindowsBackend.__new__(WindowsBackend).idle_seconds()
        self.assertIsNotNone(seconds)
        self.assertGreaterEqual(seconds, 0.0)


class DefaultCursorUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _settings(self) -> dict:
        return {
            "random_included_initialized": True,
            "random_included": ["Demo"],
            "language": "en",
            "hotkey": "",
            "blz_guide_seen": True,
            "shuffle_triggers": ["timer", "clicks", "startup", "schedule", "idle"],
            "active_theme": "Demo",
            "custom_cursor_base_id": "Base",
            "default_mode": False,
        }

    def _close(self, window: MainWindow) -> None:
        window._quitting = True
        window.preview.shutdown()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def _wait_for_apply(self, window: MainWindow) -> None:
        deadline = time.monotonic() + 3
        while window._apply_in_progress and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertFalse(window._apply_in_progress)

    def test_default_pauses_features_and_apply_resumes_them(self) -> None:
        record = {
            "id": "Demo",
            "name": "Demo",
            "user": True,
            "count": 1,
            "path": "/tmp/demo",
            "comment": "",
            "inherits": "",
            "missing": False,
            "missing_roles": [],
        }
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=self._settings()),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            patch("cursor_shuffle.ui.GlobalMouseClickListener.start", return_value=True),
            patch("cursor_shuffle.ui.GlobalMouseClickListener.stop"),
            patch("cursor_shuffle.ui.is_autostart_enabled", return_value=False),
            patch("cursor_shuffle.ui.is_gnome_shortcut_registered", return_value=False),
            patch("cursor_shuffle.ui.is_desktop_launcher_installed", return_value=False),
            patch("cursor_shuffle.ui.detect_gnome_tray_support", return_value=(False, "")),
            patch("cursor_shuffle.ui.reset_to_default", return_value=(True, [])) as reset,
            patch("cursor_shuffle.ui.apply_theme", return_value=(True, [])) as apply,
        ):
            window = MainWindow(start_hidden=True)
            try:
                with patch.object(window.preview, "load_theme"), patch.object(
                    window, "_prime_thumbnails_async"
                ):
                    window._populate_themes([record])
                original_triggers = list(window.settings["shuffle_triggers"])
                original_themes = [theme["id"] for theme in window.themes]
                original_rows = window.list.count()
                self.assertTrue(window.timer.isActive())
                self.assertTrue(window.shortcut.isEnabled())

                window.default_cursor_btn.click()
                self.assertTrue(window._default_mode)
                reset.assert_called_once_with(window.size.value())
                self.assertEqual(window.current_id, "")
                # Default changes the OS cursor, not the saved library selection.
                self.assertEqual(window.settings["active_theme"], "Demo")
                self.assertEqual(window.settings["custom_cursor_base_id"], "Base")
                self.assertTrue(window.settings["default_mode"])
                self.assertEqual(window.settings["shuffle_triggers"], original_triggers)
                self.assertEqual([theme["id"] for theme in window.themes], original_themes)
                self.assertEqual(window.list.count(), original_rows)
                self.assertFalse(window.timer.isActive())
                self.assertFalse(window._schedule_ticker.isActive())
                self.assertFalse(window.shortcut.isEnabled())
                self.assertFalse(window.random_btn.isEnabled())
                self.assertFalse(window.header_random_btn.isEnabled())
                self.assertEqual(window.active_badge.text(), window.tr_key("status_default"))
                self.assertIn(window.tr_key("toast_default_applied"), window.toast_lbl.text())
                self.assertFalse(window.randomize())

                # Exercise the same clicked(bool) signal path used by the UI.
                apply_gate = Event()

                def slow_apply(*_args):
                    return apply_gate.wait(timeout=2), []

                apply.side_effect = slow_apply
                try:
                    window.apply_btn.click()
                    self.assertTrue(window._apply_in_progress)
                    self.assertTrue(window._default_mode)
                    self.app.processEvents()
                    self.assertTrue(window._apply_in_progress)
                    self.assertIn("Demo", window.statusBar().currentMessage())
                finally:
                    apply_gate.set()
                self._wait_for_apply(window)
                self.assertIsNone(window.active_badge.graphicsEffect())
                self.assertEqual(window.current_id, "Demo")
                self.assertFalse(window._default_mode)
                self.assertFalse(window.settings["default_mode"])
                self.assertEqual(window.settings["active_theme"], "Demo")
                self.assertTrue(window.shortcut.isEnabled())
                self.assertTrue(window.random_btn.isEnabled())
                self.assertTrue(window.header_random_btn.isEnabled())
                self.assertTrue(window.timer.isActive())

                reset.return_value = (False, ["reset boom"])
                self.assertFalse(window.apply_default_cursor())
                self.assertIn("reset boom", window.toast_lbl.text())
                self.assertTrue(window._default_mode)

                # A backend exception while leaving Default must be reported,
                # not escape the Qt slot and terminate the application.
                apply.side_effect = RuntimeError("apply boom")
                with (
                    patch.object(window, "_cursor_mappings_for", return_value={}),
                    patch("cursor_shuffle.ui.QMessageBox.warning"),
                ):
                    window.apply_btn.click()
                    self._wait_for_apply(window)
                self.assertTrue(window._default_mode)
                self.assertTrue(window.settings["default_mode"])
                self.assertEqual(window.settings["active_theme"], "Demo")
                self.assertIn("apply boom", window.toast_lbl.text())

                # Failures elsewhere in the clicked handler are surfaced as a
                # toast too, rather than escaping the Qt callback.
                with patch.object(
                    window, "_cursor_mappings_for", side_effect=RuntimeError("mapping boom")
                ):
                    window.apply_btn.click()
                self.assertIn("mapping boom", window.toast_lbl.text())
            finally:
                self._close(window)

    def test_default_preserves_saved_generated_theme_in_library(self) -> None:
        settings = self._settings()
        settings.update(active_theme="CursorShuffle-abc", default_mode=True)
        records = [
            {
                "id": "Demo",
                "name": "Demo",
                "user": True,
                "count": 1,
                "path": "/tmp/demo",
            },
            {
                "id": "CursorShuffle-abc",
                "name": "Cursor Shuffle - Pinned",
                "user": True,
                "count": 1,
                "path": "/tmp/generated",
            },
        ]
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            patch("cursor_shuffle.ui.GlobalMouseClickListener.start", return_value=True),
            patch("cursor_shuffle.ui.GlobalMouseClickListener.stop"),
            patch("cursor_shuffle.ui.is_autostart_enabled", return_value=False),
            patch("cursor_shuffle.ui.is_gnome_shortcut_registered", return_value=False),
            patch("cursor_shuffle.ui.is_desktop_launcher_installed", return_value=False),
            patch("cursor_shuffle.ui.detect_gnome_tray_support", return_value=(False, "")),
        ):
            window = MainWindow(start_hidden=True)
            try:
                with patch.object(window.preview, "load_theme"), patch.object(
                    window, "_prime_thumbnails_async"
                ):
                    window._populate_themes(records)
                self.assertEqual(window.current_id, "")
                self.assertEqual(
                    [theme["id"] for theme in window.themes],
                    ["Demo", "CursorShuffle-abc"],
                )
                generated_row = next(
                    row
                    for row in range(window.list.count())
                    if window.list.item(row).data(Qt.ItemDataRole.UserRole) == "CursorShuffle-abc"
                )
                self.assertFalse(
                    window.list.item(generated_row).data(Qt.ItemDataRole.UserRole + 3)
                )
            finally:
                self._close(window)

    def test_default_mode_skips_startup_rotation(self) -> None:
        settings = self._settings()
        settings.update(default_mode=True, shuffle_triggers=["startup", "timer"])
        with (
            patch("cursor_shuffle.ui.load_settings_file", return_value=settings),
            patch("cursor_shuffle.ui.save_settings_file"),
            patch.object(MainWindow, "refresh", lambda self, *args, **kwargs: None),
            patch.object(MainWindow, "randomize") as randomize,
            patch("cursor_shuffle.ui.GlobalMouseClickListener.start", return_value=True),
            patch("cursor_shuffle.ui.GlobalMouseClickListener.stop"),
            patch("cursor_shuffle.ui.is_autostart_enabled", return_value=False),
            patch("cursor_shuffle.ui.is_gnome_shortcut_registered", return_value=False),
            patch("cursor_shuffle.ui.is_desktop_launcher_installed", return_value=False),
            patch("cursor_shuffle.ui.detect_gnome_tray_support", return_value=(False, "")),
        ):
            window = MainWindow(start_hidden=True)
            try:
                randomize.assert_not_called()
                self.assertEqual(window.current_id, "")
                self.assertEqual(window.settings["active_theme"], "Demo")
                self.assertEqual(window._default_saved_theme_id, "Demo")
                self.assertFalse(window.timer.isActive())
                self.assertFalse(window._schedule_ticker.isActive())
                self.assertFalse(window.shortcut.isEnabled())
            finally:
                self._close(window)


class DefaultCursorCliTests(unittest.TestCase):
    def test_default_command_resets_and_persists_pause(self) -> None:
        backend = Mock()
        backend.send_ipc_command.return_value = (False, "")
        backend.reset_to_default.return_value = (True, [])
        settings = default_settings()
        settings.update(active_theme="Demo", custom_cursor_base_id="Base", size=32)
        output = io.StringIO()
        with (
            patch("cursor_shuffle.app.get_backend", return_value=backend),
            patch(
                "cursor_shuffle.app.send_ipc_command", Mock(return_value=(False, ""))
            ),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file") as save,
            redirect_stdout(output),
        ):
            result = run_headless_cli(["--default"])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "DEFAULT")
        backend.reset_to_default.assert_called_once_with(32)
        self.assertTrue(settings["default_mode"])
        self.assertEqual(settings["active_theme"], "Demo")
        self.assertEqual(settings["custom_cursor_base_id"], "Base")
        save.assert_called_once_with(settings)

    def test_apply_command_leaves_default_mode(self) -> None:
        backend = Mock()
        backend.send_ipc_command.return_value = (False, "")
        backend.apply_theme.return_value = (True, [])
        settings = default_settings()
        settings.update(
            active_theme="Old",
            custom_cursor_base_id="Base",
            default_mode=True,
            shuffle_triggers=["timer", "clicks"],
        )
        output = io.StringIO()
        with (
            patch("cursor_shuffle.app.get_backend", return_value=backend),
            patch(
                "cursor_shuffle.app.send_ipc_command", Mock(return_value=(False, ""))
            ),
            patch("cursor_shuffle.app._find_theme", return_value={"id": "Demo"}),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file") as save,
            redirect_stdout(output),
        ):
            result = run_headless_cli(["--apply", "Demo"])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "APPLIED:Demo")
        backend.apply_theme.assert_called_once_with("Demo", 24)
        self.assertFalse(settings["default_mode"])
        self.assertEqual(settings["active_theme"], "Demo")
        self.assertEqual(settings["custom_cursor_base_id"], "")
        self.assertEqual(settings["shuffle_triggers"], ["timer", "clicks"])
        save.assert_called_once_with(settings)

    def test_random_command_is_paused_in_default_mode(self) -> None:
        backend = Mock()
        backend.send_ipc_command.return_value = (False, "")
        settings = default_settings()
        settings["default_mode"] = True
        output = io.StringIO()
        with (
            patch("cursor_shuffle.app.get_backend", return_value=backend),
            patch(
                "cursor_shuffle.app.send_ipc_command", Mock(return_value=(False, ""))
            ),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.cursors.xcursor.scan_themes") as scan,
            redirect_stdout(output),
        ):
            result = run_headless_cli(["--random"])
        self.assertEqual(result, 0)
        self.assertEqual(output.getvalue().strip(), "DEFAULT_PAUSED")
        scan.assert_not_called()
        backend.apply_theme.assert_not_called()


class HeadlessRandomCliTests(unittest.TestCase):
    def _run_random(self, plan: dict, settings: dict, themes: list[dict], backend: Mock):
        output = io.StringIO()
        with (
            patch("cursor_shuffle.app.get_backend", return_value=backend),
            patch(
                "cursor_shuffle.app.send_ipc_command", Mock(return_value=(False, ""))
            ),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file") as save,
            patch("cursor_shuffle.app.plan_shuffle", return_value=plan),
            patch("cursor_shuffle.cursors.xcursor.scan_themes", return_value=themes),
            redirect_stdout(output),
        ):
            result = run_headless_cli(["--random"])
        return result, output.getvalue().strip(), save

    @staticmethod
    def _plan(choice_id: str = "Demo", assignments: dict | None = None) -> dict:
        return {
            "pool_size": 1,
            "triggered": True,
            "choice": {"id": choice_id, "name": choice_id, "path": f"/tmp/{choice_id}"},
            "role_assignments": assignments,
            "shuffle_bag": [],
            "role_bags": {},
            "click_counter": 0,
        }

    def test_random_applies_the_planned_theme(self) -> None:
        backend = Mock()
        backend.send_ipc_command.return_value = (False, "")
        backend.apply_theme.return_value = (True, [])
        settings = default_settings()
        themes = [{"id": "Demo", "name": "Demo", "path": "/tmp/Demo", "user": True}]
        result, output, save = self._run_random(self._plan(), settings, themes, backend)
        self.assertEqual(result, 0)
        self.assertEqual(output, "APPLIED:Demo")
        backend.apply_theme.assert_called_once_with("Demo", 24)
        self.assertEqual(settings["active_theme"], "Demo")
        save.assert_called_once_with(settings)

    def test_random_materialises_per_role_mixed_theme(self) -> None:
        backend = Mock()
        backend.send_ipc_command.return_value = (False, "")
        backend.apply_theme.return_value = (True, [])
        settings = default_settings()
        themes = [{"id": "Demo", "name": "Demo", "path": "/tmp/Demo", "user": True}]
        plan = self._plan(assignments={"default": "Demo", "pointer": "Demo"})
        with (
            patch(
                "cursor_shuffle.cursors.cursor_customization.generate_mixed_cursor_theme",
                return_value=("CursorShuffleMixed-test", Path("/tmp/CursorShuffleMixed-test")),
            ) as generate,
            patch("cursor_shuffle.cursors.cursor_customization.cleanup_stale_mixed_cursor_themes") as cleanup,
        ):
            result, output, _save = self._run_random(plan, settings, themes, backend)
        self.assertEqual(result, 0)
        self.assertEqual(output, "APPLIED:CursorShuffleMixed-test")
        generate.assert_called_once()
        cleanup.assert_called_once()
        self.assertEqual(cleanup.call_args.args[1], Path("/tmp/CursorShuffleMixed-test"))
        backend.apply_theme.assert_called_once_with("CursorShuffleMixed-test", 24)
        self.assertEqual(settings["active_theme"], "CursorShuffleMixed-test")
        self.assertEqual(settings["custom_cursor_base_id"], "Demo")
        self.assertEqual(settings["per_role_last_assignments"], plan["role_assignments"])


if __name__ == "__main__":
    unittest.main()
