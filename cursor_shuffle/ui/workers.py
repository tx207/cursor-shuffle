"""Background worker threads and decode tasks for the UI."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThread, Signal

from ..services.update_checker import (
    check_latest_release,
    download_release_appimage,
    download_release_installer,
)
from cursor_engines.windows_pack import WindowsImportCancelled
from ..cursors.xcursor import get_cached_xcursor_images, prime_thumbnail_cache


class _BackgroundTask(QThread):
    """Run a callable on a worker thread with progress + cancellation.

    ``fn`` receives a ``progress(percent, message)`` callable it may invoke
    from the worker thread; the callable raises
    :class:`WindowsImportCancelled` (or any exception, treated as cancel when
    cancellation was requested) once :meth:`request_cancel` was called.
    """

    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    progressChanged = Signal(int, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel_requested = False

    def request_cancel(self) -> None:
        self._cancel_requested = True

    def _progress(self, percent: int, message: str) -> None:
        if self._cancel_requested:
            raise WindowsImportCancelled(message)
        self.progressChanged.emit(int(percent), str(message))

    def run(self) -> None:
        try:
            result = self._fn(self._progress)
        except WindowsImportCancelled:
            self.cancelled.emit()
            return
        except Exception as exc:  # worker must never die silently
            if self._cancel_requested:
                self.cancelled.emit()
            else:
                self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class _UpdateCheckTask(QThread):
    """Perform the GitHub release request without blocking the UI thread."""

    succeeded = Signal(object)
    failed = Signal(str)

    def run(self) -> None:
        try:
            self.succeeded.emit(check_latest_release())
        except Exception as exc:  # network errors should never crash the app
            self.failed.emit(str(exc))


class _UpdateDownloadTask(QThread):
    """Download and verify a GitHub release asset without blocking the UI.

    ``destination`` (Linux) names the file the user picked for the new
    AppImage; without it the Windows installer goes to a temporary file.
    """

    succeeded = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, asset: dict, destination: Path | None = None):
        super().__init__()
        self._asset = asset
        self._destination = destination

    def run(self) -> None:
        def report(received: int, total: int) -> None:
            self.progress.emit(received, total)

        try:
            if self._destination is not None:
                path = download_release_appimage(
                    self._asset, self._destination, progress=report
                )
            else:
                path = download_release_installer(self._asset, progress=report)
            self.succeeded.emit(str(path))
        except Exception as exc:
            self.failed.emit(str(exc))


_ACTIVE_UPDATE_TASKS: set[QThread] = set()


def _release_update_check_task(task: QThread) -> None:
    # Keep a task alive if the main window is closed during its bounded request.
    _ACTIVE_UPDATE_TASKS.discard(task)
    task.deleteLater()


class _PreviewDecodeSignals(QObject):
    # (generation, index, payload-dict, [(QImage, xhot, yhot, delay), ...])
    decoded = Signal(int, int, object, object)


class _PreviewDecodeTask(QRunnable):
    """Decode one tile's Xcursor frames (QImage only) off the GUI thread."""

    def __init__(self, signals: _PreviewDecodeSignals, generation: int, index: int,
                 payload: dict, cursor_path: Path, preferred_size: int,
                 cancel_event: threading.Event | None = None):
        super().__init__()
        self._signals = signals
        self._generation = generation
        self._index = index
        self._payload = payload
        self._cursor_path = cursor_path
        self._preferred_size = preferred_size
        self._cancel_event = cancel_event

    def _cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    def run(self) -> None:
        if self._cancelled():
            return
        try:
            if self._cancel_event is None:
                frames = get_cached_xcursor_images(self._cursor_path, self._preferred_size)
            else:
                frames = get_cached_xcursor_images(
                    self._cursor_path,
                    self._preferred_size,
                    should_cancel=self._cancelled,
                )
        except Exception:
            frames = []
        if not self._cancelled():
            self._signals.decoded.emit(self._generation, self._index, self._payload, frames)


class _ThumbnailPrimeSignals(QObject):
    primed = Signal(str)  # theme path


class _ThumbnailPrimeTask(QRunnable):
    def __init__(self, signals: _ThumbnailPrimeSignals, theme_path: Path, size: int = 24,
                 cancel_event: threading.Event | None = None):
        super().__init__()
        self._signals = signals
        self._theme_path = theme_path
        self._size = size
        self._cancel_event = cancel_event

    def _cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    def run(self) -> None:
        if self._cancelled():
            return
        try:
            if self._cancel_event is None:
                prime_thumbnail_cache(self._theme_path, self._size)
            else:
                prime_thumbnail_cache(
                    self._theme_path, self._size, should_cancel=self._cancelled
                )
        except Exception:
            pass
        if not self._cancelled():
            self._signals.primed.emit(str(self._theme_path))
