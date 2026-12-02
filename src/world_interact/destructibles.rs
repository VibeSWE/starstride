//! Breakable cracked walls, secret caves and destructible environment pieces.
//!
//! Pure, deterministic, WASM-safe resolvers: no rendering, no OS APIs. Riders
//! bounce off cracked walls at low speed, chip them at medium speed, and shatter
//! them outright with a high-speed boost or a Quick Spin, revealing secret vaults.

use bevy::prelude::*;

use crate::mechanics::combat::{QUICK_SPIN_ATTACK_RADIUS, SPIN_BONUS_DAMAGE};

/// Extra reach (metres) beyond a wall's surface that still counts as contact.
pub const WALL_CONTACT_MARGIN: f32 = 1.5;
/// Multiple of `min_break_speed` at which a straight boost shatters a wall outright.
pub const WALL_SHATTER_SPEED_MULTIPLIER: f32 = 1.6;
/// Each point of offense lowers the shatter speed by this many m/s.
pub const WALL_OFFENSE_SPEED_DISCOUNT: f32 = 2.0;
/// Each point of offense scales chip damage by this fraction.
pub const WALL_OFFENSE_DAMAGE_SCALE: f32 = 0.15;
/// Radius used for "can the rider pass" checks.
pub const RIDER_COLLISION_RADIUS: f32 = 1.0;

fn finite_or(value: f32, fallback: f32) -> f32 {
    if value.is_finite() { value } else { fallback }
}

/// Visual/audio family of a cracked wall; also tunes its toughness.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum WallMaterial {
    CrackedRock,
    CrackedCrystal,
    CrackedBrick,
    CrackedIce,
    CrackedTimber,
}

impl WallMaterial {
    pub const ALL: [WallMaterial; 5] = [
        WallMaterial::CrackedRock,
        WallMaterial::CrackedCrystal,
        WallMaterial::CrackedBrick,
        WallMaterial::CrackedIce,
        WallMaterial::CrackedTimber,
    ];

    /// Chip-damage multiplier: brittle materials take more from each hit.
    pub fn brittleness(self) -> f32 {
        match self {
            WallMaterial::CrackedRock => 1.0,
            WallMaterial::CrackedCrystal => 1.25,
            WallMaterial::CrackedBrick => 1.1,
            WallMaterial::CrackedIce => 1.4,
            WallMaterial::CrackedTimber => 1.3,
        }
    }

    /// Stable lowercase key for data files, VFX and SFX lookup.
    pub fn key(self) -> &'static str {
        match self {
            WallMaterial::CrackedRock => "cracked_rock",
            WallMaterial::CrackedCrystal => "cracked_crystal",
            WallMaterial::CrackedBrick => "cracked_brick",
            WallMaterial::CrackedIce => "cracked_ice",
            WallMaterial::CrackedTimber => "cracked_timber",
        }
    }
}

/// An axis-aligned breakable wall sealing a secret cave or vault.
#[derive(Component, Debug, Clone)]
pub struct DestructibleWall {
    pub id: String,
    pub biome: String,
    pub material: WallMaterial,
    pub position: Vec3,
    pub half_extents: Vec3,
    pub max_hp: f32,
    pub current_hp: f32,
    /// Minimum non-spinning impact speed (m/s) that deals any damage.
    pub min_break_speed: f32,
    pub broken: bool,
    /// Seconds remaining until a broken wall reforms (only meaningful while broken).
    pub respawn_timer: f32,
    /// Reform delay after shattering; `<= 0` means the wall stays broken forever.
    pub respawn_secs: f32,
    pub secret_reward_tag: String,
}

impl DestructibleWall {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        id: &str,
        biome: &str,
        material: WallMaterial,
        position: Vec3,
        half_extents: Vec3,
        max_hp: f32,
        min_break_speed: f32,
        respawn_secs: f32,
        secret_reward_tag: &str,
    ) -> Self {
        let max_hp = finite_or(max_hp, 1.0).max(1.0);
        Self {
            id: id.to_string(),
            biome: biome.to_string(),
            material,
            position,
            half_extents: half_extents.abs(),
            max_hp,
            current_hp: max_hp,
            min_break_speed: finite_or(min_break_speed, 0.0).max(0.0),
            broken: false,
            respawn_timer: 0.0,
            respawn_secs: finite_or(respawn_secs, 0.0).max(0.0),
            secret_reward_tag: secret_reward_tag.to_string(),
        }
    }

    /// Distance from `point` to the wall's box surface (0 when inside).
    pub fn distance_to(&self, point: Vec3) -> f32 {
        let min = self.position - self.half_extents;
        let max = self.position + self.half_extents;
        let closest = point.clamp(min, max);
        point.distance(closest)
    }

    /// True while the wall physically blocks a rider sphere of `radius` at `pos`.
    pub fn blocks_rider(&self, pos: Vec3, radius: f32) -> bool {
        !self.broken && self.distance_to(pos) <= radius.max(0.0)
    }

    /// Speed at which a straight (non-spinning) hit shatters the wall outright.
    pub fn shatter_speed(&self, offense_bonus: f32) -> f32 {
        let offense = finite_or(offense_bonus, 0.0).max(0.0);
        (self.min_break_speed * WALL_SHATTER_SPEED_MULTIPLIER
            - offense * WALL_OFFENSE_SPEED_DISCOUNT)
            .max(self.min_break_speed)
    }

    pub fn hp_fraction(&self) -> f32 {
        if self.max_hp <= 0.0 {
            0.0
        } else {
            (self.current_hp / self.max_hp).clamp(0.0, 1.0)
        }
    }

    fn shatter(&mut self) -> WallHitOutcome {
        self.current_hp = 0.0;
        self.broken = true;
        self.respawn_timer = self.respawn_secs;
        WallHitOutcome::Shattered {
            reward_tag: self.secret_reward_tag.clone(),
        }
    }

    /// Restores the wall to full, unbroken health.
    pub fn reform(&mut self) {
        self.broken = false;
        self.current_hp = self.max_hp;
        self.respawn_timer = 0.0;
    }
}

/// Result of a rider striking a destructible wall.
#[derive(Debug, Clone, PartialEq)]
pub enum WallHitOutcome {
    /// Rider is out of reach, or the wall is already broken (rider passes cleanly).
    Missed,
    /// Too slow to damage: the rider should bounce off.
    BlockedBounce,
    /// Wall took damage but still stands.
    Cracked { remaining_hp: f32 },
    /// Wall shattered; the secret behind it is unlocked.
    Shattered { reward_tag: String },
}

/// Resolves a rider impact against a wall, mutating its HP / broken state.
///
/// - Broken walls or out-of-reach riders: `Missed`.
/// - Quick Spin (within spin attack radius): instant `Shattered`.
/// - Speed at/above [`DestructibleWall::shatter_speed`]: instant `Shattered`.
/// - Speed at/above `min_break_speed`: chip damage, `Cracked` or `Shattered`.
/// - Slower bumps: `BlockedBounce`, no damage.
pub fn strike_destructible_wall(
    wall: &mut DestructibleWall,
    rider_pos: Vec3,
    rider_speed: f32,
    is_spinning: bool,
    offense_bonus: f32,
) -> WallHitOutcome {
    if wall.broken {
        return WallHitOutcome::Missed;
    }
    if !rider_pos.is_finite() {
        return WallHitOutcome::Missed;
    }
    let reach = if is_spinning {
        QUICK_SPIN_ATTACK_RADIUS.max(WALL_CONTACT_MARGIN)
    } else {
        WALL_CONTACT_MARGIN
    };
    if wall.distance_to(rider_pos) > reach {
        return WallHitOutcome::Missed;
    }

    let speed = finite_or(rider_speed, 0.0).abs();
    let offense = finite_or(offense_bonus, 0.0).max(0.0);

    if is_spinning || speed >= wall.shatter_speed(offense) {
        return wall.shatter();
    }
    if speed < wall.min_break_speed {
        return WallHitOutcome::BlockedBounce;
    }

    let chip = (SPIN_BONUS_DAMAGE * 0.5 + speed * 0.4)
        * (1.0 + offense * WALL_OFFENSE_DAMAGE_SCALE)
        * wall.material.brittleness();
    wall.current_hp = (wall.current_hp - chip).max(0.0);
    if wall.current_hp <= 0.0 {
        wall.shatter()
    } else {
        WallHitOutcome::Cracked {
            remaining_hp: wall.current_hp,
        }
    }
}

/// Ticks broken walls' reform timers. Returns indices of walls that reformed
/// this step. Walls with `respawn_secs <= 0` stay broken permanently.
pub fn step_destructible_respawns(walls: &mut [DestructibleWall], dt: f32) -> Vec<usize> {
    let dt = finite_or(dt, 0.0).max(0.0);
    let mut reformed = Vec::new();
    for (index, wall) in walls.iter_mut().enumerate() {
        if !wall.broken || wall.respawn_secs <= 0.0 {
            continue;
        }
        wall.respawn_timer -= dt;
        if wall.respawn_timer <= 0.0 {
            wall.reform();
            reformed.push(index);
        }
    }
    reformed
}

/// All destructible walls placed in a map.
#[derive(Resource, Debug, Clone, Default)]
pub struct DestructibleCatalog {
    pub walls: Vec<DestructibleWall>,
}

impl DestructibleCatalog {
    /// The eight iconic secret walls of the Sunport Grand Island.
    pub fn mega_island_defaults() -> Self {
        use WallMaterial::*;
        let walls = vec![
            DestructibleWall::new(
                "city_sewer_shortcut",
                "city",
                CrackedBrick,
                Vec3::new(42.0, 3.0, -18.0),
                Vec3::new(4.0, 3.0, 0.6),
                60.0,
                24.0,
                90.0,
                "secret_city_sewer_patch_vault",
            ),
            DestructibleWall::new(
                "forest_ruins_overgrown_gate",
                "forest_ruins",
                CrackedRock,
                Vec3::new(-128.0, 4.5, -96.0),
                Vec3::new(3.5, 4.5, 0.8),
                80.0,
                26.0,
                120.0,
                "secret_forest_shrine_relic",
            ),
            DestructibleWall::new(
                "volcano_magma_cave_seal",
                "volcano",
                CrackedRock,
                Vec3::new(176.0, 12.0, 142.0),
                Vec3::new(5.0, 5.0, 1.0),
                110.0,
                32.0,
                150.0,
                "secret_magma_core_boost_cache",
            ),
            DestructibleWall::new(
                "western_gold_mine_shaft",
                "western",
                CrackedTimber,
                Vec3::new(-188.0, 6.0, 118.0),
                Vec3::new(3.0, 3.5, 0.5),
                50.0,
                20.0,
                90.0,
                "secret_gold_mine_motherlode",
            ),
            DestructibleWall::new(
                "harbor_sea_cave_breach",
                "harbor",
                CrackedRock,
                Vec3::new(214.0, 1.5, -64.0),
                Vec3::new(4.5, 3.0, 0.9),
                90.0,
                28.0,
                120.0,
                "secret_sea_cave_pirate_hoard",
            ),
            DestructibleWall::new(
                "glacier_ice_vault_door",
                "glacier",
                CrackedIce,
                Vec3::new(-64.0, 18.0, -212.0),
                Vec3::new(4.0, 5.0, 0.8),
                100.0,
                30.0,
                150.0,
                "secret_glacier_frozen_vault",
            ),
            DestructibleWall::new(
                "meadows_barn_false_wall",
                "meadows",
                CrackedTimber,
                Vec3::new(88.0, 2.5, 196.0),
                Vec3::new(3.0, 2.5, 0.4),
                40.0,
                18.0,
                60.0,
                "secret_meadows_barn_hayloft",
            ),
            DestructibleWall::new(
                "crystal_cavern_cathedral_nave",
                "crystal_cavern",
                CrackedCrystal,
                Vec3::new(-20.0, -14.0, 64.0),
                Vec3::new(6.0, 7.0, 1.2),
                140.0,
                34.0,
                180.0,
                "secret_crystal_cathedral_reliquary",
            ),
        ];
        Self { walls }
    }

    pub fn get(&self, id: &str) -> Option<&DestructibleWall> {
        self.walls.iter().find(|w| w.id == id)
    }

    pub fn get_mut(&mut self, id: &str) -> Option<&mut DestructibleWall> {
        self.walls.iter_mut().find(|w| w.id == id)
    }

    pub fn broken_count(&self) -> usize {
        self.walls.iter().filter(|w| w.broken).count()
    }

    /// Ticks reform timers for every wall in the catalog.
    pub fn step_respawns(&mut self, dt: f32) -> Vec<usize> {
        step_destructible_respawns(&mut self.walls, dt)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    fn test_wall() -> DestructibleWall {
        DestructibleWall::new(
            "test",
            "test_biome",
            WallMaterial::CrackedRock,
            Vec3::ZERO,
            Vec3::new(3.0, 3.0, 0.5),
            100.0,
            25.0,
            10.0,
            "secret_test",
        )
    }

    /// Point just in front of the wall face (inside contact margin).
    fn touching() -> Vec3 {
        Vec3::new(0.0, 1.0, 1.2)
    }

    #[test]
    fn slow_bump_is_blocked_without_damage() {
        let mut wall = test_wall();
        let out = strike_destructible_wall(&mut wall, touching(), 10.0, false, 0.0);
        assert_eq!(out, WallHitOutcome::BlockedBounce);
        assert_eq!(wall.current_hp, wall.max_hp);
        assert!(!wall.broken);
    }

    #[test]
    fn high_speed_boost_shatters_wall() {
        let mut wall = test_wall();
        let speed = wall.shatter_speed(0.0) + 0.1;
        let out = strike_destructible_wall(&mut wall, touching(), speed, false, 0.0);
        assert_eq!(
            out,
            WallHitOutcome::Shattered {
                reward_tag: "secret_test".into()
            }
        );
        assert!(wall.broken);
        assert_eq!(wall.current_hp, 0.0);
        assert_eq!(wall.respawn_timer, wall.respawn_secs);
    }

    #[test]
    fn quick_spin_shatters_even_when_slow() {
        let mut wall = test_wall();
        let out = strike_destructible_wall(&mut wall, touching(), 2.0, true, 0.0);
        assert!(matches!(out, WallHitOutcome::Shattered { .. }));
        assert!(wall.broken);
    }

    #[test]
    fn quick_spin_has_extended_reach() {
        let mut wall = test_wall();
        let pos = Vec3::new(0.0, 1.0, 0.5 + WALL_CONTACT_MARGIN + 1.0);
        let mut copy = wall.clone();
        assert_eq!(
            strike_destructible_wall(&mut copy, pos, 100.0, false, 0.0),
            WallHitOutcome::Missed
        );
        let out = strike_destructible_wall(&mut wall, pos, 0.0, true, 0.0);
        assert!(matches!(out, WallHitOutcome::Shattered { .. }));
    }

    #[test]
    fn medium_speed_hits_chip_until_shatter() {
        let mut wall = test_wall();
        let speed = wall.min_break_speed + 1.0;
        assert!(speed < wall.shatter_speed(0.0));
        let mut last_hp = wall.current_hp;
        let mut hits = 0;
        loop {
            hits += 1;
            assert!(hits < 50, "wall never broke");
            match strike_destructible_wall(&mut wall, touching(), speed, false, 0.0) {
                WallHitOutcome::Cracked { remaining_hp } => {
                    assert!(remaining_hp < last_hp);
                    assert!(remaining_hp > 0.0);
                    last_hp = remaining_hp;
                }
                WallHitOutcome::Shattered { .. } => break,
                other => panic!("unexpected {other:?}"),
            }
        }
        assert!(hits >= 2, "medium hit should require several strikes");
        assert!(wall.broken);
    }

    #[test]
    fn offense_lowers_shatter_speed_and_boosts_chip() {
        let wall = test_wall();
        assert!(wall.shatter_speed(5.0) < wall.shatter_speed(0.0));
        assert!(wall.shatter_speed(1000.0) >= wall.min_break_speed);

        let speed = wall.min_break_speed + 0.5;
        let mut a = test_wall();
        let mut b = test_wall();
        strike_destructible_wall(&mut a, touching(), speed, false, 0.0);
        strike_destructible_wall(&mut b, touching(), speed, false, 1.0);
        assert!(b.current_hp < a.current_hp);
    }

    #[test]
    fn far_rider_misses() {
        let mut wall = test_wall();
        let out = strike_destructible_wall(&mut wall, Vec3::new(0.0, 0.0, 20.0), 200.0, true, 0.0);
        assert_eq!(out, WallHitOutcome::Missed);
        assert_eq!(wall.current_hp, wall.max_hp);
    }

    #[test]
    fn broken_wall_lets_rider_pass_cleanly() {
        let mut wall = test_wall();
        assert!(wall.blocks_rider(Vec3::ZERO, RIDER_COLLISION_RADIUS));
        strike_destructible_wall(&mut wall, touching(), 0.0, true, 0.0);
        assert!(!wall.blocks_rider(Vec3::ZERO, RIDER_COLLISION_RADIUS));
        assert_eq!(
            strike_destructible_wall(&mut wall, Vec3::ZERO, 100.0, true, 0.0),
            WallHitOutcome::Missed
        );
    }

    #[test]
    fn respawn_timer_restores_hp() {
        let mut walls = vec![test_wall(), test_wall()];
        strike_destructible_wall(&mut walls[1], touching(), 0.0, true, 0.0);
        assert!(step_destructible_respawns(&mut walls, 4.0).is_empty());
        assert!(walls[1].broken);
        assert!(step_destructible_respawns(&mut walls, 5.0).is_empty());
        assert_eq!(step_destructible_respawns(&mut walls, 1.5), vec![1]);
        assert!(!walls[1].broken);
        assert_eq!(walls[1].current_hp, walls[1].max_hp);
        assert!(step_destructible_respawns(&mut walls, 100.0).is_empty());
    }

    #[test]
    fn zero_respawn_secs_is_permanent() {
        let mut wall = test_wall();
        wall.respawn_secs = 0.0;
        strike_destructible_wall(&mut wall, touching(), 0.0, true, 0.0);
        let mut walls = vec![wall];
        assert!(step_destructible_respawns(&mut walls, 10_000.0).is_empty());
        assert!(walls[0].broken);
    }

    #[test]
    fn non_finite_inputs_are_safe() {
        let mut wall = test_wall();
        assert_eq!(
            strike_destructible_wall(&mut wall, touching(), f32::NAN, false, f32::NAN),
            WallHitOutcome::BlockedBounce
        );
        assert_eq!(
            strike_destructible_wall(&mut wall, Vec3::splat(f32::NAN), 100.0, true, 0.0),
            WallHitOutcome::Missed
        );
        let mut walls = vec![wall];
        assert!(step_destructible_respawns(&mut walls, f32::NAN).is_empty());
        assert_eq!(walls[0].current_hp, walls[0].max_hp);
    }

    #[test]
    fn all_eight_default_secret_walls_valid() {
        let catalog = DestructibleCatalog::mega_island_defaults();
        assert_eq!(catalog.walls.len(), 8);
        let ids: HashSet<_> = catalog.walls.iter().map(|w| w.id.as_str()).collect();
        let tags: HashSet<_> = catalog
            .walls
            .iter()
            .map(|w| w.secret_reward_tag.as_str())
            .collect();
        let biomes: HashSet<_> = catalog.walls.iter().map(|w| w.biome.as_str()).collect();
        assert_eq!(ids.len(), 8);
        assert_eq!(tags.len(), 8);
        assert_eq!(biomes.len(), 8);
        for w in &catalog.walls {
            assert!(!w.id.is_empty());
            assert!(w.secret_reward_tag.starts_with("secret_"));
            assert!(w.position.is_finite());
            assert!(w.half_extents.min_element() > 0.0);
            assert!(w.max_hp > 0.0 && w.current_hp == w.max_hp);
            assert!(w.min_break_speed > 0.0);
            assert!(w.shatter_speed(0.0) > w.min_break_speed);
            assert!(!w.broken);
            assert!(w.respawn_secs > 0.0);
            // Every default wall can be shattered by a quick spin.
            let mut copy = w.clone();
            let face = copy.position + Vec3::new(0.0, 0.0, copy.half_extents.z + 0.5);
            assert!(matches!(
                strike_destructible_wall(&mut copy, face, 0.0, true, 0.0),
                WallHitOutcome::Shattered { .. }
            ));
        }
        for m in WallMaterial::ALL {
            assert!(!m.key().is_empty());
            assert!(m.brittleness() > 0.0);
        }
        assert!(catalog.get("crystal_cavern_cathedral_nave").is_some());
        assert_eq!(catalog.broken_count(), 0);
    }

    #[test]
    fn catalog_step_respawns_reforms_walls() {
        let mut catalog = DestructibleCatalog::mega_island_defaults();
        let wall = catalog.get_mut("meadows_barn_false_wall").unwrap();
        let face = wall.position + Vec3::new(0.0, 0.0, wall.half_extents.z + 0.5);
        strike_destructible_wall(wall, face, 0.0, true, 0.0);
        assert_eq!(catalog.broken_count(), 1);
        let reformed = catalog.step_respawns(61.0);
        assert_eq!(reformed.len(), 1);
        assert_eq!(catalog.broken_count(), 0);
    }
}
