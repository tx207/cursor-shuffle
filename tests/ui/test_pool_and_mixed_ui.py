"""Shuffle pool, role pins, Mixed packs and IPC driven through the window."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from cursor_shuffle.core.randomizer import CANONICAL_ROLES, default_settings, migrate_triggers
from cursor_shuffle.ui import MainWindow
from cursor_shuffle.ui.components.library_list import ROLE_ID
from cursor_shuffle.cursors.xcursor import load_theme_info

MIXED_ID = "CursorShuffleMixed-test"
UI = "cursor_shuffle.ui."


class _Socket:
    def __init__(self, command: str) -> None:
        self.command = command.encode()
        self.reply = ""

    def waitForReadyRead(self, _timeout) -> bool:
        return True

    def readAll(self) -> bytes:
        return self.command

    def write(self, data) -> None:
        self.reply += bytes(data).decode()

    def flush(self) -> None:
        pass

    def disconnectFromServer(self) -> None:
        pass


class _Server:
    def __init__(self, socket: _Socket) -> None:
        self.pending = [socket]

    def hasPendingConnections(self) -> bool:
        return bool(self.pending)

    def nextPendingConnection(self) -> _Socket:
        return self.pending.pop()


class PoolAndMixedUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.icons = Path(tmp.name) / "icons"
        for theme_id in ("A", "B", "C", "S"):
            theme = self.icons / theme_id
            (theme / "cursors").mkdir(parents=True)
            (theme / "index.theme").write_text(
                f"[Icon Theme]\nName={theme_id}\n", encoding="utf-8"
            )
            (theme / "cursors" / "default").write_bytes(b"Xcur" + b"\0" * 32)
        self.settings = default_settings()
        self.settings.update(
            language="en",
            hotkey="",
            shuffle_triggers=[],
            random_included=["A", "B", "C"],
            random_included_initialized=True,
            blz_guide_seen=True,
        )
        self.saves: list[dict] = []
        self.generated: list[tuple[dict, dict, str]] = []

        def scan(*_args, **_kwargs):
            infos = (load_theme_info(path) for path in sorted(self.icons.iterdir()))
            return [{**info, "user": info["id"] != "S"} for info in infos if info]

        def generate(sources, assignments, _root, display_label=None, **_kwargs):
            self.generated.append((dict(sources), dict(assignments), display_label))
            return MIXED_ID, self.icons / MIXED_ID

        for patcher in (
            patch.object(MainWindow, "setup_ipc_server"),
            patch(UI + "load_settings_file", return_value=self.settings),
            patch(UI + "save_settings_file", lambda data, *a: self.saves.append(dict(data))),
            patch(UI + "USER_THEMES", self.icons),
            patch(UI + "main_window.CONFIG_DIR", Path(tmp.name) / "config"),
            patch(UI + "scan_themes", scan),
            patch(UI + "generate_mixed_cursor_theme", generate),
            patch(UI + "apply_theme", return_value=(True, [])),
            patch(UI + "GlobalMouseClickListener.start", return_value=True),
            patch(UI + "GlobalMouseClickListener.stop"),
            patch(UI + "is_autostart_enabled", return_value=False),
            patch(UI + "is_gnome_shortcut_registered", return_value=False),
            patch(UI + "is_flatpak_override_supported", return_value=False),
            patch(UI + "is_desktop_launcher_installed", return_value=False),
            patch(UI + "detect_gnome_tray_support", return_value=(False, "")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.window = MainWindow(start_hidden=True)
        self.addCleanup(self._close)
        self._finish_background_work()
        self.window.current_id = "A"
        self.apply = self._patch_window("_apply_by_id", return_value=True)
        self.refresh_mixed = self._patch_window("_refresh_mixed_after_rotation")
        self.toast = self._patch_window("show_toast")

    def _finish_background_work(self) -> None:
        deadline = time.monotonic() + 10
        while self.window._background_tasks and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertEqual(self.window._background_tasks, [])

    def _patch_window(self, name: str, **kwargs):
        patcher = patch.object(self.window, name, **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def _close(self) -> None:
        self.window._quitting = True
        self.window.preview.shutdown()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _checked(self) -> list[str]:
        items = (self.window.list.item(i) for i in range(self.window.list.count()))
        return [it.data(ROLE_ID) for it in items if it.checkState() == Qt.CheckState.Checked]

    def _ipc(self, command: str) -> str:
        socket = _Socket(command)
        self.window.ipc_server = _Server(socket)
        self.window._on_ipc_connection()
        return socket.reply

    def test_select_all_user_packs_then_clear(self) -> None:
        self.settings.update(random_included=["S"], shuffle_bag=["S"])
        self.window._select_all_user_in_pool()
        self.assertEqual(self.settings["random_included"], ["A", "B", "C"])
        self.assertEqual(self.settings["shuffle_bag"], [])
        self.assertEqual(self._checked(), ["A", "B", "C"])

        self.settings["shuffle_bag"] = ["B"]
        self.window._clear_all_in_pool()
        self.assertEqual(self.settings["random_included"], [])
        self.assertEqual(self.settings["shuffle_bag"], [])
        self.assertEqual(self._checked(), [])

    def test_imported_packs_join_the_pool_once(self) -> None:
        self.settings["random_included"] = ["A"]
        self.saves.clear()
        self.window._register_imported_themes(["C", "A", "C", "S"])
        self.assertEqual(self.settings["random_included"], ["A", "C", "S"])
        self.assertEqual(len(self.saves), 1)
        self.window._register_imported_themes(["S"])
        self.window._register_imported_themes([])
        self.assertEqual(len(self.saves), 1)

    def test_ipc_pins_and_unpins_without_applying(self) -> None:
        self.assertEqual(self._ipc("SETPIN:help=B"), "PIN:help=B")
        self.assertEqual(self.settings["pinned_roles"], {"help": "B"})
        self.assertEqual(self.window.pin_combos["help"].currentData(), "B")
        self.assertEqual(self._ipc("SETPIN:help="), "UNPIN:help")
        self.assertEqual(self.settings["pinned_roles"], {})
        self.assertEqual(self._ipc("SETPIN:nonsense=B"), "ERROR:unknown-role")
        self.apply.assert_not_called()

    def test_ipc_set_mode_can_turn_startup_off_for_good(self) -> None:
        self._ipc("SETTRIGGERS:timer,startup")
        self.assertEqual(self._ipc("SETMODE:theme_bag"), "TRIGGERS:timer")
        saved = dict(self.saves[-1])
        migrate_triggers(saved)  # runs on every load
        self.assertEqual(saved["shuffle_triggers"], ["timer"])

    def test_choosing_a_pin_applies_a_pinned_pack(self) -> None:
        combo = self.window.pin_combos["help"]
        combo.setCurrentIndex(combo.findData("B"))

        self.assertEqual(self.settings["pinned_roles"], {"help": "B"})
        sources, assignments, label = self.generated[-1]
        self.assertEqual(label, "Pinned")
        self.assertEqual(assignments, {**dict.fromkeys(CANONICAL_ROLES, "A"), "help": "B"})
        self.assertEqual(sources, {"A": self.icons / "A", "B": self.icons / "B"})
        self.assertEqual(self.settings["per_role_last_assignments"], assignments)
        self.apply.assert_called_once_with(MIXED_ID, show_dialog=False, custom_base_id="A")

    def _assert_mixed_applied(self, old_paths: list[Path]) -> None:
        sources, assignments, label = self.generated[-1]
        self.assertEqual(label, "Mixed")
        self.assertEqual(
            sources, {tid: self.icons / tid for tid in set(assignments.values())}
        )
        self.assertEqual(self.settings["mixed_theme_id"], MIXED_ID)
        self.assertEqual(self.settings["per_role_last_assignments"], assignments)
        args, kwargs = self.apply.call_args
        self.assertEqual(args, (MIXED_ID,))
        self.assertIn(kwargs["custom_base_id"], {"A", "B", "C"})
        self.assertTrue(kwargs["defer_preview"])
        self.refresh_mixed.assert_called_once_with(MIXED_ID, self.icons / MIXED_ID, old_paths)

    def test_random_button_on_the_mixed_pack(self) -> None:
        self.saves.clear()
        old_paths = self.window._mixed_theme_paths()
        self.assertTrue(self.window.randomize_mixed())
        self._assert_mixed_applied(old_paths)
        self.assertEqual(self.saves[-1]["mixed_theme_id"], MIXED_ID)

    def test_shuffle_with_per_role_trigger(self) -> None:
        self.settings["shuffle_triggers"] = ["per_role"]
        old_paths = self.window._mixed_theme_paths()
        self.assertTrue(self.window.randomize(trigger="manual"))
        self.assertFalse(self.window._shuffle_failed)
        self._assert_mixed_applied(old_paths)

    def test_mixed_apply_failure_is_reported(self) -> None:
        self.apply.return_value = False
        self.assertFalse(self.window.randomize_mixed())
        self.settings["shuffle_triggers"] = ["per_role"]
        self.assertFalse(self.window.randomize(trigger="manual"))
        self.assertTrue(self.window._shuffle_failed)
        self.refresh_mixed.assert_not_called()

    def test_mixed_generation_failure_is_reported(self) -> None:
        with patch(UI + "generate_mixed_cursor_theme", side_effect=OSError("disk full")):
            self.saves.clear()
            self.assertFalse(self.window.randomize_mixed())
            self.toast.assert_called_with("disk full", kind="error")
            self.assertTrue(self.saves)
            self.settings["shuffle_triggers"] = ["per_role"]
            self.assertFalse(self.window.randomize(trigger="manual"))
            self.assertTrue(self.window._shuffle_failed)
        self.apply.assert_not_called()

    def test_system_toggles_show_the_probed_state(self) -> None:
        window = self.window
        with (
            patch(UI + "is_gnome_shortcut_registered", return_value=True),
            patch(UI + "is_flatpak_override_supported", return_value=True),
            patch(UI + "is_flatpak_cursor_override_enabled", return_value=True),
            patch(UI + "set_flatpak_cursor_override") as set_override,
            patch(UI + "register_gnome_custom_shortcut") as register,
        ):
            window._sync_system_toggles()
            self.assertTrue(window.gnome_shortcut_toggle.isChecked())
            self.assertTrue(window.flatpak_override_toggle.isChecked())
            # Showing the state must not act on it.
            set_override.assert_not_called()
            register.assert_not_called()


if __name__ == "__main__":
    unittest.main()
