"""Profile factories and the request interceptor, against fake Qt modules.

No WebEngine runtime is started: the fakes record what the code asks for, so
these tests pin the *security-relevant* choices (off-the-record external
profiles, refused downloads on the pinned tab, blocked tracker beacons) without
needing a display or the Qt libraries.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cursor_shuffle.ui.shop import profiles

PROFILE_DIR = "cursor_shuffle.ui.shop.config.web_profile_dir"


class _FakeInterceptorBase:
    """Stands in for QWebEngineUrlRequestInterceptor (a plain base class)."""


class _FakeSettings:
    def __init__(self) -> None:
        self.set: dict[str, object] = {}

    def setAttribute(self, attribute, value) -> None:  # noqa: N802 - Qt API
        self.set[attribute] = value


class _FakeProfile:
    """Records every profile call so tests can assert on the final policy."""

    class PersistentCookiesPolicy:
        AllowPersistentCookies = "allow"
        NoCookies = "none"

    class HttpCacheType:
        DiskHttpCache = "disk"
        MemoryHttpCache = "memory"

    def __init__(self, name: str | None = None) -> None:
        self.name = name
        self.calls: list[tuple[str, object]] = []
        self._settings = _FakeSettings()
        self.downloads: list = []
        self.interceptor = None
        self.scripts_collection = _FakeScripts()

    def __getattr__(self, attr):
        # Any setter the code calls is recorded; keeps the fake honest and short.
        def record(value=None):
            self.calls.append((attr, value))
        return record

    def settings(self):
        return self._settings

    def setUrlRequestInterceptor(self, interceptor) -> None:  # noqa: N802 - Qt API
        self.interceptor = interceptor

    def scripts(self):
        return self.scripts_collection

    @property
    def downloadRequested(self):  # noqa: N802 - Qt API
        return _Signal(self.downloads)

    def value(self, attr):
        return [v for name, v in self.calls if name == attr]


class _Signal:
    def __init__(self, sink: list) -> None:
        self._sink = sink

    def connect(self, handler) -> None:
        self._sink.append(handler)


class _FakeScripts:
    def __init__(self) -> None:
        self.inserted: list = []

    def find(self, name):
        return [s for s in self.inserted if getattr(s, "name", "") == name]

    def insert(self, script) -> None:
        self.inserted.append(script)


class _FakeScript:
    class InjectionPoint:
        DocumentCreation = "creation"

    class ScriptWorldId:
        ApplicationWorld = "app"

    def __init__(self) -> None:
        self.name = ""
        self.source = ""

    def setName(self, name) -> None:  # noqa: N802 - Qt API
        self.name = name

    def setSourceCode(self, source) -> None:  # noqa: N802 - Qt API
        self.source = source

    def setInjectionPoint(self, _point) -> None:  # noqa: N802 - Qt API
        pass

    def setWorldId(self, _world) -> None:  # noqa: N802 - Qt API
        pass

    def setRunsOnSubFrames(self, _flag) -> None:  # noqa: N802 - Qt API
        pass


def _modules():
    core = SimpleNamespace(
        QWebEngineProfile=_FakeProfile,
        QWebEngineUrlRequestInterceptor=_FakeInterceptorBase,
        QWebEngineScript=_FakeScript,
    )
    return SimpleNamespace(core=core, widgets=SimpleNamespace())


class ConfigureSettingsTests(unittest.TestCase):
    def test_local_content_cannot_reach_remote_urls_by_default(self) -> None:
        seen: dict = {}
        # The attribute lookup falls back to settings.WebAttribute.<name>.
        settings = SimpleNamespace(
            setAttribute=lambda a, v: seen.__setitem__(a, v),
            WebAttribute=SimpleNamespace(
                LocalContentCanAccessRemoteUrls="remote",
                LocalContentCanAccessFileUrls="file",
                JavascriptCanOpenWindows="popups",
                ScrollAnimatorEnabled="scroll",
            ),
        )
        profiles.configure_settings(settings)
        self.assertIs(seen["remote"], False)
        self.assertIs(seen["file"], False)
        self.assertIs(seen["popups"], False)
        self.assertIs(seen["scroll"], True)

    def test_remote_content_flag_is_honoured_only_when_asked(self) -> None:
        seen: dict = {}
        settings = SimpleNamespace(
            setAttribute=lambda a, v: seen.__setitem__(a, v),
            WebAttribute=SimpleNamespace(LocalContentCanAccessRemoteUrls="remote"),
        )
        profiles.configure_settings(settings, allow_remote_content_in_local=True)
        self.assertIs(seen["remote"], True)

    def test_missing_attributes_are_skipped_not_raised(self) -> None:
        # A Qt release without these enum names must degrade, not crash.
        profiles.configure_settings(SimpleNamespace(setAttribute=lambda a, v: None))

    def test_engine_refusing_a_value_is_tolerated(self) -> None:
        def refuse(attribute, value):
            raise RuntimeError("engine drift")

        profiles.configure_settings(SimpleNamespace(
            setAttribute=refuse,
            WebAttribute=SimpleNamespace(WebGLEnabled="webgl"),
        ))


class InterceptorTests(unittest.TestCase):
    @staticmethod
    def _info(url: str, kind: str, first_party: str = "https://cursor-shuffle-api.tx207xa.workers.dev/"):
        info = SimpleNamespace()
        info.requestUrl = lambda: SimpleNamespace(toString=lambda: url)
        info.firstPartyUrl = lambda: SimpleNamespace(toString=lambda: first_party)
        info.resourceType = lambda: SimpleNamespace(name=kind)
        info.blocked = None
        info.block = lambda flag: setattr(info, "blocked", flag)
        return info

    def test_tracking_beacon_is_blocked_and_recorded(self) -> None:
        events: list = []
        interceptor = profiles.build_interceptor(_modules(), events=events)
        info = self._info("https://tracker.example/beacon", "Ping")
        interceptor.interceptRequest(info)
        self.assertIs(info.blocked, True)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "https://tracker.example/beacon")
        self.assertEqual(events[0][2], "Ping")

    def test_shop_image_passes_untouched(self) -> None:
        events: list = []
        interceptor = profiles.build_interceptor(_modules(), events=events)
        info = self._info(
            "https://cursor-shuffle-api.tx207xa.workers.dev/img/banner.png", "Image"
        )
        interceptor.interceptRequest(info)
        self.assertIsNone(info.blocked)
        self.assertEqual(events, [])

    def test_malformed_request_object_is_ignored(self) -> None:
        interceptor = profiles.build_interceptor(_modules())

        class Broken:
            def requestUrl(self):
                raise RuntimeError("torn request")

        interceptor.interceptRequest(Broken())  # must not raise

    def test_block_failure_still_records_the_event(self) -> None:
        events: list = []
        interceptor = profiles.build_interceptor(_modules(), events=events)
        info = self._info("https://tracker.example/beacon", "Ping")

        def cannot_block(flag):
            raise RuntimeError("engine refused")

        info.block = cannot_block
        interceptor.interceptRequest(info)
        self.assertEqual(len(events), 1)


class ProfileFactoryTests(unittest.TestCase):
    def test_external_profile_is_off_the_record_and_leaks_nothing(self) -> None:
        modules = _modules()
        interceptor = object()
        profile = profiles.create_external_profile(modules, interceptor=interceptor)
        self.assertIsNone(profile.name, "no storage name means off-the-record")
        self.assertEqual(profile.value("setHttpCacheType"), ["memory"])
        self.assertEqual(profile.value("setHttpCacheMaximumSize"), [0])
        self.assertEqual(profile.value("setPersistentCookiesPolicy"), ["none"])
        self.assertIs(profile.interceptor, interceptor)
        self.assertEqual(
            [s.name for s in profile.scripts_collection.inserted],
            [profiles.DOWNLOAD_FILTER_SCRIPT_NAME],
            "download tabs get the cosmetic filter exactly once",
        )

    def test_external_profile_filter_is_not_inserted_twice(self) -> None:
        modules = _modules()
        profile = _FakeProfile()
        profiles.install_download_filter(modules, profile)
        profiles.install_download_filter(modules, profile)
        self.assertEqual(len(profile.scripts_collection.inserted), 1)

    def test_shop_profile_is_persistent_capped_and_refuses_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch(PROFILE_DIR, return_value=Path(tmp) / "web"):
                profile = profiles.create_shop_profile(_modules(), interceptor=object())
            self.assertEqual(profile.name, profiles.SHOP_PROFILE_NAME)
            self.assertEqual(profile.value("setHttpCacheType"), ["disk"])
            self.assertEqual(profile.value("setPersistentCookiesPolicy"), ["allow"])
            self.assertTrue((Path(tmp) / "web" / "cache").is_dir())
            # The pinned tab never downloads: its download signal is wired to refuse.
            self.assertEqual(len(profile.downloads), 1)
            request = SimpleNamespace(cancel=Mock())
            profile.downloads[0](request)
            self.assertTrue(request.cancel.called)

    def test_shop_profile_falls_back_to_memory_cache_when_dir_is_unwritable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "not-a-dir"
            blocker.write_text("x", encoding="utf-8")
            with patch(PROFILE_DIR, return_value=blocker / "web"):
                profile = profiles.create_shop_profile(_modules())
            self.assertEqual(profile.value("setHttpCacheType")[-1], "memory")


class RefuseDownloadTests(unittest.TestCase):
    def test_cancel_failure_is_swallowed(self) -> None:
        def explode():
            raise RuntimeError("already finished")

        profiles._refuse_download(SimpleNamespace(cancel=explode))  # must not raise

    def test_request_without_cancel_is_ignored(self) -> None:
        profiles._refuse_download(object())


class LogRedactionTests(unittest.TestCase):
    def test_log_url_drops_query_and_tokens(self) -> None:
        shown = profiles.safe_url_for_log("https://example.com/pack?token=SECRET&x=1")
        self.assertNotIn("SECRET", shown)
        self.assertNotIn("token=", shown)


if __name__ == "__main__":
    unittest.main()
