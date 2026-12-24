"""Reusable folder-tree organization engine (no Qt, no cursor knowledge).

This module is deliberately independent of the rest of the application: it
only knows about *items* (opaque string ids) nested inside *folders*, which
is exactly what both the pack library and the cursor preview grid need.
Import it anywhere::

    from cursor_engines.folder_tree import FolderTree

    tree = FolderTree.from_dict(settings.get("pack_folders"))
    tree.reconcile([theme["id"] for theme in themes])   # drop gone, append new
    tree.move_into("some-theme-id", folder_id)          # drag & drop
    settings["pack_folders"] = tree.to_dict()           # JSON-ready snapshot

Persisted shape (version 1)::

    {"version": 1, "children": [
        {"kind": "item", "id": "pack-a"},
        {"kind": "folder", "id": "folder-…", "name": "Favorites",
         "collapsed": False, "children": [
             {"kind": "item", "id": "pack-b"},
         ]},
    ]}

Invariants the engine guarantees after every operation (and after loading
anything, however damaged):

* every item id appears at most once across the whole tree;
* folder ids are unique and are never reused for an item;
* folders nest at most :data:`MAX_DEPTH` levels deep;
* unknown/malformed persisted nodes are dropped, never raised on, so a
  hand-edited ``settings.json`` cannot break the library or the preview.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from typing import Callable, Iterable

FORMAT_VERSION = 1
MAX_DEPTH = 8
MAX_NODES = 10_000
MAX_NAME_LENGTH = 80
ROOT_ID = ""  # parent id of top-level nodes
DEFAULT_FOLDER_ID = "folder-default"  # the built-in folder every library starts with
DEFAULT_FOLDER_NAME = "Default"


def _default_id_factory() -> str:
    return f"folder-{uuid.uuid4().hex[:16]}"


@dataclass(frozen=True)
class FolderRow:
    """One flattened node, in display order (see :meth:`FolderTree.flatten`)."""

    kind: str  # "item" | "folder"
    node_id: str
    parent_id: str  # ROOT_ID for top-level nodes
    depth: int
    name: str = ""  # folders only
    collapsed: bool = False  # folders only
    child_count: int = 0  # direct children (folders only)
    item_count: int = 0  # descendant items (folders only)
    under_collapsed: bool = False  # an ancestor folder is collapsed


class FolderTree:
    """An ordered tree of items grouped into collapsible folders."""

    def __init__(self, data: object = None, *, id_factory: Callable[[], str] | None = None):
        self._id_factory = id_factory or _default_id_factory
        self._root: list[dict] = []
        if data is not None:
            self._root = self._sanitize_children(
                data.get("children") if isinstance(data, dict) else data,
                depth=0,
                seen_items=set(),
                seen_folders=set(),
                budget=[MAX_NODES],
                known_ids=None,
            )

    # --- construction / persistence -------------------------------------

    @classmethod
    def from_dict(
        cls,
        data: object,
        *,
        known_ids: Iterable[str] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> "FolderTree":
        """Build from persisted data, optionally keeping only ``known_ids`` items."""
        tree = cls(id_factory=id_factory)
        if isinstance(data, dict):
            raw = data.get("children")
        else:
            raw = data
        known = None if known_ids is None else {str(i) for i in known_ids}
        tree._root = tree._sanitize_children(
            raw, depth=0, seen_items=set(), seen_folders=set(),
            budget=[MAX_NODES], known_ids=known,
        )
        return tree

    def to_dict(self) -> dict:
        """A deep-copied, JSON-ready snapshot of the whole tree."""
        return {"version": FORMAT_VERSION, "children": copy.deepcopy(self._root)}

    def ensure_default_folder(self) -> bool:
        """Add the built-in default folder at the top level if it is missing."""
        if self._find(DEFAULT_FOLDER_ID) is not None:
            return False
        self._root.insert(0, {
            "kind": "folder", "id": DEFAULT_FOLDER_ID, "name": DEFAULT_FOLDER_NAME,
            "collapsed": False, "children": [],
        })
        return True

    @classmethod
    def default_data(cls) -> dict:
        """A fresh tree holding only the built-in default folder."""
        tree = cls()
        tree.ensure_default_folder()
        return tree.to_dict()

    @staticmethod
    def sanitize_data(data: object) -> dict:
        """Normalize arbitrary persisted data into a valid tree dict.

        Used by settings sanitization, where the set of live item ids is not
        known yet; :meth:`reconcile` prunes stale ids when the UI loads.
        """
        return FolderTree.from_dict(data).to_dict()

    def _new_folder_id(self, seen: set[str]) -> str:
        for _ in range(100):
            candidate = str(self._id_factory() or "")
            if candidate and candidate not in seen:
                seen.add(candidate)
                return candidate
        suffix = 2
        base = f"folder-{uuid.uuid4().hex[:8]}"
        while f"{base}-{suffix}" in seen:
            suffix += 1
        candidate = f"{base}-{suffix}"
        seen.add(candidate)
        return candidate

    def _sanitize_children(
        self,
        raw: object,
        *,
        depth: int,
        seen_items: set[str],
        seen_folders: set[str],
        budget: list[int],
        known_ids: set[str] | None,
    ) -> list[dict]:
        if not isinstance(raw, list) or depth > MAX_DEPTH:
            return []
        nodes: list[dict] = []
        for entry in raw:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            if not isinstance(entry, dict):
                continue
            kind = entry.get("kind")
            node_id = entry.get("id")
            if not isinstance(node_id, str) or not node_id:
                continue
            if kind == "item":
                if node_id in seen_items or (known_ids is not None and node_id not in known_ids):
                    continue
                seen_items.add(node_id)
                nodes.append({"kind": "item", "id": node_id})
            elif kind == "folder":
                if node_id in seen_folders:
                    # Keep the folder, give the duplicate a fresh id.
                    node_id = self._new_folder_id(seen_folders)
                else:
                    seen_folders.add(node_id)
                name = str(entry.get("name") or "").strip()[:MAX_NAME_LENGTH] or "Folder"
                nodes.append({
                    "kind": "folder",
                    "id": node_id,
                    "name": name,
                    "collapsed": bool(entry.get("collapsed")),
                    "children": self._sanitize_children(
                        entry.get("children"), depth=depth + 1,
                        seen_items=seen_items, seen_folders=seen_folders,
                        budget=budget, known_ids=known_ids,
                    ),
                })
        return nodes

    # --- reconciliation with the live item set ---------------------------

    def reconcile(self, item_ids: Iterable[str]) -> bool:
        """Drop items that no longer exist; append new ones at the root.

        Returns True when the tree changed (a folder left empty by a removal
        is kept — the user created it on purpose).
        """
        ordered = [str(i) for i in dict.fromkeys(item_ids) if str(i)]
        known = set(ordered)
        before = self.to_dict()
        present: set[str] = set()

        def visit(children: list[dict]) -> None:
            kept: list[dict] = []
            for node in children:
                if node["kind"] == "item":
                    if node["id"] in known and node["id"] not in present:
                        present.add(node["id"])
                        kept.append(node)
                else:
                    visit(node["children"])
                    kept.append(node)
            children[:] = kept

        visit(self._root)
        for item_id in ordered:
            if item_id not in present:
                self._root.append({"kind": "item", "id": item_id})
        return self.to_dict() != before

    # --- queries -----------------------------------------------------------

    def _find(self, node_id: str) -> tuple[dict, list[dict], int] | None:
        """``(node, sibling list, index)`` for an item or folder id, if present."""

        def visit(children: list[dict]) -> tuple[dict, list[dict], int] | None:
            for index, node in enumerate(children):
                if node["id"] == node_id:
                    return node, children, index
                if node["kind"] == "folder":
                    found = visit(node["children"])
                    if found is not None:
                        return found
            return None

        if not node_id:
            return None
        return visit(self._root)

    def _folder(self, folder_id: str) -> dict | None:
        found = self._find(folder_id) if folder_id else None
        if found is not None and found[0]["kind"] == "folder":
            return found[0]
        return None

    def _children_of(self, parent_id: str) -> list[dict] | None:
        if not parent_id:
            return self._root
        folder = self._folder(parent_id)
        return folder["children"] if folder is not None else None

    def contains(self, node_id: str) -> bool:
        return self._find(node_id) is not None

    def is_folder(self, node_id: str) -> bool:
        return self._folder(node_id) is not None

    def folder_name(self, folder_id: str) -> str:
        folder = self._folder(folder_id)
        return folder["name"] if folder is not None else ""

    def parent_of(self, node_id: str) -> str | None:
        """The folder directly holding ``node_id`` (``ROOT_ID`` at top level)."""

        def visit(children: list[dict], parent: str) -> str | None:
            for node in children:
                if node["id"] == node_id:
                    return parent
                if node["kind"] == "folder":
                    found = visit(node["children"], node["id"])
                    if found is not None:
                        return found
            return None

        return visit(self._root, ROOT_ID)

    def index_in_parent(self, node_id: str) -> int:
        found = self._find(node_id)
        return found[2] if found is not None else -1

    def _is_descendant(self, ancestor_id: str, node_id: str) -> bool:
        folder = self._folder(ancestor_id)
        if folder is None:
            return False
        stack = list(folder["children"])
        while stack:
            node = stack.pop()
            if node["id"] == node_id:
                return True
            if node["kind"] == "folder":
                stack.extend(node["children"])
        return False

    def descendant_item_ids(self, folder_id: str) -> list[str]:
        folder = self._folder(folder_id)
        if folder is None:
            return []
        out: list[str] = []
        stack = list(reversed(folder["children"]))
        while stack:
            node = stack.pop()
            if node["kind"] == "item":
                out.append(node["id"])
            else:
                stack.extend(reversed(node["children"]))
        return out

    def all_item_ids(self) -> list[str]:
        out: list[str] = []

        def visit(children: list[dict]) -> None:
            for node in children:
                if node["kind"] == "item":
                    out.append(node["id"])
                else:
                    visit(node["children"])

        visit(self._root)
        return out

    def folder_ids(self) -> list[str]:
        out: list[str] = []

        def visit(children: list[dict]) -> None:
            for node in children:
                if node["kind"] == "folder":
                    out.append(node["id"])
                    visit(node["children"])

        visit(self._root)
        return out

    def depth_of(self, node_id: str) -> int:
        def visit(children: list[dict], depth: int) -> int:
            for node in children:
                if node["id"] == node_id:
                    return depth
                if node["kind"] == "folder":
                    found = visit(node["children"], depth + 1)
                    if found >= 0:
                        return found
            return -1

        return visit(self._root, 0)

    # --- flattening for views ----------------------------------------------

    def flatten(self, *, include_collapsed: bool = False) -> list[FolderRow]:
        """Display rows in tree order.

        Items under a collapsed folder are skipped unless
        ``include_collapsed`` is set (they still carry ``under_collapsed`` so
        a filtered view can resurrect exactly the matches).
        """
        rows: list[FolderRow] = []

        def item_count(node: dict) -> int:
            if node["kind"] == "item":
                return 1
            return sum(item_count(child) for child in node["children"])

        def visit(children: list[dict], parent: str, depth: int, under: bool) -> None:
            for node in children:
                if node["kind"] == "folder":
                    rows.append(FolderRow(
                        kind="folder", node_id=node["id"], parent_id=parent,
                        depth=depth, name=node["name"], collapsed=node["collapsed"],
                        child_count=len(node["children"]),
                        item_count=item_count(node), under_collapsed=under,
                    ))
                    visit(node["children"], node["id"], depth + 1,
                          under or node["collapsed"])
                elif include_collapsed or not under:
                    rows.append(FolderRow(
                        kind="item", node_id=node["id"], parent_id=parent,
                        depth=depth, under_collapsed=under,
                    ))

        visit(self._root, ROOT_ID, 0, False)
        return rows

    def visible_item_ids(self) -> list[str]:
        return [row.node_id for row in self.flatten() if row.kind == "item"]

    # --- folder operations ---------------------------------------------------

    def create_folder(
        self, name: str, *, parent_id: str = ROOT_ID, index: int | None = None
    ) -> str:
        """Create a folder and return its id (``""`` when the parent is invalid)."""
        children = self._children_of(parent_id)
        if children is None or self.depth_of(parent_id) >= MAX_DEPTH:
            return ""
        folder_id = self._new_folder_id({row for row in self.folder_ids()})
        node = {
            "kind": "folder",
            "id": folder_id,
            "name": str(name or "").strip()[:MAX_NAME_LENGTH] or "Folder",
            "collapsed": False,
            "children": [],
        }
        if index is None:
            children.append(node)
        else:
            children.insert(max(0, min(int(index), len(children))), node)
        return folder_id

    def rename_folder(self, folder_id: str, name: str) -> bool:
        folder = self._folder(folder_id)
        clean = str(name or "").strip()[:MAX_NAME_LENGTH]
        if folder is None or not clean:
            return False
        folder["name"] = clean
        return True

    def set_collapsed(self, folder_id: str, collapsed: bool) -> bool:
        folder = self._folder(folder_id)
        if folder is None:
            return False
        folder["collapsed"] = bool(collapsed)
        return True

    def toggle_collapsed(self, folder_id: str) -> bool:
        """Flip a folder's collapsed state; return the new state (False if unknown)."""
        folder = self._folder(folder_id)
        if folder is None:
            return False
        folder["collapsed"] = not folder["collapsed"]
        return folder["collapsed"]

    def delete_folder(self, folder_id: str) -> bool:
        """Ungroup a folder: its children take its place in the parent, in order.

        Nothing is deleted with the folder — this is the non-destructive
        "remove grouping" a file manager offers.
        """
        found = self._find(folder_id)
        if found is None or found[0]["kind"] != "folder":
            return False
        node, siblings, index = found
        siblings[index:index + 1] = node["children"]
        return True

    # --- moving (drag & drop) --------------------------------------------------

    def _detach(self, node_id: str) -> dict | None:
        found = self._find(node_id)
        if found is None:
            return None
        node, siblings, index = found
        del siblings[index]
        return node

    def move(
        self, node_id: str, *, parent_id: str = ROOT_ID, index: int | None = None
    ) -> bool:
        """Move an item/folder to ``index`` in ``parent_id`` (final position).

        ``index=None`` appends.  Returns False for unknown nodes, unknown
        target folders, and moves that would nest a folder inside itself.
        """
        found = self._find(node_id)
        if found is None:
            return False
        node = found[0]
        if node["kind"] == "folder" and (
            node_id == parent_id or self._is_descendant(node_id, parent_id)
        ):
            return False
        target = self._children_of(parent_id)
        if target is None:
            return False
        if self.depth_of(parent_id) + (1 if node["kind"] == "folder" else 0) > MAX_DEPTH:
            return False
        self._detach(node_id)
        # Re-resolve the target list: detaching may have rebuilt it in place
        # (same list objects are mutated, so `target` stays valid, but a
        # folder moved within its own parent keeps the same identity too).
        target = self._children_of(parent_id)
        if target is None:  # pragma: no cover - guarded above
            return False
        if index is None:
            target.append(node)
        else:
            target.insert(max(0, min(int(index), len(target))), node)
        return True

    def move_into(self, node_id: str, parent_id: str = ROOT_ID) -> bool:
        """Append ``node_id`` at the end of folder ``parent_id`` (root if ``""``)."""
        return self.move(node_id, parent_id=parent_id, index=None)

    def move_before(self, node_id: str, target_id: str, *, after: bool = False) -> bool:
        """Place ``node_id`` immediately before/after sibling ``target_id``.

        This is what a drop between two rows (or tiles) maps to; the dragged
        node lands in the target's folder.
        """
        if node_id == target_id:
            return False
        found = self._find(node_id)
        target_found = self._find(target_id)
        if found is None or target_found is None:
            return False
        node = found[0]
        parent_id = self.parent_of(target_id) or ROOT_ID
        if node["kind"] == "folder" and (
            node_id == parent_id or self._is_descendant(node_id, parent_id)
        ):
            return False
        self._detach(node_id)
        siblings = self._children_of(parent_id)
        if siblings is None:  # pragma: no cover - guarded above
            return False
        for position, sibling in enumerate(siblings):
            if sibling["id"] == target_id:
                siblings.insert(position + (1 if after else 0), node)
                return True
        return False  # pragma: no cover - target was found above

    def __eq__(self, other: object) -> bool:
        if isinstance(other, FolderTree):
            return self._root == other._root
        if isinstance(other, dict):
            return self.to_dict() == FolderTree.from_dict(other).to_dict()
        return NotImplemented

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"FolderTree({self.to_dict()!r})"


__all__ = ["FORMAT_VERSION", "MAX_DEPTH", "ROOT_ID", "FolderRow", "FolderTree"]
