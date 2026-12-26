"""CLI & single-instance GUI bootstrap for Cursor Shuffle.

Startup is intentionally lazy: ``--version`` (and friends handled without a
display) answers before PySide6/Qt is ever imported, keeping cold starts and
scripted calls fast. The heavy Qt imports only happen once we know a GUI (or
a Qt-backed headless operation) is actually required.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from . import APP_ID, APP_NAME, APP_VERSION
from .core import agent
from .core.host_env import restore_host_environment
from .core.i18n import tr
from .core.ipc import IPC_SERVER_NAME, send_ipc_command as _send_ipc_command
from .core.randomizer import (
    LEGACY_MODE_TO_TRIGGERS,
    TRIGGER_IDS,
    ensure_pool_initialized,
    get_config_dir,
    load_settings_file,
    plan_shuffle,
    record_shuffle_outcome,
    save_settings_file,
    status_report,
    store_triggers,
)


_VALUE_FLAGS = ("--apply", "--size", "--set-triggers", "--set-mode", "--trigger", "--engine")
_BOOL_FLAGS = (
    "--version", "-v", "--status", "--random", "--shuffle-force",
    "--list-triggers", "--default", "--quit", "--background",
    "--check-update", "--show-update", "--help", "-h", "--engine-ping",
)
# Commands that change what a running tray agent shows or schedules.
_WRITING_FLAGS = (
    "--random", "--shuffle-force", "--apply", "--default", "--size",
    "--set-triggers", "--set-mode", "--engine", "--engine-ping",
)
# What --trigger accepts: the changes that happen on their own.
_AUTOMATIC_TRIGGERS = ("timer", "schedule", "idle")
# Only one of these at a time.  --size goes with the last three.
_ACTIONS = (
    "--quit", "--default", "--status", "--set-triggers", "--set-mode",
    "--random", "--shuffle-force", "--apply", "--check-update",
    "--engine", "--engine-ping",
)

_USAGE = f"""{APP_NAME} {APP_VERSION}

Usage: cursor-shuffle [options]

Shuffle / apply
  --random              Rotate now; manual requests never count as mouse clicks
  --shuffle-force       Rotate immediately, ignoring triggers and cooldown
  --trigger <id>        With --shuffle-force: an automatic change by the tray
                        agent (cooldown applies; skipped while the window is open)
  --apply <theme-id>    Apply one theme by id
  --default             Switch every cursor back to the system default
  --size <16-64>        Cursor size in pixels, also together with one of the
                        first three
  --status              Print the current state as JSON

Automation
  --list-triggers                  List trigger ids
  --set-triggers <id,id,...>       Replace the enabled triggers ("" for none)
  --set-mode <legacy-mode-id>      Compat shim for 2.0 mode ids

Engines (for other apps; no window is opened)
  --engine <json>       Run one cursor_engines request {{"action":..., "params":{{...}}}}
                        on the running instance (tray included), JSON reply on stdout
  --engine-ping         Ping the running instance (answers headless when there is none)

Window
  --background          Start hidden (tray / background mode)
  --check-update        Check GitHub Releases once and exit (no window)
  --show-update         Open the window and show a pending update prompt
  --quit                Close the running window and tray agent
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
    from .platforms.factory import get_backend as _platform_backend

    return _platform_backend()


def send_ipc_command(
    command: str,
    timeout_ms: int = 350,
    *,
    server_name: str | None = None,
) -> tuple[bool, str]:
    """Send IPC without letting an agent child apply a cursor twice.

    A Rust agent starts the same CLI for its cursor jobs.  If a Python window
    is still alive during a hand-over, forwarding those jobs to that window
    would create two owners and two settings writes.  Such children must run
    their cursor operation locally instead.
    """
    cursor_command = command == "DEFAULT" or command.startswith(
        ("RANDOM", "APPLY:", "SIZE:")
    )
    if cursor_command and os.environ.get("CURSOR_SHUFFLE_FROM_AGENT") == "1":
        return False, ""
    return _send_ipc_command(command, timeout_ms, server_name=server_name)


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


def _conflicting_options(args: list[str]) -> list[str]:
    """Options of which only one would be carried out."""
    actions = [flag for flag in _ACTIONS if flag in args]
    if actions == ["--random", "--shuffle-force"]:
        return []  # the same thing, more and less strictly
    if "--size" in args and set(actions) - {"--random", "--shuffle-force", "--apply"}:
        actions.append("--size")
    return actions if len(actions) > 1 else []


def _print_reply(resp: str) -> int:
    """Print the running window's answer; a failed command exits non-zero."""
    if not resp or resp.startswith(("APPLY_ERROR", "DEFAULT_ERROR", "ERROR", "NOT_APPLIED")):
        print(resp or "NO_REPLY", file=sys.stderr)
        return 1
    print(resp)
    return 0


def _write_line_utf8(text: str, *, error: bool = False) -> None:
    """Write one line as UTF-8 bytes, whatever the console code page is.

    Windows consoles default to a local code page that cannot represent
    e.g. Vietnamese theme names; engine JSON goes out as raw UTF-8 instead.
    Falls back to plain ``print`` where there is no binary buffer (tests).
    """
    stream = sys.stderr if error else sys.stdout
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        try:
            buffer.write(text.encode("utf-8", "surrogateescape") + b"\n")
            buffer.flush()
            return
        except (OSError, ValueError):
            pass
    print(text, file=stream)


def _print_engine_reply(resp: str) -> int:
    """Print an engine IPC reply (JSON); a failed request exits non-zero."""
    if not resp:
        _write_line_utf8("NO_REPLY", error=True)
        return 1
    try:
        ok = bool(json.loads(resp).get("ok"))
    except ValueError:
        ok = False
    _write_line_utf8(resp, error=not ok)
    return 0 if ok else 1


def _headless_engine_context():
    """EngineContext backed only by the settings file (no window resident).

    Folder changes go straight to the settings file; a window opened later
    reconciles its tree from it.
    """
    from cursor_engines.pack_folders import JsonFileStore
    from cursor_engines.service import EngineContext

    from .core.randomizer import CONFIG_FILE

    return EngineContext(
        mode="headless",
        version=APP_VERSION,
        folder_store=JsonFileStore(CONFIG_FILE, "pack_folders"),
    )


def _find_theme(theme_id: str) -> dict | None:
    from .cursors.xcursor import scan_themes

    return next((theme for theme in scan_themes(theme_id=theme_id) if theme["id"] == theme_id), None)


def _changed_copy_of(theme: dict, settings: dict) -> str:
    """The copy of a pack that has the cursors the user changed in it; "" if there are none."""
    mappings = settings.get("cursor_mappings", {}).get(theme["id"])
    if not mappings:
        return ""
    from .cursors.cursor_customization import generate_custom_cursor_theme
    from .cursors.xcursor import USER_THEMES

    try:
        return generate_custom_cursor_theme(
            Path(theme["path"]), mappings, USER_THEMES, get_config_dir() / "cursor-originals",
        )[0]
    except (OSError, ValueError) as exc:
        print(f"APPLY_WARNING:{exc}", file=sys.stderr)
        return ""


def _apply_from_cli(theme_id: str, size: int) -> bool:
    """Apply through the backend and report problems on stderr.

    ``ok`` with messages means the theme is in use but one integration failed,
    which the window also treats as applied.
    """
    try:
        ok, errors = get_backend().apply_theme(theme_id, size)
    except Exception as exc:
        ok, errors = False, [str(exc)]
    if not ok:
        print(f"APPLY_ERROR:{'; '.join(errors) or 'unknown error'}", file=sys.stderr)
    elif errors:
        print(f"APPLY_WARNING:{'; '.join(errors)}", file=sys.stderr)
    return ok


def run_headless_cli(args: list[str]) -> int:
    """Handle CLI flags without showing the window.

    Flags: ``--version/-v``, ``--status``, ``--random`` (a manual request that
    does not advance the global-click counter), ``--shuffle-force``, ``--apply <id>``, ``--size <px>``,
    ``--list-triggers``, ``--set-triggers <id,id,...>``,
    ``--set-mode <legacy-mode-id>`` (compat shim), ``--default``, ``--quit``
    (gracefully close the running GUI), ``--background`` (GUI only).
    Returns -1 when the arguments mean "start the GUI".
    """
    if "--version" in args or "-v" in args:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0

    if "--help" in args or "-h" in args:
        print(_USAGE, end="")
        return 0

    # A typing mistake must not go unnoticed, nor open the window.
    unknown = unknown_arguments(args)
    if unknown:
        print(f"Unknown option(s): {' '.join(unknown)}\n", file=sys.stderr)
        print(_USAGE, end="", file=sys.stderr)
        return 2
    conflicting = _conflicting_options(args)
    if conflicting:
        print(f"Use only one of these at a time: {' '.join(conflicting)}", file=sys.stderr)
        return 2

    if "--list-triggers" in args:
        print(",".join(TRIGGER_IDS))
        return 0

    if "--trigger" in args:
        index = args.index("--trigger") + 1
        if "--shuffle-force" not in args or index >= len(args) or args[index] not in _AUTOMATIC_TRIGGERS:
            print(f"--trigger goes with --shuffle-force and one of: {', '.join(_AUTOMATIC_TRIGGERS)}",
                  file=sys.stderr)
            return 2

    if "--quit" in args:
        resident = agent.stop()
        sent, _response = send_ipc_command("QUIT")
        if not sent:
            if resident is not None and agent.is_running():
                print("Timed out waiting for Cursor Shuffle to close", file=sys.stderr)
                return 1
            return 0
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            still_running, _status = send_ipc_command("STATUS")
            if not still_running:
                return 0
            time.sleep(0.2)
        print("Timed out waiting for Cursor Shuffle to close", file=sys.stderr)
        return 1

    if "--engine-ping" in args or "--engine" in args:
        if "--engine-ping" in args:
            raw_request = '{"action": "ping", "params": {}}'
        else:
            idx = args.index("--engine") + 1
            if idx >= len(args):
                print("Missing JSON request after --engine", file=sys.stderr)
                return 2
            raw_request = args[idx]
        # The resident instance (window hidden in the tray included) serves
        # the request itself; without one, run it right here, still with no
        # window — this is also the path taken while only the Rust tray
        # agent is resident.
        sent, resp = send_ipc_command("ENGINE:" + raw_request)
        if sent:
            return _print_engine_reply(resp)
        try:
            request = json.loads(raw_request)
        except ValueError as exc:
            print(f"Invalid JSON after --engine: {exc}", file=sys.stderr)
            return 2
        from cursor_engines.service import handle_engine_request

        reply = handle_engine_request(request, _headless_engine_context())
        _write_line_utf8(json.dumps(reply, ensure_ascii=False))
        return 0 if reply.get("ok") else 1

    if "--default" in args:
        sent, resp = send_ipc_command("DEFAULT")
        if sent:
            return _print_reply(resp)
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

    if "--check-update" in args:
        from .services.update_checker import (
            check_latest_release,
            clear_pending_update,
            save_pending_update,
            update_checks_supported,
        )

        if not update_checks_supported():
            # Flathub ships Flatpak updates; the sandbox has no network.
            print("SKIPPED:flatpak")
            return 0
        if send_ipc_command("STATUS")[0]:
            print("SKIPPED:window-open")
            return 0

        config_dir = get_config_dir()
        try:
            release = check_latest_release()
        except Exception as exc:
            print(f"UPDATE_CHECK_ERROR:{exc}", file=sys.stderr)
            return 1
        if release is None:
            clear_pending_update(config_dir)
            print("UP_TO_DATE")
            return 0
        try:
            save_pending_update(config_dir, release)
        except OSError as exc:
            print(f"UPDATE_CHECK_ERROR:{exc}", file=sys.stderr)
            return 1
        print(f"UPDATE_AVAILABLE:{release['version']}")
        return 0

    if "--status" in args:
        sent, resp = send_ipc_command("STATUS")
        if sent:
            return _print_reply(resp)
        print(json.dumps(status_report(load_settings_file()), ensure_ascii=False))
        return 0

    if "--set-triggers" in args:
        idx = args.index("--set-triggers")
        if idx + 1 >= len(args):
            print(f"Missing trigger list after --set-triggers (valid: {', '.join(TRIGGER_IDS)})",
                  file=sys.stderr)
            return 2
        wanted = [part.strip() for part in args[idx + 1].split(",") if part.strip()]
        invalid = [part for part in wanted if part not in TRIGGER_IDS]
        if invalid:
            print(f"Unknown trigger(s) {','.join(invalid)!r} (valid: {', '.join(TRIGGER_IDS)})",
                  file=sys.stderr)
            return 2

        sent, resp = send_ipc_command("SETTRIGGERS:" + ",".join(wanted))
        if sent:
            return _print_reply(resp)
        settings = load_settings_file()
        store_triggers(settings, wanted)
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
            return _print_reply(resp)
        settings = load_settings_file()
        store_triggers(settings, list(mapped))
        settings["shuffle_click_counter"] = 0
        settings["shuffle_bag"] = []
        save_settings_file(settings)
        print("TRIGGERS:" + ",".join(mapped))
        return 0

    if "--size" in args:
        idx = args.index("--size")
        if idx + 1 >= len(args) or not args[idx + 1].isdecimal():
            print("Missing integer size (16-64) after --size", file=sys.stderr)
            return 2
        size_val = max(16, min(64, int(args[idx + 1])))
        # A theme that is applied next takes the size along.  Do not send a
        # separate SIZE job to an open window: it would reapply the old theme
        # before the requested apply/random job.
        theme_follows = any(flag in args for flag in ("--random", "--shuffle-force", "--apply"))
        agent_child = os.environ.get("CURSOR_SHUFFLE_FROM_AGENT") == "1"
        size_sent = False
        if theme_follows and not agent_child:
            # SETSIZE changes only the window's setting.  The following
            # APPLY/RANDOM command then performs the single cursor write.
            sent, resp = send_ipc_command(f"SETSIZE:{size_val}")
            if sent:
                if resp != f"SIZE:{size_val}":
                    if not resp or resp.startswith(
                        ("APPLY_ERROR", "DEFAULT_ERROR", "ERROR", "NOT_APPLIED")
                    ):
                        return _print_reply(resp)
                    print(f"ERROR:unexpected-size-reply:{resp}", file=sys.stderr)
                    return 1
                size_sent = True
        elif not theme_follows and not agent_child:
            sent, resp = send_ipc_command(f"SIZE:{size_val}")
            if sent:
                return _print_reply(resp)

        if not size_sent:
            # With no window (or for an agent's own child), the CLI owns the
            # settings write.  Keep the existing size-only semantics: without
            # an active theme it only saves the preference for the next apply.
            settings = load_settings_file()
            if not theme_follows:
                tid = settings.get("active_theme", "")
                if tid and not settings.get("default_mode", False):
                    if not _apply_from_cli(tid, size_val):
                        return 1
            settings["size"] = size_val
            save_settings_file(settings)
            if not theme_follows:
                print(f"SIZE:{size_val}")
                return 0

    force = "--shuffle-force" in args
    if "--random" in args or force:
        automatic = args[args.index("--trigger") + 1] if "--trigger" in args else ""
        if automatic:
            # An agent's own automatic job must not be skipped because a
            # window is finishing its hand-over.  Only a user invocation may
            # defer to the window's schedule.
            if (
                os.environ.get("CURSOR_SHUFFLE_FROM_AGENT") != "1"
                and send_ipc_command("STATUS")[0]
            ):
                print("SKIPPED:window-open")
                return 0
        else:
            sent, resp = send_ipc_command("RANDOM_FORCE" if force else "RANDOM")
            if sent:
                return _print_reply(resp)
        from .cursors.xcursor import scan_themes

        settings = load_settings_file()
        if settings.get("default_mode", False):
            print("DEFAULT_PAUSED")
            return 0
        themes = scan_themes()
        ensure_pool_initialized(settings, themes)
        plan = plan_shuffle(themes, settings, trigger=automatic or ("force" if force else "manual"))
        if not plan["pool_size"]:
            settings["shuffle_click_counter"] = plan["click_counter"]
            save_settings_file(settings)
            print("NO_THEMES", file=sys.stderr)
            return 1
        if plan.get("reason") == "cooldown":
            print("COOLDOWN")
            return 0
        if not plan["triggered"] or not plan.get("choice"):
            settings["shuffle_click_counter"] = plan["click_counter"]
            save_settings_file(settings)
            print("NOT_APPLIED", file=sys.stderr)
            return 1
        choice = plan["choice"]
        size = int(settings.get("size", 24))
        assignments = plan.get("role_assignments") or {}
        applied_id = choice["id"]
        custom_base_id = ""
        mixed_path = None
        if assignments:
            from .cursors.cursor_customization import (
                cleanup_stale_mixed_cursor_themes,
                generate_mixed_cursor_theme,
                mixed_theme_sources,
            )
            from .cursors.xcursor import USER_THEMES

            sources = mixed_theme_sources(themes, assignments)
            try:
                applied_id, mixed_path = generate_mixed_cursor_theme(
                    sources, assignments, USER_THEMES, display_label="Mixed"
                )
            except (OSError, ValueError) as exc:
                print(f"APPLY_ERROR:{exc}", file=sys.stderr)
                return 1
            custom_base_id = choice["id"]
        else:
            changed = _changed_copy_of(choice, settings)
            if changed:
                applied_id, custom_base_id = changed, choice["id"]

        if not _apply_from_cli(applied_id, size):
            return 1
        if mixed_path is not None:
            cleanup_stale_mixed_cursor_themes(USER_THEMES, mixed_path)
        settings["active_theme"] = applied_id
        settings["custom_cursor_base_id"] = custom_base_id
        settings["shuffle_bag"] = plan["shuffle_bag"]
        settings["role_bags"] = plan["role_bags"]
        settings["per_role_last_assignments"] = assignments
        if assignments:
            settings["mixed_theme_id"] = applied_id
        settings["shuffle_click_counter"] = plan["click_counter"]
        settings["last_random_at"] = time.time()
        settings["default_mode"] = False
        # Known by its pack, as in the window.
        shown_id = applied_id if assignments else choice["id"]
        record_shuffle_outcome(settings, shown_id)
        save_settings_file(settings)
        print(f"APPLIED:{shown_id}")
        return 0

    if "--apply" in args:
        idx = args.index("--apply")
        if idx + 1 >= len(args):
            print("Missing theme ID after --apply", file=sys.stderr)
            return 2
        tid = args[idx + 1]

        sent, resp = send_ipc_command(f"APPLY:{tid}")
        if sent:
            return _print_reply(resp)
        theme = _find_theme(tid)
        if theme is None:
            print(f"APPLY_ERROR:{tr('err_theme_not_found', name=tid)}", file=sys.stderr)
            return 1
        settings = load_settings_file()
        size = int(settings.get("size", 24))
        changed = _changed_copy_of(theme, settings)
        if not _apply_from_cli(changed or tid, size):
            return 1
        settings["active_theme"] = changed or tid
        settings["active_role_assignments"] = {}
        settings["custom_cursor_base_id"] = tid if changed else ""
        settings["default_mode"] = False
        save_settings_file(settings)
        print(f"APPLIED:{tid}")
        return 0

    return -1


def _start_agent_instead_of_a_window() -> bool:
    """``--background``: leave the tray and the schedule to the agent."""
    if agent.is_running():
        return True
    if not agent.available():
        return False
    from .cursors.xcursor import USER_THEMES, is_preview_theme_id, scan_themes

    # A crash left a preview on the desktop: let the window repair that.
    if any(is_preview_theme_id(path.name) for path in USER_THEMES.glob("*")):
        return False
    if not agent.wait_for_tray(10):
        return False
    load_settings_file()  # moves a 2.x configuration over before the agent reads it
    agent.write_tray_themes(scan_themes())
    return agent.start() or agent.is_running()


def _stop_agent_for_window() -> dict[str, int] | None:
    """Stop the tray agent before Python takes ownership of the desktop."""
    resumed = agent.stop()
    if agent.is_running():
        # Opening the window anyway would leave two timers, hotkey listeners
        # and cursor writers active.  Fail closed instead of cutting a job short.
        raise RuntimeError(tr("err_agent_stop"))
    return resumed


def main() -> None:
    args = sys.argv[1:]
    cli_code = run_headless_cli(args)
    if cli_code >= 0:
        if any(flag in args for flag in _WRITING_FLAGS):
            agent.notify_reload()
        sys.exit(cli_code)

    show_update = "--show-update" in args
    background_mode = "--background" in args and not show_update
    if background_mode:
        sent, _ = send_ipc_command("STATUS", server_name=IPC_SERVER_NAME)
        if sent or _start_agent_instead_of_a_window():
            sys.exit(0)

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

    if not background_mode:
        sent, _ = send_ipc_command(
            "SHOW_UPDATE" if show_update else "SHOW",
            server_name=IPC_SERVER_NAME,
        )
        if sent:
            sys.exit(0)

    # QtWebEngine must be imported before the QApplication exists (see
    # shop.webengine.prepare_before_application).  The GitHub build has no shop
    # package at all, so its absence is expected and never fatal.
    try:
        from .ui.shop.webengine import prepare_before_application
    except ImportError:
        prepare_before_application = None
    if prepare_before_application is not None:
        prepare_before_application()
    app = QApplication(sys.argv)
    # Qt has read its search paths by now; programs started from here on
    # (desktop tools, the file manager) must not inherit the bundle's.
    restore_host_environment(os.environ)
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("tx207")
    app.setApplicationVersion(APP_VERSION)
    app.setDesktopFileName(APP_ID)

    # The window takes the tray and the schedule over from the agent. Do this
    # before settings are read, as the agent may still be applying a change.
    # Keep the original hand-over point, but fail closed: creating MainWindow
    # while the agent is still alive would leave two cursor writers and timers.
    try:
        resumed = _stop_agent_for_window()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)

    try:
        from .core.randomizer import load_settings_file, sanitize_appearance
        from .ui import MainWindow, apply_appearance

        # Views read the palette while constructing their controls and icons.
        try:
            saved_appearance = sanitize_appearance(
                load_settings_file().get("appearance", "dark")
            )
        except Exception:
            saved_appearance = "dark"
        apply_appearance(app, saved_appearance)
        w = MainWindow(start_hidden=background_mode, resumed=resumed, show_update=show_update)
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
