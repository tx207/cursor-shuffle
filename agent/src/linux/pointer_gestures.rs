//! System-wide pointer gestures on X11: hide while typing, enlarge on shake.
//!
//! The pointer position is read with `XQueryPointer` and typing edges with
//! `XQueryKeymap` (no XRecord, no key grabs). Hiding uses XFixes; enlarging
//! fetches the current cursor image with XFixes, scales it, and sets it back
//! on the root window, restoring the fetched image afterwards. libX11 and
//! libXfixes are dlopened like in `foreground.rs`, so a missing library
//! simply leaves the gestures dormant. Wayland compositors expose neither a
//! global pointer position nor a cursor image to unprivileged clients, so
//! the gestures stay off there (the window still offers them).

use std::ffi::{c_char, c_int, c_uchar, c_uint, c_void};
use std::sync::Arc;
use std::thread::JoinHandle;

use crate::gestures::{
    scale_argb_nearest, DesiredCursor, GestureConfig, GesturePlatform, SHAKE_TARGET_PX,
};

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
type RootWindowFn = unsafe extern "C" fn(Display, c_int) -> Window;
type QueryPointer = unsafe extern "C" fn(
    Display,
    Window,
    *mut Window,
    *mut Window,
    *mut c_int,
    *mut c_int,
    *mut c_int,
    *mut c_int,
    *mut c_uint,
) -> c_int;
type QueryKeymap = unsafe extern "C" fn(Display, *mut c_char) -> c_int;
type KeysymToKeycode = unsafe extern "C" fn(Display, u64) -> c_uchar;
type QueryExtension = unsafe extern "C" fn(Display, *mut c_int, *mut c_int) -> c_int;
type GetCursorImage = unsafe extern "C" fn(Display) -> *mut CursorImage;
type SetCursorImage = unsafe extern "C" fn(Display, *const CursorImage);
type DestroyCursorImage = unsafe extern "C" fn(Display, *mut CursorImage);
type HideShowCursor = unsafe extern "C" fn(Display, Window);

/// The `XFixesCursorImage` from <X11/extensions/Xfixes.h>: `x`/`y` are the
/// cursor position in a fetched image (the hotspot for one being set),
/// `xhot`/`yhot` the hotspot, and `pixels` one `unsigned long` per pixel —
/// 32-bit ARGB in the low half on LP64, as libXfixes reads and writes them
/// with `Data32`/`_XRead32`. The trailing fields are the version >= 2 ones.
#[repr(C)]
#[allow(dead_code)] // full libXfixes layout; only some fields are read back
struct CursorImage {
    x: i16,
    y: i16,
    width: u16,
    height: u16,
    xhot: u16,
    yhot: u16,
    cursor_serial: std::ffi::c_ulong,
    pixels: *mut std::ffi::c_ulong,
    atom: std::ffi::c_ulong,
    name: *const c_char,
}

struct X11 {
    library: *mut c_void,
    open_display: OpenDisplay,
    close_display: CloseDisplay,
    root_window: RootWindowFn,
    query_pointer: QueryPointer,
    query_keymap: QueryKeymap,
    keysym_to_keycode: KeysymToKeycode,
}

struct XFixes {
    library: *mut c_void,
    query_extension: QueryExtension,
    get_cursor_image: GetCursorImage,
    set_cursor_image: SetCursorImage,
    destroy_cursor_image: DestroyCursorImage,
    hide_cursor: HideShowCursor,
    show_cursor: HideShowCursor,
}

/// Modifier keysyms: pressing only these must not hide the pointer.
const MODIFIER_KEYSYMS: [u64; 14] = [
    0xFFE1, // Shift_L
    0xFFE2, // Shift_R
    0xFFE3, // Control_L
    0xFFE4, // Control_R
    0xFFE5, // Caps_Lock
    0xFFE7, // Meta_L
    0xFFE8, // Meta_R
    0xFFE9, // Alt_L
    0xFFEA, // Alt_R
    0xFFEB, // Super_L
    0xFFEC, // Super_R
    0xFF7F, // Num_Lock
    0xFF14, // Scroll_Lock
    0xFE03, // ISO_Level3_Shift (AltGr on many layouts)
];

#[derive(Clone)]
struct OwnedImage {
    width: u32,
    height: u32,
    hotspot_x: i16,
    hotspot_y: i16,
    pixels: Vec<u32>,
}

struct XGestures {
    x11: X11,
    fixes: XFixes,
    display: Display,
    root: Window,
    prev_keys: [u8; 32],
    modifier_keycodes: Vec<u8>,
    applied: DesiredCursor,
    original: Option<OwnedImage>,
    enlarged: Option<OwnedImage>,
}

// SAFETY: the display connection is only ever used by the gesture thread
// that owns this value; no other thread touches it.
unsafe impl Send for XGestures {}

impl XGestures {
    fn new() -> Option<XGestures> {
        if std::env::var_os("WAYLAND_DISPLAY").is_some_and(|v| !v.is_empty()) {
            return None;
        }
        // SAFETY: the symbol names and signatures are those of Xlib/XFixes.
        unsafe {
            let x11_library = dlopen(c"libX11.so.6".as_ptr(), RTLD_NOW);
            if x11_library.is_null() {
                return None;
            }
            macro_rules! symbol {
                ($lib:expr, $name:expr, $type:ty) => {{
                    let pointer = dlsym($lib, $name.as_ptr());
                    if pointer.is_null() {
                        dlclose($lib);
                        return None;
                    }
                    std::mem::transmute::<*mut c_void, $type>(pointer)
                }};
            }
            let x11 = X11 {
                library: x11_library,
                open_display: symbol!(x11_library, c"XOpenDisplay", OpenDisplay),
                close_display: symbol!(x11_library, c"XCloseDisplay", CloseDisplay),
                root_window: symbol!(x11_library, c"XRootWindow", RootWindowFn),
                query_pointer: symbol!(x11_library, c"XQueryPointer", QueryPointer),
                query_keymap: symbol!(x11_library, c"XQueryKeymap", QueryKeymap),
                keysym_to_keycode: symbol!(x11_library, c"XKeysymToKeycode", KeysymToKeycode),
            };
            let fixes_library = dlopen(c"libXfixes.so.3".as_ptr(), RTLD_NOW);
            let fixes_library = if fixes_library.is_null() {
                dlopen(c"libXfixes.so".as_ptr(), RTLD_NOW)
            } else {
                fixes_library
            };
            if fixes_library.is_null() {
                dlclose(x11_library);
                return None;
            }
            let fixes = XFixes {
                library: fixes_library,
                query_extension: symbol!(fixes_library, c"XFixesQueryExtension", QueryExtension),
                get_cursor_image: symbol!(fixes_library, c"XFixesGetCursorImage", GetCursorImage),
                set_cursor_image: symbol!(fixes_library, c"XFixesSetCursorImage", SetCursorImage),
                destroy_cursor_image: symbol!(
                    fixes_library,
                    c"XFixesDestroyCursorImage",
                    DestroyCursorImage
                ),
                hide_cursor: symbol!(fixes_library, c"XFixesHideCursor", HideShowCursor),
                show_cursor: symbol!(fixes_library, c"XFixesShowCursor", HideShowCursor),
            };
            // SAFETY: a NULL display name uses the DISPLAY environment.
            let display = (x11.open_display)(std::ptr::null());
            if display.is_null() {
                dlclose(fixes_library);
                dlclose(x11_library);
                return None;
            }
            let mut event_base = 0;
            let mut error_base = 0;
            if (fixes.query_extension)(display, &mut event_base, &mut error_base) == 0 {
                (x11.close_display)(display);
                dlclose(fixes_library);
                dlclose(x11_library);
                return None;
            }
            let root = (x11.root_window)(display, 0);
            let modifier_keycodes = MODIFIER_KEYSYMS
                .iter()
                .filter_map(|&keysym| {
                    let code = (x11.keysym_to_keycode)(display, keysym);
                    (code != 0).then_some(code)
                })
                .collect();
            let mut gestures = XGestures {
                x11,
                fixes,
                display,
                root,
                prev_keys: [0; 32],
                modifier_keycodes,
                applied: DesiredCursor::Normal,
                original: None,
                enlarged: None,
            };
            // Seed the key snapshot so keys already held are not edges.
            let mut seeded = [0u8; 32];
            gestures.query_keymap(&mut seeded);
            gestures.prev_keys = seeded;
            Some(gestures)
        }
    }

    fn query_keymap(&self, out: &mut [u8; 32]) {
        // SAFETY: `out` holds the 32 bytes XQueryKeymap writes.
        unsafe {
            (self.x11.query_keymap)(self.display, out.as_mut_ptr().cast::<c_char>());
        }
    }

    fn fetch_image(&self) -> Option<OwnedImage> {
        // SAFETY: the returned image is freed with DestroyCursorImage below.
        unsafe {
            let ptr = (self.fixes.get_cursor_image)(self.display);
            if ptr.is_null() {
                return None;
            }
            let image = &*ptr;
            let width = u32::from(image.width);
            let height = u32::from(image.height);
            let count = width as usize * height as usize;
            // One `unsigned long` per pixel, ARGB in the low 32 bits.
            let pixels = if count == 0 || image.pixels.is_null() {
                Vec::new()
            } else {
                std::slice::from_raw_parts(image.pixels, count)
                    .iter()
                    .map(|&pixel| pixel as u32)
                    .collect()
            };
            let owned = OwnedImage {
                width,
                height,
                hotspot_x: image.xhot as i16,
                hotspot_y: image.yhot as i16,
                pixels,
            };
            (self.fixes.destroy_cursor_image)(self.display, ptr);
            (!owned.pixels.is_empty()).then_some(owned)
        }
    }

    fn set_image(&self, image: &OwnedImage) {
        // libXfixes sends the pixels with Data32, one `unsigned long` each.
        let pixels: Vec<std::ffi::c_ulong> = image
            .pixels
            .iter()
            .map(|&pixel| std::ffi::c_ulong::from(pixel))
            .collect();
        let cursor = CursorImage {
            x: image.hotspot_x,
            y: image.hotspot_y,
            width: u16::try_from(image.width).unwrap_or(u16::MAX),
            height: u16::try_from(image.height).unwrap_or(u16::MAX),
            xhot: image.hotspot_x.max(0) as u16,
            yhot: image.hotspot_y.max(0) as u16,
            cursor_serial: 0,
            pixels: pixels.as_ptr().cast_mut(),
            atom: 0,
            name: std::ptr::null(),
        };
        // SAFETY: the pixel buffer outlives the call; XFixes copies it
        // into the request before returning.
        unsafe {
            (self.fixes.set_cursor_image)(self.display, &cursor);
        }
    }

    fn apply_enlarged(&mut self) {
        if self.applied == DesiredCursor::Hidden {
            // Fetching while hidden would capture the hidden (blank) image
            // and scaling that would enlarge nothing; show the pointer
            // first so the real cursor is what gets read.
            // SAFETY: the display and root window are open.
            unsafe {
                (self.fixes.show_cursor)(self.display, self.root);
            }
        }
        if self.original.is_none() {
            self.original = self.fetch_image();
        }
        let Some(original) = self.original.clone() else {
            return;
        };
        let (pixels, width, height) = scale_argb_nearest(
            &original.pixels,
            original.width,
            original.height,
            SHAKE_TARGET_PX,
        );
        if pixels.is_empty() {
            return;
        }
        let scaled = |value: i16, src: u32, dst: u32| -> i16 {
            let scaled = f64::from(value.max(0)) * f64::from(dst) / f64::from(src.max(1));
            scaled.round().clamp(0.0, f64::from(i16::MAX)) as i16
        };
        self.enlarged = Some(OwnedImage {
            width,
            height,
            hotspot_x: scaled(original.hotspot_x, original.width, width),
            hotspot_y: scaled(original.hotspot_y, original.height, height),
            pixels,
        });
        if let Some(image) = &self.enlarged {
            self.set_image(image);
        }
    }

    fn restore_image(&mut self) {
        if let Some(original) = &self.original {
            self.set_image(original);
        }
        // SAFETY: the display and root window are open for our lifetime.
        unsafe {
            (self.fixes.show_cursor)(self.display, self.root);
        }
        self.original = None;
        self.enlarged = None;
    }
}

impl GesturePlatform for XGestures {
    fn pointer_pos(&mut self) -> Option<(f64, f64)> {
        let mut root_return: Window = 0;
        let mut child_return: Window = 0;
        let (mut root_x, mut root_y) = (0, 0);
        let (mut win_x, mut win_y) = (0, 0);
        let mut mask: c_uint = 0;
        // SAFETY: every pointer names a writable local of the right type.
        let ok = unsafe {
            (self.x11.query_pointer)(
                self.display,
                self.root,
                &mut root_return,
                &mut child_return,
                &mut root_x,
                &mut root_y,
                &mut win_x,
                &mut win_y,
                &mut mask,
            )
        };
        (ok != 0).then_some((f64::from(root_x), f64::from(root_y)))
    }

    fn typing_edge(&mut self) -> bool {
        let mut curr = [0u8; 32];
        self.query_keymap(&mut curr);
        let mut edge = false;
        for (index, (&now, &before)) in curr.iter().zip(self.prev_keys.iter()).enumerate() {
            let mut newly = now & !before;
            while newly != 0 {
                let bit = newly.trailing_zeros() as usize;
                let keycode = (index * 8 + bit) as u8;
                if !self.modifier_keycodes.contains(&keycode) {
                    edge = true;
                }
                newly &= newly - 1;
            }
        }
        self.prev_keys = curr;
        edge
    }

    fn apply(&mut self, desired: DesiredCursor) {
        match desired {
            DesiredCursor::Hidden => {
                // SAFETY: the display and root window are open.
                unsafe {
                    (self.fixes.hide_cursor)(self.display, self.root);
                }
            }
            DesiredCursor::Enlarged => self.apply_enlarged(),
            DesiredCursor::Normal => self.restore_image(),
        }
        self.applied = desired;
    }

    fn restore(&mut self) {
        if self.applied != DesiredCursor::Normal {
            self.apply(DesiredCursor::Normal);
        }
    }
}

impl Drop for XGestures {
    fn drop(&mut self) {
        // The poll loop restores before stopping, but put the pointer back
        // here too so no exit path can leave it hidden or enlarged.
        if self.applied != DesiredCursor::Normal {
            self.restore_image();
        }
        // SAFETY: function pointers and the display are used for the last
        // time here, before the libraries are unloaded.
        unsafe {
            (self.x11.close_display)(self.display);
            dlclose(self.fixes.library);
            dlclose(self.x11.library);
        }
    }
}

pub fn spawn(config: Arc<GestureConfig>) -> Option<JoinHandle<()>> {
    let gestures = XGestures::new()?;
    Some(crate::gestures::spawn(gestures, config))
}
