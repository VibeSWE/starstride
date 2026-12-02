//! Arcade "game feel" layer: chase-camera solver, squash/stretch, trails,
//! thruster glow, wing flapping, and a renderer-agnostic audio cue bus.
//!
//! Everything here is pure, deterministic math over [`HoverKinematics`] and
//! [`MachineSpec`], so it runs identically on native and `wasm32` and is fully
//! covered by headless `cargo test`.

use std::f32::consts::TAU;

use bevy::prelude::*;

use crate::config::MachineSpec;
use crate::physics::HoverKinematics;

// ---------------------------------------------------------------------------
// Tunables
// ---------------------------------------------------------------------------

/// Resting field of view of the chase camera.
pub const BASE_FOV_DEG: f32 = 60.0;
/// Widest field of view reached at full boost / while grinding rails.
pub const MAX_FOV_DEG: f32 = 78.0;

const BASE_CHASE_DISTANCE: f32 = 11.5;
const BASE_CHASE_HEIGHT: f32 = 4.8;
const BOOST_PULLBACK: f32 = 2.4;
const SPEED_PULLBACK: f32 = 1.2;
const CHARGE_TIGHTEN: f32 = 1.6;
const LATERAL_PER_ROLL: f32 = 4.0;
const LOOK_AHEAD: f32 = 5.0;
const LOOK_HEIGHT: f32 = 0.8;

const MAX_SHAKE_AMPLITUDE: f32 = 0.55;
const SHAKE_DECAY_PER_SEC: f32 = 2.2;

/// Screen-shake trauma added by a boost burst (scaled by burst strength).
pub const SHAKE_BOOST: f32 = 0.35;
/// Screen-shake trauma added when smashing an item box.
pub const SHAKE_BOX_SMASH: f32 = 0.3;
/// Maximum screen-shake trauma added by a hard landing.
pub const SHAKE_HARD_LANDING: f32 = 0.6;

/// Vertical speed (m/s, downward) above which a landing counts as "hard".
const HARD_LANDING_SPEED: f32 = 6.0;
/// Upward speed (m/s) at take-off that counts as a ramp launch.
const RAMP_LAUNCH_SPEED: f32 = 4.0;
/// Minimum stored charge at release for a burst to count as a charged boost.
const CHARGED_BOOST_THRESHOLD: f32 = 0.12;

const SQUASH_STIFFNESS: f32 = 170.0;
const SQUASH_DAMPING: f32 = 11.0;

/// Frame-rate independent exponential smoothing factor.
fn smooth_factor(rate: f32, dt: f32) -> f32 {
    1.0 - (-rate * dt.max(0.0)).exp()
}

fn speed_over_cruise(kin: &HoverKinematics, spec: &MachineSpec) -> f32 {
    let span = (spec.max_speed - spec.cruise_speed).max(0.001);
    ((kin.forward_speed - spec.cruise_speed) / span).clamp(0.0, 1.0)
}

/// Whether a machine has wings that should flap / flutter.
pub fn is_winged_machine(spec: &MachineSpec) -> bool {
    matches!(spec.archetype.as_str(), "glider" | "soarer")
        || spec.id.contains("wing")
        || spec.id.contains("chariot")
}

// ---------------------------------------------------------------------------
// Audio cue bus
// ---------------------------------------------------------------------------

/// Discrete one-shot sound triggers, each backed by `assets/audio/<name>.ogg`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AudioCue {
    BoostRelease,
    BoostPad,
    RampLaunch,
    RailGrind,
    QuickSpin,
    BoxBreak,
    PatchPickup,
    CursePatch,
    AbilityPickup,
    AbilityCast,
    MachineSwap,
    EventAlert,
    LapChime,
    LandingThud,
    CannonCharge,
    CannonFire,
    GarageDoor,
    SwitchChime,
    BridgeExtend,
    WallShatter,
    SkyRingPass,
    GeyserWhoosh,
    GlideWind,
    StallWarning,
    SpeedOverdrive,
    PerfectLanding,
    HardBonk,
    WingFlap,
    ChargeHum,
    RailSpark,
    DriftTireScrape,
    WallScrape,
    WallSlam,
    RailChain,
    AlignReady,
}

impl AudioCue {
    /// Every cue, in declaration order (handy for preloading).
    pub const ALL: [AudioCue; 35] = [
        AudioCue::BoostRelease,
        AudioCue::BoostPad,
        AudioCue::RampLaunch,
        AudioCue::RailGrind,
        AudioCue::QuickSpin,
        AudioCue::BoxBreak,
        AudioCue::PatchPickup,
        AudioCue::CursePatch,
        AudioCue::AbilityPickup,
        AudioCue::AbilityCast,
        AudioCue::MachineSwap,
        AudioCue::EventAlert,
        AudioCue::LapChime,
        AudioCue::LandingThud,
        AudioCue::CannonCharge,
        AudioCue::CannonFire,
        AudioCue::GarageDoor,
        AudioCue::SwitchChime,
        AudioCue::BridgeExtend,
        AudioCue::WallShatter,
        AudioCue::SkyRingPass,
        AudioCue::GeyserWhoosh,
        AudioCue::GlideWind,
        AudioCue::StallWarning,
        AudioCue::SpeedOverdrive,
        AudioCue::PerfectLanding,
        AudioCue::HardBonk,
        AudioCue::WingFlap,
        AudioCue::ChargeHum,
        AudioCue::RailSpark,
        AudioCue::DriftTireScrape,
        AudioCue::WallScrape,
        AudioCue::WallSlam,
        AudioCue::RailChain,
        AudioCue::AlignReady,
    ];

    /// Stable index in `0..AudioCue::ALL.len()` for preloaded handle tables & per-frame dedup bitmasks.
    #[inline]
    pub const fn index(&self) -> usize {
        *self as usize
    }

    /// Asset-server path (relative to `assets/`) of this cue's sound file.
    pub fn asset_path(&self) -> &'static str {
        match self {
            AudioCue::BoostRelease => "audio/boost_release.ogg",
            AudioCue::BoostPad => "audio/boost_pad.ogg",
            AudioCue::RampLaunch => "audio/ramp_launch.ogg",
            AudioCue::RailGrind => "audio/rail_grind.ogg",
            AudioCue::QuickSpin => "audio/quick_spin.ogg",
            AudioCue::BoxBreak => "audio/box_break.ogg",
            AudioCue::PatchPickup => "audio/patch_pickup.ogg",
            AudioCue::CursePatch => "audio/curse_patch.ogg",
            AudioCue::AbilityPickup => "audio/ability_pickup.ogg",
            AudioCue::AbilityCast => "audio/ability_cast.ogg",
            AudioCue::MachineSwap => "audio/machine_swap.ogg",
            AudioCue::EventAlert => "audio/event_alert.ogg",
            AudioCue::LapChime => "audio/lap_chime.ogg",
            AudioCue::LandingThud => "audio/landing_thud.ogg",
            AudioCue::CannonCharge => "audio/cannon_charge.ogg",
            AudioCue::CannonFire => "audio/cannon_fire.ogg",
            AudioCue::GarageDoor => "audio/garage_door.ogg",
            AudioCue::SwitchChime => "audio/switch_chime.ogg",
            AudioCue::BridgeExtend => "audio/bridge_extend.ogg",
            AudioCue::WallShatter => "audio/wall_shatter.ogg",
            AudioCue::SkyRingPass => "audio/sky_ring_pass.ogg",
            AudioCue::GeyserWhoosh => "audio/geyser_whoosh.ogg",
            AudioCue::GlideWind => "audio/glide_wind.ogg",
            AudioCue::StallWarning => "audio/stall_warning.ogg",
            AudioCue::SpeedOverdrive => "audio/speed_overdrive.ogg",
            AudioCue::PerfectLanding => "audio/perfect_landing.ogg",
            AudioCue::HardBonk => "audio/hard_bonk.ogg",
            AudioCue::WingFlap => "audio/wing_flap.ogg",
            AudioCue::ChargeHum => "audio/charge_hum.ogg",
            AudioCue::RailSpark => "audio/rail_spark.ogg",
            AudioCue::DriftTireScrape => "audio/drift_tire_scrape.ogg",
            AudioCue::WallScrape => "audio/wall_scrape.ogg",
            AudioCue::WallSlam => "audio/wall_slam.ogg",
            AudioCue::RailChain => "audio/rail_chain.ogg",
            AudioCue::AlignReady => "audio/align_ready.ogg",
        }
    }
}

/// Frame-local queue of sound triggers; gameplay pushes, an audio system drains.
#[derive(Resource, Debug, Clone, Default)]
pub struct AudioCueQueue {
    pub cues: Vec<AudioCue>,
}

impl AudioCueQueue {
    pub fn push(&mut self, cue: AudioCue) {
        self.cues.push(cue);
    }

    pub fn extend<I: IntoIterator<Item = AudioCue>>(&mut self, cues: I) {
        self.cues.extend(cues);
    }

    /// Removes and returns every queued cue in FIFO order.
    pub fn drain(&mut self) -> Vec<AudioCue> {
        std::mem::take(&mut self.cues)
    }

    /// Clears queued cues in place without freeing the backing allocation.
    pub fn clear(&mut self) {
        self.cues.clear();
    }

    pub fn len(&self) -> usize {
        self.cues.len()
    }

    pub fn is_empty(&self) -> bool {
        self.cues.is_empty()
    }

    pub fn contains(&self, cue: AudioCue) -> bool {
        self.cues.contains(&cue)
    }
}

// ---------------------------------------------------------------------------
// Chase camera rig
// ---------------------------------------------------------------------------

/// Solved camera pose for one frame.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CameraRigOutput {
    /// World-space eye position (screen shake already applied).
    pub eye: Vec3,
    /// World-space point the camera looks at.
    pub target: Vec3,
    /// Vertical field of view in degrees.
    pub fov_deg: f32,
    /// World-space shake offset included in `eye`.
    pub shake_offset: Vec3,
}

impl CameraRigOutput {
    pub fn fov_radians(&self) -> f32 {
        self.fov_deg.to_radians()
    }

    pub fn transform(&self) -> Transform {
        Transform::from_translation(self.eye).looking_at(self.target, Vec3::Y)
    }
}

/// Smoothed state of the arcade chase camera.
#[derive(Component, Debug, Clone)]
pub struct CameraRigState {
    pub base_fov_deg: f32,
    pub max_fov_deg: f32,
    pub fov_deg: f32,
    pub distance: f32,
    pub height: f32,
    pub lateral: f32,
    pub look_height: f32,
    /// Screen-shake trauma in `[0, 1]`; amplitude scales with trauma².
    pub shake_trauma: f32,
    pub eye: Vec3,
    elapsed: f32,
    prev_boost_flash: f32,
    prev_grounded: bool,
    air_vertical_velocity: f32,
    initialized: bool,
}

impl Default for CameraRigState {
    fn default() -> Self {
        Self {
            base_fov_deg: BASE_FOV_DEG,
            max_fov_deg: MAX_FOV_DEG,
            fov_deg: BASE_FOV_DEG,
            distance: BASE_CHASE_DISTANCE,
            height: BASE_CHASE_HEIGHT,
            lateral: 0.0,
            look_height: LOOK_HEIGHT,
            shake_trauma: 0.0,
            eye: Vec3::ZERO,
            elapsed: 0.0,
            prev_boost_flash: 0.0,
            prev_grounded: true,
            air_vertical_velocity: 0.0,
            initialized: false,
        }
    }
}

impl CameraRigState {
    pub fn new() -> Self {
        Self::default()
    }

    /// Adds screen-shake trauma (clamped to `1.0`).
    pub fn add_shake(&mut self, trauma: f32) {
        self.shake_trauma = (self.shake_trauma + trauma.max(0.0)).min(1.0);
    }

    /// Convenience impulse for smashing an item box.
    pub fn box_smash(&mut self) {
        self.add_shake(SHAKE_BOX_SMASH);
    }

    /// Advances the rig by `dt` seconds and returns the solved camera pose.
    pub fn step_camera_rig(
        &mut self,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        is_grinding: bool,
        dt: f32,
    ) -> CameraRigOutput {
        let dt = dt.clamp(0.0, 0.1);
        self.elapsed += dt;

        // --- Event detection: boost bursts and hard landings shake the screen.
        if self.initialized {
            let burst = kin.boost_flash - self.prev_boost_flash;
            if burst > 0.05 {
                self.add_shake(SHAKE_BOOST * kin.boost_flash.clamp(0.3, 1.0));
            }
            if !kin.grounded {
                self.air_vertical_velocity = kin.vertical_velocity;
            } else if !self.prev_grounded {
                let impact = -self.air_vertical_velocity;
                if impact > HARD_LANDING_SPEED {
                    let strength = ((impact - HARD_LANDING_SPEED) / 20.0).clamp(0.2, 1.0);
                    self.add_shake(SHAKE_HARD_LANDING * strength);
                }
                self.air_vertical_velocity = 0.0;
            }
        }
        self.prev_boost_flash = kin.boost_flash;
        self.prev_grounded = kin.grounded;

        // --- Targets.
        let speed_t = speed_over_cruise(kin, spec);
        let rush = speed_t
            .max(kin.boost_flash.clamp(0.0, 1.0))
            .max(if is_grinding { 1.0 } else { 0.0 });
        let target_fov = self.base_fov_deg + (self.max_fov_deg - self.base_fov_deg) * rush;

        let charge = kin.charge.clamp(0.0, 1.0);
        let target_distance = BASE_CHASE_DISTANCE
            + BOOST_PULLBACK * kin.boost_flash.clamp(0.0, 1.0)
            + SPEED_PULLBACK * speed_t
            - CHARGE_TIGHTEN * charge;

        // Airborne: lift above the machine; diving lifts more to show the landing,
        // nose-up glides raise the look point so the horizon stays framed.
        let (target_height, target_look) = if kin.grounded {
            (BASE_CHASE_HEIGHT - 0.4 * charge, LOOK_HEIGHT)
        } else {
            let dive = (-kin.pitch).max(0.0);
            let climb = kin.pitch.max(0.0);
            (
                BASE_CHASE_HEIGHT + 1.2 + dive * 5.0 - climb * 1.5,
                LOOK_HEIGHT + climb * 6.0 - dive * 3.0,
            )
        };

        let target_lateral = kin.roll * LATERAL_PER_ROLL;

        // --- Smooth toward targets (snap on first frame).
        if self.initialized {
            self.fov_deg += (target_fov - self.fov_deg) * smooth_factor(4.0, dt);
            self.distance += (target_distance - self.distance) * smooth_factor(3.5, dt);
            self.height += (target_height - self.height) * smooth_factor(3.0, dt);
            self.look_height += (target_look - self.look_height) * smooth_factor(3.0, dt);
            self.lateral += (target_lateral - self.lateral) * smooth_factor(4.0, dt);
        } else {
            self.fov_deg = target_fov;
            self.distance = target_distance;
            self.height = target_height;
            self.look_height = target_look;
            self.lateral = target_lateral;
        }
        self.fov_deg = self.fov_deg.clamp(self.base_fov_deg, self.max_fov_deg);

        // --- Compose pose.
        let forward = kin.forward_xz();
        let right = forward.cross(Vec3::Y).normalize_or_zero();
        let desired_eye =
            kin.position - forward * self.distance + Vec3::Y * self.height + right * self.lateral;

        if self.initialized {
            self.eye = self.eye.lerp(desired_eye, smooth_factor(7.5, dt));
        } else {
            self.eye = desired_eye;
        }

        // --- Screen shake (deterministic, trauma² falloff).
        let amp = self.shake_trauma * self.shake_trauma * MAX_SHAKE_AMPLITUDE;
        let t = self.elapsed;
        let shake_offset = if amp > 0.0 {
            right * ((t * 41.0).sin() * amp) + Vec3::Y * ((t * 57.0 + 1.3).sin() * amp * 0.7)
        } else {
            Vec3::ZERO
        };
        self.shake_trauma = (self.shake_trauma - SHAKE_DECAY_PER_SEC * dt).max(0.0);
        self.initialized = true;

        CameraRigOutput {
            eye: self.eye + shake_offset,
            target: kin.position + forward * LOOK_AHEAD + Vec3::Y * self.look_height,
            fov_deg: self.fov_deg,
            shake_offset,
        }
    }
}

// ---------------------------------------------------------------------------
// Machine juice: squash/stretch, trails, thrusters, wings
// ---------------------------------------------------------------------------

/// Per-machine cosmetic animation state driven by the hover simulation.
#[derive(Component, Debug, Clone, Default)]
pub struct MachineJuiceState {
    /// Local scale multiplier (x = width, y = height, z = length). Rest is `Vec3::ONE`.
    pub scale_squash: Vec3,
    /// Spring velocity of `scale_squash`.
    pub squash_velocity: Vec3,
    /// Jitter amplitude (world units) while holding a charge.
    pub charge_shake: f32,
    /// Thruster glow / particle intensity, roughly `[0, 1.5]`.
    pub thruster_intensity: f32,
    /// Ribbon trail width in world units.
    pub trail_width: f32,
    pub was_grounded: bool,
    /// Wing flap phase in radians, wrapped to `[0, TAU)`.
    pub wing_flap_phase: f32,
    /// Set for winged riders (e.g. Mr. Flying Jelly Bean) so wings flap on any machine.
    pub winged_rider: bool,
    prev_boost_flash: f32,
    prev_charge: f32,
    air_vertical_velocity: f32,
    initialized: bool,
}

impl MachineJuiceState {
    pub fn new() -> Self {
        Self {
            scale_squash: Vec3::ONE,
            was_grounded: true,
            ..default()
        }
    }

    pub fn with_winged_rider(mut self, winged: bool) -> Self {
        self.winged_rider = winged;
        self
    }

    /// Current wing angle (radians) to apply to wing bones/meshes.
    pub fn wing_flap_angle(&self) -> f32 {
        self.wing_flap_phase.sin() * 0.45
    }

    /// Deterministic charge jitter offset for the visual mesh at time `t`.
    pub fn charge_shake_offset(&self, t: f32) -> Vec3 {
        Vec3::new((t * 63.0).sin(), (t * 71.0 + 0.7).sin() * 0.5, 0.0) * self.charge_shake
    }

    /// Advances cosmetic state by `dt` and returns the audio cues triggered this frame.
    pub fn step_machine_juice(
        &mut self,
        kin: &HoverKinematics,
        spec: &MachineSpec,
        dt: f32,
    ) -> Vec<AudioCue> {
        let dt = dt.clamp(0.0, 0.1);
        let mut cues = Vec::new();

        if !self.initialized {
            if self.scale_squash == Vec3::ZERO {
                self.scale_squash = Vec3::ONE;
            }
            self.was_grounded = kin.grounded;
            self.prev_boost_flash = kin.boost_flash;
            self.prev_charge = kin.charge;
            self.initialized = true;
        }

        // --- Boost bursts: charged release vs. boost pad.
        if kin.boost_flash - self.prev_boost_flash > 0.05 {
            let strength = kin.boost_flash.clamp(0.3, 1.0);
            if self.prev_charge > CHARGED_BOOST_THRESHOLD {
                cues.push(AudioCue::BoostRelease);
            } else {
                cues.push(AudioCue::BoostPad);
            }
            // Stretch along travel direction, thin out.
            self.squash_velocity += Vec3::new(-1.6, -1.2, 4.5) * strength;
        }

        // --- Take-off and landing.
        if kin.grounded {
            if !self.was_grounded {
                let impact = (-self.air_vertical_velocity).max(0.0);
                let squash = (impact / 30.0).clamp(0.12, 0.4);
                self.scale_squash = Vec3::new(1.0 + squash * 0.5, 1.0 - squash, 1.0 + squash * 0.5);
                self.squash_velocity = Vec3::ZERO;
                if impact > HARD_LANDING_SPEED {
                    cues.push(AudioCue::LandingThud);
                }
                self.air_vertical_velocity = 0.0;
            }
        } else {
            if self.was_grounded && kin.vertical_velocity > RAMP_LAUNCH_SPEED {
                cues.push(AudioCue::RampLaunch);
                self.squash_velocity += Vec3::new(-0.8, 2.5, -0.8);
            }
            self.air_vertical_velocity = kin.vertical_velocity;
        }

        // --- Squash spring (underdamped => elastic wobble back to rest).
        let charge = kin.charge.clamp(0.0, 1.0);
        let crouch = if kin.grounded {
            Vec3::new(0.05, -0.1, 0.03) * charge
        } else {
            Vec3::ZERO
        };
        let rest = Vec3::ONE + crouch;
        let accel =
            (rest - self.scale_squash) * SQUASH_STIFFNESS - self.squash_velocity * SQUASH_DAMPING;
        self.squash_velocity += accel * dt;
        self.scale_squash += self.squash_velocity * dt;
        self.scale_squash = self.scale_squash.clamp(Vec3::splat(0.5), Vec3::splat(1.6));

        // --- Continuous effects.
        self.charge_shake = charge * charge * 0.06;

        let speed_ratio = (kin.forward_speed / spec.max_speed.max(0.001)).clamp(0.0, 1.2);
        let flash = kin.boost_flash.clamp(0.0, 1.0);
        let target_thrust = (0.15 + speed_ratio * 0.7 + flash * 0.6 + charge * 0.2).min(1.5);
        self.thruster_intensity +=
            (target_thrust - self.thruster_intensity) * smooth_factor(10.0, dt);

        let drifting = kin.grounded && kin.roll.abs() > 0.35;
        let target_trail = if kin.forward_speed < 1.0 {
            0.0
        } else {
            0.12 + speed_ratio * 0.18 + if drifting { 0.25 } else { 0.0 } + flash * 0.35
        };
        self.trail_width += (target_trail - self.trail_width) * smooth_factor(8.0, dt);

        // --- Wings: lazy soaring flaps aloft, quick flutter on the ground.
        if self.winged_rider || is_winged_machine(spec) {
            let flap_hz = if kin.grounded {
                1.5 + speed_ratio * 3.0
            } else if kin.vertical_velocity > 0.0 {
                2.5
            } else {
                0.9 + flash * 2.0
            };
            self.wing_flap_phase = (self.wing_flap_phase + flap_hz * TAU * dt).rem_euclid(TAU);
        }

        self.was_grounded = kin.grounded;
        self.prev_boost_flash = kin.boost_flash;
        self.prev_charge = kin.charge;
        cues
    }
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;
    use crate::physics::RiderInput;

    const DT: f32 = 1.0 / 60.0;

    fn setup() -> (MachineSpec, HoverKinematics) {
        let data = GameData::load_embedded();
        let spec = data.active_machine().clone();
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);
        kin.forward_speed = spec.cruise_speed;
        (spec, kin)
    }

    #[test]
    fn fov_rests_at_base_at_cruise_speed() {
        let (spec, kin) = setup();
        let mut rig = CameraRigState::new();
        let mut out = rig.step_camera_rig(&kin, &spec, false, DT);
        for _ in 0..120 {
            out = rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert!(
            (out.fov_deg - BASE_FOV_DEG).abs() < 0.5,
            "fov {}",
            out.fov_deg
        );
    }

    #[test]
    fn fov_widens_at_boost_speed() {
        let (spec, mut kin) = setup();
        let mut rig = CameraRigState::new();
        let base = rig.step_camera_rig(&kin, &spec, false, DT).fov_deg;

        kin.forward_speed = spec.max_speed;
        kin.boost_flash = 1.0;
        let mut out = rig.step_camera_rig(&kin, &spec, false, DT);
        for _ in 0..120 {
            out = rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert!(
            out.fov_deg > base + 12.0,
            "fov {} vs base {}",
            out.fov_deg,
            base
        );
        assert!(out.fov_deg <= MAX_FOV_DEG + 1e-3);
    }

    #[test]
    fn fov_widens_while_grinding() {
        let (spec, kin) = setup();
        let mut rig = CameraRigState::new();
        let mut out = rig.step_camera_rig(&kin, &spec, true, DT);
        for _ in 0..180 {
            out = rig.step_camera_rig(&kin, &spec, true, DT);
        }
        assert!(out.fov_deg > 75.0, "fov {}", out.fov_deg);
    }

    #[test]
    fn camera_tightens_while_charging_and_pulls_back_on_boost() {
        let (spec, mut kin) = setup();
        let mut rig = CameraRigState::new();
        rig.step_camera_rig(&kin, &spec, false, DT);
        let rest = rig.distance;

        kin.charge = 1.0;
        for _ in 0..120 {
            rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert!(rig.distance < rest - 1.0);

        kin.charge = 0.0;
        kin.boost_flash = 1.0;
        for _ in 0..120 {
            rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert!(rig.distance > rest + 1.0);
    }

    #[test]
    fn camera_drifts_laterally_with_banking() {
        let (spec, mut kin) = setup();
        let mut rig = CameraRigState::new();
        kin.roll = -0.4; // steering right banks negative
        for _ in 0..120 {
            rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert!(rig.lateral < -1.0, "lateral {}", rig.lateral);
    }

    #[test]
    fn airborne_dive_raises_camera() {
        let (spec, mut kin) = setup();
        let mut rig = CameraRigState::new();
        rig.step_camera_rig(&kin, &spec, false, DT);
        let grounded_height = rig.height;

        kin.grounded = false;
        kin.pitch = -0.4;
        for _ in 0..120 {
            rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert!(rig.height > grounded_height + 2.0);
    }

    #[test]
    fn boost_burst_and_hard_landing_shake_screen() {
        let (spec, mut kin) = setup();
        let mut rig = CameraRigState::new();
        rig.step_camera_rig(&kin, &spec, false, DT);
        assert_eq!(rig.shake_trauma, 0.0);

        kin.boost_flash = 1.0;
        let out = rig.step_camera_rig(&kin, &spec, false, DT);
        assert!(rig.shake_trauma > 0.0);
        assert!(out.shake_offset.length() > 0.0);

        // Let it settle, then a hard landing.
        for _ in 0..240 {
            rig.step_camera_rig(&kin, &spec, false, DT);
        }
        assert_eq!(rig.shake_trauma, 0.0);
        kin.grounded = false;
        kin.vertical_velocity = -25.0;
        rig.step_camera_rig(&kin, &spec, false, DT);
        kin.grounded = true;
        kin.vertical_velocity = 0.0;
        rig.step_camera_rig(&kin, &spec, false, DT);
        assert!(rig.shake_trauma > 0.2);

        rig.shake_trauma = 0.0;
        rig.box_smash();
        assert!((rig.shake_trauma - SHAKE_BOX_SMASH).abs() < 1e-6);
    }

    #[test]
    fn landing_squash_triggers_and_recovers_to_one() {
        let (spec, mut kin) = setup();
        let mut juice = MachineJuiceState::default();
        juice.step_machine_juice(&kin, &spec, DT);
        assert!((juice.scale_squash - Vec3::ONE).length() < 1e-3);

        kin.grounded = false;
        kin.vertical_velocity = -20.0;
        juice.step_machine_juice(&kin, &spec, DT);
        kin.grounded = true;
        kin.vertical_velocity = 0.0;
        let cues = juice.step_machine_juice(&kin, &spec, DT);
        assert!(cues.contains(&AudioCue::LandingThud));
        assert!(
            juice.scale_squash.y < 0.9,
            "squash {:?}",
            juice.scale_squash
        );
        assert!(juice.scale_squash.x > 1.0);

        // Elastic overshoot past rest at some point, then settle.
        let mut overshot = false;
        for _ in 0..180 {
            juice.step_machine_juice(&kin, &spec, DT);
            overshot |= juice.scale_squash.y > 1.0;
        }
        assert!(overshot, "spring should wobble past rest");
        assert!(
            (juice.scale_squash - Vec3::ONE).length() < 0.01,
            "squash {:?}",
            juice.scale_squash
        );
    }

    #[test]
    fn charged_release_emits_boost_cue_and_stretches() {
        let (spec, mut kin) = setup();
        let mut juice = MachineJuiceState::new();
        let hold = RiderInput {
            action_held: true,
            ..default()
        };
        for _ in 0..60 {
            kin.step(hold, &spec, 0.0, DT);
            assert!(juice.step_machine_juice(&kin, &spec, DT).is_empty());
        }
        assert!(juice.charge_shake > 0.0);

        kin.step(
            RiderInput {
                action_just_released: true,
                ..default()
            },
            &spec,
            0.0,
            DT,
        );
        let cues = juice.step_machine_juice(&kin, &spec, DT);
        assert_eq!(cues, vec![AudioCue::BoostRelease]);
        juice.step_machine_juice(&kin, &spec, DT);
        assert!(
            juice.scale_squash.z > 1.0,
            "stretch {:?}",
            juice.scale_squash
        );
    }

    #[test]
    fn boost_pad_and_ramp_emit_their_cues() {
        let (spec, mut kin) = setup();
        let mut juice = MachineJuiceState::new();
        juice.step_machine_juice(&kin, &spec, DT);

        kin.apply_boost_pad(10.0, spec.max_speed);
        assert_eq!(
            juice.step_machine_juice(&kin, &spec, DT),
            vec![AudioCue::BoostPad]
        );

        kin.launch_ramp(15.0);
        assert!(
            juice
                .step_machine_juice(&kin, &spec, DT)
                .contains(&AudioCue::RampLaunch)
        );
    }

    #[test]
    fn trail_and_thrusters_react_to_speed() {
        let (spec, mut kin) = setup();
        let mut juice = MachineJuiceState::new();
        for _ in 0..60 {
            juice.step_machine_juice(&kin, &spec, DT);
        }
        let (cruise_trail, cruise_thrust) = (juice.trail_width, juice.thruster_intensity);

        kin.forward_speed = spec.max_speed;
        kin.roll = -0.48;
        for _ in 0..60 {
            juice.step_machine_juice(&kin, &spec, DT);
        }
        assert!(juice.trail_width > cruise_trail);
        assert!(juice.thruster_intensity > cruise_thrust);
    }

    #[test]
    fn wings_flap_only_for_winged_machines_or_riders() {
        let data = GameData::load_embedded();
        let glider = data
            .machines
            .iter()
            .find(|m| is_winged_machine(m))
            .expect("a winged machine")
            .clone();
        let plain = data
            .machines
            .iter()
            .find(|m| !is_winged_machine(m))
            .expect("a wingless machine")
            .clone();
        let kin = HoverKinematics::at_spawn(Vec3::ZERO, 0.0);

        let mut winged = MachineJuiceState::new();
        let mut wingless = MachineJuiceState::new();
        let mut jelly_bean = MachineJuiceState::new().with_winged_rider(true);
        for _ in 0..10 {
            winged.step_machine_juice(&kin, &glider, DT);
            wingless.step_machine_juice(&kin, &plain, DT);
            jelly_bean.step_machine_juice(&kin, &plain, DT);
        }
        assert!(winged.wing_flap_phase > 0.0);
        assert_eq!(wingless.wing_flap_phase, 0.0);
        assert!(jelly_bean.wing_flap_phase > 0.0);
        assert!(winged.wing_flap_phase < TAU);
    }

    #[test]
    fn every_audio_cue_has_unique_ogg_path() {
        let mut seen = std::collections::HashSet::new();
        for cue in AudioCue::ALL {
            let path = cue.asset_path();
            assert!(path.starts_with("audio/"), "{path}");
            assert!(path.ends_with(".ogg"), "{path}");
            let stem = &path["audio/".len()..path.len() - ".ogg".len()];
            assert!(!stem.is_empty());
            assert!(
                stem.chars()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_'),
                "{path}"
            );
            assert!(seen.insert(path), "duplicate path {path}");
        }
        assert_eq!(seen.len(), 35);
    }

    #[test]
    fn audio_queue_drains_in_order() {
        let mut queue = AudioCueQueue::default();
        queue.push(AudioCue::BoxBreak);
        queue.extend([AudioCue::PatchPickup, AudioCue::LapChime]);
        assert_eq!(queue.len(), 3);
        assert!(queue.contains(AudioCue::PatchPickup));
        assert_eq!(
            queue.drain(),
            vec![
                AudioCue::BoxBreak,
                AudioCue::PatchPickup,
                AudioCue::LapChime
            ]
        );
        assert!(queue.is_empty());
    }
}
