//! Cursor Shuffle's resident part: the tray icon and the schedule while the
//! window is closed. Changing the cursor, and the window itself, are the Python
//! app, which runs only while it is doing something.
//!
//! ```text
//! cursor-shuffle-agent --config-dir DIR --listen SOCKET [--icon-root DIR]...
//!                      [--resume] [--next SECONDS] -- PROGRAM [ARG]...
//! cursor-shuffle-agent --check-tray SECONDS
//! ```
//! `PROGRAM [ARG]...` is how to start the app. All paths (and the name of the
//! command socket or pipe) come from the app, which passes them in, so that the
//! agent never has to guess where settings and themes live.
//!
//! The app stops the agent while its window is open and starts it again when the
//! window closes to the tray. `--resume` marks such a start, which is not the
//! start of a session, and `--next` (seconds since the Unix epoch) carries the
//! window's countdown over. `--check-tray` only reports, by its exit status,
//! whether an icon would be shown.
//!
//! The socket (a named pipe on Windows) takes one line per connection and
//! answers with one line: `STATUS`, `RELOAD` or `QUIT`. The reply to `QUIT`
//! hands the countdown and the click count back; a change in progress is
//! finished before the agent exits.
//!
//! Beside the schedule, the agent carries the other background tasks over
//! from the window: per-app cursor rules (`app_cursor.rs`, polled from the
//! platform's focused-app report) and global hotkeys (`hotkeys.rs`, via
//! `RegisterHotKey` on Windows; Linux keeps the desktop's own keybindings,
//! which run the app's CLI). Each only starts the app's CLI, like the
//! schedule does, so the window stays the only writer of settings. The
//! pointer gestures the window offers its own widgets (hide while typing,
//! enlarge on shake) also run here, system-wide, while the window is
//! closed: on Windows and on X11 (via XFixes). Wayland exposes neither a
//! global pointer position nor the cursor image, so they stay off there.

#![cfg_attr(all(windows, not(test)), windows_subsystem = "windows")]

mod app_cursor;
#[cfg(unix)]
mod dbus;
mod gestures;
mod hotkeys;
mod i18n;
mod icon;
mod json;
mod log;
mod menu;
#[cfg_attr(unix, path = "linux/mod.rs")]
#[cfg_attr(windows, path = "windows.rs")]
mod platform;
mod runner;
mod scheduler;
mod settings;
#[cfg(windows)]
mod windows_clicks;
#[cfg(windows)]
mod windows_gestures;

use std::ffi::OsString;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::hotkeys::{HotkeyAction, HotkeyBinding};
use crate::i18n::Labels;
use crate::icon::Image;
use crate::log::Log;
use crate::runner::{AppCommand, Job};
use crate::scheduler::Scheduler;
use crate::settings::{QuickTheme, Settings};

const COMMAND_TIMEOUT: Duration = Duration::from_secs(120);
const UPDATE_CHECK_DELAY: f64 = 60.0;
const UPDATE_RETRY_DELAY: f64 = 300.0;
const UPDATE_CHECK_TIMEOUT: Duration = Duration::from_secs(30);
const OPEN_DEBOUNCE: Duration = Duration::from_secs(2);

/// Everything that can wake the main loop.
pub enum Event {
    /// The user picked something in the tray.
    #[cfg_attr(unix, allow(dead_code))]
    Action(Action),
    /// A line from another process; the answer goes back through `reply`.
    Control {
        command: String,
        reply: Sender<String>,
        /// Disconnects once the answer has been written.
        written: Receiver<()>,
    },
    /// A command for the app ended; `detail` is set if it failed.
    Done { job: Job, detail: Option<String> },
    /// A background update check ended; `detail` is set if it failed.
    UpdateCheckDone { detail: Option<String> },
    /// A mouse button went down somewhere on the desktop.
    #[cfg_attr(windows, allow(dead_code))]
    Click,
    /// A D-Bus message for us, or `None` when the bus went away.
    #[cfg(unix)]
    Bus(Option<Box<dbus::Message>>),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    /// Show the window. Wayland hosts hand out a token that lets it take focus.
    Open(Option<String>),
    /// Show the window with the update prompt from the latest check.
    OpenUpdate,
    Shuffle,
    DefaultCursor,
    /// Quick Apply of a theme id.
    Apply(String),
    Quit,
}

/// What the tray shows.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct View {
    pub labels: Labels,
    pub can_shuffle: bool,
    /// The active theme, whose arrow is the icon; empty for the system default.
    pub theme: String,
    /// Quick Apply entries.
    pub themes: Vec<QuickTheme>,
    /// Changes with every rotation, as a generated theme keeps its name.
    pub revision: u64,
}

impl View {
    pub fn image(&self, roots: &[PathBuf]) -> Image {
        icon::theme_image(roots, &self.theme).unwrap_or_else(icon::default_image)
    }
}

struct Options {
    config_dir: PathBuf,
    listen: PathBuf,
    icon_roots: Vec<PathBuf>,
    resume: bool,
    next: Option<f64>,
    app: AppCommand,
}

fn parse_args(args: impl IntoIterator<Item = OsString>) -> Result<Options, String> {
    let mut args = args.into_iter();
    let mut config_dir = None;
    let mut listen = None;
    let mut icon_roots = Vec::new();
    let mut resume = false;
    let mut next = None;
    let mut app = AppCommand::default();
    while let Some(arg) = args.next() {
        let mut value = || {
            args.next()
                .ok_or_else(|| format!("{} needs a value", arg.to_string_lossy()))
        };
        match arg.to_str() {
            Some("--config-dir") => config_dir = Some(PathBuf::from(value()?)),
            Some("--listen") => listen = Some(PathBuf::from(value()?)),
            Some("--icon-root") => icon_roots.push(PathBuf::from(value()?)),
            Some("--resume") => resume = true,
            Some("--next") => {
                next = value()?.to_str().and_then(|text| text.parse().ok());
                if next.is_none() {
                    return Err("--next needs a time in seconds".into());
                }
            }
            Some("--") => {
                app.program = args.next().ok_or("no app command after --")?;
                app.args = args.collect();
                break;
            }
            _ => return Err(format!("unknown argument {}", arg.to_string_lossy())),
        }
    }
    if app.program.is_empty() {
        return Err("no app command after --".into());
    }
    Ok(Options {
        config_dir: config_dir.ok_or("--config-dir is required")?,
        listen: listen.ok_or("--listen is required")?,
        icon_roots,
        resume,
        next,
        app,
    })
}

fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum UpdateCheck {
    Disabled,
    Waiting { due: f64, retried: bool },
    Running { started_at: f64, retried: bool },
    Done,
}

impl UpdateCheck {
    fn new(enabled: bool, now: f64) -> Self {
        if enabled {
            Self::Waiting {
                due: now + UPDATE_CHECK_DELAY,
                retried: false,
            }
        } else {
            Self::Disabled
        }
    }

    fn poll(&mut self, now: f64) -> bool {
        let Self::Waiting { due, retried } = *self else {
            return false;
        };
        if now < due {
            return false;
        }
        *self = Self::Running {
            started_at: now,
            retried,
        };
        true
    }

    /// Returns when the completed check started so stale metadata is ignored.
    fn finished(&mut self, failed: bool, now: f64) -> Option<f64> {
        let Self::Running {
            started_at,
            retried,
        } = *self
        else {
            return None;
        };
        if failed {
            *self = if retried {
                Self::Done
            } else {
                Self::Waiting {
                    due: now + UPDATE_RETRY_DELAY,
                    retried: true,
                }
            };
            return None;
        }
        *self = Self::Done;
        Some(started_at)
    }

    fn wait_for(&self, now: f64) -> Option<Duration> {
        let Self::Waiting { due, .. } = *self else {
            return None;
        };
        Some(Duration::from_secs_f64(
            (due - now).clamp(0.05, scheduler::TICK),
        ))
    }
}

fn read_pending_update(path: &std::path::Path, started_at: f64) -> Option<String> {
    let text = std::fs::read_to_string(path).ok()?;
    let value = json::parse(&text).ok()?;
    let version = value.get("version")?.as_str()?.trim();
    if version.is_empty() {
        return None;
    }
    let checked_at = match value.get("checked_at")? {
        json::Value::Num(ts) if ts.is_finite() => *ts,
        _ => return None,
    };
    (checked_at >= started_at - 2.0).then(|| version.to_owned())
}

struct Agent {
    options: Options,
    log: Log,
    events: Sender<Event>,
    scheduler: Scheduler,
    update_check: UpdateCheck,
    desktop: platform::Desktop,
    file_state: Option<(SystemTime, u64)>,
    themes: Vec<QuickTheme>,
    themes_state: Option<(SystemTime, u64)>,
    /// A menu pick made while a command was running.
    pending: Option<Job>,
    /// Told to quit; exits once the running command has ended.
    stopping: bool,
    last_idle_check: Instant,
    last_open: Option<Instant>,
    /// The focused app last seen, for per-app cursor rules.
    last_foreground_app: Option<String>,
    last_app_check: Instant,
    /// Every pack the window last scanned; empty until the app writes it.
    installed: Vec<String>,
    installed_state: Option<(SystemTime, u64)>,
    /// The hotkeys last handed to the desktop, so unchanged ones stay put.
    hotkeys_synced: Vec<HotkeyBinding>,
    /// Live switches for the system-wide pointer gestures thread.
    gesture_config: Arc<crate::gestures::GestureConfig>,
    /// The pointer gestures thread; stopped and joined before exit so the
    /// system cursor is restored first.
    gesture_thread: Option<std::thread::JoinHandle<()>>,
}

enum Flow {
    Continue,
    Stop,
}

impl Agent {
    fn settings_path(&self) -> PathBuf {
        self.options.config_dir.join("settings.json")
    }

    fn themes_path(&self) -> PathBuf {
        self.options.config_dir.join("tray_themes.json")
    }

    fn installed_path(&self) -> PathBuf {
        self.options.config_dir.join("installed_themes.json")
    }

    fn pending_update_path(&self) -> PathBuf {
        self.options.config_dir.join("pending_update.json")
    }

    /// The settings if the file changed since the last look.
    fn read_if_changed(&mut self) -> Option<Settings> {
        let state = stat(&self.settings_path());
        if state == self.file_state {
            return None;
        }
        self.file_state = state;
        match settings::load(&self.settings_path()) {
            Ok(settings) => {
                // Every path that adopts fresh settings goes through here
                // (the reload loop and finished jobs alike), so the live
                // gesture switches cannot miss a change.
                self.gesture_config.update(&settings);
                Some(settings)
            }
            Err(e) => {
                // Keep going on what we had; the next write is picked up.
                self.log.line(&format!("cannot read settings: {e}"));
                None
            }
        }
    }

    fn reload(&mut self) {
        if let Some(settings) = self.read_if_changed() {
            self.scheduler.reload(settings, now());
        }
        let state = stat(&self.themes_path());
        if state != self.themes_state {
            self.themes_state = state;
            self.themes = settings::load_themes(&self.themes_path());
        }
        let state = stat(&self.installed_path());
        if state != self.installed_state {
            self.installed_state = state;
            let ids = settings::load_installed_ids(&self.installed_path());
            if !ids.is_empty() {
                self.installed = ids;
            }
        }
    }

    /// Whether per-app rules could fire at all.
    fn app_cursor_wanted(&self) -> bool {
        !self.scheduler.settings().default_mode
            && !self.scheduler.settings().app_cursor_mappings.is_empty()
    }

    /// The packs a rule may switch to: everything the window scanned, or
    /// the Quick Apply list when the app has not written the fuller list.
    fn available_theme_ids(&self) -> Vec<String> {
        if !self.installed.is_empty() {
            return self.installed.clone();
        }
        self.themes.iter().map(|theme| theme.id.clone()).collect()
    }

    /// Whether `theme_id` still exists; unknown only when no list is known
    /// at all, in which case the app's command decides.
    fn theme_known(&self, theme_id: &str) -> bool {
        if !self.installed.is_empty() {
            return self.installed.iter().any(|id| id == theme_id);
        }
        self.themes.iter().any(|theme| theme.id == theme_id)
            || (self.installed.is_empty() && self.themes.is_empty())
    }

    /// One look at the focused app; switches packs on a real focus change.
    fn poll_foreground_app(&mut self) {
        let Some(app) = self.desktop.foreground_app_id() else {
            return;
        };
        let previous = self.last_foreground_app.replace(app.clone());
        if previous.as_deref() == Some(app.as_str()) {
            return;
        }
        if self.scheduler.busy() {
            return;
        }
        let settings = self.scheduler.settings();
        let Some(theme) = app_cursor::should_switch(
            previous.as_deref(),
            Some(&app),
            &settings.app_cursor_mappings,
            &self.available_theme_ids(),
            &settings.active_theme,
            settings.default_mode,
        ) else {
            return;
        };
        self.log.line(&format!("per-app rule: {app} -> {theme}"));
        self.pick(Job::Apply(theme));
    }

    /// The hotkeys to register: the shuffle hotkey, then every per-pack one
    /// whose pack is still installed and whose accelerator parses.
    fn desired_hotkeys(&self) -> Vec<HotkeyBinding> {
        let settings = self.scheduler.settings();
        let mut bindings = Vec::new();
        let mut next_id = 1u32;
        if let Some((modifiers, vk)) = crate::hotkeys::parse_accel(&settings.hotkey) {
            bindings.push(HotkeyBinding {
                id: next_id,
                modifiers,
                vk,
                action: HotkeyAction::Shuffle,
            });
            next_id += 1;
        }
        for (theme_id, accel) in &settings.pack_hotkeys {
            if !self.theme_known(theme_id) {
                continue;
            }
            if let Some((modifiers, vk)) = crate::hotkeys::parse_accel(accel) {
                bindings.push(HotkeyBinding {
                    id: next_id,
                    modifiers,
                    vk,
                    action: HotkeyAction::Apply(theme_id.clone()),
                });
                next_id += 1;
            }
        }
        bindings
    }

    fn view(&self) -> View {
        let settings = self.scheduler.settings();
        let theme = if settings.default_mode {
            String::new()
        } else {
            settings.active_theme.clone()
        };
        View {
            labels: i18n::labels(
                &settings.language,
                |name| std::env::var(name).ok(),
                platform::system_is_vietnamese,
            ),
            can_shuffle: !settings.default_mode,
            theme,
            themes: self.themes.clone(),
            revision: settings.last_random_at.to_bits(),
        }
    }

    fn start(&mut self, job: Job) {
        let trigger = job.trigger();
        self.log.line(&format!("run {job:?}"));
        self.scheduler.started(trigger, now());
        runner::run(
            &self.options.app,
            job,
            COMMAND_TIMEOUT,
            self.log.file(),
            self.events.clone(),
        );
    }

    /// A menu pick: run it now, or as soon as the running command ends.
    fn pick(&mut self, job: Job) {
        if self.scheduler.busy() {
            self.pending = Some(job);
        } else {
            self.start(job);
        }
    }

    fn open(&mut self, token: Option<&str>, extra_args: &[&str]) {
        // A double click must not start two windows before the first one can
        // be asked to show itself.
        if self
            .last_open
            .is_some_and(|at| at.elapsed() < OPEN_DEBOUNCE)
        {
            return;
        }
        self.last_open = Some(Instant::now());
        platform::allow_foreground();
        if let Err(e) = runner::open(&self.options.app, extra_args, token) {
            self.log.line(&format!("cannot open the app: {e}"));
        }
    }

    fn act(&mut self, action: Action) -> Flow {
        self.reload();
        match action {
            Action::Open(token) => self.open(token.as_deref(), &[]),
            Action::OpenUpdate => self.open(None, &["--show-update"]),
            Action::Shuffle => {
                if let Some(trigger) = self.scheduler.manual() {
                    self.start(Job::Shuffle(trigger));
                }
            }
            Action::DefaultCursor => self.pick(Job::DefaultCursor),
            Action::Apply(theme_id) => self.pick(Job::Apply(theme_id)),
            Action::Quit => return Flow::Stop,
        }
        Flow::Continue
    }

    fn control(&mut self, command: &str) -> (String, Flow) {
        self.reload();
        let reply = match command {
            "STATUS" => format!(
                "AGENT tray={} next={} clicks={} pid={} version={}",
                u8::from(self.desktop.has_tray()),
                self.scheduler.next_due().map_or(0, |due| due as u64),
                self.scheduler.click_count(),
                std::process::id(),
                env!("CARGO_PKG_VERSION"),
            ),
            "RELOAD" => "OK".into(),
            "QUIT" => {
                self.stopping = true;
                format!(
                    "OK next={} clicks={}",
                    self.scheduler.next_due().map_or(0, |due| due as u64),
                    self.scheduler.click_count(),
                )
            }
            _ => "ERROR:unknown-command".into(),
        };
        if self.stopping && !self.scheduler.busy() {
            return (reply, Flow::Stop);
        }
        (reply, Flow::Continue)
    }

    fn handle(&mut self, event: Event) -> Flow {
        match event {
            Event::Action(action) => return self.act(action),
            Event::Control {
                command,
                reply,
                written,
            } => {
                let (answer, flow) = self.control(command.trim());
                let _ = reply.send(answer);
                if let Flow::Stop = flow {
                    // Do not exit before the caller has its answer.
                    let _ = written.recv_timeout(Duration::from_secs(1));
                }
                return flow;
            }
            Event::Done { job, detail } => {
                if let Some(detail) = detail {
                    self.log.line(&format!("{job:?} failed: {detail}"));
                }
                let settings = self.read_if_changed();
                self.scheduler.finished(settings, now());
                if self.stopping {
                    return Flow::Stop;
                }
                if let Some(job) = self.pending.take() {
                    self.start(job);
                }
            }
            Event::UpdateCheckDone { detail } => {
                if let Some(detail) = detail {
                    self.log.line(&format!("update check failed: {detail}"));
                    self.update_check.finished(true, now());
                    if matches!(self.update_check, UpdateCheck::Waiting { .. }) {
                        self.log.line("update check will retry once in 5 minutes");
                    }
                } else if let Some(started_at) = self.update_check.finished(false, now()) {
                    if let Some(version) =
                        read_pending_update(&self.pending_update_path(), started_at)
                    {
                        self.log.line(&format!("update available: {version}"));
                        self.reload();
                        let view = self.view();
                        // Windows installs from the notification; the AppImage
                        // download dialog opens instead of a Windows installer.
                        let template = if cfg!(windows) {
                            view.labels.update_body
                        } else {
                            view.labels.update_body_appimage
                        };
                        let body = template.replace("{version}", &version);
                        self.desktop.notify_update(view.labels.update_title, &body);
                    }
                }
            }
            Event::Click => {
                if let Some(trigger) = self.scheduler.click() {
                    self.start(Job::Shuffle(trigger));
                }
            }
            #[cfg(unix)]
            Event::Bus(Some(message)) => {
                if let Some(action) = self.desktop.handle(*message) {
                    return self.act(action);
                }
            }
            #[cfg(unix)]
            Event::Bus(None) => {
                // The session is over; a later login starts a fresh agent.
                self.log.line("session bus closed");
                return Flow::Stop;
            }
        }
        Flow::Continue
    }

    fn run(&mut self, events: &Receiver<Event>) {
        loop {
            self.reload();
            let time = now();
            if let Some(trigger) = self.scheduler.poll(time, platform::local_time()) {
                self.start(Job::Shuffle(trigger));
            }
            if !self.stopping && self.update_check.poll(time) {
                self.log.line("check for updates");
                runner::check_update(
                    &self.options.app,
                    UPDATE_CHECK_TIMEOUT,
                    self.log.file(),
                    self.events.clone(),
                );
            }
            let tick = Duration::from_secs_f64(scheduler::TICK);
            if self.scheduler.idle_wanted() && self.last_idle_check.elapsed() >= tick {
                self.last_idle_check = Instant::now();
                let idle = self.desktop.idle_seconds();
                if let Some(trigger) = self.scheduler.idle_sample(idle) {
                    self.start(Job::Shuffle(trigger));
                }
            }
            self.desktop
                .listen_for_clicks(self.scheduler.clicks_wanted());
            if self.app_cursor_wanted() && self.last_app_check.elapsed() >= Duration::from_secs(1) {
                self.last_app_check = Instant::now();
                self.poll_foreground_app();
            }
            let view = self.view();
            self.desktop.show(view);
            let desired = self.desired_hotkeys();
            if desired != self.hotkeys_synced {
                self.hotkeys_synced = desired.clone();
                self.desktop.sync_hotkeys(&desired);
            }

            let current = now();
            let mut wait = self.scheduler.wait_for(current);
            if self.app_cursor_wanted() {
                // Focus changes are only seen on a look, as in the window.
                wait = wait.min(Duration::from_secs(1));
            }
            if let Some(update_wait) = self.update_check.wait_for(current) {
                wait = wait.min(update_wait);
            }
            match events.recv_timeout(wait) {
                Ok(event) => match self.handle(event) {
                    Flow::Continue => {}
                    Flow::Stop => return,
                },
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return,
            }
        }
    }
}

/// The seconds of a `--check-tray` command line.
fn tray_check(args: &[OsString]) -> Option<Duration> {
    match args {
        [flag, seconds] if flag == "--check-tray" => {
            let seconds = seconds.to_str()?.parse().ok()?;
            Some(Duration::from_secs(seconds))
        }
        _ => None,
    }
}

/// Cheap change detection for the files the app writes.
fn stat(path: &std::path::Path) -> Option<(SystemTime, u64)> {
    let meta = std::fs::metadata(path).ok()?;
    Some((meta.modified().ok()?, meta.len()))
}

fn main() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    if let Some(wait) = tray_check(&args) {
        return if platform::tray_available(wait) {
            ExitCode::SUCCESS
        } else {
            ExitCode::FAILURE
        };
    }
    let options = match parse_args(args) {
        Ok(options) => options,
        Err(e) => {
            eprintln!("cursor-shuffle-agent: {e}");
            return ExitCode::from(2);
        }
    };
    let _ = std::fs::create_dir_all(&options.config_dir);
    let log = Log::new(options.config_dir.join("agent.log"));
    let (events, receiver) = mpsc::channel();

    let endpoint = match platform::Endpoint::listen(&options.listen, events.clone()) {
        Ok(Some(endpoint)) => endpoint,
        Ok(None) => return ExitCode::SUCCESS, // another agent is running
        Err(e) => {
            log.line(&format!("cannot listen for commands: {e}"));
            return ExitCode::FAILURE;
        }
    };
    log.line(concat!("agent ", env!("CARGO_PKG_VERSION"), " started"));

    let settings = settings::load(&options.config_dir.join("settings.json")).unwrap_or_else(|e| {
        log.line(&format!("cannot read settings: {e}"));
        // Do nothing on our own until the file can be read.
        Settings {
            timer: false,
            ..Settings::default()
        }
    });
    let gesture_config = Arc::new(gestures::GestureConfig::from_settings(&settings));
    let mut scheduler = Scheduler::new(settings, now());
    if options.resume {
        scheduler.resume(options.next, now(), platform::local_time());
    }
    let update_check =
        UpdateCheck::new(platform::update_checks_enabled() && !options.resume, now());
    let desktop = platform::Desktop::new(events.clone(), options.icon_roots.clone());
    let mut agent = Agent {
        scheduler,
        update_check,
        desktop,
        file_state: None,
        themes: Vec::new(),
        themes_state: None,
        pending: None,
        stopping: false,
        last_idle_check: Instant::now(),
        last_open: None,
        last_foreground_app: None,
        last_app_check: Instant::now(),
        installed: Vec::new(),
        installed_state: None,
        hotkeys_synced: Vec::new(),
        log,
        events,
        options,
        gesture_config: gesture_config.clone(),
        gesture_thread: None,
    };
    agent.file_state = stat(&agent.settings_path());
    agent.reload();
    // The window carries the same gestures for its widgets while it is open
    // (the agent is stopped then); alone, the agent carries them system-wide.
    agent.gesture_thread = platform::spawn_gestures(agent.gesture_config.clone());

    agent.run(&receiver);
    // Restore the system cursor before the process goes away.
    agent.gesture_config.request_stop();
    if let Some(thread) = agent.gesture_thread.take() {
        let _ = thread.join();
    }
    // Nobody answers commands from here on.
    drop(receiver);
    endpoint.close();
    agent.log.line("agent stopped");
    ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(list: &[&str]) -> Result<Options, String> {
        parse_args(list.iter().map(OsString::from))
    }

    #[test]
    fn the_app_command_is_everything_after_the_separator() {
        let options = args(&[
            "--config-dir",
            "/c",
            "--listen",
            "/s",
            "--icon-root",
            "/a",
            "--icon-root",
            "/b",
            "--",
            "py",
            "main.py",
            "--config-dir",
        ])
        .unwrap();
        assert_eq!(options.icon_roots.len(), 2);
        assert_eq!(options.app.program, "py");
        assert_eq!(options.app.args, ["main.py", "--config-dir"]);
    }

    #[test]
    fn a_tray_check_takes_seconds_and_nothing_else() {
        let check =
            |list: &[&str]| tray_check(&list.iter().map(OsString::from).collect::<Vec<_>>());
        assert_eq!(
            check(&["--check-tray", "10"]),
            Some(Duration::from_secs(10))
        );
        assert_eq!(check(&["--check-tray"]), None);
        assert_eq!(check(&["--check-tray", "soon"]), None);
        assert_eq!(check(&["--check-tray", "1", "--resume"]), None);
    }

    #[test]
    fn incomplete_command_lines_are_refused() {
        assert!(args(&[]).is_err());
        assert!(args(&["--config-dir", "/c", "--listen", "/s"]).is_err());
        assert!(args(&["--config-dir", "/c", "--listen", "/s", "--"]).is_err());
        assert!(args(&["--config-dir", "/c", "--", "app"]).is_err());
        assert!(args(&["--listen", "/s", "--", "app"]).is_err());
        assert!(args(&["--nope"]).is_err());
    }

    #[test]
    fn update_check_waits_one_minute_then_retries_once_after_five_minutes() {
        let mut check = UpdateCheck::new(true, 100.0);
        assert!(!check.poll(159.0));
        assert_eq!(check.wait_for(159.0), Some(Duration::from_secs(1)));
        assert!(check.poll(160.0));
        assert!(!check.poll(161.0));
        assert_eq!(check.finished(true, 165.0), None);
        assert!(!check.poll(464.0));
        assert!(check.poll(465.0));
        assert_eq!(check.finished(true, 470.0), None);
        assert_eq!(check, UpdateCheck::Done);
        assert!(!check.poll(10_000.0));
    }

    #[test]
    fn update_check_stops_after_success_or_when_disabled() {
        let mut disabled = UpdateCheck::new(false, 100.0);
        assert_eq!(disabled.wait_for(100.0), None);
        assert!(!disabled.poll(10_000.0));

        let mut check = UpdateCheck::new(true, 100.0);
        assert!(check.poll(160.0));
        assert_eq!(check.finished(false, 162.0), Some(160.0));
        assert_eq!(check, UpdateCheck::Done);
        assert_eq!(check.wait_for(162.0), None);
    }

    #[test]
    fn pending_update_must_match_the_current_check_run() {
        let file = std::env::temp_dir().join(format!("agent-update-{}.json", std::process::id()));
        std::fs::write(&file, r#"{"version": "1.2.3", "checked_at": 100.0}"#).unwrap();
        assert_eq!(read_pending_update(&file, 101.0), Some("1.2.3".into()));
        assert_eq!(read_pending_update(&file, 105.0), None);
        std::fs::write(&file, r#"{"version": " ", "checked_at": 200.0}"#).unwrap();
        assert_eq!(read_pending_update(&file, 200.0), None);
        std::fs::remove_file(&file).unwrap();
    }
}
