"""Single-instance IPC shared by the GUI and the headless CLI.

Only ``QtNetwork`` is needed here (never ``QtWidgets``), so commands such as
``--status`` or ``--set-triggers`` work on machines without a display or the
X11/OpenGL system libraries the GUI needs.
"""

from __future__ import annotations

import getpass

IPC_SERVER_NAME = f"cursor-shuffle-{getpass.getuser()}"


def send_ipc_command(
    command: str,
    timeout_ms: int = 350,
    *,
    server_name: str | None = None,
) -> tuple[bool, str]:
    """Send ``command`` to the running instance.

    Returns ``(delivered, response)``.  ``delivered`` is False when no instance
    is listening, which callers treat as "start the GUI" (or as a no-op for
    commands that only make sense with a running window).
    """
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(server_name or IPC_SERVER_NAME)
    if not sock.waitForConnected(timeout_ms):
        return False, ""
    sock.write(command.encode("utf-8"))
    sock.flush()
    if sock.waitForReadyRead(1000):
        resp = bytes(sock.readAll()).decode("utf-8", errors="replace").strip()
    else:
        resp = "OK"
    sock.disconnectFromServer()
    return True, resp
