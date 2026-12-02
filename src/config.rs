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
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrackCatalog {
    pub tracks: Vec<TrackSpec>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrackSpec {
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
}

#[derive(Resource, Debug, Clone)]
pub struct GameData {
    pub machines: Vec<MachineSpec>,
    pub tracks: Vec<TrackSpec>,
    pub active_machine_index: usize,
    pub active_track_index: usize,
}

impl GameData {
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

        Self {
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
        assert!(data.machines.len() >= 4);
        assert!(!data.tracks.is_empty());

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
    fn cycling_machine_wraps_around() {
        let mut data = GameData::load_embedded();
        let count = data.machines.len();
        let first_id = data.active_machine().id.clone();

        for _ in 0..count {
            data.cycle_machine();
        }
        assert_eq!(data.active_machine().id, first_id);
    }
}
