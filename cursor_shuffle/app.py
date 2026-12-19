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
from .platform_factory import get_backend
from .randomizer import (
    LEGACY_MODE_TO_TRIGGERS,
    TRIGGER_IDS,
    load_settings_file,
    plan_shuffle,
    record_shuffle_outcome,
    sanitize_pinned_roles,
    sanitize_triggers,
    save_settings_file,
)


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

    if "--list-triggers" in args:
        print(",".join(TRIGGER_IDS))
        return 0

    backend = get_backend()

    if "--quit" in args:
        sent, _response = backend.send_ipc_command("QUIT")
        if not sent:
            return 0  # The GUI is not running.
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            still_running, _status = backend.send_ipc_command("STATUS")
            if not still_running:
                return 0
            time.sleep(0.2)
        print("Timed out waiting for Cursor Shuffle to close", file=sys.stderr)
        return 1

    if "--default" in args:
        sent, resp = backend.send_ipc_command("DEFAULT")
        if sent:
            print(resp)
            return 0 if resp == "DEFAULT" else 1
        settings = load_settings_file()
        settings["default_mode"] = True
        save_settings_file(settings)
        try:
            ok, errors = backend.reset_to_default(int(settings.get("size", 24)))
        except Exception as exc:
            ok, errors = False, [str(exc)]
        if not ok or errors:
            detail = "; ".join(errors) or "unknown error"
            print(f"DEFAULT_ERROR:{detail}", file=sys.stderr)
            return 1
        print("DEFAULT")
        return 0

    if "--status" in args:
        sent, resp = backend.send_ipc_command("STATUS")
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

        sent, resp = backend.send_ipc_command("SETTRIGGERS:" + ",".join(wanted))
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

        sent, resp = backend.send_ipc_command(f"SETMODE:{mode_id}")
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

        sent, resp = backend.send_ipc_command(f"SIZE:{size_val}")
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        tid = settings.get("active_theme", "")
        if tid and not settings.get("default_mode", False):
            backend.apply_theme(tid, size_val)
        settings["size"] = size_val
        save_settings_file(settings)
        print(f"SIZE:{size_val}")
        return 0

    force = "--shuffle-force" in args
    if "--random" in args or force:
        sent, resp = backend.send_ipc_command("RANDOM_FORCE" if force else "RANDOM")
        if sent:
            print(resp)
            return 0
        from .xcursor import scan_themes

        settings = load_settings_file()
        if settings.get("default_mode", False):
            print("DEFAULT_PAUSED")
            return 0
        themes = scan_themes()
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

        apply_result = backend.apply_theme(applied_id, size)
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

        sent, resp = backend.send_ipc_command(f"APPLY:{tid}")
        if sent:
            print(resp)
            return 0
        settings = load_settings_file()
        size = int(settings.get("size", 24))
        backend.apply_theme(tid, size)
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

    # GUI path: import Qt / the window only now.
    from PySide6.QtWidgets import QApplication

    backend = get_backend()

    background_mode = "--background" in args

    if not background_mode:
        sent, _ = backend.send_ipc_command("SHOW")
        if sent:
            sys.exit(0)
    else:
        sent, _ = backend.send_ipc_command("STATUS")
        if sent:
            sys.exit(0)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("tx207")
    app.setApplicationVersion(APP_VERSION)
    app.setDesktopFileName(APP_ID)

    try:
        from .ui import CURSOR_SHUFFLE_STYLESHEET, MainWindow

        app.setStyleSheet(CURSOR_SHUFFLE_STYLESHEET)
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
