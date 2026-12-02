# Starstride frame pacing

Aim for **16.67 ms per presented frame at 60 Hz and p95 below 20 ms** on both native and browser WebGL2. Capture a minute of the same route with a release build on each target after warm-up. Include boosts, rail entry and map changes. Record startup and map-switch hitches separately. Compare browser frame intervals with CPU and GPU traces before attributing missed frames to gameplay.

## Same-frame ordering

The seven-stage contract in `src/game/schedule.rs` is **WorldSync → Input → Physics → Feedback → Animation → Camera → Ui**. Install `StarstrideSchedulePlugin` and assign each system to its set. This lets animation, follow camera and HUD consume this tick's movement, eliminating a one-update stale read. Presentation and intentional camera smoothing still have their own latency.

At inspection, `RacerPlugin` chained six systems from `handle_controls` through `switch_map`, `drive_player_racer`, `update_pickups`, `sync_visuals` and `update_follow_camera`. Preserve the input dependency of a requested map switch before movement. `AnimatorPlugin` separately chained VFX child creation, rig binding, `step_player_animation` and transform application. Two HUD systems and the world's `sync_interactive_visuals` and `flush_audio_cues` ran in Update without cross-plugin ordering. Plugin registration order alone gives no same-tick guarantee. Verify the integrated schedule with a one-tick movement change observed by animation, camera and UI.

## Steady-state work

- **Terrain.** The ground branch of `MegaTerrainField::sample` evaluates height five times for one sample, including four offset probes for its normal. `TerrainSampleCache` stores 256 entries inline, keyed by half-meter XZ cell and vertical band. Clear it on map switches and check classification at deck and cavern boundaries before reusing a quantized result. Fast movement offers fewer repeat cells.
- **HUD.** `update_top_telemetry` has two ECS queries, one for the racer and one for text. `HudUpdateThrottle` gates top telemetry at 50 ms and tracks integer speed, altitude, segments, zone, blink and glide label independently. Compare displayed values before formatting or mutating Bevy text. Keep immediate state transitions responsive. Unchanged frames can skip string allocation and text layout.
- **Collisions and rails.** `drive_player_racer` declares four direct ECS queries (gamepads, pads, ramps and racer), in addition to bundled world parameters. Build indices when geometry changes. `WorldCollisionMap::for_each_candidate_xz` visits each overlapping obstacle once through a callback on its 48 m grid. `RailSpatialIndex::nearest_in_range` searches nearby 32 m segment cells. Both move index construction outside the per-frame query.
- **Visibility.** `VisibilityCuller::should_be_visible` compares squared XZ distance against the show radius for a hidden object and the larger hide radius for a visible one. Write visibility only on a transition to avoid flicker and repeated component changes.

## Reproducible baseline

Run `PYTHONDONTWRITEBYTECODE=1 python3 tools/benchmark_hotpaths.py`. The standard-library benchmark models individual operations. End-to-end timings require a running release build.

| Workload | Observed result |
| --- | --- |
| 200 seeded circles, 10,000 XZ point probes, 1 km square | Identical hit IDs. Exhaustive 2,000,000 tests in 228.84 ms. Grid 8,067 tests in 4.08 ms. Median of three Python batches, excluding grid construction. |
| One ground probe per frame along a 50 m radius turn, 60 seconds at 60 Hz | Cache hits at 4, 12 and 30 m/s were 3,021, 2,000 and 410 of 3,600 (83.9%, 55.6%, 11.4%). |
| One integer speed field oscillating around 70 km/h for 60 seconds | 3,600 unconditional formats. Sampling at 20 Hz gave 1,200 opportunities and dirty checking left 156 formats (95.7% fewer). |

## Geometry and transfer budgets

The shared native/WebGL2 catalog contains **84 GLBs totaling 16,993,820 bytes**. Drawing scene zero of each file once would submit **1,949 primitive instances and 519,817 triangles** in one unbatched geometry pass. The audit walks scene nodes and counts indexed or non-indexed primitives per mesh instance. Actual frame draws depend on visible instances, batching, shadows and other passes. The largest GLB is `sunport_city.glb` at 4,886,668 bytes.

Suggested initial review thresholds are **5 MiB per GLB**, **17 MiB for the raw catalog**, and **10 MiB gzip for the release WASM binary**. Check raw GLB sizes with the audit and compressed WASM size with `gzip -c -9 dist/*.wasm | wc -c` after a clean release Trunk build. These are proposed delivery budgets. Profile the busiest visible scene on each target to set a draw ceiling that meets the frame target.
