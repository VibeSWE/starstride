//! WASM & native performance tuning.
//!
//! * [`ActiveEffectiveSpec`] caches the player's effective [`MachineSpec`]
//!   (base machine × rider modifiers + collected patches). Calling
//!   [`effective_machine_spec`] clones a `MachineSpec` — five `String`s — so the
//!   4–5 per-frame call sites in `racer.rs`, `animator.rs` and `hud.rs` cost
//!   20–25 heap allocations every frame. The cache recomputes only when the
//!   machine, the rider or the patch count changes; steady frames are
//!   allocation-free.
//! * Shadow-map sizing per target ([`recommended_shadow_map_size`]): WebGL2 gets
//!   a 1024² cascade, native keeps 2048².
//! * [`atmospheric_fog_for_track`] builds a sky-tinted linear distance fog so
//!   distant Mega Island geometry dissolves into the sky instead of popping at
//!   the far plane.
//!
//! No OS APIs — identical on native and `wasm32-unknown-unknown`.

use bevy::light::DirectionalLightShadowMap;
use bevy::prelude::*;

use super::racer::PlayerRacer;
use super::schedule::StarstrideSet;
use crate::config::{GameData, MachineSpec};
use crate::items::{CollectedPatches, effective_machine_spec};
use crate::mechanics::perf_cache::{HudUpdateThrottle, TerrainSampleCache};

/// Directional shadow cascade resolution used on WebGL2 / WebGPU builds.
pub const WASM_SHADOW_MAP_SIZE: usize = 1024;
/// Directional shadow cascade resolution used on native builds.
pub const NATIVE_SHADOW_MAP_SIZE: usize = 2048;

/// Fraction of the fog far distance where the fog begins.
pub const FOG_START_FRACTION: f32 = 0.55;
/// Far-distance multiplier applied to the track's arena radius.
pub const FOG_FAR_RADIUS_MULT: f32 = 2.2;
/// Clamp range for the fog far distance (meters).
pub const FOG_MIN_FAR_M: f32 = 200.0;
pub const FOG_MAX_FAR_M: f32 = 6000.0;
/// How much the fog color is lifted toward white haze (0 = pure sky color).
pub const FOG_HAZE_LIFT: f32 = 0.12;

/// Shadow-map size appropriate for the compile target.
pub fn recommended_shadow_map_size() -> usize {
    #[cfg(target_arch = "wasm32")]
    {
        WASM_SHADOW_MAP_SIZE
    }
    #[cfg(not(target_arch = "wasm32"))]
    {
        NATIVE_SHADOW_MAP_SIZE
    }
}

/// Far distance (meters) at which fog becomes fully opaque for an arena.
/// Non-finite or non-positive radii fall back to the minimum.
pub fn fog_far_distance(arena_radius: f32) -> f32 {
    let radius = if arena_radius.is_finite() && arena_radius > 0.0 {
        arena_radius
    } else {
        0.0
    };
    (radius * FOG_FAR_RADIUS_MULT).clamp(FOG_MIN_FAR_M, FOG_MAX_FAR_M)
}

/// Sky color lifted slightly toward white haze, channels sanitized to `0..=1`.
pub fn fog_color_from_sky(sky_color: [f32; 3]) -> [f32; 3] {
    sky_color.map(|c| {
        let c = if c.is_finite() {
            c.clamp(0.0, 1.0)
        } else {
            0.5
        };
        c + (1.0 - c) * FOG_HAZE_LIFT
    })
}

/// Crisp sky-tinted linear distance fog. Fog starts at
/// [`FOG_START_FRACTION`] of the far distance so the playable foreground stays
/// sharp while distant geometry blends into the sky.
pub fn atmospheric_fog_for_track(sky_color: [f32; 3], arena_radius: f32) -> DistanceFog {
    let end = fog_far_distance(arena_radius);
    let start = end * FOG_START_FRACTION;
    let [r, g, b] = fog_color_from_sky(sky_color);
    DistanceFog {
        color: Color::srgb(r, g, b),
        directional_light_color: Color::srgba(1.0, 0.95, 0.82, 0.35),
        directional_light_exponent: 24.0,
        falloff: FogFalloff::Linear { start, end },
    }
}

/// Cached effective machine spec for the player. Downstream systems read
/// `Res<ActiveEffectiveSpec>` instead of calling [`effective_machine_spec`].
#[derive(Resource, Debug, Clone)]
pub struct ActiveEffectiveSpec {
    pub spec: MachineSpec,
    machine_index: usize,
    character_index: usize,
    patch_count: u32,
    initialized: bool,
}

impl ActiveEffectiveSpec {
    /// Builds the cache for the active machine/rider with no patches.
    pub fn from_game_data(data: &GameData) -> Self {
        let mut cache = Self {
            spec: data.active_machine().clone(),
            machine_index: data.active_machine_index,
            character_index: data.active_character_index,
            patch_count: 0,
            initialized: false,
        };
        cache.recompute(data, &CollectedPatches::default());
        cache
    }

    /// Recomputes only when the machine, rider or patch count changed.
    /// Returns `true` when the spec was recomputed. Steady frames do no
    /// allocation.
    pub fn refresh_if_needed(&mut self, data: &GameData, patches: &CollectedPatches) -> bool {
        let unchanged = self.initialized
            && self.machine_index == data.active_machine_index
            && self.character_index == data.active_character_index
            && self.patch_count == patches.count;
        if unchanged {
            return false;
        }
        self.recompute(data, patches);
        true
    }

    /// The cached effective spec.
    pub fn spec(&self) -> &MachineSpec {
        &self.spec
    }

    fn recompute(&mut self, data: &GameData, patches: &CollectedPatches) {
        self.spec = effective_machine_spec(data.active_machine(), data.active_character(), patches);
        self.machine_index = data.active_machine_index;
        self.character_index = data.active_character_index;
        self.patch_count = patches.count;
        self.initialized = true;
    }
}

/// Inserts the perf caches, target-appropriate shadow resolution and the
/// per-frame [`ActiveEffectiveSpec`] refresh.
pub struct WasmPerfPlugin;

impl Plugin for WasmPerfPlugin {
    fn build(&self, app: &mut App) {
        let phone = app.world().contains_resource::<super::mobile::TouchInput>();
        app.insert_resource(TerrainSampleCache::default())
            .insert_resource(HudUpdateThrottle::default())
            .insert_resource(DirectionalLightShadowMap {
                size: if phone {
                    512
                } else {
                    recommended_shadow_map_size()
                },
            });
        let initial = app
            .world()
            .get_resource::<GameData>()
            .map(ActiveEffectiveSpec::from_game_data);
        if let Some(initial) = initial {
            app.insert_resource(initial);
        }
        app.add_systems(
            Update,
            refresh_active_effective_spec.in_set(StarstrideSet::WorldSync),
        );
    }
}

/// Keeps [`ActiveEffectiveSpec`] in sync with the player's loadout. Inserts the
/// resource lazily if `GameData` arrived after plugin build.
pub fn refresh_active_effective_spec(
    mut commands: Commands,
    data: Option<Res<GameData>>,
    cache: Option<ResMut<ActiveEffectiveSpec>>,
    player: Query<&CollectedPatches, With<PlayerRacer>>,
) {
    let Some(data) = data else {
        return;
    };
    let empty = CollectedPatches::default();
    let patches = player.iter().next().unwrap_or(&empty);
    match cache {
        Some(mut cache) => {
            // Bypass change detection so readers only see `is_changed` on a
            // real recompute.
            if cache
                .bypass_change_detection()
                .needs_refresh(&data, patches)
            {
                cache.refresh_if_needed(&data, patches);
            }
        }
        None => {
            let mut cache = ActiveEffectiveSpec::from_game_data(&data);
            cache.refresh_if_needed(&data, patches);
            commands.insert_resource(cache);
        }
    }
}

impl ActiveEffectiveSpec {
    /// True when [`Self::refresh_if_needed`] would recompute.
    pub fn needs_refresh(&self, data: &GameData, patches: &CollectedPatches) -> bool {
        !self.initialized
            || self.machine_index != data.active_machine_index
            || self.character_index != data.active_character_index
            || self.patch_count != patches.count
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{PatchStat, StatPatchSpec};

    fn data() -> GameData {
        GameData::load_embedded()
    }

    fn patch(stat: PatchStat, delta: f32) -> StatPatchSpec {
        StatPatchSpec {
            id: "test_patch".into(),
            name: "Test Patch".into(),
            model: String::new(),
            description: String::new(),
            color: [1.0, 1.0, 1.0],
            stat,
            rarity: "common".into(),
            delta,
        }
    }

    fn assert_spec_eq(a: &MachineSpec, b: &MachineSpec) {
        assert_eq!(a.id, b.id);
        assert_eq!(a.max_speed, b.max_speed);
        assert_eq!(a.cruise_speed, b.cruise_speed);
        assert_eq!(a.boost_impulse, b.boost_impulse);
        assert_eq!(a.charge_rate, b.charge_rate);
        assert_eq!(a.glide_lift, b.glide_lift);
        assert_eq!(a.turn_rate, b.turn_rate);
        assert_eq!(a.weight, b.weight);
    }

    #[test]
    fn from_game_data_matches_direct_computation() {
        let d = data();
        let cache = ActiveEffectiveSpec::from_game_data(&d);
        let direct = effective_machine_spec(
            d.active_machine(),
            d.active_character(),
            &CollectedPatches::default(),
        );
        assert_spec_eq(cache.spec(), &direct);
    }

    #[test]
    fn steady_frames_do_not_recompute() {
        let d = data();
        let patches = CollectedPatches::default();
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        for _ in 0..100 {
            assert!(!cache.refresh_if_needed(&d, &patches));
        }
    }

    #[test]
    fn steady_frames_do_not_reallocate_strings() {
        let d = data();
        let patches = CollectedPatches::default();
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        let id_ptr = cache.spec().id.as_ptr();
        let name_ptr = cache.spec().name.as_ptr();
        for _ in 0..10 {
            cache.refresh_if_needed(&d, &patches);
        }
        assert_eq!(cache.spec().id.as_ptr(), id_ptr);
        assert_eq!(cache.spec().name.as_ptr(), name_ptr);
    }

    #[test]
    fn machine_change_refreshes_immediately() {
        let mut d = data();
        let patches = CollectedPatches::default();
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        if d.machines.len() < 2 {
            return;
        }
        d.active_machine_index = (d.active_machine_index + 1) % d.machines.len();
        assert!(cache.refresh_if_needed(&d, &patches));
        assert_eq!(cache.spec().id, d.active_machine().id);
        assert!(!cache.refresh_if_needed(&d, &patches));
    }

    #[test]
    fn character_change_refreshes_immediately() {
        let mut d = data();
        let patches = CollectedPatches::default();
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        d.cycle_character();
        let changed = d.characters.len() > 1;
        assert_eq!(cache.refresh_if_needed(&d, &patches), changed);
        let direct = effective_machine_spec(d.active_machine(), d.active_character(), &patches);
        assert_spec_eq(cache.spec(), &direct);
    }

    #[test]
    fn patch_pickup_refreshes_and_matches_direct() {
        let d = data();
        let mut patches = CollectedPatches::default();
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        patches.collect(&patch(PatchStat::MaxSpeed, 3.0));
        assert!(cache.refresh_if_needed(&d, &patches));
        let direct = effective_machine_spec(d.active_machine(), d.active_character(), &patches);
        assert_spec_eq(cache.spec(), &direct);
        assert!(!cache.refresh_if_needed(&d, &patches));
    }

    #[test]
    fn patch_reset_refreshes_back_to_base() {
        let d = data();
        let mut patches = CollectedPatches::default();
        let base = ActiveEffectiveSpec::from_game_data(&d).spec().max_speed;
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        patches.collect(&patch(PatchStat::All, 1.0));
        assert!(cache.refresh_if_needed(&d, &patches));
        patches = CollectedPatches::default();
        assert!(cache.refresh_if_needed(&d, &patches));
        assert_eq!(cache.spec().max_speed, base);
    }

    #[test]
    fn needs_refresh_agrees_with_refresh_if_needed() {
        let d = data();
        let mut patches = CollectedPatches::default();
        let mut cache = ActiveEffectiveSpec::from_game_data(&d);
        assert!(!cache.needs_refresh(&d, &patches));
        patches.collect(&patch(PatchStat::TurnRate, 0.5));
        assert!(cache.needs_refresh(&d, &patches));
        assert!(cache.refresh_if_needed(&d, &patches));
        assert!(!cache.needs_refresh(&d, &patches));
    }

    #[test]
    fn shadow_map_sizes_are_powers_of_two() {
        assert!(WASM_SHADOW_MAP_SIZE.is_power_of_two());
        assert!(NATIVE_SHADOW_MAP_SIZE.is_power_of_two());
        let size = recommended_shadow_map_size();
        assert!(size.is_power_of_two());
        #[cfg(not(target_arch = "wasm32"))]
        assert_eq!(size, NATIVE_SHADOW_MAP_SIZE);
        #[cfg(target_arch = "wasm32")]
        assert_eq!(size, WASM_SHADOW_MAP_SIZE);
    }

    #[test]
    fn fog_is_linear_finite_and_starts_at_55_percent() {
        let fog = atmospheric_fog_for_track([0.45, 0.7, 0.95], 800.0);
        match fog.falloff {
            FogFalloff::Linear { start, end } => {
                assert!(start.is_finite() && end.is_finite());
                assert!(start > 0.0 && start < end);
                assert!((start / end - FOG_START_FRACTION).abs() < 1e-5);
                assert!((end - 800.0 * FOG_FAR_RADIUS_MULT).abs() < 1e-3);
            }
            other => panic!("expected linear fog, got {other:?}"),
        }
        assert!(fog.directional_light_exponent.is_finite());
    }

    #[test]
    fn fog_handles_degenerate_inputs() {
        for radius in [f32::NAN, f32::INFINITY, -5.0, 0.0, 1.0e9] {
            let fog = atmospheric_fog_for_track([f32::NAN, -1.0, 5.0], radius);
            let FogFalloff::Linear { start, end } = fog.falloff else {
                panic!("expected linear fog");
            };
            assert!(start.is_finite() && end.is_finite());
            assert!((FOG_MIN_FAR_M..=FOG_MAX_FAR_M).contains(&end));
            let c = fog.color.to_srgba();
            for ch in [c.red, c.green, c.blue] {
                assert!(ch.is_finite() && (0.0..=1.0).contains(&ch));
            }
        }
    }

    #[test]
    fn fog_color_is_sky_tinted() {
        let sky = [0.2, 0.5, 0.9];
        let tinted = fog_color_from_sky(sky);
        for (s, t) in sky.iter().zip(tinted) {
            assert!(t >= *s && t - s <= FOG_HAZE_LIFT + 1e-6);
        }
        // Blue sky stays the dominant channel.
        assert!(tinted[2] > tinted[0]);
    }

    #[test]
    fn plugin_inserts_resources_and_refreshes() {
        let mut app = App::new();
        app.add_plugins(MinimalPlugins)
            .add_plugins(super::super::schedule::StarstrideSchedulePlugin)
            .insert_resource(data())
            .add_plugins(WasmPerfPlugin);
        assert!(app.world().contains_resource::<TerrainSampleCache>());
        assert!(app.world().contains_resource::<HudUpdateThrottle>());
        assert_eq!(
            app.world().resource::<DirectionalLightShadowMap>().size,
            recommended_shadow_map_size()
        );
        let mut patches = CollectedPatches::default();
        patches.collect(&patch(PatchStat::MaxSpeed, 4.0));
        let expected = {
            let d = app.world().resource::<GameData>();
            effective_machine_spec(d.active_machine(), d.active_character(), &patches).max_speed
        };
        app.world_mut().spawn((PlayerRacer, patches));
        app.update();
        let cache = app.world().resource::<ActiveEffectiveSpec>();
        assert_eq!(cache.spec().max_speed, expected);
    }
}
