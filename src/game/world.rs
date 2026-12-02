use avian3d::prelude::*;
use bevy::prelude::*;

use super::{model, racer::PlayerRacer};
use crate::{
    config::{GameData, LootTable, SpawnCategory, TrackMode},
    items::CollectedPatches,
    mechanics::{
        abilities::{AbilityRuntime, pull_pickup_toward_rider},
        city_trial::CityTrialMatch,
        combat::QuickSpinState,
        juice::{AudioCue, AudioCueQueue},
        racing::RaceProgress,
        rails::RailNetwork,
        terrain::{SurfaceKind, TerrainField},
    },
    physics::HoverKinematics,
};

pub struct WorldPlugin;

impl Plugin for WorldPlugin {
    fn build(&self, app: &mut App) {
        app.insert_resource(TerrainField::flat(SurfaceKind::Road))
            .insert_resource(RailNetwork::default())
            .insert_resource(CityTrialMatch::default())
            .insert_resource(AudioCueQueue::default())
            .add_systems(Startup, |mut commands: Commands| {
                commands.spawn((
                    DirectionalLight {
                        illuminance: 16000.,
                        shadow_maps_enabled: true,
                        ..default()
                    },
                    Transform::from_xyz(40., 65., 35.).looking_at(Vec3::ZERO, Vec3::Y),
                ));
            })
            .add_systems(Update, flush_audio_cues);
    }
}

#[derive(Component)]
pub struct TrackScoped;

#[derive(Component)]
pub struct BoostPad {
    pub half_extents: Vec3,
    pub impulse: f32,
}

#[derive(Component)]
pub struct LaunchRamp {
    pub half_extents: Vec3,
    pub launch_velocity: f32,
}

#[derive(Component)]
pub(super) struct Pickup {
    category: SpawnCategory,
    index: usize,
    origin: Vec3,
    cooldown: f32,
    loot_seed: usize,
}

#[allow(clippy::too_many_arguments)]
pub(super) fn switch_map(
    mut commands: Commands,
    data: Res<GameData>,
    server: Res<AssetServer>,
    mut terrain: ResMut<TerrainField>,
    mut rails: ResMut<RailNetwork>,
    mut city_trial: ResMut<CityTrialMatch>,
    mut race_progress: Query<&mut RaceProgress, With<PlayerRacer>>,
    old: Query<Entity, With<TrackScoped>>,
    mut previous: Local<Option<usize>>,
) {
    if *previous == Some(data.active_track_index) {
        return;
    }
    *previous = Some(data.active_track_index);
    for entity in &old {
        commands.entity(entity).despawn();
    }
    let track = data.active_track();
    let [r, g, b] = track.sky_color;
    commands.insert_resource(ClearColor(Color::srgb(r, g, b)));

    *terrain = match track.mode {
        TrackMode::CityTrial => TerrainField::grand_island(),
        TrackMode::AirRide => TerrainField::flat(SurfaceKind::Road),
    };
    *rails = RailNetwork::from_specs(&track.rails);

    *city_trial = CityTrialMatch::default();
    if track.mode == TrackMode::CityTrial {
        city_trial.start_round();
    }
    if let Ok(mut progress) = race_progress.single_mut() {
        *progress = RaceProgress::for_track(track);
    }

    let width = track.arena_radius.max(132.) * 2.;
    commands.spawn((
        TrackScoped,
        model(
            &server,
            &track.model,
            Vec3::new(width, 0.1, width),
            track.ground_color,
        ),
    ));
    commands.spawn((
        TrackScoped,
        RigidBody::Static,
        Collider::half_space(Vec3::Y),
    ));
    for pad in &track.boost_pads {
        commands.spawn((
            TrackScoped,
            Transform::from_translation(pad.position.into()),
            BoostPad {
                half_extents: Vec3::from_array(pad.size) * 0.5,
                impulse: pad.impulse,
            },
        ));
    }
    for ramp in &track.ramps {
        commands.spawn((
            TrackScoped,
            Transform::from_translation(ramp.position.into()),
            LaunchRamp {
                half_extents: Vec3::from_array(ramp.size) * 0.5,
                launch_velocity: ramp.launch_velocity,
            },
        ));
    }
    for (slot, spawn) in track.item_spawns.iter().enumerate() {
        let seed = slot + data.active_track_index;
        let (index, path, color) = match spawn.category {
            SpawnCategory::Patch => {
                let i = seed % data.items.stat_patches.len();
                let v = &data.items.stat_patches[i];
                (i, &v.model, v.color)
            }
            SpawnCategory::Box => {
                let i = seed % data.items.boxes.len();
                let v = &data.items.boxes[i];
                (i, &v.model, v.color)
            }
            SpawnCategory::Ability => {
                let i = seed % data.items.abilities.len();
                let v = &data.items.abilities[i];
                (i, &v.model, v.color)
            }
            SpawnCategory::MachinePad => {
                let i = seed % data.machines.len();
                let v = &data.machines[i];
                (i, &v.model, v.primary_color)
            }
        };
        let origin = Vec3::from_array(spawn.position);
        commands.spawn((
            TrackScoped,
            model(&server, path, Vec3::splat(1.), color),
            Transform::from_translation(origin),
            Pickup {
                origin,
                category: spawn.category,
                index,
                cooldown: 0.,
                loot_seed: seed,
            },
        ));
    }
}

#[allow(clippy::type_complexity)]
pub(super) fn update_pickups(
    time: Res<Time>,
    mut data: ResMut<GameData>,
    city_trial: Option<Res<CityTrialMatch>>,
    mut audio_queue: Option<ResMut<AudioCueQueue>>,
    mut rider: Single<
        (
            &HoverKinematics,
            &mut CollectedPatches,
            Option<&QuickSpinState>,
            Option<&AbilityRuntime>,
        ),
        With<PlayerRacer>,
    >,
    mut pickups: Query<(&mut Pickup, &mut Transform, &mut Visibility)>,
) {
    let spin_reach = rider
        .2
        .map_or(0.0, |spin| spin.current_attack_radius())
        .max(3.0);
    let magnet_radius = rider.3.map_or(0.0, |rt| rt.magnet_pull_radius);
    let dt = time.delta_secs();

    for (mut pickup, mut transform, mut visibility) in &mut pickups {
        pickup.cooldown = (pickup.cooldown - dt).max(0.);
        if pickup.cooldown > 0. {
            continue;
        }
        *visibility = Visibility::Inherited;
        let phase = time.elapsed_secs() + pickup.index as f32;
        if magnet_radius > 0.0 && pickup.category != SpawnCategory::MachinePad {
            let pulled = pull_pickup_toward_rider(
                rider.0.position,
                transform.translation,
                magnet_radius,
                dt,
            );
            transform.translation = pulled;
        } else {
            transform.translation.x = pickup.origin.x;
            transform.translation.z = pickup.origin.z;
            transform.translation.y = pickup.origin.y + phase.sin() * 0.22;
        }
        transform.rotation = Quat::from_rotation_y(phase * 0.7);
        let check_pos = if magnet_radius > 0.0 && pickup.category != SpawnCategory::MachinePad {
            transform.translation
        } else {
            pickup.origin
        };
        let collect_radius = if pickup.category == SpawnCategory::Box {
            spin_reach
        } else {
            3.0
        };
        if rider.0.position.distance_squared(check_pos) > collect_radius * collect_radius {
            continue;
        }
        let items = &data.items;
        let cue = match pickup.category {
            SpawnCategory::Patch => {
                let patch = &items.stat_patches[pickup.index];
                rider.1.collect(patch);
                if patch.delta < 0.0 {
                    AudioCue::CursePatch
                } else {
                    AudioCue::PatchPickup
                }
            }
            SpawnCategory::Ability => {
                rider.1.ability = Some(items.abilities[pickup.index].id.clone());
                AudioCue::AbilityPickup
            }
            SpawnCategory::Box => {
                let default_box = &items.boxes[pickup.index];
                let box_id = city_trial.as_deref().map_or(default_box.id.as_str(), |m| {
                    m.resolve_box_id(&default_box.id)
                });
                let cache = data.box_by_id(box_id).unwrap_or(default_box);
                let drop_count = cache.drop_count;
                let loot_table = cache.loot_table;
                for drop in 0..drop_count {
                    let seed = pickup.loot_seed.wrapping_add(drop);
                    let ability = match loot_table {
                        LootTable::StatPatch => false,
                        LootTable::Jackpot => drop == 0,
                        LootTable::ActiveItem | LootTable::Ability => true,
                    };
                    if ability {
                        rider.1.ability =
                            Some(items.abilities[seed % items.abilities.len()].id.clone());
                    } else {
                        rider
                            .1
                            .collect(&items.stat_patches[seed % items.stat_patches.len()]);
                    }
                }
                pickup.loot_seed = pickup.loot_seed.wrapping_add(drop_count);
                AudioCue::BoxBreak
            }
            SpawnCategory::MachinePad => {
                if data.active_track().mode != TrackMode::CityTrial {
                    continue;
                }
                data.active_machine_index = pickup.index;
                AudioCue::MachineSwap
            }
        };
        if let Some(q) = audio_queue.as_deref_mut() {
            q.push(cue);
        }
        transform.translation = pickup.origin;
        pickup.cooldown = 8.;
        *visibility = Visibility::Hidden;
    }
}

fn flush_audio_cues(
    mut commands: Commands,
    server: Res<AssetServer>,
    mut queue: ResMut<AudioCueQueue>,
) {
    for cue in queue.drain() {
        commands.spawn((
            AudioPlayer::new(server.load(cue.asset_path())),
            PlaybackSettings::DESPAWN,
        ));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn city_pickups_award_loot_once_then_respawn() {
        let mut app = App::new();
        let mut data = GameData::load_embedded();
        data.active_track_index = data
            .tracks
            .iter()
            .position(|v| v.mode == TrackMode::CityTrial)
            .unwrap();
        let expected_ability = data.items.abilities[1].id.clone();
        let expected_count = 1 + data.items.boxes[0].drop_count as u32;
        app.insert_resource(data)
            .insert_resource(Time::<()>::default())
            .add_systems(Update, update_pickups);
        let racer = app
            .world_mut()
            .spawn((
                PlayerRacer,
                HoverKinematics::at_spawn(Vec3::ZERO, 0.),
                CollectedPatches::default(),
            ))
            .id();
        let mut entities = Vec::new();
        for (category, index) in [
            (SpawnCategory::Patch, 0),
            (SpawnCategory::Box, 0),
            (SpawnCategory::Ability, 1),
            (SpawnCategory::MachinePad, 2),
        ] {
            entities.push(
                app.world_mut()
                    .spawn((
                        Pickup {
                            category,
                            index,
                            origin: Vec3::ZERO,
                            cooldown: 0.,
                            loot_seed: 0,
                        },
                        Transform::default(),
                        Visibility::Inherited,
                    ))
                    .id(),
            );
        }
        app.update();
        app.update();
        let loadout = app.world().get::<CollectedPatches>(racer).unwrap();
        assert_eq!(loadout.count, expected_count);
        assert_eq!(loadout.ability.as_ref(), Some(&expected_ability));
        assert_eq!(app.world().resource::<GameData>().active_machine_index, 2);
        for entity in &entities {
            assert_eq!(
                app.world().get::<Visibility>(*entity),
                Some(&Visibility::Hidden)
            );
        }
        app.world_mut()
            .get_mut::<HoverKinematics>(racer)
            .unwrap()
            .position = Vec3::Y * 10.;
        app.world_mut()
            .resource_mut::<Time>()
            .advance_by(Duration::from_secs(8));
        app.update();
        for entity in entities {
            assert_eq!(
                app.world().get::<Visibility>(entity),
                Some(&Visibility::Inherited)
            );
        }
        assert_eq!(
            app.world().get::<CollectedPatches>(racer).unwrap().count,
            expected_count
        );
    }
}
