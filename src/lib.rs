pub mod animation;
pub mod config;
pub mod game;
pub mod items;
pub mod mechanics;
pub mod physics;
pub mod world_interact;

#[cfg(any(target_arch = "wasm32", test))]
mod web_scenes;

// Keep the same pinned Avian features building on both targets while only
// installing the native physics plugins below.
#[cfg(target_arch = "wasm32")]
use avian3d as _;
#[cfg(not(target_arch = "wasm32"))]
use avian3d::prelude::*;
use bevy::asset::AssetMetaCheck;
use bevy::prelude::*;

// The touch deck is HTML. Omit Bevy's sprite, font, text and UI pipelines
// from that download altogether. Disabling them at runtime still links them.
#[cfg(all(target_arch = "wasm32", feature = "touch-only"))]
bevy::app::plugin_group! {
    struct GamePlugins {
        bevy::app:::PanicHandlerPlugin,
        #[custom(cfg(debug_assertions))]
        bevy::log:::LogPlugin,
        bevy::app:::TaskPoolPlugin,
        bevy::diagnostic:::FrameCountPlugin,
        bevy::time:::TimePlugin,
        bevy::transform:::TransformPlugin,
        bevy::diagnostic:::DiagnosticsPlugin,
        bevy::input:::InputPlugin,
        bevy::window:::WindowPlugin,
        bevy::a11y:::AccessibilityPlugin,
        bevy::asset:::AssetPlugin,
        bevy::world_serialization:::WorldSerializationPlugin,
        bevy::winit:::WinitPlugin,
        bevy::render:::RenderPlugin,
        bevy::image:::ImagePlugin,
        bevy::mesh:::MeshPlugin,
        bevy::camera:::CameraPlugin,
        bevy::light:::LightPlugin,
        bevy::core_pipeline:::CorePipelinePlugin,
        bevy::gltf:::GltfPlugin,
        bevy::pbr:::PbrPlugin,
        bevy::audio:::AudioPlugin,
        bevy::gilrs:::GilrsPlugin,
        bevy::state::app:::StatesPlugin,
    }
}

#[cfg(not(all(target_arch = "wasm32", feature = "touch-only")))]
use bevy::prelude::DefaultPlugins as GamePlugins;

pub fn build_app() -> App {
    #[cfg(target_arch = "wasm32")]
    console_error_panic_hook::set_once();

    let mut app = App::new();

    app.insert_resource(config::GameData::load_embedded())
        .add_plugins(
            GamePlugins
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
        );

    // Driving and all track, obstacle and rival collisions use the shared fixed-step
    // simulation. The only Avian body is a static floor for native development.
    #[cfg(not(target_arch = "wasm32"))]
    app.add_plugins(PhysicsPlugins::default());
    #[cfg(target_arch = "wasm32")]
    web_scenes::register(&mut app);
    app.add_plugins(game::StarstrideGamePlugin);

    app
}
