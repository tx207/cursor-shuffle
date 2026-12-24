"""The Python side of the tray agent (``cursor_shuffle/core/agent.py``)."""

from __future__ import annotations

import json
import os
import socket
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cursor_shuffle.core import agent
from cursor_shuffle.cursors.cursor_customization import custom_theme_id

# Speaks the agent's socket protocol; records its command line next to the socket.
FAKE_AGENT = """#!{python}
import json, os, socket, sys
args = sys.argv[1:]
path = args[args.index("--listen") + 1]
server = socket.socket(socket.AF_UNIX)
try:
    server.bind(path)
except OSError:
    sys.exit(0)  # another agent is listening
server.listen()
server.settimeout(20)
with open(path + ".argv", "w") as record:
    json.dump(args, record)
while True:
    connection, _ = server.accept()
    command = connection.makefile().readline().strip()
    if command == "STATUS":
        tray = os.environ.get("FAKE_TRAY", "1")
        connection.sendall(f"AGENT tray={{tray}} next=0 clicks=0 pid={{os.getpid()}}\\n".encode())
    elif command == "QUIT":
        os.unlink(path)
        connection.sendall(b"OK next=1900000000 clicks=3\\n")
        break
"""


def theme(theme_id: str, *, user: bool = True) -> dict:
    return {"id": theme_id, "name": f"{theme_id} name", "user": user}


class AppCommandTests(unittest.TestCase):
    def test_a_pip_install_is_started_as_a_module(self) -> None:
        # Not with -c: the app registers sys.argv[0] to start itself.
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent, "PROJECT_ROOT", Path(tmp)), \
                patch.object(sys, "frozen", False, create=True):
            self.assertEqual(agent.app_command()[1:], ["-m", "cursor_shuffle"])


class ThemeListTests(unittest.TestCase):
    def test_your_own_themes_come_first_and_generated_ones_never(self) -> None:
        themes = [theme("CursorShuffleMixed-1"), theme("Mine"), theme("System", user=False)]
        self.assertEqual([t["id"] for t in agent.quick_apply_themes(themes)], ["Mine"])
        system = [theme(f"S{i}", user=False) for i in range(20)]
        self.assertEqual(len(agent.quick_apply_themes(system)), 12)
        self.assertEqual(len(agent.quick_apply_themes([theme(f"U{i}") for i in range(20)])), 15)

    def test_the_list_is_saved_for_the_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent, "get_config_dir", return_value=Path(tmp)):
            agent.write_tray_themes([theme("Mine"), theme("System", user=False)])
            saved = json.loads((Path(tmp) / "tray_themes.json").read_text(encoding="utf-8"))
            self.assertEqual(saved, [{"id": "Mine", "name": "Mine name", "copy": custom_theme_id("Mine")}])
            installed = json.loads((Path(tmp) / "installed_themes.json").read_text(encoding="utf-8"))
            self.assertEqual(installed, ["Mine", "System"])
            self.assertEqual(sorted(os.listdir(tmp)), ["installed_themes.json", "tray_themes.json"])

    def test_a_folder_name_that_is_not_utf8_is_left_out_of_the_list(self) -> None:
        odd = theme(b"Odd\xff".decode("utf-8", "surrogateescape"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent, "get_config_dir", return_value=Path(tmp)):
            agent.write_tray_themes([odd, theme("Mine")])
            saved = json.loads((Path(tmp) / "tray_themes.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["id"] for entry in saved], ["Mine"])


class ProgramTests(unittest.TestCase):
    def test_an_empty_override_turns_the_agent_off(self) -> None:
        with patch.dict(os.environ, {agent.ENV_OVERRIDE: ""}):
            self.assertIsNone(agent.executable())
            self.assertFalse(agent.available())
            self.assertIsNone(agent.request("STATUS"))
            self.assertIsNone(agent.stop())
            self.assertFalse(agent.start())

    def test_a_frozen_build_looks_beside_its_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            name = "cursor-shuffle-agent" + (".exe" if sys.platform == "win32" else "")
            program = Path(tmp) / name
            program.write_bytes(b"agent")
            environment = {k: v for k, v in os.environ.items() if k != agent.ENV_OVERRIDE}
            with (
                patch.dict(os.environ, environment, clear=True),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(Path(tmp) / "cursor-shuffle")),
            ):
                self.assertEqual(agent.executable(), program)

    @unittest.skipIf(sys.platform == "win32", "AppImages are a Linux package")
    def test_it_is_copied_out_of_an_appimage_mount(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inside = Path(tmp) / "mount" / "usr" / "bin" / "cursor-shuffle-agent"
            inside.parent.mkdir(parents=True)
            inside.write_bytes(b"version 1")
            environment = {
                agent.ENV_OVERRIDE: str(inside),
                "APPDIR": str(Path(tmp) / "mount"),
                "XDG_DATA_HOME": str(Path(tmp) / "data"),
            }
            with patch.dict(os.environ, environment):
                copy = agent._launchable()
                self.assertEqual(copy, Path(tmp) / "data" / "cursor-shuffle" / "cursor-shuffle-agent")
                self.assertEqual(copy.read_bytes(), b"version 1")
                self.assertTrue(copy.stat().st_mode & stat.S_IXUSR)
                inside.write_bytes(b"version 2")
                self.assertEqual(agent._launchable().read_bytes(), b"version 2")


@unittest.skipIf(sys.platform == "win32" or not hasattr(socket, "AF_UNIX"), "needs Unix sockets")
class ProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        program = self.tmp / "fake-agent"
        program.write_text(FAKE_AGENT.format(python=sys.executable), encoding="utf-8")
        program.chmod(0o755)
        environment = patch.dict(
            os.environ, {agent.ENV_OVERRIDE: str(program), "XDG_RUNTIME_DIR": str(self.tmp)}
        )
        environment.start()
        self.addCleanup(environment.stop)
        config = patch.object(agent, "get_config_dir", return_value=self.tmp)
        config.start()
        self.addCleanup(config.stop)
        self.addCleanup(agent.stop)

    def command_line(self) -> list[str]:
        return json.loads(Path(agent.endpoint() + ".argv").read_text(encoding="utf-8"))

    def test_start_and_stop(self) -> None:
        self.assertFalse(agent.is_running())
        self.assertIsNone(agent.stop())
        self.assertTrue(agent.start())
        self.assertTrue(agent.is_running())
        args = self.command_line()
        self.assertEqual(args[:4], ["--config-dir", str(self.tmp), "--listen", agent.endpoint()])
        self.assertIn("--icon-root", args)
        self.assertNotIn("--resume", args)
        self.assertNotIn("--next", args)
        self.assertEqual(args[args.index("--") + 1:], agent.app_command())
        self.assertEqual(agent.stop(), {"next": 1900000000, "clicks": 3})
        self.assertFalse(agent.is_running())

    def test_a_take_over_keeps_the_countdown_only_while_it_runs(self) -> None:
        due = time.time() + 90
        self.assertTrue(agent.start(resume=True, next_ts=due))
        args = self.command_line()
        self.assertIn("--resume", args)
        self.assertEqual(args[args.index("--next") + 1], str(int(due)))
        agent.stop()
        self.assertTrue(agent.start(resume=True, next_ts=time.time() - 5))
        self.assertNotIn("--next", self.command_line())

    def test_an_agent_without_a_tray_is_stopped_again(self) -> None:
        with patch.dict(os.environ, {"FAKE_TRAY": "0"}):
            self.assertFalse(agent.start())
        self.assertFalse(agent.is_running())

    def test_another_agent_answering_is_not_taken_for_the_new_one(self) -> None:
        self.assertTrue(agent.start())
        first = agent.request("STATUS")
        self.assertFalse(agent.start())
        self.assertEqual(agent.request("STATUS"), first)


if __name__ == "__main__":
    unittest.main()
