use bevy::core_pipeline::tonemapping::Tonemapping;
use bevy::ecs::query::QueryData;
use bevy::ecs::system::SystemParam;
use bevy::prelude::*;

use super::{
    animator::PlayerAnimRuntime,
    app_state::{AppState, MatchSummary, PendingSessionReset, PodiumEntry, SessionStats},
    feel_vfx::PlayerFeelVfxSignals,
    free_run::{FreeRunState, free_run_controls},
    menu::format_race_time,
    model,
    rivals::LiveStandings,
    schedule::StarstrideSet,
    wasm_perf::{ActiveEffectiveSpec, atmospheric_fog_for_track},
};
use crate::animation::{
    landing::{LandingAnimState, LandingGrade, evaluate_landing},
    secondary_motion::SecondaryMotionState,
    state_machine::AnimStateMachine,
};
use crate::config::{GameData, TrackMode};
use crate::game::world::{BoostPad, LaunchRamp};
use crate::items::CollectedPatches;
use crate::mechanics::combat::QUICK_SPIN_ATTACK_RADIUS;
use crate::mechanics::{
    abilities::{
        AbilityRuntime, activate_equipped_ability, activate_signature_ability, step_ability_runtime,
    },
    anim_vfx::AnimVfxState,
    camera_feel::{CameraFeelInputs, EnhancedCameraState},
    city_trial::{CityTrialMatch, CityTrialNotification},
    combat::QuickSpinState,
    drift::{DriftPhysicsState, WALL_REBOUND_WINDOW, step_air_ride_drift_with_charge},
    flight::{
        FlightState, FlightStatus, SKY_RING_ENERGY_REFILL, UPDRAFT_ENERGY_REFILL_PER_SEC,
        derive_flight_tuning, speed_kmh, step_finite_flight,
    },
    flight_assist::{FlightAssistState, PreTouchdownReadiness, step_flight_assist},
    input_conditioning::{InputConditioner, RawControlInput},
    juice::{AudioCue, AudioCueQueue, MachineJuiceState},
    perf_cache::{CachedTerrainSample, TerrainSampleCache},
    racing::{RaceEvent, RaceProgress},
    rail_feel::{RailFeelConfig, RailFeelState, RailSpatialIndex, step_enhanced_rail_feel},
    rails::{RailGrindState, RailNetwork, RailStepOutcome},
    terrain::{BiomeId, TerrainField, slope_alignment_quat},
    touchdown_feedback::TouchdownFeedbackState,
    wall_collision::{
        DynamicSolidVolumes, SUPPORT_STEP_TOLERANCE, WorldCollisionMap, closest_sweep_point_to_box,
        destructible_wall_solid, garage_door_solid, resolve_wall_collisions_swept_with,
    },
};
use crate::physics::HoverKinematics;
use crate::world_interact::{
    cannons::{CannonEvent, CannonFlightState, CannonNetwork, step_cannon_flight},
    destructibles::{
        DestructibleCatalog, DestructibleWall, WALL_CONTACT_MARGIN, WallHitOutcome,
        strike_destructible_wall,
    },
    garages::{GarageCatalog, GarageEvent, step_garage},
    geysers::AirCurrentField,
    mega_terrain::MegaTerrainField,
    moving_platforms::{MovingPlatformRegistry, carry_rider_if_on_platform},
    sky_rings::{SkyComboState, SkyRingNetwork, check_sky_rings},
    streaming::ChunkStreamingState,
    switches::{
        SwitchBridgeNetwork, SwitchEvent, sample_bridge_surface, step_switches_and_bridges,
    },
};

#[derive(SystemParam)]
struct MegaWorldParams<'w> {
    mega_terrain: Res<'w, MegaTerrainField>,
    terrain_cache: ResMut<'w, TerrainSampleCache>,
    garages: ResMut<'w, GarageCatalog>,
    cannons: Res<'w, CannonNetwork>,
    destructibles: ResMut<'w, DestructibleCatalog>,
    switch_bridges: ResMut<'w, SwitchBridgeNetwork>,
    sky_rings: ResMut<'w, SkyRingNetwork>,
    air_currents: Res<'w, AirCurrentField>,
    moving_platforms: ResMut<'w, MovingPlatformRegistry>,
    streaming: ResMut<'w, ChunkStreamingState>,
}

#[derive(SystemParam)]
struct PhysicsResources<'w> {
    game_data: ResMut<'w, GameData>,
    active_spec: Res<'w, ActiveEffectiveSpec>,
    terrain: Res<'w, TerrainField>,
    rails: Res<'w, RailNetwork>,
    rail_spatial: Res<'w, RailSpatialIndex>,
    collision_map: Res<'w, WorldCollisionMap>,
    dynamic_solids: ResMut<'w, DynamicSolidVolumes>,
    city_trial: ResMut<'w, CityTrialMatch>,
    audio_queue: ResMut<'w, AudioCueQueue>,
    session_stats: ResMut<'w, SessionStats>,
    standings: Res<'w, LiveStandings>,
    summary: ResMut<'w, MatchSummary>,
    next_state: ResMut<'w, NextState<AppState>>,
}

#[derive(QueryData)]
#[query_data(mutable)]
struct PlayerDriveQuery {
    kin: &'static mut HoverKinematics,
    transform: &'static mut Transform,
    patches: &'static mut CollectedPatches,
    rail_state: &'static mut RailGrindState,
    rail_feel: &'static mut RailFeelState,
    spin_state: &'static mut QuickSpinState,
    ability_rt: &'static mut AbilityRuntime,
    race_progress: &'static mut RaceProgress,
    juice_state: &'static mut MachineJuiceState,
    cannon_state: &'static mut CannonFlightState,
    sky_combo: &'static mut SkyComboState,
    flight_state: &'static mut FlightState,
    flight_assist: &'static mut FlightAssistState,
    drift: &'static mut DriftPhysicsState,
    feedback: &'static mut TouchdownFeedbackState,
    input_cond: &'static mut InputConditioner,
    feel_vfx: &'static mut PlayerFeelVfxSignals,
    ctrl_snapshot: &'static mut RacerControlSnapshot,
}

#[derive(QueryData)]
#[query_data(mutable)]
struct PlayerResetQuery {
    kin: &'static mut HoverKinematics,
    transform: &'static mut Transform,
    patches: &'static mut CollectedPatches,
    rail_state: &'static mut RailGrindState,
    rail_feel: &'static mut RailFeelState,
    spin_state: &'static mut QuickSpinState,
    ability_rt: &'static mut AbilityRuntime,
    race_progress: &'static mut RaceProgress,
    juice_state: &'static mut MachineJuiceState,
    cannon_state: &'static mut CannonFlightState,
    sky_combo: &'static mut SkyComboState,
    flight_state: &'static mut FlightState,
    flight_assist: &'static mut FlightAssistState,
    drift: &'static mut DriftPhysicsState,
    feedback: &'static mut TouchdownFeedbackState,
    input_cond: &'static mut InputConditioner,
    feel_vfx: &'static mut PlayerFeelVfxSignals,
    ctrl_snapshot: &'static mut RacerControlSnapshot,
    anim_sm: &'static mut AnimStateMachine,
    landing_anim: &'static mut LandingAnimState,
    secondary: &'static mut SecondaryMotionState,
    anim_vfx: &'static mut AnimVfxState,
    anim_rt: &'static mut PlayerAnimRuntime,
}

pub struct RacerPlugin;

impl Plugin for RacerPlugin {
    fn build(&self, app: &mut App) {
        app.init_resource::<DynamicSolidVolumes>()
            .add_systems(Startup, spawn_player_and_camera)
            .add_systems(
                Update,
                (
                    super::world::switch_map,
                    sync_visuals,
                    reset_player_on_session_start,
                )
                    .chain()
                    .in_set(StarstrideSet::WorldSync),
            )
            .add_systems(
                Update,
                (
                    handle_controls,
                    apply_free_run_warp.after(free_run_controls),
                )
                    .run_if(in_state(AppState::Playing))
                    .in_set(StarstrideSet::Input),
            )
            .add_systems(
                Update,
                (drive_player_racer, super::world::update_pickups)
                    .chain()
                    .run_if(in_state(AppState::Playing))
                    .in_set(StarstrideSet::Physics),
            )
            .add_systems(Update, update_follow_camera.in_set(StarstrideSet::Camera));
    }
}

#[derive(Component)]
pub struct PlayerRacer;

#[derive(Component)]
pub struct MachineVisual;

#[derive(Component)]
pub struct MachineModelRoot;

#[derive(Component)]
pub struct RiderModelRoot;

#[derive(Component, Debug, Clone)]
pub struct RacerControlSnapshot {
    pub steer: f32,
    pub pitch: f32,
    pub action_held: bool,
    pub just_triggered_signature: bool,
    pub surface_normal: Vec3,
    pub landing_event: Option<(LandingGrade, f32)>,
}

impl Default for RacerControlSnapshot {
    fn default() -> Self {
        Self {
            steer: 0.0,
            pitch: 0.0,
            action_held: false,
            just_triggered_signature: false,
            surface_normal: Vec3::Y,
            landing_event: None,
        }
    }
}

#[derive(Component)]
pub struct FollowCamera;

fn spawn_player_and_camera(mut commands: Commands, game_data: Res<GameData>) {
    let track = game_data.active_track();
    let spawn_pos = Vec3::from_array(track.spawn);
    let spawn_yaw = track.spawn_yaw_deg.to_radians();
    let kinematics = HoverKinematics::at_spawn(spawn_pos, spawn_yaw);

    commands.spawn((
        (
            PlayerRacer,
            CollectedPatches::default(),
            RailGrindState::default(),
            RailFeelState::default(),
            QuickSpinState::default(),
            AbilityRuntime::default(),
            RaceProgress::for_track(track),
            MachineJuiceState::new(),
        ),
        (
            CannonFlightState::default(),
            SkyComboState::default(),
            FlightState::default(),
            FlightAssistState::default(),
            DriftPhysicsState::default(),
            TouchdownFeedbackState::default(),
            InputConditioner::default(),
            PlayerFeelVfxSignals::default(),
        ),
        (
            RacerControlSnapshot::default(),
            AnimStateMachine::default(),
            LandingAnimState::default(),
            SecondaryMotionState::default(),
            AnimVfxState::default(),
            PlayerAnimRuntime::default(),
            kinematics.clone(),
            kinematics.transform(),
            Visibility::default(),
        ),
    ));

    let cam_entity = commands
        .spawn((
            FollowCamera,
            EnhancedCameraState::new(),
            Camera3d::default(),
            // Bevy's default (TonyMcMapface) needs the `tonemapping_luts` feature,
            // which is disabled to keep the WASM small. This LUT-free curve (same
            // author) gives a near-identical neutral look.
            Tonemapping::SomewhatBoringDisplayTransform,
            Projection::Perspective(PerspectiveProjection {
                far: 2200.0,
                ..default()
            }),
            atmospheric_fog_for_track(track.sky_color, track.arena_radius),
            Transform::from_translation(spawn_pos + Vec3::new(0.0, 6.0, 14.0))
                .looking_at(spawn_pos, Vec3::Y),
        ))
        .id();

    #[cfg(target_arch = "wasm32")]
    commands.entity(cam_entity).insert(Msaa::Off);
    #[cfg(not(target_arch = "wasm32"))]
    let _ = cam_entity;
}

fn sync_visuals(
    mut commands: Commands,
    server: Res<AssetServer>,
    data: Res<GameData>,
    mut racer: Single<(Entity, &mut MachineJuiceState), With<PlayerRacer>>,
    visuals: Query<Entity, With<MachineVisual>>,
    mut previous: Local<Option<(usize, usize)>>,
) {
    let selected = (data.active_machine_index, data.active_character_index);
    if *previous == Some(selected) {
        return;
    }
    *previous = Some(selected);
    for entity in &visuals {
        commands.entity(entity).despawn();
    }
    let machine = data.active_machine();
    let rider = data.active_character();
    racer.1.winged_rider = rider.id == "mr_flying_jelly_bean" || rider.id == "nimba";
    commands.spawn((
        ChildOf(racer.0),
        MachineVisual,
        MachineModelRoot,
        model(
            &server,
            &machine.model,
            Vec3::new(1.8, 0.32, 2.3),
            machine.primary_color,
        ),
    ));
    commands.spawn((
        ChildOf(racer.0),
        MachineVisual,
        RiderModelRoot,
        model(
            &server,
            &rider.model,
            Vec3::splat(0.75),
            rider.primary_color,
        ),
        Transform::from_xyz(0., 0.35, 0.05),
    ));
}

fn reset_racer_components(
    r: &mut PlayerResetQueryItem<'_, '_>,
    track: &crate::config::TrackSpec,
    clear_patches: bool,
) {
    let spawn_kin = HoverKinematics::at_spawn(track.spawn.into(), track.spawn_yaw_deg.to_radians());
    reset_racer_components_at(r, track, spawn_kin, clear_patches);
}

/// Resets every per-run racer component and places the rider at `spawn_kin`.
fn reset_racer_components_at(
    r: &mut PlayerResetQueryItem<'_, '_>,
    track: &crate::config::TrackSpec,
    spawn_kin: HoverKinematics,
    clear_patches: bool,
) {
    *r.transform = spawn_kin.transform();
    *r.kin = spawn_kin;
    if clear_patches {
        *r.patches = CollectedPatches::default();
    }
    *r.rail_state = RailGrindState::default();
    r.rail_feel.reset();
    *r.spin_state = QuickSpinState::default();
    *r.ability_rt = AbilityRuntime::default();
    *r.race_progress = RaceProgress::for_track(track);
    let winged = r.juice_state.winged_rider;
    *r.juice_state = MachineJuiceState::new().with_winged_rider(winged);
    *r.cannon_state = CannonFlightState::default();
    *r.sky_combo = SkyComboState::default();
    r.flight_state.reset_grounded();
    r.flight_assist.reset();
    r.drift.reset();
    r.feedback.reset();
    let invert = r.input_cond.invert_keyboard_pitch;
    r.input_cond.reset();
    r.input_cond.invert_keyboard_pitch = invert;
    *r.feel_vfx = PlayerFeelVfxSignals::default();
    *r.ctrl_snapshot = RacerControlSnapshot::default();
    *r.anim_sm = AnimStateMachine::default();
    *r.landing_anim = LandingAnimState::default();
    *r.secondary = SecondaryMotionState::default();
    *r.anim_vfx = AnimVfxState::default();
    let spawned = r.anim_rt.vfx_spawned;
    *r.anim_rt = PlayerAnimRuntime {
        vfx_spawned: spawned,
        ..Default::default()
    };
}

fn reset_player_on_session_start(
    data: Res<GameData>,
    pending: Res<PendingSessionReset>,
    mut city_trial: ResMut<CityTrialMatch>,
    mut racer_q: Query<PlayerResetQuery, With<PlayerRacer>>,
    mut cam_q: Query<&mut EnhancedCameraState, With<FollowCamera>>,
    mut prev_track: Local<Option<usize>>,
) {
    let track_changed = *prev_track != Some(data.active_track_index);
    *prev_track = Some(data.active_track_index);
    if !pending.requested && !track_changed {
        return;
    }
    let track = data.active_track();
    if let Ok(mut r) = racer_q.single_mut() {
        reset_racer_components(&mut r, track, pending.requested || track_changed);
    }
    if let Ok(mut cam) = cam_q.single_mut() {
        cam.reset();
    }
    if pending.requested && track.mode.is_open_world() {
        // Free Run keeps the match idle (untimed, never reaches the Stadium).
        *city_trial = CityTrialMatch::default();
        if track.mode == TrackMode::CityTrial {
            city_trial.start_round();
        }
    }
}

/// Teleports the player to a Free Run warp hub / respawn point with zero
/// velocity, keeping patches (and every Free Run discovery) intact.
fn apply_free_run_warp(
    data: Res<GameData>,
    free_run: Option<ResMut<FreeRunState>>,
    mut racer_q: Query<PlayerResetQuery, With<PlayerRacer>>,
    mut cam_q: Query<&mut EnhancedCameraState, With<FollowCamera>>,
) {
    let Some(warp) = free_run.and_then(|mut f| f.pending_warp.take()) else {
        return;
    };
    if let Ok(mut r) = racer_q.single_mut() {
        let kin = HoverKinematics::at_spawn(warp.position, warp.yaw_rad);
        reset_racer_components_at(&mut r, data.active_track(), kin, false);
    }
    if let Ok(mut cam) = cam_q.single_mut() {
        cam.reset();
    }
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn handle_controls(
    keys: Res<ButtonInput<KeyCode>>,
    mut data: ResMut<GameData>,
    mut audio_queue: ResMut<AudioCueQueue>,
    mut pending_reset: ResMut<PendingSessionReset>,
    mut racer_q: Query<PlayerResetQuery, With<PlayerRacer>>,
    mut cam_q: Query<&mut EnhancedCameraState, With<FollowCamera>>,
) {
    // Free Run owns TAB / M / R (machine swap, respawn) in `free_run.rs`.
    let free_run = data.active_track().mode.is_free_run();
    if !free_run && keys.just_pressed(KeyCode::Tab) {
        data.cycle_machine();
        audio_queue.push(AudioCue::MachineSwap);
    }
    if keys.just_pressed(KeyCode::KeyC) {
        data.cycle_character();
    }
    if keys.just_pressed(KeyCode::KeyP)
        && let Ok(mut r) = racer_q.single_mut()
    {
        r.input_cond.toggle_pitch_inversion();
    }
    if free_run {
        return;
    }
    let switching = keys.just_pressed(KeyCode::KeyM);
    if switching {
        data.cycle_track();
    }
    if switching || keys.just_pressed(KeyCode::KeyR) {
        let track = data.active_track();
        if let Ok(mut r) = racer_q.single_mut() {
            reset_racer_components(&mut r, track, switching);
        }
        if let Ok(mut cam) = cam_q.single_mut() {
            cam.reset();
        }
        pending_reset.request(track.mode == TrackMode::AirRide);
    }
}

/// Collision radius of the player machine against solid world geometry (m).
pub const PLAYER_COLLISION_RADIUS: f32 = 1.35;

/// Strike every destructible wall the racer touched anywhere along its move
/// from `prev_pos` this frame (so a fast racer can't skip a wall between two
/// frames), handling shatter rewards. Walls that survive stay solid and are
/// collided with by the swept solver.
fn strike_destructibles_along_sweep(
    walls: &mut [DestructibleWall],
    prev_pos: Vec3,
    r: &mut PlayerDriveQueryItem<'_, '_>,
    res: &mut PhysicsResources<'_>,
) {
    let spinning = r.spin_state.is_spinning();
    let reach = if spinning {
        QUICK_SPIN_ATTACK_RADIUS.max(WALL_CONTACT_MARGIN)
    } else {
        WALL_CONTACT_MARGIN
    };
    for wall in walls {
        if wall.broken {
            continue;
        }
        let probe = closest_sweep_point_to_box(
            prev_pos,
            r.kin.position,
            wall.position - wall.half_extents,
            wall.position + wall.half_extents,
            reach,
        );
        if let WallHitOutcome::Shattered { .. } = strike_destructible_wall(
            wall,
            probe,
            r.kin.forward_speed,
            spinning,
            r.patches.offense,
        ) {
            res.audio_queue.push(AudioCue::WallShatter);
            if let Some(patch) = res.game_data.items.stat_patches.first() {
                r.patches.collect(patch);
            }
        }
    }
}

fn biome_display_name(biome: BiomeId) -> &'static str {
    match biome {
        BiomeId::City => "City Downtown",
        BiomeId::Forest => "Whisperwood Forest",
        BiomeId::Volcano => "Magma Volcano",
        BiomeId::Western => "Redrock Frontier",
        BiomeId::Harbor => "Coastal Harbor",
        BiomeId::SkyGarden => "Floating Sky Garden",
        BiomeId::Cavern => "Crystal Cavern",
    }
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn drive_player_racer(
    time: Res<Time>,
    keys: Res<ButtonInput<KeyCode>>,
    gamepads: Query<&Gamepad>,
    mut res: PhysicsResources,
    mut mega: MegaWorldParams,
    boost_pads: Query<(&Transform, &BoostPad), Without<PlayerRacer>>,
    ramps: Query<(&Transform, &LaunchRamp), Without<PlayerRacer>>,
    mut racer_q: Query<PlayerDriveQuery, With<PlayerRacer>>,
    mut geyser_sfx_cd: Local<f32>,
    mut prev_grounded: Local<bool>,
    mut prev_vert_vel: Local<f32>,
    mut air_time: Local<f32>,
) {
    let Ok(mut r) = racer_q.single_mut() else {
        return;
    };

    let raw_dt = time.delta_secs().clamp(0.0, 0.05);
    let elapsed = time.elapsed_secs();
    *geyser_sfx_cd = (*geyser_sfx_cd - raw_dt).max(0.0);

    // Hitstop micro-freeze on Perfect Landings & Wall Slams (capped <= 40 ms).
    let dt = r.feedback.step(raw_dt);
    r.ctrl_snapshot.landing_event = None;
    r.feel_vfx.wall_scrape_timer = (r.feel_vfx.wall_scrape_timer - raw_dt).max(0.0);

    if dt <= 0.0 {
        return;
    }

    let prev_pos = r.kin.position;
    let pre_step_charge = r.kin.charge;

    // 1. Sample raw keyboard + gamepad inputs & condition them cleanly.
    let mut key_steer = 0.0;
    if keys.pressed(KeyCode::KeyA) || keys.pressed(KeyCode::ArrowLeft) {
        key_steer -= 1.0;
    }
    if keys.pressed(KeyCode::KeyD) || keys.pressed(KeyCode::ArrowRight) {
        key_steer += 1.0;
    }
    let mut key_pitch = 0.0;
    if keys.pressed(KeyCode::KeyS) || keys.pressed(KeyCode::ArrowDown) {
        key_pitch += 1.0;
    }
    if keys.pressed(KeyCode::KeyW) || keys.pressed(KeyCode::ArrowUp) {
        key_pitch -= 1.0;
    }
    let mut action_held = keys.pressed(KeyCode::Space) || keys.pressed(KeyCode::KeyJ);
    let mut action_just_released =
        keys.just_released(KeyCode::Space) || keys.just_released(KeyCode::KeyJ);
    let mut spin_pressed = keys.pressed(KeyCode::KeyE);
    let mut spin_just_pressed = keys.just_pressed(KeyCode::KeyE);
    let mut ability_pressed = keys.just_pressed(KeyCode::KeyQ) || keys.just_pressed(KeyCode::KeyF);
    let mut sig_pressed =
        keys.just_pressed(KeyCode::ShiftLeft) || keys.just_pressed(KeyCode::ShiftRight);
    let mut garage_swap_held = keys.pressed(KeyCode::KeyG);

    let mut pad_steer: f32 = 0.0;
    let mut pad_pitch: f32 = 0.0;
    for gamepad in &gamepads {
        if let Some(sx) = gamepad.get(GamepadAxis::LeftStickX)
            && sx.abs() > pad_steer.abs()
        {
            pad_steer = sx;
        }
        if let Some(sy) = gamepad.get(GamepadAxis::LeftStickY)
            && sy.abs() > pad_pitch.abs()
        {
            pad_pitch = -sy;
        }
        if gamepad.pressed(GamepadButton::South) {
            action_held = true;
        }
        if gamepad.just_released(GamepadButton::South) {
            action_just_released = true;
        }
        if gamepad.pressed(GamepadButton::West) {
            spin_pressed = true;
        }
        if gamepad.just_pressed(GamepadButton::West) {
            spin_just_pressed = true;
        }
        if gamepad.just_pressed(GamepadButton::East) {
            ability_pressed = true;
        }
        if gamepad.just_pressed(GamepadButton::North) {
            sig_pressed = true;
        }
        if gamepad.pressed(GamepadButton::RightTrigger) {
            garage_swap_held = true;
        }
    }

    let conditioned = r.input_cond.step(
        RawControlInput {
            key_steer,
            key_pitch,
            pad_steer,
            pad_pitch,
            action_held,
            action_just_released,
            spin_pressed,
            spin_just_pressed,
        },
        dt,
    );
    let mut input = conditioned.rider_input;
    if r.kin.grounded && !input.action_just_released && r.kin.charge > 0.12 {
        input.action_just_released = r.input_cond.consume_buffered_release();
    }

    let is_open_world = res.game_data.active_track().mode.is_open_world();

    // 2. Quick-Spin & Abilities.
    let spin_trigger = conditioned.spin_active || r.input_cond.consume_buffered_spin();
    if r.spin_state.step_quick_spin(input.steer, spin_trigger, dt) {
        res.audio_queue.push(AudioCue::QuickSpin);
    }

    step_ability_runtime(&mut r.ability_rt, dt);
    if ability_pressed
        && let Some(id) = r.patches.ability.as_deref()
        && let Some(spec) = res.game_data.ability_by_id(id)
    {
        let outcome = activate_equipped_ability(&mut r.ability_rt, spec, &mut r.kin);
        if outcome.activated {
            res.audio_queue.push(AudioCue::AbilityCast);
        }
    }
    let mut sig_triggered = false;
    if sig_pressed
        && activate_signature_ability(
            &mut r.ability_rt,
            &res.game_data.active_character().signature_ability,
            &mut r.kin,
        )
    {
        res.audio_queue.push(AudioCue::AbilityCast);
        sig_triggered = true;
    }

    // 3. Cached effective spec + cached terrain sample (zero per-frame heap alloc!).
    let mut spec = res.active_spec.spec().clone();
    if is_open_world {
        mega.moving_platforms.step_all(elapsed, dt);
        for ev in step_switches_and_bridges(
            &mut mega.switch_bridges,
            r.kin.position,
            r.spin_state.is_spinning(),
            dt,
        ) {
            if matches!(ev, SwitchEvent::Activated { .. }) {
                res.audio_queue.push(AudioCue::SwitchChime);
                res.audio_queue.push(AudioCue::BridgeExtend);
            }
        }
    }

    let sample = mega
        .terrain_cache
        .sample_or_insert_with(r.kin.position, || {
            if is_open_world {
                let s = mega.mega_terrain.sample(r.kin.position);
                CachedTerrainSample {
                    height: s.height,
                    normal: s.normal,
                    surface: s.surface,
                    biome_label: s.biome.display_name(),
                }
            } else {
                let s = res.terrain.sample(r.kin.position);
                CachedTerrainSample {
                    height: s.height,
                    normal: s.normal,
                    surface: s.surface,
                    biome_label: biome_display_name(s.biome),
                }
            }
        });
    let mut ground_height = sample.height;
    let surface_normal = sample.normal;
    let surface_kind = sample.surface;
    let biome_label = sample.biome_label;

    if is_open_world {
        if let Some(bridge_y) = sample_bridge_surface(&mega.switch_bridges, r.kin.position) {
            ground_height = ground_height.max(bridge_y);
        }
        for platform in &mega.moving_platforms.platforms {
            let k = &mut *r.kin;
            if let Some(deck_y) = carry_rider_if_on_platform(&mut k.position, &mut k.yaw, platform)
            {
                ground_height = ground_height.max(deck_y);
            }
        }
    }
    // Solid rooftops / mesa tops / platforms the racer has landed on act as ground.
    if let Some(roof_y) = res
        .collision_map
        .support_height(r.kin.position, SUPPORT_STEP_TOLERANCE)
    {
        ground_height = ground_height.max(roof_y);
    }

    let surface = surface_kind.properties();
    spec.cruise_speed *= surface.speed_mult;
    spec.max_speed =
        (spec.max_speed * surface.speed_mult + r.ability_rt.speed_bonus).max(spec.cruise_speed);
    spec.turn_rate *= surface.grip_mult;
    spec.charge_rate *= surface.charge_mult * r.ability_rt.charge_rate_multiplier();

    // 4. Star Launch Cannons (single entry path via step_cannon_flight).
    let was_cannon_idle = r.cannon_state.is_idle();
    let cannon_event = if is_open_world {
        step_cannon_flight(&mut r.kin, &mut r.cannon_state, &mega.cannons, dt)
    } else {
        CannonEvent::None
    };
    if was_cannon_idle && !r.cannon_state.is_idle() {
        *r.rail_state = RailGrindState::default();
        r.rail_feel.reset();
        res.audio_queue.push(AudioCue::CannonCharge);
    }
    if matches!(cannon_event, CannonEvent::Fired(_)) {
        res.audio_queue.push(AudioCue::CannonFire);
    }

    // 5. Rails -> Flight + Flight Assist -> Hover + Kirby Air Ride Slip-Angle Drift -> Solid Wall Collision!
    let mut drift_intensity = 0.0_f32;
    let mut destructibles_struck = false;
    let mut drift_slip_sign = 0.0_f32;
    if !r.cannon_state.is_controlling() {
        let rail_cfg = RailFeelConfig::default();
        let (rail_outcome, rail_feel_out) = step_enhanced_rail_feel(
            &mut r.kin,
            &mut r.rail_state,
            &mut r.rail_feel,
            &res.rails,
            &res.rail_spatial,
            input,
            &spec,
            &rail_cfg,
            dt,
        );
        if rail_feel_out.just_attached {
            res.audio_queue.push(AudioCue::RailGrind);
        }
        if rail_feel_out.just_chained && rail_feel_out.combo_chain >= 2 {
            res.audio_queue.push(AudioCue::RailChain);
            r.feedback.on_rail_chain(rail_feel_out.combo_chain);
            res.session_stats.max_rail_chain = res
                .session_stats
                .max_rail_chain
                .max(rail_feel_out.combo_chain);
        }
        if rail_feel_out.just_exited_with_boost {
            res.audio_queue.push(AudioCue::BoostRelease);
        }

        if matches!(rail_outcome, RailStepOutcome::Grinding { .. }) {
            r.drift.sync_from_kinematics(&r.kin);
            r.flight_assist.reset();
            r.feel_vfx.show_align_halo = false;
        } else {
            let updraft_mult = res.city_trial.updraft_multiplier();
            if is_open_world {
                let accel =
                    mega.air_currents
                        .sample_acceleration(r.kin.position, elapsed, updraft_mult);
                if accel.length_squared() > 0.01 {
                    r.kin.vertical_velocity = (r.kin.vertical_velocity + accel.y * dt).min(48.0);
                    let horiz = Vec2::new(accel.x, accel.z);
                    if horiz.length_squared() > 0.01 {
                        r.kin.position.x += horiz.x * dt * 0.35;
                        r.kin.position.z += horiz.y * dt * 0.35;
                    }
                    if accel.y > 4.0 {
                        r.kin.grounded = false;
                        r.flight_state
                            .refill_energy(UPDRAFT_ENERGY_REFILL_PER_SEC * dt);
                        if *geyser_sfx_cd <= 0.0 {
                            res.audio_queue.push(AudioCue::GeyserWhoosh);
                            *geyser_sfx_cd = 1.6;
                        }
                    }
                }
            } else {
                let updraft = res.terrain.sample_updraft(r.kin.position) * updraft_mult;
                if updraft > 0.0 {
                    r.kin.vertical_velocity = (r.kin.vertical_velocity + updraft * dt).min(36.0);
                    r.kin.grounded = false;
                    r.flight_state
                        .refill_energy(UPDRAFT_ENERGY_REFILL_PER_SEC * dt);
                }
            }

            let was_grounded = r.flight_state.status == FlightStatus::Grounded;
            let prev_overdrive = r.kin.forward_speed >= spec.max_speed * 0.98;
            let flight_tuning = derive_flight_tuning(&spec, r.patches.glide);
            let flight_res = step_finite_flight(
                &r.kin,
                input,
                &spec,
                &flight_tuning,
                &mut r.flight_state,
                dt,
            );
            if was_grounded && flight_res.status == FlightStatus::Gliding {
                res.audio_queue.push(AudioCue::GlideWind);
            }
            if flight_res.just_entered_low_lift || flight_res.just_stalled {
                res.audio_queue.push(AudioCue::StallWarning);
            }

            // Step finite flight + hover kinematics, then apply flight assist (stall nose-drop,
            // fast-drop auto-leveling & pre-touchdown alignment halo).
            r.kin.step_with_flight(
                input,
                &spec,
                ground_height,
                dt,
                Some((flight_res.net_vertical_accel, flight_res.airspeed_drag)),
            );

            let assist_out = step_flight_assist(
                &mut r.kin,
                &mut r.flight_state,
                &mut r.flight_assist,
                input,
                &spec,
                ground_height,
                surface_normal,
                dt,
            );
            if assist_out.just_locked_perfect_align {
                res.audio_queue.push(AudioCue::AlignReady);
            }
            if assist_out.just_recovered_from_stall {
                r.feedback.on_stall_recovery();
            }
            r.feel_vfx.show_align_halo = assist_out.show_align_halo;
            r.feel_vfx.align_halo_quality = assist_out.alignment_quality;
            r.feel_vfx.align_halo_danger =
                assist_out.readiness == PreTouchdownReadiness::DangerNoseBonk;
            r.feedback
                .set_align_indicator(if assist_out.show_align_halo {
                    assist_out.alignment_quality
                } else {
                    0.0
                });

            // Authentic Kirby Air Ride 2D velocity + slip-angle drift step.
            let drift_out = step_air_ride_drift_with_charge(
                &mut r.kin,
                &mut r.drift,
                input,
                &spec,
                surface.grip_mult,
                pre_step_charge,
                dt,
            );
            drift_intensity = drift_out.drift_intensity;
            drift_slip_sign = drift_out.slip_angle_rad.signum();
            if drift_out.drift_tier >= 1 && r.kin.grounded && input.action_held {
                res.audio_queue.push(AudioCue::DriftTireScrape);
            }
            if drift_out.just_released_boost && drift_out.drift_tier >= 2 {
                r.feedback.on_drift_boost(drift_out.drift_tier);
            }

            // Destructible walls are struck along this frame's whole sweep: a ram or
            // Quick Spin that shatters one lets the racer through, anything else
            // leaves it standing, and a standing wall is solid below.
            if is_open_world {
                strike_destructibles_along_sweep(
                    &mut mega.destructibles.walls,
                    prev_pos,
                    &mut r,
                    &mut res,
                );
                destructibles_struck = true;
            }
            // Dynamic barriers this frame: unbroken destructible walls + garage doors
            // at their current roll-up height (reused buffer: no per-frame alloc).
            let solids = &mut res.dynamic_solids.volumes;
            solids.clear();
            solids.extend(
                mega.destructibles
                    .walls
                    .iter()
                    .filter_map(destructible_wall_solid),
            );
            solids.extend(mega.garages.garages.iter().filter_map(garage_door_solid));

            // Swept (anti-tunneling) solid collision from where the racer started this
            // frame: glancing spark slide vs head-on slam, rooftop landings.
            let mut vel_xz = r.drift.velocity_xz;
            if let Some(hit) = resolve_wall_collisions_swept_with(
                &mut r.kin,
                &mut vel_xz,
                prev_pos,
                &res.collision_map,
                &res.dynamic_solids.volumes,
                PLAYER_COLLISION_RADIUS,
                spec.weight,
                dt,
            ) {
                r.drift.velocity_xz = vel_xz;
                r.feel_vfx.wall_scrape_timer = 0.22;
                let right = r.kin.forward_xz().cross(Vec3::Y).normalize_or_zero();
                r.feel_vfx.wall_scrape_side = if hit.normal.dot(right) >= 0.0 {
                    -1.0
                } else {
                    1.0
                };
                if hit.is_head_on {
                    r.drift.trigger_wall_rebound(WALL_REBOUND_WINDOW);
                    res.audio_queue.push(AudioCue::WallSlam);
                } else if hit.scrape_intensity > 0.25 {
                    res.audio_queue.push(AudioCue::WallScrape);
                }
                r.feedback.on_wall_hit(hit.is_head_on, hit.impact_speed);
                res.session_stats.wall_scrapes = res.session_stats.wall_scrapes.saturating_add(1);
            }

            if !prev_overdrive && r.kin.forward_speed >= spec.max_speed * 0.98 {
                res.audio_queue.push(AudioCue::SpeedOverdrive);
            }
        }
    }

    r.feel_vfx.drift_sparks_intensity = drift_intensity;
    r.feel_vfx.drift_slip_sign = drift_slip_sign;

    // 6. Same-frame Touchdown Grading (so PerfectLanding/HardBonk suppress LandingThud cleanly!).
    if !r.kin.grounded {
        *air_time += dt;
    } else if !*prev_grounded {
        let impact_down = (-*prev_vert_vel).max(0.0);
        let grade = evaluate_landing(
            r.kin.pitch,
            r.kin.roll,
            surface_normal,
            impact_down,
            *air_time,
        );
        r.kin.forward_speed =
            (r.kin.forward_speed * grade.speed_multiplier()).min(spec.max_speed * 1.15);
        r.feedback.on_landing(grade, impact_down);
        match grade {
            LandingGrade::Perfect => {
                r.kin.boost_flash = r.kin.boost_flash.max(0.65);
                res.audio_queue.push(AudioCue::PerfectLanding);
                res.session_stats.perfect_landings += 1;
            }
            LandingGrade::NoseBonk => {
                res.audio_queue.push(AudioCue::HardBonk);
                res.session_stats.nose_bonks += 1;
            }
            LandingGrade::Clean | LandingGrade::Hard => {}
        }
        r.ctrl_snapshot.landing_event = Some((grade, impact_down));
        *air_time = 0.0;
    }
    *prev_grounded = r.kin.grounded;
    *prev_vert_vel = r.kin.vertical_velocity;

    // 7. Mega-Island interactive setpieces: Sky Boost Rings, Garages, Destructible Walls.
    if is_open_world {
        if !r.kin.grounded
            && check_sky_rings(
                prev_pos,
                &mut r.kin,
                spec.max_speed,
                &mut r.sky_combo,
                &mut mega.sky_rings,
                dt,
            )
            .is_some()
        {
            r.flight_state.refill_energy(SKY_RING_ENERGY_REFILL);
            res.audio_queue.push(AudioCue::SkyRingPass);
            r.feedback.on_sky_ring_chain(r.sky_combo.chain_count);
            res.session_stats.max_sky_combo =
                res.session_stats.max_sky_combo.max(r.sky_combo.chain_count);
        }

        let mut requested_machine_id: Option<String> = None;
        for garage in &mut mega.garages.garages {
            let outcome = step_garage(garage, r.kin.position, garage_swap_held, dt);
            for ev in &outcome.events {
                if matches!(ev, GarageEvent::DoorStartedOpening) {
                    res.audio_queue.push(AudioCue::GarageDoor);
                }
            }
            if let Some(mid) = outcome.swap_machine() {
                requested_machine_id = Some(mid.to_string());
            }
        }
        if let Some(mid) = requested_machine_id
            && let Some(idx) = res.game_data.machines.iter().position(|m| m.id == mid)
        {
            res.game_data.active_machine_index = idx;
            res.audio_queue.push(AudioCue::MachineSwap);
        }

        mega.destructibles.step_respawns(dt);
        if !destructibles_struck {
            // Rails / cannons skipped the solid solver; still let them break walls.
            strike_destructibles_along_sweep(
                &mut mega.destructibles.walls,
                prev_pos,
                &mut r,
                &mut res,
            );
        }

        let _ = mega.streaming.update_player(r.kin.position);
    }

    // 8. Arena perimeter boundary clamp.
    let track = res.game_data.active_track();
    let radius = track.arena_radius;
    let arena_limit = if radius > 0.0 { radius } else { 132.0 };
    let horizontal = Vec2::new(r.kin.position.x, r.kin.position.z);
    if horizontal.length_squared() > arena_limit * arena_limit {
        let boundary = horizontal.normalize() * arena_limit;
        r.kin.position.x = boundary.x;
        r.kin.position.z = boundary.y;
        r.kin.yaw = boundary.x.atan2(boundary.y);
        r.drift.sync_from_kinematics(&r.kin);
    }

    // 9. Boost pads & Launch ramps.
    let pad_mult = res.city_trial.boost_pad_multiplier();
    for (pad_tf, pad) in &boost_pads {
        let delta = r.kin.position - pad_tf.translation;
        if delta.x.abs() <= pad.half_extents.x + 1.0
            && delta.z.abs() <= pad.half_extents.z + 1.0
            && delta.y.abs() <= 2.8
        {
            r.kin
                .apply_boost_pad(pad.impulse * pad_mult, spec.max_speed);
        }
    }
    for (ramp_tf, ramp) in &ramps {
        let delta = r.kin.position - ramp_tf.translation;
        if delta.x.abs() <= ramp.half_extents.x + 1.0
            && delta.z.abs() <= ramp.half_extents.z + 1.0
            && delta.y.abs() <= 3.5
        {
            r.kin.launch_ramp(ramp.launch_velocity);
            r.flight_state.on_ramp_launch();
        }
    }

    // 10. Record peak speed & step mode-specific progression (City Trial vs Air Ride Finish -> Results!).
    res.session_stats
        .record_speed(speed_kmh(r.kin.forward_speed));
    res.session_stats.patches_collected = r.patches.count;

    match track.mode {
        TrackMode::CityTrial => {
            if res.city_trial.current_biome_label != biome_label {
                res.city_trial.set_biome_label(biome_label);
            }
            if matches!(
                res.city_trial.step(dt),
                Some(
                    CityTrialNotification::EventStarted(_)
                        | CityTrialNotification::StadiumStarted(_)
                )
            ) {
                res.audio_queue.push(AudioCue::EventAlert);
            }
        }
        // Untimed sandbox: no round clock, no Stadium Finale, no results.
        TrackMode::FreeRun => {}
        TrackMode::AirRide => match r
            .race_progress
            .update(r.kin.position, &track.checkpoints, dt)
        {
            RaceEvent::LapCompleted { .. } => {
                res.audio_queue.push(AudioCue::LapChime);
            }
            RaceEvent::RaceFinished { total_time } => {
                res.audio_queue.push(AudioCue::LapChime);
                let player_rank = res.standings.player_rank.max(1);
                let total_racers = res.standings.total_racers.max(1);
                let podium: Vec<PodiumEntry> = if res.standings.entries.is_empty() {
                    vec![PodiumEntry {
                        rank: 1,
                        name: res.game_data.active_character().name.clone(),
                        machine_name: res.game_data.active_machine().name.clone(),
                        metric_label: format_race_time(total_time),
                        is_player: true,
                    }]
                } else {
                    res.standings
                        .entries
                        .iter()
                        .map(|e| PodiumEntry {
                            rank: e.rank,
                            name: e.name.clone(),
                            machine_name: e.machine_name.clone(),
                            metric_label: if e.is_player {
                                format_race_time(total_time)
                            } else if e.finished {
                                format_race_time(e.total_time_secs)
                            } else {
                                format!("Lap {}", e.completed_laps + 1)
                            },
                            is_player: e.is_player,
                        })
                        .collect()
                };
                *res.summary = MatchSummary {
                    headline: if player_rank == 1 {
                        "1ST PLACE VICTORY!".to_string()
                    } else {
                        "RACE FINISHED!".to_string()
                    },
                    mode_label: "AIR RIDE".to_string(),
                    track_name: track.name.clone(),
                    player_rank,
                    total_racers,
                    total_time_secs: total_time,
                    best_lap_secs: r.race_progress.best_lap_secs,
                    stats: res.session_stats.clone(),
                    podium,
                };
                res.next_state.set(AppState::Results);
            }
            RaceEvent::CheckpointReached(_) | RaceEvent::None => {}
        },
    }

    // 11. Control snapshot + juice audio cues + root transform (non-uniform squash lives in animator.rs).
    r.ctrl_snapshot.steer = input.steer;
    r.ctrl_snapshot.pitch = input.pitch;
    r.ctrl_snapshot.action_held = input.action_held;
    r.ctrl_snapshot.just_triggered_signature = sig_triggered;
    r.ctrl_snapshot.surface_normal = surface_normal;

    let cues = r.juice_state.step_machine_juice(&r.kin, &spec, dt);
    res.audio_queue.extend(cues);

    let mut rot =
        if r.kin.grounded && !r.rail_state.is_grinding() && !r.cannon_state.is_controlling() {
            slope_alignment_quat(r.kin.yaw, surface_normal, r.kin.roll)
        } else {
            Quat::from_euler(EulerRot::YXZ, r.kin.yaw, r.kin.pitch, r.kin.roll)
        };
    if r.spin_state.is_spinning() {
        rot *= Quat::from_rotation_y(r.spin_state.spin_angle);
    }
    *r.transform = Transform {
        translation: r.kin.position,
        rotation: rot,
        scale: Vec3::ONE,
    };
}

/// World geometry the chase camera keeps clear of (colliders + terrain).
#[derive(SystemParam)]
struct CameraWorldParams<'w> {
    collision_map: Res<'w, WorldCollisionMap>,
    game_data: Res<'w, GameData>,
    terrain: Res<'w, TerrainField>,
    mega_terrain: Res<'w, MegaTerrainField>,
}

#[allow(clippy::type_complexity)]
fn update_follow_camera(
    time: Res<Time>,
    state: Res<State<AppState>>,
    active_spec: Res<ActiveEffectiveSpec>,
    world: CameraWorldParams,
    mut racer_q: Query<
        (
            &HoverKinematics,
            &DriftPhysicsState,
            &RailGrindState,
            &RailFeelState,
            &FlightAssistState,
            &mut TouchdownFeedbackState,
        ),
        With<PlayerRacer>,
    >,
    mut camera_q: Query<
        (&mut Transform, &mut EnhancedCameraState, &mut Projection),
        With<FollowCamera>,
    >,
) {
    let Ok((kin, drift, rail_state, rail_feel, flight_assist, mut feedback)) = racer_q.single_mut()
    else {
        return;
    };
    let Ok((mut cam_tf, mut cam_state, mut projection)) = camera_q.single_mut() else {
        return;
    };

    // Scenic orbiting showcase camera on MainMenu & Results screens!
    if matches!(state.get(), AppState::MainMenu | AppState::Results) {
        let angle = time.elapsed_secs() * 0.35;
        let offset = Vec3::new(angle.sin() * 11.5, 4.4, angle.cos() * 11.5);
        *cam_tf = Transform::from_translation(kin.position + offset)
            .looking_at(kin.position + Vec3::Y * 0.9, Vec3::Y);
        if let Projection::Perspective(persp) = projection.as_mut() {
            persp.fov = 56.0_f32.to_radians();
        }
        return;
    }

    let extra_shake = feedback.take_shake_trauma();
    let inputs = CameraFeelInputs {
        velocity_xz: drift.velocity_xz,
        slip_angle_rad: drift.slip_angle_rad,
        drift_intensity: drift.drift_intensity,
        is_grinding: rail_state.is_grinding(),
        rail_chain: rail_feel.combo_chain,
        time_to_ground_secs: flight_assist.time_to_ground_secs,
        alignment_quality: flight_assist.alignment_quality,
        extra_shake_trauma: extra_shake,
    };
    // Keep the chase eye above the terrain / hill skirt under it.
    let is_open_world = world.game_data.active_track().mode.is_open_world();
    let ground_under_eye = |eye: Vec3| -> f32 {
        if is_open_world {
            world.mega_terrain.sample(eye).height
        } else {
            world
                .terrain
                .sample_for_altitude(eye.x, eye.y, eye.z)
                .height
        }
    };
    let out = cam_state.step_in_world(
        kin,
        active_spec.spec(),
        inputs,
        Some(&world.collision_map),
        Some(&ground_under_eye),
        time.delta_secs(),
    );
    *cam_tf = out.transform();
    if let Projection::Perspective(persp) = projection.as_mut() {
        persp.fov = out.fov_radians();
    }
}
