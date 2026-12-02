//! 1,600 m Mega-Island heightfield and 10-region biome sampler.
//!
//! A 1:1 port of `tools/mega_island/mega_field.py`, the source of truth shared by
//! the Blender biome builders and this runtime. All internal math runs in `f64`
//! (Python floats) with `i64` integer hashing, so heights match the Python field to
//! within float rounding. Pure, deterministic and WASM-safe: no I/O, no threads.
//!
//! Coordinates: `+Y` up, 1 unit = 1 m, North = `-Z`, East = `+X`.

use bevy::prelude::*;

use crate::mechanics::terrain::SurfaceKind;

/// Playable island radius (1,600 m diameter).
pub const ISLAND_RADIUS: f32 = 800.0;
/// Ocean extent around the island.
pub const OCEAN_RADIUS: f32 = 1250.0;
/// Sea-floor height used outside the coastline.
pub const OCEAN_FLOOR_Y: f32 = -12.0;

/// Floating Sky Citadel deck: center `(x, z)`, height and radius.
pub const SKY_CITADEL_CENTER: Vec2 = Vec2::new(0.0, -90.0);
pub const SKY_CITADEL_DECK_Y: f32 = 165.0;
pub const SKY_CITADEL_RADIUS: f32 = 95.0;
/// Satellite cloud islets `(x, deck_y, z)` and their shared radius.
pub const SKY_ISLETS: [Vec3; 3] = [
    Vec3::new(-185.0, 152.0, -160.0),
    Vec3::new(195.0, 158.0, -175.0),
    Vec3::new(0.0, 148.0, 145.0),
];
pub const SKY_ISLET_RADIUS: f32 = 38.0;
/// A rider is caught by a deck when no more than this far below its surface.
pub const DECK_CATCH_BELOW: f32 = 4.0;

/// Subterranean Cavern underpass box (`|x| <= 180`, `|z + 280| <= 70`, `y < -2`).
pub const CAVERN_FLOOR_Y: f32 = -16.0;

/// The ten regions of the Mega-Island.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum MegaBiome {
    City,
    Forest,
    Volcano,
    Western,
    Harbor,
    Glacier,
    Meadows,
    SkyCitadel,
    Cavern,
    Ocean,
}

impl MegaBiome {
    pub const ALL: [MegaBiome; 10] = [
        MegaBiome::City,
        MegaBiome::Forest,
        MegaBiome::Volcano,
        MegaBiome::Western,
        MegaBiome::Harbor,
        MegaBiome::Glacier,
        MegaBiome::Meadows,
        MegaBiome::SkyCitadel,
        MegaBiome::Cavern,
        MegaBiome::Ocean,
    ];

    /// The seven ground biomes, in `mega_field.py` anchor order.
    pub const GROUND: [MegaBiome; 7] = [
        MegaBiome::City,
        MegaBiome::Forest,
        MegaBiome::Volcano,
        MegaBiome::Western,
        MegaBiome::Harbor,
        MegaBiome::Glacier,
        MegaBiome::Meadows,
    ];

    pub fn display_name(&self) -> &'static str {
        match self {
            MegaBiome::City => "City Downtown",
            MegaBiome::Forest => "Whisperwood Forest",
            MegaBiome::Volcano => "Magma Volcano",
            MegaBiome::Western => "Redrock Western Frontier",
            MegaBiome::Harbor => "Crescent Harbor",
            MegaBiome::Glacier => "Frostpeak Glacier",
            MegaBiome::Meadows => "Emerald Windmill Meadows",
            MegaBiome::SkyCitadel => "Floating Sky Citadel",
            MegaBiome::Cavern => "Turbo Cavern",
            MegaBiome::Ocean => "Open Ocean",
        }
    }

    pub fn surface_kind(&self) -> SurfaceKind {
        match self {
            MegaBiome::City | MegaBiome::Cavern => SurfaceKind::Road,
            MegaBiome::Forest | MegaBiome::Meadows => SurfaceKind::Grass,
            MegaBiome::Volcano => SurfaceKind::LavaRock,
            MegaBiome::Western | MegaBiome::Ocean => SurfaceKind::Sand,
            MegaBiome::Harbor => SurfaceKind::Wood,
            MegaBiome::Glacier => SurfaceKind::Ice,
            MegaBiome::SkyCitadel => SurfaceKind::SkyDeck,
        }
    }
}

// ---------------------------------------------------------------------------
// Python helpers (f64 internally)
// ---------------------------------------------------------------------------

fn clamp(v: f64, lo: f64, hi: f64) -> f64 {
    if v < lo {
        lo
    } else if v > hi {
        hi
    } else {
        v
    }
}

fn smoothstep(e0: f64, e1: f64, x: f64) -> f64 {
    if e1 == e0 {
        return 0.0;
    }
    let t = clamp((x - e0) / (e1 - e0), 0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn lerp(a: f64, b: f64, t: f64) -> f64 {
    a + (b - a) * t
}

/// Integer hash; Python ints are unbounded but only the low 32 bits survive the
/// mask, so `i64` with wrapping multiply and arithmetic shifts is exact here.
fn hash2(ix: i64, iz: i64) -> f64 {
    let n = ix
        .wrapping_mul(374_761_393)
        .wrapping_add(iz.wrapping_mul(668_265_263))
        ^ 0x5BF0_3635;
    let n = (n ^ (n >> 13)).wrapping_mul(1_274_126_177) & 0xFFFF_FFFF;
    ((n ^ (n >> 16)) & 0xFF_FFFF) as f64 / 0x100_0000 as f64
}

fn value_noise(x: f64, z: f64) -> f64 {
    let (fxf, fzf) = (x.floor(), z.floor());
    let (ix, iz) = (fxf as i64, fzf as i64);
    let (fx, fz) = (x - fxf, z - fzf);
    let ux = fx * fx * (3.0 - 2.0 * fx);
    let uz = fz * fz * (3.0 - 2.0 * fz);
    lerp(
        lerp(hash2(ix, iz), hash2(ix + 1, iz), ux),
        lerp(hash2(ix, iz + 1), hash2(ix + 1, iz + 1), ux),
        uz,
    )
}

fn fbm(x: f64, z: f64, octaves: u32) -> f64 {
    let (mut total, mut amp, mut freq, mut norm) = (0.0, 0.5, 1.0, 0.0);
    for _ in 0..octaves {
        total += amp * (value_noise(x * freq, z * freq) * 2.0 - 1.0);
        norm += amp;
        amp *= 0.5;
        freq *= 2.03;
    }
    total / norm
}

/// Wrapped angular difference `atan2(sin(d), cos(d))`.
fn wrap_angle(d: f64) -> f64 {
    d.sin().atan2(d.cos())
}

fn coast_radius_f64(theta: f64) -> f64 {
    let mut base = 745.0;
    base += 58.0 * (2.0 * theta + 0.52).sin();
    base += 46.0 * (3.0 * theta - 0.68).cos();
    base += 30.0 * (5.0 * theta + 1.20).sin();
    base += 16.0 * (7.0 * theta - 0.35).cos();
    let d_cove = wrap_angle(theta - 0.76);
    let cove = 195.0 * (-(d_cove / 0.32).powi(2)).exp();
    let d_head = wrap_angle(theta - 0.36);
    let headland = 65.0 * (-(d_head / 0.16).powi(2)).exp();
    let d_mesa = wrap_angle(theta - 2.38);
    let mesa_point = 54.0 * (-(d_mesa / 0.25).powi(2)).exp();
    let d_north = wrap_angle(theta + std::f64::consts::PI * 0.5);
    let north_cape = 48.0 * (-(d_north / 0.22).powi(2)).exp();
    base - cove + headland + mesa_point + north_cape
}

/// `(anchor_x, anchor_z, sigma, bias)` per ground biome, in [`MegaBiome::GROUND`] order.
const ANCHORS: [(f64, f64, f64, f64); 7] = [
    (0.0, 0.0, 215.0, 1.45),
    (-420.0, -340.0, 285.0, 1.12),
    (430.0, -340.0, 275.0, 1.14),
    (-430.0, 340.0, 285.0, 1.12),
    (420.0, 350.0, 275.0, 1.12),
    (0.0, -540.0, 235.0, 1.16),
    (0.0, 520.0, 235.0, 1.12),
];

fn biome_weights_f64(x: f64, z: f64) -> [f64; 7] {
    let wx = x + 68.0 * fbm(x * 0.0028 + 3.1, z * 0.0028 - 1.7, 3);
    let wz = z + 68.0 * fbm(x * 0.0028 - 5.4, z * 0.0028 + 2.9, 3);
    let mut raw = [0.0; 7];
    for (r, &(cx, cz, sigma, bias)) in raw.iter_mut().zip(ANCHORS.iter()) {
        let d2 = (wx - cx).powi(2) + (wz - cz).powi(2);
        *r = bias * (-d2 / (2.0 * sigma * sigma)).exp();
    }
    let r_center = x.hypot(z);
    if r_center < 185.0 {
        raw[0] += 1.9 * smoothstep(185.0, 75.0, r_center);
    }
    let total: f64 = raw.iter().sum::<f64>() + 1e-9;
    raw.map(|v| v / total)
}

const RIVER_POINTS: [(f64, f64); 7] = [
    (-520.0, -450.0),
    (-390.0, -320.0),
    (-250.0, -210.0),
    (-130.0, -80.0),
    (55.0, 110.0),
    (230.0, 240.0),
    (410.0, 385.0),
];

fn river_distance_f64(x: f64, z: f64) -> f64 {
    let mut best = 1e9_f64;
    for seg in RIVER_POINTS.windows(2) {
        let (ax, az) = seg[0];
        let (bx, bz) = seg[1];
        let (vx, vz) = (bx - ax, bz - az);
        let l2 = vx * vx + vz * vz;
        let t = clamp(((x - ax) * vx + (z - az) * vz) / l2.max(1e-6), 0.0, 1.0);
        best = best.min((x - (ax + t * vx)).hypot(z - (az + t * vz)));
    }
    best
}

fn mesa(dist: f64, peak: f64, top_r: f64, base_r: f64) -> f64 {
    let t = smoothstep(base_r, top_r, dist);
    let layered = t + 0.05 * (t * std::f64::consts::PI * 7.0).sin() * smoothstep(0.05, 0.9, t);
    peak * clamp(layered, 0.0, 1.0)
}

fn gauss(dx: f64, dz: f64, sigma: f64) -> f64 {
    (-(dx * dx + dz * dz) / (2.0 * sigma * sigma)).exp()
}

/// Returns `(height, shore_t)`.
fn terrain_height_f64(x: f64, z: f64) -> (f64, f64) {
    let r = x.hypot(z);
    let theta = z.atan2(x);
    let cr = coast_radius_f64(theta);
    let shore_t = smoothstep(cr + 60.0, cr - 48.0, r);
    if shore_t <= 0.001 {
        return (-12.0, shore_t);
    }

    let w = biome_weights_f64(x, z);
    let n_broad = fbm(x * 0.0042, z * 0.0042, 4);
    let n_detail = fbm(x * 0.012 + 11.7, z * 0.012 - 4.3, 3);

    // 1. City Downtown
    let city_h = 3.5 + 4.8 * n_broad + 1.2 * n_detail;
    let city_h = lerp(city_h, 2.0, smoothstep(170.0, 80.0, r));

    // 2. Whisperwood Forest
    let h_f1 = 36.0 * gauss(x + 540.0, z + 240.0, 115.0);
    let h_f2 = 40.0 * gauss(x + 290.0, z + 490.0, 118.0);
    let h_tree = 22.0 * gauss(x + 445.0, z + 370.0, 95.0);
    let forest_h = 6.0 + h_f1 + h_f2 + h_tree + 10.0 * n_broad + 2.6 * n_detail;
    let forest_h = lerp(
        forest_h,
        5.5,
        smoothstep(75.0, 32.0, (x + 310.0).hypot(z + 215.0)),
    );

    // 3. Magma Volcano
    let (vx, vz) = (x - 440.0, z + 360.0);
    let dv = vx.hypot(vz);
    let v_ang = vz.atan2(vx);
    let ridge = 1.0 + 0.16 * (5.0 * v_ang + 0.5).sin() + 0.09 * (8.0 * v_ang - 0.3).cos();
    let mut cone = 148.0 * (-((dv / ridge) / 172.0).powf(2.05)).exp();
    cone += 3.5 * (cone * 0.22).sin() * smoothstep(20.0, 60.0, cone);
    let crater = 46.0 * smoothstep(68.0, 28.0, dv);
    let volcano_h = 6.0 + (cone - crater).max(0.0) + 7.5 * n_broad * smoothstep(30.0, 210.0, dv);

    // 4. Redrock Western Frontier
    let m1 = mesa(
        ((x + 520.0) * 0.90).hypot((z - 430.0) * 1.02),
        112.0,
        62.0,
        210.0,
    );
    let m2 = mesa(
        ((x + 555.0) * 0.95).hypot((z - 205.0) * 0.85),
        82.0,
        42.0,
        145.0,
    );
    let m3 = mesa(
        ((x + 295.0) * 0.92).hypot((z - 525.0) * 1.12),
        78.0,
        38.0,
        140.0,
    );
    let mut western_h = 5.5 + m1.max(m2).max(m3) + 6.5 * n_broad + 2.0 * n_detail;
    western_h = lerp(
        western_h,
        4.5,
        smoothstep(115.0, 52.0, (x + 320.0).hypot(z - 290.0)),
    );
    western_h -= 18.0
        * smoothstep(75.0, 24.0, ((x + 415.0) * 1.1).hypot((z - 355.0) * 0.72))
        * smoothstep(6.0, 36.0, western_h);

    // 5. Crescent Harbor
    let light_bluff = 28.0 * smoothstep(110.0, 36.0, (x - 510.0).hypot(z - 360.0));
    let harbor_h = 3.5 + light_bluff + 4.0 * n_broad + 1.0 * n_detail;
    let harbor_h = lerp(
        harbor_h,
        -4.5,
        smoothstep(175.0, 72.0, (x - 455.0).hypot(z - 475.0)),
    );

    // 6. Frostpeak Glacier
    let dg = ((x - 10.0) * 0.72).hypot((z + 565.0) * 1.15);
    let g_peak = 122.0 * (-(dg / 155.0).powf(2.1)).exp();
    let glacier_h = 10.0 + g_peak + 10.0 * n_broad + 3.0 * n_detail;
    let glacier_h = lerp(glacier_h, 9.0, smoothstep(90.0, 42.0, x.hypot(z + 430.0)));

    // 7. Emerald Windmill Meadows
    let h_m1 = 28.0 * gauss(x + 95.0, z - 545.0, 95.0);
    let h_m2 = 30.0 * gauss(x - 110.0, z - 525.0, 95.0);
    let meadows_h = 5.0 + h_m1 + h_m2 + 7.5 * n_broad + 2.0 * n_detail;

    let mut h = w[0] * city_h
        + w[1] * forest_h
        + w[2] * volcano_h
        + w[3] * western_h
        + w[4] * harbor_h
        + w[5] * glacier_h
        + w[6] * meadows_h;

    // Coastal scenic bluffs along non-harbor shoreline.
    let rim_bluff = 12.0
        * smoothstep(cr - 140.0, cr - 55.0, r)
        * (1.0 - w[4] * 0.85)
        * smoothstep(55.0, 12.0, h);
    h += rim_bluff;

    // Winding river bed from Whisperwood through City into Harbor Bay.
    if r > 120.0 && (x < 40.0 || z > 70.0) {
        let rd = river_distance_f64(x, z);
        if rd < 28.0 && h < 36.0 {
            h -= 5.8 * smoothstep(28.0, 8.0, rd) * smoothstep(36.0, 10.0, h);
        }
    }

    (lerp(-12.0, h, shore_t), shore_t)
}

fn dominant_ground(x: f64, z: f64) -> MegaBiome {
    let w = biome_weights_f64(x, z);
    // Python `max(w, key=w.get)` keeps the first maximum on ties.
    let mut best = 0;
    for i in 1..w.len() {
        if w[i] > w[best] {
            best = i;
        }
    }
    MegaBiome::GROUND[best]
}

// ---------------------------------------------------------------------------
// Public f32 API (mirrors mega_field.py names)
// ---------------------------------------------------------------------------

/// Organic asymmetric coastline radius at polar angle `theta = atan2(z, x)`.
pub fn coast_radius(theta: f32) -> f32 {
    coast_radius_f64(theta as f64) as f32
}

/// Normalized domain-warped weights of the seven ground biomes, in
/// [`MegaBiome::GROUND`] order.
pub fn biome_weights(x: f32, z: f32) -> [(MegaBiome, f32); 7] {
    let w = biome_weights_f64(x as f64, z as f64);
    std::array::from_fn(|i| (MegaBiome::GROUND[i], w[i] as f32))
}

/// Region classification at `(x, y, z)`; never returns [`MegaBiome::Ocean`]
/// (matching `mega_field.dominant_biome`).
pub fn dominant_biome(x: f32, z: f32, y: f32) -> MegaBiome {
    let (x, z, y) = (x as f64, z as f64, y as f64);
    if y >= 140.0 && x.hypot(z + 90.0) <= 155.0 {
        return MegaBiome::SkyCitadel;
    }
    if y < -2.0 && x.abs() <= 180.0 && (z + 280.0).abs() <= 70.0 {
        return MegaBiome::Cavern;
    }
    dominant_ground(x, z)
}

/// Horizontal distance to the Whisperwood → City → Harbor river polyline.
pub fn river_distance(x: f32, z: f32) -> f32 {
    river_distance_f64(x as f64, z as f64) as f32
}

/// Ground elevation `y(x, z)` of the Mega-Island (sea floor `-12 m` offshore).
pub fn mega_terrain_height(x: f32, z: f32) -> f32 {
    terrain_height_f64(x as f64, z as f64).0 as f32
}

/// Result of sampling the Mega-Island at a rider position.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MegaTerrainSample {
    pub height: f32,
    pub normal: Vec3,
    pub biome: MegaBiome,
    pub surface: SurfaceKind,
}

/// Which surface the rider is over.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Layer {
    Deck(f32),
    ConnectorBridge { height: f32, normal: Vec3 },
    Cavern,
    Ground,
}

const SHOWROOM_PLAZA_CENTER: Vec2 = Vec2::new(0.0, 102.0);
const SHOWROOM_PLAZA_RADIUS: f32 = 21.0;
const SHOWROOM_PLAZA_APRON_RADIUS: f32 = 26.5;
const SHOWROOM_PLAZA_DECK_Y: f32 = 5.1867;
const BRIDGE_CATCH_BELOW: f32 = 3.5;

struct ConnectorBridgeProfile {
    half_width: f32,
    points: &'static [[f32; 3]],
}

const CANOPY_BRIDGE_PTS: [[f32; 3]; 17] = [
    [-320.00, 33.30, -390.00],
    [-306.96, 34.64, -393.16],
    [-293.96, 36.45, -396.41],
    [-281.05, 38.40, -399.85],
    [-268.26, 40.43, -403.55],
    [-255.64, 42.60, -407.61],
    [-243.21, 44.54, -412.06],
    [-231.00, 45.99, -416.97],
    [-219.01, 46.79, -422.35],
    [-207.25, 46.84, -428.22],
    [-195.71, 46.11, -434.56],
    [-184.39, 44.68, -441.36],
    [-173.26, 42.78, -448.55],
    [-162.30, 40.70, -456.10],
    [-151.46, 38.95, -463.91],
    [-140.71, 38.68, -471.91],
    [-130.00, 40.28, -480.00],
];

const COASTAL_BRIDGE_PTS: [[f32; 3]; 19] = [
    [430.00, 34.76, -140.00],
    [433.13, 34.00, -123.89],
    [436.16, 33.08, -107.78],
    [439.00, 32.78, -91.67],
    [441.57, 33.45, -75.56],
    [443.79, 34.25, -59.44],
    [445.59, 34.89, -43.33],
    [446.91, 34.99, -27.22],
    [447.73, 34.37, -11.11],
    [448.00, 32.99, 5.00],
    [447.73, 30.88, 21.11],
    [446.91, 28.13, 37.22],
    [445.59, 24.84, 53.33],
    [443.79, 21.19, 69.44],
    [441.57, 17.36, 85.56],
    [439.00, 13.59, 101.67],
    [436.16, 10.00, 117.78],
    [433.13, 6.35, 133.89],
    [430.00, 3.22, 150.00],
];

const TRESTLE_BRIDGE_PTS: [[f32; 3]; 17] = [
    [-300.00, 4.30, 390.00],
    [-289.06, 6.07, 395.00],
    [-278.12, 8.86, 400.00],
    [-267.19, 12.08, 405.00],
    [-256.25, 15.13, 410.00],
    [-245.31, 17.60, 415.00],
    [-234.38, 19.61, 420.00],
    [-223.44, 21.13, 425.00],
    [-212.50, 22.14, 430.00],
    [-201.56, 22.58, 435.00],
    [-190.62, 22.45, 440.00],
    [-179.69, 21.81, 445.00],
    [-168.75, 20.79, 450.00],
    [-157.81, 19.45, 455.00],
    [-146.88, 18.00, 460.00],
    [-135.94, 16.81, 465.00],
    [-125.00, 15.98, 470.00],
];

const PROMENADE_BRIDGE_PTS: [[f32; 3]; 17] = [
    [185.00, 2.87, 165.00],
    [193.97, 5.31, 170.56],
    [202.90, 7.48, 176.16],
    [211.74, 9.38, 181.87],
    [220.45, 11.09, 187.72],
    [229.01, 12.51, 193.76],
    [237.37, 13.55, 200.01],
    [245.52, 14.15, 206.50],
    [253.45, 14.31, 213.24],
    [261.14, 14.02, 220.25],
    [268.62, 13.32, 227.51],
    [275.88, 12.25, 235.01],
    [282.95, 10.86, 242.72],
    [289.87, 9.13, 250.62],
    [296.65, 7.05, 258.66],
    [303.35, 4.55, 266.81],
    [310.00, 1.74, 275.00],
];

const CONNECTOR_BRIDGES: [ConnectorBridgeProfile; 4] = [
    ConnectorBridgeProfile {
        half_width: 7.4,
        points: &CANOPY_BRIDGE_PTS,
    },
    ConnectorBridgeProfile {
        half_width: 7.4,
        points: &COASTAL_BRIDGE_PTS,
    },
    ConnectorBridgeProfile {
        half_width: 7.4,
        points: &TRESTLE_BRIDGE_PTS,
    },
    ConnectorBridgeProfile {
        half_width: 9.0,
        points: &PROMENADE_BRIDGE_PTS,
    },
];

/// Runtime sampler for the 1,600 m Mega-Island.
#[derive(Resource, Debug, Clone, Default)]
pub struct MegaTerrainField;

impl MegaTerrainField {
    const NORMAL_EPS: f64 = 0.5;

    fn deck_at(pos: Vec3) -> Option<f32> {
        let p = Vec2::new(pos.x, pos.z);
        if p.distance(SKY_CITADEL_CENTER) <= SKY_CITADEL_RADIUS
            && pos.y >= SKY_CITADEL_DECK_Y - DECK_CATCH_BELOW
        {
            return Some(SKY_CITADEL_DECK_Y);
        }
        SKY_ISLETS
            .iter()
            .find(|i| {
                p.distance(Vec2::new(i.x, i.z)) <= SKY_ISLET_RADIUS
                    && pos.y >= i.y - DECK_CATCH_BELOW
            })
            .map(|i| i.y)
    }

    fn connector_bridge_at(pos: Vec3) -> Option<(f32, Vec3)> {
        let p = Vec2::new(pos.x, pos.z);
        let mut best: Option<(f32, f32, Vec3)> = None;
        for bridge in &CONNECTOR_BRIDGES {
            let max_d2 = bridge.half_width * bridge.half_width;
            for seg in bridge.points.windows(2) {
                let a = Vec3::from_array(seg[0]);
                let b = Vec3::from_array(seg[1]);
                let a2 = Vec2::new(a.x, a.z);
                let b2 = Vec2::new(b.x, b.z);
                let ab2 = b2 - a2;
                let len2 = ab2.length_squared();
                if len2 <= 1e-6 {
                    continue;
                }
                let t = ((p - a2).dot(ab2) / len2).clamp(0.0, 1.0);
                let closest2 = a2 + ab2 * t;
                let d2 = p.distance_squared(closest2);
                if d2 > max_d2 {
                    continue;
                }
                let deck_y = a.y + (b.y - a.y) * t;
                if pos.y < deck_y - BRIDGE_CATCH_BELOW {
                    continue;
                }
                let span = b - a;
                let horiz = Vec3::new(span.x, 0.0, span.z);
                let right = Vec3::Y.cross(horiz);
                let normal = span
                    .cross(right)
                    .try_normalize()
                    .map(|n| if n.y < 0.0 { -n } else { n })
                    .unwrap_or(Vec3::Y);
                if best.is_none_or(|(best_d2, _, _)| d2 < best_d2) {
                    best = Some((d2, deck_y, normal));
                }
            }
        }
        best.map(|(_, h, n)| (h, n))
    }

    fn layer(pos: Vec3) -> Layer {
        if let Some(y) = Self::deck_at(pos) {
            Layer::Deck(y)
        } else if let Some((height, normal)) = Self::connector_bridge_at(pos) {
            Layer::ConnectorBridge { height, normal }
        } else if dominant_biome(pos.x, pos.z, pos.y) == MegaBiome::Cavern {
            Layer::Cavern
        } else {
            Layer::Ground
        }
    }

    /// Ground height, normal, biome and surface under `pos`, including the
    /// floating Sky Citadel decks, the Showroom Plaza terrace, the 4 elevated
    /// inter-biome connector bridges, and the Cavern underpass.
    pub fn sample(&self, pos: Vec3) -> MegaTerrainSample {
        let (height, normal, biome, surface) = match Self::layer(pos) {
            Layer::Deck(y) => (
                y,
                Vec3::Y,
                MegaBiome::SkyCitadel,
                MegaBiome::SkyCitadel.surface_kind(),
            ),
            Layer::ConnectorBridge { height, normal } => {
                let biome = dominant_ground(pos.x as f64, pos.z as f64);
                (height, normal, biome, SurfaceKind::Road)
            }
            Layer::Cavern => (
                CAVERN_FLOOR_Y,
                Vec3::Y,
                MegaBiome::Cavern,
                MegaBiome::Cavern.surface_kind(),
            ),
            Layer::Ground => {
                let (x, z) = (pos.x as f64, pos.z as f64);
                let (h, shore_t) = terrain_height_f64(x, z);
                let e = Self::NORMAL_EPS;
                let dhdx =
                    (terrain_height_f64(x + e, z).0 - terrain_height_f64(x - e, z).0) / (2.0 * e);
                let dhdz =
                    (terrain_height_f64(x, z + e).0 - terrain_height_f64(x, z - e).0) / (2.0 * e);
                let mut normal = Vec3::new(-dhdx as f32, 1.0, -dhdz as f32)
                    .try_normalize()
                    .unwrap_or(Vec3::Y);
                let mut height = h as f32;
                let biome = if shore_t <= 0.001 {
                    MegaBiome::Ocean
                } else {
                    dominant_ground(x, z)
                };
                let mut surface = biome.surface_kind();

                // Raised Sunport Grand Machine Showroom Plaza terrace + smooth apron ramp.
                let plaza_d = Vec2::new(pos.x, pos.z).distance(SHOWROOM_PLAZA_CENTER);
                if plaza_d <= SHOWROOM_PLAZA_APRON_RADIUS {
                    let apron = if plaza_d <= SHOWROOM_PLAZA_RADIUS {
                        1.0
                    } else {
                        let t = ((SHOWROOM_PLAZA_APRON_RADIUS - plaza_d)
                            / (SHOWROOM_PLAZA_APRON_RADIUS - SHOWROOM_PLAZA_RADIUS))
                            .clamp(0.0, 1.0);
                        t * t * (3.0 - 2.0 * t)
                    };
                    let terrace_h = height + (SHOWROOM_PLAZA_DECK_Y - height) * apron;
                    if terrace_h > height {
                        height = terrace_h;
                        if plaza_d <= SHOWROOM_PLAZA_RADIUS {
                            normal = Vec3::Y;
                        }
                        surface = SurfaceKind::Road;
                    }
                }
                (height, normal, biome, surface)
            }
        };
        MegaTerrainSample {
            height,
            normal,
            biome,
            surface,
        }
    }

    /// Convenience: ground height only.
    pub fn height(&self, x: f32, z: f32) -> f32 {
        mega_terrain_height(x, z)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn close(a: f32, b: f64, tol: f64) -> bool {
        ((a as f64) - b).abs() <= tol
    }

    /// Reference values produced by `tools/mega_island/mega_field.py`.
    #[test]
    fn heights_match_python_reference() {
        let refs: [(f32, f32, f64, MegaBiome); 15] = [
            (0.0, 0.0, 3.0986253284521226, MegaBiome::City),
            (440.0, -360.0, 96.72356565623167, MegaBiome::Volcano),
            (470.0, -360.0, 95.25491975734293, MegaBiome::Volcano),
            (-520.0, 430.0, 105.11004336191017, MegaBiome::Western),
            (10.0, -565.0, 83.79763954205181, MegaBiome::Glacier),
            (455.0, 475.0, -12.0, MegaBiome::Harbor),
            (-95.0, 545.0, 23.33299163983922, MegaBiome::Meadows),
            (-420.0, -340.0, 41.35576105624544, MegaBiome::Forest),
            (300.0, 200.0, 1.601876711869064, MegaBiome::Harbor),
            (-200.0, -150.0, -3.5701518901463594, MegaBiome::City),
            (0.0, -280.0, 6.776597602016835, MegaBiome::City),
            (700.0, 100.0, 4.296659184734764, MegaBiome::Harbor),
            (-130.0, -80.0, -3.0649937485227206, MegaBiome::City),
            (250.0, -600.0, 37.19403333253431, MegaBiome::Volcano),
            (510.0, 360.0, 6.75814948407147, MegaBiome::Harbor),
        ];
        for (x, z, h, b) in refs {
            let got = mega_terrain_height(x, z);
            assert!(close(got, h, 1e-3), "({x},{z}): {got} vs {h}");
            assert_eq!(dominant_biome(x, z, 0.0), b, "biome at ({x},{z})");
        }
    }

    #[test]
    #[allow(clippy::approx_constant)]
    fn coast_and_river_match_python_reference() {
        let refs = [
            (0.0, 852.2975840761786),
            (0.76, 575.8227731488493),
            (2.38, 797.4508252320196),
            (-1.5708, 787.7217002259514),
            (3.0, 720.2382707931712),
        ];
        for (t, r) in refs {
            assert!(close(coast_radius(t), r, 1e-3), "theta {t}");
        }
        assert!(close(river_distance(0.0, 0.0), 37.33191980124951, 1e-3));
        assert!(close(river_distance(-130.0, -80.0), 0.0, 1e-4));
        assert!(close(
            river_distance(-420.0, -340.0),
            7.0710678118654755,
            1e-3
        ));
    }

    #[test]
    fn hash_and_noise_in_unit_range() {
        for i in -200..200 {
            let h = hash2(i * 7, -i * 13 + 5);
            assert!((0.0..1.0).contains(&h));
            let n = fbm(i as f64 * 0.37, i as f64 * -0.21, 4);
            assert!((-1.0..=1.0).contains(&n));
        }
    }

    #[test]
    fn city_center_is_low_valley() {
        let s = MegaTerrainField.sample(Vec3::new(0.0, 5.0, 0.0));
        assert!((1.0..5.0).contains(&s.height), "{}", s.height);
        assert_eq!(s.biome, MegaBiome::City);
        assert_eq!(s.surface, SurfaceKind::Road);
    }

    #[test]
    fn volcano_peak_towers() {
        assert!(mega_terrain_height(440.0, -360.0) > 90.0);
        // Caldera rim (Python max ≈ 119.4 m around r = 65).
        let rim = (0..63)
            .map(|a| {
                let a = a as f32 / 10.0;
                mega_terrain_height(440.0 + 65.0 * a.cos(), -360.0 + 65.0 * a.sin())
            })
            .fold(f32::MIN, f32::max);
        assert!(rim > 110.0, "{rim}");
        let s = MegaTerrainField.sample(Vec3::new(440.0, 200.0, -360.0));
        assert_eq!(s.surface, SurfaceKind::LavaRock);
    }

    #[test]
    fn western_mesa_is_tall() {
        assert!(mega_terrain_height(-520.0, 430.0) > 100.0);
        assert!(mega_terrain_height(-600.0, 400.0) > 105.0);
    }

    #[test]
    fn glacier_peak_is_alpine() {
        // mega_field.py tops out at ≈ 84.6 m near (20, -585).
        let h = mega_terrain_height(20.0, -585.0);
        assert!(close(h, 84.55399071873681, 1e-3), "{h}");
        assert!(h > 80.0);
        let s = MegaTerrainField.sample(Vec3::new(20.0, 120.0, -585.0));
        assert_eq!(s.biome, MegaBiome::Glacier);
        assert_eq!(s.surface, SurfaceKind::Ice);
    }

    #[test]
    fn harbor_cove_slopes_from_shore_to_underwater() {
        assert!(mega_terrain_height(360.0, 380.0) > 5.0);
        assert!(mega_terrain_height(420.0, 440.0) < -5.0);
        assert_eq!(dominant_biome(420.0, 440.0, 0.0), MegaBiome::Harbor);
        let s = MegaTerrainField.sample(Vec3::new(455.0, 0.0, 475.0));
        assert_eq!(s.height, OCEAN_FLOOR_Y);
        assert_eq!(s.biome, MegaBiome::Ocean);
    }

    #[test]
    fn sky_citadel_catches_high_gliders_only() {
        let f = MegaTerrainField;
        let high = f.sample(Vec3::new(0.0, 166.0, -90.0));
        assert_eq!(high.height, SKY_CITADEL_DECK_Y);
        assert_eq!(high.biome, MegaBiome::SkyCitadel);
        assert_eq!(high.surface, SurfaceKind::SkyDeck);
        assert_eq!(high.normal, Vec3::Y);

        let ground = f.sample(Vec3::new(0.0, 5.0, -90.0));
        assert_eq!(ground.biome, MegaBiome::City);
        assert!(ground.height < 20.0);

        // Outside the deck radius a high glider falls to the ground surface.
        let off = f.sample(Vec3::new(0.0, 166.0, 20.0));
        assert!(off.height < 20.0);
    }

    #[test]
    fn satellite_islets_catch_riders() {
        for i in SKY_ISLETS {
            let s = MegaTerrainField.sample(Vec3::new(i.x + 10.0, i.y + 1.0, i.z - 10.0));
            assert_eq!(s.height, i.y);
            assert_eq!(s.biome, MegaBiome::SkyCitadel);
            let below = MegaTerrainField.sample(Vec3::new(i.x, 20.0, i.z));
            assert_ne!(below.biome, MegaBiome::SkyCitadel);
        }
    }

    #[test]
    fn cavern_underpass_classification() {
        assert_eq!(dominant_biome(0.0, -280.0, -8.0), MegaBiome::Cavern);
        assert_eq!(dominant_biome(0.0, -280.0, 10.0), MegaBiome::City);
        let s = MegaTerrainField.sample(Vec3::new(0.0, -8.0, -280.0));
        assert_eq!(s.biome, MegaBiome::Cavern);
        assert_eq!(s.height, CAVERN_FLOOR_Y);
        assert_eq!(dominant_biome(0.0, -90.0, 150.0), MegaBiome::SkyCitadel);
    }

    #[test]
    fn biome_classification_all_zones() {
        let cases = [
            (0.0, 0.0, 0.0, MegaBiome::City),
            (-420.0, 0.0, -340.0, MegaBiome::Forest),
            (440.0, 0.0, -360.0, MegaBiome::Volcano),
            (-520.0, 0.0, 430.0, MegaBiome::Western),
            (510.0, 0.0, 360.0, MegaBiome::Harbor),
            (10.0, 0.0, -565.0, MegaBiome::Glacier),
            (-95.0, 0.0, 545.0, MegaBiome::Meadows),
            (0.0, 170.0, -90.0, MegaBiome::SkyCitadel),
            (0.0, -10.0, -280.0, MegaBiome::Cavern),
        ];
        for (x, y, z, b) in cases {
            assert_eq!(dominant_biome(x, z, y), b, "({x},{y},{z})");
        }
        assert_eq!(
            MegaTerrainField.sample(Vec3::new(1100.0, 0.0, 0.0)).biome,
            MegaBiome::Ocean
        );
    }

    #[test]
    fn weights_normalized() {
        for &(x, z) in &[(0.0, 0.0), (400.0, -300.0), (-600.0, 500.0), (900.0, 900.0)] {
            let sum: f32 = biome_weights(x, z).iter().map(|(_, w)| w).sum();
            assert!((sum - 1.0).abs() < 1e-4);
        }
    }

    #[test]
    fn normals_finite_unit_everywhere() {
        let f = MegaTerrainField;
        for xi in -12..=12 {
            for zi in -12..=12 {
                let p = Vec3::new(xi as f32 * 70.0, 30.0, zi as f32 * 70.0);
                let s = f.sample(p);
                assert!(s.height.is_finite());
                assert!(s.normal.is_finite());
                assert!((s.normal.length() - 1.0).abs() < 1e-4);
                assert!(s.normal.y > 0.0);
            }
        }
    }

    #[test]
    fn names_and_surfaces_defined() {
        for b in MegaBiome::ALL {
            assert!(!b.display_name().is_empty());
            let _ = b.surface_kind();
        }
    }

    #[test]
    fn showroom_plaza_and_connector_bridges_are_drivable() {
        let f = MegaTerrainField;
        let plaza = f.sample(Vec3::new(0.0, 6.0, 102.0));
        assert!((plaza.height - SHOWROOM_PLAZA_DECK_Y).abs() < 0.05);
        assert_eq!(plaza.surface, SurfaceKind::Road);
        assert_eq!(plaza.biome, MegaBiome::City);

        for bridge in &CONNECTOR_BRIDGES {
            let mid = bridge.points[bridge.points.len() / 2];
            let on_deck = f.sample(Vec3::new(mid[0], mid[1] + 1.0, mid[2]));
            assert!(
                (on_deck.height - mid[1]).abs() < 0.2,
                "expected deck height near {}, got {}",
                mid[1],
                on_deck.height
            );
            assert_eq!(on_deck.surface, SurfaceKind::Road);
            assert!(on_deck.normal.y > 0.7);
        }

        // Flying well below an elevated bridge still samples the terrain underneath.
        let under_canopy = f.sample(Vec3::new(-219.01, 5.0, -422.35));
        assert!(under_canopy.height < 40.0);
    }
}
