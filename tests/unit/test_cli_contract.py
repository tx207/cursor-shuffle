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
        self.assertEqual(unknown_arguments(["--check-update"]), [])
        self.assertEqual(unknown_arguments(["--show-update"]), [])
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
        for flag in (
            "--random", "--apply", "--status", "--set-triggers", "--background",
            "--check-update", "--show-update",
        ):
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


class MixedPackTests(unittest.TestCase):
    def test_a_mixed_change_names_its_pack_like_the_window(self) -> None:
        settings = randomizer.default_settings()
        settings.update(shuffle_triggers=["per_role"], random_pool_mode="all")
        themes = [{"id": name, "name": name, "path": name, "user": True} for name in ("A", "B")]
        plan = {
            "triggered": True, "choice": themes[0], "pool_size": 2, "role_assignments": {"default": "A"},
            "shuffle_bag": [], "role_bags": {}, "click_counter": 0, "clicks_needed": 1,
        }
        with (
            patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file"),
            patch("cursor_shuffle.app.plan_shuffle", return_value=plan),
            patch("cursor_shuffle.app._apply_from_cli", return_value=True),
            patch("cursor_shuffle.cursors.xcursor.scan_themes", return_value=themes),
            patch("cursor_shuffle.cursors.cursor_customization.mixed_theme_sources", return_value={}),
            patch("cursor_shuffle.cursors.cursor_customization.generate_mixed_cursor_theme",
                  return_value=("CursorShuffleMixed-new", Path("new"))),
            patch("cursor_shuffle.cursors.cursor_customization.cleanup_stale_mixed_cursor_themes"),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(run_headless_cli(["--shuffle-force"]), 0)
        self.assertEqual(settings["mixed_theme_id"], "CursorShuffleMixed-new")


class SetModeTests(unittest.TestCase):
    def test_set_triggers_rejects_an_unknown_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(randomizer, "CONFIG_DIR", Path(tmp)), \
                patch.object(randomizer, "WIN_CONFIG_DIR", Path(tmp)), \
                patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")):
            with redirect_stdout(StringIO()):
                self.assertEqual(run_headless_cli(["--set-triggers", "timer,unknown"]), 2)
            self.assertEqual(
                randomizer.load_settings_file()["shuffle_triggers"], ["timer", "per_role"]
            )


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

    def test_random_cli_does_not_advance_the_global_click_counter(self) -> None:
        settings = randomizer.default_settings()
        settings.update(
            random_pool_mode="all", shuffle_triggers=["clicks"],
            clicks_per_shuffle=5, shuffle_click_counter=4,
        )
        themes = [{"id": name, "name": name, "path": name, "user": True} for name in ("A", "B")]
        with (
            patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
            patch("cursor_shuffle.app.load_settings_file", return_value=settings),
            patch("cursor_shuffle.app.save_settings_file"),
            patch("cursor_shuffle.app._apply_from_cli", return_value=True),
            patch("cursor_shuffle.cursors.xcursor.scan_themes", return_value=themes),
            redirect_stdout(StringIO()) as output,
        ):
            code = run_headless_cli(["--random"])
        self.assertEqual(code, 0)
        self.assertTrue(output.getvalue().startswith("APPLIED:"))
        self.assertEqual(settings["shuffle_click_counter"], 0)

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
            self.assertEqual(self._main(["--check-update"]), 0)
            reload_.assert_not_called()
            self.assertEqual(self._main(["--apply", "A"]), 0)
            reload_.assert_called_once_with()

    def test_check_update_outcomes(self) -> None:
        release = {
            "version": "1.2.3",
            "release_url": "https://github.com/tx207/cursor-shuffle/releases/tag/v1.2.3",
            "download_url": "https://github.com/tx207/cursor-shuffle/releases/tag/v1.2.3",
            "installer_asset": None,
            "current_version": "1.1.1",
        }
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            with (
                patch("cursor_shuffle.app.get_config_dir", return_value=config_dir),
                patch("cursor_shuffle.app.send_ipc_command", return_value=(True, "OK")),
                patch("cursor_shuffle.services.update_checker.check_latest_release") as check,
                redirect_stdout(StringIO()) as out,
            ):
                self.assertEqual(run_headless_cli(["--check-update"]), 0)
                self.assertEqual(out.getvalue().strip(), "SKIPPED:window-open")
                check.assert_not_called()

            with (
                patch("cursor_shuffle.app.get_config_dir", return_value=config_dir),
                patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
                patch("cursor_shuffle.services.update_checker.check_latest_release", return_value=release),
                redirect_stdout(StringIO()) as out,
            ):
                self.assertEqual(run_headless_cli(["--check-update"]), 0)
                self.assertEqual(out.getvalue().strip(), "UPDATE_AVAILABLE:1.2.3")
                self.assertTrue((config_dir / "pending_update.json").is_file())

            with (
                patch("cursor_shuffle.app.get_config_dir", return_value=config_dir),
                patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
                patch("cursor_shuffle.services.update_checker.check_latest_release", side_effect=OSError("offline")),
                redirect_stderr(StringIO()) as err,
            ):
                self.assertEqual(run_headless_cli(["--check-update"]), 1)
                self.assertIn("offline", err.getvalue())
                self.assertTrue((config_dir / "pending_update.json").is_file())

            with (
                patch("cursor_shuffle.app.get_config_dir", return_value=config_dir),
                patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
                patch("cursor_shuffle.services.update_checker.check_latest_release", return_value=None),
                redirect_stdout(StringIO()) as out,
            ):
                self.assertEqual(run_headless_cli(["--check-update"]), 0)
                self.assertEqual(out.getvalue().strip(), "UP_TO_DATE")
                self.assertFalse((config_dir / "pending_update.json").exists())

    def test_check_update_rejects_conflicting_flags(self) -> None:
        for args in (["--check-update", "--default"], ["--check-update", "--size", "32"]):
            with redirect_stderr(StringIO()):
                self.assertEqual(run_headless_cli(args), 2, args)

    def test_check_update_is_skipped_inside_flatpak(self) -> None:
        """Flathub ships Flatpak updates: no request, no pending_update.json."""
        with (
            patch(
                "cursor_shuffle.services.update_checker.update_checks_supported",
                return_value=False,
            ),
            patch("cursor_shuffle.app.send_ipc_command") as ipc,
            patch("cursor_shuffle.services.update_checker.check_latest_release") as check,
            redirect_stdout(StringIO()) as out,
        ):
            self.assertEqual(run_headless_cli(["--check-update"]), 0)
        self.assertEqual(out.getvalue().strip(), "SKIPPED:flatpak")
        ipc.assert_not_called()
        check.assert_not_called()

    def test_show_update_sends_ipc_and_overrides_background(self) -> None:
        ipc = Mock(return_value=(True, "SHOWN"))
        with (
            patch.dict(sys.modules, {"PySide6.QtWidgets": Mock()}),
            patch("cursor_shuffle.app.send_ipc_command", ipc),
            patch("cursor_shuffle.app._start_agent_instead_of_a_window") as start_agent,
        ):
            self.assertEqual(self._main(["--background", "--show-update"]), 0)
        start_agent.assert_not_called()
        self.assertEqual(ipc.call_args.args[0], "SHOW_UPDATE")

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
