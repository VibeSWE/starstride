//! Solid world-obstacle collision with arcade wall-scrape / bumper-bounce response.
//!
//! Pure Rust, WASM-safe (no OS APIs). Obstacles are vertical prisms (cylinders,
//! axis-aligned boxes, thick wall segments) with explicit `[y_min, y_max]`
//! bounds, so racers can fly over rooftops or under overpasses. Lookups go
//! through a uniform XZ spatial hash grid and allocate nothing per frame.

use std::collections::HashMap;

use bevy::prelude::*;

use crate::physics::HoverKinematics;

/// Default uniform cell size (meters) of the collision spatial hash.
pub const DEFAULT_COLLISION_CELL_SIZE: f32 = 48.0;
/// Maximum solver passes per call (resolves corner wedges cleanly).
pub const MAX_SOLVER_ITERATIONS: usize = 3;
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
        let p = xz(pos);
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
        let mut t0 = f32::NEG_INFINITY;
        let mut t1 = f32::INFINITY;
        let (y_min, y_max) = self.y_range();
        if !slab(
            origin.y,
            seg.y,
            y_min - margin,
            y_max + margin,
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

    /// Pull a chase-camera eye in from `desired_eye` toward `target` so the
    /// segment between them stays at least `margin` away from every obstacle.
    /// Obstacles containing `target` itself are ignored.
    pub fn raycast_camera_clearance(&self, target: Vec3, desired_eye: Vec3, margin: f32) -> Vec3 {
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
        self.for_each_candidate_xz(a.min(b) - pad, a.max(b) + pad, |i| {
            let shape = &self.obstacles[i].shape;
            let Some((t0, t1)) = shape.ray_interval(target, seg, margin) else {
                return;
            };
            if t1 < 0.0 || t0 > t_hit {
                return;
            }
            let t = if t0 > 0.0 {
                t0
            } else {
                // Target is within `margin` of (or inside) the obstacle: stop
                // at the raw surface, or ignore it if the target is inside.
                match shape.ray_interval(target, seg, 0.0) {
                    Some((r0, _)) if r0 > 0.0 => r0,
                    _ => return,
                }
            };
            t_hit = t_hit.min(t);
        });
        target + seg * t_hit.clamp(0.0, 1.0)
    }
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
    let r = finite_or(racer_radius, 1.0).clamp(0.05, 50.0);
    let weight = finite_or(machine_weight, 1.0).clamp(0.3, 4.0);
    let dt = finite_or(dt, 0.0).clamp(0.0, 0.1);

    let mut pos = kin.position;
    let mut vel = *velocity_xz;
    let mut event: Option<WallHitEvent> = None;
    let mut best_approach = f32::NEG_INFINITY;
    let mut scrape_normal: Option<Vec2> = None;

    for _ in 0..MAX_SOLVER_ITERATIONS {
        let mut contacts = [(0usize, Vec2::ZERO, 0.0f32); MAX_CONTACTS_PER_PASS];
        let mut count = 0;
        let fallback = if vel.length_squared() > 1.0e-6 {
            -vel.normalize()
        } else {
            Vec2::X
        };
        let p = xz(pos);
        map.for_each_candidate_xz(p - Vec2::splat(r), p + Vec2::splat(r), |i| {
            if count < MAX_CONTACTS_PER_PASS
                && let Some((n, depth)) = map.obstacles[i].shape.penetration(pos, r, fallback)
            {
                contacts[count] = (i, n, depth);
                count += 1;
            }
        });
        if count == 0 {
            break;
        }

        for &(i, _, _) in &contacts[..count] {
            // Re-evaluate against the already-corrected position (Gauss-Seidel).
            let Some((n, depth)) = map.obstacles[i].shape.penetration(pos, r, fallback) else {
                continue;
            };
            pos.x += n.x * (depth + SKIN);
            pos.z += n.y * (depth + SKIN);

            let obstacle = &map.obstacles[i];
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
                    let g = ((glance - HEAD_ON_GLANCE_THRESHOLD)
                        / (1.0 - HEAD_ON_GLANCE_THRESHOLD))
                        .clamp(0.0, 1.0);
                    let retain = scrape_retain(g, approach, speed, obstacle.wall_slide_grip, dt);
                    vel = tangent.normalize_or_zero() * speed * retain;
                    kin.forward_speed *= retain;
                    scrape_normal = Some(n);
                } else if is_head_on {
                    // Head-on slam: damped bounce; heavy machines shrug it off.
                    let e = (obstacle.bounciness * 0.9 / weight.sqrt()).clamp(0.08, 0.95);
                    let retain = (0.2 + 0.18 * weight).clamp(0.2, 0.75);
                    vel = tangent * 0.5 + n * approach * e;
                    kin.forward_speed *= retain;
                    // A slam interrupts an active charge.
                    kin.charge = finite_or(kin.charge, 0.0).clamp(0.0, 1.0) * HEAD_ON_CHARGE_RETAIN;
                    let s = ((speed - HEAD_ON_MIN_SPEED) / 38.0).clamp(0.0, 1.0);
                    let light = (1.15 - 0.15 * weight).clamp(0.7, 1.1);
                    shake = ((0.25 + 0.40 * s) * light).clamp(0.25, 0.65);
                } else {
                    // Slow steep bump: cancel the normal component with a tiny bounce.
                    vel = tangent + n * approach * obstacle.bounciness * 0.3;
                    kin.forward_speed *= 0.85;
                    shake = (0.1 * speed / HEAD_ON_MIN_SPEED).clamp(0.0, 0.1);
                }
            } else {
                // Resting slide along the wall: strip inward motion, light friction.
                // Same smooth loss model as a scrape, so slow/high-fps contacts match.
                if approach > 0.0 {
                    vel = tangent.normalize_or_zero() * speed;
                }
                let friction = scrape_retain(1.0, approach, speed, obstacle.wall_slide_grip, dt);
                vel *= friction;
                kin.forward_speed *= friction;
                if speed > 1.0 {
                    scrape_normal = Some(n);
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
            if approach > best_approach {
                best_approach = approach;
                event = Some(WallHitEvent {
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
    }

    // Nudge the nose toward the wall tangent while scraping, but only while the nose still
    // points into the wall: steering away (peeling off a curved wall) is never pulled back.
    let nose = xz(kin.forward_xz());
    if let Some(n) = scrape_normal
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

    if event.is_some() {
        kin.position = pos;
        *velocity_xz = finite_vec2(vel);
        kin.forward_speed = finite_or(kin.forward_speed, 0.0);
    }
    event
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
}
