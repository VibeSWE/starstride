use bevy::prelude::*;
use serde::{Deserialize, Serialize};

const DEFAULT_MACHINES_JSON: &str = include_str!("../assets/data/machines.json");
const DEFAULT_TRACKS_JSON: &str = include_str!("../assets/data/tracks.json");

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MachineCatalog {
    pub machines: Vec<MachineSpec>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MachineSpec {
    #[serde(default)]
    pub tagline: String,
    #[serde(default)]
    pub stats_rating: MachineRatings,
    pub id: String,
    pub name: String,
    pub archetype: String,
    pub model: String,
    pub primary_color: [f32; 3],
    pub accent_color: [f32; 3],
    pub hover_height: f32,
    pub cruise_speed: f32,
    pub max_speed: f32,
    pub acceleration: f32,
    pub brake_deceleration: f32,
    pub turn_rate: f32,
    pub drift_turn_rate: f32,
    pub charge_rate: f32,
    pub boost_impulse: f32,
    pub glide_lift: f32,
    pub gravity: f32,
    pub weight: f32,
    #[serde(default)]
    pub max_glide_secs: f32,
    #[serde(default)]
    pub glide_lift_cap_ratio: f32,
    #[serde(default)]
    pub stall_speed_ratio: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrackCatalog {
    pub tracks: Vec<TrackSpec>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrackSpec {
    #[serde(default)]
    pub mode: TrackMode,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub laps: u32,
    #[serde(default)]
    pub arena_radius: f32,
    #[serde(default)]
    pub checkpoints: Vec<CheckpointSpec>,
    #[serde(default)]
    pub rails: Vec<RailSpec>,
    #[serde(default)]
    pub item_spawns: Vec<ItemSpawnSpec>,

    pub id: String,
    pub name: String,
    pub model: String,
    pub sky_color: [f32; 3],
    pub ground_color: [f32; 3],
    pub track_color: [f32; 3],
    pub spawn: [f32; 3],
    pub spawn_yaw_deg: f32,
    pub boost_pads: Vec<BoostPadSpec>,
    pub ramps: Vec<RampSpec>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BoostPadSpec {
    pub position: [f32; 3],
    pub size: [f32; 3],
    pub impulse: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RampSpec {
    pub position: [f32; 3],
    pub size: [f32; 3],
    pub launch_velocity: f32,
    /// Direction across the deck and distance from its centre to the lip.
    /// Legacy free-roam jump zones can still fire from any approach.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub takeoff: Option<TakeoffSpec>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct TakeoffSpec {
    pub forward: [f32; 2],
    pub lip: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CharacterCatalog {
    pub characters: Vec<CharacterSpec>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CharacterSpec {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub title: String,
    pub model: String,
    pub favorite_machine: String,
    #[serde(default)]
    pub signature_ability: String,
    #[serde(default)]
    pub bio: String,
    pub primary_color: [f32; 3],
    pub accent_color: [f32; 3],
    #[serde(default)]
    pub stat_modifiers: CharacterStatModifiers,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct CharacterStatModifiers {
    pub speed_mult: f32,
    pub boost_mult: f32,
    pub charge_mult: f32,
    pub glide_mult: f32,
    pub turn_mult: f32,
    pub weight_mult: f32,
}

impl Default for CharacterStatModifiers {
    fn default() -> Self {
        Self {
            speed_mult: 1.0,
            boost_mult: 1.0,
            charge_mult: 1.0,
            glide_mult: 1.0,
            turn_mult: 1.0,
            weight_mult: 1.0,
        }
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct MachineRatings {
    pub speed: u8,
    pub acceleration: u8,
    pub handling: u8,
    pub charge: u8,
    pub boost: u8,
    pub glide: u8,
    pub weight: u8,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ItemCatalog {
    pub stat_patches: Vec<StatPatchSpec>,
    pub boxes: Vec<BoxSpec>,
    pub abilities: Vec<AbilitySpec>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StatPatchSpec {
    pub id: String,
    pub name: String,
    pub model: String,
    #[serde(default)]
    pub description: String,
    pub color: [f32; 3],
    pub stat: PatchStat,
    pub rarity: String,
    pub delta: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BoxSpec {
    pub id: String,
    pub name: String,
    pub model: String,
    #[serde(default)]
    pub description: String,
    pub color: [f32; 3],
    pub loot_table: LootTable,
    pub drop_count: usize,
    pub hp: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AbilitySpec {
    pub id: String,
    pub name: String,
    pub model: String,
    #[serde(default)]
    pub description: String,
    pub color: [f32; 3],
    pub category: String,
    pub duration_secs: f32,
    pub cooldown_secs: f32,
    pub power: f32,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PatchStat {
    MaxSpeed,
    BoostImpulse,
    ChargeRate,
    GlideLift,
    TurnRate,
    Weight,
    Offense,
    Defense,
    MaxHp,
    All,
}
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum LootTable {
    StatPatch,
    ActiveItem,
    Ability,
    Jackpot,
}
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum SpawnCategory {
    Patch,
    Box,
    Ability,
    MachinePad,
}
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
#[derive(Default)]
pub enum TrackMode {
    #[default]
    AirRide,
    CityTrial,
    /// Untimed solo sandbox on the Mega Island (no rivals, no Stadium Finale).
    #[serde(rename = "free_run")]
    FreeRun,
}

impl TrackMode {
    /// City Trial and Free Run both run on the open-world Mega Island.
    pub fn is_open_world(self) -> bool {
        matches!(self, Self::CityTrial | Self::FreeRun)
    }

    /// The untimed Free Run sandbox.
    pub fn is_free_run(self) -> bool {
        matches!(self, Self::FreeRun)
    }
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CheckpointSpec {
    pub position: [f32; 3],
    pub radius: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RailSpec {
    pub id: String,
    pub points: Vec<[f32; 3]>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ItemSpawnSpec {
    pub position: [f32; 3],
    pub category: SpawnCategory,
}

#[derive(Resource, Debug, Clone)]
pub struct GameData {
    pub characters: Vec<CharacterSpec>,
    pub items: ItemCatalog,
    pub active_character_index: usize,
    pub machines: Vec<MachineSpec>,
    pub tracks: Vec<TrackSpec>,
    pub active_machine_index: usize,
    pub active_track_index: usize,
}

impl GameData {
    pub fn active_character(&self) -> &CharacterSpec {
        &self.characters[self.active_character_index]
    }
    pub fn cycle_character(&mut self) -> &CharacterSpec {
        self.active_character_index = (self.active_character_index + 1) % self.characters.len();
        self.active_character()
    }
    pub fn cycle_track(&mut self) -> &TrackSpec {
        self.active_track_index = (self.active_track_index + 1) % self.tracks.len();
        self.active_track()
    }
    pub fn box_by_id(&self, id: &str) -> Option<&BoxSpec> {
        self.items.boxes.iter().find(|entry| entry.id == id)
    }
    pub fn ability_by_id(&self, id: &str) -> Option<&AbilitySpec> {
        self.items.abilities.iter().find(|entry| entry.id == id)
    }
    pub fn patch_by_id(&self, id: &str) -> Option<&StatPatchSpec> {
        self.items.stat_patches.iter().find(|entry| entry.id == id)
    }
    pub fn track_by_id(&self, id: &str) -> Option<&TrackSpec> {
        self.tracks.iter().find(|entry| entry.id == id)
    }
    pub fn character_by_id(&self, id: &str) -> Option<&CharacterSpec> {
        self.characters.iter().find(|entry| entry.id == id)
    }
    pub fn machine_by_id(&self, id: &str) -> Option<&MachineSpec> {
        self.machines.iter().find(|entry| entry.id == id)
    }
    pub fn load_embedded() -> Self {
        let machine_catalog: MachineCatalog =
            serde_json::from_str(DEFAULT_MACHINES_JSON).expect("valid assets/data/machines.json");
        let track_catalog: TrackCatalog =
            serde_json::from_str(DEFAULT_TRACKS_JSON).expect("valid assets/data/tracks.json");

        assert!(
            !machine_catalog.machines.is_empty(),
            "machines.json must define at least one machine"
        );
        assert!(
            !track_catalog.tracks.is_empty(),
            "tracks.json must define at least one track"
        );

        let riders: CharacterCatalog =
            serde_json::from_str(include_str!("../assets/data/characters.json"))
                .expect("valid character catalog");
        let items: ItemCatalog = serde_json::from_str(include_str!("../assets/data/items.json"))
            .expect("valid item catalog");
        assert!(
            !riders.characters.is_empty()
                && !items.stat_patches.is_empty()
                && !items.boxes.is_empty()
                && !items.abilities.is_empty()
        );
        Self {
            characters: riders.characters,
            items,
            active_character_index: 0,
            machines: machine_catalog.machines,
            tracks: track_catalog.tracks,
            active_machine_index: 0,
            active_track_index: 0,
        }
    }

    pub fn active_machine(&self) -> &MachineSpec {
        &self.machines[self.active_machine_index]
    }

    pub fn active_track(&self) -> &TrackSpec {
        &self.tracks[self.active_track_index]
    }

    pub fn cycle_machine(&mut self) -> &MachineSpec {
        self.active_machine_index = (self.active_machine_index + 1) % self.machines.len();
        self.active_machine()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_data_parses_and_is_valid() {
        let data = GameData::load_embedded();
        assert_eq!((data.machines.len(), data.characters.len()), (8, 7));
        // Five core tracks; an optional Free Run track may be appended.
        assert!(data.tracks.len() >= 5, "{}", data.tracks.len());
        assert_eq!(
            data.tracks
                .iter()
                .filter(|t| t.mode == TrackMode::AirRide)
                .count(),
            4
        );
        assert!(data.tracks.iter().any(|t| t.mode == TrackMode::CityTrial));
        assert!(data.character_by_id("mr_flying_jelly_bean").is_some());
        assert_eq!(
            (
                data.items.stat_patches.len(),
                data.items.boxes.len(),
                data.items.abilities.len()
            ),
            (11, 4, 8)
        );
        for character in &data.characters {
            assert!(data.machine_by_id(&character.favorite_machine).is_some());
        }
        let paths = data
            .machines
            .iter()
            .map(|v| &v.model)
            .chain(data.characters.iter().map(|v| &v.model))
            .chain(data.tracks.iter().map(|v| &v.model))
            .chain(data.items.stat_patches.iter().map(|v| &v.model))
            .chain(data.items.boxes.iter().map(|v| &v.model))
            .chain(data.items.abilities.iter().map(|v| &v.model));
        for path in paths {
            assert!(
                path.starts_with("models/") && path.ends_with(".glb"),
                "{path}"
            );
            #[cfg(not(target_arch = "wasm32"))]
            assert!(
                std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                    .join("assets")
                    .join(path)
                    .is_file(),
                "{path}"
            );
        }
        for track in &data.tracks {
            assert!(!track.item_spawns.is_empty());
            for position in
                std::iter::once(track.spawn).chain(track.item_spawns.iter().map(|s| s.position))
            {
                let [x, y, z] = position;
                assert!(x.hypot(z) <= track.arena_radius && y.is_finite() && y >= 0.0);
            }
            assert!(track.spawn_yaw_deg.is_finite());
            assert!(track.mode.is_open_world() || track.laps > 0);
        }

        for machine in &data.machines {
            assert!(!machine.id.is_empty());
            assert!(machine.cruise_speed > 0.0);
            assert!(machine.max_speed >= machine.cruise_speed);
            assert!(machine.charge_rate > 0.0);
            assert!(machine.boost_impulse > 0.0);
            assert!(machine.hover_height > 0.0);
        }
    }

    #[test]
    fn track_mode_flags_and_serde_names() {
        assert!(!TrackMode::AirRide.is_open_world());
        assert!(TrackMode::CityTrial.is_open_world());
        assert!(TrackMode::FreeRun.is_open_world());
        assert!(TrackMode::FreeRun.is_free_run());
        assert!(!TrackMode::CityTrial.is_free_run());
        for (mode, name) in [
            (TrackMode::AirRide, "\"air_ride\""),
            (TrackMode::CityTrial, "\"city_trial\""),
            (TrackMode::FreeRun, "\"free_run\""),
        ] {
            assert_eq!(serde_json::to_string(&mode).unwrap(), name);
            assert_eq!(serde_json::from_str::<TrackMode>(name).unwrap(), mode);
        }
    }

    #[test]
    fn selection_cycles_visit_each_entry_and_wrap() {
        let mut data = GameData::load_embedded();
        for i in 1..=data.characters.len() {
            let expected = data.characters[i % data.characters.len()].id.clone();
            assert_eq!(data.cycle_character().id, expected);
        }
        for i in 1..=data.tracks.len() {
            let expected = data.tracks[i % data.tracks.len()].id.clone();
            assert_eq!(data.cycle_track().id, expected);
        }
        let count = data.machines.len();
        let first_id = data.active_machine().id.clone();

        for _ in 0..count {
            data.cycle_machine();
        }
        assert_eq!(data.active_machine().id, first_id);
    }
}
