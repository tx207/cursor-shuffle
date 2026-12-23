//! The tray menu, the same on both platforms: it mirrors the window's tray menu.

use crate::{Action, View};

pub const OPEN: i32 = 1;
pub const SHUFFLE: i32 = 2;
pub const DEFAULT: i32 = 3;
pub const QUICK: i32 = 4;
pub const SEPARATOR: i32 = 5;
pub const QUIT: i32 = 6;
/// Quick Apply entry `i` has id `THEME + i`.
pub const THEME: i32 = 100;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Item {
    pub id: i32,
    /// Empty for a separator.
    pub label: String,
    pub enabled: bool,
    /// `Some` for entries that show a check mark.
    pub checked: Option<bool>,
    pub submenu: Option<Vec<Item>>,
}

impl Item {
    fn new(id: i32, label: &str) -> Item {
        Item {
            id,
            label: label.to_owned(),
            enabled: true,
            checked: None,
            submenu: None,
        }
    }
}

/// The top level of the menu.
pub fn items(view: &View) -> Vec<Item> {
    let labels = view.labels;
    let themes: Vec<Item> = view
        .themes
        .iter()
        .zip(THEME..)
        .map(|(theme, id)| Item {
            checked: Some(theme.is_active(&view.theme)),
            ..Item::new(id, &theme.name)
        })
        .collect();
    vec![
        Item::new(OPEN, labels.open),
        Item {
            enabled: view.can_shuffle,
            ..Item::new(SHUFFLE, labels.shuffle)
        },
        Item::new(DEFAULT, labels.default_cursor),
        Item {
            enabled: !themes.is_empty(),
            submenu: Some(themes),
            ..Item::new(QUICK, labels.quick_apply)
        },
        Item::new(SEPARATOR, ""),
        Item::new(QUIT, labels.quit),
    ]
}

/// The entry with `id`, at any depth.
#[cfg_attr(windows, allow(dead_code))] // Win32 menus are built in one go.
pub fn find(items: &[Item], id: i32) -> Option<&Item> {
    items.iter().find_map(|item| {
        if item.id == id {
            return Some(item);
        }
        find(item.submenu.as_deref().unwrap_or_default(), id)
    })
}

/// Every id, parents before their submenu.
#[cfg_attr(windows, allow(dead_code))]
pub fn ids(items: &[Item]) -> Vec<i32> {
    items
        .iter()
        .flat_map(|item| {
            let below = ids(item.submenu.as_deref().unwrap_or_default());
            std::iter::once(item.id).chain(below)
        })
        .collect()
}

/// What picking entry `id` asks for.
pub fn action(view: &View, id: i32) -> Option<Action> {
    match id {
        OPEN => Some(Action::Open(None)),
        SHUFFLE => view.can_shuffle.then_some(Action::Shuffle),
        DEFAULT => Some(Action::DefaultCursor),
        QUIT => Some(Action::Quit),
        _ => {
            let index = usize::try_from(id.checked_sub(THEME)?).ok()?;
            Some(Action::Apply(view.themes.get(index)?.id.clone()))
        }
    }
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use crate::settings::QuickTheme;

    fn entry(id: &str, name: &str) -> QuickTheme {
        QuickTheme {
            id: id.into(),
            name: name.into(),
            copy: format!("copy of {id}"),
        }
    }

    pub fn view() -> View {
        View {
            labels: crate::i18n::labels("en", |_| None, || false),
            can_shuffle: true,
            theme: "Bibata_Modern".into(),
            themes: vec![
                entry("Adwaita", "Adwaita"),
                entry("Bibata_Modern", "Bibata Modern"),
            ],
            revision: 1,
        }
    }

    #[test]
    fn mirrors_the_window_tray_menu() {
        let items = items(&view());
        let labels: Vec<&str> = items.iter().map(|i| i.label.as_str()).collect();
        assert_eq!(
            labels,
            [
                "Open Cursor Shuffle",
                "Shuffle Now",
                "System Default",
                "Quick Apply",
                "",
                "Quit"
            ]
        );
        let quick = find(&items, QUICK).unwrap().submenu.as_ref().unwrap();
        assert_eq!(quick[1].checked, Some(true));
        assert_eq!(ids(&items), [1, 2, 3, 4, 100, 101, 5, 6]);
    }

    #[test]
    fn a_changed_copy_checks_its_pack_and_the_default_checks_none() {
        let checked = |theme: &str| {
            let mut view = view();
            view.theme = theme.into();
            let items = items(&view);
            let quick = find(&items, QUICK).unwrap().submenu.clone().unwrap();
            quick.iter().map(|i| i.checked).collect::<Vec<_>>()
        };
        assert_eq!(checked("copy of Adwaita"), [Some(true), Some(false)]);
        assert_eq!(checked(""), [Some(false), Some(false)]);
    }

    #[test]
    fn picks_map_to_actions() {
        let mut view = view();
        assert_eq!(action(&view, SHUFFLE), Some(Action::Shuffle));
        assert_eq!(
            action(&view, THEME + 1),
            Some(Action::Apply("Bibata_Modern".into()))
        );
        assert_eq!(action(&view, THEME + 2), None);
        assert_eq!(action(&view, QUICK), None);
        assert_eq!(action(&view, SEPARATOR), None);
        assert_eq!(action(&view, i32::MIN), None);
        view.can_shuffle = false;
        assert_eq!(action(&view, SHUFFLE), None);
    }
}
