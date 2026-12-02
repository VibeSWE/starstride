use bevy::prelude::*;

use super::{
    app_state::AppState,
    free_run::{FreeRunState, free_run_hud_status},
    racer::PlayerRacer,
    schedule::StarstrideSet,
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
    minimap::{CompassReading, NavigationRadar},
    sky_rings::SkyComboState,
};

/// Top-left controls hint for circuits and City Trial.
pub const HUD_CONTROLS_HINT: &str = "A/D Steer | SPACE Charge/Boost & Level | W/S Glide | E Spin | SHIFT Sig | ESC Pause | F3 Perf | F9 Stadium | V Mute";
/// Top-left controls hint for Free Run (no Stadium; swap/warp/respawn keys).
pub const HUD_FREE_RUN_CONTROLS_HINT: &str = "A/D Steer | SPACE Charge/Boost & Level | W/S Glide | E Spin | SHIFT Sig | TAB Swap | 1-9 Warp | R Respawn | ESC Pause";
/// Top-left telemetry card backdrop (dark, translucent: readable on bright
/// sky and snow).
pub const TELEMETRY_PANEL_BG: Color = Color::srgba(0.03, 0.06, 0.14, 0.72);
/// Placeholder for an empty slot (ASCII; the default font has no em dash).
pub const EMPTY_SLOT: &str = "-";

/// Controls hint for a track mode.
pub fn controls_hint(mode: TrackMode) -> &'static str {
    if mode.is_free_run() {
        HUD_FREE_RUN_CONTROLS_HINT
    } else {
        HUD_CONTROLS_HINT
    }
}

/// Second HUD line on open-world tracks: compass, nearest garage & cannon,
/// and the live sky-ring combo.
pub fn format_nav_line(compass: &CompassReading, sky_combo: u32) -> String {
    let slot = |v: &Option<(String, f32)>| {
        v.as_ref()
            .map_or_else(|| EMPTY_SLOT.to_string(), |(n, d)| format!("{n} ({d:.0}m)"))
    };
    let combo = if sky_combo > 0 {
        format!("  |  SKY COMBO x{sky_combo}")
    } else {
        String::new()
    };
    ascii_ui(&format!(
        "Compass {} ({:>3.0} deg)  |  Garage: {}  |  Cannon: {}{}",
        compass.cardinal,
        compass.heading_deg,
        slot(&compass.nearest_garage),
        slot(&compass.nearest_cannon),
        combo
    ))
}

/// Full top-left telemetry text (always printable ASCII).
#[allow(clippy::too_many_arguments)]
pub fn format_top_telemetry(
    track_name: &str,
    mode_status: &str,
    rider: &str,
    machine: &str,
    archetype: &str,
    patches: u32,
    ability: Option<&str>,
    signature: &str,
    nav_line: Option<&str>,
) -> String {
    let mut s = format!(
        "{track_name}  -  {mode_status}\n{rider} on {machine} ({archetype})  |  Patches {patches}  |  Ability {}  |  Sig {signature}",
        ability.unwrap_or(EMPTY_SLOT)
    );
    if let Some(nav) = nav_line {
        s.push('\n');
        s.push_str(nav);
    }
    ascii_ui(&s)
}

pub struct HudPlugin;

impl Plugin for HudPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, setup_hud).add_systems(
            Update,
            (
                sync_hud_visibility,
                update_top_telemetry,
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
struct TelemetryText;

#[derive(Component)]
struct ControlsHintText;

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

fn setup_hud(mut commands: Commands, server: Res<AssetServer>) {
    // Top-left: compact mode, zone, compass & controls banner
    commands
        .spawn((
            GameplayHudRoot,
            Visibility::Hidden,
            Node {
                position_type: PositionType::Absolute,
                top: Val::Px(14.0),
                left: Val::Px(14.0),
                // Never reach the top-right badges / Fullscreen button.
                max_width: Val::Percent(64.0),
                padding: UiRect::axes(Val::Px(12.0), Val::Px(8.0)),
                flex_direction: FlexDirection::Column,
                row_gap: Val::Px(5.0),
                ..default()
            },
            BackgroundColor(TELEMETRY_PANEL_BG),
        ))
        .with_children(|panel| {
            panel.spawn((
                TelemetryText,
                Text::new("Starstride"),
                TextFont {
                    font_size: FontSize::Px(14.0),
                    ..default()
                },
                TextColor(Color::srgb(0.95, 0.97, 1.0)),
            ));
            panel.spawn((
                ControlsHintText,
                Text::new(HUD_CONTROLS_HINT),
                TextFont {
                    font_size: FontSize::Px(11.0),
                    ..default()
                },
                TextColor(Color::srgba(0.80, 0.87, 0.98, 0.85)),
            ));
        });

    // Bottom-left: Kirby Air Ride-inspired Speedometer, Boost Charge & Finite Glide Endurance Cluster
    commands
        .spawn((
            GameplayHudRoot,
            Visibility::Hidden,
            Node {
                position_type: PositionType::Absolute,
                bottom: Val::Px(18.0),
                left: Val::Px(18.0),
                width: Val::Px(286.0),
                padding: UiRect::all(Val::Px(12.0)),
                flex_direction: FlexDirection::Column,
                row_gap: Val::Px(8.0),
                border: UiRect::all(Val::Px(2.0)),
                ..default()
            },
            BackgroundColor(Color::srgba(0.04, 0.07, 0.16, 0.88)),
            BorderColor::all(Color::srgba(0.95, 0.78, 0.28, 0.85)),
        ))
        .with_children(|cluster| {
            // Top row: Circular speedometer dial emblem + huge km/h digital readout + status/altitude
            cluster
                .spawn(Node {
                    flex_direction: FlexDirection::Row,
                    align_items: AlignItems::Center,
                    column_gap: Val::Px(10.0),
                    ..default()
                })
                .with_children(|row| {
                    // Dial emblem frame
                    row.spawn((
                        Node {
                            width: Val::Px(56.0),
                            height: Val::Px(56.0),
                            ..default()
                        },
                        ImageNode::new(server.load("ui/speedometer_dial.png")),
                    ));

                    // Big Kirby-style digital speed readout
                    row.spawn(Node {
                        flex_direction: FlexDirection::Column,
                        flex_grow: 1.0,
                        ..default()
                    })
                    .with_children(|speed_col| {
                        speed_col
                            .spawn(Node {
                                flex_direction: FlexDirection::Row,
                                align_items: AlignItems::Baseline,
                                column_gap: Val::Px(5.0),
                                ..default()
                            })
                            .with_children(|digits_row| {
                                digits_row.spawn((
                                    SpeedDigitsText,
                                    Text::new("0"),
                                    TextFont {
                                        font_size: FontSize::Px(38.0),
                                        ..default()
                                    },
                                    TextColor(Color::srgb(0.22, 0.87, 1.0)),
                                ));
                                digits_row.spawn((
                                    Text::new("km/h"),
                                    TextFont {
                                        font_size: FontSize::Px(14.0),
                                        ..default()
                                    },
                                    TextColor(Color::srgba(0.86, 0.91, 1.0, 0.88)),
                                ));
                            });

                        speed_col
                            .spawn(Node {
                                flex_direction: FlexDirection::Row,
                                justify_content: JustifyContent::SpaceBetween,
                                ..default()
                            })
                            .with_children(|sub| {
                                sub.spawn((
                                    SpeedZoneBadgeText,
                                    Text::new("CRUISING"),
                                    TextFont {
                                        font_size: FontSize::Px(11.5),
                                        ..default()
                                    },
                                    TextColor(Color::srgb(0.95, 0.88, 0.45)),
                                ));
                                sub.spawn((
                                    AltitudeReadoutText,
                                    Text::new("ALT 0m"),
                                    TextFont {
                                        font_size: FontSize::Px(11.5),
                                        ..default()
                                    },
                                    TextColor(Color::srgba(0.76, 0.88, 1.0, 0.90)),
                                ));
                            });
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
                        Text::new("BOOST"),
                        TextFont {
                            font_size: FontSize::Px(11.0),
                            ..default()
                        },
                        TextColor(Color::srgb(1.0, 0.84, 0.25)),
                    ));
                    charge_row
                        .spawn((
                            Node {
                                flex_grow: 1.0,
                                height: Val::Px(10.0),
                                ..default()
                            },
                            BackgroundColor(Color::srgba(1.0, 1.0, 1.0, 0.14)),
                        ))
                        .with_children(|track| {
                            track.spawn((
                                ChargeBarFill,
                                Node {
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
                                ..default()
                            },
                            BackgroundColor(Color::srgba(1.0, 1.0, 1.0, 0.14)),
                        ))
                        .with_children(|track| {
                            track.spawn((
                                GlideBarFill,
                                Node {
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
                            font_size: FontSize::Px(11.0),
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
    radar: Res<NavigationRadar>,
    mut throttle: ResMut<HudUpdateThrottle>,
    racer_query: Query<
        (
            &HoverKinematics,
            &CollectedPatches,
            &RaceProgress,
            &SkyComboState,
        ),
        With<PlayerRacer>,
    >,
    mut text_query: Query<&mut Text, (With<TelemetryText>, Without<ControlsHintText>)>,
    mut hint_query: Query<&mut Text, (With<ControlsHintText>, Without<TelemetryText>)>,
    mut last_hint_mode: Local<Option<TrackMode>>,
) {
    if matches!(state.get(), AppState::MainMenu | AppState::Results) {
        return;
    }
    let track = game_data.active_track();
    if *last_hint_mode != Some(track.mode) {
        *last_hint_mode = Some(track.mode);
        if let Ok(mut hint) = hint_query.single_mut() {
            **hint = controls_hint(track.mode).to_string();
        }
    }
    if !throttle.should_refresh_top_hud(time.delta_secs(), false) {
        return;
    }
    let Ok((kin, patches, race, sky_combo)) = racer_query.single() else {
        return;
    };
    let machine = game_data.active_machine();

    let mode_status = match track.mode {
        TrackMode::CityTrial => {
            let mut s = format!(
                "CITY TRIAL {}  |  Zone: {}",
                city_trial.formatted_clock(),
                city_trial.current_biome_label
            );
            if let Some(ev) = &city_trial.active_event {
                s.push_str(&format!("  |  EVENT: {}", ev.kind.title()));
            }
            s
        }
        TrackMode::FreeRun => {
            let (biome, discovered) = free_run.as_deref().map_or(
                (crate::world_interact::mega_terrain::MegaBiome::City, 0),
                |f| (f.current_biome, f.discovered_count()),
            );
            free_run_hud_status(biome, discovered)
        }
        TrackMode::AirRide => format!(
            "AIR RIDE  |  Lap {}/{}  |  {:>4.1}s",
            race.current_lap,
            race.total_laps.max(1),
            race.elapsed_secs
        ),
    };

    let nav_line = track.mode.is_open_world().then(|| {
        format_nav_line(
            &radar.compass_reading(kin.position, kin.yaw),
            sky_combo.chain_count,
        )
    });

    if let Ok(mut text) = text_query.single_mut() {
        **text = format_top_telemetry(
            &track.name,
            &mode_status,
            &game_data.active_character().name,
            &machine.name,
            &machine.archetype,
            patches.count,
            patches
                .ability
                .as_deref()
                .and_then(|id| game_data.ability_by_id(id))
                .map(|ability| ability.name.as_str()),
            &game_data.active_character().signature_ability,
            nav_line.as_deref(),
        );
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
            } else if kin.charge > 0.05 {
                "CHARGING"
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
            Color::srgb(1.0, 0.30, 0.16)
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
    use crate::world_interact::mega_terrain::MegaBiome;

    #[test]
    fn hud_text_helpers_are_printable_ascii() {
        let compass = CompassReading {
            heading_deg: 123.4,
            cardinal: "SE",
            nearest_garage: Some(("Showroom Garage".into(), 42.0)),
            nearest_cannon: None,
            altitude_m: 12.0,
        };
        let nav = format_nav_line(&compass, 3);
        assert_eq!(
            nav,
            "Compass SE (123 deg)  |  Garage: Showroom Garage (42m)  |  Cannon: -  |  SKY COMBO x3"
        );
        let data = GameData::load_embedded();
        let mut labels = vec![
            nav,
            HUD_CONTROLS_HINT.to_string(),
            HUD_FREE_RUN_CONTROLS_HINT.to_string(),
            controls_hint(TrackMode::FreeRun).to_string(),
            free_run_hud_status(MegaBiome::Cavern, 4),
        ];
        for track in &data.tracks {
            for machine in &data.machines {
                labels.push(format_top_telemetry(
                    &track.name,
                    "AIR RIDE  |  Lap 1/3  |   2.0s",
                    &data.characters[0].name,
                    &machine.name,
                    &machine.archetype,
                    2,
                    None,
                    &data.characters[0].signature_ability,
                    Some("Compass N (  0 deg)"),
                ));
            }
        }
        labels.push(format_top_telemetry(
            "Sky \u{2014} Meadow",
            "x",
            "Caf\u{00E9}",
            "Comet \u{2605}",
            "a",
            0,
            Some("Spin \u{00D7}2"),
            "sig",
            None,
        ));
        for label in labels {
            assert!(is_printable_ascii(&label), "{label:?}");
        }
        assert!(HUD_FREE_RUN_CONTROLS_HINT.contains("TAB Swap | 1-9 Warp"));
        assert!(!HUD_FREE_RUN_CONTROLS_HINT.contains("F9 Stadium"));
    }

    #[test]
    fn telemetry_lists_empty_ability_with_ascii_dash() {
        let s = format_top_telemetry("T", "M", "R", "Mc", "glider", 0, None, "s", None);
        assert!(s.contains("Ability -  |"), "{s}");
        assert!(s.starts_with("T  -  M\n"), "{s}");
    }
}
