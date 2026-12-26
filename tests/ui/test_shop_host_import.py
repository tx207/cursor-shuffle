"""ShopHostAdapter.import_download: the refusal and error branches.

The happy path is covered by the integration tests; these pin what happens
when an import must *not* install anything: bad ids, no library, an archive
without cursors, a refused archive, and a disk error.  Each must report to the
user, return ``None``, and leave no staging folder behind.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from cursor_shuffle.core.i18n import tr as tr_key
from cursor_shuffle.ui.shop import config, importer
from cursor_shuffle.ui.shop.host import ShopHostAdapter

HOST = "cursor_shuffle.ui.shop.host"


class _FakeMain:
    def __init__(self) -> None:
        self.toasts: list[tuple[str, str]] = []
        self.refreshed = 0

    def show_toast(self, message: str, kind: str = "success") -> None:
        self.toasts.append((message, kind))

    def refresh(self) -> None:
        self.refreshed += 1


class ImportDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        QApplication.instance() or QApplication([])
        self.tmp = Path(tempfile.mkdtemp(prefix="shop-import-"))
        self.library = self.tmp / "library"
        self.library.mkdir()
        self.staging_root = self.tmp / "staging-root"
        self.main = _FakeMain()
        self.host = ShopHostAdapter(self.main)
        self.archive = self.tmp / "pack.zip"
        self.archive.write_bytes(b"PK")
        self.installed: list = []
        self.host.installedChanged.connect(lambda: self.installed.append("changed"))
        self.host.packInstalled.connect(lambda pid, theme: self.installed.append((pid, theme)))

        patches = [
            patch.object(config, "download_staging_dir", return_value=self.staging_root),
            patch("cursor_shuffle.ui.deps.dep", side_effect=self._dep),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _dep(self, name: str):
        if name == "USER_THEMES":
            return self.library
        raise KeyError(name)

    def _unpack_that_creates_staging(self, archive, staging, *_a, **_k):
        staging.mkdir(parents=True, exist_ok=True)
        (staging / "junk.txt").write_text("x", encoding="utf-8")
        raise importer.ImportRefused("bad archive")

    def test_invalid_pack_id_is_refused_before_touching_anything(self) -> None:
        with patch(f"{HOST}.importer.unpack_safely") as unpack:
            self.assertIsNone(self.host.import_download("../escape", self.archive))
        unpack.assert_not_called()
        self.assertEqual(self.main.toasts, [])

    def test_missing_library_folder_is_refused(self) -> None:
        with patch.object(self.host, "_library_dir", return_value=None), \
                patch(f"{HOST}.importer.unpack_safely") as unpack:
            self.assertIsNone(self.host.import_download("neon-cursor", self.archive))
        unpack.assert_not_called()

    def test_archive_without_cursors_reports_an_error(self) -> None:
        empty = SimpleNamespace(cursor_files=[])
        with patch(f"{HOST}.importer.unpack_safely", return_value=empty):
            self.assertIsNone(self.host.import_download("neon-cursor", self.archive))
        self.assertEqual(self.main.toasts, [(tr_key("shop_import_no_cursors"), "error")])
        self.assertEqual(self.installed, [], "nothing may be announced as installed")

    def test_refused_archive_is_reported_and_its_staging_is_removed(self) -> None:
        with patch(f"{HOST}.importer.unpack_safely", side_effect=self._unpack_that_creates_staging):
            self.assertIsNone(self.host.import_download("neon-cursor", self.archive))
        self.assertEqual(self.main.toasts[-1][1], "error")
        self.assertIn("bad archive", self.main.toasts[-1][0])
        self.assertFalse((self.staging_root / "unpack-neon-cursor").exists(),
                         "a refused import must not leave unpacked files behind")
        self.assertEqual(self.installed, [])

    def test_disk_error_is_reported_as_a_disk_problem(self) -> None:
        with patch(f"{HOST}.importer.unpack_safely", side_effect=OSError("disk full")):
            self.assertIsNone(self.host.import_download("neon-cursor", self.archive))
        self.assertEqual(self.main.toasts[-1][1], "error")
        self.assertEqual(self.installed, [])

    def test_successful_install_announces_and_refreshes_once(self) -> None:
        ok = SimpleNamespace(cursor_files=["arrow.cur"])
        with patch(f"{HOST}.importer.unpack_safely", return_value=ok), \
                patch.object(self.host, "_install_unpacked", return_value="neon-cursor"):
            self.assertEqual(self.host.import_download("neon-cursor", self.archive), "neon-cursor")
        self.assertEqual(self.main.refreshed, 1)
        self.assertEqual(self.installed, ["changed", ("neon-cursor", "neon-cursor")])


if __name__ == "__main__":
    unittest.main()
