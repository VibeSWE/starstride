//! Active copy abilities (from `assets/data/items.json` → `abilities`) and character
//! signature abilities (from `assets/data/characters.json` → `signature_ability`).
//!
//! Everything here is pure, deterministic math on [`HoverKinematics`] plus a small
//! [`AbilityRuntime`] component, so it runs identically on native and WASM and is
//! covered headlessly by `cargo test`. Rendering/spawning systems consume the
//! [`AbilityActivationOutcome`] descriptors to create projectiles, mines and VFX.

use bevy::prelude::*;

use crate::config::AbilitySpec;
use crate::physics::HoverKinematics;

/// Extra speed headroom NitroCell may push past the current forward speed, as a fraction of power.
pub const NITRO_SPEED_PER_POWER: f32 = 1.0;
/// Forward dash speed SolarFlare adds per point of `power`.
pub const SOLAR_DASH_PER_POWER: f32 = 0.5;
/// Pickup pull radius granted by GravMagnet per point of `power` (world units).
pub const MAGNET_RADIUS_PER_POWER: f32 = 2.0;
/// Peak pickup pull speed (units/sec) at the rider's position.
pub const MAGNET_PULL_SPEED: f32 = 30.0;
/// Pickups closer than this snap onto the rider.
pub const MAGNET_SNAP_DISTANCE: f32 = 0.35;
/// PlasmaArc projectile speed on top of the rider's own forward speed.
pub const PLASMA_ARC_SPEED: f32 = 80.0;
/// Distance behind the rider at which StarMine drops its mine.
pub const STAR_MINE_DROP_DISTANCE: f32 = 2.5;
/// FrostNova ring radius per point of `power`.
pub const FROST_RADIUS_PER_POWER: f32 = 1.5;
/// WhirlBlade slash radius per point of `power`.
pub const WHIRL_RADIUS_PER_POWER: f32 = 0.5;

/// Default cooldown applied to signature abilities (seconds).
pub const SIGNATURE_COOLDOWN_SECS: f32 = 6.0;
/// Upward velocity granted by Mr. Flying Jelly Bean's `sugar_flutter` wing pulse.
pub const SUGAR_FLUTTER_LIFT: f32 = 7.5;
/// Cooldown of `sugar_flutter` — short and snappy so it can be chained across a long jump.
pub const SUGAR_FLUTTER_COOLDOWN_SECS: f32 = 1.5;
/// Upward velocity granted by Nimba's `updraft`.
pub const UPDRAFT_LIFT: f32 = 11.0;
/// Downward slam velocity of Bolder's `ground_pound`.
pub const GROUND_POUND_SLAM: f32 = -24.0;

/// Equipped (copy) ability, parsed from [`AbilitySpec::id`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AbilityKind {
    /// Fast forward lightning-bolt projectile.
    PlasmaArc,
    /// Expanding icy AoE slow/freeze ring around the rider.
    FrostNova,
    /// Blazing forward dash + fire aura.
    SolarFlare,
    /// Extended spinning blade slash radius.
    WhirlBlade,
    /// Pulls nearby stat patches & loot toward the rider.
    GravMagnet,
    /// Protective energy shield.
    AegisOrb,
    /// Instant huge speed overboost.
    NitroCell,
    /// Drops a glowing rear hazard mine behind the rider.
    StarMine,
    /// Any id not known to this runtime (data-driven extension point).
    Custom(String),
}

impl AbilityKind {
    pub fn from_id(id: &str) -> Self {
        match id {
            "plasma_arc" => Self::PlasmaArc,
            "frost_nova" => Self::FrostNova,
            "solar_flare" => Self::SolarFlare,
            "whirl_blade" => Self::WhirlBlade,
            "grav_magnet" => Self::GravMagnet,
            "aegis_orb" => Self::AegisOrb,
            "nitro_cell" => Self::NitroCell,
            "star_mine" => Self::StarMine,
            other => Self::Custom(other.to_string()),
        }
    }

    pub fn id(&self) -> &str {
        match self {
            Self::PlasmaArc => "plasma_arc",
            Self::FrostNova => "frost_nova",
            Self::SolarFlare => "solar_flare",
            Self::WhirlBlade => "whirl_blade",
            Self::GravMagnet => "grav_magnet",
            Self::AegisOrb => "aegis_orb",
            Self::NitroCell => "nitro_cell",
            Self::StarMine => "star_mine",
            Self::Custom(id) => id,
        }
    }
}

impl From<&AbilitySpec> for AbilityKind {
    fn from(spec: &AbilitySpec) -> Self {
        Self::from_id(&spec.id)
    }
}

/// Character signature ability, parsed from [`crate::config::CharacterSpec::signature_ability`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SignatureAbilityKind {
    /// Pip: tops up the boost charge with a starry spark.
    StarSpark,
    /// Nimba: rising column of air that launches the rider upward.
    Updraft,
    /// Blitz: sustained forward thrust.
    Afterburner,
    /// Bolder: airborne slam straight down that lands with a shockwave.
    GroundPound,
    /// Vesper: short-range intangible forward blink.
    PhaseDash,
    /// Tock: temporarily speeds up charging.
    Overclock,
    /// Mr. Flying Jelly Bean: snappy mid-air wing-flutter lift pulse + sparkle.
    SugarFlutter,
    /// Unknown id (data-driven extension point).
    Custom(String),
}

impl SignatureAbilityKind {
    pub fn from_id(id: &str) -> Self {
        match id {
            "star_spark" => Self::StarSpark,
            "updraft" => Self::Updraft,
            "afterburner" => Self::Afterburner,
            "ground_pound" => Self::GroundPound,
            "phase_dash" => Self::PhaseDash,
            "overclock" => Self::Overclock,
            "sugar_flutter" => Self::SugarFlutter,
            other => Self::Custom(other.to_string()),
        }
    }

    pub fn id(&self) -> &str {
        match self {
            Self::StarSpark => "star_spark",
            Self::Updraft => "updraft",
            Self::Afterburner => "afterburner",
            Self::GroundPound => "ground_pound",
            Self::PhaseDash => "phase_dash",
            Self::Overclock => "overclock",
            Self::SugarFlutter => "sugar_flutter",
            Self::Custom(id) => id,
        }
    }

    /// Cooldown after a successful activation.
    pub fn cooldown_secs(&self) -> f32 {
        match self {
            Self::SugarFlutter => SUGAR_FLUTTER_COOLDOWN_SECS,
            Self::PhaseDash => 4.0,
            Self::GroundPound => 3.0,
            _ => SIGNATURE_COOLDOWN_SECS,
        }
    }
}

/// What a timed buff does while it is active.
#[derive(Debug, Clone, PartialEq)]
pub enum BuffEffect {
    /// Adds to the rider's speed cap / cruise (`AbilityRuntime::speed_bonus`).
    SpeedBonus(f32),
    /// Pickup magnet with the given radius.
    Magnet { radius: f32 },
    /// Damage-absorbing shield with remaining absorb capacity.
    Shield { absorb: f32 },
    /// Fire aura dealing `damage` per second to touching rivals.
    FireAura { damage: f32 },
    /// Spinning blades with the given hit radius.
    BladeSpin { radius: f32 },
    /// Expanding frost ring; `radius` is the final radius, `slow` the speed multiplier applied.
    FrostRing { radius: f32, slow: f32 },
    /// Charge rate multiplier (Overclock).
    ChargeRate(f32),
    /// Intangible / passes through hazards (PhaseDash).
    Intangible,
    /// Purely cosmetic sparkle trail (sugar flutter, star spark).
    Sparkle,
}

/// A timed effect owned by the rider.
#[derive(Debug, Clone, PartialEq)]
pub struct ActiveBuff {
    /// Id of the ability (equipped or signature) that produced this buff.
    pub source_id: String,
    pub effect: BuffEffect,
    pub remaining: f32,
    pub duration: f32,
}

impl ActiveBuff {
    /// Normalized remaining lifetime `1.0 → 0.0`.
    pub fn fraction_remaining(&self) -> f32 {
        if self.duration <= 0.0 {
            0.0
        } else {
            (self.remaining / self.duration).clamp(0.0, 1.0)
        }
    }
}

/// Per-rider ability state.
#[derive(Component, Debug, Clone, Default)]
pub struct AbilityRuntime {
    pub active_buffs: Vec<ActiveBuff>,
    /// Cooldown of the equipped (copy) ability.
    pub cooldown_remaining: f32,
    /// Cooldown of the character signature ability.
    pub signature_cooldown: f32,
    /// Current pickup magnet radius (0 = no magnet).
    pub magnet_pull_radius: f32,
    pub shield_active: bool,
    /// Additive speed cap bonus from active buffs.
    pub speed_bonus: f32,
}

impl AbilityRuntime {
    pub fn equipped_ready(&self) -> bool {
        self.cooldown_remaining <= 0.0
    }

    pub fn signature_ready(&self) -> bool {
        self.signature_cooldown <= 0.0
    }

    pub fn has_buff_from(&self, source_id: &str) -> bool {
        self.active_buffs.iter().any(|b| b.source_id == source_id)
    }

    /// Product of all active charge-rate multipliers (1.0 when none).
    pub fn charge_rate_multiplier(&self) -> f32 {
        self.active_buffs
            .iter()
            .filter_map(|b| match b.effect {
                BuffEffect::ChargeRate(m) => Some(m),
                _ => None,
            })
            .product()
    }

    pub fn is_intangible(&self) -> bool {
        self.active_buffs
            .iter()
            .any(|b| b.effect == BuffEffect::Intangible)
    }

    /// Absorbs `damage` with the shield; returns the damage that passes through.
    pub fn absorb_damage(&mut self, damage: f32) -> f32 {
        let mut left = damage.max(0.0);
        for buff in &mut self.active_buffs {
            if let BuffEffect::Shield { absorb } = &mut buff.effect {
                let used = absorb.min(left);
                *absorb -= used;
                left -= used;
                if *absorb <= 0.0 {
                    buff.remaining = 0.0;
                }
            }
        }
        self.active_buffs.retain(|b| b.remaining > 0.0);
        self.recompute_derived();
        left
    }

    /// Adds a buff, replacing any existing buff from the same source (refresh, no stacking).
    fn push_buff(&mut self, source_id: &str, effect: BuffEffect, duration: f32) {
        self.active_buffs.retain(|b| b.source_id != source_id);
        let duration = duration.max(0.0);
        if duration > 0.0 {
            self.active_buffs.push(ActiveBuff {
                source_id: source_id.to_string(),
                effect,
                remaining: duration,
                duration,
            });
        }
        self.recompute_derived();
    }

    /// Rebuilds the summary fields (`magnet_pull_radius`, `shield_active`, `speed_bonus`).
    fn recompute_derived(&mut self) {
        self.magnet_pull_radius = 0.0;
        self.shield_active = false;
        self.speed_bonus = 0.0;
        for buff in &self.active_buffs {
            match buff.effect {
                BuffEffect::Magnet { radius } => {
                    self.magnet_pull_radius = self.magnet_pull_radius.max(radius);
                }
                BuffEffect::Shield { absorb } if absorb > 0.0 => self.shield_active = true,
                BuffEffect::SpeedBonus(bonus) => self.speed_bonus += bonus,
                _ => {}
            }
        }
    }
}

/// Kind of world hazard/projectile an ability asks the game layer to spawn.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HazardKind {
    PlasmaBolt,
    StarMine,
    FrostRing,
    FireTrail,
}

/// Spawn descriptor for a projectile, mine or AoE emitted by an ability.
#[derive(Debug, Clone, PartialEq)]
pub struct SpawnedHazard {
    pub kind: HazardKind,
    pub position: Vec3,
    pub velocity: Vec3,
    /// Hit / effect radius in world units.
    pub radius: f32,
    pub damage: f32,
    pub lifetime_secs: f32,
    pub color: [f32; 3],
}

/// Result of trying to fire the equipped ability.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct AbilityActivationOutcome {
    pub activated: bool,
    /// Parsed id of the ability that fired (or was attempted).
    pub ability_id: String,
    pub hazards: Vec<SpawnedHazard>,
    /// Forward speed gained this frame.
    pub speed_delta: f32,
}

/// Fires the equipped copy ability if off cooldown, applying its gameplay effect.
pub fn activate_equipped_ability(
    runtime: &mut AbilityRuntime,
    spec: &AbilitySpec,
    kin: &mut HoverKinematics,
) -> AbilityActivationOutcome {
    let mut outcome = AbilityActivationOutcome {
        ability_id: spec.id.clone(),
        ..default()
    };
    if !runtime.equipped_ready() {
        return outcome;
    }

    let kind = AbilityKind::from(spec);
    let power = spec.power.max(0.0);
    let duration = spec.duration_secs.max(0.0);
    let forward = kin.forward_xz();
    let speed_before = kin.forward_speed;

    match kind {
        AbilityKind::PlasmaArc => {
            outcome.hazards.push(SpawnedHazard {
                kind: HazardKind::PlasmaBolt,
                position: kin.position + forward * 2.0 + Vec3::Y * 0.5,
                velocity: forward * (kin.forward_speed.max(0.0) + PLASMA_ARC_SPEED),
                radius: 0.6,
                damage: power,
                lifetime_secs: duration.max(0.4),
                color: spec.color,
            });
        }
        AbilityKind::FrostNova => {
            let radius = power * FROST_RADIUS_PER_POWER;
            let slow = 0.5;
            runtime.push_buff(&spec.id, BuffEffect::FrostRing { radius, slow }, duration);
            outcome.hazards.push(SpawnedHazard {
                kind: HazardKind::FrostRing,
                position: kin.position,
                velocity: Vec3::ZERO,
                radius,
                damage: power * 0.25,
                lifetime_secs: duration,
                color: spec.color,
            });
        }
        AbilityKind::SolarFlare => {
            kin.forward_speed += power * SOLAR_DASH_PER_POWER;
            kin.boost_flash = 1.0;
            runtime.push_buff(&spec.id, BuffEffect::FireAura { damage: power }, duration);
            outcome.hazards.push(SpawnedHazard {
                kind: HazardKind::FireTrail,
                position: kin.position - forward * 1.5,
                velocity: Vec3::ZERO,
                radius: 1.5,
                damage: power * 0.5,
                lifetime_secs: duration,
                color: spec.color,
            });
        }
        AbilityKind::WhirlBlade => {
            let radius = 1.5 + power * WHIRL_RADIUS_PER_POWER;
            runtime.push_buff(&spec.id, BuffEffect::BladeSpin { radius }, duration);
        }
        AbilityKind::GravMagnet => {
            let radius = power * MAGNET_RADIUS_PER_POWER;
            runtime.push_buff(&spec.id, BuffEffect::Magnet { radius }, duration);
        }
        AbilityKind::AegisOrb => {
            runtime.push_buff(&spec.id, BuffEffect::Shield { absorb: power }, duration);
        }
        AbilityKind::NitroCell => {
            let bonus = power * NITRO_SPEED_PER_POWER;
            kin.forward_speed += bonus;
            kin.boost_flash = 1.0;
            runtime.push_buff(&spec.id, BuffEffect::SpeedBonus(bonus), duration);
        }
        AbilityKind::StarMine => {
            outcome.hazards.push(SpawnedHazard {
                kind: HazardKind::StarMine,
                position: kin.position - forward * STAR_MINE_DROP_DISTANCE,
                velocity: Vec3::ZERO,
                radius: 1.8,
                damage: power,
                lifetime_secs: duration,
                color: spec.color,
            });
        }
        AbilityKind::Custom(_) => {
            // Unknown abilities still consume cooldown and show a generic sparkle so
            // data-only additions are visible in-game before they get bespoke logic.
            runtime.push_buff(&spec.id, BuffEffect::Sparkle, duration);
        }
    }

    runtime.cooldown_remaining = spec.cooldown_secs.max(0.0);
    outcome.activated = true;
    outcome.speed_delta = kin.forward_speed - speed_before;
    outcome
}

/// Fires a character signature ability. Returns `true` if it activated.
///
/// `sugar_flutter` and `ground_pound` only work airborne; others work anywhere.
pub fn activate_signature_ability(
    runtime: &mut AbilityRuntime,
    ability_id: &str,
    kin: &mut HoverKinematics,
) -> bool {
    if !runtime.signature_ready() {
        return false;
    }
    let kind = SignatureAbilityKind::from_id(ability_id);
    match &kind {
        SignatureAbilityKind::StarSpark => {
            kin.charge = (kin.charge + 0.35).min(1.0);
            runtime.push_buff(ability_id, BuffEffect::Sparkle, 0.6);
        }
        SignatureAbilityKind::Updraft => {
            kin.vertical_velocity = kin.vertical_velocity.max(0.0) + UPDRAFT_LIFT;
            kin.grounded = false;
            kin.position.y += 0.25;
        }
        SignatureAbilityKind::Afterburner => {
            kin.forward_speed += 6.0;
            kin.boost_flash = 1.0;
            runtime.push_buff(ability_id, BuffEffect::SpeedBonus(8.0), 2.5);
        }
        SignatureAbilityKind::GroundPound => {
            if kin.grounded {
                return false;
            }
            kin.vertical_velocity = GROUND_POUND_SLAM;
        }
        SignatureAbilityKind::PhaseDash => {
            kin.position += kin.forward_xz() * 6.0;
            runtime.push_buff(ability_id, BuffEffect::Intangible, 0.5);
        }
        SignatureAbilityKind::Overclock => {
            runtime.push_buff(ability_id, BuffEffect::ChargeRate(1.6), 4.0);
        }
        SignatureAbilityKind::SugarFlutter => {
            if kin.grounded {
                return false;
            }
            // A flutter cancels any fall and pops the rider upward: snappy, not floaty.
            kin.vertical_velocity = kin.vertical_velocity.max(0.0) + SUGAR_FLUTTER_LIFT;
            runtime.push_buff(ability_id, BuffEffect::Sparkle, 0.4);
        }
        SignatureAbilityKind::Custom(_) => return false,
    }
    runtime.signature_cooldown = kind.cooldown_secs();
    true
}

/// Ticks cooldowns and buff timers, expiring finished buffs.
pub fn step_ability_runtime(runtime: &mut AbilityRuntime, dt: f32) {
    let dt = dt.max(0.0);
    runtime.cooldown_remaining = (runtime.cooldown_remaining - dt).max(0.0);
    runtime.signature_cooldown = (runtime.signature_cooldown - dt).max(0.0);
    for buff in &mut runtime.active_buffs {
        buff.remaining -= dt;
    }
    runtime.active_buffs.retain(|b| b.remaining > 0.0);
    runtime.recompute_derived();
}

/// Moves a pickup toward the rider when inside `magnet_radius`. Pull is stronger
/// the closer the pickup is, never overshoots, and snaps onto the rider when close.
pub fn pull_pickup_toward_rider(
    rider_pos: Vec3,
    pickup_pos: Vec3,
    magnet_radius: f32,
    dt: f32,
) -> Vec3 {
    if magnet_radius <= 0.0 || dt <= 0.0 {
        return pickup_pos;
    }
    let to_rider = rider_pos - pickup_pos;
    let dist = to_rider.length();
    if dist > magnet_radius {
        return pickup_pos;
    }
    if dist <= MAGNET_SNAP_DISTANCE {
        return rider_pos;
    }
    let falloff = 1.0 - dist / magnet_radius;
    let speed = MAGNET_PULL_SPEED * (0.35 + 0.65 * falloff);
    let step = (speed * dt).min(dist);
    pickup_pos + to_rider / dist * step
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::ItemCatalog;

    fn catalog() -> ItemCatalog {
        serde_json::from_str(include_str!("../../assets/data/items.json")).unwrap()
    }

    fn spec(id: &str) -> AbilitySpec {
        catalog()
            .abilities
            .into_iter()
            .find(|a| a.id == id)
            .unwrap_or_else(|| panic!("ability {id} missing from items.json"))
    }

    fn kin() -> HoverKinematics {
        let mut k = HoverKinematics::at_spawn(Vec3::ZERO, 0.0);
        k.forward_speed = 20.0;
        k
    }

    #[test]
    fn every_disk_ability_parses_to_known_kind() {
        let abilities = catalog().abilities;
        assert_eq!(abilities.len(), 8);
        for a in &abilities {
            let kind = AbilityKind::from_id(&a.id);
            assert!(!matches!(kind, AbilityKind::Custom(_)), "{} unknown", a.id);
            assert_eq!(kind.id(), a.id);
        }
        assert_eq!(
            AbilityKind::from_id("mystery"),
            AbilityKind::Custom("mystery".into())
        );
    }

    #[test]
    fn every_character_signature_parses() {
        let chars: crate::config::CharacterCatalog =
            serde_json::from_str(include_str!("../../assets/data/characters.json")).unwrap();
        assert_eq!(chars.characters.len(), 7);
        for c in &chars.characters {
            let kind = SignatureAbilityKind::from_id(&c.signature_ability);
            assert!(
                !matches!(kind, SignatureAbilityKind::Custom(_)),
                "{} unknown",
                c.signature_ability
            );
            assert_eq!(kind.id(), c.signature_ability);
        }
    }

    #[test]
    fn plasma_arc_emits_forward_bolt() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("plasma_arc"));
        let out = activate_equipped_ability(&mut rt, &s, &mut k);
        assert!(out.activated);
        assert_eq!(out.hazards.len(), 1);
        let bolt = &out.hazards[0];
        assert_eq!(bolt.kind, HazardKind::PlasmaBolt);
        assert!(bolt.velocity.dot(k.forward_xz()) > PLASMA_ARC_SPEED);
        assert!((bolt.position - k.position).dot(k.forward_xz()) > 0.0);
        assert_eq!(bolt.damage, s.power);
        assert_eq!(rt.cooldown_remaining, s.cooldown_secs);
    }

    #[test]
    fn frost_nova_spawns_ring_and_buff() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("frost_nova"));
        let out = activate_equipped_ability(&mut rt, &s, &mut k);
        assert_eq!(out.hazards[0].kind, HazardKind::FrostRing);
        assert_eq!(out.hazards[0].position, k.position);
        assert!(out.hazards[0].radius > 0.0);
        assert!(rt.has_buff_from("frost_nova"));
    }

    #[test]
    fn solar_flare_dashes_forward_with_aura() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("solar_flare"));
        let out = activate_equipped_ability(&mut rt, &s, &mut k);
        assert!(out.speed_delta > 0.0);
        assert!(k.forward_speed > 20.0);
        assert_eq!(out.hazards[0].kind, HazardKind::FireTrail);
        assert!(
            rt.active_buffs
                .iter()
                .any(|b| matches!(b.effect, BuffEffect::FireAura { .. }))
        );
    }

    #[test]
    fn whirl_blade_extends_slash_radius() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("whirl_blade"));
        assert!(activate_equipped_ability(&mut rt, &s, &mut k).activated);
        let radius = rt
            .active_buffs
            .iter()
            .find_map(|b| match b.effect {
                BuffEffect::BladeSpin { radius } => Some(radius),
                _ => None,
            })
            .unwrap();
        assert!(radius > 1.5);
    }

    #[test]
    fn grav_magnet_sets_pull_radius() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("grav_magnet"));
        activate_equipped_ability(&mut rt, &s, &mut k);
        assert_eq!(rt.magnet_pull_radius, s.power * MAGNET_RADIUS_PER_POWER);
    }

    #[test]
    fn aegis_orb_shields_and_absorbs() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("aegis_orb"));
        activate_equipped_ability(&mut rt, &s, &mut k);
        assert!(rt.shield_active);
        assert_eq!(rt.absorb_damage(5.0), 0.0);
        assert!(rt.shield_active);
        let through = rt.absorb_damage(s.power);
        assert!((through - 5.0).abs() < 1e-4);
        assert!(!rt.shield_active);
    }

    #[test]
    fn nitro_cell_overboosts_speed() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("nitro_cell"));
        let out = activate_equipped_ability(&mut rt, &s, &mut k);
        assert_eq!(k.forward_speed, 20.0 + s.power);
        assert_eq!(out.speed_delta, s.power);
        assert_eq!(rt.speed_bonus, s.power);
        assert_eq!(k.boost_flash, 1.0);
    }

    #[test]
    fn star_mine_drops_behind_rider() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("star_mine"));
        let out = activate_equipped_ability(&mut rt, &s, &mut k);
        let mine = &out.hazards[0];
        assert_eq!(mine.kind, HazardKind::StarMine);
        assert!((mine.position - k.position).dot(k.forward_xz()) < 0.0);
        assert_eq!(mine.velocity, Vec3::ZERO);
        assert_eq!(mine.lifetime_secs, s.duration_secs);
    }

    #[test]
    fn cooldown_gates_reactivation() {
        let (mut rt, mut k, s) = (AbilityRuntime::default(), kin(), spec("nitro_cell"));
        assert!(activate_equipped_ability(&mut rt, &s, &mut k).activated);
        let speed = k.forward_speed;
        let again = activate_equipped_ability(&mut rt, &s, &mut k);
        assert!(!again.activated);
        assert_eq!(k.forward_speed, speed);
        step_ability_runtime(&mut rt, s.cooldown_secs - 0.1);
        assert!(!activate_equipped_ability(&mut rt, &s, &mut k).activated);
        step_ability_runtime(&mut rt, 0.2);
        assert!(activate_equipped_ability(&mut rt, &s, &mut k).activated);
    }

    #[test]
    fn buffs_expire_and_clear_derived_state() {
        let mut rt = AbilityRuntime::default();
        let mut k = kin();
        activate_equipped_ability(&mut rt, &spec("grav_magnet"), &mut k);
        rt.cooldown_remaining = 0.0;
        activate_equipped_ability(&mut rt, &spec("aegis_orb"), &mut k);
        rt.cooldown_remaining = 0.0;
        activate_equipped_ability(&mut rt, &spec("nitro_cell"), &mut k);
        assert!(rt.magnet_pull_radius > 0.0 && rt.shield_active && rt.speed_bonus > 0.0);
        // nitro (2s) expires first, aegis (4s), magnet (5s)
        step_ability_runtime(&mut rt, 2.1);
        assert_eq!(rt.speed_bonus, 0.0);
        assert!(rt.shield_active);
        step_ability_runtime(&mut rt, 2.0);
        assert!(!rt.shield_active);
        assert!(rt.magnet_pull_radius > 0.0);
        step_ability_runtime(&mut rt, 1.0);
        assert_eq!(rt.magnet_pull_radius, 0.0);
        assert!(rt.active_buffs.is_empty());
    }

    #[test]
    fn grav_magnet_pulls_pickups_in_range_only() {
        let rider = Vec3::ZERO;
        let near = Vec3::new(5.0, 0.0, 0.0);
        let pulled = pull_pickup_toward_rider(rider, near, 14.0, 0.05);
        assert!(pulled.distance(rider) < near.distance(rider));
        let far = Vec3::new(50.0, 0.0, 0.0);
        assert_eq!(pull_pickup_toward_rider(rider, far, 14.0, 0.05), far);
        assert_eq!(pull_pickup_toward_rider(rider, near, 0.0, 0.05), near);
        // never overshoots, converges onto the rider
        let mut p = near;
        for _ in 0..200 {
            p = pull_pickup_toward_rider(rider, p, 14.0, 0.05);
            assert!(p.x >= 0.0);
        }
        assert_eq!(p, rider);
    }

    #[test]
    fn sugar_flutter_lifts_only_airborne() {
        let mut rt = AbilityRuntime::default();
        let mut k = kin();
        assert!(k.grounded);
        assert!(!activate_signature_ability(
            &mut rt,
            "sugar_flutter",
            &mut k
        ));
        assert!(rt.signature_ready());

        k.grounded = false;
        k.position.y = 5.0;
        k.vertical_velocity = -6.0;
        assert!(activate_signature_ability(&mut rt, "sugar_flutter", &mut k));
        assert_eq!(k.vertical_velocity, SUGAR_FLUTTER_LIFT);
        assert!(rt.has_buff_from("sugar_flutter"));
        assert_eq!(rt.signature_cooldown, SUGAR_FLUTTER_COOLDOWN_SECS);
        assert!(!activate_signature_ability(
            &mut rt,
            "sugar_flutter",
            &mut k
        ));
        step_ability_runtime(&mut rt, SUGAR_FLUTTER_COOLDOWN_SECS + 0.01);
        assert!(activate_signature_ability(&mut rt, "sugar_flutter", &mut k));
    }

    #[test]
    fn other_signatures_apply_effects() {
        let mut k = kin();
        let mut rt = AbilityRuntime::default();
        assert!(activate_signature_ability(&mut rt, "updraft", &mut k));
        assert!(!k.grounded && k.vertical_velocity >= UPDRAFT_LIFT);

        let mut rt = AbilityRuntime::default();
        assert!(activate_signature_ability(&mut rt, "ground_pound", &mut k));
        assert_eq!(k.vertical_velocity, GROUND_POUND_SLAM);

        let mut k = kin();
        let mut rt = AbilityRuntime::default();
        assert!(!activate_signature_ability(&mut rt, "ground_pound", &mut k));
        assert!(activate_signature_ability(&mut rt, "afterburner", &mut k));
        assert!(k.forward_speed > 20.0 && rt.speed_bonus > 0.0);

        let mut rt = AbilityRuntime::default();
        let z0 = k.position.z;
        assert!(activate_signature_ability(&mut rt, "phase_dash", &mut k));
        assert!(k.position.z < z0 && rt.is_intangible());

        let mut rt = AbilityRuntime::default();
        assert!(activate_signature_ability(&mut rt, "overclock", &mut k));
        assert!(rt.charge_rate_multiplier() > 1.0);

        let mut rt = AbilityRuntime::default();
        k.charge = 0.0;
        assert!(activate_signature_ability(&mut rt, "star_spark", &mut k));
        assert!(k.charge > 0.0);

        let mut rt = AbilityRuntime::default();
        assert!(!activate_signature_ability(&mut rt, "unknown_move", &mut k));
    }
}
