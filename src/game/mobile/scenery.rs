//! Cull glTF scenery behind the island haze. Island collisions, pickups,
//! garage triggers and all other gameplay keep running independently.
use bevy::{
    camera::{primitives::Aabb, visibility::VisibilitySystems},
    math::Vec3A,
    prelude::*,
};

use crate::{
    config::GameData,
    game::{lighting::Lighting, racer::FollowCamera, world::TrackScoped},
};

pub(super) fn install(app: &mut App) {
    app.add_systems(
        PostUpdate,
        (mark_scenery, limit_scenery)
            .chain()
            .after(VisibilitySystems::CalculateBounds)
            .before(VisibilitySystems::VisibilityPropagate),
    );
}

#[derive(Component)]
struct Scenery;

type NewMeshes = (Added<Aabb>, With<Mesh3d>);

fn mark_scenery(
    mut commands: Commands,
    data: Res<GameData>,
    parents: Query<&ChildOf>,
    roots: Query<(), With<TrackScoped>>,
    meshes: Query<(Entity, &Visibility), NewMeshes>,
) {
    if !data.active_track().mode.is_open_world() {
        return;
    }
    // Limit this to glTF primitives under course roots. The sky dome,
    // riders, trails and interactive parent entities keep their own visibility.
    for (entity, visibility) in &meshes {
        if *visibility == Visibility::Inherited
            && parents.iter_ancestors(entity).any(|e| roots.contains(e))
        {
            commands.entity(entity).insert(Scenery);
        }
    }
}

// Long roads can reach the camera even when the centre of their mesh is far
// outside the visible area. Test the nearest point on the world-space box.
fn distance_squared(eye: Vec3A, transform: &GlobalTransform, bounds: &Aabb) -> f32 {
    let affine = transform.affine();
    let centre = affine.transform_point3a(bounds.center);
    let axes = affine.matrix3;
    let half = bounds.half_extents;
    let extent =
        axes.x_axis.abs() * half.x + axes.y_axis.abs() * half.y + axes.z_axis.abs() * half.z;
    ((eye - centre).abs() - extent)
        .max(Vec3A::ZERO)
        .length_squared()
}

fn limit_scenery(
    data: Res<GameData>,
    camera: Single<&GlobalTransform, With<FollowCamera>>,
    mut meshes: Query<(&GlobalTransform, &Aabb, &mut Visibility), With<Scenery>>,
) {
    let track = data.active_track();
    if !track.mode.is_open_world() {
        return;
    }
    let far = Lighting::for_track(&track.id).phone_draw_distance();
    let eye = camera.translation_vec3a();
    for (transform, bounds, mut visibility) in &mut meshes {
        let hidden = distance_squared(eye, transform, bounds) > far * far;
        visibility.set_if_neq(if hidden {
            Visibility::Hidden
        } else {
            Visibility::Inherited
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keep_long_bridges_until_the_nearest_edge_is_beyond_the_haze() {
        let far = Lighting::for_track("sunport_free_run").phone_draw_distance();
        let bounds = Aabb {
            center: Vec3A::new(400., 0., 0.),
            half_extents: Vec3A::new(360., 2., 5.),
        };
        let tf = GlobalTransform::IDENTITY;
        assert_eq!(distance_squared(Vec3A::ZERO, &tf, &bounds), 40. * 40.);
        assert_eq!(distance_squared(Vec3A::X * 720., &tf, &bounds), 0.);
        assert!(distance_squared(Vec3A::X * (40. - far - 1.), &tf, &bounds) > far * far);
    }

    #[test]
    fn bounds_follow_scaled_rotated_and_moving_scenery() {
        let tf = GlobalTransform::from(Transform {
            translation: Vec3::new(6., 2., 10.),
            rotation: Quat::from_rotation_y(std::f32::consts::FRAC_PI_2),
            scale: Vec3::new(2., 1., 3.),
        });
        let bounds = Aabb {
            center: Vec3A::X * 3.,
            half_extents: Vec3A::new(2., 2., 1.),
        };
        // World centre (6,2,4), extents (3,2,4). Nearest point is (3,0,0).
        assert!((distance_squared(Vec3A::ZERO, &tf, &bounds) - 9.).abs() < 1.0e-4);
    }
}
