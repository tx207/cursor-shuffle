"""Navigation policy and the two ``QWebEnginePage`` subclasses.

The policy itself (:class:`NavigationPolicy` and the ``decide_*`` functions) is
Qt-free on purpose: it is the security boundary described in the spec and is
tested directly in ``tests/ui/test_shop_security.py`` without a browser.

Rules for **all** tabs
---------------------
* ``acceptNavigationRequest`` is overridden; every main-frame load — click,
  server redirect hop or JS navigation — must pass the central default-deny
  validator in :mod:`.security`, re-checked on *every* hop.  Anything refused
  is reported back through the ``on_navigation_blocked`` hook so the window
  can tell the user which host and why, instead of leaving a silent white
  page.  (Popup requests without a user gesture are the one exception: they
  are dropped silently.)
* A cross-origin redirect chain (or the same URL reloaded over and over)
  inside a short window is cut off as a forced-redirect loop.
* ``newWindowRequested`` / ``createWindow`` never create a popup or a system
  browser window.  A *user-clicked* link (``target="_blank"`` or
  ``window.open`` with a gesture) is routed by the tab's role (below); a
  popup requested without a user gesture is dropped without opening
  anything or changing the current page.
* Every permission request (camera, microphone, geolocation, notifications,
  clipboard, …), desktop-media and filesystem-access requests, and forced
  fullscreen are denied.
* A TLS certificate error aborts the load; there is no way to continue past it.

Two asymmetric tab roles
------------------------
Pinned shop tab — :class:`ShopPage` (``role="shop"``)
    The **only** tab that may open new tabs: a user-clicked allowlisted
    link (even ``target="_blank"``) opens a new in-app tab.  Same-origin
    links navigate in place; JS/redirect-driven jumps to other origins are
    blocked.  ``QWebChannel``/``ShopBridge`` is attached here and only here.

Download tabs — :class:`ExternalPage` (``role="download"``)
    Created **without** a ``QWebChannel`` (``window.qt`` /
    ``window.shopBridge`` do not exist there) and **never spawn new tabs**:
    a clicked link that stays inside the tab's download context
    (``initial_host`` + path rules, or a CDN host) loads in place on the
    same tab; a link back to the shop origin focuses the pinned shop tab;
    anything else is blocked with a notice.  This context scoping is
    :func:`security.validate_download_context_url`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from . import config, security

#: Why a navigation was refused (stable ids, used in logs and tests).  The
#: first group mirrors the reason strings of
#: :func:`cursor_shuffle.ui.shop.security.validate_navigation_url` so a
#: blocked navigation can be explained to the user verbatim.
REASON_OK = "ok"
REASON_SCHEME = "blocked_scheme"
REASON_ORIGIN = "blocked_origin"
REASON_SUBFRAME = "blocked_subframe"
REASON_BAD_URL = "bad_url"
REASON_DOMAIN = security.URL_REASON_DOMAIN_NOT_ALLOWED
REASON_PRIVATE_HOST = security.URL_REASON_PRIVATE_HOST
REASON_SHORTENER = security.URL_REASON_SHORTENER
REASON_HOMOGRAPH = security.URL_REASON_HOMOGRAPH
REASON_USERINFO = security.URL_REASON_USERINFO
REASON_PORT = security.URL_REASON_BLOCKED_PORT
REASON_AD_DOMAIN = security.URL_REASON_AD_DOMAIN
REASON_NO_GESTURE = "popup_without_gesture"
REASON_REDIRECT_LOOP = "redirect_loop"
REASON_REDIRECT_LIMIT = "redirect_limit"
REASON_TLS_ERROR = "tls_error"
REASON_CONTEXT = security.URL_REASON_OUTSIDE_CONTEXT
REASON_PATH = security.URL_REASON_PATH_NOT_ALLOWED
REASON_OPEN_REDIRECT = security.URL_REASON_OPEN_REDIRECT
REASON_BRAND = security.URL_REASON_BRAND_IMPERSONATION
REASON_TYPOSQUAT = security.URL_REASON_TYPOSQUAT
REASON_THREAT = security.URL_REASON_THREAT_DOMAIN
#: The shop tab may only leave its origin on a real user click, never because
#: page script or a redirect chain sent it elsewhere.
REASON_JS_NAVIGATION = "js_or_redirect_navigation"

#: What the app should do instead when a navigation is refused in the main frame.
ACTION_ALLOW = "allow"
ACTION_BLOCK = "block"
ACTION_OPEN_EXTERNAL = "open_external"     # legacy: kept for compatibility, no longer produced
ACTION_OPEN_IN_TAB2 = "open_in_tab2"       # legacy alias of ACTION_OPEN_NEW_TAB
ACTION_NAVIGATE_IN_PLACE = "navigate_in_place"  # legacy: kept for compatibility
ACTION_OPEN_NEW_TAB = "open_new_tab"       # open a new in-app tab and switch to it
ACTION_LOAD_IN_TAB = "load_in_tab"         # download tab: load in place, never a new tab
ACTION_FOCUS_SHOP = "focus_shop"           # download tab: back to the pinned shop tab

#: Navigation types (Qt names) that count as a deliberate user action.
USER_NAVIGATION_TYPES = frozenset({"LinkClicked", "Typed", "FormSubmitted"})

#: Tab roles.  The pinned shop tab is the only ``"shop"``; every other tab is
#: a ``"download"`` tab with a fixed ``initial_host`` scope.
ROLE_SHOP = "shop"
ROLE_DOWNLOAD = "download"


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
    """Qt-free navigation rules for both tab roles.

    ``shop_origin`` is injectable so tests do not depend on the configured URL.
    ``allowed_domains`` optionally replaces the download-host allowlist (the
    shop host is always part of it); ``download_hosts`` / ``cdn_hosts`` /
    ``path_rules`` override the Layer-1 config pools.  ``initial_host`` is
    passed per download tab because it is per-tab state, not policy state.
    """

    def __init__(
        self,
        shop_origin: str | None = None,
        *,
        allowed_domains=None,
        download_hosts=None,
        cdn_hosts=None,
        path_rules=None,
        shop_domains=None,
    ) -> None:
        self._shop_origin = shop_origin
        self._allowed_domains = tuple(allowed_domains) if allowed_domains is not None else None
        self._download_hosts = tuple(download_hosts) if download_hosts is not None else None
        self._cdn_hosts = tuple(cdn_hosts) if cdn_hosts is not None else None
        self._path_rules = path_rules
        self._shop_domains = tuple(shop_domains) if shop_domains is not None else None

    @property
    def shop_origin(self) -> str:
        return self._shop_origin if self._shop_origin is not None else config.shop_origin()

    @property
    def allowed_domains(self) -> tuple[str, ...]:
        """Hosts a *new download tab* may be opened to (shop host included)."""
        domains = list(
            self._download_hosts or self._allowed_domains or config.DOWNLOAD_HOST_ALLOWLIST
        )
        shop_host = security.host_of(self.shop_origin)
        if shop_host and shop_host not in domains:
            domains.append(shop_host)
        return tuple(domains)

    @property
    def cdn_hosts(self) -> tuple[str, ...]:
        return self._cdn_hosts if self._cdn_hosts is not None else config.DOWNLOAD_CDN_ALLOWLIST

    @property
    def path_rules(self):
        return self._path_rules if self._path_rules is not None else config.DOWNLOAD_PATH_RULES

    @property
    def shop_domains(self) -> tuple[str, ...]:
        return self._shop_domains if self._shop_domains is not None else config.SHOP_ORIGIN_DOMAINS

    def _validate(self, text: str) -> security.UrlVerdict:
        return security.validate_navigation_url(text, allowed_domains=self.allowed_domains)

    def _context_validate(self, text: str, initial_host: str = "") -> security.UrlVerdict:
        return security.validate_download_context_url(
            text,
            initial_host=initial_host,
            download_hosts=self.allowed_domains_without_shop_host(),
            path_rules=self.path_rules,
            cdn_hosts=self.cdn_hosts,
            shop_domains=self.shop_domains,
        )

    def _open_redirect_blocked(self, text: str, *, initial_host: str = "") -> bool:
        """True when ``text`` carries an open-redirect parameter off-scope.

        ``validate_navigation_url`` / ``validate_download_context_url``
        already refuse such URLs, but the shop-origin early-allow branches
        in ``decide_shop`` / ``decide_external`` (same-origin loads,
        focus-shop routing, the downloadable-file exemption) return before
        those validators run.  This check closes that gap with the same
        pools each validator would use: download hosts, the shop domains,
        this tab's ``initial_host`` and the CDN allowlist are legitimate
        redirect targets; anything else (stranger host, private IP,
        shortener, bad scheme — after double-decoding) is blocked with
        :data:`security.URL_REASON_OPEN_REDIRECT`.
        """
        return bool(security.find_open_redirect_target(
            text,
            allowed_domains=self.allowed_domains_without_shop_host(),
            extra_allowed=(initial_host, *self.cdn_hosts, *self.shop_domains),
        ))

    def allowed_domains_without_shop_host(self) -> tuple[str, ...]:
        """The raw download-host pool (no implicit shop-host append)."""
        if self._download_hosts is not None:
            return self._download_hosts
        if self._allowed_domains is not None:
            return self._allowed_domains
        return config.DOWNLOAD_HOST_ALLOWLIST

    def _scoped_to_shop(self, initial_host: str) -> bool:
        """True when a download tab's scope *is* the shop origin host.

        Bridge-opened download tabs pointing straight at shop-origin URLs
        stay in place for their download flow; a tab scoped to a *subdomain*
        of the shop host is not shop-scoped — its shop-origin links focus
        the pinned tab.  Exact-host match only (no dot-boundary widening).
        """
        if not initial_host:
            return False
        normalized = security.normalize_host(initial_host)
        shop_host = security.normalize_host(security.host_of(self.shop_origin))
        if normalized == shop_host:
            return True
        return normalized in {security.normalize_host(d) for d in self.shop_domains}

    def _looks_like_download(self, text: str) -> bool:
        """True when the URL path names a whitelist file (an actual download,
        not a page navigation) — used for the shop-origin exemption."""
        from urllib.parse import urlsplit

        try:
            path = urlsplit(text).path
        except ValueError:  # pragma: no cover - defensive
            return False
        name = path.rsplit("/", 1)[-1]
        if not name:
            return False
        allowed, _reason, _clean = security.classify_download_filename(name)
        return allowed

    # -- pinned shop tab (role="shop") -------------------------------------
    def decide_shop(
        self,
        url: object,
        *,
        is_main_frame: bool = True,
        navigation_type: str = "",
    ) -> NavigationDecision:
        """May the pinned shop tab load ``url`` in place?

        Only the exact shop origin (plus the internal ``about:blank`` reset
        and the explicit dev-mode localhost).  A user-clicked allowlisted
        ``https`` link becomes a new download tab; a JS- or redirect-driven
        jump to another origin is blocked — the shop tab leaves its origin
        only because the user clicked.
        """
        text = url if isinstance(url, str) else ""
        if not is_main_frame:
            if security.is_shop_origin_url(text, self.shop_origin):
                return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
            if self._validate(text).allowed:
                return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
            return NavigationDecision(False, ACTION_BLOCK, REASON_SUBFRAME, text)

        if security.is_shop_origin_url(text, self.shop_origin):
            # Same-origin, but an open-redirect parameter must not smuggle
            # an off-scope bounce through the trusted origin (Layer 2).
            if self._open_redirect_blocked(text):
                return NavigationDecision(
                    False, ACTION_BLOCK, security.URL_REASON_OPEN_REDIRECT, text
                )
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if text == security.INTERNAL_BLANK_URL:
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        verdict = self._validate(text)
        if not verdict.allowed:
            return NavigationDecision(False, ACTION_BLOCK, verdict.reason, text)
        if navigation_type and navigation_type not in USER_NAVIGATION_TYPES:
            return NavigationDecision(False, ACTION_BLOCK, REASON_JS_NAVIGATION, text)
        return NavigationDecision(False, ACTION_OPEN_NEW_TAB, REASON_OK, text)

    # -- download tabs (role="download") ------------------------------------
    def decide_external(
        self,
        url: object,
        *,
        is_main_frame: bool = True,
        navigation_type: str = "",
        initial_host: str = "",
    ) -> NavigationDecision:
        """May a download tab load ``url``?

        Context-scoped (Layer 1): only its ``initial_host`` (with path rules),
        a CDN host, or — when the tab is scoped to the shop host — the shop
        origin.  A shop-origin link from a tab scoped elsewhere is routed
        back to the pinned shop tab (:data:`ACTION_FOCUS_SHOP`), except when
        it names an actual downloadable file.  Everything else is blocked
        with the context validator's reason.  Sub-frames follow the
        sub-resource policy (the request interceptor enforces the stricter
        sub-frame allowlist at the network layer).
        """
        del navigation_type  # context rules are type-independent; checked per hop by the page
        text = url if isinstance(url, str) else ""
        if text == security.INTERNAL_BLANK_URL:
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if security.is_dev_http_url(text):
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        if not is_main_frame:
            verdict = security.evaluate_subresource(text, "subframe", "")
            if verdict.allowed:
                return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
            return NavigationDecision(False, ACTION_BLOCK, REASON_SUBFRAME, text)
        # Open-redirect parameters are refused before the shop-origin
        # routing below (which the context validator would otherwise be
        # the only check for) — including the downloadable-file exemption.
        if self._open_redirect_blocked(text, initial_host=initial_host):
            return NavigationDecision(
                False, ACTION_BLOCK, security.URL_REASON_OPEN_REDIRECT, text
            )
        if security.is_shop_origin_url(text, self.shop_origin) and not self._scoped_to_shop(initial_host):
            if self._looks_like_download(text):
                return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
            return NavigationDecision(False, ACTION_FOCUS_SHOP, REASON_OK, text)
        verdict = self._context_validate(text, initial_host)
        if verdict.allowed:
            return NavigationDecision(True, ACTION_ALLOW, REASON_OK, text)
        return NavigationDecision(False, ACTION_BLOCK, verdict.reason, text)

    # -- new windows --------------------------------------------------------
    def decide_shop_new_window(self, url: object, *, user_initiated: bool = False) -> NavigationDecision:
        """Where should a link / ``window.open`` from the shop tab go?

        The shop tab is the only one that may spawn tabs: a user-clicked
        allowlisted link opens a new in-app tab (the window routes a
        shop-origin URL back into the pinned tab instead of duplicating it);
        anything without a user gesture, or off the allowlist, is blocked.
        """
        text = url if isinstance(url, str) else ""
        if not user_initiated:
            # window.open() / target=_blank without a real user gesture:
            # popups and popunders never open a tab.
            return NavigationDecision(False, ACTION_BLOCK, REASON_NO_GESTURE, text)
        if text == security.INTERNAL_BLANK_URL:
            return NavigationDecision(False, ACTION_BLOCK, REASON_BAD_URL, text)
        verdict = self._validate(text)
        if verdict.allowed:
            return NavigationDecision(False, ACTION_OPEN_NEW_TAB, REASON_OK, text)
        return NavigationDecision(False, ACTION_BLOCK, verdict.reason, text)

    def decide_external_new_window(
        self,
        url: object,
        *,
        user_initiated: bool = False,
        initial_host: str = "",
    ) -> NavigationDecision:
        """Where should a link / ``window.open`` from a *download* tab go?

        A download tab never spawns a new tab.  With a user gesture: a
        shop-origin link focuses the pinned shop tab (unless it names a
        downloadable file, or the tab is scoped to the shop host), a link
        inside the download context loads in place on this same tab, and
        anything else is blocked.  Without a gesture: dropped, always.
        """
        text = url if isinstance(url, str) else ""
        if not user_initiated:
            return NavigationDecision(False, ACTION_BLOCK, REASON_NO_GESTURE, text)
        if text == security.INTERNAL_BLANK_URL:
            return NavigationDecision(False, ACTION_BLOCK, REASON_BAD_URL, text)
        if self._open_redirect_blocked(text, initial_host=initial_host):
            return NavigationDecision(
                False, ACTION_BLOCK, security.URL_REASON_OPEN_REDIRECT, text
            )
        if security.is_shop_origin_url(text, self.shop_origin) and not self._scoped_to_shop(initial_host):
            if self._looks_like_download(text):
                return NavigationDecision(False, ACTION_LOAD_IN_TAB, REASON_OK, text)
            return NavigationDecision(False, ACTION_FOCUS_SHOP, REASON_OK, text)
        verdict = self._context_validate(text, initial_host)
        if verdict.allowed:
            return NavigationDecision(False, ACTION_LOAD_IN_TAB, REASON_OK, text)
        return NavigationDecision(False, ACTION_BLOCK, verdict.reason, text)


class RedirectTracker:
    """Per-page detector for forced redirect chains and loops.

    Every main-frame navigation is noted with its host and whether the engine
    reported it as a redirect (server 3xx or ``<meta http-equiv="refresh">``).
    Too many cross-origin redirect hops — or the same URL reloaded too often —
    inside the configured window cuts the chain off instead of bouncing the
    user around the web.  Deliberate user clicks are not redirect hops, so
    ordinary browsing is unaffected.  Qt-free; the clock is injectable.
    """

    def __init__(
        self,
        *,
        max_cross_origin: int | None = None,
        window_seconds: float | None = None,
        max_same_url: int | None = None,
    ) -> None:
        self._max_cross_origin = config.MAX_REDIRECTS_CROSS_ORIGIN if max_cross_origin is None else max_cross_origin
        self._window = config.REDIRECT_WINDOW_SECONDS if window_seconds is None else float(window_seconds)
        self._max_same = config.MAX_REDIRECT_SAME_URL if max_same_url is None else max_same_url
        self._events: list[tuple[float, str, str, bool]] = []  # (ts, host, url, is_redirect)

    def reset(self) -> None:
        self._events.clear()

    def check(
        self,
        url: object,
        *,
        is_redirect: bool = False,
        now: float | None = None,
        validator=None,
    ) -> str | None:
        """Full per-hop decision: re-validate, then count.

        ``validator`` (when given) re-runs the tab's whole policy — allowlist
        *and* download context — for this hop; a redirect hop that fails it
        is cut immediately with the validator's reason, so a chain cannot
        sneak through an off-allowlist intermediary that the initial click
        never touched.  When the hop passes (or no validator is supplied),
        the chain counters decide.
        """
        if is_redirect and validator is not None:
            try:
                verdict = validator(url if isinstance(url, str) else "")
            except Exception:  # pragma: no cover - defensive: a broken validator must not wave hops through
                verdict = None
            if verdict is not None and not getattr(verdict, "allowed", True):
                self.reset()
                return str(getattr(verdict, "reason", REASON_DOMAIN) or REASON_DOMAIN)
        return self.note(url, is_redirect=is_redirect, now=now)

    def note(self, url: object, *, is_redirect: bool = False, now: float | None = None) -> str | None:
        """Record one main-frame navigation; return a block reason or ``None``."""
        text = url if isinstance(url, str) else ""
        stamp = time.monotonic() if now is None else float(now)
        cutoff = stamp - self._window
        self._events = [event for event in self._events if event[0] >= cutoff]
        host = security.normalize_host(security.host_of(text))
        self._events.append((stamp, host, text, bool(is_redirect)))

        same = sum(1 for event in self._events if event[2] == text)
        if same > self._max_same:
            self.reset()
            return REASON_REDIRECT_LOOP
        hops = sum(
            1
            for previous, current in zip(self._events, self._events[1:])
            if current[3] and current[1] != previous[1]
        )
        if hops > self._max_cross_origin:
            self.reset()
            return REASON_REDIRECT_LIMIT
        return None


def _nav_type_name(nav_type: Any) -> str:
    """The enum member name of a Qt navigation type, defensively."""
    name = getattr(nav_type, "name", None)
    return str(name) if name else str(nav_type)


def _nav_is_redirect(nav_type: Any) -> bool:
    return "Redirect" in _nav_type_name(nav_type)


def _nav_is_user(nav_type: Any) -> bool:
    """True when the navigation came from a user action (click/typed/submit)."""
    name = _nav_type_name(nav_type)
    return any(token in name for token in ("LinkClicked", "Typed", "FormSubmitted"))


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

        _has_new_window_signal = False
        _role = ROLE_SHOP

        def __init__(self, profile, parent=None, *, policy=None, hooks=None):
            super().__init__(profile, parent)
            self._policy = policy or NavigationPolicy()
            self._hooks = dict(hooks or {})
            self._redirects = RedirectTracker()
            self._is_interim = False
            # Tab role + download scope, carried as plain strings inside the
            # hooks dict the window hands us (callables live there too; this
            # page only reads the two string entries).
            role = self._hooks.get("role")
            self._role = role if isinstance(role, str) and role in (ROLE_SHOP, ROLE_DOWNLOAD) else type(self)._role
            initial = self._hooks.get("initial_host")
            self._initial_host = initial if isinstance(initial, str) else ""
            self._wire_engine_signals()

        @property
        def role(self) -> str:
            return self._role

        def set_nav_context(self, role: str | None, initial_host: str | None) -> None:
            """Update this page's role/scope (window keeps these in sync)."""
            if isinstance(role, str) and role in (ROLE_SHOP, ROLE_DOWNLOAD):
                self._role = role
            if isinstance(initial_host, str):
                self._initial_host = initial_host

        def set_hooks(self, hooks) -> None:
            """Merge window hooks (the window wires these after creation)."""
            if hooks:
                self._hooks.update(hooks)
                role = self._hooks.get("role")
                if isinstance(role, str) and role in (ROLE_SHOP, ROLE_DOWNLOAD):
                    self._role = role
                initial = self._hooks.get("initial_host")
                if isinstance(initial, str):
                    self._initial_host = initial

        # -- engine signals that must never be left at their defaults ------
        def _wire_engine_signals(self) -> None:
            # Newer Qt reports every new-window request (user click on
            # target="_blank" as well as JS window.open) through this signal,
            # together with whether a user gesture caused it.  Older Qt only
            # has createWindow(), which carries no URL — see _make_interim.
            signal = getattr(self, "newWindowRequested", None)
            if signal is not None and hasattr(signal, "connect"):
                try:
                    signal.connect(self._on_new_window_requested)
                    self._has_new_window_signal = True
                except (RuntimeError, TypeError):  # pragma: no cover - Qt version drift
                    pass
            for name, handler in (
                ("desktopMediaRequested", self._deny_sensitive_request),
                ("fullScreenRequested", self._deny_sensitive_request),
                ("fileSystemAccessRequested", self._deny_sensitive_request),
            ):
                other = getattr(self, name, None)
                if other is not None and hasattr(other, "connect"):
                    try:
                        other.connect(handler)
                    except (RuntimeError, TypeError):  # pragma: no cover - Qt version drift
                        pass

        @staticmethod
        def _deny_sensitive_request(request) -> None:
            """Refuse screen-capture / fullscreen / filesystem-access asks."""
            for method in ("deny", "reject"):
                fn = getattr(request, method, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:  # pragma: no cover - defensive
                        pass
                    return

        def _on_new_window_requested(self, request) -> None:  # QWebEngineNewWindowRequest
            try:
                url = request.requestedUrl().toString()
            except Exception:  # pragma: no cover - defensive
                return
            try:
                user_initiated = bool(request.isUserInitiated())
            except Exception:  # pragma: no cover - defensive
                user_initiated = False
            decision = self._decide_new_window(url, user_initiated=user_initiated)
            self._dispatch(decision, fallback_url=url, user_initiated=user_initiated)

        def _make_interim(self):
            """Fallback new-window page for Qt without the signal above.

            ``createWindow`` receives no URL, so a throwaway page of the same
            class is handed back; its first main-frame navigation is caught in
            :meth:`_accept`, routed exactly like a ``newWindowRequested``
            (new tab / load-in-place / focus-shop, by this page's role), and
            the interim page then ``deleteLater()``s itself immediately — it
            is never mounted on the tab bar and never renders.  Scripted
            ``window.open`` cannot reach this path because the profile sets
            ``JavascriptCanOpenWindows`` to False — a real link click
            (``target="_blank"``) is what remains, hence ``user_initiated``.
            """
            try:
                profile = self.profile()
            except Exception:  # pragma: no cover - defensive
                return None
            page = type(self)(profile, self, policy=self._policy, hooks=dict(self._hooks))
            page._is_interim = True
            return page

        # -- subclass policy dispatch ---------------------------------------
        def _decide(
            self, url: str, *, is_main_frame: bool, navigation_type: str = ""
        ) -> NavigationDecision:  # pragma: no cover
            raise NotImplementedError

        def _decide_new_window(self, url: str, *, user_initiated: bool) -> NavigationDecision:  # pragma: no cover
            raise NotImplementedError

        def _hop_validator(self, url: str):  # pragma: no cover - overridden per role
            return None

        def _dispatch(
            self, decision: NavigationDecision, *, fallback_url: str, user_initiated: bool
        ) -> None:
            """Route one refusal/redirect decision to the window hooks.

            Gesture-less popups (both roles) are dropped *silently* — no
            tab, no navigation change, no notice: a page spamming
            ``window.open`` must not be able to spam the user's screen.
            """
            if decision.action == ACTION_OPEN_NEW_TAB:
                self._hook("on_open_new_tab", decision.url, user_initiated)
            elif decision.action == ACTION_LOAD_IN_TAB:
                self._hook("on_load_in_tab", decision.url)
            elif decision.action == ACTION_FOCUS_SHOP:
                self._hook("on_focus_shop", decision.url)
            elif not decision.allowed:
                if decision.reason == REASON_NO_GESTURE:
                    return  # silent drop
                self._hook("on_navigation_blocked", decision.url or fallback_url, decision.reason)

        def _accept(self, url, nav_type, is_main_frame) -> bool:
            text = url.toString() if hasattr(url, "toString") else str(url)
            if self._is_interim and is_main_frame:
                # URL captured from the throwaway page: route it by role,
                # then destroy the interim page right away, whatever the
                # outcome.  Never shown, never added to the tab bar.
                decision = self._decide_new_window(text, user_initiated=True)
                self._dispatch(decision, fallback_url=text, user_initiated=True)
                self._delete_soon()
                return False
            nav_name = _nav_type_name(nav_type)
            decision = self._decide(text, is_main_frame=bool(is_main_frame), navigation_type=nav_name)
            if decision.allowed:
                if is_main_frame and text != security.INTERNAL_BLANK_URL:
                    blocked = self._redirects.check(
                        text,
                        is_redirect=_nav_is_redirect(nav_type),
                        validator=lambda hop: self._hop_validator(hop),
                    )
                    if blocked:
                        self._hook("on_navigation_blocked", text, blocked)
                        return False
                return True
            self._dispatch(
                decision,
                fallback_url=text,
                user_initiated=_nav_is_user(nav_type),
            )
            return False

        def _delete_soon(self) -> None:
            """Destroy this (interim) page now; deferred to the event loop by Qt."""
            fn = getattr(self, "deleteLater", None)
            if callable(fn):
                try:
                    fn()
                except RuntimeError:  # pragma: no cover - already deleted
                    pass

        def _current_url_text(self) -> str:
            getter = getattr(self, "url", None)
            if callable(getter):
                try:
                    value = getter()
                    return value.toString() if hasattr(value, "toString") else str(value or "")
                except Exception:  # pragma: no cover - defensive
                    return ""
            return ""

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
                    on_error(REASON_TLS_ERROR)
                except Exception:  # pragma: no cover - defensive
                    pass
            self._hook("on_navigation_blocked", self._current_url_text(), REASON_TLS_ERROR)
            return False

        def _hook(self, name: str, *args) -> None:
            fn = self._hooks.get(name)
            if callable(fn):
                try:
                    fn(*args)
                except Exception:  # pragma: no cover - never break the page
                    pass

    class ShopPage(_BasePage):
        """Pinned shop tab.  Shop-origin navigation only; carries the bridge."""

        _role = ROLE_SHOP

        def _decide(
            self, url: str, *, is_main_frame: bool, navigation_type: str = ""
        ) -> NavigationDecision:
            return self._policy.decide_shop(
                url, is_main_frame=is_main_frame, navigation_type=navigation_type
            )

        def _decide_new_window(self, url: str, *, user_initiated: bool) -> NavigationDecision:
            return self._policy.decide_shop_new_window(url, user_initiated=user_initiated)

        def _hop_validator(self, url: str):
            # Every redirect hop re-runs the full main-frame validator.  The
            # shop origin itself is inside the effective allowlist, so
            # in-origin hops pass; an off-allowlist intermediary is cut.
            if url == security.INTERNAL_BLANK_URL:
                return None
            return self._policy._validate(url)

        def acceptNavigationRequest(self, url, nav_type, is_main_frame) -> bool:  # noqa: N802 - Qt API
            return self._accept(url, nav_type, is_main_frame)

        def createWindow(self, window_type):  # noqa: N802 - Qt API
            # With the signal wired there is nothing to create; without it,
            # hand back a throwaway page whose first navigation is routed to
            # a real tab.  Never a popup window, never the system browser.
            if self._has_new_window_signal:
                return None
            return self._make_interim()

    class ExternalPage(_BasePage):
        """Download tabs.  Context-scoped ``https`` only; no ``QWebChannel``."""

        _role = ROLE_DOWNLOAD

        def _decide(
            self, url: str, *, is_main_frame: bool, navigation_type: str = ""
        ) -> NavigationDecision:
            return self._policy.decide_external(
                url,
                is_main_frame=is_main_frame,
                navigation_type=navigation_type,
                initial_host=self._initial_host,
            )

        def _decide_new_window(self, url: str, *, user_initiated: bool) -> NavigationDecision:
            return self._policy.decide_external_new_window(
                url, user_initiated=user_initiated, initial_host=self._initial_host
            )

        def _hop_validator(self, url: str):
            # Redirect hops re-run the *context* validator: a hop to a third
            # domain, a wrong path, or an open-redirect parameter is cut
            # even when the click that started the chain was legitimate.
            return self._policy._context_validate(url, self._initial_host)

        def acceptNavigationRequest(self, url, nav_type, is_main_frame) -> bool:  # noqa: N802 - Qt API
            return self._accept(url, nav_type, is_main_frame)

        def createWindow(self, window_type):  # noqa: N802 - Qt API
            if self._has_new_window_signal:
                return None
            return self._make_interim()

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
    "ACTION_FOCUS_SHOP",
    "ACTION_LOAD_IN_TAB",
    "ACTION_NAVIGATE_IN_PLACE",
    "ACTION_OPEN_EXTERNAL",
    "ACTION_OPEN_IN_TAB2",
    "ACTION_OPEN_NEW_TAB",
    "BRIDGE_BOOTSTRAP_JS",
    "NavigationDecision",
    "NavigationPolicy",
    "REASON_AD_DOMAIN",
    "REASON_BAD_URL",
    "REASON_BRAND",
    "REASON_CONTEXT",
    "REASON_DOMAIN",
    "REASON_HOMOGRAPH",
    "REASON_JS_NAVIGATION",
    "REASON_NO_GESTURE",
    "REASON_OK",
    "REASON_OPEN_REDIRECT",
    "REASON_ORIGIN",
    "REASON_PATH",
    "REASON_PORT",
    "REASON_PRIVATE_HOST",
    "REASON_REDIRECT_LIMIT",
    "REASON_REDIRECT_LOOP",
    "REASON_SCHEME",
    "REASON_SHORTENER",
    "REASON_SUBFRAME",
    "REASON_THREAT",
    "REASON_TLS_ERROR",
    "REASON_TYPOSQUAT",
    "REASON_USERINFO",
    "ROLE_DOWNLOAD",
    "ROLE_SHOP",
    "RedirectTracker",
    "build_page_classes",
]
