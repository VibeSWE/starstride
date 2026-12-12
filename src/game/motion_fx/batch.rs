//! Single unlit vertex-colour mesh. Swap the CPU buffers back out of the
//! previous frame so the trail system does not allocate meshes per effect.
use bevy::{
    asset::RenderAssetUsages,
    mesh::{Indices, VertexAttributeValues},
    prelude::*,
    render::render_resource::PrimitiveTopology,
};

#[derive(Default)]
pub(super) struct Batch {
    positions: Vec<[f32; 3]>,
    colors: Vec<[f32; 4]>,
    indices: Vec<u16>,
}

impl Batch {
    pub fn mesh() -> Mesh {
        Mesh::new(
            PrimitiveTopology::TriangleList,
            RenderAssetUsages::default(),
        )
        .with_inserted_attribute(Mesh::ATTRIBUTE_POSITION, Vec::<[f32; 3]>::new())
        .with_inserted_attribute(Mesh::ATTRIBUTE_NORMAL, Vec::<[f32; 3]>::new())
        .with_inserted_attribute(Mesh::ATTRIBUTE_COLOR, Vec::<[f32; 4]>::new())
        .with_inserted_indices(Indices::U16(Vec::new()))
    }
    pub fn upload(&mut self, mesh: &mut Mesh) {
        use std::mem::swap;
        if let Some(VertexAttributeValues::Float32x3(n)) =
            mesh.attribute_mut(Mesh::ATTRIBUTE_NORMAL)
        {
            n.resize(self.positions.len(), [0., 1., 0.]);
        }
        if let Some(VertexAttributeValues::Float32x3(p)) =
            mesh.attribute_mut(Mesh::ATTRIBUTE_POSITION)
        {
            swap(p, &mut self.positions);
        }
        if let Some(VertexAttributeValues::Float32x4(c)) = mesh.attribute_mut(Mesh::ATTRIBUTE_COLOR)
        {
            swap(c, &mut self.colors);
        }
        if let Some(Indices::U16(i)) = mesh.indices_mut() {
            swap(i, &mut self.indices);
        }
        self.positions.clear();
        self.colors.clear();
        self.indices.clear();
    }
    pub fn len(&self) -> u16 {
        self.positions.len() as u16
    }
    pub fn vertex(&mut self, p: Vec3, rgb: Vec3, a: f32) {
        self.positions.push(p.to_array());
        self.colors.push(rgb.extend(a).to_array());
    }
    pub fn quad(&mut self, a: u16, b: u16, c: u16, d: u16) {
        self.indices.extend_from_slice(&[a, b, c, a, c, d]);
    }
    pub fn disc(&mut self, origin: Vec3, x: Vec3, y: Vec3, color: Vec3, opacity: f32) {
        let start = self.len();
        self.vertex(origin, color, opacity);
        for i in 0..12 {
            let (s, c) = (std::f32::consts::TAU * i as f32 / 12.).sin_cos();
            self.vertex(origin + x * c + y * s, color, 0.);
            self.indices
                .extend_from_slice(&[start, start + 1 + i, start + 1 + (i + 1) % 12]);
        }
    }
    pub fn sparkle(&mut self, p: Vec3, x: Vec3, y: Vec3, color: Vec3, a: f32) {
        let start = self.len();
        self.vertex(p, Vec3::ONE * 1.8, a);
        for (i, offset) in [
            x,
            (x + y) * 0.23,
            y,
            (y - x) * 0.23,
            -x,
            -(x + y) * 0.23,
            -y,
            (x - y) * 0.23,
        ]
        .into_iter()
        .enumerate()
        {
            self.vertex(p + offset, color, a * 0.87);
            let i = i as u16;
            self.indices
                .extend_from_slice(&[start, start + 1 + i, start + 1 + (i + 1) % 8]);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn repeated_uploads_keep_buffers_in_sync() {
        let mut mesh = Batch::mesh();
        let mut batch = Batch::default();
        for n in [4, 8, 0, 1] {
            for _ in 0..n {
                batch.disc(Vec3::ZERO, Vec3::X, Vec3::Z, Vec3::ONE, 1.);
                batch.sparkle(Vec3::ZERO, Vec3::X, Vec3::Y, Vec3::ONE, 1.);
            }
            batch.upload(&mut mesh);
            assert_eq!(mesh.count_vertices(), 22 * n);
            assert!(
                mesh.indices()
                    .unwrap()
                    .iter()
                    .all(|i| i < mesh.count_vertices())
            );
            assert_eq!(batch.len(), 0);
        }
    }
}
