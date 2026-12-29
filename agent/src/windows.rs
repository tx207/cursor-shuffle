//! Windows: notification-area icon, a named pipe for commands, idle time.
//! The few Win32 functions used are declared here, so no crate is needed.

use std::cell::RefCell;
use std::ffi::{c_void, OsStr};
use std::io;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use crate::hotkeys::{HotkeyAction, HotkeyBinding};
use crate::icon::Image;
use crate::menu::{self, Item};
use crate::scheduler::LocalTime;
use crate::{Action, Event, View};

type Handle = *mut c_void;
type WndProc = unsafe extern "system" fn(Handle, u32, usize, isize) -> isize;

#[repr(C)]
struct SystemTimeParts {
    year: u16,
    month: u16,
    day_of_week: u16,
    day: u16,
    hour: u16,
    minute: u16,
    second: u16,
    milliseconds: u16,
}

#[repr(C)]
struct LastInputInfo {
    size: u32,
    time: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Point {
    x: i32,
    y: i32,
}

#[repr(C)]
struct Msg {
    hwnd: Handle,
    message: u32,
    wparam: usize,
    lparam: isize,
    time: u32,
    point: Point,
}

#[repr(C)]
struct WndClassExW {
    size: u32,
    style: u32,
    wndproc: WndProc,
    class_extra: i32,
    window_extra: i32,
    instance: Handle,
    icon: Handle,
    cursor: Handle,
    background: Handle,
    menu_name: *const u16,
    class_name: *const u16,
    small_icon: Handle,
}

#[repr(C)]
struct NotifyIconDataW {
    size: u32,
    hwnd: Handle,
    id: u32,
    flags: u32,
    callback_message: u32,
    icon: Handle,
    tip: [u16; 128],
    state: u32,
    state_mask: u32,
    info: [u16; 256],
    version: u32,
    info_title: [u16; 64],
    info_flags: u32,
    guid: [u8; 16],
    balloon_icon: Handle,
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
struct IconInfo {
    is_icon: i32,
    x_hotspot: u32,
    y_hotspot: u32,
    mask: Handle,
    color: Handle,
}

#[link(name = "kernel32")]
extern "system" {
    fn GetLocalTime(time: *mut SystemTimeParts);
    fn GetTickCount() -> u32;
    fn GetUserDefaultUILanguage() -> u16;
    fn GetModuleHandleW(name: *const u16) -> Handle;
    fn GetLastError() -> u32;
    fn CreateNamedPipeW(
        name: *const u16,
        open_mode: u32,
        pipe_mode: u32,
        max_instances: u32,
        out_size: u32,
        in_size: u32,
        timeout: u32,
        security: *const c_void,
    ) -> Handle;
    fn ConnectNamedPipe(pipe: Handle, overlapped: *mut c_void) -> i32;
    fn DisconnectNamedPipe(pipe: Handle) -> i32;
    fn ReadFile(
        file: Handle,
        buffer: *mut u8,
        size: u32,
        read: *mut u32,
        overlapped: *mut c_void,
    ) -> i32;
    fn WriteFile(
        file: Handle,
        buffer: *const u8,
        size: u32,
        written: *mut u32,
        overlapped: *mut c_void,
    ) -> i32;
    fn FlushFileBuffers(file: Handle) -> i32;
    fn OpenProcess(access: u32, inherit: i32, process_id: u32) -> Handle;
    fn QueryFullProcessImageNameW(
        handle: Handle,
        type_: u32,
        name: *mut u16,
        size: *mut u32,
    ) -> i32;
    fn CloseHandle(object: Handle) -> i32;
}

#[link(name = "user32")]
extern "system" {
    fn GetLastInputInfo(info: *mut LastInputInfo) -> i32;
    fn AllowSetForegroundWindow(process: u32) -> i32;
    fn RegisterClassExW(class: *const WndClassExW) -> u16;
    fn CreateWindowExW(
        ex_style: u32,
        class: *const u16,
        title: *const u16,
        style: u32,
        x: i32,
        y: i32,
        width: i32,
        height: i32,
        parent: Handle,
        menu: Handle,
        instance: Handle,
        param: *mut c_void,
    ) -> Handle;
    fn DestroyWindow(hwnd: Handle) -> i32;
    fn DefWindowProcW(hwnd: Handle, message: u32, wparam: usize, lparam: isize) -> isize;
    fn GetMessageW(message: *mut Msg, hwnd: Handle, min: u32, max: u32) -> i32;
    fn TranslateMessage(message: *const Msg) -> i32;
    fn DispatchMessageW(message: *const Msg) -> isize;
    fn PostMessageW(hwnd: Handle, message: u32, wparam: usize, lparam: isize) -> i32;
    fn PostQuitMessage(code: i32);
    fn RegisterWindowMessageW(name: *const u16) -> u32;
    fn CreatePopupMenu() -> Handle;
    fn AppendMenuW(menu: Handle, flags: u32, id: usize, text: *const u16) -> i32;
    fn TrackPopupMenu(
        menu: Handle,
        flags: u32,
        x: i32,
        y: i32,
        reserved: i32,
        hwnd: Handle,
        rect: *const c_void,
    ) -> i32;
    fn DestroyMenu(menu: Handle) -> i32;
    fn SetForegroundWindow(hwnd: Handle) -> i32;
    fn GetCursorPos(point: *mut Point) -> i32;
    fn LoadImageW(
        instance: Handle,
        name: *const u16,
        kind: u32,
        width: i32,
        height: i32,
        flags: u32,
    ) -> Handle;
    fn CreateIconIndirect(info: *const IconInfo) -> Handle;
    fn DestroyIcon(icon: Handle) -> i32;
    fn GetSystemMetrics(index: i32) -> i32;
    fn SetProcessDPIAware() -> i32;
    fn GetForegroundWindow() -> Handle;
    fn GetWindowThreadProcessId(hwnd: Handle, process_id: *mut u32) -> u32;
    fn GetClassNameW(hwnd: Handle, buffer: *mut u16, count: i32) -> i32;
    fn RegisterHotKey(hwnd: Handle, id: i32, modifiers: u32, vk: u32) -> i32;
    fn UnregisterHotKey(hwnd: Handle, id: i32) -> i32;
}

#[link(name = "shell32")]
extern "system" {
    fn Shell_NotifyIconW(message: u32, data: *const NotifyIconDataW) -> i32;
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateDIBSection(
        hdc: Handle,
        info: *const BitmapInfoHeader,
        usage: u32,
        bits: *mut *mut c_void,
        section: Handle,
        offset: u32,
    ) -> Handle;
    fn CreateBitmap(
        width: i32,
        height: i32,
        planes: u32,
        bit_count: u32,
        bits: *const c_void,
    ) -> Handle;
    fn DeleteObject(object: Handle) -> i32;
}

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const DETACHED_PROCESS: u32 = 0x0000_0008;
const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;

const WM_DESTROY: u32 = 0x0002;
const WM_NULL: u32 = 0x0000;
const WM_CONTEXTMENU: u32 = 0x007B;
const NIN_SELECT: u32 = 0x0400;
const NIN_KEYSELECT: u32 = 0x0401;
const NIN_BALLOONUSERCLICK: u32 = 0x0405;
const WM_APP: u32 = 0x8000;
const WM_TRAY: u32 = WM_APP + 1;
const WM_UPDATE: u32 = WM_APP + 2;
const WM_STOP: u32 = WM_APP + 3;
const WM_BALLOON: u32 = WM_APP + 4;
/// The main thread asks the tray thread to re-register its hotkeys.
const WM_HOTKEYS: u32 = WM_APP + 5;
const WM_HOTKEY: u32 = 0x0312;
const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;

const NIM_ADD: u32 = 0;
const NIM_MODIFY: u32 = 1;
const NIM_DELETE: u32 = 2;
const NIM_SETVERSION: u32 = 4;
const NIF_MESSAGE: u32 = 0x01;
const NIF_ICON: u32 = 0x02;
const NIF_TIP: u32 = 0x04;
const NIF_INFO: u32 = 0x10;
const NIF_SHOWTIP: u32 = 0x80;
const NIIF_INFO: u32 = 0x01;
const NOTIFYICON_VERSION_4: u32 = 4;

const MF_STRING: u32 = 0;
const MF_GRAYED: u32 = 0x1;
const MF_CHECKED: u32 = 0x8;
const MF_POPUP: u32 = 0x10;
const MF_SEPARATOR: u32 = 0x800;
const TPM_RIGHTBUTTON: u32 = 0x2;
const TPM_NONOTIFY: u32 = 0x80;
const TPM_RETURNCMD: u32 = 0x100;

const IMAGE_CURSOR: u32 = 2;
const LR_LOADFROMFILE: u32 = 0x10;
const SM_CXSMICON: i32 = 49;

const PIPE_ACCESS_DUPLEX: u32 = 0x3;
const FILE_FLAG_FIRST_PIPE_INSTANCE: u32 = 0x0008_0000;
const PIPE_REJECT_REMOTE_CLIENTS: u32 = 0x8;
const INVALID_HANDLE: isize = -1;
const ERROR_ACCESS_DENIED: u32 = 5;
const ERROR_PIPE_BUSY: u32 = 231;
const ERROR_PIPE_CONNECTED: u32 = 535;

fn wide(text: impl AsRef<OsStr>) -> Vec<u16> {
    text.as_ref().encode_wide().chain([0]).collect()
}

/// The display language of Windows, for when no locale variable is set.
pub fn system_is_vietnamese() -> bool {
    // SAFETY: no arguments. The low ten bits are the primary language.
    unsafe { GetUserDefaultUILanguage() & 0x3ff == 0x2a }
}

/// The Windows desktop app checks GitHub Releases after autostart.
pub fn update_checks_enabled() -> bool {
    true
}

pub fn local_time() -> LocalTime {
    // SAFETY: GetLocalTime fills the structure passed to it.
    let t = unsafe {
        let mut t: SystemTimeParts = std::mem::zeroed();
        GetLocalTime(&mut t);
        t
    };
    LocalTime {
        year: t.year.into(),
        month: t.month.into(),
        day: t.day.into(),
        hour: t.hour.into(),
        minute: t.minute.into(),
        second: t.second.into(),
    }
}

pub fn prepare_change(command: &mut Command) {
    command.creation_flags(CREATE_NO_WINDOW);
    command.env("PYINSTALLER_RESET_ENVIRONMENT", "1");
    // Match Linux: a cursor job started by the agent must not be forwarded
    // back to a Python window during hand-over and applied a second time.
    command.env("CURSOR_SHUFFLE_FROM_AGENT", "1");
}

pub fn detach(command: &mut Command) {
    command.creation_flags(DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP);
    command.env("PYINSTALLER_RESET_ENVIRONMENT", "1");
}

/// Windows always has a notification area.
pub fn tray_available(_wait: Duration) -> bool {
    true
}

pub fn kill_tree(child: &mut Child) {
    let _ = child.kill();
}

/// Let the window we are about to start come to the front.
/// Start the system-wide pointer gestures (hide while typing, enlarge on
/// shake) on their own thread.
pub fn spawn_gestures(
    config: Arc<crate::gestures::GestureConfig>,
) -> Option<JoinHandle<()>> {
    crate::windows_gestures::spawn(config)
}

pub fn allow_foreground() {
    // SAFETY: takes no pointers; -1 is ASFW_ANY.
    unsafe {
        AllowSetForegroundWindow(u32::MAX);
    }
}

/// The command pipe; creating its first instance makes this the only agent.
pub struct Endpoint;

impl Endpoint {
    pub fn listen(path: &Path, events: Sender<Event>) -> io::Result<Option<Endpoint>> {
        let name = wide(path);
        // SAFETY: `name` is NUL terminated and lives across the call.
        let pipe = unsafe {
            CreateNamedPipeW(
                name.as_ptr(),
                PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
                PIPE_REJECT_REMOTE_CLIENTS,
                1,
                512,
                512,
                0,
                std::ptr::null(),
            )
        };
        if pipe as isize == INVALID_HANDLE {
            // SAFETY: reads the calling thread's last error.
            return match unsafe { GetLastError() } {
                ERROR_ACCESS_DENIED | ERROR_PIPE_BUSY => Ok(None),
                code => Err(io::Error::from_raw_os_error(code as i32)),
            };
        }
        let pipe = pipe as usize;
        thread::Builder::new()
            .name("control".into())
            .spawn(move || serve(pipe as Handle, &events))?;
        Ok(Some(Endpoint))
    }

    /// The pipe disappears with the process.
    pub fn close(&self) {}
}

/// One request line and one reply line per client, forever.
fn serve(pipe: Handle, events: &Sender<Event>) {
    loop {
        // SAFETY: `pipe` is a pipe handle owned by this thread; the buffers
        // outlive the calls and their lengths are passed with them.
        unsafe {
            if ConnectNamedPipe(pipe, std::ptr::null_mut()) == 0
                && GetLastError() != ERROR_PIPE_CONNECTED
            {
                thread::sleep(Duration::from_millis(100));
                DisconnectNamedPipe(pipe);
                continue;
            }
            let mut buffer = [0u8; 256];
            let mut read = 0;
            let ok = ReadFile(
                pipe,
                buffer.as_mut_ptr(),
                buffer.len() as u32,
                &mut read,
                std::ptr::null_mut(),
            );
            if ok != 0 && read > 0 {
                let command = String::from_utf8_lossy(&buffer[..read as usize]).into_owned();
                let (reply, answer) = mpsc::channel();
                let (_written, wait_written) = mpsc::channel();
                if events
                    .send(Event::Control {
                        command,
                        reply,
                        written: wait_written,
                    })
                    .is_ok()
                {
                    if let Ok(mut answer) = answer.recv_timeout(Duration::from_secs(5)) {
                        answer.push('\n');
                        let mut written = 0;
                        WriteFile(
                            pipe,
                            answer.as_ptr(),
                            answer.len() as u32,
                            &mut written,
                            std::ptr::null_mut(),
                        );
                        FlushFileBuffers(pipe);
                    }
                }
            }
            DisconnectNamedPipe(pipe);
        }
    }
}

/// What the tray thread draws; written by the main thread.
type Shared = Arc<Mutex<View>>;
type Notice = Arc<Mutex<Option<(String, String)>>>;

/// The bindings the main thread last asked for; written by it, applied by
/// the tray thread, which is the only thread allowed to register hotkeys.
type Hotkeys = Arc<Mutex<Vec<HotkeyBinding>>>;

struct TrayState {
    events: Sender<Event>,
    shared: Shared,
    notice: Notice,
    hotkeys: Hotkeys,
    /// Ids currently registered, with what each one does.
    registered: Vec<u32>,
    actions: std::collections::HashMap<u32, HotkeyAction>,
    icon_roots: Vec<PathBuf>,
    icon: Handle,
    shown: Option<(String, u64)>,
    taskbar_created: u32,
}

thread_local! {
    static STATE: RefCell<Option<TrayState>> = const { RefCell::new(None) };
}

/// An icon from straight-alpha pixels.
fn icon_from_pixels(image: &Image) -> Handle {
    let header = BitmapInfoHeader {
        size: std::mem::size_of::<BitmapInfoHeader>() as u32,
        width: image.width as i32,
        height: -(image.height as i32), // top-down
        planes: 1,
        bit_count: 32,
        compression: 0,
        size_image: 0,
        x_per_meter: 0,
        y_per_meter: 0,
        colors_used: 0,
        colors_important: 0,
    };
    // SAFETY: the DIB holds width*height pixels, exactly what is copied; the
    // mask has one bit per pixel in rows padded to 16 bits.
    unsafe {
        let mut bits = std::ptr::null_mut();
        let color = CreateDIBSection(
            std::ptr::null_mut(),
            &header,
            0,
            &mut bits,
            std::ptr::null_mut(),
            0,
        );
        if color.is_null() {
            return std::ptr::null_mut();
        }
        std::ptr::copy_nonoverlapping(image.argb.as_ptr(), bits.cast::<u32>(), image.argb.len());
        let zeros = vec![0u8; (image.width as usize).div_ceil(16) * 2 * image.height as usize];
        let mask = CreateBitmap(
            image.width as i32,
            image.height as i32,
            1,
            1,
            zeros.as_ptr().cast(),
        );
        let info = IconInfo {
            is_icon: 1,
            x_hotspot: 0,
            y_hotspot: 0,
            mask,
            color,
        };
        let icon = CreateIconIndirect(&info);
        DeleteObject(color);
        DeleteObject(mask);
        icon
    }
}

/// Native `.cur`/`.ani` files are loaded by Windows itself.
fn load_icon(view: &View, roots: &[PathBuf]) -> Handle {
    if let Some(path) = crate::icon::theme_arrow(roots, &view.theme) {
        let native = path
            .extension()
            .is_some_and(|e| e.eq_ignore_ascii_case("cur") || e.eq_ignore_ascii_case("ani"));
        if native {
            let name = wide(&path);
            // SAFETY: `name` is NUL terminated and lives across the calls.
            let icon = unsafe {
                let side = GetSystemMetrics(SM_CXSMICON).max(16);
                LoadImageW(
                    std::ptr::null_mut(),
                    name.as_ptr(),
                    IMAGE_CURSOR,
                    side,
                    side,
                    LR_LOADFROMFILE,
                )
            };
            if !icon.is_null() {
                return icon;
            }
        }
    }
    icon_from_pixels(&view.image(roots))
}

fn notify_data(hwnd: Handle) -> NotifyIconDataW {
    // SAFETY: the structure is plain data for which all-zero is valid.
    let mut data: NotifyIconDataW = unsafe { std::mem::zeroed() };
    data.size = std::mem::size_of::<NotifyIconDataW>() as u32;
    data.hwnd = hwnd;
    data.id = 1;
    data
}

fn copy_wide(target: &mut [u16], text: &str) {
    target.fill(0);
    let limit = target.len().saturating_sub(1);
    for (slot, unit) in target.iter_mut().take(limit).zip(text.encode_utf16()) {
        *slot = unit;
    }
}

fn show_balloon(hwnd: Handle) {
    let notice = STATE.with(|state| {
        state
            .borrow()
            .as_ref()
            .and_then(|s| s.notice.lock().ok().and_then(|mut n| n.take()))
    });
    let Some((title, body)) = notice else {
        return;
    };
    let mut data = notify_data(hwnd);
    data.flags = NIF_INFO;
    data.info_flags = NIIF_INFO;
    copy_wide(&mut data.info_title, &title);
    copy_wide(&mut data.info, &body);
    // SAFETY: `data` is initialised and its size field is set.
    unsafe {
        Shell_NotifyIconW(NIM_MODIFY, &data);
    }
}

/// Add or refresh the notification icon.
fn publish(hwnd: Handle, add: bool) {
    STATE.with(|state| {
        let mut state = state.borrow_mut();
        let Some(state) = state.as_mut() else {
            return;
        };
        let view = match state.shared.lock() {
            Ok(view) => view.clone(),
            Err(_) => return,
        };
        let key = (view.theme.clone(), view.revision);
        let mut old_icon = std::ptr::null_mut();
        if add || state.shown.as_ref() != Some(&key) {
            old_icon = std::mem::replace(&mut state.icon, load_icon(&view, &state.icon_roots));
            state.shown = Some(key);
        }
        let mut data = notify_data(hwnd);
        data.flags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP;
        data.callback_message = WM_TRAY;
        data.icon = state.icon;
        copy_wide(&mut data.tip, "Cursor Shuffle");
        // SAFETY: `data` is initialised and its size field is set.
        unsafe {
            if add {
                Shell_NotifyIconW(NIM_ADD, &data);
                data.version = NOTIFYICON_VERSION_4;
                Shell_NotifyIconW(NIM_SETVERSION, &data);
            } else {
                Shell_NotifyIconW(NIM_MODIFY, &data);
            }
            if !old_icon.is_null() {
                DestroyIcon(old_icon);
            }
        }
    });
}

/// A popup menu holding `items`; destroying it also destroys its submenus.
///
/// # Safety
/// The returned handle must be passed to `DestroyMenu` or to another menu.
unsafe fn popup_menu(items: &[Item]) -> Handle {
    let popup = CreatePopupMenu();
    for item in items {
        if item.label.is_empty() {
            AppendMenuW(popup, MF_SEPARATOR, 0, std::ptr::null());
            continue;
        }
        let mut flags = MF_STRING;
        if !item.enabled {
            flags |= MF_GRAYED;
        }
        if item.checked == Some(true) {
            flags |= MF_CHECKED;
        }
        let mut id = item.id as usize;
        if let Some(submenu) = &item.submenu {
            flags |= MF_POPUP;
            id = popup_menu(submenu) as usize;
        }
        // A single ampersand would mark the next letter as a shortcut.
        let text = wide(item.label.replace('&', "&&"));
        AppendMenuW(popup, flags, id, text.as_ptr());
    }
    popup
}

/// The popup menu; returns the picked action.
fn menu(hwnd: Handle, view: &View, x: i32, y: i32) -> Option<Action> {
    // SAFETY: the menu handle is used only here.
    let picked = unsafe {
        let popup = popup_menu(&menu::items(view));
        // Without this the menu does not close when clicking elsewhere.
        SetForegroundWindow(hwnd);
        let picked = TrackPopupMenu(
            popup,
            TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
            x,
            y,
            0,
            hwnd,
            std::ptr::null(),
        );
        PostMessageW(hwnd, WM_NULL, 0, 0);
        DestroyMenu(popup);
        picked
    };
    menu::action(view, picked)
}

/// Replace every registered hotkey with the bindings the main thread asked
/// for. Only this thread pumps messages, so only it may register them.
fn apply_hotkeys(hwnd: Handle) {
    STATE.with(|state| {
        let mut state = state.borrow_mut();
        let Some(state) = state.as_mut() else {
            return;
        };
        // SAFETY: `hwnd` is this thread's window; the ids are our own.
        unsafe {
            for &id in &state.registered {
                UnregisterHotKey(hwnd, id as i32);
            }
        }
        state.registered.clear();
        state.actions.clear();
        let Ok(desired) = state.hotkeys.lock().map(|guard| guard.clone()) else {
            return;
        };
        // SAFETY: `hwnd` is this thread's window; ids are ours, 1-based.
        unsafe {
            for binding in desired {
                if RegisterHotKey(hwnd, binding.id as i32, binding.modifiers, binding.vk) != 0 {
                    state.registered.push(binding.id);
                    state.actions.insert(binding.id, binding.action);
                }
            }
        }
    });
}

fn send(action: Action) {
    STATE.with(|state| {
        if let Some(state) = state.borrow().as_ref() {
            let _ = state.events.send(Event::Action(action));
        }
    });
}

unsafe extern "system" fn window_proc(
    hwnd: Handle,
    message: u32,
    wparam: usize,
    lparam: isize,
) -> isize {
    match message {
        WM_TRAY => {
            match lparam as u32 & 0xffff {
                NIN_SELECT | NIN_KEYSELECT => send(Action::Open(None)),
                NIN_BALLOONUSERCLICK => send(Action::OpenUpdate),
                WM_CONTEXTMENU => {
                    // Version 4 passes the anchor point in wparam.
                    let mut at = Point {
                        x: (wparam & 0xffff) as i16 as i32,
                        y: ((wparam >> 16) & 0xffff) as i16 as i32,
                    };
                    if at.x == 0 && at.y == 0 {
                        // SAFETY: fills the point passed to it.
                        unsafe { GetCursorPos(&mut at) };
                    }
                    let view = STATE.with(|state| {
                        state
                            .borrow()
                            .as_ref()
                            .and_then(|s| s.shared.lock().ok().map(|v| v.clone()))
                    });
                    // The state is not borrowed while the menu runs its own loop.
                    if let Some(action) = view.and_then(|view| menu(hwnd, &view, at.x, at.y)) {
                        send(action);
                    }
                }
                _ => {}
            }
            0
        }
        WM_HOTKEY => {
            let action = STATE.with(|state| {
                state
                    .borrow()
                    .as_ref()
                    .and_then(|s| s.actions.get(&(wparam as u32)).cloned())
            });
            if let Some(action) = action {
                let action = match action {
                    HotkeyAction::Shuffle => Action::Shuffle,
                    HotkeyAction::Apply(theme_id) => Action::Apply(theme_id),
                };
                send(action);
            }
            0
        }
        WM_HOTKEYS => {
            apply_hotkeys(hwnd);
            0
        }
        WM_UPDATE => {
            publish(hwnd, false);
            0
        }
        WM_BALLOON => {
            show_balloon(hwnd);
            0
        }
        WM_STOP => {
            // SAFETY: our own window.
            unsafe { DestroyWindow(hwnd) };
            0
        }
        WM_DESTROY => {
            STATE.with(|state| {
                if let Some(state) = state.borrow().as_ref() {
                    // SAFETY: `hwnd` is this thread's window; the ids are ours.
                    unsafe {
                        for &id in &state.registered {
                            UnregisterHotKey(hwnd, id as i32);
                        }
                    }
                }
            });
            let data = notify_data(hwnd);
            // SAFETY: identifies the icon added for this window.
            unsafe {
                Shell_NotifyIconW(NIM_DELETE, &data);
                PostQuitMessage(0);
            }
            0
        }
        _ => {
            let restarted = STATE.with(|state| {
                state
                    .try_borrow()
                    .ok()
                    .and_then(|s| s.as_ref().map(|s| s.taskbar_created == message))
                    .unwrap_or(false)
            });
            if restarted {
                publish(hwnd, true);
                return 0;
            }
            // SAFETY: passes the message on unchanged.
            unsafe { DefWindowProcW(hwnd, message, wparam, lparam) }
        }
    }
}

/// The tray's own thread: a hidden window and its message loop.
fn run_tray(state: TrayState, ready: mpsc::Sender<usize>) {
    let class = wide("CursorShuffleAgent");
    // SAFETY: all pointers passed stay valid for the duration of the calls, and
    // the window is only used by this thread.
    unsafe {
        let instance = GetModuleHandleW(std::ptr::null());
        let window_class = WndClassExW {
            size: std::mem::size_of::<WndClassExW>() as u32,
            style: 0,
            wndproc: window_proc,
            class_extra: 0,
            window_extra: 0,
            instance,
            icon: std::ptr::null_mut(),
            cursor: std::ptr::null_mut(),
            background: std::ptr::null_mut(),
            menu_name: std::ptr::null(),
            class_name: class.as_ptr(),
            small_icon: std::ptr::null_mut(),
        };
        RegisterClassExW(&window_class);
        // A hidden top-level window: message-only ones miss "TaskbarCreated".
        let hwnd = CreateWindowExW(
            0,
            class.as_ptr(),
            class.as_ptr(),
            0,
            0,
            0,
            0,
            0,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            instance,
            std::ptr::null_mut(),
        );
        if hwnd.is_null() {
            return;
        }
        STATE.with(|cell| *cell.borrow_mut() = Some(state));
        publish(hwnd, true);
        let _ = ready.send(hwnd as usize);
        let mut message: Msg = std::mem::zeroed();
        while GetMessageW(&mut message, std::ptr::null_mut(), 0, 0) > 0 {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
}

struct TrayThread {
    hwnd: usize,
    shared: Shared,
    notice: Notice,
    thread: JoinHandle<()>,
}

/// The parts of the desktop session the agent talks to.
pub struct Desktop {
    events: Sender<Event>,
    icon_roots: Vec<PathBuf>,
    view: Option<View>,
    tray: Option<TrayThread>,
    hotkeys: Hotkeys,
    clicks: Option<crate::windows_clicks::Listener>,
    clicks_failed: bool,
}

impl Desktop {
    pub fn new(events: Sender<Event>, icon_roots: Vec<PathBuf>) -> Desktop {
        // SAFETY: no arguments. Without this Windows stretches the menu and
        // the icon on scaled displays, which blurs them.
        unsafe { SetProcessDPIAware() };
        Desktop {
            events,
            icon_roots,
            view: None,
            tray: None,
            hotkeys: Arc::new(Mutex::new(Vec::new())),
            clicks: None,
            clicks_failed: false,
        }
    }

    pub fn show(&mut self, view: View) {
        if self.view.as_ref() == Some(&view) {
            return;
        }
        self.view = Some(view.clone());
        if let Some(tray) = &self.tray {
            if let Ok(mut shared) = tray.shared.lock() {
                *shared = view;
            }
            // SAFETY: posting to a window of this process.
            unsafe { PostMessageW(tray.hwnd as Handle, WM_UPDATE, 0, 0) };
            return;
        }
        let shared = Arc::new(Mutex::new(view));
        let notice = Arc::new(Mutex::new(None));
        // SAFETY: the string is NUL terminated.
        let taskbar_created = unsafe { RegisterWindowMessageW(wide("TaskbarCreated").as_ptr()) };
        let events = self.events.clone();
        let icon_roots = self.icon_roots.clone();
        let for_thread = shared.clone();
        let notice_for_thread = notice.clone();
        let hotkeys_for_thread = self.hotkeys.clone();
        let (ready, hwnd) = mpsc::channel();
        let thread = thread::Builder::new().name("tray".into()).spawn(move || {
            let state = TrayState {
                events,
                shared: for_thread,
                notice: notice_for_thread,
                hotkeys: hotkeys_for_thread,
                registered: Vec::new(),
                actions: std::collections::HashMap::new(),
                icon_roots,
                icon: std::ptr::null_mut(),
                shown: None,
                taskbar_created,
            };
            run_tray(state, ready);
        });
        if let (Ok(thread), Ok(hwnd)) = (thread, hwnd.recv_timeout(Duration::from_secs(10))) {
            self.tray = Some(TrayThread {
                hwnd,
                shared,
                notice,
                thread,
            });
        }
    }

    pub fn has_tray(&self) -> bool {
        self.tray.is_some()
    }

    pub fn notify_update(&mut self, title: &str, body: &str) -> bool {
        let Some(tray) = &self.tray else {
            return false;
        };
        let Ok(mut notice) = tray.notice.lock() else {
            return false;
        };
        *notice = Some((title.to_owned(), body.to_owned()));
        drop(notice);
        // SAFETY: posting to a window of this process.
        unsafe { PostMessageW(tray.hwnd as Handle, WM_BALLOON, 0, 0) != 0 }
    }

    pub fn idle_seconds(&mut self) -> Option<f64> {
        let mut info = LastInputInfo {
            size: std::mem::size_of::<LastInputInfo>() as u32,
            time: 0,
        };
        // SAFETY: `info` has its size field set.
        unsafe {
            if GetLastInputInfo(&mut info) == 0 {
                return None;
            }
            // Both are 32-bit tick counts that wrap together.
            Some(f64::from(GetTickCount().wrapping_sub(info.time)) / 1000.0)
        }
    }

    /// Start or stop the global mouse-button listener with the clicks trigger.
    pub fn listen_for_clicks(&mut self, wanted: bool) {
        if !wanted {
            self.clicks = None;
            self.clicks_failed = false;
        } else if self.clicks.is_none() && !self.clicks_failed {
            self.clicks = crate::windows_clicks::Listener::start(self.events.clone());
            self.clicks_failed = self.clicks.is_none();
        }
    }

    /// The global and per-pack hotkeys, for the tray thread to register.
    /// Without a tray thread there is nowhere to put them yet; the next
    /// sync after the tray appears registers them.
    pub fn sync_hotkeys(&mut self, bindings: &[HotkeyBinding]) {
        if let Ok(mut hotkeys) = self.hotkeys.lock() {
            *hotkeys = bindings.to_vec();
        }
        if let Some(tray) = &self.tray {
            // SAFETY: posting to a window of this process.
            unsafe {
                PostMessageW(tray.hwnd as Handle, WM_HOTKEYS, 0, 0);
            }
        }
    }

    /// Executable name of the foreground window (`.exe` stripped), for
    /// per-app cursor rules; falls back to the window class when the owning
    /// process cannot be queried. `None` when there is no foreground window.
    pub fn foreground_app_id(&self) -> Option<String> {
        // SAFETY: no arguments.
        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.is_null() {
            return None;
        }
        let mut pid = 0u32;
        // SAFETY: `hwnd` is a window; `pid` names a writable local.
        unsafe { GetWindowThreadProcessId(hwnd, &mut pid) };
        let handle = if pid != 0 {
            // SAFETY: `PROCESS_QUERY_LIMITED_INFORMATION` only.
            unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) }
        } else {
            std::ptr::null_mut()
        };
        if !handle.is_null() {
            let mut buffer = [0u16; 1024];
            let mut size = buffer.len() as u32;
            // SAFETY: `buffer` holds `size` units for the call.
            let ok =
                unsafe { QueryFullProcessImageNameW(handle, 0, buffer.as_mut_ptr(), &mut size) };
            // SAFETY: the handle opened above.
            unsafe { CloseHandle(handle) };
            if ok != 0 {
                let name = String::from_utf16_lossy(&buffer[..size as usize]);
                let file = std::path::Path::new(&name).file_name()?;
                let lower = file.to_string_lossy().to_lowercase();
                let stripped = lower.strip_suffix(".exe").unwrap_or(&lower);
                if !stripped.is_empty() {
                    return Some(stripped.to_owned());
                }
            }
        }
        let mut class = [0u16; 256];
        // SAFETY: `class` holds room for the length passed.
        if unsafe { GetClassNameW(hwnd, class.as_mut_ptr(), class.len() as i32) } != 0 {
            let text = String::from_utf16_lossy(&class).trim().to_lowercase();
            if !text.is_empty() {
                return Some(text);
            }
        }
        None
    }
}

impl Drop for Desktop {
    /// Remove the icon before the process ends.
    fn drop(&mut self) {
        self.clicks = None;
        if let Some(tray) = self.tray.take() {
            // SAFETY: posting to a window of this process.
            unsafe { PostMessageW(tray.hwnd as Handle, WM_STOP, 0, 0) };
            let _ = tray.thread.join();
        }
    }
}
