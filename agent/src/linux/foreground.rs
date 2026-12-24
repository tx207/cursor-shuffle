//! The focused app's stable id, mirroring `LinuxBackend.foreground_app_id`:
//! Hyprland answers via `hyprctl`; X11 via `XGetInputFocus` +
//! `XGetWMClass`. Other Wayland desktops expose no focused-window API to an
//! unprivileged process, so they return `None` and per-app rules stay
//! dormant there.
//!
//! libX11 is dlopened only while per-app rules are active, like the click
//! listener in `clicks.rs`, so the agent builds and runs without it present.

use std::ffi::{c_char, c_int, c_void, CStr};
use std::process::{Command, Stdio};

use crate::json;

type Display = *mut c_void;
type Window = u64;

#[link(name = "dl")]
extern "C" {
    fn dlopen(name: *const c_char, flags: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    fn dlclose(handle: *mut c_void) -> c_int;
}
const RTLD_NOW: c_int = 2;

type OpenDisplay = unsafe extern "C" fn(*const c_char) -> Display;
type CloseDisplay = unsafe extern "C" fn(Display) -> c_int;
type GetInputFocus = unsafe extern "C" fn(Display, *mut Window, *mut c_int) -> c_int;
type GetWmClass =
    unsafe extern "C" fn(Display, Window, *mut *mut c_char, *mut *mut c_char) -> c_int;
type Free = unsafe extern "C" fn(*mut c_void) -> c_int;

struct X11 {
    library: *mut c_void,
    open: OpenDisplay,
    close: CloseDisplay,
    get_input_focus: GetInputFocus,
    get_wm_class: GetWmClass,
    free: Free,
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
                library,
                open: symbol!(c"XOpenDisplay", OpenDisplay),
                close: symbol!(c"XCloseDisplay", CloseDisplay),
                get_input_focus: symbol!(c"XGetInputFocus", GetInputFocus),
                get_wm_class: symbol!(c"XGetWMClass", GetWmClass),
                free: symbol!(c"XFree", Free),
            })
        }
    }
}

/// Hyprland's active window class, lower-cased, when its socket is present.
fn hyprland_class() -> Option<String> {
    if std::env::var_os("HYPRLAND_INSTANCE_SIGNATURE").is_none_or(|value| value.is_empty()) {
        return None;
    }
    let output = Command::new("hyprctl")
        .args(["activewindow", "-j"])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    let text = String::from_utf8(output.stdout).ok()?;
    let data = json::parse(text.trim()).ok()?;
    let class = data.get("class")?.as_str()?.trim();
    (!class.is_empty()).then(|| class.to_lowercase())
}

fn x11_class() -> Option<String> {
    if std::env::var_os("DISPLAY").is_none_or(|value| value.is_empty()) {
        return None;
    }
    let x11 = X11::load()?;
    // SAFETY: `XOpenDisplay` takes a name or NULL; the display is closed
    // before this returns on every path below.
    let display = unsafe { (x11.open)(std::ptr::null()) };
    let result = if display.is_null() {
        None
    } else {
        let found = x11_class_on(&x11, display);
        // SAFETY: the display opened above.
        unsafe { (x11.close)(display) };
        found
    };
    // SAFETY: the library loaded above; its symbols are no longer used.
    unsafe { dlclose(x11.library) };
    result
}

fn x11_class_on(x11: &X11, display: Display) -> Option<String> {
    let mut focus: Window = 0;
    let mut revert = 0;
    // SAFETY: `display` is open; both pointers name writable locals.
    let ok = unsafe { (x11.get_input_focus)(display, &mut focus, &mut revert) } != 0;
    if !ok || focus == 0 {
        return None;
    }
    let mut res_name: *mut c_char = std::ptr::null_mut();
    let mut res_class: *mut c_char = std::ptr::null_mut();
    // SAFETY: `display` is open; both pointers name writable locals.
    let ok = unsafe { (x11.get_wm_class)(display, focus, &mut res_name, &mut res_class) } != 0;
    if !ok {
        return None;
    }
    let text = [res_class, res_name]
        .into_iter()
        .filter(|ptr| !ptr.is_null())
        .find_map(|ptr| {
            // SAFETY: XGetWMClass allocated both strings; they are freed
            // below, after the copy.
            let c_string = unsafe { CStr::from_ptr(ptr) };
            let bytes = c_string.to_bytes();
            let text = std::str::from_utf8(bytes).ok()?.trim();
            (!text.is_empty()).then(|| text.to_lowercase())
        });
    // SAFETY: both strings were allocated by XGetWMClass.
    unsafe {
        if !res_name.is_null() {
            (x11.free)(res_name.cast());
        }
        if !res_class.is_null() {
            (x11.free)(res_class.cast());
        }
    }
    text
}

/// The focused app's id, lower-cased; `None` when the session cannot say.
pub fn foreground_app_id() -> Option<String> {
    hyprland_class().or_else(x11_class)
}
