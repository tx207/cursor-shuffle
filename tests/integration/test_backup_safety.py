"""Backup creation against unreadable, vanishing, or oversized theme trees."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import unittest
import zipfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.services import backup
from cursor_shuffle.services.backup import create_backup
from cursor_shuffle.core.i18n import tr
from cursor_shuffle.core.randomizer import default_settings, migrate_triggers


def _theme(root: Path, name: str, files: dict[str, bytes] | None = None) -> Path:
    theme = root / name
    (theme / "cursors").mkdir(parents=True)
    (theme / "index.theme").write_text(
        f"[Icon Theme]\nName={name}\nInherits=Adwaita\n", encoding="utf-8"
    )
    (theme / "cursors" / "default").write_bytes(b"Xcur" + b"\x00" * 32)
    for relative, payload in (files or {}).items():
        path = theme / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    return theme


def _symlink(target, link: Path, **options) -> None:
    """Create a symlink or skip the test where the OS refuses to."""
    try:
        os.symlink(target, link, **options)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - Windows
        raise unittest.SkipTest(f"symlinks unavailable: {exc}")


class BackupCreationTests(unittest.TestCase):
    def test_backup_has_no_leftover_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            icons.mkdir()
            _theme(icons, "Pack")
            archive = root / "out" / "backup.zip"
            create_backup(icons, default_settings(), archive)
            self.assertTrue(archive.is_file())
            self.assertEqual(
                sorted(path.name for path in archive.parent.iterdir()), ["backup.zip"]
            )

    def test_file_deleted_between_stat_and_write_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            icons.mkdir()
            theme = _theme(icons, "Pack", {"cursors/extra": b"Xcur" + b"\x00" * 16})
            victim = theme / "cursors" / "extra"
            archive = root / "backup.zip"
            real_write = zipfile.ZipFile.write
            state = {"deleted": False}

            def racing_write(self, filename, arcname=None, *args, **kwargs):
                # Exactly the race the helper guards: stat() succeeded, then the
                # file disappeared before its bytes were added.
                if Path(filename) == victim and not state["deleted"]:
                    state["deleted"] = True
                    victim.unlink()
                return real_write(self, filename, arcname, *args, **kwargs)

            with patch.object(zipfile.ZipFile, "write", racing_write):
                manifest = create_backup(icons, default_settings(), archive)
            self.assertTrue(state["deleted"])
            self.assertEqual(manifest["themes"], ["Pack"])
            with zipfile.ZipFile(archive) as zf:
                names = zf.namelist()
            self.assertTrue(any(name.endswith("index.theme") for name in names))
            self.assertFalse(any(name.endswith("cursors/extra") for name in names))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX only")
    def test_special_files_are_never_written(self) -> None:
        """A FIFO would block ``zipfile.write`` forever, so it must be skipped."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            icons.mkdir()
            theme = _theme(icons, "Pack")
            fifo = theme / "cursors" / "pipe"
            os.mkfifo(fifo)
            self.assertTrue(stat.S_ISFIFO(fifo.lstat().st_mode))
            archive = root / "backup.zip"
            manifest = create_backup(icons, default_settings(), archive)
            self.assertEqual(manifest["themes"], ["Pack"])
            with zipfile.ZipFile(archive) as zf:
                self.assertFalse(any("pipe" in name for name in zf.namelist()))

    def test_total_size_limit_is_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            icons.mkdir()
            _theme(icons, "Pack", {"cursors/big": b"\x00" * 4096})
            archive = root / "backup.zip"
            with patch.object(backup, "MAX_BACKUP_TOTAL_BYTES", 1024):
                with self.assertRaises(ValueError) as caught:
                    create_backup(icons, default_settings(), archive)
            self.assertIn("MB", str(caught.exception))
            self.assertFalse(archive.exists(), "a failed backup must not leave a file")

    def test_generated_packs_are_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            icons.mkdir()
            _theme(icons, "Pack")
            _theme(icons, "CursorShuffle-Mixed")
            _theme(icons, "CursorShufflePreview-0123")
            manifest = create_backup(icons, default_settings(), root / "backup.zip")
            self.assertEqual(manifest["themes"], ["Pack"])

    def test_cancelling_a_backup_leaves_no_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            icons.mkdir()
            _theme(icons, "A")
            _theme(icons, "B")
            seen: list[str] = []

            def cancel_at_second_theme(_percent: int, theme_id: str) -> None:
                seen.append(theme_id)
                if theme_id == "B":
                    raise KeyboardInterrupt

            output = root / "out"
            with self.assertRaises(KeyboardInterrupt):
                create_backup(
                    icons, default_settings(), output / "backup.zip",
                    progress=cancel_at_second_theme,
                )
            self.assertEqual(seen, ["A", "B"])
            self.assertEqual(list(output.iterdir()), [])

    def test_cancelling_a_restore_keeps_the_installed_themes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            _theme(source, "A")
            _theme(source, "B")
            archive = root / "backup.zip"
            create_backup(source, default_settings(), archive)

            target = root / "target"
            target.mkdir()
            _theme(target, "A", {"mine.txt": b"keep"})

            def cancel_at_second_theme(_percent: int, theme_id: str) -> None:
                if theme_id == "B":
                    raise KeyboardInterrupt

            with self.assertRaises(KeyboardInterrupt):
                backup.restore_backup(
                    archive, target, safety_backup_dir=root / "safety",
                    progress=cancel_at_second_theme,
                )
            self.assertEqual([path.name for path in target.iterdir()], ["A"])
            self.assertEqual((target / "A" / "mine.txt").read_bytes(), b"keep")


def _unusual_themes(icons: Path) -> None:
    """Themes as people have them, each of which once made the backup useless."""
    chain = _theme(icons, "Chain") / "cursors"
    # Listed before what they lead to, so they cannot be restored in this order.
    for name, target in (("a", "b"), ("b", "c"), ("c", "default")):
        _symlink(target, chain / name)
    _theme(icons, "OwnManifest", {"manifest.json": b"{}"})
    linked = _theme(icons, "LinkedFolder", {"cursors_24/default": b"Xcur24"})
    (linked / "cursors" / "default").unlink()
    (linked / "cursors").rmdir()
    _symlink("cursors_24", linked / "cursors", target_is_directory=True)
    only_links = _theme(icons, "OnlyLinks", {"shared/arrow": b"Xcurshared"}) / "cursors"
    (only_links / "default").unlink()
    _symlink(os.path.join("..", "shared", "arrow"), only_links / "default")  # Windows ignores "/"
    _symlink("nowhere", _theme(icons, "DeadLink") / "cursors" / "help")
    absolute = _theme(icons, "Absolute") / "cursors"
    _symlink(absolute / "default", absolute / "left_ptr")
    os.utime(_theme(icons, "Old") / "cursors" / "default", (0, 0))  # 1970, as from some packagers


def _contents(icons: Path) -> dict[str, bytes]:
    return {
        path.relative_to(icons).as_posix(): path.read_bytes()
        for theme in icons.iterdir() for path in (theme, *theme.rglob("*"), *(theme / "cursors").iterdir())
        if path.is_file()
    }


class UnusualThemeTests(unittest.TestCase):
    def test_every_theme_comes_back_complete(self) -> None:
        for links_allowed in (True, False):  # Windows needs a special right for links
            with self.subTest(links_allowed=links_allowed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                icons, target = root / "icons", root / "target"
                icons.mkdir()
                _unusual_themes(icons)
                expected = _contents(icons)
                create_backup(icons, default_settings(), root / "backup.zip")
                shutil.rmtree(icons)  # absolute links must not find their old place
                refuse = patch("cursor_shuffle.core.archive_safe.os.symlink", side_effect=OSError)
                with nullcontext() if links_allowed else refuse:
                    backup.restore_backup(root / "backup.zip", target, safety_backup_dir=root / "safety")
                self.assertEqual(_contents(target), expected)


    def test_a_dead_link_that_points_outside_is_still_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            theme = _theme(root / "icons", "Outside")
            _symlink(os.path.join("..", "..", "nowhere"), theme / "cursors" / "help")
            with self.assertRaises(ValueError):
                create_backup(root / "icons", default_settings(), root / "backup.zip")


class DamagedBackupTests(unittest.TestCase):
    def test_a_file_that_is_not_a_zip_is_an_invalid_backup(self) -> None:
        # BadZipFile escaped the window's except clause, which showed nothing.
        with tempfile.TemporaryDirectory() as tmp:
            bogus = Path(tmp) / "backup.zip"
            bogus.write_text("not a zip", encoding="utf-8")
            for action in (
                lambda: backup.inspect_backup(bogus),
                lambda: backup.restore_backup(bogus, Path(tmp) / "icons"),
            ):
                with self.assertRaises(ValueError) as caught:
                    action()
                self.assertEqual(str(caught.exception), tr("err_backup_invalid"))


class RestoredTriggerTests(unittest.TestCase):
    def test_legacy_startup_trigger_is_dropped_on_load(self) -> None:
        current = default_settings()
        current.update(shuffle_triggers=["startup"], random_on_start=True)
        merged = backup.merge_restored_settings(current, {"shuffle_triggers": ["timer"]})
        migrate_triggers(merged)  # runs on every load
        self.assertEqual(merged["shuffle_triggers"], ["timer"])
        self.assertNotIn("random_on_start", merged)


if __name__ == "__main__":
    unittest.main()
