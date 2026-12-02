# Character 3D Models

One `.glb` per rider, matching the `"model"` path in `assets/data/characters.json`
(`pip.glb`, `nimba.glb`, `blitz.glb`, `bolder.glb`, `vesper.glb`, `tock.glb`).

The files in this folder are generated, low-poly placeholders:

```bash
python3 tools/generate_characters_and_machines.py
```

The script needs only the Python standard library. It rebuilds every machine and
character model from the colors in the data files, then validates each `.glb`.
It overwrites these files, so save a hand-made replacement under the same name
only once you no longer want the generated version (or remove that id from the
script's `CHARACTER_BUILDERS` table and stop running it for that rider).

## Conventions

- Forward direction: `-Z` (the rider's face looks down `-Z`)
- Up direction: `+Y`
- Scale: about 0.9 m tall, 0.6-1.0 m wide
- Origin: on the ground between the feet, so a rider can be parented to a
  machine's seat without an offset
- One root node named after the character `id`, with one named child node per
  part (`body`, `eyes`, `feet`, `hands`, plus per-rider parts such as `ears`,
  `cape`, `crest`, `scarf` or `windup_key`)
- Untextured PBR metallic-roughness materials (`primary`, `accent`, `glow`, ...);
  `glow` parts also set an emissive color
- Positions and unit normals only: no UVs, skins or animations yet

## Roster

| File | Rider | Silhouette |
| --- | --- | --- |
| `pip.glb` | Pip | Round sprout, forehead goggles, star-tipped antenna |
| `nimba.glb` | Nimba | Cloud puffs piled on top, scarf with trailing tails |
| `blitz.glb` | Blitz | Fox kit with pointed ears, muzzle and bushy tail |
| `bolder.glb` | Bolder | Faceted rock golem, glowing crystal crest, big fists |
| `vesper.glb` | Vesper | Tall bat ears, glowing visor band, collar and cape |
| `tock.glb` | Tock | Barrel robot, face screen, antenna bulb, wind-up key |
