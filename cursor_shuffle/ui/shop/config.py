"""Single source of truth for Shop tab configuration.

Every URL, endpoint path and safety limit the Shop tab uses is declared here
exactly once.  Nothing else in :mod:`cursor_shuffle.ui.shop` hard-codes a host,
a path or a threshold.

Manual configuration
--------------------
``SHOP_BASE_URL``
    The only value that must be set before a Steam build ships.  It can be
    overridden without touching code with the ``CURSOR_SHUFFLE_SHOP_URL``
    environment variable (useful for pointing a build at a staging server).

``SHOP_API_BASE``
    Base URL for the shop API.  Defaults to :data:`SHOP_BASE_URL`; override
    with ``CURSOR_SHUFFLE_SHOP_API`` when the API lives on another host.

Both must be ``https://``.  Plain ``http://`` is only accepted for
``127.0.0.1``/``localhost`` and only when :func:`dev_mode` is true.

Release split
-------------
The Shop tab ships in the Steam build only.  The public GitHub build contains
no shop code and no Steamworks integration (see ``packaging/``).  The split is
enforced at packaging time, but :func:`shop_build_enabled` lets the app decide
at runtime whether to even try, so a stripped build degrades to the credits
page instead of raising.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from ...core.randomizer import CONFIG_DIR

# --- Public attribution, never removed -------------------------------------
# Defined once in core/links.py and re-exported here.  They live outside the
# shop package because the GitHub build's Shop tab must still show the
# author's credits even when this package is not shipped at all.
from ...core.links import (  # noqa: F401 - re-exported
    BLZ_KOFI_SHOP_URL as BLZ_KOFI_SHOP,
    BLZ_KOFI_URL,
    BLZ_X_URL,
    STEAM_STORE_URL,
)

# --- Shop endpoints --------------------------------------------------------
#: The one value to configure by hand before shipping a Steam build.
SHOP_BASE_URL = "https://cursor-shuffle-api.tx207xa.workers.dev"

#: Where the JSON API lives.  Same origin as the shop by default.
SHOP_API_BASE = SHOP_BASE_URL

#: ``POST {SHOP_API_BASE}{AUTH_STEAM_PATH}`` exchanges a Steam auth ticket for a
#: short-lived session token.  The Vietnamese build spec writes ``/auth/steam``;
#: the English task description writes ``/api/auth/steam``.  Set this to match
#: whichever the deployed server exposes.
AUTH_STEAM_PATH = "/auth/steam"

#: ``GET {SHOP_API_BASE}{DOWNLOAD_PATH}?id=<packId>`` resolves a pack id to a
#: download URL.  Only ever called off the UI thread, with the session token.
DOWNLOAD_PATH = "/api/download"

#: Identity string passed to Steamworks ``GetAuthTicketForWebApi``.
STEAM_TICKET_IDENTITY = "cursorshuffle-shop"

#: Version of the JS <-> Python contract implemented by :class:`ShopBridge`.
BRIDGE_API_VERSION = 1

# --- Domain policy ---------------------------------------------------------
#: The shop's own origin host(s).  Links to these navigate *inside* the pinned
#: shop tab (or, from a download tab, focus it back).  Exact published shop
#: host only — never a loose ``*.workers.dev``-style wildcard.
SHOP_ORIGIN_DOMAINS = (
    "cursor-shuffle-api.tx207xa.workers.dev",
)

#: Hosts the shop tab may open a **download tab** to (user-clicked link,
#: gesture-backed ``window.open`` or a bridge download request), matched on a
#: dot boundary (exact host or a true subdomain).  Default-deny: anything not
#: listed here is refused before it can load.  Only hosts verified for the
#: Shop's download flow belong here — currently the shop's own host (pack
#: pages and files are served from it and its subdomains).  Add a host only
#: when the shop genuinely downloads from it, e.g.::
#:
#:     DOWNLOAD_HOST_ALLOWLIST = (..., "github.com")
#:     DOWNLOAD_PATH_RULES = {"github.com": ("/releases/",)}
DOWNLOAD_HOST_ALLOWLIST = (
    "cursor-shuffle-api.tx207xa.workers.dev",
)

#: Per-host path rules for download contexts: ``host -> allowed path prefixes``.
#: A download tab scoped to a host with a rule may only navigate to matching
#: paths (so a ``github.com`` download tab could fetch ``/releases/…`` but
#: never ``/login`` or a profile page).  Hosts without an entry have no path
#: restriction.  Empty today because the only verified download host is the
#: shop's own — fill in when enabling third-party download hosts.
DOWNLOAD_PATH_RULES: dict[str, tuple[str, ...]] = {}

#: Hosts that serve download *files* directly (the redirect target of a
#: download page).  A download tab may navigate to these even when they differ
#: from its initial host, and downloads may start from them.  Empty today:
#: no third-party file host is configured for the Shop.  When enabling e.g.
#: GitHub releases this is where ``objects.githubusercontent.com`` and
#: ``release-assets.githubusercontent.com`` would go.
DOWNLOAD_CDN_ALLOWLIST: tuple[str, ...] = ()

#: Backward-compatible alias: the effective main-frame allowlist used to be
#: called ``ALLOWED_DOMAINS``.  New code should use ``SHOP_ORIGIN_DOMAINS`` /
#: ``DOWNLOAD_HOST_ALLOWLIST``; this alias keeps older imports working.
ALLOWED_DOMAINS = DOWNLOAD_HOST_ALLOWLIST

#: Hosts the shop page itself may pull sub-resources (image/CSS/JS/font/CDN)
#: from without question.  Sub-resources from *other* ``https`` hosts are still
#: allowed unless they are an ad/tracker domain, a raw IP or a link shortener
#: (see :func:`cursor_shuffle.ui.shop.security.evaluate_subresource`) — blocking
#: every third-party CDN outright would break the shop's own rendering, so the
#: strict allowlist applies to main-frame navigation, not to assets.
ALLOWED_SUBRESOURCE_DOMAINS = ALLOWED_DOMAINS

#: Advertising / tracking / popunder hosts blocked at the request-interceptor
#: layer for every resource type.  Matched on a dot boundary, so
#: ``ads.doubleclick.net`` is caught by ``doubleclick.net`` but
#: ``notdoubleclick.net`` is not.
BLOCKED_AD_DOMAINS = (
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "google-analytics.com",
    "googletagmanager.com",
    "amazon-adsystem.com",
    "adsrvr.org",
    "adnxs.com",
    "criteo.com",
    "pubmatic.com",
    "rubiconproject.com",
    "openx.net",
    "outbrain.com",
    "taboola.com",
    "smartadserver.com",
    "sovrn.com",
    "sharethrough.com",
    "inmobi.com",
    "chartbeat.com",
    "hotjar.com",
    "mixpanel.com",
    "segment.io",
    "amplitude.com",
    "fullstory.com",
    "quantserve.com",
    "scorecardresearch.com",
    "ads.twitter.com",
    "static.ads-twitter.com",
    "connect.facebook.net",
    "ads.yahoo.com",
    "adservice.google.com",
    "pagead2.googlesyndication.com",
)

#: URL shorteners hide the real destination, so they are refused as navigation
#: targets (and as sub-frame sources) even though they are ``https``.  The
#: second group is the "earn money per click" / survey-wall shorteners that
#: download sites love to route through: the destination is deliberately
#: opaque and the landing page is mostly ads.
URL_SHORTENER_DOMAINS = (
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "goo.gl",
    "is.gd",
    "rb.gy",
    "ow.ly",
    "buff.ly",
    "cutt.ly",
    "tiny.cc",
    "shorturl.at",
    "rebrand.ly",
    "bl.ink",
    "s.id",
    "short.io",
    "t2m.io",
    # Money/survey shorteners commonly wrapped around download buttons.
    "linkvertise.com",
    "ouo.io",
    "ouo.press",
    "work.ink",
    "shrinkme.io",
    "adf.ly",
    "bc.vc",
    "exe.io",
    "shrtco.de",
    "mboost.me",
    "linkup.me",
    "pdapid.com",
    "realsht.me",
)

#: Well-known brands whose names are abused by brand-stuffed subdomains
#: (``github.com.download-free.xyz``) and one-edit typosquats
#: (``githuub.com``).  Used only to *refuse* look-alikes with a precise
#: reason — never as an allowlist.
TRUSTED_BRAND_DOMAINS = (
    "github.com",
    "google.com",
    "microsoft.com",
    "paypal.com",
    "facebook.com",
    "youtube.com",
    "apple.com",
    "amazon.com",
    "steampowered.com",
    "steamcommunity.com",
    "workers.dev",
)

#: Query-parameter names commonly used for open redirects (``?url=…``,
#: ``?redirect=…``, ``?goto=…``).  When such a parameter carries an absolute
#: URL pointing outside the allowlist (or to a forbidden scheme / IP /
#: shortener), the navigation carrying it is refused.
OPEN_REDIRECT_QUERY_KEYS = (
    "url",
    "redirect",
    "redirect_url",
    "redirect_uri",
    "goto",
    "dest",
    "destination",
    "next",
    "out",
    "target",
    "return_url",
    "continue",
)

#: Optional local (offline) threat-domain snapshot, e.g. a text file exported
#: from URLHaus / Hagezi lists, one domain or URL per line.  Empty means the
#: feature is off.  Nothing is ever fetched from the network for this.
THREAT_SNAPSHOT_PATH = ""

# --- Hard limits -----------------------------------------------------------
#: Maximum simultaneously open Shop tabs: the pinned shop tab (which can never
#: be closed) plus up to three external tabs.
MAX_TABS = 4

#: Largest file the download manager accepts (100 MB).
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024

#: Largest total size after unpacking a downloaded archive (300 MB).
MAX_UNPACKED_BYTES = 300 * 1024 * 1024

#: Largest number of files inside a downloaded archive.
MAX_ARCHIVE_FILES = 500

#: How many downloads may run at the same time.
MAX_CONCURRENT_DOWNLOADS = 2

#: Disk cache cap for Tab 1's named profile (200 MB).
MAX_DISK_CACHE_BYTES = 200 * 1024 * 1024

#: Longest string accepted from JavaScript for any single parameter.
MAX_JS_PARAM_LENGTH = 2048

#: Longest pack id / slug accepted from JavaScript or the server.
MAX_PACK_ID_LENGTH = 64

#: Largest payload accepted back from the API (defensive, avoids unbounded reads).
MAX_API_RESPONSE_BYTES = 256 * 1024

#: Seconds an API request may take before it is abandoned.
API_TIMEOUT_SECONDS = 20

#: Seconds to wait for Steamworks to return an auth ticket.
AUTH_TICKET_TIMEOUT_SECONDS = 15

#: Cross-origin redirect hops tolerated inside one window before the chain is
#: treated as a forced redirect loop and cut off.
MAX_REDIRECTS_CROSS_ORIGIN = 3

#: Window (seconds) the redirect counters above are measured over.
REDIRECT_WINDOW_SECONDS = 10.0

#: How often the *same* main-frame URL may be (re)loaded inside the window
#: before it is treated as a redirect loop.
MAX_REDIRECT_SAME_URL = 5

#: File extensions the importer knows how to verify and install.  Anything else
#: is never imported; the user is only offered "save to Downloads".
ALLOWED_DOWNLOAD_SUFFIXES = (".zip", ".cur", ".ani", ".cspack")

#: Whitelist of file extensions a download may *start* with (checked before
#: the transfer, at ``downloadRequested``).  Broader than the importable set:
#: archives the importer cannot read (.rar/.7z/.tar…) may still be downloaded
#: and kept, they are just never imported.  Anything not listed here — and
#: any name carrying a dangerous suffix anywhere (``pack.zip.exe``) — is
#: refused before a single byte is written.
DOWNLOAD_ALLOWED_SUFFIXES = (
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz",
    ".cur", ".ani", ".cspack", ".theme", ".inf", ".png",
)

#: Seconds a user gesture (click on a link/button in a Shop tab) stays "fresh"
#: for download purposes.  A download that starts without one is a drive-by
#: download and is refused.
DOWNLOAD_GESTURE_GRACE_SECONDS = 10.0

# --- Environment overrides -------------------------------------------------
ENV_SHOP_URL = "CURSOR_SHUFFLE_SHOP_URL"
ENV_SHOP_API = "CURSOR_SHUFFLE_SHOP_API"
ENV_SHOP_DEV = "CURSOR_SHUFFLE_SHOP_DEV"
ENV_SHOP_ENABLED = "CURSOR_SHUFFLE_SHOP"

#: Hosts that may be reached over plain ``http://`` in dev mode.
DEV_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def shop_base_url() -> str:
    """Origin of the Shop page, ``https://`` without a trailing slash."""
    return _clean_origin(os.environ.get(ENV_SHOP_URL) or SHOP_BASE_URL)


def shop_api_base() -> str:
    """Base URL of the Shop API, ``https://`` without a trailing slash."""
    return _clean_origin(os.environ.get(ENV_SHOP_API) or SHOP_API_BASE)


def shop_origin() -> str:
    """The exact origin Tab 1 is allowed to navigate to."""
    return shop_base_url()


def _clean_origin(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def auth_steam_url() -> str:
    """Full URL of the Steam ticket exchange endpoint."""
    return f"{shop_api_base()}{AUTH_STEAM_PATH}"


def download_url_for(pack_id: str) -> str:
    """Full URL that resolves ``pack_id`` to a downloadable file."""
    return f"{shop_api_base()}{DOWNLOAD_PATH}?id={pack_id}"


def dev_mode() -> bool:
    """True when explicit local-development allowances are switched on.

    Never inferred from the URL: an explicit flag is required, so a release
    build cannot accidentally relax the ``https``-only rules.
    """
    return os.environ.get(ENV_SHOP_DEV, "").strip().lower() in ("1", "true", "yes", "on")


def shop_build_enabled() -> bool:
    """Whether this build is allowed to host the Shop tab at all.

    The Steam build ships the shop package; the public GitHub build excludes it
    (see ``packaging/``), in which case the import of this very module fails
    upstream and the app shows the credits page instead.  This flag is the
    runtime half of the same switch and is also the hook tests use.
    """
    raw = os.environ.get(ENV_SHOP_ENABLED)
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off")


def platform_name() -> str:
    """``"windows"`` or ``"linux"`` for the bridge payload."""
    return "windows" if sys.platform == "win32" else "linux"


# --- Directories owned by the Shop tab -------------------------------------
def shop_data_dir() -> Path:
    """Root for everything the Shop tab writes (created on demand)."""
    return CONFIG_DIR / "shop"


def download_staging_dir() -> Path:
    """Where ``.part`` files are written while a download runs."""
    return shop_data_dir() / "downloads"


def web_profile_dir() -> Path:
    """Storage for Tab 1's named (persistent) WebEngine profile."""
    return shop_data_dir() / "webprofile"


__all__ = [
    "ALLOWED_DOMAINS",
    "ALLOWED_DOWNLOAD_SUFFIXES",
    "ALLOWED_SUBRESOURCE_DOMAINS",
    "API_TIMEOUT_SECONDS",
    "AUTH_STEAM_PATH",
    "AUTH_TICKET_TIMEOUT_SECONDS",
    "BLOCKED_AD_DOMAINS",
    "BLZ_KOFI_SHOP",
    "BLZ_KOFI_URL",
    "BLZ_X_URL",
    "BRIDGE_API_VERSION",
    "DEV_HOSTS",
    "DOWNLOAD_ALLOWED_SUFFIXES",
    "DOWNLOAD_CDN_ALLOWLIST",
    "DOWNLOAD_GESTURE_GRACE_SECONDS",
    "DOWNLOAD_HOST_ALLOWLIST",
    "DOWNLOAD_PATH",
    "DOWNLOAD_PATH_RULES",
    "ENV_SHOP_API",
    "ENV_SHOP_DEV",
    "ENV_SHOP_ENABLED",
    "ENV_SHOP_URL",
    "OPEN_REDIRECT_QUERY_KEYS",
    "SHOP_ORIGIN_DOMAINS",
    "THREAT_SNAPSHOT_PATH",
    "TRUSTED_BRAND_DOMAINS",
    "MAX_API_RESPONSE_BYTES",
    "MAX_ARCHIVE_FILES",
    "MAX_CONCURRENT_DOWNLOADS",
    "MAX_DISK_CACHE_BYTES",
    "MAX_DOWNLOAD_BYTES",
    "MAX_JS_PARAM_LENGTH",
    "MAX_PACK_ID_LENGTH",
    "MAX_REDIRECT_SAME_URL",
    "MAX_REDIRECTS_CROSS_ORIGIN",
    "MAX_TABS",
    "MAX_UNPACKED_BYTES",
    "REDIRECT_WINDOW_SECONDS",
    "URL_SHORTENER_DOMAINS",
    "SHOP_API_BASE",
    "SHOP_BASE_URL",
    "STEAM_STORE_URL",
    "STEAM_TICKET_IDENTITY",
    "auth_steam_url",
    "dev_mode",
    "download_staging_dir",
    "download_url_for",
    "platform_name",
    "shop_api_base",
    "shop_base_url",
    "shop_build_enabled",
    "shop_data_dir",
    "shop_origin",
    "web_profile_dir",
]
