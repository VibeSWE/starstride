use avian3d::prelude::*;
use bevy::prelude::*;

use crate::config::GameData;

pub struct WorldPlugin;

impl Plugin for WorldPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, setup_world);
    }
}

#[derive(Component)]
pub struct BoostPad {
    pub half_extents: Vec3,
    pub impulse: f32,
}

#[derive(Component)]
pub struct LaunchRamp {
    pub half_extents: Vec3,
    pub launch_velocity: f32,
}

fn setup_world(
    mut commands: Commands,
    game_data: Res<GameData>,
    mut meshes: ResMut<Assets<Mesh>>,
    mut materials: ResMut<Assets<StandardMaterial>>,
) {
    let track = game_data.active_track();

    commands.insert_resource(ClearColor(Color::srgb(
        track.sky_color[0],
        track.sky_color[1],
        track.sky_color[2],
    )));

    // Warm sun directional light.
    commands.spawn((
        DirectionalLight {
            illuminance: 16_000.0,
            shadow_maps_enabled: true,
            ..default()
        },
        Transform::from_xyz(40.0, 65.0, 35.0).looking_at(Vec3::ZERO, Vec3::Y),
    ));

    // Broad meadow ground plane + static collider.
    let ground_mesh = meshes.add(Plane3d::default().mesh().size(280.0, 280.0));
    let ground_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(
            track.ground_color[0],
            track.ground_color[1],
            track.ground_color[2],
        ),
        perceptual_roughness: 0.9,
        ..default()
    });
    commands.spawn((
        Mesh3d(ground_mesh),
        MeshMaterial3d(ground_mat),
        RigidBody::Static,
        Collider::half_space(Vec3::Y),
    ));

    // Stylized oval circuit track surface raised slightly above the meadow.
    let track_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(
            track.track_color[0],
            track.track_color[1],
            track.track_color[2],
        ),
        perceptual_roughness: 0.75,
        ..default()
    });
    let segment_mesh = meshes.add(Cuboid::new(14.0, 0.12, 16.0));
    let ring_count = 32;
    for i in 0..ring_count {
        let angle = (i as f32 / ring_count as f32) * std::f32::consts::TAU;
        let x = angle.cos() * 48.0;
        let z = angle.sin() * 60.0;
        let next_angle = ((i + 1) as f32 / ring_count as f32) * std::f32::consts::TAU;
        let next_pos = Vec3::new(next_angle.cos() * 48.0, 0.06, next_angle.sin() * 60.0);
        let pos = Vec3::new(x, 0.06, z);

        commands.spawn((
            Mesh3d(segment_mesh.clone()),
            MeshMaterial3d(track_mat.clone()),
            Transform::from_translation(pos).looking_at(next_pos, Vec3::Y),
        ));
    }

    // Center arena landmark tower so players always have strong spatial orientation.
    let tower_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(0.95, 0.92, 0.85),
        perceptual_roughness: 0.5,
        ..default()
    });
    let ring_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(1.0, 0.82, 0.25),
        emissive: LinearRgba::new(0.8, 0.55, 0.05, 1.0),
        ..default()
    });
    commands.spawn((
        Mesh3d(meshes.add(Cylinder::new(5.0, 26.0))),
        MeshMaterial3d(tower_mat),
        Transform::from_xyz(0.0, 13.0, 0.0),
        RigidBody::Static,
        Collider::cylinder(5.0, 26.0),
    ));
    commands.spawn((
        Mesh3d(meshes.add(Torus::new(5.5, 6.8))),
        MeshMaterial3d(ring_mat),
        Transform::from_xyz(0.0, 24.0, 0.0),
    ));

    // Boost pads from assets/data/tracks.json.
    let boost_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(0.15, 0.95, 0.85),
        emissive: LinearRgba::new(0.1, 1.2, 1.0, 1.0),
        ..default()
    });
    for pad in &track.boost_pads {
        let size = Vec3::from_array(pad.size);
        let pos = Vec3::from_array(pad.position);
        commands.spawn((
            Mesh3d(meshes.add(Cuboid::from_size(size))),
            MeshMaterial3d(boost_mat.clone()),
            Transform::from_translation(pos),
            BoostPad {
                half_extents: size * 0.5,
                impulse: pad.impulse,
            },
        ));
    }

    // Launch ramps from assets/data/tracks.json.
    let ramp_mat = materials.add(StandardMaterial {
        base_color: Color::srgb(1.0, 0.52, 0.22),
        emissive: LinearRgba::new(0.6, 0.2, 0.05, 1.0),
        ..default()
    });
    for ramp in &track.ramps {
        let size = Vec3::from_array(ramp.size);
        let pos = Vec3::from_array(ramp.position);
        commands.spawn((
            Mesh3d(meshes.add(Cuboid::from_size(size))),
            MeshMaterial3d(ramp_mat.clone()),
            Transform::from_translation(pos).with_rotation(Quat::from_rotation_x(-0.22)),
            LaunchRamp {
                half_extents: size * 0.5,
                launch_velocity: ramp.launch_velocity,
            },
        ));
    }
}
