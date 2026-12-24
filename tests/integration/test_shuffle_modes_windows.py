"""Cursor Shuffle 2.0 tests: shuffle modes, Windows import, cursor fix, migration."""
from __future__ import annotations

import json
import os
import random
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

# The GUI tests need the full Qt stack (QtWidgets plus the X11/OpenGL system
# libraries).  A missing Qt *package* and a Qt package whose shared libraries
# cannot load both have to skip, not error, so the Qt-free logic suite still
# runs on minimal machines and in containers.
try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cursor_shuffle import APP_NAME, APP_VERSION  # noqa: E402
from cursor_shuffle.cursors.cursor_customization import generate_mixed_cursor_theme  # noqa: E402
from cursor_shuffle.core.i18n import Translator  # noqa: E402
from cursor_shuffle.core.randomizer import (  # noqa: E402
    CANONICAL_ROLES,
    bag_draw,
    default_settings,
    detect_conflicts,
    load_settings_file,
    migrate_legacy_config,
    parse_schedule_times,
    plan_shuffle,
    record_shuffle_outcome,
)
from cursor_shuffle import ui as ui_module  # noqa: E402
from cursor_shuffle.ui import (  # noqa: E402
    BLZ_DOWNLOAD_LINKS,
    BlzGuideDialog,
    CheckerboardCanvas,
    CursorPreviewWidget,
)
from cursor_shuffle.cursors.cur_image import parse_windows_cursor  # noqa: E402
from cursor_shuffle.ui.views.about import (  # noqa: E402
    launch_uninstaller,
    windows_uninstall_executable,
)
from cursor_engines.windows_pack import (  # noqa: E402
    build_windows_theme,
    map_windows_filename,
    parse_install_inf,
)
from cursor_shuffle.cursors.xcursor import (  # noqa: E402
    get_thumbnail_if_cached,
    load_theme_info,
    parse_xcursor_images,
    prime_thumbnail_cache,
)


def _symlink(target, link) -> None:
    """Create a symlink or skip the test where the OS refuses to."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - Windows
        raise unittest.SkipTest(f"symlinks unavailable: {exc}")


# QWidget/QPixmap tests below need a GUI application even when run standalone.
_APP = QApplication.instance() or QApplication([])


def make_dib_cur(path: Path, w: int = 16, h: int = 16, xhot: int = 3, yhot: int = 5) -> None:
    dib_hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    dib = dib_hdr + b"\x00\x00\xff\xff" * (w * h) + b"\x00" * (((w + 31) // 32) * 4 * h)
    entry = struct.pack("<BBBBHHII", w, h, 0, 0, xhot, yhot, len(dib), 6 + 16)
    path.write_bytes(struct.pack("<HHH", 0, 2, 1) + entry + dib)


def make_cur_blob(w: int = 16, h: int = 16) -> bytes:
    dib_hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    dib = dib_hdr + b"\x00\xff\x00\xff" * (w * h) + b"\x00" * 64
    entry = struct.pack("<BBBBHHII", w, h, 0, 0, 2, 2, len(dib), 22)
    return struct.pack("<HHH", 0, 2, 1) + entry + dib


def make_ani(path: Path, frames: int = 3) -> None:
    def chunk(cid: bytes, body: bytes) -> bytes:
        return cid + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) % 2 else b"")

    anih = struct.pack("<IIIIIIIIII", 36, frames, frames, 16, 16, 32, 1, 6, 0, 0)
    fram_body = b"fram" + b"".join(chunk(b"icon", make_cur_blob()) for _ in range(frames))
    fram = b"LIST" + struct.pack("<I", len(fram_body)) + fram_body
    body = b"ACON" + chunk(b"anih", anih) + fram
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def make_cur_blob_multi(entries) -> bytes:
    """ICONDIR blob with several (size, xhot, yhot, bgra) entries."""
    def dib(w, h, bgra):
        hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
        return hdr + bytes(bgra) * (w * h) + b"\x00" * (((w + 31) // 32) * 4 * h)

    blobs = [dib(s, s, c) for s, _x, _y, c in entries]
    out = bytearray(struct.pack("<HHH", 0, 2, len(entries)))
    offset = 6 + 16 * len(entries)
    for (size, xh, yh, _c), d in zip(entries, blobs):
        out += struct.pack("<BBBBHHII", size, size, 0, 0, xh, yh, len(d), offset)
        offset += len(d)
    for d in blobs:
        out += d
    return bytes(out)


def make_xcursor(path: Path, size: int = 16, xhot: int = 4, yhot: int = 6) -> None:
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
    toc = struct.pack("<III", 0xFFFD0002, size, 16 + 12)
    chunk_hdr = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, size, 1, size, size, xhot, yhot, 50)
    pixels = b"\x00\x80\xff\xff" * (size * size)
    path.write_bytes(header + toc + chunk_hdr + pixels)





def _pool(n: int = 4) -> list[dict]:
    return [{"id": f"t{i}", "name": f"T{i}", "user": True, "path": f"/themes/t{i}"} for i in range(n)]


def _settings(**overrides) -> dict:
    cfg = default_settings()
    cfg.update({"random_pool_mode": "all", "active_theme": "", "shuffle_bag": []})
    cfg.update(overrides)
    return cfg


class TestShuffleTriggers(unittest.TestCase):
    """One bag mechanism; many trigger situations; pinned roles; conflicts."""

    def test_bag_cycles_without_repeat(self):
        cfg = _settings()
        seen = []
        for _ in range(4):
            plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=random.Random(7))
            self.assertTrue(plan["triggered"])
            seen.append(plan["choice"]["id"])
            cfg["active_theme"] = plan["choice"]["id"]
            cfg["shuffle_bag"] = plan["shuffle_bag"]
        self.assertEqual(len(set(seen)), 4)

    def test_bag_never_repeats_active_theme(self):
        for seed in range(20):
            cfg = _settings(active_theme="t0")
            plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=random.Random(seed))
            self.assertNotEqual(plan["choice"]["id"], "t0")

    def test_clicks_trigger_counts_global_mouse_events_until_threshold(self):
        cfg = _settings(shuffle_triggers=["clicks"], clicks_per_shuffle=3)
        rng = random.Random(1)
        for expected in (1, 2):
            plan = plan_shuffle(_pool(), cfg, trigger="click", rng=rng)
            self.assertFalse(plan["triggered"])
            self.assertEqual(plan["reason"], "counted")
            self.assertEqual(plan["click_counter"], expected)
            cfg["shuffle_click_counter"] = plan["click_counter"]
        plan = plan_shuffle(_pool(), cfg, trigger="click", rng=rng)
        self.assertTrue(plan["triggered"])
        self.assertEqual(plan["click_counter"], 0)
        self.assertIsNotNone(plan["choice"])

    def test_manual_shuffle_does_not_count_towards_global_clicks(self):
        cfg = _settings(shuffle_triggers=["clicks"], clicks_per_shuffle=3,
                       shuffle_click_counter=2)
        plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=random.Random(1))
        self.assertTrue(plan["triggered"])
        self.assertEqual(plan["click_counter"], 0)

    def test_manual_fires_immediately_when_clicks_trigger_off(self):
        cfg = _settings(shuffle_click_counter=4, clicks_per_shuffle=5)
        plan = plan_shuffle(_pool(), cfg, trigger="manual")
        self.assertTrue(plan["triggered"])
        self.assertEqual(plan["click_counter"], 0)

    def test_auto_triggers_respect_cooldown_but_manual_and_force_bypass(self):
        cfg = _settings(shuffle_triggers=["timer"], last_random_at=1000.0)
        plan = plan_shuffle(_pool(), cfg, trigger="timer", now=1005.0)
        self.assertFalse(plan["triggered"])
        self.assertEqual(plan["reason"], "cooldown")
        for trig in ("manual", "force"):
            plan = plan_shuffle(_pool(), cfg, trigger=trig, now=1005.0)
            self.assertTrue(plan["triggered"], trig)

    def test_per_role_assigns_every_role_and_pins_win(self):
        cfg = _settings(
            shuffle_triggers=["per_role"],
            pinned_roles={"pointer": "t2", "wait": "t1"},
        )
        plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=random.Random(3))
        self.assertTrue(plan["triggered"])
        assignments = plan["role_assignments"]
        self.assertEqual(set(assignments), set(CANONICAL_ROLES))
        self.assertEqual(assignments["pointer"], "t2")  # pinned pack wins
        self.assertEqual(assignments["wait"], "t1")
        self.assertTrue(set(assignments.values()) <= {f"t{i}" for i in range(4)})

    def test_per_role_bags_do_not_repeat_per_role(self):
        cfg = _settings(shuffle_triggers=["per_role"])
        seen = {role: [] for role in CANONICAL_ROLES}
        rng = random.Random(11)
        for _ in range(4):
            plan = plan_shuffle(_pool(), cfg, trigger="timer", rng=rng, now=2000.0)
            self.assertTrue(plan["triggered"])
            for role, tid in plan["role_assignments"].items():
                seen[role].append(tid)
            cfg["role_bags"] = plan["role_bags"]
            cfg["per_role_last_assignments"] = plan["role_assignments"]
        for role, draws in seen.items():
            self.assertEqual(len(set(draws)), 4, role)

    def test_pins_override_whole_theme_activation(self):
        # Whole-theme path explicitly: with the per-role trigger enabled a
        # manual shuffle would plan each role independently instead.
        cfg = _settings(pinned_roles={"text": "t3"}, shuffle_triggers=["timer"])
        plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=random.Random(5))
        self.assertTrue(plan["triggered"])
        assignments = plan["role_assignments"]
        self.assertIsNotNone(assignments)
        self.assertEqual(assignments["text"], "t3")
        self.assertEqual(assignments["default"], plan["choice"]["id"])

    def test_pin_may_come_from_outside_pool(self):
        themes = _pool() + [{"id": "outside", "name": "Out", "user": True, "path": "/themes/out"}]
        cfg = _settings(
            random_pool_mode="selected",
            random_included=["t0", "t1"],
            pinned_roles={"pointer": "outside"},
        )
        plan = plan_shuffle(themes, cfg, trigger="manual", rng=random.Random(2))
        self.assertEqual(plan["role_assignments"]["pointer"], "outside")
        self.assertIn(plan["choice"]["id"], ("t0", "t1"))

    def test_empty_pool_never_triggers_but_global_click_still_counts(self):
        cfg = _settings(
            shuffle_triggers=["clicks"], clicks_per_shuffle=3,
            random_pool_mode="selected", random_included=[],
        )
        plan = plan_shuffle(_pool(), cfg, trigger="click")
        self.assertFalse(plan["triggered"])
        self.assertEqual(plan["reason"], "empty_pool")
        self.assertEqual(plan["pool_size"], 0)
        self.assertEqual(plan["click_counter"], 1)

    def test_conflicts_flagged(self):
        warn_ids = {c["id"] for c in detect_conflicts(_settings(
            shuffle_triggers=["per_role"], pinned_roles={"pointer": "t1"}))}
        self.assertIn("per_role_pin", warn_ids)
        frequent = detect_conflicts(_settings(
            shuffle_triggers=["timer", "clicks"], interval_seconds=60, clicks_per_shuffle=2))
        self.assertIn("too_frequent", {c["id"] for c in frequent})
        self.assertEqual([c["severity"] for c in frequent if c["id"] == "too_frequent"], ["warn"])
        idle_timer = detect_conflicts(_settings(shuffle_triggers=["idle", "timer"]))
        self.assertIn("idle_timer", {c["id"] for c in idle_timer})
        manual_only = detect_conflicts(_settings(shuffle_triggers=[]))
        self.assertIn("manual_only", {c["id"] for c in manual_only})
        clean = detect_conflicts(_settings(shuffle_triggers=["timer"]))
        self.assertEqual(clean, [])

    def test_record_outcome_updates_history_and_stats(self):
        cfg = default_settings()
        record_shuffle_outcome(cfg, "t1")
        record_shuffle_outcome(cfg, "t2")
        record_shuffle_outcome(cfg, "t1")
        self.assertEqual(cfg["shuffle_history"], ["t1", "t2"])
        self.assertEqual(cfg["shuffle_stats"], {"t1": 2, "t2": 1})

    def test_per_role_percent_keeps_most_roles_on_base(self):
        cfg = _settings(
            shuffle_triggers=["per_role"],
            per_role_random_percent=10,
            pinned_roles={"pointer": "t2"},
        )
        plan = plan_shuffle(_pool(), cfg, trigger="timer", rng=random.Random(4), now=3000.0)
        self.assertTrue(plan["triggered"])
        self.assertIsNotNone(plan["choice"])  # base theme drawn for the kept roles
        base_id = plan["choice"]["id"]
        assignments = plan["role_assignments"]
        self.assertEqual(assignments["pointer"], "t2")  # pin always wins
        changed = [r for r, tid in assignments.items() if tid != base_id and r != "pointer"]
        # 10% of 14 unpinned roles -> 1 randomised role may land off-base;
        # at most 2 can differ (the randomised ones), the rest stay on base.
        self.assertLessEqual(len(changed), 2)

    def test_bag_draw_skips_excluded_id_deterministically(self):
        """The exclusion must not depend on rng luck or bag ordering."""
        # Excluded id is first in the bag -> the draw must skip it, whatever
        # order the bag happens to be in.
        choice, rest = bag_draw(["t0", "t1", "t2"], ["t0", "t1", "t2"], exclude_id="t0")
        self.assertIn(choice, {"t1", "t2"})
        self.assertEqual(sorted(rest), sorted({"t0", "t1", "t2"} - {choice}))
        # Same guarantee when the excluded id is the only stale entry left.
        choice, _rest = bag_draw(["t0", "t1"], ["t0"], exclude_id="t0")
        self.assertNotEqual(choice, "t0")
        # A single-theme pool still has to return something.
        choice, _rest = bag_draw(["only"], ["only"], exclude_id="only")
        self.assertEqual(choice, "only")

    def test_whole_theme_draw_never_returns_active_theme(self):
        # Bag deliberately starts with the active theme: current_id must win.
        cfg = _settings(active_theme="t0", shuffle_bag=["t0", "t1"])
        plan = plan_shuffle(_pool(4), cfg, trigger="manual", rng=random.Random(0))
        self.assertTrue(plan["triggered"])
        self.assertNotEqual(plan["choice"]["id"], "t0")

    def test_per_role_avoid_last_never_reuses_previous_source(self):
        pool2 = _pool(2)
        cfg = _settings(shuffle_triggers=["per_role"], per_role_avoid_last=True)
        rng = random.Random(6)
        first = plan_shuffle(pool2, cfg, trigger="timer", rng=rng, now=4000.0)
        cfg["role_bags"] = first["role_bags"]
        cfg["per_role_last_assignments"] = first["role_assignments"]
        second = plan_shuffle(pool2, cfg, trigger="timer", rng=rng, now=5000.0)
        for role in CANONICAL_ROLES:
            self.assertNotEqual(
                second["role_assignments"][role], first["role_assignments"][role], role,
            )

    def test_per_role_avoid_last_ignores_a_rigged_bag(self):
        """Pre-load every role bag with last draw first: it must be skipped."""
        cfg = _settings(
            shuffle_triggers=["per_role"],
            per_role_avoid_last=True,
            per_role_last_assignments={role: "t0" for role in CANONICAL_ROLES},
            role_bags={role: ["t0", "t1", "t2"] for role in CANONICAL_ROLES},
        )
        plan = plan_shuffle(_pool(4), cfg, trigger="timer", rng=random.Random(0), now=6000.0)
        self.assertTrue(plan["triggered"])
        for role, theme_id in plan["role_assignments"].items():
            self.assertNotEqual(theme_id, "t0", role)

    def test_per_role_avoid_last_can_be_switched_off(self):
        cfg = _settings(
            shuffle_triggers=["per_role"],
            per_role_avoid_last=False,
            per_role_last_assignments={role: "t0" for role in CANONICAL_ROLES},
            role_bags={role: ["t0", "t1", "t2"] for role in CANONICAL_ROLES},
        )
        plan = plan_shuffle(_pool(4), cfg, trigger="timer", rng=random.Random(0), now=6000.0)
        self.assertEqual({tid for tid in plan["role_assignments"].values()}, {"t0"})

    def test_cooldown_setting_is_honoured_and_clamped(self):
        cfg = _settings(shuffle_triggers=["timer"], last_random_at=1000.0, auto_cooldown_seconds=0)
        plan = plan_shuffle(_pool(), cfg, trigger="timer", now=1001.0)
        self.assertTrue(plan["triggered"])  # cooldown disabled -> fires at once
        cfg["auto_cooldown_seconds"] = 3600
        plan = plan_shuffle(_pool(), cfg, trigger="timer", now=1001.0)
        self.assertFalse(plan["triggered"])
        self.assertEqual(plan["reason"], "cooldown")

    def test_parse_schedule_times_drops_junk(self):
        self.assertEqual(
            parse_schedule_times("08:00, 18:30,25:99,foo,7:05"),
            [(7, 5), (8, 0), (18, 30)],
        )
        self.assertEqual(parse_schedule_times(""), [])
        self.assertEqual(parse_schedule_times(None), [])


class TestTriggerMigration(unittest.TestCase):
    def _load(self, data: dict) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cursor-shuffle" / "settings.json"
            cfg_path.parent.mkdir(parents=True)
            cfg_path.write_text(json.dumps(data), encoding="utf-8")
            return load_settings_file(cfg_path)

    def test_per_click_mode_migrates_to_clicks_and_timer(self):
        cfg = self._load({"shuffle_mode": "per_click", "random_enabled": True, "clicks_per_shuffle": 7})
        self.assertEqual(cfg["shuffle_triggers"], ["timer", "clicks"])
        self.assertEqual(cfg["clicks_per_shuffle"], 7)

    def test_per_role_mode_migrates(self):
        cfg = self._load({"shuffle_mode": "per_role", "random_enabled": True})
        self.assertIn("per_role", cfg["shuffle_triggers"])
        cfg = self._load({"shuffle_mode": "per_role", "random_enabled": False})
        self.assertEqual(cfg["shuffle_triggers"], ["per_role"])

    def test_plain_modes_respect_random_enabled(self):
        cfg = self._load({"shuffle_mode": "theme_random", "random_enabled": True})
        self.assertEqual(cfg["shuffle_triggers"], ["timer"])
        cfg = self._load({"shuffle_mode": "theme_bag", "random_enabled": False})
        self.assertEqual(cfg["shuffle_triggers"], [])

    def test_legacy_random_on_start_is_ignored(self):
        cfg = self._load({"shuffle_mode": "theme_bag", "random_enabled": True, "random_on_start": True})
        self.assertEqual(cfg["shuffle_triggers"], ["timer"])
        self.assertNotIn("random_on_start", cfg)

    def test_trigger_param_clamps_on_load(self):
        cfg = self._load({
            "startup_delay_seconds": 999,
            "interval_seconds": 5,
            "per_role_random_percent": 3,
            "auto_cooldown_seconds": -50,
            "idle_minutes": 0,
            "clicks_per_shuffle": 500,
        })
        self.assertEqual(cfg["interval_seconds"], 30)
        self.assertNotIn("startup_delay_seconds", cfg)
        self.assertEqual(cfg["per_role_random_percent"], 10)
        self.assertEqual(cfg["auto_cooldown_seconds"], 0)
        self.assertEqual(cfg["idle_minutes"], 1)
        self.assertEqual(cfg["clicks_per_shuffle"], 100)

    def test_migration_runs_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cursor-shuffle" / "settings.json"
            cfg_path.parent.mkdir(parents=True)
            cfg_path.write_text(json.dumps(
                {"shuffle_mode": "per_click", "random_enabled": True}), encoding="utf-8")
            loaded = load_settings_file(cfg_path)
            self.assertTrue(loaded["triggers_migrated"])
            # User then edits triggers directly; reload must keep them.
            loaded["shuffle_triggers"] = ["schedule"]
            cfg_path.write_text(json.dumps(loaded), encoding="utf-8")
            self.assertEqual(load_settings_file(cfg_path)["shuffle_triggers"], ["schedule"])


class TestConfigMigration(unittest.TestCase):
    def test_legacy_settings_migrated_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            new_cfg = root / "cursor-shuffle" / "settings.json"
            legacy_dir = root / "cursorpack-manager"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "settings.json").write_text(
                json.dumps({"active_theme": "Demo", "size": 32}), encoding="utf-8"
            )
            self.assertTrue(migrate_legacy_config(new_cfg, config_root=root))
            self.assertTrue(new_cfg.is_file())
            # Idempotent: a newer user edit is never overwritten.
            new_cfg.write_text(json.dumps({"active_theme": "Newer"}), encoding="utf-8")
            self.assertFalse(migrate_legacy_config(new_cfg, config_root=root))
            loaded = load_settings_file(new_cfg)
            self.assertEqual(loaded["active_theme"], "Newer")
            self.assertEqual(loaded["shuffle_mode"], "theme_bag")

    def test_version_fast_path_without_display(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "main.py"), "--version"],
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), f"{APP_NAME} {APP_VERSION}")

    def test_version_fast_path_without_stdout(self):
        main_path = str(ROOT / "main.py")
        script = (
            "import runpy, sys; "
            "sys.stdout = None; "
            f"sys.argv = [{main_path!r}, '--version']; "
            f"runpy.run_path({main_path!r}, run_name='__main__')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestWindowsCursorImport(unittest.TestCase):
    def test_filename_mapping(self):
        cases = {
            "Arrow.cur": "default",
            "Help.cur": "help",
            "AppStarting.cur": "progress",
            "Wait.ani": "wait",
            "Crosshair.cur": "crosshair",
            "IBeam.cur": "text",
            "NWPen.cur": "pencil",
            "No.cur": "not-allowed",
            "Unavailable.cur": "not-allowed",
            "SizeNS.cur": "size_ver",
            "SizeWE.cur": "size_hor",
            "SizeNWSE.cur": "size_fdiag",
            "SizeNESW.cur": "size_bdiag",
            "Move.cur": "fleur",
            "UpArrow.cur": "up-arrow",
            "Hand.cur": "pointer",
            "random-other-file.cur": None,
        }
        for filename, expected in cases.items():
            self.assertEqual(map_windows_filename(filename), expected, filename)

    def test_install_inf_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            inf = Path(tmp) / "install.inf"
            inf.write_text(
                '[Strings]\nS_NAME="Cool Theme"\nS_ARROW="Arrow.cur"\n'
                '[Scheme]\n'
                'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","(Default)",0x00020000,"%S_NAME%"\n'
                'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","Arrow",0x00020000,"%S_ARROW%"\n'
                'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","Hand",0x00020000,"Hand.cur"\n',
                encoding="utf-8",
            )
            name, roles = parse_install_inf(inf)
            self.assertEqual(name, "Cool Theme")
            self.assertEqual(roles, {"default": "Arrow.cur", "pointer": "Hand.cur"})



    def test_preview_decodes_one_image_of_the_closest_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Arrow.cur"
            path.write_bytes(
                make_cur_blob_multi([(32, 1, 1, (255, 0, 0, 255)), (48, 2, 2, (0, 255, 0, 255))])
            )
            # A static cursor is one frame; the other sizes are not an animation.
            for asked, expected in ((24, 32), (32, 32), (40, 48), (64, 48)):
                frames = parse_windows_cursor(path, asked)
                self.assertEqual([frame[0].width() for frame in frames], [expected], asked)

    def test_preview_prefers_the_deepest_colour_image_of_a_size(self):
        def header(bpp):
            return struct.pack("<IiiHHIIiiII", 40, 32, 64, 1, bpp, 0, 0, 0, 0, 0, 0)

        and_mask = bytes(4 * 32)
        mono = header(1) + bytes(8) + bytes(4 * 32) + and_mask  # all black
        colour = header(32) + b"\x00\x00\xff\xff" * (32 * 32) + and_mask  # all red
        first = 6 + 2 * 16
        data = struct.pack("<HHH", 0, 2, 2)
        data += struct.pack("<BBBBHHII", 32, 32, 2, 0, 1, 1, len(mono), first)
        data += struct.pack("<BBBBHHII", 32, 32, 0, 0, 1, 1, len(colour), first + len(mono))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Arrow.cur"
            path.write_bytes(data + mono + colour)
            frames = parse_windows_cursor(path, 32)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][0].pixelColor(0, 0).red(), 255)


    def test_install_inf_strings_section_at_bottom(self):
        # Real-world INF layout: [Strings] comes AFTER the registry entries
        # that reference %VAR%s. The parser must resolve them regardless.
        with tempfile.TemporaryDirectory() as tmp:
            inf = Path(tmp) / "install.inf"
            inf.write_text(
                '[Version]\nSignature="$CHICAGO$"\n'
                '[*.Install]\n'
                'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","Arrow",0x00020000,"%S_ARROW%"\n'
                'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","Hand",0x00020000,"%S_HAND%"\n'
                '[Strings]\nS_NAME="Bottom Strings Theme"\nS_ARROW="Arrow.cur"\nS_HAND="Hand.cur"\n',
                encoding="utf-8",
            )
            name, roles = parse_install_inf(inf)
            self.assertEqual(name, "Bottom Strings Theme")
            self.assertEqual(roles, {"default": "Arrow.cur", "pointer": "Hand.cur"})








    def test_flatpak_guards_use_localized_messages(self):
        from cursor_shuffle.platforms import linux as pb

        backend = pb.LinuxBackend()
        with patch.object(pb, "IS_FLATPAK", True):
            ok, msg = backend.set_desktop_launcher_installed(True)
            self.assertTrue(ok)
            self.assertEqual(Translator("en").tr("launcher_flatpak_managed"), msg)

        with (
            patch.object(pb, "IS_FLATPAK", False),
            patch("cursor_shuffle.platforms.linux.shutil.which", return_value=None),
        ):
            ok, msg = backend.set_flatpak_cursor_override(True)
            self.assertFalse(ok)
            self.assertEqual(Translator("en").tr("flatpak_cli_missing"), msg)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(pb, "IS_FLATPAK", True),
                patch.object(backend, "HOME", root),
                patch.object(backend, "XDG_CONFIG_HOME", root / "config"),
                patch.object(backend, "XDG_DATA_HOME", root / "data"),
                patch.object(backend, "desktop_environment", return_value="xfce"),
                patch("cursor_shuffle.platforms.linux.shutil.which", return_value=None),
                patch.object(backend, "run", return_value=(True, "")),
            ):
                ok, errors = backend.apply_theme("Demo", 24)
            self.assertTrue(ok)
            self.assertTrue(any("XFCE" in error and "Flatpak" in error for error in errors), errors)
            self.assertFalse((root / "config" / "gtk-3.0" / "settings.ini").exists())

        with (
            patch.object(pb, "IS_FLATPAK", False),
            patch("cursor_shuffle.platforms.linux.shutil.which", return_value="/usr/bin/flatpak"),
            patch.object(backend, "run", return_value=(True, "+ xdg-data/icons:ro\n+ xdg-config/gtk-3.0:ro")) as run_mock,
        ):
            self.assertTrue(backend.is_flatpak_cursor_override_enabled())
            ok, _msg = backend.set_flatpak_cursor_override(True)
            self.assertTrue(ok)
            args = run_mock.call_args.args[0]
            self.assertIn("--filesystem=xdg-data/icons:ro", args)
            self.assertIn("--filesystem=~/.icons:ro", args)
            # Revoking edits the override file: ``--nofilesystem`` would deny
            # these paths to applications that request them themselves.
            run_mock.reset_mock()
            with tempfile.TemporaryDirectory() as tmp:
                override = Path(tmp) / "overrides" / "global"
                override.parent.mkdir()
                override.write_text(
                    "[Context]\nfilesystems=~/.icons:ro;xdg-data/icons:ro;"
                    "xdg-download;!host-etc;\nshared=network;\n",
                    encoding="utf-8",
                )
                with patch.dict(os.environ, {"FLATPAK_USER_DIR": tmp}):
                    ok, _msg = backend.set_flatpak_cursor_override(False)
                self.assertTrue(ok)
                run_mock.assert_not_called()
                self.assertEqual(
                    override.read_text(encoding="utf-8"),
                    "[Context]\nfilesystems=xdg-download;!host-etc;\nshared=network;\n",
                )

        with (
            patch.object(pb, "IS_FLATPAK", True),
            patch.object(backend, "_flatpak_dconf_module_available", return_value=False),
        ):
            ok, msg = backend.run(["gsettings", "get", "x", "y"])
            self.assertFalse(ok)
            self.assertEqual(Translator("en").tr("msg_flatpak_dconf_missing"), msg)

    def test_distro_detection_maps_os_release_family(self):
        from cursor_shuffle.platforms import distro_info

        with tempfile.TemporaryDirectory() as tmp:
            osrel = Path(tmp) / "os-release"
            osrel.write_text('ID=opensuse-tumbleweed\nID_LIKE="suse"\nPRETTY_NAME="openSUSE Tumbleweed"\n')
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (osrel,)):
                self.assertEqual(distro_info.detect_distro().package_manager, "zypper")
                self.assertEqual(distro_info.distro_label(), "openSUSE Tumbleweed")

            osrel.write_text('ID=linuxmint\nID_LIKE="ubuntu debian"\nNAME="Linux Mint"\n')
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (osrel,)):
                self.assertEqual(distro_info.detect_distro().package_manager, "apt")

            osrel.write_text('ID=void\nNAME="Void"\n')
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (osrel,)):
                self.assertEqual(distro_info.detect_distro().package_manager, "xbps")


class TestBackupRestore(unittest.TestCase):
    def _make_theme(self, root: Path, name: str, color: bytes = b"\x00\x80\xff\xff") -> Path:
        theme = root / name
        (theme / "cursors").mkdir(parents=True)
        (theme / "index.theme").write_text(f"[Icon Theme]\nName={name}\nInherits=Adwaita\n")
        make_xcursor(theme / "cursors" / "default", size=16)
        _symlink("default", theme / "cursors" / "left_ptr")
        return theme

    def test_create_and_restore_backup_roundtrip(self):
        from cursor_shuffle.services.backup import create_backup, inspect_backup, restore_backup
        from cursor_shuffle.core.randomizer import default_settings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            self._make_theme(icons, "PackA")
            self._make_theme(icons, "PackB")
            settings = default_settings()
            settings["size"] = 48
            settings["interval_seconds"] = 900
            settings["shuffle_triggers"] = ["timer", "clicks"]
            settings["shuffle_bag"] = ["PackA"]
            settings["active_theme"] = "PackA"
            settings["random_included"] = ["PackA", "PackB"]
            settings["last_random_at"] = 1234.5
            settings["custom_cursor_base_id"] = "PackA"

            archive = root / "backup.zip"
            manifest = create_backup(icons, settings, archive, active_theme="PackA", app_version="1.0.0")
            self.assertEqual(manifest["themes"], ["PackA", "PackB"])
            self.assertNotIn("shuffle_bag", manifest["settings"])
            self.assertNotIn("active_theme", manifest["settings"])
            self.assertEqual(manifest["settings"]["size"], 48)
            self.assertEqual(manifest["settings"]["shuffle_triggers"], ["timer", "clicks"])
            self.assertEqual(inspect_backup(archive)["themes"], ["PackA", "PackB"])

            target_icons = root / "other" / "icons"
            target_settings = default_settings()
            result = restore_backup(archive, target_icons, settings=target_settings, safety_backup_dir=root / "safety")
            self.assertEqual(sorted(result["restored_themes"]), ["PackA", "PackB"])
            self.assertEqual(target_settings["size"], 48)
            self.assertEqual(target_settings["interval_seconds"], 900)
            self.assertEqual(target_settings["shuffle_triggers"], ["timer", "clicks"])
            restored = target_icons / "PackA"
            self.assertTrue((restored / "index.theme").is_file())
            self.assertTrue((restored / "cursors" / "left_ptr").is_symlink())
            self.assertEqual(os.readlink(restored / "cursors" / "left_ptr"), "default")
            self.assertTrue((restored / "cursors" / "default").read_bytes().startswith(b"Xcur"))

    def test_restore_rejects_traversal_and_invalid_archives(self):
        from cursor_shuffle.services.backup import create_backup, inspect_backup, restore_backup
        from cursor_shuffle.core.randomizer import default_settings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons = root / "icons"
            self._make_theme(icons, "PackA")
            archive = root / "backup.zip"
            create_backup(icons, default_settings(), archive)

            evil = root / "evil.zip"
            with zipfile.ZipFile(evil, "w") as zf:
                zf.writestr("cursor-shuffle-backup/../../escape.txt", b"x")
            with self.assertRaises(ValueError):
                restore_backup(evil, root / "target")

            not_backup = root / "random.zip"
            with zipfile.ZipFile(not_backup, "w") as zf:
                zf.writestr("hello.txt", b"world")
            with self.assertRaises(ValueError):
                inspect_backup(not_backup)

            unsafe_symlink = root / "link.zip"
            with zipfile.ZipFile(unsafe_symlink, "w") as zf:
                zf.writestr("cursor-shuffle-backup/manifest.json", '{"format": "cursor-shuffle-backup", "version": 1, "themes": []}')
                zi = zipfile.ZipInfo("cursor-shuffle-backup/themes/PackA/cursors/left_ptr")
                zi.external_attr = (0o120777 << 16)
                zf.writestr(zi, b"/etc/passwd")
            with self.assertRaises(ValueError):
                restore_backup(unsafe_symlink, root / "target2")
            self.assertFalse((root / "target2").exists() and any((root / "target2").rglob("*")))


class TestMixedThemeAndCursorFix(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_per_role_mixed_theme_materialises_assignments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            themes = {}
            for tid, byte in (("ThemeA", b"A"), ("ThemeB", b"B")):
                folder = root / tid / "cursors"
                folder.mkdir(parents=True)
                (root / tid / "index.theme").write_text(f"[Icon Theme]\nName={tid}\n")
                (folder / "default").write_bytes(byte * 4)
                (folder / "pointer").write_bytes(byte * 3)
                themes[tid] = root / tid
            mixed_id, mixed_path = generate_mixed_cursor_theme(
                themes, {"default": "ThemeB", "pointer": "ThemeA"}, root / "icons"
            )
            self.assertTrue(mixed_id.startswith("CursorShuffleMixed-"))
            self.assertEqual((mixed_path / "cursors" / "default").read_bytes(), b"BBBB")
            self.assertEqual((mixed_path / "cursors" / "pointer").read_bytes(), b"AAA")
            self.assertTrue(load_theme_info(mixed_path)["customized"])
            again_id, _ = generate_mixed_cursor_theme(
                themes, {"default": "ThemeB", "pointer": "ThemeA"}, root / "icons"
            )
            self.assertEqual(again_id, mixed_id)

    def test_checkerboard_scales_pixmap_and_hotspot_together(self):
        canvas = CheckerboardCanvas(50)
        canvas.resize(50, 50)
        pix = QPixmap(100, 100)
        pix.fill(Qt.GlobalColor.red)
        canvas.set_cursor_frame(pix, 50, 25)
        scaled, hx, hy = canvas._scaled_for_display()
        self.assertEqual((scaled.width(), scaled.height()), (40, 40))
        self.assertEqual((hx, hy), (20, 10))
        # No native cursor is installed at rest...
        self.assertFalse(canvas.testAttribute(Qt.WidgetAttribute.WA_SetCursor))
        canvas.show()
        self.app.processEvents()
        QTest.mouseMove(canvas, QPoint(25, 25))
        self.app.processEvents()
        # ...and hovering must not install one either: previewing is
        # click-driven, so the pointer can never fall back to the desktop
        # default (Adwaita on Linux) while it travels between tiles.
        self.assertFalse(canvas.testAttribute(Qt.WidgetAttribute.WA_SetCursor))
        cursor = canvas.cursor_for_display()
        self.assertIsNotNone(cursor)
        self.assertEqual(cursor.hotSpot(), QPoint(20, 10))
        self.assertEqual(cursor.pixmap().width(), 40)
        canvas.close()

    def test_preview_async_decode_populates_tiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            cursors = theme / "cursors"
            cursors.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            make_xcursor(cursors / "left_ptr", xhot=4, yhot=6)
            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            preview.resize(500, 400)
            preview.load_theme(theme, preferred_size=16)  # async by default
            preview.show()
            # Pump the event loop until the worker thread delivers the frames.
            # QTest.qWait keeps the wait cheap and bounded instead of a sleep loop.
            deadline = time.monotonic() + 5.0
            tile = None
            while time.monotonic() < deadline:
                self.app.processEvents()
                if preview._tiles:
                    tile = preview._tiles[0][0]
                    if tile._pixmap is not None and not tile._pixmap.isNull():
                        break
                QTest.qWait(10)
            self.assertIsNotNone(tile, "preview never created a tile")
            self.assertIsNotNone(tile._pixmap, "async preview decode never populated the tile")
            self.assertFalse(tile._pixmap.isNull())
            self.assertIn("16x16", preview._tiles[0][0].toolTip())
            preview.close()

    def test_imported_windows_cursors_populate_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "pack"
            source.mkdir()
            make_dib_cur(source / "Arrow.cur")
            make_ani(source / "Wait.ani", frames=2)
            result = build_windows_theme(source, root / "icons", native=True)
            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            try:
                preview.resize(500, 400)
                preview.load_theme(result.theme_path, preferred_size=16)
                preview.show()
                expected_names = {
                    f"{role}{'.ani' if role == 'wait' else '.cur'}"
                    for role in CANONICAL_ROLES
                }
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    self.app.processEvents()
                    if len(preview._tiles) == len(CANONICAL_ROLES) and all(
                        tile._pixmap is not None and not tile._pixmap.isNull()
                        for tile, _ in preview._tiles
                    ):
                        break
                    QTest.qWait(10)
                self.assertEqual(set(preview._tile_cursor_names), expected_names)
                self.assertTrue(all(tile._pixmap is not None and not tile._pixmap.isNull()
                                    for tile, _ in preview._tiles))
                self.assertEqual(len(parse_xcursor_images(result.theme_path / "cursors" / "wait.ani", 16)), 2)
            finally:
                preview.shutdown()
                preview.close()

    def test_windows_theme_preview_names_cursors_like_xcursor_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "pack"
            source.mkdir()
            for name in ("Arrow.cur", "Diagonal Resize 1.cur", "Pin.cur"):
                make_dib_cur(source / name)
            result = build_windows_theme(source, root / "icons", native=True)
            preview = CursorPreviewWidget(Translator("en"), inherit_enabled=False)
            try:
                preview.load_theme(result.theme_path, preferred_size=16, blocking=True)
                tiles = dict(zip(preview._tile_cursor_names, (label.text() for _, label in preview._tiles)))
                self.assertEqual(len(tiles), len(CANONICAL_ROLES) + 1)
                self.assertEqual(preview._tile_cursor_names[0], "default.cur")
                for name, friendly in (
                    ("default.cur", "Default (arrow)"),
                    ("size_fdiag.cur", "Diagonal 1"),  # imported from "Diagonal Resize 1.cur"
                    ("up-arrow.cur", "Up Arrow"),
                    ("pin.cur", "Location Select"),
                ):
                    self.assertIn(friendly, preview._cursor_option_label(name), name)
                    self.assertIn(name, tiles)
            finally:
                preview.shutdown()
                preview.close()

    def test_tray_icon_shows_the_windows_theme_arrow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "pack"
            source.mkdir()
            make_dib_cur(source / "Arrow.cur")
            result = build_windows_theme(source, root / "icons", native=True)
            window = Mock(current_id=result.theme_id, _default_mode=False)
            with (
                patch.object(ui_module, "get_user_theme_dirs", return_value=(root / "icons",)),
                patch.object(ui_module, "get_system_theme_dirs", return_value=()),
            ):
                icon = ui_module.MainWindow._build_tray_icon(window)
            expected = parse_windows_cursor(source / "Arrow.cur", 32)[0][0]
            self.assertEqual(icon.pixmap(16, 16).toImage().pixelColor(8, 8), expected.pixelColor(8, 8))

    def test_thumbnail_cache_miss_returns_none_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "ColdTheme"
            cursors = theme / "cursors"
            cursors.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Cold\n")
            make_xcursor(cursors / "left_ptr")
            self.assertIsNone(get_thumbnail_if_cached(theme, 24))

    def test_thumbnail_prime_then_nonblocking_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            theme = Path(tmp) / "Demo"
            cursors = theme / "cursors"
            cursors.mkdir(parents=True)
            (theme / "index.theme").write_text("[Icon Theme]\nName=Demo\n")
            make_xcursor(cursors / "left_ptr")
            self.assertTrue(prime_thumbnail_cache(theme, 16))
            icon = get_thumbnail_if_cached(theme, 16)
            self.assertIsNotNone(icon)
            self.assertFalse(icon.isNull())


class TestWindowsImportUI(unittest.TestCase):
    def test_import_worker_calls_internal_builder(self):
        window = Mock()
        window.tr_key.side_effect = Translator("en").tr
        path = Path("Arrow.cur")
        progress = Mock()
        with patch.object(ui_module, "build_windows_theme") as build:
            ui_module.MainWindow._import_windows_from_path(window, path)
            work = window._run_background_with_progress.call_args.args[1]
            work(progress)
        build.assert_called_once_with(path, ui_module.USER_THEMES, progress=progress)

    def test_drop_sends_each_item_to_the_importer_that_reads_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack_zip, theme_zip = root / "pack.zip", root / "theme.zip"
            with zipfile.ZipFile(pack_zip, "w") as archive:
                archive.writestr("Pack/Arrow.cur", b"x")
            with zipfile.ZipFile(theme_zip, "w") as archive:
                archive.writestr("Theme/index.theme", b"x")
                archive.writestr("Theme/cursors/left_ptr", b"x")
            pack_dir, theme_dir, loose = root / "pack", root / "theme", root / "loose"
            for folder in (pack_dir, theme_dir / "cursors", loose):
                folder.mkdir(parents=True)
            (theme_dir / "index.theme").write_text("[Icon Theme]\nName=T\n")
            files = [pack_dir / "Arrow.cur", loose / "Arrow.cur", loose / "install.inf", root / "Wait.ani"]
            for path in files:
                path.write_bytes(b"x")

            window = Mock()
            window._import_pack = lambda path: ui_module.MainWindow._import_pack(window, path)
            ui_module.MainWindow._on_files_dropped(
                window, [pack_zip, theme_zip, pack_dir, theme_dir, *files[1:]]
            )

        # The dropped INF stands for its folder, so its sibling is not a second theme.
        self.assertEqual(
            [call.args[0] for call in window._import_windows_from_path.call_args_list],
            [pack_dir, pack_zip, loose / "install.inf", root / "Wait.ani"],
        )
        window._import_archive_path.assert_called_once_with(theme_zip)
        window._import_folder_path.assert_called_once_with(theme_dir)

    def test_theme_importers_leave_out_themes_made_for_the_other_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack, pack_zip = root / "pack", root / "pack.zip"
            for name, cursor in (("Linux", "left_ptr"), ("Windows", "default.cur")):
                (pack / name / "cursors").mkdir(parents=True)
                (pack / name / "index.theme").write_text("[Icon Theme]\n", encoding="utf-8")
                (pack / name / "cursors" / cursor).write_bytes(b"x")
            with zipfile.ZipFile(pack_zip, "w") as archive:
                for path in pack.rglob("*"):
                    archive.write(path, path.relative_to(pack))

            usable = ["Windows" if sys.platform == "win32" else "Linux"]
            for importer, source in (("_import_folder_path", pack), ("_import_archive_path", pack_zip)):
                with self.subTest(importer), patch("cursor_shuffle.ui.main_window.CONFIG_DIR", root / "config"):
                    window = Mock()
                    window.tr_key.side_effect = Translator("en").tr
                    getattr(ui_module.MainWindow, importer)(window, source)
                    work = window._run_background_with_progress.call_args.args[1]
                    work(Mock())
                    installed = window._install_theme_dirs.call_args.args[0]
                    self.assertEqual([theme.name for theme in installed], usable)


class TestBlzGuideAndVersion(unittest.TestCase):
    def test_version_matches_package_metadata(self):
        import re
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE)
        self.assertIsNotNone(match)
        self.assertEqual(APP_VERSION, match.group(1))

    def test_blz_guide_defaults_to_unseen(self):
        self.assertFalse(default_settings()["blz_guide_seen"])

    def test_blz_links_include_kofi_and_vivian_sample(self):
        urls = [url for _key, url in BLZ_DOWNLOAD_LINKS]
        self.assertEqual(
            urls,
            [
                "https://x.com/BLZ_pixel",
                "https://www.pixiv.net/users/5180178",
                "https://ko-fi.com/blz_404/shop",
                "https://ko-fi.com/blz_404",
                ui_module.VS_THEMES_VIVIAN_URL,
            ],
        )
        keys = [key for key, _url in BLZ_DOWNLOAD_LINKS]
        self.assertEqual(keys[-2:], ["blz_link_kofi", "blz_link_vsthemes"])

    def test_vsthemes_section_follows_kofi(self):
        from PySide6.QtWidgets import QLabel

        tr = Translator("en")
        kofi_text = tr.tr("blz_section_kofi")
        official_text = tr.tr("blz_section_official")
        third_party_text = tr.tr("blz_section_third_party")
        dialog = BlzGuideDialog(None, tr)
        sections = [
            lbl.text()
            for lbl in dialog.findChildren(QLabel)
            if lbl.text() in (kofi_text, third_party_text, official_text)
        ]
        self.assertEqual(sections, [kofi_text, third_party_text, official_text])
        dialog.close()
        dialog.deleteLater()

    def test_blz_guide_sizes_wrapped_descriptions(self):
        dialog = BlzGuideDialog(None, Translator("en"))
        dialog.show()
        QApplication.processEvents()
        self.assertGreaterEqual(dialog.height(), dialog.sizeHint().height())
        dialog.close()
        dialog.deleteLater()

    def test_blz_guide_includes_ownership_note(self):
        from PySide6.QtWidgets import QLabel

        for language in ("en", "vi"):
            translator = Translator(language)
            dialog = BlzGuideDialog(None, translator)
            labels = [label.text() for label in dialog.findChildren(QLabel)]
            self.assertIn(translator.tr("blz_guide_ownership_note"), labels)
            dialog.close()
            dialog.deleteLater()

    def test_blz_guide_dialog_builds_with_open_buttons(self):
        from PySide6.QtWidgets import QPushButton

        dialog = BlzGuideDialog(None, Translator("en"))
        self.assertTrue(dialog.windowTitle())
        self.assertNotIn("blz_guide", dialog.windowTitle())  # translated, not a raw key
        buttons = dialog.findChildren(QPushButton)
        # one Open button per link + the close button
        self.assertTrue(any(btn.objectName() == "primaryBtn" and "Ko-fi" in btn.text() for btn in buttons))
        self.assertGreaterEqual(len(buttons), len(BLZ_DOWNLOAD_LINKS) + 1)
        from PySide6.QtWidgets import QLabel

        labels = [lbl.text() for lbl in dialog.findChildren(QLabel)]
        tr = Translator("en")
        self.assertIn(tr.tr("blz_link_vsthemes"), labels)
        self.assertIn(tr.tr("blz_link_vsthemes_desc"), labels)
        self.assertTrue(any(btn.toolTip() == ui_module.VS_THEMES_VIVIAN_URL for btn in buttons))
        self.assertTrue(any(btn.text() == tr.tr("blz_link_vsthemes_button") for btn in buttons))
        dialog.close()
        dialog.deleteLater()


class WindowsPackagingTests(unittest.TestCase):
    def test_windows_spec_excludes_do_not_break_startup_imports(self) -> None:
        import ast

        spec_path = ROOT / "packaging" / "windows" / "cursor-shuffle-win.spec"
        tree = ast.parse(spec_path.read_text(encoding="utf-8"), filename=str(spec_path))
        excludes: list[str] | None = None
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Analysis"
            ):
                for kw in node.keywords:
                    if kw.arg == "excludes":
                        excludes = ast.literal_eval(kw.value)
                        break
        self.assertIsNotNone(excludes, "excludes list not found in cursor-shuffle-win.spec")
        assert excludes is not None
        self.assertIn("cursor_shuffle.cursors.gnome_cursor_theme", excludes)
        # xcursor is cross-platform (theme scanning/resolution + Windows CUR/ANI dispatch).
        self.assertNotIn("cursor_shuffle.cursors.xcursor", excludes)

        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["QT_QPA_PLATFORM"] = "offscreen"
            env["LOCALAPPDATA"] = str(Path(tmp) / "Local")
            env["APPDATA"] = str(Path(tmp) / "Roaming")
            probe = (
                "import sys; "
                f"sys.path.insert(0, {str(ROOT)!r}); "
                "import PySide6.QtWidgets; "
                "sys.platform = 'win32'; "
                f"excludes = {excludes!r}; "
                "sys.modules.update({name: None for name in excludes}); "
                "import cursor_shuffle.platforms.linux; "
                "import cursor_shuffle.ui; "
                "import cursor_shuffle.app; "
                "from cursor_shuffle.platforms.factory import get_backend, reset_backend_for_testing; "
                "reset_backend_for_testing(); "
                "assert type(get_backend()).__name__ == 'WindowsBackend'"
            )
            proc = subprocess.run(
                [sys.executable, "-c", probe],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Windows-mode startup import failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )


class WindowsUninstallButtonTests(unittest.TestCase):
    """The About page offers the installer uninstaller on Windows only."""

    def test_windows_uninstall_executable_requires_sibling_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "cursor-shuffle.exe"
            exe.touch()
            # No uninstall.exe beside the executable → no button.
            self.assertIsNone(windows_uninstall_executable(exe))
            uninstaller = root / "uninstall.exe"
            uninstaller.touch()
            self.assertEqual(windows_uninstall_executable(exe), uninstaller)

    def test_launch_uninstaller_spawns_without_waiting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            uninstaller = Path(tmp) / "uninstall.exe"
            uninstaller.touch()
            with patch("cursor_shuffle.ui.views.about.subprocess.Popen") as popen:
                self.assertTrue(launch_uninstaller(uninstaller))
                popen.assert_called_once_with([str(uninstaller)])
            with patch(
                "cursor_shuffle.ui.views.about.subprocess.Popen",
                side_effect=OSError("cannot start"),
            ):
                self.assertFalse(launch_uninstaller(uninstaller))

if __name__ == "__main__":
    unittest.main()
