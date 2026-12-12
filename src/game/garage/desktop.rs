//! Native and keyboard-browser controls. The touch build uses web/view.js instead.
#![allow(deprecated)]

use bevy::prelude::*;

use super::{
    Action, AppState, COLUMNS, CityTrialMatch, GameData, Gather, Nearby, Requests, Session,
    StarstrideSet,
};
use crate::game::{
    menu::humanize_id,
    ui_style::{self, PORTRAIT},
    ui_text::ascii_ui,
};

const INK: Color = Color::srgb(0.04, 0.09, 0.21);
const PANEL: Color = Color::srgba(0.035, 0.085, 0.208, 0.97);
const BLUE: Color = Color::srgb(0.12, 0.25, 0.46);
const CYAN: Color = Color::srgb(0.38, 0.93, 1.);
const GOLD: Color = Color::srgb(1., 0.81, 0.22);
const MINT: Color = Color::srgb(0.44, 1., 0.77);
const ROSE: Color = Color::srgb(1., 0.53, 0.7);
const EDGE: Color = Color::srgb(0.49, 0.81, 1.);
const RATINGS: [(&str, Color); 6] = [
    ("Speed", CYAN),
    ("Handling", MINT),
    ("Boost", GOLD),
    ("Glide", ROSE),
    ("Accel", Color::srgb(0.70, 0.61, 1.)),
    ("Charge", Color::srgb(1., 0.62, 0.34)),
];

pub(super) fn install(app: &mut App) {
    app.add_systems(
        PreUpdate,
        clicked.after(bevy::ui::UiSystems::Focus).in_set(Gather),
    )
    .add_systems(OnEnter(AppState::Playing), spawn_shortcut)
    .add_systems(OnEnter(AppState::Garage), spawn)
    .add_systems(
        Update,
        (
            shortcut.run_if(in_state(AppState::Playing)),
            (layout, refresh).run_if(in_state(AppState::Garage)),
        )
            .in_set(StarstrideSet::Ui),
    );
}

#[derive(Component)]
struct Control(Action);

fn button(action: Action, width: Val, height: Val) -> impl Bundle {
    let (fill, edge) = match action {
        Action::Open => (INK, MINT),
        Action::Back => (INK, EDGE),
        Action::Equip => (GOLD, Color::WHITE),
        Action::Pick(_) => (BLUE, EDGE),
    };
    (
        Control(action),
        bevy::ui::FocusPolicy::Block,
        Interaction::None,
        Node {
            width,
            height,
            border_radius: BorderRadius::px(15., 6., 15., 6.),
            border: UiRect::all(px(2)),
            flex_direction: FlexDirection::Column,
            align_items: AlignItems::Center,
            justify_content: JustifyContent::Center,
            ..default()
        },
        BackgroundColor(fill),
        BorderColor::all(edge),
        BoxShadow::new(INK, px(0), px(3), px(0), px(0)),
    )
}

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

pub(in crate::game) fn entry_button(parent: &mut ChildSpawnerCommands, width: Val, height: Val) {
    parent
        .spawn(button(Action::Open, width, height))
        .with_child(text("GARAGE  [G]", 15., MINT));
}

fn clicked(
    buttons: Query<(&Interaction, &Control, &mut UiTransform), Changed<Interaction>>,
    mut requests: ResMut<Requests>,
) {
    for (interaction, control, mut ui) in buttons {
        ui.scale = Vec2::splat(match interaction {
            Interaction::Pressed => {
                requests.0.push(control.0);
                0.96
            }
            Interaction::Hovered => 1.045,
            Interaction::None => 1.,
        });
    }
}

#[derive(Component)]
struct Shortcut;
#[derive(Component)]
struct Prompt;

fn spawn_shortcut(mut commands: Commands) {
    commands
        .spawn((
            DespawnOnExit(AppState::Playing),
            Shortcut,
            Node {
                position_type: PositionType::Absolute,
                right: px(14),
                bottom: px(54),
                ..default()
            },
        ))
        .with_children(|parent| {
            parent
                .spawn(button(Action::Open, Val::Auto, px(37)))
                .with_child((
                    Prompt,
                    Node {
                        margin: UiRect::horizontal(px(14)),
                        ..default()
                    },
                    text("", 14., MINT),
                ));
        });
}

fn shortcut(
    data: Res<GameData>,
    city: Res<CityTrialMatch>,
    nearby: Res<Nearby>,
    mut node: Single<&mut Node, With<Shortcut>>,
    mut prompt: Single<&mut Text, With<Prompt>>,
    mut last: Local<Option<Option<usize>>>,
) {
    let enabled = super::unlocked(AppState::Playing, data.active_track().mode, &city);
    let display = if enabled {
        Display::Flex
    } else {
        Display::None
    };
    if node.display != display {
        node.display = display;
    }
    let index = nearby.0.map(|s| s.index);
    if *last != Some(index) || prompt.is_added() {
        prompt.0 = index.map_or_else(
            || "GARAGE  [G]".into(),
            |i| format!("Trade for {}  [G]", data.machines[i].name),
        );
        *last = Some(index);
    }
}

#[derive(Component, Clone, Copy)]
enum Region {
    Rack,
    Description,
}

fn placement(region: Region, tall: bool) -> Node {
    let base = Node {
        position_type: PositionType::Absolute,
        flex_direction: FlexDirection::Column,
        align_items: AlignItems::Center,
        ..default()
    };
    match region {
        Region::Rack => Node {
            right: if tall { Val::Auto } else { percent(4) },
            bottom: if tall { percent(2.5) } else { Val::Auto },
            width: px(518),
            row_gap: px(14),
            padding: UiRect::all(px(18)),
            border: UiRect::all(px(2)),
            border_radius: BorderRadius::px(27., 12., 27., 12.),
            ..base
        },
        Region::Description => Node {
            width: if tall { percent(100) } else { percent(53) },
            left: px(0),
            bottom: if tall { percent(55) } else { percent(5) },
            row_gap: px(3),
            ..base
        },
    }
}

fn layout(
    window: Single<&Window, With<bevy::window::PrimaryWindow>>,
    mut regions: Query<(&Region, &mut Node)>,
) {
    for (region, mut node) in &mut regions {
        node.set_if_neq(placement(
            *region,
            window.width() < window.height() * PORTRAIT,
        ));
    }
}

#[derive(Component, Clone, Copy)]
enum Label {
    Category,
    Name,
    Tagline,
    Compare,
    Confirm,
    Delta(usize),
}

#[derive(Component)]
struct Pip(usize, u8);

fn spawn(
    mut commands: Commands,
    data: Res<GameData>,
    session: Res<Session>,
    server: Res<AssetServer>,
    pads: Query<&Gamepad>,
) {
    commands
        .spawn((
            DespawnOnExit(AppState::Garage),
            GlobalZIndex(60),
            Node {
                position_type: PositionType::Absolute,
                width: percent(100),
                height: percent(100),
                align_items: AlignItems::Center,
                justify_content: JustifyContent::Center,
                ..default()
            },
        ))
        .with_children(|root| {
            root.spawn(Node {
                position_type: PositionType::Absolute,
                left: px(24),
                top: px(22),
                align_items: AlignItems::Center,
                column_gap: px(18),
                ..default()
            })
            .with_children(|header| {
                header
                    .spawn(button(Action::Back, px(126), px(47)))
                    .with_child(text("<  Back  [Esc]", 15., Color::WHITE));
                header.spawn((text("GARAGE", 38., GOLD), ui_style::shadow(0., 3.)));
            });
            root.spawn((Region::Description, placement(Region::Description, false)))
                .with_children(|card| {
                    card.spawn((
                        Label::Category,
                        text("", 16., CYAN),
                        ui_style::shadow(1., 2.),
                    ));
                    card.spawn((
                        Label::Name,
                        text("", 38., Color::WHITE),
                        ui_style::shadow(1., 3.),
                    ));
                    card.spawn((
                        Label::Tagline,
                        text("", 15., Color::WHITE),
                        TextLayout::justify(Justify::Center),
                        Node {
                            max_width: px(465),
                            padding: UiRect::axes(px(20), px(7)),
                            border_radius: BorderRadius::all(px(16)),
                            ..default()
                        },
                        BackgroundColor(PANEL),
                    ));
                });
            root.spawn((
                Region::Rack,
                placement(Region::Rack, false),
                BackgroundColor(PANEL),
                BorderColor::all(EDGE),
                ui_style::panel_finish(),
            ))
            .with_children(|rack| {
                for (row, rides) in data.machines.chunks(COLUMNS).enumerate() {
                    rack.spawn(strip()).with_children(|slots| {
                        for (col, ride) in rides.iter().enumerate() {
                            let i = row * COLUMNS + col;
                            slots
                                .spawn(button(Action::Pick(i), px(110), px(98)))
                                .with_children(|slot| {
                                    slot.spawn((
                                        ImageNode::new(
                                            server.load(format!("ui/garage/{}.png", ride.id)),
                                        ),
                                        Node {
                                            width: px(99),
                                            height: px(66),
                                            ..default()
                                        },
                                    ));
                                    slot.spawn(text(ascii_ui(&ride.name), 13., Color::WHITE));
                                    let badge = if i == data.active_machine_index {
                                        Some(("NOW", MINT))
                                    } else if session.offer.is_some_and(|s| s.index == i) {
                                        Some(("TRADE", GOLD))
                                    } else {
                                        None
                                    };
                                    if let Some((caption, color)) = badge {
                                        slot.spawn((
                                            text(caption, 10., INK),
                                            Node {
                                                position_type: PositionType::Absolute,
                                                top: px(-5),
                                                left: px(-4),
                                                padding: UiRect::axes(px(6), px(2)),
                                                border_radius: BorderRadius::MAX,
                                                ..default()
                                            },
                                            BackgroundColor(color),
                                        ));
                                    }
                                });
                        }
                    });
                }
                rack.spawn((Label::Compare, text("", 16., CYAN)));
                for row in 0..RATINGS.len() / 2 {
                    rack.spawn(strip()).with_children(|stats| {
                        for i in [row * 2, row * 2 + 1] {
                            stats
                                .spawn(Node {
                                    width: px(226),
                                    align_items: AlignItems::Center,
                                    column_gap: px(4),
                                    ..default()
                                })
                                .with_children(|stat| {
                                    stat.spawn((
                                        Node {
                                            width: px(81),
                                            ..default()
                                        },
                                        text(RATINGS[i].0, 15., Color::WHITE),
                                    ));
                                    for pip in 1..=5 {
                                        stat.spawn((
                                            Pip(i, pip),
                                            Node {
                                                width: px(17),
                                                height: px(12),
                                                border_radius: BorderRadius::px(4., 1., 4., 1.),
                                                ..default()
                                            },
                                            BackgroundColor(BLUE),
                                        ));
                                    }
                                    stat.spawn((
                                        Label::Delta(i),
                                        Node {
                                            margin: UiRect::left(px(4)),
                                            ..default()
                                        },
                                        text("", 15., MINT),
                                    ));
                                });
                        }
                    });
                }
                rack.spawn(button(Action::Equip, percent(100), px(58)))
                    .with_child((Label::Confirm, text("", 23., INK)));
                rack.spawn(text(
                    if pads.is_empty() {
                        "Arrow keys to browse    /    Enter to choose"
                    } else {
                        "D-pad to browse    /    A to choose    /    B to go back"
                    },
                    13.,
                    EDGE,
                ));
            });
        });
}

fn strip() -> Node {
    Node {
        width: percent(100),
        justify_content: JustifyContent::SpaceBetween,
        ..default()
    }
}

fn refresh(
    session: Res<Session>,
    data: Res<GameData>,
    mut labels: Query<(&Label, &mut Text, &mut TextColor)>,
    mut buttons: Query<(&Control, &mut BorderColor)>,
    mut pips: Query<(&Pip, &mut BackgroundColor)>,
) {
    if !session.is_changed() {
        return;
    }
    let chosen = &data.machines[session.choice];
    let equipped = data.active_machine();
    let same = data.active_machine_index == session.choice;
    let ratings = |m: &crate::config::MachineSpec| {
        let r = &m.stats_rating;
        [
            r.speed,
            r.handling,
            r.boost,
            r.glide,
            r.acceleration,
            r.charge,
        ]
    };
    let (base, next) = (ratings(equipped), ratings(chosen));
    for (label, mut text, mut color) in &mut labels {
        text.0 = match label {
            Label::Category => humanize_id(&chosen.archetype),
            Label::Name => ascii_ui(&chosen.name),
            Label::Tagline => ascii_ui(&chosen.tagline),
            Label::Compare if same => "Current ride".into(),
            Label::Compare if session.trading() => format!("Leave {} here", equipped.name),
            Label::Compare => format!("Compared with {}", equipped.name),
            Label::Confirm if same => "KEEP RIDE".into(),
            Label::Confirm if session.trading() => "TRADE RIDES".into(),
            Label::Confirm => "EQUIP RIDE".into(),
            Label::Delta(i) => {
                let delta = i16::from(next[*i]) - i16::from(base[*i]);
                color.0 = if delta > 0 { MINT } else { ROSE };
                if delta == 0 {
                    String::new()
                } else {
                    format!("{delta:+}")
                }
            }
        };
    }
    for (control, mut edge) in &mut buttons {
        if let Action::Pick(i) = control.0 {
            *edge = BorderColor::all(if i == session.choice { GOLD } else { EDGE });
        }
    }
    for (Pip(i, point), mut color) in &mut pips {
        color.0 = if *point <= next[*i] {
            RATINGS[*i].1
        } else {
            BLUE
        };
    }
}
