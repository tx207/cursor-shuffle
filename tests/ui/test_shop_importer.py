"""M4 — download verification and safe import.

The spec's M4 acceptance list is implemented here as literal tests:

* a zip containing ``../`` — nothing may land outside the destination;
* a zip bomb — refused before the disk fills;
* an ``.exe`` renamed to ``.cur`` — refused on its magic bytes;
* cancelling mid-way — leaves nothing behind;
* and after every one of them, **no file has escaped the destination directory**.

Real hostile archives are built on disk, so this exercises the actual extraction
code rather than a mock.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from cursor_shuffle.ui.shop import config, importer, security  # noqa: E402
from cursor_shuffle.ui.shop.importer import ImportCancelled, ImportRefused  # noqa: E402

#: A real Windows CUR header: reserved=0, type=2, one entry.
CUR_BYTES = b"\x00\x00\x02\x00\x01\x00\x20\x20\x00\x00\x01\x00\x18\x00" + b"\x00" * 64
#: A real Windows executable header.
EXE_BYTES = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00" + b"\x00" * 64
ANI_BYTES = b"RIFF" + b"\x24\x00\x00\x00" + b"ACON" + b"anih" + b"\x00" * 32


def make_zip(path: Path, members: dict[str, bytes], *, symlink: str | None = None) -> Path:
    """Write a real zip archive with exactly the members given."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
        if symlink is not None:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (0o120777 << 16)  # S_IFLNK
            archive.writestr(info, "/etc/passwd")
    return path


def snapshot(root: Path) -> set[str]:
    """Every path under ``root``, for detecting anything that escaped."""
    found: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            found.add(str(Path(dirpath) / name))
    return found


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="shop-import-test-"))
        self.dest = self.tmp / "dest"
        self.dest.mkdir(parents=True, exist_ok=True)
        #: A sibling directory that must never receive anything.
        self.outside = self.tmp / "outside"
        self.outside.mkdir(parents=True, exist_ok=True)
        self.before = snapshot(self.tmp)
        #: Paths the test itself creates on purpose (the archive, a library);
        #: these are *expected* outside ``dest`` and are not "escapes".
        self.intentional: list[Path] = [self.dest]

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def archive(self, name: str, members: dict[str, bytes], *, symlink: str | None = None) -> Path:
        """Build a real zip the test deliberately places next to ``dest``."""
        path = make_zip(self.tmp / name, members, symlink=symlink)
        self.intentional.append(path)
        return path

    def allow(self, path: Path) -> Path:
        """Declare a directory the test writes to on purpose (e.g. the library)."""
        self.intentional.append(path)
        return path

    def assert_nothing_escaped(self) -> None:
        """No file may appear outside the directories this test owns."""
        after = snapshot(self.tmp)
        new = after - self.before
        roots = [p.resolve() for p in self.intentional]
        for entry in new:
            path = Path(entry).resolve()
            if any(path == root or root in path.parents for root in roots):
                continue
            self.fail(f"file escaped the destination directory: {entry}")


class MagicByteTests(TempCase):
    """Never trust the extension — always check what the bytes really are."""

    def test_exe_renamed_to_cur_is_refused(self) -> None:
        """M4 acceptance: an .exe renamed to .cur must not be imported."""
        fake = self.allow(self.tmp / "innocent.cur")
        fake.write_bytes(EXE_BYTES)
        result = importer.inspect_download(fake)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "executable")
        self.assertFalse(importer.is_importable(fake))

    def test_exe_renamed_to_zip_is_refused(self) -> None:
        fake = self.allow(self.tmp / "pack.zip")
        fake.write_bytes(EXE_BYTES)
        self.assertFalse(importer.inspect_download(fake).allowed)

    def test_exe_renamed_to_ani_is_refused(self) -> None:
        fake = self.allow(self.tmp / "cursor.ani")
        fake.write_bytes(EXE_BYTES)
        self.assertFalse(importer.inspect_download(fake).allowed)

    def test_real_cur_is_accepted(self) -> None:
        good = self.allow(self.tmp / "arrow.cur")
        good.write_bytes(CUR_BYTES)
        result = importer.inspect_download(good)
        self.assertTrue(result.allowed, result.reason)
        self.assertEqual(result.kind, "cur")

    def test_real_ani_is_accepted(self) -> None:
        good = self.allow(self.tmp / "spin.ani")
        good.write_bytes(ANI_BYTES)
        self.assertTrue(importer.inspect_download(good).allowed)

    def test_real_zip_is_accepted(self) -> None:
        good = self.archive("pack.zip", {"arrow.cur": CUR_BYTES})
        self.assertTrue(importer.inspect_download(good).allowed)

    def test_rar_and_7z_are_not_importable(self) -> None:
        for name, head in (("pack.rar", b"Rar!\x1a\x07\x00"), ("pack.7z", b"7z\xbc\xaf\x27\x1c")):
            with self.subTest(name=name):
                path = self.allow(self.tmp / name)
                path.write_bytes(head + b"\x00" * 64)
                result = importer.inspect_download(path)
                self.assertFalse(result.allowed)
                self.assertIn(result.reason, ("dangerous-suffix", "unsupported-suffix"))

    def test_executable_suffixes_are_always_refused(self) -> None:
        for name in ("x.exe", "x.bat", "x.dll", "x.msi", "x.sh", "x.ps1", "x.lnk"):
            with self.subTest(name=name):
                path = self.allow(self.tmp / name)
                path.write_bytes(CUR_BYTES)
                self.assertFalse(importer.inspect_download(path).allowed)

    def test_empty_and_missing_files_are_refused(self) -> None:
        empty = self.allow(self.tmp / "empty.zip")
        empty.write_bytes(b"")
        self.assertEqual(importer.inspect_download(empty).reason, "empty")
        self.assertEqual(importer.inspect_download(self.tmp / "nope.zip").reason, "missing")

    def test_oversized_file_is_refused(self) -> None:
        big = self.allow(self.tmp / "big.zip")
        with open(big, "wb") as handle:
            handle.write(b"PK\x03\x04")
            handle.truncate(config.MAX_DOWNLOAD_BYTES + 1)
        self.assertEqual(importer.inspect_download(big).reason, "too-large")

    def test_sniff_recognises_each_format(self) -> None:
        self.assertEqual(security.sniff_kind(EXE_BYTES), "exe")
        self.assertEqual(security.sniff_kind(CUR_BYTES), "cur")
        self.assertEqual(security.sniff_kind(ANI_BYTES), "ani")
        self.assertEqual(security.sniff_kind(b"PK\x03\x04rest"), "zip")
        self.assertEqual(security.sniff_kind(b"Rar!\x1a"), "rar")
        self.assertEqual(security.sniff_kind(b""), "")


class PathTraversalZipTests(TempCase):
    """M4 acceptance: a zip containing ../ must not escape the destination."""

    def test_dotdot_members_are_dropped_and_nothing_escapes(self) -> None:
        archive = self.archive("evil.zip", {
            "../../escaped.cur": CUR_BYTES,
            "../escaped2.cur": CUR_BYTES,
            "sub/../../escaped3.cur": CUR_BYTES,
            "safe/arrow.cur": CUR_BYTES,
        })
        result = importer.unpack_safely(archive, self.dest)
        self.assertTrue(result.ignored, "the traversing members must be reported as ignored")
        self.assert_nothing_escaped()
        # The one honest member still lands correctly.
        self.assertEqual([p.name for p in result.cursor_files], ["arrow.cur"])

    def test_absolute_members_are_dropped(self) -> None:
        archive = self.archive("abs.zip", {
            "/etc/passwd.cur": CUR_BYTES,
            "/tmp/absolute.cur": CUR_BYTES,
        })
        importer.unpack_safely(archive, self.dest)
        self.assert_nothing_escaped()
        self.assertFalse((self.tmp / "absolute.cur").exists())

    def test_windows_style_absolute_and_drive_letters_are_dropped(self) -> None:
        archive = self.archive("win.zip", {
            "C:\\Windows\\System32\\evil.cur": CUR_BYTES,
            "\\\\server\\share\\unc.cur": CUR_BYTES,
            "..\\..\\windows.cur": CUR_BYTES,
        })
        importer.unpack_safely(archive, self.dest)
        self.assert_nothing_escaped()

    def test_windows_reserved_names_are_dropped(self) -> None:
        archive = self.archive("reserved.zip", {
            "CON.cur": CUR_BYTES,
            "nul.cur": CUR_BYTES,
            "COM1.cur": CUR_BYTES,
        })
        result = importer.unpack_safely(archive, self.dest)
        self.assertEqual(result.cursor_files, [], "reserved device names must never be written")
        self.assert_nothing_escaped()

    def test_symlink_members_are_dropped(self) -> None:
        archive = self.archive("link.zip", {"safe.cur": CUR_BYTES}, symlink="evil-link")
        result = importer.unpack_safely(archive, self.dest)
        self.assertTrue(any("evil-link" in name for name in result.ignored))
        self.assertFalse((self.dest / "evil-link").exists())
        self.assertFalse((self.dest / "evil-link").is_symlink())
        self.assert_nothing_escaped()

    def test_nested_traversal_in_a_deep_path_is_dropped(self) -> None:
        archive = self.archive("deep.zip", {"a/b/c/../../../../escaped.cur": CUR_BYTES})
        importer.unpack_safely(archive, self.dest)
        self.assert_nothing_escaped()

    def test_every_kept_file_is_really_inside_the_destination(self) -> None:
        archive = self.archive("mixed.zip", {
            "ok/one.cur": CUR_BYTES,
            "../two.cur": CUR_BYTES,
            "ok/two.ani": ANI_BYTES,
        })
        result = importer.unpack_safely(archive, self.dest)
        dest_resolved = self.dest.resolve()
        for path in result.cursor_files + result.inf_files:
            resolved = path.resolve()
            self.assertTrue(resolved == dest_resolved or dest_resolved in resolved.parents)
        self.assert_nothing_escaped()


class ZipBombTests(TempCase):
    """M4 acceptance: a zip bomb is refused, not expanded."""

    def test_declared_huge_expansion_is_refused_before_writing(self) -> None:
        """10 GB of zeros compress to almost nothing; it must never be written."""
        bomb = self.allow(self.tmp / "bomb.zip")
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("bomb.cur", b"\x00" * (config.MAX_UNPACKED_BYTES + 1024))
        with self.assertRaises(ImportRefused) as caught:
            importer.unpack_safely(bomb, self.dest)
        self.assertEqual(str(caught.exception), "archive-too-large")
        self.assert_nothing_escaped()

    def test_actual_decompressed_bytes_are_bounded(self) -> None:
        """The declared size is attacker-controlled, so the real output is capped."""
        archive = self.allow(self.tmp / "sneaky.zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
            for index in range(4):
                handle.writestr(f"part{index}.cur", b"\x00" * (2 * 1024 * 1024))
        with self.assertRaises(ImportRefused):
            importer.unpack_safely(archive, self.dest, max_bytes=1024 * 1024)
        self.assert_nothing_escaped()

    def test_too_many_files_is_refused(self) -> None:
        archive = self.allow(self.tmp / "many.zip")
        with zipfile.ZipFile(archive, "w") as handle:
            for index in range(60):
                handle.writestr(f"f{index}.cur", CUR_BYTES)
        with self.assertRaises(ImportRefused) as caught:
            importer.unpack_safely(archive, self.dest, max_files=10)
        self.assertEqual(str(caught.exception), "too-many-files")
        self.assert_nothing_escaped()

    def test_default_limits_match_the_configuration(self) -> None:
        self.assertEqual(config.MAX_UNPACKED_BYTES, 300 * 1024 * 1024)
        self.assertEqual(config.MAX_ARCHIVE_FILES, 500)
        self.assertEqual(config.MAX_DOWNLOAD_BYTES, 100 * 1024 * 1024)
        self.assertEqual(config.MAX_CONCURRENT_DOWNLOADS, 2)
        source = Path("cursor_shuffle/ui/shop/importer.py").read_text(encoding="utf-8")
        self.assertIn("max_files: int = config.MAX_ARCHIVE_FILES", source)
        self.assertIn("max_bytes: int = config.MAX_UNPACKED_BYTES", source)


class OnlyCursorsSurviveTests(TempCase):
    """Anything that is not a cursor is ignored; .inf is text only."""

    def test_non_cursor_files_are_deleted_not_kept(self) -> None:
        archive = self.archive("mixed2.zip", {
            "arrow.cur": CUR_BYTES,
            "payload.exe": EXE_BYTES,
            "install.bat": b"@echo off",
            "run.sh": b"#!/bin/sh\nrm -rf /",
            "page.html": b"<script>alert(1)</script>",
            "cursor.dll": EXE_BYTES,
        })
        result = importer.unpack_safely(archive, self.dest)
        self.assertEqual([p.name for p in result.cursor_files], ["arrow.cur"])
        kept = {p.name for p in importer._walk_files(self.dest)}
        self.assertEqual(kept, {"arrow.cur"}, f"only cursor files may remain, found {kept}")
        self.assert_nothing_escaped()

    def test_inf_is_kept_as_text_and_read_as_text_only(self) -> None:
        inf_text = "[Default.Install]\nArrow = arrow.cur\nIBeam = beam.cur\n"
        archive = self.archive("pack.zip", {
            "arrow.cur": CUR_BYTES,
            "installer.inf": inf_text.encode("utf-8"),
        })
        result = importer.unpack_safely(archive, self.dest)
        self.assertEqual([p.name for p in result.inf_files], ["installer.inf"])
        text = importer.read_inf_as_text(result.inf_files[0])
        self.assertIn("Arrow = arrow.cur", text)
        # Reading it must not have executed anything or created extra files.
        kept = {p.name for p in importer._walk_files(self.dest)}
        self.assertEqual(kept, {"arrow.cur", "installer.inf"})

    def test_undecodable_inf_is_read_without_raising(self) -> None:
        bad = self.allow(self.tmp / "bad.inf")
        bad.write_bytes(b"\xff\xfe\x00\x01broken\x80\x81")
        self.assertIsInstance(importer.read_inf_as_text(bad), str)

    def test_inf_read_is_bounded(self) -> None:
        big = self.allow(self.tmp / "big.inf")
        big.write_bytes(b"A" * 5000)
        self.assertLessEqual(len(importer.read_inf_as_text(big, limit=100)), 100)


class CancelMidwayTests(TempCase):
    """M4 acceptance: cancelling part-way leaves nothing behind."""

    def test_cancel_before_writing_anything(self) -> None:
        archive = self.archive("pack.zip", {f"f{i}.cur": CUR_BYTES for i in range(10)})
        with self.assertRaises(ImportCancelled):
            importer.unpack_safely(archive, self.dest, cancel=lambda: True)
        self.assertEqual(importer._walk_files(self.dest), [], "nothing may be written after a cancel")
        self.assert_nothing_escaped()

    def test_cancel_part_way_through_leaves_nothing_outside_dest(self) -> None:
        archive = self.archive("pack2.zip", {f"f{i}.cur": CUR_BYTES for i in range(20)})
        counter = {"n": 0}

        def cancel() -> bool:
            counter["n"] += 1
            return counter["n"] > 5

        with self.assertRaises(ImportCancelled):
            importer.unpack_safely(archive, self.dest, cancel=cancel)
        self.assert_nothing_escaped()

    def test_cancel_during_install_removes_the_staging_directory(self) -> None:
        source = self.allow(self.tmp / "pack")
        source.mkdir()
        (source / "arrow.cur").write_bytes(CUR_BYTES)
        library = self.allow(self.tmp / "library")
        library.mkdir()
        with self.assertRaises(ImportCancelled):
            importer.install_atomically(source, library, "neon-cursor", cancel=lambda: True)
        self.assertFalse((library / "neon-cursor").exists())
        self.assertEqual(list(library.iterdir()), [], "a cancelled install must leave no staging dir")


class AtomicInstallTests(TempCase):
    """Packs are built in staging and renamed, never half-written."""

    def setUp(self) -> None:
        super().setUp()
        self.library = self.allow(self.tmp / "library")
        self.library.mkdir()

    def _source(self) -> Path:
        source = self.allow(self.tmp / "src")
        (source / "cursors").mkdir(parents=True, exist_ok=True)
        (source / "cursors" / "arrow.cur").write_bytes(CUR_BYTES)
        (source / "index.theme").write_text("[Icon Theme]\nName=Neon\n", encoding="utf-8")
        return source

    def test_install_moves_the_pack_into_the_library(self) -> None:
        final = importer.install_atomically(self._source(), self.library, "neon-cursor")
        self.assertTrue(final.is_dir())
        self.assertTrue((final / "cursors" / "arrow.cur").exists())
        self.assertEqual([p.name for p in self.library.iterdir()], ["neon-cursor"],
                         "no staging directory may be left behind")

    def test_reinstalling_replaces_the_old_pack(self) -> None:
        importer.install_atomically(self._source(), self.library, "neon-cursor")
        source = self._source()
        (source / "cursors" / "beam.cur").write_bytes(CUR_BYTES)
        final = importer.install_atomically(source, self.library, "neon-cursor")
        self.assertTrue((final / "cursors" / "beam.cur").exists())
        self.assertEqual([p.name for p in self.library.iterdir()], ["neon-cursor"])

    def test_bad_pack_ids_are_refused(self) -> None:
        for bad in ("../evil", "/abs", "UPPER", "", "a/b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ImportRefused):
                    importer.install_atomically(self._source(), self.library, bad)
        self.assertEqual(list(self.library.iterdir()), [])

    def test_a_failure_leaves_the_library_untouched(self) -> None:
        with self.assertRaises(Exception):
            importer.install_atomically(self.tmp / "does-not-exist", self.library, "neon-cursor")
        self.assertFalse((self.library / "neon-cursor").exists())
        self.assertEqual(list(self.library.iterdir()), [])


class EndToEndImportTests(TempCase):
    """The whole pipeline on a hostile archive: verify → unpack → install."""

    def test_hostile_archive_yields_only_the_safe_cursor_inside_the_library(self) -> None:
        archive = self.archive("download.zip", {
            "neon/arrow.cur": CUR_BYTES,
            "neon/beam.ani": ANI_BYTES,
            "../../evil.cur": CUR_BYTES,
            "payload.exe": EXE_BYTES,
            "run.bat": b"@echo off",
            "neon/installer.inf": b"[Default.Install]\nArrow=arrow.cur\n",
        })
        inspected = importer.inspect_download(archive)
        self.assertTrue(inspected.allowed)

        result = importer.unpack_safely(archive, self.dest)
        self.assertEqual(sorted(p.name for p in result.cursor_files), ["arrow.cur", "beam.ani"])

        library = self.allow(self.tmp / "library")
        library.mkdir()
        final = importer.install_atomically(self.dest, library, "neon-cursor")

        self.assert_nothing_escaped()
        installed = {p.name for p in importer._walk_files(final)}
        self.assertIn("arrow.cur", installed)
        self.assertNotIn("payload.exe", installed)
        self.assertNotIn("run.bat", installed)

    def test_disguised_executable_never_reaches_the_importer(self) -> None:
        disguised = self.allow(self.tmp / "arrow.cur")
        disguised.write_bytes(EXE_BYTES)
        self.assertFalse(importer.is_importable(disguised))
        self.assert_nothing_escaped()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
