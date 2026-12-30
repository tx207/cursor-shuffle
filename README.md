<div align="center">

# 🌀 Cursor Shuffle

### A Cross-Platform Cursor Theme Manager for Windows & Linux

**Manage your cursor collection, switch between themes, mix cursor packs, and automate theme rotation. Supports native Windows .cur / .ani imports and Linux Xcursor themes.**

[![Release](https://img.shields.io/github/v/release/tx207/cursor-shuffle?style=flat-square&color=3584e4)](https://github.com/tx207/cursor-shuffle/releases)
[![License: GPL-3.0-only](https://img.shields.io/badge/license-GPL--3.0--only-blue?style=flat-square)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows-brightgreen?style=flat-square)](https://github.com/tx207/cursor-shuffle)
[![PySide6](https://img.shields.io/badge/PySide6-Qt6-41CD52?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![UI Language](https://img.shields.io/badge/i18n-EN%20%7C%20VI-informational?style=flat-square)](https://github.com/tx207/cursor-shuffle)

[![Download Latest — Windows & Linux](https://img.shields.io/badge/⬇%20DOWNLOAD%20LATEST-Windows%20%7C%20Linux-3584e4?style=for-the-badge)](https://github.com/tx207/cursor-shuffle/releases/latest)

**[🌐 Website](https://tx207.github.io/cursor-shuffle/)** · **[⚡ Quick Start](#-quick-start)** · **[🎨 Get BLZ Packs](#-get-blz-cursor-packs-first)** · **[✨ Features](#-features)** · **[⌨️ CLI](#%EF%B8%8F-shortcuts--cli)** · **[❓ FAQ](#-faq--troubleshooting)** · **[📄 License](#-license--third-party-credits)**

![Cursor Shuffle demo: theme library, live cursor previews, and app actions](assets/show_case.gif)

*Live demo: theme library, animated cursor previews, hotspot view, and one-click actions.*

</div>

> ⚠️ **Demo only — you install the cursor packs yourself**
>
> The packs shown in the GIF above (and in the screenshots below) are **third-party examples by BLZ**. They are **not** included in Cursor Shuffle, its releases, or this repository. To see cursors like these, **download a pack yourself** from the [BLZ download links below](#-get-blz-cursor-packs-first) and **import / install it yourself** with **Import → ZIP file…** or **Folder…**. Cursor Shuffle ships with zero themes.

> 🛑 **I am not BLZ — and I do not own BLZ's cursors**
>
> Cursor Shuffle is an independent, unofficial, open-source project (**GPL-3.0-only**) developed and maintained solely by **`tx207`**. **I am not BLZ (`BLZ_部落長`)**, and this project is **not created, owned, endorsed, sponsored, or maintained by BLZ** or any other cursor creator.
>
> **No cursor packs are bundled, hosted, sold, or redistributed** in this repository or its releases. All cursor artwork visible in the demo and screenshots belongs exclusively to BLZ (see [License & Third-Party Credits](#-license--third-party-credits)). Cursor Shuffle works with any compatible Xcursor or Windows `.cur`/`.ani` pack from any source.

---

## 🎨 Get BLZ Cursor Packs First

The packs in the demo are pixel-art cursors by **部落長 _BLZ_**. Cursor Shuffle does not come with them — start here, **download a pack yourself**, then import it into the app.

<div align="center">

[![Ko-fi Shop — Download BLZ Packs](https://img.shields.io/badge/Ko--fi%20Shop-Download%20BLZ%20Packs-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/blz_404/shop)
[![X — @BLZ_pixel](https://img.shields.io/badge/X-%40BLZ__pixel-000000?style=for-the-badge&logo=x&logoColor=white)](https://x.com/BLZ_pixel)
[![Pixiv — 5180178](https://img.shields.io/badge/Pixiv-5180178-0096FA?style=for-the-badge)](https://www.pixiv.net/users/5180178)
[![VSThemes — Vivian (sample only)](https://img.shields.io/badge/VSThemes-Vivian%20%28sample%20only%29-4F46E5?style=for-the-badge)](https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html)

</div>

| Source | What it is | Link |
|---|---|---|
| **🛒 Ko-fi Shop — `blz_404`** | BLZ's shop for downloadable cursor packs | [ko-fi.com/blz_404/shop](https://ko-fi.com/blz_404/shop) |
| **📦 Pixiv — `BLZ_部落長`** | Archive of cursor sets with preview images and original download links (in post descriptions or pinned posts on X) | [pixiv.net/users/5180178](https://www.pixiv.net/users/5180178) |
| **𝕏 @BLZ_pixel** | BLZ's pixel & cursor account — pinned posts carry download links | [x.com/BLZ_pixel](https://x.com/BLZ_pixel) |
| **𝕏 Backup account** | Alternate X account for the same creator | [x.com/BLZ61486144](https://x.com/BLZ61486144) |
| **👀 VSThemes — Vivian** | **Sample / reference link only — not BLZ's profile** | [vsthemes.org — Vivian](https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html) |

> **Download links only.** This section lists pack download sources only — no support or donation links. **I am not BLZ and I do not own these packs**; get them directly from BLZ's own channels above and follow each pack's own license / attribution terms.

**Install a pack yourself — 3 steps:**

1. **Download** a BLZ pack from a source above.
2. **Import it** in Cursor Shuffle: **Import → ZIP file…** (or **Folder…** if you extracted it, or drag the ZIP / folder / `.cur` / `.ani` / `.inf` file onto the library). The format is detected automatically.
3. **Tick** the imported theme to add it to the shuffle pool — then shuffle away. ✅

---

## 📸 Screenshots

| Theme library | Automation settings |
|---|---|
| ![Cursor Shuffle theme library showing installed themes and live cursor previews](assets/screenshot-main.png) | ![Cursor Shuffle automation settings showing shuffle triggers and timing options](assets/screenshot-automation.png) |

*Linux desktop interface shown. The packs shown are user-imported BLZ examples — **not included** with Cursor Shuffle. You download and install each pack yourself (see [Get BLZ Cursor Packs First](#-get-blz-cursor-packs-first)).*

---

## 🎯 What is Cursor Shuffle?

**Cursor Shuffle is a free, open-source mouse-cursor manager and randomizer for Windows and Linux.** Instead of setting one static cursor theme and leaving it forever, it lets you **collect cursor packs, preview them live, mix cursors from different packs, and rotate them automatically** — by timer, by global mouse clicks, on a schedule, or when you go idle.

It is built for people who love custom cursors (especially pixel-art / anime cursor packs) but don't want to open system settings every time they want a change.

### Who is it for?

| If you… | Cursor Shuffle helps you… |
|---|---|
| ❤️ Love pixel-art / anime cursor packs (e.g. BLZ) | Download a pack once, import it, and keep it in a library you can shuffle through |
| 🔀 Want your cursor to change on its own | Rotate themes or individual cursor roles automatically with 5 triggers + a no-repeat Shuffle Bag |
| 🪟 Use Windows `.cur` / `.ani` packs | Import ZIPs, folders, or single files natively — no conversion needed |
| 🐧 Use Linux (X11 or Wayland) | Import Xcursor themes natively, convert Windows cursor packs, and hide the pointer while typing on supported GNOME Wayland sessions |
| 🛠️ Want control, not just randomness | Pin any of 15 cursor roles, mix roles across packs, preview at the real hotspot, and restore the OS default anytime |

### What makes it different?

- 🎲 **It shuffles, not just applies** — most cursor tools set one theme. Cursor Shuffle rotates whole themes *and* mixes individual roles (pointer from one pack, wait cursor from another) on a schedule you control.
- 👀 **Live previews everywhere** — click a cursor tile to try it in the app *and* on the whole desktop at its native hotspot; click again or press Esc to go back.
- 🔄 **Windows ↔ Linux both ways** — the same pack library idea works with native Windows `.cur`/`.ani` and Linux Xcursor, with built-in conversion.
- 🧩 **Bring your own packs** — no themes are bundled. Any compatible pack from any creator works; BLZ is featured first only because those packs appear in the demo.

---

## ✨ Features

| Feature | Summary |
|---|---|
| **Cross-platform import** | Import Xcursor themes on Linux and `.cur`/`.ani` packs (ZIP, folder, or single file) natively on Windows or using built-in conversion on Linux |
| **Mix & match across packs** | Combine roles from different installed themes — e.g., pointer from Pack A, text beam from Pack B, wait cursor from Pack C |
| **Pin any of 15 cursor roles** | Lock your preferred pointer, wait, link, or resize cursor so shuffling never overrides it |
| **Smart automatic rotation** | 5 configurable triggers + a **Shuffle Bag** that rotates without repeats |
| **System Default** | Restore the OS cursor and temporarily pause shuffle/hotkey triggers without changing the theme library |
| **Live animated previews** | Click a cursor tile to try it in the app and on the whole desktop at native hotspot; click again (or press Esc) to restore your previous cursor |
| **Folders & drag-and-drop organizing** | Drag packs *and* preview cursors into collapsible folders; alias names (`left_ptr`, `arrow`, hash files…) show as one cursor instead of flooding the preview; collapse the preview to a strip of the main cursors to give the room to pack management |
| **Portable, scriptable & bilingual** | No-admin Windows Portable ZIP, Linux AppImage, CLI with JSON `--status`, ZIP backup/restore, and English / Vietnamese UI |
| **Windows updates** | Checks GitHub Releases in the background, downloads and verifies the official installer, then installs it directly without opening a browser — the theme library is snapshotted first and restored automatically if the update removes it |
| **Linux AppImage updates** | Background check against GitHub Releases with a tray notification; the dialog downloads the new `.AppImage` with a verified checksum (or opens the release page) — Flatpak builds skip checks entirely and let Flathub update them |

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
| **Time interval** | `timer` | Rotates after the configured interval | Interval (seconds), reset on manual shuffle |
| **After *N* global mouse clicks** | `clicks` | Rotates after *N* mouse clicks outside the app; Shuffle buttons, hotkeys, tray actions and CLI requests never count | Clicks per rotation (`1–100`) |
| **Scheduled times** | `schedule` | Rotates at specific clock times | `HH:MM` list (e.g. `08:00,18:00`) |
| **Per cursor function** | `per_role` | Mixes individual roles across enabled packs | Eligible share (`10–100%`), avoid previous source |
| **When idle** | `idle` | Rotates once after *N* minutes of inactivity (on Linux: GNOME, or X11 with `xprintidle`) | Idle threshold (`1–480 min`) |

> **Linux input support:** X11 provides global clicks and system-wide pointer gestures. On GNOME 49+ Wayland, **hide cursor while typing** is available through AT-SPI plus the bundled GNOME Shell bridge; it requires accessible text widgets and the extension enabled by the AppImage launcher. Wayland still does not expose global clicks or pointer coordinates to ordinary clients, so click-trigger shuffling and shake-to-enlarge remain unavailable there. Other Wayland compositors are not supported by the typing bridge. A Flatpak running in an X11 session can use the click listener when its sandbox grants X11 socket access. Manual shuffle requests never count as mouse clicks.

### Live Previews, Backups & Localization
- **Async live previews** with animation playback, hotspot overlay, and LRU caching. Linux alias names that point at the same image/role (`left_ptr`, `arrow`, `X_cursor`, hash-named files…) are grouped into a single tile (aliases are listed in its tooltip and remapped together), and cursors can be **dragged into collapsible folders** — right-click a tile for “Move to folder” if you prefer the menu. The preview header's collapse toggle shrinks the panel to a one-row strip of the main cursors, leaving the space to the pack library.
- **Pack folders:** Drag packs in the library to reorder them or drop them onto a folder heading; create folders with the folder button above the library (or “New folder with this item” from a pack's right-click menu), collapse/expand, rename, and ungroup like a file manager. Search still finds packs inside collapsed folders. Both pack folders and per-pack cursor folders are powered by the same reusable, Qt-free engine (`cursor_engines/folder_tree.py`) and are saved in settings (and backups). The folder engine plus both pack converters (Windows ↔ Xcursor) live as importable, one-per-file engines in `cursor_engines/` (moved out of the app package, and independent of it — no engine module imports `cursor_shuffle` or Qt, so another app can run them directly without starting Cursor Shuffle) — see `cursor_engines/README.md` for import examples. Other apps can drive those engines on the running (tray-hidden) instance without opening a window — on Linux (local socket) and Windows (named pipe) alike — via `cursor-shuffle --engine '<json>'` / `cursor_engines.remote`.
- **Click-driven cursor preview:** a single click applies one application-wide override cursor (animated frames keep playing) and, on Linux (except niri and COSMIC), a temporary desktop theme so the pointer changes outside the window too. One more click, Esc, closing the window, or quitting puts the previous cursor theme back — the throwaway theme lives in `~/.local/share/icons/CursorShufflePreview-*`, never appears in the library, and is cleaned up on the next launch if a crash ever leaves it behind.
- **Portable ZIP backup & restore** storing a manifest, imported themes, and settings. *(Backups preserve each OS's stored format and do not convert between Windows and Linux.)*
- **Bilingual UI:** Full English (`en`) and Vietnamese (`vi`) translations.
- **Settings apply as you change them:** there is no save button. Shortcuts are set by pressing them, and **Default settings** in the header of the Automation and Settings tabs puts that tab back to its defaults.
- **Dark / Light / Cute / Retro appearance:** Switch between the dark, light, Cute & Playful and Retro Vintage interfaces with the icon group on the left of the header. Cute & Playful is a soft, playful look — raspberry pink (`#b04f78`), lavender and mint pastels on a warm blush ground (`#fff7fb`) with near-white cards, 18px card radii and a raspberry focus border, plus emulated elevation: animated card/button shadows, a 2px hover lift (active press scales primary buttons to 98%) and an offset focus ring. Retro Vintage is sepia (`#8b4513`) on cream paper (`#f5e6d3`) with 2px brown borders, 4px radii, serif headings and no motion at all — nothing lifts, scales or transitions quickly. Choose **System default** to follow the OS colour scheme; the choice is saved with your settings and included in backups.

---

## ⚡ Quick Start

**In 3 steps:** ① Download the app → ② [Download a cursor pack yourself](#-get-blz-cursor-packs-first) → ③ **Import** it in the app.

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

Cursor Shuffle does **not** include any cursor themes. **You download and install each pack yourself** — bring your own compatible packs from any creator, open-source repo, gallery, or custom design:

- **Windows cursor packs (`.cur` / `.ani`):** ZIP archive, extracted folder (with or without an `.inf` file), or a single `.cur`/`.ani`/`.inf` file dragged onto the library.
- **Linux Xcursor themes:** Standard theme archive or folder containing `index.theme` + `cursors/`. *(You can also place them in your icons directory manually and press **Refresh**.)*

**To import a pack:**
1. Download any compatible Xcursor or `.cur`/`.ani` cursor pack.
2. Open Cursor Shuffle and select **Import** → **ZIP file…** or **Folder…**. The cursor format is detected automatically.
   - **Windows:** imports `.cur`/`.ani` natively.
   - **Linux:** imports Xcursor natively; converts `.cur`/`.ani` with the built-in converter.

For headless conversion after installing the Python dependencies:

```bash
python -m cursor_engines.wincursor Arrow.cur ./left_ptr
python -m cursor_engines.wincursor pack.zip ~/.local/share/icons --scale 1.5 --shadow
```

For a single cursor, the destination is an Xcursor file. For a ZIP, folder or
`.inf` file, the destination is the parent directory for the new theme.
The converter rejects unsafe archives and limits extracted data and image sizes.
On Linux it writes canonical Xcursor files (for example `left_ptr`, `watch`,
`xterm`, and `hand2`) and relative compatibility symlinks, including Cursor
Shuffle's internal role names. Missing roles point to a converted fallback.
The role and alias definitions live in `cursor_engines/windows_pack.py`.

*(The app also includes a guide under **Import → Download BLZ cursor packs…** pointing to the third-party creator whose packs appear in the screenshots; please follow each creator's own license and attribution terms.)*

---

## 💻 Platform Compatibility

| Capability | Linux | Windows |
|---|---|---|
| **Desktop integration** | See [Linux desktops](#linux-desktops) | Registry (`HKCU\Control Panel\Cursors`) + Win32 integration |
| **Display server / input** | X11: global clicks + system-wide gestures; GNOME 49+ Wayland: typing-hide only (AT-SPI + Shell extension); other Wayland: unavailable | Global mouse clicks + system-wide gestures through Win32 |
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
| Set active triggers | `cursor-shuffle --set-triggers timer,clicks` *(IDs: `timer`, `clicks`, `schedule`, `per_role`, `idle`)* |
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

**What is Cursor Shuffle, and is it free?**
Cursor Shuffle is a free, open-source (**GPL-3.0-only**) mouse-cursor manager and randomizer for Windows and Linux. The app itself is free — cursor packs are separate, and their availability and terms are set by each pack's creator.

**Is Cursor Shuffle an official BLZ app? Are you BLZ?**
No — and no, I am not BLZ. Cursor Shuffle is an independent, unofficial open-source project (**GPL-3.0-only**) created by **`tx207`**. I do not own BLZ's artwork or packs, I do not sell or redistribute any BLZ packs, and all rights to the example cursors visible in screenshots remain solely with BLZ. BLZ packs are linked only as download sources so you can get them from BLZ directly and install them yourself.

**Where do I get the cursor packs shown in the demo?**
From BLZ directly — see [🎨 Get BLZ Cursor Packs First](#-get-blz-cursor-packs-first) (Ko-fi Shop, Pixiv, X). Then import the pack yourself with **Import → ZIP file…** or **Folder…**. The VSThemes Vivian link there is a sample only, not a full download.

**Does Cursor Shuffle bundle any cursor themes?**
No. The app ships with zero themes. Import any compatible Xcursor or Windows `.cur`/`.ani` pack via **Import** — you download and install each pack yourself.

**Can I use packs from creators other than BLZ?**
Yes. Cursor Shuffle works with any compatible Xcursor or `.cur`/`.ani` pack from any source. BLZ is featured first only because those packs appear in the demo.

**Can I use Windows `.cur`/`.ani` cursors on Linux?**
Yes. Import the ZIP, folder, or individual files; Cursor Shuffle converts them to Xcursor with the built-in converter without external conversion tools.

**Does it require admin rights on Windows?**
No. Use `Cursor_Shuffle_Portable_<version>_x64.zip` or the per-user installer (`%LOCALAPPDATA%\Cursor Shuffle`).

**How do I uninstall and get the OS default cursor back?**
On Windows the installer asks first and restores the Windows Default cursor scheme automatically as part of uninstalling (silent `/S` uninstalls do the same, without asking); choose *No* only if you want to keep the current custom cursor. The uninstaller can also be launched any time from the **Uninstall Cursor Shuffle** button on the About page (installer installs only). Saved settings and imported themes are kept by the Windows uninstaller, so a reinstall picks up where you left off: the uninstaller removes only the program files, never a `themes` folder it finds in the install directory. On Linux the **Uninstall** button on the About page (AppImage and source builds) removes only the launcher files the app created — the `.desktop` entry, its icon and the autostart entry — plus settings and cache if you tick the option; it never deletes the `.AppImage` itself, and Flatpak installs are removed with `flatpak uninstall` instead. On Windows Portable there is no uninstaller, so click **System Default** — or run `cursor-shuffle --default` once — *before* deleting the app files, otherwise the last applied theme stays active; settings/themes live in `%APPDATA%\cursor-shuffle` / `~/.config/cursor-shuffle` and can be deleted manually for a factory reset.

**Can I restore a backup ZIP across Windows and Linux?**
No. Backups preserve each OS's stored format and do not convert between `.cur`/`.ani` and Xcursor. To reuse a Windows pack on Linux, import the original `.cur`/`.ani` pack directly.

**Does "After *N* global mouse clicks" work on Wayland?**
Not with the standard desktop-session APIs. Wayland isolates clients from one another's input, and XWayland only provides an X11 view of input; it is not a global-input substitute for native Wayland applications. The trigger is therefore disabled rather than counting manual shuffle requests or incomplete click streams. A Flatpak in an X11 session can use click detection when the X11 socket is accessible. On Windows and X11, mouse clicks outside the app count; Shuffle buttons, hotkeys, tray actions and CLI commands never do.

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
│   ├── cursor_customization.py  theme remapping + per-role mixed themes
│   └── gnome_cursor_theme.py    cursors_scalable generator for GNOME Shell
cursor_engines/              importable engines (used by the app itself)
├── folder_tree.py          folder/collapse/move engine (Qt-free)
├── windows_pack.py         Windows pack import + install.inf + role mapping
├── wincursor/              CUR/ANI decode + Xcursor encode
└── (windows_to_xcursor, xcursor_to_windows, service, remote)
├── platforms/
│   ├── factory.py          runtime OS detection -> backend
│   ├── linux.py            gsettings/dconf/GTK/KDE/Hyprland
│   ├── windows.py          Registry/Win32
│   └── distro_info.py      os-release based distribution detection
├── services/
│   ├── backup.py           portable backup/restore (manifest + themes)
│   └── update_checker.py   GitHub Releases check, installer/AppImage download
└── ui/                     PySide6 UI package
    ├── main_window.py      MainWindow: state, shuffling, view glue
    ├── deps.py             patchable collaborator resolver
    ├── state.py            UiState snapshot + pure text builders
    ├── workers.py          background tasks + decode pools
    ├── theme/              tokens, stylesheet, icons, elevation
    ├── components/         widgets, library_list, preview, dialogs
    ├── shop/               Shop tab — Steam build only (see docs/shop.md)
    └── views/              header, sidebar, toast, library, auto, settings, about, statusbar
tests/                      unit/ · integration/ · ui/
packaging/                  linux/ · windows/ · flatpak/
docs/                       shop.md — Shop tab design, bridge contract, security
```

</details>

**Shop tab (Steam build only).** The paid Steam build adds an in-app Shop page:
two Chrome-style `QWebEngineView` tabs in a `QStackedWidget` — the shop itself,
plus one reusable, isolated tab for external download pages. The public GitHub
build ships neither the shop code nor Steamworks; its Shop entry shows the
author's `@BLZ_pixel` credits and a link to the Steam page instead. Design,
`ShopBridge` contract, security boundary, limits and packaging notes:
[docs/shop.md](docs/shop.md).

---

## 📄 License & Third-Party Credits

**Code license:** **GPL-3.0-only** — see [LICENSE](LICENSE).

**Image backend:** Pillow is used for headless cursor conversion; its package metadata identifies its license as MIT-CMU (PIL Software License).

**Third-party demo artwork — not mine, not BLZ's project:** All cursor packs visible in the demo GIF and screenshots belong exclusively to their creator, **BLZ (`BLZ_部落長`)**, and are **not** included in this repository or covered by the GPL-3.0 license. **I, `tx207`, am not BLZ, do not own these assets, and have no affiliation, partnership, or ownership** over them. The links below are **pack download sources only** (no support/donation links) — download packs directly from BLZ and install them yourself:

| Source | Link |
|---|---|
| Ko-fi Shop (`blz_404`) — download packs | [ko-fi.com/blz_404/shop](https://ko-fi.com/blz_404/shop) |
| Pixiv (`BLZ_部落長`) — archive + download links | [pixiv.net/users/5180178](https://www.pixiv.net/users/5180178) |
| X / Twitter (`@BLZ_pixel`) — download links | [x.com/BLZ_pixel](https://x.com/BLZ_pixel) |
| X backup account | [x.com/BLZ61486144](https://x.com/BLZ61486144) |
| VSThemes — Vivian (**sample only, third-party, not a full download**) | [vsthemes.org — Vivian](https://vsthemes.org/en/cursors/anime/72070-vivian-zzz.html) |

If you are a creator and would like any preview image or credit link updated or removed, please open an issue on this repository.

<div align="center">

⭐ **Star this repo** if you find Cursor Shuffle useful.

</div>
