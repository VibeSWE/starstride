//! Reuse the chase camera for an isolated service deck outside the course.
//! Restoring its exact pose matters when returning to an already paused game.
use bevy::{light::NotShadowCaster, prelude::*};

use super::{AppState, GameData, Session, StarstrideSet};
use crate::game::{model, racer::FollowCamera, ui_style::PORTRAIT};

const DECK: Vec3 = Vec3::new(0., 3200., 0.);

#[derive(Component)]
struct SavedCamera(Transform, f32);

#[derive(Component)]
struct Exhibit {
    index: usize,
    age: f32,
}

pub(super) fn install(app: &mut App) {
    app.add_systems(OnEnter(AppState::Garage), open)
        .add_systems(OnExit(AppState::Garage), close)
        .add_systems(
            Update,
            (preview, animate)
                .chain()
                .in_set(StarstrideSet::Camera)
                .run_if(in_state(AppState::Garage)),
        );
}

fn open(
    mut commands: Commands,
    server: Res<AssetServer>,
    cameras: Query<(Entity, &Transform, &Projection), With<FollowCamera>>,
) {
    for (entity, transform, projection) in &cameras {
        if let Projection::Perspective(lens) = projection {
            commands
                .entity(entity)
                .insert(SavedCamera(*transform, lens.fov));
        }
    }
    commands.spawn((
        DespawnOnExit(AppState::Garage),
        NotShadowCaster,
        model(
            &server,
            "models/garage/service_deck.glb",
            Vec3::new(4., 0.3, 4.),
            [0.14, 0.25, 0.45],
        ),
        Transform::from_translation(DECK),
    ));
    commands.spawn((
        DespawnOnExit(AppState::Garage),
        PointLight {
            color: Color::srgb(0.83, 0.92, 1.),
            intensity: 215_000.,
            range: 7.,
            radius: 1.6,
            ..default()
        },
        Transform::from_translation(DECK + Vec3::new(-2.0, 3.4, 1.7)),
    ));
}

fn close(
    mut commands: Commands,
    mut cameras: Query<(Entity, &SavedCamera, &mut Transform, &mut Projection)>,
) {
    for (entity, saved, mut transform, mut projection) in &mut cameras {
        *transform = saved.0;
        if let Projection::Perspective(lens) = projection.as_mut() {
            lens.fov = saved.1;
        }
        commands.entity(entity).remove::<SavedCamera>();
    }
}

fn preview(
    mut commands: Commands,
    data: Res<GameData>,
    server: Res<AssetServer>,
    session: Res<Session>,
    exhibits: Query<(Entity, &Exhibit)>,
) {
    for (entity, exhibit) in &exhibits {
        if exhibit.index == session.choice {
            return;
        }
        commands.entity(entity).despawn();
    }
    let ride = &data.machines[session.choice];
    commands.spawn((
        DespawnOnExit(AppState::Garage),
        Exhibit {
            index: session.choice,
            age: 0.,
        },
        model(
            &server,
            &ride.model,
            Vec3::new(1.8, 0.32, 2.3),
            ride.primary_color,
        ),
        Transform::from_translation(DECK + Vec3::Y).with_scale(Vec3::splat(1.42)),
    ));
}

type DisplayCamera = (With<FollowCamera>, Without<Exhibit>);

fn animate(
    time: Res<Time>,
    mut camera: Query<(&mut Transform, &mut Projection), DisplayCamera>,
    mut exhibits: Query<(&mut Exhibit, &mut Transform)>,
) {
    for (mut transform, mut projection) in &mut camera {
        if let Projection::Perspective(lens) = projection.as_mut() {
            // Leave the right half (portrait: bottom) clear for the controls.
            let aspect = lens.aspect_ratio.clamp(0.32, 3.5);
            let (height, x, y) = if aspect < PORTRAIT {
                ((5.8 / aspect).max(10.6), 0., -0.257)
            } else {
                ((10.25 / aspect).max(4.96), 0.235, -0.045)
            };
            // The optical axis passes below the display in portrait. Compensate
            // for that shift so the wings still show their upper surfaces.
            let elevation = 0.485 + (-y * height / 10.).atan();
            let center = DECK + Vec3::Y * 1.06;
            let arm = Vec3::new(0., elevation.sin(), elevation.cos()) * 10.;
            lens.fov = 2. * (height / (2. * arm.length())).atan();
            let mut view = Transform::from_translation(center + arm).looking_at(center, Vec3::Y);
            view.translation += view.rotation * (Vec3::new(aspect * x, y, 0.) * height);
            *transform = view;
        }
    }
    for (mut exhibit, mut transform) in &mut exhibits {
        exhibit.age += time.delta_secs();
        let age = exhibit.age;
        let settle = (-age * 7.).exp();
        transform.translation.y = DECK.y + 0.77 + 0.065 * (age * 2.6).sin() + settle * 0.32;
        transform.rotation = Quat::from_rotation_y(2.42 - settle * 0.54 + age * 0.48)
            * Quat::from_rotation_z(0.035 * (age * 1.9).sin());
    }
}
