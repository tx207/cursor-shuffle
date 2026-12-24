"""Hand the tray icon and the schedule to a small agent while no window is open.

The agent (``agent/``, written in Rust) needs a few MB where a hidden window
needs about 90.  The window stops it when it opens and starts it again when it
closes to the tray; changes the agent makes run this app's command line.

Everything here is optional: without the agent program, or without a tray that
can show its icon, the app behaves as it did before.  ``CURSOR_SHUFFLE_AGENT``
names another agent program; set it to an empty value to turn the agent off.
"""

from __future__ import annotations

import getpass
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .. import APP_SLUG
from .host_env import frozen_executable, host_env, user_dir
from .randomizer import get_config_dir, is_generated_theme

ENV_OVERRIDE = "CURSOR_SHUFFLE_AGENT"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
_LOG = logging.getLogger(__name__)


def _disabled() -> bool:
    return os.environ.get(ENV_OVERRIDE) == ""


def executable() -> Path | None:
    """The agent program that belongs to this build, if there is one."""
    name = "cursor-shuffle-agent" + (".exe" if sys.platform == "win32" else "")
    override = os.environ.get(ENV_OVERRIDE)
    if override is not None:
        if not override:
            return None
        path = Path(override)
    elif getattr(sys, "frozen", False):
        path = Path(sys.executable).with_name(name)
    else:
        path = PROJECT_ROOT / "agent" / "target" / "release" / name
    return path if path.is_file() else None


def available() -> bool:
    return executable() is not None


def endpoint() -> str:
    """The socket (on Windows: named pipe) the agent takes commands on."""
    if sys.platform == "win32":
        return rf"\\.\pipe\{APP_SLUG}-agent-{getpass.getuser()}"
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        runtime = f"/run/user/{os.getuid()}"
    if os.path.isdir(runtime):
        return os.path.join(runtime, f"{APP_SLUG}-agent.sock")
    return str(get_config_dir() / "agent.sock")


def _socket_exchange(path: str, line: bytes, timeout: float) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall(line)
        reply = b""
        while not reply.endswith(b"\n"):
            chunk = sock.recv(256)
            if not chunk:
                break
            reply += chunk
    return reply


def _pipe_exchange(path: str, line: bytes, timeout: float) -> bytes:
    """As ``_socket_exchange``; pipe reads cannot time out, so use a thread."""
    replies: list[bytes] = []

    def talk() -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                with open(path, "r+b", buffering=0) as pipe:
                    pipe.write(line)
                    replies.append(pipe.read(256) or b"")
                return
            except FileNotFoundError:
                return
            except OSError:  # its only instance is serving someone else
                if time.monotonic() >= deadline:
                    return
                time.sleep(0.05)

    thread = threading.Thread(target=talk, daemon=True)
    thread.start()
    thread.join(timeout)
    return replies[0] if replies else b""


def request(command: str, timeout: float = 2.0) -> str | None:
    """Send one command line to the agent; ``None`` when none answers."""
    if _disabled():
        return None
    exchange = _pipe_exchange if sys.platform == "win32" else _socket_exchange
    try:
        reply = exchange(endpoint(), f"{command}\n".encode(), timeout)
    except OSError:
        return None
    return reply.decode("utf-8", errors="replace").strip() or None


def is_running() -> bool:
    return request("STATUS", timeout=1.0) is not None


def notify_reload() -> None:
    """Let a running agent pick up a change at once instead of on its next tick."""
    request("RELOAD", timeout=1.0)


def stop(timeout: float = 10.0) -> dict[str, int] | None:
    """Ask a running agent to quit and wait until it has.

    Returns what it hands back (``next``: when its timer would have fired, or 0;
    ``clicks``: mouse clicks counted towards a change), or ``None`` if no agent
    answered.  A change it is making is finished first.
    """
    deadline = time.monotonic() + timeout
    reply = request("QUIT", timeout=min(timeout, 6.0))
    if reply is None or not reply.startswith("OK"):
        return None
    state = {"next": 0, "clicks": 0}
    for field in reply.split()[1:]:
        key, _, value = field.partition("=")
        if key in state and value.isdigit():
            state[key] = int(value)
    while is_running() and time.monotonic() < deadline:
        time.sleep(0.05)
    return state


def app_command() -> list[str]:
    """How the agent starts this app, also after the app has exited."""
    if getattr(sys, "frozen", False):
        return [frozen_executable()]
    python = Path(sys.executable)
    if sys.platform == "win32":
        windowless = python.with_name("pythonw.exe")
        if windowless.is_file():
            python = windowless
    script = PROJECT_ROOT / "main.py"
    if script.is_file():
        return [str(python), str(script)]
    # Installed with pip.  With -m, sys.argv[0] stays a file the app can register
    # to start itself.
    return [str(python), "-m", "cursor_shuffle"]


def _launchable() -> Path | None:
    """The agent program at a path that outlives this process."""
    program = executable()
    appdir = os.environ.get("APPDIR", "")
    if program is None or not appdir:
        return program
    if not program.resolve().is_relative_to(Path(appdir).resolve()):
        return program
    # An AppImage's mount goes away when the app exits, so run a copy.
    target = user_dir("XDG_DATA_HOME", Path.home() / ".local" / "share") / APP_SLUG / program.name
    try:
        image = program.read_bytes()
        if not target.is_file() or target.read_bytes() != image:
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(f".{target.name}.{os.getpid()}")
            partial.write_bytes(image)
            partial.chmod(0o755)
            os.replace(partial, target)
    except OSError:
        _LOG.warning("Could not copy the tray agent out of the AppImage", exc_info=True)
        return None
    return target


def wait_for_tray(seconds: int) -> bool:
    """Whether a tray for the agent's icon is there, or appears in time."""
    program = _launchable()
    if program is None:
        return False
    try:
        check = subprocess.run(
            [str(program), "--check-tray", str(seconds)],
            env=host_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=seconds + 5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return check.returncode == 0


def _command(program: Path, resume: bool, next_ts: float) -> list[str]:
    from ..cursors.xcursor import get_system_theme_dirs, get_user_theme_dirs

    command = [str(program), "--config-dir", str(get_config_dir()), "--listen", endpoint()]
    for root in dict.fromkeys([*get_user_theme_dirs(), *get_system_theme_dirs()]):
        command += ["--icon-root", str(root)]
    if resume:
        command.append("--resume")
    if next_ts > time.time():
        command += ["--next", str(int(next_ts))]
    return [*command, "--", *app_command()]


def start(*, resume: bool = False, next_ts: float = 0.0, timeout: float = 5.0) -> bool:
    """Start the agent; true once it is running and its icon can show.

    ``resume`` says that it takes over from a window, whose countdown ends at
    ``next_ts``.  On failure no agent is left running.
    """
    program = None if _disabled() else _launchable()
    if program is None:
        return False
    options: dict = {
        "env": host_env(),
        # Not the install folder or an AppImage mount, which must stay free.
        "cwd": str(Path.home()),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        process = subprocess.Popen(_command(program, resume, next_ts), **options)
    except OSError:
        _LOG.warning("Could not start the tray agent", exc_info=True)
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        exited = process.poll()
        fields = (request("STATUS", timeout=1.0) or "").split()
        # Another agent may answer: one still quitting, or one started alongside.
        if f"pid={process.pid}" in fields:
            if "tray=1" in fields:
                return True
            stop()
            break
        if exited is not None:
            break
        time.sleep(0.02)
    else:
        process.kill()
    _LOG.warning("The tray agent cannot show an icon here")
    return False


def quick_apply_themes(themes: list[dict]) -> list[dict]:
    """The tray's Quick Apply list: your own themes, else the first system ones."""
    source = [theme for theme in themes if not is_generated_theme(theme)]
    return ([theme for theme in source if theme["user"]] or source[:12])[:15]


def _write_json_atomic(path, data) -> bool:
    """Write `data` as JSON to `path` through a temp file, as always."""
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(handle.name, path)
        return True
    except OSError:
        return False


def write_tray_themes(themes: list[dict]) -> None:
    """Save the Quick Apply list where the agent reads it.

    Also writes every scanned pack's id, so the agent can tell a pack a
    hotkey or per-app rule points at is still installed.
    """
    from ..cursors.cursor_customization import custom_theme_id

    entries = []
    for theme in quick_apply_themes(themes):
        try:
            theme["id"].encode("utf-8")
        except UnicodeEncodeError:
            continue  # a folder name that is not UTF-8, which the agent cannot pass on
        entries.append({
            "id": theme["id"],
            "name": theme["name"].encode("utf-8", "replace").decode("utf-8"),
            # In use instead of the pack when the user has changed cursors in it.
            "copy": custom_theme_id(theme["id"]),
        })
    if not _write_json_atomic(get_config_dir() / "tray_themes.json", entries):
        _LOG.warning("Could not save the tray's Quick Apply list", exc_info=True)

    installed = []
    for theme in themes:
        theme_id = theme.get("id")
        if isinstance(theme_id, str) and theme_id:
            try:
                theme_id.encode("utf-8")
            except UnicodeEncodeError:
                continue
            installed.append(theme_id)
    if installed and not _write_json_atomic(get_config_dir() / "installed_themes.json", installed):
        _LOG.warning("Could not save the installed pack list", exc_info=True)
