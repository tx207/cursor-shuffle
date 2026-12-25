"""Open the mock Shop web inside a real ShopWindow (manual GUI click-through).

One command on a machine with PySide6 + QtWebEngine + a display:

    python3 tests/manual/launch_mock_gui.py            # Linux/macOS
    py tests\\manual\\launch_mock_gui.py                  # Windows

It starts ``mock_shop_server.py`` on ports 18080-18086 and opens
``ShopWindow`` pointed at the mock shop home, so you can click the labelled
test links (valid download, path-rule rejects are *context*-layer, ad page,
virus files, tab-cap overflow, ...) and watch the in-app notices and the
download confirmation dialog (Accept / Cancel).

HARNESS-ONLY OVERRIDES (this process only — ``config.py`` on disk is never
modified and keeps the production URL
``https://cursor-shuffle-api.tx207xa.workers.dev``):

* ``CURSOR_SHUFFLE_SHOP_DEV=1`` enables the app's own sanctioned dev escape
  for ``http://127.0.0.1`` (the mock server is plain HTTP on localhost);
* the ``config`` allowlist pools are patched in memory to ``127.0.0.1`` and
  a matching ``NavigationPolicy`` / ``shop_url`` are injected.

Fidelity note: because every mock site shares the ``127.0.0.1`` host (only
the ports differ), the per-host Layer-1 scoping collapses to host-level
checks in this GUI smoke — e.g. ``/login`` path rules are not exercised
here.  The authoritative per-host checks run display-free in
``run_mock_checks.py``.  If QtWebEngine/display is unavailable, this script
falls back to just serving the mock web for a normal browser
(``--browser-only`` forces that).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANUAL = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(MANUAL))

# Sanctioned dev escape for http://127.0.0.1 — set in THIS process only,
# before any shop module reads the environment.
os.environ["CURSOR_SHUFFLE_SHOP_DEV"] = "1"

import mock_shop_server as mock  # noqa: E402


def _serve_only(state: mock.MockState, servers) -> int:
    print("\nQtWebEngine/display unavailable — serving the mock web only.")
    print("Open the shop home in a browser and use the labelled test links:")
    print(f"  http://127.0.0.1:{state.ports['shop']}/")
    print("(For full app-level checks run: python3 tests/manual/run_mock_checks.py)")
    print("Ctrl+C to stop.")
    try:
        import threading

        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        mock.shutdown_servers(servers)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port-base", type=int, default=18080,
                        help="first mock port; sites follow in order (default 18080)")
    parser.add_argument("--browser-only", action="store_true",
                        help="only serve the mock web; do not open ShopWindow")
    args = parser.parse_args(argv)

    servers, _threads, state = mock.start_servers(ports=mock.default_ports(args.port_base))
    mock.print_url_map(state)
    if args.browser_only:
        return _serve_only(state, servers)

    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  (probe)
    except Exception as exc:
        print(f"GUI stack unavailable ({exc!r}).")
        return _serve_only(state, servers)

    from cursor_shuffle.ui.shop import config
    from cursor_shuffle.ui.shop.pages import NavigationPolicy
    from cursor_shuffle.ui.shop.steam_auth import FakeAuthProvider
    from cursor_shuffle.ui.shop.window import ShopWindow

    # In-memory harness overrides ONLY (restored never — process-lifetime;
    # config.py on disk still holds the production shop URL and pools).
    config.DOWNLOAD_HOST_ALLOWLIST = ("127.0.0.1",)
    config.DOWNLOAD_CDN_ALLOWLIST = ("127.0.0.1",)
    config.DOWNLOAD_PATH_RULES = {}
    config.SHOP_ORIGIN_DOMAINS = ("127.0.0.1",)

    shop_url = f"http://127.0.0.1:{state.ports['shop']}"
    app = QApplication(sys.argv)
    window = ShopWindow(
        None,
        auth=FakeAuthProvider(),
        host=None,
        policy=NavigationPolicy(
            shop_origin=shop_url,
            download_hosts=("127.0.0.1",),
            cdn_hosts=("127.0.0.1",),
            path_rules={},
            shop_domains=("127.0.0.1",),
        ),
        shop_url=shop_url,
    )
    window.setWindowTitle("Cursor Shuffle Shop — MOCK (tests/manual)")
    window.resize(1100, 800)
    window.show()
    print(f"ShopWindow open at {shop_url} — click the labelled mock links.")
    print("Close the window to stop (mock server shuts down with it).")
    try:
        return app.exec()
    finally:
        mock.shutdown_servers(servers)


if __name__ == "__main__":
    raise SystemExit(main())
