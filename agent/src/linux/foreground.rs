//! The focused app's stable id, mirroring `LinuxBackend.foreground_app_id`:
//! Hyprland answers via `hyprctl`; X11 via `XGetInputFocus` +
//! `XGetWMClass`. Other Wayland desktops expose no focused-window API to an
//! unprivileged process, so they return `None` and per-app rules stay
//! dormant there.

use std::ffi::{c_char, c_int, c_void, CStr};
use std::process::{Command, Stdio};

use crate::json;

type Display = *mut c_void;
type Window = u64;

#[link(name = "X11")]
extern "C" {
    fn XOpenDisplay(display_name: *const c_char) -> Display;
    fn XCloseDisplay(display: Display) -> c_int;
    fn XGetInputFocus(display: Display, focus_return: *mut Window, revert_to: *mut c_int) -> c_int;
    fn XGetWMClass(
        display: Display,
        window: Window,
        res_name: *mut *mut c_char,
        res_class: *mut *mut c_char,
    ) -> c_int;
    fn XFree(data: *mut c_void) -> c_int;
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
    // SAFETY: `XOpenDisplay` takes a name or NULL; the display is closed
    // before this returns on every path below.
    let display = unsafe { XOpenDisplay(std::ptr::null()) };
    if display.is_null() {
        return None;
    }
    let result = x11_class_on(display);
    // SAFETY: the display opened above.
    unsafe { XCloseDisplay(display) };
    result
}

fn x11_class_on(display: Display) -> Option<String> {
    let mut focus: Window = 0;
    let mut revert = 0;
    // SAFETY: `display` is open; both pointers name writable locals.
    let ok = unsafe { XGetInputFocus(display, &mut focus, &mut revert) } != 0;
    if !ok || focus == 0 {
        return None;
    }
    let mut res_name: *mut c_char = std::ptr::null_mut();
    let mut res_class: *mut c_char = std::ptr::null_mut();
    // SAFETY: `display` is open; both pointers name writable locals.
    let ok = unsafe { XGetWMClass(display, focus, &mut res_name, &mut res_class) } != 0;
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
            XFree(res_name.cast());
        }
        if !res_class.is_null() {
            XFree(res_class.cast());
        }
    }
    text
}

/// The focused app's id, lower-cased; `None` when the session cannot say.
pub fn foreground_app_id() -> Option<String> {
    hyprland_class().or_else(x11_class)
}
