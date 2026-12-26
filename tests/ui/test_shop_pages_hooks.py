"""The WebEngine page classes' decision routing, against a fake page base.

``build_page_classes`` subclasses ``QWebEnginePage``.  A plain Python base
class stands in here, so the *policy wiring* (what each role allows, where a
refusal goes, TLS and permission handling) runs without a WebEngine runtime.
The policy rules themselves are tested in the unit suite.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from cursor_shuffle.ui.shop.pages import (
    ACTION_BLOCK,
    ACTION_FOCUS_SHOP,
    ACTION_OPEN_NEW_TAB,
    REASON_NO_GESTURE,
    REASON_TLS_ERROR,
    ROLE_DOWNLOAD,
    ROLE_SHOP,
    NavigationDecision,
    build_page_classes,
)

SHOP_URL = "https://cursor-shuffle-api.tx207xa.workers.dev/packs/neon-cursor"


class _Url:
    def __init__(self, text: str) -> None:
        self._text = text

    def toString(self) -> str:  # noqa: N802 - Qt API
        return self._text


class _Permission:
    PermissionDeniedByUser = "denied"
    PermissionGrantedByUser = "granted"


class _FakePage:
    PermissionPolicy = _Permission

    def __init__(self, profile, parent=None) -> None:
        self._profile = profile
        self.parent_page = parent
        self.permissions: list = []
        self.deleted_later = False
        self.current = _Url("about:blank")

    def profile(self):
        return self._profile

    def url(self):
        return self.current

    def setFeaturePermission(self, origin, feature, policy) -> None:  # noqa: N802 - Qt API
        self.permissions.append((feature, policy))

    def deleteLater(self) -> None:  # noqa: N802 - Qt API
        self.deleted_later = True


def _classes():
    modules = SimpleNamespace(core=SimpleNamespace(QWebEnginePage=_FakePage))
    return build_page_classes(modules)


def _recording_hooks(**extra):
    calls: dict[str, list] = {}

    def make(name):
        def record(*args):
            calls.setdefault(name, []).append(args)
        return record

    hooks = {name: make(name) for name in (
        "on_open_new_tab", "on_load_in_tab", "on_focus_shop",
        "on_navigation_blocked", "on_load_failed",
    )}
    hooks.update(extra)
    return hooks, calls


class ShopPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ShopPage, self.ExternalPage = _classes()

    def test_role_comes_from_the_class_when_no_hook_overrides_it(self) -> None:
        page = self.ShopPage(object())
        self.assertEqual(page.role, ROLE_SHOP)
        self.assertEqual(self.ExternalPage(object()).role, ROLE_DOWNLOAD)

    def test_shop_origin_main_frame_navigation_is_accepted(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        self.assertTrue(page.acceptNavigationRequest(_Url(SHOP_URL), "LinkClicked", True))
        self.assertNotIn("on_navigation_blocked", calls)

    def test_off_allowlist_main_frame_navigation_is_refused_and_explained(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        self.assertFalse(page.acceptNavigationRequest(_Url("https://evil.example/"), "LinkClicked", True))
        self.assertEqual(len(calls["on_navigation_blocked"]), 1)
        self.assertEqual(calls["on_navigation_blocked"][0][0], "https://evil.example/")

    def test_gestureless_popup_is_dropped_silently(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        page._dispatch(
            NavigationDecision(False, ACTION_BLOCK, REASON_NO_GESTURE, "https://x.example/"),
            fallback_url="https://x.example/",
            user_initiated=False,
        )
        self.assertEqual(calls, {}, "a spamming page must not be able to spam the user")

    def test_open_new_tab_decision_reaches_the_window_with_its_gesture_flag(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        page._dispatch(
            NavigationDecision(True, ACTION_OPEN_NEW_TAB, url="https://d.example/x"),
            fallback_url="",
            user_initiated=True,
        )
        self.assertEqual(calls["on_open_new_tab"], [("https://d.example/x", True)])

    def test_focus_shop_decision_is_routed_to_the_pinned_tab(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        page._dispatch(
            NavigationDecision(True, ACTION_FOCUS_SHOP, url=SHOP_URL),
            fallback_url="",
            user_initiated=True,
        )
        self.assertEqual(calls["on_focus_shop"], [(SHOP_URL,)])

    def test_a_crashing_hook_never_breaks_the_page(self) -> None:
        def broken(*_args):
            raise RuntimeError("window gone")

        page = self.ShopPage(object(), hooks={"on_navigation_blocked": broken})
        self.assertFalse(page.acceptNavigationRequest(_Url("https://evil.example/"), "LinkClicked", True))


class ExternalPageTests(unittest.TestCase):
    def setUp(self) -> None:
        _ShopPage, self.ExternalPage = _classes()

    def test_hook_can_set_the_role_and_scope_at_creation(self) -> None:
        page = self.ExternalPage(object(), hooks={"role": ROLE_DOWNLOAD, "initial_host": "a.example"})
        self.assertEqual(page._initial_host, "a.example")

    def test_invalid_role_string_is_ignored(self) -> None:
        page = self.ExternalPage(object(), hooks={"role": "admin"})
        self.assertEqual(page.role, ROLE_DOWNLOAD)

    def test_set_nav_context_updates_role_and_scope_together(self) -> None:
        page = self.ExternalPage(object())
        page.set_nav_context(ROLE_SHOP, "shop.example")
        self.assertEqual(page.role, ROLE_SHOP)
        self.assertEqual(page._initial_host, "shop.example")
        page.set_nav_context("bogus", None)
        self.assertEqual(page.role, ROLE_SHOP, "an unknown role must not change anything")

    def test_set_hooks_merges_and_refreshes_scope(self) -> None:
        page = self.ExternalPage(object())
        page.set_hooks({"role": ROLE_DOWNLOAD, "initial_host": "dl.example"})
        self.assertEqual(page._initial_host, "dl.example")
        page.set_hooks(None)  # no-op, must not raise
        self.assertEqual(page._initial_host, "dl.example")


class PermissionAndTlsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ShopPage, _ExternalPage = _classes()

    def test_every_feature_permission_is_denied(self) -> None:
        page = self.ShopPage(object())
        for feature in ("Notifications", "Geolocation", "MediaAudioCapture"):
            page.featurePermissionRequested(object(), feature)
        self.assertEqual(
            [policy for _feature, policy in page.permissions],
            [_Permission.PermissionDeniedByUser] * 3,
        )

    def test_tls_error_aborts_and_explains_without_a_bypass(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        page.current = _Url(SHOP_URL)
        rejected: list[bool] = []
        error = SimpleNamespace(rejectCertificate=lambda: rejected.append(True))
        self.assertFalse(page.certificateError(error), "returning False keeps the load aborted")
        self.assertEqual(rejected, [True])
        self.assertEqual(calls["on_load_failed"], [(REASON_TLS_ERROR,)])
        self.assertEqual(calls["on_navigation_blocked"], [(SHOP_URL, REASON_TLS_ERROR)])


class NewWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ShopPage, _ExternalPage = _classes()

    def test_without_the_new_window_signal_a_throwaway_page_is_handed_back(self) -> None:
        page = self.ShopPage(object())
        interim = page.createWindow("TabDialog")
        self.assertIsNotNone(interim)
        self.assertTrue(interim._is_interim)

    def test_with_the_new_window_signal_nothing_is_created(self) -> None:
        page = self.ShopPage(object())
        page._has_new_window_signal = True
        self.assertIsNone(page.createWindow("TabDialog"))

    def test_interim_page_routes_its_first_navigation_then_destroys_itself(self) -> None:
        hooks, calls = _recording_hooks()
        page = self.ShopPage(object(), hooks=hooks)
        interim = page._make_interim()
        interim.acceptNavigationRequest(_Url(SHOP_URL), "LinkClicked", True)
        self.assertTrue(interim.deleted_later, "the throwaway page must never linger")
        # From the shop tab a user-clicked link asks the window to open a tab;
        # the window itself folds shop-origin URLs back into the pinned tab.
        self.assertEqual(calls.get("on_open_new_tab"), [(SHOP_URL, True)])


if __name__ == "__main__":
    unittest.main()
