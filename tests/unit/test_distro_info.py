"""os-release parsing and the single source of truth for win2xcur setup hints."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.platforms import distro_info
from cursor_shuffle.platforms.distro_info import (
    _DISTROS,
    _SETUP_KEYS,
    detect_distro,
    distro_label,
    distro_setup_key,
    get_win2xcur_install_commands,
    read_os_release,
)
from cursor_shuffle.cursors.windows_cursor import WIN2XCUR_SETUP_COMMANDS


def _os_release(**fields: str) -> str:
    return "\n".join(f'{key}="{value}"' for key, value in fields.items()) + "\n"


class OsReleaseParsingTests(unittest.TestCase):
    def test_parses_quoted_values_and_ignores_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "os-release"
            path.write_text(
                '# comment\nNAME="Fedora Linux"\nID=fedora\nVERSION_ID="41"\n',
                encoding="utf-8",
            )
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (path,)):
                data = read_os_release()
        self.assertEqual(data["NAME"], "Fedora Linux")
        self.assertEqual(data["ID"], "fedora")
        self.assertEqual(data["VERSION_ID"], "41")

    def test_missing_file_yields_empty_mapping(self) -> None:
        with patch.object(distro_info, "_OS_RELEASE_PATHS", (Path("/nonexistent/os-release"),)):
            self.assertEqual(read_os_release(), {})


class DetectionTests(unittest.TestCase):
    def _detect(self, **fields: str):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "os-release"
            path.write_text(_os_release(**fields), encoding="utf-8")
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (path,)):
                return detect_distro()

    def test_known_distro_maps_to_its_setup_block(self) -> None:
        info = self._detect(ID="linuxmint", NAME="Linux Mint", VERSION_ID="22")
        self.assertTrue(info.is_known)
        self.assertEqual(info.win2xcur_id, "debian")
        self.assertEqual(info.package_manager, "apt")
        commands = get_win2xcur_install_commands(info)
        self.assertEqual(commands, WIN2XCUR_SETUP_COMMANDS["debian"])

    def test_id_like_is_used_when_id_is_unknown(self) -> None:
        # Enterprise Linux rebuilds need the EPEL steps, not Fedora's command.
        for id_like, expected in (("rhel fedora", "el"), ("fedora", "fedora")):
            info = self._detect(ID="some-spin", ID_LIKE=id_like, NAME="Spin")
            self.assertEqual(info.win2xcur_id, expected, id_like)
            self.assertTrue(info.is_known)

    def test_unknown_distro_falls_back_to_generic_commands(self) -> None:
        info = self._detect(ID="mysteryos", NAME="Mystery OS")
        self.assertFalse(info.is_known)
        self.assertEqual(info.win2xcur_id, "generic")
        self.assertEqual(
            get_win2xcur_install_commands(info), WIN2XCUR_SETUP_COMMANDS["other"]
        )

    def test_every_distro_maps_to_a_real_command_block(self) -> None:
        self.assertTrue(_SETUP_KEYS)
        for entry in _DISTROS.values():
            self.assertIn(
                entry.win2xcur_id,
                WIN2XCUR_SETUP_COMMANDS,
                f"{entry.prefix} maps to a missing setup block",
            )
        self.assertTrue(_SETUP_KEYS <= set(WIN2XCUR_SETUP_COMMANDS))

    def test_setup_key_and_commands_agree(self) -> None:
        """The hint and the copied commands must come from the same table."""
        for distro_id, entry in _DISTROS.items():
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "os-release"
                path.write_text(_os_release(ID=distro_id), encoding="utf-8")
                with patch.object(distro_info, "_OS_RELEASE_PATHS", (path,)):
                    key = distro_setup_key()
                    info = detect_distro()
                    commands = get_win2xcur_install_commands()
            expected = entry.win2xcur_id if entry.win2xcur_id in _SETUP_KEYS else "other"
            self.assertEqual(key, expected, distro_id)
            self.assertEqual(commands, WIN2XCUR_SETUP_COMMANDS[expected], distro_id)
            self.assertEqual(info.win2xcur_id, entry.win2xcur_id, distro_id)

    def test_label_uses_pretty_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "os-release"
            path.write_text(
                _os_release(ID="fedora", PRETTY_NAME="Fedora Linux 41 (Workstation)"),
                encoding="utf-8",
            )
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (path,)):
                self.assertEqual(distro_label(), "Fedora Linux 41 (Workstation)")

    def test_label_falls_back_to_detected_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "os-release"
            path.write_text(_os_release(ID="nixos", NAME="NixOS"), encoding="utf-8")
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (path,)):
                self.assertEqual(distro_label(), "NixOS")


if __name__ == "__main__":
    unittest.main()
