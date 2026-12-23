<div align="center">

# Cursor Shuffle

**Manage, live-preview, mix, and automatically rotate mouse cursors on Linux and Windows — with native `.cur`/`.ani` import on Windows and built-in Xcursor conversion on Linux.**

[![Release](https://img.shields.io/github/v/release/tx207/cursor-shuffle?style=flat-square&color=3584e4)](https://github.com/tx207/cursor-shuffle/releases)
[![License: GPL-3.0-only](https://img.shields.io/badge/license-GPL--3.0--only-blue?style=flat-square)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows-brightgreen?style=flat-square)](https://github.com/tx207/cursor-shuffle)
[![PySide6](https://img.shields.io/badge/PySide6-Qt6-41CD52?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![UI Language](https://img.shields.io/badge/i18n-EN%20%7C%20VI-informational?style=flat-square)](https://github.com/tx207/cursor-shuffle)

**[⬇️ Download Latest](https://github.com/tx207/cursor-shuffle/releases/latest)** · **[⚡ Quick Start](#-quick-start)** · **[✨ Features](#-features)** · **[⌨️ CLI](#%EF%B8%8F-shortcuts--cli)** · **[❓ FAQ](#-faq--troubleshooting)** · **[📄 License](#-license--third-party-credits)**

![Cursor Shuffle demo: theme library, live cursor previews, and app actions](assets/show_case.gif)

*Live demo: theme library, animated cursor previews, hotspot view, and one-click actions.*

</div>

> **Independent project notice — Not affiliated with BLZ**
>
> Cursor Shuffle is an independent open-source application developed and maintained solely by **`tx207`**. I am **not BLZ (`BLZ_部落長`)**, and this project is **not created, owned, endorsed, sponsored, or maintained by BLZ** or any other cursor creator.
>
> **No cursor packs are bundled, hosted, sold, or redistributed** in this repository or its releases. The cursor artwork visible in the demo and screenshots is strictly third-party example artwork belonging to BLZ (see [Third-Party Credits](#-license--third-party-credits)). Cursor Shuffle works with any compatible Xcursor or Windows `.cur`/`.ani` pack from any source.

<div align="center">

### 🎨 Get Pixel-Art Cursor Packs by 部落長 _BLZ_

[![Ko-fi](https://img.shields.io/badge/Ko--fi-Download%20BLZ%20Packs-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/blz_404/shop)
[![VSThemes — Vivian (link mẫu)](https://img.shields.io/badge/VSThemes-Vivian%20%28sample%20link%29-4F46E5?style=for-the-badge)](https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html)
[![X](https://img.shields.io/badge/X-%40BLZ__pixel-000000?style=for-the-badge&logo=x&logoColor=white)](https://x.com/BLZ_pixel)
[![Pixiv](https://img.shields.io/badge/Pixiv-5180178-0096FA?style=for-the-badge)](https://www.pixiv.net/users/5180178)

<sub>
  <strong>Official:</strong> <a href="https://ko-fi.com/blz_404/shop">Ko-fi Shop</a> · <a href="https://x.com/BLZ_pixel">X (@BLZ_pixel)</a> · <a href="https://x.com/BLZ61486144">X (backup)</a> · <a href="https://www.pixiv.net/users/5180178">Pixiv</a>
  &nbsp;|&nbsp;
  <strong>Third-party sample:</strong> <a href="https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html">VSThemes — Vivian (link mẫu)</a> — not a full-version download.
  <br />
  <em>Cursor Shuffle is an independent GPL-3.0 tool and is not affiliated with 部落長 _BLZ_. Please support the artist directly.</em>
</sub>

</div>

### Screenshots

| Theme library | Automation settings |
|---|---|
| ![Cursor Shuffle theme library showing installed themes and live cursor previews](assets/screenshot-main.png) | ![Cursor Shuffle automation settings showing shuffle triggers and timing options](assets/screenshot-automation.png) |

*Linux desktop interface shown. Cursor packs shown in the UI are user-imported third-party examples and are not included with Cursor Shuffle.*

</div>

---

## ✨ Features

| Feature | Summary |
|---|---|
| **Cross-platform import** | Import Xcursor themes on Linux and `.cur`/`.ani` packs (ZIP, folder, or single file) natively on Windows or using built-in conversion on Linux |
| **Mix & match across packs** | Combine roles from different installed themes — e.g., pointer from Pack A, text beam from Pack B, wait cursor from Pack C |
| **Pin any of 15 cursor roles** | Lock your preferred pointer, wait, link, or resize cursor so shuffling never overrides it |
| **Smart automatic rotation** | 6 configurable triggers + a **Shuffle Bag** that rotates without repeats |
| **System Default** | Restore the OS cursor and temporarily pause shuffle/hotkey triggers without changing the theme library |
| **Live animated previews** | Click a cursor tile to try it in the app and on the whole desktop at native hotspot; click again (or press Esc) to restore your previous cursor |
| **Portable, scriptable & bilingual** | No-admin Windows Portable ZIP, Linux AppImage, CLI with JSON `--status`, ZIP backup/restore, and English / Vietnamese UI |
| **Windows updates** | Checks GitHub Releases in the background, downloads and verifies the official installer, then installs it directly without opening a browser — the theme library is snapshotted first and restored automatically if the update removes it |

### Windows `.cur`/`.ani` & Linux Xcursor Import
Open **Import** and choose **ZIP file…** (TAR archives of Xcursor themes work too) or **Folder…**. Cursor Shuffle detects whether the pack holds Windows cursors or an Xcursor theme and imports it accordingly; from a pack with both, it takes the format of your system. ZIPs, folders and single `.cur`/`.ani`/`.inf` files can also be dragged onto the library.

- **Role detection:** Follows the pack's installer `.inf` file (`install.inf` or any other name), or infers roles from filenames (`Arrow.cur`, `Wait.ani`, `Hand.cur`, etc.). A pack with several `.inf` schemes imports one of them and says how many are left; drag a particular `.inf` file onto the library to get that scheme.
- **Windows:** Writes `.cur`/`.ani` paths directly to `HKCU\Control Panel\Cursors` with native DPI scaling, and saves them as the *Cursor Shuffle* scheme in Mouse Properties.
- **Linux:** Imports Xcursor themes natively, and converts `.cur`/`.ani` packs to Xcursor with the built-in converter.
- **Safe extraction:** Built-in path-traversal protection for ZIP/TAR archives (`archive_safe.py`).

### Theme Mixing & Role Pinning
Every theme is mapped to **15 canonical cursor roles** (normal pointer, text beam, wait/busy, hand/link, resize arrows, etc.):

- **Per-function randomization (`Randomize each cursor function separately`):** Pulls each eligible role independently from your enabled pool to generate a mixed theme on every shuffle.
  - Adjust the **eligible role share** (`10–100%`). Unselected roles retain the current base theme.
  - Enable **never reuse the previous mix's source** to avoid repeating the immediately prior source pack when alternatives exist.
- **Pin a fixed cursor per role (`Automation ▸ Pin a fixed cursor per role`):** Lock any of the 15 roles to a specific pack. Changes apply immediately, and pinned roles always take precedence over whole-theme and per-role shuffling.
- **Conflict detection:** Automatically flags overlapping rules in the UI (e.g., per-role mode + pinned roles, very short interval + low request count, or idle + timer with cooldown handling to prevent double-firing).

### Automatic Rotation & Triggers
Automation separates **when** a switch happens from **what** changes:

- **Whole-theme mode (Shuffle Bag):** Cycles through every enabled theme once without repetition, then reshuffles the pool when exhausted.
- **Per-role mode:** Generates a freshly mixed theme across multiple source packs on each trigger.

| Trigger | CLI ID | Behavior | Tuning |
|---|---|---|---|
| **Time interval** | `timer` | Rotates every *N* minutes | Interval (min), reset on manual shuffle |
| **After *N* clicks** | `clicks` | Rotates after *N* shuffle requests (button, hotkey, CLI); on X11 every mouse click outside the app counts too | Clicks per rotation (`1–100`) |
| **On startup** | `startup` | Rotates once after launch | Delay (`0–60 s`) |
| **Scheduled times** | `schedule` | Rotates at specific clock times | `HH:MM` list (e.g. `08:00,18:00`) |
| **Per cursor function** | `per_role` | Mixes individual roles across enabled packs | Eligible share (`10–100%`), avoid previous source |
| **When idle** | `idle` | Rotates once after *N* minutes of inactivity (on Linux: GNOME, or X11 with `xprintidle`) | Idle threshold (`1–480 min`) |

> **Wayland and Windows note:** Wayland blocks global mouse-click monitoring and the app has none for Windows, so there `clicks` counts only *shuffle requests* (button, hotkey, or CLI).

### Live Previews, Backups & Localization
- **Async live previews** with animation playback, hotspot overlay, and LRU caching.
- **Click-driven cursor preview:** a single click applies one application-wide override cursor (animated frames keep playing) and, on Linux (except niri and COSMIC), a temporary desktop theme so the pointer changes outside the window too. One more click, Esc, closing the window, or quitting puts the previous cursor theme back — the throwaway theme lives in `~/.local/share/icons/CursorShufflePreview-*`, never appears in the library, and is cleaned up on the next launch if a crash ever leaves it behind.
- **Portable ZIP backup & restore** storing a manifest, imported themes, and settings. *(Backups preserve each OS's stored format and do not convert between Windows and Linux.)*
- **Bilingual UI:** Full English (`en`) and Vietnamese (`vi`) translations.
- **Settings apply as you change them:** there is no save button. Shortcuts are set by pressing them, and **Default settings** in the header of the Automation and Settings tabs puts that tab back to its defaults.
- **Dark / Light / Corporate / Retro appearance:** Switch between the dark, light, Corporate Clean and Retro Vintage interfaces with the icon group on the left of the header. Corporate Clean is a restrained business look — corporate blue (`#1e40af`) on a pale slate ground (`#f8fafc`) with white cards, 12px card radii and an Action Blue (`#3b82f6`) focus border, plus emulated elevation: animated card/button shadows, a 2px hover lift (active press scales primary buttons to 98%) and an offset focus ring. Retro Vintage is sepia (`#8b4513`) on cream paper (`#f5e6d3`) with 2px brown borders, 4px radii, serif headings and no motion at all — nothing lifts, scales or transitions quickly. Choose **System default** to follow the OS colour scheme; the choice is saved with your settings and included in backups.

---

## ⚡ Quick Start

### Windows
- **Installer (recommended):** Download `Cursor_Shuffle_Setup_<version>_x64.exe` from the [latest release](https://github.com/tx207/cursor-shuffle/releases/latest) — per-user install to `%LOCALAPPDATA%\Cursor Shuffle` with Start Menu shortcut and optional desktop shortcut / autostart.
- **Portable (no admin required):** Download `Cursor_Shuffle_Portable_<version>_x64.zip`, extract anywhere, and run `cursor-shuffle.exe`.

### Linux (AppImage)
Download `Cursor_Shuffle-<version>-x86_64.AppImage` from the [latest release](https://github.com/tx207/cursor-shuffle/releases/latest), then:

```bash
chmod +x /path/to/Cursor_Shuffle-<version>-x86_64.AppImage
/path/to/Cursor_Shuffle-<version>-x86_64.AppImage
```

The first launch registers a `.desktop` entry under `~/.local/share/applications` so it appears in your app launcher.

Releases after v1.1.1 need glibc 2.35 or newer (Debian 12, Ubuntu 22.04, Linux Mint 21, Fedora 36 and later). On Enterprise Linux 9, run from source.

### Run from Source

```bash
# Linux
git clone https://github.com/tx207/cursor-shuffle.git
cd cursor-shuffle
./run.sh    # creates .venv, installs dependencies, and launches the app (Python 3.10+)
```

```powershell
# Windows (PowerShell)
git clone https://github.com/tx207/cursor-shuffle.git
cd cursor-shuffle
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

---

## 📦 Adding Cursor Packs

Cursor Shuffle does **not** include any cursor themes. Bring your own compatible packs from any creator, open-source repo, gallery, or custom design:

- **Windows cursor packs (`.cur` / `.ani`):** ZIP archive, extracted folder (with or without an `.inf` file), or a single `.cur`/`.ani`/`.inf` file dragged onto the library.
- **Linux Xcursor themes:** Standard theme archive or folder containing `index.theme` + `cursors/`. *(You can also place them in your icons directory manually and press **Refresh**.)*

**To import a pack:**
1. Download any compatible Xcursor or `.cur`/`.ani` cursor pack.
2. Open Cursor Shuffle and select **Import** → **ZIP file…** or **Folder…**. The cursor format is detected automatically.
   - **Windows:** imports `.cur`/`.ani` natively.
   - **Linux:** imports Xcursor natively; converts `.cur`/`.ani` with the built-in converter.

For headless conversion after installing the Python dependencies:

```bash
python -m cursor_shuffle.cursors.wincursor Arrow.cur ./left_ptr
python -m cursor_shuffle.cursors.wincursor pack.zip ~/.local/share/icons --scale 1.5 --shadow
```

For a single cursor, the destination is an Xcursor file. For a ZIP, folder or
`.inf` file, the destination is the parent directory for the new theme.
The converter rejects unsafe archives and limits extracted data and image sizes.
On Linux it writes canonical Xcursor files (for example `left_ptr`, `watch`,
`xterm`, and `hand2`) and relative compatibility symlinks, including Cursor
Shuffle's internal role names. Missing roles point to a converted fallback.
The role and alias definitions live in `cursor_shuffle/cursors/windows_cursor.py`.

*(The app also includes a guide under **Import → Download BLZ cursor packs…** pointing to the third-party creator whose packs appear in the screenshots; please follow each creator's own license and attribution terms.)*

---

## 💻 Platform Compatibility

| Capability | Linux | Windows |
|---|---|---|
| **Desktop integration** | See [Linux desktops](#linux-desktops) | Registry (`HKCU\Control Panel\Cursors`) + Win32 integration |
| **Display server** | X11 & Wayland (global mouse clicks count for the `clicks` trigger on X11 only) | Native desktop |
| **Pack formats** | Xcursor natively; `.cur`/`.ani` converted with the built-in converter | `.cur`/`.ani` natively (no conversion needed) |
| **Packaging** | AppImage (`zstd`, FUSE 3 runtime) · Source (`./run.sh`) · Flatpak-aware paths | NSIS installer (per-user) · Portable ZIP (no admin) · Source |
| **Global hotkey** | GNOME, Budgie, Pantheon (enable in Settings tab) + in-app `Ctrl+Alt+R` | In-app `Ctrl+Alt+R` only |
| **CLI & tray** | Full CLI + JSON `--status` + tray | Full CLI + JSON `--status` + tray |

### Linux desktops

| Desktop | How the cursor is applied |
|---|---|
| GNOME, Budgie, Pantheon | `gsettings` (`org.gnome.desktop.interface`), plus `cursors_scalable` for GNOME Shell |
| Cinnamon, MATE | The desktop's own `gsettings` schema, plus GNOME's for GTK apps |
| KDE Plasma | `plasma-apply-cursortheme`, `kcminputrc` and a KDE change notification |
| XFCE | `xfconf-query` |
| Hyprland, Sway | `hyprctl setcursor`, `swaymsg seat '*' xcursor_theme` |
| niri, COSMIC | Apps only: the compositor's own pointer must be set in its settings |

Every desktop also gets the standard fallbacks (GTK `settings.ini`, the `default`
icon theme and `~/.Xresources`). Running apps may need a restart.

---

## ⌨️ Shortcuts & CLI

Cursor Shuffle is **single-instance**: launching it again focuses the existing window.

| Action | Shortcut / Command |
|---|---|
| Shuffle now | *Shuffle now* button · `Ctrl+Alt+R` · Tray · `cursor-shuffle --random` |
| Force shuffle (ignore counter) | `cursor-shuffle --shuffle-force` |
| Set active triggers | `cursor-shuffle --set-triggers timer,clicks` *(IDs: `timer`, `clicks`, `startup`, `schedule`, `per_role`, `idle`)* |
| Apply a specific theme | `cursor-shuffle --apply <theme-id>` |
| Restore the OS default cursor | *System Default* button/tray · `cursor-shuffle --default` |
| Set cursor size | `cursor-shuffle --size 32` *(also together with `--apply`, `--random` or `--shuffle-force`)* |
| Print status as JSON | `cursor-shuffle --status` |
| Launch in background | `cursor-shuffle --background` |
| Print version (no Qt load) | `cursor-shuffle --version` |
| Show every option | `cursor-shuffle --help` |

**In the background.** AppImage and Windows builds include a small native tray
agent. Closing the window to the tray (or starting with `--background`) leaves only
that agent running, with the tray icon and the schedule; the app itself runs when
you open the window and for each cursor change. Without the agent (a source
checkout that has not built it, or no tray to show an icon in) the app stays in
the background itself.

`--status`, `--set-triggers`, `--set-mode`, `--size`, `--quit`, `--version`, and
`--help` only touch settings and the local IPC socket, so they work over SSH and
on machines without a display (no Qt GUI libraries needed). `--random` and
`--apply` also load the platform backend so they work with or without the window
running. A command that could not apply a cursor exits with status `1`.

> On GNOME, enable the system-wide hotkey inside the **Settings** tab (it is
> registered through `gsettings`). On other Linux desktops, bind
> `cursor-shuffle --random` in the desktop's keyboard settings; the app shows the
> exact command. Windows currently has no native
> `WM_HOTKEY` handler, so the panel is hidden there and only the in-app
> `Ctrl+Alt+R` shortcut is available.
>
> **System Default** removes the cursor overrides applied by Cursor Shuffle and pauses automatic rotation, mouse-click rotation, and hotkeys. It does not delete or reset themes in the library. Apply a theme to leave Default mode and resume the saved triggers.

---

## 🗂️ Data Locations

```text
Windows  %APPDATA%\cursor-shuffle\                        settings.json, backups
         %LOCALAPPDATA%\cursor-shuffle\themes\            imported cursor themes
         %LOCALAPPDATA%\cursor-shuffle\cache\             cache files

Linux    ~/.config/cursor-shuffle/                        settings.json, cursor-originals/
         ${XDG_DATA_HOME:-~/.local/share}/icons/<Theme>/  user Xcursor themes
         ~/.cache/cursor-shuffle/                         cache
```

On Flatpak, cursor themes are stored in the app's private `XDG_DATA_HOME/icons/` directory.

---

## ❓ FAQ & Troubleshooting

**Are you BLZ, or is Cursor Shuffle affiliated with BLZ?**
No. Cursor Shuffle is an independent, unofficial open-source project (**GPL-3.0-only**) created by **`tx207`**. I am not BLZ, I do not sell or redistribute any BLZ packs, and all rights to the example cursors visible in screenshots remain solely with BLZ.

**Does Cursor Shuffle bundle any cursor themes?**
No. The app ships with zero themes. Import any compatible Xcursor or Windows `.cur`/`.ani` pack via **Import**.

**Can I use Windows `.cur`/`.ani` cursors on Linux?**
Yes. Import the ZIP, folder, or individual files; Cursor Shuffle converts them to Xcursor with the built-in converter without external conversion tools.

**Does it require admin rights on Windows?**
No. Use `Cursor_Shuffle_Portable_<version>_x64.zip` or the per-user installer (`%LOCALAPPDATA%\Cursor Shuffle`).

**How do I uninstall and get the OS default cursor back?**
On Windows the installer asks first and restores the Windows Default cursor scheme automatically as part of uninstalling (silent `/S` uninstalls do the same, without asking); choose *No* only if you want to keep the current custom cursor. The uninstaller can also be launched any time from the **Uninstall Cursor Shuffle** button on the About page (installer installs only). Saved settings and imported themes are kept by the Windows uninstaller, so a reinstall picks up where you left off: the uninstaller removes only the program files, never a `themes` folder it finds in the install directory. On Linux (AppImage/source) and Windows Portable there is no uninstaller, so click **System Default** — or run `cursor-shuffle --default` once — *before* deleting the app files, otherwise the last applied theme stays active; settings/themes live in `%APPDATA%\cursor-shuffle` / `~/.config/cursor-shuffle` and can be deleted manually for a factory reset.

**Can I restore a backup ZIP across Windows and Linux?**
No. Backups preserve each OS's stored format and do not convert between `.cur`/`.ani` and Xcursor. To reuse a Windows pack on Linux, import the original `.cur`/`.ani` pack directly.

**Why doesn't "After *N* clicks" count regular mouse clicks on Wayland?**
Wayland blocks global click monitoring, so there the trigger tracks only *shuffle requests* (button, hotkey, CLI). On X11 mouse clicks outside the app count as well.

### Troubleshooting

| Issue | Fix |
|---|---|
| **Cursor doesn't update in some apps** | Restart the affected apps (Flatpak/XWayland on Linux; Explorer on Windows) |
| **No tray icon on GNOME** | Enable the *App Indicator* extension, or choose "Minimize to Dock" close behavior |
| **Windows import fails** | Confirm `.cur`/`.ani` files are valid and inspect the pack's `.inf` file |
| **Manually copied theme missing** | Verify the folder contains `index.theme` + `cursors/`, then click **Refresh** |

---

## 🛠️ Development, Packaging & Architecture

```bash
# Lint (pyflakes rules: undefined names, unused imports, dead code)
ruff check cursor_shuffle tests main.py

# Run tests (headless Qt; GUI modules skip themselves when Qt cannot load)
QT_QPA_PLATFORM=offscreen python3 -m pytest tests/ -q

# Tray agent (Rust 1.82+). Both packaging scripts build it; from source it is
# optional and picked up from agent/target/release
cargo test --manifest-path agent/Cargo.toml
cargo build --release --manifest-path agent/Cargo.toml

# Linux: build AppImage
pip install pyinstaller
./packaging/linux/build-appimage.sh        # -> Cursor_Shuffle-<version>-x86_64.AppImage

# Windows: build NSIS installer + Portable ZIP
.venv\Scripts\pip.exe install pyinstaller pillow
.venv\Scripts\python.exe -m PyInstaller packaging\windows\cursor-shuffle-win.spec
.\packaging\windows\build-windows.ps1        # -> Setup exe + Portable ZIP
```

**CI/CD:** Pushing a `v*` tag triggers GitHub Actions to build:
- Ubuntu 22.04 container → AppImage (`zstd` compressed, FUSE 3 runtime)
- `windows-latest` → NSIS installer + Portable ZIP

<details>
<summary><strong>Project Architecture</strong></summary>

```text
main.py                     thin entrypoint (--version needs no Qt)
agent/                      tray icon + schedule while the window is closed (Rust)
cursor_shuffle/
├── app.py                  CLI + GUI bootstrap (lazy Qt imports)
├── core/
│   ├── randomizer.py       Shuffle Bag + triggers + pins + migration
│   ├── i18n.py             translation (vi/en)
│   ├── ipc.py              single-instance local socket
│   ├── agent.py            starts, stops and queries the tray agent
│   ├── host_env.py         clean environment for host programs
│   └── archive_safe.py     safe ZIP/TAR extraction (path traversal protection)
├── cursors/
│   ├── xcursor.py          Xcursor parser (QImage), LRU cache, scanner
│   ├── cur_image.py        CUR/ANI decoder + animated frames
│   ├── windows_cursor.py   pack import + install.inf + built-in conversion
│   ├── cursor_customization.py  theme remapping + per-role mixed themes
│   └── gnome_cursor_theme.py    cursors_scalable generator for GNOME Shell
├── platforms/
│   ├── factory.py          runtime OS detection -> backend
│   ├── linux.py            gsettings/dconf/GTK/KDE/Hyprland
│   ├── windows.py          Registry/Win32
│   └── distro_info.py      os-release based distribution detection
├── services/
│   ├── backup.py           portable backup/restore (manifest + themes)
│   └── update_checker.py   GitHub Releases check and installer download
└── ui/                     PySide6 UI package
    ├── main_window.py      MainWindow: state, shuffling, view glue
    ├── deps.py             patchable collaborator resolver
    ├── state.py            UiState snapshot + pure text builders
    ├── workers.py          background tasks + decode pools
    ├── theme/              tokens, stylesheet, icons, elevation
    ├── components/         widgets, library_list, preview, dialogs
    └── views/              header, sidebar, toast, library, auto, settings, about, statusbar
tests/                      unit/ · integration/ · ui/
packaging/                  linux/ · windows/ · flatpak/
```

</details>

---

## 📄 License & Third-Party Credits

**Code license:** **GPL-3.0-only** — see [LICENSE](LICENSE).

**Image backend:** Pillow is used for headless cursor conversion; its package metadata identifies its license as MIT-CMU (PIL Software License).

**Third-party demo artwork:** All cursor packs visible in the demo GIF and screenshots belong exclusively to their creator, **BLZ (`BLZ_部落長`)**, and are **not** included in this repository or covered by the GPL-3.0 license. Cursor Shuffle (`tx207`) has **no affiliation, partnership, or ownership** over those assets:

| Channel | Link |
|---|---|
| Pixiv (`BLZ_部落長`) | [pixiv.net/users/5180178](https://www.pixiv.net/users/5180178) |
| X / Twitter (`@BLZ_pixel`) | [x.com/BLZ_pixel](https://x.com/BLZ_pixel) |
| Ko-fi Shop | [ko-fi.com/blz_404/shop](https://ko-fi.com/blz_404/shop) |

If you are a creator and would like any preview image or credit link updated or removed, please open an issue on this repository.

<div align="center">

⭐ **Star this repo** if you find Cursor Shuffle useful.

</div>