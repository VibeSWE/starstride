pub mod animator;
pub mod hud;
pub mod racer;
pub mod world;

use bevy::prelude::*;

pub struct StarstrideGamePlugin;

impl Plugin for StarstrideGamePlugin {
    fn build(&self, app: &mut App) {
        app.add_plugins((
            world::WorldPlugin,
            racer::RacerPlugin,
            animator::AnimatorPlugin,
            hud::HudPlugin,
        ))
        .add_systems(Update, resolve_models);
    }
}

/// Load scene zero and retain enough information to render a missing asset.
#[derive(Component)]
pub(super) struct ModelFallback {
    size: Vec3,
    color: [f32; 3],
}

pub(super) fn model(server: &AssetServer, path: &str, size: Vec3, color: [f32; 3]) -> impl Bundle {
    (
        WorldAssetRoot(server.load(GltfAssetLabel::Scene(0).from_asset(path.to_owned()))),
        ModelFallback { size, color },
    )
}

fn resolve_models(
    mut commands: Commands,
    server: Res<AssetServer>,
    models: Query<(Entity, &WorldAssetRoot, &ModelFallback)>,
    mut meshes: ResMut<Assets<Mesh>>,
    mut materials: ResMut<Assets<StandardMaterial>>,
) {
    for (entity, root, fallback) in &models {
        match server.load_state(root.id()) {
            bevy::asset::LoadState::Failed(_) => {
                let [r, g, b] = fallback.color;
                commands
                    .entity(entity)
                    .remove::<(WorldAssetRoot, ModelFallback)>()
                    .insert((
                        Mesh3d(meshes.add(Cuboid::from_size(fallback.size))),
                        MeshMaterial3d(materials.add(Color::srgb(r, g, b))),
                    ));
            }
            bevy::asset::LoadState::Loaded => {
                commands.entity(entity).remove::<ModelFallback>();
            }
            _ => {}
        }
    }
}
