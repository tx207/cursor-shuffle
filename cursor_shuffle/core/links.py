"""Author attribution and store links — always present, in every build.

These live in ``core`` rather than in the shop package on purpose.  The public
GitHub build ships **without** ``cursor_shuffle.ui.shop`` and without
QtWebEngine, and its Shop tab still has to render the author's credits and the
link to the Steam page.  If those constants lived in the shop package, the
fallback screen would fail to import exactly when it is needed most.

``cursor_shuffle.ui.shop.config`` re-exports them, so there is still only one
definition of each URL in the repository.
"""

from __future__ import annotations

# The author's own channels and support links.  These must stay intact in every
# build; they are the attribution the project is distributed under.
BLZ_X_URL = "https://x.com/BLZ_pixel"
BLZ_KOFI_URL = "https://ko-fi.com/blz_404"
BLZ_KOFI_SHOP_URL = "https://ko-fi.com/blz_404/shop"

#: Steam store page for the paid build.  The GitHub build's Shop tab shows this
#: link, and so does the fallback screen whenever the in-app shop is missing.
#: The app id is filled in when the store page goes live.
STEAM_STORE_URL = "https://store.steampowered.com/app/0/Cursor_Shuffle/"

__all__ = [
    "BLZ_KOFI_SHOP_URL",
    "BLZ_KOFI_URL",
    "BLZ_X_URL",
    "STEAM_STORE_URL",
]
