//! Deterministic secondary motion (overlap & follow-through) for character
//! accessories such as `top_hat`, `mustache`, `monocle`, `ears`, `tail`,
//! `cape`, `scarf_tails`, `antenna_star` and `windup_key`.
//!
//! Everything here is pure math driven by an explicit `dt`, so it behaves the
//! same on native and `wasm32-unknown-unknown` and is fully unit-testable.
//! Springs are integrated with semi-implicit Euler, internally sub-stepped at
//! no more than [`MAX_SUBSTEP`] seconds so that a huge frame hitch can never
//! make them explode.

use bevy::prelude::*;
use std::f32::consts::TAU;

/// Largest internal integration step (seconds).
pub const MAX_SUBSTEP: f32 = 1.0 / 120.0;

/// Largest `dt` a single `step` call will simulate. Longer hitches are
/// truncated so the cost of one call stays bounded.
pub const MAX_FRAME_DT: f32 = 1.0;

#[inline]
fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

#[inline]
fn finite_vec_or_zero(v: Vec3) -> Vec3 {
    if v.is_finite() { v } else { Vec3::ZERO }
}

/// Splits `dt` into equal sub-steps of at most [`MAX_SUBSTEP`].
/// Returns `None` when `dt` is not a positive finite number.
#[inline]
fn substeps(dt: f32) -> Option<(u32, f32)> {
    if !dt.is_finite() || dt <= 0.0 {
        return None;
    }
    let dt = dt.min(MAX_FRAME_DT);
    let n = (dt / MAX_SUBSTEP).ceil().max(1.0) as u32;
    Some((n, dt / n as f32))
}

#[inline]
fn sanitize_params(stiffness: f32, damping: f32, clamp_abs: f32) -> (f32, f32, f32) {
    (
        finite_or(stiffness, 0.0).max(0.0),
        finite_or(damping, 0.0).max(0.0),
        // A non-positive or non-finite clamp means "unclamped".
        if clamp_abs.is_finite() && clamp_abs > 0.0 {
            clamp_abs
        } else {
            f32::INFINITY
        },
    )
}

/// A scalar damped spring (`x'' = k (target - x) - c x'`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Spring1D {
    pub value: f32,
    pub velocity: f32,
    pub stiffness: f32,
    pub damping: f32,
    /// Maximum absolute value the spring may reach (`INFINITY` = unclamped).
    pub clamp_abs: f32,
}

impl Spring1D {
    pub fn new(stiffness: f32, damping: f32, clamp_abs: f32) -> Self {
        let (stiffness, damping, clamp_abs) = sanitize_params(stiffness, damping, clamp_abs);
        Self {
            value: 0.0,
            velocity: 0.0,
            stiffness,
            damping,
            clamp_abs,
        }
    }

    /// Advances the spring toward `target` by `dt` seconds and returns the new
    /// value. Invalid input (NaN/inf target, non-positive dt) never corrupts
    /// the state.
    pub fn step(&mut self, target: f32, dt: f32) -> f32 {
        if !self.value.is_finite() || !self.velocity.is_finite() {
            self.reset();
        }
        let Some((n, h)) = substeps(dt) else {
            return self.value;
        };
        let limit = if self.clamp_abs.is_nan() || self.clamp_abs <= 0.0 {
            f32::INFINITY
        } else {
            self.clamp_abs
        };
        let target = finite_or(target, self.value).clamp(-limit, limit);
        let k = finite_or(self.stiffness, 0.0).max(0.0);
        let c = finite_or(self.damping, 0.0).max(0.0);
        for _ in 0..n {
            let accel = k * (target - self.value) - c * self.velocity;
            self.velocity += accel * h;
            self.value += self.velocity * h;
            if self.value > limit {
                self.value = limit;
                self.velocity = self.velocity.min(0.0);
            } else if self.value < -limit {
                self.value = -limit;
                self.velocity = self.velocity.max(0.0);
            }
        }
        if !self.value.is_finite() || !self.velocity.is_finite() {
            self.reset();
        }
        self.value
    }

    /// Instantly adds `delta_v` to the velocity (ignored if not finite).
    pub fn impulse(&mut self, delta_v: f32) {
        if delta_v.is_finite() {
            self.velocity += delta_v;
        }
    }

    /// Returns the spring to rest at zero, keeping its tuning.
    pub fn reset(&mut self) {
        self.value = 0.0;
        self.velocity = 0.0;
    }
}

/// A 3D damped spring. `clamp_abs` limits the length of `value`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Spring3D {
    pub value: Vec3,
    pub velocity: Vec3,
    pub stiffness: f32,
    pub damping: f32,
    /// Maximum length of `value` (`INFINITY` = unclamped).
    pub clamp_abs: f32,
}

impl Spring3D {
    pub fn new(stiffness: f32, damping: f32, clamp_abs: f32) -> Self {
        let (stiffness, damping, clamp_abs) = sanitize_params(stiffness, damping, clamp_abs);
        Self {
            value: Vec3::ZERO,
            velocity: Vec3::ZERO,
            stiffness,
            damping,
            clamp_abs,
        }
    }

    /// Advances the spring toward `target` by `dt` seconds and returns the new
    /// value.
    pub fn step(&mut self, target: Vec3, dt: f32) -> Vec3 {
        if !self.value.is_finite() || !self.velocity.is_finite() {
            self.reset();
        }
        let Some((n, h)) = substeps(dt) else {
            return self.value;
        };
        let limit = if self.clamp_abs.is_nan() || self.clamp_abs <= 0.0 {
            f32::INFINITY
        } else {
            self.clamp_abs
        };
        let target = if target.is_finite() {
            target.clamp_length_max(limit)
        } else {
            self.value
        };
        let k = finite_or(self.stiffness, 0.0).max(0.0);
        let c = finite_or(self.damping, 0.0).max(0.0);
        for _ in 0..n {
            let accel = k * (target - self.value) - c * self.velocity;
            self.velocity += accel * h;
            self.value += self.velocity * h;
            let len = self.value.length();
            if len > limit {
                let dir = self.value / len;
                self.value = dir * limit;
                // Remove the outward velocity component.
                let outward = self.velocity.dot(dir);
                if outward > 0.0 {
                    self.velocity -= dir * outward;
                }
            }
        }
        if !self.value.is_finite() || !self.velocity.is_finite() {
            self.reset();
        }
        self.value
    }

    /// Instantly adds `delta_v` to the velocity (ignored if not finite).
    pub fn impulse(&mut self, delta_v: Vec3) {
        if delta_v.is_finite() {
            self.velocity += delta_v;
        }
    }

    /// Returns the spring to rest at the origin, keeping its tuning.
    pub fn reset(&mut self) {
        self.value = Vec3::ZERO;
        self.velocity = Vec3::ZERO;
    }
}

/// Per-character secondary motion state driving accessory offsets.
///
/// Conventions (local character space): `+Y` is up, `-Z` is backward.
/// * `headgear_spring` – positional offset (metres) for `top_hat`, `ears`,
///   `antenna_star`.
/// * `trailing_pitch` – backward stream angle (radians) for `cape`,
///   `scarf_tails`, `tail`; positive = lifted backward.
/// * `trailing_sway` – lateral whip angle (radians); positive = swings to the
///   character's left (opposite a right turn).
/// * `flair_bounce` – small bob/twitch offset for `mustache`, `monocle`,
///   `chest_gem`.
/// * `windup_angle_rad` – continuous spin for `windup_key` & propellers,
///   wrapped to `[0, TAU)`.
#[derive(Component, Debug, Clone)]
pub struct SecondaryMotionState {
    pub headgear_spring: Spring3D,
    pub trailing_pitch: Spring1D,
    pub trailing_sway: Spring1D,
    pub flair_bounce: Spring1D,
    pub windup_angle_rad: f32,
    pub prev_vertical_vel: f32,
    pub prev_forward_speed: f32,
}

impl SecondaryMotionState {
    /// Headgear offset per unit of vertical acceleration (m per m/s²).
    const HEADGEAR_ACCEL_GAIN: f32 = 0.004;
    /// Headgear offset per unit of forward acceleration (m per m/s²).
    const HEADGEAR_FWD_ACCEL_GAIN: f32 = 0.003;
    /// Headgear lateral lean per unit of steer.
    const HEADGEAR_STEER_GAIN: f32 = 0.03;
    /// Clamp on accelerations fed into the targets (m/s²).
    const MAX_ACCEL: f32 = 60.0;
    /// Base windup speed (rad/s) and extra per m/s of forward speed.
    const WINDUP_BASE_RAD_S: f32 = TAU * 0.5;
    const WINDUP_SPEED_GAIN: f32 = 0.4;

    /// Advances all accessory springs.
    ///
    /// * `forward_speed` – signed forward speed (m/s).
    /// * `vertical_vel` – world vertical velocity (m/s, +up).
    /// * `steer` – turn input in `[-1, 1]`, positive = right.
    /// * `time_secs` – elapsed time for idle flair oscillation.
    /// * `dt` – frame delta (seconds).
    pub fn step(
        &mut self,
        forward_speed: f32,
        vertical_vel: f32,
        steer: f32,
        time_secs: f32,
        dt: f32,
    ) {
        if !dt.is_finite() || dt <= 0.0 {
            return;
        }
        let forward_speed = finite_or(forward_speed, 0.0).clamp(-200.0, 200.0);
        let vertical_vel = finite_or(vertical_vel, 0.0).clamp(-200.0, 200.0);
        let steer = finite_or(steer, 0.0).clamp(-1.0, 1.0);
        let time_secs = finite_or(time_secs, 0.0);
        self.prev_vertical_vel = finite_or(self.prev_vertical_vel, vertical_vel);
        self.prev_forward_speed = finite_or(self.prev_forward_speed, forward_speed);
        if !self.windup_angle_rad.is_finite() {
            self.windup_angle_rad = 0.0;
        }

        let accel_dt = dt.clamp(MAX_SUBSTEP, MAX_FRAME_DT);
        let vert_accel = ((vertical_vel - self.prev_vertical_vel) / accel_dt)
            .clamp(-Self::MAX_ACCEL, Self::MAX_ACCEL);
        let fwd_accel = ((forward_speed - self.prev_forward_speed) / accel_dt)
            .clamp(-Self::MAX_ACCEL, Self::MAX_ACCEL);

        // Headgear lags behind accelerations (inertia), leans out of turns.
        let headgear_target = finite_vec_or_zero(Vec3::new(
            -steer * Self::HEADGEAR_STEER_GAIN,
            -vert_accel * Self::HEADGEAR_ACCEL_GAIN,
            -fwd_accel * Self::HEADGEAR_FWD_ACCEL_GAIN,
        ));
        self.headgear_spring.step(headgear_target, dt);

        // Trailing cloth streams back with speed and lifts while falling.
        let pitch_target = (forward_speed.abs() * 0.05 - vertical_vel * 0.04).clamp(-0.6, 1.4);
        self.trailing_pitch.step(pitch_target, dt);

        // Lateral whip opposite the turn, stronger at speed.
        let sway_target = (-steer * (0.3 + forward_speed.abs() * 0.02)).clamp(-0.9, 0.9);
        self.trailing_sway.step(sway_target, dt);

        // Gentle idle bob plus a nudge from vertical acceleration.
        let idle = (time_secs * TAU * 0.5).sin() * 0.02;
        let flair_target = idle - vert_accel * 0.001;
        self.flair_bounce.step(flair_target, dt);

        // Windup key: always turns forward, faster when moving.
        let sim_dt = dt.min(MAX_FRAME_DT);
        let spin_rate = Self::WINDUP_BASE_RAD_S + forward_speed.abs() * Self::WINDUP_SPEED_GAIN;
        self.windup_angle_rad = (self.windup_angle_rad + spin_rate * sim_dt).rem_euclid(TAU);

        self.prev_vertical_vel = vertical_vel;
        self.prev_forward_speed = forward_speed;
    }

    /// Kick for takeoff: `top_hat` pops up, cape dips, mustache twitches.
    pub fn on_jump_impulse(&mut self, lift: f32) {
        let lift = finite_or(lift, 0.0).clamp(-50.0, 50.0);
        self.headgear_spring.impulse(Vec3::Y * lift * 0.6);
        self.trailing_pitch.impulse(-lift * 0.8);
        self.flair_bounce.impulse(lift * 0.4);
    }

    /// Kick for landing: headgear squashes down, cape flicks up, flair bobs.
    pub fn on_landing_impulse(&mut self, impact: f32) {
        let impact = finite_or(impact, 0.0).abs().min(50.0);
        self.headgear_spring.impulse(Vec3::NEG_Y * impact * 0.5);
        self.trailing_pitch.impulse(impact * 0.6);
        self.flair_bounce.impulse(-impact * 0.5);
    }

    /// Returns every accessory to rest, keeping spring tuning.
    pub fn reset(&mut self) {
        self.headgear_spring.reset();
        self.trailing_pitch.reset();
        self.trailing_sway.reset();
        self.flair_bounce.reset();
        self.windup_angle_rad = 0.0;
        self.prev_vertical_vel = 0.0;
        self.prev_forward_speed = 0.0;
    }
}

impl Default for SecondaryMotionState {
    fn default() -> Self {
        Self {
            // Underdamped (ζ ≈ 0.45) for a visible hat pop & settle.
            headgear_spring: Spring3D::new(180.0, 12.0, 0.25),
            // ζ ≈ 0.52: cloth that overshoots once, then settles.
            trailing_pitch: Spring1D::new(60.0, 8.0, 1.6),
            // ζ ≈ 0.47: snappy lateral whip.
            trailing_sway: Spring1D::new(90.0, 9.0, 1.0),
            // ζ ≈ 0.31: springy mustache/monocle twitch.
            flair_bounce: Spring1D::new(260.0, 10.0, 0.3),
            windup_angle_rad: 0.0,
            prev_vertical_vel: 0.0,
            prev_forward_speed: 0.0,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn run1(s: &mut Spring1D, target: f32, secs: f32, dt: f32) {
        let n = (secs / dt).round() as usize;
        for _ in 0..n {
            s.step(target, dt);
        }
    }

    #[test]
    fn spring1d_converges_to_target() {
        let mut s = Spring1D::new(100.0, 20.0, 10.0);
        run1(&mut s, 1.0, 3.0, DT);
        assert!((s.value - 1.0).abs() < 1e-3, "value {}", s.value);
        assert!(s.velocity.abs() < 1e-2);
    }

    #[test]
    fn spring1d_underdamped_overshoots_then_settles() {
        let mut s = Spring1D::new(200.0, 6.0, 10.0);
        let mut peak = f32::MIN;
        for _ in 0..600 {
            peak = peak.max(s.step(1.0, DT));
        }
        assert!(peak > 1.05, "expected overshoot, peak {peak}");
        assert!((s.value - 1.0).abs() < 1e-3, "settled {}", s.value);
    }

    #[test]
    fn spring1d_critically_damped_does_not_overshoot() {
        // ζ = c / (2√k) = 20 / 20 = 1.
        let mut s = Spring1D::new(100.0, 20.0, 10.0);
        for _ in 0..600 {
            assert!(s.step(1.0, DT) <= 1.0 + 1e-3);
        }
    }

    #[test]
    fn spring1d_large_dt_is_stable() {
        let mut s = Spring1D::new(5000.0, 5.0, f32::INFINITY);
        for _ in 0..40 {
            let v = s.step(1.0, 0.25);
            assert!(v.is_finite() && v.abs() < 3.0, "exploded: {v}");
        }
        assert!((s.value - 1.0).abs() < 0.05, "value {}", s.value);
    }

    #[test]
    fn spring3d_large_dt_is_stable_and_converges() {
        let mut s = Spring3D::new(3000.0, 30.0, 0.0);
        let target = Vec3::new(1.0, -2.0, 0.5);
        for _ in 0..40 {
            let v = s.step(target, 0.25);
            assert!(v.is_finite() && v.length() < 10.0);
        }
        assert!((s.value - target).length() < 1e-2);
    }

    #[test]
    fn spring_clamp_is_respected() {
        let mut s = Spring1D::new(500.0, 1.0, 0.5);
        s.impulse(100.0);
        for _ in 0..120 {
            assert!(s.step(10.0, DT).abs() <= 0.5 + 1e-6);
        }
        let mut s3 = Spring3D::new(500.0, 1.0, 0.25);
        s3.impulse(Vec3::new(50.0, 50.0, 0.0));
        for _ in 0..120 {
            assert!(s3.step(Vec3::splat(5.0), DT).length() <= 0.25 + 1e-5);
        }
    }

    #[test]
    fn impulse_and_reset() {
        let mut s = Spring1D::new(100.0, 10.0, 1.0);
        s.impulse(2.0);
        assert_eq!(s.velocity, 2.0);
        s.step(0.0, DT);
        assert!(s.value > 0.0);
        s.reset();
        assert_eq!((s.value, s.velocity), (0.0, 0.0));
        assert_eq!(s.stiffness, 100.0);
    }

    #[test]
    fn nan_inputs_never_corrupt_springs() {
        let mut s = Spring1D::new(f32::NAN, f32::INFINITY, f32::NAN);
        assert!(s.stiffness.is_finite() && s.damping.is_finite());
        s = Spring1D::new(100.0, 10.0, 1.0);
        s.step(0.5, DT);
        let before = s.value;
        s.impulse(f32::NAN);
        assert_eq!(s.step(f32::NAN, DT), s.value);
        assert!(s.value.is_finite());
        assert_eq!(s.step(1.0, f32::NAN), s.value);
        assert_eq!(s.step(1.0, -1.0), s.value);
        assert!(before.is_finite());

        let mut s3 = Spring3D::new(100.0, 10.0, 1.0);
        s3.impulse(Vec3::new(f32::NAN, 0.0, 0.0));
        assert!(s3.step(Vec3::splat(f32::NAN), DT).is_finite());
        s3.value = Vec3::splat(f32::NAN);
        assert!(s3.step(Vec3::ONE * 0.1, DT).is_finite());
    }

    #[test]
    fn steps_are_deterministic() {
        let mut a = SecondaryMotionState::default();
        let mut b = SecondaryMotionState::default();
        for i in 0..300 {
            let t = i as f32 * DT;
            let steer = (t * 1.3).sin();
            a.step(8.0 + t, (t * 2.0).cos() * 3.0, steer, t, DT);
            b.step(8.0 + t, (t * 2.0).cos() * 3.0, steer, t, DT);
        }
        assert_eq!(a.headgear_spring, b.headgear_spring);
        assert_eq!(a.trailing_sway, b.trailing_sway);
        assert_eq!(a.windup_angle_rad, b.windup_angle_rad);
    }

    #[test]
    fn jump_impulse_lifts_top_hat_then_settles() {
        let mut m = SecondaryMotionState::default();
        m.on_jump_impulse(2.0);
        let mut peak = 0.0_f32;
        for i in 0..240 {
            m.step(0.0, 0.0, 0.0, i as f32 * DT, DT);
            peak = peak.max(m.headgear_spring.value.y);
        }
        assert!(peak > 0.02, "hat should pop up, peak {peak}");
        assert!(m.headgear_spring.value.y.abs() < 1e-3);
        assert!(m.headgear_spring.velocity.length() < 1e-2);
    }

    #[test]
    fn landing_impulse_squashes_headgear_down() {
        let mut m = SecondaryMotionState::default();
        m.on_landing_impulse(3.0);
        let mut low = 0.0_f32;
        for i in 0..240 {
            m.step(0.0, 0.0, 0.0, i as f32 * DT, DT);
            low = low.min(m.headgear_spring.value.y);
        }
        assert!(low < -0.02, "hat should dip, low {low}");
        assert!(m.headgear_spring.value.y.abs() < 1e-3);
    }

    #[test]
    fn turning_whips_trailing_sway_opposite() {
        let mut m = SecondaryMotionState::default();
        for i in 0..120 {
            m.step(10.0, 0.0, 1.0, i as f32 * DT, DT);
        }
        let right = m.trailing_sway.value;
        assert!(right < -0.3, "right turn sways left-negative: {right}");
        for i in 0..120 {
            m.step(10.0, 0.0, -1.0, i as f32 * DT, DT);
        }
        assert!(m.trailing_sway.value > 0.3);
        for i in 0..240 {
            m.step(10.0, 0.0, 0.0, i as f32 * DT, DT);
        }
        assert!(m.trailing_sway.value.abs() < 1e-2);
    }

    #[test]
    fn cape_streams_back_with_speed_and_lifts_when_falling() {
        let mut m = SecondaryMotionState::default();
        for i in 0..180 {
            m.step(0.0, 0.0, 0.0, i as f32 * DT, DT);
        }
        let idle = m.trailing_pitch.value;
        let mut fast = m.clone();
        for i in 0..180 {
            fast.step(15.0, 0.0, 0.0, i as f32 * DT, DT);
        }
        assert!(fast.trailing_pitch.value > idle + 0.5);
        let mut falling = m.clone();
        for i in 0..180 {
            falling.step(0.0, -8.0, 0.0, i as f32 * DT, DT);
        }
        assert!(falling.trailing_pitch.value > idle + 0.2);
    }

    #[test]
    fn windup_key_spins_monotonically() {
        let mut m = SecondaryMotionState::default();
        let mut unwrapped = 0.0_f32;
        let mut prev = m.windup_angle_rad;
        for i in 0..600 {
            m.step((i % 50) as f32 * 0.3, 0.0, 0.0, i as f32 * DT, DT);
            let delta = (m.windup_angle_rad - prev).rem_euclid(TAU);
            assert!(delta > 0.0, "windup must advance every frame");
            assert!((0.0..TAU).contains(&m.windup_angle_rad));
            unwrapped += delta;
            prev = m.windup_angle_rad;
        }
        // At least the base rate for 10 s.
        assert!(unwrapped >= SecondaryMotionState::WINDUP_BASE_RAD_S * 10.0 - 1e-2);
    }

    #[test]
    fn state_survives_nan_and_huge_dt() {
        let mut m = SecondaryMotionState::default();
        m.on_jump_impulse(f32::NAN);
        m.on_landing_impulse(f32::INFINITY);
        m.step(f32::NAN, f32::INFINITY, f32::NAN, f32::NAN, DT);
        m.step(5.0, 3.0, 0.5, 1.0, f32::NAN);
        m.step(5.0, 3.0, 0.5, 1.0, 0.25);
        m.step(500.0, -500.0, 9.0, 1e9, 10.0);
        assert!(m.headgear_spring.value.is_finite());
        assert!(m.trailing_pitch.value.is_finite());
        assert!(m.trailing_sway.value.is_finite());
        assert!(m.flair_bounce.value.is_finite());
        assert!(m.windup_angle_rad.is_finite());
        assert!(m.headgear_spring.value.length() <= m.headgear_spring.clamp_abs + 1e-5);
    }

    #[test]
    fn reset_returns_to_rest() {
        let mut m = SecondaryMotionState::default();
        m.on_jump_impulse(3.0);
        for i in 0..30 {
            m.step(12.0, 4.0, 0.7, i as f32 * DT, DT);
        }
        m.reset();
        let d = SecondaryMotionState::default();
        assert_eq!(m.headgear_spring, d.headgear_spring);
        assert_eq!(m.trailing_pitch, d.trailing_pitch);
        assert_eq!(m.trailing_sway, d.trailing_sway);
        assert_eq!(m.flair_bounce, d.flair_bounce);
        assert_eq!(m.windup_angle_rad, 0.0);
    }
}
