"""``ShopWindow`` — the Shop tab: a Chrome-style 2-tab browser inside the app.

Layout
------
``QTabBar`` (self-drawn, dark-theme aware) above a ``QStackedWidget`` holding
**at most two** web views:

* **Tab 1 — Shop.**  Fixed, no close button.  Named persistent profile with a
  200 MB disk cache.  Carries the ``QWebChannel`` and ``ShopBridge``.  May only
  navigate within the shop origin.
* **Tab 2 — download page.**  Created on demand, one at most, closable.
  Off-the-record profile, **no bridge**.  Any ``https`` URL.

There is no code path that creates a third tab: :data:`MAX_TABS` is enforced in
:meth:`ShopWindow.open_download_page`, which re-targets the existing Tab 2
instead.  Downloading from a different pack while Tab 2 is open reuses the tab
and leaves any running download alone.

Qt object lifetime
------------------
When Tab 2 closes, and again when the Shop window closes, the view and its page
are destroyed **before** the profile they were using, and every signal
connection is dropped first.  Getting that order wrong is what causes
"use-after-free" crashes in QtWebEngine on Windows.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.i18n import tr as tr_key
from ..theme import tokens
from . import config, security
from .bridge import ShopBridge
from .downloads import DownloadManager, STATE_DOWNLOADING
from .host import ShopHostAdapter
from .pages import NavigationPolicy
from .steam_auth import STATUS_FAILED, STATUS_OK, STATUS_PENDING, AuthProviderBase
from .webengine import (
    WebEngineKit,
    default_open_external,
    get_web_engine,
    webengine_unavailable_summary,
)

#: Hard cap.  Tab 0 is the shop, tab 1 is the single external download page.
MAX_TABS = 2
TAB_SHOP = 0
TAB_EXTERNAL = 1

#: Tab 1's stack pages.
PAGE_WEB = 0
PAGE_STATUS = 1


class _StatusScreen(QWidget):
    """Native screen shown instead of the web view (offline / auth failed)."""

    retryRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shopStatusScreen")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(12)

        self.title_label = QLabel("")
        self.title_label.setObjectName("stateTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.detail_label = QLabel("")
        self.detail_label.setObjectName("mutedText")
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)

        self.retry_button = QPushButton("")
        self.retry_button.setObjectName("primaryButton")
        self.retry_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_button.clicked.connect(self.retryRequested.emit)
        layout.addWidget(self.retry_button, alignment=Qt.AlignmentFlag.AlignCenter)

    def set_texts(self, title: str, detail: str, retry: str) -> None:
        self.title_label.setText(title)
        self.detail_label.setText(detail)
        self.retry_button.setText(retry)


class _FallbackScreen(QWidget):
    """Shown when ``PySide6.QtWebEngineWidgets`` cannot be imported.

    The app must never crash because the web engine is missing — and that is
    exactly the public GitHub build, which ships without QtWebEngine and
    without any shop code.  This screen keeps the author's credits and links
    reachable through the system browser.
    """

    def __init__(self, *, open_external: Callable[[str], bool], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shopFallbackScreen")
        self._open_external = open_external

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(12)

        self.title_label = QLabel("")
        self.title_label.setObjectName("stateTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.detail_label = QLabel("")
        self.detail_label.setObjectName("mutedText")
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.shop_button = QPushButton("")
        self.shop_button.setObjectName("primaryButton")
        self.shop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shop_button.clicked.connect(lambda: self._open_external(config.STEAM_STORE_URL))
        row.addWidget(self.shop_button)

        self.x_button = QPushButton("")
        self.x_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.x_button.clicked.connect(lambda: self._open_external(config.BLZ_X_URL))
        row.addWidget(self.x_button)

        self.kofi_button = QPushButton("")
        self.kofi_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.kofi_button.clicked.connect(lambda: self._open_external(config.BLZ_KOFI_URL))
        row.addWidget(self.kofi_button)
        layout.addLayout(row)

        self.reason_label = QLabel("")
        self.reason_label.setObjectName("mutedText")
        self.reason_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reason_label.setWordWrap(True)
        layout.addWidget(self.reason_label)

        self.retranslate()

    def retranslate(self) -> None:
        self.title_label.setText(tr_key("shop_fallback_title"))
        self.detail_label.setText(tr_key("shop_fallback_detail"))
        self.shop_button.setText(tr_key("shop_open_steam"))
        self.x_button.setText("@BLZ_pixel")
        self.kofi_button.setText(tr_key("shop_support_kofi"))
        # Short and friendly on purpose: the raw loader error contains an
        # absolute path and means nothing to the person reading it.
        self.reason_label.setText(webengine_unavailable_summary())


class ShopTabBar(QWidget):
    """Self-drawn Chrome-style tab strip, hard-capped at two tabs.

    Drawn from ``tokens.palette()`` so it follows the app's dark/light/cute
    appearances instead of looking like a stock Qt tab bar.
    """

    currentChanged = Signal(int)
    closeRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shopTabBar")
        self.setFixedHeight(38)
        self._tabs: list[dict[str, Any]] = []
        self._current = 0
        self._hovered_close = -1
        self.setMouseTracking(True)

    # -- model -------------------------------------------------------------
    def count(self) -> int:
        return len(self._tabs)

    def add_tab(self, title: str, *, closable: bool) -> int:
        """Append a tab.  Refuses to create a third one — returns ``-1``."""
        if len(self._tabs) >= MAX_TABS:
            return -1
        self._tabs.append({"title": title, "closable": bool(closable)})
        self.update()
        return len(self._tabs) - 1

    def set_tab_text(self, index: int, title: str) -> None:
        if 0 <= index < len(self._tabs):
            self._tabs[index]["title"] = title
            self.update()

    def remove_tab(self, index: int) -> None:
        if 0 <= index < len(self._tabs) and self._tabs[index]["closable"]:
            self._tabs.pop(index)
            if self._current >= len(self._tabs):
                self._current = max(0, len(self._tabs) - 1)
            self.update()

    def current_index(self) -> int:
        return self._current

    def set_current_index(self, index: int, *, emit: bool = False) -> None:
        if not (0 <= index < len(self._tabs)):
            return
        changed = index != self._current
        self._current = index
        self.update()
        if emit and changed:
            self.currentChanged.emit(index)

    def tab_rect(self, index: int):
        from PySide6.QtCore import QRect

        width = 220
        height = self.height() - 6
        return QRect(6 + index * (width + 4), 3, width, height)

    def _close_rect(self, index: int):
        from PySide6.QtCore import QRect

        rect = self.tab_rect(index)
        return QRect(rect.right() - 24, rect.top() + (rect.height() - 16) // 2, 16, 16)

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        from PySide6.QtGui import QColor, QPainter, QPen

        del event
        pal = tokens.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(pal.bg_surface))

        for index, tab in enumerate(self._tabs):
            rect = self.tab_rect(index)
            active = index == self._current
            background = QColor(pal.bg_elevated if active else pal.bg_surface_alt)
            painter.setPen(QPen(QColor(pal.border_strong if active else pal.border)))
            painter.setBrush(background)
            painter.drawRoundedRect(rect.adjusted(0, 0, 0, 2), 8, 8)

            painter.setPen(QPen(QColor(pal.text if active else pal.text_secondary)))
            text_rect = rect.adjusted(12, 0, -28 if tab["closable"] else -12, 0)
            metrics = painter.fontMetrics()
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                metrics.elidedText(tab["title"], Qt.TextElideMode.ElideRight, text_rect.width()),
            )
            if tab["closable"]:
                close_rect = self._close_rect(index)
                colour = QColor(pal.danger if self._hovered_close == index else pal.text_muted)
                painter.setPen(QPen(colour, 1.6))
                painter.drawLine(close_rect.left() + 4, close_rect.top() + 4,
                                 close_rect.right() - 4, close_rect.bottom() - 4)
                painter.drawLine(close_rect.right() - 4, close_rect.top() + 4,
                                 close_rect.left() + 4, close_rect.bottom() - 4)
        painter.end()

    # -- mouse -------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        position = event.position().toPoint() if hasattr(event, "position") else event.pos()
        for index, tab in enumerate(self._tabs):
            if tab["closable"] and self._close_rect(index).contains(position):
                self.closeRequested.emit(index)
                return
            if self.tab_rect(index).contains(position):
                self.set_current_index(index, emit=True)
                return

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        position = event.position().toPoint() if hasattr(event, "position") else event.pos()
        hovered = -1
        for index, tab in enumerate(self._tabs):
            if tab["closable"] and self._close_rect(index).contains(position):
                hovered = index
                break
        if hovered != self._hovered_close:
            self._hovered_close = hovered
            self.setCursor(Qt.CursorShape.PointingHandCursor if hovered >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()


class _ExternalToolbar(QWidget):
    """Compact control strip above Tab 2's web view."""

    backRequested = Signal()
    forwardRequested = Signal()
    reloadRequested = Signal()
    cancelDownloadRequested = Signal()
    closeTabRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shopExternalToolbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self.back_button = self._nav_button("chevron-right", "shop_nav_back", flip=True)
        self.forward_button = self._nav_button("chevron-right", "shop_nav_forward")
        self.reload_button = self._nav_button("rotate-ccw", "shop_nav_reload")
        layout.addWidget(self.back_button)
        layout.addWidget(self.forward_button)
        layout.addWidget(self.reload_button)

        self.url_label = QLabel("")
        self.url_label.setObjectName("shopUrlLabel")
        self.url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.url_label.setMinimumWidth(120)
        self.url_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.url_label, 1)

        self.progress = QProgressBar()
        self.progress.setObjectName("shopProgress")
        self.progress.setMaximumWidth(140)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.cancel_button = QPushButton("")
        self.cancel_button.setObjectName("dangerButton")
        self.cancel_button.setVisible(False)
        layout.addWidget(self.cancel_button)

        self.close_button = QPushButton("")
        self.close_button.setObjectName("ghostButton")
        layout.addWidget(self.close_button)

        self.back_button.clicked.connect(self.backRequested.emit)
        self.forward_button.clicked.connect(self.forwardRequested.emit)
        self.reload_button.clicked.connect(self.reloadRequested.emit)
        self.cancel_button.clicked.connect(self.cancelDownloadRequested.emit)
        self.close_button.clicked.connect(self.closeTabRequested.emit)
        self.retranslate()

    def _nav_button(self, icon_name: str, tip_key: str, *, flip: bool = False) -> QPushButton:
        """A nav button drawn from the app's own inline SVG icon set.

        Text glyphs ("‹", "⟳") were the obvious approach but they depend on the
        desktop's font having those code points and render as empty boxes on a
        minimal Linux install.  ``ui/theme/icons.py`` already renders crisp
        icons in the palette colour, so the Shop tab uses that instead.
        """
        from PySide6.QtGui import QIcon, QPixmap, QTransform

        from ..theme.icons import pixmap as svg_pixmap

        pal = tokens.palette()
        pixmap = svg_pixmap(icon_name, pal.text_secondary, 16)
        if flip:
            pixmap = QPixmap.fromImage(pixmap.toImage().transformed(QTransform().scale(-1, 1)))
        button = QPushButton("")
        button.setObjectName("shopNavButton")
        button.setFixedSize(28, 26)
        button.setIcon(QIcon(pixmap))
        button.setToolTip(tr_key(tip_key))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def retranslate(self) -> None:
        self.back_button.setToolTip(tr_key("shop_nav_back"))
        self.forward_button.setToolTip(tr_key("shop_nav_forward"))
        self.reload_button.setToolTip(tr_key("shop_nav_reload"))
        self.cancel_button.setText(tr_key("shop_cancel_download"))
        self.close_button.setText(tr_key("shop_close_tab"))

    def set_url(self, url: str) -> None:
        """Show the current URL, read-only and stripped of its query string."""
        self.url_label.setText(security.redact_url_for_log(url) if url else "")

    def set_load_progress(self, percent: int) -> None:
        visible = 0 <= percent < 100
        self.progress.setVisible(visible)
        if visible:
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, int(percent))))

    def set_download_progress(self, received: int, total: int, *, active: bool) -> None:
        self.cancel_button.setVisible(active)
        if active and total > 0:
            self.progress.setVisible(True)
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, int(received * 100 / total))))
        elif not active:
            self.progress.setVisible(False)


class ShopWindow(QWidget):
    """The Shop page inside the main window: 2 tabs, isolated, self-contained.

    Everything the outside world can influence is injected, which is what makes
    the class testable without a GPU, a network or a running browser process:

    ``engine``        a :class:`~.webengine.WebEngineKit`, or ``None`` to force
                      the fallback screen (what the public GitHub build does)
    ``open_external`` how to reach the system browser
    ``confirm``       how to ask "a download is running, close Tab 2?"
    ``auth``          the auth provider (FakeAuth until M5)
    ``host``          the app hooks the bridge calls into
    ``policy``        the navigation rules
    """

    #: A pack finished downloading and importing: (packId, themeId).
    packImported = Signal(str, str)
    #: The installed list or active pack changed, so the page must be told.
    installedChanged = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        engine: WebEngineKit | None = None,
        open_external: Callable[[str], bool] | None = None,
        confirm: Callable[[str, str], bool] | None = None,
        auth: AuthProviderBase | None = None,
        host: Any = None,
        policy: NavigationPolicy | None = None,
        shop_url: str | None = None,
        downloads: DownloadManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("shopPage")
        self._open_external = open_external or default_open_external
        self._confirm = confirm
        self._policy = policy or NavigationPolicy()
        self._shop_url = shop_url or config.shop_base_url()
        self._host = host
        self._kit: WebEngineKit | None = engine if engine is not None else get_web_engine()
        self._explicit_engine = engine is not None
        self._closed = False

        # --- state ------------------------------------------------------
        self._shop_profile: Any = None
        self._external_profile: Any = None
        self._shop_view: Any = None
        self._external_view: Any = None
        self._channel: Any = None
        self._bridge: ShopBridge | None = None
        self._tab2_pack_id = ""
        self._tab2_url = ""
        #: (signal, handler) pairs we made, so teardown removes exactly those.
        self._connections: list[tuple[Any, Any]] = []

        self._auth = auth
        if auth is not None:
            # Steam not running, or auth refused -> Tab 1 shows the native intro
            # page with a Retry button instead of a broken/blank web view.
            try:
                auth.authChanged.connect(self._on_auth_changed)
            except (RuntimeError, TypeError):  # pragma: no cover - defensive
                pass
        self._downloads = downloads or DownloadManager(self)
        self._downloads.downloadChanged.connect(self._on_download_changed)
        # A finished download is verified, imported and then offered to the
        # user — never applied behind their back.
        self._downloads.importableReady.connect(self._on_download_importable)
        self._downloads.unsupportedReady.connect(self._on_download_unsupported)
        self._host_adapter: ShopHostAdapter | None = None

        self._build_ui()
        if self._kit is None:
            self._build_fallback()
        else:
            self._build_tabs()
        # Adopt the host last: the bridge and the views exist by now, and the
        # window needs the adapter to route finished downloads into the library.
        if host is not None:
            self.attach_host(host)

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._tabbar = ShopTabBar(self)
        self._tabbar.currentChanged.connect(self._on_tab_changed)
        self._tabbar.closeRequested.connect(self._on_tab_close_requested)
        outer.addWidget(self._tabbar)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("shopStack")
        outer.addWidget(self._stack, 1)

        self._fallback: _FallbackScreen | None = None
        self._status: _StatusScreen | None = None
        self._toolbar: _ExternalToolbar | None = None

    def _build_fallback(self) -> None:
        """No QtWebEngine: a compact native screen with the author's links."""
        self._fallback = _FallbackScreen(open_external=self._open_external, parent=self)
        self._stack.addWidget(self._fallback)
        self._stack.setCurrentWidget(self._fallback)
        # Tab 1 still exists in the strip, it just is not a web view.
        self._tabbar.add_tab(tr_key("tab_shop"), closable=False)

    def _build_tabs(self) -> None:
        assert self._kit is not None
        self._tabbar.add_tab(tr_key("tab_shop"), closable=False)

        # --- Tab 1: Shop ------------------------------------------------
        self._shop_profile = self._kit.create_shop_profile()
        self._shop_view = self._kit.create_shop_view(self._shop_profile, self)

        self._tab1_container = QWidget(self)
        tab1_layout = QVBoxLayout(self._tab1_container)
        tab1_layout.setContentsMargins(0, 0, 0, 0)
        tab1_layout.setSpacing(0)
        self._tab1_stack = QStackedWidget(self._tab1_container)
        self._tab1_stack.addWidget(self._shop_view)

        self._status = _StatusScreen(self._tab1_container)
        self._status.retryRequested.connect(self.retry_shop)
        self._tab1_stack.addWidget(self._status)
        tab1_layout.addWidget(self._tab1_stack)
        self._stack.addWidget(self._tab1_container)

        # --- bridge, on Tab 1 only --------------------------------------
        self._bridge = ShopBridge(self, auth=self._auth, host=self._host)
        try:
            from .profiles import install_bridge_channel

            self._channel = install_bridge_channel(self._modules(), self._shop_view.page(), self._bridge)
        except Exception:  # pragma: no cover - a fake engine has no real channel
            self._channel = None

        self._wire_view(self._shop_view, external=False)
        self._stack.setCurrentIndex(TAB_SHOP)
        self._tabbar.set_current_index(TAB_SHOP)
        self.load_shop()
        # Ask for a session straight away.  Until it succeeds the intro screen
        # is what the user sees (M5: Steam off => intro page only).
        if self._auth is not None:
            try:
                self._auth.start()
            except Exception:  # pragma: no cover - defensive
                pass

    def _modules(self) -> Any:
        from .webengine import webengine_modules

        return webengine_modules()

    def _wire_view(self, view: Any, *, external: bool) -> None:
        """Connect a view's signals without assuming a concrete engine.

        Every connection is remembered so teardown can drop exactly those
        handlers — disconnecting blindly makes Qt warn about signals that were
        never connected in the first place.
        """
        hooks = {
            "urlChanged": lambda url, _e=external: self._on_url_changed(url, external=_e),
            "loadProgress": lambda value, _e=external: self._on_load_progress(value, external=_e),
            "loadFinished": lambda ok, _e=external: self._on_load_finished(ok, external=_e),
            "renderProcessTerminated": lambda *_a, _e=external: self._on_render_crashed(external=_e),
        }
        if external:
            hooks["titleChanged"] = self._on_external_title
        for name, handler in hooks.items():
            signal = getattr(view, name, None)
            if signal is not None and hasattr(signal, "connect"):
                try:
                    signal.connect(handler)
                except (RuntimeError, TypeError):  # pragma: no cover - defensive
                    continue
                self._connections.append((signal, handler))

    # ------------------------------------------------------------------
    # Tab 1 — shop
    # ------------------------------------------------------------------
    def load_shop(self) -> None:
        """(Re)load the shop home page in Tab 1."""
        if self._shop_view is None:
            return
        if not security.is_shop_origin_url(self._shop_url, self._policy.shop_origin):
            self._show_status(tr_key("shop_blocked_title"), tr_key("shop_blocked_detail"))
            return
        self._show_web()
        self._load(self._shop_view, self._shop_url)

    def retry_shop(self) -> None:
        """Retry button on the native error screen."""
        if self._auth is not None and self._auth.state().status != STATUS_OK:
            try:
                self._auth.start()
            except Exception:  # pragma: no cover - defensive
                pass
        # Only reload the shop page once we are actually allowed to show it;
        # otherwise the intro screen (and its Retry button) stays up.
        if self._auth is None or self._auth.state().status == STATUS_OK:
            self.load_shop()

    def show_intro(self, title: str, detail: str) -> None:
        """Show the native intro/error screen in place of the shop page."""
        self._show_status(title, detail)

    def _show_status(self, title: str, detail: str) -> None:
        if self._status is None:
            return
        self._status.set_texts(title, detail, tr_key("shop_retry"))
        if hasattr(self, "_tab1_stack"):
            self._tab1_stack.setCurrentIndex(PAGE_STATUS)

    def _show_web(self) -> None:
        if hasattr(self, "_tab1_stack"):
            self._tab1_stack.setCurrentIndex(PAGE_WEB)

    def _load(self, view: Any, url: str) -> None:
        from PySide6.QtCore import QUrl

        setter = getattr(view, "setUrl", None)
        if callable(setter):
            setter(QUrl(url) if not isinstance(url, str) else QUrl(url))

    # ------------------------------------------------------------------
    # Tab 2 — external download page
    # ------------------------------------------------------------------
    def has_external_tab(self) -> bool:
        return self._external_view is not None

    def tab_count(self) -> int:
        """Number of tabs currently open — never more than :data:`MAX_TABS`."""
        return self._tabbar.count()

    def open_download_page(self, pack_id: str, url: str, title: str = "") -> bool:
        """Open Tab 2, or re-target it when it already exists.

        This is the only way Tab 2 is created, and it can never produce a third
        tab: when Tab 2 is already open the same view is navigated to the new
        URL and focused.  A download already in progress is left running.
        """
        if self._kit is None:
            return False
        if not security.is_allowed_tab2_url(url):
            return False
        clean_id = pack_id if security.is_valid_pack_id(pack_id) else ""

        if self._external_view is None:
            if self._tabbar.count() >= MAX_TABS:  # pragma: no cover - defensive
                return False
            self._create_external_tab()

        self._tab2_pack_id = clean_id
        self._tab2_url = url
        self._load(self._external_view, url)
        if self._toolbar is not None:
            self._toolbar.set_url(url)
        label = title or security.host_of(url) or tr_key("shop_tab_download")
        self._tabbar.set_tab_text(TAB_EXTERNAL, security.sanitize_filename(label, default=tr_key("shop_tab_download")))
        self._select_tab(TAB_EXTERNAL)
        return True

    def _create_external_tab(self) -> None:
        assert self._kit is not None
        # A brand new off-the-record profile for this tab: nothing is shared
        # with Tab 1 and nothing survives the tab.
        self._external_profile = self._kit.create_external_profile()

        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._toolbar = _ExternalToolbar(container)
        self._toolbar.backRequested.connect(self.go_back)
        self._toolbar.forwardRequested.connect(self.go_forward)
        self._toolbar.reloadRequested.connect(self.reload_external)
        self._toolbar.cancelDownloadRequested.connect(self.cancel_active_download)
        self._toolbar.closeTabRequested.connect(lambda: self._on_tab_close_requested(TAB_EXTERNAL))
        layout.addWidget(self._toolbar)

        self._external_view = self._kit.create_external_view(self._external_profile, container)
        # Tab 2 has no QWebChannel and no bridge — deliberately.
        layout.addWidget(self._external_view, 1)

        self._external_container = container
        self._stack.addWidget(container)
        self._wire_view(self._external_view, external=True)
        self._tabbar.add_tab(tr_key("shop_tab_download"), closable=True)
        self._connect_external_downloads()

    def _connect_external_downloads(self) -> None:
        """Tab 2's profile is the only one allowed to start downloads."""
        profile = self._external_profile
        if profile is None:
            return
        signal = getattr(profile, "downloadRequested", None)
        if signal is None or not hasattr(signal, "connect"):
            return
        try:
            signal.connect(self._on_download_requested)
        except (RuntimeError, TypeError):  # pragma: no cover - defensive
            pass

    def _on_download_requested(self, request: Any) -> None:
        page_url = self.current_page_url(external=True) or self._tab2_url
        self._downloads.register(request, pack_id=self._tab2_pack_id, page_url=page_url)

    def close_external_tab(self, *, force: bool = False) -> bool:
        """Close Tab 2, tearing the Qt objects down in the right order.

        Returns ``False`` only when the user was asked about a running
        download and said no.
        """
        if self._external_view is None:
            return True
        if not force and self._downloads.active_count() > 0:
            if not self._ask(
                tr_key("shop_close_tab_title"),
                tr_key("shop_close_tab_download_running"),
            ):
                return False
        # Confirmed (or nothing running): stop and cancel.
        self._teardown_external_tab()
        self._select_tab(TAB_SHOP)
        return True

    def _teardown_external_tab(self) -> None:
        """Destroy view and page **before** the profile, then reset the strip."""
        view, container = self._external_view, getattr(self, "_external_container", None)
        profile = self._external_profile

        # 1. Cancel downloads and disconnect everything first, so no signal can
        #    fire at a half-destroyed object.
        self._downloads.cancel_all()
        if profile is not None:
            signal = getattr(profile, "downloadRequested", None)
            if signal is not None and hasattr(signal, "disconnect"):
                try:
                    signal.disconnect(self._on_download_requested)
                except (RuntimeError, TypeError):
                    pass
        self._drop_connections()

        # 2. Stop loading, then blank the page so it releases its document.
        if view is not None:
            stop = getattr(view, "stop", None)
            if callable(stop):
                try:
                    stop()
                except RuntimeError:  # pragma: no cover - already deleted
                    pass
            try:
                self._load(view, security.INTERNAL_BLANK_URL)
            except RuntimeError:  # pragma: no cover - already deleted
                pass

        # 3. Delete the view and its page …
        if container is not None:
            index = self._stack.indexOf(container)
            if index >= 0:
                self._stack.removeWidget(container)
        if view is not None:
            _delete(view)
        if container is not None:
            _delete(container)

        # 4. … and only then the profile it was using.
        if profile is not None:
            _delete(profile)

        self._external_view = None
        self._external_container = None
        self._external_profile = None
        self._toolbar = None
        self._tab2_pack_id = ""
        self._tab2_url = ""
        if self._tabbar.count() > TAB_EXTERNAL:
            self._tabbar.remove_tab(TAB_EXTERNAL)

    # ------------------------------------------------------------------
    # toolbar actions
    # ------------------------------------------------------------------
    def go_back(self) -> None:
        back = getattr(self._external_view, "back", None)
        if callable(back):
            back()

    def go_forward(self) -> None:
        forward = getattr(self._external_view, "forward", None)
        if callable(forward):
            forward()

    def reload_external(self) -> None:
        reload_fn = getattr(self._external_view, "reload", None)
        if callable(reload_fn):
            reload_fn()

    def cancel_active_download(self) -> None:
        self._downloads.cancel_all()
        if self._toolbar is not None:
            self._toolbar.set_download_progress(0, 0, active=False)

    # ------------------------------------------------------------------
    # tab strip
    # ------------------------------------------------------------------
    def _on_tab_changed(self, index: int) -> None:
        self._select_tab(index, from_tabbar=True)

    def _select_tab(self, index: int, *, from_tabbar: bool = False) -> None:
        if index == TAB_EXTERNAL and self._external_view is None:
            index = TAB_SHOP
        if not from_tabbar:
            self._tabbar.set_current_index(index)
        self._stack.setCurrentIndex(0 if index == TAB_SHOP else self._stack.count() - 1)

    def _on_tab_close_requested(self, index: int) -> None:
        if index == TAB_EXTERNAL:
            self.close_external_tab()

    # ------------------------------------------------------------------
    # web view events
    # ------------------------------------------------------------------
    def _on_url_changed(self, url: Any, *, external: bool) -> None:
        text = url.toString() if hasattr(url, "toString") else str(url)
        if external:
            self._tab2_url = text
            if self._toolbar is not None:
                self._toolbar.set_url(text)

    def _on_load_progress(self, value: Any, *, external: bool) -> None:
        if external and self._toolbar is not None:
            self._toolbar.set_load_progress(int(value))

    def _on_load_finished(self, ok: Any, *, external: bool) -> None:
        if external or ok:
            return
        # Tab 1 failed to load (offline, DNS, TLS abort …): native screen with
        # a Retry button instead of a blank white rectangle.
        self._show_status(tr_key("shop_offline_title"), tr_key("shop_offline_detail"))

    def _on_render_crashed(self, *, external: bool) -> None:
        if external:
            self.close_external_tab(force=True)
        else:
            self._show_status(tr_key("shop_crashed_title"), tr_key("shop_crashed_detail"))

    def _on_external_title(self, title: str) -> None:
        if self._external_view is None:
            return
        clean = security.sanitize_filename(str(title), default="") or security.host_of(self._tab2_url)
        if clean:
            self._tabbar.set_tab_text(TAB_EXTERNAL, clean)

    def _on_download_changed(self, payload: dict) -> None:
        if self._bridge is not None:
            self._bridge.notify_download_changed(payload)
        if self._toolbar is None:
            return
        state = payload.get("state")
        active = state == STATE_DOWNLOADING
        self._toolbar.set_download_progress(
            int(payload.get("received") or 0), int(payload.get("total") or 0), active=active
        )

    # ------------------------------------------------------------------
    # host hooks the bridge calls
    # ------------------------------------------------------------------
    def current_page_url(self, *, external: bool = False) -> str:
        view = self._external_view if external else self._shop_view
        if view is None:
            return self._tab2_url if external else ""
        getter = getattr(view, "url", None)
        if callable(getter):
            try:
                value = getter()
                return value.toString() if hasattr(value, "toString") else str(value)
            except RuntimeError:  # pragma: no cover - already deleted
                return ""
        return ""

    def open_external(self, url: str) -> bool:
        """Hand a validated ``https`` URL to the system browser."""
        if not security.is_allowed_external_url(url):
            return False
        return bool(self._open_external(url))

    def cancel_download(self, download_id: str) -> bool:
        return self._downloads.cancel(download_id)

    def downloads_snapshot(self) -> list[dict]:
        return self._downloads.snapshot()

    def attach_host(self, host: Any) -> None:
        """Late-bind the app's hooks (the main window builds after this)."""
        self._host = host
        if isinstance(host, ShopHostAdapter):
            self._host_adapter = host
            host.attach_shop_window(self)
        if self._bridge is not None:
            self._bridge.attach_host(host)

    # ------------------------------------------------------------------
    # finished downloads -> verify -> import -> ask
    # ------------------------------------------------------------------
    def _on_download_importable(self, download_id: str, path_str: str) -> None:
        """A verified, importable download arrived.  Import it, then ask."""
        from pathlib import Path as _Path

        adapter = self._host_adapter
        record = self._downloads.get(download_id)
        if adapter is None or record is None:
            return
        pack_id = record.pack_id or self._tab2_pack_id
        if not pack_id:
            self._downloads.mark_imported(download_id, ok=False, error="bad_pack_id")
            return
        self._downloads.mark_importing(download_id)
        theme_id = adapter.import_download(pack_id, _Path(path_str))
        if not theme_id:
            self._downloads.mark_imported(download_id, ok=False, error="import_refused")
            return
        self._downloads.mark_imported(download_id, ok=True)
        adapter.announce_installed(pack_id, theme_id)
        self.packImported.emit(pack_id, theme_id)
        choice = adapter.ask_after_import(pack_id, theme_id)
        if choice == "apply":
            adapter.apply_pack(pack_id)
        elif choice == "bag":
            adapter.add_to_shuffle_bag(pack_id)
        # "later" — deliberately nothing: installing must never change the
        # cursor the user is already using.

    def _on_download_unsupported(self, download_id: str, path_str: str) -> None:
        """A format we do not import (.rar/.7z/…): offer to keep it, never run it."""
        adapter = self._host_adapter
        if adapter is None:
            return
        keep = self._ask(tr_key("shop_unsupported_title"), tr_key("shop_unsupported_text"))
        if keep:
            adapter.notify_user(tr_key("shop_save_to_downloads"), kind="info")
        else:
            self._downloads.remove(download_id)

    def attach_auth(self, auth: AuthProviderBase) -> None:
        previous = self._auth
        if previous is not None:
            try:
                previous.authChanged.disconnect(self._on_auth_changed)
            except (RuntimeError, TypeError):
                pass
        self._auth = auth
        if auth is not None:
            try:
                auth.authChanged.connect(self._on_auth_changed)
            except (RuntimeError, TypeError):  # pragma: no cover - defensive
                pass
        if self._bridge is not None:
            self._bridge.attach_auth(auth)

    def _on_auth_changed(self, payload: Any) -> None:
        """Show the intro page unless authentication actually succeeded.

        The spec is explicit: with Steam not running, or when authentication
        fails, Tab 1 shows only the intro page and a Retry button.  Access is
        enforced by the server when it serves the catalog, never here — this is
        purely about not showing the user a broken page.
        """
        if not isinstance(payload, dict):
            return
        status = payload.get("status")
        if status == STATUS_OK:
            self._show_web()
        elif status in (STATUS_FAILED, STATUS_PENDING) or status == "signed_out":
            error = str(payload.get("error") or "")
            if status == STATUS_PENDING:
                self._show_status(tr_key("shop_auth_pending_title"), tr_key("shop_auth_pending_detail"))
            elif error in ("steam_unavailable", ""):
                self._show_status(tr_key("shop_steam_off_title"), tr_key("shop_steam_off_detail"))
            else:
                self._show_status(tr_key("shop_auth_failed_title"), tr_key("shop_auth_failed_detail"))

    def bridge(self) -> ShopBridge | None:
        return self._bridge

    def download_manager(self) -> DownloadManager:
        return self._downloads

    def notify_installed_changed(self) -> None:
        if self._bridge is not None:
            self._bridge.notify_installed_changed()

    def on_shop_shown(self) -> None:
        """Called when the user switches to the Shop page."""
        if self._shop_view is None and self._kit is not None and not self._closed:
            self._build_tabs()

    def apply_theme(self) -> None:
        """Repaint the self-drawn tab strip after an appearance change."""
        self._tabbar.update()

    def retranslate(self) -> None:
        if self._toolbar is not None:
            self._toolbar.retranslate()
        if self._fallback is not None:
            self._fallback.retranslate()

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def _drop_connections(self) -> None:
        """Disconnect exactly the handlers this window connected."""
        for signal, handler in self._connections:
            try:
                signal.disconnect(handler)
            except (RuntimeError, TypeError):
                continue
        self._connections.clear()

    def _ask(self, title: str, text: str) -> bool:
        if self._confirm is not None:
            return bool(self._confirm(title, text))
        return False

    def shutdown(self) -> None:
        """Release both tabs, view and page before profile.  Idempotent."""
        if self._closed:
            return
        self._closed = True
        self._downloads.shutdown()
        for signal_name, handler in (
            ("downloadChanged", self._on_download_changed),
            ("importableReady", self._on_download_importable),
            ("unsupportedReady", self._on_download_unsupported),
        ):
            signal = getattr(self._downloads, signal_name, None)
            if signal is not None and hasattr(signal, "disconnect"):
                try:
                    signal.disconnect(handler)
                except (RuntimeError, TypeError):
                    continue
        if self._auth is not None:
            try:
                self._auth.cancel()
            except Exception:  # pragma: no cover - defensive
                pass

        # Tab 2 first (it owns the downloads), then Tab 1.
        self._teardown_external_tab()

        if self._bridge is not None:
            self._bridge.shutdown()
        if self._channel is not None:
            unregister = getattr(self._channel, "deregisterObject", None)
            if callable(unregister):
                try:
                    unregister("shopBridge")
                except (RuntimeError, TypeError):  # pragma: no cover - defensive
                    pass
            _delete(self._channel)
            self._channel = None

        view, page_profile = self._shop_view, self._shop_profile
        if view is not None:
            stop = getattr(view, "stop", None)
            if callable(stop):
                try:
                    stop()
                except RuntimeError:  # pragma: no cover - already deleted
                    pass
            self._drop_connections()
            page = getattr(view, "page", lambda: None)()
            if page is not None:
                try:
                    page.setWebChannel(None)
                except (AttributeError, RuntimeError):  # pragma: no cover - defensive
                    pass
        # view + page first, profile afterwards.
        if view is not None:
            _delete(view)
        self._shop_view = None
        if page_profile is not None:
            _delete(page_profile)
        self._shop_profile = None
        self._bridge = None

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.shutdown()
        super().closeEvent(event)


def _disconnect_signals(obj: Any) -> None:
    """Best-effort: drop every connection owned by ``obj``."""
    if obj is None:
        return
    for name in ("urlChanged", "loadProgress", "loadFinished", "titleChanged",
                 "renderProcessTerminated", "downloadRequested"):
        signal = getattr(obj, name, None)
        if signal is not None and hasattr(signal, "disconnect"):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                continue


def _delete(obj: Any) -> None:
    """Delete a Qt object safely, whichever engine (or fake) produced it."""
    if obj is None:
        return
    deleter = getattr(obj, "deleteLater", None)
    if callable(deleter):
        try:
            deleter()
            return
        except RuntimeError:  # pragma: no cover - already deleted
            return
    fallback = getattr(obj, "close", None)
    if callable(fallback):  # pragma: no cover - non-Qt fake
        try:
            fallback()
        except Exception:
            pass


__all__ = [
    "MAX_TABS",
    "PAGE_STATUS",
    "PAGE_WEB",
    "ShopTabBar",
    "ShopWindow",
    "TAB_EXTERNAL",
    "TAB_SHOP",
]
