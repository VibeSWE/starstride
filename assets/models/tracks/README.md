# Track & Arena 3D Models

Drop `.glb` track or City Trial arena files here matching the `"model"` path in
`assets/data/tracks.json` (for example, `sky_meadow.glb`).

## Export Conventions (Blender -> glTF 2.0 `.glb`)
- Scale: `1.0` unit = `1.0` meter
- Apply transforms before export (`Ctrl+A -> All Transforms`)
- Recommended node prefixes for future automatic parsing:
  - `Collider_*` — solid track/arena collision surfaces
  - `BoostPad_*` — speed boost panels
  - `Ramp_*` — jump/glide launch pads
  - `Rail_*` — grind rail splines
  - `Spawn_*` — player and AI starting points
