"""``ShopBridge`` — the only channel between Tab 1's web page and the app.

Design rules (from the build spec):

* JSON data only.  **No file paths and no commands are accepted from
  JavaScript.**  Every parameter is type-checked, length-checked and, where it
  is a URL, checked to be ``https://`` — and the page currently loaded in Tab 1
  must be the shop origin.
* A bad parameter never raises.  Every slot returns ``{"ok": False, "error": …}``
  instead of throwing, because an exception in a Qt slot called from
  ``QWebChannel`` is invisible to the page and can tear down the channel.
* No slot blocks the UI thread: ``requestAuth`` and ``downloadPack`` hand the
  work to a worker and report back through a signal.
* The bridge object is registered **only** on Tab 1.  Tab 2 has none; that is
  what makes ``window.qt``/``window.shopBridge`` undefined there.

Both spec revisions describe this contract.  The names in the Vietnamese build
spec are primary; the English task description's names are provided as thin
aliases so either page contract works:

===========================  ==========================
primary                      alias
===========================  ==========================
``getAppState()``            ``getClientState()``
``openDownloadPage(id,url)`` ``openDownloadTab(url,title)``
``openExternal(url)``        ``openExternalUrl(url)``
``authChanged``              ``stateChanged``
``downloadChanged``          ``downloadProgress``
``installedChanged``         ``installedPacksChanged``
===========================  ==========================
"""

from __future__ import annotations

import json
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal, Slot

from . import config, security
from .steam_auth import STATUS_SIGNED_OUT, AuthProviderBase

#: Stable error codes returned to JavaScript.  Never free text, never a path.
ERR_BAD_PARAM = "bad_param"
ERR_BAD_URL = "bad_url"
ERR_BAD_PACK_ID = "bad_pack_id"
ERR_NOT_ALLOWED = "not_allowed"
ERR_UNKNOWN_PACK = "unknown_pack"
ERR_NOT_INSTALLED = "not_installed"
ERR_UNAVAILABLE = "unavailable"
ERR_BUSY = "busy"
ERR_NETWORK = "network_error"
ERR_UNAUTHORIZED = "unauthorized"
ERR_SERVER = "server_error"
ERR_NO_TAB2 = "no_download_tab"
ERR_MAX_TABS = "max_tabs"
#: The caller is not the pinned shop tab (role check) — navigation/opening
#: slots are shop-tab-only privileges, download tabs have no bridge at all.
ERR_NOT_SHOP_TAB = "not_shop_tab"


def _ok(**extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": True, "error": None}
    payload.update(extra)
    return payload


def _err(code: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": code}
    payload.update(extra)
    return payload


class ShopBridge(QObject):
    """The object registered on Tab 1's ``QWebChannel`` as ``shopBridge``."""

    # --- Python -> JavaScript --------------------------------------------
    #: ``{status, session, error}``
    authChanged = Signal("QVariant")
    #: ``{installed, activePackId}``
    installedChanged = Signal("QVariant")
    #: ``{downloadId, packId, state, received, total, error}``
    downloadChanged = Signal("QVariant")
    #: English-contract aliases, carrying the same payloads.
    stateChanged = Signal("QVariant")
    downloadProgress = Signal("QVariant")
    installedPacksChanged = Signal("QVariant")

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        auth: AuthProviderBase | None = None,
        host: Any = None,
        api_fetcher: Callable[[str, str], tuple[dict[str, Any] | None, str]] | None = None,
    ) -> None:
        """``host`` is the Shop window (or a test fake) providing the app hooks.

        The host must expose ``app_state()``, ``installed_pack_ids()``,
        ``active_pack_id()``, ``open_download_page(pack_id, url, title)``,
        ``open_external(url)``, ``apply_pack(pack_id)``,
        ``add_to_shuffle_bag(pack_id)``, ``cancel_download(download_id)``,
        ``current_page_url()`` and ``notify_user(...)``.  Anything missing is
        reported as ``unavailable`` rather than raising, so a partially built
        host can never crash the app from a JS call.
        """
        super().__init__(parent)
        self._auth = auth
        self._host = host
        self._api_fetcher = api_fetcher
        self._auth_in_flight = False
        self._download_in_flight: set[str] = set()
        if auth is not None:
            auth.authChanged.connect(self._on_auth_changed)

    # -- wiring ------------------------------------------------------------
    def attach_host(self, host: Any) -> None:
        self._host = host

    def attach_auth(self, auth: AuthProviderBase) -> None:
        if self._auth is not None:
            try:
                self._auth.authChanged.disconnect(self._on_auth_changed)
            except (RuntimeError, TypeError):
                pass
        self._auth = auth
        if auth is not None:
            auth.authChanged.connect(self._on_auth_changed)

    # -- validation helpers ------------------------------------------------
    def _page_url(self) -> str:
        current = getattr(self._host, "current_page_url", None)
        if callable(current):
            try:
                return str(current() or "")
            except Exception:  # pragma: no cover - defensive
                return ""
        return ""

    def _call(self, name: str, *args: Any, default: Any = None) -> tuple[bool, Any]:
        """Call a host hook without ever letting an exception reach JS."""
        target = getattr(self._host, name, None)
        if not callable(target):
            return False, default
        try:
            return True, target(*args)
        except Exception:  # pragma: no cover - defensive: never raise into JS
            return False, default

    def _origin_is_trusted(self) -> bool:
        """Tab 1 must really be showing the shop origin.

        A page that somehow navigated elsewhere loses every bridge privilege.
        """
        page = self._page_url()
        if not page:
            # No page loaded yet (or a host without one) — allow, because the
            # bridge is only ever registered on Tab 1 in the first place.
            return True
        return security.is_shop_origin_url(page)

    def _caller_role(self) -> str:
        """The role of the tab the call is attributed to (``"shop"`` default)."""
        role_fn = getattr(self._host, "current_tab_role", None)
        if callable(role_fn):
            try:
                role = str(role_fn() or "")
            except Exception:  # pragma: no cover - defensive
                return "shop"
            if role:
                return role
        return "shop"

    def _is_shop_tab_caller(self) -> bool:
        """True only when the call comes from the pinned shop tab.

        The bridge object is only ever registered on the shop tab, so this
        is defence in depth with a precise error: if a download tab (or any
        non-shop context) ever reaches a navigation/opening slot, it is
        refused as ``not_shop_tab`` instead of acting.
        """
        return self._caller_role() == "shop"

    def _guard_string(self, value: Any, *, max_length: int = config.MAX_JS_PARAM_LENGTH) -> str | None:
        """A bounded ``str`` from JS, or ``None`` if the type/length is wrong."""
        if not isinstance(value, str):
            return None
        if not value or len(value) > max_length:
            return None
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
            return None
        return value

    # -- slots: state ------------------------------------------------------
    @Slot(result="QVariant")
    def getAppState(self) -> dict[str, Any]:
        """``{apiVersion, appVersion, platform, auth, installed, activePackId, downloads}``"""
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        try:
            return self._build_state()
        except Exception:  # pragma: no cover - never raise into JS
            return _err(ERR_UNAVAILABLE)

    @Slot(result="QVariant")
    def getClientState(self) -> dict[str, Any]:
        """English-contract alias of :meth:`getAppState`."""
        return self.getAppState()

    def _build_state(self) -> dict[str, Any]:
        from ... import APP_VERSION

        state: dict[str, Any] = {
            "ok": True,
            "error": None,
            "apiVersion": config.BRIDGE_API_VERSION,
            "appVersion": str(APP_VERSION),
            "platform": config.platform_name(),
            "build": "steam",
            "theme": self._theme_name(),
            "auth": self._auth_payload(),
            "installed": self._installed_ids(),
            "activePackId": self._active_pack_id(),
            "downloads": self._downloads(),
        }
        ok, extra = self._call("app_state", default=None)
        if ok and isinstance(extra, dict):
            state.update({k: v for k, v in extra.items() if isinstance(k, str)})
        return state

    def _theme_name(self) -> str:
        ok, value = self._call("theme_name", default="dark")
        return str(value) if ok and isinstance(value, str) else "dark"

    def _auth_payload(self) -> dict[str, Any]:
        if self._auth is None:
            return {"status": STATUS_SIGNED_OUT, "session": None, "error": None}
        try:
            return self._auth.state().to_payload()
        except Exception:  # pragma: no cover - defensive
            return {"status": STATUS_SIGNED_OUT, "session": None, "error": None}

    def _installed_ids(self) -> list[str]:
        ok, value = self._call("installed_pack_ids", default=[])
        if not ok or not isinstance(value, (list, tuple)):
            return []
        return [v for v in value if security.is_valid_pack_id(v)]

    def _active_pack_id(self) -> str | None:
        ok, value = self._call("active_pack_id", default=None)
        if not ok or not security.is_valid_pack_id(value):
            return None
        return value

    def _downloads(self) -> list[dict[str, Any]]:
        ok, value = self._call("downloads_snapshot", default=[])
        if not ok or not isinstance(value, (list, tuple)):
            return []
        return [v for v in value if isinstance(v, dict)]

    # -- slots: auth -------------------------------------------------------
    @Slot(result="QVariant")
    def requestAuth(self) -> dict[str, Any]:
        """Start Steam authentication.  Returns immediately.

        The outcome arrives through ``authChanged``; this slot never waits for
        the network, so a slow server cannot freeze the window.
        """
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        if self._auth is None:
            return _err(ERR_UNAVAILABLE)
        if self._auth_in_flight:
            return _err(ERR_BUSY)
        self._auth_in_flight = True

        def _run() -> None:
            try:
                self._auth.start()
            except Exception:  # pragma: no cover - defensive
                self._on_auth_changed({"status": "failed", "session": None, "error": ERR_UNAVAILABLE})
            finally:
                self._auth_in_flight = False

        threading.Thread(target=_run, name="shop-request-auth", daemon=True).start()
        return _ok()

    # -- slots: navigation -------------------------------------------------
    @Slot(str, str, result="QVariant")
    def openDownloadPage(self, pack_id: Any, url: Any) -> dict[str, Any]:
        """Open a download tab with an external download page (shop tab only)."""
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        if not self._is_shop_tab_caller():
            return _err(ERR_NOT_SHOP_TAB)
        clean_id = self._guard_string(pack_id, max_length=config.MAX_PACK_ID_LENGTH)
        if clean_id is None or not security.is_valid_pack_id(clean_id):
            return _err(ERR_BAD_PACK_ID)
        clean_url = self._guard_string(url)
        if clean_url is None or not security.is_allowed_tab2_url(clean_url):
            return _err(ERR_BAD_URL)
        ok, opened = self._call("open_download_page", clean_id, clean_url, "", default=False)
        if not ok:
            return _err(ERR_UNAVAILABLE)
        if not opened:
            return _err(ERR_NO_TAB2)
        return _ok()

    @Slot(str, str, result="QVariant")
    def openDownloadTab(self, url: Any, title: Any = "") -> dict[str, Any]:
        """English-contract alias: ``openDownloadTab(url, title)``."""
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        if not self._is_shop_tab_caller():
            return _err(ERR_NOT_SHOP_TAB)
        clean_url = self._guard_string(url)
        if clean_url is None or not security.is_allowed_tab2_url(clean_url):
            return _err(ERR_BAD_URL)
        clean_title = self._guard_string(title, max_length=200) or ""
        ok, opened = self._call("open_download_page", "", clean_url, clean_title, default=False)
        if not ok:
            return _err(ERR_UNAVAILABLE)
        if not opened:
            return _err(ERR_NO_TAB2)
        return _ok()

    @Slot(str, result="QVariant")
    def openExternal(self, url: Any) -> dict[str, Any]:
        """Open an allowlisted ``https://`` URL in a new in-app tab.

        Links never escape to the system browser: the host opens the URL in a
        new Shop tab (or refuses it — off-allowlist, or the 4-tab cap).

        Only the pinned shop tab may call this; from any other tab role the
        call is refused as ``not_shop_tab``.
        """
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        if not self._is_shop_tab_caller():
            return _err(ERR_NOT_SHOP_TAB)
        clean_url = self._guard_string(url)
        if clean_url is None or not security.is_allowed_external_url(clean_url):
            return _err(ERR_BAD_URL)
        ok, opened = self._call("open_external", clean_url, default=False)
        if not ok or not opened:
            reason_fn = getattr(self._host, "last_block_reason", None)
            if callable(reason_fn):
                try:
                    if str(reason_fn() or "") == "max_tabs":
                        return _err(ERR_MAX_TABS)
                except Exception:  # pragma: no cover - defensive
                    pass
            return _err(ERR_UNAVAILABLE)
        return _ok()

    @Slot(str, result="QVariant")
    def openExternalUrl(self, url: Any) -> dict[str, Any]:
        """English-contract alias of :meth:`openExternal`."""
        return self.openExternal(url)

    # -- slots: packs ------------------------------------------------------
    @Slot(str, result="QVariant")
    def applyPack(self, pack_id: Any) -> dict[str, Any]:
        """Apply an already-installed pack."""
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        clean_id = self._guard_string(pack_id, max_length=config.MAX_PACK_ID_LENGTH)
        if clean_id is None or not security.is_valid_pack_id(clean_id):
            return _err(ERR_BAD_PACK_ID)
        if clean_id not in self._installed_ids():
            return _err(ERR_NOT_INSTALLED)
        ok, applied = self._call("apply_pack", clean_id, default=False)
        if not ok or not applied:
            return _err(ERR_UNAVAILABLE)
        return _ok()

    @Slot(str, result="QVariant")
    def addToShuffleBag(self, pack_id: Any) -> dict[str, Any]:
        """Add an already-installed pack to the Shuffle Bag."""
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        clean_id = self._guard_string(pack_id, max_length=config.MAX_PACK_ID_LENGTH)
        if clean_id is None or not security.is_valid_pack_id(clean_id):
            return _err(ERR_BAD_PACK_ID)
        if clean_id not in self._installed_ids():
            return _err(ERR_NOT_INSTALLED)
        ok, added = self._call("add_to_shuffle_bag", clean_id, default=False)
        if not ok or not added:
            return _err(ERR_UNAVAILABLE)
        return _ok()

    @Slot(str, result="QVariant")
    def cancelDownload(self, download_id: Any) -> dict[str, Any]:
        """Cancel a running download.  ``{ok}``."""
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        clean_id = self._guard_string(download_id, max_length=config.MAX_PACK_ID_LENGTH)
        if clean_id is None or not security.is_valid_download_id(clean_id):
            return _err(ERR_BAD_PARAM)
        ok, cancelled = self._call("cancel_download", clean_id, default=False)
        return _ok(cancelled=bool(cancelled)) if ok else _ok(cancelled=False)

    @Slot(str, result="QVariant")
    def downloadPack(self, item_id: Any) -> dict[str, Any]:
        """Resolve ``itemId`` to a download URL, asynchronously.

        Never blocks the UI thread: the API call runs on a worker, and the
        resolved URL is opened in a download tab so the actual transfer goes
        through that tab's ``downloadRequested`` and
        :class:`~.downloads.DownloadManager`.
        """
        if not self._origin_is_trusted():
            return _err(ERR_NOT_ALLOWED)
        if not self._is_shop_tab_caller():
            return _err(ERR_NOT_SHOP_TAB)
        clean_id = self._guard_string(item_id, max_length=config.MAX_PACK_ID_LENGTH)
        if clean_id is None or not security.is_valid_pack_id(clean_id):
            return _err(ERR_BAD_PACK_ID)
        if clean_id in self._download_in_flight:
            return _err(ERR_BUSY)
        # Authentication is checked first: a signed-out page must see 401, not
        # "unavailable", so it knows to call requestAuth() and try again.
        session = self._auth.state().session if self._auth is not None else None
        if session is None or not session.token:
            return _err(ERR_UNAUTHORIZED)
        fetcher = self._api_fetcher
        if fetcher is None:
            return _err(ERR_UNAVAILABLE)
        self._download_in_flight.add(clean_id)

        def _run() -> None:
            try:
                payload, error = fetcher(clean_id, session.token)
                if not payload:
                    self._emit_download_failure(clean_id, error or ERR_NETWORK)
                    return
                url = payload.get("downloadUrl") or payload.get("download_url")
                if not isinstance(url, str) or not security.is_allowed_tab2_url(url):
                    self._emit_download_failure(clean_id, ERR_BAD_URL)
                    return
                title = payload.get("title") if isinstance(payload.get("title"), str) else ""
                self._call("open_download_page", clean_id, url, title, default=False)
            except Exception:  # pragma: no cover - defensive
                self._emit_download_failure(clean_id, ERR_NETWORK)
            finally:
                self._download_in_flight.discard(clean_id)

        threading.Thread(target=_run, name="shop-download-pack", daemon=True).start()
        return _ok()

    def _emit_download_failure(self, pack_id: str, error: str) -> None:
        self._on_download_changed({
            "downloadId": "",
            "packId": pack_id,
            "state": "failed",
            "received": 0,
            "total": 0,
            "error": error,
        })

    # -- Python -> JavaScript ---------------------------------------------
    def _on_auth_changed(self, payload: Any) -> None:
        if not isinstance(payload, dict):  # pragma: no cover - defensive
            return
        self.authChanged.emit(payload)
        self.stateChanged.emit(payload)

    def _on_download_changed(self, payload: Any) -> None:
        if not isinstance(payload, dict):  # pragma: no cover - defensive
            return
        self.downloadChanged.emit(payload)
        self.downloadProgress.emit(payload)

    def notify_installed_changed(self) -> None:
        """Tell the page the installed list or the active pack changed."""
        payload = {"installed": self._installed_ids(), "activePackId": self._active_pack_id()}
        self.installedChanged.emit(payload)
        self.installedPacksChanged.emit(payload)

    def notify_download_changed(self, payload: dict[str, Any]) -> None:
        """Forward one download state change to the page."""
        self._on_download_changed(payload)

    def notify_state_changed(self) -> None:
        """Push a full state refresh (``stateChanged`` carries the state)."""
        self.stateChanged.emit(self._build_state())

    # -- lifecycle ---------------------------------------------------------
    def shutdown(self) -> None:
        """Drop every reference so the page and the bridge die in order."""
        self._host = None
        self._auth = None
        self._api_fetcher = None
        self._download_in_flight.clear()


def dumps(payload: Any) -> str:
    """Stable JSON for payloads that have to cross as text."""
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


__all__ = [
    "ERR_BAD_PACK_ID",
    "ERR_BAD_PARAM",
    "ERR_BAD_URL",
    "ERR_BUSY",
    "ERR_MAX_TABS",
    "ERR_NETWORK",
    "ERR_NOT_ALLOWED",
    "ERR_NOT_INSTALLED",
    "ERR_NOT_SHOP_TAB",
    "ERR_NO_TAB2",
    "ERR_SERVER",
    "ERR_UNAVAILABLE",
    "ERR_UNAUTHORIZED",
    "ShopBridge",
    "dumps",
]
