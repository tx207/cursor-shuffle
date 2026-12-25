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

import ipaddress
import posixpath
import re
import string
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, unquote, urlsplit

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


# ---------------------------------------------------------------------------
# Centralised navigation validation (default-deny)
#
# ``validate_navigation_url`` is THE check every main-frame load goes through:
# the initial click, a server redirect (301/302/307 — the engine re-runs
# ``acceptNavigationRequest`` per hop) and a JS navigation alike.  It rejects
# every scheme except ``https`` (plus the explicit dev-mode localhost escape),
# any userinfo spoof, raw IP literals however encoded, localhost / private /
# link-local hosts, link shorteners, ad domains, non-standard ports,
# confusable Unicode (homograph) hosts, and every host that is not on the
# allowlist in ``config.DOWNLOAD_HOST_ALLOWLIST`` (exact host or a true subdomain,
# matched on a dot boundary — ``trusted.example.evil.example`` never matches
# ``trusted.example``).
# ---------------------------------------------------------------------------

#: Stable refusal reasons returned by the validators below.  ``pages`` reuses
#: the same strings for its ``NavigationDecision.reason`` and the UI maps them
#: to localised explanations.
URL_REASON_OK = "ok"
URL_REASON_BAD_URL = "bad_url"
URL_REASON_BLOCKED_SCHEME = "blocked_scheme"
URL_REASON_USERINFO = "userinfo_present"
URL_REASON_PRIVATE_HOST = "private_or_ip_host"
URL_REASON_SHORTENER = "shortener_domain"
URL_REASON_HOMOGRAPH = "homograph_domain"
URL_REASON_DOMAIN_NOT_ALLOWED = "domain_not_allowed"
URL_REASON_BLOCKED_PORT = "blocked_port"
URL_REASON_AD_DOMAIN = "ad_domain"
#: Outside the download tab's scope (not its initial host, not its CDN).
URL_REASON_OUTSIDE_CONTEXT = "outside_download_context"
#: Host is in scope but the path is not (``DOWNLOAD_PATH_RULES``).
URL_REASON_PATH_NOT_ALLOWED = "path_not_allowed"
#: A ``?url=``/``?redirect=``-style parameter points off the allowlist.
URL_REASON_OPEN_REDIRECT = "open_redirect"
#: Brand stuffed into a look-alike host (``github.com.download-free.xyz``).
URL_REASON_BRAND_IMPERSONATION = "brand_impersonation"
#: One-edit misspelling of a trusted brand domain (``githuub.com``).
URL_REASON_TYPOSQUAT = "typosquat_domain"
#: Host is in the locally installed threat-domain snapshot.
URL_REASON_THREAT_DOMAIN = "threat_domain"
#: Tracking beacon (``Ping`` resource type) — always refused.
URL_REASON_PING_BLOCKED = "ping_blocked"
#: Third-party sub-frame whose host is not on any allowlist.
URL_REASON_SUBFRAME_DOMAIN = "subframe_domain_not_allowed"


@dataclass(frozen=True)
class UrlVerdict:
    """The verdict for one URL: allowed or not, why, and its real host."""

    allowed: bool
    reason: str
    host: str = ""
    url: str = ""


def normalize_host(host: object) -> str:
    """Canonical host form for comparison and display.

    Lower-cased, brackets and any trailing dot removed, and IDNA ``xn--``
    labels decoded to Unicode so a punycode look-alike cannot slip past a
    comparison written against the Unicode (or ASCII) spelling.
    """
    if not isinstance(host, str):
        return ""
    text = host.strip().lower()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    text = text.rstrip(".")
    if not text:
        return ""
    labels: list[str] = []
    for label in text.split("."):
        if label.startswith("xn--"):
            try:
                label = label.encode("ascii").decode("idna")
            except (UnicodeError, ValueError):
                pass  # keep the ASCII label; it simply will not match an allowlist entry
        labels.append(label)
    return ".".join(labels)


def punycode_host(host: object) -> str:
    """The ASCII (A-label) spelling of :func:`normalize_host`'s result."""
    normalized = normalize_host(host)
    if not normalized:
        return ""
    labels: list[str] = []
    for label in normalized.split("."):
        try:
            labels.append(label.encode("idna").decode("ascii"))
        except (UnicodeError, ValueError):
            labels.append(label)
    return ".".join(labels)


_NUMERIC_PART_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)$")


def _parse_numeric_part(part: str) -> int | None:
    """One inet_aton-style component: decimal, ``0x`` hex or leading-``0`` octal."""
    try:
        if part.startswith("0x"):
            return int(part, 16)
        if len(part) > 1 and part.startswith("0"):
            return int(part, 8)  # raises on 8/9 — exactly what we want refused
        return int(part, 10)
    except ValueError:
        return None


def parse_ip_literal(host: object):
    """The IP address ``host`` literally is, or ``None`` when it is a name.

    Handles the encodings browsers accept but ``ipaddress`` alone does not:
    a single 32-bit integer (``2130706433``), hex (``0x7f000001``), octal
    (``0177.0.0.1``) and short forms (``127.1``) — Chromium resolves all of
    those to an IP, so the validator must recognise them too.
    """
    if not isinstance(host, str):
        return None
    text = host.strip().lower()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    text = text.split("%", 1)[0]  # drop an IPv6 zone id ("fe80::1%25eth0")
    if not text:
        return None
    if ":" in text:
        try:
            return ipaddress.IPv6Address(text)
        except ValueError:
            return None
    try:
        return ipaddress.IPv4Address(text)
    except ValueError:
        pass
    parts = text.split(".")
    if not (1 <= len(parts) <= 4) or any(not _NUMERIC_PART_RE.match(p) for p in parts):
        return None
    values: list[int] = []
    for part in parts:
        value = _parse_numeric_part(part)
        if value is None:
            return None
        values.append(value)
    if any(v > 255 for v in values[:-1]):
        return None
    if values[-1] >= 256 ** (5 - len(values)):
        return None
    packed = values[-1]
    for index, value in enumerate(values[:-1]):
        packed |= value << (8 * (3 - index))
    return ipaddress.IPv4Address(packed)


def is_ip_literal_or_private_host(host: object) -> bool:
    """True for raw IP literals (any encoding), ``localhost`` and private IPs.

    *Every* IP literal is refused for navigation — public ones too — because
    an allowlisted shop is addressed by name, and a bare IP is how SSRF /
    LAN probes arrive.  ``::ffff:127.0.0.1`` style IPv4-mapped IPv6 forms are
    unwrapped and judged by the embedded address.  (A *name* that merely
    resolves to a private address cannot be seen without DNS; that residual
    DNS-rebinding risk is documented in ``docs/shop.md``.)
    """
    if not isinstance(host, str) or not host.strip():
        return False
    address = parse_ip_literal(host)
    if address is not None:
        # Any IP literal — including an IPv4-mapped IPv6 spelling such as
        # ``::ffff:127.0.0.1`` — is refused outright.
        return True
    normalized = normalize_host(host)
    return normalized == "localhost" or normalized.endswith(".localhost")


def _host_matches_domain(normalized: str, puny: str, domain: str) -> bool:
    """Exact host or a true subdomain of ``domain`` (dot-boundary match)."""
    if not normalized or not domain:
        return False
    domain_normalized = normalize_host(domain)
    if normalized == domain_normalized or normalized.endswith("." + domain_normalized):
        return True
    domain_puny = punycode_host(domain)
    return puny == domain_puny or puny.endswith("." + domain_puny)


def _suffix_match(normalized: str, puny: str, pool) -> bool:
    """True when ``host`` is in ``pool`` or a subdomain of a pool entry.

    Implemented as a suffix walk over the host's labels: the host's own
    suffixes (``a.b.example.com``, ``b.example.com``, ``example.com``,
    ``com``) are looked up in a pre-normalised set — O(number of labels),
    exact on dot boundaries, so ``notexample.com`` never matches
    ``example.com`` and ``example.com.evil.example`` never matches either
    (its suffixes are ``evil.example`` / ``example``, not ``example.com``).
    Both the Unicode and the punycode spellings are checked.
    """
    if not normalized:
        return False
    wanted = {normalize_host(str(d)) for d in pool if str(d)}
    wanted_puny = {punycode_host(d) for d in wanted if d}
    for text in (normalized, puny):
        if not text:
            continue
        labels = text.split(".")
        haystack = wanted if text is normalized else wanted_puny
        for index in range(len(labels)):
            if ".".join(labels[index:]) in haystack:
                return True
    return False


def is_allowed_host(host: object, allowed_domains=None) -> bool:
    """True when ``host`` is an allowlisted host or a subdomain of one."""
    normalized = normalize_host(host)
    if not normalized:
        return False
    domains = config.DOWNLOAD_HOST_ALLOWLIST if allowed_domains is None else allowed_domains
    return _suffix_match(normalized, punycode_host(normalized), domains)


def is_url_shortener_host(host: object, *, domains=None) -> bool:
    """True for link-shortener hosts (``bit.ly`` and friends)."""
    normalized = normalize_host(host)
    if not normalized:
        return False
    pool = config.URL_SHORTENER_DOMAINS if domains is None else domains
    return _suffix_match(normalized, punycode_host(normalized), pool)


def is_ad_domain_host(host: object, *, domains=None) -> bool:
    """True for advertising / tracker / popunder hosts (dot-boundary match)."""
    normalized = normalize_host(host)
    if not normalized:
        return False
    pool = config.BLOCKED_AD_DOMAINS if domains is None else domains
    return _suffix_match(normalized, punycode_host(normalized), pool)


# ---------------------------------------------------------------------------
# Brand impersonation / typosquatting
# ---------------------------------------------------------------------------
def _within_one_edit(a: str, b: str) -> bool:
    """True when ``a`` and ``b`` differ by at most one edit.

    One edit = one substitution, one insertion/deletion, or one adjacent
    transposition (``githbu`` for ``github``).  Bounded and allocation-light
    enough to run per navigation against a handful of brand domains.
    """
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = [i for i in range(la) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2:
            i, j = diffs
            return j == i + 1 and a[i] == b[j] and a[j] == b[i]
        return False
    # Lengths differ by one: a single insertion/deletion.
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = 0
    while i < la and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def brand_impersonation_reason(host: object) -> str:
    """``""`` or a refusal reason when ``host`` fakes a trusted brand.

    * Brand-stuffing: the brand's labels appear contiguously inside the host
      but the host is not the brand nor a subdomain of it
      (``github.com.download-free.xyz``, ``secure.paypal.com.evil.example``).
    * Brand-in-label: a label merely *contains* the brand name
      (``notgithub.com``, ``github-downloads.xyz``).
    * Typosquatting: the registrable-looking tail (last two labels, or the
      second-level label with the brand's TLD) is within one edit of the
      brand (``githuub.com``, ``microsft.com``).

    True brand hosts and their true subdomains return ``""`` — this check is
    only consulted for hosts that are *not* on an allowlist.
    """
    normalized = normalize_host(host)
    if not normalized or "." not in normalized:
        return ""
    labels = normalized.split(".")
    for brand in config.TRUSTED_BRAND_DOMAINS:
        brand_norm = normalize_host(brand)
        brand_labels = brand_norm.split(".")
        if len(brand_labels) != 2:
            continue
        if labels[-2:] == brand_labels:
            continue  # the brand itself or a true subdomain of it
        width = len(brand_labels)
        if any(labels[i:i + width] == brand_labels for i in range(len(labels) - width + 1)):
            return URL_REASON_BRAND_IMPERSONATION
        known = brand_labels[0]
        if any(known != label and known in label for label in labels):
            return URL_REASON_BRAND_IMPERSONATION
        if len(labels) >= 2:
            candidate = ".".join(labels[-2:])
            if _within_one_edit(candidate, brand_norm):
                return URL_REASON_TYPOSQUAT
            if labels[-1] == brand_labels[1] and _within_one_edit(labels[-2], known):
                return URL_REASON_TYPOSQUAT
    return ""


# ---------------------------------------------------------------------------
# Local threat-domain snapshot (offline; never fetched)
# ---------------------------------------------------------------------------
#: Domains installed via :func:`set_threat_snapshot` / the config file path.
_THREAT_SNAPSHOT: frozenset[str] = frozenset()


def parse_threat_snapshot(text: object) -> frozenset[str]:
    """Parse snapshot text (URLHaus/Hagezi-style lines) into a domain set.

    One entry per line; blank lines and ``#`` comments are skipped.  An entry
    may be a bare domain (``evil.example``), a host/path (``evil.example/x``)
    or a full URL (``https://evil.example/x?y=1``) — only the normalised host
    is kept.
    """
    found: set[str] = set()
    if not isinstance(text, str):
        return frozenset()
    for line in text.splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        token = entry.split()[0].strip(",;\"'()[]")
        if not token:
            continue
        host = host_of(token) if "://" in token else token.split("/", 1)[0]
        host = normalize_host(host)
        if host and ("." in host or parse_ip_literal(host) is not None):
            found.add(host)
    return frozenset(found)


def set_threat_snapshot(domains) -> int:
    """Install (replace) the threat-domain snapshot; returns the entry count.

    Accepts an iterable of domains/URLs or one big text blob.  This is the
    hook for shipping/updating a local snapshot file — the app never fetches
    one over the network.
    """
    global _THREAT_SNAPSHOT
    if isinstance(domains, str):
        parsed = parse_threat_snapshot(domains)
    else:
        parsed = frozenset(
            normalized
            for normalized in (normalize_host(host_of(d) if "://" in str(d) else str(d).split("/", 1)[0]) for d in (domains or ()))
            if normalized
        )
    _THREAT_SNAPSHOT = parsed
    return len(parsed)


def threat_snapshot_count() -> int:
    return len(_THREAT_SNAPSHOT)


def load_threat_snapshot_file(path: object) -> int:
    """Load a snapshot from a local text file; 0 when unavailable.  Never raises."""
    try:
        from pathlib import Path

        candidate = Path(str(path)) if path else None
        if candidate is None or not candidate.is_file():
            return 0
        return set_threat_snapshot(candidate.read_text(encoding="utf-8", errors="replace"))
    except Exception:  # pragma: no cover - a missing/bad snapshot must not crash the shop
        return 0


def is_threat_domain_host(host: object) -> bool:
    """True when ``host`` (or a parent of it) is in the threat snapshot."""
    if not _THREAT_SNAPSHOT:
        return False
    normalized = normalize_host(host)
    return _suffix_match(normalized, punycode_host(normalized), _THREAT_SNAPSHOT)


def _verdict_host(parts) -> str:
    try:
        return normalize_host(parts.hostname or "")
    except Exception:  # pragma: no cover - defensive
        return ""


def _precheck(url: object) -> UrlVerdict | None:
    """Scheme/host-shape checks shared by every main-frame validator.

    Returns a refusal verdict, an *allowed* verdict for the dev-mode escape,
    or ``None`` when the URL is a well-formed ``https://`` URL whose host
    still needs an allowlist/context decision from the caller.
    """
    text = url if isinstance(url, str) else ""
    if not isinstance(url, str) or not url or len(url) > config.MAX_JS_PARAM_LENGTH:
        return UrlVerdict(False, URL_REASON_BAD_URL, "", text)
    parts = _split(url)
    if parts is None:
        return UrlVerdict(False, URL_REASON_BAD_URL, "", text)
    if is_dev_http_url(url):
        return UrlVerdict(True, URL_REASON_OK, _verdict_host(parts), text)
    scheme = (parts.scheme or "").lower()
    host = _verdict_host(parts)
    if scheme != ALLOWED_SCHEME:
        return UrlVerdict(False, URL_REASON_BLOCKED_SCHEME, host, text)
    if _has_userinfo(url):
        return UrlVerdict(False, URL_REASON_USERINFO, host, text)
    if not parts.hostname:
        return UrlVerdict(False, URL_REASON_BAD_URL, host, text)
    try:
        port = parts.port
    except ValueError:
        return UrlVerdict(False, URL_REASON_BAD_URL, host, text)
    if port not in (None, 443):
        return UrlVerdict(False, URL_REASON_BLOCKED_PORT, host, text)
    if is_ip_literal_or_private_host(parts.hostname):
        return UrlVerdict(False, URL_REASON_PRIVATE_HOST, host, text)
    if is_url_shortener_host(host):
        return UrlVerdict(False, URL_REASON_SHORTENER, host, text)
    if is_ad_domain_host(host):
        return UrlVerdict(False, URL_REASON_AD_DOMAIN, host, text)
    if is_threat_domain_host(host):
        return UrlVerdict(False, URL_REASON_THREAT_DOMAIN, host, text)
    return None


def validate_navigation_url(
    url: object,
    *,
    allowed_domains=None,
    allow_internal_blank: bool = False,
) -> UrlVerdict:
    """Default-deny validation for a main-frame navigation target.

    Only ``https://`` on an allowlisted host (or a true subdomain) passes, on
    the default port, with no userinfo.  The dev-mode ``http://127.0.0.1``
    escape requires the explicit ``CURSOR_SHUFFLE_SHOP_DEV=1`` flag, exactly
    like :func:`is_dev_http_url`.  On top of the allowlist, brand look-alikes
    and typosquats of trusted domains, hosts from the local threat snapshot,
    and open-redirect query parameters pointing off the allowlist are refused
    with their own reasons.
    """
    text = url if isinstance(url, str) else ""
    if allow_internal_blank and text == INTERNAL_BLANK_URL:
        return UrlVerdict(True, URL_REASON_OK, "", text)
    refusal = _precheck(url)
    if refusal is not None:
        return refusal
    host = _verdict_host(_split(url))
    if is_allowed_host(host, allowed_domains):
        if find_open_redirect_target(text, allowed_domains=allowed_domains):
            return UrlVerdict(False, URL_REASON_OPEN_REDIRECT, host, text)
        return UrlVerdict(True, URL_REASON_OK, host, text)
    brand_reason = brand_impersonation_reason(host)
    if brand_reason:
        return UrlVerdict(False, brand_reason, host, text)
    if any(ord(ch) > 127 for ch in host):
        # A confusable Unicode host that is not on the allowlist to the letter.
        return UrlVerdict(False, URL_REASON_HOMOGRAPH, host, text)
    return UrlVerdict(False, URL_REASON_DOMAIN_NOT_ALLOWED, host, text)


# ---------------------------------------------------------------------------
# Open-redirect query parameters
# ---------------------------------------------------------------------------
_REDIRECT_TARGET_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\\-]*):")


def _open_redirect_target_blocked(
    target: str,
    *,
    allowed_domains=None,
    extra_allowed=(),
) -> bool:
    """True when an absolute redirect ``target`` points somewhere forbidden."""
    text = target.strip()
    if text.startswith("//"):
        text = "https:" + text
    if scheme_of(text) != ALLOWED_SCHEME:
        return True  # http:, javascript:, data:, file:, … or scheme-relative junk
    host = normalize_host(host_of(text))
    if not host:
        return True
    if _has_userinfo(text):
        return True
    if is_ip_literal_or_private_host(host):
        return True
    if is_url_shortener_host(host) or is_ad_domain_host(host) or is_threat_domain_host(host):
        return True
    pools = [
        config.DOWNLOAD_HOST_ALLOWLIST if allowed_domains is None else tuple(allowed_domains),
        config.SHOP_ORIGIN_DOMAINS,
        tuple(extra_allowed or ()),
    ]
    return not any(is_allowed_host(host, pool) for pool in pools if pool)


def find_open_redirect_target(
    url: object,
    *,
    allowed_domains=None,
    extra_allowed=(),
    keys=None,
) -> str:
    """The first dangerous open-redirect target inside ``url``'s query, or ``""``.

    Looks at the usual redirect parameter names (``url``, ``redirect``,
    ``goto``, ``next``, …), URL-decodes the value (twice, to catch
    double-encoding), and reports it when it is an absolute URL to a
    forbidden scheme, a raw/private IP, a shortener/ad/threat host, or any
    host outside the allowlists.  Relative targets (``/packs/x``) are fine.
    """
    parts = _split(url)
    if parts is None or not parts.query:
        return ""
    wanted = {k.lower() for k in (config.OPEN_REDIRECT_QUERY_KEYS if keys is None else keys)}
    try:
        pairs = parse_qsl(parts.query, keep_blank_values=False)
    except ValueError:  # pragma: no cover - defensive
        return ""
    for key, value in pairs:
        if key.lower() not in wanted:
            continue
        decoded = value
        for _ in range(2):
            newer = unquote(decoded)
            if newer == decoded:
                break
            decoded = newer
        target = decoded.strip()
        if not target or target.startswith(("/", "#", "?", ".")):
            # Scheme-relative "//host" is absolute; "/path", "?q", "#f" are not.
            if not target.startswith("//"):
                continue
        elif not _REDIRECT_TARGET_SCHEME_RE.match(target):
            continue  # a bare word/path, not an absolute URL
        if _open_redirect_target_blocked(target, allowed_domains=allowed_domains, extra_allowed=extra_allowed):
            return target
    return ""


# ---------------------------------------------------------------------------
# Download-context validation (Layer 1)
# ---------------------------------------------------------------------------
def _path_rules_for(host: str, rules) -> tuple[str, ...] | None:
    """The configured path prefixes for ``host`` (exact, else nearest parent)."""
    if not rules:
        return None
    normalized_rules = {normalize_host(str(k)): tuple(v or ()) for k, v in dict(rules).items()}
    labels = host.split(".") if host else []
    for index in range(len(labels)):
        suffix = ".".join(labels[index:])
        if suffix in normalized_rules:
            return normalized_rules[suffix] or None
    return None


def validate_download_context_url(
    url: object,
    *,
    initial_host: str = "",
    download_hosts=None,
    path_rules=None,
    cdn_hosts=None,
    shop_domains=None,
) -> UrlVerdict:
    """Default-deny validation *inside* one download tab (context-scoped).

    The tab was opened to ``initial_host`` (normalised, punycode).  From
    there it may only stay within:

    1. the **shop origin domains** (the policy routes those to the pinned
       tab unless the download tab itself is scoped to the shop host),
    2. ``initial_host`` itself (exact host or a true subdomain — ``www.``
       variants and same-operator subdomains stay in scope), subject to
       ``DOWNLOAD_PATH_RULES`` when the host has an entry, or
    3. ``DOWNLOAD_CDN_ALLOWLIST`` hosts (direct file servers).

    Anything else — a banner-driven jump to a social network, an ad network,
    a survey wall — is refused with :data:`URL_REASON_OUTSIDE_CONTEXT`, and a
    right-host/wrong-path navigation with :data:`URL_REASON_PATH_NOT_ALLOWED`.
    All the generic checks (scheme, userinfo, port, IP-literal/private,
    shortener, ad, threat snapshot) run first, exactly as in
    :func:`validate_navigation_url`.
    """
    text = url if isinstance(url, str) else ""
    if text == INTERNAL_BLANK_URL:
        return UrlVerdict(True, URL_REASON_OK, "", text)
    refusal = _precheck(url)
    if refusal is not None:
        return refusal
    parts = _split(url)
    host = _verdict_host(parts)
    path = parts.path or "/" if parts is not None else "/"
    rules = config.DOWNLOAD_PATH_RULES if path_rules is None else path_rules
    cdn_pool = config.DOWNLOAD_CDN_ALLOWLIST if cdn_hosts is None else tuple(cdn_hosts)
    initial = punycode_host(normalize_host(initial_host)) if initial_host else ""

    # An open-redirect parameter pointing off-scope is refused up front, even
    # when the URL carrying it is itself in scope — that is exactly the
    # ``trusted.example/out?url=https://evil.example`` shape.
    if find_open_redirect_target(
        text, allowed_domains=download_hosts, extra_allowed=(initial_host, *cdn_pool)
    ):
        return UrlVerdict(False, URL_REASON_OPEN_REDIRECT, host, text)

    def _path_ok(candidate: str) -> bool:
        prefixes = _path_rules_for(candidate, rules)
        return prefixes is None or any(path.startswith(prefix) for prefix in prefixes)

    shop_pool = config.SHOP_ORIGIN_DOMAINS if shop_domains is None else tuple(shop_domains)
    # Exact shop host only here: a sibling subdomain is a *different* scope
    # (it must match initial_host or the CDN list like everything else).
    if host in {normalize_host(str(d)) for d in shop_pool}:
        if _path_ok(host):
            return UrlVerdict(True, URL_REASON_OK, host, text)
        return UrlVerdict(False, URL_REASON_PATH_NOT_ALLOWED, host, text)

    if initial and (punycode_host(host) == initial or punycode_host(host).endswith("." + initial)):
        if _path_ok(host):
            return UrlVerdict(True, URL_REASON_OK, host, text)
        return UrlVerdict(False, URL_REASON_PATH_NOT_ALLOWED, host, text)

    if cdn_pool and is_allowed_host(host, cdn_pool):
        if _path_ok(host):
            return UrlVerdict(True, URL_REASON_OK, host, text)
        return UrlVerdict(False, URL_REASON_PATH_NOT_ALLOWED, host, text)

    brand_reason = brand_impersonation_reason(host)
    if brand_reason:
        return UrlVerdict(False, brand_reason, host, text)
    if any(ord(ch) > 127 for ch in host):
        return UrlVerdict(False, URL_REASON_HOMOGRAPH, host, text)
    return UrlVerdict(False, URL_REASON_OUTSIDE_CONTEXT, host, text)


# ---------------------------------------------------------------------------
# Request-interceptor policy (Layer 2; pure core of profiles.build_interceptor)
# ---------------------------------------------------------------------------
def _resource_kind(resource_type: object) -> str:
    """Normalise a Qt ``ResourceType`` (enum or name) to a short lower-case kind."""
    name = str(getattr(resource_type, "name", resource_type) or "").lower()
    name = name.removeprefix("resourcetype")
    if "subframe" in name:
        return "subframe"
    if "mainframe" in name:
        return "mainframe"
    if "font" in name:
        return "font"
    if name in ("ping",) or name.endswith("ping"):
        return "ping"
    return name


def evaluate_request_filter(
    url: object,
    resource_type: object = "",
    first_party_url: str = "",
    *,
    cdn_hosts=None,
    shop_domains=None,
    download_hosts=None,
) -> UrlVerdict:
    """Policy for one intercepted request, by resource type.

    * ``Ping`` (tracking beacons / ``<a ping>``) is always blocked — a
      download page never needs it.
    * ``MainFrame`` is deferred to the navigation policy (it can explain a
      refusal to the user); the interceptor only steps in for sub-resources.
    * ``SubFrame`` is allowed only from the shop / download / CDN allowlists
      (on top of the generic sub-resource rules) — third-party iframes are
      where popunders and fake download buttons live.
    * Everything else (script, stylesheet, image, font, XHR, media, …)
      follows :func:`evaluate_subresource`: non-``https``, userinfo, IP/
      private hosts, shorteners and ad/tracker domains are blocked, ordinary
      CDN assets load.
    """
    kind = _resource_kind(resource_type)
    if kind == "ping":
        return UrlVerdict(False, URL_REASON_PING_BLOCKED, normalize_host(host_of(url)), url if isinstance(url, str) else "")
    if kind == "mainframe":
        return UrlVerdict(True, URL_REASON_OK, normalize_host(host_of(url)), url if isinstance(url, str) else "")
    verdict = evaluate_subresource(url, kind, first_party_url)
    if not verdict.allowed or kind != "subframe":
        return verdict
    host = verdict.host
    if not host:
        return verdict  # about:blank and friends
    pools = [
        config.SHOP_ORIGIN_DOMAINS if shop_domains is None else tuple(shop_domains),
        config.DOWNLOAD_HOST_ALLOWLIST if download_hosts is None else tuple(download_hosts),
        config.DOWNLOAD_CDN_ALLOWLIST if cdn_hosts is None else tuple(cdn_hosts),
    ]
    if any(is_allowed_host(host, pool) for pool in pools if pool):
        return verdict
    return UrlVerdict(False, URL_REASON_SUBFRAME_DOMAIN, host, verdict.url)


def evaluate_subresource(url: object, resource_type: str = "", first_party_url: str = "") -> UrlVerdict:
    """Policy for a *sub-resource* request (image/CSS/JS/font/iframe/…).

    Deliberately separate from main-frame navigation: an allowlisted shop
    page must be able to load ordinary third-party CDN assets, so non-ad
    ``https`` sub-resources are allowed.  What is blocked everywhere is what
    is never legitimate: non-``https`` schemes (except inline ``data:``
    assets and ``blob:`` from an ``https`` page), userinfo spoofs, IP-literal
    and private hosts, link shorteners and the ad/tracker domains in
    :data:`config.BLOCKED_AD_DOMAINS`.  Main-frame requests get the same
    treatment here as defence in depth; the allowlist itself is enforced by
    the navigation policy, which can also explain the refusal to the user.
    """
    text = url if isinstance(url, str) else ""
    kind = str(resource_type or "").lower()
    is_frame = "mainframe" in kind or "subframe" in kind
    if text == INTERNAL_BLANK_URL:
        return UrlVerdict(True, URL_REASON_OK, "", text)
    if not isinstance(url, str) or not url or len(url) > config.MAX_JS_PARAM_LENGTH:
        return UrlVerdict(False, URL_REASON_BAD_URL, "", text)
    parts = _split(url)
    if parts is None:
        return UrlVerdict(False, URL_REASON_BAD_URL, "", text)
    host = _verdict_host(parts)
    scheme = (parts.scheme or "").lower()
    if scheme == "data":
        # Inline image/font assets are fine; a data: document in a frame is not.
        if is_frame:
            return UrlVerdict(False, URL_REASON_BLOCKED_SCHEME, host, text)
        return UrlVerdict(True, URL_REASON_OK, host, text)
    if scheme == "blob":
        inner = text[len("blob:"):]
        origin = first_party_url or inner
        if scheme_of(origin) == "https" and not is_ip_literal_or_private_host(host_of(origin)):
            return UrlVerdict(True, URL_REASON_OK, host_of(origin), text)
        return UrlVerdict(False, URL_REASON_BLOCKED_SCHEME, host, text)
    if is_dev_http_url(url):
        return UrlVerdict(True, URL_REASON_OK, host, text)
    if scheme != ALLOWED_SCHEME:
        return UrlVerdict(False, URL_REASON_BLOCKED_SCHEME, host, text)
    if _has_userinfo(url):
        return UrlVerdict(False, URL_REASON_USERINFO, host, text)
    if not parts.hostname:
        return UrlVerdict(False, URL_REASON_BAD_URL, host, text)
    if is_ip_literal_or_private_host(parts.hostname):
        return UrlVerdict(False, URL_REASON_PRIVATE_HOST, host, text)
    if is_url_shortener_host(host):
        return UrlVerdict(False, URL_REASON_SHORTENER, host, text)
    if is_ad_domain_host(host):
        return UrlVerdict(False, URL_REASON_AD_DOMAIN, host, text)
    if is_threat_domain_host(host):
        return UrlVerdict(False, URL_REASON_THREAT_DOMAIN, host, text)
    return UrlVerdict(True, URL_REASON_OK, host, text)


def is_shop_origin_url(url: object, shop_origin: str | None = None) -> bool:
    """True when ``url`` stays inside Tab 1's single allowed origin.

    Same scheme, same host, same effective port — no prefix matching, so
    ``https://cursor-shuffle-api.tx207xa.workers.dev.evil.example`` and
    ``https://cursor-shuffle-api.tx207xa.workers.dev@evil.example`` are both
    rejected.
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
    """True for a URL that may open *inside* the app, in a new tab.

    Links are never handed to the system browser any more: a user click on a
    valid link opens an in-app tab, and anything that is not an allowlisted
    ``https`` URL (see :func:`validate_navigation_url`) is refused outright
    instead of escaping to the desktop browser.
    """
    return validate_navigation_url(url).allowed


def is_allowed_tab2_url(url: object) -> bool:
    """True for URLs an external (non-shop) tab may load in its main frame.

    The central default-deny check (:func:`validate_navigation_url`): only
    ``https://`` on an allowlisted host, plus the internal ``about:blank``
    used to reset a tab when it closes.
    """
    if url == INTERNAL_BLANK_URL:
        return True
    if is_dev_http_url(url):
        return True
    return validate_navigation_url(url).allowed


def download_source_domains() -> tuple[str, ...]:
    """Every host a download may legitimately start from (before the
    per-tab ``initial_host`` scoping in the download manager): the shop
    origin domains, the download-host allowlist and the CDN allowlist."""
    seen: list[str] = []
    for pool in (config.SHOP_ORIGIN_DOMAINS, config.DOWNLOAD_HOST_ALLOWLIST, config.DOWNLOAD_CDN_ALLOWLIST):
        for domain in pool:
            if domain not in seen:
                seen.append(domain)
    return tuple(seen)


def is_allowed_download_url(url: object, page_url: str | None = None) -> bool:
    """Whether a download may start for ``url`` (Layer 4, source side).

    Downloads may only come from a download-source host — shop origins,
    ``DOWNLOAD_HOST_ALLOWLIST`` or ``DOWNLOAD_CDN_ALLOWLIST`` (the same
    default-deny check as navigation).  ``blob:`` is accepted **only** when
    both the page that created it and the ``blob:`` embedding origin are
    themselves download-source ``https`` — that keeps
    ``blob:https://<shop>/uuid`` produced by the shop page working while a
    ``blob:`` minted anywhere else is refused.  The per-tab ``initial_host``
    binding and the file-name whitelist are enforced by the download manager
    on top of this.
    """
    if not isinstance(url, str) or not url:
        return False
    pools = download_source_domains()
    scheme = scheme_of(url)
    if scheme == "blob":
        if page_url is None or not validate_navigation_url(page_url, allowed_domains=pools).allowed:
            return False
        inner = url[len("blob:"):]
        return validate_navigation_url(inner, allowed_domains=pools).allowed
    if is_dev_http_url(url):
        return True
    return validate_navigation_url(url, allowed_domains=pools).allowed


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
    ".py", ".pyc", ".pl", ".rb", ".php", ".pem", ".key",
})


#: Suffixes that poison a file name *anywhere* in it: ``pack.zip.exe``,
#: ``cursor.cur.bat`` and ``page.html.zip`` are all refused even though their
#: final suffix looks innocent.  Programs/scripts from
#: :data:`EXECUTABLE_SUFFIXES` plus active-content formats (HTML/SVG/XML…)
#: that execute or script when merely opened.
DANGEROUS_ANY_SUFFIXES = EXECUTABLE_SUFFIXES | frozenset({
    ".html", ".htm", ".xhtml", ".shtml", ".svg", ".xml", ".xsl", ".mht", ".mhtml",
})


def is_unsupported_archive_suffix(filename: object) -> bool:
    """True for ``.rar``/``.7z``/… — not imported, but the user may keep it."""
    return suffix_of(filename) in UNSUPPORTED_ARCHIVE_SUFFIXES


def filename_suffixes(sanitized_name: str) -> list[str]:
    """All dot-suffixes of an already-sanitised name, lower-cased with dots."""
    if not sanitized_name or "." not in sanitized_name:
        return []
    return ["." + part.lower() for part in sanitized_name.split(".")[1:] if part]


def classify_download_filename(raw_name: object) -> tuple[bool, str, str]:
    """Layer-4 file-name gate: ``(allowed, reason, sanitized_name)``.

    The name is sanitised first (traversal, controls, reserved names), then:

    * any suffix anywhere in the name belonging to
      :data:`DANGEROUS_ANY_SUFFIXES` refuses it (double-extension attacks
      like ``pack.zip.exe`` included), and
    * the final suffix must be on the download whitelist
      (:data:`config.DOWNLOAD_ALLOWED_SUFFIXES`).

    The caller still runs the magic-byte check on completion: a whitelisted
    name is a claim, not proof.
    """
    sanitized = sanitize_filename(raw_name, default="")
    if not sanitized:
        return False, URL_REASON_BAD_URL, ""
    suffixes = filename_suffixes(sanitized)
    if any(suffix in DANGEROUS_ANY_SUFFIXES for suffix in suffixes):
        return False, "blocked_file_type", sanitized
    final = suffixes[-1] if suffixes else ""
    if final not in config.DOWNLOAD_ALLOWED_SUFFIXES:
        return False, "blocked_file_type", sanitized
    return True, URL_REASON_OK, sanitized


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
    ".py", ".pyc", ".pl", ".rb", ".php", ".pem", ".key",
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
    "DANGEROUS_ANY_SUFFIXES",
    "DANGEROUS_SUFFIXES",
    "INTERNAL_BLANK_URL",
    "MAGIC_SIGNATURES",
    "MAX_FILENAME_LENGTH",
    "URL_REASON_AD_DOMAIN",
    "URL_REASON_BAD_URL",
    "URL_REASON_BLOCKED_PORT",
    "URL_REASON_BLOCKED_SCHEME",
    "URL_REASON_BRAND_IMPERSONATION",
    "URL_REASON_DOMAIN_NOT_ALLOWED",
    "URL_REASON_HOMOGRAPH",
    "URL_REASON_OK",
    "URL_REASON_OPEN_REDIRECT",
    "URL_REASON_OUTSIDE_CONTEXT",
    "URL_REASON_PATH_NOT_ALLOWED",
    "URL_REASON_PING_BLOCKED",
    "URL_REASON_PRIVATE_HOST",
    "URL_REASON_SHORTENER",
    "URL_REASON_SUBFRAME_DOMAIN",
    "URL_REASON_THREAT_DOMAIN",
    "URL_REASON_TYPOSQUAT",
    "URL_REASON_USERINFO",
    "UrlVerdict",
    "WINDOWS_RESERVED_NAMES",
    "brand_impersonation_reason",
    "classify_download_filename",
    "download_source_domains",
    "evaluate_request_filter",
    "evaluate_subresource",
    "filename_suffixes",
    "find_open_redirect_target",
    "host_of",
    "EXECUTABLE_SUFFIXES",
    "UNSUPPORTED_ARCHIVE_SUFFIXES",
    "is_ad_domain_host",
    "is_allowed_download_suffix",
    "is_allowed_host",
    "is_executable_suffix",
    "is_ip_literal_or_private_host",
    "is_threat_domain_host",
    "is_unsupported_archive_suffix",
    "is_allowed_download_url",
    "is_allowed_external_url",
    "is_allowed_tab2_url",
    "is_dev_http_url",
    "is_shop_origin_url",
    "is_url_shortener_host",
    "is_unsafe_member_name",
    "is_valid_download_id",
    "is_valid_https_url",
    "is_valid_pack_id",
    "is_within_directory",
    "load_threat_snapshot_file",
    "looks_executable",
    "magic_matches_suffix",
    "normalize_host",
    "origin_of",
    "parse_ip_literal",
    "parse_threat_snapshot",
    "punycode_host",
    "redact_url_for_log",
    "safe_member_relpath",
    "safe_staging_path",
    "sanitize_filename",
    "scheme_of",
    "set_threat_snapshot",
    "sniff_kind",
    "strip_scheme",
    "suffix_of",
    "threat_snapshot_count",
    "validate_download_context_url",
    "validate_navigation_url",
]
