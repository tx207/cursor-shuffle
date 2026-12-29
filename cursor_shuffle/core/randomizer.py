"""Shuffle engine & atomic JSON settings persistence for Cursor Shuffle."""

from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import APP_SLUG, APP_VERSION, LEGACY_CONFIG_DIRS

from cursor_engines.folder_tree import FolderTree
from cursor_engines.windows_pack import CANONICAL_ROLES
from .host_env import user_dir

HOME = Path.home()
XDG_CONFIG_HOME = user_dir("XDG_CONFIG_HOME", HOME / ".config")
APPDATA = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming")
WIN_CONFIG_DIR = APPDATA / "cursor-shuffle"
CONFIG_DIR = WIN_CONFIG_DIR if sys.platform == "win32" else XDG_CONFIG_HOME / "cursor-shuffle"
CONFIG_FILE = CONFIG_DIR / "settings.json"

# CANONICAL_ROLES is owned by cursor_engines.windows_pack (the engine must be
# importable without this app package) and re-exported above for the many
# app modules that read it from here.

# Trigger situations
TRIGGER_IDS: tuple[str, ...] = (
    "timer",
    "clicks",
    "schedule",
    "per_role",
    "idle",
)
DEFAULT_TRIGGERS: tuple[str, ...] = ("timer", "per_role")

# Manual presses bypass the cooldown between automatic rotations.
AUTO_TRIGGER_COOLDOWN_SECONDS = 20.0

# While typing in a text field the pointer hides; this is how long after the
# last keypress it takes to come back (a short wait, so it does not flicker
# between keystrokes).
TYPING_CURSOR_DELAY_MIN_MS = 250
TYPING_CURSOR_DELAY_MAX_MS = 10_000
TYPING_CURSOR_DELAY_DEFAULT_MS = 1500

# Generated Mixed packs are never shuffle sources.
MIXED_THEME_ID = "CursorShuffleMixed"
MIXED_THEME_NAME = "Cursor Shuffle - Mixed"
_MIXED_PREFIX = "CursorShuffleMixed-"
_GENERATED_PREFIX = "CursorShuffle"


def is_mixed_theme_id(theme_id: object) -> bool:
    """True for the virtual Mixed id and generated ``CursorShuffleMixed-*`` ids."""
    tid = str(theme_id or "")
    return tid == MIXED_THEME_ID or tid.startswith(_MIXED_PREFIX)


def is_generated_theme_id(theme_id: object) -> bool:
    """True for app-generated packs (Mixed / Pinned / custom copies)."""
    tid = str(theme_id or "")
    return tid.startswith(_GENERATED_PREFIX)


def is_mixed_theme(theme: dict) -> bool:
    """True when a scanned theme record represents the live Mixed pack.

    Both Mixed and Pinned generation use the ``CursorShuffleMixed-`` prefix;
    the display name/metadata distinguishes them so a Pinned pack is not
    accidentally promoted to the special library entry.
    """
    if not isinstance(theme, dict):
        return False
    if theme.get("virtual") or theme.get("is_mixed") or theme.get("mixed"):
        return True
    name = str(theme.get("name") or "").lower()
    if "pinned" in name or "custom" in name:
        return False
    if str(theme.get("id") or "") == MIXED_THEME_ID:
        return True
    if is_mixed_theme_id(theme.get("id")):
        return True
    # Some callers generate a mixed theme with the generic CursorShuffle-
    # prefix.  Recognise that form only for app-managed records; an ordinary
    # user pack may happen to use the same display name.
    return bool(
        is_generated_theme_id(theme.get("id")) or theme.get("generated") or theme.get("generated_pack")
    ) and name == MIXED_THEME_NAME.lower()


def is_generated_theme(theme: dict) -> bool:
    """True when a scanned theme record is an app-generated artifact."""
    if not isinstance(theme, dict):
        return False
    if is_generated_theme_id(theme.get("id")) or is_mixed_theme(theme):
        return True
    return bool(theme.get("generated") or theme.get("generated_pack"))


def get_auto_cooldown(settings: dict) -> float:
    try:
        value = float(settings.get("auto_cooldown_seconds", AUTO_TRIGGER_COOLDOWN_SECONDS))
    except (TypeError, ValueError):
        value = AUTO_TRIGGER_COOLDOWN_SECONDS
    return max(0.0, min(600.0, value))


# Legacy 2.0 shuffle modes -> trigger migration map.
LEGACY_MODE_TO_TRIGGERS: dict[str, tuple[str, ...]] = {
    "theme_bag": ("timer",),
    "theme_random": ("timer",),
    "theme_cycle": ("timer",),
    "theme_weighted": ("timer",),
    "theme_no_repeat": ("timer",),
    "per_click": ("timer", "clicks"),
    "per_role": ("timer", "per_role"),
}


def get_config_dir() -> Path:
    """Return the per-user configuration directory for the current OS."""
    config_dir = WIN_CONFIG_DIR if sys.platform == "win32" else CONFIG_DIR
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def _get_config_file() -> Path:
    """Get the platform-appropriate config file path."""
    return get_config_dir() / "settings.json"


def default_settings() -> dict:
    return {
        "active_theme": "",
        "default_mode": False,
        "mixed_theme_id": "",
        "active_role_assignments": {},
        "size": 24,
        "interval_seconds": 1800,
        "random_enabled": True,
        "random_pool_mode": "selected",
        "random_included": [],
        "pack_folders": FolderTree.default_data(),
        "default_folder_seeded": True,
        "random_included_initialized": False,
        "shuffle_bag": [],
        "last_random_at": 0.0,
        "reset_timer_on_manual": True,
        "hotkey": "Ctrl+Alt+R",
        "gnome_shortcut": "<Primary><Alt>r",
        "close_behavior": "auto",
        "preview_inherit_parent": True,
        "instant_size_apply": True,
        "hide_cursor_while_typing": True,
        "typing_cursor_delay_ms": TYPING_CURSOR_DELAY_DEFAULT_MS,
        "shake_cursor_enlarge": True,
        "cursor_mappings": {},
        "custom_cursor_base_id": "",
        "language": "auto",
        "appearance": "dark",
        "sidebar_compact": None,
        "shuffle_triggers": list(DEFAULT_TRIGGERS),
        "triggers_migrated": True,
        "clicks_per_shuffle": 5,
        "shuffle_click_counter": 0,
        "schedule_times": "08:00,12:00,18:00",
        "last_schedule_fired": "",
        "idle_minutes": 5,
        "per_role_random_percent": 100,
        "per_role_avoid_last": True,
        "auto_cooldown_seconds": 20,
        "pinned_roles": {},
        "pack_hotkeys": {},
        "app_cursor_mappings": {},
        "role_bags": {},
        "per_role_last_assignments": {},
        "blz_guide_seen": False,
        "preview_click_hint_seen": False,
        # Legacy 2.0 keys, retained for migration and compatibility reads.
        "shuffle_mode": "theme_bag",
        "shuffle_avoid_repeat": True,
        "shuffle_recent_exclude": 3,
        "shuffle_history": [],
        "shuffle_stats": {},
    }


# ---------------------------------------------------------------------------
# Legacy config migration
# ---------------------------------------------------------------------------

def migrate_legacy_config(
    config_file: Path = CONFIG_FILE,
    legacy_dirs: tuple[str, ...] = LEGACY_CONFIG_DIRS,
    config_root: Path | None = None,
) -> bool:
    if config_file.is_file():
        return False
    root = config_root or config_file.parent.parent
    for legacy_name in legacy_dirs:
        legacy_dir = root / legacy_name
        legacy_settings = legacy_dir / "settings.json"
        if not legacy_settings.is_file():
            continue
        config_file.parent.mkdir(parents=True, exist_ok=True)
        created = False
        try:
            shutil.copy2(legacy_settings, config_file)
            created = True
        except OSError:
            try:
                config_file.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        originals = legacy_dir / "cursor-originals"
        target_originals = config_file.parent / "cursor-originals"
        if originals.is_dir() and not target_originals.exists():
            try:
                shutil.copytree(originals, target_originals, symlinks=False)
            except OSError:
                pass
        return created
    return False


def migrate_triggers(cfg: dict) -> None:
    triggers = [t for t in cfg.get("shuffle_triggers", []) if t in TRIGGER_IDS]
    if not cfg.get("triggers_migrated"):
        mode = cfg.get("shuffle_mode", "theme_bag")
        migrated = list(LEGACY_MODE_TO_TRIGGERS.get(mode, ("timer",)))
        if not cfg.get("random_enabled"):
            migrated = [t for t in migrated if t != "timer"]
        triggers = migrated
        cfg["triggers_migrated"] = True
    cfg["shuffle_triggers"] = [t for t in TRIGGER_IDS if t in set(triggers)]
    cfg["random_enabled"] = "timer" in cfg["shuffle_triggers"]
    # Migration hygiene only: purge retired startup settings without ever
    # interpreting them as a trigger. There is no startup shuffle situation.
    cfg.pop("random_on_start", None)
    cfg.pop("startup_delay_seconds", None)

    # The rotation interval used to be stored in whole minutes; convert it
    # once so the UI can offer sub-minute intervals (minimum 30 seconds).
    if "interval_seconds" not in cfg and "interval_minutes" in cfg:
        try:
            cfg["interval_seconds"] = max(30, int(cfg["interval_minutes"]) * 60)
        except (TypeError, ValueError):
            cfg["interval_seconds"] = 1800
    cfg.pop("interval_minutes", None)

    # Keep persisted/user-edited values inside the ranges exposed by the UI.
    limits = {
        "interval_seconds": (30, 86400, 1800),
        "clicks_per_shuffle": (1, 100, 5),
        "idle_minutes": (1, 480, 5),
        "per_role_random_percent": (10, 100, 100),
        "auto_cooldown_seconds": (0, 600, AUTO_TRIGGER_COOLDOWN_SECONDS),
    }
    for key, (minimum, maximum, fallback) in limits.items():
        try:
            value = int(cfg.get(key, fallback))
        except (TypeError, ValueError):
            value = int(fallback)
        cfg[key] = max(minimum, min(maximum, value))


_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def parse_schedule_times(raw: object) -> list[tuple[int, int]]:
    text = raw if isinstance(raw, str) else ""
    out: set[tuple[int, int]] = set()
    for part in text.split(","):
        m = _TIME_RE.match(part.strip())
        if m:
            out.add((int(m.group(1)), int(m.group(2))))
    return sorted(out)


_LOOSE_TIME_RE = re.compile(r"^(\d{1,2})(?:[:.hH]?(\d{2})|[:.hH])?$")


def normalize_schedule_times(text: str) -> tuple[str, list[str]]:
    """Turn typed times ("8, 12h30 1800") into "08:00,12:30,18:00" plus what is no time."""
    times: set[str] = set()
    wrong: list[str] = []
    for part in re.split(r"[,;\s]+", text.strip()):
        match = _LOOSE_TIME_RE.match(part)
        time_text = f"{int(match[1]):02d}:{match[2] or '00'}" if match else part
        if parse_schedule_times(time_text):
            times.add(time_text)
        elif part:
            wrong.append(part)
    return ",".join(sorted(times)), wrong


def _next_schedule_datetime(now: float | None = None, raw_times: object = None) -> datetime | None:
    import time as _time

    timestamp = _time.time() if now is None else now
    current = datetime.fromtimestamp(timestamp)
    if isinstance(raw_times, dict):
        raw_times = raw_times.get("schedule_times", "")
    times = parse_schedule_times(
        default_settings()["schedule_times"] if raw_times is None else raw_times
    )
    for day_offset in (0, 1):
        day = current + timedelta(days=day_offset)
        for hour, minute in times:
            candidate = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate > current:
                return candidate
    return None


def next_schedule_time(now: float | None = None, raw_times: object = None) -> tuple[int, int] | None:
    """Return the next ``(hour, minute)``, including next-day rollover."""
    candidate = _next_schedule_datetime(now, raw_times)
    return (candidate.hour, candidate.minute) if candidate is not None else None


def seconds_until_next_schedule(now: float | None = None, raw_times: object = None) -> float | None:
    """Return seconds until the next configured local wall-clock time."""
    import time as _time

    timestamp = _time.time() if now is None else now
    candidate = _next_schedule_datetime(timestamp, raw_times)
    return max(0.0, (candidate - datetime.fromtimestamp(timestamp)).total_seconds()) if candidate else None


# ---------------------------------------------------------------------------
# Settings persistence (atomic)
# ---------------------------------------------------------------------------

def _replace_wrong_types(settings: dict) -> None:
    """Drop values that an edited or damaged file has instead of what the app expects."""
    for key, default in default_settings().items():
        value = settings[key]
        if key == "shuffle_triggers":
            default = []  # without a valid choice nothing changes the cursor by itself
        if isinstance(default, bool):
            settings[key] = bool(value) if value in (0, 1) else default
        elif isinstance(default, (int, float)):
            try:
                number = float(value)
                settings[key] = type(default)(number) if math.isfinite(number) else default
            except (TypeError, ValueError, OverflowError):
                settings[key] = default
        elif default is not None and not isinstance(value, type(default)):
            settings[key] = default


def sanitize_settings(settings: dict) -> None:
    """Bring every value into a form, and a range, that the app can work with."""
    _replace_wrong_types(settings)
    migrate_triggers(settings)
    settings["size"] = max(16, min(64, settings["size"]))
    settings["shuffle_click_counter"] = max(0, settings["shuffle_click_counter"])
    for key in ("pinned_roles", "active_role_assignments", "per_role_last_assignments"):
        settings[key] = canonical_role_assignments(settings[key])
    settings["appearance"] = sanitize_appearance(settings["appearance"])
    settings["typing_cursor_delay_ms"] = sanitize_typing_cursor_delay_ms(
        settings["typing_cursor_delay_ms"]
    )
    if not isinstance(settings["sidebar_compact"], bool):
        settings["sidebar_compact"] = None
    for key in ("random_included", "shuffle_bag", "shuffle_history"):
        settings[key] = [item for item in settings[key] if isinstance(item, str)]
    settings["cursor_mappings"] = {
        theme_id: {target: source for target, source in mappings.items() if isinstance(source, str)}
        for theme_id, mappings in settings["cursor_mappings"].items()
        if isinstance(mappings, dict)
    }
    folders = FolderTree.from_dict(settings.get("pack_folders"))
    # Libraries created before the default folder existed get it once.  If the
    # user removes it later it stays removed.
    if not settings.get("default_folder_seeded"):
        folders.ensure_default_folder()
        settings["default_folder_seeded"] = True
    settings["pack_folders"] = folders.to_dict()
    settings.pop("preview_cursor_folders", None)
    settings["pack_hotkeys"] = {
        str(theme_id): str(accel)
        for theme_id, accel in settings.get("pack_hotkeys", {}).items()
        if isinstance(theme_id, str) and isinstance(accel, str) and accel.strip()
    } if isinstance(settings.get("pack_hotkeys"), dict) else {}
    settings["app_cursor_mappings"] = {
        str(app_id): str(theme_id)
        for app_id, theme_id in settings.get("app_cursor_mappings", {}).items()
        if isinstance(app_id, str) and app_id.strip() and isinstance(theme_id, str) and theme_id
    } if isinstance(settings.get("app_cursor_mappings"), dict) else {}
    settings["role_bags"] = {
        role: [item for item in value if isinstance(item, str)]
        for role, value in settings["role_bags"].items()
        if role in CANONICAL_ROLES and isinstance(value, list)
    }


def load_settings_file(config_file: Path | None = None) -> dict:
    cfg_file = config_file or _get_config_file()
    migrate_legacy_config(cfg_file)
    defaults = default_settings()
    if not cfg_file.is_file():
        return defaults
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8", errors="surrogateescape"))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    except OSError:
        return defaults
    except (ValueError, RecursionError):
        # The next save replaces the file; its content may still be of use.
        try:
            shutil.copy2(cfg_file, cfg_file.with_name(f"{cfg_file.stem}.damaged{cfg_file.suffix}"))
        except OSError:
            pass
        return defaults
    # Merge with defaults (handles new keys). A pre-triggers (2.0) file has
    # neither trigger key: it must still migrate from its legacy
    # shuffle_mode instead of silently inheriting the fresh-install
    # default triggers merged in below.
    legacy_triggers_file = "triggers_migrated" not in data and "shuffle_triggers" not in data
    # The interval used to be whole minutes; convert before defaults fill
    # in interval_seconds so an old file keeps its rotation period.
    if "interval_seconds" not in data and "interval_minutes" in data:
        try:
            data["interval_seconds"] = max(30, int(data["interval_minutes"]) * 60)
        except (TypeError, ValueError):
            pass
    for k, v in defaults.items():
        data.setdefault(k, v)
    if legacy_triggers_file:
        data["triggers_migrated"] = False
    sanitize_settings(data)
    return data


def save_settings_file(settings: dict, config_file: Path | None = None) -> None:
    cfg_file = config_file or _get_config_file()
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            errors="surrogateescape",  # a file name that is not UTF-8 can be a theme id
            dir=cfg_file.parent,
            prefix=f".{cfg_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp = Path(handle.name)
            json.dump(settings, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(cfg_file)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Sanitization helpers
# ---------------------------------------------------------------------------

APPEARANCE_MODES: tuple[str, ...] = ("dark", "light", "cute", "retro", "system")


def sanitize_appearance(mode: object) -> str:
    """Normalize the persisted ``appearance`` setting to dark/light/cute/retro/system."""
    value = str(mode or "").strip().lower()
    return value if value in APPEARANCE_MODES else "dark"


def sanitize_typing_cursor_delay_ms(value: object) -> int:
    """Clamp the wait before the pointer returns after typing stops."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return TYPING_CURSOR_DELAY_DEFAULT_MS
    if not math.isfinite(number):
        return TYPING_CURSOR_DELAY_DEFAULT_MS
    return max(TYPING_CURSOR_DELAY_MIN_MS, min(TYPING_CURSOR_DELAY_MAX_MS, int(round(number))))


def sanitize_triggers(triggers: object) -> list[str]:
    if not isinstance(triggers, list):
        return []
    return [t for t in triggers if isinstance(t, str) and t in TRIGGER_IDS]


def store_triggers(cfg: dict, triggers: object) -> None:
    """Set the triggers together with the flag that mirrors the timer."""
    cfg["shuffle_triggers"] = sanitize_triggers(triggers)
    cfg["random_enabled"] = "timer" in cfg["shuffle_triggers"]


def sanitize_pinned_roles(pinned: object) -> dict[str, str]:
    if not isinstance(pinned, dict):
        return {}
    return {
        str(role): str(theme_id)
        for role, theme_id in pinned.items()
        if role in CANONICAL_ROLES and isinstance(theme_id, str) and theme_id
    }


def canonical_role_assignments(assignments: object) -> dict[str, str]:
    """Validate persisted per-role theme assignments."""
    return sanitize_pinned_roles(assignments)


# ---------------------------------------------------------------------------
# Theme pool selection
# ---------------------------------------------------------------------------

def _theme_in_use(settings: dict) -> str:
    """The pack not to draw again: the one in use, or the one its changed copy was made from."""
    return settings.get("custom_cursor_base_id") or settings.get("active_theme") or ""


def ensure_pool_initialized(settings: dict, themes: list[dict]) -> bool:
    """Seed ``random_included`` on first run; return True when settings changed.

    Both the GUI and the headless CLI call this, so ``cursor-shuffle --random``
    (hotkey / autostart, before the window ever ran) starts from the same pool
    instead of reporting an empty shuffle pool.  An already-initialised config
    keeps whatever the user selected, including a deliberately empty pool.
    """
    if settings.get("random_included_initialized", False):
        return False
    sources = [t for t in themes if not is_generated_theme(t)]
    user_ids = [t["id"] for t in sources if t.get("user", False)]
    settings["random_included"] = user_ids or [t["id"] for t in sources]
    settings["random_included_initialized"] = True
    return True


def get_shuffle_pool(themes: list[dict], settings: dict) -> list[dict]:
    # Generated packs (Mixed / Pinned / custom copies) are artifacts, never
    # mixing sources — even when they are visible/pinned in the library.
    themes = [t for t in themes if not is_generated_theme(t)]
    mode = settings.get("random_pool_mode", "selected")
    if mode == "all":
        return themes
    if mode == "user_only":
        return [t for t in themes if t.get("user", False)]
    # "selected": an empty list means the user cleared the pool.  First-run
    # seeding lives in ensure_pool_initialized() so it happens once, on the
    # thread that owns the settings file.
    included = set(settings.get("random_included") or [])
    return [t for t in themes if t["id"] in included]


# ---------------------------------------------------------------------------
# Shuffle Bag (non-repeating random draw)
# ---------------------------------------------------------------------------

def bag_draw(
    pool_ids: list[str],
    bag: list[str],
    *,
    exclude_id: str = "",
    rng: Any = None,
) -> tuple[str, list[str]]:
    rng = rng or random
    pool_set = set(pool_ids)
    bag = [x for x in bag if x in pool_set]
    if not bag:
        bag = pool_ids.copy()
        rng.shuffle(bag)
    for i, item in enumerate(bag):
        if item != exclude_id:
            choice = bag.pop(i)
            return choice, bag
    # Only the excluded item is left in the bag.  Restart the cycle from the
    # other pool members before falling back to a repeat, otherwise the active
    # theme is redrawn even though fresh alternatives exist.
    alternatives = [x for x in pool_ids if x != exclude_id]
    if alternatives:
        bag = alternatives.copy()
        rng.shuffle(bag)
        choice = bag.pop(0)
        return choice, bag
    # Single-theme pool: repeating is the only option.
    choice = bag.pop(0)
    return choice, bag


def _plan_per_role(
    pool_ids: list[str],
    all_ids: set[str],
    settings: dict,
    rng: Any = None,
    base_id: str | None = None,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    rng = rng or random
    pinned = {r: tid for r, tid in sanitize_pinned_roles(settings.get("pinned_roles")).items() if tid in all_ids}
    try:
        percent = max(10, min(100, int(settings.get("per_role_random_percent", 100))))
    except (TypeError, ValueError):
        percent = 100
    avoid_last = bool(settings.get("per_role_avoid_last", True))
    last = settings.get("per_role_last_assignments", {}) or {}

    bags = {k: list(v) for k, v in (settings.get("role_bags", {}) or {}).items()}
    assignments: dict[str, str] = {}

    for role in CANONICAL_ROLES:
        if role in pinned:
            assignments[role] = pinned[role]
            continue
        if percent < 100:
            if base_id and rng.random() * 100 > percent:
                assignments[role] = base_id
                continue
        choice, remaining = bag_draw(
            pool_ids,
            bags.get(role, []),
            exclude_id=str(last.get(role, "") or "") if avoid_last else "",
            rng=rng,
        )
        bags[role] = remaining
        assignments[role] = choice

    return assignments, bags


def plan_mixed_shuffle(
    themes: list[dict],
    settings: dict,
    *,
    rng: Any = None,
) -> dict:
    """Plan one re-randomisation of the Mixed pack's components.

    Unlike :func:`plan_shuffle` this ignores triggers, the clicks counter
    and the automatic cooldown: pressing *Random* on the Mixed pack always
    re-rolls every eligible role from the shuffle pool (honouring pinned
    roles, ``per_role_random_percent`` and ``per_role_avoid_last``).
    Returns the same shape as :func:`plan_shuffle` (``triggered`` /
    ``reason`` / ``choice`` / ``role_assignments`` / bags / ``pool_size``).
    """
    rng = rng or random
    pool = get_shuffle_pool(themes, settings)
    pool_ids = [t["id"] for t in pool]
    result: dict = {
        "triggered": False,
        "reason": "",
        "choice": None,
        "role_assignments": None,
        "shuffle_bag": list(settings.get("shuffle_bag", []) or []),
        "role_bags": {k: list(v) for k, v in (settings.get("role_bags", {}) or {}).items()},
        "click_counter": int(settings.get("shuffle_click_counter", 0) or 0),
        "clicks_needed": max(1, int(settings.get("clicks_per_shuffle", 5) or 5)),
        "trigger": "mixed_random",
        "pool_size": len(pool),
    }
    if not pool:
        result["reason"] = "empty_pool"
        return result
    current_id = _theme_in_use(settings)
    # Pins may refer to a pack outside the selected pool, but generated
    # artifacts must never become sources for another generated mix.
    all_ids = {t["id"] for t in themes if not is_generated_theme(t)}
    base_id, result["shuffle_bag"] = bag_draw(
        pool_ids, result["shuffle_bag"], exclude_id=current_id, rng=rng,
    )
    base_choice = next(t for t in pool if t["id"] == base_id)
    assignments, new_bags = _plan_per_role(
        pool_ids, all_ids, settings, rng, base_id=base_id,
    )
    result.update(
        triggered=True,
        role_assignments=assignments,
        role_bags=new_bags,
        choice=base_choice,
    )
    return result


def plan_shuffle(
    themes: list[dict],
    settings: dict,
    *,
    trigger: str = "manual",
    rng: Any = None,
    now: float | None = None,
) -> dict:
    import time as _time

    rng = rng or random
    now = _time.time() if now is None else now
    triggers = sanitize_triggers(settings.get("shuffle_triggers"))
    pool = get_shuffle_pool(themes, settings)
    pool_ids = [t["id"] for t in pool]
    result: dict = {
        "triggered": False,
        "reason": "",
        "choice": None,
        "role_assignments": None,
        "shuffle_bag": list(settings.get("shuffle_bag", []) or []),
        "role_bags": {k: list(v) for k, v in (settings.get("role_bags", {}) or {}).items()},
        "click_counter": int(settings.get("shuffle_click_counter", 0) or 0),
        "clicks_needed": max(1, int(settings.get("clicks_per_shuffle", 5) or 5)),
        "trigger": trigger,
        "pool_size": len(pool),
    }
    if not pool:
        result["reason"] = "empty_pool"
        if trigger == "click" and "clicks" in triggers:
            counter = result["click_counter"] + 1
            result["click_counter"] = 0 if counter >= result["clicks_needed"] else counter
        return result

    # Only a real global mouse event feeds the clicks trigger.  In
    # particular, a Shuffle button, hotkey, tray item or CLI invocation is a
    # manual/forced request and must never advance this counter.
    if trigger == "click" and "clicks" in triggers:
        counter = result["click_counter"] + 1
        if counter < result["clicks_needed"]:
            result["click_counter"] = counter
            result["reason"] = "counted"
            return result
        result["click_counter"] = 0
    elif trigger == "click":
        result["reason"] = "clicks_disabled"
        return result
    elif trigger in ("manual", "force"):
        result["click_counter"] = 0

    # Click-driven rotations retain the old click-trigger behaviour of
    # bypassing the automatic cooldown; timer/schedule/idle still respect it.
    if trigger not in ("manual", "force", "click"):
        cooldown = get_auto_cooldown(settings)
        try:
            last = float(settings.get("last_random_at", 0.0) or 0.0)
        except (TypeError, ValueError):
            last = 0.0
        # A time in the future is from a clock that has been corrected since.
        if last > 0 and 0 <= now - last < cooldown:
            result["reason"] = "cooldown"
            return result

    current_id = _theme_in_use(settings)
    all_ids = {t["id"] for t in themes if not is_generated_theme(t)}
    pinned = {r: tid for r, tid in sanitize_pinned_roles(settings.get("pinned_roles")).items() if tid in all_ids}

    if "per_role" in triggers or trigger == "per_role":
        # Always draw a base theme.  It is used for roles kept at the base
        # percentage, as a fallback for missing cursor files, and by callers
        # that record the shuffle outcome.
        base_id, result["shuffle_bag"] = bag_draw(
            pool_ids, result["shuffle_bag"], exclude_id=current_id, rng=rng,
        )
        base_choice = next(t for t in pool if t["id"] == base_id)
        assignments, new_bags = _plan_per_role(
            pool_ids, all_ids, settings, rng, base_id=base_id,
        )
        result.update(
            triggered=True,
            role_assignments=assignments,
            role_bags=new_bags,
            choice=base_choice,
        )
        return result

    # --- default: whole-theme bag draw (+ pins override via mix) ----------
    choice_id, bag = bag_draw(
        pool_ids, result["shuffle_bag"], exclude_id=current_id, rng=rng,
    )
    choice = next(t for t in pool if t["id"] == choice_id)
    result.update(triggered=True, choice=choice, shuffle_bag=bag)
    if pinned:
        assignments = {role: choice_id for role in CANONICAL_ROLES}
        assignments.update(pinned)
        result["role_assignments"] = assignments
    return result


def record_shuffle_outcome(settings: dict, theme_id: str) -> None:
    if not theme_id:
        return
    history = [h for h in settings.get("shuffle_history", []) if isinstance(h, str)]
    history = [h for h in history if h != theme_id]
    history.insert(0, theme_id)
    settings["shuffle_history"] = history[:50]
    stats = settings.get("shuffle_stats", {})
    if not isinstance(stats, dict):
        stats = {}
    try:
        stats[theme_id] = int(stats.get(theme_id, 0) or 0) + 1
    except (TypeError, ValueError):
        stats[theme_id] = 1
    settings["shuffle_stats"] = stats


def status_report(settings: dict) -> dict:
    """What ``--status`` prints, with or without a running window."""
    default_mode = bool(settings.get("default_mode", False))
    return {
        "app": APP_SLUG,
        "version": APP_VERSION,
        "active_theme": "" if default_mode else settings.get("active_theme", ""),
        "default_mode": default_mode,
        "size": int(settings.get("size", 24)),
        "shuffle_bag_remaining": len(settings.get("shuffle_bag", [])),
        "random_enabled": bool(settings.get("random_enabled", False)),
        "triggers": sanitize_triggers(settings.get("shuffle_triggers")),
        "pinned_roles": sanitize_pinned_roles(settings.get("pinned_roles")),
        "click_counter": int(settings.get("shuffle_click_counter", 0) or 0),
        "clicks_per_shuffle": int(settings.get("clicks_per_shuffle", 5) or 5),
    }


# ---------------------------------------------------------------------------
# Trigger conflict detection
# ---------------------------------------------------------------------------

def detect_conflicts(settings: dict) -> list[dict]:
    triggers = set(sanitize_triggers(settings.get("shuffle_triggers")))
    pinned = sanitize_pinned_roles(settings.get("pinned_roles"))
    conflicts: list[dict] = []

    if "per_role" in triggers and pinned:
        conflicts.append({
            "id": "per_role_pin",
            "triggers": ("per_role",),
            "severity": "warn",
            "key": "conflict_per_role_pin",
        })

    try:
        interval = int(settings.get("interval_seconds", 1800) or 1800)
    except (TypeError, ValueError):
        interval = 1800
    clicks_n = max(1, int(settings.get("clicks_per_shuffle", 5) or 5))
    if "timer" in triggers and "clicks" in triggers and interval < 120 and clicks_n <= 3:
        conflicts.append({
            "id": "too_frequent",
            "triggers": ("timer", "clicks"),
            "severity": "warn",
            "key": "conflict_too_frequent",
        })

    if "idle" in triggers and "timer" in triggers:
        conflicts.append({
            "id": "idle_timer",
            "triggers": ("idle", "timer"),
            "severity": "info",
            "key": "conflict_idle_timer",
        })

    if "schedule" in triggers and "timer" in triggers:
        conflicts.append({
            "id": "schedule_timer",
            "triggers": ("schedule", "timer"),
            "severity": "info",
            "key": "conflict_schedule_timer",
        })

    if "clicks" in triggers and clicks_n == 1:
        conflicts.append({
            "id": "clicks_one",
            "triggers": ("clicks",),
            "severity": "info",
            "key": "conflict_clicks_one",
        })

    if not triggers:
        conflicts.append({
            "id": "manual_only",
            "triggers": (),
            "severity": "info",
            "key": "conflict_manual_only",
        })

    return conflicts


# ---------------------------------------------------------------------------
# Idle detection (Linux via xprintidle; Windows via GetLastInputInfo)
# ---------------------------------------------------------------------------

def idle_seconds() -> float | None:
    """Compatibility wrapper; use the active platform backend."""
    from ..platforms.factory import get_backend

    return get_backend().idle_seconds()


def idle_supported() -> bool:
    """Compatibility wrapper; use the active platform backend."""
    from ..platforms.factory import get_backend

    return get_backend().idle_supported()
