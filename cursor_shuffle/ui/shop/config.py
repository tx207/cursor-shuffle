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
SHOP_BASE_URL = "https://shop.cursorshuffle.app"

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

# --- Hard limits -----------------------------------------------------------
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

#: File extensions the importer knows how to verify and install.  Anything else
#: is never imported; the user is only offered "save to Downloads".
ALLOWED_DOWNLOAD_SUFFIXES = (".zip", ".cur", ".ani", ".cspack")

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
    "ALLOWED_DOWNLOAD_SUFFIXES",
    "API_TIMEOUT_SECONDS",
    "AUTH_STEAM_PATH",
    "AUTH_TICKET_TIMEOUT_SECONDS",
    "BLZ_KOFI_SHOP",
    "BLZ_KOFI_URL",
    "BLZ_X_URL",
    "BRIDGE_API_VERSION",
    "DEV_HOSTS",
    "DOWNLOAD_PATH",
    "ENV_SHOP_API",
    "ENV_SHOP_DEV",
    "ENV_SHOP_ENABLED",
    "ENV_SHOP_URL",
    "MAX_API_RESPONSE_BYTES",
    "MAX_ARCHIVE_FILES",
    "MAX_CONCURRENT_DOWNLOADS",
    "MAX_DISK_CACHE_BYTES",
    "MAX_DOWNLOAD_BYTES",
    "MAX_JS_PARAM_LENGTH",
    "MAX_PACK_ID_LENGTH",
    "MAX_UNPACKED_BYTES",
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
