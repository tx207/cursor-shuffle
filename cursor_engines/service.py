"""JSON request dispatch for the importable engines.

This is the server side of the tray-time calling mechanism: another app
sends one JSON object ::

    {"id": 1, "action": "convert.xcursor_to_windows",
     "params": {"source": "MyTheme", "install_root": "installed-themes"}}

and gets one JSON object back ::

    {"id": 1, "ok": true, "result": {...}}
    {"id": 1, "ok": false, "error": {"code": "...", "message": "..."}}

It is served two ways, with identical semantics:

* by the running Cursor Shuffle window over its local IPC socket
  (``ENGINE:<json>``), including while the window is hidden in the tray —
  see ``MainWindow._handle_engine_ipc``; pack-folder actions then act on the
  live settings and refresh the library;
* headless, by the ``--engine`` CLI flag when no window is resident (for
  example when only the small Rust tray agent is running): pure folder
  transforms and conversions run directly, pack-folder writes go to the
  settings file.

Callers normally do not use this module directly; ``cursor_engines.remote``
(and the ``cursor-shuffle --engine`` flag) wrap it.  It is public for hosts
that embed an engine endpoint of their own.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any



def _default_engine_version() -> str:
    """The installed distribution's version, without importing the app package."""
    try:
        from importlib.metadata import version
    except ImportError:  # Python < 3.8 fallback; the project needs newer anyway.
        return ""
    try:
        return version("cursor-shuffle")
    except Exception:
        return ""

__all__ = [
    "ENGINE_ACTIONS",
    "EngineContext",
    "EngineRequestError",
    "handle_engine_request",
    "is_slow_engine_action",
]

#: Actions whose work can take seconds (pack conversions) and should be run
#: off the UI thread by whoever hosts the endpoint.
_SLOW_ACTIONS = frozenset({
    "convert.windows_to_xcursor",
    "convert.windows_zip_to_xcursor",
    "convert.windows_file_to_xcursor",
    "convert.xcursor_to_windows",
    "convert.xcursor_file_to_windows",
})

#: Pack-folder actions act on the folder store of the hosting process.
_FOLDER_ACTIONS = frozenset({
    "folder.sanitize",
    "folder.reconcile",
    "folder.flatten",
    "pack_folders.get",
    "pack_folders.set",
    "pack_folders.move",
    "pack_folders.create",
    "pack_folders.rename",
    "pack_folders.toggle",
    "pack_folders.ungroup",
})

ENGINE_ACTIONS: tuple[str, ...] = (
    "ping",
    "capabilities",
    *(sorted(_SLOW_ACTIONS)),
    *(sorted(_FOLDER_ACTIONS)),
)


def is_slow_engine_action(action: object) -> bool:
    return isinstance(action, str) and action in _SLOW_ACTIONS


class EngineRequestError(ValueError):
    """A request that cannot be carried out as written, with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class EngineContext:
    """What the hosting process offers beyond the pure engines.

    ``mode`` is ``"window"`` when the request is served by the running GUI
    (even hidden in the tray) and ``"headless"`` when a short-lived CLI
    process runs it directly.
    """

    def __init__(
        self,
        *,
        mode: str = "headless",
        version: str = "",
        window_visible: bool = False,
        folder_store=None,
        folder_on_change=None,
    ) -> None:
        self.mode = mode
        self.version = version or _default_engine_version()
        self.window_visible = window_visible
        #: A :class:`cursor_engines.pack_folders.FolderStore`, or ``None`` when
        #: this process holds no pack library (folder writes are then refused).
        self.folder_store = folder_store
        #: Called after a folder change made by a request (the window refreshes).
        self.folder_on_change = folder_on_change


def _import_result_dict(result) -> dict:
    return {
        "theme_id": result.theme_id,
        "theme_path": str(result.theme_path),
        "display_name": result.display_name,
        "roles_found": list(result.roles_found),
        "warnings": list(result.warnings),
        "converted_files": int(result.converted_files),
        "copied_files": int(result.copied_files),
        "other_schemes": int(result.other_schemes),
    }


def _require(params: dict, key: str, *, path: bool = False):
    value = params.get(key)
    if value is None or value == "":
        raise EngineRequestError("invalid_params", f"Missing required param {key!r}")
    if path:
        if not isinstance(value, str):
            raise EngineRequestError("invalid_params", f"Param {key!r} must be a path string")
        return Path(value)
    return value


def _optional_theme_name(params: dict) -> str | None:
    value = params.get("theme_name")
    if value is not None and not isinstance(value, str):
        raise EngineRequestError("invalid_params", "Param 'theme_name' must be a string")
    return value


def _tree_param(params: dict):
    if "tree" not in params:
        raise EngineRequestError("invalid_params", "Missing required param 'tree'")
    return params["tree"]


def _id_param(params: dict) -> str:
    value = params.get("id", params.get("folder_id"))
    if not isinstance(value, str) or not value:
        raise EngineRequestError("invalid_params", "Missing required param 'id'")
    return value


def _dispatch_folders(action: str, params: dict, context: EngineContext) -> dict:
    """Pack-folder actions: pure transforms, or reads/writes of the host's store."""
    from cursor_engines.folder_tree import FolderTree
    from cursor_engines.pack_folders import DROP_MODES, PackFolders

    if action == "folder.sanitize":
        return {"tree": FolderTree.sanitize_data(params.get("data"))}
    if action == "folder.reconcile":
        tree = FolderTree.from_dict(params.get("data"))
        ids = params.get("item_ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise EngineRequestError("invalid_params", "Param 'item_ids' must be a list of strings")
        changed = tree.reconcile(ids)
        return {"tree": tree.to_dict(), "changed": bool(changed)}
    if action == "folder.flatten":
        tree = FolderTree.from_dict(params.get("data"))
        rows = tree.flatten(include_collapsed=bool(params.get("include_collapsed", True)))
        return {"rows": [asdict(row) for row in rows]}

    if context.folder_store is None:
        raise EngineRequestError(
            "no_pack_library",
            "This process holds no pack library, so pack folders cannot be changed here",
        )
    folders = PackFolders(context.folder_store, on_change=context.folder_on_change)
    if action == "pack_folders.get":
        return {"tree": folders.tree().to_dict()}
    if action == "pack_folders.set":
        return {"tree": folders.replace(_tree_param(params))}
    if action == "pack_folders.move":
        mode = params.get("mode", "into")
        if mode not in DROP_MODES:
            raise EngineRequestError("invalid_params", f"Param 'mode' must be one of {DROP_MODES}")
        target = params.get("target", "")
        if not isinstance(target, str):
            raise EngineRequestError("invalid_params", "Param 'target' must be a string")
        moved = folders.move(_id_param(params), mode, target)
        return {"moved": moved, "tree": folders.tree().to_dict()}
    if action == "pack_folders.create":
        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise EngineRequestError("invalid_params", "Missing required param 'name'")
        folder_id = folders.create(
            name,
            parent_id=str(params.get("parent", "") or ""),
            with_item=params.get("with_item") or None,
        )
        return {"folder_id": folder_id, "tree": folders.tree().to_dict()}
    if action == "pack_folders.rename":
        name = params.get("name")
        if not isinstance(name, str):
            raise EngineRequestError("invalid_params", "Param 'name' must be a string")
        renamed = folders.rename(_id_param(params), name)
        return {"renamed": renamed, "tree": folders.tree().to_dict()}
    if action == "pack_folders.toggle":
        collapsed = folders.toggle(_id_param(params))
        if collapsed is None:
            raise EngineRequestError("unknown_folder", "No folder with that id")
        return {"collapsed": collapsed, "tree": folders.tree().to_dict()}
    if action == "pack_folders.ungroup":
        removed = folders.ungroup(_id_param(params))
        return {"ungrouped": removed, "tree": folders.tree().to_dict()}
    raise EngineRequestError("unknown_action", f"Unknown folder action {action!r}")


def _dispatch(action: str, params: dict, context: EngineContext, progress) -> dict:
    if action in _FOLDER_ACTIONS:
        return _dispatch_folders(action, params, context)
    if action == "ping":
        return {
            "pong": True,
            "version": str(context.version),
            "mode": context.mode,
            "window_visible": bool(context.window_visible),
        }
    if action == "capabilities":
        return {"actions": list(ENGINE_ACTIONS)}

    if action in ("convert.windows_to_xcursor", "convert.windows_zip_to_xcursor"):
        from cursor_engines.windows_to_xcursor import convert_windows_pack_to_xcursor

        result = convert_windows_pack_to_xcursor(
            _require(params, "source", path=True),
            _require(params, "install_root", path=True),
            theme_name=_optional_theme_name(params),
            progress=progress,
        )
        return _import_result_dict(result)
    if action == "convert.windows_file_to_xcursor":
        from cursor_engines.windows_to_xcursor import convert_windows_file_to_xcursor

        path = convert_windows_file_to_xcursor(
            _require(params, "source", path=True), _require(params, "destination", path=True)
        )
        return {"path": str(path)}
    if action == "convert.xcursor_to_windows":
        from cursor_engines.xcursor_to_windows import convert_xcursor_theme_to_windows

        result = convert_xcursor_theme_to_windows(
            _require(params, "source", path=True),
            _require(params, "install_root", path=True),
            theme_name=_optional_theme_name(params),
            progress=progress,
        )
        return _import_result_dict(result)
    if action == "convert.xcursor_file_to_windows":
        from cursor_engines.xcursor_to_windows import convert_xcursor_file_to_windows

        destination = params.get("destination")
        if destination is not None and not isinstance(destination, str):
            raise EngineRequestError("invalid_params", "Param 'destination' must be a path string")
        path = convert_xcursor_file_to_windows(
            _require(params, "source", path=True), destination
        )
        return {"path": str(path)}

    raise EngineRequestError(
        "unknown_action",
        f"Unknown engine action {action!r} (valid: {', '.join(ENGINE_ACTIONS)})",
    )


def handle_engine_request(request: Any, context: EngineContext | None = None, *, progress=None) -> dict:
    """Run one engine request and always return a JSON-ready reply dict.

    ``progress(percent, message)`` is forwarded to conversions when given;
    hosts serving over IPC typically pass a cancellable progress callable.
    """
    request_id = request.get("id") if isinstance(request, dict) else None
    try:
        if not isinstance(request, dict):
            raise EngineRequestError("bad_request", "Request must be a JSON object")
        action = request.get("action")
        if not isinstance(action, str) or not action:
            raise EngineRequestError("bad_request", "Request needs a string 'action'")
        params = request.get("params") or {}
        if not isinstance(params, dict):
            raise EngineRequestError("invalid_params", "Request 'params' must be a JSON object")
        result = _dispatch(action, params, context or EngineContext(), progress)
    except EngineRequestError as exc:
        return {"id": request_id, "ok": False, "error": {"code": exc.code, "message": str(exc)}}
    except Exception as exc:  # the caller gets the failure, never a dead socket
        return {"id": request_id, "ok": False, "error": {"code": "engine_error", "message": str(exc)}}
    return {"id": request_id, "ok": True, "result": result}
