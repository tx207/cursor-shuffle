"""M4/M5 — the Tab 2 download flow (``QWebEngineDownloadRequest`` handling).

Covers the English task's item 5 directly: file-name sanitisation, progress,
cancellation and error states.  A fake ``QWebEngineDownloadRequest`` drives the
manager, because QtWebEngine cannot be imported on a headless machine.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shop_fakes import FakeDownloadRequest  # noqa: E402

from cursor_shuffle.ui.shop import config  # noqa: E402
from cursor_shuffle.ui.shop.downloads import (  # noqa: E402
    ERR_BAD_NAME,
    ERR_BAD_SCHEME,
    ERR_BLOCKED_TYPE,
    ERR_DECLINED,
    ERR_MAGIC,
    ERR_NO_GESTURE,
    ERR_TOO_LARGE,
    ERR_TOO_MANY,
    ERR_UNSUPPORTED,
    ERR_WRONG_SOURCE,
    STATE_CANCELLED,
    STATE_CHECKING,
    STATE_DONE,
    STATE_DOWNLOADING,
    STATE_FAILED,
    DownloadManager,
)

CUR_BYTES = b"\x00\x00\x02\x00\x01\x00\x20\x20\x00\x00\x01\x00\x18\x00" + b"\x00" * 64
EXE_BYTES = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00" + b"\x00" * 64
RAR_BYTES = b"Rar!\x1a\x07\x00" + b"\x00" * 64
APP: QApplication | None = None


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


def _accepting_manager(staging: Path, **kwargs) -> DownloadManager:
    """A manager wired the way the window wires it: confirmation + gestures."""
    kwargs.setdefault("confirmer", lambda **_kw: True)
    manager = DownloadManager(staging_dir=staging, **kwargs)
    manager.note_user_gesture()
    return manager


class DownloadCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="shop-dl-test-"))
        self.staging = self.tmp / "staging"
        self.manager = _accepting_manager(self.staging)
        self.events: list[dict] = []
        self.manager.downloadChanged.connect(self.events.append)

    def tearDown(self) -> None:
        self.manager.shutdown()
        self.manager.deleteLater()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assert_staging_only(self) -> None:
        """Nothing may be written outside the manager's own staging directory."""
        for path in self.tmp.rglob("*"):
            if path == self.staging or self.staging in path.parents:
                continue
            self.fail(f"a download wrote outside the staging directory: {path}")


class FilenameSanitisationTests(DownloadCase):
    """Item 5 of the English task: the suggested name must be sanitised."""

    def test_traversal_in_the_suggested_name_cannot_escape(self) -> None:
        for raw in ("../../evil.cur", "..\\..\\evil.cur", "/etc/passwd.cur",
                    "C:\\Windows\\evil.cur", "sub/dir/pack.zip"):
            with self.subTest(raw=raw):
                manager = _accepting_manager(self.staging)
                request = FakeDownloadRequest(filename=raw)
                record = manager.register(request, pack_id="neon-cursor")
                self.assertIsNotNone(record)
                self.assertEqual(record.target.parent.resolve(), self.staging.resolve(),
                                 f"{raw} escaped the staging directory")
                self.assertNotIn("..", record.filename)
                self.assertNotIn("/", record.filename)
                self.assertNotIn("\\", record.filename)
                manager.shutdown()
                manager.deleteLater()
        self.assert_staging_only()

    def test_reserved_and_illegal_names_are_neutralised(self) -> None:
        request = FakeDownloadRequest(filename="CON.cur")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.assertTrue(record.filename.startswith("_"))

    def test_illegal_characters_are_stripped(self) -> None:
        request = FakeDownloadRequest(filename="pa<ck>:?*|.zip")
        record = self.manager.register(request, pack_id="neon-cursor")
        for character in '<>:?*|':
            self.assertNotIn(character, record.filename)

    def test_partial_files_use_the_part_suffix(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.assertTrue(str(record.part_path).endswith(".part"))
        self.assertTrue(request.file_name.endswith(".part"),
                        "the engine must be told to write a .part file")
        self.assertEqual(Path(request.directory).resolve(), self.staging.resolve())

    def test_a_second_download_of_the_same_name_does_not_overwrite(self) -> None:
        first = self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="neon-cursor")
        second = self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="ocean-pack")
        self.assertNotEqual(first.target, second.target)
        self.assertTrue(second.target.name.startswith("pack-1"))

    def test_unusable_name_is_refused(self) -> None:
        # Layer 4 whitelist: a name that sanitises to nothing usable (or has
        # no whitelisted suffix) never starts a download.
        request = FakeDownloadRequest(filename="...")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.assertIsNone(record)
        self.assertTrue(request.cancelled)
        self.assertEqual(self.events[-1]["error"], ERR_BAD_NAME)


class SchemeAndLimitTests(DownloadCase):
    """Only https is accepted, and the configured limits are enforced."""

    def test_http_download_is_refused_and_cancelled(self) -> None:
        request = FakeDownloadRequest(url="http://cdn.example/pack.zip")
        self.assertIsNone(self.manager.register(request, pack_id="neon-cursor"))
        self.assertTrue(request.cancelled, "a refused download must be cancelled, not left running")
        self.assertEqual(self.events[-1]["error"], ERR_BAD_SCHEME)

    def test_file_and_javascript_downloads_are_refused(self) -> None:
        for url in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,x"):
            with self.subTest(url=url):
                request = FakeDownloadRequest(url=url)
                self.assertIsNone(self.manager.register(request, pack_id="neon-cursor"))
                self.assertTrue(request.cancelled)

    def test_blob_is_allowed_only_from_an_https_page(self) -> None:
        good = FakeDownloadRequest(url="blob:https://cursor-shuffle-api.tx207xa.workers.dev/1234",
                                   page_url="https://cursor-shuffle-api.tx207xa.workers.dev/pack")
        self.assertIsNotNone(self.manager.register(good, pack_id="neon-cursor"))

        manager = _accepting_manager(self.tmp / "staging2")
        bad = FakeDownloadRequest(url="blob:https://cursor-shuffle-api.tx207xa.workers.dev/1234",
                                  page_url="http://cursor-shuffle-api.tx207xa.workers.dev/pack")
        self.assertIsNone(manager.register(bad, pack_id="neon-cursor"))
        manager.shutdown()
        manager.deleteLater()

    def test_oversized_download_is_refused(self) -> None:
        request = FakeDownloadRequest(total=config.MAX_DOWNLOAD_BYTES + 1)
        self.assertIsNone(self.manager.register(request, pack_id="neon-cursor"))
        self.assertTrue(request.cancelled)
        self.assertEqual(self.events[-1]["error"], ERR_TOO_LARGE)

    def test_concurrency_is_capped(self) -> None:
        self.assertEqual(config.MAX_CONCURRENT_DOWNLOADS, 2)
        first = self.manager.register(FakeDownloadRequest(filename="a.zip"), pack_id="neon-cursor")
        second = self.manager.register(FakeDownloadRequest(filename="b.zip"), pack_id="ocean-pack")
        third_request = FakeDownloadRequest(filename="c.zip")
        third = self.manager.register(third_request, pack_id="third-pack")
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertIsNone(third, "a third concurrent download must be refused")
        self.assertTrue(third_request.cancelled)
        self.assertEqual(self.events[-1]["error"], ERR_TOO_MANY)
        self.assertEqual(self.manager.active_count(), 2)

    def test_a_finished_download_frees_a_slot(self) -> None:
        request = FakeDownloadRequest(filename="a.zip")
        first = self.manager.register(request, pack_id="neon-cursor")
        self.manager.register(FakeDownloadRequest(filename="b.zip"), pack_id="ocean-pack")
        request.complete(_zip_bytes())
        self.assertEqual(first.state, STATE_DONE)
        self.assertIsNotNone(self.manager.register(FakeDownloadRequest(filename="c.zip"), pack_id="third"))


def _zip_bytes() -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("arrow.cur", CUR_BYTES)
    return buffer.getvalue()


class ProgressAndCompletionTests(DownloadCase):
    """Item 5: progress tracking and the completion path."""

    def test_progress_updates_are_reported(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip", total=1000)
        record = self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        self.manager.update_progress(record.download_id, 250, 1000)
        self.manager.update_progress(record.download_id, 900, 1000)
        self.assertEqual([e["received"] for e in self.events], [250, 900])
        self.assertTrue(all(e["state"] == STATE_DOWNLOADING for e in self.events))
        self.assertTrue(all(e["downloadId"] == record.download_id for e in self.events))

    def test_engine_progress_signal_is_followed(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip", total=1000)
        self.assertIsNotNone(self.manager.register(request, pack_id="neon-cursor"))
        self.events.clear()
        request.receivedBytes = 500
        request.receivedBytesChanged.emit()
        self.assertEqual(self.events[-1]["received"], 500)

    def test_completion_checks_then_reports_done(self) -> None:
        ready: list[tuple[str, str]] = []
        self.manager.importableReady.connect(lambda i, p: ready.append((i, p)))
        request = FakeDownloadRequest(filename="pack.zip")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.complete(_zip_bytes())
        states = [e["state"] for e in self.events]
        self.assertIn(STATE_CHECKING, states, "the file must be checked before it is accepted")
        self.assertEqual(states[-1], STATE_DONE)
        self.assertTrue(ready, "an importable download must be announced")
        self.assertTrue(record.target.exists(), "the finished file replaces the .part file")
        self.assertFalse(record.part_path.exists())

    def test_state_sequence_is_valid(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.complete(_zip_bytes())
        for event in self.events:
            self.assertIn(event["state"], ("downloading", "checking", "importing", "done",
                                           "cancelled", "failed"))
            for key in ("downloadId", "packId", "state", "received", "total", "error"):
                self.assertIn(key, event, f"downloadChanged must carry {key}")


class CancelTests(DownloadCase):
    """Item 5: cancelling a download."""

    def test_cancel_stops_the_engine_and_removes_the_partial_file(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        record = self.manager.register(request, pack_id="neon-cursor")
        request.write_part_file(b"partial data")
        self.assertTrue(record.part_path.exists())
        self.events.clear()
        self.assertTrue(self.manager.cancel(record.download_id))
        self.assertTrue(request.cancelled, "download.cancel() must be called")
        self.assertFalse(record.part_path.exists(), "the partial file must be deleted")
        self.assertEqual(self.events[-1]["state"], STATE_CANCELLED)
        self.assertEqual(self.events[-1]["error"], "cancelled")

    def test_engine_side_cancellation_is_reported(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.cancel()
        request.stateChanged.emit(request.state)
        self.assertEqual(self.events[-1]["state"], STATE_CANCELLED)

    def test_cancel_all_reports_how_many_were_stopped(self) -> None:
        self.manager.register(FakeDownloadRequest(filename="a.zip"), pack_id="neon-cursor")
        self.manager.register(FakeDownloadRequest(filename="b.zip"), pack_id="ocean-pack")
        self.assertEqual(self.manager.cancel_all(), 2)
        self.assertEqual(self.manager.active_count(), 0)

    def test_cancelling_an_unknown_id_is_false_not_an_error(self) -> None:
        self.assertFalse(self.manager.cancel("does-not-exist"))
        self.assertFalse(self.manager.cancel(None))
        self.assertFalse(self.manager.cancel("../etc/passwd"))

    def test_cancelling_twice_is_harmless(self) -> None:
        record = self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="neon-cursor")
        self.assertTrue(self.manager.cancel(record.download_id))
        self.assertFalse(self.manager.cancel(record.download_id))

    def test_shutdown_cancels_everything_and_forgets_it(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        self.manager.register(request, pack_id="neon-cursor")
        self.manager.shutdown()
        self.assertTrue(request.cancelled)
        self.assertEqual(self.manager.downloads(), {})
        self.assertEqual(list(self.staging.iterdir()) if self.staging.exists() else [], [])


class ErrorStateTests(DownloadCase):
    """Item 5: error states, including hostile content discovered on completion."""

    def test_executable_disguised_as_cur_is_deleted_and_reported(self) -> None:
        request = FakeDownloadRequest(filename="arrow.cur")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.complete(EXE_BYTES)
        self.assertEqual(self.events[-1]["state"], STATE_FAILED)
        self.assertEqual(self.events[-1]["error"], ERR_MAGIC)
        self.assertFalse(record.target.exists(), "hostile content must be deleted, never kept")
        self.assertFalse(record.part_path.exists())

    def test_rar_is_reported_as_unsupported_but_not_imported(self) -> None:
        unsupported: list[tuple[str, str]] = []
        self.manager.unsupportedReady.connect(lambda i, p: unsupported.append((i, p)))
        request = FakeDownloadRequest(filename="pack.rar")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.complete(RAR_BYTES)
        self.assertEqual(self.events[-1]["state"], STATE_FAILED)
        self.assertEqual(self.events[-1]["error"], ERR_UNSUPPORTED)
        self.assertTrue(unsupported, "the user must be offered the chance to keep the file")
        self.assertTrue(record.target.exists(), "a .rar may be kept for the user, just never imported")
        self.assertTrue(all(e["state"] != STATE_DONE for e in self.events), "a .rar is never imported")

    def test_7z_is_also_unsupported_but_kept(self) -> None:
        unsupported: list[tuple[str, str]] = []
        self.manager.unsupportedReady.connect(lambda i, p: unsupported.append((i, p)))
        request = FakeDownloadRequest(filename="pack.7z")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.complete(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 64)
        self.assertEqual(self.events[-1]["error"], ERR_UNSUPPORTED)
        self.assertTrue(record.target.exists(), "a .7z may be kept for the user, never imported")
        self.assertTrue(unsupported)

    def test_a_file_named_exe_is_refused_before_it_starts(self) -> None:
        """Drive-by guard: a program file name never even enters staging."""
        request = FakeDownloadRequest(filename="setup.exe")
        self.events.clear()
        record = self.manager.register(request, pack_id="neon-cursor")
        self.assertIsNone(record, "an executable download must be refused at request time")
        self.assertTrue(request.cancelled)
        self.assertEqual(self.events[-1]["error"], ERR_BLOCKED_TYPE)
        self.assertEqual(self.manager.active_count(), 0)
        self.assertFalse((self.tmp / "setup.exe").exists())

    def test_script_files_are_refused_before_they_start(self) -> None:
        for filename in ("tool.py", "run.sh", "install.ps1", "pack.scr", "x.lnk", "app.msi", "a.AppImage"):
            with self.subTest(filename=filename):
                request = FakeDownloadRequest(filename=filename)
                self.assertIsNone(self.manager.register(request, pack_id="neon-cursor"))
                self.assertTrue(request.cancelled)

    def test_interrupted_download_is_reported_as_failed(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        request.state = FakeDownloadRequest._State("DownloadInterrupted")
        request.stateChanged.emit(request.state)
        self.assertEqual(self.events[-1]["state"], STATE_FAILED)

    def test_missing_file_on_completion_is_reported_as_failed(self) -> None:
        request = FakeDownloadRequest(filename="pack.zip")
        record = self.manager.register(request, pack_id="neon-cursor")
        self.events.clear()
        record.state = STATE_CHECKING
        self.manager.finish(record.download_id)
        self.assertEqual(self.events[-1]["state"], STATE_FAILED)

    def test_size_limit_exceeded_mid_download_cancels(self) -> None:
        manager = _accepting_manager(self.staging, max_bytes=1000)
        try:
            events: list[dict] = []
            manager.downloadChanged.connect(events.append)
            record = manager.register(FakeDownloadRequest(filename="pack.zip", total=0), pack_id="neon-cursor")
            manager.update_progress(record.download_id, 5000, 0)
            self.assertEqual(events[-1]["state"], STATE_CANCELLED)
            self.assertEqual(events[-1]["error"], ERR_TOO_LARGE)
        finally:
            manager.shutdown()
            manager.deleteLater()

    def test_import_failure_is_reported(self) -> None:
        record = self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="neon-cursor")
        self.events.clear()
        self.manager.mark_importing(record.download_id)
        self.assertEqual(self.events[-1]["state"], "importing")
        self.manager.mark_imported(record.download_id, ok=False, error="bad_pack")
        self.assertEqual(self.events[-1]["state"], STATE_FAILED)
        self.assertEqual(self.events[-1]["error"], "bad_pack")

    def test_successful_import_reports_done(self) -> None:
        record = self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="neon-cursor")
        self.manager.mark_imported(record.download_id, ok=True)
        self.assertEqual(self.events[-1]["state"], STATE_DONE)
        self.assertIsNone(self.events[-1]["error"])


class SnapshotTests(DownloadCase):
    def test_snapshot_is_json_friendly(self) -> None:
        self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="neon-cursor")
        snapshot = self.manager.snapshot()
        self.assertEqual(len(snapshot), 1)
        for key in ("downloadId", "packId", "state", "received", "total", "error"):
            self.assertIn(key, snapshot[0])

    def test_get_rejects_hostile_ids(self) -> None:
        for value in (None, 42, "", "../etc/passwd", "a/b", "x" * 500):
            with self.subTest(value=value):
                self.assertIsNone(self.manager.get(value))

    def test_invalid_pack_id_is_dropped_not_stored(self) -> None:
        record = self.manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="../evil")
        self.assertEqual(record.pack_id, "")


class Layer4GateTests(DownloadCase):
    """Whitelist suffixes, tab-scope source binding, gesture gate, confirm dialog."""

    WORKER = "cursor-shuffle-api.tx207xa.workers.dev"

    def test_whitelisted_suffixes_may_start(self) -> None:
        for name in ("pack.zip", "pack.rar", "pack.7z", "pack.tar.gz", "pack.tgz",
                     "arrow.cur", "spin.ani", "pack.cspack", "theme.theme", "pack.inf", "shot.png"):
            with self.subTest(name=name):
                manager = _accepting_manager(self.tmp / ("s-" + name.replace(".", "_")))
                try:
                    self.assertIsNotNone(
                        manager.register(FakeDownloadRequest(filename=name), pack_id="neon-cursor")
                    )
                finally:
                    manager.shutdown()
                    manager.deleteLater()

    def test_double_extension_attacks_are_refused(self) -> None:
        for name in ("pack.zip.exe", "cursor.cur.bat", "pack.html.zip", "pack.zip.scr",
                     "x.tar.gz.msi", "evil.svg", "page.html", "noext", "pack.exe.zip.py"):
            with self.subTest(name=name):
                request = FakeDownloadRequest(filename=name)
                self.assertIsNone(self.manager.register(request, pack_id="neon-cursor"), name)
                self.assertTrue(request.cancelled)
                self.assertEqual(self.events[-1]["error"], ERR_BLOCKED_TYPE)

    def test_wrong_source_host_is_refused(self) -> None:
        # Tab scoped to assets.<shop>; a file coming from files.<shop> is
        # outside its scope even though both hosts are shop subdomains.
        request = FakeDownloadRequest(
            url=f"https://files.{self.WORKER}/pack.zip",
            page_url=f"https://assets.{self.WORKER}/packs/x",
        )
        record = self.manager.register(
            request, pack_id="neon-cursor", page_url=f"https://assets.{self.WORKER}/packs/x",
            initial_host=f"assets.{self.WORKER}",
        )
        self.assertIsNone(record)
        self.assertTrue(request.cancelled)
        self.assertEqual(self.events[-1]["error"], ERR_WRONG_SOURCE)
        self.assertEqual(self.events[-1]["sourceHost"], f"files.{self.WORKER}")

    def test_initial_host_and_shop_origin_sources_pass(self) -> None:
        on_initial = FakeDownloadRequest(
            url=f"https://assets.{self.WORKER}/files/pack.zip",
            page_url=f"https://assets.{self.WORKER}/packs/x",
        )
        self.assertIsNotNone(self.manager.register(
            on_initial, pack_id="neon-cursor",
            page_url=f"https://assets.{self.WORKER}/packs/x",
            initial_host=f"assets.{self.WORKER}",
        ))
        on_shop = FakeDownloadRequest(filename="other.zip")
        self.assertIsNotNone(self.manager.register(
            on_shop, pack_id="ocean-pack", initial_host=f"assets.{self.WORKER}",
        ))

    def test_no_recent_gesture_is_refused(self) -> None:
        manager = DownloadManager(
            staging_dir=self.tmp / "nogesture", confirmer=lambda **_kw: True
        )
        try:
            events: list[dict] = []
            manager.downloadChanged.connect(events.append)
            request = FakeDownloadRequest(filename="pack.zip")
            self.assertIsNone(manager.register(request, pack_id="neon-cursor"))
            self.assertTrue(request.cancelled)
            self.assertEqual(events[-1]["error"], ERR_NO_GESTURE)
            # A fresh gesture (the user actually clicked) lets it through.
            manager.note_user_gesture()
            self.assertIsNotNone(
                manager.register(FakeDownloadRequest(filename="pack.zip"), pack_id="neon-cursor")
            )
        finally:
            manager.shutdown()
            manager.deleteLater()

    def test_stale_gesture_expires(self) -> None:
        clock = [1000.0]
        manager = DownloadManager(
            staging_dir=self.tmp / "stale", confirmer=lambda **_kw: True,
            clock=lambda: clock[0],
        )
        try:
            manager.note_user_gesture()  # at t=1000
            clock[0] = 1000.0 + config.DOWNLOAD_GESTURE_GRACE_SECONDS + 1
            request = FakeDownloadRequest(filename="pack.zip")
            self.assertIsNone(manager.register(request, pack_id="neon-cursor"))
            self.assertTrue(request.cancelled)
        finally:
            manager.shutdown()
            manager.deleteLater()

    def test_declined_confirmation_cancels_before_accept(self) -> None:
        seen: list[dict] = []
        manager = DownloadManager(
            staging_dir=self.tmp / "declined",
            confirmer=lambda **kw: seen.append(kw) or False,
        )
        manager.note_user_gesture()
        try:
            events: list[dict] = []
            manager.downloadChanged.connect(events.append)
            request = FakeDownloadRequest(filename="../../pack.zip", total=2048)
            self.assertIsNone(manager.register(request, pack_id="neon-cursor"))
            self.assertFalse(request.accepted, "declined downloads must never be accepted")
            self.assertTrue(request.cancelled)
            self.assertEqual(events[-1]["error"], ERR_DECLINED)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0]["filename"], "pack.zip", "the dialog shows the sanitised name")
            self.assertEqual(seen[0]["suffix"], ".zip")
            self.assertEqual(seen[0]["total_bytes"], 2048)
            self.assertEqual(seen[0]["source_host"], self.WORKER)
        finally:
            manager.shutdown()
            manager.deleteLater()

    def test_missing_confirmer_fails_closed(self) -> None:
        manager = DownloadManager(staging_dir=self.tmp / "noconfirmer")
        manager.note_user_gesture()
        try:
            request = FakeDownloadRequest(filename="pack.zip")
            self.assertIsNone(manager.register(request, pack_id="neon-cursor"))
            self.assertFalse(request.accepted)
            self.assertTrue(request.cancelled)
        finally:
            manager.shutdown()
            manager.deleteLater()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
