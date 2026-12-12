//! The garage is a paused showroom, separate from the rider and live race.
//! A preview never changes the equipped machine. All inputs commit here.
mod desktop;
mod parking;
mod showroom;

use bevy::prelude::*;
use serde::Deserialize;

use super::{
    app_state::AppState,
    free_run::{self, FreeRunState},
    menu::cycle_index,
    mobile,
    schedule::StarstrideSet,
};
use crate::{
    config::{GameData, TrackMode},
    mechanics::{
        city_trial::{CityTrialMatch, CityTrialPhase},
        juice::{AudioCue, AudioCueQueue},
    },
};
pub(super) use desktop::entry_button;
pub(super) use parking::{Nearby, ParkedRide, spawn as spawn_parked_rides};

pub(super) struct GaragePlugin;

impl Plugin for GaragePlugin {
    fn build(&self, app: &mut App) {
        app.init_resource::<Session>()
            .init_resource::<Nearby>()
            .init_resource::<Requests>()
            .add_systems(OnExit(AppState::Garage), consume_pad_buttons)
            .add_systems(
                PreUpdate,
                (hotkeys, navigate)
                    .chain()
                    .after(Gather)
                    .after(bevy::input::InputSystems),
            )
            .add_systems(
                Update,
                (parking::restock, parking::display)
                    .chain()
                    .after(super::world::switch_map)
                    .in_set(StarstrideSet::WorldSync),
            )
            .add_systems(Update, parking::approach.in_set(StarstrideSet::Feedback));
        showroom::install(app);
        if !mobile::uses_touch(app) {
            desktop::install(app);
        }
    }
}

#[derive(SystemSet, Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(super) struct Gather;

#[derive(Debug, Copy, Clone, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(super) enum Action {
    Open,
    Pick(usize),
    Back,
    Equip,
}

#[derive(Resource, Default)]
pub(super) struct Requests(pub Vec<Action>);

#[derive(Resource, Default, PartialEq, Eq, Clone, Copy, Debug)]
pub(super) struct Session {
    pub from: AppState,
    pub choice: usize,
    pub offer: Option<parking::Offer>,
}

impl Session {
    pub fn trading(self) -> bool {
        self.offer.is_some_and(|ride| ride.index == self.choice)
    }
}

pub(super) fn unlocked(state: AppState, mode: TrackMode, city: &CityTrialMatch) -> bool {
    state == AppState::MainMenu
        || (matches!(state, AppState::Playing | AppState::Paused)
            && (mode != TrackMode::CityTrial
                || !matches!(
                    city.phase,
                    CityTrialPhase::StadiumFinale(_) | CityTrialPhase::PostMatch
                )))
}

const COLUMNS: usize = 4;

// South and East also drive charge and the equipped ability. Consume the
// garage press before the first driving tick, including a held confirm.
fn consume_pad_buttons(mut pads: Query<&mut Gamepad>) {
    for mut pad in &mut pads {
        let buttons = pad.digital_mut();
        buttons.reset(GamepadButton::South);
        buttons.clear_just_pressed(GamepadButton::East);
    }
}

fn hotkeys(
    state: Res<State<AppState>>,
    mut keys: ResMut<ButtonInput<KeyCode>>,
    pads: Query<&Gamepad>,
    session: Res<Session>,
    data: Res<GameData>,
    mut requests: ResMut<Requests>,
) {
    use GamepadButton as Pad;
    use KeyCode as Key;
    let pressed = |key| pads.iter().any(|pad| pad.just_pressed(key));
    let toggle = keys.just_pressed(Key::KeyG) || pressed(Pad::RightTrigger);
    if *state.get() != AppState::Garage {
        if toggle {
            requests.0.push(Action::Open);
        }
        return;
    }

    // Consume exit keys before returning to a menu. The same Enter or Esc
    // must not start a race or resume a pause on the other side.
    let action = if keys.clear_just_pressed(Key::Escape) || pressed(Pad::East) || toggle {
        Action::Back
    } else if keys.clear_just_pressed(Key::Enter)
        || keys.clear_just_pressed(Key::NumpadEnter)
        || pressed(Pad::South)
    {
        Action::Equip
    } else {
        let delta = if keys.any_just_pressed([Key::ArrowLeft, Key::BracketLeft])
            || pressed(Pad::DPadLeft)
        {
            -1
        } else if keys.any_just_pressed([Key::ArrowRight, Key::BracketRight, Key::Tab])
            || pressed(Pad::DPadRight)
        {
            1
        } else if keys.just_pressed(Key::ArrowUp) || pressed(Pad::DPadUp) {
            -(COLUMNS as i32)
        } else if keys.just_pressed(Key::ArrowDown) || pressed(Pad::DPadDown) {
            COLUMNS as i32
        } else {
            return;
        };
        Action::Pick(cycle_index(session.choice, delta, data.machines.len()))
    };
    requests.0.push(action);
}

#[allow(clippy::too_many_arguments)]
pub(super) fn navigate(
    mut requests: ResMut<Requests>,
    state: Res<State<AppState>>,
    mut next: ResMut<NextState<AppState>>,
    mut session: ResMut<Session>,
    mut data: ResMut<GameData>,
    city: Res<CityTrialMatch>,
    mut free: ResMut<FreeRunState>,
    mut audio: ResMut<AudioCueQueue>,
    nearby: Res<Nearby>,
    mut parked: Query<&mut ParkedRide>,
) {
    let screen = *state.get();
    for action in requests.0.drain(..) {
        // Never override a pending race finish, restart or interruption.
        if !matches!(*next, NextState::Unchanged) {
            break;
        }
        if screen != AppState::Garage {
            if action == Action::Open && unlocked(screen, data.active_track().mode, &city) {
                let offer = nearby.0.filter(|slot| {
                    screen != AppState::MainMenu
                        && slot.index != data.active_machine_index
                        && parked
                            .get(slot.entity)
                            .is_ok_and(|ride| ride.index == slot.index)
                });
                *session = Session {
                    from: screen,
                    choice: offer.map_or(data.active_machine_index, |slot| slot.index),
                    offer,
                };
                next.set(AppState::Garage);
                audio.push(AudioCue::SwitchChime);
            }
            continue;
        }
        match action {
            Action::Pick(index) if index < data.machines.len() && index != session.choice => {
                session.choice = index;
                audio.push(AudioCue::SwitchChime);
            }
            Action::Back => next.set(session.from),
            Action::Equip => {
                if session.choice != data.active_machine_index
                    && session.choice < data.machines.len()
                    && unlocked(session.from, data.active_track().mode, &city)
                {
                    // Exchange the two machines only when accepting the
                    // nearby offer. Browsing other rides leaves it alone.
                    if let Some(offer) = session.offer
                        && session.trading()
                        && let Ok(mut ride) = parked.get_mut(offer.entity)
                        && ride.index == offer.index
                    {
                        ride.index = data.active_machine_index;
                    }
                    data.active_machine_index = session.choice;
                    if data.active_track().mode.is_free_run() && session.from != AppState::MainMenu
                    {
                        free_run::record_swap(&data, &mut free);
                    }
                    audio.push(AudioCue::MachineSwap);
                }
                next.set(session.from);
            }
            _ => {}
        }
    }
}
