"""Background workers: success, failure and cancellation branches.

The ``run()`` bodies are called directly on the test thread.  Signals with
plain Python receivers are delivered synchronously, so no event loop, real
thread or network is involved.
"""

from __future__ import annotations

import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from cursor_engines.windows_pack import WindowsImportCancelled
from cursor_shuffle.ui import workers

WORKERS = "cursor_shuffle.ui.workers"


def _app() -> QApplication:
    # A QApplication (not QCoreApplication): the shared conftest teardown walks
    # top-level widgets.
    return QApplication.instance() or QApplication([])


def _collect(signal) -> list:
    got: list = []
    signal.connect(lambda *args: got.append(args[0] if len(args) == 1 else args))
    return got


class BackgroundTaskTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_success_emits_the_result(self) -> None:
        task = workers._BackgroundTask(lambda progress: {"ok": True})
        succeeded, failed = _collect(task.succeeded), _collect(task.failed)
        task.run()
        self.assertEqual(succeeded, [{"ok": True}])
        self.assertEqual(failed, [])

    def test_unexpected_error_is_reported_as_failed(self) -> None:
        def boom(progress):
            raise ValueError("disk full")

        task = workers._BackgroundTask(boom)
        failed = _collect(task.failed)
        task.run()
        self.assertEqual(failed, ["disk full"])

    def test_cancelled_import_emits_cancelled_not_failed(self) -> None:
        def cancelled(progress):
            raise WindowsImportCancelled("stop")

        task = workers._BackgroundTask(cancelled)
        hits = []
        task.cancelled.connect(lambda: hits.append("cancelled"))
        failed = _collect(task.failed)
        task.run()
        self.assertEqual(hits, ["cancelled"])
        self.assertEqual(failed, [])

    def test_any_error_after_cancel_request_counts_as_cancelled(self) -> None:
        task = workers._BackgroundTask(lambda progress: (_ for _ in ()).throw(OSError("x")))
        task.request_cancel()
        hits = []
        task.cancelled.connect(lambda: hits.append(True))
        failed = _collect(task.failed)
        task.run()
        self.assertEqual(hits, [True])
        self.assertEqual(failed, [])

    def test_progress_is_forwarded_as_int_and_str(self) -> None:
        def work(progress):
            progress(42.9, 7)  # non-str message and float percent are coerced
            return None

        task = workers._BackgroundTask(work)
        seen = _collect(task.progressChanged)
        task.run()
        self.assertEqual(seen, [(42, "7")])

    def test_progress_after_cancel_request_raises_to_stop_the_work(self) -> None:
        task = workers._BackgroundTask(lambda progress: None)
        task.request_cancel()
        with self.assertRaises(WindowsImportCancelled):
            task._progress(10, "step")


class UpdateTaskTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()

    def test_update_check_success(self) -> None:
        task = workers._UpdateCheckTask()
        got = _collect(task.succeeded)
        with patch(f"{WORKERS}.check_latest_release", return_value={"tag": "v9"}):
            task.run()
        self.assertEqual(got, [{"tag": "v9"}])

    def test_update_check_network_error_is_reported_not_raised(self) -> None:
        task = workers._UpdateCheckTask()
        failed = _collect(task.failed)
        with patch(f"{WORKERS}.check_latest_release", side_effect=OSError("offline")):
            task.run()
        self.assertEqual(failed, ["offline"])

    def test_linux_download_goes_to_the_chosen_appimage_path(self) -> None:
        destination = Path("/tmp/CursorShuffle.AppImage")
        task = workers._UpdateDownloadTask({"name": "a.AppImage"}, destination)
        got = _collect(task.succeeded)
        with patch(f"{WORKERS}.download_release_appimage", return_value=destination) as dl, \
                patch(f"{WORKERS}.download_release_installer") as installer:
            task.run()
        dl.assert_called_once()
        self.assertEqual(dl.call_args.args[1], destination)
        installer.assert_not_called()
        self.assertEqual(got, [str(destination)])

    def test_windows_download_without_destination_uses_the_installer(self) -> None:
        task = workers._UpdateDownloadTask({"name": "setup.exe"})
        got = _collect(task.succeeded)
        with patch(f"{WORKERS}.download_release_installer", return_value=Path("C:/t/setup.exe")) as inst:
            task.run()
        inst.assert_called_once()
        self.assertEqual(got, [str(Path("C:/t/setup.exe"))])

    def test_download_failure_is_reported(self) -> None:
        task = workers._UpdateDownloadTask({"name": "setup.exe"})
        failed = _collect(task.failed)
        with patch(f"{WORKERS}.download_release_installer", side_effect=ValueError("bad checksum")):
            task.run()
        self.assertEqual(failed, ["bad checksum"])


class DecodeTaskTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.signals = workers._PreviewDecodeSignals()
        self.payload = {"name": "Arrow"}

    def _task(self, cancel: threading.Event | None = None) -> workers._PreviewDecodeTask:
        return workers._PreviewDecodeTask(
            self.signals, 3, 1, self.payload, Path("arrow"), 24, cancel_event=cancel
        )

    def test_decoded_frames_are_emitted_with_generation_and_index(self) -> None:
        got = _collect(self.signals.decoded)
        with patch(f"{WORKERS}.get_cached_xcursor_images", return_value=["frame"]):
            self._task().run()
        self.assertEqual(got, [(3, 1, self.payload, ["frame"])])

    def test_decode_error_still_reports_an_empty_result(self) -> None:
        got = _collect(self.signals.decoded)
        with patch(f"{WORKERS}.get_cached_xcursor_images", side_effect=OSError("corrupt")):
            self._task().run()
        self.assertEqual(got, [(3, 1, self.payload, [])])

    def test_cancelled_before_start_does_nothing(self) -> None:
        got = _collect(self.signals.decoded)
        cancel = threading.Event()
        cancel.set()
        with patch(f"{WORKERS}.get_cached_xcursor_images") as decode:
            self._task(cancel).run()
        decode.assert_not_called()
        self.assertEqual(got, [])

    def test_cancelled_during_decode_drops_the_result(self) -> None:
        got = _collect(self.signals.decoded)
        cancel = threading.Event()

        def decode(path, size, should_cancel=None):
            cancel.set()
            return ["late"]

        with patch(f"{WORKERS}.get_cached_xcursor_images", side_effect=decode):
            self._task(cancel).run()
        self.assertEqual(got, [])


class ThumbnailPrimeTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self.signals = workers._ThumbnailPrimeSignals()

    def test_primed_theme_is_announced(self) -> None:
        got = _collect(self.signals.primed)
        with patch(f"{WORKERS}.prime_thumbnail_cache"):
            workers._ThumbnailPrimeTask(self.signals, Path("/themes/a")).run()
        self.assertEqual(got, [str(Path("/themes/a"))])

    def test_prime_error_is_swallowed_and_still_announced(self) -> None:
        got = _collect(self.signals.primed)
        with patch(f"{WORKERS}.prime_thumbnail_cache", side_effect=OSError("x")):
            workers._ThumbnailPrimeTask(self.signals, Path("/themes/a")).run()
        self.assertEqual(got, [str(Path("/themes/a"))])

    def test_cancelled_prime_announces_nothing(self) -> None:
        got = _collect(self.signals.primed)
        cancel = threading.Event()
        cancel.set()
        with patch(f"{WORKERS}.prime_thumbnail_cache") as prime:
            workers._ThumbnailPrimeTask(self.signals, Path("/t"), cancel_event=cancel).run()
        prime.assert_not_called()
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
