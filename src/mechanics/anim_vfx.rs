//! Stateless animation cues shared by the native and web renderers.
use bevy::prelude::*;

#[derive(Debug, Clone, Copy, Default)]
pub struct AnimVfxInputs {
    pub charge: f32,
    pub boost_flash: f32,
    pub speed_ratio: f32,
    pub grounded: bool,
    pub is_grinding: bool,
    pub is_spinning: bool,
    pub low_lift: bool,
    pub stalled: bool,
    pub landing_ring_progress: f32,
    pub perfect_landing: bool,
    pub elapsed_secs: f32,
}

#[derive(Component, Debug, Clone, Copy, PartialEq, Default)]
pub struct AnimVfxState {
    pub charge_sparks_visible: bool,
    pub charge_sparks_scale: f32,
    pub boost_cone_visible: bool,
    pub boost_cone_scale: f32,
    pub glide_wind_visible: bool,
    pub glide_wind_scale: f32,
    pub stall_sparks_visible: bool,
    pub stall_sparks_pulse: f32,
    pub rail_sparks_visible: bool,
    pub rail_sparks_intensity: f32,
    pub landing_ring_visible: bool,
    pub landing_ring_scale: f32,
    pub landing_ring_gold: bool,
    pub thruster_emissive_mult: f32,
}

fn unit(value: f32) -> f32 {
    if value.is_finite() {
        value.clamp(0.0, 1.0)
    } else {
        0.0
    }
}

pub fn evaluate_anim_vfx(inputs: &AnimVfxInputs) -> AnimVfxState {
    let charge = unit(inputs.charge);
    let boost = unit(inputs.boost_flash);
    let speed = unit(inputs.speed_ratio);
    // Both oscillators complete a whole number of cycles each second.
    let time = if inputs.elapsed_secs.is_finite() {
        inputs.elapsed_secs.rem_euclid(1.0)
    } else {
        0.0
    };
    let mut state = AnimVfxState {
        thruster_emissive_mult: (0.6 + 1.4 * speed + 1.2 * boost).clamp(0.6, 3.2),
        ..Default::default()
    };
    if inputs.grounded && charge > 0.10 {
        let wave = 0.5 + 0.5 * (time * 4.0 * std::f32::consts::TAU).sin();
        state.charge_sparks_visible = true;
        state.charge_sparks_scale = charge + (charge - 0.8).max(0.0) * wave;
    }
    if boost > 0.15 || speed > 0.85 {
        state.boost_cone_visible = true;
        state.boost_cone_scale = 0.4 + speed * 0.6 + boost;
    }
    if !inputs.grounded && !inputs.stalled {
        state.glide_wind_visible = true;
        state.glide_wind_scale = 0.35 + speed;
    }
    if !inputs.grounded && (inputs.low_lift || inputs.stalled) {
        state.stall_sparks_visible = true;
        state.stall_sparks_pulse = if (time * 7.0).fract() < 0.5 { 1.0 } else { 0.0 };
    }
    if inputs.is_grinding {
        state.rail_sparks_visible = true;
        state.rail_sparks_intensity =
            0.25 + 0.6 * speed + if inputs.is_spinning { 0.15 } else { 0.0 };
    }
    let progress = unit(inputs.landing_ring_progress);
    if progress > 0.0 && progress < 1.0 {
        state.landing_ring_visible = true;
        state.landing_ring_scale = 0.6 + 2.6 * progress;
        state.landing_ring_gold = inputs.perfect_landing;
    }
    state
}

#[cfg(test)]
mod tests {
    use super::*;

    fn evaluate(set: impl FnOnce(&mut AnimVfxInputs)) -> AnimVfxState {
        let mut inputs = AnimVfxInputs::default();
        set(&mut inputs);
        evaluate_anim_vfx(&inputs)
    }

    #[test]
    fn charge_requires_ground_and_threshold() {
        for (grounded, charge, visible) in
            [(true, 0.1, false), (false, 1.0, false), (true, 0.11, true)]
        {
            assert_eq!(
                evaluate(|i| {
                    i.grounded = grounded;
                    i.charge = charge;
                })
                .charge_sparks_visible,
                visible
            );
        }
    }

    #[test]
    fn high_charge_pulses() {
        let scale = |charge, t| {
            evaluate(|i| {
                i.grounded = true;
                i.charge = charge;
                i.elapsed_secs = t;
            })
            .charge_sparks_scale
        };
        assert_eq!(scale(0.8, 0.0625), scale(0.8, 0.1875));
        assert!(scale(1.0, 0.0625) > scale(1.0, 0.1875));
        assert!(scale(0.7, 0.0) > scale(0.2, 0.0));
    }

    #[test]
    fn either_boost_trigger_works() {
        for (boost, speed, visible) in [(0.15, 0.85, false), (0.16, 0.0, true), (0.0, 0.86, true)] {
            assert_eq!(
                evaluate(|i| {
                    i.boost_flash = boost;
                    i.speed_ratio = speed;
                })
                .boost_cone_visible,
                visible
            );
        }
    }

    #[test]
    fn airborne_wind_scales_with_speed() {
        let idle = evaluate(|_| {});
        assert!(idle.glide_wind_visible);
        assert!(evaluate(|i| i.speed_ratio = 1.0).glide_wind_scale > idle.glide_wind_scale);
    }

    #[test]
    fn stall_suppresses_wind() {
        let s = evaluate(|i| i.stalled = true);
        assert!(s.stall_sparks_visible);
        assert!(!s.glide_wind_visible);
    }

    #[test]
    fn low_lift_warns_during_glide() {
        let s = evaluate(|i| i.low_lift = true);
        assert!(s.glide_wind_visible && s.stall_sparks_visible);
    }

    #[test]
    fn ground_suppresses_airborne_effects() {
        let s = evaluate(|i| {
            i.grounded = true;
            i.low_lift = true;
            i.stalled = true;
        });
        assert!(!s.glide_wind_visible && !s.stall_sparks_visible);
    }

    #[test]
    fn warning_has_seven_pulses_per_second() {
        for tick in 0..28 {
            let s = evaluate(|i| {
                i.low_lift = true;
                i.elapsed_secs = (tick as f32 + 0.5) / 28.0;
            });
            assert_eq!(s.stall_sparks_pulse, if tick % 4 < 2 { 1.0 } else { 0.0 });
        }
    }

    #[test]
    fn rail_sparks_require_grinding() {
        assert!(!evaluate(|i| i.is_spinning = true).rail_sparks_visible);
        let s = evaluate(|i| i.is_grinding = true);
        assert!(s.rail_sparks_visible && s.rail_sparks_intensity > 0.0);
    }

    #[test]
    fn ring_excludes_endpoints() {
        for progress in [-1.0, 0.0, 1.0, 2.0] {
            let s = evaluate(|i| {
                i.landing_ring_progress = progress;
                i.perfect_landing = true;
            });
            assert!(!s.landing_ring_visible && !s.landing_ring_gold);
        }
    }

    #[test]
    fn ring_expands_and_marks_perfect_landings() {
        for (progress, perfect) in [(0.001, false), (0.5, true), (0.999, false)] {
            let s = evaluate(|i| {
                i.landing_ring_progress = progress;
                i.perfect_landing = perfect;
            });
            assert!(s.landing_ring_visible);
            assert_eq!(s.landing_ring_gold, perfect);
            assert!((s.landing_ring_scale - (0.6 + 2.6 * progress)).abs() < 1e-6);
        }
    }

    #[test]
    fn emission_ramps_between_bounds() {
        let emission = |v| {
            evaluate(|i| {
                i.speed_ratio = v;
                i.boost_flash = v;
            })
            .thruster_emissive_mult
        };
        assert_eq!(emission(-10.0), 0.6);
        assert!(emission(0.4) < emission(0.5));
        assert_eq!(emission(10.0), 3.2);
    }

    #[test]
    fn nonfinite_channels_fall_back_to_zero() {
        for value in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            assert_eq!(
                evaluate(|i| {
                    i.charge = value;
                    i.boost_flash = value;
                    i.speed_ratio = value;
                    i.landing_ring_progress = value;
                    i.grounded = true;
                }),
                evaluate(|i| i.grounded = true)
            );
            let timed = |t| {
                evaluate(|i| {
                    i.charge = 1.0;
                    i.grounded = true;
                    i.elapsed_secs = t;
                })
            };
            assert_eq!(timed(value), timed(0.0));
        }
    }
}
