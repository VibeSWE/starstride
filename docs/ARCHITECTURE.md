# Architecture & Roadmap

## ECS Plugin Layout

```text
src/
  lib.rs          -> App bootstrap (DefaultPlugins, WASM canvas/asset config, PhysicsPlugins)
  config.rs       -> GameData resource + serde schemas for machines.json / tracks.json
  physics.rs      -> Pure deterministic HoverKinematics simulation + headless unit tests
  game/
    mod.rs        -> StarstrideGamePlugin
    world.rs      -> Sky Meadow track geometry, lighting, boost pads, ramps, static colliders
    racer.rs      -> Keyboard, gamepad and touch input, hover movement and follow camera
    mobile.rs     -> Browser input packets, menu actions, course readiness and shadow settings
    mobile/       -> Touch telemetry, scenery visibility and headless tests
    hud.rs        -> Speed, machine, flight state, and boost charge gauge overlay
web/
  controls.js     -> Pointer ownership, latched taps, device detection and pixel budgets
  touch.js        -> Browser events, layout, rendering scale and HUD updates
  view.js         -> Touch menu, driving controls, pause and results markup
  touch.css       -> Safe areas, portrait and landscape layouts
```

## Phone browser

The WebAssembly entry point detects touch at startup. Touch mode keeps the native simulation, camera and session state and replaces the Bevy UI with a screen-resolution HTML overlay. In `PreUpdate`, the game reads held axes and one-shot commands before the state transition. It waits for the chosen course mesh or its fallback to load before launching. The UI stage sends selection changes, results, and driving telemetry back to the browser. Blurring the page cancels both pointers and queues a pause.

Run `node --test tools/mobile_controls.test.mjs` for input ownership and resolution behavior. Run `cargo test game::mobile` for packet handling, navigation and scenery visibility.

## Physics Philosophy

Realistic wheeled-vehicle physics feels stiff for a *Kirby Air Ride*-style game. Starstride instead layers a **tunable arcade kinematic hover controller** (`HoverKinematics`) over Avian3D world geometry:

1. **Auto-acceleration:** Machines naturally cruise forward without needing a throttle key.
2. **One-button charge/drift:** Holding the single action button brakes, sharpens turn rate for carving corners, and builds charge; releasing fires a directional speed burst.
3. **Arcade gliding:** Launching off ramps enters airborne mode where nose pitch trades forward speed for lift, differentiating glider machines from heavy bruisers.

## Milestones

- **M0 (Current):** Playable Rust + Bevy + WASM starter with 4 distinct machine profiles, Sky Meadow test circuit, boost pads, launch ramps, gamepad support, and CI.
- **M1 — Track & Asset Loader:** Runtime `.glb` override loading for machines and tracks, Blender node-prefix parsing (`Collider_*`, `BoostPad_*`, `Ramp_*`, `Rail_*`), and spline grind rails.
- **M2 — Air Ride Race Mode:** Checkpoint/lap tracking, AI riders, spin-attack / quick-spin input, boost trails & sound effects, and race results HUD.
- **M3 — City Trial Arena:** Open sandbox map, destructible stat boxes, stat-patch pickups (Top Speed, Boost, Charge, Glide, Weight, Turn), swappable parked machines, timed random events, and stadium finale.
- **M4 — Multiplayer & Polish:** WebRTC/WebSocket browser multiplayer, ghost replays, and live in-game tuning overlay.
