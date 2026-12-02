//! Procedural flight animation samplers for Starstride.
//!
//! Four expressive flight phases are covered:
//!
//! * **Ramp takeoff** – a buoyant upward launch stretch with a nose pitch-up,
//!   the rider popping `+0.18 m` off the seat with hands raised aloft, and a
//!   strong first wing downstroke.
//! * **Soar gliding** – a ~2.8 Hz asymmetric power stroke (~40% crisp
//!   downstroke, ~60% recovery upstroke, `0.38..=0.52` rad sweep) that beats
//!   faster and deeper when the pilot pulls up, with dynamic pitch and bank.
//! * **Dive tuck** – a sleek nose-down aero tuck, wings swept back tight, the
//!   rider hunkered flat and a high-speed micro-vibration.
//! * **Low-lift / stall flutter** – a frantic ~9.5 Hz wing flutter, a
//!   rear-readable roll buffet (`±0.10..0.24` rad), nose and wing droop on
//!   stall, a flailing rider and a crisp pulsing warning flash (6–8 Hz) when
//!   glide energy runs out.
//!
//! Every sampler is a pure function of its inputs (no ECS access), so the math
//! is fully unit-testable headlessly and identical on native and WASM.
//!
//! Conventions: `-Z` is forward, `+Y` is up. Euler vectors are
//! `(pitch, yaw, roll)` in radians, positive pitch = nose up, positive roll =
//! right wing up (so a right turn, `steer > 0`, banks with negative roll).

use bevy::prelude::*;
use std::f32::consts::{PI, TAU};

/// Graceful soaring wing-stroke cadence (Hz).
pub const SOAR_FLAP_HZ: f32 = 2.8;
/// Extra soaring cadence multiplier at full climb input (`pitch_input = 1`).
pub const SOAR_CLIMB_FLAP_BOOST: f32 = 0.35;
/// Frantic low-lift / stall flutter cadence (Hz).
pub const STALL_FLUTTER_HZ: f32 = 9.5;
/// Stall warning flash cadence at the onset of low lift (Hz).
pub const STALL_FLASH_MIN_HZ: f32 = 6.0;
/// Stall warning flash cadence when fully stalled (Hz).
pub const STALL_FLASH_MAX_HZ: f32 = 8.0;
/// Glide energy below which the low-lift warning starts to show.
pub const LOW_LIFT_THRESHOLD: f32 = 0.35;
/// Rider hop-float height at the peak of the takeoff pop (m).
pub const TAKEOFF_RIDER_HOP_M: f32 = 0.18;
/// Time after takeoff at which the pop peaks (s).
pub const TAKEOFF_POP_PEAK_S: f32 = 0.15;
/// Wing span scale while launching and soaring.
pub const WING_SPAN_WIDE: f32 = 1.15;
/// Wing span scale while tucked in a dive.
pub const WING_SPAN_TUCKED: f32 = 0.78;
/// Speed (m/s) at which the dive tuck reaches full intensity.
pub const DIVE_FULL_SPEED_MPS: f32 = 60.0;

/// Shallowest soaring wing sweep (rad), at zero glide energy and level flight.
pub const SOAR_FLAP_AMP_MIN: f32 = 0.38;
/// Deepest soaring wing sweep (rad), at full energy and full climb.
pub const SOAR_FLAP_AMP_MAX: f32 = 0.52;
/// Fraction of each soaring wing cycle spent on the crisp power downstroke.
pub const SOAR_DOWNSTROKE_FRACTION: f32 = 0.4;
/// Roll buffet amplitude at the onset of low lift (rad).
pub const STALL_ROLL_MIN_RAD: f32 = 0.10;
/// Roll buffet amplitude when fully stalled (rad).
pub const STALL_ROLL_MAX_RAD: f32 = 0.24;

/// Soaring wing-stroke amplitude the takeoff stroke settles into (rad).
const SOAR_FLAP_AMP: f32 = 0.45;
/// Base stall flutter amplitude (rad).
const STALL_FLUTTER_AMP: f32 = 0.6;
/// Peak amplitude of the first takeoff downstroke (rad).
const TAKEOFF_STROKE_AMP: f32 = 1.1;

/// One frame of procedural flight animation offsets.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FlightAnimSample {
    /// Local translation offset of the machine body (m).
    pub machine_offset: Vec3,
    /// Machine `(pitch, yaw, roll)` offset in radians (includes stall shudder).
    pub machine_euler: Vec3,
    /// Non-uniform machine scale (takeoff leap stretch, dive sleek stretch).
    pub machine_scale: Vec3,
    /// Rider translation offset relative to the seat (m).
    pub rider_offset: Vec3,
    /// Rider `(pitch, yaw, roll)` offset in radians.
    pub rider_euler: Vec3,
    /// Rider hands offset relative to the rest grip (m).
    pub hands_offset: Vec3,
    /// Wing-stroke angle in radians (positive = wing tips up).
    pub wing_flap_rad: f32,
    /// Wing span scale (`1.0` = rest span).
    pub wing_span_scale: f32,
    /// Cape / scarf / tail stream angle in radians (0 = hanging, ~PI/2 = flat).
    pub trailing_stream_rad: f32,
    /// Low-lift warning flash intensity in `0.0..=1.0`.
    pub stall_flash: f32,
}

impl Default for FlightAnimSample {
    fn default() -> Self {
        Self {
            machine_offset: Vec3::ZERO,
            machine_euler: Vec3::ZERO,
            machine_scale: Vec3::ONE,
            rider_offset: Vec3::ZERO,
            rider_euler: Vec3::ZERO,
            hands_offset: Vec3::ZERO,
            wing_flap_rad: 0.0,
            wing_span_scale: 1.0,
            trailing_stream_rad: 0.0,
            stall_flash: 0.0,
        }
    }
}

impl FlightAnimSample {
    /// Returns `true` when every field is finite.
    pub fn is_finite(&self) -> bool {
        self.machine_offset.is_finite()
            && self.machine_euler.is_finite()
            && self.machine_scale.is_finite()
            && self.rider_offset.is_finite()
            && self.rider_euler.is_finite()
            && self.hands_offset.is_finite()
            && self.wing_flap_rad.is_finite()
            && self.wing_span_scale.is_finite()
            && self.trailing_stream_rad.is_finite()
            && self.stall_flash.is_finite()
    }

    /// Replaces any non-finite field with its neutral rest value.
    fn sanitized(self) -> Self {
        let rest = Self::default();
        let v = |x: Vec3, d: Vec3| if x.is_finite() { x } else { d };
        let f = |x: f32, d: f32| if x.is_finite() { x } else { d };
        Self {
            machine_offset: v(self.machine_offset, rest.machine_offset),
            machine_euler: v(self.machine_euler, rest.machine_euler),
            machine_scale: v(self.machine_scale, rest.machine_scale),
            rider_offset: v(self.rider_offset, rest.rider_offset),
            rider_euler: v(self.rider_euler, rest.rider_euler),
            hands_offset: v(self.hands_offset, rest.hands_offset),
            wing_flap_rad: f(self.wing_flap_rad, rest.wing_flap_rad),
            wing_span_scale: f(self.wing_span_scale, rest.wing_span_scale),
            trailing_stream_rad: f(self.trailing_stream_rad, rest.trailing_stream_rad),
            stall_flash: f(self.stall_flash, rest.stall_flash).clamp(0.0, 1.0),
        }
    }
}

/// Maps non-finite input to `0.0`.
fn finite_or_zero(x: f32) -> f32 {
    if x.is_finite() { x } else { 0.0 }
}

/// Hermite smoothstep on `0..=1`.
fn smoothstep(x: f32) -> f32 {
    let x = x.clamp(0.0, 1.0);
    x * x * (3.0 - 2.0 * x)
}

/// Volume-preserving stretch along one axis: the other two shrink by `1/sqrt`.
fn squash_stretch(stretch: f32) -> f32 {
    1.0 / stretch.max(0.05).sqrt()
}

/// Takeoff pop envelope: `0` at launch, exactly `1` at
/// [`TAKEOFF_POP_PEAK_S`], then a smooth exponential settle back to `0`.
pub fn takeoff_pop_envelope(state_time: f32) -> f32 {
    let t = finite_or_zero(state_time).max(0.0);
    let u = t / TAKEOFF_POP_PEAK_S;
    // u * e^(1 - u) peaks at exactly 1.0 when u == 1. Clamp the exponent to
    // keep huge times well-behaved.
    (u * (1.0 - u).max(-80.0).exp()).clamp(0.0, 1.0)
}

/// Joyful ramp launch: upward stretch, nose pitch-up, rider pops with hands
/// raised aloft, and a strong first wing downstroke settling into soaring.
pub fn sample_ramp_takeoff(state_time: f32, vertical_velocity: f32) -> FlightAnimSample {
    let t = finite_or_zero(state_time).max(0.0);
    let vv = finite_or_zero(vertical_velocity).clamp(-40.0, 40.0);
    let lift = (vv / 12.0).clamp(0.0, 1.0);
    let pop = takeoff_pop_envelope(t);

    // Vertical leap stretch (volume preserving).
    let stretch_y = 1.0 + 0.18 * pop * (0.6 + 0.4 * lift);
    let side = squash_stretch(stretch_y);

    // Strong first downstroke: wings start raised high and sweep down hard,
    // decaying into the regular soaring stroke amplitude.
    let stroke_decay = (-t * 2.2).exp();
    let amp = SOAR_FLAP_AMP + (TAKEOFF_STROKE_AMP - SOAR_FLAP_AMP) * stroke_decay;
    let wing_flap_rad = amp * (TAU * SOAR_FLAP_HZ * t).cos();

    FlightAnimSample {
        machine_offset: Vec3::new(0.0, 0.06 * pop, 0.0),
        machine_euler: Vec3::new(0.32 * pop + 0.12 * lift * (1.0 - stroke_decay), 0.0, 0.0),
        machine_scale: Vec3::new(side, stretch_y, side),
        rider_offset: Vec3::new(0.0, TAKEOFF_RIDER_HOP_M * pop, 0.02 * pop),
        rider_euler: Vec3::new(0.22 * pop, 0.0, 0.0),
        hands_offset: Vec3::new(0.0, 0.10 + 0.45 * pop, 0.05 * pop),
        wing_flap_rad,
        wing_span_scale: WING_SPAN_WIDE,
        trailing_stream_rad: 0.45 + 0.35 * pop + 0.2 * lift,
        stall_flash: 0.0,
    }
    .sanitized()
}

/// Normalised asymmetric wing-stroke shape for a cycle position in `0..1`.
///
/// Starts at `+1` (tips up), sweeps crisply down to `-1` over the first
/// [`SOAR_DOWNSTROKE_FRACTION`] of the cycle (power stroke), then recovers
/// slowly back to `+1` over the remaining 60%. Continuous at every seam.
pub fn soar_stroke_shape(cycle: f32) -> f32 {
    let c = finite_or_zero(cycle).rem_euclid(1.0);
    if c < SOAR_DOWNSTROKE_FRACTION {
        (PI * c / SOAR_DOWNSTROKE_FRACTION).cos()
    } else {
        -(PI * (c - SOAR_DOWNSTROKE_FRACTION) / (1.0 - SOAR_DOWNSTROKE_FRACTION)).cos()
    }
}

/// Graceful soaring glide with an asymmetric power stroke (~40% crisp
/// downstroke, ~60% recovery upstroke, `0.38..=0.52` rad sweep) that beats
/// faster and deeper while climbing, plus dynamic pitch, bank and rider lean.
pub fn sample_soar_flight(
    time_secs: f32,
    pitch_input: f32,
    steer: f32,
    glide_energy: f32,
) -> FlightAnimSample {
    let t = finite_or_zero(time_secs);
    let pitch = finite_or_zero(pitch_input).clamp(-1.0, 1.0);
    let steer = finite_or_zero(steer).clamp(-1.0, 1.0);
    let energy = finite_or_zero(glide_energy).clamp(0.0, 1.0);
    let climb = pitch.max(0.0);

    let freq = SOAR_FLAP_HZ * (1.0 + SOAR_CLIMB_FLAP_BOOST * climb);
    // Sweep amplitude stays inside the readable 0.38..=0.52 rad band: tired
    // wings sweep shallow, full energy and a hard climb sweep deep.
    let amp =
        SOAR_FLAP_AMP_MIN + (SOAR_FLAP_AMP_MAX - SOAR_FLAP_AMP_MIN) * (0.5 * energy + 0.5 * climb);
    let cycle = (freq * t).rem_euclid(1.0);
    let stroke = soar_stroke_shape(cycle);
    // Body lifts on the crisp power downstroke and sinks gently on recovery.
    let bob = if cycle < SOAR_DOWNSTROKE_FRACTION {
        (PI * cycle / SOAR_DOWNSTROKE_FRACTION).sin()
    } else {
        -0.6 * (PI * (cycle - SOAR_DOWNSTROKE_FRACTION) / (1.0 - SOAR_DOWNSTROKE_FRACTION)).sin()
    };

    FlightAnimSample {
        machine_offset: Vec3::new(0.0, 0.035 * bob, 0.0),
        machine_euler: Vec3::new(0.30 * pitch, -0.12 * steer, -0.45 * steer),
        machine_scale: Vec3::ONE,
        rider_offset: Vec3::new(0.06 * steer, 0.015 * bob - 0.03 * climb, -0.04),
        // Superhero lean: forward tilt, deeper when diving, into the bank.
        rider_euler: Vec3::new(-0.25 + 0.15 * pitch, -0.08 * steer, -0.22 * steer),
        hands_offset: Vec3::new(0.05 * steer, 0.04 + 0.05 * climb, -0.28),
        wing_flap_rad: amp * stroke,
        wing_span_scale: WING_SPAN_WIDE,
        trailing_stream_rad: 0.6 + 0.08 * stroke - 0.1 * pitch,
        stall_flash: 0.0,
    }
    .sanitized()
}

/// Sleek nose-down aero tuck with wings swept back tight, the rider hunkered
/// flat, and a high-speed micro-vibration that grows with speed.
pub fn sample_dive_tuck(time_secs: f32, speed_mps: f32) -> FlightAnimSample {
    let t = finite_or_zero(time_secs);
    let s = (finite_or_zero(speed_mps).max(0.0) / DIVE_FULL_SPEED_MPS).clamp(0.0, 1.0);

    let vib_amp = 0.003 + 0.012 * s;
    let vib_a = (TAU * 31.0 * t).sin();
    let vib_b = (TAU * 47.0 * t + 1.3).sin();

    // Sleek stretch along the forward (Z) axis.
    let stretch_z = 1.0 + 0.12 * s;
    let side = squash_stretch(stretch_z);

    FlightAnimSample {
        machine_offset: Vec3::new(vib_amp * vib_b * 0.5, vib_amp * vib_a, 0.0),
        machine_euler: Vec3::new(
            -0.55 - 0.15 * s + 0.6 * vib_amp * vib_b,
            0.0,
            0.8 * vib_amp * vib_a,
        ),
        machine_scale: Vec3::new(side, side, stretch_z),
        rider_offset: Vec3::new(0.0, -0.12 - 0.03 * s, -0.05),
        rider_euler: Vec3::new(-0.6 - 0.1 * s, 0.0, 0.0),
        hands_offset: Vec3::new(0.0, -0.06, 0.25 + 0.05 * s),
        // Tight tucked sweep: small fast tremble around a swept-back bias.
        wing_flap_rad: -0.22 + 0.06 * (TAU * 6.0 * t).sin() + 0.4 * vib_amp * vib_a,
        wing_span_scale: WING_SPAN_TUCKED,
        trailing_stream_rad: (1.0 + 0.4 * s + 2.0 * vib_amp * vib_b).min(PI * 0.5),
        stall_flash: 0.0,
    }
    .sanitized()
}

/// Low-lift intensity in `0..=1`: rises as glide energy drops below
/// [`LOW_LIFT_THRESHOLD`]; always `1.0` when stalled.
pub fn low_lift_intensity(glide_energy: f32, stalled: bool) -> f32 {
    if stalled {
        return 1.0;
    }
    let energy = finite_or_zero(glide_energy).clamp(0.0, 1.0);
    smoothstep((LOW_LIFT_THRESHOLD - energy) / LOW_LIFT_THRESHOLD)
}

/// Frantic low-lift / stall flutter: ~9.5 Hz wing flutter, asymmetric roll
/// shudder, a flailing rider and a crisp pulsing 6–8 Hz warning flash.
pub fn sample_low_lift_or_stall(
    time_secs: f32,
    glide_energy: f32,
    stalled: bool,
) -> FlightAnimSample {
    let t = finite_or_zero(time_secs);
    let intensity = low_lift_intensity(glide_energy, stalled);
    // Even with some energy left the flutter is visible; it worsens to stall.
    let severity = 0.35 + 0.65 * intensity;

    let flutter = (TAU * STALL_FLUTTER_HZ * t).sin();
    let wing_amp = STALL_FLUTTER_AMP * (1.0 + 0.5 * intensity);

    // Rear-readable roll buffet: incommensurate, slightly lopsided (non-zero
    // mean) shudder normalised to `-1..=1`, scaled from 0.10 rad at onset to
    // 0.24 rad when fully stalled.
    let shudder = (((TAU * 7.3 * t).sin() + 0.55 * (TAU * 11.1 * t + 0.7).sin() + 0.25) / 1.8)
        .clamp(-1.0, 1.0);
    let roll_amp = STALL_ROLL_MIN_RAD + (STALL_ROLL_MAX_RAD - STALL_ROLL_MIN_RAD) * intensity;
    let wobble_pitch = (TAU * 5.2 * t + 0.4).sin();
    let nose_drop = if stalled { -0.22 } else { -0.08 * intensity };
    // Wings sag below the flutter centre as lift collapses.
    let wing_droop = if stalled { -0.18 } else { -0.06 * intensity };

    let bob = (TAU * 4.5 * t).sin();
    let wave = (TAU * 3.2 * t).sin();

    // Crisp pulse: sharpened raised sine at 6–8 Hz, gated by intensity.
    let flash_hz = STALL_FLASH_MIN_HZ + (STALL_FLASH_MAX_HZ - STALL_FLASH_MIN_HZ) * intensity;
    let raised = 0.5 + 0.5 * (TAU * flash_hz * t).sin();
    let crisp = raised * raised * raised;
    let stall_flash = (intensity * crisp).clamp(0.0, 1.0);

    FlightAnimSample {
        machine_offset: Vec3::new(
            0.015 * severity * shudder,
            0.03 * severity * bob - 0.04 * intensity,
            0.0,
        ),
        machine_euler: Vec3::new(
            nose_drop + 0.06 * severity * wobble_pitch,
            0.03 * severity * (TAU * 3.7 * t).sin(),
            roll_amp * shudder,
        ),
        machine_scale: Vec3::ONE,
        rider_offset: Vec3::new(0.03 * severity * wave, 0.06 * severity * bob, 0.0),
        rider_euler: Vec3::new(0.1 * severity * bob, 0.0, -0.18 * severity * wave),
        hands_offset: Vec3::new(
            0.25 * severity * wave,
            0.25 + 0.12 * severity * (TAU * 6.4 * t).sin().abs(),
            0.05 * severity * bob,
        ),
        wing_flap_rad: wing_droop + wing_amp * flutter,
        wing_span_scale: 1.05 - 0.1 * intensity,
        trailing_stream_rad: 0.3 + 0.25 * severity * (TAU * 5.0 * t).sin(),
        stall_flash,
    }
    .sanitized()
}

#[cfg(test)]
mod tests {
    use super::*;

    const EPS: f32 = 1e-5;

    /// Samples `f` over `duration` seconds at `rate` Hz.
    fn sweep(
        duration: f32,
        rate: f32,
        f: impl Fn(f32) -> FlightAnimSample,
    ) -> Vec<FlightAnimSample> {
        let n = (duration * rate) as usize;
        (0..n).map(|i| f(i as f32 / rate)).collect()
    }

    fn zero_crossings(values: impl Iterator<Item = f32>) -> usize {
        let v: Vec<f32> = values.collect();
        v.windows(2)
            .filter(|w| (w[0] < 0.0) != (w[1] < 0.0))
            .count()
    }

    fn peak_abs(values: impl Iterator<Item = f32>) -> f32 {
        values.fold(0.0_f32, |m, x| m.max(x.abs()))
    }

    fn estimated_hz(
        samples: &[FlightAnimSample],
        duration: f32,
        pick: fn(&FlightAnimSample) -> f32,
    ) -> f32 {
        zero_crossings(samples.iter().map(pick)) as f32 / (2.0 * duration)
    }

    #[test]
    fn takeoff_pop_peaks_at_hop_height() {
        let peak = sample_ramp_takeoff(TAKEOFF_POP_PEAK_S, 10.0);
        assert!((peak.rider_offset.y - TAKEOFF_RIDER_HOP_M).abs() < EPS);
        assert!((takeoff_pop_envelope(TAKEOFF_POP_PEAK_S) - 1.0).abs() < EPS);
        // The peak is the maximum of the envelope.
        for i in 0..400 {
            let t = i as f32 * 0.005;
            assert!(sample_ramp_takeoff(t, 10.0).rider_offset.y <= TAKEOFF_RIDER_HOP_M + EPS);
        }
    }

    #[test]
    fn takeoff_starts_neutral_and_settles() {
        let start = sample_ramp_takeoff(0.0, 10.0);
        assert!(start.rider_offset.y.abs() < EPS);
        assert!((start.machine_scale.y - 1.0).abs() < EPS);
        let late = sample_ramp_takeoff(3.0, 10.0);
        assert!(late.rider_offset.y < 0.01);
        assert!((late.machine_scale.y - 1.0).abs() < 0.01);
        assert!(late.hands_offset.y < 0.15);
    }

    #[test]
    fn takeoff_stretches_up_pitches_nose_and_raises_hands() {
        let s = sample_ramp_takeoff(TAKEOFF_POP_PEAK_S, 12.0);
        assert!(s.machine_scale.y > 1.1);
        assert!(s.machine_scale.x < 1.0 && s.machine_scale.z < 1.0);
        // Roughly volume preserving.
        let vol = s.machine_scale.x * s.machine_scale.y * s.machine_scale.z;
        assert!((vol - 1.0).abs() < 1e-3);
        assert!(s.machine_euler.x > 0.25, "nose should pitch up");
        assert!(s.hands_offset.y > 0.5, "hands raised aloft");
        assert!((s.wing_span_scale - WING_SPAN_WIDE).abs() < EPS);
        // More vertical velocity -> taller stretch.
        let weak = sample_ramp_takeoff(TAKEOFF_POP_PEAK_S, 0.0);
        assert!(s.machine_scale.y > weak.machine_scale.y);
    }

    #[test]
    fn takeoff_has_strong_first_downstroke() {
        let up = sample_ramp_takeoff(0.0, 10.0);
        assert!(
            (up.wing_flap_rad - TAKEOFF_STROKE_AMP).abs() < EPS,
            "wings start raised"
        );
        let half_cycle = 0.5 / SOAR_FLAP_HZ;
        let down = sample_ramp_takeoff(half_cycle, 10.0);
        assert!(
            down.wing_flap_rad < -0.6,
            "strong downstroke: {}",
            down.wing_flap_rad
        );
        // Stroke is stronger than a regular soaring stroke.
        let soar_peak = peak_abs(
            sweep(2.0, 240.0, |t| sample_soar_flight(t, 0.0, 0.0, 1.0))
                .iter()
                .map(|s| s.wing_flap_rad),
        );
        assert!(down.wing_flap_rad.abs() > soar_peak);
    }

    #[test]
    fn soar_flap_runs_near_2_8_hz() {
        let samples = sweep(4.0, 480.0, |t| sample_soar_flight(t, 0.0, 0.0, 1.0));
        let hz = estimated_hz(&samples, 4.0, |s| s.wing_flap_rad);
        assert!((hz - SOAR_FLAP_HZ).abs() < 0.2, "soar flap {hz} Hz");
        assert!((samples[0].wing_span_scale - WING_SPAN_WIDE).abs() < EPS);
        assert_eq!(samples[0].stall_flash, 0.0);
    }

    #[test]
    fn soar_climb_strengthens_flap_cadence_and_amplitude() {
        let level = sweep(4.0, 480.0, |t| sample_soar_flight(t, 0.0, 0.0, 1.0));
        let climb = sweep(4.0, 480.0, |t| sample_soar_flight(t, 1.0, 0.0, 1.0));
        let level_hz = estimated_hz(&level, 4.0, |s| s.wing_flap_rad);
        let climb_hz = estimated_hz(&climb, 4.0, |s| s.wing_flap_rad);
        assert!(climb_hz > level_hz + 0.5, "{climb_hz} vs {level_hz}");
        let level_amp = peak_abs(level.iter().map(|s| s.wing_flap_rad));
        let climb_amp = peak_abs(climb.iter().map(|s| s.wing_flap_rad));
        assert!(climb_amp > level_amp + 0.05, "{climb_amp} vs {level_amp}");
        // Climbing pitches the nose up; diving input pitches it down.
        assert!(climb[0].machine_euler.x > 0.0);
        assert!(sample_soar_flight(0.0, -1.0, 0.0, 1.0).machine_euler.x < 0.0);
    }

    #[test]
    fn soar_steer_is_mirror_symmetric() {
        for &t in &[0.0, 0.13, 0.77, 2.4] {
            for &steer in &[0.25, 0.6, 1.0] {
                let r = sample_soar_flight(t, 0.3, steer, 0.8);
                let l = sample_soar_flight(t, 0.3, -steer, 0.8);
                assert!((r.machine_euler.x - l.machine_euler.x).abs() < EPS);
                assert!((r.machine_euler.y + l.machine_euler.y).abs() < EPS);
                assert!((r.machine_euler.z + l.machine_euler.z).abs() < EPS);
                assert!((r.rider_euler.z + l.rider_euler.z).abs() < EPS);
                assert!((r.rider_offset.x + l.rider_offset.x).abs() < EPS);
                assert!((r.hands_offset.x + l.hands_offset.x).abs() < EPS);
                assert!((r.wing_flap_rad - l.wing_flap_rad).abs() < EPS);
                assert!((r.rider_offset.y - l.rider_offset.y).abs() < EPS);
            }
        }
        // Right turn banks right (negative roll) and the rider leans with it.
        let right = sample_soar_flight(0.0, 0.0, 1.0, 1.0);
        assert!(right.machine_euler.z < 0.0 && right.rider_euler.z < 0.0);
        // Neutral steer means no bank.
        assert!(sample_soar_flight(0.5, 0.0, 0.0, 1.0).machine_euler.z.abs() < EPS);
    }

    #[test]
    fn soar_rider_superhero_lean_and_low_energy_softens_flap() {
        let s = sample_soar_flight(0.0, 0.0, 0.0, 1.0);
        assert!(s.rider_euler.x < -0.2, "rider leans forward");
        assert!(s.hands_offset.z < -0.2, "arms stretched forward");
        let full = peak_abs(
            sweep(2.0, 480.0, |t| sample_soar_flight(t, 0.0, 0.0, 1.0))
                .iter()
                .map(|s| s.wing_flap_rad),
        );
        let tired = peak_abs(
            sweep(2.0, 480.0, |t| sample_soar_flight(t, 0.0, 0.0, 0.0))
                .iter()
                .map(|s| s.wing_flap_rad),
        );
        assert!(tired < full);
    }

    #[test]
    fn dive_tucks_wings_and_noses_down() {
        let s = sample_dive_tuck(0.4, 45.0);
        assert!((s.wing_span_scale - WING_SPAN_TUCKED).abs() < EPS);
        assert!(s.machine_euler.x < -0.5, "nose down");
        assert!(s.rider_offset.y < -0.1, "rider hunkered");
        assert!(s.rider_euler.x < -0.5);
        assert!(s.hands_offset.z > 0.2, "hands swept back");
        assert!(s.machine_scale.z > 1.0 && s.machine_scale.x < 1.0);
        assert_eq!(s.stall_flash, 0.0);
        // Tight sweep: wing stroke stays small and swept back.
        let samples = sweep(2.0, 480.0, |t| sample_dive_tuck(t, 60.0));
        assert!(
            samples
                .iter()
                .all(|s| s.wing_flap_rad < 0.0 && s.wing_flap_rad > -0.4)
        );
    }

    #[test]
    fn dive_vibration_grows_with_speed() {
        let slow = sweep(1.0, 1000.0, |t| sample_dive_tuck(t, 5.0));
        let fast = sweep(1.0, 1000.0, |t| sample_dive_tuck(t, 60.0));
        let slow_amp = peak_abs(slow.iter().map(|s| s.machine_offset.y));
        let fast_amp = peak_abs(fast.iter().map(|s| s.machine_offset.y));
        assert!(fast_amp > slow_amp * 2.0, "{fast_amp} vs {slow_amp}");
        assert!(fast_amp < 0.03, "micro, not macro: {fast_amp}");
        assert!(
            fast[0].machine_euler.x < slow[0].machine_euler.x,
            "steeper at speed"
        );
    }

    #[test]
    fn stall_flutter_runs_near_9_5_hz_and_exceeds_soaring() {
        let stall = sweep(4.0, 960.0, |t| sample_low_lift_or_stall(t, 0.0, true));
        let soar = sweep(4.0, 960.0, |t| sample_soar_flight(t, 0.0, 0.0, 1.0));
        let stall_hz = estimated_hz(&stall, 4.0, |s| s.wing_flap_rad);
        let soar_hz = estimated_hz(&soar, 4.0, |s| s.wing_flap_rad);
        assert!(
            (stall_hz - STALL_FLUTTER_HZ).abs() < 0.3,
            "stall {stall_hz} Hz"
        );
        assert!(stall_hz > soar_hz * 3.0);
        let stall_amp = peak_abs(stall.iter().map(|s| s.wing_flap_rad));
        let soar_amp = peak_abs(soar.iter().map(|s| s.wing_flap_rad));
        assert!(stall_amp > soar_amp);
    }

    #[test]
    fn soar_stroke_is_asymmetric_40_60() {
        // Shape seams are continuous and hit the extremes.
        assert!((soar_stroke_shape(0.0) - 1.0).abs() < EPS);
        assert!((soar_stroke_shape(SOAR_DOWNSTROKE_FRACTION) + 1.0).abs() < EPS);
        assert!((soar_stroke_shape(0.9999) - 1.0).abs() < 1e-3);
        // Measure time spent moving down vs up over whole cycles.
        let rate = 2000.0;
        let samples = sweep(5.0 / SOAR_FLAP_HZ, rate, |t| {
            sample_soar_flight(t, 0.0, 0.0, 1.0)
        });
        let (mut down, mut up) = (0usize, 0usize);
        for w in samples.windows(2) {
            if w[1].wing_flap_rad < w[0].wing_flap_rad {
                down += 1;
            } else {
                up += 1;
            }
        }
        let frac = down as f32 / (down + up) as f32;
        assert!((frac - 0.4).abs() < 0.02, "downstroke fraction {frac}");
        // Downstroke peak angular speed is crisper than the recovery.
        let speeds: Vec<f32> = samples
            .windows(2)
            .map(|w| (w[1].wing_flap_rad - w[0].wing_flap_rad) * rate)
            .collect();
        let max_down = speeds.iter().cloned().fold(0.0_f32, f32::min).abs();
        let max_up = speeds.iter().cloned().fold(0.0_f32, f32::max);
        assert!(max_down > max_up * 1.3, "{max_down} vs {max_up}");
    }

    #[test]
    fn soar_sweep_stays_in_band() {
        for &pitch in &[-1.0, 0.0, 0.5, 1.0] {
            for &energy in &[0.0, 0.5, 1.0] {
                let amp = peak_abs(
                    sweep(2.0, 1000.0, |t| sample_soar_flight(t, pitch, 0.0, energy))
                        .iter()
                        .map(|s| s.wing_flap_rad),
                );
                assert!(
                    (SOAR_FLAP_AMP_MIN - EPS..=SOAR_FLAP_AMP_MAX + EPS).contains(&amp),
                    "pitch {pitch} energy {energy}: {amp}"
                );
            }
        }
    }

    #[test]
    fn stall_roll_buffet_spans_onset_to_full_band() {
        let roll_peak = |energy: f32, stalled: bool| {
            peak_abs(
                sweep(6.0, 1000.0, |t| {
                    sample_low_lift_or_stall(t, energy, stalled)
                })
                .iter()
                .map(|s| s.machine_euler.z),
            )
        };
        let onset = roll_peak(LOW_LIFT_THRESHOLD, false);
        let full = roll_peak(0.0, true);
        assert!(
            onset <= STALL_ROLL_MIN_RAD + EPS && onset > 0.085,
            "onset {onset}"
        );
        assert!(
            full <= STALL_ROLL_MAX_RAD + EPS && full > 0.2,
            "full {full}"
        );
    }

    #[test]
    fn stall_droops_wings_below_low_lift() {
        let mean_flap = |stalled: bool, energy: f32| {
            let s = sweep(4.0, 1000.0, |t| {
                sample_low_lift_or_stall(t, energy, stalled)
            });
            s.iter().map(|x| x.wing_flap_rad).sum::<f32>() / s.len() as f32
        };
        let stalled = mean_flap(true, 0.0);
        let low = mean_flap(false, 0.3);
        assert!(stalled < -0.1, "stalled wings sag: {stalled}");
        assert!(stalled < low);
        assert!(
            sample_low_lift_or_stall(0.0, 0.0, true).machine_euler.x
                < sample_low_lift_or_stall(0.0, 0.3, false).machine_euler.x
        );
    }

    #[test]
    fn stall_flash_pulses_between_6_and_8_hz() {
        let duration = 4.0;
        let full = sweep(duration, 1000.0, |t| sample_low_lift_or_stall(t, 0.0, true));
        let max = full.iter().map(|s| s.stall_flash).fold(0.0_f32, f32::max);
        let min = full.iter().map(|s| s.stall_flash).fold(1.0_f32, f32::min);
        assert!(max > 0.95 && min < 0.05, "flash range {min}..{max}");
        assert!(full.iter().all(|s| (0.0..=1.0).contains(&s.stall_flash)));
        // Count pulses: rising crossings of 0.5.
        let pulses = |samples: &[FlightAnimSample]| {
            samples
                .windows(2)
                .filter(|w| w[0].stall_flash < 0.5 && w[1].stall_flash >= 0.5)
                .count() as f32
                / duration
        };
        let stall_hz = pulses(&full);
        assert!(
            (stall_hz - STALL_FLASH_MAX_HZ).abs() < 0.5,
            "stall flash {stall_hz} Hz"
        );
        let onset = sweep(duration, 1000.0, |t| {
            sample_low_lift_or_stall(t, 0.12, false)
        });
        let onset_max = onset.iter().map(|s| s.stall_flash).fold(0.0_f32, f32::max);
        assert!(onset_max > 0.2 && onset_max < max);
        let peaks = onset
            .windows(3)
            .filter(|w| {
                w[1].stall_flash > w[0].stall_flash
                    && w[1].stall_flash >= w[2].stall_flash
                    && w[1].stall_flash > 0.05
            })
            .count() as f32
            / duration;
        assert!(
            (STALL_FLASH_MIN_HZ - 0.5..=STALL_FLASH_MAX_HZ + 0.5).contains(&peaks),
            "onset flash {peaks} Hz"
        );
    }

    #[test]
    fn stall_flash_off_with_healthy_energy_and_ramps_as_it_drains() {
        let healthy = sweep(2.0, 500.0, |t| sample_low_lift_or_stall(t, 0.8, false));
        assert!(healthy.iter().all(|s| s.stall_flash == 0.0));
        assert_eq!(low_lift_intensity(LOW_LIFT_THRESHOLD, false), 0.0);
        assert!(low_lift_intensity(0.2, false) < low_lift_intensity(0.05, false));
        assert_eq!(low_lift_intensity(0.9, true), 1.0);
    }

    #[test]
    fn stall_shudder_is_asymmetric_and_rider_flails() {
        let samples = sweep(4.0, 500.0, |t| sample_low_lift_or_stall(t, 0.0, true));
        let mean_roll: f32 =
            samples.iter().map(|s| s.machine_euler.z).sum::<f32>() / samples.len() as f32;
        assert!(
            mean_roll > 0.01,
            "roll shudder should be lopsided: {mean_roll}"
        );
        let roll_max = samples
            .iter()
            .map(|s| s.machine_euler.z)
            .fold(f32::MIN, f32::max);
        let roll_min = samples
            .iter()
            .map(|s| s.machine_euler.z)
            .fold(f32::MAX, f32::min);
        assert!((roll_max + roll_min).abs() > 0.02, "asymmetric extremes");
        let hand_swing = peak_abs(samples.iter().map(|s| s.hands_offset.x));
        assert!(hand_swing > 0.2, "balance wave");
        let rider_bob = peak_abs(samples.iter().map(|s| s.rider_offset.y));
        assert!(rider_bob > 0.04);
        assert!(samples[0].machine_euler.x < 0.0, "stall drops the nose");
    }

    #[test]
    fn progression_soar_to_low_lift_to_stall_intensifies() {
        let amp = |f: &dyn Fn(f32) -> FlightAnimSample| {
            peak_abs((0..2000).map(|i| f(i as f32 / 1000.0).wing_flap_rad))
        };
        let soar = amp(&|t| sample_soar_flight(t, 0.0, 0.0, 0.5));
        let low = amp(&|t| sample_low_lift_or_stall(t, 0.2, false));
        let stall = amp(&|t| sample_low_lift_or_stall(t, 0.0, true));
        assert!(soar < low && low < stall, "{soar} < {low} < {stall}");
    }

    #[test]
    fn all_samplers_are_nan_safe() {
        let bad = [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, 1.0e30, -1.0e30];
        for &a in &bad {
            for &b in &bad {
                assert!(sample_ramp_takeoff(a, b).is_finite());
                assert!(sample_soar_flight(a, b, a, b).is_finite());
                assert!(sample_soar_flight(1.0, a, b, a).is_finite());
                assert!(sample_dive_tuck(a, b).is_finite());
                assert!(sample_low_lift_or_stall(a, b, true).is_finite());
                assert!(sample_low_lift_or_stall(a, b, false).is_finite());
                assert!((0.0..=1.0).contains(&sample_low_lift_or_stall(a, b, true).stall_flash));
            }
        }
        // NaN input behaves like zero input.
        assert_eq!(
            sample_soar_flight(f32::NAN, f32::NAN, f32::NAN, 0.5),
            sample_soar_flight(0.0, 0.0, 0.0, 0.5)
        );
        assert_eq!(
            sample_ramp_takeoff(f32::NAN, 5.0),
            sample_ramp_takeoff(0.0, 5.0)
        );
    }

    #[test]
    fn inputs_are_clamped() {
        assert_eq!(
            sample_soar_flight(0.3, 5.0, -9.0, 3.0),
            sample_soar_flight(0.3, 1.0, -1.0, 1.0)
        );
        assert_eq!(
            sample_dive_tuck(0.3, 500.0),
            sample_dive_tuck(0.3, DIVE_FULL_SPEED_MPS)
        );
        assert_eq!(
            sample_ramp_takeoff(-2.0, 1.0),
            sample_ramp_takeoff(0.0, 1.0)
        );
    }
}
