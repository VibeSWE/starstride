//! Grind rail physics & spline attachment.
//!
//! Pure, deterministic, WASM-safe simulation: rails are polylines from
//! [`RailSpec`] data, racers snap onto the nearest rail point, slide along it
//! with automatic acceleration, and pop off (jump, hard steer, or endpoint
//! launch) with a short re-attach cooldown. No rendering or OS APIs.

use bevy::prelude::*;

use crate::config::{MachineSpec, RailSpec};
use crate::physics::{HoverKinematics, RiderInput};

/// Minimum speed (units/s) a racer grinds at, so rails always feel brisk.
pub const MIN_GRIND_SPEED: f32 = 24.0;
/// Automatic rail acceleration (units/s²).
pub const RAIL_ACCELERATION: f32 = 14.0;
/// Rail speed cap as a multiple of the machine's `max_speed`.
pub const RAIL_SPEED_CAP_MULT: f32 = 1.2;
/// How strongly slope affects rail speed (fraction of machine gravity).
pub const RAIL_SLOPE_FACTOR: f32 = 0.35;
/// Height above the rail centre line where the machine rides.
pub const RAIL_RIDE_HEIGHT: f32 = 0.35;
/// Upward hop velocity when jumping off mid-rail.
pub const JUMP_OFF_HOP_VELOCITY: f32 = 9.0;
/// Upward pop velocity when launching off a rail endpoint.
pub const END_LAUNCH_POP_VELOCITY: f32 = 5.0;
/// Seconds before a racer may re-attach to any rail after leaving one.
pub const REATTACH_COOLDOWN: f32 = 0.45;
/// Steering magnitude that counts as "steering hard off" the rail.
pub const HARD_STEER_THRESHOLD: f32 = 0.95;
/// Sideways speed fraction added when steering hard off a rail.
pub const STEER_OFF_LATERAL_FRACTION: f32 = 0.25;
/// Default snap radius for gameplay systems.
pub const DEFAULT_SNAP_RADIUS: f32 = 2.5;

/// One precomputed polyline grind rail.
#[derive(Debug, Clone, Default)]
pub struct GrindRail {
    pub id: String,
    /// Polyline vertices (consecutive duplicates removed).
    pub points: Vec<Vec3>,
    /// Length of segment `i` (`points[i]` → `points[i + 1]`).
    pub segment_lengths: Vec<f32>,
    /// Arc-length distance from the rail start to `points[i]`.
    pub cumulative: Vec<f32>,
    /// Unit tangent of segment `i`.
    pub tangents: Vec<Vec3>,
    /// Total arc length.
    pub length: f32,
}

impl GrindRail {
    pub fn from_spec(spec: &RailSpec) -> Self {
        let mut points: Vec<Vec3> = Vec::with_capacity(spec.points.len());
        for p in &spec.points {
            let v = Vec3::from_array(*p);
            if !v.is_finite() {
                continue;
            }
            if points
                .last()
                .is_none_or(|last: &Vec3| last.distance_squared(v) > 1e-8)
            {
                points.push(v);
            }
        }

        let mut segment_lengths = Vec::new();
        let mut tangents = Vec::new();
        let mut cumulative = vec![0.0; points.len()];
        let mut length = 0.0;
        for i in 0..points.len().saturating_sub(1) {
            let delta = points[i + 1] - points[i];
            let seg_len = delta.length();
            segment_lengths.push(seg_len);
            tangents.push(delta / seg_len);
            length += seg_len;
            cumulative[i + 1] = length;
        }

        Self {
            id: spec.id.clone(),
            points,
            segment_lengths,
            cumulative,
            tangents,
            length,
        }
    }

    /// A rail needs at least one non-degenerate segment to be grindable.
    pub fn is_valid(&self) -> bool {
        !self.tangents.is_empty() && self.length > 0.0
    }

    fn segment_at(&self, distance: f32) -> (usize, f32) {
        let last = self.tangents.len() - 1;
        let idx = match self
            .cumulative
            .partition_point(|&c| c <= distance)
            .checked_sub(1)
        {
            Some(i) => i.min(last),
            None => 0,
        };
        let u = ((distance - self.cumulative[idx]) / self.segment_lengths[idx]).clamp(0.0, 1.0);
        (idx, u)
    }

    /// Position and smoothed unit tangent at `distance` (clamped to the rail).
    ///
    /// Tangents are blended across polyline joints so heading changes are
    /// continuous rather than snapping at each vertex.
    pub fn sample(&self, distance: f32) -> (Vec3, Vec3) {
        if !self.is_valid() {
            let p = self.points.first().copied().unwrap_or(Vec3::ZERO);
            return (p, Vec3::NEG_Z);
        }
        let d = if distance.is_finite() {
            distance.clamp(0.0, self.length)
        } else {
            0.0
        };
        let (i, u) = self.segment_at(d);
        let pos = self.points[i].lerp(self.points[i + 1], u);

        let here = self.tangents[i];
        let tangent = if u > 0.5 && i + 1 < self.tangents.len() {
            let joint = (here + self.tangents[i + 1]).normalize_or(here);
            here.lerp(joint, (u - 0.5) * 2.0)
        } else if u < 0.5 && i > 0 {
            let joint = (self.tangents[i - 1] + here).normalize_or(here);
            joint.lerp(here, u * 2.0)
        } else {
            here
        };
        (pos, tangent.normalize_or(here))
    }

    /// Closest point on the rail to `point`: `(distance_along, world_distance)`.
    pub fn closest_point(&self, point: Vec3) -> Option<(f32, f32)> {
        if !self.is_valid() {
            return None;
        }
        let mut best: Option<(f32, f32)> = None;
        for i in 0..self.tangents.len() {
            let a = self.points[i];
            let t = (point - a)
                .dot(self.tangents[i])
                .clamp(0.0, self.segment_lengths[i]);
            let proj = a + self.tangents[i] * t;
            let dist = proj.distance(point);
            if best.is_none_or(|(_, bd)| dist < bd) {
                best = Some((self.cumulative[i] + t, dist));
            }
        }
        best
    }
}

/// All grind rails on the active track.
#[derive(Resource, Debug, Clone, Default)]
pub struct RailNetwork {
    pub rails: Vec<GrindRail>,
}

impl RailNetwork {
    /// Builds a network; rail indices match `specs` indices (invalid rails are
    /// kept but never attachable).
    pub fn from_specs(specs: &[RailSpec]) -> Self {
        Self {
            rails: specs.iter().map(GrindRail::from_spec).collect(),
        }
    }

    /// Match the six Catmull-Rom spans per control interval exported by
    /// MeshBuilder::add_tube_spline. Do this once at map load so attachment,
    /// motion and the spatial index all use the visible centerline.
    pub fn from_circuit_curves(specs: &[RailSpec]) -> Self {
        const STEPS: usize = 6;
        let rails = specs
            .iter()
            .map(|spec| {
                let pts = &spec.points;
                if pts.len() < 3 {
                    return GrindRail::from_spec(spec);
                }
                let last = pts.len() - 1;
                let mut points = Vec::with_capacity(last * STEPS + 1);
                for i in 0..last {
                    let [a, b, c, d] = [i.saturating_sub(1), i, i + 1, (i + 2).min(last)]
                        .map(|j| Vec3::from_array(pts[j]));
                    for step in 0..STEPS {
                        let t = step as f32 / STEPS as f32;
                        let p = b + 0.5
                            * t
                            * ((c - a)
                                + t * ((2. * a - 5. * b + 4. * c - d)
                                    + t * (3. * (b - c) + d - a)));
                        points.push(p.to_array());
                    }
                }
                points.push(pts[last]);
                GrindRail::from_spec(&RailSpec {
                    id: spec.id.clone(),
                    points,
                })
            })
            .collect();
        Self { rails }
    }

    pub fn rail_length(&self, rail_index: usize) -> f32 {
        self.rails.get(rail_index).map_or(0.0, |r| r.length)
    }

    /// Position and unit tangent at `distance` along a rail (clamped to ends).
    /// Unknown indices return `(Vec3::ZERO, Vec3::NEG_Z)`.
    pub fn sample_point_and_tangent(&self, rail_index: usize, distance: f32) -> (Vec3, Vec3) {
        self.rails
            .get(rail_index)
            .map_or((Vec3::ZERO, Vec3::NEG_Z), |r| r.sample(distance))
    }

    /// Nearest grindable rail point: `(rail_index, distance_along, world_distance)`.
    pub fn nearest(&self, point: Vec3) -> Option<(usize, f32, f32)> {
        self.rails
            .iter()
            .enumerate()
            .filter_map(|(i, r)| r.closest_point(point).map(|(d, w)| (i, d, w)))
            .min_by(|a, b| a.2.total_cmp(&b.2))
    }
}

/// An in-progress grind.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ActiveGrind {
    pub rail_index: usize,
    /// Arc-length distance from the rail start.
    pub distance: f32,
    /// `+1.0` travels toward the rail end, `-1.0` toward the start.
    pub direction: f32,
    /// Speed along the rail (units/s, always positive).
    pub speed: f32,
    /// `0..=1` visual spark strength.
    pub spark_intensity: f32,
}

/// Per-racer grind state.
#[derive(Component, Debug, Clone, Default)]
pub struct RailGrindState {
    pub active_rail: Option<ActiveGrind>,
    pub reattach_cooldown: f32,
}

impl RailGrindState {
    pub fn is_grinding(&self) -> bool {
        self.active_rail.is_some()
    }
}

/// Result of one [`step_rail_grind`] tick.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum RailStepOutcome {
    NotGrinding,
    Grinding { spark_intensity: f32 },
    JumpedOff,
    ExitedEnd,
}

/// 3D heading of the racer from yaw/pitch (matches `HoverKinematics::transform`).
fn heading(kin: &HoverKinematics) -> Vec3 {
    let (sy, cy) = kin.yaw.sin_cos();
    let (sp, cp) = kin.pitch.sin_cos();
    Vec3::new(-sy * cp, sp, -cy * cp)
}

/// Writes yaw/pitch so the racer faces `dir` (unit vector).
fn face_direction(kin: &mut HoverKinematics, dir: Vec3) {
    let horizontal = Vec2::new(dir.x, dir.z).length();
    if horizontal > 1e-5 {
        kin.yaw = (-dir.x).atan2(-dir.z);
    }
    kin.pitch = dir.y.clamp(-1.0, 1.0).asin();
}

fn rail_speed_cap(spec: &MachineSpec) -> f32 {
    (spec.max_speed * RAIL_SPEED_CAP_MULT).max(MIN_GRIND_SPEED)
}

fn release(state: &mut RailGrindState, kin: &mut HoverKinematics) {
    state.active_rail = None;
    state.reattach_cooldown = REATTACH_COOLDOWN;
    kin.grounded = false;
    kin.roll = 0.0;
}

/// Snaps the racer onto the nearest rail within `snap_radius`.
///
/// Fails while already grinding or while `reattach_cooldown > 0`. Direction is
/// chosen by the dot product of the rail tangent with the racer's heading, and
/// speed is at least [`MIN_GRIND_SPEED`].
pub fn try_attach_rail(
    kin: &HoverKinematics,
    state: &mut RailGrindState,
    network: &RailNetwork,
    snap_radius: f32,
) -> bool {
    if state.is_grinding()
        || state.reattach_cooldown > 0.0
        || snap_radius.is_nan()
        || snap_radius <= 0.0
    {
        return false;
    }
    let probe = kin.position - Vec3::Y * RAIL_RIDE_HEIGHT;
    let Some((rail_index, distance, world_dist)) = network.nearest(probe) else {
        return false;
    };
    if world_dist > snap_radius {
        return false;
    }
    let (_, tangent) = network.sample_point_and_tangent(rail_index, distance);
    let direction = if tangent.dot(heading(kin)) >= 0.0 {
        1.0
    } else {
        -1.0
    };

    state.active_rail = Some(ActiveGrind {
        rail_index,
        distance,
        direction,
        speed: kin.forward_speed.abs().max(MIN_GRIND_SPEED),
        spark_intensity: 1.0,
    });
    true
}

/// Advances the racer along its rail (or ticks the re-attach cooldown when not
/// grinding). Call once per frame before the regular hover step; skip the hover
/// step while the outcome is `Grinding`.
pub fn step_rail_grind(
    kin: &mut HoverKinematics,
    state: &mut RailGrindState,
    network: &RailNetwork,
    input: RiderInput,
    spec: &MachineSpec,
    dt: f32,
) -> RailStepOutcome {
    let dt = if dt.is_finite() {
        dt.clamp(0.0, 0.05)
    } else {
        0.0
    };

    let Some(mut grind) = state.active_rail else {
        state.reattach_cooldown = (state.reattach_cooldown - dt).max(0.0);
        return RailStepOutcome::NotGrinding;
    };

    let Some(rail) = network.rails.get(grind.rail_index).filter(|r| r.is_valid()) else {
        release(state, kin);
        return RailStepOutcome::JumpedOff;
    };

    let (_, current_tangent) = rail.sample(grind.distance);
    let travel = current_tangent * grind.direction;

    // Jump off: release the action button, or steer hard off the rail.
    let steer = input.steer.clamp(-1.0, 1.0);
    if input.action_just_released || steer.abs() >= HARD_STEER_THRESHOLD {
        face_direction(kin, travel);
        kin.pitch = 0.0;
        kin.forward_speed = grind.speed;
        kin.vertical_velocity = JUMP_OFF_HOP_VELOCITY;
        if steer.abs() >= HARD_STEER_THRESHOLD && !input.action_just_released {
            // Nudge sideways in the steer direction (+steer = right).
            let right = travel.cross(Vec3::Y).normalize_or_zero();
            kin.position += right * steer.signum() * grind.speed * STEER_OFF_LATERAL_FRACTION * dt;
            kin.yaw -= steer.signum() * 0.25;
        }
        kin.position.y += 0.1;
        release(state, kin);
        return RailStepOutcome::JumpedOff;
    }

    // Automatic rail acceleration plus a gentle slope influence.
    let slope = travel.y;
    grind.speed = (grind.speed
        + (RAIL_ACCELERATION - slope * spec.gravity * RAIL_SLOPE_FACTOR) * dt)
        .clamp(MIN_GRIND_SPEED, rail_speed_cap(spec));
    grind.distance += grind.direction * grind.speed * dt;

    let reached_end = grind.distance >= rail.length || grind.distance <= 0.0;
    let (pos, tangent) = rail.sample(grind.distance);
    let travel = tangent * grind.direction;

    kin.position = pos + Vec3::Y * RAIL_RIDE_HEIGHT;
    face_direction(kin, travel);
    kin.forward_speed = grind.speed;
    kin.charge = 0.0;

    if reached_end {
        // Launch forward along the exit tangent with momentum + a small pop.
        kin.forward_speed = grind.speed * Vec2::new(travel.x, travel.z).length().max(0.5);
        kin.vertical_velocity = travel.y.max(0.0) * grind.speed + END_LAUNCH_POP_VELOCITY;
        kin.pitch = 0.0;
        kin.boost_flash = kin.boost_flash.max(0.5);
        release(state, kin);
        return RailStepOutcome::ExitedEnd;
    }

    kin.vertical_velocity = 0.0;
    kin.grounded = false;
    let target_roll = -steer * 0.2;
    kin.roll += (target_roll - kin.roll) * (dt * 10.0).min(1.0);

    let speed_ratio = (grind.speed / rail_speed_cap(spec)).clamp(0.0, 1.0);
    grind.spark_intensity = (0.4 + 0.6 * speed_ratio).clamp(0.0, 1.0);
    state.active_rail = Some(grind);
    RailStepOutcome::Grinding {
        spark_intensity: grind.spark_intensity,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;

    const DT: f32 = 1.0 / 60.0;

    fn straight_network() -> RailNetwork {
        // Flat rail running toward -Z (yaw 0 heading).
        RailNetwork::from_specs(&[RailSpec {
            id: "test_straight".into(),
            points: vec![[0.0, 2.0, 0.0], [0.0, 2.0, -20.0], [0.0, 2.0, -40.0]],
        }])
    }

    fn spec() -> MachineSpec {
        GameData::load_embedded().active_machine().clone()
    }

    fn kin_at(pos: Vec3, yaw: f32, speed: f32) -> HoverKinematics {
        let mut kin = HoverKinematics::at_spawn(pos, yaw);
        kin.forward_speed = speed;
        kin
    }

    #[test]
    fn circuit_grind_follows_the_exported_curve_between_supports() {
        let net = RailNetwork::from_circuit_curves(&[RailSpec {
            id: "turn".into(),
            points: vec![[0., 2., 0.], [10., 2., 0.], [10., 2., 10.]],
        }]);
        let rail = &net.rails[0];
        // Midpoint of the first exported span bows outside the straight chord.
        let p = Vec3::new(5., 2., -0.625);
        let (index, d, dist) = net.nearest(p).unwrap();
        assert!(dist < 1e-5);
        assert!(net.sample_point_and_tangent(index, d).0.distance(p) < 1e-5);
        assert_eq!(rail.points.len(), 13);
        assert_eq!(rail.points[6], Vec3::new(10., 2., 0.));
        assert!(rail.length > 20.);
    }

    #[test]
    fn network_precomputes_lengths_and_tangents() {
        let net = straight_network();
        let rail = &net.rails[0];
        assert_eq!(rail.segment_lengths, vec![20.0, 20.0]);
        assert_eq!(rail.cumulative, vec![0.0, 20.0, 40.0]);
        assert!((rail.length - 40.0).abs() < 1e-5);
        assert!(
            rail.tangents
                .iter()
                .all(|t| t.abs_diff_eq(Vec3::NEG_Z, 1e-5))
        );
    }

    #[test]
    fn sampling_interpolates_and_clamps() {
        let net = straight_network();
        let (mid, t) = net.sample_point_and_tangent(0, 10.0);
        assert!(mid.abs_diff_eq(Vec3::new(0.0, 2.0, -10.0), 1e-4));
        assert!(t.abs_diff_eq(Vec3::NEG_Z, 1e-4));
        let (start, _) = net.sample_point_and_tangent(0, -5.0);
        assert!(start.abs_diff_eq(Vec3::new(0.0, 2.0, 0.0), 1e-4));
        let (end, _) = net.sample_point_and_tangent(0, 999.0);
        assert!(end.abs_diff_eq(Vec3::new(0.0, 2.0, -40.0), 1e-4));
        assert_eq!(
            net.sample_point_and_tangent(7, 1.0),
            (Vec3::ZERO, Vec3::NEG_Z)
        );
    }

    #[test]
    fn tangent_is_continuous_across_corners() {
        let net = RailNetwork::from_specs(&[RailSpec {
            id: "corner".into(),
            points: vec![[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 0.0, 10.0]],
        }]);
        let (_, before) = net.sample_point_and_tangent(0, 9.999);
        let (_, after) = net.sample_point_and_tangent(0, 10.001);
        assert!(before.distance(after) < 0.01);
        assert!((before.length() - 1.0).abs() < 1e-4);
    }

    #[test]
    fn degenerate_rails_are_ignored() {
        let net = RailNetwork::from_specs(&[RailSpec {
            id: "dot".into(),
            points: vec![[1.0, 1.0, 1.0], [1.0, 1.0, 1.0]],
        }]);
        assert!(!net.rails[0].is_valid());
        let kin = kin_at(Vec3::new(1.0, 1.0, 1.0), 0.0, 30.0);
        let mut state = RailGrindState::default();
        assert!(!try_attach_rail(&kin, &mut state, &net, 5.0));
    }

    #[test]
    fn attaches_forward_when_heading_matches_rail() {
        let net = straight_network();
        let kin = kin_at(Vec3::new(0.5, 2.4, -5.0), 0.0, 10.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
        let g = state.active_rail.unwrap();
        assert_eq!(g.direction, 1.0);
        assert!((g.distance - 5.0).abs() < 1e-3);
        assert!(g.speed >= MIN_GRIND_SPEED, "minimum grind speed guaranteed");
        assert!(state.is_grinding());
    }

    #[test]
    fn attaches_reverse_when_heading_opposes_rail() {
        let net = straight_network();
        let kin = kin_at(Vec3::new(0.0, 2.3, -30.0), std::f32::consts::PI, 40.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
        let g = state.active_rail.unwrap();
        assert_eq!(g.direction, -1.0);
        assert!((g.speed - 40.0).abs() < 1e-4, "keeps faster entry speed");
    }

    #[test]
    fn does_not_attach_out_of_range() {
        let net = straight_network();
        let kin = kin_at(Vec3::new(10.0, 2.0, -5.0), 0.0, 30.0);
        let mut state = RailGrindState::default();
        assert!(!try_attach_rail(
            &kin,
            &mut state,
            &net,
            DEFAULT_SNAP_RADIUS
        ));
    }

    #[test]
    fn grinding_gains_speed_and_aligns_racer() {
        let net = straight_network();
        let spec = spec();
        let mut kin = kin_at(Vec3::new(0.0, 2.3, -1.0), 0.3, 0.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
        let start_speed = state.active_rail.unwrap().speed;
        let start_dist = state.active_rail.unwrap().distance;

        for _ in 0..30 {
            let out = step_rail_grind(&mut kin, &mut state, &net, RiderInput::default(), &spec, DT);
            assert!(
                matches!(out, RailStepOutcome::Grinding { spark_intensity } if spark_intensity > 0.0)
            );
        }
        let g = state.active_rail.unwrap();
        assert!(g.speed > start_speed, "rail accelerates the racer");
        assert!(g.distance > start_dist);
        assert!((kin.forward_speed - g.speed).abs() < 1e-4);
        assert!(kin.yaw.abs() < 1e-4, "yaw aligned to rail (-Z)");
        assert!(kin.pitch.abs() < 1e-4);
        assert!(kin.position.x.abs() < 1e-4);
        assert!((kin.position.y - (2.0 + RAIL_RIDE_HEIGHT)).abs() < 1e-4);
    }

    #[test]
    fn jump_off_mid_rail_sets_cooldown_and_blocks_resnap() {
        let net = straight_network();
        let spec = spec();
        let mut kin = kin_at(Vec3::new(0.0, 2.3, -2.0), 0.0, 30.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
        step_rail_grind(&mut kin, &mut state, &net, RiderInput::default(), &spec, DT);

        let jump = RiderInput {
            action_just_released: true,
            ..default()
        };
        let out = step_rail_grind(&mut kin, &mut state, &net, jump, &spec, DT);
        assert_eq!(out, RailStepOutcome::JumpedOff);
        assert!(!state.is_grinding());
        assert!(kin.vertical_velocity > 0.0 && !kin.grounded);
        assert!((state.reattach_cooldown - REATTACH_COOLDOWN).abs() < 1e-6);

        // Still on top of the rail, but cooldown prevents an instant re-snap.
        assert!(!try_attach_rail(
            &kin,
            &mut state,
            &net,
            DEFAULT_SNAP_RADIUS
        ));

        // Cooldown ticks down via step_rail_grind while not grinding.
        let mut t = 0.0;
        while t < REATTACH_COOLDOWN + 0.05 {
            let out = step_rail_grind(&mut kin, &mut state, &net, RiderInput::default(), &spec, DT);
            assert_eq!(out, RailStepOutcome::NotGrinding);
            t += DT;
        }
        assert_eq!(state.reattach_cooldown, 0.0);
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
    }

    #[test]
    fn hard_steer_pops_off_rail() {
        let net = straight_network();
        let spec = spec();
        let mut kin = kin_at(Vec3::new(0.0, 2.3, -2.0), 0.0, 30.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
        let steer = RiderInput {
            steer: 1.0,
            ..default()
        };
        let out = step_rail_grind(&mut kin, &mut state, &net, steer, &spec, DT);
        assert_eq!(out, RailStepOutcome::JumpedOff);
        assert!(kin.position.x > 0.0, "nudged to the right");
        assert!(state.reattach_cooldown > 0.0);
    }

    #[test]
    fn reaching_end_launches_along_exit_tangent() {
        let net = straight_network();
        let spec = spec();
        let mut kin = kin_at(Vec3::new(0.0, 2.3, -35.0), 0.0, 30.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));

        let mut outcome = RailStepOutcome::NotGrinding;
        let mut last_speed = 0.0;
        for _ in 0..120 {
            if let Some(g) = state.active_rail {
                last_speed = g.speed;
            }
            outcome = step_rail_grind(&mut kin, &mut state, &net, RiderInput::default(), &spec, DT);
            if outcome == RailStepOutcome::ExitedEnd {
                break;
            }
        }
        assert_eq!(outcome, RailStepOutcome::ExitedEnd);
        assert!(!state.is_grinding());
        assert!(state.reattach_cooldown > 0.0);
        assert!(kin.forward_speed >= last_speed, "momentum preserved");
        assert!(kin.vertical_velocity >= END_LAUNCH_POP_VELOCITY - 1e-4);
        assert!(!kin.grounded);
        assert!(kin.yaw.abs() < 1e-4);
        assert!(kin.position.z <= -40.0 + 1e-3);
    }

    #[test]
    fn reverse_grind_exits_at_rail_start() {
        let net = straight_network();
        let spec = spec();
        let mut kin = kin_at(Vec3::new(0.0, 2.3, -4.0), std::f32::consts::PI, 30.0);
        let mut state = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut state, &net, DEFAULT_SNAP_RADIUS));
        let mut outcome = RailStepOutcome::NotGrinding;
        for _ in 0..60 {
            outcome = step_rail_grind(&mut kin, &mut state, &net, RiderInput::default(), &spec, DT);
            if outcome == RailStepOutcome::ExitedEnd {
                break;
            }
        }
        assert_eq!(outcome, RailStepOutcome::ExitedEnd);
        // Exiting toward +Z means facing yaw = ±PI.
        assert!(kin.forward_xz().abs_diff_eq(Vec3::Z, 1e-4));
    }
}
