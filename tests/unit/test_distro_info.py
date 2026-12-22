
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.platforms import distro_info
from cursor_shuffle.platforms.distro_info import (
    detect_distro,
    distro_label,
    read_os_release,
)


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

    def test_detect_known_derived_and_unknown(self):
        known = self._detect(ID="linuxmint", VERSION_ID="22")
        self.assertTrue(known.is_known)
        self.assertEqual(known.package_manager, "apt")
        derived = self._detect(ID="spin", ID_LIKE="rhel fedora", NAME="Spin")
        self.assertTrue(derived.is_known)
        self.assertEqual(derived.package_manager, "dnf")
        unknown = self._detect(ID="unknown-distribution")
        self.assertFalse(unknown.is_known)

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
