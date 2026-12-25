//! Tray menu labels: the window's own strings (`core/i18n.py`).

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Labels {
    pub open: &'static str,
    pub shuffle: &'static str,
    pub default_cursor: &'static str,
    pub quick_apply: &'static str,
    pub quit: &'static str,
    pub update_title: &'static str,
    pub update_body: &'static str,
    /// Linux (AppImage): the click opens the download dialog, not an installer.
    pub update_body_appimage: &'static str,
}

const EN: Labels = Labels {
    open: "Open Cursor Shuffle",
    shuffle: "Shuffle Now",
    default_cursor: "System Default",
    quick_apply: "Quick Apply",
    quit: "Quit",
    update_title: "Cursor Shuffle update available",
    update_body: "Version {version} is available. Click this notification to install it directly.",
    update_body_appimage:
        "Version {version} is available. Click this notification to view the update.",
};

const VI: Labels = Labels {
    open: "Mở Cursor Shuffle",
    shuffle: "Shuffle ngay",
    default_cursor: "Mặc định hệ thống",
    quick_apply: "Áp dụng nhanh",
    quit: "Thoát",
    update_title: "Đã có bản cập nhật Cursor Shuffle",
    update_body: "Đã có phiên bản {version}. Nhấn thông báo này để cài đặt trực tiếp.",
    update_body_appimage: "Đã có phiên bản {version}. Nhấn thông báo này để xem cập nhật.",
};

/// `language` is the setting; "auto" follows the system like the window.
/// `system_is_vietnamese` is asked when no locale variable is set, which is
/// the usual case on Windows.
pub fn labels(
    language: &str,
    env: impl Fn(&str) -> Option<String>,
    system_is_vietnamese: impl FnOnce() -> bool,
) -> Labels {
    let vietnamese = match language {
        "vi" => true,
        "auto" => prefers_vietnamese(env, system_is_vietnamese),
        _ => false,
    };
    if vietnamese {
        VI
    } else {
        EN
    }
}

/// `_system_languages` and `Translator._resolve_lang` in `core/i18n.py`.
fn prefers_vietnamese(
    env: impl Fn(&str) -> Option<String>,
    system_is_vietnamese: impl FnOnce() -> bool,
) -> bool {
    let set = |name: &str| env(name).filter(|value| !value.is_empty());
    let locale = ["LC_ALL", "LC_MESSAGES", "LANG"]
        .into_iter()
        .find_map(set)
        .unwrap_or_default();
    // For these, gettext does not look at LANGUAGE either.
    if matches!(locale.split('.').next(), Some("C" | "POSIX")) {
        return false;
    }
    let languages = set("LANGUAGE").unwrap_or(locale);
    if languages.is_empty() {
        return system_is_vietnamese();
    }
    // The first of the listed languages that there are labels for.
    languages
        .split(':')
        .map(|language| {
            let code = language.split(['-', '_', '.', '@']).next();
            code.unwrap_or_default().to_lowercase()
        })
        .find(|code| code == "vi" || code == "en")
        .is_some_and(|code| code == "vi")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn vietnamese(vars: &[(&str, &str)], system: bool) -> bool {
        let env = |name: &str| {
            let var = vars.iter().find(|(key, _)| *key == name);
            var.map(|(_, value)| value.to_string())
        };
        labels("auto", env, || system).quit == VI.quit
    }

    #[test]
    fn the_setting_wins_over_the_system() {
        let env = |name: &str| (name == "LANG").then(|| "vi_VN.UTF-8".to_string());
        assert_eq!(labels("auto", env, || false).open, "Mở Cursor Shuffle");
        assert_eq!(labels("en", env, || true).open, "Open Cursor Shuffle");
        assert_eq!(labels("vi", |_| None, || false).quit, "Thoát");
    }

    #[test]
    fn auto_follows_the_locale_like_python() {
        assert!(vietnamese(&[("LANG", "vi_VN.UTF-8")], false));
        assert!(!vietnamese(&[("LANG", "en_US.UTF-8")], true));
        // LC_ALL goes before LC_MESSAGES, and that before LANG.
        assert!(!vietnamese(
            &[("LC_ALL", "en_US"), ("LANG", "vi_VN")],
            false
        ));
        assert!(vietnamese(
            &[("LC_MESSAGES", "vi_VN"), ("LANG", "en_US")],
            false
        ));
        assert!(vietnamese(&[("LC_ALL", ""), ("LANG", "vi_VN")], false));
        // LANGUAGE lists preferences; unknown languages are passed over.
        assert!(vietnamese(
            &[("LANGUAGE", "fr:vi:en"), ("LANG", "en_US")],
            false
        ));
        assert!(!vietnamese(
            &[("LANGUAGE", "en:vi"), ("LANG", "vi_VN")],
            false
        ));
        assert!(!vietnamese(
            &[("LANGUAGE", "vi"), ("LANG", "C.UTF-8")],
            true
        ));
        assert!(!vietnamese(&[("LANG", "fr_FR")], true));
    }

    #[test]
    fn without_a_locale_the_system_language_decides() {
        assert!(vietnamese(&[], true));
        assert!(!vietnamese(&[], false));
    }
}
