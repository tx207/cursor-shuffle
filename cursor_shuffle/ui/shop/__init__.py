"""The Shop tab — a self-contained in-app browser (pinned shop tab + up to 3 external tabs) for the Steam build.

Layout of this subpackage (mirrors the build spec):

``config.py``     ``SHOP_BASE_URL``, API paths and every safety limit
``security.py``   Qt-free validation: URLs, slugs, filenames, magic bytes
``importer.py``   verify, safe-extract and atomically install a downloaded pack
``steam_auth.py`` Steam ticket auth, plus the ``FakeAuth`` stub used until M5
``downloads.py``  ``DownloadManager`` — the only thing that accepts files
``bridge.py``     ``ShopBridge`` — the JS <-> Python contract, Tab 1 only
``pages.py``      ``ShopPage``/``ExternalPage`` and their navigation rules
``profiles.py``   the isolated ``QWebEngineProfile`` objects (one named shop profile, one off-the-record profile per external tab)
``webengine.py``  guarded QtWebEngine import, so a missing engine cannot crash
``window.py``     ``ShopWindow``: ``QTabBar`` + ``QStackedWidget``, max 4 tabs

Nothing here is imported unless the Shop tab is actually opened, and every
QtWebEngine symbol is imported behind a guard, so the public GitHub build —
which ships neither — still starts normally.
"""

from __future__ import annotations

from . import config, importer, security  # noqa: F401
from .webengine import (  # noqa: F401
    WebEngineUnavailable,
    reset_webengine_probe,
    set_webengine_override,
    webengine_available,
    webengine_unavailable_reason,
)

__all__ = [
    "WebEngineUnavailable",
    "config",
    "importer",
    "reset_webengine_probe",
    "security",
    "set_webengine_override",
    "webengine_available",
    "webengine_unavailable_reason",
]
