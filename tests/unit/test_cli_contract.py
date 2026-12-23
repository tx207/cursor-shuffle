"""Headless CLI contract: flags, typos, and the Qt-light command path."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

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


class MistakeTests(unittest.TestCase):
    """What cannot be carried out as written changes nothing."""

    def _run(self, *args: str) -> tuple[int, str]:
        err = StringIO()
        with (
            patch("cursor_shuffle.app.send_ipc_command", side_effect=AssertionError("sent")),
            patch("cursor_shuffle.app.save_settings_file", side_effect=AssertionError("saved")),
            redirect_stderr(err),
        ):
            return run_headless_cli(list(args)), err.getvalue()

    def test_unknown_triggers_are_named(self) -> None:
        # These used to switch every trigger off, or to leave out the wrong one.
        for value in ("tmier", "timer,tmier", "tmier,"):
            code, message = self._run("--set-triggers", value)
            self.assertEqual(code, 2, value)
            self.assertIn("'tmier'", message)

    def test_typo_beside_a_command(self) -> None:
        code, message = self._run("--apply", "Demo", "--sise", "32")
        self.assertEqual(code, 2)
        self.assertIn("--sise", message)

    def test_commands_that_exclude_each_other(self) -> None:
        for args in (("--status", "--default"), ("--default", "--size", "32"), ("--random", "--apply", "Demo")):
            code, message = self._run(*args)
            self.assertEqual(code, 2, args)
            self.assertIn(args[0], message)

    def test_sizes_that_only_look_like_numbers(self) -> None:
        for value in ("²", "3x", "-5"):
            self.assertEqual(self._run("--size", value)[0], 2, value)

    def test_a_window_that_does_not_answer(self) -> None:
        for args in (["--status"], ["--apply", "Demo"], ["--set-triggers", "timer"], ["--default"]):
            err = StringIO()
            with patch("cursor_shuffle.app.send_ipc_command", return_value=(True, "")), redirect_stderr(err):
                self.assertEqual(run_headless_cli(args), 1, args)
            self.assertIn("NO_REPLY", err.getvalue())


class TriggerListTests(unittest.TestCase):
    def test_empty_list_switches_all_triggers_off(self) -> None:
        settings = randomizer.default_settings()
        with (
            patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file") as save,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(run_headless_cli(["--set-triggers", ""]), 0)
        self.assertEqual(save.call_args.args[0]["shuffle_triggers"], [])


class ChangedCursorTests(unittest.TestCase):
    def test_a_pack_is_applied_with_the_cursors_the_user_changed(self) -> None:
        from cursor_shuffle.cursors.cursor_customization import custom_theme_id
        from cursor_shuffle.cursors.xcursor import load_theme_info

        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "icons" / "Pack"
            (pack / "cursors").mkdir(parents=True)
            (pack / "index.theme").write_text("[Icon Theme]\nName=Pack\n", encoding="utf-8")
            for name in ("default", "pointer"):
                (pack / "cursors" / name).write_bytes(name.encode())
            themes = [{**load_theme_info(pack), "user": True}]
            copy = custom_theme_id("Pack")
            for command in (["--apply", "Pack"], ["--random"]):
                settings = randomizer.default_settings()
                settings.update(
                    shuffle_triggers=[], random_included=["Pack"], random_included_initialized=True,
                    cursor_mappings={"Pack": {"default": "pointer"}},
                )
                backend = Mock()
                backend.apply_theme.return_value = (True, [])
                out = StringIO()
                with (
                    patch.object(randomizer, "CONFIG_DIR", Path(tmp)),
                    patch.object(randomizer, "WIN_CONFIG_DIR", Path(tmp)),
                    patch("cursor_shuffle.cursors.xcursor.USER_THEMES", pack.parent),
                    patch("cursor_shuffle.cursors.xcursor.scan_themes", return_value=themes),
                    patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
                    patch("cursor_shuffle.app.load_settings_file", return_value=settings),
                    patch("cursor_shuffle.app.save_settings_file"),
                    patch("cursor_shuffle.app.get_backend", return_value=backend),
                    redirect_stdout(out),
                ):
                    self.assertEqual(run_headless_cli(command), 0)
                self.assertEqual(out.getvalue().strip(), "APPLIED:Pack")
                backend.apply_theme.assert_called_once_with(copy, 24)
                self.assertEqual((settings["active_theme"], settings["custom_cursor_base_id"]), (copy, "Pack"))
                self.assertEqual((pack.parent / copy / "cursors" / "default").read_bytes(), b"pointer")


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
