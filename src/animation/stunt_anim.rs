//! Stunt and special-traversal animation samplers for Starstride.
//!
//! Three pure, stateless samplers turn gameplay inputs into a procedural
//! [`StuntAnimSample`] that the render layer can apply on top of the rest pose:
//!
//! * **Quick Spin 720° Cyclone** ([`sample_quick_spin`]): a snappy parabolic hop
//!   with a centrifugal horizontal stretch and wings/arms flung wide.
//! * **Rail Grind Hover-Surf** ([`sample_rail_grind_surf`]): a sideways
//!   snowboard stance with knee-pump bounce, steer-reactive counter-arm balance
//!   and crisp rail-contact vibration.
//! * **Star Cannon Ballistic Launch** ([`sample_cannon_ballistic`]): a tight
//!   trembling curl while charging inside the cannon muzzle, then a torpedo
//!   stretch and superman pose across the ballistic arc.
//!
//! Conventions: offsets are metres in machine-local space (Bevy axes: +Y up,
//! -Z forward), eulers are radians `(pitch X, yaw Y, roll Z)`. `hands_offset`
//! and `feet_offset` describe the right-side limb; the left side mirrors X.
//! Every output is guaranteed finite, even for NaN/infinite inputs.

use bevy::prelude::*;
use std::f32::consts::{PI, TAU};

/// Peak height of the Quick Spin hop, in metres.
pub const QUICK_SPIN_HOP_HEIGHT: f32 = 0.28;
/// Peak centrifugal scale of the machine at mid-spin.
pub const QUICK_SPIN_PEAK_SCALE: Vec3 = Vec3::new(1.18, 0.88, 1.18);
/// Sideways snowboard stance yaw of the rider while rail grinding, in radians.
pub const RAIL_STANCE_YAW: f32 = 0.48;
/// Maximum rail speed considered by the grind sampler, in m/s.
pub const RAIL_MAX_SPEED_MPS: f32 = 60.0;

/// One procedural pose sample layered over the machine and rider rest pose.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct StuntAnimSample {
    /// Machine translation offset (m).
    pub machine_offset: Vec3,
    /// Machine rotation offset as `(pitch, yaw, roll)` radians.
    pub machine_euler: Vec3,
    /// Machine non-uniform squash/stretch scale.
    pub machine_scale: Vec3,
    /// Rider translation offset relative to the seat (m).
    pub rider_offset: Vec3,
    /// Rider rotation offset as `(pitch, yaw, roll)` radians.
    pub rider_euler: Vec3,
    /// Right-hand offset from its rest pose (left mirrors X).
    pub hands_offset: Vec3,
    /// Right-foot offset from its rest pose (left mirrors X).
    pub feet_offset: Vec3,
    /// Wing spread multiplier (1.0 = rest).
    pub wing_spread_scale: f32,
    /// Thruster flame/glow multiplier (1.0 = rest).
    pub thruster_scale: f32,
}

impl Default for StuntAnimSample {
    fn default() -> Self {
        Self::NEUTRAL
    }
}

impl StuntAnimSample {
    /// Rest pose: no offsets, unit scale, rest wings and thrusters.
    pub const NEUTRAL: Self = Self {
        machine_offset: Vec3::ZERO,
        machine_euler: Vec3::ZERO,
        machine_scale: Vec3::ONE,
        rider_offset: Vec3::ZERO,
        rider_euler: Vec3::ZERO,
        hands_offset: Vec3::ZERO,
        feet_offset: Vec3::ZERO,
        wing_spread_scale: 1.0,
        thruster_scale: 1.0,
    };

    /// Returns `true` when every component of the sample is finite.
    pub fn is_finite(&self) -> bool {
        self.machine_offset.is_finite()
            && self.machine_euler.is_finite()
            && self.machine_scale.is_finite()
            && self.rider_offset.is_finite()
            && self.rider_euler.is_finite()
            && self.hands_offset.is_finite()
            && self.feet_offset.is_finite()
            && self.wing_spread_scale.is_finite()
            && self.thruster_scale.is_finite()
    }

    /// Replaces any non-finite component with its neutral value and keeps
    /// scales strictly positive.
    fn sanitized(self) -> Self {
        fn vec_or(v: Vec3, fallback: Vec3) -> Vec3 {
            Vec3::new(
                finite_or(v.x, fallback.x),
                finite_or(v.y, fallback.y),
                finite_or(v.z, fallback.z),
            )
        }
        Self {
            machine_offset: vec_or(self.machine_offset, Vec3::ZERO),
            machine_euler: vec_or(self.machine_euler, Vec3::ZERO),
            machine_scale: vec_or(self.machine_scale, Vec3::ONE).max(Vec3::splat(0.05)),
            rider_offset: vec_or(self.rider_offset, Vec3::ZERO),
            rider_euler: vec_or(self.rider_euler, Vec3::ZERO),
            hands_offset: vec_or(self.hands_offset, Vec3::ZERO),
            feet_offset: vec_or(self.feet_offset, Vec3::ZERO),
            wing_spread_scale: finite_or(self.wing_spread_scale, 1.0).max(0.0),
            thruster_scale: finite_or(self.thruster_scale, 1.0).max(0.0),
        }
    }
}

#[inline]
fn finite_or(value: f32, fallback: f32) -> f32 {
    if value.is_finite() { value } else { fallback }
}

#[inline]
fn unit(value: f32) -> f32 {
    finite_or(value, 0.0).clamp(0.0, 1.0)
}

/// Wraps time into a bounded window so very large clocks keep float precision.
#[inline]
fn wrap_time(time_secs: f32) -> f32 {
    finite_or(time_secs, 0.0).rem_euclid(1000.0)
}

/// Smooth `0 → 1 → 0` bell over `0..=1`, exactly zero at both ends.
#[inline]
fn bell(p: f32) -> f32 {
    if p <= 0.0 || p >= 1.0 {
        0.0
    } else {
        (PI * p).sin().max(0.0)
    }
}

/// Quick Spin 720° Cyclone.
///
/// * `spin_progress`: normalised spin progress `0.0..=1.0` (clamped).
/// * `spin_angle_rad`: current accumulated spin yaw, applied to the machine.
///
/// The machine pops on a `+0.28 m` parabolic hop (zero at both ends, peak at
/// `0.5`), stretches horizontally to `(1.18, 0.88, 1.18)` at mid-spin and
/// settles crisply back to the rest pose at `1.0`.
pub fn sample_quick_spin(spin_progress: f32, spin_angle_rad: f32) -> StuntAnimSample {
    let p = unit(spin_progress);
    let yaw = finite_or(spin_angle_rad, 0.0).rem_euclid(TAU);

    // Exact parabola: 4p(1-p) peaks at 1.0 when p = 0.5.
    let hop = 4.0 * p * (1.0 - p) * QUICK_SPIN_HOP_HEIGHT;
    let s = bell(p);
    let stretch = Vec3::ONE + (QUICK_SPIN_PEAK_SCALE - Vec3::ONE) * s;

    StuntAnimSample {
        machine_offset: Vec3::new(0.0, hop, 0.0),
        machine_euler: Vec3::new(-0.08 * s, yaw, 0.0),
        machine_scale: stretch,
        // Rider sinks into the seat and leans back against centrifugal pull.
        rider_offset: Vec3::new(0.0, -0.05 * s, 0.03 * s),
        rider_euler: Vec3::new(-0.14 * s, 0.0, 0.0),
        // Arms flung wide and slightly up for the cyclone silhouette.
        hands_offset: Vec3::new(0.36 * s, 0.10 * s, 0.04 * s),
        // Feet tuck up and out to brace.
        feet_offset: Vec3::new(0.06 * s, 0.07 * s, 0.0),
        wing_spread_scale: 1.0 + 0.65 * s,
        thruster_scale: 1.0 + 0.8 * s,
    }
    .sanitized()
}

/// Rail Grind Hover-Surf.
///
/// * `time_secs`: animation clock for rhythmic pump and vibration.
/// * `speed_mps`: grind speed (clamped to `0..=60`), drives pump rate and buzz.
/// * `steer`: player steer `-1.0..=1.0` (clamped); positive is right.
///
/// The rider stands sideways (`rider_euler.y ≈ 0.48 rad`), pumps the knees,
/// leans into the steer while swinging the arms the opposite way for balance,
/// and the machine buzzes with crisp rail-contact vibration.
pub fn sample_rail_grind_surf(time_secs: f32, speed_mps: f32, steer: f32) -> StuntAnimSample {
    let t = wrap_time(time_secs);
    let speed = finite_or(speed_mps, 0.0).clamp(0.0, RAIL_MAX_SPEED_MPS);
    let speed_n = speed / RAIL_MAX_SPEED_MPS;
    let steer = finite_or(steer, 0.0).clamp(-1.0, 1.0);

    // Knee pump: 1.4 Hz at rest, quickens with speed up to 3.8 Hz.
    let pump_hz = 1.4 + 2.4 * speed_n;
    let pump = 0.5 + 0.5 * (TAU * pump_hz * t).sin(); // 0..1
    let crouch = -0.06 - 0.05 * pump;

    // Rail-contact buzz: high-frequency, amplitude grows with speed.
    let buzz_amp = 0.003 + 0.009 * speed_n;
    let buzz = (TAU * 37.0 * t).sin() * buzz_amp;
    let buzz_b = (TAU * 53.0 * t + 1.3).sin() * buzz_amp;

    // Idle balance sway layered under the steer response.
    let sway = 0.035 * (TAU * 0.9 * t).sin();

    StuntAnimSample {
        machine_offset: Vec3::new(buzz_b * 0.5, buzz, 0.0),
        machine_euler: Vec3::new(buzz_b * 2.0, 0.0, -0.14 * steer),
        machine_scale: Vec3::ONE,
        rider_offset: Vec3::new(0.06 * steer, crouch, 0.0),
        rider_euler: Vec3::new(0.10 * pump, RAIL_STANCE_YAW + 0.05 * steer, -0.22 * steer),
        // Counter-arm: arms swing opposite the lean to balance.
        hands_offset: Vec3::new(-0.20 * steer + sway, 0.12 + 0.04 * pump, 0.0),
        // Knees compress with the crouch; front foot shifts with steer.
        feet_offset: Vec3::new(0.03 * steer, 0.5 * crouch, 0.0),
        wing_spread_scale: 0.85 + 0.12 * steer.abs(),
        thruster_scale: 0.6 + 0.5 * speed_n,
    }
    .sanitized()
}

/// Star Cannon Ballistic Launch.
///
/// * `charging`: `true` while held inside the cannon muzzle.
/// * `progress`: charge level `0..=1` while charging, otherwise ballistic arc
///   progress `0..=1` (clamped).
/// * `time_secs`: clock for tremble and the joyful in-flight wiggle.
///
/// Charging curls the machine and rider into a tight trembling ball; flight
/// stretches into a torpedo along the forward axis with a superman pose that
/// pitches nose-up at launch and nose-down toward the landing.
pub fn sample_cannon_ballistic(charging: bool, progress: f32, time_secs: f32) -> StuntAnimSample {
    let p = unit(progress);
    let t = wrap_time(time_secs);

    if charging {
        let c = p;
        let tremble_amp = 0.004 + 0.012 * c;
        let tremble = Vec3::new(
            (TAU * 23.0 * t).sin() * tremble_amp,
            (TAU * 31.0 * t + 0.7).sin() * tremble_amp * 0.6,
            (TAU * 19.0 * t + 2.1).sin() * tremble_amp * 0.4,
        );
        StuntAnimSample {
            machine_offset: Vec3::new(0.0, -0.06 * c, 0.0) + tremble,
            machine_euler: Vec3::new(0.12 * c, 0.0, tremble.x * 3.0),
            machine_scale: Vec3::new(1.0 - 0.08 * c, 1.0 - 0.24 * c, 1.0 - 0.10 * c),
            rider_offset: Vec3::new(0.0, -0.18 * c, -0.04 * c),
            rider_euler: Vec3::new(0.65 * c, 0.0, 0.0),
            hands_offset: Vec3::new(-0.12 * c, -0.10 * c, -0.06 * c),
            feet_offset: Vec3::new(-0.04 * c, 0.10 * c, -0.05 * c),
            wing_spread_scale: 1.0 - 0.75 * c,
            thruster_scale: 0.3 + 0.9 * c,
        }
        .sanitized()
    } else {
        let f = p;
        // Explosive at launch, relaxing but still streamlined through the arc.
        let e = 1.0 - 0.6 * f * f;
        let joy = (TAU * 1.5 * t).sin();
        StuntAnimSample {
            machine_offset: Vec3::ZERO,
            // Nose-up at launch, level at apex, nose-down on descent.
            machine_euler: Vec3::new(0.55 * (1.0 - 2.0 * f), 0.0, 0.05 * joy),
            // Torpedo stretch along Z (forward), slimmer across X/Y.
            machine_scale: Vec3::new(1.0 - 0.14 * e, 1.0 - 0.14 * e, 1.0 + 0.38 * e),
            rider_offset: Vec3::new(0.0, 0.06, -0.10 * e),
            // Superman: body laid flat forward with a joyful roll wiggle.
            rider_euler: Vec3::new(-1.05 * e - 0.25, 0.0, 0.10 * joy),
            hands_offset: Vec3::new(0.04, 0.24, -0.55 * e - 0.10),
            feet_offset: Vec3::new(0.02, 0.04, 0.32 * e + 0.05),
            // Tucked at launch, unfolding to glide-ready by the end.
            wing_spread_scale: 0.55 + 0.45 * f,
            thruster_scale: 1.0 + (1.0 - f) * (1.0 - f),
        }
        .sanitized()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-4;

    fn approx(a: f32, b: f32) -> bool {
        (a - b).abs() < EPS
    }

    #[test]
    fn quick_spin_hop_zero_at_start_and_end() {
        assert!(approx(sample_quick_spin(0.0, 0.0).machine_offset.y, 0.0));
        assert!(approx(
            sample_quick_spin(1.0, TAU * 2.0).machine_offset.y,
            0.0
        ));
    }

    #[test]
    fn quick_spin_hop_peaks_at_half() {
        let peak = sample_quick_spin(0.5, PI).machine_offset.y;
        assert!(approx(peak, QUICK_SPIN_HOP_HEIGHT));
        for p in [0.1, 0.25, 0.4, 0.6, 0.75, 0.9] {
            assert!(sample_quick_spin(p, 0.0).machine_offset.y < peak);
        }
    }

    #[test]
    fn quick_spin_hop_is_symmetric_parabola() {
        let a = sample_quick_spin(0.2, 0.0).machine_offset.y;
        let b = sample_quick_spin(0.8, 0.0).machine_offset.y;
        assert!(approx(a, b));
        assert!(approx(a, 4.0 * 0.2 * 0.8 * QUICK_SPIN_HOP_HEIGHT));
    }

    #[test]
    fn quick_spin_centrifugal_stretch_peaks_mid_spin() {
        let mid = sample_quick_spin(0.5, 0.0).machine_scale;
        assert!((mid - QUICK_SPIN_PEAK_SCALE).abs().max_element() < EPS);
        let early = sample_quick_spin(0.2, 0.0).machine_scale;
        assert!(early.x > 1.0 && early.x < mid.x);
        assert!(early.y < 1.0 && early.y > mid.y);
    }

    #[test]
    fn quick_spin_flings_arms_and_wings_wide() {
        let mid = sample_quick_spin(0.5, 0.0);
        assert!(mid.hands_offset.x > 0.3);
        assert!(mid.wing_spread_scale > 1.5);
    }

    #[test]
    fn quick_spin_settles_crisply_at_end() {
        let end = sample_quick_spin(1.0, 4.0 * PI);
        assert_eq!(end.machine_scale, Vec3::ONE);
        assert_eq!(end.hands_offset, Vec3::ZERO);
        assert_eq!(end.rider_offset, Vec3::ZERO);
        assert_eq!(end.wing_spread_scale, 1.0);
        assert_eq!(end.thruster_scale, 1.0);
        // Over-range progress clamps to the settled pose.
        assert_eq!(sample_quick_spin(3.0, 4.0 * PI), end);
    }

    #[test]
    fn quick_spin_applies_wrapped_yaw() {
        let s = sample_quick_spin(0.5, TAU + 1.0);
        assert!(approx(s.machine_euler.y, 1.0));
    }

    #[test]
    fn rail_grind_sideways_stance() {
        for t in [0.0, 0.37, 1.9, 12.5] {
            let s = sample_rail_grind_surf(t, 25.0, 0.0);
            assert!(approx(s.rider_euler.y, RAIL_STANCE_YAW));
        }
        let steered = sample_rail_grind_surf(0.5, 25.0, 1.0);
        assert!((steered.rider_euler.y - RAIL_STANCE_YAW).abs() < 0.1);
    }

    #[test]
    fn rail_grind_steer_shifts_balance_with_counter_arms() {
        let t = 0.0; // idle sway is zero at t = 0
        let right = sample_rail_grind_surf(t, 20.0, 1.0);
        let left = sample_rail_grind_surf(t, 20.0, -1.0);
        assert!(right.rider_offset.x > 0.0 && left.rider_offset.x < 0.0);
        assert!(right.rider_euler.z < 0.0 && left.rider_euler.z > 0.0);
        // Arms counter the lean.
        assert!(right.hands_offset.x < 0.0 && left.hands_offset.x > 0.0);
    }

    #[test]
    fn rail_grind_knee_pump_crouches_and_bounces() {
        let mut lo = f32::MAX;
        let mut hi = f32::MIN;
        for i in 0..200 {
            let y = sample_rail_grind_surf(i as f32 * 0.01, 10.0, 0.0)
                .rider_offset
                .y;
            assert!(y < 0.0);
            lo = lo.min(y);
            hi = hi.max(y);
        }
        assert!(hi - lo > 0.03);
    }

    #[test]
    fn rail_grind_vibration_grows_with_speed() {
        let peak = |speed: f32| {
            (0..400)
                .map(|i| {
                    sample_rail_grind_surf(i as f32 * 0.0011, speed, 0.0)
                        .machine_offset
                        .y
                        .abs()
                })
                .fold(0.0_f32, f32::max)
        };
        let slow = peak(0.0);
        let fast = peak(60.0);
        assert!(slow > 0.0);
        assert!(fast > slow * 2.0);
        assert!(fast < 0.02);
    }

    #[test]
    fn cannon_charge_curls_and_compresses() {
        let s = sample_cannon_ballistic(true, 1.0, 0.0);
        assert!(s.machine_scale.y < 0.8);
        assert!(s.machine_scale.max_element() < 1.0);
        assert!(s.rider_euler.x > 0.5);
        assert!(s.rider_offset.y < -0.1);
        assert!(s.wing_spread_scale < 0.5);
    }

    #[test]
    fn cannon_charge_trembles() {
        let a = sample_cannon_ballistic(true, 1.0, 0.01).machine_offset;
        let b = sample_cannon_ballistic(true, 1.0, 0.03).machine_offset;
        assert!((a - b).length() > 1e-4);
        assert!(a.x.abs() < 0.02 && b.x.abs() < 0.02);
    }

    #[test]
    fn cannon_flight_stretches_like_torpedo() {
        let s = sample_cannon_ballistic(false, 0.0, 0.0);
        assert!(s.machine_scale.z > 1.3);
        assert!(s.machine_scale.x < 0.9 && s.machine_scale.y < 0.9);
        // Superman: body flat forward, arms forward, feet trailing.
        assert!(s.rider_euler.x < -1.0);
        assert!(s.hands_offset.z < -0.5);
        assert!(s.feet_offset.z > 0.3);
        assert!(s.thruster_scale > 1.9);
    }

    #[test]
    fn cannon_charge_vs_flight_contrast() {
        let charge = sample_cannon_ballistic(true, 1.0, 0.2);
        let flight = sample_cannon_ballistic(false, 0.3, 0.2);
        assert!(charge.machine_scale.z < 1.0 && flight.machine_scale.z > 1.0);
        assert!(charge.rider_euler.x > 0.0 && flight.rider_euler.x < 0.0);
    }

    #[test]
    fn cannon_flight_pitch_follows_arc() {
        let up = sample_cannon_ballistic(false, 0.0, 0.0).machine_euler.x;
        let apex = sample_cannon_ballistic(false, 0.5, 0.0).machine_euler.x;
        let down = sample_cannon_ballistic(false, 1.0, 0.0).machine_euler.x;
        assert!(up > 0.4 && approx(apex, 0.0) && down < -0.4);
    }

    #[test]
    fn all_samplers_stay_finite_for_bad_inputs() {
        let bad = [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -1e30, 1e30];
        for &x in &bad {
            for &y in &bad {
                assert!(sample_quick_spin(x, y).is_finite());
                assert!(sample_rail_grind_surf(x, y, x).is_finite());
                assert!(sample_cannon_ballistic(true, x, y).is_finite());
                assert!(sample_cannon_ballistic(false, x, y).is_finite());
            }
        }
    }

    #[test]
    fn inputs_are_clamped() {
        assert_eq!(sample_quick_spin(-2.0, 0.0), sample_quick_spin(0.0, 0.0));
        assert_eq!(
            sample_rail_grind_surf(1.0, 500.0, 9.0),
            sample_rail_grind_surf(1.0, RAIL_MAX_SPEED_MPS, 1.0)
        );
        assert_eq!(
            sample_cannon_ballistic(false, 7.0, 0.5),
            sample_cannon_ballistic(false, 1.0, 0.5)
        );
        assert_eq!(StuntAnimSample::default(), StuntAnimSample::NEUTRAL);
    }
}
