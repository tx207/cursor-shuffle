//! Linux: SNI tray, a Unix socket for commands, idle time and X11 clicks.

mod clicks;
mod foreground;
mod pointer_gestures;
mod tray;
mod wayland_gestures;

use std::ffi::{c_char, c_int, c_long};
use std::fs::File;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::{UnixListener, UnixStream};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, Sender};
use std::thread;
use std::time::{Duration, Instant};

use crate::dbus::{Bus, Message, Value};
use crate::scheduler::LocalTime;
use crate::{Action, Event, View};

#[repr(C)]
struct Tm {
    sec: c_int,
    min: c_int,
    hour: c_int,
    mday: c_int,
    mon: c_int,
    year: c_int,
    wday: c_int,
    yday: c_int,
    isdst: c_int,
    gmtoff: c_long,
    zone: *const c_char,
}

extern "C" {
    fn time(out: *mut c_long) -> c_long;
    fn localtime_r(time: *const c_long, out: *mut Tm) -> *mut Tm;
    fn getuid() -> u32;
    fn flock(fd: c_int, operation: c_int) -> c_int;
    fn kill(pid: c_int, signal: c_int) -> c_int;
}

const LOCK_EX_NB: c_int = 2 | 4;
const SIGKILL: c_int = 9;

/// Only Windows has a display language besides the locale variables.
pub fn system_is_vietnamese() -> bool {
    false
}

/// Automatic background update checks: off inside Flatpak, where Flathub
/// ships the updates (and the sandbox has no network); on for the AppImage
/// and source runs on Linux, as on Windows.
pub fn update_checks_enabled() -> bool {
    !(std::env::var_os("FLATPAK_ID").is_some() || Path::new("/.flatpak-info").exists())
}

pub fn local_time() -> LocalTime {
    // SAFETY: both functions only write to the values passed to them.
    let tm = unsafe {
        let mut tm: Tm = std::mem::zeroed();
        let now = time(std::ptr::null_mut());
        if localtime_r(&now, &mut tm).is_null() {
            return LocalTime::default();
        }
        tm
    };
    LocalTime {
        year: tm.year + 1900,
        month: tm.mon as u32 + 1,
        day: tm.mday as u32,
        hour: tm.hour as u32,
        minute: tm.min as u32,
        second: tm.sec as u32,
    }
}

fn uid() -> u32 {
    // SAFETY: no arguments, cannot fail.
    unsafe { getuid() }
}

/// Children get their own process group, so a stuck one can be ended together
/// with the desktop tools it started.
pub fn prepare_change(command: &mut Command) {
    detach(command);
    // The AppImage launcher skips its menu-entry upkeep for these.
    command.env("CURSOR_SHUFFLE_FROM_AGENT", "1");
}

pub fn detach(command: &mut Command) {
    command.process_group(0);
    command.env("PYINSTALLER_RESET_ENVIRONMENT", "1");
}

pub fn kill_tree(child: &mut Child) {
    // SAFETY: a negative pid addresses the group made by `prepare_change`.
    unsafe {
        kill(-(child.id() as c_int), SIGKILL);
    }
    let _ = child.kill();
}

pub fn allow_foreground() {}

/// Start system-wide pointer gestures. X11 keeps its native XFixes
/// backend; GNOME Wayland uses AT-SPI for typing events and the Shell bridge
/// for pointer visibility. Other Wayland compositors remain unsupported.
pub fn spawn_gestures(
    config: std::sync::Arc<crate::gestures::GestureConfig>,
) -> Option<std::thread::JoinHandle<()>> {
    let wayland =
        env_lower("XDG_SESSION_TYPE") == "wayland" || !env_lower("WAYLAND_DISPLAY").is_empty();
    if !wayland {
        return pointer_gestures::spawn(config);
    }

    let desktop = env_lower("XDG_CURRENT_DESKTOP") + " " + &env_lower("DESKTOP_SESSION");
    if desktop.contains("gnome") {
        wayland_gestures::spawn(config)
    } else {
        eprintln!("system-wide typing gestures are not supported on this Wayland compositor");
        None
    }
}

/// The command socket; holding it makes this the only agent of the session.
pub struct Endpoint {
    path: PathBuf,
    _lock: File,
}

impl Endpoint {
    /// `Ok(None)` when another agent already holds it.
    pub fn listen(path: &Path, events: Sender<Event>) -> io::Result<Option<Endpoint>> {
        let path = path.to_owned();
        let lock = File::options()
            .create(true)
            .append(true)
            .open(path.with_extension("lock"))?;
        // SAFETY: flock only reads the descriptor, which stays open in `_lock`.
        if unsafe { flock(lock.as_raw_fd(), LOCK_EX_NB) } != 0 {
            return Ok(None);
        }
        // We hold the lock, so a socket left here belongs to nobody.
        let _ = std::fs::remove_file(&path);
        let listener = UnixListener::bind(&path)?;
        thread::Builder::new()
            .name("control".into())
            .spawn(move || {
                for stream in listener.incoming().flatten() {
                    if serve(stream, &events).is_err() {
                        continue;
                    }
                }
            })?;
        Ok(Some(Endpoint { path, _lock: lock }))
    }

    pub fn close(&self) {
        let _ = std::fs::remove_file(&self.path);
    }
}

/// One request line, one reply line.
fn serve(mut stream: UnixStream, events: &Sender<Event>) -> io::Result<()> {
    stream.set_read_timeout(Some(Duration::from_secs(1)))?;
    stream.set_write_timeout(Some(Duration::from_secs(1)))?;
    let mut command = String::new();
    BufReader::new((&stream).take(256)).read_line(&mut command)?;
    let (reply, answer) = mpsc::channel();
    // Dropped on return, which tells the main loop that the reply is out.
    let (_written, wait_written) = mpsc::channel();
    let request = Event::Control {
        command,
        reply,
        written: wait_written,
    };
    if events.send(request).is_ok() {
        if let Ok(answer) = answer.recv_timeout(Duration::from_secs(5)) {
            writeln!(stream, "{answer}")?;
        }
    }
    Ok(())
}

/// The parts of the desktop session the agent talks to.
pub struct Desktop {
    tray: Option<tray::Tray>,
    events: Sender<Event>,
    clicks: Option<clicks::Listener>,
    clicks_failed: bool,
    gnome: bool,
    wayland: bool,
}

fn env_lower(name: &str) -> String {
    std::env::var(name).unwrap_or_default().to_lowercase()
}

/// Whether a panel that shows tray icons is (or soon gets) on the session bus.
pub fn tray_available(wait: Duration) -> bool {
    let Ok(mut bus) = session_bus(|_| {}) else {
        return false;
    };
    let deadline = Instant::now() + wait;
    loop {
        if tray::host_present(&mut bus) {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        thread::sleep(Duration::from_millis(200));
    }
}

fn session_bus(incoming: impl Fn(Option<Message>) + Send + 'static) -> io::Result<Bus> {
    let address = std::env::var("DBUS_SESSION_BUS_ADDRESS")
        .ok()
        .filter(|a| !a.is_empty())
        .or_else(|| {
            let runtime = std::env::var("XDG_RUNTIME_DIR").ok()?;
            Some(format!("unix:path={runtime}/bus"))
        })
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "no session bus"))?;
    Bus::connect(&address, uid(), incoming)
}

impl Desktop {
    pub fn new(events: Sender<Event>, icon_roots: Vec<PathBuf>) -> Desktop {
        let to_main = events.clone();
        let bus = session_bus(move |message| {
            let _ = to_main.send(Event::Bus(message.map(Box::new)));
        });
        let tray = match bus {
            Ok(bus) => Some(tray::Tray::new(bus, icon_roots)),
            Err(e) => {
                eprintln!("no tray: {e}");
                None
            }
        };
        let desktop = env_lower("XDG_CURRENT_DESKTOP") + " " + &env_lower("DESKTOP_SESSION");
        Desktop {
            tray,
            events,
            clicks: None,
            clicks_failed: false,
            gnome: desktop.contains("gnome"),
            wayland: env_lower("XDG_SESSION_TYPE") == "wayland"
                || !env_lower("WAYLAND_DISPLAY").is_empty(),
        }
    }

    pub fn show(&mut self, view: View) {
        if let Some(tray) = &mut self.tray {
            tray.show(view);
        }
    }

    pub fn handle(&mut self, message: Message) -> Option<Action> {
        self.tray.as_mut()?.handle(message)
    }

    /// Whether a panel is there to show the icon.
    pub fn has_tray(&self) -> bool {
        self.tray.as_ref().is_some_and(tray::Tray::has_host)
    }

    /// The update notification: a desktop notification whose click opens
    /// the update prompt (Flatpak never gets here — its checks are off).
    pub fn notify_update(&mut self, title: &str, body: &str) -> bool {
        self.tray
            .as_mut()
            .is_some_and(|tray| tray.notify(title, body))
    }

    /// GNOME reports idle time over D-Bus on both session types; `xprintidle`
    /// only sees X11 input, so it is not asked under Wayland.
    pub fn idle_seconds(&mut self) -> Option<f64> {
        if self.gnome {
            if let Some(tray) = &mut self.tray {
                let reply = tray.bus.call(Message::call(
                    "org.gnome.Mutter.IdleMonitor",
                    "/org/gnome/Mutter/IdleMonitor/Core",
                    "org.gnome.Mutter.IdleMonitor",
                    "GetIdletime",
                ));
                if let Ok([Value::U64(ms)]) = reply.as_deref() {
                    return Some(*ms as f64 / 1000.0);
                }
            }
        }
        if self.wayland {
            return None;
        }
        let output = Command::new("xprintidle")
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .output()
            .ok()?;
        let ms: f64 = String::from_utf8_lossy(&output.stdout)
            .trim()
            .parse()
            .ok()?;
        output.status.success().then_some(ms.max(0.0) / 1000.0)
    }

    /// The focused app, for per-app cursor rules; `None` on Wayland desktops
    /// without a focused-window API, where the rules stay dormant.
    pub fn foreground_app_id(&self) -> Option<String> {
        foreground::foreground_app_id()
    }

    /// Hotkeys are the desktop's own keybindings on Linux (GNOME custom
    /// keybindings run the app's CLI), so there is nothing to register here.
    pub fn sync_hotkeys(&mut self, _bindings: &[crate::hotkeys::HotkeyBinding]) {}

    /// Global clicks can only be seen on X11.  XWayland is not a substitute:
    /// X11 clients are isolated from native Wayland clients, so enabling the
    /// listener merely because `DISPLAY` exists would miss desktop input.
    pub fn listen_for_clicks(&mut self, wanted: bool) {
        if !wanted {
            self.clicks = None;
            self.clicks_failed = false;
        } else if self.clicks.is_none() && !self.clicks_failed && !self.wayland {
            self.clicks = clicks::Listener::start(self.events.clone());
            self.clicks_failed = self.clicks.is_none();
        }
    }
}
