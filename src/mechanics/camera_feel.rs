//! Upgraded chase-camera solver: drift-aware framing, rail-chain/boost rush,
//! pre-touchdown landing preview, wall-clearance pull-in and terrain clearance.
//!
//! Pure, deterministic math over [`HoverKinematics`] + [`MachineSpec`] that
//! produces the same [`CameraRigOutput`] as the basic rig in
//! [`crate::mechanics::juice`], so systems can swap between the two freely.
//! No OS APIs: identical on native and `wasm32`, covered by headless tests.

use bevy::prelude::*;

use crate::config::MachineSpec;
use crate::mechanics::juice::{BASE_FOV_DEG, CameraRigOutput, MAX_FOV_DEG};
use crate::mechanics::wall_collision::{CAMERA_MIN_SURFACE_CLEARANCE, WorldCollisionMap};
use crate::physics::HoverKinematics;

// ---------------------------------------------------------------------------
// Tunables
// ---------------------------------------------------------------------------

const BASE_CHASE_DISTANCE: f32 = 8.2;
const BASE_CHASE_HEIGHT: f32 = 3.65;
const BOOST_PULLBACK: f32 = 1.7;
const SPEED_PULLBACK: f32 = 0.45;
const CHARGE_TIGHTEN: f32 = 1.15;
const DRIFT_PULLBACK: f32 = 0.35;
const RAIL_CHAIN_PULLBACK: f32 = 1.1;
const LATERAL_PER_ROLL: f32 = 2.4;
const LOOK_AHEAD: f32 = 5.5;
const LOOK_HEIGHT: f32 = 0.6;

/// Share of the velocity direction in the drift framing heading.
const DRIFT_VELOCITY_WEIGHT: f32 = 0.65;
/// Share of the nose direction in the drift framing heading.
const DRIFT_NOSE_WEIGHT: f32 = 0.35;
const DRIFT_MIN_INTENSITY: f32 = 0.02;
const DRIFT_MIN_SPEED: f32 = 0.5;
const HEADING_RATE: f32 = 5.65;

/// Airborne time-to-ground (seconds) below which the landing preview engages.
pub const LANDING_PREVIEW_WINDOW_SECS: f32 = 1.35;
/// Extra camera height at full landing preview.
pub const LANDING_PREVIEW_LIFT: f32 = 1.6;
/// Look-point drop at full landing preview.
pub const LANDING_PREVIEW_LOOK_DIP: f32 = 1.4;
/// Seconds over which the landing preview ramps from zero to full.
const LANDING_PREVIEW_RAMP_SECS: f32 = 0.6;

/// FOV rush contributed by simply being on a rail.
const GRIND_RUSH: f32 = 0.6;
/// Rail-chain count at which the chain bonus reaches ~63 %.
const RAIL_CHAIN_SCALE: f32 = 4.0;

/// Clearance margin (camera sphere radius) kept between the eye and world
/// colliders along the whole pivot → eye ray.
pub const WALL_CLEARANCE_MARGIN: f32 = 1.4;
/// Hard minimum distance between the final (smoothed) eye and any collider:
/// enforced instantly, even while the smoothed pull-in is still catching up.
pub const CAMERA_HARD_CLEARANCE: f32 = CAMERA_MIN_SURFACE_CLEARANCE;
/// The eye never dips below `ground(eye) + CAMERA_GROUND_CLEARANCE`.
pub const CAMERA_GROUND_CLEARANCE: f32 = 1.6;
/// Exponential rate of pulling the camera in toward the machine on a wall hit.
pub const WALL_PULL_IN_RATE: f32 = 18.0;
/// Exponential rate of easing back out once the line of sight clears.
pub const WALL_PULL_BACK_RATE: f32 = 5.0;
/// Height of the clearance ray pivot above the machine origin.
const PIVOT_HEIGHT: f32 = 1.2;

const MAX_SHAKE_AMPLITUDE: f32 = 0.32;
const SHAKE_DECAY_PER_SEC: f32 = 2.2;
const MAX_DT: f32 = 0.1;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// Frame-rate independent exponential smoothing factor.
fn smooth_factor(rate: f32, dt: f32) -> f32 {
    1.0 - (-rate * dt.max(0.0)).exp()
}

fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

fn finite_vec3_or(v: Vec3, fallback: Vec3) -> Vec3 {
    if v.is_finite() { v } else { fallback }
}

fn smoothstep(t: f32) -> f32 {
    let t = t.clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn speed_over_cruise(kin: &HoverKinematics, spec: &MachineSpec) -> f32 {
    let span = (spec.max_speed - spec.cruise_speed).max(0.001);
    let t = (finite_or(kin.forward_speed, 0.0) - spec.cruise_speed) / span;
    finite_or(t, 0.0).clamp(0.0, 1.0)
}

/// Unit XZ nose direction (`x`, `z`) of the machine; `-Z` when yaw is invalid.
fn nose_dir_xz(kin: &HoverKinematics) -> Vec2 {
    let yaw = finite_or(kin.yaw, 0.0);
    Vec2::new(-yaw.sin(), -yaw.cos())
        .try_normalize()
        .unwrap_or(Vec2::new(0.0, -1.0))
}

/// Smooth rail-chain excitement in `[0, 1)`.
fn rail_chain_factor(chain: u32) -> f32 {
    1.0 - (-(chain as f32) / RAIL_CHAIN_SCALE).exp()
}

/// Landing preview weight in `[0, 1]` (0 when grounded or far from ground).
pub fn landing_preview_weight(grounded: bool, time_to_ground_secs: f32) -> f32 {
    if grounded || !time_to_ground_secs.is_finite() || time_to_ground_secs < 0.0 {
        return 0.0;
    }
    if time_to_ground_secs >= LANDING_PREVIEW_WINDOW_SECS {
        return 0.0;
    }
    smoothstep((LANDING_PREVIEW_WINDOW_SECS - time_to_ground_secs) / LANDING_PREVIEW_RAMP_SECS)
}

/// Framing heading the camera should settle on for this frame.
///
/// Straight driving tracks the nose. While drifting it blends toward
/// `65% velocity + 35% nose`, weighted by drift intensity, so the camera
/// swings into the apex and shows off the sideways slide.
pub fn drift_framing_heading(nose: Vec2, velocity_xz: Vec2, drift_intensity: f32) -> Vec2 {
    let nose = nose.try_normalize().unwrap_or(Vec2::new(0.0, -1.0));
    let drift = finite_or(drift_intensity, 0.0).clamp(0.0, 1.0);
    let vel = if velocity_xz.is_finite() {
        velocity_xz
    } else {
        Vec2::ZERO
    };
    if drift < DRIFT_MIN_INTENSITY || vel.length() < DRIFT_MIN_SPEED {
        return nose;
    }
    let vel_dir = vel.normalize();
    let drift_dir = (vel_dir * DRIFT_VELOCITY_WEIGHT + nose * DRIFT_NOSE_WEIGHT)
        .try_normalize()
        .unwrap_or(nose);
    nose.lerp(drift_dir, drift).try_normalize().unwrap_or(nose)
}

// ---------------------------------------------------------------------------
// Inputs & state
// ---------------------------------------------------------------------------

/// Per-frame gameplay context the enhanced camera reacts to.
#[derive(Debug, Clone, Copy, Default)]
pub struct CameraFeelInputs {
    /// World-space horizontal velocity (`x`, `z`).
    pub velocity_xz: Vec2,
    /// Angle between nose and velocity (radians, signed).
    pub slip_angle_rad: f32,
    /// Drift strength in `[0, 1]`.
    pub drift_intensity: f32,
    pub is_grinding: bool,
    /// Number of consecutive rails chained.
    pub rail_chain: u32,
    /// Predicted seconds until touchdown while airborne.
    pub time_to_ground_secs: f32,
    /// Landing alignment quality in `[0, 1]` (1 = parallel to the slope).
    pub alignment_quality: f32,
    /// One-shot screen-shake trauma impulse for this frame.
    pub extra_shake_trauma: f32,
}

/// Smoothed state of the upgraded chase camera.
#[derive(Component, Debug, Clone)]
pub struct EnhancedCameraState {
    pub base_fov_deg: f32,
    pub max_fov_deg: f32,
    pub fov_deg: f32,
    pub distance: f32,
    pub height: f32,
    pub lateral: f32,
    pub look_height: f32,
    /// Smoothed unit framing heading in XZ (`x`, `z`).
    pub smoothed_heading_xz: Vec2,
    /// Fraction `[0, 1]` the eye is pulled from its follow spot toward the pivot.
    pub wall_pull_alpha: f32,
    /// Screen-shake trauma in `[0, 1]`; amplitude scales with trauma².
    pub shake_trauma: f32,
    /// Collision-resolved eye position (before screen shake).
    pub eye: Vec3,
    elapsed: f32,
    initialized: bool,
    /// Smoothed eye before wall clearance is applied.
    follow_eye: Vec3,
}

impl Default for EnhancedCameraState {
    fn default() -> Self {
        Self {
            base_fov_deg: BASE_FOV_DEG,
            max_fov_deg: MAX_FOV_DEG,
            fov_deg: BASE_FOV_DEG,
            distance: BASE_CHASE_DISTANCE,
            height: BASE_CHASE_HEIGHT,
            lateral: 0.0,
            look_height: LOOK_HEIGHT,
            smoothed_heading_xz: Vec2::new(0.0, -1.0),
            wall_pull_alpha: 0.0,
            shake_trauma: 0.0,
            eye: Vec3::ZERO,
            elapsed: 0.0,
            initialized: false,
            follow_eye: Vec3::ZERO,
        }
    }
}

impl EnhancedCameraState {
    pub fn new() -> Self {
        Self::default()
    }

    /// Whether the next `step` will snap instead of smoothing.
    pub fn is_initialized(&self) -> bool {
        self.initialized
    }

    /// Clears all smoothing so the next step snaps (respawn / teleport / machine swap).
    /// FOV limits are preserved.
    pub fn reset(&mut self) {
        let (base, max) = (self.base_fov_deg, self.max_fov_deg);
        *self = Self {
            base_fov_deg: base,
            max_fov_deg: max,
            fov_deg: base,
            ..Self::default()
        };
    }

    /// Adds screen-shake trauma (clamped to `[0, 1]`).
    pub fn add_shake(&mut self, trauma: f32) {
        let trauma = finite_or(trauma, 0.0).max(0.0);
        self.shake_trauma = (finite_or(self.shake_trauma, 0.0) + trauma).clamp(0.0, 1.0);
    }

    /// Advances the camera by `dt` seconds, resolving wall clearance against
    /// `collision_map` when provided.
    pub fn step(
        &mut self,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        inputs: CameraFeelInputs,
        collision_map: Option<&WorldCollisionMap>,
        dt: f32,
    ) -> CameraRigOutput {
        self.step_in_world(kin, spec, inputs, collision_map, None, dt)
    }

    /// [`Self::step`] plus terrain clearance: `ground_height(eye)` returns the
    /// surface height under the eye (altitude-aware samplers may use `eye.y`),
    /// and the eye is kept at least [`CAMERA_GROUND_CLEARANCE`] above it.
    pub fn step_in_world(
        &mut self,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        inputs: CameraFeelInputs,
        collision_map: Option<&WorldCollisionMap>,
        ground_height: Option<&dyn Fn(Vec3) -> f32>,
        dt: f32,
    ) -> CameraRigOutput {
        match collision_map {
            Some(map) => {
                let clearance = |target: Vec3, desired: Vec3, margin: f32| {
                    map.raycast_camera_clearance(target, desired, margin)
                };
                self.step_with_clearance_and_ground(
                    kin,
                    spec,
                    inputs,
                    Some(&clearance),
                    ground_height,
                    dt,
                )
            }
            None => self.step_with_clearance_and_ground(kin, spec, inputs, None, ground_height, dt),
        }
    }

    /// Same as [`Self::step`], but with any clearance function
    /// `(pivot, desired_eye, margin) -> cleared_eye`. Useful for tests and
    /// alternative collision backends.
    pub fn step_with_clearance(
        &mut self,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        inputs: CameraFeelInputs,
        clearance: Option<&dyn Fn(Vec3, Vec3, f32) -> Vec3>,
        dt: f32,
    ) -> CameraRigOutput {
        self.step_with_clearance_and_ground(kin, spec, inputs, clearance, None, dt)
    }

    /// Core solver: [`Self::step_with_clearance`] plus an optional terrain
    /// sampler (see [`Self::step_in_world`]).
    pub fn step_with_clearance_and_ground(
        &mut self,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        inputs: CameraFeelInputs,
        clearance: Option<&dyn Fn(Vec3, Vec3, f32) -> Vec3>,
        ground_height: Option<&dyn Fn(Vec3) -> f32>,
        dt: f32,
    ) -> CameraRigOutput {
        let dt = finite_or(dt, 0.0).clamp(0.0, MAX_DT);
        self.elapsed = finite_or(self.elapsed + dt, 0.0) % 10_000.0;

        // Recover from any corrupted state before doing math with it.
        if !self.state_is_finite() {
            self.reset();
        }

        let position = finite_vec3_or(kin.position, self.fallback_position());
        let boost = finite_or(kin.boost_flash, 0.0).clamp(0.0, 1.0);
        let charge = finite_or(kin.charge, 0.0).clamp(0.0, 1.0);
        let pitch = finite_or(kin.pitch, 0.0).clamp(-1.5, 1.5);
        let roll = finite_or(kin.roll, 0.0).clamp(-1.5, 1.5);
        let drift = finite_or(inputs.drift_intensity, 0.0).clamp(0.0, 1.0);

        self.add_shake(inputs.extra_shake_trauma);

        // --- Framing heading (drift-aware).
        let nose = nose_dir_xz(kin);
        let heading_target = drift_framing_heading(nose, inputs.velocity_xz, drift);

        // --- Scalar targets.
        let speed_t = speed_over_cruise(kin, spec);
        let chain_t = rail_chain_factor(inputs.rail_chain);
        let grind_rush = if inputs.is_grinding {
            GRIND_RUSH + (1.0 - GRIND_RUSH) * chain_t
        } else {
            // A chain that just ended keeps a little of its buzz.
            0.35 * chain_t
        };
        let rush = speed_t.max(boost).max(grind_rush).clamp(0.0, 1.0);
        let target_fov = self.base_fov_deg + (self.max_fov_deg - self.base_fov_deg) * rush;

        let target_distance = BASE_CHASE_DISTANCE
            + BOOST_PULLBACK * boost
            + SPEED_PULLBACK * speed_t
            + RAIL_CHAIN_PULLBACK * chain_t
            + DRIFT_PULLBACK * drift
            - CHARGE_TIGHTEN * charge;

        let preview = landing_preview_weight(
            kin.grounded || inputs.is_grinding,
            inputs.time_to_ground_secs,
        );
        let (mut target_height, mut target_look) = if kin.grounded {
            (BASE_CHASE_HEIGHT - 0.4 * charge, LOOK_HEIGHT)
        } else {
            let dive = (-pitch).max(0.0);
            let climb = pitch.max(0.0);
            (
                BASE_CHASE_HEIGHT + 1.2 + dive * 5.0 - climb * 1.5,
                LOOK_HEIGHT + climb * 6.0 - dive * 3.0,
            )
        };
        // Landing preview: lift the eye and drop the look point so the slope
        // under the machine is in frame before touchdown. Poor alignment leans
        // into it a little more so the player can see what to correct.
        let align = finite_or(inputs.alignment_quality, 1.0).clamp(0.0, 1.0);
        let preview_gain = preview * (1.0 + 0.15 * (1.0 - align));
        target_height += LANDING_PREVIEW_LIFT * preview_gain;
        target_look -= LANDING_PREVIEW_LOOK_DIP * preview_gain;

        // Lateral: roll lean plus a touch of slide toward the outside of the drift.
        let slip = finite_or(inputs.slip_angle_rad, 0.0).clamp(-1.2, 1.2);
        let target_lateral = roll * LATERAL_PER_ROLL + slip.sin() * 1.2 * drift;

        // --- Smooth toward targets (snap on first frame).
        if self.initialized {
            // Interpolate the angle so even a 180-degree reversal can turn the rig.
            let turn = self.smoothed_heading_xz.angle_to(heading_target);
            let rotation = Vec2::from_angle(turn * smooth_factor(HEADING_RATE, dt));
            self.smoothed_heading_xz = rotation
                .rotate(self.smoothed_heading_xz)
                .try_normalize()
                .unwrap_or(heading_target);
            // Open quickly on the first kick, then return gently to cruise.
            let rate = if target_fov > self.fov_deg { 10.0 } else { 3.8 };
            self.fov_deg += (target_fov - self.fov_deg) * smooth_factor(rate, dt);
            self.distance += (target_distance - self.distance) * smooth_factor(3.5, dt);
            self.height += (target_height - self.height) * smooth_factor(3.0, dt);
            self.look_height += (target_look - self.look_height) * smooth_factor(3.0, dt);
            self.lateral += (target_lateral - self.lateral) * smooth_factor(4.0, dt);
        } else {
            self.smoothed_heading_xz = heading_target;
            self.fov_deg = target_fov;
            self.distance = target_distance;
            self.height = target_height;
            self.look_height = target_look;
            self.lateral = target_lateral;
        }
        self.fov_deg = self.fov_deg.clamp(self.base_fov_deg, self.max_fov_deg);

        // --- Compose follow pose.
        let forward = Vec3::new(self.smoothed_heading_xz.x, 0.0, self.smoothed_heading_xz.y);
        let right = forward.cross(Vec3::Y).normalize_or_zero();
        let desired_eye =
            position - forward * self.distance + Vec3::Y * self.height + right * self.lateral;

        // Heading and boom length are already damped. Filtering world XZ again
        // adds speed-dependent lag and makes the camera swing wide on turns.
        let mut eye = desired_eye;
        if self.initialized {
            eye.y = self
                .follow_eye
                .y
                .lerp(desired_eye.y, smooth_factor(7.5, dt))
                .max(desired_eye.y - 1.25);
        }
        // A crest between the machine and a perfectly valid eye can still
        // completely hide the rider. Shorten the boom on the near side.
        let pivot = position + Vec3::Y * PIVOT_HEIGHT;
        if let Some(ground) = ground_height {
            // Preserve the boom on downhill runs. Tilt toward the descent
            // first and reserve shortening for an actual intervening ridge.
            let rear = ground(eye);
            if kin.grounded && rear.is_finite() && rear - position.y < 15. {
                eye.y = eye.y.max(rear + 3.1);
            }
            for i in 1..8 {
                let p = pivot.lerp(eye, i as f32 / 8.0);
                if p.y < ground(p) + 0.45 {
                    eye = pivot.lerp(eye, (i - 1) as f32 / 8.0);
                    break;
                }
            }
        }
        self.follow_eye = eye;

        // --- Wall clearance: fast pull-in, gentle ease-back.
        let target_alpha = match clearance {
            Some(f) => {
                let cleared = finite_vec3_or(
                    f(pivot, self.follow_eye, WALL_CLEARANCE_MARGIN),
                    self.follow_eye,
                );
                let full = (self.follow_eye - pivot).length();
                if full > 1e-4 {
                    (1.0 - (cleared - pivot).length() / full).clamp(0.0, 1.0)
                } else {
                    0.0
                }
            }
            None => 0.0,
        };
        if self.initialized {
            let rate = if target_alpha > self.wall_pull_alpha {
                WALL_PULL_IN_RATE
            } else {
                WALL_PULL_BACK_RATE
            };
            self.wall_pull_alpha += (target_alpha - self.wall_pull_alpha) * smooth_factor(rate, dt);
        } else {
            self.wall_pull_alpha = target_alpha;
        }
        self.wall_pull_alpha = finite_or(self.wall_pull_alpha, 0.0).clamp(0.0, 1.0);
        let mut eye = self.follow_eye.lerp(pivot, self.wall_pull_alpha);

        // --- Hard guarantees on the final eye: above the terrain / hill skirt
        // under it, and never inside (or within CAMERA_HARD_CLEARANCE of) a
        // collider — even while the smoothed pull-in above is still lagging.
        let lift_above_ground = |p: Vec3| -> Vec3 {
            match ground_height {
                Some(g) => {
                    let floor = finite_or(g(p), f32::NEG_INFINITY) + CAMERA_GROUND_CLEARANCE;
                    if p.y < floor { p.with_y(floor) } else { p }
                }
                None => p,
            }
        };
        eye = lift_above_ground(eye);
        if let Some(f) = clearance {
            let safe = finite_vec3_or(f(pivot, eye, CAMERA_HARD_CLEARANCE), eye);
            if (safe - pivot).length_squared() + 1e-6 < (eye - pivot).length_squared() {
                // Snap in to the hard limit and let the smoothed alpha ease back
                // out from there (no pop on the way out).
                let full = (self.follow_eye - pivot).length();
                if full > 1e-4 {
                    let hard_alpha = (1.0 - (safe - pivot).length() / full).clamp(0.0, 1.0);
                    self.wall_pull_alpha = self.wall_pull_alpha.max(hard_alpha);
                }
                eye = lift_above_ground(safe);
            }
        }
        // When pinned against a surface, crane up instead of burying the
        // lens in the rider's head. Recheck the raised ray under overhangs.
        let room = eye.xz().distance(position.xz());
        let tight = smoothstep((5.5 - room) / 4.5);
        if tight > 0.0 {
            let raised = eye.with_y(eye.y.max(position.y + 4.8 * tight));
            eye = if let Some(f) = clearance {
                lift_above_ground(finite_vec3_or(f(pivot, raised, CAMERA_HARD_CLEARANCE), eye))
            } else {
                raised
            };
        }
        self.eye = eye;

        // --- Screen shake (deterministic, trauma² falloff).
        let amp = self.shake_trauma * self.shake_trauma * MAX_SHAKE_AMPLITUDE * (1.0 - tight);
        let t = self.elapsed;
        let shake_offset = if amp > 0.0 {
            right * ((t * 41.0).sin() * amp) + Vec3::Y * ((t * 57.0 + 1.3).sin() * amp * 0.7)
        } else {
            Vec3::ZERO
        };
        self.shake_trauma = (self.shake_trauma - SHAKE_DECAY_PER_SEC * dt).max(0.0);
        self.initialized = true;

        let descent = (eye.y - position.y - self.height).clamp(0., 12.) * (1. - tight);
        let target = position
            + forward * LOOK_AHEAD.lerp(0.85, tight)
            + Vec3::Y * (self.look_height - 0.41 * descent);
        let out = CameraRigOutput {
            eye: self.eye + shake_offset,
            target,
            fov_deg: self.fov_deg,
            shake_offset,
        };
        if out.eye.is_finite() && out.target.is_finite() && out.fov_deg.is_finite() {
            out
        } else {
            self.safe_output(position)
        }
    }

    fn state_is_finite(&self) -> bool {
        [
            self.fov_deg,
            self.distance,
            self.height,
            self.lateral,
            self.look_height,
            self.wall_pull_alpha,
            self.shake_trauma,
            self.elapsed,
        ]
        .iter()
        .all(|v| v.is_finite())
            && self.smoothed_heading_xz.is_finite()
            && self.eye.is_finite()
            && self.follow_eye.is_finite()
    }

    fn fallback_position(&self) -> Vec3 {
        if self.initialized && self.eye.is_finite() {
            self.eye
        } else {
            Vec3::ZERO
        }
    }

    fn safe_output(&mut self, position: Vec3) -> CameraRigOutput {
        self.reset();
        let position = finite_vec3_or(position, Vec3::ZERO);
        let eye = position + Vec3::new(0.0, BASE_CHASE_HEIGHT, BASE_CHASE_DISTANCE);
        CameraRigOutput {
            eye,
            target: position + Vec3::Y * LOOK_HEIGHT,
            fov_deg: self.base_fov_deg,
            shake_offset: Vec3::ZERO,
        }
    }
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;

    const DT: f32 = 1.0 / 60.0;

    fn setup() -> (MachineSpec, HoverKinematics) {
        let data = GameData::load_embedded();
        let spec = data.active_machine().clone();
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);
        kin.forward_speed = spec.cruise_speed;
        (spec, kin)
    }

    fn cruise_inputs(kin: &HoverKinematics) -> CameraFeelInputs {
        let f = kin.forward_xz();
        CameraFeelInputs {
            velocity_xz: Vec2::new(f.x, f.z) * kin.forward_speed,
            time_to_ground_secs: f32::INFINITY,
            alignment_quality: 1.0,
            ..Default::default()
        }
    }

    fn run(
        cam: &mut EnhancedCameraState,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        inputs: CameraFeelInputs,
        frames: usize,
    ) -> CameraRigOutput {
        let mut out = cam.step(kin, spec, inputs, None, DT);
        for _ in 0..frames {
            out = cam.step(kin, spec, inputs, None, DT);
        }
        out
    }

    /// Axis-aligned solid box; clearance clips the ray pivot→eye at the box
    /// entry point minus `margin`.
    fn box_clearance(min: Vec3, max: Vec3) -> impl Fn(Vec3, Vec3, f32) -> Vec3 {
        move |from: Vec3, to: Vec3, margin: f32| {
            let d = to - from;
            let len = d.length();
            if len < 1e-5 {
                return to;
            }
            let dir = d / len;
            let (mut t0, mut t1) = (0.0f32, len);
            for i in 0..3 {
                let (o, v, lo, hi) = (from[i], dir[i], min[i], max[i]);
                if v.abs() < 1e-8 {
                    if o < lo || o > hi {
                        return to;
                    }
                } else {
                    let (mut a, mut b) = ((lo - o) / v, (hi - o) / v);
                    if a > b {
                        std::mem::swap(&mut a, &mut b);
                    }
                    t0 = t0.max(a);
                    t1 = t1.min(b);
                    if t0 > t1 {
                        return to;
                    }
                }
            }
            from + dir * (t0 - margin).max(0.0)
        }
    }

    fn inside_box(p: Vec3, min: Vec3, max: Vec3) -> bool {
        p.cmpge(min).all() && p.cmple(max).all()
    }

    #[test]
    fn straight_cruise_tracks_behind_nose() {
        let (spec, kin) = setup();
        let mut cam = EnhancedCameraState::new();
        let out = run(&mut cam, &kin, &spec, cruise_inputs(&kin), 120);
        let fwd = kin.forward_xz();
        let to_eye = (out.eye - kin.position).with_y(0.0).normalize();
        assert!(to_eye.dot(-fwd) > 0.99, "eye not behind nose: {to_eye:?}");
        assert!(out.eye.y > kin.position.y);
        assert!((out.target - kin.position).dot(fwd) > 0.0);
        let h = cam.smoothed_heading_xz;
        assert!(Vec2::new(fwd.x, fwd.z).dot(h) > 0.999);
    }

    #[test]
    fn moving_cruise_keeps_the_same_framing_across_frame_rates() {
        for fps in [30, 60, 144] {
            let (spec, mut kin) = setup();
            let mut cam = EnhancedCameraState::new();
            let dt = 1.0 / fps as f32;
            for _ in 0..fps {
                kin.position += kin.forward_xz() * kin.forward_speed * dt;
                let out = cam.step(&kin, &spec, cruise_inputs(&kin), None, dt);
                let distance = (out.eye - kin.position).with_y(0.0).length();
                assert!((distance - BASE_CHASE_DISTANCE).abs() < 0.001);
            }
        }
    }

    #[test]
    fn camera_recovers_from_an_about_face() {
        let (spec, mut kin) = setup();
        let mut cam = EnhancedCameraState::new();
        run(&mut cam, &kin, &spec, cruise_inputs(&kin), 1);
        kin.yaw = std::f32::consts::PI;
        let out = run(&mut cam, &kin, &spec, cruise_inputs(&kin), 60);
        assert!((out.eye - kin.position).dot(kin.forward_xz()) < -0.99 * cam.distance);
    }

    #[test]
    fn drifting_blends_heading_toward_velocity() {
        let (spec, kin) = setup();
        let nose = Vec2::new(0.0, -1.0);
        // Slide off to +X at 50° slip.
        let vel = Vec2::new(50f32.to_radians().sin(), -50f32.to_radians().cos()) * 30.0;
        let mut inputs = cruise_inputs(&kin);
        inputs.velocity_xz = vel;
        inputs.drift_intensity = 1.0;
        inputs.slip_angle_rad = 50f32.to_radians();
        let mut cam = EnhancedCameraState::new();
        run(&mut cam, &kin, &spec, inputs, 180);
        let h = cam.smoothed_heading_xz;
        let expected = (vel.normalize() * 0.65 + nose * 0.35).normalize();
        assert!(
            h.dot(expected) > 0.999,
            "heading {h:?} expected {expected:?}"
        );
        assert!(h.x > 0.2, "camera should swing toward the slide: {h:?}");
    }

    #[test]
    fn drift_heading_is_nose_without_drift() {
        let nose = Vec2::new(0.0, -1.0);
        let h = drift_framing_heading(nose, Vec2::new(20.0, 0.0), 0.0);
        assert!(h.dot(nose) > 0.9999);
        let h_slow = drift_framing_heading(nose, Vec2::new(0.1, 0.0), 1.0);
        assert!(h_slow.dot(nose) > 0.9999);
    }

    #[test]
    fn drift_heading_swing_is_smooth_not_snapped() {
        let (spec, kin) = setup();
        let mut cam = EnhancedCameraState::new();
        run(&mut cam, &kin, &spec, cruise_inputs(&kin), 30);
        let before = cam.smoothed_heading_xz;
        let mut inputs = cruise_inputs(&kin);
        inputs.velocity_xz = Vec2::new(30.0, 0.0);
        inputs.drift_intensity = 1.0;
        cam.step(&kin, &spec, inputs, None, DT);
        let after = cam.smoothed_heading_xz;
        let turned = before.angle_to(after).abs();
        assert!(turned > 0.0 && turned < 0.1, "turned {turned}");
    }

    #[test]
    fn airborne_pre_touchdown_lowers_look_point() {
        let (spec, mut kin) = setup();
        kin.grounded = false;
        kin.position.y = 20.0;
        let mut far = cruise_inputs(&kin);
        far.time_to_ground_secs = 3.0;
        let mut near = far;
        near.time_to_ground_secs = 0.3;

        let mut cam_far = EnhancedCameraState::new();
        let out_far = run(&mut cam_far, &kin, &spec, far, 180);
        let mut cam_near = EnhancedCameraState::new();
        let out_near = run(&mut cam_near, &kin, &spec, near, 180);

        assert!(
            out_near.target.y < out_far.target.y - 1.0,
            "look {} vs {}",
            out_near.target.y,
            out_far.target.y
        );
        assert!(out_near.eye.y > out_far.eye.y + 1.0);
        assert!((cam_near.height - cam_far.height - LANDING_PREVIEW_LIFT).abs() < 0.1);
    }

    #[test]
    fn landing_preview_weight_window() {
        assert_eq!(landing_preview_weight(true, 0.2), 0.0);
        assert_eq!(landing_preview_weight(false, 2.0), 0.0);
        assert_eq!(landing_preview_weight(false, f32::NAN), 0.0);
        assert_eq!(landing_preview_weight(false, 0.1), 1.0);
        let mid = landing_preview_weight(false, 1.1);
        assert!(mid > 0.0 && mid < 1.0);
        assert!(landing_preview_weight(false, 1.0) > landing_preview_weight(false, 1.3));
    }

    #[test]
    fn wall_map_pulls_camera_out_of_building() {
        let (spec, kin) = setup();
        // A building directly behind the machine, where the chase eye would sit.
        let min = Vec3::new(-6.0, -1.0, 6.0);
        let max = Vec3::new(6.0, 30.0, 20.0);
        let clear = box_clearance(min, max);
        let mut cam = EnhancedCameraState::new();
        let mut out = cam.step(&kin, &spec, cruise_inputs(&kin), None, DT);
        assert!(inside_box(out.eye, min, max), "test setup: eye should clip");
        for _ in 0..60 {
            out = cam.step_with_clearance(&kin, &spec, cruise_inputs(&kin), Some(&clear), DT);
        }
        assert!(
            !inside_box(out.eye, min, max),
            "eye still inside: {:?}",
            out.eye
        );
        assert!(
            out.eye.z <= min.z - 0.5,
            "margin not respected: {:?}",
            out.eye
        );
        assert!(cam.wall_pull_alpha > 0.0);
    }

    /// Racer boosted straight into a solid hill-skirt cylinder with the chase
    /// camera behind it: the eye must sit in front of the hill, clear of it.
    #[test]
    fn camera_pulls_in_front_of_a_hugged_hill_collider() {
        use crate::mechanics::wall_collision::{ObstacleShape, WorldObstacle};
        let (spec, mut kin) = setup();
        // Hill behind the racer (the racer faces -Z, so the chase eye is at +Z).
        let hill_center = Vec2::new(0.0, 22.0);
        let hill_radius = 20.0;
        let hill = ObstacleShape::Cylinder {
            center_xz: hill_center,
            radius: hill_radius,
            y_min: -10.0,
            y_max: 60.0,
        };
        let map = WorldCollisionMap::from_obstacles(vec![WorldObstacle {
            id: "hill_skirt".into(),
            shape: hill,
            bounciness: 0.3,
            wall_slide_grip: 0.3,
        }]);
        // Pushed right up against the hill (racer collision radius ≈ 1.35 m).
        kin.position = Vec3::new(0.0, spec.hover_height, 2.0 - 1.35);
        kin.forward_speed = 65.0;
        let distance_to_hill = |p: Vec3| {
            let dxz = (Vec2::new(p.x, p.z).distance(hill_center) - hill_radius).max(0.0);
            let dy = (-10.0 - p.y).max(p.y - 60.0).max(0.0);
            dxz.hypot(dy)
        };
        let mut inputs = cruise_inputs(&kin);
        inputs.velocity_xz = Vec2::new(0.0, -65.0);
        let mut cam = EnhancedCameraState::new();
        for frame in 0..90 {
            let out = cam.step(&kin, &spec, inputs, Some(&map), DT);
            let d = distance_to_hill(out.eye - out.shake_offset);
            assert!(
                d >= 1.0 - 1e-3,
                "frame {frame}: eye {d} m from hill {:?}",
                out.eye
            );
            assert!(out.eye.z < 2.0, "eye inside the hill: {:?}", out.eye);
        }
    }

    /// The chase eye never dips under sloped terrain / a hill skirt.
    #[test]
    fn camera_stays_above_sloped_ground() {
        let (spec, mut kin) = setup();
        kin.position = Vec3::new(0.0, spec.hover_height, 0.0);
        // Steep hillside rising behind the racer (+Z): 1.2 m per metre.
        let ground = |p: Vec3| (p.z * 1.2).max(0.0);
        let mut cam = EnhancedCameraState::new();
        for _ in 0..90 {
            let out = cam.step_in_world(&kin, &spec, cruise_inputs(&kin), None, Some(&ground), DT);
            let eye = out.eye - out.shake_offset;
            assert!(
                eye.y >= ground(eye) + CAMERA_GROUND_CLEARANCE - 1e-3,
                "eye {eye:?} below ground {}",
                ground(eye)
            );
        }
        // NaN ground samples are ignored safely.
        let nan_ground = |_: Vec3| f32::NAN;
        let out = cam.step_in_world(
            &kin,
            &spec,
            cruise_inputs(&kin),
            None,
            Some(&nan_ground),
            DT,
        );
        assert!(out.eye.is_finite());
    }

    #[test]
    fn crests_between_eye_and_rider_do_not_block_the_view() {
        let (spec, kin) = setup();
        let ridge = |p: Vec3| if (3.5..5.5).contains(&p.z) { 12.0 } else { 0.0 };
        let mut cam = EnhancedCameraState::new();
        let out = cam.step_in_world(&kin, &spec, cruise_inputs(&kin), None, Some(&ridge), DT);
        assert!(out.eye.z < 3.5 && out.eye.y > kin.position.y + 2.0);
        assert!(out.transform().is_finite());
    }

    #[test]
    fn a_close_wall_keeps_the_rider_in_frame() {
        let (spec, kin) = setup();
        let clear = box_clearance(Vec3::new(-8., -1., 1.5), Vec3::new(8., 16., 4.));
        let out = EnhancedCameraState::new().step_with_clearance(
            &kin,
            &spec,
            cruise_inputs(&kin),
            Some(&clear),
            DT,
        );
        let view = (out.target - out.eye).normalize();
        assert!(out.eye.distance(kin.position) > 3.0);
        assert!(view.angle_between(kin.position - out.eye) < out.fov_radians() * 0.4);
    }

    #[test]
    fn pull_in_is_faster_than_pull_back() {
        let (spec, kin) = setup();
        let clear = box_clearance(Vec3::new(-6.0, -1.0, 6.0), Vec3::new(6.0, 30.0, 20.0));
        let inputs = cruise_inputs(&kin);
        let mut cam = EnhancedCameraState::new();
        run(&mut cam, &kin, &spec, inputs, 60);
        assert_eq!(cam.wall_pull_alpha, 0.0);

        // Enter alley: measure progress after a few frames.
        for _ in 0..90 {
            cam.step_with_clearance(&kin, &spec, inputs, Some(&clear), DT);
        }
        let settled = cam.wall_pull_alpha;
        assert!(settled > 0.2);
        cam.wall_pull_alpha = 0.0;
        for _ in 0..6 {
            cam.step_with_clearance(&kin, &spec, inputs, Some(&clear), DT);
        }
        let in_progress = cam.wall_pull_alpha / settled;

        // Exit alley from the settled pose.
        cam.wall_pull_alpha = settled;
        for _ in 0..6 {
            cam.step(&kin, &spec, inputs, None, DT);
        }
        let out_progress = 1.0 - cam.wall_pull_alpha / settled;
        assert!(
            in_progress > out_progress * 2.0,
            "in {in_progress} out {out_progress}"
        );
        assert!(out_progress > 0.0, "pull-back must still move");
    }

    #[test]
    fn pull_back_never_snaps_on_alley_exit() {
        let (spec, kin) = setup();
        let clear = box_clearance(Vec3::new(-6.0, -1.0, 6.0), Vec3::new(6.0, 30.0, 20.0));
        let inputs = cruise_inputs(&kin);
        let mut cam = EnhancedCameraState::new();
        let mut prev = cam.step(&kin, &spec, inputs, None, DT).eye;
        for _ in 0..90 {
            prev = cam
                .step_with_clearance(&kin, &spec, inputs, Some(&clear), DT)
                .eye;
        }
        let mut max_jump = 0.0f32;
        for _ in 0..120 {
            let e = cam.step(&kin, &spec, inputs, None, DT).eye;
            max_jump = max_jump.max(e.distance(prev));
            prev = e;
        }
        assert!(max_jump < 0.6, "camera snapped {max_jump} m in one frame");
    }

    #[test]
    fn rail_chain_widens_fov() {
        let (spec, kin) = setup();
        let mut grind = cruise_inputs(&kin);
        grind.is_grinding = true;
        let mut chained = grind;
        chained.rail_chain = 6;

        let base = run(
            &mut EnhancedCameraState::new(),
            &kin,
            &spec,
            cruise_inputs(&kin),
            240,
        );
        let single = run(&mut EnhancedCameraState::new(), &kin, &spec, grind, 240);
        let mut cam_chain = EnhancedCameraState::new();
        let chain = run(&mut cam_chain, &kin, &spec, chained, 240);
        assert!(single.fov_deg > base.fov_deg + 1.0);
        assert!(chain.fov_deg > single.fov_deg + 1.0);
        assert!(chain.fov_deg <= MAX_FOV_DEG + 1e-3);
        let mut cam_single = EnhancedCameraState::new();
        run(&mut cam_single, &kin, &spec, grind, 240);
        assert!(cam_chain.distance > cam_single.distance, "chain pullback");
    }

    #[test]
    fn boost_flash_rushes_fov_and_pulls_back() {
        let (spec, mut kin) = setup();
        let mut cam = EnhancedCameraState::new();
        let calm = run(&mut cam, &kin, &spec, cruise_inputs(&kin), 120);
        let calm_distance = cam.distance;
        kin.boost_flash = 1.0;
        let rush = run(&mut cam, &kin, &spec, cruise_inputs(&kin), 120);
        assert!(rush.fov_deg > calm.fov_deg + 10.0);
        assert!(cam.distance > calm_distance + 1.5);
    }

    #[test]
    fn shake_decays_cleanly_to_zero() {
        let (spec, kin) = setup();
        let mut cam = EnhancedCameraState::new();
        cam.add_shake(5.0);
        assert_eq!(cam.shake_trauma, 1.0);
        let first = cam.step(&kin, &spec, cruise_inputs(&kin), None, DT);
        assert!(first.shake_offset.length() > 0.0 || cam.shake_trauma > 0.0);
        let out = run(&mut cam, &kin, &spec, cruise_inputs(&kin), 60);
        assert_eq!(cam.shake_trauma, 0.0);
        assert_eq!(out.shake_offset, Vec3::ZERO);
        cam.add_shake(-1.0);
        cam.add_shake(f32::NAN);
        assert_eq!(cam.shake_trauma, 0.0);
    }

    #[test]
    fn extra_shake_input_adds_trauma() {
        let (spec, kin) = setup();
        let mut cam = EnhancedCameraState::new();
        let mut inputs = cruise_inputs(&kin);
        inputs.extra_shake_trauma = 0.5;
        cam.step(&kin, &spec, inputs, None, DT);
        assert!(cam.shake_trauma > 0.4);
    }

    #[test]
    fn nan_and_inf_inputs_stay_finite() {
        let (spec, mut kin) = setup();
        let mut cam = EnhancedCameraState::new();
        run(&mut cam, &kin, &spec, cruise_inputs(&kin), 10);
        kin.position = Vec3::new(f32::NAN, 1.0, f32::INFINITY);
        kin.yaw = f32::NAN;
        kin.pitch = f32::INFINITY;
        kin.boost_flash = f32::NAN;
        kin.forward_speed = f32::NEG_INFINITY;
        let bad = CameraFeelInputs {
            velocity_xz: Vec2::new(f32::NAN, f32::INFINITY),
            slip_angle_rad: f32::NAN,
            drift_intensity: f32::INFINITY,
            is_grinding: true,
            rail_chain: u32::MAX,
            time_to_ground_secs: f32::NAN,
            alignment_quality: f32::NAN,
            extra_shake_trauma: f32::INFINITY,
        };
        let nan_clear = |_: Vec3, _: Vec3, _: f32| Vec3::splat(f32::NAN);
        for dt in [DT, f32::NAN, f32::INFINITY, -1.0, 0.0] {
            let out = cam.step_with_clearance(&kin, &spec, bad, Some(&nan_clear), dt);
            assert!(out.eye.is_finite() && out.target.is_finite(), "{out:?}");
            assert!(out.fov_deg.is_finite() && out.shake_offset.is_finite());
        }
        assert!(cam.smoothed_heading_xz.is_finite());
    }

    #[test]
    fn reset_snaps_and_keeps_fov_limits() {
        let (spec, mut kin) = setup();
        let mut cam = EnhancedCameraState {
            base_fov_deg: 55.0,
            max_fov_deg: 80.0,
            ..Default::default()
        };
        run(&mut cam, &kin, &spec, cruise_inputs(&kin), 30);
        kin.position = Vec3::new(500.0, 10.0, -300.0);
        cam.reset();
        assert!(!cam.is_initialized());
        assert_eq!(cam.base_fov_deg, 55.0);
        assert_eq!(cam.max_fov_deg, 80.0);
        let out = cam.step(&kin, &spec, cruise_inputs(&kin), None, DT);
        assert!(
            out.eye.distance(kin.position) < 20.0,
            "should snap after reset"
        );
    }

    #[test]
    fn output_matches_camera_rig_output_contract() {
        let (spec, kin) = setup();
        let mut cam = EnhancedCameraState::new();
        let out = run(&mut cam, &kin, &spec, cruise_inputs(&kin), 30);
        let tf = out.transform();
        assert!(tf.translation.distance(out.eye) < 1e-4);
        assert!((out.fov_radians() - out.fov_deg.to_radians()).abs() < 1e-6);
        assert!(out.fov_deg >= BASE_FOV_DEG - 1e-3 && out.fov_deg <= MAX_FOV_DEG + 1e-3);
    }
}
