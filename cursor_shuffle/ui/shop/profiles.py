"""The isolated ``QWebEngineProfile`` objects, and the real engine kit.

===============================  ==========================================
Pinned shop tab                  External tabs (one profile each)
===============================  ==========================================
named profile                    **off-the-record**
persistent cookies/storage       everything dropped when the tab closes
disk cache capped at 200 MB      no shared cache with any other tab
has ``QWebChannel`` + bridge     **no** channel, **no** bridge
downloads refused                downloads allowed, via DownloadManager
===============================  ==========================================

The isolation is the point: an external page never sees the shop's cookies,
storage or session token, and can never reach Python.  Every profile also
carries the same URL request interceptor (Layer 2: ad/tracker blocking,
``Ping`` beacons refused, third-party sub-frames confined to the allowlists);
see :func:`build_interceptor`.

Download tabs get one more layer: a cosmetic DOM filter script injected in
the ``ApplicationWorld`` (see :func:`build_download_filter_script`).  It is a
UX helper only — it hides fake download buttons and click-hijack overlays and
strips ``<meta refresh>`` tags pointing off-scope.  The security decisions
remain where they belong: in Python, in the navigation policy and the
request interceptor above.
"""

from __future__ import annotations

from typing import Any

from . import config, security
from .pages import BRIDGE_BOOTSTRAP_JS, NavigationPolicy, build_page_classes
from .security import redact_url_for_log

#: Storage name of Tab 1's persistent profile.
SHOP_PROFILE_NAME = "cursor-shuffle-shop"


def configure_settings(settings: Any, *, allow_remote_content_in_local: bool = False) -> None:
    """Apply the WebEngine settings the spec asks to tighten.

    Local content must not be able to reach remote URLs, and nothing that could
    be used to escape the sandbox is turned on.  Each setting is applied
    defensively: the exact enum names move between Qt releases, and a missing
    one must degrade, not raise.
    """
    attempts = (
        # Never let a local/file document fetch remote URLs.
        ("LocalContentCanAccessRemoteUrls", allow_remote_content_in_local),
        ("LocalContentCanAccessFileUrls", False),
        # The Shop needs none of these; off removes attack surface.
        ("JavascriptCanOpenWindows", False),
        ("JavascriptCanAccessClipboard", False),
        ("JavascriptCanPaste", False),
        ("AllowWindowActivationFromJavaScript", False),
        ("ScreenCaptureEnabled", False),
        ("WebGLEnabled", False),
        ("Accelerated2dCanvasEnabled", False),
        ("PluginsEnabled", False),
        ("PdfViewerEnabled", False),
        ("AllowRunningInsecureContent", False),
        ("FullScreenSupportEnabled", False),
        ("ErrorPageEnabled", False),
        ("NavigateOnDropEnabled", False),
        ("ScrollAnimatorEnabled", True),
    )
    for name, value in attempts:
        attribute = getattr(type(settings), name, None)
        if attribute is None:
            # Try the enum on the settings object itself (Qt6 exposes them so).
            attribute = getattr(settings.WebAttribute, name, None) if hasattr(settings, "WebAttribute") else None
        if attribute is None:
            continue
        try:
            settings.setAttribute(attribute, value)
        except (TypeError, RuntimeError):  # pragma: no cover - Qt version drift
            continue


def build_interceptor(modules: Any, *, events: list | None = None):
    """A ``QWebEngineUrlRequestInterceptor`` enforcing the request policy.

    Layer 2 of the anti-ad/anti-scam defences.  The pure decision lives in
    :func:`security.evaluate_request_filter` (Qt-free, unit-tested):

    * ``Ping`` tracking beacons are always blocked;
    * third-party ``SubFrame`` requests are blocked unless the host is on the
      shop / download / CDN allowlists;
    * ``Script``/XHR/etc. from ad/tracker/popunder domains, IP-literal and
      private hosts, link shorteners and non-``https`` schemes are blocked,
      while ordinary CSS/font/image CDN assets still load;
    * ``MainFrame`` requests are deferred to the navigation policy, which
      can explain a refusal to the user.

    Domain matching is a suffix-set walk on dot boundaries (see
    ``security._suffix_match``) — fully offline, no third-party API is ever
    consulted about the user's history.  Blocked requests are appended to
    ``events`` as ``(url, reason, resource_type)`` for the window to
    surface — the interceptor itself may run off the GUI thread, so it never
    touches widgets directly.
    """
    QWebEngineUrlRequestInterceptor = modules.core.QWebEngineUrlRequestInterceptor

    class _ShopRequestInterceptor(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info) -> None:  # noqa: N802 - Qt API
            try:
                url = info.requestUrl().toString()
                resource = info.resourceType()
                kind = str(getattr(resource, "name", resource))
                first_party = ""
                try:
                    first_party = info.firstPartyUrl().toString()
                except Exception:  # pragma: no cover - defensive
                    first_party = ""
            except Exception:  # pragma: no cover - malformed request object
                return
            verdict = security.evaluate_request_filter(url, kind, first_party)
            if verdict.allowed:
                return
            try:
                info.block(True)
            except Exception:  # pragma: no cover - defensive
                pass
            if events is not None:
                events.append((url, verdict.reason, kind))

    return _ShopRequestInterceptor()


# ---------------------------------------------------------------------------
# Layer 3 (cosmetic): DOM filter for download tabs, ApplicationWorld only
# ---------------------------------------------------------------------------
#: Name of the injected download-tab filter script (profile-level).
DOWNLOAD_FILTER_SCRIPT_NAME = "cursor-shuffle-download-filter"


def download_filter_js() -> str:
    """JavaScript source of the download-tab cosmetic filter.

    Removes ``<meta http-equiv="refresh">`` tags pointing outside the
    allowlists, deletes blocked-ad iframes, hides transparent fullscreen
    click-hijack overlays, and best-effort neutralises ``beforeunload``
    scare dialogs.  This is a UX layer only: the *security* decisions are
    made in Python by ``NavigationPolicy`` + the request interceptor, which
    see every navigation and request whether or not this script runs.
    """
    import json

    allowed = sorted({
        *(security.normalize_host(d) for d in config.SHOP_ORIGIN_DOMAINS),
        *(security.normalize_host(d) for d in config.DOWNLOAD_HOST_ALLOWLIST),
        *(security.normalize_host(d) for d in config.DOWNLOAD_CDN_ALLOWLIST),
    })
    blocked = sorted({security.normalize_host(d) for d in config.BLOCKED_AD_DOMAINS})
    return (
        "(function () {\n"
        "  'use strict';\n"
        f"  var ALLOWED = {json.dumps(allowed)};\n"
        f"  var BLOCKED = {json.dumps(blocked)};\n"
        "  function hostOf(u) {\n"
        "    try { return new URL(u, location.href).hostname.toLowerCase(); }\n"
        "    catch (e) { return ''; }\n"
        "  }\n"
        "  function suffixMatch(h, list) {\n"
        "    for (var i = 0; i < list.length; i++) {\n"
        "      var d = list[i];\n"
        "      if (h === d || h.slice(-(d.length + 1)) === '.' + d) { return true; }\n"
        "    }\n"
        "    return false;\n"
        "  }\n"
        "  function urlAllowed(u) {\n"
        "    var h = hostOf(u);\n"
        "    if (!h) { return true; }\n"
        "    if (suffixMatch(h, BLOCKED)) { return false; }\n"
        "    return suffixMatch(h, ALLOWED);\n"
        "  }\n"
        "  function cleanMeta() {\n"
        "    var metas = document.querySelectorAll('meta[http-equiv=\"refresh\"]');\n"
        "    for (var i = 0; i < metas.length; i++) {\n"
        "      var m = metas[i].getAttribute('content') || '';\n"
        "      var hit = m.match(/url\\s*=\\s*(.+)/i);\n"
        "      if (hit) {\n"
        "        var target = hit[1].replace(/^[\"']|[\"']$/g, '');\n"
        "        if (!urlAllowed(target)) { metas[i].remove(); }\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  function cleanFrames() {\n"
        "    var frames = document.querySelectorAll('iframe');\n"
        "    for (var i = 0; i < frames.length; i++) {\n"
        "      var src = frames[i].getAttribute('src') || '';\n"
        "      if (src && !urlAllowed(src)) { frames[i].remove(); }\n"
        "    }\n"
        "  }\n"
        "  var lastOverlayScan = 0;\n"
        "  function cleanOverlays() {\n"
        "    var now = Date.now();\n"
        "    if (now - lastOverlayScan < 500) { return; }\n"
        "    lastOverlayScan = now;\n"
        "    var els = document.querySelectorAll('div, section, aside, span');\n"
        "    var vw = window.innerWidth || 1, vh = window.innerHeight || 1;\n"
        "    for (var i = 0; i < els.length; i++) {\n"
        "      var el = els[i];\n"
        "      var style = window.getComputedStyle(el);\n"
        "      if (style.position !== 'fixed' && style.position !== 'absolute') { continue; }\n"
        "      var z = parseInt(style.zIndex, 10);\n"
        "      if (!(z >= 9999)) { continue; }\n"
        "      var opacity = parseFloat(style.opacity);\n"
        "      var rect = el.getBoundingClientRect();\n"
        "      var covers = rect.width >= vw * 0.9 && rect.height >= vh * 0.9;\n"
        "      if (covers && (opacity < 0.25 || style.visibility === 'hidden')) {\n"
        "        el.style.setProperty('display', 'none', 'important');\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  function clean() { cleanMeta(); cleanFrames(); cleanOverlays(); }\n"
        "  try {\n"
        "    Object.defineProperty(window, 'onbeforeunload', {\n"
        "      configurable: true,\n"
        "      get: function () { return null; },\n"
        "      set: function () {}\n"
        "    });\n"
        "  } catch (e) {}\n"
        "  window.addEventListener('beforeunload', function (e) {\n"
        "    e.preventDefault();\n"
        "    e.stopImmediatePropagation();\n"
        "  }, true);\n"
        "  function start() {\n"
        "    clean();\n"
        "    var target = document.documentElement || document;\n"
        "    if (target && window.MutationObserver) {\n"
        "      var observer = new MutationObserver(function () { clean(); });\n"
        "      observer.observe(target, {\n"
        "        childList: true, subtree: true, attributes: true,\n"
        "        attributeFilter: ['http-equiv', 'content', 'src', 'style', 'class']\n"
        "      });\n"
        "    }\n"
        "  }\n"
        "  if (document.readyState === 'loading') {\n"
        "    document.addEventListener('DOMContentLoaded', start);\n"
        "  } else { start(); }\n"
        "})();\n"
    )


def build_download_filter_script(modules: Any):
    """The cosmetic filter as a ``QWebEngineScript`` in the ApplicationWorld.

    Injected at document creation on download tabs only, never connected to
    the bridge.  ``ApplicationWorld`` keeps it out of the page's own script
    world: the page cannot remove it, and it cannot touch Python either.
    """
    QWebEngineScript = modules.core.QWebEngineScript
    script = QWebEngineScript()
    script.setName(DOWNLOAD_FILTER_SCRIPT_NAME)
    script.setSourceCode(download_filter_js())
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld)
    script.setRunsOnSubFrames(True)
    return script


def install_download_filter(modules: Any, profile: Any) -> bool:
    """Install the cosmetic filter on one (download-tab) profile, once."""
    scripts_of = getattr(profile, "scripts", None)
    if not callable(scripts_of):
        return False
    try:
        collection = scripts_of()
        finder = getattr(collection, "find", None)
        if callable(finder) and finder(DOWNLOAD_FILTER_SCRIPT_NAME):
            return True  # already installed on this profile
        collection.insert(build_download_filter_script(modules))
        return True
    except (AttributeError, RuntimeError, TypeError):  # pragma: no cover - engine drift / fakes without scripts
        return False


def _attach_interceptor(profile: Any, interceptor: Any) -> None:
    if interceptor is None:
        return
    setter = getattr(profile, "setUrlRequestInterceptor", None)
    if callable(setter):
        try:
            setter(interceptor)
        except (RuntimeError, TypeError):  # pragma: no cover - Qt version drift
            pass


def create_shop_profile(modules: Any, *, interceptor: Any = None):
    """Tab 1's named, persistent profile with a capped disk cache."""
    QWebEngineProfile = modules.core.QWebEngineProfile
    profile = QWebEngineProfile(SHOP_PROFILE_NAME)

    storage_root = config.web_profile_dir()
    cache_root = storage_root / "cache"
    try:
        storage_root.mkdir(parents=True, exist_ok=True)
        cache_root.mkdir(parents=True, exist_ok=True)
        profile.setPersistentStoragePath(str(storage_root / "storage"))
        profile.setCachePath(str(cache_root))
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies
        )
        # Hard cap from config: 200 MB.
        profile.setHttpCacheMaximumSize(config.MAX_DISK_CACHE_BYTES)
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    except OSError:  # pragma: no cover - unwritable config dir
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setHttpUserAgent(_user_agent())
    configure_settings(profile.settings())
    _attach_interceptor(profile, interceptor)
    # Tab 1 never downloads anything: the shop API hands the actual file to
    # the external tabs, which are the only ones allowed to transfer bytes.
    try:
        profile.downloadRequested.connect(lambda request: _refuse_download(request))
    except (AttributeError, RuntimeError):  # pragma: no cover - defensive
        pass
    return profile


def create_external_profile(modules: Any, *, interceptor: Any = None):
    """An external tab's off-the-record profile — no cookies, cache or storage.

    One profile per external tab: tabs never share cookies or storage with
    each other or with the pinned shop tab, and everything disappears when
    the tab (and then the profile) is destroyed.
    """
    QWebEngineProfile = modules.core.QWebEngineProfile
    # No storage name => off-the-record: nothing is written to disk and
    # everything disappears when the profile goes away.
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setHttpCacheMaximumSize(0)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoCookies)
    profile.setHttpUserAgent(_user_agent())
    configure_settings(profile.settings())
    _attach_interceptor(profile, interceptor)
    # Layer 3 (cosmetic): download tabs only — the shop profile never gets it.
    install_download_filter(modules, profile)
    return profile


def _refuse_download(request: Any) -> None:
    """Tab 1 refuses every download request outright."""
    cancel = getattr(request, "cancel", None)
    if callable(cancel):
        try:
            cancel()
        except Exception:  # pragma: no cover - defensive
            pass


def _user_agent() -> str:
    """A plain, honest user agent carrying the app name and version."""
    from ... import APP_NAME, APP_VERSION

    return f"{APP_NAME.replace(' ', '')}/{APP_VERSION}"


def install_bridge_channel(modules: Any, page: Any, bridge: Any) -> Any:
    """Register ``bridge`` as ``shopBridge`` on Tab 1's channel.

    Returns the channel so the caller can keep (and later destroy) it.  This is
    only ever called for Tab 1.
    """
    QWebChannel = modules.channel.QWebChannel
    script_collection = page.scripts()

    channel = QWebChannel(page)
    channel.registerObject("shopBridge", bridge)
    page.setWebChannel(channel)

    scripts = modules.core.QWebEngineScriptCollection
    QWebEngineScript = modules.core.QWebEngineScript
    del scripts  # only QWebEngineScript is needed

    def _inject(source: str, name: str) -> None:
        script = QWebEngineScript()
        script.setName(name)
        script.setSourceCode(source)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        script_collection.insert(script)

    # qwebchannel.js comes from Qt's own resource, so the page never has to
    # load a qrc:// URL over https.
    try:
        from PySide6.QtCore import QFile, QIODevice

        handle = QFile(":/qtwebchannel/qwebchannel.js")
        if handle.open(QIODevice.OpenModeFlag.ReadOnly):
            source = bytes(handle.readAll()).decode("utf-8", errors="replace")
            handle.close()
            if source:
                _inject(source, "qwebchannel.js")
    except (ImportError, OSError, RuntimeError):  # pragma: no cover - defensive
        pass
    _inject(BRIDGE_BOOTSTRAP_JS, "shop-bridge-bootstrap")
    return channel


class RealWebEngineKit:
    """The real :class:`~.webengine.WebEngineKit` implementation."""

    def __init__(self, modules: Any, *, policy: NavigationPolicy | None = None) -> None:
        self._modules = modules
        self._policy = policy or NavigationPolicy()
        self._page_classes = build_page_classes(modules)
        # Offline threat snapshot, if one is configured locally (never fetched).
        if config.THREAT_SNAPSHOT_PATH:
            security.load_threat_snapshot_file(config.THREAT_SNAPSHOT_PATH)
        # Blocked sub-resource requests, drained by the window on the GUI
        # thread (the interceptor itself must stay thread-agnostic).
        self._blocked_events: list[tuple[str, str, str]] = []
        try:
            self._interceptor = build_interceptor(modules, events=self._blocked_events)
        except (AttributeError, TypeError):  # pragma: no cover - Qt version drift
            self._interceptor = None

    def drain_blocked_events(self) -> list[tuple[str, str, str]]:
        """Return and clear the interceptor's blocked-request events."""
        events, self._blocked_events = self._blocked_events, []
        return events

    def create_shop_profile(self) -> Any:
        return create_shop_profile(self._modules, interceptor=self._interceptor)

    def create_external_profile(self) -> Any:
        return create_external_profile(self._modules, interceptor=self._interceptor)

    def create_shop_view(self, profile: Any, parent: Any, hooks: Any = None) -> Any:
        ShopPage, _ExternalPage = self._page_classes
        QWebEngineView = self._modules.widgets.QWebEngineView
        view = QWebEngineView(parent)
        page = ShopPage(profile, view, policy=self._policy, hooks=dict(hooks or {}))
        view.setPage(page)
        return view

    def create_external_view(self, profile: Any, parent: Any, hooks: Any = None) -> Any:
        _ShopPage, ExternalPage = self._page_classes
        QWebEngineView = self._modules.widgets.QWebEngineView
        view = QWebEngineView(parent)
        page = ExternalPage(profile, view, policy=self._policy, hooks=dict(hooks or {}))
        view.setPage(page)
        return view


def safe_url_for_log(url: str) -> str:
    """Loggable URL (no query, no token) — used by the window's log lines."""
    return redact_url_for_log(url)


__all__ = [
    "DOWNLOAD_FILTER_SCRIPT_NAME",
    "SHOP_PROFILE_NAME",
    "RealWebEngineKit",
    "build_download_filter_script",
    "build_interceptor",
    "configure_settings",
    "create_external_profile",
    "create_shop_profile",
    "download_filter_js",
    "install_bridge_channel",
    "install_download_filter",
    "safe_url_for_log",
]
