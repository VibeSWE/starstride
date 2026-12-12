//! Parked machines are persistent exchange slots, never consumable pickups.
use bevy::{light::NotShadowCaster, prelude::*};

use crate::{
    config::{GameData, SpawnCategory},
    game::{
        app_state::{AppState, PendingSessionReset},
        driving::Driving,
        model,
        racer::PlayerRacer,
        world::{TrackScoped, machine_pad_slot},
    },
    mechanics::{city_trial::CityTrialMatch, perf_cache::VisibilityCuller},
    physics::HoverKinematics,
    world_interact::garages::GarageCatalog,
};

#[derive(Component)]
pub(in crate::game) struct ParkedRide {
    pub(super) index: usize,
    initial: usize,
    position: Vec3,
    garage: Option<usize>,
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub(in crate::game) struct Offer {
    pub entity: Entity,
    pub index: usize,
}

#[derive(Default, Resource)]
pub(in crate::game) struct Nearby(pub Option<Offer>);

pub(in crate::game) fn spawn(commands: &mut Commands, data: &GameData, garages: &GarageCatalog) {
    let track = data.active_track();
    let mut slot = |position, index, garage| {
        commands.spawn((
            TrackScoped,
            NotShadowCaster,
            ParkedRide {
                position,
                index,
                initial: index,
                garage,
            },
            Transform::from_translation(position),
            Visibility::Inherited,
        ));
    };
    let mut pad_counter = 0;
    let pads = track
        .item_spawns
        .iter()
        .filter(|s| s.category == SpawnCategory::MachinePad);
    for pad in pads.clone() {
        let pos = Vec3::from_array(pad.position);
        let garage = garages
            .garages
            .iter()
            .position(|g| g.in_trigger(pos) && (pos.y - g.position.y).abs() < 4.);
        let index = machine_pad_slot(true, &mut pad_counter, 0, data.machines.len());
        slot(pos, index, garage);
    }

    // Some authored pedestal positions already occupy one of these bays.
    // Avoid putting a second spinning machine through the first one.
    for (i, garage) in garages.garages.iter().enumerate() {
        for bay in &garage.bays {
            let pos = garage.bay_world_position(bay) + Vec3::Y * 1.12;
            if pads
                .clone()
                .any(|p| pos.distance_squared(p.position.into()) < 16.)
            {
                continue;
            }
            if let Some(index) = data.machines.iter().position(|m| m.id == bay.machine_id) {
                slot(pos, index, Some(i));
            }
        }
    }
}

pub(super) fn restock(reset: Res<PendingSessionReset>, mut slots: Query<&mut ParkedRide>) {
    if reset.requested {
        for mut slot in &mut slots {
            if slot.index != slot.initial {
                slot.index = slot.initial;
            }
        }
    }
}

pub(super) fn display(
    mut commands: Commands,
    data: Res<GameData>,
    server: Res<AssetServer>,
    slots: Query<(Entity, &ParkedRide), Changed<ParkedRide>>,
) {
    for (entity, slot) in &slots {
        let ride = &data.machines[slot.index];
        commands.entity(entity).despawn_children().with_child(model(
            &server,
            &ride.model,
            Vec3::new(1.8, 0.32, 2.3),
            ride.primary_color,
        ));
    }
}

impl ParkedRide {
    fn distance(&self, position: Vec3, garages: &GarageCatalog) -> Option<f32> {
        // A multistorey garage can have several machines at the same X/Z.
        let separation = position - self.position;
        if separation.y.abs() > 4. || separation.length_squared() > 12. * 12. {
            return None;
        }
        if let Some(index) = self.garage
            && !garages.garages.get(index)?.allows_trade(position)
        {
            return None;
        }
        Some(separation.length_squared())
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn approach(
    time: Res<Time<Driving>>,
    state: Res<State<AppState>>,
    data: Res<GameData>,
    city: Res<CityTrialMatch>,
    garages: Res<GarageCatalog>,
    player: Single<&HoverKinematics, With<PlayerRacer>>,
    mut slots: Query<(Entity, &ParkedRide, &mut Transform, &mut Visibility)>,
    mut nearby: ResMut<Nearby>,
) {
    if *state.get() == AppState::Garage {
        return;
    }
    let pos = player.position;
    let mode = data.active_track().mode;
    let active = mode.is_open_world()
        && *state.get() != AppState::MainMenu
        && super::unlocked(*state.get(), mode, &city);
    let mut best = f32::INFINITY;
    let mut offer = None;
    for (entity, slot, mut transform, mut visibility) in &mut slots {
        let visible = VisibilityCuller::should_be_visible(
            pos,
            slot.position,
            *visibility != Visibility::Hidden,
            220.,
            30.,
        );
        visibility.set_if_neq(if visible {
            Visibility::Inherited
        } else {
            Visibility::Hidden
        });
        if !visible {
            continue;
        }
        let phase = time.elapsed_secs() + slot.initial as f32;
        transform.translation = slot.position + Vec3::Y * (phase.sin() * 0.20);
        transform.rotation = Quat::from_rotation_y(phase * 0.7);
        if active
            && slot.index != data.active_machine_index
            && let Some(distance) = slot.distance(pos, &garages)
            && distance < best
        {
            best = distance;
            offer = Some(Offer {
                entity,
                index: slot.index,
            });
        }
    }
    if nearby.0 != offer {
        nearby.0 = offer;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_nearby_offer_requires_the_same_floor_and_an_open_door() {
        let mut garages = GarageCatalog::mega_island_defaults();
        let position = garages.garages[0].position;
        let slot = ParkedRide {
            index: 1,
            initial: 1,
            position,
            garage: Some(0),
        };
        assert_eq!(slot.distance(position, &garages), None);
        garages.garages[0].door.open_fraction = 1.;
        assert_eq!(slot.distance(position, &garages), Some(0.));
        assert_eq!(slot.distance(position + Vec3::Y * 5., &garages), None);
        assert_eq!(slot.distance(position + Vec3::X * 13., &garages), None);
        garages.garages[0].door.locked = true;
        assert_eq!(slot.distance(position, &garages), None);
    }
}
