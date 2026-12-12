# Starstride

Starstride is an original 3D arcade hover-racer inspired by *Kirby Air Ride*. Pick from eight machines and seven riders, including Mr. Flying Jelly Bean. Machines accelerate automatically. Hold the action button to brake, drift, and charge a boost, then release it to launch.

## Playable modes

- **Air Ride** — Race three AI rivals on any of four circuits. The `3-2-1-GO!` countdown sends the field off together. Track the standings during the race and see the podium at the finish.
- **City Trial** — Explore the 1,600 m Mega Island across ten regions. Swap machines at garages, break caches for upgrades, and use cannons, Sky Boost Rings, and moving platforms to cross the island. Dynamic events change the round before you take your upgraded machine into a playable Stadium Finale. [Mega Island guide](docs/MEGA_ISLAND_GUIDE.md)
- **Free Run** — Press `F` at the main menu to practice solo on Mega Island without a timer. Press `1`–`9` to jump to a hub, `Tab` to swap machines or `R` to return to the current hub.
- **Main Menu, Pause, and Results** — Choose a mode from the interactive Main Menu, pause and resume mid-round, then replay or return to the menu from Results.

## Switch rides

Open **Garage** from the menu, the pause screen or while driving. On a phone, tap the garage button by the steering stick. On desktop, press `G` or the right shoulder button. Browse all eight machines, compare six base ratings against your current ride and choose **Equip ride**. **Back** cancels the preview.

On Mega Island the garage button shows the name of a nearby parked machine. Choose **Trade rides** to take it and leave your old machine on that pedestal. Come back to trade again. Restarting the session restocks the pedestals.

The garage pauses the action and keeps your position, upgrades and race progress. Choose your City Trial ride before the Stadium Finale starts. The finale locks in your choice.

## Kirby Air Ride Feel Engine

- **Drift and contact** — All eight machines use a 2D slip angle so the machine can point into a turn while its momentum carries it sideways. Graze a solid 3D wall to scrape along it, or hit it head-on to bounce. Magnetic rails let you chain rail-to-rail combos. [Drift, rails, and collisions](docs/DRIFT_RAILS_COLLISION_DESIGN.md)
- **Flight and landing** — Flight is finite. A stall drops the nose, and holding `Space` airborne triggers a fast-drop with a Perfect Flat Landing assist. [Flight mechanics](docs/FLIGHT_AND_HUD_SPEC.md)
- **Animation and response** — Articulated GLB rigs animate across 15 states. Seven ordered Bevy 0.20 stages run world sync, input, physics, feedback, animation, camera, and UI in sequence, so movement and its visual feedback reach the same frame. [Frame scheduling](docs/PERF_AND_FRAME_PACING.md)

## Play on a phone

Open the hosted game in a browser with WebGL2 enabled. The game detects a touchscreen at launch and fits both landscape and portrait. Tap the course, rider and machine arrows, then **Play Race**, **Start Trial** or **Free Run**. Tap the question mark for controls.

- Drag the blue stick to steer. In flight pull down to stay up longer, or push up to dive.
- Hold the gold **Charge** button with your other thumb to brake and drift. Let go to boost. In the air, hold **Level** to land flat.
- Tap **Spin** or **Special**. The item button appears when you have a copy ability.
- Pause to change graphics, resume, restart or return to the menu. In Free Run you can also warp, swap rides or respawn. In City Trial you can skip to the Stadium finale.

Use **Auto** for adaptive resolution. Try **Battery** on slower devices or **Sharp** for extra detail. Add `?touch=1` to the game URL to force touch controls or `?touch=0` for the desktop interface.

## Desktop controls

At the main menu, use Left and Right to pick a course, Up and Down to pick a rider, and `[` and `]` to change machines. Press `Enter` to start.

| Action | Keyboard | Gamepad |
| --- | --- | --- |
| Steer | `A` / `D` or `Left` / `Right` | Left Stick X |
| Glide Pitch (Airborne) | `W` / `S` or `Up` / `Down` | Left Stick Y |
| Brake / Drift / Charge → Release Boost | `Space` or `J` | South Button (`A` / `Cross`) |
| Quick Spin | `E` | West Button |
| Use Ability | `Q` or `F` | East Button |
| Rider Signature | `Shift` | North Button |
| Open Garage | `G` | Right shoulder |
| Browse / equip / back | Arrows / `Enter` / `Esc` | D-pad / South / East |
| Cycle Machine | `Tab` | — |
| Cycle Rider | `C` | — |
| Cycle Map and Clear Loadout (swap machines in Free Run) | `M` | — |
| Reset to Spawn | `R` | — |

## Play locally or self-host in the browser (WASM)

With Rust installed, run the desktop game from the repository root:

```bash
cargo run
```

For browser play, install Trunk and start its development server, then open `http://127.0.0.1:8080`.

```bash
cargo install trunk
rustup target add wasm32-unknown-unknown
trunk serve
```

For a phone on the same trusted Wi-Fi network, open `http://<computer-LAN-IP>:8080/` using the computer's network address. The included Trunk configuration listens on all interfaces. Use a static HTTPS host for a shared build.

For the smallest downloads, install Python 3, Binaryen (`wasm-opt`), Brotli and gzip. Build the static site into `dist/` and check the reported transfer sizes.

```bash
tools/build_wasm_release.sh
```

The site selects one engine per visit. The touch engine uses the HTML menus and omits the desktop text and UI renderer. Plain `trunk build --release` still produces a single universal engine.

To serve the bundle with Docker or deploy it on Kubernetes, follow the build, deployment, and verification steps in the hosting guide. [Dockerfile](Dockerfile) · [Kubernetes template](deploy/k8s/starstride-template.yaml) · [WASM self-hosting guide](docs/SELF_HOSTING_WASM.md)

[Playtest guide](docs/PLAYTEST_GUIDE.md)

## Development

Tune machines, riders, tracks, and items in `assets/data/`. Models and audio live under `assets/`, with procedural geometry available when a model is missing. [Asset pipeline](docs/ASSET_PIPELINE.md) · [Architecture](docs/ARCHITECTURE.md)

```bash
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
cargo check --target wasm32-unknown-unknown
cargo check --target wasm32-unknown-unknown --features touch-only
node --test tools/mobile_controls.test.mjs
```

The browser input tests run with Node.js 22.7 or later and use only built-in modules.

## License

[MIT](LICENSE).
