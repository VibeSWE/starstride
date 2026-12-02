//! Headless startup smoke test (regression guard for browser frame-0 panics).
//!
//! Builds the full [`StarstrideGamePlugin`] plus Avian physics on a headless
//! Bevy app and walks every [`AppState`] (and every Stadium Finale event), so
//! every Startup / Update / FixedUpdate / OnEnter / OnExit system initialises
//! its queries and actually runs. Any `B0001` query conflict or missing
//! resource panics here instead of on a player's first browser frame.
//!
//! The dev-dependency on Bevy's `debug` feature makes such panics name the
//! offending system and parameter.

use std::time::Duration;

use avian3d::prelude::*;
use bevy::asset::AssetPlugin;
use bevy::audio::AudioSource;
use bevy::gltf::{Gltf, GltfMesh, GltfNode, GltfPrimitive};
use bevy::input::InputPlugin;
use bevy::prelude::*;
use bevy::state::app::StatesPlugin;
use bevy::time::TimeUpdateStrategy;
use bevy::world_serialization::WorldAsset;
use starstride::config::GameData;
use starstride::game::StarstrideGamePlugin;
use starstride::game::app_state::AppState;
use starstride::mechanics::city_trial::{CityTrialMatch, CityTrialPhase, StadiumEventKind};

const FRAME: Duration = Duration::from_micros(16_667);

fn headless_app() -> App {
    let mut app = App::new();
    app.insert_resource(GameData::load_embedded())
        .add_plugins((
            MinimalPlugins,
            AssetPlugin::default(),
            StatesPlugin,
            InputPlugin,
            TransformPlugin,
        ))
        // Asset types normally registered by the render/PBR/glTF/audio plugins.
        .init_asset::<Mesh>()
        .init_asset::<StandardMaterial>()
        .init_asset::<Image>()
        .init_asset::<AudioSource>()
        .init_asset::<WorldAsset>()
        .init_asset::<Gltf>()
        .init_asset::<GltfMesh>()
        .init_asset::<GltfNode>()
        .init_asset::<GltfPrimitive>()
        // Every update advances exactly one 60 Hz frame so FixedUpdate (physics,
        // movement) runs deterministically on every step.
        .insert_resource(TimeUpdateStrategy::ManualDuration(FRAME))
        .add_plugins(PhysicsPlugins::default())
        .add_plugins(StarstrideGamePlugin);
    // `App::run` does this before the first frame; plugins such as Avian insert
    // resources in `finish`, so the harness must mirror it.
    app.finish();
    app.cleanup();
    app
}

fn step(app: &mut App, frames: usize) {
    for _ in 0..frames {
        app.update();
    }
}

fn current(app: &App) -> AppState {
    *app.world().resource::<State<AppState>>().get()
}

fn go_to(app: &mut App, state: AppState) {
    app.world_mut()
        .resource_mut::<NextState<AppState>>()
        .set(state);
    step(app, 4);
    assert_eq!(current(app), state, "failed to enter {state:?}");
}

fn set_phase(app: &mut App, phase: CityTrialPhase) {
    app.world_mut().resource_mut::<CityTrialMatch>().phase = phase;
}

#[test]
fn full_game_plugin_boots_and_walks_every_state_without_panicking() {
    let mut app = headless_app();
    step(&mut app, 5);
    assert_eq!(current(&app), AppState::MainMenu);

    for state in [
        AppState::Countdown,
        AppState::Playing,
        AppState::Paused,
        AppState::Playing,
        AppState::Results,
        AppState::MainMenu,
        AppState::Countdown,
    ] {
        go_to(&mut app, state);
    }

    // Let the real countdown expire into Playing, then race for a second.
    step(&mut app, 240);
    assert_eq!(current(&app), AppState::Playing);
    step(&mut app, 60);

    go_to(&mut app, AppState::MainMenu);
}

#[test]
fn every_stadium_finale_runs_and_reaches_results() {
    let mut app = headless_app();
    step(&mut app, 3);

    for event in StadiumEventKind::ALL {
        go_to(&mut app, AppState::Playing);
        set_phase(&mut app, CityTrialPhase::StadiumFinale(event));
        step(&mut app, 30);
        assert_eq!(current(&app), AppState::Playing, "{event:?} finale");

        set_phase(&mut app, CityTrialPhase::PostMatch);
        step(&mut app, 4);
        assert_eq!(current(&app), AppState::Results, "{event:?} post-match");

        set_phase(&mut app, CityTrialPhase::FreeRoam);
        go_to(&mut app, AppState::MainMenu);
    }
}
