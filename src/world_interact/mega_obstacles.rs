//! Solid obstacle collision catalog for the 1,600 m Mega Island and the four
//! Air Ride circuits.
//!
//! The runtime source of truth is the mesh-extracted catalog embedded from
//! `assets/data/mega_obstacles.json` (parsed once into a [`OnceLock`], so it is
//! WASM-safe and never touches the filesystem). The hand-authored specs below
//! are the fallback for any track the JSON does not cover, so the game always
//! boots with colliders.
//!
//! Every built-in collider sits on an authored landmark (skyscrapers and boulevard
//! arches, Whisperwood redwoods, caldera walls, mesa hoodoos, harbor cranes,
//! glacier ice pillars, meadow windmills, Sky Citadel columns, Cavern pillars,
//! circuit spires and monoliths). Placement was solved offline against
//! `assets/data/tracks.json`, and the tests below re-check it: no collider comes
//! within [`MEGA_ISLAND_CLEARANCE`] (Mega Island) or [`AIR_RIDE_CLEARANCE`]
//! (circuits) of a spawn, checkpoint gate, boost pad, ramp or rail. The same
//! clearance checks run against the embedded JSON catalog.
//!
//! Ground-anchored Mega Island colliders take their base height from
//! [`mega_terrain_height`], so they stay planted if the heightfield is retuned.
//!
//! Pure Rust and WASM-safe: no I/O, threads or OS APIs.

use std::sync::OnceLock;

use bevy::prelude::*;
use serde::{Deserialize, Serialize};

use crate::mechanics::wall_collision::{ObstacleShape, WorldCollisionMap, WorldObstacle};
use crate::world_interact::mega_terrain::mega_terrain_height;

/// Track id of the Mega Island City Trial map.
pub const MEGA_ISLAND_TRACK_ID: &str = "sunport_city";
/// Track id of the Free Run sandbox, which shares the Mega Island colliders.
pub const MEGA_ISLAND_FREE_RUN_TRACK_ID: &str = "sunport_free_run";
/// Minimum gap between Mega Island colliders and spawns, pads, ramps and rails.
/// Real buildings, Showroom arch legs and boulevard pillars legitimately stand
/// 4–8 m from road edges and pads, so this only guards against overlap.
pub const MEGA_ISLAND_CLEARANCE: f32 = 3.0;
/// Minimum gap between circuit colliders and spawns, gates, pads, ramps and rails.
pub const AIR_RIDE_CLEARANCE: f32 = 3.0;
/// How far ground-anchored colliders extend below the terrain surface, so
/// slopes never leave a gap under them.
pub const GROUND_SINK: f32 = 3.0;
/// Half-width of the racing ribbon laid down by `tools/generate_air_ride_tracks.py`.
pub const AIR_RIDE_RIBBON_HALF_WIDTH: f32 = 10.5;

const DEFAULT_BOUNCINESS: f32 = 0.35;
const DEFAULT_WALL_SLIDE_GRIP: f32 = 0.45;

/// Maps alias circuit ids to the ids used in `tracks.json`
/// (`frost_drift` -> `glacier_drift`, `starlight_pier` -> `nebula_rails`).
pub fn canonical_track_id(track_id: &str) -> &str {
    match track_id {
        "frost_drift" => "glacier_drift",
        "starlight_pier" => "nebula_rails",
        MEGA_ISLAND_FREE_RUN_TRACK_ID => MEGA_ISLAND_TRACK_ID,
        other => other,
    }
}

// ---------------------------------------------------------------------------
// JSON catalog schema
// ---------------------------------------------------------------------------

fn default_bounciness() -> f32 {
    DEFAULT_BOUNCINESS
}

fn default_wall_slide_grip() -> f32 {
    DEFAULT_WALL_SLIDE_GRIP
}

fn default_catalog_version() -> u32 {
    1
}

/// One obstacle in a JSON catalog, tagged by `"kind": "cylinder" | "box" | "wall"`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ObstacleEntry {
    Cylinder {
        id: String,
        center_xz: [f32; 2],
        radius: f32,
        y_min: f32,
        y_max: f32,
        #[serde(default = "default_bounciness")]
        bounciness: f32,
        #[serde(default = "default_wall_slide_grip")]
        wall_slide_grip: f32,
    },
    Box {
        id: String,
        min: [f32; 3],
        max: [f32; 3],
        #[serde(default = "default_bounciness")]
        bounciness: f32,
        #[serde(default = "default_wall_slide_grip")]
        wall_slide_grip: f32,
    },
    Wall {
        id: String,
        a_xz: [f32; 2],
        b_xz: [f32; 2],
        half_thickness: f32,
        y_min: f32,
        y_max: f32,
        #[serde(default = "default_bounciness")]
        bounciness: f32,
        #[serde(default = "default_wall_slide_grip")]
        wall_slide_grip: f32,
    },
}

impl ObstacleEntry {
    pub fn id(&self) -> &str {
        match self {
            Self::Cylinder { id, .. } | Self::Box { id, .. } | Self::Wall { id, .. } => id,
        }
    }

    /// Runtime collider for this entry.
    pub fn to_world_obstacle(&self) -> WorldObstacle {
        match self {
            Self::Cylinder {
                id,
                center_xz,
                radius,
                y_min,
                y_max,
                bounciness,
                wall_slide_grip,
            } => WorldObstacle {
                id: id.clone(),
                shape: ObstacleShape::Cylinder {
                    center_xz: Vec2::from_array(*center_xz),
                    radius: *radius,
                    y_min: *y_min,
                    y_max: *y_max,
                },
                bounciness: *bounciness,
                wall_slide_grip: *wall_slide_grip,
            },
            Self::Box {
                id,
                min,
                max,
                bounciness,
                wall_slide_grip,
            } => WorldObstacle {
                id: id.clone(),
                shape: ObstacleShape::BoxAabb {
                    min: Vec3::from_array(*min),
                    max: Vec3::from_array(*max),
                },
                bounciness: *bounciness,
                wall_slide_grip: *wall_slide_grip,
            },
            Self::Wall {
                id,
                a_xz,
                b_xz,
                half_thickness,
                y_min,
                y_max,
                bounciness,
                wall_slide_grip,
            } => WorldObstacle {
                id: id.clone(),
                shape: ObstacleShape::WallSegment {
                    a_xz: Vec2::from_array(*a_xz),
                    b_xz: Vec2::from_array(*b_xz),
                    half_thickness: *half_thickness,
                    y_min: *y_min,
                    y_max: *y_max,
                },
                bounciness: *bounciness,
                wall_slide_grip: *wall_slide_grip,
            },
        }
    }

    /// Serializable entry for a runtime collider.
    pub fn from_world_obstacle(obstacle: &WorldObstacle) -> Self {
        let id = obstacle.id.clone();
        let (bounciness, wall_slide_grip) = (obstacle.bounciness, obstacle.wall_slide_grip);
        match obstacle.shape {
            ObstacleShape::Cylinder {
                center_xz,
                radius,
                y_min,
                y_max,
            } => Self::Cylinder {
                id,
                center_xz: center_xz.to_array(),
                radius,
                y_min,
                y_max,
                bounciness,
                wall_slide_grip,
            },
            ObstacleShape::BoxAabb { min, max } => Self::Box {
                id,
                min: min.to_array(),
                max: max.to_array(),
                bounciness,
                wall_slide_grip,
            },
            ObstacleShape::WallSegment {
                a_xz,
                b_xz,
                half_thickness,
                y_min,
                y_max,
            } => Self::Wall {
                id,
                a_xz: a_xz.to_array(),
                b_xz: b_xz.to_array(),
                half_thickness,
                y_min,
                y_max,
                bounciness,
                wall_slide_grip,
            },
        }
    }
}

/// All obstacles of one track in a JSON catalog.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TrackObstacleSet {
    pub track_id: String,
    #[serde(default)]
    pub obstacles: Vec<ObstacleEntry>,
}

/// Root of an obstacle catalog file such as `assets/data/mega_obstacles.json`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ObstacleCatalogFile {
    #[serde(default = "default_catalog_version")]
    pub version: u32,
    pub tracks: Vec<TrackObstacleSet>,
}

impl ObstacleCatalogFile {
    /// The built-in (hand-authored fallback) catalog: Mega Island plus every
    /// circuit, keyed by `tracks.json` ids.
    pub fn builtin() -> Self {
        let tracks = std::iter::once(MEGA_ISLAND_TRACK_ID)
            .chain(AIR_RIDE_TRACK_IDS)
            .map(|track_id| TrackObstacleSet {
                track_id: track_id.to_string(),
                obstacles: builtin_obstacles_for_track(track_id)
                    .iter()
                    .map(ObstacleEntry::from_world_obstacle)
                    .collect(),
            })
            .collect();
        Self {
            version: default_catalog_version(),
            tracks,
        }
    }

    /// Obstacle set for `track_id`, resolving circuit aliases on both sides.
    pub fn track(&self, track_id: &str) -> Option<&TrackObstacleSet> {
        let wanted = canonical_track_id(track_id);
        self.tracks
            .iter()
            .find(|set| canonical_track_id(&set.track_id) == wanted)
    }

    /// Runtime colliders for `track_id` (empty when the track is absent).
    pub fn world_obstacles_for(&self, track_id: &str) -> Vec<WorldObstacle> {
        self.track(track_id)
            .map(|set| {
                set.obstacles
                    .iter()
                    .map(ObstacleEntry::to_world_obstacle)
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn to_json_pretty(&self) -> Result<String, serde_json::Error> {
        serde_json::to_string_pretty(self)
    }
}

/// Short name for the catalog document type.
pub type ObstacleCatalog = ObstacleCatalogFile;

/// Parse an obstacle catalog JSON document.
pub fn parse_obstacle_catalog_json(json: &str) -> Result<ObstacleCatalogFile, serde_json::Error> {
    serde_json::from_str(json)
}

/// `assets/data/mega_obstacles.json`, compiled into the binary (native and WASM).
pub const EMBEDDED_OBSTACLE_CATALOG_JSON: &str =
    include_str!("../../assets/data/mega_obstacles.json");

static EMBEDDED_CATALOG: OnceLock<ObstacleCatalog> = OnceLock::new();

/// The embedded mesh-extracted catalog, parsed once on first use. A malformed
/// file logs a warning and yields an empty catalog, so every track falls back
/// to the built-in colliders instead of failing to boot.
pub fn embedded_obstacle_catalog() -> &'static ObstacleCatalog {
    EMBEDDED_CATALOG.get_or_init(|| {
        parse_obstacle_catalog_json(EMBEDDED_OBSTACLE_CATALOG_JSON).unwrap_or_else(|err| {
            warn!("mega_obstacles.json is invalid ({err}); using built-in colliders");
            ObstacleCatalog {
                version: default_catalog_version(),
                tracks: Vec::new(),
            }
        })
    })
}

// ---------------------------------------------------------------------------
// Authored specs
// ---------------------------------------------------------------------------

/// Surface response of a collider.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ObstacleMaterial {
    Stone,
    Marble,
    Glass,
    Steel,
    Timber,
    Basalt,
    Sandstone,
    Ice,
}

impl ObstacleMaterial {
    /// Head-on restitution in `[0, 1]`.
    pub fn bounciness(self) -> f32 {
        match self {
            Self::Stone => 0.30,
            Self::Marble => 0.35,
            Self::Glass => 0.40,
            Self::Steel => 0.50,
            Self::Timber => 0.20,
            Self::Basalt => 0.25,
            Self::Sandstone => 0.25,
            Self::Ice => 0.30,
        }
    }

    /// Scrape friction in `[0, 1]` (higher = grippier, slower slide).
    pub fn wall_slide_grip(self) -> f32 {
        match self {
            Self::Stone => 0.45,
            Self::Marble => 0.25,
            Self::Glass => 0.20,
            Self::Steel => 0.30,
            Self::Timber => 0.70,
            Self::Basalt => 0.60,
            Self::Sandstone => 0.55,
            Self::Ice => 0.08,
        }
    }
}

use ObstacleMaterial::{Basalt, Glass, Ice, Marble, Sandstone, Steel, Stone, Timber};

#[derive(Debug, Clone, Copy)]
enum SpecShape {
    /// Cylinder rooted in the Mega Island terrain; `height` is above ground.
    GroundCylinder {
        x: f32,
        z: f32,
        radius: f32,
        height: f32,
    },
    /// Axis-aligned box rooted in the terrain under its footprint.
    GroundBox {
        x: f32,
        z: f32,
        half_x: f32,
        half_z: f32,
        height: f32,
    },
    /// Wall rooted in the terrain along its length.
    GroundWall {
        a: [f32; 2],
        b: [f32; 2],
        half_thickness: f32,
        height: f32,
    },
    /// Cylinder with absolute heights (sky decks, caverns, flat circuits).
    Cylinder {
        x: f32,
        z: f32,
        radius: f32,
        y_min: f32,
        y_max: f32,
    },
}

#[derive(Debug, Clone, Copy)]
struct ObstacleSpec {
    id: &'static str,
    shape: SpecShape,
    material: ObstacleMaterial,
}

const fn ground_cylinder(
    id: &'static str,
    x: f32,
    z: f32,
    radius: f32,
    height: f32,
    material: ObstacleMaterial,
) -> ObstacleSpec {
    ObstacleSpec {
        id,
        shape: SpecShape::GroundCylinder {
            x,
            z,
            radius,
            height,
        },
        material,
    }
}

const fn ground_box(
    id: &'static str,
    x: f32,
    z: f32,
    half_x: f32,
    half_z: f32,
    height: f32,
    material: ObstacleMaterial,
) -> ObstacleSpec {
    ObstacleSpec {
        id,
        shape: SpecShape::GroundBox {
            x,
            z,
            half_x,
            half_z,
            height,
        },
        material,
    }
}

const fn ground_wall(
    id: &'static str,
    a: [f32; 2],
    b: [f32; 2],
    half_thickness: f32,
    height: f32,
    material: ObstacleMaterial,
) -> ObstacleSpec {
    ObstacleSpec {
        id,
        shape: SpecShape::GroundWall {
            a,
            b,
            half_thickness,
            height,
        },
        material,
    }
}

const fn fixed_cylinder(
    id: &'static str,
    x: f32,
    z: f32,
    radius: f32,
    y_min: f32,
    y_max: f32,
    material: ObstacleMaterial,
) -> ObstacleSpec {
    ObstacleSpec {
        id,
        shape: SpecShape::Cylinder {
            x,
            z,
            radius,
            y_min,
            y_max,
        },
        material,
    }
}

impl ObstacleSpec {
    fn build(&self) -> WorldObstacle {
        let shape = match self.shape {
            SpecShape::GroundCylinder {
                x,
                z,
                radius,
                height,
            } => {
                let ground = mega_terrain_height(x, z);
                ObstacleShape::Cylinder {
                    center_xz: Vec2::new(x, z),
                    radius,
                    y_min: ground - GROUND_SINK,
                    y_max: ground + height,
                }
            }
            SpecShape::GroundBox {
                x,
                z,
                half_x,
                half_z,
                height,
            } => {
                let samples = [
                    (x, z),
                    (x - half_x, z - half_z),
                    (x - half_x, z + half_z),
                    (x + half_x, z - half_z),
                    (x + half_x, z + half_z),
                ];
                let (lo, hi) = terrain_span(samples);
                ObstacleShape::BoxAabb {
                    min: Vec3::new(x - half_x, lo - GROUND_SINK, z - half_z),
                    max: Vec3::new(x + half_x, hi + height, z + half_z),
                }
            }
            SpecShape::GroundWall {
                a,
                b,
                half_thickness,
                height,
            } => {
                let samples = [0.0, 0.25, 0.5, 0.75, 1.0]
                    .map(|t| (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t));
                let (lo, hi) = terrain_span(samples);
                ObstacleShape::WallSegment {
                    a_xz: Vec2::from_array(a),
                    b_xz: Vec2::from_array(b),
                    half_thickness,
                    y_min: lo - GROUND_SINK,
                    y_max: hi + height,
                }
            }
            SpecShape::Cylinder {
                x,
                z,
                radius,
                y_min,
                y_max,
            } => ObstacleShape::Cylinder {
                center_xz: Vec2::new(x, z),
                radius,
                y_min,
                y_max,
            },
        };
        WorldObstacle {
            id: self.id.to_string(),
            shape,
            bounciness: self.material.bounciness(),
            wall_slide_grip: self.material.wall_slide_grip(),
        }
    }
}

/// Lowest and highest terrain height over `samples`.
fn terrain_span<const N: usize>(samples: [(f32, f32); N]) -> (f32, f32) {
    samples
        .iter()
        .map(|&(x, z)| mega_terrain_height(x, z))
        .fold((f32::INFINITY, f32::NEG_INFINITY), |(lo, hi), h| {
            (lo.min(h), hi.max(h))
        })
}

// Coordinates: +Y up, North = -Z, East = +X (see `mega_terrain`).
// Positions follow the authored landmarks in `tools/mega_island/` and
// `tools/generate_maps.py`; colliders that would crowd a pad, ramp, rail or
// spawn were shrunk, nudged or omitted.

#[rustfmt::skip]
const MEGA_ISLAND_SPECS: &[ObstacleSpec] = &[
    // City Downtown: pastel skyscrapers and boulevard welcome-arch pillars.
    ground_cylinder("city_skyscraper_t01", 78.0, -72.0, 8.7, 79.0, Glass),
    ground_cylinder("city_skyscraper_t02", 142.0, -62.0, 9.0, 65.0, Glass),
    ground_cylinder("city_skyscraper_t04", 148.0, -142.0, 15.5, 83.0, Glass),
    ground_cylinder("city_skyscraper_t06", -176.0, -64.0, 14.0, 53.0, Glass),
    ground_cylinder("city_skyscraper_t07", -148.0, -152.0, 15.0, 75.0, Glass),
    ground_cylinder("city_skyscraper_t08", -74.0, 76.0, 10.1, 73.0, Glass),
    ground_cylinder("city_skyscraper_t10", -66.0, 156.0, 15.5, 85.0, Glass),
    ground_cylinder("city_skyscraper_t11", -152.0, 144.0, 14.0, 47.0, Glass),
    ground_cylinder("city_skyscraper_t13", 192.0, 42.0, 13.5, 29.0, Glass),
    ground_cylinder("city_skyscraper_t14", 102.0, 194.0, 13.5, 35.0, Glass),
    ground_cylinder("city_arch_north_pillar_a", -14.0, -188.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_north_pillar_b", 14.0, -188.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_south_pillar_a", -14.0, 188.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_south_pillar_b", 14.0, 188.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_east_pillar_a", 188.0, 14.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_east_pillar_b", 188.0, -14.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_west_pillar_a", -188.0, 14.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_west_pillar_b", -188.0, -14.0, 2.2, 17.5, Marble),
    ground_cylinder("city_arch_ne_pillar_a", 102.22, -117.78, 2.2, 14.5, Marble),
    // Whisperwood Forest: giant redwoods around the World Tree (left open).
    ground_cylinder("forest_giant_redwood_01", -534.0, -327.0, 4.5, 72.0, Timber),
    ground_cylinder("forest_giant_redwood_02", -470.0, -280.0, 4.0, 66.0, Timber),
    ground_cylinder("forest_giant_redwood_03", -380.0, -300.0, 4.2, 70.0, Timber),
    ground_cylinder("forest_giant_redwood_04", -360.0, -400.0, 4.6, 76.0, Timber),
    ground_cylinder("forest_giant_redwood_05", -392.0, -439.0, 4.0, 64.0, Timber),
    ground_cylinder("forest_giant_redwood_06", -504.0, -418.0, 4.4, 74.0, Timber),
    ground_cylinder("forest_giant_redwood_07", -560.0, -380.0, 3.8, 60.0, Timber),
    ground_cylinder("forest_giant_redwood_08", -250.0, -320.0, 3.6, 58.0, Timber),
    ground_cylinder("forest_giant_redwood_09", -300.0, -380.0, 4.0, 62.0, Timber),
    // Magma Volcano: inner caldera-lip walls (gaps left for the rim rail and sky jump).
    ground_wall("volcano_caldera_wall_01", [384.0, -360.0], [386.1, -375.2], 1.6, 7.0, Basalt),
    ground_wall("volcano_caldera_wall_02", [388.3, -381.4], [396.0, -394.7], 1.6, 7.0, Basalt),
    ground_wall("volcano_caldera_wall_03", [400.4, -399.6], [412.6, -408.9], 1.6, 7.0, Basalt),
    ground_wall("volcano_caldera_wall_04", [418.6, -411.7], [433.4, -415.6], 1.6, 7.0, Basalt),
    ground_wall("volcano_caldera_wall_05", [440.0, -416.0], [455.2, -413.9], 1.6, 7.0, Basalt),
    ground_wall("volcano_caldera_wall_06", [461.4, -411.7], [474.7, -404.0], 1.6, 7.0, Basalt),
    ground_wall("volcano_caldera_wall_07", [479.6, -399.6], [488.9, -387.4], 1.6, 7.0, Basalt),
    // Magma Volcano: basalt spires on the outer flanks.
    ground_cylinder("volcano_basalt_spire_01", 520.0, -300.0, 6.0, 34.0, Basalt),
    ground_cylinder("volcano_basalt_spire_02", 520.0, -430.0, 6.5, 38.0, Basalt),
    ground_cylinder("volcano_basalt_spire_03", 470.0, -470.0, 6.0, 32.0, Basalt),
    ground_cylinder("volcano_basalt_spire_04", 360.0, -440.0, 5.5, 30.0, Basalt),
    ground_cylinder("volcano_basalt_spire_05", 504.0, -200.0, 5.5, 28.0, Basalt),
    // Redrock Western Frontier: mesa hoodoos.
    ground_cylinder("western_mesa_hoodoo_01", -460.0, 250.0, 7.0, 34.0, Sandstone),
    ground_cylinder("western_mesa_hoodoo_02", -600.0, 330.0, 8.0, 40.0, Sandstone),
    ground_cylinder("western_mesa_hoodoo_03", -380.0, 480.0, 7.0, 30.0, Sandstone),
    ground_cylinder("western_mesa_hoodoo_04", -250.0, 420.0, 6.5, 28.0, Sandstone),
    ground_cylinder("western_mesa_hoodoo_05", -480.0, 520.0, 7.5, 36.0, Sandstone),
    // Redrock Western Frontier: canyon rim walls.
    ground_wall("western_canyon_rim_wall_01", [-597.52, 359.33], [-582.48, 400.67], 2.5, 10.0, Sandstone),
    ground_wall("western_canyon_rim_wall_02", [-466.79, 432.16], [-429.21, 445.84], 2.5, 10.0, Sandstone),
    ground_wall("western_canyon_rim_wall_03", [-353.84, 383.09], [-366.16, 416.91], 2.5, 10.0, Sandstone),
    ground_wall("western_canyon_rim_wall_04", [-459.68, 290.0], [-494.32, 310.0], 2.5, 10.0, Sandstone),
    // Crescent Harbor: lighthouse plinth, gantry crane bases and container stacks.
    ground_cylinder("harbor_lighthouse_plinth", 510.0, 360.0, 5.5, 15.0, Stone),
    ground_box("harbor_gantry_crane_base_01", 467.0, 345.0, 3.5, 3.5, 24.0, Steel),
    ground_box("harbor_gantry_crane_base_02", 470.0, 300.0, 3.5, 3.5, 24.0, Steel),
    ground_box("harbor_gantry_crane_base_03", 361.0, 436.0, 3.5, 3.5, 24.0, Steel),
    ground_box("harbor_gantry_crane_base_04", 347.0, 470.0, 3.5, 3.5, 24.0, Steel),
    ground_box("harbor_container_stack_01", 380.0, 330.0, 6.2, 1.3, 7.8, Steel),
    ground_box("harbor_container_stack_02", 440.0, 300.0, 1.3, 6.2, 7.8, Steel),
    ground_box("harbor_container_stack_03", 448.0, 371.0, 6.2, 1.3, 7.8, Steel),
    ground_box("harbor_container_stack_04", 360.0, 360.0, 1.3, 6.2, 7.8, Steel),
    // Frostpeak Glacier: ice pillars.
    ground_cylinder("glacier_ice_pillar_01", -80.0, -420.0, 4.5, 30.0, Ice),
    ground_cylinder("glacier_ice_pillar_02", 80.0, -400.0, 4.5, 28.0, Ice),
    ground_cylinder("glacier_ice_pillar_03", -100.0, -520.0, 5.0, 34.0, Ice),
    ground_cylinder("glacier_ice_pillar_04", 120.0, -520.0, 5.0, 32.0, Ice),
    ground_cylinder("glacier_ice_pillar_05", -60.0, -600.0, 4.5, 30.0, Ice),
    ground_cylinder("glacier_ice_pillar_06", 60.0, -630.0, 4.5, 26.0, Ice),
    // Emerald Windmill Meadows: farm windmill towers.
    ground_cylinder("meadows_windmill_tower_01", -160.0, 520.0, 2.6, 22.0, Timber),
    ground_cylinder("meadows_windmill_tower_02", 150.0, 470.0, 2.6, 22.0, Timber),
    ground_cylinder("meadows_windmill_tower_03", -71.0, 661.0, 2.6, 22.0, Timber),
    ground_cylinder("meadows_windmill_tower_04", 80.0, 640.0, 2.6, 22.0, Timber),
    // Floating Sky Citadel (deck y = 165): cathedral colonnade, spire and palace columns.
    fixed_cylinder("sky_cathedral_column_01", 15.24, -83.69, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_02", 6.31, -74.76, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_03", -6.31, -74.76, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_04", -15.24, -83.69, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_05", -15.24, -96.31, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_06", -6.31, -105.24, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_07", 6.31, -105.24, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_column_08", 15.24, -96.31, 1.9, 165.0, 182.0, Marble),
    fixed_cylinder("sky_cathedral_spire_core", 0.0, -90.0, 4.0, 182.0, 210.0, Marble),
    fixed_cylinder("sky_palace_column_01", -79.17, -68.63, 2.2, 165.0, 196.0, Marble),
    fixed_cylinder("sky_palace_column_02", -58.09, -147.88, 2.2, 165.0, 196.0, Marble),
    fixed_cylinder("sky_palace_column_03", -21.37, -169.17, 2.2, 165.0, 196.0, Marble),
    fixed_cylinder("sky_palace_column_04", 21.08, -169.24, 2.2, 165.0, 196.0, Marble),
    fixed_cylinder("sky_palace_column_05", 57.88, -148.09, 2.2, 165.0, 196.0, Marble),
    // Crystal Cavern corridor (at grade, y ≈ 7..9 m): support pillars.
    ground_cylinder("cavern_support_pillar_01", -150.0, -335.0, 3.0, 14.0, Steel),
    ground_cylinder("cavern_support_pillar_02", -90.0, -335.0, 3.0, 14.0, Steel),
    ground_cylinder("cavern_support_pillar_03", 90.0, -335.0, 3.0, 14.0, Steel),
    ground_cylinder("cavern_support_pillar_04", 150.0, -335.0, 3.0, 14.0, Steel),
    ground_cylinder("cavern_support_pillar_05", -120.0, -225.0, 3.0, 14.0, Steel),
    ground_cylinder("cavern_support_pillar_06", 120.0, -225.0, 3.0, 14.0, Steel),
];

#[rustfmt::skip]
const SKY_MEADOW_SPECS: &[ObstacleSpec] = &[
    fixed_cylinder("meadow_sunspire_bell_tower", 0.0, 0.0, 6.2, -0.5, 34.5, Stone),
    fixed_cylinder("meadow_hill_1_cypress_1", 72.9, -34.8, 2.8, -0.5, 17.9, Timber),
    fixed_cylinder("meadow_hill_1_cypress_2", 89.8, -46.5, 2.8, -0.5, 17.9, Timber),
    fixed_cylinder("meadow_hill_2_cypress_1", -93.8, -28.4, 2.8, -0.5, 19.14, Timber),
    fixed_cylinder("meadow_hill_2_cypress_2", -75.6, -41.0, 2.8, -0.5, 19.14, Timber),
    fixed_cylinder("meadow_hill_3_cypress_1", -86.75, 69.0, 2.8, -0.5, 17.28, Timber),
    fixed_cylinder("meadow_hill_3_cypress_2", -70.5, 57.75, 2.8, -0.5, 17.28, Timber),
    fixed_cylinder("meadow_hill_4_cypress_1", 67.6, 70.8, 2.8, -0.5, 16.97, Timber),
    fixed_cylinder("meadow_hill_4_cypress_2", 83.2, 60.0, 2.8, -0.5, 16.97, Timber),
    fixed_cylinder("meadow_outer_stone_arch_1_pillar_a", 94.58, 29.26, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_1_pillar_b", 111.77, 34.58, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_2_pillar_a", -32.01, 93.68, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_2_pillar_b", -37.82, 110.72, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_3_pillar_a", -95.71, -25.3, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_3_pillar_b", -113.12, -29.9, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_4_pillar_a", 18.46, -97.26, 1.8, -0.5, 12.0, Stone),
    fixed_cylinder("meadow_outer_stone_arch_4_pillar_b", 21.82, -114.95, 1.8, -0.5, 12.0, Stone),
];

#[rustfmt::skip]
const EMBER_CALDERA_SPECS: &[ObstacleSpec] = &[
    fixed_cylinder("caldera_volcano_core", 0.0, 0.0, 16.0, -0.5, 24.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_01", -98.0, 46.0, 7.65, -0.5, 28.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_02", -86.0, -68.0, 8.5, -0.5, 30.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_03", -28.0, -100.0, 10.2, -0.5, 36.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_04", 42.0, -96.0, 8.92, -0.5, 32.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_05", 96.0, -52.0, 9.35, -0.5, 34.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_06", 102.0, 16.0, 8.07, -0.5, 29.0, Basalt),
    fixed_cylinder("caldera_basalt_spire_07", 82.0, 74.0, 8.5, -0.5, 26.0, Basalt),
    fixed_cylinder("caldera_rim_spire_01", 111.0, 1.0, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_02", 79.37, 77.37, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_03", 3.0, 109.0, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_04", -73.37, 77.37, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_05", -105.0, 1.0, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_06", -73.37, -75.37, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_07", 3.0, -107.0, 4.5, -0.5, 22.0, Basalt),
    fixed_cylinder("caldera_rim_spire_08", 79.37, -75.37, 4.5, -0.5, 22.0, Basalt),
];

#[rustfmt::skip]
const FROST_DRIFT_SPECS: &[ObstacleSpec] = &[
    fixed_cylinder("glacier_ice_spire_base", 0.0, 0.0, 12.0, -0.5, 6.0, Ice),
    fixed_cylinder("glacier_ice_spire_shaft", 0.0, 0.0, 6.5, 6.0, 35.0, Ice),
    fixed_cylinder("glacier_ice_monolith_east", 11.0, 6.0, 4.2, -0.5, 17.0, Ice),
    fixed_cylinder("glacier_ice_monolith_west", -10.0, -7.0, 4.6, -0.5, 19.0, Ice),
    fixed_cylinder("glacier_alpine_peak_01", -95.0, -48.0, 13.2, -0.5, 25.5, Stone),
    fixed_cylinder("glacier_alpine_peak_02", -92.0, 48.0, 12.1, -0.5, 22.5, Stone),
    fixed_cylinder("glacier_alpine_peak_03", 96.0, 62.0, 12.1, -0.5, 24.0, Stone),
    fixed_cylinder("glacier_alpine_peak_04", 98.0, -42.0, 13.75, -0.5, 28.5, Stone),
    fixed_cylinder("glacier_ice_monolith_outer_01", 89.27, 83.16, 4.0, -0.5, 24.0, Ice),
    fixed_cylinder("glacier_ice_monolith_outer_02", 32.63, 117.55, 4.0, -0.5, 24.0, Ice),
    fixed_cylinder("glacier_ice_monolith_outer_03", -89.96, 82.41, 4.0, -0.5, 24.0, Ice),
    fixed_cylinder("glacier_ice_monolith_outer_04", -88.56, -83.91, 4.0, -0.5, 24.0, Ice),
    fixed_cylinder("glacier_ice_monolith_outer_05", -25.72, -119.26, 4.0, -0.5, 24.0, Ice),
    fixed_cylinder("glacier_ice_monolith_outer_06", 94.62, -77.01, 4.0, -0.5, 24.0, Ice),
];

#[rustfmt::skip]
const STARLIGHT_PIER_SPECS: &[ObstacleSpec] = &[
    fixed_cylinder("starlight_pier_beacon_south", 0.0, 95.0, 3.4, -0.5, 22.0, Steel),
    fixed_cylinder("starlight_pier_beacon_east", 97.0, 0.0, 3.4, -0.5, 22.0, Steel),
    fixed_cylinder("starlight_pier_beacon_north", 0.0, -98.0, 3.4, -0.5, 22.0, Steel),
    fixed_cylinder("starlight_pier_beacon_west", -97.0, 0.0, 3.4, -0.5, 22.0, Steel),
    fixed_cylinder("starlight_pier_pylon_01", 102.0, 0.0, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_02", 95.85, 34.89, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_03", 78.14, 65.56, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_04", 51.0, 88.33, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_05", 17.71, 100.45, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_06", -17.71, 100.45, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_07", -51.0, 88.33, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_08", -78.14, 65.56, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_09", -95.85, 34.89, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_10", -102.0, 0.0, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_11", -95.85, -34.89, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_12", -78.14, -65.56, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_13", -51.0, -88.33, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_14", -17.71, -100.45, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_15", 17.71, -100.45, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_16", 51.0, -88.33, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_17", 78.14, -65.56, 2.2, -12.0, 4.0, Steel),
    fixed_cylinder("starlight_pier_pylon_18", 95.85, -34.89, 2.2, -12.0, 4.0, Steel),
];

/// Circuit ids (as in `tracks.json`) that have an authored obstacle set.
pub const AIR_RIDE_TRACK_IDS: [&str; 4] = [
    "sky_meadow",
    "ember_caldera",
    "glacier_drift",
    "nebula_rails",
];

fn build_specs(specs: &[ObstacleSpec]) -> Vec<WorldObstacle> {
    specs.iter().map(ObstacleSpec::build).collect()
}

/// Hand-authored fallback colliders across all ten Mega Island regions.
pub fn builtin_mega_island_obstacles() -> Vec<WorldObstacle> {
    build_specs(MEGA_ISLAND_SPECS)
}

/// Hand-authored fallback colliders for an Air Ride circuit. Accepts both
/// `tracks.json` ids and the `frost_drift` / `starlight_pier` aliases; unknown
/// ids yield nothing.
pub fn builtin_air_ride_track_obstacles(track_id: &str) -> Vec<WorldObstacle> {
    let specs = match canonical_track_id(track_id) {
        "sky_meadow" => SKY_MEADOW_SPECS,
        "ember_caldera" => EMBER_CALDERA_SPECS,
        "glacier_drift" => FROST_DRIFT_SPECS,
        "nebula_rails" => STARLIGHT_PIER_SPECS,
        _ => &[],
    };
    build_specs(specs)
}

/// Hand-authored fallback colliders for any track id.
pub fn builtin_obstacles_for_track(track_id: &str) -> Vec<WorldObstacle> {
    if is_mega_island_track(track_id) {
        builtin_mega_island_obstacles()
    } else {
        builtin_air_ride_track_obstacles(track_id)
    }
}

/// Runtime solid colliders across the whole Mega Island (City Trial and Free Run).
pub fn build_mega_island_obstacles() -> Vec<WorldObstacle> {
    build_obstacles_for_track(MEGA_ISLAND_TRACK_ID)
}

/// Runtime colliders for an Air Ride circuit (empty for Mega Island ids and
/// unknown ids). Accepts the `frost_drift` / `starlight_pier` aliases.
pub fn build_air_ride_track_obstacles(track_id: &str) -> Vec<WorldObstacle> {
    if is_mega_island_track(track_id) {
        return Vec::new();
    }
    build_obstacles_for_track(track_id)
}

/// True for every track id that plays on the Mega Island (City Trial and Free Run).
pub fn is_mega_island_track(track_id: &str) -> bool {
    canonical_track_id(track_id) == MEGA_ISLAND_TRACK_ID
}

/// `true` when the embedded JSON catalog supplies (non-empty) colliders for `track_id`.
pub fn catalog_covers_track(track_id: &str) -> bool {
    embedded_obstacle_catalog()
        .track(canonical_track_id(track_id))
        .is_some_and(|set| !set.obstacles.is_empty())
}

/// Runtime colliders for any track id (Mega Island or circuit): the embedded
/// mesh-extracted JSON catalog for `canonical_track_id(track_id)`, falling back
/// to the hand-authored builders when the JSON has no (or an empty) entry.
pub fn build_obstacles_for_track(track_id: &str) -> Vec<WorldObstacle> {
    let canonical = canonical_track_id(track_id);
    if catalog_covers_track(canonical) {
        embedded_obstacle_catalog().world_obstacles_for(canonical)
    } else {
        builtin_obstacles_for_track(canonical)
    }
}

/// Spatially hashed collision map for `track_id`.
pub fn build_collision_map_for_track(track_id: &str) -> WorldCollisionMap {
    WorldCollisionMap::from_obstacles(build_obstacles_for_track(track_id))
}

/// Euclidean distance from `pos` to the solid volume of `shape` (0 inside).
pub fn obstacle_distance(shape: &ObstacleShape, pos: Vec3) -> f32 {
    let p = Vec2::new(pos.x, pos.z);
    let vertical = |y_min: f32, y_max: f32| (y_min - pos.y).max(pos.y - y_max).max(0.0);
    match *shape {
        ObstacleShape::Cylinder {
            center_xz,
            radius,
            y_min,
            y_max,
        } => {
            let dxz = (p.distance(center_xz) - radius).max(0.0);
            dxz.hypot(vertical(y_min, y_max))
        }
        ObstacleShape::BoxAabb { min, max } => (min - pos).max(pos - max).max(Vec3::ZERO).length(),
        ObstacleShape::WallSegment {
            a_xz,
            b_xz,
            half_thickness,
            y_min,
            y_max,
        } => {
            let ab = b_xz - a_xz;
            let len2 = ab.length_squared();
            let t = if len2 > f32::EPSILON {
                ((p - a_xz).dot(ab) / len2).clamp(0.0, 1.0)
            } else {
                0.0
            };
            let dxz = (p.distance(a_xz + ab * t) - half_thickness).max(0.0);
            dxz.hypot(vertical(y_min, y_max))
        }
    }
}

/// `true` when `pos` is at least `min_clearance` away from every obstacle.
pub fn point_clears_obstacles(pos: Vec3, min_clearance: f32, obstacles: &[WorldObstacle]) -> bool {
    obstacles
        .iter()
        .all(|o| obstacle_distance(&o.shape, pos) >= min_clearance)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{GameData, TrackMode, TrackSpec};
    use crate::world_interact::mega_terrain::{MegaBiome, dominant_biome};

    /// A gameplay point that must stay `required` metres from every obstacle.
    struct Keepout {
        label: String,
        pos: Vec3,
        required: f32,
    }

    fn v(p: [f32; 3]) -> Vec3 {
        Vec3::from_array(p)
    }

    /// Samples (every <= 1 m) of the axis-aligned XZ footprint of a pad or ramp,
    /// matching the axis-aligned trigger test in `racer.rs`.
    fn footprint_samples(label: String, center: [f32; 3], size: [f32; 3], out: &mut Vec<Keepout>) {
        let (hx, hz) = (0.5 * size[0].abs(), 0.5 * size[2].abs());
        let (nx, nz) = (
            (2.0 * hx).ceil().max(1.0) as usize,
            (2.0 * hz).ceil().max(1.0) as usize,
        );
        for i in 0..=nx {
            for j in 0..=nz {
                let x = center[0] - hx + 2.0 * hx * i as f32 / nx as f32;
                let z = center[2] - hz + 2.0 * hz * j as f32 / nz as f32;
                out.push(Keepout {
                    label: label.clone(),
                    pos: Vec3::new(x, center[1], z),
                    required: 0.0,
                });
            }
        }
    }

    /// Spawn, checkpoint gate centers, pad/ramp footprints and rail samples
    /// (every <= 1 m), each needing `clearance` to the nearest collider surface.
    ///
    /// Gates only keep their center line clear: their trigger spheres are 15–22 m
    /// wide, and real landmarks (Starlight Spire legs, circuit arch pillars)
    /// legitimately stand inside them, just as they would around a real gate.
    fn keepouts(track: &TrackSpec, clearance: f32) -> Vec<Keepout> {
        let mut out = vec![Keepout {
            label: "spawn".into(),
            pos: v(track.spawn),
            required: clearance,
        }];
        for (i, cp) in track.checkpoints.iter().enumerate() {
            out.push(Keepout {
                label: format!("checkpoint {i}"),
                pos: v(cp.position),
                required: clearance,
            });
        }
        for (i, pad) in track.boost_pads.iter().enumerate() {
            footprint_samples(format!("boost pad {i}"), pad.position, pad.size, &mut out);
        }
        for (i, ramp) in track.ramps.iter().enumerate() {
            footprint_samples(format!("ramp {i}"), ramp.position, ramp.size, &mut out);
        }
        for rail in &track.rails {
            for seg in rail.points.windows(2) {
                let (a, b) = (v(seg[0]), v(seg[1]));
                let steps = a.distance(b).ceil().max(1.0) as usize;
                for s in 0..=steps {
                    out.push(Keepout {
                        label: format!("rail {}", rail.id),
                        pos: a.lerp(b, s as f32 / steps as f32),
                        required: clearance,
                    });
                }
            }
        }
        for k in &mut out {
            k.required = clearance;
        }
        out
    }

    /// Polar racing centerline, mirroring `tools/generate_air_ride_tracks.py`.
    fn racing_line(track: &TrackSpec) -> Vec<Vec3> {
        let mut anchors: Vec<(f32, f32)> = std::iter::once(track.spawn)
            .chain(track.checkpoints.iter().map(|c| c.position))
            .chain(track.ramps.iter().map(|r| r.position))
            .chain(track.boost_pads.iter().map(|b| b.position))
            .map(|[x, _, z]| (z.atan2(x), x.hypot(z)))
            .collect();
        anchors.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.total_cmp(&b.1)));
        anchors.dedup();
        let n = anchors.len();
        let mut line = Vec::new();
        for i in 0..n {
            let (a, r) = anchors[i];
            let (mut b, s) = anchors[(i + 1) % n];
            if i == n - 1 {
                b += std::f32::consts::TAU;
            }
            let steps = ((b - a) / 0.02).ceil().max(1.0) as usize;
            for j in 0..steps {
                let t = j as f32 / steps as f32;
                let (ang, rad) = (a + (b - a) * t, r + (s - r) * t);
                line.push(Vec3::new(rad * ang.cos(), 1.5, rad * ang.sin()));
            }
        }
        line
    }

    fn obstacles_for(track: &TrackSpec) -> Vec<WorldObstacle> {
        build_obstacles_for_track(&track.id)
    }

    fn clearance_for(track: &TrackSpec) -> f32 {
        if track.mode.is_open_world() {
            MEGA_ISLAND_CLEARANCE
        } else {
            AIR_RIDE_CLEARANCE
        }
    }

    fn shape_center(shape: &ObstacleShape) -> Vec3 {
        match *shape {
            ObstacleShape::Cylinder {
                center_xz,
                y_min,
                y_max,
                ..
            } => Vec3::new(center_xz.x, 0.5 * (y_min + y_max), center_xz.y),
            ObstacleShape::BoxAabb { min, max } => 0.5 * (min + max),
            ObstacleShape::WallSegment {
                a_xz,
                b_xz,
                y_min,
                y_max,
                ..
            } => {
                let c = 0.5 * (a_xz + b_xz);
                Vec3::new(c.x, 0.5 * (y_min + y_max), c.y)
            }
        }
    }

    #[test]
    fn every_track_builds_a_non_empty_collision_map() {
        let data = GameData::load_embedded();
        assert_eq!(
            data.tracks
                .iter()
                .filter(|t| !is_mega_island_track(&t.id))
                .count(),
            AIR_RIDE_TRACK_IDS.len()
        );
        for track in &data.tracks {
            let obstacles = obstacles_for(track);
            let map = build_collision_map_for_track(&track.id);
            assert!(!map.is_empty(), "{} has no colliders", track.id);
            assert_eq!(map.len(), obstacles.len(), "{}", track.id);
            assert_eq!(map.obstacles(), obstacles.as_slice(), "{}", track.id);
        }
    }

    #[test]
    fn aliases_and_unknown_ids_resolve() {
        assert_eq!(
            build_air_ride_track_obstacles("frost_drift"),
            build_air_ride_track_obstacles("glacier_drift")
        );
        assert_eq!(
            build_air_ride_track_obstacles("starlight_pier"),
            build_air_ride_track_obstacles("nebula_rails")
        );
        assert!(build_air_ride_track_obstacles("sunport_city").is_empty());
        assert!(build_air_ride_track_obstacles("no_such_track").is_empty());
        assert!(build_collision_map_for_track("no_such_track").is_empty());
        assert_eq!(
            build_collision_map_for_track(MEGA_ISLAND_TRACK_ID).len(),
            build_mega_island_obstacles().len()
        );
        // Free Run shares the full Mega Island collision map.
        assert!(is_mega_island_track(MEGA_ISLAND_FREE_RUN_TRACK_ID));
        assert!(build_air_ride_track_obstacles(MEGA_ISLAND_FREE_RUN_TRACK_ID).is_empty());
        assert_eq!(
            build_obstacles_for_track(MEGA_ISLAND_FREE_RUN_TRACK_ID),
            build_mega_island_obstacles()
        );
        assert_eq!(
            ObstacleCatalogFile::builtin().world_obstacles_for(MEGA_ISLAND_FREE_RUN_TRACK_ID),
            builtin_mega_island_obstacles()
        );
        assert_eq!(
            builtin_air_ride_track_obstacles("frost_drift"),
            builtin_air_ride_track_obstacles("glacier_drift")
        );
        assert!(builtin_air_ride_track_obstacles(MEGA_ISLAND_TRACK_ID).is_empty());
    }

    #[test]
    fn every_obstacle_has_finite_well_formed_geometry() {
        let data = GameData::load_embedded();
        for track in &data.tracks {
            for o in obstacles_for(track) {
                assert!(!o.id.is_empty());
                assert!((0.0..=1.0).contains(&o.bounciness), "{}", o.id);
                assert!((0.0..=1.0).contains(&o.wall_slide_grip), "{}", o.id);
                match o.shape {
                    ObstacleShape::Cylinder {
                        center_xz,
                        radius,
                        y_min,
                        y_max,
                    } => {
                        assert!(center_xz.is_finite() && y_min.is_finite(), "{}", o.id);
                        assert!(radius.is_finite() && radius > 0.0, "{}", o.id);
                        assert!(y_max.is_finite() && y_max > y_min, "{}", o.id);
                    }
                    ObstacleShape::BoxAabb { min, max } => {
                        assert!(min.is_finite() && max.is_finite(), "{}", o.id);
                        assert!(max.cmpgt(min).all(), "{}", o.id);
                    }
                    ObstacleShape::WallSegment {
                        a_xz,
                        b_xz,
                        half_thickness,
                        y_min,
                        y_max,
                    } => {
                        assert!(a_xz.is_finite() && b_xz.is_finite(), "{}", o.id);
                        assert!(a_xz.distance(b_xz) > 1.0, "{}", o.id);
                        assert!(half_thickness.is_finite() && half_thickness > 0.0);
                        assert!(y_min.is_finite() && y_max.is_finite() && y_max > y_min);
                    }
                }
            }
        }
    }

    #[test]
    fn obstacle_ids_are_unique_per_track() {
        let data = GameData::load_embedded();
        for track in &data.tracks {
            let obstacles = obstacles_for(track);
            let ids: std::collections::HashSet<_> = obstacles.iter().map(|o| &o.id).collect();
            assert_eq!(ids.len(), obstacles.len(), "duplicate id in {}", track.id);
        }
    }

    #[test]
    fn no_obstacle_crowds_spawns_gates_pads_ramps_or_rails() {
        let data = GameData::load_embedded();
        let mut violations = Vec::new();
        for track in &data.tracks {
            let obstacles = obstacles_for(track);
            for k in keepouts(track, clearance_for(track)) {
                let mut clear = true;
                for o in &obstacles {
                    let d = obstacle_distance(&o.shape, k.pos);
                    if d < k.required {
                        clear = false;
                        let line = format!(
                            "{}: {} is {d:.2} m from {} at {} (needs {:.2})",
                            track.id, o.id, k.label, k.pos, k.required
                        );
                        // Rails are sampled every metre: report each collider once per rail.
                        let key = format!("{}: {} is", track.id, o.id);
                        if !violations
                            .iter()
                            .any(|v: &String| v.starts_with(&key) && v.contains(&k.label))
                        {
                            violations.push(line);
                        }
                    }
                }
                assert_eq!(point_clears_obstacles(k.pos, k.required, &obstacles), clear);
            }
        }
        assert!(
            violations.is_empty(),
            "{} keepout violations:\n{}",
            violations.len(),
            violations.join("\n")
        );
    }

    #[test]
    fn no_obstacle_swallows_an_item_spawn() {
        let data = GameData::load_embedded();
        for track in &data.tracks {
            let obstacles = obstacles_for(track);
            for spawn in &track.item_spawns {
                assert!(
                    point_clears_obstacles(v(spawn.position), 2.5, &obstacles),
                    "{}: item spawn {:?} is inside a collider",
                    track.id,
                    spawn.position
                );
            }
        }
    }

    #[test]
    fn circuit_obstacles_stay_off_the_racing_ribbon_and_inside_the_arena() {
        let data = GameData::load_embedded();
        // Real road-straddling stone arches and boost gates stand on the curbs at
        // >= 7.0 m from the centerline (>= 14 m clear drive-through opening).
        let shoulder = 7.0;
        for track in data.tracks.iter().filter(|t| t.mode == TrackMode::AirRide) {
            let obstacles = obstacles_for(track);
            assert!(obstacles.len() >= 8, "{} is too sparse", track.id);
            let mut on_line: Vec<String> = Vec::new();
            for p in racing_line(track) {
                for o in &obstacles {
                    let d = obstacle_distance(&o.shape, p);
                    if d < shoulder && !on_line.iter().any(|l| l.starts_with(&o.id)) {
                        on_line.push(format!("{} ({d:.2} m from the line near {p})", o.id));
                    }
                }
            }
            assert!(
                on_line.is_empty(),
                "{}: colliders on the racing ribbon:\n{}",
                track.id,
                on_line.join("\n")
            );
            for o in &obstacles {
                let c = shape_center(&o.shape);
                assert!(c.x.hypot(c.z) < track.arena_radius, "{}", o.id);
            }
        }
    }

    /// Every land region has colliders. The Crystal Cavern is the at-grade
    /// corridor `dominant_biome` labels directly (`|x| <= 170`,
    /// `-345 <= z <= -215`, below the Sky Citadel band).
    fn assert_covers_every_region(obstacles: &[WorldObstacle], label: &str) {
        let regions: std::collections::HashSet<MegaBiome> = obstacles
            .iter()
            .map(|o| {
                let c = shape_center(&o.shape);
                dominant_biome(c.x, c.z, c.y)
            })
            .collect();
        for biome in MegaBiome::ALL {
            if biome != MegaBiome::Ocean {
                assert!(
                    regions.contains(&biome),
                    "{label}: no collider in {biome:?}"
                );
            }
        }
    }

    #[test]
    fn mega_island_covers_every_region_with_a_sane_count() {
        let builtin = builtin_mega_island_obstacles();
        assert!((60..=90).contains(&builtin.len()), "{}", builtin.len());
        assert_covers_every_region(&builtin, "built-in");

        // The runtime catalog is the full mesh-extracted set (hundreds of colliders).
        let runtime = build_mega_island_obstacles();
        assert!(
            (60..=20_000).contains(&runtime.len()),
            "{} runtime colliders",
            runtime.len()
        );
        assert_covers_every_region(&runtime, "runtime");
    }

    #[test]
    fn embedded_json_catalog_drives_every_track_at_runtime() {
        let catalog = embedded_obstacle_catalog();
        assert!(
            std::ptr::eq(catalog, embedded_obstacle_catalog()),
            "parsed once"
        );
        assert_eq!(
            catalog,
            &parse_obstacle_catalog_json(EMBEDDED_OBSTACLE_CATALOG_JSON).expect("valid JSON")
        );
        let data = GameData::load_embedded();
        for track in &data.tracks {
            let runtime = build_obstacles_for_track(&track.id);
            if catalog_covers_track(&track.id) {
                assert_eq!(
                    runtime,
                    catalog.world_obstacles_for(&track.id),
                    "{}",
                    track.id
                );
            } else {
                assert_eq!(
                    runtime,
                    builtin_obstacles_for_track(&track.id),
                    "{}",
                    track.id
                );
            }
            assert!(!runtime.is_empty(), "{}", track.id);
        }
        assert!(catalog_covers_track(MEGA_ISLAND_TRACK_ID));
        assert!(catalog_covers_track(MEGA_ISLAND_FREE_RUN_TRACK_ID));
        assert!(!catalog_covers_track("no_such_track"));
        assert!(build_obstacles_for_track("no_such_track").is_empty());
    }

    #[test]
    fn ground_colliders_are_planted_in_the_terrain() {
        for spec in MEGA_ISLAND_SPECS {
            let o = spec.build();
            let (x, z) = match spec.shape {
                SpecShape::GroundCylinder { x, z, .. } | SpecShape::GroundBox { x, z, .. } => {
                    (x, z)
                }
                SpecShape::GroundWall { a, b, .. } => (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])),
                SpecShape::Cylinder { .. } => continue,
            };
            let ground = mega_terrain_height(x, z);
            let (y_min, y_max) = o.shape.y_range();
            assert!(y_min < ground && y_max > ground + 5.0, "{}", o.id);
            assert!(x.hypot(z) < 800.0, "{} is off the island", o.id);
        }
    }

    #[test]
    fn sky_citadel_and_cavern_colliders_use_their_height_bands() {
        // The runtime colliders come from the embedded mesh-extracted catalog.
        let obstacles = build_obstacles_for_track(MEGA_ISLAND_TRACK_ID);
        assert!(catalog_covers_track(MEGA_ISLAND_TRACK_ID));
        let band = |prefix: &str| -> Vec<(f32, f32, &str)> {
            let hits: Vec<_> = obstacles
                .iter()
                .filter(|o| o.id.starts_with(prefix))
                .map(|o| {
                    let (y_min, y_max) = o.shape.y_range();
                    (y_min, y_max, o.id.as_str())
                })
                .collect();
            assert!(!hits.is_empty(), "no {prefix} colliders");
            hits
        };
        // Sky Citadel deck (165 m) and islets (148..158 m) float high above the island.
        for (y_min, y_max, id) in band("sky_citadel_") {
            assert!(
                y_min > 140.0 && y_max > 150.0 && y_max < 220.0,
                "{id} {y_min}..{y_max}"
            );
        }
        // The Cavern corridor sits at grade (cavern.glb y = 2.12 .. 38.84 m) and
        // every collider intersects rider height (y = 6 .. 14 m).
        let cavern = band("cavern_");
        assert_eq!(cavern.len(), 37);
        for (y_min, y_max, id) in cavern {
            assert!(y_min >= 2.0 && y_max <= 40.0, "{id} {y_min}..{y_max}");
            assert!(y_min < 14.0 && y_max > 6.0, "{id} misses rider height");
        }

        // The hand-authored fallback uses the same bands.
        let fallback = builtin_mega_island_obstacles();
        for o in fallback.iter().filter(|o| o.id.starts_with("sky_")) {
            let (y_min, y_max) = o.shape.y_range();
            assert!(
                y_min >= 165.0 && y_max <= 210.0,
                "{} {y_min}..{y_max}",
                o.id
            );
        }
        for o in fallback.iter().filter(|o| o.id.starts_with("cavern_")) {
            let (y_min, y_max) = o.shape.y_range();
            assert!(y_min < 14.0 && y_max > 6.0, "{} {y_min}..{y_max}", o.id);
        }
    }

    #[test]
    fn distance_and_clearance_helpers_match_simple_geometry() {
        let wall = |id: &str, shape| WorldObstacle {
            id: id.into(),
            shape,
            bounciness: 0.3,
            wall_slide_grip: 0.4,
        };
        let obstacles = vec![
            wall(
                "cyl",
                ObstacleShape::Cylinder {
                    center_xz: Vec2::ZERO,
                    radius: 2.0,
                    y_min: 0.0,
                    y_max: 10.0,
                },
            ),
            wall(
                "box",
                ObstacleShape::BoxAabb {
                    min: Vec3::new(20.0, 0.0, -1.0),
                    max: Vec3::new(22.0, 4.0, 1.0),
                },
            ),
            wall(
                "wall",
                ObstacleShape::WallSegment {
                    a_xz: Vec2::new(-10.0, 30.0),
                    b_xz: Vec2::new(10.0, 30.0),
                    half_thickness: 1.0,
                    y_min: 0.0,
                    y_max: 5.0,
                },
            ),
        ];
        let d = |i: usize, p: Vec3| obstacle_distance(&obstacles[i].shape, p);
        assert!((d(0, Vec3::new(5.0, 5.0, 0.0)) - 3.0).abs() < 1e-5);
        assert!((d(0, Vec3::new(0.0, 14.0, 0.0)) - 4.0).abs() < 1e-5);
        assert_eq!(d(0, Vec3::new(1.0, 1.0, 0.0)), 0.0);
        assert!((d(1, Vec3::new(25.0, 2.0, 0.0)) - 3.0).abs() < 1e-5);
        assert!((d(2, Vec3::new(0.0, 2.0, 34.0)) - 3.0).abs() < 1e-5);
        assert!((d(2, Vec3::new(14.0, 9.0, 30.0)) - 5.0).abs() < 1e-5);
        assert!(point_clears_obstacles(
            Vec3::new(0.0, 2.0, 15.0),
            6.0,
            &obstacles
        ));
        assert!(!point_clears_obstacles(
            Vec3::new(0.0, 2.0, 26.0),
            6.0,
            &obstacles
        ));
        assert!(point_clears_obstacles(Vec3::splat(1.0e4), 100.0, &[]));
    }

    #[test]
    fn builtin_catalog_round_trips_through_json() {
        let catalog = ObstacleCatalogFile::builtin();
        assert_eq!(catalog.tracks.len(), 5);
        let json = catalog.to_json_pretty().expect("serialize");
        let parsed = parse_obstacle_catalog_json(&json).expect("parse");
        assert_eq!(parsed, catalog);
        for id in std::iter::once(MEGA_ISLAND_TRACK_ID).chain(AIR_RIDE_TRACK_IDS) {
            assert_eq!(
                parsed.world_obstacles_for(id),
                builtin_obstacles_for_track(id)
            );
        }
        assert_eq!(
            parsed.world_obstacles_for("frost_drift"),
            builtin_air_ride_track_obstacles("glacier_drift")
        );
        assert!(parsed.world_obstacles_for("no_such_track").is_empty());
    }

    #[test]
    fn handwritten_json_parses_with_defaults_and_aliases() {
        let json = r#"{
            "tracks": [{
                "track_id": "starlight_pier",
                "obstacles": [
                    {"id": "bollard", "kind": "cylinder", "center_xz": [1, 2], "radius": 0.8, "y_min": 0, "y_max": 1.2},
                    {"id": "crate", "kind": "box", "min": [0, 0, 0], "max": [2, 2, 2], "bounciness": 0.9, "wall_slide_grip": 0.1},
                    {"id": "seawall", "kind": "wall", "a_xz": [0, 0], "b_xz": [30, 0], "half_thickness": 1.5, "y_min": -2, "y_max": 4}
                ]
            }, {"track_id": "sky_meadow"}]
        }"#;
        let catalog = parse_obstacle_catalog_json(json).expect("parse");
        assert_eq!(catalog.version, 1);
        let set = catalog.track("nebula_rails").expect("alias lookup");
        assert_eq!(set.obstacles.len(), 3);
        assert_eq!(set.obstacles[2].id(), "seawall");
        assert!(catalog.track("sky_meadow").unwrap().obstacles.is_empty());
        let built = catalog.world_obstacles_for("starlight_pier");
        assert_eq!(built[0].bounciness, DEFAULT_BOUNCINESS);
        assert_eq!(built[0].wall_slide_grip, DEFAULT_WALL_SLIDE_GRIP);
        assert_eq!(built[1].bounciness, 0.9);
        assert!(matches!(
            built[2].shape,
            ObstacleShape::WallSegment { half_thickness, .. } if half_thickness == 1.5
        ));
        for o in &built {
            assert_eq!(
                ObstacleEntry::from_world_obstacle(o).to_world_obstacle(),
                *o
            );
        }
        assert!(
            parse_obstacle_catalog_json(
                r#"{"tracks": [{"track_id": "x", "obstacles": [{"id": "s", "kind": "sphere"}]}]}"#
            )
            .is_err()
        );
        assert!(parse_obstacle_catalog_json("not json").is_err());
    }

    #[cfg(not(target_arch = "wasm32"))]
    #[test]
    fn asset_catalog_file_parses_when_present() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("assets/data/mega_obstacles.json");
        let Ok(json) = std::fs::read_to_string(&path) else {
            return;
        };
        let catalog = parse_obstacle_catalog_json(&json).expect("valid mega_obstacles.json");
        assert!(!catalog.tracks.is_empty());
        for set in &catalog.tracks {
            for entry in &set.obstacles {
                assert!(!entry.id().is_empty());
            }
        }
    }
}
