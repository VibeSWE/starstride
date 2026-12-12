//! Air Ride-style planar drift physics: a 2D XZ velocity that can slip away from the nose.
//!
//! `HoverKinematics` keeps the authoritative *speed* (`forward_speed`), heading (`yaw`), charge and
//! vertical motion. This module adds a planar velocity vector (`DriftPhysicsState::velocity_xz`)
//! whose direction can lag behind the nose, producing a slip angle while carving.
//!
//! # Integration contract (no double-stepping)
//!
//! Call [`step_air_ride_drift`] **once per tick, immediately after**
//! `HoverKinematics::step_with_flight` (or `step`) with the same `input`, `spec` and `dt`.
//! `step_with_flight` moves XZ by `forward_xz() * forward_speed * dt`; this function removes that
//! displacement to recover the previous XZ position (`prev_xz`), then sets
//! `position.xz = prev_xz + velocity_xz * dt`. The vertical axis is never touched, so glide and
//! hover physics stay intact. If you already know `prev_xz`, use [`step_air_ride_drift_from`].
//!
//! Every path sanitizes NaN/Inf and clamps `dt` to `[0.0, 0.05]`. No OS APIs: WASM-safe.

use bevy::prelude::*;

use crate::config::MachineSpec;
use crate::physics::{HoverKinematics, RiderInput};

/// Maximum simulation step, matching `HoverKinematics::step_with_flight`.
pub const MAX_DT: f32 = 0.05;
/// `|steer|` above which a held action counts as an active drift carve.
pub const CARVE_STEER_THRESHOLD: f32 = 0.25;
/// Minimum charge for a release to fire a boost (matches `physics.rs`).
pub const MIN_RELEASE_CHARGE: f32 = 0.12;
/// Charge decay per second applied by `step_with_flight` while the button is up.
pub const CHARGE_DECAY_PER_SEC: f32 = 2.4;
/// Minimum rate at which airborne velocity re-aligns with the nose (1/s).
pub const AIR_TRACK_RATE: f32 = 3.5;
/// Seconds of extra grip after a boost snap so the exit line stays razor sharp.
pub const BOOST_SNAP_WINDOW: f32 = 0.2;
/// Fraction of shed lateral slide speed converted into forward speed on a boost snap.
pub const SLINGSHOT_FACTOR: f32 = 0.35;
/// Charge at which a held drift becomes a full overcharge (tier 3).
pub const OVERCHARGE_THRESHOLD: f32 = 0.98;
/// Floor for `countersteer_bite`: countersteering must always add grip, never remove it.
pub const MIN_COUNTERSTEER_BITE: f32 = 1.15;
/// Default duration of a head-on wall rebound kick (s).
pub const WALL_REBOUND_WINDOW: f32 = 0.18;
/// Exponential damping (1/s) of the backward rebound velocity while it is preserved.
const REBOUND_DAMPING: f32 = 4.0;

/// Per-machine tire-less "grip" personality used by the drift model.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DriftProfile {
    /// Exponential lateral grip (1/s) while cruising (action up).
    pub grip_cruise: f32,
    /// Exponential lateral grip (1/s) while holding action (drifting).
    pub grip_drift: f32,
    /// Constant lateral friction (m/s²) that scrubs slide speed.
    pub slide_drag: f32,
    /// Charge-gain multiplier while carving a drift (`1.28` = +28%).
    pub drift_charge_bonus: f32,
    /// Fraction of lateral slide removed on a boost release (`1.0` = perfect snap).
    pub boost_snap_align: f32,
    /// Maximum slip angle between velocity and nose (radians).
    pub max_slip_rad: f32,
    /// Grip multiplier applied while countersteering against the slide.
    /// Always `>= MIN_COUNTERSTEER_BITE` so countersteering catches the slide.
    pub countersteer_bite: f32,
}

impl Default for DriftProfile {
    fn default() -> Self {
        drift_profile_for_archetype("balanced", 1.0)
    }
}

impl DriftProfile {
    fn sanitized(self) -> Self {
        let fin = |v: f32, fallback: f32| if v.is_finite() { v } else { fallback };
        Self {
            grip_cruise: fin(self.grip_cruise, 10.0).clamp(0.1, 60.0),
            grip_drift: fin(self.grip_drift, 6.0).clamp(0.1, 60.0),
            slide_drag: fin(self.slide_drag, 2.0).clamp(0.0, 40.0),
            drift_charge_bonus: fin(self.drift_charge_bonus, 1.0).clamp(1.0, 3.0),
            boost_snap_align: fin(self.boost_snap_align, 0.9).clamp(0.0, 1.0),
            max_slip_rad: fin(self.max_slip_rad, 0.6).clamp(0.05, 1.3),
            countersteer_bite: fin(self.countersteer_bite, MIN_COUNTERSTEER_BITE)
                .clamp(MIN_COUNTERSTEER_BITE, 4.0),
        }
    }
}

/// Returns the drift personality for a machine archetype, scaled by `weight`
/// (heavier machines lose lateral grip and wash out wider).
pub fn drift_profile_for_archetype(archetype: &str, weight: f32) -> DriftProfile {
    // (grip_cruise, grip_drift, slide_drag, charge_bonus, snap_align, max_slip, bite)
    let (gc, gd, drag, bonus, snap, slip, bite) = match archetype {
        // Swerve Blade: bites hairpins, crisp, very little washout.
        "handling" => (16.0, 13.0, 6.0, 1.12, 1.0, 0.42, 1.85),
        // Turbo Wedge: deep, rewarding slides with +28% faster charge while carving.
        "drift_boost" => (10.0, 5.5, 2.5, 1.28, 0.97, 0.80, 1.45),
        // Anvil Cruiser: heavy momentum, wide lateral washout.
        "heavy" => (7.0, 4.0, 1.4, 1.0, 0.88, 0.85, 1.15),
        // Shadow Dart: twitchy top speed, weighty slides.
        "top_speed" => (7.5, 4.4, 1.6, 1.05, 0.9, 0.80, 1.18),
        // Light & floaty airframes.
        "glider" => (6.5, 5.0, 1.0, 1.08, 0.92, 0.70, 1.22),
        "soarer" => (7.0, 5.2, 1.1, 1.06, 0.92, 0.70, 1.22),
        // Middle of the road.
        "sprinter" => (10.0, 7.0, 3.0, 1.15, 0.95, 0.60, 1.32),
        _ => (11.0, 7.5, 3.2, 1.10, 0.95, 0.60, 1.32),
    };
    let weight = if weight.is_finite() { weight } else { 1.0 };
    let weight_grip = 1.0 / weight.clamp(0.5, 2.0).sqrt();
    DriftProfile {
        grip_cruise: gc * weight_grip,
        grip_drift: gd * weight_grip,
        slide_drag: drag * weight_grip,
        drift_charge_bonus: bonus,
        boost_snap_align: snap,
        max_slip_rad: slip,
        countersteer_bite: bite,
    }
    .sanitized()
}

/// Persistent planar drift state attached alongside `HoverKinematics`.
#[derive(Component, Debug, Clone, Default)]
pub struct DriftPhysicsState {
    /// Actual planar velocity (x, z) in m/s.
    pub velocity_xz: Vec2,
    /// Signed angle from the nose to the velocity (negative = sliding left of nose).
    pub slip_angle_rad: f32,
    /// `|slip| / max_slip` in `[0, 1]`.
    pub drift_intensity: f32,
    /// Absolute sideways slide speed (m/s).
    pub lateral_speed: f32,
    /// Remaining post-boost sharp-grip window (s).
    pub boost_snap_timer: f32,
    /// True if the previous grounded tick was holding action.
    pub was_drifting: bool,
    pub initialized: bool,
    /// Remaining wall-rebound window (s). While positive, a backward (negative longitudinal)
    /// velocity from a head-on wall bounce is preserved instead of being snapped forward.
    pub rebound_timer: f32,
}

impl DriftPhysicsState {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    /// Aligns the planar velocity exactly with the kinematic nose and speed (zero slip).
    pub fn sync_from_kinematics(&mut self, kin: &HoverKinematics) {
        let speed = finite_or(kin.forward_speed, 0.0).max(0.0);
        let yaw = finite_or(kin.yaw, 0.0);
        self.velocity_xz = nose_xz(yaw) * speed;
        self.slip_angle_rad = 0.0;
        self.drift_intensity = 0.0;
        self.lateral_speed = 0.0;
        self.boost_snap_timer = 0.0;
        self.was_drifting = false;
        self.initialized = true;
        self.rebound_timer = 0.0;
    }

    /// Starts a wall-rebound window (typically [`WALL_REBOUND_WINDOW`]) so a head-on bounce
    /// written into `velocity_xz` physically kicks backward before acceleration resumes.
    pub fn trigger_wall_rebound(&mut self, duration: f32) {
        let duration = finite_or(duration, 0.0).clamp(0.0, 1.0);
        self.rebound_timer = finite_or(self.rebound_timer, 0.0).max(duration);
    }
}

/// Per-tick drift telemetry for HUD, VFX and audio.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct DriftStepOutcome {
    pub slip_angle_rad: f32,
    pub drift_intensity: f32,
    pub lateral_speed: f32,
    /// True on the tick a charged drift released into a boost snap.
    pub just_released_boost: bool,
    /// Boost strength in `[0, 1]` (charge weighted by drift depth).
    pub boost_strength: f32,
    /// 0 = none, 1 = spark carve, 2 = deep orange carve, 3 = full overcharge snap.
    pub drift_tier: u8,
}

/// Steps drift physics right after `kin.step_with_flight` (see the module docs).
/// Recovers `prev_xz` by removing the nose displacement `step_with_flight` just applied.
///
/// The release charge is *estimated* from post-step state. Prefer
/// [`step_air_ride_drift_with_charge`] when the pre-step charge is available: it cannot be
/// fooled by `boost_flash` set by boost pads, rings or cannons.
pub fn step_air_ride_drift(
    kin: &mut HoverKinematics,
    state: &mut DriftPhysicsState,
    input: RiderInput,
    spec: &MachineSpec,
    surface_grip_mult: f32,
    dt: f32,
) -> DriftStepOutcome {
    let dt = sanitize_dt(dt);
    sanitize_kin(kin);
    let prev_xz = recover_prev_xz(kin, dt);
    step_drift_core(
        prev_xz,
        kin,
        state,
        input,
        spec,
        surface_grip_mult,
        None,
        dt,
    )
}

/// Like [`step_air_ride_drift`], but uses `pre_step_charge` (`kin.charge` sampled *before*
/// `step_with_flight`) as the authoritative release charge. A boost pad's `boost_flash`
/// can therefore never masquerade as a charged drift release (no false tier-3 snap).
pub fn step_air_ride_drift_with_charge(
    kin: &mut HoverKinematics,
    state: &mut DriftPhysicsState,
    input: RiderInput,
    spec: &MachineSpec,
    surface_grip_mult: f32,
    pre_step_charge: f32,
    dt: f32,
) -> DriftStepOutcome {
    let dt = sanitize_dt(dt);
    sanitize_kin(kin);
    let prev_xz = recover_prev_xz(kin, dt);
    let charge = finite_or(pre_step_charge, 0.0).clamp(0.0, 1.0);
    step_drift_core(
        prev_xz,
        kin,
        state,
        input,
        spec,
        surface_grip_mult,
        Some(charge),
        dt,
    )
}

fn recover_prev_xz(kin: &HoverKinematics, dt: f32) -> Vec2 {
    let applied = nose_xz(kin.yaw) * kin.forward_speed * dt;
    Vec2::new(kin.position.x, kin.position.z) - applied
}

/// Same as [`step_air_ride_drift`] but with an explicit start-of-tick XZ position:
/// `kin.position.xz` is set to `prev_xz + velocity_xz * dt`.
pub fn step_air_ride_drift_from(
    prev_xz: Vec2,
    kin: &mut HoverKinematics,
    state: &mut DriftPhysicsState,
    input: RiderInput,
    spec: &MachineSpec,
    surface_grip_mult: f32,
    dt: f32,
) -> DriftStepOutcome {
    step_drift_core(
        prev_xz,
        kin,
        state,
        input,
        spec,
        surface_grip_mult,
        None,
        dt,
    )
}

#[allow(clippy::too_many_arguments)]
fn step_drift_core(
    prev_xz: Vec2,
    kin: &mut HoverKinematics,
    state: &mut DriftPhysicsState,
    input: RiderInput,
    spec: &MachineSpec,
    surface_grip_mult: f32,
    pre_step_charge: Option<f32>,
    dt: f32,
) -> DriftStepOutcome {
    let dt = sanitize_dt(dt);
    sanitize_kin(kin);
    let prev_xz = if prev_xz.is_finite() {
        prev_xz
    } else {
        Vec2::new(kin.position.x, kin.position.z)
    };
    let steer = finite_or(input.steer, 0.0).clamp(-1.0, 1.0);
    let surface = finite_or(surface_grip_mult, 1.0).clamp(0.05, 3.0);
    let profile = drift_profile_for_archetype(&spec.archetype, spec.weight);
    let max_speed = finite_or(spec.max_speed, 60.0).max(1.0);
    let charge_rate = finite_or(spec.charge_rate, 1.0).max(0.0);

    if !state.initialized || !state.velocity_xz.is_finite() {
        let timer = state.boost_snap_timer;
        state.sync_from_kinematics(kin);
        state.boost_snap_timer = finite_or(timer, 0.0).clamp(0.0, BOOST_SNAP_WINDOW);
    }
    state.boost_snap_timer = (finite_or(state.boost_snap_timer, 0.0) - dt).max(0.0);
    let rebounding = finite_or(state.rebound_timer, 0.0) > 0.0;
    state.rebound_timer = (finite_or(state.rebound_timer, 0.0) - dt).max(0.0);

    let fwd = nose_xz(kin.yaw);
    let right = Vec2::new(-fwd.y, fwd.x);
    let speed = kin.forward_speed.max(0.0);
    let mut outcome = DriftStepOutcome::default();
    let prev_intensity = finite_or(state.drift_intensity, 0.0).clamp(0.0, 1.0);

    if kin.grounded {
        let drifting = input.action_held;
        let carving = drifting && steer.abs() > CARVE_STEER_THRESHOLD;

        // Drift carving accelerates charge on top of `step_with_flight`'s base gain.
        if carving {
            let extra = charge_rate * (profile.drift_charge_bonus - 1.0) * dt;
            kin.charge = (kin.charge + extra).clamp(0.0, 1.0);
        }

        // Carry the old velocity into the new heading frame: the nose rotated, the mass did not.
        let mut lat = state.velocity_xz.dot(right);
        let base_grip = if drifting {
            profile.grip_drift
        } else {
            profile.grip_cruise
        };
        let countersteer = steer * lat > 0.0 && steer.abs() > CARVE_STEER_THRESHOLD;
        let mut grip = base_grip * surface;
        if countersteer {
            grip *= profile.countersteer_bite;
        }
        if state.boost_snap_timer > 0.0 {
            grip *= 1.0 + 4.0 * (state.boost_snap_timer / BOOST_SNAP_WINDOW);
        }
        lat *= (-grip * dt).exp();
        let scrub = (profile.slide_drag * surface * dt).min(lat.abs());
        lat -= lat.signum() * scrub;

        // Release: fire boost snap along the aimed nose.
        let released = input.action_just_released && (state.was_drifting || drifting);
        let charge_at_release = match pre_step_charge {
            Some(charge) => charge,
            None if kin.boost_flash > MIN_RELEASE_CHARGE => {
                kin.boost_flash.max(kin.charge + CHARGE_DECAY_PER_SEC * dt)
            }
            None => kin.charge + CHARGE_DECAY_PER_SEC * dt,
        }
        .clamp(0.0, 1.0);
        let mut speed = speed;
        if released && charge_at_release > MIN_RELEASE_CHARGE {
            let shed = lat.abs() * profile.boost_snap_align;
            lat *= 1.0 - profile.boost_snap_align;
            speed = (speed + shed * SLINGSHOT_FACTOR).min(max_speed.max(speed));
            kin.forward_speed = speed;
            state.boost_snap_timer = BOOST_SNAP_WINDOW;
            outcome.just_released_boost = true;
            outcome.boost_strength =
                (charge_at_release * (0.75 + 0.25 * prev_intensity)).clamp(0.0, 1.0);
            outcome.drift_tier = if charge_at_release >= OVERCHARGE_THRESHOLD - 0.03 {
                3
            } else if charge_at_release >= 0.55 {
                2
            } else {
                1
            };
        }

        // Clamp slide to the max slip angle while keeping total speed == forward_speed.
        let max_lat = speed * profile.max_slip_rad.sin();
        lat = lat.clamp(-max_lat, max_lat);
        let prev_long = state.velocity_xz.dot(fwd);
        let long = if rebounding && prev_long < 0.0 {
            // Head-on wall bounce: keep the backward kick (damped) instead of snapping forward.
            prev_long * (-REBOUND_DAMPING * dt).exp()
        } else {
            (speed * speed - lat * lat).max(0.0).sqrt()
        };
        state.velocity_xz = fwd * long + right * lat;
        state.was_drifting = drifting;
    } else {
        // Airborne: gently track the nose; never alter vertical/glide state.
        let target = fwd * speed;
        let rate = super::flight::AirHandling::get().alignment_rate(speed);
        let k = 1.0 - (-rate * dt).exp();
        state.velocity_xz += (target - state.velocity_xz) * k;
        state.was_drifting = false;
    }

    if !state.velocity_xz.is_finite() {
        state.velocity_xz = fwd * speed;
    }

    // Telemetry.
    let lat = state.velocity_xz.dot(right);
    let long = state.velocity_xz.dot(fwd);
    let slip = if state.velocity_xz.length_squared() > 0.25 {
        lat.atan2(long.max(0.0))
    } else {
        0.0
    };
    let slip = finite_or(slip, 0.0);
    state.slip_angle_rad = slip;
    state.lateral_speed = finite_or(lat.abs(), 0.0);
    state.drift_intensity = (slip.abs() / profile.max_slip_rad).clamp(0.0, 1.0);

    if !outcome.just_released_boost && kin.grounded && input.action_held {
        let i = state.drift_intensity;
        outcome.drift_tier = if kin.charge >= OVERCHARGE_THRESHOLD {
            3
        } else if kin.charge >= 0.55 && i >= 0.3 {
            2
        } else if i > 0.1 || kin.charge > MIN_RELEASE_CHARGE {
            1
        } else {
            0
        };
    }

    // Lean into the slide (bounded; `step_with_flight` eases roll back every tick).
    kin.roll = (kin.roll + slip * 0.35 * (dt * 6.0).min(1.0)).clamp(-0.95, 0.95);

    // Apply planar displacement exactly once.
    let new_xz = prev_xz + state.velocity_xz * dt;
    if new_xz.is_finite() {
        kin.position.x = new_xz.x;
        kin.position.z = new_xz.y;
    }

    outcome.slip_angle_rad = state.slip_angle_rad;
    outcome.drift_intensity = state.drift_intensity;
    outcome.lateral_speed = state.lateral_speed;
    outcome
}

fn nose_xz(yaw: f32) -> Vec2 {
    let yaw = finite_or(yaw, 0.0);
    Vec2::new(-yaw.sin(), -yaw.cos()).normalize_or_zero()
}

fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

fn sanitize_dt(dt: f32) -> f32 {
    finite_or(dt, 0.0).clamp(0.0, MAX_DT)
}

fn sanitize_kin(kin: &mut HoverKinematics) {
    for v in [
        &mut kin.position.x,
        &mut kin.position.y,
        &mut kin.position.z,
        &mut kin.yaw,
        &mut kin.pitch,
        &mut kin.roll,
        &mut kin.forward_speed,
        &mut kin.vertical_velocity,
        &mut kin.boost_flash,
    ] {
        *v = finite_or(*v, 0.0);
    }
    kin.charge = finite_or(kin.charge, 0.0).clamp(0.0, 1.0);
    kin.forward_speed = kin.forward_speed.max(0.0);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;

    const DT: f32 = 1.0 / 60.0;

    fn machine(data: &GameData, id: &str) -> MachineSpec {
        data.machines.iter().find(|m| m.id == id).unwrap().clone()
    }

    fn spawn(spec: &MachineSpec) -> (HoverKinematics, DriftPhysicsState) {
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);
        kin.forward_speed = spec.cruise_speed;
        let mut state = DriftPhysicsState::default();
        state.sync_from_kinematics(&kin);
        (kin, state)
    }

    fn tick(
        kin: &mut HoverKinematics,
        state: &mut DriftPhysicsState,
        input: RiderInput,
        spec: &MachineSpec,
        surface: f32,
    ) -> DriftStepOutcome {
        kin.step_with_flight(input, spec, 0.0, DT, None);
        step_air_ride_drift(kin, state, input, spec, surface, DT)
    }

    fn drift_input(steer: f32) -> RiderInput {
        RiderInput {
            steer,
            action_held: true,
            ..default()
        }
    }

    fn peak_slip(id: &str, input: RiderInput, frames: usize, surface: f32) -> f32 {
        let data = GameData::load_embedded();
        let spec = machine(&data, id);
        let (mut kin, mut state) = spawn(&spec);
        let mut peak = 0.0f32;
        for _ in 0..frames {
            let out = tick(&mut kin, &mut state, input, &spec, surface);
            peak = peak.max(out.slip_angle_rad.abs());
        }
        peak
    }

    #[test]
    fn profiles_are_distinct_per_archetype() {
        let names = [
            "handling",
            "drift_boost",
            "heavy",
            "top_speed",
            "glider",
            "soarer",
            "sprinter",
            "balanced",
        ];
        let profiles: Vec<_> = names
            .iter()
            .map(|n| drift_profile_for_archetype(n, 1.0))
            .collect();
        for i in 0..profiles.len() {
            for j in (i + 1)..profiles.len() {
                assert_ne!(profiles[i], profiles[j], "{} vs {}", names[i], names[j]);
            }
        }
    }

    #[test]
    fn drift_boost_has_28_percent_charge_bonus_and_handling_bites() {
        let turbo = drift_profile_for_archetype("drift_boost", 1.0);
        assert!((turbo.drift_charge_bonus - 1.28).abs() < 1e-6);
        let handling = drift_profile_for_archetype("handling", 1.0);
        let heavy = drift_profile_for_archetype("heavy", 1.0);
        assert!(handling.grip_drift > heavy.grip_drift * 2.0);
        assert!(handling.max_slip_rad < heavy.max_slip_rad);
        assert!(handling.countersteer_bite > heavy.countersteer_bite);
    }

    #[test]
    fn heavier_weight_reduces_grip_and_unknown_falls_back() {
        let light = drift_profile_for_archetype("balanced", 0.8);
        let heavy = drift_profile_for_archetype("balanced", 1.6);
        assert!(heavy.grip_cruise < light.grip_cruise);
        assert_eq!(
            drift_profile_for_archetype("mystery", 1.0),
            drift_profile_for_archetype("balanced", 1.0)
        );
        let nan = drift_profile_for_archetype("heavy", f32::NAN);
        assert!(nan.grip_drift.is_finite() && nan.grip_drift > 0.0);
    }

    #[test]
    fn straight_cruise_has_zero_slip_and_cruise_speed() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, mut state) = spawn(&spec);
        let mut out = DriftStepOutcome::default();
        for _ in 0..120 {
            out = tick(&mut kin, &mut state, RiderInput::default(), &spec, 1.0);
        }
        assert!(out.slip_angle_rad.abs() < 1e-3);
        assert!(out.lateral_speed < 1e-2);
        assert_eq!(out.drift_tier, 0);
        assert!((state.velocity_xz.length() - spec.cruise_speed).abs() < 0.05);
    }

    #[test]
    fn straight_cruise_displacement_is_not_double_integrated() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, mut state) = spawn(&spec);
        let start = kin.position;
        for _ in 0..60 {
            tick(&mut kin, &mut state, RiderInput::default(), &spec, 1.0);
        }
        let travelled = Vec2::new(kin.position.x - start.x, kin.position.z - start.z).length();
        let expected = spec.cruise_speed * DT * 60.0;
        assert!(
            (travelled - expected).abs() < 0.1,
            "{travelled} vs {expected}"
        );
    }

    #[test]
    fn hard_drift_carve_produces_slip_and_intensity() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, mut state) = spawn(&spec);
        let mut out = DriftStepOutcome::default();
        for _ in 0..15 {
            out = tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        }
        assert!(
            out.slip_angle_rad.abs() > 0.1,
            "slip {}",
            out.slip_angle_rad
        );
        assert!(out.drift_intensity > 0.2);
        assert!(out.lateral_speed > 1.0);
        assert!(out.drift_tier >= 1);
        // Turning right: velocity lags to the left of the nose.
        assert!(out.slip_angle_rad < 0.0);
        let profile = drift_profile_for_archetype(&spec.archetype, spec.weight);
        assert!(out.slip_angle_rad.abs() <= profile.max_slip_rad + 1e-4);
    }

    #[test]
    fn heavy_washes_wider_than_handling() {
        let heavy = peak_slip("anvil_cruiser", drift_input(1.0), 24, 1.0);
        let handling = peak_slip("swerve_blade", drift_input(1.0), 24, 1.0);
        assert!(
            heavy > handling * 1.3,
            "heavy {heavy} vs handling {handling}"
        );
    }

    #[test]
    fn turbo_wedge_charges_faster_while_carving() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "turbo_wedge");
        let charge_after = |input: RiderInput| {
            let (mut kin, mut state) = spawn(&spec);
            for _ in 0..18 {
                tick(&mut kin, &mut state, input, &spec, 1.0);
            }
            kin.charge
        };
        let straight = charge_after(drift_input(0.0));
        let carving = charge_after(drift_input(1.0));
        assert!(carving > straight * 1.2, "{carving} vs {straight}");
    }

    #[test]
    fn releasing_charged_drift_snaps_velocity_to_nose() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "turbo_wedge");
        let (mut kin, mut state) = spawn(&spec);
        for _ in 0..36 {
            tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        }
        assert!(state.drift_intensity > 0.2);
        let release = RiderInput {
            steer: 1.0,
            action_just_released: true,
            ..default()
        };
        let out = tick(&mut kin, &mut state, release, &spec, 1.0);
        assert!(out.just_released_boost);
        assert!(out.boost_strength > 0.7, "strength {}", out.boost_strength);
        assert_eq!(out.drift_tier, 3);
        let fwd = kin.forward_xz();
        let dir = state.velocity_xz.normalize();
        assert!(dir.dot(Vec2::new(fwd.x, fwd.z)) > 0.995);
        assert!(out.slip_angle_rad.abs() < 0.05);
        assert!(state.boost_snap_timer > 0.0);
    }

    #[test]
    fn weak_release_does_not_boost() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, mut state) = spawn(&spec);
        tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        let release = RiderInput {
            action_just_released: true,
            ..default()
        };
        let out = tick(&mut kin, &mut state, release, &spec, 1.0);
        assert!(!out.just_released_boost);
        assert_eq!(out.boost_strength, 0.0);
    }

    #[test]
    fn ice_slides_wider_than_road() {
        let carve = RiderInput {
            steer: 1.0,
            ..default()
        };
        let road = peak_slip("comet_star", carve, 30, 1.0);
        let ice = peak_slip("comet_star", carve, 30, 0.35);
        assert!(ice > road * 1.5, "ice {ice} vs road {road}");
    }

    #[test]
    fn airborne_velocity_gently_tracks_nose() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "zephyr_wing");
        let (mut kin, mut state) = spawn(&spec);
        kin.grounded = false;
        kin.position.y = 20.0;
        // Velocity pointing sideways relative to the nose.
        state.velocity_xz = Vec2::new(spec.cruise_speed, 0.0);
        let y_before = kin.position.y;
        let input = RiderInput::default();
        kin.step_with_flight(input, &spec, 0.0, DT, None);
        let y_after_flight = kin.position.y;
        step_air_ride_drift(&mut kin, &mut state, input, &spec, 1.0, DT);
        assert_eq!(kin.position.y, y_after_flight, "vertical untouched");
        assert!(y_after_flight != y_before || kin.vertical_velocity == 0.0);
        let fwd = Vec2::new(kin.forward_xz().x, kin.forward_xz().z);
        let first = state.velocity_xz.normalize().dot(fwd);
        assert!(first < 0.5, "not instantaneous: {first}");
        for _ in 0..120 {
            kin.grounded = false;
            kin.position.y = 20.0;
            kin.step_with_flight(input, &spec, 0.0, DT, None);
            step_air_ride_drift(&mut kin, &mut state, input, &spec, 1.0, DT);
        }
        let fwd = Vec2::new(kin.forward_xz().x, kin.forward_xz().z);
        assert!(state.velocity_xz.normalize().dot(fwd) > 0.99);
    }

    #[test]
    fn nan_and_inf_inputs_stay_finite() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "anvil_cruiser");
        let (mut kin, mut state) = spawn(&spec);
        kin.forward_speed = f32::NAN;
        kin.yaw = f32::INFINITY;
        kin.charge = f32::NAN;
        kin.position.x = f32::NEG_INFINITY;
        state.velocity_xz = Vec2::new(f32::NAN, f32::INFINITY);
        let input = RiderInput {
            steer: f32::NAN,
            pitch: f32::INFINITY,
            action_held: true,
            action_just_released: true,
        };
        for dt in [f32::NAN, f32::INFINITY, -1.0, DT, 10.0] {
            for surface in [f32::NAN, f32::INFINITY, -3.0, 0.0] {
                let out = step_air_ride_drift(&mut kin, &mut state, input, &spec, surface, dt);
                assert!(out.slip_angle_rad.is_finite());
                assert!(out.drift_intensity.is_finite());
                assert!(out.lateral_speed.is_finite());
                assert!(out.boost_strength.is_finite());
                assert!(state.velocity_xz.is_finite());
                assert!(kin.position.is_finite());
                assert!(kin.forward_speed.is_finite() && kin.roll.is_finite());
            }
        }
        let out = step_air_ride_drift_from(
            Vec2::splat(f32::NAN),
            &mut kin,
            &mut state,
            input,
            &spec,
            1.0,
            DT,
        );
        assert!(out.slip_angle_rad.is_finite() && kin.position.is_finite());
    }

    #[test]
    fn huge_dt_is_clamped_to_max_step() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut a, mut sa) = spawn(&spec);
        let (mut b, mut sb) = spawn(&spec);
        let input = drift_input(1.0);
        let out_a = step_air_ride_drift(&mut a, &mut sa, input, &spec, 1.0, 5.0);
        let out_b = step_air_ride_drift(&mut b, &mut sb, input, &spec, 1.0, MAX_DT);
        assert_eq!(out_a, out_b);
        assert_eq!(a.position, b.position);
        let before = a.position;
        step_air_ride_drift(&mut a, &mut sa, input, &spec, 1.0, -2.0);
        assert_eq!(a.position.x, before.x);
    }

    #[test]
    fn reset_and_sync_restore_clean_state() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, mut state) = spawn(&spec);
        for _ in 0..20 {
            tick(&mut kin, &mut state, drift_input(-1.0), &spec, 1.0);
        }
        assert!(state.slip_angle_rad > 0.0, "left carve slips right of nose");
        state.reset();
        assert!(!state.initialized);
        assert_eq!(state.velocity_xz, Vec2::ZERO);
        state.sync_from_kinematics(&kin);
        assert!(state.initialized);
        let fwd = kin.forward_xz();
        let expected = Vec2::new(fwd.x, fwd.z) * kin.forward_speed;
        assert!((state.velocity_xz - expected).length() < 1e-4);
        assert_eq!(state.slip_angle_rad, 0.0);
    }

    #[test]
    fn uninitialized_state_auto_syncs() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, _) = spawn(&spec);
        let mut state = DriftPhysicsState::default();
        let out = tick(&mut kin, &mut state, RiderInput::default(), &spec, 1.0);
        assert!(state.initialized);
        assert!(out.slip_angle_rad.abs() < 1e-4);
    }

    #[test]
    fn overcharged_drift_reports_tier_three_and_slide_releases_after_carve() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "jet_skimmer");
        let (mut kin, mut state) = spawn(&spec);
        let mut out = DriftStepOutcome::default();
        for _ in 0..50 {
            out = tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        }
        assert_eq!(out.drift_tier, 3);
        // Cruising straight with action up: slip washes out back to the nose.
        let (mut kin, mut state) = spawn(&spec);
        for _ in 0..15 {
            tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        }
        kin.charge = 0.0;
        for _ in 0..90 {
            out = tick(&mut kin, &mut state, RiderInput::default(), &spec, 1.0);
        }
        assert!(out.slip_angle_rad.abs() < 0.01);
    }
    #[test]
    fn every_archetype_countersteer_catches_the_slide() {
        for name in [
            "handling",
            "drift_boost",
            "heavy",
            "top_speed",
            "glider",
            "soarer",
            "sprinter",
            "balanced",
            "mystery",
        ] {
            for weight in [0.5, 1.0, 2.0] {
                let p = drift_profile_for_archetype(name, weight);
                assert!(
                    p.countersteer_bite >= MIN_COUNTERSTEER_BITE,
                    "{name}: bite {}",
                    p.countersteer_bite
                );
            }
        }
        let bad = DriftProfile {
            countersteer_bite: 0.3,
            ..default()
        }
        .sanitized();
        assert!(bad.countersteer_bite >= MIN_COUNTERSTEER_BITE);
    }

    #[test]
    fn countersteer_washes_slide_out_faster_than_neutral() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "anvil_cruiser");
        let lateral_after = |steer: f32| {
            let (mut kin, mut state) = spawn(&spec);
            for _ in 0..20 {
                tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
            }
            assert!(state.slip_angle_rad < 0.0);
            // Velocity is left of the nose (lat < 0): countersteer is steer < 0.
            for _ in 0..6 {
                kin.step_with_flight(drift_input(0.0), &spec, 0.0, DT, None);
                step_air_ride_drift(&mut kin, &mut state, drift_input(steer), &spec, 1.0, DT);
            }
            state.lateral_speed
        };
        let neutral = lateral_after(0.0);
        let counter = lateral_after(-1.0);
        assert!(counter < neutral, "counter {counter} vs neutral {neutral}");
    }

    #[test]
    fn boost_pad_flash_never_fakes_a_drift_snap_with_pre_step_charge() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let (mut kin, mut state) = spawn(&spec);
        tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        kin.charge = 0.0;
        kin.apply_boost_pad(20.0, spec.max_speed);
        let release = RiderInput {
            steer: 1.0,
            action_just_released: true,
            ..default()
        };
        let pre = kin.charge;
        assert_eq!(pre, 0.0);
        kin.step_with_flight(release, &spec, 0.0, DT, None);
        assert!(kin.boost_flash > MIN_RELEASE_CHARGE);
        let mut legacy_kin = kin.clone();
        let mut legacy_state = state.clone();
        let out =
            step_air_ride_drift_with_charge(&mut kin, &mut state, release, &spec, 1.0, pre, DT);
        assert!(!out.just_released_boost);
        assert_eq!(out.drift_tier, 0);
        assert_eq!(out.boost_strength, 0.0);
        // The legacy estimator is fooled by the pad's flash; the new path is not.
        let legacy =
            step_air_ride_drift(&mut legacy_kin, &mut legacy_state, release, &spec, 1.0, DT);
        assert!(legacy.just_released_boost);
    }

    #[test]
    fn with_charge_matches_real_release() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "turbo_wedge");
        let (mut kin, mut state) = spawn(&spec);
        for _ in 0..36 {
            tick(&mut kin, &mut state, drift_input(1.0), &spec, 1.0);
        }
        let release = RiderInput {
            steer: 1.0,
            action_just_released: true,
            ..default()
        };
        let pre = kin.charge;
        kin.step_with_flight(release, &spec, 0.0, DT, None);
        let out =
            step_air_ride_drift_with_charge(&mut kin, &mut state, release, &spec, 1.0, pre, DT);
        assert!(out.just_released_boost);
        assert_eq!(out.drift_tier, 3);
        let nan = step_air_ride_drift_with_charge(
            &mut kin,
            &mut state,
            release,
            &spec,
            1.0,
            f32::NAN,
            DT,
        );
        assert!(!nan.just_released_boost && nan.slip_angle_rad.is_finite());
    }

    #[test]
    fn rebound_timer_preserves_backward_wall_bounce() {
        let data = GameData::load_embedded();
        let spec = machine(&data, "comet_star");
        let run = |rebound: bool| {
            let (mut kin, mut state) = spawn(&spec);
            // Head-on slam reflected velocity: pointing backward, against the nose.
            let fwd = Vec2::new(kin.forward_xz().x, kin.forward_xz().z);
            state.velocity_xz = -fwd * 8.0;
            kin.forward_speed = 8.0;
            if rebound {
                state.trigger_wall_rebound(WALL_REBOUND_WINDOW);
                assert_eq!(state.rebound_timer, WALL_REBOUND_WINDOW);
            }
            let start = kin.position;
            tick(&mut kin, &mut state, RiderInput::default(), &spec, 1.0);
            let moved = Vec2::new(kin.position.x - start.x, kin.position.z - start.z);
            (state.velocity_xz.dot(fwd), moved.dot(fwd), state)
        };
        let (long, moved, _) = run(true);
        assert!(long < -6.0, "kept backward kick: {long}");
        assert!(moved < 0.0, "moved backward: {moved}");
        let (long, moved, _) = run(false);
        assert!(long >= 0.0 && moved >= 0.0);

        // The window expires and acceleration resumes forward motion.
        let (mut kin, mut state) = spawn(&spec);
        let fwd = Vec2::new(kin.forward_xz().x, kin.forward_xz().z);
        state.velocity_xz = -fwd * 8.0;
        state.trigger_wall_rebound(WALL_REBOUND_WINDOW);
        for _ in 0..((WALL_REBOUND_WINDOW / DT).ceil() as usize + 2) {
            tick(&mut kin, &mut state, RiderInput::default(), &spec, 1.0);
        }
        assert_eq!(state.rebound_timer, 0.0);
        assert!(state.velocity_xz.dot(fwd) > 0.0);
        state.trigger_wall_rebound(f32::NAN);
        assert_eq!(state.rebound_timer, 0.0);
        state.sync_from_kinematics(&kin);
        assert_eq!(state.rebound_timer, 0.0);
    }
}
