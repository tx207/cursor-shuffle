"""Imports, shuffle pool, role pins, Mixed packs and IPC driven through the window."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QMenu, QWidget

import cursor_shuffle.ui
from cursor_shuffle.core.i18n import Translator
from cursor_shuffle.core.randomizer import CANONICAL_ROLES, default_settings, migrate_triggers
from cursor_shuffle.cursors.cursor_customization import custom_theme_id
from cursor_shuffle.cursors.windows_cursor import WindowsImportResult
from cursor_shuffle.cursors.xcursor import load_theme_info
from cursor_shuffle.platforms.linux import GlobalMouseClickListener
from cursor_shuffle.ui import MainWindow
from cursor_shuffle.ui.components.library_list import ROLE_ACTIVE, ROLE_ID

MIXED_ID = "CursorShuffleMixed-test"
_LISTENER_START, _LISTENER_STOP = GlobalMouseClickListener.start, GlobalMouseClickListener.stop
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


class _WindowTestCase(unittest.TestCase):
    """A real window with the packs A, B and C of the user and S of the system."""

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
        self.apply_theme = self._patch_ui("apply_theme", return_value=(True, []))
        self.reset_to_default = self._patch_ui("reset_to_default", return_value=(True, []))

        self.window = MainWindow(start_hidden=True)
        self.addCleanup(self._close)
        self._finish_background_work()
        self.window.current_id = "A"
        self.toast = self._patch_window("show_toast")

    def _finish_background_work(self) -> None:
        deadline = time.monotonic() + 10
        while self.window._background_tasks and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertEqual(self.window._background_tasks, [])

    def _patch_ui(self, name: str, **kwargs):
        patcher = patch(UI + name, **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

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


class ImportUiTests(_WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.critical = self._patch_ui("QMessageBox").critical
        self.source = self.icons.parent / "source"

    def _theme(self, folder: Path, name: str, *roles: str) -> Path:
        """A theme in the format this platform reads."""
        (folder / "cursors").mkdir(parents=True)
        (folder / "index.theme").write_text(f"[Icon Theme]\nName={name}\n", encoding="utf-8")
        for role in roles or ("default",):
            suffix = ".cur" if sys.platform == "win32" else ""
            (folder / "cursors" / f"{role}{suffix}").write_bytes(b"x")
        return folder

    def _import(self, *paths: Path) -> None:
        self.window._on_files_dropped(list(paths))
        self._finish_background_work()

    def _installed(self) -> set[str]:
        return {path.name for path in self.icons.iterdir()} - {"A", "B", "C", "S"}

    def test_an_import_is_selected_but_not_shown_as_applied(self) -> None:
        self._theme(self.source / "New", "New Pack", "default", "pointer", "text")
        self._import(self.source / "New")
        self.toast.assert_called_once_with("Imported theme “New Pack” (3 roles).", kind="success")

        converted = WindowsImportResult("B", self.icons / "B", "Bee", roles_found=["default"] * 4)
        cursor = self.source / "Arrow.cur"
        cursor.write_bytes(b"x")
        with patch(UI + "build_windows_theme", return_value=converted):
            self._import(cursor)
        self.toast.assert_called_with("Imported theme “Bee” (4 roles).", kind="success")

        for theme_id in ("New", "B"):
            self.assertIn(theme_id, self.settings["random_included"])
        self.assertEqual(self.window.selected()["id"], "B")
        # The cursor on the desktop is still "A", also when its size changes.
        self.assertEqual(self.window.current_id, "A")
        items = [self.window.list.item(row) for row in range(self.window.list.count())]
        self.assertEqual([item.data(ROLE_ID) for item in items if item.data(ROLE_ACTIVE)], ["A"])
        self.window._apply_current_size_now()
        self.apply_theme.assert_called_once_with("A", self.window.size.value())

    def test_themes_are_found_at_any_depth_of_a_folder(self) -> None:
        icons = self.source / "repo" / "usr" / "share" / "icons"
        for name in ("Deep", "Deeper"):
            self._theme(icons / name, name)
        self._import(self.source / "repo")
        self.assertEqual(self._installed(), {"Deep", "Deeper"})
        self.toast.assert_called_once_with("Imported 2 themes.", kind="success")

        self.toast.reset_mock()
        self._import(icons / "Deep" / "cursors")
        self.critical.assert_called_once()
        self.toast.assert_not_called()

    def test_a_folder_with_very_many_files_is_searched_in_the_background(self) -> None:
        self._theme(self.source / "repo" / "a" / "b" / "Deep", "Deep")
        (self.source / "repo" / "1.txt").write_bytes(b"")
        with patch("cursor_shuffle.cursors.windows_cursor._QUICK_SCAN_NAMES", 1):
            self._import(self.source / "repo")
        self.assertEqual(self._installed(), {"Deep"})

    def test_nothing_stays_behind_when_a_theme_is_refused(self) -> None:
        for name in ("First", "Second"):
            self._theme(self.source / name, name)

        def check(theme: Path) -> None:
            if theme.name == "Second":
                raise ValueError("leads out of the theme")

        with patch(UI + "validate_internal_symlinks", check):
            self._import(self.source)
        self.critical.assert_called_once()
        self.assertIn("leads out of the theme", self.critical.call_args.args)
        self.assertEqual(self._installed(), set())
        self.assertEqual(self.settings["random_included"], ["A", "B", "C"])

    def test_archives_dropped_together_do_not_disturb_each_other(self) -> None:
        archives = []
        for number in range(4):
            theme = self._theme(self.source / str(number) / "Same", f"Same {number}")
            archives.append(self.source / f"{number}.zip")
            with zipfile.ZipFile(archives[-1], "w") as output:
                for path in theme.rglob("*.*" if sys.platform == "win32" else "*"):
                    if path.is_file():
                        output.write(path, path.relative_to(theme.parent))
        # The folder is a pack as well, but not also an archive.
        named_like_one = self._theme(self.source / "Folder.zip", "Folder")
        self._import(*archives, named_like_one)
        self.critical.assert_not_called()
        self.assertEqual(self._installed(), {"Same", "Same-2", "Same-3", "Same-4", "Folder.zip"})
        self.assertEqual(self.toast.call_count, 5)
        self.assertEqual(list((self.icons.parent / "config").iterdir()), [])

    def test_a_drop_without_any_pack_is_answered(self) -> None:
        notes = self.icons.parent / "notes.txt"
        notes.write_bytes(b"x")
        self._import(notes)
        self.toast.assert_called_once_with("Unsupported archive format.", kind="error")
        # Next to a pack it is just one of its other files.
        self.toast.reset_mock()
        self._theme(self.source / "New", "New")
        self._import(notes, self.source / "New")
        self.toast.assert_called_once_with("Imported theme “New” (1 roles).", kind="success")

    def test_a_theme_added_during_a_scan_is_listed(self) -> None:
        started, release = threading.Event(), threading.Event()
        done: list[str] = []
        scan = vars(cursor_shuffle.ui)["scan_themes"]

        def slow_scan():
            themes = scan()
            started.set()
            release.wait(5)
            return themes

        with patch(UI + "scan_themes", slow_scan):
            self.window.refresh(after=lambda: done.append("first"))
            self.assertTrue(started.wait(5))
            self._theme(self.icons / "Late", "Late")
            self.window.refresh(after=lambda: done.append("second"))
            release.set()
            self._finish_background_work()
        self.assertIn("Late", [theme["id"] for theme in self.window.themes])
        self.assertEqual(done, ["first", "second"])


class LanguageTests(_WindowTestCase):
    def _texts(self, window: MainWindow) -> list[tuple]:
        """Everything the user can read, except messages and cards that are not shown."""
        skipped = {"toastText", "stateTitle", "stateBody"}
        found = []
        for widget in [*window.findChildren(QWidget), *window.findChildren(QAction)]:
            if widget.objectName() in skipped or "Overlay" in type(widget).__name__:
                continue
            texts = {
                name: getattr(widget, name)()
                for name in ("text", "toolTip", "placeholderText", "title", "suffix", "accessibleName")
                if hasattr(widget, name)
            }
            if isinstance(widget, QComboBox):
                texts["items"] = [widget.itemText(row) for row in range(widget.count())]
            found.append((type(widget).__name__, widget.objectName(), texts))
        return found

    def test_switching_the_language_leaves_nothing_behind(self) -> None:
        window = self.window
        window.lang_combo.setCurrentIndex(window.lang_combo.findData("vi"))
        window.save_preferences()
        switched = self._texts(window)
        self._close()
        self.settings.update(language="vi", active_theme="A")
        self._patch_ui("detect_gnome_tray_support", return_value=(False, Translator("vi").tr("tray_unavailable")))
        self.window = MainWindow(start_hidden=True)
        self._finish_background_work()
        fresh = self._texts(self.window)
        self.assertEqual(len(switched), len(fresh))
        for after_switch, expected in zip(switched, fresh):
            self.assertEqual(after_switch, expected)


class MouseClickTests(_WindowTestCase):
    def test_clicks_on_the_app_itself_do_not_count_twice(self) -> None:
        window = self.window
        window.trigger_checks["clicks"].setChecked(True)
        window.show()
        shuffle = self._patch_window("randomize")
        with patch(UI + "main_window.QCursor.pos", return_value=window.mapToGlobal(window.rect().center())):
            window._on_global_mouse_click()
        shuffle.assert_not_called()
        with patch(UI + "main_window.QCursor.pos", return_value=window.mapToGlobal(QPoint(-5000, -5000))):
            window._on_global_mouse_click()
        shuffle.assert_called_once_with(trigger="manual")

    def test_listener_threads_end_on_their_own_signal(self) -> None:
        listener = GlobalMouseClickListener(Mock())
        events = []

        def run(_self, stop_event):
            events.append(stop_event)
            while not stop_event.is_set():
                stop_event.wait(0.01)
            time.sleep(0.5)  # slower than stop() waits
            events.append(stop_event.is_set())

        backend = Mock()
        backend.can_listen_global_mouse_clicks.return_value = (True, "x11")
        with (
            patch("cursor_shuffle.platforms.factory.get_backend", return_value=backend),
            patch.object(GlobalMouseClickListener, "_run", run),
        ):
            # The window's own listener is patched in setUp; this is about the class.
            start, stop = _LISTENER_START, _LISTENER_STOP
            self.assertTrue(start(listener))
            first = listener._thread
            stop(listener)
            self.assertTrue(start(listener))
            self.assertIsNot(events[0], listener._stop_event)
            first.join(2)
            self.assertFalse(first.is_alive())
            self.assertIs(events[-1], True)
            stop(listener)


class PreferencesTests(_WindowTestCase):
    def test_values_that_would_never_work_are_pointed_out(self) -> None:
        window = self.window
        window.hotkey.setText("F6")
        window.schedule_times_edit.setText(" 7:30 , 18:00")
        window.save_preferences()
        self.assertEqual(self.toast.call_args.kwargs["kind"], "success")
        self.assertEqual((self.settings["hotkey"], self.settings["schedule_times"]), ("F6", "7:30,18:00"))

        window.hotkey.setText("Ctr+R")
        window.schedule_times_edit.setText("7:30,25:00,noon")
        window.save_preferences()
        message = self.toast.call_args.args[0]
        for wrong in ("Ctr+R", "25:00, noon"):
            self.assertIn(wrong, message)
        self.assertEqual(self.toast.call_args.kwargs["kind"], "error")
        self.assertEqual((self.settings["hotkey"], self.settings["schedule_times"]), ("F6", "7:30"))
        # The fields show what is in force.
        self.assertEqual((window.hotkey.text(), window.schedule_times_edit.text()), ("F6", "7:30"))
        self.assertEqual(window.shortcut.key().toString(), "F6")


class ActivePackTests(_WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        for theme_id in "ABC":
            (self.icons / theme_id / "cursors" / "pointer").write_bytes(b"Xcur" + theme_id.encode())
        self.window.settings["cursor_mappings"] = {"A": {"default": "pointer"}}
        self.copy = custom_theme_id("A")

    def _active(self) -> list[str]:
        items = [self.window.list.item(row) for row in range(self.window.list.count())]
        return [item.data(ROLE_ID) for item in items if item.data(ROLE_ACTIVE)]

    def test_pack_with_changed_cursors_is_the_active_one(self) -> None:
        window = self.window
        window._select_theme_by_id("A")
        window.apply_selected()
        self._finish_background_work()
        for refreshed in (False, True):
            self.assertEqual(self._active(), ["A"], refreshed)
            self.assertIn(window.tr_key("btn_applied"), window.apply_btn.text())
            self.assertEqual(window.selected()["id"], "A")
            self.assertNotIn(self.copy, [theme["id"] for theme in window.themes])
            window.refresh()
            self._finish_background_work()

        # A change of the size alone does not make the app forget the pack.
        self.assertEqual(self._ipc("SIZE:40"), "SIZE:40")
        self.apply_theme.assert_called_with(self.copy, 40)
        self.assertEqual(self.settings["custom_cursor_base_id"], "A")

    def test_shuffle_tray_and_command_line_keep_changed_cursors(self) -> None:
        self.settings["random_included"] = ["A"]
        for apply in (
            lambda: self.window.randomize(trigger="timer"),
            lambda: self.window._apply_by_id("A"),
            lambda: self._ipc("APPLY:A"),
        ):
            self.window._apply_by_id("B")
            self.assertEqual(self._active(), ["B"])
            apply()
            self.apply_theme.assert_called_with(self.copy, self.window.size.value())
            self.assertEqual(self._active(), ["A"])
            changed = self.icons / self.copy / "cursors" / "default"
            self.assertEqual(changed.read_bytes(), b"XcurA")

    def test_deleting_the_pack_in_use_leaves_nothing_of_it(self) -> None:
        self.window._apply_by_id("A")
        self.window._select_theme_by_id("A")
        message_box = self._patch_ui("QMessageBox")
        message_box.question.return_value = message_box.StandardButton.Yes
        self.window.delete_pack()
        self._finish_background_work()
        self.assertIn(self.window.tr_key("delete_confirm_in_use"), message_box.question.call_args.args[2])
        self.assertEqual([(self.icons / name).exists() for name in ("A", self.copy)], [False, False])
        self.reset_to_default.assert_called_once()
        self.assertFalse(self.window._default_mode)
        self.assertEqual((self.window.current_id, self._active()), ("", []))
        self.assertNotIn('"A"', json.dumps(self.settings))

        # Any other pack goes without touching the desktop.
        self.reset_to_default.reset_mock()
        self.window._apply_by_id("B")
        self.window._select_theme_by_id("C")
        self.window.delete_pack()
        self._finish_background_work()
        self.assertNotIn(self.window.tr_key("delete_confirm_in_use"), message_box.question.call_args.args[2])
        self.reset_to_default.assert_not_called()
        self.assertEqual(self._active(), ["B"])

    def test_cursor_applied_during_a_desktop_preview_stays(self) -> None:
        restore = self._patch_ui("restore_cursor_theme", return_value=(True, []))
        removed = self._patch_ui("remove_preview_cursor_themes", return_value=[])
        for apply in (lambda: self.window._apply_by_id("B"), self.window.apply_default_cursor):
            self.window._desktop_preview_snapshot = {"theme": "A", "size": 24}
            removed.reset_mock()
            apply()
            removed.assert_called_once()
            self.window._stop_desktop_cursor_preview()
        restore.assert_not_called()

    def test_tray_menu_shows_names_as_they_are(self) -> None:
        (self.icons / "B" / "index.theme").write_text("[Icon Theme]\nName=Black & White\n", encoding="utf-8")
        self.window.tray, self.window.tray_quick_menu = Mock(), QMenu()
        self.addCleanup(setattr, self.window, "tray", None)
        self.window.refresh()
        self._finish_background_work()
        # In a menu "&&" stands for "&".
        self.assertIn("Black && White", [action.text() for action in self.window.tray_quick_menu.actions()])

    def test_quitting_waits_for_the_theme_being_applied(self) -> None:
        started, release = threading.Event(), threading.Event()

        def slow(*_args):
            started.set()
            release.wait(5)
            return True, []

        self.apply_theme.side_effect = slow
        self.settings["close_behavior"] = "quit"
        self.window.show()
        self.window._select_theme_by_id("B")
        self.window.apply_selected()
        self.assertTrue(started.wait(5))
        with patch(UI + "main_window.QApplication.quit") as quit_app:
            self.window._quit_application()
            self.window.close()
            self.assertTrue(self.window.isVisible())
            quit_app.assert_not_called()
            release.set()
            deadline = time.monotonic() + 5
            while not quit_app.called and time.monotonic() < deadline:
                QTest.qWait(20)
            quit_app.assert_called_once()
        self.assertEqual(self.settings["active_theme"], "B")

    def test_maximized_window_comes_back_maximized(self) -> None:
        self.window.showMaximized()
        for leave in (self.window.hide, self.window.showMinimized):
            leave()
            self.window._restore_from_tray()
            self.assertTrue(self.window.isMaximized(), leave)
            self.assertTrue(self.window.isVisible())
            self.assertFalse(self.window.isMinimized())

    def test_shuffle_that_was_due_while_the_computer_slept(self) -> None:
        self.settings["shuffle_triggers"] = ["timer"]
        self.window._arm_timer()
        self.window._tick_countdown()
        self.apply_theme.assert_not_called()
        self.window._next_random_ts = time.time() - 60
        self.window._tick_countdown()
        self.apply_theme.assert_called_once()
        self.assertGreater(self.window._next_random_ts, time.time())
        self.window._tick_countdown()
        self.apply_theme.assert_called_once()

    def test_settings_that_cannot_be_saved_do_not_stop_the_app(self) -> None:
        with patch(UI + "save_settings_file", side_effect=OSError("disk full")):
            self.assertTrue(self.window._apply_by_id("B"))
        self.assertEqual(self._active(), ["B"])
        self.assertIn("disk full", self.toast.call_args.args[0])

    def test_automatic_mix_is_announced_by_its_name(self) -> None:
        self.settings["shuffle_triggers"] = ["per_role"]
        with patch.object(self.window, "_refresh_mixed_after_rotation"):
            self.window.randomize(trigger="manual")
        self.toast.assert_called_with("Cursor Shuffle: Cursor Shuffle - Mixed", kind="success", timeout_ms=3500)


class PoolAndMixedUiTests(_WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.apply = self._patch_window("_apply_by_id", return_value=True)
        self.refresh_mixed = self._patch_window("_refresh_mixed_after_rotation")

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

    def test_further_pins_keep_the_pack_in_use(self) -> None:
        # A pack with pins is in use, made from "C", which is not the first of the pool.
        pinned = self.icons / "CursorShuffleMixed-C"
        (pinned / "cursors").mkdir(parents=True)
        (pinned / "index.theme").write_text("[Icon Theme]\nName=Cursor Shuffle - Pinned\n", encoding="utf-8")
        self.window.current_id = pinned.name
        self.settings.update(custom_cursor_base_id="C", pinned_roles={"help": "B"})

        self.window._set_pin("wait", "A")
        self.window._apply_pins_now()
        assignments = self.generated[-1][1]
        self.assertEqual(assignments, {**dict.fromkeys(CANONICAL_ROLES, "C"), "help": "B", "wait": "A"})

        self.apply.reset_mock()
        for role in ("wait", "help"):
            self.window._rebuild_pin_combos()
            self.window.pin_combos[role].setCurrentIndex(0)
        self.apply.assert_called_with("C")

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
