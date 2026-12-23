"""Engine dispatch, the ``--engine`` CLI, and the remote client (Qt-free)."""

from __future__ import annotations

import json
import struct
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cursor_engines.remote import EngineCallError, call_engine
from cursor_engines.service import EngineContext, handle_engine_request
from cursor_shuffle.app import run_headless_cli, unknown_arguments


def _xcursor_bytes(pixel: bytes) -> bytes:
    chunk = struct.pack("<9I", 36, 0xFFFD0002, 32, 1, 2, 2, 0, 0, 0) + pixel * 4
    toc = struct.pack("<III", 0xFFFD0002, 32, 28)
    return struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1) + toc + chunk


def _cur_bytes(bgra: bytes) -> bytes:
    xor = bgra * 4
    mask = bytes(4 * 2)
    payload = struct.pack(
        "<IiiHHIIiiII", 40, 2, 4, 1, 32, 0, len(xor) + len(mask), 0, 0, 0, 0
    ) + xor + mask
    entry = struct.pack("<BBBBHHII", 2, 2, 0, 0, 0, 0, len(payload), 22)
    return struct.pack("<HHH", 0, 2, 1) + entry + payload


def test_ping_capabilities_and_folder_actions() -> None:
    context = EngineContext(mode="window", window_visible=False)
    reply = handle_engine_request({"id": 7, "action": "ping"}, context)
    assert reply["id"] == 7 and reply["ok"] is True
    assert reply["result"]["pong"] is True
    assert reply["result"]["mode"] == "window"
    assert reply["result"]["window_visible"] is False

    reply = handle_engine_request({"action": "folder.reconcile", "params": {
        "data": {"version": 1, "children": [{"kind": "item", "id": "gone"}]},
        "item_ids": ["kept"],
    }})
    assert reply["ok"] is True
    assert [c["id"] for c in reply["result"]["tree"]["children"]] == ["kept"]

    reply = handle_engine_request({"action": "nope"})
    assert reply["ok"] is False
    assert reply["error"]["code"] == "unknown_action"

    reply = handle_engine_request("not-a-dict")
    assert reply["ok"] is False and reply["error"]["code"] == "bad_request"

    reply = handle_engine_request({"action": "pack_folders.get"})
    assert reply["ok"] is False and reply["error"]["code"] == "not_resident"


def test_pack_folders_actions_use_the_host_context() -> None:
    stored: dict = {}
    from cursor_shuffle.core.folder_tree import FolderTree

    def _set(data):
        stored.clear()
        stored.update(FolderTree.from_dict(data).to_dict())
        return dict(stored)

    context = EngineContext(
        mode="window", get_pack_folders=lambda: dict(stored), set_pack_folders=_set
    )
    reply = handle_engine_request(
        {"action": "pack_folders.set", "params": {"tree": {"children": [
            {"kind": "folder", "id": "f1", "name": "Favs", "collapsed": True,
             "children": [{"kind": "item", "id": "pack-a"}]},
        ]}}},
        context,
    )
    assert reply["ok"] is True, reply
    assert stored["children"][0]["name"] == "Favs"
    reply = handle_engine_request({"action": "pack_folders.get"}, context)
    assert reply["result"]["tree"] == stored


def test_conversion_actions_over_the_service(tmp_path: Path) -> None:
    theme = tmp_path / "Demo"
    (theme / "cursors").mkdir(parents=True)
    (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
    (theme / "cursors" / "left_ptr").write_bytes(_xcursor_bytes(bytes((0, 0, 255, 255))))

    reply = handle_engine_request({"action": "convert.xcursor_to_windows", "params": {
        "source": str(theme), "install_root": str(tmp_path / "win"),
    }})
    assert reply["ok"] is True, reply
    result = reply["result"]
    assert result["roles_found"] == ["default"]
    assert (Path(result["theme_path"]) / "cursors" / "Arrow.cur").is_file()

    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "Arrow.cur").write_bytes(_cur_bytes(bytes((0, 0, 255, 255))))
    reply = handle_engine_request({"action": "convert.windows_to_xcursor", "params": {
        "source": str(pack), "install_root": str(tmp_path / "x"),
    }})
    assert reply["ok"] is True, reply
    assert "default" in reply["result"]["roles_found"]
    assert (Path(reply["result"]["theme_path"]) / "cursors" / "left_ptr").is_file()


def test_engine_cli_forwards_to_the_resident_instance() -> None:
    seen: list[str] = []

    def fake_send(command, **_kwargs):
        seen.append(command)
        return True, json.dumps({"id": None, "ok": True, "result": {"pong": True}})

    out = StringIO()
    with patch("cursor_shuffle.app.send_ipc_command", side_effect=fake_send), redirect_stdout(out):
        assert run_headless_cli(["--engine", '{"action": "ping"}']) == 0
    assert seen == ['ENGINE:{"action": "ping"}']
    assert json.loads(out.getvalue())["ok"] is True

    with (
        patch("cursor_shuffle.app.send_ipc_command", return_value=(True, "")),
        redirect_stderr(StringIO()),
    ):
        assert run_headless_cli(["--engine-ping"]) == 1


def test_engine_cli_runs_headless_without_a_window(tmp_path: Path) -> None:
    out = StringIO()
    with (
        patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
        redirect_stdout(out),
    ):
        code = run_headless_cli(["--engine", json.dumps({
            "action": "convert.xcursor_to_windows",
            "params": {"source": str(tmp_path / "missing"), "install_root": str(tmp_path)},
        })])
    assert code == 1
    assert json.loads(out.getvalue())["ok"] is False

    with (
        patch("cursor_shuffle.app.send_ipc_command", return_value=(False, "")),
        redirect_stderr(StringIO()),
    ):
        assert run_headless_cli(["--engine", "{not json"]) == 2
    assert unknown_arguments(["--engine", "{}", "--engine-ping"]) == []


def test_remote_client_wraps_the_cli() -> None:
    calls: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"id": None, "ok": True, "result": {"pong": True}}),
            stderr="",
        )

    with patch("cursor_engines.remote.subprocess.run", side_effect=fake_run):
        assert call_engine("ping") == {"pong": True}
    argv = calls[0]
    assert "--engine" in argv
    assert json.loads(argv[-1])["action"] == "ping"

    def fake_fail(argv, **_kwargs):
        return SimpleNamespace(
            returncode=1,
            stdout=json.dumps({"ok": False, "error": {"code": "bad_request", "message": "nope"}}),
            stderr="",
        )

    with patch("cursor_engines.remote.subprocess.run", side_effect=fake_fail):
        try:
            call_engine("ping")
        except EngineCallError as exc:
            assert exc.payload["error"]["code"] == "bad_request"
        else:  # pragma: no cover
            raise AssertionError("expected EngineCallError")


def test_ipc_server_name_is_valid_for_windows_pipes_and_linux_sockets() -> None:
    from cursor_shuffle.core.ipc import IPC_SERVER_NAME, ipc_server_name_for_user
    from cursor_shuffle.platforms.linux import LinuxBackend
    from cursor_shuffle.platforms.windows import WindowsBackend

    # Ordinary names are unchanged; DOMAIN\user / spaces fold to "_" so the
    # name is legal both as a Unix socket and as a \\.\pipe\ name.
    assert ipc_server_name_for_user("alice") == "cursor-shuffle-alice"
    assert ipc_server_name_for_user(r"CORP\alice smith") == "cursor-shuffle-CORP_alice_smith"
    assert ipc_server_name_for_user("///") == "cursor-shuffle-user"
    # Every sender and the listening window agree on one endpoint.
    assert LinuxBackend.IPC_SERVER_NAME == IPC_SERVER_NAME
    assert WindowsBackend.IPC_SERVER_NAME == IPC_SERVER_NAME


def test_windows_commandline_splitting_keeps_backslashes() -> None:
    from cursor_engines.remote import _split_windows_commandline

    assert _split_windows_commandline(
        r'"C:\Program Files\Cursor Shuffle\cursor-shuffle-cli.exe" --engine {}'
    ) == [r"C:\Program Files\Cursor Shuffle\cursor-shuffle-cli.exe", "--engine", "{}"]
    assert _split_windows_commandline(r"C:\tools\cursor-shuffle.exe --size 32") == [
        r"C:\tools\cursor-shuffle.exe", "--size", "32",
    ]
    # A backslash pair before the closing quote is one literal backslash.
    assert _split_windows_commandline(r'--name "C:\My Theme\\" x') == [
        "--name", "C:\\My Theme\\", "x",
    ]
    assert _split_windows_commandline(r'--msg "say ""hi"""') == ["--msg", 'say "hi"']


def test_remote_client_requests_utf8_and_no_console_window() -> None:
    import os

    seen: dict = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "result": {"pong": True}}),
            stderr="",
        )

    with patch("cursor_engines.remote.subprocess.run", side_effect=fake_run):
        call_engine("ping")
    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"
    if os.name == "nt":  # pragma: no cover - exercised on Windows CI
        assert seen["creationflags"]


def test_engine_replies_are_written_as_utf8_bytes() -> None:
    import io
    import sys

    from cursor_shuffle.app import _write_line_utf8

    fake_stdout = SimpleNamespace(buffer=io.BytesIO())
    with patch.object(sys, "stdout", fake_stdout):
        _write_line_utf8('{"theme": "Chủ đề đẹp"}')
    assert fake_stdout.buffer.getvalue().decode("utf-8") == '{"theme": "Chủ đề đẹp"}\n'
