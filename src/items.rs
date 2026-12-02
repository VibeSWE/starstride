use crate::config::{CharacterSpec, MachineSpec, PatchStat, StatPatchSpec};
use bevy::prelude::Component;

#[derive(Component, Default, Debug, Clone)]
pub struct CollectedPatches {
    pub count: u32,
    pub top_speed: f32,
    pub boost: f32,
    pub charge: f32,
    pub glide: f32,
    pub turn: f32,
    pub weight: f32,
    pub offense: f32,
    pub defense: f32,
    pub max_hp: f32,
    pub ability: Option<String>,
}

impl CollectedPatches {
    pub fn collect(&mut self, patch: &StatPatchSpec) {
        use PatchStat::*;
        let delta = patch.delta;
        match patch.stat {
            MaxSpeed => self.top_speed += delta,
            BoostImpulse => self.boost += delta,
            ChargeRate => self.charge += delta,
            GlideLift => self.glide += delta,
            TurnRate => self.turn += delta,
            Weight => self.weight += delta,
            Offense => self.offense += delta,
            Defense => self.defense += delta,
            MaxHp => self.max_hp += delta,
            All => {
                // One tier of each stat, expressed in its native units.
                self.top_speed += delta * 2.0;
                self.boost += delta * 1.5;
                self.charge += delta * 0.06;
                self.glide += delta * 0.8;
                self.turn += delta * 0.12;
                self.weight += delta * 0.1;
                self.offense += delta;
                self.defense += delta;
                self.max_hp += delta * 5.0;
            }
        }
        self.count = self.count.saturating_add(1);
    }
}

pub fn effective_machine_spec(
    base: &MachineSpec,
    character: &CharacterSpec,
    patches: &CollectedPatches,
) -> MachineSpec {
    let m = &character.stat_modifiers;
    let mut spec = base.clone();
    fn safe(value: f32, min: f32, max: f32) -> f32 {
        if value.is_finite() {
            value.clamp(min, max)
        } else {
            min
        }
    }
    spec.max_speed = safe(base.max_speed * m.speed_mult + patches.top_speed, 1., 300.);
    spec.cruise_speed = safe(base.cruise_speed * m.speed_mult, 1., spec.max_speed);
    spec.boost_impulse = safe(base.boost_impulse * m.boost_mult + patches.boost, 0., 150.);
    spec.charge_rate = safe(base.charge_rate * m.charge_mult + patches.charge, 0.05, 10.);
    spec.glide_lift = safe(base.glide_lift * m.glide_mult + patches.glide, 0., 80.);
    spec.turn_rate = safe(base.turn_rate * m.turn_mult + patches.turn, 0.1, 15.);
    spec.drift_turn_rate = safe(base.drift_turn_rate * m.turn_mult + patches.turn, 0.1, 20.);
    spec.weight = safe(base.weight * m.weight_mult + patches.weight, 0.1, 20.);
    spec.hover_height = safe(base.hover_height, 0.1, 10.);
    spec.gravity = safe(base.gravity, 1., 150.);
    spec.acceleration = safe(base.acceleration, 0.1, 200.);
    spec.brake_deceleration = safe(base.brake_deceleration, 0.1, 200.);
    spec
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        config::GameData,
        physics::{HoverKinematics, RiderInput},
    };
    use bevy::prelude::Vec3;

    #[test]
    fn rider_and_pickups_change_boost_ceiling_and_flight() {
        let data = GameData::load_embedded();
        let base = data.active_machine();
        let rider = data.character_by_id("nimba").unwrap();
        let mut patches = CollectedPatches::default();
        let before = effective_machine_spec(base, rider, &patches);
        assert_eq!(
            before.glide_lift,
            base.glide_lift * rider.stat_modifiers.glide_mult
        );
        for id in ["top_speed", "glide"] {
            patches.collect(data.patch_by_id(id).unwrap());
        }
        let after = effective_machine_spec(base, rider, &patches);
        let simulate = |spec: &MachineSpec| {
            let mut kin = HoverKinematics::at_spawn(Vec3::Y * 10., 0.);
            kin.apply_boost_pad(999., spec.max_speed);
            kin.launch_ramp(10.);
            kin.step(
                RiderInput {
                    pitch: 1.,
                    ..Default::default()
                },
                spec,
                0.,
                0.05,
            );
            kin
        };
        let (a, b) = (simulate(&before), simulate(&after));
        assert!(b.forward_speed > a.forward_speed && b.vertical_velocity > a.vertical_velocity);
    }

    #[test]
    fn all_and_curse_cancel_each_tier() {
        let data = GameData::load_embedded();
        let mut patches = CollectedPatches::default();
        patches.collect(data.patch_by_id("all_up").unwrap());
        assert!(patches.defense > 0. && patches.max_hp > 0. && patches.offense > 0.);
        let spec = |p| effective_machine_spec(data.active_machine(), data.active_character(), p);
        let before = spec(&patches);
        patches.collect(data.patch_by_id("curse_down").unwrap());
        let after =
            effective_machine_spec(data.active_machine(), data.active_character(), &patches);
        assert!(after.turn_rate < before.turn_rate && after.max_speed < before.max_speed);
        assert_eq!(after.max_speed, data.active_machine().max_speed);
        assert_eq!(
            (patches.count, patches.defense, patches.max_hp),
            (2, 0., 0.)
        );
    }

    #[test]
    fn extreme_modifiers_keep_kinematics_finite() {
        let data = GameData::load_embedded();
        let mut base = data.active_machine().clone();
        base.hover_height = f32::NAN;
        let spec = effective_machine_spec(
            &base,
            data.active_character(),
            &CollectedPatches {
                top_speed: -1000.,
                glide: f32::NAN,
                ..Default::default()
            },
        );
        assert!(
            spec.hover_height > 0. && spec.max_speed >= spec.cruise_speed && spec.cruise_speed > 0.
        );
        let mut kin = HoverKinematics::at_spawn(Vec3::Y * 5., 0.);
        kin.launch_ramp(3.);
        kin.step(RiderInput::default(), &spec, 0., 0.05);
        assert!(kin.position.is_finite());
    }
}
