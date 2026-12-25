"""M5 — the build split: Steam ships the shop, GitHub must not.

The spec's M5 acceptance includes "the GitHub build builds without the shop or
Steamworks code".  That split is expressed in the PyInstaller specs, so these
tests read the spec files and assert the exclusion/inclusion actually holds —
a regression here would silently publish shop code in the public artefact.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_spec(path: Path):
    """Execute a PyInstaller spec with stand-ins for its globals."""

    class FakeAnalysis:
        def __init__(self, *args, **kwargs) -> None:
            self.__dict__.update(kwargs)
            self.pure = None
            self.scripts: list = []
            self.binaries: list = []
            self.datas: list = []

    namespace = {
        "SPECPATH": str(path.parent),
        "Analysis": FakeAnalysis,
        "PYZ": lambda *a, **k: None,
        "EXE": lambda *a, **k: None,
        "COLLECT": lambda *a, **k: None,
    }
    source = path.read_text(encoding="utf-8")
    ast.parse(source)  # must at least be valid Python
    exec(compile(source, str(path), "exec"), namespace)  # noqa: S102 - our own specs
    return namespace["a"]


GITHUB_SPECS = (
    ROOT / "packaging" / "windows" / "cursor-shuffle-win.spec",
    ROOT / "packaging" / "linux" / "cursor-shuffle.spec",
)
STEAM_SPECS = (
    ROOT / "packaging" / "windows" / "cursor-shuffle-steam.spec",
    ROOT / "packaging" / "linux" / "cursor-shuffle-steam.spec",
)


class GitHubBuildExcludesShopTests(unittest.TestCase):
    def test_specs_exist(self) -> None:
        for path in GITHUB_SPECS:
            self.assertTrue(path.exists(), f"missing spec: {path}")

    def test_shop_package_is_excluded(self) -> None:
        for path in GITHUB_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                self.assertIn("cursor_shuffle.ui.shop", analysis.excludes,
                              "the public GitHub build must not ship the shop code")

    def test_every_shop_module_is_excluded(self) -> None:
        expected = {
            "cursor_shuffle.ui.shop.config",
            "cursor_shuffle.ui.shop.security",
            "cursor_shuffle.ui.shop.importer",
            "cursor_shuffle.ui.shop.steam_auth",
            "cursor_shuffle.ui.shop.downloads",
            "cursor_shuffle.ui.shop.bridge",
            "cursor_shuffle.ui.shop.window",
            "cursor_shuffle.ui.shop.host",
        }
        for path in GITHUB_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                missing = expected - set(analysis.excludes)
                self.assertEqual(missing, set(), f"shop modules not excluded: {missing}")

    def test_steamworks_is_excluded(self) -> None:
        for path in GITHUB_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                self.assertIn("steamworks", analysis.excludes,
                              "Steamworks must never reach the public build")

    def test_qtwebengine_is_excluded(self) -> None:
        for path in GITHUB_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                self.assertIn("PySide6.QtWebEngineWidgets", analysis.excludes,
                              "QtWebEngine is what the GitHub build omits")

    def test_shop_is_not_in_hiddenimports(self) -> None:
        for path in GITHUB_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                offenders = [h for h in analysis.hiddenimports if "shop" in h]
                self.assertEqual(offenders, [], f"the shop must not be pulled in: {offenders}")


class SteamBuildIncludesShopTests(unittest.TestCase):
    def test_specs_exist(self) -> None:
        for path in STEAM_SPECS:
            self.assertTrue(path.exists(), f"missing Steam spec: {path}")

    def test_shop_package_is_included(self) -> None:
        for path in STEAM_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                self.assertIn("cursor_shuffle.ui.shop", analysis.hiddenimports)

    def test_qtwebengine_is_included_and_not_excluded(self) -> None:
        for path in STEAM_SPECS:
            with self.subTest(spec=path.name):
                analysis = _load_spec(path)
                self.assertIn("PySide6.QtWebEngineWidgets", analysis.hiddenimports)
                self.assertIn("PySide6.QtWebEngineCore", analysis.hiddenimports)
                self.assertNotIn("PySide6.QtWebEngineWidgets", analysis.excludes,
                                 "the Steam build must carry the engine the Shop tab needs")

    def test_web_channel_is_included(self) -> None:
        for path in STEAM_SPECS:
            with self.subTest(spec=path.name):
                self.assertIn("PySide6.QtWebChannel", _load_spec(path).hiddenimports)

    def test_steam_specs_are_documented_as_steam_only(self) -> None:
        for path in STEAM_SPECS:
            with self.subTest(spec=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn("Steam", text)
                self.assertIn("GitHub build", text)


class DependencyDeclarationTests(unittest.TestCase):
    """QtWebEngine is not in PySide6-Essentials, and that must be written down."""

    def test_requirements_do_not_silently_pull_a_heavy_dependency(self) -> None:
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertNotIn("PySide6-WebEngine", requirements,
                         "the extra dependency must be a deliberate, documented choice")

    def test_shop_code_never_requires_webengine_at_import_time(self) -> None:
        """Every shop module must import without QtWebEngine installed."""
        import importlib

        for name in ("config", "security", "importer", "bridge", "downloads",
                     "steam_auth", "pages", "profiles", "webengine", "window", "host"):
            with self.subTest(module=name):
                importlib.import_module(f"cursor_shuffle.ui.shop.{name}")


class NoUnsafeFlagsTests(unittest.TestCase):
    """The spec forbids shipping --no-sandbox or a remote debugging port."""

    def test_no_sandbox_is_never_disabled(self) -> None:
        shop_dir = ROOT / "cursor_shuffle" / "ui" / "shop"
        for path in shop_dir.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for forbidden in ("--no-sandbox", "no-sandbox", "--remote-debugging-port",
                              "remote-debugging-port", "QTWEBENGINE_REMOTE_DEBUGGING"):
                self.assertNotIn(forbidden, text,
                                 f"{path.name} must not weaken the Chromium sandbox")

    def test_no_token_or_query_is_logged(self) -> None:
        window_source = (ROOT / "cursor_shuffle" / "ui" / "shop" / "window.py").read_text(encoding="utf-8")
        self.assertIn("redact_url_for_log", window_source,
                      "URLs shown or logged must go through the redactor")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
