# Machine 3D Models

Drop `.glb` models here matching the `"model"` path in `assets/data/machines.json`
(for example, `comet_star.glb`, `zephyr_wing.glb`, `turbo_wedge.glb`, `anvil_cruiser.glb`).

## Export Conventions (Blender -> glTF 2.0 `.glb`)
- Forward direction: `-Z` (standard glTF/Bevy forward)
- Up direction: `+Y`
- Recommended scale: ~2.0 m long, ~1.8 m wide, ~0.6 m tall
- Origin: center of the machine underside/hover plane

If a `.glb` file is not present yet, Starstride automatically renders a stylized
procedural placeholder mesh using the machine's colors from `machines.json`.
