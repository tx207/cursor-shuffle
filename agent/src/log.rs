//! A small log file next to the settings; the agent has no window to report in.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::PathBuf;

use crate::scheduler::LocalTime;

const MAX_BYTES: u64 = 256 * 1024;

pub struct Log {
    path: PathBuf,
}

impl Log {
    pub fn new(path: PathBuf) -> Self {
        Self { path }
    }

    /// The log opened for appending and reading back, rotated when large.
    pub fn file(&self) -> Option<File> {
        if std::fs::metadata(&self.path).is_ok_and(|m| m.len() > MAX_BYTES) {
            let _ = std::fs::rename(&self.path, self.path.with_extension("log.1"));
        }
        OpenOptions::new()
            .create(true)
            .append(true)
            .read(true)
            .open(&self.path)
            .ok()
    }

    pub fn line(&self, message: &str) {
        let t: LocalTime = crate::platform::local_time();
        let line = format!(
            "{:04}-{:02}-{:02} {:02}:{:02}:{:02} {message}\n",
            t.year, t.month, t.day, t.hour, t.minute, t.second
        );
        // Not eprint!: a closed pipe must not take the agent down.
        let _ = std::io::stderr().write_all(line.as_bytes());
        if let Some(mut file) = self.file() {
            let _ = file.write_all(line.as_bytes());
        }
    }
}
