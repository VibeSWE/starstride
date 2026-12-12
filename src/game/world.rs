#[cfg(not(target_arch = "wasm32"))]
use avian3d::prelude::*;
use bevy::ecs::system::SystemParam;
use bevy::light::NotShadowCaster;
use bevy::prelude::*;

use super::{
    feel_vfx::{TurntablePadVisual, spawn_sky_rings_and_platforms},
    lighting::{Lighting, follow_sky},
    model,
    racer::{FollowCamera, PlayerRacer},
    schedule::StarstrideSet,
};
use crate::{
    config::{GameData, LootTable, SpawnCategory, TrackMode},
    items::CollectedPatches,
    mechanics::{
        abilities::{AbilityRuntime, pull_pickup_toward_rider},
        circuit::{Circuit, CurbScrape},
        city_trial::CityTrialMatch,
        combat::QuickSpinState,
        juice::{AudioCue, AudioCueQueue},
        launch::Takeoff,
        perf_cache::{HudUpdateThrottle, TerrainSampleCache, VisibilityCuller},
        racing::RaceProgress,
        rail_feel::RailSpatialIndex,
        rails::RailNetwork,
        terrain::{SurfaceKind, TerrainField},
        wall_collision::{
            GARAGE_DOOR_HALF_THICKNESS, GARAGE_DOOR_HALF_WIDTH, GARAGE_DOOR_HEIGHT,
            GARAGE_DOOR_LIFT, WorldCollisionMap,
        },
    },
    physics::HoverKinematics,
    world_interact::{
        cannons::CannonNetwork,
        destructibles::{DestructibleCatalog, WallMaterial},
        garages::GarageCatalog,
        geysers::AirCurrentField,
        mega_obstacles::{MEGA_ISLAND_TRACK_ID, build_collision_map_for_track},
        mega_terrain::MegaTerrainField,
        minimap::NavigationRadar,
        moving_platforms::MovingPlatformRegistry,
        sky_rings::SkyRingNetwork,
        streaming::ChunkStreamingState,
        switches::{BridgeKind, SwitchBridgeNetwork},
    },
};

pub struct WorldPlugin;

impl Plugin for WorldPlugin {
    fn build(&self, app: &mut App) {
        app.insert_resource(TerrainField::flat(SurfaceKind::Road))
            .insert_resource(MegaTerrainField)
            .insert_resource(RailNetwork::default())
            .init_resource::<RailSpatialIndex>()
            .init_resource::<Circuit>()
            .init_resource::<WorldCollisionMap>()
            .insert_resource(CityTrialMatch::default())
            .insert_resource(GarageCatalog::default())
            .insert_resource(CannonNetwork::default())
            .insert_resource(DestructibleCatalog::default())
            .insert_resource(SwitchBridgeNetwork::default())
            .insert_resource(SkyRingNetwork::default())
            .insert_resource(AirCurrentField::default())
            .insert_resource(MovingPlatformRegistry::default())
            .insert_resource(NavigationRadar::default())
            .insert_resource(ChunkStreamingState::default())
            .add_systems(Update, follow_sky.after(StarstrideSet::Camera))
            .add_systems(
                Update,
                sync_interactive_visuals.in_set(StarstrideSet::Feedback),
            );
    }
}

#[derive(Component)]
pub struct TrackScoped;

/// Identifies the actual course root among pickups, clouds and other track
/// entities. Once ModelFallback clears, either the course or its proxy is ready.
#[derive(Component)]
pub(super) struct CourseModel(pub usize);

#[derive(Component)]
pub struct GarageDoorVisual {
    pub garage_index: usize,
    pub base_y: f32,
}

#[derive(Component)]
pub struct DynamicBridgeVisual {
    pub bridge_index: usize,
}

#[derive(Component)]
pub struct DestructibleWallVisual {
    pub wall_index: usize,
}

#[derive(Component)]
pub struct BoostPad {
    pub half_extents: Vec3,
    pub impulse: f32,
}

#[derive(Component)]
pub struct LaunchRamp {
    pub half_extents: Vec3,
    pub launch_velocity: f32,
    pub takeoff: Option<Takeoff>,
}

/// Entry state is per racer. A long pad cannot re-fire on every physics tick.
#[derive(Default, Clone, Debug)]
pub(super) struct CourseContact {
    pad: Option<Entity>,
    ramp: Option<Entity>,
    pub curb: CurbScrape,
}

#[derive(SystemParam)]
pub(super) struct CourseSurfaces<'w, 's> {
    pads: Query<'w, 's, (Entity, &'static Transform, &'static BoostPad)>,
    ramps: Query<'w, 's, (Entity, &'static Transform, &'static LaunchRamp)>,
}

impl CourseSurfaces<'_, '_> {
    pub fn ramp_floor(&self, pos: Vec3, ground: &mut f32, normal: &mut Vec3) -> bool {
        let mut on_ramp = false;
        for (_, tf, ramp) in &self.ramps {
            if let Some((h, n)) = ramp.takeoff.and_then(|r| r.surface(pos - tf.translation))
                && tf.translation.y + h > *ground
            {
                *ground = tf.translation.y + h;
                *normal = n;
                on_ramp = true;
            }
        }
        on_ramp
    }

    /// Returns true only on the launch tick. The same contact rules apply to AI.
    pub fn cross(
        &self,
        kin: &mut HoverKinematics,
        prev: Vec3,
        contact: &mut CourseContact,
        max_speed: f32,
        multiplier: f32,
    ) -> bool {
        let mut pad_id = None;
        for (id, tf, pad) in &self.pads {
            let delta = (kin.position - tf.translation).abs();
            if kin.forward_speed > 0.01
                && delta.x <= pad.half_extents.x + 0.45
                && delta.z <= pad.half_extents.z + 0.45
                && delta.y <= 2.8
            {
                pad_id = Some(id);
                if contact.pad != pad_id {
                    kin.apply_boost_pad(pad.impulse * multiplier, max_speed);
                }
                break;
            }
        }
        contact.pad = pad_id;
        let mut ramp_id = None;
        if kin.grounded {
            for (id, tf, ramp) in &self.ramps {
                let delta = kin.position - tf.translation;
                let takeoff = match ramp.takeoff {
                    Some(plane) => plane.crossed(prev - tf.translation, delta),
                    None => {
                        delta.x.abs() <= ramp.half_extents.x + 1.0
                            && delta.z.abs() <= ramp.half_extents.z + 1.0
                            && delta.y.abs() <= 3.5
                    }
                };
                if takeoff {
                    ramp_id = Some(id);
                    if contact.ramp != ramp_id {
                        kin.launch_ramp(ramp.launch_velocity);
                    }
                    break;
                }
            }
        }
        let launched = ramp_id.is_some() && contact.ramp != ramp_id;
        contact.ramp = ramp_id;
        launched
    }
}

#[derive(Component)]
pub(super) struct Pickup {
    category: SpawnCategory,
    index: usize,
    origin: Vec3,
    cooldown: f32,
    loot_seed: usize,
}

#[derive(SystemParam)]
pub(super) struct MegaInteractResources<'w> {
    garages: ResMut<'w, GarageCatalog>,
    cannons: ResMut<'w, CannonNetwork>,
    destructibles: ResMut<'w, DestructibleCatalog>,
    switch_bridges: ResMut<'w, SwitchBridgeNetwork>,
    sky_rings: ResMut<'w, SkyRingNetwork>,
    air_currents: ResMut<'w, AirCurrentField>,
    moving_platforms: ResMut<'w, MovingPlatformRegistry>,
    radar: ResMut<'w, NavigationRadar>,
    streaming: ResMut<'w, ChunkStreamingState>,
}

#[derive(SystemParam)]
pub(super) struct TrackCacheParams<'w> {
    collision_map: ResMut<'w, WorldCollisionMap>,
    circuit: ResMut<'w, Circuit>,
    materials: ResMut<'w, Assets<StandardMaterial>>,
    dynamic_solids: ResMut<'w, crate::mechanics::wall_collision::DynamicSolidVolumes>,
    rail_spatial: ResMut<'w, RailSpatialIndex>,
    terrain_cache: ResMut<'w, TerrainSampleCache>,
    hud_throttle: ResMut<'w, HudUpdateThrottle>,
}

/// Machine index shown on a `MachinePad` pickup. Open-world tracks assign
/// machines sequentially (`pad_counter % len`) so consecutive pedestals show
/// every machine; circuits keep the seeded pick.
pub fn machine_pad_slot(
    open_world: bool,
    pad_counter: &mut usize,
    seed: usize,
    len: usize,
) -> usize {
    if len == 0 {
        return 0;
    }
    if open_world {
        let machine_slot = *pad_counter % len;
        *pad_counter += 1;
        machine_slot
    } else {
        seed % len
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn switch_map(
    touch: Option<Res<super::mobile::TouchInput>>,
    mut commands: Commands,
    data: Res<GameData>,
    server: Res<AssetServer>,
    mut terrain: ResMut<TerrainField>,
    mut rails: ResMut<RailNetwork>,
    mut city_trial: ResMut<CityTrialMatch>,
    mut interact: MegaInteractResources,
    mut caches: TrackCacheParams,
    mut camera_fog: Query<&mut DistanceFog, With<FollowCamera>>,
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

    let open_world = track.mode.is_open_world();
    *terrain = if open_world {
        TerrainField::grand_island()
    } else {
        TerrainField::flat(SurfaceKind::Road)
    };
    *rails = if open_world {
        RailNetwork::from_specs(&track.rails)
    } else {
        RailNetwork::from_circuit_curves(&track.rails)
    };
    // Every open-world track (City Trial *and* Free Run) shares the full
    // Mega Island collision map, whatever id the JSON gives it.
    *caches.collision_map = if open_world {
        build_collision_map_for_track(MEGA_ISLAND_TRACK_ID)
    } else {
        build_collision_map_for_track(&track.id)
    };
    caches.dynamic_solids.volumes.clear();
    *caches.circuit = Circuit::build(track, &mut caches.collision_map);
    info!(
        "{}: {} solid colliders loaded",
        track.id,
        caches.collision_map.len()
    );
    *caches.rail_spatial = RailSpatialIndex::from_network(&rails);
    caches.terrain_cache.clear();
    caches.hud_throttle.reset();
    let lighting = Lighting::for_track(&track.id);
    lighting.spawn(&mut commands, &server, &mut caches.materials);
    if let Ok(mut fog) = camera_fog.single_mut() {
        *fog = lighting.fog(touch.is_some());
    }

    // Only City Trial runs the timed round; Free Run stays idle and untimed,
    // so it can never reach a Stadium Finale.
    *city_trial = CityTrialMatch::default();
    if track.mode == TrackMode::CityTrial {
        city_trial.start_round();
    }
    if open_world {
        *interact.garages = GarageCatalog::mega_island_defaults();
        *interact.cannons = CannonNetwork::mega_island_defaults();
        *interact.destructibles = DestructibleCatalog::mega_island_defaults();
        *interact.switch_bridges = SwitchBridgeNetwork::mega_island_defaults();
        *interact.sky_rings = SkyRingNetwork::mega_island_defaults();
        *interact.air_currents = AirCurrentField::mega_island_defaults();
        *interact.moving_platforms = MovingPlatformRegistry::mega_island_defaults();
        *interact.radar = NavigationRadar::mega_island_defaults();
        *interact.streaming = ChunkStreamingState::default();
        spawn_mega_interactive_props(
            &mut commands,
            &server,
            &interact.garages,
            &interact.cannons,
            &interact.destructibles,
            &interact.switch_bridges,
            &interact.air_currents,
        );
        spawn_sky_rings_and_platforms(
            &mut commands,
            &server,
            &interact.sky_rings,
            &interact.moving_platforms,
        );
    } else {
        *interact.garages = GarageCatalog::default();
        *interact.cannons = CannonNetwork::default();
        *interact.destructibles = DestructibleCatalog::default();
        *interact.switch_bridges = SwitchBridgeNetwork::default();
        *interact.sky_rings = SkyRingNetwork::default();
        *interact.air_currents = AirCurrentField::default();
        *interact.moving_platforms = MovingPlatformRegistry::default();
        *interact.radar = NavigationRadar::default();
        *interact.streaming = ChunkStreamingState::default();
    }
    if let Ok(mut progress) = race_progress.single_mut() {
        *progress = RaceProgress::for_track(track);
    }

    let width = track.arena_radius.max(132.) * 2.;
    commands.spawn((
        TrackScoped,
        CourseModel(data.active_track_index),
        model(
            &server,
            &track.model,
            Vec3::new(width, 0.1, width),
            track.ground_color,
        ),
    ));
    #[cfg(not(target_arch = "wasm32"))]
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
                takeoff: Takeoff::for_ramp(ramp, track.mode == TrackMode::AirRide),
            },
        ));
    }
    // Open-world machine pedestals showcase machines in order (0, 1, 2 ...),
    // so the 8 Showroom Plaza pads always display all 8 distinct machines.
    let mut pad_counter = 0usize;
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
                let i = machine_pad_slot(open_world, &mut pad_counter, seed, data.machines.len());
                let v = &data.machines[i];
                (i, &v.model, v.primary_color)
            }
        };
        let origin = Vec3::from_array(spawn.position);
        commands.spawn((
            TrackScoped,
            NotShadowCaster,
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
    time: Res<Time<super::driving::Driving>>,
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
        let currently_vis = *visibility != Visibility::Hidden;
        if !VisibilityCuller::should_be_visible(
            rider.0.position,
            pickup.origin,
            currently_vis,
            220.0,
            30.0,
        ) {
            visibility.set_if_neq(Visibility::Hidden);
            continue;
        }
        visibility.set_if_neq(Visibility::Inherited);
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
                if !data.active_track().mode.is_open_world() {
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

fn spawn_mega_interactive_props(
    commands: &mut Commands,
    server: &AssetServer,
    garages: &GarageCatalog,
    cannons: &CannonNetwork,
    destructibles: &DestructibleCatalog,
    switch_bridges: &SwitchBridgeNetwork,
    air_currents: &AirCurrentField,
) {
    // Interactive garage doors, turntable showroom pads & emerald repair rings
    for (garage_index, garage) in garages.garages.iter().enumerate() {
        commands.spawn((
            TrackScoped,
            GarageDoorVisual {
                garage_index,
                base_y: garage.door_position.y,
            },
            // Same oriented slab the solid collider uses (`garage_door_solid`):
            // authored doorway position, yaw and width.
            model(
                server,
                "models/interact/garage_door.glb",
                Vec3::new(
                    GARAGE_DOOR_HALF_WIDTH * 2.0,
                    GARAGE_DOOR_HEIGHT,
                    GARAGE_DOOR_HALF_THICKNESS * 2.0,
                ),
                [0.24, 0.78, 0.92],
            ),
            Transform::from_translation(garage.door_position)
                .with_rotation(Quat::from_rotation_y(garage.door_yaw_rad))
                .with_scale(Vec3::new(
                    garage.door_width / (GARAGE_DOOR_HALF_WIDTH * 2.0),
                    1.0,
                    1.0,
                )),
        ));
        commands.spawn((
            TrackScoped,
            model(
                server,
                "models/interact/repair_ring.glb",
                Vec3::new(8.5, 2.2, 8.5),
                [0.18, 0.92, 0.56],
            ),
            Transform::from_translation(garage.position),
        ));
        for (bay_index, bay) in garage.bays.iter().enumerate() {
            commands.spawn((
                TrackScoped,
                TurntablePadVisual {
                    garage_index,
                    bay_index,
                },
                model(
                    server,
                    "models/interact/turntable_pad.glb",
                    Vec3::new(7.5, 0.45, 7.5),
                    [0.95, 0.82, 0.28],
                ),
                Transform::from_translation(garage.bay_world_position(bay)),
            ));
        }
    }

    // Star Launch Cannons aimed toward their target arcs
    for cannon in &cannons.cannons {
        let to_target = cannon.target_point - cannon.position;
        let yaw = (-to_target.x).atan2(-to_target.z);
        commands.spawn((
            TrackScoped,
            model(
                server,
                "models/interact/star_cannon.glb",
                Vec3::new(4.5, 5.5, 4.5),
                [0.95, 0.76, 0.24],
            ),
            Transform::from_translation(cannon.position).with_rotation(Quat::from_rotation_y(yaw)),
        ));
    }

    // Breakable secret-vault walls
    for (wall_index, wall) in destructibles.walls.iter().enumerate() {
        let asset = match wall.material {
            WallMaterial::CrackedCrystal | WallMaterial::CrackedIce => {
                "models/interact/cracked_crystal_wall.glb"
            }
            WallMaterial::CrackedBrick | WallMaterial::CrackedTimber => {
                "models/interact/cracked_brick_wall.glb"
            }
            WallMaterial::CrackedRock => "models/interact/cracked_rock_wall.glb",
        };
        commands.spawn((
            TrackScoped,
            DestructibleWallVisual { wall_index },
            model(server, asset, wall.half_extents * 2.0, [0.95, 0.52, 0.18]),
            Transform::from_translation(wall.position),
            Visibility::Inherited,
        ));
    }

    // Floor switches & dynamic energy/timber bridges
    for sw in &switch_bridges.switches {
        commands.spawn((
            TrackScoped,
            model(
                server,
                "models/interact/floor_switch.glb",
                Vec3::new(4.2, 0.55, 4.2),
                [1.0, 0.78, 0.2],
            ),
            Transform::from_translation(sw.position),
        ));
    }
    for (bridge_index, bridge) in switch_bridges.bridges.iter().enumerate() {
        let mid = (bridge.start + bridge.end) * 0.5;
        let span = bridge.end - bridge.start;
        let len = span.length().max(1.0);
        let yaw = (-span.x).atan2(-span.z);
        let (asset, base_len) = match bridge.kind {
            BridgeKind::HardLightEnergy => ("models/interact/energy_bridge.glb", 24.0),
            BridgeKind::TimberDrawbridge | BridgeKind::HydraulicGate => {
                ("models/interact/drawbridge_plank.glb", 22.0)
            }
        };
        commands.spawn((
            TrackScoped,
            DynamicBridgeVisual { bridge_index },
            model(
                server,
                asset,
                Vec3::new(bridge.width, 0.9, len),
                [0.2, 0.9, 1.0],
            ),
            Transform {
                translation: mid,
                rotation: Quat::from_rotation_y(yaw),
                scale: Vec3::new(1.0, 1.0, (len / base_len).clamp(0.4, 3.5)),
            },
            Visibility::Hidden,
        ));
    }

    // Geyser / thermal ground vents
    for zone in &air_currents.zones {
        if zone.kind.is_pulsing() {
            commands.spawn((
                TrackScoped,
                model(
                    server,
                    "models/interact/geyser_vent.glb",
                    Vec3::new(9.0, 2.2, 9.0),
                    [0.25, 0.88, 0.96],
                ),
                Transform::from_translation(zone.origin),
            ));
        }
    }
}

fn sync_interactive_visuals(
    garages: Res<GarageCatalog>,
    destructibles: Res<DestructibleCatalog>,
    switch_bridges: Res<SwitchBridgeNetwork>,
    mut doors: Query<(&GarageDoorVisual, &mut Transform)>,
    mut walls: Query<(&DestructibleWallVisual, &mut Visibility), Without<DynamicBridgeVisual>>,
    mut bridges: Query<(&DynamicBridgeVisual, &mut Visibility), Without<DestructibleWallVisual>>,
) {
    for (door_vis, mut tf) in &mut doors {
        if let Some(garage) = garages.garages.get(door_vis.garage_index) {
            let target_y = door_vis.base_y + garage.door.open_fraction * GARAGE_DOOR_LIFT;
            if (tf.translation.y - target_y).abs() > 1e-4 {
                tf.translation.y = target_y;
            }
        }
    }
    for (wall_vis, mut vis) in &mut walls {
        if let Some(wall) = destructibles.walls.get(wall_vis.wall_index) {
            let desired = if wall.broken {
                Visibility::Hidden
            } else {
                Visibility::Inherited
            };
            vis.set_if_neq(desired);
        }
    }
    for (bridge_vis, mut vis) in &mut bridges {
        if let Some(bridge) = switch_bridges.bridges.get(bridge_vis.bridge_index) {
            let desired = if bridge.deploy_fraction > 0.1 {
                Visibility::Inherited
            } else {
                Visibility::Hidden
            };
            vis.set_if_neq(desired);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn open_world_machine_pads_showcase_every_machine() {
        let data = GameData::load_embedded();
        let len = data.machines.len();
        for track in data.tracks.iter().filter(|t| t.mode.is_open_world()) {
            let mut counter = 0;
            let slots: Vec<usize> = track
                .item_spawns
                .iter()
                .enumerate()
                .filter(|(_, s)| s.category == SpawnCategory::MachinePad)
                .map(|(slot, _)| machine_pad_slot(true, &mut counter, slot + 3, len))
                .collect();
            for (n, slot) in slots.iter().enumerate() {
                assert_eq!(*slot, n % len, "{}", track.id);
            }
            if slots.len() >= len {
                let distinct: std::collections::HashSet<_> = slots[..len].iter().collect();
                assert_eq!(distinct.len(), len, "{}", track.id);
            }
        }
        let mut counter = 0;
        assert_eq!(machine_pad_slot(false, &mut counter, 13, 8), 5);
        assert_eq!(counter, 0);
        assert_eq!(machine_pad_slot(true, &mut counter, 0, 0), 0);
    }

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
            .insert_resource(Time::<crate::game::driving::Driving>::default())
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
            .resource_mut::<Time<crate::game::driving::Driving>>()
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
