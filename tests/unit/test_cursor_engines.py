"""The importable engines gathered in ``cursor_engines/`` (Qt-free)."""

from __future__ import annotations

import struct
from pathlib import Path

from cursor_engines import FolderTree
from cursor_engines.folder_tree import ROOT_ID
from cursor_engines.windows_to_xcursor import convert_windows_pack_to_xcursor
from cursor_engines.xcursor_to_windows import convert_xcursor_theme_to_windows
from cursor_shuffle.cursors.wincursor import decode_ani, decode_cur, read_xcursor
from cursor_shuffle.cursors.windows_cursor import parse_install_inf


def _xcursor_bytes(frames) -> bytes:
    """frames: [(delay_ms, [(w, h, xhot, yhot, bgra_pixel), ...]), ...]"""
    chunks = []
    for delay, images in frames:
        for width, height, xhot, yhot, pixel in images:
            chunks.append(struct.pack(
                "<9I", 36, 0xFFFD0002, 32, 1, width, height, xhot, yhot, delay,
            ) + pixel * (width * height))
    offset = 16 + 12 * len(chunks)
    toc = b""
    for chunk in chunks:
        toc += struct.pack("<III", 0xFFFD0002, 32, offset)
        offset += len(chunk)
    return struct.pack("<4sIII", b"Xcur", 16, 0x10000, len(chunks)) + toc + b"".join(chunks)


def _dib(width: int, height: int, bgra: bytes) -> bytes:
    xor = bgra * (width * height)
    mask = bytes(((width + 31) // 32) * 4 * height)
    header = struct.pack(
        "<IiiHHIIiiII", 40, width, height * 2, 1, 32, 0, len(xor) + len(mask), 0, 0, 0, 0
    )
    return header + xor + mask


def _cur_bytes(width: int, height: int, xhot: int, yhot: int, bgra: bytes) -> bytes:
    payload = _dib(width, height, bgra)
    entry = struct.pack("<BBBBHHII", width, height, 0, 0, xhot, yhot, len(payload), 22)
    return struct.pack("<HHH", 0, 2, 1) + entry + payload


def test_folder_tree_engine_import_surface() -> None:
    tree = FolderTree()
    tree.reconcile(["pack-a", "pack-b"])
    folder_id = tree.create_folder("Favorites")
    assert tree.move_into("pack-b", folder_id)
    tree.set_collapsed(folder_id, True)
    rows = tree.flatten(include_collapsed=True)
    assert [(row.kind, row.node_id, row.parent_id) for row in rows] == [
        ("item", "pack-a", ROOT_ID),
        ("folder", folder_id, ROOT_ID),
        ("item", "pack-b", folder_id),
    ]
    assert rows[1].collapsed and rows[2].under_collapsed
    restored = FolderTree.from_dict(tree.to_dict())
    assert restored.to_dict() == tree.to_dict()


def test_windows_pack_to_xcursor_engine(tmp_path: Path) -> None:
    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "Arrow.cur").write_bytes(_cur_bytes(2, 2, 1, 0, bytes((0, 0, 255, 255))))
    (pack / "Hand.cur").write_bytes(_cur_bytes(2, 2, 0, 1, bytes((0, 255, 0, 255))))

    result = convert_windows_pack_to_xcursor(pack, tmp_path / "themes")

    assert {"default", "pointer"} <= set(result.roles_found)
    left_ptr = result.theme_path / "cursors" / "left_ptr"
    assert left_ptr.read_bytes()[:4] == b"Xcur"
    image = read_xcursor(left_ptr.read_bytes()).frames[0].images[0]
    assert (image.width, image.height, image.xhot, image.yhot) == (2, 2, 1, 0)


def test_xcursor_theme_to_windows_engine_round_trip(tmp_path: Path) -> None:
    theme = tmp_path / "Demo"
    (theme / "cursors").mkdir(parents=True)
    (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
    (theme / "cursors" / "left_ptr").write_bytes(_xcursor_bytes([
        (0, [(2, 2, 1, 1, bytes((0, 0, 255, 255)))]),
    ]))
    (theme / "cursors" / "hand2").write_bytes(_xcursor_bytes([
        (0, [(2, 2, 0, 0, bytes((0, 255, 0, 255)))]),
    ]))
    (theme / "cursors" / "watch").write_bytes(_xcursor_bytes([
        (100, [(2, 2, 0, 0, bytes((255, 0, 0, 255)))]),
        (200, [(2, 2, 0, 0, bytes((0, 255, 255, 255)))]),
    ]))

    result = convert_xcursor_theme_to_windows(theme, tmp_path / "installed")

    assert result.roles_found[:1] == ["default"]
    assert {"default", "pointer", "wait"} <= set(result.roles_found)
    assert result.warnings  # the other roles were filled from the fallback
    arrow = decode_cur((result.theme_path / "cursors" / "Arrow.cur").read_bytes())
    image = arrow.frames[0].images[0]
    assert (image.width, image.height, image.xhot, image.yhot) == (2, 2, 1, 1)
    assert image.rgba[:4] == bytes((255, 0, 0, 255))
    wait = decode_ani((result.theme_path / "cursors" / "Wait.ani").read_bytes())
    assert [frame.delay_ms for frame in wait.frames] == [100, 200]
    assert wait.frames[1].images[0].rgba[:4] == bytes((255, 255, 0, 255))
    assert "Platform=Windows" in (result.theme_path / "index.theme").read_text(encoding="utf-8")

    _name, roles = parse_install_inf(result.theme_path / "install.inf")
    assert roles["default"] == "cursors\\Arrow.cur"
    assert roles["pointer"] == "cursors\\Hand.cur"
    assert roles["wait"] == "cursors\\Wait.ani"

    # The installed layout round-trips back to Xcursor with the other engine.
    back = convert_windows_pack_to_xcursor(result.theme_path, tmp_path / "back")
    for name in ("left_ptr", "hand2", "watch"):
        assert (back.theme_path / "cursors" / name).read_bytes()[:4] == b"Xcur"
    reborn = read_xcursor((back.theme_path / "cursors" / "watch").read_bytes())
    assert [frame.delay_ms for frame in reborn.frames] == [100, 200]
