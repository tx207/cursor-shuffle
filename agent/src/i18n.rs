//! Tray menu labels: the window's own strings (`core/i18n.py`).

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Labels {
    pub open: &'static str,
    pub shuffle: &'static str,
    pub default_cursor: &'static str,
    pub quick_apply: &'static str,
    pub quit: &'static str,
}

const EN: Labels = Labels {
    open: "Open Cursor Shuffle",
    shuffle: "Shuffle Now",
    default_cursor: "System Default",
    quick_apply: "Quick Apply",
    quit: "Quit",
};

const VI: Labels = Labels {
    open: "Mở Cursor Shuffle",
    shuffle: "Shuffle ngay",
    default_cursor: "Mặc định hệ thống",
    quick_apply: "Áp dụng nhanh",
    quit: "Thoát",
};

/// `language` is the setting; "auto" follows the environment like the window.
pub fn labels(language: &str, env: impl Fn(&str) -> Option<String>) -> Labels {
    let vietnamese = match language {
        "vi" => true,
        "auto" => ["LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"]
            .iter()
            .any(|name| env(name).is_some_and(|v| v.to_lowercase().starts_with("vi"))),
        _ => false,
    };
    if vietnamese {
        VI
    } else {
        EN
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn auto_follows_the_locale_like_python() {
        let env = |name: &str| (name == "LANG").then(|| "vi_VN.UTF-8".to_string());
        assert_eq!(labels("auto", env).open, "Mở Cursor Shuffle");
        assert_eq!(labels("en", env).open, "Open Cursor Shuffle");
        assert_eq!(labels("auto", |_| None).quit, "Quit");
    }
}
