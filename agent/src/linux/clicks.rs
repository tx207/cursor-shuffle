//! Global mouse clicks on X11, by polling the button mask like the window does.
//! libX11 is loaded only while the clicks trigger is on.

use std::ffi::{c_char, c_int, c_uint, c_ulong, c_void};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use crate::Event;

const BUTTONS: c_uint = 0x100 | 0x200 | 0x400 | 0x800 | 0x1000; // Button1..5 masks
const POLL: Duration = Duration::from_millis(25);

#[link(name = "dl")]
extern "C" {
    fn dlopen(name: *const c_char, flags: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
}
const RTLD_NOW: c_int = 2;

type OpenDisplay = unsafe extern "C" fn(*const c_char) -> *mut c_void;
type RootWindow = unsafe extern "C" fn(*mut c_void) -> c_ulong;
type QueryPointer = unsafe extern "C" fn(
    *mut c_void,
    c_ulong,
    *mut c_ulong,
    *mut c_ulong,
    *mut c_int,
    *mut c_int,
    *mut c_int,
    *mut c_int,
    *mut c_uint,
) -> c_int;
type CloseDisplay = unsafe extern "C" fn(*mut c_void) -> c_int;

struct X11 {
    open: OpenDisplay,
    root: RootWindow,
    query: QueryPointer,
    close: CloseDisplay,
}

impl X11 {
    fn load() -> Option<X11> {
        // SAFETY: the symbol names and signatures are those of Xlib.
        unsafe {
            let library = dlopen(c"libX11.so.6".as_ptr(), RTLD_NOW);
            if library.is_null() {
                return None;
            }
            macro_rules! symbol {
                ($name:expr, $type:ty) => {{
                    let pointer = dlsym(library, $name.as_ptr());
                    if pointer.is_null() {
                        return None;
                    }
                    std::mem::transmute::<*mut c_void, $type>(pointer)
                }};
            }
            Some(X11 {
                open: symbol!(c"XOpenDisplay", OpenDisplay),
                root: symbol!(c"XDefaultRootWindow", RootWindow),
                query: symbol!(c"XQueryPointer", QueryPointer),
                close: symbol!(c"XCloseDisplay", CloseDisplay),
            })
        }
    }
}

/// A polling thread that stops when this is dropped.
pub struct Listener {
    stop: Arc<AtomicBool>,
}

impl Listener {
    pub fn start(events: Sender<Event>) -> Option<Listener> {
        let x11 = X11::load()?;
        let stop = Arc::new(AtomicBool::new(false));
        let stopped = stop.clone();
        let (ready, opened) = mpsc::channel();
        thread::Builder::new()
            .name("clicks".into())
            .spawn(move || {
                // SAFETY: the display is used by this thread only, between
                // XOpenDisplay and XCloseDisplay.
                unsafe {
                    let display = (x11.open)(std::ptr::null());
                    let _ = ready.send(!display.is_null());
                    if display.is_null() {
                        return;
                    }
                    let root = (x11.root)(display);
                    // Prime from the first query: ignore a button already held
                    // at startup, but do not discard the first fresh press when
                    // the mouse is initially released.
                    let mut previous = None;
                    while !stopped.load(Ordering::Relaxed) {
                        let (mut root_out, mut child) = (0, 0);
                        let (mut x, mut y, mut window_x, mut window_y) = (0, 0, 0, 0);
                        let mut mask = 0;
                        if (x11.query)(
                            display,
                            root,
                            &mut root_out,
                            &mut child,
                            &mut x,
                            &mut y,
                            &mut window_x,
                            &mut window_y,
                            &mut mask,
                        ) != 0
                        {
                            let down = mask & BUTTONS;
                            if let Some(was_down) = previous {
                                if down & !was_down != 0
                                    && events.send(Event::Click).is_err()
                                {
                                    break;
                                }
                            }
                            previous = Some(down);
                        }
                        thread::sleep(POLL);
                    }
                    (x11.close)(display);
                }
            })
            .ok()?;
        opened.recv().unwrap_or(false).then_some(Listener { stop })
    }
}

impl Drop for Listener {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}
