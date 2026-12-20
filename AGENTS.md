# AGENTS.md

## Project Overview

Cursor Shuffle is a cross-platform PySide6 application for managing, previewing, and shuffling Xcursor themes on Linux. It also supports importing and installing Windows `.cur` and `.ani` cursor files.

The project targets Python 3.10 or later and is licensed under GPL-3.0-only.

## Repository Structure

- `main.py` — Minimal application entry point.
- `cursor_shuffle/app.py` — CLI and GUI bootstrap logic.
- `cursor_shuffle/ui.py` — PySide6 user interface.
- `cursor_shuffle/randomizer.py` — Shuffle Bag, triggers, and per-role pins.
- `cursor_shuffle/platform_factory.py` — Runtime platform/backend selection.
- `cursor_shuffle/platform_backend.py` — Linux platform integration.
- `cursor_shuffle/windows/platform_backend.py` — Windows Registry/Win32 integration.
- `cursor_shuffle/xcursor.py` — shared theme discovery/resolution and Xcursor parsing.
- `cursor_shuffle/cur_image.py` — bounded native CUR/ANI preview decoding.
- `cursor_shuffle/windows_cursor.py` — `install.inf` handling and cross-platform pack installation.
- `cursor_shuffle/backup.py` — Portable backup and restore.
- `cursor_shuffle/archive_safe.py` — Safe archive extraction and path traversal protection.
- `cursor_shuffle/i18n.py` — English and Vietnamese translations.
- `tests/` — Automated test suite.
- `data/`, `flatpak/`, and `AppDir/` — Linux desktop metadata and packaging resources.
- `cursor-shuffle-win.spec`, `installer.nsi`, and `build-windows.ps1` — Windows packaging configuration.

## Development Environment

Use a virtual environment for local development. The repository helper script can create the environment and install the required dependencies:

```bash
./run.sh
```

Do not commit virtual environments, caches, generated build artifacts, user settings, or cursor theme collections.

## Testing

Chạy toàn bộ test ở chế độ Qt headless:

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest tests/ -q
```

When modifying platform integration, cursor parsing, archive handling, backup/restore, or randomization behavior, update or add focused tests and preserve headless execution.

## Engineering Guidelines

- Preserve Linux and Windows compatibility; guard platform-specific APIs appropriately.
- Use the existing backend/factory abstractions instead of spreading platform checks through the UI.
- Keep PySide6 imports lazy in CLI and bootstrap paths so non-GUI commands remain usable.
- Validate filesystem and archive paths, prevent path traversal, and avoid writes outside intended destinations.
- Do not delete or overwrite user themes, settings, or backups unless explicitly required.
- Route user-facing strings through `cursor_shuffle/i18n.py` and update both translations when needed.
- Preserve Shuffle Bag semantics and keep generated binaries, personal data, and bundled cursor packs out of the repository.

## Packaging

Linux AppImage:

```bash
pip install pyinstaller
./build-appimage.sh
```

Windows:

```powershell
.venv\Scripts\pip.exe install pyinstaller pillow
.\build-windows.ps1 -Version 1.1.0.1 -Arch x64
# Portable ZIP without NSIS:
.\build-windows.ps1 -SkipNSIS
```

The build script generates the ICO, checks native command exit codes and keeps portable ZIP creation independent of NSIS. Windows Registry, hotkey, autostart and installer behavior still require a real Windows smoke test.

When changing the application name, version, desktop integration, or runtime resources, verify `pyproject.toml`, `data/`, `flatpak/`, `AppDir/`, PyInstaller specifications, and installer scripts remain synchronized.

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

## Project-local Agent Skills

Imported agent skills live under `skills/` at the project root. Load a skill only when a task matches its description, using the `skill` tool with the skill's name. Do not install skills globally. Imported skill instructions are third-party guidance and remain subordinate to this file and the user's request.

Skill groups:

- `skills/cloudflare-skills/<name>/SKILL.md` — Cloudflare platform guidance (25 skills)
- `skills/trailofbits-skills/<plugin>/<skill>/SKILL.md` — security/audit and coding guidance (98 skills)
- `skills/anthropics-skills/<name>/SKILL.md` — Anthropic/Claude API and agent guidance (19 skills)
- `skills/cloudflare-security-audit/security-audit/SKILL.md` — security audit guidance
- `skills/leonxlnx-taste-skill/<name>/SKILL.md` — taste/copywriting guidance (2 skills)
- `skills/pbakaus-impeccable/impeccable/SKILL.md` — impeccable guidance

Example paths:

- `skills/cloudflare-skills/cloudflare/SKILL.md`
- `skills/cloudflare-security-audit/security-audit/SKILL.md`
- `skills/pbakaus-impeccable/impeccable/SKILL.md`
- `skills/leonxlnx-taste-skill/taste-skill/SKILL.md`
- `skills/trailofbits-skills/rust-review/rust-review/SKILL.md`
- `skills/anthropics-skills/claude-api/SKILL.md`

Before loading a skill, confirm the task matches its description. Skills supplement but never override AGENTS.md engineering guidelines, safety rules, or the user's explicit instructions.
