"""Portable, validated Cursor Shuffle backup and restore."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
import time
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from .. import APP_VERSION
from cursor_shuffle.core.archive_safe import check_theme_link, create_links
from cursor_shuffle.core.i18n import tr
from cursor_shuffle.core.randomizer import (
    canonical_role_assignments,
    default_settings,
    get_config_dir,
    sanitize_pinned_roles,
    sanitize_settings,
    sanitize_triggers,
    store_triggers,
)
from ..cursors.xcursor import PREVIEW_THEME_PREFIX, load_theme_info

MANIFEST_VERSION = 1
BACKUP_MANIFEST_NAME = "manifest.json"
SETTINGS_NAME = "settings.json"
THEMES_DIR_NAME = "themes"
BACKUP_ROOT_NAME = "cursor-shuffle-backup"
BACKUP_FORMAT = "cursor-shuffle-backup"

# An app update replaces the program payload, so the in-app updater snapshots
# the theme library first and leaves a guard behind.  The next launch compares
# the guard with the disk and restores whatever the update removed; without
# this, an installer (or a Windows "repair") that rewrites the folder the app
# keeps its data in silently empties the library.
UPDATE_GUARD_NAME = "update-guard.json"
UPDATE_BACKUP_PREFIX = "pre-update-"
BACKUPS_DIR_NAME = "backups"

# ``progress(percent, theme_id)``; raising from it cancels the operation.
ProgressCallback = Callable[[int, str], None]

# Backups are user-initiated and may legitimately be large, but restore must
# never let a crafted archive fill the disk before validation finishes.
MAX_BACKUP_MEMBERS = 200_000
MAX_BACKUP_ENTRY_BYTES = 1024 * 1024 * 1024
MAX_BACKUP_TOTAL_BYTES = 2 * 1024 * 1024 * 1024

PORTABLE_SETTINGS_KEYS = {
    "size", "interval_seconds", "random_pool_mode", "random_included",
    "reset_timer_on_manual", "hotkey", "gnome_shortcut", "close_behavior",
    "preview_inherit_parent", "instant_size_apply",
    "hide_cursor_while_typing", "typing_cursor_delay_ms", "shake_cursor_enlarge",
    "language", "appearance", "shuffle_triggers", "clicks_per_shuffle",
    "schedule_times", "idle_minutes", "per_role_random_percent",
    "per_role_avoid_last", "auto_cooldown_seconds", "pinned_roles",
    "active_role_assignments", "pack_hotkeys", "app_cursor_mappings",
}
def sanitize_settings_for_backup(settings: dict) -> dict:
    portable = {key: settings[key] for key in PORTABLE_SETTINGS_KEYS if key in settings}
    if "pinned_roles" in portable:
        portable["pinned_roles"] = sanitize_pinned_roles(portable["pinned_roles"])
    if "shuffle_triggers" in portable:
        portable["shuffle_triggers"] = sanitize_triggers(portable["shuffle_triggers"])
    if "active_role_assignments" in portable:
        portable["active_role_assignments"] = canonical_role_assignments(portable["active_role_assignments"])
    return portable


def merge_restored_settings(current: dict, restored: dict) -> dict:
    for key in PORTABLE_SETTINGS_KEYS:
        if key in restored:
            current[key] = restored[key]
    for key, value in default_settings().items():
        current.setdefault(key, value)
    store_triggers(current, current["shuffle_triggers"])
    sanitize_settings(current)
    return current


def _safe_member_name(name: str) -> str:
    normalized = name.replace("\\", "/")
    if (
        not normalized
        or "\x00" in normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized)
        or ".." in normalized.split("/")
    ):
        raise ValueError(tr("err_backup_unsafe_path", name=name))
    return normalized.strip("/")


def _read_manifest(archive: zipfile.ZipFile) -> tuple[dict, str]:
    # A theme can have a manifest.json of its own.
    places = (BACKUP_MANIFEST_NAME, f"{BACKUP_ROOT_NAME}/{BACKUP_MANIFEST_NAME}")
    manifests = [name for name in archive.namelist() if name.replace("\\", "/") in places]
    if not manifests:
        raise ValueError(tr("err_backup_no_manifest"))
    if len(manifests) > 1:
        raise ValueError(tr("err_backup_invalid"))
    try:
        manifest = json.loads(archive.read(manifests[0]).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(tr("err_backup_invalid")) from exc
    if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
        raise ValueError(tr("err_backup_invalid"))
    if manifest.get("version") != MANIFEST_VERSION:
        raise ValueError(tr("err_backup_unsupported", version=manifest.get("version")))
    root = "" if manifests[0] == BACKUP_MANIFEST_NAME else BACKUP_ROOT_NAME
    if not isinstance(manifest.get("settings", {}), dict) or not isinstance(manifest.get("links", []), list):
        raise ValueError(tr("err_backup_invalid"))
    themes = manifest.get("themes")
    if not isinstance(themes, list) or not all(
        isinstance(item, str) and Path(item).name == item and item not in ("", "..") for item in themes
    ):
        raise ValueError(tr("err_backup_invalid"))
    return manifest, root


def _check_archive_budget(members: list[zipfile.ZipInfo]) -> None:
    """Reject oversized backups before the first byte is extracted."""
    if len(members) > MAX_BACKUP_MEMBERS:
        raise ValueError(
            tr("err_archive_too_many_entries", count=len(members), limit=MAX_BACKUP_MEMBERS)
        )
    total = 0
    for member in members:
        if member.is_dir():
            continue
        if member.file_size > MAX_BACKUP_ENTRY_BYTES:
            raise ValueError(
                tr(
                    "err_archive_entry_too_large",
                    name=member.filename,
                    limit=f"{MAX_BACKUP_ENTRY_BYTES // (1024 * 1024)} MB",
                )
            )
        total += member.file_size
        if total > MAX_BACKUP_TOTAL_BYTES:
            raise ValueError(
                tr(
                    "err_archive_expands_too_large",
                    limit=f"{MAX_BACKUP_TOTAL_BYTES // (1024 * 1024)} MB",
                )
            )


def _validate_archive(archive: zipfile.ZipFile) -> tuple[dict, str]:
    manifest, root = _read_manifest(archive)
    _check_archive_budget(archive.infolist())
    expected_prefix = f"{root}/" if root else ""
    for member in archive.infolist():
        name = _safe_member_name(member.filename)
        if expected_prefix and not name.startswith(expected_prefix):
            raise ValueError(tr("err_backup_invalid"))
        mode = member.external_attr >> 16
        if stat.S_ISLNK(mode):
            # Links are represented explicitly in the manifest, never as
            # platform-specific ZIP entries that extractors may follow.
            raise ValueError(tr("err_backup_unsafe_symlink", name=name))
        if member.is_dir():
            continue
        relative = name[len(expected_prefix):] if expected_prefix else name
        if relative not in (BACKUP_MANIFEST_NAME, SETTINGS_NAME) and not relative.startswith(f"{THEMES_DIR_NAME}/"):
            raise ValueError(tr("err_backup_invalid"))
    return manifest, root


@contextmanager
def _open_backup(zip_path: Path) -> Iterator[zipfile.ZipFile]:
    """Open a backup, reporting a damaged or non-ZIP file as an invalid one.

    ``BadZipFile`` is neither OSError nor ValueError, so the window did not
    catch it and showed nothing.
    """
    try:
        with zipfile.ZipFile(zip_path) as archive:
            yield archive
    except (zipfile.BadZipFile, zlib.error) as exc:
        raise ValueError(tr("err_backup_invalid")) from exc


def _extract_regular_files(archive: zipfile.ZipFile, root_name: str, destination: Path) -> Path:
    backup_root = destination / root_name if root_name else destination
    prefix = f"{root_name}/" if root_name else ""
    destination.mkdir(parents=True, exist_ok=True)
    remaining = MAX_BACKUP_TOTAL_BYTES
    for member in archive.infolist():
        if member.is_dir():
            continue
        name = _safe_member_name(member.filename)
        relative = name[len(prefix):] if prefix else name
        target = backup_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, target.open("wb") as output:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError(
                        tr(
                            "err_archive_expands_too_large",
                            limit=f"{MAX_BACKUP_TOTAL_BYTES // (1024 * 1024)} MB",
                        )
                    )
                output.write(chunk)
    return backup_root


def _install_theme(source: Path, target: Path) -> None:
    """Copy a restored theme into place, links included."""
    shutil.copytree(source, target, symlinks=True)
    for link in source.rglob("*"):
        # Windows has two kinds of link, and copytree makes one to a folder
        # that it has not copied yet as a link to a file.
        if link.is_symlink() and link.is_dir():
            copy = target / link.relative_to(source)
            copy.unlink()
            os.symlink(os.readlink(link), copy, target_is_directory=True)


def _validate_theme_tree(theme_dir: Path) -> list[tuple[str, str]]:
    """Check a theme and return its links as ``(path, target)``, without those leading nowhere."""
    if theme_dir.is_symlink() or not theme_dir.is_dir() or not load_theme_info(theme_dir):
        raise ValueError(tr("err_theme_invalid", name=theme_dir.name))
    links: list[tuple[str, str]] = []
    for path in theme_dir.rglob("*"):
        if not path.is_symlink():
            continue
        relative = path.relative_to(theme_dir).as_posix()
        if check_theme_link(path, theme_dir, f"{theme_dir.name}/{relative}"):
            target = os.readlink(path)
            if os.path.isabs(target):
                # Another computer has no such path.
                target = os.path.relpath(path.resolve(), path.parent.resolve())
            links.append((relative, target.replace(os.sep, "/")))
    return links


def _write_theme_file(
    archive: zipfile.ZipFile,
    path: Path,
    arcname: str,
    budget: list[int],
) -> None:
    """Add one regular file to the archive, tolerating a theme tree in flux.

    A user may rename, delete, or replace files while the backup runs: the walk
    lists paths first, so by the time a file is written it can be gone (skip it)
    or no longer a regular file (a FIFO would block ``archive.write`` forever).
    """
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        return
    if not stat.S_ISREG(info.st_mode):
        return
    if info.st_size > MAX_BACKUP_ENTRY_BYTES:
        raise ValueError(
            tr("backup_file_too_large", name=path.name, limit=f"{MAX_BACKUP_ENTRY_BYTES // (1024 * 1024)} MB")
        )
    budget[0] += info.st_size
    if budget[0] > MAX_BACKUP_TOTAL_BYTES:
        raise ValueError(
            tr("backup_too_large", limit=f"{MAX_BACKUP_TOTAL_BYTES // (1024 * 1024)} MB")
        )
    try:
        archive.write(path, arcname)
    except FileNotFoundError:
        # Deleted between stat() and write(): the snapshot simply misses it.
        budget[0] -= info.st_size


def create_backup(
    icons_root: Path,
    settings: dict,
    output_path: Path,
    *,
    active_theme: str = "",
    app_version: str = APP_VERSION,
    progress: ProgressCallback | None = None,
) -> dict:
    """Create a backup and return its manifest; raise on invalid input."""
    icons_root = Path(icons_root)
    output_path = Path(output_path)
    themes: list[str] = []
    links: list[dict[str, str]] = []
    manifest: dict[str, Any] = {
        "format": BACKUP_FORMAT,
        "version": MANIFEST_VERSION,
        "app_version": app_version,
        "active_theme": active_theme,
        "settings": sanitize_settings_for_backup(settings),
        "themes": themes,
        "links": links,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output_path.with_name(f".{output_path.name}.{os.getpid()}.tmp")
    budget = [0]
    try:
        with zipfile.ZipFile(
            temporary_output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6,
            strict_timestamps=False,  # ZIP knows no date before 1980
        ) as archive:
            if icons_root.is_dir():
                theme_dirs = sorted(icons_root.iterdir(), key=lambda path: path.name.lower())
                for index, theme_dir in enumerate(theme_dirs):
                    if progress is not None:
                        progress(10 + 85 * index // len(theme_dirs), theme_dir.name)
                    if theme_dir.is_symlink() or not theme_dir.is_dir():
                        continue
                    if theme_dir.name.startswith(("CursorShuffle-", PREVIEW_THEME_PREFIX)):
                        continue
                    if not load_theme_info(theme_dir):
                        continue
                    theme_links = _validate_theme_tree(theme_dir)
                    themes.append(theme_dir.name)
                    for relative, target in theme_links:
                        links.append({"theme": theme_dir.name, "path": relative, "target": target})
                    for path in sorted(theme_dir.rglob("*")):
                        if path.is_symlink() or not path.is_file():
                            continue
                        _write_theme_file(
                            archive,
                            path,
                            f"{BACKUP_ROOT_NAME}/{THEMES_DIR_NAME}/{theme_dir.name}/{path.relative_to(theme_dir).as_posix()}",
                            budget,
                        )
            archive.writestr(
                f"{BACKUP_ROOT_NAME}/{BACKUP_MANIFEST_NAME}",
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
        os.replace(temporary_output, output_path)
    except BaseException:
        temporary_output.unlink(missing_ok=True)
        raise
    return manifest


def inspect_backup(zip_path: Path) -> dict:
    with _open_backup(zip_path) as archive:
        manifest, _root = _validate_archive(archive)
    return manifest


def restore_backup(
    zip_path: Path,
    icons_root: Path,
    *,
    settings: dict | None = None,
    safety_backup_dir: Path | None = None,
    progress: ProgressCallback | None = None,
    theme_ids: Iterable[str] | None = None,
) -> dict:
    """Validate and restore all themes before merging portable settings.

    ``theme_ids`` limits the restore to those themes (used by the post-update
    repair, which only brings back packs that are missing from the disk and
    must never overwrite a pack the user edited the meantime).
    """
    icons_root = Path(icons_root)
    target_settings = default_settings() if settings is None else settings
    with tempfile.TemporaryDirectory(prefix="cursor-shuffle-restore-") as tmp:
        tmp_path = Path(tmp)
        with _open_backup(zip_path) as archive:
            manifest, root_name = _validate_archive(archive)
            backup_root = _extract_regular_files(archive, root_name, tmp_path)

        themes_dir = backup_root / THEMES_DIR_NAME
        restored_themes = list(manifest.get("themes", []))
        if theme_ids is not None:
            wanted = {str(theme_id) for theme_id in theme_ids}
            restored_themes = [theme_id for theme_id in restored_themes if theme_id in wanted]
        # A partial restore leaves the other themes (and their links) alone.
        links: dict[str, list[tuple[str, str]]] = {theme_id: [] for theme_id in restored_themes}
        for link in manifest.get("links", []):
            if (
                not isinstance(link, dict)
                or set(link) != {"theme", "path", "target"}
                or not all(isinstance(value, str) for value in link.values())
            ):
                raise ValueError(tr("err_backup_invalid"))
            if link["theme"] in links:
                links[link["theme"]].append((link["path"], link["target"]))
        # The links come after all regular files; only then is a theme complete.
        for theme_id in restored_themes:
            if links[theme_id]:
                create_links(links[theme_id], themes_dir / theme_id, MAX_BACKUP_TOTAL_BYTES)
            _validate_theme_tree(themes_dir / theme_id)

        icons_root.mkdir(parents=True, exist_ok=True)
        safety_root = Path(safety_backup_dir) if safety_backup_dir else get_config_dir() / "backups"
        safety_root.mkdir(parents=True, exist_ok=True)
        moved: list[tuple[Path, Path]] = []
        installed: list[Path] = []
        try:
            for index, theme_id in enumerate(restored_themes):
                # Inside the try block: a cancel here rolls back like any error.
                if progress is not None:
                    progress(100 * index // len(restored_themes), theme_id)
                source = themes_dir / theme_id
                target = icons_root / theme_id
                if target.exists() or target.is_symlink():
                    safety = safety_root / theme_id
                    if safety.exists() or safety.is_symlink():
                        if safety.is_dir() and not safety.is_symlink():
                            shutil.rmtree(safety)
                        else:
                            safety.unlink()
                    shutil.move(str(target), str(safety))
                    moved.append((target, safety))
                installed.append(target)
                _install_theme(source, target)
        except BaseException:
            for target in reversed(installed):
                shutil.rmtree(target, ignore_errors=True)
            for target, safety in reversed(moved):
                if safety.exists() and not target.exists():
                    shutil.move(str(safety), str(target))
            raise

        merge_restored_settings(target_settings, manifest.get("settings", {}))
        return {
            "restored_themes": restored_themes,
            "settings": target_settings,
            "active_theme": manifest.get("active_theme", ""),
            "safety_backup_dir": str(safety_root),
        }


# ---------------------------------------------------------------------------
# Update guard: snapshot before an update, repair the library afterwards
# ---------------------------------------------------------------------------

def backups_dir() -> Path:
    """Return the directory holding safety and pre-update copies."""
    return get_config_dir() / BACKUPS_DIR_NAME


def update_guard_path() -> Path:
    """Return the marker describing the snapshot of the last update."""
    return get_config_dir() / UPDATE_GUARD_NAME


def _safe_version_label(value: object) -> str:
    label = re.sub(r"[^0-9A-Za-z._-]+", "-", str(value or "")).strip("-._")
    return label or "unknown"


def pre_update_backup_path(
    from_version: str,
    to_version: str,
    *,
    directory: Path | None = None,
    now: float | None = None,
) -> Path:
    """Name the snapshot taken before an update replaces the program files."""
    root = backups_dir() if directory is None else Path(directory)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    return root / (
        f"{UPDATE_BACKUP_PREFIX}{_safe_version_label(from_version)}"
        f"-to-{_safe_version_label(to_version)}-{stamp}.zip"
    )


def write_update_guard(
    backup_path: Path,
    theme_ids: Iterable[str],
    *,
    from_version: str = "",
    to_version: str = "",
    guard_path: Path | None = None,
) -> Path:
    """Record the pre-update snapshot so the next launch can verify it."""
    guard = update_guard_path() if guard_path is None else Path(guard_path)
    payload = {
        "backup": str(Path(backup_path)),
        "themes": [str(theme_id) for theme_id in theme_ids if str(theme_id)],
        "from_version": str(from_version or ""),
        "to_version": str(to_version or ""),
        "created": time.time(),
    }
    guard.parent.mkdir(parents=True, exist_ok=True)
    temporary = guard.with_name(f".{guard.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, guard)
    finally:
        temporary.unlink(missing_ok=True)
    return guard


def read_update_guard(guard_path: Path | None = None) -> dict | None:
    """Return the update marker, or ``None`` when there is nothing to verify."""
    guard = update_guard_path() if guard_path is None else Path(guard_path)
    try:
        payload = json.loads(guard.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    themes = payload.get("themes")
    payload["themes"] = [item for item in themes if isinstance(item, str)] if isinstance(themes, list) else []
    return payload


def _guard_backup_file(payload: dict | None) -> Path | None:
    """Return the snapshot a guard points at, when it is ours and removable."""
    if not payload:
        return None
    raw = payload.get("backup")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return Path(raw)
    except (OSError, ValueError):
        return None


def clear_update_guard(
    guard_path: Path | None = None,
    *,
    remove_backup: bool = False,
) -> None:
    """Drop the marker, and the snapshot this module created for it."""
    guard = update_guard_path() if guard_path is None else Path(guard_path)
    payload = read_update_guard(guard)
    try:
        guard.unlink(missing_ok=True)
    except OSError:
        return
    backup = _guard_backup_file(payload)
    if not remove_backup or backup is None:
        return
    # Only delete an archive this module wrote: never a user's own backup.
    try:
        parent = backup.parent.resolve()
        ours = backup.name.startswith(UPDATE_BACKUP_PREFIX) and parent in {
            backups_dir().resolve(),
            guard.parent.resolve(),
        }
    except (OSError, RuntimeError):
        ours = False
    if ours:
        backup.unlink(missing_ok=True)


def create_update_snapshot(
    icons_root: Path,
    settings: dict,
    *,
    from_version: str = APP_VERSION,
    to_version: str = "",
    active_theme: str = "",
    directory: Path | None = None,
    guard_path: Path | None = None,
    progress: ProgressCallback | None = None,
) -> dict:
    """Back up the library and record what the update must not lose."""
    backup = pre_update_backup_path(from_version, to_version, directory=directory)
    manifest = create_backup(
        icons_root,
        settings,
        backup,
        active_theme=active_theme,
        app_version=from_version,
        progress=progress,
    )
    themes = [str(theme_id) for theme_id in manifest.get("themes", [])]
    if not themes:
        # Nothing worth repairing later: leave no empty archive or marker.
        backup.unlink(missing_ok=True)
        return {"backup": None, "themes": []}
    write_update_guard(
        backup,
        themes,
        from_version=from_version,
        to_version=to_version,
        guard_path=guard_path,
    )
    return {"backup": backup, "themes": themes}


def _is_installed_theme(theme_dir: Path) -> bool:
    try:
        return (
            not theme_dir.is_symlink()
            and theme_dir.is_dir()
            and load_theme_info(theme_dir, include_missing=False) is not None
        )
    except OSError:
        return False


def restore_missing_themes_after_update(
    icons_root: Path,
    *,
    guard_path: Path | None = None,
    progress: ProgressCallback | None = None,
) -> dict:
    """Bring back the themes an update removed, and only those.

    Themes the user still has on disk are never touched, so a restore cannot
    overwrite a pack that was renamed or edited between the snapshot and the
    next launch.
    """
    report: dict[str, Any] = {
        "checked": False,
        "restored": [],
        "missing": [],
        "backup": "",
        "error": "",
    }
    guard = update_guard_path() if guard_path is None else Path(guard_path)
    payload = read_update_guard(guard)
    if payload is None:
        return report
    report["checked"] = True

    icons_root = Path(icons_root)
    invalid = {"", ".", ".."}
    recorded = [
        theme_id
        for theme_id in payload.get("themes", [])
        if theme_id not in invalid and "/" not in theme_id and "\\" not in theme_id
    ]
    missing = [theme_id for theme_id in recorded if not _is_installed_theme(icons_root / theme_id)]
    report["missing"] = missing
    backup = _guard_backup_file(payload)
    report["backup"] = str(backup) if backup is not None else ""

    if not missing:
        clear_update_guard(guard, remove_backup=True)
        return report
    if backup is None or not backup.is_file():
        report["error"] = tr(
            "update_restore_backup_missing", path=str(backup) if backup else ""
        )
        clear_update_guard(guard)
        return report
    try:
        result = restore_backup(backup, icons_root, theme_ids=missing, progress=progress)
    except (OSError, ValueError) as exc:
        # Keep the marker and the archive: a manual restore can still use them.
        report["error"] = str(exc)
        return report

    report["restored"] = list(result.get("restored_themes") or [])
    clear_update_guard(guard, remove_backup=bool(report["restored"]))
    return report


__all__ = [
    "create_backup", "inspect_backup", "restore_backup",
    "sanitize_settings_for_backup", "merge_restored_settings",
    "backups_dir", "update_guard_path", "pre_update_backup_path",
    "write_update_guard", "read_update_guard", "clear_update_guard",
    "create_update_snapshot", "restore_missing_themes_after_update",
]
