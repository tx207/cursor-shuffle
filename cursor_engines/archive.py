"""Safe ZIP extraction for cursor packs, independent of the app package.

ZIP path adapted from ``cursor_shuffle.core.archive_safe`` (Windows pack
import only ever extracts ``.zip`` sources; the app keeps its TAR-aware
extractor for theme backups).  Error messages are English unless a host
registers a translator with :func:`set_translator` — the app does, to keep
its localized wording.
"""

from __future__ import annotations

import lzma
import os
import re
import shutil
import stat
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Callable

_MESSAGES = {
    "err_archive_too_many_entries": "The archive contains {count} entries; the limit is {limit}.",
    "err_archive_entry_too_large": "The archive contains an entry larger than {limit}: {name}",
    "err_archive_expands_too_large": "The archive expands to more than {limit}; refusing to extract it.",
    "err_archive_bad_entry": "The archive contains an invalid entry: {name}",
    "err_archive_traversal": "The archive contains an unsafe path (Path Traversal): {name}",
    "err_archive_symlink": "The archive contains a symlink that cannot be accepted: {name}",
    "err_archive_corrupt": "The archive is damaged and cannot be read.",
    "err_archive_unsupported": "Unsupported archive format.",
    "err_symlink_escape": "The symlink {name} points outside the folder (target: {target})",
}

_translator: Callable[..., str] | None = None


def set_translator(translator: Callable[..., str] | None) -> None:
    """Register a ``(key, **kwargs) -> str`` message translator (app hook)."""
    global _translator
    _translator = translator


def _tr(key: str, **kwargs) -> str:
    if _translator is not None:
        return _translator(key, **kwargs)
    template = _MESSAGES.get(key, key)
    try:
        return template.format(**kwargs)
    except KeyError:
        return template


MAX_ARCHIVE_MEMBERS = 20_000


MAX_ARCHIVE_ENTRY_BYTES = 256 * 1024 * 1024


MAX_ARCHIVE_TOTAL_BYTES = 512 * 1024 * 1024


def _format_limit(limit: int) -> str:
    if limit >= 1024 * 1024:
        return f"{limit // (1024 * 1024)} MB"
    return f"{limit} bytes"


def _check_member_count(count: int) -> None:
    if count > MAX_ARCHIVE_MEMBERS:
        raise ValueError(
            _tr(
                "err_archive_too_many_entries",
                count=count,
                limit=MAX_ARCHIVE_MEMBERS,
            )
        )


def _check_declared_sizes(entries: list[tuple[str, int]]) -> None:
    """Validate declared member sizes before a single byte is written."""
    limit = _format_limit(MAX_ARCHIVE_ENTRY_BYTES)
    total = 0
    for name, size in entries:
        if size < 0:
            raise ValueError(_tr("err_archive_bad_entry", name=name))
        if size > MAX_ARCHIVE_ENTRY_BYTES:
            raise ValueError(_tr("err_archive_entry_too_large", name=name, limit=limit))
        total += size
        if total > MAX_ARCHIVE_TOTAL_BYTES:
            raise ValueError(
                _tr("err_archive_expands_too_large", limit=_format_limit(MAX_ARCHIVE_TOTAL_BYTES))
            )


class _WriteBudget:
    """Track bytes written so a lying size header cannot fill the disk."""

    def __init__(self, limit: int = MAX_ARCHIVE_TOTAL_BYTES) -> None:
        self._remaining = limit

    def consume(self, amount: int) -> None:
        self._remaining -= amount
        if self._remaining < 0:
            raise ValueError(
                _tr("err_archive_expands_too_large", limit=_format_limit(MAX_ARCHIVE_TOTAL_BYTES))
            )


def _copy_member(source, output, budget: _WriteBudget) -> None:
    while True:
        chunk = source.read(1024 * 1024)
        if not chunk:
            return
        budget.consume(len(chunk))
        output.write(chunk)


def _member_path(name: str) -> PurePosixPath:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or "\x00" in normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized)
        or ".." in path.parts
    ):
        raise ValueError(_tr("err_archive_traversal", name=name))
    return path


def _target(dest: Path, dest_resolved: Path, name: str) -> Path:
    path = _member_path(name)
    target = dest.joinpath(*path.parts)
    # Resolve existing parents so a pre-existing symlink cannot redirect a write.
    parent = target.parent.resolve()
    if not parent.is_relative_to(dest_resolved) or target.is_symlink():
        raise ValueError(_tr("err_archive_traversal", name=name))
    return target


def decode_unmarked(raw: bytes, *, cyrillic: str, western: str) -> str:
    """Text without a record of its encoding: UTF-8, or a code page of Windows.

    Guessed from the characters.  East Asian and Cyrillic words are unbroken
    runs of bytes above ASCII, whereas accented Western letters stand alone.
    """
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    if re.fullmatch(rb"(?:[\x00-\x7f]|[\xa1-\xa9][\xa1-\xbf])*", raw):
        # Only signs, and always two at once: Chinese punctuation.
        return raw.decode("gb18030", errors="replace")
    runs = [len(run) for run in re.findall(rb"[\x80-\xff]+", raw)]
    words = max(runs) >= 4
    pairs = words and sum(length % 2 for length in runs) * 10 <= len(runs)
    for encoding, possible, typical, minimum, share in (
        # Kana, unless one stands alone, occur in no other language.
        ("cp932", True, r"[\u3041-\u30fe][\u3041-\u30fe\u4e00-\u9fff]", 2, 0),
        # Read as Cyrillic, Chinese gives letters as well, but no regular words.
        (cyrillic, words, r"\b(?:[\u0401-\u042f]?[\u0430-\u0451]+|[\u0401-\u042f]+)\b", 2, 0.6),
        # Short Chinese names look Korean, too, and are far more common.
        ("cp949", pairs, r"[\uac00-\ud7a3]+", 5, 0.9),
        ("gb18030", pairs, r"[\u4e00-\u9fff]+", 1, 0),
    ):
        try:
            text = raw.decode(encoding) if possible else ""
        except UnicodeDecodeError:
            continue
        found = sum(map(len, re.findall(typical, text)))
        if found >= minimum and found >= share * len(re.findall(r"[^\x00-\x7f]", text)):
            return text
    return raw.decode(western, errors="replace")


def zip_member_names(archive: zipfile.ZipFile) -> dict[zipfile.ZipInfo, str]:
    """The name of every member, also of those written in a code page of Windows."""
    names = {member: member.filename for member in archive.infolist()}
    unmarked = {}
    for member in names:
        # Python reads such a name as cp437, unless it finds a better one in the archive.
        original = member.orig_filename.partition("\0")[0]
        if (
            not member.flag_bits & 0x800
            and not original.isascii()
            and member.filename == original.replace(os.sep, "/")
        ):
            unmarked[member] = original.encode("cp437")
    # Decoded together, as a single name can be too short to tell.
    decoded = decode_unmarked(b"\0".join(unmarked.values()), cyrillic="cp866", western="cp437")
    names.update(zip(unmarked, decoded.split("\0")))
    return names


def _is_link_loop(path: Path) -> bool:
    """True when following ``path`` never ends.

    ``Path.resolve()`` cannot be relied on for this: unlike on POSIX, Windows
    returns a path for a symlink loop instead of raising.
    """
    current, pending = Path(path.anchor), list(path.parts[1:])
    hops = 0
    while pending:
        part = pending.pop(0)
        if part == "..":
            current = current.parent
        elif not (current / part).is_symlink():
            current /= part
        else:
            hops += 1
            if hops > 40:  # the limit Linux itself applies
                return True
            link = Path(os.readlink(current / part))
            if link.is_absolute():
                current, pending = Path(link.anchor), list(link.parts[1:]) + pending
            else:
                pending = list(link.parts) + pending
    return False


def _check_link(dest: Path, dest_resolved: Path, name: str, linkname: str) -> None:
    """Refuse a link that, going by the names alone, leads out of the archive."""
    link = PurePosixPath(linkname)
    if not linkname or "\x00" in linkname or link.is_absolute() or re.match(r"^[A-Za-z]:", linkname):
        raise ValueError(_tr("err_archive_symlink", name=name))
    parts: list[str] = []
    for part in (PurePosixPath(name.replace("\\", "/")).parent / link).parts:
        if part == "..":
            if not parts:
                raise ValueError(_tr("err_archive_symlink", name=name))
            parts.pop()
        else:
            parts.append(part)
    if not dest.joinpath(*parts).resolve().is_relative_to(dest_resolved):
        raise ValueError(_tr("err_archive_symlink", name=name))


def create_links(links: list[tuple[str, str]], root: Path, limit: int = MAX_ARCHIVE_TOTAL_BYTES) -> None:
    """Create the ``(name, target)`` links below ``root``, or copies where links are not allowed.

    Raises ValueError, and leaves none of them, when one leads out of ``root``.
    ``limit`` is how many bytes the copies may take.
    """
    root_resolved = root.resolve()
    links = [(name, linkname.replace("\\", "/")) for name, linkname in links]
    for name, linkname in links:
        _check_link(root, root_resolved, name, linkname)
    created: list[tuple[Path, str]] = []
    to_copy: list[tuple[Path, str]] = []
    try:
        for name, linkname in links:
            # Checked again here: an earlier link may now be this one's parent.
            target = _target(root, root_resolved, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError(_tr("err_archive_bad_entry", name=target.name))
            created.append((target, name))
            if not make_link(target, linkname):
                to_copy.append((target, linkname))
        # Links can change where other links lead, so the lexical check above
        # is not enough: resolve each one for real once all of them exist.
        for target, name in created:
            if _is_link_loop(target.absolute()) or not target.resolve().is_relative_to(root_resolved):
                raise ValueError(_tr("err_archive_symlink", name=name))
        copy_links(to_copy, root, limit)
    except BaseException:
        # Newest first, so no path is removed through a link already gone.
        for target, _name in reversed(created):
            if target.is_symlink() or target.is_file():
                target.unlink()
        raise


def make_link(link: Path, target: str) -> bool:
    """Create a symlink; False where the system does not allow it, as on most Windows PCs."""
    try:
        # Windows does not follow a link written with "/".
        os.symlink(target.replace("/", os.sep), link)
    except (OSError, NotImplementedError):
        return False
    return True


def copy_links(links: list[tuple[Path, str]], root: Path, limit: int = MAX_ARCHIVE_TOTAL_BYTES) -> None:
    """Put copies in place of the ``(link, target)`` that could not be created.

    A link that leads nowhere is left out.  Raises ValueError for one that
    leads out of ``root``.
    """
    root = root.resolve()
    budget = _WriteBudget(limit)

    def copy(source: Path, link: Path) -> None:
        budget.consume(source.stat().st_size)
        link.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, link)

    waiting = []
    for link, target in links:
        source = (link.parent / target).resolve()
        if not source.is_relative_to(root) or link.resolve().is_relative_to(source):
            raise ValueError(_tr("err_symlink_escape", name=link.name, target=target))
        waiting.append((source, link))
    while waiting:
        # What a link leads to may itself be a link that comes later.
        ready = [pair for pair in waiting if pair[0].is_file()]
        waiting = [pair for pair in waiting if not pair[0].is_file()]
        for source, link in ready:
            copy(source, link)
        if not ready:
            break
    for folder, link in waiting:
        for source in [path for path in folder.rglob("*") if path.is_file()]:
            copy(source, link / source.relative_to(folder))


def _extract_zip_safely(
    archive_path: Path, dest: Path, dest_resolved: Path, only: tuple[str, ...]
) -> list[tuple[str, str]]:
    """Write the files and return the links as ``(name, target)``."""
    links: list[tuple[str, str]] = []
    with zipfile.ZipFile(archive_path) as archive:
        # `tar -C theme .` adds a "./" folder: the top level itself, not a path to check.
        members = [
            (member, name) for member, name in zip_member_names(archive).items()
            if name != "./" and name.lower().endswith(only)
        ]
        _check_member_count(len(members))
        _check_declared_sizes(
            [(name, member.file_size) for member, name in members if not member.is_dir()]
        )
        # Validate the complete archive before writing the first file.
        for member, name in members:
            _target(dest, dest_resolved, name)
            if stat.S_ISLNK(member.external_attr >> 16):
                if member.file_size > 4096:  # no path is that long
                    raise ValueError(_tr("err_archive_symlink", name=name))
                links.append((name, archive.read(member).decode("utf-8", errors="surrogateescape")))
        link_names = {name for name, _linkname in links}
        budget = _WriteBudget()
        for member, name in members:
            if name in link_names:
                continue
            target = _target(dest, dest_resolved, name)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as output:
                _copy_member(source, output, budget)
    return links


def extract_archive_safely(archive_path: Path, dest: Path, *, only: tuple[str, ...] = ("",)) -> None:
    """Extract ZIP/TAR into ``dest``; raise ValueError with a translated message.

    ``only`` limits this to files with these (lower-case) endings.  All others
    are ignored, so they do not count towards the limits either.
    """
    archive_path, dest = Path(archive_path), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    try:
        if zipfile.is_zipfile(archive_path):
            links = _extract_zip_safely(archive_path, dest, dest_resolved, only)
        elif tarfile.is_tarfile(archive_path):
            raise ValueError(_tr("err_archive_unsupported"))
        else:
            raise ValueError(_tr("err_archive_unsupported"))
    except (zipfile.BadZipFile, tarfile.TarError, zlib.error, lzma.LZMAError, EOFError) as exc:
        raise ValueError(_tr("err_archive_corrupt")) from exc
    # Files first, links last: archive order cannot make a later file write
    # through an earlier malicious symlink.
    create_links(links, dest)
