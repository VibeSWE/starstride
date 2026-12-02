//! Zero-stutter, WASM-safe audio bus.
//!
//! * Every [`AudioCue`] is loaded once at `Startup` into [`PreloadedAudioBank`],
//!   so the first play of a cue never waits on a browser fetch/decode.
//! * [`AudioPlaybackLimiter`] is pure, deterministic and heap-free except for its
//!   small output `Vec`: same-frame dedup (u64 bitmask), landing-thud
//!   suppression, per-cue cooldowns and a per-frame voice cap.
//! * The flush system clears [`AudioCueQueue`] in place so its backing buffer is
//!   reused every frame.
//!
//! No OS APIs are used; native and `wasm32-unknown-unknown` share this code.

use bevy::audio::Volume;
use bevy::prelude::*;

use crate::game::schedule::StarstrideSet;
use crate::mechanics::juice::{AudioCue, AudioCueQueue};

/// Number of distinct audio cues (must match [`AudioCue::ALL`]).
pub const AUDIO_CUE_COUNT: usize = 35;

const _: () = assert!(AUDIO_CUE_COUNT == AudioCue::ALL.len());
const _: () = assert!(AUDIO_CUE_COUNT <= 64, "dedup bitmask is a u64");

/// Default re-trigger cooldown for most cues (seconds).
pub const DEFAULT_COOLDOWN_SECS: f32 = 0.08;
/// Cooldown for continuous scrape/spark loops re-triggered every frame.
pub const SCRAPE_COOLDOWN_SECS: f32 = 0.28;
/// Cooldown for long sustained cues (charge hum, wing flap).
pub const SUSTAIN_COOLDOWN_SECS: f32 = 0.50;

/// Tolerance so a cooldown that ticked down to a float residue still expires.
const COOLDOWN_EPSILON: f32 = 1e-5;

/// User-facing audio bus settings.
#[derive(Resource, Debug, Clone)]
pub struct AudioBusConfig {
    pub muted: bool,
    pub master_volume: f32,
    pub max_voices_per_frame: usize,
}

impl Default for AudioBusConfig {
    fn default() -> Self {
        Self {
            muted: false,
            master_volume: 0.72,
            max_voices_per_frame: if cfg!(target_arch = "wasm32") { 4 } else { 8 },
        }
    }
}

impl AudioBusConfig {
    /// Master volume sanitised to `0.0..=1.0` (NaN becomes silence).
    pub fn effective_volume(&self) -> f32 {
        if self.master_volume.is_finite() {
            self.master_volume.clamp(0.0, 1.0)
        } else {
            0.0
        }
    }
}

/// Handles for every cue, indexed by [`AudioCue::index`].
#[derive(Resource)]
pub struct PreloadedAudioBank {
    pub handles: Vec<Handle<AudioSource>>,
}

impl PreloadedAudioBank {
    /// Loads every cue in [`AudioCue::ALL`] through the asset server.
    pub fn load_all(server: &AssetServer) -> Self {
        Self {
            handles: AudioCue::ALL
                .iter()
                .map(|cue| server.load(cue.asset_path()))
                .collect(),
        }
    }

    /// Preloaded handle for `cue`, if the bank holds one.
    pub fn get(&self, cue: AudioCue) -> Option<&Handle<AudioSource>> {
        self.handles.get(cue.index())
    }
}

/// Per-cue cooldown for `cue` in seconds.
pub fn cue_cooldown_secs(cue: AudioCue) -> f32 {
    match cue {
        AudioCue::WallScrape | AudioCue::DriftTireScrape | AudioCue::RailSpark => {
            SCRAPE_COOLDOWN_SECS
        }
        AudioCue::ChargeHum | AudioCue::WingFlap => SUSTAIN_COOLDOWN_SECS,
        _ => DEFAULT_COOLDOWN_SECS,
    }
}

#[inline]
const fn bit(cue: AudioCue) -> u64 {
    1u64 << cue.index()
}

/// Deterministic per-frame cue filter: dedup, suppression, cooldowns, voice cap.
#[derive(Resource, Debug, Clone)]
pub struct AudioPlaybackLimiter {
    cooldowns: [f32; AUDIO_CUE_COUNT],
}

impl Default for AudioPlaybackLimiter {
    fn default() -> Self {
        Self {
            cooldowns: [0.0; AUDIO_CUE_COUNT],
        }
    }
}

impl AudioPlaybackLimiter {
    /// Advances every cooldown by `dt` seconds. Non-finite or negative `dt` is ignored.
    pub fn tick(&mut self, dt: f32) {
        if !dt.is_finite() || dt <= 0.0 {
            return;
        }
        for c in &mut self.cooldowns {
            *c = (*c - dt).max(0.0);
        }
    }

    /// Remaining cooldown for `cue` in seconds.
    pub fn remaining(&self, cue: AudioCue) -> f32 {
        self.cooldowns[cue.index()]
    }

    /// Whether `cue` is currently allowed to play.
    pub fn is_ready(&self, cue: AudioCue) -> bool {
        self.remaining(cue) <= COOLDOWN_EPSILON
    }

    /// Resets all cooldowns.
    pub fn reset(&mut self) {
        self.cooldowns = [0.0; AUDIO_CUE_COUNT];
    }

    /// Filters this frame's queued cues into the cues that should actually play,
    /// preserving FIFO order of first occurrence.
    ///
    /// 1. Identical cues within the frame collapse to one (u64 bitmask).
    /// 2. `LandingThud` is dropped when `PerfectLanding` or `HardBonk` is queued too.
    /// 3. Cues still cooling down are dropped.
    /// 4. At most `max_voices` cues are returned; only returned cues start a cooldown.
    pub fn filter_frame_cues(&mut self, queued: &[AudioCue], max_voices: usize) -> Vec<AudioCue> {
        if queued.is_empty() || max_voices == 0 {
            return Vec::new();
        }

        let mut present: u64 = 0;
        for &cue in queued {
            present |= bit(cue);
        }
        let suppress_thud =
            present & (bit(AudioCue::PerfectLanding) | bit(AudioCue::HardBonk)) != 0;

        let mut out = Vec::with_capacity(max_voices.min(queued.len()));
        let mut seen: u64 = 0;
        for &cue in queued {
            if out.len() >= max_voices {
                break;
            }
            let b = bit(cue);
            if seen & b != 0 {
                continue;
            }
            seen |= b;
            if suppress_thud && cue == AudioCue::LandingThud {
                continue;
            }
            if !self.is_ready(cue) {
                continue;
            }
            self.cooldowns[cue.index()] = cue_cooldown_secs(cue);
            out.push(cue);
        }
        out
    }
}

/// Installs the preloaded audio bank, limiter, mute toggle and cue flush.
pub struct AudioBusPlugin;

impl Plugin for AudioBusPlugin {
    fn build(&self, app: &mut App) {
        app.init_resource::<AudioBusConfig>()
            .init_resource::<AudioPlaybackLimiter>()
            .init_resource::<AudioCueQueue>()
            .add_systems(Startup, preload_audio_bank)
            .add_systems(
                Update,
                (toggle_mute, flush_audio_bus)
                    .chain()
                    .in_set(StarstrideSet::Feedback),
            );
    }
}

fn preload_audio_bank(mut commands: Commands, server: Res<AssetServer>) {
    commands.insert_resource(PreloadedAudioBank::load_all(&server));
}

fn toggle_mute(keys: Option<Res<ButtonInput<KeyCode>>>, mut config: ResMut<AudioBusConfig>) {
    if keys.is_some_and(|k| k.just_pressed(KeyCode::KeyV)) {
        config.muted = !config.muted;
    }
}

fn flush_audio_bus(
    mut commands: Commands,
    time: Res<Time>,
    config: Res<AudioBusConfig>,
    bank: Option<Res<PreloadedAudioBank>>,
    mut limiter: ResMut<AudioPlaybackLimiter>,
    mut queue: ResMut<AudioCueQueue>,
) {
    limiter.tick(time.delta_secs());

    let volume = config.effective_volume();
    if config.muted || volume <= 0.0 {
        queue.clear();
        return;
    }
    let Some(bank) = bank else {
        queue.clear();
        return;
    };

    let to_play = limiter.filter_frame_cues(&queue.cues, config.max_voices_per_frame);
    queue.clear();

    let settings = PlaybackSettings::DESPAWN.with_volume(Volume::Linear(volume));
    for cue in to_play {
        if let Some(handle) = bank.get(cue) {
            commands.spawn((AudioPlayer::new(handle.clone()), settings));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    use AudioCue::*;

    fn limiter() -> AudioPlaybackLimiter {
        AudioPlaybackLimiter::default()
    }

    #[test]
    fn cue_count_and_indices_fit_bitmask() {
        assert_eq!(AudioCue::ALL.len(), AUDIO_CUE_COUNT);
        for (i, cue) in AudioCue::ALL.iter().enumerate() {
            assert_eq!(cue.index(), i);
        }
        let mut mask = 0u64;
        for cue in AudioCue::ALL {
            assert_eq!(mask & bit(cue), 0, "duplicate bit for {cue:?}");
            mask |= bit(cue);
        }
        assert_eq!(mask.count_ones() as usize, AUDIO_CUE_COUNT);
    }

    #[test]
    fn same_frame_duplicates_collapse() {
        let mut l = limiter();
        let out = l.filter_frame_cues(&[BoostPad, BoostPad, BoxBreak, BoostPad, BoxBreak], 8);
        assert_eq!(out, vec![BoostPad, BoxBreak]);
    }

    #[test]
    fn dedup_preserves_first_occurrence_order() {
        let mut l = limiter();
        let out = l.filter_frame_cues(&[LapChime, AlignReady, LapChime, RailChain], 8);
        assert_eq!(out, vec![LapChime, AlignReady, RailChain]);
    }

    #[test]
    fn perfect_landing_suppresses_thud() {
        let mut l = limiter();
        let out = l.filter_frame_cues(&[LandingThud, PerfectLanding], 8);
        assert_eq!(out, vec![PerfectLanding]);
    }

    #[test]
    fn hard_bonk_suppresses_thud_regardless_of_order() {
        let mut l = limiter();
        let out = l.filter_frame_cues(&[HardBonk, LandingThud, LandingThud], 8);
        assert_eq!(out, vec![HardBonk]);
        // A suppressed thud must not start a cooldown.
        assert!(l.is_ready(LandingThud));
    }

    #[test]
    fn lone_thud_still_plays() {
        let mut l = limiter();
        assert_eq!(l.filter_frame_cues(&[LandingThud], 8), vec![LandingThud]);
    }

    #[test]
    fn default_cooldown_gates_then_expires() {
        let mut l = limiter();
        assert_eq!(l.filter_frame_cues(&[BoxBreak], 8), vec![BoxBreak]);
        l.tick(0.05);
        assert!(l.filter_frame_cues(&[BoxBreak], 8).is_empty());
        l.tick(0.03);
        assert_eq!(l.filter_frame_cues(&[BoxBreak], 8), vec![BoxBreak]);
    }

    #[test]
    fn scrape_cooldowns_are_longer() {
        for cue in [WallScrape, DriftTireScrape, RailSpark] {
            assert_eq!(cue_cooldown_secs(cue), SCRAPE_COOLDOWN_SECS);
            let mut l = limiter();
            assert_eq!(l.filter_frame_cues(&[cue], 8), vec![cue]);
            l.tick(0.2);
            assert!(l.filter_frame_cues(&[cue], 8).is_empty());
            l.tick(0.09);
            assert_eq!(l.filter_frame_cues(&[cue], 8), vec![cue]);
        }
    }

    #[test]
    fn sustain_cooldowns_are_half_second() {
        for cue in [ChargeHum, WingFlap] {
            assert_eq!(cue_cooldown_secs(cue), SUSTAIN_COOLDOWN_SECS);
            let mut l = limiter();
            assert_eq!(l.filter_frame_cues(&[cue], 8), vec![cue]);
            for _ in 0..29 {
                l.tick(1.0 / 60.0);
                assert!(l.filter_frame_cues(&[cue], 8).is_empty());
            }
            l.tick(1.0 / 60.0 + 0.001);
            assert_eq!(l.filter_frame_cues(&[cue], 8), vec![cue]);
        }
        assert_eq!(cue_cooldown_secs(BoostPad), DEFAULT_COOLDOWN_SECS);
    }

    #[test]
    fn cooldown_is_per_cue() {
        let mut l = limiter();
        l.filter_frame_cues(&[WallScrape], 8);
        assert_eq!(
            l.filter_frame_cues(&[WallScrape, WallSlam], 8),
            vec![WallSlam]
        );
    }

    #[test]
    fn max_voices_caps_frame() {
        let mut l = limiter();
        let q = [BoostPad, BoxBreak, LapChime, RampLaunch, QuickSpin];
        assert_eq!(
            l.filter_frame_cues(&q, 3),
            vec![BoostPad, BoxBreak, LapChime]
        );
        // Cues cut by the cap never started a cooldown and can play next frame.
        assert!(l.is_ready(RampLaunch) && l.is_ready(QuickSpin));
        assert_eq!(l.filter_frame_cues(&q, 3), vec![RampLaunch, QuickSpin]);
    }

    #[test]
    fn cap_counts_only_unique_playable_cues() {
        let mut l = limiter();
        l.filter_frame_cues(&[BoostPad], 8);
        let out = l.filter_frame_cues(&[BoostPad, BoostPad, LandingThud, HardBonk, BoxBreak], 2);
        assert_eq!(out, vec![HardBonk, BoxBreak]);
    }

    #[test]
    fn zero_voices_or_empty_queue_is_noop() {
        let mut l = limiter();
        assert!(l.filter_frame_cues(&[BoostPad], 0).is_empty());
        assert!(l.is_ready(BoostPad));
        assert!(l.filter_frame_cues(&[], 8).is_empty());
    }

    #[test]
    fn nan_and_negative_dt_are_ignored() {
        let mut l = limiter();
        l.filter_frame_cues(&[ChargeHum], 8);
        for dt in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -1.0, 0.0] {
            l.tick(dt);
            assert_eq!(l.remaining(ChargeHum), SUSTAIN_COOLDOWN_SECS);
        }
        l.tick(10.0);
        assert_eq!(l.remaining(ChargeHum), 0.0);
        assert!(l.remaining(ChargeHum).is_finite());
    }

    #[test]
    fn config_defaults_and_volume_sanitising() {
        let c = AudioBusConfig::default();
        assert!(!c.muted);
        assert_eq!(c.master_volume, 0.72);
        let expected = if cfg!(target_arch = "wasm32") { 4 } else { 8 };
        assert_eq!(c.max_voices_per_frame, expected);
        for (v, want) in [(f32::NAN, 0.0), (-1.0, 0.0), (3.0, 1.0), (0.5, 0.5)] {
            let c = AudioBusConfig {
                master_volume: v,
                ..default()
            };
            assert_eq!(c.effective_volume(), want);
        }
    }

    #[test]
    fn reset_clears_cooldowns() {
        let mut l = limiter();
        l.filter_frame_cues(&AudioCue::ALL, AUDIO_CUE_COUNT);
        // Everything but the suppressed thud (PerfectLanding is in ALL) is cooling.
        assert!(
            AudioCue::ALL
                .iter()
                .all(|&c| (c == LandingThud) == l.is_ready(c))
        );
        l.reset();
        assert!(AudioCue::ALL.iter().all(|&c| l.is_ready(c)));
    }

    fn test_app(muted: bool) -> App {
        let mut app = App::new();
        app.add_plugins(MinimalPlugins)
            .configure_sets(Update, StarstrideSet::Feedback)
            .insert_resource(AudioBusConfig { muted, ..default() })
            .insert_resource(PreloadedAudioBank {
                handles: vec![Handle::default(); AUDIO_CUE_COUNT],
            })
            .init_resource::<AudioPlaybackLimiter>()
            .init_resource::<AudioCueQueue>()
            .add_systems(Update, flush_audio_bus.in_set(StarstrideSet::Feedback));
        app
    }

    fn player_count(app: &mut App) -> usize {
        app.world_mut()
            .query::<&AudioPlayer>()
            .iter(app.world())
            .count()
    }

    #[test]
    fn muted_bus_drains_queue_without_spawning() {
        let mut app = test_app(true);
        app.world_mut()
            .resource_mut::<AudioCueQueue>()
            .extend([BoostPad, LandingThud, WallSlam]);
        app.update();
        assert!(app.world().resource::<AudioCueQueue>().is_empty());
        assert_eq!(player_count(&mut app), 0);
        // Muted frames do not consume cooldowns.
        assert!(
            app.world()
                .resource::<AudioPlaybackLimiter>()
                .is_ready(BoostPad)
        );
    }

    #[test]
    fn unmuted_bus_spawns_filtered_voices_and_keeps_capacity() {
        let mut app = test_app(false);
        {
            let mut q = app.world_mut().resource_mut::<AudioCueQueue>();
            q.extend([BoostPad, BoostPad, LandingThud, PerfectLanding]);
        }
        let cap_before = app.world().resource::<AudioCueQueue>().cues.capacity();
        app.update();
        let q = app.world().resource::<AudioCueQueue>();
        assert!(q.is_empty());
        assert_eq!(q.cues.capacity(), cap_before);
        assert_eq!(player_count(&mut app), 2);
    }
}
