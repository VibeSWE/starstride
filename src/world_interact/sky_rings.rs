//! Aerial Sky Boost Ring Chains & Flight Combo System.
//!
//! Pure, deterministic, WASM-safe simulation logic: golden rings float above the
//! 1,600 m Mega Island and form aerial "flight highways". Flying a hover machine
//! through a ring (segment-vs-disc crossing test) awards a speed boost and a gentle
//! upward lift, and chaining rings within a short window builds a combo speed
//! multiplier that smoothly scales up to [`MAX_COMBO_MULTIPLIER`].
//!
//! Coordinates follow `tools/mega_island/mega_field.py`: +Y up, 1 unit = 1 m,
//! North = -Z, East = +X.

use bevy::prelude::*;

use crate::physics::HoverKinematics;

/// Seconds a ring stays inert after firing so it can't double-trigger.
pub const RING_COOLDOWN_SECS: f32 = 2.5;
/// Seconds without passing a ring before the active chain resets.
pub const COMBO_WINDOW_SECS: f32 = 6.0;
/// Continuous grounded seconds that count as "prolonged" ground contact and break the chain.
pub const GROUND_BREAK_SECS: f32 = 1.5;
/// Maximum combo speed multiplier.
pub const MAX_COMBO_MULTIPLIER: f32 = 1.45;
/// Chain length at which the combo multiplier saturates.
pub const COMBO_SATURATION_CHAIN: u32 = 8;
/// Upper clamp for vertical velocity, matching the glide clamp in `physics.rs`.
const MAX_VERTICAL_VELOCITY: f32 = 28.0;

/// A single golden aerial boost ring (a flat disc the rider flies through).
#[derive(Debug, Clone)]
pub struct SkyBoostRing {
    pub id: String,
    pub center: Vec3,
    /// Unit flight axis (disc plane normal).
    pub normal: Vec3,
    pub radius: f32,
    /// Forward speed added on pass (before combo multiplier), m/s.
    pub speed_boost: f32,
    /// Upward vertical velocity added on pass, m/s.
    pub lift_impulse: f32,
    pub chain_group: String,
    pub cooldown_remaining: f32,
}

impl SkyBoostRing {
    pub fn new(
        id: impl Into<String>,
        center: Vec3,
        normal: Vec3,
        radius: f32,
        speed_boost: f32,
        lift_impulse: f32,
        chain_group: impl Into<String>,
    ) -> Self {
        Self {
            id: id.into(),
            center,
            normal: normal.normalize_or(Vec3::NEG_Z),
            radius,
            speed_boost,
            lift_impulse,
            chain_group: chain_group.into(),
            cooldown_remaining: 0.0,
        }
    }

    pub fn is_ready(&self) -> bool {
        self.cooldown_remaining <= 0.0
    }

    /// True when every numeric field is finite and physically sensible.
    pub fn is_valid(&self) -> bool {
        self.center.is_finite()
            && self.normal.is_finite()
            && (self.normal.length() - 1.0).abs() < 1e-3
            && self.radius.is_finite()
            && self.radius > 0.0
            && self.speed_boost.is_finite()
            && self.speed_boost >= 0.0
            && self.lift_impulse.is_finite()
            && self.lift_impulse >= 0.0
            && self.cooldown_remaining.is_finite()
            && !self.id.is_empty()
            && !self.chain_group.is_empty()
    }

    /// Segment-vs-disc crossing. Returns the segment parameter `t ∈ [0, 1]` and the
    /// radial distance of the hit point from the ring center, if the segment crosses
    /// the ring plane inside `radius`. Direction-agnostic.
    pub fn segment_crossing(&self, a: Vec3, b: Vec3) -> Option<(f32, f32)> {
        let d0 = (a - self.center).dot(self.normal);
        let d1 = (b - self.center).dot(self.normal);
        // Same side (or both exactly on the plane, i.e. sliding along it): no crossing.
        if d0 * d1 > 0.0 || d0 == d1 {
            return None;
        }
        let t = (d0 / (d0 - d1)).clamp(0.0, 1.0);
        let hit = a + (b - a) * t;
        let offset = hit - self.center;
        let radial = (offset - self.normal * offset.dot(self.normal)).length();
        (radial <= self.radius).then_some((t, radial))
    }
}

/// All sky rings on the island.
#[derive(Resource, Debug, Clone, Default)]
pub struct SkyRingNetwork {
    pub rings: Vec<SkyBoostRing>,
}

/// Builds a chain of rings whose normals follow the flight path through the points.
fn push_chain(
    rings: &mut Vec<SkyBoostRing>,
    group: &str,
    points: &[Vec3],
    radius: f32,
    speed_boost: f32,
    lift_impulse: f32,
) {
    let n = points.len();
    for (i, &p) in points.iter().enumerate() {
        let prev = points[i.saturating_sub(1)];
        let next = points[(i + 1).min(n - 1)];
        let normal = (next - prev).normalize_or(Vec3::NEG_Z);
        rings.push(SkyBoostRing::new(
            format!("{group}_{}", i + 1),
            p,
            normal,
            radius,
            speed_boost,
            lift_impulse,
            group,
        ));
    }
}

impl SkyRingNetwork {
    /// 16 Golden Sky Boost Rings forming aerial flight highways across the Mega Island.
    pub fn mega_island_defaults() -> Self {
        let mut rings = Vec::with_capacity(16);

        // Magma Volcano caldera updraft (peak ~154 m at 440,-360) → Sky Citadel (0,-90, y=165).
        push_chain(
            &mut rings,
            "volcano_updraft",
            &[
                Vec3::new(390.0, 172.0, -320.0),
                Vec3::new(260.0, 182.0, -230.0),
                Vec3::new(120.0, 178.0, -150.0),
            ],
            14.0,
            9.0,
            7.5,
        );

        // Frostpeak Glacier ski-jump (peak ~132 m near 10,-565) → Sky Citadel.
        push_chain(
            &mut rings,
            "glacier_skijump",
            &[
                Vec3::new(6.0, 118.0, -430.0),
                Vec3::new(3.0, 145.0, -320.0),
                Vec3::new(1.0, 168.0, -210.0),
            ],
            13.0,
            10.0,
            8.0,
        );

        // Sky Citadel → Redrock Western Mesa (m1 top ~118 m at -520,430).
        push_chain(
            &mut rings,
            "citadel_mesa_dive",
            &[
                Vec3::new(-100.0, 158.0, -10.0),
                Vec3::new(-280.0, 148.0, 200.0),
                Vec3::new(-470.0, 142.0, 395.0),
            ],
            15.0,
            8.0,
            4.5,
        );

        // Western Mesa → City Spire (city center 0,0).
        push_chain(
            &mut rings,
            "mesa_spire_run",
            &[
                Vec3::new(-300.0, 118.0, 250.0),
                Vec3::new(-110.0, 102.0, 75.0),
            ],
            13.0,
            9.5,
            5.0,
        );

        // City Spire → Harbor Lighthouse bluff (510,360).
        push_chain(
            &mut rings,
            "spire_lighthouse_glide",
            &[Vec3::new(200.0, 86.0, 170.0), Vec3::new(460.0, 68.0, 335.0)],
            13.0,
            9.0,
            4.0,
        );

        // Whisperwood Forest canopy arc (forest center -420,-340; canopy ~45-60 m).
        push_chain(
            &mut rings,
            "forest_canopy_arc",
            &[
                Vec3::new(-540.0, 62.0, -250.0),
                Vec3::new(-430.0, 74.0, -365.0),
                Vec3::new(-290.0, 64.0, -420.0),
            ],
            12.0,
            8.5,
            5.5,
        );

        Self { rings }
    }

    /// Advances every ring cooldown by `dt` seconds.
    pub fn tick(&mut self, dt: f32) {
        let dt = dt.max(0.0);
        for ring in &mut self.rings {
            ring.cooldown_remaining = (ring.cooldown_remaining - dt).max(0.0);
        }
    }

    pub fn find(&self, id: &str) -> Option<&SkyBoostRing> {
        self.rings.iter().find(|r| r.id == id)
    }

    pub fn rings_in_group<'a>(&'a self, group: &'a str) -> impl Iterator<Item = &'a SkyBoostRing> {
        self.rings.iter().filter(move |r| r.chain_group == group)
    }
}

/// Per-rider flight combo tracking.
#[derive(Component, Debug, Clone, Default)]
pub struct SkyComboState {
    pub chain_count: u32,
    /// Seconds remaining in the current combo window (0 = no active combo).
    pub combo_timer: f32,
    pub best_chain: u32,
    pub total_rings_passed: u32,
    /// Continuous seconds spent grounded since the last ring.
    pub grounded_time: f32,
}

impl SkyComboState {
    /// Smoothly scales from `1.0` (no chain) to [`MAX_COMBO_MULTIPLIER`] at
    /// [`COMBO_SATURATION_CHAIN`] rings, using a smoothstep curve.
    pub fn combo_speed_multiplier(&self) -> f32 {
        let t = (self.chain_count as f32 / COMBO_SATURATION_CHAIN as f32).clamp(0.0, 1.0);
        let s = t * t * (3.0 - 2.0 * t);
        1.0 + (MAX_COMBO_MULTIPLIER - 1.0) * s
    }

    pub fn reset_chain(&mut self) {
        self.chain_count = 0;
        self.combo_timer = 0.0;
    }

    /// Advances the combo window and ground-contact timers.
    pub fn tick(&mut self, grounded: bool, dt: f32) {
        let dt = dt.max(0.0);
        if grounded {
            self.grounded_time += dt;
        } else {
            self.grounded_time = 0.0;
        }
        if self.chain_count > 0 {
            self.combo_timer = (self.combo_timer - dt).max(0.0);
            if self.combo_timer <= 0.0 || self.grounded_time >= GROUND_BREAK_SECS {
                self.reset_chain();
            }
        }
    }

    fn register_pass(&mut self) {
        self.chain_count += 1;
        self.total_rings_passed += 1;
        self.best_chain = self.best_chain.max(self.chain_count);
        self.combo_timer = COMBO_WINDOW_SECS;
        self.grounded_time = 0.0;
    }
}

/// Emitted when a rider flies through a ready ring.
#[derive(Debug, Clone, PartialEq)]
pub struct SkyRingPassEvent {
    pub ring_id: String,
    pub chain_group: String,
    pub chain_count: u32,
    pub combo_multiplier: f32,
    pub speed_after: f32,
    /// Radial distance of the crossing point from the ring center (0 = perfect bullseye).
    pub radial_offset: f32,
}

/// Ticks timers, then tests the motion segment `prev_pos → kin.position` against every
/// ready ring. The earliest crossed ring fires: speed boost (scaled by combo), gentle
/// lift, chain increment and a [`RING_COOLDOWN_SECS`] cooldown on that ring.
pub fn check_sky_rings(
    prev_pos: Vec3,
    kin: &mut HoverKinematics,
    max_speed: f32,
    combo: &mut SkyComboState,
    network: &mut SkyRingNetwork,
    dt: f32,
) -> Option<SkyRingPassEvent> {
    network.tick(dt);
    combo.tick(kin.grounded, dt);

    let cur = kin.position;
    if !prev_pos.is_finite() || !cur.is_finite() {
        return None;
    }

    let (idx, _, radial) = network
        .rings
        .iter()
        .enumerate()
        .filter(|(_, r)| r.is_ready())
        .filter_map(|(i, r)| r.segment_crossing(prev_pos, cur).map(|(t, d)| (i, t, d)))
        .min_by(|a, b| a.1.total_cmp(&b.1))?;

    combo.register_pass();
    let multiplier = combo.combo_speed_multiplier();

    let ring = &mut network.rings[idx];
    ring.cooldown_remaining = RING_COOLDOWN_SECS;

    let speed_cap = max_speed.max(0.0) * 1.15 * multiplier;
    let boosted = kin.forward_speed + ring.speed_boost * multiplier;
    kin.forward_speed = boosted.min(speed_cap).max(kin.forward_speed);
    kin.vertical_velocity =
        (kin.vertical_velocity.max(0.0) + ring.lift_impulse).min(MAX_VERTICAL_VELOCITY);
    kin.grounded = false;
    kin.boost_flash = 1.0;

    Some(SkyRingPassEvent {
        ring_id: ring.id.clone(),
        chain_group: ring.chain_group.clone(),
        chain_count: combo.chain_count,
        combo_multiplier: multiplier,
        speed_after: kin.forward_speed,
        radial_offset: radial,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAX_SPEED: f32 = 60.0;
    const DT: f32 = 1.0 / 60.0;

    fn test_ring(id: &str, center: Vec3) -> SkyBoostRing {
        SkyBoostRing::new(id, center, Vec3::NEG_Z, 10.0, 8.0, 5.0, "test")
    }

    fn single_ring_network() -> SkyRingNetwork {
        SkyRingNetwork {
            rings: vec![test_ring("r1", Vec3::new(0.0, 50.0, 0.0))],
        }
    }

    fn flyer(pos: Vec3, speed: f32) -> HoverKinematics {
        let mut kin = HoverKinematics::at_spawn(pos, 0.0);
        kin.grounded = false;
        kin.forward_speed = speed;
        kin
    }

    /// Moves `kin` from its current position to `to` and runs the detector.
    fn fly(
        kin: &mut HoverKinematics,
        to: Vec3,
        combo: &mut SkyComboState,
        net: &mut SkyRingNetwork,
        dt: f32,
    ) -> Option<SkyRingPassEvent> {
        let prev = kin.position;
        kin.position = to;
        check_sky_rings(prev, kin, MAX_SPEED, combo, net, dt)
    }

    #[test]
    fn crossing_ring_center_triggers_boost_and_lift() {
        let mut net = single_ring_network();
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 1.0), 30.0);
        let ev = fly(
            &mut kin,
            Vec3::new(0.0, 50.0, -1.0),
            &mut combo,
            &mut net,
            DT,
        )
        .expect("should pass ring");
        assert_eq!(ev.ring_id, "r1");
        assert!(ev.radial_offset < 1e-4);
        assert!(kin.forward_speed > 30.0);
        assert!(kin.vertical_velocity >= 5.0 - 1e-4);
        assert!(!kin.grounded);
        assert_eq!(kin.boost_flash, 1.0);
        assert_eq!(combo.chain_count, 1);
        assert_eq!(combo.total_rings_passed, 1);
    }

    #[test]
    fn passing_outside_radius_misses() {
        let mut net = single_ring_network();
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(10.5, 50.0, 1.0), 30.0);
        assert!(
            fly(
                &mut kin,
                Vec3::new(10.5, 50.0, -1.0),
                &mut combo,
                &mut net,
                DT
            )
            .is_none()
        );
        assert_eq!(kin.forward_speed, 30.0);
        assert_eq!(combo.chain_count, 0);
    }

    #[test]
    fn segment_not_reaching_plane_misses() {
        let mut net = single_ring_network();
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 3.0), 30.0);
        assert!(
            fly(
                &mut kin,
                Vec3::new(0.0, 50.0, 0.5),
                &mut combo,
                &mut net,
                DT
            )
            .is_none()
        );
    }

    #[test]
    fn fast_diagonal_crossing_near_rim_hits() {
        let ring = test_ring("r", Vec3::ZERO);
        // Large step (tunneling-safe): crosses plane at x = 9.0 inside radius 10.
        let hit = ring.segment_crossing(Vec3::new(4.0, 0.0, 20.0), Vec3::new(14.0, 0.0, -20.0));
        let (t, radial) = hit.expect("diagonal crossing inside rim");
        assert!((t - 0.5).abs() < 1e-5);
        assert!((radial - 9.0).abs() < 1e-4);
    }

    #[test]
    fn cooldown_blocks_double_trigger() {
        let mut net = single_ring_network();
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 1.0), 30.0);
        assert!(
            fly(
                &mut kin,
                Vec3::new(0.0, 50.0, -1.0),
                &mut combo,
                &mut net,
                DT
            )
            .is_some()
        );
        // Fly back through immediately: blocked by cooldown.
        assert!(
            fly(
                &mut kin,
                Vec3::new(0.0, 50.0, 1.0),
                &mut combo,
                &mut net,
                DT
            )
            .is_none()
        );
        assert_eq!(combo.chain_count, 1);
        // After the cooldown elapses, the ring is ready again.
        assert!(
            fly(
                &mut kin,
                Vec3::new(0.0, 50.0, 2.0),
                &mut combo,
                &mut net,
                2.6
            )
            .is_none()
        );
        assert!(net.rings[0].is_ready());
        assert!(
            fly(
                &mut kin,
                Vec3::new(0.0, 50.0, -1.0),
                &mut combo,
                &mut net,
                DT
            )
            .is_some()
        );
        assert_eq!(combo.chain_count, 2);
    }

    #[test]
    fn chaining_three_rings_increments_combo_multiplier() {
        let mut net = SkyRingNetwork {
            rings: vec![
                test_ring("a", Vec3::new(0.0, 50.0, 0.0)),
                test_ring("b", Vec3::new(0.0, 50.0, -40.0)),
                test_ring("c", Vec3::new(0.0, 50.0, -80.0)),
            ],
        };
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 5.0), 30.0);
        let mut last_mult = combo.combo_speed_multiplier();
        assert_eq!(last_mult, 1.0);
        for (i, z) in [-5.0, -45.0, -85.0].into_iter().enumerate() {
            let ev = fly(&mut kin, Vec3::new(0.0, 50.0, z), &mut combo, &mut net, 1.0)
                .expect("each ring should fire");
            assert_eq!(ev.chain_count, i as u32 + 1);
            assert!(ev.combo_multiplier > last_mult);
            last_mult = ev.combo_multiplier;
        }
        assert_eq!(combo.chain_count, 3);
        assert_eq!(combo.best_chain, 3);
        assert!(combo.combo_speed_multiplier() > 1.0);
        assert!(combo.combo_speed_multiplier() < MAX_COMBO_MULTIPLIER);
    }

    #[test]
    fn combo_multiplier_saturates_at_max() {
        let combo = SkyComboState {
            chain_count: 50,
            ..Default::default()
        };
        assert!((combo.combo_speed_multiplier() - MAX_COMBO_MULTIPLIER).abs() < 1e-6);
        let mut prev = 1.0;
        for chain in 1..=COMBO_SATURATION_CHAIN {
            let m = SkyComboState {
                chain_count: chain,
                ..Default::default()
            }
            .combo_speed_multiplier();
            assert!(m >= prev && m <= MAX_COMBO_MULTIPLIER + 1e-6);
            prev = m;
        }
    }

    #[test]
    fn combo_timer_expires_cleanly() {
        let mut net = single_ring_network();
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 1.0), 30.0);
        fly(
            &mut kin,
            Vec3::new(0.0, 50.0, -1.0),
            &mut combo,
            &mut net,
            DT,
        )
        .unwrap();
        assert_eq!(combo.combo_timer, COMBO_WINDOW_SECS);
        // Cruise in the air for 5.9 s: chain survives.
        combo.tick(false, 5.9);
        assert_eq!(combo.chain_count, 1);
        combo.tick(false, 0.2);
        assert_eq!(combo.chain_count, 0);
        assert_eq!(combo.combo_timer, 0.0);
        assert_eq!(combo.best_chain, 1);
        assert_eq!(combo.total_rings_passed, 1);
        assert_eq!(combo.combo_speed_multiplier(), 1.0);
    }

    #[test]
    fn prolonged_ground_contact_breaks_chain() {
        let mut combo = SkyComboState {
            chain_count: 4,
            combo_timer: COMBO_WINDOW_SECS,
            ..Default::default()
        };
        combo.tick(true, 1.0);
        assert_eq!(combo.chain_count, 4, "brief touch-down keeps chain");
        combo.tick(false, DT);
        combo.tick(true, 1.0);
        assert_eq!(combo.chain_count, 4, "ground timer resets when airborne");
        combo.tick(true, 0.6);
        assert_eq!(combo.chain_count, 0);
    }

    #[test]
    fn speed_boost_respects_combo_cap() {
        let mut net = single_ring_network();
        net.rings[0].speed_boost = 500.0;
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 1.0), 30.0);
        let ev = fly(
            &mut kin,
            Vec3::new(0.0, 50.0, -1.0),
            &mut combo,
            &mut net,
            DT,
        )
        .unwrap();
        let cap = MAX_SPEED * 1.15 * ev.combo_multiplier;
        assert!((kin.forward_speed - cap).abs() < 1e-3);
        assert!(kin.vertical_velocity <= MAX_VERTICAL_VELOCITY);
    }

    #[test]
    fn earliest_ring_along_segment_fires_first() {
        let mut net = SkyRingNetwork {
            rings: vec![
                test_ring("far", Vec3::new(0.0, 50.0, -10.0)),
                test_ring("near", Vec3::new(0.0, 50.0, -2.0)),
            ],
        };
        let mut combo = SkyComboState::default();
        let mut kin = flyer(Vec3::new(0.0, 50.0, 0.0), 30.0);
        let ev = fly(
            &mut kin,
            Vec3::new(0.0, 50.0, -12.0),
            &mut combo,
            &mut net,
            DT,
        )
        .unwrap();
        assert_eq!(ev.ring_id, "near");
    }

    #[test]
    fn all_sixteen_default_rings_finite_and_valid() {
        let net = SkyRingNetwork::mega_island_defaults();
        assert_eq!(net.rings.len(), 16);
        let mut ids: Vec<&str> = net.rings.iter().map(|r| r.id.as_str()).collect();
        ids.sort_unstable();
        ids.dedup();
        assert_eq!(ids.len(), 16, "ring ids must be unique");
        for ring in &net.rings {
            assert!(ring.is_valid(), "invalid ring {ring:?}");
            assert!(ring.is_ready());
            // Inside the 800 m island radius and well above sea level.
            assert!(Vec2::new(ring.center.x, ring.center.z).length() < 800.0);
            assert!(ring.center.y > 40.0 && ring.center.y < 250.0);
        }
        for group in [
            "volcano_updraft",
            "glacier_skijump",
            "citadel_mesa_dive",
            "mesa_spire_run",
            "spire_lighthouse_glide",
            "forest_canopy_arc",
        ] {
            assert!(net.rings_in_group(group).count() >= 2, "{group}");
        }
        assert!(net.find("volcano_updraft_1").is_some());
    }

    #[test]
    fn default_highway_normals_follow_flight_path() {
        let mut net = SkyRingNetwork::mega_island_defaults();
        let centers: Vec<Vec3> = net
            .rings_in_group("volcano_updraft")
            .map(|r| r.center)
            .collect();
        let dir = (centers[1] - centers[0]).normalize();
        assert!(net.find("volcano_updraft_1").unwrap().normal.dot(dir) > 0.9);
        // Flying the highway straight through each ring center fires every ring.
        let mut combo = SkyComboState::default();
        let mut kin = flyer(centers[0] - dir * 5.0, 40.0);
        for c in &centers {
            let to = *c + (*c - kin.position).normalize() * 3.0;
            assert!(fly(&mut kin, to, &mut combo, &mut net, 0.5).is_some());
        }
        assert_eq!(combo.chain_count, 3);
    }
}
