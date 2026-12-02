//! 2D spatial hash grid and LOD / chunk streaming coordinator.
//!
//! Pure Rust, WASM-safe (no OS APIs). All distances are measured on the
//! horizontal XZ plane; the Y component of positions is ignored.

use std::collections::HashMap;

use bevy::prelude::*;

/// Default uniform cell size (meters) for [`SpatialGrid`].
pub const DEFAULT_CELL_SIZE: f32 = 64.0;

/// Level-of-detail tier for a world object relative to the player.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
pub enum LodTier {
    #[default]
    Near,
    Mid,
    Far,
    Culled,
}

/// Horizontal distance thresholds (meters) for each LOD tier.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LodConfig {
    pub near_radius: f32,
    pub mid_radius: f32,
    pub far_radius: f32,
}

impl Default for LodConfig {
    fn default() -> Self {
        Self {
            near_radius: 180.0,
            mid_radius: 420.0,
            far_radius: 900.0,
        }
    }
}

impl LodConfig {
    /// Classify a horizontal distance into a tier (boundaries inclusive).
    pub fn tier_for_distance(&self, dist: f32) -> LodTier {
        if dist <= self.near_radius {
            LodTier::Near
        } else if dist <= self.mid_radius {
            LodTier::Mid
        } else if dist <= self.far_radius {
            LodTier::Far
        } else {
            LodTier::Culled
        }
    }
}

/// Horizontal (XZ-plane) distance between two points.
#[inline]
pub fn horizontal_distance(a: Vec3, b: Vec3) -> f32 {
    Vec2::new(a.x - b.x, a.z - b.z).length()
}

/// Cell coordinate containing `pos` for a given `cell_size`.
#[inline]
pub fn cell_of(pos: Vec3, cell_size: f32) -> (i32, i32) {
    (
        (pos.x / cell_size).floor() as i32,
        (pos.z / cell_size).floor() as i32,
    )
}

/// Uniform 2D hash grid over the XZ plane.
#[derive(Debug, Clone)]
pub struct SpatialGrid<T> {
    cell_size: f32,
    cells: HashMap<(i32, i32), Vec<(Vec3, T)>>,
    count: usize,
}

impl<T> Default for SpatialGrid<T> {
    fn default() -> Self {
        Self::new(DEFAULT_CELL_SIZE)
    }
}

impl<T> SpatialGrid<T> {
    /// Create a grid. Non-finite or non-positive sizes fall back to [`DEFAULT_CELL_SIZE`].
    pub fn new(cell_size: f32) -> Self {
        let cell_size = if cell_size.is_finite() && cell_size > 0.0 {
            cell_size
        } else {
            DEFAULT_CELL_SIZE
        };
        Self {
            cell_size,
            cells: HashMap::new(),
            count: 0,
        }
    }

    pub fn cell_size(&self) -> f32 {
        self.cell_size
    }

    pub fn insert(&mut self, pos: Vec3, item: T) {
        let key = cell_of(pos, self.cell_size);
        self.cells.entry(key).or_default().push((pos, item));
        self.count += 1;
    }

    /// Calls `f` for every stored entry whose cell overlaps the query square.
    /// Each entry lives in exactly one cell, so no duplicates are produced.
    fn for_each_candidate<'a>(
        &'a self,
        center: Vec3,
        radius: f32,
        mut f: impl FnMut(&'a Vec3, &'a T),
    ) {
        if radius.is_nan() || radius < 0.0 || self.count == 0 {
            return;
        }
        let (min_x, min_z) = cell_of(center - Vec3::new(radius, 0.0, radius), self.cell_size);
        let (max_x, max_z) = cell_of(center + Vec3::new(radius, 0.0, radius), self.cell_size);
        let span = (max_x as i64 - min_x as i64 + 1) * (max_z as i64 - min_z as i64 + 1);
        if span as usize > self.cells.len() {
            // Query covers more cells than are populated: scan occupied cells only.
            for (&(cx, cz), bucket) in &self.cells {
                if (min_x..=max_x).contains(&cx) && (min_z..=max_z).contains(&cz) {
                    bucket.iter().for_each(|(p, t)| f(p, t));
                }
            }
        } else {
            for cx in min_x..=max_x {
                for cz in min_z..=max_z {
                    if let Some(bucket) = self.cells.get(&(cx, cz)) {
                        bucket.iter().for_each(|(p, t)| f(p, t));
                    }
                }
            }
        }
    }

    /// All items whose horizontal distance to `center` is `<= radius`.
    pub fn query_radius(&self, center: Vec3, radius: f32) -> Vec<&T> {
        let mut out = Vec::new();
        self.for_each_candidate(center, radius, |p, t| {
            if horizontal_distance(*p, center) <= radius {
                out.push(t);
            }
        });
        out
    }

    /// Closest item within `max_radius` (horizontal), with its distance.
    pub fn nearest(&self, center: Vec3, max_radius: f32) -> Option<(&T, f32)> {
        let mut best: Option<(&T, f32)> = None;
        self.for_each_candidate(center, max_radius, |p, t| {
            let d = horizontal_distance(*p, center);
            if d <= max_radius && best.is_none_or(|(_, bd)| d < bd) {
                best = Some((t, d));
            }
        });
        best
    }

    pub fn clear(&mut self) {
        self.cells.clear();
        self.count = 0;
    }

    pub fn len(&self) -> usize {
        self.count
    }

    pub fn is_empty(&self) -> bool {
        self.count == 0
    }
}

/// Tracks which streaming chunk the player occupies.
#[derive(Resource, Debug, Clone)]
pub struct ChunkStreamingState {
    pub chunk_size: f32,
    pub current_chunk: (i32, i32),
    pub lod: LodConfig,
}

impl Default for ChunkStreamingState {
    fn default() -> Self {
        Self::new(DEFAULT_CELL_SIZE)
    }
}

impl ChunkStreamingState {
    pub fn new(chunk_size: f32) -> Self {
        let chunk_size = if chunk_size.is_finite() && chunk_size > 0.0 {
            chunk_size
        } else {
            DEFAULT_CELL_SIZE
        };
        Self {
            chunk_size,
            current_chunk: (0, 0),
            lod: LodConfig::default(),
        }
    }

    pub fn chunk_of(&self, pos: Vec3) -> (i32, i32) {
        cell_of(pos, self.chunk_size)
    }

    /// Update the tracked chunk; returns `true` if the player crossed into a new chunk.
    pub fn update_player(&mut self, player_pos: Vec3) -> bool {
        let c = self.chunk_of(player_pos);
        let changed = c != self.current_chunk;
        self.current_chunk = c;
        changed
    }

    /// The `(2 * view_chunks + 1)^2` chunks centered on the player's chunk.
    pub fn active_chunks(&self, player_pos: Vec3, view_chunks: i32) -> Vec<(i32, i32)> {
        let r = view_chunks.max(0);
        let (px, pz) = self.chunk_of(player_pos);
        let side = (2 * r + 1) as usize;
        let mut out = Vec::with_capacity(side * side);
        for dx in -r..=r {
            for dz in -r..=r {
                out.push((px + dx, pz + dz));
            }
        }
        out
    }

    /// LOD tier for `target_pos` as seen from `player_pos` (horizontal distance).
    pub fn classify_lod(&self, player_pos: Vec3, target_pos: Vec3, cfg: &LodConfig) -> LodTier {
        cfg.tier_for_distance(horizontal_distance(player_pos, target_pos))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    fn lcg(seed: &mut u64) -> f32 {
        *seed = seed
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        ((*seed >> 33) as f32) / ((1u64 << 31) as f32)
    }

    #[test]
    fn insert_len_clear() {
        let mut g = SpatialGrid::new(64.0);
        assert!(g.is_empty());
        g.insert(Vec3::ZERO, 1);
        g.insert(Vec3::new(500.0, 3.0, -500.0), 2);
        assert_eq!(g.len(), 2);
        g.clear();
        assert!(g.is_empty());
        assert!(g.query_radius(Vec3::ZERO, 1_000.0).is_empty());
    }

    #[test]
    fn invalid_cell_size_falls_back() {
        let g: SpatialGrid<u8> = SpatialGrid::new(-3.0);
        assert_eq!(g.cell_size(), DEFAULT_CELL_SIZE);
        let g: SpatialGrid<u8> = SpatialGrid::new(f32::NAN);
        assert_eq!(g.cell_size(), DEFAULT_CELL_SIZE);
    }

    #[test]
    fn query_across_negative_positive_boundaries() {
        let mut g = SpatialGrid::new(64.0);
        g.insert(Vec3::new(-1.0, 0.0, -1.0), "nn");
        g.insert(Vec3::new(1.0, 0.0, -1.0), "pn");
        g.insert(Vec3::new(-1.0, 0.0, 1.0), "np");
        g.insert(Vec3::new(1.0, 0.0, 1.0), "pp");
        g.insert(Vec3::new(-64.0, 0.0, 0.0), "edge");
        let mut r: Vec<_> = g
            .query_radius(Vec3::ZERO, 2.0)
            .into_iter()
            .copied()
            .collect();
        r.sort();
        assert_eq!(r, vec!["nn", "np", "pn", "pp"]);
        assert_eq!(
            g.query_radius(Vec3::new(-63.5, 0.0, 0.0), 1.0),
            vec![&"edge"]
        );
    }

    #[test]
    fn exact_distance_filtering_ignores_y() {
        let mut g = SpatialGrid::new(10.0);
        g.insert(Vec3::new(5.0, 100.0, 0.0), 'a'); // exactly 5 horizontally
        g.insert(Vec3::new(3.0, -50.0, 4.0), 'b'); // exactly 5
        g.insert(Vec3::new(3.6, 0.0, 3.6), 'c'); // ~5.09, inside square but outside circle
        let mut r: Vec<_> = g
            .query_radius(Vec3::ZERO, 5.0)
            .into_iter()
            .copied()
            .collect();
        r.sort();
        assert_eq!(r, vec!['a', 'b']);
        assert!(g.query_radius(Vec3::ZERO, -1.0).is_empty());
    }

    #[test]
    fn no_duplicates_for_large_radius() {
        let mut g = SpatialGrid::new(8.0);
        for i in 0..50 {
            g.insert(Vec3::new(i as f32 * 3.0 - 75.0, 0.0, -(i as f32)), i);
        }
        let r = g.query_radius(Vec3::ZERO, 10_000.0);
        assert_eq!(r.len(), 50);
        let set: HashSet<_> = r.into_iter().collect();
        assert_eq!(set.len(), 50);
    }

    #[test]
    fn nearest_is_accurate() {
        let mut g = SpatialGrid::new(64.0);
        g.insert(Vec3::new(100.0, 0.0, 0.0), 1);
        g.insert(Vec3::new(-30.0, 0.0, 40.0), 2); // 50
        g.insert(Vec3::new(0.0, 0.0, -70.0), 3);
        g.insert(Vec3::new(130.0, 0.0, 0.0), 4); // across cell boundary
        let (item, d) = g.nearest(Vec3::ZERO, 500.0).unwrap();
        assert_eq!(*item, 2);
        assert!((d - 50.0).abs() < 1e-4);
        let (item, d) = g.nearest(Vec3::new(128.0, 0.0, 0.0), 500.0).unwrap();
        assert_eq!(*item, 4);
        assert!((d - 2.0).abs() < 1e-4);
    }

    #[test]
    fn nearest_respects_max_radius() {
        let mut g = SpatialGrid::new(64.0);
        g.insert(Vec3::new(100.0, 0.0, 0.0), ());
        assert!(g.nearest(Vec3::ZERO, 99.0).is_none());
        assert!(g.nearest(Vec3::ZERO, 100.0).is_some());
        let empty: SpatialGrid<()> = SpatialGrid::new(64.0);
        assert!(empty.nearest(Vec3::ZERO, 1e6).is_none());
    }

    #[test]
    fn stress_1000_items_matches_brute_force() {
        let mut seed = 0xC0FFEE_u64;
        let mut g = SpatialGrid::new(64.0);
        let mut pts = Vec::new();
        for i in 0..1_000usize {
            let p = Vec3::new(
                lcg(&mut seed) * 1600.0 - 800.0,
                0.0,
                lcg(&mut seed) * 1600.0 - 800.0,
            );
            pts.push(p);
            g.insert(p, i);
        }
        assert_eq!(g.len(), 1_000);
        for q in 0..50 {
            let c = Vec3::new(
                lcg(&mut seed) * 1600.0 - 800.0,
                0.0,
                lcg(&mut seed) * 1600.0 - 800.0,
            );
            let radius = 20.0 + q as f32 * 8.0;
            let mut got: Vec<usize> = g.query_radius(c, radius).into_iter().copied().collect();
            got.sort_unstable();
            let want: Vec<usize> = (0..pts.len())
                .filter(|&i| horizontal_distance(pts[i], c) <= radius)
                .collect();
            assert_eq!(got, want);

            let brute = pts
                .iter()
                .map(|p| horizontal_distance(*p, c))
                .filter(|d| *d <= radius)
                .fold(f32::INFINITY, f32::min);
            match g.nearest(c, radius) {
                Some((_, d)) => assert_eq!(d, brute),
                None => assert!(brute.is_infinite()),
            }
        }
    }

    #[test]
    fn lod_default_thresholds() {
        let cfg = LodConfig::default();
        let s = ChunkStreamingState::default();
        let p = Vec3::ZERO;
        let at = |x: f32| s.classify_lod(p, Vec3::new(x, 40.0, 0.0), &cfg);
        assert_eq!(at(0.0), LodTier::Near);
        assert_eq!(at(180.0), LodTier::Near);
        assert_eq!(at(180.5), LodTier::Mid);
        assert_eq!(at(420.0), LodTier::Mid);
        assert_eq!(at(421.0), LodTier::Far);
        assert_eq!(at(900.0), LodTier::Far);
        assert_eq!(at(900.5), LodTier::Culled);
        assert_eq!(at(1_600.0), LodTier::Culled);
    }

    #[test]
    fn active_chunk_count_is_square() {
        let s = ChunkStreamingState::new(64.0);
        for r in 0..5 {
            let chunks = s.active_chunks(Vec3::new(-10.0, 0.0, 200.0), r);
            let side = (2 * r + 1) as usize;
            assert_eq!(chunks.len(), side * side);
            let set: HashSet<_> = chunks.iter().collect();
            assert_eq!(set.len(), chunks.len());
            assert!(chunks.contains(&(-1, 3)));
        }
        assert_eq!(s.active_chunks(Vec3::ZERO, -2).len(), 1);
    }

    #[test]
    fn update_player_detects_chunk_crossing() {
        let mut s = ChunkStreamingState::new(64.0);
        assert!(!s.update_player(Vec3::new(10.0, 0.0, 10.0)));
        assert!(s.update_player(Vec3::new(-0.1, 0.0, 10.0)));
        assert_eq!(s.current_chunk, (-1, 0));
        assert!(!s.update_player(Vec3::new(-63.9, 0.0, 63.9)));
    }
}
