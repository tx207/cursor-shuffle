"""Importable engines extracted from Cursor Shuffle, one per file.

==============  ================================================================
Module          Engine
==============  ================================================================
``folder_tree``          Nested, collapsible folders over opaque item ids
``pack_folders``         Pack-library folder model: moves, search visibility, storage
``windows_pack``         Windows pack import: role mapping, INF schemes,
                         theme building (native or converted)
``wincursor``            Low-level ``.cur``/``.ani`` decode + Xcursor encode
``windows_to_xcursor``   Windows ``.cur``/``.ani`` packs → Xcursor themes
``xcursor_to_windows``   Xcursor themes → Windows ``.cur``/``.ani`` packs
``service``              JSON request dispatch shared by window and CLI
``remote``               Call a running tray instance from another app
``archive``              Safe ZIP extraction used by the pack importer
==============  ================================================================

The package is independent of the Cursor Shuffle app: no module here imports
``cursor_shuffle`` (or Qt), so another application can import and run the
engines directly — even in a process where the app package is unavailable.
Hosts that want the app's localized messages can register a translator with
``cursor_engines.windows_pack.set_translator`` / ``cursor_engines.archive``
``.set_translator``; the app does this itself when it sets its language.

Quick start (from the repository root, or anywhere after ``pip install .``)::

    from cursor_engines import FolderTree, convert_xcursor_theme_to_windows
    from cursor_engines.windows_to_xcursor import convert_windows_pack_to_xcursor

See ``README.md`` in this folder for the full import guide and examples.

Imports are lazy (PEP 562): touching ``cursor_engines.folder_tree`` — as
``cursor_shuffle.core.randomizer`` does at startup — must not drag the
converters or Qt-adjacent modules in with it.
"""

from typing import Any

_LAZY: dict[str, str] = {
    "ROOT_ID": "folder_tree",
    "FolderRow": "folder_tree",
    "FolderTree": "folder_tree",
    "ConvertOptions": "windows_to_xcursor",
    "convert_windows_file_to_xcursor": "windows_to_xcursor",
    "convert_windows_pack_to_xcursor": "windows_to_xcursor",
    "convert_windows_zip_to_xcursor": "windows_to_xcursor",
    "WINDOWS_ROLE_SLOTS": "xcursor_to_windows",
    "convert_xcursor_file_to_windows": "xcursor_to_windows",
    "convert_xcursor_theme_to_windows": "xcursor_to_windows",
    "encode_ani": "xcursor_to_windows",
    "encode_cur": "xcursor_to_windows",
    "encode_windows_cursor": "xcursor_to_windows",
    "PackFolders": "pack_folders",
    "JsonFileStore": "pack_folders",
    "MappingStore": "pack_folders",
}

__all__ = [
    "ROOT_ID",
    "WINDOWS_ROLE_SLOTS",
    "ConvertOptions",
    "FolderRow",
    "FolderTree",
    "JsonFileStore",
    "MappingStore",
    "PackFolders",
    "convert_windows_file_to_xcursor",
    "convert_windows_pack_to_xcursor",
    "convert_windows_zip_to_xcursor",
    "convert_xcursor_file_to_windows",
    "convert_xcursor_theme_to_windows",
    "encode_ani",
    "encode_cur",
    "encode_windows_cursor",
]


def __getattr__(name: str) -> Any:
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(f".{module_name}", __name__), name)


def __dir__() -> list[str]:
    return sorted(__all__)
