//! Local sockets on the original GLBs and the movement of a rider on a seat.
use std::{collections::HashMap, sync::OnceLock};

use bevy::prelude::*;
use serde::Deserialize;

use super::{pose::PartDelta, secondary_motion::Spring1D};

#[derive(Clone, Copy, Deserialize)]
pub struct Sockets {
    seat: [f32; 3],
    /// Right nozzle centre. A zero x coordinate indicates a single outlet.
    pub exhaust: [f32; 3],
}

#[derive(Deserialize)]
struct Mounts {
    rider_scale: f32,
    machines: HashMap<String, Sockets>,
}

fn mounts() -> &'static Mounts {
    static MOUNTS: OnceLock<Mounts> = OnceLock::new();
    MOUNTS.get_or_init(|| {
        serde_json::from_str(include_str!("../../assets/data/rig_mounts.json"))
            .expect("valid ride sockets")
    })
}

impl Sockets {
    pub fn get(id: &str) -> Self {
        mounts().machines.get(id).copied().unwrap_or(Self {
            seat: [0., 0.35, 0.05],
            exhaust: [0., 0.18, 0.9],
        })
    }

    /// Keep the feet anchored while the deck pitches and banks. Inherit the
    /// mounting point's movement without passing nonuniform board scale into
    /// the character hierarchy (which would shear the rider during a turn).
    pub fn seated(&self, deck: Transform, rider: PartDelta) -> Transform {
        let mut lift = rider.offset;
        lift.x = lift.x.clamp(-0.11, 0.11);
        lift.y = lift.y.clamp(-0.045, 0.19);
        lift.z = lift.z.clamp(-0.12, 0.12);
        Transform {
            translation: deck.transform_point(Vec3::from_array(self.seat) + lift),
            rotation: (deck.rotation * rider.rotation_quat()).normalize(),
            scale: rider.scale_mult * mounts().rider_scale,
        }
    }
}

/// Secondary motion follows the controls with inertia, while a collision
/// displaces the shoulders and compresses the rider for a single bounce.
#[derive(Clone, Debug)]
pub struct FollowThrough {
    lean: Spring1D,
    recoil: Spring1D,
    squash: Spring1D,
}

impl Default for FollowThrough {
    fn default() -> Self {
        Self {
            lean: Spring1D::new(185., 20., 1.1),
            recoil: Spring1D::new(320., 18., 1.),
            squash: Spring1D::new(385., 21., 1.),
        }
    }
}

impl FollowThrough {
    pub fn impact(&mut self, side: f32, strength: f32) {
        self.recoil.impulse(-side * strength * 27.);
        self.squash.impulse(strength * 24.);
    }
    pub fn step(&mut self, steer: f32, dt: f32) -> (f32, f32, f32) {
        (
            self.lean.step(steer, dt),
            self.recoil.step(0., dt),
            self.squash.step(0., dt),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;

    #[test]
    fn all_machines_have_anchored_seats_through_bank_and_stretch() {
        for spec in &GameData::load_embedded().machines {
            let socket = mounts().machines[&spec.id];
            let deck = Transform::from_rotation(Quat::from_rotation_z(0.55))
                .with_scale(Vec3::new(1.1, 0.83, 1.26))
                .with_translation(Vec3::new(0.14, -0.22, 0.08));
            let rider = socket.seated(deck, PartDelta::IDENTITY);
            assert_eq!(rider.translation, deck.transform_point(socket.seat.into()));
            assert_eq!(rider.scale, Vec3::splat(mounts().rider_scale));
            assert!(socket.exhaust[2] > 0.6 && socket.seat[1] > 0.);
        }
    }

    #[test]
    fn left_and_right_impacts_mirror_and_recover() {
        let mut a = FollowThrough::default();
        let mut b = FollowThrough::default();
        a.impact(-1., 1.);
        b.impact(1., 1.);
        let (_, left, squash) = a.step(0., 0.065);
        let (_, right, squash_b) = b.step(0., 0.065);
        assert!(left > 0.2 && left == -right && squash > 0. && squash == squash_b);
        for _ in 0..120 {
            a.step(0., 1. / 60.);
        }
        assert!(a.recoil.value.abs() < 0.0001 && a.squash.value.abs() < 0.0001);
    }
}
