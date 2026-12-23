"""Temporary: memory of the packaged app before and after the tray agent (CI only).

usage: measure_ram.py before=<app> after=<app>

Both builds run against the same isolated settings and theme library.  A
"reading" is the sum over every process that belongs to the build: resident set
(working set on Windows), private memory (private working set on Windows) and,
on Linux, the proportional share.  Results are printed as workflow annotations,
which can be read through the API without the job log.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

try:
    import psutil
except ImportError:  # "annotate" must work when installing it is what failed
    psutil = None

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = sys.platform == "win32"
REPEATS = 3
BACKGROUND_SECONDS = 60  # one timer change happens half way through
WINDOW_SECONDS = 20
CLOSED_SECONDS = 20  # the same change happens half way through this
THEMES = 15
MB = 1024 * 1024
ROLES = ("Arrow", "Help", "AppStarting", "Wait", "Crosshair", "IBeam", "NWPen", "No", "SizeNS",
         "SizeWE", "SizeNWSE", "SizeNESW", "SizeAll", "UpArrow", "Hand")
ANIMATED = {"AppStarting", "Wait"}
LOGS: list[Path] = []


def annotate(level: str, title: str, text: str) -> None:
    escaped = text[-60000:].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::{level} title={title}::{escaped}", flush=True)


def tail(path: Path, lines: int = 40) -> str:
    if not path.is_file():
        return f"({path.name}: none)"
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


# --- a theme library, the same on both systems --------------------------------
def cur(sizes: tuple[int, ...], colour: tuple[int, int, int], phase: int = 0) -> bytes:
    images = []
    for size in sizes:
        rows = []
        for y in range(size):
            row = bytearray()
            for x in range(size):
                opaque = x <= y < size - 2 and x < size * 0.6
                row += bytes((colour[0], (colour[1] + 4 * y) % 256,
                              (colour[2] + 3 * x + 11 * phase) % 256, 255 if opaque else 0))
            rows.append(bytes(row))
        header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
        mask = bytes((size + 31) // 32 * 4 * size)
        images.append(header + b"".join(reversed(rows)) + mask)
    directory = struct.pack("<HHH", 0, 2, len(images))
    offset = 6 + 16 * len(images)
    for size, image in zip(sizes, images):
        directory += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 1, len(image), offset)
        offset += len(image)
    return directory + b"".join(images)


def ani(frames: list[bytes]) -> bytes:
    header = struct.pack("<9I", 36, len(frames), len(frames), 0, 0, 0, 0, 6, 1)
    icons = b"".join(b"icon" + struct.pack("<I", len(f)) + f + bytes(len(f) % 2) for f in frames)
    body = (b"ACON" + b"anih" + struct.pack("<I", len(header)) + header
            + b"LIST" + struct.pack("<I", 4 + len(icons)) + b"fram" + icons)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def make_library(packs: Path) -> None:
    """Import the packs with the app's own importer; print where things went."""
    from PySide6.QtGui import QGuiApplication

    _app = QGuiApplication.instance() or QGuiApplication([])
    from cursor_shuffle.core.randomizer import get_config_dir
    from cursor_shuffle.cursors.windows_cursor import build_windows_theme
    from cursor_shuffle.cursors.xcursor import USER_THEMES, scan_themes

    USER_THEMES.mkdir(parents=True, exist_ok=True)
    for index in range(THEMES):
        pack = packs / f"Measure{index:02d}"
        pack.mkdir(parents=True)
        colour = (37 * index % 256, 91 * index % 256, 153 * index % 256)
        for role in ROLES:
            if role in ANIMATED:
                (pack / f"{role}.ani").write_bytes(ani([cur((32,), colour, p) for p in range(12)]))
            else:
                (pack / f"{role}.cur").write_bytes(cur((32, 48, 64), colour))
        build_windows_theme(pack, USER_THEMES, theme_name=pack.name)
    themes = scan_themes()
    print(json.dumps({"config": str(get_config_dir()), "all": len(themes),
                      "ids": [t["id"] for t in themes if t["id"].startswith("Measure")]}))


# --- a tray for the Linux runner ------------------------------------------------
WATCHER_XML = """<node>
 <interface name="org.kde.StatusNotifierWatcher">
  <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
  <method name="RegisterStatusNotifierHost"><arg type="s" direction="in"/></method>
  <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
  <property name="ProtocolVersion" type="i" access="read"/>
  <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
 </interface>
</node>"""


def tray_watcher() -> None:
    from jeepney import DBusAddress, HeaderFields, MessageType, new_method_call, new_method_return
    from jeepney.bus_messages import message_bus
    from jeepney.io.blocking import open_dbus_connection

    connection = open_dbus_connection(bus="SESSION")
    reply = connection.send_and_get_reply(message_bus.RequestName("org.kde.StatusNotifierWatcher", 4))
    assert reply.body == (1,), reply.body
    print("ready", flush=True)
    values = {"IsStatusNotifierHostRegistered": ("b", True), "ProtocolVersion": ("i", 0),
              "RegisteredStatusNotifierItems": ("as", [])}
    pending: dict[int, str] = {}  # our GetAll calls: serial -> the item's bus name

    def call(name: str, path: str, interface: str, method: str, signature: str, body: tuple) -> int:
        serial = next(connection.outgoing_serial)
        target = DBusAddress(path, bus_name=name, interface=interface)
        connection.send(new_method_call(target, method, signature, body), serial=serial)
        return serial

    while True:
        message = connection.receive()
        if message.header.message_type == MessageType.method_return:
            name = pending.pop(message.header.fields.get(HeaderFields.reply_serial), None)
            if name:
                menu = message.body[0].get("Menu", ("o", "/MenuBar"))[1]
                call(name, menu, "com.canonical.dbusmenu", "GetLayout", "iias", (0, -1, []))
                print("read", name, len(message.body[0]), flush=True)
            continue
        if message.header.message_type != MessageType.method_call:
            continue
        member = message.header.fields.get(HeaderFields.member)
        if member == "Introspect":
            answer = new_method_return(message, "s", (WATCHER_XML,))
        elif member == "Get":
            answer = new_method_return(message, "v", (values[message.body[1]],))
        elif member == "GetAll":
            answer = new_method_return(message, "a{sv}", (values,))
        else:
            answer = new_method_return(message)
        if not message.header.flags & 1:
            connection.send(answer)
        if member == "RegisterStatusNotifierItem":
            item = message.body[0]
            name, path = (message.header.fields[HeaderFields.sender], item) if item.startswith("/") \
                else (item, "/StatusNotifierItem")
            print("registered", item, flush=True)
            serial = call(name, path, "org.freedesktop.DBus.Properties", "GetAll", "s",
                          ("org.kde.StatusNotifierItem",))
            pending[serial] = name


# --- readings -------------------------------------------------------------------
def belongs(exe: str, prefixes: list[str]) -> bool:
    return any(os.path.normcase(exe).startswith(os.path.normcase(p)) for p in prefixes)


def app_processes(prefixes: list[str]) -> list[psutil.Process]:
    found = []
    for process in psutil.process_iter():
        try:
            if process.pid != os.getpid() and belongs(process.exe(), prefixes):
                found.append(process)
        except (psutil.Error, OSError):
            continue
    return found


def reading(prefixes: list[str]) -> dict:
    rss = private = pss = 0
    names = []
    for process in app_processes(prefixes):
        try:
            info = process.memory_full_info()
            names.append(Path(process.exe()).name)
        except (psutil.Error, OSError):
            continue
        rss += info.rss
        private += info.uss
        pss += getattr(info, "pss", 0)
    return {"rss": rss / MB, "private": private / MB, "pss": pss / MB, "processes": sorted(names)}


class Counters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t)
        for name in ("peak_working_set", "working_set", "peak_paged", "paged",
                     "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
    ]


def peak_working_set(process: subprocess.Popen) -> int:
    counters = Counters(cb=ctypes.sizeof(Counters))
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    handle = int(process._handle)  # still open after the process has ended
    if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak_working_set


def close_windows(pids: set[int]) -> int:
    """Ask the visible windows of these processes to close, as a title bar does."""
    sent = []
    if WINDOWS:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

        def each(hwnd, _):
            pid = ctypes.c_uint32()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids and user32.IsWindowVisible(hwnd):
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                sent.append(hwnd)
            return 1

        user32.EnumWindows.argtypes = [callback, ctypes.c_void_p]
        user32.EnumWindows(callback(each), None)
        return len(sent)

    from Xlib import X, display, protocol

    screen = display.Display()
    pid_atom, protocols, delete = (screen.intern_atom(name) for name in
                                   ("_NET_WM_PID", "WM_PROTOCOLS", "WM_DELETE_WINDOW"))
    for window in screen.screen().root.query_tree().children:
        try:
            owner = window.get_full_property(pid_atom, X.AnyPropertyType)
            if owner is None or owner.value[0] not in pids or window.get_attributes().map_state != X.IsViewable:
                continue
        except Exception:  # it went away while being looked at
            continue
        event = protocol.event.ClientMessage(
            window=window, client_type=protocols, data=(32, [delete, X.CurrentTime, 0, 0, 0]))
        window.send_event(event, event_mask=X.NoEventMask)
        sent.append(window)
    screen.close()
    return len(sent)


# --- scenarios ------------------------------------------------------------------
class Bench:
    def __init__(self, app: str, env: dict, config: Path, ids: list[str], extra: list[str], log):
        self.app, self.env, self.config, self.ids, self.log = str(Path(app).resolve()), env, config, ids, log
        # Windows: the install folder.  Linux: the AppImage, its mount, the copied agent.
        self.prefixes = [str(Path(self.app).parent) + os.sep] if WINDOWS else [self.app, *extra]

    def settings(self) -> dict:
        return json.loads((self.config / "settings.json").read_text(encoding="utf-8"))

    def reset(self) -> float:
        now = time.time()
        (self.config / "settings.json").write_text(json.dumps({
            "triggers_migrated": True, "shuffle_triggers": ["timer"], "interval_minutes": 1,
            "close_behavior": "tray", "language": "en", "blz_guide_seen": True,
            "random_included": self.ids, "random_included_initialized": True,
            "last_random_at": now - 30,
        }), encoding="utf-8")
        return now

    def launch(self, *args: str) -> subprocess.Popen:
        options = {"env": self.env, "stdin": subprocess.DEVNULL, "stdout": self.log, "stderr": self.log}
        if not WINDOWS:
            options["start_new_session"] = True
        return subprocess.Popen([self.app, *args], **options)

    def quit(self) -> None:
        self.launch("--quit").wait(90)
        deadline = time.monotonic() + 30
        while left := app_processes(self.prefixes):
            if time.monotonic() > deadline:
                print("did not quit:", [p.name() for p in left], file=self.log, flush=True)
                for process in left:
                    process.kill()
            time.sleep(0.5)

    def background(self) -> dict:
        started = self.reset()
        self.launch("--background")
        time.sleep(BACKGROUND_SECONDS)
        result = reading(self.prefixes)
        result["changed"] = self.settings()["last_random_at"] > started
        self.quit()
        return result

    def window(self) -> tuple[dict, dict]:
        """The window open, then closed to the tray by its close button."""
        started = self.reset()
        self.launch()
        time.sleep(WINDOW_SECONDS)
        opened = reading(self.prefixes)
        asked = close_windows({process.pid for process in app_processes(self.prefixes)})
        time.sleep(CLOSED_SECONDS)
        closed = reading(self.prefixes)
        closed["windows_closed"] = asked
        closed["changed"] = self.settings()["last_random_at"] > started
        self.quit()
        return opened, closed

    def change(self) -> dict:
        """One change by the command line with nothing running (the agent's way)."""
        before = self.reset() - 30
        started = time.monotonic()
        process = self.launch("--shuffle-force")
        root = psutil.Process(process.pid)
        peak = 0
        while process.poll() is None:
            total = 0
            try:
                for member in [root, *root.children(recursive=True)]:
                    total += member.memory_info().rss
            except psutil.Error:
                pass
            peak = max(peak, total)
            time.sleep(0.002)
        seconds = time.monotonic() - started
        if WINDOWS:
            peak = peak_working_set(process)
        return {"peak": peak / MB, "seconds": seconds, "code": process.returncode,
                "changed": self.settings()["last_random_at"] > before + 1}


def median(runs: list[dict], key: str) -> float:
    return statistics.median(run[key] for run in runs)


def main() -> None:
    builds = dict(argument.split("=", 1) for argument in sys.argv[1:])
    work = Path(tempfile.mkdtemp(prefix="measure-")).resolve()
    env = dict(os.environ)
    env.pop("APPIMAGE_EXTRACT_AND_RUN", None)
    watcher = None
    extra: list[str] = []
    if WINDOWS:
        for name, folder in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local")):
            env[name] = str(work / folder)
            (work / folder).mkdir()
    else:
        for name, folder in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                             ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "run")):
            env[name] = str(work / folder)
            (work / folder).mkdir(mode=0o700)
        env.update(XDG_CURRENT_DESKTOP="KDE", XDG_SESSION_TYPE="x11")
        extra = ["/tmp/.mount_", str(work / "data" / "cursor-shuffle") + os.sep]
        watcher_log = work / "watcher.log"
        watcher = subprocess.Popen([sys.executable, __file__, "watcher"], env=env,
                                   stdout=watcher_log.open("w"), stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 20
        while "ready" not in watcher_log.read_text():
            assert watcher.poll() is None and time.monotonic() < deadline, watcher_log.read_text()
            time.sleep(0.1)

    made = subprocess.run(
        [sys.executable, __file__, "library", str(work / "packs")],
        env={**env, "PYTHONPATH": str(ROOT), "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=600,
    )
    print(made.stdout, made.stderr, sep="\n")
    made.check_returncode()
    library = json.loads(made.stdout.strip().splitlines()[-1])
    config = Path(library["config"])
    config.mkdir(parents=True, exist_ok=True)
    assert len(library["ids"]) == THEMES, library

    keys = ("login", "open", "closed", "change")
    results: dict = {label: {key: [] for key in keys} for label in builds}
    log_path = work / "app.log"
    LOGS.extend([log_path, config / "agent.log", work / "watcher.log"])
    with log_path.open("w") as log:
        for repeat in range(REPEATS):
            for label, app in builds.items():
                bench = Bench(app, env, config, library["ids"], extra, log)
                for scenario in ("background", "window", "change"):
                    if scenario == "background":
                        found = {"login": bench.background()}
                    elif scenario == "window":
                        found = dict(zip(("open", "closed"), bench.window()))
                    else:
                        found = {"change": bench.change()}
                    for key, result in found.items():
                        results[label][key].append(result)
                        print(repeat, label, key, json.dumps(result), flush=True)

    if watcher:
        watcher.kill()

    system = f"{platform.system()} {platform.release()} ({platform.version()})"
    lines = [f"RAM, {system}, {library['all']} themes, median of {REPEATS}",
             "build | scenario | resident MB | private MB | PSS MB | processes"]
    titles = {"login": "started at login", "open": "window open", "closed": "window closed to tray"}
    for label, scenarios in results.items():
        for key, title in titles.items():
            runs = scenarios[key]
            names = sorted({", ".join(run["processes"]) for run in runs})
            lines.append(f"{label} | {title} | {median(runs, 'rss'):.2f} | {median(runs, 'private'):.2f} "
                         f"| {median(runs, 'pss'):.2f} | {' / '.join(names)}")
        runs = scenarios["change"]
        lines.append(f"{label} | one change (peak) | {median(runs, 'peak'):.1f} | | | "
                     f"{median(runs, 'seconds'):.2f} s, exit {sorted({r['code'] for r in runs})}")
    for label, scenarios in results.items():
        lines.append(f"{label}: changes happened "
                     f"{[r['changed'] for k in ('login', 'closed', 'change') for r in scenarios[k]]}, "
                     f"windows closed {[r['windows_closed'] for r in scenarios['closed']]}")
    annotate("notice", "RAM table", "\n".join(lines))
    annotate("notice", "RAM readings", json.dumps(results, separators=(",", ":")))
    annotate("notice", "logs", "\n".join(f"----- {path.name}\n{tail(path, 25)}" for path in LOGS))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1] == "library":
        make_library(Path(sys.argv[2]))
    elif sys.argv[1] == "watcher":
        tray_watcher()
    elif sys.argv[1] == "annotate":
        annotate("error", "step failed", tail(Path(sys.argv[2]), 80))
    else:
        try:
            main()
        except BaseException:
            annotate("error", "measure failed", traceback.format_exc()[-4000:] + "\n"
                     + "\n".join(f"----- {path.name}\n{tail(path)}" for path in LOGS))
            raise
