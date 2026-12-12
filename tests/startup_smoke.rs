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
        .init_asset::<Font>()
        .init_resource::<UiScale>()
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
fn grid_and_driving_effects_load_on_race_entry() {
    fn effects_spawned(app: &mut App) -> bool {
        app.world_mut()
            .query::<&starstride::game::animator::PlayerAnimRuntime>()
            .single(app.world())
            .unwrap()
            .vfx_spawned
    }
    let mut app = headless_app();
    step(&mut app, 5);
    assert_eq!(rival_count(&mut app), 0);
    assert!(!effects_spawned(&mut app));
    go_to(&mut app, AppState::Countdown);
    assert_eq!(rival_count(&mut app), starstride::game::rivals::RIVAL_COUNT);
    assert!(effects_spawned(&mut app));
    go_to(&mut app, AppState::MainMenu);
    assert_eq!(rival_count(&mut app), 0);
    go_to(&mut app, AppState::Countdown);
    assert_eq!(rival_count(&mut app), starstride::game::rivals::RIVAL_COUNT);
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

/// Queue keys after Bevy's input systems. Consecutive frames holding a
/// button generate one press and one release, just like a physical key.
#[derive(Resource, Default)]
struct ScriptedKeys {
    queue: Vec<KeyCode>,
    held: Vec<KeyCode>,
}

fn inject_scripted_keys(mut keys: ResMut<ButtonInput<KeyCode>>, scripted: ResMut<ScriptedKeys>) {
    let ScriptedKeys { queue, held } = scripted.into_inner();
    for key in held.drain(..) {
        if !queue.contains(&key) {
            keys.release(key);
        }
    }
    for &key in queue.iter() {
        keys.press(key);
    }
    std::mem::swap(held, queue);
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

/// Run the same two seconds of held inputs, changing direction every half
/// second. Distribute fractional nanoseconds so every run covers identical time.
fn drive_at(fps: u64) -> (Vec3, f32, f32, Vec3) {
    let mut app = headless_app_with(free_run_data());
    app.init_resource::<ScriptedKeys>().add_systems(
        PreUpdate,
        inject_scripted_keys.after(bevy::input::InputSystems),
    );
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    let mut last = Duration::ZERO;
    for frame in 0..2 * fps {
        let now = Duration::from_nanos((frame + 1) * 1_000_000_000 / fps);
        app.insert_resource(TimeUpdateStrategy::ManualDuration(now - last));
        last = now;
        match frame * 2 / fps {
            1 => {
                app.world_mut()
                    .resource_mut::<ButtonInput<KeyCode>>()
                    .press(KeyCode::KeyD);
            }
            2 => {
                let mut keys = app.world_mut().resource_mut::<ButtonInput<KeyCode>>();
                keys.release(KeyCode::KeyD);
                keys.press(KeyCode::KeyA);
                keys.press(KeyCode::Space);
            }
            3 if frame == 3 * fps / 2 => {
                app.world_mut()
                    .resource_mut::<ScriptedKeys>()
                    .held
                    .extend([KeyCode::KeyA, KeyCode::Space]);
            }
            _ => {}
        }
        app.update();
    }
    let (kin, pose) = app
        .world_mut()
        .query_filtered::<(&HoverKinematics, &Transform), With<PlayerRacer>>()
        .single(app.world())
        .unwrap();
    assert!(kin.forward_speed > 0.0);
    assert!(kin.position.distance(pose.translation) < 1.0);
    (kin.position, kin.yaw, kin.forward_speed, pose.translation)
}

#[test]
fn driving_matches_across_render_rates() {
    let baseline = drive_at(60);
    for fps in [30, 144] {
        assert_eq!(drive_at(fps), baseline, "diverged at {fps} fps");
    }
}

#[test]
fn pad_impulse_fires_once_while_crossing() {
    use starstride::game::world::BoostPad;

    let mut app = headless_app_with(free_run_data());
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    let pos = player_position(&mut app);
    app.world_mut().spawn((
        BoostPad {
            half_extents: Vec3::splat(12.0),
            impulse: 10.0,
        },
        Transform::from_translation(pos),
    ));
    app.insert_resource(TimeUpdateStrategy::ManualDuration(Duration::from_millis(
        50,
    )));
    app.update();
    let kin = app
        .world_mut()
        .query_filtered::<&HoverKinematics, With<PlayerRacer>>()
        .single(app.world())
        .unwrap();
    assert!(
        (10.0..20.0).contains(&kin.forward_speed),
        "speed {}",
        kin.forward_speed
    );
}

#[test]
fn island_launch_decks_support_the_rider_until_takeoff() {
    let mut app = headless_app_with(free_run_data());
    app.init_resource::<ScriptedKeys>().add_systems(
        PreUpdate,
        inject_scripted_keys.after(bevy::input::InputSystems),
    );
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    for (key, launch, min_height) in [
        (KeyCode::Digit6, Vec3::new(10., 63., -456.), 62.),
        (KeyCode::Digit3, Vec3::new(373.1, 115.22, -318.95), 114.),
    ] {
        press(&mut app, key);
        let mut launched = false;
        for _ in 0..360 {
            app.update();
            let k = app
                .world_mut()
                .query_filtered::<&HoverKinematics, With<PlayerRacer>>()
                .single(app.world())
                .unwrap();
            if !k.grounded {
                assert!(
                    k.vertical_velocity > 40.
                        && k.position.y > min_height
                        && k.position.xz().distance(launch.xz()) < 2.0,
                    "{key:?} unexpected takeoff {k:?}"
                );
                launched = true;
                break;
            }
        }
        assert!(
            launched,
            "{key:?} never launched: {:?}",
            player_position(&mut app)
        );
    }
}

fn circuit_data() -> impl Iterator<Item = GameData> {
    let data = GameData::load_embedded();
    (0..data.tracks.len())
        .map(move |i| GameData {
            active_track_index: i,
            ..data.clone()
        })
        .filter(|d| d.active_track().mode == TrackMode::AirRide)
}

#[test]
fn rivals_finish_every_circuit() {
    use starstride::mechanics::racing::RaceProgress;
    let mut report = Vec::new();
    for data in circuit_data() {
        let id = data.active_track().id.clone();
        let mut app = headless_app_with(data);
        step(&mut app, 5);
        go_to(&mut app, AppState::Playing);
        app.insert_resource(TimeUpdateStrategy::ManualDuration(Duration::from_millis(
            100,
        )));
        for _ in 0..1100 {
            app.update();
            if app
                .world_mut()
                .query_filtered::<&RaceProgress, With<AiRival>>()
                .iter(app.world())
                .all(|r| r.finished)
            {
                break;
            }
        }
        let mut q = app
            .world_mut()
            .query_filtered::<(&AiRival, &RaceProgress, &HoverKinematics), With<AiRival>>();
        assert_eq!(
            q.iter(app.world()).count(),
            starstride::game::rivals::RIVAL_COUNT
        );
        for (r, p, k) in q.iter(app.world()) {
            if !p.finished {
                report.push(format!(
                    "{id} {} gate {} at {:?} speed {:.1}",
                    r.slot, p.next_checkpoint, k.position, k.forward_speed
                ));
            }
        }
    }
    assert!(report.is_empty(), "{report:?}");
}

fn steer_key(app: &App, kin: &HoverKinematics) -> Option<KeyCode> {
    use starstride::game::rivals::steer_toward;
    use starstride::mechanics::circuit::Circuit;
    let aim = app
        .world()
        .resource::<Circuit>()
        .look_ahead(kin.position.xz(), 8. + 0.35 * kin.forward_speed)
        .unwrap()
        .center;
    let steer = steer_toward(
        kin.position,
        kin.yaw,
        Vec3::new(aim.x, kin.position.y, aim.y),
        1.,
    );
    (steer.abs() > 0.07).then_some(if steer > 0. {
        KeyCode::KeyD
    } else {
        KeyCode::KeyA
    })
}

#[test]
fn keyboard_pilot_can_finish_every_circuit() {
    use starstride::mechanics::racing::RaceProgress;
    let mut report = Vec::new();
    for data in circuit_data() {
        let id = data.active_track().id.clone();
        let mut app = headless_app_with(data);
        app.init_resource::<ScriptedKeys>().add_systems(
            PreUpdate,
            inject_scripted_keys.after(bevy::input::InputSystems),
        );
        step(&mut app, 5);
        go_to(&mut app, AppState::Countdown);
        app.insert_resource(TimeUpdateStrategy::ManualDuration(Duration::from_millis(
            50,
        )));
        let mut query = app
            .world_mut()
            .query_filtered::<(&HoverKinematics, &RaceProgress), With<PlayerRacer>>();
        let mut finish = false;
        let mut peak = 0_f32;
        for _ in 0..2400 {
            let (kin, p) = query.single(app.world()).unwrap();
            peak = peak.max(kin.position.y);
            if current(&app) == AppState::Results {
                finish = p.finished;
                break;
            }
            if let Some(key) = steer_key(&app, kin) {
                app.world_mut()
                    .resource_mut::<ScriptedKeys>()
                    .queue
                    .push(key);
            }
            app.update();
        }
        // This driver never pulls back. A full-strength neutral glide used
        // to carry it 36 m above the road for most of the lap.
        assert!(
            (4.0..18.0).contains(&peak),
            "{id}: neutral jump reached {peak:.1}m"
        );
        if !finish {
            let (k, p) = query.single(app.world()).unwrap();
            report.push(format!(
                "{id} {} laps, gate {} at {:?} speed {:.1}",
                p.completed_laps(),
                p.next_checkpoint,
                k.position,
                k.forward_speed
            ));
        }
    }
    assert!(report.is_empty(), "{report:?}");
}

#[test]
fn neutral_ember_jump_keeps_the_rider_clear_of_the_canyon() {
    use starstride::mechanics::circuit::Circuit;
    let data = circuit_data()
        .find(|d| d.active_track().id == "ember_caldera")
        .unwrap();
    let mut app = headless_app_with(data);
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    app.insert_resource(TimeUpdateStrategy::ManualDuration(Duration::from_millis(
        50,
    )));
    let mut rider = app
        .world_mut()
        .query_filtered::<&HoverKinematics, With<PlayerRacer>>();
    let mut took_off = false;
    let mut landed = false;
    let mut max_distance = 0.0_f32;
    for _ in 0..100 {
        app.update();
        let kin = rider.single(app.world()).unwrap();
        if !kin.grounded {
            took_off = true;
        }
        if took_off {
            let road = app
                .world()
                .resource::<Circuit>()
                .project(kin.position.xz())
                .unwrap();
            max_distance = max_distance.max(road.distance);
            if kin.grounded {
                landed = true;
                break;
            }
        }
    }
    assert!(took_off && landed);
    assert!(
        max_distance < 10.5,
        "neutral flight reached {max_distance} m from center"
    );
}

#[test]
fn boosted_rail_exits_land_without_resets_including_across_the_finish() {
    use starstride::mechanics::{racing::RaceProgress, rails::RailGrindState};
    // Replay keyboard maneuvers that used to send a glider 14-16 m
    // sideways in one frame when the game rescued a missed landing.
    type Run = (
        &'static str,
        &'static str,
        &'static str,
        &'static [(u32, u32)],
        u32,
    );
    let runs: [Run; 3] = [
        (
            "sky_meadow",
            "comet_star",
            "pip",
            &[(52, 66), (110, 121)],
            90,
        ),
        ("glacier_drift", "turbo_wedge", "nimba", &[(66, 79)], 0),
        (
            "nebula_rails",
            "jet_skimmer",
            "mr_flying_jelly_bean",
            &[(58, 70)],
            41,
        ),
    ];
    for (id, machine, character, charges, spin) in runs {
        let mut data = circuit_data().find(|d| d.active_track().id == id).unwrap();
        data.active_machine_index = data.machines.iter().position(|m| m.id == machine).unwrap();
        data.active_character_index = data
            .characters
            .iter()
            .position(|c| c.id == character)
            .unwrap();
        let mut app = headless_app_with(data);
        app.init_resource::<ScriptedKeys>().add_systems(
            PreUpdate,
            inject_scripted_keys.after(bevy::input::InputSystems),
        );
        app.insert_resource(TimeUpdateStrategy::ManualDuration(Duration::from_nanos(
            33_333_333,
        )));
        step(&mut app, 5);
        go_to(&mut app, AppState::Countdown);
        let mut rider = app.world_mut().query_filtered::<(&HoverKinematics,&RaceProgress,&RailGrindState),With<PlayerRacer>>();
        let mut caught = false;
        let mut landed = false;
        let mut frame = 0;
        for _ in 0..480 {
            if current(&app) != AppState::Playing {
                app.update();
                continue;
            }
            frame += 1;
            let (kin, progress, rail) = rider.single(app.world()).unwrap();
            let pos = kin.position;
            caught |= rail.is_grinding();
            // An airborne lap can finish before the final landing.
            if progress.current_lap > 1 && kin.grounded && !rail.is_grinding() {
                landed = true;
                break;
            }
            let key = steer_key(&app, kin);
            let mut keys = app.world_mut().resource_mut::<ScriptedKeys>();
            keys.queue.extend(key);
            if charges
                .iter()
                .any(|&(start, end)| (start..end).contains(&frame))
            {
                keys.queue.push(KeyCode::Space);
            }
            if frame == spin {
                keys.queue.push(KeyCode::KeyE);
            }
            app.update();
            // Four 100 Hz ticks at 77 m/s plus some slack for rail capture.
            let jump = pos
                .xz()
                .distance(rider.single(app.world()).unwrap().0.position.xz());
            assert!(jump < 4.5, "{id} frame {frame}: rider moved {jump:.1} m");
        }
        assert!(caught && landed, "{id}: rail {caught}, landing {landed}");
    }
}

#[test]
fn podium_reflects_a_pass_on_the_finish_line() {
    use starstride::game::{app_state::MatchSummary, rivals::LiveStandings};
    use starstride::mechanics::{drift::DriftPhysicsState, racing::RaceProgress};
    let data = circuit_data()
        .find(|d| d.active_track().id == "sky_meadow")
        .unwrap();
    let gate = Vec3::from_array(data.active_track().checkpoints[0].position);
    let mut app = headless_app_with(data);
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    app.insert_resource(TimeUpdateStrategy::ManualDuration(Duration::from_millis(
        10,
    )));
    let mut riders = app.world_mut().query::<(
        Option<&AiRival>,
        &mut HoverKinematics,
        &mut RaceProgress,
        &mut DriftPhysicsState,
    )>();
    for (r, mut k, mut p, mut drift) in riders.iter_mut(app.world_mut()) {
        if r.is_some_and(|r| r.slot != 0) {
            continue;
        }
        p.current_lap = p.total_laps;
        p.lap_times = vec![10.; (p.total_laps - 1) as usize];
        p.next_checkpoint = 0;
        p.elapsed_secs = 30.;
        let (x, z, speed) = if r.is_none() {
            (3., 0.8, 50.)
        } else {
            (0., 0.15, 1.)
        };
        k.position.x = gate.x + x;
        k.position.z = gate.z + z;
        k.yaw = 0.;
        k.forward_speed = speed;
        drift.sync_from_kinematics(&k);
    }
    // The other rider is ahead on the tick before the player crosses.
    step(&mut app, 1);
    assert_eq!(app.world().resource::<LiveStandings>().player_rank, 2);
    step(&mut app, 4);
    assert_eq!(current(&app), AppState::Results);
    let result = app.world().resource::<MatchSummary>();
    assert!(result.podium[0].is_player);
    assert_eq!(result.player_rank, 1);
    assert_eq!(result.total_racers, 4);
    assert!((30.01..30.02).contains(&result.total_time_secs));
}

// Real keyboard messages exercise the PreUpdate garage shortcuts and screen
// transitions. A held key or its release must not act on the return screen.
fn tap_key(app: &mut App, key_code: KeyCode) {
    use bevy::input::{
        ButtonState,
        keyboard::{Key, KeyboardInput},
    };
    for state in [ButtonState::Pressed, ButtonState::Released] {
        app.world_mut().write_message(KeyboardInput {
            key_code,
            logical_key: Key::Character("x".into()),
            state,
            text: None,
            repeat: false,
            window: Entity::PLACEHOLDER,
        });
        app.update();
    }
}

fn equipped(app: &App) -> usize {
    app.world().resource::<GameData>().active_machine_index
}

#[test]
fn garage_preview_cancels_or_commits_without_starting_a_race() {
    let mut app = headless_app();
    step(&mut app, 5);
    let last = app.world().resource::<GameData>().machines.len() - 1;
    for closing_key in [KeyCode::Escape, KeyCode::Enter] {
        tap_key(&mut app, KeyCode::KeyG);
        assert_eq!(current(&app), AppState::Garage);
        tap_key(&mut app, KeyCode::ArrowLeft);
        assert_eq!(equipped(&app), 0);
        assert_eq!(rival_count(&mut app), 0);
        tap_key(&mut app, closing_key);
        assert_eq!(current(&app), AppState::MainMenu);
        assert_eq!(
            equipped(&app),
            if closing_key == KeyCode::Escape {
                0
            } else {
                last
            }
        );
    }
}

#[test]
fn garage_freezes_a_live_race_and_restores_paused_camera_and_progress() {
    use starstride::{
        game::racer::FollowCamera, items::CollectedPatches, mechanics::racing::RaceProgress,
    };
    let mut app = headless_app();
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    step(&mut app, 45);
    let player = app
        .world_mut()
        .query_filtered::<Entity, With<PlayerRacer>>()
        .single(app.world())
        .unwrap();
    let camera = app
        .world_mut()
        .query_filtered::<Entity, With<FollowCamera>>()
        .single(app.world())
        .unwrap();
    app.world_mut().entity_mut(player).insert(CollectedPatches {
        count: 4,
        top_speed: 8.,
        ability: Some("plasma_arc".to_string()),
        ..default()
    });
    let before = player_position(&mut app);
    let clock = app
        .world()
        .get::<RaceProgress>(player)
        .unwrap()
        .elapsed_secs;
    let mut rivals = app.world_mut().query_filtered::<Entity, With<AiRival>>();
    let mut roster: Vec<_> = rivals.iter(app.world()).collect();
    roster.sort();
    assert_eq!(roster.len(), 3);
    tap_key(&mut app, KeyCode::KeyG);
    tap_key(&mut app, KeyCode::ArrowDown);
    step(&mut app, 90);
    assert_eq!(current(&app), AppState::Garage);
    assert_eq!(player_position(&mut app), before);
    assert_eq!(
        clock,
        app.world()
            .get::<RaceProgress>(player)
            .unwrap()
            .elapsed_secs
    );
    tap_key(&mut app, KeyCode::Enter);
    assert_eq!(current(&app), AppState::Playing);
    assert_eq!(equipped(&app), 4);
    let patches = app.world().get::<CollectedPatches>(player).unwrap();
    assert_eq!((patches.count, patches.top_speed), (4, 8.));
    assert_eq!(patches.ability.as_deref(), Some("plasma_arc"));
    assert!(
        app.world()
            .get::<RaceProgress>(player)
            .unwrap()
            .elapsed_secs
            > clock
    );
    let mut same_roster: Vec<_> = rivals.iter(app.world()).collect();
    same_roster.sort();
    assert_eq!(roster, same_roster);
    go_to(&mut app, AppState::Paused);
    let pose = *app.world().get::<Transform>(camera).unwrap();
    tap_key(&mut app, KeyCode::KeyG);
    tap_key(&mut app, KeyCode::ArrowRight);
    tap_key(&mut app, KeyCode::Escape);
    assert_eq!(current(&app), AppState::Paused);
    assert_eq!(equipped(&app), 4);
    assert_eq!(*app.world().get::<Transform>(camera).unwrap(), pose);
}

#[test]
fn garage_trade_leaves_the_old_ride_and_restock_happens_only_on_restart() {
    let mut app = headless_app_with(free_run_data());
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    go_to(&mut app, AppState::Paused);
    let position = player_position(&mut app);
    let trade = |app: &mut App| {
        tap_key(app, KeyCode::KeyG);
        assert_eq!(current(app), AppState::Garage);
        tap_key(app, KeyCode::Enter);
        assert_eq!(current(app), AppState::Paused);
    };
    trade(&mut app);
    assert_eq!(equipped(&app), 2, "the south pad offers Turbo Wedge");
    assert_eq!(
        app.world()
            .resource::<FreeRunState>()
            .machines_tested_count(),
        2
    );
    trade(&mut app);
    assert_eq!(equipped(&app), 0, "Comet Star now occupies that same pad");
    assert_eq!(player_position(&mut app), position);
    trade(&mut app);
    assert_eq!(equipped(&app), 2);
    tap_key(&mut app, KeyCode::KeyR);
    assert_eq!(current(&app), AppState::Playing);
    go_to(&mut app, AppState::Paused);
    assert_eq!(
        app.world()
            .resource::<FreeRunState>()
            .machines_tested_count(),
        1,
        "a restart resets exploration but keeps the equipped ride"
    );
    tap_key(&mut app, KeyCode::Tab);
    assert_eq!(equipped(&app), 3);
    trade(&mut app);
    assert_eq!(equipped(&app), 2, "stock resets with the session");
}

#[test]
fn garage_gamepad_confirms_without_charging_and_keeps_the_rider() {
    use bevy::input::gamepad::{RawGamepadButtonChangedEvent, RawGamepadEvent};
    use starstride::game::racer::{MachineModelRoot, RacerControlSnapshot, RiderModelRoot};
    let mut app = headless_app();
    let pad = app.world_mut().spawn(Gamepad::default()).id();
    let input = |app: &mut App, button, value| {
        app.world_mut()
            .write_message(RawGamepadEvent::Button(RawGamepadButtonChangedEvent::new(
                pad, button, value,
            )));
        app.update();
    };
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    let mut rider = app
        .world_mut()
        .query_filtered::<Entity, With<RiderModelRoot>>();
    let mut machine = app
        .world_mut()
        .query_filtered::<Entity, With<MachineModelRoot>>();
    let original = rider.single(app.world()).unwrap();
    let old_ride = machine.single(app.world()).unwrap();
    input(&mut app, GamepadButton::RightTrigger, 1.);
    assert_eq!(current(&app), AppState::Garage);
    input(&mut app, GamepadButton::DPadRight, 1.);
    input(&mut app, GamepadButton::South, 1.);
    assert_eq!(current(&app), AppState::Playing);
    assert_eq!(equipped(&app), 1);
    step(&mut app, 15);
    assert_eq!(rider.single(app.world()).unwrap(), original);
    assert_ne!(machine.single(app.world()).unwrap(), old_ride);
    let mut input_state = app
        .world_mut()
        .query_filtered::<&RacerControlSnapshot, With<PlayerRacer>>();
    assert!(!input_state.single(app.world()).unwrap().action_held);
    input(&mut app, GamepadButton::South, 0.);
    input(&mut app, GamepadButton::South, 1.);
    step(&mut app, 2);
    assert!(input_state.single(app.world()).unwrap().action_held);
}

#[test]
fn garage_freezes_trial_clock_and_is_unavailable_in_the_finale() {
    let mut data = GameData::load_embedded();
    data.active_track_index = data
        .tracks
        .iter()
        .position(|t| t.mode == TrackMode::CityTrial)
        .unwrap();
    let mut app = headless_app_with(data);
    step(&mut app, 5);
    go_to(&mut app, AppState::Playing);
    let before = app.world().resource::<CityTrialMatch>().remaining_secs;
    tap_key(&mut app, KeyCode::KeyG);
    step(&mut app, 45);
    assert_eq!(
        app.world().resource::<CityTrialMatch>().remaining_secs,
        before
    );
    tap_key(&mut app, KeyCode::ArrowRight);
    tap_key(&mut app, KeyCode::Enter);
    assert_eq!(current(&app), AppState::Playing);
    assert_eq!(equipped(&app), 1);
    set_phase(
        &mut app,
        CityTrialPhase::StadiumFinale(StadiumEventKind::HighJump),
    );
    tap_key(&mut app, KeyCode::KeyG);
    tap_key(&mut app, KeyCode::Tab);
    assert_eq!(current(&app), AppState::Playing);
    assert_eq!(equipped(&app), 1);
}
