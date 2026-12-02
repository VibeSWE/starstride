//! Interactive world systems for Starstride's 1,600 m Mega Island.
//!
//! All modules are pure Rust + Bevy math (`Vec3`, `Component`, `Resource`),
//! decoupled from rendering and OS-only APIs so native and `wasm32-unknown-unknown`
//! share the exact same simulation logic.

pub mod cannons;
pub mod destructibles;
pub mod garages;
pub mod geysers;
pub mod mega_obstacles;
pub mod mega_terrain;
pub mod minimap;
pub mod moving_platforms;
pub mod sky_rings;
pub mod streaming;
pub mod switches;
