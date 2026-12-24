//! Global mouse-button polling on Windows.
//!
//! This is deliberately separate from tray actions and hotkeys. Only a rising
//! mouse-button edge sends [`Event::Click`]; manual shuffle commands never use
//! this listener.

use std::ffi::c_void;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::Duration;

use crate::Event;

type Handle = *mut c_void;

#[repr(C)]
struct Point {
    x: i32,
    y: i32,
}

#[link(name = "user32")]
extern "system" {
    fn GetAsyncKeyState(key: i32) -> i16;
    fn GetCursorPos(point: *mut Point) -> i32;
    fn WindowFromPoint(point: Point) -> Handle;
    fn GetWindowThreadProcessId(hwnd: Handle, process_id: *mut u32) -> u32;
}

#[link(name = "kernel32")]
extern "system" {
    fn GetCurrentProcessId() -> u32;
}

const BUTTON_VKS: [i32; 5] = [0x01, 0x02, 0x04, 0x05, 0x06];
const POLL: Duration = Duration::from_millis(25);

fn button_mask() -> u32 {
    let mut mask = 0;
    for (bit, &vk) in BUTTON_VKS.iter().enumerate() {
        // SAFETY: GetAsyncKeyState takes a virtual-key code and has no pointers.
        let state = unsafe { GetAsyncKeyState(vk) } as u16;
        if state & 0x8000 != 0 {
            mask |= 1 << bit;
        }
    }
    mask
}

fn own_app_click() -> bool {
    // SAFETY: all pointers refer to live stack values for the duration of the
    // calls; WindowFromPoint returns a borrowed window handle.
    unsafe {
        let mut point = Point { x: 0, y: 0 };
        if GetCursorPos(&mut point) == 0 {
            return false;
        }
        let hwnd = WindowFromPoint(point);
        if hwnd.is_null() {
            return false;
        }
        let mut process_id = 0;
        if GetWindowThreadProcessId(hwnd, &mut process_id) == 0 {
            return false;
        }
        process_id == GetCurrentProcessId()
    }
}

fn run(events: Sender<Event>, stop: Arc<AtomicBool>) {
    // Ignore a button already held when the listener starts.
    let mut previous = button_mask();
    while !stop.load(Ordering::Relaxed) {
        let current = button_mask();
        if current & !previous != 0 && !own_app_click() && events.send(Event::Click).is_err() {
            break;
        }
        previous = current;
        thread::sleep(POLL);
    }
}

/// A polling thread that stops when this is dropped.
pub struct Listener {
    stop: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl Listener {
    pub fn start(events: Sender<Event>) -> Option<Listener> {
        let stop = Arc::new(AtomicBool::new(false));
        let stopped = stop.clone();
        let thread = thread::Builder::new()
            .name("clicks".into())
            .spawn(move || run(events, stopped))
            .ok()?;
        Some(Listener {
            stop,
            thread: Some(thread),
        })
    }
}

impl Drop for Listener {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}
