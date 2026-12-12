//! Arcade feedback overlay: center-top feedback banner, pre-touchdown slope
//! alignment pill, race-position / stadium score card, start countdown and a
//! compact F3 frame-pacing pill.
//!
//! All nodes are spawned once at `Startup` and only ever *mutated* when the
//! displayed content actually changes (cached keys + `set_if_neq`), so idle
//! frames never touch `Text`, `Visibility` or colors and never allocate.
//! Pure Bevy UI, no OS APIs: WASM-safe.

use bevy::prelude::*;

use super::app_state::{AppState, CountdownTimer};
use super::free_run::{FREE_RUN_BIOME_COUNT, FreeRunState};
use super::racer::PlayerRacer;
use super::rivals::LiveStandings;
use super::schedule::{FramePerfTracker, StarstrideSet};
use super::stadium::StadiumScoreboard;
use super::ui_style::{panel_finish, shadow};
use super::ui_text::ascii_ui;
use crate::config::GameData;
use crate::mechanics::flight_assist::{FlightAssistState, PreTouchdownReadiness};
use crate::mechanics::touchdown_feedback::TouchdownFeedbackState;

/// Perf pill refresh interval (4 Hz).
pub const PERF_REFRESH_SECS: f32 = 0.25;
/// Banner alpha is quantized to this many steps so the fade only touches
/// colors when the visible value changes.
pub const ALPHA_STEPS: f32 = 48.0;
/// Final countdown cue (matches `CountdownTimer::current_cue_label`).
pub const GO_LABEL: &str = "GO!";

const GOLD_EMERALD: [f32; 3] = [0.62, 0.95, 0.38];
const HOLD_CYAN: [f32; 3] = [0.25, 0.9, 1.0];
const RISK_CRIMSON: [f32; 3] = [0.95, 0.12, 0.22];
const COUNTDOWN_GOLD: [f32; 3] = [1.0, 0.82, 0.18];
const GO_GREEN: [f32; 3] = [0.35, 1.0, 0.45];
const PANEL_BG: [f32; 3] = [0.04, 0.07, 0.16];
/// Free Run banner / badge accent (emerald-teal).
const FREE_RUN_RGB: [f32; 3] = [0.30, 0.92, 0.70];
/// Pre-touchdown pill label for a perfectly aligned landing (ASCII only).
pub const PERFECT_ALIGN_LABEL: &str = "SLOPE ALIGNED [PERFECT!]";
/// Top-right PositionCard vertical offset (sits cleanly below the HTML Fullscreen pill).
pub const POSITION_CARD_TOP_PX: f32 = 54.0;
/// Right margin for top-right overlay cards.
pub const POSITION_CARD_RIGHT_PX: f32 = 14.0;
/// Center-top BannerPanel vertical offset (floats below the compact top-left chip).
pub const BANNER_TOP_PX: f32 = 64.0;
/// Maximum width of the center-top BannerPanel so it never collides with corner HUDs.
pub const BANNER_MAX_WIDTH_PX: f32 = 420.0;
/// Pre-touchdown AlignPill position (cleanly above the bottom-left speedometer).
pub const ALIGN_PILL_BOTTOM_PX: f32 = 184.0;
pub const ALIGN_PILL_LEFT_PX: f32 = 20.0;
/// F3 PerfPill vertical offset (stacked below PositionCard, clear of bottom-right controls pill).
pub const PERF_PILL_TOP_PX: f32 = 126.0;

pub struct FeedbackHudPlugin;

impl Plugin for FeedbackHudPlugin {
    fn build(&self, app: &mut App) {
        if super::mobile::uses_touch(app) {
            return;
        }
        app.init_resource::<FeedbackHudCache>()
            .add_systems(Startup, spawn_feedback_hud)
            .add_systems(
                Update,
                (
                    update_overlay_visibility,
                    update_feedback_banner,
                    update_align_pill,
                    update_position_card,
                    update_countdown,
                    update_perf_pill,
                )
                    .chain()
                    .in_set(StarstrideSet::Ui),
            );
    }
}

// ---------------------------------------------------------------------------
// Pure helpers (headless-tested)
// ---------------------------------------------------------------------------

/// Placement badge for a 1-based race rank (`0` is treated as unknown).
pub fn ordinal_badge(rank: usize) -> &'static str {
    const BADGES: [&str; 16] = [
        "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th", "10th", "11th", "12th",
        "13th", "14th", "15th", "16th",
    ];
    match rank {
        1..=16 => BADGES[rank - 1],
        _ => "--",
    }
}

/// Text + RGB color for the pre-touchdown alignment pill, or `None` when the
/// pill should be hidden (high in the air / grounded).
pub fn align_pill_content(readiness: PreTouchdownReadiness) -> Option<(&'static str, [f32; 3])> {
    match readiness {
        PreTouchdownReadiness::AirborneHigh => None,
        PreTouchdownReadiness::PerfectAligned => Some((PERFECT_ALIGN_LABEL, GOLD_EMERALD)),
        PreTouchdownReadiness::Adjusting => Some(("HOLD SPACE TO LEVEL", HOLD_CYAN)),
        PreTouchdownReadiness::DangerNoseBonk => Some(("NOSE BONK RISK!", RISK_CRIMSON)),
    }
}

/// Countdown label color (gold digits, green `GO!`).
pub fn countdown_color(label: &str) -> [f32; 3] {
    if label == GO_LABEL {
        GO_GREEN
    } else {
        COUNTDOWN_GOLD
    }
}

/// Quantizes an alpha in `[0, 1]` to an integer step so tiny fade deltas do
/// not dirty the UI. Non-finite inputs map to fully transparent.
pub fn quantize_alpha(alpha: f32) -> u8 {
    if !alpha.is_finite() {
        return 0;
    }
    (alpha.clamp(0.0, 1.0) * ALPHA_STEPS).round() as u8
}

/// The overlay is hidden on the main menu and the results screen.
pub fn overlay_visible_in(state: Option<&AppState>) -> bool {
    !matches!(
        state,
        Some(AppState::MainMenu | AppState::Garage | AppState::Results)
    )
}

/// Formats the perf pill. Integer-rounded so identical readings produce
/// identical strings (and therefore no text mutation).
pub fn format_perf(fps: f32, avg_ms: f32, p95_ms: f32) -> String {
    let fin = |v: f32| if v.is_finite() { v.max(0.0) } else { 0.0 };
    format!(
        "{:>3.0} FPS | {:>4.1} ms | p95 {:>4.1}",
        fin(fps),
        fin(avg_ms),
        fin(p95_ms)
    )
}

/// `m:ss` for a stadium timer (negative / non-finite clamp to zero).
pub fn format_clock(secs: f32) -> String {
    let s = if secs.is_finite() {
        secs.max(0.0).ceil() as u32
    } else {
        0
    };
    format!("{}:{:02}", s / 60, s % 60)
}

/// Compact Free Run top-right badge (`"1/9 BIOMES"`).
pub fn compact_free_run_badge(discovered: usize) -> String {
    format!("{discovered}/{FREE_RUN_BIOME_COUNT} BIOMES")
}

fn rgba(rgb: [f32; 3], a: f32) -> Color {
    Color::srgba(rgb[0], rgb[1], rgb[2], a)
}

// ---------------------------------------------------------------------------
// Components & cache
// ---------------------------------------------------------------------------

/// Every top-level overlay panel (hidden as a group on menu/results).
#[derive(Component)]
struct FeedbackHudRoot;

#[derive(Component)]
struct BannerPanel;
#[derive(Component)]
struct BannerHeadline;
#[derive(Component)]
struct BannerDetail;

#[derive(Component)]
struct AlignPill;
#[derive(Component)]
struct AlignPillText;

#[derive(Component)]
struct PositionCard;
#[derive(Component)]
struct PositionCardText;

#[derive(Component)]
struct CountdownPanel;
#[derive(Component)]
struct CountdownText;

#[derive(Component)]
struct PerfPill;
#[derive(Component)]
struct PerfPillText;

/// Last-applied UI content, used for dirty checking.
#[derive(Resource, Debug, Default)]
pub struct FeedbackHudCache {
    overlay_visible: Option<bool>,
    banner_key: Option<(String, String)>,
    banner_alpha: Option<u8>,
    banner_shown: Option<bool>,
    align_key: Option<Option<&'static str>>,
    card_text: String,
    card_visible: Option<bool>,
    card_dirty: bool,
    /// Biome count shown by the Free Run badge (`None` outside Free Run).
    card_free_run: Option<usize>,
    countdown_key: Option<Option<&'static str>>,
    /// Whether the F3 perf pill is shown.
    pub perf_enabled: bool,
    perf_shown: Option<bool>,
    perf_timer: f32,
    perf_text: String,
}

/// Toggles both layout (`Display`) and render (`Visibility`) together so hidden
/// panels never leave empty borders or stray rectangles on screen.
fn set_panel_visible(node: &mut Mut<'_, Node>, vis: &mut Mut<'_, Visibility>, visible: bool) {
    let target_display = if visible {
        Display::Flex
    } else {
        Display::None
    };
    if node.display != target_display {
        node.display = target_display;
    }
    vis.set_if_neq(if visible {
        Visibility::Inherited
    } else {
        Visibility::Hidden
    });
}

// ---------------------------------------------------------------------------
// Spawning
// ---------------------------------------------------------------------------

fn text_bundle(text: &str, size: f32, color: Color) -> (Text, TextFont, TextColor) {
    (
        Text::new(text),
        TextFont {
            font_size: FontSize::Px(size),
            ..default()
        },
        TextColor(color),
    )
}

fn spawn_feedback_hud(mut commands: Commands) {
    let bg = rgba(PANEL_BG, 0.86);

    // Center-top feedback banner (full-width row, centered compact pill).
    commands
        .spawn((
            FeedbackHudRoot,
            Node {
                display: Display::None,
                position_type: PositionType::Absolute,
                top: Val::Px(BANNER_TOP_PX),
                left: Val::Px(0.0),
                right: Val::Px(0.0),
                justify_content: JustifyContent::Center,
                ..default()
            },
            Visibility::Hidden,
        ))
        .with_children(|row| {
            row.spawn((
                BannerPanel,
                Node {
                    display: Display::None,
                    max_width: Val::Px(BANNER_MAX_WIDTH_PX),
                    border_radius: BorderRadius::px(26., 11., 26., 11.),
                    padding: UiRect::axes(Val::Px(16.0), Val::Px(8.0)),
                    flex_direction: FlexDirection::Column,
                    align_items: AlignItems::Center,
                    row_gap: Val::Px(2.0),
                    border: UiRect::all(Val::Px(2.0)),
                    ..default()
                },
                BackgroundColor(rgba(PANEL_BG, 0.0)),
                BorderColor::all(Color::NONE),
                Visibility::Hidden,
            ))
            .with_children(|panel| {
                panel.spawn((
                    BannerHeadline,
                    TextLayout::justify(Justify::Center),
                    text_bundle("", 22.0, Color::NONE),
                ));
                panel.spawn((
                    BannerDetail,
                    TextLayout::justify(Justify::Center),
                    text_bundle("", 12.0, Color::NONE),
                ));
            });
        });

    // Pre-touchdown alignment pill, sitting cleanly above the bottom-left speedometer.
    commands
        .spawn((
            AlignPill,
            Node {
                display: Display::None,
                position_type: PositionType::Absolute,
                bottom: Val::Px(ALIGN_PILL_BOTTOM_PX),
                border_radius: BorderRadius::MAX,
                left: Val::Px(ALIGN_PILL_LEFT_PX),
                padding: UiRect::axes(Val::Px(12.0), Val::Px(6.0)),
                border: UiRect::all(Val::Px(2.0)),
                ..default()
            },
            BackgroundColor(bg),
            BorderColor::all(rgba(HOLD_CYAN, 0.9)),
            Visibility::Hidden,
        ))
        .with_children(|pill| {
            pill.spawn((AlignPillText, text_bundle("", 14.0, rgba(HOLD_CYAN, 1.0))));
        });

    // Top-right race position / stadium score card (below browser Fullscreen pill).
    commands
        .spawn((
            PositionCard,
            Node {
                display: Display::None,
                position_type: PositionType::Absolute,
                // Only the browser has a fullscreen control in this corner.
                top: px(if cfg!(target_arch = "wasm32") {
                    POSITION_CARD_TOP_PX
                } else {
                    14.
                }),
                border_radius: BorderRadius::px(10., 20., 10., 20.),
                right: Val::Px(POSITION_CARD_RIGHT_PX),
                padding: UiRect::axes(Val::Px(14.0), Val::Px(7.0)),
                border: UiRect::all(Val::Px(2.0)),
                flex_direction: FlexDirection::Column,
                align_items: AlignItems::FlexEnd,
                ..default()
            },
            panel_finish(),
            BackgroundColor(bg),
            BorderColor::all(rgba(COUNTDOWN_GOLD, 0.85)),
            Visibility::Hidden,
        ))
        .with_children(|card| {
            card.spawn((
                PositionCardText,
                shadow(1., 2.),
                text_bundle("", 23.0, Color::srgb(0.98, 0.95, 0.85)),
            ));
        });

    // Center-screen countdown.
    commands
        .spawn((
            FeedbackHudRoot,
            Node {
                display: Display::None,
                position_type: PositionType::Absolute,
                top: Val::Px(0.0),
                bottom: percent(25),
                left: Val::Px(0.0),
                right: Val::Px(0.0),
                justify_content: JustifyContent::Center,
                align_items: AlignItems::Center,
                ..default()
            },
            Visibility::Hidden,
        ))
        .with_children(|full| {
            full.spawn((
                CountdownPanel,
                Node {
                    display: Display::None,
                    ..default()
                },
                Visibility::Hidden,
            ))
            .with_children(|panel| {
                panel.spawn((
                    CountdownText,
                    shadow(4., 6.),
                    text_bundle("3", 136.0, rgba(COUNTDOWN_GOLD, 1.0)),
                ));
            });
        });

    // Top-right compact perf pill (F3), stacked cleanly below PositionCard.
    commands
        .spawn((
            PerfPill,
            Node {
                display: Display::None,
                position_type: PositionType::Absolute,
                top: Val::Px(PERF_PILL_TOP_PX),
                right: Val::Px(POSITION_CARD_RIGHT_PX),
                padding: UiRect::axes(Val::Px(10.0), Val::Px(5.0)),
                border: UiRect::all(Val::Px(1.0)),
                ..default()
            },
            BackgroundColor(rgba(PANEL_BG, 0.72)),
            BorderColor::all(Color::srgba(0.6, 0.75, 0.95, 0.5)),
            Visibility::Hidden,
        ))
        .with_children(|pill| {
            pill.spawn((
                PerfPillText,
                text_bundle("", 12.0, Color::srgb(0.82, 0.92, 1.0)),
            ));
        });
}

// ---------------------------------------------------------------------------
// Update systems (StarstrideSet::Ui)
// ---------------------------------------------------------------------------

fn update_overlay_visibility(
    state: Option<Res<State<AppState>>>,
    mut cache: ResMut<FeedbackHudCache>,
    mut roots: Query<(&mut Node, &mut Visibility), With<FeedbackHudRoot>>,
) {
    let visible = overlay_visible_in(state.as_deref().map(State::get));
    if cache.overlay_visible == Some(visible) {
        return;
    }
    cache.overlay_visible = Some(visible);
    // Wrapper roots collapse cleanly when hidden and inherit when shown so
    // child panels keep their own Display + Visibility state intact.
    for (mut node, mut vis) in &mut roots {
        set_panel_visible(&mut node, &mut vis, visible);
    }
}

/// True when the active track is Free Run.
fn free_run_on(data: Option<&GameData>) -> bool {
    data.is_some_and(|d| {
        d.tracks
            .get(d.active_track_index)
            .is_some_and(|t| t.mode.is_free_run())
    })
}

/// Banner content: touchdown / combo banners win; otherwise the Free Run
/// biome-arrival / machine-swap banner. `(headline, detail, alpha, rgb)`.
pub(super) fn banner_content<'a>(
    touchdown: Option<&'a crate::mechanics::touchdown_feedback::FeedbackBanner>,
    free_run: Option<&'a FreeRunState>,
) -> Option<(&'a str, &'a str, f32, [f32; 3])> {
    if let Some(b) = touchdown {
        return Some((b.headline, b.detail.as_str(), b.alpha(), b.color_rgb));
    }
    free_run.filter(|f| f.banner_active()).map(|f| {
        (
            f.biome_banner_title.as_str(),
            f.biome_banner_detail.as_str(),
            f.banner_alpha(),
            FREE_RUN_RGB,
        )
    })
}

#[allow(clippy::type_complexity, clippy::too_many_arguments)]
fn update_feedback_banner(
    mut cache: ResMut<FeedbackHudCache>,
    data: Option<Res<GameData>>,
    free_run: Option<Res<FreeRunState>>,
    player: Query<&TouchdownFeedbackState, With<PlayerRacer>>,
    mut panel: Query<
        (
            &mut Node,
            &mut Visibility,
            &mut BackgroundColor,
            &mut BorderColor,
        ),
        With<BannerPanel>,
    >,
    mut headline: Query<(&mut Text, &mut TextColor), (With<BannerHeadline>, Without<BannerDetail>)>,
    mut detail: Query<(&mut Text, &mut TextColor), (With<BannerDetail>, Without<BannerHeadline>)>,
) {
    let overlay_visible = cache.overlay_visible.unwrap_or(true);
    let touchdown = player.iter().next().and_then(|s| s.active_banner.as_ref());
    let free_run = free_run.as_deref().filter(|_| free_run_on(data.as_deref()));
    let Ok((mut node, mut vis, mut bg, mut border)) = panel.single_mut() else {
        return;
    };

    let active = overlay_visible
        .then(|| banner_content(touchdown, free_run))
        .flatten()
        .filter(|(head, body, alpha, _)| {
            (!head.trim().is_empty() || !body.trim().is_empty()) && quantize_alpha(*alpha) > 0
        });

    let Some((head, body, alpha, c)) = active else {
        if cache.banner_shown != Some(false)
            || cache.banner_key.is_some()
            || cache.banner_alpha != Some(0)
        {
            cache.banner_key = None;
            cache.banner_alpha = Some(0);
            cache.banner_shown = Some(false);
            set_panel_visible(&mut node, &mut vis, false);
        }
        return;
    };

    let content_changed = cache
        .banner_key
        .as_ref()
        .is_none_or(|(h, d)| h != head || d != body);
    if content_changed {
        cache.banner_key = Some((head.to_string(), body.to_string()));
        if let Ok((mut text, _)) = headline.single_mut() {
            text.set_if_neq(Text::new(ascii_ui(
                head.strip_prefix("NOW ENTERING: ").unwrap_or(head),
            )));
        }
        if let Ok((mut text, _)) = detail.single_mut() {
            text.set_if_neq(Text::new(ascii_ui(body)));
        }
    }
    if cache.banner_shown != Some(true) {
        cache.banner_shown = Some(true);
        set_panel_visible(&mut node, &mut vis, true);
    }

    let q = quantize_alpha(alpha);
    if content_changed || cache.banner_alpha != Some(q) {
        cache.banner_alpha = Some(q);
        let a = f32::from(q) / ALPHA_STEPS;
        bg.set_if_neq(BackgroundColor(rgba(PANEL_BG, 0.86 * a)));
        border.set_if_neq(BorderColor::all(rgba(c, a)));
        if let Ok((_, mut color)) = headline.single_mut() {
            color.set_if_neq(TextColor(rgba(c, a)));
        }
        if let Ok((_, mut color)) = detail.single_mut() {
            color.set_if_neq(TextColor(Color::srgba(0.92, 0.95, 1.0, 0.9 * a)));
        }
    }
}

fn update_align_pill(
    mut cache: ResMut<FeedbackHudCache>,
    player: Query<&FlightAssistState, With<PlayerRacer>>,
    mut pill: Query<(&mut Node, &mut Visibility, &mut BorderColor), With<AlignPill>>,
    mut text: Query<(&mut Text, &mut TextColor), With<AlignPillText>>,
) {
    let overlay_visible = cache.overlay_visible.unwrap_or(true);
    let readiness = player
        .iter()
        .next()
        .map(|a| a.readiness)
        .unwrap_or_default();
    let content = overlay_visible
        .then(|| align_pill_content(readiness))
        .flatten()
        .filter(|(label, _)| !label.is_empty());
    let key = content.map(|(label, _)| label);
    if cache.align_key == Some(key) {
        return;
    }
    cache.align_key = Some(key);

    let Ok((mut node, mut vis, mut border)) = pill.single_mut() else {
        return;
    };
    match content {
        None => {
            set_panel_visible(&mut node, &mut vis, false);
        }
        Some((label, rgb)) => {
            border.set_if_neq(BorderColor::all(rgba(rgb, 0.95)));
            if let Ok((mut t, mut color)) = text.single_mut() {
                t.set_if_neq(Text::new(label));
                color.set_if_neq(TextColor(rgba(rgb, 1.0)));
            }
            set_panel_visible(&mut node, &mut vis, true);
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn update_position_card(
    mut cache: ResMut<FeedbackHudCache>,
    data: Option<Res<GameData>>,
    free_run: Option<Res<FreeRunState>>,
    standings: Option<Res<LiveStandings>>,
    stadium: Option<Res<StadiumScoreboard>>,
    mut card: Query<(&mut Node, &mut Visibility, &mut BorderColor), With<PositionCard>>,
    mut text: Query<&mut Text, With<PositionCardText>>,
) {
    let overlay_visible = cache.overlay_visible.unwrap_or(true);
    if !overlay_visible {
        if cache.card_visible != Some(false) {
            if let Ok((mut node, mut vis, _)) = card.single_mut() {
                set_panel_visible(&mut node, &mut vis, false);
            }
            cache.card_visible = Some(false);
        }
        cache.card_dirty = true;
        return;
    }

    // Free Run: a crisp "X/9 BIOMES" badge replaces `1st / 4`.
    if free_run_on(data.as_deref()) {
        let count = free_run
            .as_deref()
            .map_or(0, FreeRunState::discovered_count);
        if cache.card_free_run == Some(count) && cache.card_visible == Some(true) {
            return;
        }
        cache.card_free_run = Some(count);
        cache.card_dirty = false;
        let s = compact_free_run_badge(count);
        if let Ok(mut t) = text.single_mut() {
            t.set_if_neq(Text::new(s.as_str()));
        }
        cache.card_text = s;
        if let Ok((mut node, mut vis, mut border)) = card.single_mut() {
            border.set_if_neq(BorderColor::all(rgba(FREE_RUN_RGB, 0.9)));
            set_panel_visible(&mut node, &mut vis, true);
        }
        cache.card_visible = Some(true);
        return;
    }
    let left_free_run = cache.card_free_run.take().is_some();
    let force_refresh = std::mem::take(&mut cache.card_dirty);

    let stadium_changed = stadium.as_ref().is_some_and(|s| s.is_changed());
    let standings_changed = standings.as_ref().is_some_and(|s| s.is_changed());
    if cache.card_visible.is_some()
        && !stadium_changed
        && !standings_changed
        && !left_free_run
        && !force_refresh
    {
        return;
    }

    let content = match (stadium.as_deref(), standings.as_deref()) {
        (Some(board), _) if board.active => Some(stadium_card_text(board)),
        (_, Some(live)) => race_card_text(live),
        _ => None,
    }
    .filter(|s| !s.trim().is_empty());

    let Ok((mut node, mut vis, mut border)) = card.single_mut() else {
        return;
    };
    if left_free_run {
        border.set_if_neq(BorderColor::all(rgba(COUNTDOWN_GOLD, 0.85)));
        cache.card_text.clear();
    }
    match content {
        None => {
            if cache.card_visible != Some(false) {
                cache.card_visible = Some(false);
                set_panel_visible(&mut node, &mut vis, false);
            }
        }
        Some(s) => {
            if s != cache.card_text {
                if let Ok(mut t) = text.single_mut() {
                    t.set_if_neq(Text::new(s.as_str()));
                }
                cache.card_text = s;
            }
            if cache.card_visible != Some(true) {
                cache.card_visible = Some(true);
                set_panel_visible(&mut node, &mut vis, true);
            }
        }
    }
}

/// `1st / 4` for the player, or `None` before standings are known.
pub(super) fn race_card_text(live: &LiveStandings) -> Option<String> {
    let total = live.total_racers;
    let rank = live.player_rank;
    (total > 0 && rank > 0).then(|| format!("{} / {}", ordinal_badge(rank), total))
}

pub(super) fn stadium_card_text(board: &StadiumScoreboard) -> String {
    ascii_ui(&format!(
        "{}\n{}  |  {}",
        board.event_title,
        board.formatted_player_score(),
        format_clock(board.remaining_secs)
    ))
}

fn update_countdown(
    mut cache: ResMut<FeedbackHudCache>,
    state: Option<Res<State<AppState>>>,
    time: Res<Time>,
    mut go_left: Local<f32>,
    timer: Option<Res<CountdownTimer>>,
    mut panel: Query<(&mut Node, &mut Visibility, &mut UiTransform), With<CountdownPanel>>,
    mut text: Query<(&mut Text, &mut TextColor), With<CountdownText>>,
) {
    const GO_SECS: f32 = 0.45;
    // Carry GO through the transition. A countdown can otherwise spend only
    // a single render frame on this cue before the drive clock starts.
    let (key, scale) = match state.as_deref().map(State::get) {
        Some(AppState::Countdown) => {
            *go_left = GO_SECS;
            let label = timer
                .as_deref()
                .map_or("3", CountdownTimer::current_cue_label);
            let phase = timer.as_deref().map_or(0., |t| (3. * t.progress()).fract());
            (Some(label), 0.87 + 0.34 * (1. - phase).powi(5))
        }
        Some(AppState::Playing) if *go_left > 0. => {
            let fraction = *go_left / GO_SECS;
            *go_left -= time.delta_secs();
            (Some(GO_LABEL), 0.78 + 0.34 * fraction)
        }
        _ => {
            *go_left = 0.;
            (None, 1.)
        }
    };
    let Ok((mut node, mut vis, mut transform)) = panel.single_mut() else {
        return;
    };
    if key.is_some() {
        transform.scale = Vec2::splat(scale);
    }
    if cache.countdown_key == Some(key) {
        return;
    }
    cache.countdown_key = Some(key);
    match key {
        None => {
            set_panel_visible(&mut node, &mut vis, false);
        }
        Some(label) => {
            if let Ok((mut t, mut color)) = text.single_mut() {
                t.set_if_neq(Text::new(label));
                color.set_if_neq(TextColor(rgba(countdown_color(label), 1.0)));
            }
            set_panel_visible(&mut node, &mut vis, true);
        }
    }
}

fn update_perf_pill(
    time: Res<Time>,
    keys: Option<Res<ButtonInput<KeyCode>>>,
    tracker: Option<Res<FramePerfTracker>>,
    mut cache: ResMut<FeedbackHudCache>,
    mut pill: Query<(&mut Node, &mut Visibility), With<PerfPill>>,
    mut text: Query<&mut Text, With<PerfPillText>>,
) {
    let overlay_visible = cache.overlay_visible.unwrap_or(true);
    let toggled = keys.is_some_and(|k| k.just_pressed(KeyCode::F3));
    if toggled {
        cache.perf_enabled = !cache.perf_enabled;
        // Refresh immediately when turned on.
        cache.perf_timer = PERF_REFRESH_SECS;
    }
    if !overlay_visible || !cache.perf_enabled {
        if cache.perf_shown != Some(false) {
            if let Ok((mut node, mut vis)) = pill.single_mut() {
                set_panel_visible(&mut node, &mut vis, false);
            }
            cache.perf_shown = Some(false);
        }
        return;
    }

    cache.perf_timer += time.delta_secs();
    if cache.perf_timer >= PERF_REFRESH_SECS {
        cache.perf_timer = 0.0;
        if let Some(tracker) = tracker {
            let s = format_perf(tracker.fps, tracker.avg_frame_ms, tracker.p95_frame_ms);
            if s != cache.perf_text {
                if let Ok(mut t) = text.single_mut() {
                    t.set_if_neq(Text::new(s.as_str()));
                }
                cache.perf_text = s;
            }
        }
    }

    let should_show = !cache.perf_text.is_empty();
    if cache.perf_shown != Some(should_show) {
        if let Ok((mut node, mut vis)) = pill.single_mut() {
            set_panel_visible(&mut node, &mut vis, should_show);
        }
        cache.perf_shown = Some(should_show);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordinal_badges_cover_common_placements() {
        assert_eq!(ordinal_badge(1), "1st");
        assert_eq!(ordinal_badge(2), "2nd");
        assert_eq!(ordinal_badge(3), "3rd");
        assert_eq!(ordinal_badge(4), "4th");
        assert_eq!(ordinal_badge(11), "11th");
        assert_eq!(ordinal_badge(12), "12th");
        assert_eq!(ordinal_badge(13), "13th");
    }

    #[test]
    fn ordinal_badge_out_of_range_is_placeholder() {
        assert_eq!(ordinal_badge(0), "--");
        assert_eq!(ordinal_badge(17), "--");
        assert_eq!(ordinal_badge(usize::MAX), "--");
    }

    #[test]
    fn align_pill_hidden_when_high() {
        assert_eq!(
            align_pill_content(PreTouchdownReadiness::AirborneHigh),
            None
        );
        assert_eq!(align_pill_content(PreTouchdownReadiness::default()), None);
    }

    #[test]
    fn align_pill_perfect_is_gold_emerald() {
        let (label, rgb) = align_pill_content(PreTouchdownReadiness::PerfectAligned).unwrap();
        assert_eq!(label, "SLOPE ALIGNED [PERFECT!]");
        assert_eq!(rgb, GOLD_EMERALD);
        assert!(rgb[1] > rgb[2], "green-gold, not blue");
    }

    #[test]
    fn align_pill_adjusting_is_cyan() {
        let (label, rgb) = align_pill_content(PreTouchdownReadiness::Adjusting).unwrap();
        assert_eq!(label, "HOLD SPACE TO LEVEL");
        assert!(rgb[2] > rgb[0] && rgb[1] > rgb[0]);
    }

    #[test]
    fn align_pill_danger_is_crimson() {
        let (label, rgb) = align_pill_content(PreTouchdownReadiness::DangerNoseBonk).unwrap();
        assert_eq!(label, "NOSE BONK RISK!");
        assert!(rgb[0] > 0.8 && rgb[1] < 0.3);
    }

    #[test]
    fn align_pill_colors_are_valid_and_distinct() {
        let all = [
            PreTouchdownReadiness::PerfectAligned,
            PreTouchdownReadiness::Adjusting,
            PreTouchdownReadiness::DangerNoseBonk,
        ]
        .map(|r| align_pill_content(r).unwrap());
        for (_, rgb) in all {
            assert!(rgb.iter().all(|c| (0.0..=1.0).contains(c)));
        }
        assert_ne!(all[0].1, all[1].1);
        assert_ne!(all[1].1, all[2].1);
        assert_ne!(all[0].0, all[2].0);
    }

    #[test]
    fn countdown_cues_match_timer_labels() {
        let mut t = CountdownTimer::default();
        assert_eq!(t.current_cue_label(), "3");
        assert_eq!(countdown_color(t.current_cue_label()), COUNTDOWN_GOLD);
        t.remaining_secs = 0.0;
        assert_eq!(t.current_cue_label(), GO_LABEL);
        assert_eq!(countdown_color(t.current_cue_label()), GO_GREEN);
    }

    #[test]
    fn countdown_colors() {
        assert_eq!(countdown_color("GO!"), GO_GREEN);
        assert_eq!(countdown_color("2"), COUNTDOWN_GOLD);
    }

    #[test]
    fn alpha_quantization_is_stable_and_bounded() {
        assert_eq!(quantize_alpha(0.0), 0);
        assert_eq!(quantize_alpha(1.0), ALPHA_STEPS as u8);
        assert_eq!(quantize_alpha(2.0), ALPHA_STEPS as u8);
        assert_eq!(quantize_alpha(-1.0), 0);
        assert_eq!(quantize_alpha(f32::NAN), 0);
        // Sub-step jitter does not change the key.
        assert_eq!(quantize_alpha(0.5), quantize_alpha(0.5 + 0.2 / ALPHA_STEPS));
    }

    #[test]
    fn perf_format_is_deterministic_and_finite() {
        let a = format_perf(59.96, 16.68, 18.2);
        assert_eq!(a, format_perf(60.01, 16.66, 18.21));
        assert!(a.contains("60 FPS"), "{a}");
        let bad = format_perf(f32::NAN, f32::INFINITY, -3.0);
        assert!(!bad.contains("NaN") && !bad.contains("inf"), "{bad}");
    }

    #[test]
    fn clock_format() {
        assert_eq!(format_clock(0.0), "0:00");
        assert_eq!(format_clock(59.2), "1:00");
        assert_eq!(format_clock(125.0), "2:05");
        assert_eq!(format_clock(-4.0), "0:00");
        assert_eq!(format_clock(f32::NAN), "0:00");
    }

    #[test]
    fn every_feedback_label_is_printable_ascii() {
        use crate::game::ui_text::is_printable_ascii;
        let mut labels: Vec<String> = [
            PreTouchdownReadiness::PerfectAligned,
            PreTouchdownReadiness::Adjusting,
            PreTouchdownReadiness::DangerNoseBonk,
        ]
        .iter()
        .filter_map(|r| align_pill_content(*r))
        .map(|(l, _)| l.to_string())
        .collect();
        labels.extend((0..20).map(|r| ordinal_badge(r).to_string()));
        labels.push(format_perf(60.0, 16.6, 18.0));
        labels.push(format_clock(125.0));
        labels.push(GO_LABEL.to_string());
        labels.push(compact_free_run_badge(1));
        labels.push(compact_free_run_badge(9));
        let live = LiveStandings {
            player_rank: 2,
            total_racers: 4,
            ..Default::default()
        };
        labels.extend(race_card_text(&live));
        for label in labels {
            assert!(is_printable_ascii(&label), "{label:?}");
            assert!(label.is_ascii(), "{label:?}");
        }
        assert_eq!(PERFECT_ALIGN_LABEL, "SLOPE ALIGNED [PERFECT!]");
        assert_eq!(compact_free_run_badge(1), "1/9 BIOMES");
    }

    #[test]
    fn overlay_layout_avoids_fullscreen_and_hud_overlaps() {
        // PositionCard sits cleanly below the browser Fullscreen pill (~44px bottom).
        const { assert!(POSITION_CARD_TOP_PX >= 54.0) };
        // Banner floats cleanly below the compact top-left chip and stays narrow.
        const { assert!(BANNER_TOP_PX >= 64.0) };
        const { assert!(BANNER_MAX_WIDTH_PX <= 420.0) };
        // AlignPill sits cleanly above the bottom-left speedometer.
        assert_eq!(ALIGN_PILL_BOTTOM_PX, 184.0);
        assert_eq!(ALIGN_PILL_LEFT_PX, 20.0);
        // PerfPill stacks below PositionCard rather than colliding with bottom-right controls pill.
        const { assert!(PERF_PILL_TOP_PX > POSITION_CARD_TOP_PX + 60.0) };
    }

    #[test]
    fn free_run_banner_is_a_fallback_behind_touchdown_banners() {
        assert!(banner_content(None, None).is_none());
        let mut f = FreeRunState::default();
        assert!(banner_content(None, Some(&f)).is_none());
        f.trigger_banner(
            "NOW ENTERING: CITY DOWNTOWN",
            "NEW BIOME DISCOVERED (1/9)",
            3.2,
        );
        f.tick(1.0);
        let (h, d, a, rgb) = banner_content(None, Some(&f)).unwrap();
        assert_eq!(h, "NOW ENTERING: CITY DOWNTOWN");
        assert_eq!(d, "NEW BIOME DISCOVERED (1/9)");
        assert!((a - 1.0).abs() < 1e-6);
        assert_eq!(rgb, FREE_RUN_RGB);
        let mut touchdown = TouchdownFeedbackState::default();
        touchdown.on_rail_chain(3);
        if let Some(b) = touchdown.active_banner.as_ref() {
            let (h, _, _, _) = banner_content(Some(b), Some(&f)).unwrap();
            assert_eq!(h, b.headline);
        }
    }

    #[test]
    fn overlay_hidden_on_menu_and_results() {
        assert!(!overlay_visible_in(Some(&AppState::MainMenu)));
        assert!(!overlay_visible_in(Some(&AppState::Results)));
        assert!(overlay_visible_in(Some(&AppState::Countdown)));
        assert!(overlay_visible_in(None));
    }

    #[test]
    fn hidden_panels_stay_display_none_across_state_transitions() {
        let mut tracker = FramePerfTracker::default();
        tracker.fps = 60.0;
        tracker.avg_frame_ms = 16.6;
        tracker.p95_frame_ms = 18.0;
        let mut app = App::new();
        app.init_resource::<Time>()
            .insert_resource(State::new(AppState::MainMenu))
            .insert_resource(ButtonInput::<KeyCode>::default())
            .insert_resource(tracker)
            .add_plugins(FeedbackHudPlugin);
        app.world_mut().spawn((
            PlayerRacer,
            FlightAssistState::default(),
            TouchdownFeedbackState::default(),
        ));

        let panel_state = |world: &mut World| {
            let banner = world
                .query_filtered::<(&Node, &Visibility), With<BannerPanel>>()
                .single(world)
                .map(|(n, v)| (n.display, *v))
                .unwrap();
            let align = world
                .query_filtered::<(&Node, &Visibility), With<AlignPill>>()
                .single(world)
                .map(|(n, v)| (n.display, *v))
                .unwrap();
            let pos = world
                .query_filtered::<(&Node, &Visibility), With<PositionCard>>()
                .single(world)
                .map(|(n, v)| (n.display, *v))
                .unwrap();
            let countdown = world
                .query_filtered::<(&Node, &Visibility), With<CountdownPanel>>()
                .single(world)
                .map(|(n, v)| (n.display, *v))
                .unwrap();
            let perf = world
                .query_filtered::<(&Node, &Visibility), With<PerfPill>>()
                .single(world)
                .map(|(n, v)| (n.display, *v))
                .unwrap();
            (banner, align, pos, countdown, perf)
        };

        // Frame 1 on MainMenu: every panel starts Display::None + Visibility::Hidden.
        app.update();
        let (banner, align, pos, countdown, perf) = panel_state(app.world_mut());
        for state in [banner, align, pos, countdown, perf] {
            assert_eq!(state, (Display::None, Visibility::Hidden));
        }

        // Transition MainMenu -> Playing with no banner, AirborneHigh, F3 off:
        // AlignPill and PerfPill must stay completely collapsed (no stray empty rects).
        app.world_mut()
            .insert_resource(State::new(AppState::Playing));
        app.update();
        let (banner, align, pos, countdown, perf) = panel_state(app.world_mut());
        assert_eq!(banner, (Display::None, Visibility::Hidden));
        assert_eq!(align, (Display::None, Visibility::Hidden));
        assert_eq!(pos, (Display::None, Visibility::Hidden));
        assert_eq!(countdown, (Display::None, Visibility::Hidden));
        assert_eq!(perf, (Display::None, Visibility::Hidden));

        // Activate AlignPill + PerfPill -> both become Display::Flex + Visibility::Inherited.
        {
            let mut q = app
                .world_mut()
                .query_filtered::<&mut FlightAssistState, With<PlayerRacer>>();
            q.single_mut(app.world_mut()).unwrap().readiness =
                PreTouchdownReadiness::PerfectAligned;
        }
        app.world_mut()
            .resource_mut::<ButtonInput<KeyCode>>()
            .press(KeyCode::F3);
        app.update();
        app.world_mut()
            .resource_mut::<ButtonInput<KeyCode>>()
            .clear_just_pressed(KeyCode::F3);
        let (_, align, _, _, perf) = panel_state(app.world_mut());
        assert_eq!(align, (Display::Flex, Visibility::Inherited));
        assert_eq!(perf, (Display::Flex, Visibility::Inherited));

        // Transition Playing -> Results -> both collapse back to Display::None + Visibility::Hidden.
        app.world_mut()
            .insert_resource(State::new(AppState::Results));
        app.update();
        let (banner, align, pos, countdown, perf) = panel_state(app.world_mut());
        for state in [banner, align, pos, countdown, perf] {
            assert_eq!(state, (Display::None, Visibility::Hidden));
        }
    }
}
