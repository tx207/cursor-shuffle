"""M2 — isolation between the two tabs.

The spec's acceptance list for M2 is verified here:

* in Tab 2, ``window.qt`` and ``window.shopBridge`` do not exist;
* cookies do not cross into Tab 1;
* ``http://`` and ``file://`` are blocked.

The navigation policy is Qt-free and is tested directly.  The profile/channel
isolation is tested against the window with a fake engine, because QtWebEngine
cannot be imported on a headless machine (nor in the public GitHub build).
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
from shop_fakes import FakeHost, FakeWebEngineKit, FakeWebView  # noqa: E402

from cursor_shuffle.ui.shop import config, security  # noqa: E402
from cursor_shuffle.ui.shop.pages import (  # noqa: E402
    ACTION_ALLOW,
    ACTION_BLOCK,
    ACTION_NAVIGATE_IN_PLACE,
    ACTION_OPEN_EXTERNAL,
    ACTION_OPEN_IN_TAB2,
    BRIDGE_BOOTSTRAP_JS,
    NavigationPolicy,
    REASON_SCHEME,
)
from cursor_shuffle.ui.shop.profiles import SHOP_PROFILE_NAME  # noqa: E402
from cursor_shuffle.ui.shop.window import ShopWindow  # noqa: E402

SHOP_URL = "https://shop.cursorshuffle.app"
ORIGIN = "https://shop.cursorshuffle.app"
PACK_URL = "https://downloads.example.com/pack"
APP: QApplication | None = None


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


class SchemeBlockingTests(unittest.TestCase):
    """Both tabs must refuse http, file, data, javascript and odd schemes."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy(shop_origin=ORIGIN)

    BLOCKED = (
        "http://example.com/x",
        "http://shop.cursorshuffle.app/x",
        "file:///etc/passwd",
        "file:///C:/Windows/System32/config/sam",
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "mailto:someone@example.com",
        "ftp://example.com/x",
        "ws://example.com/socket",
        "wss://example.com/socket",
        "chrome://settings",
        "qrc:/index.html",
        "vbscript:msgbox(1)",
        "blob:https://example.com/uuid",
        "about:config",
    )

    def test_tab1_blocks_every_dangerous_scheme(self) -> None:
        for url in self.BLOCKED:
            with self.subTest(url=url):
                decision = self.policy.decide_shop(url, is_main_frame=True)
                self.assertFalse(decision.allowed, f"Tab 1 must block {url}")

    def test_tab2_blocks_every_dangerous_scheme(self) -> None:
        for url in self.BLOCKED:
            with self.subTest(url=url):
                decision = self.policy.decide_external(url, is_main_frame=True)
                self.assertFalse(decision.allowed, f"Tab 2 must block {url}")

    def test_blocked_schemes_report_the_block_action(self) -> None:
        for url in ("http://example.com/", "file:///etc/passwd", "data:text/html,x"):
            with self.subTest(url=url):
                self.assertEqual(self.policy.decide_shop(url).action, ACTION_BLOCK)
                self.assertEqual(self.policy.decide_external(url).action, ACTION_BLOCK)

    def test_control_characters_cannot_smuggle_a_scheme(self) -> None:
        for url in ("java\nscript:alert(1)", "https://shop.cursorshuffle.app/\x00evil"):
            with self.subTest(url=url):
                self.assertFalse(self.policy.decide_external(url).allowed)


class Tab1OriginTests(unittest.TestCase):
    """Tab 1 may navigate only within the configured shop origin."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy(shop_origin=ORIGIN)

    def test_same_origin_is_allowed(self) -> None:
        for url in (ORIGIN, f"{ORIGIN}/", f"{ORIGIN}/catalog?page=2", f"{ORIGIN}/packs/neon-cursor"):
            with self.subTest(url=url):
                self.assertTrue(self.policy.decide_shop(url).allowed)

    def test_other_https_origin_goes_to_the_system_browser_not_tab1(self) -> None:
        decision = self.policy.decide_shop("https://x.com/BLZ_pixel")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_EXTERNAL)

    def test_lookalike_hosts_are_rejected(self) -> None:
        for url in (
            "https://shop.cursorshuffle.app.evil.example/",
            "https://evil.example/?x=https://shop.cursorshuffle.app",
            "https://shop.cursorshuffle.app@evil.example/",
            "https://evil.example#shop.cursorshuffle.app",
            "https://shop.cursorshuffle.app:8443/",
            "https://SHOP.cursorshuffle.app.evil.example",
        ):
            with self.subTest(url=url):
                decision = self.policy.decide_shop(url)
                self.assertFalse(decision.allowed and decision.action == ACTION_ALLOW,
                                 f"look-alike origin must not be allowed: {url}")

    def test_subdomain_is_a_different_origin(self) -> None:
        self.assertFalse(self.policy.decide_shop("https://cdn.cursorshuffle.app/x").allowed)

    def test_about_blank_is_allowed_for_internal_reset(self) -> None:
        self.assertTrue(self.policy.decide_shop(security.INTERNAL_BLANK_URL).allowed)

    def test_shop_origin_url_helper_matches(self) -> None:
        self.assertTrue(security.is_shop_origin_url(f"{ORIGIN}/x", ORIGIN))
        self.assertFalse(security.is_shop_origin_url("https://evil.example", ORIGIN))


class Tab2PolicyTests(unittest.TestCase):
    """Tab 2 accepts any https URL and nothing else."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy(shop_origin=ORIGIN)

    def test_any_https_url_is_allowed(self) -> None:
        for url in ("https://example.com/", "https://downloads.example.com/a/b.zip", "https://cdn.example:8443/x"):
            with self.subTest(url=url):
                self.assertTrue(self.policy.decide_external(url).allowed)

    def test_about_blank_is_allowed_so_the_tab_can_be_reset(self) -> None:
        self.assertTrue(self.policy.decide_external(security.INTERNAL_BLANK_URL).allowed)

    def test_http_is_blocked_with_a_scheme_reason(self) -> None:
        decision = self.policy.decide_external("http://example.com/")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, REASON_SCHEME)
        self.assertEqual(decision.action, ACTION_BLOCK,
                         "a refused scheme must be blocked outright, never redirected")

    def test_dev_mode_is_required_for_plaintext_localhost(self) -> None:
        os.environ.pop(config.ENV_SHOP_DEV, None)
        self.assertFalse(self.policy.decide_external("http://127.0.0.1:8000/").allowed)
        os.environ[config.ENV_SHOP_DEV] = "1"
        try:
            self.assertTrue(self.policy.decide_external("http://127.0.0.1:8000/").allowed)
            self.assertFalse(self.policy.decide_external("http://evil.example/").allowed)
        finally:
            os.environ.pop(config.ENV_SHOP_DEV, None)


class NewWindowPolicyTests(unittest.TestCase):
    """``newWindowRequested`` must never produce a third tab or a popup."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy(shop_origin=ORIGIN)

    def test_tab1_opens_https_in_the_system_browser(self) -> None:
        decision = self.policy.decide_shop_new_window("https://x.com/BLZ_pixel")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_EXTERNAL)

    def test_tab1_routes_a_download_link_to_tab_two(self) -> None:
        decision = self.policy.decide_shop_new_window("https://downloads.example.com/pack.zip")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_IN_TAB2)

    def test_tab1_never_allows_a_popup(self) -> None:
        for url in ("https://example.com/", "http://example.com/", "javascript:alert(1)"):
            with self.subTest(url=url):
                self.assertFalse(self.policy.decide_shop_new_window(url).allowed)

    def test_tab2_navigates_in_place(self) -> None:
        decision = self.policy.decide_external_new_window("https://other.example.com/page")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_NAVIGATE_IN_PLACE)

    def test_tab2_blocks_a_new_window_to_a_dangerous_scheme(self) -> None:
        for url in ("http://example.com", "file:///etc/passwd", "javascript:alert(1)"):
            with self.subTest(url=url):
                self.assertFalse(self.policy.decide_external_new_window(url).allowed)


class ProfileIsolationTests(unittest.TestCase):
    """Tab 1 and Tab 2 must use different, differently-configured profiles."""

    def setUp(self) -> None:
        FakeWebView.reset()
        self.kit = FakeWebEngineKit()
        self.window = ShopWindow(
            None, engine=self.kit, open_external=lambda url: True, host=FakeHost(), shop_url=SHOP_URL
        )
        self.window.open_download_page("neon-cursor", PACK_URL)

    def tearDown(self) -> None:
        self.window.shutdown()
        self.window.deleteLater()
        QApplication.processEvents()

    def test_the_two_tabs_use_different_profile_objects(self) -> None:
        self.assertIsNot(self.window._shop_profile, self.window._external_profile)

    def test_tab1_profile_is_named_and_tab2_profile_is_off_the_record(self) -> None:
        self.assertTrue(self.window._shop_profile.name, "Tab 1 must use a named profile")
        self.assertFalse(self.window._shop_profile.off_the_record)
        self.assertEqual(self.window._external_profile.name, "")
        self.assertTrue(self.window._external_profile.off_the_record,
                        "Tab 2's profile must be off-the-record so cookies cannot persist")

    def test_a_fresh_off_the_record_profile_per_tab_two(self) -> None:
        first = self.window._external_profile
        self.window.close_external_tab()
        self.window.open_download_page("ocean-pack", "https://example.com/ocean")
        self.assertIsNot(self.window._external_profile, first,
                         "each Tab 2 must start with a clean profile")

    def test_named_shop_profile_constant_is_stable(self) -> None:
        self.assertEqual(SHOP_PROFILE_NAME, "cursor-shuffle-shop")


class BridgeIsolationTests(unittest.TestCase):
    """M2: Tab 2 must have no QWebChannel and no shopBridge."""

    def setUp(self) -> None:
        FakeWebView.reset()
        self.kit = FakeWebEngineKit()
        self.window = ShopWindow(
            None, engine=self.kit, open_external=lambda url: True, host=FakeHost(), shop_url=SHOP_URL
        )
        self.window.open_download_page("neon-cursor", PACK_URL)

    def tearDown(self) -> None:
        self.window.shutdown()
        self.window.deleteLater()
        QApplication.processEvents()

    def test_tab2_page_has_no_web_channel(self) -> None:
        page = self.window._external_view.page()
        self.assertIsNone(page.channel,
                          "Tab 2 must not have a QWebChannel — that is what makes "
                          "window.qt and window.shopBridge undefined there")

    def test_tab1_has_the_bridge_object(self) -> None:
        self.assertIsNotNone(self.window.bridge(), "Tab 1 must have a ShopBridge")
        self.assertEqual(self.window.bridge().__class__.__name__, "ShopBridge")

    def test_tab2_view_is_not_the_tab1_view(self) -> None:
        self.assertIsNot(self.window._external_view, self.window._shop_view)

    def test_external_kit_call_creates_no_bridge(self) -> None:
        # create_external_view is what the window uses for Tab 2; it must not
        # touch the bridge at all.
        self.assertIsNotNone(self.kit.external_views)
        for view in self.kit.external_views:
            self.assertIsNone(view.page().channel)

    def test_bootstrap_script_is_only_for_tab1(self) -> None:
        self.assertIn("shopBridge", BRIDGE_BOOTSTRAP_JS)
        self.assertIn("QWebChannel", BRIDGE_BOOTSTRAP_JS)
        # It guards against double installation and never leaks into Tab 2,
        # because install_bridge_channel is only ever called for the shop view.
        self.assertIn("__cursorShuffleBridgeInstalled", BRIDGE_BOOTSTRAP_JS)
        self.assertEqual(self.window._external_view.page().scripts, [],
                         "no bridge script may be injected into Tab 2")

    def test_shop_window_never_registers_a_channel_for_tab2(self) -> None:
        source = Path("cursor_shuffle/ui/shop/window.py").read_text(encoding="utf-8")
        # The only install_bridge_channel call site is inside _build_tabs (Tab 1).
        self.assertEqual(source.count("install_bridge_channel("), 1)


class PermissionAndTlsPolicyTests(unittest.TestCase):
    """Every permission request is denied; a TLS error aborts."""

    def test_base_page_denies_permissions_and_rejects_certificates(self) -> None:
        source = Path("cursor_shuffle/ui/shop/pages.py").read_text(encoding="utf-8")
        self.assertIn("PermissionDeniedByUser", source)
        self.assertIn("featurePermissionRequested", source)
        self.assertIn("certificateError", source)
        self.assertIn("rejectCertificate", source)

    def test_create_window_returns_none_so_no_popup_appears(self) -> None:
        source = Path("cursor_shuffle/ui/shop/pages.py").read_text(encoding="utf-8")
        # Both pages override createWindow and return None.
        self.assertEqual(source.count("def createWindow"), 2)
        self.assertIn("return None", source)

    def test_insecure_content_and_remote_local_access_are_disabled(self) -> None:
        source = Path("cursor_shuffle/ui/shop/profiles.py").read_text(encoding="utf-8")
        self.assertIn('("AllowRunningInsecureContent", False)', source)
        self.assertIn('("LocalContentCanAccessRemoteUrls", allow_remote_content_in_local)', source)
        self.assertIn('("LocalContentCanAccessFileUrls", False)', source)
        self.assertIn('("JavascriptCanOpenWindows", False)', source)


class CookieIsolationTests(unittest.TestCase):
    """Cookies set in Tab 2 cannot reach Tab 1."""

    def test_off_the_record_profile_stores_no_cookies(self) -> None:
        source = Path("cursor_shuffle/ui/shop/profiles.py").read_text(encoding="utf-8")
        self.assertIn("NoCookies", source)
        self.assertIn("MemoryHttpCache", source)

    def test_profiles_share_no_storage_path(self) -> None:
        FakeWebView.reset()
        kit = FakeWebEngineKit()
        window = ShopWindow(None, engine=kit, open_external=lambda url: True, host=FakeHost(), shop_url=SHOP_URL)
        try:
            window.open_download_page("neon-cursor", PACK_URL)
            # Tab 2's profile has no storage path at all; Tab 1's does.
            self.assertIsNone(window._external_profile.storage_path)
        finally:
            window.shutdown()
            window.deleteLater()
            QApplication.processEvents()


class LogRedactionTests(unittest.TestCase):
    """No token, ticket or query string may reach a log line."""

    def test_query_and_fragment_are_stripped(self) -> None:
        redacted = security.redact_url_for_log("https://shop.example/x?token=abc123&ticket=deadbeef#frag")
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("deadbeef", redacted)
        self.assertNotIn("?", redacted)
        self.assertIn("/x", redacted)

    def test_credentials_are_stripped(self) -> None:
        redacted = security.redact_url_for_log("https://user:secret@shop.example/x")
        self.assertNotIn("secret", redacted)
        self.assertNotIn("user", redacted)

    def test_invalid_url_is_reported_without_echoing_it(self) -> None:
        self.assertEqual(security.redact_url_for_log("not a url"), "<invalid-url>")
        self.assertEqual(security.redact_url_for_log(None), "<invalid-url>")


class SuffixClassificationTests(unittest.TestCase):
    """The importer treats .rar/.7z very differently from .exe."""

    def test_rar_and_7z_are_unsupported_archives_not_programs(self) -> None:
        for name in ("pack.rar", "pack.7z", "pack.tar", "pack.tar.gz", "pack.iso"):
            with self.subTest(name=name):
                self.assertTrue(security.is_unsupported_archive_suffix(name))
                self.assertFalse(security.is_executable_suffix(name))

    def test_programs_are_classified_as_executable(self) -> None:
        for name in ("x.exe", "x.bat", "x.dll", "x.msi", "x.sh", "x.ps1", "x.lnk", "x.vbs"):
            with self.subTest(name=name):
                self.assertTrue(security.is_executable_suffix(name))
                self.assertFalse(security.is_unsupported_archive_suffix(name))

    def test_cursor_formats_are_neither(self) -> None:
        for name in ("arrow.cur", "spin.ani", "pack.zip", "pack.cspack"):
            with self.subTest(name=name):
                self.assertFalse(security.is_executable_suffix(name))
                self.assertFalse(security.is_unsupported_archive_suffix(name))
                self.assertTrue(security.is_allowed_download_suffix(name))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
