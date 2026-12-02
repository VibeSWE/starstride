//! Per-machine articulated animation profiles and GLB child-node bindings.
//!
//! Every Starstride hover machine ships as a `.glb` whose named child nodes can
//! be animated independently (wings flap, glows pulse, wheels spin, spoilers
//! pitch). This module is pure math + lookup tables: it decides *which* nodes
//! animate, *how strongly* each machine reacts, and the bounded transform delta
//! for a part given the current animation drivers. It has no ECS systems and
//! no OS-only APIs, so it is safe on both native and `wasm32-unknown-unknown`.

use bevy::prelude::*;

/// Semantic role of an animated child node inside a machine GLB.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum MachinePartRole {
    /// Main lifting surface that flaps/flexes (wings, stub wings, blades, fins).
    AeroWing,
    /// Wing tip / tip light that exaggerates the flap and pulses with thrust.
    WingTip,
    /// Exhaust or engine glow that stretches and scales with thrust.
    ThrusterGlow,
    /// Rotating spinner, hub or hover wheel.
    SpinnerOrWheel,
    /// Spinning, breathing hover ring under the machine.
    HoverRing,
    /// Pitching control surface (spoiler, tail fin, rudder).
    ActiveSpoiler,
    /// Forward ram plate / shield that braces and pushes out on charge.
    RamOrShield,
}

/// Tunable per-machine animation response.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MachineAnimProfile {
    pub id: &'static str,
    /// Multiplier on the incoming wing flap angle.
    pub wing_flap_amp: f32,
    /// Idle hover bob amplitude in metres.
    pub hover_bob_amp: f32,
    /// How deeply the machine compresses while charging.
    pub charge_squat_mult: f32,
    /// How dramatically glows/body stretch while boosting.
    pub boost_stretch_mult: f32,
    /// Multiplier on banking roll while turning.
    pub bank_mult: f32,
    /// Whether the machine has continuously spinning parts.
    pub has_spinning_parts: bool,
}

/// All known machine ids, in roster order.
pub const MACHINE_IDS: [&str; 8] = [
    "comet_star",
    "zephyr_wing",
    "turbo_wedge",
    "anvil_cruiser",
    "shadow_dart",
    "jet_skimmer",
    "swerve_blade",
    "sky_chariot",
];

/// Profile used for unknown machine ids.
pub const FALLBACK_PROFILE: MachineAnimProfile = MachineAnimProfile {
    id: "fallback",
    wing_flap_amp: 0.5,
    hover_bob_amp: 0.06,
    charge_squat_mult: 1.0,
    boost_stretch_mult: 1.0,
    bank_mult: 1.0,
    has_spinning_parts: false,
};

const PROFILES: [MachineAnimProfile; 8] = [
    MachineAnimProfile {
        id: "comet_star",
        wing_flap_amp: 0.3,
        hover_bob_amp: 0.12,
        charge_squat_mult: 1.0,
        boost_stretch_mult: 1.1,
        bank_mult: 1.0,
        has_spinning_parts: true,
    },
    MachineAnimProfile {
        id: "zephyr_wing",
        wing_flap_amp: 1.4,
        hover_bob_amp: 0.13,
        charge_squat_mult: 0.8,
        boost_stretch_mult: 1.15,
        bank_mult: 1.2,
        has_spinning_parts: false,
    },
    MachineAnimProfile {
        id: "turbo_wedge",
        wing_flap_amp: 0.25,
        hover_bob_amp: 0.03,
        charge_squat_mult: 1.6,
        boost_stretch_mult: 1.2,
        bank_mult: 0.9,
        has_spinning_parts: false,
    },
    MachineAnimProfile {
        id: "anvil_cruiser",
        wing_flap_amp: 0.0,
        hover_bob_amp: 0.02,
        charge_squat_mult: 1.5,
        boost_stretch_mult: 0.9,
        bank_mult: 0.6,
        has_spinning_parts: false,
    },
    MachineAnimProfile {
        id: "shadow_dart",
        wing_flap_amp: 0.8,
        hover_bob_amp: 0.06,
        charge_squat_mult: 0.9,
        boost_stretch_mult: 1.6,
        bank_mult: 1.2,
        has_spinning_parts: false,
    },
    MachineAnimProfile {
        id: "jet_skimmer",
        wing_flap_amp: 0.8,
        hover_bob_amp: 0.07,
        charge_squat_mult: 1.0,
        boost_stretch_mult: 1.3,
        bank_mult: 1.5,
        has_spinning_parts: true,
    },
    MachineAnimProfile {
        id: "swerve_blade",
        wing_flap_amp: 0.5,
        hover_bob_amp: 0.06,
        charge_squat_mult: 0.9,
        boost_stretch_mult: 1.6,
        bank_mult: 1.6,
        has_spinning_parts: false,
    },
    MachineAnimProfile {
        id: "sky_chariot",
        wing_flap_amp: 1.3,
        hover_bob_amp: 0.1,
        charge_squat_mult: 1.1,
        boost_stretch_mult: 1.1,
        bank_mult: 1.0,
        has_spinning_parts: true,
    },
];

/// Look up the animation profile for a machine, falling back to a neutral
/// profile for unknown ids so the game always animates something sensible.
pub fn machine_profile(machine_id: &str) -> MachineAnimProfile {
    PROFILES
        .iter()
        .find(|p| p.id == machine_id)
        .copied()
        .unwrap_or(FALLBACK_PROFILE)
}

/// Map a GLB child node name to its animated role for a given machine.
///
/// Static body parts (hulls, seats, canopies, exhaust housings…) return `None`.
/// Unknown machines use a generic name-based classification.
pub fn classify_machine_node(machine_id: &str, node_name: &str) -> Option<MachinePartRole> {
    use MachinePartRole::*;
    match (machine_id, node_name) {
        // comet_star
        ("comet_star", "tip_lights") => Some(WingTip),
        ("comet_star", "exhaust_glow") => Some(ThrusterGlow),
        ("comet_star", "hover_ring") => Some(HoverRing),
        ("comet_star", _) => None,
        // zephyr_wing
        ("zephyr_wing", "wings") => Some(AeroWing),
        ("zephyr_wing", "wing_tips") => Some(WingTip),
        ("zephyr_wing", "engine_glow") => Some(ThrusterGlow),
        ("zephyr_wing", "tail") => Some(ActiveSpoiler),
        ("zephyr_wing", _) => None,
        // turbo_wedge
        ("turbo_wedge", "fins") => Some(AeroWing),
        ("turbo_wedge", "spoiler") => Some(ActiveSpoiler),
        ("turbo_wedge", "exhaust_glow") => Some(ThrusterGlow),
        ("turbo_wedge", _) => None,
        // anvil_cruiser
        ("anvil_cruiser", "ram_plate" | "horns") => Some(RamOrShield),
        ("anvil_cruiser", "exhaust_glow") => Some(ThrusterGlow),
        ("anvil_cruiser", _) => None,
        // shadow_dart
        ("shadow_dart", "wings") => Some(AeroWing),
        ("shadow_dart", "fins") => Some(ActiveSpoiler),
        ("shadow_dart", "running_lights") => Some(WingTip),
        ("shadow_dart", "exhaust_glow") => Some(ThrusterGlow),
        ("shadow_dart", _) => None,
        // jet_skimmer
        ("jet_skimmer", "spinner") => Some(SpinnerOrWheel),
        ("jet_skimmer", "stub_wings") => Some(AeroWing),
        ("jet_skimmer", "tail_fin") => Some(ActiveSpoiler),
        ("jet_skimmer", "exhaust_glow") => Some(ThrusterGlow),
        ("jet_skimmer", _) => None,
        // swerve_blade
        ("swerve_blade", "blade") => Some(AeroWing),
        ("swerve_blade", "blade_tips") => Some(WingTip),
        ("swerve_blade", "tail_fin") => Some(ActiveSpoiler),
        ("swerve_blade", "exhaust_glow") => Some(ThrusterGlow),
        ("swerve_blade", _) => None,
        // sky_chariot
        ("sky_chariot", "wings") => Some(AeroWing),
        ("sky_chariot", "thruster_glow") => Some(ThrusterGlow),
        ("sky_chariot", "hover_wheels" | "wheel_hubs") => Some(SpinnerOrWheel),
        ("sky_chariot", "shield" | "shield_rim") => Some(RamOrShield),
        ("sky_chariot", "prow_star") => Some(WingTip),
        ("sky_chariot", _) => None,
        // Unknown machine: generic heuristics on common node names.
        (_, name) => generic_classify(name),
    }
}

fn generic_classify(name: &str) -> Option<MachinePartRole> {
    use MachinePartRole::*;
    let n = name.to_ascii_lowercase();
    if n.contains("glow") {
        Some(ThrusterGlow)
    } else if n.contains("tip") {
        Some(WingTip)
    } else if n.contains("wing") || n == "blade" {
        Some(AeroWing)
    } else if n.contains("spinner") || n.contains("wheel") || n.contains("hub") {
        Some(SpinnerOrWheel)
    } else if n.contains("hover_ring") {
        Some(HoverRing)
    } else if n.contains("spoiler") || n.contains("tail") {
        Some(ActiveSpoiler)
    } else if n.contains("ram") || n.contains("shield") {
        Some(RamOrShield)
    } else {
        None
    }
}

/// Maximum absolute rotation (radians) any delta may produce on a hinge axis.
pub const MAX_HINGE_RAD: f32 = 0.9;
/// Maximum absolute local offset (metres) any delta may produce per axis.
pub const MAX_OFFSET: f32 = 0.5;
/// Scale multiplier bounds.
pub const MIN_SCALE: f32 = 0.2;
pub const MAX_SCALE: f32 = 3.0;

#[inline]
fn finite_or_zero(v: f32) -> f32 {
    if v.is_finite() { v } else { 0.0 }
}

#[inline]
fn hinge(v: f32) -> f32 {
    finite_or_zero(v).clamp(-MAX_HINGE_RAD, MAX_HINGE_RAD)
}

/// Compute the local transform delta for an animated part.
///
/// Inputs:
/// - `wing_flap_rad`: base flap angle from the flight model (scaled per machine).
/// - `thruster_scale`: thrust intensity, `1.0` = idle cruise.
/// - `spinner_angle_rad`: accumulated spin angle for wheels/rings/spinners.
/// - `spoiler_pitch_rad`: requested spoiler/tail pitch.
/// - `charge`: charge amount in `0..=1`.
///
/// Returns `(offset, euler_xyz, scale_mult)`; every component is finite and
/// bounded so a bad driver value can never explode a mesh.
pub fn compute_part_transform_delta(
    role: MachinePartRole,
    profile: &MachineAnimProfile,
    wing_flap_rad: f32,
    thruster_scale: f32,
    spinner_angle_rad: f32,
    spoiler_pitch_rad: f32,
    charge: f32,
) -> (Vec3, Vec3, Vec3) {
    let flap = finite_or_zero(wing_flap_rad);
    let thrust = finite_or_zero(thruster_scale).clamp(0.0, 2.5);
    let spin = finite_or_zero(spinner_angle_rad).rem_euclid(std::f32::consts::TAU);
    let pitch = finite_or_zero(spoiler_pitch_rad);
    let charge = finite_or_zero(charge).clamp(0.0, 1.0);
    let squat = finite_or_zero(profile.charge_squat_mult).clamp(0.0, 3.0);
    let stretch = finite_or_zero(profile.boost_stretch_mult).clamp(0.0, 3.0);
    let flap_amp = finite_or_zero(profile.wing_flap_amp).clamp(0.0, 3.0);
    let bob = finite_or_zero(profile.hover_bob_amp).clamp(0.0, 0.5);

    let (offset, euler, scale) = match role {
        MachinePartRole::AeroWing => {
            // Wings flex down under charge load and flap about the forward axis.
            let roll = hinge(flap * flap_amp);
            let sag = -charge * 0.03 * squat;
            (
                Vec3::new(0.0, sag, 0.0),
                Vec3::new(0.0, 0.0, roll),
                Vec3::new(1.0 + 0.04 * (thrust - 1.0).max(0.0), 1.0, 1.0),
            )
        }
        MachinePartRole::WingTip => {
            // Tips exaggerate the flap and pulse brighter/bigger with thrust.
            let roll = hinge(flap * flap_amp * 1.4);
            let pulse = 1.0 + 0.15 * (thrust - 1.0) + 0.1 * charge;
            (
                Vec3::new(0.0, -charge * 0.02 * squat, 0.0),
                Vec3::new(0.0, 0.0, roll),
                Vec3::splat(pulse),
            )
        }
        MachinePartRole::ThrusterGlow => {
            // Glow widens with thrust and stretches backwards (+Z) on boost.
            let width = 0.6 + 0.4 * thrust + 0.2 * charge;
            let length = width * (1.0 + (thrust - 1.0).max(0.0) * stretch);
            (
                Vec3::new(0.0, 0.0, (length - 1.0) * 0.1),
                Vec3::ZERO,
                Vec3::new(width, width, length),
            )
        }
        MachinePartRole::SpinnerOrWheel => {
            // Hover wheels roll about X; propeller spinners spin about the nose (Z).
            let euler = if profile.id == "sky_chariot" {
                Vec3::new(spin, 0.0, 0.0)
            } else {
                Vec3::new(0.0, 0.0, spin)
            };
            (Vec3::ZERO, euler, Vec3::ONE)
        }
        MachinePartRole::HoverRing => {
            // Ring spins about Y, presses down and breathes outward under charge.
            let breathe = 1.0 + 0.15 * charge + 0.05 * (thrust - 1.0);
            (
                Vec3::new(0.0, -charge * bob * 0.5 * squat, 0.0),
                Vec3::new(0.0, spin, 0.0),
                Vec3::new(breathe, 1.0, breathe),
            )
        }
        MachinePartRole::ActiveSpoiler => {
            // Spoiler/tail pitches on request and tucks a little extra when charging.
            let p = hinge(pitch + charge * 0.15 * squat);
            (Vec3::ZERO, Vec3::new(p, 0.0, 0.0), Vec3::ONE)
        }
        MachinePartRole::RamOrShield => {
            // Ram/shield braces forward (-Z) and swells slightly with charge.
            (
                Vec3::new(0.0, -charge * 0.02 * squat, -charge * 0.08 * squat),
                Vec3::new(-charge * 0.1, 0.0, 0.0),
                Vec3::splat(1.0 + charge * 0.06 * squat),
            )
        }
    };

    let offset = offset.clamp(Vec3::splat(-MAX_OFFSET), Vec3::splat(MAX_OFFSET));
    let scale = scale.clamp(Vec3::splat(MIN_SCALE), Vec3::splat(MAX_SCALE));
    (offset, euler, scale)
}

#[cfg(test)]
mod tests {
    use super::*;

    const ALL_NODES: [(&str, &[&str]); 8] = [
        (
            "comet_star",
            &[
                "board",
                "star_inlay",
                "seat",
                "tip_lights",
                "exhaust",
                "exhaust_glow",
                "hover_ring",
            ],
        ),
        (
            "zephyr_wing",
            &[
                "fuselage",
                "nose",
                "canopy",
                "wings",
                "wing_tips",
                "tail",
                "engine_glow",
            ],
        ),
        (
            "turbo_wedge",
            &[
                "hull",
                "canopy",
                "fins",
                "spoiler",
                "exhaust",
                "exhaust_glow",
            ],
        ),
        (
            "anvil_cruiser",
            &[
                "hull",
                "ram_plate",
                "armor_skirts",
                "horns",
                "cabin",
                "visor",
                "exhaust",
                "exhaust_glow",
            ],
        ),
        (
            "shadow_dart",
            &[
                "fuselage",
                "canopy",
                "wings",
                "fins",
                "running_lights",
                "exhaust",
                "exhaust_glow",
            ],
        ),
        (
            "jet_skimmer",
            &[
                "turbine",
                "intake_ring",
                "intake",
                "spinner",
                "exhaust",
                "exhaust_glow",
                "saddle",
                "handlebar",
                "skids",
                "struts",
                "stub_wings",
                "tail_fin",
            ],
        ),
        (
            "swerve_blade",
            &[
                "blade",
                "blade_inlay",
                "blade_tips",
                "pod",
                "canopy",
                "tail_fin",
                "exhaust",
                "exhaust_glow",
            ],
        ),
        (
            "sky_chariot",
            &[
                "keel",
                "floor",
                "shield",
                "shield_rim",
                "prow_star",
                "hover_wheels",
                "wheel_hubs",
                "wings",
                "thruster_glow",
            ],
        ),
    ];

    fn assert_finite_bounded(d: (Vec3, Vec3, Vec3)) {
        let (o, e, s) = d;
        assert!(o.is_finite() && e.is_finite() && s.is_finite(), "{d:?}");
        assert!(o.abs().max_element() <= MAX_OFFSET + 1e-6, "{d:?}");
        assert!(
            e.abs().max_element() <= std::f32::consts::TAU + 1e-4,
            "{d:?}"
        );
        assert!(s.min_element() >= MIN_SCALE - 1e-6, "{d:?}");
        assert!(s.max_element() <= MAX_SCALE + 1e-6, "{d:?}");
    }

    #[test]
    fn all_eight_profiles_resolve_with_matching_ids() {
        for id in MACHINE_IDS {
            let p = machine_profile(id);
            assert_eq!(p.id, id);
            for v in [
                p.wing_flap_amp,
                p.hover_bob_amp,
                p.charge_squat_mult,
                p.boost_stretch_mult,
                p.bank_mult,
            ] {
                assert!(v.is_finite() && v >= 0.0);
            }
        }
    }

    #[test]
    fn unknown_machine_uses_fallback() {
        assert_eq!(machine_profile("mystery_ship"), FALLBACK_PROFILE);
        assert_eq!(machine_profile(""), FALLBACK_PROFILE);
    }

    #[test]
    fn wing_flap_character() {
        let max_other = MACHINE_IDS
            .iter()
            .filter(|id| !matches!(**id, "zephyr_wing" | "sky_chariot"))
            .map(|id| machine_profile(id).wing_flap_amp)
            .fold(0.0_f32, f32::max);
        assert!(machine_profile("zephyr_wing").wing_flap_amp > max_other);
        assert!(machine_profile("sky_chariot").wing_flap_amp > max_other);
        assert_eq!(machine_profile("anvil_cruiser").wing_flap_amp, 0.0);
        assert!(machine_profile("shadow_dart").wing_flap_amp > 0.5);
        assert!(machine_profile("jet_skimmer").wing_flap_amp > 0.5);
    }

    #[test]
    fn hover_bob_character() {
        let comet = machine_profile("comet_star").hover_bob_amp;
        let zephyr = machine_profile("zephyr_wing").hover_bob_amp;
        let anvil = machine_profile("anvil_cruiser").hover_bob_amp;
        let wedge = machine_profile("turbo_wedge").hover_bob_amp;
        assert!(comet.min(zephyr) > anvil.max(wedge) * 2.0);
    }

    #[test]
    fn squat_stretch_bank_character() {
        let max_by = |f: fn(&MachineAnimProfile) -> f32, exclude: &[&str]| {
            MACHINE_IDS
                .iter()
                .filter(|id| !exclude.contains(id))
                .map(|id| f(&machine_profile(id)))
                .fold(0.0_f32, f32::max)
        };
        let sq = max_by(|p| p.charge_squat_mult, &["turbo_wedge", "anvil_cruiser"]);
        assert!(machine_profile("turbo_wedge").charge_squat_mult > sq);
        assert!(machine_profile("anvil_cruiser").charge_squat_mult > sq);

        let st = max_by(|p| p.boost_stretch_mult, &["shadow_dart", "swerve_blade"]);
        assert!(machine_profile("shadow_dart").boost_stretch_mult > st);
        assert!(machine_profile("swerve_blade").boost_stretch_mult > st);

        let bk = max_by(|p| p.bank_mult, &["swerve_blade", "jet_skimmer"]);
        assert!(machine_profile("swerve_blade").bank_mult > bk);
        assert!(machine_profile("jet_skimmer").bank_mult > bk);
    }

    #[test]
    fn spinning_parts_flag() {
        for id in MACHINE_IDS {
            let expected = matches!(id, "jet_skimmer" | "sky_chariot" | "comet_star");
            assert_eq!(machine_profile(id).has_spinning_parts, expected, "{id}");
        }
    }

    #[test]
    fn sky_chariot_bindings() {
        use MachinePartRole::*;
        assert_eq!(
            classify_machine_node("sky_chariot", "wings"),
            Some(AeroWing)
        );
        assert_eq!(
            classify_machine_node("sky_chariot", "thruster_glow"),
            Some(ThrusterGlow)
        );
        assert_eq!(
            classify_machine_node("sky_chariot", "hover_wheels"),
            Some(SpinnerOrWheel)
        );
        assert_eq!(
            classify_machine_node("sky_chariot", "wheel_hubs"),
            Some(SpinnerOrWheel)
        );
        assert_eq!(
            classify_machine_node("sky_chariot", "shield"),
            Some(RamOrShield)
        );
        assert_eq!(classify_machine_node("sky_chariot", "keel"), None);
    }

    #[test]
    fn zephyr_wing_bindings() {
        use MachinePartRole::*;
        assert_eq!(
            classify_machine_node("zephyr_wing", "wings"),
            Some(AeroWing)
        );
        assert_eq!(
            classify_machine_node("zephyr_wing", "wing_tips"),
            Some(WingTip)
        );
        assert_eq!(
            classify_machine_node("zephyr_wing", "engine_glow"),
            Some(ThrusterGlow)
        );
        assert_eq!(classify_machine_node("zephyr_wing", "fuselage"), None);
    }

    #[test]
    fn spinner_ring_ram_bindings() {
        use MachinePartRole::*;
        assert_eq!(
            classify_machine_node("jet_skimmer", "spinner"),
            Some(SpinnerOrWheel)
        );
        assert_eq!(
            classify_machine_node("comet_star", "hover_ring"),
            Some(HoverRing)
        );
        assert_eq!(
            classify_machine_node("anvil_cruiser", "ram_plate"),
            Some(RamOrShield)
        );
        assert_eq!(
            classify_machine_node("turbo_wedge", "spoiler"),
            Some(ActiveSpoiler)
        );
    }

    #[test]
    fn every_machine_has_glow_and_role_coverage() {
        for (id, nodes) in ALL_NODES {
            let roles: Vec<_> = nodes
                .iter()
                .filter_map(|n| classify_machine_node(id, n))
                .collect();
            assert!(
                roles.contains(&MachinePartRole::ThrusterGlow),
                "{id} lacks a glow"
            );
            // Spinning flag must agree with presence of spinning roles.
            let spins = roles.iter().any(|r| {
                matches!(
                    r,
                    MachinePartRole::SpinnerOrWheel | MachinePartRole::HoverRing
                )
            });
            assert_eq!(spins, machine_profile(id).has_spinning_parts, "{id}");
            // Static body nodes never animate.
            for body in ["hull", "canopy", "fuselage", "exhaust", "board", "keel"] {
                assert_eq!(classify_machine_node(id, body), None, "{id}/{body}");
            }
        }
    }

    #[test]
    fn generic_fallback_classification() {
        use MachinePartRole::*;
        assert_eq!(
            classify_machine_node("new_ship", "left_wing"),
            Some(AeroWing)
        );
        assert_eq!(
            classify_machine_node("new_ship", "exhaust_glow"),
            Some(ThrusterGlow)
        );
        assert_eq!(
            classify_machine_node("new_ship", "front_wheel"),
            Some(SpinnerOrWheel)
        );
        assert_eq!(classify_machine_node("new_ship", "chassis"), None);
    }

    #[test]
    fn deltas_are_finite_and_bounded_for_all_parts() {
        let drivers = [
            (0.0, 1.0, 0.0, 0.0, 0.0),
            (0.6, 2.0, 3.0, 0.4, 1.0),
            (-5.0, 100.0, 1.0e6, -9.0, 4.0),
            (
                f32::NAN,
                f32::INFINITY,
                f32::NEG_INFINITY,
                f32::NAN,
                f32::NAN,
            ),
        ];
        for (id, nodes) in ALL_NODES {
            let p = machine_profile(id);
            for node in nodes {
                let Some(role) = classify_machine_node(id, node) else {
                    continue;
                };
                for (f, t, s, sp, c) in drivers {
                    assert_finite_bounded(compute_part_transform_delta(role, &p, f, t, s, sp, c));
                }
            }
        }
    }

    #[test]
    fn idle_deltas_are_neutral() {
        let p = machine_profile("comet_star");
        for role in [
            MachinePartRole::AeroWing,
            MachinePartRole::WingTip,
            MachinePartRole::ThrusterGlow,
            MachinePartRole::SpinnerOrWheel,
            MachinePartRole::HoverRing,
            MachinePartRole::ActiveSpoiler,
            MachinePartRole::RamOrShield,
        ] {
            let (o, e, s) = compute_part_transform_delta(role, &p, 0.0, 1.0, 0.0, 0.0, 0.0);
            assert!(o.length() < 1e-5, "{role:?}");
            assert!(e.length() < 1e-5, "{role:?}");
            assert!((s - Vec3::ONE).length() < 1e-5, "{role:?}");
        }
    }

    #[test]
    fn anvil_wings_never_flap_and_zephyr_flaps_hard() {
        let anvil = machine_profile("anvil_cruiser");
        let (_, e, _) = compute_part_transform_delta(
            MachinePartRole::AeroWing,
            &anvil,
            0.5,
            1.0,
            0.0,
            0.0,
            0.0,
        );
        assert_eq!(e.z, 0.0);
        let zephyr = machine_profile("zephyr_wing");
        let (_, e, _) = compute_part_transform_delta(
            MachinePartRole::AeroWing,
            &zephyr,
            0.3,
            1.0,
            0.0,
            0.0,
            0.0,
        );
        assert!(e.z > 0.3);
    }

    #[test]
    fn boost_stretches_glow_more_on_sleek_machines() {
        let len = |id: &str| {
            compute_part_transform_delta(
                MachinePartRole::ThrusterGlow,
                &machine_profile(id),
                0.0,
                2.0,
                0.0,
                0.0,
                0.0,
            )
            .2
            .z
        };
        assert!(len("shadow_dart") > len("anvil_cruiser"));
        assert!(len("shadow_dart") > 1.0);
    }

    #[test]
    fn wheels_and_spinners_use_correct_axes() {
        let (_, e, _) = compute_part_transform_delta(
            MachinePartRole::SpinnerOrWheel,
            &machine_profile("sky_chariot"),
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
        );
        assert!((e.x - 1.0).abs() < 1e-5 && e.z == 0.0);
        let (_, e, _) = compute_part_transform_delta(
            MachinePartRole::SpinnerOrWheel,
            &machine_profile("jet_skimmer"),
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
        );
        assert!((e.z - 1.0).abs() < 1e-5 && e.x == 0.0);
    }

    #[test]
    fn charge_braces_ram_forward() {
        let (o, _, s) = compute_part_transform_delta(
            MachinePartRole::RamOrShield,
            &machine_profile("anvil_cruiser"),
            0.0,
            1.0,
            0.0,
            0.0,
            1.0,
        );
        assert!(o.z < 0.0);
        assert!(s.x > 1.0);
    }
}
