"""Shop hardening layers 1–4 — pure-logic tests (all Qt-free).

Covers, beyond ``test_shop_url_policy.py``:

* Layer 1 — the context-scoped guard inside a download tab
  (``security.validate_download_context_url`` + ``DOWNLOAD_PATH_RULES``);
* Layer 2 — per-hop redirect re-validation (``RedirectTracker.check``),
  open-redirect query parameters, and the request-interceptor policy
  (``security.evaluate_request_filter``: Ping / SubFrame / ad Script);
* Layer 3 — brand-stuffing & typosquat detection, money-shortener domains,
  and the offline threat-snapshot hook;
* Layer 4 — the download file-name whitelist (double extensions included).

GUI-bound behaviour (tab roles in the window, the confirmation dialog) is
covered in ``tests/ui`` where QtWidgets is available.
"""

from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path

# See test_shop_url_policy.py: stub the Qt-pulling parent package when the
# GUI stack is unavailable so the Qt-free shop modules stay testable.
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
from cursor_shuffle.ui.shop.pages import RedirectTracker  # noqa: E402

HOST = "cursor-shuffle-api.tx207xa.workers.dev"
SHOP = f"https://{HOST}"


def setUpModule() -> None:
    os.environ.pop(config.ENV_SHOP_DEV, None)


def tearDownModule() -> None:
    security.set_threat_snapshot([])


class BrandAndShortenerTests(unittest.TestCase):
    """Layer 3: look-alike brands and money shorteners get precise refusals."""

    def assert_refused(self, url: str, reason: str) -> None:
        verdict = security.validate_navigation_url(url)
        self.assertFalse(verdict.allowed, url)
        self.assertEqual(verdict.reason, reason, url)

    def test_brand_stuffed_subdomains(self) -> None:
        for url in (
            "https://github.com.download-free.xyz/releases",
            "https://secure.paypal.com.evil.example/login",
            "https://www.microsoft.com.phish.example/",
            "https://notgithub.com/x",
            "https://github-downloads.xyz/x",
        ):
            with self.subTest(url=url):
                self.assert_refused(url, security.URL_REASON_BRAND_IMPERSONATION)

    def test_typosquats(self) -> None:
        for url in (
            "https://githuub.com/x",
            "https://gooogle.com/x",
            "https://microsft.com/x",
            "https://paypa1.com/x",
            "https://githbu.com/x",  # adjacent transposition
        ):
            with self.subTest(url=url):
                self.assert_refused(url, security.URL_REASON_TYPOSQUAT)

    def test_real_brand_hosts_are_plain_not_allowed_not_impersonation(self) -> None:
        # github.com itself is simply not on the shop allowlist; the reason
        # must not claim impersonation for the genuine brand host.
        self.assert_refused("https://github.com/tx207/cursor-shuffle",
                            security.URL_REASON_DOMAIN_NOT_ALLOWED)
        self.assert_refused("https://www.github.com/x",
                            security.URL_REASON_DOMAIN_NOT_ALLOWED)

    def test_money_and_survey_shorteners(self) -> None:
        for host in ("linkvertise.com", "ouo.io", "work.ink", "shrinkme.io",
                     "adf.ly", "bc.vc", "exe.io", "ouo.press"):
            with self.subTest(host=host):
                self.assert_refused(f"https://{host}/abc123", security.URL_REASON_SHORTENER)
                self.assertTrue(security.is_url_shortener_host(host))

    def test_shop_host_is_never_flagged_as_brand(self) -> None:
        self.assertEqual(security.brand_impersonation_reason(HOST), "")
        self.assertEqual(security.brand_impersonation_reason(f"cdn.{HOST}"), "")
        self.assertTrue(security.validate_navigation_url(f"https://cdn.{HOST}/x").allowed)


class ThreatSnapshotTests(unittest.TestCase):
    """Layer 3 hook: an offline snapshot file can be installed, never fetched."""

    def tearDown(self) -> None:
        security.set_threat_snapshot([])

    def test_parse_handles_comments_urls_and_bare_domains(self) -> None:
        parsed = security.parse_threat_snapshot(
            "# exported list\n"
            "\n"
            "evil.example\n"
            "https://bad.example/path?x=1\n"
            "sub.threat.example/malware\n"
            "  spaced.example  \n"
            "no-dot-entry\n"
        )
        self.assertEqual(parsed, frozenset({
            "evil.example", "bad.example", "sub.threat.example", "spaced.example",
        }))

    def test_installed_snapshot_blocks_navigation_and_subresources(self) -> None:
        count = security.set_threat_snapshot("evil.example\nbad.example/path\n")
        self.assertEqual(count, 2)
        verdict = security.validate_navigation_url("https://evil.example/x")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, security.URL_REASON_THREAT_DOMAIN)
        # Subdomains on a dot boundary are covered…
        self.assertTrue(security.is_threat_domain_host("a.evil.example"))
        # …but a merely similar name is not.
        self.assertFalse(security.is_threat_domain_host("notevil.example"))
        sub = security.evaluate_subresource("https://bad.example/tracker.js", "script")
        self.assertFalse(sub.allowed)
        self.assertEqual(sub.reason, security.URL_REASON_THREAT_DOMAIN)

    def test_clearing_the_snapshot_restores_normal_policy(self) -> None:
        security.set_threat_snapshot(["evil.example"])
        security.set_threat_snapshot([])
        self.assertEqual(security.threat_snapshot_count(), 0)
        self.assertFalse(security.is_threat_domain_host("evil.example"))


class OpenRedirectTests(unittest.TestCase):
    """Layer 2: ``?url=``-style parameters cannot bounce the user off-scope."""

    def assert_blocked(self, url: str) -> None:
        verdict = security.validate_navigation_url(url)
        self.assertFalse(verdict.allowed, url)
        self.assertEqual(verdict.reason, security.URL_REASON_OPEN_REDIRECT, url)

    def test_absolute_targets_off_allowlist_are_blocked(self) -> None:
        for url in (
            f"{SHOP}/out?url=https://evil.example/x",
            f"{SHOP}/out?url=https%3A%2F%2Fevil.example%2Fx",
            f"{SHOP}/out?url=https%253A%252F%252Fevil.example",  # double-encoded
            f"{SHOP}/r?redirect=https://evil.example/",
            f"{SHOP}/r?redirect_url=https://192.168.0.1/admin",
            f"{SHOP}/r?goto=javascript:alert(1)",
            f"{SHOP}/r?next=http://127.0.0.1/x",
            f"{SHOP}/r?dest=https://bit.ly/abc",
            f"{SHOP}/r?target=//evil.example/x",
            f"{SHOP}/r?return_url=https://user:pw@evil.example/",
        ):
            with self.subTest(url=url):
                self.assert_blocked(url)

    def test_relative_and_in_scope_targets_are_fine(self) -> None:
        for url in (
            f"{SHOP}/out?url=/packs/neon-cursor",
            f"{SHOP}/out?next=/catalog?page=2",
            f"{SHOP}/out?url=https://cdn.{HOST}/pack.zip",
            f"{SHOP}/out?url=https://{HOST}/packs/x",
            f"{SHOP}/catalog?search=redirect",  # not a redirect *parameter*
            f"{SHOP}/catalog?q=https://evil.example",  # unknown key: not ours to chase
        ):
            with self.subTest(url=url):
                self.assertTrue(security.validate_navigation_url(url).allowed, url)

    def test_finder_reports_the_target(self) -> None:
        found = security.find_open_redirect_target(f"{SHOP}/out?url=https%3A%2F%2Fevil.example%2Fx")
        self.assertEqual(found, "https://evil.example/x")
        self.assertEqual(security.find_open_redirect_target(f"{SHOP}/packs/x"), "")


class ContextGuardTests(unittest.TestCase):
    """Layer 1: a download tab may only wander inside its own scope."""

    RULES = {"files.example.com": ("/releases/", "/files/")}

    def decide(self, url: str, **kw) -> security.UrlVerdict:
        kw.setdefault("initial_host", "files.example.com")
        kw.setdefault("path_rules", self.RULES)
        kw.setdefault("cdn_hosts", ("cdn-files.example.net",))
        return security.validate_download_context_url(url, **kw)

    def test_initial_host_with_matching_path_passes(self) -> None:
        self.assertTrue(self.decide("https://files.example.com/releases/pack.zip").allowed)
        self.assertTrue(self.decide("https://files.example.com/files/pack.zip").allowed)

    def test_initial_host_with_wrong_path_is_blocked(self) -> None:
        verdict = self.decide("https://files.example.com/login")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, security.URL_REASON_PATH_NOT_ALLOWED)
        verdict = self.decide("https://files.example.com/explore")
        self.assertEqual(verdict.reason, security.URL_REASON_PATH_NOT_ALLOWED)

    def test_true_subdomain_of_initial_host_passes(self) -> None:
        self.assertTrue(self.decide("https://www.files.example.com/releases/x").allowed)

    def test_third_party_domain_is_out_of_scope(self) -> None:
        verdict = self.decide("https://totally-unrelated.example/banner")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, security.URL_REASON_OUTSIDE_CONTEXT)
        self.assertEqual(verdict.host, "totally-unrelated.example")

    def test_cdn_host_passes_without_path_rule(self) -> None:
        self.assertTrue(self.decide("https://cdn-files.example.net/any/path.zip").allowed)
        self.assertTrue(self.decide("https://dl.cdn-files.example.net/pack.zip").allowed)

    def test_open_redirect_inside_scope_is_still_blocked(self) -> None:
        verdict = self.decide("https://files.example.com/releases/go?url=https://evil.example/")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, security.URL_REASON_OPEN_REDIRECT)

    def test_shop_host_exact_passes_sibling_subdomain_does_not(self) -> None:
        # Scoped to a shop subdomain, the shop host itself is in scope…
        self.assertTrue(self.decide(f"https://{HOST}/api/download?id=1").allowed)
        # …but a *sibling* shop subdomain is a different scope.
        verdict = self.decide(f"https://other.{HOST}/pack.zip")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, security.URL_REASON_OUTSIDE_CONTEXT)

    def test_generics_still_apply_inside_context(self) -> None:
        self.assertEqual(self.decide("http://files.example.com/releases/x").reason,
                         security.URL_REASON_BLOCKED_SCHEME)
        self.assertEqual(self.decide("https://files.example.com:8443/releases/x").reason,
                         security.URL_REASON_BLOCKED_PORT)
        self.assertEqual(self.decide("https://user@files.example.com/releases/x").reason,
                         security.URL_REASON_USERINFO)
        self.assertEqual(self.decide("https://10.0.0.5/releases/x").reason,
                         security.URL_REASON_PRIVATE_HOST)

    def test_no_path_rules_means_no_path_restriction(self) -> None:
        verdict = security.validate_download_context_url(
            "https://files.example.com/anything",
            initial_host="files.example.com", path_rules={},
        )
        self.assertTrue(verdict.allowed)


class RequestFilterTests(unittest.TestCase):
    """Layer 2: the interceptor's per-resource-type decisions."""

    def test_ping_beacons_are_always_blocked(self) -> None:
        for url in (f"https://{HOST}/beacon", "https://evil.example/ping"):
            with self.subTest(url=url):
                verdict = security.evaluate_request_filter(url, "ResourceTypePing")
                self.assertFalse(verdict.allowed)
                self.assertEqual(verdict.reason, security.URL_REASON_PING_BLOCKED)

    def test_third_party_subframes_blocked_shop_subframes_allowed(self) -> None:
        blocked = security.evaluate_request_filter("https://evil.example/ad.html", "ResourceTypeSubFrame")
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, security.URL_REASON_SUBFRAME_DOMAIN)
        allowed = security.evaluate_request_filter(f"https://cdn.{HOST}/frame", "ResourceTypeSubFrame")
        self.assertTrue(allowed.allowed)

    def test_ad_scripts_blocked_but_legit_assets_load(self) -> None:
        self.assertFalse(
            security.evaluate_request_filter("https://ads.doubleclick.net/inpage.js", "ResourceTypeScript").allowed
        )
        self.assertFalse(
            security.evaluate_request_filter("https://www.googletagmanager.com/gtm.js", "ResourceTypeXhr").allowed
        )
        for url, kind in (
            ("https://fonts.googleapis.com/css2?family=Inter", "ResourceTypeStylesheet"),
            ("https://fonts.gstatic.com/font.woff2", "ResourceTypeFontResource"),
            ("https://images.example.net/hero.png", "ResourceTypeImage"),
            (f"https://cdn.{HOST}/app.js", "ResourceTypeScript"),
        ):
            with self.subTest(url=url):
                self.assertTrue(security.evaluate_request_filter(url, kind).allowed, url)

    def test_main_frame_is_deferred_to_navigation_policy(self) -> None:
        # The interceptor must not swallow main-frame decisions (the policy
        # explains refusals); even an off-allowlist host passes *here* and
        # is refused by NavigationPolicy instead.
        verdict = security.evaluate_request_filter("https://evil.example/page", "ResourceTypeMainFrame")
        self.assertTrue(verdict.allowed)

    def test_plaintext_and_data_frames_blocked(self) -> None:
        self.assertFalse(
            security.evaluate_request_filter("http://cdn.example.net/x.js", "ResourceTypeScript").allowed
        )
        verdict = security.evaluate_request_filter("data:text/html,<script>1</script>", "ResourceTypeSubFrame")
        self.assertFalse(verdict.allowed)
        # Inline data: *assets* (images) remain fine.
        self.assertTrue(
            security.evaluate_request_filter("data:image/png;base64,iVBORw0KGgo=", "ResourceTypeImage").allowed
        )

    def test_suffix_matching_is_on_dot_boundaries(self) -> None:
        # notdoubleclick.net is not doubleclick.net (and is not blocked as an
        # image); ads.doubleclick.net is.
        self.assertTrue(
            security.evaluate_request_filter("https://notdoubleclick.net/x.png", "ResourceTypeImage").allowed
        )
        self.assertFalse(
            security.evaluate_request_filter("https://ads.doubleclick.net/x.png", "ResourceTypeImage").allowed
        )
        # The brand suffix is in the *middle* here: as a mere image host this
        # is down to the navigation policy if it is ever loaded as a page.
        self.assertTrue(
            security.evaluate_request_filter(
                "https://doubleclick.net.evil.example/x.png", "ResourceTypeImage"
            ).allowed
        )


class RedirectHopTests(unittest.TestCase):
    """Layer 2: every redirect hop re-runs the tab's full policy."""

    def _validator(self, url: str) -> security.UrlVerdict:
        return security.validate_download_context_url(url, initial_host="files.example.com")

    def test_hop_outside_allowlist_is_cut_immediately(self) -> None:
        tracker = RedirectTracker()
        self.assertIsNone(tracker.check("https://files.example.com/a", is_redirect=True, validator=self._validator))
        reason = tracker.check("https://evil.example/b", is_redirect=True, validator=self._validator)
        self.assertEqual(reason, security.URL_REASON_OUTSIDE_CONTEXT)

    def test_cross_origin_hop_budget(self) -> None:
        tracker = RedirectTracker(max_cross_origin=3)
        always_ok = lambda url: security.UrlVerdict(True, "ok")  # noqa: E731
        self.assertIsNone(tracker.check("https://a.example/0", validator=always_ok))
        for index in range(1, 4):
            self.assertIsNone(
                tracker.check(f"https://a{index}.example/{index}", is_redirect=True, validator=always_ok)
            )
        reason = tracker.check("https://a4.example/4", is_redirect=True, validator=always_ok)
        self.assertEqual(reason, "redirect_limit")

    def test_non_redirect_navigations_are_not_hop_validated(self) -> None:
        calls: list[str] = []

        def spy(url: str) -> security.UrlVerdict:
            calls.append(url)
            return security.UrlVerdict(False, "should_not_be_seen")

        tracker = RedirectTracker()
        self.assertIsNone(tracker.check("https://files.example.com/start", is_redirect=False, validator=spy))
        self.assertEqual(calls, [], "only redirect hops are re-validated")


class DownloadFilenameWhitelistTests(unittest.TestCase):
    """Layer 4: suffix whitelist + double-extension defence."""

    def test_allowed_formats(self) -> None:
        for name in ("pack.zip", "pack.rar", "pack.7z", "pack.tar", "pack.tar.gz",
                     "pack.tgz", "arrow.cur", "spin.ani", "pack.cspack",
                     "desktop.theme", "install.inf", "preview.png", "PACK.ZIP"):
            with self.subTest(name=name):
                allowed, reason, _clean = security.classify_download_filename(name)
                self.assertTrue(allowed, name)
                self.assertEqual(reason, security.URL_REASON_OK)

    def test_dangerous_and_double_extensions(self) -> None:
        for name in ("pack.zip.exe", "cursor.cur.bat", "pack.html.zip", "pack.zip.scr",
                     "x.tar.gz.msi", "evil.svg", "page.html", "page.htm", "tool.py",
                     "run.sh", "install.ps1", "app.AppImage", "lib.dll", "setup.msi"):
            with self.subTest(name=name):
                allowed, reason, _clean = security.classify_download_filename(name)
                self.assertFalse(allowed, name)
                self.assertEqual(reason, "blocked_file_type", name)

    def test_extensionless_and_empty_names(self) -> None:
        allowed, _reason, _clean = security.classify_download_filename("download")
        self.assertFalse(allowed)
        allowed, reason, clean = security.classify_download_filename("...")
        self.assertFalse(allowed)
        self.assertEqual(clean, "")
        self.assertEqual(reason, security.URL_REASON_BAD_URL)

    def test_traversal_is_sanitised_before_classification(self) -> None:
        allowed, _reason, clean = security.classify_download_filename("../../evil.cur")
        self.assertTrue(allowed)
        self.assertEqual(clean, "evil.cur")
        allowed, _reason, clean = security.classify_download_filename("C:\\temp\\pack.zip")
        self.assertTrue(allowed)
        self.assertEqual(clean, "pack.zip")

    def test_reserved_device_name_is_neutralised(self) -> None:
        allowed, _reason, clean = security.classify_download_filename("CON.zip")
        self.assertTrue(allowed)
        self.assertEqual(clean, "_CON.zip")


class PolicyOpenRedirectTests(unittest.TestCase):
    """The shop-origin early-allow branches must not skip Layer 2.

    Regression: ``decide_shop`` returned ALLOW for same-origin URLs before
    the open-redirect check inside the validators ran, and the download
    tab's downloadable-file exemption had the same hole.
    """

    def setUp(self) -> None:
        from cursor_shuffle.ui.shop.pages import NavigationPolicy

        self.policy = NavigationPolicy(
            shop_origin=SHOP,
            download_hosts=(HOST,),
            cdn_hosts=("cdn-files.example.net",),
            path_rules={"files.example.com": ("/releases/",)},
            shop_domains=(HOST,),
        )

    def test_shop_same_origin_open_redirect_blocked(self) -> None:
        from cursor_shuffle.ui.shop.pages import ACTION_BLOCK

        decision = self.policy.decide_shop(f"{SHOP}/out?url=https://evil.example/x")
        self.assertEqual(decision.action, ACTION_BLOCK)
        self.assertEqual(decision.reason, security.URL_REASON_OPEN_REDIRECT)

    def test_shop_same_origin_relative_target_allowed(self) -> None:
        decision = self.policy.decide_shop(f"{SHOP}/out?next=/packs/x")
        self.assertTrue(decision.allowed)

    def test_download_tab_shop_file_exemption_cannot_smuggle_redirect(self) -> None:
        from cursor_shuffle.ui.shop.pages import ACTION_BLOCK

        decision = self.policy.decide_external(
            f"{SHOP}/files/pack.zip?url=https://evil.example/x",
            initial_host="files.example.com",
        )
        self.assertEqual(decision.action, ACTION_BLOCK)
        self.assertEqual(decision.reason, security.URL_REASON_OPEN_REDIRECT)

    def test_download_tab_legit_cdn_redirect_param_allowed(self) -> None:
        from urllib.parse import quote

        target = quote("https://cdn-files.example.net/files/pack.zip", safe="")
        decision = self.policy.decide_external(
            f"https://files.example.com/releases/go?redirect={target}",
            initial_host="files.example.com",
        )
        self.assertTrue(decision.allowed, decision.reason)


class LayerConfigTests(unittest.TestCase):
    """The Layer-1 config surface the user will hand-audit later."""

    def test_shop_origin_domains_is_exactly_the_worker_host(self) -> None:
        self.assertEqual(config.SHOP_ORIGIN_DOMAINS, (HOST,))

    def test_download_allowlist_has_no_wildcards(self) -> None:
        self.assertIn(HOST, config.DOWNLOAD_HOST_ALLOWLIST)
        for domain in config.DOWNLOAD_HOST_ALLOWLIST:
            self.assertNotIn("*", domain)
            self.assertNotIn("://", domain)

    def test_legacy_alias_matches_the_download_allowlist(self) -> None:
        self.assertEqual(config.ALLOWED_DOMAINS, config.DOWNLOAD_HOST_ALLOWLIST)

    def test_path_rules_and_cdn_structures_exist(self) -> None:
        self.assertIsInstance(config.DOWNLOAD_PATH_RULES, dict)
        self.assertIsInstance(config.DOWNLOAD_CDN_ALLOWLIST, tuple)

    def test_download_suffix_whitelist_shape(self) -> None:
        for suffix in (".zip", ".rar", ".7z", ".tar", ".gz", ".cur", ".ani", ".cspack", ".png"):
            self.assertIn(suffix, config.DOWNLOAD_ALLOWED_SUFFIXES)
        for suffix in (".exe", ".html", ".svg", ".py", ".sh", ".msi"):
            self.assertNotIn(suffix, config.DOWNLOAD_ALLOWED_SUFFIXES)

    def test_gesture_grace_is_positive_and_short(self) -> None:
        self.assertGreater(config.DOWNLOAD_GESTURE_GRACE_SECONDS, 0)
        self.assertLessEqual(config.DOWNLOAD_GESTURE_GRACE_SECONDS, 60)


if __name__ == "__main__":
    unittest.main()
