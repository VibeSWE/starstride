//! Perfect Landing vs. Hard Bonk evaluator and squash-and-rebound landing animation.
//!
//! Landing flat (parallel) to the terrain slope after a decent jump yields a crisp
//! [`LandingGrade::Perfect`] with a speed bonus and a celebratory squash-rebound.
//! Landing nose-down or steeply banked produces a clumsy [`LandingGrade::NoseBonk`]
//! wobble that bleeds speed. All math here is pure and headless-testable.

use bevy::prelude::*;
use std::f32::consts::{PI, TAU};

/// Minimum airtime (seconds) required before a landing can be graded Perfect.
pub const PERFECT_MIN_AIRTIME: f32 = 0.75;
/// Maximum pitch / roll / alignment error (radians, ~12°) for a Perfect landing.
pub const PERFECT_MAX_ERROR_RAD: f32 = 0.21;
/// Vertical impact speed above which a landing is considered an extreme dive and
/// can no longer be Perfect.
pub const PERFECT_MAX_IMPACT: f32 = 30.0;
/// Surface-relative pitch (radians) below which the machine bonks its nose.
pub const NOSE_BONK_PITCH_RAD: f32 = -0.35;
/// Total misalignment (radians, ~32°) above which the machine bonks.
pub const NOSE_BONK_MISALIGN_RAD: f32 = 32.0 * PI / 180.0;
/// Vertical impact speed above which a landing is graded Hard.
pub const HARD_IMPACT_SPEED: f32 = 18.0;

/// Quality of a landing, ordered from best feeling to worst.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum LandingGrade {
    #[default]
    Clean,
    Perfect,
    Hard,
    NoseBonk,
}

impl LandingGrade {
    /// Multiplier applied to horizontal speed on touchdown.
    pub fn speed_multiplier(self) -> f32 {
        match self {
            LandingGrade::Perfect => 1.12,
            LandingGrade::Clean => 1.0,
            LandingGrade::Hard => 0.82,
            LandingGrade::NoseBonk => 0.58,
        }
    }

    /// HUD popup label.
    pub fn label(self) -> &'static str {
        match self {
            LandingGrade::Perfect => "PERFECT LANDING!",
            LandingGrade::Clean => "LANDING",
            LandingGrade::Hard => "HARD LANDING",
            LandingGrade::NoseBonk => "BONK!",
        }
    }

    /// Animation length in seconds for this grade.
    fn duration(self) -> f32 {
        match self {
            LandingGrade::Perfect => 0.55,
            LandingGrade::Clean => 0.40,
            LandingGrade::Hard => 0.60,
            LandingGrade::NoseBonk => 0.85,
        }
    }

    /// Base squash amplitude (fraction of height) for this grade.
    fn squash_amplitude(self) -> f32 {
        match self {
            LandingGrade::Perfect => 0.22,
            LandingGrade::Clean => 0.14,
            LandingGrade::Hard => 0.32,
            LandingGrade::NoseBonk => 0.18,
        }
    }
}

/// Per-frame additive pose produced by the landing animation.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LandingImpactPose {
    pub machine_offset: Vec3,
    pub machine_euler: Vec3,
    pub machine_scale: Vec3,
    pub rider_offset: Vec3,
    pub hands_offset: Vec3,
    pub ring_vfx_progress: f32,
}

impl LandingImpactPose {
    /// Neutral pose: no offsets, unit scale, ring fully expanded.
    pub const REST: Self = Self {
        machine_offset: Vec3::ZERO,
        machine_euler: Vec3::ZERO,
        machine_scale: Vec3::ONE,
        rider_offset: Vec3::ZERO,
        hands_offset: Vec3::ZERO,
        ring_vfx_progress: 1.0,
    };
}

/// Drives the squash-and-rebound landing animation for one machine.
#[derive(Component, Debug, Clone, Default)]
pub struct LandingAnimState {
    pub grade: LandingGrade,
    pub elapsed: f32,
    pub duration: f32,
    pub impact_intensity: f32,
    pub active: bool,
}

#[inline]
fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

/// Wraps an angle into `[-PI, PI]`.
#[inline]
fn wrap_angle(a: f32) -> f32 {
    let w = (a + PI).rem_euclid(TAU) - PI;
    if w.is_finite() { w } else { 0.0 }
}

impl LandingAnimState {
    /// Starts a new landing animation, restarting any one in progress.
    pub fn trigger(&mut self, grade: LandingGrade, impact_speed: f32) {
        let speed = finite_or(impact_speed, 0.0).abs();
        self.grade = grade;
        self.elapsed = 0.0;
        self.duration = grade.duration();
        self.impact_intensity = (speed / HARD_IMPACT_SPEED).clamp(0.25, 1.5);
        self.active = true;
    }

    /// Advances the animation by `dt` seconds.
    ///
    /// Returns `None` while idle. On the frame the animation finishes it returns the
    /// exact [`LandingImpactPose::REST`] pose so consumers can snap back cleanly.
    pub fn step(&mut self, dt: f32) -> Option<LandingImpactPose> {
        if !self.active {
            return None;
        }
        let duration = finite_or(self.duration, 0.0);
        let dt = if dt.is_infinite() && dt.is_sign_positive() {
            duration.max(0.0)
        } else {
            finite_or(dt, 0.0).max(0.0)
        };
        self.elapsed = finite_or(self.elapsed, 0.0).max(0.0) + dt;
        if duration <= 0.0 || self.elapsed >= duration {
            self.elapsed = duration.max(0.0);
            self.active = false;
            return Some(LandingImpactPose::REST);
        }
        Some(self.pose_at(self.elapsed / duration))
    }

    /// Samples the pose at normalised time `t` in `[0, 1)`.
    fn pose_at(&self, t: f32) -> LandingImpactPose {
        let t = t.clamp(0.0, 1.0);
        let intensity = finite_or(self.impact_intensity, 0.25).clamp(0.0, 1.5);
        // Envelope that is exactly zero at t = 1 so everything settles to rest.
        let envelope = (1.0 - t) * (1.0 - t);
        // Damped spring: squash first (positive), then rebound overshoot, decaying.
        let spring = (-3.5 * t).exp() * (2.5 * TAU * t).cos() * envelope;

        let amp = self.grade.squash_amplitude() * intensity.max(0.4);
        let squash = (amp * spring).clamp(-0.45, 0.45);
        // Volume-preserving: y * x * z == 1.
        let sy = 1.0 - squash;
        let sxz = 1.0 / sy.sqrt();
        let machine_scale = Vec3::new(sxz, sy, sxz);

        let machine_offset = Vec3::new(0.0, -0.18 * squash.max(0.0) * intensity, 0.0);

        let mut machine_euler = Vec3::ZERO;
        let mut rider_offset = Vec3::new(0.0, -0.35 * squash, 0.0);
        let mut hands_offset = Vec3::new(0.0, -0.2 * squash, 0.0);

        match self.grade {
            LandingGrade::Perfect => {
                // Celebratory pop: rider springs up mid-animation.
                let pop = (t * PI).sin() * envelope.sqrt();
                rider_offset.y += 0.12 * pop;
                hands_offset.y += 0.18 * pop;
            }
            LandingGrade::NoseBonk => {
                // Clumsy pitch/roll wobble that decays.
                let decay = (-2.5 * t).exp() * envelope;
                machine_euler.x = -0.28 * decay * (3.0 * TAU * t).cos();
                machine_euler.z = 0.18 * decay * (2.0 * TAU * t + 0.6).sin();
                rider_offset.z -= 0.15 * decay;
                hands_offset.z -= 0.1 * decay;
            }
            LandingGrade::Hard => {
                machine_euler.x = 0.06 * spring * intensity;
            }
            LandingGrade::Clean => {}
        }

        // Ring expands over the first 60% with an ease-out curve.
        let r = (t / 0.6).min(1.0);
        let ring_vfx_progress = (1.0 - (1.0 - r) * (1.0 - r)).clamp(0.0, 1.0);

        LandingImpactPose {
            machine_offset,
            machine_euler,
            machine_scale,
            rider_offset,
            hands_offset,
            ring_vfx_progress,
        }
    }
}

/// Grades a touchdown.
///
/// * `machine_pitch_rad` — positive is nose-up (rotation about local X).
/// * `machine_roll_rad` — rotation about local Z.
/// * `surface_normal` — terrain normal at the contact point (need not be normalised).
/// * `impact_down_speed` — downward speed at contact (m/s, sign ignored).
/// * `airtime_secs` — time spent airborne before this contact.
///
/// Errors are measured relative to the slope, so landing parallel to a tilted hill
/// counts as flat. Non-finite inputs are sanitised and never panic.
pub fn evaluate_landing(
    machine_pitch_rad: f32,
    machine_roll_rad: f32,
    surface_normal: Vec3,
    impact_down_speed: f32,
    airtime_secs: f32,
) -> LandingGrade {
    let pitch = wrap_angle(finite_or(machine_pitch_rad, 0.0));
    let roll = wrap_angle(finite_or(machine_roll_rad, 0.0));
    let speed = finite_or(impact_down_speed, 0.0).abs();
    let airtime = finite_or(airtime_secs, 0.0).max(0.0);

    let normal = if surface_normal.is_finite() {
        surface_normal.try_normalize().unwrap_or(Vec3::Y)
    } else {
        Vec3::Y
    };

    // Slope pitch / roll that a perfectly aligned machine would have.
    let surface_pitch = normal.z.atan2(normal.y);
    let surface_roll = (-normal.x).atan2(normal.y);
    let pitch_err = wrap_angle(pitch - surface_pitch);
    let roll_err = wrap_angle(roll - surface_roll);

    // Total angle between machine up and the surface normal.
    let rotation = Quat::from_rotation_x(pitch) * Quat::from_rotation_z(roll);
    let machine_up = rotation * Vec3::Y;
    let misalign = machine_up.dot(normal).clamp(-1.0, 1.0).acos();
    let misalign = finite_or(misalign, PI);

    if pitch_err < NOSE_BONK_PITCH_RAD || misalign > NOSE_BONK_MISALIGN_RAD {
        return LandingGrade::NoseBonk;
    }

    let flat = pitch_err.abs() <= PERFECT_MAX_ERROR_RAD
        && roll_err.abs() <= PERFECT_MAX_ERROR_RAD
        && misalign <= PERFECT_MAX_ERROR_RAD;
    if airtime >= PERFECT_MIN_AIRTIME && flat && speed <= PERFECT_MAX_IMPACT {
        return LandingGrade::Perfect;
    }

    if speed > HARD_IMPACT_SPEED {
        return LandingGrade::Hard;
    }

    LandingGrade::Clean
}

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-4;

    fn tilted_normal(pitch: f32, roll: f32) -> Vec3 {
        (Quat::from_rotation_x(pitch) * Quat::from_rotation_z(roll)) * Vec3::Y
    }

    fn run_to_end(state: &mut LandingAnimState, dt: f32) -> Vec<LandingImpactPose> {
        let mut poses = Vec::new();
        for _ in 0..10_000 {
            match state.step(dt) {
                Some(p) => poses.push(p),
                None => break,
            }
        }
        poses
    }

    #[test]
    fn speed_multipliers_match_spec() {
        assert_eq!(LandingGrade::Perfect.speed_multiplier(), 1.12);
        assert_eq!(LandingGrade::Clean.speed_multiplier(), 1.0);
        assert_eq!(LandingGrade::Hard.speed_multiplier(), 0.82);
        assert_eq!(LandingGrade::NoseBonk.speed_multiplier(), 0.58);
    }

    #[test]
    fn labels_match_spec() {
        assert_eq!(LandingGrade::Perfect.label(), "PERFECT LANDING!");
        assert_eq!(LandingGrade::Clean.label(), "LANDING");
        assert_eq!(LandingGrade::Hard.label(), "HARD LANDING");
        assert_eq!(LandingGrade::NoseBonk.label(), "BONK!");
        assert_eq!(LandingGrade::default(), LandingGrade::Clean);
    }

    #[test]
    fn flat_landing_on_flat_ground_after_long_air_is_perfect() {
        let g = evaluate_landing(0.05, -0.08, Vec3::Y, 9.0, 1.2);
        assert_eq!(g, LandingGrade::Perfect);
    }

    #[test]
    fn short_hop_is_clean_not_perfect() {
        let g = evaluate_landing(0.0, 0.0, Vec3::Y, 4.0, 0.3);
        assert_eq!(g, LandingGrade::Clean);
    }

    #[test]
    fn aligned_with_uphill_slope_is_perfect() {
        let slope = 0.4; // ~23° hill
        let n = tilted_normal(slope, 0.0);
        assert_eq!(
            evaluate_landing(slope, 0.0, n, 10.0, 1.0),
            LandingGrade::Perfect
        );
    }

    #[test]
    fn aligned_with_downhill_slope_is_not_a_bonk() {
        // Absolute pitch is steeply nose-down, but parallel to the hill.
        let slope = -0.5;
        let n = tilted_normal(slope, 0.0);
        assert_eq!(
            evaluate_landing(slope, 0.0, n, 8.0, 1.0),
            LandingGrade::Perfect
        );
    }

    #[test]
    fn aligned_with_banked_slope_is_perfect() {
        let bank = 0.3;
        let n = tilted_normal(0.0, bank);
        assert_eq!(
            evaluate_landing(0.0, bank, n, 6.0, 0.9),
            LandingGrade::Perfect
        );
    }

    #[test]
    fn flat_machine_on_tilted_hill_is_not_perfect() {
        let n = tilted_normal(0.4, 0.0);
        let g = evaluate_landing(0.0, 0.0, n, 6.0, 1.5);
        assert_ne!(g, LandingGrade::Perfect);
    }

    #[test]
    fn steep_nose_down_is_nose_bonk() {
        assert_eq!(
            evaluate_landing(-0.5, 0.0, Vec3::Y, 5.0, 2.0),
            LandingGrade::NoseBonk
        );
    }

    #[test]
    fn steep_bank_is_nose_bonk() {
        assert_eq!(
            evaluate_landing(0.0, 0.7, Vec3::Y, 5.0, 2.0),
            LandingGrade::NoseBonk
        );
    }

    #[test]
    fn hard_landing_threshold() {
        assert_eq!(
            evaluate_landing(0.0, 0.0, Vec3::Y, 18.0, 0.2),
            LandingGrade::Clean
        );
        assert_eq!(
            evaluate_landing(0.0, 0.0, Vec3::Y, 18.5, 0.2),
            LandingGrade::Hard
        );
        // Sign of the down speed is ignored.
        assert_eq!(
            evaluate_landing(0.0, 0.0, Vec3::Y, -25.0, 0.2),
            LandingGrade::Hard
        );
    }

    #[test]
    fn extreme_dive_cannot_be_perfect() {
        assert_eq!(
            evaluate_landing(0.0, 0.0, Vec3::Y, 40.0, 3.0),
            LandingGrade::Hard
        );
    }

    #[test]
    fn evaluate_is_nan_safe() {
        let g = evaluate_landing(f32::NAN, f32::INFINITY, Vec3::NAN, f32::NAN, f32::NAN);
        assert_eq!(g, LandingGrade::Clean);
        // Zero normal falls back to world up.
        assert_eq!(
            evaluate_landing(0.0, 0.0, Vec3::ZERO, 5.0, 1.0),
            LandingGrade::Perfect
        );
    }

    #[test]
    fn idle_state_steps_to_none() {
        let mut s = LandingAnimState::default();
        assert!(s.step(0.016).is_none());
    }

    #[test]
    fn squash_rebound_settles_to_one() {
        for grade in [
            LandingGrade::Perfect,
            LandingGrade::Clean,
            LandingGrade::Hard,
            LandingGrade::NoseBonk,
        ] {
            let mut s = LandingAnimState::default();
            s.trigger(grade, 20.0);
            let poses = run_to_end(&mut s, 1.0 / 60.0);
            assert!(!poses.is_empty());
            let last = *poses.last().unwrap();
            assert_eq!(last, LandingImpactPose::REST);
            assert!(!s.active);
            assert!(s.step(0.016).is_none());
            // Near the end, scale is already very close to one (no pop on settle).
            let second_last = poses[poses.len() - 2];
            assert!((second_last.machine_scale - Vec3::ONE).abs().max_element() < 0.01);
        }
    }

    #[test]
    fn squash_preserves_volume_and_rebounds() {
        let mut s = LandingAnimState::default();
        s.trigger(LandingGrade::Hard, 25.0);
        let poses = run_to_end(&mut s, 1.0 / 120.0);
        let mut saw_squash = false;
        let mut saw_stretch = false;
        for p in &poses {
            let v = p.machine_scale.x * p.machine_scale.y * p.machine_scale.z;
            assert!((v - 1.0).abs() < 1e-3, "volume {v}");
            assert!(p.machine_scale.is_finite());
            if p.machine_scale.y < 0.9 {
                saw_squash = true;
            }
            if p.machine_scale.y > 1.02 {
                saw_stretch = true;
            }
        }
        assert!(saw_squash && saw_stretch);
    }

    #[test]
    fn perfect_landing_rider_pops_up() {
        let mut s = LandingAnimState::default();
        s.trigger(LandingGrade::Perfect, 8.0);
        let poses = run_to_end(&mut s, 1.0 / 60.0);
        assert!(poses.iter().any(|p| p.rider_offset.y > 0.02));
    }

    #[test]
    fn nose_bonk_wobbles() {
        let mut s = LandingAnimState::default();
        s.trigger(LandingGrade::NoseBonk, 10.0);
        let poses = run_to_end(&mut s, 1.0 / 60.0);
        assert!(poses.iter().any(|p| p.machine_euler.x < -0.1));
        assert!(poses.iter().any(|p| p.machine_euler.z.abs() > 0.05));
    }

    #[test]
    fn ring_vfx_progress_is_monotonic_and_bounded() {
        let mut s = LandingAnimState::default();
        s.trigger(LandingGrade::Perfect, 12.0);
        let poses = run_to_end(&mut s, 1.0 / 60.0);
        let mut prev = -EPS;
        for p in &poses {
            assert!((0.0..=1.0).contains(&p.ring_vfx_progress));
            assert!(p.ring_vfx_progress + EPS >= prev);
            prev = p.ring_vfx_progress;
        }
        assert!((prev - 1.0).abs() < EPS);
    }

    #[test]
    fn animation_is_nan_safe() {
        let mut s = LandingAnimState::default();
        s.trigger(LandingGrade::Hard, f32::NAN);
        assert!(s.impact_intensity.is_finite());
        let p = s.step(f32::NAN).expect("active");
        assert!(p.machine_scale.is_finite());
        assert!(p.machine_offset.is_finite());
        let p = s.step(f32::INFINITY).expect("finishing frame");
        assert_eq!(p, LandingImpactPose::REST);
        assert!(!s.active);
    }

    #[test]
    fn retrigger_restarts_animation() {
        let mut s = LandingAnimState::default();
        s.trigger(LandingGrade::Clean, 5.0);
        s.step(0.2);
        s.trigger(LandingGrade::NoseBonk, 5.0);
        assert_eq!(s.elapsed, 0.0);
        assert_eq!(s.grade, LandingGrade::NoseBonk);
        assert!(s.active);
    }
}
