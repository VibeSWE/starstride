//! A small repeating volume in world space. Particles drift independently of
//! the camera, fading out before wrapping to the other side of the volume.
use super::Batch;
use crate::game::lighting::Weather;
use bevy::prelude::*;

const PERIOD: Vec3 = Vec3::new(42., 21., 42.);

fn wrap(p: Vec3, center: Vec3) -> Vec3 {
    let half = PERIOD * 0.5;
    (p - center + half).rem_euclid(PERIOD) - half
}

pub(super) fn draw(batch: &mut Batch, weather: Weather, view: &Transform, time: f32, phone: bool) {
    let (count, wind, size, tint) = match weather {
        Weather::None => return,
        Weather::Petals => (
            96,
            Vec3::new(1.8, -1.2, 0.4),
            0.13,
            Vec3::new(1.45, 0.39, 0.64),
        ),
        Weather::Snow => (
            188,
            Vec3::new(-0.85, -1.5, 0.2),
            0.083,
            Vec3::new(1.4, 1.6, 1.84),
        ),
        Weather::Embers => (
            120,
            Vec3::new(0.4, 1.6, -0.1),
            0.088,
            Vec3::new(2.3, 0.59, 0.07),
        ),
        Weather::Starlight => (
            76,
            Vec3::new(-0.32, 0.24, 0.12),
            0.14,
            Vec3::new(0.38, 1.25, 1.85),
        ),
    };
    let forward = *view.forward();
    let right = *view.right();
    let up = *view.up();
    let center = view.translation + forward * 14.;
    let count = if phone { count / 2 } else { count };
    for i in 0..count {
        // Coprime steps and a golden-angle phase break up repeated rows.
        let index = i as f32;
        let base = Vec3::new(17.81, 6.519, 29.39) * index;
        let phase = index * 2.39996;
        let fraction = (index * 0.754878).fract();
        let (sin, cos) = (phase + time * (0.9 + fraction)).sin_cos();
        let offset = wrap(
            base + wind * time * (0.55 + fraction) + Vec3::new(sin * 0.78, cos * 0.26, cos * 0.62),
            center,
        );
        let p = center + offset;
        let depth = (p - view.translation).dot(forward);
        if !(3.0..33.0).contains(&depth) || p.y < 0.12 {
            continue;
        }
        let edge = (offset.abs() / PERIOD).max_element();
        let alpha = (5. - edge * 10.).clamp(0., 1.) * ((depth - 3.) * 0.25).min(1.) * p.y.min(1.);
        let r = size * (0.48 + 0.65 * fraction);
        match weather {
            Weather::Petals => {
                let x = (right * cos + up * sin) * r;
                let y = (up * cos - right * sin) * (r * (0.15 + cos.abs() * 0.50));
                let start = batch.len();
                for (point, brightness) in
                    [(p - x, 1.3), (p + y, 1.55), (p + x, 0.8), (p - y, 0.95)]
                {
                    batch.vertex(point, tint * brightness, alpha * 0.91);
                }
                batch.quad(start, start + 1, start + 2, start + 3);
            }
            Weather::Snow => batch.disc(p, right * r, up * r, tint, alpha),
            Weather::Embers => {
                batch.disc(p, right * r * 1.8, up * r * 2.5, tint, alpha * 0.42);
                batch.sparkle(p, right * r * 0.63, up * r, tint, alpha);
            }
            Weather::Starlight => {
                let glow = 0.58 + 0.42 * sin;
                batch.sparkle(
                    p,
                    right * r * glow,
                    up * r * 1.46 * glow,
                    tint,
                    alpha * glow,
                );
            }
            Weather::None => unreachable!(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn particles_have_world_parallax_and_wrap_at_the_faded_edges() {
        let p = Vec3::new(2., 1., -5.);
        let center = Vec3::new(1., 1., -9.);
        let moved = center + Vec3::X * 3.;
        assert_eq!(center + wrap(p, center), p);
        assert_eq!(moved + wrap(p, moved), p);
        assert_eq!(wrap(p + PERIOD, moved), wrap(p, moved));
    }
}
