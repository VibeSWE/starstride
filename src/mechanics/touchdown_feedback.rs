//! Tactile touchdown / rail-chain / drift-boost / wall-impact feedback.
//!
//! Pure, headless-testable state machine that turns gameplay events into
//! short HUD banners, hitstop micro-freezes, camera-shake trauma requests and
//! speed-flash pulses. It never touches OS APIs, so it is WASM-safe, and it
//! allocates only when an event spawns a banner (never on idle frames).

use crate::animation::landing::LandingGrade;
use bevy::prelude::Component;

/// Absolute ceiling for any hitstop micro-freeze (seconds).
pub const MAX_HITSTOP: f32 = 0.04;
/// Hitstop applied on a Perfect landing (seconds).
pub const PERFECT_HITSTOP: f32 = 0.028;
/// Hitstop applied on a head-on wall slam (seconds).
pub const WALL_SLAM_HITSTOP: f32 = 0.022;
/// Banner pop-in duration (seconds).
pub const BANNER_POP_IN: f32 = 0.08;
/// Banner fade-out duration at the end of its life (seconds).
pub const BANNER_FADE_OUT: f32 = 0.25;
/// A lower-priority banner may only replace an active one after this hold time.
pub const BANNER_MIN_HOLD: f32 = 0.45;
/// Starting scale of the banner pop spring.
pub const SCALE_POP_START: f32 = 1.22;
/// Speed-flash decay rate (alpha per second).
pub const SPEED_FLASH_DECAY: f32 = 1.0 / 0.35;
/// Alignment indicator decay rate (alpha per second).
pub const ALIGN_INDICATOR_DECAY: f32 = 4.0;
/// Impact speed above which a Clean landing earns a subtle banner.
pub const CLEAN_BANNER_MIN_IMPACT: f32 = 5.0;

const GOLD: [f32; 3] = [1.0, 0.82, 0.18];
const CRIMSON: [f32; 3] = [0.86, 0.08, 0.2];
const AMBER: [f32; 3] = [1.0, 0.6, 0.12];
const SUBTLE_CYAN: [f32; 3] = [0.55, 0.85, 0.92];
const CYAN_GOLD: [f32; 3] = [0.55, 0.95, 0.75];
const BRIGHT_CYAN: [f32; 3] = [0.2, 0.95, 1.0];
const EMERALD: [f32; 3] = [0.15, 0.85, 0.45];
const BOOST_ORANGE: [f32; 3] = [1.0, 0.45, 0.1];
const BOOST_VIOLET: [f32; 3] = [0.75, 0.4, 1.0];
const SLAM_RED: [f32; 3] = [1.0, 0.3, 0.22];

const RAIL_CHAIN_HEADLINES: [&str; 9] = [
    "RAIL CHAIN x2!",
    "RAIL CHAIN x3!",
    "RAIL CHAIN x4!",
    "RAIL CHAIN x5!",
    "RAIL CHAIN x6!",
    "RAIL CHAIN x7!",
    "RAIL CHAIN x8!",
    "RAIL CHAIN x9!",
    "RAIL CHAIN x10!",
];
const RAIL_CHAIN_MAX_HEADLINE: &str = "RAIL CHAIN x10+!";

const SKY_RING_HEADLINES: [&str; 10] = [
    "SKY RING x1!",
    "SKY RING x2!",
    "SKY RING x3!",
    "SKY RING x4!",
    "SKY RING x5!",
    "SKY RING x6!",
    "SKY RING x7!",
    "SKY RING x8!",
    "SKY RING x9!",
    "SKY RING x10!",
];
const SKY_RING_MAX_HEADLINE: &str = "SKY RING x10+!";

/// Which tactile event produced a banner.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FeedbackKind {
    PerfectLanding,
    CleanLanding,
    HardLanding,
    NoseBonk,
    RailChain(u32),
    DriftBoost(u8),
    WallScrape,
    WallSlam,
    SkyRingChain(u32),
    StallRecovery,
}

impl FeedbackKind {
    /// True for touchdown grades; a fresh touchdown always supersedes an
    /// earlier landing banner regardless of priority.
    pub fn is_landing(self) -> bool {
        matches!(
            self,
            FeedbackKind::PerfectLanding
                | FeedbackKind::CleanLanding
                | FeedbackKind::HardLanding
                | FeedbackKind::NoseBonk
        )
    }
}

/// A transient HUD toast / banner.
#[derive(Debug, Clone, PartialEq)]
pub struct FeedbackBanner {
    pub kind: FeedbackKind,
    pub headline: &'static str,
    pub detail: String,
    pub color_rgb: [f32; 3],
    pub elapsed: f32,
    pub duration: f32,
    pub priority: u8,
}

impl FeedbackBanner {
    fn new(
        kind: FeedbackKind,
        headline: &'static str,
        detail: String,
        color_rgb: [f32; 3],
        duration: f32,
        priority: u8,
    ) -> Self {
        Self {
            kind,
            headline,
            detail,
            color_rgb,
            elapsed: 0.0,
            duration,
            priority,
        }
    }

    /// True once the banner has outlived its duration.
    pub fn is_finished(&self) -> bool {
        !self.elapsed.is_finite() || !self.duration.is_finite() || self.elapsed >= self.duration
    }

    /// Opacity: crisp linear pop-in over 0.08 s, steady hold, smooth fade-out
    /// over the final 0.25 s. Always within `[0, 1]`.
    pub fn alpha(&self) -> f32 {
        if !self.elapsed.is_finite() || !self.duration.is_finite() || self.duration <= 0.0 {
            return 0.0;
        }
        let t = self.elapsed.max(0.0);
        if t >= self.duration {
            return 0.0;
        }
        let pop_in = (t / BANNER_POP_IN).clamp(0.0, 1.0);
        let fade_len = BANNER_FADE_OUT.min(self.duration);
        let remaining = self.duration - t;
        let fade = if remaining < fade_len {
            let x = (remaining / fade_len).clamp(0.0, 1.0);
            x * x * (3.0 - 2.0 * x)
        } else {
            1.0
        };
        (pop_in * fade).clamp(0.0, 1.0)
    }

    /// Overshoot spring scale: starts at 1.22 and settles to 1.0 with a small
    /// damped wobble. Bounded to `[0.94, 1.22]`.
    pub fn scale_pop(&self) -> f32 {
        if !self.elapsed.is_finite() {
            return 1.0;
        }
        let t = self.elapsed.max(0.0);
        let s = 1.0 + (SCALE_POP_START - 1.0) * (-6.0 * t).exp() * (10.0 * t).cos();
        s.clamp(0.94, SCALE_POP_START)
    }
}

/// Per-racer feedback state consumed by the HUD and camera rig.
#[derive(Component, Debug, Clone, Default)]
pub struct TouchdownFeedbackState {
    pub active_banner: Option<FeedbackBanner>,
    pub hitstop_remaining: f32,
    pub pending_shake_trauma: f32,
    pub speed_flash_alpha: f32,
    pub perfect_streak: u32,
    pub align_indicator_alpha: f32,
    pub align_indicator_quality: f32,
    pub dirty_ui: bool,
}

fn finite_or_zero(v: f32) -> f32 {
    if v.is_finite() { v } else { 0.0 }
}

impl TouchdownFeedbackState {
    /// Clears all feedback (e.g. on respawn / race restart).
    pub fn reset(&mut self) {
        let had_banner = self.active_banner.is_some();
        *self = Self::default();
        self.dirty_ui = had_banner;
    }

    /// Offers a banner; it replaces the active one only if it has equal or
    /// higher priority, or the active one has been shown for its minimum hold.
    /// Returns whether the banner was accepted.
    fn offer_banner(&mut self, banner: FeedbackBanner) -> bool {
        let accept = match &self.active_banner {
            None => true,
            Some(active) => {
                active.is_finished()
                    || banner.priority >= active.priority
                    || (banner.kind.is_landing() && active.kind.is_landing())
                    || active.elapsed >= BANNER_MIN_HOLD
            }
        };
        if accept {
            self.active_banner = Some(banner);
            self.dirty_ui = true;
        }
        accept
    }

    fn add_hitstop(&mut self, seconds: f32) {
        let current = finite_or_zero(self.hitstop_remaining).max(0.0);
        self.hitstop_remaining = current.max(finite_or_zero(seconds)).clamp(0.0, MAX_HITSTOP);
    }

    fn add_shake(&mut self, trauma: f32) {
        let current = finite_or_zero(self.pending_shake_trauma).max(0.0);
        self.pending_shake_trauma = current.max(finite_or_zero(trauma)).clamp(0.0, 1.0);
    }

    /// Reacts to a graded touchdown.
    pub fn on_landing(&mut self, grade: LandingGrade, impact_speed: f32) {
        let impact = finite_or_zero(impact_speed).abs();
        match grade {
            LandingGrade::Perfect => {
                self.perfect_streak = self.perfect_streak.saturating_add(1);
                let detail = if self.perfect_streak >= 2 {
                    format!("+12% BOOST  STREAK x{}", self.perfect_streak)
                } else {
                    String::from("+12% BOOST")
                };
                self.offer_banner(FeedbackBanner::new(
                    FeedbackKind::PerfectLanding,
                    "PERFECT LANDING!",
                    detail,
                    GOLD,
                    1.4,
                    100,
                ));
                self.add_hitstop(PERFECT_HITSTOP);
                self.speed_flash_alpha = 1.0;
                self.add_shake(0.22);
            }
            LandingGrade::NoseBonk => {
                self.perfect_streak = 0;
                self.offer_banner(FeedbackBanner::new(
                    FeedbackKind::NoseBonk,
                    "NOSE BONK!",
                    String::from("-42% SPEED"),
                    CRIMSON,
                    1.2,
                    95,
                ));
                self.add_shake(0.55);
            }
            LandingGrade::Hard => {
                self.offer_banner(FeedbackBanner::new(
                    FeedbackKind::HardLanding,
                    "HARD LANDING",
                    String::from("-18% SPEED"),
                    AMBER,
                    1.0,
                    50,
                ));
                self.add_shake(0.38);
            }
            LandingGrade::Clean => {
                if impact > CLEAN_BANNER_MIN_IMPACT {
                    self.offer_banner(FeedbackBanner::new(
                        FeedbackKind::CleanLanding,
                        "CLEAN TOUCHDOWN",
                        String::new(),
                        SUBTLE_CYAN,
                        0.8,
                        20,
                    ));
                    self.add_shake(0.08);
                }
            }
        }
    }

    /// Rail-to-rail chain; banner from x2 upward plus a micro shake.
    pub fn on_rail_chain(&mut self, chain: u32) {
        self.add_shake(0.1);
        if chain < 2 {
            return;
        }
        let idx = (chain - 2) as usize;
        let (headline, detail) = match RAIL_CHAIN_HEADLINES.get(idx) {
            Some(h) => (*h, String::new()),
            None => (RAIL_CHAIN_MAX_HEADLINE, format!("x{chain}")),
        };
        let priority = 60u8.saturating_add(chain.min(20) as u8);
        self.offer_banner(FeedbackBanner::new(
            FeedbackKind::RailChain(chain),
            headline,
            detail,
            CYAN_GOLD,
            1.1,
            priority,
        ));
    }

    /// Drift-boost release. Tier 2 = turbo snap, tier >= 3 = full charge.
    /// Never stomps a fresh higher-priority banner (e.g. Perfect Landing).
    pub fn on_drift_boost(&mut self, tier: u8) {
        if tier < 2 {
            return;
        }
        let (headline, detail, color, priority) = if tier >= 3 {
            ("FULL CHARGE BOOST!", "+15% SPEED", BOOST_VIOLET, 45)
        } else {
            ("TURBO DRIFT SNAP!", "+8% SPEED", BOOST_ORANGE, 40)
        };
        if self.offer_banner(FeedbackBanner::new(
            FeedbackKind::DriftBoost(tier),
            headline,
            String::from(detail),
            color,
            1.0,
            priority,
        )) {
            self.speed_flash_alpha = self.speed_flash_alpha.max(0.6);
        }
        self.add_shake(0.12);
    }

    /// Wall contact. Head-on slams get a banner + hitstop; glancing scrapes
    /// only pulse a subtle shake (no banner spam).
    pub fn on_wall_hit(&mut self, is_head_on: bool, impact_speed: f32) {
        let speed = finite_or_zero(impact_speed).abs();
        if is_head_on {
            self.offer_banner(FeedbackBanner::new(
                FeedbackKind::WallSlam,
                "WALL SLAM!",
                String::new(),
                SLAM_RED,
                0.9,
                85,
            ));
            self.add_hitstop(WALL_SLAM_HITSTOP);
            self.add_shake(0.35 + (speed / 60.0).clamp(0.0, 1.0) * 0.35);
        } else {
            self.add_shake(0.06 + (speed / 60.0).clamp(0.0, 1.0) * 0.1);
        }
    }

    /// Recovered from a stall.
    pub fn on_stall_recovery(&mut self) {
        self.offer_banner(FeedbackBanner::new(
            FeedbackKind::StallRecovery,
            "STALL RECOVERED!",
            String::new(),
            EMERALD,
            1.0,
            70,
        ));
    }

    /// Consecutive sky-ring pass-through.
    pub fn on_sky_ring_chain(&mut self, combo: u32) {
        if combo == 0 {
            return;
        }
        let idx = (combo - 1) as usize;
        let (headline, detail) = match SKY_RING_HEADLINES.get(idx) {
            Some(h) => (*h, String::new()),
            None => (SKY_RING_MAX_HEADLINE, format!("x{combo}")),
        };
        let priority = 62u8.saturating_add(combo.min(20) as u8);
        self.offer_banner(FeedbackBanner::new(
            FeedbackKind::SkyRingChain(combo),
            headline,
            detail,
            BRIGHT_CYAN,
            1.0,
            priority,
        ));
        self.add_shake(0.06);
    }

    /// Shows the airborne alignment indicator with a quality in `[0, 1]`.
    pub fn set_align_indicator(&mut self, quality: f32) {
        self.align_indicator_alpha = 1.0;
        self.align_indicator_quality = finite_or_zero(quality).clamp(0.0, 1.0);
    }

    /// Advances timers. Returns the effective simulation `dt` (`0.0` while a
    /// hitstop micro-freeze is active, otherwise `dt`). Hitstop is clamped to
    /// [`MAX_HITSTOP`] so the simulation can never stall.
    pub fn step(&mut self, dt: f32) -> f32 {
        let dt = finite_or_zero(dt).max(0.0);

        self.speed_flash_alpha =
            (finite_or_zero(self.speed_flash_alpha) - SPEED_FLASH_DECAY * dt).clamp(0.0, 1.0);
        self.align_indicator_alpha = (finite_or_zero(self.align_indicator_alpha)
            - ALIGN_INDICATOR_DECAY * dt)
            .clamp(0.0, 1.0);
        self.pending_shake_trauma = finite_or_zero(self.pending_shake_trauma).clamp(0.0, 1.0);

        if let Some(banner) = &mut self.active_banner {
            banner.elapsed = finite_or_zero(banner.elapsed).max(0.0) + dt;
            if banner.is_finished() {
                self.active_banner = None;
                self.dirty_ui = true;
            }
        }

        let hitstop = finite_or_zero(self.hitstop_remaining).clamp(0.0, MAX_HITSTOP);
        if hitstop > 0.0 && dt > 0.0 {
            self.hitstop_remaining = (hitstop - dt).max(0.0);
            0.0
        } else {
            self.hitstop_remaining = hitstop;
            dt
        }
    }

    /// Drains pending camera-shake trauma so the camera rig consumes it once.
    pub fn take_shake_trauma(&mut self) -> f32 {
        let t = finite_or_zero(self.pending_shake_trauma).clamp(0.0, 1.0);
        self.pending_shake_trauma = 0.0;
        t
    }

    /// Returns and clears the UI dirty flag (text/visibility changed).
    pub fn take_dirty_ui(&mut self) -> bool {
        std::mem::take(&mut self.dirty_ui)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn headline(s: &TouchdownFeedbackState) -> Option<&'static str> {
        s.active_banner.as_ref().map(|b| b.headline)
    }

    #[test]
    fn perfect_landing_sets_banner_hitstop_flash_and_shake() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Perfect, 12.0);
        let b = s.active_banner.as_ref().unwrap();
        assert_eq!(b.kind, FeedbackKind::PerfectLanding);
        assert_eq!(b.headline, "PERFECT LANDING!");
        assert_eq!(b.detail, "+12% BOOST");
        assert_eq!(b.color_rgb, GOLD);
        assert!((s.hitstop_remaining - 0.028).abs() < 1e-6);
        assert_eq!(s.perfect_streak, 1);
        assert_eq!(s.speed_flash_alpha, 1.0);
        assert!((s.pending_shake_trauma - 0.22).abs() < 1e-6);
        assert!(s.dirty_ui);
    }

    #[test]
    fn perfect_streak_increments_and_nose_bonk_resets() {
        let mut s = TouchdownFeedbackState::default();
        for _ in 0..3 {
            s.on_landing(LandingGrade::Perfect, 10.0);
        }
        assert_eq!(s.perfect_streak, 3);
        s.on_landing(LandingGrade::NoseBonk, 10.0);
        assert_eq!(s.perfect_streak, 0);
        assert_eq!(headline(&s), Some("NOSE BONK!"));
        assert!((s.pending_shake_trauma - 0.55).abs() < 1e-6);
    }

    #[test]
    fn hard_landing_is_amber_with_shake() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Hard, 20.0);
        let b = s.active_banner.as_ref().unwrap();
        assert_eq!(b.headline, "HARD LANDING");
        assert_eq!(b.color_rgb, AMBER);
        assert!((s.pending_shake_trauma - 0.38).abs() < 1e-6);
    }

    #[test]
    fn clean_landing_banner_only_above_threshold() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Clean, 3.0);
        assert!(s.active_banner.is_none());
        assert!(!s.dirty_ui);
        s.on_landing(LandingGrade::Clean, 6.0);
        assert_eq!(headline(&s), Some("CLEAN TOUCHDOWN"));
    }

    #[test]
    fn drift_boost_does_not_stomp_fresh_perfect_landing() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Perfect, 10.0);
        s.on_drift_boost(3);
        assert_eq!(headline(&s), Some("PERFECT LANDING!"));
        // After the minimum hold, a drift boost may take over.
        for _ in 0..30 {
            s.step(DT);
        }
        s.on_drift_boost(3);
        assert_eq!(headline(&s), Some("FULL CHARGE BOOST!"));
    }

    #[test]
    fn drift_boost_tiers() {
        let mut s = TouchdownFeedbackState::default();
        s.on_drift_boost(1);
        assert!(s.active_banner.is_none());
        s.on_drift_boost(2);
        assert_eq!(headline(&s), Some("TURBO DRIFT SNAP!"));
        s.on_drift_boost(3);
        assert_eq!(headline(&s), Some("FULL CHARGE BOOST!"));
    }

    #[test]
    fn higher_priority_replaces_lower_immediately() {
        let mut s = TouchdownFeedbackState::default();
        s.on_drift_boost(2);
        s.on_wall_hit(true, 30.0);
        assert_eq!(headline(&s), Some("WALL SLAM!"));
        s.on_landing(LandingGrade::Perfect, 10.0);
        assert_eq!(headline(&s), Some("PERFECT LANDING!"));
        // Lower-priority non-landing event cannot stomp it within the hold.
        s.on_drift_boost(2);
        assert_eq!(headline(&s), Some("PERFECT LANDING!"));
    }

    #[test]
    fn rail_chain_headlines() {
        let mut s = TouchdownFeedbackState::default();
        s.on_rail_chain(1);
        assert!(s.active_banner.is_none());
        assert!(s.pending_shake_trauma > 0.0);
        s.on_rail_chain(2);
        assert_eq!(headline(&s), Some("RAIL CHAIN x2!"));
        s.on_rail_chain(3);
        assert_eq!(headline(&s), Some("RAIL CHAIN x3!"));
        s.on_rail_chain(42);
        let b = s.active_banner.as_ref().unwrap();
        assert_eq!(b.headline, "RAIL CHAIN x10+!");
        assert_eq!(b.detail, "x42");
        assert_eq!(b.kind, FeedbackKind::RailChain(42));
    }

    #[test]
    fn sky_ring_and_stall_recovery_banners() {
        let mut s = TouchdownFeedbackState::default();
        s.on_sky_ring_chain(0);
        assert!(s.active_banner.is_none());
        s.on_sky_ring_chain(4);
        assert_eq!(headline(&s), Some("SKY RING x4!"));
        s.on_stall_recovery();
        let b = s.active_banner.as_ref().unwrap();
        assert_eq!(b.headline, "STALL RECOVERED!");
        assert_eq!(b.color_rgb, EMERALD);
    }

    #[test]
    fn wall_scrape_has_no_banner_but_shakes() {
        let mut s = TouchdownFeedbackState::default();
        s.on_wall_hit(false, 40.0);
        assert!(s.active_banner.is_none());
        assert_eq!(s.hitstop_remaining, 0.0);
        let t = s.pending_shake_trauma;
        assert!(t > 0.0 && t < 0.2);
    }

    #[test]
    fn wall_slam_hitstop_and_shake() {
        let mut s = TouchdownFeedbackState::default();
        s.on_wall_hit(true, 30.0);
        assert!((s.hitstop_remaining - 0.022).abs() < 1e-6);
        assert!(s.pending_shake_trauma >= 0.35);
    }

    #[test]
    fn hitstop_freezes_then_resumes_and_never_stalls() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Perfect, 10.0);
        s.on_wall_hit(true, 60.0);
        assert!(s.hitstop_remaining <= MAX_HITSTOP);
        let mut frozen = 0;
        for _ in 0..100 {
            if s.step(DT) == 0.0 {
                frozen += 1;
            } else {
                break;
            }
        }
        assert!(frozen >= 1);
        assert!(frozen as f32 * DT <= MAX_HITSTOP + DT);
        assert_eq!(s.step(DT), DT);
        assert_eq!(s.hitstop_remaining, 0.0);
    }

    #[test]
    fn hitstop_is_clamped_even_if_field_is_corrupted() {
        let mut s = TouchdownFeedbackState {
            hitstop_remaining: 10.0,
            ..Default::default()
        };
        let mut frozen_time = 0.0;
        for _ in 0..100 {
            if s.step(DT) == 0.0 {
                frozen_time += DT;
            }
        }
        assert!(frozen_time <= MAX_HITSTOP + DT);
    }

    #[test]
    fn banner_alpha_and_scale_bounds() {
        let mut b = FeedbackBanner::new(
            FeedbackKind::PerfectLanding,
            "PERFECT LANDING!",
            String::new(),
            GOLD,
            1.4,
            100,
        );
        assert_eq!(b.alpha(), 0.0);
        assert!((b.scale_pop() - 1.22).abs() < 1e-6);
        b.elapsed = 0.08;
        assert!((b.alpha() - 1.0).abs() < 1e-6);
        b.elapsed = 0.7;
        assert_eq!(b.alpha(), 1.0);
        assert!((b.scale_pop() - 1.0).abs() < 0.01);
        b.elapsed = 1.3;
        assert!(b.alpha() > 0.0 && b.alpha() < 1.0);
        let mut t = 0.0;
        while t < 2.0 {
            b.elapsed = t;
            let a = b.alpha();
            let sc = b.scale_pop();
            assert!((0.0..=1.0).contains(&a));
            assert!((0.94..=1.22).contains(&sc));
            t += 0.005;
        }
        b.elapsed = 1.4;
        assert_eq!(b.alpha(), 0.0);
    }

    #[test]
    fn take_shake_trauma_drains_once() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::NoseBonk, 10.0);
        let t = s.take_shake_trauma();
        assert!((t - 0.55).abs() < 1e-6);
        assert_eq!(s.take_shake_trauma(), 0.0);
    }

    #[test]
    fn dirty_ui_only_on_visibility_changes() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Hard, 20.0);
        assert!(s.take_dirty_ui());
        s.step(DT);
        assert!(!s.dirty_ui, "alpha fade must not dirty the UI");
        for _ in 0..120 {
            s.step(DT);
        }
        assert!(s.active_banner.is_none());
        assert!(s.take_dirty_ui());
        s.step(DT);
        assert!(!s.dirty_ui);
    }

    #[test]
    fn speed_flash_decays() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Perfect, 10.0);
        for _ in 0..60 {
            s.step(DT);
        }
        assert_eq!(s.speed_flash_alpha, 0.0);
    }

    #[test]
    fn nan_and_inf_inputs_are_safe() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Clean, f32::NAN);
        assert!(s.active_banner.is_none());
        s.on_wall_hit(true, f32::INFINITY);
        assert!(s.pending_shake_trauma.is_finite() && s.pending_shake_trauma <= 1.0);
        assert_eq!(s.step(f32::NAN), 0.0);
        assert_eq!(s.step(f32::INFINITY), 0.0);
        assert_eq!(s.step(-1.0), 0.0);
        s.hitstop_remaining = f32::NAN;
        s.speed_flash_alpha = f32::NAN;
        s.pending_shake_trauma = f32::INFINITY;
        assert_eq!(s.step(DT), DT);
        assert!(s.speed_flash_alpha.is_finite());
        assert!(s.take_shake_trauma().is_finite());
        s.set_align_indicator(f32::NAN);
        assert_eq!(s.align_indicator_quality, 0.0);
        let b = FeedbackBanner {
            elapsed: f32::NAN,
            ..FeedbackBanner::new(
                FeedbackKind::WallSlam,
                "WALL SLAM!",
                String::new(),
                SLAM_RED,
                0.9,
                85,
            )
        };
        assert_eq!(b.alpha(), 0.0);
        assert_eq!(b.scale_pop(), 1.0);
    }

    #[test]
    fn reset_clears_everything() {
        let mut s = TouchdownFeedbackState::default();
        s.on_landing(LandingGrade::Perfect, 10.0);
        s.reset();
        assert!(s.active_banner.is_none());
        assert_eq!(s.perfect_streak, 0);
        assert_eq!(s.hitstop_remaining, 0.0);
        assert_eq!(s.pending_shake_trauma, 0.0);
        assert!(s.dirty_ui, "banner disappearing must dirty the UI");
    }
}
