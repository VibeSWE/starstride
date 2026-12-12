//! Ramp contact in the same local coordinates as the exported track meshes.
use crate::config::RampSpec;
use bevy::prelude::*;

/// Authored takeoff plane. Elevated island decks have their own terrain
/// surface. The flat circuit decks need their wedge surface supplied here.
#[derive(Clone, Copy, Debug)]
pub struct Takeoff {
    forward: Vec2,
    width: f32,
    lip: f32,
    rise: f32,
}

impl Takeoff {
    pub fn for_ramp(ramp: &RampSpec, circuit: bool) -> Option<Self> {
        let approach = ramp.takeoff?;
        let forward = Vec2::from_array(approach.forward).try_normalize()?;
        let [x, y, z] = ramp.size;
        Some(Self {
            forward,
            width: if forward.x.abs() > forward.y.abs() {
                z
            } else {
                x
            },
            lip: approach.lip,
            rise: if circuit { y } else { 0. },
        })
    }

    pub fn surface(&self, offset: Vec3) -> Option<(f32, Vec3)> {
        let s = offset.xz().dot(self.forward);
        if self.rise <= 0.0
            || self.lip <= 0.0
            || s.abs() > self.lip + 1e-5
            || offset.xz().dot(self.forward.perp()).abs() > self.width * 0.5
        {
            return None;
        }
        // Match the chamfered low lip of MeshBuilder.add_wedge_ramp.
        let low = (self.rise * 0.14).min(0.28);
        let slope = (self.rise - low) / (self.lip * 2.0);
        let h = low + (s + self.lip) * slope - self.rise * 0.5;
        let gradient = -slope * self.forward;
        Some((h, Vec3::new(gradient.x, 1.0, gradient.y).normalize()))
    }

    /// Sweep the lip in the direction of travel. Reversing across it or flying
    /// through its footprint must not throw the racer back into the air.
    pub fn crossed(&self, from: Vec3, to: Vec3) -> bool {
        let a = from.xz().dot(self.forward);
        let b = to.xz().dot(self.forward);
        if !(a < self.lip && b >= self.lip) {
            return false;
        }
        let p = from.lerp(to, (self.lip - a) / (b - a));
        p.xz().dot(self.forward.perp()).abs() <= self.width * 0.5
            && p.y >= self.rise * 0.5 - 0.6
            && p.y <= self.rise * 0.5 + 4.5
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;
    use crate::mechanics::{circuit::Circuit, wall_collision::WorldCollisionMap};
    #[test]
    fn every_circuit_ramp_climbs_then_launches_forward_at_its_edge() {
        let data = GameData::load_embedded();
        for track in data.tracks.iter().filter(|t| !t.mode.is_open_world()) {
            let road = Circuit::build(track, &mut WorldCollisionMap::default());
            for ramp in &track.ramps {
                let takeoff = Takeoff::for_ramp(ramp, true).unwrap();
                let tangent = road
                    .project(Vec3::from_array(ramp.position).xz())
                    .unwrap()
                    .forward;
                assert!(
                    tangent.dot(takeoff.forward) > 0.5,
                    "wrong way on {}",
                    track.id
                );
                let f = Vec3::new(takeoff.forward.x, 0., takeoff.forward.y);
                let lip = f * takeoff.lip;
                let low = takeoff.surface(-lip).unwrap();
                let high = takeoff.surface(lip).unwrap();
                assert!(low.0 < 0. && high.0 > 0. && low.1.dot(f) < 0.);
                assert!((high.0 - ramp.size[1] * 0.5).abs() < 1e-4);
                let rider = lip + Vec3::Y * (high.0 + 1.1);
                assert!(takeoff.crossed(rider - f, rider + f));
                assert!(!takeoff.crossed(rider + f, rider - f));
                assert!(!takeoff.crossed(-lip - f, -lip + f));
                assert!(!takeoff.crossed(rider - f + Vec3::Y * 6., rider + f + Vec3::Y * 6.));
                let outside = rider + f.cross(Vec3::Y) * (takeoff.width * 0.5 + 0.1);
                assert!(!takeoff.crossed(outside - f, outside + f));
            }
        }
    }
}
