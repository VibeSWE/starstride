# Item models

Use metric units. Export with +Y up and the display face looking toward −Z. Place the origin at the center of the pickup or crate so it rotates in place. Crates extend 0.60 m below the pivot and stand 1.20 m tall. Patch emblems are about 1 m tall. Ability totems span roughly 0.9–1.4 m along their longest axis.

In Blender, apply object transforms and export the display meshes to a single default scene using glTF Binary with embedded resources and Draco disabled. Use solid PBR materials and reserve emissive detail for silhouettes, glyphs, and status lights.

Replace the file named in the item catalog. Use the stable item ID with the prefix for its section, such as `patch_top_speed.glb`, `box_cobalt_box.glb`, or `ability_plasma_arc.glb`. Paths in the catalog are relative to the assets directory.

Running `python3 tools/generate_items.py` from the repository root rebuilds every catalog model and overwrites custom replacements.
