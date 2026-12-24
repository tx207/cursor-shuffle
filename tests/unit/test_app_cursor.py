"""Per-application cursor rules and per-pack hotkey conflict detection."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from cursor_shuffle.core.app_cursor import (
    mapping_for_app,
    normalize_app_id,
    pack_hotkey_conflict,
    sanitize_app_cursor_mappings,
    sanitize_pack_hotkeys,
    should_switch_app_cursor,
)
from cursor_shuffle.core.randomizer import load_settings_file, migrate_triggers


def test_normalize_app_id():
    assert normalize_app_id(" Firefox ") == "firefox"
    assert normalize_app_id("FIREFOX") == "firefox"
    assert normalize_app_id("") == ""
    assert normalize_app_id(None) == ""
    assert normalize_app_id(42) == ""


def test_sanitize_app_cursor_mappings_drops_junk():
    raw = {"Firefox": "PackA", "  ": "PackB", "code": 7, "Terminal": "", "Vim": " PackC "}
    assert sanitize_app_cursor_mappings(raw) == {"firefox": "PackA", "vim": "PackC"}
    assert sanitize_app_cursor_mappings("nope") == {}
    assert sanitize_app_cursor_mappings(None) == {}


def test_mapping_for_app_is_case_insensitive():
    mappings = {"firefox": "PackA", "code": "PackB"}
    assert mapping_for_app(mappings, "Firefox") == "PackA"
    assert mapping_for_app(mappings, "FIREFOX") == "PackA"
    assert mapping_for_app(mappings, "nano") is None
    assert mapping_for_app({}, "firefox") is None


def test_should_switch_requires_a_focus_change_and_a_valid_pack():
    mappings = {"firefox": "PackA", "code": "PackB"}
    kwargs = dict(
        mappings=mappings,
        available_theme_ids={"PackA", "PackB", "PackC"},
        current_theme_id="PackC",
        default_mode=False,
    )
    # First sight of a mapped app switches.
    assert should_switch_app_cursor(previous_app=None, current_app="Firefox", **kwargs) == "PackA"
    # Same app again: no re-apply.
    assert should_switch_app_cursor(previous_app="firefox", current_app="Firefox", **kwargs) is None
    # Unmapped app leaves the current cursor alone.
    assert should_switch_app_cursor(previous_app="firefox", current_app="nano", **kwargs) is None
    # A mapped pack that is no longer installed is ignored.
    assert should_switch_app_cursor(
        previous_app="nano", current_app="code", **{**kwargs, "available_theme_ids": {"PackA"}}
    ) is None
    # Already showing the mapped pack.
    assert should_switch_app_cursor(
        previous_app="nano", current_app="firefox", **{**kwargs, "current_theme_id": "PackA"}
    ) is None
    # System Default pauses everything.
    assert should_switch_app_cursor(
        previous_app="nano", current_app="firefox", **{**kwargs, "default_mode": True}
    ) is None


def test_pack_hotkey_conflict_detection():
    hotkeys = {"PackA": "Ctrl+Alt+1", "PackB": "Ctrl+Alt+2"}
    assert pack_hotkey_conflict(hotkeys, "PackC", "Ctrl+Alt+1", "Ctrl+Alt+R") == "PackA"
    assert pack_hotkey_conflict(hotkeys, "PackC", "ctrl+alt+2", "Ctrl+Alt+R") == "PackB"
    assert pack_hotkey_conflict(hotkeys, "PackC", "Ctrl+Alt+R", "Ctrl+Alt+R") == "global"
    # Re-assigning the same pack's own accel is fine.
    assert pack_hotkey_conflict(hotkeys, "PackA", "Ctrl+Alt+1", "Ctrl+Alt+R") is None
    assert pack_hotkey_conflict(hotkeys, "PackC", "Ctrl+Alt+9", "Ctrl+Alt+R") is None
    assert pack_hotkey_conflict(hotkeys, "PackC", "", "Ctrl+Alt+R") is None


def test_sanitize_pack_hotkeys():
    assert sanitize_pack_hotkeys({"PackA": "Ctrl+Alt+1", "PackB": "  ", "PackC": 3}) == {
        "PackA": "Ctrl+Alt+1"
    }
    assert sanitize_pack_hotkeys(None) == {}


def test_legacy_interval_minutes_migrate_to_seconds():
    cfg = {"interval_minutes": 45, "shuffle_triggers": ["timer"]}
    migrate_triggers(cfg)
    assert cfg["interval_seconds"] == 2700
    assert "interval_minutes" not in cfg

    # Sub-minute floors: 1 minute becomes 60 s, never below 30 s.
    cfg = {"interval_minutes": 0, "shuffle_triggers": ["timer"]}
    migrate_triggers(cfg)
    assert cfg["interval_seconds"] == 30

    # An explicit interval_seconds wins over the legacy key.
    cfg = {"interval_minutes": 45, "interval_seconds": 90, "shuffle_triggers": ["timer"]}
    migrate_triggers(cfg)
    assert cfg["interval_seconds"] == 90


def test_load_settings_file_converts_legacy_interval():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "settings.json"
        path.write_text(json.dumps({"interval_minutes": 15}), encoding="utf-8")
        loaded = load_settings_file(path)
    assert loaded["interval_seconds"] == 900
    assert "interval_minutes" not in loaded


def test_load_settings_file_clamps_interval_to_thirty_seconds():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "settings.json"
        path.write_text(json.dumps({"interval_seconds": 5}), encoding="utf-8")
        loaded = load_settings_file(path)
    assert loaded["interval_seconds"] == 30
