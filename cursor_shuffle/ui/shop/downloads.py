"""Download management for Tab 2 (the external download page).

Every file that arrives here is untrusted and is never executed.

The manager owns the whole life of a download:

* ``register``  — a ``QWebEngineDownloadRequest`` was seen on Tab 2's profile.
  Only ``https://`` is accepted (``blob:`` only when its page is ``https``);
  the suggested name is sanitised and the file is written into the app's own
  staging directory with a ``.part`` suffix before ``accept()`` is called.
* ``progress`` — ``downloadChanged`` is emitted so the page can update.
* ``finish``   — the finished ``.part`` is magic-checked, then either handed to
  the importer or, for a format we never import, offered to the user to save
  into Downloads.  It is never run.

Concurrency is capped at :data:`~.config.MAX_CONCURRENT_DOWNLOADS`; anything
beyond that is refused with a clear reason instead of piling up.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from . import config, importer, security

#: ``downloadChanged.state`` values.
STATE_DOWNLOADING = "downloading"
STATE_CHECKING = "checking"
STATE_IMPORTING = "importing"
STATE_DONE = "done"
STATE_CANCELLED = "cancelled"
STATE_FAILED = "failed"

VALID_STATES = frozenset({
    STATE_DOWNLOADING, STATE_CHECKING, STATE_IMPORTING, STATE_DONE, STATE_CANCELLED, STATE_FAILED,
})

#: Stable error identifiers reported through ``downloadChanged.error``.
ERR_TOO_MANY = "too_many_downloads"
ERR_TOO_LARGE = "too_large"
ERR_BAD_SCHEME = "blocked_scheme"
ERR_BAD_NAME = "bad_filename"
ERR_DISK = "disk_error"
ERR_CANCELLED = "cancelled"
ERR_FAILED = "download_failed"
ERR_UNSUPPORTED = "unsupported_format"
ERR_MAGIC = "magic_mismatch"


@dataclass
class DownloadRecord:
    """Everything the manager knows about one download."""

    download_id: str
    pack_id: str
    filename: str
    target: Path
    url: str = ""
    state: str = STATE_DOWNLOADING
    received: int = 0
    total: int = 0
    error: str = ""
    #: The engine download object (``QWebEngineDownloadRequest`` or a test fake).
    request: Any = None
    started_at: float = field(default_factory=time.time)

    def to_payload(self) -> dict[str, Any]:
        """The ``downloadChanged`` payload."""
        return {
            "downloadId": self.download_id,
            "packId": self.pack_id,
            "state": self.state,
            "received": int(self.received),
            "total": int(self.total),
            "error": self.error or None,
        }

    @property
    def part_path(self) -> Path:
        """The ``.part`` file this download is currently writing."""
        return Path(str(self.target) + ".part")


class DownloadManager(QObject):
    """Owns every download started from Tab 2."""

    #: ``{downloadId, packId, state, received, total, error}``
    downloadChanged = Signal("QVariant")
    #: Emitted with (downloadId, path) when a download finished and is importable.
    importableReady = Signal(str, str)
    #: Emitted with (downloadId, path) when the format is not importable.
    unsupportedReady = Signal(str, str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        staging_dir: Path | None = None,
        max_concurrent: int = config.MAX_CONCURRENT_DOWNLOADS,
        max_bytes: int = config.MAX_DOWNLOAD_BYTES,
        importer_fn: Callable[[Path], importer.InspectedFile] | None = None,
    ) -> None:
        super().__init__(parent)
        self._staging_dir = Path(staging_dir) if staging_dir else config.download_staging_dir()
        self._max_concurrent = max(1, int(max_concurrent))
        self._max_bytes = int(max_bytes)
        self._inspect = importer_fn or importer.inspect_download
        self._downloads: dict[str, DownloadRecord] = {}
        #: File names already claimed by a running download.  Without this two
        #: concurrent downloads of the same name would write the same .part file
        #: and clobber each other, because neither exists on disk yet.
        self._reserved_names: set[str] = set()

    # -- introspection -----------------------------------------------------
    @property
    def staging_dir(self) -> Path:
        return self._staging_dir

    def downloads(self) -> dict[str, DownloadRecord]:
        return dict(self._downloads)

    def active_count(self) -> int:
        return sum(1 for d in self._downloads.values() if d.state == STATE_DOWNLOADING)

    def snapshot(self) -> list[dict[str, Any]]:
        """Current downloads, for ``getAppState().downloads``."""
        return [d.to_payload() for d in self._downloads.values()]

    def get(self, download_id: object) -> DownloadRecord | None:
        if not security.is_valid_download_id(download_id):
            return None
        return self._downloads.get(download_id)

    # -- starting ----------------------------------------------------------
    def register(
        self,
        request: Any,
        *,
        pack_id: str = "",
        page_url: str = "",
        suggested_name: str = "",
    ) -> DownloadRecord | None:
        """Accept or refuse a ``downloadRequested`` from Tab 2's profile.

        Returns the record on success.  On refusal the engine download is
        cancelled (never left dangling) and ``None`` is returned.
        """
        url = _request_url(request)
        effective_page = page_url or _request_page_url(request)

        if not security.is_allowed_download_url(url, effective_page):
            _cancel_request(request)
            self._emit_failed("", pack_id, ERR_BAD_SCHEME)
            return None

        if self.active_count() >= self._max_concurrent:
            _cancel_request(request)
            self._emit_failed("", pack_id, ERR_TOO_MANY)
            return None

        total = _request_total(request)
        if total and total > self._max_bytes:
            _cancel_request(request)
            self._emit_failed("", pack_id, ERR_TOO_LARGE)
            return None

        raw_name = suggested_name or _request_filename(request) or "download"
        # The app names the file itself; an unusable suggested name falls back
        # to a safe default rather than refusing the download outright.
        safe_name = security.sanitize_filename(raw_name, default="") or security.sanitize_filename("download")
        if not safe_name:
            _cancel_request(request)
            self._emit_failed("", pack_id, ERR_BAD_NAME)
            return None

        try:
            self._staging_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            _cancel_request(request)
            self._emit_failed("", pack_id, ERR_DISK)
            return None

        target = security.safe_staging_path(self._staging_dir, safe_name)
        if target is None:
            _cancel_request(request)
            self._emit_failed("", pack_id, ERR_BAD_NAME)
            return None
        target = self._unique_target(target)

        download_id = uuid.uuid4().hex[:16]
        record = DownloadRecord(
            download_id=download_id,
            pack_id=pack_id if security.is_valid_pack_id(pack_id) else "",
            filename=safe_name,
            target=target,
            url=url,
            total=total,
            request=request,
        )
        # Written to "<name>.part" while running; renamed only once complete.
        _set_request_path(request, str(record.part_path))
        if not _accept_request(request):
            self._emit_failed(download_id, record.pack_id, ERR_FAILED)
            return None

        self._downloads[download_id] = record
        self._reserved_names.add(target.name)
        self._watch(record)
        self._emit(record)
        return record

    def _is_taken(self, path: Path) -> bool:
        """True when ``path`` is on disk or already claimed by a running download."""
        return (
            path.name in self._reserved_names
            or path.exists()
            or Path(str(path) + ".part").exists()
        )

    def _unique_target(self, target: Path) -> Path:
        """Never overwrite a file from an earlier (or still running) download."""
        if not self._is_taken(target):
            return target
        stem, suffix = target.stem, target.suffix
        for index in range(1, 1000):
            candidate = target.with_name(f"{stem}-{index}{suffix}")
            if not self._is_taken(candidate):
                return candidate
        return target.with_name(f"{stem}-{uuid.uuid4().hex[:8]}{suffix}")

    def _release_name(self, record: DownloadRecord) -> None:
        self._reserved_names.discard(record.target.name)

    def _watch(self, record: DownloadRecord) -> None:
        """Follow the engine download's progress and completion signals."""
        request = record.request
        changed = getattr(request, "receivedBytesChanged", None)
        if changed is not None and hasattr(changed, "connect"):
            changed.connect(lambda _r=record: self._on_progress(_r))
        state = getattr(request, "stateChanged", None)
        if state is not None and hasattr(state, "connect"):
            state.connect(lambda _s, _r=record: self._on_state_changed(_r))

    # -- progress ----------------------------------------------------------
    def _on_progress(self, record: DownloadRecord) -> None:
        request = record.request
        record.received = int(getattr(request, "receivedBytes", record.received) or 0)
        total = int(getattr(request, "totalBytes", record.total) or 0)
        if total:
            record.total = total
        if record.received > self._max_bytes:
            # The header lied; stop rather than fill the disk.
            self.cancel(record.download_id, reason=ERR_TOO_LARGE)
            return
        if record.state == STATE_DOWNLOADING:
            self._emit(record)

    def _on_state_changed(self, record: DownloadRecord) -> None:
        state = getattr(record.request, "state", None)
        name = str(getattr(state, "name", state)).lower()
        if "complete" in name:
            self.finish(record.download_id)
        elif "cancel" in name:
            self._finish_cancelled(record)
        elif "interrupt" in name:
            self._finish_failed(record, ERR_FAILED)

    def update_progress(self, download_id: str, received: int, total: int) -> None:
        """Explicit progress update — also the entry point used by tests."""
        record = self.get(download_id)
        if record is None or record.state != STATE_DOWNLOADING:
            return
        record.received = max(0, int(received))
        record.total = max(0, int(total)) or record.total
        if record.received > self._max_bytes:
            self.cancel(download_id, reason=ERR_TOO_LARGE)
            return
        self._emit(record)

    # -- finishing ---------------------------------------------------------
    def finish(self, download_id: str) -> DownloadRecord | None:
        """The engine reported completion: verify the file, then route it."""
        record = self.get(download_id)
        if record is None:
            return None
        record.state = STATE_CHECKING
        record.received = record.total = max(record.received, record.total)
        self._emit(record)

        part = record.part_path
        if not part.exists():
            # Some engines write straight to the target name.
            part = record.target
        if not part.exists():
            return self._finish_failed(record, ERR_FAILED)

        try:
            part.replace(record.target)
        except OSError:
            return self._finish_failed(record, ERR_DISK)

        inspected = self._inspect(record.target)
        if inspected.allowed:
            record.state = STATE_DONE
            record.error = ""
            self._emit(record)
            self.importableReady.emit(record.download_id, str(record.target))
            return record

        # Two very different refusals, handled differently on purpose:
        #
        #  * hostile — the bytes are a program, or they contradict the file
        #    name ("payload.exe" renamed to "arrow.cur").  Deleted outright and
        #    never offered to the user.
        #  * merely unsupported — .rar/.7z and friends.  The spec asks us to
        #    offer to save the file into Downloads, so it is reported, not
        #    deleted, and never imported.
        hostile = (
            inspected.reason in ("executable", "magic-mismatch")
            or security.is_executable_suffix(record.filename)
        )
        if hostile:
            _unlink_quietly(record.target)
            return self._finish_failed(record, ERR_MAGIC)
        if inspected.reason == "too-large":
            _unlink_quietly(record.target)
            return self._finish_failed(record, ERR_TOO_LARGE)
        record.state = STATE_FAILED
        record.error = ERR_UNSUPPORTED
        self._emit(record)
        self.unsupportedReady.emit(record.download_id, str(record.target))
        return record

    def mark_importing(self, download_id: str) -> None:
        record = self.get(download_id)
        if record is None:
            return
        record.state = STATE_IMPORTING
        self._emit(record)

    def mark_imported(self, download_id: str, *, ok: bool, error: str = "") -> None:
        record = self.get(download_id)
        if record is None:
            return
        if ok:
            record.state = STATE_DONE
            record.error = ""
        else:
            record.state = STATE_FAILED
            record.error = error or ERR_FAILED
        self._emit(record)

    # -- cancelling --------------------------------------------------------
    def cancel(self, download_id: object, *, reason: str = ERR_CANCELLED) -> bool:
        """Cancel one download and remove its partial file."""
        record = self.get(download_id)
        if record is None:
            return False
        if record.state in (STATE_DONE, STATE_CANCELLED, STATE_FAILED):
            return False
        _cancel_request(record.request)
        _unlink_quietly(record.part_path)
        _unlink_quietly(record.target)
        self._release_name(record)
        record.state = STATE_CANCELLED
        record.error = reason
        self._emit(record)
        return True

    def cancel_all(self) -> int:
        """Cancel every running download (used when Tab 2 or the app closes)."""
        cancelled = 0
        for download_id in list(self._downloads):
            record = self._downloads.get(download_id)
            if record is not None and record.state == STATE_DOWNLOADING and self.cancel(download_id):
                cancelled += 1
        return cancelled

    def remove(self, download_id: object) -> None:
        record = self.get(download_id)
        if record is None:
            return
        _unlink_quietly(record.part_path)
        self._release_name(record)
        self._downloads.pop(record.download_id, None)

    def clear_finished(self) -> None:
        for download_id, record in list(self._downloads.items()):
            if record.state in (STATE_DONE, STATE_CANCELLED, STATE_FAILED):
                self._release_name(record)
                self._downloads.pop(download_id, None)

    def shutdown(self) -> None:
        """Cancel everything and forget it; called when the Shop window closes."""
        self.cancel_all()
        for record in list(self._downloads.values()):
            _unlink_quietly(record.part_path)
        self._downloads.clear()

    # -- internals ---------------------------------------------------------
    def _finish_cancelled(self, record: DownloadRecord) -> DownloadRecord:
        self._release_name(record)
        _unlink_quietly(record.part_path)
        record.state = STATE_CANCELLED
        record.error = ERR_CANCELLED
        self._emit(record)
        return record

    def _finish_failed(self, record: DownloadRecord, error: str) -> DownloadRecord:
        self._release_name(record)
        _unlink_quietly(record.part_path)
        record.state = STATE_FAILED
        record.error = error
        self._emit(record)
        return record

    def _emit_failed(self, download_id: str, pack_id: str, error: str) -> None:
        self.downloadChanged.emit({
            "downloadId": download_id,
            "packId": pack_id if security.is_valid_pack_id(pack_id) else "",
            "state": STATE_FAILED,
            "received": 0,
            "total": 0,
            "error": error,
        })

    def _emit(self, record: DownloadRecord) -> None:
        if record.state not in VALID_STATES:  # pragma: no cover - defensive
            record.state = STATE_FAILED
        self.downloadChanged.emit(record.to_payload())


# ---------------------------------------------------------------------------
# Small adapters so fakes and the real QWebEngineDownloadRequest both work
# ---------------------------------------------------------------------------
def _text_attr(request: Any, name: str) -> str:
    value = getattr(request, name, "")
    if callable(value):
        try:
            value = value()
        except Exception:  # pragma: no cover - defensive
            return ""
    return str(value or "")


def _request_url(request: Any) -> str:
    return _text_attr(request, "url")


def _request_page_url(request: Any) -> str:
    return _text_attr(request, "pageUrl")


def _request_filename(request: Any) -> str:
    return _text_attr(request, "downloadFileName")


def _request_total(request: Any) -> int:
    try:
        return int(getattr(request, "totalBytes", 0) or 0)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return 0


def _set_request_path(request: Any, path: str) -> None:
    setter = getattr(request, "setDownloadDirectory", None)
    nametext = getattr(request, "setDownloadFileName", None)
    if callable(setter) and callable(nametext):
        # Qt 6 wants the directory and the file name separately.
        target = Path(path)
        try:
            setter(str(target.parent))
            nametext(target.name)
            return
        except Exception:  # pragma: no cover - defensive
            return
    fallback = getattr(request, "setPath", None)
    if callable(fallback):
        try:
            fallback(path)
        except Exception:  # pragma: no cover - defensive
            return


def _accept_request(request: Any) -> bool:
    accept = getattr(request, "accept", None)
    if not callable(accept):
        return False
    try:
        accept()
        return True
    except Exception:  # pragma: no cover - defensive
        return False


def _cancel_request(request: Any) -> None:
    cancel = getattr(request, "cancel", None)
    if callable(cancel):
        try:
            cancel()
        except Exception:  # pragma: no cover - defensive
            return


def _unlink_quietly(path: Path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:  # pragma: no cover - defensive
        return


__all__ = [
    "ERR_BAD_NAME",
    "ERR_BAD_SCHEME",
    "ERR_CANCELLED",
    "ERR_DISK",
    "ERR_FAILED",
    "ERR_MAGIC",
    "ERR_TOO_LARGE",
    "ERR_TOO_MANY",
    "ERR_UNSUPPORTED",
    "STATE_CANCELLED",
    "STATE_CHECKING",
    "STATE_DONE",
    "STATE_DOWNLOADING",
    "STATE_FAILED",
    "STATE_IMPORTING",
    "VALID_STATES",
    "DownloadManager",
    "DownloadRecord",
]
