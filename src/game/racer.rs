use bevy::ecs::system::SystemParam;
use bevy::prelude::*;

use super::{animator::PlayerAnimRuntime, model};
use crate::animation::{
    landing::LandingAnimState, secondary_motion::SecondaryMotionState,
    state_machine::AnimStateMachine,
};
use crate::config::{GameData, TrackMode};
use crate::game::world::{BoostPad, LaunchRamp};
use crate::items::{CollectedPatches, effective_machine_spec};
use crate::mechanics::{
    abilities::{
        AbilityRuntime, activate_equipped_ability, activate_signature_ability, step_ability_runtime,
    },
    anim_vfx::AnimVfxState,
    city_trial::{CityTrialMatch, CityTrialNotification},
    combat::QuickSpinState,
    flight::{
        FlightState, FlightStatus, SKY_RING_ENERGY_REFILL, UPDRAFT_ENERGY_REFILL_PER_SEC,
        derive_flight_tuning, step_finite_flight,
    },
    juice::{AudioCue, AudioCueQueue, CameraRigState, MachineJuiceState},
    racing::{RaceEvent, RaceProgress},
    rails::{
        DEFAULT_SNAP_RADIUS, RailGrindState, RailNetwork, RailStepOutcome, step_rail_grind,
        try_attach_rail,
    },
    terrain::{BiomeId, TerrainField, slope_alignment_quat},
};
use crate::physics::{HoverKinematics, RiderInput};
use crate::world_interact::{
    cannons::{
        CannonEvent, CannonFlightState, CannonNetwork, step_cannon_flight, try_enter_cannon,
    },
    destructibles::{DestructibleCatalog, WallHitOutcome, strike_destructible_wall},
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
    garages: ResMut<'w, GarageCatalog>,
    cannons: Res<'w, CannonNetwork>,
    destructibles: ResMut<'w, DestructibleCatalog>,
    switch_bridges: ResMut<'w, SwitchBridgeNetwork>,
    sky_rings: ResMut<'w, SkyRingNetwork>,
    air_currents: Res<'w, AirCurrentField>,
    moving_platforms: ResMut<'w, MovingPlatformRegistry>,
    streaming: ResMut<'w, ChunkStreamingState>,
}

pub struct RacerPlugin;

impl Plugin for RacerPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, spawn_player_and_camera)
            .add_systems(
                Update,
                (
                    handle_controls,
                    super::world::switch_map,
                    drive_player_racer,
                    super::world::update_pickups,
                    sync_visuals,
                    update_follow_camera,
                )
                    .chain(),
            );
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
}

impl Default for RacerControlSnapshot {
    fn default() -> Self {
        Self {
            steer: 0.0,
            pitch: 0.0,
            action_held: false,
            just_triggered_signature: false,
            surface_normal: Vec3::Y,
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
            QuickSpinState::default(),
            AbilityRuntime::default(),
            RaceProgress::for_track(track),
            MachineJuiceState::new(),
            CannonFlightState::default(),
            SkyComboState::default(),
            FlightState::default(),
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
    commands.spawn((
        FollowCamera,
        CameraRigState::new(),
        Camera3d::default(),
        Transform::from_translation(spawn_pos + Vec3::new(0.0, 6.0, 14.0))
            .looking_at(spawn_pos, Vec3::Y),
    ));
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

#[allow(clippy::type_complexity)]
fn handle_controls(
    keys: Res<ButtonInput<KeyCode>>,
    mut data: ResMut<GameData>,
    mut audio_queue: ResMut<AudioCueQueue>,
    mut racer: Single<
        (
            &mut HoverKinematics,
            &mut CollectedPatches,
            &mut RailGrindState,
            &mut QuickSpinState,
            &mut AbilityRuntime,
            &mut RaceProgress,
            &mut CannonFlightState,
            &mut SkyComboState,
            &mut FlightState,
        ),
        With<PlayerRacer>,
    >,
) {
    if keys.just_pressed(KeyCode::Tab) {
        data.cycle_machine();
        audio_queue.push(AudioCue::MachineSwap);
    }
    if keys.just_pressed(KeyCode::KeyC) {
        data.cycle_character();
    }
    let switching = keys.just_pressed(KeyCode::KeyM);
    if switching {
        data.cycle_track();
        *racer.1 = CollectedPatches::default();
        *racer.4 = AbilityRuntime::default();
    }
    if switching || keys.just_pressed(KeyCode::KeyR) {
        let track = data.active_track();
        *racer.0 = HoverKinematics::at_spawn(track.spawn.into(), track.spawn_yaw_deg.to_radians());
        *racer.2 = RailGrindState::default();
        *racer.3 = QuickSpinState::default();
        *racer.5 = RaceProgress::for_track(track);
        *racer.6 = CannonFlightState::default();
        *racer.7 = SkyComboState::default();
        racer.8.reset_grounded();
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
    mut game_data: ResMut<GameData>,
    terrain: Res<TerrainField>,
    rails: Res<RailNetwork>,
    mut city_trial: ResMut<CityTrialMatch>,
    mut audio_queue: ResMut<AudioCueQueue>,
    mut mega: MegaWorldParams,
    boost_pads: Query<(&Transform, &BoostPad), Without<PlayerRacer>>,
    ramps: Query<(&Transform, &LaunchRamp), Without<PlayerRacer>>,
    mut racer_query: Query<
        (
            &mut HoverKinematics,
            &mut Transform,
            &mut CollectedPatches,
            &mut RailGrindState,
            &mut QuickSpinState,
            &mut AbilityRuntime,
            &mut RaceProgress,
            &mut MachineJuiceState,
            &mut CannonFlightState,
            &mut SkyComboState,
            &mut FlightState,
            &mut RacerControlSnapshot,
        ),
        With<PlayerRacer>,
    >,
    mut geyser_sfx_cd: Local<f32>,
) {
    let Ok((
        mut kin,
        mut transform,
        mut patches,
        mut rail_state,
        mut spin_state,
        mut ability_rt,
        mut race_progress,
        mut juice_state,
        mut cannon_state,
        mut sky_combo,
        mut flight_state,
        mut ctrl_snapshot,
    )) = racer_query.single_mut()
    else {
        return;
    };

    let dt = time.delta_secs();
    let elapsed = time.elapsed_secs();
    *geyser_sfx_cd = (*geyser_sfx_cd - dt).max(0.0);
    let prev_pos = kin.position;

    let mut steer = 0.0;
    if keys.pressed(KeyCode::KeyA) || keys.pressed(KeyCode::ArrowLeft) {
        steer -= 1.0;
    }
    if keys.pressed(KeyCode::KeyD) || keys.pressed(KeyCode::ArrowRight) {
        steer += 1.0;
    }

    let mut pitch = 0.0;
    if keys.pressed(KeyCode::KeyS) || keys.pressed(KeyCode::ArrowDown) {
        pitch += 1.0;
    }
    if keys.pressed(KeyCode::KeyW) || keys.pressed(KeyCode::ArrowUp) {
        pitch -= 1.0;
    }

    let mut action_held = keys.pressed(KeyCode::Space) || keys.pressed(KeyCode::KeyJ);
    let mut action_just_released =
        keys.just_released(KeyCode::Space) || keys.just_released(KeyCode::KeyJ);
    let mut spin_pressed = keys.pressed(KeyCode::KeyE);
    let mut ability_pressed = keys.just_pressed(KeyCode::KeyQ) || keys.just_pressed(KeyCode::KeyF);
    let mut sig_pressed =
        keys.just_pressed(KeyCode::ShiftLeft) || keys.just_pressed(KeyCode::ShiftRight);
    let mut garage_swap_held = keys.pressed(KeyCode::KeyG);

    for gamepad in &gamepads {
        if let Some(stick_x) = gamepad.get(GamepadAxis::LeftStickX)
            && stick_x.abs() > 0.12
        {
            steer = stick_x;
        }
        if let Some(stick_y) = gamepad.get(GamepadAxis::LeftStickY)
            && stick_y.abs() > 0.12
        {
            pitch = -stick_y;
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

    let input = RiderInput {
        steer,
        pitch,
        action_held,
        action_just_released,
    };

    let is_city_trial = game_data.active_track().mode == TrackMode::CityTrial;

    // Quick-Spin attack (left-right wiggle or E / West button).
    if spin_state.step_quick_spin(steer, spin_pressed, dt) {
        audio_queue.push(AudioCue::QuickSpin);
    }

    // Active copy ability & character signature ability (including Mr. Flying Jelly Bean's sugar_flutter!).
    step_ability_runtime(&mut ability_rt, dt);
    if ability_pressed
        && let Some(id) = patches.ability.as_deref()
        && let Some(spec) = game_data.ability_by_id(id)
    {
        let outcome = activate_equipped_ability(&mut ability_rt, spec, &mut kin);
        if outcome.activated {
            audio_queue.push(AudioCue::AbilityCast);
        }
    }
    let mut sig_triggered = false;
    if sig_pressed
        && activate_signature_ability(
            &mut ability_rt,
            &game_data.active_character().signature_ability,
            &mut kin,
        )
    {
        audio_queue.push(AudioCue::AbilityCast);
        sig_triggered = true;
    }

    let mut spec = effective_machine_spec(
        game_data.active_machine(),
        game_data.active_character(),
        &patches,
    );

    // Step moving platforms & switches before terrain height sampling.
    if is_city_trial {
        mega.moving_platforms.step_all(elapsed, dt);
        for ev in step_switches_and_bridges(
            &mut mega.switch_bridges,
            kin.position,
            spin_state.is_spinning(),
            dt,
        ) {
            if matches!(ev, SwitchEvent::Activated { .. }) {
                audio_queue.push(AudioCue::SwitchChime);
                audio_queue.push(AudioCue::BridgeExtend);
            }
        }
    }

    // Sample exact 1,600 m Mega-Island heightfield on City Trial, or standard TerrainField on Air Ride.
    let (mut ground_height, surface_normal, surface_kind, biome_label) = if is_city_trial {
        let s = mega.mega_terrain.sample(kin.position);
        (s.height, s.normal, s.surface, s.biome.display_name())
    } else {
        let s = terrain.sample(kin.position);
        (s.height, s.normal, s.surface, biome_display_name(s.biome))
    };

    if is_city_trial {
        if let Some(bridge_y) = sample_bridge_surface(&mega.switch_bridges, kin.position) {
            ground_height = ground_height.max(bridge_y);
        }
        for platform in &mega.moving_platforms.platforms {
            let k = &mut *kin;
            if let Some(deck_y) = carry_rider_if_on_platform(&mut k.position, &mut k.yaw, platform)
            {
                ground_height = ground_height.max(deck_y);
            }
        }
    }

    let surface = surface_kind.properties();
    spec.cruise_speed *= surface.speed_mult;
    spec.max_speed =
        (spec.max_speed * surface.speed_mult + ability_rt.speed_bonus).max(spec.cruise_speed);
    spec.turn_rate *= surface.grip_mult;
    spec.charge_rate *= surface.charge_mult * ability_rt.charge_rate_multiplier();

    // Star Launch Cannons take ownership while charging/flying across the 1,600 m island.
    if is_city_trial
        && cannon_state.is_idle()
        && try_enter_cannon(&kin, &mut cannon_state, &mega.cannons).is_some()
    {
        *rail_state = RailGrindState::default();
        audio_queue.push(AudioCue::CannonCharge);
    }
    let cannon_event = if is_city_trial {
        step_cannon_flight(&mut kin, &mut cannon_state, &mega.cannons, dt)
    } else {
        CannonEvent::None
    };
    if matches!(cannon_event, CannonEvent::Fired(_)) {
        audio_queue.push(AudioCue::CannonFire);
    }

    if !cannon_state.is_controlling() {
        // Grind rails first; fall back to 3D hover + finite flight physics when not grinding.
        if !rail_state.is_grinding()
            && try_attach_rail(&kin, &mut rail_state, &rails, DEFAULT_SNAP_RADIUS)
        {
            audio_queue.push(AudioCue::RailGrind);
        }
        let rail_outcome = step_rail_grind(&mut kin, &mut rail_state, &rails, input, &spec, dt);
        if !matches!(rail_outcome, RailStepOutcome::Grinding { .. }) {
            let updraft_mult = city_trial.updraft_multiplier();
            if is_city_trial {
                let accel =
                    mega.air_currents
                        .sample_acceleration(kin.position, elapsed, updraft_mult);
                if accel.length_squared() > 0.01 {
                    kin.vertical_velocity = (kin.vertical_velocity + accel.y * dt).min(48.0);
                    let horiz = Vec2::new(accel.x, accel.z);
                    if horiz.length_squared() > 0.01 {
                        kin.position.x += horiz.x * dt * 0.35;
                        kin.position.z += horiz.y * dt * 0.35;
                    }
                    if accel.y > 4.0 {
                        kin.grounded = false;
                        flight_state.refill_energy(UPDRAFT_ENERGY_REFILL_PER_SEC * dt);
                        if *geyser_sfx_cd <= 0.0 {
                            audio_queue.push(AudioCue::GeyserWhoosh);
                            *geyser_sfx_cd = 1.6;
                        }
                    }
                }
            } else {
                let updraft = terrain.sample_updraft(kin.position) * updraft_mult;
                if updraft > 0.0 {
                    kin.vertical_velocity = (kin.vertical_velocity + updraft * dt).min(36.0);
                    kin.grounded = false;
                    flight_state.refill_energy(UPDRAFT_ENERGY_REFILL_PER_SEC * dt);
                }
            }

            let was_grounded = flight_state.status == FlightStatus::Grounded;
            let prev_overdrive = kin.forward_speed >= spec.max_speed * 0.98;
            let flight_tuning = derive_flight_tuning(&spec, patches.glide);
            let flight_res =
                step_finite_flight(&kin, input, &spec, &flight_tuning, &mut flight_state, dt);
            if was_grounded && flight_res.status == FlightStatus::Gliding {
                audio_queue.push(AudioCue::GlideWind);
            }
            if flight_res.just_entered_low_lift || flight_res.just_stalled {
                audio_queue.push(AudioCue::StallWarning);
            }
            kin.step_with_flight(
                input,
                &spec,
                ground_height,
                dt,
                Some((flight_res.net_vertical_accel, flight_res.airspeed_drag)),
            );
            if !prev_overdrive && kin.forward_speed >= spec.max_speed * 0.98 {
                audio_queue.push(AudioCue::SpeedOverdrive);
            }
        }
    }

    // Mega-Island interactive setpieces: Sky Boost Rings, Garages, Breakable Secret Walls & Streaming.
    if is_city_trial {
        if check_sky_rings(
            prev_pos,
            &mut kin,
            spec.max_speed,
            &mut sky_combo,
            &mut mega.sky_rings,
            dt,
        )
        .is_some()
        {
            flight_state.refill_energy(SKY_RING_ENERGY_REFILL);
            audio_queue.push(AudioCue::SkyRingPass);
        }

        let mut requested_machine_id: Option<String> = None;
        for garage in &mut mega.garages.garages {
            let outcome = step_garage(garage, kin.position, garage_swap_held, dt);
            for ev in &outcome.events {
                if matches!(ev, GarageEvent::DoorStartedOpening) {
                    audio_queue.push(AudioCue::GarageDoor);
                }
            }
            if let Some(mid) = outcome.swap_machine() {
                requested_machine_id = Some(mid.to_string());
            }
        }
        if let Some(mid) = requested_machine_id
            && let Some(idx) = game_data.machines.iter().position(|m| m.id == mid)
        {
            game_data.active_machine_index = idx;
            audio_queue.push(AudioCue::MachineSwap);
        }

        mega.destructibles.step_respawns(dt);
        for wall in &mut mega.destructibles.walls {
            match strike_destructible_wall(
                wall,
                kin.position,
                kin.forward_speed,
                spin_state.is_spinning(),
                patches.offense,
            ) {
                WallHitOutcome::Shattered { .. } => {
                    audio_queue.push(AudioCue::WallShatter);
                    if let Some(patch) = game_data.items.stat_patches.first() {
                        patches.collect(patch);
                    }
                }
                WallHitOutcome::BlockedBounce => {
                    kin.forward_speed *= 0.45;
                }
                WallHitOutcome::Cracked { .. } | WallHitOutcome::Missed => {}
            }
        }

        mega.streaming.update_player(kin.position);
    }

    // Keep player inside playable island/track bounds.
    let track = game_data.active_track();
    let radius = track.arena_radius;
    let arena_limit = if radius > 0.0 { radius } else { 132.0 };
    let horizontal = Vec2::new(kin.position.x, kin.position.z);
    if horizontal.length_squared() > arena_limit * arena_limit {
        let boundary = horizontal.normalize() * arena_limit;
        kin.position.x = boundary.x;
        kin.position.z = boundary.y;
        kin.yaw = boundary.x.atan2(boundary.y);
    }

    // Trigger boost pads (scaled by SuperBoostPads City Trial event!).
    let pad_mult = city_trial.boost_pad_multiplier();
    for (pad_tf, pad) in &boost_pads {
        let delta = kin.position - pad_tf.translation;
        if delta.x.abs() <= pad.half_extents.x + 1.0
            && delta.z.abs() <= pad.half_extents.z + 1.0
            && delta.y.abs() <= 2.8
        {
            kin.apply_boost_pad(pad.impulse * pad_mult, spec.max_speed);
        }
    }

    // Trigger jump/glide ramps.
    for (ramp_tf, ramp) in &ramps {
        let delta = kin.position - ramp_tf.translation;
        if delta.x.abs() <= ramp.half_extents.x + 1.0
            && delta.z.abs() <= ramp.half_extents.z + 1.0
            && delta.y.abs() <= 3.5
        {
            kin.launch_ramp(ramp.launch_velocity);
            flight_state.on_ramp_launch();
        }
    }

    // Step mode-specific controllers (City Trial timer/events vs Air Ride laps).
    match track.mode {
        TrackMode::CityTrial => {
            city_trial.set_biome_label(biome_label);
            if matches!(
                city_trial.step(dt),
                Some(
                    CityTrialNotification::EventStarted(_)
                        | CityTrialNotification::StadiumStarted(_)
                )
            ) {
                audio_queue.push(AudioCue::EventAlert);
            }
        }
        TrackMode::AirRide => {
            if matches!(
                race_progress.update(kin.position, &track.checkpoints, dt),
                RaceEvent::LapCompleted { .. } | RaceEvent::RaceFinished { .. }
            ) {
                audio_queue.push(AudioCue::LapChime);
            }
        }
    }

    // Snapshot frame controls & ground normal for the 15-state animation engine.
    ctrl_snapshot.steer = steer;
    ctrl_snapshot.pitch = pitch;
    ctrl_snapshot.action_held = action_held;
    ctrl_snapshot.just_triggered_signature = sig_triggered;
    ctrl_snapshot.surface_normal = surface_normal;

    // Juice, slope alignment & audio cues (non-uniform squash-and-stretch is applied to
    // MachineModelRoot by `animator.rs` so child sub-meshes and the rider never shear).
    let cues = juice_state.step_machine_juice(&kin, &spec, dt);
    audio_queue.extend(cues);

    let mut rot = if kin.grounded && !rail_state.is_grinding() && !cannon_state.is_controlling() {
        slope_alignment_quat(kin.yaw, surface_normal, kin.roll)
    } else {
        Quat::from_euler(EulerRot::YXZ, kin.yaw, kin.pitch, kin.roll)
    };
    if spin_state.is_spinning() {
        rot *= Quat::from_rotation_y(spin_state.spin_angle);
    }
    *transform = Transform {
        translation: kin.position,
        rotation: rot,
        scale: Vec3::ONE,
    };
}

fn update_follow_camera(
    time: Res<Time>,
    game_data: Res<GameData>,
    racer_query: Query<(&HoverKinematics, &CollectedPatches, &RailGrindState), With<PlayerRacer>>,
    mut camera_query: Query<
        (&mut Transform, &mut CameraRigState, &mut Projection),
        With<FollowCamera>,
    >,
) {
    let Ok((kin, patches, rail_state)) = racer_query.single() else {
        return;
    };
    let Ok((mut cam_tf, mut rig, mut projection)) = camera_query.single_mut() else {
        return;
    };

    let spec = effective_machine_spec(
        game_data.active_machine(),
        game_data.active_character(),
        patches,
    );
    let out = rig.step_camera_rig(kin, &spec, rail_state.is_grinding(), time.delta_secs());
    *cam_tf = out.transform();
    if let Projection::Perspective(persp) = projection.as_mut() {
        persp.fov = out.fov_radians();
    }
}
