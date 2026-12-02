//! Pure-Rust articulated pose algebra for Starstride's procedural animation.
//!
//! Every animated part of a rider or hover machine is described as a
//! [`PartDelta`]: a small local offset/rotation/scale *relative to the part's
//! rest transform*. Deltas can be blended ([`PartDelta::lerp`]), stacked
//! additively ([`PartDelta::add_layer`]), sanitized against NaN/Inf and
//! degenerate scales ([`PartDelta::sanitized`]), and finally applied on top of
//! a rest [`Transform`] ([`PartDelta::apply_to`]).
//!
//! This module has no ECS systems and no OS-only APIs, so it runs identically
//! on native and `wasm32-unknown-unknown` and is fully covered by `cargo test`.

use bevy::prelude::*;
use std::f32::consts::TAU;

/// Smallest scale multiplier any part may ever be given.
pub const MIN_PART_SCALE: f32 = 0.25;
/// Largest scale multiplier any part may ever be given.
pub const MAX_PART_SCALE: f32 = 3.0;
/// Smallest allowed thruster glow scale.
pub const MIN_THRUSTER_SCALE: f32 = 0.6;
/// Largest allowed thruster glow scale.
pub const MAX_THRUSTER_SCALE: f32 = 2.8;

/// Returns `v` when finite, otherwise `fallback`.
#[inline]
fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

/// Component-wise [`finite_or`] for vectors.
#[inline]
fn finite_vec_or(v: Vec3, fallback: Vec3) -> Vec3 {
    Vec3::new(
        finite_or(v.x, fallback.x),
        finite_or(v.y, fallback.y),
        finite_or(v.z, fallback.z),
    )
}

/// Normalises a blend factor: non-finite becomes `0.0`, then clamps to `0..=1`.
#[inline]
fn blend_t(t: f32) -> f32 {
    finite_or(t, 0.0).clamp(0.0, 1.0)
}

/// Scalar linear interpolation.
#[inline]
fn lerp_f32(a: f32, b: f32, t: f32) -> f32 {
    a + (b - a) * t
}

/// Interpolates two angles (radians) along the shortest arc.
#[inline]
fn lerp_angle(a: f32, b: f32, t: f32) -> f32 {
    let diff = (b - a + std::f32::consts::PI).rem_euclid(TAU) - std::f32::consts::PI;
    a + diff * t
}

/// A local offset applied on top of a part's rest transform.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PartDelta {
    /// Local translation offset in metres.
    pub offset: Vec3,
    /// Local XYZ Euler rotation offset in radians (pitch, yaw, roll).
    pub rotation_euler: Vec3,
    /// Multiplicative scale factor (`Vec3::ONE` = unchanged).
    pub scale_mult: Vec3,
}

impl PartDelta {
    /// The do-nothing delta.
    pub const IDENTITY: Self = Self {
        offset: Vec3::ZERO,
        rotation_euler: Vec3::ZERO,
        scale_mult: Vec3::ONE,
    };

    /// Convenience constructor for a pure translation delta.
    pub const fn from_offset(offset: Vec3) -> Self {
        Self {
            offset,
            rotation_euler: Vec3::ZERO,
            scale_mult: Vec3::ONE,
        }
    }

    /// Convenience constructor for a pure rotation delta (XYZ radians).
    pub const fn from_rotation(rotation_euler: Vec3) -> Self {
        Self {
            offset: Vec3::ZERO,
            rotation_euler,
            scale_mult: Vec3::ONE,
        }
    }

    /// Convenience constructor for a pure scale delta.
    pub const fn from_scale(scale_mult: Vec3) -> Self {
        Self {
            offset: Vec3::ZERO,
            rotation_euler: Vec3::ZERO,
            scale_mult,
        }
    }

    /// Linearly blends towards `other`. `t` is clamped to `0..=1`
    /// (non-finite `t` is treated as `0`).
    pub fn lerp(self, other: Self, t: f32) -> Self {
        let t = blend_t(t);
        Self {
            offset: self.offset.lerp(other.offset, t),
            rotation_euler: self.rotation_euler.lerp(other.rotation_euler, t),
            scale_mult: self.scale_mult.lerp(other.scale_mult, t),
        }
    }

    /// Stacks `layer` on top of `self` with the given `weight`.
    ///
    /// Offsets and rotations add (`base + layer * weight`); scales multiply
    /// by the weighted deviation from one (`base * (1 + (layer - 1) * weight)`),
    /// so a weight of `0` is always a no-op and an identity layer never changes
    /// the base. Non-finite weights are treated as `0`.
    pub fn add_layer(self, layer: Self, weight: f32) -> Self {
        let w = finite_or(weight, 0.0);
        Self {
            offset: self.offset + layer.offset * w,
            rotation_euler: self.rotation_euler + layer.rotation_euler * w,
            scale_mult: self.scale_mult * (Vec3::ONE + (layer.scale_mult - Vec3::ONE) * w),
        }
    }

    /// Local rotation of this delta as a quaternion.
    ///
    /// Uses `EulerRot::YXZ` (yaw, then pitch, then roll) so that large
    /// pitch/roll combinations on banking riders avoid gimbal lock.
    pub fn rotation_quat(&self) -> Quat {
        Quat::from_euler(
            EulerRot::YXZ,
            self.rotation_euler.y,
            self.rotation_euler.x,
            self.rotation_euler.z,
        )
    }

    /// Applies this delta on top of a rest transform.
    ///
    /// The offset is added in the parent's space, the rotation is composed in
    /// the part's local space, and the scale is multiplied component-wise.
    pub fn apply_to(&self, rest: &Transform) -> Transform {
        Transform {
            translation: rest.translation + self.offset,
            rotation: (rest.rotation * self.rotation_quat()).normalize(),
            scale: rest.scale * self.scale_mult,
        }
    }

    /// Replaces non-finite components with identity values and clamps every
    /// scale component to `MIN_PART_SCALE..=MAX_PART_SCALE`, so no mesh can
    /// explode, vanish, or be turned inside-out.
    pub fn sanitized(self) -> Self {
        Self {
            offset: finite_vec_or(self.offset, Vec3::ZERO),
            rotation_euler: finite_vec_or(self.rotation_euler, Vec3::ZERO),
            scale_mult: finite_vec_or(self.scale_mult, Vec3::ONE)
                .clamp(Vec3::splat(MIN_PART_SCALE), Vec3::splat(MAX_PART_SCALE)),
        }
    }

    /// `true` when every component is finite.
    pub fn is_finite(&self) -> bool {
        self.offset.is_finite() && self.rotation_euler.is_finite() && self.scale_mult.is_finite()
    }
}

impl Default for PartDelta {
    fn default() -> Self {
        Self::IDENTITY
    }
}

/// Procedural pose offsets for every animatable rider part.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RiderAnimPose {
    /// Whole rider lean / bob / hop on the machine.
    pub root: PartDelta,
    /// Torso squash / crouch.
    pub body: PartDelta,
    /// Arms aloft on takeoff, braced on charge, balancing on rail grind.
    pub hands: PartDelta,
    /// Kick-back on boost, snowboard crouch on rail.
    pub feet: PartDelta,
    /// Flapping wing pitch / roll / spread for winged riders.
    pub wings: PartDelta,
    /// Top hat / ears / crest / antenna bounce.
    pub headgear: PartDelta,
    /// Mustache / monocle / visor / goggles expressive twitch.
    pub facial_flair: PartDelta,
    /// Cape / scarf tails / tail wind-flutter.
    pub trailing: PartDelta,
    /// Angle (radians) for spinning accessories such as a windup key.
    pub spin_accessory: f32,
}

impl RiderAnimPose {
    /// Rest pose: every part at identity and no accessory spin.
    pub const IDENTITY: Self = Self {
        root: PartDelta::IDENTITY,
        body: PartDelta::IDENTITY,
        hands: PartDelta::IDENTITY,
        feet: PartDelta::IDENTITY,
        wings: PartDelta::IDENTITY,
        headgear: PartDelta::IDENTITY,
        facial_flair: PartDelta::IDENTITY,
        trailing: PartDelta::IDENTITY,
        spin_accessory: 0.0,
    };

    /// Blends every part towards `other` (`t` clamped to `0..=1`).
    pub fn lerp(self, other: Self, t: f32) -> Self {
        let t = blend_t(t);
        Self {
            root: self.root.lerp(other.root, t),
            body: self.body.lerp(other.body, t),
            hands: self.hands.lerp(other.hands, t),
            feet: self.feet.lerp(other.feet, t),
            wings: self.wings.lerp(other.wings, t),
            headgear: self.headgear.lerp(other.headgear, t),
            facial_flair: self.facial_flair.lerp(other.facial_flair, t),
            trailing: self.trailing.lerp(other.trailing, t),
            spin_accessory: lerp_f32(self.spin_accessory, other.spin_accessory, t),
        }
    }

    /// Additively stacks every part of `layer` with `weight`.
    pub fn add_layer(self, layer: Self, weight: f32) -> Self {
        let w = finite_or(weight, 0.0);
        Self {
            root: self.root.add_layer(layer.root, w),
            body: self.body.add_layer(layer.body, w),
            hands: self.hands.add_layer(layer.hands, w),
            feet: self.feet.add_layer(layer.feet, w),
            wings: self.wings.add_layer(layer.wings, w),
            headgear: self.headgear.add_layer(layer.headgear, w),
            facial_flair: self.facial_flair.add_layer(layer.facial_flair, w),
            trailing: self.trailing.add_layer(layer.trailing, w),
            spin_accessory: self.spin_accessory + layer.spin_accessory * w,
        }
    }

    /// Sanitizes every part; the accessory angle is made finite and wrapped
    /// into `0..TAU` to avoid precision loss over long sessions.
    pub fn sanitized(self) -> Self {
        Self {
            root: self.root.sanitized(),
            body: self.body.sanitized(),
            hands: self.hands.sanitized(),
            feet: self.feet.sanitized(),
            wings: self.wings.sanitized(),
            headgear: self.headgear.sanitized(),
            facial_flair: self.facial_flair.sanitized(),
            trailing: self.trailing.sanitized(),
            spin_accessory: finite_or(self.spin_accessory, 0.0).rem_euclid(TAU),
        }
    }
}

impl Default for RiderAnimPose {
    fn default() -> Self {
        Self::IDENTITY
    }
}

/// Procedural pose offsets for a hover machine.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MachineAnimPose {
    /// Machine squash-stretch, hover bob, overcharge tremor, drift bank.
    pub root: PartDelta,
    /// Wing / fin flap, sweep-back on dive, flare on boost.
    pub wings: PartDelta,
    /// Scale multiplier for exhaust / thruster / engine glow (`0.6..=2.8`).
    pub thruster_scale: f32,
    /// Continuous spin angle for spinners, hover wheels and hover rings.
    pub spinner_angle_rad: f32,
    /// Active aero spoiler / tail fin deflection in radians.
    pub spoiler_pitch_rad: f32,
    /// Pulsing stall warning intensity (`0.0..=1.0`).
    pub stall_flash_intensity: f32,
}

impl MachineAnimPose {
    /// Rest pose: identity parts, nominal thruster glow, no flash.
    pub const IDENTITY: Self = Self {
        root: PartDelta::IDENTITY,
        wings: PartDelta::IDENTITY,
        thruster_scale: 1.0,
        spinner_angle_rad: 0.0,
        spoiler_pitch_rad: 0.0,
        stall_flash_intensity: 0.0,
    };

    /// Blends towards `other` (`t` clamped to `0..=1`). The spinner angle is
    /// interpolated along the shortest arc so wrapped angles never whip around.
    pub fn lerp(self, other: Self, t: f32) -> Self {
        let t = blend_t(t);
        Self {
            root: self.root.lerp(other.root, t),
            wings: self.wings.lerp(other.wings, t),
            thruster_scale: lerp_f32(self.thruster_scale, other.thruster_scale, t),
            spinner_angle_rad: lerp_angle(self.spinner_angle_rad, other.spinner_angle_rad, t),
            spoiler_pitch_rad: lerp_f32(self.spoiler_pitch_rad, other.spoiler_pitch_rad, t),
            stall_flash_intensity: lerp_f32(
                self.stall_flash_intensity,
                other.stall_flash_intensity,
                t,
            ),
        }
    }

    /// Additively stacks `layer` with `weight`. The thruster scale multiplies
    /// by its weighted deviation from one, like part scales do.
    pub fn add_layer(self, layer: Self, weight: f32) -> Self {
        let w = finite_or(weight, 0.0);
        Self {
            root: self.root.add_layer(layer.root, w),
            wings: self.wings.add_layer(layer.wings, w),
            thruster_scale: self.thruster_scale * (1.0 + (layer.thruster_scale - 1.0) * w),
            spinner_angle_rad: self.spinner_angle_rad + layer.spinner_angle_rad * w,
            spoiler_pitch_rad: self.spoiler_pitch_rad + layer.spoiler_pitch_rad * w,
            stall_flash_intensity: self.stall_flash_intensity + layer.stall_flash_intensity * w,
        }
    }

    /// Makes every value finite and clamps it into its safe range.
    pub fn sanitized(self) -> Self {
        Self {
            root: self.root.sanitized(),
            wings: self.wings.sanitized(),
            thruster_scale: finite_or(self.thruster_scale, 1.0)
                .clamp(MIN_THRUSTER_SCALE, MAX_THRUSTER_SCALE),
            spinner_angle_rad: finite_or(self.spinner_angle_rad, 0.0).rem_euclid(TAU),
            spoiler_pitch_rad: finite_or(self.spoiler_pitch_rad, 0.0),
            stall_flash_intensity: finite_or(self.stall_flash_intensity, 0.0).clamp(0.0, 1.0),
        }
    }
}

impl Default for MachineAnimPose {
    fn default() -> Self {
        Self::IDENTITY
    }
}

/// A full rider + machine pose for one frame.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CombinedAnimPose {
    /// Rider part offsets.
    pub rider: RiderAnimPose,
    /// Machine part offsets.
    pub machine: MachineAnimPose,
}

impl CombinedAnimPose {
    /// Rest pose for both rider and machine.
    pub const IDENTITY: Self = Self {
        rider: RiderAnimPose::IDENTITY,
        machine: MachineAnimPose::IDENTITY,
    };

    /// Blends rider and machine towards `other` (`t` clamped to `0..=1`).
    pub fn lerp(self, other: Self, t: f32) -> Self {
        Self {
            rider: self.rider.lerp(other.rider, t),
            machine: self.machine.lerp(other.machine, t),
        }
    }

    /// Additively stacks `layer` with `weight`.
    pub fn add_layer(self, layer: Self, weight: f32) -> Self {
        Self {
            rider: self.rider.add_layer(layer.rider, weight),
            machine: self.machine.add_layer(layer.machine, weight),
        }
    }

    /// Sanitizes both rider and machine poses.
    pub fn sanitized(self) -> Self {
        Self {
            rider: self.rider.sanitized(),
            machine: self.machine.sanitized(),
        }
    }
}

impl Default for CombinedAnimPose {
    fn default() -> Self {
        Self::IDENTITY
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-5;

    fn approx_vec(a: Vec3, b: Vec3) -> bool {
        (a - b).abs().max_element() < EPS
    }

    fn sample_delta() -> PartDelta {
        PartDelta {
            offset: Vec3::new(0.1, -0.2, 0.3),
            rotation_euler: Vec3::new(0.2, 0.4, -0.1),
            scale_mult: Vec3::new(1.2, 0.8, 1.5),
        }
    }

    #[test]
    fn identity_is_default() {
        assert_eq!(PartDelta::default(), PartDelta::IDENTITY);
        assert_eq!(RiderAnimPose::default(), RiderAnimPose::IDENTITY);
        assert_eq!(MachineAnimPose::default(), MachineAnimPose::IDENTITY);
        assert_eq!(CombinedAnimPose::default(), CombinedAnimPose::IDENTITY);
    }

    #[test]
    fn identity_apply_preserves_rest_transform() {
        let rest = Transform {
            translation: Vec3::new(1.0, 2.0, 3.0),
            rotation: Quat::from_rotation_y(0.7),
            scale: Vec3::new(2.0, 1.0, 0.5),
        };
        let out = PartDelta::IDENTITY.apply_to(&rest);
        assert!(approx_vec(out.translation, rest.translation));
        assert!(out.rotation.angle_between(rest.rotation) < 1e-4);
        assert!(approx_vec(out.scale, rest.scale));
    }

    #[test]
    fn apply_to_offsets_rotates_and_scales() {
        let rest = Transform::from_xyz(0.0, 1.0, 0.0).with_scale(Vec3::splat(2.0));
        let delta = PartDelta {
            offset: Vec3::new(0.5, 0.0, -0.5),
            rotation_euler: Vec3::new(0.0, std::f32::consts::FRAC_PI_2, 0.0),
            scale_mult: Vec3::new(1.5, 1.0, 0.5),
        };
        let out = delta.apply_to(&rest);
        assert!(approx_vec(out.translation, Vec3::new(0.5, 1.0, -0.5)));
        assert!(approx_vec(out.scale, Vec3::new(3.0, 2.0, 1.0)));
        let expected = Quat::from_rotation_y(std::f32::consts::FRAC_PI_2);
        assert!(out.rotation.angle_between(expected) < 1e-4);
    }

    #[test]
    fn apply_to_composes_rotation_in_local_space() {
        let rest = Transform::from_rotation(Quat::from_rotation_y(0.5));
        let delta = PartDelta::from_rotation(Vec3::new(0.3, 0.0, 0.0));
        let out = delta.apply_to(&rest);
        let expected = Quat::from_rotation_y(0.5) * Quat::from_rotation_x(0.3);
        assert!(out.rotation.angle_between(expected) < 1e-4);
    }

    #[test]
    fn lerp_endpoints_and_midpoint() {
        let a = PartDelta::IDENTITY;
        let b = sample_delta();
        assert_eq!(a.lerp(b, 0.0), a);
        assert_eq!(a.lerp(b, 1.0), b);
        let mid = a.lerp(b, 0.5);
        assert!(approx_vec(mid.offset, b.offset * 0.5));
        assert!(approx_vec(mid.rotation_euler, b.rotation_euler * 0.5));
        assert!(approx_vec(mid.scale_mult, (Vec3::ONE + b.scale_mult) * 0.5));
    }

    #[test]
    fn lerp_clamps_t_and_rejects_nan_t() {
        let a = PartDelta::IDENTITY;
        let b = sample_delta();
        assert_eq!(a.lerp(b, 5.0), b);
        assert_eq!(a.lerp(b, -3.0), a);
        assert_eq!(a.lerp(b, f32::NAN), a);
    }

    #[test]
    fn add_layer_stacks_additively() {
        let base = PartDelta::from_offset(Vec3::new(0.0, 0.1, 0.0));
        let bob = PartDelta::from_offset(Vec3::new(0.0, 0.2, 0.0));
        let lean = PartDelta::from_rotation(Vec3::new(0.0, 0.0, 0.3));
        let out = base.add_layer(bob, 0.5).add_layer(lean, 2.0);
        assert!(approx_vec(out.offset, Vec3::new(0.0, 0.2, 0.0)));
        assert!(approx_vec(out.rotation_euler, Vec3::new(0.0, 0.0, 0.6)));
        assert!(approx_vec(out.scale_mult, Vec3::ONE));
    }

    #[test]
    fn add_layer_scale_is_weighted_multiplicative() {
        let base = PartDelta::from_scale(Vec3::splat(2.0));
        let squash = PartDelta::from_scale(Vec3::new(1.5, 0.5, 1.0));
        let out = base.add_layer(squash, 0.5);
        assert!(approx_vec(out.scale_mult, Vec3::new(2.5, 1.5, 2.0)));
    }

    #[test]
    fn add_layer_zero_weight_and_identity_layer_are_noops() {
        let base = sample_delta();
        assert_eq!(base.add_layer(sample_delta(), 0.0), base);
        assert_eq!(base.add_layer(PartDelta::IDENTITY, 0.75), base);
        assert_eq!(base.add_layer(sample_delta(), f32::NAN), base);
    }

    #[test]
    fn sanitized_replaces_nan_and_inf() {
        let bad = PartDelta {
            offset: Vec3::new(f32::NAN, 1.0, f32::INFINITY),
            rotation_euler: Vec3::new(0.5, f32::NEG_INFINITY, f32::NAN),
            scale_mult: Vec3::new(f32::NAN, 1.2, f32::INFINITY),
        };
        let s = bad.sanitized();
        assert!(s.is_finite());
        assert_eq!(s.offset, Vec3::new(0.0, 1.0, 0.0));
        assert_eq!(s.rotation_euler, Vec3::new(0.5, 0.0, 0.0));
        assert_eq!(s.scale_mult, Vec3::new(1.0, 1.2, 1.0));
    }

    #[test]
    fn sanitized_clamps_scale_to_safe_range() {
        let d = PartDelta::from_scale(Vec3::new(0.0, -2.0, 100.0)).sanitized();
        assert_eq!(
            d.scale_mult,
            Vec3::new(MIN_PART_SCALE, MIN_PART_SCALE, MAX_PART_SCALE)
        );
        let ok = sample_delta();
        assert_eq!(ok.sanitized(), ok);
    }

    #[test]
    fn sanitized_identity_is_identity() {
        assert_eq!(PartDelta::IDENTITY.sanitized(), PartDelta::IDENTITY);
        assert_eq!(
            CombinedAnimPose::IDENTITY.sanitized(),
            CombinedAnimPose::IDENTITY
        );
    }

    #[test]
    fn machine_sanitized_clamps_scalars() {
        let m = MachineAnimPose {
            root: PartDelta::IDENTITY,
            wings: PartDelta::from_scale(Vec3::splat(f32::NAN)),
            thruster_scale: 99.0,
            spinner_angle_rad: f32::INFINITY,
            spoiler_pitch_rad: f32::NAN,
            stall_flash_intensity: 4.0,
        }
        .sanitized();
        assert_eq!(m.thruster_scale, MAX_THRUSTER_SCALE);
        assert_eq!(m.spinner_angle_rad, 0.0);
        assert_eq!(m.spoiler_pitch_rad, 0.0);
        assert_eq!(m.stall_flash_intensity, 1.0);
        assert_eq!(m.wings.scale_mult, Vec3::ONE);

        let low = MachineAnimPose {
            thruster_scale: 0.0,
            stall_flash_intensity: -1.0,
            ..MachineAnimPose::IDENTITY
        }
        .sanitized();
        assert_eq!(low.thruster_scale, MIN_THRUSTER_SCALE);
        assert_eq!(low.stall_flash_intensity, 0.0);
    }

    #[test]
    fn machine_spinner_lerp_takes_shortest_arc() {
        let a = MachineAnimPose {
            spinner_angle_rad: TAU - 0.1,
            ..MachineAnimPose::IDENTITY
        };
        let b = MachineAnimPose {
            spinner_angle_rad: 0.1,
            ..MachineAnimPose::IDENTITY
        };
        let mid = a.lerp(b, 0.5).sanitized();
        let wrapped = mid.spinner_angle_rad.min(TAU - mid.spinner_angle_rad);
        assert!(wrapped < 1e-4, "got {}", mid.spinner_angle_rad);
    }

    #[test]
    fn combined_lerp_endpoints_and_midpoint() {
        let a = CombinedAnimPose::IDENTITY;
        let mut b = CombinedAnimPose::IDENTITY;
        b.rider.hands = sample_delta();
        b.rider.spin_accessory = 2.0;
        b.machine.thruster_scale = 2.0;
        b.machine.stall_flash_intensity = 1.0;
        assert_eq!(a.lerp(b, 0.0), a);
        assert_eq!(a.lerp(b, 1.0), b);
        let mid = a.lerp(b, 0.5);
        assert!((mid.rider.spin_accessory - 1.0).abs() < EPS);
        assert!((mid.machine.thruster_scale - 1.5).abs() < EPS);
        assert!((mid.machine.stall_flash_intensity - 0.5).abs() < EPS);
        assert!(approx_vec(
            mid.rider.hands.offset,
            sample_delta().offset * 0.5
        ));
        assert_eq!(mid.rider.feet, PartDelta::IDENTITY);
    }

    #[test]
    fn combined_sanitized_cleans_every_part() {
        let mut p = CombinedAnimPose::IDENTITY;
        p.rider.wings.offset = Vec3::splat(f32::NAN);
        p.rider.trailing.scale_mult = Vec3::splat(50.0);
        p.rider.spin_accessory = f32::NAN;
        p.machine.root.rotation_euler = Vec3::splat(f32::INFINITY);
        let s = p.sanitized();
        assert_eq!(s.rider.wings.offset, Vec3::ZERO);
        assert_eq!(s.rider.trailing.scale_mult, Vec3::splat(MAX_PART_SCALE));
        assert_eq!(s.rider.spin_accessory, 0.0);
        assert_eq!(s.machine.root.rotation_euler, Vec3::ZERO);
    }

    #[test]
    fn sanitized_apply_never_produces_degenerate_transform() {
        let hostile = PartDelta {
            offset: Vec3::splat(f32::NAN),
            rotation_euler: Vec3::splat(f32::INFINITY),
            scale_mult: Vec3::ZERO,
        };
        let out = hostile.sanitized().apply_to(&Transform::IDENTITY);
        assert!(out.translation.is_finite());
        assert!(out.rotation.is_finite() && out.rotation.is_normalized());
        assert!(out.scale.min_element() >= MIN_PART_SCALE);
    }

    #[test]
    fn rotation_uses_yxz_euler_order() {
        let d = PartDelta::from_rotation(Vec3::new(0.4, 0.9, -0.3));
        let expected =
            Quat::from_rotation_y(0.9) * Quat::from_rotation_x(0.4) * Quat::from_rotation_z(-0.3);
        let out = d.apply_to(&Transform::IDENTITY);
        assert!(out.rotation.angle_between(expected) < 1e-4);
    }

    #[test]
    fn rider_add_layer_stacks_all_parts() {
        let mut layer = RiderAnimPose::IDENTITY;
        layer.headgear = PartDelta::from_offset(Vec3::Y * 0.1);
        layer.spin_accessory = 1.0;
        let out = RiderAnimPose::IDENTITY
            .add_layer(layer, 1.0)
            .add_layer(layer, 1.0);
        assert!(approx_vec(out.headgear.offset, Vec3::Y * 0.2));
        assert!((out.spin_accessory - 2.0).abs() < EPS);
        assert_eq!(out.body, PartDelta::IDENTITY);
    }
}
