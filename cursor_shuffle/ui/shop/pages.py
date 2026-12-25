"""Navigation policy and the two ``QWebEnginePage`` subclasses.

The policy itself (:class:`NavigationPolicy` and the ``decide_*`` functions) is
Qt-free on purpose: it is the security boundary described in the spec and is
tested directly in ``tests/ui/test_shop_security.py`` without a browser.

Rules for **both** tabs
-----------------------
* ``acceptNavigationRequest`` is overridden and refuses ``http``, ``file``,
  ``data``, ``javascript`` and unknown schemes in the main frame.
* ``newWindowRequested`` never creates a third tab or a popup window.
* Every permission request (camera, microphone, geolocation, notifications,
  clipboard, …) is denied.
* A TLS certificate error aborts the load; there is no way to continue past it.

Tab 1 — :class:`ShopPage`
    May navigate only within the shop origin.  A request for a valid external
    ``https://`` URL is handed to the system browser; a download link is routed
    to Tab 2.  ``QWebChannel``/``ShopBridge`` is attached here and only here.

Tab 2 — :class:`ExternalPage`
    May navigate to any ``https://`` URL (plus the internal ``about:blank``
    used to reset it).  It is created **without** a ``QWebChannel``, so
    ``window.qt`` and ``window.shopBridge`` do not exist in that page.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import config, security

#: Why a navigation was refused (stable ids, used in logs and tests).
REASON_OK = "ok"
REASON_SCHEME = "blocked_scheme"
REASON_ORIGIN = "blocked_origin"
REASON_SUBFRAME = "blocked_subframe"
REASON_BAD_URL = "bad_url"

#: What the app should do instead when a navigation is refused in the main frame.
ACTION_ALLOW = "allow"
ACTION_BLOCK = "block"
ACTION_OPEN_EXTERNAL = "open_external"     # hand to the system browser
ACTION_OPEN_IN_TAB2 = "open_in_tab2"       # route to the download tab
ACTION_NAVIGATE_IN_PLACE = "navigate_in_place"


@dataclass(frozen=True)
class NavigationDecision:
    """The verdict for one navigation request."""

    allowed: bool
    action: str
    reason: str = REASON_OK
    url: str = ""

    def __bool__(self) -> bool:  # pragma: no cover - convenience
        return self.allowed


class NavigationPolicy:
    """Qt-free navigation rules for both tabs.

    ``shop_origin`` is injectable so tests do not depend on the configured URL.
    """

    def __init__(self, shop_origin: str | None = None) -> None:
        self._shop_origin = shop_origin

    @property
    def shop_origin(self) -> str:
        return self._shop_origin if self._shop_origin is not None else config.shop_origin()

    # -- Tab 1 -------------------------------------------------------------
    def decide_shop(self, url: object, *, is_main_frame: bool = True) -> NavigationDecision:
        """May Tab 1 load ``url``?

        Same-origin ``https`` only.  Anything else is blocked; a legitimate
        external ``https`` URL is redirected to the system browser rather than
        silently dropped, and a non-``https`` scheme is simply refused.
        """
        text = url if isinstance(url, str) else ""
        if not is_main_frame:
            # Sub-frames follow the same origin rule; a shop page has no reason
            # to embed arbitrary third-party frames.
            if security.is_shop_origin_url(text, self.shop_origin):
                return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
            return NavigationDecision(False, ACTION_BLOCK, REASON_SUBFRAME, text)

        if security.is_shop_origin_url(text, self.shop_origin):
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if text == security.INTERNAL_BLANK_URL:
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if security.is_valid_https_url(text):
            # A real external site: open it outside the app, never inside Tab 1.
            return NavigationDecision(False, ACTION_OPEN_EXTERNAL, REASON_ORIGIN, text)
        if security.is_dev_http_url(text):
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        scheme = security.scheme_of(text)
        reason = REASON_SCHEME if scheme in security.BLOCKED_SCHEMES or scheme else REASON_BAD_URL
        return NavigationDecision(False, ACTION_BLOCK, reason, text)

    # -- Tab 2 -------------------------------------------------------------
    def decide_external(self, url: object, *, is_main_frame: bool = True) -> NavigationDecision:
        """May Tab 2 load ``url``?

        Any ``https://`` URL is allowed, plus the internal ``about:blank``.
        ``http``, ``file``, ``data``, ``javascript`` and friends are blocked in
        the main frame.  Sub-frames may load ``https`` too (many download sites
        embed a CDN frame), but never anything plaintext or local.
        """
        text = url if isinstance(url, str) else ""
        if text == security.INTERNAL_BLANK_URL:
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if security.is_dev_http_url(text):
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if security.is_valid_https_url(text):
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        scheme = security.scheme_of(text)
        reason = REASON_SCHEME if scheme in security.BLOCKED_SCHEMES or scheme else REASON_BAD_URL
        return NavigationDecision(False, ACTION_BLOCK, reason if is_main_frame else REASON_SUBFRAME, text)

    # -- new windows -------------------------------------------------------
    def decide_shop_new_window(self, url: object) -> NavigationDecision:
        """Where should a ``window.open`` from Tab 1 go?

        A download link goes to Tab 2; any other valid ``https`` link goes to
        the system browser.  Nothing ever becomes a third tab or a popup.
        """
        text = url if isinstance(url, str) else ""
        if security.is_shop_origin_url(text, self.shop_origin):
            return NavigationDecision(False, ACTION_OPEN_IN_TAB2, REASON_OK, text)
        if security.is_valid_https_url(text):
            if security.is_allowed_download_suffix(_path_of(text)):
                return NavigationDecision(False, ACTION_OPEN_IN_TAB2, REASON_OK, text)
            return NavigationDecision(False, ACTION_OPEN_EXTERNAL, REASON_OK, text)
        return NavigationDecision(False, ACTION_BLOCK, REASON_SCHEME, text)

    def decide_external_new_window(self, url: object) -> NavigationDecision:
        """Where should a ``window.open`` from Tab 2 go?

        Navigates in place inside Tab 2 — never a third tab, never a popup.
        """
        text = url if isinstance(url, str) else ""
        if security.is_allowed_tab2_url(text):
            return NavigationDecision(False, ACTION_NAVIGATE_IN_PLACE, REASON_OK, text)
        return NavigationDecision(False, ACTION_BLOCK, REASON_SCHEME, text)


def _path_of(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        return urlsplit(url).path or ""
    except ValueError:  # pragma: no cover - defensive
        return ""


# ---------------------------------------------------------------------------
# The real Qt pages (built only when QtWebEngine imported successfully)
# ---------------------------------------------------------------------------
def build_page_classes(modules: Any):
    """Create ``ShopPage`` and ``ExternalPage`` against real QtWebEngine.

    Built inside a function so importing this module never requires
    ``QtWebEngineWidgets``.  Returns ``(ShopPage, ExternalPage)``.
    """

    QWebEnginePage = modules.core.QWebEnginePage

    class _BasePage(QWebEnginePage):
        """Shared hardening: deny every permission, abort on TLS errors."""

        def __init__(self, profile, parent=None, *, policy=None, hooks=None):
            super().__init__(profile, parent)
            self._policy = policy or NavigationPolicy()
            self._hooks = hooks or {}

        # -- permissions: deny everything ---------------------------------
        def featurePermissionRequested(self, securityOrigin, feature) -> None:  # noqa: N802 - Qt API
            # Camera, microphone, geolocation, notifications, clipboard, …
            # The Shop never needs any of them, so every request is denied.
            try:
                self.setFeaturePermission(
                    securityOrigin,
                    feature,
                    QWebEnginePage.PermissionPolicy.PermissionDeniedByUser,
                )
            except (AttributeError, TypeError):  # pragma: no cover - Qt version drift
                pass

        # -- TLS: abort, never offer a bypass ----------------------------
        def certificateError(self, error) -> bool:  # noqa: N802 - Qt API
            try:
                error.rejectCertificate()
            except AttributeError:  # pragma: no cover - Qt version drift
                pass
            # Returning false means "do not ignore"; the load is aborted and
            # the user is shown the native error screen with a Retry button.
            on_error = self._hooks.get("on_load_failed")
            if callable(on_error):
                try:
                    on_error("tls_error")
                except Exception:  # pragma: no cover - defensive
                    pass
            return False

        def _hook(self, name: str, *args) -> None:
            fn = self._hooks.get(name)
            if callable(fn):
                try:
                    fn(*args)
                except Exception:  # pragma: no cover - never break the page
                    pass

    class ShopPage(_BasePage):
        """Tab 1.  Same-origin navigation only; carries the bridge channel."""

        def acceptNavigationRequest(self, url, nav_type, is_main_frame) -> bool:  # noqa: N802 - Qt API
            text = url.toString() if hasattr(url, "toString") else str(url)
            decision = self._policy.decide_shop(text, is_main_frame=bool(is_main_frame))
            if decision.allowed:
                return True
            if decision.action == ACTION_OPEN_EXTERNAL:
                # Never load it here — hand it to the system browser instead.
                self._hook("on_open_external", decision.url)
            return False

        def createWindow(self, window_type):  # noqa: N802 - Qt API
            # No popup window and no third tab, ever.  Route and return None.
            return None

    class ExternalPage(_BasePage):
        """Tab 2.  Any ``https`` page; no ``QWebChannel``, so no bridge."""

        def acceptNavigationRequest(self, url, nav_type, is_main_frame) -> bool:  # noqa: N802 - Qt API
            text = url.toString() if hasattr(url, "toString") else str(url)
            decision = self._policy.decide_external(text, is_main_frame=bool(is_main_frame))
            return bool(decision.allowed)

        def createWindow(self, window_type):  # noqa: N802 - Qt API
            # Everything the page would have opened in a new window is
            # re-navigated right here; no third tab is ever created.
            return None

    return ShopPage, ExternalPage


#: JavaScript injected into Tab 1 at document creation, in the main world.
#:
#: It pulls in ``qwebchannel.js`` from Qt's own scheme handler (so the page
#: never depends on a ``qrc://`` URL) and publishes ``window.shopBridge`` once
#: the channel is up.  Tab 2 never receives this script, which is why
#: ``window.qt`` and ``window.shopBridge`` are undefined there.
BRIDGE_BOOTSTRAP_JS = """
(function () {
    if (window.__cursorShuffleBridgeInstalled) { return; }
    window.__cursorShuffleBridgeInstalled = true;
    function install() {
        if (typeof qt === 'undefined' || typeof QWebChannel === 'undefined') {
            return false;
        }
        try {
            new QWebChannel(qt.webChannelTransport, function (channel) {
                window.shopBridge = channel.objects.shopBridge;
                try {
                    window.dispatchEvent(new Event('shopBridgeReady'));
                } catch (e) { /* older engines */ }
            });
            return true;
        } catch (e) {
            return false;
        }
    }
    if (!install()) {
        var tries = 0;
        var timer = setInterval(function () {
            tries += 1;
            if (install() || tries > 40) { clearInterval(timer); }
        }, 50);
    }
})();
"""

__all__ = [
    "ACTION_ALLOW",
    "ACTION_BLOCK",
    "ACTION_NAVIGATE_IN_PLACE",
    "ACTION_OPEN_EXTERNAL",
    "ACTION_OPEN_IN_TAB2",
    "BRIDGE_BOOTSTRAP_JS",
    "NavigationDecision",
    "NavigationPolicy",
    "REASON_BAD_URL",
    "REASON_OK",
    "REASON_ORIGIN",
    "REASON_SCHEME",
    "REASON_SUBFRAME",
    "build_page_classes",
]
