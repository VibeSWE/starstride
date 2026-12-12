//! Phone controls share Bevy's input sampling, navigation and simulation. The
//! browser draws the touch surface at screen resolution, independently of 3D.
mod display;
mod scenery;

use bevy::prelude::*;
use serde::Deserialize;

use super::{
    ModelFallback,
    app_state::{AppState, PendingSessionReset},
    audio_bus::AudioBusConfig,
    free_run::FreeRunState,
    garage,
    menu::{self, MenuAction},
    schedule::StarstrideSet,
    stadium,
    world::CourseModel,
};
use crate::{
    config::{GameData, TrackMode},
    mechanics::{
        city_trial::CityTrialMatch,
        juice::{AudioCue, AudioCueQueue},
    },
};

#[cfg(target_arch = "wasm32")]
mod browser {
    use wasm_bindgen::prelude::*;

    #[wasm_bindgen(raw_module = "./web/touch.js")]
    extern "C" {
        pub fn enabled() -> bool;
        pub fn economy() -> bool;
        pub fn read() -> Option<String>;
        pub fn show(message: &str);
    }
}

#[cfg(not(target_arch = "wasm32"))]
mod browser {
    pub fn enabled() -> bool {
        false
    }
    pub fn economy() -> bool {
        false
    }
    pub fn read() -> Option<String> {
        None
    }
    pub fn show(_: &str) {}
}

const TOUCH_ONLY: bool = cfg!(all(target_arch = "wasm32", feature = "touch-only"));

pub(super) fn enabled() -> bool {
    // This also mounts the controls before the window is sized.
    let active = browser::enabled();
    assert!(
        !TOUCH_ONLY || active,
        "The touch build requires touch controls"
    );
    active
}

pub(super) fn uses_touch(app: &App) -> bool {
    TOUCH_ONLY || app.world().contains_resource::<TouchInput>()
}

pub(super) fn install(app: &mut App) {
    scenery::install(app);
    app.init_resource::<TouchInput>()
        .init_resource::<Navigation>()
        .add_systems(Update, adjust_shadows.after(StarstrideSet::WorldSync))
        .add_systems(
            PreUpdate,
            (read_input, navigate)
                .chain()
                .in_set(garage::Gather)
                .after(bevy::input::InputSystems),
        )
        .add_systems(
            Update,
            (display::screen, display::telemetry)
                .chain()
                .in_set(StarstrideSet::Ui),
        );
}

// Retain the cheap contact disc under the rider even with the sun shadow pass off.
fn adjust_shadows(mut sun: Query<&mut DirectionalLight>) {
    let cast = !browser::economy();
    for mut light in &mut sun {
        if light.shadow_maps_enabled != cast {
            light.shadow_maps_enabled = cast;
        }
    }
}

/// Positions and holds persist until their pointer lifts. Presses are delivered
/// once, even if a whole tap happened between two browser animation frames.
#[derive(Resource, Default, Deserialize, Debug)]
#[serde(default)]
pub(super) struct TouchInput {
    x: f32,
    y: f32,
    pub charge: bool,
    pub release: bool,
    pub spin: bool,
    pub ability: bool,
    pub signature: bool,
}

impl TouchInput {
    pub fn axes(&self) -> Vec2 {
        let axis = |v: f32| if v.is_finite() { v.clamp(-1., 1.) } else { 0. };
        Vec2::new(axis(self.x), axis(self.y))
    }

    fn clear_edges(&mut self) {
        self.release = false;
        self.spin = false;
        self.ability = false;
        self.signature = false;
    }
}

#[derive(Deserialize, Debug)]
#[serde(rename_all = "camelCase")]
enum Action {
    Menu(MenuAction),
    Garage(garage::Action),
    CancelStart,
    Pause,
    Mute,
    Warp(usize),
    Respawn,
    Stadium,
}

#[derive(Deserialize)]
struct Packet {
    screen: AppState,
    input: TouchInput,
    actions: Vec<Action>,
}

#[derive(Default, Resource)]
struct Navigation {
    actions: Vec<Action>,
    paused_at_start: bool,
    waiting: Option<usize>,
}

fn sample(state: AppState, input: &mut TouchInput, nav: &mut Navigation, packet: Option<&str>) {
    if !matches!(state, AppState::Playing | AppState::Countdown) {
        *input = TouchInput::default();
    }
    input.clear_edges();
    let Some(packet) = packet else { return };
    let Ok(packet) = serde_json::from_str::<Packet>(packet) else {
        *input = TouchInput::default();
        return;
    };
    let driving = |s| matches!(s, AppState::Countdown | AppState::Playing);
    // Let a thumb already on the stick cross the start signal. A delayed
    // tap from a different screen must never act on the newly visible one.
    if packet.screen != state && !(driving(packet.screen) && driving(state)) {
        *input = TouchInput::default();
        return;
    }
    if driving(state) {
        *input = packet.input;
    }
    nav.actions = packet.actions;
}

fn read_input(
    state: Res<State<AppState>>,
    mut input: ResMut<TouchInput>,
    mut nav: ResMut<Navigation>,
) {
    sample(
        *state.get(),
        &mut input,
        &mut nav,
        browser::read().as_deref(),
    );
}

#[allow(clippy::too_many_arguments)]
fn navigate(
    mut nav: ResMut<Navigation>,
    state: Res<State<AppState>>,
    mut next: ResMut<NextState<AppState>>,
    mut data: ResMut<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut free: ResMut<FreeRunState>,
    mut city: ResMut<CityTrialMatch>,
    mut garage: ResMut<garage::Requests>,
    mut sound: ResMut<AudioBusConfig>,
    mut cues: ResMut<AudioCueQueue>,
    courses: Query<&CourseModel, Without<ModelFallback>>,
) {
    if nav.actions.is_empty() && nav.waiting.is_none() {
        return;
    }
    let screen = *state.get();
    let ready = |track| courses.iter().any(|course| course.0 == track);
    // A cold course can take several seconds on cellular data. Stay in the
    // showroom until the map or its procedural fallback can actually render.
    if let Some(track) = nav.waiting {
        if screen != AppState::MainMenu || track != data.active_track_index {
            nav.waiting = None;
        } else if nav.actions.is_empty() {
            if !ready(track) {
                return;
            }
            nav.actions.push(Action::Menu(MenuAction::Start));
        }
    }
    let island = matches!(screen, AppState::Playing | AppState::Paused);
    // Each screen change consumes its own gestures. Ignore a second start
    // or pause in the same batch, and never overwrite a pending finish.
    let actions = std::mem::take(&mut nav.actions);
    for action in actions {
        if !matches!(*next, NextState::Unchanged) {
            break;
        }
        let mode = data.active_track().mode;
        match action {
            Action::Mute => sound.muted = !sound.muted,
            Action::Pause if matches!(screen, AppState::Playing | AppState::Countdown) => {
                nav.paused_at_start = screen == AppState::Countdown;
                next.set(AppState::Paused);
            }
            Action::CancelStart => nav.waiting = None,
            Action::Garage(a) => {
                nav.waiting = None;
                garage.0.push(a);
            }
            Action::Menu(a) if screen == AppState::MainMenu => {
                nav.waiting = None;
                if matches!(a, MenuAction::Start | MenuAction::FreeRunIsland) {
                    if matches!(a, MenuAction::FreeRunIsland) {
                        let Some(index) = menu::free_run_track_index(&data) else {
                            continue;
                        };
                        data.active_track_index = index;
                    }
                    let track = data.active_track_index;
                    if !ready(track) {
                        nav.waiting = Some(track);
                        break;
                    }
                }
                menu::apply_main_menu_action(a, &mut data, &mut reset, &mut next);
            }
            Action::Menu(MenuAction::NextMachine) if island && mode.is_free_run() => {
                menu::pause_next_machine(&mut data, Some(&mut free), Some(&mut cues));
            }
            Action::Menu(MenuAction::Resume) if screen == AppState::Paused => {
                next.set(if nav.paused_at_start {
                    AppState::Countdown
                } else {
                    AppState::Playing
                });
            }
            Action::Menu(a @ (MenuAction::Restart | MenuAction::MainMenu))
                if matches!(screen, AppState::Paused | AppState::Results) =>
            {
                menu::apply_session_action(a, &data, &mut reset, &mut next);
            }
            Action::Warp(i) if island && mode.is_free_run() => {
                if let Some(arrival) = free.begin_warp(i) {
                    cues.push(AudioCue::SkyRingPass);
                    if arrival.newly_discovered {
                        cues.push(AudioCue::SwitchChime);
                    }
                    next.set(AppState::Playing);
                }
            }
            Action::Respawn if island && mode.is_free_run() => {
                free.begin_respawn();
                cues.push(AudioCue::SkyRingPass);
                next.set(AppState::Playing);
            }
            Action::Stadium
                if screen == AppState::Paused
                    && mode == TrackMode::CityTrial
                    && city.is_round_running() =>
            {
                stadium::start_finale(&mut city);
                next.set(AppState::Playing);
            }
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests;
