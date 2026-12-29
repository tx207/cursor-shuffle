//! Pointer gestures while only the agent runs: hide the pointer while the
//! user types, and enlarge it briefly after a vigorous shake (macOS-style).
//!
//! The window carries the same gestures for its own widgets (see
//! `cursor_shuffle/ui/components/cursor_overrides.py`); here they are
//! system-wide, because with the window closed there is nothing else.
//! The detector and the state machine are pure arithmetic so they can be
//! unit-tested; each platform supplies only sampling (pointer position,
//! typing edges) and cursor application.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use crate::settings::Settings;

/// How often the gesture thread samples the pointer and keyboard.
pub const POLL_MS: u64 = 25;
/// How long the enlarged pointer stays big after the shaking stops.
pub const SHAKE_HOLD_MS: u64 = 900;
/// The enlarged cursor's longest side, in pixels.
pub const SHAKE_TARGET_PX: u32 = 112;

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_millis() as u64)
}

/// The gesture switches as read from the settings file.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GestureSettings {
    pub hide_while_typing: bool,
    pub typing_delay_ms: u64,
    pub shake_enlarge: bool,
}

/// Live gesture switches, updated whenever the settings file changes.
pub struct GestureConfig {
    hide_while_typing: AtomicBool,
    typing_delay_ms: AtomicU64,
    shake_enlarge: AtomicBool,
    stop: AtomicBool,
}

impl GestureConfig {
    pub fn from_settings(settings: &Settings) -> Self {
        let config = Self {
            hide_while_typing: AtomicBool::new(true),
            typing_delay_ms: AtomicU64::new(1500),
            shake_enlarge: AtomicBool::new(true),
            stop: AtomicBool::new(false),
        };
        config.update(settings);
        config
    }

    pub fn update(&self, settings: &Settings) {
        self.hide_while_typing
            .store(settings.hide_cursor_while_typing, Ordering::Relaxed);
        self.typing_delay_ms
            .store(settings.typing_cursor_delay_ms, Ordering::Relaxed);
        self.shake_enlarge
            .store(settings.shake_cursor_enlarge, Ordering::Relaxed);
    }

    pub fn snapshot(&self) -> GestureSettings {
        GestureSettings {
            hide_while_typing: self.hide_while_typing.load(Ordering::Relaxed),
            typing_delay_ms: self.typing_delay_ms.load(Ordering::Relaxed),
            shake_enlarge: self.shake_enlarge.load(Ordering::Relaxed),
        }
    }

    pub fn request_stop(&self) {
        self.stop.store(true, Ordering::Relaxed);
    }

    pub fn stop_requested(&self) -> bool {
        self.stop.load(Ordering::Relaxed)
    }
}

/// What the pointer should look like right now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DesiredCursor {
    /// The system's own cursor (restore).
    Normal,
    /// Hidden (typing).
    Hidden,
    /// Enlarged (shaken).
    Enlarged,
}

/// Whether recent pointer movement is a vigorous shake.
///
/// A shake travels a long path in a short window yet ends near where it
/// started — unlike a fast straight move, whose displacement is as large
/// as its path. Mirrors `ShakeDetector` in the window's
/// `cursor_overrides.py`, constants included.
pub struct ShakeDetector {
    samples: VecDeque<(u64, f64, f64)>,
}

impl ShakeDetector {
    pub const WINDOW_MS: u64 = 450;
    pub const MIN_PATH_PX: f64 = 480.0;
    pub const MAX_DISPLACEMENT_RATIO: f64 = 0.40;
    pub const MIN_REVERSALS: usize = 3;
    pub const MIN_SEGMENT_PX: f64 = 6.0;

    pub fn new() -> Self {
        Self {
            samples: VecDeque::new(),
        }
    }

    pub fn clear(&mut self) {
        self.samples.clear();
    }

    pub fn feed(&mut self, x: f64, y: f64, t_ms: u64) -> bool {
        if self.samples.back().is_some_and(|last| t_ms < last.0) {
            self.clear();
        }
        self.samples.push_back((t_ms, x, y));
        let cutoff = t_ms.saturating_sub(Self::WINDOW_MS);
        while self.samples.front().is_some_and(|first| first.0 < cutoff) {
            self.samples.pop_front();
        }
        if self.samples.len() < 4 {
            return false;
        }
        let mut path = 0.0;
        for (a, b) in self.samples.iter().zip(self.samples.iter().skip(1)) {
            path += ((b.1 - a.1).powi(2) + (b.2 - a.2).powi(2)).sqrt();
        }
        if path < Self::MIN_PATH_PX {
            return false;
        }
        let first = *self.samples.front().unwrap();
        let last = *self.samples.back().unwrap();
        let displacement = ((last.1 - first.1).powi(2) + (last.2 - first.2).powi(2)).sqrt();
        if displacement > Self::MAX_DISPLACEMENT_RATIO * path {
            return false;
        }
        // A very long back-and-forth scribble counts even when its direction
        // changes are hard to attribute to a single axis.
        path >= 2.0 * Self::MIN_PATH_PX || self.reversals() >= Self::MIN_REVERSALS
    }

    fn reversals(&self) -> usize {
        let mut count = 0;
        let mut last_x = 0;
        let mut last_y = 0;
        for (a, b) in self.samples.iter().zip(self.samples.iter().skip(1)) {
            let dx = b.1 - a.1;
            if dx.abs() >= Self::MIN_SEGMENT_PX {
                let sign = if dx > 0.0 { 1 } else { -1 };
                if last_x != 0 && sign != last_x {
                    count += 1;
                }
                last_x = sign;
            }
            let dy = b.2 - a.2;
            if dy.abs() >= Self::MIN_SEGMENT_PX {
                let sign = if dy > 0.0 { 1 } else { -1 };
                if last_y != 0 && sign != last_y {
                    count += 1;
                }
                last_y = sign;
            }
        }
        count
    }
}

/// The gesture state machine, shared by both platforms.
pub struct GestureController {
    detector: ShakeDetector,
    enlarged: bool,
    enlarged_until_ms: u64,
    last_key_ms: Option<u64>,
    last_pos: Option<(f64, f64)>,
}

impl GestureController {
    pub fn new() -> Self {
        Self {
            detector: ShakeDetector::new(),
            enlarged: false,
            enlarged_until_ms: 0,
            last_key_ms: None,
            last_pos: None,
        }
    }

    /// Feed one poll sample and return the desired cursor state.
    ///
    /// Priority is shake over typing-hidden, as in the window: a deliberate
    /// shake means "where is my pointer?".
    pub fn sample(
        &mut self,
        pos: Option<(f64, f64)>,
        typing_edge: bool,
        now_ms: u64,
        settings: GestureSettings,
    ) -> DesiredCursor {
        if typing_edge {
            self.last_key_ms = Some(now_ms);
        }
        if settings.shake_enlarge {
            if let Some(p) = pos {
                let moved = self.last_pos.is_none_or(|last| last != p);
                if moved {
                    self.last_pos = Some(p);
                    if self.detector.feed(p.0, p.1, now_ms) {
                        self.enlarged = true;
                    }
                    if self.enlarged {
                        // Still being waved around: stay enlarged a little
                        // longer. Standing still never reaches this branch.
                        self.enlarged_until_ms = now_ms.saturating_add(SHAKE_HOLD_MS);
                    }
                }
            }
        } else {
            self.enlarged = false;
            self.detector.clear();
            if let Some(p) = pos {
                self.last_pos = Some(p);
            }
        }
        if self.enlarged && now_ms >= self.enlarged_until_ms {
            self.enlarged = false;
            self.detector.clear();
        }
        let typing_hidden = settings.hide_while_typing
            && self
                .last_key_ms
                .is_some_and(|t| now_ms.saturating_sub(t) < settings.typing_delay_ms);
        if self.enlarged && settings.shake_enlarge {
            DesiredCursor::Enlarged
        } else if typing_hidden {
            DesiredCursor::Hidden
        } else {
            DesiredCursor::Normal
        }
    }
}

/// Nearest-neighbour upscale of straight-alpha ARGB pixels so the longest
/// side reaches `target_longest` (already-large images pass through).
pub fn scale_argb_nearest(
    src: &[u32],
    src_w: u32,
    src_h: u32,
    target_longest: u32,
) -> (Vec<u32>, u32, u32) {
    let (Ok(src_w), Ok(src_h)) = (usize::try_from(src_w), usize::try_from(src_h)) else {
        return (Vec::new(), 0, 0);
    };
    if src_w == 0 || src_h == 0 || src.len() < src_w * src_h {
        return (Vec::new(), 0, 0);
    }
    let longest = src_w.max(src_h);
    let target = usize::try_from(target_longest).unwrap_or(longest).max(1);
    if longest >= target {
        return (src.to_vec(), src_w as u32, src_h as u32);
    }
    let scale = target as f64 / longest as f64;
    let dst_w = ((src_w as f64 * scale).round() as usize).max(1);
    let dst_h = ((src_h as f64 * scale).round() as usize).max(1);
    let mut dst = vec![0u32; dst_w * dst_h];
    for y in 0..dst_h {
        let sy = y * src_h / dst_h;
        for x in 0..dst_w {
            let sx = x * src_w / dst_w;
            dst[y * dst_w + x] = src[sy * src_w + sx];
        }
    }
    (dst, dst_w as u32, dst_h as u32)
}

/// Sampling and cursor application for one platform.
pub trait GesturePlatform: Send {
    fn pointer_pos(&mut self) -> Option<(f64, f64)>;
    /// Whether a non-modifier key went down since the previous poll.
    fn typing_edge(&mut self) -> bool;
    fn apply(&mut self, desired: DesiredCursor);
    /// Undo anything `apply` changed (called before the thread exits).
    fn restore(&mut self);
}

/// Poll on a thread until `config.stop` is set, restoring the cursor first.
pub fn spawn<P: GesturePlatform + 'static>(
    mut platform: P,
    config: Arc<GestureConfig>,
) -> JoinHandle<()> {
    thread::spawn(move || {
        let mut controller = GestureController::new();
        let mut applied = DesiredCursor::Normal;
        loop {
            if config.stop_requested() {
                platform.restore();
                break;
            }
            let settings = config.snapshot();
            let pos = platform.pointer_pos();
            let edge = platform.typing_edge();
            let desired = controller.sample(pos, edge, now_ms(), settings);
            if desired != applied {
                platform.apply(desired);
                applied = desired;
            }
            thread::sleep(Duration::from_millis(POLL_MS));
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings() -> GestureSettings {
        GestureSettings {
            hide_while_typing: true,
            typing_delay_ms: 1500,
            shake_enlarge: true,
        }
    }

    #[test]
    fn fast_straight_move_is_not_a_shake() {
        let mut detector = ShakeDetector::new();
        let any = (0..12).any(|i| detector.feed(i as f64 * 100.0, 0.0, i * 16));
        assert!(!any);
    }

    #[test]
    fn vigorous_back_and_forth_is_a_shake() {
        let mut detector = ShakeDetector::new();
        let mut result = false;
        for i in 0..10 {
            result = detector.feed(if i % 2 == 0 { 0.0 } else { 200.0 }, 0.0, i * 16);
        }
        assert!(result);
    }

    #[test]
    fn slow_back_and_forth_is_not_a_shake() {
        let mut detector = ShakeDetector::new();
        let any =
            (0..10).any(|i| detector.feed(if i % 2 == 0 { 0.0 } else { 150.0 }, 0.0, i * 150));
        assert!(!any);
    }

    #[test]
    fn typing_hides_until_the_delay_after_the_last_keypress() {
        let mut controller = GestureController::new();
        let s = settings();
        // Not back at once: the wait runs from the last keypress.
        assert_eq!(
            controller.sample(None, true, 1000, s),
            DesiredCursor::Hidden
        );
        assert_eq!(
            controller.sample(None, false, 2499, s),
            DesiredCursor::Hidden
        );
        // A fresh keypress restarts the wait.
        assert_eq!(
            controller.sample(None, true, 2000, s),
            DesiredCursor::Hidden
        );
        assert_eq!(
            controller.sample(None, false, 3499, s),
            DesiredCursor::Hidden
        );
        assert_eq!(
            controller.sample(None, false, 3500, s),
            DesiredCursor::Normal
        );
    }

    #[test]
    fn shake_enlarges_then_shrinks_when_the_pointer_rests() {
        let mut controller = GestureController::new();
        let s = settings();
        let mut desired = DesiredCursor::Normal;
        for i in 0..10 {
            desired = controller.sample(
                Some((if i % 2 == 0 { 0.0 } else { 200.0 }, 0.0)),
                false,
                i * 16,
                s,
            );
        }
        assert_eq!(desired, DesiredCursor::Enlarged);
        // Standing still must not keep the enlarged pointer alive.
        assert_eq!(
            controller.sample(Some((200.0, 0.0)), false, 500, s),
            DesiredCursor::Enlarged
        );
        assert_eq!(
            controller.sample(Some((200.0, 0.0)), false, 500 + SHAKE_HOLD_MS + 100, s),
            DesiredCursor::Normal
        );
    }

    #[test]
    fn moving_while_enlarged_extends_the_hold() {
        let mut controller = GestureController::new();
        let s = settings();
        for i in 0..10 {
            controller.sample(
                Some((if i % 2 == 0 { 0.0 } else { 200.0 }, 0.0)),
                false,
                i * 16,
                s,
            );
        }
        // Still waving at t=800: the hold now runs out at 1700.
        assert_eq!(
            controller.sample(Some((0.0, 0.0)), false, 800, s),
            DesiredCursor::Enlarged
        );
        assert_eq!(
            controller.sample(Some((0.0, 0.0)), false, 1000, s),
            DesiredCursor::Enlarged
        );
        assert_eq!(
            controller.sample(Some((0.0, 0.0)), false, 1800, s),
            DesiredCursor::Normal
        );
    }

    #[test]
    fn shake_wins_over_typing_hidden() {
        let mut controller = GestureController::new();
        for i in 0..10 {
            controller.sample(
                Some((if i % 2 == 0 { 0.0 } else { 200.0 }, 0.0)),
                false,
                i * 16,
                settings(),
            );
        }
        assert_eq!(
            controller.sample(Some((200.0, 0.0)), true, 200, settings()),
            DesiredCursor::Enlarged
        );
    }

    #[test]
    fn disabled_gestures_stay_normal() {
        let mut controller = GestureController::new();
        let off = GestureSettings {
            hide_while_typing: false,
            typing_delay_ms: 1500,
            shake_enlarge: false,
        };
        assert_eq!(
            controller.sample(Some((0.0, 0.0)), true, 1000, off),
            DesiredCursor::Normal
        );
        assert_eq!(
            controller.sample(Some((200.0, 0.0)), true, 1016, off),
            DesiredCursor::Normal
        );
    }

    #[test]
    fn turning_gestures_off_mid_effect_restores_the_pointer() {
        let mut controller = GestureController::new();
        let on = settings();
        // Hidden by typing, then the setting goes off: back at once.
        assert_eq!(
            controller.sample(None, true, 1000, on),
            DesiredCursor::Hidden
        );
        let no_hide = GestureSettings {
            hide_while_typing: false,
            ..on
        };
        assert_eq!(
            controller.sample(None, false, 1016, no_hide),
            DesiredCursor::Normal
        );
        // Enlarged by a shake, then shake goes off: back at once.
        for i in 0..10 {
            controller.sample(
                Some((if i % 2 == 0 { 0.0 } else { 200.0 }, 0.0)),
                false,
                2000 + i * 16,
                on,
            );
        }
        let no_shake = GestureSettings {
            shake_enlarge: false,
            ..on
        };
        // Past the typing delay too (last keypress at 1000), so the
        // pointer returns fully instead of falling back to hidden.
        assert_eq!(
            controller.sample(Some((200.0, 0.0)), false, 2600, no_shake),
            DesiredCursor::Normal
        );
    }

    #[test]
    fn scale_up_reaches_the_target_longest_side() {
        let src = vec![0xAABB_CCDD; 16 * 16];
        let (dst, w, h) = scale_argb_nearest(&src, 16, 16, 112);
        assert_eq!((w, h), (112, 112));
        assert_eq!(dst.len(), 112 * 112);
        assert!(dst.iter().all(|p| *p == 0xAABB_CCDD));
        let (same, w, h) = scale_argb_nearest(&src, 16, 16, 8);
        assert_eq!((w, h), (16, 16));
        assert_eq!(same.len(), 256);
        assert!(scale_argb_nearest(&[], 0, 0, 112).0.is_empty());
    }
}
