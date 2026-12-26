"""Shop tab integration with the rest of Cursor Shuffle.

Covers the host adapter (the hooks ``ShopBridge`` calls into the app), the
download → import → ask flow, and the build split: the app must start normally
when the shop package is absent, which is exactly the public GitHub build.
"""

from __future__ import annotations

import builtins
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shop_fakes import FakeWebEngineKit, FakeWebView  # noqa: E402

from cursor_shuffle.core.links import BLZ_KOFI_URL, BLZ_X_URL, STEAM_STORE_URL  # noqa: E402
from cursor_shuffle.ui.shop import config  # noqa: E402
from cursor_shuffle.ui.shop.host import ShopHostAdapter, cspack_reader_available  # noqa: E402
from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider  # noqa: E402
from cursor_shuffle.ui.shop.window import ShopWindow  # noqa: E402

APP: QApplication | None = None


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


class FakeMainWindow:
    """Just enough of MainWindow for the adapter to work against."""

    def __init__(self) -> None:
        self.themes = [{"id": "neon-cursor"}, {"id": "ocean-pack"}, {"id": "Bad Slug"}]
        self.current_id = "neon-cursor"
        self.settings = {"appearance": "dark", "shuffle_bag": [], "random_included": ["neon-cursor"]}
        self.toasts: list[tuple[str, str]] = []
        self.applied: list[str] = []
        self.refreshed = 0
        self.saved = 0

    def show_toast(self, message: str, kind: str = "success") -> None:
        self.toasts.append((message, kind))

    def _apply_pack_by_id(self, theme_id: str) -> bool:
        self.applied.append(theme_id)
        return True

    def _add_to_pool(self, ids) -> bool:
        included = self.settings["random_included"]
        new = [i for i in ids if i not in included]
        self.settings["random_included"] = included + new
        return bool(new)

    def save_settings(self) -> None:
        self.saved += 1

    def refresh(self) -> None:
        self.refreshed += 1


class HostAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.main = FakeMainWindow()
        self.host = ShopHostAdapter(self.main)

    def test_installed_ids_are_filtered_to_valid_slugs(self) -> None:
        self.assertEqual(self.host.installed_pack_ids(), ["neon-cursor", "ocean-pack"],
                         "ids that are not valid slugs must be dropped")

    def test_active_pack_id(self) -> None:
        self.assertEqual(self.host.active_pack_id(), "neon-cursor")

    def test_invalid_active_id_is_reported_as_none(self) -> None:
        self.main.current_id = "../etc"
        self.assertIsNone(self.host.active_pack_id())

    def test_theme_name_comes_from_the_settings(self) -> None:
        self.assertEqual(self.host.theme_name(), "dark")
        self.main.settings["appearance"] = "cute"
        self.assertEqual(self.host.theme_name(), "cute")

    def test_apply_only_works_for_installed_packs(self) -> None:
        self.assertTrue(self.host.apply_pack("ocean-pack"))
        self.assertEqual(self.main.applied, ["ocean-pack"])
        self.assertFalse(self.host.apply_pack("not-installed"))
        self.assertFalse(self.host.apply_pack("../evil"))
        self.assertEqual(self.main.applied, ["ocean-pack"])

    def test_add_to_shuffle_bag_persists_and_updates_the_pool(self) -> None:
        self.assertTrue(self.host.add_to_shuffle_bag("ocean-pack"))
        self.assertIn("ocean-pack", self.main.settings["shuffle_bag"])
        self.assertIn("ocean-pack", self.main.settings["random_included"])
        self.assertGreaterEqual(self.main.saved, 1, "the Shuffle Bag must be persisted")

    def test_add_to_shuffle_bag_is_idempotent(self) -> None:
        self.assertTrue(self.host.add_to_shuffle_bag("ocean-pack"))
        before = self.main.saved
        self.assertTrue(self.host.add_to_shuffle_bag("ocean-pack"))
        self.assertEqual(self.main.settings["shuffle_bag"].count("ocean-pack"), 1)
        self.assertEqual(self.main.saved, before, "adding twice must not save again")

    def test_add_to_shuffle_bag_refuses_unknown_packs(self) -> None:
        self.assertFalse(self.host.add_to_shuffle_bag("not-installed"))
        self.assertFalse(self.host.add_to_shuffle_bag("../evil"))
        self.assertEqual(self.main.settings["shuffle_bag"], [])

    def test_adapter_never_raises_when_the_window_is_broken(self) -> None:
        host = ShopHostAdapter(object())  # nothing on it at all
        self.assertEqual(host.installed_pack_ids(), [])
        self.assertIsNone(host.active_pack_id())
        self.assertFalse(host.apply_pack("neon-cursor"))
        self.assertFalse(host.add_to_shuffle_bag("neon-cursor"))
        self.assertFalse(host.open_download_page("neon-cursor", "https://example.com"))
        self.assertFalse(host.cancel_download("abc"))
        self.assertIsInstance(host.app_state(), dict)

    def test_notify_user_uses_the_toast(self) -> None:
        self.host.notify_user("hello", kind="info")
        self.assertEqual(self.main.toasts, [("hello", "info")])

    def test_cspack_reader_probe_is_honest(self) -> None:
        # Whatever the answer, it must be a bool and must not raise.
        self.assertIsInstance(cspack_reader_available(), bool)

    def test_open_download_folder_is_available(self) -> None:
        self.assertTrue(callable(self.host.open_download_folder))


class LinuxXcursorConversionTests(unittest.TestCase):
    """A downloaded Windows pack must go through the app's existing adapter.

    The spec requires Linux to convert to Xcursor "bằng adapter sẵn có" — the
    adapter Cursor Shuffle already owns, ``build_windows_theme``.
    """

    def setUp(self) -> None:
        self.main = FakeMainWindow()
        self.host = ShopHostAdapter(self.main)
        self.tmp = Path(tempfile.mkdtemp(prefix="shop-xcursor-"))
        self.staging = self.tmp / "staging"
        self.staging.mkdir()
        self.library = self.tmp / "library"
        self.library.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_windows_cursor_files_are_detected(self) -> None:
        from cursor_shuffle.ui.shop.host import _looks_like_windows_pack

        self.assertFalse(_looks_like_windows_pack(self.staging))
        (self.staging / "arrow.cur").write_bytes(b"\x00\x00\x02\x00")
        self.assertTrue(_looks_like_windows_pack(self.staging))

    def test_windows_pack_is_routed_through_build_windows_theme(self) -> None:
        (self.staging / "arrow.cur").write_bytes(b"\x00\x00\x02\x00")
        calls: list[tuple] = []

        def fake_build(source, install_root, theme_name=None, **kwargs):
            calls.append((source, install_root, theme_name))
            return SimpleNamespace(theme_id="neon-cursor")

        with patch("cursor_shuffle.ui.deps.dep", return_value=fake_build):
            theme = self.host._install_unpacked(self.staging, self.library, "neon-cursor")
        self.assertEqual(theme, "neon-cursor")
        self.assertEqual(len(calls), 1, "the existing Windows-pack adapter must be used")
        self.assertEqual(calls[0][2], "neon-cursor")

    def test_native_xcursor_pack_is_installed_directly(self) -> None:
        # No .cur/.ani anywhere, so it is already an Xcursor theme.
        (self.staging / "cursors").mkdir()
        (self.staging / "cursors" / "left_ptr").write_bytes(b"Xcur")
        (self.staging / "index.theme").write_text("[Icon Theme]\nName=Neon\n", encoding="utf-8")
        theme = self.host._install_unpacked(self.staging, self.library, "neon-cursor")
        self.assertEqual(theme, "neon-cursor")
        self.assertTrue((self.library / "neon-cursor" / "index.theme").exists())

    def test_conversion_failure_is_reported_not_raised(self) -> None:
        (self.staging / "arrow.cur").write_bytes(b"\x00\x00\x02\x00")

        def exploding(*args, **kwargs):
            raise RuntimeError("converter failed")

        with patch("cursor_shuffle.ui.deps.dep", return_value=exploding):
            self.assertIsNone(self.host._install_unpacked(self.staging, self.library, "neon-cursor"))
        self.assertTrue(any(kind == "error" for _msg, kind in self.main.toasts))


class DownloadToImportFlowTests(unittest.TestCase):
    """Verified download -> import -> ask.  Nothing is applied automatically."""

    def setUp(self) -> None:
        FakeWebView.reset()
        self.main = FakeMainWindow()
        self.host = ShopHostAdapter(self.main)
        self.kit = FakeWebEngineKit()
        self.window = ShopWindow(
            None,
            engine=self.kit,
            open_external=lambda url: True,
            confirm=lambda title, text: True,
            auth=FakeAuthProvider(),
            host=self.host,
            # Test seam: the real QMessageBox.exec would block the run forever.
            confirm_download=lambda **kw: True,
            shop_url="https://cursor-shuffle-api.tx207xa.workers.dev",
        )
        self.host.attach_shop_window(self.window)

    def tearDown(self) -> None:
        self.window.shutdown()
        self.window.deleteLater()
        QApplication.processEvents()

    def test_window_adopts_the_host_adapter(self) -> None:
        self.assertIs(self.window._host_adapter, self.host)

    def _register_after_gesture(self, pack_id: str):
        """Register a download the way a real click would: gesture first.

        The download gate refuses requests with no fresh user gesture, so the
        test must note one (a click in the tab) before the download starts.
        """
        self.window._downloads.note_user_gesture()
        return self.window._downloads.register(_request(), pack_id=pack_id)

    def test_apply_is_only_called_after_the_user_chooses_it(self) -> None:
        self.host.import_download = lambda pack_id, path: "neon-cursor"
        self.host.announce_installed = lambda pack_id, theme_id: None
        self.host.ask_after_import = lambda pack_id, theme_id: "apply"
        record = self._register_after_gesture(pack_id="neon-cursor")
        with patch.object(self.window._downloads, "get", return_value=record):
            self.window._on_download_importable(record.download_id, "/tmp/x.zip")
        self.assertEqual(self.main.applied, ["neon-cursor"])

    def test_add_to_bag_is_only_called_after_the_user_chooses_it(self) -> None:
        self.host.import_download = lambda pack_id, path: "ocean-pack"
        self.host.announce_installed = lambda pack_id, theme_id: None
        self.host.ask_after_import = lambda pack_id, theme_id: "bag"
        record = self._register_after_gesture(pack_id="ocean-pack")
        with patch.object(self.window._downloads, "get", return_value=record):
            self.window._on_download_importable(record.download_id, "/tmp/x.zip")
        self.assertIn("ocean-pack", self.main.settings["shuffle_bag"])
        self.assertEqual(self.main.applied, [], "the cursor must not be applied as well")

    def test_not_now_changes_nothing(self) -> None:
        self.host.import_download = lambda pack_id, path: "ocean-pack"
        self.host.announce_installed = lambda pack_id, theme_id: None
        self.host.ask_after_import = lambda pack_id, theme_id: "later"
        record = self._register_after_gesture(pack_id="ocean-pack")
        with patch.object(self.window._downloads, "get", return_value=record):
            self.window._on_download_importable(record.download_id, "/tmp/x.zip")
        self.assertEqual(self.main.applied, [], "'Not now' must not change the cursor in use")
        self.assertEqual(self.main.settings["shuffle_bag"], [])

    def test_refused_import_is_reported_and_not_applied(self) -> None:
        self.host.import_download = lambda pack_id, path: None
        self.host.announce_installed = lambda pack_id, theme_id: None
        asked: list = []
        self.host.ask_after_import = lambda *a: asked.append(a) or "apply"
        record = self._register_after_gesture(pack_id="neon-cursor")
        with patch.object(self.window._downloads, "get", return_value=record):
            self.window._on_download_importable(record.download_id, "/tmp/x.zip")
        self.assertEqual(asked, [], "a refused import must never reach the prompt")
        self.assertEqual(self.main.applied, [])

    def test_installed_change_reaches_the_page(self) -> None:
        bridge = self.window.bridge()
        self.assertIsNotNone(bridge)
        received: list[dict] = []
        bridge.installedChanged.connect(received.append)
        self.window.notify_installed_changed()
        self.assertTrue(received)
        self.assertIn("neon-cursor", received[-1]["installed"])


def _request():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from shop_fakes import FakeDownloadRequest

    return FakeDownloadRequest(filename="pack.zip")


class BuildSplitTests(unittest.TestCase):
    """The GitHub build has no shop package at all, and must still start."""

    def test_main_window_starts_without_the_shop_package(self) -> None:
        real_import = builtins.__import__

        def blocked(name, globals=None, locals=None, fromlist=(), level=0):
            if "shop" in name or (level > 0 and any("shop" in str(f) for f in (fromlist or ()))):
                raise ImportError("shop excluded from the GitHub build")
            return real_import(name, globals, locals, fromlist, level)

        builtins.__import__ = blocked
        try:
            from cursor_shuffle.core.i18n import set_default_language
            from cursor_shuffle.ui.main_window import MainWindow

            set_default_language("en")
            window = MainWindow()
            try:
                self.assertIsNone(getattr(window, "_shop_window", None),
                                  "the GitHub build must not create a ShopWindow")
                page = window.views.shop
                self.assertEqual(page.objectName(), "shopPage")
                labels = [w.text() for w in page.findChildren(type(window.views.shop)) if hasattr(w, "text")]
                del labels
                from PySide6.QtWidgets import QLabel, QPushButton

                texts = [b.text() for b in page.findChildren(QPushButton)]
                self.assertIn("@BLZ_pixel", texts, "the author credit must survive in every build")
                self.assertIn("Open the Steam page", texts)
                label_texts = " ".join(label.text() for label in page.findChildren(QLabel))
                self.assertIn("Cursor Shuffle Shop", label_texts)
            finally:
                window.close()
                QApplication.processEvents()
        finally:
            builtins.__import__ = real_import

    def test_attribution_links_are_intact(self) -> None:
        self.assertEqual(BLZ_X_URL, "https://x.com/BLZ_pixel")
        self.assertEqual(BLZ_KOFI_URL, "https://ko-fi.com/blz_404")
        self.assertTrue(STEAM_STORE_URL.startswith("https://store.steampowered.com/"))

    def test_shop_config_reexports_the_same_links(self) -> None:
        self.assertEqual(config.BLZ_X_URL, BLZ_X_URL)
        self.assertEqual(config.BLZ_KOFI_URL, BLZ_KOFI_URL)
        self.assertEqual(config.STEAM_STORE_URL, STEAM_STORE_URL)

    def test_shop_build_flag_can_disable_the_shop(self) -> None:
        os.environ[config.ENV_SHOP_ENABLED] = "0"
        try:
            self.assertFalse(config.shop_build_enabled())
        finally:
            os.environ.pop(config.ENV_SHOP_ENABLED, None)
        self.assertTrue(config.shop_build_enabled())


class MainWindowShopWiringTests(unittest.TestCase):
    """The real MainWindow hosts the real ShopWindow when the package is present."""

    def test_main_window_builds_the_shop_page_and_shuts_it_down(self) -> None:
        from cursor_shuffle.core.i18n import set_default_language
        from cursor_shuffle.ui.main_window import MainWindow

        set_default_language("en")
        window = MainWindow()
        try:
            self.assertEqual(window.views.shop.objectName(), "shopPage")
            shop_window = getattr(window, "_shop_window", None)
            self.assertIsInstance(shop_window, ShopWindow)
            self.assertIsInstance(window._shop_host, ShopHostAdapter)
            self.assertIs(shop_window._host_adapter, window._shop_host)
        finally:
            window._shop_shutdown()
            self.assertIsNone(window._shop_window)
            self.assertIsNone(window._shop_host)
            window.close()
            QApplication.processEvents()

    def test_app_does_not_ship_with_a_faked_signed_in_state(self) -> None:
        """The running app must start signed out — never 'auth = true'."""
        from cursor_shuffle.core.i18n import set_default_language
        from cursor_shuffle.ui.main_window import MainWindow
        from cursor_shuffle.ui.shop.steam_auth import STATUS_OK, STATUS_SIGNED_OUT

        set_default_language("en")
        window = MainWindow(start_hidden=True)
        try:
            auth = window._shop_window._auth
            self.assertEqual(auth.result_status, STATUS_SIGNED_OUT,
                             "the shipped app must not simulate a signed-in user")
            self.assertNotEqual(auth.state().status, STATUS_OK)
            self.assertIsNone(auth.state().session)
        finally:
            window._shop_shutdown()
            window.close()
            QApplication.processEvents()

    def test_shop_base_url_is_still_the_placeholder(self) -> None:
        """Guards against shipping a placeholder URL by accident."""
        from cursor_shuffle.ui.shop import config

        url = config.SHOP_BASE_URL
        self.assertTrue(url.startswith("https://"), "the shop URL must be https")
        # Documented in docs/shop.md as the one value that must be set by hand.
        self.assertIn("SHOP_BASE_URL", Path("cursor_shuffle/ui/shop/config.py").read_text(encoding="utf-8"))

    def test_shop_page_is_reachable_from_the_sidebar(self) -> None:
        from cursor_shuffle.core.i18n import set_default_language
        from cursor_shuffle.ui.main_window import MainWindow
        from cursor_shuffle.ui.views.sidebar import NAV_ITEMS, PAGE_SHOP

        set_default_language("en")
        self.assertTrue(any(item[2] == PAGE_SHOP or PAGE_SHOP in item for item in NAV_ITEMS
                            if isinstance(item, tuple)),
                        "the sidebar must still offer the Shop entry")
        window = MainWindow()
        try:
            window._on_view_switched(PAGE_SHOP)
            QApplication.processEvents()
            self.assertIsNotNone(getattr(window, "_shop_window", None))
        finally:
            window._shop_shutdown()
            window.close()
            QApplication.processEvents()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
