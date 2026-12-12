//! Feel VFX & missing world setpiece visuals.
//!
//! * Player-attached feel effects (drift tire sparks, wall-scrape sparks and the
//!   landing-alignment halo) driven by [`PlayerFeelVfxSignals`], smoothed in
//!   [`StarstrideSet::Animation`].
//! * The 16 golden sky boost hoops of [`SkyRingNetwork`] and the 10 moving decks
//!   of [`MovingPlatformRegistry`] on the City Trial mega island, synced and
//!   distance-culled every frame in [`StarstrideSet::Feedback`].
//! * Turntable showroom pads (when tagged with [`TurntablePadVisual`]) follow
//!   their garage bay's spin angle.
//!
//! All math lives in small pure functions covered by unit tests. No OS APIs are
//! used, so native and `wasm32-unknown-unknown` builds behave identically.

use bevy::light::NotShadowCaster;
use bevy::prelude::*;

use super::app_state::AppState;
use super::model;
use super::racer::PlayerRacer;
use super::schedule::StarstrideSet;
use super::world::TrackScoped;
use crate::config::GameData;
use crate::mechanics::perf_cache::VisibilityCuller;
use crate::world_interact::garages::GarageCatalog;
use crate::world_interact::mega_obstacles::is_mega_island_track;
use crate::world_interact::moving_platforms::MovingPlatformRegistry;
use crate::world_interact::sky_rings::SkyRingNetwork;

/// Inner radius (m) of the authored `sky_boost_ring.glb` hoop at scale 1.
pub const SKY_RING_MODEL_RADIUS: f32 = 6.4;
/// Authored `moving_platform_deck.glb` extents at scale 1 (12 x 1.2 x 12 m).
pub const PLATFORM_DECK_MODEL_SIZE: Vec3 = Vec3::new(12.0, 1.2, 12.0);
/// Gentle hoop spin about its flight axis, radians per second.
pub const RING_SPIN_RATE: f32 = 0.45;
/// Relative amplitude of the hoop's breathing scale pulse.
pub const RING_PULSE_AMPLITUDE: f32 = 0.045;
/// Hoop scale pulse frequency in Hz.
pub const RING_PULSE_HZ: f32 = 0.6;
/// XZ radius within which sky rings become visible.
pub const RING_SHOW_RADIUS_M: f32 = 460.0;
/// XZ radius within which moving platforms become visible.
pub const PLATFORM_SHOW_RADIUS_M: f32 = 380.0;
/// Extra distance before a visible setpiece is hidden again.
pub const CULL_HYSTERESIS_M: f32 = 40.0;
/// Smoothed intensity below which a feel effect is hidden.
pub const FEEL_VISIBLE_EPSILON: f32 = 0.02;
/// Exponential smoothing rate for feel effects (1/s).
pub const FEEL_SMOOTHING_RATE: f32 = 14.0;

/// Per-frame feel signals written by the drift, wall-collision and
/// touchdown-feedback systems and read by this plugin.
#[derive(Component, Debug, Clone, Copy, Default)]
pub struct PlayerFeelVfxSignals {
    /// `0..=1` drift spark strength.
    pub drift_sparks_intensity: f32,
    /// `-1` (sliding left) .. `1` (sliding right).
    pub drift_slip_sign: f32,
    /// Seconds of wall-scrape sparks remaining.
    pub wall_scrape_timer: f32,
    /// `-1` wall on the left, `1` wall on the right.
    pub wall_scrape_side: f32,
    pub show_align_halo: bool,
    /// `0..=1` touchdown alignment quality.
    pub align_halo_quality: f32,
    pub align_halo_danger: bool,
}

#[derive(Component)]
pub struct SkyBoostRingVisual {
    pub ring_index: usize,
    pub base_pos: Vec3,
    pub base_rot: Quat,
}

#[derive(Component)]
pub struct MovingPlatformVisual {
    pub platform_index: usize,
}

#[derive(Component)]
pub struct TurntablePadVisual {
    pub garage_index: usize,
    pub bay_index: usize,
}

/// Which player-attached feel effect a child entity renders.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FeelSlot {
    DriftSparks,
    WallScrape,
    AlignHalo,
}

/// A player-attached feel effect with its smoothed drive level.
#[derive(Component)]
struct FeelVfxChild {
    slot: FeelSlot,
    level: f32,
}

/// Marks a player whose feel effect children have been spawned.
#[derive(Component)]
struct FeelVfxAttached;

pub struct FeelVfxPlugin;

impl Plugin for FeelVfxPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(
            Update,
            (
                attach_feel_vfx_children
                    .run_if(not(in_state(AppState::MainMenu)))
                    .run_if(not(in_state(AppState::Garage))),
                auto_spawn_setpieces,
            )
                .in_set(StarstrideSet::WorldSync),
        )
        .add_systems(
            Update,
            (
                sync_sky_ring_visuals,
                sync_platform_visuals,
                sync_turntable_pads,
            )
                .run_if(not(in_state(AppState::Paused)))
                .run_if(not(in_state(AppState::Garage)))
                .in_set(StarstrideSet::Feedback),
        )
        .add_systems(
            Update,
            drive_player_feel_vfx
                .run_if(not(in_state(AppState::Paused)))
                .run_if(not(in_state(AppState::Garage)))
                .in_set(StarstrideSet::Animation),
        );
    }
}

// ---------------------------------------------------------------------------
// Pure math
// ---------------------------------------------------------------------------

/// Rotation taking the hoop's authored flight axis (+Z) onto `normal`.
/// Degenerate normals fall back to the default flight direction (-Z).
pub fn ring_orientation_from_normal(normal: Vec3) -> Quat {
    let n = if normal.is_finite() {
        normal.normalize_or(Vec3::NEG_Z)
    } else {
        Vec3::NEG_Z
    };
    Quat::from_rotation_arc(Vec3::Z, n)
}

/// Uniform hoop scale so the authored inner radius matches `radius`.
pub fn ring_model_scale(radius: f32) -> f32 {
    if !radius.is_finite() || radius <= 0.0 {
        return 1.0;
    }
    (radius / SKY_RING_MODEL_RADIUS).clamp(0.2, 8.0)
}

/// Breathing scale multiplier, phase-offset per ring so chains ripple.
pub fn ring_pulse_factor(elapsed: f32, ring_index: usize) -> f32 {
    let phase = ring_index as f32 * 0.7;
    1.0 + RING_PULSE_AMPLITUDE * (elapsed * RING_PULSE_HZ * std::f32::consts::TAU + phase).sin()
}

/// Full hoop transform at `elapsed` seconds.
pub fn compute_ring_transform(
    base_pos: Vec3,
    base_rot: Quat,
    radius: f32,
    ring_index: usize,
    elapsed: f32,
) -> Transform {
    let elapsed = if elapsed.is_finite() { elapsed } else { 0.0 };
    let spin = Quat::from_rotation_z(elapsed * RING_SPIN_RATE + ring_index as f32 * 0.4);
    Transform {
        translation: base_pos,
        rotation: (base_rot * spin).normalize(),
        scale: Vec3::splat(ring_model_scale(radius) * ring_pulse_factor(elapsed, ring_index)),
    }
}

/// Non-uniform deck scale so the authored deck matches `half_extents`.
pub fn platform_deck_scale(half_extents: Vec3) -> Vec3 {
    if !half_extents.is_finite() {
        return Vec3::ONE;
    }
    (half_extents * 2.0 / PLATFORM_DECK_MODEL_SIZE).clamp(Vec3::splat(0.1), Vec3::splat(10.0))
}

fn sanitize_unit(v: f32) -> f32 {
    if v.is_finite() {
        v.clamp(0.0, 1.0)
    } else {
        0.0
    }
}

fn sanitize_sign(v: f32) -> f32 {
    if v.is_finite() {
        v.clamp(-1.0, 1.0)
    } else {
        0.0
    }
}

/// Drift spark trail transform in the racer's local frame (+Z = behind).
/// The trails lean toward the outside of the slide and stretch with intensity.
pub fn compute_drift_sparks_transform(intensity: f32, slip_sign: f32, elapsed: f32) -> Transform {
    let i = sanitize_unit(intensity);
    let s = sanitize_sign(slip_sign);
    let elapsed = if elapsed.is_finite() { elapsed } else { 0.0 };
    let flicker = 1.0 + 0.08 * (elapsed * 37.0).sin() * i;
    Transform {
        translation: Vec3::new(-s * 0.18 * i, -0.38, 0.85),
        rotation: Quat::from_rotation_y(-s * 0.28 * i),
        scale: Vec3::new(0.6 + 0.4 * i, 0.6 + 0.4 * i, (0.35 + 0.9 * i) * flicker),
    }
}

/// Wall-scrape spark fan transform: mounted on the scraping flank and mirrored
/// for left-side walls. `timer` is seconds remaining.
pub fn compute_wall_scrape_transform(timer: f32, side: f32, elapsed: f32) -> Transform {
    let strength = sanitize_unit(timer / 0.35);
    let side = if sanitize_sign(side) < 0.0 { -1.0 } else { 1.0 };
    let elapsed = if elapsed.is_finite() { elapsed } else { 0.0 };
    let jitter = 0.06 * (elapsed * 53.0).sin() * strength;
    let k = 0.5 + 0.5 * strength;
    Transform {
        translation: Vec3::new(side * 0.95, -0.1, 0.2),
        rotation: Quat::from_rotation_y(side * (0.35 + jitter)),
        scale: Vec3::new(side * k, k, k),
    }
}

/// Uniform alignment-halo scale. Better alignment widens the halo; a dangerous
/// touchdown pulses it quickly and tightens it as a warning.
pub fn compute_align_halo_scale(quality: f32, danger: bool, elapsed: f32) -> f32 {
    let q = sanitize_unit(quality);
    let elapsed = if elapsed.is_finite() { elapsed } else { 0.0 };
    if danger {
        0.85 + 0.18 * (elapsed * 18.0).sin().abs()
    } else {
        1.0 + 0.55 * q + 0.04 * (elapsed * 4.0).sin()
    }
}

/// Exponential approach of `current` toward `target` (frame-rate independent).
pub fn smooth_toward(current: f32, target: f32, rate: f32, dt: f32) -> f32 {
    if !current.is_finite() {
        return if target.is_finite() { target } else { 0.0 };
    }
    if !target.is_finite() || !dt.is_finite() || dt <= 0.0 {
        return current;
    }
    let alpha = 1.0 - (-rate.max(0.0) * dt).exp();
    current + (target - current) * alpha
}

/// Desired visibility for a smoothed effect level.
fn visibility_for(on: bool) -> Visibility {
    if on {
        Visibility::Inherited
    } else {
        Visibility::Hidden
    }
}

/// Writes `next` only when it differs, so change detection stays quiet.
fn set_visibility(vis: &mut Mut<Visibility>, next: Visibility) {
    if **vis != next {
        **vis = next;
    }
}

// ---------------------------------------------------------------------------
// Spawning
// ---------------------------------------------------------------------------

/// Spawns every sky boost hoop and moving platform deck. All entities are
/// [`TrackScoped`], so `switch_map` despawns them on the next track change.
pub fn spawn_sky_rings_and_platforms(
    commands: &mut Commands,
    server: &AssetServer,
    sky_rings: &SkyRingNetwork,
    platforms: &MovingPlatformRegistry,
) {
    spawn_sky_ring_visuals(commands, server, sky_rings);
    spawn_platform_visuals(commands, server, platforms);
}

fn spawn_sky_ring_visuals(
    commands: &mut Commands,
    server: &AssetServer,
    sky_rings: &SkyRingNetwork,
) {
    for (ring_index, ring) in sky_rings.rings.iter().enumerate() {
        let base_rot = ring_orientation_from_normal(ring.normal);
        commands.spawn((
            TrackScoped,
            SkyBoostRingVisual {
                ring_index,
                base_pos: ring.center,
                base_rot,
            },
            model(
                server,
                "models/interact/sky_boost_ring.glb",
                Vec3::new(16.0, 16.0, 1.0),
                [0.97, 0.72, 0.16],
            ),
            compute_ring_transform(ring.center, base_rot, ring.radius, ring_index, 0.0),
            Visibility::Hidden,
            NotShadowCaster,
        ));
    }
}

fn spawn_platform_visuals(
    commands: &mut Commands,
    server: &AssetServer,
    platforms: &MovingPlatformRegistry,
) {
    for (platform_index, platform) in platforms.platforms.iter().enumerate() {
        commands.spawn((
            TrackScoped,
            MovingPlatformVisual { platform_index },
            model(
                server,
                "models/interact/moving_platform_deck.glb",
                PLATFORM_DECK_MODEL_SIZE,
                [0.22, 0.30, 0.38],
            ),
            Transform {
                translation: platform.current_pos,
                rotation: platform.current_rot,
                scale: platform_deck_scale(platform.half_extents),
            },
            Visibility::Hidden,
        ));
    }
}

/// Sky Boost Rings and Moving Platforms exist on every open-world track
/// (City Trial and Free Run).
fn is_open_world(data: Option<&GameData>) -> bool {
    data.is_some_and(|d| {
        d.tracks
            .get(d.active_track_index)
            .is_some_and(|t| t.mode.is_open_world() || is_mega_island_track(&t.id))
    })
}

/// Spawns setpiece visuals whenever the networks are populated on City Trial
/// and no visuals exist yet (covers boot and every map switch).
fn auto_spawn_setpieces(
    mut commands: Commands,
    server: Res<AssetServer>,
    data: Option<Res<GameData>>,
    sky_rings: Option<Res<SkyRingNetwork>>,
    platforms: Option<Res<MovingPlatformRegistry>>,
    ring_visuals: Query<(), With<SkyBoostRingVisual>>,
    platform_visuals: Query<(), With<MovingPlatformVisual>>,
) {
    if !is_open_world(data.as_deref()) {
        return;
    }
    if let Some(rings) = sky_rings.as_deref()
        && !rings.rings.is_empty()
        && ring_visuals.is_empty()
    {
        spawn_sky_ring_visuals(&mut commands, &server, rings);
    }
    if let Some(platforms) = platforms.as_deref()
        && !platforms.platforms.is_empty()
        && platform_visuals.is_empty()
    {
        spawn_platform_visuals(&mut commands, &server, platforms);
    }
}

/// Player racers that do not have their feel effect children yet.
type UnattachedRacers<'w, 's> = Query<
    'w,
    's,
    (Entity, Has<PlayerFeelVfxSignals>),
    (With<PlayerRacer>, Without<FeelVfxAttached>),
>;

fn attach_feel_vfx_children(
    mut commands: Commands,
    server: Res<AssetServer>,
    racer: UnattachedRacers,
) {
    for (entity, has_signals) in &racer {
        let mut player = commands.entity(entity);
        player.insert(FeelVfxAttached);
        if !has_signals {
            player.insert(PlayerFeelVfxSignals::default());
        }
        let specs = [
            (
                FeelSlot::DriftSparks,
                "models/interact/drift_sparks.glb",
                Vec3::new(2.3, 0.4, 2.6),
                [1.0, 0.62, 0.14],
                compute_drift_sparks_transform(0.0, 0.0, 0.0),
            ),
            (
                FeelSlot::WallScrape,
                "models/interact/wall_scrape_sparks.glb",
                Vec3::new(0.5, 1.2, 2.2),
                [1.0, 0.82, 0.36],
                compute_wall_scrape_transform(0.0, 1.0, 0.0),
            ),
            (
                FeelSlot::AlignHalo,
                "models/interact/align_halo.glb",
                Vec3::new(2.6, 0.05, 2.6),
                [0.1, 0.92, 0.42],
                Transform::from_xyz(0.0, -0.55, 0.0),
            ),
        ];
        for (slot, asset, size, color, transform) in specs {
            commands.spawn((
                ChildOf(entity),
                FeelVfxChild { slot, level: 0.0 },
                model(&server, asset, size, color),
                transform,
                Visibility::Hidden,
                NotShadowCaster,
            ));
        }
    }
}

// ---------------------------------------------------------------------------
// Per-frame sync
// ---------------------------------------------------------------------------

fn drive_player_feel_vfx(
    time: Res<Time>,
    mut clock: Local<f32>,
    racer: Query<&PlayerFeelVfxSignals, With<PlayerRacer>>,
    mut children: Query<(&mut FeelVfxChild, &mut Transform, &mut Visibility)>,
) {
    let signals = racer.single().copied().unwrap_or_default();
    let dt = time.delta_secs();
    *clock += time.delta_secs();
    let t = *clock;
    for (mut child, mut tf, mut vis) in &mut children {
        let target = match child.slot {
            FeelSlot::DriftSparks => sanitize_unit(signals.drift_sparks_intensity),
            FeelSlot::WallScrape => sanitize_unit(signals.wall_scrape_timer / 0.35),
            FeelSlot::AlignHalo => {
                if signals.show_align_halo {
                    1.0
                } else {
                    0.0
                }
            }
        };
        let level = smooth_toward(child.level, target, FEEL_SMOOTHING_RATE, dt);
        child.level = level;
        let on = level > FEEL_VISIBLE_EPSILON;
        set_visibility(&mut vis, visibility_for(on));
        if !on {
            continue;
        }
        *tf = match child.slot {
            FeelSlot::DriftSparks => {
                compute_drift_sparks_transform(level, signals.drift_slip_sign, t)
            }
            FeelSlot::WallScrape => {
                compute_wall_scrape_transform(level * 0.35, signals.wall_scrape_side, t)
            }
            FeelSlot::AlignHalo => {
                let s = compute_align_halo_scale(
                    signals.align_halo_quality,
                    signals.align_halo_danger,
                    t,
                ) * level;
                Transform {
                    translation: Vec3::new(0.0, -0.55, 0.0),
                    rotation: Quat::from_rotation_y(t * 1.2),
                    scale: Vec3::splat(s.max(0.01)),
                }
            }
        };
    }
}

/// Marks `index` as seen; returns `false` if another entity already claimed it.
fn claim_slot(seen: &mut Vec<bool>, index: usize) -> bool {
    if seen.len() <= index {
        seen.resize(index + 1, false);
    }
    !std::mem::replace(&mut seen[index], true)
}

fn sync_sky_ring_visuals(
    mut commands: Commands,
    time: Res<Time>,
    mut clock: Local<f32>,
    sky_rings: Option<Res<SkyRingNetwork>>,
    racer: Query<&Transform, (With<PlayerRacer>, Without<SkyBoostRingVisual>)>,
    mut visuals: Query<(Entity, &SkyBoostRingVisual, &mut Transform, &mut Visibility)>,
    mut seen: Local<Vec<bool>>,
) {
    seen.clear();
    let player = racer.single().ok().map(|tf| tf.translation);
    *clock += time.delta_secs();
    let t = *clock;
    let rings = sky_rings
        .as_deref()
        .map(|r| r.rings.as_slice())
        .unwrap_or(&[]);
    for (entity, visual, mut tf, mut vis) in &mut visuals {
        if !claim_slot(&mut seen, visual.ring_index) {
            // Duplicate from a same-frame spawn race; keep the first.
            commands.entity(entity).try_despawn();
            continue;
        }
        let Some(ring) = rings.get(visual.ring_index) else {
            set_visibility(&mut vis, Visibility::Hidden);
            continue;
        };
        let currently_visible = *vis != Visibility::Hidden;
        let show = player.is_none_or(|p| {
            VisibilityCuller::should_be_visible(
                p,
                visual.base_pos,
                currently_visible,
                RING_SHOW_RADIUS_M,
                CULL_HYSTERESIS_M,
            )
        });
        set_visibility(&mut vis, visibility_for(show));
        if show {
            *tf = compute_ring_transform(
                visual.base_pos,
                visual.base_rot,
                ring.radius,
                visual.ring_index,
                t,
            );
        }
    }
}

fn sync_platform_visuals(
    mut commands: Commands,
    platforms: Option<Res<MovingPlatformRegistry>>,
    racer: Query<&Transform, (With<PlayerRacer>, Without<MovingPlatformVisual>)>,
    mut visuals: Query<(
        Entity,
        &MovingPlatformVisual,
        &mut Transform,
        &mut Visibility,
    )>,
    mut seen: Local<Vec<bool>>,
) {
    seen.clear();
    let player = racer.single().ok().map(|tf| tf.translation);
    let list = platforms
        .as_deref()
        .map(|p| p.platforms.as_slice())
        .unwrap_or(&[]);
    for (entity, visual, mut tf, mut vis) in &mut visuals {
        if !claim_slot(&mut seen, visual.platform_index) {
            commands.entity(entity).try_despawn();
            continue;
        }
        let Some(platform) = list.get(visual.platform_index) else {
            set_visibility(&mut vis, Visibility::Hidden);
            continue;
        };
        let currently_visible = *vis != Visibility::Hidden;
        let show = player.is_none_or(|p| {
            VisibilityCuller::should_be_visible(
                p,
                platform.current_pos,
                currently_visible,
                PLATFORM_SHOW_RADIUS_M,
                CULL_HYSTERESIS_M,
            )
        });
        set_visibility(&mut vis, visibility_for(show));
        if show && platform.current_pos.is_finite() && platform.current_rot.is_finite() {
            tf.translation = platform.current_pos;
            tf.rotation = platform.current_rot;
            tf.scale = platform_deck_scale(platform.half_extents);
        }
    }
}

fn sync_turntable_pads(
    garages: Option<Res<GarageCatalog>>,
    mut pads: Query<(&TurntablePadVisual, &mut Transform)>,
) {
    let Some(garages) = garages else {
        return;
    };
    for (pad, mut tf) in &mut pads {
        let Some(bay) = garages
            .garages
            .get(pad.garage_index)
            .and_then(|g| g.bays.get(pad.bay_index))
        else {
            continue;
        };
        if bay.spin_angle.is_finite() {
            tf.rotation = Quat::from_rotation_y(bay.spin_angle);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn approx(a: f32, b: f32) -> bool {
        (a - b).abs() < 1e-4
    }

    #[test]
    fn ring_orientation_maps_model_axis_to_normal() {
        for n in [Vec3::X, Vec3::NEG_Z, Vec3::new(0.3, 0.2, -0.9), Vec3::Y] {
            let q = ring_orientation_from_normal(n);
            assert!((q * Vec3::Z).distance(n.normalize()) < 1e-4, "{n:?}");
        }
    }

    #[test]
    fn ring_orientation_handles_antiparallel_normal() {
        let q = ring_orientation_from_normal(Vec3::NEG_Z);
        assert!((q * Vec3::Z).distance(Vec3::NEG_Z) < 1e-4);
        assert!(q.is_finite());
    }

    #[test]
    fn ring_orientation_degenerate_falls_back() {
        for n in [Vec3::ZERO, Vec3::NAN, Vec3::INFINITY] {
            let q = ring_orientation_from_normal(n);
            assert!(q.is_finite());
            assert!((q * Vec3::Z).distance(Vec3::NEG_Z) < 1e-4);
        }
    }

    #[test]
    fn ring_scale_matches_radius_and_sanitizes() {
        assert!(approx(ring_model_scale(SKY_RING_MODEL_RADIUS), 1.0));
        assert!(approx(ring_model_scale(12.8), 2.0));
        assert_eq!(ring_model_scale(-3.0), 1.0);
        assert_eq!(ring_model_scale(f32::NAN), 1.0);
    }

    #[test]
    fn ring_pulse_is_gentle() {
        for i in 0..200 {
            let f = ring_pulse_factor(i as f32 * 0.037, i % 16);
            assert!(
                (1.0 - RING_PULSE_AMPLITUDE - 1e-5..=1.0 + RING_PULSE_AMPLITUDE + 1e-5)
                    .contains(&f)
            );
        }
    }

    #[test]
    fn ring_transform_spins_about_flight_axis_only() {
        let base_rot = ring_orientation_from_normal(Vec3::X);
        for t in [0.0, 1.3, 7.7] {
            let tf = compute_ring_transform(Vec3::ONE, base_rot, 10.0, 3, t);
            // Spin about local Z keeps the flight axis fixed.
            assert!((tf.rotation * Vec3::Z).distance(Vec3::X) < 1e-4);
            assert_eq!(tf.translation, Vec3::ONE);
            assert!(tf.scale.is_finite());
        }
        let nan = compute_ring_transform(Vec3::ZERO, base_rot, 10.0, 0, f32::NAN);
        assert!(nan.rotation.is_finite() && nan.scale.is_finite());
    }

    #[test]
    fn drift_sparks_idle_and_full() {
        let idle = compute_drift_sparks_transform(0.0, 1.0, 0.0);
        assert!(approx(idle.translation.x, 0.0));
        assert!(approx(idle.scale.z, 0.35));
        let full = compute_drift_sparks_transform(1.0, 0.0, 0.0);
        assert!(full.scale.z > idle.scale.z);
        assert!(approx(full.scale.x, 1.0));
    }

    #[test]
    fn drift_sparks_mirror_with_slip_sign() {
        let l = compute_drift_sparks_transform(0.8, -1.0, 0.5);
        let r = compute_drift_sparks_transform(0.8, 1.0, 0.5);
        assert!(approx(l.translation.x, -r.translation.x));
        assert!(l.translation.x > 0.0);
        let (axis_l, ang_l) = l.rotation.to_axis_angle();
        let (axis_r, ang_r) = r.rotation.to_axis_angle();
        assert!(approx(axis_l.y * ang_l, -(axis_r.y * ang_r)));
    }

    #[test]
    fn drift_sparks_sanitize_inputs() {
        let tf = compute_drift_sparks_transform(f32::NAN, f32::INFINITY, f32::NAN);
        assert!(tf.translation.is_finite() && tf.rotation.is_finite() && tf.scale.is_finite());
        let over = compute_drift_sparks_transform(5.0, 9.0, 0.0);
        let one = compute_drift_sparks_transform(1.0, 1.0, 0.0);
        assert_eq!(over.translation, one.translation);
    }

    #[test]
    fn wall_scrape_mirrors_by_side() {
        let l = compute_wall_scrape_transform(0.35, -1.0, 0.0);
        let r = compute_wall_scrape_transform(0.35, 1.0, 0.0);
        assert!(l.translation.x < 0.0 && r.translation.x > 0.0);
        assert!(l.scale.x < 0.0 && r.scale.x > 0.0);
        let faded = compute_wall_scrape_transform(0.0, 1.0, 0.0);
        assert!(faded.scale.y < r.scale.y);
    }

    #[test]
    fn halo_grows_with_quality() {
        let lo = compute_align_halo_scale(0.0, false, 0.0);
        let hi = compute_align_halo_scale(1.0, false, 0.0);
        assert!(hi > lo);
        assert!(approx(hi, 1.55));
        assert!(approx(compute_align_halo_scale(f32::NAN, false, 0.0), 1.0));
    }

    #[test]
    fn halo_danger_is_tight_and_pulsing() {
        let mut min = f32::MAX;
        let mut max = f32::MIN;
        for i in 0..100 {
            let s = compute_align_halo_scale(1.0, true, i as f32 * 0.013);
            min = min.min(s);
            max = max.max(s);
        }
        assert!(max <= 1.031 && min >= 0.849);
        assert!(max - min > 0.1, "danger halo should visibly pulse");
        assert!(max < compute_align_halo_scale(1.0, false, 0.0));
    }

    #[test]
    fn smoothing_converges_and_sanitizes() {
        let mut v = 0.0;
        for _ in 0..120 {
            v = smooth_toward(v, 1.0, FEEL_SMOOTHING_RATE, 1.0 / 60.0);
        }
        assert!(approx(v, 1.0));
        assert_eq!(smooth_toward(0.3, 1.0, 10.0, 0.0), 0.3);
        assert_eq!(smooth_toward(f32::NAN, 0.5, 10.0, 0.1), 0.5);
        assert_eq!(smooth_toward(0.4, f32::NAN, 10.0, 0.1), 0.4);
    }

    #[test]
    fn deck_scale_matches_half_extents() {
        let s = platform_deck_scale(Vec3::new(6.0, 0.6, 6.0));
        assert!(s.distance(Vec3::ONE) < 1e-5);
        let thin = platform_deck_scale(Vec3::new(6.0, 0.25, 6.0));
        assert!(approx(thin.y, 0.5 / 1.2));
        assert_eq!(platform_deck_scale(Vec3::NAN), Vec3::ONE);
    }

    #[test]
    fn claim_slot_detects_duplicates() {
        let mut seen = Vec::new();
        assert!(claim_slot(&mut seen, 3));
        assert!(claim_slot(&mut seen, 0));
        assert!(!claim_slot(&mut seen, 3));
    }

    #[test]
    fn mega_island_setpieces_have_sane_visual_transforms() {
        let rings = SkyRingNetwork::mega_island_defaults();
        let platforms = MovingPlatformRegistry::mega_island_defaults();
        assert_eq!(rings.rings.len(), 16);
        assert_eq!(platforms.platforms.len(), 10);
        for (i, ring) in rings.rings.iter().enumerate() {
            let base_rot = ring_orientation_from_normal(ring.normal);
            let tf = compute_ring_transform(ring.center, base_rot, ring.radius, i, 3.0);
            assert!(tf.rotation.is_finite() && tf.scale.is_finite());
            assert!((tf.rotation * Vec3::Z).distance(ring.normal) < 1e-3);
        }
        for p in &platforms.platforms {
            let s = platform_deck_scale(p.half_extents);
            assert!(s.is_finite() && s.min_element() > 0.0);
        }
    }
}
