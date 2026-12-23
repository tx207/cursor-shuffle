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

    def test_entry_for_the_top_level_itself_is_not_a_traversal(self) -> None:
        """`tar -C Theme .` starts with "./", also for a ZIP made with Windows' tar."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = root / "Theme"
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Theme\n", encoding="utf-8")
            (theme / "cursors" / "default").write_bytes(b"Xcur")
            with tarfile.open(root / "theme.tar", "w") as handle:
                handle.add(theme, ".")
            _make_zip(
                root / "theme.zip",
                {"./": b"", "./index.theme": b"[Icon Theme]\n", "./cursors/default": b"Xcur"},
            )
            for name in ("theme.tar", "theme.zip"):
                with self.subTest(name):
                    out = root / f"out-{name}"
                    self.assertEqual(extract_themes_safely(root / name, out), [out])
                    self.assertTrue((out / "cursors" / "default").is_file())

            # Only a folder may stand for it.
            with tarfile.open(root / "theme.tar", "a") as handle:
                link = tarfile.TarInfo(".")
                link.type = tarfile.SYMTYPE
                link.linkname = "cursors"
                handle.addfile(link)
            with self.assertRaises(ValueError):
                extract_themes_safely(root / "theme.tar", root / "out-link")

    def test_only_the_wanted_files_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {"Pack/Arrow.CUR": b"x", "Pack/install.inf": b"y", "Pack/demo.mp4": b"z" * 64, "../a.txt": b""}
            for archive in (_make_zip(root / "pack.zip", files), _make_tar(root / "pack.tar", files)):
                out = root / f"out-{archive.name}"
                with (
                    self.subTest(archive.name),
                    patch.object(archive_safe, "MAX_ARCHIVE_MEMBERS", 2),
                    patch.object(archive_safe, "MAX_ARCHIVE_ENTRY_BYTES", 8),
                ):
                    archive_safe.extract_archive_safely(archive, out, only=(".cur", ".inf"))
                    self.assertEqual(sorted(path.name for path in out.rglob("*.*")), ["Arrow.CUR", "install.inf"])
                    with self.assertRaises(ValueError):
                        archive_safe.extract_archive_safely(archive, out)

    def test_reported_limit_is_human_readable(self) -> None:
        self.assertEqual(archive_safe._format_limit(512 * 1024 * 1024), "512 MB")
        self.assertEqual(archive_safe._format_limit(12), "12 bytes")


class ArchiveNameTests(unittest.TestCase):
    # Text, and its encodings in an INF (ANSI) and in a ZIP (OEM); None where one has no such letters.
    NAMES = (
        ("割绳子 - 大 - 致美化", "gbk", "gbk"),
        ("正常选择.ani\n忙.ani\n候选.cur", "gbk", "gbk"),
        ("可莉 Cursor", "gbk", "gbk"),
        ("初音", "gbk", "gbk"),
        ("TinyHand KOFJI。", "gbk", "gbk"),
        ("テト代替.ani\nテトリンク.ani", "cp932", "cp932"),
        ("待ち状態", "cp932", "cp932"),
        ("일반 선택.cur\n커서", "cp949", "cp949"),
        ("Обычный выбор.cur\nЗанят.ani", "cp1251", "cp866"),
        ("КУРСОРЫ МЫШИ", "cp1251", "cp866"),
        ("Курсоры «Звезда» №1 © 2010", "cp1251", None),
        ("Señor créée Größe", "cp1252", "cp437"),
        ("À élève", "cp1252", None),
        ("Cursor ©", "cp1252", None),
        ("pâté", "cp1252", "cp437"),
        ("Con trỏ đẹp", "utf-8", "utf-8"),
        ("plain", "ascii", "ascii"),
    )

    def test_text_without_a_record_of_its_encoding(self) -> None:
        for text, ansi, oem in self.NAMES:
            with self.subTest(text):
                raw = text.encode(ansi)
                self.assertEqual(archive_safe.decode_unmarked(raw, cyrillic="cp1251", western="cp1252"), text)
                if oem:
                    raw = text.encode(oem)
                    self.assertEqual(archive_safe.decode_unmarked(raw, cyrillic="cp866", western="cp437"), text)

    def test_zip_names_in_a_code_page_are_read(self) -> None:
        for name, encoding in (("初音ミク", "cp932"), ("割绳子", "gbk"), ("Курсоры", "cp866"), ("Größe", "cp437")):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                # zipfile marks such names as UTF-8, so write others of the same length and swap them.
                raw = name.encode(encoding)
                stand_in = "#" * len(raw)
                archive = _make_zip(root / "theme.zip", {
                    f"{stand_in}/index.theme": b"[Icon Theme]\n", f"{stand_in}/cursors/default": b"Xcur",
                })
                archive.write_bytes(archive.read_bytes().replace(stand_in.encode(), raw))
                self.assertEqual([path.name for path in extract_themes_safely(archive, root / "out")], [name])


class ArchiveLinkTests(unittest.TestCase):
    FILES = {
        "Theme/index.theme": b"[Icon Theme]\nName=Theme\n",
        "Theme/cursors/default": b"Xcur",
        "Theme/d1/keep": b"x",
    }

    def _extract(self, root: Path, links: list[tuple[str, str]], suffix: str = ".tar") -> Path:
        archive = root / f"theme{suffix}"
        if suffix == ".zip":
            with zipfile.ZipFile(archive, "w") as handle:
                # Before the files, which must not be written through them.
                for name, target in links:
                    info = zipfile.ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = 0o120777 << 16
                    handle.writestr(info, target)
                for name, payload in self.FILES.items():
                    handle.writestr(name, payload)
        else:
            with tarfile.open(_make_tar(archive, self.FILES), "a") as handle:
                for name, target in links:
                    info = tarfile.TarInfo(name)
                    info.type = tarfile.SYMTYPE
                    info.linkname = target
                    handle.addfile(info)
        dest = root / f"dest{suffix}"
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
            [("Theme/cursors/left_ptr", "../../../outside")],
        ):
            for suffix in (".tar", ".zip"):
                with self.subTest(links=links, suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    self._symlinks_or_skip(root)
                    (root / "outside").write_text("secret", encoding="utf-8")
                    with self.assertRaises(ValueError):
                        self._extract(root, links, suffix)
                    left = [path for path in (root / f"dest{suffix}").rglob("*") if path.is_symlink()]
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

    def test_internal_links_and_chains_are_kept(self) -> None:
        links = [
            ("Theme/cursors/left_ptr", "arrow"),
            ("Theme/cursors/arrow", "default"),
            ("Theme/cursors/sub/hand", "../arrow"),
            ("Theme/also", "cursors"),
        ]
        for suffix in (".tar", ".zip"):
            with self.subTest(suffix), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._symlinks_or_skip(root)
                dest = self._extract(root, links, suffix)
                for name in ("cursors/left_ptr", "cursors/arrow", "cursors/sub/hand", "also/default"):
                    self.assertEqual((dest / "Theme" / name).read_bytes(), b"Xcur")
                self.assertTrue((dest / "Theme/cursors/left_ptr").is_symlink())

            # Most Windows PCs do not allow links: the same files, as copies.
            with (
                self.subTest(suffix, links=False),
                tempfile.TemporaryDirectory() as tmp,
                patch("os.symlink", side_effect=OSError("privilege not held")),
            ):
                dest = self._extract(Path(tmp), links, suffix)
                for name in ("cursors/left_ptr", "cursors/arrow", "cursors/sub/hand", "also/default"):
                    self.assertEqual((dest / "Theme" / name).read_bytes(), b"Xcur")
                    self.assertFalse((dest / "Theme" / name).is_symlink())
                self.assertEqual(sorted(path.name for path in (dest / "Theme").iterdir()),
                                 ["also", "cursors", "d1", "index.theme"])

    def test_hard_links_are_further_names_of_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = _make_tar(root / "theme.tar", self.FILES)
            for name, target, accepted in (
                ("Theme/cursors/left_ptr", "Theme/cursors/default", True),
                ("Theme/cursors/arrow", "../outside", False),
            ):
                with tarfile.open(archive, "a") as handle:
                    info = tarfile.TarInfo(name)
                    info.type = tarfile.LNKTYPE
                    info.linkname = target
                    handle.addfile(info)
                if accepted:
                    extract_themes_safely(archive, root / "dest")
                    self.assertEqual((root / "dest" / name).read_bytes(), b"Xcur")
                else:
                    (root / "outside").write_text("secret", encoding="utf-8")
                    with self.assertRaises(ValueError):
                        extract_themes_safely(archive, root / "refused")


if __name__ == "__main__":
    unittest.main()
