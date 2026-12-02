"""Build the Sunport showroom, biome gates and four inter-biome viaducts.

Run with Blender 5.2: blender --background --python tools/mega_island/region_connectors.py
All construction and manifest coordinates are glTF metres (+Y up, -Z north).
"""
import json
import math
import sys
from functools import cache
from pathlib import Path

import bpy
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from build_mega_island import (
    MEGA_MODELS_DIR, build_flowing_freeway_and_river, count_scene_geometry, export_glb, get_mat,
)
from mega_field import BIOME_CENTERS, lerp, smoothstep, terrain_height
from region_meadows import MeshBuilder


def palette():
    surfaces = {
        "marble": ((0.99, 0.95, 0.86), 0.37, 0.12),
        "gold": ((0.99, 0.72, 0.24), 0.29, 0.64),
        "jade": ((0.13, 0.55, 0.39), 0.50, 0.16),
        "wood": ((0.48, 0.27, 0.17), 0.72, 0.0),
        "sandstone": ((0.91, 0.60, 0.36), 0.78, 0.0),
        "basalt": ((0.20, 0.18, 0.27), 0.58, 0.16),
        "cobalt": ((0.14, 0.32, 0.64), 0.42, 0.29),
        "ice": ((0.56, 0.83, 0.99), 0.23, 0.25),
        "amethyst": ((0.49, 0.22, 0.69), 0.29, 0.33),
        "slate": ((0.39, 0.45, 0.51), 0.71, 0.06),
    }
    mats = {key: get_mat("Tour_" + key, color, roughness=r, metallic=m)
            for key, (color, r, m) in surfaces.items()}
    for key, color in {
        "emerald": (0.34, 1.0, 0.54), "ember": (1.0, 0.34, 0.09),
        "sunset": (1.0, 0.66, 0.20), "aqua": (0.20, 0.98, 1.0),
        "polar": (0.63, 0.85, 1.0), "lemon": (1.0, 0.90, 0.31),
        "orchid": (0.98, 0.32, 0.96),
    }.items():
        mats[key] = get_mat("Tour_" + key, color, roughness=0.30, metallic=0.15,
                            emissive=color, emit_strength=1.55)
    return mats


def xyz(point):
    return [round(v, 4) for v in point]


def beam(mesh, a, b, radius, material, end_radius=None, sides=5):
    mesh.add_oriented_cylinder(a, b, radius, radius if end_radius is None else end_radius,
                               sides, material, cap_start=False, cap_end=end_radius is not None, smooth=sides > 4)


def footing(mesh, x, z, radius, top, material, sides=6):
    """Contour the lower perimeter to the field, with a buried skirt for grid interpolation."""
    rim = [(x + radius * math.cos(i * math.tau / sides),
            z + radius * math.sin(i * math.tau / sides)) for i in range(sides)]
    for (ax, az), (bx, bz) in zip(rim, rim[1:] + rim[:1]):
        a, b = (ax, top, az), (bx, top, bz)
        mesh.add_quad(a, b, (bx, terrain_height(bx, bz) - 0.8, bz),
                      (ax, terrain_height(ax, az) - 0.8, az), material, smooth=sides > 6)
        mesh.add_tri((x, top, z), b, a, material)


def gem(mesh, pos, radius, height, material):
    x, y, z = pos
    mesh.add_frustum(pos, radius * 0.42, radius, height * 0.24, 5, material, cap_bottom=False, cap_top=False, smooth=False)
    mesh.add_frustum((x, y + height * 0.24, z), radius, 0, height * 0.76, 5,
                     material, cap_bottom=False, smooth=False)


def collar(mesh, center, outer, inner, thickness, sides, material):
    """Horizontal annulus with upper and lower faces visible along the cannon flight path."""
    x, y, z = center
    def corner(i, r, h):
        a = math.tau * i / sides
        return x + r * math.cos(a), y + h, z + r * math.sin(a)
    for i in range(sides):
        j = (i + 1) % sides
        a, b = corner(i, outer, 0), corner(j, outer, 0)
        c, d = corner(i, inner, 0), corner(j, inner, 0)
        mesh.add_quad(c, d, b, a, material)
        if thickness:
            e, f = corner(i, outer, -thickness), corner(j, outer, -thickness)
            g, h = corner(i, inner, -thickness), corner(j, inner, -thickness)
            mesh.add_quad(a, b, f, e, material)
            mesh.add_quad(d, c, g, h, material)
            mesh.add_quad(e, f, h, g, material)


def showroom(mesh):
    x, z = 0.0, 102.0
    base = terrain_height(x, z)
    deck = base + 1.45
    footing(mesh, x, z, 21.0, deck - 0.36, "gold", 40)
    mesh.add_frustum((x, deck - 0.36, z), 21.0, 20.85, 0.36, 40, "marble", cap_bottom=False)
    # Two shallow bevels and a broad sloped section lead up from each compass point.
    for i in range(4):
        theta = i * math.pi / 2
        def apron(distance, side, blend):
            px = x + distance * math.cos(theta) - side * math.sin(theta)
            pz = z + distance * math.sin(theta) + side * math.cos(theta)
            return px, lerp(terrain_height(px, pz) + 0.04, deck + 0.018, blend), pz
        rows = [(28, 4.0, 0), (26.8, 4.1, 0.12), (22.2, 4.7, 0.87), (20.1, 4.8, 1)]
        for (d, w, h), (e, v, k) in zip(rows, rows[1:]):
            a, b, c, f = apron(d, -w, h), apron(d, w, h), apron(e, v, k), apron(e, -v, k)
            mesh.add_quad(f, c, b, a, "marble")
            for p, q in ((f, a), (b, c)):
                mesh.add_quad(p, q, (q[0], terrain_height(q[0], q[2]) - 0.3, q[2]),
                              (p[0], terrain_height(p[0], p[2]) - 0.3, p[2]), "gold")
    collar(mesh, (x, deck + 0.018, z), 18.7, 18.40, 0, 40, "gold")
    mesh.add_star((x, deck + 0.045, z), 5.0, 2.45, 0.07, "gold", pitch_rad=math.pi/2)
    pads = []
    for i in range(8):
        angle = i * math.pi / 4
        px, pz = x + 15 * math.cos(angle), z + 15 * math.sin(angle)
        for dy, rb, rt, h, mat in [(0, 2.4, 2.4, 0.11, "gold"), (0.11, 2.4, 2.4, 0.07, "aqua"),
                                    (0.18, 2.4, 2.30, 0.10, "sunset")]:
            mesh.add_frustum((px, deck + dy, pz), rb, rt, h, 14, mat, cap_bottom=False,
                             cap_top=dy == 0.18)
        pads.append({"id": f"showroom_pad_{i + 1}", "biome": "city",
                     "position": xyz((px, deck + 0.28, pz)), "radius": 2.4, "height": 0.28})
    az = z - 19
    for side in (-1, 1):
        px = side * 8.5
        footing(mesh, px, az, 1.5, deck + 0.5, "marble")
        mesh.add_tube_polyline([(px, deck + 0.4, az), (px, deck + 9, az),
                                (side * 6.4, deck + 12.5, az), (0, deck + 15.1, az)],
                               0.63, 8, "gold")
    mesh.add_star((0, deck + 15.3, az), 2.4, 1.15, 0.95, "lemon")
    return {"id": "grand_machine_showroom", "name": "Sunport Grand Machine Showroom Plaza",
            "biome": "city", "position": xyz((x, base, z)), "deck_y": deck,
            "radius": 21.0}, pads


# Coordinates and outward tangents follow the base scene's sampled valley road centerlines.
GATES = [
    ("forest", "Whisperwood Root Lantern", -260.19, -208.18, -0.995, -0.103, "wood", "jade", "emerald"),
    ("volcano", "Magma Caldera Gate", 241.56, -229.47, 0.726, -0.688, "basalt", "basalt", "ember"),
    ("western", "Redrock Sunset Trestle", -257.7, 201.1, -0.4666, 0.8845, "sandstone", "wood", "sunset"),
    ("glacier", "Frostpeak Prism Gate", 22.88, -362.82, 0.049, -0.999, "ice", "marble", "polar"),
    ("meadows", "Windmill Meadows Sail Gate", 30.41, 345.42, 0.432, 0.902, "marble", "gold", "lemon"),
    ("cavern", "Crystal Cavern Tunnel Mouth", 0, -199, 0, -1, "amethyst", "basalt", "orchid"),
]


def road_mesh():
    """Use the base builder's actual banked, triangulated pavement to fit the road junctions."""
    build_flowing_freeway_and_river(None)
    mesh = bpy.data.objects["Collider_Track_MegaFreeway"].data
    pavement = BVHTree.FromPolygons([v.co for v in mesh.vertices],
                                    [list(face.vertices) for face in mesh.polygons])
    # The freshly reset scene only contains the temporary base-builder meshes.
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    return pavement


def pavement_height(pavement, x, z):
    point = pavement.ray_cast((x, -z, 300), (0, 0, -1), 400)[0]
    return point.z if point is not None else None


def gateway(mesh, pavement, spec, road_y=0):
    biome, name, x, z, dx, dz, stone, trim, glow = spec
    norm = math.hypot(dx, dz)
    dx, dz = dx / norm, dz / norm
    def point(side, y, forward=0):
        return x - dz * side + dx * forward, y, z + dx * side + dz * forward
    approach_y = max(road_y, *(max(terrain_height(px, pz) + 0.5, pavement_height(pavement, px, pz) or 0)
                               for u in range(-14, 15, 2)
                               for px, _, pz in [point(u, 0)]))
    # Even the inner shoulders clear a 16 m wide x 14 m high drive-through envelope.
    shoulder = approach_y + 16.8
    roof = shoulder + (11 if biome in ("volcano", "cavern", "glacier") else 6)
    for s in (-1, 1):
        px, _, pz = point(14.5 * s, 0)
        foot = max(terrain_height(px + ox, pz + oz) for ox in (-3, 0, 3)
                   for oz in (-3, 0, 3)) + 1.0
        footing(mesh, px, pz, 3.8, foot, stone)
        shaft = point(14.5 * s, shoulder)
        beam(mesh, (px, foot, pz), shaft, 2.6, stone, 1.95, 8)
        outline = [shaft, point(s * 10, shoulder + 2.5), point(s * 5, roof - 1.6), point(0, roof)]
        mesh.add_tube_polyline(outline, 1.7, 8, trim)
        mesh.add_tube_polyline([point(s * 14.5, foot + 0.2, -2.15),
                                point(s * 14.5, shoulder, -1.65),
                                point(s * 10, shoulder + 2.5, -1.65),
                                point(0, roof, -1.65)], 0.38, 5, glow)
        if biome == "forest":
            # Splayed buttress roots and a pendant lantern under each bough.
            for fwd in (-4, 4):
                rx, _, rz = point(s * 19, 0, fwd)
                ry = terrain_height(rx, rz)
                footing(mesh, rx, rz, 1.6, ry + 1, "wood")
                beam(mesh, (rx, ry + 0.9, rz), point(s * 14.5, shoulder - 4), 1.45, "wood", 0.8)
            beam(mesh, point(s * 10.8, shoulder + 2), point(s * 10.8, shoulder - 1), 0.24, "gold")
            gem(mesh, point(s * 10.8, shoulder - 3.6), 1.2, 2.7, glow)
        elif biome in ("volcano", "glacier", "cavern"):
            for offset, height in ((0, 11), (2.3, 6)):
                gem(mesh, point(s * (14.5 + offset), shoulder - offset * 2),
                    2.15, height, glow if offset == 0 else stone)
            if biome == "cavern":
                # A second rib behind the first reads as a tunnel from the downhill approach.
                bx, _, bz = point(s * 14.5, 0, 7)
                by = terrain_height(bx, bz) + 1.0
                footing(mesh, bx, bz, 2.4, by, stone)
                mesh.add_tube_polyline([(bx, by, bz), point(s * 14, shoulder, 7),
                                        point(0, roof - 2, 7)], 1.25, 6, stone)
                beam(mesh, shaft, point(s * 14, shoulder, 7), 0.9, trim)
        elif biome == "western":
            for a, b in [((14.5, shoulder), (6, roof + 2)), ((14.5, roof + 2), (6, roof - 2))]:
                beam(mesh, point(s * a[0], a[1]), point(s * b[0], b[1]), 0.8, trim, sides=4)
            beam(mesh, shaft, point(s * 14.5, roof + 2), 1.05, trim, sides=4)
            beam(mesh, point(0, roof + 2), point(s * 16, roof + 2), 1.05, trim, sides=4)
        elif biome == "harbor":
            for t in (0.32, 0.62, 0.90):
                mesh.add_frustum(point(s * 14.5, lerp(foot, shoulder, t)), 2.7, 2.6, 1.15, 8, "cobalt")
            mesh.add_frustum(shaft, 3.0, 2.6, 0.8, 8, "gold")
            mesh.add_frustum(point(s * 14.5, shoulder + 0.8), 1.85, 1.85, 3.0, 8, glow)
            mesh.add_frustum(point(s * 14.5, shoulder + 3.8), 2.8, 0, 2.6, 8, "cobalt")
    if biome == "meadows":
        hub = roof + 1.2
        for i in range(4):
            angle = i * math.pi / 2 + 0.45
            c, h = math.cos(angle), math.sin(angle)
            def vane(r, w):
                return point(c*r - h*w, hub + h*r + c*w, -2.35)
            beam(mesh, vane(0, 0), vane(6.8, 0), 0.38, "gold")
            mesh.add_quad(vane(2, 0), vane(7, 0), vane(7, 1.8), vane(3.4, 1.0), "marble")
        beam(mesh, point(0, hub), point(0, hub, -2.65), 1.15, "gold")
    # A socket, forked finial and large diamond keep the distant silhouette readable.
    mesh.add_frustum(point(0, roof - 0.9), 3.4, 2.1, 5.2, 8, trim, smooth=False)
    for s in (-1, 1):
        beam(mesh, point(s * 1.2, roof + 2), point(s * 3.4, roof + 11), 0.95, trim, 0.28)
    height = 29 if biome in ("forest", "volcano", "glacier") else 24
    gem(mesh, point(0, roof + 4.2), 3.8, height, glow)
    return {"id": biome + "_tour_gate", "name": name, "biome": biome,
            "position": xyz((x, terrain_height(x, z), z)), "direction_xz": [dx, dz],
            "clear_width": 16, "clear_height": 14, "beacon_tip": xyz(point(0, roof + 4.2 + height))}


def sky_pylon(mesh):
    x, z = 0, -108
    ground = terrain_height(x, z)
    tx, tz, _ = BIOME_CENTERS["sky_citadel"]
    def ring_z(y):
        return lerp(z, tz, (y - ground) / (165 - ground))
    levels = [(ground + 22, 20.5), (ground + 38, 17.0), (ground + 57, 13.5)]
    for i, (y, r) in enumerate(levels):
        collar(mesh, (x, y, ring_z(y)), r + 0.7, r - 0.7, 0.85, 24,
                      "gold" if i == 0 else "aqua")
    for s in (-1, 1):
        px = 22.5 * s
        py = terrain_height(px, z) + 1.6
        footing(mesh, px, z, 3.6, py, "marble")
        path = [(px, py, z)] + [(s * r, y, ring_z(y)) for y, r in levels]
        mesh.add_tube_polyline(path, 1.05, 8, "gold")
        bx, by, bz = path[-1]
        gem(mesh, (bx, by - 0.2, bz), 2.0, 8, "aqua")
    return {"id": "sky_citadel_launch_pylon", "name": "Floating Sky Citadel Launch Pylon",
            "biome": "sky_citadel", "position": xyz((x, ground, z)), "clear_width": 32,
            "clear_height": 16, "target": [tx, 165, tz], "beacon_tip": xyz((bx, by + 7.8, bz))}


# Each pair of approach points lies on an existing road. They extend the four
# fixed bridge spans into the local road network, even where it bends away.
BRIDGES = [
    ("canopy", "Canopy Timber-Stone Bridge", ("forest", "glacier"),
     (-320, -390), (-130, -480), (-337, -338), (-80, -455), 14, 10),
    ("coastal", "Basalt Coastal Viaduct", ("volcano", "harbor"),
     (430, -140), (430, 150), (455, -220), (388, 184), -18, 14),
    ("trestle", "Redrock Canyon Trestle", ("western", "meadows"),
     (-300, 390), (-125, 470), (-320.76, 281.33), (-67, 440), 0, 12),
    ("promenade", "Sunport Harbor Promenade Overpass", ("city", "harbor"),
     (185, 165), (310, 275), (166, 144), (329, 306), -9, 12),
]


def bridge(mesh, pavement, spec):
    key, name, biomes, start, end, feeder_a, feeder_b, bend, lift = spec
    length = math.dist(start, end)
    dx, dz = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    half = 8.8 if key == "promenade" else 7.2
    steps = 18 if key == "coastal" else 16
    # The deck has one continuous longitudinal profile and blends the terrain
    # crossfall back in at both abutments. All rails and supports reuse its edges.
    def section(t):
        shift = bend * math.sin(math.pi * t)
        cx = lerp(start[0], end[0], t) - dz * shift
        cz = lerp(start[1], end[1], t) + dx * shift
        k = bend * math.pi * math.cos(math.pi * t) / length
        tx, tz = (dx - dz*k) / math.hypot(1, k), (dz + dx*k) / math.hypot(1, k)
        return cx, cz, tx, tz

    baseline = terrain_height(*start), terrain_height(*end)

    @cache
    def surface(t, side, dy=0):
        cx, cz, tx, tz = section(t)
        x, z = cx - tz * side, cz + tx * side
        rise = math.sin(math.pi * t)
        datum = lerp(*baseline, t)
        y = lerp(terrain_height(x, z), datum, rise) + lift * rise
        return x, y + dy, z

    if key == "canopy":
        wall, paving, light = "wood", "sandstone", "emerald"
    elif key == "coastal":
        wall, paving, light = "basalt", "slate", "ember"
    elif key == "trestle":
        wall, paving, light = "wood", "sandstone", "sunset"
    else:
        wall, paving, light = "marble", "slate", "lemon"

    # Flush adjoining profiles with an underside, exposed fascias, and tapered entry curbs.
    for i in range(steps):
        a, b = i / steps, (i + 1) / steps
        for u, v in [(-half, 0), (0, half)]:
            mesh.add_quad(surface(a, u), surface(a, v), surface(b, v), surface(b, u), paving)
        mesh.add_quad(surface(b, -half, -0.65), surface(b, half, -0.65),
                      surface(a, half, -0.65), surface(a, -half, -0.65), wall)
        for s in (-1, 1):
            side = s * half
            def curb(t):
                return min(t * steps, (1-t)*steps, 1) * (1 if key == "promenade" else 0.50)
            inside = side - s * 0.48
            rail = ("aqua" if b > 0.5 else "ember") if key == "coastal" else light
            faces = [
                ((surface(a, side, -0.65), surface(b, side, -0.65),
                  surface(b, side, curb(b)), surface(a, side, curb(a))), wall),
                ((surface(a, inside), surface(a, inside, curb(a)),
                  surface(b, inside, curb(b)), surface(b, inside)), wall),
                ((surface(a, side, curb(a)), surface(b, side, curb(b)),
                  surface(b, inside, curb(b)), surface(a, inside, curb(a))),
                 "gold" if key == "promenade" else rail),
            ]
            for face, material in faces:
                mesh.add_quad(*(face if s > 0 else reversed(face)), material)
        if i % 2 == 0:
            t0, t1 = (i + 0.25)/steps, (i + 0.9)/steps
            mesh.add_quad(surface(t0, -0.13, 0.05), surface(t0, 0.13, 0.05),
                          surface(t1, 0.13, 0.05), surface(t1, -0.13, 0.05), "marble")

    for t, feeder, sign in [(0, feeder_a, -1), (1, feeder_b, 1)]:
        cx, cz, tx, tz = section(t)
        reach = math.dist((cx, cz), feeder) * 0.42
        control = cx + tx * sign * reach, cz + tz * sign * reach
        prev = [surface(t, side) for side in (-half, 0, half)]
        # Some receiving roads rise several metres above the field on causeways.
        # Carry that lift down the approach and match the mesh at its banked edges.
        end_lift = pavement_height(pavement, *feeder) - terrain_height(*feeder)
        for i in range(1, 7):
            f = i / 6
            ax, az = lerp(cx, control[0], f), lerp(cz, control[1], f)
            bx, bz = lerp(control[0], feeder[0], f), lerp(control[1], feeder[1], f)
            mx, mz = lerp(ax, bx, f), lerp(az, bz, f)
            dist = math.hypot(bx-ax, bz-az)
            ux, uz = -(bz-az)*sign/dist, (bx-ax)*sign/dist
            cur = []
            for w in (-half, 0, half):
                x, z = mx + ux*w, mz + uz*w
                ground = terrain_height(x, z)
                y = ground + lerp(0.32, end_lift, f) * smoothstep(0, 0.45, f)
                road = pavement_height(pavement, x, z)
                if road is not None:
                    y = lerp(y, road - 0.035, smoothstep(0.55, 1, f))
                cur.append((x, y, z))
            for col in (0, 1):
                face = (prev[col], prev[col+1], cur[col+1], cur[col])
                mesh.add_quad(*(face if sign == 1 else reversed(face)), paving)
            for col in (0, 2):
                a, b = prev[col], cur[col]
                face = (a, b, (b[0], terrain_height(b[0], b[2]) - 0.3, b[2]),
                        (a[0], terrain_height(a[0], a[2]) - 0.3, a[2]))
                mesh.add_quad(*(face if (col == 0) == (sign == 1) else reversed(face)), wall)
            prev = cur

    spans = 6 if key == "coastal" else 4
    for i in range(1, spans):
        t = i / spans
        for s in (-1, 1):
            x, ceiling, z = surface(t, s * (half - 1), -0.52)
            ground = terrain_height(x, z)
            plinth = min(ground + 1.55, ceiling - 0.15)
            footing(mesh, x, z, 2.0, plinth, "basalt" if key == "coastal" else "sandstone", sides=4)
            beam(mesh, (x, plinth, z), (x, ceiling, z), 1.3, wall, 1.05, sides=6)
            if key == "trestle":
                beam(mesh, (x, plinth, z), surface(t, -s*(half-1), -0.52), 0.52, "wood", sides=4)
            if i % 2 == 1 or key == "coastal":
                post = surface(t, s * (half-0.3), 0.94 if key == "promenade" else 0.45)
                px, py, pz = post
                beam(mesh, post, (px, py+2, pz), 0.40, wall)
                tint = ("ember", "sunset", "polar", "aqua")[round((i-1)*3/(spans-2))] if key == "coastal" else light
                gem(mesh, (px, py+2, pz), 0.72, 1.6, tint)
        if key == "coastal" and i < spans - 1:
            # Basalt arch ribs spring from adjacent piers to the underside of the deck.
            for s in (-1, 1):
                knots = []
                for j in range(5):
                    f = j / 4
                    x, y, z = surface((i + f)/spans, s*(half-1.0), -0.55)
                    depth = min(9, y-terrain_height(x, z)-0.45)
                    knots.append((x, y - depth * (1-math.sin(math.pi*f)), z))
                mesh.add_tube_polyline(knots, 0.95, 5, "basalt")
        if key in ("trestle", "canopy") and i < spans - 1:
            for s in (-1, 1):
                low = surface(t, s*(half-1))
                beam(mesh, (low[0], terrain_height(low[0], low[2]) + 1.1, low[2]),
                     surface((i+1)/spans, s*(half-1), -0.5), 0.48, "wood", sides=4)

    sections = [{"left": xyz(surface(i/steps, -half)), "center": xyz(surface(i/steps, 0)),
                 "right": xyz(surface(i/steps, half))} for i in range(steps+1)]
    record = {"id": key + "_bridge", "name": name, "biomes": biomes, "width": 2*half,
              "start": sections[0]["center"], "end": sections[-1]["center"],
              "deck_sections": sections}
    return record, section, surface


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    pavement = road_mesh()
    # A single mesh keeps the assembler from welding and smoothing away the faceted stonework.
    mesh = MeshBuilder("Region_connectors", palette(), None)
    plaza, pads = showroom(mesh)
    gates = [gateway(mesh, pavement, spec) for spec in GATES]
    gates.append(sky_pylon(mesh))
    bridges = []
    for spec in BRIDGES:
        record, section, surface = bridge(mesh, pavement, spec)
        bridges.append(record)
        if spec[0] == "promenade":
            t = 9/16
            x, z, dx, dz = section(t)
            gates.append(gateway(mesh, pavement, ("harbor", "Grand Harbor Lighthouse Portal", x, z, dx, dz,
                                        "marble", "cobalt", "aqua"), surface(t, 0)[1]))
    geometry = mesh.finish().data
    # Share normals across shallow changes in road grade and round metalwork.
    # Hard silhouettes and square architectural edges keep their face normals.
    geometry.polygons.foreach_set("use_smooth", [True] * len(geometry.polygons))
    geometry.set_sharp_from_angle(angle=math.radians(58))
    output = MEGA_MODELS_DIR / "connectors.glb"
    export_glb(output)
    meshes, triangles = count_scene_geometry()
    size = output.stat().st_size
    if triangles >= 12_000 or size >= 350_000:
        raise ValueError(f"Connector budget exceeded: {triangles:,} triangles, {size:,} bytes")
    data = {"region": "connectors", "name": "Sunport Grand Island Tour",
            "model": "models/mega/connectors.glb", "showroom": plaza,
            "display_pedestals": pads, "biome_gateways": gates, "connector_bridges": bridges,
            "mesh_stats": {"triangles": triangles, "file_bytes": size, "meshes": meshes}}
    (HERE / "connectors.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Grand Island Tour: {triangles:,} triangles, {size:,} bytes")


if __name__ == "__main__":
    build()
