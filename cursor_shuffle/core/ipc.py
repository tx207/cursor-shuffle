"""Single-instance IPC shared by the GUI and the headless CLI.

Only ``QtNetwork`` is needed here (never ``QtWidgets``), so commands such as
``--status`` or ``--set-triggers`` work on machines without a display or the
X11/OpenGL system libraries the GUI needs.
"""

from __future__ import annotations

import getpass
import re


def ipc_server_name_for_user(user: str) -> str:
    """The local IPC endpoint name for one user, valid on Linux and Windows.

    Linux calls uses it as a Unix socket name, Windows as a named pipe
    (``\\\\.\\pipe\\<name>``) — pipe names reject characters such as the
    backslash in a ``DOMAIN\\user`` account, so anything unusual is folded
    to ``_``.  Ordinary user names are unchanged.
    """
    cleaned = re.sub(r"[^A-Za-z0-9_.\-]+", "_", user).strip("_.-") or "user"
    return f"cursor-shuffle-{cleaned}"


IPC_SERVER_NAME = ipc_server_name_for_user(getpass.getuser())


# The window answers once the work is done, and to apply a theme it runs several
# desktop tools.  ENGINE: requests (cursor_engines) may convert whole packs.
_SLOW_COMMANDS = ("APPLY:", "DEFAULT", "RANDOM", "SIZE:")
_ENGINE_REPLY_TIMEOUT_MS = 600_000


def send_ipc_command(
    command: str,
    timeout_ms: int = 350,
    *,
    server_name: str | None = None,
) -> tuple[bool, str]:
    """Send ``command`` to the running instance.

    Returns ``(delivered, response)``.  ``delivered`` is False when no instance
    is listening, which callers treat as "start the GUI" (or as a no-op for
    commands that only make sense with a running window).  An empty response
    means that the window did not answer.
    """
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(server_name or IPC_SERVER_NAME)
    if not sock.waitForConnected(timeout_ms):
        return False, ""
    # A file name that is not UTF-8 can be a theme id.
    sock.write(command.encode("utf-8", "surrogateescape"))
    sock.flush()
    response = b""
    if command.startswith("ENGINE:"):
        reply_timeout_ms = _ENGINE_REPLY_TIMEOUT_MS
    elif command.startswith(_SLOW_COMMANDS):
        reply_timeout_ms = 60_000
    else:
        reply_timeout_ms = 1_000
    # The window closes the connection behind its answer.
    while sock.waitForReadyRead(reply_timeout_ms):
        response += bytes(sock.readAll())
    response += bytes(sock.readAll())
    sock.disconnectFromServer()
    return True, response.decode("utf-8", "replace").strip()
