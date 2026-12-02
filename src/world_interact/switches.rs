//! Interactive switches, drawbridges and hard-light energy bridges.
//!
//! Riders trip [`WorldSwitch`]es (floor pads, aerial rings, spin levers) which
//! deploy linked [`DynamicBridge`]s across chasms, harbors and sky gaps on the
//! mega island. Timed switches retract their bridge when the countdown expires;
//! permanent switches (`active_duration_secs == 0.0`) toggle on each fresh entry.
//!
//! Everything here is pure, deterministic math over plain values — no rendering,
//! no OS APIs — so it runs identically on native and `wasm32-unknown-unknown`
//! and is covered headlessly by `cargo test`.

use bevy::prelude::*;

/// Minimum `deploy_fraction` at which a bridge deck counts as drivable.
pub const BRIDGE_CROSSABLE_FRACTION: f32 = 0.75;
/// How far below the rider (world units) a deck may still be sampled, i.e. the
/// rider may be at most this much *below* the deck surface and still snap up.
pub const BRIDGE_STEP_UP: f32 = 1.5;
/// How far above a deck (world units) the rider may hover and still sample it.
pub const BRIDGE_MAX_DROP: f32 = 12.0;

/// How a switch is triggered.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SwitchKind {
    /// Ground pad: drive over it.
    FloorPad,
    /// Floating ring: fly or glide through it.
    AerialRing,
    /// Lever that only responds to a Quick-Spin attack inside its radius.
    SpinLever,
}

/// Visual / behavioral flavor of a bridge.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BridgeKind {
    /// Glowing projected deck that fades in along its length.
    HardLightEnergy,
    /// Hinged wooden drawbridge that swings down.
    TimberDrawbridge,
    /// Heavy hydraulic gate / deck that slides into place.
    HydraulicGate,
}

impl BridgeKind {
    /// Default deploy speed (fraction of full deployment per second).
    pub fn default_deploy_speed(self) -> f32 {
        match self {
            BridgeKind::HardLightEnergy => 2.0,
            BridgeKind::TimberDrawbridge => 0.6,
            BridgeKind::HydraulicGate => 0.4,
        }
    }
}

/// A trigger in the world that deploys a target bridge.
#[derive(Component, Debug, Clone)]
pub struct WorldSwitch {
    pub id: String,
    pub kind: SwitchKind,
    pub position: Vec3,
    pub trigger_radius: f32,
    pub target_bridge_id: String,
    /// Seconds the bridge stays deployed after a press; `0.0` = permanent toggle.
    pub active_duration_secs: f32,
    /// Countdown for timed switches (unused for permanent toggles).
    pub remaining_secs: f32,
    pub pressed: bool,
    /// Whether the rider was inside the trigger last step (edge detection so a
    /// permanent toggle does not flip every frame while the rider sits on it).
    pub rider_inside: bool,
}

impl WorldSwitch {
    pub fn new(
        id: impl Into<String>,
        kind: SwitchKind,
        position: Vec3,
        trigger_radius: f32,
        target_bridge_id: impl Into<String>,
        active_duration_secs: f32,
    ) -> Self {
        Self {
            id: id.into(),
            kind,
            position,
            trigger_radius,
            target_bridge_id: target_bridge_id.into(),
            active_duration_secs,
            remaining_secs: 0.0,
            pressed: false,
            rider_inside: false,
        }
    }

    /// True when this switch never times out and instead toggles on re-entry.
    pub fn is_permanent(&self) -> bool {
        self.active_duration_secs <= 0.0
    }

    /// Whether the rider at `rider_pos` currently satisfies this switch's trigger.
    pub fn is_triggered_by(&self, rider_pos: Vec3, is_spinning: bool) -> bool {
        let in_range =
            rider_pos.distance_squared(self.position) <= self.trigger_radius * self.trigger_radius;
        match self.kind {
            SwitchKind::FloorPad | SwitchKind::AerialRing => in_range,
            SwitchKind::SpinLever => in_range && is_spinning,
        }
    }
}

/// A bridge deck spanning `start` → `end` that extends as `deploy_fraction` rises.
#[derive(Component, Debug, Clone)]
pub struct DynamicBridge {
    pub id: String,
    pub kind: BridgeKind,
    pub start: Vec3,
    pub end: Vec3,
    pub width: f32,
    /// `0.0` fully retracted → `1.0` fully deployed.
    pub deploy_fraction: f32,
    /// Fraction of full deployment gained/lost per second.
    pub deploy_speed: f32,
    pub is_active: bool,
}

impl DynamicBridge {
    pub fn new(
        id: impl Into<String>,
        kind: BridgeKind,
        start: Vec3,
        end: Vec3,
        width: f32,
    ) -> Self {
        Self {
            id: id.into(),
            kind,
            start,
            end,
            width,
            deploy_fraction: 0.0,
            deploy_speed: kind.default_deploy_speed(),
            is_active: false,
        }
    }

    /// Whether the deck is extended far enough to drive on.
    pub fn is_crossable(&self) -> bool {
        self.deploy_fraction >= BRIDGE_CROSSABLE_FRACTION
    }

    /// Horizontal span length in world units.
    pub fn span_length(&self) -> f32 {
        self.start.distance(self.end)
    }

    /// Deck height under `pos` if `pos` is horizontally within the span footprint
    /// (ignores deployment state).
    pub fn deck_height_at(&self, pos: Vec3) -> Option<f32> {
        let a = Vec2::new(self.start.x, self.start.z);
        let b = Vec2::new(self.end.x, self.end.z);
        let p = Vec2::new(pos.x, pos.z);
        let ab = b - a;
        let len_sq = ab.length_squared();
        if len_sq <= f32::EPSILON {
            return None;
        }
        let t = (p - a).dot(ab) / len_sq;
        if !(0.0..=1.0).contains(&t) {
            return None;
        }
        let closest = a + ab * t;
        if p.distance(closest) > self.width * 0.5 {
            return None;
        }
        Some(self.start.y + (self.end.y - self.start.y) * t)
    }

    /// Move `deploy_fraction` toward its target (1 when active, 0 when not).
    pub fn step(&mut self, dt: f32) {
        let target = if self.is_active { 1.0 } else { 0.0 };
        let max_delta = self.deploy_speed.max(0.0) * dt.max(0.0);
        let delta = (target - self.deploy_fraction).clamp(-max_delta, max_delta);
        self.deploy_fraction = (self.deploy_fraction + delta).clamp(0.0, 1.0);
    }
}

/// Outcomes of a simulation step, for audio/VFX/UI systems to react to.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SwitchEvent {
    /// A switch was pressed and its bridge began (or kept) deploying.
    Activated {
        switch_id: String,
        bridge_id: String,
    },
    /// A bridge lost all its holding switches and began retracting.
    Expired { bridge_id: String },
}

/// All switches and bridges on the island.
#[derive(Resource, Debug, Clone, Default)]
pub struct SwitchBridgeNetwork {
    pub switches: Vec<WorldSwitch>,
    pub bridges: Vec<DynamicBridge>,
}

impl SwitchBridgeNetwork {
    pub fn bridge(&self, id: &str) -> Option<&DynamicBridge> {
        self.bridges.iter().find(|b| b.id == id)
    }

    pub fn switch(&self, id: &str) -> Option<&WorldSwitch> {
        self.switches.iter().find(|s| s.id == id)
    }

    /// Six themed switch → bridge pairs spread across the 1,600 m mega island
    /// (coordinates lie within ±800 m on X/Z).
    pub fn mega_island_defaults() -> Self {
        let mut network = Self::default();
        let mut add = |switch: WorldSwitch, bridge: DynamicBridge| {
            network.switches.push(switch);
            network.bridges.push(bridge);
        };

        // 1. City rooftop hard-light skybridge between two towers (spin lever on the roof).
        add(
            WorldSwitch::new(
                "city_rooftop_lever",
                SwitchKind::SpinLever,
                Vec3::new(-420.0, 62.0, 310.0),
                4.0,
                "city_rooftop_skybridge",
                20.0,
            ),
            DynamicBridge::new(
                "city_rooftop_skybridge",
                BridgeKind::HardLightEnergy,
                Vec3::new(-410.0, 60.0, 300.0),
                Vec3::new(-330.0, 60.0, 300.0),
                8.0,
            ),
        );

        // 2. Volcano lava-chasm energy bridge (floor pad at the crater rim).
        add(
            WorldSwitch::new(
                "volcano_rim_pad",
                SwitchKind::FloorPad,
                Vec3::new(520.0, 84.0, -480.0),
                5.0,
                "volcano_lava_bridge",
                15.0,
            ),
            DynamicBridge::new(
                "volcano_lava_bridge",
                BridgeKind::HardLightEnergy,
                Vec3::new(530.0, 82.0, -470.0),
                Vec3::new(600.0, 90.0, -420.0),
                10.0,
            ),
        );

        // 3. Harbor timber drawbridge across the boat channel (permanent toggle).
        add(
            WorldSwitch::new(
                "harbor_dock_pad",
                SwitchKind::FloorPad,
                Vec3::new(160.0, 3.0, 690.0),
                6.0,
                "harbor_drawbridge",
                0.0,
            ),
            DynamicBridge::new(
                "harbor_drawbridge",
                BridgeKind::TimberDrawbridge,
                Vec3::new(170.0, 4.0, 700.0),
                Vec3::new(230.0, 4.0, 700.0),
                12.0,
            ),
        );

        // 4. Forest ruins vault gate (spin lever hidden among the ruins, permanent).
        add(
            WorldSwitch::new(
                "forest_ruins_lever",
                SwitchKind::SpinLever,
                Vec3::new(-560.0, 18.0, -220.0),
                4.0,
                "forest_vault_gate",
                0.0,
            ),
            DynamicBridge::new(
                "forest_vault_gate",
                BridgeKind::HydraulicGate,
                Vec3::new(-570.0, 16.0, -235.0),
                Vec3::new(-570.0, 16.0, -275.0),
                14.0,
            ),
        );

        // 5. Glacier ice bridge over the crevasse (aerial ring above the ice shelf).
        add(
            WorldSwitch::new(
                "glacier_ice_ring",
                SwitchKind::AerialRing,
                Vec3::new(-260.0, 120.0, -680.0),
                7.0,
                "glacier_ice_bridge",
                25.0,
            ),
            DynamicBridge::new(
                "glacier_ice_bridge",
                BridgeKind::HydraulicGate,
                Vec3::new(-300.0, 95.0, -650.0),
                Vec3::new(-200.0, 98.0, -650.0),
                9.0,
            ),
        );

        // 6. Sky citadel rainbow bridge (high aerial ring, long hard-light span).
        add(
            WorldSwitch::new(
                "sky_citadel_ring",
                SwitchKind::AerialRing,
                Vec3::new(40.0, 260.0, 40.0),
                10.0,
                "sky_rainbow_bridge",
                30.0,
            ),
            DynamicBridge::new(
                "sky_rainbow_bridge",
                BridgeKind::HardLightEnergy,
                Vec3::new(60.0, 240.0, 60.0),
                Vec3::new(220.0, 250.0, 180.0),
                10.0,
            ),
        );

        network
    }
}

/// Advance every switch and bridge by `dt` seconds for a rider at `rider_pos`.
///
/// * Timed switches start/refresh their countdown on contact and release when it hits zero.
/// * Permanent switches (`active_duration_secs == 0.0`) toggle on each fresh entry.
/// * A bridge is active while any switch targeting it is pressed, and its
///   `deploy_fraction` eases toward 1 (active) or 0 (inactive) at `deploy_speed`.
pub fn step_switches_and_bridges(
    network: &mut SwitchBridgeNetwork,
    rider_pos: Vec3,
    is_spinning: bool,
    dt: f32,
) -> Vec<SwitchEvent> {
    let dt = dt.max(0.0);
    let mut events = Vec::new();

    for switch in &mut network.switches {
        let triggered = switch.is_triggered_by(rider_pos, is_spinning);
        let fresh_entry = triggered && !switch.rider_inside;

        if switch.is_permanent() {
            if fresh_entry {
                switch.pressed = !switch.pressed;
                if switch.pressed {
                    events.push(SwitchEvent::Activated {
                        switch_id: switch.id.clone(),
                        bridge_id: switch.target_bridge_id.clone(),
                    });
                }
            }
        } else if triggered {
            if !switch.pressed {
                events.push(SwitchEvent::Activated {
                    switch_id: switch.id.clone(),
                    bridge_id: switch.target_bridge_id.clone(),
                });
            }
            switch.pressed = true;
            switch.remaining_secs = switch.active_duration_secs;
        } else if switch.pressed {
            switch.remaining_secs -= dt;
            if switch.remaining_secs <= 0.0 {
                switch.remaining_secs = 0.0;
                switch.pressed = false;
            }
        }

        switch.rider_inside = triggered;
    }

    for bridge in &mut network.bridges {
        let held = network
            .switches
            .iter()
            .any(|s| s.pressed && s.target_bridge_id == bridge.id);
        if bridge.is_active && !held {
            events.push(SwitchEvent::Expired {
                bridge_id: bridge.id.clone(),
            });
        }
        bridge.is_active = held;
        bridge.step(dt);
    }

    events
}

/// Drivable deck height under `pos`, if a crossable bridge spans it.
///
/// Only bridges with `deploy_fraction >= 0.75` count, the rider must be within
/// the deck's width horizontally, and the deck must be near the rider vertically
/// (at most [`BRIDGE_STEP_UP`] above and [`BRIDGE_MAX_DROP`] below) so riders
/// passing far underneath are not teleported up. Overlapping decks return the highest.
pub fn sample_bridge_surface(network: &SwitchBridgeNetwork, pos: Vec3) -> Option<f32> {
    network
        .bridges
        .iter()
        .filter(|b| b.is_crossable())
        .filter_map(|b| b.deck_height_at(pos))
        .filter(|&y| y <= pos.y + BRIDGE_STEP_UP && y >= pos.y - BRIDGE_MAX_DROP)
        .reduce(f32::max)
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;
    const FAR: Vec3 = Vec3::new(10_000.0, 0.0, 10_000.0);

    fn single(kind: SwitchKind, duration: f32) -> SwitchBridgeNetwork {
        SwitchBridgeNetwork {
            switches: vec![WorldSwitch::new("s", kind, Vec3::ZERO, 3.0, "b", duration)],
            bridges: vec![DynamicBridge::new(
                "b",
                BridgeKind::HardLightEnergy,
                Vec3::new(0.0, 10.0, 0.0),
                Vec3::new(40.0, 10.0, 0.0),
                6.0,
            )],
        }
    }

    fn run(net: &mut SwitchBridgeNetwork, pos: Vec3, spin: bool, secs: f32) -> Vec<SwitchEvent> {
        let steps = (secs / DT).round() as usize;
        let mut all = Vec::new();
        for _ in 0..steps {
            all.extend(step_switches_and_bridges(net, pos, spin, DT));
        }
        all
    }

    #[test]
    fn floor_pad_activates_and_deploys_smoothly() {
        let mut net = single(SwitchKind::FloorPad, 10.0);
        let events = step_switches_and_bridges(&mut net, Vec3::ZERO, false, DT);
        assert_eq!(
            events,
            vec![SwitchEvent::Activated {
                switch_id: "s".into(),
                bridge_id: "b".into()
            }]
        );
        let b = net.bridge("b").unwrap();
        assert!(b.is_active);
        // Partial, not instant.
        assert!(b.deploy_fraction > 0.0 && b.deploy_fraction < 0.1);
        let mut last = b.deploy_fraction;
        for _ in 0..30 {
            step_switches_and_bridges(&mut net, FAR, false, DT);
            let f = net.bridge("b").unwrap().deploy_fraction;
            assert!(f >= last);
            last = f;
        }
        run(&mut net, FAR, false, 1.0);
        assert!((net.bridge("b").unwrap().deploy_fraction - 1.0).abs() < 1e-5);
    }

    #[test]
    fn timed_bridge_retracts_after_duration() {
        let mut net = single(SwitchKind::FloorPad, 2.0);
        step_switches_and_bridges(&mut net, Vec3::ZERO, false, DT);
        let events = run(&mut net, FAR, false, 1.5);
        assert!(events.is_empty());
        assert!(net.bridge("b").unwrap().is_active);
        let events = run(&mut net, FAR, false, 0.6);
        assert_eq!(
            events,
            vec![SwitchEvent::Expired {
                bridge_id: "b".into()
            }]
        );
        assert!(!net.switch("s").unwrap().pressed);
        run(&mut net, FAR, false, 2.0);
        assert_eq!(net.bridge("b").unwrap().deploy_fraction, 0.0);
    }

    #[test]
    fn standing_on_timed_pad_refreshes_timer() {
        let mut net = single(SwitchKind::FloorPad, 1.0);
        let events = run(&mut net, Vec3::ZERO, false, 3.0);
        assert_eq!(events.len(), 1, "only one Activated while held");
        assert!(net.bridge("b").unwrap().is_active);
        assert!((net.switch("s").unwrap().remaining_secs - 1.0).abs() < 1e-6);
    }

    #[test]
    fn permanent_toggle_stays_until_reentry() {
        let mut net = single(SwitchKind::FloorPad, 0.0);
        let events = run(&mut net, Vec3::ZERO, false, 0.5);
        assert_eq!(events.len(), 1, "sitting on a toggle must not flicker");
        let events = run(&mut net, FAR, false, 60.0);
        assert!(events.is_empty());
        assert!(net.bridge("b").unwrap().is_active);
        assert!(net.bridge("b").unwrap().is_crossable());
        // Re-entry toggles it off.
        let events = step_switches_and_bridges(&mut net, Vec3::ZERO, false, DT);
        assert_eq!(
            events,
            vec![SwitchEvent::Expired {
                bridge_id: "b".into()
            }]
        );
        assert!(!net.bridge("b").unwrap().is_active);
    }

    #[test]
    fn spin_lever_requires_spin() {
        let mut net = single(SwitchKind::SpinLever, 5.0);
        let events = run(&mut net, Vec3::ZERO, false, 1.0);
        assert!(events.is_empty());
        assert!(!net.bridge("b").unwrap().is_active);
        let events = step_switches_and_bridges(&mut net, Vec3::ZERO, true, DT);
        assert_eq!(events.len(), 1);
        assert!(net.bridge("b").unwrap().is_active);
    }

    #[test]
    fn spin_outside_radius_does_nothing() {
        let mut net = single(SwitchKind::SpinLever, 5.0);
        let events = step_switches_and_bridges(&mut net, Vec3::new(5.0, 0.0, 0.0), true, DT);
        assert!(events.is_empty());
    }

    #[test]
    fn aerial_ring_uses_3d_distance() {
        let mut net = single(SwitchKind::AerialRing, 5.0);
        // Directly under the ring but too low.
        assert!(
            step_switches_and_bridges(&mut net, Vec3::new(0.0, -10.0, 0.0), false, DT).is_empty()
        );
        assert_eq!(
            step_switches_and_bridges(&mut net, Vec3::new(0.0, 2.0, 0.0), false, DT).len(),
            1
        );
    }

    #[test]
    fn surface_only_when_deployed() {
        let mut net = single(SwitchKind::FloorPad, 0.0);
        let on_deck = Vec3::new(20.0, 10.5, 0.0);
        assert_eq!(sample_bridge_surface(&net, on_deck), None);
        net.bridges[0].deploy_fraction = 0.74;
        assert_eq!(sample_bridge_surface(&net, on_deck), None);
        net.bridges[0].deploy_fraction = 0.75;
        assert_eq!(sample_bridge_surface(&net, on_deck), Some(10.0));
    }

    #[test]
    fn surface_respects_width_span_and_height() {
        let mut net = single(SwitchKind::FloorPad, 0.0);
        net.bridges[0].deploy_fraction = 1.0;
        // Inside half-width (3.0).
        assert_eq!(
            sample_bridge_surface(&net, Vec3::new(10.0, 10.0, 2.9)),
            Some(10.0)
        );
        // Outside width.
        assert_eq!(
            sample_bridge_surface(&net, Vec3::new(10.0, 10.0, 3.1)),
            None
        );
        // Beyond either end.
        assert_eq!(
            sample_bridge_surface(&net, Vec3::new(-1.0, 10.0, 0.0)),
            None
        );
        assert_eq!(
            sample_bridge_surface(&net, Vec3::new(41.0, 10.0, 0.0)),
            None
        );
        // Far below the deck: not snapped up.
        assert_eq!(sample_bridge_surface(&net, Vec3::new(10.0, 0.0, 0.0)), None);
    }

    #[test]
    fn sloped_deck_interpolates_height() {
        let mut net = single(SwitchKind::FloorPad, 0.0);
        net.bridges[0].end = Vec3::new(40.0, 20.0, 0.0);
        net.bridges[0].deploy_fraction = 1.0;
        let y = sample_bridge_surface(&net, Vec3::new(20.0, 15.0, 0.0)).unwrap();
        assert!((y - 15.0).abs() < 1e-4);
    }

    #[test]
    fn end_to_end_cross_after_pad() {
        let mut net = single(SwitchKind::FloorPad, 10.0);
        step_switches_and_bridges(&mut net, Vec3::ZERO, false, DT);
        run(&mut net, FAR, false, 0.6);
        assert!(sample_bridge_surface(&net, Vec3::new(20.0, 10.0, 0.0)).is_some());
    }

    #[test]
    fn negative_dt_is_ignored() {
        let mut net = single(SwitchKind::FloorPad, 1.0);
        step_switches_and_bridges(&mut net, Vec3::ZERO, false, DT);
        let f = net.bridges[0].deploy_fraction;
        step_switches_and_bridges(&mut net, FAR, false, -5.0);
        assert_eq!(net.bridges[0].deploy_fraction, f);
        assert!(net.switches[0].pressed);
    }

    #[test]
    fn mega_island_defaults_are_valid() {
        let net = SwitchBridgeNetwork::mega_island_defaults();
        assert_eq!(net.switches.len(), 6);
        assert_eq!(net.bridges.len(), 6);
        for s in &net.switches {
            assert!(
                net.bridge(&s.target_bridge_id).is_some(),
                "{} target missing",
                s.id
            );
            assert!(s.trigger_radius > 0.0);
            assert!(s.active_duration_secs >= 0.0);
            assert!(!s.pressed);
            assert!(s.position.x.abs() <= 800.0 && s.position.z.abs() <= 800.0);
        }
        for b in &net.bridges {
            assert!(b.width > 0.0 && b.deploy_speed > 0.0);
            assert!(b.span_length() > 10.0);
            assert_eq!(b.deploy_fraction, 0.0);
            assert!(!b.is_active);
            for p in [b.start, b.end] {
                assert!(p.x.abs() <= 800.0 && p.z.abs() <= 800.0);
            }
            assert_eq!(
                net.switches
                    .iter()
                    .filter(|s| s.target_bridge_id == b.id)
                    .count(),
                1
            );
        }
        let mut ids: Vec<_> = net.switches.iter().map(|s| s.id.as_str()).collect();
        ids.extend(net.bridges.iter().map(|b| b.id.as_str()));
        let n = ids.len();
        ids.sort_unstable();
        ids.dedup();
        assert_eq!(ids.len(), n, "ids must be unique");
        for kind in [
            SwitchKind::FloorPad,
            SwitchKind::AerialRing,
            SwitchKind::SpinLever,
        ] {
            assert!(net.switches.iter().any(|s| s.kind == kind));
        }
        for kind in [
            BridgeKind::HardLightEnergy,
            BridgeKind::TimberDrawbridge,
            BridgeKind::HydraulicGate,
        ] {
            assert!(net.bridges.iter().any(|b| b.kind == kind));
        }
    }

    #[test]
    fn every_default_bridge_is_drivable_once_deployed() {
        let mut net = SwitchBridgeNetwork::mega_island_defaults();
        for b in &mut net.bridges {
            b.deploy_fraction = 1.0;
        }
        for b in net.bridges.clone() {
            let mid = (b.start + b.end) * 0.5;
            let y = sample_bridge_surface(&net, mid).expect("midpoint drivable");
            assert!((y - mid.y).abs() < 1e-3);
        }
    }
}
