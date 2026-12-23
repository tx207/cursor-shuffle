//! When to change the cursor theme. Pure logic: time and input come in as
//! arguments, so every rule is testable without a desktop.
//!
//! All times are wall-clock seconds since the Unix epoch (`time.time()` in the
//! Python code), so an interval that ran out while the machine slept is seen as
//! overdue on the next tick and fires once, without catching up.

use std::time::Duration;

use crate::settings::Settings;

/// Longest sleep between two looks at the clock, the schedule and idle time.
pub const TICK: f64 = 15.0;
/// After an automatic change that must not restart the interval, ignore
/// `last_random_at` moving for this long (the window may still be applying).
const QUIET_AFTER_AUTOMATIC: f64 = 30.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Trigger {
    Timer,
    Schedule,
    Startup,
    Idle,
    /// Enough mouse clicks were counted.
    Click,
    /// "Shuffle Now" in the tray menu.
    Manual,
    /// A theme or the system default picked in the tray menu.
    Select,
}

impl Trigger {
    /// The `--trigger` value of the change command, which applies the cooldown
    /// between automatic changes. Clicks and menu picks bypass it, as they do
    /// in the window.
    pub fn automatic_name(self) -> Option<&'static str> {
        match self {
            Trigger::Timer => Some("timer"),
            Trigger::Schedule => Some("schedule"),
            Trigger::Startup => Some("startup"),
            Trigger::Idle => Some("idle"),
            Trigger::Click | Trigger::Manual | Trigger::Select => None,
        }
    }

    /// Whether this kind of change leaves a running interval untouched.
    fn keeps_interval(self) -> bool {
        matches!(
            self,
            Trigger::Schedule | Trigger::Startup | Trigger::Idle | Trigger::Select
        )
    }
}

/// Local calendar time, for the "schedule" trigger.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct LocalTime {
    pub year: i32,
    pub month: u32,
    pub day: u32,
    pub hour: u32,
    pub minute: u32,
    pub second: u32,
}

pub struct Scheduler {
    settings: Settings,
    next_due: Option<f64>,
    startup_at: Option<f64>,
    last_schedule: Option<LocalTime>,
    idle_fired: bool,
    mouse_clicks: u32,
    running: Option<Trigger>,
    quiet_until: f64,
}

impl Scheduler {
    pub fn new(settings: Settings, now: f64) -> Self {
        let mut scheduler = Self {
            settings,
            next_due: None,
            startup_at: None,
            last_schedule: None,
            idle_fired: false,
            mouse_clicks: 0,
            running: None,
            quiet_until: 0.0,
        };
        if scheduler.active() && scheduler.settings.startup {
            scheduler.startup_at = Some(now + scheduler.settings.startup_delay_secs);
        }
        scheduler.arm(now);
        scheduler
    }

    /// This agent takes over from the window: the session did not just start,
    /// the window has seen to this minute's schedule, and its countdown to
    /// `next` goes on.
    pub fn resume(&mut self, next: Option<f64>, now: f64, local: LocalTime) {
        self.startup_at = None;
        self.last_schedule = Some(LocalTime { second: 0, ..local });
        let latest = now + self.settings.interval_secs + 1.0;
        if let Some(next) = next.filter(|&next| next > now && next <= latest) {
            if self.timer_on() {
                self.next_due = Some(next);
            }
        }
    }

    pub fn settings(&self) -> &Settings {
        &self.settings
    }

    /// Picking the system default cursor suspends every trigger.
    pub fn active(&self) -> bool {
        !self.settings.default_mode
    }

    fn timer_on(&self) -> bool {
        self.active() && self.settings.timer
    }

    pub fn idle_wanted(&self) -> bool {
        self.active() && self.settings.idle
    }

    pub fn clicks_wanted(&self) -> bool {
        self.active() && self.settings.clicks
    }

    pub fn next_due(&self) -> Option<f64> {
        self.next_due
    }

    /// Clicks counted towards the next change, here and in the window.
    pub fn click_count(&self) -> u32 {
        self.settings
            .click_counter
            .saturating_add(self.mouse_clicks)
    }

    /// Schedule the interval from the last rotation, like `_arm_timer`.
    fn arm(&mut self, now: f64) {
        if !self.timer_on() {
            self.next_due = None;
            return;
        }
        let interval = self.settings.interval_secs;
        let last = self.settings.last_random_at;
        let elapsed = if last > 0.0 { now - last } else { 0.0 };
        let remaining = if elapsed > 0.0 && elapsed < interval {
            (interval - elapsed).max(5.0)
        } else {
            interval
        };
        self.next_due = Some(now + remaining);
    }

    fn interval_key(&self) -> (bool, u64) {
        (self.timer_on(), self.settings.interval_secs as u64)
    }

    /// Adopt new settings; returns whether the last rotation moved.
    fn replace(&mut self, settings: Settings, now: f64) -> bool {
        let before = self.interval_key();
        let rotated = settings.last_random_at > self.settings.last_random_at + 0.001;
        self.settings = settings;
        if rotated {
            self.mouse_clicks = 0;
        }
        if !self.settings.clicks {
            self.mouse_clicks = 0;
        }
        if !self.settings.idle {
            self.idle_fired = false;
        }
        if !self.active() {
            self.startup_at = None;
        }
        if self.interval_key() != before {
            self.arm(now);
        }
        rotated
    }

    /// The settings file changed (the window saved, or a command ran).
    pub fn reload(&mut self, settings: Settings, now: f64) {
        let rotated = self.replace(settings, now);
        // A change made elsewhere restarts the interval if the user wants that.
        if rotated
            && self.settings.reset_timer_on_manual
            && self.running.is_none()
            && now >= self.quiet_until
        {
            self.arm(now);
        }
    }

    /// Time-based triggers. At most one per call, none while a change runs.
    pub fn poll(&mut self, now: f64, local: LocalTime) -> Option<Trigger> {
        if self.running.is_some() || !self.active() {
            return None;
        }
        if self.startup_at.is_some_and(|at| now >= at) {
            self.startup_at = None;
            return Some(Trigger::Startup);
        }
        if self.timer_on() {
            match self.next_due {
                Some(due) if now >= due => return Some(Trigger::Timer),
                // The wall clock was set back: do not wait longer than asked.
                Some(due) if due - now > self.settings.interval_secs + 1.0 => {
                    self.next_due = Some(now + self.settings.interval_secs);
                }
                Some(_) => {}
                None => self.arm(now),
            }
        }
        if self.settings.schedule
            && self
                .settings
                .schedule_times
                .contains(&(local.hour, local.minute))
        {
            let minute = LocalTime { second: 0, ..local };
            if self.last_schedule != Some(minute) {
                self.last_schedule = Some(minute);
                return Some(Trigger::Schedule);
            }
        }
        None
    }

    /// Result of an idle-time query; `None` when it cannot be measured.
    pub fn idle_sample(&mut self, idle_secs: Option<f64>) -> Option<Trigger> {
        if !self.idle_wanted() {
            return None;
        }
        match idle_secs {
            Some(secs) if secs >= self.settings.idle_secs => {
                // Once per idle period, not on every tick while away.
                if self.idle_fired || self.running.is_some() {
                    return None;
                }
                self.idle_fired = true;
                Some(Trigger::Idle)
            }
            _ => {
                self.idle_fired = false;
                None
            }
        }
    }

    pub fn click(&mut self) -> Option<Trigger> {
        if !self.clicks_wanted() {
            return None;
        }
        self.mouse_clicks = self.mouse_clicks.saturating_add(1);
        if self.click_count() < self.settings.clicks_per_shuffle || self.running.is_some() {
            return None;
        }
        self.mouse_clicks = 0;
        Some(Trigger::Click)
    }

    /// "Shuffle Now". With the clicks trigger a press only counts, as the
    /// window's button does.
    pub fn manual(&mut self) -> Option<Trigger> {
        if self.running.is_some() || !self.active() {
            return None;
        }
        if self.settings.clicks {
            return self.click().map(|_| Trigger::Manual);
        }
        Some(Trigger::Manual)
    }

    /// Whether a change command is running.
    pub fn busy(&self) -> bool {
        self.running.is_some()
    }

    /// The change command was started.
    pub fn started(&mut self, trigger: Trigger, now: f64) {
        self.running = Some(trigger);
        if trigger.keeps_interval() {
            self.quiet_until = now + QUIET_AFTER_AUTOMATIC;
        }
        if trigger == Trigger::Manual {
            self.quiet_until = 0.0;
        }
    }

    /// The change command ended (successfully or not: the next one retries).
    pub fn finished(&mut self, settings: Option<Settings>, now: f64) {
        if let Some(settings) = settings {
            self.replace(settings, now);
        }
        let Some(trigger) = self.running.take() else {
            return;
        };
        if trigger != Trigger::Select {
            self.mouse_clicks = 0;
        }
        if !self.timer_on() {
            return;
        }
        let restart = match trigger {
            Trigger::Timer => true,
            Trigger::Manual | Trigger::Click => self.settings.reset_timer_on_manual,
            Trigger::Schedule | Trigger::Startup | Trigger::Idle | Trigger::Select => false,
        };
        if restart {
            self.next_due = Some(now + self.settings.interval_secs);
        }
    }

    /// How long the main loop may sleep before something could be due.
    pub fn wait_for(&self, now: f64) -> Duration {
        let mut wait = TICK;
        if self.running.is_none() && self.active() {
            for due in [self.startup_at, self.next_due].into_iter().flatten() {
                wait = wait.min(due - now);
            }
        }
        Duration::from_secs_f64(wait.clamp(0.05, TICK))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const T: f64 = 1_000_000.0;

    fn base() -> Settings {
        Settings {
            interval_secs: 600.0,
            ..Settings::default()
        }
    }

    fn at(hour: u32, minute: u32) -> LocalTime {
        LocalTime {
            year: 2026,
            month: 12,
            day: 22,
            hour,
            minute,
            second: 30,
        }
    }

    fn run(s: &mut Scheduler, trigger: Trigger, now: f64, after: Settings) {
        s.started(trigger, now);
        s.finished(Some(after), now + 1.0);
    }

    fn rotated(mut settings: Settings, at: f64) -> Settings {
        settings.last_random_at = at;
        settings
    }

    #[test]
    fn interval_counts_from_the_last_rotation() {
        let s = Scheduler::new(rotated(base(), T - 100.0), T);
        assert_eq!(s.next_due(), Some(T + 500.0));
        // Long overdue at start: wait a full interval rather than change at login.
        let s = Scheduler::new(rotated(base(), T - 10_000.0), T);
        assert_eq!(s.next_due(), Some(T + 600.0));
    }

    #[test]
    fn overdue_after_sleep_changes_once() {
        let mut s = Scheduler::new(base(), T);
        let woke = T + 36_000.0;
        assert_eq!(s.poll(woke, at(3, 0)), Some(Trigger::Timer));
        run(&mut s, Trigger::Timer, woke, rotated(base(), woke));
        assert_eq!(s.poll(woke + 2.0, at(3, 0)), None);
        assert_eq!(s.next_due(), Some(woke + 1.0 + 600.0));
    }

    #[test]
    fn a_failed_command_retries_next_cycle() {
        let mut s = Scheduler::new(base(), T);
        s.started(Trigger::Timer, T + 600.0);
        assert_eq!(s.poll(T + 700.0, at(1, 0)), None, "one command at a time");
        s.finished(None, T + 660.0);
        assert_eq!(s.next_due(), Some(T + 1260.0));
    }

    #[test]
    fn a_new_interval_takes_effect_at_once() {
        let mut s = Scheduler::new(rotated(base(), T), T);
        let mut changed = rotated(base(), T);
        changed.interval_secs = 120.0;
        s.reload(changed, T + 60.0);
        assert_eq!(s.next_due(), Some(T + 120.0));
    }

    #[test]
    fn unrelated_saves_do_not_postpone() {
        let mut s = Scheduler::new(base(), T);
        let mut changed = base();
        changed.active_theme = "other".into();
        s.reload(changed, T + 500.0);
        assert_eq!(s.next_due(), Some(T + 600.0));
    }

    #[test]
    fn manual_changes_elsewhere_restart_the_interval_only_when_asked() {
        let mut s = Scheduler::new(base(), T);
        s.reload(rotated(base(), T + 300.0), T + 300.0);
        assert_eq!(s.next_due(), Some(T + 900.0));

        let mut keep = base();
        keep.reset_timer_on_manual = false;
        let mut s = Scheduler::new(keep.clone(), T);
        s.reload(rotated(keep, T + 300.0), T + 300.0);
        assert_eq!(s.next_due(), Some(T + 600.0));
    }

    #[test]
    fn taking_over_from_the_window_keeps_its_countdown() {
        let mut settings = base();
        settings.startup = true;
        settings.schedule = true;
        let mut s = Scheduler::new(settings.clone(), T);
        s.resume(Some(T + 42.0), T, at(8, 0));
        assert_eq!(s.next_due(), Some(T + 42.0));
        // Neither startup nor this minute's schedule runs again.
        assert_eq!(s.poll(T + 30.0, at(8, 0)), None);
        assert_eq!(s.poll(T + 42.0, at(8, 1)), Some(Trigger::Timer));

        // A countdown that cannot be right is ignored.
        for next in [None, Some(T - 1.0), Some(T + 10_000.0)] {
            let mut s = Scheduler::new(settings.clone(), T);
            s.resume(next, T, at(8, 0));
            assert_eq!(s.next_due(), Some(T + 600.0));
        }
    }

    #[test]
    fn default_mode_stops_everything() {
        let mut settings = base();
        settings.default_mode = true;
        settings.startup = true;
        let mut s = Scheduler::new(settings, T);
        assert_eq!(s.next_due(), None);
        assert_eq!(s.poll(T + 100_000.0, at(8, 0)), None);

        assert_eq!(s.manual(), None);
        // Picking a theme leaves default mode; the interval starts again.
        s.started(Trigger::Select, T + 10.0);
        s.finished(Some(base()), T + 11.0);
        assert_eq!(s.next_due(), Some(T + 611.0));
    }

    #[test]
    fn menu_presses_count_towards_the_clicks_trigger() {
        let mut settings = base();
        settings.clicks = true;
        settings.clicks_per_shuffle = 2;
        let mut s = Scheduler::new(settings, T);
        assert_eq!(s.manual(), None);
        assert_eq!(s.manual(), Some(Trigger::Manual));
    }

    #[test]
    fn startup_fires_once_after_its_delay() {
        let mut settings = base();
        settings.startup = true;
        settings.startup_delay_secs = 5.0;
        let mut s = Scheduler::new(settings.clone(), T);
        assert_eq!(s.poll(T + 4.0, at(1, 0)), None);
        assert_eq!(s.wait_for(T + 4.0), Duration::from_secs(1));
        assert_eq!(s.poll(T + 5.0, at(1, 0)), Some(Trigger::Startup));
        run(
            &mut s,
            Trigger::Startup,
            T + 5.0,
            rotated(settings, T + 5.0),
        );
        assert_eq!(s.poll(T + 30.0, at(1, 0)), None);
        // Startup leaves the interval running, as the window does.
        assert_eq!(s.next_due(), Some(T + 600.0));
    }

    #[test]
    fn schedule_fires_once_per_matching_minute() {
        let mut settings = base();
        settings.timer = false;
        settings.schedule = true;
        let mut s = Scheduler::new(settings.clone(), T);
        assert_eq!(s.poll(T, at(7, 59)), None);
        assert_eq!(s.poll(T + 15.0, at(8, 0)), Some(Trigger::Schedule));
        run(&mut s, Trigger::Schedule, T + 15.0, settings);
        assert_eq!(s.poll(T + 30.0, at(8, 0)), None);
        assert_eq!(s.poll(T + 60.0, at(12, 0)), Some(Trigger::Schedule));
    }

    #[test]
    fn idle_fires_once_per_idle_period() {
        let mut settings = base();
        settings.idle = true;
        settings.idle_secs = 300.0;
        let mut s = Scheduler::new(settings, T);
        assert_eq!(s.idle_sample(Some(299.0)), None);
        assert_eq!(s.idle_sample(Some(301.0)), Some(Trigger::Idle));
        assert_eq!(s.idle_sample(Some(400.0)), None);
        assert_eq!(s.idle_sample(Some(1.0)), None);
        assert_eq!(s.idle_sample(Some(500.0)), Some(Trigger::Idle));
    }

    #[test]
    fn clicks_add_to_the_window_counter() {
        let mut settings = base();
        settings.clicks = true;
        settings.clicks_per_shuffle = 3;
        let mut s = Scheduler::new(settings.clone(), T);
        assert_eq!(s.click(), None);
        // The window counted a manual press meanwhile.
        settings.click_counter = 1;
        s.reload(settings.clone(), T + 1.0);
        assert_eq!(s.click_count(), 2);
        assert_eq!(s.click(), Some(Trigger::Click));
        assert_eq!(Trigger::Click.automatic_name(), None);
    }

    #[test]
    fn a_clock_set_back_does_not_stall_the_timer() {
        let mut s = Scheduler::new(base(), T);
        assert_eq!(s.poll(T - 7200.0, at(1, 0)), None);
        assert_eq!(s.next_due(), Some(T - 7200.0 + 600.0));
    }

    #[test]
    fn waits_at_most_one_tick() {
        let s = Scheduler::new(base(), T);
        assert_eq!(s.wait_for(T), Duration::from_secs(15));
        assert_eq!(s.wait_for(T + 599.0), Duration::from_secs(1));
        assert_eq!(s.wait_for(T + 700.0), Duration::from_millis(50));
    }
}
