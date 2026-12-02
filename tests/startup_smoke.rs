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
use starstride::config::{GameData, TrackMode};
use starstride::game::StarstrideGamePlugin;
use starstride::game::app_state::{AppState, PendingSessionReset};
use starstride::game::free_run::{BIOME_WARP_HUBS, FreeRunState};
use starstride::game::menu::session_start_for;
use starstride::game::racer::PlayerRacer;
use starstride::game::rivals::AiRival;
use starstride::mechanics::city_trial::{CityTrialMatch, CityTrialPhase, StadiumEventKind};
use starstride::physics::HoverKinematics;
use starstride::world_interact::mega_terrain::MegaBiome;

const FRAME: Duration = Duration::from_micros(16_667);

fn headless_app() -> App {
    headless_app_with(GameData::load_embedded())
}

fn headless_app_with(data: GameData) -> App {
    let mut app = App::new();
    app.insert_resource(data)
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

// ---------------------------------------------------------------------------
// Free Run
// ---------------------------------------------------------------------------

/// Keys pressed for exactly one frame, injected after Bevy's input systems so
/// gameplay systems observe them as `just_pressed`.
#[derive(Resource, Default)]
struct ScriptedKeys {
    queue: Vec<KeyCode>,
    held: Vec<KeyCode>,
}

fn inject_scripted_keys(
    mut keys: ResMut<ButtonInput<KeyCode>>,
    mut scripted: ResMut<ScriptedKeys>,
) {
    for key in scripted.held.drain(..) {
        keys.release(key);
    }
    let queued = std::mem::take(&mut scripted.queue);
    for key in queued {
        keys.press(key);
        scripted.held.push(key);
    }
}

fn press(app: &mut App, key: KeyCode) {
    app.world_mut()
        .resource_mut::<ScriptedKeys>()
        .queue
        .push(key);
    step(app, 3);
}

/// Embedded data with a Free Run track selected (cloned from the Mega Island
/// City Trial track when `tracks.json` does not define one yet).
fn free_run_data() -> GameData {
    let mut data = GameData::load_embedded();
    let index = match data.tracks.iter().position(|t| t.mode.is_free_run()) {
        Some(i) => i,
        None => {
            let mut track = data
                .tracks
                .iter()
                .find(|t| t.mode == TrackMode::CityTrial)
                .expect("City Trial track")
                .clone();
            track.id = "sunport_free_run".into();
            track.name = "Sunport Free Run".into();
            track.mode = TrackMode::FreeRun;
            data.tracks.push(track);
            data.tracks.len() - 1
        }
    };
    data.active_track_index = index;
    data
}

fn player_position(app: &mut App) -> Vec3 {
    app.world_mut()
        .query_filtered::<&HoverKinematics, With<PlayerRacer>>()
        .single(app.world())
        .expect("one player")
        .position
}

fn rival_count(app: &mut App) -> usize {
    app.world_mut()
        .query_filtered::<(), With<AiRival>>()
        .iter(app.world())
        .count()
}

#[test]
fn free_run_boots_swaps_machines_warps_and_never_ends() {
    let mut app = headless_app_with(free_run_data());
    app.init_resource::<ScriptedKeys>().add_systems(
        PreUpdate,
        inject_scripted_keys.after(bevy::input::InputSystems),
    );
    step(&mut app, 5);
    assert_eq!(current(&app), AppState::MainMenu);

    // Start exactly like the menu's ENTER FREE RUN button: no countdown.
    let (pending, state) = session_start_for(TrackMode::FreeRun);
    assert_eq!(state, AppState::Playing);
    *app.world_mut().resource_mut::<PendingSessionReset>() = pending;
    go_to(&mut app, state);
    step(&mut app, 30);
    assert_eq!(current(&app), AppState::Playing);

    // Solo sandbox: no rivals, untimed match that never starts a round.
    assert_eq!(rival_count(&mut app), 0);
    assert!(!app.world().resource::<CityTrialMatch>().is_round_running());
    {
        let free_run = app.world().resource::<FreeRunState>();
        assert!(free_run.has_location, "spawn biome was sampled");
        assert!(free_run.discovered_count() >= 1);
    }

    // TAB swaps machine on the fly and records it as tested.
    let before = app.world().resource::<GameData>().active_machine_index;
    press(&mut app, KeyCode::Tab);
    let data = app.world().resource::<GameData>();
    assert_eq!(
        data.active_machine_index,
        (before + 1) % data.machines.len()
    );
    assert!(
        data.active_track().mode.is_free_run(),
        "TAB must not switch tracks"
    );
    {
        let free_run = app.world().resource::<FreeRunState>();
        assert!(free_run.machines_tested_count() >= 2);
        assert!(free_run.biome_banner_title.starts_with("MACHINE: "));
    }

    // 9 warps up to the Floating Sky Citadel deck.
    press(&mut app, KeyCode::Digit9);
    let hub = BIOME_WARP_HUBS[8];
    let pos = player_position(&mut app);
    assert!(
        Vec2::new(pos.x - hub.x, pos.z - hub.z).length() < 8.0,
        "sky warp landed at {pos}"
    );
    assert!(pos.y > 150.0, "sky warp should land on the deck, got {pos}");
    {
        let free_run = app.world().resource::<FreeRunState>();
        assert_eq!(free_run.current_biome, MegaBiome::SkyCitadel);
        assert!(free_run.is_discovered(MegaBiome::SkyCitadel));
        assert!(free_run.biome_banner_title.contains("SKY CITADEL"));
    }

    // 2 warps to Whisperwood; R respawns there and keeps every discovery.
    press(&mut app, KeyCode::Digit2);
    step(&mut app, 20);
    let discovered = app.world().resource::<FreeRunState>().discovered_count();
    assert!(discovered >= 3, "{discovered}");
    press(&mut app, KeyCode::KeyR);
    let hub = BIOME_WARP_HUBS[1];
    let pos = player_position(&mut app);
    assert!(
        Vec2::new(pos.x - hub.x, pos.z - hub.z).length() < 8.0,
        "respawn landed at {pos}"
    );
    {
        let free_run = app.world().resource::<FreeRunState>();
        assert_eq!(free_run.discovered_count(), discovered);
        assert_eq!(free_run.current_biome, MegaBiome::Forest);
        assert!(free_run.biome_banner_title.starts_with("RESPAWN"));
    }

    // Ride on: Free Run never reaches a Stadium Finale or the Results screen.
    step(&mut app, 240);
    assert_eq!(current(&app), AppState::Playing);
    assert_eq!(
        app.world().resource::<CityTrialMatch>().phase,
        CityTrialPhase::FreeRoam
    );
    assert_eq!(rival_count(&mut app), 0);

    go_to(&mut app, AppState::Paused);
    press(&mut app, KeyCode::Tab);
    go_to(&mut app, AppState::Playing);
    go_to(&mut app, AppState::MainMenu);
}
