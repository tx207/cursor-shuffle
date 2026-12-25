"""Download management for the download tabs (Layer 4).

Every file that arrives here is untrusted and is never executed.

The manager owns the whole life of a download:

* ``register``  — a ``QWebEngineDownloadRequest`` was seen on a download
  tab's profile.  Before ``accept()`` is ever called, in order:

  1. the URL must be a download-source ``https`` URL (shop origins,
     ``DOWNLOAD_HOST_ALLOWLIST``, ``DOWNLOAD_CDN_ALLOWLIST``; ``blob:`` only
     from such a page);
  2. the sanitised file name must pass the extension *whitelist*
     (:func:`security.classify_download_filename`) — dangerous suffixes
     anywhere in the name (``pack.zip.exe``) refuse it;
  3. the source host must be inside the tab's download scope: the tab's
     ``initial_host``, a CDN host, or a shop origin host;
  4. a user gesture must be fresh (the window calls
     :meth:`DownloadManager.note_user_gesture` on clicks; drive-by
     downloads started by page script have none and are refused);
  5. the user must confirm in a dialog showing the sanitised name, type,
     size and the real source host — the safe default button is Cancel.
     The dialog itself is injected as ``confirmer`` so the decision logic
     stays unit-testable without a display; no confirmer means decline.

  Only then is the file written into the app's own staging directory with a
  ``.part`` suffix and ``accept()`` called.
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
ERR_BLOCKED_TYPE = "blocked_file_type"
ERR_DISK = "disk_error"
ERR_CANCELLED = "cancelled"
ERR_FAILED = "download_failed"
ERR_UNSUPPORTED = "unsupported_format"
ERR_MAGIC = "magic_mismatch"
#: Started without a recent user gesture on the tab (drive-by pattern).
ERR_NO_GESTURE = "no_user_gesture"
#: The user pressed Cancel in the confirmation dialog (or none was wired).
ERR_DECLINED = "declined_by_user"
#: Source host outside the tab's download scope (initial host / CDN / shop).
ERR_WRONG_SOURCE = security.URL_REASON_OUTSIDE_CONTEXT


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
    #: Real host the file is being transferred from (shown to the user).
    source_host: str = ""

    def to_payload(self) -> dict[str, Any]:
        """The ``downloadChanged`` payload."""
        return {
            "downloadId": self.download_id,
            "packId": self.pack_id,
            "state": self.state,
            "received": int(self.received),
            "total": int(self.total),
            "error": self.error or None,
            "sourceHost": self.source_host,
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

    #: Called as ``confirmer(filename=…, suffix=…, total_bytes=…, source_host=…)``
    #: before ``accept()``; must return True for the download to start.  ``None``
    #: (the default) means *decline* — downloads fail closed.
    confirmer: Callable[..., bool] | None

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        staging_dir: Path | None = None,
        max_concurrent: int = config.MAX_CONCURRENT_DOWNLOADS,
        max_bytes: int = config.MAX_DOWNLOAD_BYTES,
        importer_fn: Callable[[Path], importer.InspectedFile] | None = None,
        confirmer: Callable[..., bool] | None = None,
        clock: Callable[[], float] | None = None,
        gesture_grace_seconds: float = config.DOWNLOAD_GESTURE_GRACE_SECONDS,
    ) -> None:
        super().__init__(parent)
        self._staging_dir = Path(staging_dir) if staging_dir else config.download_staging_dir()
        self._max_concurrent = max(1, int(max_concurrent))
        self._max_bytes = int(max_bytes)
        self._inspect = importer_fn or importer.inspect_download
        self.confirmer = confirmer
        self._clock = clock or time.monotonic
        self._gesture_grace = max(0.0, float(gesture_grace_seconds))
        self._last_gesture_at = 0.0
        self._downloads: dict[str, DownloadRecord] = {}
        #: File names already claimed by a running download.  Without this two
        #: concurrent downloads of the same name would write the same .part file
        #: and clobber each other, because neither exists on disk yet.
        self._reserved_names: set[str] = set()

    def set_confirmer(self, confirmer: Callable[..., bool] | None) -> None:
        """Attach/replace the confirmation callback (the window wires its dialog)."""
        self.confirmer = confirmer

    # -- user-gesture tracking (drive-by guard) ----------------------------
    def note_user_gesture(self, at: float | None = None) -> None:
        """Record a user gesture on a Shop tab (click, toolbar, bridge action).

        The window calls this on link clicks, new-window requests with a
        gesture, bridge entry points and mouse presses over a web view.  A
        download that starts without one — classic drive-by pattern — is
        refused in :meth:`register`.
        """
        self._last_gesture_at = self._clock() if at is None else float(at)

    def _gesture_fresh(self) -> bool:
        if not self._last_gesture_at:
            return False
        return (self._clock() - self._last_gesture_at) <= self._gesture_grace

    def _confirm(self, *, filename: str, suffix: str, total_bytes: int, source_host: str) -> bool:
        """Ask the user (via the injected confirmer) whether to download.

        Fail-closed: no confirmer wired, or a confirmer that raises, both
        mean "do not download".
        """
        if self.confirmer is None:
            return False
        try:
            return bool(self.confirmer(
                filename=filename, suffix=suffix,
                total_bytes=int(total_bytes or 0), source_host=source_host,
            ))
        except Exception:  # pragma: no cover - a broken dialog must not wave files through
            return False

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
        initial_host: str = "",
    ) -> DownloadRecord | None:
        """Accept or refuse a ``downloadRequested`` from a download tab.

        Layered gate (see module docstring): source URL → file-name
        whitelist → tab-scope source check → fresh user gesture → size /
        concurrency → user confirmation dialog.  Returns the record on
        success.  On any refusal the engine download is cancelled (never
        left dangling), a ``failed`` event with the reason is emitted, and
        ``None`` is returned.
        """
        url = _request_url(request)
        effective_page = page_url or _request_page_url(request)
        source_host = self._source_host(url, effective_page)

        def refuse(error: str) -> None:
            _cancel_request(request)
            self._emit_failed("", pack_id, error, source_host=source_host)

        if not security.is_allowed_download_url(url, effective_page):
            refuse(ERR_BAD_SCHEME)
            return None

        # Whitelist gate: the sanitised name's final suffix must be a known
        # cursor/archive format, and no suffix anywhere may be dangerous —
        # ``pack.zip.exe`` dies here, before anything is written.  (The
        # magic-byte check on completion remains the second line, for
        # hostile bytes hiding behind a harmless-looking name.)
        raw_name = suggested_name or _request_filename(request)
        name_ok, _name_reason, safe_name = security.classify_download_filename(raw_name)
        if not name_ok:
            refuse(ERR_BLOCKED_TYPE if safe_name else ERR_BAD_NAME)
            return None
        suffix = security.suffix_of(safe_name)

        if not self._source_in_scope(source_host, initial_host):
            refuse(ERR_WRONG_SOURCE)
            return None

        if not self._gesture_fresh():
            refuse(ERR_NO_GESTURE)
            return None

        if self.active_count() >= self._max_concurrent:
            refuse(ERR_TOO_MANY)
            return None

        total = _request_total(request)
        if total and total > self._max_bytes:
            refuse(ERR_TOO_LARGE)
            return None

        # Mandatory confirmation: sanitised name, type, size (when known)
        # and the real source host.  The dialog's default button is Cancel;
        # declining (or having no dialog wired) cancels the request here,
        # before accept() — nothing has been written yet.
        if not self._confirm(
            filename=safe_name, suffix=suffix, total_bytes=total, source_host=source_host
        ):
            refuse(ERR_DECLINED)
            return None

        try:
            self._staging_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            refuse(ERR_DISK)
            return None

        target = security.safe_staging_path(self._staging_dir, safe_name)
        if target is None:
            refuse(ERR_BAD_NAME)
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
            source_host=source_host,
        )
        # Written to "<name>.part" while running; renamed only once complete.
        _set_request_path(request, str(record.part_path))
        if not _accept_request(request):
            self._emit_failed(download_id, record.pack_id, ERR_FAILED, source_host=source_host)
            return None

        self._downloads[download_id] = record
        self._reserved_names.add(target.name)
        self._watch(record)
        self._emit(record)
        return record

    # -- Layer-4 source helpers ----------------------------------------------
    @staticmethod
    def _source_host(url: str, page_url: str) -> str:
        """The real host a download is coming from (``blob:`` → its page)."""
        effective = page_url if security.scheme_of(url) == "blob" else url
        return security.normalize_host(security.host_of(effective))

    @staticmethod
    def _source_in_scope(source_host: str, initial_host: str) -> bool:
        """True when ``source_host`` is the tab's initial host (or a true
        subdomain of it), a configured CDN host, or a shop origin host."""
        if not source_host:
            return False
        initial = security.normalize_host(initial_host)
        if initial:
            puny = security.punycode_host(source_host)
            initial_puny = security.punycode_host(initial)
            if puny == initial_puny or puny.endswith("." + initial_puny):
                return True
        # Shop origin hosts count exact-only (a sibling subdomain is a
        # different tab scope); CDN hosts match on a dot boundary.
        if source_host in {security.normalize_host(d) for d in config.SHOP_ORIGIN_DOMAINS}:
            return True
        return security.is_allowed_host(source_host, config.DOWNLOAD_CDN_ALLOWLIST)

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

    def _emit_failed(
        self, download_id: str, pack_id: str, error: str, *, source_host: str = ""
    ) -> None:
        self.downloadChanged.emit({
            "downloadId": download_id,
            "packId": pack_id if security.is_valid_pack_id(pack_id) else "",
            "state": STATE_FAILED,
            "received": 0,
            "total": 0,
            "error": error,
            "sourceHost": source_host,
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
    value = getattr(request, "totalBytes", 0)
    if callable(value):  # the real QWebEngineDownloadRequest exposes a method
        try:
            value = value()
        except Exception:  # pragma: no cover - defensive
            return 0
    try:
        return int(value or 0)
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
    "ERR_BLOCKED_TYPE",
    "ERR_CANCELLED",
    "ERR_DECLINED",
    "ERR_DISK",
    "ERR_FAILED",
    "ERR_MAGIC",
    "ERR_NO_GESTURE",
    "ERR_TOO_LARGE",
    "ERR_TOO_MANY",
    "ERR_UNSUPPORTED",
    "ERR_WRONG_SOURCE",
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
