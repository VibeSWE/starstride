use bevy::prelude::*;

use crate::config::MachineSpec;

/// Normalized player control input for the one-button hover-racer feel.
#[derive(Debug, Clone, Copy, Default)]
pub struct RiderInput {
    /// Steering axis in `[-1.0, 1.0]` (`-1.0` = left, `+1.0` = right).
    pub steer: f32,
    /// Pitch axis in `[-1.0, 1.0]` used while airborne (`+1.0` = nose up / glide, `-1.0` = dive).
    pub pitch: f32,
    /// Single action button (Air Ride's "A" button): brake, carve tight drifts, and charge boost.
    pub action_held: bool,
    /// True on the frame the action button was released.
    pub action_just_released: bool,
}

/// Deterministic hover/charge/boost/glide simulation state for a machine.
#[derive(Component, Debug, Clone)]
pub struct HoverKinematics {
    pub position: Vec3,
    pub yaw: f32,
    pub pitch: f32,
    pub roll: f32,
    pub forward_speed: f32,
    pub vertical_velocity: f32,
    pub charge: f32,
    pub grounded: bool,
    pub boost_flash: f32,
}

impl HoverKinematics {
    pub fn at_spawn(spawn: Vec3, yaw_rad: f32) -> Self {
        Self {
            position: spawn,
            yaw: yaw_rad,
            pitch: 0.0,
            roll: 0.0,
            forward_speed: 0.0,
            vertical_velocity: 0.0,
            charge: 0.0,
            grounded: true,
            boost_flash: 0.0,
        }
    }

    pub fn forward_xz(&self) -> Vec3 {
        Vec3::new(-self.yaw.sin(), 0.0, -self.yaw.cos()).normalize_or_zero()
    }

    pub fn transform(&self) -> Transform {
        let rotation = Quat::from_euler(EulerRot::YXZ, self.yaw, self.pitch, self.roll);
        Transform::from_translation(self.position).with_rotation(rotation)
    }

    /// A steep downhill can drop by more than the usual 15 cm per tick.
    /// Stay supported within one step of a slope, never across a cliff edge.
    pub fn follow_slope(&mut self, floor: f32, normal: Vec3, hover_height: f32, dt: f32) {
        if !self.grounded || self.vertical_velocity > 0.0 {
            return;
        }
        let slope = (normal.dot(self.forward_xz()) / normal.y.max(0.3)).clamp(0., 1.5);
        let descent = self.forward_speed * dt * slope;
        let gap = self.position.y - floor - hover_height;
        if gap > 0.0 && gap <= 0.15 + descent {
            self.position.y = floor + hover_height;
        }
    }

    /// Advances the hover-racer state by `dt` seconds against a floor elevation `ground_y`.
    pub fn step(&mut self, input: RiderInput, spec: &MachineSpec, ground_y: f32, dt: f32) {
        self.step_with_flight(input, spec, ground_y, dt, None);
    }

    /// Advances the hover-racer state by `dt` seconds, optionally integrating finite-flight
    /// `(net_vertical_accel, airspeed_drag)` computed by `crate::mechanics::flight::step_finite_flight`.
    pub fn step_with_flight(
        &mut self,
        input: RiderInput,
        spec: &MachineSpec,
        ground_y: f32,
        dt: f32,
        finite_flight: Option<(f32, f32)>,
    ) {
        let dt = dt.clamp(0.0, 0.05);
        let steer = input.steer.clamp(-1.0, 1.0);
        let pitch_input = input.pitch.clamp(-1.0, 1.0);

        self.boost_flash = (self.boost_flash - dt * 2.5).max(0.0);

        // Steering: tighter carve while holding the charge/brake button.
        let active_turn_rate = if input.action_held && self.grounded {
            spec.drift_turn_rate
        } else if self.grounded {
            spec.turn_rate
        } else {
            crate::mechanics::flight::AirHandling::get().turn_rate(spec, self.forward_speed)
        };
        self.yaw -= steer * active_turn_rate * dt;

        // Visual banking angle for tactile arcade feedback.
        let target_roll = -steer * if input.action_held { 0.48 } else { 0.28 };
        self.roll += (target_roll - self.roll) * (dt * 10.0).min(1.0);

        // One-button charge/brake vs auto-accelerate forward.
        if self.grounded {
            if input.action_held {
                self.forward_speed = (self.forward_speed - spec.brake_deceleration * dt).max(0.0);
                self.charge = (self.charge + spec.charge_rate * dt).min(1.0);
            } else {
                if input.action_just_released && self.charge > 0.12 {
                    let boost = spec.boost_impulse * (0.35 + 0.65 * self.charge);
                    self.forward_speed = (self.forward_speed + boost).min(spec.max_speed);
                    self.boost_flash = self.charge;
                    self.charge = 0.0;
                }
                self.charge = (self.charge - dt * 2.4).max(0.0);

                if self.forward_speed < spec.cruise_speed {
                    self.forward_speed =
                        (self.forward_speed + spec.acceleration * dt).min(spec.cruise_speed);
                } else {
                    // Gently bleed excess boost speed back toward cruise speed.
                    let drag = (self.forward_speed - spec.cruise_speed) * 0.65 * dt;
                    self.forward_speed = (self.forward_speed - drag).max(spec.cruise_speed);
                }
            }
            self.pitch += (0.0 - self.pitch) * (dt * 8.0).min(1.0);
        } else {
            // Airborne glide physics: pulling back trades speed for finite lift (never infinite hover).
            let target_pitch = pitch_input * 0.42;
            self.pitch += (target_pitch - self.pitch) * (dt * 5.0).min(1.0);

            // A launch deck may exceed normal glide lift. Let its impulse
            // decay under gravity instead of clipping it one tick later.
            let lift_limit = self.vertical_velocity.clamp(28., 60.);
            if let Some((net_vertical_accel, airspeed_drag)) = finite_flight {
                self.vertical_velocity =
                    (self.vertical_velocity + net_vertical_accel * dt).clamp(-40.0, lift_limit);
                self.forward_speed =
                    (self.forward_speed - airspeed_drag * dt).clamp(0.0, spec.max_speed * 1.15);
            } else {
                let speed_factor =
                    (self.forward_speed / spec.cruise_speed.max(1.0)).clamp(0.2, 1.35);
                let lift_cap = spec.gravity * spec.glide_lift_cap_ratio.clamp(0.55, 0.94);
                let raw_lift =
                    spec.glide_lift * speed_factor * (0.45 + 0.55 * pitch_input.max(0.0));
                let net_vertical_accel = raw_lift.min(lift_cap) - spec.gravity;

                self.vertical_velocity =
                    (self.vertical_velocity + net_vertical_accel * dt).clamp(-35.0, lift_limit);
                self.forward_speed = (self.forward_speed - pitch_input * 6.5 * dt)
                    .clamp(spec.cruise_speed * 0.4, spec.max_speed);
            }

            if input.action_held {
                // Holding A mid-air drops faster for crisp landings.
                self.vertical_velocity -= spec.gravity * 0.75 * dt;
            }
        }

        // Integrate horizontal and vertical motion.
        let forward = self.forward_xz();
        self.position += forward * self.forward_speed * dt;
        self.position.y += self.vertical_velocity * dt;

        // Ground hover constraint.
        let hover_floor = ground_y + spec.hover_height;
        // Follow small downhill steps while supported. Leaving the old height
        // unchanged would accumulate a gap and repeatedly trigger short flights.
        let supported =
            self.grounded && self.vertical_velocity <= 0.0 && self.position.y <= hover_floor + 0.15;
        if supported || self.position.y <= hover_floor {
            self.position.y = hover_floor;
            self.vertical_velocity = 0.0;
            self.grounded = true;
        } else if self.position.y > hover_floor + 0.15 {
            self.grounded = false;
        }
    }

    pub fn apply_boost_pad(&mut self, impulse: f32, max_speed: f32) {
        self.forward_speed = (self.forward_speed + impulse).min(max_speed * 1.15);
        self.boost_flash = 1.0;
    }

    pub fn launch_ramp(&mut self, vertical_velocity: f32) {
        if self.grounded || self.vertical_velocity < vertical_velocity * 0.5 {
            self.vertical_velocity = vertical_velocity;
            self.grounded = false;
            self.position.y += 0.25;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::GameData;

    #[test]
    fn auto_accelerates_toward_cruise_speed() {
        let data = GameData::load_embedded();
        let spec = data.active_machine();
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);

        for _ in 0..120 {
            kin.step(RiderInput::default(), spec, 0.0, 1.0 / 60.0);
        }

        assert!(kin.forward_speed >= spec.cruise_speed * 0.95);
        assert!(kin.grounded);
    }

    #[test]
    fn hold_to_charge_and_release_to_boost() {
        let data = GameData::load_embedded();
        let spec = data.active_machine();
        let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);
        kin.forward_speed = spec.cruise_speed;

        // Hold action button to brake and build charge.
        for _ in 0..60 {
            kin.step(
                RiderInput {
                    action_held: true,
                    ..default()
                },
                spec,
                0.0,
                1.0 / 60.0,
            );
        }
        assert!(kin.charge > 0.8);
        let speed_while_braking = kin.forward_speed;

        // Release action button to fire boost.
        kin.step(
            RiderInput {
                action_just_released: true,
                ..default()
            },
            spec,
            0.0,
            1.0 / 60.0,
        );
        assert!(kin.forward_speed > speed_while_braking + spec.boost_impulse * 0.5);
        assert!(kin.boost_flash > 0.5);
        assert_eq!(kin.charge, 0.0, "spent charge cannot be tapped again");
    }

    #[test]
    fn follows_a_descent_but_leaves_a_ledge() {
        let data = GameData::load_embedded();
        let spec = data.active_machine();
        let mut kin = HoverKinematics::at_spawn(Vec3::Y * spec.hover_height, 0.0);
        for tick in 1..=20 {
            let floor = -0.08 * tick as f32;
            kin.step(default(), spec, floor, 0.01);
            assert!(kin.grounded);
            assert_eq!(kin.position.y, floor + spec.hover_height);
        }
        kin.step(default(), spec, -4.0, 0.01);
        assert!(!kin.grounded);
    }

    #[test]
    fn glider_stays_aloft_longer_than_heavy_machine() {
        let data = GameData::load_embedded();
        let glider = data
            .machines
            .iter()
            .find(|m| m.id == "zephyr_wing")
            .unwrap();
        let heavy = data
            .machines
            .iter()
            .find(|m| m.id == "anvil_cruiser")
            .unwrap();

        let simulate_airtime = |spec: &MachineSpec| -> usize {
            let mut kin = HoverKinematics::at_spawn(Vec3::new(0.0, spec.hover_height, 0.0), 0.0);
            kin.forward_speed = spec.cruise_speed;
            kin.launch_ramp(18.0);
            let mut frames = 0;
            while !kin.grounded && frames < 600 {
                kin.step(
                    RiderInput {
                        pitch: 1.0,
                        ..default()
                    },
                    spec,
                    0.0,
                    1.0 / 60.0,
                );
                frames += 1;
            }
            frames
        };

        assert!(simulate_airtime(glider) > simulate_airtime(heavy));
    }
}
