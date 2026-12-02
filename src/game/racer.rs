use bevy::prelude::*;

use crate::config::{GameData, MachineSpec};
use crate::game::world::{BoostPad, LaunchRamp};
use crate::physics::{HoverKinematics, RiderInput};

pub struct RacerPlugin;

impl Plugin for RacerPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, spawn_player_and_camera)
            .add_systems(
                Update,
                (
                    handle_machine_switch_and_reset,
                    drive_player_racer,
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

fn spawn_player_and_camera(
    mut commands: Commands,
    game_data: Res<GameData>,
    mut meshes: ResMut<Assets<Mesh>>,
    mut materials: ResMut<Assets<StandardMaterial>>,
) {
    let track = game_data.active_track();
    let machine = game_data.active_machine();

    let spawn_pos = Vec3::from_array(track.spawn);
    let spawn_yaw = track.spawn_yaw_deg.to_radians();
    let kinematics = HoverKinematics::at_spawn(spawn_pos, spawn_yaw);

    let racer_entity = commands
        .spawn((
            PlayerRacer,
            kinematics.clone(),
            kinematics.transform(),
            Visibility::default(),
        ))
        .id();

    spawn_machine_visual(
        &mut commands,
        racer_entity,
        machine,
        &mut meshes,
        &mut materials,
    );

    commands.spawn((
        FollowCamera,
        Camera3d::default(),
        Transform::from_translation(spawn_pos + Vec3::new(0.0, 6.0, 14.0))
            .looking_at(spawn_pos, Vec3::Y),
    ));
}

fn spawn_machine_visual(
    commands: &mut Commands,
    parent: Entity,
    machine: &MachineSpec,
    meshes: &mut Assets<Mesh>,
    materials: &mut Assets<StandardMaterial>,
) {
    let body_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(
            machine.primary_color[0],
            machine.primary_color[1],
            machine.primary_color[2],
        ),
        metallic: 0.25,
        perceptual_roughness: 0.35,
        ..default()
    });
    let accent_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(
            machine.accent_color[0],
            machine.accent_color[1],
            machine.accent_color[2],
        ),
        emissive: LinearRgba::new(
            machine.accent_color[0] * 0.45,
            machine.accent_color[1] * 0.45,
            machine.accent_color[2] * 0.45,
            1.0,
        ),
        ..default()
    });

    // Procedural star-board placeholder (replaced once custom .glb models are added).
    let visual_root = commands
        .spawn((MachineVisual, Transform::default(), Visibility::default()))
        .with_children(|root| {
            // Core star-board hull.
            root.spawn((
                Mesh3d(meshes.add(Cuboid::new(1.8, 0.32, 2.3))),
                MeshMaterial3d(body_mat.clone()),
                Transform::from_xyz(0.0, 0.0, 0.0),
            ));
            // Swept wingtips.
            root.spawn((
                Mesh3d(meshes.add(Cuboid::new(2.7, 0.18, 0.9))),
                MeshMaterial3d(body_mat),
                Transform::from_xyz(0.0, 0.02, 0.35),
            ));
            // Rear thruster glow.
            root.spawn((
                Mesh3d(meshes.add(Sphere::new(0.32))),
                MeshMaterial3d(accent_mat.clone()),
                Transform::from_xyz(0.0, 0.04, 1.15),
            ));
            // Stylized rider silhouette.
            root.spawn((
                Mesh3d(meshes.add(Sphere::new(0.45))),
                MeshMaterial3d(accent_mat),
                Transform::from_xyz(0.0, 0.62, 0.1),
            ));
        })
        .id();

    commands.entity(parent).add_child(visual_root);
}

fn handle_machine_switch_and_reset(
    mut commands: Commands,
    keys: Res<ButtonInput<KeyCode>>,
    mut game_data: ResMut<GameData>,
    mut meshes: ResMut<Assets<Mesh>>,
    mut materials: ResMut<Assets<StandardMaterial>>,
    mut racer_query: Query<(Entity, &mut HoverKinematics), With<PlayerRacer>>,
    visual_query: Query<Entity, With<MachineVisual>>,
) {
    let Ok((racer_entity, mut kin)) = racer_query.single_mut() else {
        return;
    };

    if keys.just_pressed(KeyCode::KeyR) {
        let track = game_data.active_track();
        *kin = HoverKinematics::at_spawn(
            Vec3::from_array(track.spawn),
            track.spawn_yaw_deg.to_radians(),
        );
    }

    if keys.just_pressed(KeyCode::Tab) {
        let machine = game_data.cycle_machine().clone();
        for visual in &visual_query {
            commands.entity(visual).despawn();
        }
        spawn_machine_visual(
            &mut commands,
            racer_entity,
            &machine,
            &mut meshes,
            &mut materials,
        );
    }
}

fn drive_player_racer(
    time: Res<Time>,
    keys: Res<ButtonInput<KeyCode>>,
    gamepads: Query<&Gamepad>,
    game_data: Res<GameData>,
    boost_pads: Query<(&Transform, &BoostPad), Without<PlayerRacer>>,
    ramps: Query<(&Transform, &LaunchRamp), Without<PlayerRacer>>,
    mut racer_query: Query<(&mut HoverKinematics, &mut Transform), With<PlayerRacer>>,
) {
    let Ok((mut kin, mut transform)) = racer_query.single_mut() else {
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

    let spec = game_data.active_machine();
    kin.step(input, spec, 0.0, time.delta_secs());

    // Keep player inside the playable meadow arena bounds.
    let arena_limit = 132.0;
    if kin.position.x.abs() > arena_limit {
        kin.position.x = kin.position.x.clamp(-arena_limit, arena_limit);
        kin.yaw += std::f32::consts::FRAC_PI_2;
    }
    if kin.position.z.abs() > arena_limit {
        kin.position.z = kin.position.z.clamp(-arena_limit, arena_limit);
        kin.yaw += std::f32::consts::FRAC_PI_2;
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
