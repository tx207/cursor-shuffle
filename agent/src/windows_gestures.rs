//! System-wide pointer gestures on Windows: hide while typing, enlarge on
//! shake. The pointer is sampled with `GetCursorPos` and typing edges with
//! `GetAsyncKeyState`, so no keyboard hook (and no message pump) is needed.
//! Hiding and enlarging replace the normal system cursor with
//! `SetSystemCursor`; restoring reloads the user's cursor scheme with
//! `SPI_SETCURSORS`, exactly what the app itself relies on after a theme
//! change.

use std::ffi::c_void;
use std::sync::Arc;
use std::thread::JoinHandle;

use crate::gestures::{
    scale_argb_nearest, DesiredCursor, GestureConfig, GesturePlatform, SHAKE_TARGET_PX,
};

type Handle = *mut c_void;

#[repr(C)]
#[derive(Clone, Copy)]
struct Point {
    x: i32,
    y: i32,
}

#[repr(C)]
#[allow(dead_code)] // the full CURSORINFO layout; only some fields are read
struct CursorInfo {
    size: u32,
    flags: u32,
    cursor: Handle,
    screen_pos: Point,
}

#[repr(C)]
struct IconInfo {
    is_icon: i32,
    x_hotspot: u32,
    y_hotspot: u32,
    mask: Handle,
    color: Handle,
}

#[repr(C)]
struct BitmapInfoHeader {
    size: u32,
    width: i32,
    height: i32,
    planes: u16,
    bit_count: u16,
    compression: u32,
    size_image: u32,
    x_per_meter: i32,
    y_per_meter: i32,
    colors_used: u32,
    colors_important: u32,
}

#[repr(C)]
#[allow(dead_code)] // the full BITMAP layout; only width/height are read
struct Bitmap {
    kind: i32,
    width: i32,
    height: i32,
    width_bytes: i32,
    planes: u16,
    bits_per_pixel: u16,
    bits: *mut c_void,
    size: usize,
    size_image: usize,
}

#[link(name = "kernel32")]
extern "system" {
    fn GetModuleHandleW(name: *const u16) -> Handle;
}

#[link(name = "user32")]
extern "system" {
    fn GetCursorPos(point: *mut Point) -> i32;
    fn GetAsyncKeyState(vk: i32) -> i16;
    fn GetCursorInfo(info: *mut CursorInfo) -> i32;
    fn GetIconInfo(icon: Handle, info: *mut IconInfo) -> i32;
    fn DrawIconEx(
        dc: Handle,
        x: i32,
        y: i32,
        icon: Handle,
        width: i32,
        height: i32,
        step: u32,
        background: Handle,
        flags: u32,
    ) -> i32;
    fn CreateCursor(
        instance: Handle,
        x_hotspot: i32,
        y_hotspot: i32,
        width: i32,
        height: i32,
        and_mask: *const u8,
        xor_mask: *const u8,
    ) -> Handle;
    fn DestroyCursor(cursor: Handle) -> i32;
    fn SetSystemCursor(cursor: Handle, id: u32) -> i32;
    fn SystemParametersInfoW(action: u32, param: u32, data: *mut c_void, flags: u32) -> i32;
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateDIBSection(
        dc: Handle,
        info: *const BitmapInfoHeader,
        usage: u32,
        bits: *mut *mut c_void,
        section: Handle,
        offset: u32,
    ) -> Handle;
    fn CreateCompatibleDC(dc: Handle) -> Handle;
    fn SelectObject(dc: Handle, object: Handle) -> Handle;
    fn DeleteDC(dc: Handle) -> i32;
    fn GetObjectW(object: Handle, size: i32, out: *mut c_void) -> i32;
    fn CreateBitmap(
        width: i32,
        height: i32,
        planes: u32,
        bit_count: u32,
        bits: *const c_void,
    ) -> Handle;
    fn CreateIconIndirect(info: *const IconInfo) -> Handle;
    fn DestroyIcon(icon: Handle) -> i32;
    fn DeleteObject(object: Handle) -> i32;
}

const OCR_NORMAL: u32 = 32512;
const SPI_SETCURSORS: u32 = 0x0057;
const DI_NORMAL: u32 = 0x0003;
const DIB_RGB_COLORS: u32 = 0;

fn is_modifier(vk: u32) -> bool {
    matches!(
        vk,
        0x10 | 0x11 | 0x12 | 0x14 | 0x5B | 0x5C | 0x90 | 0x91 | 0xA0..=0xA5
    )
}

fn dib_header(width: i32, height: i32) -> BitmapInfoHeader {
    BitmapInfoHeader {
        size: std::mem::size_of::<BitmapInfoHeader>() as u32,
        width,
        height, // negative: top-down rows, like `icon_from_pixels`
        planes: 1,
        bit_count: 32,
        compression: 0,
        size_image: 0,
        x_per_meter: 0,
        y_per_meter: 0,
        colors_used: 0,
        colors_important: 0,
    }
}

fn scaled_hotspot(value: u32, src: i32, dst: u32) -> u32 {
    if src <= 0 {
        return 0;
    }
    (f64::from(value) * f64::from(dst) / f64::from(src)).round() as u32
}

struct WinGestures {
    prev_keys: [bool; 256],
    blank_cursor: Handle,
    and_mask: Vec<u8>,
    xor_mask: Vec<u8>,
    enlarged_icon: Handle,
    applied: DesiredCursor,
}

// SAFETY: only the gesture thread ever touches these handles.
unsafe impl Send for WinGestures {}

impl WinGestures {
    fn new() -> Self {
        let mut gestures = Self {
            prev_keys: [false; 256],
            blank_cursor: std::ptr::null_mut(),
            and_mask: vec![0xFF; 32 * 4 * 32],
            xor_mask: vec![0; 32 * 4 * 32],
            enlarged_icon: std::ptr::null_mut(),
            applied: DesiredCursor::Normal,
        };
        // Seed the key snapshot so keys already held are not edges.
        gestures.typing_edge();
        gestures
    }

    fn apply_blank(&mut self) {
        // SAFETY: the masks are 32x32 (rows padded to 32 bits) and outlive
        // the call; the cursor is destroyed only after a restore.
        unsafe {
            if self.blank_cursor.is_null() {
                let instance = GetModuleHandleW(std::ptr::null());
                self.blank_cursor = CreateCursor(
                    instance,
                    0,
                    0,
                    32,
                    32,
                    self.and_mask.as_ptr(),
                    self.xor_mask.as_ptr(),
                );
            }
            if !self.blank_cursor.is_null() {
                SetSystemCursor(self.blank_cursor, OCR_NORMAL);
            }
        }
    }

    fn apply_enlarged(&mut self) {
        if self.applied == DesiredCursor::Hidden {
            // The cursor on screen is our blank one; capturing it would
            // enlarge nothing. Put the user's scheme back first so the
            // enlarged copy is drawn from their real cursor.
            self.restore_system();
        }
        let icon = self.build_enlarged();
        if icon.is_null() {
            return;
        }
        // SAFETY: `icon` was just created by us and is replaced below.
        unsafe {
            if SetSystemCursor(icon, OCR_NORMAL) != 0 {
                if !self.enlarged_icon.is_null() {
                    DestroyIcon(self.enlarged_icon);
                }
                self.enlarged_icon = icon;
            } else {
                DestroyIcon(icon);
            }
        }
    }

    /// A scaled copy of the cursor currently shown, as a new icon handle.
    fn build_enlarged(&self) -> Handle {
        // SAFETY: every buffer below is sized for the call that fills it,
        // and each owned GDI handle is released on every path.
        unsafe {
            let mut info = CursorInfo {
                size: std::mem::size_of::<CursorInfo>() as u32,
                flags: 0,
                cursor: std::ptr::null_mut(),
                screen_pos: Point { x: 0, y: 0 },
            };
            if GetCursorInfo(&mut info) == 0 || info.cursor.is_null() {
                return std::ptr::null_mut();
            }
            let mut icon_info: IconInfo = std::mem::zeroed();
            if GetIconInfo(info.cursor, &mut icon_info) == 0 {
                return std::ptr::null_mut();
            }
            let mut bitmap: Bitmap = std::mem::zeroed();
            let got = GetObjectW(
                icon_info.color,
                std::mem::size_of::<Bitmap>() as i32,
                &mut bitmap as *mut Bitmap as *mut c_void,
            );
            let (width, height) = (bitmap.width, bitmap.height);
            if got == 0 || width <= 0 || height <= 0 || icon_info.color.is_null() {
                DeleteObject(icon_info.color);
                DeleteObject(icon_info.mask);
                return std::ptr::null_mut();
            }
            let header = dib_header(width, -height);
            let mut bits: *mut c_void = std::ptr::null_mut();
            let dib = CreateDIBSection(
                std::ptr::null_mut(),
                &header,
                DIB_RGB_COLORS,
                &mut bits,
                std::ptr::null_mut(),
                0,
            );
            if dib.is_null() || bits.is_null() {
                DeleteObject(icon_info.color);
                DeleteObject(icon_info.mask);
                if !dib.is_null() {
                    DeleteObject(dib);
                }
                return std::ptr::null_mut();
            }
            let count = width as usize * height as usize;
            std::ptr::write_bytes(bits.cast::<u8>(), 0, count * 4);
            let dc = CreateCompatibleDC(std::ptr::null_mut());
            if dc.is_null() {
                DeleteObject(dib);
                DeleteObject(icon_info.color);
                DeleteObject(icon_info.mask);
                return std::ptr::null_mut();
            }
            let previous = SelectObject(dc, dib);
            DrawIconEx(
                dc,
                0,
                0,
                info.cursor,
                width,
                height,
                0,
                std::ptr::null_mut(),
                DI_NORMAL,
            );
            SelectObject(dc, previous);
            DeleteDC(dc);
            DeleteObject(icon_info.color);
            DeleteObject(icon_info.mask);
            let src = std::slice::from_raw_parts(bits.cast::<u32>(), count).to_vec();
            DeleteObject(dib);
            let (scaled, scaled_w, scaled_h) =
                scale_argb_nearest(&src, width as u32, height as u32, SHAKE_TARGET_PX);
            if scaled.is_empty() {
                return std::ptr::null_mut();
            }
            let header = dib_header(scaled_w as i32, -(scaled_h as i32));
            let mut scaled_bits: *mut c_void = std::ptr::null_mut();
            let color = CreateDIBSection(
                std::ptr::null_mut(),
                &header,
                DIB_RGB_COLORS,
                &mut scaled_bits,
                std::ptr::null_mut(),
                0,
            );
            if color.is_null() || scaled_bits.is_null() {
                if !color.is_null() {
                    DeleteObject(color);
                }
                return std::ptr::null_mut();
            }
            std::ptr::copy_nonoverlapping(scaled.as_ptr(), scaled_bits.cast::<u32>(), scaled.len());
            let zeros = vec![0u8; (scaled_w as usize).div_ceil(16) * 2 * scaled_h as usize];
            let mask = CreateBitmap(
                scaled_w as i32,
                scaled_h as i32,
                1,
                1,
                zeros.as_ptr().cast(),
            );
            let new_info = IconInfo {
                is_icon: 0,
                x_hotspot: scaled_hotspot(icon_info.x_hotspot, width, scaled_w),
                y_hotspot: scaled_hotspot(icon_info.y_hotspot, height, scaled_h),
                mask,
                color,
            };
            let icon = CreateIconIndirect(&new_info);
            DeleteObject(color);
            DeleteObject(mask);
            icon
        }
    }

    /// Whether a restore is (still) owed: a hidden/enlarged cursor showing,
    /// or our handles left over from an earlier failed restore.
    fn needs_restore(&self) -> bool {
        self.applied != DesiredCursor::Normal
            || !self.blank_cursor.is_null()
            || !self.enlarged_icon.is_null()
    }

    fn restore_system(&mut self) {
        // SAFETY: SPI_SETCURSORS reloads the cursor scheme (pvParam is
        // ignored for it); our handles are only dropped once it succeeded.
        unsafe {
            if SystemParametersInfoW(SPI_SETCURSORS, 0, std::ptr::null_mut(), 0) == 0 {
                return;
            }
            if !self.enlarged_icon.is_null() {
                DestroyIcon(self.enlarged_icon);
                self.enlarged_icon = std::ptr::null_mut();
            }
            if !self.blank_cursor.is_null() {
                DestroyCursor(self.blank_cursor);
                self.blank_cursor = std::ptr::null_mut();
            }
        }
    }
}

impl GesturePlatform for WinGestures {
    fn pointer_pos(&mut self) -> Option<(f64, f64)> {
        let mut point = Point { x: 0, y: 0 };
        // SAFETY: `point` is a writable POINT.
        let ok = unsafe { GetCursorPos(&mut point) };
        (ok != 0).then_some((f64::from(point.x), f64::from(point.y)))
    }

    fn typing_edge(&mut self) -> bool {
        let mut edge = false;
        for vk in 1..=255u32 {
            // SAFETY: every argument is a virtual-key code in range.
            let down = unsafe { GetAsyncKeyState(vk as i32) } < 0;
            let index = vk as usize;
            // Mouse buttons (1, 2, 4, 5, 6) are not typing.
            if down && !self.prev_keys[index] && vk > 6 && !is_modifier(vk) {
                edge = true;
            }
            self.prev_keys[index] = down;
        }
        edge
    }

    fn apply(&mut self, desired: DesiredCursor) {
        match desired {
            DesiredCursor::Normal => self.restore_system(),
            DesiredCursor::Hidden => self.apply_blank(),
            DesiredCursor::Enlarged => self.apply_enlarged(),
        }
        self.applied = desired;
    }

    fn restore(&mut self) {
        if self.needs_restore() {
            self.apply(DesiredCursor::Normal);
        }
    }
}

impl Drop for WinGestures {
    fn drop(&mut self) {
        if self.needs_restore() {
            self.apply(DesiredCursor::Normal);
        }
    }
}

pub fn spawn(config: Arc<GestureConfig>) -> Option<JoinHandle<()>> {
    Some(crate::gestures::spawn(WinGestures::new(), config))
}
