pub mod animation;
pub mod config;
pub mod game;
pub mod items;
pub mod mechanics;
pub mod physics;
pub mod world_interact;

use avian3d::prelude::*;
use bevy::asset::AssetMetaCheck;
use bevy::prelude::*;

pub fn build_app() -> App {
    #[cfg(target_arch = "wasm32")]
    console_error_panic_hook::set_once();

    let mut app = App::new();

    app.insert_resource(config::GameData::load_embedded())
        .add_plugins(
            DefaultPlugins
                .set(AssetPlugin {
                    // Prevents spurious 404 requests for .meta sidecar files when hosted in WASM.
                    meta_check: AssetMetaCheck::Never,
                    ..default()
                })
                .set(WindowPlugin {
                    primary_window: Some(Window {
                        title: "Starstride".into(),
                        canvas: Some("#starstride-canvas".into()),
                        fit_canvas_to_parent: true,
                        prevent_default_event_handling: true,
                        ..default()
                    }),
                    ..default()
                }),
        )
        .add_plugins(PhysicsPlugins::default())
        .add_plugins(game::StarstrideGamePlugin);

    app
}
