//! Star Launch Cannons & Ballistic Sky-Catapults.
//!
//! Pure, deterministic, WASM-safe simulation for cross-island cannons: a rider
//! drifting into a muzzle is captured, held for a short charge, then fired along
//! an exact parabolic arc whose peak touches `arc_apex_y`, and finally handed
//! back to the regular [`HoverKinematics`] glide model with forward momentum.
//!
//! Coordinates follow the mega-island field: +Y up, 1 unit = 1 m,
//! North = -Z, East = +X, playable radius ~800 m.

use bevy::prelude::*;

use crate::physics::HoverKinematics;

/// Largest simulation step accepted per call (matches the spirit of `physics.rs`).
const MAX_DT: f32 = 0.1;
/// Horizontal glide speed range granted when a flight hands control back.
pub const EXIT_SPEED_MIN: f32 = 22.0;
pub const EXIT_SPEED_MAX: f32 = 72.0;
/// Vertical velocity range at hand-off so the rider settles into a glide, not a dive.
pub const EXIT_VERTICAL_MIN: f32 = -8.0;
pub const EXIT_VERTICAL_MAX: f32 = 0.0;
/// Nose pitch range at hand-off (radians).
pub const EXIT_PITCH_MIN: f32 = -0.3;
pub const EXIT_PITCH_MAX: f32 = 0.1;

/// Static description of one cannon.
#[derive(Debug, Clone)]
pub struct StarCannonSpec {
    pub id: String,
    pub name: String,
    /// Muzzle centre where riders are captured and held while charging.
    pub position: Vec3,
    /// Landing point the arc ends at.
    pub target_point: Vec3,
    pub capture_radius: f32,
    pub charge_secs: f32,
    /// World-space peak height of the flight arc.
    pub arc_apex_y: f32,
    pub flight_secs: f32,
    /// Seconds after arrival before the rider can be captured by any cannon again.
    pub cooldown_secs: f32,
}

impl StarCannonSpec {
    fn new(
        id: &str,
        name: &str,
        position: Vec3,
        target_point: Vec3,
        arc_apex_y: f32,
        flight_secs: f32,
    ) -> Self {
        Self {
            id: id.to_string(),
            name: name.to_string(),
            position,
            target_point,
            capture_radius: 7.0,
            charge_secs: 1.2,
            arc_apex_y,
            flight_secs,
            cooldown_secs: 2.5,
        }
    }

    /// True when every numeric field is finite and physically sensible.
    pub fn is_valid(&self) -> bool {
        self.position.is_finite()
            && self.target_point.is_finite()
            && self.capture_radius.is_finite()
            && self.capture_radius > 0.0
            && self.charge_secs.is_finite()
            && self.charge_secs > 0.0
            && self.flight_secs.is_finite()
            && self.flight_secs > 0.0
            && self.cooldown_secs.is_finite()
            && self.cooldown_secs >= 0.0
            && self.arc_apex_y.is_finite()
            && self.arc_apex_y >= self.position.y.max(self.target_point.y)
    }
}

/// All cannons placed in the world.
#[derive(Resource, Debug, Clone, Default)]
pub struct CannonNetwork {
    pub cannons: Vec<StarCannonSpec>,
}

impl CannonNetwork {
    /// Eight cross-island cannons spanning the 1,600 m mega island.
    pub fn mega_island_defaults() -> Self {
        let c = StarCannonSpec::new;
        Self {
            cannons: vec![
                c(
                    "downtown_to_sky_citadel",
                    "Downtown Star Cannon",
                    Vec3::new(110.0, 4.5, 70.0),
                    Vec3::new(0.0, 168.0, -70.0),
                    215.0,
                    5.0,
                ),
                c(
                    "forest_to_glacier_ridge",
                    "Canopy Catapult",
                    Vec3::new(-380.0, 30.5, -300.0),
                    Vec3::new(-30.0, 70.0, -515.0),
                    190.0,
                    6.0,
                ),
                c(
                    "volcano_to_sky_citadel",
                    "Magma Mortar",
                    Vec3::new(380.0, 102.0, -300.0),
                    Vec3::new(25.0, 168.0, -100.0),
                    240.0,
                    6.0,
                ),
                c(
                    "western_mesa_to_downtown_spire",
                    "Mesa Long Gun",
                    Vec3::new(-400.0, 12.5, 320.0),
                    Vec3::new(-20.0, 6.0, 30.0),
                    170.0,
                    6.5,
                ),
                c(
                    "harbor_to_volcano_rim",
                    "Lighthouse Lobber",
                    Vec3::new(380.0, 9.5, 320.0),
                    Vec3::new(410.0, 97.0, -330.0),
                    230.0,
                    7.0,
                ),
                c(
                    "glacier_to_harbor_bay",
                    "Frostbite Bombard",
                    Vec3::new(30.0, 55.0, -500.0),
                    Vec3::new(400.0, 2.0, 380.0),
                    260.0,
                    8.0,
                ),
                c(
                    "meadows_to_city_plaza",
                    "Pollen Popgun",
                    Vec3::new(0.0, 20.5, 480.0),
                    Vec3::new(10.0, 5.5, 60.0),
                    150.0,
                    5.5,
                ),
                c(
                    "sky_citadel_to_western_mesa",
                    "Citadel Comet Cannon",
                    Vec3::new(0.0, 168.0, -135.0),
                    Vec3::new(-420.0, 33.0, 330.0),
                    280.0,
                    7.5,
                ),
            ],
        }
    }

    pub fn get(&self, index: usize) -> Option<&StarCannonSpec> {
        self.cannons.get(index)
    }
}

/// Per-rider cannon phase.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub enum CannonPhase {
    #[default]
    Idle,
    Charging {
        cannon_index: usize,
        elapsed: f32,
        duration: f32,
    },
    InFlight {
        cannon_index: usize,
        start: Vec3,
        target: Vec3,
        apex_y: f32,
        elapsed: f32,
        duration: f32,
    },
}

/// Cannon interaction state attached to a rider entity.
#[derive(Component, Debug, Clone, Default)]
pub struct CannonFlightState {
    pub phase: CannonPhase,
    /// Seconds remaining before any cannon may capture this rider again.
    pub reenter_cooldown: f32,
}

impl CannonFlightState {
    pub fn is_idle(&self) -> bool {
        matches!(self.phase, CannonPhase::Idle)
    }

    /// True while the cannon owns the rider's kinematics (charging or flying).
    pub fn is_controlling(&self) -> bool {
        !self.is_idle()
    }
}

/// Result of one cannon simulation step.
///
/// `Flying` is reported on every frame the cannon owns the rider after capture,
/// including the remaining charge frames, so callers know to skip their own step.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum CannonEvent {
    None,
    Entered(usize),
    Fired(usize),
    Flying,
    Completed { exit_speed: f32 },
}

/// Samples a parabolic arc from `start` to `target` whose peak height is exactly
/// `apex_y` (raised to `max(start.y, target.y)` if lower).
///
/// Horizontal motion is linear in `t`; vertical motion is a single parabola
/// `y(t) = apex - k (t - t*)²` that passes through both endpoints.
///
/// Returns `(position, velocity)` where velocity is the derivative with respect to
/// normalized time `t` (divide by flight duration for metres per second).
/// `t` is clamped to `[0, 1]`.
pub fn sample_parabolic_arc(start: Vec3, target: Vec3, apex_y: f32, t: f32) -> (Vec3, Vec3) {
    let t = if t.is_finite() {
        t.clamp(0.0, 1.0)
    } else {
        0.0
    };
    let apex = apex_y.max(start.y).max(target.y);
    let h0 = (apex - start.y).max(0.0);
    let h1 = (apex - target.y).max(0.0);
    let s0 = h0.sqrt();
    let s1 = h1.sqrt();

    let (t_peak, k) = if s0 + s1 <= f32::EPSILON {
        (0.5, 0.0)
    } else {
        let tp = s0 / (s0 + s1);
        // Pick the better-conditioned endpoint to derive curvature.
        let k = if tp >= 0.5 {
            h0 / (tp * tp)
        } else {
            h1 / ((1.0 - tp) * (1.0 - tp))
        };
        (tp, k)
    };

    let horizontal = Vec3::new(target.x - start.x, 0.0, target.z - start.z);
    let mut pos = start + horizontal * t;
    let mut vel = horizontal;
    if k == 0.0 {
        pos.y = start.y + (target.y - start.y) * t;
        vel.y = target.y - start.y;
    } else {
        let d = t - t_peak;
        pos.y = apex - k * d * d;
        vel.y = -2.0 * k * d;
    }
    (pos, vel)
}

/// Yaw/pitch matching the `HoverKinematics` convention
/// (forward = `(-sin yaw, 0, -cos yaw)`, positive pitch = nose up).
pub fn yaw_pitch_from_direction(dir: Vec3) -> Option<(f32, f32)> {
    let horizontal = Vec2::new(dir.x, dir.z).length();
    if !dir.is_finite() || (horizontal <= 1e-6 && dir.y.abs() <= 1e-6) {
        return None;
    }
    let yaw = if horizontal > 1e-6 {
        (-dir.x).atan2(-dir.z)
    } else {
        f32::NAN
    };
    let pitch = dir.y.atan2(horizontal);
    Some((yaw, pitch))
}

/// Captures the rider into the nearest cannon whose muzzle they are inside.
///
/// Only succeeds while idle and off cooldown. On success the state switches to
/// [`CannonPhase::Charging`] and the cannon index is returned.
pub fn try_enter_cannon(
    kin: &HoverKinematics,
    state: &mut CannonFlightState,
    network: &CannonNetwork,
) -> Option<usize> {
    if !state.is_idle() || state.reenter_cooldown > 0.0 || !kin.position.is_finite() {
        return None;
    }
    let (index, spec) = network
        .cannons
        .iter()
        .enumerate()
        .filter(|(_, c)| c.is_valid())
        .map(|(i, c)| (i, c, kin.position.distance_squared(c.position)))
        .filter(|(_, c, d2)| *d2 <= c.capture_radius * c.capture_radius)
        .min_by(|a, b| a.2.total_cmp(&b.2))
        .map(|(i, c, _)| (i, c))?;
    state.phase = CannonPhase::Charging {
        cannon_index: index,
        elapsed: 0.0,
        duration: spec.charge_secs,
    };
    Some(index)
}

/// Advances the cannon interaction by `dt` seconds.
///
/// While charging or flying the cannon fully owns `kin`; callers should skip the
/// regular `HoverKinematics::step` whenever `state.is_controlling()` is true
/// (equivalently, when this returns `Entered`, `Fired` or `Flying`).
pub fn step_cannon_flight(
    kin: &mut HoverKinematics,
    state: &mut CannonFlightState,
    network: &CannonNetwork,
    dt: f32,
) -> CannonEvent {
    let dt = if dt.is_finite() {
        dt.clamp(0.0, MAX_DT)
    } else {
        0.0
    };

    match state.phase {
        CannonPhase::Idle => {
            state.reenter_cooldown = (state.reenter_cooldown - dt).max(0.0);
            match try_enter_cannon(kin, state, network) {
                Some(index) => {
                    hold_in_muzzle(kin, &network.cannons[index], 0.0);
                    CannonEvent::Entered(index)
                }
                None => CannonEvent::None,
            }
        }
        CannonPhase::Charging {
            cannon_index,
            elapsed,
            duration,
        } => {
            let Some(spec) = network.get(cannon_index) else {
                state.phase = CannonPhase::Idle;
                return CannonEvent::None;
            };
            let elapsed = elapsed + dt;
            if elapsed >= duration {
                kin.position = spec.position;
                kin.charge = 0.0;
                kin.boost_flash = 1.0;
                kin.grounded = false;
                state.phase = CannonPhase::InFlight {
                    cannon_index,
                    start: spec.position,
                    target: spec.target_point,
                    apex_y: spec.arc_apex_y,
                    elapsed: 0.0,
                    duration: spec.flight_secs,
                };
                apply_arc_pose(
                    kin,
                    spec.position,
                    spec.target_point,
                    spec.arc_apex_y,
                    0.0,
                    spec.flight_secs,
                );
                CannonEvent::Fired(cannon_index)
            } else {
                hold_in_muzzle(kin, spec, (elapsed / duration.max(1e-3)).clamp(0.0, 1.0));
                state.phase = CannonPhase::Charging {
                    cannon_index,
                    elapsed,
                    duration,
                };
                CannonEvent::Flying
            }
        }
        CannonPhase::InFlight {
            cannon_index,
            start,
            target,
            apex_y,
            elapsed,
            duration,
        } => {
            let duration = duration.max(1e-3);
            let elapsed = elapsed + dt;
            if elapsed >= duration {
                let exit_speed = finish_flight(kin, start, target, apex_y, duration);
                state.phase = CannonPhase::Idle;
                state.reenter_cooldown = network.get(cannon_index).map_or(0.0, |c| c.cooldown_secs);
                CannonEvent::Completed { exit_speed }
            } else {
                apply_arc_pose(kin, start, target, apex_y, elapsed / duration, duration);
                state.phase = CannonPhase::InFlight {
                    cannon_index,
                    start,
                    target,
                    apex_y,
                    elapsed,
                    duration,
                };
                CannonEvent::Flying
            }
        }
    }
}

/// Pins the rider inside the muzzle, aimed along the launch tangent, with the
/// charge meter mirroring cannon charge progress.
fn hold_in_muzzle(kin: &mut HoverKinematics, spec: &StarCannonSpec, progress: f32) {
    kin.position = spec.position;
    kin.forward_speed = 0.0;
    kin.vertical_velocity = 0.0;
    kin.roll = 0.0;
    kin.grounded = false;
    kin.charge = progress;
    let (_, vel) = sample_parabolic_arc(spec.position, spec.target_point, spec.arc_apex_y, 0.0);
    if let Some((yaw, pitch)) = yaw_pitch_from_direction(vel) {
        if yaw.is_finite() {
            kin.yaw = yaw;
        }
        kin.pitch = pitch;
    }
}

fn apply_arc_pose(
    kin: &mut HoverKinematics,
    start: Vec3,
    target: Vec3,
    apex_y: f32,
    t: f32,
    duration: f32,
) {
    let (pos, vel_t) = sample_parabolic_arc(start, target, apex_y, t);
    let vel = vel_t / duration.max(1e-3);
    kin.position = pos;
    kin.forward_speed = Vec2::new(vel.x, vel.z).length();
    kin.vertical_velocity = vel.y;
    kin.roll = 0.0;
    kin.grounded = false;
    if let Some((yaw, pitch)) = yaw_pitch_from_direction(vel) {
        if yaw.is_finite() {
            kin.yaw = yaw;
        }
        kin.pitch = pitch;
    }
}

/// Snaps the rider to the landing point and converts arc momentum into a calm glide.
fn finish_flight(
    kin: &mut HoverKinematics,
    start: Vec3,
    target: Vec3,
    apex_y: f32,
    duration: f32,
) -> f32 {
    let (_, vel_t) = sample_parabolic_arc(start, target, apex_y, 1.0);
    let vel = vel_t / duration;
    kin.position = target;
    if let Some((yaw, _)) = yaw_pitch_from_direction(vel)
        && yaw.is_finite()
    {
        kin.yaw = yaw;
    }
    let exit_speed = Vec2::new(vel.x, vel.z)
        .length()
        .clamp(EXIT_SPEED_MIN, EXIT_SPEED_MAX);
    kin.forward_speed = exit_speed;
    kin.vertical_velocity = vel.y.clamp(EXIT_VERTICAL_MIN, EXIT_VERTICAL_MAX);
    kin.pitch = kin.pitch.clamp(EXIT_PITCH_MIN, EXIT_PITCH_MAX);
    kin.roll = 0.0;
    kin.charge = 0.0;
    kin.grounded = false;
    exit_speed
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn single(spec: StarCannonSpec) -> CannonNetwork {
        CannonNetwork {
            cannons: vec![spec],
        }
    }

    fn test_spec() -> StarCannonSpec {
        StarCannonSpec {
            id: "test".into(),
            name: "Test Cannon".into(),
            position: Vec3::new(0.0, 10.0, 0.0),
            target_point: Vec3::new(0.0, 4.0, -300.0),
            capture_radius: 5.0,
            charge_secs: 1.0,
            arc_apex_y: 120.0,
            flight_secs: 4.0,
            cooldown_secs: 2.0,
        }
    }

    fn rider_at(p: Vec3) -> HoverKinematics {
        HoverKinematics::at_spawn(p, 0.0)
    }

    /// Runs until completion; returns (frames charging, frames flying, final event).
    fn run_full(
        kin: &mut HoverKinematics,
        state: &mut CannonFlightState,
        net: &CannonNetwork,
    ) -> (CannonEvent, f32) {
        let mut max_y = f32::MIN;
        for _ in 0..100_000 {
            let ev = step_cannon_flight(kin, state, net, DT);
            max_y = max_y.max(kin.position.y);
            if matches!(ev, CannonEvent::Completed { .. }) {
                return (ev, max_y);
            }
        }
        panic!("flight never completed");
    }

    #[test]
    fn captures_inside_radius_only() {
        let net = single(test_spec());
        let mut state = CannonFlightState::default();
        let far = rider_at(Vec3::new(6.0, 10.0, 0.0));
        assert_eq!(try_enter_cannon(&far, &mut state, &net), None);
        assert!(state.is_idle());
        let near = rider_at(Vec3::new(3.0, 11.0, 0.0));
        assert_eq!(try_enter_cannon(&near, &mut state, &net), Some(0));
        assert!(matches!(
            state.phase,
            CannonPhase::Charging {
                cannon_index: 0,
                ..
            }
        ));
        // Already captured: no double entry.
        assert_eq!(try_enter_cannon(&near, &mut state, &net), None);
    }

    #[test]
    fn picks_nearest_cannon_when_overlapping() {
        let mut b = test_spec();
        b.position = Vec3::new(4.0, 10.0, 0.0);
        let net = CannonNetwork {
            cannons: vec![test_spec(), b],
        };
        let mut state = CannonFlightState::default();
        let kin = rider_at(Vec3::new(3.0, 10.0, 0.0));
        assert_eq!(try_enter_cannon(&kin, &mut state, &net), Some(1));
    }

    #[test]
    fn cooldown_blocks_reentry_then_expires() {
        let net = single(test_spec());
        let mut state = CannonFlightState {
            reenter_cooldown: 0.5,
            ..default()
        };
        let mut kin = rider_at(Vec3::new(0.0, 10.0, 0.0));
        assert_eq!(try_enter_cannon(&kin, &mut state, &net), None);
        let mut entered = None;
        for i in 0..120 {
            if let CannonEvent::Entered(idx) = step_cannon_flight(&mut kin, &mut state, &net, DT) {
                entered = Some((i, idx));
                break;
            }
        }
        let (frame, idx) = entered.expect("should enter after cooldown");
        assert_eq!(idx, 0);
        let waited = (frame + 1) as f32 * DT;
        assert!(waited >= 0.5 - 1e-3, "entered too early after {waited}s");
    }

    #[test]
    fn charge_holds_rider_for_full_duration_before_firing() {
        let spec = test_spec();
        let net = single(spec.clone());
        let mut state = CannonFlightState::default();
        let mut kin = rider_at(Vec3::new(2.0, 9.0, 1.0));
        kin.forward_speed = 40.0;
        assert_eq!(
            step_cannon_flight(&mut kin, &mut state, &net, DT),
            CannonEvent::Entered(0)
        );
        let mut held = 0.0;
        loop {
            let ev = step_cannon_flight(&mut kin, &mut state, &net, DT);
            held += DT;
            if ev == CannonEvent::Fired(0) {
                break;
            }
            assert_eq!(ev, CannonEvent::Flying);
            assert_eq!(kin.position, spec.position);
            assert_eq!(kin.forward_speed, 0.0);
            assert!(kin.charge > 0.0 && kin.charge < 1.0);
            assert!(held < 2.0, "never fired");
        }
        assert!((held - spec.charge_secs).abs() <= DT + 1e-4, "held {held}");
        assert!(matches!(state.phase, CannonPhase::InFlight { .. }));
        assert_eq!(kin.boost_flash, 1.0);
    }

    #[test]
    fn arc_hits_start_apex_and_target_exactly() {
        let start = Vec3::new(-50.0, 12.0, 30.0);
        let target = Vec3::new(200.0, 80.0, -400.0);
        let apex = 230.0;
        let (p0, _) = sample_parabolic_arc(start, target, apex, 0.0);
        let (p1, _) = sample_parabolic_arc(start, target, apex, 1.0);
        assert!(p0.distance(start) < 1e-3);
        assert!(p1.distance(target) < 1e-3);

        let mut peak = f32::MIN;
        let mut peak_t = 0.0;
        for i in 0..=10_000 {
            let t = i as f32 / 10_000.0;
            let (p, _) = sample_parabolic_arc(start, target, apex, t);
            assert!(p.is_finite());
            if p.y > peak {
                peak = p.y;
                peak_t = t;
            }
        }
        assert!((peak - apex).abs() < 0.05, "peak {peak}");
        // Velocity is horizontal (vy = 0) exactly at the peak.
        let (_, v) = sample_parabolic_arc(start, target, apex, peak_t);
        assert!(v.y.abs() < 0.5 * (apex - start.y).abs().max(1.0) * 0.01 + 1.0);
    }

    #[test]
    fn arc_velocity_matches_numerical_derivative() {
        let start = Vec3::new(0.0, 5.0, 0.0);
        let target = Vec3::new(300.0, 40.0, 100.0);
        let apex = 150.0;
        for &t in &[0.1_f32, 0.3, 0.5, 0.7, 0.9] {
            let h = 1e-3;
            let (a, _) = sample_parabolic_arc(start, target, apex, t - h);
            let (b, _) = sample_parabolic_arc(start, target, apex, t + h);
            let numeric = (b - a) / (2.0 * h);
            let (_, analytic) = sample_parabolic_arc(start, target, apex, t);
            assert!(
                numeric.distance(analytic) < 1.0,
                "t={t}: {numeric} vs {analytic}"
            );
        }
    }

    #[test]
    fn arc_handles_low_apex_and_degenerate_inputs() {
        let start = Vec3::new(0.0, 50.0, 0.0);
        let target = Vec3::new(100.0, 20.0, 0.0);
        // Apex below the start is raised to start height: no overshoot above it.
        for i in 0..=100 {
            let (p, v) = sample_parabolic_arc(start, target, 0.0, i as f32 / 100.0);
            assert!(p.is_finite() && v.is_finite());
            assert!(p.y <= 50.0 + 1e-3);
        }
        let (p, v) = sample_parabolic_arc(start, start, start.y, 0.5);
        assert_eq!(p, start);
        assert!(v.is_finite());
        let (p, _) = sample_parabolic_arc(start, target, 80.0, f32::NAN);
        assert_eq!(p, start);
        let (p, _) = sample_parabolic_arc(start, target, 80.0, 7.0);
        assert!(p.distance(target) < 1e-3);
    }

    #[test]
    fn yaw_and_pitch_align_with_flight_tangent() {
        let spec = test_spec();
        let net = single(spec.clone());
        let mut state = CannonFlightState::default();
        let mut kin = rider_at(spec.position);
        let mut checked = 0;
        for _ in 0..10_000 {
            let ev = step_cannon_flight(&mut kin, &mut state, &net, DT);
            if let CannonPhase::InFlight {
                start,
                target,
                apex_y,
                elapsed,
                duration,
                ..
            } = state.phase
            {
                let (_, v) = sample_parabolic_arc(start, target, apex_y, elapsed / duration);
                let dir = v.normalize();
                let rot = kin.transform().rotation;
                let facing = rot * Vec3::NEG_Z;
                assert!(facing.dot(dir) > 0.999, "facing {facing} vs tangent {dir}");
                // forward_speed / vertical_velocity agree with the tangent too.
                let dv = Vec3::new(0.0, kin.vertical_velocity, 0.0)
                    + kin.forward_xz() * kin.forward_speed;
                assert!(dv.normalize().dot(dir) > 0.999);
                checked += 1;
            }
            if matches!(ev, CannonEvent::Completed { .. }) {
                break;
            }
        }
        assert!(checked > 100);
    }

    #[test]
    fn full_flight_reaches_apex_and_lands_on_target() {
        let spec = test_spec();
        let net = single(spec.clone());
        let mut state = CannonFlightState::default();
        let mut kin = rider_at(spec.position);
        let (ev, max_y) = run_full(&mut kin, &mut state, &net);
        assert!(matches!(ev, CannonEvent::Completed { .. }));
        assert_eq!(kin.position, spec.target_point);
        assert!((max_y - spec.arc_apex_y).abs() < 1.0, "max_y {max_y}");
        assert!(state.is_idle());
        assert_eq!(state.reenter_cooldown, spec.cooldown_secs);
    }

    #[test]
    fn flight_duration_matches_spec() {
        let spec = test_spec();
        let net = single(spec.clone());
        let mut state = CannonFlightState::default();
        let mut kin = rider_at(spec.position);
        let mut fired_at = None;
        let mut t = 0.0;
        for _ in 0..10_000 {
            let ev = step_cannon_flight(&mut kin, &mut state, &net, DT);
            t += DT;
            if ev == CannonEvent::Fired(0) {
                fired_at = Some(t);
            }
            if matches!(ev, CannonEvent::Completed { .. }) {
                let flew = t - fired_at.expect("fired before completing");
                assert!((flew - spec.flight_secs).abs() <= DT + 1e-3, "flew {flew}");
                return;
            }
        }
        panic!("never completed");
    }

    #[test]
    fn arrival_hands_back_gliding_momentum() {
        let spec = test_spec();
        let net = single(spec.clone());
        let mut state = CannonFlightState::default();
        let mut kin = rider_at(spec.position);
        let (ev, _) = run_full(&mut kin, &mut state, &net);
        let CannonEvent::Completed { exit_speed } = ev else {
            unreachable!()
        };
        assert!((EXIT_SPEED_MIN..=EXIT_SPEED_MAX).contains(&exit_speed));
        assert_eq!(kin.forward_speed, exit_speed);
        assert!((EXIT_VERTICAL_MIN..=EXIT_VERTICAL_MAX).contains(&kin.vertical_velocity));
        assert!((EXIT_PITCH_MIN..=EXIT_PITCH_MAX).contains(&kin.pitch));
        assert!(!kin.grounded);
        assert_eq!(kin.roll, 0.0);
        // Heading continues toward the direction of travel (-Z here).
        assert!(kin.forward_xz().dot(Vec3::NEG_Z) > 0.99);
        // Immediately after landing the rider is not recaptured, even in a muzzle.
        let mut again = rider_at(spec.position);
        assert_eq!(try_enter_cannon(&again, &mut state, &net), None);
        assert_eq!(
            step_cannon_flight(&mut again, &mut state, &net, DT),
            CannonEvent::None
        );
    }

    #[test]
    fn missing_cannon_resets_to_idle() {
        let net = single(test_spec());
        let mut state = CannonFlightState::default();
        let mut kin = rider_at(Vec3::new(0.0, 10.0, 0.0));
        step_cannon_flight(&mut kin, &mut state, &net, DT);
        let empty = CannonNetwork::default();
        assert_eq!(
            step_cannon_flight(&mut kin, &mut state, &empty, DT),
            CannonEvent::None
        );
        assert!(state.is_idle());
    }

    #[test]
    fn mega_island_has_eight_valid_cross_island_cannons() {
        let net = CannonNetwork::mega_island_defaults();
        assert_eq!(net.cannons.len(), 8);
        let mut ids: Vec<_> = net.cannons.iter().map(|c| c.id.as_str()).collect();
        ids.sort_unstable();
        ids.dedup();
        assert_eq!(ids.len(), 8, "ids must be unique");
        for c in &net.cannons {
            assert!(c.is_valid(), "{} invalid", c.id);
            assert!(!c.name.is_empty());
            for p in [c.position, c.target_point] {
                assert!(Vec2::new(p.x, p.z).length() < 800.0, "{} off-island", c.id);
            }
            let span = Vec2::new(
                c.target_point.x - c.position.x,
                c.target_point.z - c.position.z,
            )
            .length();
            assert!(span > 150.0, "{} is not cross-island ({span} m)", c.id);
            // Landing zones must never sit inside another muzzle.
            for other in &net.cannons {
                assert!(
                    c.target_point.distance(other.position) > other.capture_radius * 3.0,
                    "{} lands in {}",
                    c.id,
                    other.id
                );
            }
            // Every arc stays finite and peaks at its apex.
            let mut peak = f32::MIN;
            for i in 0..=2000 {
                let (p, v) = sample_parabolic_arc(
                    c.position,
                    c.target_point,
                    c.arc_apex_y,
                    i as f32 / 2000.0,
                );
                assert!(p.is_finite() && v.is_finite());
                peak = peak.max(p.y);
            }
            assert!((peak - c.arc_apex_y).abs() < 0.1, "{} peak {peak}", c.id);
        }
    }

    #[test]
    fn every_mega_island_cannon_completes_a_flight() {
        let net = CannonNetwork::mega_island_defaults();
        for (i, c) in net.cannons.iter().enumerate() {
            let mut state = CannonFlightState::default();
            let mut kin = rider_at(c.position);
            assert_eq!(
                step_cannon_flight(&mut kin, &mut state, &net, DT),
                CannonEvent::Entered(i)
            );
            let (ev, _) = run_full(&mut kin, &mut state, &net);
            assert!(matches!(ev, CannonEvent::Completed { exit_speed } if exit_speed.is_finite()));
            assert_eq!(kin.position, c.target_point);
        }
    }
}
