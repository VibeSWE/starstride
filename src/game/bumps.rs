//! Player and rival pairs share the same hull separation and knockback.
//! Process all four machines together after their regular movement sweeps.
use bevy::{ecs::query::QueryData, prelude::*};

use super::{
    driving::{DrivePose, Driving},
    racer::{PLAYER_COLLISION_RADIUS, RacerControlSnapshot},
    rivals::{AiRival, BUMP_COOLDOWN, BUMP_RADIUS, RIVAL_COUNT, RIVAL_WALL_RADIUS},
};
use crate::{
    config::GameData,
    mechanics::{
        combat::{
            CollisionParticipant, HullContact, KNOCKBACK_DAMPING, MAX_KNOCKBACK, QuickSpinState,
            resolve_racer_collision, spin_hits,
        },
        drift::DriftPhysicsState,
        juice::{AudioCue, AudioCueQueue},
        rails::RailGrindState,
        wall_collision::{DynamicSolidVolumes, WorldCollisionMap, depenetrate_swept},
    },
    physics::HoverKinematics,
    world_interact::cannons::CannonFlightState,
};

#[derive(Default, Component)]
pub(super) struct BumpMotion {
    push: Vec2,
    cooldown: [f32; RIVAL_COUNT + 1],
}

impl BumpMotion {
    pub fn bank(&self, kin: &HoverKinematics) -> f32 {
        (self.push.dot(kin.forward_xz().xz().perp()) * 0.038).clamp(-0.33, 0.33)
    }
}

#[derive(QueryData)]
#[query_data(mutable)]
pub(super) struct Bumper {
    kin: &'static mut HoverKinematics,
    drift: &'static mut DriftPhysicsState,
    pose: &'static mut DrivePose,
    motion: &'static mut BumpMotion,
    rival: Option<&'static AiRival>,
    feedback: Option<&'static mut RacerControlSnapshot>,
    spin: Option<&'static QuickSpinState>,
    rail: Option<&'static RailGrindState>,
    cannon: Option<&'static CannonFlightState>,
}

impl BumperItem<'_, '_> {
    fn slot(&self) -> usize {
        self.rival.map_or(0, |r| r.slot + 1)
    }

    fn pinned(&self) -> bool {
        self.rail.is_some_and(RailGrindState::is_grinding)
            || self.cannon.is_some_and(CannonFlightState::is_controlling)
    }

    fn participant(&self, data: &GameData) -> CollisionParticipant {
        let v = self.drift.velocity_xz + self.motion.push;
        CollisionParticipant {
            position: self.kin.position,
            velocity: Vec3::new(v.x, 0., v.y),
            weight: self.rival.map_or_else(
                || data.active_machine().weight,
                |r| data.machines[r.machine_index].weight,
            ),
            offense: 0.,
            defense: 0.,
            is_spinning: self.spin.is_some_and(QuickSpinState::is_spinning),
        }
    }

    fn displace(&mut self, delta: Vec3, map: &WorldCollisionMap, extras: &DynamicSolidVolumes) {
        if self.pinned() || delta.length_squared() < 1e-10 {
            return;
        }
        let before = self.kin.position;
        self.kin.position += delta;
        let radius = if self.rival.is_some() {
            RIVAL_WALL_RADIUS
        } else {
            PLAYER_COLLISION_RADIUS
        };
        depenetrate_swept(&mut self.kin.position, before, map, &extras.volumes, radius);
        // Preserve slope, spin and landing rotation calculated by the driver.
        self.pose.current.translation = self.kin.position;
    }

    fn bounce(&mut self, impulse: Vec3, hit_by_spin: bool, other: usize) {
        self.motion.cooldown[other] = BUMP_COOLDOWN;
        let strength = (impulse.length() / 26.).min(1.);
        if let Some(ctrl) = &mut self.feedback {
            let right = self.kin.forward_xz().cross(Vec3::Y);
            ctrl.note_impact(-impulse.dot(right).signum(), strength);
        }
        if self.pinned() {
            return;
        }
        let scale = if hit_by_spin { 1. } else { 0.62 };
        self.motion.push =
            (self.motion.push + impulse.xz() * scale).clamp_length_max(MAX_KNOCKBACK);
        let retain = if hit_by_spin {
            0.4
        } else {
            1. - 0.19 * strength
        };
        self.kin.forward_speed *= retain;
        self.drift.velocity_xz *= retain;
        if hit_by_spin {
            self.kin.vertical_velocity = self.kin.vertical_velocity.max(impulse.y);
            self.kin.grounded = false;
        }
    }
}

pub(super) fn resolve_contacts(
    time: Res<Time<Driving>>,
    data: Res<GameData>,
    map: Res<WorldCollisionMap>,
    extras: Res<DynamicSolidVolumes>,
    mut audio: ResMut<AudioCueQueue>,
    mut racers: Query<Bumper>,
) {
    let dt = time.delta_secs();
    let decay = (-KNOCKBACK_DAMPING * dt).exp();
    for mut body in &mut racers {
        for cd in &mut body.motion.cooldown {
            *cd = (*cd - dt).max(0.);
        }
        let push = body.motion.push;
        if push.length_squared() > 1e-4 {
            body.displace(Vec3::new(push.x, 0., push.y) * dt, &map, &extras);
            body.motion.push *= decay;
        } else {
            body.motion.push = Vec2::ZERO;
        }
    }
    let mut pairs = racers.iter_combinations_mut::<2>();
    while let Some([mut left, mut right]) = pairs.fetch_next() {
        let a = left.participant(&data);
        let b = right.participant(&data);
        let spin_a = left
            .spin
            .is_some_and(|s| spin_hits(s, a.position, b.position));
        let spin_b = right
            .spin
            .is_some_and(|s| spin_hits(s, b.position, a.position));
        if let Some(hit) = HullContact::between(&a, &b, BUMP_RADIUS) {
            // If one machine is pinned against a wall, give its unused
            // share of the separation to the free side of the pair.
            let n = hit.normal;
            left.displace(-n * (hit.depth * hit.share_a), &map, &extras);
            let moved = (a.position - left.kin.position).dot(n);
            right.displace(n * (hit.depth - moved).max(0.), &map, &extras);
            let remaining = hit.depth - moved - (right.kin.position - b.position).dot(n);
            if remaining > 0.001 {
                left.displace(-n * remaining, &map, &extras);
            }
        } else if !spin_a && !spin_b {
            continue;
        }
        let (i, j) = (left.slot(), right.slot());
        if left.motion.cooldown[j] > 0. || right.motion.cooldown[i] > 0. {
            continue;
        }
        let impulse = resolve_racer_collision(&a, &b);
        left.bounce(impulse.knockback_a, spin_b, j);
        right.bounce(impulse.knockback_b, spin_a, i);
        if i == 0 || j == 0 {
            audio.push(if spin_a || spin_b {
                AudioCue::QuickSpin
            } else {
                AudioCue::HardBonk
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mechanics::wall_collision::{ObstacleShape, WorldObstacle};
    use std::time::Duration;

    fn setup() -> App {
        let mut app = App::new();
        let mut time = Time::<Driving>::default();
        time.advance_by(Duration::from_millis(10));
        app.insert_resource(time)
            .insert_resource(GameData::load_embedded())
            .init_resource::<WorldCollisionMap>()
            .init_resource::<DynamicSolidVolumes>()
            .init_resource::<AudioCueQueue>()
            .add_systems(Update, resolve_contacts);
        app
    }

    fn body(app: &mut App, slot: usize, x: f32) -> Entity {
        let kin = HoverKinematics::at_spawn(Vec3::new(x, 1.1, 0.), 0.);
        let mut entity = app.world_mut().spawn((
            DrivePose::new(kin.transform()),
            kin,
            DriftPhysicsState::default(),
            BumpMotion::default(),
        ));
        if slot == 0 {
            entity.insert(RacerControlSnapshot::default());
        } else {
            entity.insert(AiRival {
                slot: slot - 1,
                character_index: 0,
                machine_index: 0,
                display_name: String::new(),
                machine_name: String::new(),
                roam_phase: 0.,
            });
        }
        entity.id()
    }

    fn position(app: &App, id: Entity) -> Vec3 {
        let p = app.world().get::<HoverKinematics>(id).unwrap().position;
        assert_eq!(
            app.world()
                .get::<DrivePose>(id)
                .unwrap()
                .current
                .translation,
            p
        );
        p
    }

    #[test]
    fn rival_pair_separates_without_playing_a_player_hit() {
        let mut app = setup();
        let a = body(&mut app, 1, 0.);
        let b = body(&mut app, 2, 1.);
        app.update();
        assert!(position(&app, a).distance(position(&app, b)) >= BUMP_RADIUS - 1e-4);
        assert!(app.world().resource::<AudioCueQueue>().is_empty());
        assert!(app.world().get::<BumpMotion>(a).unwrap().push.x < 0.);
        assert!(app.world().get::<BumpMotion>(b).unwrap().push.x > 0.);
    }

    #[test]
    fn wall_pinned_rider_stays_clear_and_sustained_contact_only_fires_once() {
        let mut app = setup();
        app.world_mut()
            .resource_mut::<WorldCollisionMap>()
            .add_obstacle(WorldObstacle {
                id: "test_wall".into(),
                shape: ObstacleShape::BoxAabb {
                    min: Vec3::new(-4., -2., -3.),
                    max: Vec3::new(0., 8., 3.),
                },
                bounciness: 0.3,
                wall_slide_grip: 0.4,
            });
        let p = body(&mut app, 0, PLAYER_COLLISION_RADIUS + 0.001);
        let r = body(&mut app, 1, PLAYER_COLLISION_RADIUS + 0.8);
        app.update();
        assert!(position(&app, p).x >= PLAYER_COLLISION_RADIUS - 1e-4);
        assert!(position(&app, p).distance(position(&app, r)) >= BUMP_RADIUS - 0.002);
        assert!(
            app.world()
                .get::<RacerControlSnapshot>(p)
                .unwrap()
                .impact
                .is_some()
        );
        for _ in 0..6 {
            app.world_mut()
                .get_mut::<HoverKinematics>(r)
                .unwrap()
                .position
                .x = PLAYER_COLLISION_RADIUS + 0.8;
            app.update();
            assert!(position(&app, p).x >= PLAYER_COLLISION_RADIUS - 1e-4);
        }
        assert_eq!(app.world().resource::<AudioCueQueue>().len(), 1);
    }
}
