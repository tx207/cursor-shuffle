//! Per-application cursor rules while the window is closed: which pack to
//! show when an app is focused. Pure logic, mirroring
//! `cursor_shuffle/core/app_cursor.py`; the platform backends report the
//! focused app's stable id (window class on X11, executable name on
//! Windows/Hyprland), and the main loop asks this module whether a switch
//! is due.
//!
//! Mappings are `(app_id, theme_id)` pairs with the app id already
//! normalized by `settings.rs`. Lookup is exact first, then
//! case-insensitive, so `Firefox` and `firefox` resolve to the same rule.

/// Canonical form of a focused-app id, or `""` when unusable.
pub fn normalize_app_id(app_id: &str) -> String {
    app_id.trim().to_lowercase()
}

/// The pack mapped for `app_id`, or `None` when unmapped.
pub fn mapping_for_app<'a>(mappings: &'a [(String, String)], app_id: &str) -> Option<&'a str> {
    let key = normalize_app_id(app_id);
    if key.is_empty() || mappings.is_empty() {
        return None;
    }
    if let Some((_, theme)) = mappings.iter().find(|(stored, _)| *stored == key) {
        return Some(theme.as_str());
    }
    mappings
        .iter()
        .find(|(stored, _)| normalize_app_id(stored) == key)
        .map(|(_, theme)| theme.as_str())
}

/// Decide which pack the focus change calls for, if any.
///
/// Returns the mapped theme id only when the focused app actually changed,
/// a rule exists for it, the pack is still installed, and it is not already
/// the active pack. Unmapped apps never force a switch (the current cursor
/// is left alone), and nothing happens while System Default pauses the app.
pub fn should_switch(
    previous_app: Option<&str>,
    current_app: Option<&str>,
    mappings: &[(String, String)],
    available_theme_ids: &[String],
    current_theme_id: &str,
    default_mode: bool,
) -> Option<String> {
    if default_mode {
        return None;
    }
    let current = normalize_app_id(current_app?);
    if current.is_empty()
        || previous_app.is_some_and(|previous| normalize_app_id(previous) == current)
    {
        return None;
    }
    let mapped = mapping_for_app(mappings, &current)?;
    if !available_theme_ids.iter().any(|id| id == mapped) {
        return None;
    }
    if mapped == current_theme_id {
        return None;
    }
    Some(mapped.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mappings() -> Vec<(String, String)> {
        vec![
            ("firefox".to_owned(), "web".to_owned()),
            ("code".to_owned(), "editor".to_owned()),
        ]
    }

    fn available() -> Vec<String> {
        ["web", "editor", "other"]
            .into_iter()
            .map(String::from)
            .collect()
    }

    #[test]
    fn a_focus_change_to_a_mapped_app_switches() {
        assert_eq!(
            should_switch(
                Some("other"),
                Some("Firefox"),
                &mappings(),
                &available(),
                "other",
                false
            ),
            Some("web".to_owned())
        );
        // The first focus seen has no previous app.
        assert_eq!(
            should_switch(None, Some("code"), &mappings(), &available(), "web", false),
            Some("editor".to_owned())
        );
    }

    #[test]
    fn the_same_app_never_switches_twice() {
        assert_eq!(
            should_switch(
                Some("firefox"),
                Some("Firefox"),
                &mappings(),
                &available(),
                "other",
                false
            ),
            None
        );
        assert_eq!(
            should_switch(
                Some("firefox"),
                None,
                &mappings(),
                &available(),
                "other",
                false
            ),
            None
        );
    }

    #[test]
    fn unmapped_missing_and_current_packs_stay() {
        assert_eq!(
            should_switch(
                Some("x"),
                Some("unmapped"),
                &mappings(),
                &available(),
                "web",
                false
            ),
            None
        );
        let gone = [("gone".to_owned(), "missing".to_owned())];
        assert_eq!(
            should_switch(Some("x"), Some("gone"), &gone, &available(), "web", false),
            None
        );
        assert_eq!(
            should_switch(
                Some("x"),
                Some("firefox"),
                &mappings(),
                &available(),
                "web",
                false
            ),
            None
        );
    }

    #[test]
    fn default_mode_suppresses_everything() {
        assert_eq!(
            should_switch(
                Some("x"),
                Some("firefox"),
                &mappings(),
                &available(),
                "other",
                true
            ),
            None
        );
    }
}
