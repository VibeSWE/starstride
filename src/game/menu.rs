//! Main menu, rider/machine/track selector, pause overlay and results screen.
//!
//! Everything here is plain Bevy UI (no OS APIs), so it behaves identically on
//! native and `wasm32-unknown-unknown`. Each screen is spawned on `OnEnter` and
//! despawned on `OnExit` of its [`AppState`], and its buttons/keyboard shortcuts
//! only run while that state is active.

#![allow(deprecated)]

use bevy::prelude::*;

use super::app_state::{AppState, MatchSummary, PendingSessionReset};
use super::free_run::{FreeRunState, swap_to_next_machine};
use super::schedule::StarstrideSet;
use super::ui_text::ascii_ui;
pub use super::ui_text::truncate_description;
use crate::config::{GameData, TrackMode};
use crate::mechanics::juice::{AudioCue, AudioCueQueue};

pub struct MenuPlugin;

impl Plugin for MenuPlugin {
    fn build(&self, app: &mut App) {
        // Menu actions request a reset for the next frame. Always write it
        // after Input consumes this frame's request, so WorldSync sees it.
        // The touch layout uses native browser buttons and the same actions.
        if super::mobile::uses_touch(app) {
            app.add_systems(
                Update,
                (
                    main_menu_keyboard.run_if(in_state(AppState::MainMenu)),
                    pause_keyboard.run_if(in_state(AppState::Paused)),
                    results_keyboard.run_if(in_state(AppState::Results)),
                )
                    .in_set(StarstrideSet::Ui),
            );
            return;
        }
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
                        fit_menu,
                    )
                        .chain()
                        .run_if(in_state(AppState::MainMenu)),
                    (pause_buttons, pause_keyboard).run_if(in_state(AppState::Paused)),
                    (results_buttons, results_keyboard).run_if(in_state(AppState::Results)),
                )
                    .in_set(StarstrideSet::Ui),
            );
    }
}

// ---------------------------------------------------------------------------
// Palette
// ---------------------------------------------------------------------------

const NAVY_CARD: Color = Color::srgba(0.04, 0.07, 0.17, 0.86);
const FROSTED_CARD: Color = Color::srgba(0.05, 0.08, 0.18, 0.92);
const GOLD: Color = Color::srgb(0.98, 0.80, 0.26);
const GOLD_SOFT: Color = Color::srgba(0.95, 0.78, 0.28, 0.85);
const TEXT_MAIN: Color = Color::srgb(0.95, 0.97, 1.0);
const TEXT_DIM: Color = Color::srgba(0.78, 0.85, 0.97, 0.88);
const AIR_RIDE_BADGE: Color = Color::srgb(0.25, 0.62, 1.0);
const CITY_TRIAL_BADGE: Color = Color::srgb(0.95, 0.45, 0.25);
const FREE_RUN_BADGE: Color = Color::srgb(0.16, 0.76, 0.56);
const FREE_RUN_TEXT: Color = Color::srgb(0.48, 0.96, 0.78);
const NAVY_INK: Color = Color::srgb(0.06, 0.07, 0.15);

// ---------------------------------------------------------------------------
// Pure helpers (unit tested)
// ---------------------------------------------------------------------------

/// Track descriptions are cut to this many characters (on a word boundary)
/// so even long JSON descriptions never push the card past its buttons.
pub const TRACK_DESCRIPTION_MAX_CHARS: usize = 175;
/// Main Menu subtitle (printable ASCII only).
pub const MENU_SUBTITLE: &str = "Arcade Hover-Racer  |  Air Ride, City Trial & Free Run";
/// Clean single-line Main Menu footer legend (printable ASCII only).
pub const MENU_FOOTER_LEGEND: &str =
    "ENTER Start  |  F Free Run  |  Arrows Select  |  [ / ] Machine";
/// Results screen keyboard hint.
pub const RESULTS_HINT: &str = "ENTER Play Again  |  ESC Main Menu";
/// Active Pause-screen keyboard shortcuts in Air Ride and City Trial.
pub const PAUSE_KEYS_HINT: &str = "ESC Resume  |  R Restart  |  M Main Menu";
/// Active Pause-screen keyboard shortcuts in Free Run.
pub const PAUSE_FREE_RUN_KEYS_HINT: &str =
    "ESC Resume  |  R Restart Session  |  TAB Next Machine  |  M Main Menu";
/// Note pointing players to the in-play driving controls overlay.
pub const PAUSE_PLAY_CONTROLS_NOTE: &str = "Press H during play for driving controls";

/// Active Pause-screen keyboard shortcut legend for the current mode.
pub fn pause_keys_hint(free_run: bool) -> &'static str {
    if free_run {
        PAUSE_FREE_RUN_KEYS_HINT
    } else {
        PAUSE_KEYS_HINT
    }
}

/// Restart button label on the Pause screen.
pub fn pause_restart_label(free_run: bool) -> &'static str {
    if free_run {
        "RESTART SESSION  (R)"
    } else {
        "RESTART  (R)"
    }
}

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
        TrackMode::FreeRun => "FREE RUN",
    }
}

/// Primary call-to-action label for a track mode.
pub fn start_label(mode: TrackMode) -> &'static str {
    match mode {
        TrackMode::AirRide => "PLAY RACE",
        TrackMode::CityTrial => "START TRIAL",
        TrackMode::FreeRun => "ENTER FREE RUN",
    }
}

/// Index of the first Free Run track, if `tracks.json` defines one.
pub fn free_run_track_index(data: &GameData) -> Option<usize> {
    data.tracks.iter().position(|t| t.mode.is_free_run())
}

/// One-line results summary, e.g. `AIR RIDE | Sky Meadow | You placed 1st of 4`.
pub fn results_subtitle(summary: &MatchSummary) -> String {
    ascii_ui(&format!(
        "{}  |  {}  |  You placed {} of {}",
        summary.mode_label,
        summary.track_name,
        ordinal(summary.player_rank.max(1)),
        summary.total_racers
    ))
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
    // Only Air Ride races use the 3-2-1 countdown; City Trial and Free Run
    // drop straight into play.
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

#[derive(Clone, Copy, PartialEq, Eq, Debug, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) enum MenuAction {
    TrackPrev,
    TrackNext,
    RiderPrev,
    RiderNext,
    MachinePrev,
    MachineNext,
    Start,
    /// Main Menu shortcut: switch to the Free Run track and start it.
    FreeRunIsland,
    /// Pause overlay (Free Run): swap to the next machine.
    NextMachine,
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
                border_radius: BorderRadius::px(18., 8., 18., 8.),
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
    let value = match which {
        CardText::TrackName => track.name.clone(),
        CardText::TrackBadge => mode_badge(track.mode).to_string(),
        CardText::TrackDescription => {
            truncate_description(&ascii_ui(&track.description), TRACK_DESCRIPTION_MAX_CHARS)
        }
        CardText::RiderName => rider.name.clone(),
        CardText::RiderTitle => rider.title.clone(),
        CardText::RiderAbility => {
            format!("Signature  /  {}", humanize_id(&rider.signature_ability))
        }
        CardText::MachineName => machine.name.clone(),
        CardText::MachineArchetype => humanize_id(&machine.archetype).to_uppercase(),
        CardText::StartLabel => start_label(track.mode).to_string(),
    };
    // Data-driven JSON text may contain typographic glyphs the default font
    // cannot draw; force everything to printable ASCII.
    ascii_ui(&value)
}

fn badge_color(mode: TrackMode) -> Color {
    match mode {
        TrackMode::AirRide => AIR_RIDE_BADGE,
        TrackMode::CityTrial => CITY_TRIAL_BADGE,
        TrackMode::FreeRun => FREE_RUN_BADGE,
    }
}

// ---------------------------------------------------------------------------
// Main menu
// ---------------------------------------------------------------------------

const CYAN: Color = Color::srgb(0.39, 0.94, 1.);
const INK_BLUE: Color = Color::srgba(0.032, 0.068, 0.18, 0.95);

#[derive(Component)]
struct StatPip {
    stat: usize,
    point: u8,
}

#[derive(Component, Clone, Copy)]
enum MenuRegion {
    Selectors,
    Logo,
    Mark,
    Tip,
}

fn menu_placement(portrait: bool, region: MenuRegion) -> Node {
    let base = Node {
        position_type: PositionType::Absolute,
        justify_content: JustifyContent::Center,
        align_items: AlignItems::Center,
        ..default()
    };
    match region {
        MenuRegion::Logo => Node {
            width: if portrait { percent(100) } else { percent(56) },
            top: if portrait { px(-19) } else { px(10) },
            left: px(0),
            ..base
        },
        MenuRegion::Mark => {
            let width = if portrait { 380. } else { 508. };
            Node {
                width: px(width),
                height: px(width * 0.375),
                ..default()
            }
        }
        MenuRegion::Tip => Node {
            display: if portrait {
                Display::None
            } else {
                Display::Flex
            },
            width: percent(56),
            bottom: px(38),
            left: px(0),
            ..base
        },
        MenuRegion::Selectors => Node {
            flex_direction: FlexDirection::Column,
            row_gap: px(14),
            width: px(498),
            right: if portrait { Val::Auto } else { percent(4) },
            bottom: if portrait { px(34) } else { Val::Auto },
            ..base
        },
    }
}

fn fit_menu(
    window: Single<&Window, With<bevy::window::PrimaryWindow>>,
    mut parts: Query<(&MenuRegion, &mut Node)>,
) {
    for (region, mut node) in &mut parts {
        node.set_if_neq(menu_placement(
            window.width() < window.height() * super::ui_style::PORTRAIT,
            *region,
        ));
    }
}

fn selector_button(parent: &mut ChildSpawnerCommands, action: MenuAction, label: &str) {
    parent
        .spawn((
            bevy::ui::FocusPolicy::Block,
            Interaction::None,
            MenuButton {
                action,
                primary: false,
            },
            Node {
                width: px(47),
                height: px(47),
                border_radius: BorderRadius::MAX,
                justify_content: JustifyContent::Center,
                align_items: AlignItems::Center,
                border: UiRect::all(px(1.5)),
                flex_shrink: 0.,
                ..default()
            },
            BorderColor::all(Color::srgba(0.43, 0.84, 1., 0.55)),
            BackgroundColor(menu_button_color(Interaction::None, false)),
        ))
        .with_children(|btn| {
            btn.spawn(text(label, 26., TEXT_MAIN));
        });
}

fn ratings(parent: &mut ChildSpawnerCommands, data: &GameData) {
    parent
        .spawn(Node {
            width: percent(100),
            flex_wrap: FlexWrap::Wrap,
            row_gap: px(4),
            ..default()
        })
        .with_children(|grid| {
            for (stat, label) in ["Speed", "Boost", "Handling", "Glide"]
                .into_iter()
                .enumerate()
            {
                grid.spawn(Node {
                    width: percent(50),
                    align_items: AlignItems::Center,
                    column_gap: px(3),
                    ..default()
                })
                .with_children(|row| {
                    row.spawn((
                        Node {
                            width: px(68),
                            ..default()
                        },
                        text(label, 13., TEXT_MAIN),
                    ));
                    for point in 1..=MAX_STAT_RATING {
                        let pip = StatPip { stat, point };
                        let color = rating_color(data, &pip);
                        row.spawn((
                            pip,
                            Node {
                                width: px(15),
                                height: px(10),
                                border_radius: BorderRadius::px(4., 1., 4., 1.),
                                ..default()
                            },
                            BackgroundColor(color),
                        ));
                    }
                });
            }
        });
}

fn rating_color(data: &GameData, pip: &StatPip) -> Color {
    let r = &data.active_machine().stats_rating;
    if pip.point <= [r.speed, r.boost, r.handling, r.glide][pip.stat] {
        [CYAN, GOLD, FREE_RUN_TEXT, Color::srgb(1., 0.55, 0.81)][pip.stat]
    } else {
        Color::srgb(0.20, 0.27, 0.43)
    }
}

fn selection(parent: &mut ChildSpawnerCommands, data: &GameData, title: CardText) {
    let (label, previous, next, shortcut) = match title {
        CardText::TrackName => (
            "COURSE",
            MenuAction::TrackPrev,
            MenuAction::TrackNext,
            "LEFT / RIGHT",
        ),
        CardText::RiderName => (
            "RIDER",
            MenuAction::RiderPrev,
            MenuAction::RiderNext,
            "UP / DOWN",
        ),
        _ => (
            "MACHINE",
            MenuAction::MachinePrev,
            MenuAction::MachineNext,
            "TAB   or   [  ]",
        ),
    };
    let value = |field| card_text_value(data, field);
    parent
        .spawn((
            Node {
                width: percent(100),
                align_items: AlignItems::Center,
                column_gap: px(15),
                padding: UiRect::axes(px(15), px(17)),
                border: UiRect::all(px(2)),
                border_radius: BorderRadius::px(27., 13., 27., 13.),
                ..default()
            },
            BackgroundColor(INK_BLUE),
            super::ui_style::panel_finish(),
            BorderColor::all(Color::srgba(0.48, 0.84, 1., 0.68)),
        ))
        .with_children(|row| {
            selector_button(row, previous, "<");
            row.spawn(Node {
                flex_direction: FlexDirection::Column,
                width: px(340),
                row_gap: px(3),
                ..default()
            })
            .with_children(|body| {
                body.spawn(Node {
                    width: percent(100),
                    column_gap: px(9),
                    align_items: AlignItems::Center,
                    ..default()
                })
                .with_children(|line| {
                    line.spawn(text(label, 14., CYAN));
                    if title == CardText::TrackName {
                        line.spawn((
                            TrackBadgeBox,
                            Node {
                                border_radius: BorderRadius::MAX,
                                padding: UiRect::axes(px(9), px(1)),
                                ..default()
                            },
                            BackgroundColor(badge_color(data.active_track().mode)),
                        ))
                        .with_children(|badge| {
                            badge.spawn((
                                CardText::TrackBadge,
                                text(value(CardText::TrackBadge), 12., NAVY_INK),
                            ));
                        });
                    } else if title == CardText::MachineName {
                        line.spawn((
                            CardText::MachineArchetype,
                            text(value(CardText::MachineArchetype), 12., GOLD),
                        ));
                    }
                    line.spawn(Node {
                        margin: UiRect::left(Val::Auto),
                        ..default()
                    })
                    .with_children(|tools| {
                        if title == CardText::MachineName {
                            super::garage::entry_button(tools, px(123), px(32));
                        } else {
                            tools.spawn(text(shortcut, 11., TEXT_DIM));
                        }
                    });
                });
                body.spawn((title, text(value(title), 26., Color::WHITE)));
                if title == CardText::TrackName {
                    body.spawn((
                        CardText::TrackDescription,
                        Node {
                            width: percent(100),
                            ..default()
                        },
                        text(value(CardText::TrackDescription), 14., TEXT_DIM),
                    ));
                } else if title == CardText::RiderName {
                    body.spawn((
                        CardText::RiderTitle,
                        text(value(CardText::RiderTitle), 14., TEXT_DIM),
                    ));
                    body.spawn((
                        CardText::RiderAbility,
                        text(value(CardText::RiderAbility), 13., GOLD),
                    ));
                } else {
                    ratings(body, data);
                }
            });
            selector_button(row, next, ">");
        });
}

fn free_run_shortcut(data: &GameData) -> Display {
    if data.active_track().mode.is_free_run() {
        Display::None
    } else {
        Display::Flex
    }
}

fn start_button(parent: &mut ChildSpawnerCommands, data: &GameData, primary: bool) {
    let (label, key, action) = if primary {
        (
            start_label(data.active_track().mode),
            "ENTER",
            MenuAction::Start,
        )
    } else {
        ("FREE RUN", "F", MenuAction::FreeRunIsland)
    };
    let ink = if primary { NAVY_INK } else { FREE_RUN_TEXT };
    parent
        .spawn((
            bevy::ui::FocusPolicy::Block,
            Interaction::None,
            MenuButton { action, primary },
            Node {
                display: if primary {
                    Display::Flex
                } else {
                    free_run_shortcut(data)
                },
                flex_grow: 1.,
                height: px(66),
                justify_content: JustifyContent::Center,
                align_items: AlignItems::Center,
                column_gap: px(14),
                border_radius: BorderRadius::px(26., 12., 26., 12.),
                border: UiRect::all(px(2)),
                ..default()
            },
            BackgroundColor(menu_button_color(Interaction::None, primary)),
            BorderColor::all(if primary {
                Color::srgb(1., 0.97, 0.77)
            } else {
                FREE_RUN_TEXT
            }),
            BoxShadow::new(
                if primary {
                    Color::srgb(0.81, 0.36, 0.07)
                } else {
                    NAVY_INK
                },
                px(0),
                px(5),
                px(0),
                px(0),
            ),
        ))
        .with_children(|button| {
            if primary {
                button.spawn((CardText::StartLabel, text(label, 24., ink)));
            } else {
                button.spawn(text(label, 19., ink));
            }
            button
                .spawn((
                    Node {
                        padding: UiRect::axes(px(7), px(3)),
                        border: UiRect::all(px(1.5)),
                        border_radius: BorderRadius::all(px(6)),
                        ..default()
                    },
                    BorderColor::all(ink),
                ))
                .with_children(|cap| {
                    cap.spawn(text(key, 12., ink));
                });
        });
}

fn spawn_main_menu(mut commands: Commands, data: Res<GameData>, server: Res<AssetServer>) {
    commands
        .spawn((
            MainMenuRoot,
            full_screen_root(Color::srgba(0.03, 0.09, 0.22, 0.055)),
        ))
        .with_children(|root| {
            root.spawn((MenuRegion::Logo, menu_placement(false, MenuRegion::Logo)))
                .with_children(|logo| {
                    logo.spawn((
                        ImageNode::new(server.load("ui/starstride_logo.png")),
                        MenuRegion::Mark,
                        menu_placement(false, MenuRegion::Mark),
                    ));
                });
            root.spawn((MenuRegion::Tip, menu_placement(false, MenuRegion::Tip)))
                .with_children(|tip| {
                    tip.spawn((
                        Node {
                            align_items: AlignItems::Center,
                            column_gap: px(11),
                            padding: UiRect::axes(px(21), px(9)),
                            border_radius: BorderRadius::MAX,
                            ..default()
                        },
                        BackgroundColor(Color::srgba(0.02, 0.07, 0.17, 0.84)),
                    ))
                    .with_children(|hint| {
                        hint.spawn(text("Hold", 15., TEXT_MAIN));
                        hint.spawn((
                            Node {
                                padding: UiRect::axes(px(10), px(3)),
                                border_radius: BorderRadius::all(px(6)),
                                ..default()
                            },
                            BackgroundColor(GOLD),
                        ))
                        .with_children(|key| {
                            key.spawn(text("SPACE", 13., NAVY_INK));
                        });
                        hint.spawn(text("to charge. Release to boost!", 15., TEXT_MAIN));
                    });
                });
            root.spawn((
                MenuRegion::Selectors,
                menu_placement(false, MenuRegion::Selectors),
            ))
            .with_children(|col| {
                for field in [
                    CardText::TrackName,
                    CardText::RiderName,
                    CardText::MachineName,
                ] {
                    selection(col, &data, field);
                }
                col.spawn(Node {
                    width: percent(100),
                    column_gap: px(13),
                    margin: UiRect::top(px(7)),
                    ..default()
                })
                .with_children(|go| {
                    start_button(go, &data, true);
                    if free_run_track_index(&data).is_some() {
                        start_button(go, &data, false);
                    }
                });
            });
        });
}

/// Applies a selection/navigation action from the main menu.
pub(super) fn apply_main_menu_action(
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
        MenuAction::FreeRunIsland => {
            // No-op when tracks.json has no Free Run track yet.
            if let Some(index) = free_run_track_index(data) {
                data.active_track_index = index;
                let (pending, state) = session_start_for(TrackMode::FreeRun);
                *reset = pending;
                next_state.set(state);
            }
        }
        MenuAction::NextMachine
        | MenuAction::Resume
        | MenuAction::Restart
        | MenuAction::MainMenu => {}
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
    const BINDINGS: [(KeyCode, MenuAction); 11] = [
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
        (KeyCode::KeyF, MenuAction::FreeRunIsland),
    ];
    for (key, action) in BINDINGS {
        if keys.just_pressed(key) {
            apply_main_menu_action(action, &mut data, &mut reset, &mut next_state);
            if matches!(action, MenuAction::Start | MenuAction::FreeRunIsland) {
                return;
            }
        }
    }
}

fn refresh_selection_cards(
    data: Res<GameData>,
    mut texts: Query<(&CardText, &mut Text)>,
    mut badges: Query<&mut BackgroundColor, (With<TrackBadgeBox>, Without<StatPip>)>,
    mut pips: Query<(&StatPip, &mut BackgroundColor)>,
    mut buttons: Query<(&MenuButton, &mut Node)>,
) {
    if !data.is_changed() {
        return;
    }
    for (button, mut layout) in &mut buttons {
        if button.action == MenuAction::FreeRunIsland {
            layout.display = free_run_shortcut(&data);
        }
    }
    for (which, mut text) in &mut texts {
        let value = card_text_value(&data, *which);
        if text.0 != value {
            text.0 = value;
        }
    }
    for (pip, mut fill) in &mut pips {
        fill.set_if_neq(BackgroundColor(rating_color(&data, pip)));
    }
    let color = badge_color(data.active_track().mode);
    for mut background in &mut badges {
        background.0 = color;
    }
}

fn paint_menu_buttons(
    mut buttons: Query<
        (
            &Interaction,
            &MenuButton,
            &mut BackgroundColor,
            &mut UiTransform,
        ),
        Changed<Interaction>,
    >,
) {
    for (interaction, button, mut background, mut ui) in &mut buttons {
        ui.scale = Vec2::splat(match interaction {
            Interaction::Pressed => 0.96,
            Interaction::Hovered => 1.035,
            Interaction::None => 1.,
        });
        background.0 = menu_button_color(*interaction, button.primary);
    }
}

// ---------------------------------------------------------------------------
// Pause overlay
// ---------------------------------------------------------------------------

fn spawn_pause_overlay(
    mut commands: Commands,
    data: Res<GameData>,
    city: Res<crate::mechanics::city_trial::CityTrialMatch>,
) {
    let free_run = data.active_track().mode.is_free_run();
    let can_change = super::garage::unlocked(AppState::Paused, data.active_track().mode, &city);
    commands
        .spawn((
            PauseRoot,
            full_screen_root(Color::srgba(0.01, 0.02, 0.06, 0.55)),
        ))
        .with_children(|root| {
            root.spawn((
                Node {
                    width: Val::Px(460.0),
                    max_width: Val::Percent(94.0),
                    padding: UiRect::all(Val::Px(22.0)),
                    flex_direction: FlexDirection::Column,
                    align_items: AlignItems::Stretch,
                    row_gap: Val::Px(10.0),
                    border: UiRect::all(Val::Px(2.0)),
                    border_radius: BorderRadius::px(30., 12., 30., 12.),
                    ..default()
                },
                BackgroundColor(FROSTED_CARD),
                BoxShadow::new(NAVY_INK, px(0), px(5), px(0), px(0)),
                BorderColor::all(GOLD_SOFT),
            ))
            .with_children(|card| {
                card.spawn((
                    text("PAUSED", 38.0, GOLD),
                    Node {
                        align_self: AlignSelf::Center,
                        margin: UiRect::bottom(Val::Px(4.0)),
                        ..default()
                    },
                ));
                spawn_button(card, "RESUME  (Esc)", MenuAction::Resume, true, Val::Auto);
                if can_change {
                    super::garage::entry_button(card, percent(100), px(43));
                }
                spawn_button(
                    card,
                    pause_restart_label(free_run),
                    MenuAction::Restart,
                    false,
                    Val::Auto,
                );
                spawn_button(
                    card,
                    "MAIN MENU  (M)",
                    MenuAction::MainMenu,
                    false,
                    Val::Auto,
                );
                // Active pause-only shortcut legend (no inactive in-play bindings)
                card.spawn((
                    Node {
                        margin: UiRect::top(Val::Px(6.0)),
                        padding: UiRect::axes(Val::Px(10.0), Val::Px(8.0)),
                        flex_direction: FlexDirection::Column,
                        align_items: AlignItems::Center,
                        row_gap: Val::Px(4.0),
                        border: UiRect::all(Val::Px(1.0)),
                        ..default()
                    },
                    BackgroundColor(NAVY_CARD),
                    BorderColor::all(Color::srgba(0.95, 0.78, 0.28, 0.30)),
                ))
                .with_children(|box_node| {
                    box_node.spawn(text("PAUSE KEYS", 10.5, GOLD_SOFT));
                    box_node.spawn((
                        text(
                            pause_keys_hint(free_run),
                            11.0,
                            if free_run { FREE_RUN_TEXT } else { TEXT_MAIN },
                        ),
                        TextLayout::justify(Justify::Center),
                    ));
                    box_node.spawn((
                        text(PAUSE_PLAY_CONTROLS_NOTE, 10.5, TEXT_DIM),
                        TextLayout::justify(Justify::Center),
                    ));
                });
            });
        });
}

/// Pause overlay quick swap (Free Run only): next machine + banner + chime.
pub(super) fn pause_next_machine(
    data: &mut GameData,
    free_run: Option<&mut FreeRunState>,
    audio: Option<&mut AudioCueQueue>,
) {
    if !data.active_track().mode.is_free_run() {
        return;
    }
    match free_run {
        Some(state) => {
            swap_to_next_machine(data, state);
        }
        None => {
            data.cycle_machine();
        }
    }
    if let Some(q) = audio {
        q.push(AudioCue::MachineSwap);
    }
}

/// Shared handler for pause/results navigation.
pub(super) fn apply_session_action(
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
    mut data: ResMut<GameData>,
    mut free_run: Option<ResMut<FreeRunState>>,
    mut audio: Option<ResMut<AudioCueQueue>>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    for (interaction, button) in &buttons {
        if *interaction != Interaction::Pressed {
            continue;
        }
        if button.action == MenuAction::NextMachine {
            pause_next_machine(&mut data, free_run.as_deref_mut(), audio.as_deref_mut());
        } else {
            apply_session_action(button.action, &data, &mut reset, &mut next_state);
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn pause_keyboard(
    keys: Res<ButtonInput<KeyCode>>,
    mut data: ResMut<GameData>,
    mut free_run: Option<ResMut<FreeRunState>>,
    mut audio: Option<ResMut<AudioCueQueue>>,
    mut reset: ResMut<PendingSessionReset>,
    mut next_state: ResMut<NextState<AppState>>,
) {
    if keys.just_pressed(KeyCode::Tab) {
        pause_next_machine(&mut data, free_run.as_deref_mut(), audio.as_deref_mut());
    }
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
            name: ascii_ui(&format!("{}  ({})", entry.name, entry.machine_name)),
            detail: ascii_ui(&entry.metric_label),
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
                    border_radius: BorderRadius::px(30., 12., 30., 12.),
                    ..default()
                },
                BackgroundColor(FROSTED_CARD),
                BoxShadow::new(NAVY_INK, px(0), px(5), px(0), px(0)),
                BorderColor::all(GOLD_SOFT),
            ))
            .with_children(|card| {
                card.spawn((
                    text(ascii_ui(&summary.headline), 38.0, GOLD),
                    Node {
                        align_self: AlignSelf::Center,
                        ..default()
                    },
                ));
                card.spawn((
                    text(results_subtitle(&summary), 14.0, TEXT_DIM),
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
                    text(RESULTS_HINT, 11.0, TEXT_DIM),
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
    use super::super::ui_text::is_printable_ascii;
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
        assert_eq!(mode_badge(TrackMode::FreeRun), "FREE RUN");
        assert_eq!(start_label(TrackMode::FreeRun), "ENTER FREE RUN");
        assert_eq!(badge_color(TrackMode::FreeRun), FREE_RUN_BADGE);
        assert_ne!(
            badge_color(TrackMode::FreeRun),
            badge_color(TrackMode::CityTrial)
        );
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
        // Free Run skips the 3-2-1 race countdown.
        let (reset, state) = session_start_for(TrackMode::FreeRun);
        assert!(reset.requested && !reset.start_countdown);
        assert_eq!(state, AppState::Playing);
    }

    /// GameData with a Free Run track guaranteed (cloned from the Mega Island
    /// City Trial track when `tracks.json` has none yet).
    fn data_with_free_run() -> GameData {
        let mut data = GameData::load_embedded();
        if free_run_track_index(&data).is_none() {
            let mut track = data
                .tracks
                .iter()
                .find(|t| t.mode == TrackMode::CityTrial)
                .unwrap()
                .clone();
            track.id = "sunport_free_run".into();
            track.mode = TrackMode::FreeRun;
            data.tracks.push(track);
        }
        data
    }

    #[test]
    fn free_run_island_shortcut_switches_track_and_starts_playing() {
        let mut data = data_with_free_run();
        data.active_track_index = 0;
        let mut reset = PendingSessionReset::default();
        let mut next = NextState::<AppState>::default();
        apply_main_menu_action(MenuAction::FreeRunIsland, &mut data, &mut reset, &mut next);
        assert!(data.active_track().mode.is_free_run());
        assert!(reset.requested && !reset.start_countdown);
        assert!(matches!(next, NextState::Pending(AppState::Playing)));
        assert_eq!(
            card_text_value(&data, CardText::StartLabel),
            "ENTER FREE RUN"
        );
        assert_eq!(card_text_value(&data, CardText::TrackBadge), "FREE RUN");

        // Without a Free Run track the shortcut is a harmless no-op.
        let mut plain = GameData::load_embedded();
        plain.tracks.retain(|t| !t.mode.is_free_run());
        plain.active_track_index = 1;
        let mut reset = PendingSessionReset::default();
        let mut next = NextState::<AppState>::default();
        apply_main_menu_action(MenuAction::FreeRunIsland, &mut plain, &mut reset, &mut next);
        assert_eq!(plain.active_track_index, 1);
        assert!(!reset.requested);
        assert!(matches!(next, NextState::Unchanged));
    }

    #[test]
    fn pause_next_machine_only_swaps_in_free_run() {
        let mut data = data_with_free_run();
        data.active_track_index = 0;
        pause_next_machine(&mut data, None, None);
        assert_eq!(data.active_machine_index, 0);
        data.active_track_index = free_run_track_index(&data).unwrap();
        let mut state = FreeRunState::default();
        let mut audio = AudioCueQueue::default();
        pause_next_machine(&mut data, Some(&mut state), Some(&mut audio));
        assert_eq!(data.active_machine_index, 1);
        assert_eq!(state.machines_tested_count(), 1);
        assert!(state.biome_banner_title.starts_with("MACHINE: "));
    }

    #[test]
    fn track_descriptions_are_truncated_to_fit_the_card() {
        let mut data = data_with_free_run();
        for i in 0..data.tracks.len() {
            data.active_track_index = i;
            let desc = card_text_value(&data, CardText::TrackDescription);
            assert!(
                desc.chars().count() <= TRACK_DESCRIPTION_MAX_CHARS,
                "{}: {} chars",
                data.tracks[i].id,
                desc.chars().count()
            );
            if data.tracks[i].description.chars().count() > TRACK_DESCRIPTION_MAX_CHARS {
                assert!(desc.ends_with("..."), "{desc}");
            }
        }
    }

    /// Every rendered menu string (static labels, helpers and every
    /// data-driven card value) is printable ASCII, so nothing renders as tofu.
    #[test]
    fn every_menu_ui_string_is_printable_ascii() {
        let mut labels: Vec<String> = [
            MENU_SUBTITLE,
            MENU_FOOTER_LEGEND,
            RESULTS_HINT,
            PAUSE_KEYS_HINT,
            PAUSE_FREE_RUN_KEYS_HINT,
            PAUSE_PLAY_CONTROLS_NOTE,
            pause_restart_label(false),
            pause_restart_label(true),
            "PAUSE KEYS",
            "STARSTRIDE",
            "FREE RUN ISLAND",
            "NEXT MACHINE  [TAB]",
            "RESUME  (Esc)",
            "MAIN MENU  (M)",
            "< PREV",
            "NEXT >",
            "PLAY AGAIN",
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        assert_eq!(
            MENU_SUBTITLE,
            "Arcade Hover-Racer  |  Air Ride, City Trial & Free Run"
        );
        assert_eq!(
            MENU_FOOTER_LEGEND,
            "ENTER Start  |  F Free Run  |  Arrows Select  |  [ / ] Machine"
        );
        assert!(!MENU_FOOTER_LEGEND.contains('\n'));
        assert!(MENU_FOOTER_LEGEND.chars().count() <= 64);
        for mode in [TrackMode::AirRide, TrackMode::CityTrial, TrackMode::FreeRun] {
            labels.push(mode_badge(mode).into());
            labels.push(start_label(mode).into());
        }
        for r in 0..=6 {
            labels.push(format_stat_bar(r).into());
        }
        labels.push(format_race_time(83.456));
        labels.push(format_race_time(f32::NAN));
        labels.push(ordinal(23));
        let mut data = data_with_free_run();
        for t in 0..data.tracks.len() {
            data.active_track_index = t;
            for c in 0..data.characters.len() {
                data.active_character_index = c;
                for m in 0..data.machines.len() {
                    data.active_machine_index = m;
                    for which in [
                        CardText::TrackName,
                        CardText::TrackBadge,
                        CardText::TrackDescription,
                        CardText::RiderName,
                        CardText::RiderTitle,
                        CardText::RiderAbility,
                        CardText::MachineName,
                        CardText::MachineArchetype,
                        CardText::StartLabel,
                    ] {
                        labels.push(card_text_value(&data, which));
                    }
                }
            }
        }
        // Non-ASCII summary input is sanitized too.
        use super::super::app_state::PodiumEntry;
        let summary = MatchSummary {
            headline: "1ST \u{2605} PLACE".into(),
            mode_label: "AIR RIDE".into(),
            track_name: "Sky \u{2014} Meadow".into(),
            player_rank: 1,
            total_racers: 4,
            podium: vec![PodiumEntry {
                rank: 1,
                name: "Caf\u{00E9}".into(),
                machine_name: "Comet \u{00D7}2".into(),
                metric_label: "1:23.456 \u{2713}".into(),
                is_player: true,
            }],
            ..default()
        };
        labels.push(results_subtitle(&summary));
        labels.push(ascii_ui(&summary.headline));
        let (podium, stats) = results_view(&summary);
        for row in podium {
            labels.extend([row.place, row.name, row.detail]);
        }
        for (label, value) in stats {
            labels.extend([label.to_string(), value]);
        }
        for label in &labels {
            assert!(is_printable_ascii(label), "non-ASCII UI text: {label:?}");
            assert!(label.is_ascii(), "{label:?}");
        }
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
    fn pause_hints_match_active_pause_bindings_only() {
        let free_run = pause_keys_hint(true);
        let standard = pause_keys_hint(false);

        for line in [
            free_run,
            standard,
            PAUSE_PLAY_CONTROLS_NOTE,
            pause_restart_label(true),
            pause_restart_label(false),
        ] {
            assert!(is_printable_ascii(line), "non-ASCII pause text: {line:?}");
            assert!(line.is_ascii(), "{line:?}");
            let lower = line.to_ascii_lowercase();
            assert!(
                !lower.contains("respawn"),
                "Pause screen must not label R as Respawn: {line:?}"
            );
            assert!(
                !line.contains("1-9"),
                "Pause screen must not advertise inactive 1-9 warp keys: {line:?}"
            );
        }

        assert_eq!(
            free_run,
            "ESC Resume  |  R Restart Session  |  TAB Next Machine  |  M Main Menu"
        );
        assert_eq!(standard, "ESC Resume  |  R Restart  |  M Main Menu");
        assert!(!standard.contains("TAB"));
        assert_eq!(pause_restart_label(true), "RESTART SESSION  (R)");
        assert_eq!(pause_restart_label(false), "RESTART  (R)");
        assert_eq!(
            PAUSE_PLAY_CONTROLS_NOTE,
            "Press H during play for driving controls"
        );
    }

    #[test]
    fn selection_text_matches_embedded_data() {
        let mut data = GameData::load_embedded();
        assert_eq!((data.characters.len(), data.machines.len()), (7, 8));
        assert!(data.tracks.len() >= 5);
        for i in 0..data.tracks.len() {
            data.active_track_index = i;
            let badge = card_text_value(&data, CardText::TrackBadge);
            assert_eq!(badge, mode_badge(data.tracks[i].mode));
            assert!(!card_text_value(&data, CardText::TrackName).is_empty());
        }
        for i in 0..data.machines.len() {
            data.active_machine_index = i;
            let stats = &data.active_machine().stats_rating;
            for (stat, value) in [stats.speed, stats.boost, stats.handling, stats.glide]
                .into_iter()
                .enumerate()
            {
                let count = (1..=MAX_STAT_RATING)
                    .filter(|&point| {
                        rating_color(&data, &StatPip { stat, point })
                            != Color::srgb(0.20, 0.27, 0.43)
                    })
                    .count();
                assert_eq!(count, value.min(MAX_STAT_RATING) as usize);
            }
        }
    }
}
