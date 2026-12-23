//! The part of `settings.json` the agent schedules from.
//!
//! Mirrors `load_settings_file` / `migrate_triggers` in
//! `cursor_shuffle/core/randomizer.py`. The agent only reads the file; the
//! window and the change command are its only writers.

use std::path::Path;

use crate::json::{self, Value};

#[derive(Debug, Clone, PartialEq)]
pub struct Settings {
    pub timer: bool,
    pub clicks: bool,
    pub startup: bool,
    pub schedule: bool,
    pub idle: bool,
    pub interval_secs: f64,
    pub default_mode: bool,
    pub last_random_at: f64,
    pub reset_timer_on_manual: bool,
    pub schedule_times: Vec<(u32, u32)>,
    pub idle_secs: f64,
    pub startup_delay_secs: f64,
    pub clicks_per_shuffle: u32,
    pub click_counter: u32,
    pub active_theme: String,
    pub language: String,
}

impl Default for Settings {
    fn default() -> Self {
        Self::from_json(&Value::Obj(Vec::new()))
    }
}

/// Python's `int(value)`, clamped, with the fallback for unusable values.
fn int_in(value: Option<&Value>, min: i64, max: i64, fallback: i64) -> i64 {
    let number = match value {
        None => Some(fallback),
        Some(Value::Bool(b)) => Some(*b as i64),
        Some(Value::Num(n)) if n.is_finite() => Some(n.trunc() as i64),
        Some(Value::Str(s)) => s.trim().parse::<i64>().ok(),
        Some(_) => None,
    };
    number.unwrap_or(fallback).clamp(min, max)
}

fn float_of(value: Option<&Value>) -> f64 {
    let number = match value {
        Some(Value::Num(n)) => *n,
        Some(Value::Str(s)) => s.trim().parse().unwrap_or(0.0),
        _ => 0.0,
    };
    if number.is_finite() {
        number
    } else {
        0.0
    }
}

/// `HH:MM` entries, ignoring anything else.
pub fn parse_schedule_times(raw: &str) -> Vec<(u32, u32)> {
    let digits = |s: &str| !s.is_empty() && s.len() <= 2 && s.bytes().all(|b| b.is_ascii_digit());
    let mut times: Vec<(u32, u32)> = raw
        .split(',')
        .filter_map(|part| {
            let (h, m) = part.trim().split_once(':')?;
            if !digits(h) || !digits(m) || m.len() != 2 {
                return None;
            }
            let (h, m) = (h.parse::<u32>().ok()?, m.parse::<u32>().ok()?);
            (h < 24 && m < 60).then_some((h, m))
        })
        .collect();
    times.sort_unstable();
    times.dedup();
    times
}

const TRIGGER_IDS: [&str; 6] = ["timer", "clicks", "startup", "schedule", "per_role", "idle"];

fn legacy_mode_triggers(mode: &str) -> &'static [&'static str] {
    match mode {
        "per_click" => &["timer", "clicks"],
        "per_role" => &["timer", "per_role"],
        _ => &["timer"],
    }
}

impl Settings {
    pub fn from_json(data: &Value) -> Self {
        let get = |key: &str| data.get(key);

        let mut triggers: Vec<&str> = match get("shuffle_triggers") {
            None => vec!["timer", "per_role"],
            Some(Value::Arr(items)) => items
                .iter()
                .filter_map(Value::as_str)
                .filter(|t| TRIGGER_IDS.contains(t))
                .collect(),
            Some(_) => Vec::new(),
        };
        // A pre-triggers (2.0) file has neither key and must migrate. (No file
        // at all also lands here and ends up with the timer, as in Python.)
        let migrated = match get("triggers_migrated") {
            Some(value) => value.truthy(),
            None => get("shuffle_triggers").is_some(),
        };
        if !migrated {
            let mode = match get("shuffle_mode") {
                None => "theme_bag",
                Some(value) => value.as_str().unwrap_or(""),
            };
            triggers = legacy_mode_triggers(mode).to_vec();
            if !get("random_enabled").is_none_or(Value::truthy) {
                triggers.retain(|t| *t != "timer");
            }
        }
        if get("random_on_start").is_some_and(Value::truthy) {
            triggers.push("startup");
        }
        let has = |id: &str| triggers.contains(&id);

        let schedule_text = get("schedule_times")
            .and_then(Value::as_str)
            .unwrap_or("08:00,12:00,18:00");

        Self {
            timer: has("timer"),
            clicks: has("clicks"),
            startup: has("startup"),
            schedule: has("schedule"),
            idle: has("idle"),
            interval_secs: 60.0 * int_in(get("interval_minutes"), 1, 1440, 30) as f64,
            default_mode: get("default_mode").is_some_and(Value::truthy),
            last_random_at: float_of(get("last_random_at")),
            reset_timer_on_manual: get("reset_timer_on_manual").is_none_or(Value::truthy),
            schedule_times: parse_schedule_times(schedule_text),
            idle_secs: 60.0 * int_in(get("idle_minutes"), 1, 480, 5) as f64,
            startup_delay_secs: int_in(get("startup_delay_seconds"), 0, 60, 1) as f64,
            clicks_per_shuffle: int_in(get("clicks_per_shuffle"), 1, 100, 5) as u32,
            click_counter: int_in(get("shuffle_click_counter"), 0, 1_000_000, 0) as u32,
            active_theme: get("active_theme")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned(),
            language: get("language")
                .and_then(Value::as_str)
                .unwrap_or("auto")
                .to_owned(),
        }
    }
}

/// The Quick Apply entries the window last showed, as `(id, name)`. The app
/// writes them next to the settings; anything unusable is left out.
pub fn load_themes(path: &Path) -> Vec<(String, String)> {
    let Ok(text) = std::fs::read_to_string(path) else {
        return Vec::new();
    };
    let Ok(Value::Arr(entries)) = json::parse(&text) else {
        return Vec::new();
    };
    entries
        .iter()
        .filter_map(|entry| {
            let id = entry.get("id")?.as_str()?;
            // The id goes on a command line: it must not read as an option.
            if id.is_empty() || id.starts_with('-') || id.contains('\0') {
                return None;
            }
            let name = entry.get("name").and_then(Value::as_str).unwrap_or(id);
            Some((id.to_owned(), name.to_owned()))
        })
        .take(32)
        .collect()
}

/// Read the file. A missing file means a fresh install (defaults); a broken one
/// is an error so the caller can keep what it already has.
pub fn load(path: &Path) -> Result<Settings, String> {
    let text = match std::fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Settings::default()),
        Err(e) => return Err(e.to_string()),
    };
    match json::parse(&text)? {
        data @ Value::Obj(_) => Ok(Settings::from_json(&data)),
        _ => Err("not a JSON object".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings(text: &str) -> Settings {
        Settings::from_json(&json::parse(text).unwrap())
    }

    #[test]
    fn quick_apply_entries_skip_unusable_ids() {
        let dir = std::env::temp_dir().join(format!("agent-themes-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("tray_themes.json");
        std::fs::write(
            &file,
            r#"[{"id": "a", "name": "A"}, {"id": "--quit"}, {"id": ""}, {"name": "x"}, {"id": "b"}]"#,
        )
        .unwrap();
        let themes = load_themes(&file);
        std::fs::remove_dir_all(&dir).unwrap();
        assert_eq!(themes, [("a".into(), "A".into()), ("b".into(), "b".into())]);
        assert!(load_themes(&dir.join("missing")).is_empty());
    }

    #[test]
    fn fresh_install_uses_the_python_defaults() {
        let s = Settings::default();
        assert!(s.timer && !s.clicks && !s.startup && !s.schedule && !s.idle);
        assert_eq!(s.interval_secs, 1800.0);
        assert_eq!(s.schedule_times, [(8, 0), (12, 0), (18, 0)]);
        assert!(s.reset_timer_on_manual);
    }

    #[test]
    fn migrates_legacy_files_like_python() {
        let s = settings(r#"{"shuffle_mode": "per_click", "random_enabled": true}"#);
        assert!(s.timer && s.clicks);
        let s = settings(r#"{"shuffle_mode": "per_click", "random_enabled": false}"#);
        assert!(!s.timer && s.clicks);
        let s = settings(r#"{"shuffle_triggers": [], "random_on_start": true}"#);
        assert!(s.startup && !s.timer);
    }

    #[test]
    fn clamps_and_tolerates_odd_values() {
        let s = settings(
            r#"{"interval_minutes": "0", "idle_minutes": 9999, "clicks_per_shuffle": null,
                "last_random_at": "12.5", "default_mode": 1}"#,
        );
        assert_eq!(s.interval_secs, 60.0);
        assert_eq!(s.idle_secs, 480.0 * 60.0);
        assert_eq!(s.clicks_per_shuffle, 5);
        assert_eq!(s.last_random_at, 12.5);
        assert!(s.default_mode);
    }

    #[test]
    fn schedule_times_match_the_python_pattern() {
        assert_eq!(
            parse_schedule_times(" 9:05,23:59, 24:00,7:5,xx,09:05,"),
            [(9, 5), (23, 59)]
        );
    }
}
