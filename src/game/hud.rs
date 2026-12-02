use bevy::prelude::*;

use crate::config::{GameData, TrackMode};
use crate::game::racer::PlayerRacer;
use crate::items::CollectedPatches;
use crate::mechanics::{
    city_trial::CityTrialMatch, combat::QuickSpinState, racing::RaceProgress, rails::RailGrindState,
};
use crate::physics::HoverKinematics;

pub struct HudPlugin;

impl Plugin for HudPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, setup_hud)
            .add_systems(Update, update_hud);
    }
}

#[derive(Component)]
struct TelemetryText;

#[derive(Component)]
struct ChargeBarFill;

fn setup_hud(mut commands: Commands) {
    commands
        .spawn((
            Node {
                position_type: PositionType::Absolute,
                top: Val::Px(16.0),
                left: Val::Px(16.0),
                padding: UiRect::all(Val::Px(12.0)),
                flex_direction: FlexDirection::Column,
                row_gap: Val::Px(8.0),
                ..default()
            },
            BackgroundColor(Color::srgba(0.06, 0.09, 0.18, 0.80)),
        ))
        .with_children(|panel| {
            panel.spawn((
                TelemetryText,
                Text::new("Starstride"),
                TextFont {
                    font_size: FontSize::Px(15.0),
                    ..default()
                },
                TextColor(Color::srgb(0.95, 0.97, 1.0)),
            ));

            panel
                .spawn((
                    Node {
                        width: Val::Px(240.0),
                        height: Val::Px(14.0),
                        ..default()
                    },
                    BackgroundColor(Color::srgba(1.0, 1.0, 1.0, 0.16)),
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

            panel.spawn((
                Text::new("A/D Steer | SPACE Charge/Boost | W/S Glide | E Spin | Q Ability | SHIFT Signature | TAB Machine | C Rider | M Map | R Reset"),
                TextFont {
                    font_size: FontSize::Px(11.5),
                    ..default()
                },
                TextColor(Color::srgba(0.82, 0.88, 0.98, 0.88)),
            ));
        });
}

#[allow(clippy::type_complexity)]
fn update_hud(
    game_data: Res<GameData>,
    city_trial: Res<CityTrialMatch>,
    racer_query: Query<
        (
            &HoverKinematics,
            &CollectedPatches,
            &RailGrindState,
            &QuickSpinState,
            &RaceProgress,
        ),
        With<PlayerRacer>,
    >,
    mut text_query: Query<&mut Text, With<TelemetryText>>,
    mut bar_query: Query<(&mut Node, &mut BackgroundColor), With<ChargeBarFill>>,
) {
    let Ok((kin, patches, rail_state, spin_state, race)) = racer_query.single() else {
        return;
    };

    let machine = game_data.active_machine();
    let track = game_data.active_track();
    let state_label = if rail_state.is_grinding() {
        "GRINDING!"
    } else if spin_state.is_spinning() {
        "QUICK SPIN!"
    } else if !kin.grounded {
        "GLIDING"
    } else if kin.boost_flash > 0.25 {
        "BOOST!"
    } else if kin.charge > 0.05 {
        "CHARGING"
    } else {
        "CRUISING"
    };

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

    if let Ok(mut text) = text_query.single_mut() {
        **text = format!(
            "{}  —  {}\n{} on {} ({})  |  {:>4.1} m/s  |  {}\nPatches {}  |  Ability {}  |  Signature {}",
            track.name,
            mode_status,
            game_data.active_character().name,
            machine.name,
            machine.archetype,
            kin.forward_speed,
            state_label,
            patches.count,
            patches
                .ability
                .as_deref()
                .and_then(|id| game_data.ability_by_id(id))
                .map_or("—", |ability| ability.name.as_str()),
            game_data.active_character().signature_ability
        );
    }

    if let Ok((mut node, mut color)) = bar_query.single_mut() {
        node.width = Val::Percent((kin.charge * 100.0).clamp(0.0, 100.0));
        color.0 = if kin.charge >= 0.95 {
            Color::srgb(1.0, 0.35, 0.2)
        } else {
            Color::srgb(1.0, 0.82, 0.2)
        };
    }
}
