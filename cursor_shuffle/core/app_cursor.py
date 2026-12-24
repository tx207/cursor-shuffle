"""Per-application cursor rules: which pack to show when an app is focused.

Pure logic only (no Qt, no platform calls) so the mapping decisions can be
unit-tested headlessly.  The platform backends report the focused app's
stable id (window class on X11, executable name on Windows/Hyprland); the UI
polls them and asks this module whether a switch is due.

Mappings are stored as ``{app_id: theme_id}``.  Lookup is exact first, then
case-insensitive, so ``Firefox`` and ``firefox`` resolve to the same rule.
"""

from __future__ import annotations

from typing import Mapping


def normalize_app_id(app_id: object) -> str:
    """Canonical form of a focused-app id, or ``""`` when unusable."""
    if not isinstance(app_id, str):
        return ""
    return app_id.strip().lower()


def sanitize_app_cursor_mappings(raw: object) -> dict[str, str]:
    """Keep only ``str -> str`` entries with a usable app id and pack id."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for app_id, theme_id in raw.items():
        key = normalize_app_id(app_id)
        if key and isinstance(theme_id, str) and theme_id.strip():
            out[key] = theme_id.strip()
    return out


def mapping_for_app(mappings: Mapping[str, str], app_id: object) -> str | None:
    """The pack mapped for ``app_id``, or ``None`` when unmapped."""
    key = normalize_app_id(app_id)
    if not key or not mappings:
        return None
    if key in mappings:
        return mappings[key]
    for stored, theme_id in mappings.items():
        if normalize_app_id(stored) == key:
            return theme_id
    return None


def should_switch_app_cursor(
    *,
    previous_app: str | None,
    current_app: str | None,
    mappings: Mapping[str, str],
    available_theme_ids: set[str],
    current_theme_id: str,
    default_mode: bool,
) -> str | None:
    """Decide which pack the focus change calls for, if any.

    Returns the mapped theme id only when the focused app actually changed,
    a rule exists for it, the pack is still installed, and it is not already
    the active pack.  Unmapped apps never force a switch (the current cursor
    is left alone), and nothing happens while System Default pauses the app.
    """
    if default_mode:
        return None
    current = normalize_app_id(current_app)
    if not current or current == normalize_app_id(previous_app):
        return None
    mapped = mapping_for_app(mappings, current)
    if not mapped or mapped not in available_theme_ids:
        return None
    if mapped == current_theme_id:
        return None
    return mapped


def sanitize_pack_hotkeys(raw: object) -> dict[str, str]:
    """Keep only ``theme_id -> accel`` entries with a non-empty accel."""
    if not isinstance(raw, dict):
        return {}
    return {
        str(theme_id): str(accel)
        for theme_id, accel in raw.items()
        if isinstance(theme_id, str) and theme_id
        and isinstance(accel, str) and accel.strip()
    }


def pack_hotkey_conflict(
    hotkeys: Mapping[str, str], theme_id: str, accel: str, global_hotkey: str
) -> str | None:
    """Who already owns ``accel`` (``"global"`` or another theme id), if any.

    Comparison is case-insensitive on the stored portable text, which callers
    keep normalized via ``QKeySequence``.  Re-assigning the same pack's own
    accel is not a conflict.
    """
    wanted = (accel or "").strip().lower()
    if not wanted:
        return None
    if (global_hotkey or "").strip().lower() == wanted:
        return "global"
    for owner, existing in hotkeys.items():
        if owner != theme_id and (existing or "").strip().lower() == wanted:
            return owner
    return None


__all__ = [
    "mapping_for_app",
    "normalize_app_id",
    "pack_hotkey_conflict",
    "sanitize_app_cursor_mappings",
    "sanitize_pack_hotkeys",
    "should_switch_app_cursor",
]
