use bevy::prelude::*;

use super::{
    app_state::AppState,
    free_run::{FreeRunState, biome_label},
    racer::PlayerRacer,
    schedule::StarstrideSet,
    ui_style::{panel_finish, shadow},
    ui_text::ascii_ui,
    wasm_perf::ActiveEffectiveSpec,
};
use crate::config::{GameData, TrackMode};
use crate::items::CollectedPatches;
use crate::mechanics::{
    city_trial::CityTrialMatch,
    combat::QuickSpinState,
    flight::FlightState,
    hud_telemetry::{GAUGE_SEGMENTS, SpeedZone, build_speedometer_view},
    perf_cache::HudUpdateThrottle,
    racing::RaceProgress,
    rails::RailGrindState,
};
use crate::physics::HoverKinematics;
use crate::world_interact::{
    cannons::{CannonFlightState, CannonPhase},
    mega_terrain::MegaBiome,
};

/// Top-left compact chip backdrop (dark translucent navy, crisp on bright sky and snow).
pub const TELEMETRY_PANEL_BG: Color = Color::srgba(0.035, 0.065, 0.17, 0.89);
/// Subtle gold border for Air Ride and City Trial chips.
pub const TELEMETRY_BORDER_GOLD: Color = Color::srgba(0.95, 0.78, 0.28, 0.55);
/// Subtle teal border for Free Run chips.
pub const TELEMETRY_BORDER_TEAL: Color = Color::srgba(0.30, 0.92, 0.70, 0.60);
/// Maximum width of the compact top-left HUD chip (never reaches center banners).
pub const TOP_CHIP_MAX_WIDTH_PX: f32 = 340.0;
/// Hard ceiling for any single line in the compact top-left HUD.
pub const HUD_MAX_LINE_CHARS: usize = 64;
/// High-contrast backdrop for the bottom-right controls hint pill.
pub const HELP_PILL_BG: Color = Color::srgba(0.03, 0.06, 0.14, 0.82);
/// Crisp 1px gold border for the bottom-right controls hint pill.
pub const HELP_PILL_BORDER: Color = Color::srgba(0.95, 0.78, 0.28, 0.38);
/// High-contrast text color for the bottom-right controls hint pill.
pub const HELP_PILL_TEXT_COLOR: Color = Color::srgba(0.94, 0.96, 1.0, 0.92);
/// Minimal bottom-right controls toggle pill (24 chars, printable ASCII).
pub const HUD_HELP_PILL_TEXT: &str = "H Controls  |  ESC Pause";

/// Core gameplay controls shown inside the toggleable `H` Controls Card.
const CORE_CONTROLS: [(&str, &str); 7] = [
    ("A / D", "Steer"),
    ("SPACE", "Charge / Boost & Level"),
    ("W / S", "Glide Pitch"),
    ("E", "Quick Spin"),
    ("SHIFT", "Signature Move"),
    ("V / F3", "Mute / Perf"),
    ("ESC", "Pause"),
];

/// Extra controls shown in the `H` Controls Card during Free Run.
const FREE_RUN_CONTROLS: [(&str, &str); 3] = [
    ("TAB", "Swap Machine"),
    ("1 - 9", "Biome Warp"),
    ("R", "Respawn"),
];

/// Extra control shown in the `H` Controls Card during City Trial.
const CITY_TRIAL_CONTROLS: [(&str, &str); 1] = [("F9", "Jump to Stadium")];

/// Compact 1-or-2-line content for the top-left arcade HUD chip.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompactHudLines {
    pub primary: String,
    pub secondary: Option<String>,
}

impl CompactHudLines {
    /// Number of visible lines (`1` or `2`).
    pub fn line_count(&self) -> usize {
        if self.secondary.is_some() { 2 } else { 1 }
    }
}

/// Formats an Air Ride lap timer as `M:SS.t` (e.g. `0:24.1`).
pub fn format_lap_clock(secs: f32) -> String {
    if !secs.is_finite() || secs < 0.0 {
        return "0:00.0".to_string();
    }
    let total_tenths = (f64::from(secs) * 10.0).floor() as u64;
    let minutes = total_tenths / 600;
    let seconds = (total_tenths / 10) % 60;
    let tenths = total_tenths % 10;
    format!("{minutes}:{seconds:02}.{tenths}")
}

/// Builds the ultra-clean 1-or-2-line top-left HUD chip for the active mode.
/// All output is guaranteed printable ASCII and concise.
#[allow(clippy::too_many_arguments)]
pub fn format_compact_hud(
    mode: TrackMode,
    current_lap: u32,
    total_laps: u32,
    elapsed_secs: f32,
    city_clock: &str,
    zone_label: &str,
    active_event_title: Option<&str>,
    machine_name: &str,
    patches: u32,
) -> CompactHudLines {
    match mode {
        TrackMode::AirRide => CompactHudLines {
            primary: ascii_ui(&format!(
                "LAP {}/{}   {}",
                current_lap,
                total_laps.max(1),
                format_lap_clock(elapsed_secs)
            )),
            secondary: None,
        },
        TrackMode::CityTrial => {
            let zone = zone_label.trim().to_uppercase();
            let primary = ascii_ui(&format!("{city_clock}   {zone}"));
            let event_part = active_event_title
                .map(|t| t.trim().trim_end_matches('!').to_uppercase())
                .filter(|t| !t.is_empty())
                .map(|t| format!("EVENT: {t}"));
            let patch_part = (patches > 0).then(|| format!("PATCHES {patches}"));
            let secondary = match (event_part, patch_part) {
                (Some(ev), Some(p)) => Some(ascii_ui(&format!("{ev}  |  {p}"))),
                (Some(ev), None) => Some(ascii_ui(&ev)),
                (None, Some(p)) => Some(ascii_ui(&p)),
                (None, None) => None,
            };
            CompactHudLines { primary, secondary }
        }
        TrackMode::FreeRun => {
            let primary = ascii_ui(&zone_label.trim().to_uppercase());
            let machine = machine_name.trim().to_uppercase();
            let secondary = if patches > 0 {
                format!("{machine}  |  PATCHES {patches}")
            } else {
                machine
            };
            CompactHudLines {
                primary,
                secondary: Some(ascii_ui(&secondary)),
            }
        }
    }
}

/// Returns the `(key, action)` rows displayed in the toggleable `H` Controls Card.
pub fn controls_help_entries(mode: TrackMode) -> Vec<(&'static str, &'static str)> {
    let mut rows = CORE_CONTROLS.to_vec();
    match mode {
        TrackMode::FreeRun => rows.extend_from_slice(&FREE_RUN_CONTROLS),
        TrackMode::CityTrial => rows.extend_from_slice(&CITY_TRIAL_CONTROLS),
        TrackMode::AirRide => {}
    }
    rows
}

/// Visibility state of the toggleable `H` Controls Help Overlay (starts hidden).
#[derive(Resource, Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct ControlsHelpState {
    pub visible: bool,
}

impl ControlsHelpState {
    /// Flips the Controls Help Overlay between hidden and visible.
    pub fn toggle(&mut self) {
        self.visible = !self.visible;
    }

    /// Forces the Controls Help Overlay closed.
    pub fn hide(&mut self) {
        self.visible = false;
    }
}

pub struct HudPlugin;

impl Plugin for HudPlugin {
    fn build(&self, app: &mut App) {
        if app.world().contains_resource::<super::mobile::TouchInput>() {
            return;
        }
        app.init_resource::<ControlsHelpState>()
            .add_systems(Startup, setup_hud)
            .add_systems(
                Update,
                (
                    sync_hud_visibility,
                    update_top_telemetry,
                    update_controls_help_overlay,
                    update_bottom_left_speedometer,
                )
                    .chain()
                    .in_set(StarstrideSet::Ui),
            );
    }
}

#[derive(Component)]
struct GameplayHudRoot;

fn sync_hud_visibility(
    state: Res<State<AppState>>,
    mut roots: Query<&mut Visibility, With<GameplayHudRoot>>,
) {
    let show = matches!(
        state.get(),
        AppState::Countdown | AppState::Playing | AppState::Paused
    );
    let desired = if show {
        Visibility::Inherited
    } else {
        Visibility::Hidden
    };
    for mut vis in &mut roots {
        vis.set_if_neq(desired);
    }
}

#[derive(Component)]
struct TelemetryPanel;

#[derive(Component)]
struct TelemetryPrimaryText;

#[derive(Component)]
struct TelemetrySubText;

#[derive(Component)]
struct ControlsHelpCard;

#[derive(Component)]
struct ControlsFreeRunSection;

#[derive(Component)]
struct ControlsCityTrialSection;

#[derive(Component)]
struct SpeedDigitsText;

#[derive(Component)]
struct SpeedZoneBadgeText;

#[derive(Component)]
struct SpeedSegment(usize);

#[derive(Component)]
struct ChargeBarFill;

#[derive(Component)]
struct GlideBarFill;

#[derive(Component)]
struct GlideStatusText;

#[derive(Component)]
struct AltitudeReadoutText;

fn spawn_control_row(parent: &mut ChildSpawnerCommands, key: &str, action: &str, accent: Color) {
    parent
        .spawn(Node {
            flex_direction: FlexDirection::Row,
            align_items: AlignItems::Center,
            column_gap: Val::Px(10.0),
            ..default()
        })
        .with_children(|row| {
            row.spawn((
                Node {
                    width: Val::Px(60.0),
                    ..default()
                },
                Text::new(key),
                TextFont {
                    font_size: FontSize::Px(12.0),
                    ..default()
                },
                TextColor(accent),
            ));
            row.spawn((
                Text::new(action),
                TextFont {
                    font_size: FontSize::Px(12.0),
                    ..default()
                },
                TextColor(Color::srgb(0.92, 0.95, 1.0)),
            ));
        });
}

fn setup_hud(mut commands: Commands, server: Res<AssetServer>) {
    // Top-left: ultra-clean 1-or-2-line arcade HUD chip
    commands
        .spawn((
            GameplayHudRoot,
            TelemetryPanel,
            Visibility::Hidden,
            Node {
                position_type: PositionType::Absolute,
                top: Val::Px(14.0),
                left: Val::Px(14.0),
                max_width: Val::Px(TOP_CHIP_MAX_WIDTH_PX),
                padding: UiRect::axes(px(17), px(8)),
                flex_direction: FlexDirection::Column,
                row_gap: Val::Px(2.0),
                border: UiRect::all(px(2)),
                border_radius: BorderRadius::px(20., 9., 20., 9.),
                ..default()
            },
            panel_finish(),
            BackgroundColor(TELEMETRY_PANEL_BG),
            BorderColor::all(TELEMETRY_BORDER_GOLD),
        ))
        .with_children(|panel| {
            panel.spawn((
                TelemetryPrimaryText,
                TextLayout::no_wrap(),
                Text::new("LAP 1/3   0:00.0"),
                shadow(1., 2.),
                TextFont {
                    font_size: FontSize::Px(20.0),
                    ..default()
                },
                TextColor(Color::srgb(0.96, 0.98, 1.0)),
            ));
            panel.spawn((
                TelemetrySubText,
                Node {
                    display: Display::None,
                    ..default()
                },
                Text::new(""),
                TextFont {
                    font_size: FontSize::Px(12.0),
                    ..default()
                },
                TextColor(Color::srgba(0.76, 0.85, 0.96, 0.82)),
            ));
        });

    // Bottom-right: crisp high-contrast controls toggle pill
    commands
        .spawn((
            GameplayHudRoot,
            Visibility::Hidden,
            Node {
                position_type: PositionType::Absolute,
                bottom: Val::Px(12.0),
                right: Val::Px(14.0),
                padding: UiRect::axes(px(13), px(6)),
                border_radius: BorderRadius::MAX,
                border: UiRect::all(Val::Px(1.0)),
                ..default()
            },
            BackgroundColor(HELP_PILL_BG),
            BorderColor::all(HELP_PILL_BORDER),
        ))
        .with_children(|pill| {
            pill.spawn((
                Text::new(HUD_HELP_PILL_TEXT),
                TextFont {
                    font_size: FontSize::Px(12.0),
                    ..default()
                },
                TextColor(HELP_PILL_TEXT_COLOR),
            ));
        });

    // Bottom-right: toggleable Controls Help Card (hidden by default, toggled with H)
    let gold_key = Color::srgb(0.98, 0.80, 0.26);
    let teal_key = Color::srgb(0.48, 0.96, 0.78);
    commands
        .spawn((
            ControlsHelpCard,
            Visibility::Hidden,
            Node {
                position_type: PositionType::Absolute,
                right: Val::Px(14.0),
                bottom: px(52),
                width: px(264),
                border_radius: BorderRadius::px(18., 8., 18., 8.),
                padding: UiRect::axes(Val::Px(12.0), Val::Px(10.0)),
                flex_direction: FlexDirection::Column,
                row_gap: Val::Px(4.0),
                border: UiRect::all(Val::Px(1.0)),
                ..default()
            },
            panel_finish(),
            BackgroundColor(Color::srgba(0.04, 0.07, 0.16, 0.90)),
            BorderColor::all(Color::srgba(0.95, 0.78, 0.28, 0.65)),
        ))
        .with_children(|card| {
            card.spawn((
                Text::new("CONTROLS  [H Hide]"),
                TextFont {
                    font_size: FontSize::Px(11.0),
                    ..default()
                },
                TextColor(Color::srgba(0.95, 0.82, 0.42, 0.90)),
                Node {
                    margin: UiRect::bottom(Val::Px(3.0)),
                    ..default()
                },
            ));
            for (key, action) in CORE_CONTROLS {
                spawn_control_row(card, key, action, gold_key);
            }
            card.spawn((
                ControlsFreeRunSection,
                Node {
                    display: Display::None,
                    flex_direction: FlexDirection::Column,
                    row_gap: Val::Px(4.0),
                    margin: UiRect::top(Val::Px(5.0)),
                    padding: UiRect::top(Val::Px(5.0)),
                    border: UiRect::top(Val::Px(1.0)),
                    ..default()
                },
                BorderColor::all(Color::srgba(0.30, 0.92, 0.70, 0.35)),
            ))
            .with_children(|section| {
                section.spawn((
                    Text::new("FREE RUN"),
                    TextFont {
                        font_size: FontSize::Px(10.5),
                        ..default()
                    },
                    TextColor(teal_key),
                ));
                for (key, action) in FREE_RUN_CONTROLS {
                    spawn_control_row(section, key, action, teal_key);
                }
            });
            card.spawn((
                ControlsCityTrialSection,
                Node {
                    display: Display::None,
                    flex_direction: FlexDirection::Column,
                    row_gap: Val::Px(4.0),
                    margin: UiRect::top(Val::Px(5.0)),
                    padding: UiRect::top(Val::Px(5.0)),
                    border: UiRect::top(Val::Px(1.0)),
                    ..default()
                },
                BorderColor::all(Color::srgba(0.95, 0.78, 0.28, 0.35)),
            ))
            .with_children(|section| {
                for (key, action) in CITY_TRIAL_CONTROLS {
                    spawn_control_row(section, key, action, gold_key);
                }
            });
        });

    // Keep speed, charge and glide in the same peripheral glance.
    commands
        .spawn((
            GameplayHudRoot,
            Visibility::Hidden,
            Node {
                position_type: PositionType::Absolute,
                bottom: px(18),
                left: px(16),
                width: px(278),
                padding: UiRect {
                    left: px(15),
                    right: px(15),
                    top: px(6),
                    bottom: px(12),
                },
                flex_direction: FlexDirection::Column,
                row_gap: px(7),
                border: UiRect::all(px(2)),
                border_radius: BorderRadius::px(24., 10., 24., 10.),
                ..default()
            },
            panel_finish(),
            BackgroundColor(TELEMETRY_PANEL_BG),
            BorderColor::all(Color::srgba(0.42, 0.86, 1.0, 0.82)),
        ))
        .with_children(|cluster| {
            cluster
                .spawn(Node {
                    width: percent(100),
                    height: px(55),
                    align_items: AlignItems::Center,
                    column_gap: px(7),
                    ..default()
                })
                .with_children(|row| {
                    row.spawn((
                        SpeedDigitsText,
                        Text::new("0"),
                        TextFont {
                            font_size: FontSize::Px(47.),
                            ..default()
                        },
                        TextColor(Color::WHITE),
                        shadow(2., 3.),
                    ));
                    row.spawn((
                        Text::new("km/h"),
                        Node {
                            margin: UiRect::top(px(16)),
                            ..default()
                        },
                        TextFont {
                            font_size: FontSize::Px(13.),
                            ..default()
                        },
                        TextColor(Color::srgb(0.82, 0.94, 1.)),
                    ));
                    row.spawn(Node {
                        flex_grow: 1.,
                        flex_direction: FlexDirection::Column,
                        align_items: AlignItems::FlexEnd,
                        ..default()
                    })
                    .with_children(|meta| {
                        meta.spawn((
                            SpeedZoneBadgeText,
                            Text::new("READY"),
                            TextFont {
                                font_size: FontSize::Px(13.),
                                ..default()
                            },
                            TextColor(Color::srgb(1., 0.85, 0.27)),
                        ));
                        meta.spawn((
                            AltitudeReadoutText,
                            Text::new("ALT 0m"),
                            TextFont {
                                font_size: FontSize::Px(12.),
                                ..default()
                            },
                            TextColor(Color::srgb(0.76, 0.88, 1.)),
                        ));
                    });
                });

            // 18-segment glowing speed bar (cyan -> emerald/gold -> blazing orange/red)
            cluster
                .spawn(Node {
                    width: Val::Percent(100.0),
                    height: Val::Px(11.0),
                    flex_direction: FlexDirection::Row,
                    column_gap: Val::Px(3.0),
                    ..default()
                })
                .with_children(|seg_row| {
                    for i in 0..GAUGE_SEGMENTS {
                        seg_row.spawn((
                            SpeedSegment(i),
                            Node {
                                border_radius: BorderRadius::px(5., 1., 5., 1.),
                                flex_grow: 1.0,
                                height: Val::Percent(100.0),
                                ..default()
                            },
                            BackgroundColor(Color::srgba(1.0, 1.0, 1.0, 0.12)),
                        ));
                    }
                });

            // Boost Charge bar
            cluster
                .spawn(Node {
                    flex_direction: FlexDirection::Row,
                    align_items: AlignItems::Center,
                    column_gap: Val::Px(8.0),
                    ..default()
                })
                .with_children(|charge_row| {
                    charge_row.spawn((
                        Text::new("CHARGE"),
                        TextFont {
                            font_size: FontSize::Px(12.0),
                            ..default()
                        },
                        TextColor(Color::srgb(1.0, 0.84, 0.25)),
                    ));
                    charge_row
                        .spawn((
                            Node {
                                flex_grow: 1.0,
                                height: Val::Px(10.0),
                                border_radius: BorderRadius::MAX,
                                ..default()
                            },
                            BackgroundColor(Color::srgba(1.0, 1.0, 1.0, 0.14)),
                        ))
                        .with_children(|track| {
                            track.spawn((
                                ChargeBarFill,
                                Node {
                                    border_radius: BorderRadius::MAX,
                                    width: Val::Percent(0.0),
                                    height: Val::Percent(100.0),
                                    ..default()
                                },
                                BackgroundColor(Color::srgb(1.0, 0.82, 0.2)),
                            ));
                        });
                });

            // Finite Flight / Glide Endurance meter with Wing Icon + LOW LIFT! / STALL! alert
            cluster
                .spawn(Node {
                    flex_direction: FlexDirection::Row,
                    align_items: AlignItems::Center,
                    column_gap: Val::Px(8.0),
                    ..default()
                })
                .with_children(|glide_row| {
                    glide_row.spawn((
                        Node {
                            width: Val::Px(20.0),
                            height: Val::Px(20.0),
                            ..default()
                        },
                        ImageNode::new(server.load("ui/wing_icon.png")),
                    ));
                    glide_row
                        .spawn((
                            Node {
                                flex_grow: 1.0,
                                height: Val::Px(10.0),
                                border_radius: BorderRadius::MAX,
                                ..default()
                            },
                            BackgroundColor(Color::srgba(1.0, 1.0, 1.0, 0.14)),
                        ))
                        .with_children(|track| {
                            track.spawn((
                                GlideBarFill,
                                Node {
                                    border_radius: BorderRadius::MAX,
                                    width: Val::Percent(100.0),
                                    height: Val::Percent(100.0),
                                    ..default()
                                },
                                BackgroundColor(Color::srgb(0.12, 0.94, 0.82)),
                            ));
                        });
                    glide_row.spawn((
                        GlideStatusText,
                        Text::new("GROUND"),
                        TextFont {
                            font_size: FontSize::Px(12.0),
                            ..default()
                        },
                        TextColor(Color::srgb(0.65, 0.78, 0.90)),
                    ));
                });
        });
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn update_top_telemetry(
    time: Res<Time>,
    state: Res<State<AppState>>,
    game_data: Res<GameData>,
    city_trial: Res<CityTrialMatch>,
    free_run: Option<Res<FreeRunState>>,
    mut throttle: ResMut<HudUpdateThrottle>,
    racer_query: Query<(&CollectedPatches, &RaceProgress), With<PlayerRacer>>,
    mut panel_query: Query<&mut BorderColor, With<TelemetryPanel>>,
    mut primary_query: Query<
        (&mut Text, &mut TextFont),
        (With<TelemetryPrimaryText>, Without<TelemetrySubText>),
    >,
    mut sub_query: Query<
        (&mut Text, &mut Node),
        (With<TelemetrySubText>, Without<TelemetryPrimaryText>),
    >,
    mut last_mode: Local<Option<TrackMode>>,
    mut last_lines: Local<Option<CompactHudLines>>,
) {
    if matches!(state.get(), AppState::MainMenu | AppState::Results) {
        return;
    }
    let track = game_data.active_track();
    let mode_changed = *last_mode != Some(track.mode);
    if mode_changed {
        *last_mode = Some(track.mode);
        if let Ok(mut border) = panel_query.single_mut() {
            let color = if track.mode.is_free_run() {
                TELEMETRY_BORDER_TEAL
            } else {
                TELEMETRY_BORDER_GOLD
            };
            border.set_if_neq(BorderColor::all(color));
        }
    }
    if !throttle.should_refresh_top_hud(time.delta_secs(), mode_changed) {
        return;
    }
    let Ok((patches, race)) = racer_query.single() else {
        return;
    };
    let machine = game_data.active_machine();

    let zone_label = match track.mode {
        TrackMode::FreeRun => {
            let biome = free_run
                .as_deref()
                .map_or(MegaBiome::City, |f| f.current_biome);
            biome_label(biome)
        }
        TrackMode::CityTrial => city_trial.current_biome_label.clone(),
        TrackMode::AirRide => String::new(),
    };
    let city_clock = city_trial.formatted_clock();
    let active_event_title = city_trial.active_event.as_ref().map(|ev| ev.kind.title());

    let lines = format_compact_hud(
        track.mode,
        race.current_lap,
        race.total_laps,
        race.elapsed_secs,
        &city_clock,
        &zone_label,
        active_event_title,
        &machine.name,
        patches.count,
    );
    if last_lines.as_ref() == Some(&lines) {
        return;
    }

    if let Ok((mut primary, mut font)) = primary_query.single_mut() {
        // Let the longest biome and event names share a line with the clock.
        // The labels are ASCII, so the byte count is also the glyph count.
        let size = match lines.primary.len() {
            0..=21 => 20.,
            22..=25 => 17.,
            26..=30 => 15.,
            _ => 13.,
        };
        if font.font_size != FontSize::Px(size) {
            font.font_size = FontSize::Px(size);
        }
        primary.set_if_neq(Text::new(lines.primary.as_str()));
    }
    if let Ok((mut sub, mut node)) = sub_query.single_mut() {
        match &lines.secondary {
            Some(text) => {
                if node.display != Display::Flex {
                    node.display = Display::Flex;
                }
                sub.set_if_neq(Text::new(text.as_str()));
            }
            None => {
                if node.display != Display::None {
                    node.display = Display::None;
                }
                sub.set_if_neq(Text::new(""));
            }
        }
    }
    *last_lines = Some(lines);
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn update_controls_help_overlay(
    state: Res<State<AppState>>,
    keys: Option<Res<ButtonInput<KeyCode>>>,
    game_data: Res<GameData>,
    mut help: ResMut<ControlsHelpState>,
    mut card_query: Query<&mut Visibility, With<ControlsHelpCard>>,
    mut free_run_section_q: Query<
        &mut Node,
        (
            With<ControlsFreeRunSection>,
            Without<ControlsCityTrialSection>,
        ),
    >,
    mut city_trial_section_q: Query<
        &mut Node,
        (
            With<ControlsCityTrialSection>,
            Without<ControlsFreeRunSection>,
        ),
    >,
    mut last_mode: Local<Option<TrackMode>>,
) {
    let app_state = *state.get();
    if matches!(app_state, AppState::MainMenu | AppState::Results) {
        help.hide();
    } else if app_state == AppState::Playing
        && keys
            .as_deref()
            .is_some_and(|k| k.just_pressed(KeyCode::KeyH))
    {
        help.toggle();
    }

    let desired = if app_state == AppState::Playing && help.visible {
        Visibility::Inherited
    } else {
        Visibility::Hidden
    };
    if let Ok(mut vis) = card_query.single_mut() {
        vis.set_if_neq(desired);
    }

    let mode = game_data.active_track().mode;
    if *last_mode != Some(mode) {
        *last_mode = Some(mode);
        let free_run_display = if mode.is_free_run() {
            Display::Flex
        } else {
            Display::None
        };
        if let Ok(mut node) = free_run_section_q.single_mut() {
            node.display = free_run_display;
        }
        let city_trial_display = if mode == TrackMode::CityTrial {
            Display::Flex
        } else {
            Display::None
        };
        if let Ok(mut node) = city_trial_section_q.single_mut() {
            node.display = city_trial_display;
        }
    }
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn update_bottom_left_speedometer(
    time: Res<Time>,
    state: Res<State<AppState>>,
    active_spec: Res<ActiveEffectiveSpec>,
    mut throttle: ResMut<HudUpdateThrottle>,
    racer_query: Query<
        (
            &HoverKinematics,
            &RailGrindState,
            &QuickSpinState,
            &CannonFlightState,
            &FlightState,
        ),
        With<PlayerRacer>,
    >,
    mut digits_q: Query<(&mut Text, &mut TextColor), With<SpeedDigitsText>>,
    mut badge_q: Query<
        &mut Text,
        (
            With<SpeedZoneBadgeText>,
            Without<SpeedDigitsText>,
            Without<GlideStatusText>,
            Without<AltitudeReadoutText>,
        ),
    >,
    mut alt_q: Query<
        &mut Text,
        (
            With<AltitudeReadoutText>,
            Without<SpeedDigitsText>,
            Without<SpeedZoneBadgeText>,
            Without<GlideStatusText>,
        ),
    >,
    mut glide_text_q: Query<
        (&mut Text, &mut TextColor),
        (
            With<GlideStatusText>,
            Without<SpeedDigitsText>,
            Without<SpeedZoneBadgeText>,
            Without<AltitudeReadoutText>,
        ),
    >,
    mut seg_q: Query<
        (&SpeedSegment, &mut BackgroundColor),
        (Without<ChargeBarFill>, Without<GlideBarFill>),
    >,
    mut charge_q: Query<
        (&mut Node, &mut BackgroundColor),
        (
            With<ChargeBarFill>,
            Without<GlideBarFill>,
            Without<SpeedSegment>,
        ),
    >,
    mut glide_bar_q: Query<
        (&mut Node, &mut BackgroundColor),
        (
            With<GlideBarFill>,
            Without<ChargeBarFill>,
            Without<SpeedSegment>,
        ),
    >,
    mut last_badge: Local<&'static str>,
) {
    if matches!(state.get(), AppState::MainMenu | AppState::Results) {
        return;
    }
    let Ok((kin, rail_state, spin_state, cannon, flight)) = racer_query.single() else {
        return;
    };
    let spec = active_spec.spec();
    let view = build_speedometer_view(
        kin.forward_speed,
        spec.cruise_speed,
        spec.max_speed,
        kin.charge,
        flight.glide_energy,
        kin.grounded,
        kin.position.y,
        time.elapsed_secs(),
    );

    let kmh_int = view.speed_kmh.round().max(0.0) as u32;
    let zone_id = match view.zone {
        SpeedZone::Idle => 0,
        SpeedZone::Cruise => 1,
        SpeedZone::Boost => 2,
        SpeedZone::Overdrive => 3,
    };
    let digits_dirty = throttle.speed_digits_changed(kmh_int);
    let zone_dirty = throttle.zone_changed(zone_id);
    if (digits_dirty || zone_dirty)
        && let Ok((mut text, mut color)) = digits_q.single_mut()
    {
        if digits_dirty {
            **text = view.speed_display.clone();
        }
        if zone_dirty {
            let [r, g, b] = view.zone_color_rgb;
            color.0 = Color::srgb(r, g, b);
        }
    }

    let state_label = match cannon.phase {
        CannonPhase::Charging { .. } => "CANNON CHARGE!",
        CannonPhase::InFlight { .. } => "STAR CANNON!",
        CannonPhase::Idle => {
            if rail_state.is_grinding() {
                "GRINDING!"
            } else if spin_state.is_spinning() {
                "QUICK SPIN!"
            } else if !kin.grounded {
                view.glide_label
            } else if kin.boost_flash > 0.25 {
                "BOOST!"
            } else if view.charge_full {
                "RELEASE!"
            } else if kin.charge > 0.05 {
                "CHARGING"
            } else if view.zone == SpeedZone::Idle {
                "READY"
            } else {
                "CRUISING"
            }
        }
    };
    if *last_badge != state_label {
        *last_badge = state_label;
        if let Ok(mut badge) = badge_q.single_mut() {
            **badge = state_label.to_string();
        }
    }
    let alt_int = view.altitude_m.round() as i32;
    if throttle.altitude_changed(alt_int)
        && let Ok(mut alt) = alt_q.single_mut()
    {
        **alt = format!("ALT {alt_int:>3}m");
    }

    let lit_count = view.segments.iter().filter(|s| s.lit).count();
    if throttle.lit_segments_changed(lit_count) {
        for (seg, mut bg) in &mut seg_q {
            if let Some(vis) = view.segments.get(seg.0) {
                let desired = if vis.lit {
                    let [r, g, b] = vis.color_rgb;
                    Color::srgb(r, g, b)
                } else {
                    Color::srgba(1.0, 1.0, 1.0, 0.12)
                };
                bg.set_if_neq(BackgroundColor(desired));
            }
        }
    }

    if let Ok((mut node, mut color)) = charge_q.single_mut() {
        let pct = (view.charge_fraction * 100.0).clamp(0.0, 100.0).round();
        let target_w = Val::Percent(pct);
        if node.width != target_w {
            node.width = target_w;
        }
        let target_c = if view.charge_full {
            Color::srgb(0.33, 1.0, 0.90)
        } else {
            Color::srgb(1.0, 0.82, 0.20)
        };
        color.set_if_neq(BackgroundColor(target_c));
    }

    let [gr, gg, gb] = view.glide_color_rgb;
    let glide_label_dirty = throttle.glide_label_changed(view.glide_label);
    let blink_dirty = throttle.blink_changed(view.stall_blink_on);
    let glide_col = if view.stall_blink_on {
        Color::srgb(1.0, 0.96, 0.82)
    } else {
        Color::srgb(gr, gg, gb)
    };
    if let Ok((mut node, mut color)) = glide_bar_q.single_mut() {
        let pct = (view.glide_fraction * 100.0).clamp(0.0, 100.0).round();
        let target_w = Val::Percent(pct);
        if node.width != target_w {
            node.width = target_w;
        }
        color.set_if_neq(BackgroundColor(glide_col));
    }
    if (glide_label_dirty || blink_dirty)
        && let Ok((mut text, mut color)) = glide_text_q.single_mut()
    {
        if glide_label_dirty {
            **text = view.glide_label.to_string();
        }
        color.set_if_neq(TextColor(glide_col));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::ui_text::is_printable_ascii;

    #[test]
    fn lap_clock_formats_cleanly() {
        assert_eq!(format_lap_clock(0.0), "0:00.0");
        assert_eq!(format_lap_clock(24.14), "0:24.1");
        assert_eq!(format_lap_clock(83.99), "1:23.9");
        assert_eq!(format_lap_clock(-5.0), "0:00.0");
        assert_eq!(format_lap_clock(f32::NAN), "0:00.0");
    }

    #[test]
    fn compact_hud_formats_each_mode_cleanly() {
        // Air Ride: single clean line
        let air = format_compact_hud(
            TrackMode::AirRide,
            1,
            3,
            24.15,
            "05:00",
            "",
            None,
            "Comet Star",
            0,
        );
        assert_eq!(air.primary, "LAP 1/3   0:24.1");
        assert_eq!(air.secondary, None);
        assert_eq!(air.line_count(), 1);

        // City Trial: single line when no patches or event
        let ct_plain = format_compact_hud(
            TrackMode::CityTrial,
            1,
            1,
            0.0,
            "04:32",
            "City Downtown",
            None,
            "Comet Star",
            0,
        );
        assert_eq!(ct_plain.primary, "04:32   CITY DOWNTOWN");
        assert_eq!(ct_plain.secondary, None);
        assert_eq!(ct_plain.line_count(), 1);

        // City Trial: 2nd line appears only for patches or events
        let ct_patches = format_compact_hud(
            TrackMode::CityTrial,
            1,
            1,
            0.0,
            "04:32",
            "City Downtown",
            None,
            "Comet Star",
            4,
        );
        assert_eq!(ct_patches.secondary.as_deref(), Some("PATCHES 4"));

        let ct_event = format_compact_hud(
            TrackMode::CityTrial,
            1,
            1,
            0.0,
            "02:15",
            "City Downtown",
            Some("Meteor Shower!"),
            "Comet Star",
            0,
        );
        assert_eq!(ct_event.secondary.as_deref(), Some("EVENT: METEOR SHOWER"));

        // Free Run: biome + machine name (and patches only if > 0)
        let fr_plain = format_compact_hud(
            TrackMode::FreeRun,
            1,
            1,
            0.0,
            "05:00",
            "City Downtown",
            None,
            "Comet Star",
            0,
        );
        assert_eq!(fr_plain.primary, "CITY DOWNTOWN");
        assert_eq!(fr_plain.secondary.as_deref(), Some("COMET STAR"));
        assert!(!fr_plain.primary.contains("FREE RUN"));

        let fr_patches = format_compact_hud(
            TrackMode::FreeRun,
            1,
            1,
            0.0,
            "05:00",
            "City Downtown",
            None,
            "Comet Star",
            3,
        );
        assert_eq!(
            fr_patches.secondary.as_deref(),
            Some("COMET STAR  |  PATCHES 3")
        );
    }

    #[test]
    fn compact_top_hud_stays_short_and_printable_ascii() {
        let data = GameData::load_embedded();
        let events = [
            None,
            Some("Meteor Shower!"),
            Some("Sky Garden Jackpot!"),
            Some("Volcano Eruption!"),
        ];
        for mode in [TrackMode::AirRide, TrackMode::CityTrial, TrackMode::FreeRun] {
            for biome in MegaBiome::ALL {
                let zone = biome_label(biome);
                for machine in &data.machines {
                    for ev in events {
                        for patches in [0, 3, 25] {
                            let hud = format_compact_hud(
                                mode,
                                2,
                                3,
                                124.7,
                                "04:32",
                                &zone,
                                ev,
                                &machine.name,
                                patches,
                            );
                            assert!(hud.line_count() <= 2);
                            assert!(
                                hud.primary.chars().count() <= HUD_MAX_LINE_CHARS,
                                "primary too long: {:?}",
                                hud.primary
                            );
                            assert!(is_printable_ascii(&hud.primary), "{:?}", hud.primary);
                            assert!(hud.primary.is_ascii());
                            if let Some(sec) = &hud.secondary {
                                assert!(
                                    sec.chars().count() <= HUD_MAX_LINE_CHARS,
                                    "secondary too long: {sec:?}"
                                );
                                assert!(is_printable_ascii(sec), "{sec:?}");
                                assert!(sec.is_ascii());
                            }
                        }
                    }
                }
            }
        }
        // Non-ASCII inputs are sanitized to printable ASCII.
        let dirty = format_compact_hud(
            TrackMode::FreeRun,
            1,
            1,
            0.0,
            "05:00",
            "Sky \u{2014} Meadow",
            None,
            "Comet \u{2605}",
            1,
        );
        assert!(is_printable_ascii(&dirty.primary));
        assert!(is_printable_ascii(dirty.secondary.as_deref().unwrap()));
    }

    #[test]
    fn controls_help_starts_hidden_and_toggles_cleanly() {
        let mut help = ControlsHelpState::default();
        assert!(!help.visible, "controls help must start hidden by default");
        help.toggle();
        assert!(help.visible);
        help.toggle();
        assert!(!help.visible);
        help.toggle();
        help.hide();
        assert!(!help.visible);
    }

    #[test]
    fn controls_help_entries_are_ascii_and_mode_aware() {
        assert_eq!(HUD_HELP_PILL_TEXT, "H Controls  |  ESC Pause");
        assert_eq!(HUD_HELP_PILL_TEXT.len(), 24);
        assert!(is_printable_ascii(HUD_HELP_PILL_TEXT));

        for mode in [TrackMode::AirRide, TrackMode::CityTrial, TrackMode::FreeRun] {
            let entries = controls_help_entries(mode);
            assert!(!entries.is_empty());
            for (k, v) in &entries {
                assert!(is_printable_ascii(k), "key {k:?}");
                assert!(is_printable_ascii(v), "action {v:?}");
                assert!(k.is_ascii() && v.is_ascii());
            }
        }

        let fr = controls_help_entries(TrackMode::FreeRun);
        assert!(fr.iter().any(|(k, _)| *k == "TAB"));
        assert!(fr.iter().any(|(k, _)| *k == "1 - 9"));
        assert!(fr.iter().any(|(k, _)| *k == "R"));
        assert!(!fr.iter().any(|(k, _)| *k == "F9"));

        let ct = controls_help_entries(TrackMode::CityTrial);
        assert!(ct.iter().any(|(k, _)| *k == "F9"));
        assert!(!ct.iter().any(|(k, _)| *k == "TAB"));
    }

    #[test]
    fn help_pill_has_strong_contrast() {
        assert_eq!(HELP_PILL_BG, Color::srgba(0.03, 0.06, 0.14, 0.82));
        assert_eq!(HELP_PILL_BORDER, Color::srgba(0.95, 0.78, 0.28, 0.38));
        assert_eq!(HELP_PILL_TEXT_COLOR, Color::srgba(0.94, 0.96, 1.0, 0.92));
    }
}
