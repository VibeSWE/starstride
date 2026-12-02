#!/usr/bin/env python3
"""Generate the Floating Sky Garden and Crystal Cavern Underpass biome for Starstride.

Run with Blender 5.2+:
    blender --background --python tools/biomes/biome_sky_and_cavern.py

Outputs:
    assets/models/biomes/sky_and_cavern.glb
    tools/biomes/sky_and_cavern.json

Grand Island Shared Coordinate Contract (glTF +Y up, 1 unit = 1m):
    - Floating Sky Garden (`sky_garden`):
        Center (0, -35), elevation y = 58..64m, radius 40m.
        Sculpted grass-and-marble floating island with tapered rocky underside,
        fluffy ring clouds, golden Star Gazebo Pavilion, marble colonnade arcs,
        elevated northern Star Overlook with rare machine pad, radiant Sky Launch
        Ring, sky halo grind rail, and jackpot solar_box + rainbow patch spawns.
    - Crystal Cavern Underpass (`cavern`):
        Tunnel archway corridor from (-60, -85) to (+60, -85) at y = 0..11m.
        Wide drivable vaulted stone tunnel lined with glowing cyan, amethyst,
        and emerald crystal clusters, underground boost pad chain, wall crystal
        grind rail, and a recessed north crystal treasure alcove.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Matrix, Vector

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
OUTPUT_GLB = REPO_ROOT / "assets" / "models" / "biomes" / "sky_and_cavern.glb"
OUTPUT_MANIFEST = REPO_ROOT / "tools" / "biomes" / "sky_and_cavern.json"

# ---------------------------------------------------------------------------
# Shared World Constants (glTF +Y up, meters)
# ---------------------------------------------------------------------------

SKY_CX = 0.0
SKY_CZ = -35.0
SKY_Y = 58.0
SKY_COURTYARD_Y = 59.5
SKY_DAIS_Y = 60.5
SKY_OVERLOOK_Y = 63.0
SKY_RADIUS = 40.0

CAVERN_X_MIN = -60.0
CAVERN_X_MAX = 60.0
CAVERN_Z = -85.0
CAVERN_FLOOR_Y = 0.05
CAVERN_HALF_W = 9.0
CAVERN_WALL_H = 3.2
CAVERN_INNER_H = 9.6
CAVERN_OUTER_H = 11.0
ALCOVE_HALF_X = 12.0
ALCOVE_BACK_Z = -107.0


# ---------------------------------------------------------------------------
# Coordinate & Color Helpers
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world coordinates (+Y up) to Blender space (+Z up).

    Blender's glTF exporter with export_yup=True maps:
        (X_b, Y_b, Z_b) -> (X_b, Z_b, -Y_b).
    Its inverse is therefore (x, y, z) -> (x, -z, y) (det = +1).
    """
    return Vector((x, -z, y))


def g2b_v(p: tuple[float, float, float]) -> Vector:
    return Vector((p[0], -p[2], p[1]))


def srgb_to_linear(c: float) -> float:
    c = max(0.0, min(1.0, c))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(hex_code: str) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    return (
        srgb_to_linear(int(h[0:2], 16) / 255.0),
        srgb_to_linear(int(h[2:4], 16) / 255.0),
        srgb_to_linear(int(h[4:6], 16) / 255.0),
        1.0,
    )


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


# ---------------------------------------------------------------------------
# Material Library
# ---------------------------------------------------------------------------


def make_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.5,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
    specular_ior_level: float = 0.5,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF not found for material {name}")
    bsdf.inputs["Base Color"].default_value = hex_rgba(hex_color)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular_ior_level
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Sky Garden materials
        "sky_grass": make_material("SkyGrass", "#42C45B", roughness=0.72),
        "sky_grass_hedge": make_material("SkyGrassHedge", "#279948", roughness=0.68),
        "sky_marble": make_material(
            "SkyMarble", "#F4F0E6", roughness=0.28, coat_weight=0.18
        ),
        "sky_marble_warm": make_material(
            "SkyMarbleWarm", "#E6DEC8", roughness=0.36, coat_weight=0.1
        ),
        "sky_gold": make_material(
            "SkyGold", "#F5BE32", metallic=0.88, roughness=0.22, specular_ior_level=0.65
        ),
        "sky_gold_glow": make_material(
            "SkyGoldGlow",
            "#FFE066",
            metallic=0.5,
            roughness=0.18,
            emission_hex="#FFC938",
            emission_strength=2.2,
        ),
        "sky_cyan_glow": make_material(
            "SkyCyanGlow",
            "#5DF2FF",
            metallic=0.1,
            roughness=0.15,
            emission_hex="#33E8FF",
            emission_strength=2.4,
        ),
        "sky_glass": make_material(
            "SkyGlass",
            "#7CD8FF",
            metallic=0.1,
            roughness=0.12,
            coat_weight=0.6,
            emission_hex="#4BC2FF",
            emission_strength=0.45,
        ),
        "sky_water": make_material(
            "SkyWater",
            "#3CD5E8",
            metallic=0.05,
            roughness=0.10,
            coat_weight=0.75,
            emission_hex="#2AC7E0",
            emission_strength=0.25,
        ),
        "sky_rock": make_material("SkyRock", "#857E74", roughness=0.88),
        "sky_rock_dark": make_material("SkyRockDark", "#5D5752", roughness=0.92),
        "sky_cloud": make_material(
            "SkyCloud",
            "#F7FAFF",
            roughness=0.62,
            emission_hex="#EBF4FF",
            emission_strength=0.18,
        ),
        "sky_blossom": make_material(
            "SkyBlossom",
            "#FF94C8",
            roughness=0.48,
            emission_hex="#FFB3DA",
            emission_strength=0.22,
        ),
        "sky_trunk": make_material("SkyTrunk", "#8B5E3C", roughness=0.82),
        # Crystal Cavern materials
        "cavern_floor": make_material("CavernFloor", "#2E3446", roughness=0.68),
        "cavern_stone": make_material("CavernStone", "#3A3F54", roughness=0.86),
        "cavern_stone_rib": make_material("CavernStoneRib", "#4D546E", roughness=0.76),
        "cavern_stone_dark": make_material("CavernStoneDark", "#25293A", roughness=0.90),
        "crystal_cyan": make_material(
            "CrystalCyan",
            "#2CE8FF",
            metallic=0.12,
            roughness=0.14,
            coat_weight=0.7,
            emission_hex="#1EDBFF",
            emission_strength=2.6,
        ),
        "crystal_amethyst": make_material(
            "CrystalAmethyst",
            "#B44CFF",
            metallic=0.12,
            roughness=0.16,
            coat_weight=0.7,
            emission_hex="#A838FF",
            emission_strength=2.5,
        ),
        "crystal_emerald": make_material(
            "CrystalEmerald",
            "#1CE88A",
            metallic=0.12,
            roughness=0.15,
            coat_weight=0.7,
            emission_hex="#14DF80",
            emission_strength=2.5,
        ),
        # Shared gameplay anchor visuals
        "boost_glow": make_material(
            "BoostPadGlow",
            "#FFE44D",
            metallic=0.15,
            roughness=0.16,
            emission_hex="#FFCC24",
            emission_strength=2.8,
        ),
        "boost_frame": make_material(
            "BoostPadFrame", "#242B3D", metallic=0.65, roughness=0.35
        ),
        "ramp_body": make_material(
            "RampBody", "#ECE5D5", metallic=0.1, roughness=0.35
        ),
        "ramp_trim": make_material(
            "RampTrim",
            "#FFB833",
            metallic=0.5,
            roughness=0.22,
            emission_hex="#FFAA1D",
            emission_strength=1.4,
        ),
        "rail_glow": make_material(
            "RailGlow",
            "#52F2FF",
            metallic=0.4,
            roughness=0.16,
            emission_hex="#33E6FF",
            emission_strength=2.2,
        ),
        "rail_pillar": make_material(
            "RailPillar", "#D8C38A", metallic=0.75, roughness=0.28
        ),
    }


# ---------------------------------------------------------------------------
# BMesh Geometry Primitives (authored in glTF world space, converted via g2b)
# ---------------------------------------------------------------------------


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    materials: list[bpy.types.Material],
    *,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    smooth: bool = False,
    extras: dict[str, Any] | None = None,
) -> bpy.types.Object:
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    if smooth and len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    obj = bpy.data.objects.new(name, mesh)
    obj.location = g2b(*location)
    bpy.context.scene.collection.objects.link(obj)
    if extras:
        for k, v in extras.items():
            obj[k] = v
    return obj


def add_empty_node(
    name: str,
    position: tuple[float, float, float],
    extras: dict[str, Any] | None = None,
) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.location = g2b(*position)
    bpy.context.scene.collection.objects.link(obj)
    if extras:
        for k, v in extras.items():
            obj[k] = v
    return obj


def add_box_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_idx: int = 0,
    yaw_rad: float = 0.0,
) -> None:
    """Add an axis-aligned or Y-rotated box in glTF space."""
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    cx, cy, cz = center
    corners = [
        (-hx, -hy, -hz),
        (hx, -hy, -hz),
        (hx, -hy, hz),
        (-hx, -hy, hz),
        (-hx, hy, -hz),
        (hx, hy, -hz),
        (hx, hy, hz),
        (-hx, hy, hz),
    ]
    verts = []
    for lx, ly, lz in corners:
        rx = lx * c + lz * s
        rz = -lx * s + lz * c
        verts.append(bm.verts.new(g2b(cx + rx, cy + ly, cz + rz)))
    quads = [
        (0, 1, 2, 3),  # bottom
        (4, 7, 6, 5),  # top
        (0, 4, 5, 1),  # -z
        (1, 5, 6, 2),  # +x
        (2, 6, 7, 3),  # +z
        (3, 7, 4, 0),  # -x
    ]
    for a, b, c_i, d in quads:
        f = bm.faces.new((verts[a], verts[b], verts[c_i], verts[d]))
        f.material_index = mat_idx


def add_frustum_gltf(
    bm: bmesh.types.BMesh,
    center_base: tuple[float, float, float],
    r_bot: float,
    r_top: float,
    height: float,
    segs: int = 12,
    mat_idx: int = 0,
    cap_bot: bool = True,
    cap_top: bool = True,
    phase: float = 0.0,
) -> None:
    """Add a vertical frustum/cylinder along glTF +Y."""
    cx, cy, cz = center_base
    ring_b = []
    ring_t = []
    for i in range(segs):
        ang = phase + 2.0 * math.pi * i / segs
        ca, sa = math.cos(ang), math.sin(ang)
        ring_b.append(bm.verts.new(g2b(cx + r_bot * ca, cy, cz + r_bot * sa)))
        ring_t.append(bm.verts.new(g2b(cx + r_top * ca, cy + height, cz + r_top * sa)))
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm.faces.new((ring_b[i], ring_b[ni], ring_t[ni], ring_t[i]))
        f.material_index = mat_idx
    if cap_bot and r_bot > 1e-4:
        f = bm.faces.new(list(reversed(ring_b)))
        f.material_index = mat_idx
    if cap_top and r_top > 1e-4:
        f = bm.faces.new(ring_t)
        f.material_index = mat_idx


def add_ellipsoid_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    radii: tuple[float, float, float],
    u_segs: int = 10,
    v_segs: int = 6,
    mat_idx: int = 0,
) -> None:
    """Add a low-poly UV ellipsoid centered in glTF space."""
    cx, cy, cz = center
    rx, ry, rz = radii
    bot = bm.verts.new(g2b(cx, cy - ry, cz))
    top = bm.verts.new(g2b(cx, cy + ry, cz))
    rings: list[list[bmesh.types.BMVert]] = []
    for j in range(1, v_segs):
        phi = math.pi * j / v_segs
        sp, cp = math.sin(phi), -math.cos(phi)
        ring = []
        for i in range(u_segs):
            th = 2.0 * math.pi * i / u_segs
            x = cx + rx * sp * math.cos(th)
            y = cy + ry * cp
            z = cz + rz * sp * math.sin(th)
            ring.append(bm.verts.new(g2b(x, y, z)))
        rings.append(ring)
    # Bottom fan
    for i in range(u_segs):
        ni = (i + 1) % u_segs
        f = bm.faces.new((bot, rings[0][ni], rings[0][i]))
        f.material_index = mat_idx
    # Middle bands
    for r_i in range(len(rings) - 1):
        r0, r1 = rings[r_i], rings[r_i + 1]
        for i in range(u_segs):
            ni = (i + 1) % u_segs
            f = bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
            f.material_index = mat_idx
    # Top fan
    last = rings[-1]
    for i in range(u_segs):
        ni = (i + 1) % u_segs
        f = bm.faces.new((last[i], last[ni], top))
        f.material_index = mat_idx


def add_crystal_shard(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    axis: tuple[float, float, float],
    length: float,
    radius: float,
    mat_idx: int,
    sides: int = 6,
) -> None:
    """Add a faceted hexagonal crystal shard pointing along `axis` in glTF space."""
    av = Vector(axis)
    if av.length < 1e-6:
        av = Vector((0.0, 1.0, 0.0))
    av.normalize()
    ref = Vector((0.0, 1.0, 0.0)) if abs(av.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = av.cross(ref).normalized()
    v = av.cross(u).normalized()

    bx, by, bz = base
    p_base = Vector((bx, by, bz))
    shaft_len = length * 0.72
    r_mid = radius * 0.86

    ring_b = []
    ring_m = []
    for i in range(sides):
        ang = 2.0 * math.pi * i / sides
        offset = u * math.cos(ang) + v * math.sin(ang)
        pb = p_base + offset * radius
        pm = p_base + av * shaft_len + offset * r_mid
        ring_b.append(bm.verts.new(g2b(pb.x, pb.y, pb.z)))
        ring_m.append(bm.verts.new(g2b(pm.x, pm.y, pm.z)))
    p_tip = p_base + av * length
    v_tip = bm.verts.new(g2b(p_tip.x, p_tip.y, p_tip.z))

    for i in range(sides):
        ni = (i + 1) % sides
        f1 = bm.faces.new((ring_b[i], ring_b[ni], ring_m[ni], ring_m[i]))
        f1.material_index = mat_idx
        f2 = bm.faces.new((ring_m[i], ring_m[ni], v_tip))
        f2.material_index = mat_idx
    f_cap = bm.faces.new(list(reversed(ring_b)))
    f_cap.material_index = mat_idx


def add_torus_ring_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    major_r: float,
    minor_r: float,
    axis: tuple[float, float, float],
    major_segs: int = 28,
    minor_segs: int = 8,
    mat_idx: int = 0,
) -> None:
    """Add a torus oriented perpendicular to `axis` in glTF space."""
    av = Vector(axis).normalized()
    ref = Vector((0.0, 1.0, 0.0)) if abs(av.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = av.cross(ref).normalized()
    v = av.cross(u).normalized()
    c_vec = Vector(center)

    rings: list[list[bmesh.types.BMVert]] = []
    for i in range(major_segs):
        th = 2.0 * math.pi * i / major_segs
        radial = u * math.cos(th) + v * math.sin(th)
        ring_center = c_vec + radial * major_r
        ring = []
        for j in range(minor_segs):
            ph = 2.0 * math.pi * j / minor_segs
            pt = ring_center + radial * (minor_r * math.cos(ph)) + av * (minor_r * math.sin(ph))
            ring.append(bm.verts.new(g2b(pt.x, pt.y, pt.z)))
        rings.append(ring)

    for i in range(major_segs):
        ni = (i + 1) % major_segs
        r0, r1 = rings[i], rings[ni]
        for j in range(minor_segs):
            nj = (j + 1) % minor_segs
            f = bm.faces.new((r0[j], r1[j], r1[nj], r0[nj]))
            f.material_index = mat_idx


def add_3d_star_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    outer_r: float,
    inner_r: float,
    depth: float,
    mat_idx: int = 0,
    yaw_rad: float = 0.0,
) -> None:
    """Add a 5-pointed puffed 3D star standing upright in glTF space."""
    cx, cy, cz = center
    cyaw, syaw = math.cos(yaw_rad), math.sin(yaw_rad)

    def to_w(lx: float, ly: float, lz: float) -> Vector:
        rx = lx * cyaw + lz * syaw
        rz = -lx * syaw + lz * cyaw
        return g2b(cx + rx, cy + ly, cz + rz)

    v_front = bm.verts.new(to_w(0.0, 0.0, depth))
    v_back = bm.verts.new(to_w(0.0, 0.0, -depth))
    ring = []
    for i in range(10):
        ang = math.pi * 0.5 + 2.0 * math.pi * i / 10.0
        r = outer_r if i % 2 == 0 else inner_r
        ring.append(bm.verts.new(to_w(r * math.cos(ang), r * math.sin(ang), 0.0)))

    for i in range(10):
        ni = (i + 1) % 10
        f1 = bm.faces.new((ring[i], ring[ni], v_front))
        f1.material_index = mat_idx
        f2 = bm.faces.new((ring[ni], ring[i], v_back))
        f2.material_index = mat_idx


def sample_catmull_open(
    pts: list[tuple[float, float, float]], subdivs: int = 8
) -> list[Vector]:
    n = len(pts)
    vecs = [Vector(p) for p in pts]
    if n < 2:
        return vecs
    out: list[Vector] = []
    for i in range(n - 1):
        p0 = vecs[max(0, i - 1)]
        p1 = vecs[i]
        p2 = vecs[i + 1]
        p3 = vecs[min(n - 1, i + 2)]
        for s in range(subdivs):
            t = s / subdivs
            t2 = t * t
            t3 = t2 * t
            p = 0.5 * (
                (2.0 * p1)
                + (-p0 + p2) * t
                + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
            )
            out.append(p)
    out.append(vecs[-1])
    return out


def add_rail_tube_and_pillars(
    bm: bmesh.types.BMesh,
    control_pts: list[tuple[float, float, float]],
    ground_y_fn,
    *,
    radius: float = 0.36,
    radial_segs: int = 8,
    mat_rail: int = 0,
    mat_pillar: int = 1,
) -> None:
    """Sweep a smooth grind rail along control_pts with vertical support struts."""
    samples = sample_catmull_open(control_pts, subdivs=6)
    rings: list[list[bmesh.types.BMVert]] = []
    up = Vector((0.0, 1.0, 0.0))

    for i, p in enumerate(samples):
        if i == 0:
            tang = (samples[1] - samples[0]).normalized()
        elif i == len(samples) - 1:
            tang = (samples[-1] - samples[-2]).normalized()
        else:
            tang = (samples[i + 1] - samples[i - 1]).normalized()
        side = tang.cross(up)
        if side.length < 1e-4:
            side = Vector((1.0, 0.0, 0.0))
        side.normalize()
        binorm = side.cross(tang).normalized()
        ring = []
        for j in range(radial_segs):
            ang = 2.0 * math.pi * j / radial_segs
            pt = p + (side * math.cos(ang) + binorm * math.sin(ang)) * radius
            ring.append(bm.verts.new(g2b(pt.x, pt.y, pt.z)))
        rings.append(ring)

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for j in range(radial_segs):
            nj = (j + 1) % radial_segs
            f = bm.faces.new((r0[j], r1[j], r1[nj], r0[nj]))
            f.material_index = mat_rail

    # End caps
    f_start = bm.faces.new(list(reversed(rings[0])))
    f_start.material_index = mat_rail
    f_end = bm.faces.new(rings[-1])
    f_end.material_index = mat_rail

    # Support pillars at control points
    for p in control_pts:
        gy = ground_y_fn(p[0], p[2])
        h = p[1] - gy - radius * 0.5
        if h > 0.3:
            add_frustum_gltf(
                bm,
                (p[0], gy, p[2]),
                0.26,
                0.18,
                h,
                segs=6,
                mat_idx=mat_pillar,
            )


# ---------------------------------------------------------------------------
# Shared Anchor Specifications (Single Source of Truth for GLB + JSON)
# ---------------------------------------------------------------------------


def build_manifest_spec() -> dict[str, Any]:
    boost_pads = [
        # Sky Garden Launch Runway
        {
            "id": "BoostPad_Secret_SkyRunway",
            "zone": "sky_garden",
            "position": [0.0, SKY_Y + 0.08, -16.0],
            "size": [7.0, 0.16, 9.0],
            "impulse": 28.0,
            "direction": [0.0, 0.0, 1.0],
        },
        # Crystal Cavern Underpass high-speed chain (West -> East / bidirectional)
        {
            "id": "BoostPad_Secret_Cavern_01",
            "zone": "cavern",
            "position": [-46.0, CAVERN_FLOOR_Y + 0.08, CAVERN_Z],
            "size": [8.0, 0.16, 6.0],
            "impulse": 25.0,
            "direction": [1.0, 0.0, 0.0],
        },
        {
            "id": "BoostPad_Secret_Cavern_02",
            "zone": "cavern",
            "position": [-23.0, CAVERN_FLOOR_Y + 0.08, CAVERN_Z],
            "size": [8.0, 0.16, 6.0],
            "impulse": 26.0,
            "direction": [1.0, 0.0, 0.0],
        },
        {
            "id": "BoostPad_Secret_Cavern_03",
            "zone": "cavern",
            "position": [0.0, CAVERN_FLOOR_Y + 0.08, CAVERN_Z],
            "size": [8.0, 0.16, 6.0],
            "impulse": 28.0,
            "direction": [1.0, 0.0, 0.0],
        },
        {
            "id": "BoostPad_Secret_Cavern_04",
            "zone": "cavern",
            "position": [23.0, CAVERN_FLOOR_Y + 0.08, CAVERN_Z],
            "size": [8.0, 0.16, 6.0],
            "impulse": 26.0,
            "direction": [1.0, 0.0, 0.0],
        },
        {
            "id": "BoostPad_Secret_Cavern_05",
            "zone": "cavern",
            "position": [46.0, CAVERN_FLOOR_Y + 0.08, CAVERN_Z],
            "size": [8.0, 0.16, 6.0],
            "impulse": 25.0,
            "direction": [1.0, 0.0, 0.0],
        },
        # Cavern Treasure Alcove escape pad
        {
            "id": "BoostPad_Secret_Cavern_Alcove",
            "zone": "cavern",
            "position": [0.0, CAVERN_FLOOR_Y + 0.08, -95.5],
            "size": [5.0, 0.16, 6.0],
            "impulse": 24.0,
            "direction": [0.0, 0.0, 1.0],
        },
    ]

    ramps = [
        # Main Radiant Sky Launch Ring departure ramp (sloping south toward island)
        {
            "id": "Ramp_Secret_SkyLaunch",
            "zone": "sky_garden",
            "position": [0.0, SKY_Y + 1.5, -5.5],
            "size": [11.0, 3.0, 13.0],
            "launch_velocity": 28.0,
            "direction": [0.0, 0.0, 1.0],
        },
        # West & East ramps up to the y=63m Northern Star Overlook Terrace
        {
            "id": "Ramp_Secret_SkyOverlookWest",
            "zone": "sky_garden",
            "position": [-14.0, SKY_Y + 2.5, -58.5],
            "size": [6.5, 5.0, 13.5],
            "launch_velocity": 15.0,
            "direction": [0.8944, 0.0, -0.4472],
        },
        {
            "id": "Ramp_Secret_SkyOverlookEast",
            "zone": "sky_garden",
            "position": [14.0, SKY_Y + 2.5, -58.5],
            "size": [6.5, 5.0, 13.5],
            "launch_velocity": 15.0,
            "direction": [-0.8944, 0.0, -0.4472],
        },
    ]

    rails = [
        {
            "id": "Rail_Secret_SkyHalo",
            "zone": "sky_garden",
            "points": [
                [24.0, 60.4, -49.0],
                [30.8, 62.6, -35.0],
                [26.5, 64.0, -19.5],
                [14.0, 61.8, -8.5],
            ],
        },
        {
            "id": "Rail_Secret_CavernCrystal",
            "zone": "cavern",
            "points": [
                [-38.0, 2.6, -78.2],
                [-18.0, 3.8, -77.8],
                [0.0, 4.2, -77.6],
                [18.0, 3.8, -77.8],
                [38.0, 2.6, -78.2],
            ],
        },
    ]

    item_spawns = [
        # --- Floating Sky Garden Jackpot, Rainbow Patches, Secret Machine Pad ---
        {
            "id": "PatchSpawn_Secret_SkyGazeboJackpot",
            "zone": "sky_garden",
            "position": [0.0, SKY_DAIS_Y + 1.15, SKY_CZ],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "PatchSpawn_Secret_SkyColonnadeWestBox",
            "zone": "sky_garden",
            "position": [-19.5, SKY_Y + 1.2, -46.0],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "PatchSpawn_Secret_SkyColonnadeEastBox",
            "zone": "sky_garden",
            "position": [19.0, SKY_Y + 1.2, -21.0],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "PatchSpawn_Secret_SkyRareMachinePad",
            "zone": "sky_garden",
            "position": [0.0, SKY_OVERLOOK_Y + 0.55, -62.5],
            "category": "machine_pad",
            "preferred_item": "rare_secret",
        },
        {
            "id": "PatchSpawn_Secret_SkyPatch_01",
            "zone": "sky_garden",
            "position": [-10.5, SKY_COURTYARD_Y + 1.1, -45.5],
            "category": "patch",
            "preferred_item": "all_up",
        },
        {
            "id": "PatchSpawn_Secret_SkyPatch_02",
            "zone": "sky_garden",
            "position": [10.5, SKY_COURTYARD_Y + 1.1, -45.5],
            "category": "patch",
            "preferred_item": "top_speed",
        },
        {
            "id": "PatchSpawn_Secret_SkyPatch_03",
            "zone": "sky_garden",
            "position": [-10.5, SKY_COURTYARD_Y + 1.1, -24.5],
            "category": "patch",
            "preferred_item": "glide",
        },
        {
            "id": "PatchSpawn_Secret_SkyPatch_04",
            "zone": "sky_garden",
            "position": [10.5, SKY_COURTYARD_Y + 1.1, -24.5],
            "category": "patch",
            "preferred_item": "boost",
        },
        {
            "id": "PatchSpawn_Secret_SkyPatch_05_Rail",
            "zone": "sky_garden",
            "position": [30.8, 63.4, -35.0],
            "category": "patch",
            "preferred_item": "all_up",
        },
        {
            "id": "PatchSpawn_Secret_SkyPatch_06_RailApex",
            "zone": "sky_garden",
            "position": [26.5, 64.8, -19.5],
            "category": "patch",
            "preferred_item": "charge",
        },
        {
            "id": "PatchSpawn_Secret_SkyAbility",
            "zone": "sky_garden",
            "position": [-11.5, SKY_Y + 1.2, -14.5],
            "category": "ability",
            "preferred_item": "solar_flare",
        },
        # --- Crystal Cavern Underpass & Recessed Treasure Alcove ---
        {
            "id": "PatchSpawn_Secret_CavernAlcoveJackpot",
            "zone": "cavern",
            "position": [0.0, 1.55, -102.5],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "PatchSpawn_Secret_CavernAlcovePatchWest",
            "zone": "cavern",
            "position": [-5.5, 1.2, -100.5],
            "category": "patch",
            "preferred_item": "boost",
        },
        {
            "id": "PatchSpawn_Secret_CavernAlcovePatchEast",
            "zone": "cavern",
            "position": [5.5, 1.2, -100.5],
            "category": "patch",
            "preferred_item": "offense",
        },
        {
            "id": "PatchSpawn_Secret_CavernAlcoveAbility",
            "zone": "cavern",
            "position": [0.0, 1.2, -97.5],
            "category": "ability",
            "preferred_item": "frost_nova",
        },
        {
            "id": "PatchSpawn_Secret_CavernLanePatchWest",
            "zone": "cavern",
            "position": [-34.5, 1.2, CAVERN_Z],
            "category": "patch",
            "preferred_item": "top_speed",
        },
        {
            "id": "PatchSpawn_Secret_CavernLanePatchEast",
            "zone": "cavern",
            "position": [34.5, 1.2, CAVERN_Z],
            "category": "patch",
            "preferred_item": "charge",
        },
        {
            "id": "PatchSpawn_Secret_CavernRailPatch",
            "zone": "cavern",
            "position": [0.0, 5.0, -77.6],
            "category": "patch",
            "preferred_item": "glide",
        },
    ]

    updrafts = [
        {
            "id": "updraft_sky_garden_launch_ring",
            "zone": "sky_garden",
            "position": [0.0, SKY_Y, 1.5],
            "radius": 7.5,
            "height": 22.0,
            "lift_velocity": 22.0,
        },
        {
            "id": "updraft_sky_garden_ne_approach",
            "zone": "sky_garden",
            "position": [32.0, 38.0, -61.0],
            "radius": 10.0,
            "height": 28.0,
            "lift_velocity": 21.0,
        },
        {
            "id": "updraft_sky_garden_sw_approach",
            "zone": "sky_garden",
            "position": [-32.0, 38.0, -9.0],
            "radius": 10.0,
            "height": 28.0,
            "lift_velocity": 21.0,
        },
    ]

    landmarks = [
        {
            "id": "landmark_sky_garden_pavilion",
            "name": "Golden Star Gazebo Pavilion",
            "zone": "sky_garden",
            "position": [SKY_CX, SKY_DAIS_Y, SKY_CZ],
            "radius": 10.5,
            "description": "Central golden-domed marble pavilion crowning the Floating Sky Garden with a jackpot Solar Strongbox.",
        },
        {
            "id": "landmark_sky_garden_launch_ring",
            "name": "Radiant Sky Launch Ring",
            "zone": "sky_garden",
            "position": [0.0, 65.5, 1.5],
            "radius": 7.0,
            "description": "Double-halo golden sky gate launching gliders southward across the Grand Island.",
        },
        {
            "id": "landmark_sky_garden_overlook",
            "name": "Northern Star Overlook",
            "zone": "sky_garden",
            "position": [0.0, SKY_OVERLOOK_Y, -62.5],
            "radius": 8.5,
            "description": "Elevated marble balcony at y=63m housing a secret rare machine pad.",
        },
        {
            "id": "landmark_cavern_west_portal",
            "name": "Crystal Cavern West Portal",
            "zone": "cavern",
            "position": [CAVERN_X_MIN, 4.5, CAVERN_Z],
            "radius": 11.0,
            "description": "Western stone-and-crystal archway entrance to the subterranean boost corridor.",
        },
        {
            "id": "landmark_cavern_east_portal",
            "name": "Crystal Cavern East Portal",
            "zone": "cavern",
            "position": [CAVERN_X_MAX, 4.5, CAVERN_Z],
            "radius": 11.0,
            "description": "Eastern stone-and-crystal archway entrance bordering the forest and volcano approach.",
        },
        {
            "id": "landmark_cavern_treasure_alcove",
            "name": "Recessed Crystal Treasure Alcove",
            "zone": "cavern",
            "position": [0.0, 1.0, -102.5],
            "radius": 12.0,
            "description": "Secret crystal-lined grotto chamber branching north off the cavern midpoint.",
        },
    ]

    return {
        "biome": "sky_and_cavern",
        "model": "models/biomes/sky_and_cavern.glb",
        "coordinate_system": "gltf_yup_meters",
        "zones": {
            "sky_garden": {
                "center": [SKY_CX, SKY_Y, SKY_CZ],
                "elevation_range": [58.0, 64.0],
                "radius": SKY_RADIUS,
            },
            "cavern": {
                "start": [CAVERN_X_MIN, 0.0, CAVERN_Z],
                "end": [CAVERN_X_MAX, 0.0, CAVERN_Z],
                "elevation_range": [0.0, CAVERN_OUTER_H],
                "width": CAVERN_HALF_W * 2.0,
            },
        },
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": rails,
        "item_spawns": item_spawns,
        "updrafts": updrafts,
        "landmarks": landmarks,
    }


# ---------------------------------------------------------------------------
# Part 1: Floating Sky Garden Geometry
# ---------------------------------------------------------------------------


def sky_rim_radius(angle: float) -> float:
    """Organic scalloped radius within [37.4, 39.6]m (strictly <= 40m)."""
    return 38.4 + 0.85 * math.cos(8.0 * angle) + 0.35 * math.sin(4.0 * angle)


def build_sky_garden_deck(mats: dict[str, bpy.types.Material]) -> None:
    """Build drivable grass-and-marble floating island top deck + courtyard + parapets."""
    bm = bmesh.new()
    mat_list = [
        mats["sky_grass"],       # 0
        mats["sky_marble"],      # 1
        mats["sky_marble_warm"], # 2
        mats["sky_gold"],        # 3
    ]

    segs = 40
    # Radial deck rings from center out to sculpted lip:
    # (radius_scale_or_fixed, y, is_scalloped, mat_of_band_inside_this_ring)
    ring_specs = [
        (16.5, SKY_COURTYARD_Y, False, 1),   # 0: Central marble courtyard
        (20.5, SKY_Y, False, 2),             # 1: Gentle 4m sloped ramp down to y=58.0
        (22.5, SKY_Y + 0.03, False, 0),      # 2: Inner grass collar
        (28.5, SKY_Y + 0.04, False, 1),      # 3: Circular cream-marble promenade
        (36.8, SKY_Y, True, 0),              # 4: Outer emerald meadow
        (38.4, SKY_Y - 0.15, True, 2),       # 5: Marble rim cornice outer edge
        (38.1, SKY_Y - 1.35, True, 2),       # 6: Underside rim soffit
    ]

    v_center_top = bm.verts.new(g2b(SKY_CX, SKY_COURTYARD_Y, SKY_CZ))
    v_center_bot = bm.verts.new(g2b(SKY_CX, SKY_Y - 1.5, SKY_CZ))

    rings: list[list[bmesh.types.BMVert]] = []
    for base_r, y_val, scalloped, _ in ring_specs:
        ring = []
        for i in range(segs):
            ang = 2.0 * math.pi * i / segs
            r = (sky_rim_radius(ang) * (base_r / 38.4)) if scalloped else base_r
            x = SKY_CX + r * math.cos(ang)
            z = SKY_CZ + r * math.sin(ang)
            ring.append(bm.verts.new(g2b(x, y_val, z)))
        rings.append(ring)

    # Center marble fan
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm.faces.new((v_center_top, rings[0][ni], rings[0][i]))
        f.material_index = 1

    # Concentric bands
    for r_idx in range(len(rings) - 1):
        r0, r1 = rings[r_idx], rings[r_idx + 1]
        mat_i = ring_specs[r_idx + 1][3]
        for i in range(segs):
            ni = (i + 1) % segs
            f = bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
            f.material_index = mat_i

    # Bottom cap closing the collider slab cleanly
    last_ring = rings[-1]
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm.faces.new((last_ring[i], last_ring[ni], v_center_bot))
        f.material_index = 2

    # 4 cardinal marble causeways bridging inner courtyard to outer promenade/rim
    for ang_deg, length, r_mid in [
        (0.0, 17.5, 29.0),     # East
        (180.0, 17.5, 29.0),   # West
        (90.0, 18.0, 28.5),    # South (towards Launch Ring)
        (-90.0, 14.0, 27.0),   # North (under Overlook arches)
    ]:
        ang = math.radians(ang_deg)
        cx = SKY_CX + r_mid * math.cos(ang)
        cz = SKY_CZ + r_mid * math.sin(ang)
        # Yaw aligns local +X with radial direction:
        add_box_gltf(
            bm,
            (cx, SKY_Y + 0.03, cz),
            (length, 0.08, 7.2),
            mat_idx=1,
            yaw_rad=-ang,
        )

    # Low sculpted marble balustrade curb segments on non-gateway rim arcs
    # Leaves wide openings at N(-90), NE(-32), E(0), S(+90), SW(+132), W(180)
    balustrade_arcs = [
        (-74.0, -54.0),
        (14.0, 56.0),
        (106.0, 118.0),
        (154.0, 170.0),
        (194.0, 232.0),
    ]
    for a0_deg, a1_deg in balustrade_arcs:
        steps = max(2, int((a1_deg - a0_deg) / 10.0))
        for s in range(steps):
            t0 = math.radians(a0_deg + (a1_deg - a0_deg) * s / steps)
            t1 = math.radians(a0_deg + (a1_deg - a0_deg) * (s + 1) / steps)
            tm = 0.5 * (t0 + t1)
            r = sky_rim_radius(tm) - 1.1
            arc_len = r * (t1 - t0) + 0.15
            px = SKY_CX + r * math.cos(tm)
            pz = SKY_CZ + r * math.sin(tm)
            # Tangent yaw in glTF space
            yaw = -tm + math.pi * 0.5
            add_box_gltf(bm, (px, SKY_Y + 0.36, pz), (arc_len, 0.72, 0.65), mat_idx=1, yaw_rad=yaw)
            add_box_gltf(bm, (px, SKY_Y + 0.76, pz), (arc_len + 0.08, 0.12, 0.78), mat_idx=3, yaw_rad=yaw)

    finalize_mesh("Collider_SkyGarden_Deck", bm, mat_list, smooth=False)


def build_sky_garden_underside(mats: dict[str, bpy.types.Material]) -> None:
    """Build tapered faceted rocky underside, hanging rock fangs, and aether crystal core."""
    bm = bmesh.new()
    mat_list = [
        mats["sky_rock"],       # 0
        mats["sky_rock_dark"],  # 1
        mats["sky_cyan_glow"],  # 2
        mats["sky_gold_glow"],  # 3
    ]

    segs = 28
    strata = [
        (37.6, SKY_Y - 1.2, 0.06, 0),
        (31.5, 53.0, 0.12, 0),
        (22.5, 47.2, 0.16, 1),
        (12.2, 41.0, 0.18, 1),
        (4.2, 35.4, 0.12, 1),
    ]

    rings: list[list[bmesh.types.BMVert]] = []
    for s_idx, (base_r, y_val, wobble, _) in enumerate(strata):
        ring = []
        for i in range(segs):
            ang = 2.0 * math.pi * i / segs
            noise = (
                1.0
                + wobble * math.cos(5.0 * ang + s_idx * 1.1)
                + (wobble * 0.6) * math.sin(9.0 * ang - s_idx * 0.7)
            )
            r = base_r * noise
            dy = 0.65 * math.sin(7.0 * ang + s_idx) if s_idx > 0 else 0.0
            ring.append(
                bm.verts.new(
                    g2b(SKY_CX + r * math.cos(ang), y_val + dy, SKY_CZ + r * math.sin(ang))
                )
            )
        rings.append(ring)

    # Top cap (sealed under the deck)
    v_top = bm.verts.new(g2b(SKY_CX, SKY_Y - 1.2, SKY_CZ))
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm.faces.new((v_top, rings[0][ni], rings[0][i]))
        f.material_index = 0

    for s_idx in range(len(rings) - 1):
        r0, r1 = rings[s_idx], rings[s_idx + 1]
        mat_i = strata[s_idx + 1][3]
        for i in range(segs):
            ni = (i + 1) % segs
            f = bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
            f.material_index = mat_i

    v_tip = bm.verts.new(g2b(SKY_CX, 32.5, SKY_CZ))
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm.faces.new((rings[-1][i], rings[-1][ni], v_tip))
        f.material_index = 1

    # 4 sculpted hanging rock fangs around the underside rim
    for k, (ang_deg, dist, top_y, len_y, rad) in enumerate(
        [
            (35.0, 21.0, 54.0, 12.0, 4.8),
            (125.0, 22.5, 54.5, 11.5, 4.5),
            (215.0, 20.0, 54.0, 13.0, 5.0),
            (305.0, 21.5, 54.2, 11.0, 4.4),
        ]
    ):
        ang = math.radians(ang_deg)
        fx = SKY_CX + dist * math.cos(ang)
        fz = SKY_CZ + dist * math.sin(ang)
        add_frustum_gltf(
            bm, (fx, top_y - len_y, fz), 0.35, rad, len_y, segs=7, mat_idx=k % 2
        )

    # Radiant Aether Core Crystal cluster embedded in the underside spire tip
    add_crystal_shard(bm, (SKY_CX, 35.2, SKY_CZ), (0.0, -1.0, 0.0), 5.2, 1.35, mat_idx=2)
    for i in range(5):
        ang = 2.0 * math.pi * i / 5.0
        axis = (0.45 * math.cos(ang), -0.88, 0.45 * math.sin(ang))
        base = (
            SKY_CX + 1.4 * math.cos(ang),
            35.8,
            SKY_CZ + 1.4 * math.sin(ang),
        )
        add_crystal_shard(bm, base, axis, 3.4, 0.72, mat_idx=3 if i % 2 == 0 else 2)

    finalize_mesh("Visual_SkyGarden_Underside", bm, mat_list, smooth=False)


def build_sky_garden_clouds(mats: dict[str, bpy.types.Material]) -> None:
    """Build fluffy stylized ring clouds drifting around the Floating Sky Garden rim."""
    bm = bmesh.new()
    mat_list = [mats["sky_cloud"]]

    # 14 cloud banks spaced around the rim (with open sightlines at South launch & NE/SW)
    cloud_angles_deg = [
        -118, -94, -68, -46, -12, 16, 40, 62, 116, 146, 174, 200, 224, 248
    ]
    for idx, deg in enumerate(cloud_angles_deg):
        ang = math.radians(deg)
        dist = 37.2 + 2.4 * math.sin(idx * 1.9)
        base_y = 54.4 + 1.4 * math.cos(idx * 1.3)
        cx = SKY_CX + dist * math.cos(ang)
        cz = SKY_CZ + dist * math.sin(ang)
        tx, tz = -math.sin(ang), math.cos(ang)  # tangent vector

        # Central main puff + 2 flanking side puffs + upper crown puff
        puffs = [
            ((0.0, 0.0, 0.0), (4.6, 2.3, 3.8)),
            ((tx * 3.8, -0.35, tz * 3.8), (3.4, 1.85, 2.9)),
            ((-tx * 3.6, -0.25, -tz * 3.6), (3.2, 1.75, 2.8)),
            ((tx * 0.9, 1.25, tz * 0.9), (2.7, 1.65, 2.5)),
        ]
        for (ox, oy, oz), radii in puffs:
            add_ellipsoid_gltf(
                bm,
                (cx + ox, base_y + oy, cz + oz),
                radii,
                u_segs=8,
                v_segs=4,
                mat_idx=0,
            )

    finalize_mesh("Visual_SkyGarden_Clouds", bm, mat_list, smooth=True)


def build_sky_garden_gazebo(mats: dict[str, bpy.types.Material]) -> None:
    """Build the Golden Star Gazebo Pavilion at the heart of the Floating Sky Garden."""
    # --- Collider Dais + 8 Marble/Gold Pillars ---
    bm_col = bmesh.new()
    col_mats = [
        mats["sky_marble"],       # 0
        mats["sky_gold"],         # 1
        mats["sky_marble_warm"],  # 2
        mats["sky_gold_glow"],    # 3
    ]

    # Smooth beveled octagonal dais rising from courtyard y=59.5 to y=60.5
    add_frustum_gltf(
        bm_col,
        (SKY_CX, SKY_COURTYARD_Y, SKY_CZ),
        10.2,
        8.4,
        1.0,
        segs=8,
        mat_idx=0,
        phase=math.pi / 8.0,
    )
    # Inlaid golden octagonal floor ring
    add_frustum_gltf(
        bm_col,
        (SKY_CX, SKY_DAIS_Y, SKY_CZ),
        6.4,
        6.2,
        0.05,
        segs=8,
        mat_idx=1,
        phase=math.pi / 8.0,
    )
    # Central jackpot shrine pedestal
    add_frustum_gltf(
        bm_col,
        (SKY_CX, SKY_DAIS_Y, SKY_CZ),
        2.1,
        1.65,
        0.35,
        segs=8,
        mat_idx=2,
        phase=math.pi / 8.0,
    )
    add_frustum_gltf(
        bm_col,
        (SKY_CX, SKY_DAIS_Y + 0.35, SKY_CZ),
        1.45,
        1.45,
        0.08,
        segs=8,
        mat_idx=3,
        phase=math.pi / 8.0,
    )

    # 8 classical fluted marble & gold columns leaving wide cardinal driving openings
    col_r = 7.4
    col_h = 7.0
    for i in range(8):
        ang = math.radians(22.5 + i * 45.0)
        px = SKY_CX + col_r * math.cos(ang)
        pz = SKY_CZ + col_r * math.sin(ang)
        # Base plinth
        add_frustum_gltf(bm_col, (px, SKY_DAIS_Y, pz), 0.72, 0.56, 0.55, segs=8, mat_idx=1)
        # Marble shaft
        add_frustum_gltf(
            bm_col, (px, SKY_DAIS_Y + 0.55, pz), 0.44, 0.38, col_h - 1.15, segs=10, mat_idx=0
        )
        # Gold capital
        add_frustum_gltf(
            bm_col, (px, SKY_DAIS_Y + col_h - 0.6, pz), 0.42, 0.72, 0.6, segs=8, mat_idx=1
        )

    finalize_mesh("Collider_SkyGarden_GazeboDais", bm_col, col_mats, smooth=False)

    # --- Visual Ornate Golden Cupola Roof & Giant Radiant Star Finial ---
    bm_roof = bmesh.new()
    roof_mats = [
        mats["sky_gold"],       # 0
        mats["sky_marble"],     # 1
        mats["sky_glass"],      # 2
        mats["sky_gold_glow"],  # 3
    ]
    eave_y = SKY_DAIS_Y + col_h  # 67.5m

    # Octagonal golden entablature cornice
    add_frustum_gltf(
        bm_roof,
        (SKY_CX, eave_y - 0.25, SKY_CZ),
        8.2,
        8.7,
        0.65,
        segs=8,
        mat_idx=0,
        phase=math.pi / 8.0,
    )
    add_frustum_gltf(
        bm_roof,
        (SKY_CX, eave_y + 0.4, SKY_CZ),
        8.7,
        8.3,
        0.45,
        segs=8,
        mat_idx=1,
        phase=math.pi / 8.0,
    )

    # Ribbed cupola dome with glowing sky-glass upper tier
    dome_tiers = [
        (8.1, 6.2, 1.35, 0),
        (6.2, 3.7, 1.30, 2),
        (3.7, 1.5, 0.95, 0),
        (1.5, 0.55, 0.65, 3),
    ]
    cur_y = eave_y + 0.85
    for r0, r1, dh, m_i in dome_tiers:
        add_frustum_gltf(
            bm_roof,
            (SKY_CX, cur_y, SKY_CZ),
            r0,
            r1,
            dh,
            segs=8,
            mat_idx=m_i,
            phase=math.pi / 8.0,
        )
        cur_y += dh

    # 8 golden decorative ribs & eave finial spheres
    for i in range(8):
        ang = math.radians(22.5 + i * 45.0)
        ex = SKY_CX + 8.5 * math.cos(ang)
        ez = SKY_CZ + 8.5 * math.sin(ang)
        add_ellipsoid_gltf(bm_roof, (ex, eave_y + 1.05, ez), (0.36, 0.44, 0.36), 8, 5, mat_idx=3)

    # Iconic 5-pointed 3D Golden Star crowning the pavilion (y = 72.6..76.2)
    add_3d_star_gltf(
        bm_roof,
        (SKY_CX, cur_y + 1.75, SKY_CZ),
        outer_r=2.15,
        inner_r=0.92,
        depth=0.58,
        mat_idx=3,
        yaw_rad=0.0,
    )
    # Second crossed star perpendicular so it reads cleanly from all 360 degrees
    add_3d_star_gltf(
        bm_roof,
        (SKY_CX, cur_y + 1.75, SKY_CZ),
        outer_r=2.15,
        inner_r=0.92,
        depth=0.58,
        mat_idx=3,
        yaw_rad=math.pi * 0.5,
    )

    finalize_mesh("Visual_SkyGarden_GazeboRoof", bm_roof, roof_mats, smooth=False)


def build_sky_garden_colonnade(mats: dict[str, bpy.types.Material]) -> None:
    """Build two graceful curved classical marble colonnade arcs framing West and SE."""
    bm = bmesh.new()
    mat_list = [
        mats["sky_marble"],       # 0
        mats["sky_gold"],         # 1
        mats["sky_marble_warm"],  # 2
    ]

    # Arc 1: West / WNW (162..214 deg, r=23.5m); Arc 2: SE (14..56 deg, r=22.5m)
    arcs = [
        (162.0, 214.0, 23.5, 5),
        (14.0, 56.0, 22.5, 4),
    ]
    pillar_h = 5.6

    for a0_deg, a1_deg, radius, count in arcs:
        angles = [
            math.radians(a0_deg + (a1_deg - a0_deg) * i / (count - 1))
            for i in range(count)
        ]
        for ang in angles:
            px = SKY_CX + radius * math.cos(ang)
            pz = SKY_CZ + radius * math.sin(ang)
            add_frustum_gltf(bm, (px, SKY_Y, pz), 0.78, 0.62, 0.55, segs=8, mat_idx=2)
            add_frustum_gltf(
                bm, (px, SKY_Y + 0.55, pz), 0.50, 0.44, pillar_h - 1.1, segs=10, mat_idx=0
            )
            add_frustum_gltf(
                bm, (px, SKY_Y + pillar_h - 0.55, pz), 0.48, 0.78, 0.55, segs=8, mat_idx=1
            )

        # Curved architrave beam segments linking the pillars overhead
        for i in range(count - 1):
            t0, t1 = angles[i], angles[i + 1]
            tm = 0.5 * (t0 + t1)
            chord = 2.0 * radius * math.sin(0.5 * (t1 - t0)) + 0.85
            mx = SKY_CX + radius * math.cos(tm)
            mz = SKY_CZ + radius * math.sin(tm)
            yaw = -tm + math.pi * 0.5
            add_box_gltf(
                bm,
                (mx, SKY_Y + pillar_h + 0.35, mz),
                (chord, 0.70, 1.18),
                mat_idx=0,
                yaw_rad=yaw,
            )
            add_box_gltf(
                bm,
                (mx, SKY_Y + pillar_h + 0.80, mz),
                (chord + 0.12, 0.22, 1.36),
                mat_idx=1,
                yaw_rad=yaw,
            )

    finalize_mesh("Collider_SkyGarden_Colonnade", bm, mat_list, smooth=False)


def build_sky_garden_overlook(mats: dict[str, bpy.types.Material]) -> None:
    """Build the y=63m Northern Star Overlook Terrace + secret rare machine pad."""
    bm = bmesh.new()
    mat_list = [
        mats["sky_marble"],       # 0
        mats["sky_gold"],         # 1
        mats["sky_cyan_glow"],    # 2
        mats["sky_gold_glow"],    # 3
        mats["sky_marble_warm"],  # 4
    ]

    ox, oy, oz = 0.0, SKY_OVERLOOK_Y, -62.5
    deck_r = 8.4

    # Raised marble balcony slab (top at y=63.0m)
    add_frustum_gltf(bm, (ox, oy - 1.1, oz), deck_r - 0.5, deck_r, 1.1, segs=16, mat_idx=0)
    # Gold cornice band
    add_frustum_gltf(bm, (ox, oy - 0.18, oz), deck_r + 0.22, deck_r + 0.22, 0.22, segs=16, mat_idx=1)

    # 4 sturdy marble support piers descending from y=62.0 down to y=58.0 deck
    for deg in (-145.0, -90.0, -35.0, 90.0):
        ang = math.radians(deg)
        px = ox + 5.8 * math.cos(ang)
        pz = oz + 5.8 * math.sin(ang)
        add_frustum_gltf(bm, (px, SKY_Y, pz), 1.05, 0.85, oy - SKY_Y - 1.0, segs=8, mat_idx=4)

    # Secret Rare Machine Pad inlaid at the center of the overlook
    add_frustum_gltf(bm, (ox, oy, oz), 3.9, 3.6, 0.20, segs=16, mat_idx=1)
    add_frustum_gltf(bm, (ox, oy + 0.20, oz), 2.95, 2.95, 0.08, segs=16, mat_idx=2)
    add_frustum_gltf(bm, (ox, oy + 0.28, oz), 1.45, 1.45, 0.05, segs=8, mat_idx=3)

    # Twin golden star obelisks flanking the overlook rear edge
    for sx in (-5.6, 5.6):
        bx, bz = ox + sx, oz - 4.6
        add_frustum_gltf(bm, (bx, oy, bz), 0.72, 0.42, 3.8, segs=4, mat_idx=0, phase=math.pi / 4.0)
        add_frustum_gltf(bm, (bx, oy + 3.8, bz), 0.44, 0.02, 1.1, segs=4, mat_idx=3, phase=math.pi / 4.0)

    finalize_mesh("Collider_SkyGarden_Overlook", bm, mat_list, smooth=False)


def build_sky_launch_ring(mats: dict[str, bpy.types.Material]) -> None:
    """Build the Radiant Sky Launch Ring framing the southern launch ramp."""
    bm = bmesh.new()
    mat_list = [
        mats["sky_gold"],       # 0
        mats["sky_gold_glow"],  # 1
        mats["sky_cyan_glow"],  # 2
        mats["sky_marble"],     # 3
    ]

    cx, cy, cz = 0.0, 65.5, 1.5
    # Outer golden ring + inner luminous cyan ring (axis pointing slightly up-south)
    ring_axis = (0.0, 0.14, 0.99)
    add_torus_ring_gltf(bm, (cx, cy, cz), 5.6, 0.44, ring_axis, major_segs=28, minor_segs=8, mat_idx=0)
    add_torus_ring_gltf(bm, (cx, cy, cz), 4.85, 0.20, ring_axis, major_segs=28, minor_segs=6, mat_idx=2)

    # Two sculpted marble-and-gold launch stanchions anchoring the ring to the rim
    for sx in (-5.4, 5.4):
        add_frustum_gltf(bm, (sx, SKY_Y, cz - 1.4), 0.95, 0.58, 5.6, segs=8, mat_idx=3)
        add_frustum_gltf(bm, (sx, SKY_Y + 5.6, cz - 1.4), 0.65, 0.65, 0.45, segs=8, mat_idx=1)

    # 8 radial golden diamond fins + crown star around the launch halo
    for i in range(8):
        ang = 2.0 * math.pi * i / 8.0
        px = cx + 6.55 * math.cos(ang)
        py = cy + 6.55 * math.sin(ang)
        add_crystal_shard(
            bm,
            (px - 0.45 * math.cos(ang), py - 0.45 * math.sin(ang), cz),
            (math.cos(ang), math.sin(ang), 0.0),
            1.45,
            0.34,
            mat_idx=1 if i % 2 == 0 else 2,
            sides=4,
        )

    add_3d_star_gltf(bm, (cx, cy + 7.2, cz), outer_r=1.35, inner_r=0.58, depth=0.35, mat_idx=1)

    finalize_mesh("Visual_SkyGarden_LaunchRing", bm, mat_list, smooth=True)


def build_sky_garden_flora(mats: dict[str, bpy.types.Material]) -> None:
    """Build reflection pools, manicured hedges, star-blossom trees, and pathway lanterns."""
    bm = bmesh.new()
    mat_list = [
        mats["sky_water"],        # 0
        mats["sky_marble"],       # 1
        mats["sky_grass_hedge"],  # 2
        mats["sky_trunk"],        # 3
        mats["sky_blossom"],      # 4
        mats["sky_gold_glow"],    # 5
        mats["sky_gold"],         # 6
    ]

    # 2 turquoise reflection pools flanking the gazebo on the central courtyard
    for sx in (-13.2, 13.2):
        add_frustum_gltf(bm, (sx, SKY_COURTYARD_Y, SKY_CZ), 3.4, 3.4, 0.14, segs=14, mat_idx=1)
        add_frustum_gltf(bm, (sx, SKY_COURTYARD_Y + 0.08, SKY_CZ), 2.95, 2.95, 0.08, segs=14, mat_idx=0)

    # 8 stylized pastel star-blossom garden trees along the outer meadow (clear of lanes)
    tree_coords = [
        (-28.5, -52.0),
        (-31.5, -35.0),
        (-27.0, -17.0),
        (-16.5, -10.0),
        (16.5, -10.0),
        (29.0, -54.0),
        (-24.0, -60.0),
        (24.0, -60.0),
    ]
    for idx, (tx, tz) in enumerate(tree_coords):
        h = 3.2 + (idx % 3) * 0.45
        add_frustum_gltf(bm, (tx, SKY_Y, tz), 0.36, 0.22, h, segs=6, mat_idx=3)
        add_ellipsoid_gltf(bm, (tx, SKY_Y + h + 0.9, tz), (1.95, 1.45, 1.95), 8, 5, mat_idx=4 if idx % 2 == 0 else 2)
        add_ellipsoid_gltf(bm, (tx + 0.85, SKY_Y + h + 0.35, tz - 0.5), (1.25, 1.0, 1.25), 7, 4, mat_idx=2)

    # 8 golden garden lantern bollards marking the NE, SW, E, W glide gateways
    lantern_coords = [
        (26.5, -54.5),
        (33.5, -45.0),
        (-26.5, -15.5),
        (-33.5, -25.0),
        (-6.2, -11.5),
        (6.2, -11.5),
        (-6.2, -52.5),
        (6.2, -52.5),
    ]
    for lx, lz in lantern_coords:
        add_frustum_gltf(bm, (lx, SKY_Y, lz), 0.34, 0.22, 1.85, segs=6, mat_idx=6)
        add_ellipsoid_gltf(bm, (lx, SKY_Y + 2.15, lz), (0.38, 0.46, 0.38), 7, 4, mat_idx=5)

    finalize_mesh("Visual_SkyGarden_Flora", bm, mat_list, smooth=True)


# ---------------------------------------------------------------------------
# Part 2: Crystal Cavern Underpass Geometry
# ---------------------------------------------------------------------------


def cavern_arch_profile(t: float, outer: bool) -> tuple[float, float]:
    """Return (z_offset_from_center, y) along the vaulted tunnel arch for t in [0, 1].

    t = 0.0 -> North base (z = -half_w, y = 0)
    t = 0.5 -> Vault crown (z = 0, y = inner_h or outer_h)
    t = 1.0 -> South base (z = +half_w, y = 0)
    Strictly keeps outer crown <= 11.0m and floor at y = 0.0m.
    """
    hw = (CAVERN_HALF_W + 1.55) if outer else (CAVERN_HALF_W + 0.2)
    wall_h = CAVERN_WALL_H + (0.35 if outer else 0.0)
    crown_h = CAVERN_OUTER_H if outer else CAVERN_INNER_H

    if t <= 0.16:
        u = t / 0.16
        return (-hw, wall_h * u)
    if t >= 0.84:
        u = (1.0 - t) / 0.16
        return (hw, wall_h * u)

    # Smooth elliptical arch from North shoulder to South shoulder
    u = (t - 0.16) / 0.68  # 0..1
    ang = math.pi * (1.0 - u)  # pi -> 0
    z_off = hw * math.cos(ang)
    y = wall_h + (crown_h - wall_h) * math.sin(ang)
    return (z_off, y)


def build_cavern_floor(mats: dict[str, bpy.types.Material]) -> None:
    """Build smooth drivable stone cavern roadbed, entry aprons, and alcove floor/dais."""
    bm = bmesh.new()
    mat_list = [
        mats["cavern_floor"],      # 0
        mats["crystal_cyan"],      # 1
        mats["cavern_stone_rib"],  # 2
        mats["crystal_amethyst"],  # 3
    ]

    # Main 120m tunnel slab (y=0.05m top, -0.35m underside)
    add_box_gltf(
        bm,
        (0.0, CAVERN_FLOOR_Y - 0.20, CAVERN_Z),
        (CAVERN_X_MAX - CAVERN_X_MIN, 0.40, CAVERN_HALF_W * 2.0 + 0.8),
        mat_idx=0,
    )

    # Smooth beveled entry aprons at West (-64..-60) and East (+60..+64)
    apron_hw = CAVERN_HALF_W + 0.4
    for sign in (-1.0, 1.0):
        x_in = sign * 60.0
        x_out = sign * 64.0
        v0 = bm.verts.new(g2b(x_in, CAVERN_FLOOR_Y, CAVERN_Z - apron_hw))
        v1 = bm.verts.new(g2b(x_in, CAVERN_FLOOR_Y, CAVERN_Z + apron_hw))
        v2 = bm.verts.new(g2b(x_out, 0.0, CAVERN_Z + apron_hw))
        v3 = bm.verts.new(g2b(x_out, 0.0, CAVERN_Z - apron_hw))
        v0b = bm.verts.new(g2b(x_in, -0.35, CAVERN_Z - apron_hw))
        v1b = bm.verts.new(g2b(x_in, -0.35, CAVERN_Z + apron_hw))
        v2b = bm.verts.new(g2b(x_out, -0.35, CAVERN_Z + apron_hw))
        v3b = bm.verts.new(g2b(x_out, -0.35, CAVERN_Z - apron_hw))
        faces = [
            (v0, v1, v2, v3),
            (v3b, v2b, v1b, v0b),
            (v0, v3, v3b, v0b),
            (v1, v1b, v2b, v2),
            (v3, v2, v2b, v3b),
        ]
        for quad in faces:
            f = bm.faces.new(quad)
            f.material_index = 0

    # Glowing inlaid cyan guide strips framing the tunnel roadway
    for dz in (-7.4, 7.4):
        # Skip the alcove doorway on the north side
        if dz < 0:
            add_box_gltf(bm, (-36.0, CAVERN_FLOOR_Y + 0.01, CAVERN_Z + dz), (46.0, 0.03, 0.35), mat_idx=1)
            add_box_gltf(bm, (36.0, CAVERN_FLOOR_Y + 0.01, CAVERN_Z + dz), (46.0, 0.03, 0.35), mat_idx=1)
        else:
            add_box_gltf(bm, (0.0, CAVERN_FLOOR_Y + 0.01, CAVERN_Z + dz), (118.0, 0.03, 0.35), mat_idx=1)

    # Recessed crystal treasure alcove floor slab (x=-12.8..+12.8, z=-107.2..-94.0)
    add_box_gltf(
        bm,
        (0.0, CAVERN_FLOOR_Y - 0.20, -100.6),
        (ALCOVE_HALF_X * 2.0 + 1.6, 0.40, 13.6),
        mat_idx=0,
    )

    # Low beveled hexagonal crystal treasure dais inside the alcove
    add_frustum_gltf(bm, (0.0, CAVERN_FLOOR_Y, -102.5), 4.4, 3.6, 0.48, segs=6, mat_idx=2)
    add_frustum_gltf(bm, (0.0, CAVERN_FLOOR_Y + 0.48, -102.5), 2.7, 2.7, 0.06, segs=6, mat_idx=3)

    finalize_mesh("Collider_Cavern_Floor", bm, mat_list, smooth=False)


def add_extruded_arch_shell(
    bm: bmesh.types.BMesh,
    x_stops: list[float],
    t_samples: list[float],
    mat_inner: int,
    mat_outer: int,
    *,
    rock_wobble: float = 0.28,
    cap_north_base: bool = True,
    cap_south_base: bool = True,
) -> None:
    """Extrude a thick closed vaulted stone arch shell along X."""
    n_t = len(t_samples)
    inner_rings: list[list[bmesh.types.BMVert]] = []
    outer_rings: list[list[bmesh.types.BMVert]] = []

    for x_i, x in enumerate(x_stops):
        in_ring = []
        out_ring = []
        is_end = (x_i == 0) or (x_i == len(x_stops) - 1)
        for t_i, t in enumerate(t_samples):
            zi, yi = cavern_arch_profile(t, outer=False)
            zo, yo = cavern_arch_profile(t, outer=True)
            # Subtle organic rock roughness in the interior & exterior (zero at exact portals/floor)
            w = 0.0 if (is_end or t in (0.0, 1.0)) else rock_wobble
            n_in = w * 0.55 * math.sin(x * 0.19 + t * 11.0)
            n_out = w * math.cos(x * 0.13 - t * 9.0)
            yo_clamped = min(CAVERN_OUTER_H, max(0.0, yo + n_out * 0.5))
            in_ring.append(bm.verts.new(g2b(x, max(0.0, yi + n_in * 0.35), CAVERN_Z + zi + n_in * 0.45)))
            out_ring.append(bm.verts.new(g2b(x, yo_clamped, CAVERN_Z + zo + n_out * 0.5)))
        inner_rings.append(in_ring)
        outer_rings.append(out_ring)

    # Longitudinal walls (inner & outer)
    for x_i in range(len(x_stops) - 1):
        in0, in1 = inner_rings[x_i], inner_rings[x_i + 1]
        out0, out1 = outer_rings[x_i], outer_rings[x_i + 1]
        for t_i in range(n_t - 1):
            f_in = bm.faces.new((in0[t_i], in0[t_i + 1], in1[t_i + 1], in1[t_i]))
            f_in.material_index = mat_inner
            f_out = bm.faces.new((out0[t_i], out1[t_i], out1[t_i + 1], out0[t_i + 1]))
            f_out.material_index = mat_outer

        # Close North and South base feet along floor
        if cap_north_base:
            f_nb = bm.faces.new((in0[0], in1[0], out1[0], out0[0]))
            f_nb.material_index = mat_outer
        if cap_south_base:
            f_sb = bm.faces.new((in0[-1], out0[-1], out1[-1], in1[-1]))
            f_sb.material_index = mat_outer

    # End face rims (West x_stops[0] and East x_stops[-1])
    for t_i in range(n_t - 1):
        f_w = bm.faces.new(
            (inner_rings[0][t_i], outer_rings[0][t_i], outer_rings[0][t_i + 1], inner_rings[0][t_i + 1])
        )
        f_w.material_index = mat_outer
        f_e = bm.faces.new(
            (inner_rings[-1][t_i], inner_rings[-1][t_i + 1], outer_rings[-1][t_i + 1], outer_rings[-1][t_i])
        )
        f_e.material_index = mat_outer


def build_cavern_vault(mats: dict[str, bpy.types.Material]) -> None:
    """Build the vaulted stone tunnel shell (open on north center for alcove) + 7 rib arches."""
    bm = bmesh.new()
    mat_list = [
        mats["cavern_stone"],      # 0
        mats["cavern_stone_dark"], # 1
        mats["cavern_stone_rib"],  # 2
    ]

    full_t = [0.0, 0.08, 0.16, 0.25, 0.34, 0.42, 0.50, 0.58, 0.66, 0.75, 0.84, 0.92, 1.0]
    # Center section skips lower north wall (t < 0.34) so the alcove entrance is completely open!
    open_north_t = [0.34, 0.42, 0.50, 0.58, 0.66, 0.75, 0.84, 0.92, 1.0]

    # West segment: -60 to -12
    add_extruded_arch_shell(
        bm, [-60.0, -48.0, -36.0, -24.0, -12.0], full_t, mat_inner=0, mat_outer=1
    )
    # Center junction: -12 to +12 (north wall open into recessed treasure alcove)
    add_extruded_arch_shell(
        bm,
        [-12.0, -6.0, 0.0, 6.0, 12.0],
        open_north_t,
        mat_inner=0,
        mat_outer=1,
        cap_north_base=True,
        cap_south_base=True,
    )
    # East segment: +12 to +60
    add_extruded_arch_shell(
        bm, [12.0, 24.0, 36.0, 48.0, 60.0], full_t, mat_inner=0, mat_outer=1
    )

    # Sculpted interior/exterior stone rib arches every 20m for speed-sense
    for rx in (-60.0, -40.0, -20.0, 0.0, 20.0, 40.0, 60.0):
        t_list = open_north_t if abs(rx) < 11.5 else full_t
        rib_half = 0.85
        n_t = len(t_list)
        r_in0, r_in1, r_out0, r_out1 = [], [], [], []
        for t in t_list:
            zi, yi = cavern_arch_profile(t, outer=False)
            zo, yo = cavern_arch_profile(t, outer=True)
            # Slightly proud of the inner wall for bold sculpted relief
            scale_in = 0.955
            zi_p = zi * scale_in
            yi_p = max(0.0, yi - (0.35 if 0.16 < t < 0.84 else 0.0))
            yo_p = min(CAVERN_OUTER_H, yo)
            r_in0.append(bm.verts.new(g2b(rx - rib_half, yi_p, CAVERN_Z + zi_p)))
            r_in1.append(bm.verts.new(g2b(rx + rib_half, yi_p, CAVERN_Z + zi_p)))
            r_out0.append(bm.verts.new(g2b(rx - rib_half, yo_p, CAVERN_Z + zo)))
            r_out1.append(bm.verts.new(g2b(rx + rib_half, yo_p, CAVERN_Z + zo)))
        for i in range(n_t - 1):
            for quad in [
                (r_in0[i], r_in0[i + 1], r_in1[i + 1], r_in1[i]),
                (r_out0[i], r_out1[i], r_out1[i + 1], r_out0[i + 1]),
                (r_in0[i], r_out0[i], r_out0[i + 1], r_in0[i + 1]),
                (r_in1[i], r_in1[i + 1], r_out1[i + 1], r_out1[i]),
            ]:
                f = bm.faces.new(quad)
                f.material_index = 2

    finalize_mesh("Collider_Cavern_Vault", bm, mat_list, smooth=False)


def build_cavern_alcove(mats: dict[str, bpy.types.Material]) -> None:
    """Build the recessed domed crystal treasure alcove branching north at x = -12..+12."""
    bm = bmesh.new()
    mat_list = [
        mats["cavern_stone"],      # 0
        mats["cavern_stone_dark"], # 1
        mats["cavern_stone_rib"],  # 2
    ]

    # Semi-circular domed cavern shell centered at (0, 0, -94.2), radius 12.0m inner / 13.5m outer
    center_z = CAVERN_Z - CAVERN_HALF_W - 0.2  # -94.2
    in_r = ALCOVE_HALF_X
    out_r = ALCOVE_HALF_X + 1.5
    az_segs = 12  # across the semicircle (East -> North -> West)

    # Vertical levels matching the tunnel opening shoulder (~7.6m) & domed peak (8.6m inner / 9.8m outer)
    elev_inner = [
        (0.0, 1.00),
        (3.2, 1.00),
        (5.6, 0.86),
        (7.4, 0.56),
        (8.4, 0.22),
    ]
    elev_outer = [
        (0.0, 1.00),
        (3.5, 1.00),
        (6.4, 0.88),
        (8.4, 0.58),
        (9.7, 0.24),
    ]

    in_rings: list[list[bmesh.types.BMVert]] = []
    out_rings: list[list[bmesh.types.BMVert]] = []
    for k in range(len(elev_inner)):
        yi, si = elev_inner[k]
        yo, so = elev_outer[k]
        ri_ring = []
        ro_ring = []
        for j in range(az_segs + 1):
            # Angle from 0 (East, +X) through pi/2 (North, -Z) to pi (West, -X)
            ang = math.pi * j / az_segs
            ca, sa = math.cos(ang), math.sin(ang)
            ri_ring.append(bm.verts.new(g2b(in_r * si * ca, yi, center_z - in_r * si * sa)))
            ro_ring.append(bm.verts.new(g2b(out_r * so * ca, yo, center_z - out_r * so * sa)))
        in_rings.append(ri_ring)
        out_rings.append(ro_ring)

    # Side walls & curved dome bands
    for k in range(len(elev_inner) - 1):
        for j in range(az_segs):
            f_in = bm.faces.new(
                (in_rings[k][j], in_rings[k + 1][j], in_rings[k + 1][j + 1], in_rings[k][j + 1])
            )
            f_in.material_index = 0
            f_out = bm.faces.new(
                (out_rings[k][j], out_rings[k][j + 1], out_rings[k + 1][j + 1], out_rings[k + 1][j])
            )
            f_out.material_index = 1

    # Crown caps (inner ceiling and outer roof)
    v_in_crown = bm.verts.new(g2b(0.0, 8.75, center_z - 1.5))
    v_out_crown = bm.verts.new(g2b(0.0, 10.1, center_z - 1.5))
    for j in range(az_segs):
        f_ic = bm.faces.new((in_rings[-1][j], v_in_crown, in_rings[-1][j + 1]))
        f_ic.material_index = 0
        f_oc = bm.faces.new((out_rings[-1][j], out_rings[-1][j + 1], v_out_crown))
        f_oc.material_index = 1

    # Close the front archway lip where the alcove joins the main tunnel
    for k in range(len(elev_inner) - 1):
        # East edge (j = 0)
        f_e = bm.faces.new((in_rings[k][0], out_rings[k][0], out_rings[k + 1][0], in_rings[k + 1][0]))
        f_e.material_index = 2
        # West edge (j = az_segs)
        f_w = bm.faces.new(
            (in_rings[k][-1], in_rings[k + 1][-1], out_rings[k + 1][-1], out_rings[k][-1])
        )
        f_w.material_index = 2

    # Sculpted entrance framing pillars at (-11.6, -94.2) and (+11.6, -94.2)
    for sx in (-11.6, 11.6):
        add_box_gltf(bm, (sx, 3.6, center_z + 0.3), (1.3, 7.2, 1.5), mat_idx=2)

    finalize_mesh("Collider_Cavern_Alcove", bm, mat_list, smooth=False)


def build_cavern_portals(mats: dict[str, bpy.types.Material]) -> None:
    """Build grand carved stone portal facades at West (-60) and East (+60) entrances."""
    bm = bmesh.new()
    mat_list = [
        mats["cavern_stone_rib"],  # 0
        mats["cavern_stone_dark"], # 1
        mats["crystal_cyan"],      # 2
        mats["crystal_amethyst"],  # 3
        mats["crystal_emerald"],   # 4
    ]

    for sign in (-1.0, 1.0):
        px = sign * 60.4
        # Twin monumental stepped portal buttress pylons
        for dz in (-10.8, 10.8):
            add_box_gltf(bm, (px, 2.2, CAVERN_Z + dz), (2.8, 4.4, 2.6), mat_idx=0)
            add_box_gltf(bm, (px, 5.2, CAVERN_Z + dz * 0.94), (2.2, 1.8, 2.0), mat_idx=1)
            # Glowing portal beacon crystal atop each pylon
            add_crystal_shard(
                bm,
                (px, 6.0, CAVERN_Z + dz * 0.94),
                (sign * 0.18, 0.96, (0.2 if dz > 0 else -0.2)),
                2.8,
                0.62,
                mat_idx=2 if sign < 0 else 4,
            )

        # Crown keystone monolith at y = 9.4..10.95m (strictly within y=0..11m)
        add_box_gltf(bm, (px + sign * 0.25, 10.0, CAVERN_Z), (2.2, 1.7, 3.6), mat_idx=0)
        # Triple crystalline keystone crest
        add_crystal_shard(bm, (px + sign * 0.9, 9.6, CAVERN_Z), (sign * 0.86, 0.50, 0.0), 1.9, 0.42, mat_idx=2)
        add_crystal_shard(bm, (px + sign * 0.8, 9.4, CAVERN_Z - 1.2), (sign * 0.72, 0.42, -0.55), 1.7, 0.34, mat_idx=3)
        add_crystal_shard(bm, (px + sign * 0.8, 9.4, CAVERN_Z + 1.2), (sign * 0.72, 0.42, 0.55), 1.7, 0.34, mat_idx=4)

    finalize_mesh("Visual_Cavern_Portals", bm, mat_list, smooth=False)


def build_cavern_crystals(mats: dict[str, bpy.types.Material]) -> None:
    """Populate glowing cyan, amethyst, and emerald crystal clusters along the tunnel & alcove."""
    bm = bmesh.new()
    mat_list = [
        mats["crystal_cyan"],      # 0
        mats["crystal_amethyst"],  # 1
        mats["crystal_emerald"],   # 2
    ]

    def add_cluster(
        base: tuple[float, float, float],
        main_dir: tuple[float, float, float],
        mat_i: int,
        scale: float = 1.0,
        seed: int = 0,
    ) -> None:
        mv = Vector(main_dir).normalized()
        ref = Vector((0.0, 1.0, 0.0)) if abs(mv.y) < 0.9 else Vector((1.0, 0.0, 0.0))
        u = mv.cross(ref).normalized()
        v = mv.cross(u).normalized()

        # Central tall spire + 3 splayed satellite shards
        add_crystal_shard(bm, base, tuple(mv), 2.9 * scale, 0.46 * scale, mat_i)
        for k in range(3):
            ang = seed * 1.3 + 2.0 * math.pi * k / 3.0
            tilt = 0.46 + 0.12 * (k % 2)
            d = (mv + (u * math.cos(ang) + v * math.sin(ang)) * tilt).normalized()
            off = (u * math.cos(ang) + v * math.sin(ang)) * (0.35 * scale)
            pos = (base[0] + off.x, base[1] + off.y, base[2] + off.z)
            add_crystal_shard(
                bm,
                pos,
                tuple(d),
                (1.75 + 0.35 * (k % 2)) * scale,
                (0.30 + 0.05 * (k % 2)) * scale,
                mat_i,
            )

    # Sidewall crystal clusters along tunnel (keep central 15.2m driving lane clear!)
    wall_xs = [-52.0, -38.0, -24.0, -14.5, 14.5, 24.0, 38.0, 52.0]
    for idx, cx in enumerate(wall_xs):
        # North wall cluster (z = -93.9)
        add_cluster(
            (cx, 0.65, CAVERN_Z - 8.9),
            (0.12 * math.sin(idx), 0.72, 0.68),
            mat_i=idx % 3,
            scale=0.95 + 0.15 * (idx % 2),
            seed=idx,
        )
        # South wall cluster (z = -76.1)
        add_cluster(
            (cx, 0.65, CAVERN_Z + 8.9),
            (-0.12 * math.cos(idx), 0.72, -0.68),
            mat_i=(idx + 1) % 3,
            scale=0.90 + 0.15 * ((idx + 1) % 2),
            seed=idx + 10,
        )

    # Extra south wall cluster opposite the alcove opening (x = 0)
    add_cluster(
        (0.0, 0.70, CAVERN_Z + 8.9),
        (0.0, 0.74, -0.66),
        mat_i=1,
        scale=1.15,
        seed=42,
    )

    # Overhead hanging crystal stalactites along vault ribs (y = 8.4..9.5m, high above racers!)
    for idx, cx in enumerate([-46.0, -30.0, -10.0, 10.0, 30.0, 46.0]):
        add_crystal_shard(bm, (cx, 9.5, CAVERN_Z - 1.6), (0.08, -0.96, 0.24), 2.1, 0.36, idx % 3)
        add_crystal_shard(bm, (cx + 1.1, 9.5, CAVERN_Z + 1.6), (-0.08, -0.96, -0.24), 1.9, 0.34, (idx + 2) % 3)

    # Recessed Crystal Treasure Alcove cathedral formations framing the jackpot solar_box!
    alcove_clusters = [
        ((-10.5, 0.65, -95.2), (0.55, 0.78, 0.22), 1, 1.25, 1),   # West entrance amethyst arch
        ((10.5, 0.65, -95.2), (-0.55, 0.78, 0.22), 2, 1.25, 2),   # East entrance emerald arch
        ((-9.2, 0.65, -101.8), (0.65, 0.68, 0.34), 0, 1.15, 3),   # West alcove wall cyan
        ((9.2, 0.65, -101.8), (-0.65, 0.68, 0.34), 0, 1.15, 4),   # East alcove wall cyan
        ((-5.2, 0.65, -105.6), (0.30, 0.75, 0.58), 2, 1.30, 5),   # Back-left emerald spire
        ((5.2, 0.65, -105.6), (-0.30, 0.75, 0.58), 1, 1.30, 6),   # Back-right amethyst spire
        ((0.0, 0.75, -106.2), (0.0, 0.80, 0.60), 0, 1.50, 7),     # Grand central cyan throne crystal
    ]
    for base, mdir, mi, sc, sd in alcove_clusters:
        add_cluster(base, mdir, mi, sc, sd)

    finalize_mesh("Visual_Cavern_Crystals", bm, mat_list, smooth=False)


# ---------------------------------------------------------------------------
# Part 3: Shared Gameplay Nodes (BoostPads, Ramps, Rails, PatchSpawns)
# ---------------------------------------------------------------------------


def build_boost_pad_nodes(
    manifest: dict[str, Any], mats: dict[str, bpy.types.Material]
) -> None:
    mat_list = [mats["boost_frame"], mats["boost_glow"], mats["sky_cyan_glow"]]

    for pad in manifest["boost_pads"]:
        bm = bmesh.new()
        sx, sy, sz = pad["size"]
        dx, _, dz = pad["direction"]
        # Local pad geometry centered at origin (object placed at pad["position"])
        # Determine yaw so chevrons point along direction (dx, dz)
        yaw = math.atan2(dx, dz)
        # Base frame
        add_box_gltf(bm, (0.0, -sy * 0.15, 0.0), (sx, sy * 0.7, sz), mat_idx=0)
        # Glowing pad core strip
        add_box_gltf(bm, (0.0, sy * 0.25, 0.0), (sx * 0.82, sy * 0.38, sz * 0.82), mat_idx=1)
        # 2 bright cyan chevron accents
        long_axis_x = abs(dx) > abs(dz)
        if long_axis_x:
            for ox in (-sx * 0.22, sx * 0.22):
                add_box_gltf(bm, (ox, sy * 0.48, 0.0), (sx * 0.14, sy * 0.20, sz * 0.64), mat_idx=2)
        else:
            for oz in (-sz * 0.22, sz * 0.22):
                add_box_gltf(bm, (0.0, sy * 0.48, oz), (sx * 0.64, sy * 0.20, sz * 0.14), mat_idx=2)

        finalize_mesh(
            pad["id"],
            bm,
            mat_list,
            location=tuple(pad["position"]),
            smooth=False,
            extras={
                "zone": pad["zone"],
                "impulse": float(pad["impulse"]),
                "size": [float(v) for v in pad["size"]],
                "direction": [float(v) for v in pad["direction"]],
                "yaw_rad": round(yaw, 4),
            },
        )


def build_ramp_nodes(
    manifest: dict[str, Any], mats: dict[str, bpy.types.Material]
) -> None:
    mat_list = [mats["ramp_body"], mats["ramp_trim"], mats["sky_cyan_glow"]]

    for ramp in manifest["ramps"]:
        bm = bmesh.new()
        sx, sy, sz = ramp["size"]
        dx, _, dz = ramp["direction"]
        # Yaw rotates local +Z to align with (dx, dz)
        yaw = math.atan2(dx, dz)
        c, s = math.cos(yaw), math.sin(yaw)

        def loc_to_b(lx: float, ly: float, lz: float) -> Vector:
            rx = lx * c + lz * s
            rz = -lx * s + lz * c
            return g2b(rx, ly, rz)

        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        # Wedge ramp: low entrance at local -Z (y = -hy), high exit at local +Z (y = +hy)
        v_fl = bm.verts.new(loc_to_b(-hx, -hy, -hz))
        v_fr = bm.verts.new(loc_to_b(hx, -hy, -hz))
        v_bl = bm.verts.new(loc_to_b(-hx, -hy, hz))
        v_br = bm.verts.new(loc_to_b(hx, -hy, hz))
        v_tl = bm.verts.new(loc_to_b(-hx, hy, hz))
        v_tr = bm.verts.new(loc_to_b(hx, hy, hz))

        # Bottom, back wall, sloped top deck, left & right triangular sides
        for verts, mi in [
            ((v_fl, v_fr, v_br, v_bl), 0),
            ((v_bl, v_br, v_tr, v_tl), 0),
            ((v_fl, v_tl, v_tr, v_fr), 0),
            ((v_fl, v_bl, v_tl), 1),
            ((v_fr, v_tr, v_br), 1),
        ]:
            f = bm.faces.new(verts)
            f.material_index = mi

        # Glowing side guide rails along the ramp slope
        for side_sign in (-1.0, 1.0):
            x_edge = side_sign * (hx - 0.35)
            p0 = loc_to_b(x_edge, -hy + 0.08, -hz + 0.2)
            p1 = loc_to_b(x_edge, hy + 0.08, hz - 0.1)
            # Thin glowing strip quad along top surface
            w = 0.28
            q0 = bm.verts.new(loc_to_b(x_edge - w, -hy + 0.08, -hz + 0.2))
            q1 = bm.verts.new(loc_to_b(x_edge + w, -hy + 0.08, -hz + 0.2))
            q2 = bm.verts.new(loc_to_b(x_edge + w, hy + 0.08, hz - 0.1))
            q3 = bm.verts.new(loc_to_b(x_edge - w, hy + 0.08, hz - 0.1))
            f = bm.faces.new((q0, q3, q2, q1))
            f.material_index = 2
            _ = (p0, p1)

        finalize_mesh(
            ramp["id"],
            bm,
            mat_list,
            location=tuple(ramp["position"]),
            smooth=False,
            extras={
                "zone": ramp["zone"],
                "launch_velocity": float(ramp["launch_velocity"]),
                "size": [float(v) for v in ramp["size"]],
                "direction": [float(v) for v in ramp["direction"]],
            },
        )


def build_rail_nodes(
    manifest: dict[str, Any], mats: dict[str, bpy.types.Material]
) -> None:
    mat_list = [mats["rail_glow"], mats["rail_pillar"]]

    for rail in manifest["rails"]:
        bm = bmesh.new()
        pts = [tuple(p) for p in rail["points"]]
        if rail["zone"] == "sky_garden":
            ground_fn = lambda _x, _z: SKY_Y
        else:
            ground_fn = lambda _x, _z: CAVERN_FLOOR_Y

        add_rail_tube_and_pillars(
            bm,
            pts,
            ground_fn,
            radius=0.34,
            radial_segs=8,
            mat_rail=0,
            mat_pillar=1,
        )
        finalize_mesh(
            rail["id"],
            bm,
            mat_list,
            smooth=True,
            extras={
                "zone": rail["zone"],
                "rail_id": rail["id"],
                "point_count": len(pts),
            },
        )


def build_patch_spawn_nodes(manifest: dict[str, Any]) -> None:
    for item in manifest["item_spawns"]:
        add_empty_node(
            item["id"],
            tuple(item["position"]),
            extras={
                "zone": item["zone"],
                "category": item["category"],
                "preferred_item": item.get("preferred_item", ""),
            },
        )


# ---------------------------------------------------------------------------
# Export & Verification
# ---------------------------------------------------------------------------


def export_scene(output_glb: Path) -> None:
    output_glb.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_glb),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_texcoords=False,
        export_normals=True,
        export_materials="EXPORT",
        export_extras=True,
        export_draco_mesh_compression_enable=False,
    )


def write_manifest(manifest: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    clear_scene()
    mats = create_materials()
    manifest = build_manifest_spec()

    # 1. Floating Sky Garden
    build_sky_garden_deck(mats)
    build_sky_garden_underside(mats)
    build_sky_garden_clouds(mats)
    build_sky_garden_gazebo(mats)
    build_sky_garden_colonnade(mats)
    build_sky_garden_overlook(mats)
    build_sky_launch_ring(mats)
    build_sky_garden_flora(mats)

    # 2. Crystal Cavern Underpass
    build_cavern_floor(mats)
    build_cavern_vault(mats)
    build_cavern_alcove(mats)
    build_cavern_portals(mats)
    build_cavern_crystals(mats)

    # 3. Gameplay Anchors (BoostPads, Ramps, Rails, PatchSpawns)
    build_boost_pad_nodes(manifest, mats)
    build_ramp_nodes(manifest, mats)
    build_rail_nodes(manifest, mats)
    build_patch_spawn_nodes(manifest)

    export_scene(OUTPUT_GLB)
    write_manifest(manifest, OUTPUT_MANIFEST)

    size_kb = OUTPUT_GLB.stat().st_size / 1024.0
    print(f"Exported {OUTPUT_GLB.relative_to(REPO_ROOT)} ({size_kb:.1f} KB)")
    print(f"Wrote {OUTPUT_MANIFEST.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
