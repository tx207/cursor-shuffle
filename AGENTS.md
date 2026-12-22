# AGENTS.md

## Project Overview

Cursor Shuffle is a cross-platform PySide6 application for managing, previewing, and shuffling Xcursor themes on Linux. It also supports importing and installing Windows `.cur` and `.ani` cursor files.

The project targets Python 3.10 or later and is licensed under GPL-3.0-only.

## Repository Structure

- `main.py` — Minimal application entry point.
- `cursor_shuffle/app.py` — CLI and GUI bootstrap logic (headless flags, IPC probes).
- `cursor_shuffle/ipc.py` — Single-instance local socket helper (QtNetwork only).
- `cursor_shuffle/ui/` — PySide6 user interface package (see "UI Layering").
- `cursor_shuffle/randomizer.py` — Shuffle Bag, triggers, and per-role pins.
- `cursor_shuffle/platform_factory.py` — Runtime platform/backend selection.
- `cursor_shuffle/platform_backend.py` — Linux platform integration.
- `cursor_shuffle/windows/platform_backend.py` — Windows Registry/Win32 integration.
- `cursor_shuffle/xcursor.py` — shared theme discovery/resolution and Xcursor parsing.
- `cursor_shuffle/cur_image.py` — bounded native CUR/ANI preview decoding.
- `cursor_shuffle/windows_cursor.py` — `install.inf` handling and cross-platform pack installation.
- `cursor_shuffle/backup.py` — Portable backup and restore.
- `cursor_shuffle/archive_safe.py` — Safe archive extraction, path traversal and size limits.
- `cursor_shuffle/distro_info.py` — `/etc/os-release` detection and win2xcur setup keys.
- `cursor_shuffle/gnome_cursor_theme.py` — Scalable cursor assets for GNOME Shell.
- `cursor_shuffle/i18n.py` — English and Vietnamese translations.
- `tests/` — Automated test suite (GUI modules skip themselves without a Qt stack).
- `data/`, `flatpak/`, and `scripts/` — Desktop metadata, Flatpak manifest, and release helpers.
- `installer.nsi`, `build-windows.ps1`, and `cursor-shuffle-win.spec` — Windows packaging configuration.

## UI Layering (`cursor_shuffle/ui/`)

The interface is a package so screens stay independently readable:

- `tokens.py` — design tokens (palettes, spacing, radii, control sizes);
  views read colours from `tokens.palette()`, never hard-coded hex values.
- `icons.py` — inline SVG icon set (`icon()`/`pixmap()`, cached, falls back to
  the `dot` glyph for unknown names).
- `stylesheet.py` — one generated QSS per appearance (`build_stylesheet(mode)`,
  `apply_stylesheet(app, mode)`).
- `elevation.py` — Corporate-only emulation of what QSS cannot express:
  animated `QGraphicsDropShadowEffect` shadows, hover-lift/active-scale
  geometry shifts (guarded so layouts always win), and an offset focus-ring
  overlay. Synced from `stylesheet.apply_*` on every appearance change;
  widgets that already carry a graphics effect (toast/page fade) are skipped.
  Retro Vintage deliberately gets none of this (no lift/scale, 300ms page
  fade); its uppercase+tracked serif headings are emulated by
  `MainWindow._sync_retro_typography` (plain text stashed in a widget
  property, restored when leaving retro).
- `widgets.py` — shared building blocks (`make_card`, `make_pill`,
  `make_icon_button`, `SettingsComboBox`, `ButtonFeedbackController`, …).
- `deps.py` — `dep(name)` resolver so tests can
  `patch("cursor_shuffle.ui.<name>")`; re-exported names live in
  `ui/__init__.py`.
- `state.py` — immutable `UiState` snapshot plus the pure text builders.
- `workers.py` — `_BackgroundTask` and the bounded decode pools.
- `library_list.py` — theme list widget and its item delegate.
- `preview.py` — `CheckerboardCanvas` and `CursorPreviewWidget`.
- `dialogs.py` — modal/non-modal dialogs (BLZ guide, win2xcur setup, missing
  import).
- `views/` — one module per screen (`header`, `toast`, `library`, `auto`,
  `about`, `statusbar`); each exposes a `build(window, …)` helper and keeps
  the window-attribute names the tests expect.
- `main_window.py` — `MainWindow`: state, signals, shuffling and the glue
  between views.

Conventions:

- Long operations use `_BackgroundTask` + `_run_background_with_progress`
  (imports, scans, backups, update checks) or the bounded `QThreadPool` decode
  helpers (previews, thumbnails). Results return through signals to the GUI thread.
- State lives in `self.settings` (owned by the GUI thread) and is written with
  `self.save_settings()`. Workers receive plain values, never `self.settings`.
- Impossible/short states use `show_toast()` and `_pulse_button()`; blocking
  dialogs are reserved for destructive or unrecoverable operations.
- Every visible string goes through `self.tr_key()`; add the key to both
  dictionaries in `cursor_shuffle/i18n.py`.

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
- Keep PySide6 imports lazy in CLI and bootstrap paths so non-GUI commands remain usable. `QtWidgets`/`QtGui` may only be imported inside functions, and settings/IPC commands must go through `cursor_shuffle/ipc.py`.
- Every `PlatformBackend` protocol method must be implemented by both backends with a compatible signature; `tests/test_backend_contract.py` enforces this.
- Never register an OS-wide shortcut or overwrite a shared desktop config entry (GNOME `custom-keybindings`, `settings.ini`, `kdeglobals`) unless the operation can be performed safely and reversibly. A failed read is an error, never an empty list.
- Write shared config files atomically (temp file + `os.replace`), never with an in-place truncating write.
- Validate filesystem and archive paths, prevent path traversal, and enforce the `MAX_ARCHIVE_*`/`MAX_BACKUP_*` limits on anything that expands an archive.
- Do not delete or overwrite user themes, settings, or backups unless explicitly required.
- Route user-facing strings through `cursor_shuffle/i18n.py` and update both translations when needed.
- Worker threads must not touch `self.settings`, `save_settings()`, or the translator: compute labels on the GUI thread and apply settings changes in the completion callback.
- Preserve Shuffle Bag semantics and keep generated binaries, personal data, and bundled cursor packs out of the repository.
- An update must never lose user data: the Windows updater snapshots the library
  first (`backup.create_update_snapshot`) and the next launch repairs whatever
  the installer removed (`backup.restore_missing_themes_after_update`), while
  `installer.nsi` deletes only this app's payload files, never the whole
  install directory (which can contain a themes folder).
- The click-driven preview may write desktop cursor settings, so it must snapshot the current cursor theme first, restore it on every dismiss/hide/quit path, and delete its `CursorShufflePreview-*` theme (see `_cleanup_interrupted_desktop_preview`). Never preview on the desktop when the snapshot cannot be read.

## Packaging

Linux AppImage:

```bash
pip install pyinstaller
./build-appimage.sh
```

Windows:

```powershell
.venv\Scripts\pip.exe install pyinstaller pillow
.\build-windows.ps1 -Version 1.1.2 -Arch x64
# Portable ZIP without NSIS:
.\build-windows.ps1 -SkipNSIS
```

The build script generates the ICO, checks native command exit codes and keeps portable ZIP creation independent of NSIS. Windows Registry, hotkey, autostart and installer behavior still require a real Windows smoke test.

The version has one source of truth: `_FALLBACK_VERSION` in `cursor_shuffle/__init__.py`.
`build-windows.ps1` reads it when `-Version` is omitted, and `installer.nsi`
refuses to build without an explicit `VERSION`/`VI_VERSION`. Release workflows
inject `_RELEASE_VERSION`; never add another hard-coded version number.
`tests/test_core_logic.py::test_version_is_synchronized` fails if they diverge.

When changing the application name, version, desktop integration, or runtime resources, verify `pyproject.toml`, `data/`, `flatpak/`, PyInstaller specifications, and installer scripts remain synchronized.

## Change Workflow

1. Inspect the relevant implementation and tests before editing.
2. Preserve unrelated user changes in the working tree.
3. Implement the smallest coherent change that satisfies the request.
4. Add or update tests for behavior changes.
5. Run relevant checks and the full test suite when practical.
6. Review the final diff for accidental files, platform regressions, and localization gaps.
7. Report changed files, checks performed, and remaining limitations.

## Safety and Data Handling

Cursor themes, backups, and settings are persistent user data. Prefer recoverable operations, explicit destinations, and non-destructive cleanup. Do not access or expose data outside the repository unless explicitly required.
