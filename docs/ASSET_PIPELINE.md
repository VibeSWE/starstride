# Asset Pipeline Guide

Starstride separates **agent-maintained Rust code** (`src/`) from **human-editable assets** (`assets/`) so models, audio, and machine balance can be iterated without editing Rust.

## 1. Tuning Machines (`assets/data/machines.json`)

Each entry in `machines.json` defines one playable hover-machine:

| Field | Meaning |
| --- | --- |
| `id` | Stable machine identifier (snake_case) |
| `name` | Display name shown on the HUD |
| `archetype` | Flavor tag (`balanced`, `glider`, `drift_boost`, `heavy`) |
| `model` | Relative path under `assets/` to a `.glb` model |
| `primary_color` / `accent_color` | Linear-ish RGB `[0.0..1.0]` used by fallback geometry & VFX |
| `hover_height` | Target height above ground in meters |
| `cruise_speed` / `max_speed` | Auto-cruise speed and top boosted speed (m/s) |
| `acceleration` / `brake_deceleration` | Ground accel/brake responsiveness (m/s²) |
| `turn_rate` / `drift_turn_rate` | Yaw rate while cruising vs. holding the charge button (rad/s) |
| `charge_rate` | Fraction of full charge gained per second while holding the action button |
| `boost_impulse` | Speed added when releasing a full charge (m/s) |
| `glide_lift` / `gravity` | Controls airborne glide duration when pulling back |
| `weight` | Relative mass for drift response, wall recoil and racer-to-racer knockback |

The garage reads the six `stats_rating` values directly from each machine. Rebuild the 168 × 112 transparent thumbnails under `assets/ui/garage/` after a machine model or ID changes. The turntable and surrounding service deck share a separate model. These assets load on first entry to the garage.

```bash
blender -b --factory-startup --python-exit-code 1 -P tools/render_garage_icons.py
python3 -B tools/generate_garage.py
python3 -B tools/validate_all_assets.py
```

## 2. Authoring `.glb` Models in Blender

1. Set scene units to **Metric** (`1.0` Blender unit = `1.0` meter).
2. Orient machines facing **`-Z`** with **`+Y`** up (standard glTF/Bevy convention).
3. Apply transforms before exporting (`Ctrl+A` → *All Transforms*).
4. Export as **glTF Binary (`.glb`)** with embedded textures and Draco compression disabled (unless enabled in Bevy).
5. Save into:
   - `assets/models/machines/<id>.glb`
   - `assets/models/tracks/<id>.glb`

### Catalogs and generation

The runtime loads scene 0 of each catalog model. To rebuild the four race circuits and skies, run these commands at the repository root. Extract the solid obstacles **after** exporting the models so the collision catalog matches the new scenery.

```sh
python3 -B tools/generate_skies.py
blender --background --factory-startup --python-exit-code 1 --python tools/generate_air_ride_tracks.py
python3 -B tools/extract_solid_colliders.py
python3 -B tools/validate_all_assets.py
python3 -B tools/playability_smoke_test.py
```

The Blender exporter imports the mesh helpers in `generate_maps.py`. Running that helper directly also writes prototype maps and can overwrite the shipped island. Keep the island assets in place when rebuilding the circuits.

The other art generators can be run separately.

```sh
python3 tools/generate_characters_and_machines.py
python3 tools/generate_items.py
blender --background --python tools/generate_mr_flying_jelly_bean.py
```

- `machines.json` and `characters.json` describe 8 machines and 7 riders (including Blender-authored `mr_flying_jelly_bean`). Rider multipliers apply before collected patch deltas. Open the garage with G, cycle machines with Tab and switch riders with C.
- `tracks.json` describes the four circuits and two island modes. For each launch ramp, `takeoff.forward` gives the XZ direction of travel and `takeoff.lip` gives the distance from its center to the launch edge. The circuit exporter and simulation use the same values.
- `circuit.json` sets road and curb dimensions, markings and scrape behavior. Rebuild the circuit models after editing geometry or paint. Tune steering, magnetic rail capture and boosted turns in `drift_and_rails.json`.
- `rig_mounts.json` locates each machine’s seat and exhaust in local coordinates. Check rider placement in the menu and exhaust alignment through a turn.
- `lighting.json` sets the sky model, sun, fill light, haze and airborne particles per course. The menu and HUD use Noto Sans subsets licensed under `assets/fonts/OFL.txt`.
- `items.json` contains 23 models across 11 stat patches, 4 breakable boxes and 8 equippable abilities. Box loot tables determine the type and number of rewards.

## 3. Audio & Textures

- Prefer `.ogg` (Vorbis) for audio to keep WebAssembly download sizes small.
- Prefer power-of-two `.png` or `.webp` textures (`512x512` or `1024x1024`) for snappy browser loading.
