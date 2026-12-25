"""M3 — every ShopBridge slot is unit-tested; bad parameters return ok:false.

The spec's acceptance criterion for M3 is explicit: *every slot has a unit test,
and a wrong parameter returns* ``{ok: false}`` *without raising*.  An exception
escaping a Qt slot called from ``QWebChannel`` is invisible to the page and can
tear the channel down, so "never raises" is itself part of the contract and is
asserted here for every slot.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shop_fakes import FakeHost  # noqa: E402

from cursor_shuffle.ui.shop import config  # noqa: E402
from cursor_shuffle.ui.shop.bridge import (  # noqa: E402
    ERR_BAD_PACK_ID,
    ERR_BAD_PARAM,
    ERR_BAD_URL,
    ERR_MAX_TABS,
    ERR_NETWORK,
    ERR_NOT_ALLOWED,
    ERR_NOT_INSTALLED,
    ERR_NOT_SHOP_TAB,
    ERR_NO_TAB2,
    ERR_UNAVAILABLE,
    ERR_UNAUTHORIZED,
    ShopBridge,
)
from cursor_shuffle.ui.shop.steam_auth import (  # noqa: E402
    STATUS_OK,
    STATUS_SIGNED_OUT,
    AuthSession,
    FakeAuthProvider,
)

ORIGIN = "https://cursor-shuffle-api.tx207xa.workers.dev"
APP: QApplication | None = None


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


#: Values JavaScript can actually deliver that must always be rejected.
BAD_STRINGS = (None, 123, 4.5, [], {}, True, "", "x" * 5000, "with\nnewline", "nul\x00byte")
BAD_URLS = (
    None, 42, "", "not a url", "http://example.com", "file:///etc/passwd",
    "javascript:alert(1)", "data:text/html,x", "//evil.example", "https://",
    "https://user:pw@example.com/x", "https://" + "a" * 4000,
)
BAD_SLUGS = (
    None, 42, "", "UPPER", "has space", "../etc/passwd", "a/b", "-leading",
    "trailing-", "double--hyphen", "under_score", "dot.ted", "x" * 200,
    "https://example.com", "<script>", "id;rm -rf /",
)


class BridgeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.host = FakeHost()
        self.auth = FakeAuthProvider()
        self.bridge = ShopBridge(None, auth=self.auth, host=self.host)

    def tearDown(self) -> None:
        self.bridge.shutdown()
        self.bridge.deleteLater()
        QApplication.processEvents()

    def assertOk(self, result) -> None:
        self.assertIsInstance(result, dict)
        self.assertTrue(result.get("ok"), f"expected ok, got {result}")
        self.assertIsNone(result.get("error"))

    def assertErr(self, result, code: str | None = None) -> None:
        self.assertIsInstance(result, dict)
        self.assertFalse(result.get("ok"), f"expected failure, got {result}")
        if code is not None:
            self.assertEqual(result.get("error"), code)

    def call_never_raises(self, slot_name: str, *args):
        """Calling a slot with hostile input must return a dict, never raise."""
        slot = getattr(self.bridge, slot_name)
        try:
            result = slot(*args)
        except Exception as exc:  # noqa: BLE001 - that is the assertion
            self.fail(f"{slot_name}({args!r}) raised {exc!r} instead of returning ok:false")
        self.assertIsInstance(result, dict, f"{slot_name} must return a dict")
        self.assertIn("ok", result)
        self.assertFalse(result["ok"], f"{slot_name}({args!r}) must not report success")
        self.assertTrue(result.get("error"), f"{slot_name} must explain the refusal")
        return result


class GetAppStateTests(BridgeTestCase):
    def test_returns_the_documented_shape(self) -> None:
        state = self.bridge.getAppState()
        self.assertOk(state)
        for key in ("apiVersion", "appVersion", "platform", "auth", "installed", "activePackId", "downloads"):
            self.assertIn(key, state, f"getAppState() must expose {key}")
        self.assertEqual(state["apiVersion"], config.BRIDGE_API_VERSION)
        self.assertIn(state["platform"], ("windows", "linux"))

    def test_reports_installed_and_active_packs(self) -> None:
        state = self.bridge.getAppState()
        self.assertEqual(state["installed"], ["neon-cursor", "ocean-pack"])
        self.assertEqual(state["activePackId"], "neon-cursor")

    def test_reports_signed_out_by_default_without_faking_a_purchase(self) -> None:
        state = self.bridge.getAppState()
        self.assertEqual(state["auth"]["status"], STATUS_SIGNED_OUT)
        self.assertIsNone(state["auth"]["session"],
                          "an unauthenticated build must never report a session")

    def test_get_client_state_is_an_alias(self) -> None:
        self.assertEqual(self.bridge.getClientState()["apiVersion"], self.bridge.getAppState()["apiVersion"])

    def test_hostile_ids_from_the_host_are_filtered_out(self) -> None:
        self.host.installed = ["neon-cursor", "../etc/passwd", "UPPER", 42, None, "ok-pack"]
        state = self.bridge.getAppState()
        self.assertEqual(state["installed"], ["neon-cursor", "ok-pack"])

    def test_unknown_active_pack_is_reported_as_none(self) -> None:
        self.host.active = "../../etc"
        self.assertIsNone(self.bridge.getAppState()["activePackId"])

    def test_never_raises_when_the_host_explodes(self) -> None:
        class ExplodingHost(FakeHost):
            def installed_pack_ids(self):
                raise RuntimeError("boom")

            def app_state(self):
                raise RuntimeError("boom")

        bridge = ShopBridge(None, auth=self.auth, host=ExplodingHost())
        try:
            state = bridge.getAppState()
            self.assertIsInstance(state, dict)
        finally:
            bridge.shutdown()


class OriginGuardTests(BridgeTestCase):
    """Every slot checks that Tab 1 is really showing the shop origin."""

    def test_all_slots_refuse_when_the_page_navigated_away(self) -> None:
        self.host.page_url = "https://evil.example/fake-shop"
        self.assertErr(self.bridge.getAppState(), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.requestAuth(), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.openExternal("https://x.com/BLZ_pixel"), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.applyPack("neon-cursor"), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.addToShuffleBag("neon-cursor"), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.cancelDownload("abc123"), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.openDownloadPage("neon-cursor", "https://example.com/x"), ERR_NOT_ALLOWED)
        self.assertErr(self.bridge.downloadPack("neon-cursor"), ERR_NOT_ALLOWED)

    def test_a_lookalike_origin_is_refused(self) -> None:
        for url in ("https://cursor-shuffle-api.tx207xa.workers.dev.evil.example/",
                    "https://cursor-shuffle-api.tx207xa.workers.dev@evil.example/"):
            with self.subTest(url=url):
                self.host.page_url = url
                self.assertErr(self.bridge.applyPack("neon-cursor"), ERR_NOT_ALLOWED)

    def test_same_origin_is_accepted(self) -> None:
        self.host.page_url = f"{ORIGIN}/catalog?page=2"
        self.assertOk(self.bridge.applyPack("neon-cursor"))

    def test_no_page_url_yet_still_works(self) -> None:
        self.host.page_url = ""
        self.assertOk(self.bridge.applyPack("neon-cursor"))


class TabRoleGuardTests(BridgeTestCase):
    """Navigation/opening slots are pinned-shop-tab privileges (Layer 1).

    The bridge object has no channel on download tabs, but the role check is
    the explicit second line: anything attributed to a non-shop tab is
    refused as ``not_shop_tab`` and opens nothing.
    """

    def setUp(self) -> None:
        super().setUp()
        self.host.tab_role = "download"

    def test_open_external_is_refused_from_a_download_tab(self) -> None:
        self.assertErr(self.bridge.openExternal("https://cursor-shuffle-api.tx207xa.workers.dev/packs/x"),
                       ERR_NOT_SHOP_TAB)
        self.assertErr(self.bridge.openExternalUrl("https://cursor-shuffle-api.tx207xa.workers.dev/packs/x"),
                       ERR_NOT_SHOP_TAB)
        self.assertEqual(self.host.opened_external, [])

    def test_open_download_page_is_refused_from_a_download_tab(self) -> None:
        self.assertErr(
            self.bridge.openDownloadPage("neon-cursor", "https://cursor-shuffle-api.tx207xa.workers.dev/pack"),
            ERR_NOT_SHOP_TAB,
        )
        self.assertErr(
            self.bridge.openDownloadTab("https://cursor-shuffle-api.tx207xa.workers.dev/pack"),
            ERR_NOT_SHOP_TAB,
        )
        self.assertEqual(self.host.opened_pages, [])

    def test_download_pack_is_refused_from_a_download_tab(self) -> None:
        self.assertErr(self.bridge.downloadPack("neon-cursor"), ERR_NOT_SHOP_TAB)

    def test_shop_tab_role_is_accepted(self) -> None:
        self.host.tab_role = "shop"
        self.assertOk(self.bridge.openExternal("https://cursor-shuffle-api.tx207xa.workers.dev/packs/x"))


class RequestAuthTests(BridgeTestCase):
    def test_starts_authentication_and_returns_immediately(self) -> None:
        self.auth.result_status = STATUS_OK
        self.auth.session = AuthSession(token="tok-123", steam_id="7656", expires_at=time.time() + 600)
        result = self.bridge.requestAuth()
        self.assertOk(result)
        deadline = time.time() + 2
        while self.auth.start_calls == 0 and time.time() < deadline:
            QApplication.processEvents()
        self.assertEqual(self.auth.start_calls, 1)

    def test_auth_result_arrives_on_the_signal(self) -> None:
        received: list[dict] = []
        self.bridge.authChanged.connect(received.append)
        self.auth.result_status = STATUS_OK
        self.auth.session = AuthSession(token="tok-123", steam_id="7656")
        self.bridge.requestAuth()
        deadline = time.time() + 2
        while len(received) < 2 and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        self.assertTrue(received, "authChanged must be emitted")
        self.assertEqual(received[-1]["status"], STATUS_OK)
        self.assertEqual(received[-1]["session"]["token"], "tok-123")

    def test_reports_unavailable_without_a_provider(self) -> None:
        bridge = ShopBridge(None, auth=None, host=self.host)
        try:
            self.assertErr(bridge.requestAuth(), ERR_UNAVAILABLE)
        finally:
            bridge.shutdown()

    def test_failure_is_reported_not_raised(self) -> None:
        received: list[dict] = []
        self.bridge.authChanged.connect(received.append)
        self.auth.result_status = "failed"
        self.auth.error = "steam_unavailable"
        self.bridge.requestAuth()
        deadline = time.time() + 2
        while len(received) < 2 and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        self.assertEqual(received[-1]["status"], "failed")
        self.assertEqual(received[-1]["error"], "steam_unavailable")


class OpenExternalTests(BridgeTestCase):
    """``openExternal`` opens an in-app tab — it never leaves for the browser."""

    def test_opens_a_valid_allowlisted_url_in_app(self) -> None:
        url = f"{ORIGIN}/packs/neon-cursor"
        self.assertOk(self.bridge.openExternal(url))
        self.assertEqual(self.host.opened_external, [url])

    def test_english_alias_behaves_the_same(self) -> None:
        url = f"{ORIGIN}/packs/ocean-pack"
        self.assertOk(self.bridge.openExternalUrl(url))
        self.assertIn(url, self.host.opened_external)

    def test_off_allowlist_urls_are_refused_not_sent_outside(self) -> None:
        for url in ("https://x.com/BLZ_pixel", "https://ko-fi.com/blz_404", "https://example.com/x"):
            with self.subTest(url=url):
                self.assertErr(self.bridge.openExternal(url), ERR_BAD_URL)
        self.assertEqual(self.host.opened_external, [])

    def test_tab_cap_is_reported_as_max_tabs(self) -> None:
        self.host.allow_external = False
        self.host.block_reason = "max_tabs"
        self.assertErr(self.bridge.openExternal(f"{ORIGIN}/packs/neon-cursor"), ERR_MAX_TABS)

    def test_bad_urls_return_ok_false_and_never_open_anything(self) -> None:
        for url in BAD_URLS:
            with self.subTest(url=url):
                result = self.call_never_raises("openExternal", url)
                self.assertIn(result["error"], (ERR_BAD_URL, ERR_BAD_PARAM))
        self.assertEqual(self.host.opened_external, [])

    def test_dangerous_schemes_are_refused(self) -> None:
        for url in ("http://x.com", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x"):
            with self.subTest(url=url):
                self.assertErr(self.bridge.openExternal(url), ERR_BAD_URL)
        self.assertEqual(self.host.opened_external, [])

    def test_unavailable_host_reports_unavailable(self) -> None:
        self.host.allow_external = False
        self.assertErr(self.bridge.openExternal(f"{ORIGIN}/packs/neon-cursor"), ERR_UNAVAILABLE)


class OpenDownloadPageTests(BridgeTestCase):
    def test_opens_tab_two(self) -> None:
        url = f"{ORIGIN}/pack"
        self.assertOk(self.bridge.openDownloadPage("neon-cursor", url))
        self.assertEqual(self.host.opened_pages, [("neon-cursor", url, "")])

    def test_english_alias_accepts_a_title(self) -> None:
        self.assertOk(self.bridge.openDownloadTab(f"{ORIGIN}/pack", "Neon Cursor"))
        self.assertEqual(self.host.opened_pages[-1][2], "Neon Cursor")

    def test_bad_pack_ids_are_refused(self) -> None:
        for slug in BAD_SLUGS:
            with self.subTest(slug=slug):
                result = self.call_never_raises("openDownloadPage", slug, "https://example.com/x")
                self.assertEqual(result["error"], ERR_BAD_PACK_ID)
        self.assertEqual(self.host.opened_pages, [])

    def test_bad_urls_are_refused(self) -> None:
        for url in BAD_URLS:
            with self.subTest(url=url):
                result = self.call_never_raises("openDownloadPage", "neon-cursor", url)
                self.assertEqual(result["error"], ERR_BAD_URL)
        self.assertEqual(self.host.opened_pages, [])

    def test_dangerous_schemes_are_refused(self) -> None:
        for url in ("http://example.com/x", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x"):
            with self.subTest(url=url):
                self.assertErr(self.bridge.openDownloadPage("neon-cursor", url), ERR_BAD_URL)
        self.assertEqual(self.host.opened_pages, [])

    def test_missing_tab_two_is_reported(self) -> None:
        self.host.allow_tab2 = False
        self.assertErr(self.bridge.openDownloadPage("neon-cursor", f"{ORIGIN}/x"), ERR_NO_TAB2)


class ApplyAndBagTests(BridgeTestCase):
    def test_applies_an_installed_pack(self) -> None:
        self.assertOk(self.bridge.applyPack("neon-cursor"))
        self.assertEqual(self.host.applied, ["neon-cursor"])

    def test_adds_an_installed_pack_to_the_shuffle_bag(self) -> None:
        self.assertOk(self.bridge.addToShuffleBag("ocean-pack"))
        self.assertEqual(self.host.bagged, ["ocean-pack"])

    def test_unknown_pack_is_refused(self) -> None:
        self.assertErr(self.bridge.applyPack("not-installed"), ERR_NOT_INSTALLED)
        self.assertErr(self.bridge.addToShuffleBag("not-installed"), ERR_NOT_INSTALLED)
        self.assertEqual(self.host.applied, [])

    def test_bad_slugs_are_refused(self) -> None:
        for slug in BAD_SLUGS:
            with self.subTest(slug=slug):
                self.assertErr(self.call_never_raises("applyPack", slug), ERR_BAD_PACK_ID)
                self.assertErr(self.call_never_raises("addToShuffleBag", slug), ERR_BAD_PACK_ID)
        self.assertEqual(self.host.applied, [])
        self.assertEqual(self.host.bagged, [])


class CancelDownloadTests(BridgeTestCase):
    def test_cancels_a_known_download(self) -> None:
        result = self.bridge.cancelDownload("abc123")
        self.assertOk(result)
        self.assertTrue(result["cancelled"])
        self.assertEqual(self.host.cancelled, ["abc123"])

    def test_bad_ids_are_refused(self) -> None:
        for value in (None, 42, "", "../etc", "a/b", "x" * 500, "id with space"):
            with self.subTest(value=value):
                result = self.call_never_raises("cancelDownload", value)
                self.assertEqual(result["error"], ERR_BAD_PARAM)
        self.assertEqual(self.host.cancelled, [])

    def test_unknown_download_reports_ok_with_cancelled_false(self) -> None:
        self.bridge.attach_host(type("H", (FakeHost,), {"cancel_download": lambda self, i: False})())
        result = self.bridge.cancelDownload("abc123")
        self.assertOk(result)
        self.assertFalse(result["cancelled"])


class DownloadPackTests(BridgeTestCase):
    """``downloadPack`` must be async, authenticated and validated."""

    def _authed_bridge(self, fetcher) -> ShopBridge:
        auth = FakeAuthProvider(result_status=STATUS_OK,
                                session=AuthSession(token="tok-abc", steam_id="7656"))
        auth.start()
        return ShopBridge(None, auth=auth, host=self.host, api_fetcher=fetcher)

    def test_requires_authentication(self) -> None:
        result = self.bridge.downloadPack("neon-cursor")
        self.assertErr(result, ERR_UNAUTHORIZED)

    def test_rejects_bad_slugs(self) -> None:
        for slug in BAD_SLUGS:
            with self.subTest(slug=slug):
                result = self.call_never_raises("downloadPack", slug)
                self.assertEqual(result["error"], ERR_BAD_PACK_ID)

    def test_reports_unavailable_without_a_fetcher(self) -> None:
        bridge = self._authed_bridge(None)
        try:
            self.assertErr(bridge.downloadPack("neon-cursor"), ERR_UNAVAILABLE)
        finally:
            bridge.shutdown()

    def test_resolves_the_url_asynchronously_and_opens_tab_two(self) -> None:
        calls: list[str] = []

        def fetcher(pack_id, token):
            calls.append(pack_id)
            self.assertEqual(token, "tok-abc")
            return {"downloadUrl": "https://cursor-shuffle-api.tx207xa.workers.dev/neon-cursor.zip"}, ""

        bridge = self._authed_bridge(fetcher)
        try:
            self.assertOk(bridge.downloadPack("neon-cursor"))
            deadline = time.time() + 2
            while not self.host.opened_pages and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.01)
            self.assertEqual(calls, ["neon-cursor"])
            self.assertEqual(self.host.opened_pages[-1][1], "https://cursor-shuffle-api.tx207xa.workers.dev/neon-cursor.zip")
        finally:
            bridge.shutdown()

    def test_http_download_url_from_the_server_is_refused(self) -> None:
        def fetcher(pack_id, token):
            return {"downloadUrl": "http://cursor-shuffle-api.tx207xa.workers.dev/x.zip"}, ""

        received: list[dict] = []
        bridge = self._authed_bridge(fetcher)
        bridge.downloadChanged.connect(received.append)
        try:
            self.assertOk(bridge.downloadPack("neon-cursor"))
            deadline = time.time() + 2
            while not received and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.01)
            self.assertEqual(self.host.opened_pages, [], "an http download URL must never be opened")
            self.assertTrue(received)
            self.assertFalse(received[-1]["error"] is None)
        finally:
            bridge.shutdown()

    def test_network_failure_is_reported_on_the_signal(self) -> None:
        def fetcher(pack_id, token):
            return None, ERR_NETWORK

        received: list[dict] = []
        bridge = self._authed_bridge(fetcher)
        bridge.downloadChanged.connect(received.append)
        try:
            self.assertOk(bridge.downloadPack("neon-cursor"))
            deadline = time.time() + 2
            while not received and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.01)
            self.assertEqual(received[-1]["error"], ERR_NETWORK)
        finally:
            bridge.shutdown()


class SignalTests(BridgeTestCase):
    """Python -> JavaScript signals."""

    def test_installed_changed_is_emitted_with_the_payload(self) -> None:
        received: list[dict] = []
        self.bridge.installedChanged.connect(received.append)
        self.bridge.installedPacksChanged.connect(received.append)
        self.bridge.notify_installed_changed()
        self.assertEqual(len(received), 2)
        self.assertEqual(received[0]["installed"], ["neon-cursor", "ocean-pack"])
        self.assertEqual(received[0]["activePackId"], "neon-cursor")

    def test_download_changed_is_forwarded_to_both_names(self) -> None:
        primary: list[dict] = []
        alias: list[dict] = []
        self.bridge.downloadChanged.connect(primary.append)
        self.bridge.downloadProgress.connect(alias.append)
        payload = {"downloadId": "abc", "packId": "neon-cursor", "state": "downloading",
                   "received": 10, "total": 100, "error": None}
        self.bridge.notify_download_changed(payload)
        self.assertEqual(primary, [payload])
        self.assertEqual(alias, [payload])

    def test_non_dict_payloads_are_ignored_not_raised(self) -> None:
        received: list[dict] = []
        self.bridge.downloadChanged.connect(received.append)
        self.bridge.notify_download_changed(None)
        self.assertEqual(received, [])

    def test_state_changed_carries_the_full_state(self) -> None:
        received: list[dict] = []
        self.bridge.stateChanged.connect(received.append)
        self.bridge.notify_state_changed()
        self.assertEqual(received[-1]["apiVersion"], config.BRIDGE_API_VERSION)


class NeverRaisesTests(BridgeTestCase):
    """M3's core promise: hostile input never raises out of any slot."""

    SLOTS_WITH_STRING = ("openExternal", "openExternalUrl", "applyPack", "addToShuffleBag",
                         "cancelDownload", "downloadPack")
    SLOTS_WITH_TWO_STRINGS = ("openDownloadPage", "openDownloadTab")

    def test_every_single_string_slot_survives_every_bad_value(self) -> None:
        for name in self.SLOTS_WITH_STRING:
            for value in BAD_STRINGS:
                with self.subTest(slot=name, value=value):
                    self.call_never_raises(name, value)

    def test_every_two_string_slot_survives_every_bad_value(self) -> None:
        for name in self.SLOTS_WITH_TWO_STRINGS:
            for value in BAD_STRINGS:
                with self.subTest(slot=name, value=value):
                    self.call_never_raises(name, value, "https://example.com/x")
                    self.call_never_raises(name, "neon-cursor", value)

    def test_no_slot_accepts_a_file_path_from_javascript(self) -> None:
        for path in ("/etc/passwd", "C:\\Windows\\System32\\cmd.exe", "../../secret.txt", "file:///etc/passwd"):
            for name in self.SLOTS_WITH_STRING:
                with self.subTest(slot=name, path=path):
                    result = self.call_never_raises(name, path)
                    self.assertNotIn("passwd", str(result))

    def test_missing_host_is_reported_not_raised(self) -> None:
        bridge = ShopBridge(None, auth=self.auth, host=None)
        try:
            self.assertErr(bridge.applyPack("neon-cursor"), ERR_NOT_INSTALLED)
            self.assertErr(bridge.openExternal(f"{ORIGIN}/packs/neon-cursor"), ERR_UNAVAILABLE)
            self.assertErr(bridge.openDownloadPage("neon-cursor", f"{ORIGIN}/x"), ERR_UNAVAILABLE)
            state = bridge.getAppState()
            self.assertOk(state)
            self.assertEqual(state["installed"], [])
        finally:
            bridge.shutdown()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
