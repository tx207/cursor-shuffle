"""The cseditor bridge: finding and launching the companion editor app."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from cursor_shuffle.core import editor_bridge


def _fake_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


class FindEditorTests(unittest.TestCase):
    def test_explicit_path_wins_over_path_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chosen = _fake_executable(Path(tmp) / "custom" / "CsEditor")
            found = editor_bridge.find_editor(
                chosen, which_fn=lambda name: "/usr/bin/CsEditor"
            )
            self.assertEqual(found, chosen)

    @unittest.skipIf(
        os.name == "nt", "Windows has no executable bit; existence is the check there"
    )
    def test_explicit_path_that_is_not_executable_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "CsEditor"
            plain.write_text("not an executable", encoding="utf-8")
            found = editor_bridge.find_editor(
                plain, which_fn=lambda name: None, home=Path(tmp)
            )
            self.assertIsNone(found)

    def test_path_lookup_is_used_when_no_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            on_path = _fake_executable(Path(tmp) / "bin" / "CsEditor")
            found = editor_bridge.find_editor(
                which_fn=lambda name: str(on_path) if name == "CsEditor" else None,
                home=Path(tmp),
            )
            self.assertEqual(found, on_path)

    def test_cs_editor_wins_over_the_lower_case_twin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            twin = _fake_executable(Path(tmp) / "bin" / "cseditor")
            proper = _fake_executable(Path(tmp) / "bin" / "CsEditor")
            found = editor_bridge.find_editor(
                which_fn=lambda name: str(proper)
                if name == "CsEditor"
                else str(twin) if name == "cseditor" else None,
                home=Path(tmp),
                platform="linux",
            )
            self.assertEqual(found, proper)

    def test_lower_case_twin_is_the_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            twin = _fake_executable(Path(tmp) / "bin" / "cseditor")
            found = editor_bridge.find_editor(
                which_fn=lambda name: str(twin) if name == "cseditor" else None,
                home=Path(tmp),
                platform="linux",
            )
            self.assertEqual(found, twin)

    def test_usual_install_location_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            installed = _fake_executable(home / ".local" / "bin" / "CsEditor")
            found = editor_bridge.find_editor(
                which_fn=lambda name: None, home=home, platform="linux"
            )
            self.assertEqual(found, installed)

    def test_flatpak_and_snap_installs_are_found_on_linux(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            flatpak = _fake_executable(
                home / ".local" / "share" / "flatpak" / "exports" / "bin" / "CsEditor"
            )
            found = editor_bridge.find_editor(
                which_fn=lambda name: None, home=home, platform="linux"
            )
            self.assertEqual(found, flatpak)

    def test_appimage_in_applications_folder_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            appimage = _fake_executable(home / "Applications" / "CsEditor.AppImage")
            found = editor_bridge.find_editor(
                which_fn=lambda name: None, home=home, platform="linux"
            )
            self.assertEqual(found, appimage)

    def test_missing_install_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(
                editor_bridge.find_editor(
                    which_fn=lambda name: None, home=Path(tmp)
                )
            )

    def test_candidate_locations_cover_posix_and_windows(self) -> None:
        posix = editor_bridge.candidate_locations(
            home=Path("/home/test"), platform="linux"
        )
        self.assertIn(Path("/home/test/.local/bin/CsEditor"), posix)
        self.assertIn(Path("/usr/local/bin/CsEditor"), posix)
        self.assertIn(
            Path("/home/test/.local/share/flatpak/exports/bin/CsEditor"), posix
        )
        self.assertIn(Path("/var/lib/flatpak/exports/bin/CsEditor"), posix)
        self.assertIn(Path("/snap/bin/CsEditor"), posix)
        self.assertIn(Path("/home/test/Applications/CsEditor.AppImage"), posix)
        windows = editor_bridge.candidate_locations(
            home=Path("C:/Users/test"), platform="win32"
        )
        self.assertTrue(all(p.name == "CsEditor.exe" for p in windows))


class LaunchEditorTests(unittest.TestCase):
    def test_launch_starts_the_process_detached(self) -> None:
        started = {}

        def fake_popen(command, **kwargs):
            started.update(command=command, kwargs=kwargs)

        self.assertTrue(
            editor_bridge.launch_editor("/opt/CsEditor/CsEditor", popen=fake_popen)
        )
        self.assertEqual(started["command"], ["/opt/CsEditor/CsEditor"])
        if os.name != "nt":
            self.assertTrue(started["kwargs"].get("start_new_session"))

    def test_launch_reports_failure(self) -> None:
        def broken_popen(command, **kwargs):
            raise OSError("no such file")

        self.assertFalse(editor_bridge.launch_editor("/missing/CsEditor", popen=broken_popen))


if __name__ == "__main__":
    unittest.main()
