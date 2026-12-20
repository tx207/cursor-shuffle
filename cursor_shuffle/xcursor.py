"""Cross-platform theme discovery and Xcursor image decoding.

Linux themes use the standard Xcursor raw-ARGB representation.  Windows
 themes created by Cursor Shuffle use the same ``index.theme``/``cursors``
layout, but contain native ``.cur``/``.ani`` files; those are decoded by
:mod:`cursor_shuffle.windows_cursor` when previews are requested.
"""

from __future__ import annotations

import os
import struct
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

# Qt GUI classes are imported inside the decoding helpers: theme discovery,
# backup, and restore must stay importable without the Qt GUI libraries.
if TYPE_CHECKING:  # pragma: no cover - typing only
    from PySide6.QtGui import QIcon, QImage

from . import APP_ID
from .randomizer import CANONICAL_ROLES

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
    local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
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
_ROLE_ALIASES = {
    "default": ("left_ptr", "arrow"),
    "pointer": ("hand", "hand2", "pointing_hand"),
    "wait": ("watch",),
    "text": ("xterm", "ibeam"),
    "fleur": ("move", "size_all"),
}


def _role_alias_names(role: str) -> tuple[str, ...]:
    """Return canonical names plus the aliases used by Xcursor/Windows packs."""
    names = [role, *_ROLE_ALIASES.get(role, ())]
    # Import lazily: windows_cursor imports CANONICAL_ROLES from randomizer,
    # while this module is imported by several theme-generation paths.
    try:
        from .windows_cursor import SYMLINK_ALIASES

        names.extend(SYMLINK_ALIASES.get(role, ()))
    except ImportError:  # pragma: no cover - only for unusual partial imports
        pass
    return tuple(dict.fromkeys(names))


def _cursor_role_for_filename(filename: str) -> str | None:
    """Map a cursor file name to a canonical role, including common aliases."""
    path = Path(filename)
    stem = path.stem
    map_windows_filename: Callable[[str], str | None] | None
    try:
        from .windows_cursor import map_windows_filename
    except ImportError:  # pragma: no cover - only for unusual partial imports
        map_windows_filename = None

    # Native Windows packs use names such as link.cur for the pointer role;
    # their mapping must take precedence over Xcursor's default-link alias.
    windows_role = None
    if map_windows_filename is not None and path.suffix.lower() in (".cur", ".ani"):
        windows_role = map_windows_filename(filename)
        if windows_role is not None:
            return windows_role
    if stem in CANONICAL_ROLES:
        return stem
    for role in CANONICAL_ROLES:
        if stem in _role_alias_names(role):
            return role
    return windows_role or (map_windows_filename(filename) if map_windows_filename else None)


def get_system_theme_dirs() -> tuple[Path, ...]:
    # Flatpak can be explicitly enabled in tests/build environments; its host
    # icon mounts take precedence regardless of the interpreter host OS.
    if IS_FLATPAK:
        return FLATPAK_HOST_THEME_DIRS
    if sys.platform == "win32":
        return ()
    return SYSTEM_THEME_DIRS


def get_user_theme_dirs() -> tuple[Path, ...]:
    if IS_FLATPAK:
        return (LOCAL_SHARE_THEMES,)
    if sys.platform == "win32":
        return (_windows_theme_dir(),)
    dirs = [LOCAL_SHARE_THEMES]
    if LEGACY_USER_THEMES.is_dir():
        dirs.append(LEGACY_USER_THEMES)
    return tuple(dirs)


def image_to_png_bytes(image: "QImage") -> bytes:
    """Encode a QImage as PNG for Qt/SVG consumers."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        if not image.save(buffer, "PNG"):
            return b""
        return bytes(data)
    finally:
        buffer.close()


def parse_xcursor(
    filepath: Path,
    preferred_size: int = 24,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> list[CursorFrame]:
    """Decode standard Xcursor images as ``(QImage, xhot, yhot, delay_ms)``.

    ``should_cancel`` is cooperative: preview workers use it to abandon stale
    decodes between frames instead of retaining a large queued/running task.

    Xcursor stores native-endian ARGB words, not PNG files.  PNG payloads are
    also accepted for compatibility with early Cursor Shuffle exports.
    Malformed/truncated chunks are ignored instead of causing huge allocations.
    """
    from PySide6.QtGui import QImage

    filepath = Path(filepath)
    if should_cancel is not None and should_cancel():
        return []
    try:
        if filepath.stat().st_size > 64 * 1024 * 1024:
            return []
        data = filepath.read_bytes()
    except OSError:
        return []
    if len(data) < 28 or data[:4] != b"Xcur":
        return []

    header_size, version, ntoc = struct.unpack_from("<III", data, 4)
    if header_size != 16 or version != 0x10000 or not 0 < ntoc <= 4096:
        return []
    if 16 + ntoc * 12 > len(data):
        return []

    entries = [struct.unpack_from("<III", data, 16 + index * 12) for index in range(ntoc)]
    positions = sorted(position for _ctype, _subtype, position in entries)
    frames: list[CursorFrame] = []
    for ctype, toc_subtype, position in entries:
        if should_cancel is not None and should_cancel():
            return []
        if ctype != 0xFFFD0002 or position < 16 + ntoc * 12 or position + 36 > len(data):
            continue
        try:
            chunk_header, chunk_type, chunk_subtype, chunk_version, width, height, xhot, yhot, delay = \
                struct.unpack_from("<IIIIIIIII", data, position)
        except struct.error:
            continue
        # Xcursor's first image-chunk field is the 36-byte header size, not
        # the total chunk size.  Pixel bytes are width * height * 4.
        if (
            chunk_header != 36
            or chunk_type != ctype
            or chunk_subtype != toc_subtype
            or chunk_version != 1
        ):
            continue
        if not (0 < width <= 4096 and 0 < height <= 4096) or width * height > 16_000_000:
            continue
        if xhot > width or yhot > height:
            continue

        section_end = next((item for item in positions if item > position), len(data))
        payload_start = position + chunk_header
        payload = data[payload_start:section_end]
        image = QImage()
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            # Compatibility with early non-standard Cursor Shuffle exports.
            image = QImage.fromData(payload)
        else:
            required = width * height * 4
            if len(payload) < required:
                continue
            pixels = payload[:required]
            if sys.byteorder != "little":
                pixels = b"".join(pixels[offset:offset + 4][::-1] for offset in range(0, required, 4))
            # Xcursor stores premultiplied ARGB pixels.
            image = QImage(pixels, width, height, width * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
        if image.isNull():
            continue
        frames.append((image, int(xhot), int(yhot), max(25, int(delay) or 60)))

    if frames and preferred_size > 0:
        sizes = {frame[0].width() for frame in frames}
        best_size = min(sizes, key=lambda s: (abs(s - preferred_size), -s))
        frames = [frame for frame in frames if frame[0].width() == best_size]
    return frames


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
        from .cur_image import parse_windows_cursor

        frames = parse_windows_cursor(filepath, preferred_size)
        return [] if should_cancel is not None and should_cancel() else frames
    if should_cancel is None:
        return parse_xcursor(filepath, preferred_size)
    return parse_xcursor(filepath, preferred_size, should_cancel=should_cancel)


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
    if not index_file.is_file() or not cursors_dir.is_dir():
        return None
    try:
        content = index_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    values: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip().lower()] = value.strip()
    if values.get("hidden", "").lower() in ("true", "1", "yes"):
        return None

    try:
        cursor_files = {
            entry.name
            for entry in cursors_dir.iterdir()
            if not entry.name.startswith(".") and (entry.is_file() or entry.is_symlink())
        }
    except OSError:
        return None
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
        "name": values.get("name", theme_dir.name),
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
        if theme_dir.is_symlink() or not theme_dir.is_dir():
            continue
        yield theme_dir


def scan_themes(include_custom: bool = True) -> list[dict[str, Any]]:
    """Scan platform-appropriate system and user theme directories."""
    themes: dict[str, dict[str, Any]] = {}
    sources = [(path, False) for path in get_system_theme_dirs()]
    sources.extend((path, True) for path in get_user_theme_dirs())
    for base, user in sources:
        for theme_dir in _iter_theme_dirs(base):
            if is_preview_theme_id(theme_dir.name):
                # Transient desktop-preview artifact, never a library entry.
                continue
            info = load_theme_info(theme_dir)
            if not info:
                continue
            if not include_custom and info.get("customized"):
                continue
            info["user"] = user
            # User themes override system themes with the same ID.
            if user or info["id"] not in themes:
                themes[info["id"]] = info
    return sorted(themes.values(), key=lambda theme: (not theme.get("user", False), theme["name"].lower()))


def resolve_theme_inheritance_chain(theme_path: Path, max_depth: int = 5) -> list[Path]:
    """Resolve theme directory followed by parent theme directories from Inherits=."""
    search_roots = [*get_user_theme_dirs(), *get_system_theme_dirs()]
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

        idx = curr / "index.theme"
        if not idx.is_file():
            continue
        inherits_raw = ""
        section = ""
        try:
            for line in idx.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if s.startswith("["):
                    section = s
                elif "=" in s and section == "[Icon Theme]":
                    k, v = s.split("=", 1)
                    if k.strip().lower() == "inherits":
                        inherits_raw = v.strip()
                        break
        except OSError:
            pass

        for parent_id in [x.strip() for x in inherits_raw.replace(";", ",").split(",") if x.strip()]:
            if parent_id in visited:
                continue
            for root in search_roots:
                cand = root / parent_id
                if (cand / "cursors").is_dir():
                    queue.append(cand)
                    break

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
        cursors_dir = theme_dir / "cursors"
        if not cursors_dir.is_dir():
            continue
        try:
            entries = sorted(cursors_dir.iterdir(), key=lambda path: path.name.lower())
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_file():
                    continue
            except OSError:
                continue
            role = _cursor_role_for_filename(entry.name)
            if role is not None:
                found.add(role)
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

    names = _role_alias_names(role)
    candidates = [cursors_dir / name for name in names]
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
        from .windows_cursor import map_windows_filename

        for entry in entries:
            if entry.is_file() and map_windows_filename(entry.name) == role:
                return entry

    info = load_theme_info(theme_dir, include_missing=False)
    if info:
        for parent_id in (
            part.strip()
            for part in info.get("inherits", "").replace(";", ",").split(",")
            if part.strip()
        ):
            if not parent_id:
                continue
            for base in (*get_user_theme_dirs(), *get_system_theme_dirs()):
                parent = base / parent_id
                if parent.is_dir():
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
        from .cur_image import parse_windows_cursor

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
