"""CLI & single-instance GUI bootstrap for Cursor Shuffle.

Startup is intentionally lazy: ``--version`` (and friends handled without a
display) answers before PySide6/Qt is ever imported, keeping cold starts and
scripted calls fast. The heavy Qt imports only happen once we know a GUI (or
a Qt-backed headless operation) is actually required.
"""
from __future__ import annotations

import json
import sys
import time

from . import APP_ID, APP_NAME, APP_SLUG, APP_VERSION
from .ipc import IPC_SERVER_NAME, send_ipc_command
from .randomizer import (
    LEGACY_MODE_TO_TRIGGERS,
    TRIGGER_IDS,
    ensure_pool_initialized,
    load_settings_file,
    plan_shuffle,
    record_shuffle_outcome,
    sanitize_pinned_roles,
    sanitize_triggers,
    save_settings_file,
)


_VALUE_FLAGS = ("--apply", "--size", "--set-triggers", "--set-mode")
_BOOL_FLAGS = (
    "--version", "-v", "--status", "--random", "--shuffle-force",
    "--list-triggers", "--default", "--quit", "--background", "--help", "-h",
)

_USAGE = f"""{APP_NAME} {APP_VERSION}

Usage: cursor-shuffle [options]

Shuffle / apply
  --random              Rotate using the configured triggers
  --shuffle-force       Rotate immediately, ignoring triggers and cooldown
  --apply <theme-id>    Apply one theme by id
  --default             Switch every cursor back to the system default
  --size <16-64>        Cursor size in pixels
  --status              Print the current state as JSON

Automation
  --list-triggers                  List trigger ids
  --set-triggers <id,id,...>       Replace the enabled triggers
  --set-mode <legacy-mode-id>      Compat shim for 2.0 mode ids

Window
  --background          Start hidden (tray / background mode)
  --quit                Ask the running window to close
  --version, -v         Print the version without loading Qt
  --help, -h            Show this help

Commands that only read or write settings talk to the running window over a
local socket and do not need a display; --random/--apply also load the platform
backend so they work with or without the GUI running.
"""


def get_backend():
    """Return the platform backend, importing it only when a command needs it.

    Kept as a module-level function (not an import) so settings-only commands
    never touch the Qt-backed backend, while tests can still patch this name.
    """
    from .platform_factory import get_backend as _platform_backend

    return _platform_backend()


def unknown_arguments(args: list[str]) -> list[str]:
    """Return flags that no command understands (typos must not open the GUI)."""
    unknown: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in _VALUE_FLAGS:
            index += 2
            continue
        if arg in _BOOL_FLAGS:
            index += 1
            continue
        if arg.startswith("-"):
            unknown.append(arg)
        index += 1
    return unknown


def run_headless_cli(args: list[str]) -> int:
    """Handle CLI flags without showing the window.

    Flags: ``--version/-v``, ``--status``, ``--random`` (respecting the
    clicks trigger), ``--shuffle-force``, ``--apply <id>``, ``--size <px>``,
    ``--list-triggers``, ``--set-triggers <id,id,...>``,
    ``--set-mode <legacy-mode-id>`` (compat shim), ``--default``, ``--quit``
    (gracefully close the running GUI), ``--background`` (GUI only).
    Returns -1 when the arguments mean "start the GUI".
    """
    # Fast paths that do not need a platform backend or Qt.
    if "--version" in args or "-v" in args:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0

    if "--help" in args or "-h" in args:
        print(_USAGE, end="")
        return 0

    if "--list-triggers" in args:
        print(",".join(TRIGGER_IDS))
        return 0

    if "--quit" in args:
        sent, _response = send_ipc_command("QUIT")
        if not sent:
            return 0  # The GUI is not running.
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            still_running, _status = send_ipc_command("STATUS")
            if not still_running:
                return 0
            time.sleep(0.2)
        print("Timed out waiting for Cursor Shuffle to close", file=sys.stderr)
        return 1

    if "--default" in args:
        sent, resp = send_ipc_command("DEFAULT")
        if sent:
            print(resp)
            return 0 if resp == "DEFAULT" else 1
        settings = load_settings_file()
        settings["default_mode"] = True
        save_settings_file(settings)
        try:
            ok, errors = get_backend().reset_to_default(int(settings.get("size", 24)))
        except Exception as exc:
            ok, errors = False, [str(exc)]
        if not ok or errors:
            detail = "; ".join(errors) or "unknown error"
            print(f"DEFAULT_ERROR:{detail}", file=sys.stderr)
            return 1
        print("DEFAULT")
        return 0

    if "--status" in args:
        sent, resp = send_ipc_command("STATUS")
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        default_mode = bool(settings.get("default_mode", False))
        out = {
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
        print(json.dumps(out, ensure_ascii=False))
        return 0

    if "--set-triggers" in args:
        idx = args.index("--set-triggers")
        if idx + 1 >= len(args):
            print(f"Missing trigger list after --set-triggers (valid: {', '.join(TRIGGER_IDS)})",
                  file=sys.stderr)
            return 2
        wanted = sanitize_triggers(
            [part.strip() for part in args[idx + 1].split(",") if part.strip()]
        )
        if "," in args[idx + 1] and not wanted:
            print(f"Unknown trigger(s) {args[idx + 1]!r} (valid: {', '.join(TRIGGER_IDS)})",
                  file=sys.stderr)
            return 2

        sent, resp = send_ipc_command("SETTRIGGERS:" + ",".join(wanted))
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        settings["shuffle_triggers"] = wanted
        settings["random_enabled"] = "timer" in wanted
        settings["random_on_start"] = "startup" in wanted
        save_settings_file(settings)
        print("TRIGGERS:" + ",".join(wanted))
        return 0

    if "--set-mode" in args:
        # Legacy 2.0 compat shim: old mode ids map onto trigger situations.
        idx = args.index("--set-mode")
        if idx + 1 >= len(args):
            print(f"Missing shuffle mode id after --set-mode (valid: {', '.join(LEGACY_MODE_TO_TRIGGERS)})",
                  file=sys.stderr)
            return 2
        mode_id = args[idx + 1].strip()
        mapped = LEGACY_MODE_TO_TRIGGERS.get(mode_id)
        if mapped is None:
            print(f"Unknown shuffle mode {mode_id!r} (valid: {', '.join(LEGACY_MODE_TO_TRIGGERS)})",
                  file=sys.stderr)
            return 2

        sent, resp = send_ipc_command(f"SETMODE:{mode_id}")
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        settings["shuffle_triggers"] = list(mapped)
        settings["random_enabled"] = "timer" in mapped
        settings["shuffle_click_counter"] = 0
        settings["shuffle_bag"] = []
        save_settings_file(settings)
        print("TRIGGERS:" + ",".join(mapped))
        return 0

    if "--size" in args:
        idx = args.index("--size")
        if idx + 1 >= len(args) or not args[idx + 1].isdigit():
            print("Missing integer size (16-64) after --size", file=sys.stderr)
            return 2
        size_val = max(16, min(64, int(args[idx + 1])))

        sent, resp = send_ipc_command(f"SIZE:{size_val}")
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        tid = settings.get("active_theme", "")
        if tid and not settings.get("default_mode", False):
            get_backend().apply_theme(tid, size_val)
        settings["size"] = size_val
        save_settings_file(settings)
        print(f"SIZE:{size_val}")
        return 0

    force = "--shuffle-force" in args
    if "--random" in args or force:
        sent, resp = send_ipc_command("RANDOM_FORCE" if force else "RANDOM")
        if sent:
            print(resp)
            return 0
        from .xcursor import scan_themes

        settings = load_settings_file()
        if settings.get("default_mode", False):
            print("DEFAULT_PAUSED")
            return 0
        themes = scan_themes()
        # Seed the first-run pool in memory; the save below persists it together
        # with the shuffle state, so settings are written exactly once.
        ensure_pool_initialized(settings, themes)
        plan = plan_shuffle(themes, settings, trigger="manual" if not force else "force")
        if not plan["pool_size"]:
            settings["shuffle_click_counter"] = plan["click_counter"]
            save_settings_file(settings)
            print("NO_THEMES", file=sys.stderr)
            return 1
        if not plan["triggered"] or not plan.get("choice"):
            settings["shuffle_click_counter"] = plan["click_counter"]
            save_settings_file(settings)
            print(f"COUNTED:{plan['click_counter']}/{plan['clicks_needed']}")
            return 0
        choice = plan["choice"]
        size = int(settings.get("size", 24))
        assignments = plan.get("role_assignments") or {}
        applied_id = choice["id"]
        custom_base_id = ""
        mixed_path = None
        if assignments:
            # Match the GUI's per-role path: materialise a real mixed pack
            # before handing its id to the platform backend.
            from pathlib import Path

            from .cursor_customization import (
                cleanup_stale_mixed_cursor_themes,
                generate_mixed_cursor_theme,
            )
            from .randomizer import is_generated_theme
            from .xcursor import USER_THEMES

            by_id = {
                theme["id"]: Path(theme["path"])
                for theme in themes
                if not is_generated_theme(theme) and theme.get("path")
            }
            sources = {
                theme_id: by_id[theme_id]
                for theme_id in set(assignments.values())
                if theme_id in by_id
            }
            try:
                applied_id, mixed_path = generate_mixed_cursor_theme(
                    sources, assignments, USER_THEMES, display_label="Mixed"
                )
            except (OSError, ValueError) as exc:
                print(f"APPLY_ERROR:{exc}", file=sys.stderr)
                return 1
            custom_base_id = choice["id"]

        apply_result = get_backend().apply_theme(applied_id, size)
        if isinstance(apply_result, tuple) and len(apply_result) == 2:
            ok, errors = apply_result
            if not ok or errors:
                detail = "; ".join(errors) or "unknown error"
                print(f"APPLY_ERROR:{detail}", file=sys.stderr)
                return 1
        if mixed_path is not None:
            cleanup_stale_mixed_cursor_themes(USER_THEMES, mixed_path)
        settings["active_theme"] = applied_id
        settings["custom_cursor_base_id"] = custom_base_id
        settings["shuffle_bag"] = plan["shuffle_bag"]
        settings["role_bags"] = plan["role_bags"]
        settings["per_role_last_assignments"] = assignments
        settings["shuffle_click_counter"] = plan["click_counter"]
        settings["last_random_at"] = time.time()
        settings["last_shuffle_theme_id"] = applied_id
        settings["default_mode"] = False
        record_shuffle_outcome(settings, applied_id)
        save_settings_file(settings)
        print(f"APPLIED:{applied_id}")
        return 0

    if "--apply" in args:
        idx = args.index("--apply")
        if idx + 1 >= len(args):
            print("Missing theme ID after --apply", file=sys.stderr)
            return 2
        tid = args[idx + 1]

        sent, resp = send_ipc_command(f"APPLY:{tid}")
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        size = int(settings.get("size", 24))
        get_backend().apply_theme(tid, size)
        settings["active_theme"] = tid
        settings["active_role_assignments"] = {}
        settings["custom_cursor_base_id"] = ""
        settings["default_mode"] = False
        save_settings_file(settings)
        print(f"APPLIED:{tid}")
        return 0

    return -1


def main() -> None:
    args = sys.argv[1:]
    cli_code = run_headless_cli(args)
    if cli_code >= 0:
        sys.exit(cli_code)

    unknown = unknown_arguments(args)
    if unknown:
        print(f"Unknown option(s): {' '.join(unknown)}\n", file=sys.stderr)
        print(_USAGE, end="", file=sys.stderr)
        sys.exit(2)

    # GUI path: import Qt / the window only now.
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print(
            "Cannot start the Cursor Shuffle window: PySide6 could not load "
            f"({exc}).\nInstall the Qt system libraries listed in README.md "
            "(libgl1, libegl1, libxkbcommon-x11-0, …) or run --status/--help, "
            "which do not need a display.",
            file=sys.stderr,
        )
        sys.exit(1)

    background_mode = "--background" in args

    if not background_mode:
        sent, _ = send_ipc_command("SHOW", server_name=IPC_SERVER_NAME)
        if sent:
            sys.exit(0)
    else:
        sent, _ = send_ipc_command("STATUS", server_name=IPC_SERVER_NAME)
        if sent:
            sys.exit(0)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("tx207")
    app.setApplicationVersion(APP_VERSION)
    app.setDesktopFileName(APP_ID)

    try:
        from .randomizer import load_settings_file, sanitize_appearance
        from .ui import MainWindow, apply_appearance

        # Resolve the saved appearance (dark/light/corporate/retro/system) before
        # the window is built so icons and custom-painted widgets pick up
        # the right palette.
        try:
            saved_appearance = sanitize_appearance(
                load_settings_file().get("appearance", "dark")
            )
        except Exception:
            saved_appearance = "dark"
        apply_appearance(app, saved_appearance)
        w = MainWindow(start_hidden=background_mode)
        if background_mode:
            if w.tray is not None and w.tray.isVisible() and w.tray_supported:
                w.hide()
            else:
                w.showMinimized()
        else:
            w.show()
    except Exception as exc:
        # A windowed Python build can otherwise fail before showing any UI.
        # Keep the traceback on stderr and make the failure visible to users.
        import traceback
        traceback.print_exc()
        try:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(None, APP_NAME, f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        sys.exit(1)

    sys.exit(app.exec())
