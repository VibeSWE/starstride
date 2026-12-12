//! Solid world-obstacle collision with arcade wall-scrape / bumper-bounce response.
//!
//! Pure Rust, WASM-safe (no OS APIs). Obstacles are vertical prisms (cylinders,
//! axis-aligned boxes, thick wall segments) with explicit `[y_min, y_max]`
//! bounds, so racers can fly over rooftops or under overpasses. Lookups go
//! through a uniform XZ spatial hash grid and allocate nothing per frame.
//!
//! [`resolve_wall_collisions_swept`] is the anti-tunneling entry point used by
//! the player and rivals: it sub-steps the frame's motion from the previous
//! position so even a 115 m/s boost on a 20 fps browser frame (5.75 m/frame)
//! cannot skip over a thin wall, and it lands racers on rooftops instead of
//! popping them sideways out of a building they glide down onto.

use std::collections::HashMap;

use bevy::prelude::*;

use crate::physics::HoverKinematics;
use crate::world_interact::destructibles::DestructibleWall;
use crate::world_interact::garages::InteractiveGarage;

/// Default uniform cell size (meters) of the collision spatial hash. 32 m keeps
/// the per-cell buckets short for 400–800+ mesh-extracted colliders while a
/// racer query (a few metres wide) still touches at most four cells.
pub const DEFAULT_COLLISION_CELL_SIZE: f32 = 32.0;
/// Maximum solver passes per call (resolves corner wedges cleanly).
pub const MAX_SOLVER_ITERATIONS: usize = 3;
/// Depenetration passes per sub-step of the swept solver (2-wall corners).
pub const MAX_SWEPT_SOLVER_ITERATIONS: usize = 4;
/// Largest horizontal sub-step of the swept solver, as a fraction of the racer radius.
/// Any obstacle is at least `2 * radius` wide once inflated, so a sub-step this short
/// can never carry the racer's center across one.
pub const SWEEP_STEP_RADIUS_FRACTION: f32 = 0.55;
/// Cap on swept sub-steps per call; longer moves are first clipped by a ray sweep.
pub const MAX_SWEEP_SUBSTEPS: usize = 12;
/// A racer whose sub-step starts at or above `top - ROOF_APPROACH_BAND` is arriving
/// from above: it lands on the top face instead of being pushed out sideways.
pub const ROOF_APPROACH_BAND: f32 = 1.1;
/// Height above a top face a landing racer is placed at.
pub const ROOF_LANDING_SKIN: f32 = 0.05;
/// Racers arriving from below still hit the side wall up to this far above its top.
pub const SIDE_WALL_TOP_SLACK: f32 = 0.35;
/// A top face counts as walkable support while it is at most this far above the racer.
pub const SUPPORT_STEP_TOLERANCE: f32 = 0.1;

/// Garage door slab (matches `models/interact/garage_door.glb`: 14 x 8 x 0.8 m).
pub const GARAGE_DOOR_HALF_WIDTH: f32 = 7.0;
pub const GARAGE_DOOR_HEIGHT: f32 = 8.0;
pub const GARAGE_DOOR_HALF_THICKNESS: f32 = 0.4;
/// Default door offset from the garage origin along +Z (see
/// `InteractiveGarage::door_position` for the authored doorway).
pub const GARAGE_DOOR_FORWARD_OFFSET: f32 = 10.0;
/// How far a fully open door has rolled up (m).
pub const GARAGE_DOOR_LIFT: f32 = 7.2;
/// Hard minimum distance a chase camera keeps from a collider surface when the
/// pivot itself already hugs it (racer pinned against a hill / wall).
pub const CAMERA_MIN_SURFACE_CLEARANCE: f32 = 1.0;
/// Minimum impact speed (m/s) for a hit to count as a head-on slam.
pub const HEAD_ON_MIN_SPEED: f32 = 12.0;
/// Glance ratio below which a fast hit is head-on. `0.5` is exactly 45° from the wall
/// tangent (and from the normal): steeper hits slam, shallower hits scrape.
pub const HEAD_ON_GLANCE_THRESHOLD: f32 = 0.50;
/// Fraction of `kin.charge` kept after a head-on slam (a slam breaks an active charge).
pub const HEAD_ON_CHARGE_RETAIN: f32 = 0.25;
/// Continuous wall-scrape drag (1/s) at `wall_slide_grip == 1.0`; applied as `exp(-k * dt)`.
pub const SCRAPE_DRAG_PER_SEC: f32 = 0.25;

/// Contacts gathered per solver pass (fixed size: no heap allocation).
const MAX_CONTACTS_PER_PASS: usize = 8;
/// Approach speed (m/s) below which a contact is treated as resting slide.
const IMPACT_APPROACH_EPS: f32 = 1.0;
/// Extra separation added after a push-out so the next frame starts clear.
const SKIN: f32 = 1.0e-3;
/// How fast `yaw` is nudged toward the wall tangent while scraping (1/s).
/// Only applied while the nose still points into the wall.
const YAW_ALIGN_RATE: f32 = 14.0;
/// Approach/speed ratio (sin of incidence from the tangent) at which a scrape takes its
/// full impact speed loss. Shallower contacts (e.g. riding a curved wall, where each frame
/// only produces a sliver of approach) lose proportionally less, so the loss is dt-scaled.
const SCRAPE_FULL_IMPACT_RATIO: f32 = 0.5;
/// Query spans above this many cells fall back to a linear scan.
const MAX_QUERY_CELLS: i64 = 1024;
/// Cell coordinates are clamped to this range to avoid integer overflow.
const MAX_CELL_COORD: f32 = 1.0e6;
/// Static candidates cached per swept call (fixed size: no heap allocation).
const SWEEP_CANDIDATE_CAP: usize = 64;
/// Extra slack around the swept query rectangle so small push-outs stay covered.
const SWEEP_QUERY_PAD: f32 = 2.0;

/// Collision volume of a world obstacle.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ObstacleShape {
    /// Vertical capped cylinder (pillars, trees, towers).
    Cylinder {
        center_xz: Vec2,
        radius: f32,
        y_min: f32,
        y_max: f32,
    },
    /// Axis-aligned box (buildings, crates).
    BoxAabb { min: Vec3, max: Vec3 },
    /// Thick vertical wall between two XZ points (canyon walls, barriers).
    WallSegment {
        a_xz: Vec2,
        b_xz: Vec2,
        half_thickness: f32,
        y_min: f32,
        y_max: f32,
    },
}

/// A solid obstacle in the world.
#[derive(Debug, Clone, PartialEq)]
pub struct WorldObstacle {
    pub id: String,
    pub shape: ObstacleShape,
    /// Head-on restitution in `[0, 1]`.
    pub bounciness: f32,
    /// Scrape friction in `[0, 1]` (higher = grippier, slower slide).
    pub wall_slide_grip: f32,
}

/// A solid volume without an id: dynamic barriers (unbroken destructible walls,
/// closed garage doors) rebuilt every frame without allocating strings.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SolidVolume {
    pub shape: ObstacleShape,
    pub bounciness: f32,
    pub wall_slide_grip: f32,
}

impl SolidVolume {
    /// Sanitized volume (finite geometry, coefficients clamped to `[0, 1]`).
    pub fn new(shape: ObstacleShape, bounciness: f32, wall_slide_grip: f32) -> Self {
        Self {
            shape: sanitize_shape(shape),
            bounciness: finite_or(bounciness, 0.5).clamp(0.0, 1.0),
            wall_slide_grip: finite_or(wall_slide_grip, 0.3).clamp(0.0, 1.0),
        }
    }

    /// Axis-aligned box volume.
    pub fn from_aabb(min: Vec3, max: Vec3, bounciness: f32, wall_slide_grip: f32) -> Self {
        Self::new(
            ObstacleShape::BoxAabb { min, max },
            bounciness,
            wall_slide_grip,
        )
    }

    fn of(obstacle: &WorldObstacle) -> Self {
        Self {
            shape: obstacle.shape,
            bounciness: obstacle.bounciness,
            wall_slide_grip: obstacle.wall_slide_grip,
        }
    }
}

/// Dynamic solid barriers for the current frame (written by the player system,
/// read by rivals). Reused every frame, so it stops allocating after warm-up.
#[derive(Resource, Debug, Clone, Default)]
pub struct DynamicSolidVolumes {
    pub volumes: Vec<SolidVolume>,
}

/// Solid volume of an unbroken destructible wall (`None` once shattered).
///
/// Covers the wall's logical box and the bottom-anchored wall model drawn at
/// `wall.position`, so the rider can neither clip the visible mesh nor the
/// gameplay box.
pub fn destructible_wall_solid(wall: &DestructibleWall) -> Option<SolidVolume> {
    if wall.broken || !wall.position.is_finite() || !wall.half_extents.is_finite() {
        return None;
    }
    let h = wall.half_extents.abs();
    let min = wall.position - h;
    let max = Vec3::new(
        wall.position.x + h.x,
        wall.position.y + 2.0 * h.y,
        wall.position.z + h.z,
    );
    Some(SolidVolume::from_aabb(min, max, 0.3, 0.5))
}

/// Solid slab of a garage door at its current roll-up height, centered on the
/// authored doorway (`garage.door_position`) and oriented by
/// `garage.door_yaw_rad` (`0` spans X, `FRAC_PI_2` spans Z). A closed (or still
/// opening) door blocks the doorway; once it has rolled up, riders pass
/// underneath it exactly where the door model no longer hangs.
pub fn garage_door_solid(garage: &InteractiveGarage) -> Option<SolidVolume> {
    if !garage.door_position.is_finite() {
        return None;
    }
    let lift = finite_or(garage.door.open_fraction, 0.0).clamp(0.0, 1.0) * GARAGE_DOOR_LIFT;
    let half_width = 0.5 * finite_or(garage.door_width, 2.0 * GARAGE_DOOR_HALF_WIDTH).max(0.5);
    let span = garage.door_span_axis();
    let half = Vec2::new(span.x, span.z) * half_width;
    let center = Vec2::new(garage.door_position.x, garage.door_position.z);
    let y_min = garage.door_position.y + lift;
    Some(SolidVolume::new(
        ObstacleShape::WallSegment {
            a_xz: center - half,
            b_xz: center + half,
            half_thickness: GARAGE_DOOR_HALF_THICKNESS,
            y_min,
            y_max: y_min + GARAGE_DOOR_HEIGHT,
        },
        0.45,
        0.3,
    ))
}

/// Point on the move `prev -> end` best suited to test contact against the box
/// `[min, max]` inflated by `margin`: the middle of the stretch the move spends
/// inside it, or `end` if the move never comes within `margin`.
///
/// Lets per-frame trigger checks (e.g. destructible wall strikes) see a racer
/// that crossed the box between two frames.
pub fn closest_sweep_point_to_box(
    prev: Vec3,
    end: Vec3,
    min: Vec3,
    max: Vec3,
    margin: f32,
) -> Vec3 {
    if !prev.is_finite() || !end.is_finite() {
        return end;
    }
    let shape = sanitize_shape(ObstacleShape::BoxAabb { min, max });
    let seg = end - prev;
    if seg.length_squared() < 1.0e-12 {
        return end;
    }
    match shape.ray_interval(prev, seg, finite_or(margin, 0.0).max(0.0)) {
        Some((t0, t1)) if t1 >= 0.0 && t0 <= 1.0 => {
            let t = 0.5 * (t0.max(0.0) + t1.min(1.0));
            prev + seg * t
        }
        _ => end,
    }
}

/// Feedback describing the most significant wall contact of a solver call.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WallHitEvent {
    /// Outward horizontal wall normal.
    pub normal: Vec3,
    pub contact_point: Vec3,
    /// Planar speed at impact (m/s).
    pub impact_speed: f32,
    /// `1.0` = pure tangent graze, `0.0` = dead-center 90° hit.
    pub glance_ratio: f32,
    pub is_head_on: bool,
    /// Spark / scrape strength in `[0, 1]`.
    pub scrape_intensity: f32,
    /// Camera shake trauma in `[0, 1]`.
    pub shake_trauma: f32,
}

/// Result of a swept collision call (same payload as a single-point hit).
pub type WallCollisionResult = WallHitEvent;

/// Spatially hashed collection of solid world obstacles.
#[derive(Resource, Debug, Clone, Default)]
pub struct WorldCollisionMap {
    cell_size: f32,
    obstacles: Vec<WorldObstacle>,
    /// Inclusive cell range `(min, max)` each obstacle was inserted into.
    cell_ranges: Vec<(IVec2, IVec2)>,
    cells: HashMap<(i32, i32), Vec<u32>>,
}

#[inline]
fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

#[inline]
fn finite_vec2(v: Vec2) -> Vec2 {
    Vec2::new(finite_or(v.x, 0.0), finite_or(v.y, 0.0))
}

#[inline]
fn finite_vec3(v: Vec3) -> Vec3 {
    Vec3::new(
        finite_or(v.x, 0.0),
        finite_or(v.y, 0.0),
        finite_or(v.z, 0.0),
    )
}

#[inline]
fn xz(v: Vec3) -> Vec2 {
    Vec2::new(v.x, v.z)
}

#[inline]
fn ordered(a: f32, b: f32) -> (f32, f32) {
    if a <= b { (a, b) } else { (b, a) }
}

/// Wrap an angle to `(-PI, PI]`.
#[inline]
fn wrap_angle(a: f32) -> f32 {
    let tau = std::f32::consts::TAU;
    let mut r = a.rem_euclid(tau);
    if r > std::f32::consts::PI {
        r -= tau;
    }
    r
}

/// Yaw whose forward vector (`(-sin, 0, -cos)`, see [`HoverKinematics`]) points along `dir_xz`.
#[inline]
fn yaw_for_direction(dir_xz: Vec2) -> f32 {
    (-dir_xz.x).atan2(-dir_xz.y)
}

/// Replace non-finite values and fix inverted bounds.
fn sanitize_shape(shape: ObstacleShape) -> ObstacleShape {
    match shape {
        ObstacleShape::Cylinder {
            center_xz,
            radius,
            y_min,
            y_max,
        } => {
            let (y_min, y_max) = ordered(finite_or(y_min, 0.0), finite_or(y_max, 0.0));
            ObstacleShape::Cylinder {
                center_xz: finite_vec2(center_xz),
                radius: finite_or(radius, 0.0).abs(),
                y_min,
                y_max,
            }
        }
        ObstacleShape::BoxAabb { min, max } => {
            let (a, b) = (finite_vec3(min), finite_vec3(max));
            ObstacleShape::BoxAabb {
                min: a.min(b),
                max: a.max(b),
            }
        }
        ObstacleShape::WallSegment {
            a_xz,
            b_xz,
            half_thickness,
            y_min,
            y_max,
        } => {
            let (y_min, y_max) = ordered(finite_or(y_min, 0.0), finite_or(y_max, 0.0));
            ObstacleShape::WallSegment {
                a_xz: finite_vec2(a_xz),
                b_xz: finite_vec2(b_xz),
                half_thickness: finite_or(half_thickness, 0.0).abs(),
                y_min,
                y_max,
            }
        }
    }
}

impl ObstacleShape {
    /// Horizontal (XZ) bounding rectangle `(min, max)`.
    pub fn xz_bounds(&self) -> (Vec2, Vec2) {
        match *self {
            ObstacleShape::Cylinder {
                center_xz, radius, ..
            } => (
                center_xz - Vec2::splat(radius),
                center_xz + Vec2::splat(radius),
            ),
            ObstacleShape::BoxAabb { min, max } => (xz(min), xz(max)),
            ObstacleShape::WallSegment {
                a_xz,
                b_xz,
                half_thickness,
                ..
            } => (
                a_xz.min(b_xz) - Vec2::splat(half_thickness),
                a_xz.max(b_xz) + Vec2::splat(half_thickness),
            ),
        }
    }

    /// Vertical extent `(y_min, y_max)`.
    pub fn y_range(&self) -> (f32, f32) {
        match *self {
            ObstacleShape::Cylinder { y_min, y_max, .. }
            | ObstacleShape::WallSegment { y_min, y_max, .. } => (y_min, y_max),
            ObstacleShape::BoxAabb { min, max } => (min.y, max.y),
        }
    }

    /// Horizontal push-out `(outward_normal, depth)` for a racer sphere of
    /// radius `r` centered at `pos`, or `None` if not overlapping.
    ///
    /// The racer collides while `y_min - r <= pos.y <= y_max`; above the roof
    /// it rides clear (landing on rooftops is terrain's job, not this solver's).
    /// `fallback` is a unit direction used when the center sits exactly on
    /// the obstacle's axis (typically the reverse of travel).
    pub fn penetration(&self, pos: Vec3, r: f32, fallback: Vec2) -> Option<(Vec2, f32)> {
        let (y_min, y_max) = self.y_range();
        if pos.y < y_min - r || pos.y > y_max {
            return None;
        }
        self.penetration_xz(xz(pos), r, fallback)
    }

    /// `true` when the XZ point `p` lies on this obstacle's footprint (top face).
    pub fn footprint_contains(&self, p: Vec2) -> bool {
        match *self {
            ObstacleShape::Cylinder {
                center_xz, radius, ..
            } => p.distance_squared(center_xz) <= radius * radius,
            ObstacleShape::BoxAabb { min, max } => {
                p.x >= min.x && p.x <= max.x && p.y >= min.z && p.y <= max.z
            }
            ObstacleShape::WallSegment {
                a_xz,
                b_xz,
                half_thickness,
                ..
            } => {
                let ab = b_xz - a_xz;
                let len2 = ab.length_squared();
                let t = if len2 > 1.0e-8 {
                    ((p - a_xz).dot(ab) / len2).clamp(0.0, 1.0)
                } else {
                    0.0
                };
                p.distance(a_xz + ab * t) <= half_thickness
            }
        }
    }

    /// Horizontal-only push-out (no vertical gating).
    fn penetration_xz(&self, p: Vec2, r: f32, fallback: Vec2) -> Option<(Vec2, f32)> {
        match *self {
            ObstacleShape::Cylinder {
                center_xz, radius, ..
            } => round_push(p - center_xz, radius + r, fallback),
            ObstacleShape::BoxAabb { min, max } => {
                let (lo, hi) = (xz(min), xz(max));
                let inside = p.x >= lo.x && p.x <= hi.x && p.y >= lo.y && p.y <= hi.y;
                if inside {
                    // Push out through the nearest face.
                    let faces = [
                        (p.x - lo.x, Vec2::NEG_X),
                        (hi.x - p.x, Vec2::X),
                        (p.y - lo.y, Vec2::NEG_Y),
                        (hi.y - p.y, Vec2::Y),
                    ];
                    let mut best = faces[0];
                    for f in faces.iter().skip(1) {
                        let better = f.0 < best.0 - 1.0e-6
                            || ((f.0 - best.0).abs() <= 1.0e-6
                                && f.1.dot(fallback) > best.1.dot(fallback));
                        if better {
                            best = *f;
                        }
                    }
                    Some((best.1, best.0 + r))
                } else {
                    let closest = p.clamp(lo, hi);
                    round_push(p - closest, r, fallback)
                }
            }
            ObstacleShape::WallSegment {
                a_xz,
                b_xz,
                half_thickness,
                ..
            } => {
                let ab = b_xz - a_xz;
                let len2 = ab.length_squared();
                let t = if len2 > 1.0e-8 {
                    ((p - a_xz).dot(ab) / len2).clamp(0.0, 1.0)
                } else {
                    0.0
                };
                let d = p - (a_xz + ab * t);
                let reach = half_thickness + r;
                let dist = d.length();
                if dist >= reach {
                    return None;
                }
                if dist > 1.0e-5 {
                    return Some((d / dist, reach - dist));
                }
                let n = if len2 > 1.0e-8 {
                    let perp = ab.perp().normalize();
                    if perp.dot(fallback) >= 0.0 {
                        perp
                    } else {
                        -perp
                    }
                } else {
                    fallback
                };
                Some((n, reach))
            }
        }
    }

    /// Entry/exit parameters of the segment `origin + seg * t` against this
    /// shape inflated by `margin` (3D, including vertical caps).
    fn ray_interval(&self, origin: Vec3, seg: Vec3, margin: f32) -> Option<(f32, f32)> {
        self.ray_interval_ext(origin, seg, margin, margin)
    }

    /// [`Self::ray_interval`] with a separate inflation of the top cap.
    fn ray_interval_ext(
        &self,
        origin: Vec3,
        seg: Vec3,
        margin: f32,
        top_margin: f32,
    ) -> Option<(f32, f32)> {
        let mut t0 = f32::NEG_INFINITY;
        let mut t1 = f32::INFINITY;
        let (y_min, y_max) = self.y_range();
        if !slab(
            origin.y,
            seg.y,
            y_min - margin,
            y_max + top_margin,
            &mut t0,
            &mut t1,
        ) {
            return None;
        }
        match *self {
            ObstacleShape::Cylinder {
                center_xz, radius, ..
            } => {
                let o = xz(origin) - center_xz;
                let d = xz(seg);
                let rr = radius + margin;
                let a = d.length_squared();
                let c = o.length_squared() - rr * rr;
                if a < 1.0e-12 {
                    if c > 0.0 {
                        return None;
                    }
                } else {
                    let b = o.dot(d);
                    let disc = b * b - a * c;
                    if disc < 0.0 {
                        return None;
                    }
                    let sq = disc.sqrt();
                    t0 = t0.max((-b - sq) / a);
                    t1 = t1.min((-b + sq) / a);
                }
            }
            ObstacleShape::BoxAabb { min, max } => {
                if !slab(
                    origin.x,
                    seg.x,
                    min.x - margin,
                    max.x + margin,
                    &mut t0,
                    &mut t1,
                ) || !slab(
                    origin.z,
                    seg.z,
                    min.z - margin,
                    max.z + margin,
                    &mut t0,
                    &mut t1,
                ) {
                    return None;
                }
            }
            ObstacleShape::WallSegment {
                a_xz,
                b_xz,
                half_thickness,
                ..
            } => {
                // Oriented box in the wall's local frame.
                let ab = b_xz - a_xz;
                let len = ab.length();
                let u = if len > 1.0e-6 { ab / len } else { Vec2::X };
                let v = u.perp();
                let mid = (a_xz + b_xz) * 0.5;
                let o = xz(origin) - mid;
                let d = xz(seg);
                let hu = len * 0.5 + half_thickness + margin;
                let hv = half_thickness + margin;
                if !slab(o.dot(u), d.dot(u), -hu, hu, &mut t0, &mut t1)
                    || !slab(o.dot(v), d.dot(v), -hv, hv, &mut t0, &mut t1)
                {
                    return None;
                }
            }
        }
        (t0 <= t1).then_some((t0, t1))
    }
}

/// Push-out for a rounded contact (`d` = offset from the nearest surface/axis point).
#[inline]
fn round_push(d: Vec2, reach: f32, fallback: Vec2) -> Option<(Vec2, f32)> {
    let dist = d.length();
    if dist >= reach {
        return None;
    }
    if dist > 1.0e-5 {
        Some((d / dist, reach - dist))
    } else {
        Some((fallback, reach))
    }
}

/// 1D slab clip of `o + d * t` against `[lo, hi]`.
#[inline]
fn slab(o: f32, d: f32, lo: f32, hi: f32, t0: &mut f32, t1: &mut f32) -> bool {
    if d.abs() < 1.0e-9 {
        return o >= lo && o <= hi;
    }
    let inv = 1.0 / d;
    let (a, b) = ordered((lo - o) * inv, (hi - o) * inv);
    *t0 = t0.max(a);
    *t1 = t1.min(b);
    *t0 <= *t1
}

impl WorldCollisionMap {
    /// Empty map. Non-finite or non-positive sizes fall back to
    /// [`DEFAULT_COLLISION_CELL_SIZE`].
    pub fn new(cell_size: f32) -> Self {
        Self {
            cell_size: Self::sanitize_cell_size(cell_size),
            ..Default::default()
        }
    }

    /// Build a map with the default 48 m cells.
    pub fn from_obstacles(obstacles: Vec<WorldObstacle>) -> Self {
        let mut map = Self::new(DEFAULT_COLLISION_CELL_SIZE);
        map.obstacles.reserve(obstacles.len());
        map.cell_ranges.reserve(obstacles.len());
        for o in obstacles {
            map.add_obstacle(o);
        }
        map
    }

    fn sanitize_cell_size(cell_size: f32) -> f32 {
        if cell_size.is_finite() && cell_size > 0.0 {
            cell_size
        } else {
            DEFAULT_COLLISION_CELL_SIZE
        }
    }

    /// Effective cell size (handles a `Default`-constructed map).
    pub fn cell_size(&self) -> f32 {
        Self::sanitize_cell_size(self.cell_size)
    }

    #[inline]
    fn cell_coord(&self, v: Vec2) -> IVec2 {
        let cs = self.cell_size();
        let f = |x: f32| (x / cs).floor().clamp(-MAX_CELL_COORD, MAX_CELL_COORD) as i32;
        IVec2::new(f(v.x), f(v.y))
    }

    /// Insert an obstacle into every grid cell its XZ bounding box overlaps.
    pub fn add_obstacle(&mut self, mut obstacle: WorldObstacle) {
        obstacle.shape = sanitize_shape(obstacle.shape);
        obstacle.bounciness = finite_or(obstacle.bounciness, 0.5).clamp(0.0, 1.0);
        obstacle.wall_slide_grip = finite_or(obstacle.wall_slide_grip, 0.3).clamp(0.0, 1.0);
        let (lo, hi) = obstacle.shape.xz_bounds();
        let (cmin, cmax) = (self.cell_coord(lo), self.cell_coord(hi));
        let idx = self.obstacles.len() as u32;
        for cz in cmin.y..=cmax.y {
            for cx in cmin.x..=cmax.x {
                self.cells.entry((cx, cz)).or_default().push(idx);
            }
        }
        self.cell_ranges.push((cmin, cmax));
        self.obstacles.push(obstacle);
    }

    pub fn len(&self) -> usize {
        self.obstacles.len()
    }

    pub fn is_empty(&self) -> bool {
        self.obstacles.is_empty()
    }

    pub fn obstacles(&self) -> &[WorldObstacle] {
        &self.obstacles
    }

    /// Call `f` exactly once for every obstacle whose indexed cells overlap
    /// the XZ rectangle `[min, max]`. Allocation-free: an obstacle spanning
    /// several cells is reported only from the first cell of the overlap.
    pub fn for_each_candidate_xz(&self, min: Vec2, max: Vec2, mut f: impl FnMut(usize)) {
        if self.obstacles.is_empty() || !min.is_finite() || !max.is_finite() {
            return;
        }
        let (qmin, qmax) = (self.cell_coord(min.min(max)), self.cell_coord(min.max(max)));
        let span = (qmax.x as i64 - qmin.x as i64 + 1) * (qmax.y as i64 - qmin.y as i64 + 1);
        if span > MAX_QUERY_CELLS {
            for (i, &(omin, omax)) in self.cell_ranges.iter().enumerate() {
                if omin.x <= qmax.x && omax.x >= qmin.x && omin.y <= qmax.y && omax.y >= qmin.y {
                    f(i);
                }
            }
            return;
        }
        for cz in qmin.y..=qmax.y {
            for cx in qmin.x..=qmax.x {
                let Some(bucket) = self.cells.get(&(cx, cz)) else {
                    continue;
                };
                for &idx in bucket {
                    let (omin, _) = self.cell_ranges[idx as usize];
                    if cx == omin.x.max(qmin.x) && cz == omin.y.max(qmin.y) {
                        f(idx as usize);
                    }
                }
            }
        }
    }

    /// Highest obstacle top face directly under `pos` (footprint contains its XZ)
    /// that is at most `tolerance` above it: the rooftop a racer stands on.
    /// Feed it into the hover ground height so rooftops behave like ground.
    pub fn support_height(&self, pos: Vec3, tolerance: f32) -> Option<f32> {
        if !pos.is_finite() {
            return None;
        }
        let p = xz(pos);
        let limit = pos.y + finite_or(tolerance, 0.0).max(0.0);
        let mut best: Option<f32> = None;
        self.for_each_candidate_xz(p, p, |i| {
            let shape = &self.obstacles[i].shape;
            let (_, top) = shape.y_range();
            if top <= limit && shape.footprint_contains(p) {
                best = Some(best.map_or(top, |b| b.max(top)));
            }
        });
        best
    }

    /// Pull a chase-camera eye in from `desired_eye` toward `target` so the
    /// segment between them stays at least `margin` away from every obstacle.
    /// Obstacles containing `target` itself are ignored.
    pub fn raycast_camera_clearance(&self, target: Vec3, desired_eye: Vec3, margin: f32) -> Vec3 {
        self.camera_clearance_with(target, desired_eye, margin, &[])
    }

    /// Include live garage doors and destructibles in the same occlusion query.
    pub fn camera_clearance_with(
        &self,
        target: Vec3,
        desired_eye: Vec3,
        margin: f32,
        extra: &[SolidVolume],
    ) -> Vec3 {
        if !target.is_finite() {
            return if desired_eye.is_finite() {
                desired_eye
            } else {
                Vec3::ZERO
            };
        }
        if !desired_eye.is_finite() {
            return target;
        }
        let margin = finite_or(margin, 0.0).max(0.0);
        let seg = desired_eye - target;
        if seg.length_squared() < 1.0e-10 {
            return desired_eye;
        }
        let (a, b) = (xz(target), xz(desired_eye));
        let pad = Vec2::splat(margin);
        let mut t_hit = 1.0_f32;
        let mut check = |shape: &ObstacleShape| {
            // A low curb under an ascending boom should not zoom the camera
            // into the rider just because the pivot is close to its top.
            let top = shape.y_range().1;
            if target.y > top + 0.25 && desired_eye.y > top + margin {
                return;
            }
            let Some((t0, t1)) = shape.ray_interval(target, seg, margin) else {
                return;
            };
            if t1 < 0.0 || t0 > t_hit {
                return;
            }
            let t = if t0 > 0.0 {
                t0
            } else {
                // Target is within `margin` of (or inside) the obstacle. If the
                // ray dives into it, keep the eye a hard minimum off the surface
                // (or at the pivot when even that is too close) instead of
                // parking it on the face; ignore it if the target is inside or
                // the ray leads away from it.
                match shape.ray_interval(target, seg, 0.0) {
                    Some((r0, _)) if r0 > 0.0 => {
                        let hard = margin.min(CAMERA_MIN_SURFACE_CLEARANCE);
                        match shape.ray_interval(target, seg, hard) {
                            Some((h0, _)) if h0 > 0.0 => h0.min(r0),
                            _ => 0.0,
                        }
                    }
                    _ => return,
                }
            };
            t_hit = t_hit.min(t);
        };
        self.for_each_candidate_xz(a.min(b) - pad, a.max(b) + pad, |i| {
            check(&self.obstacles[i].shape)
        });
        for volume in extra {
            check(&volume.shape);
        }
        target + seg * t_hit.clamp(0.0, 1.0)
    }
}

/// How a racer touches an obstacle in the swept solver.
#[derive(Debug, Clone, Copy, PartialEq)]
enum SweptContact {
    /// Horizontal push-out `(outward_normal, depth)`.
    Push(Vec2, f32),
    /// Land on the top face: place the racer at this height.
    Roof(f32),
}

/// Contact test of the swept solver for a racer at `pos` that started the
/// frame at height `from_y`.
///
/// - Arriving from above (`from_y >= top - ROOF_APPROACH_BAND`): a center over
///   the footprint lands on the roof; a center off the footprint but below the
///   roof is pushed out sideways (slides off the edge); above the roof is clear.
/// - Arriving from below: side walls reject the racer up to
///   [`SIDE_WALL_TOP_SLACK`] above the top, so a hop can't clip a roof corner.
fn swept_contact(
    shape: &ObstacleShape,
    pos: Vec3,
    r: f32,
    fallback: Vec2,
    from_y: f32,
) -> Option<SweptContact> {
    let (y_min, y_max) = shape.y_range();
    if pos.y < y_min - r {
        return None;
    }
    let p = xz(pos);
    if from_y >= y_max - ROOF_APPROACH_BAND {
        if pos.y > y_max {
            return None;
        }
        if shape.footprint_contains(p) {
            return Some(SweptContact::Roof(y_max + ROOF_LANDING_SKIN));
        }
    } else if pos.y > y_max + SIDE_WALL_TOP_SLACK {
        return None;
    }
    shape
        .penetration_xz(p, r, fallback)
        .map(|(n, d)| SweptContact::Push(n, d))
}

/// Fixed-size cache of nearby static obstacles plus the dynamic extras.
/// Candidate ids `< map.len()` are static; the rest index `extra`.
struct CandidateSet<'a> {
    map: &'a WorldCollisionMap,
    extra: &'a [SolidVolume],
    ids: [u32; SWEEP_CANDIDATE_CAP],
    len: usize,
    overflow: bool,
    rect: (Vec2, Vec2),
    valid: bool,
}

impl<'a> CandidateSet<'a> {
    fn new(map: &'a WorldCollisionMap, extra: &'a [SolidVolume]) -> Self {
        Self {
            map,
            extra,
            ids: [0; SWEEP_CANDIDATE_CAP],
            len: 0,
            overflow: false,
            rect: (Vec2::ZERO, Vec2::ZERO),
            valid: false,
        }
    }

    /// Cache every static obstacle overlapping `[min, max]`.
    fn gather(&mut self, min: Vec2, max: Vec2) {
        let (ids, len, overflow) = (&mut self.ids, &mut self.len, &mut self.overflow);
        *len = 0;
        *overflow = false;
        self.map.for_each_candidate_xz(min, max, |i| {
            if *len < SWEEP_CANDIDATE_CAP {
                ids[*len] = i as u32;
                *len += 1;
            } else {
                *overflow = true;
            }
        });
        self.rect = (min, max);
        self.valid = true;
    }

    /// Make sure the cache covers the square `p ± reach`.
    fn ensure_covers(&mut self, p: Vec2, reach: f32) {
        let (lo, hi) = (p - Vec2::splat(reach), p + Vec2::splat(reach));
        let covered = self.valid
            && lo.x >= self.rect.0.x
            && lo.y >= self.rect.0.y
            && hi.x <= self.rect.1.x
            && hi.y <= self.rect.1.y;
        if !covered {
            let pad = Vec2::splat(SWEEP_QUERY_PAD);
            self.gather(lo - pad, hi + pad);
        }
    }

    /// Visit every cached candidate (static ones overlapping `[min, max]` on overflow).
    fn for_each(&self, min: Vec2, max: Vec2, mut f: impl FnMut(usize)) {
        if self.overflow {
            self.map.for_each_candidate_xz(min, max, &mut f);
        } else {
            for &id in &self.ids[..self.len] {
                f(id as usize);
            }
        }
        let base = self.map.obstacles.len();
        for j in 0..self.extra.len() {
            f(base + j);
        }
    }

    fn volume(&self, idx: usize) -> SolidVolume {
        let base = self.map.obstacles.len();
        if idx < base {
            SolidVolume::of(&self.map.obstacles[idx])
        } else {
            let v = self.extra[idx - base];
            SolidVolume::new(v.shape, v.bounciness, v.wall_slide_grip)
        }
    }
}

/// Mutable solver state shared by the single-point and swept resolvers.
struct ContactSolver {
    pos: Vec3,
    vel: Vec2,
    event: Option<WallHitEvent>,
    best_approach: f32,
    scrape_normal: Option<Vec2>,
    touched: bool,
    landed: bool,
}

impl ContactSolver {
    fn new(pos: Vec3, vel: Vec2) -> Self {
        Self {
            pos,
            vel,
            event: None,
            best_approach: f32::NEG_INFINITY,
            scrape_normal: None,
            touched: false,
            landed: false,
        }
    }

    /// Up to `passes` Gauss-Seidel depenetration passes at the current position.
    /// `from_y` selects the swept contact model (rooftops + side slack); `None`
    /// keeps the classic single-point behaviour.
    #[allow(clippy::too_many_arguments)]
    fn run_passes(
        &mut self,
        kin: &mut HoverKinematics,
        set: &mut CandidateSet<'_>,
        r: f32,
        weight: f32,
        dt: f32,
        passes: usize,
        from_y: Option<f32>,
    ) {
        for _ in 0..passes {
            let fallback = if self.vel.length_squared() > 1.0e-6 {
                -self.vel.normalize()
            } else {
                Vec2::X
            };
            let p = xz(self.pos);
            if from_y.is_some() {
                set.ensure_covers(p, r);
            } else {
                set.gather(p - Vec2::splat(r), p + Vec2::splat(r));
            }
            let contact = |shape: &ObstacleShape, pos: Vec3| match from_y {
                Some(fy) => swept_contact(shape, pos, r, fallback, fy),
                None => shape
                    .penetration(pos, r, fallback)
                    .map(|(n, d)| SweptContact::Push(n, d)),
            };

            let mut contacts = [0usize; MAX_CONTACTS_PER_PASS];
            let mut count = 0;
            let pos = self.pos;
            set.for_each(p - Vec2::splat(r), p + Vec2::splat(r), |i| {
                if count < MAX_CONTACTS_PER_PASS && contact(&set.volume(i).shape, pos).is_some() {
                    contacts[count] = i;
                    count += 1;
                }
            });
            if count == 0 {
                break;
            }

            for &i in &contacts[..count] {
                let vol = set.volume(i);
                // Re-evaluate against the already-corrected position (Gauss-Seidel).
                match contact(&vol.shape, self.pos) {
                    None => {}
                    Some(SweptContact::Roof(y)) => {
                        self.pos.y = y;
                        self.landed = true;
                        self.touched = true;
                    }
                    Some(SweptContact::Push(n, depth)) => {
                        self.pos.x += n.x * (depth + SKIN);
                        self.pos.z += n.y * (depth + SKIN);
                        self.touched = true;
                        self.respond(kin, n, &vol, r, weight, dt);
                    }
                }
            }
        }
    }

    /// Arcade velocity response to a push along outward normal `n`.
    fn respond(
        &mut self,
        kin: &mut HoverKinematics,
        n: Vec2,
        obstacle: &SolidVolume,
        r: f32,
        weight: f32,
        dt: f32,
    ) {
        let vel = self.vel;
        let speed = vel.length();
        let vn = vel.dot(n);
        let approach = -vn;
        let tangent = vel - n * vn;
        let glance = if speed > 1.0e-4 {
            ((approach / speed).clamp(-1.0, 1.0).acos() / std::f32::consts::FRAC_PI_2)
                .clamp(0.0, 1.0)
        } else {
            1.0
        };
        let is_head_on = speed >= HEAD_ON_MIN_SPEED && glance < HEAD_ON_GLANCE_THRESHOLD;
        let mut shake = 0.0;

        if approach > IMPACT_APPROACH_EPS {
            if glance >= HEAD_ON_GLANCE_THRESHOLD {
                // Glancing scrape: redirect along the wall, keep most speed.
                let g = ((glance - HEAD_ON_GLANCE_THRESHOLD) / (1.0 - HEAD_ON_GLANCE_THRESHOLD))
                    .clamp(0.0, 1.0);
                let retain = scrape_retain(g, approach, speed, obstacle.wall_slide_grip, dt);
                self.vel = tangent.normalize_or_zero() * speed * retain;
                kin.forward_speed *= retain;
                self.scrape_normal = Some(n);
            } else if is_head_on {
                // Head-on slam: damped bounce; heavy machines shrug it off.
                let e = (obstacle.bounciness * 0.9 / weight.sqrt()).clamp(0.08, 0.95);
                let retain = (0.2 + 0.18 * weight).clamp(0.2, 0.75);
                self.vel = tangent * 0.5 + n * approach * e;
                kin.forward_speed *= retain;
                // A slam interrupts an active charge.
                kin.charge = finite_or(kin.charge, 0.0).clamp(0.0, 1.0) * HEAD_ON_CHARGE_RETAIN;
                let s = ((speed - HEAD_ON_MIN_SPEED) / 38.0).clamp(0.0, 1.0);
                let light = (1.15 - 0.15 * weight).clamp(0.7, 1.1);
                shake = ((0.25 + 0.40 * s) * light).clamp(0.25, 0.65);
            } else {
                // Slow steep bump: cancel the normal component with a tiny bounce.
                self.vel = tangent + n * approach * obstacle.bounciness * 0.3;
                kin.forward_speed *= 0.85;
                shake = (0.1 * speed / HEAD_ON_MIN_SPEED).clamp(0.0, 0.1);
            }
        } else {
            // Resting slide along the wall: strip inward motion, light friction.
            // Same smooth loss model as a scrape, so slow/high-fps contacts match.
            if approach > 0.0 {
                self.vel = tangent.normalize_or_zero() * speed;
            }
            let friction = scrape_retain(1.0, approach, speed, obstacle.wall_slide_grip, dt);
            self.vel *= friction;
            kin.forward_speed *= friction;
            if speed > 1.0 {
                self.scrape_normal = Some(n);
            }
        }

        let scrape = if is_head_on {
            (speed / 30.0).clamp(0.0, 1.0) * 0.25
        } else {
            (speed / 30.0).clamp(0.0, 1.0) * (0.45 + 0.55 * (1.0 - glance))
        };
        if !is_head_on && shake == 0.0 {
            shake = 0.08 * scrape;
        }
        if approach > self.best_approach {
            self.best_approach = approach;
            let pos = self.pos;
            self.event = Some(WallHitEvent {
                normal: Vec3::new(n.x, 0.0, n.y),
                contact_point: Vec3::new(pos.x - n.x * r, pos.y, pos.z - n.y * r),
                impact_speed: speed,
                glance_ratio: glance,
                is_head_on,
                scrape_intensity: scrape.clamp(0.0, 1.0),
                shake_trauma: shake.clamp(0.0, 1.0),
            });
        }
    }

    /// Nudge the nose toward the wall tangent while scraping, but only while the nose still
    /// points into the wall: steering away (peeling off a curved wall) is never pulled back.
    fn align_yaw(&self, kin: &mut HoverKinematics, dt: f32) {
        let nose = xz(kin.forward_xz());
        let vel = self.vel;
        if let Some(n) = self.scrape_normal
            && vel.length_squared() > 1.0
            && dt > 0.0
            && nose.dot(n) < 0.0
        {
            let along = vel - n * vel.dot(n);
            let dir = if kin.forward_speed < 0.0 {
                -along
            } else {
                along
            };
            if dir.length_squared() > 1.0e-6 {
                let target = yaw_for_direction(dir);
                let alpha = 1.0 - (-YAW_ALIGN_RATE * dt).exp();
                kin.yaw = wrap_angle(kin.yaw + wrap_angle(target - kin.yaw) * alpha);
            }
        }
    }
}

/// Sanitized solver parameters `(radius, weight, dt)`.
fn solver_params(racer_radius: f32, machine_weight: f32, dt: f32) -> (f32, f32, f32) {
    (
        finite_or(racer_radius, 1.0).clamp(0.05, 50.0),
        finite_or(machine_weight, 1.0).clamp(0.3, 4.0),
        finite_or(dt, 0.0).clamp(0.0, 0.1),
    )
}

/// Resolve racer-vs-world collisions with an arcade Air Ride style response.
///
/// Pushes `kin.position` out of every overlapped obstacle (up to
/// [`MAX_SOLVER_ITERATIONS`] passes for corner wedges), then reshapes
/// `velocity_xz` (planar world velocity, `(x, z)`), `kin.forward_speed` and
/// `kin.yaw`:
/// - glancing scrape: slide along the wall tangent keeping 91–97% speed and
///   steer the nose toward the tangent;
/// - head-on slam: damped outward bounce, momentum loss and shake that both
///   shrink with `machine_weight`.
///
/// This only checks the final position; moving racers should use
/// [`resolve_wall_collisions_swept`], which cannot tunnel.
///
/// Returns the most significant contact, or `None` if nothing was touched.
pub fn resolve_wall_collisions(
    kin: &mut HoverKinematics,
    velocity_xz: &mut Vec2,
    map: &WorldCollisionMap,
    racer_radius: f32,
    machine_weight: f32,
    dt: f32,
) -> Option<WallHitEvent> {
    *velocity_xz = finite_vec2(*velocity_xz);
    kin.forward_speed = finite_or(kin.forward_speed, 0.0);
    kin.yaw = wrap_angle(finite_or(kin.yaw, 0.0));
    if !kin.position.is_finite() || map.is_empty() {
        return None;
    }
    let (r, weight, dt) = solver_params(racer_radius, machine_weight, dt);

    let mut set = CandidateSet::new(map, &[]);
    let mut solver = ContactSolver::new(kin.position, *velocity_xz);
    solver.run_passes(kin, &mut set, r, weight, dt, MAX_SOLVER_ITERATIONS, None);
    solver.align_yaw(kin, dt);

    if solver.event.is_some() {
        kin.position = solver.pos;
        *velocity_xz = finite_vec2(solver.vel);
        kin.forward_speed = finite_or(kin.forward_speed, 0.0);
    }
    solver.event
}

/// Anti-tunneling collision for a racer that moved from `prev_pos` to
/// `kin.position` this frame, against the static map only.
///
/// See [`resolve_wall_collisions_swept_with`].
pub fn resolve_wall_collisions_swept(
    kin: &mut HoverKinematics,
    velocity_xz: &mut Vec2,
    prev_pos: Vec3,
    map: &WorldCollisionMap,
    radius: f32,
    weight: f32,
    dt: f32,
) -> Option<WallCollisionResult> {
    resolve_wall_collisions_swept_with(kin, velocity_xz, prev_pos, map, &[], radius, weight, dt)
}

/// Anti-tunneling collision for a racer that moved from `prev_pos` to
/// `kin.position` this frame, against the static map plus `extra` dynamic
/// solids (unbroken destructible walls, closed garage doors).
///
/// - The motion is replayed in `ceil(dist / (0.55 r))` sub-steps (1..=12),
///   with height interpolated proportionally, and every sub-step runs up to
///   [`MAX_SWEPT_SOLVER_ITERATIONS`] depenetration passes, so the racer's
///   center never skips across a solid and 2-wall corners resolve cleanly.
///   Moves so long that a capped sub-step would exceed the racer radius are
///   first clipped at the earliest ray-swept contact, so tunneling stays
///   impossible at any speed.
/// - Descending onto a top face (`prev_pos.y` within [`ROOF_APPROACH_BAND`]
///   of the top or above it) lands the racer at `top + 0.05` with
///   `vertical_velocity >= 0` instead of popping it out sideways; arriving from
///   below, side walls stay solid up to [`SIDE_WALL_TOP_SLACK`] above the top.
/// - Velocity response is the same arcade scrape/slam as
///   [`resolve_wall_collisions`], applied with `dt / steps` per sub-step so it
///   never compounds.
///
/// Allocation-free. Returns the strongest wall impact, or `None` (a pure
/// rooftop landing is not a wall hit, but still moves the racer).
#[allow(clippy::too_many_arguments)]
pub fn resolve_wall_collisions_swept_with(
    kin: &mut HoverKinematics,
    velocity_xz: &mut Vec2,
    prev_pos: Vec3,
    map: &WorldCollisionMap,
    extra: &[SolidVolume],
    radius: f32,
    weight: f32,
    dt: f32,
) -> Option<WallCollisionResult> {
    *velocity_xz = finite_vec2(*velocity_xz);
    kin.forward_speed = finite_or(kin.forward_speed, 0.0);
    kin.yaw = wrap_angle(finite_or(kin.yaw, 0.0));
    if !kin.position.is_finite() || (map.is_empty() && extra.is_empty()) {
        return None;
    }
    let (r, weight, dt) = solver_params(radius, weight, dt);
    let start = if prev_pos.is_finite() {
        prev_pos
    } else {
        kin.position
    };
    let end = kin.position;
    let max_step = r * SWEEP_STEP_RADIUS_FRACTION;
    let dist = xz(end - start).length();
    let steps = if dist > max_step {
        (dist / max_step)
            .ceil()
            .clamp(1.0, MAX_SWEEP_SUBSTEPS as f32) as usize
    } else {
        1
    };

    let mut set = CandidateSet::new(map, extra);
    let (a, b) = (xz(start), xz(end));
    let reach = Vec2::splat(r + SWEEP_QUERY_PAD);
    set.gather(a.min(b) - reach, a.max(b) + reach);

    let mut solver = ContactSolver::new(start, *velocity_xz);
    let mut target = end;
    // Sub-steps up to one racer radius long can't carry the center past the
    // midline of any solid, so only longer ones need the ray-swept clip.
    if dist > r * MAX_SWEEP_SUBSTEPS as f32
        && let Some(t) = earliest_sweep_hit(&set, start, end - start, r)
    {
        // Stop just inside the contact so the sub-steps register the impact.
        let t = (t + 0.5 * max_step / dist).min(1.0);
        target = start + (end - start) * t;
        solver.touched = true;
    }

    let step_delta = (target - start) / steps as f32;
    let sub_dt = dt / steps as f32;
    // Top-face vs side-wall is decided by where the racer started the frame.
    let from_y = start.y;
    for _ in 0..steps {
        solver.pos += step_delta;
        solver.run_passes(
            kin,
            &mut set,
            r,
            weight,
            sub_dt,
            MAX_SWEPT_SOLVER_ITERATIONS,
            Some(from_y),
        );
    }
    solver.align_yaw(kin, dt);

    if solver.touched && solver.pos.is_finite() {
        kin.position = solver.pos;
    }
    if solver.landed {
        kin.vertical_velocity = finite_or(kin.vertical_velocity, 0.0).max(0.0);
    }
    if solver.event.is_some() {
        *velocity_xz = finite_vec2(solver.vel);
        kin.forward_speed = finite_or(kin.forward_speed, 0.0);
    }
    solver.event
}

/// Earliest parameter `t` in `(0, 1]` at which the segment `origin + seg * t`
/// touches a candidate inflated by `r` (obstacles already overlapped at
/// `t = 0` are skipped; the sub-step solver handles those).
fn earliest_sweep_hit(set: &CandidateSet<'_>, origin: Vec3, seg: Vec3, r: f32) -> Option<f32> {
    let mut best: Option<f32> = None;
    let (rmin, rmax) = set.rect;
    set.for_each(rmin, rmax, |i| {
        let shape = set.volume(i).shape;
        if let Some((t0, t1)) = shape.ray_interval_ext(origin, seg, r, SIDE_WALL_TOP_SLACK)
            && t0 > 0.0
            && t0 <= 1.0
            && t1 >= t0
        {
            best = Some(best.map_or(t0, |b| b.min(t0)));
        }
    });
    best
}

/// Push a racer at `kin.position` (arrived from `prev_pos`) out of every solid
/// without touching its speed: for teleport-like nudges such as bump separation.
pub fn depenetrate_swept(
    position: &mut Vec3,
    prev_pos: Vec3,
    map: &WorldCollisionMap,
    extra: &[SolidVolume],
    radius: f32,
) {
    let mut kin = HoverKinematics::at_spawn(*position, 0.0);
    let mut vel = Vec2::ZERO;
    resolve_wall_collisions_swept_with(&mut kin, &mut vel, prev_pos, map, extra, radius, 1.0, 0.0);
    if kin.position.is_finite() {
        *position = kin.position;
    }
}

/// Speed kept by a wall scrape this tick. `g` in `[0, 1]` is how shallow the contact is
/// (1 = parallel). The impact loss (3–9%) is weighted by how hard we cut into the wall
/// (`approach / speed`), which on a curved wall is itself proportional to `dt`; a continuous
/// `exp(-k * dt)` drag covers the rest. Result: no per-frame compounding, frame-rate independent.
fn scrape_retain(g: f32, approach: f32, speed: f32, grip: f32, dt: f32) -> f32 {
    let impact_retain = (0.91 + 0.06 * g.clamp(0.0, 1.0) - 0.02 * grip).clamp(0.91, 0.97);
    let impact = if speed > 1.0e-4 {
        (approach.max(0.0) / (speed * SCRAPE_FULL_IMPACT_RATIO)).clamp(0.0, 1.0)
    } else {
        0.0
    };
    let drag = (-SCRAPE_DRAG_PER_SEC * grip * dt).exp();
    ((1.0 - (1.0 - impact_retain) * impact) * drag).clamp(0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn obs(id: &str, shape: ObstacleShape) -> WorldObstacle {
        WorldObstacle {
            id: id.to_string(),
            shape,
            bounciness: 0.6,
            wall_slide_grip: 0.3,
        }
    }

    fn kin_at(pos: Vec3, yaw: f32, speed: f32) -> HoverKinematics {
        let mut k = HoverKinematics::at_spawn(pos, yaw);
        k.forward_speed = speed;
        k
    }

    /// Long wall along the Z axis at x = 0, solid face pointing +X.
    fn x_wall() -> WorldObstacle {
        obs(
            "wall_x",
            ObstacleShape::WallSegment {
                a_xz: Vec2::new(0.0, -100.0),
                b_xz: Vec2::new(0.0, 100.0),
                half_thickness: 0.5,
                y_min: 0.0,
                y_max: 20.0,
            },
        )
    }

    fn building() -> WorldObstacle {
        obs(
            "building",
            ObstacleShape::BoxAabb {
                min: Vec3::new(-10.0, 0.0, -10.0),
                max: Vec3::new(10.0, 30.0, 10.0),
            },
        )
    }

    fn overlapping(map: &WorldCollisionMap, pos: Vec3, r: f32) -> bool {
        map.obstacles()
            .iter()
            .any(|o| o.shape.penetration(pos, r, Vec2::X).is_some())
    }

    #[test]
    fn cylinder_push_out() {
        let map = WorldCollisionMap::from_obstacles(vec![obs(
            "pillar",
            ObstacleShape::Cylinder {
                center_xz: Vec2::ZERO,
                radius: 3.0,
                y_min: 0.0,
                y_max: 10.0,
            },
        )]);
        let mut k = kin_at(Vec3::new(3.5, 1.0, 0.0), 0.0, 0.0);
        let mut v = Vec2::new(-5.0, 0.0);
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(Vec2::new(k.position.x, k.position.z).length() >= 4.0 - 1e-3);
        assert!((hit.normal - Vec3::X).length() < 1e-3);
        assert!(v.x >= -1e-3);
    }

    #[test]
    fn aabb_push_out_from_outside_and_inside() {
        let map = WorldCollisionMap::from_obstacles(vec![building()]);
        let mut k = kin_at(Vec3::new(10.5, 2.0, 0.0), 0.0, 0.0);
        let mut v = Vec2::new(-3.0, 0.0);
        resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(k.position.x >= 11.0 - 1e-3);

        // Deep inside near the -Z face: exits through -Z.
        let mut k = kin_at(Vec3::new(0.0, 2.0, -9.0), 0.0, 0.0);
        let mut v = Vec2::ZERO;
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(k.position.z <= -11.0 + 1e-3);
        assert!((hit.normal - Vec3::NEG_Z).length() < 1e-3);
        assert!(!overlapping(&map, k.position, 1.0));
    }

    #[test]
    fn wall_segment_push_out_both_sides() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let mut k = kin_at(Vec3::new(1.0, 1.0, 5.0), 0.0, 0.0);
        let mut v = Vec2::new(-2.0, 0.0);
        resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(k.position.x >= 1.5 - 1e-3);

        let mut k = kin_at(Vec3::new(-1.0, 1.0, 5.0), 0.0, 0.0);
        let mut v = Vec2::new(2.0, 0.0);
        resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(k.position.x <= -1.5 + 1e-3);
    }

    #[test]
    fn wall_segment_endpoint_is_rounded() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let mut k = kin_at(Vec3::new(0.0, 1.0, 101.0), 0.0, 0.0);
        let mut v = Vec2::new(0.0, -1.5);
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!((hit.normal - Vec3::Z).length() < 1e-3);
        assert!(k.position.z >= 101.5 - 1e-3);
    }

    #[test]
    fn flying_above_roof_clears_and_under_overpass_clears() {
        let map = WorldCollisionMap::from_obstacles(vec![
            building(),
            obs(
                "overpass",
                ObstacleShape::BoxAabb {
                    min: Vec3::new(50.0, 12.0, -5.0),
                    max: Vec3::new(70.0, 15.0, 5.0),
                },
            ),
        ]);
        let mut k = kin_at(Vec3::new(0.0, 31.0, 0.0), 0.0, 30.0);
        let mut v = Vec2::new(0.0, -30.0);
        assert!(resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).is_none());
        assert_eq!(k.position, Vec3::new(0.0, 31.0, 0.0));
        assert_eq!(v, Vec2::new(0.0, -30.0));

        let mut k = kin_at(Vec3::new(60.0, 2.0, 0.0), 0.0, 30.0);
        let mut v = Vec2::new(30.0, 0.0);
        assert!(resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).is_none());

        // At wall height it does collide.
        let mut k = kin_at(Vec3::new(0.0, 29.0, 0.0), 0.0, 30.0);
        assert!(resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).is_some());
    }

    #[test]
    fn glancing_scrape_retains_speed_and_aligns_tangent() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        // Moving mostly along -Z, angled 20° into the wall (-X).
        let ang = 20f32.to_radians();
        let dir = Vec2::new(-ang.sin(), -ang.cos());
        let speed = 30.0;
        let mut v = dir * speed;
        let yaw = yaw_for_direction(dir);
        let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), yaw, speed);
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(!hit.is_head_on);
        assert!(hit.glance_ratio >= 0.45, "glance {}", hit.glance_ratio);
        assert!(hit.scrape_intensity > 0.3);
        assert!(v.length() > speed * 0.88 && v.length() <= speed * 0.97 + 1e-3);
        assert!(k.forward_speed > speed * 0.88);
        // Velocity is parallel to the wall (along -Z).
        assert!(v.x.abs() < 1e-3 && v.y < 0.0);
        // Yaw moved toward the tangent heading (yaw 0 = -Z).
        assert!(wrap_angle(k.yaw).abs() < wrap_angle(yaw).abs());
        // Repeated scraping converges the nose onto the tangent.
        for _ in 0..30 {
            k.position.x = 1.2;
            resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT);
        }
        assert!(wrap_angle(k.yaw).abs() < 0.02);
    }

    #[test]
    fn head_on_slam_bounces_outward_with_shake() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let mut v = Vec2::new(-40.0, 0.0);
        let mut k = kin_at(
            Vec3::new(1.2, 1.0, 0.0),
            yaw_for_direction(Vec2::NEG_X),
            40.0,
        );
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(hit.is_head_on);
        assert!(hit.glance_ratio < 0.05);
        assert!((hit.impact_speed - 40.0).abs() < 1e-3);
        assert!(v.x > 0.0, "bounced outward: {v:?}");
        assert!(v.x < 40.0);
        assert!(k.forward_speed < 40.0);
        assert!((0.25..=0.65).contains(&hit.shake_trauma));
    }

    #[test]
    fn head_on_scales_with_machine_weight() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let slam = |weight: f32| {
            let mut v = Vec2::new(-35.0, 0.0);
            let mut k = kin_at(
                Vec3::new(1.2, 1.0, 0.0),
                yaw_for_direction(Vec2::NEG_X),
                35.0,
            );
            let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, weight, DT).unwrap();
            (k.forward_speed, v.x, hit.shake_trauma)
        };
        let (light_fwd, light_bounce, light_shake) = slam(0.6); // Zephyr Wing
        let (heavy_fwd, heavy_bounce, heavy_shake) = slam(3.0); // Anvil Cruiser
        assert!(heavy_fwd > light_fwd);
        assert!(heavy_bounce < light_bounce);
        assert!(heavy_shake < light_shake);
        assert!(heavy_shake >= 0.25 && light_shake <= 0.65);
    }

    #[test]
    fn slow_bump_is_not_head_on() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let mut v = Vec2::new(-6.0, 0.0);
        let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), 0.0, 6.0);
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap();
        assert!(!hit.is_head_on);
        assert!(hit.shake_trauma < 0.25);
        assert!(v.x >= 0.0);
    }

    #[test]
    fn corner_wedge_escapes_both_walls() {
        let map = WorldCollisionMap::from_obstacles(vec![
            x_wall(),
            obs(
                "wall_z",
                ObstacleShape::WallSegment {
                    a_xz: Vec2::new(-100.0, 0.0),
                    b_xz: Vec2::new(100.0, 0.0),
                    half_thickness: 0.5,
                    y_min: 0.0,
                    y_max: 20.0,
                },
            ),
        ]);
        let mut v = Vec2::new(-25.0, -25.0);
        let mut k = kin_at(Vec3::new(0.8, 1.0, 0.8), 0.0, 35.0);
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT);
        assert!(hit.is_some());
        assert!(!overlapping(&map, k.position, 1.0), "pos {:?}", k.position);
        assert!(k.position.x >= 1.5 - 1e-3 && k.position.z >= 1.5 - 1e-3);
        assert!(
            v.x >= -1e-3 && v.y >= -1e-3,
            "no velocity into walls: {v:?}"
        );
        // Repeated frames stay stable (no jitter / tunneling).
        let before = k.position;
        for _ in 0..10 {
            resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT);
        }
        assert!((k.position - before).length() < 1e-2);
    }

    #[test]
    fn no_contact_returns_none_and_leaves_state() {
        let map = WorldCollisionMap::from_obstacles(vec![building()]);
        let mut v = Vec2::new(5.0, 5.0);
        let mut k = kin_at(Vec3::new(50.0, 1.0, 50.0), 0.3, 10.0);
        assert!(resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).is_none());
        assert_eq!(k.position, Vec3::new(50.0, 1.0, 50.0));
        assert_eq!(k.forward_speed, 10.0);
        assert_eq!(v, Vec2::new(5.0, 5.0));
    }

    #[test]
    fn camera_clearance_pulls_out_of_building() {
        let map = WorldCollisionMap::from_obstacles(vec![building()]);
        let target = Vec3::new(20.0, 3.0, 0.0);
        let eye = Vec3::new(0.0, 5.0, 0.0); // Inside the building.
        let cam = map.raycast_camera_clearance(target, eye, 0.5);
        assert!(cam.x >= 10.5 - 1e-3 && cam.x < 20.0, "cam {cam:?}");
        assert!(!overlapping(&map, cam, 0.4));

        // Clear path: unchanged.
        let free = Vec3::new(20.0, 5.0, 15.0);
        assert_eq!(map.raycast_camera_clearance(target, free, 0.5), free);
        // Eye above the roof: unchanged.
        let high = Vec3::new(15.0, 40.0, 0.0);
        assert_eq!(
            map.raycast_camera_clearance(Vec3::new(15.0, 35.0, 0.0), high, 0.5),
            high
        );
    }

    #[test]
    fn camera_clearance_never_parks_on_a_hugged_surface() {
        // Racer pinned against a hill-skirt cylinder; the chase eye sits behind
        // it inside the hill.
        let hill = ObstacleShape::Cylinder {
            center_xz: Vec2::new(0.0, 20.0),
            radius: 15.0,
            y_min: -5.0,
            y_max: 40.0,
        };
        let map = WorldCollisionMap::from_obstacles(vec![obs("hill", hill)]);
        let pivot = Vec3::new(0.0, 2.0, 3.8); // 1.2 m off the hill face (z = 5).
        let eye = Vec3::new(0.0, 6.0, 15.0);
        let cam = map.raycast_camera_clearance(pivot, eye, 1.4);
        assert!(
            !overlapping(&map, cam, CAMERA_MIN_SURFACE_CLEARANCE - 1.0e-3),
            "cam {cam:?}"
        );
        assert!(cam.z < pivot.z + 0.5, "cam {cam:?}");

        // Even closer pivot: the eye stays on the pivot rather than the surface.
        let pivot = Vec3::new(0.0, 2.0, 4.4);
        let cam = map.raycast_camera_clearance(pivot, eye, 1.4);
        assert_eq!(cam, pivot);
    }

    #[test]
    fn camera_clearance_cylinder_and_wall() {
        let map = WorldCollisionMap::from_obstacles(vec![
            x_wall(),
            obs(
                "tree",
                ObstacleShape::Cylinder {
                    center_xz: Vec2::new(10.0, 50.0),
                    radius: 2.0,
                    y_min: 0.0,
                    y_max: 15.0,
                },
            ),
        ]);
        let cam =
            map.raycast_camera_clearance(Vec3::new(5.0, 2.0, 0.0), Vec3::new(-5.0, 2.0, 0.0), 0.3);
        assert!((cam.x - 0.8).abs() < 1e-3, "cam {cam:?}");
        let cam = map.raycast_camera_clearance(
            Vec3::new(10.0, 2.0, 40.0),
            Vec3::new(10.0, 2.0, 60.0),
            0.5,
        );
        assert!((cam.z - 47.5).abs() < 1e-3, "cam {cam:?}");
    }

    #[test]
    fn spatial_grid_matches_brute_force() {
        let mut seed: u32 = 0x1234_5678;
        let mut rnd = move || {
            seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (seed >> 8) as f32 / (1u32 << 24) as f32
        };
        let mut list = Vec::new();
        for i in 0..240 {
            let c = Vec2::new(rnd() * 800.0 - 400.0, rnd() * 800.0 - 400.0);
            let shape = match i % 3 {
                0 => ObstacleShape::Cylinder {
                    center_xz: c,
                    radius: 1.0 + rnd() * 20.0,
                    y_min: 0.0,
                    y_max: 50.0,
                },
                1 => {
                    let h = Vec3::new(2.0 + rnd() * 60.0, 25.0, 2.0 + rnd() * 60.0);
                    let c3 = Vec3::new(c.x, 25.0, c.y);
                    ObstacleShape::BoxAabb {
                        min: c3 - h,
                        max: c3 + h,
                    }
                }
                _ => ObstacleShape::WallSegment {
                    a_xz: c,
                    b_xz: c + Vec2::new(rnd() * 200.0 - 100.0, rnd() * 200.0 - 100.0),
                    half_thickness: 0.5 + rnd() * 2.0,
                    y_min: 0.0,
                    y_max: 50.0,
                },
            };
            list.push(obs(&format!("o{i}"), shape));
        }
        let map = WorldCollisionMap::from_obstacles(list);
        assert_eq!(map.len(), 240);
        let mut seen = vec![0u32; map.len()];
        for _ in 0..500 {
            let p = Vec3::new(rnd() * 900.0 - 450.0, 5.0, rnd() * 900.0 - 450.0);
            let r = 0.5 + rnd() * 4.0;
            seen.iter_mut().for_each(|s| *s = 0);
            let mut grid_hits = Vec::new();
            let pxz = xz(p);
            map.for_each_candidate_xz(pxz - Vec2::splat(r), pxz + Vec2::splat(r), |i| {
                seen[i] += 1;
                if map.obstacles()[i]
                    .shape
                    .penetration(p, r, Vec2::X)
                    .is_some()
                {
                    grid_hits.push(i);
                }
            });
            assert!(seen.iter().all(|&s| s <= 1), "duplicate candidate");
            let brute: Vec<usize> = (0..map.len())
                .filter(|&i| {
                    map.obstacles()[i]
                        .shape
                        .penetration(p, r, Vec2::X)
                        .is_some()
                })
                .collect();
            grid_hits.sort_unstable();
            assert_eq!(grid_hits, brute);
        }
    }

    #[test]
    fn grid_handles_huge_query_and_default_map() {
        let mut map = WorldCollisionMap::default();
        assert!(map.is_empty());
        assert_eq!(map.cell_size(), DEFAULT_COLLISION_CELL_SIZE);
        map.add_obstacle(building());
        let mut n = 0;
        map.for_each_candidate_xz(Vec2::splat(-1.0e5), Vec2::splat(1.0e5), |_| n += 1);
        assert_eq!(n, 1);
        assert_eq!(
            WorldCollisionMap::new(f32::NAN).cell_size(),
            DEFAULT_COLLISION_CELL_SIZE
        );
        assert_eq!(WorldCollisionMap::new(16.0).cell_size(), 16.0);
    }

    #[test]
    fn nan_inputs_are_sanitized() {
        let mut map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        map.add_obstacle(WorldObstacle {
            id: "bad".into(),
            shape: ObstacleShape::Cylinder {
                center_xz: Vec2::new(f32::NAN, 5.0),
                radius: f32::INFINITY,
                y_min: f32::NAN,
                y_max: 10.0,
            },
            bounciness: f32::NAN,
            wall_slide_grip: f32::INFINITY,
        });
        assert!(map.obstacles()[1].bounciness.is_finite());

        // NaN position: no panic, no event, velocity sanitized.
        let mut k = kin_at(Vec3::new(f32::NAN, 0.0, 0.0), f32::NAN, f32::NAN);
        let mut v = Vec2::new(f32::NAN, f32::INFINITY);
        assert!(resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).is_none());
        assert!(v.is_finite() && k.forward_speed.is_finite() && k.yaw.is_finite());

        // Finite position with garbage parameters still resolves finitely.
        let mut k = kin_at(Vec3::new(0.5, 1.0, -50.0), 0.0, 20.0);
        let mut v = Vec2::new(-20.0, f32::NAN);
        let hit = resolve_wall_collisions(&mut k, &mut v, &map, f32::NAN, f32::INFINITY, f32::NAN);
        let hit = hit.unwrap();
        assert!(k.position.is_finite() && v.is_finite() && k.forward_speed.is_finite());
        assert!(hit.normal.is_finite() && hit.shake_trauma.is_finite());

        // Camera with NaN inputs.
        let t = Vec3::new(5.0, 1.0, 0.0);
        assert_eq!(map.raycast_camera_clearance(t, Vec3::NAN, 0.5), t);
        let c = map.raycast_camera_clearance(t, Vec3::new(-5.0, 1.0, 0.0), f32::NAN);
        assert!(c.is_finite());
    }

    #[test]
    fn wrap_and_yaw_helpers() {
        assert!((wrap_angle(3.0 * std::f32::consts::PI) - std::f32::consts::PI).abs() < 1e-4);
        let k = kin_at(Vec3::ZERO, yaw_for_direction(Vec2::new(1.0, 0.0)), 0.0);
        let f = k.forward_xz();
        assert!((f - Vec3::X).length() < 1e-4);
    }
    /// Velocity heading along -Z, angled `deg_from_tangent` into the +X-facing wall.
    fn into_wall(deg_from_tangent: f32, speed: f32) -> Vec2 {
        let a = deg_from_tangent.to_radians();
        Vec2::new(-a.sin(), -a.cos()) * speed
    }

    #[test]
    fn exact_45_degree_glance_slam_cutoff() {
        assert_eq!(HEAD_ON_GLANCE_THRESHOLD, 0.5);
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let hit_at = |deg: f32| {
            let mut v = into_wall(deg, 30.0);
            let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), yaw_for_direction(v), 30.0);
            resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT).unwrap()
        };
        let shallow = hit_at(44.5);
        assert!(
            !shallow.is_head_on,
            "44.5° scrapes: {}",
            shallow.glance_ratio
        );
        let steep = hit_at(45.5);
        assert!(steep.is_head_on, "45.5° slams: {}", steep.glance_ratio);
        // 49° from tangent used to scrape under the old 0.45 (49.5°) threshold.
        assert!(hit_at(49.0).is_head_on);
    }

    #[test]
    fn steering_away_from_wall_never_sticks() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        // Sliding along the wall, nose already turned 20° away from it (+X side).
        let away = Vec2::new(20f32.to_radians().sin(), -20f32.to_radians().cos());
        let yaw = yaw_for_direction(away);
        let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), yaw, 30.0);
        let mut v = into_wall(3.0, 30.0);
        for _ in 0..10 {
            k.position.x = 1.2;
            resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT);
            assert!(
                (wrap_angle(k.yaw - yaw)).abs() < 1e-6,
                "nose pulled back toward wall: {} vs {yaw}",
                k.yaw
            );
        }
        // Nose pointing into the wall still aligns to the tangent.
        let toward = Vec2::new(-away.x, away.y);
        let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), yaw_for_direction(toward), 30.0);
        let before = wrap_angle(k.yaw).abs();
        let mut v = into_wall(3.0, 30.0);
        resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT);
        assert!(wrap_angle(k.yaw).abs() < before);
    }

    #[test]
    fn sustained_curved_wall_scrape_is_smooth_and_dt_independent() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        // Emulate riding a curved wall: every tick the wall bends into the path by
        // `omega * dt`, producing a fresh tiny glancing contact.
        let ride = |dt: f32| {
            let omega = 1.5_f32;
            let mut speed = 60.0_f32;
            let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), 0.0, speed);
            let steps = (1.0 / dt).round() as usize;
            for _ in 0..steps {
                k.position = Vec3::new(1.2, 1.0, 0.0);
                let mut v = into_wall((omega * dt).to_degrees(), speed);
                k.forward_speed = speed;
                let hit = resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, dt).unwrap();
                assert!(!hit.is_head_on);
                speed = v.length();
            }
            speed / 60.0
        };
        let at_60 = ride(1.0 / 60.0);
        let at_30 = ride(1.0 / 30.0);
        let at_120 = ride(1.0 / 120.0);
        assert!(at_60 > 0.8, "kept speed over 1s of scraping: {at_60}");
        assert!((at_60 - at_30).abs() < 0.02, "60Hz {at_60} vs 30Hz {at_30}");
        assert!(
            (at_60 - at_120).abs() < 0.02,
            "60Hz {at_60} vs 120Hz {at_120}"
        );
    }

    #[test]
    fn head_on_slam_breaks_charge_but_scrape_keeps_it() {
        let map = WorldCollisionMap::from_obstacles(vec![x_wall()]);
        let mut v = Vec2::new(-40.0, 0.0);
        let mut k = kin_at(
            Vec3::new(1.2, 1.0, 0.0),
            yaw_for_direction(Vec2::NEG_X),
            40.0,
        );
        k.charge = 0.8;
        assert!(
            resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT)
                .unwrap()
                .is_head_on
        );
        assert!((k.charge - 0.8 * HEAD_ON_CHARGE_RETAIN).abs() < 1e-6);

        let mut v = into_wall(20.0, 30.0);
        let mut k = kin_at(Vec3::new(1.2, 1.0, 0.0), yaw_for_direction(v), 30.0);
        k.charge = 0.8;
        resolve_wall_collisions(&mut k, &mut v, &map, 1.0, 1.0, DT);
        assert_eq!(k.charge, 0.8);
    }

    // -----------------------------------------------------------------------
    // Swept (anti-tunneling) solver
    // -----------------------------------------------------------------------

    /// Racer radius used by the player system.
    const PLAYER_R: f32 = 1.35;

    /// Thin (0.5 m) wall along the Z axis at x = 0.
    fn thin_wall() -> WorldObstacle {
        obs(
            "thin_wall",
            ObstacleShape::WallSegment {
                a_xz: Vec2::new(0.0, -100.0),
                b_xz: Vec2::new(0.0, 100.0),
                half_thickness: 0.25,
                y_min: 0.0,
                y_max: 20.0,
            },
        )
    }

    /// One frame of straight-line motion at `vel` followed by the swept solver.
    fn swept_frame(
        k: &mut HoverKinematics,
        vel: &mut Vec2,
        map: &WorldCollisionMap,
        extra: &[SolidVolume],
        dt: f32,
    ) -> Option<WallCollisionResult> {
        let prev = k.position;
        k.position.x += vel.x * dt;
        k.position.z += vel.y * dt;
        k.position.y += k.vertical_velocity * dt;
        k.forward_speed = vel.length();
        resolve_wall_collisions_swept_with(k, vel, prev, map, extra, PLAYER_R, 1.0, dt)
    }

    #[test]
    fn swept_never_tunnels_through_thin_wall_at_110_mps() {
        let map = WorldCollisionMap::from_obstacles(vec![thin_wall()]);
        let dt = 0.05; // 20 fps browser frame: a 5.5 m jump per frame.
        let clear = 0.25 + PLAYER_R;

        // The single-point solver tunnels: the end point sits 2.5 m past the wall.
        let mut k = kin_at(Vec3::new(-2.5, 1.0, 0.0), 0.0, 110.0);
        let mut v = Vec2::new(-110.0, 0.0);
        assert!(resolve_wall_collisions(&mut k, &mut v, &map, PLAYER_R, 1.0, dt).is_none());
        assert!(k.position.x < 0.0, "classic solver lets the racer through");

        // The swept solver blocks every start offset and approach angle.
        for start_x in [1.61_f32, 1.9, 2.5, 3.0, 4.2, 5.4, 5.6] {
            for deg in [0.0_f32, 15.0, 30.0, 45.0, 60.0, 75.0] {
                let a = deg.to_radians();
                let dir = Vec2::new(-a.cos(), -a.sin());
                let mut k = kin_at(Vec3::new(start_x, 1.0, 0.0), yaw_for_direction(dir), 110.0);
                let mut v = dir * 110.0;
                let prev = k.position;
                k.position += Vec3::new(v.x, 0.0, v.y) * dt;
                let hit =
                    resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, dt);
                assert!(
                    k.position.x >= clear - 1.0e-3,
                    "start {start_x} @ {deg}°: tunneled to {:?}",
                    k.position
                );
                if start_x - 5.5 * a.cos() < clear {
                    assert!(hit.is_some(), "start {start_x} @ {deg}° should hit");
                    assert!(v.x >= -1.0e-3, "no velocity left into the wall: {v:?}");
                }
            }
        }

        // Sustained boost into the wall for a full second: still never through.
        let mut k = kin_at(
            Vec3::new(8.0, 1.0, 0.0),
            yaw_for_direction(Vec2::NEG_X),
            110.0,
        );
        let mut v = Vec2::new(-110.0, 0.0);
        for _ in 0..20 {
            v = Vec2::new(-110.0, v.y); // Throttle keeps shoving into the wall.
            swept_frame(&mut k, &mut v, &map, &[], dt);
            assert!(k.position.x >= clear - 1.0e-3, "{:?}", k.position);
        }
    }

    #[test]
    fn swept_clips_extreme_moves_beyond_the_substep_cap() {
        // 400 m/s on a 50 ms frame = 20 m, beyond 12 sub-steps of 0.74 m.
        let map = WorldCollisionMap::from_obstacles(vec![thin_wall()]);
        let mut k = kin_at(
            Vec3::new(5.0, 1.0, 3.0),
            yaw_for_direction(Vec2::NEG_X),
            400.0,
        );
        let mut v = Vec2::new(-400.0, 0.0);
        let hit = swept_frame(&mut k, &mut v, &map, &[], 0.05);
        assert!(hit.is_some());
        assert!(k.position.x >= 0.25 + PLAYER_R - 1.0e-3, "{:?}", k.position);
    }

    #[test]
    fn swept_corner_depenetration_stays_outside_both_walls() {
        let wall_z = obs(
            "wall_z",
            ObstacleShape::WallSegment {
                a_xz: Vec2::new(-100.0, 0.0),
                b_xz: Vec2::new(100.0, 0.0),
                half_thickness: 0.5,
                y_min: 0.0,
                y_max: 20.0,
            },
        );
        let map = WorldCollisionMap::from_obstacles(vec![x_wall(), wall_z]);
        let clear = 0.5 + PLAYER_R;
        for (dir, speed, dt) in [
            (Vec2::new(-1.0, -1.0), 80.0, 0.05),
            (Vec2::new(-1.0, -0.3), 110.0, 0.05),
            (Vec2::new(-0.2, -1.0), 60.0, 1.0 / 60.0),
        ] {
            let dir = dir.normalize();
            let mut k = kin_at(Vec3::new(6.0, 1.0, 6.0), yaw_for_direction(dir), speed);
            for _ in 0..30 {
                let mut v = dir * speed; // Keep driving into the corner.
                swept_frame(&mut k, &mut v, &map, &[], dt);
                assert!(
                    k.position.x >= clear - 1.0e-3 && k.position.z >= clear - 1.0e-3,
                    "pushed into a wall: {:?}",
                    k.position
                );
                assert!(!overlapping(&map, k.position, PLAYER_R - 1.0e-2));
            }
        }

        // Inner corner formed by two boxes (L-shaped building block).
        let map = WorldCollisionMap::from_obstacles(vec![
            obs(
                "block_a",
                ObstacleShape::BoxAabb {
                    min: Vec3::new(-20.0, 0.0, -20.0),
                    max: Vec3::new(0.0, 25.0, 20.0),
                },
            ),
            obs(
                "block_b",
                ObstacleShape::BoxAabb {
                    min: Vec3::new(-20.0, 0.0, -20.0),
                    max: Vec3::new(20.0, 25.0, 0.0),
                },
            ),
        ]);
        let dir = Vec2::new(-1.0, -1.0).normalize();
        let mut k = kin_at(Vec3::new(5.0, 1.0, 5.0), yaw_for_direction(dir), 100.0);
        for _ in 0..20 {
            let mut v = dir * 100.0;
            swept_frame(&mut k, &mut v, &map, &[], 0.05);
            assert!(
                k.position.x >= PLAYER_R - 1.0e-3 && k.position.z >= PLAYER_R - 1.0e-3,
                "{:?}",
                k.position
            );
        }
    }

    #[test]
    fn swept_glide_lands_on_box_rooftop_instead_of_clipping_inside() {
        let map = WorldCollisionMap::from_obstacles(vec![building()]); // Roof at y = 30.
        // Glide in over the roof edge (z = 10) and descend below roof height.
        let mut k = kin_at(Vec3::new(0.0, 29.5, 4.0), 0.0, 60.0);
        k.vertical_velocity = -30.0;
        k.grounded = false;
        let mut v = Vec2::new(0.0, -60.0);
        let prev = Vec3::new(0.0, 31.0, 13.0);
        let hit = resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, 0.15);
        assert!(hit.is_none(), "a rooftop landing is not a wall slam");
        assert!(
            (k.position.y - (30.0 + ROOF_LANDING_SKIN)).abs() < 1.0e-4,
            "{:?}",
            k.position
        );
        // Landed where it was heading: no sideways pop out of the building.
        assert!((k.position.z - 4.0).abs() < 1.0e-4 && k.position.x.abs() < 1.0e-4);
        assert!(k.vertical_velocity >= 0.0);
        assert_eq!(v, Vec2::new(0.0, -60.0), "planar speed kept on landing");
        // The roof now supports the racer like ground.
        assert_eq!(
            map.support_height(k.position, SUPPORT_STEP_TOLERANCE),
            Some(30.0)
        );
        assert_eq!(
            map.support_height(Vec3::new(0.0, 2.0, 0.0), SUPPORT_STEP_TOLERANCE),
            None
        );
        assert_eq!(
            map.support_height(Vec3::new(15.0, 31.0, 0.0), SUPPORT_STEP_TOLERANCE),
            None
        );

        // Already on the roof and still descending a little each frame: stays on top.
        for _ in 0..10 {
            k.vertical_velocity = -5.0;
            let prev = k.position;
            k.position.y -= 0.4;
            k.position.z -= 1.0;
            resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, DT);
            assert!((k.position.y - (30.0 + ROOF_LANDING_SKIN)).abs() < 1.0e-4);
        }

        // Driving at street level into the same building hits the side wall.
        let mut k = kin_at(Vec3::new(0.0, 1.0, 9.0), 0.0, 40.0);
        let mut v = Vec2::new(0.0, -40.0);
        let prev = Vec3::new(0.0, 1.0, 12.0);
        let hit = resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, DT);
        assert!(hit.is_some());
        assert!(k.position.z >= 10.0 + PLAYER_R - 1.0e-3 && k.position.y == 1.0);

        // A hop from below that barely tops the roof is still rejected by the side wall.
        let mut k = kin_at(Vec3::new(0.0, 30.2, 9.5), 0.0, 40.0);
        let mut v = Vec2::new(0.0, -40.0);
        let prev = Vec3::new(0.0, 27.0, 12.0);
        let hit = resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, DT);
        assert!(hit.is_some());
        assert!(k.position.z >= 10.0 + PLAYER_R - 1.0e-3, "{:?}", k.position);

        // Gliding above the roof (and clear of it) is untouched.
        let mut k = kin_at(Vec3::new(0.0, 35.0, 0.0), 0.0, 40.0);
        let mut v = Vec2::new(0.0, -40.0);
        let prev = Vec3::new(0.0, 35.5, 5.0);
        assert!(
            resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, DT).is_none()
        );
        assert_eq!(k.position, Vec3::new(0.0, 35.0, 0.0));
    }

    #[test]
    fn swept_without_contact_leaves_state_untouched() {
        let map = WorldCollisionMap::from_obstacles(vec![building()]);
        let mut k = kin_at(Vec3::new(50.0, 1.0, 45.0), 0.3, 80.0);
        k.vertical_velocity = -3.0;
        let mut v = Vec2::new(0.0, -80.0);
        let prev = Vec3::new(50.0, 1.2, 49.0);
        assert!(
            resolve_wall_collisions_swept(&mut k, &mut v, prev, &map, PLAYER_R, 1.0, 0.05)
                .is_none()
        );
        assert_eq!(k.position, Vec3::new(50.0, 1.0, 45.0));
        assert_eq!(k.vertical_velocity, -3.0);
        assert_eq!(k.forward_speed, 80.0);
        assert_eq!(v, Vec2::new(0.0, -80.0));
        // NaN prev falls back to the current position.
        assert!(
            resolve_wall_collisions_swept(&mut k, &mut v, Vec3::NAN, &map, PLAYER_R, 1.0, 0.05)
                .is_none()
        );
        // Empty map and no extras: nothing to do.
        let empty = WorldCollisionMap::default();
        assert!(
            resolve_wall_collisions_swept(&mut k, &mut v, prev, &empty, PLAYER_R, 1.0, 0.05)
                .is_none()
        );
    }

    /// One frame against a destructible wall the way the player system runs it:
    /// strike along the sweep first, then collide with it if it still stands.
    fn destructible_frame(
        k: &mut HoverKinematics,
        v: &mut Vec2,
        wall: &mut DestructibleWall,
        spinning: bool,
        dt: f32,
    ) -> crate::world_interact::destructibles::WallHitOutcome {
        use crate::world_interact::destructibles::{WALL_CONTACT_MARGIN, strike_destructible_wall};
        let map = WorldCollisionMap::default();
        let prev = k.position;
        k.position.x += v.x * dt;
        k.position.z += v.y * dt;
        let probe = closest_sweep_point_to_box(
            prev,
            k.position,
            wall.position - wall.half_extents,
            wall.position + wall.half_extents,
            WALL_CONTACT_MARGIN,
        );
        let outcome = strike_destructible_wall(wall, probe, v.length(), spinning, 0.0);
        let solids: Vec<SolidVolume> = destructible_wall_solid(wall).into_iter().collect();
        resolve_wall_collisions_swept_with(k, v, prev, &map, &solids, PLAYER_R, 1.0, dt);
        outcome
    }

    fn vault_wall() -> DestructibleWall {
        DestructibleWall::new(
            "vault",
            "city",
            crate::world_interact::destructibles::WallMaterial::CrackedRock,
            Vec3::new(0.0, 3.0, 0.0),
            Vec3::new(4.0, 3.0, 0.6),
            60.0,
            24.0,
            90.0,
            "secret",
        )
    }

    #[test]
    fn unbroken_destructible_wall_blocks_slow_non_spinning_racer() {
        use crate::world_interact::destructibles::WallHitOutcome;
        let face = 0.6 + PLAYER_R;

        // Slow (below ram speed), not spinning: bounces off, never passes through.
        let mut wall = vault_wall();
        let mut k = kin_at(Vec3::new(0.0, 1.0, -8.0), yaw_for_direction(Vec2::Y), 15.0);
        let mut v = Vec2::new(0.0, 15.0);
        let mut blocked = false;
        for _ in 0..90 {
            v = Vec2::new(v.x, v.y.max(15.0)); // Keep throttling into the wall.
            let out = destructible_frame(&mut k, &mut v, &mut wall, false, DT);
            blocked |= out == WallHitOutcome::BlockedBounce;
            assert!(!wall.broken);
            assert!(
                k.position.z <= -face + 1.0e-3,
                "clipped into the wall: {:?}",
                k.position
            );
        }
        assert!(blocked);

        // Medium speed on a 20 fps frame only cracks it: a standing wall is still solid.
        let mut wall = vault_wall();
        let mut k = kin_at(Vec3::new(0.0, 1.0, -3.0), yaw_for_direction(Vec2::Y), 30.0);
        let mut v = Vec2::new(0.0, 30.0);
        let out = destructible_frame(&mut k, &mut v, &mut wall, false, 0.05);
        assert!(matches!(out, WallHitOutcome::Cracked { .. }), "{out:?}");
        assert!(k.position.z <= -face + 1.0e-3, "{:?}", k.position);

        // A boost ram that crosses the whole wall within one frame still shatters it
        // (the strike is tested along the sweep) and the racer flies through.
        let mut wall = vault_wall();
        let mut k = kin_at(Vec3::new(0.0, 1.0, -3.0), yaw_for_direction(Vec2::Y), 110.0);
        let mut v = Vec2::new(0.0, 110.0);
        let out = destructible_frame(&mut k, &mut v, &mut wall, false, 0.05);
        assert!(matches!(out, WallHitOutcome::Shattered { .. }), "{out:?}");
        assert!(wall.broken && destructible_wall_solid(&wall).is_none());
        assert!(
            k.position.z > 2.0,
            "passes the broken wall: {:?}",
            k.position
        );

        // Quick Spin shatters it even at low speed.
        let mut wall = vault_wall();
        let mut k = kin_at(Vec3::new(0.0, 1.0, -3.0), 0.0, 8.0);
        let mut v = Vec2::new(0.0, 8.0);
        let out = destructible_frame(&mut k, &mut v, &mut wall, true, DT);
        assert!(matches!(out, WallHitOutcome::Shattered { .. }));
    }

    #[test]
    fn closed_garage_door_is_solid_and_open_door_lets_racers_under() {
        use crate::world_interact::garages::GarageCatalog;
        let mut garage = GarageCatalog::mega_island_defaults()
            .get("volcano_forge_hangar")
            .unwrap()
            .clone();
        let map = WorldCollisionMap::default();
        let door_z = garage.door_position.z;
        assert!((door_z - (garage.position.z + GARAGE_DOOR_FORWARD_OFFSET)).abs() < 1e-5);
        let y = garage.door_position.y + 1.0;
        let start = Vec3::new(garage.door_position.x, y, door_z + 6.0);

        garage.door.open_fraction = 0.0;
        let solids = [garage_door_solid(&garage).unwrap()];
        let mut k = kin_at(start, 0.0, 110.0);
        for _ in 0..5 {
            let mut v = Vec2::new(0.0, -110.0);
            swept_frame(&mut k, &mut v, &map, &solids, 0.05);
            assert!(k.position.z >= door_z + GARAGE_DOOR_HALF_THICKNESS + PLAYER_R - 1.0e-3);
        }

        garage.door.open_fraction = 1.0;
        let solids = [garage_door_solid(&garage).unwrap()];
        let mut k = kin_at(start, 0.0, 110.0);
        let mut v = Vec2::new(0.0, -110.0);
        for _ in 0..2 {
            assert!(swept_frame(&mut k, &mut v, &map, &solids, 0.05).is_none());
        }
        assert!(k.position.z < door_z - 1.0, "rolled-up door is passable");
    }

    #[test]
    fn rotated_west_bay_door_blocks_motion_along_x() {
        use crate::world_interact::garages::GarageCatalog;
        let mut garage = GarageCatalog::mega_island_defaults()
            .get("city_turntable_garage")
            .unwrap()
            .clone();
        assert!((garage.door_yaw_rad - std::f32::consts::FRAC_PI_2).abs() < 1e-6);
        let map = WorldCollisionMap::default();
        let door = garage.door_position;
        let start = Vec3::new(door.x - 6.0, door.y + 1.0, door.z);

        // Closed: a rider charging east into the west bay is stopped at the door plane.
        garage.door.open_fraction = 0.0;
        let solids = [garage_door_solid(&garage).unwrap()];
        match solids[0].shape {
            ObstacleShape::WallSegment { a_xz, b_xz, .. } => {
                assert!((a_xz.x - door.x).abs() < 1e-4 && (b_xz.x - door.x).abs() < 1e-4);
                assert!(((a_xz.y - b_xz.y).abs() - 13.5).abs() < 1e-3);
            }
            other => panic!("expected an oriented wall segment, got {other:?}"),
        }
        let mut k = kin_at(start, std::f32::consts::FRAC_PI_2, 110.0);
        let mut hit = false;
        for _ in 0..5 {
            let mut v = Vec2::new(110.0, 0.0);
            hit |= swept_frame(&mut k, &mut v, &map, &solids, 0.05).is_some();
            assert!(
                k.position.x <= door.x - GARAGE_DOOR_HALF_THICKNESS - PLAYER_R + 1.0e-3,
                "tunneled through the closed bay door: {}",
                k.position
            );
        }
        assert!(hit);

        // Riding north/south along the closed door's face is not blocked.
        let mut k = kin_at(
            Vec3::new(door.x - 3.0, door.y + 1.0, door.z - 5.0),
            0.0,
            40.0,
        );
        let mut v = Vec2::new(0.0, 40.0);
        assert!(swept_frame(&mut k, &mut v, &map, &solids, 0.05).is_none());

        // Open: the rider drives straight under the rolled-up door into the bay.
        garage.door.open_fraction = 1.0;
        let solids = [garage_door_solid(&garage).unwrap()];
        let mut k = kin_at(start, std::f32::consts::FRAC_PI_2, 110.0);
        for _ in 0..2 {
            let mut v = Vec2::new(110.0, 0.0);
            assert!(swept_frame(&mut k, &mut v, &map, &solids, 0.05).is_none());
        }
        assert!(
            k.position.x > door.x + 1.0,
            "rolled-up bay door is passable"
        );
    }
}
