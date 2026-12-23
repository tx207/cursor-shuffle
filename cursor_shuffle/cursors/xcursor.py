"""Cross-platform theme discovery and Xcursor image decoding.

Linux themes use the standard Xcursor raw-ARGB representation.  Windows
 themes created by Cursor Shuffle use the same ``index.theme``/``cursors``
layout, but contain native ``.cur``/``.ani`` files; those are decoded by
:mod:`cursor_engines.windows_pack` when previews are requested.
"""

from __future__ import annotations

import os
import re
import struct
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping

# Qt GUI classes are imported inside the decoding helpers: theme discovery,
# backup, and restore must stay importable without the Qt GUI libraries.
if TYPE_CHECKING:  # pragma: no cover - typing only
    from PySide6.QtGui import QIcon, QImage

from .. import APP_ID
from cursor_shuffle.core.randomizer import CANONICAL_ROLES
from cursor_engines.windows_pack import (
    SYMLINK_ALIASES,
    XCURSOR_ROLE_NAMES,
    map_windows_filename,
    theme_dirname,
)

IS_FLATPAK = bool(os.environ.get("FLATPAK_ID")) or Path("/.flatpak-info").is_file()
SYSTEM_THEME_DIRS = (Path("/usr/share/icons"), Path("/usr/local/share/icons"))
FLATPAK_HOST_THEME_DIRS = (Path("/run/host/share/icons"), Path("/run/host/user-share/icons"))


def _resolve_xdg_data_home(home: Path, xdg_data_home: str | None, is_flatpak: bool) -> Path:
    """Resolve the per-user XDG data root, including Flatpak's app-private default."""
    if xdg_data_home:
        configured = Path(xdg_data_home)
        if configured.is_absolute():
            return configured
    if is_flatpak:
        return home / ".var" / "app" / APP_ID / "data"
    return home / ".local" / "share"


def _windows_theme_dir() -> Path:
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return local_app_data / "cursor-shuffle" / "themes"


XDG_DATA_HOME = _resolve_xdg_data_home(
    Path.home(), os.environ.get("XDG_DATA_HOME"), IS_FLATPAK,
)
LOCAL_SHARE_THEMES = XDG_DATA_HOME / "icons"
USER_THEMES = _windows_theme_dir() if sys.platform == "win32" else LOCAL_SHARE_THEMES
LEGACY_USER_THEMES = Path.home() / ".icons"

CUSTOM_THEME_MARKERS = (
    ".cursor-shuffle-custom-theme.json",
    ".cursorpack-manager-custom-theme.json",
)

CursorFrame = tuple["QImage", int, int, int]

# Both lookups are built once: scanning a library asks for a role for every
# file of every theme.  Names are listed in order of preference.
_ROLE_NAMES: dict[str, tuple[str, ...]] = {
    role: (role, *SYMLINK_ALIASES.get(role, ())) for role in CANONICAL_ROLES
}
# Earlier roles win a shared alias; a canonical name always means itself.
_ROLE_BY_NAME: dict[str, str] = {
    name: role for role in reversed(CANONICAL_ROLES) for name in _ROLE_NAMES[role]
}
_ROLE_BY_NAME.update((role, role) for role in CANONICAL_ROLES)


def _cursor_role_for_filename(filename: str) -> str | None:
    """Map a cursor file name to a canonical role, including common aliases."""
    path = Path(filename)
    # Native Windows packs use names such as link.cur for the pointer role;
    # their mapping must take precedence over Xcursor's default-link alias.
    if path.suffix.lower() in (".cur", ".ani"):
        role = map_windows_filename(filename)
        if role is not None:
            return role
    return _ROLE_BY_NAME.get(path.stem) or map_windows_filename(filename)


def cursor_role_for_filename(filename: str) -> str | None:
    """Public alias of :func:`_cursor_role_for_filename` for other modules."""
    return _cursor_role_for_filename(filename)


@dataclass(frozen=True)
class CursorFileGroup:
    """One distinct cursor image a pack offers, however many names alias it.

    Linux packs ship dozens of compatibility names (``left_ptr``, ``arrow``,
    ``X_cursor``, hash-named files, …) as symlinks/copies of the few images
    they really contain.  The preview shows one tile per group; ``members``
    keeps every alias so remapping a group can still rewrite all of them.
    """

    representative: str
    members: tuple[str, ...]
    role: str | None
    path: Path


# Canonical roles first (in scheme order), then the extra pin/person roles.
_GROUP_ROLE_ORDER: tuple[str, ...] = (*CANONICAL_ROLES, "pin", "person")


def _group_representative_rank(name: str, role: str | None) -> tuple[int, str]:
    """Preference order for a group's tile/selector name (lower is better)."""
    stem = Path(name).stem if Path(name).suffix.lower() in (".cur", ".ani") else name
    if role is not None:
        if stem == XCURSOR_ROLE_NAMES.get(role):
            return (0, name.lower())
        if stem == role:
            return (1, name.lower())
        aliases = SYMLINK_ALIASES.get(role, [])
        # The canonical Xcursor name is itself in the alias list for some
        # roles; SYMLINK_ALIASES orders by convention, honour it.
        for wanted in (stem, name):
            if wanted in aliases:
                return (2 + aliases.index(wanted), name.lower())
        if name in aliases:
            return (2 + aliases.index(name), name.lower())
    return (1_000, name.lower())


def group_cursor_files(
    cursor_files: Mapping[str, Path | tuple[Path, str]],
) -> list[CursorFileGroup]:
    """Collapse alias file names into one group per distinct cursor/role.

    Two names merge when they map to the same canonical role *or* resolve
    to the same file (a symlink alias of an otherwise unroled file), but
    never across two different known roles — a pack may legitimately show
    the same artwork for ``default`` and ``pointer`` as separate files.
    Groups are ordered by canonical role, then by representative name.
    """
    paths: dict[str, Path] = {}
    for name, value in cursor_files.items():
        paths[name] = Path(value[0] if isinstance(value, tuple) else value)

    parent: dict[str, str] = {name: name for name in paths}
    roles: dict[str, str | None] = {
        name: _cursor_role_for_filename(name) for name in paths
    }

    def find(name: str) -> str:
        root = name
        while parent[root] != root:
            root = parent[root]
        while parent[name] != root:
            parent[name], name = root, parent[name]
        return root

    root_roles: dict[str, str | None] = {name: roles[name] for name in paths}

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            return
        left_role, right_role = root_roles.get(left_root), root_roles.get(right_root)
        if left_role is not None and right_role is not None and left_role != right_role:
            return  # would merge two distinct roles; keep them apart
        parent[right_root] = left_root
        root_roles[left_root] = left_role or right_role

    by_role: dict[str, list[str]] = {}
    for name, role in roles.items():
        if role is not None:
            by_role.setdefault(role, []).append(name)
    for members in by_role.values():
        for other in members[1:]:
            union(members[0], other)

    by_resolved: dict[str, list[str]] = {}
    for name, path in paths.items():
        try:
            key = str(path.resolve())
        except OSError:
            key = str(Path(path).absolute())
        by_resolved.setdefault(key, []).append(name)
    for members in by_resolved.values():
        for other in members[1:]:
            union(members[0], other)

    grouped: dict[str, list[str]] = {}
    for name in paths:
        grouped.setdefault(find(name), []).append(name)

    groups: list[CursorFileGroup] = []
    for members in grouped.values():
        known_roles = {roles[m] for m in members if roles[m] is not None}
        role = next(iter(known_roles)) if len(known_roles) == 1 else None
        ordered = sorted(members, key=lambda m: _group_representative_rank(m, role))
        representative = ordered[0]
        groups.append(CursorFileGroup(
            representative=representative,
            members=tuple(sorted(members, key=str.lower)),
            role=role if role is not None else roles.get(representative),
            path=paths[representative],
        ))

    def order(group: CursorFileGroup) -> tuple[int, str, str]:
        role_index = (
            _GROUP_ROLE_ORDER.index(group.role)  # type: ignore[arg-type]
            if group.role in _GROUP_ROLE_ORDER
            else len(_GROUP_ROLE_ORDER)
        )
        return (role_index, group.representative.lower(), group.representative)

    return sorted(groups, key=order)


def get_system_theme_dirs() -> tuple[Path, ...]:
    # Flatpak can be explicitly enabled in tests/build environments; its host
    # icon mounts take precedence regardless of the interpreter host OS.
    if IS_FLATPAK:
        return FLATPAK_HOST_THEME_DIRS
    if sys.platform == "win32":
        return ()
    # NixOS, Guix and custom prefixes announce their icons in XDG_DATA_DIRS.
    extra = (
        Path(entry) / "icons"
        for entry in os.environ.get("XDG_DATA_DIRS", "").split(os.pathsep)
        if os.path.isabs(entry)
    )
    return tuple(dict.fromkeys([*SYSTEM_THEME_DIRS, *(path for path in extra if path.is_dir())]))


def get_user_theme_dirs() -> tuple[Path, ...]:
    if IS_FLATPAK:
        return (LOCAL_SHARE_THEMES,)
    if sys.platform == "win32":
        return (_windows_theme_dir(),)
    dirs = [LOCAL_SHARE_THEMES]
    if LEGACY_USER_THEMES.is_dir():
        dirs.append(LEGACY_USER_THEMES)
    return tuple(dirs)


def parse_xcursor(
    filepath: Path,
    preferred_size: int = 24,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> list[CursorFrame]:
    """Decode standard Xcursor images as ``(QImage, xhot, yhot, delay_ms)``.

    ``should_cancel`` is cooperative: preview workers use it to abandon stale
    decodes between frames instead of retaining a large queued/running task.
    """
    return decode_xcursor(filepath, preferred_size, should_cancel=should_cancel)[1]


def decode_xcursor(
    filepath: Path,
    preferred_size: int,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[int, list[CursorFrame]]:
    """The images that programs show at ``preferred_size``, with their nominal size.

    Like libXcursor this takes the nominal size that comes closest.  The images
    themselves are often larger, as they leave room for a shadow.

    Xcursor stores native-endian ARGB words, not PNG files.  PNG payloads are
    also accepted for compatibility with early Cursor Shuffle exports.
    Malformed/truncated chunks are ignored instead of causing huge allocations.
    """
    filepath = Path(filepath)
    if should_cancel is not None and should_cancel():
        return 0, []
    try:
        if filepath.stat().st_size > 64 * 1024 * 1024:
            return 0, []
        data = filepath.read_bytes()
    except OSError:
        return 0, []
    if len(data) < 28 or data[:4] != b"Xcur":
        return 0, []

    header_size, version, ntoc = struct.unpack_from("<III", data, 4)
    if header_size != 16 or version != 0x10000 or not 0 < ntoc <= 4096:
        return 0, []
    if 16 + ntoc * 12 > len(data):
        return 0, []

    entries = [struct.unpack_from("<III", data, 16 + index * 12) for index in range(ntoc)]
    positions = sorted(position for _ctype, _subtype, position in entries)
    by_size: dict[int, list[int]] = {}
    for ctype, nominal, position in entries:
        if ctype == 0xFFFD0002 and position >= 16 + ntoc * 12:
            by_size.setdefault(nominal, []).append(position)
    # The next best size only counts if a file is damaged.
    for nominal in sorted(by_size, key=lambda size: abs(size - preferred_size)):
        frames: list[CursorFrame] = []
        for position in by_size[nominal]:
            if should_cancel is not None and should_cancel():
                return 0, []
            end = next((item for item in positions if item > position), len(data))
            frame = _decode_xcursor_image(data[position:end], nominal)
            if frame is not None:
                frames.append(frame)
        if frames:
            return nominal, frames
    return 0, []


def _decode_xcursor_image(chunk: bytes, nominal: int) -> CursorFrame | None:
    from PySide6.QtGui import QImage

    if len(chunk) < 36:
        return None
    header, ctype, subtype, version, width, height, xhot, yhot, delay = struct.unpack_from("<IIIIIIIII", chunk)
    # Xcursor's first image-chunk field is the 36-byte header size, not
    # the total chunk size.  Pixel bytes are width * height * 4.
    if header != 36 or ctype != 0xFFFD0002 or subtype != nominal or version != 1:
        return None
    if not (0 < width <= 4096 and 0 < height <= 4096) or width * height > 16_000_000:
        return None
    if xhot > width or yhot > height:
        return None
    payload = chunk[header:]
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        # Compatibility with early non-standard Cursor Shuffle exports.
        image = QImage.fromData(payload)
    else:
        required = width * height * 4
        if len(payload) < required:
            return None
        pixels = payload[:required]
        if sys.byteorder != "little":
            pixels = b"".join(pixels[offset:offset + 4][::-1] for offset in range(0, required, 4))
        # Xcursor stores premultiplied ARGB pixels.
        image = QImage(pixels, width, height, width * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
    if image.isNull():
        return None
    return image, int(xhot), int(yhot), max(25, int(delay) or 60)


def parse_xcursor_images(
    filepath: Path,
    preferred_size: int = 24,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> list[CursorFrame]:
    """Decode a cursor file for the preview, including native Windows files."""
    filepath = Path(filepath)
    if should_cancel is not None and should_cancel():
        return []
    if filepath.suffix.lower() in (".cur", ".ani"):
        from cursor_shuffle.cursors.cur_image import parse_windows_cursor

        frames = parse_windows_cursor(filepath, preferred_size)
        return [] if should_cancel is not None and should_cancel() else frames
    if should_cancel is None:
        return parse_xcursor(filepath, preferred_size)
    return parse_xcursor(filepath, preferred_size, should_cancel=should_cancel)


def _index_theme_values(index_file: Path) -> dict[str, str]:
    """The entries of ``[Icon Theme]``, with lower-case keys; raises OSError."""
    values: dict[str, str] = {}
    section = ""
    for line in index_file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.lower()
        # Programs that only look for cursors do not mind a missing section.
        elif "=" in line and not line.startswith(("#", ";")) and section in ("", "[icon theme]"):
            key, value = line.split("=", 1)
            values[key.strip().lower()] = value.strip()
    return values


def _parent_themes(inherits: str) -> list[Path]:
    """The installed themes that an ``Inherits`` value names, in the order programs try them."""
    roots = (*get_user_theme_dirs(), *get_system_theme_dirs())
    parents: list[Path] = []
    for part in re.split("[,;]", inherits):
        # Spaces separate names, too, unless a theme has one in its name.
        for name in dict.fromkeys((part.strip(), *part.split())):
            found = [root / name for root in roots if name and (root / name / "cursors").is_dir()]
            parents += found
            if found and name == part.strip():
                break
    return parents


def load_theme_info(theme_dir: Path, *, include_missing: bool = True) -> dict[str, Any] | None:
    """Load metadata shared by Xcursor and native Windows cursor themes.

    ``include_missing=False`` is used by cursor-resolution hot paths; library
    scans keep the default and attach the complete missing-role metadata.
    """
    theme_dir = Path(theme_dir)
    if theme_dir.name == "default":
        return None
    index_file = theme_dir / "index.theme"
    cursors_dir = theme_dir / "cursors"
    if not cursors_dir.is_dir():
        return None
    named = index_file.is_file()
    try:
        values = _index_theme_values(index_file) if named else {}
        cursor_files = {
            entry.name
            for entry in cursors_dir.iterdir()
            if not entry.name.startswith(".") and (entry.is_file() or entry.is_symlink())
        }
    except OSError:
        return None
    if not named and not cursor_files:
        return None  # programs do without index.theme, but not without cursors
    platform = values.get("platform", "").lower()
    cursor_format = values.get("cursorformat", "").lower()
    theme_format = "windows" if platform == "windows" or cursor_format in ("cur-ani", "windows", "cur", "ani") else "xcursor"
    customized = values.get("x-cursorshuffle-customized", "").lower() in ("true", "1", "yes")
    customized = (
        customized
        or theme_dir.name.startswith(("CursorShuffle-", "CursorShuffleMixed-"))
        or any((theme_dir / marker).is_file() for marker in CUSTOM_THEME_MARKERS)
    )
    is_user = any(theme_dir == root or root in theme_dir.parents for root in get_user_theme_dirs())
    info: dict[str, Any] = {
        "id": theme_dir.name,
        "name": values.get("name") or theme_dir.name,
        "comment": values.get("comment", ""),
        # Keep the public theme record path string-compatible with the release
        # implementation and Qt APIs such as QUrl.fromLocalFile().
        "path": str(theme_dir),
        "cursors_dir": cursors_dir,
        "inherits": values.get("inherits", ""),
        "example": values.get("example", ""),
        "cursor_files": cursor_files,
        "count": len(cursor_files),
        "user": is_user,
        "hidden": values.get("hidden", "").lower() in ("true", "1", "yes"),
        "customized": customized,
        "custom": customized,
        "format": theme_format,
        "platform": platform or ("windows" if theme_format == "windows" else "linux"),
    }
    if include_missing:
        missing_roles = missing_cursor_roles(theme_dir)
        info["missing_roles"] = missing_roles
        info["missing"] = bool(missing_roles)
    return info


# Folders in which projects build or keep their theme: they do not name it.
_BUILD_FOLDER = re.compile(r"(dist|build|out(put)?|src|themes?|linux|x11|x?cursors?)([-_. ].*)?", re.IGNORECASE)


def theme_folder_name(theme_dir: Path) -> str:
    """What to call the folder of an imported theme: the same or, if that says nothing, the theme's name."""
    name = Path(theme_dir).name
    info = load_theme_info(theme_dir, include_missing=False) if _BUILD_FOLDER.fullmatch(name) else None
    return theme_dirname(info["name"], name) if info else name


# Throwaway themes generated for the click-driven desktop preview.  They live
# in the user theme directory (Xcursor only resolves names from the search
# path) but must never show up in the library or a shuffle pool.
PREVIEW_THEME_PREFIX = "CursorShufflePreview-"


def is_preview_theme_id(theme_id: object) -> bool:
    """True for the transient desktop-preview themes this app generates."""
    return str(theme_id or "").startswith(PREVIEW_THEME_PREFIX)


def _iter_theme_dirs(base: Path):
    if not base.is_dir():
        return
    try:
        children = sorted(base.iterdir(), key=lambda path: path.name.lower())
    except OSError:
        return
    for theme_dir in children:
        # Also through links, which is how NixOS and dotfile managers install themes.
        if theme_dir.is_dir():
            yield theme_dir


def scan_themes(
    include_custom: bool = True, *, theme_id: str | None = None
) -> list[dict[str, Any]]:
    """Scan platform-appropriate system and user theme directories.

    ``theme_id`` limits the work to that one theme (same override rules) and
    leaves out the missing-role report, for callers that only need its path.
    """
    themes: dict[str, dict[str, Any]] = {}
    sources = [(path, False) for path in get_system_theme_dirs()]
    sources.extend((path, True) for path in get_user_theme_dirs())
    for base, user in sources:
        for theme_dir in _iter_theme_dirs(base):
            if theme_id is not None and theme_dir.name != theme_id:
                continue
            if is_preview_theme_id(theme_dir.name):
                # Transient desktop-preview artifact, never a library entry.
                continue
            info = load_theme_info(theme_dir, include_missing=theme_id is None)
            # What the user has installed is meant to be seen.
            if not info or (info["hidden"] and not user):
                continue
            if not include_custom and info.get("customized"):
                continue
            info["user"] = user
            # Of themes with the same ID, programs take the user's, and the first of those.
            if info["id"] not in themes or (user and not themes[info["id"]]["user"]):
                themes[info["id"]] = info
    return sorted(themes.values(), key=lambda theme: (not theme.get("user", False), theme["name"].lower()))


def resolve_theme_inheritance_chain(theme_path: Path, max_depth: int = 5) -> list[Path]:
    """Resolve theme directory followed by parent theme directories from Inherits=."""
    chain: list[Path] = []
    visited: set[str] = set()
    queue: list[Path] = [Path(theme_path)]

    while queue and len(chain) < max_depth:
        curr = queue.pop(0)
        key = curr.name
        if key in visited or not curr.is_dir():
            continue
        visited.add(key)
        chain.append(curr)

        try:
            values = _index_theme_values(curr / "index.theme")
        except OSError:
            continue
        queue.extend(_parent_themes(values.get("inherits", "")))

    return chain


def missing_cursor_roles(theme_dir: Path) -> list[str]:
    """Return canonical roles not supplied by a theme or its ancestors.

    A pack is not considered incomplete merely because it uses a conventional
    alias (for example ``left_ptr`` or ``xterm``) or inherits a role from its
    parent.  The check is name-based and does not decode cursor images, so it
    is safe to run while scanning the library in a worker thread.
    """
    found: set[str] = set()
    for theme_dir in resolve_theme_inheritance_chain(Path(theme_dir)):
        try:
            with os.scandir(theme_dir / "cursors") as entries:
                for entry in entries:
                    role = _cursor_role_for_filename(entry.name)
                    # Only touch the disk for a role that is still missing.
                    if role is None or role in found:
                        continue
                    try:
                        if entry.is_file():
                            found.add(role)
                    except OSError:
                        continue
        except OSError:
            continue
    return [role for role in CANONICAL_ROLES if role not in found]


def find_cursor_file(theme_dir: Path, role: str, _visited: set[Path] | None = None) -> Path | None:
    """Find a role file, following safe aliases and theme inheritance."""
    theme_dir = Path(theme_dir)
    if not role or Path(role).name != role or "/" in role or "\\" in role:
        return None
    try:
        resolved_root = theme_dir.resolve()
    except OSError:
        return None
    visited = set() if _visited is None else _visited
    if resolved_root in visited:
        return None
    visited.add(resolved_root)
    cursors_dir = theme_dir / "cursors"
    if not cursors_dir.is_dir():
        return None

    candidates = [cursors_dir / name for name in _ROLE_NAMES.get(role, (role,))]
    candidates.extend(cursors_dir / f"{role}{suffix}" for suffix in (".cur", ".ani"))
    for candidate in candidates:
        if not candidate.is_file():
            continue
        if candidate.is_symlink():
            try:
                if not candidate.resolve().is_relative_to(resolved_root):
                    continue
            except OSError:
                continue
        return candidate

    # Native imports may use canonical role names with different suffixes.
    try:
        entries = sorted(cursors_dir.iterdir(), key=lambda path: path.name.lower())
    except OSError:
        entries = []
    if entries and any(entry.suffix.lower() in (".cur", ".ani") for entry in entries):
        for entry in entries:
            if entry.is_file() and map_windows_filename(entry.name) == role:
                return entry

    info = load_theme_info(theme_dir, include_missing=False)
    for parent in _parent_themes(info["inherits"]) if info else ():
        found = find_cursor_file(parent, role, visited)
        if found is not None:
            return found
    return None


def extract_preview_frames(
    theme_dir: Path,
    role: str,
    preferred_size: int = 24,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> list[CursorFrame]:
    if should_cancel is not None and should_cancel():
        return []
    cursor_file = find_cursor_file(Path(theme_dir), role)
    if cursor_file is None or (should_cancel is not None and should_cancel()):
        return []
    if cursor_file.suffix.lower() in (".cur", ".ani"):
        from cursor_shuffle.cursors.cur_image import parse_windows_cursor

        frames = parse_windows_cursor(cursor_file, preferred_size)
    elif should_cancel is None:
        frames = parse_xcursor(cursor_file, preferred_size)
    else:
        frames = parse_xcursor(cursor_file, preferred_size, should_cancel=should_cancel)
    if should_cancel is not None and should_cancel():
        return []
    return frames


def validate_internal_symlinks(theme_dir: Path) -> bool:
    """Raise ``ValueError`` for root/external/broken links; return True if safe."""
    theme_dir = Path(theme_dir)
    cursors_dir = theme_dir / "cursors"
    if theme_dir.is_symlink():
        raise ValueError(f"Theme root must not be a symlink: {theme_dir}")
    if not cursors_dir.is_dir():
        raise ValueError(f"Theme has no cursors directory: {theme_dir}")
    root = theme_dir.resolve()
    for entry in cursors_dir.iterdir():
        if not entry.is_symlink():
            continue
        try:
            target = entry.resolve(strict=True)
        except OSError as exc:
            raise ValueError(f"Broken cursor symlink: {entry}") from exc
        if not target.is_relative_to(root):
            raise ValueError(f"Cursor symlink escapes theme: {entry}")
    return True


def _thumbnail_source(theme_dir: Path) -> Path | None:
    return find_cursor_file(Path(theme_dir), "default")


# --- Bounded LRU caches used by previews and library thumbnails ----------
# A count limit alone is not enough: a single Xcursor can contain very large
# images.  Keep both an entry limit and an approximate byte budget so a few
# high-resolution packs cannot retain gigabytes of QImage data.
_CACHE_LOCK = threading.Lock()
_THUMBNAIL_CACHE: OrderedDict[tuple[str, int, int], QIcon] = OrderedDict()
_THUMBNAIL_IMAGE_CACHE: OrderedDict[tuple[str, int, int], QImage] = OrderedDict()
_FRAME_CACHE: OrderedDict[str, list[tuple[QImage, int, int, int]]] = OrderedDict()
_THUMBNAIL_LIMIT = 128
_THUMBNAIL_IMAGE_LIMIT = 128
_FRAME_CACHE_LIMIT = 384
_THUMBNAIL_BYTE_LIMIT = 8 * 1024 * 1024
_FRAME_BYTE_LIMIT = 32 * 1024 * 1024


def _image_bytes(image: "QImage") -> int:
    try:
        return max(0, int(image.sizeInBytes()))
    except (AttributeError, TypeError, ValueError):
        return max(0, image.width() * image.height() * 4)


def _frames_bytes(frames: list[CursorFrame]) -> int:
    return sum(_image_bytes(frame[0]) for frame in frames)


def _cache_key_path(key: object) -> Path:
    # Thumbnail keys are tuples; frame keys are "path|mtime|size|preferred".
    value = str(key[0] if isinstance(key, tuple) else key).split("|", 1)[0]
    return Path(value).absolute()


def _evict_theme_cache_locked(theme_dir: Path) -> None:
    root = Path(theme_dir).absolute()
    for cache in (_THUMBNAIL_CACHE, _THUMBNAIL_IMAGE_CACHE, _FRAME_CACHE):
        for key in list(cache):
            try:
                path = _cache_key_path(key)
            except (OSError, TypeError, ValueError):
                continue
            if path == root or root in path.parents:
                # The three caches use different key types; mypy cannot unify them.
                cache.pop(key, None)  # type: ignore[call-overload]


def evict_theme_cache(theme_dir: Path) -> None:
    """Drop cached images belonging to a replaced/generated theme directory."""
    with _CACHE_LOCK:
        _evict_theme_cache_locked(Path(theme_dir))


def _trim_frame_cache(incoming_bytes: int) -> bool:
    if incoming_bytes > _FRAME_BYTE_LIMIT:
        return False
    total = sum(_frames_bytes(frames) for frames in _FRAME_CACHE.values())
    while _FRAME_CACHE and (
        len(_FRAME_CACHE) >= _FRAME_CACHE_LIMIT or total + incoming_bytes > _FRAME_BYTE_LIMIT
    ):
        _old_key, old_frames = _FRAME_CACHE.popitem(last=False)
        total -= _frames_bytes(old_frames)
    return True


def _trim_thumbnail_images(incoming_bytes: int) -> bool:
    if incoming_bytes > _THUMBNAIL_BYTE_LIMIT:
        return False
    total = sum(_image_bytes(image) for image in _THUMBNAIL_IMAGE_CACHE.values())
    while _THUMBNAIL_IMAGE_CACHE and (
        len(_THUMBNAIL_IMAGE_CACHE) >= _THUMBNAIL_IMAGE_LIMIT
        or total + incoming_bytes > _THUMBNAIL_BYTE_LIMIT
    ):
        _old_key, old_image = _THUMBNAIL_IMAGE_CACHE.popitem(last=False)
        total -= _image_bytes(old_image)
    return True


def get_thumbnail_if_cached(theme_dir: Path, preferred_size: int = 24) -> "QIcon | None":
    """Non-blocking thumbnail lookup on the GUI thread; None on cache miss."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPixmap

    theme_dir = Path(theme_dir)
    cursor_file = _thumbnail_source(theme_dir)
    if cursor_file is None:
        return None
    try:
        mtime_ns = cursor_file.stat().st_mtime_ns
    except OSError:
        return None
    key = (str(cursor_file), mtime_ns, preferred_size)
    with _CACHE_LOCK:
        icon = _THUMBNAIL_CACHE.get(key)
        if icon is not None:
            _THUMBNAIL_CACHE.move_to_end(key)
            return icon
        image = _THUMBNAIL_IMAGE_CACHE.get(key)
        if image is not None:
            _THUMBNAIL_IMAGE_CACHE.move_to_end(key)
    if image is None:
        return None
    pixmap = QPixmap.fromImage(image).scaled(
        preferred_size,
        preferred_size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    if pixmap.isNull():
        return None
    pixmap.setDevicePixelRatio(1.0)
    icon = QIcon(pixmap)
    with _CACHE_LOCK:
        _THUMBNAIL_CACHE[key] = icon
        _THUMBNAIL_CACHE.move_to_end(key)
        while len(_THUMBNAIL_CACHE) > _THUMBNAIL_LIMIT:
            _THUMBNAIL_CACHE.popitem(last=False)
    return icon


def prime_thumbnail_cache(
    theme_dir: Path,
    preferred_size: int = 24,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> bool:
    """Decode and cache a small thumbnail QImage on a worker thread."""
    from PySide6.QtCore import Qt

    if should_cancel is not None and should_cancel():
        return False
    theme_dir = Path(theme_dir)
    cursor_file = _thumbnail_source(theme_dir)
    if cursor_file is None or (should_cancel is not None and should_cancel()):
        return False
    try:
        mtime_ns = cursor_file.stat().st_mtime_ns
    except OSError:
        return False
    key = (str(cursor_file), mtime_ns, preferred_size)
    with _CACHE_LOCK:
        if key in _THUMBNAIL_IMAGE_CACHE or key in _THUMBNAIL_CACHE:
            return True
    if should_cancel is None:
        frames = extract_preview_frames(theme_dir, "default", preferred_size)
    else:
        frames = extract_preview_frames(
            theme_dir, "default", preferred_size, should_cancel=should_cancel
        )
    if not frames or (should_cancel is not None and should_cancel()):
        return False
    # Store a small image, not the original multi-megapixel cursor frame.
    thumbnail = frames[0][0].scaled(
        preferred_size,
        preferred_size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    if thumbnail.isNull():
        return False
    incoming_bytes = _image_bytes(thumbnail)
    with _CACHE_LOCK:
        if key in _THUMBNAIL_IMAGE_CACHE or key in _THUMBNAIL_CACHE:
            return True
        # A file can be replaced in place; do not retain older thumbnail versions.
        for old_key in list(_THUMBNAIL_IMAGE_CACHE):
            if _cache_key_path(old_key) == cursor_file.absolute():
                _THUMBNAIL_IMAGE_CACHE.pop(old_key, None)
        for old_key in list(_THUMBNAIL_CACHE):
            if _cache_key_path(old_key) == cursor_file.absolute():
                _THUMBNAIL_CACHE.pop(old_key, None)
        if _trim_thumbnail_images(incoming_bytes):
            _THUMBNAIL_IMAGE_CACHE[key] = thumbnail
            _THUMBNAIL_IMAGE_CACHE.move_to_end(key)
    return True


def _image_frame_key(cursor_path: Path, preferred_size: int) -> str | None:
    try:
        st = cursor_path.stat()
    except OSError:
        return None
    return f"{cursor_path}|{st.st_mtime_ns}|{st.st_size}|{preferred_size}"


def get_cached_xcursor_images(
    cursor_path: Path,
    preferred_size: int = 32,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> list[tuple["QImage", int, int, int]]:
    """LRU-cached, cancellation-aware variant of :func:`parse_xcursor_images`."""
    if should_cancel is not None and should_cancel():
        return []
    cursor_path = Path(cursor_path)
    key = _image_frame_key(cursor_path, preferred_size)
    if key is not None:
        with _CACHE_LOCK:
            hit = _FRAME_CACHE.get(key)
            if hit is not None:
                _FRAME_CACHE.move_to_end(key)
                return list(hit)
    if should_cancel is None:
        frames = parse_xcursor_images(cursor_path, preferred_size)
    else:
        frames = parse_xcursor_images(cursor_path, preferred_size, should_cancel=should_cancel)
    if should_cancel is not None and should_cancel():
        return []
    if key is not None and frames:
        incoming_bytes = _frames_bytes(frames)
        with _CACHE_LOCK:
            # Another worker may have completed the same decode while this one ran.
            hit = _FRAME_CACHE.get(key)
            if hit is not None:
                _FRAME_CACHE.move_to_end(key)
                return list(hit)
            if _trim_frame_cache(incoming_bytes):
                _FRAME_CACHE[key] = frames
                _FRAME_CACHE.move_to_end(key)
    return frames
