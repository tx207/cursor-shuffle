"""Call the engines of a running Cursor Shuffle instance from another app.

No window needs to open: each call asks the resident instance (the hidden
tray window, when there is one) over its local IPC socket through the
``cursor-shuffle --engine '<json>'`` command line, and only falls back to a
short-lived headless engine process when no window is resident — for
example while the small Rust tray agent is holding the tray.  Either way
the caller gets the same JSON result, and nothing but stdout/stderr is
needed, so this works from any language or shell::

    from cursor_engines.remote import call_engine, ping

    print(ping())   # {'pong': True, 'version': ..., 'mode': 'window', ...}
    result = call_engine(
        "convert.xcursor_to_windows",
        {"source": "MyTheme", "install_root": "installed-themes"},
    )

The executable is found, in order, from ``$CURSOR_SHUFFLE_BIN``, the
``cursor-shuffle`` entry point on ``PATH``, or ``python -m cursor_shuffle``.
A tiny CLI is included: ``python -m cursor_engines.remote ping``,
``... windows-to-xcursor SRC DEST`` and ``... xcursor-to-windows SRC DEST``.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys

__all__ = [
    "EngineCallError",
    "call_engine",
    "capabilities",
    "convert_windows_file_to_xcursor",
    "convert_windows_pack_to_xcursor",
    "convert_windows_zip_to_xcursor",
    "convert_xcursor_file_to_windows",
    "convert_xcursor_theme_to_windows",
    "folder_flatten",
    "folder_reconcile",
    "folder_sanitize",
    "pack_folders_create",
    "pack_folders_get",
    "pack_folders_move",
    "pack_folders_rename",
    "pack_folders_set",
    "pack_folders_toggle",
    "pack_folders_ungroup",
    "ping",
]


class EngineCallError(RuntimeError):
    """The engine answered with an error, or could not be reached at all."""

    def __init__(self, message: str, payload: dict | None = None) -> None:
        super().__init__(message)
        self.payload = payload


def _split_windows_commandline(value: str) -> list[str]:
    """Split a command line with the classic CommandLineToArgvW rules.

    POSIX ``shlex`` would eat the backslashes in ``C:\\Program Files\\…``,
    so Windows overrides get their own splitter (pure Python, unit-tested).
    """
    args: list[str] = []
    current: list[str] = []
    in_quotes = False
    has_token = False
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\":
            end = index
            while end < len(value) and value[end] == "\\":
                end += 1
            count = end - index
            if end < len(value) and value[end] == '"':
                current.append("\\" * (count // 2))
                has_token = True
                if count % 2:
                    current.append('"')
                else:
                    in_quotes = not in_quotes
                index = end + 1
            else:
                current.append("\\" * count)
                has_token = True
                index = end
            continue
        if char == '"':
            if in_quotes and index + 1 < len(value) and value[index + 1] == '"':
                current.append('"')
                index += 2
            else:
                in_quotes = not in_quotes
                index += 1
            has_token = True
            continue
        if char in " \t" and not in_quotes:
            if has_token:
                args.append("".join(current))
                current = []
                has_token = False
            index += 1
            continue
        current.append(char)
        has_token = True
        index += 1
    if has_token:
        args.append("".join(current))
    return args


def _split_command_override(value: str) -> list[str]:
    if os.name == "nt":
        return _split_windows_commandline(value)
    return shlex.split(value)


def _cli_command() -> list[str]:
    override = os.environ.get("CURSOR_SHUFFLE_BIN", "")
    if override.strip():
        return _split_command_override(override)
    # On Windows prefer the console entry point: the GUI-subsystem launcher
    # has no console of its own when a human runs it from a terminal.
    names = ("cursor-shuffle-cli", "cursor-shuffle") if os.name == "nt" else (
        "cursor-shuffle", "cursor-shuffle-cli",
    )
    for name in names:
        found = shutil.which(name)
        if found:
            return [found]
    return [sys.executable, "-m", "cursor_shuffle"]


def call_engine(action: str, params: dict | None = None, *, timeout: float = 600) -> dict:
    """Run one engine action on the resident instance; returns its result dict.

    Raises :class:`EngineCallError` with the reply payload when the engine
    reports a failure (bad params, unreadable pack, …).
    """
    request = {"action": action, "params": params or {}}
    run_kwargs: dict = {
        "capture_output": True,
        "text": True,
        # JSON replies are UTF-8 on both platforms; never decode them with
        # the Windows console code page.
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        # A GUI caller must not flash a console window for the CLI child.
        run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            [*_cli_command(), "--engine", json.dumps(request)],
            **run_kwargs,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise EngineCallError(f"Could not reach Cursor Shuffle: {exc}") from exc
    try:
        payload = json.loads(completed.stdout.strip())
    except ValueError:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise EngineCallError(f"Cursor Shuffle engine gave no JSON reply: {detail}") from None
    if not isinstance(payload, dict) or not payload.get("ok"):
        error = payload.get("error") if isinstance(payload, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        raise EngineCallError(message or f"Engine action {action!r} failed", payload)
    result = payload.get("result")
    return result if isinstance(result, dict) else {}


def ping() -> dict:
    return call_engine("ping")


def capabilities() -> dict:
    return call_engine("capabilities")


def folder_sanitize(data) -> dict:
    return call_engine("folder.sanitize", {"data": data})


def pack_folders_get() -> dict:
    return call_engine("pack_folders.get")


def pack_folders_set(tree: dict) -> dict:
    return call_engine("pack_folders.set", {"tree": tree})


def folder_reconcile(data, item_ids) -> dict:
    return call_engine("folder.reconcile", {"data": data, "item_ids": list(item_ids)})


def folder_flatten(data, include_collapsed: bool = True) -> dict:
    return call_engine("folder.flatten", {"data": data, "include_collapsed": include_collapsed})


def pack_folders_move(node_id: str, mode: str = "into", target: str = "") -> dict:
    return call_engine("pack_folders.move", {"id": node_id, "mode": mode, "target": target})


def pack_folders_create(name: str, parent: str = "", with_item: str | None = None) -> dict:
    return call_engine("pack_folders.create", {"name": name, "parent": parent, "with_item": with_item})


def pack_folders_rename(folder_id: str, name: str) -> dict:
    return call_engine("pack_folders.rename", {"id": folder_id, "name": name})


def pack_folders_toggle(folder_id: str) -> dict:
    return call_engine("pack_folders.toggle", {"id": folder_id})


def pack_folders_ungroup(folder_id: str) -> dict:
    return call_engine("pack_folders.ungroup", {"id": folder_id})


def convert_windows_pack_to_xcursor(source, install_root, theme_name=None) -> dict:
    params = {"source": str(source), "install_root": str(install_root)}
    if theme_name:
        params["theme_name"] = theme_name
    return call_engine("convert.windows_to_xcursor", params)


def convert_windows_zip_to_xcursor(source_zip, install_root, theme_name=None) -> dict:
    params = {"source": str(source_zip), "install_root": str(install_root)}
    if theme_name:
        params["theme_name"] = theme_name
    return call_engine("convert.windows_zip_to_xcursor", params)


def convert_windows_file_to_xcursor(source, destination) -> dict:
    return call_engine(
        "convert.windows_file_to_xcursor",
        {"source": str(source), "destination": str(destination)},
    )


def convert_xcursor_theme_to_windows(source, install_root, theme_name=None) -> dict:
    params = {"source": str(source), "install_root": str(install_root)}
    if theme_name:
        params["theme_name"] = theme_name
    return call_engine("convert.xcursor_to_windows", params)


def convert_xcursor_file_to_windows(source, destination=None) -> dict:
    params = {"source": str(source)}
    if destination is not None:
        params["destination"] = str(destination)
    return call_engine("convert.xcursor_file_to_windows", params)


def _print_line_utf8(text: str, *, error: bool = False) -> None:
    """Write as UTF-8 bytes (Windows consoles are not UTF-8 by default)."""
    stream = sys.stderr if error else sys.stdout
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        try:
            buffer.write(text.encode("utf-8", "surrogateescape") + b"\n")
            buffer.flush()
            return
        except (OSError, ValueError):
            pass
    print(text, file=stream)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="cursor_engines.remote",
        description="Call the running Cursor Shuffle engines without opening a window.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ping", help="check the resident instance is there")
    sub.add_parser("capabilities", help="list engine actions")
    for name, help_text in (
        ("windows-to-xcursor", "convert a Windows pack/folder/ZIP to an Xcursor theme"),
        ("xcursor-to-windows", "convert an Xcursor theme folder to a Windows pack"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("source")
        command.add_argument("install_root")
        command.add_argument("--theme-name")
    args = parser.parse_args(argv)
    try:
        if args.command == "ping":
            result = ping()
        elif args.command == "capabilities":
            result = capabilities()
        elif args.command == "windows-to-xcursor":
            result = convert_windows_pack_to_xcursor(args.source, args.install_root, args.theme_name)
        else:
            result = convert_xcursor_theme_to_windows(args.source, args.install_root, args.theme_name)
    except EngineCallError as exc:
        _print_line_utf8(
            json.dumps(exc.payload or {"ok": False, "error": {"message": str(exc)}}), error=True
        )
        return 1
    _print_line_utf8(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
