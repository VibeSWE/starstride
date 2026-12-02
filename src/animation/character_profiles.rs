//! Per-character animation personality profiles and exact GLB child-node
//! bindings for all seven Starstride riders.
//!
//! This module is pure data + math (no ECS systems, no OS APIs) so it can be
//! unit-tested headlessly and shared verbatim between native and WASM builds.

use bevy::prelude::*;
use std::f32::consts::{PI, TAU};

/// Animation role of a rider GLB child node.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum RiderPartRole {
    /// Core torso plus anything rigidly attached to it (eyes, belly, collar...).
    Body,
    Hands,
    Feet,
    Wings,
    /// Hats, ears, antennae, crests, goggles: bouncy things on top.
    Headgear,
    /// Expressive facial accents: monocle, mustache, brows, muzzle, gems...
    FacialFlair,
    /// Things that stream behind: capes, scarf tails, tails, puffs.
    Trailing,
    /// Continuously spinning accessories (Tock's windup key).
    SpinAccessory,
}

/// Personality tuning for a rider's procedural animation.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CharacterAnimProfile {
    pub id: &'static str,
    pub has_wings: bool,
    /// Vertical idle/cruise liveliness.
    pub bob_amp: f32,
    /// How deeply the rider leans into turns & speed.
    pub lean_mult: f32,
    pub wing_flap_mult: f32,
    pub headgear_bounce_mult: f32,
    pub trailing_flutter_mult: f32,
    pub flourish_name: &'static str,
}

/// Additive pose delta for a signature flourish at a given progress.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SignatureFlourishDelta {
    pub body_offset: Vec3,
    /// Euler XYZ radians.
    pub body_euler: Vec3,
    pub headgear_offset: Vec3,
    /// Euler XYZ radians.
    pub headgear_euler: Vec3,
    pub hands_offset: Vec3,
    pub wing_burst_rad: f32,
    /// Multiplicative scale for facial flair (1.0 = neutral).
    pub flair_scale: f32,
}

impl SignatureFlourishDelta {
    /// The rest pose: no offsets, no rotation, unit flair scale.
    pub const NEUTRAL: Self = Self {
        body_offset: Vec3::ZERO,
        body_euler: Vec3::ZERO,
        headgear_offset: Vec3::ZERO,
        headgear_euler: Vec3::ZERO,
        hands_offset: Vec3::ZERO,
        wing_burst_rad: 0.0,
        flair_scale: 1.0,
    };

    /// True when every component is finite.
    pub fn is_finite(&self) -> bool {
        self.body_offset.is_finite()
            && self.body_euler.is_finite()
            && self.headgear_offset.is_finite()
            && self.headgear_euler.is_finite()
            && self.hands_offset.is_finite()
            && self.wing_burst_rad.is_finite()
            && self.flair_scale.is_finite()
    }
}

impl Default for SignatureFlourishDelta {
    fn default() -> Self {
        Self::NEUTRAL
    }
}

/// Canonical ids of every Starstride rider.
pub const RIDER_IDS: [&str; 7] = [
    "mr_flying_jelly_bean",
    "blitz",
    "bolder",
    "nimba",
    "pip",
    "tock",
    "vesper",
];

const PROFILES: [CharacterAnimProfile; 7] = [
    CharacterAnimProfile {
        id: "mr_flying_jelly_bean",
        has_wings: true,
        bob_amp: 0.09,
        lean_mult: 1.05,
        wing_flap_mult: 1.6,
        headgear_bounce_mult: 1.5,
        trailing_flutter_mult: 0.8,
        flourish_name: "Monocle Tip & Rainbow Flutter",
    },
    CharacterAnimProfile {
        id: "blitz",
        has_wings: false,
        bob_amp: 0.07,
        lean_mult: 1.35,
        wing_flap_mult: 0.0,
        headgear_bounce_mult: 1.3,
        trailing_flutter_mult: 1.4,
        flourish_name: "Turbo Ear Perk",
    },
    CharacterAnimProfile {
        id: "bolder",
        has_wings: false,
        bob_amp: 0.035,
        lean_mult: 0.7,
        wing_flap_mult: 0.0,
        headgear_bounce_mult: 0.6,
        trailing_flutter_mult: 0.5,
        flourish_name: "Titan Fist Pump",
    },
    CharacterAnimProfile {
        id: "nimba",
        has_wings: false,
        bob_amp: 0.11,
        lean_mult: 0.95,
        wing_flap_mult: 0.0,
        headgear_bounce_mult: 0.9,
        trailing_flutter_mult: 1.45,
        flourish_name: "Cloud Puff Swell",
    },
    CharacterAnimProfile {
        id: "pip",
        has_wings: false,
        bob_amp: 0.1,
        lean_mult: 1.15,
        wing_flap_mult: 0.0,
        headgear_bounce_mult: 1.55,
        trailing_flutter_mult: 0.9,
        flourish_name: "Star Antenna Hop",
    },
    CharacterAnimProfile {
        id: "tock",
        has_wings: false,
        bob_amp: 0.05,
        lean_mult: 0.85,
        wing_flap_mult: 0.0,
        headgear_bounce_mult: 1.1,
        trailing_flutter_mult: 0.6,
        flourish_name: "Overclock Windup Spin",
    },
    CharacterAnimProfile {
        id: "vesper",
        has_wings: false,
        bob_amp: 0.06,
        lean_mult: 1.25,
        wing_flap_mult: 0.0,
        headgear_bounce_mult: 1.0,
        trailing_flutter_mult: 1.7,
        flourish_name: "Phantom Cape Snap",
    },
];

/// Balanced fallback for unknown / modded riders.
pub const FALLBACK_PROFILE: CharacterAnimProfile = CharacterAnimProfile {
    id: "default",
    has_wings: false,
    bob_amp: 0.06,
    lean_mult: 1.0,
    wing_flap_mult: 1.0,
    headgear_bounce_mult: 1.0,
    trailing_flutter_mult: 1.0,
    flourish_name: "Starstride Salute",
};

/// Profile for a rider id (exact match), or [`FALLBACK_PROFILE`].
pub fn character_profile(character_id: &str) -> CharacterAnimProfile {
    PROFILES
        .iter()
        .find(|p| p.id == character_id)
        .copied()
        .unwrap_or(FALLBACK_PROFILE)
}

use RiderPartRole::{Body, FacialFlair, Feet, Hands, Headgear, SpinAccessory, Trailing, Wings};

const JELLY_BEAN_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("eyes", Body),
    ("eye_highlights", Body),
    ("eyebrows", FacialFlair),
    ("monocle", FacialFlair),
    ("mustache", FacialFlair),
    ("top_hat", Headgear),
    ("wings", Wings),
    ("hands", Hands),
    ("feet", Feet),
];

const BLITZ_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("belly", Body),
    ("muzzle", FacialFlair),
    ("nose", FacialFlair),
    ("eyes", Body),
    ("eye_highlights", Body),
    ("feet", Feet),
    ("hands", Hands),
    ("ears", Headgear),
    ("ear_tips", Headgear),
    ("tail", Trailing),
    ("tail_tip", Trailing),
];

const BOLDER_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("brow", FacialFlair),
    ("eyes", Body),
    ("chest_gem", FacialFlair),
    ("crest", Headgear),
    ("fists", Hands),
    ("feet", Feet),
];

const NIMBA_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("cloud_puffs", FacialFlair),
    ("tail_puff", Trailing),
    ("eyes", Body),
    ("eye_highlights", Body),
    ("feet", Feet),
    ("hands", Hands),
    ("scarf", Body),
    ("scarf_tails", Trailing),
];

const PIP_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("eyes", Body),
    ("eye_highlights", Body),
    ("mouth", FacialFlair),
    ("feet", Feet),
    ("hands", Hands),
    ("goggle_strap", Headgear),
    ("goggle_rims", Headgear),
    ("goggle_lenses", Headgear),
    ("antenna", Headgear),
    ("antenna_star", Headgear),
];

const TOCK_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("head", Body),
    ("face_screen", FacialFlair),
    ("eyes", Body),
    ("belt", Body),
    ("chest_dial", FacialFlair),
    ("antenna", Headgear),
    ("antenna_bulb", Headgear),
    ("windup_key", SpinAccessory),
    ("shoulders", Body),
    ("hands", Hands),
    ("feet", Feet),
];

const VESPER_NODES: &[(&str, RiderPartRole)] = &[
    ("body", Body),
    ("visor", FacialFlair),
    ("eyes", Body),
    ("ears", Headgear),
    ("feet", Feet),
    ("hands", Hands),
    ("collar", Body),
    ("cape", Trailing),
];

/// Exact GLB child-node bindings for a known rider (empty for unknown ids).
pub fn rider_node_bindings(character_id: &str) -> &'static [(&'static str, RiderPartRole)] {
    match character_id {
        "mr_flying_jelly_bean" => JELLY_BEAN_NODES,
        "blitz" => BLITZ_NODES,
        "bolder" => BOLDER_NODES,
        "nimba" => NIMBA_NODES,
        "pip" => PIP_NODES,
        "tock" => TOCK_NODES,
        "vesper" => VESPER_NODES,
        _ => &[],
    }
}

/// Name-based heuristic used for unknown riders.
fn classify_generic(node_name: &str) -> Option<RiderPartRole> {
    let n = node_name.to_ascii_lowercase();
    let has = |s: &str| n.contains(s);
    if has("windup") || has("key") || has("propeller") {
        Some(SpinAccessory)
    } else if has("wing") {
        Some(Wings)
    } else if has("cape") || has("tail") || has("scarf_tails") {
        Some(Trailing)
    } else if has("hand") || has("fist") || has("arm") {
        Some(Hands)
    } else if has("feet") || has("foot") || has("leg") {
        Some(Feet)
    } else if has("hat")
        || has("ear")
        || has("antenna")
        || has("crest")
        || has("goggle")
        || has("helmet")
    {
        Some(Headgear)
    } else if has("monocle")
        || has("mustache")
        || has("brow")
        || has("muzzle")
        || has("nose")
        || has("mouth")
        || has("visor")
        || has("gem")
    {
        Some(FacialFlair)
    } else if has("body") || has("eye") || has("head") || has("belly") || has("torso") {
        Some(Body)
    } else {
        None
    }
}

/// Classify a GLB child node of a rider. Known riders use their exact
/// verified node table; unknown riders fall back to a name heuristic.
pub fn classify_rider_node(character_id: &str, node_name: &str) -> Option<RiderPartRole> {
    let table = rider_node_bindings(character_id);
    if table.is_empty() {
        return classify_generic(node_name);
    }
    table
        .iter()
        .find(|(name, _)| *name == node_name)
        .map(|(_, role)| *role)
}

/// Smooth 0 → 1 → 0 envelope over `0..=1` with zero slope at both ends.
#[inline]
fn envelope(p: f32) -> f32 {
    let s = (PI * p).sin();
    s * s
}

/// Sample a rider's signature flourish at `progress` in `0.0..=1.0`.
/// Returns exactly [`SignatureFlourishDelta::NEUTRAL`] at (and beyond) both
/// ends, and for non-finite progress.
pub fn sample_signature_flourish(character_id: &str, progress: f32) -> SignatureFlourishDelta {
    if !progress.is_finite() || progress <= 0.0 || progress >= 1.0 {
        return SignatureFlourishDelta::NEUTRAL;
    }
    let p = progress;
    let env = envelope(p);
    let mut d = SignatureFlourishDelta::NEUTRAL;

    match character_id {
        "mr_flying_jelly_bean" => {
            // Doff the top hat forward, monocle gleam, rainbow wing flutter.
            d.body_offset = Vec3::new(0.0, 0.12 * env, 0.0);
            d.body_euler = Vec3::new(-0.15 * env, 0.0, 0.08 * (TAU * p).sin() * env);
            d.headgear_offset = Vec3::new(0.0, 0.18 * env, 0.06 * env);
            d.headgear_euler = Vec3::new(-0.6 * env, 0.0, 0.0);
            d.hands_offset = Vec3::new(0.0, 0.2 * env, 0.05 * env);
            d.wing_burst_rad = 0.9 * env * (0.6 + 0.4 * (6.0 * TAU * p).sin());
            d.flair_scale = 1.0 + 0.25 * env;
        }
        "blitz" => {
            // Quick crouch then ears snap up, tail wag.
            let crouch = (TAU * p).sin().min(0.0);
            d.body_offset = Vec3::new(0.0, 0.08 * crouch + 0.06 * env, 0.0);
            d.body_euler = Vec3::new(0.0, 0.0, 0.1 * (4.0 * TAU * p).sin() * env);
            d.headgear_offset = Vec3::new(0.0, 0.1 * env, 0.0);
            d.headgear_euler = Vec3::new(0.5 * env, 0.0, 0.0);
            d.hands_offset = Vec3::new(0.0, 0.05 * env, -0.04 * env);
            d.flair_scale = 1.0 + 0.1 * env;
        }
        "bolder" => {
            // Heavy wind-up and a big skyward fist pump.
            let pump = (PI * p).sin().powi(3);
            d.body_offset = Vec3::new(0.0, -0.05 * env + 0.04 * pump, 0.0);
            d.body_euler = Vec3::new(0.12 * env, 0.0, -0.1 * pump);
            d.headgear_offset = Vec3::new(0.0, 0.03 * pump, 0.0);
            d.headgear_euler = Vec3::new(0.0, 0.0, -0.08 * pump);
            d.hands_offset = Vec3::new(0.05 * pump, 0.35 * pump, 0.0);
            d.flair_scale = 1.0 + 0.35 * pump;
        }
        "nimba" => {
            // Float up and swell the cloud puffs.
            d.body_offset = Vec3::new(0.0, 0.22 * env, 0.0);
            d.body_euler = Vec3::new(0.0, TAU * 0.25 * env, 0.0);
            d.headgear_offset = Vec3::new(0.0, 0.04 * env, 0.0);
            d.headgear_euler = Vec3::new(0.0, 0.0, 0.12 * (2.0 * TAU * p).sin() * env);
            d.hands_offset = Vec3::new(0.0, 0.12 * env, 0.0);
            d.flair_scale = 1.0 + 0.45 * env;
        }
        "pip" => {
            // Two springy hops with an antenna-star bounce.
            let hop = (2.0 * TAU * p).sin().abs() * (PI * p).sin();
            d.body_offset = Vec3::new(0.0, 0.25 * hop, 0.0);
            d.body_euler = Vec3::new(-0.1 * hop, 0.0, 0.0);
            d.headgear_offset = Vec3::new(0.0, 0.12 * hop + 0.04 * env, 0.0);
            d.headgear_euler = Vec3::new(0.0, 0.0, 0.35 * (3.0 * TAU * p).sin() * env);
            d.hands_offset = Vec3::new(0.0, 0.18 * env, 0.0);
            d.flair_scale = 1.0 + 0.2 * hop;
        }
        "tock" => {
            // Full-body overclock spin; antenna bulb bobs, dial pulses.
            let spin = TAU * (p * p * (3.0 - 2.0 * p)); // smoothstep 0 → 2π
            d.body_offset = Vec3::new(0.0, 0.07 * env, 0.0);
            d.body_euler = Vec3::new(0.0, spin.sin().atan2(spin.cos()), 0.0);
            d.headgear_offset = Vec3::new(0.0, 0.06 * (4.0 * TAU * p).sin().abs() * env, 0.0);
            d.headgear_euler = Vec3::new(0.0, 0.0, 0.2 * (4.0 * TAU * p).sin() * env);
            d.hands_offset = Vec3::new(0.08 * env, 0.06 * env, 0.0);
            d.flair_scale = 1.0 + 0.3 * env * (0.5 + 0.5 * (8.0 * TAU * p).cos());
        }
        "vesper" => {
            // Lean back, then snap forward with a cape crack.
            let snap = (TAU * p).sin();
            d.body_offset = Vec3::new(0.0, 0.05 * env, -0.06 * snap * env);
            d.body_euler = Vec3::new(0.25 * snap * env, 0.15 * env, 0.0);
            d.headgear_offset = Vec3::new(0.0, 0.03 * env, 0.0);
            d.headgear_euler = Vec3::new(-0.2 * env, 0.0, 0.0);
            d.hands_offset = Vec3::new(-0.1 * env, 0.08 * env, 0.0);
            d.flair_scale = 1.0 + 0.15 * env;
        }
        _ => {
            // Starstride Salute: gentle bob and a hand raise.
            d.body_offset = Vec3::new(0.0, 0.08 * env, 0.0);
            d.headgear_euler = Vec3::new(-0.15 * env, 0.0, 0.0);
            d.hands_offset = Vec3::new(0.0, 0.15 * env, 0.0);
            d.flair_scale = 1.0 + 0.1 * env;
        }
    }
    d
}

#[cfg(test)]
mod tests {
    use super::*;

    const EXPECTED_NODES: [(&str, &[&str]); 7] = [
        (
            "mr_flying_jelly_bean",
            &[
                "body",
                "eyes",
                "eye_highlights",
                "eyebrows",
                "monocle",
                "mustache",
                "top_hat",
                "wings",
                "hands",
                "feet",
            ],
        ),
        (
            "blitz",
            &[
                "body",
                "belly",
                "muzzle",
                "nose",
                "eyes",
                "eye_highlights",
                "feet",
                "hands",
                "ears",
                "ear_tips",
                "tail",
                "tail_tip",
            ],
        ),
        (
            "bolder",
            &[
                "body",
                "brow",
                "eyes",
                "chest_gem",
                "crest",
                "fists",
                "feet",
            ],
        ),
        (
            "nimba",
            &[
                "body",
                "cloud_puffs",
                "tail_puff",
                "eyes",
                "eye_highlights",
                "feet",
                "hands",
                "scarf",
                "scarf_tails",
            ],
        ),
        (
            "pip",
            &[
                "body",
                "eyes",
                "eye_highlights",
                "mouth",
                "feet",
                "hands",
                "goggle_strap",
                "goggle_rims",
                "goggle_lenses",
                "antenna",
                "antenna_star",
            ],
        ),
        (
            "tock",
            &[
                "body",
                "head",
                "face_screen",
                "eyes",
                "belt",
                "chest_dial",
                "antenna",
                "antenna_bulb",
                "windup_key",
                "shoulders",
                "hands",
                "feet",
            ],
        ),
        (
            "vesper",
            &[
                "body", "visor", "eyes", "ears", "feet", "hands", "collar", "cape",
            ],
        ),
    ];

    fn approx(a: f32, b: f32) -> bool {
        (a - b).abs() < 1e-5
    }

    #[test]
    fn all_seven_profiles_resolve_exactly() {
        for id in RIDER_IDS {
            let p = character_profile(id);
            assert_eq!(p.id, id);
            assert!(p.bob_amp > 0.0 && p.lean_mult > 0.0);
            assert!(p.headgear_bounce_mult > 0.0 && p.trailing_flutter_mult > 0.0);
        }
    }

    #[test]
    fn flourish_names_match_spec() {
        let expected = [
            ("mr_flying_jelly_bean", "Monocle Tip & Rainbow Flutter"),
            ("blitz", "Turbo Ear Perk"),
            ("bolder", "Titan Fist Pump"),
            ("nimba", "Cloud Puff Swell"),
            ("pip", "Star Antenna Hop"),
            ("tock", "Overclock Windup Spin"),
            ("vesper", "Phantom Cape Snap"),
        ];
        for (id, name) in expected {
            assert_eq!(character_profile(id).flourish_name, name);
        }
    }

    #[test]
    fn unknown_character_gets_balanced_fallback() {
        let p = character_profile("mystery_rider");
        assert_eq!(p, FALLBACK_PROFILE);
        assert!(approx(p.lean_mult, 1.0));
        assert!(approx(p.headgear_bounce_mult, 1.0));
        assert_eq!(character_profile(""), FALLBACK_PROFILE);
    }

    #[test]
    fn only_jelly_bean_has_wings_and_extra_flap() {
        for id in RIDER_IDS {
            let p = character_profile(id);
            assert_eq!(p.has_wings, id == "mr_flying_jelly_bean", "{id}");
        }
        let jb = character_profile("mr_flying_jelly_bean");
        assert!(jb.wing_flap_mult > 1.0);
        assert!(jb.headgear_bounce_mult > 1.0);
    }

    #[test]
    fn trailing_heroes_are_extra_dramatic() {
        let base = FALLBACK_PROFILE.trailing_flutter_mult;
        for id in ["vesper", "nimba", "blitz"] {
            assert!(character_profile(id).trailing_flutter_mult > base, "{id}");
        }
        let vesper = character_profile("vesper").trailing_flutter_mult;
        for id in RIDER_IDS {
            assert!(character_profile(id).trailing_flutter_mult <= vesper);
        }
    }

    #[test]
    fn every_named_glb_node_is_classified() {
        for (id, nodes) in EXPECTED_NODES {
            assert_eq!(rider_node_bindings(id).len(), nodes.len(), "{id}");
            for node in nodes {
                assert!(
                    classify_rider_node(id, node).is_some(),
                    "{id}/{node} unclassified"
                );
            }
        }
    }

    #[test]
    fn jelly_bean_signature_bindings() {
        let id = "mr_flying_jelly_bean";
        assert_eq!(classify_rider_node(id, "top_hat"), Some(Headgear));
        assert_eq!(classify_rider_node(id, "monocle"), Some(FacialFlair));
        assert_eq!(classify_rider_node(id, "mustache"), Some(FacialFlair));
        assert_eq!(classify_rider_node(id, "wings"), Some(Wings));
        assert_eq!(classify_rider_node(id, "hands"), Some(Hands));
        assert_eq!(classify_rider_node(id, "feet"), Some(Feet));
        assert_eq!(classify_rider_node(id, "body"), Some(Body));
    }

    #[test]
    fn key_roles_for_other_riders() {
        assert_eq!(classify_rider_node("bolder", "fists"), Some(Hands));
        assert_eq!(classify_rider_node("vesper", "cape"), Some(Trailing));
        assert_eq!(classify_rider_node("nimba", "scarf_tails"), Some(Trailing));
        assert_eq!(classify_rider_node("blitz", "tail"), Some(Trailing));
        assert_eq!(classify_rider_node("blitz", "ears"), Some(Headgear));
        assert_eq!(classify_rider_node("pip", "antenna_star"), Some(Headgear));
        assert_eq!(
            classify_rider_node("tock", "windup_key"),
            Some(SpinAccessory)
        );
        assert_eq!(classify_rider_node("bolder", "crest"), Some(Headgear));
    }

    #[test]
    fn spin_and_wings_are_unique_to_their_riders() {
        for (id, nodes) in EXPECTED_NODES {
            for node in nodes {
                let role = classify_rider_node(id, node);
                if role == Some(Wings) {
                    assert_eq!(id, "mr_flying_jelly_bean");
                }
                if role == Some(SpinAccessory) {
                    assert_eq!((id, *node), ("tock", "windup_key"));
                }
            }
        }
    }

    #[test]
    fn unknown_nodes_and_generic_fallback() {
        assert_eq!(classify_rider_node("pip", "not_a_node"), None);
        assert_eq!(classify_rider_node("pip", "top_hat"), None);
        assert_eq!(classify_rider_node("modded", "top_hat"), Some(Headgear));
        assert_eq!(classify_rider_node("modded", "left_wing"), Some(Wings));
        assert_eq!(classify_rider_node("modded", "cape"), Some(Trailing));
        assert_eq!(classify_rider_node("modded", "Fists"), Some(Hands));
        assert_eq!(classify_rider_node("modded", "zzz"), None);
    }

    #[test]
    fn flourishes_settle_to_neutral_at_ends() {
        for id in RIDER_IDS.iter().copied().chain(["unknown"]) {
            for p in [0.0, 1.0, -0.5, 1.5, f32::NAN, f32::INFINITY] {
                assert_eq!(
                    sample_signature_flourish(id, p),
                    SignatureFlourishDelta::NEUTRAL,
                    "{id} @ {p}"
                );
            }
            // Near the ends the motion is already nearly at rest.
            for p in [1e-4, 1.0 - 1e-4] {
                let d = sample_signature_flourish(id, p);
                assert!(d.body_offset.length() < 1e-3, "{id} @ {p}");
                assert!(d.hands_offset.length() < 1e-3, "{id} @ {p}");
                assert!((d.flair_scale - 1.0).abs() < 1e-3, "{id} @ {p}");
            }
        }
    }

    #[test]
    fn flourishes_are_finite_and_active_midway() {
        for id in RIDER_IDS {
            for i in 0..=200 {
                let d = sample_signature_flourish(id, i as f32 / 200.0);
                assert!(d.is_finite(), "{id} @ {i}");
                assert!(d.flair_scale > 0.0);
            }
            let mid = sample_signature_flourish(id, 0.37);
            assert_ne!(mid, SignatureFlourishDelta::NEUTRAL, "{id}");
        }
    }

    #[test]
    fn all_seven_flourishes_are_distinct() {
        let samples: Vec<Vec<SignatureFlourishDelta>> = RIDER_IDS
            .iter()
            .map(|id| {
                (1..10)
                    .map(|i| sample_signature_flourish(id, i as f32 / 10.0))
                    .collect()
            })
            .collect();
        for a in 0..samples.len() {
            for b in (a + 1)..samples.len() {
                assert_ne!(
                    samples[a], samples[b],
                    "{} vs {}",
                    RIDER_IDS[a], RIDER_IDS[b]
                );
            }
        }
    }

    #[test]
    fn signature_motions_have_character() {
        let jb = sample_signature_flourish("mr_flying_jelly_bean", 0.5);
        assert!(jb.wing_burst_rad > 0.0 && jb.headgear_euler.x < 0.0);
        let bolder = sample_signature_flourish("bolder", 0.5);
        assert!(bolder.hands_offset.y > 0.3);
        let nimba = sample_signature_flourish("nimba", 0.5);
        assert!(nimba.flair_scale > 1.4);
        // Only the winged rider bursts its wings.
        for id in RIDER_IDS.iter().filter(|id| **id != "mr_flying_jelly_bean") {
            assert!(approx(
                sample_signature_flourish(id, 0.5).wing_burst_rad,
                0.0
            ));
        }
    }
}
