//! City Trial match loop, deterministic random island events and the
//! Stadium Finale.
//!
//! Everything here is pure simulation state: no rendering, no OS APIs and no
//! `rand` dependency. Event selection uses a tiny seeded xorshift64 generator
//! so native builds, `wasm32-unknown-unknown` builds and `cargo test` all play
//! out exactly the same sequence for a given seed.

use bevy::prelude::Resource;

use crate::config::TrackMode;

/// Default City Trial round length (5:00).
pub const DEFAULT_ROUND_SECS: f32 = 300.0;
/// Default length of the Stadium Finale once the city round ends.
pub const DEFAULT_STADIUM_SECS: f32 = 60.0;
/// How long the event banner stays on screen after an event triggers.
pub const EVENT_BANNER_SECS: f32 = 3.0;
/// Remaining-time marks (seconds) at which random events trigger: 3:45, 2:15, 1:00.
pub const EVENT_TRIGGER_MARKS: [f32; 3] = [225.0, 135.0, 60.0];
/// Item box id used when every box is turned into a jackpot.
pub const JACKPOT_BOX_ID: &str = "solar_box";
/// Fallback seed used when a caller passes `0` (xorshift cannot use zero state).
const FALLBACK_SEED: u64 = 0x9E37_79B9_7F4A_7C15;

/// Deterministic xorshift64 generator (WASM-safe, reproducible).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct XorShift64 {
    state: u64,
}

impl XorShift64 {
    pub fn new(seed: u64) -> Self {
        Self {
            state: if seed == 0 { FALLBACK_SEED } else { seed },
        }
    }

    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.state;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.state = x;
        x
    }

    /// Uniform-ish index in `0..len` (`len` must be non-zero).
    pub fn next_index(&mut self, len: usize) -> usize {
        debug_assert!(len > 0);
        (self.next_u64() % len as u64) as usize
    }
}

/// Phase of a City Trial match.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum CityTrialPhase {
    /// Pre-round warm-up; the clock is not running yet.
    #[default]
    FreeRoam,
    /// The city round clock is running.
    ActiveRound,
    /// A random event was just announced; the clock keeps running.
    EventBanner,
    /// City round is over; riders compete in the chosen stadium.
    StadiumFinale(StadiumEventKind),
    /// Match finished; results screen.
    PostMatch,
}

/// Gameplay modifiers applied while an event is active.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CityEventModifiers {
    pub boost_pad_multiplier: f32,
    pub updraft_multiplier: f32,
    pub rail_speed_multiplier: f32,
    /// 0.0 = clear, 1.0 = opaque.
    pub fog_density: f32,
    pub all_boxes_jackpot: bool,
    pub patches_hidden: bool,
    pub meteor_warning_zones: bool,
    pub sky_garden_jackpot: bool,
    /// Extra rare boxes spawned when the event starts.
    pub bonus_rare_boxes: u32,
    /// Extra patches spawned along grind rails.
    pub bonus_rail_patches: u32,
}

impl Default for CityEventModifiers {
    fn default() -> Self {
        Self::NEUTRAL
    }
}

impl CityEventModifiers {
    pub const NEUTRAL: Self = Self {
        boost_pad_multiplier: 1.0,
        updraft_multiplier: 1.0,
        rail_speed_multiplier: 1.0,
        fog_density: 0.0,
        all_boxes_jackpot: false,
        patches_hidden: false,
        meteor_warning_zones: false,
        sky_garden_jackpot: false,
        bonus_rare_boxes: 0,
        bonus_rail_patches: 0,
    };
}

/// Dynamic island events that can interrupt the City Trial round.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CityEventKind {
    MeteorShower,
    VolcanoEruption,
    AllBoxesRare,
    FogBlanket,
    SuperBoostPads,
    RailFrenzy,
    MysteryPatches,
    SkyGardenJackpot,
}

impl CityEventKind {
    pub const ALL: [Self; 8] = [
        Self::MeteorShower,
        Self::VolcanoEruption,
        Self::AllBoxesRare,
        Self::FogBlanket,
        Self::SuperBoostPads,
        Self::RailFrenzy,
        Self::MysteryPatches,
        Self::SkyGardenJackpot,
    ];

    pub fn title(self) -> &'static str {
        match self {
            Self::MeteorShower => "Meteor Shower!",
            Self::VolcanoEruption => "Volcano Eruption!",
            Self::AllBoxesRare => "Jackpot Boxes!",
            Self::FogBlanket => "Fog Blanket",
            Self::SuperBoostPads => "Super Boost Pads!",
            Self::RailFrenzy => "Rail Frenzy!",
            Self::MysteryPatches => "Mystery Patches",
            Self::SkyGardenJackpot => "Sky Garden Jackpot!",
        }
    }

    pub fn description(self) -> &'static str {
        match self {
            Self::MeteorShower => {
                "Meteors are falling! Dodge the warning zones and grab the rare boxes they leave behind."
            }
            Self::VolcanoEruption => {
                "The volcano erupts! Ride its stronger updraft and loot rare boxes along the magma rim."
            }
            Self::AllBoxesRare => "Every box on the island is now a jackpot solar box!",
            Self::FogBlanket => "A thick mist rolls across the island. Watch your step!",
            Self::SuperBoostPads => "Boost pads launch you twice as hard!",
            Self::RailFrenzy => "Grind rails are supercharged and lined with bonus patches!",
            Self::MysteryPatches => "Patch identities are hidden until you collect them.",
            Self::SkyGardenJackpot => {
                "A bonus jackpot cache has appeared on the Floating Sky Garden!"
            }
        }
    }

    /// How long the event stays active after it triggers.
    pub fn duration_secs(self) -> f32 {
        match self {
            Self::MeteorShower => 25.0,
            Self::VolcanoEruption => 30.0,
            Self::AllBoxesRare => 20.0,
            Self::FogBlanket => 40.0,
            Self::SuperBoostPads => 30.0,
            Self::RailFrenzy => 30.0,
            Self::MysteryPatches => 35.0,
            Self::SkyGardenJackpot => 30.0,
        }
    }

    pub fn modifiers(self) -> CityEventModifiers {
        let n = CityEventModifiers::NEUTRAL;
        match self {
            Self::MeteorShower => CityEventModifiers {
                meteor_warning_zones: true,
                bonus_rare_boxes: 4,
                ..n
            },
            Self::VolcanoEruption => CityEventModifiers {
                updraft_multiplier: 1.75,
                bonus_rare_boxes: 3,
                ..n
            },
            Self::AllBoxesRare => CityEventModifiers {
                all_boxes_jackpot: true,
                ..n
            },
            Self::FogBlanket => CityEventModifiers {
                fog_density: 0.65,
                ..n
            },
            Self::SuperBoostPads => CityEventModifiers {
                boost_pad_multiplier: 2.0,
                ..n
            },
            Self::RailFrenzy => CityEventModifiers {
                rail_speed_multiplier: 1.35,
                bonus_rail_patches: 6,
                ..n
            },
            Self::MysteryPatches => CityEventModifiers {
                patches_hidden: true,
                ..n
            },
            Self::SkyGardenJackpot => CityEventModifiers {
                sky_garden_jackpot: true,
                bonus_rare_boxes: 5,
                ..n
            },
        }
    }
}

/// An event currently affecting the island.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ActiveCityEvent {
    pub kind: CityEventKind,
    pub remaining_secs: f32,
    pub total_secs: f32,
}

impl ActiveCityEvent {
    pub fn new(kind: CityEventKind) -> Self {
        let d = kind.duration_secs();
        Self {
            kind,
            remaining_secs: d,
            total_secs: d,
        }
    }

    /// 0.0 at start → 1.0 when expired.
    pub fn progress(&self) -> f32 {
        if self.total_secs <= 0.0 {
            1.0
        } else {
            (1.0 - self.remaining_secs / self.total_secs).clamp(0.0, 1.0)
        }
    }
}

/// Stadium Finale mini-games.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum StadiumEventKind {
    HighJump,
    TargetFlight,
    DragRace,
    DestructionDerby,
}

impl StadiumEventKind {
    pub const ALL: [Self; 4] = [
        Self::HighJump,
        Self::TargetFlight,
        Self::DragRace,
        Self::DestructionDerby,
    ];

    pub fn title(self) -> &'static str {
        match self {
            Self::HighJump => "High Jump",
            Self::TargetFlight => "Target Flight",
            Self::DragRace => "Drag Race",
            Self::DestructionDerby => "Destruction Derby",
        }
    }

    pub fn description(self) -> &'static str {
        match self {
            Self::HighJump => "Launch off the ramp and climb as high as you can!",
            Self::TargetFlight => "Glide far and land on the high-value targets!",
            Self::DragRace => "Straight-line sprint: cover the strip as fast as possible!",
            Self::DestructionDerby => "Ram your rivals! Every hit counts.",
        }
    }
}

/// Measured result of one Stadium attempt. Negative / non-finite inputs are
/// treated as zero by the scorer.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct StadiumAttempt {
    /// Peak speed reached (m/s).
    pub top_speed: f32,
    /// Peak altitude above the launch point (m).
    pub max_altitude: f32,
    /// Horizontal distance covered (m).
    pub distance: f32,
    /// Target hits (TargetFlight) or rival hits (DestructionDerby).
    pub hits: u32,
    /// Time taken for the attempt (s).
    pub elapsed_secs: f32,
}

fn sane(v: f32) -> f32 {
    if v.is_finite() && v > 0.0 { v } else { 0.0 }
}

/// Pure scoring helper for every Stadium event. Higher is always better.
pub fn score_stadium_attempt(kind: StadiumEventKind, attempt: &StadiumAttempt) -> f32 {
    let speed = sane(attempt.top_speed);
    let altitude = sane(attempt.max_altitude);
    let distance = sane(attempt.distance);
    let elapsed = sane(attempt.elapsed_secs);
    let hits = attempt.hits as f32;
    match kind {
        StadiumEventKind::HighJump => altitude * 10.0 + speed * 0.5,
        StadiumEventKind::TargetFlight => distance * 2.0 + hits * 50.0 + altitude * 0.5,
        StadiumEventKind::DragRace => {
            if elapsed <= 0.0 {
                0.0
            } else {
                (distance / elapsed) * 10.0 + speed
            }
        }
        StadiumEventKind::DestructionDerby => hits * 100.0 + speed * 0.25,
    }
}

/// Notifications surfaced by [`CityTrialMatch::step`] for HUD / audio.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum CityTrialNotification {
    RoundStarted,
    EventStarted(CityEventKind),
    EventEnded(CityEventKind),
    BannerCleared,
    StadiumStarted(StadiumEventKind),
    MatchFinished,
}

/// City Trial match state machine.
#[derive(Resource, Debug, Clone)]
pub struct CityTrialMatch {
    pub round_duration_secs: f32,
    pub remaining_secs: f32,
    pub stadium_duration_secs: f32,
    pub stadium_remaining_secs: f32,
    pub phase: CityTrialPhase,
    pub active_event: Option<ActiveCityEvent>,
    pub current_biome_label: String,
    pub events_triggered: u32,
    /// Remaining time while the banner is shown.
    pub banner_remaining_secs: f32,
    /// Stadium chosen at the start of the match (deterministic from seed).
    pub stadium: StadiumEventKind,
    /// History of triggered events, in order.
    pub event_history: Vec<CityEventKind>,
    seed: u64,
    rng: XorShift64,
    next_mark: usize,
}

impl Default for CityTrialMatch {
    fn default() -> Self {
        Self::new(DEFAULT_ROUND_SECS, FALLBACK_SEED)
    }
}

impl CityTrialMatch {
    pub fn new(round_duration_secs: f32, seed: u64) -> Self {
        let round = sane(round_duration_secs);
        let mut rng = XorShift64::new(seed);
        let stadium = StadiumEventKind::ALL[rng.next_index(StadiumEventKind::ALL.len())];
        Self {
            round_duration_secs: round,
            remaining_secs: round,
            stadium_duration_secs: DEFAULT_STADIUM_SECS,
            stadium_remaining_secs: DEFAULT_STADIUM_SECS,
            phase: CityTrialPhase::FreeRoam,
            active_event: None,
            current_biome_label: String::from("Skyline Plaza"),
            events_triggered: 0,
            banner_remaining_secs: 0.0,
            stadium,
            event_history: Vec::new(),
            seed,
            rng,
            next_mark: 0,
        }
    }

    /// Only City Trial tracks run this loop.
    pub fn for_mode(mode: TrackMode, seed: u64) -> Option<Self> {
        (mode == TrackMode::CityTrial).then(|| Self::new(DEFAULT_ROUND_SECS, seed))
    }

    pub fn seed(&self) -> u64 {
        self.seed
    }

    /// Reset to a fresh match with the same duration and seed.
    pub fn reset(&mut self) {
        let mut fresh = Self::new(self.round_duration_secs, self.seed);
        fresh.stadium_duration_secs = self.stadium_duration_secs;
        fresh.stadium_remaining_secs = self.stadium_duration_secs;
        fresh.current_biome_label = std::mem::take(&mut self.current_biome_label);
        *self = fresh;
    }

    /// Leave free roam and start the round clock.
    pub fn start_round(&mut self) -> Option<CityTrialNotification> {
        if self.phase == CityTrialPhase::FreeRoam {
            self.phase = CityTrialPhase::ActiveRound;
            Some(CityTrialNotification::RoundStarted)
        } else {
            None
        }
    }

    pub fn set_biome_label(&mut self, label: impl Into<String>) {
        self.current_biome_label = label.into();
    }

    pub fn is_round_running(&self) -> bool {
        matches!(
            self.phase,
            CityTrialPhase::ActiveRound | CityTrialPhase::EventBanner
        )
    }

    /// Advance the simulation by `dt` seconds. Returns at most one
    /// notification per call (the most important one).
    pub fn step(&mut self, dt: f32) -> Option<CityTrialNotification> {
        let dt = sane(dt);
        match self.phase {
            CityTrialPhase::FreeRoam | CityTrialPhase::PostMatch => None,
            CityTrialPhase::StadiumFinale(_) => {
                self.stadium_remaining_secs = (self.stadium_remaining_secs - dt).max(0.0);
                if self.stadium_remaining_secs <= 0.0 {
                    self.phase = CityTrialPhase::PostMatch;
                    Some(CityTrialNotification::MatchFinished)
                } else {
                    None
                }
            }
            CityTrialPhase::ActiveRound | CityTrialPhase::EventBanner => self.step_round(dt),
        }
    }

    fn step_round(&mut self, dt: f32) -> Option<CityTrialNotification> {
        self.remaining_secs = (self.remaining_secs - dt).max(0.0);

        if self.remaining_secs <= 0.0 {
            self.active_event = None;
            self.banner_remaining_secs = 0.0;
            self.next_mark = EVENT_TRIGGER_MARKS.len();
            self.stadium_remaining_secs = self.stadium_duration_secs;
            self.phase = CityTrialPhase::StadiumFinale(self.stadium);
            return Some(CityTrialNotification::StadiumStarted(self.stadium));
        }

        let mut note = None;

        // Expire the active event.
        if let Some(ev) = self.active_event.as_mut() {
            ev.remaining_secs = (ev.remaining_secs - dt).max(0.0);
            if ev.remaining_secs <= 0.0 {
                note = Some(CityTrialNotification::EventEnded(ev.kind));
                self.active_event = None;
            }
        }

        // Clear the banner.
        if self.phase == CityTrialPhase::EventBanner {
            self.banner_remaining_secs = (self.banner_remaining_secs - dt).max(0.0);
            if self.banner_remaining_secs <= 0.0 {
                self.phase = CityTrialPhase::ActiveRound;
                note = note.or(Some(CityTrialNotification::BannerCleared));
            }
        }

        // Trigger the next scheduled event (at most one per step).
        if let Some(&mark) = EVENT_TRIGGER_MARKS.get(self.next_mark)
            && self.remaining_secs <= mark
        {
            // Skip any further marks already passed by a huge dt.
            while EVENT_TRIGGER_MARKS
                .get(self.next_mark)
                .is_some_and(|&m| self.remaining_secs <= m)
            {
                self.next_mark += 1;
            }
            let kind = self.pick_event();
            self.trigger_event(kind);
            note = Some(CityTrialNotification::EventStarted(kind));
        }

        note
    }

    fn pick_event(&mut self) -> CityEventKind {
        let last = self.event_history.last().copied();
        loop {
            let kind = CityEventKind::ALL[self.rng.next_index(CityEventKind::ALL.len())];
            if Some(kind) != last {
                return kind;
            }
        }
    }

    /// Force an event (debug / scripted). Replaces any active event. The
    /// event never outlives the round clock.
    pub fn trigger_event(&mut self, kind: CityEventKind) {
        let mut ev = ActiveCityEvent::new(kind);
        ev.remaining_secs = ev.remaining_secs.min(self.remaining_secs);
        ev.total_secs = ev.remaining_secs;
        self.active_event = Some(ev);
        self.events_triggered += 1;
        self.event_history.push(kind);
        if self.is_round_running() {
            self.phase = CityTrialPhase::EventBanner;
            self.banner_remaining_secs = EVENT_BANNER_SECS;
        }
    }

    /// `"MM:SS"` round clock (rounded up so the display hits 00:00 exactly at the end).
    pub fn formatted_clock(&self) -> String {
        format_clock(match self.phase {
            CityTrialPhase::StadiumFinale(_) => self.stadium_remaining_secs,
            CityTrialPhase::PostMatch => 0.0,
            _ => self.remaining_secs,
        })
    }

    /// Banner `(title, description)` while the event banner is shown.
    pub fn banner(&self) -> Option<(&'static str, &'static str)> {
        if self.phase != CityTrialPhase::EventBanner {
            return None;
        }
        self.active_event
            .map(|e| (e.kind.title(), e.kind.description()))
    }

    pub fn active_modifiers(&self) -> CityEventModifiers {
        self.active_event
            .map(|e| e.kind.modifiers())
            .unwrap_or_default()
    }

    pub fn boost_pad_multiplier(&self) -> f32 {
        self.active_modifiers().boost_pad_multiplier
    }

    pub fn updraft_multiplier(&self) -> f32 {
        self.active_modifiers().updraft_multiplier
    }

    pub fn rail_speed_multiplier(&self) -> f32 {
        self.active_modifiers().rail_speed_multiplier
    }

    pub fn fog_density(&self) -> f32 {
        self.active_modifiers().fog_density
    }

    pub fn all_boxes_jackpot(&self) -> bool {
        self.active_modifiers().all_boxes_jackpot
    }

    pub fn patches_hidden(&self) -> bool {
        self.active_modifiers().patches_hidden
    }

    pub fn meteor_warning_active(&self) -> bool {
        self.active_modifiers().meteor_warning_zones
    }

    pub fn sky_garden_jackpot(&self) -> bool {
        self.active_modifiers().sky_garden_jackpot
    }

    /// Box id to spawn: forced to [`JACKPOT_BOX_ID`] while all boxes are rare.
    pub fn resolve_box_id<'a>(&self, default_box: &'a str) -> &'a str {
        if self.all_boxes_jackpot() {
            JACKPOT_BOX_ID
        } else {
            default_box
        }
    }
}

/// Format seconds as `"MM:SS"`, rounding partial seconds up.
pub fn format_clock(secs: f32) -> String {
    let total = sane(secs).ceil() as u32;
    format!("{:02}:{:02}", total / 60, total % 60)
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn run_full_round(seed: u64) -> (CityTrialMatch, Vec<CityTrialNotification>) {
        let mut m = CityTrialMatch::new(DEFAULT_ROUND_SECS, seed);
        assert_eq!(m.start_round(), Some(CityTrialNotification::RoundStarted));
        let mut notes = Vec::new();
        for _ in 0..(301 * 60) {
            if let Some(n) = m.step(DT) {
                notes.push(n);
            }
            if matches!(m.phase, CityTrialPhase::StadiumFinale(_)) {
                break;
            }
        }
        (m, notes)
    }

    #[test]
    fn default_is_five_minutes_in_free_roam() {
        let m = CityTrialMatch::default();
        assert_eq!(m.round_duration_secs, 300.0);
        assert_eq!(m.remaining_secs, 300.0);
        assert_eq!(m.phase, CityTrialPhase::FreeRoam);
        assert_eq!(m.formatted_clock(), "05:00");
        assert!(m.active_event.is_none());
    }

    #[test]
    fn clock_does_not_run_in_free_roam() {
        let mut m = CityTrialMatch::default();
        assert_eq!(m.step(10.0), None);
        assert_eq!(m.remaining_secs, 300.0);
        assert_eq!(m.start_round(), Some(CityTrialNotification::RoundStarted));
        assert_eq!(m.start_round(), None);
    }

    #[test]
    fn full_countdown_reaches_stadium() {
        let (m, notes) = run_full_round(42);
        assert_eq!(m.remaining_secs, 0.0);
        assert_eq!(m.phase, CityTrialPhase::StadiumFinale(m.stadium));
        assert_eq!(
            notes.last(),
            Some(&CityTrialNotification::StadiumStarted(m.stadium))
        );
        assert!(m.active_event.is_none());
        assert_eq!(m.events_triggered, 3);
        let started = notes
            .iter()
            .filter(|n| matches!(n, CityTrialNotification::EventStarted(_)))
            .count();
        assert_eq!(started, 3);
    }

    #[test]
    fn events_trigger_at_scheduled_marks() {
        let mut m = CityTrialMatch::new(DEFAULT_ROUND_SECS, 7);
        m.start_round();
        assert_eq!(m.step(74.0), None); // 226 s left
        assert_eq!(m.events_triggered, 0);
        assert!(matches!(
            m.step(1.0),
            Some(CityTrialNotification::EventStarted(_))
        ));
        assert_eq!(m.phase, CityTrialPhase::EventBanner);
        assert!(m.banner().is_some());
        assert_eq!(m.formatted_clock(), "03:45");

        m.step(89.0); // 136 s left
        assert_eq!(m.events_triggered, 1);
        m.step(1.0);
        assert_eq!(m.events_triggered, 2);
        m.step(74.0); // 61 s
        assert_eq!(m.events_triggered, 2);
        m.step(1.0);
        assert_eq!(m.events_triggered, 3);
        assert_eq!(m.formatted_clock(), "01:00");
    }

    #[test]
    fn scheduler_is_deterministic_and_seed_dependent() {
        let (a, na) = run_full_round(1234);
        let (b, nb) = run_full_round(1234);
        assert_eq!(a.event_history, b.event_history);
        assert_eq!(a.stadium, b.stadium);
        assert_eq!(na, nb);

        let differs = (1..50u64).any(|s| run_full_round(s).0.event_history != a.event_history);
        assert!(
            differs,
            "different seeds should produce different schedules"
        );
    }

    #[test]
    fn no_back_to_back_repeat_events() {
        for seed in 1..40u64 {
            let (m, _) = run_full_round(seed);
            for w in m.event_history.windows(2) {
                assert_ne!(w[0], w[1]);
            }
        }
    }

    #[test]
    fn zero_seed_still_works() {
        let mut r = XorShift64::new(0);
        assert_ne!(r.next_u64(), 0);
        let (m, _) = run_full_round(0);
        assert_eq!(m.events_triggered, 3);
    }

    #[test]
    fn banner_clears_and_event_expires() {
        let mut m = CityTrialMatch::new(DEFAULT_ROUND_SECS, 99);
        m.start_round();
        m.step(75.0);
        let kind = m.active_event.unwrap().kind;
        let duration = kind.duration_secs();
        assert_eq!(
            m.step(EVENT_BANNER_SECS),
            Some(CityTrialNotification::BannerCleared)
        );
        assert_eq!(m.phase, CityTrialPhase::ActiveRound);
        assert!(m.banner().is_none());
        assert!(m.active_event.is_some());
        assert_eq!(
            m.step(duration - EVENT_BANNER_SECS),
            Some(CityTrialNotification::EventEnded(kind))
        );
        assert!(m.active_event.is_none());
        assert_eq!(m.active_modifiers(), CityEventModifiers::NEUTRAL);
    }

    #[test]
    fn event_progress_tracks_time() {
        let mut ev = ActiveCityEvent::new(CityEventKind::FogBlanket);
        assert_eq!(ev.progress(), 0.0);
        ev.remaining_secs = ev.total_secs / 2.0;
        assert!((ev.progress() - 0.5).abs() < 1e-6);
    }

    #[test]
    fn modifier_flags_per_event() {
        let mut m = CityTrialMatch::default();
        m.start_round();
        assert_eq!(m.boost_pad_multiplier(), 1.0);
        assert!(!m.all_boxes_jackpot());
        assert_eq!(m.resolve_box_id("star_box"), "star_box");

        m.trigger_event(CityEventKind::SuperBoostPads);
        assert_eq!(m.boost_pad_multiplier(), 2.0);

        m.trigger_event(CityEventKind::AllBoxesRare);
        assert!(m.all_boxes_jackpot());
        assert_eq!(m.boost_pad_multiplier(), 1.0);
        assert_eq!(m.resolve_box_id("star_box"), JACKPOT_BOX_ID);

        m.trigger_event(CityEventKind::VolcanoEruption);
        assert!(m.updraft_multiplier() > 1.0);
        assert!(m.active_modifiers().bonus_rare_boxes > 0);

        m.trigger_event(CityEventKind::FogBlanket);
        assert!(m.fog_density() > 0.0);

        m.trigger_event(CityEventKind::RailFrenzy);
        assert!(m.rail_speed_multiplier() > 1.0);
        assert!(m.active_modifiers().bonus_rail_patches > 0);

        m.trigger_event(CityEventKind::MysteryPatches);
        assert!(m.patches_hidden());

        m.trigger_event(CityEventKind::MeteorShower);
        assert!(m.meteor_warning_active());
        assert!(m.active_modifiers().bonus_rare_boxes > 0);

        m.trigger_event(CityEventKind::SkyGardenJackpot);
        assert!(m.sky_garden_jackpot());
        assert_eq!(m.events_triggered, 8);
    }

    #[test]
    fn every_event_has_text_and_duration() {
        for kind in CityEventKind::ALL {
            assert!(!kind.title().is_empty());
            assert!(!kind.description().is_empty());
            assert!(kind.duration_secs() > 0.0);
        }
        for kind in StadiumEventKind::ALL {
            assert!(!kind.title().is_empty());
            assert!(!kind.description().is_empty());
        }
    }

    #[test]
    fn event_never_outlives_round() {
        let mut m = CityTrialMatch::default();
        m.start_round();
        m.step(295.0);
        m.trigger_event(CityEventKind::FogBlanket);
        assert!(m.active_event.unwrap().remaining_secs <= 5.0);
    }

    #[test]
    fn clock_formatting() {
        assert_eq!(format_clock(300.0), "05:00");
        assert_eq!(format_clock(272.0), "04:32");
        assert_eq!(format_clock(271.2), "04:32");
        assert_eq!(format_clock(59.0), "00:59");
        assert_eq!(format_clock(0.0), "00:00");
        assert_eq!(format_clock(-3.0), "00:00");
        assert_eq!(format_clock(f32::NAN), "00:00");
        assert_eq!(format_clock(3600.0), "60:00");
    }

    #[test]
    fn huge_dt_jumps_straight_to_stadium() {
        let mut m = CityTrialMatch::new(DEFAULT_ROUND_SECS, 5);
        m.start_round();
        let n = m.step(1000.0);
        assert_eq!(n, Some(CityTrialNotification::StadiumStarted(m.stadium)));
        assert_eq!(m.formatted_clock(), "01:00");
    }

    #[test]
    fn stadium_finale_ends_in_post_match() {
        let mut m = CityTrialMatch::new(30.0, 11);
        m.start_round();
        m.step(30.0);
        assert!(matches!(m.phase, CityTrialPhase::StadiumFinale(_)));
        assert_eq!(m.step(59.0), None);
        assert_eq!(m.step(1.0), Some(CityTrialNotification::MatchFinished));
        assert_eq!(m.phase, CityTrialPhase::PostMatch);
        assert_eq!(m.step(1.0), None);
        assert_eq!(m.formatted_clock(), "00:00");
    }

    #[test]
    fn reset_restores_fresh_match() {
        let (mut m, _) = run_full_round(77);
        let stadium = m.stadium;
        m.reset();
        assert_eq!(m.phase, CityTrialPhase::FreeRoam);
        assert_eq!(m.remaining_secs, 300.0);
        assert_eq!(m.events_triggered, 0);
        assert_eq!(m.stadium, stadium);
    }

    #[test]
    fn for_mode_only_city_trial() {
        assert!(CityTrialMatch::for_mode(TrackMode::AirRide, 1).is_none());
        assert!(CityTrialMatch::for_mode(TrackMode::CityTrial, 1).is_some());
    }

    #[test]
    fn stadium_scoring() {
        let a = StadiumAttempt {
            top_speed: 40.0,
            max_altitude: 30.0,
            distance: 200.0,
            hits: 3,
            elapsed_secs: 10.0,
        };
        assert_eq!(score_stadium_attempt(StadiumEventKind::HighJump, &a), 320.0);
        assert_eq!(
            score_stadium_attempt(StadiumEventKind::TargetFlight, &a),
            565.0
        );
        assert_eq!(score_stadium_attempt(StadiumEventKind::DragRace, &a), 240.0);
        assert_eq!(
            score_stadium_attempt(StadiumEventKind::DestructionDerby, &a),
            310.0
        );

        // Higher altitude always wins High Jump; faster time wins Drag Race.
        let higher = StadiumAttempt {
            max_altitude: 31.0,
            ..a
        };
        assert!(
            score_stadium_attempt(StadiumEventKind::HighJump, &higher)
                > score_stadium_attempt(StadiumEventKind::HighJump, &a)
        );
        let faster = StadiumAttempt {
            elapsed_secs: 8.0,
            ..a
        };
        assert!(
            score_stadium_attempt(StadiumEventKind::DragRace, &faster)
                > score_stadium_attempt(StadiumEventKind::DragRace, &a)
        );

        // Garbage input is safe.
        let bad = StadiumAttempt {
            top_speed: f32::NAN,
            max_altitude: -5.0,
            distance: f32::INFINITY,
            hits: 0,
            elapsed_secs: 0.0,
        };
        for kind in StadiumEventKind::ALL {
            let s = score_stadium_attempt(kind, &bad);
            assert!(s.is_finite() && s >= 0.0);
        }
    }
}
