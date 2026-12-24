//! Global hotkeys while the window is closed: the shuffle hotkey and the
//! per-pack hotkeys, registered with `RegisterHotKey` on Windows. Linux
//! keeps using the desktop's own keybindings, which run the app's CLI.
//!
//! Accelerators are the portable spellings the window stores: the Windows
//! form (`Ctrl+Alt+R`) and the GNOME form (`<Primary><Alt>r`) alike, as
//! `PlatformBackend._parse_hotkey` in `cursor_shuffle/platforms/windows.py`
//! reads them. Only combinations with a modifier and a key register; a
//! bare key would swallow the key system-wide.

/// What a pressed hotkey asks the main loop to do.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HotkeyAction {
    /// The global shuffle hotkey: "Shuffle Now".
    Shuffle,
    /// A per-pack hotkey: apply this theme id.
    Apply(String),
}

/// One registered combination. `id` is the value `RegisterHotKey` takes
/// and `WM_HOTKEY` reports back in `wparam`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HotkeyBinding {
    pub id: u32,
    /// `MOD_*` flags, always with `MOD_NOREPEAT` so a held key fires once.
    pub modifiers: u32,
    /// A virtual-key code.
    pub vk: u32,
    pub action: HotkeyAction,
}

/// Win32 `MOD_*` flags.
pub const MOD_ALT: u32 = 0x0001;
pub const MOD_CONTROL: u32 = 0x0002;
pub const MOD_SHIFT: u32 = 0x0004;
pub const MOD_WIN: u32 = 0x0008;
pub const MOD_NOREPEAT: u32 = 0x8000;

fn vk_for(key: &str) -> Option<u32> {
    let bytes = key.as_bytes();
    match bytes {
        [letter @ b'a'..=b'z'] => return Some(0x41 + u32::from(letter - b'a')),
        [digit @ b'0'..=b'9'] => return Some(0x30 + u32::from(digit - b'0')),
        _ => {}
    }
    let number = key.strip_prefix('f')?.parse::<u8>().ok()?;
    if (1..=12).contains(&number) {
        return Some(0x6F + u32::from(number));
    }
    Some(match key {
        "up" => 0x26,
        "down" => 0x28,
        "left" => 0x25,
        "right" => 0x27,
        "space" => 0x20,
        "enter" | "return" => 0x0D,
        "tab" => 0x09,
        "esc" | "escape" => 0x1B,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" => 0x21,
        "pagedown" => 0x22,
        "insert" => 0x2D,
        "delete" => 0x2E,
        "backspace" => 0x08,
        "plus" => 0x2B,
        _ => return None,
    })
}

/// Parse an accelerator into `(modifiers, vk)`, or `None` when it names no
/// key, no modifier, or an unknown part.
pub fn parse_accel(accel: &str) -> Option<(u32, u32)> {
    let mut modifiers = 0;
    let mut vk = None;
    for part in accel.split(|c| c == '<' || c == '>' || c == '+') {
        let part = part.trim().to_lowercase();
        if part.is_empty() {
            continue;
        }
        match part.as_str() {
            "ctrl" | "control" | "primary" => modifiers |= MOD_CONTROL,
            "alt" => modifiers |= MOD_ALT,
            "shift" => modifiers |= MOD_SHIFT,
            "win" | "windows" | "super" | "meta" => modifiers |= MOD_WIN,
            _ => vk = Some(vk_for(&part)?),
        }
    }
    if modifiers == 0 {
        return None;
    }
    Some((modifiers | MOD_NOREPEAT, vk?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_both_spellings() {
        let ctrl_alt_r = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT;
        assert_eq!(parse_accel("Ctrl+Alt+R"), Some((ctrl_alt_r, 0x52)));
        assert_eq!(parse_accel("<Primary><Alt>r"), Some((ctrl_alt_r, 0x52)));
        assert_eq!(
            parse_accel("Ctrl+Shift+1"),
            Some((MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x31))
        );
        assert_eq!(
            parse_accel("Win+F12"),
            Some((MOD_WIN | MOD_NOREPEAT, 0x7B))
        );
        assert_eq!(
            parse_accel("Alt+Space"),
            Some((MOD_ALT | MOD_NOREPEAT, 0x20))
        );
    }

    #[test]
    fn rejects_bare_unknown_and_keyless_accels() {
        for bad in ["R", "<Alt>", "Ctrl+Alt", "Ctrl+Alt+Banana", "", "  "] {
            assert_eq!(parse_accel(bad), None, "{bad:?}");
        }
    }
}
