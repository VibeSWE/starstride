pub mod animator;
pub mod app_state;
pub mod audio_bus;
pub mod feedback_hud;
pub mod feel_vfx;
pub mod free_run;
pub mod hud;
pub mod menu;
pub mod racer;
pub mod rivals;
pub mod schedule;
pub mod stadium;
pub mod ui_text;
pub mod wasm_perf;
pub mod world;

use bevy::prelude::*;

pub struct StarstrideGamePlugin;

impl Plugin for StarstrideGamePlugin {
    fn build(&self, app: &mut App) {
        app.add_plugins((
            schedule::StarstrideSchedulePlugin,
            app_state::PlaySessionPlugin,
            wasm_perf::WasmPerfPlugin,
            audio_bus::AudioBusPlugin,
            world::WorldPlugin,
            racer::RacerPlugin,
            rivals::RivalsPlugin,
        ))
        .add_plugins((
            stadium::StadiumPlugin,
            animator::AnimatorPlugin,
            feel_vfx::FeelVfxPlugin,
            hud::HudPlugin,
            feedback_hud::FeedbackHudPlugin,
            menu::MenuPlugin,
            free_run::FreeRunPlugin,
        ))
        .add_systems(
            Update,
            resolve_models.in_set(schedule::StarstrideSet::WorldSync),
        );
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
