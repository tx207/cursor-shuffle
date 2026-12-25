"""Live QtWebEngine checks for the Shop tab.

These tests exercise the **real** ``QWebEngineView`` and are the automated
counterpart of the manual Windows / Linux X11 / Wayland test pass.  They need
QtWebEngine plus the shared libraries Chromium requires (NSS, GBM, …), so they
skip themselves when it cannot be imported — which is the case on a headless CI
machine and in the public GitHub build.

Everything they assert is also covered by mocked tests in
``tests/ui/test_shop_*.py``; this file exists so a Steam build on a real desktop
can prove the isolation holds in an actual browser engine.
"""

from __future__ import annotations

import unittest

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
    import PySide6.QtWebEngineWidgets  # noqa: F401
except ImportError as engine_error:  # pragma: no cover
    pytest.skip(
        f"QtWebEngine unavailable, live shop checks skipped: {engine_error}",
        allow_module_level=True,
    )

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWidgets import QApplication

from cursor_shuffle.ui.shop import webengine
from cursor_shuffle.ui.shop.pages import NavigationPolicy
from cursor_shuffle.ui.shop.profiles import (
    create_external_profile,
    create_shop_profile,
    install_bridge_channel,
)
from cursor_shuffle.ui.shop.bridge import ShopBridge

APP: QApplication | None = None


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


def _run_js(view, script: str, timeout_ms: int = 5000):
    """Evaluate ``script`` in ``view`` and wait for the result."""
    loop = QEventLoop()
    result: dict[str, object] = {}

    def done(value):
        result["value"] = value
        loop.quit()

    view.page().runJavaScript(script, 0, done)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    return result.get("value")


def _load(view, url: str, timeout_ms: int = 8000) -> None:
    loop = QEventLoop()
    view.loadFinished.connect(loop.quit)
    view.setUrl(QUrl(url))
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()


class LiveProfileTests(unittest.TestCase):
    def test_tab1_profile_is_named_and_tab2_is_off_the_record(self) -> None:
        modules = webengine.webengine_modules()
        shop = create_shop_profile(modules)
        external = create_external_profile(modules)
        try:
            self.assertTrue(shop.isOffTheRecord() is False)
            self.assertTrue(external.isOffTheRecord() is True)
            self.assertNotEqual(shop.persistentStoragePath(), external.persistentStoragePath())
        finally:
            shop.deleteLater()
            external.deleteLater()


class LiveBridgeIsolationTests(unittest.TestCase):
    """M2 for real: Tab 2 must not see window.qt or window.shopBridge."""

    def test_tab2_has_no_qt_and_no_bridge(self) -> None:
        modules = webengine.webengine_modules()
        profile = create_external_profile(modules)
        view = modules.widgets.QWebEngineView()
        view.setPage(modules.core.QWebEnginePage(profile, view))
        try:
            _load(view, "https://example.com")
            self.assertIsNone(_run_js(view, "typeof window.qt"))
            self.assertIsNone(_run_js(view, "typeof window.shopBridge"))
        finally:
            view.deleteLater()
            profile.deleteLater()

    def test_tab1_gets_the_bridge_object(self) -> None:
        modules = webengine.webengine_modules()
        profile = create_shop_profile(modules)
        view = modules.widgets.QWebEngineView()
        view.setPage(modules.core.QWebEnginePage(profile, view))
        bridge = ShopBridge()
        channel = install_bridge_channel(modules, view.page(), bridge)
        try:
            _load(view, "https://example.com")
            self.assertEqual(_run_js(view, "typeof QWebChannel"), "function")
            self.assertIsNotNone(channel)
        finally:
            channel.deleteLater()
            view.deleteLater()
            profile.deleteLater()


class LiveNavigationTests(unittest.TestCase):
    def test_http_and_file_are_blocked_in_a_real_page(self) -> None:
        modules = webengine.webengine_modules()
        policy = NavigationPolicy(shop_origin="https://cursor-shuffle-api.tx207xa.workers.dev")
        shop_page_cls, external_page_cls = __import__(
            "cursor_shuffle.ui.shop.pages", fromlist=["build_page_classes"]
        ).build_page_classes(modules)
        profile = create_external_profile(modules)
        page = external_page_cls(profile, None, policy=policy, hooks={})
        try:
            QWebEnginePage = modules.core.QWebEnginePage
            blocked = QWebEnginePage.NavigationType.NavigationTypeLinkClicked
            self.assertFalse(page.acceptNavigationRequest(QUrl("http://example.com"), blocked, True))
            self.assertFalse(page.acceptNavigationRequest(QUrl("file:///etc/passwd"), blocked, True))
            self.assertFalse(page.acceptNavigationRequest(QUrl("javascript:alert(1)"), blocked, True))
            self.assertFalse(page.acceptNavigationRequest(QUrl("https://example.com"), blocked, True),
                             "off-allowlist https must be blocked in a real page too")
            self.assertTrue(page.acceptNavigationRequest(
                QUrl("https://cursor-shuffle-api.tx207xa.workers.dev/pack"), blocked, True))
        finally:
            page.deleteLater()
            profile.deleteLater()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
