"""Portable, validated Cursor Shuffle backup and restore."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from . import APP_VERSION
from .i18n import tr
from .randomizer import (
    canonical_role_assignments,
    default_settings,
    get_config_dir,
    load_settings_file,
    sanitize_pinned_roles,
    sanitize_triggers,
    save_settings_file,
)
from .xcursor import get_user_theme_dirs, load_theme_info

MANIFEST_VERSION = 1
BACKUP_MANIFEST_NAME = "manifest.json"
SETTINGS_NAME = "settings.json"
THEMES_DIR_NAME = "themes"
BACKUP_ROOT_NAME = "cursor-shuffle-backup"
BACKUP_FORMAT = "cursor-shuffle-backup"

# Backups are user-initiated and may legitimately be large, but restore must
# never let a crafted archive fill the disk before validation finishes.
MAX_BACKUP_MEMBERS = 200_000
MAX_BACKUP_ENTRY_BYTES = 1024 * 1024 * 1024
MAX_BACKUP_TOTAL_BYTES = 2 * 1024 * 1024 * 1024

PORTABLE_SETTINGS_KEYS = {
    "size", "interval_minutes", "random_pool_mode", "random_included",
    "reset_timer_on_manual", "hotkey", "gnome_shortcut", "close_behavior",
    "preview_inherit_parent", "instant_size_apply", "language", "appearance",
    "shuffle_triggers", "clicks_per_shuffle", "startup_delay_seconds",
    "schedule_times", "idle_minutes", "per_role_random_percent",
    "per_role_avoid_last", "auto_cooldown_seconds", "pinned_roles",
    "active_role_assignments",
}
NON_PORTABLE_KEYS = {
    "active_theme", "default_mode", "shuffle_bag", "role_bags", "last_random_at", "last_shuffle_theme_id",
    "shuffle_click_counter", "per_role_last_assignments", "random_enabled",
    "random_on_start", "random_included_initialized", "cursor_mappings",
    "custom_cursor_base_id", "blz_guide_seen", "preview_click_hint_seen", "triggers_migrated",
    "last_schedule_fired", "shuffle_mode", "shuffle_avoid_repeat",
    "shuffle_recent_exclude", "shuffle_history", "shuffle_stats",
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
    current["pinned_roles"] = sanitize_pinned_roles(current.get("pinned_roles", {}))
    current["shuffle_triggers"] = sanitize_triggers(current.get("shuffle_triggers", []))
    current["active_role_assignments"] = canonical_role_assignments(current.get("active_role_assignments", {}))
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
        raise ValueError(f"Unsafe path in archive: {name}")
    return normalized.strip("/")


def _read_manifest(archive: zipfile.ZipFile) -> tuple[dict, str]:
    manifests = [
        name for name in archive.namelist()
        if name.replace("\\", "/").strip("/").rsplit("/", 1)[-1] == BACKUP_MANIFEST_NAME
    ]
    if len(manifests) != 1:
        raise ValueError("Invalid backup: missing or ambiguous manifest")
    manifest_name = _safe_member_name(manifests[0])
    try:
        manifest = json.loads(archive.read(manifests[0]).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid backup manifest") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT or manifest.get("version") != MANIFEST_VERSION:
        raise ValueError("Unsupported or invalid backup manifest")
    root = manifest_name.rsplit("/", 1)[0] if "/" in manifest_name else ""
    if root not in ("", BACKUP_ROOT_NAME):
        raise ValueError("Invalid backup root")
    if not isinstance(manifest.get("settings", {}), dict) or not isinstance(manifest.get("links", []), list):
        raise ValueError("Invalid backup settings or link metadata")
    themes = manifest.get("themes")
    if not isinstance(themes, list) or not all(isinstance(item, str) and item and "/" not in item and item not in (".", "..") for item in themes):
        raise ValueError("Invalid theme list in backup")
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
            raise ValueError("Backup member is outside its manifest root")
        mode = member.external_attr >> 16
        if stat.S_ISLNK(mode):
            # Links are represented explicitly in the manifest, never as
            # platform-specific ZIP entries that extractors may follow.
            raise ValueError("ZIP symlink entries are not accepted in backups")
        if member.is_dir():
            continue
        relative = name[len(expected_prefix):] if expected_prefix else name
        if relative not in (BACKUP_MANIFEST_NAME, SETTINGS_NAME) and not relative.startswith(f"{THEMES_DIR_NAME}/"):
            raise ValueError(f"Unexpected backup member: {name}")
    return manifest, root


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


def _validate_theme_tree(theme_dir: Path) -> list[tuple[str, str]]:
    if theme_dir.is_symlink() or not theme_dir.is_dir() or not (theme_dir / "index.theme").is_file():
        raise ValueError(f"Invalid theme in backup: {theme_dir.name}")
    if not load_theme_info(theme_dir):
        raise ValueError(f"Invalid theme metadata: {theme_dir.name}")
    root = theme_dir.resolve()
    links: list[tuple[str, str]] = []
    for path in theme_dir.rglob("*"):
        if not path.is_symlink():
            continue
        target = path.resolve(strict=True)
        if not target.is_relative_to(root):
            raise ValueError(f"Cursor symlink escapes theme: {path}")
        links.append((path.relative_to(theme_dir).as_posix(), os.readlink(path)))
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
        with zipfile.ZipFile(temporary_output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            if icons_root.is_dir():
                for theme_dir in sorted(icons_root.iterdir(), key=lambda path: path.name.lower()):
                    if theme_dir.is_symlink() or not theme_dir.is_dir() or theme_dir.name.startswith("CursorShuffle-"):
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
    with zipfile.ZipFile(zip_path) as archive:
        manifest, _root = _validate_archive(archive)
    return manifest


def restore_backup(
    zip_path: Path,
    icons_root: Path,
    *,
    settings: dict | None = None,
    safety_backup_dir: Path | None = None,
) -> dict:
    """Validate and restore all themes before merging portable settings."""
    icons_root = Path(icons_root)
    target_settings = default_settings() if settings is None else settings
    with tempfile.TemporaryDirectory(prefix="cursor-shuffle-restore-") as tmp:
        tmp_path = Path(tmp)
        with zipfile.ZipFile(zip_path) as archive:
            manifest, root_name = _validate_archive(archive)
            backup_root = _extract_regular_files(archive, root_name, tmp_path)

        themes_dir = backup_root / THEMES_DIR_NAME
        restored_themes = list(manifest.get("themes", []))
        for theme_id in restored_themes:
            theme_dir = themes_dir / theme_id
            _validate_theme_tree(theme_dir)

        # Materialise validated links after all regular files exist.
        for link in manifest.get("links", []):
            if not isinstance(link, dict) or set(link) != {"theme", "path", "target"}:
                raise ValueError("Invalid symlink metadata")
            theme_id, relative, target_name = link["theme"], link["path"], link["target"]
            if theme_id not in restored_themes or not all(isinstance(value, str) for value in link.values()):
                raise ValueError("Invalid symlink metadata")
            relative_path = Path(_safe_member_name(relative))
            theme_dir = themes_dir / theme_id
            link_path = theme_dir / relative_path
            target_path = (link_path.parent / target_name).resolve()
            if not link_path.parent.is_relative_to(theme_dir) or not target_path.is_relative_to(theme_dir.resolve()) or not target_path.exists():
                raise ValueError("Unsafe symlink in backup")
            if link_path.exists() or link_path.is_symlink():
                raise ValueError("Duplicate symlink in backup")
            try:
                os.symlink(target_name, link_path)
            except (OSError, NotImplementedError):
                shutil.copy2(target_path, link_path)

        for theme_id in restored_themes:
            _validate_theme_tree(themes_dir / theme_id)

        icons_root.mkdir(parents=True, exist_ok=True)
        safety_root = Path(safety_backup_dir) if safety_backup_dir else get_config_dir() / "backups"
        safety_root.mkdir(parents=True, exist_ok=True)
        moved: list[tuple[Path, Path]] = []
        installed: list[Path] = []
        try:
            for theme_id in restored_themes:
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
                shutil.copytree(source, target, symlinks=True)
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


def collect_user_themes() -> list[dict[str, Any]]:
    themes: list[dict[str, Any]] = []
    for base in get_user_theme_dirs():
        if not base.is_dir():
            continue
        for theme_dir in base.iterdir():
            if theme_dir.is_symlink() or not theme_dir.is_dir() or theme_dir.name.startswith("CursorShuffle-"):
                continue
            info = load_theme_info(theme_dir)
            if info:
                _validate_theme_tree(theme_dir)
                themes.append(info)
    return themes


def create_backup_zip(output_path: Path) -> tuple[bool, str]:
    """Compatibility wrapper using the current user's themes/settings."""
    try:
        settings = load_settings_file()
        base = get_user_theme_dirs()[0]
        manifest = create_backup(base, settings, Path(output_path), active_theme=settings.get("active_theme", ""))
        return True, f"Backup created: {output_path} ({len(manifest['themes'])} themes)"
    except Exception as exc:
        return False, f"Backup failed: {exc}"


def restore_from_backup(zip_path: Path) -> tuple[bool, str]:
    """Compatibility wrapper restoring into the current user's theme dir."""
    try:
        settings = load_settings_file()
        result = restore_backup(Path(zip_path), get_user_theme_dirs()[0], settings=settings)
        save_settings_file(settings)
        return True, f"Restored {len(result['restored_themes'])} themes and settings from backup"
    except Exception as exc:
        return False, f"Restore failed: {exc}"


# Re-exported for callers that imported these helpers from backup.py.
__all__ = [
    "create_backup", "create_backup_zip", "inspect_backup", "restore_backup",
    "restore_from_backup", "load_settings_file", "save_settings_file",
    "sanitize_settings_for_backup", "merge_restored_settings",
]
