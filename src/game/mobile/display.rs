//! Feed the phone UI from the authoritative race, menu and results state.
//! The static selection and result data never travel with a speed update.
use bevy::prelude::*;
use serde::Serialize;
use serde_json::json;

use super::{Navigation, browser};
use crate::{
    config::{GameData, TrackMode},
    game::{
        app_state::{AppState, CountdownTimer, MatchSummary},
        audio_bus::AudioBusConfig,
        feedback_hud::{banner_content, compact_free_run_badge, race_card_text, stadium_card_text},
        free_run::{BIOME_WARP_HUBS, FreeRunState, biome_label},
        garage::{Nearby, Session},
        hud::format_compact_hud,
        menu::{humanize_id, mode_badge, start_label},
        racer::PlayerRacer,
        rivals::LiveStandings,
        stadium::StadiumScoreboard,
    },
    items::CollectedPatches,
    mechanics::{
        abilities::AbilityRuntime,
        city_trial::CityTrialMatch,
        combat::QuickSpinState,
        flight::{FlightState, FlightStatus, speed_kmh},
        flight_assist::{FlightAssistState, PreTouchdownReadiness},
        racing::RaceProgress,
        rails::RailGrindState,
        touchdown_feedback::TouchdownFeedbackState,
    },
    physics::HoverKinematics,
};

#[derive(PartialEq)]
pub(super) struct Selection {
    state: AppState,
    track: usize,
    rider: usize,
    machine: usize,
    muted: bool,
    loading: bool,
    stadium: bool,
    garage: Option<Session>,
}

#[allow(clippy::too_many_arguments)]
pub(super) fn screen(
    nav: Res<Navigation>,
    garage: Res<Session>,
    state: Res<State<AppState>>,
    data: Res<GameData>,
    summary: Res<MatchSummary>,
    sound: Res<AudioBusConfig>,
    board: Res<StadiumScoreboard>,
    free: Res<FreeRunState>,
    mut previous: Local<Option<Selection>>,
) {
    let selection = Selection {
        state: *state.get(),
        track: data.active_track_index,
        rider: data.active_character_index,
        machine: data.active_machine_index,
        muted: sound.muted,
        loading: nav.waiting.is_some(),
        stadium: board.active,
        garage: (*state.get() == AppState::Garage).then_some(*garage),
    };
    if previous.as_ref() == Some(&selection) {
        return;
    }
    let track = data.active_track();
    let rider = data.active_character();
    let machine = data.active_machine();
    let results = (selection.state == AppState::Results).then_some(&*summary);
    let hubs = (selection.state == AppState::Paused && track.mode.is_free_run())
        .then(|| BIOME_WARP_HUBS.map(|h| (h.name, free.is_discovered(h.biome))));
    let showroom = selection.garage.map(|session| {
        json!({
            "choice": session.choice,
            "equipped": data.active_machine_index,
            "offer": session.offer.map(|s| s.index),
            "rides": data.machines.iter().map(|ride| json!({
                "id": ride.id,
                "name": ride.name,
                "class": humanize_id(&ride.archetype),
                "tagline": ride.tagline,
                "ratings": ride.stats_rating,
            })).collect::<Vec<_>>(),
        })
    });
    browser::show(
        &json!({
            "screen": selection.state,
            "mode": track.mode,
            "label": mode_badge(track.mode),
            "start": start_label(track.mode),
            "track": track.name,
            "rider": rider.name,
            "signature": humanize_id(&rider.signature_ability),
            "machine": machine.name,
            "ratings": machine.stats_rating,
            "muted": sound.muted,
            "loading": selection.loading,
            "stadium": board.active,
            "garage": showroom,
            "hubs": hubs,
            "results": results,
        })
        .to_string(),
    );
    *previous = Some(selection);
}

#[derive(Serialize)]
struct Instruments<'a> {
    primary: String,
    secondary: Option<String>,
    badge: Option<String>,
    speed: u32,
    charge: f32,
    glide: f32,
    airborne: bool,
    status: &'static str,
    countdown: Option<&'static str>,
    banner: Option<(&'a str, &'a str, f32, [f32; 3])>,
    landing: &'static str,
    spin: bool,
    special: f32,
    item: Option<&'a str>,
    cooldown: f32,
    parked: Option<&'a str>,
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
pub(super) fn telemetry(
    time: Res<Time>,
    state: Res<State<AppState>>,
    data: Res<GameData>,
    timer: Res<CountdownTimer>,
    live: Res<LiveStandings>,
    city: Res<CityTrialMatch>,
    nearby: Res<Nearby>,
    free: Res<FreeRunState>,
    stadium: Res<StadiumScoreboard>,
    player: Single<
        (
            &HoverKinematics,
            &RaceProgress,
            &CollectedPatches,
            &FlightState,
            &FlightAssistState,
            &RailGrindState,
            &QuickSpinState,
            &AbilityRuntime,
            &TouchdownFeedbackState,
        ),
        With<PlayerRacer>,
    >,
    mut elapsed: Local<f32>,
) {
    if !matches!(state.get(), AppState::Playing | AppState::Countdown) {
        return;
    }
    // Steering, pressed states and joystick motion run independently at
    // input frequency. Text changes and cooldowns need only 20 updates/s.
    *elapsed += time.delta_secs();
    if *elapsed < 0.05 && !state.is_changed() {
        return;
    }
    *elapsed %= 0.05;
    let (kin, race, patches, flight, assist, rail, spin, abilities, feedback) = *player;
    let mode = data.active_track().mode;
    let zone = match mode {
        TrackMode::FreeRun => biome_label(free.current_biome),
        TrackMode::CityTrial => city.current_biome_label.clone(),
        TrackMode::AirRide => String::new(),
    };
    let lines = format_compact_hud(
        mode,
        race.current_lap,
        race.total_laps,
        race.elapsed_secs,
        &city.formatted_clock(),
        &zone,
        city.active_event.as_ref().map(|ev| ev.kind.title()),
        &data.active_machine().name,
        patches.count,
    );
    let (primary, secondary, badge) = if stadium.active {
        let board = stadium_card_text(&stadium);
        let (_, score) = board.split_once('\n').unwrap_or_default();
        (
            stadium.event_title.to_string(),
            Some(stadium.objective_hint.to_string()),
            Some(score.to_string()),
        )
    } else {
        let rank = match mode {
            TrackMode::FreeRun => Some(compact_free_run_badge(free.discovered_count())),
            // A replay can still have the previous podium until the first tick.
            TrackMode::AirRide if *state.get() == AppState::Countdown => None,
            TrackMode::AirRide => race_card_text(&live),
            TrackMode::CityTrial => None,
        };
        (lines.primary, lines.secondary, rank)
    };
    let airborne = !kin.grounded && !rail.is_grinding();
    let status = if rail.is_grinding() {
        "Grind"
    } else if spin.is_spinning() {
        "Spin"
    } else if airborne {
        match flight.status {
            FlightStatus::Stalled => "Stall",
            FlightStatus::LowLift => "Low lift",
            _ => "Glide",
        }
    } else if kin.boost_flash > 0.06 {
        "Boost"
    } else {
        ""
    };
    let landing = match assist.readiness {
        PreTouchdownReadiness::AirborneHigh => "",
        PreTouchdownReadiness::PerfectAligned => "Perfect angle",
        PreTouchdownReadiness::Adjusting => "Hold to level",
        PreTouchdownReadiness::DangerNoseBonk => "Pull up!",
    };
    let view = Instruments {
        primary,
        secondary,
        badge,
        speed: speed_kmh(kin.forward_speed.abs()).round() as u32,
        charge: kin.charge,
        glide: flight.glide_energy,
        airborne,
        status,
        landing,
        countdown: (*state.get() == AppState::Countdown).then(|| timer.current_cue_label()),
        banner: banner_content(
            feedback.active_banner.as_ref(),
            mode.is_free_run().then_some(&*free),
        ),
        spin: spin.is_ready(),
        special: abilities.signature_cooldown,
        item: patches.ability.as_deref(),
        cooldown: abilities.cooldown_remaining,
        parked: nearby.0.map(|slot| data.machines[slot.index].name.as_str()),
    };
    if let Ok(text) = serde_json::to_string(&view) {
        browser::show(&text);
    }
}
