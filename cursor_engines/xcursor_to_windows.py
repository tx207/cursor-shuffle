"""Xcursor → Windows ``.cur``/``.ani`` conversion engine.

This is the reverse of :mod:`cursor_engines.windows_to_xcursor`: it reads a
Linux Xcursor theme (or a single Xcursor file) and writes a Windows cursor
pack whose files follow the classic Windows scheme slots (``Arrow.cur``,
``Hand.cur``, ``AppStarting.ani``, …), plus an ``install.inf`` describing the
scheme and an ``index.theme`` with ``Platform=Windows`` so Cursor Shuffle
itself can install the result back.

Static cursors become ``.cur`` (one ICONDIR entry per size), animated ones
become ``.ani`` (RIFF/ACON with a ``fram`` LIST, ``seq`` and ``rate`` chunks).
Images larger than 256 px cannot be named in a CUR directory, so the theme
converter skips those sizes (with a warning) instead of failing the pack.

Import it from the repository root (or anywhere after installing the
project)::

    from cursor_engines.xcursor_to_windows import convert_xcursor_theme_to_windows

    result = convert_xcursor_theme_to_windows("MyTheme", "installed-themes")
    print(result.theme_path, result.roles_found, result.warnings)
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import sys
import tempfile
from pathlib import Path

from cursor_engines.wincursor import CursorFormatError, read_xcursor
from cursor_engines.wincursor.models import AnimFrame, CursorBitmap, DecodedCursor
from cursor_engines.windows_pack import (
    CANONICAL_ROLES,
    SYMLINK_ALIASES,
    WindowsImportResult,
    install_theme,
    map_windows_filename,
    theme_dirname,
)

__all__ = [
    "WINDOWS_ROLE_SLOTS",
    "convert_xcursor_file_to_windows",
    "convert_xcursor_theme_to_windows",
    "encode_ani",
    "encode_cur",
    "encode_windows_cursor",
]

#: Internal role -> classic Windows scheme slot (the order install.inf lists).
WINDOWS_ROLE_SLOTS: tuple[tuple[str, str], ...] = (
    ("default", "Arrow"),
    ("help", "Help"),
    ("progress", "AppStarting"),
    ("wait", "Wait"),
    ("crosshair", "Crosshair"),
    ("text", "IBeam"),
    ("pencil", "NWPen"),
    ("not-allowed", "No"),
    ("size_ver", "SizeNS"),
    ("size_hor", "SizeWE"),
    ("size_fdiag", "SizeNWSE"),
    ("size_bdiag", "SizeNESW"),
    ("fleur", "SizeAll"),
    ("up-arrow", "UpArrow"),
    ("pointer", "Hand"),
    ("pin", "Pin"),
    ("person", "Person"),
)
_ROLE_TO_SLOT = dict(WINDOWS_ROLE_SLOTS)

#: A CUR directory names sizes with one byte (0 means 256), which caps images.
_MAX_WINDOWS_DIMENSION = 256


# ---------------------------------------------------------------------------
# CUR / ANI encoding
# ---------------------------------------------------------------------------

def _encode_dib(bitmap: CursorBitmap) -> bytes:
    """One 32-bpp DIB (BITMAPINFOHEADER + XOR BGRA + empty AND mask)."""
    width, height = bitmap.width, bitmap.height
    if not (1 <= width <= _MAX_WINDOWS_DIMENSION and 1 <= height <= _MAX_WINDOWS_DIMENSION):
        raise CursorFormatError(
            f"Windows cursors hold at most {_MAX_WINDOWS_DIMENSION} px per side, got {width}x{height}"
        )
    if len(bitmap.rgba) != width * height * 4:
        raise CursorFormatError("Invalid output cursor image")
    xor = bytearray(width * height * 4)
    for y in range(height):  # DIB rows are stored bottom-up
        src = y * width * 4
        dst = (height - 1 - y) * width * 4
        row = bitmap.rgba[src:src + width * 4]
        xor[dst:dst + width * 4:4] = row[2::4]  # B
        xor[dst + 1:dst + width * 4:4] = row[1::4]  # G
        xor[dst + 2:dst + width * 4:4] = row[0::4]  # R
        xor[dst + 3:dst + width * 4:4] = row[3::4]  # A
    and_mask = bytes(((width + 31) // 32) * 4 * height)
    header = struct.pack(
        "<IiiHHIIiiII", 40, width, height * 2, 1, 32, 0, len(xor) + len(and_mask), 0, 0, 0, 0
    )
    return header + bytes(xor) + and_mask


def _encode_cur_images(images: list[CursorBitmap]) -> bytes:
    """A complete ``.cur`` blob holding every size of one frame."""
    unique: dict[tuple[int, int], CursorBitmap] = {}
    for image in images:
        unique.setdefault((image.width, image.height), image)
    ordered = [unique[size] for size in sorted(unique)]
    if not ordered:
        raise CursorFormatError("Cursor frame has no images")
    blobs = [_encode_dib(image) for image in ordered]
    offset = 6 + 16 * len(ordered)
    directory = bytearray(struct.pack("<HHH", 0, 2, len(ordered)))
    for image, blob in zip(ordered, blobs):
        directory.extend(struct.pack(
            "<BBBBHHII",
            image.width % 256, image.height % 256, 0, 0,
            image.xhot, image.yhot, len(blob), offset,
        ))
        offset += len(blob)
    return bytes(directory) + b"".join(blobs)


def encode_cur(cursor: DecodedCursor) -> bytes:
    """Encode a single-frame decoded cursor as ``.cur`` bytes."""
    if len(cursor.frames) != 1:
        raise CursorFormatError("A .cur file holds exactly one frame; use encode_ani for animation")
    return _encode_cur_images(cursor.frames[0].images)


def _chunk(name: bytes, payload: bytes) -> bytes:
    return name + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) % 2 else b"")


def _jiffies(delay_ms: int) -> int:
    """ANI rates are in jiffies (1/60 s); 6 jiffies ≈ 100 ms is the usual default."""
    return max(1, round(delay_ms * 60 / 1000)) if delay_ms > 0 else 6


def encode_ani(cursor: DecodedCursor) -> bytes:
    """Encode a decoded cursor as an animated ``.ani`` (RIFF/ACON) blob."""
    if not cursor.frames:
        raise CursorFormatError("Cursor has no frames")
    rates = [_jiffies(frame.delay_ms) for frame in cursor.frames]
    widths = [image.width for frame in cursor.frames for image in frame.images]
    heights = [image.height for frame in cursor.frames for image in frame.images]
    header = struct.pack(
        "<9I", 36, len(cursor.frames), len(cursor.frames),
        max(widths, default=0), max(heights, default=0), 32, 1, rates[0], 3,
    )
    sequence = struct.pack(f"<{len(cursor.frames)}I", *range(len(cursor.frames)))
    frames = b"fram" + b"".join(
        _chunk(b"icon", _encode_cur_images(frame.images)) for frame in cursor.frames
    )
    body = (b"ACON" + _chunk(b"anih", header) + _chunk(b"seq ", sequence)
            + _chunk(b"rate", struct.pack(f"<{len(rates)}I", *rates))
            + _chunk(b"LIST", frames))
    return b"RIFF" + struct.pack("<I", len(body)) + body


def encode_windows_cursor(cursor: DecodedCursor) -> tuple[bytes, str]:
    """Encode as ``.ani`` when animated, else ``.cur``; returns ``(bytes, suffix)``."""
    if len(cursor.frames) > 1:
        return encode_ani(cursor), ".ani"
    return encode_cur(cursor), ".cur"


def _supported_cursor(cursor: DecodedCursor) -> tuple[DecodedCursor, int]:
    """Drop images a CUR directory cannot name (>256 px); returns (cursor, skipped)."""
    frames: list[AnimFrame] = []
    skipped = 0
    for frame in cursor.frames:
        kept = [
            image for image in frame.images
            if image.width <= _MAX_WINDOWS_DIMENSION and image.height <= _MAX_WINDOWS_DIMENSION
        ]
        skipped += len(frame.images) - len(kept)
        if kept:
            frames.append(AnimFrame(kept, frame.delay_ms))
    return DecodedCursor(frames, cursor.source_name), skipped


# ---------------------------------------------------------------------------
# Theme conversion
# ---------------------------------------------------------------------------

def convert_xcursor_file_to_windows(source, destination=None) -> Path:
    """Convert one Xcursor file to ``.cur``/``.ani``; returns the written path.

    ``destination`` may be omitted (the source name plus the right suffix),
    may name the exact output file, or may be a folder.
    """
    source = Path(source)
    cursor = read_xcursor(source.read_bytes())
    data, suffix = encode_windows_cursor(cursor)
    if destination is None:
        target = source.with_name(source.name + suffix)
    else:
        target = Path(destination)
        if target.is_dir():
            target = target / (source.stem + suffix)
        elif target.suffix.lower() in (".cur", ".ani"):
            if target.suffix.lower() != suffix:
                raise ValueError(
                    f"{source.name} is {'animated (.ani)' if suffix == '.ani' else 'static (.cur)'}; "
                    f"destination must end with {suffix}, not {target.suffix}"
                )
        else:
            target = target.parent / (target.name + suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def _write_install_inf(path: Path, display_name: str, file_by_role: dict[str, str]) -> None:
    """A scheme INF: the file list follows the classic Windows slot order."""
    slots = [
        f"cursors\\{file_by_role[role]}" if role in file_by_role else ""
        for role, _slot in WINDOWS_ROLE_SLOTS
    ]
    name = display_name.replace('"', "")
    text = (
        "[Version]\n"
        'Signature="$CHICAGO$"\n'
        "Provider=%NAME%\n"
        "\n"
        "[DefaultInstall]\n"
        "AddReg=Scheme.Reg\n"
        "\n"
        "[Scheme.Reg]\n"
        f'HKCU,"Control Panel\\Cursors\\Schemes","%NAME%",0,"{",".join(slots)}"\n'
        "\n"
        "[Strings]\n"
        f'NAME="{name}"\n'
    )
    path.write_text(text, encoding="utf-8")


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


def _theme_search_roots() -> tuple[Path, ...]:
    """Standard icon-theme roots, for ``Inherits=`` resolution without the app."""
    if sys.platform == "win32":
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return (local_app_data / "cursor-shuffle" / "themes", Path.home() / ".icons")
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    home_local = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    roots = [xdg_data_home and (home_local / "icons"), Path.home() / ".icons",
             Path("/usr/share/icons"), Path("/usr/local/share/icons")]
    extra = (
        Path(entry) / "icons"
        for entry in os.environ.get("XDG_DATA_DIRS", "").split(os.pathsep)
        if os.path.isabs(entry)
    )
    return tuple(dict.fromkeys(path for path in (*roots, *extra) if path))


def _parent_themes(inherits: str) -> list[Path]:
    """The installed themes that an ``Inherits`` value names, in the order tried."""
    parents: list[Path] = []
    for part in re.split("[,;]", inherits):
        # Spaces separate names, too, unless a theme has one in its name.
        for name in dict.fromkeys((part.strip(), *part.split())):
            found = [root / name for root in _theme_search_roots()
                     if name and (root / name / "cursors").is_dir()]
            parents += found
            if found and name == part.strip():
                break
    return parents


def _find_cursor_file(theme_dir: Path, role: str, _visited: set[Path] | None = None) -> Path | None:
    """Find a role file, following safe aliases and theme inheritance.

    Engine-local copy of the app's discovery rules: canonical name first,
    then the pack's compatibility aliases, ``.cur``/``.ani`` variants and
    Windows-native slot names; symlinks must stay inside the theme folder.
    """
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

    names = (role, *SYMLINK_ALIASES.get(role, ()))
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

    # Native packs may use canonical role names with different suffixes.
    try:
        entries = sorted(cursors_dir.iterdir(), key=lambda path: path.name.lower())
    except OSError:
        entries = []
    if entries and any(entry.suffix.lower() in (".cur", ".ani") for entry in entries):
        for entry in entries:
            if entry.is_file() and map_windows_filename(entry.name) == role:
                return entry

    try:
        inherits = _index_theme_values(theme_dir / "index.theme").get("inherits", "")
    except OSError:
        inherits = ""
    for parent in _parent_themes(inherits):
        found = _find_cursor_file(parent, role, visited)
        if found is not None:
            return found
    return None


def _theme_display_name(theme_dir: Path) -> str:
    """The ``Name=`` of a theme's index.theme, or an empty string."""
    try:
        return _index_theme_values(Path(theme_dir) / "index.theme").get("name", "")
    except OSError:
        return ""


def convert_xcursor_theme_to_windows(
    source: Path,
    install_root: Path,
    *,
    theme_name: str | None = None,
    progress=None,
) -> WindowsImportResult:
    """Convert an Xcursor theme folder into an installed Windows theme.

    ``source`` is a theme folder (``index.theme`` + ``cursors/``); inherited
    roles from its ``Inherits=`` parents are resolved like the app does.
    ``install_root`` is the folder the finished theme is installed into,
    producing ``<install_root>/<ThemeName>/`` with ``cursors/*.cur|*.ani``,
    ``index.theme`` (``Platform=Windows``) and ``install.inf`` — the same
    layout :func:`cursor_engines.windows_pack.build_windows_theme`
    writes with ``native=True``, so the result installs and round-trips
    through this codebase unchanged.  Missing canonical roles are filled
    from ``default`` (or the first role found) with a warning each.
    """
    def report(percent: int, message: str) -> None:
        if progress is not None:
            progress(percent, message)

    source = Path(source).expanduser().resolve()
    if not (source / "cursors").is_dir():
        raise ValueError(f"Not an Xcursor theme folder (missing cursors/): {source}")
    display_name = " ".join(
        (theme_name or _theme_display_name(source) or source.name).splitlines()
    ).strip()
    display_name = display_name or source.name
    dir_base = theme_dirname(theme_name or display_name)
    install_root = Path(install_root)
    install_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{dir_base}-", dir=install_root))
    warnings: list[str] = []
    try:
        cursors_dir = staging / "cursors"
        cursors_dir.mkdir()
        roles = (*CANONICAL_ROLES, "pin", "person")
        file_by_role: dict[str, str] = {}
        ordered_roles: list[str] = []
        for index, role in enumerate(roles):
            report(5 + 80 * index // len(roles), f"Converting {role}…")
            cursor_path = _find_cursor_file(source, role)
            if cursor_path is None:
                continue
            try:
                decoded = read_xcursor(cursor_path.read_bytes())
            except (OSError, CursorFormatError) as exc:
                warnings.append(f"{role}: {exc}")
                continue
            decoded, skipped = _supported_cursor(decoded)
            if not decoded.frames:
                warnings.append(f"{role}: no images at or below {_MAX_WINDOWS_DIMENSION} px")
                continue
            if skipped:
                warnings.append(
                    f"{role}: skipped {skipped} image(s) over {_MAX_WINDOWS_DIMENSION} px"
                )
            data, suffix = encode_windows_cursor(decoded)
            filename = f"{_ROLE_TO_SLOT[role]}{suffix}"
            (cursors_dir / filename).write_bytes(data)
            file_by_role[role] = filename
            ordered_roles.append(role)
        if not ordered_roles:
            raise CursorFormatError(f"No readable Xcursor roles found in {source}")

        copied = 0
        fallback_role = "default" if "default" in ordered_roles else ordered_roles[0]
        fallback_file = file_by_role[fallback_role]
        for role in CANONICAL_ROLES:
            if role in file_by_role:
                continue
            filename = f"{_ROLE_TO_SLOT[role]}{Path(fallback_file).suffix}"
            shutil.copy2(cursors_dir / fallback_file, cursors_dir / filename)
            file_by_role[role] = filename
            copied += 1
            warnings.append(f"Role {role} missing; used {fallback_role} ({fallback_file})")

        report(90, "Making index.theme and install.inf")
        (staging / "index.theme").write_text(
            "[Icon Theme]\n"
            f"Name={display_name}\n"
            "Comment=Windows cursor theme converted from Xcursor\n"
            "Inherits=Adwaita\n"
            "Platform=Windows\n"
            "CursorFormat=cur-ani\n",
            encoding="utf-8",
        )
        _write_install_inf(staging / "install.inf", display_name, file_by_role)
        report(95, "Installing theme")
        destination = install_theme(staging, install_root, dir_base)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    report(100, f"Installed {display_name}")
    return WindowsImportResult(
        theme_id=destination.name,
        theme_path=destination,
        display_name=display_name,
        roles_found=ordered_roles,
        warnings=warnings,
        converted_files=len(ordered_roles),
        copied_files=copied,
        other_schemes=0,
    )
