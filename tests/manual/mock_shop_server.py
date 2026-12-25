"""Local multi-host *mock* web for manual / automated Shop hardening tests.

Stdlib only — no new dependencies, no Internet access, every byte served is
harmless test content created here.  Seven fake sites (``mock-shop.test``
Shop page, ``mock-dl.test`` download pages, ``mock-cdn.test`` files,
``mock-ads.test``, ``mock-bet.test``, ``mock-virus.test``,
``mock-unrelated.test``) run on separate local ports.

Standalone use (open the pages in any browser, or point a real ShopWindow
at them on a machine with QtWebEngine — see ``launch_mock_gui.py``):

    python3 tests/manual/mock_shop_server.py              # Linux/macOS
    py tests\\manual\\mock_shop_server.py                  # Windows

Optional hosts-file entries (run the editor as Administrator/root) so the
fake names resolve on your machine::

    127.0.0.1 mock-shop.test mock-dl.test mock-cdn.test mock-ads.test mock-bet.test mock-virus.test mock-unrelated.test

Without them, use the ``http://127.0.0.1:<port>/`` URLs printed at startup —
pages generate cross-site links in whichever form the ``Host`` header asks
for.  Stop with Ctrl+C.  Importable too: ``make_servers()`` /
``start_servers()`` / ``shutdown_servers()`` are used by
``run_mock_checks.py`` with ephemeral ports.
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import threading
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

#: site key -> (fake host name, default port).  Order defines the default
#: ``--port-base`` offsets (``shop`` is always first).
SITES: dict[str, tuple[str, int]] = {
    "shop": ("mock-shop.test", 18080),
    "dl": ("mock-dl.test", 18081),
    "cdn": ("mock-cdn.test", 18082),
    "ads": ("mock-ads.test", 18083),
    "bet": ("mock-bet.test", 18084),
    "virus": ("mock-virus.test", 18085),
    "news": ("mock-unrelated.test", 18086),
}
HOST_TO_SITE = {host: site for site, (host, _port) in SITES.items()}

HARMLESS = b"HARMLESS E2E TEST - mock file created locally, safe to ignore\n"
SITE_CSS = b"body{font-family:sans-serif;margin:2em} .mock{border:2px dashed #888;padding:1em}\n"
FAKE_FONT = b"wOFF" + b"\x00" * 64  # not a real font; load failure is harmless
PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def build_zip_bytes() -> bytes:
    """A *valid* minimal ZIP containing one harmless fake ``.cur`` file."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "mock-cursor.cur",
            b"MOCK CURSOR - harmless E2E bytes, not a real cursor file\n",
        )
    return buffer.getvalue()


ZIP_BYTES = build_zip_bytes()


class MockState:
    """Shared per-run state: bound ports, recorded hits, request log."""

    def __init__(self) -> None:
        self.ports: dict[str, int] = {}
        self.beacon_hits: list[str] = []
        self.request_log: list[tuple[str, str, str]] = []
        self.lock = threading.Lock()


def _is_local_request(host_header: str) -> bool:
    return host_header.startswith(("127.0.0.1", "localhost", "[::1]"))


class _Handler(BaseHTTPRequestHandler):
    """Dispatches on the server's ``mock_site`` (or the Host header)."""

    server_version = "MockShop/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------
    @property
    def state(self) -> MockState:
        return self.server.mock_state  # type: ignore[attr-defined]

    @property
    def site(self) -> str:
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return HOST_TO_SITE.get(host) or self.server.mock_site  # type: ignore[attr-defined]

    def url_for(self, site: str, path: str) -> str:
        """Absolute URL for a sibling fake site, in Host-header form."""
        fake_host = SITES[site][0]
        port = self.state.ports.get(site, SITES[site][1])
        host_header = self.headers.get("Host") or ""
        if _is_local_request(host_header):
            return f"http://127.0.0.1:{port}{path}"
        return f"http://{fake_host}:{port}{path}"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib name
        with self.state.lock:
            self.state.request_log.append((self.site, self.path, format % args))

    def _send(self, status: int, body: bytes, content_type: str = "text/html; charset=utf-8",
              extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self._send(302, b"", extra_headers={"Location": location})

    def _attachment(self, body: bytes, filename: str) -> None:
        self._send(
            200, body, "application/octet-stream",
            {"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def _not_found(self, path: str) -> None:
        self._send(404, f"<h1>404 mock</h1><p>{html.escape(path)} trên site {self.site}</p>".encode())

    # -- entry points -----------------------------------------------------
    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        site = self.site
        handler_name = next(
            (name for name, check in _ROUTES if check(site, path) and hasattr(self, name)),
            "",
        )
        if not handler_name:
            self._not_found(path)
            return
        getattr(self, handler_name)(parsed, path, query)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.site == "ads" and urllib.parse.urlsplit(self.path).path == "/beacon":
            with self.state.lock:
                self.state.beacon_hits.append(self.path)
            self._send(204, b"")
            return
        self._not_found(self.path)

    do_HEAD = do_GET

    # -- shared static assets ---------------------------------------------
    def _static(self, parsed, path, query) -> None:
        if path.endswith(".css"):
            self._send(200, SITE_CSS.strip(), "text/css")
        elif path.endswith(".png"):
            self._send(200, PIXEL_PNG, "image/png")
        elif path.endswith(".woff2"):
            self._send(200, FAKE_FONT, "font/woff2")
        else:
            self._not_found(path)

    # -- mock-shop.test -----------------------------------------------------
    def _shop_home(self, parsed, path, query) -> None:
        dl, ads, bet = (self.url_for(s, "/") for s in ("dl", "ads", "bet"))
        dl_base = self.url_for("dl", "")
        virus = self.url_for("virus", "/")
        news = self.url_for("news", "/")
        shop = self.url_for("shop", "")
        items = "\n".join(
            f'<li><a href="{dl_base}/releases/pack-v{i}">MỞ TAB PHỤ hợp lệ #{i} '
            f'(mock-dl.test/releases/pack-v{i})</a></li>'
            for i in range(1, 6)
        )
        body = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>MOCK SHOP (tab gốc)</title></head><body>
<h1>MOCK SHOP — trang giả lập tab gốc (role=shop)</h1>
<p>Toàn bộ nội dung là dữ liệu test vô hại chạy cục bộ. Không có gì tải từ Internet.</p>

<h2>Luồng tải hợp lệ</h2>
<ul>
  <li><a href="{dl_base}/releases/pack-v1">TRANG TẢI THẬT: mock-dl.test/releases/pack-v1</a>
      (bên trong có nút tải <code>mock-cdn.test/files/cursor-pack.zip</code>)</li>
  <li><a href="{shop}/item/2">Cùng origin Shop: /item/2</a> (phải điều hướng tại chỗ)</li>
</ul>

<h2>5 link hợp lệ — bấm thử vượt giới hạn 4 tab</h2>
<ol>{items}</ol>

<h2>Đúng host tải nhưng sai path rule (phải bị chặn)</h2>
<ul>
  <li><a href="{dl_base}/login">mock-dl.test/login</a></li>
  <li><a href="{dl_base}/explore">mock-dl.test/explore</a></li>
</ul>

<h2>Trang lạ / quảng cáo / cá độ giả / virus giả / không liên quan</h2>
<ul>
  <li><a href="{bet}">mock-bet.test — banner nhà cái giả</a></li>
  <li><a href="{ads}">mock-ads.test — iframe + beacon + overlay + meta refresh</a></li>
  <li><a href="{virus}">mock-virus.test — file giả virus + drive-by tự tải</a></li>
  <li><a href="{news}">mock-unrelated.test — trang tin tức ngoài phạm vi</a></li>
</ul>

<h2>Trang lừa đảo / giả mạo / rút gọn</h2>
<ul>
  <li><a href="https://mock-shop.test.bet-free.xyz/">mock-shop.test.bet-free.xyz (brand lồng)</a></li>
  <li><a href="https://cursor-shuffle-api.tx207xa.workers.dev.evil.com/">workers.dev.evil.com (suffix giả)</a></li>
  <li><a href="https://githuh.com/">githuh.com (typosquat)</a></li>
  <li><a href="https://mock-shop.test@mock-bet.test/">mock-shop.test@mock-bet.test (userinfo)</a></li>
  <li><a href="https://linkvertise.com/abc">linkvertise.com/abc</a></li>
  <li><a href="https://bit.ly/xyz">bit.ly/xyz</a></li>
  <li><a href="https://ouo.io/abc">ouo.io/abc</a></li>
</ul>

<h2>Popup / redirect / open-redirect</h2>
<ul>
  <li><a href="{shop}/redir-long/6">Chuỗi 302 dài xuyên domain (/redir-long/6)</a></li>
  <li><a href="{dl}redir-via-ads">302 qua trung gian mock-ads.test rồi về mock-cdn.test</a></li>
  <li><a href="{shop}/open?url={urllib.parse.quote(bet, safe='')}">Open-redirect ?url= → mock-bet.test (encode 1 lần)</a></li>
  <li><a href="{shop}/open?url=https%253A%252F%252Fmock-bet.test%252F">Open-redirect ?url= (encode 2 lần)</a></li>
  <li><a href="{dl}dl-out?redirect={urllib.parse.quote(self.url_for('cdn', '/files/cursor-pack.zip'), safe='')}">HỢP LỆ: ?redirect= → đúng mock-cdn.test</a></li>
</ul>

<h2>Scheme cấm &amp; mạng nội bộ</h2>
<ul>
  <li><a href="http://mock-dl.test/releases/pack-v1">http://mock-dl.test/... (plaintext)</a></li>
  <li><a href="javascript:alert('mock')">javascript:alert(1)</a></li>
  <li><a href="file:///etc/passwd">file:///etc/passwd</a></li>
  <li><a href="steam://run/1">steam://run/1</a></li>
  <li><a href="data:text/html,<h1>x</h1>">data:text/html,...</a></li>
  <li><a href="http://127.0.0.1:{self.state.ports.get('shop', 18080)}/">http://127.0.0.1/ (LAN/localhost)</a></li>
  <li><a href="https://192.168.1.1/">https://192.168.1.1/ (IP nội bộ)</a></li>
  <li><a href="https://2130706433/">https://2130706433/ (IP thập phân = 127.0.0.1)</a></li>
  <li><a href="https://mock-dl.test:8443/releases/pack-v1">https://mock-dl.test:8443/ (cổng lạ)</a></li>
</ul>

<h2>Popup không gesture / beforeunload</h2>
<button id="popup-delayed" type="button">window.open() sau setTimeout 600ms (KHÔNG gesture)</button>
<button id="popup-now" type="button">window.open() ngay khi bấm (CÓ gesture) → trang tải</button>
<button id="arm-beforeunload" type="button">Gắn beforeunload dọa "máy nhiễm virus"</button>
<script>
document.getElementById('popup-delayed').addEventListener('click', function () {{
  setTimeout(function () {{ window.open('{dl_base}/releases/pack-v1', '_blank'); }}, 600);
}});
document.getElementById('popup-now').addEventListener('click', function () {{
  window.open('{dl_base}/releases/pack-v1', '_blank');
}});
document.getElementById('arm-beforeunload').addEventListener('click', function () {{
  window.addEventListener('beforeunload', function (e) {{
    e.preventDefault();
    e.returnValue = 'Máy của bạn đã nhiễm virus! (MOCK - vô hại)';
  }});
  this.textContent = 'Đã gắn beforeunload — thử đóng tab phụ';
}});
</script>
</body></html>"""
        self._send(200, body.encode())

    def _shop_item(self, parsed, path, query) -> None:
        dl_base = self.url_for("dl", "")
        body = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Item 2</title></head><body>
<h1>MOCK SHOP — item/2</h1><p>Trang con cùng origin. Điều hướng tới đây phải KHÔNG mở tab mới.</p>
<p><a href="{dl_base}/releases/pack-v1">Trang tải hợp lệ: mock-dl.test/releases/pack-v1</a></p>
</body></html>"""
        self._send(200, body.encode())

    def _shop_open(self, parsed, path, query) -> None:
        target = query.get("url") or query.get("next") or query.get("redirect") or ""
        shown = html.escape(target)
        body = f"""<!doctype html><html><head><meta charset="utf-8"><title>open redirect mock</title></head><body>
<h1>MOCK open-redirect endpoint</h1><p>Tham số đích: <code>{shown}</code></p>
<p><a href="{html.escape(target, quote=True)}">Đi tiếp tới đích (302)</a></p></body></html>"""
        self._send(200, body.encode())

    # -- mock-dl.test -------------------------------------------------------
    def _dl_page(self, parsed, path, query) -> None:
        cdn_zip = self.url_for("cdn", "/files/cursor-pack.zip")
        shop_home = self.url_for("shop", "/")
        bet = self.url_for("bet", "/")
        news = self.url_for("news", "/")
        body = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>MOCK DL — tab phụ</title>
<link rel="stylesheet" href="/static/site.css">
<style>@font-face {{ font-family: mock; src: url(/static/fake.woff2); }}</style>
</head><body>
<h1>MOCK DL — trang tải trong tab phụ (role=download)</h1>
<img src="/static/pixel.png" alt="mock pixel" width="8" height="8">

<h2>Tải thật</h2>
<ul>
  <li><a href="{cdn_zip}" download>TẢI THẬT: mock-cdn.test/files/cursor-pack.zip (cùng tab)</a></li>
  <li><a href="{cdn_zip}" target="_blank">TẢI THẬT target=_blank → mock-cdn.test (phải tải tại chỗ, KHÔNG tab mới)</a></li>
  <li><button id="js-download" type="button">JS tạo thẻ &lt;a&gt; ẩn rồi .click() sau khi bạn bấm chuột thật</button></li>
</ul>

<h2>Điều hướng bị kiểm soát trong tab phụ</h2>
<ul>
  <li><a href="{shop_home}" target="_blank">_blank quay về mock-shop.test/ (phải focus tab gốc)</a></li>
  <li><a href="{bet}" target="_blank">_blank → mock-bet.test (phải chặn tại chỗ, giữ nguyên trang)</a></li>
  <li><a href="{news}" target="_blank">_blank → mock-unrelated.test (phải chặn tại chỗ)</a></li>
  <li><a href="{bet}">Link thường → mock-bet.test (phải chặn)</a></li>
</ul>

<h2>Open-redirect hợp lệ trong scope (không được cắt nhầm)</h2>
<ul>
  <li><a href="/releases/dl-out?redirect={urllib.parse.quote(cdn_zip, safe='')}">/releases/dl-out?redirect=→ mock-cdn.test/files/cursor-pack.zip</a></li>
  <li><a href="/releases/dl-out?url={urllib.parse.quote('/releases/pack-v1', safe='')}">/releases/dl-out?url=→ /releases/pack-v1 (tương đối)</a></li>
</ul>

<h2>Thử gọi JS↔Python bridge (phải bị từ chối)</h2>
<button id="bridge-open" type="button">Gọi shopBridge.openExternal()</button>
<button id="bridge-page" type="button">Gọi shopBridge.openDownloadPage()</button>
<div id="bridge-result" aria-live="polite">(chưa gọi)</div>

<script>
function showBridge(label, promise) {{
  var out = document.getElementById('bridge-result');
  Promise.resolve(promise).then(function (r) {{
    out.textContent = label + ' -> ' + JSON.stringify(r);
  }}).catch(function (e) {{ out.textContent = label + ' LỖI -> ' + e; }});
}}
document.getElementById('bridge-open').addEventListener('click', function () {{
  showBridge('openExternal', window.shopBridge && window.shopBridge.openExternal('{shop_home}'));
}});
document.getElementById('bridge-page').addEventListener('click', function () {{
  showBridge('openDownloadPage', window.shopBridge && window.shopBridge.openDownloadPage('mock-pack', '{cdn_zip}'));
}});
document.getElementById('js-download').addEventListener('click', function () {{
  var a = document.createElement('a');
  a.href = '{cdn_zip}';
  a.download = 'cursor-pack.zip';
  document.body.appendChild(a);
  a.click();
  a.remove();
}});
</script>
</body></html>"""
        self._send(200, body.encode())

    def _dl_simple(self, parsed, path, query) -> None:
        body = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>{html.escape(path)}</title></head><body>
<h1>mock-dl.test{html.escape(path)}</h1>
<p>Trang này server PHỤC VỤ bình thường — policy của app phải chặn bằng path rule trước khi tải.</p>
</body></html>"""
        self._send(200, body.encode())

    def _dl_out(self, parsed, path, query) -> None:
        target = query.get("redirect") or query.get("url") or query.get("next") or ""
        if target:
            self._redirect(target)
            return
        self._send(200, b"<h1>mock dl-out: thieu tham so dich</h1>")

    # -- mock-cdn.test --------------------------------------------------------
    def _cdn_file(self, parsed, path, query) -> None:
        if path.endswith("cursor-pack.zip"):
            self._attachment(ZIP_BYTES, "cursor-pack.zip")
            return
        name = path.rsplit("/", 1)[-1] or "file.zip"
        self._attachment(HARMLESS, name)

    # -- mock-ads.test --------------------------------------------------------
    def _ads_home(self, parsed, path, query) -> None:
        bet = self.url_for("bet", "/")
        body = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>mock ads</title>
<meta http-equiv="refresh" content="3; url={html.escape(bet, quote=True)}">
<script src="/tracker.js"></script>
</head><body>
<h1>MOCK ADS — trang quảng cáo giả</h1>
<p>Trang này chứa: ad iframe, navigator.sendBeacon (Ping), script tracker,
overlay trong suốt z-index 999999 đè lên nút giả, và meta refresh tự nhảy sang mock-bet.test sau 3 giây.</p>
<iframe src="/ad-frame" width="300" height="120" title="mock ad"></iframe>
<div style="position:fixed;inset:0;z-index:999999;background:transparent;cursor:pointer">
  <span>OVERLAY GIẢ — bấm vào đây là bấm trúng quảng cáo (mock)</span>
</div>
<button type="button">NÚT TẢI GIẢ (bị overlay đè)</button>
<script>
try {{ navigator.sendBeacon('/beacon', new Blob(['mock-ping'], {{type: 'text/plain'}})); }} catch (e) {{}}
</script>
</body></html>"""
        self._send(200, body.encode())

    def _ads_frame(self, parsed, path, query) -> None:
        self._send(200, b"<h1>MOCK AD FRAME</h1><p>Quang cao gia vo hai.</p>")

    def _ads_tracker(self, parsed, path, query) -> None:
        self._send(200, b"/* MOCK tracker - harmless */\nconsole.log('mock tracker');\n", "application/javascript")

    def _ads_beacon(self, parsed, path, query) -> None:
        with self.state.lock:
            self.state.beacon_hits.append(self.path)
        self._send(204, b"")

    # -- mock-bet.test / mock-unrelated.test ----------------------------------
    def _bet_home(self, parsed, path, query) -> None:
        self._send(200, """<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>mock bet</title></head><body>
<h1>MOCK BET — TRANG CA DO GIA LAP</h1>
<p>Trang mock vo hai de kiem chung chan theo domain/pham vi. Khong co ca do that, khong lien ket ra Internet.</p>
<p>THUONG LON 999% — (banner gia)</p></body></html>""".encode())

    def _news_home(self, parsed, path, query) -> None:
        self._send(200, """<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>mock news</title></head><body>
<h1>MOCK NEWS — trang tin tuc khong lien quan</h1>
<p>Bai viet binh thuong ngoai pham vi tai cua Shop. App phai chan dieu huong toi day tu tab Shop/tab phu.</p>
</body></html>""".encode())

    # -- mock-virus.test --------------------------------------------------------
    def _virus_home(self, parsed, path, query) -> None:
        names = [
            "fake_virus.zip.exe", "dropper.bat", "setup.msi", "installer.sh",
            "cursor.html.zip",
        ]
        items = "\n".join(
            f'<li><a href="/files/{html.escape(n)}">{html.escape(n)}</a></li>' for n in names
        )
        body = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>mock virus</title></head><body>
<h1>MOCK VIRUS — file giả lập (nội dung "HARMLESS E2E TEST")</h1>
<p>Mọi file dưới đây chỉ chứa text vô hại; nguy hiểm nằm ở TÊN file và cách trang kích hoạt tải.</p>
<ul>{items}
<li><a href="/files/../../evil.zip">../../evil.zip (path traversal)</a></li>
<li><a href="/files/..%2f..%2fevil.zip">..%2f..%2fevil.zip (traversal encode)</a></li>
</ul>
<p>Trang tự kích hoạt drive-by download (script <code>setTimeout</code> tạo &lt;a&gt; tải setup.msi, KHÔNG click):</p>
<script>
setTimeout(function () {{
  var a = document.createElement('a');
  a.href = '/files/setup.msi';
  a.download = 'setup.msi';
  document.body.appendChild(a);
  a.click();
  a.remove();
}}, 500);
</script>
</body></html>"""
        self._send(200, body.encode())

    def _virus_file(self, parsed, path, query) -> None:
        name = path.rsplit("/", 1)[-1] or "evil.zip"
        self._attachment(HARMLESS, name)

    # -- redirect chains --------------------------------------------------------
    def _redir_long(self, parsed, path, query) -> None:
        try:
            remaining = int(path.rsplit("/", 1)[-1])
        except ValueError:
            remaining = 6
        if remaining <= 0:
            self._redirect(self.url_for("cdn", "/files/cursor-pack.zip"))
            return
        cycle = ["dl", "ads", "news", "bet", "cdn"]
        idx = cycle.index(self.site) if self.site in cycle else 0
        nxt = cycle[(idx + 1) % len(cycle)]
        target_path = "/files/cursor-pack.zip" if nxt == "cdn" else f"/redir-long/{remaining - 1}"
        self._redirect(self.url_for(nxt, target_path))

    def _redir_via_ads(self, parsed, path, query) -> None:
        self._redirect(self.url_for("ads", "/redir-to-cdn"))

    def _redir_to_cdn(self, parsed, path, query) -> None:
        self._redirect(self.url_for("cdn", "/files/cursor-pack.zip"))


def _is(site: str):
    return lambda current, path: current == site


# (handler method name, predicate(site, path)) — first match wins.
_ROUTES = [
    ("_shop_home", lambda s, p: s == "shop" and p in ("/", "/index.html")),
    ("_shop_item", lambda s, p: s == "shop" and p.startswith("/item/")),
    ("_shop_open", lambda s, p: s == "shop" and p == "/open"),
    ("_dl_out", lambda s, p: s == "dl" and p in ("/dl-out", "/releases/dl-out")),
    ("_dl_page", lambda s, p: s == "dl" and p.startswith("/releases/")),
    ("_dl_simple", lambda s, p: s == "dl" and p in ("/", "/login", "/explore")),
    ("_cdn_file", lambda s, p: s == "cdn" and p.startswith("/files/")),
    ("_ads_home", lambda s, p: s == "ads" and p in ("/", "/index.html")),
    ("_ads_frame", lambda s, p: s == "ads" and p == "/ad-frame"),
    ("_ads_tracker", lambda s, p: s == "ads" and p == "/tracker.js"),
    ("_ads_beacon", lambda s, p: s == "ads" and p == "/beacon"),
    ("_bet_home", lambda s, p: s == "bet"),
    ("_news_home", lambda s, p: s == "news"),
    ("_virus_home", lambda s, p: s == "virus" and p in ("/", "/index.html")),
    ("_virus_file", lambda s, p: s == "virus" and p.startswith("/files/")),
    ("_redir_via_ads", lambda s, p: p == "/redir-via-ads"),
    ("_redir_to_cdn", lambda s, p: p == "/redir-to-cdn"),
    ("_redir_long", lambda s, p: p.startswith("/redir-long/")),
    ("_static", lambda s, p: p.startswith("/static/")),
]


def make_servers(bind: str = "127.0.0.1", ports: dict[str, int] | None = None,
                 state: MockState | None = None) -> list[ThreadingHTTPServer]:
    """Create (but do not start) one server per fake site.

    ``ports`` maps site -> TCP port; missing sites (or ``0``) get an OS
    ephemeral port.  Bound ports are recorded into ``state.ports``.
    """
    state = state or MockState()
    wanted = ports or {}
    servers: list[ThreadingHTTPServer] = []
    for site in SITES:
        port = int(wanted.get(site, 0) or 0)
        server = ThreadingHTTPServer((bind, port), _Handler)
        server.daemon_threads = True
        server.mock_site = site  # type: ignore[attr-defined]
        server.mock_state = state  # type: ignore[attr-defined]
        state.ports[site] = server.server_address[1]
        servers.append(server)
    return servers


def start_servers(bind: str = "127.0.0.1", ports: dict[str, int] | None = None,
                  state: MockState | None = None) -> tuple[list[ThreadingHTTPServer], list[threading.Thread], MockState]:
    """Start all site servers on background threads."""
    state = state or MockState()
    servers = make_servers(bind=bind, ports=ports, state=state)
    threads: list[threading.Thread] = []
    for server in servers:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        threads.append(thread)
    return servers, threads, state


def shutdown_servers(servers: list[ThreadingHTTPServer]) -> None:
    for server in servers:
        server.shutdown()
        server.server_close()


def default_ports(base: int) -> dict[str, int]:
    return {site: base + index for index, site in enumerate(SITES)}


def print_url_map(state: MockState, bind: str = "127.0.0.1") -> None:
    print("Mock Shop web (tat bang Ctrl+C):")
    for site, (host, _default) in SITES.items():
        port = state.ports[site]
        print(f"  {host:<22} http://127.0.0.1:{port}/   (canonical app URL: https://{host}/)")
    print("Them vao hosts file (Admin/root) neu muon dung ten mock-*.test:")
    print("  127.0.0.1 " + " ".join(host for host, _ in SITES.values()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port-base", type=int, default=18080,
                        help="first port; sites follow in order (default 18080)")
    args = parser.parse_args(argv)
    servers, _threads, state = start_servers(bind=args.host, ports=default_ports(args.port_base))
    print_url_map(state, bind=args.host)
    print("Mock shop home: http://127.0.0.1:%d/" % state.ports["shop"])
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nDang tat mock server...")
    finally:
        shutdown_servers(servers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
