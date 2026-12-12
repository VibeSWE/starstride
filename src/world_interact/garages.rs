//! Interactive garages: proximity doors, turntable showroom bays and repair rings.
//!
//! Pure, deterministic simulation (no rendering, no OS APIs) so it runs identically
//! on native and `wasm32-unknown-unknown` and is fully covered by `cargo test`.
//! Garage anchors mirror `GARAGE_ANCHORS` in `tools/mega_island/mega_field.py`.

use std::f32::consts::{FRAC_PI_2, TAU};

use bevy::prelude::*;

/// Turntable spin rate in radians per second.
pub const TURNTABLE_SPIN_RATE: f32 = 0.6;
/// Door open fraction at which the doorway is considered passable.
pub const DOOR_PASSABLE_FRACTION: f32 = 0.8;
/// Default doorway width (m), matching `models/interact/garage_door.glb`.
pub const DEFAULT_DOOR_WIDTH: f32 = 14.0;
/// Default door offset from the garage origin along `+Z` (unauthored garages).
pub const DEFAULT_DOOR_FORWARD_OFFSET: f32 = 10.0;
/// Riders within this distance of the doorway also open the door, so garages
/// whose authored entrance sits far from their origin still open on approach.
pub const DOOR_APPROACH_RADIUS: f32 = 14.0;

/// Visual/mechanical style of a garage door.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GarageDoorStyle {
    RollingShutter,
    BlastDoor,
    BarnDouble,
    RootCurtain,
    VaultGate,
}

impl GarageDoorStyle {
    /// Default opening speed (fraction per second) for this style.
    pub fn default_open_speed(self) -> f32 {
        match self {
            Self::RollingShutter => 1.2,
            Self::BlastDoor => 0.5,
            Self::BarnDouble => 0.9,
            Self::RootCurtain => 0.7,
            Self::VaultGate => 0.4,
        }
    }
}

/// Animated door state. `open_fraction` eases toward `target_open` at `open_speed`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GarageDoorState {
    pub open_fraction: f32,
    pub target_open: f32,
    pub locked: bool,
    pub open_speed: f32,
}

impl GarageDoorState {
    pub fn closed(style: GarageDoorStyle, locked: bool) -> Self {
        Self {
            open_fraction: 0.0,
            target_open: 0.0,
            locked,
            open_speed: style.default_open_speed(),
        }
    }

    pub fn is_passable(&self) -> bool {
        self.open_fraction >= DOOR_PASSABLE_FRACTION
    }
}

/// A rotating showroom pad displaying a swappable machine.
#[derive(Debug, Clone, PartialEq)]
pub struct TurntableBay {
    pub bay_id: String,
    /// Offset from the garage origin (local, unrotated).
    pub offset: Vec3,
    pub machine_id: String,
    pub spin_angle: f32,
}

impl TurntableBay {
    pub fn new(bay_id: &str, offset: Vec3, machine_id: &str) -> Self {
        Self {
            bay_id: bay_id.to_string(),
            offset,
            machine_id: machine_id.to_string(),
            spin_angle: 0.0,
        }
    }
}

/// A themed garage on the island.
#[derive(Component, Debug, Clone)]
pub struct InteractiveGarage {
    pub id: String,
    pub name: String,
    pub biome: String,
    pub position: Vec3,
    /// Bottom-center of the doorway (world space).
    pub door_position: Vec3,
    /// Door yaw (radians about `+Y`): `0` spans the door along X (facing `±Z`),
    /// `FRAC_PI_2` spans it along Z (facing `±X`).
    pub door_yaw_rad: f32,
    /// Doorway width (m) along the door plane.
    pub door_width: f32,
    pub trigger_radius: f32,
    pub door_style: GarageDoorStyle,
    pub door: GarageDoorState,
    pub bays: Vec<TurntableBay>,
    pub repair_radius: f32,
    pub repair_hp_per_sec: f32,
    pub has_rooftop_launch: bool,
}

impl InteractiveGarage {
    pub fn in_trigger(&self, pos: Vec3) -> bool {
        pos.distance(self.position) <= self.trigger_radius
            || pos.distance(self.door_position) <= DOOR_APPROACH_RADIUS
    }

    /// A machine parked here can be exchanged only after the door has opened.
    pub fn allows_trade(&self, position: Vec3) -> bool {
        !self.door.locked && self.door.is_passable() && self.in_trigger(position)
    }

    /// World-space position of a bay pad.
    pub fn bay_world_position(&self, bay: &TurntableBay) -> Vec3 {
        self.position + bay.offset
    }

    /// Unit vector along the door plane (the doorway's width axis).
    pub fn door_span_axis(&self) -> Vec3 {
        let yaw = if self.door_yaw_rad.is_finite() {
            self.door_yaw_rad
        } else {
            0.0
        };
        Quat::from_rotation_y(yaw) * Vec3::X
    }

    /// Place the doorway at an authored position / orientation / width.
    pub fn with_door(mut self, door_position: Vec3, door_yaw_rad: f32, door_width: f32) -> Self {
        self.door_position = door_position;
        self.door_yaw_rad = door_yaw_rad;
        self.door_width = door_width;
        self
    }
}

/// Discrete events emitted by [`step_garage`].
#[derive(Debug, Clone, PartialEq)]
pub enum GarageEvent {
    DoorStartedOpening,
    DoorStartedClosing,
    DoorFullyOpen,
    DoorFullyClosed,
}

/// Result of a single garage simulation step.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct GarageStepOutcome {
    /// HP restored to the rider this step.
    pub heal_hp: f32,
    pub events: Vec<GarageEvent>,
}

/// Doors, repairs and pad motion advance independently of deliberate swaps.
pub fn step_garage(garage: &mut InteractiveGarage, rider_pos: Vec3, dt: f32) -> GarageStepOutcome {
    let mut out = GarageStepOutcome::default();
    let dt = dt.max(0.0);
    let dist = rider_pos.distance(garage.position);
    let in_trigger = garage.in_trigger(rider_pos);

    // Door.
    let door = &mut garage.door;
    let new_target = if in_trigger && !door.locked { 1.0 } else { 0.0 };
    if new_target != door.target_open {
        out.events.push(if new_target > door.target_open {
            GarageEvent::DoorStartedOpening
        } else {
            GarageEvent::DoorStartedClosing
        });
        door.target_open = new_target;
    }
    let before = door.open_fraction;
    let max_delta = door.open_speed.max(0.0) * dt;
    let delta = (door.target_open - door.open_fraction).clamp(-max_delta, max_delta);
    door.open_fraction = (door.open_fraction + delta).clamp(0.0, 1.0);
    if before < 1.0 && door.open_fraction >= 1.0 {
        out.events.push(GarageEvent::DoorFullyOpen);
    } else if before > 0.0 && door.open_fraction <= 0.0 {
        out.events.push(GarageEvent::DoorFullyClosed);
    }
    let locked = door.locked;

    // Turntables.
    for bay in &mut garage.bays {
        bay.spin_angle = (bay.spin_angle + TURNTABLE_SPIN_RATE * dt).rem_euclid(TAU);
    }

    // Repair ring.
    if !locked && dist <= garage.repair_radius {
        out.heal_hp = garage.repair_hp_per_sec.max(0.0) * dt;
    }

    out
}

/// Unlock a garage (called by switches / destructibles). The door then opens on approach.
pub fn unlock_garage(garage: &mut InteractiveGarage) {
    garage.door.locked = false;
}

/// All garages placed in the world.
#[derive(Resource, Debug, Clone, Default)]
pub struct GarageCatalog {
    pub garages: Vec<InteractiveGarage>,
}

#[allow(clippy::too_many_arguments)]
fn garage(
    id: &str,
    name: &str,
    biome: &str,
    position: Vec3,
    door_style: GarageDoorStyle,
    locked: bool,
    machines: &[&str],
    repair_hp_per_sec: f32,
    has_rooftop_launch: bool,
) -> InteractiveGarage {
    let count = machines.len().max(1) as f32;
    let bays = machines
        .iter()
        .enumerate()
        .map(|(i, m)| {
            let x = (i as f32 - (count - 1.0) * 0.5) * 8.0;
            TurntableBay::new(&format!("{id}_bay_{i}"), Vec3::new(x, 0.0, -6.0), m)
        })
        .collect();
    InteractiveGarage {
        id: id.to_string(),
        name: name.to_string(),
        biome: biome.to_string(),
        position,
        door_position: position + Vec3::new(0.0, 0.0, DEFAULT_DOOR_FORWARD_OFFSET),
        door_yaw_rad: 0.0,
        door_width: DEFAULT_DOOR_WIDTH,
        trigger_radius: 22.0,
        door_style,
        door: GarageDoorState::closed(door_style, locked),
        bays,
        repair_radius: 10.0,
        repair_hp_per_sec,
        has_rooftop_launch,
    }
}

impl GarageCatalog {
    /// The nine themed garages of the Sunport Grand Island (`mega_field.py`).
    /// Heights come from the Blender manifests (`city.json`, `cavern.json`) or
    /// `terrain_height`; the sky hangar sits on the citadel deck.
    pub fn mega_island_defaults() -> Self {
        use GarageDoorStyle::*;
        let garages = vec![
            garage(
                "city_turntable_garage",
                "Sunport Turntable Garage",
                "city",
                Vec3::new(125.0, 4.046, 82.0),
                RollingShutter,
                false,
                &["comet_star", "turbo_wedge", "swerve_blade"],
                25.0,
                true,
            )
            // `tools/mega_island/city.json` `entry_bay`: west-facing 13.5 m bay.
            .with_door(Vec3::new(97.6, 4.046, 82.0), FRAC_PI_2, 13.5),
            garage(
                "forest_root_vault",
                "Root Vault",
                "forest",
                Vec3::new(-445.0, 45.5, -370.0),
                RootCurtain,
                false,
                &["zephyr_wing", "shadow_dart"],
                20.0,
                false,
            ),
            garage(
                "volcano_forge_hangar",
                "Forge Hangar",
                "volcano",
                Vec3::new(320.0, 52.5, -255.0),
                BlastDoor,
                true,
                &["anvil_cruiser", "turbo_wedge"],
                30.0,
                true,
            ),
            garage(
                "western_roundhouse",
                "Dusty Roundhouse",
                "western",
                Vec3::new(-330.0, 4.5, 290.0),
                BarnDouble,
                false,
                &["anvil_cruiser", "swerve_blade", "comet_star"],
                20.0,
                false,
            ),
            garage(
                "harbor_drydock",
                "Harbor Drydock",
                "harbor",
                Vec3::new(370.0, 6.0, 390.0),
                RollingShutter,
                false,
                &["jet_skimmer", "zephyr_wing"],
                22.0,
                false,
            ),
            garage(
                "glacier_ice_chalet",
                "Ice Chalet",
                "glacier",
                Vec3::new(-45.0, 44.2, -490.0),
                BarnDouble,
                false,
                &["swerve_blade", "jet_skimmer"],
                18.0,
                true,
            ),
            garage(
                "meadows_barn_hangar",
                "Meadow Barn Hangar",
                "meadows",
                Vec3::new(55.0, 20.9, 485.0),
                BarnDouble,
                false,
                &["comet_star", "sky_chariot"],
                20.0,
                false,
            ),
            garage(
                "cavern_turbo_bunker",
                "Turbo Bunker",
                "cavern",
                // `tools/mega_island/cavern.json` bunker anchor.
                Vec3::new(0.0, 9.155, -280.0),
                BlastDoor,
                true,
                &["shadow_dart", "turbo_wedge"],
                28.0,
                false,
            ),
            garage(
                "sky_vault_hangar",
                "Sky Vault Hangar",
                "sky_citadel",
                Vec3::new(0.0, 165.0, -155.0),
                VaultGate,
                true,
                &["sky_chariot", "zephyr_wing", "comet_star"],
                35.0,
                true,
            ),
        ];
        Self { garages }
    }

    pub fn get(&self, id: &str) -> Option<&InteractiveGarage> {
        self.garages.iter().find(|g| g.id == id)
    }

    pub fn get_mut(&mut self, id: &str) -> Option<&mut InteractiveGarage> {
        self.garages.iter_mut().find(|g| g.id == id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn city() -> InteractiveGarage {
        GarageCatalog::mega_island_defaults()
            .get("city_turntable_garage")
            .unwrap()
            .clone()
    }

    fn run(g: &mut InteractiveGarage, pos: Vec3, secs: f32) -> Vec<GarageStepOutcome> {
        let steps = (secs / 0.1).round() as usize;
        (0..steps).map(|_| step_garage(g, pos, 0.1)).collect()
    }

    const FAR: Vec3 = Vec3::new(10_000.0, 0.0, 10_000.0);

    #[test]
    fn door_opens_when_rider_approaches() {
        let mut g = city();
        let near = g.position + Vec3::new(0.0, 0.0, 15.0);
        let outs = run(&mut g, near, 2.0);
        assert!((g.door.open_fraction - 1.0).abs() < 1e-5);
        assert!(
            outs.iter()
                .any(|o| o.events.contains(&GarageEvent::DoorStartedOpening))
        );
        assert!(
            outs.iter()
                .any(|o| o.events.contains(&GarageEvent::DoorFullyOpen))
        );
    }

    #[test]
    fn door_opens_smoothly_not_instantly() {
        let mut g = city();
        let p = g.position;
        step_garage(&mut g, p, 0.1);
        assert!(g.door.open_fraction > 0.0 && g.door.open_fraction < 0.2);
    }

    #[test]
    fn door_closes_when_rider_leaves() {
        let mut g = city();
        let p = g.position;
        run(&mut g, p, 2.0);
        let outs = run(&mut g, FAR, 2.0);
        assert_eq!(g.door.open_fraction, 0.0);
        assert!(
            outs.iter()
                .any(|o| o.events.contains(&GarageEvent::DoorFullyClosed))
        );
    }

    #[test]
    fn rider_outside_trigger_keeps_door_shut() {
        let mut g = city();
        let edge = g.position + Vec3::new(g.trigger_radius + 1.0, 0.0, 0.0);
        run(&mut g, edge, 3.0);
        assert_eq!(g.door.open_fraction, 0.0);
    }

    #[test]
    fn locked_blast_door_stays_shut_until_unlocked() {
        let cat = GarageCatalog::mega_island_defaults();
        let mut g = cat.get("volcano_forge_hangar").unwrap().clone();
        assert_eq!(g.door_style, GarageDoorStyle::BlastDoor);
        assert!(g.door.locked);
        let p = g.position;
        run(&mut g, p, 5.0);
        assert_eq!(g.door.open_fraction, 0.0);
        unlock_garage(&mut g);
        let p = g.position;
        run(&mut g, p + Vec3::X * 15.0, 5.0);
        assert!((g.door.open_fraction - 1.0).abs() < 1e-5);
    }

    #[test]
    fn locked_garage_does_not_repair_or_swap() {
        let mut g = GarageCatalog::mega_island_defaults()
            .get("sky_vault_hangar")
            .unwrap()
            .clone();
        let p = g.position;
        let out = step_garage(&mut g, p, 0.5);
        assert_eq!(out.heal_hp, 0.0);
        assert!(!g.allows_trade(p));
    }

    #[test]
    fn turntables_rotate_and_wrap() {
        let mut g = city();
        step_garage(&mut g, FAR, 1.0);
        for bay in &g.bays {
            assert!((bay.spin_angle - TURNTABLE_SPIN_RATE).abs() < 1e-5);
        }
        run(&mut g, FAR, 30.0);
        for bay in &g.bays {
            assert!((0.0..TAU).contains(&bay.spin_angle));
        }
    }

    #[test]
    fn a_bay_becomes_available_only_when_the_door_opens() {
        let mut g = city();
        let p = g.bay_world_position(&g.bays[1]);
        step_garage(&mut g, p, 0.1);
        assert!(!g.allows_trade(p));
        run(&mut g, p, 1.0);
        assert!(g.allows_trade(p));
        assert!(!g.allows_trade(FAR));
        g.door.locked = true;
        assert!(!g.allows_trade(p));
    }

    #[test]
    fn sitting_on_a_pad_never_changes_a_machine() {
        let mut g = city();
        let p = g.bay_world_position(&g.bays[2]);
        let initial = g.bays[2].machine_id.clone();
        run(&mut g, p, 12.0);
        assert_eq!(g.bays[2].machine_id, initial);
        assert!(g.allows_trade(p));
    }

    #[test]
    fn repair_ring_heals_inside_only() {
        let mut g = city();
        let p = g.position;
        let out = step_garage(&mut g, p + Vec3::X * 5.0, 0.5);
        assert!((out.heal_hp - g.repair_hp_per_sec * 0.5).abs() < 1e-5);
        let outside = g.position + Vec3::X * (g.repair_radius + 1.0);
        let out = step_garage(&mut g, outside, 0.5);
        assert_eq!(out.heal_hp, 0.0);
    }

    #[test]
    fn all_nine_default_garages_valid() {
        let cat = GarageCatalog::mega_island_defaults();
        let ids = [
            "city_turntable_garage",
            "forest_root_vault",
            "volcano_forge_hangar",
            "western_roundhouse",
            "harbor_drydock",
            "glacier_ice_chalet",
            "meadows_barn_hangar",
            "cavern_turbo_bunker",
            "sky_vault_hangar",
        ];
        assert_eq!(cat.garages.len(), ids.len());
        for id in ids {
            let g = cat.get(id).unwrap_or_else(|| panic!("missing {id}"));
            assert!(g.trigger_radius > g.repair_radius && g.repair_radius > 0.0);
            assert!(g.repair_hp_per_sec > 0.0 && g.door.open_speed > 0.0);
            assert!(!g.bays.is_empty() && !g.name.is_empty() && !g.biome.is_empty());
            assert!(g.position.is_finite());
            for b in &g.bays {
                assert!(!b.machine_id.is_empty() && b.bay_id.starts_with(id));
                assert!(b.offset.length() < g.trigger_radius);
            }
            let mut bay_ids: Vec<_> = g.bays.iter().map(|b| &b.bay_id).collect();
            bay_ids.dedup();
            assert_eq!(bay_ids.len(), g.bays.len());
        }
        assert!(cat.get("sky_vault_hangar").unwrap().position.y > 100.0);
    }

    #[test]
    fn authored_garage_doors_match_blender_manifests() {
        let cat = GarageCatalog::mega_island_defaults();
        let city = cat.get("city_turntable_garage").unwrap();
        assert_eq!(city.position, Vec3::new(125.0, 4.046, 82.0));
        assert_eq!(city.door_position, Vec3::new(97.6, 4.046, 82.0));
        assert!((city.door_yaw_rad - FRAC_PI_2).abs() < 1e-6);
        assert!((city.door_width - 13.5).abs() < 1e-6);
        // West-facing bay: the door plane runs along Z.
        let span = city.door_span_axis();
        assert!(span.x.abs() < 1e-5 && (span.z.abs() - 1.0).abs() < 1e-5);

        let bunker = cat.get("cavern_turbo_bunker").unwrap();
        assert_eq!(bunker.position, Vec3::new(0.0, 9.155, -280.0));

        for g in cat
            .garages
            .iter()
            .filter(|g| g.id != "city_turntable_garage")
        {
            assert_eq!(g.door_position, g.position + Vec3::new(0.0, 0.0, 10.0));
            assert_eq!(g.door_yaw_rad, 0.0);
            assert_eq!(g.door_width, DEFAULT_DOOR_WIDTH);
        }
    }

    #[test]
    fn approaching_the_authored_doorway_opens_the_door() {
        let mut g = city();
        // 8 m west of the west bay: 35 m from the garage origin.
        let outside_bay = g.door_position - Vec3::X * 8.0;
        assert!(outside_bay.distance(g.position) > g.trigger_radius);
        run(&mut g, outside_bay, 2.0);
        assert!(g.door.is_passable());
    }

    #[test]
    fn negative_dt_is_ignored() {
        let mut g = city();
        let p = g.position;
        step_garage(&mut g, p, -1.0);
        assert_eq!(g.door.open_fraction, 0.0);
    }
}
