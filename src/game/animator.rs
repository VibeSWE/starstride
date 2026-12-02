use bevy::prelude::*;

use super::{
    model,
    racer::{MachineModelRoot, PlayerRacer, RacerControlSnapshot, RiderModelRoot},
};
use crate::animation::{
    character_profiles::{
        RiderPartRole, character_profile, classify_rider_node, sample_signature_flourish,
    },
    charge_boost::{sample_boost_snap, sample_charge_crouch},
    flight_anim::{
        sample_dive_tuck, sample_low_lift_or_stall, sample_ramp_takeoff, sample_soar_flight,
    },
    landing::{LandingAnimState, LandingGrade, evaluate_landing},
    locomotion::{sample_cruise_moving, sample_drift_carve, sample_idle_hover},
    machine_profiles::{
        MachinePartRole, classify_machine_node, compute_part_transform_delta, machine_profile,
    },
    pose::{CombinedAnimPose, PartDelta},
    secondary_motion::SecondaryMotionState,
    state_machine::{AnimInputs, AnimStateMachine, PlayerAnimState},
    stunt_anim::{sample_cannon_ballistic, sample_quick_spin, sample_rail_grind_surf},
};
use crate::config::GameData;
use crate::items::{CollectedPatches, effective_machine_spec};
use crate::mechanics::{
    anim_vfx::{AnimVfxInputs, AnimVfxState, evaluate_anim_vfx},
    combat::QuickSpinState,
    flight::{FlightState, FlightStatus},
    juice::{AudioCue, AudioCueQueue},
    rails::RailGrindState,
};
use crate::physics::HoverKinematics;
use crate::world_interact::cannons::{CannonFlightState, CannonPhase};

pub struct AnimatorPlugin;

impl Plugin for AnimatorPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(
            Update,
            (
                ensure_vfx_children,
                bind_articulated_rig_nodes,
                step_player_animation,
                apply_rig_and_vfx_transforms,
            )
                .chain(),
        );
    }
}

/// Per-racer animation bookkeeping and live crossfaded rig pose.
#[derive(Component, Debug, Clone)]
pub struct PlayerAnimRuntime {
    pub prev_pose: CombinedAnimPose,
    pub active_pose: CombinedAnimPose,
    pub prev_grounded: bool,
    pub prev_vertical_vel: f32,
    pub airborne_time_before_land: f32,
    pub signature_timer: f32,
    pub spinner_angle: f32,
    pub wing_flap_rad: f32,
    pub spoiler_pitch_rad: f32,
    pub charge_level: f32,
    pub wing_sfx_cd: f32,
    pub charge_sfx_cd: f32,
    pub rail_sfx_cd: f32,
    pub vfx_spawned: bool,
}

impl Default for PlayerAnimRuntime {
    fn default() -> Self {
        Self {
            prev_pose: CombinedAnimPose::IDENTITY,
            active_pose: CombinedAnimPose::IDENTITY,
            prev_grounded: true,
            prev_vertical_vel: 0.0,
            airborne_time_before_land: 0.0,
            signature_timer: 0.0,
            spinner_angle: 0.0,
            wing_flap_rad: 0.0,
            spoiler_pitch_rad: 0.0,
            charge_level: 0.0,
            wing_sfx_cd: 0.0,
            charge_sfx_cd: 0.0,
            rail_sfx_cd: 0.0,
            vfx_spawned: false,
        }
    }
}

#[derive(Component, Clone, Copy)]
struct RigNodesBound;

#[derive(Component, Clone, Copy)]
struct BoundMachinePart {
    role: MachinePartRole,
    rest: Transform,
    pivot: Vec3,
    keep_scale_x: bool,
}

#[derive(Component, Clone, Copy)]
struct BoundRiderPart {
    role: RiderPartRole,
    rest: Transform,
    pivot: Vec3,
}

#[derive(Component, Clone, Copy, PartialEq, Eq)]
enum VfxSlot {
    ChargeSparks,
    BoostCone,
    LandingRing,
    RailSparks,
    GlideWind,
    StallSparks,
}

fn pivot_for_machine_node(machine_id: &str, node: &str) -> (Vec3, bool) {
    match (machine_id, node) {
        ("sky_chariot", "hover_wheels" | "wheel_hubs") => (Vec3::new(0.0, 0.290, 0.200), false),
        ("sky_chariot", "wings") => (Vec3::new(0.0, 0.650, 0.430), false),
        ("sky_chariot", "thruster_glow") => (Vec3::new(0.0, 0.240, 0.920), true),
        ("zephyr_wing", "wings" | "wing_tips") => (Vec3::new(0.0, 0.415, -0.015), false),
        ("zephyr_wing", "engine_glow") => (Vec3::new(0.0, 0.300, 0.930), false),
        ("jet_skimmer", "spinner") => (Vec3::new(0.0, 0.380, -1.010), false),
        ("jet_skimmer", "exhaust_glow") => (Vec3::new(0.0, 0.340, 1.020), false),
        ("comet_star", "hover_ring") => (Vec3::new(0.0, 0.030, 0.0), false),
        ("comet_star", "exhaust_glow") => (Vec3::new(0.0, 0.220, 0.900), false),
        ("turbo_wedge", "exhaust_glow") => (Vec3::new(0.0, 0.240, 1.000), true),
        ("turbo_wedge", "spoiler") => (Vec3::new(0.0, 0.520, 0.850), false),
        ("anvil_cruiser", "exhaust_glow") => (Vec3::new(0.0, 0.260, 1.040), true),
        ("shadow_dart", "wings") => (Vec3::new(0.0, 0.171, 0.580), false),
        ("shadow_dart", "exhaust_glow") => (Vec3::new(0.0, 0.220, 1.040), false),
        ("swerve_blade", "exhaust_glow") => (Vec3::new(0.0, 0.240, 0.920), false),
        _ => (Vec3::ZERO, false),
    }
}

fn pivot_for_rider_node(character_id: &str, node: &str) -> Vec3 {
    match (character_id, node) {
        ("mr_flying_jelly_bean", "top_hat") => Vec3::new(-0.016, 0.638, 0.003),
        ("mr_flying_jelly_bean", "wings") => Vec3::new(0.0, 0.534, 0.251),
        ("mr_flying_jelly_bean", "monocle" | "mustache") => Vec3::new(0.0, 0.440, -0.220),
        ("tock", "windup_key") => Vec3::new(0.0, 0.340, 0.385),
        ("tock", "antenna" | "antenna_bulb") => Vec3::new(0.0, 0.660, 0.0),
        ("vesper", "cape") => Vec3::new(0.0, 0.352, 0.220),
        ("nimba", "scarf_tails") => Vec3::new(0.090, 0.275, 0.260),
        ("pip", "antenna" | "antenna_star") => Vec3::new(0.0, 0.620, 0.0),
        ("blitz", "tail" | "tail_tip") => Vec3::new(0.0, 0.220, 0.340),
        ("blitz" | "vesper", "ears" | "ear_tips") => Vec3::new(0.0, 0.580, 0.0),
        (_, "hands" | "fists") => Vec3::new(0.0, 0.310, -0.020),
        _ => Vec3::ZERO,
    }
}

fn apply_pivot_delta(
    rest: &Transform,
    pivot: Vec3,
    offset: Vec3,
    euler: Vec3,
    scale_mult: Vec3,
) -> Transform {
    let rot_delta = Quat::from_euler(EulerRot::YXZ, euler.y, euler.x, euler.z);
    let rotation = (rest.rotation * rot_delta).normalize();
    let scale = rest.scale * scale_mult;
    let translation = rest.translation + (pivot - rot_delta * (scale_mult * pivot)) + offset;
    Transform {
        translation,
        rotation,
        scale,
    }
}

fn ensure_vfx_children(
    mut commands: Commands,
    server: Res<AssetServer>,
    mut racer: Query<(Entity, &mut PlayerAnimRuntime), With<PlayerRacer>>,
) {
    let Ok((entity, mut runtime)) = racer.single_mut() else {
        return;
    };
    if runtime.vfx_spawned {
        return;
    }
    runtime.vfx_spawned = true;

    let specs = [
        (
            VfxSlot::ChargeSparks,
            "models/interact/charge_sparks.glb",
            Vec3::new(2.2, 0.45, 2.2),
            [1.0, 0.72, 0.16],
            Vec3::new(0.0, 0.05, 0.0),
        ),
        (
            VfxSlot::BoostCone,
            "models/interact/boost_cone.glb",
            Vec3::new(1.5, 1.4, 1.8),
            [0.24, 0.92, 1.0],
            Vec3::new(0.0, 0.25, 1.25),
        ),
        (
            VfxSlot::LandingRing,
            "models/interact/landing_ring.glb",
            Vec3::new(2.8, 0.12, 2.8),
            [1.0, 0.86, 0.24],
            Vec3::new(0.0, -0.45, 0.0),
        ),
        (
            VfxSlot::RailSparks,
            "models/interact/rail_sparks.glb",
            Vec3::new(1.8, 0.3, 1.9),
            [1.0, 0.90, 0.40],
            Vec3::new(0.0, -0.25, 0.35),
        ),
        (
            VfxSlot::GlideWind,
            "models/interact/glide_wind_rings.glb",
            Vec3::new(3.0, 1.6, 2.4),
            [0.35, 0.92, 1.0],
            Vec3::new(0.0, 0.25, 0.10),
        ),
        (
            VfxSlot::StallSparks,
            "models/interact/stall_sparks.glb",
            Vec3::new(2.2, 1.3, 2.2),
            [1.0, 0.32, 0.18],
            Vec3::new(0.0, 0.35, 0.0),
        ),
    ];

    for (slot, asset, size, color, offset) in specs {
        commands.spawn((
            ChildOf(entity),
            slot,
            model(&server, asset, size, color),
            Transform::from_translation(offset),
            Visibility::Hidden,
        ));
    }
}

#[allow(clippy::type_complexity)]
fn bind_articulated_rig_nodes(
    mut commands: Commands,
    data: Res<GameData>,
    machine_roots: Query<(Entity, &Children), (With<MachineModelRoot>, Without<RigNodesBound>)>,
    rider_roots: Query<(Entity, &Children), (With<RiderModelRoot>, Without<RigNodesBound>)>,
    children_q: Query<&Children>,
    named_q: Query<(&Name, &Transform)>,
) {
    let machine_id = data.active_machine().id.as_str();
    for (root, root_children) in &machine_roots {
        let mut stack: Vec<Entity> = root_children.iter().collect();
        let mut found_any = false;
        while let Some(ent) = stack.pop() {
            if let Ok((name, tf)) = named_q.get(ent) {
                found_any = true;
                let clean = name.as_str().split('.').next().unwrap_or(name.as_str());
                if let Some(role) = classify_machine_node(machine_id, clean) {
                    let (pivot, keep_scale_x) = pivot_for_machine_node(machine_id, clean);
                    commands.entity(ent).insert(BoundMachinePart {
                        role,
                        rest: *tf,
                        pivot,
                        keep_scale_x,
                    });
                }
            }
            if let Ok(kids) = children_q.get(ent) {
                stack.extend(kids.iter());
            }
        }
        if found_any {
            commands.entity(root).insert(RigNodesBound);
        }
    }

    let rider_id = data.active_character().id.as_str();
    for (root, root_children) in &rider_roots {
        let mut stack: Vec<Entity> = root_children.iter().collect();
        let mut found_any = false;
        while let Some(ent) = stack.pop() {
            if let Ok((name, tf)) = named_q.get(ent) {
                found_any = true;
                let clean = name.as_str().split('.').next().unwrap_or(name.as_str());
                if let Some(role) = classify_rider_node(rider_id, clean) {
                    let pivot = pivot_for_rider_node(rider_id, clean);
                    commands.entity(ent).insert(BoundRiderPart {
                        role,
                        rest: *tf,
                        pivot,
                    });
                }
            }
            if let Ok(kids) = children_q.get(ent) {
                stack.extend(kids.iter());
            }
        }
        if found_any {
            commands.entity(root).insert(RigNodesBound);
        }
    }
}

#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn step_player_animation(
    time: Res<Time>,
    game_data: Res<GameData>,
    mut audio_queue: ResMut<AudioCueQueue>,
    mut racer_q: Query<
        (
            &mut HoverKinematics,
            &CollectedPatches,
            &RailGrindState,
            &QuickSpinState,
            &CannonFlightState,
            &FlightState,
            &RacerControlSnapshot,
            &mut AnimStateMachine,
            &mut LandingAnimState,
            &mut SecondaryMotionState,
            &mut AnimVfxState,
            &mut PlayerAnimRuntime,
        ),
        With<PlayerRacer>,
    >,
) {
    let Ok((
        mut kin,
        patches,
        rail,
        spin,
        cannon,
        flight,
        ctrl,
        mut sm,
        mut landing,
        mut secondary,
        mut vfx,
        mut runtime,
    )) = racer_q.single_mut()
    else {
        return;
    };

    let dt = time.delta_secs().clamp(0.0, 0.05);
    let elapsed = time.elapsed_secs();
    runtime.wing_sfx_cd = (runtime.wing_sfx_cd - dt).max(0.0);
    runtime.charge_sfx_cd = (runtime.charge_sfx_cd - dt).max(0.0);
    runtime.rail_sfx_cd = (runtime.rail_sfx_cd - dt).max(0.0);

    if ctrl.just_triggered_signature {
        runtime.signature_timer = 0.65;
    } else {
        runtime.signature_timer = (runtime.signature_timer - dt).max(0.0);
    }

    let just_launched = runtime.prev_grounded && !kin.grounded && kin.vertical_velocity > 4.0;
    let just_landed = !runtime.prev_grounded && kin.grounded;

    if !kin.grounded {
        runtime.airborne_time_before_land += dt;
    }

    if just_launched {
        secondary.on_jump_impulse(kin.vertical_velocity);
    }

    if just_landed {
        let impact_down = (-runtime.prev_vertical_vel).max(0.0);
        let grade = evaluate_landing(
            kin.pitch,
            kin.roll,
            ctrl.surface_normal,
            impact_down,
            runtime.airborne_time_before_land,
        );
        landing.trigger(grade, impact_down);
        secondary.on_landing_impulse(impact_down);
        let spec = effective_machine_spec(
            game_data.active_machine(),
            game_data.active_character(),
            patches,
        );
        kin.forward_speed =
            (kin.forward_speed * grade.speed_multiplier()).min(spec.max_speed * 1.15);
        match grade {
            LandingGrade::Perfect => {
                kin.boost_flash = kin.boost_flash.max(0.65);
                audio_queue.push(AudioCue::PerfectLanding);
            }
            LandingGrade::NoseBonk => {
                audio_queue.push(AudioCue::HardBonk);
            }
            LandingGrade::Clean | LandingGrade::Hard => {}
        }
        runtime.airborne_time_before_land = 0.0;
    }

    runtime.prev_grounded = kin.grounded;
    runtime.prev_vertical_vel = kin.vertical_velocity;

    let spec = effective_machine_spec(
        game_data.active_machine(),
        game_data.active_character(),
        patches,
    );
    let inputs = AnimInputs {
        grounded: kin.grounded,
        forward_speed: kin.forward_speed,
        cruise_speed: spec.cruise_speed,
        vertical_velocity: kin.vertical_velocity,
        steer: ctrl.steer,
        pitch_input: ctrl.pitch,
        action_held: ctrl.action_held,
        charge: kin.charge,
        boost_flash: kin.boost_flash,
        is_grinding: rail.is_grinding(),
        is_spinning: spin.is_spinning(),
        in_cannon: cannon.is_controlling(),
        low_lift: flight.status == FlightStatus::LowLift,
        stalled: flight.status == FlightStatus::Stalled,
        just_launched,
        just_landed,
        signature_active: runtime.signature_timer > 0.0,
    };

    if sm.step(&inputs, dt).is_some() {
        runtime.prev_pose = runtime.active_pose;
    }

    secondary.step(
        kin.forward_speed,
        kin.vertical_velocity,
        ctrl.steer,
        elapsed,
        dt,
    );

    let char_id = game_data.active_character().id.as_str();
    let mach_id = game_data.active_machine().id.as_str();
    let char_prof = character_profile(char_id);
    let mach_prof = machine_profile(mach_id);

    let target_pose = sample_state_pose(
        sm.current,
        sm.state_time,
        elapsed,
        &kin,
        &spec,
        ctrl,
        spin,
        cannon,
        flight,
        &mut landing,
        char_id,
        &char_prof,
        &mach_prof,
        runtime.signature_timer,
        dt,
        &mut runtime,
    );

    // Blend smoothly from previous pose during transitions
    let mut pose = runtime.prev_pose.lerp(target_pose, sm.blend_alpha());

    // Layer deterministic secondary follow-through springs onto headgear, trailing cloth & facial flair
    pose.rider.headgear.offset += secondary.headgear_spring.value * char_prof.headgear_bounce_mult;
    pose.rider.trailing.rotation_euler.x +=
        secondary.trailing_pitch.value * char_prof.trailing_flutter_mult;
    pose.rider.trailing.rotation_euler.y +=
        secondary.trailing_sway.value * char_prof.trailing_flutter_mult;
    pose.rider.facial_flair.offset.y += secondary.flair_bounce.value * 0.06;
    pose.rider.spin_accessory = secondary.windup_angle_rad;

    runtime.active_pose = pose.sanitized();
    runtime.charge_level = kin.charge;

    // Periodic contextual audio cues for animation beats
    if sm.current == PlayerAnimState::ChargeCrouch
        && kin.charge > 0.25
        && runtime.charge_sfx_cd <= 0.0
    {
        audio_queue.push(AudioCue::ChargeHum);
        runtime.charge_sfx_cd = 0.72;
    }
    if sm.current == PlayerAnimState::RailGrindSurf && runtime.rail_sfx_cd <= 0.0 {
        audio_queue.push(AudioCue::RailSpark);
        runtime.rail_sfx_cd = 0.48;
    }
    if matches!(
        sm.current,
        PlayerAnimState::SoarFlight | PlayerAnimState::LowLiftFlutter
    ) && (char_prof.has_wings || mach_prof.wing_flap_amp > 0.2)
        && runtime.wing_sfx_cd <= 0.0
    {
        audio_queue.push(AudioCue::WingFlap);
        runtime.wing_sfx_cd = if sm.current == PlayerAnimState::LowLiftFlutter {
            0.28
        } else {
            0.55
        };
    }

    let speed_ratio = (kin.forward_speed / spec.max_speed.max(1.0)).clamp(0.0, 1.2);
    let landing_ring_progress = if landing.active && landing.duration > 0.0 {
        (landing.elapsed / landing.duration).clamp(0.0, 1.0)
    } else {
        0.0
    };
    *vfx = evaluate_anim_vfx(&AnimVfxInputs {
        charge: kin.charge,
        boost_flash: kin.boost_flash,
        speed_ratio,
        grounded: kin.grounded,
        is_grinding: rail.is_grinding(),
        is_spinning: spin.is_spinning(),
        low_lift: flight.status == FlightStatus::LowLift,
        stalled: flight.status == FlightStatus::Stalled,
        landing_ring_progress,
        perfect_landing: landing.grade == LandingGrade::Perfect,
        elapsed_secs: elapsed,
    });
}

#[allow(clippy::too_many_arguments)]
fn sample_state_pose(
    state: PlayerAnimState,
    state_time: f32,
    elapsed: f32,
    kin: &HoverKinematics,
    spec: &crate::config::MachineSpec,
    ctrl: &RacerControlSnapshot,
    spin: &QuickSpinState,
    cannon: &CannonFlightState,
    flight: &FlightState,
    landing: &mut LandingAnimState,
    char_id: &str,
    char_prof: &crate::animation::character_profiles::CharacterAnimProfile,
    mach_prof: &crate::animation::machine_profiles::MachineAnimProfile,
    signature_timer: f32,
    dt: f32,
    runtime: &mut PlayerAnimRuntime,
) -> CombinedAnimPose {
    let mut pose = CombinedAnimPose::IDENTITY;
    let mut wing_flap = 0.0_f32;
    let mut spoiler_pitch = 0.0_f32;
    let mut wheel_spin_rate = kin.forward_speed * 0.45;

    match state {
        PlayerAnimState::IdleHover => {
            let s = sample_idle_hover(elapsed);
            pose.machine.root = PartDelta {
                offset: Vec3::new(0.0, s.machine_bob_y * mach_prof.hover_bob_amp, 0.0),
                rotation_euler: Vec3::new(s.machine_pitch_rad, 0.0, s.machine_roll_rad),
                scale_mult: s.machine_scale,
            };
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset * char_prof.bob_amp,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.trailing.rotation_euler.x = s.trailing_flutter_rad;
            wheel_spin_rate = s.wheel_spin_rate_rad_s;
        }
        PlayerAnimState::CruiseGlide => {
            let s =
                sample_cruise_moving(state_time, kin.forward_speed, spec.cruise_speed, ctrl.steer);
            pose.machine.root = PartDelta {
                offset: Vec3::new(0.0, s.machine_bob_y * mach_prof.hover_bob_amp, 0.0),
                rotation_euler: Vec3::new(
                    s.machine_pitch_rad,
                    0.0,
                    s.machine_roll_rad * mach_prof.bank_mult,
                ),
                scale_mult: s.machine_scale,
            };
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler * char_prof.lean_mult,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.trailing.rotation_euler.x = s.trailing_flutter_rad;
            wheel_spin_rate = s.wheel_spin_rate_rad_s;
        }
        PlayerAnimState::DriftCarve => {
            let s = sample_drift_carve(state_time, kin.forward_speed, ctrl.steer, kin.charge);
            pose.machine.root = PartDelta {
                offset: Vec3::new(0.0, s.machine_bob_y, 0.0),
                rotation_euler: Vec3::new(
                    s.machine_pitch_rad,
                    0.0,
                    s.machine_roll_rad * mach_prof.bank_mult,
                ),
                scale_mult: s.machine_scale,
            };
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler * char_prof.lean_mult,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.trailing.rotation_euler.x = s.trailing_flutter_rad;
            spoiler_pitch = 0.22;
            wheel_spin_rate = s.wheel_spin_rate_rad_s;
        }
        PlayerAnimState::ChargeCrouch => {
            let s = sample_charge_crouch(kin.charge, elapsed);
            let squat =
                Vec3::ONE.lerp(s.machine_scale, mach_prof.charge_squat_mult.clamp(0.6, 1.4));
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: Vec3::new(s.machine_pitch_rad, 0.0, 0.0),
                scale_mult: squat,
            };
            pose.machine.wings.scale_mult = Vec3::new(s.wing_spread_scale, 1.0, 1.0);
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: Vec3::new(s.rider_pitch_rad, 0.0, 0.0),
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            spoiler_pitch = 0.38 * kin.charge;
        }
        PlayerAnimState::BoostSnap => {
            let s = sample_boost_snap(kin.boost_flash, state_time);
            let stretch = Vec3::ONE.lerp(
                s.machine_scale,
                mach_prof.boost_stretch_mult.clamp(0.7, 1.4),
            );
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: Vec3::new(s.machine_pitch_rad, 0.0, 0.0),
                scale_mult: stretch,
            };
            pose.machine.wings.scale_mult = Vec3::new(s.wing_spread_scale, 1.0, 1.0);
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: Vec3::new(s.rider_pitch_rad, 0.0, 0.0),
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            spoiler_pitch = -0.14;
        }
        PlayerAnimState::RampTakeoff => {
            let s = sample_ramp_takeoff(state_time, kin.vertical_velocity);
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.wings.rotation_euler.x = s.wing_flap_rad * char_prof.wing_flap_mult;
            pose.rider.trailing.rotation_euler.x = s.trailing_stream_rad;
            wing_flap = s.wing_flap_rad;
        }
        PlayerAnimState::SoarFlight => {
            let s = sample_soar_flight(elapsed, ctrl.pitch, ctrl.steer, flight.glide_energy);
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.machine.wings.scale_mult = Vec3::new(s.wing_span_scale, 1.0, 1.0);
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.wings.rotation_euler.x = s.wing_flap_rad * char_prof.wing_flap_mult;
            pose.rider.trailing.rotation_euler.x = s.trailing_stream_rad;
            wing_flap = s.wing_flap_rad;
        }
        PlayerAnimState::DiveTuck => {
            let s = sample_dive_tuck(elapsed, kin.forward_speed);
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.machine.wings.scale_mult = Vec3::new(s.wing_span_scale, 1.0, 1.0);
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.trailing.rotation_euler.x = s.trailing_stream_rad;
            wing_flap = s.wing_flap_rad;
        }
        PlayerAnimState::LowLiftFlutter | PlayerAnimState::StallWobble => {
            let s = sample_low_lift_or_stall(
                elapsed,
                flight.glide_energy,
                state == PlayerAnimState::StallWobble,
            );
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.machine.stall_flash_intensity = s.stall_flash;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.wings.rotation_euler.x = s.wing_flap_rad * char_prof.wing_flap_mult;
            wing_flap = s.wing_flap_rad;
        }
        PlayerAnimState::QuickSpinTwirl => {
            let progress = (spin.spin_angle / (std::f32::consts::TAU * 2.0)).clamp(0.0, 1.0);
            let s = sample_quick_spin(progress, spin.spin_angle);
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.machine.wings.scale_mult = Vec3::new(s.wing_spread_scale, 1.0, 1.0);
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.feet.offset = s.feet_offset;
        }
        PlayerAnimState::RailGrindSurf => {
            let s = sample_rail_grind_surf(elapsed, kin.forward_speed, ctrl.steer);
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
            pose.rider.feet.offset = s.feet_offset;
        }
        PlayerAnimState::LandingImpact => {
            if let Some(lp) = landing.step(dt) {
                pose.machine.root = PartDelta {
                    offset: lp.machine_offset,
                    rotation_euler: lp.machine_euler,
                    scale_mult: lp.machine_scale,
                };
                pose.rider.root.offset = lp.rider_offset;
                pose.rider.hands.offset = lp.hands_offset;
            }
        }
        PlayerAnimState::CannonBallistic => {
            let (charging, progress) = match cannon.phase {
                CannonPhase::Charging {
                    elapsed, duration, ..
                } => (true, (elapsed / duration.max(0.01)).clamp(0.0, 1.0)),
                CannonPhase::InFlight {
                    elapsed, duration, ..
                } => (false, (elapsed / duration.max(0.01)).clamp(0.0, 1.0)),
                CannonPhase::Idle => (false, 1.0),
            };
            let s = sample_cannon_ballistic(charging, progress, elapsed);
            pose.machine.root = PartDelta {
                offset: s.machine_offset,
                rotation_euler: s.machine_euler,
                scale_mult: s.machine_scale,
            };
            pose.machine.thruster_scale = s.thruster_scale;
            pose.rider.root = PartDelta {
                offset: s.rider_offset,
                rotation_euler: s.rider_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = s.hands_offset;
        }
        PlayerAnimState::SignatureFlourish => {
            let progress = (1.0 - (signature_timer / 0.65)).clamp(0.0, 1.0);
            let f = sample_signature_flourish(char_id, progress);
            pose.rider.body = PartDelta {
                offset: f.body_offset,
                rotation_euler: f.body_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.headgear = PartDelta {
                offset: f.headgear_offset,
                rotation_euler: f.headgear_euler,
                scale_mult: Vec3::ONE,
            };
            pose.rider.hands.offset = f.hands_offset;
            pose.rider.wings.rotation_euler.x = f.wing_burst_rad;
            pose.rider.facial_flair.scale_mult = Vec3::splat(f.flair_scale);
            wing_flap = f.wing_burst_rad;
        }
    }

    if state != PlayerAnimState::LandingImpact && landing.active {
        let _ = landing.step(dt);
    }

    runtime.spinner_angle =
        (runtime.spinner_angle + wheel_spin_rate * dt).rem_euclid(std::f32::consts::TAU);
    runtime.wing_flap_rad = wing_flap;
    runtime.spoiler_pitch_rad = spoiler_pitch;
    pose.machine.spinner_angle_rad = runtime.spinner_angle;
    pose.machine.spoiler_pitch_rad = spoiler_pitch;
    pose
}

#[allow(clippy::type_complexity)]
fn apply_rig_and_vfx_transforms(
    game_data: Res<GameData>,
    racer_q: Query<(&PlayerAnimRuntime, &AnimVfxState), With<PlayerRacer>>,
    mut machine_root_q: Query<
        &mut Transform,
        (
            With<MachineModelRoot>,
            Without<RiderModelRoot>,
            Without<BoundMachinePart>,
            Without<BoundRiderPart>,
            Without<VfxSlot>,
        ),
    >,
    mut rider_root_q: Query<
        &mut Transform,
        (
            With<RiderModelRoot>,
            Without<MachineModelRoot>,
            Without<BoundMachinePart>,
            Without<BoundRiderPart>,
            Without<VfxSlot>,
        ),
    >,
    mut machine_parts_q: Query<
        (&BoundMachinePart, &mut Transform),
        (
            Without<MachineModelRoot>,
            Without<RiderModelRoot>,
            Without<BoundRiderPart>,
            Without<VfxSlot>,
        ),
    >,
    mut rider_parts_q: Query<
        (&BoundRiderPart, &mut Transform),
        (
            Without<MachineModelRoot>,
            Without<RiderModelRoot>,
            Without<BoundMachinePart>,
            Without<VfxSlot>,
        ),
    >,
    mut vfx_q: Query<
        (&VfxSlot, &mut Transform, &mut Visibility),
        (
            Without<MachineModelRoot>,
            Without<RiderModelRoot>,
            Without<BoundMachinePart>,
            Without<BoundRiderPart>,
        ),
    >,
) {
    let Ok((runtime, vfx)) = racer_q.single() else {
        return;
    };
    let pose = runtime.active_pose;
    let mach_prof = machine_profile(&game_data.active_machine().id);

    // Apply whole-machine squash/stretch/bob directly to MachineModelRoot (prevents child shear!)
    for mut tf in &mut machine_root_q {
        *tf = pose.machine.root.apply_to(&Transform::IDENTITY);
    }

    // Apply rider root posture atop the seat (0, 0.35, 0.05)
    let rider_rest = Transform::from_xyz(0.0, 0.35, 0.05);
    for mut tf in &mut rider_root_q {
        *tf = pose.rider.root.apply_to(&rider_rest);
    }

    // Apply pivot-aware articulated transforms to every bound machine part
    for (part, mut tf) in &mut machine_parts_q {
        let (offset, euler, mut scale_mult) = compute_part_transform_delta(
            part.role,
            &mach_prof,
            runtime.wing_flap_rad,
            pose.machine.thruster_scale,
            pose.machine.spinner_angle_rad,
            pose.machine.spoiler_pitch_rad,
            runtime.charge_level,
        );
        if part.keep_scale_x {
            scale_mult.x = 1.0;
        }
        *tf = apply_pivot_delta(&part.rest, part.pivot, offset, euler, scale_mult);
    }

    // Apply pivot-aware articulated transforms to every bound rider part
    for (part, mut tf) in &mut rider_parts_q {
        let delta = match part.role {
            RiderPartRole::Body => pose.rider.body,
            RiderPartRole::Hands => pose.rider.hands,
            RiderPartRole::Feet => pose.rider.feet,
            RiderPartRole::Wings => pose.rider.wings,
            RiderPartRole::Headgear => pose.rider.headgear,
            RiderPartRole::FacialFlair => pose.rider.facial_flair,
            RiderPartRole::Trailing => pose.rider.trailing,
            RiderPartRole::SpinAccessory => PartDelta {
                offset: Vec3::ZERO,
                rotation_euler: Vec3::new(0.0, 0.0, pose.rider.spin_accessory),
                scale_mult: Vec3::ONE,
            },
        };
        *tf = apply_pivot_delta(
            &part.rest,
            part.pivot,
            delta.offset,
            delta.rotation_euler,
            delta.scale_mult,
        );
    }

    // Drive visibility & scale on all 6 animation VFX overlays
    for (slot, mut tf, mut vis) in &mut vfx_q {
        let (show, scale) = match slot {
            VfxSlot::ChargeSparks => (vfx.charge_sparks_visible, vfx.charge_sparks_scale),
            VfxSlot::BoostCone => (vfx.boost_cone_visible, vfx.boost_cone_scale),
            VfxSlot::LandingRing => (vfx.landing_ring_visible, vfx.landing_ring_scale),
            VfxSlot::RailSparks => (
                vfx.rail_sparks_visible,
                0.8 + 0.4 * vfx.rail_sparks_intensity,
            ),
            VfxSlot::GlideWind => (vfx.glide_wind_visible, vfx.glide_wind_scale),
            VfxSlot::StallSparks => (
                vfx.stall_sparks_visible && vfx.stall_sparks_pulse > 0.35,
                0.85 + 0.35 * vfx.stall_sparks_pulse,
            ),
        };
        *vis = if show {
            Visibility::Inherited
        } else {
            Visibility::Hidden
        };
        if show {
            tf.scale = Vec3::splat(scale.clamp(0.1, 4.0));
        }
    }
}
