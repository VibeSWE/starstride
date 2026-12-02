# Starstride

An original 3D arcade hover-racer inspired by *Kirby Air Ride*, built with **Rust**, **Bevy**, **Avian3D**, and **WebAssembly** so it runs both natively on desktop and directly in the browser.

## Highlights

- **One-button arcade hover feel:** Machines auto-accelerate forward; hold the action button (`Space` / `J` / Gamepad South) to brake, carve tight drifts, and charge a boost, then release to launch. Pull back while airborne to glide.
- **Native + WebAssembly from one codebase:** Compiles cleanly to desktop and `wasm32-unknown-unknown` (WebGL2/WebGPU via Bevy + Trunk).
- **Asset-first, human-editable pipeline:** Swap 3D `.glb` models, audio, and machine/track stats in `assets/` without touching Rust code. Missing `.glb` files automatically fall back to procedural placeholder geometry.

Choose among 8 machines, 7 riders (including Mr. Flying Jelly Bean), and 5 maps. Four Air Ride circuits lead into Sunport Trial, a City Trial arena with parked machines and breakable caches. The 23-item catalog contains 11 stat patches, 4 boxes, and 8 abilities.

## Controls

| Action | Keyboard | Gamepad |
| --- | --- | --- |
| Steer | `A` / `D` or `Left` / `Right` | Left Stick X |
| Glide Pitch (Airborne) | `W` / `S` or `Up` / `Down` | Left Stick Y |
| Brake / Drift / Charge → Release Boost | `Space` or `J` | South Button (`A` / `Cross`) |
| Cycle Machine | `Tab` | — |
| Cycle Rider | `C` | — |
| Cycle Map and Clear Loadout | `M` | — |
| Reset to Spawn | `R` | — |

## Quickstart

### Prerequisites

- Rust toolchain (`rustup` — `rust-toolchain.toml` pins stable + `wasm32-unknown-unknown`)
- For browser builds: [Trunk](https://trunkrs.dev/) (`cargo install trunk`)

### Run Natively

```bash
cargo run
```

### Run in the Browser (WebAssembly)

```bash
trunk serve
```

Then open `http://127.0.0.1:8080`.

### Build Optimized WebAssembly Bundle

```bash
trunk build --release
```

Static browser output is written to `dist/`.

### Run Tests & Checks

```bash
cargo test
cargo clippy --all-targets
cargo check --target wasm32-unknown-unknown
```

## Project Structure

```text
assets/
  data/
    machines.json     # Tunable machine stats & model references
    characters.json   # Rider models and stat multipliers
    items.json        # Patches, boxes, abilities, and loot rules
    tracks.json       # Track colors, spawn, boost pads, and ramps
  models/
    machines/         # Drop custom .glb hover-machines here
    tracks/           # Drop custom .glb tracks & arenas here
  textures/           # Surface materials & UI sprites
  audio/              # SFX & music (.ogg recommended for WASM)
docs/
  ARCHITECTURE.md     # ECS plugin map, physics design, and roadmap
  ASSET_PIPELINE.md   # Blender -> glTF (.glb) & JSON tuning guide
src/
  config.rs           # Strongly-typed JSON asset schemas
  physics.rs          # Deterministic hover/charge/boost/glide math + unit tests
  game/               # Bevy plugins (world, racer, HUD)
index.html            # WebAssembly canvas host page
Trunk.toml            # Browser dev server & build config
```

## Modifying Assets Without Touching Code

Regenerate the shipped models with the scripts in `tools/`: `generate_characters_and_machines.py`, `generate_maps.py`, `generate_items.py`, and `blender --background --python tools/generate_mr_flying_jelly_bean.py`. See [docs/ASSET_PIPELINE.md](docs/ASSET_PIPELINE.md) for Blender export rules and JSON stat definitions.

## License

MIT — see [LICENSE](LICENSE).
