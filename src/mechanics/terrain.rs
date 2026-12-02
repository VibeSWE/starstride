//! Multi-biome terrain, surface, slope and updraft physics.
//!
//! Pure, deterministic, WASM-safe math for the Grand City Trial Island: analytic
//! height fields per biome, finite-difference surface normals, surface grip/speed
//! modifiers, a floating Sky Garden deck and thermal updraft columns. No rendering,
//! no I/O — everything here is covered by headless `cargo test`.
//!
//! Coordinate contract: the island spans 520 m (`x, z ∈ [-260, 260]`), `+y` is up,
//! and 2D region centers below are given as `(x, z)`.

use bevy::prelude::*;

/// Half-extent of the 520 m Grand City Trial Island.
pub const ISLAND_HALF_EXTENT: f32 = 260.0;

/// City Downtown plaza center `(x, z)` and radius.
pub const CITY_CENTER: Vec2 = Vec2::new(0.0, 0.0);
pub const CITY_RADIUS: f32 = 85.0;

/// Whisperwood Forest (NW) center and radius; rolling hills `0..12 m`.
pub const FOREST_CENTER: Vec2 = Vec2::new(-125.0, -110.0);
pub const FOREST_RADIUS: f32 = 80.0;
pub const FOREST_MAX_HEIGHT: f32 = 12.0;

/// Magma Volcano (NE) region center and radius.
pub const VOLCANO_REGION_CENTER: Vec2 = Vec2::new(125.0, -110.0);
pub const VOLCANO_REGION_RADIUS: f32 = 85.0;
/// Volcanic cone summit center, rim height, crater and base radii.
pub const VOLCANO_PEAK_CENTER: Vec2 = Vec2::new(135.0, -120.0);
pub const VOLCANO_RIM_HEIGHT: f32 = 44.0;
pub const VOLCANO_CRATER_FLOOR: f32 = 36.0;
pub const VOLCANO_CRATER_RADIUS: f32 = 12.0;
pub const VOLCANO_BASE_RADIUS: f32 = 75.0;
pub const VOLCANO_TERRACE_STEP: f32 = 4.0;

/// Volcano thermal updraft column that lifts gliders up to the Sky Garden.
pub const VOLCANO_UPDRAFT_CENTER: Vec3 = Vec3::new(135.0, 10.0, -120.0);
pub const VOLCANO_UPDRAFT_RADIUS: f32 = 20.0;
pub const VOLCANO_UPDRAFT_TOP_Y: f32 = 72.0;
/// Exceeds the heaviest machine gravity (32 m/s²) so every machine can soar.
pub const VOLCANO_UPDRAFT_LIFT: f32 = 42.0;

/// Redrock Mountain / Western Frontier (SW) region and high mesa.
pub const WESTERN_CENTER: Vec2 = Vec2::new(-125.0, 115.0);
pub const WESTERN_RADIUS: f32 = 85.0;
pub const MESA_CENTER: Vec2 = Vec2::new(-160.0, 145.0);
pub const MESA_HEIGHT: f32 = 36.0;
pub const MESA_TOP_RADIUS: f32 = 18.0;
pub const MESA_BASE_RADIUS: f32 = 70.0;
pub const MESA_TERRACE_STEP: f32 = 6.0;

/// Coastal Harbor (SE) center and radius; beach slope `0..4 m`.
pub const HARBOR_CENTER: Vec2 = Vec2::new(125.0, 115.0);
pub const HARBOR_RADIUS: f32 = 80.0;
pub const HARBOR_MAX_HEIGHT: f32 = 4.0;
/// Outer ring of the harbor (distance from center) paved with wooden docks.
pub const HARBOR_DOCK_START: f32 = 62.0;

/// Floating Sky Garden deck.
pub const SKY_GARDEN_CENTER: Vec2 = Vec2::new(0.0, -35.0);
pub const SKY_GARDEN_DECK_Y: f32 = 60.0;
pub const SKY_GARDEN_RADIUS: f32 = 38.0;
/// Racers above this altitude (and inside the deck radius) land on the deck.
pub const SKY_GARDEN_CATCH_Y: f32 = 54.0;

/// Crystal Cavern corridor endpoints, half-width and sunken floor depth.
pub const CAVERN_START: Vec2 = Vec2::new(-60.0, -85.0);
pub const CAVERN_END: Vec2 = Vec2::new(60.0, -85.0);
pub const CAVERN_HALF_WIDTH: f32 = 14.0;
pub const CAVERN_FLOOR_DEPTH: f32 = 2.0;

/// City parking ramp footprint (`x` along the incline) and top height.
pub const PARKING_RAMP_X: (f32, f32) = (40.0, 70.0);
pub const PARKING_RAMP_Z: (f32, f32) = (20.0, 40.0);
pub const PARKING_RAMP_HEIGHT: f32 = 6.0;

/// Finite-difference step used for analytic surface normals.
const NORMAL_EPSILON: f32 = 0.25;

/// Named biome regions of the island.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum BiomeId {
    City,
    Forest,
    Volcano,
    Western,
    Harbor,
    SkyGarden,
    Cavern,
}

/// Driving surface material.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SurfaceKind {
    Road,
    Grass,
    Ice,
    Sand,
    LavaRock,
    Wood,
    SkyDeck,
}

/// Multipliers a surface applies to handling, top speed and boost charge rate.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SurfaceProperties {
    pub grip_mult: f32,
    pub speed_mult: f32,
    pub charge_mult: f32,
}

impl SurfaceKind {
    pub const ALL: [SurfaceKind; 7] = [
        SurfaceKind::Road,
        SurfaceKind::Grass,
        SurfaceKind::Ice,
        SurfaceKind::Sand,
        SurfaceKind::LavaRock,
        SurfaceKind::Wood,
        SurfaceKind::SkyDeck,
    ];

    pub fn properties(self) -> SurfaceProperties {
        let (grip_mult, speed_mult, charge_mult) = match self {
            SurfaceKind::Road => (1.0, 1.0, 1.0),
            SurfaceKind::Grass => (0.9, 0.92, 1.0),
            SurfaceKind::Ice => (0.45, 1.08, 0.85),
            SurfaceKind::Sand => (0.8, 0.88, 1.1),
            SurfaceKind::LavaRock => (0.95, 0.97, 1.15),
            SurfaceKind::Wood => (1.0, 1.02, 1.0),
            SurfaceKind::SkyDeck => (1.05, 1.05, 1.05),
        };
        SurfaceProperties {
            grip_mult,
            speed_mult,
            charge_mult,
        }
    }
}

/// Vertical thermal column that pushes racers upward.
#[derive(Debug, Clone, PartialEq)]
pub struct UpdraftZone {
    /// Base of the column (`y` is the lowest altitude that receives lift).
    pub center: Vec3,
    /// Horizontal radius of the column.
    pub radius: f32,
    /// Altitude where lift has faded to zero.
    pub top_y: f32,
    /// Peak upward acceleration (m/s²) at the column core.
    pub lift_accel: f32,
}

impl UpdraftZone {
    /// Distance below `top_y` over which lift fades out, so gliders crest smoothly.
    const TOP_FADE: f32 = 8.0;

    /// Upward acceleration at `pos`, or `0.0` outside the column.
    pub fn lift_at(&self, pos: Vec3) -> f32 {
        if self.radius <= 0.0 || pos.y < self.center.y || pos.y > self.top_y {
            return 0.0;
        }
        let horizontal = Vec2::new(pos.x - self.center.x, pos.z - self.center.z).length();
        if horizontal > self.radius {
            return 0.0;
        }
        // Strong core, softer edge (never below 40% inside the column).
        let radial = 1.0 - 0.6 * smoothstep(0.0, 1.0, horizontal / self.radius);
        let vertical = ((self.top_y - pos.y) / Self::TOP_FADE).clamp(0.0, 1.0);
        self.lift_accel * radial * vertical
    }
}

/// Result of querying the terrain beneath a racer.
#[derive(Debug, Clone, PartialEq)]
pub struct TerrainSample {
    pub height: f32,
    pub normal: Vec3,
    pub biome: BiomeId,
    pub surface: SurfaceKind,
}

impl TerrainSample {
    pub fn properties(&self) -> SurfaceProperties {
        self.surface.properties()
    }
}

/// Elevated deck surface (e.g. the Sky Garden) caught only by high-altitude racers.
#[derive(Debug, Clone, PartialEq)]
pub struct FloatingDeck {
    pub center: Vec2,
    pub radius: f32,
    pub deck_y: f32,
    pub catch_y: f32,
    pub biome: BiomeId,
    pub surface: SurfaceKind,
}

impl FloatingDeck {
    pub fn catches(&self, x: f32, y: f32, z: f32) -> bool {
        y > self.catch_y && Vec2::new(x, z).distance(self.center) <= self.radius
    }
}

#[derive(Debug, Clone, PartialEq)]
enum TerrainShape {
    Flat { height: f32, surface: SurfaceKind },
    GrandIsland,
}

/// Queryable terrain height field with biomes, surfaces, floating decks and updrafts.
#[derive(Resource, Debug, Clone, PartialEq)]
pub struct TerrainField {
    shape: TerrainShape,
    pub updrafts: Vec<UpdraftZone>,
    pub decks: Vec<FloatingDeck>,
}

impl Default for TerrainField {
    fn default() -> Self {
        Self::flat(SurfaceKind::Road)
    }
}

impl TerrainField {
    /// Infinite flat plane at `y = 0` — the safe fallback for any track.
    pub fn flat(surface: SurfaceKind) -> Self {
        Self {
            shape: TerrainShape::Flat {
                height: 0.0,
                surface,
            },
            updrafts: Vec::new(),
            decks: Vec::new(),
        }
    }

    /// The 520 m Grand City Trial Island with all biomes, the Sky Garden and the volcano thermal.
    pub fn grand_island() -> Self {
        Self {
            shape: TerrainShape::GrandIsland,
            updrafts: vec![UpdraftZone {
                center: VOLCANO_UPDRAFT_CENTER,
                radius: VOLCANO_UPDRAFT_RADIUS,
                top_y: VOLCANO_UPDRAFT_TOP_Y,
                lift_accel: VOLCANO_UPDRAFT_LIFT,
            }],
            decks: vec![FloatingDeck {
                center: SKY_GARDEN_CENTER,
                radius: SKY_GARDEN_RADIUS,
                deck_y: SKY_GARDEN_DECK_Y,
                catch_y: SKY_GARDEN_CATCH_Y,
                biome: BiomeId::SkyGarden,
                surface: SurfaceKind::SkyDeck,
            }],
        }
    }

    /// Ground elevation at `(x, z)` (ignores floating decks).
    pub fn height_at(&self, x: f32, z: f32) -> f32 {
        match self.shape {
            TerrainShape::Flat { height, .. } => height,
            TerrainShape::GrandIsland => island_height(x, z),
        }
    }

    /// Unit ground normal at `(x, z)` via central finite differences.
    pub fn normal_at(&self, x: f32, z: f32) -> Vec3 {
        let e = NORMAL_EPSILON;
        let dx = self.height_at(x + e, z) - self.height_at(x - e, z);
        let dz = self.height_at(x, z + e) - self.height_at(x, z - e);
        Vec3::new(-dx, 2.0 * e, -dz).normalize_or(Vec3::Y)
    }

    /// Ground biome at `(x, z)`.
    pub fn biome_at(&self, x: f32, z: f32) -> BiomeId {
        match self.shape {
            TerrainShape::Flat { .. } => BiomeId::City,
            TerrainShape::GrandIsland => island_biome(Vec2::new(x, z)),
        }
    }

    /// Ground surface at `(x, z)`.
    pub fn surface_at(&self, x: f32, z: f32) -> SurfaceKind {
        match self.shape {
            TerrainShape::Flat { surface, .. } => surface,
            TerrainShape::GrandIsland => island_surface(Vec2::new(x, z)),
        }
    }

    /// Ground sample beneath `pos` (height, normal, biome, surface). Ignores `pos.y`.
    pub fn sample(&self, pos: Vec3) -> TerrainSample {
        TerrainSample {
            height: self.height_at(pos.x, pos.z),
            normal: self.normal_at(pos.x, pos.z),
            biome: self.biome_at(pos.x, pos.z),
            surface: self.surface_at(pos.x, pos.z),
        }
    }

    /// Altitude-aware sample: returns a floating deck (e.g. the Sky Garden at `y = 60 m`)
    /// when the racer is above its catch altitude and inside its radius, otherwise the ground.
    pub fn sample_for_altitude(&self, x: f32, y: f32, z: f32) -> TerrainSample {
        if let Some(deck) = self.decks.iter().find(|deck| deck.catches(x, y, z)) {
            return TerrainSample {
                height: deck.deck_y,
                normal: Vec3::Y,
                biome: deck.biome,
                surface: deck.surface,
            };
        }
        self.sample(Vec3::new(x, y, z))
    }

    /// Total upward acceleration from every updraft column containing `pos`.
    pub fn sample_updraft(&self, pos: Vec3) -> f32 {
        self.updrafts.iter().map(|zone| zone.lift_at(pos)).sum()
    }
}

/// Orientation that keeps a hover machine's heading (`yaw`, same convention as
/// `HoverKinematics`) while tilting its up-axis onto `surface_normal`, plus a local bank roll.
/// On flat ground this equals `Quat::from_euler(EulerRot::YXZ, yaw, 0.0, bank_roll)`.
pub fn slope_alignment_quat(yaw: f32, surface_normal: Vec3, bank_roll: f32) -> Quat {
    let normal = surface_normal.normalize_or(Vec3::Y);
    let normal = if normal.y <= 0.0 { Vec3::Y } else { normal };
    let tilt = Quat::from_rotation_arc(Vec3::Y, normal);
    (tilt * Quat::from_rotation_y(yaw) * Quat::from_rotation_z(bank_roll)).normalize()
}

/// Frame-rate independent smoothing toward a target orientation (`sharpness` in 1/s).
pub fn smooth_alignment(current: Quat, target: Quat, sharpness: f32, dt: f32) -> Quat {
    let t = 1.0 - (-sharpness.max(0.0) * dt.max(0.0)).exp();
    current.slerp(target, t.clamp(0.0, 1.0)).normalize()
}

// ---------------------------------------------------------------------------
// Grand Island analytic height field
// ---------------------------------------------------------------------------

fn smoothstep(edge0: f32, edge1: f32, x: f32) -> f32 {
    let t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

/// Smooth "stairs": flat treads joined by smooth risers, continuous everywhere.
fn terrace(height: f32, step: f32) -> f32 {
    let t = height / step;
    let base = t.floor();
    step * (base + smoothstep(0.0, 1.0, t - base))
}

/// Weight that is 1 inside `radius - blend` and fades to 0 at `radius`.
fn region_weight(dist: f32, radius: f32, blend: f32) -> f32 {
    1.0 - smoothstep(radius - blend, radius, dist)
}

fn distance_to_segment(p: Vec2, a: Vec2, b: Vec2) -> f32 {
    let ab = b - a;
    let t = ((p - a).dot(ab) / ab.length_squared()).clamp(0.0, 1.0);
    p.distance(a + ab * t)
}

fn city_ramp_height(x: f32, z: f32) -> f32 {
    let (x0, x1) = PARKING_RAMP_X;
    let (z0, z1) = PARKING_RAMP_Z;
    // Soft 4 m shoulders along the ramp sides keep normals well-behaved.
    let side = smoothstep(z0 - 4.0, z0, z) * (1.0 - smoothstep(z1, z1 + 4.0, z));
    // Rises along +x, then a short flat top deck before dropping back down.
    let rise = smoothstep(x0, x1, x) * (1.0 - smoothstep(x1 + 6.0, x1 + 18.0, x));
    PARKING_RAMP_HEIGHT * rise * side
}

fn forest_height(p: Vec2) -> f32 {
    let w = region_weight(p.distance(FOREST_CENTER), FOREST_RADIUS, 20.0);
    if w <= 0.0 {
        return 0.0;
    }
    let local = p - FOREST_CENTER;
    let rolling = 0.5 + 0.5 * (local.x * 0.06).sin() * (local.y * 0.05).cos();
    FOREST_MAX_HEIGHT * rolling * w
}

fn volcano_height(p: Vec2) -> f32 {
    let r = p.distance(VOLCANO_PEAK_CENTER);
    if r >= VOLCANO_BASE_RADIUS {
        return 0.0;
    }
    if r <= VOLCANO_CRATER_RADIUS {
        // Bowl-shaped crater dipping from the rim down to the crater floor.
        let t = r / VOLCANO_CRATER_RADIUS;
        return VOLCANO_CRATER_FLOOR + (VOLCANO_RIM_HEIGHT - VOLCANO_CRATER_FLOOR) * t * t;
    }
    let t = (r - VOLCANO_CRATER_RADIUS) / (VOLCANO_BASE_RADIUS - VOLCANO_CRATER_RADIUS);
    let cone = VOLCANO_RIM_HEIGHT * (1.0 - t);
    terrace(cone, VOLCANO_TERRACE_STEP)
}

fn mesa_height(p: Vec2) -> f32 {
    let r = p.distance(MESA_CENTER);
    if r <= MESA_TOP_RADIUS {
        return MESA_HEIGHT;
    }
    if r >= MESA_BASE_RADIUS {
        return 0.0;
    }
    let t = (r - MESA_TOP_RADIUS) / (MESA_BASE_RADIUS - MESA_TOP_RADIUS);
    terrace(MESA_HEIGHT * (1.0 - t), MESA_TERRACE_STEP)
}

fn harbor_height(p: Vec2) -> f32 {
    let d = p.distance(HARBOR_CENTER);
    HARBOR_MAX_HEIGHT * smoothstep(0.0, 1.0, 1.0 - d / HARBOR_RADIUS)
}

fn cavern_offset(p: Vec2) -> f32 {
    let d = distance_to_segment(p, CAVERN_START, CAVERN_END);
    -CAVERN_FLOOR_DEPTH * region_weight(d, CAVERN_HALF_WIDTH, 8.0)
}

fn island_height(x: f32, z: f32) -> f32 {
    let p = Vec2::new(x, z);
    city_ramp_height(x, z)
        + forest_height(p)
        + volcano_height(p)
        + mesa_height(p)
        + harbor_height(p)
        + cavern_offset(p)
}

fn island_biome(p: Vec2) -> BiomeId {
    if distance_to_segment(p, CAVERN_START, CAVERN_END) <= CAVERN_HALF_WIDTH {
        return BiomeId::Cavern;
    }
    if p.distance(CITY_CENTER) <= CITY_RADIUS {
        return BiomeId::City;
    }
    // Pick the region whose (radius-normalized) center is closest; this also
    // assigns the wild land between regions to its nearest neighbour.
    let regions = [
        (BiomeId::Forest, FOREST_CENTER, FOREST_RADIUS),
        (
            BiomeId::Volcano,
            VOLCANO_REGION_CENTER,
            VOLCANO_REGION_RADIUS,
        ),
        (BiomeId::Western, WESTERN_CENTER, WESTERN_RADIUS),
        (BiomeId::Harbor, HARBOR_CENTER, HARBOR_RADIUS),
        (BiomeId::City, CITY_CENTER, CITY_RADIUS),
    ];
    regions
        .iter()
        .map(|&(id, center, radius)| (id, p.distance(center) / radius))
        .min_by(|a, b| a.1.total_cmp(&b.1))
        .map_or(BiomeId::City, |(id, _)| id)
}

fn island_surface(p: Vec2) -> SurfaceKind {
    match island_biome(p) {
        BiomeId::City => {
            if p.distance(CITY_CENTER) <= CITY_RADIUS {
                SurfaceKind::Road
            } else {
                SurfaceKind::Grass
            }
        }
        BiomeId::Forest => SurfaceKind::Grass,
        BiomeId::Volcano => SurfaceKind::LavaRock,
        BiomeId::Western => SurfaceKind::Sand,
        BiomeId::Harbor => {
            if p.distance(HARBOR_CENTER) >= HARBOR_DOCK_START {
                SurfaceKind::Wood
            } else {
                SurfaceKind::Sand
            }
        }
        BiomeId::Cavern => SurfaceKind::Ice,
        BiomeId::SkyGarden => SurfaceKind::SkyDeck,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn island() -> TerrainField {
        TerrainField::grand_island()
    }

    #[test]
    fn volcano_peak_and_western_mesa_are_tall() {
        let t = island();
        let rim = t.height_at(
            VOLCANO_PEAK_CENTER.x + VOLCANO_CRATER_RADIUS,
            VOLCANO_PEAK_CENTER.y,
        );
        let crater = t.height_at(VOLCANO_PEAK_CENTER.x, VOLCANO_PEAK_CENTER.y);
        assert!(rim > 35.0, "volcano rim {rim}");
        assert!((rim - VOLCANO_RIM_HEIGHT).abs() < 0.5);
        assert!(crater > 35.0 && crater < rim, "crater floor {crater}");

        let mesa = t.height_at(MESA_CENTER.x, MESA_CENTER.y);
        assert!(mesa > 30.0, "mesa {mesa}");
        assert!((mesa - MESA_HEIGHT).abs() < 0.5);
    }

    #[test]
    fn regions_stay_within_their_height_bands() {
        let t = island();
        assert!(
            t.height_at(0.0, 0.0).abs() < 1e-3,
            "city plaza is flat at y=0"
        );
        let ramp_top = t.height_at(PARKING_RAMP_X.1 + 3.0, 30.0);
        assert!(
            (ramp_top - PARKING_RAMP_HEIGHT).abs() < 0.1,
            "ramp {ramp_top}"
        );

        let mut forest_max: f32 = 0.0;
        for i in -10..=10 {
            for j in -10..=10 {
                let p = FOREST_CENTER + Vec2::new(i as f32 * 4.0, j as f32 * 4.0);
                let h = forest_height(p);
                assert!((0.0..=FOREST_MAX_HEIGHT + 1e-3).contains(&h));
                forest_max = forest_max.max(h);
            }
        }
        assert!(
            forest_max > 8.0,
            "forest hills should roll, max {forest_max}"
        );

        let beach = t.height_at(HARBOR_CENTER.x, HARBOR_CENTER.y);
        assert!(beach > 3.5 && beach <= HARBOR_MAX_HEIGHT + 1e-3);
        let shore = t.height_at(HARBOR_CENTER.x + HARBOR_RADIUS, HARBOR_CENTER.y);
        assert!(shore.abs() < 1e-3);

        let cavern = t.height_at(0.0, -85.0);
        assert!((cavern + CAVERN_FLOOR_DEPTH).abs() < 1e-3);
    }

    #[test]
    fn volcano_slope_rises_toward_the_peak() {
        let t = island();
        let mut previous = -1.0;
        for step in 0..=6 {
            let r = VOLCANO_BASE_RADIUS - step as f32 * 10.0;
            let h = t.height_at(VOLCANO_PEAK_CENTER.x + r, VOLCANO_PEAK_CENTER.y + 0.0);
            assert!(h >= previous, "cone must climb inward");
            previous = h;
        }
    }

    #[test]
    fn sky_garden_catches_high_gliders_but_not_ground_riders() {
        let t = island();
        let high = t.sample_for_altitude(0.0, 65.0, -35.0);
        assert!(high.height >= 58.0);
        assert_eq!(high.biome, BiomeId::SkyGarden);
        assert_eq!(high.surface, SurfaceKind::SkyDeck);
        assert_eq!(high.normal, Vec3::Y);

        let edge = t.sample_for_altitude(SKY_GARDEN_RADIUS - 1.0, 56.0, -35.0);
        assert!(edge.height >= 58.0);

        let ground = t.sample_for_altitude(0.0, 1.5, -35.0);
        assert!(ground.height.abs() < 0.1, "city ground {}", ground.height);
        assert_eq!(ground.biome, BiomeId::City);
        assert_eq!(ground.surface, SurfaceKind::Road);

        let below_catch = t.sample_for_altitude(0.0, 50.0, -35.0);
        assert!(
            below_catch.height < 1.0,
            "below the deck you fall to the ground"
        );

        let outside = t.sample_for_altitude(SKY_GARDEN_RADIUS + 5.0, 65.0, -35.0);
        assert!(outside.height < 1.0, "outside the deck radius you fall");
        assert_ne!(outside.biome, BiomeId::SkyGarden);
    }

    #[test]
    fn volcano_updraft_lifts_inside_and_not_outside() {
        let t = island();
        let lift = t.sample_updraft(Vec3::new(135.0, 20.0, -120.0));
        assert!(
            lift > 32.0,
            "core lift {lift} must beat the heaviest gravity"
        );

        assert_eq!(t.sample_updraft(Vec3::new(0.0, 20.0, 0.0)), 0.0);
        assert_eq!(t.sample_updraft(Vec3::new(135.0 + 25.0, 20.0, -120.0)), 0.0);
        assert_eq!(t.sample_updraft(Vec3::new(135.0, 5.0, -120.0)), 0.0);
        assert_eq!(t.sample_updraft(Vec3::new(135.0, 80.0, -120.0)), 0.0);

        let near_top = t.sample_updraft(Vec3::new(135.0, VOLCANO_UPDRAFT_TOP_Y - 2.0, -120.0));
        assert!(near_top > 0.0 && near_top < lift, "lift fades near the top");

        let edge = t.sample_updraft(Vec3::new(135.0 + 18.0, 20.0, -120.0));
        assert!(edge > 0.0 && edge < lift);

        assert_eq!(
            TerrainField::flat(SurfaceKind::Road).sample_updraft(Vec3::new(135.0, 20.0, -120.0)),
            0.0
        );
    }

    #[test]
    fn updraft_carries_a_glider_up_to_sky_garden_altitude() {
        let t = island();
        let gravity = 32.0;
        let (mut y, mut vy) = (40.0_f32, 0.0_f32);
        let dt = 1.0 / 60.0;
        for _ in 0..(60 * 8) {
            let lift = t.sample_updraft(Vec3::new(135.0, y, -120.0));
            vy = (vy + (lift - gravity) * dt).clamp(-30.0, 25.0);
            y += vy * dt;
        }
        assert!(
            y > SKY_GARDEN_CATCH_Y,
            "thermal should carry gliders high, y={y}"
        );
        assert!(y <= VOLCANO_UPDRAFT_TOP_Y + 5.0);
    }

    #[test]
    fn normals_are_unit_and_never_too_steep() {
        let t = island();
        let step = 2.0;
        let n = (ISLAND_HALF_EXTENT / step) as i32;
        for i in -n..=n {
            for j in -n..=n {
                let (x, z) = (i as f32 * step, j as f32 * step);
                let normal = t.normal_at(x, z);
                assert!(
                    (normal.length() - 1.0).abs() < 1e-4,
                    "non-unit at ({x},{z})"
                );
                assert!(normal.y > 0.3, "too steep at ({x},{z}): {normal:?}");
                assert!(t.height_at(x, z).is_finite());
            }
        }
        assert_eq!(t.normal_at(0.0, 0.0), Vec3::Y);
    }

    #[test]
    fn slope_normals_point_downhill() {
        let t = island();
        // East flank of the volcano: ground falls toward +x, so the normal leans +x.
        let n = t.normal_at(VOLCANO_PEAK_CENTER.x + 30.0, VOLCANO_PEAK_CENTER.y);
        assert!(n.x > 0.05, "{n:?}");
    }

    #[test]
    fn biome_classification_matches_regions() {
        let t = island();
        let cases = [
            ((0.0, 0.0), BiomeId::City, SurfaceKind::Road),
            ((30.0, 40.0), BiomeId::City, SurfaceKind::Road),
            ((-125.0, -110.0), BiomeId::Forest, SurfaceKind::Grass),
            ((125.0, -110.0), BiomeId::Volcano, SurfaceKind::LavaRock),
            ((135.0, -120.0), BiomeId::Volcano, SurfaceKind::LavaRock),
            ((-125.0, 115.0), BiomeId::Western, SurfaceKind::Sand),
            ((-160.0, 145.0), BiomeId::Western, SurfaceKind::Sand),
            ((125.0, 115.0), BiomeId::Harbor, SurfaceKind::Sand),
            ((125.0 + 70.0, 115.0), BiomeId::Harbor, SurfaceKind::Wood),
            ((0.0, -85.0), BiomeId::Cavern, SurfaceKind::Ice),
            ((-55.0, -85.0), BiomeId::Cavern, SurfaceKind::Ice),
            ((55.0, -85.0), BiomeId::Cavern, SurfaceKind::Ice),
        ];
        for ((x, z), biome, surface) in cases {
            let s = t.sample(Vec3::new(x, 0.0, z));
            assert_eq!(s.biome, biome, "biome at ({x},{z})");
            assert_eq!(s.surface, surface, "surface at ({x},{z})");
        }
        let sky = t.sample_for_altitude(0.0, 70.0, -35.0);
        assert_eq!(sky.biome, BiomeId::SkyGarden);
    }

    #[test]
    fn flat_field_is_a_safe_fallback() {
        let t = TerrainField::flat(SurfaceKind::Grass);
        let s = t.sample(Vec3::new(135.0, 99.0, -120.0));
        assert_eq!(s.height, 0.0);
        assert_eq!(s.normal, Vec3::Y);
        assert_eq!(s.surface, SurfaceKind::Grass);
        assert_eq!(t.sample_for_altitude(0.0, 70.0, -35.0).height, 0.0);
        assert_eq!(
            TerrainField::default().surface_at(0.0, 0.0),
            SurfaceKind::Road
        );
    }

    #[test]
    fn surface_properties_are_sane() {
        for kind in SurfaceKind::ALL {
            let p = kind.properties();
            for v in [p.grip_mult, p.speed_mult, p.charge_mult] {
                assert!((0.3..=1.3).contains(&v), "{kind:?}");
            }
        }
        assert_eq!(SurfaceKind::Road.properties().grip_mult, 1.0);
        assert!(
            SurfaceKind::Ice.properties().grip_mult < SurfaceKind::Grass.properties().grip_mult
        );
    }

    #[test]
    fn slope_alignment_matches_flat_euler_and_follows_normals() {
        let yaw = 0.7;
        let roll = -0.2;
        let flat = slope_alignment_quat(yaw, Vec3::Y, roll);
        let euler = Quat::from_euler(EulerRot::YXZ, yaw, 0.0, roll);
        assert!(flat.angle_between(euler) < 1e-4);

        let normal = Vec3::new(0.3, 1.0, -0.2).normalize();
        let q = slope_alignment_quat(yaw, normal, 0.0);
        assert!(
            (q * Vec3::Y).distance(normal) < 1e-4,
            "up-axis follows the slope"
        );
        let forward = q * Vec3::NEG_Z;
        assert!(
            forward.dot(normal).abs() < 1e-4,
            "forward stays tangent to the slope"
        );
        let heading = Vec3::new(-yaw.sin(), 0.0, -yaw.cos());
        assert!(forward.dot(heading) > 0.9, "heading is preserved");

        let degenerate = slope_alignment_quat(yaw, Vec3::ZERO, 0.0);
        assert!(degenerate.is_normalized());

        let halfway = smooth_alignment(Quat::IDENTITY, q, 10.0, 1.0 / 60.0);
        assert!(halfway.angle_between(q) < Quat::IDENTITY.angle_between(q));
        assert!(smooth_alignment(Quat::IDENTITY, q, 1000.0, 1.0).angle_between(q) < 1e-3);
    }
}
