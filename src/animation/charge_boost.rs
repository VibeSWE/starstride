//! Charge Crouch (holding A) and Boost Snap (release takeoff) procedural
//! animation curves.
//!
//! Everything here is pure math: given a charge level / boost flash and a
//! clock, the samplers return a [`ChargeBoostSample`] of additive offsets,
//! pitches and scale multipliers that a rig system can layer on top of the
//! machine, rider, hands, wings and thruster plumes.
//!
//! Conventions:
//! - Offsets are local-space metres. Bevy forward is `-Z`, so a negative `z`
//!   lurches forward and a positive `z` kicks back.
//! - Pitches are radians around local `X`; positive = nose / head up, negative
//!   = nose / head down (hunched brace).
//! - `hands_offset.x` is meant to be mirrored per hand: positive = wider.
//! - Invalid inputs (NaN / infinite) are sanitised so every field is finite.

use bevy::prelude::*;
use std::f32::consts::TAU;

/// Charge level at which the overcharge tremor and glow telegraph begin.
pub const OVERCHARGE_THRESHOLD: f32 = 0.80;
/// Machine squash at full charge: wide, short and slightly shortened.
pub const CHARGE_SQUAT_SCALE: Vec3 = Vec3::new(1.12, 0.80, 0.94);
/// Machine stretch at the peak of the boost snap: long and narrow.
pub const BOOST_STRETCH_SCALE: Vec3 = Vec3::new(0.86, 0.90, 1.24);
/// Wing spread when fully tucked (storing energy).
pub const WING_TUCK: f32 = 0.78;
/// Wing spread at the peak of the boost snap.
pub const WING_FLARE: f32 = 1.22;
/// Maximum thruster plume scale while charging.
pub const THRUSTER_CHARGE_MAX: f32 = 1.7;
/// Thruster plume scale at the peak of the boost snap.
pub const THRUSTER_BOOST_PEAK: f32 = 2.4;
/// Time after release at which the boost snap has fully settled.
pub const BOOST_SETTLE_SECS: f32 = 1.0;
/// Chase-cam crouch offset of the machine at full charge.
pub const CHARGE_CROUCH_OFFSET: Vec3 = Vec3::new(0.14, -0.22, 0.08);
/// Machine nose dip at full charge (radians).
pub const CHARGE_NOSE_DIP_RAD: f32 = -0.10;
/// Rider forward lean at full charge (radians).
pub const CHARGE_RIDER_LEAN_RAD: f32 = -0.25;
/// Peak overcharge tremor amplitude (metres) at full charge.
pub const OVERCHARGE_TREMOR_AMP: f32 = 0.022;

// Damped spring driving the boost snap: `exp(-ZETA t) * sin(OMEGA t)`.
// Tuned so the stretch peaks at ~0.09 s (frames 5-6 at 60 fps) and recoils
// with a small (~9%) undershoot.
const BOOST_OMEGA: f32 = TAU * 1.6;
const BOOST_ZETA: f32 = 7.86;
const BOOST_FADE_START: f32 = 0.6;

/// A single frame of the charge / boost procedural pose.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ChargeBoostSample {
    /// Machine body offset (crouch + overcharge tremor, or boost lurch).
    pub machine_offset: Vec3,
    /// Machine pitch: nose down while charging, snaps up on release.
    pub machine_pitch_rad: f32,
    /// Machine squash & stretch multiplier.
    pub machine_scale: Vec3,
    /// Rider offset: tucked low while charging, kicked back on boost.
    pub rider_offset: Vec3,
    /// Rider pitch: hunched brace (negative) vs wind-back lean (positive).
    pub rider_pitch_rad: f32,
    /// Hand offset (x mirrored per hand): braced tight vs flung wide/up.
    pub hands_offset: Vec3,
    /// Wing spread multiplier (`0.78` tucked .. `1.22` flared).
    pub wing_spread_scale: f32,
    /// Thruster plume scale multiplier.
    pub thruster_scale: f32,
    /// Overcharge / burst glow intensity in `0.0..=1.0`.
    pub overcharge_glow: f32,
}

impl ChargeBoostSample {
    /// The neutral pose: no offsets, unit scales, no glow.
    pub const NEUTRAL: Self = Self {
        machine_offset: Vec3::ZERO,
        machine_pitch_rad: 0.0,
        machine_scale: Vec3::ONE,
        rider_offset: Vec3::ZERO,
        rider_pitch_rad: 0.0,
        hands_offset: Vec3::ZERO,
        wing_spread_scale: 1.0,
        thruster_scale: 1.0,
        overcharge_glow: 0.0,
    };
}

impl Default for ChargeBoostSample {
    fn default() -> Self {
        Self::NEUTRAL
    }
}

#[inline]
fn finite_or(value: f32, fallback: f32) -> f32 {
    if value.is_finite() { value } else { fallback }
}

#[inline]
fn unit(value: f32) -> f32 {
    finite_or(value, 0.0).clamp(0.0, 1.0)
}

#[inline]
fn smoothstep(edge0: f32, edge1: f32, x: f32) -> f32 {
    let t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

/// Normalised overcharge amount: `0` at/below the threshold, `1` at full charge.
#[inline]
fn overcharge_amount(charge: f32) -> f32 {
    ((charge - OVERCHARGE_THRESHOLD) / (1.0 - OVERCHARGE_THRESHOLD)).clamp(0.0, 1.0)
}

/// Samples the Charge Crouch pose while A is held.
///
/// `charge` is the normalised charge level (`0..=1`, clamped); `time_secs` is
/// any monotonically advancing clock used for thruster pulsing and the
/// overcharge tremor (wrapped internally to keep `sin` precise).
pub fn sample_charge_crouch(charge: f32, time_secs: f32) -> ChargeBoostSample {
    let c = unit(charge);
    // Wrap the clock to keep high-frequency trig precise over long sessions.
    let t = finite_or(time_secs, 0.0).rem_euclid(1000.0);

    // Ease-out crouch: drops quickly at first, then firms up. Monotonic on 0..=1.
    let e = c * (2.0 - c);

    // Overcharge telegraph: sharp sqrt ramp from the threshold to full charge.
    let over = overcharge_amount(c);
    let glow = over.sqrt();

    // High-frequency, non-repeating-looking tremor (only above the threshold),
    // scaled by `charge^3` so it builds violently as charge tops out.
    let tremor_amp = OVERCHARGE_TREMOR_AMP * over * c * c * c;
    let jitter = Vec3::new(
        (t * 83.0).sin() * 0.6 + (t * 131.0 + 1.3).sin() * 0.4,
        (t * 97.0 + 0.7).sin() * 0.6 + (t * 149.0 + 2.1).sin() * 0.4,
        (t * 71.0 + 2.9).sin() * 0.6 + (t * 113.0 + 0.4).sin() * 0.4,
    ) * tremor_amp;
    let pitch_tremor = (t * 89.0 + 1.9).sin() * 0.02 * over * c * c * c;

    // Thruster pulse speeds up and deepens with charge; stays in 1.0..=1.7.
    let pulse_hz = 3.0 + 9.0 * c;
    let pulse = 0.5 + 0.5 * (t * TAU * pulse_hz).sin();
    let thruster = (1.0 + 0.5 * e + 0.2 * e * pulse).clamp(1.0, THRUSTER_CHARGE_MAX);

    ChargeBoostSample {
        machine_offset: CHARGE_CROUCH_OFFSET * e + jitter,
        machine_pitch_rad: CHARGE_NOSE_DIP_RAD * e + pitch_tremor,
        machine_scale: Vec3::ONE.lerp(CHARGE_SQUAT_SCALE, e),
        rider_offset: Vec3::new(0.0, -0.18 * e, -0.06 * e) + jitter * 0.5,
        rider_pitch_rad: CHARGE_RIDER_LEAN_RAD * e,
        hands_offset: Vec3::new(-0.04 * e, -0.06 * e, -0.03 * e),
        wing_spread_scale: 1.0 + (WING_TUCK - 1.0) * e,
        thruster_scale: thruster,
        overcharge_glow: glow,
    }
}

/// Signed, normalised boost-snap envelope.
///
/// A damped spring that peaks at `1.0` around `0.09 s` (frames 5-6 at 60 fps), undershoots slightly
/// (recoil) and is faded to exactly `0.0` by [`BOOST_SETTLE_SECS`].
pub fn boost_snap_envelope(state_time: f32) -> f32 {
    let t = finite_or(state_time, 0.0).max(0.0);
    if t >= BOOST_SETTLE_SECS {
        return 0.0;
    }
    let raw = |x: f32| (-BOOST_ZETA * x).exp() * (BOOST_OMEGA * x).sin();
    let t_peak = (BOOST_OMEGA / BOOST_ZETA).atan() / BOOST_OMEGA;
    let fade = 1.0 - smoothstep(BOOST_FADE_START, BOOST_SETTLE_SECS, t);
    (raw(t) / raw(t_peak)) * fade
}

/// Samples the Boost Snap pose after releasing a charge.
///
/// `boost_flash` is the release intensity (`0..=1`, clamped; typically the
/// charge level at release, optionally fading); `state_time` is seconds since
/// release. The curve peaks within the first `0.12 s` and settles cleanly.
pub fn sample_boost_snap(boost_flash: f32, state_time: f32) -> ChargeBoostSample {
    let flash = unit(boost_flash);
    let t = finite_or(state_time, 0.0).max(0.0);
    let s = flash * boost_snap_envelope(t);
    let burst = s.max(0.0);

    ChargeBoostSample {
        // Lift and lurch forward on the snap; swings back on the recoil.
        machine_offset: Vec3::new(0.0, 0.06 * s, -0.10 * s),
        machine_pitch_rad: 0.10 * s,
        machine_scale: Vec3::ONE + (BOOST_STRETCH_SCALE - Vec3::ONE) * s,
        // Rider is thrown back by the acceleration.
        rider_offset: Vec3::new(0.0, 0.03 * s, 0.10 * s),
        rider_pitch_rad: 0.30 * s,
        // Arms flung wide, up and back.
        hands_offset: Vec3::new(0.08 * s, 0.10 * s, 0.12 * s),
        wing_spread_scale: (1.0 + (WING_FLARE - 1.0) * s).clamp(WING_TUCK, WING_FLARE),
        thruster_scale: (1.0 + (THRUSTER_BOOST_PEAK - 1.0) * burst).clamp(1.0, THRUSTER_BOOST_PEAK),
        overcharge_glow: (flash * (-t / 0.08).exp()).clamp(0.0, 1.0),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-4;

    fn assert_finite(s: &ChargeBoostSample) {
        let vecs = [
            s.machine_offset,
            s.machine_scale,
            s.rider_offset,
            s.hands_offset,
        ];
        assert!(vecs.iter().all(|v| v.is_finite()), "non-finite vec: {s:?}");
        let scalars = [
            s.machine_pitch_rad,
            s.rider_pitch_rad,
            s.wing_spread_scale,
            s.thruster_scale,
            s.overcharge_glow,
        ];
        assert!(
            scalars.iter().all(|x| x.is_finite()),
            "non-finite scalar: {s:?}"
        );
    }

    fn peak_time(flash: f32) -> (f32, f32) {
        let mut best = (0.0, f32::MIN);
        for i in 0..=1000 {
            let t = i as f32 * 0.001;
            let z = sample_boost_snap(flash, t).machine_scale.z;
            if z > best.1 {
                best = (t, z);
            }
        }
        best
    }

    #[test]
    fn zero_charge_is_neutral() {
        let s = sample_charge_crouch(0.0, 3.7);
        assert_eq!(s, ChargeBoostSample::NEUTRAL);
    }

    #[test]
    fn charge_compression_is_monotonic() {
        let mut prev = sample_charge_crouch(0.0, 0.0);
        for i in 1..=100 {
            let c = i as f32 / 100.0;
            let s = sample_charge_crouch(c, 0.0);
            assert!(s.machine_scale.y <= prev.machine_scale.y + 1e-6);
            assert!(s.machine_scale.x >= prev.machine_scale.x - 1e-6);
            assert!(s.machine_scale.z <= prev.machine_scale.z + 1e-6);
            assert!(s.wing_spread_scale <= prev.wing_spread_scale + 1e-6);
            assert!(s.rider_pitch_rad <= prev.rider_pitch_rad + 1e-6);
            // Positional crouch is tremor-free (and thus strictly monotonic)
            // up to the overcharge threshold.
            if c <= OVERCHARGE_THRESHOLD {
                assert!(s.machine_offset.y <= prev.machine_offset.y + 1e-6);
                assert!(s.rider_offset.y <= prev.rider_offset.y + 1e-6);
            }
            prev = s;
        }
    }

    #[test]
    fn full_charge_hits_squat_target() {
        let s = sample_charge_crouch(1.0, 0.0);
        assert!((s.machine_scale - CHARGE_SQUAT_SCALE).length() < EPS);
        assert!(s.machine_pitch_rad < 0.0, "nose should hunker down");
        assert!(s.rider_pitch_rad < 0.0, "rider should hunch forward");
    }

    #[test]
    fn full_charge_hits_crouch_offset_and_lean_targets() {
        for i in 0..50 {
            let s = sample_charge_crouch(1.0, i as f32 * 0.021);
            let d = s.machine_offset - CHARGE_CROUCH_OFFSET;
            assert!(d.abs().max_element() <= OVERCHARGE_TREMOR_AMP + EPS);
            assert!((s.machine_pitch_rad - CHARGE_NOSE_DIP_RAD).abs() <= 0.02 + EPS);
            assert!((s.rider_pitch_rad - CHARGE_RIDER_LEAN_RAD).abs() < EPS);
        }
    }

    #[test]
    fn tremor_grows_with_charge_cubed() {
        let max_jitter = |c: f32| {
            let e = c * (2.0 - c);
            (0..400)
                .map(|i| {
                    let s = sample_charge_crouch(c, i as f32 * 0.0071);
                    (s.machine_offset - CHARGE_CROUCH_OFFSET * e)
                        .abs()
                        .max_element()
                })
                .fold(0.0, f32::max)
        };
        let (a, b, full) = (max_jitter(0.85), max_jitter(0.92), max_jitter(1.0));
        assert!(a > 0.0 && a < b && b < full, "{a} {b} {full}");
        assert!(full > 0.015, "full-charge tremor should be visible: {full}");
    }

    #[test]
    fn no_tremor_or_glow_below_threshold() {
        for i in 0..200 {
            let t = i as f32 * 0.0137;
            let s = sample_charge_crouch(0.79, t);
            let e = 0.79 * (2.0 - 0.79);
            assert_eq!(s.machine_offset, CHARGE_CROUCH_OFFSET * e);
            assert_eq!(s.machine_pitch_rad, CHARGE_NOSE_DIP_RAD * e);
            assert_eq!(s.overcharge_glow, 0.0);
        }
    }

    #[test]
    fn tremor_kicks_in_above_threshold() {
        let mut max_jitter = 0.0_f32;
        for i in 0..200 {
            let t = i as f32 * 0.0137;
            let s = sample_charge_crouch(0.95, t);
            let e = 0.95 * (2.0 - 0.95);
            let d = s.machine_offset - CHARGE_CROUCH_OFFSET * e;
            max_jitter = max_jitter.max(d.abs().max_element());
        }
        assert!(
            max_jitter > 0.005,
            "expected visible tremor, got {max_jitter}"
        );
        assert!(
            max_jitter <= OVERCHARGE_TREMOR_AMP + EPS,
            "tremor too violent: {max_jitter}"
        );
    }

    #[test]
    fn overcharge_glow_ramps_sharply() {
        let at = |c| sample_charge_crouch(c, 0.0).overcharge_glow;
        assert_eq!(at(0.80), 0.0);
        assert!(at(0.82) > 0.25, "glow should ramp sharply past threshold");
        assert!(at(0.85) < at(0.95));
        assert!((at(1.0) - 1.0).abs() < EPS);
    }

    #[test]
    fn wings_tuck_while_charging() {
        let s = sample_charge_crouch(1.0, 1.23);
        assert!((s.wing_spread_scale - WING_TUCK).abs() < EPS);
        let half = sample_charge_crouch(0.5, 1.23);
        assert!(half.wing_spread_scale < 1.0 && half.wing_spread_scale > WING_TUCK);
    }

    #[test]
    fn charge_thruster_pulse_stays_in_bounds() {
        let mut min = f32::MAX;
        let mut max = f32::MIN;
        for i in 0..2000 {
            let t = i as f32 * 0.003;
            for c in [0.0, 0.3, 0.7, 1.0] {
                let th = sample_charge_crouch(c, t).thruster_scale;
                assert!((1.0..=THRUSTER_CHARGE_MAX).contains(&th), "thruster {th}");
                min = min.min(th);
                max = max.max(th);
            }
        }
        assert!(max > 1.65, "full charge should reach near 1.7, got {max}");
        assert!((min - 1.0).abs() < EPS);
    }

    #[test]
    fn boost_peaks_at_frames_five_to_six() {
        let (t_peak, z_peak) = peak_time(1.0);
        let frames = t_peak * 60.0;
        assert!((5.0..=6.0).contains(&frames), "peak at frame {frames}");
        assert!(
            (z_peak - BOOST_STRETCH_SCALE.z).abs() < 2e-3,
            "peak z {z_peak}"
        );
    }

    #[test]
    fn boost_peak_matches_stretch_and_flare_targets() {
        let (t_peak, _) = peak_time(1.0);
        let s = sample_boost_snap(1.0, t_peak);
        assert!((s.machine_scale - BOOST_STRETCH_SCALE).length() < 5e-3);
        assert!((s.wing_spread_scale - WING_FLARE).abs() < 2e-3);
        assert!((s.thruster_scale - THRUSTER_BOOST_PEAK).abs() < 5e-3);
        assert!(s.machine_pitch_rad > 0.0, "nose should snap upward");
        assert!(s.rider_offset.z > 0.0, "rider kicks back");
        assert!(s.rider_pitch_rad > 0.0, "rider winds back");
        assert!(
            s.hands_offset.x > 0.0 && s.hands_offset.y > 0.0,
            "hands fling wide/up"
        );
    }

    #[test]
    fn boost_recoils_then_settles() {
        // A small undershoot (recoil) follows the peak...
        let min_z = (150..600)
            .map(|i| sample_boost_snap(1.0, i as f32 * 0.001).machine_scale.z)
            .fold(f32::MAX, f32::min);
        assert!(min_z < 1.0, "expected recoil undershoot, got {min_z}");
        assert!(min_z > 0.95, "recoil too large: {min_z}");
        // ...and the pose settles to exactly neutral.
        let late = sample_boost_snap(1.0, BOOST_SETTLE_SECS);
        assert_eq!(late.machine_scale, Vec3::ONE);
        assert_eq!(late.wing_spread_scale, 1.0);
        assert_eq!(late.thruster_scale, 1.0);
        assert!(late.overcharge_glow < 1e-4);
        // Amplitude decays monotonically across successive half-cycles.
        let amp = |a: usize, b: usize| {
            (a..b)
                .map(|i| boost_snap_envelope(i as f32 * 0.001).abs())
                .fold(0.0, f32::max)
        };
        assert!(amp(0, 312) > amp(312, 625));
        assert!(amp(312, 625) > amp(625, 940));
    }

    #[test]
    fn boost_wing_and_thruster_bounds_hold() {
        for i in 0..1500 {
            let t = i as f32 * 0.001;
            for f in [0.0, 0.4, 1.0, 5.0] {
                let s = sample_boost_snap(f, t);
                assert!((WING_TUCK..=WING_FLARE).contains(&s.wing_spread_scale));
                assert!((1.0..=THRUSTER_BOOST_PEAK).contains(&s.thruster_scale));
                assert!((0.0..=1.0).contains(&s.overcharge_glow));
            }
        }
    }

    #[test]
    fn boost_flash_scales_intensity() {
        let (t_peak, _) = peak_time(1.0);
        let weak = sample_boost_snap(0.5, t_peak);
        let strong = sample_boost_snap(1.0, t_peak);
        assert!(weak.machine_scale.z < strong.machine_scale.z);
        assert!(weak.thruster_scale < strong.thruster_scale);
        assert_eq!(sample_boost_snap(0.0, t_peak).machine_scale, Vec3::ONE);
    }

    #[test]
    fn invalid_inputs_stay_finite_and_clamped() {
        let bad = [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -5.0, 7.0, 1e30];
        for &a in &bad {
            for &b in &bad {
                let c = sample_charge_crouch(a, b);
                let s = sample_boost_snap(a, b);
                assert_finite(&c);
                assert_finite(&s);
                assert!((0.0..=1.0).contains(&c.overcharge_glow));
                assert!((1.0..=THRUSTER_CHARGE_MAX).contains(&c.thruster_scale));
                assert!((WING_TUCK..=1.0).contains(&c.wing_spread_scale));
            }
        }
        // Over-range charge clamps to full charge; NaN charge clamps to none.
        assert_eq!(
            sample_charge_crouch(9.0, 0.0),
            sample_charge_crouch(1.0, 0.0)
        );
        assert_eq!(
            sample_charge_crouch(f32::NAN, 0.0),
            ChargeBoostSample::NEUTRAL
        );
        // Negative time is treated as the moment of release.
        assert_eq!(sample_boost_snap(1.0, -3.0), sample_boost_snap(1.0, 0.0));
    }
}
