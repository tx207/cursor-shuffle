"""Offline integration checks for the Shop hardening layers (Tier 2).

Starts the local mock web from ``mock_shop_server.py`` on ephemeral ports,
fetches real HTTP responses from it, and pushes the traffic through the
*production* decision code in ``cursor_shuffle/ui/shop/``:

* ``pages.NavigationPolicy`` — shop-role and download-role decisions,
  ``target=_blank`` routing, gesture gating;
* ``pages.RedirectTracker`` + ``security`` validators — per-hop redirect
  re-validation and open-redirect parameters (including the legitimate
  ``?redirect=`` → CDN case, to catch false positives);
* ``security.evaluate_request_filter`` — Ping / SubFrame / ad-script /
  CSS-font-image interceptor decisions;
* ``downloads.DownloadManager`` — Layer-4 gate (whitelist, double
  extensions, traversal sanitisation, tab-scope source, gesture freshness
  incl. expiry, Accept/Cancel confirmation) over harmless mock files;
* ``bridge.ShopBridge`` — calls attributed to a download tab are refused
  (``not_shop_tab``), shop-tab calls pass.

No GUI/display is needed (QtCore only, when PySide6 is importable at all);
run it anywhere:

    python3 tests/manual/run_mock_checks.py

Exit code 0 = every check passed (skips allowed), 1 = a real failure.

IMPORTANT — harness-only overrides: to simulate the user's configured
allowlist pointing at the mock hosts, this script patches the ``config``
pools **in memory, in this process only**
(``DOWNLOAD_HOST_ALLOWLIST`` += mock hosts, ``DOWNLOAD_CDN_ALLOWLIST``,
``DOWNLOAD_PATH_RULES``, ``SHOP_ORIGIN_DOMAINS``) and restores them before
exiting.  ``cursor_shuffle/ui/shop/config.py`` on disk is never touched and
still holds the production URL ``https://cursor-shuffle-api.tx207xa.workers.dev``.
"""

from __future__ import annotations

import http.client
import io
import os
import sys
import tempfile
import types
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANUAL = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(MANUAL))

# The dev plaintext escape must be OFF for these checks (production posture).
os.environ.pop("CURSOR_SHUFFLE_SHOP_DEV", None)

# ``cursor_shuffle.ui`` re-exports QtWidgets collaborators; stub the parent
# package when the GUI stack is unavailable so the Qt-free shop modules (and
# QtCore-only bridge/downloads) stay importable in minimal containers.
try:
    import cursor_shuffle.ui.shop.security  # noqa: F401
except ImportError:
    _stub = types.ModuleType("cursor_shuffle.ui")
    _stub.__path__ = [str(ROOT / "cursor_shuffle" / "ui")]
    _stub.__package__ = "cursor_shuffle.ui"
    sys.modules["cursor_shuffle.ui"] = _stub

import mock_shop_server as mock  # noqa: E402

from cursor_shuffle.ui.shop import config, security  # noqa: E402
from cursor_shuffle.ui.shop.pages import (  # noqa: E402
    ACTION_ALLOW,
    ACTION_BLOCK,
    ACTION_FOCUS_SHOP,
    ACTION_LOAD_IN_TAB,
    ACTION_OPEN_NEW_TAB,
    NavigationPolicy,
    RedirectTracker,
)

SHOP_HOST = "mock-shop.test"
DL_HOST = "mock-dl.test"
CDN_HOST = "mock-cdn.test"
ADS_HOST = "mock-ads.test"
BET_HOST = "mock-bet.test"
VIRUS_HOST = "mock-virus.test"
NEWS_HOST = "mock-unrelated.test"
SHOP = f"https://{SHOP_HOST}"
DL = f"https://{DL_HOST}"
CDN = f"https://{CDN_HOST}"

# --------------------------------------------------------------------------
# tiny check framework
# --------------------------------------------------------------------------
RESULTS: list[tuple[str, str, bool | None, str]] = []  # group, name, ok(None=skip), detail


def check(group: str, name: str, condition: bool, detail: str = "") -> None:
    RESULTS.append((group, name, bool(condition), detail))


def skip(group: str, name: str, detail: str) -> None:
    RESULTS.append((group, name, None, detail))


def canon(state: mock.MockState, site: str, path: str) -> str:
    """Canonical https URL for a mock site path (what the app would see)."""
    return f"https://{mock.SITES[site][0]}{path}"


def local_to_canon(state: mock.MockState, url: str) -> str:
    """Map a http://127.0.0.1:<port>/... Location back to canonical https."""
    parts = urllib.parse.urlsplit(url)
    port = parts.port
    for site, bound in state.ports.items():
        if bound == port:
            suffix = parts.path + (f"?{parts.query}" if parts.query else "")
            return canon(state, site, suffix)
    return url


def fetch(state: mock.MockState, site: str, path: str, method: str = "GET"):
    conn = http.client.HTTPConnection("127.0.0.1", state.ports[site], timeout=5)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, body
    finally:
        conn.close()


# --------------------------------------------------------------------------
# groups
# --------------------------------------------------------------------------
def group_server(state: mock.MockState) -> None:
    g = "1-server-live"
    status, _h, body = fetch(state, "shop", "/")
    check(g, "shop home 200 + markers", status == 200 and b"/login" in body
          and b"linkvertise" in body and b"2130706433" in body and b"window.open" in body)
    status, _h, body = fetch(state, "dl", "/releases/pack-v1")
    check(g, "dl page markers (_blank/bridge/js-download/dl-out)",
          status == 200 and b"_blank" in body and b"shopBridge" in body
          and b"js-download" in body and b"/dl-out?redirect=" in body)
    status, headers, body = fetch(state, "cdn", "/files/cursor-pack.zip")
    try:
        names = zipfile.ZipFile(io.BytesIO(body)).namelist()
    except zipfile.BadZipFile:
        names = []
    check(g, "cdn zip valid + contains mock-cursor.cur",
          status == 200 and names == ["mock-cursor.cur"]
          and "attachment" in headers.get("content-disposition", ""))
    status, _h, body = fetch(state, "virus", "/files/fake_virus.zip.exe")
    check(g, "virus file harmless bytes", status == 200 and body.startswith(b"HARMLESS E2E TEST"))
    status, _h, body = fetch(state, "ads", "/")
    check(g, "ads page markers (beacon/overlay/meta-refresh/iframe)",
          status == 200 and b"sendBeacon" in body and b"999999" in body
          and b"refresh" in body and b"<iframe" in body)
    before = len(state.beacon_hits)
    status, _h, _b = fetch(state, "ads", "/beacon", method="POST")
    check(g, "beacon endpoint records hit", status == 204 and len(state.beacon_hits) > before)
    for site in ("bet", "news"):
        status, _h, _b = fetch(state, site, "/")
        check(g, f"{site} home 200", status == 200)
    for path, ctype in (("/static/site.css", "text/css"), ("/static/pixel.png", "image/png"),
                        ("/static/fake.woff2", "font/woff2")):
        status, headers, _b = fetch(state, "dl", path)
        check(g, f"dl {path} served", status == 200 and ctype in headers.get("content-type", ""))


def make_policy() -> NavigationPolicy:
    return NavigationPolicy(
        shop_origin=SHOP,
        download_hosts=(DL_HOST, VIRUS_HOST),   # virus host = "compromised allowed host"
        cdn_hosts=(CDN_HOST,),
        path_rules={DL_HOST: ("/releases/",)},
        shop_domains=(SHOP_HOST,),
    )


def group_shop_policy(state: mock.MockState) -> None:
    g = "2-shop-role"
    policy = make_policy()
    d = policy.decide_shop(f"{SHOP}/item/2")
    check(g, "same-origin navigates in place", d.action == ACTION_ALLOW and d.allowed)
    d = policy.decide_shop_new_window(f"{DL}/releases/pack-v1", user_initiated=True)
    check(g, "valid download link opens new tab", d.action == ACTION_OPEN_NEW_TAB)
    d = policy.decide_shop(f"{DL}/releases/pack-v1", navigation_type="Other")
    check(g, "JS/redirect-driven shop jump blocked", d.action == ACTION_BLOCK
          and d.reason == "js_or_redirect_navigation", d.reason)
    d = policy.decide_shop_new_window(f"{DL}/releases/pack-v1", user_initiated=False)
    check(g, "gesture-less window.open blocked", d.action == ACTION_BLOCK
          and d.reason == "popup_without_gesture", d.reason)
    for label, url in (("bet", f"https://{BET_HOST}/"), ("ads", f"https://{ADS_HOST}/"),
                       ("news", f"https://{NEWS_HOST}/")):
        d = policy.decide_shop_new_window(url, user_initiated=True)
        check(g, f"shop link to {label} blocked", d.action == ACTION_BLOCK, d.reason)
    d = policy.decide_shop(f"{SHOP}/open?url={urllib.parse.quote(f'https://{BET_HOST}/', safe='')}")
    check(g, "shop-origin open-redirect ?url=bet blocked", d.action == ACTION_BLOCK
          and d.reason == security.URL_REASON_OPEN_REDIRECT, d.reason)


def group_tab_cap(state: mock.MockState) -> None:
    g = "3-tab-cap"
    check(g, "config.MAX_TABS == 4 (1 pinned + 3 download)", config.MAX_TABS == 4)
    policy = make_policy()
    actions = [
        policy.decide_shop_new_window(f"{DL}/releases/pack-v{i}", user_initiated=True).action
        for i in range(1, 6)
    ]
    check(g, "policy allows each of 5 valid links (window enforces cap)",
          all(a == ACTION_OPEN_NEW_TAB for a in actions),
          "cap enforcement lives in ShopWindow (GUI tier); MAX_TABS=4 asserted above")


def group_download_role(state: mock.MockState) -> None:
    g = "4-download-role"
    policy = make_policy()
    init = DL_HOST
    d = policy.decide_external(f"{CDN}/files/cursor-pack.zip", initial_host=init)
    check(g, "CDN file in scope", d.action == ACTION_ALLOW)
    d = policy.decide_external(f"{DL}/releases/pack-v2", initial_host=init)
    check(g, "initial host + path rule ok", d.action == ACTION_ALLOW)
    for path in ("/login", "/explore"):
        d = policy.decide_external(f"{DL}{path}", initial_host=init)
        check(g, f"wrong path {path} blocked", d.action == ACTION_BLOCK
              and d.reason == security.URL_REASON_PATH_NOT_ALLOWED, d.reason)
    for label, url in (("bet", f"https://{BET_HOST}/"), ("news", f"https://{NEWS_HOST}/"),
                       ("ads", f"https://{ADS_HOST}/")):
        d = policy.decide_external(url, initial_host=init)
        check(g, f"third domain {label} blocked in place", d.action == ACTION_BLOCK
              and d.reason == security.URL_REASON_OUTSIDE_CONTEXT, d.reason)
    d = policy.decide_external(f"{SHOP}/", initial_host=init)
    check(g, "shop-origin link focuses pinned tab", d.action == ACTION_FOCUS_SHOP)
    d = policy.decide_external(f"{SHOP}/files/pack.zip", initial_host=init)
    check(g, "shop-origin *file* link stays in tab", d.action == ACTION_ALLOW)
    # target=_blank / window.open matrix
    cases = [
        (f"{CDN}/files/cursor-pack.zip", True, ACTION_LOAD_IN_TAB),
        (f"{DL}/releases/pack-v9", True, ACTION_LOAD_IN_TAB),
        (f"{SHOP}/", True, ACTION_FOCUS_SHOP),
        (f"https://{BET_HOST}/", True, ACTION_BLOCK),
        (f"https://{NEWS_HOST}/", True, ACTION_BLOCK),
        (f"{CDN}/files/cursor-pack.zip", False, ACTION_BLOCK),
    ]
    for url, gesture, expected in cases:
        d = policy.decide_external_new_window(url, user_initiated=gesture, initial_host=init)
        check(g, f"_blank gesture={gesture} {url.split('/', 2)[-1][:34]} -> {expected}",
              d.action == expected and d.action != ACTION_OPEN_NEW_TAB, d.reason)


def group_bridge(state: mock.MockState) -> None:
    g = "5-bridge-role"
    try:
        from PySide6.QtCore import QCoreApplication
        _app = QCoreApplication.instance() or QCoreApplication([])  # keep alive for this group
        from cursor_shuffle.ui.shop.bridge import ShopBridge
        from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider
    except Exception as exc:  # pragma: no cover - env dependent
        skip(g, "bridge checks", f"QtCore unavailable: {exc!r}")
        return

    class Host:
        def __init__(self):
            self.role = "shop"
            self.opened: list[str] = []

        def app_state(self): return {}
        def theme_name(self): return "dark"
        def installed_pack_ids(self): return []
        def active_pack_id(self): return ""
        def downloads_snapshot(self): return []
        def current_page_url(self): return f"{SHOP}/"
        def current_tab_role(self): return self.role
        def open_download_page(self, pack_id, url, title=""):
            self.opened.append(url); return True
        def open_external(self, url):
            self.opened.append(url); return True
        def apply_pack(self, pack_id): return True
        def add_to_shuffle_bag(self, pack_id): return True
        def cancel_download(self, download_id): return True
        def last_block_reason(self): return ""

    host = Host()
    bridge = ShopBridge(None, auth=FakeAuthProvider(), host=host)
    # The bridge's origin gate reads config.shop_origin() (env override
    # CURSOR_SHUFFLE_SHOP_URL, in-memory for this process only) — point it
    # at the mock shop so the *role* gate is what gets exercised.
    _saved_env = os.environ.get(config.ENV_SHOP_URL)
    os.environ[config.ENV_SHOP_URL] = SHOP
    host.role = "download"
    for label, result in (
        ("openExternal", bridge.openExternal(f"{SHOP}/packs/x")),
        ("openDownloadPage", bridge.openDownloadPage("mock-pack", f"{CDN}/files/cursor-pack.zip")),
        ("downloadPack", bridge.downloadPack("mock-pack")),
    ):
        check(g, f"download-tab {label} refused", result.get("ok") is False
              and result.get("error") == "not_shop_tab", str(result))
    check(g, "nothing opened from download role", host.opened == [])
    host.role = "shop"
    result = bridge.openExternal(f"{DL}/releases/pack-v1")
    check(g, "shop-tab openExternal passes", result.get("ok") is True and host.opened, str(result))
    if _saved_env is None:
        os.environ.pop(config.ENV_SHOP_URL, None)
    else:
        os.environ[config.ENV_SHOP_URL] = _saved_env


class _Sig:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self, *args):
        for fn in list(self._slots):
            fn(*args)


class FakeReq:
    """QWebEngineDownloadRequest stand-in (attribute form, as in UI tests)."""

    def __init__(self, url, filename="cursor-pack.zip", page_url="", total=0):
        self.url = url
        self.pageUrl = page_url
        self.downloadFileName = filename
        self.totalBytes = total
        self.receivedBytes = 0
        self.accepted = False
        self.cancelled = False
        self.path = ""
        self.receivedBytesChanged = _Sig()
        self.stateChanged = _Sig()

    def setDownloadDirectory(self, value): pass
    def setDownloadFileName(self, value): self.downloadFileName = value
    def setPath(self, value): self.path = value
    def accept(self): self.accepted = True
    def cancel(self): self.cancelled = True


def group_downloads(state: mock.MockState) -> None:
    g = "6-downloads-layer4"
    try:
        from PySide6.QtCore import QCoreApplication
        _app = QCoreApplication.instance() or QCoreApplication([])
        from cursor_shuffle.ui.shop import downloads as dlmod
    except Exception as exc:  # pragma: no cover - env dependent
        skip(g, "Layer-4 checks", f"QtCore unavailable: {exc!r}")
        return

    _status, _h, zip_bytes = fetch(state, "cdn", "/files/cursor-pack.zip")
    page = f"{DL}/releases/pack-v1"
    cdn_url = f"{CDN}/files/cursor-pack.zip"
    virus_page = f"https://{VIRUS_HOST}/"

    def run_case(*, confirmer, gesture=True, url=cdn_url, filename="cursor-pack.zip",
                 page_url=page, initial_host=DL_HOST, clock=None, suggest=""):
        with tempfile.TemporaryDirectory() as tmp:
            now = [1000.0]
            mgr = dlmod.DownloadManager(
                staging_dir=Path(tmp) / "staging",
                confirmer=confirmer,
                clock=clock or (lambda: now[0]),
            )
            events: list[dict] = []
            mgr.downloadChanged.connect(events.append)
            if gesture:
                mgr.note_user_gesture()
            req = FakeReq(url, filename, page_url, total=len(zip_bytes))
            record = mgr.register(req, pack_id="mock-pack", page_url=page_url,
                                  suggested_name=suggest, initial_host=initial_host)
            error = events[-1].get("error") if events else ""
            mgr.cancel_all()
            return record, req, error, events

    # Accept: confirmer sees sanitised name/suffix/size/real source host.
    seen: dict = {}
    record, req, _err, _ev = run_case(confirmer=lambda **kw: seen.update(kw) or True)
    check(g, "valid CDN zip accepted after confirm", record is not None and req.accepted)
    check(g, "confirmer got sanitised metadata",
          seen.get("filename") == "cursor-pack.zip" and seen.get("suffix") == ".zip"
          and seen.get("total_bytes") == len(zip_bytes) and seen.get("source_host") == CDN_HOST,
          str(seen))
    # Cancel: default-safe decline, accept() never called.
    record, req, error, _ev = run_case(confirmer=lambda **kw: False)
    check(g, "declined confirmation cancels", record is None and req.cancelled and not req.accepted
          and error == dlmod.ERR_DECLINED, error)
    # No confirmer wired at all: fail closed.
    record, req, error, _ev = run_case(confirmer=None)
    check(g, "missing confirmer fails closed", record is None and not req.accepted
          and error == dlmod.ERR_DECLINED, error)
    # Drive-by: no gesture (page script auto-click) refused.
    record, req, error, _ev = run_case(confirmer=lambda **kw: True, gesture=False)
    check(g, "drive-by (no gesture) refused", record is None and error == dlmod.ERR_NO_GESTURE, error)
    # Gesture expiry: fresh at +9s, stale at +11s (grace = 10s).
    now = [2000.0]
    record, _r, _e, _v = run_case(confirmer=lambda **kw: True, clock=lambda: now[0])
    now[0] = 2009.0
    # note: run_case notes gesture at clock()=2009 -> fresh; build expired variant manually below.
    with tempfile.TemporaryDirectory() as tmp:
        mgr = dlmod.DownloadManager(staging_dir=Path(tmp), confirmer=lambda **kw: True,
                                    clock=lambda: now[0])
        now[0] = 3000.0
        mgr.note_user_gesture()
        now[0] = 3009.0
        req1 = FakeReq(cdn_url, "cursor-pack.zip", page, total=10)
        rec1 = mgr.register(req1, pack_id="mock-pack", page_url=page, initial_host=DL_HOST)
        mgr.cancel_all()
        now[0] = 3011.0
        req2 = FakeReq(cdn_url, "cursor-pack.zip", page, total=10)
        ev: list[dict] = []
        mgr.downloadChanged.connect(ev.append)
        rec2 = mgr.register(req2, pack_id="mock-pack", page_url=page, initial_host=DL_HOST)
        mgr.cancel_all()
    check(g, "gesture at +9s accepted", rec1 is not None)
    check(g, "gesture expired at +11s refused", rec2 is None
          and (ev[-1].get("error") == dlmod.ERR_NO_GESTURE if ev else False),
          str(ev[-1].get("error") if ev else ""))
    # Virus names served live by mock-virus.test: whitelist must refuse each.
    for name in ("fake_virus.zip.exe", "dropper.bat", "setup.msi", "installer.sh",
                 "cursor.html.zip", "pack.zip.scr", "evil.svg", "page.html"):
        status, _h, _b = fetch(state, "virus", f"/files/{name}")
        record, req, error, _ev = run_case(
            confirmer=lambda **kw: True,
            url=f"https://{VIRUS_HOST}/files/{name}", filename=name,
            page_url=virus_page, initial_host=VIRUS_HOST)
        check(g, f"blocked name {name}", status == 200 and record is None
              and error == dlmod.ERR_BLOCKED_TYPE, error)
    # Traversal name is sanitised into staging, traversal path never escapes.
    record, req, error, _ev = run_case(confirmer=lambda **kw: True, suggest="../../evil.zip")
    ok_target = record is not None and record.filename == "evil.zip"
    check(g, "traversal filename sanitised to evil.zip", ok_target, error)
    # Wrong source scope: dl-host file from a virus-scoped tab.
    record, req, error, _ev = run_case(
        confirmer=lambda **kw: True, url=f"{DL}/files/pack.zip", filename="pack.zip",
        initial_host=VIRUS_HOST)
    check(g, "wrong-source download refused", record is None
          and error == dlmod.ERR_WRONG_SOURCE, error)


def group_redirects(state: mock.MockState) -> None:
    g = "7-redirects"
    validator = lambda u: security.validate_download_context_url(u, initial_host=DL_HOST)  # noqa: E731

    # Live walk: dl/redir-via-ads -> ads/redir-to-cdn -> cdn zip.
    status, headers, _b = fetch(state, "dl", "/redir-via-ads")
    hop1_local = headers.get("location", "")
    hop1 = local_to_canon(state, hop1_local)
    check(g, "live 302 via ads intermediate", status == 302 and "/redir-to-cdn" in hop1, hop1)
    tracker = RedirectTracker()
    check(g, "initial dl hop not a redirect", tracker.check(f"{DL}/redir-via-ads", validator=validator) is None)
    reason = tracker.check(hop1, is_redirect=True, validator=validator)
    check(g, "off-scope intermediate hop cut", reason == security.URL_REASON_OUTSIDE_CONTEXT, str(reason))

    # Cross-origin hop budget with synthetic allowed hops (same shape as the
    # unit tests: an initial non-redirect note, then redirect hops).
    tracker = RedirectTracker()
    always_ok = lambda u: security.UrlVerdict(True, "ok")  # noqa: E731
    tracker.check("https://h0.example/0", validator=always_ok)
    budget_ok = all(
        tracker.check(f"https://h{i}.example/{i}", is_redirect=True, validator=always_ok) is None
        for i in range(1, 4)
    )
    over = tracker.check("https://h4.example/4", is_redirect=True, validator=always_ok)
    check(g, "cross-origin budget 3 ok, 4th cut", budget_ok and over == "redirect_limit", str(over))

    # Open-redirect: legit in-scope targets must NOT be false-positived.
    cdn_q = urllib.parse.quote(f"{CDN}/files/cursor-pack.zip", safe="")
    cdn_q2 = urllib.parse.quote(cdn_q, safe="")
    bet_q = urllib.parse.quote(f"https://{BET_HOST}/", safe="")
    bet_q2 = urllib.parse.quote(bet_q, safe="")
    cases = [
        (f"{DL}/releases/dl-out?redirect={cdn_q}", True, "legit ?redirect= to CDN allowed"),
        (f"{DL}/releases/dl-out?redirect={cdn_q2}", True, "legit ?redirect= to CDN (double-enc) allowed"),
        (f"{DL}/releases/dl-out?url={urllib.parse.quote('/releases/pack-v1', safe='')}", True, "relative ?url= allowed"),
        (f"{DL}/releases/dl-out?redirect={bet_q}", False, "?redirect= to bet blocked"),
        (f"{DL}/releases/dl-out?url={bet_q2}", False, "?url= to bet double-encoded blocked"),
        (f"{DL}/releases/dl-out?next={urllib.parse.quote('javascript:alert(1)', safe='')}", False, "?next= javascript: blocked"),
    ]
    for url, should_pass, label in cases:
        verdict = validator(url)
        check(g, label, verdict.allowed is should_pass,
              f"allowed={verdict.allowed} reason={verdict.reason}")
    # Live dl-out endpoint really 302s to the CDN file.
    status, headers, _b = fetch(state, "dl", f"/releases/dl-out?redirect={urllib.parse.quote('http://127.0.0.1:%d/files/cursor-pack.zip' % state.ports['cdn'], safe='')}")
    check(g, "live dl-out 302 to cdn zip", status == 302 and "cursor-pack.zip" in headers.get("location", ""))


def group_interceptor(state: mock.MockState) -> None:
    g = "8-interceptor"
    cases = [
        (f"https://{DL_HOST}/static/site.css", "ResourceTypeStylesheet", True, "same-site CSS allowed"),
        (f"https://{DL_HOST}/static/pixel.png", "ResourceTypeImage", True, "same-site image allowed"),
        (f"https://{DL_HOST}/static/fake.woff2", "ResourceTypeFontResource", True, "same-site font allowed"),
        (f"https://{CDN_HOST}/files/cursor-pack.zip", "ResourceTypePing", False, "Ping always blocked"),
        (f"https://{BET_HOST}/ad.html", "ResourceTypeSubFrame", False, "third-party SubFrame blocked"),
        (f"https://{SHOP_HOST}/frame", "ResourceTypeSubFrame", True, "shop SubFrame allowed"),
        ("https://ads.doubleclick.net/inpage.js", "ResourceTypeScript", False, "ad-domain Script blocked"),
        ("https://www.googletagmanager.com/gtm.js", "ResourceTypeXhr", False, "tracker XHR blocked"),
        ("https://fonts.googleapis.com/css2?family=Inter", "ResourceTypeStylesheet", True, "CDN stylesheet allowed"),
        (f"https://{BET_HOST}/page", "ResourceTypeMainFrame", True, "MainFrame deferred to policy"),
    ]
    for url, kind, expected, label in cases:
        verdict = security.evaluate_request_filter(url, kind)
        check(g, label, verdict.allowed is expected, f"reason={verdict.reason}")


def group_bypass(state: mock.MockState) -> None:
    g = "9-url-bypass"
    allowed = (DL_HOST, VIRUS_HOST, SHOP_HOST)
    cases = [
        (f"http://{DL_HOST}/releases/pack-v1", security.URL_REASON_BLOCKED_SCHEME),
        ("javascript:alert(1)", security.URL_REASON_BLOCKED_SCHEME),
        ("file:///etc/passwd", security.URL_REASON_BLOCKED_SCHEME),
        ("steam://run/1", security.URL_REASON_BLOCKED_SCHEME),
        ("data:text/html,<h1>x</h1>", security.URL_REASON_BLOCKED_SCHEME),
        ("http://127.0.0.1:18080/", security.URL_REASON_BLOCKED_SCHEME),
        ("https://192.168.1.1/", security.URL_REASON_PRIVATE_HOST),
        (f"https://{DL_HOST}:8443/releases/pack-v1", security.URL_REASON_BLOCKED_PORT),
        (f"https://{SHOP_HOST}@{BET_HOST}/", security.URL_REASON_USERINFO),
        ("https://cursor-shuffle-api.tx207xa.workers.dev.evil.com/", security.URL_REASON_BRAND_IMPERSONATION),
        ("https://githuh.com/", security.URL_REASON_TYPOSQUAT),
        ("https://linkvertise.com/abc", security.URL_REASON_SHORTENER),
        ("https://bit.ly/xyz", security.URL_REASON_SHORTENER),
        ("https://ouo.io/abc", security.URL_REASON_SHORTENER),
        (f"https://{BET_HOST}/", security.URL_REASON_DOMAIN_NOT_ALLOWED),
    ]
    for url, reason in cases:
        verdict = security.validate_navigation_url(url, allowed_domains=allowed)
        check(g, f"{url[:52]}", verdict.allowed is False and verdict.reason == reason, verdict.reason)
    verdict = security.validate_navigation_url("https://2130706433/", allowed_domains=allowed)
    check(g, "decimal IP 2130706433 refused", verdict.allowed is False, verdict.reason)
    verdict = security.validate_navigation_url(f"https://{SHOP_HOST}.bet-free.xyz/", allowed_domains=allowed)
    check(g, "brand-nested fake subdomain refused", verdict.allowed is False, verdict.reason)
    verdict = security.validate_navigation_url(f"{DL}/login", allowed_domains=allowed)
    check(g, "host-level /login passes nav validator (path rule is Layer 1)",
          verdict.allowed is True, verdict.reason)


def group_gesture_source(state: mock.MockState) -> None:
    g = "10-gesture-focusproxy"
    source = (ROOT / "cursor_shuffle" / "ui" / "shop" / "window.py").read_text(encoding="utf-8")
    check(g, "window installs gesture filter on focusProxy()",
          "focusProxy" in source and "installEventFilter" in source)
    check(g, "teardown removes gesture filters", "removeEventFilter" in source)
    try:
        compile(source, str(ROOT / "cursor_shuffle" / "ui" / "shop" / "window.py"), "exec")
        compiled = True
    except SyntaxError:
        compiled = False
    check(g, "window.py compiles", compiled)
    skip(g, "runtime click->gesture on real QWebEngineView",
         "needs a machine with libGL/QtWebEngine: run tests/manual/launch_mock_gui.py")


GROUPS = [
    group_server,
    group_shop_policy,
    group_tab_cap,
    group_download_role,
    group_bridge,
    group_downloads,
    group_redirects,
    group_interceptor,
    group_bypass,
    group_gesture_source,
]


def main() -> int:
    print("== Mock Shop Tier-2 integration checks (offline, local HTTP only) ==")
    print("NOTE: config allowlist pools are patched IN MEMORY for this process")
    print("      to point at mock-*.test hosts; config.py on disk is untouched.")
    saved = (
        config.DOWNLOAD_HOST_ALLOWLIST,
        config.DOWNLOAD_CDN_ALLOWLIST,
        dict(config.DOWNLOAD_PATH_RULES),
        config.SHOP_ORIGIN_DOMAINS,
    )
    config.DOWNLOAD_HOST_ALLOWLIST = (DL_HOST, VIRUS_HOST)
    config.DOWNLOAD_CDN_ALLOWLIST = (CDN_HOST,)
    config.DOWNLOAD_PATH_RULES = {DL_HOST: ("/releases/",)}
    config.SHOP_ORIGIN_DOMAINS = (SHOP_HOST,)
    servers, _threads, state = mock.start_servers()
    try:
        for fn in GROUPS:
            try:
                fn(state)
            except Exception as exc:  # record, keep running other groups
                check(fn.__name__, f"group crashed: {exc!r}", False)
    finally:
        mock.shutdown_servers(servers)
        (config.DOWNLOAD_HOST_ALLOWLIST, config.DOWNLOAD_CDN_ALLOWLIST,
         config.DOWNLOAD_PATH_RULES, config.SHOP_ORIGIN_DOMAINS) = saved

    current = ""
    passed = failed = skipped = 0
    for group, name, ok, detail in RESULTS:
        if group != current:
            current = group
            print(f"\n[{group}]")
        if ok is None:
            skipped += 1
            print(f"  SKIP  {name}  ({detail})")
        elif ok:
            passed += 1
            print(f"  PASS  {name}" + (f"  ({detail})" if detail and not ok else ""))
        else:
            failed += 1
            print(f"  FAIL  {name}  ({detail})")
    print(f"\n== {passed} passed, {failed} failed, {skipped} skipped ==")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
