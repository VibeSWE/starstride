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
    racer.rs      -> Player input (keyboard + gamepad), HoverKinematics stepping, follow camera
    hud.rs        -> Speed, machine, flight state, and boost charge gauge overlay
```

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
