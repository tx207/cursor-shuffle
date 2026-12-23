"""Backup and restore driven through the window, the way a user triggers them."""

from __future__ import annotations

import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from cursor_shuffle.core.randomizer import default_settings
from cursor_shuffle.ui import MainWindow
from cursor_shuffle.cursors.xcursor import load_theme_info


class BackupRestoreUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.icons = root / "icons"
        theme = self.icons / "Demo"
        (theme / "cursors").mkdir(parents=True)
        (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
        (theme / "cursors" / "default").write_bytes(b"Xcur" + b"\0" * 32)
        self.archive = root / "backup.zip"
        self.messages: list[tuple[str, str]] = []
        settings = default_settings()
        settings.update(
            language="en", hotkey="", size=32, shuffle_triggers=["startup"], blz_guide_seen=True,
            startup_delay_seconds=0, random_included=[], random_included_initialized=True,
        )

        def scan(*_args, **_kwargs):
            infos = (load_theme_info(path) for path in sorted(self.icons.iterdir()))
            return [{**info, "user": True} for info in infos if info]

        def record(kind):
            def show(_parent, _title, text, *_args):
                self.messages.append((kind, text))
                return QMessageBox.StandardButton.Ok

            return show

        ui = "cursor_shuffle.ui."
        for patcher in (
            # A listening IPC server would outlive this test and answer (or not)
            # the command-line tests that run later.
            patch.object(MainWindow, "setup_ipc_server"),
            patch(ui + "load_settings_file", return_value=settings),
            patch(ui + "save_settings_file"),
            patch(ui + "USER_THEMES", self.icons),
            patch(ui + "main_window.CONFIG_DIR", root / "config"),
            patch("cursor_shuffle.services.backup.get_config_dir", return_value=root / "config"),
            patch(ui + "scan_themes", scan),
            patch(ui + "apply_theme", return_value=(True, [])),
            patch(ui + "reset_to_default", return_value=(True, [])),
            patch(ui + "GlobalMouseClickListener.start", return_value=True),
            patch(ui + "GlobalMouseClickListener.stop"),
            patch(ui + "is_autostart_enabled", return_value=False),
            patch(ui + "is_gnome_shortcut_registered", return_value=False),
            patch(ui + "is_desktop_launcher_installed", return_value=False),
            patch(ui + "detect_gnome_tray_support", return_value=(False, "")),
            patch(ui + "QFileDialog.getSaveFileName", return_value=(str(self.archive), "")),
            patch(ui + "QFileDialog.getOpenFileName", return_value=(str(self.archive), "")),
            patch(ui + "QMessageBox.question", return_value=QMessageBox.StandardButton.Yes),
            patch(ui + "QMessageBox.information", record("information")),
            patch(ui + "QMessageBox.critical", record("critical")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.window = MainWindow(start_hidden=True)
        self.addCleanup(self._close)

    def _close(self) -> None:
        self.window._quitting = True
        self.window.preview.shutdown()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _finish_background_work(self) -> None:
        deadline = time.monotonic() + 10
        while self.window._background_tasks and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertEqual(self.window._background_tasks, [])

    def test_backup_then_restore_round_trip(self) -> None:
        window = self.window
        window.create_backup_archive()
        self._finish_background_work()
        self.assertNotIn("critical", [kind for kind, _ in self.messages], self.messages)
        with zipfile.ZipFile(self.archive) as bundle:
            self.assertIn("cursor-shuffle-backup/themes/Demo/index.theme", bundle.namelist())

        # State that lives only on this machine and is not part of a backup.
        local = {
            "cursor_mappings": {"Demo": {"help": "default"}},
            "shuffle_history": ["Demo"],
            "shuffle_stats": {"Demo": 3},
            "mixed_theme_id": "CursorShuffleMixed-abc",
            "preview_click_hint_seen": True,
        }
        window.settings.update(local)
        window.settings["size"] = 48
        shutil.rmtree(self.icons / "Demo")
        self.messages.clear()

        with patch.object(window, "randomize") as shuffle:
            window.restore_backup_archive()
            self._finish_background_work()
            QTest.qWait(20)
            shuffle.assert_not_called()

        self.assertNotIn("critical", [kind for kind, _ in self.messages], self.messages)
        self.assertTrue((self.icons / "Demo" / "index.theme").is_file())
        self.assertEqual(window.settings["size"], 32)
        self.assertEqual(window.size.value(), 32)
        self.assertIn("Demo", window.settings["random_included"])
        for key, value in local.items():
            self.assertEqual(window.settings.get(key), value, key)


if __name__ == "__main__":
    unittest.main()
