# Starstride frame pacing

Aim for **16.67 ms per presented frame at 60 Hz and p95 below 20 ms** on both native and browser WebGL2. Capture a minute of the same route with a release build on each target after warm-up. Include boosts, rail entry and map changes. Record startup and map-switch hitches separately. Compare browser frame intervals with CPU and GPU traces before attributing missed frames to gameplay.

## Same-frame ordering

The seven-stage contract in `src/game/schedule.rs` is **WorldSync → Input → Physics → Feedback → Animation → Camera → Ui**. Install `StarstrideSchedulePlugin` and assign each system to its set. This lets animation, follow camera and HUD consume this tick's movement, eliminating a one-update stale read. Presentation and intentional camera smoothing still have their own latency.

## Driving at 100 Hz

After input sampling, `src/game/driving.rs` advances the driving schedule in 10 ms steps. Each step saves the last pose, advances the player, resolves rival movement and bumps, then updates pickups. Button edges wait for the next active tick. Landing and signature cues remain available through the end of the rendered frame even when several ticks run together.

The rider models interpolate between the two most recent simulation poses. The camera follows the displayed rider position. This adds one tick of presentation delay to keep movement continuous on frames with zero simulation steps. Warps and respawns reset both poses. A frame contributes at most 100 ms of simulation time so returning from a background tab cannot trigger seconds of catch-up work.

Run `cargo test --test startup_smoke driving_matches_across_render_rates` to compare the same two-second steering and boost sequence at 30, 60 and 144 Hz. The test checks simulation and displayed positions, heading and speed. Use a rendered build for actual frame timing.

## Steady-state work

- **Terrain.** Racers sample the terrain at their current position each tick. Reusing the same height across a half-meter grid cell creates visible steps on slopes. The cache benchmark below measures the potential savings for callers that tolerate quantization.
- **HUD.** `update_top_telemetry` has two ECS queries, one for the racer and one for text. `HudUpdateThrottle` gates top telemetry at 50 ms and tracks integer speed, altitude, segments, zone, blink and glide label independently. Compare displayed values before formatting or mutating Bevy text. Keep immediate state transitions responsive. Unchanged frames can skip string allocation and text layout.
- **Collisions and rails.** `CourseSurfaces` shares ramp and boost-pad checks between the player and rivals. Each racer tracks its active contacts to avoid repeating impulses. Swept tests use the 48 m grid in `WorldCollisionMap`. `RailSpatialIndex::nearest_in_range` searches nearby 32 m segment cells. Build both indices when geometry changes.
- **Motion effects.** Trails sample displayed poses and keep a bounded history in world space. `motion_fx` batches them with sparks and weather into one unlit mesh and reuses its vertex buffers. Check the particle count and upload size while boosting through a crowded turn.
- **Visibility.** `VisibilityCuller::should_be_visible` compares squared XZ distance against the show radius for a hidden object and the larger hide radius for a visible one. Write visibility only on a transition to avoid flicker and repeated component changes.

## Reproducible baseline

Run `PYTHONDONTWRITEBYTECODE=1 python3 tools/benchmark_hotpaths.py`. The standard-library benchmark models individual operations. End-to-end timings require a running release build.

| Workload | Observed result |
| --- | --- |
| 200 seeded circles, 10,000 XZ point probes, 1 km square | Identical hit IDs. Exhaustive 2,000,000 tests in 228.84 ms. Grid 8,067 tests in 4.08 ms. Median of three Python batches, excluding grid construction. |
| One ground probe per frame along a 50 m radius turn, 60 seconds at 60 Hz | Cache hits at 4, 12 and 30 m/s were 3,021, 2,000 and 410 of 3,600 (83.9%, 55.6%, 11.4%). |
| One integer speed field oscillating around 70 km/h for 60 seconds | 3,600 unconditional formats. Sampling at 20 Hz gave 1,200 opportunities and dirty checking left 156 formats (95.7% fewer). |

## Mobile browser rendering

Only the WebGL canvas changes resolution. The touch HUD, text, controls and hit targets stay at the browser's display resolution. The scale is capped by the device pixel ratio, the selected pixel density and a total pixel budget, whichever is smallest.

| Graphics setting | Maximum render pixels per CSS pixel on each axis | Surface pixel limit |
| --- | ---: | ---: |
| Battery | 0.85 | 425,000 |
| Auto, reduced | 1.10 | 650,000 |
| Auto, initial | 1.55 | 1,000,000 |
| Sharp | 2.00 | 1,550,000 |

Auto samples frame intervals while driving and during the countdown. Two slow windows above 36 ms lower detail one step. Three stalls of at least 80 ms in six samples switch directly to Battery resolution. Five consecutive windows under 21 ms restore one step, up to Auto's initial level. A window covers about 1.1 seconds with individual samples capped at 100 ms. Interruption and orientation changes reset the sample history. The lowest level disables sun shadows and keeps the rider's contact shadow.

On the island, the mobile camera hides mesh primitives entirely beyond the opaque fog distance in `assets/data/lighting.json`. The distance test uses the closest point of each transformed bounding box. The collision geometry and gameplay stay active. Check the harbor bridges and the Frostpeak jump for visible gaps when adjusting this distance.

Use a physical phone for frame-time, thermal and battery measurements. Software WebGL on a desktop is useful for testing the switching logic and the HUD at different resolutions.

## Geometry and transfer budgets

The shared native/WebGL2 catalog contains **88 GLBs totaling 18,795,136 bytes**. Drawing scene zero of each file once would submit **2,075 primitive instances and 568,844 triangles** in one unbatched geometry pass. The audit walks scene nodes and counts indexed or non-indexed primitives per mesh instance. Actual frame draws depend on visible instances, batching, shadows and other passes. The largest GLB is `sunport_city.glb` at 4,989,080 bytes.

Suggested initial review thresholds are **5 MiB per GLB**, **17 MiB for the raw catalog**, and **10 MiB gzip for the release WASM binary**. The catalog exceeds the 17 MiB review threshold and remains below the 20,000,000-byte limit in `validate_all_assets.py`. Check raw GLB sizes with the audit and compressed WASM size with `gzip -c -9 dist/*.wasm | wc -c` after a clean release Trunk build. Profile the busiest visible scene on each target to set a draw ceiling that meets the frame target.
