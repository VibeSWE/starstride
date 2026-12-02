//! Main menu, rider/machine/track selector, pause overlay and results screen.
//!
//! Everything here is plain Bevy UI (no OS APIs), so it behaves identically on
//! native and `wasm32-unknown-unknown`. Each screen is spawned on `OnEnter` and
//! despawned on `OnExit` of its [`AppState`], and its buttons/keyboard shortcuts
//! only run while that state is active.

#![allow(deprecated)]

use bevy::prelude::*;

use super::app_state::{AppState, MatchSummary, PendingSessionReset};
use crate::config::{GameData, TrackMode};

pub struct MenuPlugin;

impl Plugin for MenuPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(OnEnter(AppState::MainMenu), spawn_main_menu)
            .add_systems(OnExit(AppState::MainMenu), despawn_with::<MainMenuRoot>)
            .add_systems(OnEnter(AppState::Paused), spawn_pause_overlay)
            .add_systems(OnExit(AppState::Paused), despawn_with::<PauseRoot>)
            .add_systems(OnEnter(AppState::Results), spawn_results_overlay)
            .add_systems(OnExit(AppState::Results), despawn_with::<ResultsRoot>)
            .add_systems(
                Update,
                (
                    paint_menu_buttons,
                    (
                        main_menu_buttons,
                        main_menu_keyboard,
                        refresh_selection_cards,
                    )
                        .chain()
                        .run_if(in_state(AppState::MainMenu)),
                    (pause_buttons, pause_keyboard).run_if(in_state(AppState::Paused)),
                    (results_buttons, results_keyboard).run_if(in_state(AppState::Results)),
                ),
            );
    }
}

// ---------------------------------------------------------------------------
// Palette
// ---------------------------------------------------------------------------

const NAVY_SCRIM: Color = Color::srgba(0.02, 0.04, 0.12, 0.55);
const NAVY_CARD: Color = Color::srgba(0.04, 0.07, 0.17, 0.86);
const FROSTED_CARD: Color = Color::srgba(0.05, 0.08, 0.18, 0.92);
const GOLD: Color = Color::srgb(0.98, 0.80, 0.26);
const GOLD_SOFT: Color = Color::srgba(0.95, 0.78, 0.28, 0.85);
const TEXT_MAIN: Color = Color::srgb(0.95, 0.97, 1.0);
const TEXT_DIM: Color = Color::srgba(0.78, 0.85, 0.97, 0.88);
const AIR_RIDE_BADGE: Color = Color::srgb(0.25, 0.62, 1.0);
const CITY_TRIAL_BADGE: Color = Color::srgb(0.95, 0.45, 0.25);
const NAVY_INK: Color = Color::srgb(0.06, 0.07, 0.15);

// ---------------------------------------------------------------------------
// Pure helpers (unit tested)
// ---------------------------------------------------------------------------

/// Highest rating shown on a stat bar.
pub const MAX_STAT_RATING: u8 = 5;

/// Compact text stat bar for a 0..=5 rating, e.g. `3 -> "[###--]"`.
/// Ratings above the maximum are clamped.
pub fn format_stat_bar(rating: u8) -> &'static str {
    match rating.min(MAX_STAT_RATING) {
        0 => "[-----]",
        1 => "[#----]",
        2 => "[##---]",
        3 => "[###--]",
        4 => "[####-]",
        _ => "[#####]",
    }
}

/// Formats a race time as `M:SS.mmm`. Negative or non-finite inputs show `--:--.---`.
pub fn format_race_time(secs: f32) -> String {
    if !secs.is_finite() || secs < 0.0 {
        return "--:--.---".to_string();
    }
    let total_ms = (f64::from(secs) * 1000.0).round() as u64;
    let minutes = total_ms / 60_000;
    let seconds = (total_ms / 1000) % 60;
    let millis = total_ms % 1000;
    format!("{minutes}:{seconds:02}.{millis:03}")
}

/// Background color for a menu button given its interaction and whether it is
/// the primary (gold) call-to-action.
pub fn menu_button_color(interaction: Interaction, primary: bool) -> Color {
    match (primary, interaction) {
        (true, Interaction::Pressed) => Color::srgb(1.0, 0.93, 0.55),
        (true, Interaction::Hovered) => Color::srgb(1.0, 0.86, 0.38),
        (true, Interaction::None) => GOLD,
        (false, Interaction::Pressed) => Color::srgba(0.30, 0.42, 0.75, 0.98),
        (false, Interaction::Hovered) => Color::srgba(0.18, 0.28, 0.55, 0.95),
        (false, Interaction::None) => Color::srgba(0.10, 0.16, 0.34, 0.92),
    }
}

/// Ordinal label for a 1-based finishing position.
pub fn ordinal(rank: usize) -> String {
    let suffix = match (rank % 10, rank % 100) {
        (_, 11..=13) => "th",
        (1, _) => "st",
        (2, _) => "nd",
        (3, _) => "rd",
        _ => "th",
    };
    format!("{rank}{suffix}")
}

/// Mode badge label for a track mode.
pub fn mode_badge(mode: TrackMode) -> &'static str {
    match mode {
        TrackMode::AirRide => "AIR RIDE",
        TrackMode::CityTrial => "CITY TRIAL",
    }
}

/// Wraps `index + delta` into `0..len` (returns 0 for an empty list).
pub fn cycle_index(index: usize, delta: i32, len: usize) -> usize {
    if len == 0 {
        return 0;
    }
    (index as i64 + i64::from(delta)).rem_euclid(len as i64) as usize
}

/// Converts a `snake_case` id such as `star_spark` into `Star Spark`.
pub fn humanize_id(id: &str) -> String {
    id.split(['_', '-'])
        .filter(|word| !word.is_empty())
        .map(|word| {
            let mut chars = word.chars();
            chars.next().map_or_else(String::new, |first| {
                first.to_uppercase().chain(chars).collect::<String>()
            })
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// The session reset + destination state for starting the selected track.
pub fn session_start_for(mode: TrackMode) -> (PendingSessionReset, AppState) {
    let air_ride = mode == TrackMode::AirRide;
    (
        PendingSessionReset {
            requested: true,
            start_countdown: air_ride,
        },
        if air_ride {
            AppState::Countdown
        } else {
            AppState::Playing
        },
    )
}

// ---------------------------------------------------------------------------
// Components
// ---------------------------------------------------------------------------

#[derive(Component)]
struct MainMenuRoot;

#[derive(Component)]
struct PauseRoot;

#[derive(Component)]
struct ResultsRoot;

/// Every clickable menu button; `primary` buttons are painted gold.
#[derive(Component, Clone, Copy)]
struct MenuButton {
    action: MenuAction,
    primary: bool,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum MenuAction {
    TrackPrev,
    TrackNext,
    RiderPrev,
    RiderNext,
    MachinePrev,
    MachineNext,
    Start,
    Resume,
    Restart,
    MainMenu,
}

/// Text nodes on the selector cards that refresh when the selection changes.
#[derive(Component, Clone, Copy, PartialEq, Eq)]
enum CardText {
    TrackName,
    TrackBadge,
    TrackDescription,
    RiderName,
    RiderTitle,
    RiderAbility,
    MachineName,
    MachineArchetype,
    MachineStats,
    StartLabel,
}

#[derive(Component)]
struct TrackBadgeBox;

// ---------------------------------------------------------------------------
// Shared UI builders
// ---------------------------------------------------------------------------

fn text(value: impl Into<String>, size: f32, color: Color) -> impl Bundle {
    (
        Text::new(value),
        TextFont {
            font_size: FontSize::Px(size),
            ..default()
        },
        TextColor(color),
    )
}

fn spawn_button(
    parent: &mut ChildSpawnerCommands,
    label: &str,
    action: MenuAction,
    primary: bool,
    width: Val,
) {
    let (font, pad_y) = if primary { (24.0, 14.0) } else { (14.0, 7.0) };
    parent
        .spawn((
            bevy::ui::FocusPolicy::Block,
            Interaction::None,
            MenuButton { action, primary },
            Node {
                width,
                padding: UiRect::axes(Val::Px(14.0), Val::Px(pad_y)),
                justify_content: JustifyContent::Center,
                align_items: AlignItems::Center,
                border: UiRect::all(Val::Px(2.0)),
                ..default()
            },
            BackgroundColor(menu_button_color(Interaction::None, primary)),
            BorderColor::all(if primary { Color::WHITE } else { GOLD_SOFT }),
        ))
        .with_children(|button| {
            let color = if primary { NAVY_INK } else { TEXT_MAIN };
            if action == MenuAction::Start {
                button.spawn((CardText::StartLabel, text(label, font, color)));
            } else {
                button.spawn(text(label, font, color));
            }
        });
}

fn card_node(width: f32) -> impl Bundle {
    (
        Node {
            width: Val::Px(width),
            padding: UiRect::all(Val::Px(14.0)),
            flex_direction: FlexDirection::Column,
            row_gap: Val::Px(6.0),
            border: UiRect::all(Val::Px(2.0)),
            ..default()
        },
        BackgroundColor(NAVY_CARD),
        BorderColor::all(GOLD_SOFT),
    )
}

fn full_screen_root(scrim: Color) -> impl Bundle {
    (
        Node {
            position_type: PositionType::Absolute,
            width: Val::Percent(100.0),
            height: Val::Percent(100.0),
            flex_direction: FlexDirection::Column,
            justify_content: JustifyContent::Center,
            align_items: AlignItems::Center,
            row_gap: Val::Px(14.0),
            ..default()
        },
        BackgroundColor(scrim),
        GlobalZIndex(50),
    )
}

fn prev_next_row(parent: &mut ChildSpawnerCommands, prev: MenuAction, next: MenuAction) {
    parent
        .spawn(Node {
            flex_direction: FlexDirection::Row,
            justify_content: JustifyContent::SpaceBetween,
            column_gap: Val::Px(8.0),
            margin: UiRect::top(Val::Px(4.0)),
            ..default()
        })
        .with_children(|row| {
            spawn_button(row, "< PREV", prev, false, Val::Auto);
            spawn_button(row, "NEXT >", next, false, Val::Auto);
        });
}

fn despawn_with<T: Component>(mut commands: Commands, roots: Query<Entity, With<T>>) {
    for entity in &roots {
        commands.entity(entity).despawn();
    }
}

// ---------------------------------------------------------------------------
// Selection text
// ---------------------------------------------------------------------------

fn card_text_value(data: &GameData, which: CardText) -> String {
    let track = data.active_track();
    let rider = data.active_character();
    let machine = data.active_machine();
    match which {
        CardText::TrackName => track.name.clone(),
        CardText::TrackBadge => mode_badge(track.mode).to_string(),
        CardText::TrackDescription => track.description.clone(),
        CardText::RiderName => rider.name.clone(),
        CardText::RiderTitle => rider.title.clone(),
        CardText::RiderAbility => {
            format!("Signature: {}", humanize_id(&rider.signature_ability))
        }
        CardText::MachineName => machine.name.clone(),
        CardText::MachineArchetype => humanize_id(&machine.archetype).to_uppercase(),
        CardText::MachineStats => {
            let r = &machine.stats_rating;
            format!(
                "Speed    {}\nBoost    {}\nHandling {}\nGlide    {}",
                format_stat_bar(r.speed),
                format_stat_bar(r.boost),
                format_stat_bar(r.handling),
                format_stat_bar(r.glide),
            )
        }
        CardText::StartLabel => match track.mode {
            TrackMode::AirRide => "PLAY RACE".to_string(),
            TrackMode::CityTrial => "START TRIAL".to_string(),
        },
    }
}

fn badge_color(mode: TrackMode) -> Color {
    match mode {
        TrackMode::AirRide => AIR_RIDE_BADGE,
        TrackMode::CityTrial => CITY_TRIAL_BADGE,
    }
}

// ---------------------------------------------------------------------------
// Main menu
// ---------------------------------------------------------------------------

fn spawn_main_menu(mut commands: Commands, data: Res<GameData>) {
    let data = data.into_inner();
    let value = |which| card_text_value(data, which);

    commands
        .spawn((MainMenuRoot, full_screen_root(NAVY_SCRIM)))
        .with_children(|root| {
            // Header
            root.spawn(Node {
                flex_direction: FlexDirection::Column,
                align_items: AlignItems::Center,
                row_gap: Val::Px(4.0),
                ..default()
            })
            .with_children(|header| {
                header.spawn(text("STARSTRIDE", 64.0, GOLD));
                header.spawn(text(
                    "Arcade Hover-Racer • Air Ride & City Trial",
                    18.0,
                    TEXT_DIM,
                ));
            });

            // Selector cards
            root.spawn(Node {
                flex_direction: FlexDirection::Row,
                flex_wrap: FlexWrap::Wrap,
                justify_content: JustifyContent::Center,
                align_items: AlignItems::Stretch,
                column_gap: Val::Px(14.0),
                row_gap: Val::Px(14.0),
                max_width: Val::Percent(96.0),
                ..default()
            })
            .with_children(|cards| {
                // Track card
                cards.spawn(card_node(300.0)).with_children(|card| {
                    card.spawn(text("TRACK", 12.0, GOLD_SOFT));
                    card.spawn((
                        CardText::TrackName,
                        text(value(CardText::TrackName), 22.0, TEXT_MAIN),
                    ));
                    card.spawn((
                        TrackBadgeBox,
                        Node {
                            align_self: AlignSelf::FlexStart,
                            padding: UiRect::axes(Val::Px(8.0), Val::Px(3.0)),
                            ..default()
                        },
                        BackgroundColor(badge_color(data.active_track().mode)),
                    ))
                    .with_children(|badge| {
                        badge.spawn((
                            CardText::TrackBadge,
                            text(value(CardText::TrackBadge), 12.0, Color::WHITE),
                        ));
                    });
                    card.spawn((
                        CardText::TrackDescription,
                        text(value(CardText::TrackDescription), 13.0, TEXT_DIM),
                        Node {
                            min_height: Val::Px(54.0),
                            flex_grow: 1.0,
                            ..default()
                        },
                    ));
                    prev_next_row(card, MenuAction::TrackPrev, MenuAction::TrackNext);
                });

                // Rider card
                cards.spawn(card_node(240.0)).with_children(|card| {
                    card.spawn(text("RIDER", 12.0, GOLD_SOFT));
                    card.spawn((
                        CardText::RiderName,
                        text(value(CardText::RiderName), 22.0, TEXT_MAIN),
                    ));
                    card.spawn((
                        CardText::RiderTitle,
                        text(value(CardText::RiderTitle), 14.0, TEXT_DIM),
                    ));
                    card.spawn((
                        CardText::RiderAbility,
                        text(value(CardText::RiderAbility), 13.0, GOLD),
                        Node {
                            flex_grow: 1.0,
                            ..default()
                        },
                    ));
                    prev_next_row(card, MenuAction::RiderPrev, MenuAction::RiderNext);
                });

                // Machine card
                cards.spawn(card_node(260.0)).with_children(|card| {
                    card.spawn(text("MACHINE", 12.0, GOLD_SOFT));
                    card.spawn((
                        CardText::MachineName,
                        text(value(CardText::MachineName), 22.0, TEXT_MAIN),
                    ));
                    card.spawn((
                        CardText::MachineArchetype,
                        text(value(CardText::MachineArchetype), 12.0, TEXT_DIM),
                    ));
                    card.spawn((
                        CardText::MachineStats,
                        text(value(CardText::MachineStats), 13.0, TEXT_MAIN),
                        Node {
                            flex_grow: 1.0,
                            ..default()
                        },
                    ));
                    prev_next_row(card, MenuAction::MachinePrev, MenuAction::MachineNext);
                });
            });

            // Start button
            root.spawn(Node {
                margin: UiRect::top(Val::Px(6.0)),
                ..default()
            })
            .with_children(|slot| {
                spawn_button(
                    slot,
                    &value(CardText::StartLabel),
                    MenuAction::Start,
                    true,
                    Val::Px(320.0),
                );
            });

            // Controls legend
            root.spawn((
                Node {
                    padding: UiRect::axes(Val::Px(12.0), Val::Px(6.0)),
                    flex_direction: FlexDirection::Column,
                    align_items: AlignItems::Center,
                    row_gap: Val::Px(3.0),
                    ..default()
                },
                BackgroundColor(Color::srgba(0.03, 0.05, 0.12, 0.7)),
            ))
            .with_children(|legend| {
                legend.spawn(text(
                    "A/D Steer • SPACE Charge/Boost & Fast-Drop • W/S Glide Pitch • E Quick Spin • SHIFT Signature • ESC Pause",
                    12.0,
                    TEXT_DIM,
                ));
                legend.spawn(text(
                    "Menu: ENTER/SPACE Start • LEFT/RIGHT Track • UP/DOWN Rider • [ / ] Machine",
                    11.0,
                    GOLD_SOFT,
                ));
            });
        });
}

/// Applies a selection/navigation action from the main menu.
fn apply_main_menu_action(
    action: MenuAction,
    data: &mut GameData,
    reset: &mut PendingSessionReset,
    next_state: &mut NextState<AppState>,
) {
    match action {
        MenuAction::TrackPrev | MenuAction::TrackNext => {
            let delta = if action == MenuAction::TrackNext {
                1
            } else {
                -1
            };
            data.active_track_index =
                cycle_index(data.active_track_index, delta, data.tracks.len());
        }
        MenuAction::RiderPrev | MenuAction::RiderNext => {
            let delta = if action == MenuAction::RiderNext {
                1
            } else {
                -1
            };
            data.active_character_index =
                cycle_index(data.active_character_index, delta, data.characters.len());
        }
        MenuAction::MachinePrev | MenuAction::MachineNext => {
            let delta = if action == MenuAction::MachineNext {
                1
            } else {
                -1
            };
            data.active_machine_index =
                cycle_index(data.active_machine_index, delta, data.machines.len());
        }
        MenuAction::Start => {
            let (pending, state) = session_start_for(data.active_track().mode);
            *reset = pending;
            next_state.set(state);
        }
        MenuAction::Resume | MenuAction::Restart | MenuAction::MainMenu => {}
    }
}

fn main_menu_buttons(
    buttons: Query<(&Interaction, &MenuButton), Changed<Interaction>>,
    mut data: ResMut<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    for (interaction, button) in &buttons {
        if *interaction == Interaction::Pressed {
            apply_main_menu_action(button.action, &mut data, &mut reset, &mut next_state);
        }
    }
}

fn main_menu_keyboard(
    keys: Res<ButtonInput<KeyCode>>,
    mut data: ResMut<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    const BINDINGS: [(KeyCode, MenuAction); 10] = [
        (KeyCode::ArrowLeft, MenuAction::TrackPrev),
        (KeyCode::ArrowRight, MenuAction::TrackNext),
        (KeyCode::ArrowUp, MenuAction::RiderPrev),
        (KeyCode::ArrowDown, MenuAction::RiderNext),
        (KeyCode::BracketLeft, MenuAction::MachinePrev),
        (KeyCode::BracketRight, MenuAction::MachineNext),
        (KeyCode::Tab, MenuAction::MachineNext),
        (KeyCode::Enter, MenuAction::Start),
        (KeyCode::NumpadEnter, MenuAction::Start),
        (KeyCode::Space, MenuAction::Start),
    ];
    for (key, action) in BINDINGS {
        if keys.just_pressed(key) {
            apply_main_menu_action(action, &mut data, &mut reset, &mut next_state);
            if action == MenuAction::Start {
                return;
            }
        }
    }
}

fn refresh_selection_cards(
    data: Res<GameData>,
    mut texts: Query<(&CardText, &mut Text)>,
    mut badges: Query<&mut BackgroundColor, With<TrackBadgeBox>>,
) {
    if !data.is_changed() {
        return;
    }
    for (which, mut text) in &mut texts {
        let value = card_text_value(&data, *which);
        if text.0 != value {
            text.0 = value;
        }
    }
    let color = badge_color(data.active_track().mode);
    for mut background in &mut badges {
        background.0 = color;
    }
}

fn paint_menu_buttons(
    mut buttons: Query<(&Interaction, &MenuButton, &mut BackgroundColor), Changed<Interaction>>,
) {
    for (interaction, button, mut background) in &mut buttons {
        background.0 = menu_button_color(*interaction, button.primary);
    }
}

// ---------------------------------------------------------------------------
// Pause overlay
// ---------------------------------------------------------------------------

fn spawn_pause_overlay(mut commands: Commands) {
    commands
        .spawn((
            PauseRoot,
            full_screen_root(Color::srgba(0.01, 0.02, 0.06, 0.55)),
        ))
        .with_children(|root| {
            root.spawn((
                Node {
                    width: Val::Px(320.0),
                    padding: UiRect::all(Val::Px(24.0)),
                    flex_direction: FlexDirection::Column,
                    align_items: AlignItems::Stretch,
                    row_gap: Val::Px(12.0),
                    border: UiRect::all(Val::Px(2.0)),
                    ..default()
                },
                BackgroundColor(FROSTED_CARD),
                BorderColor::all(GOLD_SOFT),
            ))
            .with_children(|card| {
                card.spawn((
                    text("PAUSED", 40.0, GOLD),
                    Node {
                        align_self: AlignSelf::Center,
                        margin: UiRect::bottom(Val::Px(6.0)),
                        ..default()
                    },
                ));
                spawn_button(card, "RESUME  (Esc)", MenuAction::Resume, true, Val::Auto);
                spawn_button(card, "RESTART  (R)", MenuAction::Restart, false, Val::Auto);
                spawn_button(
                    card,
                    "MAIN MENU  (M)",
                    MenuAction::MainMenu,
                    false,
                    Val::Auto,
                );
            });
        });
}

/// Shared handler for pause/results navigation.
fn apply_session_action(
    action: MenuAction,
    data: &GameData,
    reset: &mut PendingSessionReset,
    next_state: &mut NextState<AppState>,
) {
    match action {
        MenuAction::Resume => next_state.set(AppState::Playing),
        MenuAction::Restart | MenuAction::Start => {
            let (pending, state) = session_start_for(data.active_track().mode);
            *reset = pending;
            next_state.set(state);
        }
        MenuAction::MainMenu => next_state.set(AppState::MainMenu),
        _ => {}
    }
}

fn pause_buttons(
    buttons: Query<(&Interaction, &MenuButton), Changed<Interaction>>,
    data: Res<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    for (interaction, button) in &buttons {
        if *interaction == Interaction::Pressed {
            apply_session_action(button.action, &data, &mut reset, &mut next_state);
        }
    }
}

fn pause_keyboard(
    keys: Res<ButtonInput<KeyCode>>,
    data: Res<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    let action = if keys.just_pressed(KeyCode::Escape) {
        MenuAction::Resume
    } else if keys.just_pressed(KeyCode::KeyR) {
        MenuAction::Restart
    } else if keys.just_pressed(KeyCode::KeyM) {
        MenuAction::MainMenu
    } else {
        return;
    };
    apply_session_action(action, &data, &mut reset, &mut next_state);
}

// ---------------------------------------------------------------------------
// Results overlay
// ---------------------------------------------------------------------------

/// One row of the rendered podium table.
#[derive(Debug, Clone, PartialEq)]
struct PodiumRow {
    place: String,
    name: String,
    detail: String,
    is_player: bool,
}

/// Flattens the match summary into display-ready podium rows and stat pairs.
fn results_view(summary: &MatchSummary) -> (Vec<PodiumRow>, Vec<(&'static str, String)>) {
    let podium = summary
        .podium
        .iter()
        .take(4)
        .enumerate()
        .map(|(i, entry)| PodiumRow {
            place: ordinal(if entry.rank == 0 { i + 1 } else { entry.rank }),
            name: format!("{}  ({})", entry.name, entry.machine_name),
            detail: entry.metric_label.clone(),
            is_player: entry.is_player,
        })
        .collect();
    let stats = vec![
        ("Time", format_race_time(summary.total_time_secs)),
        (
            "Best Lap",
            summary
                .best_lap_secs
                .map_or_else(|| "--".to_string(), format_race_time),
        ),
        (
            "Perfect Landings",
            summary.stats.perfect_landings.to_string(),
        ),
        ("Max Rail Chain", summary.stats.max_rail_chain.to_string()),
        ("Peak km/h", format!("{:.0}", summary.stats.peak_speed_kmh)),
    ];
    (podium, stats)
}

fn spawn_results_overlay(mut commands: Commands, summary: Option<Res<MatchSummary>>) {
    let summary = summary.map(|s| s.clone()).unwrap_or_default();
    let (podium, stats) = results_view(&summary);

    commands
        .spawn((
            ResultsRoot,
            full_screen_root(Color::srgba(0.02, 0.03, 0.10, 0.62)),
        ))
        .with_children(|root| {
            root.spawn((
                Node {
                    width: Val::Px(560.0),
                    max_width: Val::Percent(94.0),
                    padding: UiRect::all(Val::Px(22.0)),
                    flex_direction: FlexDirection::Column,
                    row_gap: Val::Px(10.0),
                    border: UiRect::all(Val::Px(2.0)),
                    ..default()
                },
                BackgroundColor(FROSTED_CARD),
                BorderColor::all(GOLD_SOFT),
            ))
            .with_children(|card| {
                card.spawn((
                    text(summary.headline.clone(), 38.0, GOLD),
                    Node {
                        align_self: AlignSelf::Center,
                        ..default()
                    },
                ));
                card.spawn((
                    text(
                        format!(
                            "{} • {} • You placed {} of {}",
                            summary.mode_label,
                            summary.track_name,
                            ordinal(summary.player_rank.max(1)),
                            summary.total_racers
                        ),
                        14.0,
                        TEXT_DIM,
                    ),
                    Node {
                        align_self: AlignSelf::Center,
                        margin: UiRect::bottom(Val::Px(6.0)),
                        ..default()
                    },
                ));

                // Podium table
                card.spawn(Node {
                    flex_direction: FlexDirection::Column,
                    row_gap: Val::Px(4.0),
                    ..default()
                })
                .with_children(|table| {
                    for row in &podium {
                        let (bg, fg) = if row.is_player {
                            (GOLD, NAVY_INK)
                        } else {
                            (Color::srgba(0.10, 0.15, 0.30, 0.85), TEXT_MAIN)
                        };
                        table
                            .spawn((
                                Node {
                                    flex_direction: FlexDirection::Row,
                                    align_items: AlignItems::Center,
                                    column_gap: Val::Px(12.0),
                                    padding: UiRect::axes(Val::Px(10.0), Val::Px(6.0)),
                                    ..default()
                                },
                                BackgroundColor(bg),
                            ))
                            .with_children(|line| {
                                line.spawn((
                                    text(row.place.clone(), 16.0, fg),
                                    Node {
                                        width: Val::Px(44.0),
                                        ..default()
                                    },
                                ));
                                line.spawn((
                                    text(row.name.clone(), 16.0, fg),
                                    Node {
                                        flex_grow: 1.0,
                                        ..default()
                                    },
                                ));
                                line.spawn(text(row.detail.clone(), 14.0, fg));
                            });
                    }
                });

                // Key stats
                card.spawn(Node {
                    flex_direction: FlexDirection::Row,
                    flex_wrap: FlexWrap::Wrap,
                    justify_content: JustifyContent::SpaceBetween,
                    row_gap: Val::Px(8.0),
                    column_gap: Val::Px(8.0),
                    margin: UiRect::vertical(Val::Px(8.0)),
                    ..default()
                })
                .with_children(|grid| {
                    for (label, value) in &stats {
                        grid.spawn((
                            Node {
                                flex_direction: FlexDirection::Column,
                                align_items: AlignItems::Center,
                                min_width: Val::Px(92.0),
                                padding: UiRect::all(Val::Px(6.0)),
                                border: UiRect::all(Val::Px(1.0)),
                                ..default()
                            },
                            BackgroundColor(NAVY_CARD),
                            BorderColor::all(Color::srgba(0.95, 0.78, 0.28, 0.4)),
                        ))
                        .with_children(|tile| {
                            tile.spawn(text(*label, 11.0, TEXT_DIM));
                            tile.spawn(text(value.clone(), 18.0, TEXT_MAIN));
                        });
                    }
                });

                // Actions
                card.spawn(Node {
                    flex_direction: FlexDirection::Row,
                    justify_content: JustifyContent::Center,
                    column_gap: Val::Px(12.0),
                    ..default()
                })
                .with_children(|row| {
                    spawn_button(row, "PLAY AGAIN", MenuAction::Restart, true, Val::Px(200.0));
                    spawn_button(
                        row,
                        "MAIN MENU",
                        MenuAction::MainMenu,
                        false,
                        Val::Px(160.0),
                    );
                });
                card.spawn((
                    text("ENTER Play Again • ESC Main Menu", 11.0, TEXT_DIM),
                    Node {
                        align_self: AlignSelf::Center,
                        ..default()
                    },
                ));
            });
        });
}

fn results_buttons(
    buttons: Query<(&Interaction, &MenuButton), Changed<Interaction>>,
    data: Res<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    for (interaction, button) in &buttons {
        if *interaction == Interaction::Pressed {
            apply_session_action(button.action, &data, &mut reset, &mut next_state);
        }
    }
}

fn results_keyboard(
    keys: Res<ButtonInput<KeyCode>>,
    data: Res<GameData>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    let action = if keys.any_just_pressed([KeyCode::Enter, KeyCode::NumpadEnter, KeyCode::KeyR]) {
        MenuAction::Restart
    } else if keys.any_just_pressed([KeyCode::Escape, KeyCode::KeyM]) {
        MenuAction::MainMenu
    } else {
        return;
    };
    apply_session_action(action, &data, &mut reset, &mut next_state);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stat_bar_fills_by_rating() {
        assert_eq!(format_stat_bar(0), "[-----]");
        assert_eq!(format_stat_bar(3), "[###--]");
        assert_eq!(format_stat_bar(5), "[#####]");
    }

    #[test]
    fn stat_bar_clamps_overflow() {
        assert_eq!(format_stat_bar(9), format_stat_bar(5));
        assert_eq!(format_stat_bar(u8::MAX), "[#####]");
    }

    #[test]
    fn stat_bars_have_constant_width() {
        for rating in 0..=MAX_STAT_RATING {
            let bar = format_stat_bar(rating);
            assert_eq!(bar.len(), 7);
            assert_eq!(bar.matches('#').count(), usize::from(rating));
        }
    }

    #[test]
    fn race_time_formats_minutes_seconds_millis() {
        assert_eq!(format_race_time(0.0), "0:00.000");
        assert_eq!(format_race_time(83.456), "1:23.456");
        assert_eq!(format_race_time(605.5), "10:05.500");
    }

    #[test]
    fn race_time_rounds_to_nearest_millisecond() {
        assert_eq!(format_race_time(59.9996), "1:00.000");
    }

    #[test]
    fn race_time_rejects_invalid_input() {
        assert_eq!(format_race_time(-1.0), "--:--.---");
        assert_eq!(format_race_time(f32::NAN), "--:--.---");
        assert_eq!(format_race_time(f32::INFINITY), "--:--.---");
    }

    #[test]
    fn button_colors_differ_per_interaction() {
        for primary in [true, false] {
            let none = menu_button_color(Interaction::None, primary);
            let hover = menu_button_color(Interaction::Hovered, primary);
            let pressed = menu_button_color(Interaction::Pressed, primary);
            assert_ne!(none, hover);
            assert_ne!(hover, pressed);
            assert_ne!(none, pressed);
        }
    }

    #[test]
    fn primary_button_is_gold() {
        assert_eq!(menu_button_color(Interaction::None, true), GOLD);
        assert_ne!(
            menu_button_color(Interaction::None, true),
            menu_button_color(Interaction::None, false)
        );
    }

    #[test]
    fn ordinals_cover_podium_and_teens() {
        let got: Vec<String> = [1, 2, 3, 4, 11, 12, 13, 21, 22, 103]
            .into_iter()
            .map(ordinal)
            .collect();
        assert_eq!(
            got,
            [
                "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "103rd"
            ]
        );
    }

    #[test]
    fn cycle_index_wraps_both_directions() {
        assert_eq!(cycle_index(0, -1, 5), 4);
        assert_eq!(cycle_index(4, 1, 5), 0);
        assert_eq!(cycle_index(2, 1, 7), 3);
        assert_eq!(cycle_index(3, 0, 0), 0);
    }

    #[test]
    fn cycling_visits_every_entry() {
        for len in [5usize, 7, 8] {
            let mut index = 0;
            let mut seen = vec![false; len];
            for _ in 0..len {
                seen[index] = true;
                index = cycle_index(index, 1, len);
            }
            assert!(seen.into_iter().all(|v| v));
            assert_eq!(index, 0);
        }
    }

    #[test]
    fn mode_badges_and_humanized_ids() {
        assert_eq!(mode_badge(TrackMode::AirRide), "AIR RIDE");
        assert_eq!(mode_badge(TrackMode::CityTrial), "CITY TRIAL");
        assert_eq!(humanize_id("star_spark"), "Star Spark");
        assert_eq!(humanize_id("glider"), "Glider");
        assert_eq!(humanize_id(""), "");
    }

    #[test]
    fn session_start_routes_by_mode() {
        let (reset, state) = session_start_for(TrackMode::AirRide);
        assert!(reset.requested && reset.start_countdown);
        assert_eq!(state, AppState::Countdown);
        let (reset, state) = session_start_for(TrackMode::CityTrial);
        assert!(reset.requested && !reset.start_countdown);
        assert_eq!(state, AppState::Playing);
    }

    #[test]
    fn results_view_highlights_player_and_formats_stats() {
        use super::super::app_state::PodiumEntry;
        let mut summary = MatchSummary {
            headline: "1st Place!".into(),
            total_time_secs: 83.456,
            best_lap_secs: Some(27.5),
            ..default()
        };
        summary.stats.perfect_landings = 4;
        summary.stats.max_rail_chain = 7;
        summary.stats.peak_speed_kmh = 211.6;
        summary.podium = (1..=5)
            .map(|rank| PodiumEntry {
                rank,
                name: format!("Racer {rank}"),
                machine_name: "Comet Star".into(),
                metric_label: "1:23.456".into(),
                is_player: rank == 2,
            })
            .collect();
        let (podium, stats) = results_view(&summary);
        assert_eq!(podium.len(), 4);
        assert_eq!(podium[1].place, "2nd");
        assert!(podium[1].is_player && !podium[0].is_player);
        let get = |label: &str| stats.iter().find(|(l, _)| *l == label).unwrap().1.clone();
        assert_eq!(get("Time"), "1:23.456");
        assert_eq!(get("Best Lap"), "0:27.500");
        assert_eq!(get("Perfect Landings"), "4");
        assert_eq!(get("Max Rail Chain"), "7");
        assert_eq!(get("Peak km/h"), "212");
    }

    #[test]
    fn selection_text_matches_embedded_data() {
        let mut data = GameData::load_embedded();
        assert_eq!(
            (
                data.tracks.len(),
                data.characters.len(),
                data.machines.len()
            ),
            (5, 7, 8)
        );
        for i in 0..data.tracks.len() {
            data.active_track_index = i;
            let badge = card_text_value(&data, CardText::TrackBadge);
            assert_eq!(badge, mode_badge(data.tracks[i].mode));
            assert!(!card_text_value(&data, CardText::TrackName).is_empty());
        }
        let stats = card_text_value(&data, CardText::MachineStats);
        assert!(!stats.is_empty());
        for label in ["Speed", "Boost", "Handling", "Glide"] {
            assert!(stats.contains(label));
        }
    }
}
