//! Flight-feel assists layered on top of finite flight (`crate::mechanics::flight`).
//!
//! * **Stall nose-drop & dive recovery** — a stalled machine smoothly noses down toward
//!   [`STALL_NOSE_DROP_TARGET_RAD`] regardless of pitch-up input, trading descent for a
//!   modest amount of forward airspeed so the rider can dive out of the stall.
//! * **Fast-drop auto-leveling** — holding the action button mid-air levels pitch/roll
//!   onto the terrain slope under the machine so Perfect Landings are crisp.
//! * **Pre-touchdown alignment predictor** — close to the ground, grades the current
//!   attitude with the exact cones used by [`evaluate_landing`].
//!
//! Sign conventions match `physics.rs` / `landing.rs`: `+pitch` = nose up,
//! `-pitch` = nose down. Pure math, no OS APIs (WASM-safe), headless-testable.
//!
//! Call [`step_flight_assist`] once per frame **after** `HoverKinematics::step_with_flight`
//! so its attitude corrections are the last word before rendering / landing evaluation.

use crate::animation::landing::{
    LandingGrade, NOSE_BONK_MISALIGN_RAD, NOSE_BONK_PITCH_RAD, PERFECT_MIN_AIRTIME,
    evaluate_landing,
};
use crate::config::MachineSpec;
use crate::mechanics::flight::{
    FlightState, FlightStatus, LOW_LIFT_THRESHOLD, STALL_THRESHOLD, derive_flight_tuning,
};
use crate::physics::{HoverKinematics, RiderInput};
use bevy::prelude::{Component, Quat, Vec3};
use std::f32::consts::{PI, TAU};

/// Pitch (radians, nose down) a stalled machine settles toward.
pub const STALL_NOSE_DROP_TARGET_RAD: f32 = -0.38;
/// Exponential rate (1/s) at which the stall nose-drop approaches its target.
pub const STALL_NOSE_DROP_RATE: f32 = 4.0;
/// Fraction of downward speed converted into forward airspeed per second while stalled.
pub const STALL_DIVE_CONVERSION_PER_SEC: f32 = 0.56;
/// Cap on stall-dive forward acceleration as a fraction of machine gravity.
pub const STALL_RECOVERY_MAX_ACCEL_RATIO: f32 = 0.5;
/// Share of the converted airspeed that is paid back out of the descent rate.
pub const STALL_DIVE_SINK_PAYBACK: f32 = 0.3;
/// Linear rate (rad/s) at which fast-drop leveling rotates pitch onto the slope.
///
/// Tuned for a visible, tactile ~100 ms level rather than an instant snap.
/// Kept as the historical name; equals [`AUTO_LEVEL_PITCH_RATE`].
pub const AUTO_LEVEL_RATE: f32 = AUTO_LEVEL_PITCH_RATE;
/// Linear rate (rad/s) at which fast-drop leveling rotates pitch onto the slope.
pub const AUTO_LEVEL_PITCH_RATE: f32 = 4.5;
/// Linear rate (rad/s) at which fast-drop leveling rotates roll onto the slope.
pub const AUTO_LEVEL_ROLL_RATE: f32 = 5.0;
/// Extra downward acceleration (fraction of gravity) applied by the fast-drop button.
/// Mirrors the value integrated by `HoverKinematics::step_with_flight`.
pub const FAST_DROP_GRAVITY_RATIO: f32 = 0.75;
/// Predicted seconds-to-touchdown that opens the alignment predictor window.
pub const PREDICT_TIME_WINDOW_SECS: f32 = 1.35;
/// Height above the hover floor (m) that opens the alignment predictor window.
pub const PREDICT_ALTITUDE_WINDOW_M: f32 = 14.0;
/// Vertical speed (m/s, upward) that ends a descent and re-arms the align lock edge.
pub const DESCENT_REARM_CLIMB_SPEED: f32 = 0.5;
/// Maximum simulation step accepted by the assist.
pub const MAX_ASSIST_DT: f32 = 0.05;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum PreTouchdownReadiness {
    #[default]
    AirborneHigh,
    PerfectAligned,
    Adjusting,
    DangerNoseBonk,
}

#[derive(Component, Debug, Clone, Default)]
pub struct FlightAssistState {
    /// Current commanded stall nose drop below level (radians; negative = still nose-up).
    pub stall_nose_drop_rad: f32,
    pub auto_level_active: bool,
    pub alignment_quality: f32,
    pub readiness: PreTouchdownReadiness,
    pub time_to_ground_secs: f32,
    pub altitude_agl_m: f32,
    pub was_stalled: bool,
    pub just_recovered_from_stall: bool,
    /// True once `just_locked_perfect_align` fired during the current descent.
    pub align_lock_triggered: bool,
}

impl FlightAssistState {
    pub fn reset(&mut self) {
        *self = Self::default();
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FlightAssistOutcome {
    /// Pitch the assist is steering toward this frame (stall drop or slope leveling).
    pub pitch_override_target: Option<f32>,
    /// Fast-drop downward acceleration (m/s²) already integrated by the hover physics;
    /// reported for VFX/HUD, not applied again here.
    pub fast_drop_extra_gravity: f32,
    /// Forward airspeed (m/s) added this frame by the stall dive conversion.
    pub stall_recovery_speed_gain: f32,
    pub readiness: PreTouchdownReadiness,
    pub alignment_quality: f32,
    pub just_locked_perfect_align: bool,
    pub just_recovered_from_stall: bool,
    pub show_align_halo: bool,
}

impl Default for FlightAssistOutcome {
    fn default() -> Self {
        Self {
            pitch_override_target: None,
            fast_drop_extra_gravity: 0.0,
            stall_recovery_speed_gain: 0.0,
            readiness: PreTouchdownReadiness::AirborneHigh,
            alignment_quality: 0.0,
            just_locked_perfect_align: false,
            just_recovered_from_stall: false,
            show_align_halo: false,
        }
    }
}

#[inline]
fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

/// Wraps an angle into `[-PI, PI]` (same as `landing.rs`).
#[inline]
fn wrap_angle(a: f32) -> f32 {
    // Leave in-range angles bit-exact (avoids `+PI - PI` rounding drift).
    if (-PI..=PI).contains(&a) {
        return a;
    }
    let w = (a + PI).rem_euclid(TAU) - PI;
    if w.is_finite() { w } else { 0.0 }
}

#[inline]
fn move_towards(current: f32, target: f32, max_delta: f32) -> f32 {
    let delta = target - current;
    if delta.abs() <= max_delta {
        target
    } else {
        current + delta.signum() * max_delta
    }
}

fn sanitize_normal(n: Vec3) -> Vec3 {
    if n.is_finite() {
        n.try_normalize().unwrap_or(Vec3::Y)
    } else {
        Vec3::Y
    }
}

/// Slope pitch / roll a perfectly aligned machine would have (same math as
/// `evaluate_landing`).
pub fn surface_pitch_roll(surface_normal: Vec3) -> (f32, f32) {
    let n = sanitize_normal(surface_normal);
    (n.z.atan2(n.y), (-n.x).atan2(n.y))
}

/// Continuous `[0, 1]` alignment score: `1.0` inside the Perfect cone's centre,
/// `0.0` at or beyond the Nose-Bonk cone. Uses `evaluate_landing`'s error terms.
pub fn alignment_quality(pitch: f32, roll: f32, surface_normal: Vec3) -> f32 {
    let pitch = wrap_angle(finite_or(pitch, 0.0));
    let roll = wrap_angle(finite_or(roll, 0.0));
    let normal = sanitize_normal(surface_normal);
    let (surface_pitch, surface_roll) = surface_pitch_roll(normal);
    let pitch_err = wrap_angle(pitch - surface_pitch);
    let roll_err = wrap_angle(roll - surface_roll);
    let machine_up = (Quat::from_rotation_x(pitch) * Quat::from_rotation_z(roll)) * Vec3::Y;
    let misalign = finite_or(machine_up.dot(normal).clamp(-1.0, 1.0).acos(), PI);
    // Nose-down error is measured against its tighter bonk limit, rescaled to the
    // misalignment limit so all terms share one scale.
    let nose_down = (-pitch_err).max(0.0) / -NOSE_BONK_PITCH_RAD * NOSE_BONK_MISALIGN_RAD;
    let worst = pitch_err
        .abs()
        .max(roll_err.abs())
        .max(misalign)
        .max(nose_down);
    finite_or(1.0 - worst / NOSE_BONK_MISALIGN_RAD, 0.0).clamp(0.0, 1.0)
}

/// Classifies the current attitude with the exact cones of `evaluate_landing`
/// (impact speed and airtime are fixed so only alignment decides the grade).
pub fn classify_alignment(pitch: f32, roll: f32, surface_normal: Vec3) -> PreTouchdownReadiness {
    match evaluate_landing(pitch, roll, surface_normal, 0.0, PERFECT_MIN_AIRTIME) {
        LandingGrade::Perfect => PreTouchdownReadiness::PerfectAligned,
        LandingGrade::NoseBonk => PreTouchdownReadiness::DangerNoseBonk,
        LandingGrade::Clean | LandingGrade::Hard => PreTouchdownReadiness::Adjusting,
    }
}

/// Ballistic time (s) until `altitude_agl` reaches zero under constant downward
/// acceleration `gravity`, starting with `vertical_velocity` (+ = up).
///
/// Returns `0.0` when already grounded, `f32::INFINITY` for invalid input or when the
/// trajectory never comes back down (no gravity and not descending).
pub fn estimate_time_to_ground(altitude_agl: f32, vertical_velocity: f32, gravity: f32) -> f32 {
    if !(altitude_agl.is_finite() && vertical_velocity.is_finite() && gravity.is_finite()) {
        return f32::INFINITY;
    }
    if altitude_agl <= 0.0 {
        return 0.0;
    }
    let g = gravity.max(0.0);
    if g <= 1e-6 {
        return if vertical_velocity < -1e-6 {
            altitude_agl / -vertical_velocity
        } else {
            f32::INFINITY
        };
    }
    // h + v t - g t² / 2 = 0  →  t = (v + sqrt(v² + 2 g h)) / g
    let disc = vertical_velocity * vertical_velocity + 2.0 * g * altitude_agl;
    let t = (vertical_velocity + disc.sqrt()) / g;
    if t.is_finite() {
        t.max(0.0)
    } else {
        f32::INFINITY
    }
}

fn sanitize_kinematics(kin: &mut HoverKinematics) {
    kin.pitch = wrap_angle(finite_or(kin.pitch, 0.0));
    kin.roll = wrap_angle(finite_or(kin.roll, 0.0));
    kin.forward_speed = finite_or(kin.forward_speed, 0.0).max(0.0);
    kin.vertical_velocity = finite_or(kin.vertical_velocity, 0.0);
    if !kin.position.is_finite() {
        kin.position = Vec3::new(
            finite_or(kin.position.x, 0.0),
            finite_or(kin.position.y, 0.0),
            finite_or(kin.position.z, 0.0),
        );
    }
}

/// Advances all flight assists by one frame. See the module docs for behaviour.
#[allow(clippy::too_many_arguments)]
pub fn step_flight_assist(
    kin: &mut HoverKinematics,
    flight: &mut FlightState,
    assist: &mut FlightAssistState,
    input: RiderInput,
    spec: &MachineSpec,
    ground_y: f32,
    surface_normal: Vec3,
    dt: f32,
) -> FlightAssistOutcome {
    let dt = finite_or(dt, 0.0).clamp(0.0, MAX_ASSIST_DT);
    sanitize_kinematics(kin);
    let normal = sanitize_normal(surface_normal);
    let gravity = finite_or(spec.gravity, 0.0).max(0.0);
    let mut outcome = FlightAssistOutcome::default();
    assist.just_recovered_from_stall = false;

    if kin.grounded {
        assist.reset();
        assist.time_to_ground_secs = 0.0;
        return outcome;
    }

    // --- Stall nose-drop & dive recovery -------------------------------------------
    let stall_speed = finite_or(derive_flight_tuning(spec, 0.0).stall_speed, 0.0).max(0.0);
    let stalled_now = flight.status == FlightStatus::Stalled;
    if stalled_now && !assist.was_stalled {
        // Start the drop from the current attitude so there is no visible snap.
        assist.stall_nose_drop_rad = -kin.pitch;
    }
    if stalled_now {
        assist.was_stalled = true;
    }
    let energy = finite_or(flight.glide_energy, 0.0);
    let recovered = assist.was_stalled
        && energy > STALL_THRESHOLD
        && kin.forward_speed >= stall_speed
        && stall_speed > 0.0;
    if recovered {
        assist.was_stalled = false;
        assist.stall_nose_drop_rad = 0.0;
        assist.just_recovered_from_stall = true;
        outcome.just_recovered_from_stall = true;
        flight.status = if energy <= LOW_LIFT_THRESHOLD {
            FlightStatus::LowLift
        } else {
            FlightStatus::Gliding
        };
        flight.stall_warning_active = flight.status == FlightStatus::LowLift;
    } else if assist.was_stalled {
        let target_drop = -STALL_NOSE_DROP_TARGET_RAD;
        let drop = finite_or(assist.stall_nose_drop_rad, 0.0);
        assist.stall_nose_drop_rad =
            drop + (target_drop - drop) * (dt * STALL_NOSE_DROP_RATE).min(1.0);
        let commanded_pitch = -assist.stall_nose_drop_rad;
        // Pitch-up input cannot hold the nose up, but a steeper dive is allowed.
        kin.pitch = kin.pitch.min(commanded_pitch);
        outcome.pitch_override_target = Some(commanded_pitch);

        let descent = (-kin.vertical_velocity).max(0.0);
        let max_gain = gravity * STALL_RECOVERY_MAX_ACCEL_RATIO * dt;
        let max_speed = finite_or(spec.max_speed, 0.0).max(0.0) * 1.15;
        let room = (max_speed - kin.forward_speed).max(0.0);
        let gain = (descent * STALL_DIVE_CONVERSION_PER_SEC * dt)
            .min(max_gain)
            .min(room);
        kin.forward_speed += gain;
        kin.vertical_velocity = (kin.vertical_velocity + gain * STALL_DIVE_SINK_PAYBACK).min(0.0);
        outcome.stall_recovery_speed_gain = gain;
    }

    // --- Fast-drop auto-leveling onto the slope ------------------------------------
    assist.auto_level_active = input.action_held;
    if input.action_held {
        let (surface_pitch, surface_roll) = surface_pitch_roll(normal);
        kin.pitch = move_towards(kin.pitch, surface_pitch, AUTO_LEVEL_PITCH_RATE * dt);
        kin.roll = move_towards(kin.roll, surface_roll, AUTO_LEVEL_ROLL_RATE * dt);
        outcome.pitch_override_target = Some(surface_pitch);
        outcome.fast_drop_extra_gravity = gravity * FAST_DROP_GRAVITY_RATIO;
    }

    // --- Pre-touchdown alignment predictor -----------------------------------------
    let hover_floor = finite_or(ground_y, f32::NEG_INFINITY) + spec.hover_height.max(0.0);
    let agl = if hover_floor.is_finite() {
        (kin.position.y - hover_floor).max(0.0)
    } else {
        f32::INFINITY
    };
    let effective_gravity = gravity + outcome.fast_drop_extra_gravity;
    assist.altitude_agl_m = agl;
    assist.time_to_ground_secs =
        estimate_time_to_ground(agl, kin.vertical_velocity, effective_gravity);

    if kin.vertical_velocity > DESCENT_REARM_CLIMB_SPEED {
        assist.align_lock_triggered = false;
    }

    // The low end of every takeoff is also close to the floor. Wait for
    // descent before giving the rider a landing grade or an alignment cue.
    let in_window = kin.vertical_velocity <= 0.0
        && (assist.time_to_ground_secs <= PREDICT_TIME_WINDOW_SECS
            || agl <= PREDICT_ALTITUDE_WINDOW_M);
    if in_window {
        let readiness = classify_alignment(kin.pitch, kin.roll, normal);
        let quality = match readiness {
            PreTouchdownReadiness::DangerNoseBonk => 0.0,
            _ => alignment_quality(kin.pitch, kin.roll, normal),
        };
        assist.readiness = readiness;
        assist.alignment_quality = quality;
        if readiness == PreTouchdownReadiness::PerfectAligned && !assist.align_lock_triggered {
            assist.align_lock_triggered = true;
            outcome.just_locked_perfect_align = true;
        }
    } else {
        assist.readiness = PreTouchdownReadiness::AirborneHigh;
        assist.alignment_quality = 0.0;
    }

    outcome.readiness = assist.readiness;
    outcome.alignment_quality = assist.alignment_quality;
    outcome.show_align_halo = matches!(
        assist.readiness,
        PreTouchdownReadiness::PerfectAligned | PreTouchdownReadiness::DangerNoseBonk
    );
    outcome
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;
    use crate::mechanics::flight::step_finite_flight;

    const DT: f32 = 1.0 / 60.0;
    const DEG: f32 = PI / 180.0;

    fn machine(id: &str) -> MachineSpec {
        GameData::load_embedded().machine_by_id(id).unwrap().clone()
    }

    fn airborne_at(spec: &MachineSpec, agl: f32, vv: f32) -> HoverKinematics {
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height + agl, 0.0), 0.0);
        kin.grounded = false;
        kin.forward_speed = spec.cruise_speed;
        kin.vertical_velocity = vv;
        kin
    }

    fn gliding() -> FlightState {
        FlightState {
            status: FlightStatus::Gliding,
            ..Default::default()
        }
    }

    fn tilted_normal(pitch: f32, roll: f32) -> Vec3 {
        (Quat::from_rotation_x(pitch) * Quat::from_rotation_z(roll)) * Vec3::Y
    }

    fn input(pitch: f32, action_held: bool) -> RiderInput {
        RiderInput {
            pitch,
            action_held,
            ..Default::default()
        }
    }

    #[test]
    fn time_to_ground_grounded_is_zero() {
        assert_eq!(estimate_time_to_ground(0.0, -5.0, 20.0), 0.0);
        assert_eq!(estimate_time_to_ground(-1.0, 5.0, 20.0), 0.0);
    }

    #[test]
    fn time_to_ground_matches_kinematics() {
        // Free fall from 19.6 m at g = 9.8 → 2 s.
        assert!((estimate_time_to_ground(19.6, 0.0, 9.8) - 2.0).abs() < 1e-4);
        // Thrown up at 10 m/s from 15 m, g = 10 → 3 s.
        assert!((estimate_time_to_ground(15.0, 10.0, 10.0) - 3.0).abs() < 1e-4);
        // Descending at 10 m/s from 15 m, g = 10 → 1 s.
        assert!((estimate_time_to_ground(15.0, -10.0, 10.0) - 1.0).abs() < 1e-4);
    }

    #[test]
    fn time_to_ground_invalid_or_never_returns_infinity() {
        assert_eq!(estimate_time_to_ground(f32::NAN, 0.0, 9.8), f32::INFINITY);
        assert_eq!(
            estimate_time_to_ground(10.0, f32::INFINITY, 9.8),
            f32::INFINITY
        );
        assert_eq!(estimate_time_to_ground(10.0, 3.0, 0.0), f32::INFINITY);
        assert!((estimate_time_to_ground(10.0, -5.0, 0.0) - 2.0).abs() < 1e-5);
    }

    #[test]
    fn stall_drops_nose_even_while_holding_pitch_up() {
        let spec = machine("comet_star");
        let tuning = derive_flight_tuning(&spec, 0.0);
        let mut kin = airborne_at(&spec, 200.0, -2.0);
        kin.pitch = 0.42;
        let mut flight = FlightState {
            glide_energy: 0.0,
            status: FlightStatus::Stalled,
            ..Default::default()
        };
        let mut assist = FlightAssistState::default();
        let mut prev = kin.pitch;
        for _ in 0..90 {
            let pull_up = input(1.0, false);
            let r = step_finite_flight(&kin, pull_up, &spec, &tuning, &mut flight, DT);
            kin.step_with_flight(
                pull_up,
                &spec,
                0.0,
                DT,
                Some((r.net_vertical_accel, r.airspeed_drag)),
            );
            let out = step_flight_assist(
                &mut kin,
                &mut flight,
                &mut assist,
                pull_up,
                &spec,
                0.0,
                Vec3::Y,
                DT,
            );
            assert!(out.pitch_override_target.is_some());
            assert!(
                kin.pitch <= prev + 1e-5,
                "nose rose: {} > {prev}",
                kin.pitch
            );
            prev = kin.pitch;
        }
        assert_eq!(flight.status, FlightStatus::Stalled);
        assert!(kin.pitch < -0.3, "pitch {}", kin.pitch);
        assert!(kin.pitch >= STALL_NOSE_DROP_TARGET_RAD - 1e-4);
    }

    #[test]
    fn stall_dive_converts_descent_into_airspeed() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 200.0, -20.0);
        kin.forward_speed = 5.0;
        let mut flight = FlightState {
            glide_energy: 0.0,
            status: FlightStatus::Stalled,
            ..Default::default()
        };
        let mut assist = FlightAssistState::default();
        let out = step_flight_assist(
            &mut kin,
            &mut flight,
            &mut assist,
            input(0.0, false),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        assert!(out.stall_recovery_speed_gain > 0.0);
        assert!((kin.forward_speed - (5.0 + out.stall_recovery_speed_gain)).abs() < 1e-5);
        assert!(
            out.stall_recovery_speed_gain <= spec.gravity * STALL_RECOVERY_MAX_ACCEL_RATIO * DT
        );
        assert!(kin.vertical_velocity > -20.0 && kin.vertical_velocity < 0.0);
        assert!(!out.just_recovered_from_stall);
    }

    #[test]
    fn stall_recovery_fires_once_when_energy_and_speed_restored() {
        let spec = machine("zephyr_wing");
        let stall_speed = derive_flight_tuning(&spec, 0.0).stall_speed;
        let mut kin = airborne_at(&spec, 200.0, -3.0);
        kin.forward_speed = stall_speed * 0.3;
        let mut flight = FlightState {
            glide_energy: 0.0,
            status: FlightStatus::Stalled,
            ..Default::default()
        };
        let mut assist = FlightAssistState::default();
        let mut step = |kin: &mut HoverKinematics, flight: &mut FlightState| {
            step_flight_assist(
                kin,
                flight,
                &mut assist,
                input(0.0, false),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            )
        };
        assert!(!step(&mut kin, &mut flight).just_recovered_from_stall);
        // Speed alone is not enough without energy.
        kin.forward_speed = stall_speed * 1.2;
        assert!(!step(&mut kin, &mut flight).just_recovered_from_stall);
        // Catching a sky ring restores energy → recovery edge.
        flight.refill_energy(crate::mechanics::flight::SKY_RING_ENERGY_REFILL);
        let out = step(&mut kin, &mut flight);
        assert!(out.just_recovered_from_stall);
        assert_eq!(flight.status, FlightStatus::Gliding);
        assert!(out.pitch_override_target.is_none());
        assert!(!step(&mut kin, &mut flight).just_recovered_from_stall);
    }

    #[test]
    fn stall_dive_with_energy_regains_flight() {
        let spec = machine("comet_star");
        let stall_speed = derive_flight_tuning(&spec, 0.0).stall_speed;
        let mut kin = airborne_at(&spec, 500.0, -30.0);
        kin.forward_speed = stall_speed * 0.45;
        let mut flight = FlightState {
            glide_energy: 0.6,
            status: FlightStatus::Stalled,
            ..Default::default()
        };
        let mut assist = FlightAssistState::default();
        let mut recovered_frames = 0;
        for _ in 0..600 {
            let out = step_flight_assist(
                &mut kin,
                &mut flight,
                &mut assist,
                input(0.0, false),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            );
            if out.just_recovered_from_stall {
                recovered_frames += 1;
            }
            if flight.status == FlightStatus::Stalled {
                kin.vertical_velocity = -30.0;
            }
        }
        assert_eq!(recovered_frames, 1);
        assert!(kin.forward_speed >= stall_speed);
        assert_ne!(flight.status, FlightStatus::Stalled);
    }

    #[test]
    fn fast_drop_auto_levels_onto_flat_ground() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 40.0, -5.0);
        kin.pitch = 0.4;
        kin.roll = -0.35;
        let mut flight = gliding();
        let mut assist = FlightAssistState::default();
        let out = step_flight_assist(
            &mut kin,
            &mut flight,
            &mut assist,
            input(0.0, true),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        assert!(assist.auto_level_active);
        assert_eq!(out.pitch_override_target, Some(0.0));
        assert!((out.fast_drop_extra_gravity - spec.gravity * 0.75).abs() < 1e-5);
        // Linear rate limits of 4.5 rad/s pitch / 5.0 rad/s roll.
        assert!((kin.pitch - (0.4 - AUTO_LEVEL_PITCH_RATE * DT)).abs() < 1e-5);
        assert!((kin.roll - (-0.35 + AUTO_LEVEL_ROLL_RATE * DT)).abs() < 1e-5);
        for _ in 0..10 {
            step_flight_assist(
                &mut kin,
                &mut flight,
                &mut assist,
                input(0.0, true),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            );
        }
        assert_eq!((kin.pitch, kin.roll), (0.0, 0.0));
        assert_eq!(
            evaluate_landing(kin.pitch, kin.roll, Vec3::Y, 10.0, 1.0),
            LandingGrade::Perfect
        );
    }

    #[test]
    fn fast_drop_auto_levels_onto_18_degree_hill() {
        let spec = machine("sky_chariot");
        for (slope_pitch, slope_roll) in [(18.0 * DEG, 0.0), (-18.0 * DEG, 0.0), (0.0, 18.0 * DEG)]
        {
            let n = tilted_normal(slope_pitch, slope_roll);
            let mut kin = airborne_at(&spec, 30.0, -6.0);
            kin.pitch = -0.3;
            kin.roll = 0.25;
            assert_ne!(
                evaluate_landing(kin.pitch, kin.roll, n, 10.0, 1.0),
                LandingGrade::Perfect
            );
            let mut flight = gliding();
            let mut assist = FlightAssistState::default();
            for _ in 0..20 {
                step_flight_assist(
                    &mut kin,
                    &mut flight,
                    &mut assist,
                    input(-1.0, true),
                    &spec,
                    0.0,
                    n,
                    DT,
                );
            }
            assert!((kin.pitch - slope_pitch).abs() < 1e-4, "{}", kin.pitch);
            assert!((kin.roll - slope_roll).abs() < 1e-4, "{}", kin.roll);
            assert_eq!(
                evaluate_landing(kin.pitch, kin.roll, n, 10.0, 1.0),
                LandingGrade::Perfect
            );
        }
    }

    #[test]
    fn fast_drop_leveling_is_smooth_not_instant() {
        assert_eq!(AUTO_LEVEL_RATE, AUTO_LEVEL_PITCH_RATE);
        assert!((AUTO_LEVEL_PITCH_RATE - 4.5).abs() < 1e-6);
        assert!((AUTO_LEVEL_ROLL_RATE - 5.0).abs() < 1e-6);
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 40.0, -5.0);
        kin.pitch = 0.45;
        kin.roll = 0.5;
        let mut flight = gliding();
        let mut assist = FlightAssistState::default();
        let mut frames_to_level = None;
        for frame in 1..=30 {
            let (pitch_before, roll_before) = (kin.pitch, kin.roll);
            step_flight_assist(
                &mut kin,
                &mut flight,
                &mut assist,
                input(0.0, true),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            );
            // Never more than one rate step per frame: visible, not a snap.
            assert!(pitch_before - kin.pitch <= AUTO_LEVEL_PITCH_RATE * DT + 1e-5);
            assert!(roll_before - kin.roll <= AUTO_LEVEL_ROLL_RATE * DT + 1e-5);
            if kin.pitch == 0.0 && kin.roll == 0.0 {
                frames_to_level = Some(frame);
                break;
            }
        }
        // ~100 ms (6 frames @ 60 Hz) for a 0.45 rad / 0.5 rad tilt.
        let frames = frames_to_level.expect("never leveled");
        assert!((5..=7).contains(&frames), "leveled in {frames} frames");
    }

    #[test]
    fn stall_target_and_dive_recovery_are_tuned() {
        assert!((STALL_NOSE_DROP_TARGET_RAD - (-0.38)).abs() < 1e-6);
        assert!((STALL_DIVE_CONVERSION_PER_SEC - 0.56).abs() < 1e-6);
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 200.0, -20.0);
        kin.forward_speed = 5.0;
        let mut flight = FlightState {
            glide_energy: 0.0,
            status: FlightStatus::Stalled,
            ..Default::default()
        };
        let mut assist = FlightAssistState::default();
        for _ in 0..240 {
            step_flight_assist(
                &mut kin,
                &mut flight,
                &mut assist,
                input(1.0, false),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            );
        }
        // Nose settles at the crisper -0.38 rad target.
        assert!(
            (kin.pitch - STALL_NOSE_DROP_TARGET_RAD).abs() < 1e-3,
            "{}",
            kin.pitch
        );
        // A single stall-dive step converts 0.56/s of descent (below the accel cap).
        let mut kin = airborne_at(&spec, 200.0, -10.0);
        kin.forward_speed = 5.0;
        let mut assist = FlightAssistState::default();
        let out = step_flight_assist(
            &mut kin,
            &mut flight,
            &mut assist,
            input(0.0, false),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        let expected = (10.0 * STALL_DIVE_CONVERSION_PER_SEC * DT)
            .min(spec.gravity * STALL_RECOVERY_MAX_ACCEL_RATIO * DT);
        assert!((out.stall_recovery_speed_gain - expected).abs() < 1e-5);
        assert!(
            expected > 10.0 * 0.45 * DT,
            "punchier than the old 0.45 conversion"
        );
    }

    #[test]
    fn no_action_means_no_auto_level() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 40.0, -5.0);
        kin.pitch = 0.3;
        let out = step_flight_assist(
            &mut kin,
            &mut gliding(),
            &mut FlightAssistState::default(),
            input(0.0, false),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        assert_eq!(kin.pitch, 0.3);
        assert_eq!(out.pitch_override_target, None);
        assert_eq!(out.fast_drop_extra_gravity, 0.0);
    }

    #[test]
    fn predictor_is_quiet_high_above_ground() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 120.0, 2.0);
        let mut assist = FlightAssistState::default();
        let out = step_flight_assist(
            &mut kin,
            &mut gliding(),
            &mut assist,
            input(0.0, false),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        assert_eq!(out.readiness, PreTouchdownReadiness::AirborneHigh);
        assert!(!out.show_align_halo && !out.just_locked_perfect_align);
        assert!((assist.altitude_agl_m - 120.0).abs() < 1e-3);
        assert!(assist.time_to_ground_secs > PREDICT_TIME_WINDOW_SECS);
    }

    #[test]
    fn predictor_opens_on_fast_descent_by_time() {
        let spec = machine("comet_star");
        // 30 m up but falling fast: time window opens before the altitude window.
        let mut kin = airborne_at(&spec, 30.0, -30.0);
        let out = step_flight_assist(
            &mut kin,
            &mut gliding(),
            &mut FlightAssistState::default(),
            input(0.0, false),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        assert_eq!(out.readiness, PreTouchdownReadiness::PerfectAligned);
    }

    #[test]
    fn predictor_classifies_perfect_adjusting_and_bonk() {
        let spec = machine("comet_star");
        let cases = [
            (0.05, -0.08, PreTouchdownReadiness::PerfectAligned),
            (0.28, 0.0, PreTouchdownReadiness::Adjusting),
            (-0.5, 0.0, PreTouchdownReadiness::DangerNoseBonk),
            (0.0, 0.7, PreTouchdownReadiness::DangerNoseBonk),
        ];
        for (pitch, roll, expected) in cases {
            let mut kin = airborne_at(&spec, 6.0, -8.0);
            kin.pitch = pitch;
            kin.roll = roll;
            let out = step_flight_assist(
                &mut kin,
                &mut gliding(),
                &mut FlightAssistState::default(),
                input(0.0, false),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            );
            assert_eq!(out.readiness, expected, "pitch {pitch} roll {roll}");
            assert_eq!(
                out.show_align_halo,
                expected != PreTouchdownReadiness::Adjusting
            );
            match expected {
                PreTouchdownReadiness::PerfectAligned => assert!(out.alignment_quality > 0.6),
                PreTouchdownReadiness::DangerNoseBonk => assert_eq!(out.alignment_quality, 0.0),
                _ => assert!(out.alignment_quality > 0.0 && out.alignment_quality < 0.6),
            }
        }
    }

    #[test]
    fn predictor_matches_evaluate_landing_on_slopes() {
        let normals = [
            Vec3::Y,
            tilted_normal(18.0 * DEG, 0.0),
            tilted_normal(-18.0 * DEG, 0.0),
            tilted_normal(0.0, 18.0 * DEG),
            tilted_normal(0.3, -0.2),
        ];
        for n in normals {
            for pi in -12..=12 {
                for ri in -8..=8 {
                    let (pitch, roll) = (pi as f32 * 0.06, ri as f32 * 0.07);
                    let expected = match evaluate_landing(pitch, roll, n, 10.0, 1.0) {
                        LandingGrade::Perfect => PreTouchdownReadiness::PerfectAligned,
                        LandingGrade::NoseBonk => PreTouchdownReadiness::DangerNoseBonk,
                        _ => PreTouchdownReadiness::Adjusting,
                    };
                    assert_eq!(classify_alignment(pitch, roll, n), expected);
                    let q = alignment_quality(pitch, roll, n);
                    assert!((0.0..=1.0).contains(&q));
                    if expected == PreTouchdownReadiness::PerfectAligned {
                        assert!(q > 0.3, "q {q}");
                    }
                }
            }
        }
        // Parallel to an 18° hill is perfect even though absolute pitch is not level.
        let hill = tilted_normal(18.0 * DEG, 0.0);
        assert_eq!(
            classify_alignment(18.0 * DEG, 0.0, hill),
            PreTouchdownReadiness::PerfectAligned
        );
        assert!((alignment_quality(18.0 * DEG, 0.0, hill) - 1.0).abs() < 1e-3);
        assert_ne!(
            classify_alignment(0.0, 0.0, hill),
            PreTouchdownReadiness::PerfectAligned
        );
    }

    #[test]
    fn perfect_align_lock_edge_triggers_once_per_descent() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 10.0, -4.0);
        let mut flight = gliding();
        let mut assist = FlightAssistState::default();
        let mut run = |kin: &mut HoverKinematics, assist: &mut FlightAssistState| {
            step_flight_assist(
                kin,
                &mut flight,
                assist,
                input(0.0, false),
                &spec,
                0.0,
                Vec3::Y,
                DT,
            )
        };
        assert!(run(&mut kin, &mut assist).just_locked_perfect_align);
        assert!(!run(&mut kin, &mut assist).just_locked_perfect_align);
        // Wobble into danger and back: still the same descent, no re-fire.
        kin.pitch = -0.6;
        assert_eq!(
            run(&mut kin, &mut assist).readiness,
            PreTouchdownReadiness::DangerNoseBonk
        );
        kin.pitch = 0.0;
        let out = run(&mut kin, &mut assist);
        assert_eq!(out.readiness, PreTouchdownReadiness::PerfectAligned);
        assert!(!out.just_locked_perfect_align);
        // Touch down → re-armed for the next descent.
        kin.grounded = true;
        run(&mut kin, &mut assist);
        assert!(!assist.align_lock_triggered);
        kin.grounded = false;
        assert!(run(&mut kin, &mut assist).just_locked_perfect_align);
        // Climbing (new jump) also re-arms.
        kin.vertical_velocity = 12.0;
        run(&mut kin, &mut assist);
        kin.vertical_velocity = -4.0;
        assert!(run(&mut kin, &mut assist).just_locked_perfect_align);
    }

    #[test]
    fn grounded_resets_assist_state() {
        let spec = machine("comet_star");
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);
        let mut assist = FlightAssistState {
            was_stalled: true,
            align_lock_triggered: true,
            auto_level_active: true,
            readiness: PreTouchdownReadiness::DangerNoseBonk,
            stall_nose_drop_rad: 0.3,
            ..Default::default()
        };
        let out = step_flight_assist(
            &mut kin,
            &mut FlightState::default(),
            &mut assist,
            input(1.0, true),
            &spec,
            0.0,
            Vec3::Y,
            DT,
        );
        assert_eq!(out, FlightAssistOutcome::default());
        assert!(!assist.was_stalled && !assist.align_lock_triggered && !assist.auto_level_active);
        assert_eq!(assist.readiness, PreTouchdownReadiness::AirborneHigh);
        assert_eq!(assist.time_to_ground_secs, 0.0);
    }

    #[test]
    fn reset_clears_everything() {
        let mut assist = FlightAssistState {
            stall_nose_drop_rad: 0.2,
            auto_level_active: true,
            alignment_quality: 0.7,
            readiness: PreTouchdownReadiness::PerfectAligned,
            time_to_ground_secs: 1.0,
            altitude_agl_m: 3.0,
            was_stalled: true,
            just_recovered_from_stall: true,
            align_lock_triggered: true,
        };
        assist.reset();
        assert_eq!(assist.readiness, PreTouchdownReadiness::AirborneHigh);
        assert!(!assist.was_stalled && !assist.align_lock_triggered);
        assert_eq!(assist.alignment_quality, 0.0);
    }

    #[test]
    fn dt_is_clamped() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 40.0, -5.0);
        kin.pitch = 1.0;
        step_flight_assist(
            &mut kin,
            &mut gliding(),
            &mut FlightAssistState::default(),
            input(0.0, true),
            &spec,
            0.0,
            Vec3::Y,
            10.0,
        );
        assert!((kin.pitch - (1.0 - AUTO_LEVEL_PITCH_RATE * MAX_ASSIST_DT)).abs() < 1e-5);
        let before = kin.pitch;
        step_flight_assist(
            &mut kin,
            &mut gliding(),
            &mut FlightAssistState::default(),
            input(0.0, true),
            &spec,
            0.0,
            Vec3::Y,
            -1.0,
        );
        assert_eq!(kin.pitch, before);
    }

    #[test]
    fn nan_inputs_are_sanitized() {
        let spec = machine("comet_star");
        let mut kin = airborne_at(&spec, 8.0, -4.0);
        kin.pitch = f32::NAN;
        kin.roll = f32::INFINITY;
        kin.forward_speed = f32::NAN;
        kin.vertical_velocity = f32::NEG_INFINITY;
        let mut flight = FlightState {
            glide_energy: f32::NAN,
            status: FlightStatus::Stalled,
            ..Default::default()
        };
        let mut assist = FlightAssistState::default();
        for (ground, normal, dt) in [
            (f32::NAN, Vec3::NAN, f32::NAN),
            (0.0, Vec3::ZERO, f32::INFINITY),
            (f32::INFINITY, Vec3::new(f32::NAN, 1.0, 0.0), DT),
        ] {
            let out = step_flight_assist(
                &mut kin,
                &mut flight,
                &mut assist,
                input(f32::NAN, true),
                &spec,
                ground,
                normal,
                dt,
            );
            assert!(kin.pitch.is_finite() && kin.roll.is_finite());
            assert!(kin.forward_speed.is_finite() && kin.vertical_velocity.is_finite());
            assert!(kin.position.is_finite());
            assert!(out.alignment_quality.is_finite());
            assert!(out.stall_recovery_speed_gain.is_finite());
            assert!(out.fast_drop_extra_gravity.is_finite());
            assert!(out.pitch_override_target.is_none_or(f32::is_finite));
            assert!(!assist.time_to_ground_secs.is_nan());
            assert!(assist.stall_nose_drop_rad.is_finite());
        }
    }
}
