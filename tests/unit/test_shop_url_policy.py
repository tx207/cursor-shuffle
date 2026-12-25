"""Shop URL hardening — default-deny validation, sub-resource policy,
redirect-loop detection and the 4-tab constants (all Qt-free).

These tests exercise the security boundary described in ``docs/shop.md``:
``security.validate_navigation_url`` (the one check every main-frame load
goes through), ``security.evaluate_subresource`` (the request-interceptor
policy), ``pages.NavigationPolicy`` gesture gating and
``pages.RedirectTracker``, plus the domain/tab constants in ``config``.

The bypass matrix is the point: suffix look-alikes, userinfo spoofs,
homographs, shorteners, raw IPs in every encoding browsers accept, and
private/LAN hosts must all be refused, while the real shop host (and true
subdomains of it) keeps working.
"""

from __future__ import annotations

import ipaddress
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# ``cursor_shuffle.ui`` re-exports QtWidgets collaborators, so importing any
# ``cursor_shuffle.ui.shop`` module needs the GUI stack.  In minimal
# containers (no libGL) stub just the parent package so the Qt-free shop
# modules can be tested; with Qt present the real import succeeds and this
# is a no-op.
try:
    import cursor_shuffle.ui.shop.security  # noqa: F401
except ImportError:  # pragma: no cover - minimal containers only
    _root = Path(__file__).resolve().parents[2]
    if "cursor_shuffle.ui" not in sys.modules:
        _stub = types.ModuleType("cursor_shuffle.ui")
        _stub.__path__ = [str(_root / "cursor_shuffle" / "ui")]
        _stub.__package__ = "cursor_shuffle.ui"
        sys.modules["cursor_shuffle.ui"] = _stub

from cursor_shuffle.ui.shop import config, security  # noqa: E402
from cursor_shuffle.ui.shop.pages import (  # noqa: E402
    ACTION_BLOCK,
    ACTION_OPEN_NEW_TAB,
    REASON_NO_GESTURE,
    REASON_REDIRECT_LIMIT,
    REASON_REDIRECT_LOOP,
    NavigationPolicy,
    RedirectTracker,
)

HOST = "cursor-shuffle-api.tx207xa.workers.dev"
SHOP = f"https://{HOST}"


def setUpModule() -> None:
    # The dev-mode plaintext escape must be off unless a test enables it.
    os.environ.pop(config.ENV_SHOP_DEV, None)


class AllowedNavigationTests(unittest.TestCase):
    def test_shop_host_and_true_subdomains_are_allowed(self) -> None:
        for url in (
            SHOP,
            f"{SHOP}/",
            f"{SHOP}/catalog?page=2",
            f"https://sub.{HOST}/packs/neon-cursor",
            f"https://deep.assets.{HOST}/x",
            f"https://{HOST.upper()}/x",
            f"https://{HOST}:443/x",
            f"https://{HOST}./x",  # trailing-dot spelling of the same host
            f"https://{HOST}/path@with-at-sign",
        ):
            with self.subTest(url=url):
                verdict = security.validate_navigation_url(url)
                self.assertTrue(verdict.allowed, f"{url} refused: {verdict.reason}")
                self.assertTrue(
                    verdict.host == HOST or verdict.host.endswith("." + HOST),
                    f"{url} host reported as {verdict.host!r}",
                )

    def test_about_blank_needs_the_internal_flag(self) -> None:
        self.assertFalse(security.validate_navigation_url("about:blank").allowed)
        self.assertTrue(
            security.validate_navigation_url("about:blank", allow_internal_blank=True).allowed
        )
        self.assertFalse(security.is_allowed_external_url("about:blank"))
        self.assertTrue(security.is_allowed_tab2_url("about:blank"))


class BypassMatrixTests(unittest.TestCase):
    """Every known way to smuggle a disallowed destination past a host check."""

    BLOCKED = {
        # scheme smuggling / downgrade — https only, no exceptions
        f"http://{HOST}/": security.URL_REASON_BLOCKED_SCHEME,
        "http://example.com/": security.URL_REASON_BLOCKED_SCHEME,
        "javascript:alert(1)": security.URL_REASON_BLOCKED_SCHEME,
        "JavaScript:alert(1)": security.URL_REASON_BLOCKED_SCHEME,
        "file:///etc/passwd": security.URL_REASON_BLOCKED_SCHEME,
        "data:text/html,<script>alert(1)</script>": security.URL_REASON_BLOCKED_SCHEME,
        "blob:https://example.com/uuid": security.URL_REASON_BLOCKED_SCHEME,
        "ftp://example.com/x": security.URL_REASON_BLOCKED_SCHEME,
        "about:config": security.URL_REASON_BLOCKED_SCHEME,
        "mailto:someone@example.com": security.URL_REASON_BLOCKED_SCHEME,
        "tel:+84901234567": security.URL_REASON_BLOCKED_SCHEME,
        "magnet:?xt=urn:btih:abc": security.URL_REASON_BLOCKED_SCHEME,
        "steam://run/123456": security.URL_REASON_BLOCKED_SCHEME,
        "cmd://calc": security.URL_REASON_BLOCKED_SCHEME,
        # userinfo spoof: the trusted name is not the host
        f"https://{HOST}@evil.example/": security.URL_REASON_USERINFO,
        f"https://user:pw@{HOST}/": security.URL_REASON_USERINFO,
        # suffix / look-alike hosts (dot-boundary matching)
        f"https://{HOST}.evil.example/": security.URL_REASON_BRAND_IMPERSONATION,
        f"https://evil-{HOST}/": security.URL_REASON_DOMAIN_NOT_ALLOWED,
        f"https://not{HOST}/": security.URL_REASON_DOMAIN_NOT_ALLOWED,
        "https://example.com/": security.URL_REASON_DOMAIN_NOT_ALLOWED,
        "https://x.com/BLZ_pixel": security.URL_REASON_DOMAIN_NOT_ALLOWED,
        # raw IPs — public, private, loopback, link-local, every encoding
        "https://8.8.8.8/": security.URL_REASON_PRIVATE_HOST,
        "https://192.168.1.1/": security.URL_REASON_PRIVATE_HOST,
        "https://10.0.0.5/": security.URL_REASON_PRIVATE_HOST,
        "https://172.16.0.1/": security.URL_REASON_PRIVATE_HOST,
        "https://169.254.1.1/": security.URL_REASON_PRIVATE_HOST,
        "https://100.64.0.1/": security.URL_REASON_PRIVATE_HOST,
        "https://127.0.0.1/": security.URL_REASON_PRIVATE_HOST,
        "https://0.0.0.0/": security.URL_REASON_PRIVATE_HOST,
        "https://[::1]/": security.URL_REASON_PRIVATE_HOST,
        "https://[fe80::1]/": security.URL_REASON_PRIVATE_HOST,
        "https://[::ffff:127.0.0.1]/": security.URL_REASON_PRIVATE_HOST,
        "https://2130706433/": security.URL_REASON_PRIVATE_HOST,   # 127.0.0.1 as int
        "https://0x7f000001/": security.URL_REASON_PRIVATE_HOST,   # 127.0.0.1 as hex
        "https://0177.0.0.1/": security.URL_REASON_PRIVATE_HOST,   # 127.0.0.1 as octal
        "https://127.1/": security.URL_REASON_PRIVATE_HOST,        # short form
        "https://localhost/": security.URL_REASON_PRIVATE_HOST,
        "https://app.localhost/": security.URL_REASON_PRIVATE_HOST,
        # shorteners hide the destination
        "https://bit.ly/abc": security.URL_REASON_SHORTENER,
        "https://sub.bit.ly/abc": security.URL_REASON_SHORTENER,
        "https://tinyurl.com/abc": security.URL_REASON_SHORTENER,
        "https://t.co/abc": security.URL_REASON_SHORTENER,
        "https://goo.gl/abc": security.URL_REASON_SHORTENER,
        "https://is.gd/abc": security.URL_REASON_SHORTENER,
        "https://rb.gy/abc": security.URL_REASON_SHORTENER,
        # confusable Unicode / punycode not on the allowlist to the letter
        "https://xn--80ak6aa92e.com/": security.URL_REASON_HOMOGRAPH,
        "https://еxample.com/": security.URL_REASON_HOMOGRAPH,  # Cyrillic 'е'
        # non-standard ports
        f"https://{HOST}:8443/": security.URL_REASON_BLOCKED_PORT,
        f"https://{HOST}:80/": security.URL_REASON_BLOCKED_PORT,
        # ad/tracker domains never become a main-frame page either
        "https://www.google-analytics.com/collect": security.URL_REASON_AD_DOMAIN,
        "https://doubleclick.net/ads/x": security.URL_REASON_AD_DOMAIN,
        # malformed
        "": security.URL_REASON_BAD_URL,
        "not a url": security.URL_REASON_BLOCKED_SCHEME,
        "https://": security.URL_REASON_BAD_URL,
        "//evil.example/x": security.URL_REASON_BLOCKED_SCHEME,
    }

    def test_every_bypass_is_refused_with_its_reason(self) -> None:
        for url, reason in self.BLOCKED.items():
            with self.subTest(url=url):
                verdict = security.validate_navigation_url(url)
                self.assertFalse(verdict.allowed, f"{url!r} must be refused")
                self.assertEqual(verdict.reason, reason, f"{url!r}")

    def test_non_strings_and_control_characters_are_refused(self) -> None:
        for url in (None, 42, 4.5, [], {}, True, "java\nscript:alert(1)", f"{SHOP}/\x00evil", "x" * 5000):
            with self.subTest(url=repr(url)[:40]):
                self.assertFalse(security.validate_navigation_url(url).allowed)

    def test_tab2_and_external_helpers_agree_with_the_validator(self) -> None:
        for url in self.BLOCKED:
            with self.subTest(url=url):
                self.assertFalse(security.is_allowed_tab2_url(url))
                self.assertFalse(security.is_allowed_external_url(url))
        self.assertTrue(security.is_allowed_tab2_url(f"{SHOP}/dl"))
        self.assertTrue(security.is_allowed_external_url(f"{SHOP}/dl"))

    def test_dev_localhost_needs_the_explicit_flag(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(config.ENV_SHOP_DEV, None)
            self.assertFalse(security.validate_navigation_url("http://127.0.0.1:8000/").allowed)
            os.environ[config.ENV_SHOP_DEV] = "1"
            self.assertTrue(security.validate_navigation_url("http://127.0.0.1:8000/").allowed)
            self.assertFalse(security.validate_navigation_url("http://evil.example/").allowed)


class IpLiteralParsingTests(unittest.TestCase):
    def test_browser_encodings_parse_to_the_same_address(self) -> None:
        expected = ipaddress.IPv4Address("127.0.0.1")
        for spelling in ("127.0.0.1", "2130706433", "0x7f000001", "0177.0.0.1", "127.1"):
            with self.subTest(spelling=spelling):
                self.assertEqual(security.parse_ip_literal(spelling), expected)
                self.assertTrue(security.is_ip_literal_or_private_host(spelling))

    def test_names_are_not_ip_literals(self) -> None:
        for host in (HOST, "example.com", "123.example.com", "1.2.3.4.5", ""):
            with self.subTest(host=host):
                self.assertIsNone(security.parse_ip_literal(host))
        self.assertFalse(security.is_ip_literal_or_private_host(HOST))

    def test_ipv6_forms(self) -> None:
        self.assertEqual(str(security.parse_ip_literal("[::1]")), "::1")
        self.assertTrue(security.is_ip_literal_or_private_host("::ffff:127.0.0.1"))
        self.assertTrue(security.is_ip_literal_or_private_host("fe80::1%25eth0"))


class SubresourcePolicyTests(unittest.TestCase):
    """Interceptor layer: assets flow freely except ads/IPs/shorteners/schemes."""

    def test_ordinary_cdn_assets_are_allowed(self) -> None:
        for url, kind in (
            ("https://fonts.googleapis.com/css2?family=X", "ResourceTypeStylesheet"),
            (f"https://{HOST}/style.css", "ResourceTypeStylesheet"),
            ("https://cdn.jsdelivr.net/npm/lib.js", "ResourceTypeScript"),
            ("data:image/png;base64,iVBORw0KGgo=", "ResourceTypeImage"),
        ):
            with self.subTest(url=url):
                self.assertTrue(security.evaluate_subresource(url, kind, f"{SHOP}/").allowed)

    def test_ads_trackers_and_popunder_frames_are_blocked(self) -> None:
        for url, kind in (
            ("https://www.google-analytics.com/analytics.js", "ResourceTypeScript"),
            ("https://stats.g.doubleclick.net/x", "ResourceTypeImage"),
            ("https://ads.example.com/../..", "ResourceTypeSubFrame"),  # not an ad domain: allowed below
            ("https://doubleclick.net/ad.html", "ResourceTypeSubFrame"),
            ("https://outbrain.com/widget", "ResourceTypeScript"),
        ):
            with self.subTest(url=url):
                verdict = security.evaluate_subresource(url, kind, f"{SHOP}/")
                if "ads.example.com" in url:
                    self.assertTrue(verdict.allowed)
                else:
                    self.assertFalse(verdict.allowed)
                    self.assertEqual(verdict.reason, security.URL_REASON_AD_DOMAIN)

    def test_ip_shortener_and_plaintext_assets_are_blocked(self) -> None:
        for url, kind in (
            ("https://192.168.0.9/x.js", "ResourceTypeScript"),
            ("http://cdn.example.com/x.png", "ResourceTypeImage"),
            ("https://bit.ly/track", "ResourceTypeSubFrame"),
            ("https://user:pw@example.com/x.js", "ResourceTypeScript"),
            ("file:///etc/passwd", "ResourceTypeScript"),
        ):
            with self.subTest(url=url):
                self.assertFalse(security.evaluate_subresource(url, kind, f"{SHOP}/").allowed)

    def test_data_documents_in_frames_are_blocked(self) -> None:
        verdict = security.evaluate_subresource("data:text/html,<b>x</b>", "ResourceTypeSubFrame", f"{SHOP}/")
        self.assertFalse(verdict.allowed)

    def test_blob_assets_need_an_https_first_party(self) -> None:
        good = security.evaluate_subresource(f"blob:{SHOP}/uuid", "ResourceTypeImage", f"{SHOP}/")
        bad = security.evaluate_subresource("blob:https://192.168.0.1/uuid", "ResourceTypeImage", "http://x/")
        self.assertTrue(good.allowed)
        self.assertFalse(bad.allowed)


class GestureGatingTests(unittest.TestCase):
    """Popups without a user gesture never open a tab, whatever the URL."""

    def setUp(self) -> None:
        self.policy = NavigationPolicy()

    def test_user_click_opens_new_tab(self) -> None:
        # Only the shop tab spawns tabs; a download tab routes shop links
        # back to it and in-scope links onto itself.
        decision = self.policy.decide_shop_new_window(f"{SHOP}/packs/neon-cursor", user_initiated=True)
        self.assertEqual(decision.action, ACTION_OPEN_NEW_TAB)
        decision = self.policy.decide_external_new_window(f"{SHOP}/packs/neon-cursor", user_initiated=True)
        self.assertEqual(decision.action, "focus_shop")
        decision = self.policy.decide_external_new_window(
            f"https://assets.{HOST}/packs/x", user_initiated=True, initial_host=f"assets.{HOST}"
        )
        self.assertEqual(decision.action, "load_in_tab")

    def test_no_gesture_blocks_everything(self) -> None:
        for decide in (self.policy.decide_shop_new_window, self.policy.decide_external_new_window):
            # Default (no gesture information) must be the safe answer.
            decision = decide(f"{SHOP}/packs/neon-cursor")
            self.assertEqual(decision.action, ACTION_BLOCK)
            self.assertEqual(decision.reason, REASON_NO_GESTURE)
            decision = decide(f"{SHOP}/packs/neon-cursor", user_initiated=False)
            self.assertEqual(decision.action, ACTION_BLOCK)

    def test_shop_tab_routes_allowlisted_links_to_new_tabs_only(self) -> None:
        decision = self.policy.decide_shop(f"https://assets.{HOST}/pack")
        self.assertEqual(decision.action, ACTION_OPEN_NEW_TAB)
        blocked = self.policy.decide_shop("https://x.com/BLZ_pixel")
        self.assertEqual(blocked.action, ACTION_BLOCK)
        self.assertEqual(blocked.reason, security.URL_REASON_DOMAIN_NOT_ALLOWED)


class RedirectTrackerTests(unittest.TestCase):
    def test_cross_origin_redirect_chain_is_cut_off(self) -> None:
        tracker = RedirectTracker(max_cross_origin=3, window_seconds=10.0, max_same_url=99)
        self.assertIsNone(tracker.note("https://a.example/", now=0.0))
        self.assertIsNone(tracker.note("https://b.example/", is_redirect=True, now=1.0))
        self.assertIsNone(tracker.note("https://c.example/", is_redirect=True, now=2.0))
        self.assertIsNone(tracker.note("https://d.example/", is_redirect=True, now=3.0))
        self.assertEqual(
            tracker.note("https://e.example/", is_redirect=True, now=4.0),
            REASON_REDIRECT_LIMIT,
        )

    def test_same_url_loop_is_cut_off(self) -> None:
        tracker = RedirectTracker(max_cross_origin=99, window_seconds=10.0, max_same_url=3)
        for tick in range(3):
            self.assertIsNone(tracker.note(f"{SHOP}/loop", is_redirect=True, now=float(tick)))
        self.assertEqual(tracker.note(f"{SHOP}/loop", is_redirect=True, now=3.0), REASON_REDIRECT_LOOP)

    def test_user_clicks_are_not_redirect_hops(self) -> None:
        tracker = RedirectTracker(max_cross_origin=1, window_seconds=10.0, max_same_url=99)
        for tick, host_name in enumerate(("a", "b", "c", "d")):
            self.assertIsNone(
                tracker.note(f"https://{host_name}.example/", is_redirect=False, now=float(tick))
            )

    def test_old_events_expire(self) -> None:
        tracker = RedirectTracker(max_cross_origin=1, window_seconds=10.0, max_same_url=99)
        self.assertIsNone(tracker.note("https://a.example/", now=0.0))
        self.assertIsNone(tracker.note("https://b.example/", is_redirect=True, now=1.0))
        # Long after the window, a fresh chain starts from zero.
        self.assertIsNone(tracker.note("https://c.example/", is_redirect=True, now=100.0))


class DownloadGateTests(unittest.TestCase):
    def test_only_allowlisted_origins_may_download(self) -> None:
        self.assertTrue(security.is_allowed_download_url(f"{SHOP}/files/pack.zip", f"{SHOP}/packs/x"))
        self.assertFalse(security.is_allowed_download_url("https://cdn.example.com/pack.zip", f"{SHOP}/packs/x"))
        self.assertFalse(security.is_allowed_download_url("http://cdn.example.com/pack.zip", f"{SHOP}/packs/x"))

    def test_blob_downloads_need_an_allowlisted_origin(self) -> None:
        self.assertTrue(security.is_allowed_download_url(f"blob:{SHOP}/uuid", f"{SHOP}/packs/x"))
        self.assertFalse(security.is_allowed_download_url("blob:https://evil.example/uuid", f"{SHOP}/packs/x"))
        self.assertFalse(security.is_allowed_download_url(f"blob:{SHOP}/uuid", "http://127.0.0.1/x"))

    def test_executable_and_script_suffixes_are_classified_hostile(self) -> None:
        for name in ("x.exe", "x.msi", "x.bat", "x.cmd", "x.ps1", "x.sh", "x.py", "x.scr", "x.jar", "x.lnk", "x.AppImage", "x.deb"):
            with self.subTest(name=name):
                self.assertTrue(security.is_executable_suffix(name), name)
        for name in ("pack.zip", "arrow.cur", "spin.ani", "pack.cspack"):
            with self.subTest(name=name):
                self.assertFalse(security.is_executable_suffix(name), name)


class ConfigConstantsTests(unittest.TestCase):
    def test_shop_url_points_at_the_worker(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(config.ENV_SHOP_URL, None)
            os.environ.pop(config.ENV_SHOP_API, None)
            self.assertEqual(config.shop_base_url(), SHOP)
            self.assertEqual(config.shop_origin(), SHOP)
            self.assertEqual(config.shop_api_base(), SHOP)

    def test_allowlist_contains_the_shop_host_exactly(self) -> None:
        self.assertIn(HOST, config.ALLOWED_DOMAINS)
        self.assertNotIn("*.workers.dev", config.ALLOWED_DOMAINS)
        for domain in config.ALLOWED_DOMAINS:
            self.assertNotIn("*", domain, "allowlist entries must be exact hosts, never wildcards")

    def test_four_tab_cap(self) -> None:
        self.assertEqual(config.MAX_TABS, 4)


if __name__ == "__main__":
    unittest.main()
