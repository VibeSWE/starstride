//! Ground locomotion animation curves for Starstride machines and riders.
//!
//! Three pure, deterministic samplers drive the "feel" of a machine skimming
//! along the ground:
//!
//! * [`sample_idle_hover`] – buoyant, breathing hover while parked.
//! * [`sample_cruise_moving`] – speed-normalized aero crouch with weight shifts.
//! * [`sample_drift_carve`] – a deep, dramatic carve that swells with charge.
//!
//! Every sampler is a pure function of its inputs (no global state, no clocks,
//! no OS APIs), so it runs identically on native and `wasm32` and can be unit
//! tested headlessly. Outputs are always finite and clamped to sane ranges,
//! even for NaN / infinite inputs.
//!
//! Axis conventions (Bevy, right-handed, forward = `-Z`, up = `+Y`):
//! * Positive pitch (about `+X`) lifts the nose; negative tilts the nose down.
//! * Positive roll (about `+Z`) lifts the right side (banks left). A right turn
//!   (`steer > 0`) therefore produces a *negative* roll.
//! * Positive yaw (about `+Y`) turns left; looking into a right turn is negative.
//! * `steer` is `-1.0` (full left) ..= `1.0` (full right).

use bevy::prelude::*;
use std::f32::consts::TAU;

/// Base idle hover bob frequency (Hz).
pub const IDLE_BOB_HZ: f32 = 1.9;
/// The idle hover loops exactly every two bob cycles (all idle layers are
/// harmonics of `IDLE_BOB_HZ / 2`).
pub const IDLE_LOOP_SECS: f32 = 2.0 / IDLE_BOB_HZ;
/// Maximum normalized speed (`speed / cruise_speed`) the curves respond to.
pub const MAX_SPEED_NORM: f32 = 1.5;
/// Reference speed used to normalize drift speed (m/s).
pub const DRIFT_REFERENCE_SPEED_MPS: f32 = 20.0;
/// Effective radius used to convert ground speed into wheel / spinner spin (m).
pub const WHEEL_RADIUS_M: f32 = 0.35;
/// Idle spinner / wind-up key rotation rate (rad/s).
pub const IDLE_SPIN_RATE_RAD_S: f32 = 2.4;
/// Hard ceiling on spin rate so visuals never alias into a strobe (rad/s).
pub const MAX_SPIN_RATE_RAD_S: f32 = 160.0;

/// Long cruise / drift sample loop. Times are wrapped into this window to keep
/// `f32` phase precision stable during long sessions. The (rare) wrap point is
/// hidden under motion; gameplay usually feeds per-state elapsed time anyway.
const LONG_LOOP_SECS: f32 = 200.0;

/// One frame of locomotion pose offsets, applied additively on top of the
/// machine and rider rest poses.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LocomotionSample {
    /// Vertical hover float offset (m).
    pub machine_bob_y: f32,
    /// Forward aero nose tilt / idle rock (rad, + = nose up).
    pub machine_pitch_rad: f32,
    /// Turn banking roll (rad, + = right side up / bank left).
    pub machine_roll_rad: f32,
    /// Subtle breathing / speed stretch scale.
    pub machine_scale: Vec3,
    /// Rider bob, lean forward into speed, shift into turns (m, machine space).
    pub rider_offset: Vec3,
    /// Rider lean pitch (x), look-into-turn yaw (y), bank roll (z) in radians.
    pub rider_euler: Vec3,
    /// Hand / grip offset: relaxed poise, forward grip, or wide drift balance (m).
    pub hands_offset: Vec3,
    /// Cape / scarf / tail / ear wind-flutter oscillation (rad).
    pub trailing_flutter_rad: f32,
    /// Hover wheel / turbine spinner / wind-up key rotation rate (rad/s).
    pub wheel_spin_rate_rad_s: f32,
    /// Thruster glow / flame scale (1.0 = nominal).
    pub thruster_scale: f32,
}

impl Default for LocomotionSample {
    fn default() -> Self {
        Self {
            machine_bob_y: 0.0,
            machine_pitch_rad: 0.0,
            machine_roll_rad: 0.0,
            machine_scale: Vec3::ONE,
            rider_offset: Vec3::ZERO,
            rider_euler: Vec3::ZERO,
            hands_offset: Vec3::ZERO,
            trailing_flutter_rad: 0.0,
            wheel_spin_rate_rad_s: 0.0,
            thruster_scale: 1.0,
        }
    }
}

// ---------------------------------------------------------------------------
// Input sanitizing helpers
// ---------------------------------------------------------------------------

/// Replaces NaN / infinity with `fallback`.
#[inline]
fn finite_or(value: f32, fallback: f32) -> f32 {
    if value.is_finite() { value } else { fallback }
}

/// Sanitized, wrapped time for phase computations.
#[inline]
fn wrap_time(time_secs: f32, period: f32) -> f32 {
    finite_or(time_secs, 0.0).rem_euclid(period)
}

#[inline]
fn sanitize_steer(steer: f32) -> f32 {
    finite_or(steer, 0.0).clamp(-1.0, 1.0)
}

#[inline]
fn sanitize_unit(value: f32) -> f32 {
    finite_or(value, 0.0).clamp(0.0, 1.0)
}

/// Normalizes a ground speed against a reference speed into `0..=MAX_SPEED_NORM`.
#[inline]
fn speed_norm(speed_mps: f32, reference_mps: f32) -> f32 {
    let reference = finite_or(reference_mps, 1.0).abs().max(0.1);
    let speed = finite_or(speed_mps, 0.0).abs();
    (speed / reference).clamp(0.0, MAX_SPEED_NORM)
}

/// `sin(TAU * hz * t + phase)`.
#[inline]
fn wave(t: f32, hz: f32, phase: f32) -> f32 {
    (TAU * hz * t + phase).sin()
}

/// Wind-flutter frequency for a normalized speed (Hz). Exposed so cloth /
/// secondary-motion code can match the sampler's rhythm.
pub fn flutter_frequency_hz(speed_norm: f32) -> f32 {
    let s = finite_or(speed_norm, 0.0).clamp(0.0, MAX_SPEED_NORM);
    3.0 + 9.0 * s
}

/// Ground-speed driven spin rate, always finite and clamped.
#[inline]
fn spin_from_speed(speed_mps: f32, extra: f32) -> f32 {
    let speed = finite_or(speed_mps, 0.0).abs();
    (IDLE_SPIN_RATE_RAD_S + speed / WHEEL_RADIUS_M + extra).clamp(0.0, MAX_SPIN_RATE_RAD_S)
}

fn clamp_vec3(v: Vec3, limit: Vec3) -> Vec3 {
    Vec3::new(
        finite_or(v.x, 0.0).clamp(-limit.x, limit.x),
        finite_or(v.y, 0.0).clamp(-limit.y, limit.y),
        finite_or(v.z, 0.0).clamp(-limit.z, limit.z),
    )
}

/// Final safety pass: every field finite and inside a sane envelope.
fn finalize(sample: LocomotionSample) -> LocomotionSample {
    let scale = sample.machine_scale;
    LocomotionSample {
        machine_bob_y: finite_or(sample.machine_bob_y, 0.0).clamp(-0.25, 0.25),
        machine_pitch_rad: finite_or(sample.machine_pitch_rad, 0.0).clamp(-0.5, 0.5),
        machine_roll_rad: finite_or(sample.machine_roll_rad, 0.0).clamp(-0.8, 0.8),
        machine_scale: Vec3::new(
            finite_or(scale.x, 1.0).clamp(0.8, 1.2),
            finite_or(scale.y, 1.0).clamp(0.8, 1.2),
            finite_or(scale.z, 1.0).clamp(0.8, 1.2),
        ),
        rider_offset: clamp_vec3(sample.rider_offset, Vec3::new(0.3, 0.3, 0.3)),
        rider_euler: clamp_vec3(sample.rider_euler, Vec3::new(0.7, 0.7, 0.7)),
        hands_offset: clamp_vec3(sample.hands_offset, Vec3::new(0.35, 0.2, 0.25)),
        trailing_flutter_rad: finite_or(sample.trailing_flutter_rad, 0.0).clamp(-0.9, 0.9),
        wheel_spin_rate_rad_s: finite_or(sample.wheel_spin_rate_rad_s, 0.0)
            .clamp(0.0, MAX_SPIN_RATE_RAD_S),
        thruster_scale: finite_or(sample.thruster_scale, 1.0).clamp(0.5, 2.5),
    }
}

// ---------------------------------------------------------------------------
// Idle hover
// ---------------------------------------------------------------------------

/// Gentle buoyant hover while parked: ~1.9 Hz float, playful pitch / roll
/// rock, relaxed rider breathing, and an idle thruster hum in `0.85..=1.0`.
///
/// Loops seamlessly every [`IDLE_LOOP_SECS`].
pub fn sample_idle_hover(time_secs: f32) -> LocomotionSample {
    let t = wrap_time(time_secs, IDLE_LOOP_SECS);
    // Sub-harmonic used for slower rocking layers; keeps the loop exact.
    let half = IDLE_BOB_HZ * 0.5;

    let bob = 0.045 * wave(t, IDLE_BOB_HZ, 0.0) + 0.008 * wave(t, IDLE_BOB_HZ * 2.0, 0.6);
    let pitch = 0.025 * wave(t, IDLE_BOB_HZ, -1.1) + 0.01 * wave(t, half, 0.3);
    let roll = 0.03 * wave(t, half, 1.7);
    // Breathing: squash slightly as the hover dips.
    let breath = wave(t, IDLE_BOB_HZ, 0.0);
    let scale = Vec3::new(
        1.0 - 0.008 * breath,
        1.0 + 0.012 * breath,
        1.0 - 0.008 * breath,
    );

    // Rider follows the hover a beat late, with a slower breathing rise.
    let rider_breath = wave(t, half, 0.0);
    let rider_offset = Vec3::new(
        0.006 * wave(t, half, 2.2),
        0.6 * 0.045 * wave(t, IDLE_BOB_HZ, -0.5) + 0.012 * rider_breath,
        0.0,
    );
    let rider_euler = Vec3::new(
        0.03 + 0.02 * rider_breath, // slight relaxed hunch, breathing
        0.06 * wave(t, half, 0.9),  // idle glance side to side
        -0.5 * roll,                // counter the machine rock to stay level
    );
    let hands_offset = Vec3::new(0.0, 0.01 * wave(t, IDLE_BOB_HZ, -0.8), 0.015);

    let flutter = 0.06 * wave(t, IDLE_BOB_HZ, 0.4) + 0.02 * wave(t, IDLE_BOB_HZ * 3.0, 1.0);
    // Hum lives in 0.85..=1.0: midpoint 0.925 ± 0.075.
    let hum = 0.5 + 0.5 * (0.7 * wave(t, IDLE_BOB_HZ * 2.0, 0.0) + 0.3 * wave(t, half, 0.5));
    let thruster = 0.85 + 0.15 * hum.clamp(0.0, 1.0);

    finalize(LocomotionSample {
        machine_bob_y: bob,
        machine_pitch_rad: pitch,
        machine_roll_rad: roll,
        machine_scale: scale,
        rider_offset,
        rider_euler,
        hands_offset,
        trailing_flutter_rad: flutter,
        wheel_spin_rate_rad_s: IDLE_SPIN_RATE_RAD_S,
        thruster_scale: thruster,
    })
}

// ---------------------------------------------------------------------------
// Cruise glide
// ---------------------------------------------------------------------------

/// Cruise glide while moving.
///
/// * `speed_mps` is normalized by `cruise_speed_mps` into `0..=1.5`.
/// * The machine noses down and stretches with speed; its hover bob tightens
///   (smaller, quicker) as speed rises.
/// * The rider crouches forward into the wind and shifts weight into `steer`.
/// * Cape / scarf / ears flutter faster and harder with speed.
pub fn sample_cruise_moving(
    time_secs: f32,
    speed_mps: f32,
    cruise_speed_mps: f32,
    steer: f32,
) -> LocomotionSample {
    let t = wrap_time(time_secs, LONG_LOOP_SECS);
    let s = speed_norm(speed_mps, cruise_speed_mps);
    let s01 = s / MAX_SPEED_NORM; // 0..=1
    let steer = sanitize_steer(steer);

    // Hover bob: tighter amplitude, quicker rhythm as speed rises.
    let bob_hz = IDLE_BOB_HZ + 1.6 * s;
    let bob_amp = 0.045 * (1.0 - 0.65 * s01);
    let bob = bob_amp * wave(t, bob_hz, 0.0);

    // Aero nose-down tilt plus a small speed chatter.
    let pitch = -0.11 * s + 0.01 * (1.0 - s01) * wave(t, bob_hz, -1.0);
    // Bank into the turn (right turn => negative roll), stronger at speed.
    let bank = 0.18 + 0.12 * s.min(1.0);
    let roll = -steer * bank;

    let scale = Vec3::new(1.0 - 0.02 * s, 1.0 - 0.015 * s, 1.0 + 0.05 * s);

    // Rider: crouch low and forward, shift into the turn.
    let rider_offset = Vec3::new(0.07 * steer, -0.07 * s + 0.6 * bob, -0.09 * s.min(1.2));
    let rider_euler = Vec3::new(
        -0.28 * s.min(1.2),                  // lean forward into speed
        -0.22 * steer,                       // look into the turn
        -steer * (0.06 + 0.06 * s.min(1.0)), // lean in with the bank
    );
    // Gripped forward, inner hand pulls slightly in the steer direction.
    let hands_offset = Vec3::new(0.025 * steer, -0.03 * s, -(0.015 + 0.1 * s.min(1.0)));

    let flutter_amp = 0.08 + 0.4 * s01;
    let flutter = flutter_amp * wave(t, flutter_frequency_hz(s), 0.0);

    let thruster = 1.0 + 0.35 * s + 0.03 * wave(t, 11.0, 0.0);

    finalize(LocomotionSample {
        machine_bob_y: bob,
        machine_pitch_rad: pitch,
        machine_roll_rad: roll,
        machine_scale: scale,
        rider_offset,
        rider_euler,
        hands_offset,
        trailing_flutter_rad: flutter,
        wheel_spin_rate_rad_s: spin_from_speed(speed_mps, 0.0),
        thruster_scale: thruster,
    })
}

// ---------------------------------------------------------------------------
// Drift carve
// ---------------------------------------------------------------------------

/// Deep, dramatic drift carve.
///
/// * The machine banks hard into `steer` with a slight tail kick (nose lift and
///   an over-rotation wobble).
/// * The rider drops low and inside the turn, throwing the outer hand out for
///   balance.
/// * `charge` (`0..=1`) swells the thrusters and adds an energetic pulse.
/// * `speed_mps` is normalized against [`DRIFT_REFERENCE_SPEED_MPS`].
pub fn sample_drift_carve(
    time_secs: f32,
    speed_mps: f32,
    steer: f32,
    charge: f32,
) -> LocomotionSample {
    let t = wrap_time(time_secs, LONG_LOOP_SECS);
    let s = speed_norm(speed_mps, DRIFT_REFERENCE_SPEED_MPS);
    let s01 = s / MAX_SPEED_NORM;
    let steer = sanitize_steer(steer);
    let steer_mag = steer.abs();
    let charge = sanitize_unit(charge);

    // Carve chatter: a quick, small wobble that grows with charge.
    let chatter = wave(t, 7.0 + 5.0 * charge, 0.0);
    let pulse = wave(t, 4.0 + 6.0 * charge, 0.0);

    // Deep bank into the turn.
    let bank = 0.45 + 0.15 * s.min(1.0) + 0.08 * charge;
    let roll = -steer * (bank + 0.015 * chatter);
    // Tail kick: nose lifts as the rear swings out.
    let pitch = 0.07 * steer_mag + 0.02 * s01 + 0.012 * chatter;

    // Low hover, pressed into the ground; tight bob.
    let bob = -0.03 * steer_mag + 0.012 * wave(t, IDLE_BOB_HZ * 2.0, 0.0);

    // Squash under the carve load, with a charge pulse.
    let load = 0.05 * steer_mag;
    let charge_pulse = 0.02 * charge * pulse;
    let scale = Vec3::new(
        1.0 + load + charge_pulse,
        1.0 - load + charge_pulse,
        1.0 + 0.03 * s01 + charge_pulse,
    );

    // Rider: low and inside the turn.
    let rider_offset = Vec3::new(0.16 * steer, -0.12 - 0.03 * charge + 0.4 * bob, -0.04);
    let rider_euler = Vec3::new(-0.22 - 0.06 * charge, -0.4 * steer, -0.35 * steer);
    // Outer hand out wide for balance (opposite the steer direction), raised.
    let hands_offset = Vec3::new(-0.22 * steer, 0.05 + 0.03 * steer_mag, -0.02);

    let flutter_hz = flutter_frequency_hz(s) + 2.0 + 3.0 * charge;
    let flutter_amp = 0.2 + 0.35 * s01 + 0.1 * charge;
    let flutter = flutter_amp * wave(t, flutter_hz, 0.0);

    let thruster = 1.1 + 0.9 * charge + 0.08 * charge * pulse;

    finalize(LocomotionSample {
        machine_bob_y: bob,
        machine_pitch_rad: pitch,
        machine_roll_rad: roll,
        machine_scale: scale,
        rider_offset,
        rider_euler,
        hands_offset,
        trailing_flutter_rad: flutter,
        wheel_spin_rate_rad_s: spin_from_speed(speed_mps * 1.3, 12.0 * charge),
        thruster_scale: thruster,
    })
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-4;

    fn approx(a: f32, b: f32, eps: f32) -> bool {
        (a - b).abs() <= eps
    }

    fn vec_approx(a: Vec3, b: Vec3, eps: f32) -> bool {
        approx(a.x, b.x, eps) && approx(a.y, b.y, eps) && approx(a.z, b.z, eps)
    }

    fn assert_finite(s: &LocomotionSample) {
        let scalars = [
            s.machine_bob_y,
            s.machine_pitch_rad,
            s.machine_roll_rad,
            s.trailing_flutter_rad,
            s.wheel_spin_rate_rad_s,
            s.thruster_scale,
        ];
        for v in scalars {
            assert!(v.is_finite(), "non-finite scalar in {s:?}");
        }
        for v in [
            s.machine_scale,
            s.rider_offset,
            s.rider_euler,
            s.hands_offset,
        ] {
            assert!(v.is_finite(), "non-finite vector in {s:?}");
        }
    }

    fn assert_in_envelope(s: &LocomotionSample) {
        assert_finite(s);
        assert!(s.machine_bob_y.abs() <= 0.25);
        assert!(s.machine_pitch_rad.abs() <= 0.5);
        assert!(s.machine_roll_rad.abs() <= 0.8);
        assert!(s.machine_scale.min_element() >= 0.8 && s.machine_scale.max_element() <= 1.2);
        assert!(s.rider_euler.abs().max_element() <= 0.7);
        assert!(s.trailing_flutter_rad.abs() <= 0.9);
        assert!((0.0..=MAX_SPIN_RATE_RAD_S).contains(&s.wheel_spin_rate_rad_s));
        assert!((0.5..=2.5).contains(&s.thruster_scale));
    }

    fn zero_crossings(f: impl Fn(f32) -> f32, secs: f32, steps: usize) -> usize {
        let mut count = 0;
        let mut prev = f(0.0013);
        for i in 1..=steps {
            let t = 0.0013 + secs * i as f32 / steps as f32;
            let v = f(t);
            if (prev < 0.0) != (v < 0.0) {
                count += 1;
            }
            prev = v;
        }
        count
    }

    fn peak_abs(f: impl Fn(f32) -> f32, secs: f32, steps: usize) -> f32 {
        (0..=steps)
            .map(|i| f(secs * i as f32 / steps as f32).abs())
            .fold(0.0, f32::max)
    }

    #[test]
    fn idle_hover_is_periodic() {
        for i in 0..20 {
            let t = i as f32 * 0.037;
            let a = sample_idle_hover(t);
            let b = sample_idle_hover(t + IDLE_LOOP_SECS);
            let c = sample_idle_hover(t + 5.0 * IDLE_LOOP_SECS);
            for other in [b, c] {
                assert!(approx(a.machine_bob_y, other.machine_bob_y, EPS));
                assert!(approx(a.machine_pitch_rad, other.machine_pitch_rad, EPS));
                assert!(approx(a.machine_roll_rad, other.machine_roll_rad, EPS));
                assert!(approx(a.thruster_scale, other.thruster_scale, EPS));
                assert!(approx(
                    a.trailing_flutter_rad,
                    other.trailing_flutter_rad,
                    EPS
                ));
                assert!(vec_approx(a.rider_offset, other.rider_offset, EPS));
                assert!(vec_approx(a.rider_euler, other.rider_euler, EPS));
            }
        }
    }

    #[test]
    fn idle_bob_runs_near_1_9_hz() {
        // ~1.9 Hz => ~3.8 sign changes per second; dominant component wins.
        let crossings = zero_crossings(|t| sample_idle_hover(t).machine_bob_y, 10.0, 10_000);
        assert!((34..=42).contains(&crossings), "crossings = {crossings}");
    }

    #[test]
    fn idle_thruster_hum_stays_in_range() {
        let mut lo = f32::MAX;
        let mut hi = f32::MIN;
        for i in 0..2000 {
            let th = sample_idle_hover(i as f32 * 0.003).thruster_scale;
            assert!((0.85..=1.0).contains(&th), "hum {th}");
            lo = lo.min(th);
            hi = hi.max(th);
        }
        assert!(hi - lo > 0.05, "hum should visibly pulse");
    }

    #[test]
    fn idle_is_deterministic_and_handles_bad_time() {
        assert_eq!(sample_idle_hover(1.234), sample_idle_hover(1.234));
        for t in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -3.0, 1.0e7] {
            assert_in_envelope(&sample_idle_hover(t));
        }
        assert_eq!(sample_idle_hover(f32::NAN), sample_idle_hover(0.0));
    }

    #[test]
    fn cruise_zero_speed_is_calm_and_safe() {
        let s = sample_cruise_moving(0.5, 0.0, 30.0, 0.0);
        assert_in_envelope(&s);
        assert!(approx(s.machine_roll_rad, 0.0, EPS));
        assert!(s.machine_pitch_rad.abs() < 0.02);
        assert!(approx(s.wheel_spin_rate_rad_s, IDLE_SPIN_RATE_RAD_S, EPS));
    }

    #[test]
    fn cruise_nan_and_degenerate_inputs_are_safe() {
        let bad = [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, 0.0, -5.0];
        for &t in &bad {
            for &speed in &bad {
                for &cruise in &bad {
                    for &steer in &bad {
                        assert_in_envelope(&sample_cruise_moving(t, speed, cruise, steer));
                    }
                }
            }
        }
        let nan = sample_cruise_moving(1.0, f32::NAN, 30.0, f32::NAN);
        let zero = sample_cruise_moving(1.0, 0.0, 30.0, 0.0);
        assert_eq!(nan, zero);
    }

    #[test]
    fn cruise_steer_roll_is_symmetric() {
        for &steer in &[0.25, 0.6, 1.0] {
            let r = sample_cruise_moving(2.0, 25.0, 30.0, steer);
            let l = sample_cruise_moving(2.0, 25.0, 30.0, -steer);
            assert!(approx(r.machine_roll_rad, -l.machine_roll_rad, EPS));
            assert!(
                r.machine_roll_rad < 0.0,
                "right turn banks right (negative roll)"
            );
            assert!(approx(r.rider_offset.x, -l.rider_offset.x, EPS));
            assert!(approx(r.rider_euler.y, -l.rider_euler.y, EPS));
            assert!(approx(r.rider_euler.z, -l.rider_euler.z, EPS));
            assert!(
                r.rider_offset.x > 0.0,
                "rider shifts weight into right turn"
            );
        }
    }

    #[test]
    fn cruise_leans_forward_more_at_speed_and_clamps_normalization() {
        let slow = sample_cruise_moving(0.0, 5.0, 30.0, 0.0);
        let fast = sample_cruise_moving(0.0, 30.0, 30.0, 0.0);
        assert!(fast.rider_euler.x < slow.rider_euler.x);
        assert!(fast.machine_pitch_rad < slow.machine_pitch_rad);
        assert!(fast.machine_scale.z > slow.machine_scale.z);
        assert!(fast.thruster_scale > slow.thruster_scale);
        // Beyond 1.5x cruise the pose saturates.
        let cap = sample_cruise_moving(0.0, 45.0, 30.0, 0.0);
        let over = sample_cruise_moving(0.0, 9000.0, 30.0, 0.0);
        assert!(approx(cap.machine_pitch_rad, over.machine_pitch_rad, EPS));
        assert!(vec_approx(cap.rider_euler, over.rider_euler, EPS));
    }

    #[test]
    fn cruise_flutter_is_faster_and_stronger_at_speed() {
        let slow = zero_crossings(
            |t| sample_cruise_moving(t, 3.0, 30.0, 0.0).trailing_flutter_rad,
            2.0,
            8000,
        );
        let fast = zero_crossings(
            |t| sample_cruise_moving(t, 40.0, 30.0, 0.0).trailing_flutter_rad,
            2.0,
            8000,
        );
        assert!(fast > slow * 2, "slow {slow} fast {fast}");
        let slow_amp = peak_abs(
            |t| sample_cruise_moving(t, 3.0, 30.0, 0.0).trailing_flutter_rad,
            2.0,
            4000,
        );
        let fast_amp = peak_abs(
            |t| sample_cruise_moving(t, 40.0, 30.0, 0.0).trailing_flutter_rad,
            2.0,
            4000,
        );
        assert!(fast_amp > slow_amp);
    }

    #[test]
    fn cruise_hover_bob_tightens_with_speed() {
        let slow = peak_abs(
            |t| sample_cruise_moving(t, 0.0, 30.0, 0.0).machine_bob_y,
            3.0,
            6000,
        );
        let fast = peak_abs(
            |t| sample_cruise_moving(t, 45.0, 30.0, 0.0).machine_bob_y,
            3.0,
            6000,
        );
        assert!(fast < slow * 0.6, "slow {slow} fast {fast}");
        let slow_x = zero_crossings(
            |t| sample_cruise_moving(t, 0.0, 30.0, 0.0).machine_bob_y,
            3.0,
            6000,
        );
        let fast_x = zero_crossings(
            |t| sample_cruise_moving(t, 45.0, 30.0, 0.0).machine_bob_y,
            3.0,
            6000,
        );
        assert!(fast_x > slow_x);
    }

    #[test]
    fn wheel_spin_grows_with_speed() {
        let a = sample_cruise_moving(0.0, 5.0, 30.0, 0.0).wheel_spin_rate_rad_s;
        let b = sample_cruise_moving(0.0, 25.0, 30.0, 0.0).wheel_spin_rate_rad_s;
        assert!(b > a && a > IDLE_SPIN_RATE_RAD_S);
        let huge = sample_cruise_moving(0.0, 1.0e9, 30.0, 0.0).wheel_spin_rate_rad_s;
        assert!(approx(huge, MAX_SPIN_RATE_RAD_S, EPS));
    }

    #[test]
    fn drift_banks_deeper_than_cruise() {
        for &steer in &[-1.0, -0.5, 0.5, 1.0] {
            for i in 0..10 {
                let t = i as f32 * 0.11;
                let cruise = sample_cruise_moving(t, 45.0, 30.0, steer);
                let drift = sample_drift_carve(t, 20.0, steer, 0.0);
                assert!(
                    drift.machine_roll_rad.abs() > cruise.machine_roll_rad.abs() + 0.05,
                    "steer {steer}: drift {} cruise {}",
                    drift.machine_roll_rad,
                    cruise.machine_roll_rad
                );
                assert!(drift.rider_euler.z.abs() > cruise.rider_euler.z.abs());
            }
        }
    }

    #[test]
    fn drift_is_symmetric_with_outer_hand_out() {
        let r = sample_drift_carve(0.75, 22.0, 1.0, 0.5);
        let l = sample_drift_carve(0.75, 22.0, -1.0, 0.5);
        assert!(approx(r.machine_roll_rad, -l.machine_roll_rad, EPS));
        assert!(approx(r.machine_pitch_rad, l.machine_pitch_rad, EPS));
        assert!(approx(r.rider_offset.x, -l.rider_offset.x, EPS));
        // Rider leans inside (toward steer), outer hand goes the other way.
        assert!(r.rider_offset.x > 0.0 && r.hands_offset.x < 0.0);
        assert!(l.rider_offset.x < 0.0 && l.hands_offset.x > 0.0);
        // Rider drops low and the nose kicks up.
        assert!(r.rider_offset.y < -0.1);
        assert!(r.machine_pitch_rad > 0.0);
    }

    #[test]
    fn drift_thruster_swells_with_charge() {
        for i in 0..50 {
            let t = i as f32 * 0.021;
            let none = sample_drift_carve(t, 20.0, 0.8, 0.0).thruster_scale;
            let half = sample_drift_carve(t, 20.0, 0.8, 0.5).thruster_scale;
            let full = sample_drift_carve(t, 20.0, 0.8, 1.0).thruster_scale;
            assert!(none < half && half < full, "{none} {half} {full}");
        }
        // Charge is clamped to 0..=1.
        let over = sample_drift_carve(0.3, 20.0, 0.8, 7.0);
        let full = sample_drift_carve(0.3, 20.0, 0.8, 1.0);
        assert_eq!(over, full);
    }

    #[test]
    fn drift_nan_inputs_are_safe() {
        let bad = [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, 0.0, -2.0];
        for &t in &bad {
            for &speed in &bad {
                for &steer in &bad {
                    for &charge in &bad {
                        assert_in_envelope(&sample_drift_carve(t, speed, steer, charge));
                    }
                }
            }
        }
    }

    #[test]
    fn all_samplers_stay_finite_and_clamped_over_sweep() {
        for ti in 0..40 {
            let t = ti as f32 * 0.173 + 1000.0;
            assert_in_envelope(&sample_idle_hover(t));
            for si in 0..12 {
                let speed = si as f32 * 6.0;
                for steer_i in -4..=4 {
                    let steer = steer_i as f32 * 0.35; // includes out-of-range values
                    assert_in_envelope(&sample_cruise_moving(t, speed, 30.0, steer));
                    for ci in 0..=4 {
                        let charge = ci as f32 * 0.3;
                        assert_in_envelope(&sample_drift_carve(t, speed, steer, charge));
                    }
                }
            }
        }
    }
}
