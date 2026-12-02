//! Deterministic, WASM-safe player animation state machine.
//!
//! A Kirby Air Ride-inspired set of 15 rider/machine animation beats covering
//! ground cruising, charge/boost, airtime, stunts, landings, cannons and
//! signature flourishes.
//!
//! The machine is split into two layers:
//!
//! * [`AnimStateMachine::evaluate_target`] is a pure, stateless priority ladder
//!   that maps the current [`AnimInputs`] to the "ideal" state.
//! * [`AnimStateMachine::step`] adds hysteresis on top: minimum hold times
//!   (so one-frame pulses such as `just_landed` play out), threshold exit
//!   bands (so speed/steer jitter does not flicker), and a smoothstepped
//!   crossfade between the previous and current clip.
//!
//! Everything here is plain math with no OS APIs, so it runs identically on
//! native and `wasm32-unknown-unknown` and is fully unit-testable headlessly.

use bevy::prelude::*;

/// Upward velocity (m/s) above which an airborne rider is considered to be in
/// the takeoff phase of a jump.
pub const TAKEOFF_VERTICAL_VELOCITY: f32 = 7.5;
/// Pitch input below which an airborne rider tucks into a dive.
pub const DIVE_PITCH_THRESHOLD: f32 = -0.35;
/// Boost flash intensity above which the boost snap plays.
pub const BOOST_FLASH_THRESHOLD: f32 = 0.35;
/// Minimum charge required for the charge crouch.
pub const CHARGE_THRESHOLD: f32 = 0.08;
/// Steering magnitude that separates a straight charge from a drift carve.
pub const DRIFT_STEER_THRESHOLD: f32 = 0.45;
/// Steering magnitude below which an active drift carve exits (hysteresis).
pub const DRIFT_STEER_EXIT: f32 = 0.35;
/// Forward speed required to start a drift carve.
pub const DRIFT_MIN_SPEED: f32 = 5.0;
/// Forward speed required to enter cruise glide.
pub const CRUISE_ENTER_SPEED: f32 = 2.0;
/// Forward speed below which an active cruise glide exits (hysteresis).
pub const CRUISE_EXIT_SPEED: f32 = 1.5;
/// How long the landing impact is held after a `just_landed` pulse.
pub const LANDING_HOLD_SECS: f32 = 0.22;

/// Every animation beat the player rider/machine can be in.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
pub enum PlayerAnimState {
    #[default]
    IdleHover,
    CruiseGlide,
    DriftCarve,
    ChargeCrouch,
    BoostSnap,
    RampTakeoff,
    SoarFlight,
    DiveTuck,
    LowLiftFlutter,
    StallWobble,
    QuickSpinTwirl,
    RailGrindSurf,
    LandingImpact,
    CannonBallistic,
    SignatureFlourish,
}

impl PlayerAnimState {
    /// All states in declaration order.
    pub const ALL: [PlayerAnimState; 15] = [
        PlayerAnimState::IdleHover,
        PlayerAnimState::CruiseGlide,
        PlayerAnimState::DriftCarve,
        PlayerAnimState::ChargeCrouch,
        PlayerAnimState::BoostSnap,
        PlayerAnimState::RampTakeoff,
        PlayerAnimState::SoarFlight,
        PlayerAnimState::DiveTuck,
        PlayerAnimState::LowLiftFlutter,
        PlayerAnimState::StallWobble,
        PlayerAnimState::QuickSpinTwirl,
        PlayerAnimState::RailGrindSurf,
        PlayerAnimState::LandingImpact,
        PlayerAnimState::CannonBallistic,
        PlayerAnimState::SignatureFlourish,
    ];

    /// Snake-case identifier matching the `id` fields in `animations.json`.
    pub fn key(self) -> &'static str {
        match self {
            PlayerAnimState::IdleHover => "idle_hover",
            PlayerAnimState::CruiseGlide => "cruise_glide",
            PlayerAnimState::DriftCarve => "drift_carve",
            PlayerAnimState::ChargeCrouch => "charge_crouch",
            PlayerAnimState::BoostSnap => "boost_snap",
            PlayerAnimState::RampTakeoff => "ramp_takeoff",
            PlayerAnimState::SoarFlight => "soar_flight",
            PlayerAnimState::DiveTuck => "dive_tuck",
            PlayerAnimState::LowLiftFlutter => "low_lift_flutter",
            PlayerAnimState::StallWobble => "stall_wobble",
            PlayerAnimState::QuickSpinTwirl => "quick_spin_twirl",
            PlayerAnimState::RailGrindSurf => "rail_grind_surf",
            PlayerAnimState::LandingImpact => "landing_impact",
            PlayerAnimState::CannonBallistic => "cannon_ballistic",
            PlayerAnimState::SignatureFlourish => "signature_flourish",
        }
    }

    /// Looks a state up by its `animations.json` key.
    pub fn from_key(key: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|s| s.key() == key)
    }

    /// Default crossfade duration (seconds) when blending *into* this state.
    ///
    /// Snappy beats (boost, spin, takeoff, landing) cut in fast; flowing
    /// beats (idle, cruise, soar) ease in smoothly.
    pub fn default_blend_secs(self) -> f32 {
        match self {
            PlayerAnimState::IdleHover => 0.22,
            PlayerAnimState::CruiseGlide => 0.18,
            PlayerAnimState::DriftCarve => 0.12,
            PlayerAnimState::ChargeCrouch => 0.14,
            PlayerAnimState::BoostSnap => 0.06,
            PlayerAnimState::RampTakeoff => 0.08,
            PlayerAnimState::SoarFlight => 0.24,
            PlayerAnimState::DiveTuck => 0.10,
            PlayerAnimState::LowLiftFlutter => 0.09,
            PlayerAnimState::StallWobble => 0.12,
            PlayerAnimState::QuickSpinTwirl => 0.06,
            PlayerAnimState::RailGrindSurf => 0.10,
            PlayerAnimState::LandingImpact => 0.06,
            PlayerAnimState::CannonBallistic => 0.07,
            PlayerAnimState::SignatureFlourish => 0.14,
        }
    }

    /// Minimum time (seconds) this state is held before a lower-priority
    /// target may replace it.
    pub fn min_hold_secs(self) -> f32 {
        match self {
            PlayerAnimState::IdleHover => 0.12,
            PlayerAnimState::CruiseGlide => 0.10,
            PlayerAnimState::DriftCarve => 0.12,
            PlayerAnimState::ChargeCrouch => 0.16,
            PlayerAnimState::BoostSnap => 0.15,
            PlayerAnimState::RampTakeoff => 0.14,
            PlayerAnimState::SoarFlight => 0.18,
            PlayerAnimState::DiveTuck => 0.12,
            PlayerAnimState::LowLiftFlutter => 0.12,
            PlayerAnimState::StallWobble => 0.18,
            PlayerAnimState::QuickSpinTwirl => 0.20,
            PlayerAnimState::RailGrindSurf => 0.10,
            PlayerAnimState::LandingImpact => LANDING_HOLD_SECS,
            PlayerAnimState::CannonBallistic => 0.22,
            PlayerAnimState::SignatureFlourish => 0.30,
        }
    }

    /// Priority rank used by [`AnimStateMachine::evaluate_target`]
    /// (`1` = highest priority).
    pub fn priority(self) -> u8 {
        match self {
            PlayerAnimState::CannonBallistic => 1,
            PlayerAnimState::QuickSpinTwirl => 2,
            PlayerAnimState::RailGrindSurf => 3,
            PlayerAnimState::SignatureFlourish => 4,
            PlayerAnimState::LandingImpact => 5,
            PlayerAnimState::RampTakeoff => 6,
            PlayerAnimState::StallWobble => 7,
            PlayerAnimState::LowLiftFlutter => 8,
            PlayerAnimState::DiveTuck => 9,
            PlayerAnimState::SoarFlight => 10,
            PlayerAnimState::BoostSnap => 11,
            PlayerAnimState::ChargeCrouch => 12,
            PlayerAnimState::DriftCarve => 13,
            PlayerAnimState::CruiseGlide => 14,
            PlayerAnimState::IdleHover => 15,
        }
    }

    /// Whether this state represents the machine being off the ground.
    pub fn is_airborne(self) -> bool {
        matches!(
            self,
            PlayerAnimState::RampTakeoff
                | PlayerAnimState::SoarFlight
                | PlayerAnimState::DiveTuck
                | PlayerAnimState::LowLiftFlutter
                | PlayerAnimState::StallWobble
                | PlayerAnimState::CannonBallistic
        )
    }

    /// States allowed to cut through any active minimum hold
    /// (spin, cannon and launches always read instantly).
    fn interrupts_hold(self) -> bool {
        matches!(
            self,
            PlayerAnimState::CannonBallistic
                | PlayerAnimState::QuickSpinTwirl
                | PlayerAnimState::RampTakeoff
        )
    }
}

/// Per-frame gameplay snapshot that drives the animation state machine.
#[derive(Debug, Clone, Copy, Default)]
pub struct AnimInputs {
    pub grounded: bool,
    pub forward_speed: f32,
    pub cruise_speed: f32,
    pub vertical_velocity: f32,
    pub steer: f32,
    pub pitch_input: f32,
    pub action_held: bool,
    pub charge: f32,
    pub boost_flash: f32,
    pub is_grinding: bool,
    pub is_spinning: bool,
    pub in_cannon: bool,
    pub low_lift: bool,
    pub stalled: bool,
    pub just_launched: bool,
    pub just_landed: bool,
    pub signature_active: bool,
}

/// Discrete event emitted by [`AnimStateMachine::step`] when the state changes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AnimTransition {
    pub from: PlayerAnimState,
    pub to: PlayerAnimState,
}

/// Animation state machine component attached to the player entity.
#[derive(Component, Debug, Clone)]
pub struct AnimStateMachine {
    /// State currently blending in / playing.
    pub current: PlayerAnimState,
    /// State being blended out of.
    pub previous: PlayerAnimState,
    /// Seconds spent in `current`.
    pub state_time: f32,
    /// Linear crossfade progress `0.0..=1.0` from `previous` to `current`.
    pub blend_progress: f32,
    /// Crossfade duration in seconds for the active blend.
    pub blend_duration: f32,
    /// Remaining minimum hold before lower-priority targets may take over.
    pub min_hold_remaining: f32,
}

impl Default for AnimStateMachine {
    fn default() -> Self {
        let initial = PlayerAnimState::default();
        Self {
            current: initial,
            previous: initial,
            state_time: 0.0,
            blend_progress: 1.0,
            blend_duration: initial.default_blend_secs(),
            min_hold_remaining: 0.0,
        }
    }
}

#[inline]
fn finite_or_zero(v: f32) -> f32 {
    if v.is_finite() { v } else { 0.0 }
}

impl AnimStateMachine {
    /// Pure priority ladder: the ideal state for `inputs`, ignoring hysteresis.
    pub fn evaluate_target(inputs: &AnimInputs) -> PlayerAnimState {
        let forward_speed = finite_or_zero(inputs.forward_speed);
        let vertical_velocity = finite_or_zero(inputs.vertical_velocity);
        let steer = finite_or_zero(inputs.steer).abs();
        let pitch = finite_or_zero(inputs.pitch_input);
        let charge = finite_or_zero(inputs.charge);
        let boost_flash = finite_or_zero(inputs.boost_flash);
        let airborne = !inputs.grounded;

        if inputs.in_cannon {
            PlayerAnimState::CannonBallistic
        } else if inputs.is_spinning {
            PlayerAnimState::QuickSpinTwirl
        } else if inputs.is_grinding {
            PlayerAnimState::RailGrindSurf
        } else if inputs.signature_active {
            PlayerAnimState::SignatureFlourish
        } else if inputs.just_landed {
            PlayerAnimState::LandingImpact
        } else if inputs.just_launched
            || (airborne && vertical_velocity > TAKEOFF_VERTICAL_VELOCITY)
        {
            PlayerAnimState::RampTakeoff
        } else if airborne && inputs.stalled {
            PlayerAnimState::StallWobble
        } else if airborne && inputs.low_lift {
            PlayerAnimState::LowLiftFlutter
        } else if airborne && pitch < DIVE_PITCH_THRESHOLD {
            PlayerAnimState::DiveTuck
        } else if airborne {
            PlayerAnimState::SoarFlight
        } else if boost_flash > BOOST_FLASH_THRESHOLD {
            PlayerAnimState::BoostSnap
        } else if inputs.action_held && charge > CHARGE_THRESHOLD && steer < DRIFT_STEER_THRESHOLD {
            PlayerAnimState::ChargeCrouch
        } else if inputs.action_held
            && steer >= DRIFT_STEER_THRESHOLD
            && forward_speed > DRIFT_MIN_SPEED
        {
            PlayerAnimState::DriftCarve
        } else if forward_speed > CRUISE_ENTER_SPEED {
            PlayerAnimState::CruiseGlide
        } else {
            PlayerAnimState::IdleHover
        }
    }

    /// Applies exit-band hysteresis so jittery inputs near a threshold keep
    /// the current flowing state instead of flickering.
    fn apply_exit_bands(&self, inputs: &AnimInputs, target: PlayerAnimState) -> PlayerAnimState {
        let forward_speed = finite_or_zero(inputs.forward_speed);
        let steer = finite_or_zero(inputs.steer).abs();
        match (self.current, target) {
            (PlayerAnimState::CruiseGlide, PlayerAnimState::IdleHover)
                if forward_speed > CRUISE_EXIT_SPEED =>
            {
                PlayerAnimState::CruiseGlide
            }
            (
                PlayerAnimState::DriftCarve,
                PlayerAnimState::CruiseGlide | PlayerAnimState::IdleHover,
            ) if inputs.grounded
                && inputs.action_held
                && steer >= DRIFT_STEER_EXIT
                && forward_speed > DRIFT_MIN_SPEED =>
            {
                PlayerAnimState::DriftCarve
            }
            _ => target,
        }
    }

    /// Advances timers by `dt` seconds and transitions if warranted.
    ///
    /// Non-finite or negative `dt` is treated as zero. Returns the transition
    /// event on the frame the state changes.
    pub fn step(&mut self, inputs: &AnimInputs, dt: f32) -> Option<AnimTransition> {
        let dt = if dt.is_finite() && dt > 0.0 { dt } else { 0.0 };

        self.state_time += dt;
        self.min_hold_remaining = (self.min_hold_remaining - dt).max(0.0);
        if self.blend_duration > f32::EPSILON {
            self.blend_progress = (self.blend_progress + dt / self.blend_duration).min(1.0);
        } else {
            self.blend_progress = 1.0;
        }

        let raw_target = Self::evaluate_target(inputs);
        let target = self.apply_exit_bands(inputs, raw_target);
        if target == self.current {
            return None;
        }

        let holding = self.min_hold_remaining > 0.0;
        let outranks = target.priority() < self.current.priority();
        if holding && !outranks && !target.interrupts_hold() {
            return None;
        }

        let transition = AnimTransition {
            from: self.current,
            to: target,
        };
        self.previous = self.current;
        self.current = target;
        self.state_time = 0.0;
        self.blend_duration = target.default_blend_secs();
        self.blend_progress = if self.blend_duration > f32::EPSILON {
            0.0
        } else {
            1.0
        };
        self.min_hold_remaining = target.min_hold_secs();
        Some(transition)
    }

    /// Smoothstepped crossfade weight of `current` (`0.0..=1.0`).
    pub fn blend_alpha(&self) -> f32 {
        let t = finite_or_zero(self.blend_progress).clamp(0.0, 1.0);
        t * t * (3.0 - 2.0 * t)
    }

    /// Whether a crossfade is still in progress.
    pub fn is_blending(&self) -> bool {
        self.blend_progress < 1.0
    }

    /// Returns the machine to its initial idle state.
    pub fn reset(&mut self) {
        *self = Self::default();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn grounded() -> AnimInputs {
        AnimInputs {
            grounded: true,
            cruise_speed: 20.0,
            ..Default::default()
        }
    }

    fn airborne() -> AnimInputs {
        AnimInputs {
            grounded: false,
            forward_speed: 18.0,
            cruise_speed: 20.0,
            ..Default::default()
        }
    }

    fn run(sm: &mut AnimStateMachine, inputs: &AnimInputs, secs: f32) -> Vec<AnimTransition> {
        let frames = (secs / DT).round() as usize;
        (0..frames).filter_map(|_| sm.step(inputs, DT)).collect()
    }

    #[test]
    fn all_contains_every_state_once_with_unique_keys() {
        let mut keys: Vec<&str> = PlayerAnimState::ALL.iter().map(|s| s.key()).collect();
        keys.sort_unstable();
        keys.dedup();
        assert_eq!(keys.len(), 15);
        for s in PlayerAnimState::ALL {
            assert_eq!(PlayerAnimState::from_key(s.key()), Some(s));
            assert!(s.key().chars().all(|c| c.is_ascii_lowercase() || c == '_'));
        }
        let mut prios: Vec<u8> = PlayerAnimState::ALL.iter().map(|s| s.priority()).collect();
        prios.sort_unstable();
        assert_eq!(prios, (1..=15).collect::<Vec<u8>>());
    }

    #[test]
    fn blend_durations_are_snappy_or_smooth() {
        use PlayerAnimState::*;
        for s in [BoostSnap, QuickSpinTwirl, RampTakeoff, LandingImpact] {
            let b = s.default_blend_secs();
            assert!((0.06..=0.10).contains(&b), "{s:?} = {b}");
        }
        for s in [IdleHover, CruiseGlide, SoarFlight] {
            let b = s.default_blend_secs();
            assert!((0.16..=0.25).contains(&b), "{s:?} = {b}");
        }
    }

    #[test]
    fn airborne_classification() {
        use PlayerAnimState::*;
        for s in [
            RampTakeoff,
            SoarFlight,
            DiveTuck,
            LowLiftFlutter,
            StallWobble,
            CannonBallistic,
        ] {
            assert!(s.is_airborne(), "{s:?}");
        }
        for s in [
            IdleHover,
            CruiseGlide,
            DriftCarve,
            ChargeCrouch,
            BoostSnap,
            LandingImpact,
        ] {
            assert!(!s.is_airborne(), "{s:?}");
        }
    }

    #[test]
    fn top_priorities_override_everything() {
        let everything = AnimInputs {
            grounded: false,
            forward_speed: 30.0,
            vertical_velocity: 12.0,
            steer: 1.0,
            pitch_input: -1.0,
            action_held: true,
            charge: 1.0,
            boost_flash: 1.0,
            is_grinding: true,
            is_spinning: true,
            in_cannon: true,
            low_lift: true,
            stalled: true,
            just_launched: true,
            just_landed: true,
            signature_active: true,
            ..Default::default()
        };
        let mut i = everything;
        let expected = [
            PlayerAnimState::CannonBallistic,
            PlayerAnimState::QuickSpinTwirl,
            PlayerAnimState::RailGrindSurf,
            PlayerAnimState::SignatureFlourish,
            PlayerAnimState::LandingImpact,
            PlayerAnimState::RampTakeoff,
            PlayerAnimState::StallWobble,
            PlayerAnimState::LowLiftFlutter,
            PlayerAnimState::DiveTuck,
            PlayerAnimState::SoarFlight,
        ];
        for (step, want) in expected.iter().enumerate() {
            assert_eq!(AnimStateMachine::evaluate_target(&i), *want, "step {step}");
            match step {
                0 => i.in_cannon = false,
                1 => i.is_spinning = false,
                2 => i.is_grinding = false,
                3 => i.signature_active = false,
                4 => i.just_landed = false,
                5 => {
                    i.just_launched = false;
                    i.vertical_velocity = 2.0;
                }
                6 => i.stalled = false,
                7 => i.low_lift = false,
                8 => i.pitch_input = 0.0,
                _ => {}
            }
        }
    }

    #[test]
    fn ground_priority_ladder() {
        let mut i = grounded();
        i.forward_speed = 10.0;
        i.boost_flash = 0.5;
        i.action_held = true;
        i.charge = 0.5;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::BoostSnap
        );
        i.boost_flash = 0.2;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::ChargeCrouch
        );
        i.steer = -0.8;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::DriftCarve
        );
        i.forward_speed = 4.0;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::CruiseGlide
        );
        i.action_held = false;
        i.forward_speed = 1.0;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::IdleHover
        );
    }

    #[test]
    fn takeoff_from_strong_upward_velocity() {
        let mut i = airborne();
        i.vertical_velocity = 8.0;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::RampTakeoff
        );
        i.vertical_velocity = 7.5;
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::SoarFlight
        );
        // Grounded upward velocity is not a takeoff.
        let mut g = grounded();
        g.vertical_velocity = 20.0;
        assert_eq!(
            AnimStateMachine::evaluate_target(&g),
            PlayerAnimState::IdleHover
        );
    }

    #[test]
    fn default_and_reset() {
        let mut sm = AnimStateMachine::default();
        assert_eq!(sm.current, PlayerAnimState::IdleHover);
        assert_eq!(sm.previous, PlayerAnimState::IdleHover);
        assert_eq!(sm.blend_alpha(), 1.0);
        assert!(!sm.is_blending());

        let mut i = grounded();
        i.forward_speed = 12.0;
        sm.step(&i, DT);
        assert_eq!(sm.current, PlayerAnimState::CruiseGlide);
        sm.reset();
        assert_eq!(sm.current, PlayerAnimState::IdleHover);
        assert_eq!(sm.state_time, 0.0);
        assert_eq!(sm.min_hold_remaining, 0.0);
        assert_eq!(sm.blend_progress, 1.0);
    }

    #[test]
    fn step_emits_transition_event_once() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 12.0;
        let t = sm.step(&i, DT);
        assert_eq!(
            t,
            Some(AnimTransition {
                from: PlayerAnimState::IdleHover,
                to: PlayerAnimState::CruiseGlide,
            })
        );
        assert_eq!(sm.previous, PlayerAnimState::IdleHover);
        assert_eq!(sm.state_time, 0.0);
        assert_eq!(sm.blend_progress, 0.0);
        assert!(sm.is_blending());
        assert_eq!(sm.step(&i, DT), None);
        assert!(sm.state_time > 0.0);
    }

    #[test]
    fn smoothstep_crossfade_progression() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 12.0;
        sm.step(&i, DT);
        let dur = PlayerAnimState::CruiseGlide.default_blend_secs();
        assert_eq!(sm.blend_duration, dur);

        let mut last = sm.blend_alpha();
        assert_eq!(last, 0.0);
        let mut alphas = vec![last];
        for _ in 0..30 {
            sm.step(&i, dur / 10.0);
            let a = sm.blend_alpha();
            assert!(a >= last, "alpha must be monotonic");
            assert!((0.0..=1.0).contains(&a));
            last = a;
            alphas.push(a);
        }
        // Halfway through, smoothstep is exactly 0.5.
        assert!((alphas[5] - 0.5).abs() < 1e-4, "{}", alphas[5]);
        // Ease-in: the first tenth moves less than linear.
        assert!(alphas[1] < 0.1);
        // Ease-out: the last tenth before completion is above linear.
        assert!(alphas[9] > 0.9);
        assert_eq!(sm.blend_alpha(), 1.0);
        assert!(!sm.is_blending());
    }

    #[test]
    fn landing_hold_hysteresis() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 15.0;
        sm.step(&i, DT);
        run(&mut sm, &i, 0.5);

        // One-frame landing pulse.
        let mut land = i;
        land.just_landed = true;
        assert_eq!(
            sm.step(&land, DT).map(|t| t.to),
            Some(PlayerAnimState::LandingImpact)
        );
        assert!((sm.min_hold_remaining - LANDING_HOLD_SECS).abs() < 1e-6);

        // Inputs now say "cruise", but the landing beat plays out.
        let mut held_frames = 0;
        while sm.current == PlayerAnimState::LandingImpact {
            sm.step(&i, DT);
            held_frames += 1;
            assert!(held_frames < 120, "landing never released");
        }
        let held_secs = held_frames as f32 * DT;
        assert!(
            (LANDING_HOLD_SECS..LANDING_HOLD_SECS + 2.0 * DT).contains(&held_secs),
            "held {held_secs}"
        );
        assert_eq!(sm.current, PlayerAnimState::CruiseGlide);
        assert_eq!(sm.previous, PlayerAnimState::LandingImpact);
    }

    #[test]
    fn landing_hold_interrupted_by_spin_cannon_and_launch() {
        for (mutate, want) in [
            (
                (|i: &mut AnimInputs| i.is_spinning = true) as fn(&mut AnimInputs),
                PlayerAnimState::QuickSpinTwirl,
            ),
            (|i| i.in_cannon = true, PlayerAnimState::CannonBallistic),
            (
                |i| {
                    i.just_launched = true;
                    i.grounded = false;
                },
                PlayerAnimState::RampTakeoff,
            ),
        ] {
            let mut sm = AnimStateMachine::default();
            let mut land = grounded();
            land.just_landed = true;
            sm.step(&land, DT);
            assert_eq!(sm.current, PlayerAnimState::LandingImpact);
            let mut i = grounded();
            mutate(&mut i);
            assert_eq!(sm.step(&i, DT).map(|t| t.to), Some(want));
        }
    }

    #[test]
    fn takeoff_hold_then_soar() {
        let mut sm = AnimStateMachine::default();
        let mut launch = airborne();
        launch.just_launched = true;
        assert_eq!(
            sm.step(&launch, DT).map(|t| t.to),
            Some(PlayerAnimState::RampTakeoff)
        );
        let cruise_air = airborne();
        // Still held on the next frames despite target being Soar.
        sm.step(&cruise_air, DT);
        assert_eq!(sm.current, PlayerAnimState::RampTakeoff);
        run(
            &mut sm,
            &cruise_air,
            PlayerAnimState::RampTakeoff.min_hold_secs(),
        );
        assert_eq!(sm.current, PlayerAnimState::SoarFlight);
    }

    #[test]
    fn cruise_exit_band_prevents_flicker() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 2.5;
        sm.step(&i, DT);
        run(&mut sm, &i, 0.3);
        assert_eq!(sm.current, PlayerAnimState::CruiseGlide);

        // Jitter between 1.6 and 2.4 must never drop to idle.
        for n in 0..120 {
            i.forward_speed = if n % 2 == 0 { 1.6 } else { 2.4 };
            assert_eq!(sm.step(&i, DT), None);
        }
        i.forward_speed = 1.0;
        assert_eq!(
            sm.step(&i, DT).map(|t| t.to),
            Some(PlayerAnimState::IdleHover)
        );
    }

    #[test]
    fn drift_exit_band() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 15.0;
        i.action_held = true;
        i.steer = 0.7;
        sm.step(&i, DT);
        run(&mut sm, &i, 0.3);
        assert_eq!(sm.current, PlayerAnimState::DriftCarve);
        // Steer eases inside the band (no charge): keep carving.
        i.steer = 0.4;
        run(&mut sm, &i, 0.3);
        assert_eq!(sm.current, PlayerAnimState::DriftCarve);
        // Below the exit band: back to cruising.
        i.steer = 0.1;
        run(&mut sm, &i, 0.3);
        assert_eq!(sm.current, PlayerAnimState::CruiseGlide);
    }

    #[test]
    fn zero_negative_and_nan_dt_are_safe() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 10.0;
        sm.step(&i, DT);
        let snapshot = sm.clone();
        for dt in [0.0, -1.0, f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            assert_eq!(sm.step(&i, dt), None);
            assert_eq!(sm.state_time, snapshot.state_time);
            assert_eq!(sm.blend_progress, snapshot.blend_progress);
            assert_eq!(sm.min_hold_remaining, snapshot.min_hold_remaining);
            assert!(sm.blend_alpha().is_finite());
        }
        // Higher-priority events still fire on a zero-dt frame.
        i.in_cannon = true;
        assert_eq!(
            sm.step(&i, 0.0).map(|t| t.to),
            Some(PlayerAnimState::CannonBallistic)
        );
    }

    #[test]
    fn nan_inputs_do_not_panic_or_misfire() {
        let i = AnimInputs {
            grounded: true,
            forward_speed: f32::NAN,
            steer: f32::NAN,
            charge: f32::NAN,
            boost_flash: f32::NAN,
            vertical_velocity: f32::NAN,
            ..Default::default()
        };
        assert_eq!(
            AnimStateMachine::evaluate_target(&i),
            PlayerAnimState::IdleHover
        );
        let mut sm = AnimStateMachine::default();
        assert_eq!(sm.step(&i, DT), None);
    }

    #[test]
    fn higher_priority_cuts_through_hold() {
        let mut sm = AnimStateMachine::default();
        let mut i = grounded();
        i.forward_speed = 10.0;
        i.action_held = true;
        i.charge = 0.5;
        sm.step(&i, DT);
        assert_eq!(sm.current, PlayerAnimState::ChargeCrouch);
        assert!(sm.min_hold_remaining > 0.0);
        // Release into a boost: higher priority, immediate despite hold.
        i.action_held = false;
        i.charge = 0.0;
        i.boost_flash = 1.0;
        assert_eq!(
            sm.step(&i, DT).map(|t| t.to),
            Some(PlayerAnimState::BoostSnap)
        );
        // Flash fades instantly but boost snap holds its beat.
        i.boost_flash = 0.0;
        sm.step(&i, DT);
        assert_eq!(sm.current, PlayerAnimState::BoostSnap);
        run(&mut sm, &i, PlayerAnimState::BoostSnap.min_hold_secs());
        assert_eq!(sm.current, PlayerAnimState::CruiseGlide);
    }

    #[test]
    fn full_lap_loop_transitions() {
        let mut sm = AnimStateMachine::default();
        let mut events = Vec::new();
        let mut push = |sm: &mut AnimStateMachine, i: AnimInputs, secs: f32| {
            events.extend(run(sm, &i, secs).into_iter().map(|t| t.to));
        };

        let g = grounded();
        push(&mut sm, g, 0.3); // idle, no event
        push(
            &mut sm,
            AnimInputs {
                forward_speed: 12.0,
                ..g
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                forward_speed: 12.0,
                action_held: true,
                charge: 0.6,
                ..g
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                forward_speed: 14.0,
                boost_flash: 1.0,
                ..g
            },
            0.3,
        );
        push(
            &mut sm,
            AnimInputs {
                just_launched: true,
                vertical_velocity: 10.0,
                ..airborne()
            },
            DT,
        );
        push(&mut sm, airborne(), 0.5);
        push(
            &mut sm,
            AnimInputs {
                pitch_input: -0.8,
                ..airborne()
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                is_spinning: true,
                ..airborne()
            },
            0.3,
        );
        push(
            &mut sm,
            AnimInputs {
                low_lift: true,
                ..airborne()
            },
            0.3,
        );
        push(
            &mut sm,
            AnimInputs {
                stalled: true,
                ..airborne()
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                just_landed: true,
                forward_speed: 12.0,
                ..g
            },
            DT,
        );
        push(
            &mut sm,
            AnimInputs {
                forward_speed: 12.0,
                ..g
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                forward_speed: 16.0,
                is_grinding: true,
                ..g
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                forward_speed: 16.0,
                action_held: true,
                steer: 0.9,
                ..g
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                in_cannon: true,
                ..airborne()
            },
            0.4,
        );
        push(
            &mut sm,
            AnimInputs {
                signature_active: true,
                ..g
            },
            0.5,
        );
        push(&mut sm, g, 0.5);

        use PlayerAnimState::*;
        assert_eq!(
            events,
            vec![
                CruiseGlide,
                ChargeCrouch,
                BoostSnap,
                RampTakeoff,
                SoarFlight,
                DiveTuck,
                QuickSpinTwirl,
                LowLiftFlutter,
                StallWobble,
                LandingImpact,
                CruiseGlide,
                RailGrindSurf,
                DriftCarve,
                CannonBallistic,
                SignatureFlourish,
                IdleHover,
            ]
        );
        // Every state was visited at least once.
        let mut visited = events.clone();
        visited.push(IdleHover);
        for s in PlayerAnimState::ALL {
            assert!(visited.contains(&s), "{s:?} never visited");
        }
    }

    #[test]
    fn deterministic_replay() {
        let script: Vec<AnimInputs> = (0..600)
            .map(|n| {
                let t = n as f32 * DT;
                AnimInputs {
                    grounded: (n / 90) % 2 == 0,
                    forward_speed: 10.0 + 8.0 * (t * 1.3).sin(),
                    vertical_velocity: 9.0 * (t * 0.7).cos(),
                    steer: (t * 2.1).sin(),
                    pitch_input: (t * 0.9).cos(),
                    action_held: n % 120 < 50,
                    charge: (n % 120) as f32 / 120.0,
                    boost_flash: if n % 150 == 0 { 1.0 } else { 0.0 },
                    just_landed: n % 180 == 0,
                    just_launched: n % 180 == 90,
                    ..Default::default()
                }
            })
            .collect();
        let play = || {
            let mut sm = AnimStateMachine::default();
            script
                .iter()
                .filter_map(|i| sm.step(i, DT))
                .collect::<Vec<_>>()
        };
        let a = play();
        assert!(!a.is_empty());
        assert_eq!(a, play());
    }
}
