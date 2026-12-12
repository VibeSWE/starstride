//! City Trial Stadium Finale controller.
//!
//! Watches [`CityTrialMatch`] for the `StadiumFinale` phase, tracks the
//! player's live score for the chosen event, simulates three AI rivals with
//! machine-archetype-authentic results, and when the match reaches
//! `PostMatch` fills [`MatchSummary`] and moves to [`AppState::Results`].
//!
//! All scoring math is pure Rust (tested headlessly) and WASM-safe.

use bevy::prelude::*;

use super::app_state::{AppState, MatchSummary, PodiumEntry, SessionStats};
use super::free_run::free_run_active;
use super::racer::PlayerRacer;
use crate::config::{GameData, MachineSpec};
use crate::mechanics::city_trial::{CityTrialMatch, CityTrialPhase, StadiumEventKind, XorShift64};
use crate::mechanics::combat::QuickSpinState;
use crate::mechanics::flight::{FlightState, speed_kmh};
use crate::physics::HoverKinematics;

/// Number of AI rivals competing in the finale.
pub const STADIUM_RIVAL_COUNT: usize = 3;
/// Derby points per wall slam / bounce.
const DERBY_WALL_POINTS: f32 = 100.0;
/// Derby points per quick-spin attack.
const DERBY_SPIN_POINTS: f32 = 25.0;
/// Derby points per hard bump (sudden speed loss).
const DERBY_BUMP_POINTS: f32 = 60.0;
/// Speed loss in one frame (m/s) that counts as a bump.
const BUMP_SPEED_DROP_MPS: f32 = 12.0;

fn sane(v: f32) -> f32 {
    if v.is_finite() && v > 0.0 { v } else { 0.0 }
}

fn finite_or_zero(v: f32) -> f32 {
    if v.is_finite() { v } else { 0.0 }
}

/// Unit shown next to a score for each event.
pub fn score_unit(event: StadiumEventKind) -> &'static str {
    match event {
        StadiumEventKind::HighJump | StadiumEventKind::TargetFlight => "m",
        StadiumEventKind::DragRace => "km/h",
        StadiumEventKind::DestructionDerby => "pts",
    }
}

/// Short HUD hint for each event.
pub fn objective_hint(event: StadiumEventKind) -> &'static str {
    match event {
        StadiumEventKind::HighJump => "Hit a ramp and climb - highest altitude wins!",
        StadiumEventKind::TargetFlight => "Launch and glide as far as you can!",
        StadiumEventKind::DragRace => "Floor it - top speed wins!",
        StadiumEventKind::DestructionDerby => "Slam walls, spin and bump for points!",
    }
}

/// Formats a score with its unit (`"78.4 m"`, `"640 pts"`).
pub fn format_score(score: f32, unit: &str) -> String {
    let score = sane(score);
    if unit == "pts" {
        format!("{score:.0} {unit}")
    } else {
        format!("{score:.1} {unit}")
    }
}

/// Live Stadium Finale scoreboard (HUD + results).
#[derive(Resource, Debug, Clone, Default)]
pub struct StadiumScoreboard {
    pub active: bool,
    pub event_title: &'static str,
    pub objective_hint: &'static str,
    pub remaining_secs: f32,
    pub player_score: f32,
    pub score_unit: &'static str,
    /// `(rival name, machine name, score)`.
    pub rival_scores: Vec<(String, String, f32)>,
}

impl StadiumScoreboard {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    /// Prepare the board for a new finale.
    pub fn begin(&mut self, event: StadiumEventKind, remaining_secs: f32) {
        self.reset();
        self.active = true;
        self.event_title = event.title();
        self.objective_hint = objective_hint(event);
        self.score_unit = score_unit(event);
        self.remaining_secs = sane(remaining_secs);
    }

    pub fn formatted_player_score(&self) -> String {
        format_score(self.player_score, self.score_unit)
    }

    /// Ranks the player and rivals by descending score. Non-finite scores
    /// count as zero; ties go to the player, then alphabetical by name.
    /// Returns `(player_rank, podium)` with 1-based ranks.
    pub fn build_podium(
        &self,
        player_name: &str,
        player_machine: &str,
    ) -> (usize, Vec<PodiumEntry>) {
        let mut rows: Vec<(String, String, f32, bool)> =
            Vec::with_capacity(1 + self.rival_scores.len());
        rows.push((
            player_name.to_owned(),
            player_machine.to_owned(),
            sane(self.player_score),
            true,
        ));
        rows.extend(
            self.rival_scores
                .iter()
                .map(|(n, m, s)| (n.clone(), m.clone(), sane(*s), false)),
        );
        rows.sort_by(|a, b| {
            b.2.total_cmp(&a.2)
                .then_with(|| b.3.cmp(&a.3))
                .then_with(|| a.0.cmp(&b.0))
        });
        let mut player_rank = 0;
        let podium = rows
            .into_iter()
            .enumerate()
            .map(|(i, (name, machine_name, score, is_player))| {
                if is_player {
                    player_rank = i + 1;
                }
                PodiumEntry {
                    rank: i + 1,
                    name,
                    machine_name,
                    metric_label: format_score(score, self.score_unit),
                    is_player,
                }
            })
            .collect();
        (player_rank, podium)
    }
}

fn hash_str(s: &str) -> u64 {
    // FNV-1a: stable across platforms.
    s.bytes().fold(0xcbf2_9ce4_8422_2325_u64, |h, b| {
        (h ^ u64::from(b)).wrapping_mul(0x0000_0100_0000_01b3)
    })
}

fn event_salt(event: StadiumEventKind) -> u64 {
    match event {
        StadiumEventKind::HighJump => 0x11,
        StadiumEventKind::TargetFlight => 0x23,
        StadiumEventKind::DragRace => 0x37,
        StadiumEventKind::DestructionDerby => 0x4B,
    }
}

/// Deterministic rival result for `event`, in the same units the player is
/// scored in. Gliders dominate `HighJump` / `TargetFlight`, top-speed machines
/// `DragRace`, heavy machines `DestructionDerby`. Always finite and `>= 0`.
pub fn simulate_rival_stadium_score(event: StadiumEventKind, spec: &MachineSpec, seed: u64) -> f32 {
    let glide_lift = sane(spec.glide_lift);
    let glide_secs = sane(spec.max_glide_secs);
    let gravity = sane(spec.gravity);
    let weight = sane(spec.weight);
    let cruise = sane(spec.cruise_speed);
    let max_speed = sane(spec.max_speed);
    let accel = sane(spec.acceleration);
    let boost = sane(spec.boost_impulse);
    let turn = sane(spec.turn_rate);
    let drift = sane(spec.drift_turn_rate);

    let base = match event {
        // Peak altitude (m).
        StadiumEventKind::HighJump => {
            12.0 + glide_lift * 2.2 + glide_secs * 3.0
                - (gravity - 20.0).max(0.0) * 0.8
                - weight * 6.0
        }
        // Glide distance plus half the peak altitude (m).
        StadiumEventKind::TargetFlight => cruise * glide_secs * 0.9 + glide_lift * 4.0,
        // Peak speed (km/h).
        StadiumEventKind::DragRace => {
            speed_kmh(max_speed) * (0.85 + accel / 200.0).min(1.1) + boost * 0.6
        }
        // Derby points: mass and punch, with a little nimbleness.
        StadiumEventKind::DestructionDerby => {
            weight * 400.0 + boost * 5.0 + accel * 3.0 + (turn + drift) * 8.0
        }
    };

    let mut rng = XorShift64::new(seed ^ hash_str(&spec.id) ^ event_salt(event).rotate_left(40));
    // Jitter in 0.92..=1.08.
    let jitter = 0.92 + (rng.next_u64() % 1601) as f32 / 10_000.0;
    let score = finite_or_zero(base * jitter);
    score.max(if event == StadiumEventKind::DestructionDerby {
        0.0
    } else {
        1.0
    })
}

/// Picks `STADIUM_RIVAL_COUNT` machine indices (excluding the player's
/// machine when possible), deterministically from `seed`.
pub fn pick_rival_machines(
    machines: &[MachineSpec],
    player_machine_id: &str,
    seed: u64,
) -> Vec<usize> {
    let mut pool: Vec<usize> = (0..machines.len())
        .filter(|&i| machines[i].id != player_machine_id)
        .collect();
    if pool.is_empty() {
        pool = (0..machines.len()).collect();
    }
    if pool.is_empty() {
        return Vec::new();
    }
    let mut rng = XorShift64::new(seed ^ 0x5DAD_1A11);
    let mut picked = Vec::with_capacity(STADIUM_RIVAL_COUNT);
    while picked.len() < STADIUM_RIVAL_COUNT {
        if pool.is_empty() {
            // Fewer machines than rivals: allow repeats.
            let first = picked[0];
            picked.push(first);
            continue;
        }
        let i = rng.next_index(pool.len());
        picked.push(pool.swap_remove(i));
    }
    picked
}

/// Per-finale live measurements for the player.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct StadiumTracker {
    pub event: Option<StadiumEventKind>,
    pub origin: Vec3,
    pub peak_altitude_m: f32,
    pub peak_distance_m: f32,
    pub peak_speed_kmh: f32,
    pub walls: u32,
    pub spins: u32,
    pub bumps: u32,
    pub last_speed_mps: f32,
    pub was_spinning: bool,
    pub wall_scrapes_at_start: u32,
}

impl StadiumTracker {
    pub fn start(event: StadiumEventKind, origin: Vec3, wall_scrapes: u32) -> Self {
        Self {
            event: Some(event),
            origin: if origin.is_finite() {
                origin
            } else {
                Vec3::ZERO
            },
            wall_scrapes_at_start: wall_scrapes,
            ..default()
        }
    }

    /// Feed one frame of player state. Non-finite inputs are ignored.
    pub fn observe(&mut self, position: Vec3, speed_mps: f32, spinning: bool, wall_scrapes: u32) {
        if position.is_finite() {
            let rel = position - self.origin;
            self.peak_altitude_m = self.peak_altitude_m.max(rel.y.max(0.0));
            self.peak_distance_m = self.peak_distance_m.max(Vec2::new(rel.x, rel.z).length());
        }
        let speed = sane(speed_mps.abs());
        self.peak_speed_kmh = self.peak_speed_kmh.max(speed_kmh(speed));
        if self.last_speed_mps - speed >= BUMP_SPEED_DROP_MPS {
            self.bumps += 1;
        }
        self.last_speed_mps = speed;
        if spinning && !self.was_spinning {
            self.spins += 1;
        }
        self.was_spinning = spinning;
        self.walls = wall_scrapes.saturating_sub(self.wall_scrapes_at_start);
    }

    /// Player score in the event's units.
    pub fn score(&self) -> f32 {
        let s = match self.event {
            Some(StadiumEventKind::HighJump) => self.peak_altitude_m,
            Some(StadiumEventKind::TargetFlight) => {
                self.peak_distance_m + self.peak_altitude_m * 0.5
            }
            Some(StadiumEventKind::DragRace) => self.peak_speed_kmh,
            Some(StadiumEventKind::DestructionDerby) => {
                self.walls as f32 * DERBY_WALL_POINTS
                    + self.spins as f32 * DERBY_SPIN_POINTS
                    + self.bumps as f32 * DERBY_BUMP_POINTS
            }
            None => 0.0,
        };
        sane(s)
    }
}

#[derive(Resource, Debug, Clone, Default)]
struct StadiumRuntime {
    tracker: StadiumTracker,
}

/// Stadium Finale controller plugin.
pub struct StadiumPlugin;

impl Plugin for StadiumPlugin {
    fn build(&self, app: &mut App) {
        app.insert_resource(StadiumScoreboard::default())
            .init_resource::<StadiumRuntime>()
            .add_systems(
                Update,
                (quick_start_stadium, track_stadium_finale)
                    .chain()
                    // Free Run is untimed: it never enters a Stadium Finale.
                    .run_if(in_state(AppState::Playing))
                    .run_if(not(free_run_active)),
            );
    }
}

/// `F9` during the City Trial round jumps straight into the Stadium Finale.
fn quick_start_stadium(
    keys: Res<ButtonInput<KeyCode>>,
    city_trial: Option<ResMut<CityTrialMatch>>,
) {
    if !keys.just_pressed(KeyCode::F9) {
        return;
    }
    let Some(mut city_trial) = city_trial else {
        return;
    };
    start_finale(&mut city_trial);
}

pub(super) fn start_finale(city_trial: &mut CityTrialMatch) {
    if city_trial.is_round_running() {
        city_trial.remaining_secs = 0.0;
        // A zero-length step with the clock at zero enters StadiumFinale.
        city_trial.step(0.0);
    }
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn track_stadium_finale(
    city_trial: Option<Res<CityTrialMatch>>,
    game_data: Option<Res<GameData>>,
    stats: Option<Res<SessionStats>>,
    player: Query<
        (
            &HoverKinematics,
            Option<&QuickSpinState>,
            Option<&FlightState>,
        ),
        With<PlayerRacer>,
    >,
    mut board: ResMut<StadiumScoreboard>,
    mut runtime: ResMut<StadiumRuntime>,
    mut summary: ResMut<MatchSummary>,
    mut next: ResMut<NextState<AppState>>,
) {
    let (Some(city_trial), Some(game_data)) = (city_trial, game_data) else {
        return;
    };
    let wall_scrapes = stats.as_ref().map_or(0, |s| s.wall_scrapes);
    let player = player.single().ok();

    match city_trial.phase {
        CityTrialPhase::StadiumFinale(event) => {
            if !board.active || runtime.tracker.event != Some(event) {
                board.begin(event, city_trial.stadium_remaining_secs);
                let origin = player.map_or(Vec3::ZERO, |(kin, _, _)| kin.position);
                runtime.tracker = StadiumTracker::start(event, origin, wall_scrapes);
                let player_machine = &game_data.active_machine().id;
                let seed = city_trial.seed();
                let names: Vec<&str> = game_data
                    .characters
                    .iter()
                    .enumerate()
                    .filter(|(i, _)| *i != game_data.active_character_index)
                    .map(|(_, c)| c.name.as_str())
                    .collect();
                board.rival_scores = pick_rival_machines(&game_data.machines, player_machine, seed)
                    .into_iter()
                    .enumerate()
                    .map(|(slot, idx)| {
                        let spec = &game_data.machines[idx];
                        let name = names
                            .get(slot)
                            .map_or_else(|| format!("Rival {}", slot + 1), |n| (*n).to_owned());
                        let score = simulate_rival_stadium_score(
                            event,
                            spec,
                            seed.wrapping_add(slot as u64),
                        );
                        (name, spec.name.clone(), score)
                    })
                    .collect();
            }
            board.remaining_secs = sane(city_trial.stadium_remaining_secs);
            if let Some((kin, spin, flight)) = player {
                let spinning = spin.is_some_and(QuickSpinState::is_spinning);
                runtime
                    .tracker
                    .observe(kin.position, kin.forward_speed, spinning, wall_scrapes);
                if let Some(flight) = flight {
                    let peak_air = sane(flight.peak_air_speed_mps);
                    runtime.tracker.peak_speed_kmh =
                        runtime.tracker.peak_speed_kmh.max(speed_kmh(peak_air));
                }
            }
            board.player_score = runtime.tracker.score();
        }
        CityTrialPhase::PostMatch if board.active => {
            board.remaining_secs = 0.0;
            board.player_score = runtime.tracker.score();
            let player_name = game_data.active_character().name.clone();
            let machine_name = game_data.active_machine().name.clone();
            let (player_rank, podium) = board.build_podium(&player_name, &machine_name);
            *summary = MatchSummary {
                headline: format!(
                    "{} - {}",
                    board.event_title,
                    match player_rank {
                        1 => "Champion!",
                        2 | 3 => "On the podium!",
                        _ => "Better luck next time!",
                    }
                ),
                mode_label: format!("City Trial - Stadium: {}", board.event_title),
                track_name: game_data.active_track().name.clone(),
                player_rank,
                total_racers: podium.len(),
                total_time_secs: sane(city_trial.round_duration_secs)
                    + sane(city_trial.stadium_duration_secs),
                best_lap_secs: None,
                stats: stats.as_deref().cloned().unwrap_or_default(),
                podium,
            };
            board.active = false;
            runtime.tracker = StadiumTracker::default();
            next.set(AppState::Results);
        }
        _ => {
            if board.active {
                // Match was reset mid-finale.
                board.reset();
                runtime.tracker = StadiumTracker::default();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn machine(id: &str) -> MachineSpec {
        GameData::load_embedded().machine_by_id(id).unwrap().clone()
    }

    fn avg(event: StadiumEventKind, id: &str) -> f32 {
        let spec = machine(id);
        (0..32)
            .map(|s| simulate_rival_stadium_score(event, &spec, s))
            .sum::<f32>()
            / 32.0
    }

    fn best_machine(event: StadiumEventKind) -> String {
        let data = GameData::load_embedded();
        data.machines
            .iter()
            .max_by(|a, b| avg(event, &a.id).total_cmp(&avg(event, &b.id)))
            .unwrap()
            .id
            .clone()
    }

    #[test]
    fn every_event_scores_positive_and_finite() {
        let data = GameData::load_embedded();
        for event in StadiumEventKind::ALL {
            for spec in &data.machines {
                let s = simulate_rival_stadium_score(event, spec, 7);
                assert!(s.is_finite() && s > 0.0, "{event:?} {} -> {s}", spec.id);
            }
        }
    }

    #[test]
    fn rival_scores_are_deterministic() {
        let spec = machine("comet_star");
        for event in StadiumEventKind::ALL {
            assert_eq!(
                simulate_rival_stadium_score(event, &spec, 42),
                simulate_rival_stadium_score(event, &spec, 42)
            );
        }
    }

    #[test]
    fn zephyr_beats_anvil_in_high_jump() {
        let z = machine("zephyr_wing");
        let a = machine("anvil_cruiser");
        for seed in 0..64 {
            assert!(
                simulate_rival_stadium_score(StadiumEventKind::HighJump, &z, seed)
                    > simulate_rival_stadium_score(StadiumEventKind::HighJump, &a, seed)
            );
        }
    }

    #[test]
    fn gliders_win_target_flight() {
        assert_eq!(best_machine(StadiumEventKind::TargetFlight), "zephyr_wing");
        assert!(
            avg(StadiumEventKind::TargetFlight, "zephyr_wing")
                > avg(StadiumEventKind::TargetFlight, "anvil_cruiser") * 2.0
        );
    }

    #[test]
    fn shadow_dart_excels_in_drag_race() {
        assert_eq!(best_machine(StadiumEventKind::DragRace), "shadow_dart");
        let s = avg(StadiumEventKind::DragRace, "shadow_dart");
        assert!(s > 200.0 && s < 400.0, "km/h plausible: {s}");
    }

    #[test]
    fn heavy_machines_win_destruction_derby() {
        assert_eq!(
            best_machine(StadiumEventKind::DestructionDerby),
            "anvil_cruiser"
        );
    }

    #[test]
    fn nan_spec_is_safe() {
        let mut spec = machine("comet_star");
        spec.glide_lift = f32::NAN;
        spec.max_speed = f32::INFINITY;
        spec.weight = f32::NEG_INFINITY;
        spec.gravity = f32::NAN;
        spec.acceleration = f32::NAN;
        for event in StadiumEventKind::ALL {
            let s = simulate_rival_stadium_score(event, &spec, 1);
            assert!(s.is_finite() && s >= 0.0);
        }
    }

    #[test]
    fn tracker_high_jump_and_target_flight() {
        let mut t = StadiumTracker::start(StadiumEventKind::HighJump, Vec3::new(10.0, 2.0, 0.0), 0);
        t.observe(Vec3::new(10.0, 30.0, 0.0), 20.0, false, 0);
        t.observe(Vec3::new(40.0, 12.0, 40.0), 20.0, false, 0);
        t.observe(Vec3::NAN, f32::NAN, false, 0);
        assert!((t.score() - 28.0).abs() < 1e-4);
        t.event = Some(StadiumEventKind::TargetFlight);
        assert!((t.score() - (50.0 + 14.0)).abs() < 1e-3);
    }

    #[test]
    fn tracker_drag_race_uses_peak_kmh() {
        let mut t = StadiumTracker::start(StadiumEventKind::DragRace, Vec3::ZERO, 0);
        t.observe(Vec3::ZERO, 50.0, false, 0);
        t.observe(Vec3::ZERO, 30.0, false, 0);
        t.observe(Vec3::ZERO, f32::INFINITY, false, 0);
        assert!((t.score() - 180.0).abs() < 1e-3);
    }

    #[test]
    fn tracker_destruction_derby_counts_walls_spins_bumps() {
        let mut t = StadiumTracker::start(StadiumEventKind::DestructionDerby, Vec3::ZERO, 5);
        t.observe(Vec3::ZERO, 40.0, false, 5);
        t.observe(Vec3::ZERO, 20.0, true, 7); // bump + spin + 2 walls
        t.observe(Vec3::ZERO, 20.0, true, 7); // still spinning: no new spin
        t.observe(Vec3::ZERO, 20.0, false, 7);
        t.observe(Vec3::ZERO, 20.0, true, 7); // second spin
        assert_eq!((t.walls, t.spins, t.bumps), (2, 2, 1));
        assert_eq!(t.score(), 2.0 * 100.0 + 2.0 * 25.0 + 60.0);
    }

    fn board(player: f32, rivals: &[(&str, f32)]) -> StadiumScoreboard {
        let mut b = StadiumScoreboard::default();
        b.begin(StadiumEventKind::HighJump, 60.0);
        b.player_score = player;
        b.rival_scores = rivals
            .iter()
            .map(|(n, s)| ((*n).to_owned(), "Machine".to_owned(), *s))
            .collect();
        b
    }

    #[test]
    fn podium_ranks_descending() {
        let b = board(50.0, &[("Ari", 80.0), ("Bo", 20.0), ("Cy", 65.0)]);
        let (rank, podium) = b.build_podium("You", "Comet");
        assert_eq!(rank, 3);
        let names: Vec<_> = podium.iter().map(|p| p.name.as_str()).collect();
        assert_eq!(names, ["Ari", "Cy", "You", "Bo"]);
        assert_eq!(
            podium.iter().map(|p| p.rank).collect::<Vec<_>>(),
            [1, 2, 3, 4]
        );
        assert!(podium[2].is_player);
        assert_eq!(podium[0].metric_label, "80.0 m");
    }

    #[test]
    fn podium_ties_favor_player_then_name() {
        let b = board(70.0, &[("Zed", 70.0), ("Abe", 70.0), ("Mo", 10.0)]);
        let (rank, podium) = b.build_podium("You", "Comet");
        assert_eq!(rank, 1);
        let names: Vec<_> = podium.iter().map(|p| p.name.as_str()).collect();
        assert_eq!(names, ["You", "Abe", "Zed", "Mo"]);
    }

    #[test]
    fn podium_nan_scores_rank_last() {
        let b = board(f32::NAN, &[("A", 5.0), ("B", f32::INFINITY), ("C", 1.0)]);
        let (rank, podium) = b.build_podium("You", "Comet");
        assert_eq!(podium.len(), 4);
        assert_eq!(podium[0].name, "A");
        assert_eq!(podium[1].name, "C");
        assert_eq!(rank, 3); // player (NaN -> 0) ties B (inf -> 0) and wins the tie
        assert_eq!(podium[3].name, "B");
        assert!(podium.iter().all(|p| !p.metric_label.contains("NaN")));
    }

    #[test]
    fn scoreboard_formatting_and_reset() {
        let mut b = StadiumScoreboard::default();
        b.begin(StadiumEventKind::DestructionDerby, 60.0);
        b.player_score = 359.6;
        assert_eq!(b.formatted_player_score(), "360 pts");
        b.begin(StadiumEventKind::DragRace, f32::NAN);
        b.player_score = 212.34;
        assert_eq!(b.formatted_player_score(), "212.3 km/h");
        assert_eq!(b.remaining_secs, 0.0);
        assert!(b.active);
        b.reset();
        assert!(!b.active && b.rival_scores.is_empty());
    }

    #[test]
    fn rival_picker_excludes_player_and_is_deterministic() {
        let data = GameData::load_embedded();
        let picks = pick_rival_machines(&data.machines, "comet_star", 9);
        assert_eq!(picks.len(), STADIUM_RIVAL_COUNT);
        assert_eq!(picks, pick_rival_machines(&data.machines, "comet_star", 9));
        assert!(picks.iter().all(|&i| data.machines[i].id != "comet_star"));
        let mut uniq = picks.clone();
        uniq.sort_unstable();
        uniq.dedup();
        assert_eq!(uniq.len(), picks.len());
        assert!(pick_rival_machines(&[], "x", 1).is_empty());
    }
}
