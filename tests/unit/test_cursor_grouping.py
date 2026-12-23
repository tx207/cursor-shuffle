"""Cursor alias grouping: Linux packs must not flood the preview with aliases."""

from __future__ import annotations

import os

from cursor_shuffle.cursors.xcursor import group_cursor_files


def _symlink(target, link):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):  # pragma: no cover - platform w/o links
        link.write_bytes(target.read_bytes() if hasattr(target, "read_bytes") else b"")


def test_alias_names_collapse_to_one_group_per_role(tmp_path):
    cursors = tmp_path / "cursors"
    cursors.mkdir()
    (cursors / "left_ptr").write_bytes(b"default-image")
    for alias in ("default", "arrow", "X_cursor", "a2a266d0498c3104214a47bd64ab0fc8"):
        _symlink("left_ptr", cursors / alias)
    (cursors / "hand2").write_bytes(b"pointer-image")
    _symlink("hand2", cursors / "hand1")
    _symlink("hand2", cursors / "9d800788f1b08800ae810202386a0822")
    (cursors / "watch").write_bytes(b"wait-image")
    _symlink("watch", cursors / "busy")

    files = {p.name: p for p in cursors.iterdir()}
    groups = group_cursor_files(files)
    reps = [g.representative for g in groups]
    assert reps == ["left_ptr", "watch", "hand2"]  # canonical role order
    by_rep = {g.representative: g for g in groups}
    assert set(by_rep["left_ptr"].members) == {
        "left_ptr", "default", "arrow", "X_cursor",
        "a2a266d0498c3104214a47bd64ab0fc8",
    }
    assert by_rep["left_ptr"].role == "default"
    assert by_rep["hand2"].role == "pointer"
    assert set(by_rep["hand2"].members) == {
        "hand2", "hand1", "9d800788f1b08800ae810202386a0822",
    }


def test_same_artwork_for_different_roles_stays_separate(tmp_path):
    cursors = tmp_path / "cursors"
    cursors.mkdir()
    # Same bytes, different files, different roles: both tiles must survive.
    (cursors / "left_ptr").write_bytes(b"same-art")
    (cursors / "hand2").write_bytes(b"same-art")
    groups = group_cursor_files({p.name: p for p in cursors.iterdir()})
    assert [g.role for g in groups] == ["default", "pointer"]


def test_unroled_symlink_alias_merges_with_its_target(tmp_path):
    cursors = tmp_path / "cursors"
    cursors.mkdir()
    (cursors / "cursor-00").write_bytes(b"x")
    _symlink("cursor-00", cursors / "left_ptr")
    _symlink("cursor-00", cursors / "arrow")
    groups = group_cursor_files({p.name: p for p in cursors.iterdir()})
    assert len(groups) == 1
    assert groups[0].representative == "left_ptr"
    assert groups[0].role == "default"
    assert set(groups[0].members) == {"cursor-00", "left_ptr", "arrow"}
