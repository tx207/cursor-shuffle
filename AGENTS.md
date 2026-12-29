# AGENTS.md

## Project Overview

Cursor Shuffle is a cross-platform PySide6 application for managing, previewing, and shuffling Xcursor themes on Linux. It also supports importing and installing Windows `.cur` and `.ani` cursor files.

The project targets Python 3.10 or later and is licensed under GPL-3.0-only.

## Repository Structure

```text
main.py                  source entry point (stays at the root)
agent/                   Rust tray agent: tray icon, schedule, per-app cursor rules,
                         global hotkeys and the typing/shake pointer gestures while
                         the window is closed; Linux over D-Bus, Windows over Win32,
                         no crates
cursor_shuffle/
  app.py                 CLI and GUI bootstrap (headless flags, IPC probes)
  core/                  randomizer (Shuffle Bag, triggers, pins, settings), i18n,
                         ipc (single-instance socket), agent (tray agent client),
                         host_env, archive_safe
  cursors/               xcursor (discovery/parsing), cur_image (CUR/ANI decoding),
                         cursor_customization (remap/mixed themes),
                         gnome_cursor_theme (scalable assets)
  platforms/             factory (backend protocol and selection), linux, windows,
                         distro_info
  services/              backup (backup/restore, update snapshot), update_checker
  ui/                    PySide6 interface (see "UI Layering")
cursor_engines/          importable engines, moved out of the app package:
                         folder_tree, windows_pack + wincursor (Windows pack
                         import/conversion), windows_to_xcursor,
                         xcursor_to_windows, service/remote (tray IPC calling),
                         archive (safe ZIP). Independent of the app: nothing
                         here imports cursor_shuffle or Qt (the app registers
                         its translator via set_translator hooks instead);
tests/
  unit/                  run without a Qt GUI stack
  integration/           backends, themes, backup; need the Qt GUI libraries
  ui/                    widgets and window behaviour; need the Qt GUI libraries
packaging/
  linux/                 AppImage script and PyInstaller spec
  windows/               PowerShell build, PyInstaller spec, NSIS installer, icon helper
  flatpak/               Flatpak manifest
data/                    desktop entry, metainfo, icons (bundled at runtime)
scripts/                 headless UI smoke tests
site/                    GitHub Pages website; `python site/build.py` writes site/dist
```

### Where new code goes

- A new cursor format or theme transformation: `cursors/`.
- A new OS integration: a method on the protocol in `platforms/factory.py`,
  implemented in both `platforms/linux.py` and `platforms/windows.py`.
- A background feature that is neither cursor parsing nor OS integration: `services/`.
- Reusable folder grouping/reordering for any item list: `cursor_engines/folder_tree.py`
  (Qt-free; persist its `to_dict()`, reload with `from_dict` + `reconcile`).
- Importable engines live in top-level `cursor_engines/` (the app imports them
  from there; implementations moved out of `cursor_shuffle/`): folder tree,
  Windows pack import/conversion (`windows_pack`, `wincursor`), both converters,
  and the tray-IPC service/remote — guide in `cursor_engines/README.md`.
  Keep it that way: engine modules must not import `cursor_shuffle` or Qt
  (`tests/unit/test_engine_independence.py` enforces it in a subprocess);
  `CANONICAL_ROLES` is owned by `windows_pack` and re-exported by
  `core/randomizer`, and localized engine messages come from translators the
  app registers in `set_default_language`.
  Other apps reach them on the resident (tray-hidden) window via `ENGINE:<json>`
  IPC commands (`cursor_engines/service.py` dispatch, `MainWindow._handle_engine_ipc`;
  conversions run on `_BackgroundTask`), or headless via
  `cursor-shuffle --engine '<json>'` when no window is resident.
- A new screen: `ui/views/`; a reusable control or dialog: `ui/components/`;
  colours, spacing, icons or styles: `ui/theme/`.
- A new distribution format: its own folder under `packaging/`.
- The tray menu and the automatic triggers exist twice: in `ui/main_window.py`
  while the window is open, and in `agent/src/` (`menu.rs`, `scheduler.rs`,
  `settings.rs`, `i18n.rs`) while it is closed. Change both together. The agent
  never changes a cursor or writes settings; it runs the app's CLI.
  It also repeats how settings are read (`sanitize_settings`), how the UI
  language is chosen (`core/i18n.py`) and which Xcursor image is shown
  (`decode_xcursor`). After changing `_TRAY_ICON_SVG`, run
  `python scripts/render_agent_icon.py`.
- The background tasks are likewise mirrored in the agent: per-app cursor
  rules (`core/app_cursor.py` vs `agent/src/app_cursor.rs`, polled from the
  focused-app report in `platforms/linux.py`/`windows.py` vs
  `agent/src/linux/foreground.rs`/`windows.rs`) and global hotkeys
  (`hotkey`/`pack_hotkeys` in `ui/main_window.py` vs `agent/src/hotkeys.rs`).
  On Linux the hotkeys stay OS-level GNOME keybindings running the app's CLI
  (`--random`/`--apply <id>`), so the agent registers nothing there; on
  Windows it registers them with `RegisterHotKey` from the tray thread.
  The agent decides whether a pack still exists from `installed_themes.json`
  (ids only, written by `core/agent.py:write_tray_themes` next to
  `tray_themes.json`), falling back to the Quick Apply list when absent.
  Per-app rules stay dormant on Wayland desktops without a focused-window
  API (only Hyprland and X11 report one). The pointer gestures are mirrored
  too, system-wide, for when only the agent runs (`gestures.rs` pure
  detector/controller/settings mirror vs `components/cursor_overrides.py`;
  `linux/pointer_gestures.rs` dlopens X11/XFixes and polls `XQueryPointer`/
  `XQueryKeymap`, `windows_gestures.rs` polls `GetCursorPos`/
  `GetAsyncKeyState` and replaces the system cursor). They stay dormant on
  Wayland, which exposes neither. The thread restores the system cursor
  before exit (stop flag + join in `main.rs`).
- Website copy: `site/content.py`, in both languages; layout: `site/template.html`
  and `site/assets/`. Use only the cursor art rendered by `site/tools/cursors3d/`
  (`models.py`, `render.mjs`, then `export.py`), never third-party packs. `.github/workflows/pages.yml` deploys it from `main`.
- Tests: `tests/unit/` if they need no GUI libraries, otherwise
  `tests/integration/` or `tests/ui/`. Keep test file names unique across folders.

## UI Layering (`cursor_shuffle/ui/`)

The interface is a package so screens stay independently readable:

- `theme/tokens.py` — design tokens (palettes, spacing, radii, control sizes);
  views read colours from `tokens.palette()`, never hard-coded hex values.
- `theme/icons.py` — inline SVG icon set (`icon()`/`pixmap()`, cached, falls back to
  the `dot` glyph for unknown names).
- `theme/stylesheet.py` — one generated QSS per appearance (`build_stylesheet(mode)`,
  `apply_stylesheet(app, mode)`).
- `theme/elevation.py` — Cute-only emulation of what QSS cannot express:
  animated `QGraphicsDropShadowEffect` shadows, hover-lift/active-scale
  geometry shifts (guarded so layouts always win), and an offset focus-ring
  overlay. Synced from `stylesheet.apply_*` on every appearance change;
  widgets that already carry a graphics effect (toast/page fade) are skipped.
  Retro Vintage deliberately gets none of this (no lift/scale, 300ms page
  fade); its uppercase+tracked serif headings are emulated by
  `MainWindow._sync_retro_typography` (plain text stashed in a widget
  property, restored when leaving retro).
- `components/widgets.py` — shared building blocks (`make_card`, `make_pill`,
  `make_icon_button`, `SettingsComboBox`, `ButtonFeedbackController`, …).
- `deps.py` — `dep(name)` resolver so tests can
  `patch("cursor_shuffle.ui.<name>")`; re-exported names live in
  `ui/__init__.py`.
- `state.py` — immutable `UiState` snapshot plus the pure text builders.
- `workers.py` — `_BackgroundTask` and the bounded decode pools.
- `components/library_list.py` — theme list widget and its item delegate;
  external file drops still import.
 - `components/preview.py` — `CheckerboardCanvas` and `CursorPreviewWidget`.
  Preview tiles are aliased-file groups (`group_cursor_files` in
  `cursors/xcursor.py`: one tile per role/resolved file), and the panel
  collapses to a main-cursor strip (`collapsedChanged`; the library sidebar
  widens while collapsed).
- `components/dialogs.py` — modal/non-modal dialogs (BLZ guide, missing
  import).
- `components/cursor_overrides.py` — the one owner of the application
  override-cursor push, shared by the click preview (via
  `CursorPreviewWidget.set_override_handler`), hide-while-typing
  (`TypingCursorHider`, attached to the focused text widget via
  `focusChanged`, pointer back `typing_cursor_delay_ms` after the last
  keypress) and shake-to-locate (`ShakeCursorEnlarger` polls `QCursor.pos()`
  while shown; `ShakeDetector` is pure). Priority: preview > shake > hidden.
  Never install an application-wide event filter for these (see the note in
  `preview.py`).
- `shop/` — the Shop tab (Steam build only). One responsibility per module:
  `config` (URL + every limit), `security` (Qt-free validation), `importer`,
  `downloads`, `bridge` (the JS↔Python contract), `pages` (navigation policy),
  `profiles` (the two isolated `QWebEngineProfile`s), `webengine` (guarded
  QtWebEngine import), `steam_auth`, `host` (glue to `MainWindow`), `window`
  (`QTabBar` + `QStackedWidget`). See `docs/shop.md` before changing any of it.
- `views/` — one module per screen (`header`, `sidebar`, `toast`, `library`,
  `auto`, `customization`, `settings`, `about`, `statusbar`); each exposes a `build(window, …)` helper and keeps
  the window-attribute names the tests expect.
- `main_window.py` — `MainWindow`: state, signals, shuffling and the glue
  between views.

Conventions:

- Long operations use `_BackgroundTask` + `_run_background_with_progress`
  (imports, scans, backups, update checks) or the bounded `QThreadPool` decode
  helpers (previews, thumbnails). Results return through signals to the GUI thread.
- State lives in `self.settings` (owned by the GUI thread) and is written with
  `self.save_settings()`. There is no save button: a preference control applies at
  once through `self._change_setting()`, which delays only the file write;
  `_flush_settings()` writes it before the window hides, quits or hands over. Workers receive plain values, never `self.settings`.
- Anything that starts a subprocess for a toggle goes through
  `_run_system_change()`, off the GUI thread.
- Impossible/short states use `show_toast()` and `_pulse_button()`; blocking
  dialogs are reserved for destructive or unrecoverable operations.
- Every visible string goes through `self.tr_key()`; add the key to both
  dictionaries in `cursor_shuffle/core/i18n.py`.

## Development Environment

Use a virtual environment for local development. The repository helper script can create the environment and install the required dependencies:

```bash
./run.sh
```

Do not commit virtual environments, caches, generated build artifacts, user settings, or cursor theme collections.

## Testing

Run the suite with a headless Qt platform:

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest tests/ -q
# Lint (pyflakes rules: undefined names, unused imports, dead code)
ruff check cursor_shuffle tests main.py
```

GUI test modules call `pytest.skip(..., allow_module_level=True)` when Qt cannot
load, so the Qt-free suites (`test_core_logic`, `test_cli_contract`,
`test_archive_limits`, `test_cur_image_validation`, `test_pool_initialization`,
`test_update_checker`, `test_update_guard`) still run in minimal containers. CI
installs the Qt system libraries and runs everything.

When modifying platform integration, cursor parsing, archive handling, backup/restore, or randomization behavior, update or add focused tests and preserve headless execution.

## Engineering Guidelines

- Preserve Linux and Windows compatibility; guard platform-specific APIs appropriately.
- Use the existing backend/factory abstractions instead of spreading platform checks through the UI.
- Keep PySide6 imports lazy in CLI and bootstrap paths so non-GUI commands remain usable. `QtWidgets`/`QtGui` may only be imported inside functions, and settings/IPC commands must go through `cursor_shuffle/core/ipc.py`.
- Every `PlatformBackend` protocol method must be implemented by both backends with a compatible signature; `tests/integration/test_backend_contract.py` enforces this.
- Never register an OS-wide shortcut or overwrite a shared desktop config entry (GNOME `custom-keybindings`, `settings.ini`, `kdeglobals`) unless the operation can be performed safely and reversibly. A failed read is an error, never an empty list.
- Write shared config files atomically (temp file + `os.replace`), never with an in-place truncating write.
- Validate filesystem and archive paths, prevent path traversal, and enforce the `MAX_ARCHIVE_*`/`MAX_BACKUP_*` limits on anything that expands an archive.
- Do not delete or overwrite user themes, settings, or backups unless explicitly required.
- Route user-facing strings through `cursor_shuffle/core/i18n.py` and update both translations when needed.
- Worker threads must not touch `self.settings`, `save_settings()`, or the translator: compute labels on the GUI thread and apply settings changes in the completion callback.
- Preserve Shuffle Bag semantics and keep generated binaries, personal data, and bundled cursor packs out of the repository.
- An update must never lose user data: the Windows updater snapshots the library
  first (`backup.create_update_snapshot`) and the next launch repairs whatever
  the installer removed (`backup.restore_missing_themes_after_update`), while
  `installer.nsi` deletes only this app's payload files, never the whole
  install directory (which can contain a themes folder).
- The click-driven preview may write desktop cursor settings, so it must snapshot the current cursor theme first, restore it on every dismiss/hide/quit path, and delete its `CursorShufflePreview-*` theme (see `_cleanup_interrupted_desktop_preview`). Never preview on the desktop when the snapshot cannot be read.

## Packaging

Both build scripts also build the tray agent with `cargo` (Rust 1.82+). After
changing it, run `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings`
and `cargo test` in `agent/`. The agent has no crates; on Linux it links only
`libc` and `libX11` (foreground detection), on Windows only the Win32 system
libraries. Its pure logic (`scheduler.rs`, `settings.rs`, `app_cursor.rs`,
`hotkeys.rs`, `json.rs`) is unit-tested there; platform FFI is only
exercised on a real desktop.

Linux AppImage:

```bash
pip install pyinstaller
./packaging/linux/build-appimage.sh
```

Windows:

```powershell
.venv\Scripts\pip.exe install pyinstaller pillow
.\packaging\windows\build-windows.ps1 -Version 1.2.0.0 -Arch x64
# Portable ZIP without NSIS:
.\packaging\windows\build-windows.ps1 -SkipNSIS
```

The build script generates the ICO, checks native command exit codes and keeps portable ZIP creation independent of NSIS. Windows Registry, hotkey, autostart and installer behavior still require a real Windows smoke test.

The version has one source of truth: `_FALLBACK_VERSION` in `cursor_shuffle/__init__.py`.
`build-windows.ps1` reads it when `-Version` is omitted, and `installer.nsi`
refuses to build without an explicit `VERSION`/`VI_VERSION`. Release workflows
inject `_RELEASE_VERSION`; never add another hard-coded version number.
`tests/unit/test_core_logic.py` (`test_version_is_synchronized`) fails if they diverge.

When changing the application name, version, desktop integration, or runtime resources, verify `pyproject.toml`, `data/`, and everything under `packaging/` remain synchronized.

## Change Workflow

1. Inspect the relevant implementation and tests before editing.
2. Preserve unrelated user changes in the working tree.
3. Implement the smallest coherent change that satisfies the request.
4. Add or update tests for behavior changes.
5. Run relevant checks and the full test suite when practical.
6. Review the final diff for accidental files, platform regressions, and localization gaps.
7. Report changed files, checks performed, and remaining limitations.

## Shop Tab (Steam Build)

The Shop tab ships in the Steam build only; the public GitHub build excludes
`cursor_shuffle.ui.shop` and Steamworks (see `packaging/`). Rules that must not
be broken — `tests/ui/test_shop_*.py` enforce them:

- QtWebEngine is optional. Never import `QtWebEngineWidgets` outside
  `ui/shop/webengine.py`; the app must start without it.
- At most two tabs, ever. Tab 2 is reused, not duplicated.
- `ShopBridge` is registered on Tab 1 only — Tab 2 must have no `QWebChannel`.
- Tab 2 uses an off-the-record profile; view and page are destroyed **before**
  the profile.
- Every JavaScript parameter is validated; a bad one returns `{ok: false}` and
  never raises.
- A downloaded file is untrusted data and is **never executed**.

Full design and rationale: `docs/shop.md`.

## Safety and Data Handling

Cursor themes, backups, and settings are persistent user data. Prefer recoverable operations, explicit destinations, and non-destructive cleanup. Do not access or expose data outside the repository unless explicitly required.
