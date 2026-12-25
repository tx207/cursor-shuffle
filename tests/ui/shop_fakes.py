"""Fake QtWebEngine objects for the Shop tab tests.

The build spec asks for the tab behaviour to be testable by mocking
``QWebEngineView`` / ``QWebEngineProfile`` / ``QWebEngineDownloadRequest`` so the
suite runs on a headless CI machine with no GPU.  QtWebEngine cannot even be
imported here (``PySide6-Essentials`` does not ship it), which makes these
fakes the only way to exercise the tab logic — and they double as the contract
the real engine has to satisfy.

The fakes are deliberately *Qt-free* plain objects, except for the signals the
window connects to, which are real ``QtCore`` signals so the wiring is genuinely
exercised.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl, Signal
from PySide6.QtWidgets import QWidget


#: Ordered log of every ``deleteLater()`` on a fake engine object.  The spec
#: requires the view and its page to be destroyed *before* the profile, and this
#: is what lets a test prove that ordering instead of trusting it.
TEARDOWN_LOG: list[str] = []


def reset_teardown_log() -> None:
    TEARDOWN_LOG.clear()


class FakeSignal:
    """Minimal stand-in for a bound Qt signal."""

    def __init__(self) -> None:
        self._slots: list[Any] = []

    def connect(self, slot: Any) -> None:
        self._slots.append(slot)

    def disconnect(self, slot: Any = None) -> None:
        if slot is None:
            self._slots.clear()
        elif slot in self._slots:
            self._slots.remove(slot)

    def emit(self, *args: Any) -> None:
        for slot in list(self._slots):
            slot(*args)

    def count(self) -> int:
        return len(self._slots)


class _FakeScript:
    """Minimal stand-in for a ``QWebEngineScript`` (name is what tests read)."""

    def __init__(self, name: str = "") -> None:
        self._name = name

    def name(self) -> str:
        return self._name

    def setName(self, value: str) -> None:  # noqa: N802 - Qt API
        self._name = value


class _FakeProfileScriptCollection:
    """Stand-in for ``QWebEngineScriptCollection`` on a profile."""

    def __init__(self, profile: "FakeProfile") -> None:
        self._profile = profile

    def insert(self, script) -> None:
        self._profile.installed_scripts.append(script)

    def find(self, name: str):
        return [s for s in self._profile.installed_scripts if getattr(s, "_name", "") == name or (callable(getattr(s, "name", None)) and s.name() == name)]

    def toList(self):  # noqa: N802 - Qt API
        return list(self._profile.installed_scripts)


class FakeProfile:
    """Stands in for ``QWebEngineProfile``."""

    _counter = 0

    def __init__(self, name: str = "") -> None:
        FakeProfile._counter += 1
        self.name = name
        self.off_the_record = not name
        self.settings_applied: list[tuple[str, bool]] = []
        self.downloadRequested = FakeSignal()
        self.downloads_refused = 0
        self.deleted = False
        self.index = FakeProfile._counter
        self.cache_type = None
        self.cache_max = None
        self.cookies_policy = None
        self.storage_path = None
        self.url_interceptor = None
        self.installed_scripts: list = []

    def scripts(self):
        return _FakeProfileScriptCollection(self)

    def script_names(self) -> list[str]:
        names = []
        for script in self.installed_scripts:
            raw = getattr(script, "_name", None)
            names.append(raw if isinstance(raw, str) else str(getattr(script, "name", "")))
        return names

    def settings(self):
        return _FakeSettings(self)

    def setHttpCacheType(self, value) -> None:
        self.cache_type = value

    def setHttpCacheMaximumSize(self, value) -> None:
        self.cache_max = value

    def setPersistentCookiesPolicy(self, value) -> None:
        self.cookies_policy = value

    def setPersistentStoragePath(self, value) -> None:
        self.storage_path = value

    def setCachePath(self, value) -> None:
        self.cache_path = value

    def setHttpUserAgent(self, value) -> None:
        self.user_agent = value

    def setUrlRequestInterceptor(self, interceptor) -> None:  # noqa: N802 - Qt API
        self.url_interceptor = interceptor

    def trigger_download(self, request: Any) -> None:
        self.downloadRequested.emit(request)

    def deleteLater(self) -> None:
        self.deleted = True
        TEARDOWN_LOG.append(f"profile:{self.name or 'off-the-record'}#{self.index}")


class _FakeSettings:
    class WebAttribute:
        pass

    def __init__(self, profile: FakeProfile) -> None:
        self._profile = profile

    def setAttribute(self, attribute, value) -> None:
        self._profile.settings_applied.append((str(attribute), bool(value)))


class FakePage:
    """Stands in for ``QWebEnginePage``."""

    def __init__(self, profile: FakeProfile) -> None:
        self.profile = profile
        self.channel: Any = None
        self.scripts: list[str] = []
        self.deleted = False
        self.feature_permissions: list[Any] = []
        self.hooks: dict[str, Any] = {}
        self.nav_role = ""
        self.nav_initial_host = ""

    def set_hooks(self, hooks) -> None:
        if hooks:
            self.hooks.update(hooks)

    def set_nav_context(self, role, initial_host) -> None:  # noqa: N802 - mirrors _BasePage
        self.nav_role = role
        self.nav_initial_host = initial_host

    def setWebChannel(self, channel) -> None:
        self.channel = channel

    def scripts(self):  # noqa: F811 - deliberate, mirrors the Qt name
        return _FakeScriptCollection(self)

    def setFeaturePermission(self, origin, feature, policy) -> None:
        self.feature_permissions.append((origin, feature, policy))

    def deleteLater(self) -> None:
        self.deleted = True
        TEARDOWN_LOG.append("page")


class _FakeScriptCollection:
    def __init__(self, page: FakePage) -> None:
        self._page = page

    def insert(self, script) -> None:
        self._page.scripts.append(getattr(script, "name", "script"))


class FakeWebView(QWidget):
    """Stands in for ``QWebEngineView``.

    ``QWebEngineView`` *is* a ``QWidget``, so this fake is one too: that way the
    real ``QStackedWidget`` accepts it and the signal wiring (``urlChanged``,
    ``loadFinished``, …) is exercised exactly as it is with the real class.
    """

    urlChanged = Signal("QVariant")
    loadProgress = Signal(int)
    loadFinished = Signal(bool)
    titleChanged = Signal(str)
    renderProcessTerminated = Signal("QVariant", int)

    def __init__(self, profile: FakeProfile, parent: Any = None, hooks: Any = None) -> None:
        super().__init__(parent if isinstance(parent, QWidget) else None)
        self.profile = profile
        self.parent_widget = parent
        self._page = FakePage(profile)
        if hooks:
            self._page.set_hooks(hooks)
        self.loaded: list[str] = []
        self.stopped = 0
        self.back_calls = 0
        self.forward_calls = 0
        self.reload_calls = 0
        self.deleted = False
        self.current_url = QUrl("about:blank")
        #: Every view gets a unique id so tests can prove Tab 2 was reused.
        self.view_id = FakeWebView._next_id()
        FakeWebView.created.append(self)

    created: list["FakeWebView"] = []
    _id = 0

    @classmethod
    def _next_id(cls) -> int:
        cls._id += 1
        return cls._id

    @classmethod
    def reset(cls) -> None:
        cls.created = []
        cls._id = 0

    # -- Qt-ish API used by ShopWindow -----------------------------------
    def page(self) -> FakePage:
        return self._page

    def setPage(self, page) -> None:
        self._page = page

    def setUrl(self, url) -> None:  # noqa: N802 - Qt API
        text = url.toString() if hasattr(url, "toString") else str(url)
        self.current_url = url if hasattr(url, "toString") else QUrl(text)
        self.loaded.append(text)
        self.urlChanged.emit(self.current_url)

    def url(self) -> QUrl:
        return self.current_url

    def stop(self) -> None:
        self.stopped += 1

    def back(self) -> None:
        self.back_calls += 1

    def forward(self) -> None:
        self.forward_calls += 1

    def reload(self) -> None:
        self.reload_calls += 1

    def finish_load(self, ok: bool = True) -> None:
        self.loadFinished.emit(ok)

    def deleteLater(self) -> None:
        self.deleted = True
        TEARDOWN_LOG.append(f"view#{self.view_id}")
        self._page.deleteLater()


class FakeWebEngineKit:
    """A :class:`WebEngineKit` that records what it was asked to build."""

    def __init__(self) -> None:
        self.shop_profiles: list[FakeProfile] = []
        self.external_profiles: list[FakeProfile] = []
        self.shop_views: list[FakeWebView] = []
        self.external_views: list[FakeWebView] = []

    def create_shop_profile(self) -> FakeProfile:
        profile = FakeProfile("cursor-shuffle-shop")
        self.shop_profiles.append(profile)
        return profile

    def create_external_profile(self) -> FakeProfile:
        profile = FakeProfile("")  # no name => off-the-record
        # Mirror RealWebEngineKit: download-tab profiles carry the cosmetic
        # DOM-filter script (ApplicationWorld); the shop profile never does.
        try:
            from cursor_shuffle.ui.shop.profiles import DOWNLOAD_FILTER_SCRIPT_NAME

            profile.scripts().insert(_FakeScript(DOWNLOAD_FILTER_SCRIPT_NAME))
        except Exception:  # pragma: no cover - fakes stay usable without the shop package
            pass
        self.external_profiles.append(profile)
        return profile

    def create_shop_view(self, profile, parent, hooks=None) -> FakeWebView:
        view = FakeWebView(profile, parent, hooks=hooks)
        self.shop_views.append(view)
        return view

    def create_external_view(self, profile, parent, hooks=None) -> FakeWebView:
        view = FakeWebView(profile, parent, hooks=hooks)
        self.external_views.append(view)
        return view

    def drain_blocked_events(self):
        return []


class FakeDownloadRequest:
    """Stands in for ``QWebEngineDownloadRequest``."""

    class _State:
        def __init__(self, name: str) -> None:
            self.name = name

        def __str__(self) -> str:  # pragma: no cover - debug helper
            return self.name

    def __init__(
        self,
        url: str = "https://cursor-shuffle-api.tx207xa.workers.dev/files/pack.zip",
        filename: str = "pack.zip",
        *,
        page_url: str = "https://cursor-shuffle-api.tx207xa.workers.dev/packs/neon-cursor",
        total: int = 1024,
        state: str = "DownloadRequested",
    ) -> None:
        self.url = url
        self.pageUrl = page_url
        self.downloadFileName = filename
        self.totalBytes = total
        self.receivedBytes = 0
        self.state = FakeDownloadRequest._State(state)
        self.accepted = False
        self.cancelled = False
        self.directory = ""
        self.file_name = ""
        self.receivedBytesChanged = FakeSignal()
        self.stateChanged = FakeSignal()

    def setDownloadDirectory(self, value: str) -> None:  # noqa: N802 - Qt API
        self.directory = value

    def setDownloadFileName(self, value: str) -> None:  # noqa: N802 - Qt API
        self.file_name = value

    def accept(self) -> None:
        self.accepted = True

    def cancel(self) -> None:
        self.cancelled = True
        self.state = FakeDownloadRequest._State("DownloadCancelled")

    def setPath(self, value: str) -> None:
        self.directory = str(Path(value).parent)
        self.file_name = Path(value).name

    def write_part_file(self, data: bytes) -> Path:
        """Simulate the engine having written the ``.part`` file."""
        target = Path(self.directory) / self.file_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def complete(self, data: bytes) -> Path:
        """Write the payload and flip the state to completed."""
        path = self.write_part_file(data)
        self.receivedBytes = self.totalBytes = len(data)
        self.state = FakeDownloadRequest._State("DownloadCompleted")
        self.receivedBytesChanged.emit()
        self.stateChanged.emit(self.state)
        return path


class FakeHost:
    """The app hooks ``ShopBridge`` calls into."""

    def __init__(self) -> None:
        self.installed: list[str] = ["neon-cursor", "ocean-pack"]
        self.active: str | None = "neon-cursor"
        self.theme = "dark"
        self.page_url = "https://cursor-shuffle-api.tx207xa.workers.dev/"
        self.block_reason = ""
        self.opened_pages: list[tuple[str, str, str]] = []
        self.opened_external: list[str] = []
        self.applied: list[str] = []
        self.bagged: list[str] = []
        self.cancelled: list[str] = []
        self.allow_tab2 = True
        self.allow_external = True
        #: Role the bridge attributes calls to (shop tab by default).
        self.tab_role = "shop"

    def app_state(self) -> dict[str, Any]:
        return {"theme": self.theme}

    def theme_name(self) -> str:
        return self.theme

    def installed_pack_ids(self) -> list[str]:
        return list(self.installed)

    def active_pack_id(self) -> str | None:
        return self.active

    def downloads_snapshot(self) -> list[dict[str, Any]]:
        return []

    def current_page_url(self) -> str:
        return self.page_url

    def current_tab_role(self) -> str:
        return self.tab_role

    def open_download_page(self, pack_id: str, url: str, title: str = "") -> bool:
        if not self.allow_tab2:
            return False
        self.opened_pages.append((pack_id, url, title))
        return True

    def open_external(self, url: str) -> bool:
        if not self.allow_external:
            return False
        self.opened_external.append(url)
        return True

    def last_block_reason(self) -> str:
        return self.block_reason

    def apply_pack(self, pack_id: str) -> bool:
        self.applied.append(pack_id)
        return True

    def add_to_shuffle_bag(self, pack_id: str) -> bool:
        self.bagged.append(pack_id)
        return True

    def cancel_download(self, download_id: str) -> bool:
        self.cancelled.append(download_id)
        return True
