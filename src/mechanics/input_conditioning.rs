//! Pure-Rust input conditioning for keyboard + gamepad control.
//!
//! Turns raw device readings into a crisp, arcade-feeling [`RiderInput`]:
//! - Gamepad sticks get a deadzone-rescaled power curve for fine low-end control.
//! - Digital keyboard steering ramps up smoothly (gentle taps, fast full lock) and
//!   snaps instantly on release or direction reversal.
//! - Action releases and spin presses are buffered briefly so physics can fire them
//!   the moment a landing or cooldown completes.
//! - Keyboard pitch can be inverted without affecting gamepad flight feel.
//!
//! No OS APIs are used; this module is WASM-safe and fully testable headlessly.

use bevy::prelude::*;

use crate::physics::RiderInput;

/// Raw, unconditioned per-frame device readings.
#[derive(Debug, Clone, Copy, Default)]
pub struct RawControlInput {
    /// Digital keyboard steer in `[-1.0, 1.0]` (typically -1, 0 or +1).
    pub key_steer: f32,
    /// Digital keyboard pitch in `[-1.0, 1.0]` (`+1.0` = nose up).
    pub key_pitch: f32,
    /// Analog gamepad stick X in `[-1.0, 1.0]`.
    pub pad_steer: f32,
    /// Analog gamepad stick Y in `[-1.0, 1.0]`.
    pub pad_pitch: f32,
    pub action_held: bool,
    pub action_just_released: bool,
    pub spin_pressed: bool,
    pub spin_just_pressed: bool,
}

/// Human-tunable input response parameters.
#[derive(Debug, Clone, Copy, PartialEq, serde::Deserialize)]
pub struct InputTuning {
    /// Units/second keyboard steer ramps toward full lock.
    pub key_steer_rise_rate: f32,
    /// Units/second keyboard steer returns to center (or reverses).
    pub key_steer_release_rate: f32,
    /// Response curve for short digital taps. A sustained press still reaches full lock.
    pub key_steer_exponent: f32,
    /// Ground steering retained at top speed. Drifting and flight use their own turn rates.
    pub high_speed_authority: f32,
    /// Units/second keyboard pitch ramps toward full deflection.
    pub key_pitch_rise_rate: f32,
    /// Radial-free per-axis stick deadzone in `[0.0, 1.0)`.
    pub pad_deadzone: f32,
    /// Power-curve exponent applied after deadzone rescale (`1.0` = linear).
    pub pad_curve_exponent: f32,
    /// How long an action release stays buffered.
    pub action_release_buffer_secs: f32,
    /// How long a spin press stays buffered.
    pub spin_buffer_secs: f32,
}

impl Default for InputTuning {
    fn default() -> Self {
        #[derive(serde::Deserialize)]
        struct Tuning {
            input_conditioning: InputTuning,
        }
        static TUNING: std::sync::OnceLock<InputTuning> = std::sync::OnceLock::new();
        *TUNING.get_or_init(|| {
            serde_json::from_str::<Tuning>(include_str!("../../assets/data/drift_and_rails.json"))
                .expect("valid input conditioning")
                .input_conditioning
        })
    }
}

/// Per-player stateful input conditioner.
#[derive(Component, Debug, Clone)]
pub struct InputConditioner {
    pub steer_smoothed: f32,
    pub pitch_smoothed: f32,
    pub action_release_buffer: f32,
    pub spin_buffer: f32,
    pub invert_keyboard_pitch: bool,
    pub tuning: InputTuning,
}

impl Default for InputConditioner {
    fn default() -> Self {
        Self {
            steer_smoothed: 0.0,
            pitch_smoothed: 0.0,
            action_release_buffer: 0.0,
            spin_buffer: 0.0,
            invert_keyboard_pitch: false,
            tuning: InputTuning::default(),
        }
    }
}

/// Output of one conditioning step.
#[derive(Debug, Clone, Copy, Default)]
pub struct ConditionedControls {
    pub rider_input: RiderInput,
    /// Spin button is held or was pressed this frame.
    pub spin_active: bool,
    /// An action release is buffered and not yet consumed.
    pub buffered_release_pending: bool,
}

impl PartialEq for ConditionedControls {
    fn eq(&self, other: &Self) -> bool {
        let (a, b) = (&self.rider_input, &other.rider_input);
        a.steer == b.steer
            && a.pitch == b.pitch
            && a.action_held == b.action_held
            && a.action_just_released == b.action_just_released
            && self.spin_active == other.spin_active
            && self.buffered_release_pending == other.buffered_release_pending
    }
}

/// Replaces NaN/Inf with `0.0` and clamps to `[-1.0, 1.0]`.
fn sanitize_axis(v: f32) -> f32 {
    if v.is_finite() {
        v.clamp(-1.0, 1.0)
    } else {
        0.0
    }
}

/// Moves `current` toward `target` using `rise` when deflecting further in the same
/// direction and `release` when centering. Reversal snaps through zero instantly.
fn ramp_digital(current: f32, target: f32, rise: f32, release: f32, dt: f32) -> f32 {
    let current = sanitize_axis(current);
    // Instant arcade snap: opposite-sign input discards the old deflection.
    if current * target < 0.0 {
        let step = release.max(0.0) * dt;
        return (target.signum() * step).clamp(-target.abs(), target.abs());
    }
    let delta = target - current;
    let growing = target.abs() > current.abs();
    let rate = if growing { rise } else { release }.max(0.0);
    let step = rate * dt;
    if delta.abs() <= step {
        target
    } else {
        current + delta.signum() * step
    }
}

impl InputConditioner {
    /// Clears smoothing and buffers while keeping tuning and inversion preference.
    pub fn reset(&mut self) {
        self.steer_smoothed = 0.0;
        self.pitch_smoothed = 0.0;
        self.action_release_buffer = 0.0;
        self.spin_buffer = 0.0;
    }

    /// Flips keyboard pitch inversion and returns the new state.
    pub fn toggle_pitch_inversion(&mut self) -> bool {
        self.invert_keyboard_pitch = !self.invert_keyboard_pitch;
        self.invert_keyboard_pitch
    }

    /// Deadzone-rescaled smooth power curve. Returns `0.0` inside the deadzone,
    /// `±1.0` at full deflection, and is monotonic in between. NaN/Inf-safe.
    pub fn shape_stick_axis(&self, raw: f32) -> f32 {
        let x = sanitize_axis(raw);
        let dz = if self.tuning.pad_deadzone.is_finite() {
            self.tuning.pad_deadzone.clamp(0.0, 0.95)
        } else {
            0.0
        };
        let exp = if self.tuning.pad_curve_exponent.is_finite() {
            self.tuning.pad_curve_exponent.max(0.1)
        } else {
            1.0
        };
        let mag = x.abs();
        if mag <= dz {
            return 0.0;
        }
        let norm = ((mag - dz) / (1.0 - dz)).clamp(0.0, 1.0);
        x.signum() * norm.powf(exp)
    }

    /// Advances smoothing/buffers by `dt` seconds and produces conditioned controls.
    pub fn step(&mut self, raw: RawControlInput, dt: f32) -> ConditionedControls {
        let dt = if dt.is_finite() {
            dt.clamp(0.0, 0.1)
        } else {
            0.0
        };
        let t = self.tuning;

        // Steering: analog stick wins whenever it is outside the deadzone.
        let pad_steer = self.shape_stick_axis(raw.pad_steer);
        self.steer_smoothed = if pad_steer != 0.0 {
            pad_steer
        } else {
            ramp_digital(
                self.steer_smoothed,
                sanitize_axis(raw.key_steer),
                t.key_steer_rise_rate,
                t.key_steer_release_rate,
                dt,
            )
        };

        // Pitch: inversion applies to keyboard only.
        let pad_pitch = self.shape_stick_axis(raw.pad_pitch);
        self.pitch_smoothed = if pad_pitch != 0.0 {
            pad_pitch
        } else {
            let mut key_pitch = sanitize_axis(raw.key_pitch);
            if self.invert_keyboard_pitch {
                key_pitch = -key_pitch;
            }
            ramp_digital(
                self.pitch_smoothed,
                key_pitch,
                t.key_pitch_rise_rate,
                t.key_steer_release_rate,
                dt,
            )
        };

        // Buffers: decay first, then re-arm on fresh edges.
        self.action_release_buffer = (self.action_release_buffer - dt).max(0.0);
        self.spin_buffer = (self.spin_buffer - dt).max(0.0);
        if !self.action_release_buffer.is_finite() {
            self.action_release_buffer = 0.0;
        }
        if !self.spin_buffer.is_finite() {
            self.spin_buffer = 0.0;
        }
        if raw.action_held {
            // A new hold cancels a pending release, including overlapping bindings.
            self.action_release_buffer = 0.0;
        } else if raw.action_just_released {
            self.action_release_buffer = t.action_release_buffer_secs.max(0.0);
        }
        if raw.spin_just_pressed {
            self.spin_buffer = t.spin_buffer_secs.max(0.0);
        }

        ConditionedControls {
            rider_input: RiderInput {
                steer: if pad_steer != 0.0 {
                    pad_steer
                } else {
                    self.steer_smoothed.signum()
                        * self.steer_smoothed.abs().powf(t.key_steer_exponent)
                },
                pitch: self.pitch_smoothed,
                action_held: raw.action_held,
                action_just_released: raw.action_just_released && !raw.action_held,
            },
            spin_active: raw.spin_pressed || raw.spin_just_pressed,
            buffered_release_pending: self.action_release_buffer > 0.0,
        }
    }

    /// Deliver a release once on ground or rail. In flight the raw edge is
    /// still available to rail coyote-time logic while awaiting touchdown.
    pub fn rider_input(
        &mut self,
        controls: ConditionedControls,
        grounded_or_grinding: bool,
    ) -> RiderInput {
        let mut input = controls.rider_input;
        if grounded_or_grinding {
            input.action_just_released |= self.consume_buffered_release();
        }
        input
    }

    /// Returns `true` (once) if an action release is still buffered.
    pub fn consume_buffered_release(&mut self) -> bool {
        let pending = self.action_release_buffer > 0.0;
        self.action_release_buffer = 0.0;
        pending
    }

    /// Returns `true` (once) if a spin press is still buffered.
    pub fn consume_buffered_spin(&mut self) -> bool {
        let pending = self.spin_buffer > 0.0;
        self.spin_buffer = 0.0;
        pending
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn keys(steer: f32, pitch: f32) -> RawControlInput {
        RawControlInput {
            key_steer: steer,
            key_pitch: pitch,
            ..default()
        }
    }

    #[test]
    fn defaults_match_spec() {
        let t = InputTuning::default();
        assert!(t.key_steer_rise_rate > 0.0 && t.key_steer_rise_rate < t.key_steer_release_rate);
        assert!(t.key_steer_exponent > 1.0);
        assert_eq!(t.pad_deadzone, 0.12);
        assert_eq!(t.pad_curve_exponent, 1.65);
        assert_eq!(t.action_release_buffer_secs, 0.11);
        assert_eq!(t.spin_buffer_secs, 0.12);
        assert!(!InputConditioner::default().invert_keyboard_pitch);
    }

    #[test]
    fn single_frame_tap_is_gentle() {
        let mut c = InputConditioner::default();
        let out = c.step(keys(1.0, 0.0), DT);
        assert!(out.rider_input.steer > 0.0);
        assert!(out.rider_input.steer < 0.35);
        let out = c.step(keys(0.0, 0.0), DT);
        assert_eq!(out.rider_input.steer, 0.0);
    }

    #[test]
    fn short_taps_leave_room_for_line_corrections() {
        let mut c = InputConditioner::default();
        let mut area = 0.;
        for i in 0..14 {
            let axis = if i < 6 { 1. } else { 0. };
            area += c.step(keys(axis, 0.), 0.01).rider_input.steer * 0.01;
        }
        let turn = (area * 2.3).to_degrees();
        assert!((1.0..3.5).contains(&turn), "60ms tap turned {turn} degrees");
    }

    #[test]
    fn sustained_hold_reaches_full_lock_within_120ms() {
        for dir in [1.0_f32, -1.0] {
            let mut c = InputConditioner::default();
            let mut elapsed = 0.0;
            let mut steer = 0.0;
            while elapsed < 0.12 {
                steer = c.step(keys(dir, 0.0), DT).rider_input.steer;
                elapsed += DT;
            }
            assert_eq!(steer, dir);
        }
    }

    #[test]
    fn countersteer_snaps_through_zero() {
        let mut c = InputConditioner::default();
        for _ in 0..20 {
            c.step(keys(1.0, 0.0), DT);
        }
        assert_eq!(c.steer_smoothed, 1.0);
        let out = c.step(keys(-1.0, 0.0), DT);
        assert!(out.rider_input.steer < 0.0, "must reverse in one frame");
        let mut frames = 1;
        while c.steer_smoothed > -1.0 {
            c.step(keys(-1.0, 0.0), DT);
            frames += 1;
        }
        assert!(frames <= 5, "reversal took {frames} frames");
        // Full +1 -> -1 reversal beats a plain 0 -> -1 ramp from rest.
        let mut rest = InputConditioner::default();
        let mut rest_frames = 0;
        while rest.steer_smoothed > -1.0 {
            rest.step(keys(-1.0, 0.0), DT);
            rest_frames += 1;
        }
        assert!(frames < rest_frames);
    }

    #[test]
    fn release_recenters_faster_than_rise() {
        let mut c = InputConditioner::default();
        for _ in 0..20 {
            c.step(keys(1.0, 0.0), DT);
        }
        let mut frames_to_center = 0;
        while c.steer_smoothed > 0.0 {
            c.step(keys(0.0, 0.0), DT);
            frames_to_center += 1;
        }
        let mut c2 = InputConditioner::default();
        let mut frames_to_full = 0;
        while c2.steer_smoothed < 1.0 {
            c2.step(keys(1.0, 0.0), DT);
            frames_to_full += 1;
        }
        assert!(frames_to_center < frames_to_full);
    }

    #[test]
    fn gamepad_deadzone_ignores_small_deflection() {
        let c = InputConditioner::default();
        for v in [0.0, 0.05, 0.1, 0.12, -0.12, -0.08] {
            assert_eq!(c.shape_stick_axis(v), 0.0, "v={v}");
        }
        assert!(c.shape_stick_axis(0.13) > 0.0);
    }

    #[test]
    fn gamepad_curve_maps_full_and_is_monotonic() {
        let c = InputConditioner::default();
        assert!((c.shape_stick_axis(1.0) - 1.0).abs() < 1e-6);
        assert!((c.shape_stick_axis(-1.0) + 1.0).abs() < 1e-6);
        let mut prev = 0.0;
        for i in 0..=100 {
            let v = c.shape_stick_axis(i as f32 / 100.0);
            assert!(v >= prev);
            assert!((c.shape_stick_axis(-(i as f32) / 100.0) + v).abs() < 1e-6);
            prev = v;
        }
        // Curve gives finer control at half deflection than linear.
        assert!(c.shape_stick_axis(0.5) < 0.5);
    }

    #[test]
    fn gamepad_overrides_keyboard_immediately() {
        let mut c = InputConditioner::default();
        let raw = RawControlInput {
            key_steer: -1.0,
            pad_steer: 1.0,
            ..default()
        };
        let out = c.step(raw, DT);
        assert!((out.rider_input.steer - 1.0).abs() < 1e-6);
    }

    #[test]
    fn pitch_inversion_affects_keyboard_only() {
        let mut c = InputConditioner::default();
        assert!(c.toggle_pitch_inversion());
        for _ in 0..30 {
            c.step(keys(0.0, 1.0), DT);
        }
        assert_eq!(c.pitch_smoothed, -1.0);

        let pad = RawControlInput {
            pad_pitch: 1.0,
            ..default()
        };
        let out = c.step(pad, DT);
        assert!((out.rider_input.pitch - 1.0).abs() < 1e-6);

        assert!(!c.toggle_pitch_inversion());
        c.reset();
        for _ in 0..30 {
            c.step(keys(0.0, 1.0), DT);
        }
        assert_eq!(c.pitch_smoothed, 1.0);
    }

    #[test]
    fn release_buffer_consumes_once() {
        let mut c = InputConditioner::default();
        let out = c.step(
            RawControlInput {
                action_just_released: true,
                ..default()
            },
            DT,
        );
        assert!(out.rider_input.action_just_released);
        assert!(out.buffered_release_pending);
        assert!(
            c.step(RawControlInput::default(), DT)
                .buffered_release_pending
        );
        assert!(c.consume_buffered_release());
        assert!(!c.consume_buffered_release());
    }

    #[test]
    fn release_buffer_expires() {
        let mut c = InputConditioner::default();
        c.step(
            RawControlInput {
                action_just_released: true,
                ..default()
            },
            DT,
        );
        let mut elapsed = 0.0;
        while elapsed < 0.11 + 0.02 {
            c.step(RawControlInput::default(), DT);
            elapsed += DT;
        }
        assert!(
            !c.step(RawControlInput::default(), DT)
                .buffered_release_pending
        );
        assert!(!c.consume_buffered_release());
    }

    #[test]
    fn spin_buffer_consumes_once_and_expires() {
        let mut c = InputConditioner::default();
        let out = c.step(
            RawControlInput {
                spin_pressed: true,
                spin_just_pressed: true,
                ..default()
            },
            DT,
        );
        assert!(out.spin_active);
        assert!(c.consume_buffered_spin());
        assert!(!c.consume_buffered_spin());

        c.step(
            RawControlInput {
                spin_just_pressed: true,
                ..default()
            },
            DT,
        );
        for _ in 0..10 {
            c.step(RawControlInput::default(), DT);
        }
        assert!(!c.consume_buffered_spin(), "0.166 s > 0.12 s buffer");
    }

    #[test]
    fn nan_and_inf_inputs_are_safe() {
        let mut c = InputConditioner::default();
        for v in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            assert_eq!(c.shape_stick_axis(v), 0.0);
            let raw = RawControlInput {
                key_steer: v,
                key_pitch: v,
                pad_steer: v,
                pad_pitch: v,
                ..default()
            };
            let out = c.step(raw, DT);
            assert!(out.rider_input.steer.is_finite());
            assert!(out.rider_input.pitch.is_finite());
            let out = c.step(keys(1.0, 1.0), v);
            assert!(out.rider_input.steer.is_finite());
            assert!(c.action_release_buffer.is_finite());
        }
        c.steer_smoothed = f32::NAN;
        let out = c.step(keys(1.0, 0.0), DT);
        assert!(out.rider_input.steer.is_finite());
    }

    #[test]
    fn outputs_stay_in_range() {
        let mut c = InputConditioner::default();
        for i in 0..300 {
            let s = ((i as f32) * 0.37).sin() * 3.0;
            let out = c.step(
                RawControlInput {
                    key_steer: s,
                    key_pitch: -s,
                    pad_steer: if i % 3 == 0 { s } else { 0.0 },
                    ..default()
                },
                DT,
            );
            assert!((-1.0..=1.0).contains(&out.rider_input.steer));
            assert!((-1.0..=1.0).contains(&out.rider_input.pitch));
        }
    }

    #[test]
    fn release_is_delivered_once_even_after_hitstop_or_landing() {
        for (frozen, airborne) in [(false, false), (true, false), (false, true)] {
            let mut c = InputConditioner::default();
            let edge = c.step(
                RawControlInput {
                    action_just_released: true,
                    ..default()
                },
                if frozen { 0.0 } else { DT },
            );
            if !frozen {
                assert!(c.rider_input(edge, !airborne).action_just_released);
            }
            let next = c.step(default(), DT);
            assert_eq!(
                c.rider_input(next, true).action_just_released,
                frozen || airborne
            );
            let next = c.step(default(), DT);
            assert!(!c.rider_input(next, true).action_just_released);
        }
    }

    #[test]
    fn holding_another_binding_suppresses_release() {
        let mut c = InputConditioner::default();
        let edge = c.step(
            RawControlInput {
                action_held: true,
                action_just_released: true,
                ..default()
            },
            DT,
        );
        assert!(!c.rider_input(edge, true).action_just_released);
        assert!(!c.consume_buffered_release());
    }

    #[test]
    fn reset_clears_state_but_keeps_preferences() {
        let mut c = InputConditioner::default();
        c.toggle_pitch_inversion();
        c.step(
            RawControlInput {
                key_steer: 1.0,
                action_just_released: true,
                spin_just_pressed: true,
                ..default()
            },
            DT,
        );
        c.reset();
        assert_eq!(c.steer_smoothed, 0.0);
        assert_eq!(c.action_release_buffer, 0.0);
        assert_eq!(c.spin_buffer, 0.0);
        assert!(c.invert_keyboard_pitch);
        assert_eq!(c.tuning, InputTuning::default());
    }

    #[test]
    fn conditioned_controls_equality() {
        let a = ConditionedControls::default();
        let mut b = a;
        assert_eq!(a, b);
        b.spin_active = true;
        assert_ne!(a, b);
    }
}
