"""Backend interface parity and the safety rules around desktop integration.

These tests need QtWidgets (the Linux backend imports Qt-backed helpers), so
they are skipped on machines without the full Qt stack.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

# The GUI tests need the full Qt stack (QtWidgets plus the X11/OpenGL system
# libraries).  A missing Qt *package* and a Qt package whose shared libraries
# cannot load both have to skip, not error, so the Qt-free logic suite still
# runs on minimal machines and in containers.
try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from cursor_shuffle.platforms import linux as pb  # noqa: E402
from cursor_shuffle.platforms.factory import PlatformBackend  # noqa: E402
from cursor_shuffle.platforms import windows as windows_pb  # noqa: E402


class BackendProtocolTests(unittest.TestCase):
    def test_both_backends_implement_the_protocol(self) -> None:
        protocol_names = {
            name
            for name, value in vars(PlatformBackend).items()
            if callable(value) and not name.startswith("_")
        }
        for backend in (pb.LinuxBackend(), windows_pb.WindowsBackend()):
            for name in protocol_names:
                self.assertTrue(
                    callable(getattr(backend, name, None)),
                    f"{type(backend).__name__} is missing {name}()",
                )

    def test_shortcut_api_signatures_match(self) -> None:
        """The GUI calls one signature on both platforms.

        ``register_gnome_custom_shortcut()`` passes ``(accel, entry_script)``; a
        backend with a narrower signature raised TypeError at runtime.
        """
        protocol_params = [
            name
            for name in inspect.signature(PlatformBackend.set_global_shortcut).parameters
            if name != "self"
        ]
        self.assertIn("entry_script", protocol_params)
        for backend in (pb.LinuxBackend(), windows_pb.WindowsBackend()):
            params = list(inspect.signature(backend.set_global_shortcut).parameters)
            for name in protocol_params:
                self.assertIn(
                    name, params, f"{type(backend).__name__}.set_global_shortcut"
                )

    def test_cli_command_is_built_for_both(self) -> None:
        for backend in (pb.LinuxBackend(), windows_pb.WindowsBackend()):
            command = backend.build_cli_command("--random")
            self.assertIn("--random", command)


class WindowsLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app_data = Path(tmp.name)
        environment = patch.dict(os.environ, {"APPDATA": tmp.name, "LOCALAPPDATA": tmp.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.programs = app_data / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        self.backend = windows_pb.WindowsBackend()

    def test_commands_start_the_interpreter_of_a_source_copy(self) -> None:
        script = str(Path(windows_pb.__file__).resolve().parents[2] / "main.py")
        command = subprocess.list2cmdline([sys.executable, script])
        self.assertEqual(self.backend.build_cli_command("--background"), f"{command} --background")
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", "C:/My Apps/cs.exe"):
            self.assertTrue(self.backend.build_cli_command("").endswith('cs.exe"'))

    def test_shortcut_is_created_and_removed(self) -> None:
        shortcut = self.programs / "Cursor Shuffle.lnk"
        calls = []

        def powershell(args, *, env, **_options):
            calls.append(env)
            Path(env["CURSOR_SHUFFLE_SHORTCUT"]).write_bytes(b"lnk")
            return subprocess.CompletedProcess(args, 0, "", "")

        self.assertFalse(self.backend.is_desktop_launcher_installed())
        with patch.object(windows_pb.subprocess, "run", powershell):
            ok, message = self.backend.set_desktop_launcher_installed(True)
        self.assertTrue(ok, message)
        self.assertIn(str(shortcut), message)
        self.assertEqual(calls[0]["CURSOR_SHUFFLE_TARGET"], sys.executable)
        self.assertIn("main.py", calls[0]["CURSOR_SHUFFLE_ARGUMENTS"])
        self.assertTrue(self.backend.is_desktop_launcher_installed())

        failed = subprocess.CompletedProcess([], 1, "", "access denied")
        self.assertTrue(self.backend.set_desktop_launcher_installed(False)[0])
        self.assertFalse(shortcut.exists())
        with patch.object(windows_pb.subprocess, "run", return_value=failed):
            self.assertEqual(self.backend.set_desktop_launcher_installed(True), (False, "access denied"))

    def test_shortcut_of_the_installer_counts(self) -> None:
        shortcut = self.programs / "Cursor Shuffle" / "Cursor Shuffle.lnk"
        shortcut.parent.mkdir(parents=True)
        shortcut.write_bytes(b"lnk")
        self.assertTrue(self.backend.is_desktop_launcher_installed())
        self.assertTrue(self.backend.set_desktop_launcher_installed(False)[0])
        self.assertFalse(self.backend.is_desktop_launcher_installed())


class DesktopPreviewBackendTests(unittest.TestCase):
    """A desktop preview must be readable before it is written."""

    def setUp(self) -> None:
        patcher = patch(
            "cursor_shuffle.platforms.linux.shutil.which",
            side_effect=lambda name: f"/usr/bin/{name}",
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_gnome_theme_and_size_are_snapshotted(self) -> None:
        backend = pb.LinuxBackend()
        calls: list[list[str]] = []

        def fake_run(args, timeout=5.0):
            calls.append(list(args))
            if args[-1] == "cursor-theme":
                return True, "'Bibata-Modern-Ice'"
            if args[-1] == "cursor-size":
                return True, "32"
            return False, ""

        with patch.object(backend, "run", side_effect=fake_run):
            snapshot = backend.current_cursor_theme()
        self.assertEqual(snapshot, {"theme": "Bibata-Modern-Ice", "size": 32})
        self.assertTrue(any("cursor-theme" in call for call in calls))

    def test_unreadable_desktop_reports_no_snapshot(self) -> None:
        backend = pb.LinuxBackend()
        with (
            patch.object(backend, "run", return_value=(False, "no dconf")),
            patch.object(backend, "_read_ini_value", return_value=""),
        ):
            self.assertEqual(backend.current_cursor_theme(), {})

    def test_restore_reapplies_the_snapshot(self) -> None:
        backend = pb.LinuxBackend()
        applied: list[tuple[str, int]] = []
        with patch.object(
            backend, "apply_theme", side_effect=lambda theme, size: applied.append((theme, size)) or (True, [])
        ):
            backend.restore_cursor_theme({"theme": "Bibata-Modern-Ice", "size": 32})
        self.assertEqual(applied, [("Bibata-Modern-Ice", 32)])

    def test_restore_without_snapshot_falls_back_to_reset(self) -> None:
        backend = pb.LinuxBackend()
        resets: list[int] = []
        with patch.object(
            backend, "reset_to_default", side_effect=lambda size=24: resets.append(size) or (True, [])
        ):
            backend.restore_cursor_theme({})
        self.assertEqual(resets, [24])

    def test_windows_has_no_desktop_preview(self) -> None:
        backend = windows_pb.WindowsBackend()
        self.assertFalse(backend.supports_desktop_cursor_preview())
        self.assertEqual(backend.current_cursor_theme(), {})
        self.assertEqual(backend.restore_cursor_theme({"theme": "x", "size": 24}), (False, []))


class WindowsShortcutTests(unittest.TestCase):
    def test_windows_reports_that_global_shortcuts_are_unsupported(self) -> None:
        backend = windows_pb.WindowsBackend()
        self.assertFalse(backend.supports_global_shortcut())
        ok, message = backend.set_global_shortcut("<Primary><Alt>r")
        self.assertFalse(ok)
        self.assertTrue(message)

    def test_windows_hotkey_parser_needs_a_modifier(self) -> None:
        backend = windows_pb.WindowsBackend()
        module = windows_pb.__file__

        parsed = backend._parse_hotkey("R")
        self.assertEqual(
            parsed,
            (0, 0x52, ""),
            f"bare key parsed as {parsed!r} using VK_CODES from {module}",
        )
        modifiers, vk, _ = backend._parse_hotkey("Ctrl+Alt+R")
        self.assertEqual(vk, 0x52, f"Ctrl+Alt+R parsed as {(modifiers, vk)}")
        self.assertTrue(modifiers & windows_pb.MOD_CONTROL, hex(modifiers))
        self.assertTrue(modifiers & windows_pb.MOD_ALT, hex(modifiers))
        # GNOME-style accelerators must not degrade into a bare key.
        modifiers, vk, _ = backend._parse_hotkey("<Primary><Alt>r")
        self.assertEqual(vk, 0x52, f"<Primary><Alt>r parsed as {(modifiers, vk)}")
        self.assertTrue(modifiers & windows_pb.MOD_CONTROL, hex(modifiers))
        self.assertTrue(modifiers & windows_pb.MOD_ALT, hex(modifiers))
        self.assertTrue(backend._parse_hotkey("Ctrl+Alt+Nope")[2])

    def test_windows_remove_shortcut_is_a_noop(self) -> None:
        ok, message = windows_pb.WindowsBackend().remove_global_shortcut()
        self.assertTrue(ok)
        self.assertTrue(message)


class GnomeShortcutSafetyTests(unittest.TestCase):
    """A failed read must never wipe other applications' keybindings."""

    SLOT = pb.LinuxBackend.GNOME_CUSTOM_SLOT

    def setUp(self) -> None:
        # Pretend gsettings exists so the tests work on CI images without it.
        patcher = patch("cursor_shuffle.platforms.linux.shutil.which", return_value="/usr/bin/gsettings")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_unreadable_list_aborts_without_writing(self) -> None:
        backend = pb.LinuxBackend()
        calls: list[list[str]] = []

        def fake_run(args, timeout=5.0):
            calls.append(list(args))
            if "get" in args:
                return True, "not-a-list-of-paths"
            return True, ""

        with patch.object(backend, "run", side_effect=fake_run):
            ok, message = backend.remove_global_shortcut()
        self.assertFalse(ok)
        self.assertTrue(message)
        self.assertFalse(
            [call for call in calls if "set" in call],
            "a failed parse must not write the keybinding list",
        )

    def test_other_applications_keep_their_entries(self) -> None:
        backend = pb.LinuxBackend()
        written: list[str] = []

        def fake_run(args, timeout=5.0):
            if "get" in args:
                return True, f"['/org/gnome/custom0/', '{self.SLOT}']"
            if "set" in args:
                written.append(args[-1])
            return True, ""

        with patch.object(backend, "run", side_effect=fake_run):
            ok, _message = backend.remove_global_shortcut()
        self.assertTrue(ok)
        self.assertEqual(written[0], "['/org/gnome/custom0/']")

    def test_register_preserves_existing_entries(self) -> None:
        backend = pb.LinuxBackend()
        written: list[str] = []

        def fake_run(args, timeout=5.0):
            written.append(list(args))
            if "get" in args:
                return True, "['/org/gnome/custom0/']"
            return True, ""

        with patch.object(backend, "run", side_effect=fake_run), patch.object(
            backend, "build_cli_command", return_value="cursor-shuffle --random"
        ):
            ok, message = backend.set_global_shortcut("<Primary><Alt>r")
        self.assertTrue(ok, message)
        # The keybinding list write must keep the other application's entry.
        list_writes = [
            call for call in written if call[1] == "set" and call[2].endswith("media-keys")
        ]
        self.assertTrue(list_writes, written)
        self.assertIn("/org/gnome/custom0/", list_writes[0][-1])
        self.assertIn(self.SLOT, list_writes[0][-1])


class IniWriterTests(unittest.TestCase):
    def test_update_merges_without_dropping_other_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "gtk-3.0" / "settings.ini"
            target.parent.mkdir(parents=True)
            target.write_text(
                "[Settings]\ngtk-theme-name=Adwaita\n"
                "gtk-cursor-theme-name=Old\n"
                "gtk-cursor-theme-size=24\n\n[Other]\nkey=value\n",
                encoding="utf-8",
            )
            pb.update_ini_section(
                target,
                "[Settings]",
                {"gtk-cursor-theme-name": "New", "gtk-cursor-theme-size": "48"},
            )
            text = target.read_text(encoding="utf-8")
            self.assertIn("gtk-theme-name=Adwaita", text)
            self.assertIn("gtk-cursor-theme-name=New", text)
            self.assertIn("gtk-cursor-theme-size=48", text)
            self.assertNotIn("=Old", text)
            self.assertIn("[Other]", text)

    def test_update_replaces_keys_with_spaces_around_the_equals_sign(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "settings.ini"
            target.write_text(
                "[Settings]\ngtk-cursor-theme-name = Old\n# gtk-cursor-theme-name = note\n"
                "gtk-cursor-theme-name-x = keep\n",
                encoding="utf-8",
            )
            pb.update_ini_section(target, "[Settings]", {"gtk-cursor-theme-name": "New"})
            self.assertEqual(
                target.read_text(encoding="utf-8"),
                "[Settings]\n# gtk-cursor-theme-name = note\n"
                "gtk-cursor-theme-name-x = keep\ngtk-cursor-theme-name=New\n",
            )

    def test_update_replaces_in_place_and_leaves_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "kdeglobals"
            target.write_text("[Icons]\nTheme=Breeze\n", encoding="utf-8")
            pb.update_ini_section(target, "[Icons]", {"Theme": "Custom"})
            self.assertEqual(
                [path.name for path in Path(tmp).iterdir()], ["kdeglobals"]
            )
            self.assertIn("Theme=Custom", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
