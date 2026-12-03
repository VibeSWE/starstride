//! Dynamic updrafts, pulsing geysers & directional wind tunnels.
//!
//! Pure, WASM-safe simulation math: every air current is a finite cylinder
//! (`origin` → `origin + direction * length`, radius `radius`) that pushes
//! riders along `direction`. Pulsing currents ramp smoothly in and out so
//! gliding motion never jerks. Coordinates follow the shared Mega Island
//! field (`tools/mega_island/mega_field.py`): +Y up, North = -Z, East = +X.

use bevy::prelude::*;

/// Flavor of air current; drives defaults and presentation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum AirCurrentKind {
    /// Constant upward lift column.
    SteadyThermal,
    /// Vertical blast that cycles on/off.
    PulsingGeyser,
    /// Horizontal / angled directional push.
    WindTunnel,
    /// Pulsing water-borne geyser over the sea.
    WaterSpout,
    /// Strong, tight vertical lift shaft.
    ElevatorShaft,
}

impl AirCurrentKind {
    /// Whether this kind cycles on/off rather than blowing constantly.
    pub fn is_pulsing(self) -> bool {
        matches!(self, Self::PulsingGeyser | Self::WaterSpout)
    }
}

/// Fraction of the radius over which lift fades to zero at the cylinder wall.
const EDGE_FADE_FRACTION: f32 = 0.3;
/// Fraction of the length over which push fades to zero at the far cap.
const CAP_FADE_FRACTION: f32 = 0.12;
/// Maximum fraction of the pulse period spent ramping up (and again down).
const MAX_RAMP_FRACTION: f32 = 0.12;

/// One cylindrical air current.
#[derive(Debug, Clone)]
pub struct AirCurrentZone {
    pub id: &'static str,
    pub biome: &'static str,
    pub kind: AirCurrentKind,
    /// Base-center of the cylinder.
    pub origin: Vec3,
    /// Unit force direction (also the cylinder axis).
    pub direction: Vec3,
    pub radius: f32,
    pub length: f32,
    /// Peak acceleration magnitude (m/s²).
    pub strength: f32,
    /// Full pulse cycle length; ignored for non-pulsing kinds.
    pub pulse_period_secs: f32,
    /// Fraction of the period (0..=1) the current is blowing.
    pub pulse_duty_cycle: f32,
    /// Phase offset as a fraction of the period (0..1).
    pub phase_offset: f32,
}

fn smoothstep(e0: f32, e1: f32, x: f32) -> f32 {
    let t = ((x - e0) / (e1 - e0)).clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

impl AirCurrentZone {
    /// Build a zone; `direction` is normalized (falls back to `+Y`).
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        id: &'static str,
        biome: &'static str,
        kind: AirCurrentKind,
        origin: Vec3,
        direction: Vec3,
        radius: f32,
        length: f32,
        strength: f32,
    ) -> Self {
        Self {
            id,
            biome,
            kind,
            origin,
            direction: direction.try_normalize().unwrap_or(Vec3::Y),
            radius,
            length,
            strength,
            pulse_period_secs: 0.0,
            pulse_duty_cycle: 1.0,
            phase_offset: 0.0,
        }
    }

    /// Turn this zone into a pulsing current.
    pub fn with_pulse(mut self, period_secs: f32, duty_cycle: f32, phase_offset: f32) -> Self {
        self.pulse_period_secs = period_secs;
        self.pulse_duty_cycle = duty_cycle;
        self.phase_offset = phase_offset;
        self
    }

    /// Endpoint of the cylinder axis.
    pub fn end(&self) -> Vec3 {
        self.origin + self.direction * self.length
    }

    fn pulses(&self) -> bool {
        self.kind.is_pulsing() && self.pulse_period_secs > 0.0 && self.pulse_duty_cycle < 1.0
    }

    /// Phase within the current cycle in `[0, 1)`.
    fn cycle_phase(&self, elapsed_secs: f32) -> f32 {
        (elapsed_secs / self.pulse_period_secs + self.phase_offset).rem_euclid(1.0)
    }

    /// Whether the current is blowing at all right now.
    pub fn is_active(&self, elapsed_secs: f32) -> bool {
        self.intensity(elapsed_secs) > 0.0
    }

    /// Current blowing intensity in `[0, 1]`, smoothly ramped for pulsing kinds.
    pub fn intensity(&self, elapsed_secs: f32) -> f32 {
        if !self.pulses() {
            return 1.0;
        }
        let duty = self.pulse_duty_cycle.clamp(0.0, 1.0);
        if duty <= 0.0 {
            return 0.0;
        }
        let phase = self.cycle_phase(elapsed_secs);
        if phase >= duty {
            return 0.0;
        }
        let ramp = (duty * 0.5).min(MAX_RAMP_FRACTION);
        smoothstep(0.0, ramp, phase) * smoothstep(duty, duty - ramp, phase)
    }

    /// Spatial weight in `[0, 1]` (0 outside the cylinder, soft at walls & far cap).
    pub fn spatial_falloff(&self, pos: Vec3) -> f32 {
        let rel = pos - self.origin;
        let axial = rel.dot(self.direction);
        if axial < 0.0 || axial > self.length {
            return 0.0;
        }
        let radial = (rel - self.direction * axial).length();
        if radial > self.radius {
            return 0.0;
        }
        let edge = smoothstep(
            self.radius,
            self.radius * (1.0 - EDGE_FADE_FRACTION),
            radial,
        );
        let cap = smoothstep(self.length, self.length * (1.0 - CAP_FADE_FRACTION), axial);
        edge * cap
    }

    /// Acceleration this zone contributes at `pos`.
    pub fn acceleration_at(&self, pos: Vec3, elapsed_secs: f32) -> Vec3 {
        let w = self.spatial_falloff(pos);
        if w <= 0.0 {
            return Vec3::ZERO;
        }
        self.direction * (self.strength * w * self.intensity(elapsed_secs))
    }

    /// Basic sanity checks used by tests and data loaders.
    pub fn is_valid(&self) -> bool {
        self.origin.is_finite()
            && self.direction.is_normalized()
            && self.radius > 0.0
            && self.length > 0.0
            && self.strength > 0.0
            && (0.0..=1.0).contains(&self.pulse_duty_cycle)
            && (0.0..1.0).contains(&self.phase_offset)
            && (!self.kind.is_pulsing() || self.pulse_period_secs > 0.0)
    }
}

/// All air currents on the island.
#[derive(Resource, Debug, Clone, Default)]
pub struct AirCurrentField {
    pub zones: Vec<AirCurrentZone>,
}

impl AirCurrentField {
    /// The 12 hand-placed currents of the 1,600 m Mega Island.
    pub fn mega_island_defaults() -> Self {
        use AirCurrentKind::*;
        // Western tailwinds aim at the Redrock mesas (m1 at (-520, 430), m2 at (-555, 205)).
        let canyon_a_from = Vec3::new(-330.0, 32.0, 330.0);
        let canyon_a_to = Vec3::new(-500.0, 60.0, 420.0);
        let canyon_b_from = Vec3::new(-360.0, 30.0, 150.0);
        let canyon_b_to = Vec3::new(-530.0, 55.0, 205.0);
        let zones = vec![
            // Volcano caldera chimney: 95 m → 220 m, above the Sky Citadel (165 m).
            AirCurrentZone::new(
                "volcano_super_thermal_chimney",
                "volcano",
                SteadyThermal,
                Vec3::new(440.0, 95.0, -360.0),
                Vec3::Y,
                45.0,
                125.0,
                26.0,
            ),
            // World-Tree hollow spirit updraft: 10 m → 135 m.
            AirCurrentZone::new(
                "forest_world_tree_spirit_updraft",
                "forest",
                SteadyThermal,
                Vec3::new(-445.0, 10.0, -370.0),
                Vec3::Y,
                28.0,
                125.0,
                22.0,
            ),
            // Harbor bay water-spouts, alternating on a 6 s rhythm.
            AirCurrentZone::new(
                "harbor_water_spout_east",
                "harbor",
                WaterSpout,
                Vec3::new(470.0, -2.0, 450.0),
                Vec3::Y,
                14.0,
                70.0,
                34.0,
            )
            .with_pulse(6.0, 0.5, 0.0),
            AirCurrentZone::new(
                "harbor_water_spout_west",
                "harbor",
                WaterSpout,
                Vec3::new(420.0, -2.0, 490.0),
                Vec3::Y,
                14.0,
                70.0,
                34.0,
            )
            .with_pulse(6.0, 0.5, 0.5),
            // Western canyon tailwinds toward the Sandstone Arch & Mesa.
            AirCurrentZone::new(
                "western_canyon_tailwind_arch",
                "western",
                WindTunnel,
                canyon_a_from,
                canyon_a_to - canyon_a_from,
                22.0,
                canyon_a_from.distance(canyon_a_to),
                14.0,
            ),
            AirCurrentZone::new(
                "western_canyon_tailwind_mesa",
                "western",
                WindTunnel,
                canyon_b_from,
                canyon_b_to - canyon_b_from,
                22.0,
                canyon_b_from.distance(canyon_b_to),
                14.0,
            ),
            // Meadows hilltop windmill drafts.
            AirCurrentZone::new(
                "meadows_windmill_draft_west",
                "meadows",
                SteadyThermal,
                Vec3::new(-60.0, 24.0, 500.0),
                Vec3::Y,
                20.0,
                60.0,
                16.0,
            ),
            AirCurrentZone::new(
                "meadows_windmill_draft_east",
                "meadows",
                SteadyThermal,
                Vec3::new(70.0, 22.0, 545.0),
                Vec3::Y,
                20.0,
                60.0,
                16.0,
            ),
            // Glacier ski-jump lift: angled up and forward (north, -Z) off the bowl lip.
            AirCurrentZone::new(
                "glacier_ski_jump_thermal",
                "glacier",
                SteadyThermal,
                Vec3::new(0.0, 12.0, -440.0),
                Vec3::new(0.0, 1.0, -0.35),
                18.0,
                80.0,
                20.0,
            ),
            // Cavern bunker elevator: grounded at cavern.json's elevator shaft [14.5, 8.8, -269.5].
            AirCurrentZone::new(
                "cavern_turbo_bunker_elevator",
                "cavern",
                ElevatorShaft,
                Vec3::new(14.5, 8.8, -269.5),
                Vec3::Y,
                10.0,
                50.0,
                30.0,
            ),
            // Sky Citadel (floating at y = 165 m, r ≈ 140 m) perimeter catches.
            AirCurrentZone::new(
                "sky_citadel_catch_west",
                "sky_citadel",
                SteadyThermal,
                Vec3::new(-150.0, 60.0, -90.0),
                Vec3::Y,
                30.0,
                115.0,
                20.0,
            ),
            AirCurrentZone::new(
                "sky_citadel_catch_east",
                "sky_citadel",
                SteadyThermal,
                Vec3::new(150.0, 60.0, -90.0),
                Vec3::Y,
                30.0,
                115.0,
                20.0,
            ),
        ];
        Self { zones }
    }

    /// Combined 3D acceleration from every current at `pos`.
    pub fn sample_acceleration(&self, pos: Vec3, elapsed_secs: f32, global_mult: f32) -> Vec3 {
        self.zones
            .iter()
            .map(|z| z.acceleration_at(pos, elapsed_secs))
            .sum::<Vec3>()
            * global_mult
    }

    /// Look up a zone by id.
    pub fn zone(&self, id: &str) -> Option<&AirCurrentZone> {
        self.zones.iter().find(|z| z.id == id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const GRAVITY: f32 = 9.81;

    fn thermal() -> AirCurrentZone {
        AirCurrentZone::new(
            "t",
            "test",
            AirCurrentKind::SteadyThermal,
            Vec3::ZERO,
            Vec3::Y,
            10.0,
            100.0,
            20.0,
        )
    }

    fn geyser() -> AirCurrentZone {
        AirCurrentZone::new(
            "g",
            "test",
            AirCurrentKind::PulsingGeyser,
            Vec3::ZERO,
            Vec3::Y,
            10.0,
            50.0,
            30.0,
        )
        .with_pulse(6.0, 0.5, 0.0)
    }

    #[test]
    fn steady_thermal_constant_lift() {
        let z = thermal();
        let p = Vec3::new(0.0, 40.0, 0.0);
        let a0 = z.acceleration_at(p, 0.0);
        for t in [0.5, 3.0, 17.2, 1000.0] {
            assert!(z.is_active(t));
            assert_eq!(z.intensity(t), 1.0);
            assert_eq!(z.acceleration_at(p, t), a0);
        }
        assert!((a0 - Vec3::Y * 20.0).length() < 1e-4);
    }

    #[test]
    fn pulsing_geyser_on_off_cycle() {
        let z = geyser();
        assert!(z.is_active(1.5));
        assert!((z.intensity(1.5) - 1.0).abs() < 1e-5);
        assert!(!z.is_active(4.5));
        assert_eq!(z.intensity(4.5), 0.0);
        // Repeats every period.
        assert!((z.intensity(1.5) - z.intensity(7.5)).abs() < 1e-4);
        assert!(!z.is_active(10.5));
    }

    #[test]
    fn pulsing_geyser_transitions_are_smooth() {
        let z = geyser();
        let dt = 1.0 / 240.0;
        let mut prev = z.intensity(0.0);
        assert!(prev < 1e-4, "starts ramped down");
        let mut t = dt;
        while t < 12.0 {
            let i = z.intensity(t);
            assert!((0.0..=1.0).contains(&i));
            assert!((i - prev).abs() < 0.05, "jump at t={t}: {prev} -> {i}");
            prev = i;
            t += dt;
        }
        let mid_ramp = z.intensity(0.18);
        assert!(mid_ramp > 0.05 && mid_ramp < 0.95);
    }

    #[test]
    fn phase_offset_shifts_cycle() {
        let a = geyser();
        let b = geyser().with_pulse(6.0, 0.5, 0.5);
        assert!(a.is_active(1.5) && !b.is_active(1.5));
        assert!(!a.is_active(4.5) && b.is_active(4.5));
    }

    #[test]
    fn wind_tunnel_pushes_horizontally() {
        let z = AirCurrentZone::new(
            "w",
            "test",
            AirCurrentKind::WindTunnel,
            Vec3::new(0.0, 30.0, 0.0),
            Vec3::new(-2.0, 0.0, 0.0),
            15.0,
            200.0,
            12.0,
        );
        assert!(z.direction.is_normalized());
        let a = z.acceleration_at(Vec3::new(-80.0, 30.0, 0.0), 0.0);
        assert!(a.x < -11.0);
        assert!(a.y.abs() < 1e-5 && a.z.abs() < 1e-5);
        // Behind the tunnel mouth: nothing.
        assert_eq!(
            z.acceleration_at(Vec3::new(10.0, 30.0, 0.0), 0.0),
            Vec3::ZERO
        );
    }

    #[test]
    fn cylinder_bounds_rejection() {
        let z = thermal();
        assert_eq!(
            z.acceleration_at(Vec3::new(10.5, 50.0, 0.0), 0.0),
            Vec3::ZERO
        );
        assert_eq!(
            z.acceleration_at(Vec3::new(0.0, -1.0, 0.0), 0.0),
            Vec3::ZERO
        );
        assert_eq!(
            z.acceleration_at(Vec3::new(0.0, 100.5, 0.0), 0.0),
            Vec3::ZERO
        );
        assert!(z.acceleration_at(Vec3::new(9.9, 50.0, 0.0), 0.0).y < 1.0);
    }

    #[test]
    fn far_cap_fades_smoothly() {
        let z = thermal();
        let below = z.acceleration_at(Vec3::new(0.0, 80.0, 0.0), 0.0).y;
        let near_top = z.acceleration_at(Vec3::new(0.0, 96.0, 0.0), 0.0).y;
        let top = z.acceleration_at(Vec3::new(0.0, 99.99, 0.0), 0.0).y;
        assert!(below > near_top && near_top > top && top < 0.01);
    }

    #[test]
    fn global_multiplier_scales_and_zones_sum() {
        let f = AirCurrentField {
            zones: vec![thermal(), thermal()],
        };
        let p = Vec3::new(0.0, 40.0, 0.0);
        let one = f.sample_acceleration(p, 0.0, 1.0);
        assert!((one.y - 40.0).abs() < 1e-3);
        assert!((f.sample_acceleration(p, 0.0, 0.5) - one * 0.5).length() < 1e-4);
        assert_eq!(f.sample_acceleration(p, 0.0, 0.0), Vec3::ZERO);
        assert_eq!(
            AirCurrentField::default().sample_acceleration(p, 0.0, 1.0),
            Vec3::ZERO
        );
    }

    #[test]
    fn volcano_chimney_reaches_sky_citadel_altitude() {
        let f = AirCurrentField::mega_island_defaults();
        let z = f.zone("volcano_super_thermal_chimney").unwrap();
        assert_eq!(z.radius, 45.0);
        assert!((z.end().y - 220.0).abs() < 1e-3);
        // Net lift beats gravity all the way through Sky Citadel altitude (165 m).
        for y in [100.0, 140.0, 165.0, 190.0] {
            let a = f.sample_acceleration(Vec3::new(440.0, y, -360.0), 0.0, 1.0);
            assert!(a.y > GRAVITY, "y={y} lift {}", a.y);
        }
        // Caps cleanly above 220 m.
        assert_eq!(
            f.sample_acceleration(Vec3::new(440.0, 221.0, -360.0), 0.0, 1.0),
            Vec3::ZERO
        );
    }

    #[test]
    fn forest_updraft_lifts_to_135m() {
        let f = AirCurrentField::mega_island_defaults();
        let z = f.zone("forest_world_tree_spirit_updraft").unwrap();
        assert_eq!(z.origin, Vec3::new(-445.0, 10.0, -370.0));
        assert!((z.end().y - 135.0).abs() < 1e-3);
        assert!(
            f.sample_acceleration(Vec3::new(-445.0, 80.0, -370.0), 0.0, 1.0)
                .y
                > GRAVITY
        );
    }

    #[test]
    fn harbor_spouts_pulse_on_six_second_period() {
        let f = AirCurrentField::mega_island_defaults();
        let spouts: Vec<_> = f
            .zones
            .iter()
            .filter(|z| z.kind == AirCurrentKind::WaterSpout)
            .collect();
        assert_eq!(spouts.len(), 2);
        for s in &spouts {
            assert_eq!(s.pulse_period_secs, 6.0);
            assert!((s.intensity(0.7) - s.intensity(6.7)).abs() < 1e-4);
        }
        // Alternating: never both fully on.
        assert!(spouts[0].is_active(1.5) != spouts[1].is_active(1.5));
    }

    #[test]
    fn western_tailwinds_push_toward_mesas() {
        let f = AirCurrentField::mega_island_defaults();
        let tunnels: Vec<_> = f
            .zones
            .iter()
            .filter(|z| z.kind == AirCurrentKind::WindTunnel)
            .collect();
        assert_eq!(tunnels.len(), 2);
        for t in tunnels {
            assert_eq!(t.biome, "western");
            let horiz = Vec2::new(t.direction.x, t.direction.z).length();
            assert!(horiz > 0.9, "mostly horizontal");
            assert!(t.direction.x < 0.0, "pushes west toward the mesas");
            let mid = t.origin + t.direction * t.length * 0.5;
            let a = f.sample_acceleration(mid, 0.0, 1.0);
            assert!(a.x < 0.0 && a.dot(t.direction) > 0.0);
        }
    }

    #[test]
    fn all_twelve_defaults_valid() {
        let f = AirCurrentField::mega_island_defaults();
        assert_eq!(f.zones.len(), 12);
        let mut ids: Vec<_> = f.zones.iter().map(|z| z.id).collect();
        ids.sort_unstable();
        ids.dedup();
        assert_eq!(ids.len(), 12, "unique ids");
        for z in &f.zones {
            assert!(z.is_valid(), "invalid zone {}", z.id);
            // Base-center pushes in its own direction at t where it's on.
            let probe = z.origin + z.direction * z.length * 0.3;
            let t = if z.kind.is_pulsing() {
                (0.25 - z.phase_offset).rem_euclid(1.0) * z.pulse_period_secs
            } else {
                0.0
            };
            assert!(
                z.acceleration_at(probe, t).dot(z.direction) > 0.0,
                "{}",
                z.id
            );
            // Within the 1,600 m island footprint.
            assert!(
                Vec2::new(z.origin.x, z.origin.z).length() < 800.0,
                "{}",
                z.id
            );
        }
        let count = |k| f.zones.iter().filter(|z| z.kind == k).count();
        assert_eq!(count(AirCurrentKind::ElevatorShaft), 1);
        assert_eq!(
            f.zones.iter().filter(|z| z.biome == "sky_citadel").count(),
            2
        );
        assert_eq!(f.zones.iter().filter(|z| z.biome == "meadows").count(), 2);
    }
}
