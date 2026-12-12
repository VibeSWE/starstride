//! Circuit edge geometry, shared by the rider, rivals and chase camera.
//! Air Ride decks are closed polar ribbons. Free Run and City Trial have no ribbon.
use bevy::prelude::*;
use serde::Deserialize;

use crate::{
    config::{MachineSpec, TrackMode, TrackSpec},
    mechanics::flight::{FlightTuning, derive_flight_tuning},
    mechanics::wall_collision::{ObstacleShape, WorldCollisionMap, WorldObstacle},
    physics::HoverKinematics,
};

#[derive(Clone, Copy, Deserialize)]
struct CircuitSettings {
    half_width: f32,
    curb_width: f32,
    curb_height: f32,
    segment_radians: f32,
    restitution: f32,
    slide_grip: f32,
    neutral_lift_fraction: f32,
    sustained_scrape_drag: f32,
}

#[derive(Clone, Copy, Debug)]
struct Section {
    center: Vec2,
    right: Vec2,
}

/// Position on the road, with a tangent pointing in the direction of the race.
#[derive(Debug, Clone, Copy)]
pub struct RoadPoint {
    pub center: Vec2,
    pub forward: Vec2,
    pub distance: f32,
}

#[derive(Default, Resource)]
pub struct Circuit {
    sections: Vec<Section>,
    half_width: f32,
    neutral_lift_fraction: f32,
    sustained_scrape_drag: f32,
}

/// A short tap redirects momentum. Long slides should cost speed so
/// following the outside wall cannot steer a racer through an entire race
/// at full throttle. Leave the wall to regain normal acceleration at once.
#[derive(Default, Clone, Debug)]
pub struct CurbScrape {
    seconds: f32,
}

impl CurbScrape {
    pub fn apply(
        &mut self,
        course: &Circuit,
        kin: &mut HoverKinematics,
        velocity: &mut Vec2,
        scraping: bool,
        dt: f32,
    ) {
        if !kin.grounded || course.sustained_scrape_drag == 0. {
            self.seconds = 0.;
            return;
        }
        if !scraping {
            // Short gaps between adjacent curb segments are still one scrape.
            self.seconds = (self.seconds - dt * 2.).max(0.);
            return;
        }
        self.seconds = (self.seconds + dt).min(0.40);
        let amount = ((self.seconds - 0.12) / 0.28).clamp(0., 1.);
        let retain = (-course.sustained_scrape_drag * amount * dt).exp();
        kin.forward_speed *= retain;
        *velocity *= retain;
    }
}

impl Circuit {
    /// Mirror the ribbon frames in tools/generate_maps.py. Use the
    /// exact same anchors and width for the rendered curb and the swept walls.
    pub fn build(track: &TrackSpec, map: &mut WorldCollisionMap) -> Self {
        if track.mode != TrackMode::AirRide || track.checkpoints.len() < 3 {
            return Self::default();
        }
        let cfg: CircuitSettings =
            serde_json::from_str(include_str!("../../assets/data/circuit.json"))
                .expect("valid circuit geometry");
        let mut anchors: Vec<_> = std::iter::once(track.spawn)
            .chain(track.checkpoints.iter().map(|p| p.position))
            .chain(track.ramps.iter().map(|p| p.position))
            .chain(track.boost_pads.iter().map(|p| p.position))
            .map(|[x, _, z]| (z.atan2(x), x.hypot(z)))
            .collect();
        anchors.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.total_cmp(&b.1)));
        anchors.dedup();
        let mut line = Vec::new();
        for i in 0..anchors.len() {
            let (a, r) = anchors[i];
            let (b, s) = anchors[(i + 1) % anchors.len()];
            let arc = (b - a).rem_euclid(std::f32::consts::TAU);
            let steps = (arc / cfg.segment_radians).ceil().max(1.0) as usize;
            for j in 0..steps {
                let t = j as f32 / steps as f32;
                line.push(Vec2::from_angle(a + arc * t) * r.lerp(s, t));
            }
        }
        let yaw = track.spawn_yaw_deg.to_radians();
        let spawn = Vec3::from_array(track.spawn).xz();
        if spawn.perp().dot(Vec2::new(-yaw.sin(), -yaw.cos())) < 0.0 {
            line.reverse();
        }
        let n = line.len();
        let sections: Vec<_> = (0..n)
            .map(|i| {
                let chord = line[(i + 1) % n] - line[(i + n - 1) % n];
                Section {
                    center: line[i],
                    right: chord.normalize_or_zero().perp(),
                }
            })
            .collect();
        for side in [-1.0, 1.0] {
            let edge =
                |s: Section| s.center + s.right * side * (cfg.half_width + cfg.curb_width * 0.5);
            for i in 0..n {
                map.add_obstacle(WorldObstacle {
                    id: format!("curb_{side}_{i}"),
                    shape: ObstacleShape::WallSegment {
                        a_xz: edge(sections[i]),
                        b_xz: edge(sections[(i + 1) % n]),
                        half_thickness: cfg.curb_width * 0.5,
                        y_min: -0.2,
                        y_max: cfg.curb_height,
                    },
                    bounciness: cfg.restitution,
                    wall_slide_grip: cfg.slide_grip,
                });
            }
        }
        Self {
            sections,
            half_width: cfg.half_width,
            neutral_lift_fraction: cfg.neutral_lift_fraction.clamp(0., 1.),
            sustained_scrape_drag: cfg.sustained_scrape_drag.max(0.),
        }
    }

    /// Short arcs keep the next corner visible on small circuits. Pulling
    /// back deliberately opens the wings for the machine's full glide.
    /// Island flights retain their full range even with a neutral stick.
    pub fn flight_tuning(&self, spec: &MachineSpec, glide_bonus: f32, pitch: f32) -> FlightTuning {
        let mut tuning = derive_flight_tuning(spec, glide_bonus);
        if !self.sections.is_empty() {
            tuning.lift_cap_ratio *= self.neutral_lift_fraction.lerp(1., pitch.clamp(0., 1.));
        }
        tuning
    }

    /// Let a released stick carry a jump around a bend. Apply the same
    /// bounded steering as normal flight, and yield to deliberate input.
    pub fn glide_steer(&self, kin: &HoverKinematics, steer: f32, on_ramp: bool) -> f32 {
        if (kin.grounded && !on_ramp) || steer.abs() >= 0.18 || kin.forward_speed < 3. {
            return steer;
        }
        let pos = kin.position.xz();
        let Some(road) = self.look_ahead(pos, (kin.forward_speed * 0.58).clamp(10., 32.)) else {
            return steer;
        };
        let nose = kin.forward_xz().xz();
        let aim = (road.center - pos).normalize_or_zero();
        if nose.dot(aim) <= 0.0 || road.distance > self.half_width * 1.8 {
            return steer;
        }
        let correction = (nose.perp_dot(aim) * 3.65).clamp(-1., 1.);
        correction.lerp(steer, (steer.abs() / 0.18).clamp(0., 1.))
    }

    pub fn project(&self, pos: Vec2) -> Option<RoadPoint> {
        self.look_ahead(pos, 0.)
    }

    /// Follow actual road distance through the next curve. A straight line
    /// between distant gates can aim directly into the inside barrier.
    pub fn look_ahead(&self, pos: Vec2, advance: f32) -> Option<RoadPoint> {
        let mut best = None;
        let mut distance2 = f32::INFINITY;
        for (i, a) in self.sections.iter().enumerate() {
            let b = self.sections[(i + 1) % self.sections.len()];
            let chord = b.center - a.center;
            let t =
                ((pos - a.center).dot(chord) / chord.length_squared().max(1e-6)).clamp(0.0, 1.0);
            let center = a.center.lerp(b.center, t);
            let d2 = center.distance_squared(pos);
            if d2 < distance2 {
                distance2 = d2;
                best = Some((i, center, a.right.lerp(b.right, t)));
            }
        }
        let (i, mut center, mut right) = best?;
        let mut remaining = advance;
        for step in 1..=self.sections.len() {
            if remaining <= 0.0 {
                break;
            }
            let next = self.sections[(i + step) % self.sections.len()];
            let len = center.distance(next.center);
            let t = (remaining / len.max(1e-5)).min(1.);
            center = center.lerp(next.center, t);
            right = right.lerp(next.right, t);
            remaining -= len;
        }
        Some(RoadPoint {
            center,
            forward: -right.normalize_or_zero().perp(),
            distance: distance2.sqrt(),
        })
    }

    /// A glider can clear the guardrail and take a shortcut. A missed landing
    /// returns it to the nearest clear stretch with part of its speed, without
    /// moving the next checkpoint or counting an extra lap.
    pub fn recover_landing(&self, kin: &mut HoverKinematics, hover_height: f32) -> bool {
        if !kin.grounded {
            return false;
        }
        let Some(road) = self.project(kin.position.xz()) else {
            return false;
        };
        if road.distance < self.half_width {
            return false;
        }
        kin.position = Vec3::new(road.center.x, hover_height, road.center.y);
        kin.yaw = (-road.forward.x).atan2(-road.forward.y);
        kin.forward_speed *= 0.55;
        kin.vertical_velocity = 0.0;
        kin.roll = 0.0;
        kin.pitch = 0.0;
        kin.boost_flash = 0.0;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;
    use crate::mechanics::wall_collision::resolve_wall_collisions_swept;

    #[test]
    fn taps_are_free_but_riding_the_curb_loses_momentum_until_you_peel_off() {
        let data = GameData::load_embedded();
        let circuit = Circuit::build(data.active_track(), &mut WorldCollisionMap::default());
        let mut k = HoverKinematics::at_spawn(Vec3::ZERO, 0.);
        let mut v = Vec2::NEG_Y * 40.;
        k.forward_speed = 40.;
        let mut scrape = CurbScrape::default();
        for _ in 0..10 {
            scrape.apply(&circuit, &mut k, &mut v, true, 0.01);
        }
        assert_eq!(k.forward_speed, 40.);
        for _ in 0..55 {
            scrape.apply(&circuit, &mut k, &mut v, true, 0.01);
        }
        let slowed = k.forward_speed;
        assert!(slowed < 30. && slowed > 20.);
        assert_eq!(v, Vec2::NEG_Y * slowed);
        for _ in 0..25 {
            scrape.apply(&circuit, &mut k, &mut v, false, 0.01);
        }
        scrape.apply(&circuit, &mut k, &mut v, true, 0.01);
        assert_eq!(k.forward_speed, slowed);
    }

    #[test]
    fn pulling_back_extends_glide_without_shortening_island_flights() {
        let data = GameData::load_embedded();
        let circuit = Circuit::build(data.active_track(), &mut WorldCollisionMap::default());
        let island = Circuit::default();
        for spec in &data.machines {
            let full = derive_flight_tuning(spec, 0.);
            assert_eq!(island.flight_tuning(spec, 0., 0.), full);
            assert_eq!(circuit.flight_tuning(spec, 0., 1.), full);
            let level = circuit.flight_tuning(spec, 0., 0.).lift_cap_ratio;
            let half = circuit.flight_tuning(spec, 0., 0.5).lift_cap_ratio;
            assert!(level > 0. && level < half && half < full.lift_cap_ratio);
        }
    }

    #[test]
    fn circuits_enclose_both_sides_at_speed_but_leave_the_racing_line_clear() {
        for track in GameData::load_embedded().tracks {
            let mut map = WorldCollisionMap::default();
            let circuit = Circuit::build(&track, &mut map);
            if track.mode.is_open_world() {
                assert!(map.is_empty() && circuit.project(Vec2::ZERO).is_none());
                continue;
            }
            let spawn = Vec3::from_array(track.spawn);
            let k = HoverKinematics::at_spawn(spawn, track.spawn_yaw_deg.to_radians());
            assert!(
                circuit
                    .project(spawn.xz())
                    .unwrap()
                    .forward
                    .dot(k.forward_xz().xz())
                    > 0.9
            );
            for s in &circuit.sections {
                for side in [-1.0, 1.0] {
                    let start = Vec3::new(s.center.x, 1.4, s.center.y);
                    let normal = side * s.right;
                    let mut racer = HoverKinematics::at_spawn(start, 0.0);
                    let mut velocity = normal * 90.0;
                    racer.forward_speed = 90.0;
                    racer.position += Vec3::new(normal.x, 0.0, normal.y) * 16.0;
                    let hit = resolve_wall_collisions_swept(
                        &mut racer,
                        &mut velocity,
                        start,
                        &map,
                        1.35,
                        1.0,
                        0.05,
                    );
                    assert!(hit.is_some(), "{} {:?}", track.id, s);
                    let d = circuit.project(racer.position.xz()).unwrap().distance;
                    assert!(
                        (7.5..9.5).contains(&d),
                        "{} {d} at {s:?} finished {:?}",
                        track.id,
                        racer.position
                    );
                }
            }
        }
    }

    #[test]
    fn gliders_can_cross_the_edge_and_rejoin_after_missing_the_deck() {
        for t in GameData::load_embedded().tracks {
            let c = Circuit::build(&t, &mut WorldCollisionMap::default());
            let mut k = HoverKinematics::at_spawn(Vec3::new(110.0, 12.0, 4.0), 0.0);
            k.grounded = false;
            k.forward_speed = 40.0;
            assert!(!c.recover_landing(&mut k, 1.2));
            k.grounded = true;
            assert_eq!(c.recover_landing(&mut k, 1.2), !t.mode.is_open_world());
            if !t.mode.is_open_world() {
                let road = c.project(k.position.xz()).unwrap();
                assert!(road.distance < 0.01 && road.forward.dot(k.forward_xz().xz()) > 0.99);
                assert!(!c.recover_landing(&mut k, 1.2));
            }
        }
    }
}
