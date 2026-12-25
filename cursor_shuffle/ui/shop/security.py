"""Validation and sanitisation rules for the Shop tab.

Everything in this module is deliberately Qt-free and side-effect free: it
takes strings and bytes, returns values, and never raises for hostile input.
That makes the security boundary directly unit-testable (``tests/unit``), which
is the point — the rules below are what stands between an untrusted web page
and the user's filesystem.

Covered here:

* URL / scheme policy for both tabs and for "open in system browser"
* pack-id slug validation for every id coming from JavaScript or the API
* download filename sanitisation (traversal, absolute paths, reserved names)
* magic-byte sniffing so a ``.exe`` renamed ``.cur`` is refused
* archive member-name checks (``..``, absolute, drive letters, reserved names)
"""

from __future__ import annotations

import posixpath
import re
import string
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from . import config

#: Schemes that must never be loaded in a main frame, whatever the page asks.
BLOCKED_SCHEMES = frozenset({
    "http", "file", "javascript", "data", "mailto", "vbscript", "blob", "filesystem",
    "qrc", "ftp", "ws", "wss", "chrome", "chrome-extension", "about",
})

#: The single scheme the Shop tab accepts in its main frame.
ALLOWED_SCHEME = "https"

#: ``about:blank`` is allowed *internally* so Tab 2 can be reset on close.
INTERNAL_BLANK_URL = "about:blank"

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")

#: Windows reserved device names; a file called ``CON`` is not a file there.
WINDOWS_RESERVED_NAMES = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})

_ILLEGAL_FILENAME_CHARS = frozenset('<>:"/\\|?*') | {chr(i) for i in range(32)}
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

#: How long a sanitised file name may be, in characters.
MAX_FILENAME_LENGTH = 120


# ---------------------------------------------------------------------------
# URLs
# ---------------------------------------------------------------------------
def _split(url: str):
    """``urlsplit`` that never raises and rejects control characters."""
    if not isinstance(url, str) or not url:
        return None
    # Control characters (including NUL and newline) enable scheme obfuscation
    # such as "java\nscript:" — refuse before parsing.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return None
    try:
        return urlsplit(url.strip())
    except ValueError:
        return None


def scheme_of(url: object) -> str:
    """Lower-cased scheme of ``url``; ``""`` when there is none."""
    parts = _split(url)
    if parts is None:
        return ""
    return (parts.scheme or "").lower()


def origin_of(url: object) -> str:
    """``scheme://host[:port]`` for ``url``, lower-cased; ``""`` if unusable."""
    parts = _split(url)
    if parts is None or not parts.scheme or not parts.hostname:
        return ""
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    default = 443 if scheme == "https" else 80 if scheme == "http" else None
    if port is None or port == default:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def host_of(url: object) -> str:
    """Lower-cased hostname of ``url``; ``""`` if unusable."""
    parts = _split(url)
    if parts is None or not parts.hostname:
        return ""
    return parts.hostname.lower()


def _has_userinfo(url: str) -> bool:
    """``https://shop.example@evil.example/`` — a classic origin spoof."""
    parts = _split(url)
    if parts is None:
        return False
    try:
        return bool(parts.username or parts.password)
    except ValueError:
        return True


def is_valid_https_url(url: object, *, max_length: int = config.MAX_JS_PARAM_LENGTH) -> bool:
    """True for a well-formed absolute ``https://`` URL with a real host."""
    if not isinstance(url, str) or not url or len(url) > max_length:
        return False
    parts = _split(url)
    if parts is None:
        return False
    if (parts.scheme or "").lower() != ALLOWED_SCHEME:
        return False
    if not parts.hostname:
        return False
    if _has_userinfo(url):
        return False
    return True


def is_dev_http_url(url: object) -> bool:
    """True for ``http://127.0.0.1`` / ``localhost`` **and** dev mode is on.

    Dev mode has to be switched on explicitly (``CURSOR_SHUFFLE_SHOP_DEV=1``);
    without it this is always False, so a shipped build cannot be downgraded
    to plaintext by anything a page sends.
    """
    if not config.dev_mode():
        return False
    if not isinstance(url, str) or len(url) > config.MAX_JS_PARAM_LENGTH:
        return False
    parts = _split(url)
    if parts is None or (parts.scheme or "").lower() != "http":
        return False
    if _has_userinfo(url):
        return False
    host = (parts.hostname or "").lower()
    allowed = {h.strip("[]") for h in config.DEV_HOSTS} | set(config.DEV_HOSTS)
    return host in allowed


def is_shop_origin_url(url: object, shop_origin: str | None = None) -> bool:
    """True when ``url`` stays inside Tab 1's single allowed origin.

    Same scheme, same host, same effective port — no prefix matching, so
    ``https://shop.cursorshuffle.app.evil.example`` and
    ``https://shop.cursorshuffle.app@evil.example`` are both rejected.
    """
    if not isinstance(url, str) or len(url) > config.MAX_JS_PARAM_LENGTH:
        return False
    if is_dev_http_url(url):
        # Local development server; the dev flag was set deliberately.
        return True
    allowed_origin = origin_of(shop_origin if shop_origin is not None else config.shop_origin())
    if not allowed_origin:
        return False
    if not is_valid_https_url(url):
        return False
    return origin_of(url) == allowed_origin


def is_allowed_external_url(url: object) -> bool:
    """True for URLs the app may hand to the system browser."""
    return is_valid_https_url(url)


def is_allowed_tab2_url(url: object) -> bool:
    """True for URLs Tab 2 may load in its main frame.

    ``https://`` only, plus the internal ``about:blank`` used to reset the tab
    when it closes.  ``http``, ``file``, ``data``, ``javascript`` and every
    other scheme are refused.
    """
    if url == INTERNAL_BLANK_URL:
        return True
    if is_dev_http_url(url):
        return True
    return is_valid_https_url(url)


def is_allowed_download_url(url: object, page_url: str | None = None) -> bool:
    """Whether a download may start for ``url``.

    ``https://`` is accepted.  ``blob:`` is accepted **only** when the page
    that created it is itself ``https://`` — that is what the spec requires and
    it keeps ``blob:https://...`` produced by an ``https`` page working while a
    ``blob:`` minted by a local file is refused.
    """
    if not isinstance(url, str) or not url:
        return False
    scheme = scheme_of(url)
    if scheme == "blob":
        if page_url is None or not is_valid_https_url(page_url):
            return False
        # "blob:https://host/uuid" — the embedded origin must be https too.
        inner = url[len("blob:"):]
        return is_valid_https_url(inner) or inner.startswith("https://")
    if is_dev_http_url(url):
        return True
    return is_valid_https_url(url)


def redact_url_for_log(url: object) -> str:
    """A loggable form of ``url``: no query, no fragment, no credentials.

    The spec forbids logging tokens, tickets or URLs containing a query, so
    every log line in the shop package goes through this first.
    """
    parts = _split(url)
    if parts is None or not parts.scheme or not parts.hostname:
        # Nothing loggable came out of it, and echoing the raw string could leak
        # whatever was in it.
        return "<invalid-url>"
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        port = None
    scheme = (parts.scheme or "").lower()
    netloc = host if port in (None, 443, 80) else f"{host}:{port}"
    # Keep the path but never the query/fragment, which is where tokens live.
    return f"{scheme}://{netloc}{parts.path or ''}"


# ---------------------------------------------------------------------------
# Identifiers
# ---------------------------------------------------------------------------
def is_valid_pack_id(pack_id: object) -> bool:
    """``^[a-z0-9]+(?:-[a-z0-9]+)*$``, bounded — the only accepted id shape."""
    if not isinstance(pack_id, str):
        return False
    if not pack_id or len(pack_id) > config.MAX_PACK_ID_LENGTH:
        return False
    return bool(_SLUG_RE.match(pack_id))


def is_valid_download_id(download_id: object) -> bool:
    """Download ids are opaque tokens: printable ASCII, bounded, no separators."""
    if not isinstance(download_id, str):
        return False
    if not download_id or len(download_id) > config.MAX_PACK_ID_LENGTH:
        return False
    if any(ch in download_id for ch in "/\\") or download_id in (".", ".."):
        return False
    return all(ch in string.ascii_letters + string.digits + "-_." for ch in download_id)


# ---------------------------------------------------------------------------
# File names
# ---------------------------------------------------------------------------
def _is_reserved_name(name: str) -> bool:
    stem = name.split(".")[0].strip().lower()
    return stem in WINDOWS_RESERVED_NAMES


def sanitize_filename(raw: object, *, default: str = "download") -> str:
    """A single safe path component derived from ``raw``.

    Strips directories (``..``, ``/``, ``\\``), drive letters, control and
    illegal characters, leading dots and Windows reserved device names, then
    bounds the length.  The result never contains a path separator and is never
    ``.`` or ``..``, so joining it to a directory cannot escape that directory.
    """
    if not isinstance(raw, str):
        return default
    text = unicodedata.normalize("NFC", raw).strip()
    if not text:
        return default
    # Drop any directory part from either separator style.
    text = text.replace("\\", "/")
    text = posixpath.basename(text)
    if _WINDOWS_DRIVE_RE.match(text):
        text = text[2:]
    cleaned = "".join(
        "" if (ch in _ILLEGAL_FILENAME_CHARS or unicodedata.category(ch).startswith("C")) else ch for ch in text
    )
    cleaned = cleaned.strip(" .")
    # A leading dot would make a hidden file; leading dots are also how ".." begins.
    cleaned = cleaned.lstrip(".")
    if not cleaned or cleaned in (".", ".."):
        return default
    if _is_reserved_name(cleaned):
        cleaned = f"_{cleaned}"
    if len(cleaned) > MAX_FILENAME_LENGTH:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and 0 < len(ext) <= 12:
            keep = MAX_FILENAME_LENGTH - len(ext) - 1
            cleaned = f"{stem[:keep].rstrip(' .')}.{ext}"
        else:
            cleaned = cleaned[:MAX_FILENAME_LENGTH]
    cleaned = cleaned.strip(" .")
    return cleaned or default


def safe_staging_path(directory, filename: str):
    """``directory/filename`` guaranteed to stay inside ``directory``.

    Returns ``None`` if it would not.  Callers must treat ``None`` as "refuse".
    """
    from pathlib import Path

    base = Path(directory)
    safe = sanitize_filename(filename)
    candidate = base / safe
    try:
        base_resolved = base.resolve()
        # Resolve only the parent: the leaf does not exist yet, and a symlink
        # planted there must not be followed.
        parent_resolved = candidate.parent.resolve()
    except OSError:
        return None
    if parent_resolved != base_resolved:
        return None
    if candidate.name != safe or "/" in safe or "\\" in safe:
        return None
    return candidate


def suffix_of(filename: object) -> str:
    """Lower-cased extension including the dot, ``""`` when there is none."""
    name = sanitize_filename(filename, default="")
    if not name or "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[1].lower()


def is_allowed_download_suffix(filename: object) -> bool:
    """True when the extension is one the importer is allowed to handle."""
    return suffix_of(filename) in config.ALLOWED_DOWNLOAD_SUFFIXES


#: Archives we simply do not import.  The spec asks us to offer the user the
#: choice of keeping such a file in Downloads rather than deleting it.
UNSUPPORTED_ARCHIVE_SUFFIXES = frozenset({
    ".rar", ".7z", ".tar", ".gz", ".xz", ".bz2", ".iso", ".img",
})

#: Extensions that are programs or scripts: always hostile, never kept.
EXECUTABLE_SUFFIXES = frozenset({
    ".exe", ".dll", ".msi", ".scr", ".com", ".bat", ".cmd", ".ps1", ".sh", ".bash",
    ".jar", ".app", ".dmg", ".deb", ".rpm", ".appimage", ".run", ".bin", ".vbs",
    ".js", ".jse", ".wsf", ".lnk", ".pif", ".reg", ".hta", ".cpl", ".sys", ".so",
})


def is_unsupported_archive_suffix(filename: object) -> bool:
    """True for ``.rar``/``.7z``/… — not imported, but the user may keep it."""
    return suffix_of(filename) in UNSUPPORTED_ARCHIVE_SUFFIXES


def is_executable_suffix(filename: object) -> bool:
    """True when the file *name* claims to be a program or script."""
    return suffix_of(filename) in EXECUTABLE_SUFFIXES


# ---------------------------------------------------------------------------
# Magic bytes — never trust the extension
# ---------------------------------------------------------------------------
#: Extension -> accepted leading-byte signatures.
MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".cur": (b"\x00\x00\x02\x00",),          # CURDIR: reserved=0, type=2
    ".ani": (b"RIFF",),                      # RIFF....ACON
    ".cspack": (b"CSPK", b"PK\x03\x04"),     # csengine container, or a zip
}

#: Extensions that are executable or archives we never import.
DANGEROUS_SUFFIXES = frozenset({
    ".exe", ".dll", ".msi", ".scr", ".com", ".bat", ".cmd", ".ps1", ".sh", ".bash",
    ".jar", ".app", ".dmg", ".deb", ".rpm", ".appimage", ".run", ".bin", ".vbs",
    ".js", ".jse", ".wsf", ".lnk", ".pif", ".reg", ".hta", ".cpl", ".sys", ".so",
    ".rar", ".7z", ".tar", ".gz", ".xz", ".bz2", ".iso", ".img", ".docm", ".xlsm",
})


def sniff_kind(head: object) -> str:
    """Best-effort format of the first bytes, independent of the file name.

    Returns one of ``"zip"``, ``"cur"``, ``"ani"``, ``"cspack"``, ``"exe"``,
    ``"rar"``, ``"7z"`` or ``""`` when nothing is recognised.
    """
    if not isinstance(head, (bytes, bytearray)) or not head:
        return ""
    head = bytes(head[:16])
    if head.startswith((b"MZ", b"ZM")):
        return "exe"
    if head.startswith(b"\x7fELF"):
        return "exe"
    if head.startswith(b"#!"):
        return "exe"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip"
    if head.startswith(b"Rar!"):
        return "rar"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"MSCF") or head.startswith(b"\x00\x00\x02\x00"):
        return "cur"
    if head.startswith(b"RIFF"):
        return "ani"
    if head.startswith(b"CSPK"):
        return "cspack"
    return ""


def magic_matches_suffix(head: object, filename: object) -> bool:
    """True when the file's real content matches what its extension claims.

    This is what refuses ``payload.exe`` renamed to ``cursor.cur``: the bytes
    start with ``MZ``, which is not a CUR signature.
    """
    ext = suffix_of(filename)
    if ext not in MAGIC_SIGNATURES:
        return False
    kind = sniff_kind(head)
    if ext == ".zip":
        return kind == "zip"
    if ext == ".cur":
        return kind == "cur"
    if ext == ".ani":
        return kind == "ani"
    if ext == ".cspack":
        return kind in ("cspack", "zip")
    return False


def looks_executable(head: object) -> bool:
    """True when the bytes are a program, whatever the file is called."""
    return sniff_kind(head) == "exe"


# ---------------------------------------------------------------------------
# Archive members
# ---------------------------------------------------------------------------
def is_unsafe_member_name(name: object) -> bool:
    """True when an archive member name must be refused.

    Covers the four escapes the spec calls out: ``..``, absolute paths,
    symlink-style roots and Windows reserved device names — plus drive letters,
    UNC paths and NTFS alternate data streams, which are absolute on Windows
    but not obviously so on POSIX.
    """
    if not isinstance(name, str) or not name:
        return True
    text = name.replace("\\", "/")
    if any(ord(ch) < 0x20 for ch in text):
        return True
    if text.startswith("/"):
        return True
    if _WINDOWS_DRIVE_RE.match(text):
        return True
    if text.startswith("~"):
        return True
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts:
        return True
    for part in parts:
        if part == "..":
            return True
        if ":" in part:  # NTFS alternate data streams ("file.txt:evil")
            return True
        if _is_reserved_name(part):
            return True
    return False


def safe_member_relpath(name: object):
    """Validated relative path for an archive member, or ``None`` if unsafe."""
    if is_unsafe_member_name(name):
        return None
    text = str(name).replace("\\", "/")
    parts = [p for p in PurePosixPath(text).parts if p not in ("", ".", "/")]
    if not parts:
        return None
    cleaned = [sanitize_filename(p, default="") for p in parts]
    if any(not p for p in cleaned):
        return None
    return PurePosixPath(*cleaned)


def is_within_directory(base, candidate) -> bool:
    """True when ``candidate`` resolves to somewhere inside ``base``."""
    from pathlib import Path

    base_path = Path(base)
    candidate_path = Path(candidate)
    try:
        base_resolved = base_path.resolve()
        # Resolve the parent, not the leaf, so a symlink at the leaf is not
        # followed — that is exactly what we are defending against.
        target = candidate_path.parent.resolve() / candidate_path.name
    except OSError:
        return False
    return target == base_resolved or base_resolved in target.parents


def strip_scheme(text: str) -> str:
    """Remove anything that looks like a URL scheme from a user-visible label."""
    return _SCHEME_RE.sub("", text or "")


__all__ = [
    "ALLOWED_SCHEME",
    "BLOCKED_SCHEMES",
    "DANGEROUS_SUFFIXES",
    "INTERNAL_BLANK_URL",
    "MAGIC_SIGNATURES",
    "MAX_FILENAME_LENGTH",
    "WINDOWS_RESERVED_NAMES",
    "host_of",
    "EXECUTABLE_SUFFIXES",
    "UNSUPPORTED_ARCHIVE_SUFFIXES",
    "is_allowed_download_suffix",
    "is_executable_suffix",
    "is_unsupported_archive_suffix",
    "is_allowed_download_url",
    "is_allowed_external_url",
    "is_allowed_tab2_url",
    "is_dev_http_url",
    "is_shop_origin_url",
    "is_unsafe_member_name",
    "is_valid_download_id",
    "is_valid_https_url",
    "is_valid_pack_id",
    "is_within_directory",
    "looks_executable",
    "magic_matches_suffix",
    "origin_of",
    "redact_url_for_log",
    "safe_member_relpath",
    "safe_staging_path",
    "sanitize_filename",
    "scheme_of",
    "sniff_kind",
    "strip_scheme",
    "suffix_of",
]
