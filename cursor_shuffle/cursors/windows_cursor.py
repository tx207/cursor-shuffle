"""Import Windows ``.cur``/``.ani`` packs on Linux and Windows.

Windows installs the original files directly into the shared theme layout;
no converter, symlink privilege or administrator rights are required.  Linux
uses the built-in converter to produce standard Xcursor files.
Both paths validate inputs, map the 15 canonical roles and install
atomically under ``index.theme`` + ``cursors/``.
"""

from __future__ import annotations

import csv
import itertools
import os
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from ..core.i18n import tr
from ..core.randomizer import CANONICAL_ROLES

__all__ = [
    "CANONICAL_ROLES",
    "SYMLINK_ALIASES",
    "XCURSOR_ROLE_NAMES",
    "WindowsImportCancelled",
    "WindowsImportResult",
    "build_windows_theme",
    "looks_like_windows_pack",
    "map_windows_filename",
    "parse_install_inf",
    "parse_windows_cursor",
    "validate_windows_cursor_bytes",
]

def parse_windows_cursor(filepath: Path, preferred_size: int = 24):
    """Lazy re-export of the native CUR/ANI preview decoder."""
    from .cur_image import parse_windows_cursor as decoder

    return decoder(Path(filepath), preferred_size)


def validate_windows_cursor_bytes(data: bytes) -> bool:
    """Lazy re-export of structural CUR/ANI validation."""
    from .cur_image import validate_windows_cursor_bytes as validator

    return validator(data)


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

# Normalised Windows role / file-stem names -> stable application role.
_WINDOWS_ROLE_MAP: dict[str, str] = {
    "arrow": "default",
    "normal": "default",
    "default": "default",
    "select": "default",
    "help": "help",
    "appstarting": "progress",
    "working": "progress",
    "progress": "progress",
    "wait": "wait",
    "busy": "wait",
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
    "sizens": "size_ver",
    "sizever": "size_ver",
    "vert": "size_ver",
    "vertical": "size_ver",
    "sizevertical": "size_ver",
    "sizewe": "size_hor",
    "sizehor": "size_hor",
    "horz": "size_hor",
    "horizontal": "size_hor",
    "sizehorizontal": "size_hor",
    "sizensw": "size_fdiag",
    "sizenwse": "size_fdiag",
    "sizefdiag": "size_fdiag",
    "dgn1": "size_fdiag",
    "diag1": "size_fdiag",
    "sizendiag": "size_fdiag",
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
    "personselect": "person",
}

# Ordered substring heuristics for stems like "Arrow (Working)" or
# "Busy Animated Cursor". Checked only after exact normalised matches.
_SUBSTRING_RULES: tuple[tuple[str, str], ...] = (
    # More specific names must precede generic words such as arrow or hand.
    ("appstarting", "progress"),
    ("working", "progress"),
    ("progress", "progress"),
    ("notallowed", "not-allowed"),
    ("unavail", "not-allowed"),
    ("sizenwse", "size_fdiag"),
    ("sizenesw", "size_bdiag"),
    ("sizensw", "size_fdiag"),
    ("sizefdiag", "size_fdiag"),
    ("sizebdiag", "size_bdiag"),
    ("diag1", "size_fdiag"),
    ("dgn1", "size_fdiag"),
    ("diag2", "size_bdiag"),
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
    ("precision", "crosshair"),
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
    ("arrow", "default"),
)


def _normalise_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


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
    for needle, role in _SUBSTRING_RULES:
        if needle in key:
            return 3, role
    return None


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
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _strip_inf_comment(line: str) -> str:
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ";" and not quoted:
            return line[:index]
    return line


def parse_install_inf(inf_path: Path) -> tuple[str | None, dict[str, str]]:
    """Return ``(display_name, canonical role -> filename)`` from an INF.

    Both real registry-style scheme entries and simple ``Role=file.cur``
    assignments are supported.  ``[Strings]`` may appear before or after its
    references, and UTF-8, UTF-16 and cp1252 files are accepted.
    """
    try:
        inf_path = Path(inf_path)
        if inf_path.is_symlink() or inf_path.stat().st_size > 1024 * 1024:
            raise ValueError("Unsafe or oversized INF file")
        text = _decode_inf(inf_path.read_bytes())
    except OSError:
        return None, {}

    entries: list[tuple[str, str]] = []
    strings: dict[str, str] = {}
    section = ""
    for raw_line in text.splitlines():
        line = _strip_inf_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and "]" in line:
            section = line[1:line.index("]")].strip().lower()
            continue
        entries.append((section, line))
        if section == "strings" and "=" in line:
            key, value = line.split("=", 1)
            strings[key.strip().upper()] = value.strip().strip('"')

    def substitute(value: str) -> str:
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

    install_sections: set[str] = set()
    for section_name, line in entries:
        if (section_name == "defaultinstall" or section_name.startswith("defaultinstall.nt")) and "=" in line:
            key, value = line.split("=", 1)
            if key.strip().lower() == "addreg":
                install_sections.update(part.strip().strip('"').lower()
                                        for part in substitute(value).split(",") if part.strip())

    role_files: dict[str, str] = {}
    display_name: str | None = None

    def assign(role_name: str, filename: str) -> None:
        role = map_windows_filename(role_name)
        filename = substitute(filename)
        if role and filename.lower().endswith((".cur", ".ani")) and role not in role_files:
            role_files[role] = filename

    for entry_section, line in entries:
        if "=" in line:
            key, value = line.split("=", 1)
            key = key.strip()
            if entry_section == "default" and key.lower() in ("name", "displayname", "description"):
                display_name = substitute(value)
                continue
            if entry_section == "strings":
                # Some simple packs put Role=file.cur directly in [Strings].
                assign(key, value)
                continue
            if not line.lstrip().lower().startswith(("hklm,", "hkcu,", "hkcr,")):
                assign(key, value)

        quoted = re.findall(r'"([^"]*)"', line)
        if len(quoted) >= 3 and "cursors" in quoted[0].lower() and "schemes" in quoted[0].lower():
            if install_sections and entry_section not in install_sections:
                continue
            # HKLM,"...\\Cursors\\Schemes","Arrow",flags,"Arrow.cur"
            role_name, value = substitute(quoted[1]), substitute(quoted[-1])
            if "," in value:
                display_name = display_name or role_name
                slots = ("Arrow", "Help", "AppStarting", "Wait", "Crosshair", "IBeam",
                         "NWPen", "No", "SizeNS", "SizeWE", "SizeNWSE", "SizeNESW",
                         "SizeAll", "UpArrow", "Hand", "Pin", "Person")
                for slot, filename in zip(slots, next(csv.reader([value], skipinitialspace=True))):
                    assign(slot, filename)
            elif _normalise_key(role_name) in ("", "default") and not value.lower().endswith((".cur", ".ani")):
                display_name = display_name or value
            else:
                assign(role_name, value)

    if display_name is None:
        for key in ("S_NAME", "NAME", "THEMENAME", "DISPLAYNAME"):
            if strings.get(key):
                display_name = substitute(strings[key])
                break
    return display_name, role_files


def _safe_extract_zip(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        members = archive.infolist()
        from .wincursor import UnsafeArchiveError
        if len(members) > 2000:
            raise UnsafeArchiveError("Too many archive entries")
        total = 0
        for member in members:
            if member.file_size > 32 * 1024 * 1024:
                raise UnsafeArchiveError("Archive entry exceeds size limit")
            total += member.file_size
            if total > 256 * 1024 * 1024:
                raise UnsafeArchiveError("Archive exceeds size limit")
            name = member.filename.replace("\\", "/")
            mode = member.external_attr >> 16
            if (
                not name
                or "\x00" in name
                or name.startswith("/")
                or re.match(r"^[A-Za-z]:", name)
                or ".." in name.split("/")
                or stat.S_ISLNK(mode)
            ):
                raise UnsafeArchiveError(tr("zip_unsafe_path"))
            target = (dest / name).resolve()
            if not target.is_relative_to(dest_resolved):
                raise UnsafeArchiveError(tr("zip_unsafe_path"))
        # Validate every member before writing any of them; count actual output bytes.
        total_written = 0
        for member in members:
            target = dest.joinpath(*member.filename.replace("\\", "/").split("/"))
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with archive.open(member) as src, target.open("wb") as out:
                while chunk := src.read(1024 * 1024):
                    written += len(chunk)
                    total_written += len(chunk)
                    if written > 32 * 1024 * 1024 or total_written > 256 * 1024 * 1024:
                        raise UnsafeArchiveError("Archive exceeds size limit")
                    out.write(chunk)


def _inf_cursor_names(inf_path: Path) -> frozenset[str]:
    """Lower-cased file names an INF assigns to roles; empty for an unrelated INF."""
    try:
        _name, roles = parse_install_inf(inf_path)
    except (ValueError, csv.Error):
        return frozenset()
    return frozenset(value.replace("\\", "/").rsplit("/", 1)[-1].lower() for value in roles.values())


@dataclass
class _PackGroup:
    """The folder of cursors to import and the INF that describes them."""

    files: list[Path]
    inf_path: Path | None
    # Several schemes share the folder: only the INF can tell their files apart.
    shared_folder: bool
    other_schemes: int


def _find_pack_group(root: Path, chosen_inf: Path | None = None) -> _PackGroup:
    """Pick the cursors to import; ``chosen_inf`` is an INF the user selected."""
    groups: dict[Path, list[Path]] = {}
    inf_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        current = Path(dirpath)
        cursor_files = [current / f for f in filenames if f.lower().endswith((".cur", ".ani"))]
        if cursor_files:
            groups[current] = sorted(cursor_files, key=lambda p: p.name.lower())
        inf_files.extend(current / f for f in filenames if f.lower().endswith(".inf"))

    if not groups:
        raise ValueError(tr("win_pack_no_cursors"))

    # INFs are named freely (Installer.inf, Breeze.inf, ...), so each is judged
    # by the cursor files it names.
    inf_names = {inf: _inf_cursor_names(inf) for inf in inf_files}
    if chosen_inf is not None:
        inf_names[chosen_inf] = _inf_cursor_names(chosen_inf)

    def matches(inf: Path, files: list[Path]) -> int:
        return len(inf_names[inf] & {path.name.lower() for path in files})

    def is_install_inf(inf: Path) -> bool:
        return inf.name.lower() == "install.inf"

    def score(item: tuple[Path, list[Path]]) -> tuple:
        folder, files = item
        has_inf = any(
            inf.parent == folder and (is_install_inf(inf) or matches(inf, files)) for inf in inf_files
        )
        depth = len(folder.relative_to(root).parts) if folder != root else 0
        return (
            -matches(chosen_inf, files) if chosen_inf is not None else 0,
            0 if has_inf else 1,
            0 if "cursor" in folder.name.lower() else 1,
            depth,
            -len(files),
        )

    group_dir, files = min(groups.items(), key=score)
    inf_path = chosen_inf
    if inf_path is None:
        inf_path = min(
            (inf for inf in inf_files if is_install_inf(inf) or matches(inf, files)),
            key=lambda inf: (
                0 if matches(inf, files) else 1,
                0 if inf.parent == group_dir else 1,
                0 if is_install_inf(inf) else 1,
                len(inf.parts),
                -matches(inf, files),
                inf.name.lower(),
            ),
            default=None,
        )

    shared_folder = inf_path is not None and len(
        {inf_names[inf] for inf in inf_files if inf.parent == inf_path.parent and matches(inf, files)}
    ) > 1
    other_schemes = 0
    if chosen_inf is None and inf_path is not None:
        schemes = {
            (inf.parent, inf_names[inf]) for inf in inf_files if matches(inf, groups.get(inf.parent, []))
        }
        other_schemes = len(schemes - {(inf_path.parent, inf_names[inf_path])})
    return _PackGroup(files, inf_path, shared_folder, other_schemes)


def _sanitise_dir_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-._")
    return cleaned or "Windows-Cursor-Theme"


def _unique_theme_dirname(install_root: Path, base: str) -> str:
    if not (install_root / base).exists():
        return base
    for i in range(2, 1000):
        candidate = f"{base}-{i}"
        if not (install_root / candidate).exists():
            return candidate
    raise ValueError(tr("win_pack_no_dirname", base=repr(base)))


def looks_like_windows_pack(source: Path) -> bool:
    """True when a ZIP or folder is a Windows cursor pack rather than a theme.

    An Xcursor theme (``index.theme`` beside ``cursors/``) is installed as it
    is, so it does not count even when it holds ``.cur`` files.
    """
    source = Path(source)
    try:
        if source.is_dir():
            themes = (source, *source.iterdir())
            if any((t / "index.theme").is_file() and (t / "cursors").is_dir() for t in themes):
                return False
            # Bounded: this runs on the GUI thread and any folder can be dropped.
            names = itertools.islice((name for *_, files in os.walk(source) for name in files), 5000)
        else:
            with zipfile.ZipFile(source) as archive:
                names = [name.replace("\\", "/") for name in archive.namelist()]
            theme_roots = {name[: -len("index.theme")] for name in names if name.endswith("index.theme")}
            for name in names:
                parts = name.split("/")
                if "cursors" in parts[:-1] and "".join(
                    f"{part}/" for part in parts[: parts.index("cursors")]
                ) in theme_roots:
                    return False
        return any(name.lower().endswith((".cur", ".ani")) for name in names)
    except (OSError, zipfile.BadZipFile):
        return False


def _prepare_windows_pack(source: Path, tmp_path: Path) -> tuple[dict[str, Path], str | None, str, int]:
    """Extract and map a pack without writing to the destination.

    Returns ``(role -> file, display name, fallback folder name, other schemes)``.
    """
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise ValueError(tr("import_source_missing", path=source))

    if source.is_file() and source.suffix.lower() == ".zip":
        search_root = tmp_path / "src"
        _safe_extract_zip(source, search_root)
        default_base = source.stem
    elif source.is_dir():
        search_root = source
        default_base = source.name
    elif source.is_file() and source.suffix.lower() in (".cur", ".ani", ".inf"):
        search_root = source.parent
        default_base = source.parent.name if source.name.lower() == "install.inf" else source.stem
    else:
        raise ValueError(tr("win_import_bad_source"))

    if source.is_file() and source.suffix.lower() in (".cur", ".ani"):
        inf_path = next(
            (path for path in search_root.iterdir() if path.is_file() and path.name.lower() == "install.inf"),
            None,
        )
        group = _PackGroup([source], inf_path, shared_folder=False, other_schemes=0)
    else:
        chosen_inf = source if source.is_file() and source.suffix.lower() == ".inf" else None
        group = _find_pack_group(search_root, chosen_inf)
    group_files, inf_path = group.files, group.inf_path

    inf_display, inf_roles = parse_install_inf(inf_path) if inf_path is not None else (None, {})

    def find_relative(base: Path, parts: list[str]) -> Path | None:
        current = base
        for part in parts:
            if part in ("", "."):
                continue
            if not current.is_dir() or current.is_symlink():
                return None
            matches = sorted((p for p in current.iterdir() if p.name.casefold() == part.casefold()),
                             key=lambda p: p.name)
            if not matches:
                return None
            current = matches[0]
            if current.is_symlink():
                raise ValueError("Cursor source must not be a symlink")
        return current if current.is_file() else None

    by_basename = {path.name.lower(): path for path in group_files}
    role_to_file: dict[str, Path] = {}
    for role, filename in inf_roles.items():
        normalized = re.sub(r"^%CUR_DIR%[\\/]?", "", filename, flags=re.IGNORECASE).replace("\\", "/")
        if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or ".." in normalized.split("/"):
            raise ValueError("Unsafe cursor path in INF file")
        basename = normalized.rsplit("/", 1)[-1].lower()
        found = None
        if inf_path is not None:
            found = find_relative(inf_path.parent, normalized.split("/"))
            if found is None and inf_path.parent != search_root:
                found = find_relative(search_root, normalized.split("/"))
        if found is None:
            found = by_basename.get(basename)
        if found is not None and role not in role_to_file:
            role_to_file[role] = found

    # In a folder shared by several schemes a file the INF leaves out belongs
    # to another one, so its name says nothing about this scheme.
    guess = not (group.shared_folder and role_to_file)
    guesses: list[tuple[int, int, str, str, Path]] = []
    for cursor_file in group_files if guess else ():
        if cursor_file in role_to_file.values():
            continue
        match = _match_windows_filename(cursor_file.name)
        if match:
            length = len(_normalise_key(cursor_file.stem))
            guesses.append((match[0], length, cursor_file.name.lower(), match[1], cursor_file))
    # Surest names first, then the plainest: "Text" beats "Context-menu" and
    # "Help" beats "Help (Mirrored)".
    for *_, role, cursor_file in sorted(guesses):
        role_to_file.setdefault(role, cursor_file)

    missing = [role for role in CANONICAL_ROLES if role not in role_to_file]
    if guess and missing and len(group_files) >= len(missing):
        numeric: list[tuple[int, Path]] = []
        for cursor_file in group_files:
            match = re.fullmatch(r"(\d+)", _normalise_key(cursor_file.stem))
            if match:
                numeric.append((int(match.group(1)), cursor_file))
        if numeric and len(numeric) == len(group_files):
            numeric.sort(key=lambda item: item[0])
            for number, cursor_file in numeric:
                index = number - 1
                if 0 <= index < len(CANONICAL_ROLES):
                    role = CANONICAL_ROLES[index]
                    if role not in role_to_file:
                        role_to_file[role] = cursor_file

    if not role_to_file and len(group_files) == 1:
        role_to_file["default"] = group_files[0]
    if not role_to_file:
        raise ValueError(tr("win_import_unmapped"))
    if any(path.is_symlink() for path in role_to_file.values()):
        raise ValueError("Cursor source must not be a symlink")
    return role_to_file, inf_display, default_base, group.other_schemes


def _validate_source_cursor(path: Path) -> None:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError(tr("win_import_invalid_file", name=path.name)) from exc
    if not validate_windows_cursor_bytes(data):
        raise ValueError(tr("win_import_invalid_file", name=path.name))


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
        report(3, tr("win_import_reading"))
        role_to_file, inf_display, default_base, other_schemes = _prepare_windows_pack(Path(source), tmp_path)
        if native:
            for source_file in role_to_file.values():
                _validate_source_cursor(source_file)

        display_name = (
            theme_name
            or inf_display
            or default_base.replace("-", " ").strip()
            or "Windows Cursor Theme"
        )
        display_name = " ".join(display_name.splitlines())
        if options and any(c in options.inherit_theme for c in "\r\n"):
            raise ValueError("Invalid inherited theme name")
        dir_base = _sanitise_dir_name(theme_name or inf_display or default_base)
        install_root = Path(install_root)
        install_root.mkdir(parents=True, exist_ok=True)
        theme_id = _unique_theme_dirname(install_root, dir_base)
        staging_theme = Path(tempfile.mkdtemp(prefix=f".{theme_id}-", dir=install_root))
        dest_theme = install_root / theme_id
        converted = 0
        copied = 0
        try:
            cursors_dir = staging_theme / "cursors"
            cursors_dir.mkdir()
            ordered_roles = [role for role in (*CANONICAL_ROLES, "pin", "person") if role in role_to_file]
            total = max(1, len(ordered_roles))
            for index, role in enumerate(ordered_roles):
                source_file = role_to_file[role]
                report(5 + int(80 * index / total), tr("win_import_converting", name=source_file.name, role=role))
                if native:
                    destination = cursors_dir / f"{role}{source_file.suffix.lower()}"
                    shutil.copy2(source_file, destination)
                    copied += 1
                else:
                    from .wincursor import convert_cursor_file
                    convert_cursor_file(source_file, cursors_dir / XCURSOR_ROLE_NAMES[role], options)
                    converted += 1

            if native:
                fallback_role = "default" if "default" in role_to_file else ordered_roles[0]
                fallback_source = role_to_file[fallback_role]
                for role in CANONICAL_ROLES:
                    destination = cursors_dir / f"{role}{fallback_source.suffix.lower()}"
                    if role in role_to_file or destination.exists():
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
                anchored = [
                    role for role in ordered_roles
                    if (cursors_dir / XCURSOR_ROLE_NAMES[role]).is_file()
                ]
                if not anchored:
                    raise ValueError(tr("win_import_no_cursor_created"))
                fallback = "default" if "default" in anchored else anchored[0]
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
            os.replace(staging_theme, dest_theme)
        except BaseException:
            if staging_theme.exists():
                shutil.rmtree(staging_theme, ignore_errors=True)
            raise

        report(100, tr("win_import_done", name=display_name))
        return WindowsImportResult(
            theme_id=theme_id,
            theme_path=dest_theme,
            display_name=display_name,
            roles_found=ordered_roles,
            warnings=warnings,
            converted_files=converted,
            copied_files=copied,
            other_schemes=other_schemes,
        )
