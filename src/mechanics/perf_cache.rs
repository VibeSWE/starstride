//! Zero-allocation hot-path performance caches.
//!
//! * [`TerrainSampleCache`] — a fixed 256-slot direct-mapped cache of terrain
//!   samples keyed by a 0.5 m XZ grid cell plus a vertical band, so the Sky
//!   Citadel decks, Cavern underpass and surface never alias.
//! * [`HudUpdateThrottle`] — dirty-key tracking and a 20 Hz gate so Bevy UI only
//!   reformats `Text` and re-runs layout when something visible changed.
//! * [`VisibilityCuller`] — XZ distance-squared culling with hysteresis so props
//!   never flicker at the cutoff boundary.
//!
//! Pure math, no heap allocation, no OS APIs — WASM-safe and covered by
//! headless `cargo test`.

use bevy::prelude::*;

use super::terrain::SurfaceKind;

/// Number of slots in the direct-mapped terrain cache.
pub const TERRAIN_CACHE_SLOTS: usize = 256;
/// XZ quantization step in meters.
pub const TERRAIN_CACHE_CELL_M: f32 = 0.5;
/// Above this height a sample belongs to the Sky Citadel band.
pub const SKY_BAND_MIN_Y: f32 = 120.0;
/// Below this height a sample belongs to the Cavern band.
pub const CAVERN_BAND_MAX_Y: f32 = -2.0;

/// Vertical layer a sample belongs to; part of the cache key.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum VerticalBand {
    Surface,
    SkyCitadel,
    Cavern,
}

impl VerticalBand {
    pub fn from_y(y: f32) -> Self {
        if y > SKY_BAND_MIN_Y {
            VerticalBand::SkyCitadel
        } else if y < CAVERN_BAND_MAX_Y {
            VerticalBand::Cavern
        } else {
            VerticalBand::Surface
        }
    }
}

/// A cached terrain query result.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CachedTerrainSample {
    pub height: f32,
    pub normal: Vec3,
    pub surface: SurfaceKind,
    pub biome_label: &'static str,
}

impl CachedTerrainSample {
    pub const EMPTY: Self = Self {
        height: 0.0,
        normal: Vec3::Y,
        surface: SurfaceKind::Road,
        biome_label: "",
    };
}

/// Quantized cache key: `(cell_x, cell_z, band)`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct TerrainCacheKey {
    pub cell_x: i32,
    pub cell_z: i32,
    pub band: VerticalBand,
}

impl TerrainCacheKey {
    /// Quantizes `pos`; returns `None` for non-finite input (never cached).
    pub fn from_pos(pos: Vec3) -> Option<Self> {
        if !pos.is_finite() {
            return None;
        }
        let inv = 1.0 / TERRAIN_CACHE_CELL_M;
        Some(Self {
            cell_x: (pos.x * inv).floor() as i32,
            cell_z: (pos.z * inv).floor() as i32,
            band: VerticalBand::from_y(pos.y),
        })
    }

    /// Slot index in `0..TERRAIN_CACHE_SLOTS`.
    pub fn slot_index(self) -> usize {
        let band = match self.band {
            VerticalBand::Surface => 0u32,
            VerticalBand::SkyCitadel => 1,
            VerticalBand::Cavern => 2,
        };
        let mut h = (self.cell_x as u32).wrapping_mul(0x9E37_79B1);
        h ^= (self.cell_z as u32).wrapping_mul(0x85EB_CA77);
        h ^= band.wrapping_mul(0xC2B2_AE3D);
        h ^= h >> 15;
        h = h.wrapping_mul(0x2C1B_3C6D);
        h ^= h >> 12;
        (h as usize) & (TERRAIN_CACHE_SLOTS - 1)
    }
}

/// One slot of the direct-mapped cache.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TerrainCacheSlot {
    pub key: Option<TerrainCacheKey>,
    pub sample: CachedTerrainSample,
}

impl TerrainCacheSlot {
    pub const EMPTY: Self = Self {
        key: None,
        sample: CachedTerrainSample::EMPTY,
    };
}

/// Fixed-size, heap-free terrain sample cache.
#[derive(Resource, Debug, Clone)]
pub struct TerrainSampleCache {
    slots: [TerrainCacheSlot; TERRAIN_CACHE_SLOTS],
    hits: u64,
    misses: u64,
}

impl Default for TerrainSampleCache {
    fn default() -> Self {
        Self {
            slots: [TerrainCacheSlot::EMPTY; TERRAIN_CACHE_SLOTS],
            hits: 0,
            misses: 0,
        }
    }
}

impl TerrainSampleCache {
    /// Returns the cached sample for `pos`'s cell, or runs `compute` and stores
    /// it (evicting whatever occupied the slot). Non-finite positions always
    /// compute and are never cached.
    pub fn sample_or_insert_with<F: FnOnce() -> CachedTerrainSample>(
        &mut self,
        pos: Vec3,
        compute: F,
    ) -> CachedTerrainSample {
        let Some(key) = TerrainCacheKey::from_pos(pos) else {
            self.misses = self.misses.saturating_add(1);
            return compute();
        };
        let slot = &mut self.slots[key.slot_index()];
        if slot.key == Some(key) {
            self.hits = self.hits.saturating_add(1);
            return slot.sample;
        }
        self.misses = self.misses.saturating_add(1);
        let sample = compute();
        *slot = TerrainCacheSlot {
            key: Some(key),
            sample,
        };
        sample
    }

    /// Invalidates every entry and resets counters (call on track switch).
    pub fn clear(&mut self) {
        self.slots = [TerrainCacheSlot::EMPTY; TERRAIN_CACHE_SLOTS];
        self.hits = 0;
        self.misses = 0;
    }

    pub fn hits(&self) -> u64 {
        self.hits
    }

    pub fn misses(&self) -> u64 {
        self.misses
    }

    /// Fraction of lookups served from cache, `0.0` when empty.
    pub fn hit_rate(&self) -> f32 {
        let total = self.hits + self.misses;
        if total == 0 {
            0.0
        } else {
            (self.hits as f64 / total as f64) as f32
        }
    }

    /// Number of occupied slots.
    pub fn occupied(&self) -> usize {
        self.slots.iter().filter(|s| s.key.is_some()).count()
    }
}

/// Default top telemetry bar refresh interval (20 Hz).
pub const TOP_HUD_INTERVAL_S: f32 = 0.05;

/// Gates HUD text rebuilds so unchanged values never reformat strings or
/// trigger UI layout.
#[derive(Resource, Debug, Clone, PartialEq)]
pub struct HudUpdateThrottle {
    pub elapsed_since_top_hud: f32,
    pub top_hud_interval: f32,
    pub last_kmh_int: u32,
    pub last_alt_int: i32,
    pub last_lit_segments: usize,
    pub last_zone_id: u8,
    pub last_glide_label: &'static str,
    pub last_blink_on: bool,
    /// False until the first blink/label comparison so the first frame draws.
    primed_blink: bool,
    primed_label: bool,
}

impl Default for HudUpdateThrottle {
    fn default() -> Self {
        Self {
            // Start "due" so the first frame always refreshes.
            elapsed_since_top_hud: TOP_HUD_INTERVAL_S,
            top_hud_interval: TOP_HUD_INTERVAL_S,
            last_kmh_int: u32::MAX,
            last_alt_int: i32::MIN,
            last_lit_segments: usize::MAX,
            last_zone_id: u8::MAX,
            last_glide_label: "",
            last_blink_on: false,
            primed_blink: false,
            primed_label: false,
        }
    }
}

impl HudUpdateThrottle {
    /// Accumulates `dt` and returns true when the top HUD is due (or `force`).
    /// Non-finite or negative `dt` is treated as zero.
    pub fn should_refresh_top_hud(&mut self, dt: f32, force: bool) -> bool {
        let dt = if dt.is_finite() && dt > 0.0 { dt } else { 0.0 };
        self.elapsed_since_top_hud += dt;
        let interval = if self.top_hud_interval.is_finite() {
            self.top_hud_interval.max(0.0)
        } else {
            TOP_HUD_INTERVAL_S
        };
        if force || self.elapsed_since_top_hud >= interval {
            self.elapsed_since_top_hud = 0.0;
            true
        } else {
            false
        }
    }

    pub fn speed_digits_changed(&mut self, kmh_int: u32) -> bool {
        Self::swap_changed(&mut self.last_kmh_int, kmh_int)
    }

    pub fn altitude_changed(&mut self, alt_int: i32) -> bool {
        Self::swap_changed(&mut self.last_alt_int, alt_int)
    }

    pub fn lit_segments_changed(&mut self, lit: usize) -> bool {
        Self::swap_changed(&mut self.last_lit_segments, lit)
    }

    pub fn zone_changed(&mut self, zone_id: u8) -> bool {
        Self::swap_changed(&mut self.last_zone_id, zone_id)
    }

    pub fn glide_label_changed(&mut self, label: &'static str) -> bool {
        let changed = !self.primed_label || self.last_glide_label != label;
        self.primed_label = true;
        self.last_glide_label = label;
        changed
    }

    pub fn blink_changed(&mut self, on: bool) -> bool {
        let changed = !self.primed_blink || self.last_blink_on != on;
        self.primed_blink = true;
        self.last_blink_on = on;
        changed
    }

    /// Forces every key dirty and the top HUD due on the next call.
    pub fn reset(&mut self) {
        let interval = self.top_hud_interval;
        *self = Self {
            top_hud_interval: interval,
            elapsed_since_top_hud: interval,
            ..Self::default()
        };
    }

    fn swap_changed<T: PartialEq + Copy>(slot: &mut T, value: T) -> bool {
        if *slot == value {
            false
        } else {
            *slot = value;
            true
        }
    }
}

/// Distance-based visibility culling with hysteresis.
#[derive(Debug, Clone, Copy, Default)]
pub struct VisibilityCuller;

impl VisibilityCuller {
    /// Visible objects stay visible until beyond `show + hysteresis`; hidden
    /// objects appear once within `show`. XZ-only, no `sqrt`. Non-finite
    /// positions keep the current state; invalid radii are treated as `0`.
    pub fn should_be_visible(
        player_pos: Vec3,
        object_pos: Vec3,
        currently_visible: bool,
        show_radius_m: f32,
        hysteresis_m: f32,
    ) -> bool {
        let d2 = Vec2::new(player_pos.x, player_pos.z)
            .distance_squared(Vec2::new(object_pos.x, object_pos.z));
        if !d2.is_finite() {
            return currently_visible;
        }
        let sanitize = |v: f32| if v.is_nan() { 0.0 } else { v.max(0.0) };
        let show = sanitize(show_radius_m);
        let hide = show + sanitize(hysteresis_m);
        if currently_visible {
            d2 <= hide * hide
        } else {
            d2 <= show * show
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(h: f32, label: &'static str) -> CachedTerrainSample {
        CachedTerrainSample {
            height: h,
            normal: Vec3::Y,
            surface: SurfaceKind::Grass,
            biome_label: label,
        }
    }

    #[test]
    fn terrain_cache_hits_same_quantized_cell() {
        let mut c = TerrainSampleCache::default();
        let a = c.sample_or_insert_with(Vec3::new(10.1, 5.0, 20.1), || sample(3.0, "Meadow"));
        let b = c.sample_or_insert_with(Vec3::new(10.4, 6.0, 20.3), || sample(99.0, "Wrong"));
        assert_eq!(a, b);
        assert_eq!(c.hits(), 1);
        assert_eq!(c.misses(), 1);
        assert!((c.hit_rate() - 0.5).abs() < 1e-6);
    }

    #[test]
    fn terrain_cache_misses_adjacent_cell() {
        let mut c = TerrainSampleCache::default();
        c.sample_or_insert_with(Vec3::new(10.1, 0.0, 20.1), || sample(1.0, "A"));
        let b = c.sample_or_insert_with(Vec3::new(10.6, 0.0, 20.1), || sample(2.0, "B"));
        assert_eq!(b.height, 2.0);
        assert_eq!(c.misses(), 2);
    }

    #[test]
    fn vertical_bands_never_collide() {
        let mut c = TerrainSampleCache::default();
        let xz = (300.2, -150.3);
        let surf = c.sample_or_insert_with(Vec3::new(xz.0, 10.0, xz.1), || sample(10.0, "Surface"));
        let sky = c.sample_or_insert_with(Vec3::new(xz.0, 150.0, xz.1), || sample(140.0, "Sky"));
        let cave = c.sample_or_insert_with(Vec3::new(xz.0, -20.0, xz.1), || sample(-25.0, "Cave"));
        assert_eq!(surf.biome_label, "Surface");
        assert_eq!(sky.biome_label, "Sky");
        assert_eq!(cave.biome_label, "Cave");
        assert_eq!(c.misses(), 3);
        // Keys differ, so even if two bands share a slot they cannot alias.
        let k = |y| TerrainCacheKey::from_pos(Vec3::new(xz.0, y, xz.1)).unwrap();
        assert_ne!(k(10.0), k(150.0));
        assert_ne!(k(10.0), k(-20.0));
        assert_ne!(k(150.0), k(-20.0));
    }

    #[test]
    fn band_boundaries() {
        assert_eq!(VerticalBand::from_y(120.0), VerticalBand::Surface);
        assert_eq!(VerticalBand::from_y(120.01), VerticalBand::SkyCitadel);
        assert_eq!(VerticalBand::from_y(-2.0), VerticalBand::Surface);
        assert_eq!(VerticalBand::from_y(-2.01), VerticalBand::Cavern);
    }

    #[test]
    fn clear_resets_entries_and_counters() {
        let mut c = TerrainSampleCache::default();
        let p = Vec3::new(1.0, 0.0, 1.0);
        c.sample_or_insert_with(p, || sample(1.0, "Old"));
        assert_eq!(c.occupied(), 1);
        c.clear();
        assert_eq!(c.occupied(), 0);
        assert_eq!((c.hits(), c.misses()), (0, 0));
        assert_eq!(c.hit_rate(), 0.0);
        let s = c.sample_or_insert_with(p, || sample(2.0, "New"));
        assert_eq!(s.biome_label, "New");
    }

    #[test]
    fn slot_collision_evicts_and_recomputes() {
        let mut c = TerrainSampleCache::default();
        // Find two distinct cells mapping to the same slot.
        let base = TerrainCacheKey::from_pos(Vec3::ZERO).unwrap();
        let mut other = None;
        for i in 1..100_000 {
            let p = Vec3::new(i as f32 * 0.5, 0.0, 0.0);
            let k = TerrainCacheKey::from_pos(p).unwrap();
            if k.slot_index() == base.slot_index() {
                other = Some(p);
                break;
            }
        }
        let other = other.expect("collision exists");
        c.sample_or_insert_with(Vec3::ZERO, || sample(1.0, "A"));
        let b = c.sample_or_insert_with(other, || sample(2.0, "B"));
        assert_eq!(b.biome_label, "B");
        let a = c.sample_or_insert_with(Vec3::ZERO, || sample(3.0, "A2"));
        assert_eq!(a.biome_label, "A2");
        assert_eq!(c.hits(), 0);
    }

    #[test]
    fn slot_index_in_range_for_extreme_cells() {
        for &(x, z) in &[(-800.0, -800.0), (800.0, 800.0), (1e9, -1e9), (0.0, 0.0)] {
            for y in [-50.0, 0.0, 200.0] {
                let k = TerrainCacheKey::from_pos(Vec3::new(x, y, z)).unwrap();
                assert!(k.slot_index() < TERRAIN_CACHE_SLOTS);
            }
        }
    }

    #[test]
    fn terrain_cache_non_finite_never_cached() {
        let mut c = TerrainSampleCache::default();
        for p in [
            Vec3::new(f32::NAN, 0.0, 0.0),
            Vec3::new(0.0, f32::INFINITY, 0.0),
            Vec3::new(0.0, 0.0, f32::NEG_INFINITY),
        ] {
            let s = c.sample_or_insert_with(p, || sample(7.0, "Fallback"));
            assert_eq!(s.height, 7.0);
        }
        assert_eq!(c.occupied(), 0);
        assert_eq!(c.misses(), 3);
        assert!(TerrainCacheKey::from_pos(Vec3::NAN).is_none());
    }

    #[test]
    fn hud_throttle_limits_top_hud_to_20hz() {
        let mut t = HudUpdateThrottle::default();
        let dt = 1.0 / 144.0;
        let mut refreshes = 0;
        for _ in 0..144 {
            if t.should_refresh_top_hud(dt, false) {
                refreshes += 1;
            }
        }
        // ~20 Hz over one second (first frame is due immediately).
        assert!((18..=22).contains(&refreshes), "refreshes = {refreshes}");
    }

    #[test]
    fn hud_throttle_force_and_first_frame() {
        let mut t = HudUpdateThrottle::default();
        assert!(t.should_refresh_top_hud(0.0, false));
        assert!(!t.should_refresh_top_hud(0.001, false));
        assert!(t.should_refresh_top_hud(0.0, true));
        assert!(!t.should_refresh_top_hud(f32::NAN, false));
        assert!(!t.should_refresh_top_hud(-1.0, false));
        assert!(!t.should_refresh_top_hud(f32::INFINITY, false));
        assert!(t.should_refresh_top_hud(0.06, false));
    }

    #[test]
    fn hud_skips_unchanged_speed_and_altitude() {
        let mut t = HudUpdateThrottle::default();
        assert!(t.speed_digits_changed(0));
        assert!(!t.speed_digits_changed(0));
        assert!(t.speed_digits_changed(123));
        assert!(!t.speed_digits_changed(123));
        assert!(t.altitude_changed(0));
        assert!(!t.altitude_changed(0));
        assert!(t.altitude_changed(-5));
        assert!(!t.altitude_changed(-5));
    }

    #[test]
    fn hud_other_dirty_keys_and_reset() {
        let mut t = HudUpdateThrottle::default();
        assert!(t.lit_segments_changed(0));
        assert!(!t.lit_segments_changed(0));
        assert!(t.zone_changed(0));
        assert!(!t.zone_changed(0));
        assert!(t.glide_label_changed(""));
        assert!(!t.glide_label_changed(""));
        assert!(t.glide_label_changed("GLIDE"));
        assert!(t.blink_changed(false));
        assert!(!t.blink_changed(false));
        assert!(t.blink_changed(true));
        t.speed_digits_changed(50);
        t.should_refresh_top_hud(0.0, false);
        t.reset();
        assert!(t.speed_digits_changed(50));
        assert!(t.blink_changed(true));
        assert!(t.glide_label_changed("GLIDE"));
        assert!(t.should_refresh_top_hud(0.0, false));
    }

    #[test]
    fn culler_shows_inside_and_hides_outside() {
        let p = Vec3::ZERO;
        assert!(VisibilityCuller::should_be_visible(
            p,
            Vec3::new(50.0, 0.0, 0.0),
            false,
            100.0,
            10.0
        ));
        assert!(!VisibilityCuller::should_be_visible(
            p,
            Vec3::new(150.0, 0.0, 0.0),
            true,
            100.0,
            10.0
        ));
        // Y is ignored (pure XZ).
        assert!(VisibilityCuller::should_be_visible(
            p,
            Vec3::new(50.0, 1000.0, 0.0),
            false,
            100.0,
            10.0
        ));
    }

    #[test]
    fn culler_hysteresis_band_holds_state() {
        let p = Vec3::ZERO;
        let mid = Vec3::new(0.0, 0.0, 105.0);
        // Between show and show+hysteresis: keeps current state.
        assert!(VisibilityCuller::should_be_visible(
            p, mid, true, 100.0, 10.0
        ));
        assert!(!VisibilityCuller::should_be_visible(
            p, mid, false, 100.0, 10.0
        ));
        // Just past show+hysteresis: hides.
        assert!(!VisibilityCuller::should_be_visible(
            p,
            Vec3::new(0.0, 0.0, 110.5),
            true,
            100.0,
            10.0
        ));
        // Exactly on the boundary stays visible.
        assert!(VisibilityCuller::should_be_visible(
            p,
            Vec3::new(110.0, 0.0, 0.0),
            true,
            100.0,
            10.0
        ));
    }

    #[test]
    fn culler_walk_out_and_back_never_flickers() {
        let player = Vec3::ZERO;
        let mut visible = false;
        let mut toggles = 0;
        let mut step = |x: f32, v: &mut bool| {
            let n = VisibilityCuller::should_be_visible(
                player,
                Vec3::new(x, 0.0, 0.0),
                *v,
                100.0,
                10.0,
            );
            if n != *v {
                toggles += 1;
            }
            *v = n;
        };
        // Jitter around the show boundary.
        for i in 0..50 {
            let x = 100.0 + if i % 2 == 0 { -0.5 } else { 0.5 };
            step(x, &mut visible);
        }
        assert_eq!(toggles, 1);
        assert!(visible);
    }

    #[test]
    fn culler_nan_inf_safety() {
        let p = Vec3::ZERO;
        let o = Vec3::new(10.0, 0.0, 0.0);
        for cur in [true, false] {
            assert_eq!(
                VisibilityCuller::should_be_visible(Vec3::NAN, o, cur, 100.0, 10.0),
                cur
            );
            assert_eq!(
                VisibilityCuller::should_be_visible(p, Vec3::INFINITY, cur, 100.0, 10.0),
                cur
            );
        }
        // NaN/negative radii collapse to 0: only zero-distance objects show.
        assert!(!VisibilityCuller::should_be_visible(
            p,
            o,
            false,
            f32::NAN,
            f32::NAN
        ));
        assert!(!VisibilityCuller::should_be_visible(p, o, true, -5.0, -5.0));
        assert!(VisibilityCuller::should_be_visible(
            p,
            p,
            false,
            f32::NAN,
            0.0
        ));
        // Infinite radius shows everything finite.
        assert!(VisibilityCuller::should_be_visible(
            p,
            Vec3::new(1e6, 0.0, 0.0),
            false,
            f32::INFINITY,
            0.0
        ));
    }
}
