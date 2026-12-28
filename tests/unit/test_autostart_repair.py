"""Autostart status must describe a usable entry, and repair stale AppImage paths."""
from __future__ import annotations

import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle import APP_ID, APP_NAME
from cursor_shuffle.platforms import linux as linux_platform
from cursor_shuffle.platforms.linux import LinuxBackend


class LinuxAutostartRepairTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.entry = self.root / "autostart.desktop"
        autostart_patch = patch.object(LinuxBackend, "AUTOSTART_FILE", self.entry)
        flatpak_patch = patch.object(linux_platform, "IS_FLATPAK", False)
        autostart_patch.start()
        flatpak_patch.start()
        self.addCleanup(autostart_patch.stop)
        self.addCleanup(flatpak_patch.stop)
        self.backend = LinuxBackend()

    def _write_entry(self, exec_line: str, *, enabled: bool = True, ours: bool = True) -> None:
        self.entry.parent.mkdir(parents=True, exist_ok=True)
        identity = f"Name={APP_NAME}\nIcon={APP_ID}\n" if ours else ""
        self.entry.write_text(
            "[Desktop Entry]\n"
            f"{identity}"
            f"Exec={exec_line}\n"
            f"X-GNOME-Autostart-enabled={'true' if enabled else 'false'}\n",
            encoding="utf-8",
        )

    def test_valid_entry_is_enabled_and_is_not_rewritten(self) -> None:
        ok, message = self.backend.set_autostart_enabled(True)
        self.assertTrue(ok, message)
        before = self.entry.read_text(encoding="utf-8")

        self.assertTrue(self.backend.is_autostart_enabled())
        self.assertEqual(self.backend.ensure_autostart_functional(), (True, ""))
        self.assertEqual(self.entry.read_text(encoding="utf-8"), before)

    def test_stale_exec_is_reported_off_and_repaired(self) -> None:
        self._write_entry(f"{self.root / 'old AppImage'} --background")
        self.assertFalse(self.backend.is_autostart_enabled())

        ok, message = self.backend.ensure_autostart_functional()

        self.assertTrue(ok, message)
        self.assertIn(str(self.entry), message)
        self.assertNotEqual(message, "autostart_repaired")
        self.assertTrue(self.backend.is_autostart_enabled())
        self.assertIn("--background", self.entry.read_text(encoding="utf-8"))
        self.assertNotIn(str(self.root / "old AppImage"), self.entry.read_text(encoding="utf-8"))

    def test_missing_entry_is_not_created_by_startup_repair(self) -> None:
        self.assertEqual(self.backend.ensure_autostart_functional(), (True, ""))
        self.assertFalse(self.entry.exists())

    def test_explicitly_disabled_entry_is_left_alone(self) -> None:
        self._write_entry(f"{self.root / 'missing'} --background", enabled=False)
        before = self.entry.read_text(encoding="utf-8")

        self.assertFalse(self.backend.is_autostart_enabled())
        self.assertEqual(self.backend.ensure_autostart_functional(), (True, ""))
        self.assertEqual(self.entry.read_text(encoding="utf-8"), before)

    def test_valid_custom_command_is_not_overwritten(self) -> None:
        other = self.root / "other-program"
        other.write_bytes(b"program")
        self._write_entry(f"{other} --background", ours=False)
        before = self.entry.read_text(encoding="utf-8")

        self.assertFalse(self.backend.is_autostart_enabled())
        self.assertEqual(self.backend.ensure_autostart_functional(), (True, ""))
        self.assertEqual(self.entry.read_text(encoding="utf-8"), before)

    def test_app_owned_entry_is_updated_even_if_old_executable_still_exists(self) -> None:
        old = self.root / "old AppImage"
        old.write_bytes(b"old program")
        self._write_entry(f'"{old}" --background')

        ok, message = self.backend.ensure_autostart_functional()

        self.assertTrue(ok, message)
        self.assertTrue(self.backend.is_autostart_enabled())
        self.assertNotIn(str(old), self.entry.read_text(encoding="utf-8"))

    def test_quoted_executable_path_is_understood(self) -> None:
        executable = self.root / "App Image"
        executable.write_bytes(b"program")
        command = f"{shlex.quote(str(executable))} --background"
        with patch.object(LinuxBackend, "build_cli_command", return_value=command):
            ok, message = self.backend.set_autostart_enabled(True)
            self.assertTrue(ok, message)
            self.assertTrue(self.backend.is_autostart_enabled())


if __name__ == "__main__":
    unittest.main()
