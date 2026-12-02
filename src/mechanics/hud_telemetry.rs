//! Renderer-independent telemetry for the speedometer and flight endurance meter.

pub const KMH_PER_MPS: f32 = 3.6;
pub const SPEEDOMETER_MAX_KMH: f32 = 280.0;
pub const GAUGE_SEGMENTS: usize = 18;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SpeedZone {
    Idle,
    Cruise,
    Boost,
    Overdrive,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GlideMeterState {
    Grounded,
    Gliding,
    LowLift,
    Stalled,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SegmentVisual {
    pub lit: bool,
    pub color_rgb: [f32; 3],
}

#[derive(Debug, Clone, PartialEq)]
pub struct SpeedometerView {
    pub speed_kmh: f32,
    pub speed_display: String,
    pub speed_ratio: f32,
    pub zone: SpeedZone,
    pub zone_color_rgb: [f32; 3],
    pub needle_angle_deg: f32,
    pub segments: [SegmentVisual; GAUGE_SEGMENTS],
    pub charge_fraction: f32,
    pub charge_full: bool,
    pub glide_fraction: f32,
    pub glide_state: GlideMeterState,
    pub glide_color_rgb: [f32; 3],
    pub glide_label: &'static str,
    pub stall_blink_on: bool,
    pub altitude_m: f32,
}

fn nonnegative(value: f32) -> f32 {
    if value.is_finite() {
        value.max(0.0)
    } else {
        0.0
    }
}

pub fn mps_to_kmh(mps: f32) -> f32 {
    (nonnegative(mps) * KMH_PER_MPS).min(f32::MAX)
}

/// Below 0.5 m/s counts as idle. Exceeding cruise enters boost, and
/// reaching the machine's maximum speed enters overdrive.
pub fn classify_speed_zone(speed_mps: f32, cruise_speed_mps: f32, max_speed_mps: f32) -> SpeedZone {
    let speed = nonnegative(speed_mps);
    let cruise = nonnegative(cruise_speed_mps);
    let maximum = nonnegative(max_speed_mps).max(cruise);
    if speed < 0.5 {
        SpeedZone::Idle
    } else if maximum > 0.0 && speed >= maximum {
        SpeedZone::Overdrive
    } else if speed > cruise {
        SpeedZone::Boost
    } else {
        SpeedZone::Cruise
    }
}

#[allow(clippy::too_many_arguments)]
pub fn build_speedometer_view(
    speed_mps: f32,
    cruise_speed_mps: f32,
    max_speed_mps: f32,
    charge: f32,
    glide_energy: f32,
    grounded: bool,
    altitude_m: f32,
    elapsed_secs: f32,
) -> SpeedometerView {
    let speed_kmh = mps_to_kmh(speed_mps);
    let speed_ratio = (speed_kmh / SPEEDOMETER_MAX_KMH).min(1.0);
    let zone = classify_speed_zone(speed_mps, cruise_speed_mps, max_speed_mps);
    let zone_color_rgb = match zone {
        SpeedZone::Idle => [0.55, 0.67, 0.75],
        SpeedZone::Cruise => [0.22, 0.87, 1.0],
        SpeedZone::Boost => [1.0, 0.82, 0.12],
        SpeedZone::Overdrive => [1.0, 0.12, 0.16],
    };
    let lit_count = (speed_ratio * GAUGE_SEGMENTS as f32).ceil() as usize;
    let segments = std::array::from_fn(|i| {
        let (from, to): ([f32; 3], [f32; 3]) = match i / 6 {
            0 => ([0.32, 0.65, 1.0], [0.05, 1.0, 1.0]),
            1 => ([0.05, 0.94, 0.48], [1.0, 0.86, 0.12]),
            _ => ([1.0, 0.54, 0.08], [0.95, 0.04, 0.18]),
        };
        let t = (i % 6) as f32 / 5.0;
        SegmentVisual {
            lit: i < lit_count,
            color_rgb: std::array::from_fn(|c| from[c] + (to[c] - from[c]) * t),
        }
    });
    let charge_fraction = nonnegative(charge).min(1.0);
    let glide_fraction = nonnegative(glide_energy).min(1.0);
    let (glide_state, glide_color_rgb, glide_label) = if grounded {
        (GlideMeterState::Grounded, [0.55, 0.67, 0.75], "GROUND")
    } else if glide_fraction <= 0.05 {
        (GlideMeterState::Stalled, [1.0, 0.12, 0.16], "STALL!")
    } else if glide_fraction <= 0.28 {
        (GlideMeterState::LowLift, [1.0, 0.72, 0.12], "LOW LIFT!")
    } else {
        (GlideMeterState::Gliding, [0.12, 0.94, 0.82], "GLIDE")
    };
    let stall_blink_on = matches!(
        glide_state,
        GlideMeterState::LowLift | GlideMeterState::Stalled
    ) && ((nonnegative(elapsed_secs) * 6.0) as u32).is_multiple_of(2);
    SpeedometerView {
        speed_kmh,
        speed_display: format!("{:.0}", speed_kmh.round()),
        speed_ratio,
        zone,
        zone_color_rgb,
        needle_angle_deg: -130.0 + 260.0 * speed_ratio,
        segments,
        charge_fraction,
        charge_full: charge_fraction >= 0.95,
        glide_fraction,
        glide_state,
        glide_color_rgb,
        glide_label,
        stall_blink_on,
        altitude_m: nonnegative(altitude_m),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn view(speed: f32, energy: f32, grounded: bool, time: f32) -> SpeedometerView {
        build_speedometer_view(speed, 20., 50., 0., energy, grounded, 0., time)
    }
    #[test]
    fn conversion() {
        assert_eq!(mps_to_kmh(10.), 36.);
    }
    #[test]
    fn invalid_speeds() {
        for s in [-1., f32::NAN, f32::INFINITY] {
            assert_eq!(mps_to_kmh(s), 0.);
        }
    }
    #[test]
    fn zones() {
        for (speed, expected) in [
            (0., SpeedZone::Idle),
            (20., SpeedZone::Cruise),
            (21., SpeedZone::Boost),
            (50., SpeedZone::Overdrive),
        ] {
            assert_eq!(classify_speed_zone(speed, 20., 50.), expected);
        }
    }
    #[test]
    fn digits() {
        assert_eq!(view(39.4, 1., true, 0.).speed_display, "142");
    }
    #[test]
    fn segment_progression() {
        for n in 0..=GAUGE_SEGMENTS {
            let kmh = (n as f32 - 0.5).max(0.) * SPEEDOMETER_MAX_KMH / GAUGE_SEGMENTS as f32;
            for (i, segment) in view(kmh / KMH_PER_MPS, 1., true, 0.)
                .segments
                .iter()
                .enumerate()
            {
                assert_eq!(segment.lit, i < n);
            }
        }
    }
    #[test]
    fn needle_bounds() {
        for (speed, angle) in [(-1., -130.), (140. / KMH_PER_MPS, 0.), (100., 130.)] {
            assert_eq!(view(speed, 1., true, 0.).needle_angle_deg, angle);
        }
    }
    #[test]
    fn charge_threshold() {
        for (charge, full) in [(0.949, false), (0.95, true), (2., true)] {
            let v = build_speedometer_view(1., 2., 3., charge, 1., false, 0., 0.);
            assert_eq!(v.charge_full, full);
            assert!(v.charge_fraction <= 1.);
        }
    }
    #[test]
    fn grounded_precedence() {
        let v = view(0., 0., true, 0.);
        assert_eq!(
            (v.glide_state, v.glide_label, v.stall_blink_on),
            (GlideMeterState::Grounded, "GROUND", false)
        );
    }
    #[test]
    fn glide_boundaries() {
        for (energy, state, label) in [
            (0.05, GlideMeterState::Stalled, "STALL!"),
            (0.051, GlideMeterState::LowLift, "LOW LIFT!"),
            (0.28, GlideMeterState::LowLift, "LOW LIFT!"),
            (0.281, GlideMeterState::Gliding, "GLIDE"),
        ] {
            let v = view(0., energy, false, 0.);
            assert_eq!((v.glide_state, v.glide_label), (state, label));
        }
    }
    #[test]
    fn blink_cadence() {
        for energy in [0., 0.2] {
            for tick in 0..8 {
                assert_eq!(
                    view(0., energy, false, tick as f32 / 6.).stall_blink_on,
                    tick % 2 == 0
                );
            }
        }
        assert!(!view(0., 1., false, 0.).stall_blink_on);
    }
    #[test]
    fn nan_inputs() {
        let n = f32::NAN;
        let v = build_speedometer_view(n, n, n, n, n, false, n, n);
        assert_eq!(v, view(0., 0., false, 0.));
    }
    #[test]
    fn huge_inputs() {
        let h = f32::MAX;
        let v = build_speedometer_view(h, h, h, h, h, false, h, h);
        assert_eq!(v.speed_kmh, h);
        assert_eq!(
            (v.charge_fraction, v.glide_fraction, v.speed_ratio),
            (1., 1., 1.)
        );
    }
}
