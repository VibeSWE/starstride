//! 1,600 m Mega-Island navigation minimap, compass and landmark radar.
//!
//! Pure, WASM-safe math (no OS APIs). Coordinates mirror
//! `tools/mega_island/mega_field.py`: +Y up, 1 unit = 1 m, North = -Z,
//! East = +X, playable island radius 800 m.
//!
//! Yaw convention (Bevy): `player_yaw` is a rotation about +Y in radians.
//! Yaw `0` faces North (-Z); positive yaw turns counter-clockwise when viewed
//! from above, i.e. toward West. Compass heading is therefore `-yaw`,
//! measured clockwise from North.

use bevy::prelude::*;

/// Playable Mega-Island radius in metres (`ISLAND_RADIUS` in `mega_field.py`).
pub const MEGA_ISLAND_RADIUS: f32 = 800.0;
/// Altitude of the floating Sky Citadel deck in metres.
pub const SKY_CITADEL_ALTITUDE: f32 = 165.0;
/// Altitude of the Crystal Cavern / Turbo Bunker corridor in metres.
pub const CAVERN_ALTITUDE: f32 = 9.15;

/// Category of a point of interest, used for icon / colour selection.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum PoiKind {
    Biome,
    Garage,
    StarCannon,
    SkyCitadel,
    RareCache,
    ActiveEvent,
    Ramp,
    Rail,
}

/// A named landmark in world space.
#[derive(Debug, Clone, PartialEq)]
pub struct WorldPoi {
    pub id: String,
    pub label: String,
    pub kind: PoiKind,
    pub position: Vec3,
}

impl WorldPoi {
    pub fn new(id: &str, label: &str, kind: PoiKind, position: Vec3) -> Self {
        Self {
            id: id.to_string(),
            label: label.to_string(),
            kind,
            position,
        }
    }
}

/// A projected marker ready for UI rendering. `norm_pos` lies in `[-1, 1]`
/// on both axes, with `+X` = right and `+Y` = up on screen.
#[derive(Debug, Clone, PartialEq)]
pub struct MinimapDot {
    pub label: String,
    pub kind: PoiKind,
    pub norm_pos: Vec2,
    /// Horizontal (XZ-plane) distance from the player in metres.
    pub distance_m: f32,
    /// `poi.y - player.y`; positive means the POI is above the player.
    pub altitude_delta: f32,
}

/// HUD compass snapshot.
#[derive(Debug, Clone, PartialEq)]
pub struct CompassReading {
    /// Clockwise from North, in `[0, 360)`.
    pub heading_deg: f32,
    pub cardinal: &'static str,
    pub nearest_garage: Option<(String, f32)>,
    pub nearest_cannon: Option<(String, f32)>,
    pub altitude_m: f32,
}

/// Registry of every navigable landmark on the island.
#[derive(Resource, Debug, Clone, Default)]
pub struct NavigationRadar {
    pub pois: Vec<WorldPoi>,
}

/// Horizontal distance between two points on the XZ plane.
#[inline]
pub fn horizontal_distance(a: Vec3, b: Vec3) -> f32 {
    Vec2::new(b.x - a.x, b.z - a.z).length()
}

/// Converts a Bevy yaw (radians) into a compass heading in `[0, 360)`.
pub fn yaw_to_heading_deg(player_yaw: f32) -> f32 {
    let h = (-player_yaw.to_degrees()).rem_euclid(360.0);
    // rem_euclid can return exactly 360.0 for tiny negative inputs.
    if h >= 360.0 { 0.0 } else { h }
}

/// 8-point cardinal for a heading in degrees (any range).
pub fn cardinal_from_heading(heading_deg: f32) -> &'static str {
    const NAMES: [&str; 8] = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
    let h = heading_deg.rem_euclid(360.0);
    let idx = ((h + 22.5) / 45.0).floor() as usize % 8;
    NAMES[idx]
}

/// Clamps a vector into the unit disc (keeps direction, preserves `[-1, 1]`).
fn clamp_to_unit_disc(v: Vec2) -> Vec2 {
    let len = v.length();
    if len > 1.0 { v / len } else { v }
}

impl NavigationRadar {
    pub fn new(pois: Vec<WorldPoi>) -> Self {
        Self { pois }
    }

    /// All 9 biomes, 9 garages and 8 Star Launch Cannons of the Mega-Island.
    pub fn mega_island_defaults() -> Self {
        use PoiKind::*;
        let p = WorldPoi::new;
        let pois = vec![
            // Biome centres (BIOME_CENTERS; x, z from mega_field.py).
            p("city", "Sunport City", Biome, Vec3::new(0.0, 12.0, 0.0)),
            p(
                "forest",
                "Elderwood Forest",
                Biome,
                Vec3::new(-420.0, 18.0, -340.0),
            ),
            p(
                "volcano",
                "Cinder Volcano",
                Biome,
                Vec3::new(430.0, 40.0, -340.0),
            ),
            p(
                "western",
                "Dustline Canyons",
                Biome,
                Vec3::new(-430.0, 20.0, 340.0),
            ),
            p(
                "harbor",
                "Tidewater Harbor",
                Biome,
                Vec3::new(420.0, 4.0, 350.0),
            ),
            p(
                "glacier",
                "Frostpeak Glacier",
                Biome,
                Vec3::new(0.0, 60.0, -540.0),
            ),
            p(
                "meadows",
                "Bloom Meadows",
                Biome,
                Vec3::new(0.0, 10.0, 520.0),
            ),
            p(
                "sky_citadel",
                "Sky Citadel",
                SkyCitadel,
                Vec3::new(0.0, SKY_CITADEL_ALTITUDE, -90.0),
            ),
            p(
                "cavern",
                "Undercroft Cavern",
                Biome,
                Vec3::new(0.0, CAVERN_ALTITUDE, -280.0),
            ),
            // Garages (GARAGE_ANCHORS).
            p(
                "city_turntable_garage",
                "City Turntable Garage",
                Garage,
                Vec3::new(125.0, 12.0, 82.0),
            ),
            p(
                "forest_root_vault",
                "Forest Root Vault",
                Garage,
                Vec3::new(-445.0, 18.0, -370.0),
            ),
            p(
                "volcano_forge_hangar",
                "Volcano Forge Hangar",
                Garage,
                Vec3::new(320.0, 30.0, -255.0),
            ),
            p(
                "western_roundhouse",
                "Western Roundhouse",
                Garage,
                Vec3::new(-330.0, 20.0, 290.0),
            ),
            p(
                "harbor_drydock",
                "Harbor Drydock",
                Garage,
                Vec3::new(370.0, 4.0, 390.0),
            ),
            p(
                "glacier_ice_chalet",
                "Glacier Ice Chalet",
                Garage,
                Vec3::new(-45.0, 55.0, -490.0),
            ),
            p(
                "meadows_barn_hangar",
                "Meadows Barn Hangar",
                Garage,
                Vec3::new(55.0, 10.0, 485.0),
            ),
            p(
                "cavern_turbo_bunker",
                "Cavern Turbo Bunker",
                Garage,
                Vec3::new(0.0, CAVERN_ALTITUDE, -280.0),
            ),
            p(
                "sky_vault_hangar",
                "Sky Vault Hangar",
                Garage,
                Vec3::new(0.0, SKY_CITADEL_ALTITUDE, -155.0),
            ),
            // Star Launch Cannons: ring of 8 at r = 600 m on each compass point.
            p(
                "cannon_n",
                "North Star Cannon",
                StarCannon,
                Vec3::new(0.0, 30.0, -600.0),
            ),
            p(
                "cannon_ne",
                "Northeast Star Cannon",
                StarCannon,
                Vec3::new(424.3, 30.0, -424.3),
            ),
            p(
                "cannon_e",
                "East Star Cannon",
                StarCannon,
                Vec3::new(600.0, 15.0, 0.0),
            ),
            p(
                "cannon_se",
                "Southeast Star Cannon",
                StarCannon,
                Vec3::new(424.3, 8.0, 424.3),
            ),
            p(
                "cannon_s",
                "South Star Cannon",
                StarCannon,
                Vec3::new(0.0, 10.0, 600.0),
            ),
            p(
                "cannon_sw",
                "Southwest Star Cannon",
                StarCannon,
                Vec3::new(-424.3, 20.0, 424.3),
            ),
            p(
                "cannon_w",
                "West Star Cannon",
                StarCannon,
                Vec3::new(-600.0, 15.0, 0.0),
            ),
            p(
                "cannon_nw",
                "Northwest Star Cannon",
                StarCannon,
                Vec3::new(-424.3, 20.0, -424.3),
            ),
        ];
        Self { pois }
    }

    pub fn add_poi(&mut self, poi: WorldPoi) {
        self.pois.push(poi);
    }

    /// Removes every POI with `id`; returns how many were removed.
    pub fn remove_poi(&mut self, id: &str) -> usize {
        let before = self.pois.len();
        self.pois.retain(|p| p.id != id);
        before - self.pois.len()
    }

    pub fn count_kind(&self, kind: PoiKind) -> usize {
        self.pois.iter().filter(|p| p.kind == kind).count()
    }

    fn dot(poi: &WorldPoi, player_pos: Vec3, norm_pos: Vec2) -> MinimapDot {
        MinimapDot {
            label: poi.label.clone(),
            kind: poi.kind,
            norm_pos,
            distance_m: horizontal_distance(player_pos, poi.position),
            altitude_delta: poi.position.y - player_pos.y,
        }
    }

    /// North-up full-island map. `norm_pos = (x / r, -z / r)` clamped to the
    /// unit disc, so East is right and North is up.
    pub fn project_world_minimap(&self, player_pos: Vec3, island_radius: f32) -> Vec<MinimapDot> {
        let r = island_radius.max(f32::EPSILON);
        self.pois
            .iter()
            .map(|poi| {
                let raw = Vec2::new(poi.position.x / r, -poi.position.z / r);
                Self::dot(poi, player_pos, clamp_to_unit_disc(raw))
            })
            .collect()
    }

    /// Normalised player marker on the north-up world map.
    pub fn player_world_marker(player_pos: Vec3, island_radius: f32) -> Vec2 {
        let r = island_radius.max(f32::EPSILON);
        clamp_to_unit_disc(Vec2::new(player_pos.x / r, -player_pos.z / r))
    }

    /// Heading-up radar centred on the player. Only POIs within `radar_range`
    /// (horizontal) are returned, sorted nearest first. Forward maps to `+Y`,
    /// the player's right to `+X`.
    pub fn project_local_radar(
        &self,
        player_pos: Vec3,
        player_yaw: f32,
        radar_range: f32,
    ) -> Vec<MinimapDot> {
        let range = radar_range.max(f32::EPSILON);
        let (s, c) = player_yaw.sin_cos();
        // Bevy: local -Z (forward) and +X (right) rotated by yaw about +Y.
        let forward = Vec2::new(-s, -c); // (x, z)
        let right = Vec2::new(c, -s); // (x, z)
        let mut dots: Vec<MinimapDot> = self
            .pois
            .iter()
            .filter(|poi| horizontal_distance(player_pos, poi.position) <= radar_range)
            .map(|poi| {
                let d = Vec2::new(poi.position.x - player_pos.x, poi.position.z - player_pos.z);
                let local = Vec2::new(d.dot(right), d.dot(forward)) / range;
                Self::dot(poi, player_pos, clamp_to_unit_disc(local))
            })
            .collect();
        dots.sort_by(|a, b| a.distance_m.total_cmp(&b.distance_m));
        dots
    }

    /// Nearest POI of `kind` by horizontal distance: `(label, metres)`.
    pub fn nearest_of_kind(&self, player_pos: Vec3, kind: PoiKind) -> Option<(String, f32)> {
        self.pois
            .iter()
            .filter(|p| p.kind == kind)
            .map(|p| (p, horizontal_distance(player_pos, p.position)))
            .min_by(|a, b| a.1.total_cmp(&b.1))
            .map(|(p, d)| (p.label.clone(), d))
    }

    pub fn compass_reading(&self, player_pos: Vec3, player_yaw: f32) -> CompassReading {
        let heading_deg = yaw_to_heading_deg(player_yaw);
        CompassReading {
            heading_deg,
            cardinal: cardinal_from_heading(heading_deg),
            nearest_garage: self.nearest_of_kind(player_pos, PoiKind::Garage),
            nearest_cannon: self.nearest_of_kind(player_pos, PoiKind::StarCannon),
            altitude_m: player_pos.y,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::f32::consts::{FRAC_PI_2, FRAC_PI_4, PI};

    const EPS: f32 = 1e-3;

    fn radar() -> NavigationRadar {
        NavigationRadar::mega_island_defaults()
    }

    /// Yaw that produces the given compass heading.
    fn yaw_for(heading_deg: f32) -> f32 {
        -heading_deg.to_radians()
    }

    #[test]
    fn defaults_have_expected_counts() {
        let r = radar();
        // 8 Biome entries + Sky Citadel = 9 biomes.
        assert_eq!(
            r.count_kind(PoiKind::Biome) + r.count_kind(PoiKind::SkyCitadel),
            9
        );
        assert_eq!(r.count_kind(PoiKind::Garage), 9);
        assert_eq!(r.count_kind(PoiKind::StarCannon), 8);
        assert_eq!(r.pois.len(), 26);
    }

    #[test]
    fn all_pois_inside_island() {
        for poi in &radar().pois {
            let d = Vec2::new(poi.position.x, poi.position.z).length();
            assert!(d <= MEGA_ISLAND_RADIUS, "{} outside island at {d}", poi.id);
        }
    }

    #[test]
    fn cardinals_for_all_eight_headings() {
        let expected = [
            (0.0, "N"),
            (45.0, "NE"),
            (90.0, "E"),
            (135.0, "SE"),
            (180.0, "S"),
            (225.0, "SW"),
            (270.0, "W"),
            (315.0, "NW"),
        ];
        let r = radar();
        for (h, name) in expected {
            let reading = r.compass_reading(Vec3::ZERO, yaw_for(h));
            assert_eq!(reading.cardinal, name, "heading {h}");
            assert!(
                (reading.heading_deg - h).abs() < EPS || (h == 0.0 && reading.heading_deg < EPS)
            );
        }
    }

    #[test]
    fn cardinal_boundaries_and_wraparound() {
        assert_eq!(cardinal_from_heading(22.4), "N");
        assert_eq!(cardinal_from_heading(22.6), "NE");
        assert_eq!(cardinal_from_heading(337.6), "N");
        assert_eq!(cardinal_from_heading(-90.0), "W");
        assert_eq!(cardinal_from_heading(720.0 + 90.0), "E");
    }

    #[test]
    fn yaw_conventions_match_bevy() {
        // Yaw 0 faces -Z (North); +90° yaw turns toward West.
        assert!(yaw_to_heading_deg(0.0).abs() < EPS);
        assert!((yaw_to_heading_deg(FRAC_PI_2) - 270.0).abs() < EPS);
        assert!((yaw_to_heading_deg(-FRAC_PI_2) - 90.0).abs() < EPS);
        assert!((yaw_to_heading_deg(PI) - 180.0).abs() < EPS);
        let h = yaw_to_heading_deg(-1e-9);
        assert!((0.0..360.0).contains(&h));
        // Cross-check with a real Bevy transform.
        let fwd = Transform::from_rotation(Quat::from_rotation_y(-FRAC_PI_2)).forward();
        assert!((fwd.x - 1.0).abs() < EPS, "yaw -90° should face East (+X)");
    }

    #[test]
    fn world_projection_within_bounds() {
        let mut r = radar();
        // Far-offshore POI must still clamp into the unit disc.
        r.add_poi(WorldPoi::new(
            "buoy",
            "Buoy",
            PoiKind::RareCache,
            Vec3::new(5000.0, 0.0, -5000.0),
        ));
        let dots = r.project_world_minimap(Vec3::new(10.0, 5.0, 10.0), MEGA_ISLAND_RADIUS);
        assert_eq!(dots.len(), r.pois.len());
        for d in &dots {
            assert!(d.norm_pos.x >= -1.0 && d.norm_pos.x <= 1.0, "{}", d.label);
            assert!(d.norm_pos.y >= -1.0 && d.norm_pos.y <= 1.0, "{}", d.label);
            assert!(d.norm_pos.length() <= 1.0 + EPS);
        }
    }

    #[test]
    fn world_projection_is_north_up_east_right() {
        let dots = radar().project_world_minimap(Vec3::ZERO, MEGA_ISLAND_RADIUS);
        let find = |label: &str| dots.iter().find(|d| d.label == label).unwrap();
        let n = find("North Star Cannon");
        assert!(n.norm_pos.x.abs() < EPS && (n.norm_pos.y - 0.75).abs() < EPS);
        let e = find("East Star Cannon");
        assert!((e.norm_pos.x - 0.75).abs() < EPS && e.norm_pos.y.abs() < EPS);
        let city = find("Sunport City");
        assert!(city.norm_pos.length() < EPS);
        assert!((n.distance_m - 600.0).abs() < EPS);
    }

    #[test]
    fn local_radar_forward_poi_maps_to_plus_y() {
        let player = Vec3::new(0.0, 12.0, 0.0);
        let r = NavigationRadar::new(vec![WorldPoi::new(
            "east",
            "East Marker",
            PoiKind::Ramp,
            Vec3::new(100.0, 12.0, 0.0),
        )]);
        // Facing East (heading 90): POI straight ahead -> +Y.
        let ahead = r.project_local_radar(player, yaw_for(90.0), 200.0);
        assert_eq!(ahead.len(), 1);
        assert!(ahead[0].norm_pos.x.abs() < EPS);
        assert!((ahead[0].norm_pos.y - 0.5).abs() < EPS);
        // Facing North: East POI is on the right -> +X.
        let right = r.project_local_radar(player, yaw_for(0.0), 200.0);
        assert!((right[0].norm_pos.x - 0.5).abs() < EPS && right[0].norm_pos.y.abs() < EPS);
        // Facing South: East POI on the left -> -X.
        let left = r.project_local_radar(player, yaw_for(180.0), 200.0);
        assert!((left[0].norm_pos.x + 0.5).abs() < EPS);
        // Facing West: behind -> -Y.
        let behind = r.project_local_radar(player, yaw_for(270.0), 200.0);
        assert!((behind[0].norm_pos.y + 0.5).abs() < EPS);
    }

    #[test]
    fn local_radar_diagonal_rotation() {
        let r = NavigationRadar::new(vec![WorldPoi::new(
            "ne",
            "NE",
            PoiKind::Rail,
            Vec3::new(70.710_68, 0.0, -70.710_68),
        )]);
        let dots = r.project_local_radar(Vec3::ZERO, -FRAC_PI_4, 100.0);
        assert!(dots[0].norm_pos.x.abs() < EPS);
        assert!((dots[0].norm_pos.y - 1.0).abs() < EPS);
    }

    #[test]
    fn local_radar_filters_range_and_sorts() {
        let player = Vec3::new(125.0, 12.0, 60.0);
        let dots = radar().project_local_radar(player, 0.3, 200.0);
        assert!(!dots.is_empty());
        assert_eq!(dots[0].label, "City Turntable Garage");
        for w in dots.windows(2) {
            assert!(w[0].distance_m <= w[1].distance_m);
        }
        for d in &dots {
            assert!(d.distance_m <= 200.0);
            assert!(d.norm_pos.length() <= 1.0 + EPS);
        }
        assert!(dots.iter().all(|d| d.label != "North Star Cannon"));
    }

    #[test]
    fn nearest_garage_and_cannon_lookup() {
        let r = radar();
        let reading = r.compass_reading(Vec3::new(360.0, 5.0, 380.0), 0.0);
        let (g, gd) = reading.nearest_garage.unwrap();
        assert_eq!(g, "Harbor Drydock");
        assert!((gd - (10.0f32 * 10.0 + 10.0 * 10.0).sqrt()).abs() < EPS);
        let (c, cd) = reading.nearest_cannon.unwrap();
        assert_eq!(c, "Southeast Star Cannon");
        let expect = Vec2::new(424.3 - 360.0, 424.3 - 380.0).length();
        assert!((cd - expect).abs() < EPS);
        assert!((reading.altitude_m - 5.0).abs() < EPS);

        let west = r.compass_reading(Vec3::new(-590.0, 15.0, 5.0), 0.0);
        assert_eq!(west.nearest_cannon.unwrap().0, "West Star Cannon");
        assert_eq!(west.nearest_garage.unwrap().0, "Western Roundhouse");
    }

    #[test]
    fn empty_radar_has_no_nearest() {
        let reading = NavigationRadar::default().compass_reading(Vec3::ZERO, 0.0);
        assert!(reading.nearest_garage.is_none());
        assert!(reading.nearest_cannon.is_none());
        assert_eq!(reading.cardinal, "N");
    }

    #[test]
    fn sky_citadel_altitude_delta_sign() {
        let r = radar();
        let ground = Vec3::new(0.0, 12.0, -80.0);
        let dots = r.project_world_minimap(ground, MEGA_ISLAND_RADIUS);
        let citadel = dots.iter().find(|d| d.kind == PoiKind::SkyCitadel).unwrap();
        assert!(citadel.altitude_delta > 0.0);
        assert!((citadel.altitude_delta - (SKY_CITADEL_ALTITUDE - 12.0)).abs() < EPS);

        let above = Vec3::new(0.0, 300.0, -80.0);
        let dots = r.project_local_radar(above, 0.0, 100.0);
        let citadel = dots.iter().find(|d| d.kind == PoiKind::SkyCitadel).unwrap();
        assert!(citadel.altitude_delta < 0.0);
        // Citadel is 10 m North of the player -> straight ahead when facing North.
        assert!(citadel.norm_pos.y > 0.0 && citadel.norm_pos.x.abs() < EPS);
    }

    #[test]
    fn add_and_remove_poi() {
        let mut r = radar();
        r.add_poi(WorldPoi::new(
            "evt",
            "Storm Rally",
            PoiKind::ActiveEvent,
            Vec3::ZERO,
        ));
        assert_eq!(r.count_kind(PoiKind::ActiveEvent), 1);
        assert_eq!(r.remove_poi("evt"), 1);
        assert_eq!(r.count_kind(PoiKind::ActiveEvent), 0);
    }

    #[test]
    fn player_world_marker_clamped() {
        let m = NavigationRadar::player_world_marker(Vec3::new(0.0, 0.0, -400.0), 800.0);
        assert!((m.y - 0.5).abs() < EPS);
        let far = NavigationRadar::player_world_marker(Vec3::new(2000.0, 0.0, 0.0), 800.0);
        assert!((far.x - 1.0).abs() < EPS);
    }
}
