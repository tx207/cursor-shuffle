"""Verify, unpack and install a file the Shop tab downloaded.

The rule this module exists to enforce: **a downloaded file is untrusted data
and is never executed**.  Everything here is Qt-free so the security behaviour
can be tested against real hostile archives in ``tests/unit/test_shop_importer.py``.

Pipeline
--------
``inspect_download``   magic-byte check — the extension is never trusted
``unpack_safely``     bounded extraction: no ``..``, no absolute paths, no
                      symlinks, no Windows reserved names, capped file count
                      and capped unpacked size (zip-bomb protection)
``install_atomically`` build the pack in a staging directory, then rename it
                      into the library; a failure leaves nothing behind

Only cursor files survive unpacking; anything else is ignored.  ``.inf`` files
are read as *text* to recover the role mapping and are never executed or handed
to an installer.
"""

from __future__ import annotations

import os
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import config, security

#: Cursor file kinds the importer keeps, by extension.
CURSOR_SUFFIXES = (".cur", ".ani")

#: Text files read (never run) to recover a Windows pack's role mapping.
INF_SUFFIXES = (".inf",)


class ImportRefused(Exception):
    """Raised when a download cannot be accepted.  Message is user-facing."""


class ImportCancelled(Exception):
    """Raised when the user cancels part-way through."""


@dataclass
class InspectedFile:
    """Result of looking at a downloaded file before anything is unpacked."""

    path: Path
    filename: str
    suffix: str
    kind: str
    allowed: bool
    reason: str = ""

    @property
    def importable(self) -> bool:
        return self.allowed


@dataclass
class UnpackResult:
    """What survived a safe unpack."""

    root: Path
    cursor_files: list[Path] = field(default_factory=list)
    inf_files: list[Path] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    total_bytes: int = 0


# ---------------------------------------------------------------------------
# Step 1 — look before unpacking
# ---------------------------------------------------------------------------
def _read_head(path: Path, size: int = 16) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return b""


def inspect_download(path: Path) -> InspectedFile:
    """Decide whether a downloaded file may be imported at all.

    Never trusts the extension: the first bytes are sniffed and must match what
    the name claims.  ``payload.exe`` renamed to ``cursor.cur`` is refused here,
    as is anything over the size limit.
    """
    path = Path(path)
    name = path.name
    suffix = security.suffix_of(name)
    if not path.is_file():
        return InspectedFile(path, name, suffix, "", False, "missing")
    try:
        size = path.stat().st_size
    except OSError:
        return InspectedFile(path, name, suffix, "", False, "unreadable")
    if size == 0:
        return InspectedFile(path, name, suffix, "", False, "empty")
    if size > config.MAX_DOWNLOAD_BYTES:
        return InspectedFile(path, name, suffix, "", False, "too-large")

    head = _read_head(path)
    kind = security.sniff_kind(head)

    if security.looks_executable(head):
        # A program, whatever it is called.  Never imported, never run.
        return InspectedFile(path, name, suffix, kind, False, "executable")

    if suffix in security.DANGEROUS_SUFFIXES:
        return InspectedFile(path, name, suffix, kind, False, "dangerous-suffix")

    if not security.is_allowed_download_suffix(name):
        return InspectedFile(path, name, suffix, kind, False, "unsupported-suffix")

    if not security.magic_matches_suffix(head, name):
        return InspectedFile(path, name, suffix, kind, False, "magic-mismatch")

    return InspectedFile(path, name, suffix, kind, True, "")


def is_importable(path: Path) -> bool:
    """Convenience wrapper around :func:`inspect_download`."""
    return inspect_download(path).allowed


# ---------------------------------------------------------------------------
# Step 2 — bounded, escape-proof unpacking
# ---------------------------------------------------------------------------
def _check_cancelled(cancel) -> None:
    if cancel is not None and cancel():
        raise ImportCancelled()


def _zip_is_symlink(info: zipfile.ZipInfo) -> bool:
    """True when a zip member is stored as a symlink (Unix mode in high bits)."""
    mode = info.external_attr >> 16
    return (mode & 0o170000) == 0o120000


def _declared_totals(archive: zipfile.ZipFile) -> tuple[int, int]:
    entries = archive.infolist()
    return len(entries), sum(max(0, e.file_size) for e in entries)


def _walk_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            found.append(Path(dirpath) / name)
    return found


def unpack_safely(
    archive_path: Path,
    dest: Path,
    *,
    cancel=None,
    max_files: int = config.MAX_ARCHIVE_FILES,
    max_bytes: int = config.MAX_UNPACKED_BYTES,
) -> UnpackResult:
    """Extract ``archive_path`` into ``dest`` without letting it escape.

    Refuses the whole archive when it declares more files or bytes than the
    configured limits (this is what stops a zip bomb), and refuses individual
    members that are absolute, contain ``..``, are symlinks or use a Windows
    reserved device name.  Nothing is ever written outside ``dest``.
    """
    archive_path = Path(archive_path)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    result = UnpackResult(root=dest)
    dest_resolved = dest.resolve()

    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ImportRefused("not-an-archive") from exc

    with archive:
        count, declared = _declared_totals(archive)
        if count > max_files:
            raise ImportRefused("too-many-files")
        # An archive honestly declaring 10 GB is refused before a byte is written.
        if declared > max_bytes:
            raise ImportRefused("archive-too-large")

        written = 0
        for info in archive.infolist():
            _check_cancelled(cancel)
            name = info.filename
            if name.endswith("/"):
                continue
            if _zip_is_symlink(info):
                result.ignored.append(name)
                continue
            rel = security.safe_member_relpath(name)
            if rel is None:
                # "..", absolute, drive letter, UNC, reserved name, ADS …
                result.ignored.append(name)
                continue
            target = dest / Path(*rel.parts)
            if not security.is_within_directory(dest, target):
                result.ignored.append(name)
                continue

            # Bound what is actually decompressed, not just what was declared:
            # the declared size in a zip header is attacker-controlled.
            if max_bytes - written <= 0:
                raise ImportRefused("archive-too-large")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(info) as source, open(target, "wb") as output:
                    while True:
                        _check_cancelled(cancel)
                        chunk = source.read(64 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > max_bytes:
                            output.close()
                            target.unlink(missing_ok=True)
                            raise ImportRefused("archive-too-large")
                        output.write(chunk)
            except ImportCancelled:
                target.unlink(missing_ok=True)
                raise
            except ImportRefused:
                raise
            except (zipfile.BadZipFile, OSError) as exc:
                target.unlink(missing_ok=True)
                raise ImportRefused("corrupt-archive") from exc

            result.total_bytes = written
            if len(_walk_files(dest)) > max_files:
                raise ImportRefused("too-many-files")

            suffix = target.suffix.lower()
            if suffix in CURSOR_SUFFIXES:
                result.cursor_files.append(target)
            elif suffix in INF_SUFFIXES:
                result.inf_files.append(target)
            else:
                # Anything that is not a cursor (scripts, executables, .lnk …)
                # is dropped immediately and never kept on disk.
                result.ignored.append(str(rel))
                target.unlink(missing_ok=True)

    _assert_no_escape(dest_resolved, result)
    return result


def _assert_no_escape(dest_resolved: Path, result: UnpackResult) -> None:
    """Belt-and-braces: every path we kept must really be inside ``dest``."""
    for path in list(result.cursor_files) + list(result.inf_files):
        resolved = Path(path).resolve()
        if resolved != dest_resolved and dest_resolved not in resolved.parents:
            raise ImportRefused("escaped-destination")


def read_inf_as_text(path: Path, *, limit: int = 64 * 1024) -> str:
    """Read an ``.inf`` as plain text.  It is never executed or installed.

    Used only to recover which cursor file maps to which role.  Decoding errors
    are replaced rather than raised, and the read is bounded.
    """
    try:
        with open(path, "rb") as handle:
            raw = handle.read(limit)
    except OSError:
        return ""
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Step 3 — atomic install into the library
# ---------------------------------------------------------------------------
def install_atomically(source_dir: Path, library_dir: Path, theme_id: str, *, cancel=None) -> Path:
    """Move ``source_dir`` into ``library_dir/theme_id`` as one atomic step.

    The pack is fully built in a staging directory on the *same filesystem* as
    the library and then renamed into place, so the library never contains a
    half-written pack.  An existing pack of the same id is replaced only once
    the new one is complete.
    """
    if not security.is_valid_pack_id(theme_id):
        raise ImportRefused("bad-pack-id")
    source_dir = Path(source_dir)
    library_dir = Path(library_dir)
    library_dir.mkdir(parents=True, exist_ok=True)
    final = library_dir / theme_id
    if not security.is_within_directory(library_dir, final):
        raise ImportRefused("escaped-destination")

    staging = library_dir / f".staging-{theme_id}-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        _check_cancelled(cancel)
        shutil.copytree(source_dir, staging, symlinks=False)
        _check_cancelled(cancel)
        if final.exists():
            shutil.rmtree(final, ignore_errors=True)
        os.replace(staging, final)  # atomic on the same filesystem
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final


__all__ = [
    "CURSOR_SUFFIXES",
    "INF_SUFFIXES",
    "ImportCancelled",
    "ImportRefused",
    "InspectedFile",
    "UnpackResult",
    "inspect_download",
    "install_atomically",
    "is_importable",
    "read_inf_as_text",
    "unpack_safely",
]
