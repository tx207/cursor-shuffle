"""Qt-free regression tests for agent/window ownership and cursor IPC."""

from __future__ import annotations

import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from types import ModuleType
from unittest.mock import Mock, patch

from cursor_shuffle import app
from cursor_shuffle.core.randomizer import default_settings


class AgentChildIpcTests(unittest.TestCase):
    def test_cursor_jobs_stay_local_to_the_agent_child(self) -> None:
        commands = ("DEFAULT", "RANDOM", "RANDOM_FORCE", "APPLY:Demo", "SIZE:32")
        with (
            patch.dict(os.environ, {"CURSOR_SHUFFLE_FROM_AGENT": "1"}),
            patch.object(app, "_send_ipc_command") as ipc,
        ):
            for command in commands:
                with self.subTest(command=command):
                    self.assertEqual(app.send_ipc_command(command), (False, ""))
            ipc.assert_not_called()

    def test_non_cursor_commands_keep_the_existing_ipc_path(self) -> None:
        with (
            patch.dict(os.environ, {"CURSOR_SHUFFLE_FROM_AGENT": "1"}),
            patch.object(app, "_send_ipc_command", return_value=(True, "AGENT")) as ipc,
        ):
            self.assertEqual(app.send_ipc_command("STATUS"), (True, "AGENT"))
            ipc.assert_called_once_with("STATUS", 350, server_name=None)

    def test_size_and_apply_use_one_cursor_writing_job(self) -> None:
        commands: list[str] = []

        def reply(command: str, *_args, **_kwargs):
            commands.append(command)
            if command == "SETSIZE:32":
                return True, "SIZE:32"
            if command == "APPLY:Demo":
                return True, "APPLIED:Demo"
            raise AssertionError(f"unexpected IPC command: {command}")

        with (
            patch.dict(os.environ, {"CURSOR_SHUFFLE_FROM_AGENT": "0"}),
            patch.object(app, "send_ipc_command", side_effect=reply),
            redirect_stdout(StringIO()) as output,
        ):
            code = app.run_headless_cli(["--size", "32", "--apply", "Demo"])

        self.assertEqual(code, 0)
        self.assertEqual(output.getvalue().strip(), "APPLIED:Demo")
        self.assertEqual(commands, ["SETSIZE:32", "APPLY:Demo"])
        self.assertNotIn("SIZE:32", commands)

    def test_size_handoff_rejects_an_unexpected_reply(self) -> None:
        commands: list[str] = []

        def reply(command: str, *_args, **_kwargs):
            commands.append(command)
            return True, "SIZE:31"

        with (
            patch.dict(os.environ, {"CURSOR_SHUFFLE_FROM_AGENT": "0"}),
            patch.object(app, "send_ipc_command", side_effect=reply),
            redirect_stderr(StringIO()) as error,
        ):
            code = app.run_headless_cli(["--size", "32", "--apply", "Demo"])

        self.assertEqual(code, 1)
        self.assertEqual(commands, ["SETSIZE:32"])
        self.assertIn("unexpected-size-reply", error.getvalue())

    def test_agent_child_apply_uses_the_local_backend(self) -> None:
        settings = {"size": 32, "cursor_mappings": {}}
        backend = Mock()
        backend.apply_theme.return_value = (True, [])
        with (
            patch.dict(os.environ, {"CURSOR_SHUFFLE_FROM_AGENT": "1"}),
            patch.object(app, "_send_ipc_command") as ipc,
            patch.object(app, "get_backend", return_value=backend),
            patch.object(app, "_find_theme", return_value={"id": "Demo"}),
            patch.object(app, "load_settings_file", return_value=settings),
            patch.object(app, "save_settings_file"),
            redirect_stdout(StringIO()) as output,
        ):
            code = app.run_headless_cli(["--apply", "Demo"])

        self.assertEqual(code, 0)
        self.assertEqual(output.getvalue().strip(), "APPLIED:Demo")
        backend.apply_theme.assert_called_once_with("Demo", 32)
        ipc.assert_not_called()

    def test_agent_automatic_job_does_not_defer_to_a_window(self) -> None:
        settings = default_settings()
        settings["size"] = 32
        themes = [{"id": "Demo", "name": "Demo", "path": "/tmp/Demo", "user": True}]
        plan = {
            "pool_size": 1,
            "triggered": True,
            "choice": themes[0],
            "role_assignments": {},
            "shuffle_bag": [],
            "role_bags": {},
            "click_counter": 0,
        }
        backend = Mock()
        backend.apply_theme.return_value = (True, [])
        with (
            patch.dict(os.environ, {"CURSOR_SHUFFLE_FROM_AGENT": "1"}),
            patch.object(app, "_send_ipc_command") as ipc,
            patch.object(app, "get_backend", return_value=backend),
            patch.object(app, "load_settings_file", return_value=settings),
            patch.object(app, "save_settings_file"),
            patch.object(app, "plan_shuffle", return_value=plan),
            patch("cursor_shuffle.cursors.xcursor.scan_themes", return_value=themes),
            redirect_stdout(StringIO()) as output,
        ):
            code = app.run_headless_cli(["--shuffle-force", "--trigger", "timer"])

        self.assertEqual(code, 0)
        self.assertEqual(output.getvalue().strip(), "APPLIED:Demo")
        backend.apply_theme.assert_called_once_with("Demo", 32)
        ipc.assert_not_called()


class WindowOwnershipTests(unittest.TestCase):
    def test_window_waits_until_the_agent_has_stopped(self) -> None:
        state = {"next": 123, "clicks": 4}
        with (
            patch.object(app.agent, "stop", return_value=state),
            patch.object(app.agent, "is_running", return_value=False),
        ):
            self.assertEqual(app._stop_agent_for_window(), state)

    def test_window_does_not_start_while_the_agent_is_still_running(self) -> None:
        with (
            patch.object(app.agent, "stop", return_value={"next": 0, "clicks": 0}),
            patch.object(app.agent, "is_running", return_value=True),
        ):
            with self.assertRaisesRegex(RuntimeError, "still running"):
                app._stop_agent_for_window()

    def test_main_exits_before_constructing_the_window(self) -> None:
        events: list[str] = []

        class FakeQApplication:
            def __init__(self, _args) -> None:
                events.append("qt")

            def setStyle(self, *_args) -> None:
                pass

            setApplicationName = setStyle
            setOrganizationName = setStyle
            setApplicationVersion = setStyle
            setDesktopFileName = setStyle

            def exec(self) -> int:
                return 0

        qt = ModuleType("PySide6")
        widgets = ModuleType("PySide6.QtWidgets")
        widgets.QApplication = FakeQApplication
        qt.QtWidgets = widgets
        ui = ModuleType("cursor_shuffle.ui")
        ui.MainWindow = Mock()
        ui.apply_appearance = Mock()

        def stop_agent():
            events.append("agent-stop")
            return {"next": 0, "clicks": 0}

        with (
            patch.dict(
                sys.modules,
                {
                    "PySide6": qt,
                    "PySide6.QtWidgets": widgets,
                    "cursor_shuffle.ui": ui,
                },
            ),
            patch.object(sys, "argv", ["cursor-shuffle"]),
            patch.object(app, "run_headless_cli", return_value=-1),
            patch.object(app, "send_ipc_command", return_value=(False, "")),
            patch.object(app, "restore_host_environment"),
            patch.object(app.agent, "stop", side_effect=stop_agent),
            patch.object(app.agent, "is_running", return_value=True),
            patch("cursor_shuffle.core.randomizer.load_settings_file", return_value={}),
            patch("cursor_shuffle.core.randomizer.sanitize_appearance", return_value="dark"),
            redirect_stderr(StringIO()),
        ):
            with self.assertRaises(SystemExit) as exit_:
                app.main()

        self.assertEqual(exit_.exception.code, 1)
        self.assertEqual(events, ["qt", "agent-stop"])
        ui.MainWindow.assert_not_called()


if __name__ == "__main__":
    unittest.main()
