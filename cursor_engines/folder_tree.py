"""Folder organization engine — public import surface.

The engine itself lives in :mod:`cursor_shuffle.core.folder_tree` (the app
imports it from there); this module is the stable path to import from when
you only want the engine::

    from cursor_engines.folder_tree import FolderTree

    tree = FolderTree.from_dict(settings.get("pack_folders"))
    tree.reconcile([theme["id"] for theme in themes])   # drop gone, append new
    folder_id = tree.create_folder("Favorites")
    tree.move_into("some-theme-id", folder_id)          # drag & drop into it
    tree.set_collapsed(folder_id, True)
    settings["pack_folders"] = tree.to_dict()           # JSON-ready snapshot

The engine is Qt-free and stdlib-only.  To vendor it into another project,
copy ``cursor_shuffle/core/folder_tree.py`` as a single file (adjust this
import to wherever you put it); nothing else is required.
"""

from cursor_shuffle.core.folder_tree import (
    FORMAT_VERSION,
    MAX_DEPTH,
    MAX_NAME_LENGTH,
    MAX_NODES,
    ROOT_ID,
    FolderRow,
    FolderTree,
)

__all__ = [
    "FORMAT_VERSION",
    "MAX_DEPTH",
    "MAX_NAME_LENGTH",
    "MAX_NODES",
    "ROOT_ID",
    "FolderRow",
    "FolderTree",
]
