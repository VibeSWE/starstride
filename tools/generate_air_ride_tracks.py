"""Regenerate the four Air Ride GLBs in Blender background mode."""

import itertools
import json
import math
import random
import struct
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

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
            mesh.add_cylinder(pos, 0.75, 0.55, 5, 6, "Wood", cap_top=False, cap_bottom=False)
            if i % 3:
                for dy, r in [(3, 3.7), (6, 2.8), (9, 1.8)]:
                    mesh.add_cylinder((x + dx, h + dy, z), r, 0.0, 4.5, 6, "Foliage", cap_top=False)
            else:
                for off, lift in [(-2, 4), (2, 4), (0, 6)]:
                    mesh.add_dome((x + dx + off, h + lift, z), 3.3, 3.8, 2, 7, "Petal")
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
            # Even the innermost random vertex of the canyon skirt must be
            # outside the road, the guardrail and the airborne camera boom.
            (152, -1, 0, ""),
            (142, 29, 11, "Basalt"),
            (132, 16, 5, "Obsidian"),
            (125, 18, 4, "Basalt"),
            (115, 7, 2, "Obsidian"),
            (103, -1, 0, "Basalt"),
        ],
        64,
        rng,
    )
    terrain(
        mesh,
        (0, 0),
        [
            (47, -0.4, 0, ""),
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
            mesh.add_cylinder((x + j * 3, 0, z + j), 3.3, 2.9, rng.uniform(16, 34), 6, "Basalt")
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
            r = rng.uniform(89, 94)
            for lift, width in [(0, 2.7), (3, 1.9), (5, 1.2)]:
                mesh.add_cylinder(
                    (r * math.cos(b), lift, r * math.sin(b)),
                    width,
                    0.0,
                    4.2,
                    6,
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


ENVIRONMENTS = {
    "sky_meadow": meadow,
    "ember_caldera": caldera,
    "glacier_drift": glacier,
    "nebula_rails": nebula,
}


def track_frames(points):
    """Right and forward directions used by the ribbon mesh and racing AI."""
    result = []
    for i, p in enumerate(points):
        tangent = maps.v_sub(points[(i + 1) % len(points)], points[i - 1])
        dx, _, dz = maps.v_norm(tangent)
        result.append((p, (-dz, 0, dx), (dx, 0, dz)))
    return result


def racing_trim(g, track, route, cfg, winding):
    paint = cfg["paint"][track["id"]]
    g.add_material("Snow", (1, 0.98, 0.92), emissive=(0.16, 0.15, 0.13))
    g.add_material("Ink", (0.07, 0.14, 0.26), roughness=0.56, double_sided=True)
    g.add_material(
        "Stripe",
        paint["stripe"],
        emissive=tuple(c**2 * 0.28 for c in paint["stripe"]),
        double_sided=True,
    )
    g.add_material("Rim", paint["rim"], emissive=tuple(c**2 * 0.32 for c in paint["rim"]))
    g.add_material("Signal", (1, 0.84, 0.10), emissive=(0.90, 0.54, 0.02), double_sided=True)
    trim = maps.MeshBuilder()
    rings = track_frames(route)
    hw = cfg["half_width"]
    curb = cfg["curb_width"]
    top = cfg["curb_mesh_height"]

    def edge(i, offset, h):
        (x, _, z), right, _ = rings[i % len(rings)]
        return (x + offset * right[0], h, z + offset * right[2])

    for i, ((x, _, z), right, forward) in enumerate(rings):
        for side in (-1, 1):
            a, b = sorted((hw * side, (hw + curb) * side))
            color = "Snow" if i % 2 else "Stripe"
            trim.prim(color).add_quad_flat(
                edge(i, a, top + 0.016),
                edge(i, b, top + 0.016),
                edge(i + 1, b, top + 0.016),
                edge(i + 1, a, top + 0.016),
            )
            # Candy-stripe the inside face as well. This remains visible from a low chase camera.
            d = side * (hw - 0.014)
            face = [
                edge(i, d, 0),
                edge(i + 1, d, 0),
                edge(i + 1, d, top + 0.006),
                edge(i, d, top + 0.006),
            ]
            trim.prim(color).add_quad_flat(*(face if side < 0 else face[::-1]))
            for near, far, material in [(0.0, 0.76, "Rim"), (0.76, 0.94, "Snow")]:
                a, b = sorted(((hw - far) * side, (hw - near) * side))
                trim.prim(material).add_quad_flat(
                    edge(i, a, 0.014),
                    edge(i, b, 0.014),
                    edge(i + 1, b, 0.014),
                    edge(i + 1, a, 0.014),
                )
            if i % 3 == 1:
                # Swept kite-shaped markers point down each shoulder.
                a = edge(i, side * (hw - 1.82), 0.028)

                def at(s, t, origin=a, right=right, forward=forward):
                    return maps.v_add(
                        origin, maps.v_add(maps.v_scale(right, s), maps.v_scale(forward, t))
                    )

                for sign in (-1, 1):
                    p = [at(0, 1.2), at(0, 0.45), at(0.51 * sign, -0.83), at(0.51 * sign, -0.08)]
                    trim.prim("Rim").add_quad_flat(*(p if sign > 0 else p[::-1]))
        if i % 8 == 3:
            # Place the signs beyond the outside curb, angled toward oncoming traffic.
            side = -winding
            origin = edge(i, side * (hw + 4.3), 2.45)
            across = maps.v_norm(maps.v_sub(right, maps.v_scale(forward, side * 0.70)))
            toward = maps.v_norm(
                maps.v_add(maps.v_scale(right, -side * 0.70), maps.v_scale(forward, -1))
            )

            def sign_pt(u, v, d=0, origin=origin, across=across, toward=toward):
                return (
                    origin[0] + across[0] * u + toward[0] * d,
                    origin[1] + v,
                    origin[2] + across[2] * u + toward[2] * d,
                )

            for m, u, v, depth in [("Stripe", 3.05, 1.22, 0), ("Ink", 2.9, 1.08, 0.035)]:
                trim.prim(m).add_quad_flat(
                    sign_pt(-u, -v, depth),
                    sign_pt(u, -v, depth),
                    sign_pt(u, v, depth),
                    sign_pt(-u, v, depth),
                )
            for dx in (-1.5, 0, 1.5):
                for dy in (-0.82, 0.82):
                    trim.prim("Signal").add_quad_flat(
                        sign_pt(dx - winding * 0.82, dy, 0.065),
                        sign_pt(dx - winding * 0.07, dy, 0.065),
                        sign_pt(dx + winding * 0.78, 0, 0.065),
                        sign_pt(dx + winding * 0.03, 0, 0.065),
                    )
            for dx in (-1.9, 1.9):
                trim.add_box(sign_pt(dx, -1.75, -0.14), (0.22, 2.6, 0.22), "Ink")

    yaw = math.radians(track["spawn_yaw_deg"])
    x, _, z = track["checkpoints"][0]["position"]

    def finish(u, v, h=0.026):
        return maps.v_add((x, h, z), maps.rot_y((u, 0, -v), yaw))

    # The timing line is perpendicular to the starting grid, independent of the corner tangent.
    for ix in range(-10, 10):
        for iz in (-1, 0):
            square = "Snow" if (ix + iz) % 2 else "Ink"
            a, b = ix * 0.93, (ix + 1) * 0.93
            trim.prim(square).add_quad_flat(
                finish(a, iz), finish(b, iz), finish(b, iz + 1), finish(a, iz + 1)
            )
    for z0 in (-1.21, 1.0):
        trim.prim("Signal").add_quad_flat(
            finish(-9.3, z0), finish(9.3, z0), finish(9.3, z0 + 0.21), finish(-9.3, z0 + 0.21)
        )
    # Finish-line pennants repeat the racing colours overhead.
    for side in (-1, 1):
        trim.add_box(finish(side * 12.5, 0, 4.1), (0.26, 9.2, 0.26), "Ink")
        trim.add_box(finish(side * 12.5, 0, 8.78), (0.5, 0.5, 0.5), "Signal")
    for i in range(-10, 10):

        def cord(t):
            return finish(t * 1.25, 0, 7.35 + 0.012 * t * t)

        a, b = cord(i), cord(i + 1)
        trim.prim("Ink").add_quad_flat(
            a, b, maps.v_add(b, (0, 0.08, 0)), maps.v_add(a, (0, 0.08, 0))
        )
        trim.prim(["Signal", "Stripe", "Rim", "Stripe"][i % 4]).add_tri_flat(
            a, maps.v_add(cord(i + 0.5), (0, -1.14, -0.16)), b
        )
    g.add_mesh_node("Course_Markings", trim)
    return rings


def garden(g, rings):
    """A meadow of billowing blossom trees, buttercups and striped sky balloons."""
    rng = random.Random(318)
    mesh = maps.MeshBuilder()
    g.add_material("Leaf", (0.51, 0.84, 0.22))
    g.add_material("Rose", (0.99, 0.31, 0.48))
    g.add_material("Canvas", (1, 0.88, 0.55), double_sided=True)
    for i, (pos, right, _) in enumerate(rings):
        side = -1 if i % 2 else 1
        margin = rng.uniform(14.4, 19.1)
        x, _, z = maps.v_add(pos, maps.v_scale(right, side * margin))
        # Keep the orchard out of the hillsides and away from signposts.
        if any(
            math.hypot(x - cx, z - cz) < radius + 2.6
            for (cx, _, cz), radius, _ in maps.SKY_MEADOW_HILLS
        ) or (i % 8 == 3 and side == 1):
            side *= -1
            x, _, z = maps.v_add(pos, maps.v_scale(right, side * margin))
        if i % 9 == 0:
            h = rng.uniform(3.3, 6.0)
            mesh.add_cylinder((x, -0.4, z), 0.51, 0.40, h, 6, "Wood", cap_bottom=False)
            for dx, dy, r, paint in [
                (-1, 0, 2.7, "Rose"),
                (1.7, 0.6, 2.32, "Petal"),
                (0, 2, 2.4, "Petal"),
            ]:
                mesh.add_dome((x + dx, h + dy - 1.2, z), r, r * 1.24, 2, 6, paint)
                mesh.add_cylinder(
                    (x + dx, h + dy - 2.2, z), 0.35, r, 1, 6, paint, cap_top=False, cap_bottom=False
                )
        else:
            size = rng.uniform(0.95, 2.1)
            mesh.add_dome((x, -0.31, z), size, size * 0.84, 2, 6, "Leaf" if i % 3 else "Foliage")
        # Little dots of colour in the tall grass on the verge.
        for _ in range(2):
            x1, _, z1 = maps.v_add(pos, maps.v_scale(right, side * rng.uniform(12.3, 16.5)))
            cx, cz = x1 + rng.uniform(-1, 1), z1 + rng.uniform(-1, 1)
            h = rng.uniform(0.25, 0.88)
            w = h * 0.42
            mesh.prim("Leaf").add_tri_flat((cx - w, -0.32, cz), (cx + w, -0.32, cz), (cx, h, cz))
            p = mesh.prim(rng.choice(["Snow", "Signal", "Petal", "Rose"]))
            p.add_quad_flat(
                (cx - w, h, cz),
                (cx, h - w * 0.34, cz + w),
                (cx + w, h, cz),
                (cx, h + w * 0.34, cz - w),
            )
    g.add_mesh_node("Meadow_Orchards", mesh)

    fleet = maps.MeshBuilder()
    for x, y, z, r, m in [
        (81, 19, -35, 5, "Stripe"),
        (65, 25, -75, 5.5, "Rim"),
        (-15, 20, -90, 4, "Rose"),
        (-87, 24, 4, 6.5, "Stripe"),
        (-22, 27, 80, 6, "Rim"),
        (43, 22, 94, 4.6, "Rose"),
    ]:

        def silk(i, h, radius, x=x, y=y, z=z, r=r):
            a = TAU * i / 12
            return (x + r * radius * math.cos(a), y + h * r, z + r * radius * math.sin(a))

        bands = [(-1.25, 0.22), (-0.3, 0.89), (0.2, 1), (0.73, 0.8), (1, 0.33), (1.05, 0)]
        for i in range(12):
            for a, b in itertools.pairwise(bands):
                p = fleet.prim(m if i % 2 == 0 else "Canvas")
                p.add_quad_flat(silk(i, *a), silk(i, *b), silk(i + 1, *b), silk(i + 1, *a))
        fleet.add_cylinder((x, y - 1.91 * r, z), r * 0.23, r * 0.27, r * 0.36, 7, "Wood")
        for dx in (-0.17, 0.17):
            fleet.add_box((x + r * dx, y - r * 1.4, z), (0.10, 0.39 * r, 0.10), "Ink")
    g.add_mesh_node("Meadow_Balloons", fleet)


def roadside(g, name, rings, hw):
    """Give the verge a distinct silhouette and rhythm at chase-camera height."""
    mesh = maps.MeshBuilder()
    rng = random.Random(879)
    count = len(rings)

    def point(i, side, margin, height):
        (x, _, z), right, _ = rings[i % count]
        d = side * (hw + margin)
        return (x + d * right[0], height, z + d * right[2])

    for side in (-1, 1):
        for i in range(count):

            def strip(d0, d1, end0, end1, h, material, i=i, side=side):
                a, b = sorted((side * d0, side * d1))
                c, d = sorted((side * end0, side * end1))
                mesh.prim(material).add_quad_flat(
                    point(i, side, side * a, h),
                    point(i, side, side * b, h),
                    point(i + 1, side, side * d, h),
                    point(i + 1, side, side * c, h),
                )

            if name == "ember_caldera":
                # Jagged pools of hot rock, broken up by black basalt at the edge.
                strip(2.0, 9.0, 2.0, 9.0, -0.17, "Lava")
                if i % 4 != 0:
                    u, v = rng.uniform(3, 6), rng.uniform(4, 7)
                    strip(u, u + rng.uniform(0.14, 0.82), v, v + 0.16, -0.13, "Signal")
                if i % 4 == (1 if side > 0 else 3):
                    x, _, z = point(i, side, rng.uniform(4.0, 8.0), 0)
                    h = rng.uniform(1.2, 5.1)
                    mesh.add_cylinder(
                        (x, -0.28, z),
                        1.88,
                        1.18,
                        h,
                        5,
                        "Obsidian",
                        cap_bottom=False,
                        smooth_sides=False,
                    )
                    mesh.add_cylinder(
                        (x, h - 0.29, z), 1.18, 1.08, 0.27, 5, "Lava", cap_bottom=False
                    )
                    mesh.add_cylinder(
                        (x, h - 0.02, z),
                        1.08,
                        0.71,
                        0.73,
                        5,
                        "Basalt",
                        cap_bottom=False,
                        smooth_sides=False,
                    )
            elif name == "glacier_drift" and i % 6 == (0 if side > 0 else 2):
                # Gem fans in the snow. Three pieces share a base but grow
                # along different axes, with alternating facets catching light.
                x, y, z = point(i, side, rng.uniform(4.8, 8.0), -0.4)
                h = rng.uniform(2.1, 5.9)
                for j in [-1, 1, 0]:
                    size = h * (0.65 if j else 1.0)
                    tilt = j * 0.49
                    ring = []
                    for k in range(5):
                        a = k * TAU / 5
                        ring.append(
                            (
                                x + size * (0.16 * math.cos(a) + tilt),
                                y + size * 0.7,
                                z + size * (0.16 * math.sin(a) + 0.12 * j),
                            )
                        )
                    tip = (x + size * tilt * 1.38, y + size, z + size * 0.18 * j)
                    for k in range(5):
                        mesh.prim("SnowPeak" if k % 3 == 1 else "CrystalGlow").add_tri_flat(
                            ring[k], ring[k - 1], tip
                        )
                        mesh.prim("DeepIce" if k % 2 else "CrystalGlow").add_tri_flat(
                            (x, y, z), ring[k - 1], ring[k]
                        )
                mesh.add_dome((x, -0.4, z), 2.55, 0.94, 2, 7, "SnowPeak")
            elif name == "nebula_rails":
                # Glowing outriggers far below the roadway outline its shape
                # when the player is looking down at the next curve.
                strip(1.18, 2.4, 1.18, 2.4, -1.7, "DeckMetal")
                strip(2.4, 2.77, 2.4, 2.77, -1.7, "NeonCyan" if i % 8 > 1 else "NeonMagenta")
                if i % 6 == (1 if side > 0 else 4):
                    x, y, z = point(i, side, 3.1, -0.72)
                    mesh.add_cylinder((x, y, z), 0.87, 0.65, 1.5, 6, "DeckMetal")
                    mesh.add_cylinder((x, y + 1.5, z), 0.68, 0.68, 0.26, 6, "NeonCyan")
                    mesh.add_cylinder(
                        (x, y + 2.1, z),
                        0.04,
                        0.61,
                        1.08,
                        5,
                        "StarGold",
                        cap_bottom=False,
                        smooth_sides=False,
                    )
                    mesh.add_cylinder(
                        (x, y + 3.18, z), 0.61, 0, 1.08, 5, "StarGold", smooth_sides=False
                    )
    g.add_mesh_node("Course_Verge", mesh)


def generate(track, staging):
    name = track["id"]
    cfg = json.loads((ROOT / "assets/data/circuit.json").read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    g = maps.BUILDERS[name](track)
    mesh = maps.MeshBuilder()
    ENVIRONMENTS[name](g, mesh, random.Random(name))
    g.add_mesh_node("Collider_Landmark_Scenery", mesh)
    # Sample the polar centerline through every configured gameplay anchor.
    points = [track["spawn"]] + [
        v["position"] for key in ("checkpoints", "ramps", "boost_pads") for v in track[key]
    ]
    route, winding = maps.circuit_route(track, cfg)
    rings = racing_trim(g, track, route, cfg, winding)
    if name == "sky_meadow":
        garden(g, rings)
    else:
        roadside(g, name, rings, cfg["half_width"])
    for i, checkpoint in enumerate(track["checkpoints"], 1):
        g.add_empty_node(f"Checkpoint_{i:02}", tuple(checkpoint["position"]))
    staging.write_bytes(g.build_glb())
    bpy.ops.import_scene.gltf(filepath=str(staging), merge_vertices=True)
    objects = bpy.data.objects
    ground = objects["Collider_Ground"]
    scale = track["arena_radius"] / (ground.dimensions.x / 2)
    ground.scale.x *= scale
    ground.scale.y *= scale
    ground.location.z -= 12 if name == "nebula_rails" else 0.28
    for obj in list(objects):
        if "SkyPlatform" in obj.name:
            obj.location.z -= 0.4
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
    assert len(raw) < 800000 and triangles < 25000, (name, len(raw), triangles)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(dest))
    road = bpy.data.objects["Collider_Track_Main"]
    for x, _, z in points:
        hit, point, _, _ = road.ray_cast((x, -z, 1), (0, 0, -1))
        assert hit and abs(point.z) < 0.001, (name, x, z)
    # Ray-cast the reimported wedges at both ends, including rotated jumps.
    # Bevy (x, y, z) becomes Blender (x, -z, y). Arrow decals sit 4 cm up.
    for i, ramp in enumerate(track["ramps"], 1):
        obj = bpy.data.objects[f"Ramp_{i:02}"]
        local = obj.matrix_world.inverted()
        down = local.to_3x3() @ Vector((0, 0, -1))
        x, y, z = ramp["position"]
        dx, dz = ramp["takeoff"]["forward"]
        forward = Vector((dx, -dz, 0)).normalized()
        rise = ramp["size"][1]
        low = min(0.28, rise * 0.14)
        for t in [-0.8, 0.8]:
            origin = Vector((x, -z, 100)) + forward * (t * ramp["takeoff"]["lip"])
            hit, point, _, _ = obj.ray_cast(local @ origin, down)
            floor = y - rise / 2 + low + (rise - low) * (1 + t) / 2
            assert hit and abs((obj.matrix_world @ point).z - floor) < 0.05, (name, i, t)
    print("VERIFIED", name, len(raw), triangles)


with tempfile.TemporaryDirectory() as tmp:
    for track in json.loads((ROOT / "assets/data/tracks.json").read_text())["tracks"]:
        if track["id"] in ENVIRONMENTS:
            generate(track, Path(tmp) / "geometry.glb")
