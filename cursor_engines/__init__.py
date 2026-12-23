"""Importable engines extracted from Cursor Shuffle, one per file.

==============  ================================================================
Module          Engine
==============  ================================================================
``folder_tree``          Nested, collapsible folders over opaque item ids
``windows_to_xcursor``   Windows ``.cur``/``.ani`` packs → Xcursor themes
``xcursor_to_windows``   Xcursor themes → Windows ``.cur``/``.ani`` packs
``service``              JSON request dispatch shared by window and CLI
``remote``               Call a running tray instance from another app
==============  ================================================================

Quick start (from the repository root, or anywhere after ``pip install .``)::

    from cursor_engines import FolderTree, convert_xcursor_theme_to_windows
    from cursor_engines.windows_to_xcursor import convert_windows_pack_to_xcursor

See ``README.md`` in this folder for the full import guide and examples.
"""

from .folder_tree import ROOT_ID, FolderRow, FolderTree
from .windows_to_xcursor import (
    ConvertOptions,
    convert_windows_file_to_xcursor,
    convert_windows_pack_to_xcursor,
    convert_windows_zip_to_xcursor,
)
from .xcursor_to_windows import (
    WINDOWS_ROLE_SLOTS,
    convert_xcursor_file_to_windows,
    convert_xcursor_theme_to_windows,
    encode_ani,
    encode_cur,
    encode_windows_cursor,
)

__all__ = [
    "ROOT_ID",
    "WINDOWS_ROLE_SLOTS",
    "ConvertOptions",
    "FolderRow",
    "FolderTree",
    "convert_windows_file_to_xcursor",
    "convert_windows_pack_to_xcursor",
    "convert_windows_zip_to_xcursor",
    "convert_xcursor_file_to_windows",
    "convert_xcursor_theme_to_windows",
    "encode_ani",
    "encode_cur",
    "encode_windows_cursor",
]
