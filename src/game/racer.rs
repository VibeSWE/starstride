use bevy::prelude::*;

use super::model;
use crate::config::GameData;
use crate::game::world::{BoostPad, LaunchRamp};
use crate::items::{CollectedPatches, effective_machine_spec};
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
        kinematics.clone(),
        kinematics.transform(),
        Visibility::default(),
    ));
    commands.spawn((
        FollowCamera,
        Camera3d::default(),
        Transform::from_translation(spawn_pos + Vec3::new(0.0, 6.0, 14.0))
            .looking_at(spawn_pos, Vec3::Y),
    ));
}

fn sync_visuals(
    mut commands: Commands,
    server: Res<AssetServer>,
    data: Res<GameData>,
    racer: Single<Entity, With<PlayerRacer>>,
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
    commands.spawn((
        ChildOf(*racer),
        MachineVisual,
        model(
            &server,
            &machine.model,
            Vec3::new(1.8, 0.32, 2.3),
            machine.primary_color,
        ),
    ));
    commands.spawn((
        ChildOf(*racer),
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

fn handle_controls(
    keys: Res<ButtonInput<KeyCode>>,
    mut data: ResMut<GameData>,
    mut racer: Single<(&mut HoverKinematics, &mut CollectedPatches), With<PlayerRacer>>,
) {
    if keys.just_pressed(KeyCode::Tab) {
        data.cycle_machine();
    }
    if keys.just_pressed(KeyCode::KeyC) {
        data.cycle_character();
    }
    let switching = keys.just_pressed(KeyCode::KeyM);
    if switching {
        data.cycle_track();
        *racer.1 = CollectedPatches::default();
    }
    if switching || keys.just_pressed(KeyCode::KeyR) {
        let track = data.active_track();
        *racer.0 = HoverKinematics::at_spawn(track.spawn.into(), track.spawn_yaw_deg.to_radians());
    }
}

fn drive_player_racer(
    time: Res<Time>,
    keys: Res<ButtonInput<KeyCode>>,
    gamepads: Query<&Gamepad>,
    game_data: Res<GameData>,
    boost_pads: Query<(&Transform, &BoostPad), Without<PlayerRacer>>,
    ramps: Query<(&Transform, &LaunchRamp), Without<PlayerRacer>>,
    mut racer_query: Query<
        (&mut HoverKinematics, &mut Transform, &CollectedPatches),
        With<PlayerRacer>,
    >,
) {
    let Ok((mut kin, mut transform, patches)) = racer_query.single_mut() else {
        return;
    };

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

    // Optional gamepad support (works natively and via Web Gamepad API in WASM).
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
    }

    let input = RiderInput {
        steer,
        pitch,
        action_held,
        action_just_released,
    };

    let spec = effective_machine_spec(
        game_data.active_machine(),
        game_data.active_character(),
        patches,
    );
    kin.step(input, &spec, 0.0, time.delta_secs());

    // Keep player inside the playable meadow arena bounds.
    let radius = game_data.active_track().arena_radius;
    let arena_limit = if radius > 0.0 { radius } else { 132.0 };
    let horizontal = Vec2::new(kin.position.x, kin.position.z);
    if horizontal.length_squared() > arena_limit * arena_limit {
        let boundary = horizontal.normalize() * arena_limit;
        kin.position.x = boundary.x;
        kin.position.z = boundary.y;
        kin.yaw = boundary.x.atan2(boundary.y);
    }

    // Trigger boost pads.
    for (pad_tf, pad) in &boost_pads {
        let delta = kin.position - pad_tf.translation;
        if delta.x.abs() <= pad.half_extents.x + 1.0
            && delta.z.abs() <= pad.half_extents.z + 1.0
            && delta.y.abs() <= 2.5
        {
            kin.apply_boost_pad(pad.impulse, spec.max_speed);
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

    *transform = kin.transform();
}

fn update_follow_camera(
    time: Res<Time>,
    racer_query: Query<&HoverKinematics, With<PlayerRacer>>,
    mut camera_query: Query<&mut Transform, With<FollowCamera>>,
) {
    let Ok(kin) = racer_query.single() else {
        return;
    };
    let Ok(mut cam_tf) = camera_query.single_mut() else {
        return;
    };

    let forward = kin.forward_xz();
    let desired_pos = kin.position - forward * 11.5 + Vec3::new(0.0, 4.8, 0.0);
    let smooth = (time.delta_secs() * 7.5).min(1.0);
    cam_tf.translation = cam_tf.translation.lerp(desired_pos, smooth);
    cam_tf.look_at(kin.position + forward * 5.0 + Vec3::Y * 0.8, Vec3::Y);
}
