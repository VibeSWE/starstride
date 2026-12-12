//! Air Ride circuit racing: ordered checkpoints, lap timing, standings, and the AI rival brain.
//!
//! Everything here is pure, deterministic simulation math (no rendering, no OS APIs) so it runs
//! identically on native and `wasm32-unknown-unknown` and can be exercised headlessly by
//! `cargo test`.

use std::cmp::Ordering;
use std::f32::consts::{PI, TAU};

use bevy::prelude::*;

use crate::config::{CheckpointSpec, TrackSpec};
use crate::physics::{HoverKinematics, RiderInput};

/// Absolute heading error (radians) above which the AI starts a charge-drift.
pub const DRIFT_ENTRY_ANGLE: f32 = 0.55;
/// Absolute heading error (radians) below which a held charge-drift is released into a boost.
pub const DRIFT_EXIT_ANGLE: f32 = 0.2;
/// Safety cap on how many consecutive frames the AI keeps braking/charging.
const MAX_DRIFT_HOLD_FRAMES: u32 = 90;

/// Converts a `[f32; 3]` spec position into a `Vec3`.
fn checkpoint_pos(checkpoint: &CheckpointSpec) -> Vec3 {
    Vec3::from_array(checkpoint.position)
}

/// Course gates span the full flight path. Jumping over a gate on the
/// prescribed route must not silently invalidate the lap.
pub fn checkpoint_contains(checkpoint: &CheckpointSpec, pos: Vec3) -> bool {
    let center = checkpoint_pos(checkpoint);
    let horizontal = Vec2::new(pos.x - center.x, pos.z - center.z).length();
    horizontal <= checkpoint.radius && pos.y >= center.y - checkpoint.radius
}

/// Wraps an angle into `(-PI, PI]`.
pub fn wrap_angle(angle: f32) -> f32 {
    let wrapped = (angle + PI).rem_euclid(TAU) - PI;
    if wrapped <= -PI {
        wrapped + TAU
    } else {
        wrapped
    }
}

/// Yaw (matching [`HoverKinematics::forward_xz`]) that points from `from` toward `to` on the XZ plane.
pub fn yaw_toward(from: Vec3, to: Vec3) -> f32 {
    let delta = to - from;
    (-delta.x).atan2(-delta.z)
}

/// Ordinal placement label: `1st`, `2nd`, `3rd`, `4th`, ..., `11th`, `12th`, `13th`, `21st`, ...
pub fn placement_label(place: usize) -> String {
    let suffix = match (place % 10, place % 100) {
        (_, 11..=13) => "th",
        (1, _) => "st",
        (2, _) => "nd",
        (3, _) => "rd",
        _ => "th",
    };
    format!("{place}{suffix}")
}

/// Outcome of a single [`RaceProgress::update`] tick.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum RaceEvent {
    None,
    /// The racer passed the (correctly ordered) checkpoint with this index.
    CheckpointReached(usize),
    /// The racer crossed the start/finish gate after visiting every checkpoint in order.
    LapCompleted {
        lap: u32,
        lap_time: f32,
    },
    /// The final lap was completed.
    RaceFinished {
        total_time: f32,
    },
}

/// Per-racer circuit progress and lap timing.
///
/// Checkpoint `0` is the start/finish gate. Racers start the race sitting on it, so the first
/// checkpoint they must reach is `1`; a lap is only completed by returning to checkpoint `0`
/// after visiting `1..n` strictly in order. Skipping or reversing through gates never counts.
#[derive(Component, Debug, Clone)]
pub struct RaceProgress {
    pub checkpoint_count: usize,
    pub total_laps: u32,
    /// 1-based lap currently being driven (stays at `total_laps` once finished).
    pub current_lap: u32,
    pub next_checkpoint: usize,
    pub elapsed_secs: f32,
    pub current_lap_secs: f32,
    pub lap_times: Vec<f32>,
    pub best_lap_secs: Option<f32>,
    pub finished: bool,
}

impl RaceProgress {
    pub fn new(checkpoints: &[CheckpointSpec], total_laps: u32) -> Self {
        Self {
            checkpoint_count: checkpoints.len(),
            total_laps: total_laps.max(1),
            current_lap: 1,
            next_checkpoint: if checkpoints.len() > 1 { 1 } else { 0 },
            elapsed_secs: 0.0,
            current_lap_secs: 0.0,
            lap_times: Vec::new(),
            best_lap_secs: None,
            finished: false,
        }
    }

    pub fn for_track(track: &TrackSpec) -> Self {
        Self::new(&track.checkpoints, track.laps)
    }

    /// Number of fully completed laps.
    pub fn completed_laps(&self) -> u32 {
        self.lap_times.len() as u32
    }

    /// Checkpoints passed in the current lap (excluding the start/finish gate at lap start).
    fn checkpoints_passed_this_lap(&self) -> usize {
        if self.checkpoint_count == 0 {
            0
        } else if self.next_checkpoint == 0 {
            self.checkpoint_count - 1
        } else {
            self.next_checkpoint - 1
        }
    }

    /// Advances a course with radial gates and no painted finish line.
    pub fn update(&mut self, pos: Vec3, checkpoints: &[CheckpointSpec], dt: f32) -> RaceEvent {
        let crossed = checkpoints
            .get(self.next_checkpoint)
            .filter(|g| checkpoint_contains(g, pos))
            .map(|_| 1.);
        self.advance(checkpoints.len(), crossed, dt)
    }

    /// The checkered strip runs across the road at checkpoint zero. Judge
    /// it at the crossing instant, in race direction, including in flight.
    pub fn update_on_track(
        &mut self,
        from: Vec3,
        to: Vec3,
        track: &TrackSpec,
        dt: f32,
    ) -> RaceEvent {
        let Some(gate) = track
            .checkpoints
            .first()
            .filter(|_| self.next_checkpoint == 0)
        else {
            return self.update(to, &track.checkpoints, dt);
        };
        let yaw = track.spawn_yaw_deg.to_radians();
        let forward = Vec2::new(-yaw.sin(), -yaw.cos());
        let center = checkpoint_pos(gate).xz();
        let a = (from.xz() - center).dot(forward);
        let b = (to.xz() - center).dot(forward);
        let crossed = (a < 0. && b >= 0.)
            .then(|| -a / (b - a))
            .filter(|&t| checkpoint_contains(gate, from.lerp(to, t)));
        self.advance(track.checkpoints.len(), crossed, dt)
    }

    fn advance(&mut self, count: usize, crossing: Option<f32>, dt: f32) -> RaceEvent {
        if self.finished || count == 0 {
            return RaceEvent::None;
        }
        let dt = dt.max(0.0);
        let fraction = crossing.unwrap_or(1.);
        self.elapsed_secs += dt * fraction;
        self.current_lap_secs += dt * fraction;
        if crossing.is_none() {
            return RaceEvent::None;
        }
        let index = self.next_checkpoint;
        self.next_checkpoint = (index + 1) % count;
        if index != 0 {
            return RaceEvent::CheckpointReached(index);
        }

        // Crossed the start/finish gate in order: a lap is complete.
        let lap = self.current_lap;
        let lap_time = self.current_lap_secs;
        self.lap_times.push(lap_time);
        self.best_lap_secs = Some(
            self.best_lap_secs
                .map_or(lap_time, |best| best.min(lap_time)),
        );
        self.current_lap_secs = 0.0;

        if lap >= self.total_laps {
            self.finished = true;
            RaceEvent::RaceFinished {
                total_time: self.elapsed_secs,
            }
        } else {
            self.current_lap += 1;
            // Keep the remainder of this tick on the new lap.
            self.current_lap_secs = dt * (1. - fraction);
            self.elapsed_secs += self.current_lap_secs;
            RaceEvent::LapCompleted { lap, lap_time }
        }
    }

    /// Monotonic progress score for ranking: one point per checkpoint passed, plus a fractional
    /// part for how far along the current leg the racer is. Finishers always outrank anyone
    /// still racing, and earlier finishers outrank later ones.
    pub fn progress_score(&self, pos: Vec3, checkpoints: &[CheckpointSpec]) -> f32 {
        let n = checkpoints.len();
        if n == 0 {
            return 0.0;
        }
        let per_lap = n as f32;
        if self.finished {
            return self.total_laps as f32 * per_lap + 1.0 + 1.0 / (1.0 + self.elapsed_secs);
        }

        let next = self.next_checkpoint % n;
        let prev = (next + n - 1) % n;
        let target = checkpoint_pos(&checkpoints[next]).xz();
        let leg_len = checkpoint_pos(&checkpoints[prev])
            .xz()
            .distance(target)
            .max(1e-3);
        let leg_fraction = (1.0 - pos.xz().distance(target) / leg_len).clamp(0.0, 0.999);

        self.completed_laps() as f32 * per_lap
            + self.checkpoints_passed_this_lap() as f32
            + leg_fraction
    }
}

/// Orders racers by progress score (highest first). Returns their ids, leader first.
/// Ties keep the input order (stable sort).
pub fn compute_standings(racers: &[(u32, f32)]) -> Vec<u32> {
    let mut sorted: Vec<(u32, f32)> = racers.to_vec();
    sorted.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(Ordering::Equal));
    sorted.into_iter().map(|(id, _)| id).collect()
}

/// Deterministic AI driver that produces the same [`RiderInput`] a human would.
#[derive(Component, Debug, Clone)]
pub struct AiRivalBrain {
    /// Signed lateral racing-line offset in meters (positive = right of the direct line).
    pub lane_offset: f32,
    /// Whether the AI is currently holding the charge/drift button.
    pub drifting: bool,
    /// Consecutive frames the drift has been held.
    pub drift_frames: u32,
    /// Frame counter driving the low-skill steering wobble.
    pub tick: u32,
    /// Heading error (radians) seen on the most recent call; positive = target is to the right.
    pub last_angle_error: f32,
}

impl AiRivalBrain {
    pub fn new(lane_offset: f32) -> Self {
        Self {
            lane_offset,
            drifting: false,
            drift_frames: 0,
            tick: 0,
            last_angle_error: 0.0,
        }
    }

    /// Spreads rivals across the track: index 0 = center, then alternating right/left lanes.
    pub fn for_rival_slot(slot: usize) -> Self {
        let rank = slot.div_ceil(2) as f32;
        let side = if slot % 2 == 1 { 1.0 } else { -1.0 };
        Self::new(side * rank * 2.5)
    }

    /// Point the AI aims for: the checkpoint center shifted sideways along this rival's lane
    /// (capped to stay well inside the gate), blended toward the following gate when close.
    pub fn aim_point(
        &self,
        from: Vec3,
        checkpoints: &[CheckpointSpec],
        target_index: usize,
    ) -> Vec3 {
        let n = checkpoints.len();
        let target = &checkpoints[target_index % n];
        let center = checkpoint_pos(target);
        let to_target = Vec3::new(center.x - from.x, 0.0, center.z - from.z);
        let dir = to_target.normalize_or_zero();
        let right = Vec3::new(-dir.z, 0.0, dir.x);
        let lane = self
            .lane_offset
            .clamp(-target.radius * 0.45, target.radius * 0.45);
        let mut aim = center + right * lane;

        // Look ahead to the next gate once we're nearly through this one for a smoother line.
        let distance = to_target.length();
        let look_ahead_radius = target.radius * 1.6;
        if n > 1 && distance < look_ahead_radius {
            let following = checkpoint_pos(&checkpoints[(target_index + 1) % n]);
            let blend = (1.0 - distance / look_ahead_radius).clamp(0.0, 1.0) * 0.5;
            aim = aim.lerp(following, blend);
        }
        aim
    }

    /// Produces this frame's input.
    ///
    /// * `target_index` — the checkpoint the racer must reach next (usually
    ///   [`RaceProgress::next_checkpoint`]).
    /// * `skill` — `0.0..=1.0`; higher is tighter steering and less wobble.
    /// * `rubberband_gap` — progress-score gap to the leader (positive = behind). Trailing rivals
    ///   drive sharper, leaders get a little sloppier, keeping the pack together.
    pub fn compute_input(
        &mut self,
        kin: &HoverKinematics,
        checkpoints: &[CheckpointSpec],
        target_index: usize,
        skill: f32,
        rubberband_gap: f32,
    ) -> RiderInput {
        if checkpoints.is_empty() {
            self.drifting = false;
            self.drift_frames = 0;
            return RiderInput::default();
        }

        let aim = self.aim_point(kin.position, checkpoints, target_index);
        self.steer_toward(kin, aim, skill, rubberband_gap)
    }

    pub fn steer_toward(
        &mut self,
        kin: &HoverKinematics,
        aim: Vec3,
        skill: f32,
        rubberband_gap: f32,
    ) -> RiderInput {
        self.tick = self.tick.wrapping_add(1);
        let effective_skill = (skill + rubberband_gap.clamp(-2.0, 2.0) * 0.15).clamp(0.1, 1.0);
        // `yaw -= steer * rate`, so a positive error (desired yaw below current) steers right.
        let angle_error = wrap_angle(kin.yaw - yaw_toward(kin.position, aim));
        self.last_angle_error = angle_error;

        let gain = 1.6 + 2.4 * effective_skill;
        let wobble =
            (self.tick as f32 * 0.09 + self.lane_offset).sin() * (1.0 - effective_skill) * 0.3;
        let steer = (angle_error * gain + wobble).clamp(-1.0, 1.0);

        let mut input = RiderInput { steer, ..default() };

        if !kin.grounded {
            // Glide: nose up while airborne; any held charge is dropped without a boost.
            input.pitch = (0.6 + 0.4 * effective_skill).min(1.0);
            self.drifting = false;
            self.drift_frames = 0;
            return input;
        }

        let abs_error = angle_error.abs();
        if self.drifting {
            let aligned = abs_error < DRIFT_EXIT_ANGLE;
            if aligned || self.drift_frames >= MAX_DRIFT_HOLD_FRAMES {
                self.drifting = false;
                self.drift_frames = 0;
                input.action_just_released = true;
            } else {
                self.drift_frames += 1;
                input.action_held = true;
            }
        } else if abs_error > DRIFT_ENTRY_ANGLE {
            self.drifting = true;
            self.drift_frames = 1;
            input.action_held = true;
        }

        input
    }
}

impl Default for AiRivalBrain {
    fn default() -> Self {
        Self::new(0.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;

    fn square_track() -> Vec<CheckpointSpec> {
        [
            [0.0, 0.0, 0.0],
            [100.0, 0.0, 0.0],
            [100.0, 0.0, 100.0],
            [0.0, 0.0, 100.0],
        ]
        .into_iter()
        .map(|position| CheckpointSpec {
            position,
            radius: 5.0,
        })
        .collect()
    }

    fn at(cps: &[CheckpointSpec], index: usize) -> Vec3 {
        Vec3::from_array(cps[index].position)
    }

    const FAR: Vec3 = Vec3::new(50.0, 0.0, 50.0);

    #[test]
    fn helpers_behave() {
        assert!((wrap_angle(3.0 * PI) - PI).abs() < 1e-4);
        assert!(wrap_angle(-0.5).abs() - 0.5 < 1e-6);
        assert_eq!(placement_label(1), "1st");
        assert_eq!(placement_label(2), "2nd");
        assert_eq!(placement_label(3), "3rd");
        assert_eq!(placement_label(4), "4th");
        assert_eq!(placement_label(11), "11th");
        assert_eq!(placement_label(22), "22nd");
        // yaw_toward agrees with HoverKinematics::forward_xz.
        let kin = HoverKinematics::at_spawn(
            Vec3::ZERO,
            yaw_toward(Vec3::ZERO, Vec3::new(3.0, 0.0, -4.0)),
        );
        assert!(kin.forward_xz().distance(Vec3::new(0.6, 0.0, -0.8)) < 1e-4);
    }

    #[test]
    fn crossing_the_painted_line_counts_once_in_the_right_direction_even_mid_glide() {
        for track in crate::config::GameData::load_embedded().tracks {
            if track.mode.is_open_world() {
                continue;
            }
            let mut race = RaceProgress::for_track(&track);
            race.next_checkpoint = 0;
            let gate = &track.checkpoints[0];
            let line = checkpoint_pos(gate) + Vec3::Y * 15.;
            let yaw = track.spawn_yaw_deg.to_radians();
            let fwd = Vec3::new(-yaw.sin(), 0., -yaw.cos());
            let side = fwd.cross(Vec3::Y) * (gate.radius + 2.);
            for (a, b) in [
                (line - fwd * 9., line - fwd),
                (line + fwd, line - fwd),
                (line + side - fwd, line + side + fwd),
            ] {
                assert_eq!(race.update_on_track(a, b, &track, 0.1), RaceEvent::None);
            }
            assert!(matches!(
                race.update_on_track(line - fwd, line + fwd * 3., &track, 0.1),
                RaceEvent::LapCompleted { lap: 1, .. }
            ));
            assert!((race.lap_times[0] - 0.325).abs() < 0.0001);
            assert!((race.current_lap_secs - 0.075).abs() < 0.0001);
            assert!((race.elapsed_secs - 0.4).abs() < 0.0001);
            assert_eq!(
                race.update_on_track(line - fwd, line + fwd, &track, 0.1),
                RaceEvent::None
            );
            race.current_lap = race.total_laps;
            race.next_checkpoint = 0;
            assert!(matches!(
                race.update_on_track(line - fwd, line + fwd, &track, 0.1),
                RaceEvent::RaceFinished { .. }
            ));
            assert!((race.elapsed_secs - 0.55).abs() < 0.0001);
        }
    }

    #[test]
    fn checkpoints_must_be_hit_in_order() {
        let cps = square_track();
        let mut race = RaceProgress::new(&cps, 3);
        assert_eq!(race.next_checkpoint, 1);

        // Short-cutting straight to gate 2 or back to the finish gate does nothing.
        assert_eq!(race.update(at(&cps, 2), &cps, 0.1), RaceEvent::None);
        assert_eq!(race.update(at(&cps, 3), &cps, 0.1), RaceEvent::None);
        assert_eq!(race.update(at(&cps, 0), &cps, 0.1), RaceEvent::None);
        assert_eq!(race.next_checkpoint, 1);
        assert!(race.lap_times.is_empty());

        assert_eq!(
            race.update(at(&cps, 1), &cps, 0.1),
            RaceEvent::CheckpointReached(1)
        );
        // Lingering inside a passed gate doesn't re-trigger it.
        assert_eq!(race.update(at(&cps, 1), &cps, 0.1), RaceEvent::None);
        // Skipping gate 2 and diving for gate 3 / finish still does nothing.
        assert_eq!(race.update(at(&cps, 3), &cps, 0.1), RaceEvent::None);
        assert_eq!(race.update(at(&cps, 0), &cps, 0.1), RaceEvent::None);
        assert_eq!(race.completed_laps(), 0);

        assert_eq!(
            race.update(at(&cps, 2), &cps, 0.1),
            RaceEvent::CheckpointReached(2)
        );
        assert_eq!(
            race.update(at(&cps, 3), &cps, 0.1),
            RaceEvent::CheckpointReached(3)
        );
        assert!(matches!(
            race.update(at(&cps, 0), &cps, 0.1),
            RaceEvent::LapCompleted { lap: 1, .. }
        ));
        assert_eq!(race.current_lap, 2);
    }

    #[test]
    fn three_laps_complete_and_record_best_lap() {
        let cps = square_track();
        let mut race = RaceProgress::new(&cps, 3);
        let lap_durations = [12.0_f32, 9.0, 10.5];
        let mut events = Vec::new();

        for &duration in &lap_durations {
            // Spend most of the lap away from any gate, then sweep the gates in order.
            race.update(FAR, &cps, duration - 4.0);
            for index in [1, 2, 3, 0] {
                events.push(race.update(at(&cps, index), &cps, 1.0));
            }
        }

        assert!(race.finished);
        assert_eq!(race.completed_laps(), 3);
        assert_eq!(race.current_lap, 3);
        for (recorded, expected) in race.lap_times.iter().zip(lap_durations) {
            assert!(
                (recorded - expected).abs() < 1e-3,
                "{recorded} vs {expected}"
            );
        }
        assert!((race.best_lap_secs.unwrap() - 9.0).abs() < 1e-3);
        assert!(
            matches!(events[3], RaceEvent::LapCompleted { lap: 1, lap_time } if (lap_time - 12.0).abs() < 1e-3)
        );
        assert!(matches!(events[7], RaceEvent::LapCompleted { lap: 2, .. }));
        match events[11] {
            RaceEvent::RaceFinished { total_time } => assert!((total_time - 31.5).abs() < 1e-3),
            other => panic!("expected RaceFinished, got {other:?}"),
        }

        // Finished racers are frozen.
        let frozen = race.elapsed_secs;
        assert_eq!(race.update(at(&cps, 1), &cps, 5.0), RaceEvent::None);
        assert_eq!(race.elapsed_secs, frozen);
    }

    #[test]
    fn progress_score_and_standings_rank_correctly() {
        let cps = square_track();

        let fresh = RaceProgress::new(&cps, 3);
        let mut one_gate = RaceProgress::new(&cps, 3);
        one_gate.update(at(&cps, 1), &cps, 1.0);
        let mut one_lap = one_gate.clone();
        for index in [2, 3, 0] {
            one_lap.update(at(&cps, index), &cps, 1.0);
        }

        // Further along the same leg scores higher.
        let near_start = fresh.progress_score(Vec3::new(10.0, 0.0, 0.0), &cps);
        let mid_leg = fresh.progress_score(Vec3::new(60.0, 0.0, 0.0), &cps);
        assert!(mid_leg > near_start);

        let gate_score = one_gate.progress_score(Vec3::new(100.0, 0.0, 10.0), &cps);
        let lap_score = one_lap.progress_score(Vec3::new(10.0, 0.0, 0.0), &cps);
        assert!(gate_score > mid_leg);
        assert!(lap_score > gate_score);

        let mut early_finisher = RaceProgress::new(&cps, 1);
        let mut late_finisher = RaceProgress::new(&cps, 1);
        for index in [1, 2, 3, 0] {
            early_finisher.update(at(&cps, index), &cps, 5.0);
            late_finisher.update(at(&cps, index), &cps, 8.0);
        }
        let early = early_finisher.progress_score(Vec3::ZERO, &cps);
        let late = late_finisher.progress_score(Vec3::ZERO, &cps);
        assert!(early > late);

        let standings = compute_standings(&[
            (10, near_start),
            (20, late),
            (30, lap_score),
            (40, early),
            (50, gate_score),
        ]);
        assert_eq!(standings, vec![40, 20, 30, 50, 10]);
        assert_eq!(compute_standings(&[(1, 2.0), (2, 2.0)]), vec![1, 2]);
        assert!(compute_standings(&[]).is_empty());
    }

    #[test]
    fn ai_drifts_on_sharp_turns_and_releases_when_aligned() {
        let cps = square_track();
        let mut brain = AiRivalBrain::new(0.0);
        // Facing +z (yaw = PI) while the target sits on +x: a hard 90 degree turn.
        let mut kin = HoverKinematics::at_spawn(Vec3::ZERO, PI);
        let input = brain.compute_input(&kin, &cps, 1, 1.0, 0.0);
        assert!(input.action_held && !input.action_just_released);
        assert!(input.steer.abs() > 0.5);

        // Nose now lines up with the straightaway: release into a boost.
        kin.yaw = yaw_toward(kin.position, at(&cps, 1));
        let input = brain.compute_input(&kin, &cps, 1, 1.0, 0.0);
        assert!(!input.action_held && input.action_just_released);
        assert!(input.steer.abs() < 0.2);

        // Already aligned: just cruise.
        let input = brain.compute_input(&kin, &cps, 1, 1.0, 0.0);
        assert!(!input.action_held && !input.action_just_released);
    }

    #[test]
    fn ai_steers_toward_target_side_and_glides_when_airborne() {
        let cps = square_track();
        let mut brain = AiRivalBrain::new(0.0);
        // Facing -z (yaw 0); target at +x is to the right, so steer must be positive.
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, 0.0, 20.0), 0.0);
        kin.position = Vec3::new(50.0, 0.0, 20.0);
        let right = brain.compute_input(&kin, &cps, 2, 1.0, 0.0);
        let mut brain = AiRivalBrain::new(0.0);
        kin.position = Vec3::new(150.0, 0.0, 20.0);
        let left = brain.compute_input(&kin, &cps, 2, 1.0, 0.0);
        assert!(right.steer > 0.0 && left.steer < 0.0, "{right:?} {left:?}");

        kin.grounded = false;
        let air = brain.compute_input(&kin, &cps, 2, 1.0, 0.0);
        assert!(air.pitch > 0.0);
        assert!(!air.action_held);
    }

    #[test]
    fn rival_lanes_spread_aim_points() {
        let cps = square_track();
        let from = Vec3::new(50.0, 0.0, -40.0);
        let aims: Vec<Vec3> = (0..3)
            .map(|slot| AiRivalBrain::for_rival_slot(slot).aim_point(from, &cps, 2))
            .collect();
        assert!(aims[0].distance(aims[1]) > 1.0);
        assert!(aims[1].distance(aims[2]) > 1.0);
        for aim in aims {
            // Every lane still targets a point inside the gate.
            assert!(Vec2::new(aim.x - 100.0, aim.z - 100.0).length() < 5.0);
        }
    }

    /// Drives one AI rival around Sky Meadow's real checkpoints with the real hover physics.
    fn simulate_sky_meadow_lap(slot: usize, skill: f32) -> (RaceProgress, Vec<RaceEvent>, usize) {
        let data = GameData::load_embedded();
        let track = data.track_by_id("sky_meadow").expect("sky_meadow track");
        let spec = data.active_machine();
        let mut kin = HoverKinematics::at_spawn(
            Vec3::from_array(track.spawn),
            track.spawn_yaw_deg.to_radians(),
        );
        let mut race = RaceProgress::new(&track.checkpoints, 1);
        let mut brain = AiRivalBrain::for_rival_slot(slot);
        let dt = 1.0 / 60.0;
        let mut events = Vec::new();
        let mut drift_frames = 0;

        for _ in 0..(60 * 90) {
            let input =
                brain.compute_input(&kin, &track.checkpoints, race.next_checkpoint, skill, 0.0);
            if input.action_held {
                drift_frames += 1;
            }
            kin.step(input, spec, 0.0, dt);
            let event = race.update(kin.position, &track.checkpoints, dt);
            if event != RaceEvent::None {
                events.push(event);
            }
            if race.finished {
                break;
            }
        }
        (race, events, drift_frames)
    }

    #[test]
    fn ai_rival_completes_a_full_lap_of_sky_meadow() {
        for slot in 0..4 {
            let (race, events, drift_frames) = simulate_sky_meadow_lap(slot, 0.8);
            assert!(
                drift_frames > 0,
                "slot {slot} never charge-drifted a corner"
            );
            assert!(race.finished, "slot {slot} never finished: {race:?}");
            let expected: Vec<RaceEvent> = (1..6).map(RaceEvent::CheckpointReached).collect();
            assert_eq!(&events[..5], expected.as_slice(), "slot {slot}");
            assert!(matches!(events[5], RaceEvent::RaceFinished { .. }));
            let lap = race.best_lap_secs.unwrap();
            assert!(lap > 5.0 && lap < 60.0, "slot {slot} lap {lap}");
        }
    }

    #[test]
    fn low_skill_rival_still_finishes() {
        let (race, _, _) = simulate_sky_meadow_lap(1, 0.0);
        assert!(race.finished, "{race:?}");
    }
}
