//! Kirby Air Ride-inspired, original Starstride procedural & articulated
//! player/machine animation engine.
//!
//! All modules are pure Rust + Bevy math (`Vec3`, `Quat`, `Component`),
//! decoupled from rendering and OS-only APIs so native and `wasm32-unknown-unknown`
//! share the exact same animation logic.

pub mod character_profiles;
pub mod charge_boost;
pub mod flight_anim;
pub mod landing;
pub mod locomotion;
pub mod machine_profiles;
pub mod mount;
pub mod pose;
pub mod secondary_motion;
pub mod state_machine;
pub mod stunt_anim;
