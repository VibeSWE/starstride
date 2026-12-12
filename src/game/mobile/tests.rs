use super::*;
use crate::{
    game::app_state::{CountdownTimer, PlaySessionPlugin},
    mechanics::input_conditioning::{InputConditioner, RawControlInput},
};

#[test]
fn two_thumbs_keep_steering_while_release_and_spin_fire_once() {
    let mut input = TouchInput::default();
    let mut nav = Navigation::default();
    let playing = AppState::Playing;
    sample(
        playing,
        &mut input,
        &mut nav,
        Some(r#"{"screen":"playing","input":{"x":-0.9,"y":0.5,"charge":true},"actions":[]}"#),
    );
    sample(playing, &mut input, &mut nav, None);
    assert!(input.charge);
    assert_eq!(input.axes(), Vec2::new(-0.9, 0.5));
    sample(
        playing,
        &mut input,
        &mut nav,
        Some(r#"{"screen":"playing","input":{"x":-0.9,"release":true,"spin":true},"actions":[]}"#),
    );
    assert!(!input.charge && input.release && input.spin);
    let mut pad = InputConditioner::default();
    let axes = input.axes();
    let raw = RawControlInput {
        pad_steer: axes.x,
        action_just_released: input.release,
        spin_just_pressed: input.spin,
        ..default()
    };
    let step = pad.step(raw, 0.01);
    assert!(step.spin_active);
    let rider = pad.rider_input(step, true);
    assert!(rider.steer < -0.5 && rider.action_just_released);
    sample(playing, &mut input, &mut nav, None);
    assert!(!input.charge && !input.release && !input.spin);
    assert_eq!(input.axes().x, -0.9);
}

#[test]
fn start_signal_keeps_the_stick_but_a_menu_or_invalid_sample_clears_it() {
    let mut input = TouchInput::default();
    let mut nav = Navigation::default();
    let engage = r#"{"screen":"countdown","input":{"x":-1.4,"y":1.1,"charge":true},"actions":[]}"#;
    sample(AppState::Playing, &mut input, &mut nav, Some(engage));
    assert_eq!(input.axes(), Vec2::new(-1., 1.));
    assert!(input.charge);
    sample(AppState::Paused, &mut input, &mut nav, None);
    assert_eq!(input.axes(), Vec2::ZERO);
    assert!(!input.charge && !input.release);
    sample(AppState::Playing, &mut input, &mut nav, Some(engage));
    sample(AppState::Playing, &mut input, &mut nav, Some("broken"));
    assert_eq!(input.axes(), Vec2::ZERO);
    assert!(!input.charge && !input.release);
    sample(
        AppState::Playing,
        &mut input,
        &mut nav,
        Some(r#"{"screen":"paused","input":{},"actions":[{"menu":"restart"}]}"#),
    );
    assert!(nav.actions.is_empty());
}

fn phone() -> App {
    use bevy::state::app::StatesPlugin;
    let mut app = App::new();
    app.add_plugins((MinimalPlugins, StatesPlugin, PlaySessionPlugin))
        .insert_resource(GameData::load_embedded())
        .init_resource::<ButtonInput<KeyCode>>()
        .init_resource::<Navigation>()
        .init_resource::<garage::Requests>()
        .init_resource::<garage::Session>()
        .init_resource::<garage::Nearby>()
        .init_resource::<FreeRunState>()
        .init_resource::<CityTrialMatch>()
        .init_resource::<AudioBusConfig>()
        .init_resource::<AudioCueQueue>()
        .add_systems(PreUpdate, (navigate, garage::navigate).chain());
    for index in 0..app.world().resource::<GameData>().tracks.len() {
        app.world_mut().spawn(CourseModel(index));
    }
    app.update();
    app
}

fn send(app: &mut App, actions: &str) -> AppState {
    app.world_mut().resource_mut::<Navigation>().actions = serde_json::from_str(actions).unwrap();
    app.update();
    *app.world().resource::<State<AppState>>().get()
}

#[test]
fn pause_is_idempotent_and_resuming_a_countdown_does_not_skip_the_start() {
    let mut app = phone();
    assert_eq!(
        send(
            &mut app,
            r#"[{"menu":"riderNext"},{"menu":"machineNext"},{"menu":"start"}]"#
        ),
        AppState::Countdown
    );
    let data = app.world().resource::<GameData>();
    assert_eq!(
        (data.active_character_index, data.active_machine_index),
        (1, 1)
    );
    assert_eq!(send(&mut app, r#"["pause","pause"]"#), AppState::Paused);
    assert_eq!(send(&mut app, r#"["mute","pause"]"#), AppState::Paused);
    assert!(app.world().resource::<AudioBusConfig>().muted);
    assert_eq!(
        send(&mut app, r#"[{"menu":"resume"}]"#),
        AppState::Countdown
    );
    assert_eq!(app.world().resource::<CountdownTimer>().current_beat(), 3);
    // A queued second start cannot overwrite a finish that's already pending.
    app.world_mut()
        .resource_mut::<NextState<AppState>>()
        .set(AppState::Results);
    assert_eq!(send(&mut app, r#"["pause"]"#), AppState::Results);
    assert_eq!(
        send(&mut app, r#"[{"menu":"restart"}]"#),
        AppState::Countdown
    );
}

#[test]
fn island_warps_and_swaps_work_from_pause_without_a_keyboard() {
    let mut app = phone();
    assert_eq!(
        send(&mut app, r#"[{"menu":"freeRunIsland"}]"#),
        AppState::Playing
    );
    assert_eq!(send(&mut app, r#"["pause"]"#), AppState::Paused);
    let initial = app.world().resource::<GameData>().active_machine_index;
    assert_eq!(
        send(&mut app, r#"[{"menu":"nextMachine"},{"warp":1000}]"#),
        AppState::Paused
    );
    assert_ne!(
        app.world().resource::<GameData>().active_machine_index,
        initial
    );
    assert_eq!(send(&mut app, r#"[{"warp":5}]"#), AppState::Playing);
    let free = app.world().resource::<FreeRunState>();
    assert_eq!(free.current_hub, 5);
    assert!(free.pending_warp.is_some());
    assert_eq!(send(&mut app, r#"["pause"]"#), AppState::Paused);
    assert_eq!(send(&mut app, r#"["respawn"]"#), AppState::Playing);
}

#[test]
fn finale_shortcut_is_confined_to_city_trial() {
    let mut app = phone();
    send(&mut app, r#"[{"menu":"freeRunIsland"}]"#);
    send(&mut app, r#"["pause"]"#);
    assert_eq!(send(&mut app, r#"["stadium"]"#), AppState::Paused);
    send(&mut app, r#"[{"menu":"mainMenu"}]"#);
    let mut data = app.world_mut().resource_mut::<GameData>();
    data.active_track_index = data
        .tracks
        .iter()
        .position(|t| t.mode == TrackMode::CityTrial)
        .unwrap();
    app.world_mut()
        .resource_mut::<CityTrialMatch>()
        .start_round();
    send(&mut app, r#"[{"menu":"start"}]"#);
    send(&mut app, r#"["pause"]"#);
    assert_eq!(send(&mut app, r#"["stadium"]"#), AppState::Playing);
    assert!(!app.world().resource::<CityTrialMatch>().is_round_running());
}

#[test]
fn cold_course_holds_start_until_resolved_and_honors_cancellation() {
    let mut app = phone();
    let world = app.world_mut();
    let track = menu::free_run_track_index(world.resource::<GameData>()).unwrap();
    let course = world
        .query::<(Entity, &CourseModel)>()
        .iter(world)
        .find(|(_, model)| model.0 == track)
        .unwrap()
        .0;
    world.entity_mut(course).insert(ModelFallback {
        size: Vec3::ONE,
        color: [0.; 3],
    });
    assert_eq!(
        send(&mut app, r#"[{"menu":"freeRunIsland"}]"#),
        AppState::MainMenu
    );
    assert_eq!(app.world().resource::<Navigation>().waiting, Some(track));
    assert!(!app.world().resource::<PendingSessionReset>().requested);
    assert_eq!(send(&mut app, "[]"), AppState::MainMenu);
    assert_eq!(send(&mut app, r#"["cancelStart"]"#), AppState::MainMenu);
    assert!(app.world().resource::<Navigation>().waiting.is_none());
    assert_eq!(send(&mut app, r#"[{"menu":"start"}]"#), AppState::MainMenu);
    app.world_mut().entity_mut(course).remove::<ModelFallback>();
    assert_eq!(send(&mut app, "[]"), AppState::Playing);
    assert!(app.world().resource::<Navigation>().waiting.is_none());
}

#[test]
fn phone_garage_previews_and_keeps_menu_pause_and_driving_separate() {
    let mut app = phone();
    let active = |app: &App| app.world().resource::<GameData>().active_machine_index;
    let open = r#"[{"garage":"open"}]"#;
    let confirm = r#"[{"garage":"equip"}]"#;
    assert_eq!(send(&mut app, open), AppState::Garage);
    assert_eq!(
        send(
            &mut app,
            r#"[{"garage":{"pick":6}},{"garage":{"pick":999}}]"#
        ),
        AppState::Garage
    );
    assert_eq!(app.world().resource::<garage::Session>().choice, 6);
    assert_eq!(active(&app), 0);
    assert_eq!(
        send(&mut app, r#"[{"garage":"back"},{"garage":"equip"}]"#),
        AppState::MainMenu
    );
    assert_eq!(active(&app), 0);
    assert_eq!(
        send(&mut app, r#"[{"menu":"freeRunIsland"}]"#),
        AppState::Playing
    );
    assert_eq!(send(&mut app, open), AppState::Garage);
    assert_eq!(
        send(&mut app, r#"[{"garage":{"pick":7}},{"garage":"equip"}]"#),
        AppState::Playing
    );
    assert_eq!(active(&app), 7);
    assert_eq!(send(&mut app, r#"["pause"]"#), AppState::Paused);
    assert_eq!(send(&mut app, open), AppState::Garage);
    assert_eq!(
        send(&mut app, r#"[{"garage":{"pick":2}}]"#),
        AppState::Garage
    );
    assert_eq!(send(&mut app, confirm), AppState::Paused);
    assert_eq!(active(&app), 2);
    assert_eq!(send(&mut app, r#"[{"menu":"resume"}]"#), AppState::Playing);
}

#[test]
fn garage_does_not_skip_countdown_or_override_a_pending_finish() {
    let mut app = phone();
    let open = r#"[{"garage":"open"}]"#;
    assert_eq!(send(&mut app, r#"[{"menu":"start"}]"#), AppState::Countdown);
    assert_eq!(send(&mut app, open), AppState::Countdown);
    assert_eq!(send(&mut app, r#"["pause"]"#), AppState::Paused);
    assert_eq!(send(&mut app, open), AppState::Garage);
    assert_eq!(send(&mut app, r#"[{"garage":"back"}]"#), AppState::Paused);
    assert_eq!(
        send(&mut app, r#"[{"menu":"resume"}]"#),
        AppState::Countdown
    );
    app.world_mut()
        .resource_mut::<NextState<AppState>>()
        .set(AppState::Results);
    assert_eq!(send(&mut app, open), AppState::Results);
    assert_eq!(send(&mut app, open), AppState::Results);
}
