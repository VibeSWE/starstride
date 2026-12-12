//! World-space exhaust trails, launch stars and contact flashes. The history
//! is in world space so a turn leaves a curve behind the machine.
mod ambience;
mod batch;

use super::{
    animator::PlayerAnimRuntime,
    app_state::AppState,
    feel_vfx::PlayerFeelVfxSignals,
    racer::{FollowCamera, PlayerRacer, RacerControlSnapshot},
    rivals::{AiRival, RIVAL_COUNT},
    schedule::StarstrideSet,
};
use crate::{
    animation::mount::Sockets,
    config::{GameData, MachineSpec},
    mechanics::{combat::QuickSpinState, rails::RailGrindState},
    physics::HoverKinematics,
};
use batch::Batch;
use bevy::{camera::visibility::NoFrustumCulling, light::NotShadowCaster, prelude::*};
use std::collections::VecDeque;

const GOLD: Vec3 = Vec3::new(1.7, 0.59, 0.035);
const AQUA: Vec3 = Vec3::new(0.015, 1.0, 1.55);
const PINK: Vec3 = Vec3::new(1.6, 0.11, 0.49);
const MAX_SPARKS: usize = 64;
const MAX_KNOTS: usize = 40;

pub(super) struct MotionFxPlugin;
impl Plugin for MotionFxPlugin {
    fn build(&self, app: &mut App) {
        app.add_systems(Startup, spawn).add_systems(
            Update,
            draw.after(StarstrideSet::Camera)
                .before(StarstrideSet::Ui)
                .run_if(not(in_state(AppState::Paused)))
                .run_if(not(in_state(AppState::Garage))),
        );
    }
}

#[derive(Component)]
struct MotionMesh;

fn spawn(
    mut commands: Commands,
    mut meshes: ResMut<Assets<Mesh>>,
    mut materials: ResMut<Assets<StandardMaterial>>,
) {
    commands.spawn((
        MotionMesh,
        Name::new("Motion effects"),
        Mesh3d(meshes.add(Batch::mesh())),
        MeshMaterial3d(materials.add(StandardMaterial {
            unlit: true,
            cull_mode: None,
            alpha_mode: AlphaMode::Blend,
            fog_enabled: false,
            ..default()
        })),
        NotShadowCaster,
        NoFrustumCulling,
        Visibility::Hidden,
    ));
}

struct Knot {
    center: Vec3,
    right: Vec3,
    separation: f32,
    width: f32,
    color: Vec3,
    time: f32,
    duration: f32,
}

#[derive(Default)]
struct Trail {
    knots: VecDeque<Knot>,
}

impl Trail {
    fn push(&mut self, knot: Knot) {
        if let Some(last) = self.knots.back() {
            if last.center.distance_squared(knot.center) > 12. * 12. {
                self.knots.clear();
            } else if let Some(anchor) = self.knots.iter().rev().nth(1)
                && (knot.time - anchor.time < 1. / 100.
                    || anchor.center.distance_squared(knot.center) < 0.015)
            {
                // Keep the live nozzle sample movable. Comparing to the
                // nozzle itself would erase every knot at high refresh rates.
                self.knots.pop_back();
            }
        }
        while self.knots.len() >= MAX_KNOTS
            || self
                .knots
                .front()
                .is_some_and(|p| knot.time - p.time > 0.27)
        {
            self.knots.pop_front();
        }
        self.knots.push_back(knot);
    }

    fn ribbons(&self, batch: &mut Batch, t: f32) {
        for side in [-1., 1.] {
            let mut previous = None;
            for k in self.knots.iter().rev() {
                let fade = (1. - (t - k.time) / k.duration).clamp(0., 1.);
                let radius = k.width * fade.sqrt();
                let center = k.center + side * k.right * (k.separation + 0.23 * (1. - fade));
                let row = batch.len();
                for (x, c, a) in [
                    (-1.8, k.color, 0.),
                    (-0.48, k.color, 0.78),
                    (0., Vec3::splat(2.), 0.96),
                    (0.48, k.color, 0.78),
                    (1.8, k.color, 0.),
                ] {
                    batch.vertex(center + x * k.right * radius, c, a * fade);
                }
                if let Some(last) = previous {
                    for i in 0..4 {
                        batch.quad(last + i, last + i + 1, row + i + 1, row + i);
                    }
                }
                if fade <= 0. {
                    break;
                }
                previous = Some(row);
            }
        }
    }

    fn sample(
        &mut self,
        kin: &HoverKinematics,
        tf: Transform,
        spec: &MachineSpec,
        drift: f32,
        rail: bool,
        t: f32,
    ) {
        let [x, y, z] = Sockets::get(&spec.id).exhaust;
        let speed = (kin.forward_speed / spec.max_speed).clamp(0., 1.);
        let burst = kin.boost_flash.max((speed - 0.64) * 2.1).clamp(0., 1.);
        let [r, g, b] = spec.accent_color;
        let color = if rail {
            PINK
        } else if drift > 0.25 {
            GOLD
        } else {
            (Vec3::new(r * r, g * g, b * b) * 1.45).lerp(AQUA, burst)
        };
        self.push(Knot {
            center: tf.transform_point(Vec3::new(0., y, z)),
            right: tf.rotation * Vec3::X,
            separation: x.max(0.068) + drift * 0.46,
            width: (speed * 0.125 + burst * 0.145 + drift * 0.075).min(0.29),
            color,
            time: t,
            duration: 0.075 + 0.06 * speed + 0.083 * burst + 0.05 * drift,
        });
    }
}

struct Spark {
    position: Vec3,
    velocity: Vec3,
    age: f32,
    life: f32,
    size: f32,
    color: Vec3,
}

#[derive(Default)]
struct Effects {
    batch: Batch,
    clock: f32,
    trails: [Trail; RIVAL_COUNT + 1],
    sparks: Vec<Spark>,
    previous: Option<Vec3>,
    boost: f32,
    grounded: bool,
    grinding: bool,
    spinning: bool,
    drift_time: f32,
}

impl Effects {
    fn clear(&mut self) {
        for t in &mut self.trails {
            t.knots.clear();
        }
        self.sparks.clear();
        self.previous = None;
        self.boost = 0.;
        self.grounded = true;
        self.grinding = false;
        self.spinning = false;
        self.drift_time = 0.;
    }
    fn burst(&mut self, p: Vec3, v: Vec3, color: Vec3, n: usize) {
        let available = MAX_SPARKS.saturating_sub(self.sparks.len());
        for i in 0..n.min(available) {
            let phase = self.clock * 37. + i as f32 * 2.40;
            let (s, c) = phase.sin_cos();
            let speed = 3.8 + 2.7 * (phase * 1.95).sin();
            let dir = Vec3::new(c, 0., s);
            self.sparks.push(Spark {
                position: p + dir * 0.38,
                velocity: dir * speed + v + Vec3::Y * (3.2 + 2.2 * (phase * 0.37).cos()),
                size: 0.10 + 0.08 * (phase * 1.52).sin().abs(),
                color,
                age: 0.,
                life: 0.37 + 0.16 * (phase * 1.58).cos(),
            });
        }
    }
}

#[allow(clippy::type_complexity, clippy::too_many_arguments)]
fn draw(
    touch: Option<Res<super::mobile::TouchInput>>,
    time: Res<Time>,
    state: Res<State<AppState>>,
    data: Res<GameData>,
    mut meshes: ResMut<Assets<Mesh>>,
    output: Single<(&Mesh3d, &mut Visibility), With<MotionMesh>>,
    camera: Single<(&Transform, &Projection), With<FollowCamera>>,
    player: Single<
        (
            &HoverKinematics,
            &Transform,
            &PlayerAnimRuntime,
            &RacerControlSnapshot,
            &PlayerFeelVfxSignals,
            &RailGrindState,
            &QuickSpinState,
        ),
        With<PlayerRacer>,
    >,
    rivals: Query<(&AiRival, &HoverKinematics, &Transform)>,
    mut effects: Local<Effects>,
) {
    let (handle, mut visibility) = output.into_inner();
    let (kin, tf, rig, ctrl, feel, rail, spin) = *player;
    let (camera, projection) = *camera;
    let e = &mut *effects;
    let dt = time.delta_secs().min(0.1);
    e.clock += dt;
    let t = e.clock;
    let playing = *state.get() == AppState::Playing;
    if !playing
        || e.previous
            .is_none_or(|p| p.distance_squared(tf.translation) > 12. * 12.)
    {
        e.clear();
    }
    let Some(mut mesh) = meshes.get_mut(&handle.0) else {
        return;
    };
    let spec = data.active_machine();
    let deck = tf.mul_transform(rig.active_pose.machine.root.apply_to(&Transform::IDENTITY));
    let p = deck.translation;
    let right = camera.rotation * Vec3::X;
    let up = camera.rotation * Vec3::Y;
    let side = tf.rotation * Vec3::X;
    let direction = kin.forward_xz();

    ambience::draw(
        &mut e.batch,
        super::lighting::Lighting::for_track(&data.active_track().id).weather,
        camera,
        t,
        touch.is_some(),
    );
    if kin.grounded && !rail.is_grinding() {
        let normal = ctrl.surface_normal;
        let x = direction.cross(normal).normalize_or_zero();
        let z = normal.cross(x);
        e.batch.disc(
            tf.translation - Vec3::Y * spec.hover_height + normal * 0.055,
            x * 1.52,
            z * 1.28,
            Vec3::new(0.025, 0.012, 0.08),
            0.39,
        );
    }
    if playing {
        let drift = feel.drift_sparks_intensity;
        let grinding = rail.is_grinding();
        if kin.boost_flash > e.boost + 0.19 {
            e.burst(p, direction * kin.forward_speed * 0.64, AQUA, 14);
        }
        if let Some((wall, speed)) = ctrl.impact {
            e.burst(
                p + side * wall * 0.84,
                -side * wall * 5.,
                GOLD,
                (5. + speed * 14.) as usize,
            );
        }
        if ctrl.landing_event.is_some()
            || (e.grounded && !kin.grounded && kin.vertical_velocity > 4.)
        {
            e.burst(
                p - Vec3::Y * 0.36,
                direction * kin.forward_speed * 0.46,
                GOLD,
                16,
            );
        }
        if (grinding && !e.grinding) || (spin.is_spinning() && !e.spinning) {
            e.burst(p, direction * kin.forward_speed * 0.7, PINK, 18);
        }
        if drift > 0.28 || grinding || feel.wall_scrape_timer > 0.07 {
            e.drift_time += dt;
            if e.drift_time >= 0.044 {
                let edge = if feel.wall_scrape_timer > 0.07 {
                    feel.wall_scrape_side
                } else {
                    -feel.drift_slip_sign
                };
                e.burst(
                    p + side * edge * 0.83 - Vec3::Y * 0.26,
                    direction * 5.,
                    if grinding { PINK } else { GOLD },
                    3,
                );
                e.drift_time = 0.;
            }
        }
        if kin.charge > 0.1 {
            for i in 0..8 {
                let a = t * (3.5 + kin.charge * 3.) + i as f32 * std::f32::consts::FRAC_PI_4;
                let (s, c) = a.sin_cos();
                let pos =
                    deck.transform_point(Vec3::new(c, 0.20 + 0.22 * (a * 2.).sin(), s) * 1.12);
                let size = (0.094 + 0.066 * (t * 9. + i as f32).sin()) * kin.charge;
                e.batch
                    .sparkle(pos, right * size, up * size * 1.32, GOLD, 0.96);
            }
        }
        e.previous = Some(tf.translation);
        e.boost = kin.boost_flash;
        e.grounded = kin.grounded;
        e.spinning = spin.is_spinning();
        e.grinding = grinding;
        if kin.forward_speed > 3.0 && !e.spinning {
            e.trails[0].sample(kin, deck, spec, drift, grinding, t);
        }
        e.trails[0].ribbons(&mut e.batch, t);
        for (r, k, pose) in &rivals {
            if pose.translation.distance_squared(p) > 95. * 95. {
                continue;
            }
            let trail = &mut e.trails[1 + r.slot];
            if k.forward_speed > 5. {
                trail.sample(k, *pose, &data.machines[r.machine_index], 0., false, t);
            }
            trail.ribbons(&mut e.batch, t);
        }
        e.sparks.retain_mut(|s| {
            let f = (s.age / s.life).clamp(0., 1.);
            let r = s.size * (1. - f * f);
            let (sin, cos) = (f * 4.3).sin_cos();
            e.batch.sparkle(
                s.position,
                (right * cos + up * sin) * r,
                (up * cos - right * sin) * r * 1.4,
                s.color,
                1. - f,
            );
            s.age += dt;
            s.position += s.velocity * dt;
            s.velocity.y -= 16. * dt;
            s.age < s.life
        });
        if let Projection::Perspective(lens) = projection {
            let rush = kin
                .boost_flash
                .max(((kin.forward_speed / spec.max_speed - 0.77) * 3.6).clamp(0., 1.));
            speed_lines(
                &mut e.batch,
                *camera,
                lens,
                rush,
                t,
                if touch.is_some() { 12 } else { 24 },
            );
        }
    }
    if e.batch.len() > 0 {
        e.batch.upload(&mut mesh);
        visibility.set_if_neq(Visibility::Inherited);
    } else {
        visibility.set_if_neq(Visibility::Hidden);
    }
}

fn speed_lines(
    batch: &mut Batch,
    camera: Transform,
    lens: &PerspectiveProjection,
    rush: f32,
    t: f32,
    count: usize,
) {
    if rush < 0.12 {
        return;
    }
    let h = (lens.fov * 0.5).tan();
    for i in 0..count {
        let cycle = (t * 3.2 + i as f32 * 0.713).fract();
        let (sin, cos) = (i as f32 * 2.4).sin_cos();
        let d = Vec3::new(cos * lens.aspect_ratio, sin, 0.) * h;
        let n = Vec3::new(-sin, cos, 0.) * h * 0.005;
        let r = (0.75 + 0.53 * cycle) / sin.abs().max(cos.abs());
        let start = Vec3::NEG_Z + d * r;
        let end = start + d * (0.22 * rush);
        let a = batch.len();
        for (p, alpha) in [
            (start - n, 0.),
            (start + n, 0.),
            (end + n, 0.51),
            (end - n, 0.51),
        ] {
            batch.vertex(
                camera.transform_point(p),
                Vec3::splat(1.75),
                rush * rush * alpha,
            );
        }
        batch.quad(a, a + 1, a + 2, a + 3);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn knot(time: f32, x: f32) -> Knot {
        Knot {
            center: Vec3::X * x,
            right: Vec3::Z,
            separation: 0.1,
            width: 0.1,
            color: GOLD,
            time,
            duration: 0.25,
        }
    }

    #[test]
    fn trails_survive_high_refresh_rates_and_cut_immediately_on_a_warp() {
        for fps in [30, 60, 144, 240, 360] {
            let mut trail = Trail::default();
            for frame in 0..=fps {
                let t = frame as f32 / fps as f32;
                trail.push(knot(t, t * 30.));
            }
            assert!((7..=MAX_KNOTS).contains(&trail.knots.len()));
            assert!(trail.knots.front().unwrap().time >= 0.729);
            assert!(trail.knots.front().unwrap().time < 0.8);
            assert_eq!(trail.knots.back().unwrap().center.x, 30.);
            trail.push(knot(1.01, 80.));
            assert_eq!(trail.knots.len(), 1);
        }
    }

    #[test]
    fn overlapping_bursts_respect_the_shared_spark_budget() {
        let mut fx = Effects::default();
        for _ in 0..20 {
            fx.burst(Vec3::ZERO, Vec3::Y, AQUA, 18);
        }
        assert_eq!(fx.sparks.len(), MAX_SPARKS);
        fx.clear();
        assert!(fx.sparks.is_empty());
    }
}
