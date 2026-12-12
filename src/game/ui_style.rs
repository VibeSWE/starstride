//! A pair of compact, local fonts and a shared layout scale for the menus and HUD.
use bevy::prelude::*;

use super::{app_state::AppState, schedule::StarstrideSet};

#[derive(Resource)]
struct Faces {
    display: Handle<Font>,
    body: Handle<Font>,
}

pub(super) fn install(app: &mut App) {
    app.add_systems(Startup, load)
        .add_systems(Update, (apply_faces, fit_ui).after(StarstrideSet::Ui));
}

fn load(mut commands: Commands, server: Res<AssetServer>) {
    commands.insert_resource(Faces {
        display: server.load("fonts/NotoSans-BlackItalic.ttf"),
        body: server.load("fonts/NotoSans-Bold.ttf"),
    });
}

fn apply_faces(faces: Res<Faces>, mut labels: Query<&mut TextFont, Added<TextFont>>) {
    for mut font in &mut labels {
        font.font = if matches!(font.font_size,FontSize::Px(n) if n>=18.0) {
            faces.display.clone().into()
        } else {
            faces.body.clone().into()
        };
    }
}

pub(super) const PORTRAIT: f32 = 1.18;

fn fit_ui(
    window: Single<&Window, With<bevy::window::PrimaryWindow>>,
    state: Res<State<AppState>>,
    mut scale: ResMut<UiScale>,
) {
    let (w, h) = (window.width(), window.height());
    if w <= 0. || h <= 0. {
        return;
    }
    let value = if w / h < PORTRAIT && matches!(state.get(), AppState::MainMenu | AppState::Garage)
    {
        (w / 550.).min(h / 1030.)
    } else {
        (w / 1140.).min(h / 710.)
    };
    let value = value.clamp(0.33, 2.5);
    if (scale.0 - value).abs() > 0.001 {
        scale.0 = value;
    }
}

/// Blue edge light and a hard, offset shadow for panels over bright courses.
pub(super) fn panel_finish() -> impl Bundle {
    (
        BackgroundGradient::from(LinearGradient::to_right(vec![
            ColorStop::auto(Color::srgba(0.07, 0.36, 0.66, 0.42)),
            ColorStop::auto(Color::srgba(0.05, 0.15, 0.40, 0.02)),
        ])),
        BoxShadow::new(
            Color::srgba(0.01, 0.04, 0.14, 0.60),
            px(0),
            px(4),
            px(0),
            px(0),
        ),
    )
}

pub(super) fn shadow(x: f32, y: f32) -> TextShadow {
    TextShadow {
        offset: Vec2::new(x, y),
        color: Color::srgba(0.03, 0.055, 0.14, 0.94),
    }
}
