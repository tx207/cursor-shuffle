"""The two isolated ``QWebEngineProfile`` objects, and the real engine kit.

===============================  ==========================================
Tab 1 — Shop                     Tab 2 — download page
===============================  ==========================================
named profile                    **off-the-record**
persistent cookies/storage       everything dropped when the tab closes
disk cache capped at 200 MB      no shared cache with Tab 1
has ``QWebChannel`` + bridge     **no** channel, **no** bridge
downloads refused                downloads allowed, via DownloadManager
===============================  ==========================================

The isolation is the point: a third-party download site never sees the shop's
cookies, storage or session token, and can never reach Python.
"""

from __future__ import annotations

from typing import Any

from . import config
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


def create_shop_profile(modules: Any):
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
    # Tab 1 never downloads anything: the shop API hands the actual file to
    # Tab 2, which is the only tab allowed to transfer bytes.
    try:
        profile.downloadRequested.connect(lambda request: _refuse_download(request))
    except (AttributeError, RuntimeError):  # pragma: no cover - defensive
        pass
    return profile


def create_external_profile(modules: Any):
    """Tab 2's off-the-record profile — no cookies, no cache, no storage."""
    QWebEngineProfile = modules.core.QWebEngineProfile
    # No storage name => off-the-record: nothing is written to disk and
    # everything disappears when the profile goes away.
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setHttpCacheMaximumSize(0)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoCookies)
    profile.setHttpUserAgent(_user_agent())
    configure_settings(profile.settings())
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

    def create_shop_profile(self) -> Any:
        return create_shop_profile(self._modules)

    def create_external_profile(self) -> Any:
        return create_external_profile(self._modules)

    def create_shop_view(self, profile: Any, parent: Any) -> Any:
        ShopPage, _ExternalPage = self._page_classes
        QWebEngineView = self._modules.widgets.QWebEngineView
        view = QWebEngineView(parent)
        page = ShopPage(profile, view, policy=self._policy, hooks={})
        view.setPage(page)
        return view

    def create_external_view(self, profile: Any, parent: Any) -> Any:
        _ShopPage, ExternalPage = self._page_classes
        QWebEngineView = self._modules.widgets.QWebEngineView
        view = QWebEngineView(parent)
        page = ExternalPage(profile, view, policy=self._policy, hooks={})
        view.setPage(page)
        return view


def safe_url_for_log(url: str) -> str:
    """Loggable URL (no query, no token) — used by the window's log lines."""
    return redact_url_for_log(url)


__all__ = [
    "SHOP_PROFILE_NAME",
    "RealWebEngineKit",
    "configure_settings",
    "create_external_profile",
    "create_shop_profile",
    "install_bridge_channel",
    "safe_url_for_log",
]
