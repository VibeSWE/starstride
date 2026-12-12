//! One sun, coloured ambient bounce and a single unlit sky draw per course.
//! The sky stays camera-centred so it has no parallax or shadow-map cost.
use bevy::light::{CascadeShadowConfigBuilder, GlobalAmbientLight, NotShadowCaster};
use bevy::prelude::*;
use serde::Deserialize;
use std::{collections::HashMap, sync::OnceLock};

use super::{app_state::AppState, racer::FollowCamera, world::TrackScoped};
use crate::world_interact::mega_obstacles::canonical_track_id;

#[derive(Deserialize, Clone, Copy)]
#[serde(rename_all = "snake_case")]
pub(super) enum Weather {
    None,
    Petals,
    Embers,
    Snow,
    Starlight,
}

#[derive(Deserialize)]
pub(super) struct Lighting {
    pub weather: Weather,
    sky: String,
    sun: [f32; 3],
    lux: f32,
    fill: [f32; 3],
    brightness: f32,
    haze: [f32; 3],
    fog_range: [f32; 2],
    phone_fog_end: Option<f32>,
}

#[derive(Component)]
pub(super) struct Horizon;

fn color([r, g, b]: [f32; 3]) -> Color {
    Color::srgb(r, g, b)
}

impl Lighting {
    pub fn for_track(id: &str) -> &'static Self {
        static STYLES: OnceLock<HashMap<String, Lighting>> = OnceLock::new();
        let styles = STYLES.get_or_init(|| {
            serde_json::from_str(include_str!("../../assets/data/lighting.json"))
                .expect("valid course lighting")
        });
        styles
            .get(canonical_track_id(id))
            .unwrap_or(&styles["sky_meadow"])
    }

    pub fn phone_draw_distance(&self) -> f32 {
        self.phone_fog_end.unwrap_or(self.fog_range[1])
    }

    pub fn fog(&self, phone: bool) -> DistanceFog {
        let start = self.fog_range[0];
        let end = if phone {
            self.phone_draw_distance()
        } else {
            self.fog_range[1]
        };
        DistanceFog {
            color: color(self.haze),
            falloff: FogFalloff::Linear { start, end },
            ..default()
        }
    }

    pub fn spawn(
        &self,
        commands: &mut Commands,
        server: &AssetServer,
        materials: &mut Assets<StandardMaterial>,
    ) {
        commands.insert_resource(GlobalAmbientLight {
            color: color(self.fill),
            brightness: self.brightness,
            ..default()
        });
        commands.spawn((
            TrackScoped,
            DirectionalLight {
                color: color(self.sun),
                illuminance: self.lux,
                shadow_maps_enabled: true,
                ..default()
            },
            CascadeShadowConfigBuilder {
                first_cascade_far_bound: 14.0,
                maximum_distance: 92.0,
                ..default()
            }
            .build(),
            Transform::from_xyz(38., 72., 29.).looking_at(Vec3::ZERO, Vec3::Y),
        ));
        // ClearColor remains visible until the sky is ready, or if it is absent.
        commands.spawn((
            TrackScoped,
            Horizon,
            Mesh3d(
                server.load(
                    GltfAssetLabel::Primitive {
                        mesh: 0,
                        primitive: 0,
                    }
                    .from_asset(self.sky.clone()),
                ),
            ),
            MeshMaterial3d(materials.add(StandardMaterial {
                unlit: true,
                fog_enabled: false,
                cull_mode: None,
                ..default()
            })),
            NotShadowCaster,
            Transform::from_scale(Vec3::splat(2090.0)),
        ));
    }
}

pub(super) fn follow_sky(
    time: Res<Time>,
    state: Res<State<AppState>>,
    cameras: Query<&Transform, With<FollowCamera>>,
    mut skies: Query<&mut Transform, (With<Horizon>, Without<FollowCamera>)>,
) {
    let (Ok(camera), Ok(mut sky)) = (cameras.single(), skies.single_mut()) else {
        return;
    };
    sky.translation = camera.translation;
    if *state.get() != AppState::Paused {
        sky.rotate_y(time.delta_secs() * 0.007);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn every_course_has_a_lit_foreground_and_a_valid_horizon() {
        for track in crate::config::GameData::load_embedded().tracks {
            let style = Lighting::for_track(&track.id);
            assert!(style.lux > 0. && style.brightness > 0.);
            let [start, end] = style.fog_range;
            assert!(start >= 20. && end > start && end < 2000.);
            assert!(matches!(
                style.sky.as_str(),
                "models/skies/breeze.glb" | "models/skies/orbit.glb" | "models/skies/sunset.glb"
            ));
        }
    }
}
