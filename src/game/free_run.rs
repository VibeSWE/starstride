//! Free Run: an untimed, solo sandbox on the 1,600 m, 9-biome Mega Island.
//!
//! * `TAB` / `M` swaps machine on the fly (cycling all eight machines).
//! * `1`..`9` warps instantly to a biome hub ([`BIOME_WARP_HUBS`]).
//! * `R` respawns at the current biome's hub, keeping discoveries and stats.
//! * Crossing into a new biome pops a "NOW ENTERING" banner and records the
//!   discovery (`X/9`).
//!
//! The rules live in the pure [`FreeRunState`] (headless unit tested); the Bevy
//! systems below only feed it input and the player's position. Warps are
//! handed to `racer.rs` through [`FreeRunState::pending_warp`] so the full
//! racer reset logic stays in one place. Pure Bevy + math: WASM-safe.

use bevy::prelude::*;

use super::{
    app_state::{AppState, PendingSessionReset},
    menu::humanize_id,
    racer::PlayerRacer,
    schedule::StarstrideSet,
    ui_text::ascii_ui,
};
use crate::config::GameData;
use crate::mechanics::{
    flight::speed_kmh,
    juice::{AudioCue, AudioCueQueue},
};
use crate::physics::HoverKinematics;
use crate::world_interact::mega_terrain::{MegaBiome, MegaTerrainField, SKY_CITADEL_DECK_Y};

/// Number of explorable biomes (every [`MegaBiome`] except the open ocean).
pub const FREE_RUN_BIOME_COUNT: usize = 9;
/// Explorable biomes, indexed like [`FreeRunState::discovered_biomes`].
pub const FREE_RUN_BIOMES: [MegaBiome; FREE_RUN_BIOME_COUNT] = [
    MegaBiome::City,
    MegaBiome::Forest,
    MegaBiome::Volcano,
    MegaBiome::Western,
    MegaBiome::Harbor,
    MegaBiome::Glacier,
    MegaBiome::Meadows,
    MegaBiome::SkyCitadel,
    MegaBiome::Cavern,
];
/// Biome-arrival banner length.
pub const BIOME_BANNER_SECS: f32 = 3.2;
/// Machine-swap / respawn banner length.
pub const MACHINE_BANNER_SECS: f32 = 2.4;
/// A new biome must be held this long before it is announced (no flicker on
/// borders).
pub const BIOME_DWELL_SECS: f32 = 0.35;
/// Height above the surface at which warps place the rider.
pub const HUB_HOVER_CLEARANCE: f32 = 2.5;
/// Machine slots tracked by [`FreeRunState::machines_tested_mask`].
pub const MAX_TRACKED_MACHINES: usize = 8;

const BANNER_FADE_IN_SECS: f32 = 0.18;
const BANNER_FADE_OUT_SECS: f32 = 0.45;

/// Slot of `biome` in [`FREE_RUN_BIOMES`] (`None` for the ocean).
pub fn biome_slot(biome: MegaBiome) -> Option<usize> {
    FREE_RUN_BIOMES.iter().position(|b| *b == biome)
}

/// ASCII display name for a biome.
pub fn biome_label(biome: MegaBiome) -> String {
    ascii_ui(biome.display_name())
}

// ---------------------------------------------------------------------------
// Warp hubs
// ---------------------------------------------------------------------------

/// A safe, hand-picked arrival point inside one biome.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BiomeWarpHub {
    pub x: f32,
    pub z: f32,
    pub yaw_deg: f32,
    pub name: &'static str,
    pub tagline: &'static str,
    /// Arrive on the Floating Sky Citadel deck instead of the ground.
    pub is_sky_deck: bool,
    /// Biome the hub belongs to (the Cavern hub arrives on the corridor floor).
    pub biome: MegaBiome,
}

impl BiomeWarpHub {
    /// World-space arrival point (`HUB_HOVER_CLEARANCE` above the surface).
    pub fn spawn_position(&self) -> Vec3 {
        let y = if self.is_sky_deck || matches!(self.biome, MegaBiome::Volcano | MegaBiome::Glacier)
        {
            SKY_CITADEL_DECK_Y
        } else {
            0.
        };
        let surface = MegaTerrainField.height_at(Vec3::new(self.x, y, self.z));
        Vec3::new(self.x, surface + HUB_HOVER_CLEARANCE, self.z)
    }

    pub fn yaw_rad(&self) -> f32 {
        self.yaw_deg.to_radians()
    }
}

/// One warp hub per biome, bound to keys `1`..`9` in this order.
pub const BIOME_WARP_HUBS: [BiomeWarpHub; FREE_RUN_BIOME_COUNT] = [
    BiomeWarpHub {
        x: 0.0,
        z: 128.0,
        yaw_deg: 0.0,
        name: "Sunport Downtown Showroom",
        tagline: "8 machines on display",
        is_sky_deck: false,
        biome: MegaBiome::City,
    },
    BiomeWarpHub {
        x: -405.0,
        z: -320.0,
        yaw_deg: 35.0,
        name: "Whisperwood World Tree",
        tagline: "Canopy rails & waterfall glides",
        is_sky_deck: false,
        biome: MegaBiome::Forest,
    },
    BiomeWarpHub {
        x: 393.11,
        z: -331.24,
        yaw_deg: 121.53,
        name: "Magma Volcano Rim",
        tagline: "Thermal vents & caldera rails",
        is_sky_deck: false,
        biome: MegaBiome::Volcano,
    },
    BiomeWarpHub {
        x: -415.0,
        z: 305.0,
        yaw_deg: -65.0,
        name: "Redrock Canyon",
        tagline: "Mesa spirals & trestle coasters",
        is_sky_deck: false,
        biome: MegaBiome::Western,
    },
    BiomeWarpHub {
        x: 390.0,
        z: 340.0,
        yaw_deg: -128.0,
        name: "Grand Harbor Marina",
        tagline: "Boardwalk piers & suspension cables",
        is_sky_deck: false,
        biome: MegaBiome::Harbor,
    },
    BiomeWarpHub {
        x: 10.0,
        z: -561.0,
        yaw_deg: 180.0,
        name: "Frostpeak Ski-Jump",
        tagline: "Glacier crest & chairlift rails",
        is_sky_deck: false,
        biome: MegaBiome::Glacier,
    },
    BiomeWarpHub {
        // West of the Downtown Cannon barrel and clear of its launch trigger.
        x: -16.0,
        z: 495.0,
        yaw_deg: 0.0,
        name: "Windmill Meadows",
        tagline: "Clover loops & rolling hills",
        is_sky_deck: false,
        biome: MegaBiome::Meadows,
    },
    // South metro portal inside the rendered Cavern corridor, facing North
    // (`-Z`) toward the Turbo Bunker garage at (0, 9.155, -280).
    BiomeWarpHub {
        x: 0.0,
        z: -260.0,
        yaw_deg: 0.0,
        name: "Crystal Cavern",
        tagline: "Underground express tunnels",
        is_sky_deck: false,
        biome: MegaBiome::Cavern,
    },
    BiomeWarpHub {
        x: 0.0,
        z: -90.0,
        yaw_deg: 180.0,
        name: "Floating Sky Citadel",
        tagline: "Halo rails high above the island",
        is_sky_deck: true,
        biome: MegaBiome::SkyCitadel,
    },
];

/// Hub index for a biome (falls back to the Showroom hub).
pub fn hub_index_for_biome(biome: MegaBiome) -> usize {
    BIOME_WARP_HUBS
        .iter()
        .position(|h| h.biome == biome)
        .unwrap_or(0)
}

/// Hub index bound to a number key (`1`..`9`, top row or numpad).
pub fn warp_hub_for_key(key: KeyCode) -> Option<usize> {
    const KEYS: [(KeyCode, KeyCode); FREE_RUN_BIOME_COUNT] = [
        (KeyCode::Digit1, KeyCode::Numpad1),
        (KeyCode::Digit2, KeyCode::Numpad2),
        (KeyCode::Digit3, KeyCode::Numpad3),
        (KeyCode::Digit4, KeyCode::Numpad4),
        (KeyCode::Digit5, KeyCode::Numpad5),
        (KeyCode::Digit6, KeyCode::Numpad6),
        (KeyCode::Digit7, KeyCode::Numpad7),
        (KeyCode::Digit8, KeyCode::Numpad8),
        (KeyCode::Digit9, KeyCode::Numpad9),
    ];
    KEYS.iter().position(|(a, b)| *a == key || *b == key)
}

// ---------------------------------------------------------------------------
// Pure state
// ---------------------------------------------------------------------------

/// A teleport requested by Free Run, applied to the player by `racer.rs`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FreeRunWarp {
    pub position: Vec3,
    pub yaw_rad: f32,
}

/// Outcome of a committed biome change.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BiomeArrival {
    pub biome: MegaBiome,
    pub newly_discovered: bool,
}

/// Free Run session progress, banners and pending warp.
#[derive(Resource, Debug, Clone)]
pub struct FreeRunState {
    /// Indexed like [`FREE_RUN_BIOMES`].
    pub discovered_biomes: [bool; FREE_RUN_BIOME_COUNT],
    pub current_biome: MegaBiome,
    /// False until the first biome sample of the session is committed.
    pub has_location: bool,
    pub current_hub: usize,
    pub biome_banner_timer: f32,
    pub biome_banner_duration: f32,
    pub biome_banner_title: String,
    pub biome_banner_detail: String,
    pub session_elapsed_secs: f32,
    pub peak_speed_kmh: f32,
    pub max_altitude_m: f32,
    pub machines_tested_mask: u8,
    pub warps_used: u32,
    pub pending_warp: Option<FreeRunWarp>,
    candidate_biome: Option<MegaBiome>,
    candidate_secs: f32,
}

impl Default for FreeRunState {
    fn default() -> Self {
        Self {
            discovered_biomes: [false; FREE_RUN_BIOME_COUNT],
            current_biome: MegaBiome::City,
            has_location: false,
            current_hub: 0,
            biome_banner_timer: 0.0,
            biome_banner_duration: 0.0,
            biome_banner_title: String::new(),
            biome_banner_detail: String::new(),
            session_elapsed_secs: 0.0,
            peak_speed_kmh: 0.0,
            max_altitude_m: 0.0,
            machines_tested_mask: 0,
            warps_used: 0,
            pending_warp: None,
            candidate_biome: None,
            candidate_secs: 0.0,
        }
    }
}

impl FreeRunState {
    pub fn discovered_count(&self) -> usize {
        self.discovered_biomes.iter().filter(|d| **d).count()
    }

    pub fn is_discovered(&self, biome: MegaBiome) -> bool {
        biome_slot(biome).is_some_and(|i| self.discovered_biomes[i])
    }

    /// Records `biome`; returns `true` only on its first discovery.
    pub fn mark_biome(&mut self, biome: MegaBiome) -> bool {
        match biome_slot(biome) {
            Some(i) if !self.discovered_biomes[i] => {
                self.discovered_biomes[i] = true;
                true
            }
            _ => false,
        }
    }

    pub fn mark_machine(&mut self, index: usize) {
        if index < MAX_TRACKED_MACHINES {
            self.machines_tested_mask |= 1 << index;
        }
    }

    pub fn machines_tested_count(&self) -> u32 {
        self.machines_tested_mask.count_ones()
    }

    /// Shows a banner (text is forced to printable ASCII).
    pub fn trigger_banner(&mut self, title: &str, detail: &str, duration: f32) {
        self.biome_banner_title = ascii_ui(title);
        self.biome_banner_detail = ascii_ui(detail);
        let duration = if duration.is_finite() {
            duration.max(0.0)
        } else {
            0.0
        };
        self.biome_banner_timer = duration;
        self.biome_banner_duration = duration;
    }

    pub fn banner_active(&self) -> bool {
        self.biome_banner_timer > 0.0 && !self.biome_banner_title.is_empty()
    }

    /// Fade-in / hold / fade-out opacity of the banner in `[0, 1]`.
    pub fn banner_alpha(&self) -> f32 {
        if !self.banner_active() {
            return 0.0;
        }
        let shown = (self.biome_banner_duration - self.biome_banner_timer).max(0.0);
        let fade_in = (shown / BANNER_FADE_IN_SECS).min(1.0);
        let fade_out = (self.biome_banner_timer / BANNER_FADE_OUT_SECS).min(1.0);
        fade_in.min(fade_out).clamp(0.0, 1.0)
    }

    /// Advances the session clock and banner timer.
    pub fn tick(&mut self, dt: f32) {
        let dt = if dt.is_finite() { dt.max(0.0) } else { 0.0 };
        self.session_elapsed_secs += dt;
        self.biome_banner_timer = (self.biome_banner_timer - dt).max(0.0);
    }

    /// Tracks peak speed and highest altitude.
    pub fn record_motion(&mut self, speed_kmh: f32, altitude_m: f32) {
        if speed_kmh.is_finite() {
            self.peak_speed_kmh = self.peak_speed_kmh.max(speed_kmh);
        }
        if altitude_m.is_finite() {
            self.max_altitude_m = self.max_altitude_m.max(altitude_m);
        }
    }

    fn commit_biome(&mut self, biome: MegaBiome) -> BiomeArrival {
        self.current_biome = biome;
        self.has_location = true;
        self.candidate_biome = None;
        self.candidate_secs = 0.0;
        let newly_discovered = self.mark_biome(biome);
        let (title, detail) = biome_banner_text(biome, self.discovered_count(), newly_discovered);
        self.trigger_banner(&title, &detail, BIOME_BANNER_SECS);
        BiomeArrival {
            biome,
            newly_discovered,
        }
    }

    /// Feeds the biome under the rider. A change is committed (and announced)
    /// after it has been held for [`BIOME_DWELL_SECS`]; the very first sample
    /// of a session commits immediately. The open ocean never counts.
    pub fn observe_biome(&mut self, biome: MegaBiome, dt: f32) -> Option<BiomeArrival> {
        if biome_slot(biome).is_none() {
            self.candidate_biome = None;
            self.candidate_secs = 0.0;
            return None;
        }
        if !self.has_location {
            return Some(self.commit_biome(biome));
        }
        if biome == self.current_biome {
            self.candidate_biome = None;
            self.candidate_secs = 0.0;
            return None;
        }
        let dt = if dt.is_finite() { dt.max(0.0) } else { 0.0 };
        if self.candidate_biome == Some(biome) {
            self.candidate_secs += dt;
        } else {
            self.candidate_biome = Some(biome);
            self.candidate_secs = dt;
        }
        (self.candidate_secs >= BIOME_DWELL_SECS).then(|| self.commit_biome(biome))
    }

    /// Queues a warp to hub `index` and announces it. Returns the arrival
    /// (with discovery info), or `None` for an out-of-range index.
    pub fn begin_warp(&mut self, index: usize) -> Option<BiomeArrival> {
        let hub = BIOME_WARP_HUBS.get(index)?;
        self.current_hub = index;
        self.warps_used = self.warps_used.saturating_add(1);
        self.pending_warp = Some(FreeRunWarp {
            position: hub.spawn_position(),
            yaw_rad: hub.yaw_rad(),
        });
        self.current_biome = hub.biome;
        self.has_location = true;
        self.candidate_biome = None;
        self.candidate_secs = 0.0;
        let newly_discovered = self.mark_biome(hub.biome);
        let (title, detail) = warp_banner_text(hub, self.discovered_count(), newly_discovered);
        self.trigger_banner(&title, &detail, BIOME_BANNER_SECS);
        Some(BiomeArrival {
            biome: hub.biome,
            newly_discovered,
        })
    }

    /// Queues a respawn at the current biome's hub; discoveries and stats stay.
    pub fn begin_respawn(&mut self) -> FreeRunWarp {
        let index = if self.has_location {
            hub_index_for_biome(self.current_biome)
        } else {
            self.current_hub
        };
        let hub = &BIOME_WARP_HUBS[index.min(FREE_RUN_BIOME_COUNT - 1)];
        self.current_hub = index;
        let warp = FreeRunWarp {
            position: hub.spawn_position(),
            yaw_rad: hub.yaw_rad(),
        };
        self.pending_warp = Some(warp);
        self.trigger_banner(
            &format!("RESPAWN: {}", hub.name.to_uppercase()),
            &format!(
                "BIOMES EXPLORED: {}/{}  |  STATS KEPT",
                self.discovered_count(),
                FREE_RUN_BIOME_COUNT
            ),
            MACHINE_BANNER_SECS,
        );
        warp
    }
}

// ---------------------------------------------------------------------------
// Pure label helpers (all printable ASCII)
// ---------------------------------------------------------------------------

/// `("NOW ENTERING: <BIOME>", "NEW BIOME DISCOVERED (X/9)" | "BIOMES EXPLORED: X/9")`.
pub fn biome_banner_text(
    biome: MegaBiome,
    discovered: usize,
    newly_discovered: bool,
) -> (String, String) {
    let title = format!("NOW ENTERING: {}", biome_label(biome).to_uppercase());
    let detail = if newly_discovered {
        format!("NEW BIOME DISCOVERED ({discovered}/{FREE_RUN_BIOME_COUNT})")
    } else {
        format!("BIOMES EXPLORED: {discovered}/{FREE_RUN_BIOME_COUNT}")
    };
    (title, detail)
}

/// Warp arrival banner for `hub`.
pub fn warp_banner_text(
    hub: &BiomeWarpHub,
    discovered: usize,
    newly_discovered: bool,
) -> (String, String) {
    let title = format!("NOW ENTERING: {}", ascii_ui(hub.name).to_uppercase());
    let progress = if newly_discovered {
        format!("NEW BIOME DISCOVERED ({discovered}/{FREE_RUN_BIOME_COUNT})")
    } else {
        format!("BIOMES EXPLORED: {discovered}/{FREE_RUN_BIOME_COUNT}")
    };
    (title, format!("{}  |  {progress}", ascii_ui(hub.tagline)))
}

/// Ride name and archetype, independent of input device.
pub fn machine_banner_text(name: &str, archetype: &str) -> (String, String) {
    (
        format!("MACHINE: {}", ascii_ui(name).to_uppercase()),
        ascii_ui(&humanize_id(archetype)).to_uppercase(),
    )
}

/// Top-left HUD status line for Free Run.
pub fn free_run_hud_status(biome: MegaBiome, discovered: usize) -> String {
    format!(
        "FREE RUN  |  Zone: {}  |  Biomes {discovered}/{FREE_RUN_BIOME_COUNT}  |  TAB Swap  |  1-9 Warp  |  R Respawn",
        biome_label(biome)
    )
}

/// Top-right badge replacing the race position card in Free Run.
pub fn free_run_badge_text(discovered: usize) -> String {
    format!("FREE RUN | {discovered}/{FREE_RUN_BIOME_COUNT} BIOMES")
}

/// Cycles to the next machine, records it and shows the swap banner.
/// Returns the new machine index.
pub fn swap_to_next_machine(data: &mut GameData, state: &mut FreeRunState) -> usize {
    data.cycle_machine();
    record_swap(data, state)
}

pub(super) fn record_swap(data: &GameData, state: &mut FreeRunState) -> usize {
    let index = data.active_machine_index;
    state.mark_machine(index);
    let machine = data.active_machine();
    let (title, detail) = machine_banner_text(&machine.name, &machine.archetype);
    state.trigger_banner(&title, &detail, MACHINE_BANNER_SECS);
    index
}

// ---------------------------------------------------------------------------
// Bevy wiring
// ---------------------------------------------------------------------------

/// Run condition: the active track is a Free Run track.
pub fn free_run_active(data: Option<Res<GameData>>) -> bool {
    data.is_some_and(|d| {
        d.tracks
            .get(d.active_track_index)
            .is_some_and(|t| t.mode.is_free_run())
    })
}

pub struct FreeRunPlugin;

impl Plugin for FreeRunPlugin {
    fn build(&self, app: &mut App) {
        app.init_resource::<FreeRunState>()
            .add_systems(
                Update,
                reset_free_run_on_session.in_set(StarstrideSet::WorldSync),
            )
            .add_systems(
                Update,
                free_run_controls
                    .run_if(in_state(AppState::Playing))
                    .run_if(free_run_active)
                    .in_set(StarstrideSet::Input),
            )
            .add_systems(
                Update,
                track_free_run_discovery
                    .run_if(in_state(AppState::Playing))
                    .run_if(free_run_active)
                    .in_set(StarstrideSet::Feedback),
            );
    }
}

/// Clears Free Run progress on every session reset or track switch.
fn reset_free_run_on_session(
    data: Res<GameData>,
    pending: Option<Res<PendingSessionReset>>,
    mut state: ResMut<FreeRunState>,
    mut previous_track: Local<Option<usize>>,
) {
    let track_changed = *previous_track != Some(data.active_track_index);
    *previous_track = Some(data.active_track_index);
    let requested = pending.is_some_and(|p| p.requested);
    if !track_changed && !requested {
        return;
    }
    *state = FreeRunState::default();
    if data.active_track().mode.is_free_run() {
        state.mark_machine(data.active_machine_index);
    }
}

/// `TAB`/`M` machine swap, `1`..`9` biome warps and `R` respawn.
pub fn free_run_controls(
    keys: Res<ButtonInput<KeyCode>>,
    mut data: ResMut<GameData>,
    mut state: ResMut<FreeRunState>,
    mut audio: Option<ResMut<AudioCueQueue>>,
) {
    let mut push = |cue: AudioCue| {
        if let Some(q) = audio.as_deref_mut() {
            q.push(cue);
        }
    };
    if keys.any_just_pressed([KeyCode::Tab, KeyCode::KeyM]) {
        swap_to_next_machine(&mut data, &mut state);
        push(AudioCue::MachineSwap);
    }
    if let Some(index) = keys.get_just_pressed().find_map(|k| warp_hub_for_key(*k)) {
        if let Some(arrival) = state.begin_warp(index) {
            push(AudioCue::SkyRingPass);
            if arrival.newly_discovered {
                push(AudioCue::SwitchChime);
            }
        }
    } else if keys.just_pressed(KeyCode::KeyR) {
        state.begin_respawn();
        push(AudioCue::SkyRingPass);
    }
}

/// Samples the biome under the player every frame and records stats.
fn track_free_run_discovery(
    time: Res<Time>,
    mega: Option<Res<MegaTerrainField>>,
    data: Res<GameData>,
    mut state: ResMut<FreeRunState>,
    mut audio: Option<ResMut<AudioCueQueue>>,
    player: Query<&HoverKinematics, With<PlayerRacer>>,
) {
    let dt = time.delta_secs().clamp(0.0, 0.1);
    state.tick(dt);
    state.mark_machine(data.active_machine_index);
    let Ok(kin) = player.single() else {
        return;
    };
    state.record_motion(speed_kmh(kin.forward_speed.abs()), kin.position.y);
    // A queued warp has not been applied yet; sampling now would announce
    // the biome being left.
    if state.pending_warp.is_some() {
        return;
    }
    let field = mega.as_deref().cloned().unwrap_or_default();
    let biome = field.sample(kin.position).biome;
    if let Some(arrival) = state.observe_biome(biome, dt)
        && arrival.newly_discovered
        && let Some(q) = audio.as_deref_mut()
    {
        q.push(AudioCue::SwitchChime);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::ui_text::is_printable_ascii;
    use crate::world_interact::mega_obstacles::{
        build_mega_island_obstacles, point_clears_obstacles,
    };

    #[test]
    fn biome_slots_cover_all_land_biomes_once() {
        for (i, biome) in FREE_RUN_BIOMES.iter().enumerate() {
            assert_eq!(biome_slot(*biome), Some(i));
        }
        assert_eq!(biome_slot(MegaBiome::Ocean), None);
        for biome in MegaBiome::ALL {
            assert_eq!(biome_slot(biome).is_some(), biome != MegaBiome::Ocean);
        }
    }

    #[test]
    fn warp_hubs_cover_every_biome_with_unique_names() {
        for biome in FREE_RUN_BIOMES {
            assert_eq!(
                BIOME_WARP_HUBS.iter().filter(|h| h.biome == biome).count(),
                1,
                "{biome:?}"
            );
        }
        let names: std::collections::HashSet<_> = BIOME_WARP_HUBS.iter().map(|h| h.name).collect();
        assert_eq!(names.len(), FREE_RUN_BIOME_COUNT);
        assert_eq!(BIOME_WARP_HUBS[8].biome, MegaBiome::SkyCitadel);
        assert!(BIOME_WARP_HUBS[8].is_sky_deck);
        assert!(
            (BIOME_WARP_HUBS[8].spawn_position().y - (168.36 + HUB_HOVER_CLEARANCE)).abs() < 1e-4
        );
    }

    /// Every hub lands in its own biome, above water, hovering just over the
    /// surface it samples, and clear of every Mega Island collider.
    #[test]
    fn every_warp_hub_is_safe_on_the_mega_terrain() {
        let field = MegaTerrainField;
        let obstacles = build_mega_island_obstacles();
        for hub in &BIOME_WARP_HUBS {
            let pos = hub.spawn_position();
            assert!(pos.is_finite(), "{}", hub.name);
            let s = field.sample(pos);
            assert_eq!(s.biome, hub.biome, "{} sampled {:?}", hub.name, s.biome);
            assert_ne!(s.biome, MegaBiome::Ocean, "{} is offshore", hub.name);
            let gap = pos.y - s.height;
            assert!(
                (HUB_HOVER_CLEARANCE - 0.01..=HUB_HOVER_CLEARANCE + 0.01).contains(&gap),
                "{}: {gap} m above surface",
                hub.name
            );
            if !hub.is_sky_deck && hub.biome != MegaBiome::Cavern {
                assert!(
                    s.height >= 0.0,
                    "{} is underwater ({} m)",
                    hub.name,
                    s.height
                );
            }
            assert!(
                point_clears_obstacles(pos, 2.5, &obstacles),
                "{} spawns inside a collider",
                hub.name
            );
            assert!(Vec2::new(pos.x, pos.z).length() < 760.0, "{}", hub.name);
        }
    }

    /// Key `8` lands on the real Cavern corridor floor inside `cavern.glb`
    /// (y = 2.12 .. 38.84 m), never in the void below the island.
    #[test]
    fn crystal_cavern_warp_lands_inside_the_rendered_cavern() {
        let index = warp_hub_for_key(KeyCode::Digit8).unwrap();
        let hub = &BIOME_WARP_HUBS[index];
        assert_eq!(hub.biome, MegaBiome::Cavern);
        let pos = hub.spawn_position();
        let s = MegaTerrainField.sample(pos);
        assert_eq!(s.biome, MegaBiome::Cavern);
        assert!(pos.y > 5.0 && pos.y < 38.84, "Cavern warp at y = {}", pos.y);
        assert!((s.height - 8.80).abs() < 0.01);

        // Faces North toward the Turbo Bunker garage.
        let forward = Quat::from_rotation_y(hub.yaw_rad()) * Vec3::NEG_Z;
        let to_bunker = (Vec3::new(0.0, 9.155, -280.0) - pos)
            .with_y(0.0)
            .normalize();
        assert!(forward.dot(to_bunker) > 0.95, "{forward} vs {to_bunker}");

        // Clear of all 37 mesh-extracted Cavern colliders.
        let cavern: Vec<_> = build_mega_island_obstacles()
            .into_iter()
            .filter(|o| o.id.starts_with("cavern_"))
            .collect();
        assert_eq!(cavern.len(), 37);
        assert!(point_clears_obstacles(pos, 2.5, &cavern));
    }

    #[test]
    fn number_keys_map_to_hubs() {
        assert_eq!(warp_hub_for_key(KeyCode::Digit1), Some(0));
        assert_eq!(warp_hub_for_key(KeyCode::Digit9), Some(8));
        assert_eq!(warp_hub_for_key(KeyCode::Numpad5), Some(4));
        assert_eq!(warp_hub_for_key(KeyCode::Digit0), None);
        assert_eq!(warp_hub_for_key(KeyCode::KeyR), None);
    }

    #[test]
    fn discovery_counts_and_machine_mask() {
        let mut s = FreeRunState::default();
        assert_eq!(s.discovered_count(), 0);
        assert!(s.mark_biome(MegaBiome::City));
        assert!(!s.mark_biome(MegaBiome::City));
        assert!(!s.mark_biome(MegaBiome::Ocean));
        assert!(s.mark_biome(MegaBiome::Cavern));
        assert_eq!(s.discovered_count(), 2);
        assert!(s.is_discovered(MegaBiome::Cavern));
        for i in [0, 3, 3, 7, 8, 99] {
            s.mark_machine(i);
        }
        assert_eq!(s.machines_tested_count(), 3);
    }

    #[test]
    fn first_sample_commits_then_changes_need_dwell() {
        let mut s = FreeRunState::default();
        let first = s.observe_biome(MegaBiome::City, 0.016).unwrap();
        assert!(first.newly_discovered);
        assert!(s.banner_active());
        assert_eq!(s.biome_banner_title, "NOW ENTERING: CITY DOWNTOWN");
        assert_eq!(s.biome_banner_detail, "NEW BIOME DISCOVERED (1/9)");
        assert!(s.observe_biome(MegaBiome::City, 0.016).is_none());
        // A brief border flicker is ignored.
        assert!(s.observe_biome(MegaBiome::Forest, 0.1).is_none());
        assert!(s.observe_biome(MegaBiome::City, 0.1).is_none());
        assert!(s.observe_biome(MegaBiome::Forest, 0.2).is_none());
        let arrival = s.observe_biome(MegaBiome::Forest, 0.2).unwrap();
        assert_eq!(arrival.biome, MegaBiome::Forest);
        assert_eq!(s.current_biome, MegaBiome::Forest);
        assert_eq!(s.biome_banner_detail, "NEW BIOME DISCOVERED (2/9)");
        // Returning to a known biome is announced without a new discovery.
        s.observe_biome(MegaBiome::City, 0.2);
        let back = s.observe_biome(MegaBiome::City, 0.2).unwrap();
        assert!(!back.newly_discovered);
        assert_eq!(s.biome_banner_detail, "BIOMES EXPLORED: 2/9");
        // Ocean never changes the zone.
        assert!(s.observe_biome(MegaBiome::Ocean, 5.0).is_none());
        assert_eq!(s.current_biome, MegaBiome::City);
    }

    #[test]
    fn banner_fades_in_holds_and_expires() {
        let mut s = FreeRunState::default();
        assert_eq!(s.banner_alpha(), 0.0);
        s.trigger_banner("HELLO \u{2014} WORLD", "x", 3.2);
        assert_eq!(s.biome_banner_title, "HELLO - WORLD");
        assert!(s.banner_alpha() < 0.01);
        s.tick(1.0);
        assert!((s.banner_alpha() - 1.0).abs() < 1e-6);
        s.tick(2.0);
        assert!(s.banner_alpha() > 0.0 && s.banner_alpha() < 1.0);
        s.tick(1.0);
        assert!(!s.banner_active());
        assert_eq!(s.banner_alpha(), 0.0);
        assert!((s.session_elapsed_secs - 4.0).abs() < 1e-5);
        s.tick(f32::NAN);
        assert!(s.session_elapsed_secs.is_finite());
    }

    #[test]
    fn warp_and_respawn_queue_teleports_and_keep_progress() {
        let mut s = FreeRunState::default();
        s.observe_biome(MegaBiome::City, 0.016);
        let arrival = s.begin_warp(8).unwrap();
        assert!(arrival.newly_discovered);
        let warp = s.pending_warp.take().unwrap();
        assert_eq!(warp.position, BIOME_WARP_HUBS[8].spawn_position());
        assert_eq!(s.current_biome, MegaBiome::SkyCitadel);
        assert_eq!(s.discovered_count(), 2);
        assert_eq!(s.warps_used, 1);
        assert!(s.biome_banner_title.contains("FLOATING SKY CITADEL"));
        assert!(s.begin_warp(9).is_none());

        s.record_motion(180.0, 170.0);
        let respawn = s.begin_respawn();
        assert_eq!(respawn.position, BIOME_WARP_HUBS[8].spawn_position());
        assert_eq!(s.discovered_count(), 2);
        assert_eq!(s.peak_speed_kmh, 180.0);
        assert_eq!(s.max_altitude_m, 170.0);
        assert!(s.biome_banner_title.starts_with("RESPAWN"));
    }

    #[test]
    fn machine_swap_cycles_all_machines_and_marks_them() {
        let mut data = GameData::load_embedded();
        let mut s = FreeRunState::default();
        let count = data.machines.len();
        let mut seen = std::collections::HashSet::new();
        for _ in 0..count {
            seen.insert(swap_to_next_machine(&mut data, &mut s));
        }
        assert_eq!(seen.len(), count);
        assert_eq!(s.machines_tested_count() as usize, count.min(8));
        assert!(s.biome_banner_title.starts_with("MACHINE: "));
        assert!(!s.biome_banner_detail.is_empty());
        assert!(!s.biome_banner_detail.contains("TAB"));
    }

    #[test]
    fn every_free_run_label_is_printable_ascii() {
        let mut labels = vec![free_run_badge_text(3)];
        for biome in MegaBiome::ALL {
            labels.push(biome_label(biome));
            labels.push(free_run_hud_status(biome, 4));
            let (a, b) = biome_banner_text(biome, 4, true);
            labels.extend([a, b]);
            let (a, b) = biome_banner_text(biome, 4, false);
            labels.extend([a, b]);
        }
        for hub in &BIOME_WARP_HUBS {
            let (a, b) = warp_banner_text(hub, 9, false);
            labels.extend([a, b]);
        }
        let data = GameData::load_embedded();
        for m in &data.machines {
            let (a, b) = machine_banner_text(&m.name, &m.archetype);
            labels.extend([a, b]);
        }
        let mut s = FreeRunState::default();
        s.begin_respawn();
        labels.push(s.biome_banner_title.clone());
        labels.push(s.biome_banner_detail.clone());
        for label in labels {
            assert!(is_printable_ascii(&label), "{label:?}");
            assert!(label.is_ascii());
        }
        assert_eq!(free_run_badge_text(3), "FREE RUN | 3/9 BIOMES");
    }

    #[test]
    fn free_run_track_is_optional_and_never_panics() {
        let mut data = GameData::load_embedded();
        assert!(!free_run_active(None));
        if let Some(i) = data.tracks.iter().position(|t| t.mode.is_free_run()) {
            data.active_track_index = i;
            let track = data.active_track();
            assert!(track.mode.is_open_world());
        }
    }
}
