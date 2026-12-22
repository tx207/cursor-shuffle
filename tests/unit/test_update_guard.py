"""Updates must never lose the imported theme library.

The updater snapshots the library and leaves a guard behind; the next launch
compares that guard with the disk and restores only the packs that are gone.
These tests drive the guard without Qt, an installer, or a real update.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from cursor_shuffle.services import backup
from cursor_shuffle.services.backup import (
    create_update_snapshot,
    pre_update_backup_path,
    read_update_guard,
    restore_missing_themes_after_update,
    write_update_guard,
)
from cursor_shuffle.core.randomizer import default_settings


def _theme(root: Path, name: str) -> Path:
    theme = root / name
    (theme / "cursors").mkdir(parents=True)
    (theme / "index.theme").write_text(f"[Icon Theme]\nName={name}\n", encoding="utf-8")
    (theme / "cursors" / "default").write_bytes(b"Xcur" + b"\x00" * 32)
    return theme


class UpdateGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.icons = self.root / "icons"
        self.icons.mkdir()
        self.guard = self.root / "update-guard.json"
        self.snapshot = self.root  # backups and the guard share one folder

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _snapshot(self, **kwargs) -> dict:
        return create_update_snapshot(
            self.icons,
            default_settings(),
            from_version="1.1.2",
            to_version="1.1.3",
            directory=self.snapshot,
            guard_path=self.guard,
            **kwargs,
        )

    def test_theme_removed_by_an_update_is_restored(self) -> None:
        _theme(self.icons, "Pack")
        removed = _theme(self.icons, "Removed")
        snapshot = self._snapshot()
        self.assertEqual(sorted(snapshot["themes"]), ["Pack", "Removed"])

        # What the installer did: the pack is gone from the library.
        shutil.rmtree(removed)

        report = restore_missing_themes_after_update(self.icons, guard_path=self.guard)

        self.assertTrue(report["checked"])
        self.assertEqual(report["missing"], ["Removed"])
        self.assertEqual(report["restored"], ["Removed"])
        self.assertEqual(report["error"], "")
        self.assertTrue((self.icons / "Removed" / "cursors" / "default").is_file())
        # The guard is consumed and its own archive is cleaned up.
        self.assertFalse(self.guard.exists())
        self.assertFalse(Path(snapshot["backup"]).exists())

    def test_themes_still_on_disk_are_never_touched(self) -> None:
        theme = _theme(self.icons, "Pack")
        (theme / "index.theme").write_text("[Icon Theme]\nName=Edited\n", encoding="utf-8")
        snapshot = self._snapshot()

        report = restore_missing_themes_after_update(self.icons, guard_path=self.guard)

        self.assertTrue(report["checked"])
        self.assertEqual(report["restored"], [])
        self.assertEqual([p.name for p in self.icons.iterdir()], ["Pack"])
        self.assertIn("Edited", (theme / "index.theme").read_text(encoding="utf-8"))
        self.assertFalse(self.guard.exists())
        self.assertFalse(Path(snapshot["backup"]).exists())

    def test_missing_archive_is_reported_and_the_guard_is_cleared(self) -> None:
        _theme(self.icons, "Pack")
        snapshot = self._snapshot()
        Path(snapshot["backup"]).unlink()
        (self.icons / "Pack").rename(self.root / "moved-away")

        report = restore_missing_themes_after_update(self.icons, guard_path=self.guard)

        self.assertEqual(report["restored"], [])
        self.assertTrue(report["error"])
        self.assertFalse(self.guard.exists())

    def test_unsafe_theme_ids_in_the_guard_never_escape(self) -> None:
        _theme(self.icons, "Pack")
        self._snapshot()
        payload = json.loads(self.guard.read_text(encoding="utf-8"))
        payload["themes"] = ["../escape", "Pack"]
        self.guard.write_text(json.dumps(payload), encoding="utf-8")
        shutil.move(str(self.icons / "Pack"), str(self.root / "moved-away"))

        report = restore_missing_themes_after_update(self.icons, guard_path=self.guard)

        self.assertEqual(report["missing"], ["Pack"])
        self.assertEqual(report["restored"], ["Pack"])
        self.assertFalse((self.root / "escape").exists())
        self.assertFalse(self.guard.exists())

    def test_empty_library_leaves_no_snapshot_behind(self) -> None:
        snapshot = self._snapshot()

        self.assertEqual(snapshot["themes"], [])
        self.assertIsNone(snapshot["backup"])
        self.assertFalse(self.guard.exists())
        self.assertEqual([p.name for p in self.root.iterdir()], ["icons"])

    def test_no_guard_means_no_work(self) -> None:
        _theme(self.icons, "Pack")

        report = restore_missing_themes_after_update(self.icons, guard_path=self.guard)

        self.assertFalse(report["checked"])
        self.assertEqual(report["restored"], [])

    def test_guard_ignores_unreadable_marker(self) -> None:
        self.guard.write_text("{not json", encoding="utf-8")

        self.assertIsNone(read_update_guard(self.guard))
        report = restore_missing_themes_after_update(self.icons, guard_path=self.guard)
        self.assertFalse(report["checked"])

    def test_backup_name_records_both_versions(self) -> None:
        path = pre_update_backup_path(
            "1.1.2", "1.1.3 / beta", directory=self.root, now=1766400000.0
        )
        self.assertEqual(path.parent, self.root)
        self.assertTrue(path.name.startswith("pre-update-1.1.2-to-1.1.3-beta-"))
        self.assertTrue(path.name.endswith(".zip"))


class GuardWriteTests(unittest.TestCase):
    def test_write_update_guard_is_atomic_and_readable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard = root / "nested" / "update-guard.json"
            archive = root / "nested" / "pre-update-1.0.0-to-1.0.1.zip"

            write_update_guard(
                archive,
                ["A", "B"],
                from_version="1.0.0",
                to_version="1.0.1",
                guard_path=guard,
            )

            payload = read_update_guard(guard)
            self.assertEqual(payload["themes"], ["A", "B"])
            self.assertEqual(payload["backup"], str(archive))
            self.assertEqual(payload["from_version"], "1.0.0")
            self.assertEqual(
                sorted(path.name for path in guard.parent.iterdir()),
                ["update-guard.json"],
            )


class GuardCleanupTests(unittest.TestCase):
    def test_clear_only_removes_this_modules_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard = root / "update-guard.json"
            foreign = root / "my-own-backup.zip"
            foreign.write_bytes(b"PK")
            write_update_guard(foreign, ["A"], guard_path=guard)

            backup.clear_update_guard(guard, remove_backup=True)

            # A user archive that merely happens to be recorded is kept.
            self.assertTrue(foreign.is_file())
            self.assertFalse(guard.exists())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
