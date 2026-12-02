//! Moving platforms, sky gondolas, rotating turntables and windmill rotors.
//!
//! Everything in this module is pure, deterministic kinematics: a platform's
//! pose is a closed-form function of elapsed time, so native builds,
//! `wasm32-unknown-unknown` builds and `cargo test` all agree exactly. No OS
//! APIs, no randomness and no rendering live here; spawning/visual systems
//! read [`MovingPlatform::current_pos`] / [`MovingPlatform::current_rot`] and
//! rider systems call [`carry_rider_if_on_platform`] after [`step_platform`].

use std::f32::consts::{PI, TAU};

use bevy::prelude::*;

/// Maximum height above a deck's top surface at which a hovering rider is
/// still considered "on" the platform and carried along.
pub const MAX_CARRY_HOVER_HEIGHT: f32 = 3.0;
/// How far below a deck's top surface a rider may dip (suspension sag,
/// landing compression) and still count as riding it.
pub const DECK_SINK_TOLERANCE: f32 = 0.5;
/// A spin axis must be at least this vertical for the spinning body to act as
/// a rideable deck (turntables). Steeper-tilted rotors (windmill blades) are
/// obstacles, not decks.
pub const MIN_DECK_AXIS_VERTICALITY: f32 = 0.7;

/// How a platform moves over time.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PlatformMotion {
    /// Smooth back-and-forth between two points (sky gondolas, canyon
    /// elevators, harbor ferries). Uses a cosine ease so velocity reaches zero
    /// at each endpoint for a gentle turnaround. `phase` is in cycles
    /// (`0.0..1.0`): at `t = 0`, phase `0` starts at `start`, phase `0.5`
    /// starts at `end`.
    LinearOscillate {
        start: Vec3,
        end: Vec3,
        period_secs: f32,
        phase: f32,
    },
    /// Constant-speed orbit in the horizontal (XZ) plane around `center`
    /// (floating sky stepping-stones). The deck keeps its orientation while
    /// orbiting. `angular_speed` is radians/sec, `phase` is radians.
    CircularOrbit {
        center: Vec3,
        radius: f32,
        angular_speed: f32,
        phase: f32,
    },
    /// Rotation in place about `axis` through `center` (showroom turntables,
    /// windmill blades). `angular_speed` is radians/sec.
    SpinInPlace {
        center: Vec3,
        axis: Vec3,
        angular_speed: f32,
    },
}

/// Instantaneous pose of a platform.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PlatformPose {
    pub pos: Vec3,
    pub rot: Quat,
    /// Unwrapped rotation about world +Y (radians) used for deck footprints.
    pub yaw: f32,
}

impl PlatformMotion {
    /// Closed-form pose at `t` seconds.
    pub fn pose_at(&self, t: f32) -> PlatformPose {
        match *self {
            PlatformMotion::LinearOscillate {
                start,
                end,
                period_secs,
                phase,
            } => {
                let period = period_secs.max(f32::EPSILON);
                let cycle = t / period + phase;
                let s = 0.5 - 0.5 * (cycle * TAU).cos();
                PlatformPose {
                    pos: start.lerp(end, s),
                    rot: Quat::IDENTITY,
                    yaw: 0.0,
                }
            }
            PlatformMotion::CircularOrbit {
                center,
                radius,
                angular_speed,
                phase,
            } => {
                let theta = angular_speed * t + phase;
                PlatformPose {
                    pos: center + Vec3::new(theta.cos() * radius, 0.0, theta.sin() * radius),
                    rot: Quat::IDENTITY,
                    yaw: 0.0,
                }
            }
            PlatformMotion::SpinInPlace {
                center,
                axis,
                angular_speed,
            } => {
                let axis_n = axis.try_normalize().unwrap_or(Vec3::Y);
                let angle = angular_speed * t;
                PlatformPose {
                    pos: center,
                    rot: Quat::from_axis_angle(axis_n, angle),
                    yaw: angle * axis_n.y,
                }
            }
        }
    }

    /// Whether riders can stand on this platform's top face and be carried.
    pub fn is_rideable_deck(&self) -> bool {
        match *self {
            PlatformMotion::SpinInPlace { axis, .. } => axis
                .try_normalize()
                .is_some_and(|a| a.y.abs() >= MIN_DECK_AXIS_VERTICALITY),
            _ => true,
        }
    }

    /// Checks parameters are finite and physically meaningful.
    pub fn validate(&self) -> Result<(), String> {
        match *self {
            PlatformMotion::LinearOscillate {
                start,
                end,
                period_secs,
                phase,
            } => {
                if !start.is_finite() || !end.is_finite() || !phase.is_finite() {
                    return Err("linear oscillate has non-finite endpoints/phase".into());
                }
                if !(period_secs.is_finite() && period_secs > 0.0) {
                    return Err(format!(
                        "linear oscillate period must be > 0, got {period_secs}"
                    ));
                }
            }
            PlatformMotion::CircularOrbit {
                center,
                radius,
                angular_speed,
                phase,
            } => {
                if !center.is_finite() || !angular_speed.is_finite() || !phase.is_finite() {
                    return Err("circular orbit has non-finite parameters".into());
                }
                if !(radius.is_finite() && radius > 0.0) {
                    return Err(format!("circular orbit radius must be > 0, got {radius}"));
                }
            }
            PlatformMotion::SpinInPlace {
                center,
                axis,
                angular_speed,
            } => {
                if !center.is_finite() || !angular_speed.is_finite() {
                    return Err("spin has non-finite parameters".into());
                }
                if !axis.is_finite() || axis.length_squared() < 1e-6 {
                    return Err("spin axis must be finite and non-zero".into());
                }
            }
        }
        Ok(())
    }
}

/// A kinematic moving setpiece. Stepped by [`step_platform`].
#[derive(Component, Debug, Clone)]
pub struct MovingPlatform {
    pub id: String,
    pub motion: PlatformMotion,
    /// Half-size of the deck box in the platform's local (yaw-aligned) frame.
    pub half_extents: Vec3,
    /// Deck center this frame.
    pub current_pos: Vec3,
    /// Full orientation this frame (includes windmill roll/pitch spins).
    pub current_rot: Quat,
    /// World-space translation of the deck center since the previous step.
    pub frame_delta_pos: Vec3,
    /// Rotation about world +Y since the previous step (radians).
    pub frame_delta_yaw: f32,
    /// Current deck yaw about world +Y, wrapped to `[-PI, PI]`.
    pub current_yaw: f32,
}

impl MovingPlatform {
    /// Creates a platform posed at `t = 0` with zero frame deltas.
    pub fn new(id: impl Into<String>, motion: PlatformMotion, half_extents: Vec3) -> Self {
        let pose = motion.pose_at(0.0);
        Self {
            id: id.into(),
            motion,
            half_extents,
            current_pos: pose.pos,
            current_rot: pose.rot,
            frame_delta_pos: Vec3::ZERO,
            frame_delta_yaw: 0.0,
            current_yaw: wrap_angle(pose.yaw),
        }
    }

    /// World-space y of the deck's top surface.
    pub fn deck_top_y(&self) -> f32 {
        self.current_pos.y + self.half_extents.y
    }

    /// Validates the id, extents, motion and current state.
    pub fn validate(&self) -> Result<(), String> {
        if self.id.trim().is_empty() {
            return Err("platform id must not be empty".into());
        }
        if !self.half_extents.is_finite() || self.half_extents.min_element() <= 0.0 {
            return Err(format!("{}: half_extents must be finite and > 0", self.id));
        }
        self.motion
            .validate()
            .map_err(|e| format!("{}: {e}", self.id))?;
        if !self.current_pos.is_finite()
            || !self.current_rot.is_finite()
            || !self.frame_delta_pos.is_finite()
            || !self.frame_delta_yaw.is_finite()
        {
            return Err(format!("{}: non-finite runtime state", self.id));
        }
        Ok(())
    }
}

/// Wraps an angle to `[-PI, PI]`.
fn wrap_angle(a: f32) -> f32 {
    (a + PI).rem_euclid(TAU) - PI
}

/// Advances `platform` to `elapsed_secs` (total time since spawn/round start).
///
/// The pose is evaluated in closed form, and frame deltas are measured against
/// the pose at `elapsed_secs - dt`, so results are deterministic and do not
/// drift regardless of frame rate. A non-positive or non-finite `dt` yields
/// zero deltas.
pub fn step_platform(platform: &mut MovingPlatform, elapsed_secs: f32, dt: f32) {
    let now = platform.motion.pose_at(elapsed_secs);
    platform.current_pos = now.pos;
    platform.current_rot = now.rot;
    platform.current_yaw = wrap_angle(now.yaw);

    if dt.is_finite() && dt > 0.0 {
        let prev = platform.motion.pose_at(elapsed_secs - dt);
        platform.frame_delta_pos = now.pos - prev.pos;
        // Unwrapped yaw difference: exact even across the +-PI seam.
        platform.frame_delta_yaw = now.yaw - prev.yaw;
    } else {
        platform.frame_delta_pos = Vec3::ZERO;
        platform.frame_delta_yaw = 0.0;
    }
}

/// If the rider is hovering over the platform's deck, carries them by this
/// frame's platform motion and returns the deck's top `y`.
///
/// Call after [`step_platform`] with the rider's position from the previous
/// frame. The footprint test runs against the deck's *previous* pose (where
/// the rider was actually standing), then the rider is moved rigidly with the
/// deck: translated by `frame_delta_pos` and rotated about the deck center by
/// `frame_delta_yaw` (so turntables swing riders around and turn their
/// heading). Riders off the deck, too high above it, or on non-deck rotors
/// (windmill blades) are left untouched and `None` is returned.
pub fn carry_rider_if_on_platform(
    rider_pos: &mut Vec3,
    rider_yaw: &mut f32,
    platform: &MovingPlatform,
) -> Option<f32> {
    if !platform.motion.is_rideable_deck() || !rider_pos.is_finite() {
        return None;
    }

    let prev_center = platform.current_pos - platform.frame_delta_pos;
    let prev_yaw = platform.current_yaw - platform.frame_delta_yaw;
    let prev_top = prev_center.y + platform.half_extents.y;

    let height_above = rider_pos.y - prev_top;
    if !(-DECK_SINK_TOLERANCE..=MAX_CARRY_HOVER_HEIGHT).contains(&height_above) {
        return None;
    }

    let offset = *rider_pos - prev_center;
    let local = Quat::from_rotation_y(-prev_yaw) * offset;
    if local.x.abs() > platform.half_extents.x || local.z.abs() > platform.half_extents.z {
        return None;
    }

    let rotated = Quat::from_rotation_y(platform.frame_delta_yaw) * offset;
    *rider_pos = platform.current_pos + rotated;
    if platform.frame_delta_yaw != 0.0 {
        *rider_yaw = wrap_angle(*rider_yaw + platform.frame_delta_yaw);
    }
    Some(platform.deck_top_y())
}

/// All moving setpieces in the world.
#[derive(Resource, Debug, Clone, Default)]
pub struct MovingPlatformRegistry {
    pub platforms: Vec<MovingPlatform>,
}

impl MovingPlatformRegistry {
    /// Iconic moving setpieces placed around the mega island.
    pub fn mega_island_defaults() -> Self {
        use PlatformMotion::*;
        let platforms = vec![
            // Sunport Downtown: car-showroom turntable in the City Garage.
            MovingPlatform::new(
                "city_garage_turntable",
                SpinInPlace {
                    center: Vec3::new(18.0, 0.25, -12.0),
                    axis: Vec3::Y,
                    angular_speed: 0.35,
                },
                Vec3::new(6.0, 0.25, 6.0),
            ),
            // Glacier Alpine Sky Gondola: slow climb from the volcano foothills
            // up to the Floating Sky Garden.
            MovingPlatform::new(
                "glacier_alpine_sky_gondola",
                LinearOscillate {
                    start: Vec3::new(70.0, 8.0, -80.0),
                    end: Vec3::new(30.0, 58.0, -45.0),
                    period_secs: 40.0,
                    phase: 0.0,
                },
                Vec3::new(3.0, 0.3, 2.5),
            ),
            // A second cabin on the same cable, half a cycle out of step.
            MovingPlatform::new(
                "glacier_alpine_sky_gondola_b",
                LinearOscillate {
                    start: Vec3::new(70.0, 8.0, -80.0),
                    end: Vec3::new(30.0, 58.0, -45.0),
                    period_secs: 40.0,
                    phase: 0.5,
                },
                Vec3::new(3.0, 0.3, 2.5),
            ),
            // Harbor Ferry Barge: shuttles across the shipping yard basin.
            MovingPlatform::new(
                "harbor_ferry_barge",
                LinearOscillate {
                    start: Vec3::new(105.0, 0.6, 150.0),
                    end: Vec3::new(165.0, 0.6, 150.0),
                    period_secs: 30.0,
                    phase: 0.0,
                },
                Vec3::new(8.0, 0.6, 4.5),
            ),
            // Meadows Windmill Rotors: giant blades spinning on a tilted hub
            // (obstacles, not decks).
            MovingPlatform::new(
                "meadows_windmill_rotor_west",
                SpinInPlace {
                    center: Vec3::new(-150.0, 22.0, -60.0),
                    axis: Vec3::new(1.0, 0.15, 0.0),
                    angular_speed: 0.9,
                },
                Vec3::new(1.0, 14.0, 1.5),
            ),
            MovingPlatform::new(
                "meadows_windmill_rotor_east",
                SpinInPlace {
                    center: Vec3::new(-110.0, 20.0, -55.0),
                    axis: Vec3::new(1.0, 0.15, 0.0),
                    angular_speed: -1.1,
                },
                Vec3::new(1.0, 12.0, 1.5),
            ),
            // Sky Citadel Orbiting Cloud Stepping-Stones: three stones evenly
            // spaced on one ring above the Floating Sky Garden.
            MovingPlatform::new(
                "sky_citadel_cloud_stone_a",
                CircularOrbit {
                    center: Vec3::new(0.0, 66.0, -35.0),
                    radius: 22.0,
                    angular_speed: 0.25,
                    phase: 0.0,
                },
                Vec3::new(3.5, 0.4, 3.5),
            ),
            MovingPlatform::new(
                "sky_citadel_cloud_stone_b",
                CircularOrbit {
                    center: Vec3::new(0.0, 66.0, -35.0),
                    radius: 22.0,
                    angular_speed: 0.25,
                    phase: TAU / 3.0,
                },
                Vec3::new(3.5, 0.4, 3.5),
            ),
            MovingPlatform::new(
                "sky_citadel_cloud_stone_c",
                CircularOrbit {
                    center: Vec3::new(0.0, 66.0, -35.0),
                    radius: 22.0,
                    angular_speed: 0.25,
                    phase: 2.0 * TAU / 3.0,
                },
                Vec3::new(3.5, 0.4, 3.5),
            ),
            // Crystal Cavern Lift: vertical elevator out of the underpass.
            MovingPlatform::new(
                "cavern_lift",
                LinearOscillate {
                    start: Vec3::new(0.0, 0.5, -110.0),
                    end: Vec3::new(0.0, 12.0, -110.0),
                    period_secs: 16.0,
                    phase: 0.0,
                },
                Vec3::new(4.0, 0.5, 4.0),
            ),
        ];
        Self { platforms }
    }

    /// Steps every platform to `elapsed_secs`.
    pub fn step_all(&mut self, elapsed_secs: f32, dt: f32) {
        for platform in &mut self.platforms {
            step_platform(platform, elapsed_secs, dt);
        }
    }

    /// Looks up a platform by id.
    pub fn get(&self, id: &str) -> Option<&MovingPlatform> {
        self.platforms.iter().find(|p| p.id == id)
    }

    /// Validates every platform and checks ids are unique.
    pub fn validate(&self) -> Result<(), String> {
        for (i, platform) in self.platforms.iter().enumerate() {
            platform.validate()?;
            if self.platforms[..i].iter().any(|p| p.id == platform.id) {
                return Err(format!("duplicate platform id {}", platform.id));
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-3;

    fn approx(a: Vec3, b: Vec3) -> bool {
        a.distance(b) < EPS
    }

    fn gondola() -> MovingPlatform {
        MovingPlatform::new(
            "test_gondola",
            PlatformMotion::LinearOscillate {
                start: Vec3::new(0.0, 0.0, 0.0),
                end: Vec3::new(10.0, 4.0, 0.0),
                period_secs: 8.0,
                phase: 0.0,
            },
            Vec3::new(2.0, 0.5, 2.0),
        )
    }

    fn turntable(speed: f32) -> MovingPlatform {
        MovingPlatform::new(
            "test_turntable",
            PlatformMotion::SpinInPlace {
                center: Vec3::ZERO,
                axis: Vec3::Y,
                angular_speed: speed,
            },
            Vec3::new(5.0, 0.25, 5.0),
        )
    }

    #[test]
    fn linear_oscillate_hits_endpoints() {
        let mut p = gondola();
        step_platform(&mut p, 0.0, 0.016);
        assert!(approx(p.current_pos, Vec3::ZERO));
        step_platform(&mut p, 4.0, 0.016);
        assert!(approx(p.current_pos, Vec3::new(10.0, 4.0, 0.0)));
        step_platform(&mut p, 8.0, 0.016);
        assert!(approx(p.current_pos, Vec3::ZERO));
    }

    #[test]
    fn linear_oscillate_turnaround_is_smooth() {
        let mut p = gondola();
        let dt = 0.01;
        // Near an endpoint the per-frame motion is tiny...
        step_platform(&mut p, 4.0 + dt * 0.5, dt);
        let at_end = p.frame_delta_pos.length();
        // ...and at midpoint it is at its maximum.
        step_platform(&mut p, 2.0 + dt * 0.5, dt);
        let mid = p.frame_delta_pos.length();
        assert!(at_end < mid * 0.01, "end {at_end} mid {mid}");
        // Never overshoots the segment.
        for i in 0..400 {
            step_platform(&mut p, i as f32 * 0.05, 0.05);
            assert!(p.current_pos.x >= -EPS && p.current_pos.x <= 10.0 + EPS);
        }
    }

    #[test]
    fn linear_oscillate_phase_offsets_start() {
        let p = MovingPlatform::new(
            "half",
            PlatformMotion::LinearOscillate {
                start: Vec3::ZERO,
                end: Vec3::X * 6.0,
                period_secs: 3.0,
                phase: 0.5,
            },
            Vec3::ONE,
        );
        assert!(approx(p.current_pos, Vec3::X * 6.0));
    }

    #[test]
    fn circular_orbit_preserves_radius_and_height() {
        let center = Vec3::new(3.0, 50.0, -7.0);
        let mut p = MovingPlatform::new(
            "orbit",
            PlatformMotion::CircularOrbit {
                center,
                radius: 12.0,
                angular_speed: 0.8,
                phase: 1.0,
            },
            Vec3::splat(2.0),
        );
        for i in 0..200 {
            step_platform(&mut p, i as f32 * 0.1, 0.1);
            let d = p.current_pos - center;
            assert!((d.y).abs() < EPS);
            assert!((d.length() - 12.0).abs() < EPS);
            assert_eq!(p.frame_delta_yaw, 0.0);
        }
    }

    #[test]
    fn step_is_deterministic_and_frame_rate_independent() {
        let mut a = gondola();
        let mut b = gondola();
        for i in 1..=60 {
            step_platform(&mut a, i as f32 / 60.0, 1.0 / 60.0);
        }
        for i in 1..=10 {
            step_platform(&mut b, i as f32 / 10.0, 1.0 / 10.0);
        }
        assert!(approx(a.current_pos, b.current_pos));
    }

    #[test]
    fn zero_dt_gives_zero_deltas() {
        let mut p = turntable(1.0);
        step_platform(&mut p, 3.0, 0.0);
        assert_eq!(p.frame_delta_pos, Vec3::ZERO);
        assert_eq!(p.frame_delta_yaw, 0.0);
    }

    #[test]
    fn turntable_spin_carries_rider_yaw_and_position() {
        let mut p = turntable(1.0);
        let dt = 0.1;
        step_platform(&mut p, dt, dt);
        let mut pos = Vec3::new(3.0, 0.25 + 1.0, 0.0);
        let mut yaw = 0.0;
        let deck = carry_rider_if_on_platform(&mut pos, &mut yaw, &p);
        assert_eq!(deck, Some(0.25));
        assert!((yaw - dt).abs() < 1e-5);
        // Stays on the same radius, swung around the hub.
        let flat = Vec3::new(pos.x, 0.0, pos.z);
        assert!((flat.length() - 3.0).abs() < 1e-4);
        assert!(pos.z.abs() > 0.1);
        assert!((pos.y - 1.25).abs() < 1e-5);
    }

    #[test]
    fn turntable_full_revolution_returns_rider() {
        let mut p = turntable(TAU / 4.0);
        let mut pos = Vec3::new(2.0, 1.0, 1.0);
        let start = pos;
        let mut yaw = 0.3;
        let dt = 1.0 / 60.0;
        for i in 1..=240 {
            step_platform(&mut p, i as f32 * dt, dt);
            assert!(carry_rider_if_on_platform(&mut pos, &mut yaw, &p).is_some());
        }
        assert!(pos.distance(start) < 1e-2, "{pos:?}");
        assert!((wrap_angle(yaw - 0.3)).abs() < 1e-3);
    }

    #[test]
    fn rider_outside_deck_is_unaffected() {
        let mut p = gondola();
        step_platform(&mut p, 1.0, 0.1);
        // Outside the footprint.
        let mut pos = Vec3::new(50.0, 1.0, 50.0);
        let mut yaw = 0.7;
        assert_eq!(carry_rider_if_on_platform(&mut pos, &mut yaw, &p), None);
        assert_eq!(pos, Vec3::new(50.0, 1.0, 50.0));
        assert_eq!(yaw, 0.7);
        // Over the footprint but far too high.
        let prev = p.current_pos - p.frame_delta_pos;
        let mut high = prev + Vec3::Y * 20.0;
        let orig = high;
        assert_eq!(carry_rider_if_on_platform(&mut high, &mut yaw, &p), None);
        assert_eq!(high, orig);
        // Underneath the deck.
        let mut low = prev - Vec3::Y * 3.0;
        assert_eq!(carry_rider_if_on_platform(&mut low, &mut yaw, &p), None);
    }

    #[test]
    fn rider_on_gondola_moves_with_it() {
        let mut p = gondola();
        step_platform(&mut p, 2.0, 0.1);
        let prev = p.current_pos - p.frame_delta_pos;
        let mut pos = prev + Vec3::new(1.0, 0.5 + 0.8, -1.0);
        let before = pos;
        let mut yaw = 1.0;
        let deck = carry_rider_if_on_platform(&mut pos, &mut yaw, &p).unwrap();
        assert!(approx(pos - before, p.frame_delta_pos));
        assert!((deck - (p.current_pos.y + 0.5)).abs() < 1e-5);
        assert_eq!(yaw, 1.0);
    }

    #[test]
    fn windmill_rotor_is_not_a_deck() {
        let mut p = MovingPlatform::new(
            "rotor",
            PlatformMotion::SpinInPlace {
                center: Vec3::ZERO,
                axis: Vec3::X,
                angular_speed: 2.0,
            },
            Vec3::new(1.0, 10.0, 1.0),
        );
        step_platform(&mut p, 0.5, 0.1);
        assert!(p.current_rot.angle_between(Quat::IDENTITY) > 0.5);
        assert_eq!(p.frame_delta_yaw, 0.0);
        let mut pos = Vec3::new(0.0, 11.0, 0.0);
        let mut yaw = 0.0;
        assert_eq!(carry_rider_if_on_platform(&mut pos, &mut yaw, &p), None);
    }

    #[test]
    fn invalid_motion_is_rejected() {
        let bad = [
            PlatformMotion::LinearOscillate {
                start: Vec3::ZERO,
                end: Vec3::X,
                period_secs: 0.0,
                phase: 0.0,
            },
            PlatformMotion::CircularOrbit {
                center: Vec3::ZERO,
                radius: -1.0,
                angular_speed: 1.0,
                phase: 0.0,
            },
            PlatformMotion::SpinInPlace {
                center: Vec3::ZERO,
                axis: Vec3::ZERO,
                angular_speed: 1.0,
            },
            PlatformMotion::CircularOrbit {
                center: Vec3::NAN,
                radius: 1.0,
                angular_speed: 1.0,
                phase: 0.0,
            },
        ];
        for m in bad {
            assert!(m.validate().is_err(), "{m:?}");
        }
    }

    #[test]
    fn all_default_platforms_are_finite_and_valid() {
        let mut reg = MovingPlatformRegistry::mega_island_defaults();
        assert!(reg.platforms.len() >= 6);
        reg.validate().unwrap();
        for id in [
            "city_garage_turntable",
            "glacier_alpine_sky_gondola",
            "harbor_ferry_barge",
            "meadows_windmill_rotor_west",
            "sky_citadel_cloud_stone_a",
            "cavern_lift",
        ] {
            assert!(reg.get(id).is_some(), "missing {id}");
        }
        for i in 0..600 {
            reg.step_all(i as f32 * 0.5, 0.5);
            reg.validate().unwrap();
        }
        assert!(
            reg.get("city_garage_turntable")
                .unwrap()
                .motion
                .is_rideable_deck()
        );
        assert!(
            !reg.get("meadows_windmill_rotor_west")
                .unwrap()
                .motion
                .is_rideable_deck()
        );
    }

    #[test]
    fn wrap_angle_stays_in_range() {
        for a in [-10.0_f32, -PI, 0.0, PI, 7.5, 100.0] {
            let w = wrap_angle(a);
            assert!((-PI..=PI).contains(&w));
            assert!(((a - w) / TAU - ((a - w) / TAU).round()).abs() < 1e-3);
        }
    }
}
