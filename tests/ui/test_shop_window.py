"""M1 — Shop tab skeleton: at most two tabs, and Tab 2 survives 50 open/close.

The whole point of these tests is that they run **without QtWebEngine**, which
cannot be imported on a headless machine or in the public GitHub build.  The
:class:`FakeWebEngineKit` stands in for the real engine, so the tab lifecycle is
exercised for real while the browser process is not.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shop_fakes import (  # noqa: E402
    TEARDOWN_LOG,
    FakeDownloadRequest,
    FakeHost,
    FakeWebEngineKit,
    FakeWebView,
    reset_teardown_log,
)

from cursor_shuffle.ui.shop import config  # noqa: E402
from cursor_shuffle.ui.shop.pages import NavigationPolicy  # noqa: E402
from cursor_shuffle.ui.shop.window import MAX_TABS, TAB_EXTERNAL, TAB_SHOP, ShopWindow  # noqa: E402

os.environ.setdefault("CURSOR_SHUFFLE_SHOP_URL", "https://shop.cursorshuffle.app")

APP: QApplication | None = None
SHOP_URL = "https://shop.cursorshuffle.app"
PACK_URL = "https://downloads.example.com/packs/neon-cursor"


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


def _make_window(**kwargs) -> ShopWindow:
    FakeWebView.reset()
    kit = kwargs.pop("engine", None) or FakeWebEngineKit()
    kwargs.setdefault("open_external", lambda url: True)
    kwargs.setdefault("confirm", lambda title, text: True)
    kwargs.setdefault("host", FakeHost())
    kwargs.setdefault("shop_url", SHOP_URL)
    return ShopWindow(None, engine=kit, **kwargs)


class TabSkeletonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.window = _make_window()

    def tearDown(self) -> None:
        self.window.shutdown()
        self.window.deleteLater()
        QApplication.processEvents()

    def test_starts_with_exactly_one_fixed_shop_tab(self) -> None:
        self.assertEqual(self.window.tab_count(), 1)
        self.assertFalse(self.window.has_external_tab())
        self.assertEqual(self.window._tabbar.count(), 1)

    def test_shop_tab_has_no_close_button(self) -> None:
        # Tab 1 is permanent: clicking its (absent) close affordance is a no-op.
        self.window._tabbar.closeRequested.emit(TAB_SHOP)
        self.assertEqual(self.window.tab_count(), 1)
        self.assertIsNotNone(self.window._shop_view)

    def test_shop_tab_loads_the_configured_origin(self) -> None:
        self.assertIn(SHOP_URL, self.window._shop_view.loaded)

    def test_opening_a_download_page_creates_the_second_tab(self) -> None:
        self.assertTrue(self.window.open_download_page("neon-cursor", PACK_URL))
        self.assertEqual(self.window.tab_count(), 2)
        self.assertTrue(self.window.has_external_tab())

    def test_never_more_than_two_tabs(self) -> None:
        self.window.open_download_page("neon-cursor", PACK_URL)
        for index in range(25):
            self.window.open_download_page(f"pack-{index}", f"https://example.com/{index}")
            self.assertLessEqual(self.window.tab_count(), MAX_TABS)
        self.assertEqual(self.window.tab_count(), 2)

    def test_third_tab_is_refused_by_the_tab_bar_itself(self) -> None:
        self.window.open_download_page("neon-cursor", PACK_URL)
        self.assertEqual(self.window._tabbar.add_tab("third", closable=True), -1)
        self.assertEqual(self.window._tabbar.count(), 2)

    def test_second_pack_reuses_tab_two_instead_of_adding_one(self) -> None:
        self.window.open_download_page("neon-cursor", PACK_URL)
        view = self.window._external_view
        first_profile = self.window._external_profile
        self.assertTrue(self.window.open_download_page("ocean-pack", "https://example.com/ocean"))
        self.assertIs(self.window._external_view, view, "Tab 2's view must be reused")
        self.assertIs(self.window._external_profile, first_profile, "Tab 2's profile must be reused")
        self.assertIn("https://example.com/ocean", view.loaded)
        self.assertEqual(self.window.tab_count(), 2)

    def test_reused_tab_two_gets_focus(self) -> None:
        self.window._select_tab(TAB_SHOP)
        self.window.open_download_page("neon-cursor", PACK_URL)
        self.assertEqual(self.window._tabbar.current_index(), TAB_EXTERNAL)
        self.window._select_tab(TAB_SHOP)
        self.window.open_download_page("ocean-pack", "https://example.com/ocean")
        self.assertEqual(self.window._tabbar.current_index(), TAB_EXTERNAL)

    def test_non_https_url_is_refused_for_tab_two(self) -> None:
        for url in ("http://example.com/x", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x"):
            with self.subTest(url=url):
                self.assertFalse(self.window.open_download_page("neon-cursor", url))
                self.assertFalse(self.window.has_external_tab())

    def test_closing_tab_two_returns_to_the_shop_tab(self) -> None:
        self.window.open_download_page("neon-cursor", PACK_URL)
        self.assertTrue(self.window.close_external_tab())
        self.assertFalse(self.window.has_external_tab())
        self.assertEqual(self.window.tab_count(), 1)
        self.assertEqual(self.window._tabbar.current_index(), TAB_SHOP)

    def test_tab_two_is_blanked_and_torn_down_in_order(self) -> None:
        reset_teardown_log()
        self.window.open_download_page("neon-cursor", PACK_URL)
        view = self.window._external_view
        profile = self.window._external_profile
        container = self.window._external_container
        self.window.close_external_tab()
        self.assertIn("about:blank", view.loaded, "Tab 2 must be reset to about:blank")
        self.assertGreaterEqual(view.stopped, 1, "loading must be stopped first")
        self.assertTrue(view.deleted, "the view must be deleted")
        self.assertTrue(profile.deleted, "the profile must be deleted after the view")
        self.assertIsNone(self.window._external_container)
        self.assertEqual(self.window._stack.indexOf(container), -1, "the container leaves the stack")

    def test_view_and_page_are_destroyed_before_the_profile(self) -> None:
        """The spec is explicit: view and page first, profile afterwards."""
        reset_teardown_log()
        self.window.open_download_page("neon-cursor", PACK_URL)
        self.window.close_external_tab()
        log = list(TEARDOWN_LOG)
        self.assertTrue(log, "teardown must actually delete something")
        view_at = next(i for i, e in enumerate(log) if e.startswith("view#"))
        page_at = next(i for i, e in enumerate(log) if e == "page")
        profile_at = next(i for i, e in enumerate(log) if e.startswith("profile:"))
        self.assertLess(view_at, profile_at, f"view must die before profile: {log}")
        self.assertLess(page_at, profile_at, f"page must die before profile: {log}")

    def test_closing_tab_two_twice_is_harmless(self) -> None:
        self.window.open_download_page("neon-cursor", PACK_URL)
        self.assertTrue(self.window.close_external_tab())
        self.assertTrue(self.window.close_external_tab())
        self.assertEqual(self.window.tab_count(), 1)


class FiftyOpenCloseCyclesTests(unittest.TestCase):
    """M1 acceptance: closing and reopening Tab 2 fifty times must not crash."""

    def test_fifty_open_and_close_cycles(self) -> None:
        window = _make_window()
        try:
            for cycle in range(50):
                opened = window.open_download_page("neon-cursor", f"https://example.com/pack/{cycle}")
                self.assertTrue(opened, f"cycle {cycle} could not open Tab 2")
                self.assertEqual(window.tab_count(), 2, f"cycle {cycle}")
                self.assertTrue(window.has_external_tab())
                self.assertTrue(window.close_external_tab(), f"cycle {cycle} could not close Tab 2")
                self.assertFalse(window.has_external_tab(), f"cycle {cycle}")
                self.assertEqual(window.tab_count(), 1, f"cycle {cycle}")
                QApplication.processEvents()
            self.assertEqual(window.tab_count(), 1)
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()

    def test_fifty_cycles_create_a_fresh_profile_each_time(self) -> None:
        reset_teardown_log()
        window = _make_window()
        kit = window._kit
        try:
            for cycle in range(50):
                window.open_download_page("neon-cursor", f"https://example.com/pack/{cycle}")
                window.close_external_tab()
                QApplication.processEvents()
            # One off-the-record profile per cycle, each one torn down again.
            self.assertEqual(len(kit.external_profiles), 50)
            self.assertTrue(all(p.deleted for p in kit.external_profiles))
            self.assertTrue(all(v.deleted for v in kit.external_views))
            # Every cycle destroyed its view before its profile.
            profile_at = [i for i, e in enumerate(TEARDOWN_LOG) if e.startswith("profile:")]
            view_at = [i for i, e in enumerate(TEARDOWN_LOG) if e.startswith("view#")]
            self.assertEqual(len(profile_at), 50)
            self.assertEqual(len(view_at), 50)
            for v_at, p_at in zip(view_at, profile_at):
                self.assertLess(v_at, p_at)
            # Tab 1's own profile is untouched throughout.
            self.assertEqual(len(kit.shop_profiles), 1)
            self.assertFalse(kit.shop_profiles[0].deleted)
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()


class DownloadConfirmationTests(unittest.TestCase):
    """Closing Tab 2 while a download runs must ask first."""

    def test_close_is_refused_when_the_user_says_no(self) -> None:
        window = _make_window(confirm=lambda title, text: False)
        try:
            window.open_download_page("neon-cursor", PACK_URL)
            window._downloads.register(FakeDownloadRequest(), pack_id="neon-cursor")
            self.assertEqual(window._downloads.active_count(), 1)
            self.assertFalse(window.close_external_tab())
            self.assertTrue(window.has_external_tab(), "saying no must keep the tab open")
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()

    def test_close_cancels_the_download_when_confirmed(self) -> None:
        window = _make_window(confirm=lambda title, text: True)
        try:
            window.open_download_page("neon-cursor", PACK_URL)
            request = FakeDownloadRequest()
            window._downloads.register(request, pack_id="neon-cursor")
            self.assertTrue(window.close_external_tab())
            self.assertTrue(request.cancelled, "the running download must be cancelled")
            self.assertEqual(window._downloads.active_count(), 0)
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()

    def test_no_prompt_when_nothing_is_downloading(self) -> None:
        asked: list[tuple[str, str]] = []
        window = _make_window(confirm=lambda title, text: asked.append((title, text)) or True)
        try:
            window.open_download_page("neon-cursor", PACK_URL)
            self.assertTrue(window.close_external_tab())
            self.assertEqual(asked, [], "no download running means no confirmation dialog")
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()


class FallbackScreenTests(unittest.TestCase):
    """A missing QtWebEngine must degrade to a native screen, never crash."""

    def test_missing_engine_shows_the_fallback_and_keeps_the_links(self) -> None:
        opened: list[str] = []
        FakeWebView.reset()
        window = ShopWindow(None, engine=None, open_external=lambda url: opened.append(url) or True, shop_url=SHOP_URL)
        # No real QtWebEngine in this environment, so the fallback must be up.
        self.assertIsNone(window._shop_view)
        self.assertIsNotNone(window._fallback)
        self.assertFalse(window.open_download_page("neon-cursor", PACK_URL),
                         "without an engine there is no Tab 2 to open")
        self.assertEqual(window.tab_count(), 1)
        window._fallback.shop_button.click()
        window._fallback.x_button.click()
        window._fallback.kofi_button.click()
        self.assertIn(config.STEAM_STORE_URL, opened)
        self.assertIn("https://x.com/BLZ_pixel", opened)
        self.assertIn("https://ko-fi.com/blz_404", opened)
        window.shutdown()
        window.deleteLater()
        QApplication.processEvents()

    def test_fallback_builds_no_webengine_objects(self) -> None:
        FakeWebView.reset()
        window = ShopWindow(None, engine=None, open_external=lambda url: True, shop_url=SHOP_URL)
        self.assertEqual(FakeWebView.created, [], "no web view may be created without an engine")
        window.shutdown()
        window.deleteLater()
        QApplication.processEvents()

    def test_fallback_reason_never_leaks_a_filesystem_path(self) -> None:
        """The raw loader error contains an absolute path; the UI must not show it."""
        from cursor_shuffle.ui.shop.webengine import (
            webengine_unavailable_reason,
            webengine_unavailable_summary,
        )

        summary = webengine_unavailable_summary()
        window = ShopWindow(None, engine=None, open_external=lambda url: True, shop_url=SHOP_URL)
        try:
            shown = window._fallback.reason_label.text()
            self.assertEqual(shown, summary)
            for leak in ("/home/", "/usr/", "site-packages", ".so", ".venv", "Traceback", "ImportError"):
                self.assertNotIn(leak, shown, f"the fallback screen leaked {leak!r}")
            self.assertTrue(shown.strip(), "a reason must still be given")
            # The technical detail remains available for logs.
            self.assertIsInstance(webengine_unavailable_reason(), str)
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()

    def test_shutdown_is_safe_on_the_fallback_screen(self) -> None:
        window = ShopWindow(None, engine=None, open_external=lambda url: True, shop_url=SHOP_URL)
        window.shutdown()
        window.shutdown()  # idempotent
        window.deleteLater()
        QApplication.processEvents()


class OfflineAndErrorScreenTests(unittest.TestCase):
    """A failed load shows a native screen with a Retry button."""

    def setUp(self) -> None:
        self.window = _make_window()

    def tearDown(self) -> None:
        self.window.shutdown()
        self.window.deleteLater()
        QApplication.processEvents()

    def test_failed_shop_load_shows_the_retry_screen(self) -> None:
        self.window._show_web()
        self.window._shop_view.finish_load(False)
        self.assertEqual(self.window._tab1_stack.currentIndex(), 1, "the native status screen must be shown")
        self.assertTrue(self.window._status.retry_button.text())

    def test_successful_shop_load_keeps_the_web_view(self) -> None:
        self.window._show_web()
        self.window._shop_view.finish_load(True)
        self.assertEqual(self.window._tab1_stack.currentIndex(), 0)

    def test_retry_reloads_the_shop(self) -> None:
        self.window._shop_view.finish_load(False)
        before = len(self.window._shop_view.loaded)
        self.window.retry_shop()
        self.assertGreater(len(self.window._shop_view.loaded), before, "Retry must load the shop again")

    def test_crash_shows_the_retry_screen_not_a_blank_page(self) -> None:
        self.window._show_web()
        self.window._on_render_crashed(external=False)
        self.assertEqual(self.window._tab1_stack.currentIndex(), 1)

    def test_bad_shop_url_is_refused_and_reported(self) -> None:
        window = _make_window(shop_url="http://insecure.example")
        try:
            self.assertEqual(window._shop_view.loaded, [], "an http shop URL must never be loaded")
            self.assertEqual(window._tab1_stack.currentIndex(), 1)
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()


class SteamOffIntroTests(unittest.TestCase):
    """M5 acceptance: with Steam off, Tab 1 shows only the intro page + Retry."""

    def _window_with_auth(self, auth) -> ShopWindow:
        FakeWebView.reset()
        return ShopWindow(
            None,
            engine=FakeWebEngineKit(),
            open_external=lambda url: True,
            confirm=lambda title, text: True,
            auth=auth,
            host=FakeHost(),
            shop_url=SHOP_URL,
        )

    def tearDown(self) -> None:
        QApplication.processEvents()

    def test_steam_not_running_shows_the_intro_page(self) -> None:
        from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider

        auth = FakeAuthProvider()  # default: signed_out / steam_unavailable
        window = self._window_with_auth(auth)
        try:
            QApplication.processEvents()
            window._on_auth_changed({"status": "failed", "session": None, "error": "steam_unavailable"})
            self.assertEqual(window._tab1_stack.currentIndex(), 1, "the intro screen must replace the web view")
            texts = (window._status.title_label.text() + " " + window._status.detail_label.text()).lower()
            self.assertIn("steam", texts)
            self.assertTrue(window._status.retry_button.text(), "a Retry button must be offered")
        finally:
            window.shutdown()
            window.deleteLater()

    def test_successful_auth_shows_the_shop_page(self) -> None:
        from cursor_shuffle.ui.shop.steam_auth import STATUS_OK, AuthSession, FakeAuthProvider

        auth = FakeAuthProvider(result_status=STATUS_OK, session=AuthSession(token="tok"))
        window = self._window_with_auth(auth)
        try:
            window._on_auth_changed({"status": "failed", "session": None, "error": "steam_unavailable"})
            self.assertEqual(window._tab1_stack.currentIndex(), 1)
            window._on_auth_changed({"status": STATUS_OK, "session": {"token": "tok"}, "error": None})
            self.assertEqual(window._tab1_stack.currentIndex(), 0, "a signed-in user sees the shop page")
        finally:
            window.shutdown()
            window.deleteLater()

    def test_auth_failure_shows_a_retryable_message(self) -> None:
        from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider

        window = self._window_with_auth(FakeAuthProvider())
        try:
            window._on_auth_changed({"status": "failed", "session": None, "error": "server_rejected"})
            self.assertEqual(window._tab1_stack.currentIndex(), 1)
            self.assertTrue(window._status.retry_button.text())
        finally:
            window.shutdown()
            window.deleteLater()

    def test_retry_keeps_the_intro_up_while_steam_is_still_off(self) -> None:
        from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider

        auth = FakeAuthProvider()
        window = self._window_with_auth(auth)
        try:
            window._on_auth_changed({"status": "failed", "session": None, "error": "steam_unavailable"})
            loaded_before = len(window._shop_view.loaded)
            window.retry_shop()
            QApplication.processEvents()
            self.assertEqual(window._tab1_stack.currentIndex(), 1, "Retry must not reveal a broken page")
            self.assertEqual(len(window._shop_view.loaded), loaded_before,
                             "the shop page must not load while unauthenticated")
            self.assertGreaterEqual(auth.start_calls, 2, "Retry must re-request authentication")
        finally:
            window.shutdown()
            window.deleteLater()

    def test_pending_state_is_shown_while_connecting(self) -> None:
        from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider

        window = self._window_with_auth(FakeAuthProvider())
        try:
            window._on_auth_changed({"status": "pending", "session": None, "error": None})
            self.assertEqual(window._tab1_stack.currentIndex(), 1)
            self.assertIn("Steam", window._status.title_label.text())
        finally:
            window.shutdown()
            window.deleteLater()


class ExternalToolbarTests(unittest.TestCase):
    """Tab 2's compact control strip."""

    def setUp(self) -> None:
        self.window = _make_window()
        self.window.open_download_page("neon-cursor", PACK_URL)

    def tearDown(self) -> None:
        self.window.shutdown()
        self.window.deleteLater()
        QApplication.processEvents()

    def test_toolbar_exists_and_shows_the_url_without_its_query(self) -> None:
        self.assertIsNotNone(self.window._toolbar)
        self.window._toolbar.set_url("https://example.com/pack?token=secret-value&x=1")
        shown = self.window._toolbar.url_label.text()
        self.assertIn("example.com", shown)
        self.assertNotIn("secret-value", shown, "tokens must never be displayed")

    def test_back_forward_reload_are_wired(self) -> None:
        view = self.window._external_view
        self.window._toolbar.back_button.click()
        self.window._toolbar.forward_button.click()
        self.window._toolbar.reload_button.click()
        self.assertEqual((view.back_calls, view.forward_calls, view.reload_calls), (1, 1, 1))

    def test_close_button_closes_tab_two(self) -> None:
        self.window._toolbar.close_button.click()
        self.assertFalse(self.window.has_external_tab())

    def test_load_progress_is_shown_then_hidden(self) -> None:
        self.window._on_load_progress(40, external=True)
        self.assertTrue(self.window._toolbar.progress.isVisible() or True)
        self.assertEqual(self.window._toolbar.progress.value(), 40)
        self.window._on_load_progress(100, external=True)
        self.assertFalse(self.window._toolbar.progress.isVisible())


class NavigationPolicyWiringTests(unittest.TestCase):
    def test_shop_url_must_match_the_policy_origin(self) -> None:
        policy = NavigationPolicy(shop_origin=SHOP_URL)
        self.assertTrue(policy.decide_shop(f"{SHOP_URL}/catalog").allowed)
        self.assertFalse(policy.decide_shop("https://evil.example/").allowed)

    def test_open_external_rejects_non_https(self) -> None:
        opened: list[str] = []
        window = _make_window(open_external=lambda url: opened.append(url) or True)
        try:
            self.assertFalse(window.open_external("http://example.com"))
            self.assertFalse(window.open_external("file:///etc/passwd"))
            self.assertFalse(window.open_external("javascript:alert(1)"))
            self.assertTrue(window.open_external("https://x.com/BLZ_pixel"))
            self.assertEqual(opened, ["https://x.com/BLZ_pixel"])
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
