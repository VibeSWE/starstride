#!/usr/bin/env python3
"""Generate stylized low-poly .glb models for every Starstride machine and rider.

Pure standard library (struct, json, math, pathlib). Reads

    assets/data/machines.json
    assets/data/characters.json

and writes one glTF 2.0 binary per entry to the path in its "model" field
(relative to assets/). Every file is then re-read and validated.

Riders listed in BLENDER_AUTHORED_CHARACTERS are modelled by hand (each has its
own tools/generate_<id>.py Blender script). Their .glb is never overwritten
here: when the file exists it is only validated, and when it is missing a
procedural stand-in is written so the game still boots.

Conventions: right-handed, +Y up, -Z forward, meters.
  * Machines   ~2 m long, origin at the centre of the underside.
  * Characters ~0.9 m tall, origin between the feet.

Usage:  python3 tools/generate_characters_and_machines.py
"""

import json
import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
GENERATOR = "Starstride generate_characters_and_machines.py"

# --------------------------------------------------------------------------
# Vector helpers. A mesh is a plain list of triangles: [(p0, p1, p2), ...]
# with counter-clockwise winding seen from outside.
# --------------------------------------------------------------------------


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def norm(a):
    length = math.sqrt(dot(a, a))
    return (a[0] / length, a[1] / length, a[2] / length) if length > 1e-12 else (0.0, 1.0, 0.0)


def signed_volume(tris):
    return sum(dot(a, cross(b, c)) for a, b, c in tris) / 6.0


def orient(tris):
    """Flip a closed, consistently wound mesh so its normals point outward."""
    return [(a, c, b) for a, b, c in tris] if signed_volume(tris) < 0 else tris


def tf(tris, pos=(0, 0, 0), rot=(0, 0, 0), scale=(1, 1, 1)):
    """Scale, then rotate about X, Y, Z (degrees), then translate."""
    rx, ry, rz = (math.radians(r) for r in rot)
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)

    def point(p):
        x, y, z = p[0] * scale[0], p[1] * scale[1], p[2] * scale[2]
        y, z = y * cx - z * sx, y * sx + z * cx
        x, z = x * cy + z * sy, -x * sy + z * cy
        x, y = x * cz - y * sz, x * sz + y * cz
        return (x + pos[0], y + pos[1], z + pos[2])

    out = [(point(a), point(b), point(c)) for a, b, c in tris]
    if scale[0] * scale[1] * scale[2] < 0:
        out = [(a, c, b) for a, b, c in out]
    return out


def mirror(tris):
    """Mirror across the YZ plane (left/right)."""
    return tf(tris, scale=(-1, 1, 1))


def both(tris):
    return tris + mirror(tris)


# --------------------------------------------------------------------------
# Primitives (all closed solids).
# --------------------------------------------------------------------------


def revolve(profile, seg=12):
    """Lathe (radius, y) profile points, listed bottom to top, around +Y."""
    tris = []
    ring = lambda r, y, j: (r * math.cos(2 * math.pi * j / seg), y, r * math.sin(2 * math.pi * j / seg))
    for (r0, y0), (r1, y1) in zip(profile, profile[1:]):
        for j in range(seg):
            a, b, c, d = ring(r0, y0, j), ring(r1, y1, j), ring(r1, y1, j + 1), ring(r0, y0, j + 1)
            tris += [(a, b, c), (a, c, d)]
    (r0, y0), (r1, y1) = profile[0], profile[-1]
    for j in range(seg):
        if r0 > 0:
            tris.append(((0, y0, 0), ring(r0, y0, j), ring(r0, y0, j + 1)))
        if r1 > 0:
            tris.append(((0, y1, 0), ring(r1, y1, j + 1), ring(r1, y1, j)))
    return tris


def zrev(profile, seg=12):
    """Lathe a (radius, z) profile, listed front to back, around the Z axis."""
    return tf(revolve(profile, seg), rot=(90, 0, 0))


def ellipsoid(rx, ry, rz, seg=14, rings=8):
    profile = [(0.0, -1.0)]
    profile += [(math.sin(math.pi * i / rings), -math.cos(math.pi * i / rings)) for i in range(1, rings)]
    profile += [(0.0, 1.0)]
    return tf(revolve(profile, seg), scale=(rx, ry, rz))


def torus(big_r, small_r, seg=18, tube_seg=8):
    """Ring lying in the XZ plane (axis +Y)."""

    def point(i, j):
        theta, phi = 2 * math.pi * i / seg, 2 * math.pi * j / tube_seg
        r = big_r + small_r * math.cos(phi)
        return (r * math.cos(theta), small_r * math.sin(phi), r * math.sin(theta))

    tris = []
    for i in range(seg):
        for j in range(tube_seg):
            a, b, c, d = point(i, j), point(i + 1, j), point(i + 1, j + 1), point(i, j + 1)
            tris += [(a, b, c), (a, c, d)]
    return orient(tris)


def triangulate(poly):
    """Ear-clip a simple (possibly concave) counter-clockwise 2D polygon."""
    idx = list(range(len(poly)))
    out = []

    def area2(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    while len(idx) > 3:
        clipped = False
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if area2(a, b, c) <= 1e-12:
                continue
            inside = False
            for m in idx:
                if m in (i0, i1, i2):
                    continue
                p = poly[m]
                if area2(a, b, p) >= 0 and area2(b, c, p) >= 0 and area2(c, a, p) >= 0:
                    inside = True
                    break
            if not inside:
                out.append((i0, i1, i2))
                idx.pop(k)
                clipped = True
                break
        if not clipped:  # numerically degenerate leftovers
            out.append((idx[-1], idx[0], idx[1]))
            idx.pop(0)
    out.append(tuple(idx))
    return out


def extrude(poly, y0, y1, s0=1.0, s1=1.0, center=(0.0, 0.0)):
    """Extrude an (x, z) outline from y0 to y1, scaling each end about center."""
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1]))
    if area < 0:
        poly = poly[::-1]
    place = lambda p, s, y: (center[0] + (p[0] - center[0]) * s, y, center[1] + (p[1] - center[1]) * s)
    bottom = [place(p, s0, y0) for p in poly]
    top = [place(p, s1, y1) for p in poly]
    tris = []
    n = len(poly)
    for i in range(n):
        k = (i + 1) % n
        tris += [(bottom[i], top[i], top[k]), (bottom[i], top[k], bottom[k])]
    for i, j, k in triangulate(poly):
        tris.append((bottom[i], bottom[j], bottom[k]))
        tris.append((top[k], top[j], top[i]))
    return orient(tris)


def box(sx, sy, sz):
    hx, hz = sx / 2, sz / 2
    return extrude([(-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)], -sy / 2, sy / 2)


def loft(sections):
    """Skin a list of equally sized convex 3D point loops and cap both ends."""
    tris = []
    n = len(sections[0])
    for sa, sb in zip(sections, sections[1:]):
        for j in range(n):
            k = (j + 1) % n
            tris += [(sa[j], sb[j], sb[k]), (sa[j], sb[k], sa[k])]
    centroid = lambda s: tuple(sum(p[i] for p in s) / n for i in range(3))
    first, last = sections[0], sections[-1]
    c0, c1 = centroid(first), centroid(last)
    for j in range(n):
        k = (j + 1) % n
        tris.append((c0, first[j], first[k]))
        tris.append((c1, last[k], last[j]))
    return orient(tris)


def wing(stations):
    """Loft diamond aerofoils. Station = (x, y, z_leading, z_trailing, thickness)."""
    sections = []
    for x, y, zl, zt, t in stations:
        zm = zl * 0.6 + zt * 0.4
        sections.append([(x, y, zl), (x, y + t / 2, zm), (x, y, zt), (x, y - t / 2, zm)])
    return loft(sections)


def fin(x, y, zl, zt, height, sweep=0.2, cant=0.0, thick=0.05, taper=0.4):
    """Vertical tail fin rising from (x, y), swept back and canted sideways."""
    zm = (zl + zt) / 2
    tl = zl + sweep
    tt = tl + (zt - zl) * taper
    tm = (tl + tt) / 2
    xt, yt, th = x + cant, y + height, thick * 0.3
    return loft(
        [
            [(x, y, zl), (x + thick / 2, y, zm), (x, y, zt), (x - thick / 2, y, zm)],
            [(xt, yt, tl), (xt + th / 2, yt, tm), (xt, yt, tt), (xt - th / 2, yt, tm)],
        ]
    )


def strip(points, w0, w1, thick):
    """Flat ribbon following 3D points, width tapering from w0 to w1."""
    sections = []
    for i, (x, y, z) in enumerate(points):
        w = (w0 + (w1 - w0) * i / (len(points) - 1)) / 2
        t = thick / 2
        sections.append([(x - w, y + t, z), (x + w, y + t, z), (x + w, y - t, z), (x - w, y - t, z)])
    return loft(sections)


def star_outline(outer, inner, points=5):
    """Star in the XZ plane with one point facing forward (-Z)."""
    out = []
    for i in range(points * 2):
        angle = -math.pi / 2 + math.pi * i / points
        r = outer if i % 2 == 0 else inner
        out.append((r * math.cos(angle), r * math.sin(angle)))
    return out


def band_outline(a0, a1, outer, inner, steps=20):
    """Arc-shaped outline between outer(u) and inner(u) radii, u in 0..1."""
    us = [i / steps for i in range(steps + 1)]
    angle = lambda u: math.radians(a0 + (a1 - a0) * u)
    pts = [(outer(u) * math.cos(angle(u)), outer(u) * math.sin(angle(u))) for u in us]
    pts += [(inner(u) * math.cos(angle(u)), inner(u) * math.sin(angle(u))) for u in reversed(us)]
    return pts


def octagon(wx, wz, c):
    return [(-wx + c, -wz), (wx - c, -wz), (wx, -wz + c), (wx, wz - c), (wx - c, wz), (-wx + c, wz), (-wx, wz - c), (-wx, -wz + c)]


# --------------------------------------------------------------------------
# Model container + shading + GLB writer.
# --------------------------------------------------------------------------


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def mat(color, metallic=0.0, roughness=0.6, emissive=None):
    return {"color": color, "metallic": metallic, "roughness": roughness, "emissive": emissive}


def shade(tris, crease_deg):
    """Return (positions, normals, indices) with normals smoothed across edges
    whose faces meet at less than crease_deg; sharper edges stay hard."""
    key = lambda p: (round(p[0], 5), round(p[1], 5), round(p[2], 5))
    faces = []
    at_vertex = {}
    for tri in tris:
        n = cross(sub(tri[1], tri[0]), sub(tri[2], tri[0]))
        if dot(n, n) < 1e-18:
            continue  # degenerate (e.g. pole triangles)
        face = (tri, norm(n), n)
        faces.append(face)
        for p in tri:
            at_vertex.setdefault(key(p), []).append(face)
    limit = math.cos(math.radians(crease_deg)) - 1e-6
    positions, normals, indices, lookup = [], [], [], {}
    for tri, unit, _ in faces:
        for p in tri:
            total = (0.0, 0.0, 0.0)
            for _, other_unit, other_weighted in at_vertex[key(p)]:
                if dot(unit, other_unit) >= limit:
                    total = (total[0] + other_weighted[0], total[1] + other_weighted[1], total[2] + other_weighted[2])
            n = norm(total)
            vkey = (key(p), round(n[0], 4), round(n[1], 4), round(n[2], 4))
            if vkey not in lookup:
                lookup[vkey] = len(positions)
                positions.append(p)
                normals.append(n)
            indices.append(lookup[vkey])
    return positions, normals, indices


def f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


class Model:
    def __init__(self, name, kind, materials):
        self.name = name
        self.kind = kind
        self.materials = materials
        self.parts = []  # [name, material, tris, crease]

    def add(self, name, material, tris, crease=40):
        if material not in self.materials:
            raise KeyError(f"{self.name}: unknown material {material!r}")
        for part in self.parts:
            if part[0] == name:
                part[2] += tris
                return
        self.parts.append([name, material, list(tris), crease])

    def to_glb(self):
        mat_names = [m for m in self.materials if any(p[1] == m for p in self.parts)]
        materials = []
        for m in mat_names:
            spec = self.materials[m]
            entry = {
                "name": m,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [round(srgb_to_linear(c), 5) for c in spec["color"]] + [1.0],
                    "metallicFactor": spec["metallic"],
                    "roughnessFactor": spec["roughness"],
                },
            }
            if spec["emissive"]:
                entry["emissiveFactor"] = [round(srgb_to_linear(c), 5) for c in spec["emissive"]]
            materials.append(entry)

        blob = bytearray()
        views, accessors, meshes = [], [], []
        nodes = [{"name": self.name, "children": [], "extras": {"kind": self.kind, "id": self.name}}]

        def add_view(data, target):
            while len(blob) % 4:
                blob.append(0)
            views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
            blob.extend(data)
            return len(views) - 1

        for name, material, tris, crease in self.parts:
            positions, normals, indices = shade(tris, crease)
            positions = [tuple(f32(c) for c in p) for p in positions]
            normals = [norm(tuple(f32(c) for c in n)) for n in normals]
            pos_view = add_view(b"".join(struct.pack("<3f", *p) for p in positions), 34962)
            accessors.append(
                {
                    "bufferView": pos_view,
                    "componentType": 5126,
                    "count": len(positions),
                    "type": "VEC3",
                    "min": [min(p[i] for p in positions) for i in range(3)],
                    "max": [max(p[i] for p in positions) for i in range(3)],
                }
            )
            nrm_view = add_view(b"".join(struct.pack("<3f", *n) for n in normals), 34962)
            accessors.append({"bufferView": nrm_view, "componentType": 5126, "count": len(normals), "type": "VEC3"})
            wide = len(positions) > 65535
            idx_view = add_view(struct.pack(f"<{len(indices)}{'I' if wide else 'H'}", *indices), 34963)
            accessors.append({"bufferView": idx_view, "componentType": 5125 if wide else 5123, "count": len(indices), "type": "SCALAR"})
            base = len(accessors) - 3
            meshes.append(
                {
                    "name": f"{self.name}_{name}",
                    "primitives": [
                        {
                            "attributes": {"POSITION": base, "NORMAL": base + 1},
                            "indices": base + 2,
                            "material": mat_names.index(material),
                            "mode": 4,
                        }
                    ],
                }
            )
            nodes[0]["children"].append(len(nodes))
            nodes.append({"name": name, "mesh": len(meshes) - 1})

        while len(blob) % 4:
            blob.append(0)
        gltf = {
            "asset": {"version": "2.0", "generator": GENERATOR},
            "scene": 0,
            "scenes": [{"name": self.name, "nodes": [0]}],
            "nodes": nodes,
            "meshes": meshes,
            "materials": materials,
            "accessors": accessors,
            "bufferViews": views,
            "buffers": [{"byteLength": len(blob)}],
        }
        text = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        text += b" " * (-len(text) % 4)
        total = 12 + 8 + len(text) + 8 + len(blob)
        return b"".join(
            [
                struct.pack("<4sII", b"glTF", 2, total),
                struct.pack("<I4s", len(text), b"JSON"),
                text,
                struct.pack("<I4s", len(blob), b"BIN\x00"),
                bytes(blob),
            ]
        )


# --------------------------------------------------------------------------
# Machines. Forward is -Z; origin at the centre of the underside.
# --------------------------------------------------------------------------

FLAT = 1  # crease angle for fully faceted parts


def machine_materials(spec, glow=None):
    primary, accent = spec["primary_color"], spec["accent_color"]
    glow = glow or accent
    return {
        "primary": mat(primary, 0.35, 0.4),
        "accent": mat(accent, 0.3, 0.45),
        "trim": mat([0.07, 0.08, 0.1], 0.8, 0.35),
        "glass": mat([0.1, 0.16, 0.26], 0.9, 0.1),
        "seat": mat([0.13, 0.13, 0.15], 0.0, 0.9),
        "glow": mat(glow, 0.0, 0.5, emissive=glow),
    }


def exhaust(m, x, y, z, r, length=0.18):
    """Rear-facing nozzle with a glowing core; returns nothing."""
    m.add("exhaust", "trim", tf(zrev([(r * 0.8, 0.0), (r, length)], 12), pos=(x, y, z)))
    m.add("exhaust_glow", "glow", tf(ellipsoid(r * 0.85, r * 0.85, 0.03, 12, 4), pos=(x, y, z + length)))


def build_comet_star(m, spec):
    outline = star_outline(1.0, 0.46)
    m.add("board", "primary", extrude(outline, 0.0, 0.10, 0.8, 1.0) + extrude(outline, 0.10, 0.24, 1.0, 0.86), 30)
    m.add("star_inlay", "accent", extrude(star_outline(0.62, 0.3), 0.24, 0.275, 1.0, 0.9), 30)
    m.add("seat", "seat", tf(ellipsoid(0.24, 0.1, 0.26), pos=(0, 0.275, 0.05)))
    for i in range(5):
        angle = -math.pi / 2 + 2 * math.pi * i / 5
        m.add("tip_lights", "glow", tf(ellipsoid(0.06, 0.05, 0.06, 8, 4), pos=(0.84 * math.cos(angle), 0.2, 0.84 * math.sin(angle))))
    exhaust(m, 0, 0.13, 0.42, 0.13, 0.24)
    m.add("hover_ring", "glow", tf(torus(0.38, 0.03, 20, 6), pos=(0, 0.03, 0)))


def build_zephyr_wing(m, spec):
    m.add("fuselage", "primary", tf(ellipsoid(0.2, 0.15, 0.95, 12, 10), pos=(0, 0.3, 0)))
    m.add("nose", "accent", tf(ellipsoid(0.1, 0.085, 0.28, 10, 6), pos=(0, 0.3, -0.8)))
    m.add("canopy", "glass", tf(ellipsoid(0.13, 0.1, 0.3, 10, 6), pos=(0, 0.41, -0.2)))
    m.add("wings", "primary", both(wing([(0.12, 0.32, -0.45, 0.15, 0.07), (0.5, 0.52, -0.28, 0.25, 0.05), (0.92, 0.4, 0.05, 0.42, 0.02)])), 25)
    m.add("wing_tips", "accent", both(wing([(0.92, 0.4, 0.05, 0.42, 0.024), (1.02, 0.5, 0.32, 0.56, 0.01)])), 25)
    m.add("tail", "accent", both(wing([(0.05, 0.33, 0.55, 0.9, 0.04), (0.36, 0.62, 0.82, 1.02, 0.012)])), 25)
    m.add("engine_glow", "glow", tf(ellipsoid(0.09, 0.08, 0.05, 10, 4), pos=(0, 0.3, 0.93)))


def build_turbo_wedge(m, spec):
    def section(z, w, h, y0):
        return [(-w, y0 + h * 0.25, z), (-w * 0.7, y0, z), (w * 0.7, y0, z), (w, y0 + h * 0.25, z), (w * 0.45, y0 + h, z), (-w * 0.45, y0 + h, z)]

    m.add("hull", "primary", loft([section(-1.05, 0.03, 0.04, 0.08), section(0.55, 0.8, 0.4, 0.0), section(0.95, 0.72, 0.34, 0.02)]), FLAT)
    m.add("canopy", "glass", tf(ellipsoid(0.2, 0.13, 0.4, 10, 6), pos=(0, 0.31, 0.05)))
    m.add("fins", "accent", fin(0.6, 0.28, 0.45, 0.95, 0.3, 0.25, 0.08) + mirror(fin(0.6, 0.28, 0.45, 0.95, 0.3, 0.25, 0.08)), FLAT)
    m.add("spoiler", "accent", tf(box(1.5, 0.04, 0.22), pos=(0, 0.59, 0.82)), FLAT)
    exhaust(m, 0.3, 0.19, 0.9, 0.15)
    exhaust(m, -0.3, 0.19, 0.9, 0.15)


def build_anvil_cruiser(m, spec):
    outline = octagon(0.9, 0.85, 0.28)
    hull = extrude(outline, 0.0, 0.14, 0.86, 1.0) + extrude(outline, 0.14, 0.4, 1.0, 1.0) + extrude(outline, 0.4, 0.52, 1.0, 0.82)
    m.add("hull", "primary", hull, FLAT)
    m.add("ram_plate", "accent", tf(box(1.4, 0.22, 0.14), pos=(0, 0.25, -0.9)), FLAT)
    m.add("armor_skirts", "accent", both(tf(box(0.14, 0.2, 1.1), pos=(0.95, 0.25, 0))), FLAT)
    m.add("horns", "accent", both(tf(zrev([(0.0, 0.0), (0.085, 0.3)], 8), pos=(0.56, 0.3, -1.2))), 30)
    m.add("cabin", "trim", extrude(octagon(0.42, 0.45, 0.14), 0.5, 0.72, 1.0, 0.75, center=(0, -0.05)), FLAT)
    m.add("visor", "glass", tf(box(0.56, 0.08, 0.06), pos=(0, 0.6, -0.47)), FLAT)
    exhaust(m, 0.42, 0.28, 0.8, 0.24, 0.22)
    exhaust(m, -0.42, 0.28, 0.8, 0.24, 0.22)


def build_shadow_dart(m, spec):
    def section(z, w, h, y):
        return [(0, y + h, z), (w, y, z), (0, y - h * 0.5, z), (-w, y, z)]

    m.add("fuselage", "primary", loft([section(-1.2, 0.01, 0.01, 0.12), section(-0.3, 0.2, 0.14, 0.16), section(0.5, 0.3, 0.18, 0.18), section(0.95, 0.18, 0.1, 0.18)]), FLAT)
    m.add("canopy", "glass", tf(ellipsoid(0.09, 0.07, 0.3, 8, 6), pos=(0, 0.28, -0.05)))
    m.add("wings", "primary", both(wing([(0.2, 0.18, 0.1, 0.85, 0.06), (0.78, 0.14, 0.78, 1.06, 0.015)])), FLAT)
    m.add("fins", "accent", both(fin(0.16, 0.26, 0.35, 0.95, 0.5, 0.4, 0.24)), FLAT)
    m.add("running_lights", "glow", both(tf(box(0.025, 0.025, 0.55), pos=(0.5, 0.165, 0.72), rot=(0, 44, 0))), FLAT)
    exhaust(m, 0, 0.19, 0.9, 0.11, 0.16)


def build_jet_skimmer(m, spec):
    cy = 0.38
    m.add("turbine", "primary", tf(zrev([(0.26, -0.9), (0.32, -0.75), (0.34, -0.2), (0.29, 0.5), (0.2, 0.95)], 16), pos=(0, cy, 0)), 35)
    m.add("intake_ring", "accent", tf(torus(0.27, 0.05, 18, 8), rot=(90, 0, 0), pos=(0, cy, -0.9)))
    m.add("intake", "trim", tf(ellipsoid(0.24, 0.24, 0.03, 16, 4), pos=(0, cy, -0.9)))
    m.add("spinner", "accent", tf(zrev([(0.0, -1.12), (0.1, -0.9)], 12), pos=(0, cy, 0)))
    m.add("exhaust", "trim", tf(zrev([(0.2, 0.95), (0.16, 1.1)], 16), pos=(0, cy, 0)))
    m.add("exhaust_glow", "glow", tf(ellipsoid(0.14, 0.14, 0.03, 12, 4), pos=(0, cy, 1.1)))
    m.add("saddle", "seat", tf(ellipsoid(0.16, 0.07, 0.3), pos=(0, cy + 0.33, 0.05)))
    m.add("handlebar", "trim", tf(box(0.5, 0.035, 0.035), pos=(0, cy + 0.44, -0.42)) + tf(box(0.04, 0.16, 0.04), pos=(0, cy + 0.37, -0.42)), FLAT)
    skid = tf(box(0.1, 0.04, 1.2), pos=(0.42, 0.02, 0.05)) + tf(box(0.1, 0.04, 0.26), pos=(0.42, 0.08, -0.66), rot=(25, 0, 0))
    m.add("skids", "accent", both(skid), FLAT)
    struts = tf(box(0.04, 0.2, 0.08), pos=(0.36, 0.15, -0.3), rot=(0, 0, -25)) + tf(box(0.04, 0.2, 0.08), pos=(0.36, 0.15, 0.4), rot=(0, 0, -25))
    m.add("struts", "trim", both(struts), FLAT)
    m.add("stub_wings", "accent", both(wing([(0.28, 0.4, -0.1, 0.4, 0.05), (0.72, 0.36, 0.2, 0.5, 0.015)])), FLAT)
    m.add("tail_fin", "primary", fin(0, cy + 0.26, 0.4, 0.92, 0.32, 0.25), FLAT)


def build_swerve_blade(m, spec):
    place = lambda pts: [(x, (z - 0.18) * 1.1) for x, z in pts]
    thickness = lambda u: 0.03 + 0.52 * math.sin(math.pi * u) ** 0.8
    blade = place(band_outline(-40, 220, lambda u: 1.0, lambda u: 1.0 - thickness(u), 28))
    m.add("blade", "primary", extrude(blade, 0.04, 0.2), 30)
    inlay = place(band_outline(-40 + 26, 220 - 26, lambda u: 0.93, lambda u: 1.07 - thickness(0.1 + 0.8 * u), 24))
    m.add("blade_inlay", "accent", extrude(inlay, 0.2, 0.225), 30)
    for side in (-1, 1):
        m.add("blade_tips", "glow", tf(ellipsoid(0.035, 0.04, 0.16, 8, 4), pos=(side * 0.78, 0.12, -0.84), rot=(0, side * 38, 0)))
    m.add("pod", "primary", tf(ellipsoid(0.25, 0.19, 0.42, 12, 8), pos=(0, 0.25, 0.6)))
    m.add("canopy", "glass", tf(ellipsoid(0.15, 0.11, 0.22, 10, 6), pos=(0, 0.37, 0.48)))
    m.add("tail_fin", "accent", fin(0, 0.38, 0.6, 0.98, 0.26, 0.2), FLAT)
    exhaust(m, 0, 0.24, 0.92, 0.12, 0.14)


def build_sky_chariot(m, spec):
    m.add("keel", "accent", tf(ellipsoid(0.36, 0.1, 0.75, 12, 6), pos=(0, 0.1, 0.02)))
    m.add("floor", "primary", extrude(octagon(0.5, 0.62, 0.15), 0.1, 0.19), FLAT)
    squash = lambda pts: [(x * 0.85, z) for x, z in pts]
    shield = squash(band_outline(155, 385, lambda u: 0.6, lambda u: 0.53, 22))
    m.add("shield", "primary", extrude(shield, 0.19, 0.72, 1.0, 1.1), 35)
    rim = squash(band_outline(155, 385, lambda u: 0.675, lambda u: 0.57, 22))
    m.add("shield_rim", "accent", extrude(rim, 0.72, 0.77), 35)
    m.add("prow_star", "glow", tf(extrude(star_outline(0.13, 0.06), -0.025, 0.025), rot=(90, 0, 0), pos=(0, 0.5, -0.66)), FLAT)
    m.add("hover_wheels", "accent", both(tf(torus(0.24, 0.045, 18, 8), rot=(0, 0, 90), pos=(0.64, 0.29, 0.2))))
    m.add("wheel_hubs", "glow", both(tf(ellipsoid(0.1, 0.08, 0.08, 10, 6), pos=(0.6, 0.29, 0.2))))
    for i in range(3):
        zl = -0.15 + 0.2 * i
        feather = wing(
            [
                (0.48, 0.44, zl, zl + 0.2, 0.05),
                (0.8, 0.64 - 0.08 * i, zl + 0.25, zl + 0.5, 0.04),
                (1.0 - 0.1 * i, 0.88 - 0.17 * i, zl + 0.7, zl + 0.76, 0.012),
            ]
        )
        m.add("wings", "primary", both(feather), 25)
    m.add("thruster_glow", "glow", both(tf(ellipsoid(0.08, 0.06, 0.06, 8, 4), pos=(0.22, 0.11, 0.66))))


def build_generic_machine(m, spec):
    """Fallback for machine ids without a bespoke builder."""
    m.add("hull", "primary", tf(ellipsoid(0.6, 0.2, 1.0, 10, 6), pos=(0, 0.2, 0)), FLAT)
    m.add("wings", "accent", both(wing([(0.4, 0.2, -0.2, 0.5, 0.06), (0.9, 0.2, 0.3, 0.7, 0.02)])), FLAT)
    exhaust(m, 0, 0.2, 0.9, 0.14)


MACHINE_BUILDERS = {
    "comet_star": build_comet_star,
    "zephyr_wing": build_zephyr_wing,
    "turbo_wedge": build_turbo_wedge,
    "anvil_cruiser": build_anvil_cruiser,
    "shadow_dart": build_shadow_dart,
    "jet_skimmer": build_jet_skimmer,
    "swerve_blade": build_swerve_blade,
    "sky_chariot": build_sky_chariot,
}

# --------------------------------------------------------------------------
# Characters. Facing -Z; origin between the feet.
# --------------------------------------------------------------------------


def character_materials(spec):
    primary, accent = spec["primary_color"], spec["accent_color"]
    return {
        "primary": mat(primary, 0.0, 0.65),
        "accent": mat(accent, 0.0, 0.6),
        "eye": mat([0.03, 0.03, 0.06], 0.0, 0.2),
        "white": mat([1.0, 1.0, 1.0], 0.0, 0.4),
        "trim": mat([0.1, 0.1, 0.13], 0.2, 0.6),
        "glass": mat([0.3, 0.55, 0.75], 0.6, 0.1),
        "metal": mat(primary, 0.85, 0.3),
        "glow": mat(accent, 0.0, 0.5, emissive=accent),
    }


def front_z(x, y, center, radii):
    """Z of the front (-Z) surface of an ellipsoid at the given x, y."""
    k = 1 - (x / radii[0]) ** 2 - ((y - center[1]) / radii[1]) ** 2
    return center[2] - radii[2] * math.sqrt(max(k, 0.0))


def add_eyes(m, x, y, center, radii, size=(0.042, 0.085, 0.022)):
    z = front_z(x, y, center, radii)
    for side in (-1, 1):
        m.add("eyes", "eye", tf(ellipsoid(*size, 10, 6), pos=(side * x, y, z)))
        m.add("eye_highlights", "white", tf(ellipsoid(0.016, 0.02, 0.012, 8, 4), pos=(side * x + 0.012, y + size[1] * 0.42, z - size[2] * 0.75)))


def add_limbs(m, feet_x, feet_r, feet_mat, hand_pos, hand_r, hand_mat="primary"):
    m.add("feet", feet_mat, both(tf(ellipsoid(*feet_r, 10, 6), pos=(feet_x, feet_r[1], -0.04))))
    m.add("hands", hand_mat, both(tf(ellipsoid(hand_r, hand_r, hand_r, 8, 6), pos=hand_pos)))


def build_pip(m, spec):
    c, r = (0, 0.39, 0), (0.3, 0.29, 0.28)
    m.add("body", "primary", tf(ellipsoid(*r, 16, 10), pos=c))
    add_eyes(m, 0.1, 0.43, c, r)
    m.add("mouth", "eye", tf(ellipsoid(0.03, 0.014, 0.012, 8, 4), pos=(0, 0.33, front_z(0, 0.33, c, r))))
    add_limbs(m, 0.15, (0.11, 0.065, 0.16), "accent", (0.33, 0.36, -0.03), 0.07)
    m.add("goggle_strap", "trim", tf(torus(0.2, 0.02, 18, 6), scale=(1, 1, 0.93), pos=(0, 0.6, 0)))
    for side in (-1, 1):
        at = (side * 0.075, 0.615, -0.19)
        m.add("goggle_rims", "accent", tf(torus(0.058, 0.018, 12, 6), rot=(-50, 0, 0), pos=at))
        m.add("goggle_lenses", "glass", tf(ellipsoid(0.052, 0.016, 0.052, 12, 4), rot=(-50, 0, 0), pos=at))
    m.add("antenna", "trim", tf(revolve([(0.012, 0.0), (0.012, 0.17)], 6), rot=(15, 0, 0), pos=(0, 0.67, 0)))
    m.add("antenna_star", "glow", tf(extrude(star_outline(0.085, 0.04), -0.016, 0.016), rot=(90, 0, 0), pos=(0, 0.875, 0.045)), FLAT)


def build_nimba(m, spec):
    c, r = (0, 0.36, 0), (0.29, 0.26, 0.27)
    m.add("body", "primary", tf(ellipsoid(*r, 16, 10), pos=c))
    puffs = [(0, 0.62, 0.02, 0.15), (-0.15, 0.56, 0.03, 0.12), (0.15, 0.56, 0.03, 0.12), (0, 0.55, 0.16, 0.12), (0.03, 0.75, 0.04, 0.08), (0.07, 0.83, 0.07, 0.045)]
    for x, y, z, pr in puffs:
        m.add("cloud_puffs", "primary", tf(ellipsoid(pr, pr, pr, 12, 8), pos=(x, y, z)))
    m.add("tail_puff", "primary", tf(ellipsoid(0.1, 0.1, 0.1, 10, 6), pos=(0, 0.3, 0.3)))
    add_eyes(m, 0.09, 0.4, c, r)
    add_limbs(m, 0.13, (0.09, 0.055, 0.13), "accent", (0.31, 0.33, -0.02), 0.06)
    m.add("scarf", "accent", tf(torus(0.265, 0.04, 18, 8), pos=(0, 0.27, 0)))
    m.add("scarf_tails", "accent", strip([(0.1, 0.27, 0.26), (0.16, 0.33, 0.45), (0.2, 0.3, 0.62)], 0.09, 0.05, 0.02), 30)
    m.add("scarf_tails", "accent", strip([(0.0, 0.26, 0.27), (0.02, 0.27, 0.45), (0.0, 0.22, 0.58)], 0.09, 0.05, 0.02), 30)


def build_blitz(m, spec):
    c, r = (0, 0.38, 0), (0.26, 0.29, 0.25)
    m.add("body", "primary", tf(ellipsoid(*r, 16, 10), pos=c))
    m.add("belly", "accent", tf(ellipsoid(0.16, 0.16, 0.03, 12, 6), rot=(14, 0, 0), pos=(0, 0.28, front_z(0, 0.28, c, r) + 0.012)))
    m.add("muzzle", "accent", tf(ellipsoid(0.1, 0.07, 0.09, 10, 6), pos=(0, 0.39, -0.23)))
    m.add("nose", "eye", tf(ellipsoid(0.03, 0.025, 0.025, 8, 4), pos=(0, 0.41, -0.32)))
    add_eyes(m, 0.11, 0.49, c, r, (0.038, 0.07, 0.022))
    add_limbs(m, 0.13, (0.1, 0.06, 0.15), "trim", (0.29, 0.34, -0.04), 0.065)
    for side in (-1, 1):
        placed = dict(scale=(1, 1, 0.6), rot=(0, 0, -15 * side), pos=(side * 0.14, 0.61, 0))
        m.add("ears", "primary", tf(revolve([(0.09, 0.0), (0.0, 0.28)], 8), **placed))
        m.add("ear_tips", "trim", tf(revolve([(0.04, 0.165), (0.0, 0.292)], 8), **placed))
    m.add("tail", "primary", tf(ellipsoid(0.1, 0.1, 0.2, 10, 6), rot=(-35, 0, 0), pos=(0, 0.3, 0.32)))
    m.add("tail_tip", "accent", tf(ellipsoid(0.078, 0.078, 0.1, 10, 6), rot=(-35, 0, 0), pos=(0, 0.385, 0.44)))


def build_bolder(m, spec):
    m.add("body", "primary", tf(ellipsoid(0.33, 0.3, 0.28, 8, 4), pos=(0, 0.4, 0)), FLAT)
    m.add("brow", "trim", tf(box(0.4, 0.07, 0.14), rot=(-8, 0, 0), pos=(0, 0.54, -0.2)), FLAT)
    m.add("eyes", "glow", both(tf(box(0.09, 0.05, 0.08), pos=(0.1, 0.46, -0.23))), FLAT)
    m.add("chest_gem", "glow", tf(revolve([(0.0, -0.055), (0.05, 0.0), (0.0, 0.055)], 4), scale=(1, 1, 0.6), pos=(0, 0.29, -0.25)), FLAT)
    m.add("crest", "glow", tf(revolve([(0.07, 0.0), (0.0, 0.27)], 5), pos=(0, 0.65, 0)), FLAT)
    for side in (-1, 1):
        m.add("crest", "glow", tf(revolve([(0.05, 0.0), (0.0, 0.18)], 5), rot=(0, 0, -28 * side), pos=(side * 0.12, 0.62, 0.02)), FLAT)
    m.add("fists", "primary", both(tf(ellipsoid(0.12, 0.11, 0.12, 6, 4), pos=(0.4, 0.27, -0.03))), FLAT)
    m.add("feet", "trim", both(tf(box(0.17, 0.12, 0.22), pos=(0.15, 0.06, -0.02))), FLAT)


def build_vesper(m, spec):
    c, r = (0, 0.4, 0), (0.23, 0.3, 0.22)
    m.add("body", "primary", tf(ellipsoid(*r, 16, 10), pos=c))
    ring = lambda y: (1.05 * math.sqrt(1 - ((y - c[1]) / r[1]) ** 2), y)
    m.add("visor", "glow", tf(revolve([ring(0.43), ring(0.48), ring(0.53)], 16), scale=(r[0], 1, r[2])))
    for side in (-1, 1):
        z = front_z(0.085, 0.48, c, r) * 1.05
        m.add("eyes", "white", tf(ellipsoid(0.045, 0.02, 0.015, 8, 4), rot=(0, 0, 18 * side), pos=(side * 0.085, 0.48, z)))
        m.add("ears", "primary", tf(revolve([(0.07, 0.0), (0.0, 0.3)], 8), scale=(1, 1, 0.35), rot=(0, 0, -12 * side), pos=(side * 0.12, 0.62, 0)))
    add_limbs(m, 0.11, (0.09, 0.06, 0.14), "trim", (0.25, 0.33, -0.03), 0.055)
    m.add("collar", "accent", tf(torus(0.225, 0.04, 18, 8), scale=(1, 1, 0.96), pos=(0, 0.34, 0)))
    m.add("cape", "accent", strip([(0, 0.34, 0.22), (0, 0.22, 0.4), (0, 0.07, 0.52)], 0.3, 0.62, 0.025), 30)


def build_tock(m, spec):
    m.add("body", "metal", revolve([(0.2, 0.12), (0.25, 0.2), (0.25, 0.44), (0.21, 0.5)], 16), 35)
    c, r = (0, 0.5, 0), (0.21, 0.2, 0.21)
    m.add("head", "metal", tf(ellipsoid(*r, 16, 8), pos=c))
    z = front_z(0, 0.57, c, r)
    m.add("face_screen", "eye", tf(ellipsoid(0.15, 0.085, 0.03, 12, 6), rot=(-18, 0, 0), pos=(0, 0.57, z + 0.005)))
    m.add("eyes", "glow", both(tf(ellipsoid(0.035, 0.045, 0.015, 8, 4), rot=(-18, 0, 0), pos=(0.06, 0.575, z - 0.02))))
    m.add("belt", "accent", tf(torus(0.25, 0.025, 18, 6), pos=(0, 0.3, 0)))
    m.add("chest_dial", "accent", tf(ellipsoid(0.06, 0.06, 0.02, 10, 4), pos=(0, 0.39, -0.25)))
    m.add("antenna", "trim", tf(revolve([(0.01, 0.0), (0.01, 0.13)], 6), pos=(0, 0.69, 0)))
    m.add("antenna_bulb", "glow", tf(ellipsoid(0.04, 0.04, 0.04, 8, 6), pos=(0, 0.84, 0)))
    m.add("windup_key", "accent", tf(box(0.03, 0.03, 0.16), pos=(0, 0.34, 0.31)) + tf(torus(0.07, 0.02, 12, 6), rot=(0, 0, 90), pos=(0, 0.34, 0.45)), 30)
    m.add("shoulders", "trim", both(tf(ellipsoid(0.05, 0.05, 0.05, 8, 4), pos=(0.26, 0.36, 0))))
    m.add("hands", "accent", both(tf(ellipsoid(0.06, 0.06, 0.06, 8, 6), pos=(0.31, 0.28, -0.04))))
    m.add("feet", "accent", both(tf(revolve([(0.09, 0.0), (0.07, 0.13)], 10), pos=(0.11, 0, -0.02))), 35)


RAINBOW = [
    [0.58, 0.36, 0.95],
    [0.22, 0.56, 1.0],
    [0.25, 0.85, 0.45],
    [1.0, 0.86, 0.2],
    [1.0, 0.55, 0.15],
    [1.0, 0.25, 0.32],
]


def build_mr_flying_jelly_bean(m, spec):
    """Procedural stand-in, used only while the Blender-authored model is absent."""
    c, r = (0, 0.4, 0), (0.24, 0.32, 0.22)
    steps = 3
    for i, color in enumerate(RAINBOW):
        m.materials[f"rainbow_{i}"] = mat(color, 0.0, 0.3)
        angles = [math.pi * (i + k / steps) / len(RAINBOW) for k in range(steps + 1)]
        profile = [(max(math.sin(a), 0.0) if 0 < a < math.pi - 1e-9 else 0.0, -math.cos(a)) for a in angles]
        m.add(f"body_band_{i}", f"rainbow_{i}", tf(revolve(profile, 18), scale=r, pos=c), 50)
    m.materials["eye"] = mat([0.05, 0.48, 1.0], 0.0, 0.18)
    add_eyes(m, 0.085, 0.47, c, r, (0.036, 0.07, 0.02))
    for side in (-1, 1):
        z = front_z(0.065, 0.36, c, r) - 0.012
        m.add("mustache", "white", tf(ellipsoid(0.075, 0.022, 0.022, 10, 6), rot=(0, 0, 22 * side), pos=(side * 0.065, 0.36, z)))
        m.add("mustache", "white", tf(ellipsoid(0.03, 0.02, 0.018, 8, 4), rot=(0, 0, 60 * side), pos=(side * 0.14, 0.4, z + 0.03)))
    add_limbs(m, 0.11, (0.085, 0.05, 0.13), "trim", (0.27, 0.34, -0.03), 0.055, "white")
    hat = dict(rot=(-6, 0, 8), pos=(0.02, 0.69, 0))
    m.add("hat_brim", "trim", tf(revolve([(0.18, 0.0), (0.18, 0.02)], 16), **hat), 35)
    m.add("hat_crown", "trim", tf(revolve([(0.11, 0.02), (0.12, 0.2)], 16), **hat), 35)
    m.add("hat_band", "accent", tf(revolve([(0.115, 0.03), (0.117, 0.07)], 16), **hat), 35)
    upper = wing([(0.16, 0.44, 0.08, 0.22, 0.04), (0.42, 0.64, 0.12, 0.34, 0.03), (0.66, 0.6, 0.28, 0.4, 0.01)])
    lower = wing([(0.16, 0.38, 0.1, 0.22, 0.035), (0.36, 0.46, 0.16, 0.34, 0.025), (0.52, 0.4, 0.3, 0.4, 0.01)])
    m.add("wings", "white", both(upper + lower), 25)
    m.add("wing_tips", "glow", both(tf(ellipsoid(0.03, 0.03, 0.03, 8, 4), pos=(0.66, 0.6, 0.34))))


def build_generic_character(m, spec):
    """Fallback for character ids without a bespoke builder."""
    c, r = (0, 0.4, 0), (0.28, 0.3, 0.27)
    m.add("body", "primary", tf(ellipsoid(*r, 16, 10), pos=c))
    add_eyes(m, 0.1, 0.45, c, r)
    add_limbs(m, 0.14, (0.1, 0.06, 0.15), "accent", (0.31, 0.35, -0.03), 0.065)
    m.add("crest", "accent", tf(revolve([(0.07, 0.0), (0.0, 0.2)], 8), pos=(0, 0.68, 0)))


CHARACTER_BUILDERS = {
    "pip": build_pip,
    "nimba": build_nimba,
    "blitz": build_blitz,
    "bolder": build_bolder,
    "vesper": build_vesper,
    "tock": build_tock,
    "mr_flying_jelly_bean": build_mr_flying_jelly_bean,
}

# Riders whose .glb is authored in Blender (tools/generate_<id>.py). This script
# preserves and validates such a file; the builder above is only a stand-in for
# a missing file, and a stand-in this script wrote earlier is refreshed as usual.
BLENDER_AUTHORED_CHARACTERS = {"mr_flying_jelly_bean"}

# --------------------------------------------------------------------------
# Validation.
# --------------------------------------------------------------------------

COMPONENTS = {5126: ("f", 4), 5123: ("H", 2), 5125: ("I", 4)}
WIDTH = {"SCALAR": 1, "VEC3": 3}


def validate_glb(data):
    """Check GLB container + accessor integrity. Returns (triangles, bbox_min, bbox_max)."""

    def need(ok, message):
        if not ok:
            raise ValueError(message)

    need(len(data) >= 28 and data[:4] == b"glTF", "missing glTF magic")
    version, total = struct.unpack_from("<II", data, 4)
    need(version == 2, f"container version {version} != 2")
    need(total == len(data), f"header length {total} != file size {len(data)}")
    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    need(json_type == b"JSON" and json_len % 4 == 0, "bad JSON chunk header")
    bin_len, bin_type = struct.unpack_from("<I4s", data, 20 + json_len)
    need(bin_type == b"BIN\x00" and bin_len % 4 == 0, "bad BIN chunk header")
    need(28 + json_len + bin_len == len(data), "chunk lengths do not add up to file size")
    gltf = json.loads(data[20 : 20 + json_len].decode("utf-8"))
    blob = data[28 + json_len :]
    need(gltf["asset"]["version"] == "2.0", "asset.version != 2.0")
    need(len(gltf["buffers"]) == 1 and gltf["buffers"][0]["byteLength"] == bin_len, "buffer byteLength mismatch")
    need(all(n.get("name") for n in gltf["nodes"]), "unnamed node")
    need(gltf["scenes"][gltf["scene"]]["nodes"] == [0], "scene root missing")

    def read(index):
        acc = gltf["accessors"][index]
        view = gltf["bufferViews"][acc["bufferView"]]
        fmt, size = COMPONENTS[acc["componentType"]]
        width = WIDTH[acc["type"]]
        need(view["byteOffset"] % 4 == 0, "unaligned bufferView")
        need(view["byteOffset"] + view["byteLength"] <= bin_len, "bufferView overruns buffer")
        need(acc["count"] * width * size <= view["byteLength"], "accessor overruns bufferView")
        flat = struct.unpack_from(f"<{acc['count'] * width}{fmt}", blob, view["byteOffset"])
        return acc, [flat[i : i + width] for i in range(0, len(flat), width)]

    triangles = 0
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for mesh in gltf["meshes"]:
        for prim in mesh["primitives"]:
            need(0 <= prim["material"] < len(gltf["materials"]), "bad material index")
            pos_acc, positions = read(prim["attributes"]["POSITION"])
            _, normals = read(prim["attributes"]["NORMAL"])
            _, indices = read(prim["indices"])
            need(len(positions) == len(normals) > 0, "POSITION/NORMAL count mismatch")
            for i in range(3):
                need(pos_acc["min"][i] == min(p[i] for p in positions), f"{mesh['name']}: POSITION min mismatch")
                need(pos_acc["max"][i] == max(p[i] for p in positions), f"{mesh['name']}: POSITION max mismatch")
                lo[i], hi[i] = min(lo[i], pos_acc["min"][i]), max(hi[i], pos_acc["max"][i])
            need(all(abs(math.sqrt(dot(n, n)) - 1) < 1e-3 for n in normals), f"{mesh['name']}: non-unit normal")
            need(len(indices) % 3 == 0 and max(i[0] for i in indices) < len(positions), "bad indices")
            for a, b, c in zip(indices[0::3], indices[1::3], indices[2::3]):
                face = cross(sub(positions[b[0]], positions[a[0]]), sub(positions[c[0]], positions[a[0]]))
                shading = tuple(normals[a[0]][i] + normals[b[0]][i] + normals[c[0]][i] for i in range(3))
                need(dot(face, shading) > 0, f"{mesh['name']}: winding disagrees with normals")
            triangles += len(indices) // 3
    for material in gltf["materials"]:
        pbr = material["pbrMetallicRoughness"]
        need(len(pbr["baseColorFactor"]) == 4, "bad baseColorFactor")
        need(all(0 <= v <= 1 for v in pbr["baseColorFactor"] + material.get("emissiveFactor", [])), "color out of range")
    return triangles, lo, hi


# --------------------------------------------------------------------------
# Validation of externally authored (Blender) models. Exporters are free to use
# node transforms, extra attributes, skins, textures and several root nodes, so
# this checks integrity and the Starstride conventions rather than exact layout.
# --------------------------------------------------------------------------

ANY_COMPONENT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
ANY_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
UNSUPPORTED_EXTENSIONS = {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_mesh_quantization", "KHR_texture_basisu"}
WEB_IMAGE_TYPES = {"image/png"}
CHARACTER_HEIGHT = (0.4, 1.6)  # metres; riders are nominally ~0.9 m tall
CHARACTER_SPAN = 2.5  # metres; widest allowed footprint, wings included
MAX_AUTHORED_TRIANGLES = 60000
MAX_AUTHORED_BYTES = 4 * 1024 * 1024


def split_glb(data):
    """Return (gltf_dict, bin_chunk) of a GLB container, raising ValueError if malformed."""
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("missing glTF magic")
    version, total = struct.unpack_from("<II", data, 4)
    if version != 2:
        raise ValueError(f"container version {version} != 2")
    if total != len(data):
        raise ValueError(f"header length {total} != file size {len(data)}")
    chunks, offset = [], 12
    while offset < total:
        if offset + 8 > total:
            raise ValueError("truncated chunk header")
        length, kind = struct.unpack_from("<I4s", data, offset)
        if offset + 8 + length > total:
            raise ValueError("chunk overruns file")
        chunks.append((kind, data[offset + 8 : offset + 8 + length]))
        offset += 8 + length + (-length % 4)
    if not chunks or chunks[0][0] != b"JSON":
        raise ValueError("first chunk is not JSON")
    blob = next((body for kind, body in chunks[1:] if kind == b"BIN\x00"), b"")
    return json.loads(chunks[0][1].decode("utf-8")), blob


def glb_generator(data):
    """asset.generator of a GLB, or None when the file cannot be parsed."""
    try:
        return split_glb(data)[0].get("asset", {}).get("generator")
    except (ValueError, KeyError, AttributeError, struct.error):
        return None


def node_matrix(node):
    """Local transform of a glTF node as a row-major 4x4."""
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    t = node.get("translation", (0.0, 0.0, 0.0))
    x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    s = node.get("scale", (1.0, 1.0, 1.0))
    rot = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    return [[rot[r][0] * s[0], rot[r][1] * s[1], rot[r][2] * s[2], t[r]] for r in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def matmul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def validate_authored_glb(data):
    """Validate a hand/Blender-authored character GLB.

    Returns (triangles, bbox_min, bbox_max, warnings) with the bounding box in
    world space (node transforms applied, rest pose)."""

    def need(ok, message):
        if not ok:
            raise ValueError(message)

    gltf, blob = split_glb(data)
    need(gltf.get("asset", {}).get("version") == "2.0", "asset.version != 2.0")
    extensions = set(gltf.get("extensionsRequired", [])) & UNSUPPORTED_EXTENSIONS
    need(not extensions, f"requires unsupported extension(s): {', '.join(sorted(extensions))}")
    buffers = gltf.get("buffers", [])
    need(len(buffers) == 1 and "uri" not in buffers[0], "must have exactly one embedded (BIN chunk) buffer")
    need(buffers[0]["byteLength"] <= len(blob), "buffer byteLength exceeds BIN chunk")
    views, accessors = gltf.get("bufferViews", []), gltf.get("accessors", [])
    nodes, meshes, materials = gltf.get("nodes", []), gltf.get("meshes", []), gltf.get("materials", [])
    for view in views:
        need(view.get("byteOffset", 0) + view["byteLength"] <= buffers[0]["byteLength"], "bufferView overruns buffer")

    def read(index):
        acc = accessors[index]
        need("bufferView" in acc and "sparse" not in acc, "accessor without plain bufferView data")
        view = views[acc["bufferView"]]
        fmt, size = ANY_COMPONENT[acc["componentType"]]
        width = ANY_WIDTH[acc["type"]]
        stride = view.get("byteStride", width * size)
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        count = acc["count"]
        need(count > 0, "empty accessor")
        need(acc.get("byteOffset", 0) + (count - 1) * stride + width * size <= view["byteLength"], "accessor overruns bufferView")
        return acc, [struct.unpack_from(f"<{width}{fmt}", blob, start + i * stride) for i in range(count)]

    warnings = []
    triangles = 0
    lo, hi = [math.inf] * 3, [-math.inf] * 3

    def visit(index, parent, depth):
        nonlocal triangles
        need(depth < 64, "node hierarchy too deep or cyclic")
        node = nodes[index]
        world = matmul(parent, node_matrix(node))
        if "mesh" in node:
            mesh = meshes[node["mesh"]]
            label = mesh.get("name", f"mesh {node['mesh']}")
            for prim in mesh["primitives"]:
                need(prim.get("mode", 4) == 4, f"{label}: only triangle-list primitives are supported")
                need("material" not in prim or 0 <= prim["material"] < len(materials), f"{label}: bad material index")
                need("POSITION" in prim["attributes"], f"{label}: primitive without POSITION")
                pos_acc, positions = read(prim["attributes"]["POSITION"])
                need(pos_acc["componentType"] == 5126 and pos_acc["type"] == "VEC3", f"{label}: POSITION must be float VEC3")
                need(all(math.isfinite(v) for p in positions for v in p), f"{label}: non-finite position")
                need("min" in pos_acc and "max" in pos_acc, f"{label}: POSITION accessor needs min/max")
                if "NORMAL" in prim["attributes"]:
                    _, normals = read(prim["attributes"]["NORMAL"])
                    need(len(normals) == len(positions), f"{label}: POSITION/NORMAL count mismatch")
                    need(all(abs(math.sqrt(dot(n, n)) - 1) < 2e-2 for n in normals), f"{label}: non-unit normal")
                else:
                    warnings.append(f"{label}: no NORMAL attribute (will shade flat)")
                if "indices" in prim:
                    idx_acc, indices = read(prim["indices"])
                    need(idx_acc["type"] == "SCALAR" and idx_acc["componentType"] in (5121, 5123, 5125), f"{label}: bad index accessor")
                    need(len(indices) % 3 == 0 and max(i[0] for i in indices) < len(positions), f"{label}: bad indices")
                    triangles += len(indices) // 3
                else:
                    need(len(positions) % 3 == 0, f"{label}: vertex count not a multiple of 3")
                    triangles += len(positions) // 3
                for p in positions:
                    for i in range(3):
                        v = world[i][0] * p[0] + world[i][1] * p[1] + world[i][2] * p[2] + world[i][3]
                        lo[i], hi[i] = min(lo[i], v), max(hi[i], v)
        for child in node.get("children", []):
            visit(child, world, depth + 1)

    scenes = gltf.get("scenes", [])
    need(scenes, "no scene")
    # The Bevy runtime loads GltfAssetLabel::Scene(0), so scene 0 must hold the rider.
    roots = scenes[0].get("nodes", [])
    need(roots, "scene 0 has no root nodes")
    identity = [[float(r == c) for c in range(4)] for r in range(4)]
    for root in roots:
        visit(root, identity, 0)
    need(triangles > 0, "scene contains no triangles")

    for material in materials:
        pbr = material.get("pbrMetallicRoughness", {})
        factors = pbr.get("baseColorFactor", [1.0] * 4)
        need(len(factors) == 4 and all(0 <= v <= 1 for v in factors), "bad baseColorFactor")
    for image in gltf.get("images", []):
        need("uri" not in image or image["uri"].startswith("data:"), "image references an external file; embed it in the .glb")
        if image.get("mimeType") not in WEB_IMAGE_TYPES and "uri" not in image:
            warnings.append(f"image {image.get('name', '?')}: {image.get('mimeType')} may not decode in every build; prefer PNG")

    height = hi[1]
    need(lo[1] >= -0.02, f"geometry dips below the origin plane (min y {lo[1]:.3f}); origin must sit between the feet")
    need(lo[1] <= 0.15, f"model floats {lo[1]:.2f} m above the origin; origin must sit between the feet")
    need(CHARACTER_HEIGHT[0] <= height <= CHARACTER_HEIGHT[1], f"height {height:.2f} m outside {CHARACTER_HEIGHT[0]}-{CHARACTER_HEIGHT[1]} m (wrong scale or up axis?)")
    need(max(hi[0] - lo[0], hi[2] - lo[2]) <= CHARACTER_SPAN, f"footprint wider than {CHARACTER_SPAN} m (wrong scale?)")
    if abs(hi[0] + lo[0]) > 0.25 * (hi[0] - lo[0]):
        warnings.append("model is noticeably off-centre along X")
    if triangles > MAX_AUTHORED_TRIANGLES:
        warnings.append(f"{triangles} triangles is heavy for a rider (budget {MAX_AUTHORED_TRIANGLES})")
    if len(data) > MAX_AUTHORED_BYTES:
        warnings.append(f"{len(data)} bytes is a large web download (budget {MAX_AUTHORED_BYTES})")
    return triangles, lo, hi, warnings


# --------------------------------------------------------------------------
# Entry point.
# --------------------------------------------------------------------------


def main():
    machines = json.loads((ASSETS / "data" / "machines.json").read_text())["machines"]
    characters = json.loads((ASSETS / "data" / "characters.json").read_text())["characters"]
    jobs = [("machine", s, MACHINE_BUILDERS, build_generic_machine, machine_materials) for s in machines]
    jobs += [("character", s, CHARACTER_BUILDERS, build_generic_character, character_materials) for s in characters]

    errors = []
    notes = []
    expected = set()
    authored_count = 0
    print(f"{'model':42} {'bytes':>7} {'tris':>5}  size (x, y, z) m")
    for kind, spec, builders, fallback, materials in jobs:
        rel = spec["model"]
        path = ASSETS / rel
        if path.suffix != ".glb" or path.stem != spec["id"]:
            errors.append(f"{rel}: model path must be <dir>/{spec['id']}.glb")
        expected.add(path)
        blender_authored = kind == "character" and spec["id"] in BLENDER_AUTHORED_CHARACTERS
        if blender_authored and path.exists() and glb_generator(path.read_bytes()) != GENERATOR:
            # Hand-authored file: never overwrite, only validate.
            authored_count += 1
            try:
                data = path.read_bytes()
                tris, lo, hi, warnings = validate_authored_glb(data)
                size = ", ".join(f"{hi[i] - lo[i]:.2f}" for i in range(3))
                print(f"{rel:42} {len(data):7d} {tris:5d}  {size}  [blender-authored, kept]")
                notes += [f"{rel}: {w}" for w in warnings]
            except (ValueError, KeyError, IndexError, TypeError, struct.error) as exc:
                errors.append(f"{rel}: blender-authored model is invalid: {exc}")
            continue
        if blender_authored:
            notes.append(f"{rel}: blender-authored model not found; wrote a procedural stand-in (run tools/generate_{spec['id']}.py in Blender to replace it)")
        model = Model(spec["id"], kind, materials(spec))
        builders.get(spec["id"], fallback)(model, spec)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(model.to_glb())
        try:
            tris, lo, hi = validate_glb(path.read_bytes())
            size = ", ".join(f"{hi[i] - lo[i]:.2f}" for i in range(3))
            print(f"{rel:42} {path.stat().st_size:7d} {tris:5d}  {size}")
            if lo[1] < -1e-4:
                errors.append(f"{rel}: geometry dips below the origin plane (min y {lo[1]:.3f})")
        except (ValueError, KeyError, IndexError, struct.error) as exc:
            errors.append(f"{rel}: {exc}")

    machine_ids = {s["id"] for s in machines}
    for spec in characters:
        if spec["favorite_machine"] not in machine_ids:
            errors.append(f"{spec['id']}: favorite_machine {spec['favorite_machine']!r} is not a machine id")
    for folder in {p.parent for p in expected}:
        for stray in sorted(set(folder.glob("*.glb")) - expected):
            errors.append(f"{stray.relative_to(ASSETS).as_posix()}: not referenced by any data file")

    unknown = BLENDER_AUTHORED_CHARACTERS - {s["id"] for s in characters}
    if unknown:
        errors.append(f"BLENDER_AUTHORED_CHARACTERS lists unknown character id(s): {', '.join(sorted(unknown))}")
    for note in notes:
        print(f"note: {note}")
    if errors:
        raise SystemExit("VALIDATION FAILED\n  " + "\n  ".join(errors))
    print(
        f"OK: {len(expected)} models validated ({len(machines)} machines, {len(characters)} characters; "
        f"{len(expected) - authored_count} generated, {authored_count} blender-authored kept)"
    )


if __name__ == "__main__":
    main()
