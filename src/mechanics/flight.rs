//! Finite glide propulsion. The caller integrates the returned accelerations once per step.
use crate::config::MachineSpec;
use crate::physics::{HoverKinematics, RiderInput};
use bevy::prelude::Component;

/// At rail-exit speeds a fixed angular rate and a fixed response time
/// produce very large turns. Bound both by distance while leaving the
/// original steering and inertia intact at normal glide speeds.
#[derive(serde::Deserialize)]
pub struct AirHandling {
    full_steer_radius_m: f32,
    air_alignment_m: f32,
}

impl AirHandling {
    pub fn get() -> &'static Self {
        #[derive(serde::Deserialize)]
        struct Tuning {
            flight_assist: AirHandling,
        }
        static HANDLING: std::sync::OnceLock<AirHandling> = std::sync::OnceLock::new();
        HANDLING.get_or_init(|| {
            serde_json::from_str::<Tuning>(include_str!("../../assets/data/drift_and_rails.json"))
                .expect("valid glide handling")
                .flight_assist
        })
    }

    pub fn turn_rate(&self, spec: &MachineSpec, speed: f32) -> f32 {
        let base = spec.turn_rate * 0.65;
        let high_speed = speed / self.full_steer_radius_m.max(1.);
        let blend =
            ((speed - spec.cruise_speed) / (spec.cruise_speed * 0.25).max(1.)).clamp(0., 1.);
        base + (high_speed - base).max(0.) * blend
    }

    pub fn alignment_rate(&self, speed: f32) -> f32 {
        crate::mechanics::drift::AIR_TRACK_RATE.max(speed / self.air_alignment_m.max(1.))
    }
}

pub const KMH_PER_MPS: f32 = 3.6;
pub const ABSOLUTE_MAX_GLIDE_SECS: f32 = 14.0;
pub const LOW_LIFT_THRESHOLD: f32 = 0.28;
pub const STALL_THRESHOLD: f32 = 0.05;
pub const PITCH_UP_DRAIN_MULT: f32 = 1.45;
pub const GROUND_RECHARGE_PER_SEC: f32 = 1.25;
pub const SKY_RING_ENERGY_REFILL: f32 = 0.35;
pub const UPDRAFT_ENERGY_REFILL_PER_SEC: f32 = 0.45;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum FlightStatus {
    #[default]
    Grounded,
    Gliding,
    LowLift,
    Stalled,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FlightTuning {
    pub max_glide_secs: f32,
    pub lift_cap_ratio: f32,
    pub stall_speed: f32,
    pub stall_sink_accel: f32,
}

pub fn derive_flight_tuning(spec: &MachineSpec, glide_patch_bonus: f32) -> FlightTuning {
    let (default_duration, default_stall_ratio) = match spec.archetype.as_str() {
        "glider" => (9.5, 0.44),
        "soarer" => (8.0, 0.48),
        "handling" => (5.0, 0.52),
        "top_speed" => (4.2, 0.62),
        "sprinter" => (3.4, 0.60),
        "drift_boost" => (3.0, 0.65),
        "heavy" => (2.2, 0.70),
        _ => (5.5, 0.54),
    };
    let duration = if spec.max_glide_secs > 0.0 {
        spec.max_glide_secs
    } else {
        default_duration
    };
    let stall_ratio = if spec.stall_speed_ratio > 0.0 {
        spec.stall_speed_ratio.clamp(0.30, 0.85)
    } else {
        default_stall_ratio
    };
    let efficiency = (spec.glide_lift / spec.gravity.max(0.001)).clamp(0.0, 1.0);
    let base_cap = if spec.glide_lift_cap_ratio > 0.0 {
        spec.glide_lift_cap_ratio
    } else {
        0.35 + 0.65 * efficiency
    };
    FlightTuning {
        max_glide_secs: (duration + 0.4 * (efficiency - 0.5) + glide_patch_bonus.max(0.0).sqrt())
            .clamp(1.2, ABSOLUTE_MAX_GLIDE_SECS),
        lift_cap_ratio: base_cap.clamp(0.35, 0.94),
        stall_speed: spec.cruise_speed * stall_ratio,
        stall_sink_accel: spec.gravity * 0.4,
    }
}

#[derive(Component, Debug, Clone)]
pub struct FlightState {
    pub glide_energy: f32,
    pub airtime_secs: f32,
    pub max_altitude_m: f32,
    pub status: FlightStatus,
    pub stall_warning_active: bool,
    pub peak_air_speed_mps: f32,
}

impl Default for FlightState {
    fn default() -> Self {
        Self {
            glide_energy: 1.0,
            airtime_secs: 0.0,
            max_altitude_m: 0.0,
            status: FlightStatus::Grounded,
            stall_warning_active: false,
            peak_air_speed_mps: 0.0,
        }
    }
}

impl FlightState {
    pub fn reset_grounded(&mut self) {
        *self = Self::default();
    }

    pub fn on_ramp_launch(&mut self) {
        *self = Self {
            status: FlightStatus::Gliding,
            ..Self::default()
        };
    }

    pub fn refill_energy(&mut self, amount: f32) {
        self.glide_energy = (self.glide_energy + amount).clamp(0.0, 1.0);
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FlightStepResult {
    pub net_vertical_accel: f32,
    /// Forward speed lost per second (m/s²).
    pub airspeed_drag: f32,
    pub status: FlightStatus,
    pub just_entered_low_lift: bool,
    pub just_stalled: bool,
}

fn smoothstep(fraction: f32) -> f32 {
    let x = fraction.clamp(0.0, 1.0);
    x * x * (3.0 - 2.0 * x)
}

pub fn step_finite_flight(
    kin: &HoverKinematics,
    input: RiderInput,
    spec: &MachineSpec,
    tuning: &FlightTuning,
    state: &mut FlightState,
    dt: f32,
) -> FlightStepResult {
    let dt = dt.max(0.0);
    let previous = state.status;
    if kin.grounded {
        state.refill_energy(GROUND_RECHARGE_PER_SEC * dt);
        state.airtime_secs = 0.0;
        state.status = FlightStatus::Grounded;
        state.stall_warning_active = false;
        return FlightStepResult {
            net_vertical_accel: 0.0,
            airspeed_drag: 0.0,
            status: state.status,
            just_entered_low_lift: false,
            just_stalled: false,
        };
    }
    if previous == FlightStatus::Grounded {
        state.max_altitude_m = 0.0;
        state.peak_air_speed_mps = 0.0;
    }
    state.airtime_secs += dt;
    state.max_altitude_m = state.max_altitude_m.max(kin.position.y);
    state.peak_air_speed_mps = state.peak_air_speed_mps.max(kin.forward_speed);
    let pitch = input.pitch.clamp(-1.0, 1.0);
    let pitch_up = pitch.max(0.0);
    state.refill_energy(
        -dt * (1.0 + pitch_up * (PITCH_UP_DRAIN_MULT - 1.0)) / tuning.max_glide_secs,
    );
    // Rings and thermals restore charge but never restart the powered-flight clock.
    if state.airtime_secs >= ABSOLUTE_MAX_GLIDE_SECS {
        state.glide_energy = 0.0;
    }
    let speed_ratio = kin.forward_speed / tuning.stall_speed;
    let authority = smoothstep(state.glide_energy / LOW_LIFT_THRESHOLD) * smoothstep(speed_ratio);
    state.status = if state.glide_energy <= STALL_THRESHOLD || speed_ratio <= 0.5 {
        FlightStatus::Stalled
    } else if state.glide_energy <= LOW_LIFT_THRESHOLD || speed_ratio < 1.0 {
        FlightStatus::LowLift
    } else {
        FlightStatus::Gliding
    };
    state.stall_warning_active =
        matches!(state.status, FlightStatus::Stalled | FlightStatus::LowLift);
    let lift = spec.gravity * tuning.lift_cap_ratio * authority * (1.0 + 0.6 * pitch.min(0.0));
    let flare = pitch_up
        * smoothstep((kin.forward_speed / spec.cruise_speed - 0.9) / 0.2)
        * smoothstep((state.glide_energy - 0.35) / 0.2);
    let sink = if state.status == FlightStatus::Stalled {
        tuning.stall_sink_accel
    } else {
        0.0
    };
    FlightStepResult {
        net_vertical_accel: lift + spec.gravity * 0.25 * flare - spec.gravity - sink,
        airspeed_drag: 1.5 * pitch_up + 5.0 * flare,
        status: state.status,
        just_entered_low_lift: state.status == FlightStatus::LowLift && previous != state.status,
        just_stalled: state.status == FlightStatus::Stalled && previous != state.status,
    }
}

pub fn speed_kmh(mps: f32) -> f32 {
    mps * KMH_PER_MPS
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;
    use crate::items::{CollectedPatches, effective_machine_spec};
    use bevy::prelude::Vec3;

    const DT: f32 = 1.0 / 60.0;
    fn machine(id: &str) -> MachineSpec {
        GameData::load_embedded().machine_by_id(id).unwrap().clone()
    }
    fn airborne(spec: &MachineSpec) -> HoverKinematics {
        let mut kin = HoverKinematics::at_spawn(Vec3::Y * spec.hover_height, 0.0);
        kin.forward_speed = spec.cruise_speed * 1.1;
        kin.launch_ramp(18.0);
        kin
    }
    fn step(
        kin: &HoverKinematics,
        spec: &MachineSpec,
        state: &mut FlightState,
        pitch: f32,
    ) -> FlightStepResult {
        step_finite_flight(
            kin,
            RiderInput {
                pitch,
                ..Default::default()
            },
            spec,
            &derive_flight_tuning(spec, 0.0),
            state,
            DT,
        )
    }
    fn landing_time(spec: &MachineSpec, bonus: f32, pitch: f32, ring_frame: Option<usize>) -> f32 {
        let tuning = derive_flight_tuning(spec, bonus);
        let mut kin = airborne(spec);
        let mut state = FlightState::default();
        for frame in 0..1800 {
            if Some(frame) == ring_frame {
                state.refill_energy(SKY_RING_ENERGY_REFILL);
            }
            let result = step_finite_flight(
                &kin,
                RiderInput {
                    pitch,
                    ..Default::default()
                },
                spec,
                &tuning,
                &mut state,
                DT,
            );
            kin.forward_speed = (kin.forward_speed - result.airspeed_drag * DT).max(0.0);
            kin.vertical_velocity += result.net_vertical_accel * DT;
            kin.position.y += kin.vertical_velocity * DT;
            if kin.position.y <= spec.hover_height {
                assert!(kin.vertical_velocity < 0.0);
                return state.airtime_secs;
            }
        }
        panic!("{} did not land", spec.id);
    }
    #[test]
    fn boosted_flight_can_turn_inside_a_circuit_without_snapping_at_cruise() {
        let controls = AirHandling::get();
        for spec in GameData::load_embedded().machines {
            assert_eq!(
                controls.turn_rate(&spec, spec.cruise_speed),
                spec.turn_rate * 0.65
            );
            let speed = spec.max_speed * 1.15;
            assert!(speed / controls.turn_rate(&spec, speed) <= 36.01);
            assert!(speed / controls.alignment_rate(speed) <= 7.51);
        }
    }

    #[test]
    fn every_machine_lands_at_full_pitch() {
        let machines = GameData::load_embedded().machines;
        assert_eq!(machines.len(), 8);
        for spec in machines {
            assert!(landing_time(&spec, 0.0, 1.0, None) > 0.0);
        }
    }
    #[test]
    fn fifty_glide_patches_still_land() {
        let data = GameData::load_embedded();
        let mut patches = CollectedPatches::default();
        for _ in 0..50 {
            patches.collect(data.patch_by_id("glide").unwrap());
        }
        let spec = effective_machine_spec(
            data.machine_by_id("zephyr_wing").unwrap(),
            data.active_character(),
            &patches,
        );
        assert_eq!(
            derive_flight_tuning(&spec, patches.glide).max_glide_secs,
            ABSOLUTE_MAX_GLIDE_SECS
        );
        landing_time(&spec, patches.glide, 1.0, None);
    }
    #[test]
    fn airtime_follows_machine_roles() {
        for pitch in [0.0, 1.0] {
            let times = ["zephyr_wing", "sky_chariot", "comet_star", "anvil_cruiser"]
                .map(|id| landing_time(&machine(id), 0.0, pitch, None));
            assert!(times.windows(2).all(|pair| pair[0] > pair[1]), "{times:?}");
        }
    }
    #[test]
    fn pull_up_spends_energy_faster() {
        let spec = machine("comet_star");
        let kin = airborne(&spec);
        let energies = [-1.0, 0.0, 1.0].map(|pitch| {
            let mut state = FlightState::default();
            step(&kin, &spec, &mut state, pitch);
            state.glide_energy
        });
        assert_eq!(energies[0], energies[1]);
        assert!(((1.0 - energies[2]) / (1.0 - energies[1]) - PITCH_UP_DRAIN_MULT).abs() < 0.001);
    }
    #[test]
    fn ring_extends_glide() {
        let spec = machine("zephyr_wing");
        assert!(landing_time(&spec, 0.0, 0.0, Some(300)) > landing_time(&spec, 0.0, 0.0, None));
    }
    #[test]
    fn continuous_refill_cannot_extend_powered_flight_past_deadline() {
        let spec = machine("zephyr_wing");
        let kin = airborne(&spec);
        let mut state = FlightState::default();
        for _ in 0..900 {
            state.refill_energy(UPDRAFT_ENERGY_REFILL_PER_SEC * DT);
            step(&kin, &spec, &mut state, 1.0);
        }
        assert_eq!(state.status, FlightStatus::Stalled);
        assert_eq!(state.glide_energy, 0.0);
    }
    #[test]
    fn ground_recharges_gradually() {
        let spec = machine("comet_star");
        let kin = HoverKinematics::at_spawn(Vec3::ZERO, 0.0);
        let mut state = FlightState {
            glide_energy: 0.0,
            airtime_secs: 3.0,
            ..Default::default()
        };
        let result = step(&kin, &spec, &mut state, 0.0);
        assert_eq!(state.glide_energy, GROUND_RECHARGE_PER_SEC * DT);
        assert_eq!(
            (result.status, state.airtime_secs, result.net_vertical_accel),
            (FlightStatus::Grounded, 0.0, 0.0)
        );
        for _ in 0..60 {
            step(&kin, &spec, &mut state, 0.0);
        }
        assert_eq!(state.glide_energy, 1.0);
    }
    #[test]
    fn transitions_emit_one_edge() {
        let spec = machine("comet_star");
        let kin = airborne(&spec);
        let mut state = FlightState {
            glide_energy: LOW_LIFT_THRESHOLD,
            ..Default::default()
        };
        assert!(step(&kin, &spec, &mut state, 0.0).just_entered_low_lift);
        assert!(!step(&kin, &spec, &mut state, 0.0).just_entered_low_lift);
        state.glide_energy = STALL_THRESHOLD;
        assert!(step(&kin, &spec, &mut state, 0.0).just_stalled);
        assert!(!step(&kin, &spec, &mut state, 0.0).just_stalled);
        assert!(state.stall_warning_active);
    }
    #[test]
    fn slow_airflow_reduces_lift_before_stall() {
        let spec = machine("zephyr_wing");
        let tuning = derive_flight_tuning(&spec, 0.0);
        let result = [1.0, 0.8, 0.4].map(|ratio| {
            let mut kin = airborne(&spec);
            kin.forward_speed = tuning.stall_speed * ratio;
            step(&kin, &spec, &mut FlightState::default(), 0.0)
        });
        assert!(
            result
                .windows(2)
                .all(|p| p[0].net_vertical_accel > p[1].net_vertical_accel)
        );
        assert_eq!(result[2].status, FlightStatus::Stalled);
    }
    #[test]
    fn level_lift_is_capped_even_with_extreme_stats() {
        let mut spec = machine("zephyr_wing");
        spec.glide_lift = 999.0;
        let accel =
            step(&airborne(&spec), &spec, &mut FlightState::default(), 0.0).net_vertical_accel;
        assert!(accel <= -0.0599 * spec.gravity);
    }
    #[test]
    fn flare_requires_speed_and_energy() {
        let spec = machine("zephyr_wing");
        let mut kin = airborne(&spec);
        let flare = step(&kin, &spec, &mut FlightState::default(), 1.0);
        assert!(flare.net_vertical_accel > 0.0 && flare.airspeed_drag > 0.0);
        let mut tired = FlightState {
            glide_energy: 0.35,
            ..Default::default()
        };
        assert!(step(&kin, &spec, &mut tired, 1.0).net_vertical_accel < 0.0);
        kin.forward_speed = spec.cruise_speed * 0.9;
        assert!(step(&kin, &spec, &mut FlightState::default(), 1.0).net_vertical_accel < 0.0);
    }
    #[test]
    fn peaks_track_flight_until_next_launch() {
        let spec = machine("sky_chariot");
        let mut kin = airborne(&spec);
        let mut state = FlightState::default();
        step(&kin, &spec, &mut state, 0.0);
        let peaks = (kin.position.y, kin.forward_speed);
        kin.position.y -= 0.1;
        kin.forward_speed -= 1.0;
        step(&kin, &spec, &mut state, 0.0);
        assert_eq!((state.max_altitude_m, state.peak_air_speed_mps), peaks);
        state.on_ramp_launch();
        assert_eq!(
            (
                state.glide_energy,
                state.airtime_secs,
                state.max_altitude_m,
                state.peak_air_speed_mps
            ),
            (1.0, 0.0, 0.0, 0.0)
        );
        assert_eq!(state.status, FlightStatus::Gliding);
        state.reset_grounded();
        assert_eq!(state.status, FlightStatus::Grounded);
    }
    #[test]
    fn patch_bonus_has_diminishing_returns() {
        let spec = machine("comet_star");
        let [negative, base, a, b] =
            [-1.0, 0.0, 4.0, 8.0].map(|bonus| derive_flight_tuning(&spec, bonus).max_glide_secs);
        assert_eq!(negative, base);
        assert!(b > a && b - a < a - base);
    }
    #[test]
    fn speed_conversion_uses_metric_units() {
        assert_eq!(speed_kmh(10.0), 36.0);
    }
}
