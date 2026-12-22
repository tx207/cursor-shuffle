"""Archive extraction limits: a small download must never fill the disk."""

from __future__ import annotations

import io
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.core import archive_safe
from cursor_shuffle.core.archive_safe import extract_themes_safely


def _make_zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    return path


def _make_tar(path: Path, files: dict[str, bytes]) -> Path:
    with tarfile.open(path, "w") as archive:
        for name, payload in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return path


class ArchiveLimitTests(unittest.TestCase):
    def test_zip_entry_count_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = _make_zip(
                root / "many.zip",
                {f"Pack{i}/index.theme": b"[Icon Theme]\n" for i in range(4)},
            )
            with patch.object(archive_safe, "MAX_ARCHIVE_MEMBERS", 3):
                with self.assertRaises(ValueError) as ctx:
                    extract_themes_safely(archive, root / "out")
            self.assertIn("3", str(ctx.exception))
            self.assertFalse((root / "out").exists() and any((root / "out").iterdir()))

    def test_zip_single_entry_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = _make_zip(root / "big.zip", {"Pack/index.theme": b"x" * 64})
            with patch.object(archive_safe, "MAX_ARCHIVE_ENTRY_BYTES", 8):
                with self.assertRaises(ValueError):
                    extract_themes_safely(archive, root / "out")

    def test_zip_total_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = _make_zip(
                root / "total.zip",
                {"Pack/index.theme": b"x" * 32, "Pack/cursors/default": b"y" * 32},
            )
            with patch.object(archive_safe, "MAX_ARCHIVE_TOTAL_BYTES", 40):
                with self.assertRaises(ValueError):
                    extract_themes_safely(archive, root / "out")

    def test_tar_limits_apply_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = _make_tar(
                root / "pack.tar",
                {"Pack/index.theme": b"x" * 16, "Pack/cursors/default": b"y" * 16},
            )
            with patch.object(archive_safe, "MAX_ARCHIVE_TOTAL_BYTES", 20):
                with self.assertRaises(ValueError):
                    extract_themes_safely(archive, root / "out")
            with patch.object(archive_safe, "MAX_ARCHIVE_MEMBERS", 1):
                with self.assertRaises(ValueError):
                    extract_themes_safely(archive, root / "out2")

    def test_normal_pack_still_extracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = _make_zip(
                root / "good.zip",
                {
                    "Pack/index.theme": b"[Icon Theme]\nName=Pack\nInherits=Adwaita\n",
                    "Pack/cursors/default": b"Xcur" + b"\x00" * 24,
                },
            )
            found = extract_themes_safely(archive, root / "out")
            self.assertEqual([path.name for path in found], ["Pack"])
            self.assertTrue((root / "out" / "Pack" / "index.theme").is_file())

    def test_reported_limit_is_human_readable(self) -> None:
        self.assertEqual(archive_safe._format_limit(512 * 1024 * 1024), "512 MB")
        self.assertEqual(archive_safe._format_limit(12), "12 bytes")



class TarSymlinkTests(unittest.TestCase):
    def _extract(self, root: Path, links: list[tuple[str, str]]) -> Path:
        archive = _make_tar(root / "theme.tar", {
            "Theme/index.theme": b"[Icon Theme]\nName=Theme\n",
            "Theme/cursors/default": b"Xcur",
            "Theme/d1/keep": b"x",
        })
        with tarfile.open(archive, "a") as handle:
            for name, target in links:
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                handle.addfile(info)
        dest = root / "dest"
        extract_themes_safely(archive, dest)
        return dest

    def _symlinks_or_skip(self, root: Path) -> None:
        try:
            (root / "probe").symlink_to("x")
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

    def test_chained_symlinks_cannot_leave_the_destination(self) -> None:
        for links in (
            # The second link is created inside d1, two levels higher than its name says.
            [("Theme/a/b/c/s1", "../../../d1"), ("Theme/a/b/c/s1/s2", "../../../outside")],
            # The first link only starts to escape once the second one exists.
            [("Theme/s", "a/b/../../../outside"), ("Theme/a/b", "../d1"), ("Theme/t", "a/b/../../../outside")],
            [("Theme/s1", "s2"), ("Theme/s2", "s1/x")],
        ):
            with self.subTest(links=links), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._symlinks_or_skip(root)
                (root / "outside").write_text("secret", encoding="utf-8")
                with self.assertRaises(ValueError):
                    self._extract(root, links)
                left = [path for path in (root / "dest").rglob("*") if path.is_symlink()]
                self.assertEqual(left, [])

    def test_link_loops_are_detected_without_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._symlinks_or_skip(root)
            (root / "a").symlink_to("b")
            (root / "b").symlink_to(Path("a") / "x")
            (root / "dangling").symlink_to("missing")
            self.assertTrue(archive_safe._is_link_loop(root / "a"))
            self.assertTrue(archive_safe._is_link_loop(root / "b"))
            self.assertFalse(archive_safe._is_link_loop(root / "dangling"))

    def test_internal_symlinks_and_chains_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._symlinks_or_skip(root)
            dest = self._extract(root, [
                ("Theme/cursors/left_ptr", "arrow"),
                ("Theme/cursors/arrow", "default"),
            ])
            self.assertEqual((dest / "Theme/cursors/left_ptr").read_bytes(), b"Xcur")


if __name__ == "__main__":
    unittest.main()
