//! Playable game-flow state machine: main menu, race countdown, live play,
//! pause, and the post-race results screen.
//!
//! Countdown and session-stat math is pure Rust so it can be unit tested
//! headlessly. Nothing here touches OS APIs, so it is WASM-safe.

use bevy::prelude::*;

use crate::mechanics::juice::{AudioCue, AudioCueQueue};

/// Top-level flow of a play session.
#[derive(
    States, Debug, Clone, Copy, PartialEq, Eq, Hash, Default, serde::Serialize, serde::Deserialize,
)]
#[serde(rename_all = "camelCase")]
pub enum AppState {
    #[default]
    MainMenu,
    Garage,
    Countdown,
    Playing,
    Paused,
    Results,
}

/// Number of numbered beats before "GO!" (`3 -> 2 -> 1`).
const COUNTDOWN_BEATS: u8 = 3;
/// Default countdown length: three 0.8 s beats.
const DEFAULT_COUNTDOWN_SECS: f32 = 2.4;
/// Sentinel meaning "no beat announced yet" (one above the first beat).
const NOTHING_SPOKEN: u8 = COUNTDOWN_BEATS + 1;

/// Pre-race countdown (`3 -> 2 -> 1 -> GO!`).
#[derive(Resource, Debug, Clone)]
pub struct CountdownTimer {
    pub remaining_secs: f32,
    pub total_secs: f32,
    /// Last beat announced by [`CountdownTimer::step`]; `0` means "GO!".
    pub last_spoken_second: u8,
    /// Set once the timer reaches "GO!".
    pub just_finished: bool,
}

impl Default for CountdownTimer {
    fn default() -> Self {
        Self {
            remaining_secs: DEFAULT_COUNTDOWN_SECS,
            total_secs: DEFAULT_COUNTDOWN_SECS,
            last_spoken_second: NOTHING_SPOKEN,
            just_finished: false,
        }
    }
}

impl CountdownTimer {
    /// Restarts the countdown from its full length.
    pub fn reset(&mut self) {
        if !self.total_secs.is_finite() || self.total_secs <= 0.0 {
            self.total_secs = DEFAULT_COUNTDOWN_SECS;
        }
        self.remaining_secs = self.total_secs;
        self.last_spoken_second = NOTHING_SPOKEN;
        self.just_finished = false;
    }

    /// Beat currently showing: `3`, `2`, `1`, or `0` for "GO!".
    pub fn current_beat(&self) -> u8 {
        if !self.remaining_secs.is_finite() || self.remaining_secs <= 0.0 {
            return 0;
        }
        let total = if self.total_secs.is_finite() && self.total_secs > 0.0 {
            self.total_secs
        } else {
            DEFAULT_COUNTDOWN_SECS
        };
        let beat_len = total / f32::from(COUNTDOWN_BEATS);
        let beat = (self.remaining_secs / beat_len).ceil();
        beat.clamp(1.0, f32::from(COUNTDOWN_BEATS)) as u8
    }

    /// Text to show on the countdown banner.
    pub fn current_cue_label(&self) -> &'static str {
        match self.current_beat() {
            3 => "3",
            2 => "2",
            1 => "1",
            _ => "GO!",
        }
    }

    /// Fraction of the countdown elapsed, in `0.0..=1.0`.
    pub fn progress(&self) -> f32 {
        if !self.total_secs.is_finite() || self.total_secs <= 0.0 {
            return 1.0;
        }
        (1.0 - self.remaining_secs / self.total_secs).clamp(0.0, 1.0)
    }

    /// Advances the timer by `dt` seconds.
    ///
    /// Returns `Some(3 | 2 | 1)` the first time each numbered beat is reached
    /// and `Some(0)` when "GO!" is hit. Non-finite or negative `dt` is treated
    /// as zero. If one large step skips beats, only the newest beat is
    /// reported.
    pub fn step(&mut self, dt: f32) -> Option<u8> {
        if self.just_finished {
            return None;
        }
        let dt = if dt.is_finite() { dt.max(0.0) } else { 0.0 };
        if !self.remaining_secs.is_finite() {
            self.remaining_secs = 0.0;
        }
        self.remaining_secs = (self.remaining_secs - dt).max(0.0);

        let beat = self.current_beat();
        if beat < self.last_spoken_second {
            self.last_spoken_second = beat;
            if beat == 0 {
                self.just_finished = true;
            }
            Some(beat)
        } else {
            None
        }
    }
}

/// Per-session feats shown on the results screen.
#[derive(Resource, Debug, Clone, Default, serde::Serialize)]
pub struct SessionStats {
    pub perfect_landings: u32,
    pub nose_bonks: u32,
    pub max_rail_chain: u32,
    pub max_sky_combo: u32,
    pub peak_speed_kmh: f32,
    pub wall_scrapes: u32,
    pub patches_collected: u32,
}

impl SessionStats {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    /// Records a speed sample, ignoring non-finite values.
    pub fn record_speed(&mut self, speed_kmh: f32) {
        if speed_kmh.is_finite() && speed_kmh > self.peak_speed_kmh {
            self.peak_speed_kmh = speed_kmh;
        }
    }
}

/// One row on the results podium.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct PodiumEntry {
    pub rank: usize,
    pub name: String,
    pub machine_name: String,
    pub metric_label: String,
    pub is_player: bool,
}

/// Everything the results screen needs after a race ends.
#[derive(Resource, Debug, Clone, Default, serde::Serialize)]
pub struct MatchSummary {
    pub headline: String,
    pub mode_label: String,
    pub track_name: String,
    pub player_rank: usize,
    pub total_racers: usize,
    pub total_time_secs: f32,
    pub best_lap_secs: Option<f32>,
    pub stats: SessionStats,
    pub podium: Vec<PodiumEntry>,
}

/// Request flag for restarting a session; consumed by [`apply_session_reset`].
///
/// A plain resource (rather than a message) keeps this independent of the
/// event/message API.
#[derive(Resource, Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct PendingSessionReset {
    pub requested: bool,
    /// When true the reset goes straight to [`AppState::Countdown`];
    /// otherwise it returns to [`AppState::MainMenu`].
    pub start_countdown: bool,
}

impl PendingSessionReset {
    /// Asks for a reset on the next update.
    pub fn request(&mut self, start_countdown: bool) {
        self.requested = true;
        self.start_countdown = start_countdown;
    }

    /// Consumes a pending request, returning its `start_countdown` flag.
    pub fn take(&mut self) -> Option<bool> {
        if !self.requested {
            return None;
        }
        let start = self.start_countdown;
        *self = Self::default();
        Some(start)
    }

    /// State to enter after the reset (`Countdown` for Air Ride, `Playing` for City Trial).
    pub fn target_state(start_countdown: bool) -> AppState {
        if start_countdown {
            AppState::Countdown
        } else {
            AppState::Playing
        }
    }
}

/// `Escape` toggles between playing and paused; other states are untouched.
pub fn pause_toggle_target(current: AppState) -> Option<AppState> {
    match current {
        AppState::Playing => Some(AppState::Paused),
        AppState::Paused => Some(AppState::Playing),
        _ => None,
    }
}

/// Audio cue for a countdown beat.
pub fn countdown_audio_cue(beat: u8) -> AudioCue {
    if beat == 0 {
        AudioCue::LapChime
    } else {
        AudioCue::SwitchChime
    }
}

/// Registers game-flow state, resources, and systems.
pub struct PlaySessionPlugin;

impl Plugin for PlaySessionPlugin {
    fn build(&self, app: &mut App) {
        app.init_state::<AppState>()
            .init_resource::<CountdownTimer>()
            .init_resource::<SessionStats>()
            .init_resource::<MatchSummary>()
            .init_resource::<PendingSessionReset>()
            .add_systems(OnEnter(AppState::Countdown), reset_countdown)
            .add_systems(
                Update,
                (
                    apply_session_reset,
                    handle_pause_toggle,
                    tick_countdown.run_if(in_state(AppState::Countdown)),
                )
                    .chain()
                    .in_set(super::schedule::StarstrideSet::Input),
            );
    }
}

fn reset_countdown(mut timer: ResMut<CountdownTimer>) {
    timer.reset();
}

/// Applies a [`PendingSessionReset`] request.
pub fn apply_session_reset(
    state: Res<State<AppState>>,
    mut pending: ResMut<PendingSessionReset>,
    mut stats: ResMut<SessionStats>,
    mut summary: ResMut<MatchSummary>,
    mut timer: ResMut<CountdownTimer>,
    mut next: ResMut<NextState<AppState>>,
) {
    let Some(start_countdown) = pending.take() else {
        return;
    };
    stats.reset();
    *summary = MatchSummary::default();
    timer.reset();
    // A menu selection can already have entered its destination before
    // WorldSync. Re-entering it would reset the clock on the following
    // frame and displace a pause requested in the meantime.
    let target = PendingSessionReset::target_state(start_countdown);
    if *state.get() != target {
        next.set(target);
    }
}

/// Pressing `Escape` toggles `Playing <-> Paused`.
pub fn handle_pause_toggle(
    keys: Res<ButtonInput<KeyCode>>,
    state: Res<State<AppState>>,
    mut next: ResMut<NextState<AppState>>,
) {
    if !keys.just_pressed(KeyCode::Escape) {
        return;
    }
    if let Some(target) = pause_toggle_target(*state.get()) {
        next.set(target);
    }
}

/// Advances the countdown, queues beat audio, and starts play on "GO!".
pub fn tick_countdown(
    time: Res<Time>,
    mut timer: ResMut<CountdownTimer>,
    audio: Option<ResMut<AudioCueQueue>>,
    mut next: ResMut<NextState<AppState>>,
) {
    let beat = timer.step(time.delta_secs());
    if let (Some(beat), Some(mut audio)) = (beat, audio) {
        audio.push(countdown_audio_cue(beat));
    }
    if beat == Some(0) {
        next.set(AppState::Playing);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const BEAT: f32 = DEFAULT_COUNTDOWN_SECS / 3.0;

    #[test]
    fn default_countdown_is_2_4_seconds() {
        let t = CountdownTimer::default();
        assert_eq!(t.total_secs, 2.4);
        assert_eq!(t.remaining_secs, 2.4);
        assert!(!t.just_finished);
        assert_eq!(t.current_cue_label(), "3");
    }

    #[test]
    fn first_step_announces_three() {
        let mut t = CountdownTimer::default();
        assert_eq!(t.step(0.0), Some(3));
        assert_eq!(t.step(0.1), None);
    }

    #[test]
    fn beats_go_three_two_one_go() {
        let mut t = CountdownTimer::default();
        let mut spoken = Vec::new();
        for _ in 0..400 {
            if let Some(b) = t.step(1.0 / 60.0) {
                spoken.push(b);
            }
        }
        assert_eq!(spoken, vec![3, 2, 1, 0]);
        assert!(t.just_finished);
    }

    #[test]
    fn labels_follow_beats() {
        let mut t = CountdownTimer::default();
        t.step(0.0);
        assert_eq!(t.current_cue_label(), "3");
        t.step(BEAT + 0.01);
        assert_eq!(t.current_cue_label(), "2");
        t.step(BEAT);
        assert_eq!(t.current_cue_label(), "1");
        t.step(BEAT);
        assert_eq!(t.current_cue_label(), "GO!");
    }

    #[test]
    fn go_is_reported_once() {
        let mut t = CountdownTimer::default();
        assert_eq!(t.step(10.0), Some(0));
        assert!(t.just_finished);
        assert_eq!(t.step(1.0), None);
        assert_eq!(t.remaining_secs, 0.0);
    }

    #[test]
    fn nan_and_infinite_dt_are_ignored() {
        let mut t = CountdownTimer::default();
        t.step(0.0);
        assert_eq!(t.step(f32::NAN), None);
        assert_eq!(t.step(f32::INFINITY), None);
        assert_eq!(t.step(f32::NEG_INFINITY), None);
        assert_eq!(t.remaining_secs, 2.4);
        assert!(!t.just_finished);
    }

    #[test]
    fn zero_and_negative_dt_do_not_advance() {
        let mut t = CountdownTimer::default();
        t.step(0.5);
        let before = t.remaining_secs;
        assert_eq!(t.step(0.0), None);
        assert_eq!(t.step(-3.0), None);
        assert_eq!(t.remaining_secs, before);
    }

    #[test]
    fn nan_remaining_finishes_safely() {
        let mut t = CountdownTimer {
            remaining_secs: f32::NAN,
            ..default()
        };
        assert_eq!(t.current_cue_label(), "GO!");
        assert_eq!(t.step(0.016), Some(0));
        assert!(t.remaining_secs.is_finite());
    }

    #[test]
    fn reset_restores_full_countdown() {
        let mut t = CountdownTimer::default();
        t.step(5.0);
        t.reset();
        assert_eq!(t.remaining_secs, 2.4);
        assert_eq!(t.last_spoken_second, NOTHING_SPOKEN);
        assert!(!t.just_finished);
        assert_eq!(t.step(0.0), Some(3));
    }

    #[test]
    fn reset_repairs_invalid_total() {
        let mut t = CountdownTimer {
            total_secs: f32::NAN,
            ..default()
        };
        t.reset();
        assert_eq!(t.total_secs, DEFAULT_COUNTDOWN_SECS);
        assert_eq!(t.progress(), 0.0);
    }

    #[test]
    fn progress_is_clamped() {
        let mut t = CountdownTimer::default();
        assert_eq!(t.progress(), 0.0);
        t.step(1.2);
        assert!((t.progress() - 0.5).abs() < 1e-5);
        t.step(99.0);
        assert_eq!(t.progress(), 1.0);
    }

    #[test]
    fn session_stats_reset_clears_everything() {
        let mut s = SessionStats {
            perfect_landings: 4,
            nose_bonks: 2,
            max_rail_chain: 7,
            max_sky_combo: 3,
            peak_speed_kmh: 212.5,
            wall_scrapes: 9,
            patches_collected: 11,
        };
        s.reset();
        assert_eq!(s.perfect_landings, 0);
        assert_eq!(s.nose_bonks, 0);
        assert_eq!(s.max_rail_chain, 0);
        assert_eq!(s.max_sky_combo, 0);
        assert_eq!(s.peak_speed_kmh, 0.0);
        assert_eq!(s.wall_scrapes, 0);
        assert_eq!(s.patches_collected, 0);
    }

    #[test]
    fn record_speed_keeps_peak_and_ignores_nan() {
        let mut s = SessionStats::default();
        s.record_speed(120.0);
        s.record_speed(90.0);
        s.record_speed(f32::NAN);
        s.record_speed(f32::INFINITY);
        assert_eq!(s.peak_speed_kmh, 120.0);
    }

    #[test]
    fn pending_reset_take_consumes_request() {
        let mut p = PendingSessionReset::default();
        assert_eq!(p.take(), None);
        p.request(true);
        assert!(p.requested);
        assert_eq!(p.take(), Some(true));
        assert_eq!(p, PendingSessionReset::default());
        assert_eq!(p.take(), None);
        p.request(false);
        assert_eq!(p.take(), Some(false));
    }

    #[test]
    fn pending_reset_target_states() {
        assert_eq!(PendingSessionReset::target_state(true), AppState::Countdown);
        assert_eq!(PendingSessionReset::target_state(false), AppState::Playing);
    }

    #[test]
    fn pause_toggle_only_between_playing_and_paused() {
        assert_eq!(
            pause_toggle_target(AppState::Playing),
            Some(AppState::Paused)
        );
        assert_eq!(
            pause_toggle_target(AppState::Paused),
            Some(AppState::Playing)
        );
        assert_eq!(pause_toggle_target(AppState::MainMenu), None);
        assert_eq!(pause_toggle_target(AppState::Countdown), None);
        assert_eq!(pause_toggle_target(AppState::Results), None);
    }

    #[test]
    fn countdown_audio_uses_lap_chime_for_go() {
        assert_eq!(countdown_audio_cue(0), AudioCue::LapChime);
        assert_eq!(countdown_audio_cue(3), AudioCue::SwitchChime);
        assert_eq!(AppState::default(), AppState::MainMenu);
    }

    #[test]
    fn match_summary_default_is_empty() {
        let m = MatchSummary::default();
        assert!(m.podium.is_empty());
        assert_eq!(m.best_lap_secs, None);
        assert_eq!(m.player_rank, 0);
    }
}
