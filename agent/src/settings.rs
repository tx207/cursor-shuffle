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
    pub schedule: bool,
    pub idle: bool,
    pub interval_secs: f64,
    pub default_mode: bool,
    pub last_random_at: f64,
    pub reset_timer_on_manual: bool,
    pub schedule_times: Vec<(u32, u32)>,
    pub idle_secs: f64,
    pub clicks_per_shuffle: u32,
    pub click_counter: u32,
    pub active_theme: String,
    pub language: String,
    /// The global shuffle hotkey, in the window's `Ctrl+Alt+R` spelling.
    pub hotkey: String,
    /// Per-pack hotkeys: theme id to accelerator, as `pack_hotkeys` stores them.
    pub pack_hotkeys: Vec<(String, String)>,
    /// Per-app cursor rules: normalized app id to theme id.
    pub app_cursor_mappings: Vec<(String, String)>,
    /// Hide the pointer while typing, as in the window.
    pub hide_cursor_while_typing: bool,
    /// Milliseconds after the last keypress before the pointer returns.
    pub typing_cursor_delay_ms: u64,
    /// Enlarge the pointer briefly after a vigorous shake.
    pub shake_cursor_enlarge: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Self::from_json(&Value::Obj(Vec::new()))
    }
}

/// A numeric setting as `sanitize_settings` reads it: Python's `float(value)`
/// where that gives a finite number.
fn number(value: Option<&Value>) -> Option<f64> {
    let number = match value? {
        Value::Bool(b) => f64::from(u8::from(*b)),
        Value::Num(n) => *n,
        Value::Str(s) => s.trim().parse().ok()?,
        _ => return None,
    };
    number.is_finite().then_some(number)
}

fn int_in(value: Option<&Value>, min: i64, max: i64, fallback: i64) -> i64 {
    number(value)
        .map_or(fallback, |n| n.trunc() as i64)
        .clamp(min, max)
}

/// A `str -> str` settings object, as `sanitize_settings` reads it: entries
/// with a non-string key or value, or an empty value, are dropped.
fn string_map(value: Option<&Value>) -> Vec<(String, String)> {
    let Some(Value::Obj(members)) = value else {
        return Vec::new();
    };
    members
        .iter()
        .filter_map(|(key, value)| {
            let value = value.as_str()?.trim();
            (!key.is_empty() && !value.is_empty()).then(|| (key.clone(), value.to_owned()))
        })
        .collect()
}

/// `app_cursor_mappings` as `sanitize_app_cursor_mappings` stores it: the app
/// id is trimmed and lower-cased, so `Firefox` and `firefox` are one rule.
fn app_cursor_mappings(value: Option<&Value>) -> Vec<(String, String)> {
    string_map(value)
        .into_iter()
        .filter_map(|(key, value)| {
            let key = key.trim().to_lowercase();
            (!key.is_empty()).then_some((key, value))
        })
        .collect()
}

/// An on/off setting: only true, false, 1 and 0 count.
fn flag(value: Option<&Value>, fallback: bool) -> bool {
    match value {
        Some(Value::Bool(b)) => *b,
        Some(Value::Num(n)) if *n == 0.0 || *n == 1.0 => *n == 1.0,
        _ => fallback,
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

const TRIGGER_IDS: [&str; 5] = ["timer", "clicks", "schedule", "per_role", "idle"];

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
            Some(value) => flag(Some(value), true),
            None => get("shuffle_triggers").is_some(),
        };
        if !migrated {
            let mode = get("shuffle_mode").and_then(Value::as_str);
            triggers = legacy_mode_triggers(mode.unwrap_or("theme_bag")).to_vec();
            if !flag(get("random_enabled"), true) {
                triggers.retain(|t| *t != "timer");
            }
        }
        let has = |id: &str| triggers.contains(&id);

        let schedule_text = get("schedule_times")
            .and_then(Value::as_str)
            .unwrap_or("08:00,12:00,18:00");

        // The interval used to be whole minutes; convert legacy files once.
        let interval_secs = match get("interval_seconds") {
            Some(value) => int_in(Some(value), 30, 86_400, 1800) as f64,
            None => match number(get("interval_minutes")) {
                Some(minutes) => (60.0 * minutes).clamp(30.0, 86_400.0),
                None => 1800.0,
            },
        };

        Self {
            timer: has("timer"),
            clicks: has("clicks"),
            schedule: has("schedule"),
            idle: has("idle"),
            interval_secs,
            default_mode: flag(get("default_mode"), false),
            last_random_at: number(get("last_random_at")).unwrap_or(0.0),
            reset_timer_on_manual: flag(get("reset_timer_on_manual"), true),
            schedule_times: parse_schedule_times(schedule_text),
            idle_secs: 60.0 * int_in(get("idle_minutes"), 1, 480, 5) as f64,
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
            hotkey: get("hotkey")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|text| !text.is_empty())
                .unwrap_or("Ctrl+Alt+R")
                .to_owned(),
            pack_hotkeys: string_map(get("pack_hotkeys")),
            app_cursor_mappings: app_cursor_mappings(get("app_cursor_mappings")),
            hide_cursor_while_typing: flag(get("hide_cursor_while_typing"), true),
            typing_cursor_delay_ms: int_in(get("typing_cursor_delay_ms"), 250, 10_000, 1500)
                as u64,
            shake_cursor_enlarge: flag(get("shake_cursor_enlarge"), true),
        }
    }
}

/// One entry of the Quick Apply list.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QuickTheme {
    pub id: String,
    pub name: String,
    /// The id that is in use instead when the user has changed cursors in the
    /// pack, as the app then applies a copy of it.
    pub copy: String,
}

impl QuickTheme {
    /// Whether `theme`, the one in use, is this pack.
    pub fn is_active(&self, theme: &str) -> bool {
        !theme.is_empty() && (theme == self.id || theme == self.copy)
    }
}

/// The Quick Apply entries the window last showed. The app writes them next to
/// the settings; anything unusable is left out.
pub fn load_themes(path: &Path) -> Vec<QuickTheme> {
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
            let text = |key| entry.get(key).and_then(Value::as_str);
            Some(QuickTheme {
                id: id.to_owned(),
                name: text("name").unwrap_or(id).to_owned(),
                copy: text("copy").unwrap_or("").to_owned(),
            })
        })
        .take(32)
        .collect()
}

/// Every pack the window last scanned, as ids only. The app writes this next
/// to the Quick Apply list so hotkeys and per-app rules can tell a pack that
/// is still installed from one that was removed; a missing or broken file
/// simply leaves the caller with what it already has.
pub fn load_installed_ids(path: &Path) -> Vec<String> {
    let Ok(text) = std::fs::read_to_string(path) else {
        return Vec::new();
    };
    let Ok(Value::Arr(entries)) = json::parse(&text) else {
        return Vec::new();
    };
    entries
        .iter()
        .filter_map(|entry| {
            let id = entry.as_str()?;
            // The id goes on a command line: it must not read as an option.
            if id.is_empty() || id.starts_with('-') || id.contains('\0') {
                return None;
            }
            Some(id.to_owned())
        })
        .collect()
}

/// Read the file. A missing file means a fresh install (defaults); a broken one
/// is an error so the caller can keep what it already has.
pub fn load(path: &Path) -> Result<Settings, String> {
    // The app writes a file name that is not UTF-8 as its raw bytes.
    let text = match std::fs::read(path) {
        Ok(bytes) => String::from_utf8_lossy(&bytes).into_owned(),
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
            r#"[{"id": "a", "name": "A", "copy": "CursorShuffle-a"}, {"id": "--quit"},
                {"id": ""}, {"name": "x"}, {"id": "b"}]"#,
        )
        .unwrap();
        let themes = load_themes(&file);
        std::fs::remove_dir_all(&dir).unwrap();
        let entry = |id: &str, name: &str, copy: &str| QuickTheme {
            id: id.into(),
            name: name.into(),
            copy: copy.into(),
        };
        assert_eq!(
            themes,
            [entry("a", "A", "CursorShuffle-a"), entry("b", "b", "")]
        );
        assert!(load_themes(&dir.join("missing")).is_empty());
    }

    #[test]
    fn fresh_install_uses_the_python_defaults() {
        let s = Settings::default();
        assert!(s.timer && !s.clicks && !s.schedule && !s.idle);
        assert_eq!(s.interval_secs, 1800.0);
        assert_eq!(s.schedule_times, [(8, 0), (12, 0), (18, 0)]);
        assert!(s.reset_timer_on_manual);
        // Both pointer gestures default on, like the window's defaults.
        assert!(s.hide_cursor_while_typing && s.shake_cursor_enlarge);
        assert_eq!(s.typing_cursor_delay_ms, 1500);
    }

    #[test]
    fn pointer_gestures_are_read_like_python_sanitizes_them() {
        let s = settings(
            r#"{"hide_cursor_while_typing": false, "shake_cursor_enlarge": 0,
                "typing_cursor_delay_ms": 99999}"#,
        );
        assert!(!s.hide_cursor_while_typing && !s.shake_cursor_enlarge);
        assert_eq!(s.typing_cursor_delay_ms, 10_000);
        let s = settings(r#"{"typing_cursor_delay_ms": "soon", "hide_cursor_while_typing": "no"}"#);
        assert_eq!(s.typing_cursor_delay_ms, 1500);
        assert!(s.hide_cursor_while_typing);
    }

    #[test]
    fn migrates_legacy_files_like_python() {
        let s = settings(r#"{"shuffle_mode": "per_click", "random_enabled": true}"#);
        assert!(s.timer && s.clicks);
        let s = settings(r#"{"shuffle_mode": "per_click", "random_enabled": false}"#);
        assert!(!s.timer && s.clicks);
        let s = settings(r#"{"shuffle_triggers": [], "random_on_start": true}"#);
        assert!(!s.timer);
    }

    #[test]
    fn clamps_and_tolerates_odd_values() {
        let s = settings(
            r#"{"interval_seconds": 0, "idle_minutes": 9999, "clicks_per_shuffle": null,
                "last_random_at": "12.5", "default_mode": 1}"#,
        );
        assert_eq!(s.interval_secs, 30.0);
        assert_eq!(s.idle_secs, 480.0 * 60.0);
        assert_eq!(s.clicks_per_shuffle, 5);
        assert_eq!(s.last_random_at, 12.5);
        assert!(s.default_mode);
    }

    #[test]
    fn a_wrong_type_means_the_default_as_in_python() {
        let s = settings(
            r#"{"default_mode": "false", "reset_timer_on_manual": "no", "random_on_start": 2,
                "shuffle_triggers": "timer", "interval_minutes": [5], "schedule_times": 8}"#,
        );
        assert!(!s.default_mode && s.reset_timer_on_manual && !s.timer);
        assert_eq!(s.interval_secs, 1800.0);
        assert_eq!(s.schedule_times.len(), 3);
    }

    #[test]
    fn a_name_that_is_not_utf8_does_not_make_the_file_unreadable() {
        let file = std::env::temp_dir().join(format!("agent-odd-{}.json", std::process::id()));
        std::fs::write(
            &file,
            b"{\"active_theme\": \"Odd\xff\", \"interval_seconds\": 300}",
        )
        .unwrap();
        let settings = load(&file);
        std::fs::remove_file(&file).unwrap();
        assert_eq!(settings.unwrap().interval_secs, 300.0);
    }

    #[test]
    fn hotkeys_and_app_rules_are_read_like_python_sanitizes_them() {
        let s = settings(
            r#"{"hotkey": "  Ctrl+Shift+K ", "gnome_shortcut": "<Primary><Alt>r",
                "pack_hotkeys": {"a": "Ctrl+Alt+1", "b": "", "c": 2, "": "Ctrl+Alt+2"},
                "app_cursor_mappings": {" Firefox ": "a", "code": "b", "x": " ", "y": 3}}"#,
        );
        assert_eq!(s.hotkey, "Ctrl+Shift+K");
        assert_eq!(s.pack_hotkeys, [("a".to_owned(), "Ctrl+Alt+1".to_owned())]);
        assert_eq!(
            s.app_cursor_mappings,
            [
                ("firefox".to_owned(), "a".to_owned()),
                ("code".to_owned(), "b".to_owned())
            ]
        );
        let bare = settings(r#"{"hotkey": "  ", "pack_hotkeys": [], "app_cursor_mappings": {}}"#);
        assert_eq!(bare.hotkey, "Ctrl+Alt+R");
        assert!(bare.pack_hotkeys.is_empty() && bare.app_cursor_mappings.is_empty());
    }

    #[test]
    fn installed_ids_skip_unusable_entries() {
        let dir = std::env::temp_dir().join(format!("agent-installed-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("installed_themes.json");
        std::fs::write(&file, r#"["a", "--quit", "", 4, "b"]"#).unwrap();
        assert_eq!(load_installed_ids(&file), ["a", "b"]);
        assert!(load_installed_ids(&dir.join("missing")).is_empty());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn schedule_times_match_the_python_pattern() {
        assert_eq!(
            parse_schedule_times(" 9:05,23:59, 24:00,7:5,xx,09:05,"),
            [(9, 5), (23, 59)]
        );
    }
}
