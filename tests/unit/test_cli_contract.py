"""Headless CLI contract: flags, typos, and the Qt-light command path."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.core import randomizer
from cursor_shuffle.app import _USAGE, run_headless_cli, unknown_arguments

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
