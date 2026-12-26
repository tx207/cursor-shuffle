"""``ShopWindow`` — the Shop tab: a Chrome-style tabbed browser in the app.

Layout
------
A self-drawn ``QTabBar``, a control bar (a **Shop home** button plus the
read-only origin of the active tab), a notice line for refused loads, and a
``QStackedWidget`` holding **at most four** web views:

* **Tab 0 — Shop (pinned).**  Never closable: no close button, and every
  close path (button, toolbar, ``Ctrl+W``) refuses it.  Named persistent
  profile with a 200 MB disk cache.  Carries the ``QWebChannel`` and
  ``ShopBridge``.  May only navigate within the shop origin; an allowlisted
  link clicked here opens a new tab.
* **Tabs 1–3 — download tabs (``role="download"``).**  Created on demand
  for user-clicked links, ``window.open`` with a gesture, and bridge download
  requests.  Each gets its own off-the-record profile, **no bridge**, and is
  **context-scoped** to the host it was opened to (plus CDN hosts): it can
  never spawn another tab — in-scope links load in place, shop-origin links
  focus the pinned tab, everything else is blocked with a notice.

Links never leave for the system browser.  At :data:`MAX_TABS` (4) a further
request is refused with a short in-app notice — no fifth tab, no popup, no
crash.  The **Shop home** button always returns to the pinned tab and reloads
the shop home page there; it never creates a duplicate tab.

Qt object lifetime
------------------
When a tab closes, and again when the Shop window closes, the view and its page
are destroyed **before** the profile they were using, and every signal
connection is dropped first.  Getting that order wrong is what causes
"use-after-free" crashes in QtWebEngine on Windows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMessageBox,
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
from .downloads import (
    ERR_BAD_SCHEME,
    ERR_BLOCKED_TYPE,
    ERR_NO_GESTURE,
    ERR_WRONG_SOURCE,
    STATE_DOWNLOADING,
    STATE_FAILED,
    DownloadManager,
)
from .host import ShopHostAdapter
from .pages import ACTION_FOCUS_SHOP, ACTION_LOAD_IN_TAB, NavigationPolicy
from .steam_auth import STATUS_FAILED, STATUS_OK, STATUS_PENDING, AuthProviderBase
from .webengine import (
    WebEngineKit,
    default_open_external,
    get_web_engine,
    webengine_unavailable_summary,
)

#: Hard cap (from ``config``): tab 0 is the pinned shop tab, tabs 1–3 are
#: external pages.  There is never a fifth tab.
MAX_TABS = config.MAX_TABS
TAB_SHOP = 0
#: Legacy name for the first external tab's index (kept for callers/tests).
TAB_EXTERNAL = 1


@dataclass(eq=False)
class _TabRecord:
    """One open tab: its view/profile/container and per-tab signal wiring."""

    kind: str  # "shop" (pinned) or "download"
    view: Any = None
    profile: Any = None
    container: Any = None
    toolbar: Any = None
    pack_id: str = ""
    url: str = ""
    #: Normalised host this tab was opened to — the download tab's scope.
    initial_host: str = ""
    connections: list = field(default_factory=list)
    #: Widgets this window installed its gesture ``eventFilter`` on (the
    #: view and its ``focusProxy()`` render child); removed again at
    #: teardown so a closed tab stops noting gestures immediately.
    filter_targets: list = field(default_factory=list)
    download_handler: Any = None

    @property
    def is_shop(self) -> bool:
        return self.kind == "shop"

    @property
    def role(self) -> str:
        return "shop" if self.is_shop else "download"

    @property
    def closable(self) -> bool:
        return self.kind != "shop"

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
    """Self-drawn Chrome-style tab strip, hard-capped at :data:`MAX_TABS`.

    Drawn from ``tokens.palette()`` so it follows the app's dark/light/cute
    appearances instead of looking like a stock Qt tab bar.  The pinned shop
    tab (index 0) is created non-closable: it gets no close glyph and
    :meth:`remove_tab` refuses it.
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
        """Append a tab.  Refuses to create a fifth one — returns ``-1``."""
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
        # Only closable tabs can be removed — the pinned shop tab stays.
        if 0 <= index < len(self._tabs) and self._tabs[index]["closable"]:
            self._tabs.pop(index)
            if self._current > index:
                self._current -= 1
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
    """Compact control strip above an external tab's web view."""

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


class _ControlBar(QWidget):
    """Always-visible strip: Shop-home button + the active tab's real origin.

    The origin label is read-only and shows ``scheme://host[:port]`` of the
    page actually loaded in the active tab, so a look-alike page can never
    pass itself off as the shop.
    """

    homeRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shopControlBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)

        self.home_button = QPushButton("")
        self.home_button.setObjectName("shopHomeButton")
        self.home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_button.clicked.connect(self.homeRequested.emit)
        layout.addWidget(self.home_button)

        self.origin_label = QLabel("")
        self.origin_label.setObjectName("shopOriginLabel")
        self.origin_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.origin_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.origin_label, 1)
        self.retranslate()

    def retranslate(self) -> None:
        text = tr_key("shop_home_button")
        self.home_button.setText(text)
        self.home_button.setToolTip(text)

    def set_origin(self, url: str) -> None:
        """Show the origin of ``url`` (scheme://host only — never a query)."""
        self.origin_label.setText(security.origin_of(url) if url else "")


class ShopWindow(QWidget):
    """The Shop page inside the main window: up to 4 tabs, isolated.

    Everything the outside world can influence is injected, which is what makes
    the class testable without a GPU, a network or a running browser process:

    ``engine``        a :class:`~.webengine.WebEngineKit`, or ``None`` to force
                      the fallback screen (what the public GitHub build does)
    ``open_external`` fallback-screen author links only (in-app tab links
    never reach the system browser any more)
    ``confirm``       how to ask "a download is running, close this tab?"
    ``confirm_download``  how to ask before a download starts (test seam;
                      production shows a dialog whose default button is Cancel)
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
        confirm_download: Callable[..., bool] | None = None,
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
        self._shop_url = shop_url or config.shop_base_url()
        self._policy = policy or NavigationPolicy(shop_origin=self._shop_url)
        self._host = host
        self._kit: WebEngineKit | None = engine if engine is not None else get_web_engine()
        self._explicit_engine = engine is not None
        self._closed = False

        # --- state ------------------------------------------------------
        # Source of truth for tabs (index 0 is always the pinned shop tab).
        # The ``_external_*`` / ``_toolbar`` / ``_tab2_*`` attributes below are
        # compatibility mirrors of the most recently created external tab,
        # kept in sync by ``_sync_compat`` for existing callers and tests.
        self._tabs: list[_TabRecord] = []
        self._shop_profile: Any = None
        self._external_profile: Any = None
        self._shop_view: Any = None
        self._external_view: Any = None
        self._external_container: Any = None
        self._channel: Any = None
        self._bridge: ShopBridge | None = None
        self._tab2_pack_id = ""
        self._tab2_url = ""
        #: (signal, handler) pairs we made, so teardown removes exactly those.
        self._connections: list[tuple[Any, Any]] = []
        #: Why the last in-app open was refused (``max_tabs``, a URL reason…).
        self._last_block_reason = ""
        #: Text of the last notice shown, for tests/diagnostics.
        self.last_notice = ""

        self._auth = auth
        if auth is not None:
            # Steam not running, or auth refused -> Tab 1 shows the native intro
            # page with a Retry button instead of a broken/blank web view.
            try:
                auth.authChanged.connect(self._on_auth_changed)
            except (RuntimeError, TypeError):  # pragma: no cover - defensive
                pass
        self._confirm_download_cb = confirm_download
        self._downloads = downloads or DownloadManager(self)
        if getattr(self._downloads, "confirmer", None) is None:
            # Layer 4: every download needs the user's explicit confirmation
            # (default button: Cancel) before accept() is ever called.
            self._downloads.set_confirmer(lambda **kw: self._confirm_download(**kw))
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

        self._control_bar = _ControlBar(self)
        self._control_bar.homeRequested.connect(self.go_home)
        outer.addWidget(self._control_bar)

        self._notice_label = QLabel("", self)
        self._notice_label.setObjectName("shopNoticeLabel")
        self._notice_label.setWordWrap(True)
        self._notice_label.setVisible(False)
        outer.addWidget(self._notice_label)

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

        # --- Tab 0: pinned Shop ------------------------------------------
        self._shop_profile = self._kit.create_shop_profile()
        shop_record = _TabRecord(kind="shop", profile=self._shop_profile)
        self._tabs.append(shop_record)
        self._shop_view = self._kit.create_shop_view(
            self._shop_profile, self, hooks=self._page_hooks(shop_record)
        )
        shop_record.view = self._shop_view

        self._tab1_container = QWidget(self)
        shop_record.container = self._tab1_container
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

        # --- bridge, on the pinned tab only -------------------------------
        self._bridge = ShopBridge(self, auth=self._auth, host=self._host)
        try:
            from .profiles import install_bridge_channel

            self._channel = install_bridge_channel(self._modules(), self._shop_view.page(), self._bridge)
        except Exception:  # pragma: no cover - a fake engine has no real channel
            self._channel = None

        self._wire_view(self._shop_view, shop_record)
        self._stack.setCurrentIndex(TAB_SHOP)
        self._tabbar.set_current_index(TAB_SHOP)
        self._update_origin_label()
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

    def _page_hooks(self, record: _TabRecord) -> dict[str, Any]:
        """Page callbacks bound to one tab record (new-window routing etc.).

        The two string entries (``role`` / ``initial_host``) are not hooks:
        the page reads them as its fixed tab role and download scope.
        """
        return {
            "role": record.role,
            "initial_host": record.initial_host,
            "on_open_new_tab": lambda url, user=True, _r=record: self._open_tab_from_page(
                url, user_initiated=bool(user), source_record=_r
            ),
            "on_load_in_tab": lambda url, _r=record: self._on_load_in_tab(url, _r),
            "on_focus_shop": lambda url, _r=record: self._on_focus_shop(url, _r),
            "on_navigation_blocked": lambda url, reason, _r=record: self._on_navigation_blocked(url, reason),
            "on_load_failed": lambda kind, _r=record: self._on_page_load_failed(kind, _r),
        }

    def _note_gesture(self) -> None:
        """Remember that the user just acted (drives the download gesture gate)."""
        try:
            self._downloads.note_user_gesture()
        except Exception:  # pragma: no cover - defensive
            pass

    def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802 - Qt API
        """Clicks pressed on a web view count as user gestures for downloads."""
        try:
            if event is not None and event.type() == QEvent.Type.MouseButtonPress:
                self._note_gesture()
        except Exception:  # pragma: no cover - defensive
            pass
        return super().eventFilter(watched, event)

    def _wire_view(self, view: Any, record: _TabRecord) -> None:
        """Connect a view's signals without assuming a concrete engine.

        Every connection is remembered on the record (and in the window-wide
        list) so teardown can drop exactly those handlers — disconnecting
        blindly makes Qt warn about signals that were never connected.
        """
        hooks = {
            "urlChanged": lambda url, _r=record: self._on_url_changed(url, record=_r),
            "loadProgress": lambda value, _r=record: self._on_load_progress(value, record=_r),
            "loadFinished": lambda ok, _r=record: self._on_load_finished(ok, record=_r),
            "renderProcessTerminated": lambda *_a, _r=record: self._on_render_crashed(record=_r),
        }
        if not record.is_shop:
            hooks["titleChanged"] = lambda title, _r=record: self._on_external_title(title, _r)
        for name, handler in hooks.items():
            signal = getattr(view, name, None)
            if signal is not None and hasattr(signal, "connect"):
                try:
                    signal.connect(handler)
                except (RuntimeError, TypeError):  # pragma: no cover - defensive
                    continue
                record.connections.append((signal, handler))
                self._connections.append((signal, handler))
        # Mouse presses over the web content are user gestures (Layer 4 gate).
        # A QWebEngineView forwards page input to its internal render widget,
        # which is also its focusProxy(): an event filter installed on the
        # view alone never sees presses over the page (they are targeted at
        # the child and accepted there), so downloads started by a real
        # click — e.g. a script-created <a download> .click() right after
        # the press — would be refused as gesture-less.  Install the same
        # filter on the focusProxy (when it is a distinct widget) as well.
        filter_targets = [view]
        focus_proxy_getter = getattr(view, "focusProxy", None)
        if callable(focus_proxy_getter):
            try:
                focus_proxy = focus_proxy_getter()
            except Exception:  # pragma: no cover - defensive (fake views)
                focus_proxy = None
            if focus_proxy is not None and focus_proxy is not view:
                filter_targets.append(focus_proxy)
        for target in filter_targets:
            installer = getattr(target, "installEventFilter", None)
            if callable(installer):
                try:
                    installer(self)
                except Exception:  # pragma: no cover - defensive (fake views in tests)
                    pass
        record.filter_targets = filter_targets

    def _drop_record_connections(self, record: _TabRecord) -> None:
        for signal, handler in record.connections:
            try:
                signal.disconnect(handler)
            except (RuntimeError, TypeError):
                pass
            # Forget the pair in the window-wide list too, so the final
            # _drop_connections() does not disconnect it a second time (Qt
            # warns "Failed to disconnect" for every such double disconnect).
            self._connections = [
                pair for pair in self._connections if pair[1] is not handler
            ]
        record.connections.clear()

    # -- tab record helpers --------------------------------------------------
    def _record_at(self, index: int) -> _TabRecord | None:
        if 0 <= index < len(self._tabs):
            return self._tabs[index]
        return None

    def _index_of(self, record: _TabRecord | None) -> int:
        if record is None:
            return -1
        for index, candidate in enumerate(self._tabs):
            if candidate is record:
                return index
        return -1

    def _shop_record(self) -> _TabRecord | None:
        record = self._record_at(TAB_SHOP)
        return record if record is not None and record.is_shop else None

    def _external_records(self) -> list[_TabRecord]:
        return [record for record in self._tabs if not record.is_shop]

    def _current_record(self) -> _TabRecord | None:
        if not self._tabs:
            return None
        return self._record_at(self._tabbar.current_index()) or self._tabs[0]

    def _resolve_record(self, external: bool | None, record: _TabRecord | None) -> _TabRecord | None:
        """Map the legacy ``external=`` flag (and ``None``) onto a record."""
        if record is not None:
            return record
        if external is False:
            return self._shop_record()
        if external is True:
            current = self._current_record()
            if current is not None and not current.is_shop:
                return current
            externals = self._external_records()
            return externals[-1] if externals else None
        return self._current_record()

    def _sync_compat(self) -> None:
        """Mirror the newest external tab into the legacy attributes."""
        externals = self._external_records()
        last = externals[-1] if externals else None
        self._external_view = last.view if last is not None else None
        self._external_profile = last.profile if last is not None else None
        self._external_container = last.container if last is not None else None
        self._toolbar = last.toolbar if last is not None else None
        self._tab2_url = last.url if last is not None else ""
        self._tab2_pack_id = last.pack_id if last is not None else ""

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
    # External tabs — creation, download pages, closing
    # ------------------------------------------------------------------
    def has_external_tab(self) -> bool:
        return bool(self._external_records())

    def tab_count(self) -> int:
        """Number of tabs currently open — never more than :data:`MAX_TABS`."""
        return self._tabbar.count()

    def go_home(self) -> bool:
        """Return to the pinned shop tab and reload the shop home page there.

        Focuses the already-open pinned tab (never creates a duplicate) and
        loads ``SHOP_BASE_URL`` in it.
        """
        self._note_gesture()
        self._select_tab(TAB_SHOP)
        if self._shop_view is not None:
            self.load_shop()
        return True

    def open_new_tab(
        self,
        url: str,
        *,
        pack_id: str = "",
        title: str = "",
        user_initiated: bool = True,
    ) -> bool:
        """Open ``url`` in a new in-app tab and switch to it.

        This is the single entry point for user-clicked links,
        gesture-backed ``window.open`` and bridge download requests.  Rules,
        in order: a gesture is required; a shop-origin URL reuses the pinned
        tab in place; anything off the allowlist is refused with a notice
        naming the host; at :data:`MAX_TABS` the request is refused with a
        "close a tab first" notice.  Nothing ever opens in the system browser.
        """
        if self._kit is None:
            self._last_block_reason = "unavailable"
            return False
        if not user_initiated:
            # Popup/popunder without a gesture: dropped silently — no tab,
            # no navigation change, no notice to spam.
            self._last_block_reason = "popup_without_gesture"
            return False
        self._note_gesture()
        if not isinstance(url, str) or not url or url == security.INTERNAL_BLANK_URL:
            self._last_block_reason = security.URL_REASON_BAD_URL
            return False
        if security.is_shop_origin_url(url, self._policy.shop_origin):
            self._last_block_reason = ""
            self._show_web()
            self._load(self._shop_view, url)
            self._select_tab(TAB_SHOP)
            return True
        verdict = security.validate_navigation_url(url, allowed_domains=self._policy.allowed_domains)
        if not verdict.allowed:
            self._last_block_reason = verdict.reason
            self._show_blocked_notice(url, verdict.reason)
            return False
        if len(self._tabs) >= MAX_TABS or self._tabbar.count() >= MAX_TABS:
            self._last_block_reason = "max_tabs"
            self._show_notice(tr_key("shop_notice_max_tabs"))
            return False
        self._last_block_reason = ""
        return self._create_external_tab(url, pack_id=pack_id, title=title)

    def _open_tab_from_page(
        self, url: str, *, user_initiated: bool, source_record: _TabRecord | None = None
    ) -> bool:
        """Page hook: a link/popup from ``source_record`` wants a new tab.

        Role routing is the whole point of the asymmetric model: only the
        shop tab may spawn tabs.  From a *download* tab the request is
        re-decided against that tab's context — in-scope links load in
        place, shop-origin links focus the pinned tab, the rest are blocked.
        (Real download-tab pages decide this in their policy and never call
        this hook; this is the defensive second line.)
        """
        if source_record is not None and not source_record.is_shop:
            return self._on_new_window_from_download_tab(url, user_initiated, source_record)
        if user_initiated:
            self._note_gesture()
        return self.open_new_tab(url, user_initiated=user_initiated)

    def _on_new_window_from_download_tab(
        self, url: str, user_initiated: bool, record: _TabRecord
    ) -> bool:
        """A download tab asked for a new window: never create one."""
        decision = self._policy.decide_external_new_window(
            url, user_initiated=user_initiated, initial_host=record.initial_host
        )
        if decision.action == ACTION_LOAD_IN_TAB:
            return self._on_load_in_tab(decision.url, record)
        if decision.action == ACTION_FOCUS_SHOP:
            return self._on_focus_shop(decision.url, record)
        if decision.reason == "popup_without_gesture":
            self._last_block_reason = decision.reason
            return False  # silent drop, same as the page-level rule
        self._last_block_reason = decision.reason
        self._show_blocked_notice(decision.url or url, decision.reason)
        return False

    def _on_load_in_tab(self, url: str, record: _TabRecord | None = None) -> bool:
        """Load ``url`` in place on a download tab (its context re-checked)."""
        resolved = record if record is not None else self._resolve_record(True, None)
        if resolved is None or resolved.view is None:
            return False
        if not isinstance(url, str) or not url:
            return False
        self._note_gesture()
        decision = self._policy.decide_external(
            url, is_main_frame=True, initial_host=resolved.initial_host
        )
        if decision.action == ACTION_FOCUS_SHOP:
            return self._on_focus_shop(url, resolved)
        if not decision.allowed:
            self._last_block_reason = decision.reason
            self._show_blocked_notice(url, decision.reason)
            return False
        self._load(resolved.view, url)
        if resolved.toolbar is not None:
            resolved.toolbar.set_url(url)
        return True

    def _on_focus_shop(self, url: str, record: _TabRecord | None = None) -> bool:
        """A download tab linked back to the shop: focus the pinned tab."""
        del record
        self._note_gesture()
        self._show_web()
        if isinstance(url, str) and url and security.is_shop_origin_url(url, self._policy.shop_origin):
            self._load(self._shop_view, url)
        self._select_tab(TAB_SHOP)
        return True

    def open_download_page(self, pack_id: str, url: str, title: str = "") -> bool:
        """Open a download page in a new download tab (bridge entry point).

        Each call is a deliberate shop action, so it counts as user-initiated.
        Unlike a shop-origin *link click* (which navigates the pinned tab in
        place), this always opens a new download tab — up to the 4-tab cap —
        because the pinned tab's profile must never start a download.  The
        new tab's ``initial_host`` scope is frozen to ``url``'s host.
        """
        if self._kit is None:
            self._last_block_reason = "unavailable"
            return False
        self._note_gesture()
        if not isinstance(url, str) or not url or url == security.INTERNAL_BLANK_URL:
            self._last_block_reason = security.URL_REASON_BAD_URL
            return False
        verdict = security.validate_navigation_url(url, allowed_domains=self._policy.allowed_domains)
        if not verdict.allowed:
            self._last_block_reason = verdict.reason
            self._show_blocked_notice(url, verdict.reason)
            return False
        if len(self._tabs) >= MAX_TABS or self._tabbar.count() >= MAX_TABS:
            self._last_block_reason = "max_tabs"
            self._show_notice(tr_key("shop_notice_max_tabs"))
            return False
        self._last_block_reason = ""
        return self._create_external_tab(url, pack_id=pack_id, title=title)

    def _create_external_tab(self, url: str, *, pack_id: str = "", title: str = "") -> bool:
        assert self._kit is not None
        # A brand new off-the-record profile for this tab: nothing is shared
        # with the pinned tab or sibling external tabs, nothing survives it.
        profile = self._kit.create_external_profile()
        clean_id = pack_id if security.is_valid_pack_id(pack_id) else ""

        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        record = _TabRecord(
            kind="download",
            profile=profile,
            container=container,
            pack_id=clean_id,
            url=url,
            # Layer 1: this tab's scope is frozen to the host it was opened to.
            initial_host=security.normalize_host(security.host_of(url)),
        )
        toolbar = _ExternalToolbar(container)
        record.toolbar = toolbar
        toolbar.backRequested.connect(lambda _r=record: self.go_back(_r))
        toolbar.forwardRequested.connect(lambda _r=record: self.go_forward(_r))
        toolbar.reloadRequested.connect(lambda _r=record: self.reload_external(_r))
        toolbar.cancelDownloadRequested.connect(self.cancel_active_download)
        toolbar.closeTabRequested.connect(lambda _r=record: self.close_tab(self._index_of(_r)))
        layout.addWidget(toolbar)

        view = self._kit.create_external_view(profile, container, hooks=self._page_hooks(record))
        record.view = view
        # External tabs have no QWebChannel and no bridge — deliberately.
        layout.addWidget(view, 1)

        self._stack.addWidget(container)
        self._wire_view(view, record)
        label = security.sanitize_filename(
            title or security.host_of(url) or tr_key("shop_tab_download"),
            default=tr_key("shop_tab_download"),
        )
        index = self._tabbar.add_tab(label, closable=True)
        if index < 0:  # pragma: no cover - the cap was checked by the caller
            self._teardown_tab(record)
            self._last_block_reason = "max_tabs"
            self._show_notice(tr_key("shop_notice_max_tabs"))
            return False
        self._tabs.append(record)
        self._connect_external_downloads(record)
        self._load(view, url)
        toolbar.set_url(url)
        self._sync_compat()
        self._select_tab(index)
        return True

    def _connect_external_downloads(self, record: _TabRecord) -> None:
        """This tab's profile is allowed to start (validated) downloads."""
        profile = record.profile
        if profile is None:
            return
        signal = getattr(profile, "downloadRequested", None)
        if signal is None or not hasattr(signal, "connect"):
            return
        handler = lambda request, _r=record: self._on_download_requested(request, _r)  # noqa: E731
        record.download_handler = handler
        try:
            signal.connect(handler)
        except (RuntimeError, TypeError):  # pragma: no cover - defensive
            pass

    def _on_download_requested(self, request: Any, record: _TabRecord | None = None) -> None:
        if record is not None:
            page_url = record.url
            pack_id = record.pack_id
            initial_host = record.initial_host
        else:
            page_url = self.current_page_url(external=True) or self._tab2_url
            pack_id = self._tab2_pack_id
            resolved = self._resolve_record(True, None)
            initial_host = resolved.initial_host if resolved is not None else ""
        self._downloads.register(
            request, pack_id=pack_id, page_url=page_url, initial_host=initial_host
        )

    def close_tab(self, index: int, *, force: bool = False) -> bool:
        """Close the tab at ``index`` — never the pinned shop tab.

        The pinned tab refuses every close path (its button is absent, and
        this guard covers the toolbar button and ``Ctrl+W`` too) with a short
        notice.  Closing an external tab while a download runs asks first;
        saying no keeps the tab open.
        """
        record = self._record_at(index)
        if record is None:
            return False
        if record.is_shop:
            self._last_block_reason = "pinned_tab"
            self._show_notice(tr_key("shop_notice_pinned_tab"))
            return False
        if not force and self._downloads.active_count() > 0:
            if not self._ask(
                tr_key("shop_close_tab_title"),
                tr_key("shop_close_tab_download_running"),
            ):
                return False
        self._teardown_tab(record)
        remaining = len(self._tabs)
        if remaining:
            self._select_tab(max(TAB_SHOP, min(index, remaining - 1)))
        return True

    def close_external_tab(self, *, force: bool = False) -> bool:
        """Close the most recent external tab (compatibility entry point)."""
        externals = self._external_records()
        if not externals:
            return True
        return self.close_tab(self._index_of(externals[-1]), force=force)

    def _teardown_external_tab(self) -> None:
        """Tear down the most recent external tab (compatibility shim)."""
        externals = self._external_records()
        if externals:
            self._teardown_tab(externals[-1])

    def _teardown_tab(self, record: _TabRecord) -> None:
        """Destroy one tab's view and page **before** its profile, then reset.

        Releases the tab's webview instance and off-the-record profile so a
        closed external tab leaves nothing behind (no RAM/storage leak).
        """
        view, container, profile = record.view, record.container, record.profile
        index = self._index_of(record)

        # 1. Cancel downloads and disconnect everything first, so no signal can
        #    fire at a half-destroyed object.  (Downloads are managed globally,
        #    so closing any external tab cancels the running ones, as before.)
        self._downloads.cancel_all()
        if profile is not None and record.download_handler is not None:
            signal = getattr(profile, "downloadRequested", None)
            if signal is not None and hasattr(signal, "disconnect"):
                try:
                    signal.disconnect(record.download_handler)
                except (RuntimeError, TypeError):
                    pass
        self._drop_record_connections(record)
        # Drop the gesture event filters (view + focusProxy child) before
        # the widgets are deleted, so no press can be noted for a tab that
        # is going away.  Qt removes filters automatically when the watched
        # object dies; removing explicitly releases our reference first and
        # keeps fake views in tests honest.
        for target in list(record.filter_targets):
            remover = getattr(target, "removeEventFilter", None)
            if callable(remover):
                try:
                    remover(self)
                except Exception:  # pragma: no cover - defensive
                    pass
        record.filter_targets.clear()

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
            stack_index = self._stack.indexOf(container)
            if stack_index >= 0:
                self._stack.removeWidget(container)
        if view is not None:
            _delete(view)
        if container is not None:
            _delete(container)

        # 4. … and only then the profile it was using.
        if profile is not None:
            _delete(profile)

        record.view = None
        record.profile = None
        record.container = None
        record.toolbar = None
        record.download_handler = None
        if index >= 0:
            self._tabs.pop(index)
            self._tabbar.remove_tab(index)
        self._sync_compat()

    # ------------------------------------------------------------------
    # toolbar actions
    # ------------------------------------------------------------------
    def _view_for(self, record: _TabRecord | None) -> Any:
        if record is not None:
            return record.view
        current = self._current_record()
        if current is not None and not current.is_shop:
            return current.view
        return self._external_view

    def go_back(self, record: _TabRecord | None = None) -> None:
        self._note_gesture()  # a toolbar click is a user gesture (Layer 4)
        back = getattr(self._view_for(record), "back", None)
        if callable(back):
            back()

    def go_forward(self, record: _TabRecord | None = None) -> None:
        self._note_gesture()
        forward = getattr(self._view_for(record), "forward", None)
        if callable(forward):
            forward()

    def reload_external(self, record: _TabRecord | None = None) -> None:
        self._note_gesture()
        reload_fn = getattr(self._view_for(record), "reload", None)
        if callable(reload_fn):
            reload_fn()

    def cancel_active_download(self) -> None:
        self._note_gesture()
        self._downloads.cancel_all()
        if self._toolbar is not None:
            self._toolbar.set_download_progress(0, 0, active=False)

    # ------------------------------------------------------------------
    # tab strip
    # ------------------------------------------------------------------
    def _on_tab_changed(self, index: int) -> None:
        self._select_tab(index, from_tabbar=True)

    def _select_tab(self, index: int, *, from_tabbar: bool = False) -> None:
        record = self._record_at(index)
        if record is None:
            # No web tabs (fallback screen): the stack holds only that screen.
            self._stack.setCurrentIndex(0)
            return
        index = self._index_of(record)
        if not from_tabbar:
            self._tabbar.set_current_index(index)
        # Stack order mirrors tab order: shop container first, then each
        # external tab's container in creation order.
        self._stack.setCurrentIndex(index)
        self._clear_notice()
        self._update_origin_label()

    def _on_tab_close_requested(self, index: int) -> None:
        self.close_tab(index)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        """``Ctrl+W`` closes the current tab — but never the pinned shop tab."""
        try:
            key = int(event.key())
            modifiers = event.modifiers()
            ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        except Exception:  # pragma: no cover - defensive
            super().keyPressEvent(event)
            return
        if ctrl and key == int(Qt.Key.Key_W):
            self.close_tab(self._tabbar.current_index())
            event.accept()
            return
        # Ctrl+1 … Ctrl+4 jumps straight to a tab (index 0 is the shop tab).
        if ctrl and int(Qt.Key.Key_1) <= key <= int(Qt.Key.Key_4):
            self._select_tab(key - int(Qt.Key.Key_1), from_tabbar=True)
            self._tabbar.set_current_index(key - int(Qt.Key.Key_1))
            event.accept()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # web view events
    # ------------------------------------------------------------------
    def _on_url_changed(
        self, url: Any, *, external: bool | None = None, record: _TabRecord | None = None
    ) -> None:
        text = url.toString() if hasattr(url, "toString") else str(url)
        resolved = self._resolve_record(external, record)
        if resolved is not None:
            resolved.url = text
            if resolved.toolbar is not None:
                resolved.toolbar.set_url(text)
            if resolved is self._current_record():
                self._update_origin_label(text)
            if not resolved.is_shop:
                self._tab2_url = text
        self._drain_blocked_events()

    def _on_load_progress(
        self, value: Any, *, external: bool | None = None, record: _TabRecord | None = None
    ) -> None:
        resolved = self._resolve_record(external, record)
        toolbar = resolved.toolbar if resolved is not None else None
        if toolbar is None and external:
            toolbar = self._toolbar
        if toolbar is not None:
            toolbar.set_load_progress(int(value))

    def _on_load_finished(
        self, ok: Any, *, external: bool | None = None, record: _TabRecord | None = None
    ) -> None:
        resolved = self._resolve_record(external, record)
        self._drain_blocked_events()
        if resolved is not None and not resolved.is_shop:
            if not ok:
                self._show_notice(tr_key("shop_offline_title"))
            return
        if ok:
            return
        # The pinned tab failed to load (offline, DNS, TLS abort …): native
        # screen with a Retry button instead of a blank white rectangle.
        self._show_status(tr_key("shop_offline_title"), tr_key("shop_offline_detail"))

    def _on_render_crashed(
        self, *, external: bool | None = None, record: _TabRecord | None = None
    ) -> None:
        resolved = self._resolve_record(external, record)
        if resolved is not None and not resolved.is_shop:
            self.close_tab(self._index_of(resolved), force=True)
        elif resolved is None and external:
            self.close_external_tab(force=True)
        else:
            self._show_status(tr_key("shop_crashed_title"), tr_key("shop_crashed_detail"))

    def _on_external_title(self, title: str, record: _TabRecord | None = None) -> None:
        resolved = record
        if resolved is None:
            externals = self._external_records()
            resolved = externals[-1] if externals else None
        if resolved is None or resolved.view is None:
            return
        clean = security.sanitize_filename(str(title), default="") or security.host_of(resolved.url)
        index = self._index_of(resolved)
        if clean and index > TAB_SHOP:
            self._tabbar.set_tab_text(index, clean)

    # -- notices: blocked loads, tab cap, pinned tab -------------------------
    def _show_notice(self, text: str, *, notify_host: bool = True) -> None:
        """Show a short in-app notice (and mirror it to the app toast)."""
        self.last_notice = text
        if self._notice_label is not None:
            self._notice_label.setText(text)
            self._notice_label.setVisible(True)
        if notify_host and self._host is not None:
            notify = getattr(self._host, "notify_user", None)
            if callable(notify):
                try:
                    notify(text, kind="error")
                except Exception:  # pragma: no cover - defensive
                    pass

    def _clear_notice(self) -> None:
        self.last_notice = ""
        if self._notice_label is not None:
            self._notice_label.setVisible(False)

    def _show_blocked_notice(self, url: str, reason: str) -> None:
        """Explain a refused navigation: the real host plus the reason."""
        host = security.normalize_host(security.host_of(url)) if url else ""
        reason_key = f"shop_block_reason_{reason}"
        reason_text = tr_key(reason_key)
        if reason_text == reason_key:
            reason_text = tr_key("shop_block_reason_generic")
        self._show_notice(
            tr_key("shop_notice_blocked", host=host or reason_text, reason=reason_text)
        )

    def _on_navigation_blocked(self, url: str, reason: str) -> None:
        """Page hook: a navigation was refused — say so, never a blank page."""
        self._last_block_reason = reason
        self._show_blocked_notice(url, reason)

    def _on_page_load_failed(self, kind: str, record: _TabRecord | None = None) -> None:
        """Page hook (TLS aborts): pinned tab → status screen; else a notice."""
        if record is None or record.is_shop:
            self._show_status(tr_key("shop_offline_title"), tr_key("shop_offline_detail"))
        else:
            self._show_blocked_notice(record.url, kind)

    def _drain_blocked_events(self) -> None:
        """Surface interceptor-blocked main/sub-frame requests, if any."""
        drain = getattr(self._kit, "drain_blocked_events", None)
        if not callable(drain):
            return
        try:
            events = drain() or []
        except Exception:  # pragma: no cover - defensive
            return
        for url, reason, kind in events:
            if "MainFrame" in str(kind) or "SubFrame" in str(kind):
                self._on_navigation_blocked(str(url), str(reason))

    def _update_origin_label(self, url: str | None = None) -> None:
        """Refresh the control bar's read-only origin for the active tab."""
        bar = getattr(self, "_control_bar", None)
        if bar is None:
            return
        if url is None:
            record = self._current_record()
            if record is None:
                bar.set_origin("")
                return
            url = record.url or self.current_page_url(external=not record.is_shop)
        bar.set_origin(url)

    def _on_download_changed(self, payload: dict) -> None:
        if self._bridge is not None:
            self._bridge.notify_download_changed(payload)
        # A download refused by the Layer-4 gate is never silent either: the
        # user sees the real source host and the reason.  (Declined-by-user
        # is exempt — the confirmation dialog already told them.)
        if payload.get("state") == STATE_FAILED:
            error = str(payload.get("error") or "")
            if error in (ERR_BAD_SCHEME, ERR_BLOCKED_TYPE, ERR_NO_GESTURE, ERR_WRONG_SOURCE):
                self._last_block_reason = error
                host = str(payload.get("sourceHost") or "")
                reason_key = f"shop_block_reason_{error}"
                reason_text = tr_key(reason_key)
                if reason_text == reason_key:
                    reason_text = tr_key("shop_block_reason_generic")
                self._show_notice(
                    tr_key("shop_notice_blocked", host=host or reason_text, reason=reason_text)
                )
        if self._toolbar is None:
            return
        state = payload.get("state")
        active = state == STATE_DOWNLOADING
        self._toolbar.set_download_progress(
            int(payload.get("received") or 0), int(payload.get("total") or 0), active=active
        )

    # ------------------------------------------------------------------
    # Layer 4: the mandatory pre-download confirmation dialog
    # ------------------------------------------------------------------
    @staticmethod
    def _format_size(total_bytes: int) -> str:
        """Human size for the dialog; localised "unknown" when the server hid it."""
        size = int(total_bytes or 0)
        if size <= 0:
            return tr_key("shop_download_size_unknown")
        units = ("B", "KiB", "MiB", "GiB")
        value = float(size)
        for unit in units:
            if value < 1024 or unit == units[-1]:
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= 1024
        return f"{size} B"  # pragma: no cover - unreachable

    def _confirm_download(
        self, *, filename: str, suffix: str, total_bytes: int, source_host: str
    ) -> bool:
        """Ask before ``accept()``: name, type, size and the *real* source host.

        The safe button (Cancel) is the dialog's default, so a stray Enter
        can never start a download.  Tests inject ``confirm_download``
        instead; without a QApplication this declines (fail-closed).
        """
        if self._confirm_download_cb is not None:
            try:
                return bool(self._confirm_download_cb(
                    filename=filename, suffix=suffix,
                    total_bytes=int(total_bytes or 0), source_host=source_host,
                ))
            except Exception:  # pragma: no cover - defensive
                return False
        if QApplication.instance() is None:
            return False
        box = QMessageBox(self)
        box.setWindowTitle(tr_key("shop_download_confirm_title"))
        box.setText(tr_key(
            "shop_download_confirm_body",
            name=filename,
            suffix=suffix or "—",
            size=self._format_size(total_bytes),
            host=source_host or "—",
        ))
        box.setIcon(QMessageBox.Icon.Question)
        download_button = box.addButton(
            tr_key("shop_download_confirm_download"), QMessageBox.ButtonRole.AcceptRole
        )
        cancel_button = box.addButton(
            tr_key("shop_download_confirm_cancel"), QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel_button)
        box.exec()
        return box.clickedButton() is download_button

    # ------------------------------------------------------------------
    # host hooks the bridge calls
    # ------------------------------------------------------------------
    def current_page_url(self, *, external: bool = False) -> str:
        if external:
            record = self._resolve_record(True, None)
            if record is not None and record.view is not None:
                getter = getattr(record.view, "url", None)
                if callable(getter):
                    try:
                        value = getter()
                        return value.toString() if hasattr(value, "toString") else str(value)
                    except RuntimeError:  # pragma: no cover - already deleted
                        return record.url
                return record.url
            return self._tab2_url
        view = self._shop_view
        if view is None:
            return ""
        getter = getattr(view, "url", None)
        if callable(getter):
            try:
                value = getter()
                return value.toString() if hasattr(value, "toString") else str(value)
            except RuntimeError:  # pragma: no cover - already deleted
                return ""
        return ""

    def current_tab_role(self) -> str:
        """Role (``"shop"`` / ``"download"``) of the currently active tab.

        The bridge asks the *host* for this via the adapter; the window
        itself is also a valid host for tests.
        """
        record = self._current_record()
        return record.role if record is not None else "shop"

    def open_external(self, url: str) -> bool:
        """Open a validated URL in a new in-app tab.

        Kept under its historical name for the bridge/host contract, but it
        never reaches the system browser any more: off-allowlist URLs and the
        4-tab cap are refused here (with a notice), valid ones open a tab.
        (The injected ``open_external`` callable is now only used by the
        no-engine fallback screen's author links.)
        """
        return self.open_new_tab(url, user_initiated=True)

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
        if getattr(self, "_control_bar", None) is not None:
            self._control_bar.retranslate()
        for record in self._external_records():
            if record.toolbar is not None:
                record.toolbar.retranslate()
        if self._toolbar is not None and self._toolbar not in [
            r.toolbar for r in self._external_records()
        ]:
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

        # External tabs first (they own the downloads), then the pinned tab.
        for record in reversed(self._external_records()):
            self._teardown_tab(record)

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
