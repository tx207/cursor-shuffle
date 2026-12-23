"""Safe per-role cursor remapping and deterministic mixed-theme generation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Iterable, Mapping

from cursor_shuffle.core.archive_safe import validate_internal_symlinks
from cursor_shuffle.core.i18n import tr
from cursor_shuffle.core.randomizer import CANONICAL_ROLES, is_generated_theme, is_mixed_theme
from cursor_engines.windows_pack import SYMLINK_ALIASES, theme_dirname
from .xcursor import (
    PREVIEW_THEME_PREFIX,
    find_cursor_file,
    group_cursor_files,
    load_theme_info,
    resolve_theme_inheritance_chain,
    scan_themes,
)


def _themes_by_id(themes: Mapping[str, Path] | Mapping[str, dict[str, Any]] | None = None) -> dict[str, Path]:
    if themes is None:
        return {theme["id"]: Path(theme["path"]) for theme in scan_themes()}
    result: dict[str, Path] = {}
    for theme_id, value in themes.items():
        if isinstance(value, (str, os.PathLike)):
            result[theme_id] = Path(value)
        elif isinstance(value, Mapping) and value.get("path"):
            result[theme_id] = Path(value["path"])
    return result


def _copy_cursor(source: Path, destination: Path) -> None:
    """Copy a cursor file, resolving only links internal to its theme."""
    if source.is_symlink():
        target = source.resolve(strict=True)
        source_root = source.parent.parent.resolve()
        if not target.is_relative_to(source_root):
            name = f"{source_root.name}/{source.name}"
            raise ValueError(tr("err_symlink_escape", name=name, target=target))
        # Materialise the target so the generated theme never depends on an
        # absolute link or another source theme.
        shutil.copy2(target, destination)
    else:
        shutil.copy2(source, destination)


def _modified(folder: Path) -> int:
    try:
        return folder.stat().st_mtime_ns
    except OSError:
        return 0


def _link_or_copy(anchor: Path, link: Path) -> None:
    if link.exists() or link.is_symlink():
        return
    try:
        os.symlink(anchor.name, link)
    except (OSError, NotImplementedError):
        shutil.copy2(anchor, link)


def mixed_theme_sources(themes: Iterable[dict], assignments: Mapping[str, str]) -> dict[str, Path]:
    """Folders of the real packs ``assignments`` draws from (never generated ones)."""
    wanted = set(assignments.values())
    return {
        theme["id"]: Path(theme["path"])
        for theme in themes
        if theme["id"] in wanted and theme.get("path") and not is_generated_theme(theme)
    }


def generate_mixed_cursor_theme(
    base_theme_id: str | Mapping[str, Path] | Mapping[str, dict[str, Any]],
    role_assignments: dict[str, str],
    output_root: Path,
    theme_name: str | None = None,
    display_label: str | None = None,
) -> tuple[str, Path]:
    """Create a complete mixed theme without modifying source themes.

    For compatibility, ``base_theme_id`` may also be the complete theme-path
    mapping.  Raw cursor files are copied (not decoded/re-encoded), preserving
    animation, hotspots, CUR/ANI formats and unknown Xcursor chunks.
    """
    output_root = Path(output_root)
    if isinstance(base_theme_id, Mapping):
        themes = _themes_by_id(base_theme_id)
        if not role_assignments:
            raise ValueError("No role assignments provided")
        base_id = role_assignments.get("default") or next(iter(role_assignments.values()))
    else:
        base_id = str(base_theme_id)
        themes = _themes_by_id()
        # Also accept a sibling source directory for portable imports/tests.
        candidate = output_root.parent / base_id
        if base_id not in themes and load_theme_info(candidate, include_missing=False):
            themes[base_id] = candidate

    if base_id not in themes:
        raise ValueError(tr("err_theme_not_found", name=base_id))

    assignments = {role: source for role, source in role_assignments.items() if role in CANONICAL_ROLES}
    for source_id in assignments.values():
        candidate = output_root.parent / source_id
        if source_id not in themes and load_theme_info(candidate, include_missing=False):
            themes[source_id] = candidate
        if source_id not in themes:
            raise ValueError(tr("err_theme_not_found", name=source_id))

    canonical = {role: assignments.get(role, base_id) for role in CANONICAL_ROLES}
    # A pack that was replaced under the same name gives another mix.
    versions = {tid: _modified(themes[tid] / "cursors") for tid in {base_id, *canonical.values()}}
    payload = json.dumps(
        {"base": base_id, "roles": canonical, "versions": versions}, sort_keys=True, separators=(",", ":")
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    prefix = "CursorShuffleMixed-" if isinstance(base_theme_id, Mapping) else "CursorShuffle-"
    theme_id = f"{prefix}{theme_dirname(base_id)}-{digest}"
    output_root.mkdir(parents=True, exist_ok=True)
    theme_path = output_root / theme_id
    if theme_path.exists():
        if not load_theme_info(theme_path, include_missing=False):
            raise ValueError(tr("err_theme_invalid", name=theme_path))
        return theme_id, theme_path

    staging = Path(tempfile.mkdtemp(prefix=f".{theme_id}-", dir=output_root))
    try:
        cursors_dir = staging / "cursors"
        cursors_dir.mkdir()
        for role in CANONICAL_ROLES:
            source_id = canonical[role]
            source = find_cursor_file(themes[source_id], role)
            if source is None and source_id != base_id:
                source = find_cursor_file(themes[base_id], role)
            if source is None:
                source = find_cursor_file(themes[base_id], "default") or find_cursor_file(themes[source_id], "default")
            if source is None:
                raise ValueError(tr("err_theme_no_role", name=source_id, role=role))
            suffix = source.suffix.lower() if source.suffix.lower() in (".cur", ".ani") else ""
            _copy_cursor(source, cursors_dir / f"{role}{suffix}")

        for anchor, aliases in SYMLINK_ALIASES.items():
            anchor_path = next(
                (cursors_dir / f"{anchor}{suffix}" for suffix in ("", ".cur", ".ani") if (cursors_dir / f"{anchor}{suffix}").exists()),
                None,
            )
            if anchor_path is None:
                continue
            for alias in aliases:
                _link_or_copy(anchor_path, cursors_dir / f"{alias}{anchor_path.suffix}")

        base_name = load_theme_info(themes[base_id], include_missing=False) or {}
        if theme_name:
            display_name = theme_name
        elif display_label:
            display_name = f"Cursor Shuffle - {display_label}"
        else:
            display_name = f"Mixed ({base_name.get('name', base_id)})"
        native = any(path.suffix.lower() in (".cur", ".ani") for path in cursors_dir.iterdir())
        (staging / "index.theme").write_text(
            "[Icon Theme]\n"
            f"Name={display_name}\n"
            "Comment=Generated by Cursor Shuffle (per-role randomisation)\n"
            "X-CursorShuffle-Customized=true\n"
            f"Inherits={base_id}\n"
            f"Platform={'Windows' if native else 'Linux'}\n"
            f"CursorFormat={'cur-ani' if native else 'xcursor'}\n",
            encoding="utf-8",
        )
        os.replace(staging, theme_path)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return theme_id, theme_path


def _is_generated_mixed_theme(theme_dir: Path, theme: Mapping[str, Any] | None) -> bool:
    """Recognize only app-generated Mixed packs, not arbitrary user themes."""
    if (
        theme is None
        or not theme_dir.name.startswith("CursorShuffleMixed-")
        or not is_mixed_theme(dict(theme))
    ):
        return False

    try:
        content = (theme_dir / "index.theme").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    metadata: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        metadata[key.strip().lower()] = value.strip()
    return (
        metadata.get("x-cursorshuffle-customized", "").lower() in ("true", "1", "yes")
        and metadata.get("comment", "").lower()
        == "generated by cursor shuffle (per-role randomisation)"
    )


PREVIEW_THEME_COMMENT = "Generated by Cursor Shuffle (desktop preview)"


def create_preview_cursor_theme(
    source_cursor: Path,
    output_root: Path,
    inherits: str = "",
    display_label: str = "",
) -> tuple[str, Path]:
    """Build a throwaway theme that uses one cursor file for every role.

    The desktop resolves cursors by theme name from the Xcursor search path,
    so a real desktop preview needs a real (but transient) theme directory.
    The raw cursor file is copied untouched, preserving animation, hotspots
    and unknown chunks.  Callers ``apply_theme`` it for a preview and delete
    it again afterwards with :func:`remove_preview_cursor_themes`.
    """
    source_cursor = Path(source_cursor)
    if not source_cursor.is_file():
        raise ValueError(tr("import_source_missing", path=source_cursor))
    output_root = Path(output_root)
    digest = hashlib.sha256(
        json.dumps(
            {
                "source": str(source_cursor.resolve()),
                "size": source_cursor.stat().st_size,
                "mtime": int(source_cursor.stat().st_mtime),
                "inherits": inherits,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()[:12]
    theme_id = f"{PREVIEW_THEME_PREFIX}{digest}"
    output_root.mkdir(parents=True, exist_ok=True)
    theme_path = output_root / theme_id
    if load_theme_info(theme_path, include_missing=False):
        return theme_id, theme_path

    staging = Path(tempfile.mkdtemp(prefix=f".{theme_id}-", dir=output_root))
    try:
        cursors_dir = staging / "cursors"
        cursors_dir.mkdir()
        suffix = source_cursor.suffix.lower() if source_cursor.suffix.lower() in (".cur", ".ani") else ""
        for role in CANONICAL_ROLES:
            _copy_cursor(source_cursor, cursors_dir / f"{role}{suffix}")
        for anchor_name, aliases in SYMLINK_ALIASES.items():
            anchor_path = cursors_dir / f"{anchor_name}{suffix}"
            if not anchor_path.exists():
                continue
            for alias in aliases:
                _link_or_copy(anchor_path, cursors_dir / f"{alias}{suffix}")
        label = display_label or source_cursor.stem
        (staging / "index.theme").write_text(
            "[Icon Theme]\n"
            f"Name={label}\n"
            f"Comment={PREVIEW_THEME_COMMENT}\n"
            "X-CursorShuffle-Customized=true\n"
            "X-CursorShuffle-Preview=true\n"
            f"Inherits={inherits}\n"
            "Platform=Linux\n"
            "CursorFormat=xcursor\n",
            encoding="utf-8",
        )
        os.replace(staging, theme_path)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return theme_id, theme_path


def _is_generated_preview_theme(theme_dir: Path) -> bool:
    """Only our own transient preview themes are ever deleted."""
    if not theme_dir.name.startswith(PREVIEW_THEME_PREFIX):
        return False
    try:
        content = (theme_dir / "index.theme").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return PREVIEW_THEME_COMMENT.lower() in content.lower()


def remove_preview_cursor_themes(output_root: Path) -> list[Path]:
    """Delete app-generated desktop-preview themes and return the paths."""
    try:
        root = Path(output_root).resolve(strict=True)
        candidates = sorted(root.iterdir(), key=lambda path: path.name.lower())
    except (OSError, RuntimeError):
        return []
    removed: list[Path] = []
    for candidate in candidates:
        if candidate.is_symlink() or not candidate.is_dir():
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if resolved.parent != root or not _is_generated_preview_theme(resolved):
            continue
        try:
            shutil.rmtree(resolved)
        except OSError:
            continue
        removed.append(resolved)
    return removed


def cleanup_stale_mixed_cursor_themes(output_root: Path, keep_path: Path) -> list[Path]:
    """Remove obsolete generated Mixed directories after a new one is active.

    Only direct children of ``output_root`` carrying the generator's metadata
    are eligible. Pinned packs, imported/user themes, symlinks, and the active
    ``keep_path`` are left untouched. The returned paths let callers evict any
    image cache entries before updating the library view.
    """
    try:
        root = Path(output_root).resolve(strict=True)
        keep = Path(keep_path).resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        return []
    if not root.is_dir() or keep.parent != root:
        return []

    try:
        candidates = sorted(root.iterdir(), key=lambda path: path.name.lower())
    except OSError:
        return []

    removed: list[Path] = []
    for candidate in candidates:
        if (
            candidate.is_symlink()
            or not candidate.is_dir()
            or not candidate.name.startswith("CursorShuffleMixed-")
        ):
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if resolved.parent != root or resolved == keep:
            continue
        theme = load_theme_info(resolved, include_missing=False)
        if not _is_generated_mixed_theme(resolved, theme):
            continue
        try:
            shutil.rmtree(resolved)
        except OSError:
            continue
        removed.append(resolved)
    return removed


# --- Release-UI compatibility: app-managed custom theme generation ---
_MARKER_NAME = ".cursor-shuffle-custom-theme.json"
_LEGACY_MARKER_NAME = ".cursorpack-manager-custom-theme.json"


def collect_cursor_files(theme_path: Path) -> dict[str, tuple[Path, str]]:
    """Return cursor files by name, preferring the selected theme over inherited themes."""
    cursor_files: dict[str, tuple[Path, str]] = {}
    for theme_dir in resolve_theme_inheritance_chain(theme_path):
        cursor_dir = theme_dir / "cursors"
        if not cursor_dir.is_dir():
            continue
        validate_internal_symlinks(theme_dir.resolve())
        try:
            entries = sorted(cursor_dir.iterdir(), key=lambda path: path.name)
        except OSError as exc:
            raise OSError(f"Cannot read cursor directory {cursor_dir}: {exc}") from exc
        for path in entries:
            if not path.is_file():
                continue
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(theme_dir.resolve()):
                raise ValueError(tr("err_symlink_escape", name=f"{theme_dir.name}/{path.name}", target=resolved))
            cursor_files.setdefault(path.name, (resolved, theme_dir.name))
    return cursor_files


def _backup_original_default(
    theme_id: str,
    cursor_files: dict[str, tuple[Path, str]],
    backup_root: Path,
) -> None:
    names = (
        f"{role}{suffix}" for role in ("default", "left_ptr", "arrow") for suffix in ("", ".cur", ".ani")
    )
    source = next((cursor_files[name][0] for name in names if name in cursor_files), None)
    if source is None:
        raise ValueError(tr("err_theme_no_role", name=theme_id, role="default"))

    backup_dir = backup_root / hashlib.sha256(theme_id.encode("utf-8", "surrogateescape")).hexdigest()[:16]
    backup = backup_dir / "default"
    if backup.is_symlink():
        raise ValueError(tr("err_overwrite_refused", path=backup))
    if backup.exists():
        return

    backup_dir.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".default-", dir=backup_dir)
    os.close(fd)
    try:
        shutil.copyfile(source, temp_name)
        os.replace(temp_name, backup)
    except OSError:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def custom_theme_id(theme_id: str) -> str:
    """The id of the copy of a pack in which the user has changed cursors."""
    return f"CursorShuffle-{hashlib.sha256(theme_id.encode('utf-8', 'surrogateescape')).hexdigest()[:12]}"


def remove_custom_cursor_theme(theme_id: str, themes_root: Path) -> None:
    """Delete the changed copy of a pack, if this app made one."""
    copy = Path(themes_root) / custom_theme_id(theme_id)
    if not copy.is_symlink() and any((copy / name).is_file() for name in (_MARKER_NAME, _LEGACY_MARKER_NAME)):
        shutil.rmtree(copy, ignore_errors=True)


def generate_custom_cursor_theme(
    theme_path: Path,
    mappings: dict[str, str],
    themes_root: Path,
    backup_root: Path,
) -> tuple[str, Path]:
    """Create/update an app-managed theme; the original cursor assets remain untouched."""
    theme_id = theme_path.name
    if (
        not theme_id
        or theme_id in {".", ".."}
        or Path(theme_id).name != theme_id
        or any(char in theme_id for char in "\r\n;,[]")
    ):
        raise ValueError(tr("err_theme_invalid", name=repr(theme_id)))

    cursor_files = collect_cursor_files(theme_path)
    if not cursor_files:
        raise ValueError(tr("err_theme_invalid", name=theme_id))
    for target, source in mappings.items():
        if target not in cursor_files or source not in cursor_files:
            raise ValueError(f"Unknown cursor mapping: {target!r} -> {source!r}")

    _backup_original_default(theme_id, cursor_files, backup_root)

    custom_id = custom_theme_id(theme_id)
    destination = themes_root / custom_id
    themes_root.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        raise ValueError(tr("err_overwrite_refused", path=destination))
    marker = destination / _MARKER_NAME
    if not marker.is_file() and (destination / _LEGACY_MARKER_NAME).is_file():
        marker = destination / _LEGACY_MARKER_NAME
    if destination.exists() and not marker.is_file():
        raise FileExistsError(tr("err_overwrite_refused", path=destination))
    if marker.is_file():
        try:
            metadata = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(tr("err_theme_invalid", name=marker)) from exc
        if (
            not isinstance(metadata, dict)
            or metadata.get("version") not in (1, 2)
            or metadata.get("base_theme_id") != theme_id
        ):
            raise ValueError(tr("err_overwrite_refused", path=destination))

    staging = Path(tempfile.mkdtemp(prefix=f".{custom_id}-", dir=themes_root))
    backup_path: Path | None = None
    try:
        cursors_dir = staging / "cursors"
        cursors_dir.mkdir()
        for name, (source_path, _source_theme) in cursor_files.items():
            shutil.copyfile(source_path, cursors_dir / name)
        # A mapping names one representative file, but a Linux pack reaches
        # the same role through many alias names (left_ptr, arrow, X_cursor,
        # hash names…).  Rewrite every alias of the target group too, or the
        # generated theme would keep showing the old image to clients that
        # ask by an alias name.
        groups = group_cursor_files({name: path for name, (path, _t) in cursor_files.items()})
        members_of = {
            member: group.members for group in groups for member in group.members
        }
        for target, source in mappings.items():
            origin = cursor_files[source][0]
            for alias in members_of.get(target, (target,)):
                copy = cursors_dir / alias
                # Windows names stills and animations apart: keep the image's suffix.
                if {origin.suffix.lower(), copy.suffix.lower()} <= {".cur", ".ani"}:
                    copy.unlink(missing_ok=True)
                    copy = copy.with_suffix(origin.suffix.lower())
                shutil.copyfile(origin, copy)

        (staging / "index.theme").write_text(
            "[Icon Theme]\n"
            f"Name=Cursor Shuffle - {theme_id}\n"
            f"Inherits={theme_id}\n",
            encoding="utf-8",
        )
        (staging / _MARKER_NAME).write_text(
            json.dumps({"version": 1, "base_theme_id": theme_id}, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )

        if destination.exists():
            backup_path = themes_root / f".{custom_id}-old-{uuid.uuid4().hex}"
            os.replace(destination, backup_path)
        try:
            os.replace(staging, destination)
        except OSError:
            if backup_path is not None:
                os.replace(backup_path, destination)
                backup_path = None
            raise
        if backup_path is not None:
            shutil.rmtree(backup_path)
    except (OSError, ValueError):
        if staging.exists():
            shutil.rmtree(staging)
        raise

    return custom_id, destination
