"""The engines must be usable without the Cursor Shuffle app package.

Another application should be able to import ``cursor_engines`` and run the
folder tree, both converters and the JSON service in a process where
``cursor_shuffle`` (and Qt) cannot be imported at all — no waking the app.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_SCRIPT = r'''
import sys
# Block the app package and Qt before touching the engines, like a host
# application that simply does not have them.
sys.modules["cursor_shuffle"] = None
sys.modules["PySide6"] = None

import struct
import zipfile
from pathlib import Path

work = Path(sys.argv[1])

def xcursor_bytes(pixel):
    chunk = struct.pack("<9I", 36, 0xFFFD0002, 32, 1, 2, 2, 0, 0, 0) + pixel * 4
    toc = struct.pack("<III", 0xFFFD0002, 32, 28)
    return struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1) + toc + chunk

def cur_bytes(bgra):
    xor = bgra * 4
    mask = bytes(4 * 2)
    payload = struct.pack("<IiiHHIIiiII", 40, 2, 4, 1, 32, 0, len(xor) + len(mask), 0, 0, 0, 0) + xor + mask
    entry = struct.pack("<BBBBHHII", 2, 2, 0, 0, 0, 0, len(payload), 22)
    return struct.pack("<HHH", 0, 2, 1) + entry + payload

# --- folder tree ------------------------------------------------------------
from cursor_engines.folder_tree import FolderTree

tree = FolderTree.from_dict({"version": 1, "children": [{"kind": "item", "id": "pack-a"}]})
favs = tree.create_folder("Favourites")
assert favs and tree.move_into("pack-a", favs)
assert tree.contains("pack-a") and tree.folder_name(favs) == "Favourites"
assert [row.node_id for row in tree.flatten()] == [favs, "pack-a"]
assert FolderTree.from_dict(tree.to_dict()).to_dict() == tree.to_dict()

# --- Xcursor -> Windows ------------------------------------------------------
theme = work / "Demo"
(theme / "cursors").mkdir(parents=True)
(theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n", encoding="utf-8")
(theme / "cursors" / "left_ptr").write_bytes(xcursor_bytes(bytes((0, 0, 255, 255))))

from cursor_engines.xcursor_to_windows import convert_xcursor_theme_to_windows

result = convert_xcursor_theme_to_windows(theme, work / "win-out")
assert (result.theme_path / "cursors" / "Arrow.cur").is_file()
assert (result.theme_path / "install.inf").is_file()

# --- Windows pack (zip) -> Xcursor, via the engine's own safe extractor -----
from cursor_engines.windows_pack import build_windows_theme, validate_windows_cursor_bytes

pack_zip = work / "pack.zip"
with zipfile.ZipFile(pack_zip, "w") as archive:
    archive.writestr("Arrow.cur", cur_bytes(bytes((255, 0, 0, 255))))
    archive.writestr("Wait.ani", cur_bytes(bytes((0, 255, 0, 255))))
assert validate_windows_cursor_bytes(cur_bytes(bytes((1, 2, 3, 4))))
assert not validate_windows_cursor_bytes(b"junk")

imported = build_windows_theme(pack_zip, work / "x-out", native=False)
assert (imported.theme_path / "cursors" / "left_ptr").is_file()

# --- JSON service dispatch ----------------------------------------------------
from cursor_engines.service import EngineContext, handle_engine_request

reply = handle_engine_request(
    {"id": 3, "action": "folder.reconcile",
     "params": {"data": tree.to_dict(), "item_ids": ["pack-a"]}},
    EngineContext(mode="headless", version="9.9.9"),
)
# Folder actions are served by the engine itself, against any store the host
# hands in (here a plain dict); without a store they are refused.
from cursor_engines.pack_folders import MappingStore

settings: dict = {}
def call(action, params, context):
    return handle_engine_request({"id": 4, "action": action, "params": params}, context)

ctx = EngineContext(mode="headless", version="9.9.9",
                    folder_store=MappingStore(settings, "pack_folders"))
assert reply["ok"] is True, reply
stored = call("pack_folders.set", {"tree": {"version": 1, "children": [
    {"kind": "item", "id": "pack-a"}, {"kind": "item", "id": "pack-b"}]}}, ctx)
assert stored["ok"] is True, stored
created = call("pack_folders.create", {"name": "Favs", "with_item": "pack-a"}, ctx)
assert created["ok"] and created["result"]["folder_id"], created
folder = created["result"]["folder_id"]
toggled = call("pack_folders.toggle", {"id": folder}, ctx)
assert toggled["ok"] and toggled["result"]["collapsed"] is True, toggled  # open -> closed
moved = call("pack_folders.move", {"id": "pack-b", "mode": "into", "target": folder}, ctx)
assert moved["ok"] is True and moved["result"]["moved"] is True, moved
folder_node = next(c for c in settings["pack_folders"]["children"] if c.get("id") == folder)
assert [c["id"] for c in folder_node["children"]] == ["pack-a", "pack-b"], folder_node
bad = call("pack_folders.move", {"id": "pack-a", "mode": "sideways", "target": folder}, ctx)
assert bad["ok"] is False and bad["error"]["code"] == "invalid_params", bad
no_store = call("pack_folders.get", {}, EngineContext(mode="headless", version="9.9.9"))
assert no_store["ok"] is False and no_store["error"]["code"] == "no_pack_library", no_store
ping = handle_engine_request({"action": "ping"}, EngineContext(mode="headless", version="9.9.9"))
assert ping["result"]["version"] == "9.9.9" and ping["result"]["mode"] == "headless"

leaked = sorted(m for m, mod in sys.modules.items()
                if mod is not None
                and (m == "cursor_shuffle" or m.startswith(("cursor_shuffle.", "PySide6"))))
assert not leaked, leaked
print("INDEPENDENT-OK")
'''


def test_engines_run_without_app_or_qt(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT, str(tmp_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "INDEPENDENT-OK" in proc.stdout
