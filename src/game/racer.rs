use bevy::prelude::*;

use super::model;
use crate::config::{GameData, TrackMode};
use crate::game::world::{BoostPad, LaunchRamp};
use crate::items::{CollectedPatches, effective_machine_spec};
use crate::mechanics::{
    abilities::{
        AbilityRuntime, activate_equipped_ability, activate_signature_ability, step_ability_runtime,
    },
    city_trial::{CityTrialMatch, CityTrialNotification},
    combat::QuickSpinState,
    juice::{AudioCue, AudioCueQueue, CameraRigState, MachineJuiceState},
    racing::{RaceEvent, RaceProgress},
    rails::{
        DEFAULT_SNAP_RADIUS, RailGrindState, RailNetwork, RailStepOutcome, step_rail_grind,
        try_attach_rail,
    },
    terrain::{BiomeId, TerrainField, slope_alignment_quat},
};
use crate::physics::{HoverKinematics, RiderInput};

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
pub struct FollowCamera;

fn spawn_player_and_camera(mut commands: Commands, game_data: Res<GameData>) {
    let track = game_data.active_track();
    let spawn_pos = Vec3::from_array(track.spawn);
    let spawn_yaw = track.spawn_yaw_deg.to_radians();
    let kinematics = HoverKinematics::at_spawn(spawn_pos, spawn_yaw);

    commands.spawn((
        PlayerRacer,
        CollectedPatches::default(),
        RailGrindState::default(),
        QuickSpinState::default(),
        AbilityRuntime::default(),
        RaceProgress::for_track(track),
        MachineJuiceState::new(),
        kinematics.clone(),
        kinematics.transform(),
        Visibility::default(),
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
    game_data: Res<GameData>,
    terrain: Res<TerrainField>,
    rails: Res<RailNetwork>,
    mut city_trial: ResMut<CityTrialMatch>,
    mut audio_queue: ResMut<AudioCueQueue>,
    boost_pads: Query<(&Transform, &BoostPad), Without<PlayerRacer>>,
    ramps: Query<(&Transform, &LaunchRamp), Without<PlayerRacer>>,
    mut racer_query: Query<
        (
            &mut HoverKinematics,
            &mut Transform,
            &CollectedPatches,
            &mut RailGrindState,
            &mut QuickSpinState,
            &mut AbilityRuntime,
            &mut RaceProgress,
            &mut MachineJuiceState,
        ),
        With<PlayerRacer>,
    >,
) {
    let Ok((
        mut kin,
        mut transform,
        patches,
        mut rail_state,
        mut spin_state,
        mut ability_rt,
        mut race_progress,
        mut juice_state,
    )) = racer_query.single_mut()
    else {
        return;
    };

    let dt = time.delta_secs();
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
    }

    let input = RiderInput {
        steer,
        pitch,
        action_held,
        action_just_released,
    };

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
    if sig_pressed
        && activate_signature_ability(
            &mut ability_rt,
            &game_data.active_character().signature_ability,
            &mut kin,
        )
    {
        audio_queue.push(AudioCue::AbilityCast);
    }

    let mut spec = effective_machine_spec(
        game_data.active_machine(),
        game_data.active_character(),
        patches,
    );
    let sample = terrain.sample(kin.position);
    let surface = sample.surface.properties();
    spec.cruise_speed *= surface.speed_mult;
    spec.max_speed =
        (spec.max_speed * surface.speed_mult + ability_rt.speed_bonus).max(spec.cruise_speed);
    spec.turn_rate *= surface.grip_mult;
    spec.charge_rate *= surface.charge_mult * ability_rt.charge_rate_multiplier();

    // Grind rails first; fall back to 3D hover + updraft physics when not grinding.
    if !rail_state.is_grinding()
        && try_attach_rail(&kin, &mut rail_state, &rails, DEFAULT_SNAP_RADIUS)
    {
        audio_queue.push(AudioCue::RailGrind);
    }
    let rail_outcome = step_rail_grind(&mut kin, &mut rail_state, &rails, input, &spec, dt);
    if !matches!(rail_outcome, RailStepOutcome::Grinding { .. }) {
        let updraft = terrain.sample_updraft(kin.position) * city_trial.updraft_multiplier();
        if updraft > 0.0 {
            kin.vertical_velocity = (kin.vertical_velocity + updraft * dt).min(36.0);
            kin.grounded = false;
        }
        kin.step(input, &spec, sample.height, dt);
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
        }
    }

    // Step mode-specific controllers (City Trial timer/events vs Air Ride laps).
    match track.mode {
        TrackMode::CityTrial => {
            city_trial.set_biome_label(biome_display_name(sample.biome));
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

    // Juice, squash-and-stretch, slope alignment & audio cues.
    let cues = juice_state.step_machine_juice(&kin, &spec, dt);
    audio_queue.extend(cues);

    let mut rot = if kin.grounded && !rail_state.is_grinding() {
        slope_alignment_quat(kin.yaw, sample.normal, kin.roll)
    } else {
        Quat::from_euler(EulerRot::YXZ, kin.yaw, kin.pitch, kin.roll)
    };
    if spin_state.is_spinning() {
        rot *= Quat::from_rotation_y(spin_state.spin_angle);
    }
    *transform = Transform {
        translation: kin.position,
        rotation: rot,
        scale: juice_state.scale_squash,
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
