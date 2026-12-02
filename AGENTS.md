# AGENTS.md

Guidance for AI coding agents working in this repository.

## Core Stack & Pinned Versions

- **Language:** Rust (edition 2024)
- **Engine:** `bevy = "0.20"`
- **Physics:** `avian3d = "0.8"` (configured without `parallel` so native and `wasm32-unknown-unknown` share the exact same feature set)
- **WebAssembly bundler:** `trunk` (`Trunk.toml` + `index.html`)
- **Data schemas:** `serde` + `serde_json` (`assets/data/*.json`)

## Non-Negotiable Rules

1. **Always keep WASM green:** Every change must compile cleanly for both native and `wasm32-unknown-unknown`. Do not introduce OS-only APIs (`std::fs`, threads, native sockets) in shared gameplay modules without a `#[cfg(not(target_arch = "wasm32"))]` guard and a web-safe fallback.
2. **Asset-first separation:** Keep human-tunable game data in `assets/data/*.json` and 3D/audio assets in `assets/`. Procedural meshes should serve as safe fallbacks when a referenced `.glb` is absent so the game always boots.
3. **Test simulation logic headlessly:** Put core movement, charge/boost, glide, stat-patch, and item math in pure Rust modules (like `src/physics.rs`) covered by `cargo test`, decoupled from rendering.
4. **No secrets or personal info:** Never commit API keys, tokens, private URLs, local usernames, machine hostnames, or personal emails.

## Verification Commands

Run these before committing or opening a PR:

```bash
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
cargo check --target wasm32-unknown-unknown
```

## Bevy 0.20 Quick Reference (Avoid Outdated APIs)

- Meshes & materials use required components: `(Mesh3d(mesh), MeshMaterial3d(material), Transform::default())` (not `PbrBundle`).
- Cameras use `Camera3d::default()` (not `Camera3dBundle`).
- Directional shadows use `DirectionalLight { shadow_maps_enabled: true, ..default() }` (not `shadows_enabled`).
- UI text uses `(Text::new("..."), TextFont { font_size: FontSize::Px(16.0), ..default() }, TextColor(..))` and layout uses `Node { .. }` (not `TextBundle` / `NodeBundle` or raw `f32` `font_size`).
- Gamepads are entities queried via `Query<&Gamepad>` using `GamepadAxis` and `GamepadButton`.
- Single-entity queries use `.single()` / `.single_mut()` returning `Result`.
- `AssetPlugin { meta_check: AssetMetaCheck::Never, ..default() }` must remain set so browser/WASM builds do not issue 404 requests for `.meta` files.
