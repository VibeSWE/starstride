"""Regenerate the four Air Ride GLBs in Blender background mode."""

import json
import math
import random
import struct
import sys
import tempfile
from pathlib import Path

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_maps as maps

ROOT = Path(__file__).resolve().parents[1]
TAU = math.tau


def terrain(mesh, center, rings, sides, rng):
    """Stitch irregular contour rings into a continuous faceted landform."""
    x, z = center
    bearings = [(i + rng.uniform(-0.19, 0.19)) * TAU / sides for i in range(sides)]
    profile = [rng.uniform(0.9, 1.1) for _ in bearings]
    previous = None
    for radius, height, relief, material in rings:
        current = [
            (
                x + radius * p * math.cos(a),
                height + rng.uniform(-relief, relief),
                z + radius * p * math.sin(a),
            )
            for p, a in zip(profile, bearings)
        ]
        if previous:
            surface = mesh.prim(material)
            for i in range(sides):
                j = (i + 1) % sides
                surface.add_tri_flat(previous[i], current[i], previous[j])
                surface.add_tri_flat(previous[j], current[i], current[j])
        previous = current


def meadow(g, mesh, rng):
    g.add_material("Petal", (1, 0.59, 0.70))
    for i in range(20):
        a = i * TAU / 20
        x, z = 100 * math.cos(a), 103 * math.sin(a)
        h = rng.uniform(7, 16)
        terrain(
            mesh,
            (x, z),
            [
                (22, -0.5, 0, ""),
                (15, h * 0.65, 2, "HillGreen"),
                (7, h, 1, "Ground"),
                (0, h + 1, 0, "Ground"),
            ],
            12,
            rng,
        )
        for dx in (-3, 4):
            pos = (x + dx, h - 1, z)
            mesh.add_cylinder(pos, 0.75, 0.55, 5, 7, "Wood")
            if i % 3:
                for dy, r in [(3, 3.7), (6, 2.8), (9, 1.8)]:
                    mesh.add_cylinder((x + dx, h + dy, z), r, 0.12, 4.5, 7, "Foliage")
            else:
                for off, lift in [(-2, 4), (2, 4), (0, 6)]:
                    mesh.add_dome((x + dx + off, h + lift, z), 3.3, 3.8, 3, 8, "Petal")
    # Voussoirs: individually cut wedge stones around each aqueduct opening.
    for cx in range(-30, 31, 10):
        for i in range(9):
            a, b = math.pi * i / 9 + 0.008, math.pi * (i + 1) / 9 - 0.008
            faces = [
                [
                    (cx + r * math.cos(t), 5 + r * math.sin(t), z)
                    for r, t in [(4, a), (5, a), (5, b), (4, b)]
                ]
                for z in (-29, -26)
            ]
            p = mesh.prim("Stone")
            p.add_quad_flat(*faces[0][::-1])
            p.add_quad_flat(*faces[1])
            for j in range(4):
                k = (j + 1) % 4
                p.add_quad_flat(faces[0][j], faces[0][k], faces[1][k], faces[1][j])
        mesh.add_box((cx - 5, 2.5, -27.5), (2, 5, 3), "Stone")
        mesh.add_box((cx, 10.4, -27.5), (10, 0.9, 3.6), "Stone")
    for h, r in [(34, 5), (38, 3.4)]:
        mesh.add_torus((0, h, 0), r, 0.2, 24, 5, "Gold", tilt_z=0.32)
    for i in range(5):
        a = i * TAU / 5
        mesh.add_dome((5 * math.cos(a), 34, 5 * math.sin(a)), 0.85, 1.5, 2, 5, "Gold")


def caldera(g, mesh, rng):
    terrain(
        mesh,
        (0, 0),
        [
            (138, -1, 0, ""),
            (127, 29, 11, "Basalt"),
            (117, 16, 5, "Obsidian"),
            (110, 18, 4, "Basalt"),
            (100, 7, 2, "Obsidian"),
            (85, -1, 0, "Basalt"),
        ],
        64,
        rng,
    )
    terrain(
        mesh,
        (0, 0),
        [
            (51, -0.4, 0, ""),
            (45, 8, 3, "Basalt"),
            (40, 4, 1, "Obsidian"),
            (37, 5, 1, "Basalt"),
            (33, 0.2, 0, "Obsidian"),
        ],
        42,
        rng,
    )
    for i in range(24):
        a = i * TAU / 24
        x, z = 108 * math.cos(a), 108 * math.sin(a)
        for j in range(3):
            mesh.add_cylinder(
                (x + j * 3, 0, z + j), 3.3, 2.9, rng.uniform(16, 34), 6, "Basalt"
            )
        points = [
            (r * math.cos(a + t), 0.3, r * math.sin(a + t))
            for r, t in [(24, 0), (27, 0.05), (30, 0.02), (34, 0.09)]
        ]
        mesh.add_tube_spline(points, 0.20, 4, "BoostPadGlow")
    for x in range(-18, 19, 6):
        for z in (-78, -55):
            mesh.add_box((x, 1.6, z), (1.8, 3.6, 2.7), "Obsidian")
            mesh.add_box((x, 3.5, z), (2, 0.35, 3), "Lava")
    for z in (-78, -55):
        mesh.add_box((0, 2.9, z), (38, 1, 1.6), "Obsidian")


def glacier(g, mesh, rng):
    g.add_material("Spruce", (0.09, 0.30, 0.35))
    g.add_material("DeepIce", (0.31, 0.69, 0.90), roughness=0.13, metallic=0.28)
    for i in range(22):
        a = i * TAU / 22
        x, z = 111 * math.cos(a), 111 * math.sin(a)
        h = rng.uniform(24, 47)
        terrain(
            mesh,
            (x, z),
            [
                (22, -1, 0, ""),
                (16, h * 0.32, 3, "AlpineRock"),
                (9, h * 0.64, 4, "DeepIce"),
                (4, h * 0.85, 2, "SnowPeak"),
                (0, h, 0, "SnowPeak"),
            ],
            10,
            rng,
        )
        for j in range(4):
            b = a + 0.023 * j
            r = rng.uniform(85, 89)
            for lift, width in [(0, 2.7), (3, 1.9), (5, 1.2)]:
                mesh.add_cylinder(
                    (r * math.cos(b), lift, r * math.sin(b)),
                    width,
                    0.05,
                    4.2,
                    7,
                    "Spruce",
                )
    for z in range(-32, 25, 7):
        for side in (-1, 1):
            x = 60 + side * 13
            terrain(
                mesh,
                (x, z),
                [
                    (2.8, -0.2, 0, ""),
                    (2.4, 7, 1, "DeepIce"),
                    (0.1, 13, 0, "CrystalGlow"),
                ],
                5,
                rng,
            )
    for side in (-1, 1):
        points = [(60 + side * 13 - 0.005 * z * z, 1, z) for z in range(-30, 25, 6)]
        mesh.add_tube_spline(points, 1.35, 6, "DeepIce")


def nebula(g, mesh, rng):
    for i in range(18):
        a = i * TAU / 18
        x, z = 102 * math.cos(a), 102 * math.sin(a)
        h = rng.uniform(-6, 5)
        for y, r, s, d, m in [
            (h - 9, 2, 8, 6, "DeckMetal"),
            (h - 3, 8, 9, 1, "NeonMagenta"),
            (h - 2, 9, 10, 1, "DeckMetal"),
            (h - 1, 10, 9, 1, "DeckMetal"),
        ]:
            mesh.add_cylinder((x, y, z), r, s, d, 6, m)
        mesh.add_cylinder((x, h, z), 1.6, 0.2, 7, 6, "StarGold")
    for x, z in [(0, 64), (66, 0), (0, -66), (-66, 0)]:
        for y, r, s, h, m in [
            (-8, 8, 15, 5, "DeckMetal"),
            (-3, 15, 17, 1, "NeonCyan"),
            (-2, 17, 18, 1, "DeckMetal"),
            (-1, 18, 17, 0.94, "DeckMetal"),
        ]:
            mesh.add_cylinder((x, y, z), r, s, h, 6, m)
    for i in range(90):
        a = rng.random() * TAU
        r = rng.uniform(87, 145)
        mesh.add_dome(
            (r * math.cos(a), rng.uniform(9, 49), r * math.sin(a)),
            0.4,
            0.8,
            2,
            5,
            "StarGold",
        )


ENVIRONMENTS = dict(
    sky_meadow=meadow, ember_caldera=caldera, glacier_drift=glacier, nebula_rails=nebula
)


def generate(track, staging):
    name = track["id"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    g = maps.BUILDERS[name](track)
    mesh = maps.MeshBuilder()
    ENVIRONMENTS[name](g, mesh, random.Random(name))
    g.add_mesh_node("Collider_Landmark_Scenery", mesh)
    # Sample the polar centerline through every configured gameplay anchor.
    points = [track["spawn"]] + [
        v["position"]
        for key in ("checkpoints", "ramps", "boost_pads")
        for v in track[key]
    ]
    anchors = sorted({(math.atan2(z, x), math.hypot(x, z)) for x, _, z in points})
    route = []
    for i, (a, r) in enumerate(anchors):
        b, s = anchors[(i + 1) % len(anchors)]
        if i == len(anchors) - 1:
            b += TAU
        n = max(1, math.ceil((b - a) / 0.08))
        for j in range(n):
            t = j / n
            angle = a + (b - a) * t
            radius = r + (s - r) * t
            route.append((radius * math.cos(angle), -0.20, radius * math.sin(angle)))
    deck = maps.MeshBuilder()
    deck.add_track_ribbon(route, 21, 0.2, 1.1, 0.35, "Track", "TrackCurb")
    for i, (x, _, z) in enumerate(route):
        if i % 4:
            continue
        a = math.atan2(z, x)
        for sign in (-1, 1):
            deck.add_box(
                (x + 8.8 * sign * math.cos(a), 0.025, z + 8.8 * sign * math.sin(a)),
                (0.32, 0.05, 2.3),
                "BoostPadGlow",
                -a + sign * 0.4,
            )
    g.add_mesh_node("AlignedRibbon", deck)
    for i, checkpoint in enumerate(track["checkpoints"], 1):
        g.add_empty_node(f"Checkpoint_{i:02}", tuple(checkpoint["position"]))
    staging.write_bytes(g.build_glb())
    bpy.ops.import_scene.gltf(filepath=str(staging), merge_vertices=True)
    objects = bpy.data.objects
    objects.remove(objects["Collider_Track_Main"], do_unlink=True)
    objects["AlignedRibbon"].name = "Collider_Track_Main"
    ground = objects["Collider_Ground"]
    scale = track["arena_radius"] / (ground.dimensions.x / 2)
    ground.scale.x *= scale
    ground.scale.y *= scale
    ground.location.z -= 12 if name == "nebula_rails" else 0.28
    for obj in list(objects):
        if "SkyPlatform" in obj.name:
            obj.location.z -= 0.4
        if any(word in obj.name for word in ("Arch", "Gate", "SkyPlatform")):
            bevel = obj.modifiers.new("Chamfer", "BEVEL")
            bevel.width = 0.23
            bevel.segments = 1
    scene = bpy.context.scene
    scene.name = name
    scene["sky_color"] = track["sky_color"]
    scene["arena_radius"] = track["arena_radius"]
    dest = ROOT / "assets" / track["model"]
    bpy.ops.export_scene.gltf(
        filepath=str(dest),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_extras=True,
        export_draco_mesh_compression_enable=False,
    )
    raw = dest.read_bytes()
    length = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + length])
    assert doc["scenes"][0]["nodes"]
    triangles = sum(
        doc["accessors"][prim["indices"]]["count"] // 3
        for m in doc["meshes"]
        for prim in m["primitives"]
    )
    assert len(raw) < 800000 and triangles < 25000
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(dest))
    road = bpy.data.objects["Collider_Track_Main"]
    for x, _, z in points:
        hit, point, _, _ = road.ray_cast((x, -z, 1), (0, 0, -1))
        assert hit and abs(point.z) < 0.001, (name, x, z)
    print("VERIFIED", name, len(raw), triangles)


with tempfile.TemporaryDirectory() as tmp:
    for track in json.loads((ROOT / "assets/data/tracks.json").read_text())["tracks"]:
        if track["id"] in ENVIRONMENTS:
            generate(track, Path(tmp) / "geometry.glb")
