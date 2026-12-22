"""Archive extraction/export with traversal and link-escape protection."""

from __future__ import annotations

import lzma
import os
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from .i18n import tr

# Refuse archives that would exhaust the disk before the user sees a result.
# These are deliberately generous for real cursor packs (the largest published
# packs are a few hundred files and a few dozen MB) while stopping ZIP/TAR
# bombs, which rely on a tiny download expanding into gigabytes.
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
            tr(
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
            raise ValueError(tr("err_archive_bad_entry", name=name))
        if size > MAX_ARCHIVE_ENTRY_BYTES:
            raise ValueError(tr("err_archive_entry_too_large", name=name, limit=limit))
        total += size
        if total > MAX_ARCHIVE_TOTAL_BYTES:
            raise ValueError(
                tr("err_archive_expands_too_large", limit=_format_limit(MAX_ARCHIVE_TOTAL_BYTES))
            )


class _WriteBudget:
    """Track bytes written so a lying size header cannot fill the disk."""

    def __init__(self, limit: int = MAX_ARCHIVE_TOTAL_BYTES) -> None:
        self._remaining = limit

    def consume(self, amount: int) -> None:
        self._remaining -= amount
        if self._remaining < 0:
            raise ValueError(
                tr("err_archive_expands_too_large", limit=_format_limit(MAX_ARCHIVE_TOTAL_BYTES))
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
        raise ValueError(tr("err_archive_traversal", name=name))
    return path


def _target(dest: Path, dest_resolved: Path, name: str) -> Path:
    path = _member_path(name)
    target = dest.joinpath(*path.parts)
    # Resolve existing parents so a pre-existing symlink cannot redirect a write.
    parent = target.parent.resolve()
    if not parent.is_relative_to(dest_resolved) or target.is_symlink():
        raise ValueError(tr("err_archive_traversal", name=name))
    return target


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


def extract_themes_safely(archive_path: Path, dest: Path) -> list[Path]:
    """Extract ZIP/TAR into ``dest`` and return the cursor theme directories.

    Raises ValueError with a translated message, also when there is no theme.
    """
    archive_path, dest = Path(archive_path), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    try:
        if zipfile.is_zipfile(archive_path):
            found = _extract_zip_safely(archive_path, dest, dest_resolved)
        elif tarfile.is_tarfile(archive_path):
            found = _extract_tar_safely(archive_path, dest, dest_resolved)
        else:
            raise ValueError(tr("err_archive_unsupported"))
    except (zipfile.BadZipFile, tarfile.TarError, zlib.error, lzma.LZMAError, EOFError) as exc:
        raise ValueError(tr("err_archive_corrupt")) from exc
    # The library only lists folders that have cursors/, so installing anything
    # else would report an import that never shows up.
    themes = [path for path in found if (path / "cursors").is_dir()]
    if not themes:
        raise ValueError(tr("err_no_xcursor_theme"))
    return themes


def _extract_zip_safely(archive_path: Path, dest: Path, dest_resolved: Path) -> list[Path]:
    extracted: set[Path] = set()
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        _check_member_count(len(members))
        # Validate the complete archive before writing the first file.
        for member in members:
            _target(dest, dest_resolved, member.filename)
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(tr("err_archive_symlink", name=member.filename))
        _check_declared_sizes(
            [(member.filename, member.file_size) for member in members if not member.is_dir()]
        )
        budget = _WriteBudget()
        for member in members:
            target = _target(dest, dest_resolved, member.filename)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as output:
                _copy_member(source, output, budget)
            if target.name == "index.theme":
                extracted.add(target.parent)
    return sorted(extracted)


def _extract_tar_safely(archive_path: Path, dest: Path, dest_resolved: Path) -> list[Path]:
    links: list[tuple[str, str]] = []
    with tarfile.open(archive_path, "r:*") as archive:
        members = archive.getmembers()
        _check_member_count(len(members))
        _check_declared_sizes(
            [(member.name, member.size) for member in members if member.isfile()]
        )
        # Validate every member and every link before extraction.  This path is
        # deliberately manual on all Python versions; behaviour must not change
        # when tarfile.data_filter is unavailable or mocked out.
        for member in members:
            target = _target(dest, dest_resolved, member.name)
            if member.isdev():
                raise ValueError(tr("err_archive_device"))
            if not (member.isfile() or member.isdir() or member.issym()):
                raise ValueError(tr("err_archive_bad_entry", name=member.name))
            if member.issym():
                link = PurePosixPath(member.linkname.replace("\\", "/"))
                if link.is_absolute() or re.match(r"^[A-Za-z]:", member.linkname):
                    raise ValueError(tr("err_archive_symlink", name=member.name))
                combined = PurePosixPath(member.name).parent / link
                if ".." in combined.parts:
                    # Normalise lexically without allowing escape above root.
                    parts: list[str] = []
                    for part in combined.parts:
                        if part == "..":
                            if not parts:
                                raise ValueError(tr("err_archive_symlink", name=member.name))
                            parts.pop()
                        elif part not in ("", "."):
                            parts.append(part)
                    combined = PurePosixPath(*parts)
                resolved_target = dest.joinpath(*combined.parts).resolve()
                if not resolved_target.is_relative_to(dest_resolved):
                    raise ValueError(tr("err_archive_symlink", name=member.name))
                links.append((member.name, member.linkname))

        # Files first, links last: archive order cannot make a later file write
        # through an earlier malicious symlink.
        budget = _WriteBudget()
        for member in members:
            if not (member.isfile() or member.isdir()):
                continue
            target = _target(dest, dest_resolved, member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(tr("err_archive_bad_entry", name=member.name))
            with source, target.open("wb") as output:
                _copy_member(source, output, budget)
        created: list[tuple[Path, str]] = []
        try:
            for name, linkname in links:
                # Checked again here: an earlier link may now be this one's parent.
                target = _target(dest, dest_resolved, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise ValueError(tr("err_archive_bad_entry", name=target.name))
                os.symlink(linkname, target)
                created.append((target, name))
            # Links can change where other links lead, so the lexical check above
            # is not enough: resolve each one for real once all of them exist.
            for target, name in created:
                if _is_link_loop(target.absolute()) or not target.resolve().is_relative_to(dest_resolved):
                    raise ValueError(tr("err_archive_symlink", name=name))
        except BaseException:
            # Newest first, so no path is removed through a link already gone.
            for target, _name in reversed(created):
                target.unlink(missing_ok=True)
            raise

    return sorted(path.parent for path in dest.rglob("index.theme") if path.is_file())


def check_theme_link(link: Path, root: Path, name: str) -> None:
    """Raise unless ``link`` leads to something inside the resolved ``root``."""
    if not link.exists():
        raise ValueError(tr("err_symlink_broken", name=name, target=os.readlink(link)))
    if not link.resolve().is_relative_to(root):
        raise ValueError(tr("err_symlink_escape", name=name, target=os.readlink(link)))


def export_theme_zip(theme_dir: Path, output_path: Path) -> None:
    """Export regular files, rejecting every external/broken symlink."""
    theme_dir, output_path = Path(theme_dir), Path(output_path)
    if theme_dir.is_symlink():
        raise ValueError(tr("err_export_theme_symlink"))
    if not theme_dir.is_dir():
        raise ValueError(tr("import_source_missing", path=theme_dir))
    theme_resolved = theme_dir.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".cursor-export-", dir=output_path.parent)) / "theme.zip"
    try:
        # Validate all links before creating the final archive.
        for path in theme_dir.rglob("*"):
            if path.is_symlink():
                check_theme_link(path, theme_resolved, path.name)
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(theme_dir.rglob("*")):
                if path.is_symlink():
                    # Materialise validated internal links so exported themes
                    # remain complete on Windows and in ZIP-only workflows.
                    target = path.resolve(strict=True)
                    if not target.is_relative_to(theme_resolved) or not target.is_file():
                        raise ValueError(tr("err_export_contains_symlink", name=path.name))
                    archive.write(target, path.relative_to(theme_dir.parent).as_posix())
                elif path.is_file():
                    archive.write(path, path.relative_to(theme_dir.parent).as_posix())
        os.replace(temporary, output_path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(temporary.parent, ignore_errors=True)


def validate_internal_symlinks(theme_dir: Path) -> None:
    """Ensure every symlink inside theme_dir resolves strictly inside theme_dir."""
    if theme_dir.is_symlink():
        raise ValueError(tr("err_theme_dir_symlink"))
    root_resolved = theme_dir.resolve()
    for dirpath, dirnames, filenames in os.walk(theme_dir, followlinks=False):
        base = Path(dirpath)
        for name in [*dirnames, *filenames]:
            entry = base / name
            if entry.is_symlink():
                raw_target = os.readlink(entry)
                target_path = Path(raw_target)
                if target_path.is_absolute():
                    raise ValueError(tr("err_symlink_absolute", name=entry.name, target=raw_target))
                resolved_target = (entry.parent / target_path).resolve()
                if not resolved_target.is_relative_to(root_resolved):
                    raise ValueError(tr("err_symlink_escape", name=entry.name, target=raw_target))
