"""Import Windows ``.cur``/``.ani`` packs on Linux and Windows.

Windows installs the original files directly into the shared theme layout;
no converter, symlink privilege or administrator rights are required.  Linux
uses the built-in converter to produce standard Xcursor files.
Both paths validate inputs, map the 15 canonical roles and install
atomically under ``index.theme`` + ``cursors/``.
"""

from __future__ import annotations

import csv
import functools
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from cursor_engines.archive import decode_unmarked, extract_archive_safely

__all__ = [
    "CANONICAL_ROLES",
    "SYMLINK_ALIASES",
    "XCURSOR_ROLE_NAMES",
    "WindowsImportCancelled",
    "WindowsImportResult",
    "build_windows_theme",
    "set_translator",
    "install_theme",
    "looks_like_windows_pack",
    "map_windows_filename",
    "parse_install_inf",
    "theme_dirname",
    "usable_themes",
    "validate_windows_cursor_bytes",
]

def validate_windows_cursor_bytes(data: bytes) -> bool:
    """Structural CUR/ANI validation (container bounds, image offsets).

    This is the engine's own byte-level check, kept in step with the app's
    preview decoder.  It needs no Qt and no app package, so pack import
    validation works headless.
    """
    if len(data) > MAX_CURSOR_FILE_SIZE:
        return False
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"ACON":
        riff_end = min(8 + _engine_u32(data, 4), len(data))
        if riff_end < 12:
            return False

        def valid_chunks(start: int, end: int) -> tuple[bool, int]:
            position = start
            icons = 0
            while position + 8 <= end:
                size = _engine_chunk_size(data, position, end)
                payload_start = position + 8
                payload_end = payload_start + size
                if payload_end > end:
                    return False, icons
                chunk_id = data[position:position + 4]
                if chunk_id == b"icon":
                    icons += 1
                    if not _valid_cur_directory(data[payload_start:payload_end]):
                        return False, icons
                elif chunk_id == b"LIST" and size >= 4 and data[payload_start:payload_start + 4] == b"fram":
                    valid, nested = valid_chunks(payload_start + 4, payload_end)
                    if not valid:
                        return False, icons
                    icons += nested
                position = payload_end + (size & 1)
            return position in (end, end + 1), icons  # The last padding byte may be missing.

        valid, icon_count = valid_chunks(12, riff_end)
        return valid and icon_count > 0
    return _valid_cur_directory(data)


def _engine_u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _engine_chunk_size(data: bytes, position: int, end: int) -> int:
    size = _engine_u32(data, position + 4)
    return min(size, end - position - 8) if data[position:position + 4] == b"LIST" else size


def _valid_cur_directory(data: bytes) -> bool:
    if len(data) < 22:
        return False
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind not in (1, 2) or not 0 < count <= 256 or 6 + count * 16 > len(data):
        return False
    for index in range(count):
        offset = 6 + index * 16
        size, image_offset = struct.unpack_from("<II", data, offset + 8)
        if size < 4 or image_offset < 6 + count * 16 or image_offset + size > len(data):
            return False
        payload = data[image_offset:image_offset + size]
        if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            if len(payload) < 40 or _engine_u32(payload, 0) < 40 or _engine_u32(payload, 0) > len(payload):
                return False
    return True


# Canonical Xcursor roles, in the order used by the classic 15-role schemes.
# The engine owns this table so it can be imported without the app package;
# the app's settings layer imports it back from here.
CANONICAL_ROLES: tuple[str, ...] = (
    "default",
    "help",
    "progress",
    "wait",
    "crosshair",
    "text",
    "pencil",
    "not-allowed",
    "size_ver",
    "size_hor",
    "size_fdiag",
    "size_bdiag",
    "fleur",
    "up-arrow",
    "pointer",
)

# User-facing messages, English by default.  A host application may register a
# translator with the same ``(key, **kwargs) -> str`` shape the app uses, to
# keep its own localization; see :func:`set_translator`.
_MESSAGES = {
    "win_pack_no_cursors": "No .cur/.ani files found in pack",
    "err_win_no_cursor_files": "This theme has no Windows cursor files (.cur/.ani): {name}",
    "err_no_xcursor_theme": "No cursor theme found. A pack needs .cur/.ani files (in a ZIP or folder), or an index.theme beside a cursors/ folder.",
    "import_source_missing": "Source not found: {path}",
    "win_import_bad_source": "Invalid import source",
    "win_inf_unsafe_path": "Unsafe path in {name}",
    "win_import_unmapped": "Could not map any cursor files to roles",
    "win_import_reading": "Reading Windows cursor pack…",
    "win_import_converting": "Converting {name} → {role}…",
    "win_import_making_index": "Creating index.theme…",
    "win_import_installing": "Installing theme…",
    "win_import_done": "Imported: {name}",
    "win_import_comment": "Imported from Windows cursor pack",
    "win_import_invalid_file": "Invalid or unsupported cursor file: {name}",
    "win_import_missing_role": "Role '{role}' missing, falling back to '{fallback}'",
}

_translator: Callable[..., str] | None = None


def set_translator(translator: Callable[..., str] | None) -> None:
    """Register a ``(key, **kwargs) -> str`` message translator (app hook)."""
    global _translator
    _translator = translator


def tr(key: str, **kwargs: Any) -> str:
    """Translate ``key`` through the registered translator, else English."""
    if _translator is not None:
        return _translator(key, **kwargs)
    template = _MESSAGES.get(key, key)
    try:
        return template.format(**kwargs)
    except KeyError:
        return template


MAX_CURSOR_FILE_SIZE = 64 * 1024 * 1024


class WindowsImportCancelled(Exception):
    """Raised via the progress callback when the user cancels an import."""


@dataclass
class WindowsImportResult:
    theme_id: str
    theme_path: Path
    display_name: str
    roles_found: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    converted_files: int = 0
    copied_files: int = 0
    # Cursor schemes the pack also holds, which this import left out.
    other_schemes: int = 0


# Internal application role -> (canonical Xcursor filename, compatibility names).
# Keep this as the single source for conversion, discovery and mixed themes.
_XCURSOR_ROLE_DEFINITIONS: dict[str, tuple[str, str]] = {
    "default": ("left_ptr", (
        "arrow alias copy context-menu dnd-copy dnd-link dotbox dot_box_mask icon target "
        "zoom-in zoom-out pirate color-picker down-arrow left-arrow right-arrow draft_large "
        "draft_small draped_box ll_angle lr_angle ul_angle ur_angle top_left_arrow "
        "top_tee bottom_tee left_tee right_tee sb_down_arrow sb_left_arrow sb_right_arrow "
        "wayland-cursor x-cursor X_cursor 1081e37283d90000800003c07f3ef6bf "
        "3085a0e285430894940527032f8b26df 6407b0e94181790501fd1e167b474872 "
        "640fb0e74195791501fd1ed57b41487f a2a266d0498c3104214a47bd64ab0fc8 "
        "b66166c04f8c3109214a4fbd64a50fc8"
    )),
    "help": ("question_arrow", "whats_this left_ptr_help 5c6cd98b3f3ebcb1f9c7f1c204630408 d9ce0ab605698f320427677b458ad60b"),
    "progress": ("left_ptr_watch", "half-busy 00000000000000020006000e7e9ffc3f 08e8e1c95fe2fc01f976f1e063a24ccd 3ecb610c1bf2410f44200f48c40d3599"),
    "wait": ("watch", "busy"),
    "crosshair": ("crosshair", "cross plus cell tcross cross_reverse diamond_cross"),
    "text": ("xterm", "ibeam vertical-text"),
    "pencil": ("pencil", "draft"),
    "not-allowed": ("crossed_circle", "forbidden no-drop dnd-no-drop circle 03b6e0fcb3499374a867c041f52298f0"),
    "size_ver": ("sb_v_double_arrow", "top_side bottom_side ns-resize n-resize s-resize row-resize split_v v_double_arrow double_arrow size-ver 2870a09082c103050810ffdffffe0204 00008160000006810000408080010102"),
    "size_hor": ("sb_h_double_arrow", "left_side right_side ew-resize e-resize w-resize col-resize split_h h_double_arrow size-hor 028006030e0e7ebffc7f7070c0600140 14fef782d02440884392942c11205230"),
    "size_fdiag": ("size_fdiag", "top_left_corner bottom_right_corner nwse-resize nw-resize se-resize bd_double_arrow size-fdiag c7088f0f3e6c8088236ef8e1e3e70000"),
    "size_bdiag": ("size_bdiag", "top_right_corner bottom_left_corner nesw-resize ne-resize sw-resize fd_double_arrow size-bdiag fcf1c3c7cd4491d801f1e1c78f100000"),
    "fleur": ("fleur", "move size_all grabbing closedhand dnd-move dnd-none dnd-ask all-scroll fcf21c00b30f7e3f83fe0dfd12e71cff 4498f0e0c1937ffe01fd06f973665830 9081237383d90e509aa00f00170e968f"),
    "up-arrow": ("center_ptr", "sb_up_arrow up_arrow right_ptr"),
    "pointer": ("hand2", "hand pointing_hand hand1 link grab openhand 9d800788f1b08800ae810202386a0822 9d800788f1b08800ae810202380a0822 e29285e634086352946a0e7090d73106"),
    "pin": ("pin", ""),
    "person": ("person", ""),
}

# The app continues to use its stable internal role names, while imported
# themes use the canonical Xcursor names as their real files.
XCURSOR_ROLE_NAMES: dict[str, str] = {
    role: canonical for role, (canonical, _) in _XCURSOR_ROLE_DEFINITIONS.items()
}
SYMLINK_ALIASES: dict[str, list[str]] = {
    role: ([canonical] if canonical != role else [])
    + [name for name in extra.split() if name != role and name != canonical]
    for role, (canonical, extra) in _XCURSOR_ROLE_DEFINITIONS.items()
}

def _normalise_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


# Normalised Windows role / file-stem names -> stable application role.
_WINDOWS_ROLE_MAP: dict[str, str] = {
    # Packs made from a Linux theme keep its names, or those of CSS.
    **{_normalise_key(name): role for role, name in XCURSOR_ROLE_NAMES.items()},
    "nsresize": "size_ver",
    "ewresize": "size_hor",
    "nwseresize": "size_fdiag",
    "neswresize": "size_bdiag",
    "allscroll": "fleur",
    "arrow": "default",
    "normal": "default",
    "default": "default",
    "select": "default",
    "help": "help",
    "appstarting": "progress",
    "work": "progress",
    "working": "progress",
    "background": "progress",
    "progress": "progress",
    "wait": "wait",
    "busy": "wait",
    "loading": "wait",
    "crosshair": "crosshair",
    "cross": "crosshair",
    "precision": "crosshair",
    "ibeam": "text",
    "beam": "text",
    "text": "text",
    "nwpen": "pencil",
    "pen": "pencil",
    "handwriting": "pencil",
    "pencil": "pencil",
    "no": "not-allowed",
    "unavailable": "not-allowed",
    "unavailiable": "not-allowed",
    "notallowed": "not-allowed",
    "forbidden": "not-allowed",
    "ns": "size_ver",
    "sizens": "size_ver",
    "sizever": "size_ver",
    "vert": "size_ver",
    "vertical": "size_ver",
    "sizevertical": "size_ver",
    "ew": "size_hor",
    "we": "size_hor",
    "sizeew": "size_hor",
    "sizewe": "size_hor",
    "sizehor": "size_hor",
    "horz": "size_hor",
    "horizontal": "size_hor",
    "sizehorizontal": "size_hor",
    "nwse": "size_fdiag",
    "sizensw": "size_fdiag",
    "sizenwse": "size_fdiag",
    "sizefdiag": "size_fdiag",
    "dgn1": "size_fdiag",
    "diag1": "size_fdiag",
    "sizendiag": "size_fdiag",
    "nesw": "size_bdiag",
    "sizenesw": "size_bdiag",
    "sizebdiag": "size_bdiag",
    "dgn2": "size_bdiag",
    "diag2": "size_bdiag",
    "move": "fleur",
    "fleur": "fleur",
    "sizeall": "fleur",
    "uparrow": "up-arrow",
    "alternate": "up-arrow",
    "alt": "up-arrow",
    "up": "up-arrow",
    "hand": "pointer",
    "link": "pointer",
    "hyperlink": "pointer",
    "pointer": "pointer",
    "pin": "pin",
    "person": "person",
    # The remaining names Windows' own pointer list uses.
    "diagonalresize1": "size_fdiag",
    "diagonalresize2": "size_bdiag",
    "locationselect": "pin",
    "location": "pin",
    "loc": "pin",
    "personselect": "person",
}

# Ordered patterns for stems like "Arrow (Working)" or "Busy Animated Cursor".
# Checked only after exact normalised matches.
_PART_RULES: tuple[tuple[str, str], ...] = (
    # More specific names must precede generic words such as arrow or hand.
    ("appstarting", "progress"),
    ("working", "progress"),
    ("progress", "progress"),
    ("notallowed", "not-allowed"),
    ("una?vail", "not-allowed"),
    ("sizenwse", "size_fdiag"),
    ("sizenesw", "size_bdiag"),
    ("sizensw", "size_fdiag"),
    ("sizefdiag", "size_fdiag"),
    ("sizebdiag", "size_bdiag"),
    ("diag[a-z]*0?1", "size_fdiag"),
    ("dgn1", "size_fdiag"),
    ("diag[a-z]*0?2", "size_bdiag"),
    ("dgn2", "size_bdiag"),
    ("sizens", "size_ver"),
    ("sizever", "size_ver"),
    ("sizewe", "size_hor"),
    ("sizehor", "size_hor"),
    ("sizeall", "fleur"),
    ("uparrow", "up-arrow"),
    ("alternate", "up-arrow"),
    ("handwriting", "pencil"),
    ("crosshair", "crosshair"),
    ("precis", "crosshair"),
    ("cross", "crosshair"),
    ("ibeam", "text"),
    ("help", "help"),
    ("wait", "wait"),
    ("busy", "wait"),
    ("move", "fleur"),
    ("hand", "pointer"),
    ("pointer", "pointer"),
    ("link", "pointer"),
    ("pen", "pencil"),
    ("text", "text"),
    ("beam", "text"),
    ("vertical", "size_ver"),
    ("vert", "size_ver"),
    ("horizontal", "size_hor"),
    ("horz", "size_hor"),
    ("location", "pin"),
    ("person", "person"),
    ("arrow", "default"),
    ("normal", "default"),
)


@functools.lru_cache(maxsize=4096)  # a scan asks for the same names in every theme
def _match_windows_filename(filename: str) -> tuple[int, str] | None:
    """``(quality, role)`` for a file/role name; a lower quality is a surer match."""
    key = _normalise_key(Path(filename).stem)
    # Packs often number their files: "01-Normal", "09 Location Select".
    for quality, exact in enumerate((key, key.lstrip("0123456789"))):
        if exact in _WINDOWS_ROLE_MAP:
            return quality, _WINDOWS_ROLE_MAP[exact]
    # Strip common decorative verbs stuck to the real role name.
    for prefix in ("normal", "default", "the"):
        if key.startswith(prefix) and len(key) > len(prefix):
            rest = key[len(prefix):]
            if rest in _WINDOWS_ROLE_MAP:
                return 2, _WINDOWS_ROLE_MAP[rest]
    for pattern, role in _PART_RULES:
        if re.search(pattern, key):
            return 3, role
    # Too short to look for within words.
    direction = re.search(r"(?<![a-z])(ns|ew|nwse|nesw)(?![a-z])", Path(filename).stem.lower())
    return (3, _WINDOWS_ROLE_MAP[direction[1]]) if direction else None


def map_windows_filename(filename: str) -> str | None:
    """Map a Windows cursor file/role name to an internal application role."""
    match = _match_windows_filename(filename)
    return match[1] if match else None


# ---------------------------------------------------------------------------
# INF parsing
# ---------------------------------------------------------------------------

def _decode_inf(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:200]:
        # Common INF files are UTF-16 without a BOM.
        encoding = "utf-16-le" if raw[1:2] == b"\x00" else "utf-16-be"
        return raw.decode(encoding, errors="replace")
    return decode_unmarked(raw, cyrillic="cp1251", western="cp1252")


def _strip_inf_comment(line: str) -> str:
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ";" and not quoted:
            return line[:index]
    return line


@dataclass
class _Installer:
    """What an INF says about the cursors it installs."""

    path: Path
    name: str | None = None
    # Role -> file names, the surest first.
    roles: dict[str, list[str]] = field(default_factory=dict)
    # Installed file name -> the file in the pack, as seen from the INF.
    sources: dict[str, str] = field(default_factory=dict)


# The files of a scheme in the order Windows lists them.
_SCHEME_SLOTS = (
    "Arrow", "Help", "AppStarting", "Wait", "Crosshair", "IBeam", "NWPen", "No", "SizeNS",
    "SizeWE", "SizeNWSE", "SizeNESW", "SizeAll", "UpArrow", "Hand", "Pin", "Person",
)


def _file_key(path: Path | str) -> str:
    """Compare paths as Windows does, and accents however a Mac wrote them."""
    return unicodedata.normalize("NFC", os.path.normpath(path)).casefold()


def _inf_path(*parts: str) -> str:
    """Join parts of an INF path.  They are all relative, also with a leading backslash."""
    path = "/".join(parts).replace("\\", "/")
    return "/".join(part for part in path.split("/") if part not in ("", "."))


def _read_inf(inf_path: Path) -> _Installer:
    """Read an INF; ``roles`` stays empty when it does not install cursors."""
    inf = _Installer(Path(inf_path))
    try:
        if inf.path.stat().st_size > 1024 * 1024:
            return inf
        text = _decode_inf(inf.path.read_bytes())
    except OSError:
        return inf

    lines: list[tuple[str, str]] = []
    strings: dict[str, str] = {}
    section = ""
    for raw_line in text.splitlines():
        line = _strip_inf_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and "]" in line:
            section = line[1:line.index("]")].strip().lower()
            continue
        lines.append((section, line))
        if section == "strings" and "=" in line:
            key, value = line.split("=", 1)
            strings[key.strip().upper()] = value.strip().strip('"')

    def substitute(value: str) -> str:
        # ``[Strings]`` may come before or after its references.
        result = value.strip().strip('"')
        for _ in range(5):
            replaced = re.sub(
                r"%([^%]+)%",
                lambda match: strings.get(match.group(1).upper(), match.group(0)),
                result,
            )
            if replaced == result:
                break
            result = replaced
        return result.strip().strip('"')

    def fields(line: str, count: int) -> list[str]:
        """The comma-separated fields of a line, at least ``count`` of them."""
        try:
            row = next(csv.reader([line], skipinitialspace=True), [])
        except csv.Error:
            row = []
        return [substitute(item) for item in row] + [""] * (count - len(row))

    def add(role_name: str, filename: str, roles: dict[str, str]) -> None:
        role = map_windows_filename(role_name)
        if role and filename.lower().endswith((".cur", ".ani")):
            roles.setdefault(role, filename)

    install_sections: set[str] = set()
    registry: list[tuple[str, list[str]]] = []
    simple: dict[str, str] = {}  # plain ``Role=file.cur`` lines
    disks: dict[str, str] = {}
    files: dict[str, tuple[str, str]] = {}
    copies: dict[str, str] = {}
    for section, line in lines:
        key, equals, value = (part.strip() for part in line.partition("="))
        if re.match(r"hk(cr|cu|lm|u|r)\s*,", line, re.IGNORECASE):
            # HKCU,"key","name",flags,"value"; a list of files may lack its quotes.
            registry.append((section, fields(line, 5)))
        elif not equals:
            target, source = fields(line, 2)[:2]
            copies[_file_key(target)] = source or target
        elif section == "defaultinstall" or section.startswith("defaultinstall.nt"):
            if key.lower() == "addreg":
                install_sections.update(part.strip().lower() for part in substitute(value).split(","))
        elif section.startswith("sourcedisksnames"):
            disks[key] = fields(value, 4)[3]
        elif section.startswith("sourcedisksfiles"):
            disk, folder = fields(value, 2)[:2]
            files[_file_key(substitute(key))] = (disk, folder)
        elif section == "default" and key.lower() in ("name", "displayname", "description"):
            inf.name = substitute(value)
        else:
            add(key, substitute(value), simple)
    for target in (*copies, *files):
        source = copies.get(target, target)
        disk, folder = files.get(_file_key(source), ("", ""))
        inf.sources[target] = _inf_path(disks.get(disk, ""), folder, source)

    direct: dict[str, str] = {}
    schemes: list[tuple[str, dict[str, str]]] = []
    active = ""
    used = [entry for entry in registry if entry[0] in install_sections] or registry
    for _section, (_root, key, name, _flags, value, *more) in used:
        key = key.rstrip("\\").lower()
        if not key.endswith(("cursors", "schemes")) or "cursors" not in key:
            continue
        # A list of files; the name of a role in its place is for a single one.
        if key.endswith("schemes") and ("," in value or any(more) or not map_windows_filename(name)):
            scheme: dict[str, str] = {}
            for slot, filename in zip(_SCHEME_SLOTS, ",".join([value, *more]).split(",")):
                add(slot, filename.strip().strip('"'), scheme)
            schemes.append((name, scheme))
        elif name.strip("()").lower() in ("", "default") and not value.lower().endswith((".cur", ".ani")):
            active = active or value
        else:
            add(name, value, direct)
    listed_name, listed = next(
        (item for item in schemes if item[0].lower() == active.lower()), schemes[0] if schemes else ("", {})
    )
    # Windows uses the direct values at once.  The scheme only counts when it is
    # picked again, so mistakes in it go unnoticed.  Other lines may use the
    # names of roles for something else and are the last resort.
    for candidates in (direct, listed) if direct or listed else (simple,):
        for role, filename in candidates.items():
            if filename not in inf.roles.setdefault(role, []):
                inf.roles[role].append(filename)
    names = (strings.get(key) for key in ("S_NAME", "SCHEME_NAME", "NAME", "THEMENAME", "DISPLAYNAME"))
    inf.name = inf.name or listed_name or active or next(map(substitute, filter(None, names)), None)
    return inf


def parse_install_inf(inf_path: Path) -> tuple[str | None, dict[str, str]]:
    """Return ``(display_name, canonical role -> filename)`` from an INF.

    Both real registry-style entries and simple ``Role=file.cur`` assignments
    are supported, in UTF-8, UTF-16 and the usual Windows code pages.
    """
    inf = _read_inf(inf_path)
    return inf.name, {role: names[0] for role, names in inf.roles.items()}


# ---------------------------------------------------------------------------
# Choosing the cursors of a pack
# ---------------------------------------------------------------------------

class _PackFiles:
    """The cursors and INFs at or below a folder."""

    def __init__(self, root: Path, step: Callable[[], None] = lambda: None) -> None:
        """``step`` is called for each folder on the way and may raise to stop."""
        self.root = root
        self.folders: dict[Path, list[Path]] = {}
        self.infs: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(root):
            step()
            dirnames.sort()
            # "._Arrow.cur" is what a Mac stores beside the real file.
            files = [
                Path(dirpath, name) for name in sorted(filenames, key=str.lower)
                if not name.startswith("._") and name.lower().endswith((".cur", ".ani", ".inf"))
            ]
            files = [path for path in files if path.is_file()]
            cursors = [path for path in files if path.suffix.lower() != ".inf"]
            if cursors:
                self.folders[Path(dirpath)] = cursors
            self.infs.extend(path for path in files if path.suffix.lower() == ".inf")
        self._by_path = {_file_key(path): path for cursors in self.folders.values() for path in cursors}
        self._by_name = {
            folder: {_file_key(path.name): path for path in cursors}
            for folder, cursors in self.folders.items()
        }
        self._located: dict[Path, dict[str, list[tuple[Path | None, str]]]] = {}

    def add_sources_beside(self, inf: _Installer) -> None:
        """Know the folders outside the pack its INF takes cursors from, such as ``..\\base``."""
        folders = {os.path.normpath(inf.path.parent / source / "..") for source in inf.sources.values()}
        for folder in map(Path, folders):
            if folder.is_relative_to(self.root) or not folder.is_dir():
                continue
            for path in folder.iterdir():
                if path.name.lower().endswith((".cur", ".ani")) and path.is_file():
                    self._by_path.setdefault(_file_key(path), path)

    def _locate(self, inf: _Installer) -> dict[str, list[tuple[Path | None, str]]]:
        """Role -> the files ``inf`` names, each as ``(path, name to look for instead)``."""
        if inf.path not in self._located:
            self._located[inf.path] = located = {}
            for role, names in inf.roles.items():
                for name in names:
                    name = _inf_path(re.sub(r"^%CUR_DIR%", "", name, flags=re.IGNORECASE))
                    base = name.rpartition("/")[2]
                    source = inf.sources.get(_file_key(base), base)
                    places = (inf.path.parent / source, inf.path.parent / name, self.root / name)
                    known = (self._by_path.get(_file_key(place)) for place in places)
                    located.setdefault(role, []).append(
                        (next(filter(None, known), None), _file_key(source.rpartition("/")[2]))
                    )
        return self._located[inf.path]

    def installed(self, inf: _Installer, folder: Path) -> dict[str, Path]:
        """Role -> file for ``inf``: where it says the file is, else by name from ``folder``."""
        by_name = self._by_name.get(folder, {})
        found: dict[str, Path] = {}
        for role, files in self._locate(inf).items():
            path = next(filter(None, (path or by_name.get(name) for path, name in files)), None)
            if path is not None:
                found[role] = path
        return found


@dataclass
class _PackGroup:
    """The folder of cursors to import and the INF that describes them."""

    files: list[Path]
    inf: _Installer | None = None
    # The files the INF gives each role.
    roles: dict[str, Path] = field(default_factory=dict)
    # Several schemes share the folder: only the INF can tell their files apart.
    shared_folder: bool = False
    other_schemes: int = 0


def _find_pack_group(pack: _PackFiles, chosen_inf: Path | None = None) -> _PackGroup:
    """Pick the cursors to import; ``chosen_inf`` is an INF the user selected."""
    if not pack.folders:
        raise ValueError(tr("win_pack_no_cursors"))

    # INFs are named freely (Installer.inf, Breeze.inf, ...), so each is judged
    # by the cursor files it names.
    infs = [_read_inf(path) for path in pack.infs]
    for inf in infs:
        pack.add_sources_beside(inf)
    installs = {
        (inf.path, folder): frozenset(pack.installed(inf, folder).values())
        for inf in infs for folder in pack.folders
    }
    matches = {key: len(files.intersection(pack.folders[key[1]])) for key, files in installs.items()}

    def is_install_inf(inf: _Installer) -> bool:
        return inf.path.name.lower() == "install.inf"

    def score(folder: Path) -> tuple:
        parts = folder.relative_to(pack.root).parts
        described = [inf for inf in infs if matches[inf.path, folder]]
        beside = any(inf.path.parent == folder and (is_install_inf(inf) or inf in described) for inf in infs)
        return (
            -matches[chosen_inf, folder] if chosen_inf else 0,
            any(part.startswith(".") for part in parts),
            0 if beside else 1 if described else 2,
            0 if "cursor" in folder.name.lower() else 1,
            len(parts),
            -len(pack.folders[folder]),
        )

    folder = min(pack.folders, key=score)
    inf = min(
        (
            inf for inf in infs
            if (inf.path == chosen_inf if chosen_inf else is_install_inf(inf) or matches[inf.path, folder])
        ),
        key=lambda inf: (
            0 if matches[inf.path, folder] else 1,
            len(Path(os.path.relpath(folder, inf.path.parent)).parts),
            0 if is_install_inf(inf) else 1,
            -matches[inf.path, folder],
            inf.path.name.lower(),
        ),
        default=None,
    )
    if inf is None:
        return _PackGroup(pack.folders[folder])

    roles = pack.installed(inf, folder)
    neighbours = {
        installs[other.path, folder] for other in infs
        if other.path.parent == inf.path.parent and matches[other.path, folder]
    }
    schemes = {
        files for (path, group), files in installs.items()
        if files and group == (path.parent if path.parent in pack.folders else folder)
    }
    return _PackGroup(
        pack.folders[folder], inf, roles, shared_folder=len(neighbours) > 1,
        other_schemes=0 if chosen_inf else len(schemes - {frozenset(roles.values())}),
    )


def theme_dirname(name: str, fallback: str = "Windows-Cursor-Theme") -> str:
    """A folder name for a theme called ``name``.

    Programs split names at spaces and commas: in ``Inherits`` on Linux, in the
    list of files of a scheme on Windows.  Letters of any language are kept.
    """
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r"[\s\x00-\-/:-@[-^`{-\x9f]+", "-", name)
    # File systems have a limit, and Windows one for the whole path.
    return name.encode()[:120].decode(errors="ignore").strip("-.") or fallback


_INSTALL_LOCK = threading.Lock()


def install_theme(theme: Path, install_root: Path, name: str) -> Path:
    """Move the finished folder ``theme`` into ``install_root`` and return its new path.

    A name that is in use gets a number.
    """
    if sys.platform == "win32":
        name = name.replace(",", "-")  # separates the files of a scheme
    with _INSTALL_LOCK:  # several imports can run at once
        destination, number = install_root / name, 1
        # "default" is no theme of its own: it names the one that is used.
        while destination.name == "default" or os.path.lexists(destination):
            number += 1
            destination = install_root / f"{name}-{number}"
        for attempts_left in range(9, -1, -1):
            try:
                os.replace(theme, destination)
                break
            except PermissionError:
                if sys.platform != "win32" or not attempts_left:
                    raise
                time.sleep(0.1)  # a virus scanner can hold new files for a moment
    return destination


# File names looked at to tell the format of a folder.  Bounded, because this
# happens on the GUI thread and any folder can be picked or dropped.
_QUICK_SCAN_NAMES = 5000


def _read_as_is(name: str, native: bool) -> bool:
    """Whether this platform uses the cursor file ``name`` without converting it.

    Windows (``native``) reads ``.cur``/``.ani``; Xcursor files have no extension.
    """
    return name.lower().endswith((".cur", ".ani")) if native else bool(name) and "." not in name


def _folders_of_pack(source: Path) -> Iterator[tuple[list[str], list[str]]]:
    """For each folder in a ZIP or folder: its files and, if it is a theme, its cursors."""
    if not source.is_dir():
        contents: dict[str, list[str]] = {}
        with zipfile.ZipFile(source) as archive:
            for path in archive.namelist():
                folder, _, name = path.replace("\\", "/").rpartition("/")
                contents.setdefault(folder, []).append(name)
        for folder, files in contents.items():
            theme = "index.theme" in files
            yield files, contents.get(f"{folder}/cursors" if folder else "cursors", []) if theme else []
        return
    # The top folders first: that is where themes usually are.
    waiting = deque([source])
    while waiting:
        folder, files, cursors = waiting.popleft(), [], []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        waiting.append(Path(entry.path))
                    else:
                        files.append(entry.name)
            if "index.theme" in files and (folder / "cursors").is_dir():
                cursors = os.listdir(folder / "cursors")
        except OSError:
            pass  # not ours to read
        yield files, cursors


def looks_like_windows_pack(
    source: Path, *, native: bool | None = None, step: Callable[[], None] | None = None
) -> bool | None:
    """True when a ZIP or folder holds Windows cursors that have to be imported.

    A theme (``index.theme`` beside ``cursors/``) is installed as it is, so a
    pack that has one this platform reads does not count: an Xcursor theme, or
    one with ``.cur``/``.ani`` files on Windows (``native``).  Each platform
    thus gets its own format out of a pack that ships both.

    None means that a folder has too many files to tell at once.  With ``step``,
    which is called for each folder and may raise to stop, all are looked at.
    """
    source = Path(source)
    native = sys.platform == "win32" if native is None else native
    limited = step is None and source.is_dir()
    windows, seen = False, 0
    try:
        for files, cursors in _folders_of_pack(source):
            if step is not None:
                step()
            if any(_read_as_is(name, native) for name in cursors):
                return False
            windows = windows or any(name.lower().endswith((".cur", ".ani")) for name in files)
            seen += len(files)
            if limited and seen >= _QUICK_SCAN_NAMES:
                return None
    except (OSError, zipfile.BadZipFile):
        return False
    return windows


def usable_themes(themes: list[Path], source_name: str, *, native: bool | None = None) -> list[Path]:
    """Leave out the themes this platform cannot apply, made for the other one.

    Raises ValueError when ``source_name`` holds nothing else.
    """
    native = sys.platform == "win32" if native is None else native
    usable = [
        theme for theme in themes if any(_read_as_is(path.name, native) for path in (theme / "cursors").iterdir())
    ]
    if not usable:
        raise ValueError(
            tr("err_win_no_cursor_files", name=source_name) if native else tr("err_no_xcursor_theme")
        )
    return usable


def _prepare_windows_pack(
    source: Path, tmp_path: Path, step: Callable[[], None] = lambda: None
) -> tuple[dict[str, Path], str | None, str, int]:
    """Extract and map a pack without writing to the destination.

    Returns ``(role -> file, display name, fallback folder name, other schemes)``.
    """
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise ValueError(tr("import_source_missing", path=source))
    suffix = source.suffix.lower() if source.is_file() else ""

    default_base = source.stem if source.is_file() else source.name
    if suffix == ".zip":
        from .wincursor import UnsafeArchiveError

        root = (tmp_path / "src").resolve()
        try:
            extract_archive_safely(source, root, only=(".cur", ".ani", ".inf"))
        except ValueError as exc:
            raise UnsafeArchiveError(str(exc)) from exc
        group = _find_pack_group(_PackFiles(root, step))
    elif source.is_dir():
        group = _find_pack_group(_PackFiles(source, step))
    elif suffix == ".inf":
        group = _find_pack_group(_PackFiles(source.parent, step), source)
        if source.name.lower() == "install.inf":
            default_base = source.parent.name
    elif suffix in (".cur", ".ani"):
        group = _PackGroup([source])
        installer = next(
            (path for path in source.parent.iterdir() if path.name.lower() == "install.inf" and path.is_file()),
            None,
        )
        if installer is not None:
            group.inf = _read_inf(installer)
            group.roles = _PackFiles(source.parent, step).installed(group.inf, source.parent)
    else:
        raise ValueError(tr("win_import_bad_source"))

    if group.inf is not None and any(
        ".." in name.replace("\\", "/").split("/") for names in group.inf.roles.values() for name in names
    ):
        raise ValueError(tr("win_inf_unsafe_path", name=group.inf.path.name))
    role_to_file = dict(group.roles)

    # In a folder shared by several schemes a file the INF leaves out belongs
    # to another one, so its name says nothing about this scheme.
    guess = not (group.shared_folder and role_to_file)
    guesses: list[tuple[int, int, str, str, Path]] = []
    unused = [path for path in group.files if path not in role_to_file.values()] if guess else []
    for cursor_file in unused:
        match = _match_windows_filename(cursor_file.name)
        if match:
            length = len(_normalise_key(cursor_file.stem))
            guesses.append((match[0], length, cursor_file.name.lower(), match[1], cursor_file))
    # Surest names first, then the plainest: "Text" beats "Context-menu" and
    # "Help" beats "Help (Mirrored)".
    for *_, role, cursor_file in sorted(guesses):
        role_to_file.setdefault(role, cursor_file)
    if "pointer" in role_to_file and "default" not in role_to_file:
        # "Pointer" is the arrow in packs that call the hand "Link" or "Hand".
        for cursor_file in unused:
            if cursor_file != role_to_file["pointer"] and _match_windows_filename(cursor_file.name) in (
                (0, "pointer"), (1, "pointer"),
            ):
                role_to_file.setdefault("default", cursor_file)

    missing = [role for role in CANONICAL_ROLES if role not in role_to_file]
    if guess and missing and len(group.files) >= len(missing):
        numeric: list[tuple[int, Path]] = []
        for cursor_file in group.files:
            match = re.fullmatch(r"(\d+)", _normalise_key(cursor_file.stem))
            if match:
                numeric.append((int(match.group(1)), cursor_file))
        if numeric and len(numeric) == len(group.files):
            numeric.sort(key=lambda item: item[0])
            for number, cursor_file in numeric:
                index = number - 1
                if 0 <= index < len(CANONICAL_ROLES):
                    role = CANONICAL_ROLES[index]
                    if role not in role_to_file:
                        role_to_file[role] = cursor_file

    if not role_to_file and len(group.files) == 1:
        role_to_file["default"] = group.files[0]
    if not role_to_file:
        raise ValueError(tr("win_import_unmapped"))
    return role_to_file, group.inf.name if group.inf else None, default_base, group.other_schemes


def _read_cursor(path: Path, options, native: bool) -> bytes:
    """The cursor as this platform stores it; raises OSError or ValueError if unreadable."""
    from .wincursor import CursorFormatError, encode_xcursor, inspect_cursor

    if not native:
        return encode_xcursor(inspect_cursor(path, options), options)
    data = path.read_bytes()
    if not validate_windows_cursor_bytes(data):
        raise CursorFormatError(path.name)
    return data


def _link_or_copy(target: str, link: Path) -> None:
    """Prefer relative symlinks on Linux; copy where symlinks are unavailable."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        shutil.copy2(link.parent / target, link)


def build_windows_theme(
    source: Path,
    install_root: Path,
    *,
    progress=None,
    theme_name: str | None = None,
    options=None,
    native: bool | None = None,
) -> WindowsImportResult:
    """Install a ZIP/folder/single CUR/ANI pack atomically.

    ``native=True`` keeps original Windows files.  By default native mode is
    selected only on Windows; Linux converts to Xcursor internally.
    """
    def report(percent: int, message: str) -> None:
        if progress is not None:
            progress(percent, message)

    native = sys.platform == "win32" if native is None else native
    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="cursor-shuffle-win-import-") as tmp:
        tmp_path = Path(tmp)
        reading = tr("win_import_reading")
        report(3, reading)
        role_to_file, inf_display, default_base, other_schemes = _prepare_windows_pack(
            Path(source), tmp_path, step=lambda: report(3, reading)
        )

        display_name = (
            theme_name
            or inf_display
            or default_base.replace("-", " ").strip()
            or "Windows Cursor Theme"
        )
        display_name = " ".join(display_name.splitlines())
        if options and any(c in options.inherit_theme for c in "\r\n"):
            raise ValueError("Invalid inherited theme name")
        dir_base = theme_dirname(theme_name or inf_display or default_base)
        install_root = Path(install_root)
        install_root.mkdir(parents=True, exist_ok=True)
        staging_theme = Path(tempfile.mkdtemp(prefix=f".{dir_base}-", dir=install_root))
        try:
            cursors_dir = staging_theme / "cursors"
            cursors_dir.mkdir()
            candidates = [role for role in (*CANONICAL_ROLES, "pin", "person") if role in role_to_file]
            ordered_roles: list[str] = []
            for index, role in enumerate(candidates):
                source_file = role_to_file[role]
                report(
                    5 + 80 * index // len(candidates),
                    tr("win_import_converting", name=source_file.name, role=role),
                )
                try:
                    data = _read_cursor(source_file, options, native)
                except (OSError, ValueError):
                    # One damaged file is no reason to go without all the others.
                    warnings.append(tr("win_import_invalid_file", name=source_file.name))
                    continue
                name = f"{role}{source_file.suffix.lower()}" if native else XCURSOR_ROLE_NAMES[role]
                (cursors_dir / name).write_bytes(data)
                ordered_roles.append(role)
            if not ordered_roles:
                from .wincursor import CursorFormatError

                raise CursorFormatError(warnings[0])
            copied, converted = (len(ordered_roles), 0) if native else (0, len(ordered_roles))

            if native:
                fallback_role = "default" if "default" in ordered_roles else ordered_roles[0]
                fallback_source = role_to_file[fallback_role]
                for role in CANONICAL_ROLES:
                    destination = cursors_dir / f"{role}{fallback_source.suffix.lower()}"
                    if role in ordered_roles or destination.exists():
                        continue
                    # Preserve each role's own extension when present; only
                    # missing roles inherit the fallback file and suffix.
                    shutil.copy2(fallback_source, destination)
                    copied += 1
                    if role != "default":
                        warnings.append(
                            tr("win_import_missing_role", role=role, fallback=fallback_role)
                        )
            else:
                fallback = "default" if "default" in ordered_roles else ordered_roles[0]
                fallback_name = XCURSOR_ROLE_NAMES[fallback]
                for role in CANONICAL_ROLES:
                    canonical = cursors_dir / XCURSOR_ROLE_NAMES[role]
                    if not canonical.exists() and not canonical.is_symlink():
                        _link_or_copy(fallback_name, canonical)
                        if role != "default":
                            warnings.append(
                                tr("win_import_missing_role", role=role, fallback=fallback)
                            )
                # Create compatibility names only after every real canonical
                # file is in place; never replace a canonical cursor or link.
                canonical_names = set(XCURSOR_ROLE_NAMES.values())
                for role, aliases in SYMLINK_ALIASES.items():
                    anchor = XCURSOR_ROLE_NAMES[role]
                    if not (cursors_dir / anchor).exists():
                        continue
                    for alias in dict.fromkeys((role, *aliases)):
                        if alias in canonical_names:
                            continue
                        link = cursors_dir / alias
                        if not link.exists() and not link.is_symlink():
                            _link_or_copy(anchor, link)

            report(90, tr("win_import_making_index"))
            platform = "Windows" if native else "Linux"
            cursor_format = "cur-ani" if native else "xcursor"
            (staging_theme / "index.theme").write_text(
                "[Icon Theme]\n"
                f"Name={display_name}\n"
                f"Comment={tr('win_import_comment')}\n"
                f"Inherits={options.inherit_theme if options else 'Adwaita'}\n"
                f"Platform={platform}\n"
                f"CursorFormat={cursor_format}\n",
                encoding="utf-8",
            )
            report(95, tr("win_import_installing"))
            dest_theme = install_theme(staging_theme, install_root, dir_base)
        except BaseException:
            if staging_theme.exists():
                shutil.rmtree(staging_theme, ignore_errors=True)
            raise

        report(100, tr("win_import_done", name=display_name))
        return WindowsImportResult(
            theme_id=dest_theme.name,
            theme_path=dest_theme,
            display_name=display_name,
            roles_found=ordered_roles,
            warnings=warnings,
            converted_files=converted,
            copied_files=copied,
            other_schemes=other_schemes,
        )
