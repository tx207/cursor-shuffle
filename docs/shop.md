# The Shop tab (Steam build)

The Shop tab is a small, deliberately constrained browser embedded in Cursor
Shuffle. It ships **in the Steam build only**. The public GitHub build contains
neither the shop code nor Steamworks; its Shop entry renders the author's
credits (`@BLZ_pixel`) and a link to the Steam page instead.

This file is the single source of truth for the Shop tab's design. The README
and `AGENTS.md` only link here.

---

## 1. Two asymmetric tab roles, four tabs at most

`ShopWindow` (`cursor_shuffle/ui/shop/window.py`) draws a Chrome-style `QTabBar`,
a control bar, and a `QStackedWidget` holding **at most four** `QWebEngineView`s.

```text
┌──────────────────────────────────────────────────────────────┐
│ [ 🛒 Shop ] [ ⬇ page-a × ] [ ⬇ page-b × ]      QTabBar       │
├──────────────────────────────────────────────────────────────┤
│ [🏠 Shop home]  https://cursor-shuffle-api…      control bar │
│ ⚠ notice line (only when a load/tab request is refused)     │
├──────────────────────────────────────────────────────────────┤
│                     QStackedWidget                           │
│   ┌────────────────────────┐  ┌───────────────────────────┐  │
│   │ Shop (pinned)          │  │ External page             │  │
│   │ QWebEngineView         │  │ [‹][›][⟳] url … ▓▓ [Cancel]│ │
│   │ named profile          │  │ QWebEngineView            │  │
│   │ QWebChannel+ShopBridge │  │ off-the-record profile    │  │
│   └────────────────────────┘  │ NO bridge, NO channel     │  │
│                               └───────────────────────────┘  │
└──────────────────────────────────────────────────────────────┘
```

| | Pinned shop tab (`role="shop"`) | Download tabs (`role="download"`, up to 3) |
|---|---|---|
| Lifetime | pinned: no close button, and every close path (tab bar, toolbar, `Ctrl+W`) refuses it | created on demand for user-clicked links / gesture-backed `window.open` / bridge downloads, closable |
| Profile | named, persistent, 200 MB disk cache | one off-the-record profile **per tab**, dropped on close |
| `QWebChannel` / `ShopBridge` | **yes — the only tab that has it** | **no** (and bridge calls attributed to a non-shop role are refused as `not_shop_tab`) |
| May open new tabs | **yes** — the only tab that may; a clicked allowlisted link (incl. `target="_blank"`/`window.open` with a gesture) opens one | **never** — in-scope links load in place, shop-origin links focus the pinned tab, the rest are blocked with a notice |
| May navigate to | the shop origin only (script/redirect-driven jumps elsewhere are blocked) | its own scope only: the `initial_host` it was opened to (with `DOWNLOAD_PATH_RULES`), CDN hosts, or the exact shop host when scoped to it |
| Downloads | refused | allowed, through `DownloadManager` (Layer 4) |

**Links never leave the app for the system browser.** A user-clicked valid
link opens a new in-app tab and switches to it. `MAX_TABS = 4` (the pinned tab
plus three download tabs) is enforced in `ShopTabBar.add_tab()`,
`ShopWindow.open_new_tab()`/`open_download_page()` and the navigation policy;
at the cap a further request is refused with a short notice ("Maximum of 4
tabs reached…") — no fifth tab, no popup, no crash. `tests/ui/test_shop_window.py`
opens and closes download tabs fifty times to prove the lifecycle is stable.

**Popup requests without a user gesture are dropped silently** on both roles
(`isUserInitiated() == False`): no tab, no navigation change, no notice. The
fallback `createWindow()` interim page (old Qt without `newWindowRequested`)
is routed by the same policy and `deleteLater()`d immediately — never mounted
on the tab bar.

**The control bar** carries the **Shop home** button — one click focuses the
pinned tab and reloads `https://cursor-shuffle-api.tx207xa.workers.dev/` there,
never creating a duplicate — plus a read-only label showing the **real origin**
of the active tab, so a look-alike page cannot pass itself off as the shop.

**Each external tab's toolbar** carries Back, Forward, Reload, the current URL
(read-only, query string stripped), a progress bar, **Cancel download**, and
**Close tab**. Closing a tab while a download is running asks for confirmation
first and then cancels the downloads.

**Qt object lifetime.** View and page are always destroyed *before* the profile
they used, and connections are dropped first. `about:blank` is loaded before
teardown. Getting this order wrong is the classic source of QtWebEngine
use-after-free crashes on Windows; `tests/ui/test_shop_window.py` asserts the
order explicitly.

**Offline / error / Steam-off.** A failed load, a crashed render process, or an
unsuccessful authentication replaces the web view with a native screen carrying
a Retry button. With Steam not running, that intro page is all the user sees.

---

## 2. `ShopBridge` — the Tab 1 ↔ Python contract

`ShopBridge` (`bridge.py`) is the only channel between the shop page and the
app. Rules it enforces:

* JSON data only. **No file paths and no commands are accepted from JavaScript.**
* Every parameter is type-checked, length-checked and, for URLs, required to be
  `https://` — and the page currently loaded in Tab 1 must still be the shop
  origin, or every slot answers `not_allowed`.
* **A bad parameter never raises.** Every slot returns `{"ok": false, "error": …}`.
  An exception thrown out of a Qt slot invoked from `QWebChannel` is invisible to
  the page and can tear the channel down, so "never raises" is part of the
  contract and is asserted for every slot.
* No slot blocks the UI thread; `requestAuth` and `downloadPack` hand work to a
  worker and report back through a signal.

`qwebchannel.js` and the bootstrap are injected with `QWebEngineScript`
(`DocumentCreation`, `MainWorld`), so an `https` page never has to load a
`qrc://` URL.

### Slots (JavaScript → Python)

| Slot | Parameters | Returns |
|---|---|---|
| `getAppState()` / `getClientState()` | none | `{apiVersion, appVersion, platform, auth, installed, activePackId, downloads}` |
| `requestAuth()` | none | `{ok}`; the outcome arrives via `authChanged` |
| `openDownloadPage(packId, url)` | string, string | `{ok, error}` |
| `openDownloadTab(url, title)` | string, string | `{ok, error}` |
| `openExternal(url)` / `openExternalUrl(url)` | string | `{ok, error}` |
| `downloadPack(itemId)` | string | `{ok, error}` (async) |
| `applyPack(packId)` | string | `{ok, error}` |
| `addToShuffleBag(packId)` | string | `{ok, error}` |
| `cancelDownload(downloadId)` | string | `{ok}` |

Error codes are stable identifiers, never free text: `bad_param`, `bad_url`,
`bad_pack_id`, `not_allowed`, `not_installed`, `no_download_tab`, `unavailable`,
`busy`, `network_error`, `unauthorized`, `server_error`.

### Signals (Python → JavaScript)

| Signal | Payload |
|---|---|
| `authChanged` (+ `stateChanged`) | `{status, session, error}` |
| `installedChanged` (+ `installedPacksChanged`) | `{installed, activePackId}` |
| `downloadChanged` (+ `downloadProgress`) | `{downloadId, packId, state, received, total, error}` |

`auth.status` ∈ `signed_out`, `pending`, `ok`, `failed`.
`download.state` ∈ `downloading`, `checking`, `importing`, `done`, `cancelled`, `failed`.

The Vietnamese build spec and the English task description name these slightly
differently; both sets exist, with the English-contract names as thin aliases
(see the table in `bridge.py`), so either page contract works.

The page fetches, filters and sorts its own catalog — Python does not reimplement
any of that.

### Steam authentication

1. Steamworks `GetAuthTicketForWebApi("cursorshuffle-shop")`, then wait for
   `GetTicketForWebApiResponse_t`.
2. Python POSTs the ticket (hex) to `POST {SHOP_API_BASE}{AUTH_STEAM_PATH}` over
   HTTPS.
3. The server verifies it with `AuthenticateUserTicket` for the same identity and
   checks app ownership, then returns a short-lived token.
4. The app releases the ticket with `CancelAuthTicket`. **The token is held in
   memory only** and reaches Tab 1 through `authChanged.session`.
5. When it expires the page calls `requestAuth()` again.

The Steam Publisher Web API key exists **only on the server**. Nothing in the
client asserts "owns the app": that check can be patched out of any client, so
the server enforces it when serving the catalog.

`steam_auth._steamworks_get_ticket()` is the **single Steam SDK hook point**.
Until a binding is wired in, it reports `steam_unavailable` rather than pretending
to be signed in. `FakeAuthProvider` is the stub used for milestones M1–M4 and by
the test suite; it never fabricates a session.

---

## 3. Security boundary

| Rule | Where |
|---|---|
| One default-deny validator for every main-frame navigation (click, redirect, JS): `https://` on an allowlisted domain only; `http`, `file`, `data`, `javascript`, `mailto`, custom schemes, userinfo spoofs, suffix fakes, raw/private IPs, URL shorteners (incl. money/survey shorteners), non-ASCII homograph hosts, brand-stuffed and typosquat domains, and threat-snapshot hosts are refused with a reason | `security.validate_navigation_url` + `config.DOWNLOAD_HOST_ALLOWLIST`/`SHOP_ORIGIN_DOMAINS` |
| The pinned shop tab navigates only within the shop origin (exact origin match — no prefix tricks, no `user@host` spoofs); a user-clicked allowlisted link opens a new download tab instead of navigating the shop tab away, and JS/redirect-driven jumps off-origin are blocked | `security.is_shop_origin_url`, `pages.NavigationPolicy.decide_shop` |
| **Layer 1 — download-tab context scope:** a download tab may only navigate within its `initial_host` (subject to `DOWNLOAD_PATH_RULES`), on `DOWNLOAD_CDN_ALLOWLIST` hosts, or on the exact shop host when scoped to it; a shop-origin link from elsewhere focuses the pinned tab; a third domain is refused as *outside this page's download scope* | `security.validate_download_context_url`, `pages.NavigationPolicy.decide_external` |
| **Layer 2 — request interceptor:** `Ping` beacons always blocked; third-party `SubFrame`s confined to the allowlists; ad/tracker-domain scripts, plain `http`, userinfo, IP/private/shortener hosts blocked, while ordinary third-party `https` assets (CDN CSS/JS/fonts/images) load; main frames defer to the navigation policy. Matching is an offline suffix-set walk on dot boundaries — no history ever leaves the machine | `profiles.build_interceptor`, `security.evaluate_request_filter` |
| **Layer 2 — redirect chains & open redirects:** every hop (301/302/307/308, meta refresh) re-runs the tab's full policy and is cut at the first off-scope intermediary; cross-origin hops are budgeted; `?url=`/`?redirect=`/`?goto=`/… parameters (double-decode aware) pointing off-allowlist are refused before navigation | `pages.RedirectTracker.check`, `security.find_open_redirect_target` |
| **Layer 3 — cosmetic DOM filter (download tabs only):** an `ApplicationWorld` script strips off-scope `<meta refresh>`, removes blocked-ad iframes, hides transparent fullscreen click-hijack overlays and neutralises `beforeunload` scare dialogs. UX only — the security decisions stay in Python | `profiles.build_download_filter_script` / `install_download_filter` |
| **Layer 3 — phishing heuristics:** brand-stuffed subdomains (`github.com.download-free.xyz`), one-edit typosquats (`githuub.com`), and an optional **offline** threat-domain snapshot (`config.THREAT_SNAPSHOT_PATH`, URLHaus/Hagezi-style text; never fetched) | `security.brand_impersonation_reason`, `security.set_threat_snapshot` |
| New windows need a user gesture, and only the shop tab may spawn tabs: gesture-backed `target=_blank`/`window.open` from the shop tab opens a download tab; from a download tab it loads in place or focuses home; anything without a gesture is dropped silently — never the system browser. The `createWindow` interim page is `deleteLater()`d immediately | `pages.NavigationPolicy.decide_*_new_window` (`isUserInitiated`), `_BasePage._dispatch`, `JavascriptCanOpenWindows=False` |
| Dev plaintext `http://127.0.0.1` needs an explicit `CURSOR_SHUFFLE_SHOP_DEV=1` | `config.dev_mode` |
| Every permission request (camera, mic, location, notifications, clipboard, screen capture, pointer lock, forced fullscreen, filesystem) is denied | `_BasePage` permission-denied handlers, `profiles.configure_settings` |
| A TLS certificate error aborts the load — no bypass | `_BasePage.certificateError` |
| Local content cannot reach remote URLs; JS cannot open windows or read the clipboard | `profiles.configure_settings` |
| Download tabs have no `QWebChannel`, so `window.qt` / `window.shopBridge` are undefined there; bridge navigation slots additionally refuse any non-shop tab role as `not_shop_tab` | `profiles.install_bridge_channel` (pinned tab only), `bridge.ShopBridge._is_shop_tab_caller` |
| The pinned tab and each download tab use separate profiles, so cookies never cross tabs or to the system browser | `profiles.create_shop_profile` / `create_external_profile` |
| **Layer 4 — download whitelist + confirmation:** only whitelisted suffixes (`.zip .rar .7z .tar .gz .tgz .cur .ani .cspack .theme .inf .png`) may start, dangerous suffixes anywhere in the name (`pack.zip.exe`) refuse it, the source host must be in the tab's scope, a fresh user gesture is required, and a confirmation dialog (name, type, size, real source host; **Cancel is the default button**) must be accepted before `accept()` — no dialog wired means decline | `security.classify_download_filename`, `downloads.DownloadManager.register`, `ShopWindow._confirm_download` |
| No `--no-sandbox`, no remote-debugging port | asserted in `tests/ui/test_shop_packaging.py` |
| No token, ticket or query string is ever logged | `security.redact_url_for_log` |

**A downloaded file is untrusted data and is never executed.** The pipeline is:

1. `downloadRequested` on a **download tab's profile only**; validated
   `https://` from a download-source host accepted, `blob:` only when its
   page and inner URL are themselves validated — then the Layer-4 gate
   (whitelist, scope, gesture, confirmation) decides before anything is
   written.
2. The file name is sanitised (no `..`, no absolute paths, no reserved device
   names) and written to the app's own staging directory with a `.part` suffix.
3. Allowed: `.zip`, `.cur`, `.ani`, `.cspack`. Anything else is never imported.
   `.rar`/`.7z` are reported and the user is offered *Save to Downloads*;
   executables are deleted outright.
4. Content is checked by **magic bytes**, never by extension — `payload.exe`
   renamed to `arrow.cur` is refused and deleted.
5. Unpacking is bounded: `..`, absolute paths, drive letters, UNC paths, NTFS
   streams, symlinks and Windows reserved names are all dropped, and both the
   file count and the decompressed byte count are capped (zip-bomb protection).
6. Only cursor files survive; everything else is deleted. `.inf` files are read
   **as text** to recover the role mapping — never executed, never installed.
7. The pack is built in a staging directory and then renamed into the library,
   so the library never holds a half-written pack.
8. Nothing is applied automatically. The user is asked *Apply* / *Add to Shuffle
   Bag* / *Not now*, and "Not now" leaves the current cursor untouched.

### Limits (`config.py`)

| Limit | Value |
|---|---|
| Downloaded file | 100 MB |
| Total after unpacking | 300 MB |
| Files in an archive | 500 |
| Concurrent downloads | 2 |
| Tab 1 disk cache | 200 MB |
| Download-gesture freshness | 10 s (`DOWNLOAD_GESTURE_GRACE_SECONDS`) |
| Downloadable suffixes | `.zip .rar .7z .tar .gz .tgz .cur .ani .cspack .theme .inf .png` |

`.cspack` is imported only through csengine's checked reader; when the engine in
use cannot read it, the pack is reported as unsupported.

---

## 4. Packaging

| | GitHub build | Steam build |
|---|---|---|
| Spec (Windows) | `packaging/windows/cursor-shuffle-win.spec` | `packaging/windows/cursor-shuffle-steam.spec` |
| Spec (Linux) | `packaging/linux/cursor-shuffle.spec` | `packaging/linux/cursor-shuffle-steam.spec` |
| `cursor_shuffle.ui.shop` | **excluded** | included |
| Steamworks | **excluded** | included |
| `PySide6.QtWebEngine*` | **excluded** | included |
| What the Shop entry shows | `@BLZ_pixel` credits + Steam link | the shop |

The split is enforced at packaging time, but it also degrades gracefully at
runtime: `MainWindow._build_shop_page()` wraps the import in `try/except`, so a
build without the shop package — or without QtWebEngine — shows the credits
screen instead of failing to start. That fallback is covered by
`tests/ui/test_shop_integration.py::BuildSplitTests`.

**Runtime requirement.** `PySide6-Essentials`, which this project depends on,
does **not** include `PySide6.QtWebEngineWidgets`. The Steam build must install
the full `PySide6` wheel (or `PySide6-WebEngine`) and bundle the libraries
Chromium loads at runtime — on Linux that includes NSS, GBM and the Wayland
client libraries. The extra dependency is deliberately **not** added to
`requirements.txt`/`pyproject.toml`, because the GitHub build must stay slim;
`tests/ui/test_shop_packaging.py` asserts that, so adding it is a conscious
decision rather than an accident. Expect the Steam artefact to grow by roughly
the size of a Chromium runtime (order of 100 MB) compared with the GitHub build.

**Flatpak/AppImage.** The published Flatpak manifest is the offline GitHub build
and therefore has no `--share=network` and no WebEngine. A Steam Flatpak would
need `--share=network` plus the NSS/GBM libraries; it is not currently defined.

**Chromium updates.** QtWebEngine tracks Chromium, so each release should ship a
current PySide6 to pick up security fixes.

---

## 5. Configuration and manual setup

Everything configurable lives in `cursor_shuffle/ui/shop/config.py`.

| Constant | Meaning |
|---|---|
| `SHOP_BASE_URL` | **The one value to set by hand** before shipping a Steam build |
| `SHOP_API_BASE` | API base; defaults to `SHOP_BASE_URL` |
| `AUTH_STEAM_PATH` | `/auth/steam` — set to `/api/auth/steam` if that is what the server exposes |
| `DOWNLOAD_PATH` | `/api/download` |
| `STEAM_TICKET_IDENTITY` | `cursorshuffle-shop`, passed to `GetAuthTicketForWebApi` |
| `STEAM_STORE_URL` | Steam store link shown by the GitHub build (in `core/links.py`) |
| `MAX_*` | the limits table above |

Environment overrides, so nothing has to be recompiled:

| Variable | Effect |
|---|---|
| `CURSOR_SHUFFLE_SHOP_URL` | overrides `SHOP_BASE_URL` |
| `CURSOR_SHUFFLE_SHOP_API` | overrides `SHOP_API_BASE` |
| `CURSOR_SHUFFLE_SHOP_DEV=1` | allows `http://127.0.0.1` / `localhost` (dev only) |
| `CURSOR_SHUFFLE_SHOP=0` | disables the Shop tab at runtime |

**Steam SDK hook point.** `steam_auth._steamworks_get_ticket()` and
`_steamworks_cancel_ticket()` are the only two functions that touch Steamworks.
Wiring the real SDK in there completes milestone M5's "real ticket" requirement;
everything around them is already tested with injected fakes.

**Manual test pass.** Automated coverage runs headless with mocked WebEngine. The
real engine still needs a manual pass on Windows, Linux X11 and Wayland; see
`tests/integration/test_shop_webengine_live.py`, which runs the same assertions
against a real `QWebEngineView` when QtWebEngine is importable.

---

## 6. Not in scope

Server-side work (Cloudflare Worker, KV/R2/D1, Steamworks server side), payment,
user-pack review, the cursor editor and the overlay engine are all outside this
client-side implementation.

---

## 7. Attribution

The author's links — `https://x.com/BLZ_pixel` and `https://ko-fi.com/blz_404` —
are defined once in `cursor_shuffle/core/links.py` and are shown by every build,
including the GitHub build's Shop fallback. They must not be removed.
