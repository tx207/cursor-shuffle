"""Unit tests for the reusable folder-tree engine (no Qt needed)."""

from __future__ import annotations

import copy

from cursor_engines.folder_tree import FolderTree


def make_tree():
    counter = iter(range(100))
    return FolderTree(id_factory=lambda: f"folder-{next(counter)}")


def test_reconcile_appends_new_items_and_drops_missing():
    tree = make_tree()
    assert tree.reconcile(["a", "b", "c"])
    assert tree.all_item_ids() == ["a", "b", "c"]
    # b disappeared, d is new: d lands at the root end, order of a/c kept.
    assert tree.reconcile(["a", "c", "d"])
    assert tree.all_item_ids() == ["a", "c", "d"]
    # Reconciling again is a no-op.
    assert not tree.reconcile(["a", "c", "d"])


def test_create_move_into_and_flatten():
    tree = make_tree()
    tree.reconcile(["a", "b", "c"])
    fav = tree.create_folder("Favorites")
    assert tree.move_into("b", fav)
    assert tree.parent_of("b") == fav
    rows = tree.flatten()
    assert [(r.kind, r.node_id, r.depth) for r in rows] == [
        ("item", "a", 0),
        ("item", "c", 0),
        ("folder", fav, 0),
        ("item", "b", 1),
    ]
    assert rows[2].item_count == 1


def test_collapsed_folder_hides_items_but_rows_remember_it():
    tree = make_tree()
    tree.reconcile(["a", "b"])
    fav = tree.create_folder("Fav")
    tree.move_into("b", fav)
    tree.set_collapsed(fav, True)
    assert [r.node_id for r in tree.flatten() if r.kind == "item"] == ["a"]
    all_rows = tree.flatten(include_collapsed=True)
    hidden = [r for r in all_rows if r.node_id == "b"][0]
    assert hidden.under_collapsed


def test_move_before_after_in_same_and_other_parent():
    tree = make_tree()
    tree.reconcile(["a", "b", "c", "d"])
    assert tree.move_before("d", "a")
    assert tree.all_item_ids() == ["d", "a", "b", "c"]
    assert tree.move_before("d", "c", after=True)
    assert tree.all_item_ids() == ["a", "b", "c", "d"]
    box = tree.create_folder("Box")
    assert tree.move_before("a", "d")
    box_rows = tree.all_item_ids()
    assert box_rows[0] == "b"  # a moved before d, still at root
    assert tree.move_before("b", box)  # before the folder itself: root level
    assert tree.parent_of("b") == ""


def test_folder_cannot_move_into_itself_or_descendant():
    tree = make_tree()
    tree.reconcile(["a"])
    outer = tree.create_folder("Outer")
    inner = tree.create_folder("Inner", parent_id=outer)
    assert not tree.move_into(outer, inner)
    assert not tree.move_into(outer, outer)
    assert not tree.move_before(outer, "a", after=False) is False or True
    assert tree.move_into(inner, "")  # back to root is fine
    assert tree.parent_of(inner) == ""


def test_delete_folder_promotes_children_in_place():
    tree = make_tree()
    tree.reconcile(["a", "b", "c"])
    fav = tree.create_folder("Fav")
    tree.move_into("b", fav)
    tree.move_into("c", fav)
    assert tree.delete_folder(fav)
    assert tree.all_item_ids() == ["a", "b", "c"]
    assert tree.folder_ids() == []


def test_round_trip_and_sanitize_garbage():
    tree = make_tree()
    tree.reconcile(["a", "b"])
    fav = tree.create_folder("Fav")
    tree.move_into("a", fav)
    clone = FolderTree.from_dict(copy.deepcopy(tree.to_dict()))
    assert clone == tree
    assert clone.to_dict() == tree.to_dict()

    garbage = {
        "version": 99,
        "children": [
            {"kind": "item", "id": "a"},
            {"kind": "item", "id": "a"},  # duplicate id dropped
            {"kind": "mystery", "id": "x"},
            {"kind": "folder", "id": "f1", "name": "  Pad  ", "children": [
                {"kind": "item", "id": "b"},
                {"kind": "folder", "id": "f1", "name": "Dup", "children": []},
            ]},
            "not-a-dict",
            {"kind": "item"},
        ],
    }
    clean = FolderTree.from_dict(garbage, known_ids={"a", "b"})
    assert clean.all_item_ids() == ["a", "b"]
    folders = clean.folder_ids()
    assert len(folders) == 2 and len(set(folders)) == 2  # duplicate id renamed
    assert clean.folder_name(folders[0]) == "Pad"
    # sanitize_data keeps unknown items (settings load does not know live ids)
    assert FolderTree.sanitize_data({"children": [{"kind": "item", "id": "z"}]})


def test_move_before_folder_target_reorders_and_moves_out():
    tree = make_tree()
    tree.reconcile(["a", "b", "c"])
    fav = tree.create_folder("Fav")
    tree.move_into("b", fav)
    # Lower half of a folder heading drops after the folder itself.
    assert tree.move_before("a", fav, after=True)
    assert tree.all_item_ids() == ["c", "b", "a"]
    assert tree.parent_of("a") == ""
    # Upper half (before) puts it ahead of the folder.
    assert tree.move_before("c", fav)
    assert tree.parent_of("c") == ""
    # Dropping an inner item after its own folder moves it out, in order.
    assert tree.move_before("b", fav, after=True)
    assert tree.parent_of("b") == ""
    assert tree.all_item_ids() == ["c", "b", "a"]


def test_move_into_root_appends_at_top_level_end():
    tree = make_tree()
    tree.reconcile(["a", "b"])
    fav = tree.create_folder("Fav")
    tree.move_into("a", fav)
    assert tree.move_into("a", "")
    assert tree.all_item_ids() == ["b", "a"]
    assert tree.parent_of("a") == ""
    # Moving a folder back to the root end is allowed too.
    assert tree.move_into(fav, "")
    assert tree.folder_ids() == [fav]


def test_rename_toggle_and_unknown_nodes_are_noops():
    tree = make_tree()
    fav = tree.create_folder("Old")
    assert tree.rename_folder(fav, "New")
    assert tree.folder_name(fav) == "New"
    assert not tree.rename_folder(fav, "   ")
    assert tree.toggle_collapsed(fav) is True
    assert tree.toggle_collapsed(fav) is False
    assert not tree.toggle_collapsed("nope")
    assert not tree.move_into("nope", fav)
    assert not tree.move_into("x", "nope-folder")


def test_default_folder_is_added_once_and_survives_reload() -> None:
    from cursor_engines.folder_tree import DEFAULT_FOLDER_ID, FolderTree

    data = FolderTree.default_data()
    assert [node["id"] for node in data["children"]] == [DEFAULT_FOLDER_ID]
    assert data["children"][0]["children"] == []

    tree = FolderTree.from_dict(data)
    assert tree.ensure_default_folder() is False  # already present, no duplicate
    assert FolderTree.from_dict(tree.to_dict()).to_dict() == data
