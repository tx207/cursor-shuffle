//! Running the app: the short commands and the window.

use std::ffi::OsString;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::Sender;
use std::thread;
use std::time::{Duration, Instant};

use crate::scheduler::Trigger;
use crate::Event;

/// How to start Cursor Shuffle: `python main.py`, the frozen executable, or the
/// AppImage.
#[derive(Debug, Clone, Default)]
pub struct AppCommand {
    pub program: OsString,
    pub args: Vec<OsString>,
}

impl AppCommand {
    fn command(&self) -> Command {
        let mut command = Command::new(&self.program);
        command.args(&self.args);
        command.stdin(Stdio::null());
        command
    }
}

/// A short command the app runs for the agent.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Job {
    Shuffle(Trigger),
    DefaultCursor,
    /// A theme id from Quick Apply.
    Apply(String),
}

impl Job {
    pub fn trigger(&self) -> Trigger {
        match self {
            Job::Shuffle(trigger) => *trigger,
            Job::DefaultCursor | Job::Apply(_) => Trigger::Select,
        }
    }

    fn args(&self) -> Vec<&str> {
        match self {
            Job::Shuffle(trigger) => match trigger.automatic_name() {
                Some(name) => vec!["--shuffle-force", "--trigger", name],
                None => vec!["--shuffle-force"],
            },
            Job::DefaultCursor => vec!["--default"],
            Job::Apply(id) => vec!["--apply", id],
        }
    }
}

/// Run `job` and report back with [`Event::Done`].
pub fn run(
    app: &AppCommand,
    job: Job,
    timeout: Duration,
    errors: Option<File>,
    events: Sender<Event>,
) {
    // `args` borrows from `job`, so the callback reports a copy.
    let finished = job.clone();
    run_command(app, &job.args(), timeout, errors, move |detail| {
        let _ = events.send(Event::Done {
            job: finished,
            detail,
        });
    });
}

/// Check GitHub Releases once without opening a window and report back with
/// [`Event::UpdateCheckDone`].
pub fn check_update(
    app: &AppCommand,
    timeout: Duration,
    errors: Option<File>,
    events: Sender<Event>,
) {
    run_command(app, &["--check-update"], timeout, errors, move |detail| {
        let _ = events.send(Event::UpdateCheckDone { detail });
    });
}

fn run_command(
    app: &AppCommand,
    args: &[&str],
    timeout: Duration,
    errors: Option<File>,
    on_done: impl FnOnce(Option<String>) + Send + 'static,
) {
    let mut command = app.command();
    command.args(args).stdout(Stdio::null());
    // The command's error messages go to the agent log.
    let logged = errors.and_then(|file| {
        let start = file.metadata().ok()?.len();
        command.stderr(file.try_clone().ok()?);
        Some((file, start))
    });
    if logged.is_none() {
        command.stderr(Stdio::null());
    }
    crate::platform::prepare_change(&mut command);
    let child = command.spawn();
    thread::spawn(move || {
        let outcome = match child {
            Ok(child) => wait(child, timeout),
            Err(e) => Err(format!("cannot start the app: {e}")),
        };
        let detail = outcome.err().map(|reason| {
            let mut text = String::new();
            if let Some((mut file, start)) = logged {
                if file.seek(SeekFrom::Start(start)).is_ok() {
                    let _ = file.take(2000).read_to_string(&mut text);
                }
            }
            match text.trim() {
                "" => reason,
                text => format!("{reason}: {text}"),
            }
        });
        on_done(detail);
    });
}

fn wait(mut child: Child, timeout: Duration) -> Result<(), String> {
    let deadline = Instant::now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => return Ok(()),
            Ok(Some(status)) => return Err(format!("command failed ({status})")),
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
            result => {
                crate::platform::kill_tree(&mut child);
                let _ = child.wait();
                return Err(match result {
                    Err(e) => format!("cannot wait for the command: {e}"),
                    _ => format!("command still running after {} s", timeout.as_secs()),
                });
            }
        }
    }
}

/// Start the window, detached from the agent. `token` is the desktop's
/// permission to take focus (Wayland), when the tray host gave one.
pub fn open(app: &AppCommand, extra_args: &[&str], token: Option<&str>) -> Result<(), String> {
    let mut command = app.command();
    command
        .args(extra_args)
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    if let Some(token) = token {
        command.env("XDG_ACTIVATION_TOKEN", token);
        command.env("DESKTOP_STARTUP_ID", token);
    }
    crate::platform::detach(&mut command);
    let mut child = command.spawn().map_err(|e| e.to_string())?;
    // Reap it when it exits, so no zombie stays behind.
    thread::spawn(move || {
        let _ = child.wait();
    });
    Ok(())
}
