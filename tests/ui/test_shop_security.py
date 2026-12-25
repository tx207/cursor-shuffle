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
    ACTION_FOCUS_SHOP,
    ACTION_LOAD_IN_TAB,
    ACTION_OPEN_NEW_TAB,
    BRIDGE_BOOTSTRAP_JS,
    NavigationPolicy,
    REASON_DOMAIN,
    REASON_NO_GESTURE,
    REASON_SCHEME,
)
from cursor_shuffle.ui.shop.profiles import SHOP_PROFILE_NAME  # noqa: E402
from cursor_shuffle.ui.shop.window import ShopWindow  # noqa: E402

SHOP_URL = "https://cursor-shuffle-api.tx207xa.workers.dev"
ORIGIN = "https://cursor-shuffle-api.tx207xa.workers.dev"
SHOP_HOST = "cursor-shuffle-api.tx207xa.workers.dev"
PACK_URL = f"https://{SHOP_HOST}/pack"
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
        "http://cursor-shuffle-api.tx207xa.workers.dev/x",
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
        for url in ("java\nscript:alert(1)", "https://cursor-shuffle-api.tx207xa.workers.dev/\x00evil"):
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

    def test_allowlisted_other_origin_opens_a_new_tab_not_tab1(self) -> None:
        decision = self.policy.decide_shop(f"https://cdn.{SHOP_HOST}/packs/neon-cursor")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_NEW_TAB)

    def test_off_allowlist_https_is_blocked_never_sent_outside(self) -> None:
        decision = self.policy.decide_shop("https://x.com/BLZ_pixel")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_BLOCK)
        self.assertEqual(decision.reason, REASON_DOMAIN)

    def test_lookalike_hosts_are_rejected(self) -> None:
        for url in (
            "https://cursor-shuffle-api.tx207xa.workers.dev.evil.example/",
            "https://evil.example/?x=https://cursor-shuffle-api.tx207xa.workers.dev",
            "https://cursor-shuffle-api.tx207xa.workers.dev@evil.example/",
            "https://evil.example#cursor-shuffle-api.tx207xa.workers.dev",
            "https://cursor-shuffle-api.tx207xa.workers.dev:8443/",
            "https://CURSOR-SHUFFLE-API.TX207XA.WORKERS.DEV.evil.example",
        ):
            with self.subTest(url=url):
                decision = self.policy.decide_shop(url)
                self.assertFalse(decision.allowed and decision.action == ACTION_ALLOW,
                                 f"look-alike origin must not be allowed: {url}")

    def test_subdomain_is_a_different_origin(self) -> None:
        # A subdomain of the shop host is allowlisted, but it is NOT the shop
        # origin: it may not navigate the pinned tab in place.
        decision = self.policy.decide_shop(f"https://cdn.{SHOP_HOST}/x")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_NEW_TAB)

    def test_about_blank_is_allowed_for_internal_reset(self) -> None:
        self.assertTrue(self.policy.decide_shop(security.INTERNAL_BLANK_URL).allowed)

    def test_shop_origin_url_helper_matches(self) -> None:
        self.assertTrue(security.is_shop_origin_url(f"{ORIGIN}/x", ORIGIN))
        self.assertFalse(security.is_shop_origin_url("https://evil.example", ORIGIN))


class Tab2PolicyTests(unittest.TestCase):
    """Download tabs are context-scoped to their initial host (Layer 1)."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy(shop_origin=ORIGIN)

    def test_in_scope_hosts_may_navigate(self) -> None:
        # A download tab scoped to the shop host itself stays on that host.
        for url in (
            f"https://{SHOP_HOST}/",
            f"https://{SHOP_HOST}/packs/neon-cursor.zip",
            f"https://{SHOP_HOST}:443/x",
        ):
            with self.subTest(url=url):
                self.assertTrue(self.policy.decide_external(url, initial_host=SHOP_HOST).allowed)
        # A tab scoped to the CDN subdomain stays on that subdomain.
        self.assertTrue(
            self.policy.decide_external(
                f"https://cdn.{SHOP_HOST}/a/b.zip", initial_host=f"cdn.{SHOP_HOST}"
            ).allowed
        )

    def test_shop_origin_link_from_elsewhere_focuses_the_shop_tab(self) -> None:
        # Scoped to a subdomain, a shop-origin link does not load here: it
        # routes back to the pinned tab (FOCUS_SHOP), it is not "allowed".
        decision = self.policy.decide_external(
            f"https://{SHOP_HOST}/packs/x", initial_host=f"cdn.{SHOP_HOST}"
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_FOCUS_SHOP)
        # ...except when it names an actual downloadable file.
        decision = self.policy.decide_external(
            f"https://{SHOP_HOST}/files/pack.zip", initial_host=f"cdn.{SHOP_HOST}"
        )
        self.assertTrue(decision.allowed)

    def test_other_https_hosts_are_blocked(self) -> None:
        for url in (
            "https://example.com/",
            "https://downloads.example.com/a/b.zip",
            f"https://{SHOP_HOST}:8443/x",
            f"https://{SHOP_HOST}.evil.example/",
            "https://192.168.1.1/pack.zip",
            "https://bit.ly/abc",
        ):
            with self.subTest(url=url):
                decision = self.policy.decide_external(url)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.action, ACTION_BLOCK)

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
    """New-window requests: gesture-gated, in-app tabs only, never a popup."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy(shop_origin=ORIGIN)

    def test_user_clicked_link_opens_a_new_in_app_tab(self) -> None:
        decision = self.policy.decide_shop_new_window(f"https://{SHOP_HOST}/packs/neon-cursor", user_initiated=True)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_NEW_TAB)

    def test_popup_without_a_gesture_is_blocked(self) -> None:
        for decide in (self.policy.decide_shop_new_window, self.policy.decide_external_new_window):
            with self.subTest(decide=decide.__name__):
                decision = decide(f"https://{SHOP_HOST}/popunder")
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.action, ACTION_BLOCK)
                self.assertEqual(decision.reason, REASON_NO_GESTURE)

    def test_download_link_from_a_click_opens_a_new_tab(self) -> None:
        decision = self.policy.decide_shop_new_window(f"https://{SHOP_HOST}/pack.zip", user_initiated=True)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_OPEN_NEW_TAB)

    def test_tab1_never_allows_a_popup_to_a_bad_url(self) -> None:
        for url in ("https://example.com/", "http://example.com/", "javascript:alert(1)"):
            with self.subTest(url=url):
                self.assertFalse(self.policy.decide_shop_new_window(url, user_initiated=True).allowed)

    def test_tab2_user_link_loads_in_place_never_a_new_tab(self) -> None:
        # Asymmetric roles: a download tab NEVER spawns a tab, even for a
        # genuine user click — an in-scope target loads on the same tab.
        decision = self.policy.decide_external_new_window(
            f"https://cdn.{SHOP_HOST}/page", user_initiated=True, initial_host=f"cdn.{SHOP_HOST}"
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_LOAD_IN_TAB)
        self.assertNotEqual(decision.action, ACTION_OPEN_NEW_TAB)

    def test_tab2_shop_origin_new_window_focuses_the_shop_tab(self) -> None:
        decision = self.policy.decide_external_new_window(
            f"https://{SHOP_HOST}/packs/x", user_initiated=True, initial_host=f"cdn.{SHOP_HOST}"
        )
        self.assertEqual(decision.action, ACTION_FOCUS_SHOP)
        # Scoped to the shop host itself, the same link loads in place.
        decision = self.policy.decide_external_new_window(
            f"https://{SHOP_HOST}/packs/x", user_initiated=True, initial_host=SHOP_HOST
        )
        self.assertEqual(decision.action, ACTION_LOAD_IN_TAB)

    def test_tab2_third_party_new_window_is_blocked(self) -> None:
        decision = self.policy.decide_external_new_window(
            "https://evil.example/page", user_initiated=True, initial_host=f"cdn.{SHOP_HOST}"
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.action, ACTION_BLOCK)

    def test_tab2_blocks_a_new_window_to_a_dangerous_scheme(self) -> None:
        for url in ("http://example.com", "file:///etc/passwd", "javascript:alert(1)"):
            with self.subTest(url=url):
                self.assertFalse(self.policy.decide_external_new_window(url, user_initiated=True).allowed)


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
        self.window.open_download_page("ocean-pack", f"https://{SHOP_HOST}/ocean")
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

    def test_download_filter_script_is_on_the_download_profile_only(self) -> None:
        from cursor_shuffle.ui.shop.profiles import DOWNLOAD_FILTER_SCRIPT_NAME

        self.assertIn(DOWNLOAD_FILTER_SCRIPT_NAME,
                      self.window._external_profile.script_names(),
                      "download tabs carry the cosmetic DOM filter")
        self.assertNotIn(DOWNLOAD_FILTER_SCRIPT_NAME,
                         self.window._shop_profile.script_names(),
                         "the pinned shop tab must never carry the download filter")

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

    def test_download_filter_script_is_application_world_only(self) -> None:
        # Layer 3 cosmetic: ApplicationWorld, download profiles only, and it
        # never carries the bridge bootstrap (MainWorld, shop tab only).
        source = Path("cursor_shuffle/ui/shop/profiles.py").read_text(encoding="utf-8")
        self.assertIn("ScriptWorldId.ApplicationWorld", source)
        self.assertIn("MutationObserver", source)
        self.assertIn("install_download_filter(modules, profile)", source)
        self.assertEqual(source.count("install_download_filter(modules, profile)"), 1,
                         "the filter is installed by create_external_profile only")

    def test_interim_pages_are_deleted_immediately(self) -> None:
        source = Path("cursor_shuffle/ui/shop/pages.py").read_text(encoding="utf-8")
        self.assertIn("deleteLater", source)
        self.assertIn("_is_interim", source)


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
