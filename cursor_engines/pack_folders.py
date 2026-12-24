"""Pack library folders: the model behind the library's folder view.

Everything the library needs to organise packs lives here, without Qt and
without the Cursor Shuffle app: the folder tree (``folder_tree``), the rules
for moving rows, which rows are visible for a search, and where the data is
stored.  The app draws the rows and forwards clicks; this module decides.

Storage is a small :class:`FolderStore` protocol with two stock versions:

* :class:`MappingStore` — a dict the host already owns (the app keeps the
  folder tree inside its settings dict);
* :class:`JsonFileStore` — one key of a JSON object file (headless use, or a
  separate application that owns a settings file).

Writes made by a user action go through :class:`PackFolders` methods, which
call ``on_change`` so a live view can refresh.  Loading a tree and pruning it
against the packs that exist never notifies anybody, so a view can call it
from inside its own refresh without recursion.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Protocol

from .folder_tree import ROOT_ID, FolderRow, FolderTree

__all__ = [
    "DROP_MODES",
    "FolderStore",
    "JsonFileStore",
    "MappingStore",
    "PackFolders",
]

#: How a dropped node is placed: inside a folder, or next to a sibling.
DROP_MODES = ("into", "before", "after")


class FolderStore(Protocol):
    """Where the persisted tree lives.  ``load`` may return anything (it is sanitised)."""

    def load(self) -> Any: ...

    def save(self, data: dict) -> None: ...


class MappingStore:
    """Keep the tree under ``key`` in a dict the host owns (updated in place)."""

    def __init__(
        self,
        mapping: dict,
        key: str = "pack_folders",
        *,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        self._mapping = mapping
        self._key = key
        self._on_write = on_write

    def load(self) -> Any:
        return self._mapping.get(self._key)

    def save(self, data: dict) -> None:
        self._mapping[self._key] = data
        if self._on_write is not None:
            self._on_write()


class JsonFileStore:
    """Keep the tree under ``key`` in a JSON object file, writing atomically.

    Other keys in the file are preserved, so this can share a settings file
    with another program.  A missing or unreadable file loads as "no tree".
    """

    def __init__(self, path: str | os.PathLike[str], key: str = "pack_folders") -> None:
        self.path = Path(path)
        self._key = key

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def load(self) -> Any:
        return self._read().get(self._key)

    def save(self, data: dict) -> None:
        document = self._read()
        document[self._key] = data
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".pack_folders-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(document, handle, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


class PackFolders:
    """Folder operations over one store.

    ``known_ids`` (where given) is the list of packs that exist right now;
    the tree is pruned to it and new packs are appended at the top level.
    """

    def __init__(
        self,
        store: FolderStore,
        *,
        on_change: Callable[[], None] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._on_change = on_change
        self._id_factory = id_factory

    # --- reading ----------------------------------------------------------------
    def tree(self, known_ids: Iterable[str] | None = None) -> FolderTree:
        """The stored tree, pruned to ``known_ids`` (saved back only if it changed)."""
        tree = FolderTree.from_dict(self._store.load(), id_factory=self._id_factory)
        if known_ids is not None and tree.reconcile(list(known_ids)):
            self._store.save(tree.to_dict())
        return tree

    def rows(self, known_ids: Iterable[str] | None = None) -> list[FolderRow]:
        """Every node in display order, collapsed folders' children included."""
        return self.tree(known_ids).flatten(include_collapsed=True)

    def visible(self, matched: set[str] | None = None, known_ids: Iterable[str] | None = None) -> set[str]:
        """Node ids that should show.

        Without ``matched`` (no search or source filter) nodes under a collapsed
        folder are hidden.  With it, a pack shows when it matched and a folder
        shows when any pack inside it matched; collapse state is ignored, so a
        search finds packs in closed folders.
        """
        tree = self.tree(known_ids)
        rows = tree.flatten(include_collapsed=True)
        if matched is None:
            return {row.node_id for row in rows if not row.under_collapsed}
        shown: set[str] = set()
        for row in rows:
            if row.kind == "item":
                if row.node_id in matched:
                    shown.add(row.node_id)
            elif matched.intersection(tree.descendant_item_ids(row.node_id)):
                shown.add(row.node_id)
        return shown

    # --- writing (each notifies ``on_change`` once) -----------------------------
    def move(self, node_id: str, mode: str, target: str = ROOT_ID,
             known_ids: Iterable[str] | None = None) -> bool:
        """Drop ``node_id`` into folder ``target`` (``""`` = top level), or before/after ``target``."""
        if mode not in DROP_MODES:
            return False
        tree = self.tree(known_ids)
        if mode == "into":
            moved = tree.move_into(node_id, target or ROOT_ID)
        else:
            moved = tree.move_before(node_id, target, after=(mode == "after"))
        return self._commit(tree, moved)

    def create(self, name: str, *, parent_id: str = ROOT_ID, with_item: str | None = None,
               known_ids: Iterable[str] | None = None) -> str:
        """Create a folder (optionally holding ``with_item``); return its id or ``""``."""
        tree = self.tree(known_ids)
        folder_id = tree.create_folder(name, parent_id=parent_id)
        if not folder_id:
            return ""
        if with_item:
            tree.move_into(with_item, folder_id)
        self._commit(tree, True)
        return folder_id

    def rename(self, folder_id: str, name: str, known_ids: Iterable[str] | None = None) -> bool:
        tree = self.tree(known_ids)
        return self._commit(tree, tree.rename_folder(folder_id, name))

    def toggle(self, folder_id: str, known_ids: Iterable[str] | None = None) -> bool | None:
        """Flip a folder open/closed; return the new collapsed state, ``None`` if unknown."""
        tree = self.tree(known_ids)
        if not tree.is_folder(folder_id):
            return None
        collapsed = tree.toggle_collapsed(folder_id)
        self._commit(tree, True)
        return collapsed

    def ungroup(self, folder_id: str, known_ids: Iterable[str] | None = None) -> bool:
        """Remove a folder but keep its contents, in its place."""
        tree = self.tree(known_ids)
        return self._commit(tree, tree.delete_folder(folder_id))

    def replace(self, data: Any, known_ids: Iterable[str] | None = None) -> dict:
        """Store a whole tree (sanitised first); return the stored snapshot."""
        tree = FolderTree.from_dict(data, id_factory=self._id_factory)
        if known_ids is not None:
            tree.reconcile(list(known_ids))
        self._store.save(tree.to_dict())
        self._notify()
        return tree.to_dict()

    def _commit(self, tree: FolderTree, changed: bool) -> bool:
        if changed:
            self._store.save(tree.to_dict())
            self._notify()
        return bool(changed)

    def _notify(self) -> None:
        if self._on_change is not None:
            self._on_change()
