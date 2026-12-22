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
from types import SimpleNamespace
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
    Win2xcurSetupDialog,
)
from cursor_shuffle.cursors import windows_cursor as wc_module  # noqa: E402
from cursor_shuffle.ui.views.about import (  # noqa: E402
    launch_uninstaller,
    windows_uninstall_executable,
)
from cursor_shuffle.cursors.windows_cursor import (  # noqa: E402
    WIN2XCUR_SETUP_COMMANDS,
    Win2xcurConversionError,
    Win2xcurNotFoundError,
    build_windows_theme,
    convert_with_win2xcur,
    find_win2xcur,
    map_windows_filename,
    parse_install_inf,
    win2xcur_search_paths,
)
from cursor_shuffle.cursors.xcursor import (  # noqa: E402
    get_thumbnail_if_cached,
    load_theme_info,
    parse_xcursor,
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

FAKE_WIN2XCUR_SCRIPT = r"""#!/usr/bin/env python3
import os, struct, sys
from pathlib import Path
args = sys.argv[1:]
outdir = Path(args[args.index("-o") + 1]) if "-o" in args else Path(".")
src = Path([a for a in args if not a.startswith("-")][0])
log = os.environ.get("FAKE_WIN2XCUR_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(src.name + "\n")
if os.environ.get("FAKE_WIN2XCUR_FAIL_MAGICK"):
    print("wand.exceptions.MagickWandImportError: libMagickWand-7.Q16HDRI.so: cannot open shared object file", file=sys.stderr)
    sys.exit(0)  # real win2xcur exits 0 even when a file fails
blue = (sum(src.stem.encode()) % 180) + 10
frames = [(16, 2, 2, 100), (16, 5, 5, 200)] if src.suffix.lower() == ".ani" else [(16, 1, 2, 60)]
outdir.mkdir(parents=True, exist_ok=True)
hdr = struct.pack("<4sIII", b"Xcur", 16, 0x10000, len(frames))
toc = b""
pos = 16 + 12 * len(frames)
chunks = b""
for size, xh, yh, delay in frames:
    toc += struct.pack("<III", 0xFFFD0002, size, pos)
    chunk = struct.pack("<IIIIIIIII", 36, 0xFFFD0002, size, 1, size, size, xh, yh, delay) + bytes([blue, 0, 0, 255]) * (size * size)
    chunks += chunk
    pos += len(chunk)
(outdir / src.stem).write_bytes(hdr + toc + chunks)
"""


def make_fake_win2xcur(directory: Path) -> Path:
    """Create a fake `win2xcur` executable that works on POSIX and Windows.

    ``convert_with_win2xcur`` runs ``subprocess.run([exe, src, "-o", tmp])``,
    so a shebang script is only executable on POSIX.  On Windows we keep the
    extension-less file (so ``find_win2xcur`` discovery still works) but hand
    the caller a ``.cmd`` shim that launches the same logic via Python.
    """
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "win2xcur"
    script.write_text(FAKE_WIN2XCUR_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    if sys.platform != "win32":
        return script
    runnable = directory / "win2xcur.py"
    runnable.write_text(FAKE_WIN2XCUR_SCRIPT, encoding="utf-8")
    shim = directory / "win2xcur.cmd"
    shim.write_text(
        "@echo off\r\n"
        f'"{sys.executable}" "%~dp0win2xcur.py" %*\r\n',
        encoding="utf-8",
    )
    return shim


def _fake_color_blue(stem: str) -> int:
    return (sum(stem.encode()) % 180) + 10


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

    def test_clicks_trigger_counts_presses_until_threshold(self):
        cfg = _settings(shuffle_triggers=["clicks"], clicks_per_shuffle=3)
        rng = random.Random(1)
        for expected in (1, 2):
            plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=rng)
            self.assertFalse(plan["triggered"])
            self.assertEqual(plan["reason"], "counted")
            self.assertEqual(plan["click_counter"], expected)
            cfg["shuffle_click_counter"] = plan["click_counter"]
        plan = plan_shuffle(_pool(), cfg, trigger="manual", rng=rng)
        self.assertTrue(plan["triggered"])
        self.assertEqual(plan["click_counter"], 0)
        self.assertIsNotNone(plan["choice"])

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

    def test_empty_pool_never_triggers_but_still_counts(self):
        cfg = _settings(
            shuffle_triggers=["clicks"], clicks_per_shuffle=3,
            random_pool_mode="selected", random_included=[],
        )
        plan = plan_shuffle(_pool(), cfg, trigger="manual")
        self.assertFalse(plan["triggered"])
        self.assertEqual(plan["reason"], "empty_pool")
        self.assertEqual(plan["pool_size"], 0)
        self.assertEqual(plan["click_counter"], 1)

    def test_conflicts_flagged(self):
        warn_ids = {c["id"] for c in detect_conflicts(_settings(
            shuffle_triggers=["per_role"], pinned_roles={"pointer": "t1"}))}
        self.assertIn("per_role_pin", warn_ids)
        frequent = detect_conflicts(_settings(
            shuffle_triggers=["timer", "clicks"], interval_minutes=1, clicks_per_shuffle=2))
        self.assertIn("too_frequent", {c["id"] for c in frequent})
        self.assertEqual([c["severity"] for c in frequent if c["id"] == "too_frequent"], ["warn"])
        idle_timer = detect_conflicts(_settings(shuffle_triggers=["idle", "timer"]))
        self.assertIn("idle_timer", {c["id"] for c in idle_timer})
        manual_only = detect_conflicts(_settings(shuffle_triggers=[]))
        self.assertIn("manual_only", {c["id"] for c in manual_only})
        clean = detect_conflicts(_settings(shuffle_triggers=["startup"]))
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

    def test_random_on_start_adds_startup_trigger(self):
        cfg = self._load({"shuffle_mode": "theme_bag", "random_enabled": True, "random_on_start": True})
        self.assertEqual(cfg["shuffle_triggers"], ["timer", "startup"])

    def test_trigger_param_clamps_on_load(self):
        cfg = self._load({
            "startup_delay_seconds": 999,
            "per_role_random_percent": 3,
            "auto_cooldown_seconds": -50,
            "idle_minutes": 0,
            "clicks_per_shuffle": 500,
        })
        self.assertEqual(cfg["startup_delay_seconds"], 60)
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

    def test_ani_is_handed_to_win2xcur_and_output_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "Wait.ani"
            make_ani(src, frames=2)
            fake = make_fake_win2xcur(root / "bin")
            dest = root / "wait"
            convert_with_win2xcur(src, dest, win2xcur_path=fake)
            self.assertTrue(dest.read_bytes().startswith(b"Xcur"))
            frames = parse_xcursor(dest, preferred_size=16)
            self.assertEqual([(f[0].width(), f[1], f[2], f[3]) for f in frames],
                             [(16, 2, 2, 100), (16, 5, 5, 200)])

    def test_folder_zip_and_dedup_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack"
            src.mkdir()
            icons = root / "icons"
            make_dib_cur(src / "Arrow.cur", xhot=1, yhot=2)
            make_ani(src / "Wait.ani", frames=2)
            make_dib_cur(src / "Hand.cur")
            (src / "install.inf").write_text(
                '[Strings]\nS_NAME="My Windows Theme"\nS_ARROW="Arrow.cur"\n'
                '[Scheme]\n'
                'HKLM,"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Control Panel\\Cursors\\Schemes","Arrow",0x00020000,"%S_ARROW%"\n',
                encoding="utf-8",
            )

            fake = make_fake_win2xcur(root / "bin")
            log = root / "win2xcur.log"
            with patch.object(wc_module, "find_win2xcur", return_value=fake), \
                    patch.dict(os.environ, {"FAKE_WIN2XCUR_LOG": str(log)}):
                result = build_windows_theme(src, icons, native=False)
            self.assertEqual(result.theme_id, "My-Windows-Theme")
            self.assertEqual(set(result.roles_found), {"default", "wait", "pointer"})

            cursors = result.theme_path / "cursors"
            for role in CANONICAL_ROLES:
                self.assertTrue((cursors / role).exists(), role)
            self.assertTrue((cursors / "left_ptr").is_symlink())
            self.assertEqual(os.readlink(cursors / "left_ptr"), "default")
            info = load_theme_info(result.theme_path)
            self.assertIsNotNone(info)
            self.assertEqual(info["name"], "My Windows Theme")

            # win2xcur was invoked once per mapped role file.
            self.assertEqual(set(log.read_text().splitlines()), {"Arrow.cur", "Wait.ani", "Hand.cur"})
            frames = parse_xcursor(cursors / "default", preferred_size=16)
            self.assertEqual([(f[0].width(), f[1], f[2]) for f in frames], [(16, 1, 2)])
            wait_frames = parse_xcursor(cursors / "wait", preferred_size=16)
            self.assertEqual([(f[0].width(), f[3]) for f in wait_frames], [(16, 100), (16, 200)])
            # Distinct source files landed in distinct roles (fake win2xcur
            # encodes the input stem into the blue channel).
            def first_pixel_blue(role: str) -> int:
                img = parse_xcursor_images(cursors / role, 16)[0][0]
                return bytes(img.constBits())[0]
            self.assertEqual(first_pixel_blue("default"), _fake_color_blue("Arrow"))
            self.assertEqual(first_pixel_blue("pointer"), _fake_color_blue("Hand"))

            # ZIP import of the same pack gets a unique directory.
            zip_path = root / "pack.zip"
            with zipfile.ZipFile(zip_path, "w") as z:
                for f in src.iterdir():
                    z.write(f, f.name)
            with patch.object(wc_module, "find_win2xcur", return_value=fake):
                result2 = build_windows_theme(zip_path, icons, native=False)
            self.assertEqual(result2.theme_id, "My-Windows-Theme-2")
            self.assertTrue((result2.theme_path / "index.theme").is_file())

    def test_native_windows_import_copies_cur_and_ani_without_converter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack"
            src.mkdir()
            make_dib_cur(src / "Arrow.cur")
            make_ani(src / "Wait.ani", frames=2)
            with patch.object(wc_module, "find_win2xcur", return_value=None):
                result = build_windows_theme(src, root / "icons", native=True)
            self.assertEqual(result.converted_files, 0)
            self.assertTrue((result.theme_path / "cursors" / "default.cur").is_file())
            self.assertTrue((result.theme_path / "cursors" / "wait.ani").is_file())
            self.assertEqual(load_theme_info(result.theme_path)["format"], "windows")
            frames = wc_module.parse_windows_cursor(result.theme_path / "cursors" / "wait.ani", 16)
            self.assertEqual(len(frames), 2)

    def test_preview_decodes_one_image_of_the_closest_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Arrow.cur"
            path.write_bytes(
                make_cur_blob_multi([(32, 1, 1, (255, 0, 0, 255)), (48, 2, 2, (0, 255, 0, 255))])
            )
            # A static cursor is one frame; the other sizes are not an animation.
            for asked, expected in ((24, 32), (32, 32), (40, 48), (64, 48)):
                frames = wc_module.parse_windows_cursor(path, asked)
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
            frames = wc_module.parse_windows_cursor(path, 32)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][0].pixelColor(0, 0).red(), 255)

    def test_import_silently_fills_a_missing_default_cursor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack"
            src.mkdir()
            make_dib_cur(src / "Hand.cur")
            fake = make_fake_win2xcur(root / "bin")

            for native in (True, False):
                with self.subTest(native=native), patch.object(
                    wc_module, "find_win2xcur", return_value=fake
                ):
                    result = build_windows_theme(
                        src, root / f"icons-{native}", native=native
                    )
                cursors = result.theme_path / "cursors"
                self.assertTrue(list(cursors.glob("default*")))
                self.assertTrue(result.warnings)  # Other missing roles are still reported.
                self.assertFalse(
                    any("default" in warning.lower() for warning in result.warnings),
                    result.warnings,
                )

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

    def test_import_rejects_zip_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evil = root / "evil.zip"
            with zipfile.ZipFile(evil, "w") as z:
                z.writestr("../escape.cur", b"junk")
            fake = make_fake_win2xcur(root / "bin")
            with patch.object(wc_module, "find_win2xcur", return_value=fake), \
                    self.assertRaises(ValueError):
                build_windows_theme(evil, root / "icons", native=False)


class TestWin2xcurDetection(unittest.TestCase):
    def test_search_order_which_then_local_bin_then_system(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            local_bin = fake_home / ".local" / "bin"
            local_bin.mkdir(parents=True)
            local_exe = make_fake_win2xcur(local_bin)
            paths = win2xcur_search_paths()
            # Explicit fallback order after $PATH (patched Path.home below):
            self.assertEqual([p.name for p in paths], ["win2xcur"] * 3)
            self.assertEqual(paths[1], Path("/usr/local/bin/win2xcur"))
            self.assertEqual(paths[2], Path("/usr/bin/win2xcur"))

            with patch.object(wc_module.Path, "home", return_value=fake_home), \
                    patch.object(wc_module.shutil, "which", return_value=None):
                self.assertEqual(find_win2xcur(), local_exe)
            with patch.object(wc_module.Path, "home", return_value=fake_home), \
                    patch.object(wc_module.shutil, "which", return_value="/custom/bin/win2xcur"):
                self.assertEqual(find_win2xcur(), Path("/custom/bin/win2xcur"))
            with patch.object(wc_module.Path, "home", return_value=Path(tmp) / "empty"), \
                    patch.object(wc_module.shutil, "which", return_value=None):
                # /usr/local/bin or /usr/bin may legitimately exist on the host;
                # only assert the searched list when nothing is found.
                found = find_win2xcur()
                if found is not None:
                    self.assertIn(found, [Path("/usr/local/bin/win2xcur"), Path("/usr/bin/win2xcur")])

    def test_missing_win2xcur_raises_friendly_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack"
            src.mkdir()
            make_dib_cur(src / "Arrow.cur")
            with patch.object(wc_module, "find_win2xcur", return_value=None):
                with self.assertRaises(Win2xcurNotFoundError) as ctx:
                    build_windows_theme(src, root / "icons", native=False)
            message = str(ctx.exception)
            self.assertIn(".local/bin/win2xcur", message)
            self.assertIn("win2xcur", message)

    def test_magickwand_failure_is_surfaced_even_though_win2xcur_exits_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "Arrow.cur"
            make_dib_cur(src)
            fake = make_fake_win2xcur(root / "bin")
            with patch.dict(os.environ, {"FAKE_WIN2XCUR_FAIL_MAGICK": "1"}):
                with self.assertRaises(Win2xcurConversionError) as ctx:
                    convert_with_win2xcur(src, root / "default", win2xcur_path=fake)
            message = str(ctx.exception)
            self.assertIn("libMagickWand", message)
            self.assertIn("ImageMagick", message)

    def test_setup_commands_per_distro(self):
        expectations = {
            "debian": "apt",
            "fedora": "dnf",
            "arch": "pacman",
            "opensuse": "zypper",
            "alpine": "apk",
        }
        for distro_id, tool in expectations.items():
            step1, step2 = WIN2XCUR_SETUP_COMMANDS[distro_id]
            self.assertIn(tool, step1, distro_id)
            self.assertIn("magick", step1.lower(), distro_id)
            self.assertEqual(step2, "pipx install win2xcur")
        generic_step1, generic_step2 = WIN2XCUR_SETUP_COMMANDS["other"]
        self.assertIn("pipx", generic_step1)
        self.assertIn("ImageMagick", generic_step1)
        self.assertEqual(generic_step2, "pipx install win2xcur")

    def test_setup_dialog_commands_copy_and_recheck(self):
        dialog = Win2xcurSetupDialog(None, Translator("en"))
        dialog.distro_combo.setCurrentIndex(dialog.distro_combo.findData("debian"))
        self.assertIn("apt", dialog.step1_edit.toPlainText())
        self.assertEqual(dialog.step2_edit.toPlainText(), "pipx install win2xcur")
        # Switch distro -> commands update.
        dialog.distro_combo.setCurrentIndex(dialog.distro_combo.findData("fedora"))
        self.assertIn("dnf", dialog.step1_edit.toPlainText())
        dialog.distro_combo.setCurrentIndex(dialog.distro_combo.findData("arch"))
        self.assertIn("pacman", dialog.step1_edit.toPlainText())
        # Copy button copies the visible command.
        dialog._copy(dialog.step1_edit)
        self.assertEqual(QApplication.clipboard().text(), dialog.step1_edit.toPlainText())
        # Re-check with nothing installed -> stays locked, lists searched paths.
        with patch.object(ui_module, "find_win2xcur", return_value=None):
            self.assertFalse(dialog.recheck())
            self.assertFalse(dialog.continue_btn.isEnabled())
            self.assertIsNone(dialog.win2xcur_path)
        # Re-check after "installing" -> unlocks without restarting the app.
        with patch.object(ui_module, "find_win2xcur", return_value=Path("/home/u/.local/bin/win2xcur")):
            self.assertTrue(dialog.recheck())
            self.assertTrue(dialog.continue_btn.isEnabled())
            self.assertEqual(dialog.win2xcur_path, Path("/home/u/.local/bin/win2xcur"))
        dialog.close()

    def test_setup_dialog_preselects_detected_distro_and_browse(self):
        with patch.object(ui_module, "distro_setup_key", return_value="arch"):
            dialog = Win2xcurSetupDialog(None, Translator("en"))
        self.assertEqual(dialog.distro_combo.currentData(), "arch")
        self.assertIn("pacman", dialog.step1_edit.toPlainText())

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "win2xcur"
            exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            exe.chmod(0o755)
            with patch.object(
                ui_module.QFileDialog, "getOpenFileName", return_value=(str(exe), "All files (*)")
            ):
                dialog._browse()
            self.assertEqual(dialog.win2xcur_path, exe)
            self.assertTrue(dialog.continue_btn.isEnabled())
            self.assertFalse(dialog._error_lbl is not None)
        dialog.close()

    def test_build_windows_theme_accepts_explicit_win2xcur_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "pack"
            src.mkdir()
            make_dib_cur(src / "Arrow.cur")
            fake = make_fake_win2xcur(root / "bin")
            dest = root / "icons"
            with patch.object(wc_module, "find_win2xcur", return_value=None):
                result = build_windows_theme(src, dest, win2xcur_path=fake, native=False)
            self.assertTrue((result.theme_path / "cursors" / "default").is_file())
            # The validation error is friendly and localized, never a raw repr.
            with patch.object(wc_module, "find_win2xcur", return_value=None):
                with self.assertRaises(Win2xcurNotFoundError):
                    build_windows_theme(src, dest, native=False)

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
                self.assertEqual(distro_info.distro_setup_key(), "opensuse")
                self.assertEqual(distro_info.distro_label(), "openSUSE Tumbleweed")

            osrel.write_text('ID=linuxmint\nID_LIKE="ubuntu debian"\nNAME="Linux Mint"\n')
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (osrel,)):
                self.assertEqual(distro_info.distro_setup_key(), "debian")

            osrel.write_text('ID=void\nNAME="Void"\n')
            with patch.object(distro_info, "_OS_RELEASE_PATHS", (osrel,)):
                self.assertEqual(distro_info.distro_setup_key(), "other")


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
            settings["interval_minutes"] = 15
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
            self.assertEqual(target_settings["interval_minutes"], 15)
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
    def test_single_cursor_picker_routes_to_windows_import(self):
        window = Mock()
        window.tr_key.side_effect = Translator("en").tr
        path = Path("Arrow.cur")
        with patch.object(ui_module.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as picker:
            ui_module.MainWindow.import_windows_pack(window, kind="file")
        self.assertIn("*.cur *.ani", picker.call_args.args[3])
        window._import_windows_from_path.assert_called_once_with(path)

    def test_native_windows_does_not_request_win2xcur(self):
        window = Mock()
        window.tr_key.side_effect = Translator("en").tr
        path = Path("cursor-pack.zip")
        with patch.object(ui_module, "sys", SimpleNamespace(platform="win32")), patch.object(
            ui_module, "build_windows_theme"
        ) as build:
            ui_module.MainWindow._import_windows_from_path(window, path)
            worker = window._run_background_with_progress.call_args.args[1]
            progress = Mock()
            worker(progress)
        window.ensure_win2xcur.assert_not_called()
        build.assert_called_once_with(path, ui_module.USER_THEMES, progress=progress, win2xcur_path=None)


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
