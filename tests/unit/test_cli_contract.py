"""Headless CLI contract: flags, typos, and the Qt-light command path."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from cursor_shuffle.core import randomizer
from cursor_shuffle.app import _USAGE, main, run_headless_cli, unknown_arguments

ROOT = Path(__file__).resolve().parents[2]


class UnknownArgumentTests(unittest.TestCase):
    def test_typo_is_reported(self) -> None:
        self.assertEqual(unknown_arguments(["--randomm"]), ["--randomm"])

    def test_known_flags_and_their_values_are_accepted(self) -> None:
        self.assertEqual(unknown_arguments([]), [])
        self.assertEqual(unknown_arguments(["--random"]), [])
        self.assertEqual(unknown_arguments(["--size", "30"]), [])
        self.assertEqual(unknown_arguments(["--apply", "PackA", "--background"]), [])
        self.assertEqual(unknown_arguments(["--set-triggers", "timer,idle"]), [])
        self.assertEqual(unknown_arguments(["--version"]), [])

    def test_value_flag_with_trailing_garbage(self) -> None:
        self.assertEqual(unknown_arguments(["--size", "30", "--bogus"]), ["--bogus"])


class HelpAndVersionTests(unittest.TestCase):
    def test_help_lists_documented_flags(self) -> None:
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = run_headless_cli(["--help"])
        self.assertEqual(code, 0)
        output = buffer.getvalue()
        for flag in ("--random", "--apply", "--status", "--set-triggers", "--background"):
            self.assertIn(flag, output)
        self.assertIn("--help", _USAGE)

    def test_short_help_flag(self) -> None:
        buffer = StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(run_headless_cli(["-h"]), 0)
        self.assertIn("Usage:", buffer.getvalue())

    def test_version_does_not_need_a_display(self) -> None:
        buffer = StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(run_headless_cli(["--version"]), 0)
        self.assertTrue(buffer.getvalue().strip())

    def test_list_triggers(self) -> None:
        buffer = StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(run_headless_cli(["--list-triggers"]), 0)
        self.assertIn("timer", buffer.getvalue().split(","))


class SetModeTests(unittest.TestCase):
    def test_set_mode_can_turn_startup_off_for_good(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(randomizer, "CONFIG_DIR", Path(tmp)), \
                patch.object(randomizer, "WIN_CONFIG_DIR", Path(tmp)), \
                patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")):
            with redirect_stdout(StringIO()):
                self.assertEqual(run_headless_cli(["--set-triggers", "timer,startup"]), 0)
                self.assertEqual(run_headless_cli(["--set-mode", "theme_bag"]), 0)
            # What the next launch sees, after migration has run again.
            self.assertEqual(randomizer.load_settings_file()["shuffle_triggers"], ["timer"])


class TrayAgentTests(unittest.TestCase):
    """What the command line does for the tray agent (``--trigger`` and friends)."""

    def _cli(self, args: list[str], *, window_open: bool = False) -> tuple[int, str, Mock]:
        settings = randomizer.default_settings()
        settings.update(random_pool_mode="all", shuffle_triggers=["timer"], last_random_at=time.time())
        themes = [{"id": name, "name": name, "path": name, "user": True} for name in ("A", "B")]
        ipc = Mock(return_value=(window_open, "OK" if window_open else ""))
        output = StringIO()
        with (
            patch("cursor_shuffle.app.send_ipc_command", ipc),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.cursors.xcursor.scan_themes", return_value=themes),
            redirect_stdout(output),
            redirect_stderr(StringIO()),
        ):
            code = run_headless_cli(args)
        return code, output.getvalue().strip(), ipc

    def test_trigger_needs_shuffle_force_and_an_automatic_trigger(self) -> None:
        for args in (["--trigger", "timer"], ["--shuffle-force", "--trigger", "manual"],
                     ["--shuffle-force", "--trigger"]):
            self.assertEqual(self._cli(args)[0], 2, args)

    def test_an_automatic_change_respects_the_cooldown(self) -> None:
        code, output, _ipc = self._cli(["--shuffle-force", "--trigger", "timer"])
        self.assertEqual((code, output), (0, "COOLDOWN"))

    def test_an_automatic_change_leaves_an_open_window_to_its_own_schedule(self) -> None:
        code, output, ipc = self._cli(["--shuffle-force", "--trigger", "idle"], window_open=True)
        self.assertEqual((code, output), (0, "SKIPPED:window-open"))
        self.assertEqual([c.args for c in ipc.call_args_list], [("STATUS",)])

    def test_quit_also_stops_the_agent(self) -> None:
        with patch("cursor_shuffle.app.agent.stop", return_value={"next": 0, "clicks": 0}) as stop, patch(
            "cursor_shuffle.app.agent.is_running", return_value=False
        ):
            self.assertEqual(self._cli(["--quit"])[0], 0)
        stop.assert_called_once_with()

    def _main(self, args: list[str]) -> int:
        with patch.object(sys, "argv", ["cursor-shuffle", *args]), self.assertRaises(SystemExit) as exit_:
            main()
        return exit_.exception.code

    def test_only_commands_that_change_something_wake_the_agent(self) -> None:
        with patch("cursor_shuffle.app.run_headless_cli", return_value=0), patch(
            "cursor_shuffle.app.agent.notify_reload"
        ) as reload_:
            self.assertEqual(self._main(["--status"]), 0)
            reload_.assert_not_called()
            self.assertEqual(self._main(["--apply", "A"]), 0)
            reload_.assert_called_once_with()

    def test_background_start_leaves_the_tray_to_the_agent(self) -> None:
        with (
            patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
            patch("cursor_shuffle.app.agent.is_running", return_value=True),
        ):
            self.assertEqual(self._main(["--background"]), 0)


class ProcessLevelTests(unittest.TestCase):
    """Run main.py in a subprocess: no window, no Qt GUI libraries."""

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        # The IPC server name is derived from the user name; a private one keeps
        # these runs away from a window left open by another test or the developer.
        user = f"cs-test-{os.getpid()}"
        env = dict(os.environ, LOGNAME=user, USER=user, LNAME=user, USERNAME=user)
        return subprocess.run(
            [sys.executable, str(ROOT / "main.py"), *args],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=ROOT,
            env=env,
        )

    def test_unknown_flag_exits_two(self) -> None:
        result = self._run("--definitely-not-a-flag")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Unknown option", result.stderr)

    def test_status_does_not_import_qt_widgets(self) -> None:
        code = (
            "import sys, cursor_shuffle.app as app;"
            "app.run_headless_cli(['--list-triggers']) and None;"
            "print('QT_WIDGETS' if 'PySide6.QtWidgets' in sys.modules else 'CLEAN');"
            "print('QT_GUI' if 'PySide6.QtGui' in sys.modules else 'CLEAN')"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=ROOT,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        # run_headless_cli prints its own output; only the markers matter here.
        markers = [line for line in result.stdout.strip().splitlines() if line == "CLEAN"]
        self.assertEqual(markers, ["CLEAN", "CLEAN"])

    def test_status_json_shape(self) -> None:
        result = self._run("--status")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        for key in ("app", "version", "size", "default_mode", "triggers"):
            self.assertIn(key, payload)


if __name__ == "__main__":
    unittest.main()
