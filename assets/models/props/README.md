# Grand Island scenery props

Each GLB contains one scene with named mesh parts and flat-shaded materials. Coordinates below use glTF axes, with +Y up and ground at Y = 0. Glowing details use emissive materials. All geometry is uncompressed and uses meters.

| Model | Bytes | Triangles | X (m) | Y (m) | Z (m) |
|---|---:|---:|---|---|---|
| city_lamppost | 31200 | 464 | -0.46 to 0.46 | 0.00 to 5.00 | -0.46 to 0.46 |
| harbor_buoy | 41076 | 536 | -0.78 to 0.78 | 0.00 to 2.50 | -0.78 to 0.78 |
| mine_cart | 68372 | 736 | -1.01 to 1.01 | -0.00 to 1.38 | -0.67 to 0.67 |
| pine_tree | 31128 | 528 | -1.72 to 1.72 | 0.00 to 5.93 | -1.72 to 1.72 |
| saloon_sign | 48844 | 858 | -1.21 to 1.25 | 0.00 to 3.92 | -0.16 to 0.16 |
| sky_gazebo_pillar | 34776 | 560 | -0.88 to 0.88 | 0.00 to 5.00 | -0.88 to 0.88 |
| volcano_crystal | 20164 | 252 | -1.09 to 1.04 | 0.00 to 3.00 | -1.06 to 1.00 |
| western_cactus | 47072 | 884 | -1.10 to 1.10 | 0.00 to 3.50 | -0.40 to 0.40 |

Regenerate the kit from the repository root with Blender 5.2.

```sh
blender --background --python tools/generate_biome_props.py
```
