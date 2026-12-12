//! Three live AI rivals for Air Ride circuits and the City Trial Mega Island.
//!
//! Rivals are (re)spawned on a clean staggered grid whenever the active track
//! changes or a session reset is requested, driven every frame in
//! [`StarstrideSet::Physics`] with the same kinematics the player uses, and
//! ranked against the player into [`LiveStandings`] for the HUD and Results.
//!
//! Everything here is WASM-safe: no OS APIs, deterministic pure helpers.

use std::f32::consts::TAU;

use bevy::prelude::*;

use super::animator::RivalPart;
use super::app_state::{AppState, MatchSummary, PendingSessionReset, PodiumEntry, SessionStats};
use super::bumps::BumpMotion;
use super::driving::{DrivePose, Driving};
use super::menu::format_race_time;
use super::model;
use super::racer::PlayerRacer;
use super::schedule::StarstrideSet;
use super::world::{CourseContact, CourseSurfaces};
use crate::config::GameData;
use crate::mechanics::{
    circuit::Circuit,
    drift::{DriftPhysicsState, step_air_ride_drift},
    flight::{FlightState, step_finite_flight},
    racing::{AiRivalBrain, RaceProgress, compute_standings, wrap_angle, yaw_toward},
    terrain::{TerrainField, slope_alignment_quat},
    wall_collision::{
        DynamicSolidVolumes, SUPPORT_STEP_TOLERANCE, WorldCollisionMap,
        resolve_wall_collisions_swept_with,
    },
};
use crate::physics::{HoverKinematics, RiderInput};
use crate::world_interact::mega_terrain::{ISLAND_RADIUS, MegaTerrainField};

/// Number of AI rivals sharing the course with the player.
pub const RIVAL_COUNT: usize = 3;

/// Lateral spacing between the two grid columns (m).
pub const GRID_LANE_SPACING: f32 = 5.0;
/// Longitudinal spacing between grid rows (m).
pub const GRID_ROW_SPACING: f32 = 8.0;
/// Extra stagger applied to the right-hand column (m).
pub const GRID_STAGGER: f32 = 3.0;

/// Center-to-center distance at which two riders bump (m).
pub const BUMP_RADIUS: f32 = 2.4;
/// Minimum delay between two bump cues from the same rival (s).
pub const BUMP_COOLDOWN: f32 = 0.35;
/// Collision radius used against world walls (m).
pub const RIVAL_WALL_RADIUS: f32 = 1.1;

/// Half-width of the City Trial roaming figure-8 (m).
pub const ROAM_SCALE: f32 = 360.0;
/// Phase look-ahead used to aim along the roaming curve (radians).
pub const ROAM_LOOKAHEAD: f32 = 0.08;
/// A rival further than this from its roam anchor stops advancing the curve.
pub const ROAM_CATCH_UP_DISTANCE: f32 = 90.0;

/// Per-slot driving skill (`0..=1`); slot 0 is the toughest rival.
const RIVAL_SKILL: [f32; RIVAL_COUNT] = [0.9, 0.78, 0.66];

/// Arcade rider identity of an AI rival.
#[derive(Component, Debug, Clone)]
pub struct AiRival {
    pub slot: usize,
    pub character_index: usize,
    pub machine_index: usize,
    pub display_name: String,
    pub machine_name: String,
    /// Parameter along the City Trial roaming figure-8 (radians).
    pub roam_phase: f32,
}

/// Per-rival avoidance, surface contact and glide state.
#[derive(Component, Debug, Clone, Default)]
pub(super) struct RivalMotionState {
    avoid_timer: f32,
    avoid_sign: f32,
    contact: CourseContact,
    flight: FlightState,
}

/// One row of the live standings.
#[derive(Debug, Clone, PartialEq)]
pub struct StandingSummary {
    pub rank: usize,
    pub name: String,
    pub machine_name: String,
    pub is_player: bool,
    pub completed_laps: u32,
    pub finished: bool,
    pub total_time_secs: f32,
}

/// Live placement of the player among all racers (`player_rank` is 1-based).
#[derive(Resource, Debug, Clone, Default)]
pub struct LiveStandings {
    pub player_rank: usize,
    pub total_racers: usize,
    pub entries: Vec<StandingSummary>,
}

/// Input row for [`build_live_standings`].
#[derive(Debug, Clone, PartialEq)]
pub struct RacerSnapshot {
    pub name: String,
    pub machine_name: String,
    pub is_player: bool,
    pub completed_laps: u32,
    pub finished: bool,
    pub total_time_secs: f32,
    pub score: f32,
}

pub struct RivalsPlugin;

impl Plugin for RivalsPlugin {
    fn build(&self, app: &mut App) {
        app.insert_resource(LiveStandings::default())
            .add_systems(
                Update,
                (spawn_rivals_on_change, show_rivals)
                    .chain()
                    .in_set(StarstrideSet::WorldSync),
            )
            .add_systems(
                Update,
                (update_live_standings, finish_race)
                    .chain()
                    .in_set(StarstrideSet::Feedback)
                    .run_if(in_state(AppState::Playing)),
            );
    }
}

fn show_rivals(state: Res<State<AppState>>, mut rivals: Query<&mut Visibility, With<AiRival>>) {
    let visible = if *state.get() == AppState::MainMenu {
        Visibility::Hidden
    } else {
        Visibility::Inherited
    };
    for mut vis in &mut rivals {
        vis.set_if_neq(visible);
    }
}

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

/// Picks `count` indices from `0..pool_len`, never `exclude` (the player's pick) and
/// distinct whenever the pool allows it. `seed` rotates the starting point so different
/// sessions meet different rivals. Tiny pools wrap (repeating) rather than failing; a
/// pool containing only the excluded index falls back to it.
pub fn pick_distinct_rival_indices(
    pool_len: usize,
    exclude: usize,
    count: usize,
    seed: usize,
) -> Vec<usize> {
    if pool_len == 0 || count == 0 {
        return Vec::new();
    }
    let mut candidates: Vec<usize> = (0..pool_len).filter(|&i| i != exclude).collect();
    if candidates.is_empty() {
        candidates = (0..pool_len).collect();
    }
    let len = candidates.len();
    let start = seed % len;
    (0..count).map(|i| candidates[(start + i) % len]).collect()
}

/// Local grid offset for rival `slot` as `(right, 0, back)` metres relative to the spawn
/// facing. The player occupies grid cell 0 at the origin; rivals fill cells `1..` of a
/// two-column staggered grid, so everyone sits beside or behind the player.
pub fn grid_spawn_offset(slot: usize) -> Vec3 {
    let cell = slot + 1;
    let row = (cell / 2) as f32;
    let col = (cell % 2) as f32;
    Vec3::new(
        col * GRID_LANE_SPACING,
        0.0,
        row * GRID_ROW_SPACING + col * GRID_STAGGER,
    )
}

/// World-space grid position for rival `slot` given the track spawn and yaw.
pub fn grid_spawn_world(spawn: Vec3, yaw: f32, slot: usize) -> Vec3 {
    let offset = grid_spawn_offset(slot);
    let forward = Vec3::new(-yaw.sin(), 0.0, -yaw.cos());
    let right = Vec3::new(yaw.cos(), 0.0, -yaw.sin());
    spawn + right * offset.x - forward * offset.z
}

/// Point on rival `slot`'s roaming figure-8 (lemniscate of Gerono) across the Mega Island.
/// Each slot's curve is rotated a third of a turn so the rivals spread over every biome.
pub fn figure_eight_waypoint(slot: usize, phase: f32) -> Vec2 {
    let breathe = 1.0 + 0.1 * (phase * 3.0).sin();
    let local = Vec2::new(
        ROAM_SCALE * phase.sin(),
        ROAM_SCALE * 0.9 * phase.sin() * phase.cos(),
    ) * breathe;
    let rot = slot as f32 * TAU / RIVAL_COUNT as f32;
    Vec2::from_angle(rot).rotate(local)
}

/// Steering in `[-1, 1]` that turns `yaw` toward `aim` (same sign convention as
/// [`AiRivalBrain::compute_input`]: positive steers right).
pub fn steer_toward(position: Vec3, yaw: f32, aim: Vec3, gain: f32) -> f32 {
    let error = wrap_angle(yaw - yaw_toward(position, aim));
    (error * gain).clamp(-1.0, 1.0)
}

/// Ranks racers by score (leader first) and reports the player's 1-based place.
pub fn build_live_standings(racers: &[RacerSnapshot]) -> LiveStandings {
    let keyed: Vec<(u32, f32)> = racers
        .iter()
        .enumerate()
        .map(|(i, r)| (i as u32, if r.score.is_finite() { r.score } else { 0.0 }))
        .collect();
    let order = compute_standings(&keyed);
    let mut standings = LiveStandings {
        player_rank: 0,
        total_racers: racers.len(),
        entries: Vec::with_capacity(racers.len()),
    };
    for (place, id) in order.into_iter().enumerate() {
        let r = &racers[id as usize];
        let rank = place + 1;
        if r.is_player {
            standings.player_rank = rank;
        }
        standings.entries.push(StandingSummary {
            rank,
            name: r.name.clone(),
            machine_name: r.machine_name.clone(),
            is_player: r.is_player,
            completed_laps: r.completed_laps,
            finished: r.finished,
            total_time_secs: r.total_time_secs,
        });
    }
    standings
}

// ---------------------------------------------------------------------------
// Systems
// ---------------------------------------------------------------------------

#[allow(clippy::too_many_arguments)]
fn spawn_rivals_on_change(
    mut commands: Commands,
    server: Res<AssetServer>,
    data: Res<GameData>,
    terrain: Res<TerrainField>,
    mega: Res<MegaTerrainField>,
    reset: Option<Res<PendingSessionReset>>,
    existing: Query<Entity, With<AiRival>>,
    mut last_track: Local<Option<usize>>,
    mut last_reset: Local<bool>,
    mut generation: Local<usize>,
) {
    let reset_now = reset.as_ref().is_some_and(|r| r.requested);
    let reset_edge = reset_now && !*last_reset;
    *last_reset = reset_now;
    let track_changed = *last_track != Some(data.active_track_index);
    if !track_changed && !reset_edge {
        return;
    }
    *last_track = Some(data.active_track_index);
    *generation = generation.wrapping_add(1);

    for entity in &existing {
        commands.entity(entity).despawn();
    }

    let track = data.active_track();
    // Free Run is a pure solo sandbox: no AI rivals.
    if track.mode.is_free_run() {
        return;
    }
    let seed = data.active_track_index.wrapping_mul(7) + *generation;
    let characters = pick_distinct_rival_indices(
        data.characters.len(),
        data.active_character_index,
        RIVAL_COUNT,
        seed,
    );
    let machines = pick_distinct_rival_indices(
        data.machines.len(),
        data.active_machine_index,
        RIVAL_COUNT,
        seed.wrapping_mul(3) + 1,
    );
    let spawn = Vec3::from_array(track.spawn);
    let yaw = track.spawn_yaw_deg.to_radians();
    let city_trial = track.mode.is_open_world();

    for (slot, (&character_index, &machine_index)) in
        characters.iter().zip(machines.iter()).enumerate()
    {
        let rider = &data.characters[character_index];
        let machine = &data.machines[machine_index];
        let mut pos = grid_spawn_world(spawn, yaw, slot);
        let ground = if city_trial {
            mega.sample(pos).height
        } else {
            terrain.sample(pos).height
        };
        pos.y = ground + machine.hover_height;

        let kin = HoverKinematics::at_spawn(pos, yaw);
        let mut drift = DriftPhysicsState::default();
        drift.sync_from_kinematics(&kin);

        let rival = commands
            .spawn((
                (
                    Name::new(format!("Rival {} ({})", slot + 1, rider.name)),
                    AiRival {
                        slot,
                        character_index,
                        machine_index,
                        display_name: rider.name.clone(),
                        machine_name: machine.name.clone(),
                        roam_phase: slot as f32 * 0.7,
                    },
                    AiRivalBrain::for_rival_slot(slot + 1),
                    RaceProgress::for_track(track),
                    RivalMotionState::default(),
                    BumpMotion::default(),
                ),
                drift,
                DrivePose::new(kin.transform()),
                kin.transform(),
                kin,
                Visibility::default(),
            ))
            .id();
        commands.spawn((
            ChildOf(rival),
            RivalPart::Deck,
            model(
                &server,
                &machine.model,
                Vec3::new(1.8, 0.32, 2.3),
                machine.primary_color,
            ),
        ));
        commands.spawn((
            ChildOf(rival),
            RivalPart::Rider,
            model(
                &server,
                &rider.model,
                Vec3::splat(0.75),
                rider.primary_color,
            ),
            Transform::from_xyz(0.0, 0.35, 0.05),
        ));
    }
}

type RivalItems<'a> = (
    &'a mut AiRival,
    &'a mut HoverKinematics,
    &'a mut DriftPhysicsState,
    &'a mut AiRivalBrain,
    &'a mut RaceProgress,
    &'a mut DrivePose,
    &'a mut RivalMotionState,
);

#[allow(clippy::too_many_arguments)]
pub(super) fn step_rivals(
    time: Res<Time<Driving>>,
    data: Res<GameData>,
    terrain: Res<TerrainField>,
    mega: Res<MegaTerrainField>,
    circuit: Res<Circuit>,
    course: CourseSurfaces,
    walls: Option<Res<WorldCollisionMap>>,
    dynamic_solids: Option<Res<DynamicSolidVolumes>>,
    mut rivals: Query<RivalItems, (With<AiRival>, Without<PlayerRacer>)>,
    player: Query<(&HoverKinematics, &RaceProgress), With<PlayerRacer>>,
) {
    let dt = time.delta_secs().clamp(0.0, 0.05);
    if dt <= 0.0 {
        return;
    }
    let track = data.active_track();
    let checkpoints = &track.checkpoints;
    let city_trial = track.mode.is_open_world();
    let walls = walls.as_deref();
    let solids: &[_] = dynamic_solids
        .as_deref()
        .map_or(&[], |d| d.volumes.as_slice());

    // Rubber-band reference: best progress score on the course (player included).
    let mut leader_score = f32::NEG_INFINITY;
    if let Ok((kin, progress)) = player.single() {
        leader_score = leader_score.max(progress.progress_score(kin.position, checkpoints));
    }
    for (_, kin, _, _, progress, _, _) in rivals.iter() {
        leader_score = leader_score.max(progress.progress_score(kin.position, checkpoints));
    }

    for (mut rival, mut kin, mut drift, mut brain, mut progress, mut transform, mut motion) in
        &mut rivals
    {
        let Some(spec) = data.machines.get(rival.machine_index) else {
            continue;
        };
        let skill = RIVAL_SKILL[rival.slot % RIVAL_COUNT];

        let prev_pos = kin.position;
        let (mut ground_y, mut normal, grip) = if city_trial {
            let s = mega.sample(kin.position);
            (s.height, s.normal, s.surface.properties().grip_mult)
        } else {
            let s = terrain.sample_for_altitude(kin.position.x, kin.position.y, kin.position.z);
            (s.height, s.normal, s.properties().grip_mult)
        };
        // Rooftops a rival has landed on act as ground.
        if let Some(roof_y) =
            walls.and_then(|map| map.support_height(kin.position, SUPPORT_STEP_TOLERANCE))
        {
            ground_y = ground_y.max(roof_y);
        }

        let mut input = if city_trial || checkpoints.is_empty() {
            roam_input(&mut rival, &kin, skill, dt)
        } else {
            let gap = leader_score - progress.progress_score(kin.position, checkpoints);
            let ahead = (8. + kin.forward_speed * 0.35).clamp(8., 21.);
            if let Some(line) = circuit.look_ahead(kin.position.xz(), ahead) {
                let target = line.center + line.forward.perp() * brain.lane_offset;
                brain.steer_toward(
                    &kin,
                    Vec3::new(target.x, kin.position.y, target.y),
                    skill,
                    gap,
                )
            } else {
                brain.compute_input(&kin, checkpoints, progress.next_checkpoint, skill, gap)
            }
        };

        // Brief wall-avoidance steer after a scrape.
        if motion.avoid_timer > 0.0 && city_trial {
            motion.avoid_timer -= dt;
            input.steer = (input.steer + motion.avoid_sign * 0.8).clamp(-1.0, 1.0);
        }

        let on_ramp = !city_trial && course.ramp_floor(kin.position, &mut ground_y, &mut normal);
        kin.follow_slope(ground_y, normal, spec.hover_height, dt);
        if city_trial {
            kin.step(input, spec, ground_y, dt);
        } else {
            // Use the same flight budget as the player. Ease the nose up on
            // descent, keeping enough speed to race into the next corner.
            input.pitch = (-kin.vertical_velocity * 0.022).clamp(0., 0.24) * skill;
            input.steer = circuit.glide_steer(&kin, input.steer, on_ramp);
            let tuning = circuit.flight_tuning(spec, 0., input.pitch);
            let flight = step_finite_flight(&kin, input, spec, &tuning, &mut motion.flight, dt);
            kin.step_with_flight(
                input,
                spec,
                ground_y,
                dt,
                Some((flight.net_vertical_accel, flight.airspeed_drag)),
            );
        }
        step_air_ride_drift(&mut kin, &mut drift, input, spec, grip, dt);

        let hit = walls.and_then(|map| {
            resolve_wall_collisions_swept_with(
                &mut kin,
                &mut drift.velocity_xz,
                prev_pos,
                map,
                solids,
                RIVAL_WALL_RADIUS,
                spec.weight,
                dt,
            )
        });
        motion.contact.curb.apply(
            &circuit,
            &mut kin,
            &mut drift.velocity_xz,
            hit.is_some_and(|h| !h.is_head_on),
            dt,
        );
        if let Some(hit) = hit {
            // Turn away from the wall: steer toward the side the normal points to.
            let right = Vec3::new(kin.yaw.cos(), 0.0, -kin.yaw.sin());
            motion.avoid_sign = if hit.normal.dot(right) >= 0.0 {
                1.0
            } else {
                -1.0
            };
            motion.avoid_timer = if hit.is_head_on { 0.6 } else { 0.25 };
        }

        if !city_trial {
            if circuit.recover_landing(&mut kin, spec.hover_height) {
                drift.sync_from_kinematics(&kin);
                *transform = DrivePose::new(kin.transform());
                motion.contact = CourseContact::default();
            } else if course.cross(&mut kin, prev_pos, &mut motion.contact, spec.max_speed, 1.) {
                motion.flight.on_ramp_launch();
            }
            progress.update_on_track(prev_pos, kin.position, track, dt);
        }
        transform.current = kin.transform();
        if kin.grounded {
            transform.current.rotation = slope_alignment_quat(kin.yaw, normal, kin.roll);
        }
    }
}

/// City Trial roaming: chase a look-ahead point on this rival's figure-8 over the island.
fn roam_input(rival: &mut AiRival, kin: &HoverKinematics, skill: f32, dt: f32) -> RiderInput {
    let pos2 = Vec2::new(kin.position.x, kin.position.z);
    let anchor = figure_eight_waypoint(rival.slot, rival.roam_phase);
    if pos2.distance(anchor) < ROAM_CATCH_UP_DISTANCE {
        // Advance roughly at the rider's own speed along the curve.
        let rate = kin.forward_speed.max(8.0) / (ROAM_SCALE * 1.4);
        rival.roam_phase = (rival.roam_phase + rate * dt) % TAU;
    }
    let mut aim2 = figure_eight_waypoint(rival.slot, rival.roam_phase + ROAM_LOOKAHEAD);
    // Never chase a point off the coast.
    let limit = ISLAND_RADIUS * 0.85;
    if aim2.length() > limit {
        aim2 = aim2.normalize_or_zero() * limit;
    }
    let aim = Vec3::new(aim2.x, kin.position.y, aim2.y);
    let steer = steer_toward(kin.position, kin.yaw, aim, 1.8 + 2.0 * skill);
    RiderInput {
        steer,
        pitch: if kin.grounded { 0.0 } else { 0.7 },
        ..default()
    }
}

fn update_live_standings(
    data: Res<GameData>,
    mut standings: ResMut<LiveStandings>,
    player: Query<(&HoverKinematics, &RaceProgress), With<PlayerRacer>>,
    rivals: Query<(&AiRival, &HoverKinematics, &RaceProgress), Without<PlayerRacer>>,
) {
    let checkpoints = &data.active_track().checkpoints;
    let mut racers = Vec::with_capacity(RIVAL_COUNT + 1);
    if let Ok((kin, progress)) = player.single() {
        racers.push(RacerSnapshot {
            name: data.active_character().name.clone(),
            machine_name: data.active_machine().name.clone(),
            is_player: true,
            completed_laps: progress.completed_laps(),
            finished: progress.finished,
            total_time_secs: progress.elapsed_secs,
            score: progress.progress_score(kin.position, checkpoints),
        });
    }
    let mut rival_rows: Vec<_> = rivals.iter().collect();
    rival_rows.sort_by_key(|(r, _, _)| r.slot);
    for (rival, kin, progress) in rival_rows {
        racers.push(RacerSnapshot {
            name: rival.display_name.clone(),
            machine_name: rival.machine_name.clone(),
            is_player: false,
            completed_laps: progress.completed_laps(),
            finished: progress.finished,
            total_time_secs: progress.elapsed_secs,
            score: progress.progress_score(kin.position, checkpoints),
        });
    }
    *standings = build_live_standings(&racers);
}

/// Snapshot the podium only after all riders have advanced and been
/// ranked for this frame. A pass on the line can change the winning rider.
fn finish_race(
    data: Res<GameData>,
    player: Single<&RaceProgress, With<PlayerRacer>>,
    standings: Res<LiveStandings>,
    stats: Res<SessionStats>,
    mut summary: ResMut<MatchSummary>,
    mut next: ResMut<NextState<AppState>>,
) {
    if !player.finished || data.active_track().mode.is_open_world() {
        return;
    }
    let rank = standings.player_rank;
    let podium = standings
        .entries
        .iter()
        .map(|e| PodiumEntry {
            rank: e.rank,
            name: e.name.clone(),
            machine_name: e.machine_name.clone(),
            metric_label: if e.finished {
                format_race_time(e.total_time_secs)
            } else {
                format!("Lap {}", e.completed_laps + 1)
            },
            is_player: e.is_player,
        })
        .collect();
    *summary = MatchSummary {
        headline: if rank == 1 {
            "1ST PLACE VICTORY!"
        } else {
            "RACE FINISHED!"
        }
        .into(),
        mode_label: "AIR RIDE".into(),
        track_name: data.active_track().name.clone(),
        player_rank: rank,
        total_racers: standings.total_racers,
        total_time_secs: player.elapsed_secs,
        best_lap_secs: player.best_lap_secs,
        stats: stats.clone(),
        podium,
    };
    next.set(AppState::Results);
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    fn snap(name: &str, is_player: bool, score: f32) -> RacerSnapshot {
        RacerSnapshot {
            name: name.to_owned(),
            machine_name: "Machine".to_owned(),
            is_player,
            completed_laps: 0,
            finished: false,
            total_time_secs: 0.0,
            score,
        }
    }

    #[test]
    fn picks_three_distinct_indices_excluding_player() {
        for seed in 0..20 {
            let picks = pick_distinct_rival_indices(8, 2, RIVAL_COUNT, seed);
            assert_eq!(picks.len(), RIVAL_COUNT);
            assert!(!picks.contains(&2));
            for i in 0..picks.len() {
                for j in (i + 1)..picks.len() {
                    assert_ne!(picks[i], picks[j], "seed {seed}: {picks:?}");
                }
            }
        }
    }

    #[test]
    fn picks_stay_in_range() {
        for seed in 0..50 {
            for idx in pick_distinct_rival_indices(5, 0, RIVAL_COUNT, seed) {
                assert!(idx < 5);
            }
        }
    }

    #[test]
    fn seed_rotates_the_lineup() {
        let a = pick_distinct_rival_indices(10, 0, RIVAL_COUNT, 0);
        let b = pick_distinct_rival_indices(10, 0, RIVAL_COUNT, 4);
        assert_ne!(a, b);
    }

    #[test]
    fn exact_pool_uses_every_other_index() {
        let mut picks = pick_distinct_rival_indices(4, 1, RIVAL_COUNT, 3);
        picks.sort_unstable();
        assert_eq!(picks, vec![0, 2, 3]);
    }

    #[test]
    fn tiny_pool_wraps_without_player_pick() {
        let picks = pick_distinct_rival_indices(2, 0, RIVAL_COUNT, 0);
        assert_eq!(picks, vec![1, 1, 1]);
    }

    #[test]
    fn single_entry_pool_falls_back_to_it() {
        assert_eq!(pick_distinct_rival_indices(1, 0, 2, 9), vec![0, 0]);
    }

    #[test]
    fn empty_pool_or_zero_count_returns_nothing() {
        assert!(pick_distinct_rival_indices(0, 0, RIVAL_COUNT, 0).is_empty());
        assert!(pick_distinct_rival_indices(6, 0, 0, 0).is_empty());
    }

    #[test]
    fn out_of_range_exclude_is_harmless() {
        let picks = pick_distinct_rival_indices(3, 99, RIVAL_COUNT, 0);
        assert_eq!(picks, vec![0, 1, 2]);
    }

    #[test]
    fn grid_offsets_sit_beside_or_behind_player() {
        for slot in 0..RIVAL_COUNT {
            let o = grid_spawn_offset(slot);
            assert!(o.z >= 0.0, "slot {slot} ahead of player: {o}");
            assert!(o.x >= 0.0);
            assert_eq!(o.y, 0.0);
            assert!(o.length() >= BUMP_RADIUS * 2.0, "slot {slot} too close");
        }
    }

    #[test]
    fn grid_offsets_never_overlap_each_other() {
        let cells: Vec<Vec3> = (0..8).map(grid_spawn_offset).collect();
        for i in 0..cells.len() {
            for j in (i + 1)..cells.len() {
                assert!(
                    cells[i].distance(cells[j]) >= BUMP_RADIUS * 2.0,
                    "{i} vs {j}"
                );
            }
        }
    }

    #[test]
    fn grid_world_respects_spawn_yaw() {
        let spawn = Vec3::new(10.0, 2.0, -5.0);
        // Yaw 0 faces -Z: behind is +Z, right is +X.
        let p = grid_spawn_world(spawn, 0.0, 1);
        assert!((p - (spawn + Vec3::new(0.0, 0.0, GRID_ROW_SPACING))).length() < 1e-4);
        // Rotating the grid preserves distances from the spawn.
        for slot in 0..RIVAL_COUNT {
            let d0 = grid_spawn_world(spawn, 0.0, slot).distance(spawn);
            let d1 = grid_spawn_world(spawn, 1.3, slot).distance(spawn);
            assert!((d0 - d1).abs() < 1e-3);
        }
    }

    #[test]
    fn grid_rivals_are_behind_spawn_facing() {
        let yaw = 0.8_f32;
        let forward = Vec3::new(-yaw.sin(), 0.0, -yaw.cos());
        for slot in 0..RIVAL_COUNT {
            let p = grid_spawn_world(Vec3::ZERO, yaw, slot);
            assert!(p.dot(forward) <= 1e-4, "slot {slot} ahead of the line");
        }
    }

    #[test]
    fn figure_eight_stays_on_island_and_is_periodic() {
        for slot in 0..RIVAL_COUNT {
            for i in 0..200 {
                let t = i as f32 * TAU / 200.0;
                let p = figure_eight_waypoint(slot, t);
                assert!(p.is_finite());
                assert!(p.length() < ISLAND_RADIUS * 0.85, "{p}");
            }
            let a = figure_eight_waypoint(slot, 0.3);
            let b = figure_eight_waypoint(slot, 0.3 + TAU);
            assert!(a.distance(b) < 1e-2);
        }
    }

    #[test]
    fn figure_eight_slots_take_different_routes() {
        let a = figure_eight_waypoint(0, 1.0);
        let b = figure_eight_waypoint(1, 1.0);
        let c = figure_eight_waypoint(2, 1.0);
        assert!(a.distance(b) > 50.0 && b.distance(c) > 50.0 && a.distance(c) > 50.0);
    }

    #[test]
    fn steer_toward_turns_the_correct_way() {
        // Facing -Z at the origin; a target to the right (+X) should steer positive.
        let right = steer_toward(Vec3::ZERO, 0.0, Vec3::new(10.0, 0.0, -10.0), 2.0);
        let left = steer_toward(Vec3::ZERO, 0.0, Vec3::new(-10.0, 0.0, -10.0), 2.0);
        assert!(right > 0.0 && left < 0.0, "{right} {left}");
        let ahead = steer_toward(Vec3::ZERO, 0.0, Vec3::new(0.0, 0.0, -10.0), 2.0);
        assert!(ahead.abs() < 1e-4);
    }

    #[test]
    fn standings_rank_player_among_rivals() {
        let racers = vec![
            snap("Player", true, 5.5),
            snap("A", false, 7.0),
            snap("B", false, 2.0),
            snap("C", false, 6.0),
        ];
        let s = build_live_standings(&racers);
        assert_eq!(s.total_racers, 4);
        assert_eq!(s.player_rank, 3);
        let names: Vec<_> = s.entries.iter().map(|e| e.name.as_str()).collect();
        assert_eq!(names, vec!["A", "C", "Player", "B"]);
        assert_eq!(
            s.entries.iter().map(|e| e.rank).collect::<Vec<_>>(),
            vec![1, 2, 3, 4]
        );
    }

    #[test]
    fn standings_ties_keep_player_first_and_ignore_nan() {
        let racers = vec![
            snap("Player", true, 0.0),
            snap("A", false, f32::NAN),
            snap("B", false, 0.0),
        ];
        let s = build_live_standings(&racers);
        assert_eq!(s.player_rank, 1);
        assert_eq!(s.entries.len(), 3);
    }

    #[test]
    fn empty_standings_are_default_like() {
        let s = build_live_standings(&[]);
        assert_eq!(s.player_rank, 0);
        assert_eq!(s.total_racers, 0);
        assert!(s.entries.is_empty());
    }
}
