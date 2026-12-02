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
| `weight` | Relative mass for future collisions and City Trial knockback |

## 2. Authoring `.glb` Models in Blender

1. Set scene units to **Metric** (`1.0` Blender unit = `1.0` meter).
2. Orient machines facing **`-Z`** with **`+Y`** up (standard glTF/Bevy convention).
3. Apply transforms before exporting (`Ctrl+A` → *All Transforms*).
4. Export as **glTF Binary (`.glb`)** with embedded textures and Draco compression disabled (unless enabled in Bevy).
5. Save into:
   - `assets/models/machines/<id>.glb`
   - `assets/models/tracks/<id>.glb`

### Recommended Track Node Naming (for Upcoming Track Loader)

Name special helper objects in Blender with these prefixes so future scene loaders can wire them up automatically:

- `Collider_*` — solid collision geometry
- `BoostPad_*` — speed boost panels
- `Ramp_*` — glide launch ramps
- `Rail_*` — grind rail splines
- `Spawn_*` — racer start transforms
- `PatchSpawn_*` — City Trial stat-patch & box spawn anchors

## 3. Audio & Textures

- Prefer `.ogg` (Vorbis) for audio to keep WebAssembly download sizes small.
- Prefer power-of-two `.png` or `.webp` textures (`512x512` or `1024x1024`) for snappy browser loading.
