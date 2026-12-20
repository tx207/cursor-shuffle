"""Backup creation against unreadable, vanishing, or oversized theme trees."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle import backup
from cursor_shuffle.backup import create_backup
from cursor_shuffle.randomizer import default_settings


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
            manifest = create_backup(icons, default_settings(), root / "backup.zip")
            self.assertEqual(manifest["themes"], ["Pack"])


if __name__ == "__main__":
    unittest.main()
