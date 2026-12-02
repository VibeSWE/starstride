use bevy::prelude::*;

use crate::config::{GameData, TrackMode};
use crate::game::racer::PlayerRacer;
use crate::items::{CollectedPatches, effective_machine_spec};
use crate::mechanics::{
    city_trial::CityTrialMatch,
    combat::QuickSpinState,
    flight::FlightState,
    hud_telemetry::{GAUGE_SEGMENTS, build_speedometer_view},
    racing::RaceProgress,
    rails::RailGrindState,
};
use crate::physics::HoverKinematics;
use crate::world_interact::{
    cannons::{CannonFlightState, CannonPhase},
    minimap::NavigationRadar,
    sky_rings::SkyComboState,
};

pub struct HudPlugin;

impl Plugin for HudPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, setup_hud).add_systems(
            Update,
            (update_top_telemetry, update_bottom_left_speedometer),
        );
    }
}

#[derive(Component)]
struct TelemetryText;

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
            Node {
                position_type: PositionType::Absolute,
                top: Val::Px(14.0),
                left: Val::Px(14.0),
                padding: UiRect::axes(Val::Px(12.0), Val::Px(9.0)),
                flex_direction: FlexDirection::Column,
                row_gap: Val::Px(5.0),
                ..default()
            },
            BackgroundColor(Color::srgba(0.05, 0.08, 0.16, 0.78)),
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
                Text::new("A/D Steer | SPACE Charge/Boost | W/S Pitch/Glide | E Spin | Q Ability | SHIFT Sig | G Garage | TAB Machine | C Rider | M Map | R Reset"),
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

#[allow(clippy::type_complexity)]
fn update_top_telemetry(
    game_data: Res<GameData>,
    city_trial: Res<CityTrialMatch>,
    radar: Res<NavigationRadar>,
    racer_query: Query<
        (
            &HoverKinematics,
            &CollectedPatches,
            &RaceProgress,
            &SkyComboState,
        ),
        With<PlayerRacer>,
    >,
    mut text_query: Query<&mut Text, With<TelemetryText>>,
) {
    let Ok((kin, patches, race, sky_combo)) = racer_query.single() else {
        return;
    };
    let machine = game_data.active_machine();
    let track = game_data.active_track();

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
        TrackMode::AirRide => format!(
            "AIR RIDE  |  Lap {}/{}  |  {:>4.1}s",
            race.current_lap,
            race.total_laps.max(1),
            race.elapsed_secs
        ),
    };

    let nav_line = if track.mode == TrackMode::CityTrial {
        let compass = radar.compass_reading(kin.position, kin.yaw);
        let garage_str = compass
            .nearest_garage
            .as_ref()
            .map_or_else(|| "—".to_string(), |(n, d)| format!("{n} ({d:.0}m)"));
        let cannon_str = compass
            .nearest_cannon
            .as_ref()
            .map_or_else(|| "—".to_string(), |(n, d)| format!("{n} ({d:.0}m)"));
        let combo_str = if sky_combo.chain_count > 0 {
            format!("  |  SKY COMBO x{}", sky_combo.chain_count)
        } else {
            String::new()
        };
        format!(
            "\nCompass {} ({:>3.0}°)  |  Garage: {}  |  Cannon: {}{}",
            compass.cardinal, compass.heading_deg, garage_str, cannon_str, combo_str
        )
    } else {
        String::new()
    };

    if let Ok(mut text) = text_query.single_mut() {
        **text = format!(
            "{}  —  {}\n{} on {} ({})  |  Patches {}  |  Ability {}  |  Sig {}{}",
            track.name,
            mode_status,
            game_data.active_character().name,
            machine.name,
            machine.archetype,
            patches.count,
            patches
                .ability
                .as_deref()
                .and_then(|id| game_data.ability_by_id(id))
                .map_or("—", |ability| ability.name.as_str()),
            game_data.active_character().signature_ability,
            nav_line
        );
    }
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn update_bottom_left_speedometer(
    time: Res<Time>,
    game_data: Res<GameData>,
    racer_query: Query<
        (
            &HoverKinematics,
            &CollectedPatches,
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
    mut seg_q: Query<(&SpeedSegment, &mut BackgroundColor), Without<ChargeBarFill>>,
    mut charge_q: Query<
        (&mut Node, &mut BackgroundColor),
        (With<ChargeBarFill>, Without<GlideBarFill>),
    >,
    mut glide_bar_q: Query<
        (&mut Node, &mut BackgroundColor),
        (With<GlideBarFill>, Without<ChargeBarFill>),
    >,
) {
    let Ok((kin, patches, rail_state, spin_state, cannon, flight)) = racer_query.single() else {
        return;
    };
    let spec = effective_machine_spec(
        game_data.active_machine(),
        game_data.active_character(),
        patches,
    );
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

    if let Ok((mut text, mut color)) = digits_q.single_mut() {
        **text = view.speed_display.clone();
        let [r, g, b] = view.zone_color_rgb;
        color.0 = Color::srgb(r, g, b);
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
    if let Ok(mut badge) = badge_q.single_mut() {
        **badge = state_label.to_string();
    }
    if let Ok(mut alt) = alt_q.single_mut() {
        **alt = format!("ALT {:>3.0}m", view.altitude_m);
    }

    for (seg, mut bg) in &mut seg_q {
        if let Some(vis) = view.segments.get(seg.0) {
            if vis.lit {
                let [r, g, b] = vis.color_rgb;
                bg.0 = Color::srgb(r, g, b);
            } else {
                bg.0 = Color::srgba(1.0, 1.0, 1.0, 0.12);
            }
        }
    }

    if let Ok((mut node, mut color)) = charge_q.single_mut() {
        node.width = Val::Percent((view.charge_fraction * 100.0).clamp(0.0, 100.0));
        color.0 = if view.charge_full {
            Color::srgb(1.0, 0.30, 0.16)
        } else {
            Color::srgb(1.0, 0.82, 0.20)
        };
    }

    let [gr, gg, gb] = view.glide_color_rgb;
    if let Ok((mut node, mut color)) = glide_bar_q.single_mut() {
        node.width = Val::Percent((view.glide_fraction * 100.0).clamp(0.0, 100.0));
        color.0 = if view.stall_blink_on {
            Color::srgb(1.0, 0.96, 0.82)
        } else {
            Color::srgb(gr, gg, gb)
        };
    }
    if let Ok((mut text, mut color)) = glide_text_q.single_mut() {
        **text = view.glide_label.to_string();
        color.0 = if view.stall_blink_on {
            Color::srgb(1.0, 0.96, 0.82)
        } else {
            Color::srgb(gr, gg, gb)
        };
    }
}
