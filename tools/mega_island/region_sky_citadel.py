#!/usr/bin/env python3
"""Generate the Floating Sky Citadel & Cloud Archipelago for Starstride's 1,600 m Mega Island.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_sky_citadel.py

Outputs:
    assets/models/mega/sky_citadel.glb
    tools/mega_island/sky_citadel.json

Coordinate convention: glTF +Y up, 1 unit = 1 meter, North = -Z, East = +X.
All shared anchor coordinates are imported directly from `mega_field.py`.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import BIOME_CENTERS, GARAGE_ANCHORS, terrain_height  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent.parent
OUTPUT_GLB = REPO_ROOT / "assets" / "models" / "mega" / "sky_citadel.glb"
OUTPUT_MANIFEST = SCRIPT_DIR / "sky_citadel.json"

# ---------------------------------------------------------------------------
# Authoritative Sky Citadel & Cloud Archipelago Coordinates (glTF +Y up)
# ---------------------------------------------------------------------------

CITADEL_CX, CITADEL_CZ, _CITADEL_BIOME_R = BIOME_CENTERS["sky_citadel"]
CITADEL_Y = 165.0
CITADEL_PLAZA_Y = 166.5
CITADEL_DAIS_Y = 168.0
CITADEL_RADIUS = 95.0

HANGAR_X, HANGAR_Z, _HANGAR_BIOME = GARAGE_ANCHORS["sky_vault_hangar"]
HANGAR_Y = 166.0

# Giant Radiant Sky-Dive Launch Ring at the Southern Prow of the Citadel
DIVE_RING_POS = (CITADEL_CX, 178.0, -4.0)
DIVE_RING_RADIUS = 11.4

# Three Floating Satellite Cloud Islets
ISLET_WEST = (-185.0, 152.0, -160.0)     # Over Whisperwood Forest
ISLET_EAST = (195.0, 158.0, -175.0)      # Over Magma Volcano
ISLET_SOUTH = (0.0, 148.0, 145.0)        # Over South City / Windmill Meadows

# Hero Sky Citadel Star Launch Cannon & South Return Cannon
CANNON_CITADEL_POS = (-62.0, 167.2, -36.0)
CANNON_SOUTH_POS = (-18.0, 149.2, 136.0)


# ---------------------------------------------------------------------------
# Coordinate, Math & Color Helpers
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world coordinates (+Y up) to Blender space (+Z up).

    Blender's glTF exporter with export_yup=True maps:
        (X_b, Y_b, Z_b) -> (X_b, Z_b, -Y_b).
    Its exact right-handed inverse is (x, y, z) -> (x, -z, y).
    """
    return Vector((x, -z, y))


def normalize3(v: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length < 1e-6:
        return (0.0, 0.0, 1.0)
    return (v[0] / length, v[1] / length, v[2] / length)


def round3(v: tuple[float, float, float], digits: int = 3) -> list[float]:
    return [round(float(v[0]), digits), round(float(v[1]), digits), round(float(v[2]), digits)]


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
# Material Library (Vibrant Sunlit Kirby Air Ride Celestial Palette)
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
        # Emerald gardens & marble architecture
        "emerald_grass": make_material("SkyEmeraldGrass", "#38C95E", roughness=0.70),
        "emerald_hedge": make_material("SkyEmeraldHedge", "#229A48", roughness=0.68),
        "marble": make_material("SkyAlabasterMarble", "#F6F2E8", roughness=0.26, coat_weight=0.20),
        "marble_warm": make_material("SkyMarbleWarm", "#E8DFC8", roughness=0.34, coat_weight=0.10),
        "gold": make_material("SkyCelestialGold", "#F5BE32", metallic=0.88, roughness=0.20, specular_ior_level=0.70),
        "gold_glow": make_material(
            "SkyGoldGlow",
            "#FFE46E",
            metallic=0.45,
            roughness=0.16,
            emission_hex="#FFCA38",
            emission_strength=2.4,
        ),
        "cyan_glow": make_material(
            "SkyCyanGlow",
            "#5EF4FF",
            metallic=0.15,
            roughness=0.14,
            emission_hex="#2EE8FF",
            emission_strength=2.6,
        ),
        "sky_glass": make_material(
            "SkyStainedGlass",
            "#6CD8FF",
            metallic=0.08,
            roughness=0.10,
            coat_weight=0.70,
            emission_hex="#42C0FF",
            emission_strength=0.65,
        ),
        "sky_water": make_material(
            "SkyReflectPool",
            "#3CD8EE",
            metallic=0.05,
            roughness=0.08,
            coat_weight=0.80,
            emission_hex="#28C8E4",
            emission_strength=0.35,
        ),
        # Underside stone & clouds
        "sky_rock": make_material("SkyUndersideRock", "#8C847A", roughness=0.86),
        "sky_rock_dark": make_material("SkyUndersideRockDark", "#5E5855", roughness=0.90),
        "cloud_white": make_material(
            "SkyCloudWhite",
            "#F8FBFF",
            roughness=0.58,
            emission_hex="#EEF5FF",
            emission_strength=0.22,
        ),
        "cloud_warm": make_material(
            "SkyCloudWarm",
            "#FFF4E8",
            roughness=0.58,
            emission_hex="#FFE8D4",
            emission_strength=0.20,
        ),
        # Blooming cherry trees
        "blossom_pink": make_material(
            "SkyCherryBlossom",
            "#FF96CC",
            roughness=0.46,
            emission_hex="#FFB5DC",
            emission_strength=0.24,
        ),
        "blossom_light": make_material(
            "SkyCherryBlossomLight",
            "#FFC2E4",
            roughness=0.44,
            emission_hex="#FFD4EC",
            emission_strength=0.26,
        ),
        "tree_trunk": make_material("SkyCherryTrunk", "#7D5236", roughness=0.84),
        # Aerial Rainbow Hard-Light Bridge prism bands
        "rainbow_rose": make_material(
            "RainbowBridgeRose",
            "#FF6BA8",
            roughness=0.18,
            emission_hex="#FF5298",
            emission_strength=1.8,
        ),
        "rainbow_gold": make_material(
            "RainbowBridgeGold",
            "#FFD94A",
            roughness=0.18,
            emission_hex="#FFCA28",
            emission_strength=1.8,
        ),
        "rainbow_emerald": make_material(
            "RainbowBridgeEmerald",
            "#46F29B",
            roughness=0.18,
            emission_hex="#2AE888",
            emission_strength=1.8,
        ),
        "rainbow_cyan": make_material(
            "RainbowBridgeCyan",
            "#4CEEFF",
            roughness=0.18,
            emission_hex="#26E2FF",
            emission_strength=2.0,
        ),
        "rainbow_violet": make_material(
            "RainbowBridgeViolet",
            "#B874FF",
            roughness=0.18,
            emission_hex="#A454FF",
            emission_strength=1.9,
        ),
        # Gameplay & mechanical accents
        "hangar_trim": make_material("SkyHangarTrim", "#2B3752", metallic=0.62, roughness=0.32),
        "cannon_body": make_material("SkyCannonBody", "#2C3B5E", metallic=0.72, roughness=0.26),
        "boost_glow": make_material(
            "SkyBoostGlow",
            "#FFE54C",
            metallic=0.15,
            roughness=0.15,
            emission_hex="#FFCC22",
            emission_strength=2.8,
        ),
        "ramp_body": make_material("SkyRampBody", "#F2EBDC", metallic=0.10, roughness=0.34),
        "rail_glow": make_material(
            "SkyRailGlow",
            "#5AF4FF",
            metallic=0.35,
            roughness=0.15,
            emission_hex="#36E8FF",
            emission_strength=2.5,
        ),
        "switch_emerald": make_material(
            "SkySwitchGlow",
            "#4BFF88",
            metallic=0.20,
            roughness=0.18,
            emission_hex="#2CF070",
            emission_strength=2.6,
        ),
        "relic_crate": make_material(
            "SkyRelicCrate",
            "#E6A82E",
            metallic=0.58,
            roughness=0.30,
            emission_hex="#FFBE3B",
            emission_strength=0.45,
        ),
    }


# ---------------------------------------------------------------------------
# BMesh Geometry Helpers (authored in glTF +Y up space)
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
        (0, 1, 2, 3),
        (4, 7, 6, 5),
        (0, 4, 5, 1),
        (1, 5, 6, 2),
        (2, 6, 7, 3),
        (3, 7, 4, 0),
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
    scale_x: float = 1.0,
    scale_z: float = 1.0,
) -> None:
    cx, cy, cz = center_base
    ring_b = []
    ring_t = []
    for i in range(segs):
        ang = phase + 2.0 * math.pi * i / segs
        ca, sa = math.cos(ang), math.sin(ang)
        ring_b.append(bm.verts.new(g2b(cx + r_bot * ca * scale_x, cy, cz + r_bot * sa * scale_z)))
        ring_t.append(bm.verts.new(g2b(cx + r_top * ca * scale_x, cy + height, cz + r_top * sa * scale_z)))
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
    u_segs: int = 8,
    v_segs: int = 4,
    mat_idx: int = 0,
) -> None:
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
    for i in range(u_segs):
        ni = (i + 1) % u_segs
        f = bm.faces.new((bot, rings[0][ni], rings[0][i]))
        f.material_index = mat_idx
    for r_i in range(len(rings) - 1):
        r0, r1 = rings[r_i], rings[r_i + 1]
        for i in range(u_segs):
            ni = (i + 1) % u_segs
            f = bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
            f.material_index = mat_idx
    last = rings[-1]
    for i in range(u_segs):
        ni = (i + 1) % u_segs
        f = bm.faces.new((last[i], last[ni], top))
        f.material_index = mat_idx


def add_oriented_torus_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    normal: tuple[float, float, float],
    major_r: float,
    minor_r: float,
    major_segs: int = 16,
    minor_segs: int = 6,
    mat_idx: int = 0,
) -> tuple[Vector, Vector, Vector]:
    """Add a 3D torus whose hole faces along `normal` in glTF space. Returns (u, v, n)."""
    nv = Vector(normalize3(normal))
    ref = Vector((0.0, 1.0, 0.0)) if abs(nv.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = ref.cross(nv).normalized()
    v = nv.cross(u).normalized()
    cv = Vector(center)

    rings: list[list[bmesh.types.BMVert]] = []
    for i in range(major_segs):
        th = 2.0 * math.pi * i / major_segs
        radial = u * math.cos(th) + v * math.sin(th)
        ring_center = cv + radial * major_r
        ring = []
        for j in range(minor_segs):
            ph = 2.0 * math.pi * j / minor_segs
            pt = ring_center + (radial * math.cos(ph) + nv * math.sin(ph)) * minor_r
            ring.append(bm.verts.new(g2b(pt.x, pt.y, pt.z)))
        rings.append(ring)

    for i in range(major_segs):
        ni = (i + 1) % major_segs
        r0, r1 = rings[i], rings[ni]
        for j in range(minor_segs):
            nj = (j + 1) % minor_segs
            f = bm.faces.new((r0[j], r1[j], r1[nj], r0[nj]))
            f.material_index = mat_idx
    return u, v, nv


def add_oriented_cylinder_gltf(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    r0: float,
    r1: float,
    segs: int = 10,
    mat_idx: int = 0,
    cap_start: bool = True,
    cap_end: bool = True,
) -> None:
    v0, v1 = Vector(p0), Vector(p1)
    axis = v1 - v0
    if axis.length < 1e-5:
        return
    nv = axis.normalized()
    ref = Vector((0.0, 1.0, 0.0)) if abs(nv.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = ref.cross(nv).normalized()
    v = nv.cross(u).normalized()

    ring0, ring1 = [], []
    for i in range(segs):
        ang = 2.0 * math.pi * i / segs
        rad = u * math.cos(ang) + v * math.sin(ang)
        pa = v0 + rad * r0
        pb = v1 + rad * r1
        ring0.append(bm.verts.new(g2b(pa.x, pa.y, pa.z)))
        ring1.append(bm.verts.new(g2b(pb.x, pb.y, pb.z)))
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm.faces.new((ring0[i], ring0[ni], ring1[ni], ring1[i]))
        f.material_index = mat_idx
    if cap_start and r0 > 1e-4:
        f = bm.faces.new(list(reversed(ring0)))
        f.material_index = mat_idx
    if cap_end and r1 > 1e-4:
        f = bm.faces.new(ring1)
        f.material_index = mat_idx


def add_star_3d_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    outer_r: float,
    inner_r: float,
    thickness: float,
    points: int = 5,
    mat_idx: int = 0,
    normal: tuple[float, float, float] = (0.0, 0.0, 1.0),
) -> None:
    """Add a 3D beveled celestial star ornament facing along `normal`."""
    nv = Vector(normalize3(normal))
    ref = Vector((0.0, 1.0, 0.0)) if abs(nv.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = ref.cross(nv).normalized()
    v = nv.cross(u).normalized()
    cv = Vector(center)

    front = bm.verts.new(g2b(*(cv + nv * (thickness * 0.5))))
    back = bm.verts.new(g2b(*(cv - nv * (thickness * 0.5))))
    rim: list[bmesh.types.BMVert] = []
    n_verts = points * 2
    for i in range(n_verts):
        ang = math.pi * 0.5 + 2.0 * math.pi * i / n_verts
        rad = outer_r if i % 2 == 0 else inner_r
        pt = cv + (u * math.cos(ang) + v * math.sin(ang)) * rad
        rim.append(bm.verts.new(g2b(pt.x, pt.y, pt.z)))
    for i in range(n_verts):
        ni = (i + 1) % n_verts
        f1 = bm.faces.new((front, rim[i], rim[ni]))
        f1.material_index = mat_idx
        f2 = bm.faces.new((back, rim[ni], rim[i]))
        f2.material_index = mat_idx


def add_wedge_ramp_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    direction: tuple[float, float, float],
    mat_body: int = 0,
    mat_trim: int = 1,
) -> None:
    """Add a drivable wedge ramp rising along horizontal `direction`."""
    w, h, length = size
    dx, _, dz = direction
    yaw = math.atan2(dx, dz)
    c, s = math.cos(yaw), math.sin(yaw)
    cx, cy, cz = center
    hw, hh, hl = w * 0.5, h * 0.5, length * 0.5

    def world_pt(lx: float, ly: float, lz: float) -> Vector:
        rx = lx * c + lz * s
        rz = -lx * s + lz * c
        return g2b(cx + rx, cy + ly, cz + rz)

    v_bl0 = bm.verts.new(world_pt(-hw, -hh, -hl))
    v_br0 = bm.verts.new(world_pt(hw, -hh, -hl))
    v_bl1 = bm.verts.new(world_pt(-hw, -hh, hl))
    v_br1 = bm.verts.new(world_pt(hw, -hh, hl))
    v_tl1 = bm.verts.new(world_pt(-hw, hh, hl))
    v_tr1 = bm.verts.new(world_pt(hw, hh, hl))

    faces = [
        ((v_bl0, v_br0, v_br1, v_bl1), mat_body),
        ((v_bl0, v_bl1, v_tl1), mat_body),
        ((v_br0, v_tr1, v_br1), mat_body),
        ((v_bl1, v_br1, v_tr1, v_tl1), mat_body),
        ((v_bl0, v_tl1, v_tr1, v_br0), mat_trim),
    ]
    for verts, m in faces:
        f = bm.faces.new(verts)
        f.material_index = m


def add_crystal_shard(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    axis: tuple[float, float, float],
    length: float,
    radius: float,
    mat_idx: int,
    sides: int = 5,
) -> None:
    av = Vector(normalize3(axis))
    ref = Vector((0.0, 1.0, 0.0)) if abs(av.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = av.cross(ref).normalized()
    v = av.cross(u).normalized()
    p_base = Vector(base)
    shaft = length * 0.68
    ring_b, ring_m = [], []
    for i in range(sides):
        ang = 2.0 * math.pi * i / sides
        off = u * math.cos(ang) + v * math.sin(ang)
        pb = p_base + off * radius
        pm = p_base + av * shaft + off * (radius * 0.80)
        ring_b.append(bm.verts.new(g2b(pb.x, pb.y, pb.z)))
        ring_m.append(bm.verts.new(g2b(pm.x, pm.y, pm.z)))
    tip = bm.verts.new(g2b(*(p_base + av * length)))
    for i in range(sides):
        ni = (i + 1) % sides
        f1 = bm.faces.new((ring_b[i], ring_b[ni], ring_m[ni], ring_m[i]))
        f1.material_index = mat_idx
        f2 = bm.faces.new((ring_m[i], ring_m[ni], tip))
        f2.material_index = mat_idx
    f_cap = bm.faces.new(list(reversed(ring_b)))
    f_cap.material_index = mat_idx


def add_cherry_tree(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    scale: float,
    yaw: float,
    mat_trunk: int,
    mat_pink: int,
    mat_light: int,
) -> None:
    """Sculpted blooming cherry blossom tree with branching trunk & smooth puff canopy."""
    x, y, z = base
    c, s = math.cos(yaw), math.sin(yaw)

    def off(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        return (x + (lx * c + lz * s) * scale, y + ly * scale, z + (-lx * s + lz * c) * scale)

    add_oriented_cylinder_gltf(bm, off(0.0, 0.0, 0.0), off(0.2, 4.4, 0.0), 0.72 * scale, 0.44 * scale, segs=6, mat_idx=mat_trunk)
    add_oriented_cylinder_gltf(bm, off(0.15, 3.2, 0.0), off(-1.8, 5.8, 0.9), 0.36 * scale, 0.18 * scale, segs=5, mat_idx=mat_trunk)
    add_oriented_cylinder_gltf(bm, off(0.15, 3.4, 0.0), off(1.9, 5.7, -0.7), 0.34 * scale, 0.18 * scale, segs=5, mat_idx=mat_trunk)

    add_ellipsoid_gltf(bm, off(0.2, 6.7, 0.1), (3.4 * scale, 2.3 * scale, 3.2 * scale), u_segs=7, v_segs=4, mat_idx=mat_pink)
    add_ellipsoid_gltf(bm, off(-2.2, 5.9, 1.1), (2.4 * scale, 1.8 * scale, 2.3 * scale), u_segs=7, v_segs=4, mat_idx=mat_light)
    add_ellipsoid_gltf(bm, off(2.3, 5.8, -0.9), (2.3 * scale, 1.7 * scale, 2.2 * scale), u_segs=7, v_segs=4, mat_idx=mat_pink)


# ---------------------------------------------------------------------------
# 1. Grand Floating Sky Citadel at (0, 165, -90), r ~ 95 m
# ---------------------------------------------------------------------------


def build_citadel_platform(mats: dict[str, bpy.types.Material]) -> None:
    """Tiered marble-and-emerald sky sanctuary deck, walkways, pools, and tapered rocky underside."""
    bm = bmesh.new()
    mat_list = [
        mats["emerald_grass"],   # 0
        mats["marble"],          # 1
        mats["marble_warm"],     # 2
        mats["gold"],            # 3
        mats["sky_water"],       # 4
        mats["sky_rock"],        # 5
        mats["sky_rock_dark"],   # 6
        mats["cyan_glow"],       # 7
        mats["emerald_hedge"],   # 8
    ]

    cx, cy, cz = CITADEL_CX, CITADEL_Y, CITADEL_CZ

    # Outer scalloped marble cornice ring + emerald sanctuary lawn (r = 95 m)
    segs = 32
    ring_top_in = []
    ring_top_out = []
    ring_rim_bot = []
    for i in range(segs):
        ang = 2.0 * math.pi * i / segs
        # Gentle organic lotus-petal modulation around r = 95 m
        r_out = CITADEL_RADIUS + 3.2 * math.cos(8.0 * ang)
        r_grass = r_out - 4.0
        ca, sa = math.cos(ang), math.sin(ang)
        ring_top_in.append(bm.verts.new(g2b(cx + r_grass * ca, cy, cz + r_grass * sa)))
        ring_top_out.append(bm.verts.new(g2b(cx + r_out * ca, cy + 0.35, cz + r_out * sa)))
        ring_rim_bot.append(bm.verts.new(g2b(cx + (r_out - 2.2) * ca, cy - 3.6, cz + (r_out - 2.2) * sa)))

    center_v = bm.verts.new(g2b(cx, cy, cz))
    for i in range(segs):
        ni = (i + 1) % segs
        # Emerald grass fan
        f_grass = bm.faces.new((center_v, ring_top_in[i], ring_top_in[ni]))
        f_grass.material_index = 0
        # Outer white marble balustrade curb
        f_curb = bm.faces.new((ring_top_in[i], ring_top_out[i], ring_top_out[ni], ring_top_in[ni]))
        f_curb.material_index = 1
        # Sculpted underside cornice fascia
        f_fascia = bm.faces.new((ring_top_out[i], ring_rim_bot[i], ring_rim_bot[ni], ring_top_out[ni]))
        f_fascia.material_index = 2

    # Tapered rocky floating-island underside descending from y = 161.4 down to y = 120 m
    under_levels = [
        (cy - 3.6, 86.0, 5),
        (cy - 13.0, 66.0, 5),
        (cy - 25.0, 40.0, 6),
        (cy - 37.0, 17.0, 6),
    ]
    under_segs = 20
    under_rings: list[list[bmesh.types.BMVert]] = []
    for lvl_idx, (ly, lr, _) in enumerate(under_levels):
        ring = []
        for i in range(under_segs):
            ang = 2.0 * math.pi * i / under_segs
            jitter = 1.0 + 0.09 * math.sin(5.0 * ang + lvl_idx * 1.4) + 0.06 * math.cos(9.0 * ang - lvl_idx)
            r = lr * jitter
            ring.append(bm.verts.new(g2b(cx + r * math.cos(ang), ly, cz + r * math.sin(ang))))
        under_rings.append(ring)

    # Connect cornice rim to upper underside ring via simplified cap band
    apex_v = bm.verts.new(g2b(cx, cy - 45.0, cz))
    for i in range(segs):
        ni = (i + 1) % segs
        u_i = (i * under_segs) // segs
        u_ni = (ni * under_segs) // segs
        if u_i == u_ni:
            f = bm.faces.new((ring_rim_bot[i], under_rings[0][u_i], ring_rim_bot[ni]))
        else:
            f = bm.faces.new((ring_rim_bot[i], under_rings[0][u_i], under_rings[0][u_ni], ring_rim_bot[ni]))
        f.material_index = 5

    for lvl_idx in range(len(under_rings) - 1):
        r0, r1 = under_rings[lvl_idx], under_rings[lvl_idx + 1]
        m_idx = under_levels[lvl_idx + 1][2]
        for i in range(under_segs):
            ni = (i + 1) % under_segs
            f = bm.faces.new((r0[i], r1[i], r1[ni], r0[ni]))
            f.material_index = m_idx
    for i in range(under_segs):
        ni = (i + 1) % under_segs
        f = bm.faces.new((under_rings[-1][i], apex_v, under_rings[-1][ni]))
        f.material_index = 6

    # Glowing levitation cyan crystal veins jutting from the rocky underside
    for i in range(8):
        ang = 2.0 * math.pi * i / 8.0 + 0.25
        ca, sa = math.cos(ang), math.sin(ang)
        bx = cx + 44.0 * ca
        bz = cz + 44.0 * sa
        add_crystal_shard(
            bm,
            (bx, cy - 22.0, bz),
            (ca * 0.55, -0.82, sa * 0.55),
            length=15.0 + 2.5 * (i % 2),
            radius=2.6,
            mat_idx=7,
            sides=5,
        )

    # Tier 2: Raised inner marble Sanctuary Plaza (r = 54 m, y = 166.5 m) with gold trim
    add_frustum_gltf(bm, (cx, cy, cz), 58.0, 54.0, 1.5, segs=24, mat_idx=1, cap_bot=False, cap_top=True)
    add_frustum_gltf(bm, (cx, cy + 1.5, cz), 54.4, 54.0, 0.22, segs=24, mat_idx=3, cap_bot=False, cap_top=False)

    # Reflecting turquoise water pools flanking the inner plaza (4 crescent arcs / rectangular basins)
    for ang_deg in (45.0, 135.0, 225.0, 315.0):
        ang = math.radians(ang_deg)
        px = cx + 36.0 * math.cos(ang)
        pz = cz + 36.0 * math.sin(ang)
        add_box_gltf(bm, (px, CITADEL_PLAZA_Y + 0.08, pz), (16.0, 0.24, 9.0), mat_idx=1, yaw_rad=-ang + math.pi * 0.5)
        add_box_gltf(bm, (px, CITADEL_PLAZA_Y + 0.16, pz), (14.4, 0.16, 7.4), mat_idx=4, yaw_rad=-ang + math.pi * 0.5)

    # Grand Cardinal Marble Promenades & Golden Mosaic Inlays (N/S/E/W)
    # South Promenade leading to the Radiant Sky-Dive Launch Ring
    add_box_gltf(bm, (cx, cy + 0.72, cz + 49.0), (18.0, 1.55, 76.0), mat_idx=1)
    add_box_gltf(bm, (cx, cy + 1.53, cz + 49.0), (4.6, 0.08, 74.0), mat_idx=3)
    # North Promenade leading seamlessly to the Sky-Vault Floating Hangar at z = -155
    add_box_gltf(bm, (cx, cy + 0.52, cz - 46.0), (22.0, 1.05, 42.0), mat_idx=1)
    add_box_gltf(bm, (cx, cy + 1.08, cz - 46.0), (6.0, 0.08, 40.0), mat_idx=3)
    # West & East Terraces leading toward the Rainbow Hard-Light Bridges
    add_box_gltf(bm, (cx - 64.0, cy + 0.25, cz - 14.0), (54.0, 0.65, 16.0), mat_idx=1, yaw_rad=-0.40)
    add_box_gltf(bm, (cx + 64.0, cy + 0.25, cz - 16.0), (54.0, 0.65, 16.0), mat_idx=1, yaw_rad=0.44)

    # Sculpted emerald topiary hedges framing the South Promenade
    for side in (-1.0, 1.0):
        add_box_gltf(bm, (cx + side * 12.0, cy + 1.5, cz + 56.0), (2.4, 1.8, 34.0), mat_idx=8)
        add_box_gltf(bm, (cx + side * 12.0, cy + 0.65, cz + 56.0), (3.0, 0.7, 35.0), mat_idx=2)

    # 4 floating miniature satellite rock fragments suspended beneath the Citadel
    for i in range(4):
        ang = math.pi * 0.25 + i * math.pi * 0.5
        rx = cx + 68.0 * math.cos(ang)
        rz = cz + 68.0 * math.sin(ang)
        ry = cy - 22.0 - 4.0 * (i % 2)
        add_frustum_gltf(bm, (rx, ry - 7.5, rz), 0.2, 6.2, 7.5, segs=7, mat_idx=5, cap_bot=False, cap_top=True)
        add_frustum_gltf(bm, (rx, ry, rz), 6.2, 5.5, 1.2, segs=7, mat_idx=0, cap_bot=False, cap_top=True)

    finalize_mesh("MegaSky_CitadelPlatform", bm, mat_list, smooth=False)


def build_golden_star_cathedral(mats: dict[str, bpy.types.Material]) -> None:
    """Monumental Golden Star Cathedral Gazebo crowning (0, 168..195, -90)."""
    bm = bmesh.new()
    mat_list = [
        mats["marble"],      # 0
        mats["marble_warm"], # 1
        mats["gold"],        # 2
        mats["gold_glow"],   # 3
        mats["sky_glass"],   # 4
        mats["cyan_glow"],   # 5
    ]

    cx, cy, cz = CITADEL_CX, CITADEL_PLAZA_Y, CITADEL_CZ

    # Stepped octagonal marble & gold dais (y = 166.5 -> 168.0 m)
    add_frustum_gltf(bm, (cx, cy, cz), 24.5, 22.5, 0.75, segs=8, mat_idx=0, phase=math.pi / 8.0)
    add_frustum_gltf(bm, (cx, cy + 0.75, cz), 21.8, 20.4, 0.75, segs=8, mat_idx=1, phase=math.pi / 8.0)
    add_frustum_gltf(bm, (cx, CITADEL_DAIS_Y, cz), 19.6, 19.6, 0.14, segs=8, mat_idx=2, phase=math.pi / 8.0)
    # Central glowing star medallion inlaid on the cathedral floor
    add_frustum_gltf(bm, (cx, CITADEL_DAIS_Y + 0.14, cz), 8.2, 8.0, 0.10, segs=10, mat_idx=5)
    add_frustum_gltf(bm, (cx, CITADEL_DAIS_Y + 0.24, cz), 4.8, 4.4, 0.12, segs=10, mat_idx=3)

    # 4 wide drivable approach ramps onto the cathedral dais (N, S, E, W)
    for dx, dz in ((0.0, 1.0), (0.0, -1.0), (1.0, 0.0), (-1.0, 0.0)):
        add_wedge_ramp_gltf(
            bm,
            (cx + dx * 24.0, cy + 0.75, cz + dz * 24.0),
            (10.0, 1.5, 7.5),
            (-dx, 0.0, -dz),
            mat_body=0,
            mat_trim=2,
        )

    # 8 tall monumental fluted alabaster-and-gold cathedral columns (h = 13.4 m)
    col_r = 16.5
    col_h = 13.4
    for i in range(8):
        ang = math.pi / 8.0 + 2.0 * math.pi * i / 8.0
        px = cx + col_r * math.cos(ang)
        pz = cz + col_r * math.sin(ang)
        # Pedestal base
        add_frustum_gltf(bm, (px, CITADEL_DAIS_Y, pz), 1.9, 1.5, 1.3, segs=7, mat_idx=0)
        add_frustum_gltf(bm, (px, CITADEL_DAIS_Y + 1.3, pz), 1.55, 1.55, 0.35, segs=7, mat_idx=2)
        # Marble shaft
        add_frustum_gltf(bm, (px, CITADEL_DAIS_Y + 1.65, pz), 1.22, 1.05, col_h - 2.9, segs=7, mat_idx=0)
        # Mid gold collar ring
        add_frustum_gltf(bm, (px, CITADEL_DAIS_Y + 7.4, pz), 1.32, 1.32, 0.50, segs=7, mat_idx=2)
        # Capital
        add_frustum_gltf(bm, (px, CITADEL_DAIS_Y + col_h - 1.25, pz), 1.15, 1.95, 1.25, segs=7, mat_idx=2)

    # Crown entablature ring at y = 181.4 m
    ent_y = CITADEL_DAIS_Y + col_h
    add_oriented_torus_gltf(bm, (cx, ent_y + 0.65, cz), (0.0, 1.0, 0.0), col_r, 1.15, major_segs=16, minor_segs=5, mat_idx=0)
    add_oriented_torus_gltf(bm, (cx, ent_y + 1.45, cz), (0.0, 1.0, 0.0), col_r + 0.5, 0.42, major_segs=16, minor_segs=4, mat_idx=2)

    # Ribbed Golden & Stained-Glass Cathedral Dome (y = 182.6 -> 189.2 m)
    dome_base_y = ent_y + 1.2
    dome_h = 6.6
    dome_segs = 16
    dome_rings_spec = [
        (0.00, 16.5),
        (0.32, 14.8),
        (0.64, 10.6),
        (0.88, 5.2),
        (1.00, 1.8),
    ]
    dome_rings: list[list[bmesh.types.BMVert]] = []
    for t_h, r_d in dome_rings_spec:
        ring = []
        for i in range(dome_segs):
            ang = 2.0 * math.pi * i / dome_segs
            ring.append(bm.verts.new(g2b(cx + r_d * math.cos(ang), dome_base_y + dome_h * t_h, cz + r_d * math.sin(ang))))
        dome_rings.append(ring)

    for r_i in range(len(dome_rings) - 1):
        r0, r1 = dome_rings[r_i], dome_rings[r_i + 1]
        for i in range(dome_segs):
            ni = (i + 1) % dome_segs
            f = bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
            # Alternate golden structural ribs & luminous stained-glass panels
            f.material_index = 2 if (i % 2 == 0) else 4
    f_top = bm.faces.new(dome_rings[-1])
    f_top.material_index = 2

    # Soaring Lantern Spire & Radiant 5-Point Golden Star Finial (peaking cleanly at y = 195.0 m)
    spire_y = dome_base_y + dome_h
    add_frustum_gltf(bm, (cx, spire_y, cz), 2.0, 1.0, 1.4, segs=8, mat_idx=2)
    add_frustum_gltf(bm, (cx, spire_y + 1.4, cz), 0.65, 0.28, 1.0, segs=6, mat_idx=3)
    # Crossed 3D Golden Star Finial centered at y = 191.6 m (top tip = 195.0 m)
    add_star_3d_gltf(bm, (cx, 191.6, cz), outer_r=3.4, inner_r=1.4, thickness=1.0, points=5, mat_idx=3, normal=(0.0, 0.0, 1.0))
    add_star_3d_gltf(bm, (cx, 191.6, cz), outer_r=3.4, inner_r=1.4, thickness=1.0, points=5, mat_idx=3, normal=(1.0, 0.0, 0.0))

    finalize_mesh("MegaSky_GoldenStarCathedral", bm, mat_list, smooth=False)


def build_curved_colonnades(mats: dict[str, bpy.types.Material]) -> None:
    """Two sweeping crescent marble colonnade galleries framing the West & East Citadel lawns."""
    bm = bmesh.new()
    mat_list = [
        mats["marble"],      # 0
        mats["marble_warm"], # 1
        mats["gold"],        # 2
        mats["gold_glow"],   # 3
    ]

    cx, cy, cz = CITADEL_CX, CITADEL_Y, CITADEL_CZ
    r_arc = 64.0
    col_h = 10.2

    # West arc (142..218 deg) and East arc (-38..+38 deg)
    arcs = [
        (math.radians(142.0), math.radians(218.0)),
        (math.radians(-38.0), math.radians(38.0)),
    ]

    for a0, a1 in arcs:
        n_cols = 7
        pts = []
        for i in range(n_cols):
            t = i / (n_cols - 1)
            ang = a0 + (a1 - a0) * t
            px = cx + r_arc * math.cos(ang)
            pz = cz + r_arc * math.sin(ang)
            pts.append((px, pz, ang))
            # Column plinth, shaft, gold capital
            add_frustum_gltf(bm, (px, cy, pz), 1.65, 1.35, 1.0, segs=6, mat_idx=1)
            add_frustum_gltf(bm, (px, cy + 1.0, pz), 1.02, 0.90, col_h - 1.9, segs=6, mat_idx=0)
            add_frustum_gltf(bm, (px, cy + col_h - 0.9, pz), 0.95, 1.55, 0.9, segs=6, mat_idx=2)

        # Curved floor plinth & continuous entablature lintel linking columns
        for i in range(n_cols - 1):
            x0, z0, ang0 = pts[i]
            x1, z1, ang1 = pts[i + 1]
            mx, mz = 0.5 * (x0 + x1), 0.5 * (z0 + z1)
            seg_len = math.hypot(x1 - x0, z1 - z0) + 1.2
            yaw = math.atan2(x1 - x0, z1 - z0)
            # Raised walkway curb
            add_box_gltf(bm, (mx, cy + 0.25, mz), (5.2, 0.5, seg_len), mat_idx=1, yaw_rad=yaw)
            # Upper marble entablature beam & gilded roof crest
            add_box_gltf(bm, (mx, cy + col_h + 0.7, mz), (3.8, 1.4, seg_len), mat_idx=0, yaw_rad=yaw)
            add_box_gltf(bm, (mx, cy + col_h + 1.55, mz), (2.4, 0.45, seg_len), mat_idx=2, yaw_rad=yaw)

        # Glowing golden roof finials at ends & midpoint
        for idx in (0, 3, 6):
            px, pz, _ = pts[idx]
            add_frustum_gltf(bm, (px, cy + col_h + 1.75, pz), 0.7, 0.15, 2.2, segs=6, mat_idx=3)

    finalize_mesh("MegaSky_CurvedColonnades", bm, mat_list, smooth=False)


def build_sky_dive_launch_ring(mats: dict[str, bpy.types.Material]) -> None:
    """Monumental Radiant Sky-Dive Launch Ring & winged marble prow at (0, 178.0, -4)."""
    bm = bmesh.new()
    mat_list = [
        mats["gold"],       # 0
        mats["gold_glow"],  # 1
        mats["cyan_glow"],  # 2
        mats["marble"],     # 3
    ]

    rx, ry, rz = DIVE_RING_POS
    # Outer massive celestial gold ring & inner glowing cyan boost halo
    u, v, _n = add_oriented_torus_gltf(
        bm, (rx, ry, rz), (0.0, 0.0, 1.0), DIVE_RING_RADIUS + 1.2, 1.25, major_segs=20, minor_segs=6, mat_idx=0
    )
    add_oriented_torus_gltf(
        bm, (rx, ry, rz), (0.0, 0.0, 1.0), DIVE_RING_RADIUS - 0.15, 0.48, major_segs=20, minor_segs=5, mat_idx=2
    )

    # 7 Radiant Star Pylons around the upper & side perimeter (keeping lower launch apron clean)
    cv = Vector((rx, ry, rz))
    for i in range(8):
        ang = 2.0 * math.pi * i / 8.0 + math.pi / 8.0
        radial = u * math.cos(ang) + v * math.sin(ang)
        base = cv + radial * (DIVE_RING_RADIUS + 2.0)
        if base.y < CITADEL_Y + 3.0:
            continue
        add_crystal_shard(
            bm,
            (base.x, base.y, base.z),
            (radial.x, radial.y, radial.z),
            length=4.0 if i % 2 == 0 else 2.8,
            radius=0.95,
            mat_idx=1,
            sides=4,
        )

    # Twin winged marble launch buttresses anchoring the ring to the Southern Prow
    for side in (-1.0, 1.0):
        add_box_gltf(bm, (rx + side * 13.6, CITADEL_Y + 5.5, rz - 1.5), (3.8, 12.0, 7.5), mat_idx=3)
        add_box_gltf(bm, (rx + side * 13.6, CITADEL_Y + 11.8, rz - 1.5), (4.4, 1.0, 8.2), mat_idx=0)
        # Swept celestial wing fin
        add_box_gltf(bm, (rx + side * 16.8, CITADEL_Y + 14.5, rz - 3.0), (5.5, 1.2, 4.0), mat_idx=1, yaw_rad=side * 0.35)

    # South Prow overhanging gilded launch apron
    add_box_gltf(bm, (rx, CITADEL_Y - 0.35, rz - 1.0), (26.0, 1.4, 14.0), mat_idx=3)
    add_box_gltf(bm, (rx, CITADEL_Y + 0.40, rz - 1.0), (14.0, 0.15, 13.0), mat_idx=0)

    finalize_mesh("MegaSky_RadiantDiveRing", bm, mat_list, smooth=True)


# ---------------------------------------------------------------------------
# 2. Sky-Vault Floating Hangar Garage at (0, 166, -155)
# ---------------------------------------------------------------------------


def build_sky_vault_hangar(mats: dict[str, bpy.types.Material]) -> None:
    """Winged alabaster-and-gold celestial hangar with 3 floating golden turntable bays
    and an exhilarating open North cliff runway drop-off."""
    bm = bmesh.new()
    mat_list = [
        mats["marble"],       # 0
        mats["gold"],         # 1
        mats["gold_glow"],    # 2
        mats["cyan_glow"],    # 3
        mats["hangar_trim"],  # 4
        mats["sky_glass"],    # 5
        mats["sky_rock"],     # 6
    ]

    hx, hy, hz = HANGAR_X, HANGAR_Y, HANGAR_Z

    # Main Hangar Platform Floor (z = -134..-176) + North Cliff Runway Drop-Off (z = -176..-198)
    add_box_gltf(bm, (hx, hy - 1.4, hz), (44.0, 2.8, 42.0), mat_idx=0)
    add_box_gltf(bm, (hx, hy - 0.05, hz), (40.0, 0.20, 38.0), mat_idx=4)
    # Tapered underside rock cradle supporting the hangar deck
    add_frustum_gltf(bm, (hx, hy - 18.0, hz), 4.0, 22.0, 15.2, segs=10, mat_idx=6, cap_bot=False, cap_top=True)

    # North Open Runway Cliff Drop-Off (z = -176 to -212, cantilevering dramatically past the Citadel edge toward Glacier!)
    add_box_gltf(bm, (hx, hy - 0.85, hz - 39.0), (20.0, 1.7, 36.0), mat_idx=0)
    add_box_gltf(bm, (hx, hy + 0.05, hz - 39.0), (14.0, 0.14, 34.0), mat_idx=4)
    for side in (-1.0, 1.0):
        add_box_gltf(bm, (hx + side * 9.6, hy + 0.45, hz - 39.0), (1.0, 0.9, 35.0), mat_idx=1)
        # Runway guide beacon posts
        for rz_off in (-26.0, -39.0, -52.0):
            add_box_gltf(bm, (hx + side * 9.6, hy + 1.4, hz + rz_off), (0.8, 1.4, 0.8), mat_idx=3)

    # 3 Floating Golden Turntable Bays for rare parked machines
    for bx_off in (-11.0, 0.0, 11.0):
        bx = hx + bx_off
        add_frustum_gltf(bm, (bx, hy + 0.05, hz), 4.4, 4.1, 0.25, segs=16, mat_idx=1)
        add_frustum_gltf(bm, (bx, hy + 0.30, hz), 3.6, 3.5, 0.10, segs=16, mat_idx=3)
        add_frustum_gltf(bm, (bx, hy + 0.40, hz), 2.5, 2.4, 0.08, segs=16, mat_idx=2)

    # Winged Alabaster-and-Gold Hangar Side Walls & Vaulted Rib Arches (open South & North portals)
    for side in (-1.0, 1.0):
        wx = hx + side * 19.0
        # Sloped alabaster bastion side walls
        add_box_gltf(bm, (wx, hy + 5.5, hz), (3.4, 11.0, 34.0), mat_idx=0)
        add_box_gltf(bm, (wx - side * 1.6, hy + 5.5, hz), (0.5, 8.0, 30.0), mat_idx=5)
        add_box_gltf(bm, (wx, hy + 11.2, hz), (4.2, 1.0, 35.0), mat_idx=1)

        # 3 Swept Celestial Angel-Wing Roof Fins per side!
        for w_idx, (wz_off, span, wy_off) in enumerate(((-10.0, 15.0, 12.6), (0.0, 18.5, 13.8), (10.0, 14.0, 12.4))):
            add_box_gltf(
                bm,
                (hx + side * (22.0 + span * 0.42), hy + wy_off, hz + wz_off),
                (span, 0.9, 4.6),
                mat_idx=0 if w_idx != 1 else 2,
                yaw_rad=side * 0.22,
            )
            add_box_gltf(
                bm,
                (hx + side * (22.0 + span * 0.42), hy + wy_off + 0.55, hz + wz_off),
                (span * 0.92, 0.35, 1.4),
                mat_idx=1,
                yaw_rad=side * 0.22,
            )

    # 5 Grand Arched Vault Ribs spanning the 38 m hangar hall (y = 166..182 m)
    for rz_off in (-15.0, -7.5, 0.0, 7.5, 15.0):
        arch_segs = 10
        prev_pt = None
        for i in range(arch_segs + 1):
            ang = math.pi * i / arch_segs
            ax = hx + 19.0 * math.cos(ang)
            ay = hy + 9.2 + 8.6 * math.sin(ang)
            cur_pt = (ax, ay, hz + rz_off)
            if prev_pt is not None:
                add_oriented_cylinder_gltf(
                    bm, prev_pt, cur_pt, 0.95, 0.95, segs=6, mat_idx=1 if abs(rz_off) == 15.0 else 0, cap_start=False, cap_end=False
                )
            prev_pt = cur_pt

    # Luminous sky-glass roof canopy strips between the vault ribs
    for side in (-1.0, 1.0):
        add_box_gltf(bm, (hx + side * 9.5, hy + 16.4, hz), (13.0, 0.6, 31.0), mat_idx=5, yaw_rad=0.0)
    add_box_gltf(bm, (hx, hy + 17.8, hz), (7.5, 0.9, 34.0), mat_idx=1)
    # Golden Star Crest crowning both South and North Hangar Portals
    add_star_3d_gltf(bm, (hx, hy + 19.6, hz + 15.6), outer_r=3.2, inner_r=1.3, thickness=0.9, points=5, mat_idx=2, normal=(0.0, 0.0, 1.0))
    add_star_3d_gltf(bm, (hx, hy + 19.6, hz - 15.6), outer_r=3.2, inner_r=1.3, thickness=0.9, points=5, mat_idx=2, normal=(0.0, 0.0, -1.0))

    finalize_mesh(
        "Garage_MegaSky_VaultHangar",
        bm,
        mat_list,
        smooth=False,
        extras={
            "anchor_key": "sky_vault_hangar",
            "biome": "sky_citadel",
            "turntable_count": 3,
        },
    )


# ---------------------------------------------------------------------------
# 3. Three Floating Satellite Cloud Islets + Rainbow Hard-Light Bridges
# ---------------------------------------------------------------------------


def build_satellite_islets(mats: dict[str, bpy.types.Material]) -> None:
    """Build all 3 Floating Satellite Cloud Islets with distinct celestial landmarks."""
    mat_list = [
        mats["emerald_grass"],  # 0
        mats["marble"],         # 1
        mats["gold"],           # 2
        mats["gold_glow"],      # 3
        mats["cyan_glow"],      # 4
        mats["sky_rock"],       # 5
        mats["sky_rock_dark"],  # 6
        mats["sky_glass"],      # 7
    ]

    specs = [
        ("MegaSky_IsletWestForest", ISLET_WEST, 30.0, "shrine_arch"),
        ("MegaSky_IsletEastVolcano", ISLET_EAST, 30.0, "solar_beacon"),
        ("MegaSky_IsletSouthCity", ISLET_SOUTH, 32.0, "observatory"),
    ]

    for obj_name, (ix, iy, iz), rad, style in specs:
        bm = bmesh.new()
        # Emerald grass top disc + alabaster marble rim
        add_frustum_gltf(bm, (ix, iy - 1.2, iz), rad + 1.2, rad, 1.2, segs=20, mat_idx=1, cap_bot=False, cap_top=True)
        add_frustum_gltf(bm, (ix, iy, iz), rad - 2.4, rad - 2.4, 0.12, segs=20, mat_idx=0, cap_bot=False, cap_top=True)
        # Central marble plaza circle
        add_frustum_gltf(bm, (ix, iy + 0.12, iz), rad * 0.48, rad * 0.45, 0.25, segs=16, mat_idx=1, cap_bot=False, cap_top=True)
        # Tapered rocky underside + glowing levitation crystal spike
        add_frustum_gltf(bm, (ix, iy - 10.5, iz), rad * 0.62, rad + 0.5, 9.3, segs=14, mat_idx=5, cap_bot=False, cap_top=False)
        add_frustum_gltf(bm, (ix, iy - 22.0, iz), 2.2, rad * 0.62, 11.5, segs=12, mat_idx=6, cap_bot=True, cap_top=False)
        add_crystal_shard(bm, (ix, iy - 21.0, iz), (0.0, -1.0, 0.0), length=9.5, radius=2.6, mat_idx=4, sides=5)

        if style == "shrine_arch":
            # West Forest Islet: Celestial Twin-Pillar Star Shrine Arch facing the Citadel
            for side in (-1.0, 1.0):
                add_frustum_gltf(bm, (ix + side * 7.5, iy + 0.35, iz - 6.0), 1.35, 1.05, 10.5, segs=8, mat_idx=1)
                add_frustum_gltf(bm, (ix + side * 7.5, iy + 10.85, iz - 6.0), 1.1, 1.6, 1.0, segs=8, mat_idx=2)
            add_box_gltf(bm, (ix, iy + 12.4, iz - 6.0), (19.0, 1.6, 2.8), mat_idx=1)
            add_box_gltf(bm, (ix, iy + 13.5, iz - 6.0), (17.5, 0.7, 2.2), mat_idx=2)
            add_star_3d_gltf(bm, (ix, iy + 15.8, iz - 6.0), 2.5, 1.0, 0.8, points=5, mat_idx=3, normal=(0.6, 0.0, 0.8))

        elif style == "solar_beacon":
            # East Volcano Islet: Solar Beacon Gazebo Tower overlooking the Volcano caldera
            add_frustum_gltf(bm, (ix, iy + 0.35, iz - 7.0), 6.5, 5.8, 0.8, segs=8, mat_idx=1)
            for k in range(4):
                ang = math.pi * 0.25 + k * math.pi * 0.5
                add_frustum_gltf(
                    bm,
                    (ix + 4.4 * math.cos(ang), iy + 1.15, iz - 7.0 + 4.4 * math.sin(ang)),
                    0.75,
                    0.62,
                    9.5,
                    segs=6,
                    mat_idx=1,
                )
            add_frustum_gltf(bm, (ix, iy + 10.65, iz - 7.0), 6.2, 1.2, 4.2, segs=8, mat_idx=2)
            add_ellipsoid_gltf(bm, (ix, iy + 16.2, iz - 7.0), (2.2, 2.2, 2.2), u_segs=8, v_segs=5, mat_idx=3)

        elif style == "observatory":
            # South City/Meadows Islet: Sky Observatory Pavilion overlooking Downtown City
            add_frustum_gltf(bm, (ix, iy + 0.35, iz + 9.0), 8.2, 7.5, 1.0, segs=12, mat_idx=1)
            for k in range(6):
                ang = 2.0 * math.pi * k / 6.0
                add_frustum_gltf(
                    bm,
                    (ix + 6.2 * math.cos(ang), iy + 1.35, iz + 9.0 + 6.2 * math.sin(ang)),
                    0.72,
                    0.60,
                    8.0,
                    segs=6,
                    mat_idx=1,
                )
            add_frustum_gltf(bm, (ix, iy + 9.35, iz + 9.0), 7.6, 5.0, 2.4, segs=12, mat_idx=7)
            add_frustum_gltf(bm, (ix, iy + 11.75, iz + 9.0), 5.0, 0.6, 2.6, segs=12, mat_idx=2)
            add_star_3d_gltf(bm, (ix, iy + 15.8, iz + 9.0), 2.4, 1.0, 0.8, points=5, mat_idx=3, normal=(0.0, 0.0, 1.0))

        finalize_mesh(obj_name, bm, mat_list, smooth=False)


def build_rainbow_hardlight_bridges(mats: dict[str, bpy.types.Material]) -> None:
    """3 wide, arched glowing Aerial Rainbow Hard-Light Bridges linking the Citadel to all 3 satellite islets."""
    bm = bmesh.new()
    mat_list = [
        mats["rainbow_rose"],     # 0
        mats["rainbow_gold"],     # 1
        mats["rainbow_emerald"],  # 2
        mats["rainbow_cyan"],     # 3
        mats["rainbow_violet"],   # 4
        mats["gold_glow"],        # 5
    ]

    bridges = [
        # (start_xyz, end_xyz, arch_height, half_width, segs)
        ((-82.0, CITADEL_Y + 0.1, -118.0), (-160.0, ISLET_WEST[1] + 0.1, -150.0), 7.5, 5.5, 9),
        ((82.0, CITADEL_Y + 0.1, -122.0), (168.0, ISLET_EAST[1] + 0.1, -165.0), 8.0, 5.5, 9),
        ((0.0, CITADEL_Y - 0.1, 2.0), (0.0, ISLET_SOUTH[1] + 0.1, 115.0), 9.5, 6.0, 10),
    ]

    for p0, p1, arch_h, half_w, segs in bridges:
        v0, v1 = Vector(p0), Vector(p1)
        horiz = Vector((v1.x - v0.x, 0.0, v1.z - v0.z)).normalized()
        right = Vector((-horiz.z, 0.0, horiz.x))  # perpendicular horizontal vector

        # 5 luminous rainbow stripes across the bridge width
        n_lanes = 5
        lane_cols = [0, 1, 2, 3, 4]
        cross_verts: list[list[bmesh.types.BMVert]] = []
        rail_l_pts: list[tuple[float, float, float]] = []
        rail_r_pts: list[tuple[float, float, float]] = []

        for s_i in range(segs + 1):
            t = s_i / segs
            base = v0.lerp(v1, t)
            base.y += arch_h * 4.0 * t * (1.0 - t)
            row = []
            for l_i in range(n_lanes + 1):
                u_frac = -1.0 + 2.0 * (l_i / n_lanes)
                pt = base + right * (u_frac * half_w)
                row.append(bm.verts.new(g2b(pt.x, pt.y, pt.z)))
            cross_verts.append(row)
            pt_l = base - right * (half_w + 0.35) + Vector((0.0, 0.55, 0.0))
            pt_r = base + right * (half_w + 0.35) + Vector((0.0, 0.55, 0.0))
            rail_l_pts.append((pt_l.x, pt_l.y, pt_l.z))
            rail_r_pts.append((pt_r.x, pt_r.y, pt_r.z))

        for s_i in range(segs):
            r0, r1 = cross_verts[s_i], cross_verts[s_i + 1]
            for l_i in range(n_lanes):
                f = bm.faces.new((r0[l_i], r0[l_i + 1], r1[l_i + 1], r1[l_i]))
                f.material_index = lane_cols[l_i]
            # Glowing gold side energy curbs
            add_oriented_cylinder_gltf(
                bm, rail_l_pts[s_i], rail_l_pts[s_i + 1], 0.24, 0.24, segs=5, mat_idx=5, cap_start=False, cap_end=False
            )
            add_oriented_cylinder_gltf(
                bm, rail_r_pts[s_i], rail_r_pts[s_i + 1], 0.24, 0.24, segs=5, mat_idx=5, cap_start=False, cap_end=False
            )

    finalize_mesh("MegaSky_RainbowHardLightBridges", bm, mat_list, smooth=False)


# ---------------------------------------------------------------------------
# 4. Billowing Smooth Cloud Banks & Blooming Cherry Blossom Groves
# ---------------------------------------------------------------------------


def build_cloud_banks(mats: dict[str, bpy.types.Material]) -> None:
    """Lush billowing smooth-shaded cloud banks cradling the Citadel & all 3 satellite islets."""
    bm = bmesh.new()
    mat_list = [
        mats["cloud_white"],  # 0
        mats["cloud_warm"],   # 1
    ]

    cx, cy, cz = CITADEL_CX, CITADEL_Y, CITADEL_CZ

    # Grand Citadel outer billowing cloud collar (24 overlapping smooth puffs)
    for i in range(24):
        ang = 2.0 * math.pi * i / 24.0
        # Keep clear of North Hangar runway and South Dive Ring sightline
        r = CITADEL_RADIUS + 4.0 + 7.5 * math.sin(3.0 * ang + 0.4)
        px = cx + r * math.cos(ang)
        pz = cz + r * math.sin(ang)
        py = cy - 7.5 + 2.8 * math.cos(5.0 * ang)
        rx = 16.0 + 4.5 * math.sin(2.0 * ang)
        ry = 8.2 + 2.2 * math.cos(4.0 * ang)
        rz = 15.0 + 4.0 * math.cos(3.0 * ang)
        add_ellipsoid_gltf(bm, (px, py, pz), (rx, ry, rz), u_segs=8, v_segs=4, mat_idx=0)

    # Lower secondary cloud shelf beneath the Citadel underside (6 large puffs)
    for i in range(6):
        ang = 2.0 * math.pi * i / 6.0 + 0.5
        px = cx + 48.0 * math.cos(ang)
        pz = cz + 48.0 * math.sin(ang)
        add_ellipsoid_gltf(bm, (px, cy - 23.0, pz), (22.0, 9.5, 20.0), u_segs=8, v_segs=4, mat_idx=0)

    # Satellite Islet cloud cradles (8 puffs each; warm sunset tint on Volcano East Islet)
    islet_clouds = [
        (ISLET_WEST, 30.0, 0),
        (ISLET_EAST, 30.0, 1),
        (ISLET_SOUTH, 32.0, 0),
    ]
    for (ix, iy, iz), rad, mat_idx in islet_clouds:
        for i in range(8):
            ang = 2.0 * math.pi * i / 8.0 + 0.2
            px = ix + (rad + 2.0) * math.cos(ang)
            pz = iz + (rad + 2.0) * math.sin(ang)
            py = iy - 6.5 + 1.8 * math.sin(3.0 * ang)
            add_ellipsoid_gltf(bm, (px, py, pz), (12.5, 6.2, 11.8), u_segs=8, v_segs=4, mat_idx=mat_idx)

    finalize_mesh("MegaSky_BillowingCloudBanks", bm, mat_list, smooth=True)


def build_cherry_blossom_groves(mats: dict[str, bpy.types.Material]) -> None:
    """16 blooming pastel cherry blossom trees dotting the Citadel gardens & satellite islets."""
    bm = bmesh.new()
    mat_list = [
        mats["tree_trunk"],    # 0
        mats["blossom_pink"],  # 1
        mats["blossom_light"], # 2
    ]

    trees = [
        # Grand Sky Citadel emerald gardens (10 trees)
        ((-42.0, CITADEL_Y, -42.0), 1.35, 0.4),
        ((42.0, CITADEL_Y, -42.0), 1.30, 1.7),
        ((-52.0, CITADEL_Y, -68.0), 1.25, 2.5),
        ((52.0, CITADEL_Y, -68.0), 1.28, 0.9),
        ((-48.0, CITADEL_Y, -128.0), 1.22, 3.1),
        ((48.0, CITADEL_Y, -128.0), 1.26, 4.2),
        ((-28.0, CITADEL_Y, -24.0), 1.18, 1.2),
        ((28.0, CITADEL_Y, -24.0), 1.20, 5.1),
        ((-74.0, CITADEL_Y, -82.0), 1.32, 2.0),
        ((74.0, CITADEL_Y, -82.0), 1.30, 3.8),
        # Satellite Cloud Islets (2 trees each)
        ((ISLET_WEST[0] - 14.0, ISLET_WEST[1], ISLET_WEST[2] + 10.0), 1.15, 0.8),
        ((ISLET_WEST[0] + 12.0, ISLET_WEST[1], ISLET_WEST[2] + 13.0), 1.10, 2.9),
        ((ISLET_EAST[0] - 12.0, ISLET_EAST[1], ISLET_EAST[2] + 12.0), 1.15, 1.5),
        ((ISLET_EAST[0] + 14.0, ISLET_EAST[1], ISLET_EAST[2] + 9.0), 1.12, 4.1),
        ((ISLET_SOUTH[0] - 16.0, ISLET_SOUTH[1], ISLET_SOUTH[2] - 8.0), 1.20, 0.6),
        ((ISLET_SOUTH[0] + 16.0, ISLET_SOUTH[1], ISLET_SOUTH[2] - 8.0), 1.18, 3.4),
    ]

    for pos, scale, yaw in trees:
        add_cherry_tree(bm, pos, scale, yaw, mat_trunk=0, mat_pink=1, mat_light=2)

    finalize_mesh("MegaSky_CherryBlossomGroves", bm, mat_list, smooth=True)


# ---------------------------------------------------------------------------
# 5. Sky Citadel Star Launch Cannons
# ---------------------------------------------------------------------------


def build_star_cannons(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    """Build gilded celestial Star Launch Cannons matching the manifest anchors."""
    mat_list = [
        mats["marble"],      # 0
        mats["gold"],        # 1
        mats["gold_glow"],   # 2
        mats["cannon_body"], # 3
        mats["cyan_glow"],   # 4
    ]

    for cannon in manifest["cannons"]:
        bm = bmesh.new()
        cx, cy, cz = cannon["position"]
        d = Vector(normalize3(tuple(cannon["direction"])))

        # Octagonal marble & gold bastion pedestal
        add_frustum_gltf(bm, (cx, cy - 2.2, cz), 7.8, 6.8, 2.2, segs=8, mat_idx=0)
        add_frustum_gltf(bm, (cx, cy, cz), 5.6, 4.8, 1.1, segs=8, mat_idx=1)

        # Twin swivel yoke stanchions
        horiz = Vector((d.x, 0.0, d.z))
        if horiz.length < 1e-4:
            horiz = Vector((0.0, 0.0, 1.0))
        horiz.normalize()
        right = Vector((-horiz.z, 0.0, horiz.x))
        pivot = Vector((cx, cy + 3.2, cz))
        for side in (-1.0, 1.0):
            st = pivot + right * (side * 2.5)
            add_box_gltf(bm, (st.x, cy + 2.0, st.z), (1.0, 3.4, 2.0), mat_idx=1, yaw_rad=math.atan2(horiz.x, horiz.z))

        # Flared Star Launch Cannon barrel pointing along `direction`
        b_back = pivot - d * 2.4
        b_mid = pivot + d * 2.5
        b_muzzle = pivot + d * 7.2
        add_oriented_cylinder_gltf(bm, tuple(b_back), tuple(b_mid), 2.0, 2.4, segs=12, mat_idx=3)
        add_oriented_cylinder_gltf(bm, tuple(b_mid), tuple(b_muzzle), 2.4, 2.8, segs=12, mat_idx=3)
        # Golden barrel bands & radiant muzzle halo
        add_oriented_torus_gltf(bm, tuple(pivot + d * 1.2), tuple(d), 2.35, 0.35, major_segs=12, minor_segs=5, mat_idx=1)
        add_oriented_torus_gltf(bm, tuple(b_muzzle), tuple(d), 2.85, 0.48, major_segs=14, minor_segs=6, mat_idx=2)
        add_oriented_cylinder_gltf(bm, tuple(pivot + d * 6.5), tuple(b_muzzle + d * 0.25), 2.05, 2.05, segs=10, mat_idx=4)

        # Signature golden star emblems on left & right barrel flanks
        for side in (-1.0, 1.0):
            s_pos = pivot + d * 2.2 + right * (side * 2.55)
            add_star_3d_gltf(bm, tuple(s_pos), 1.4, 0.58, 0.35, points=5, mat_idx=2, normal=tuple(right * side))

        finalize_mesh(
            cannon["id"],
            bm,
            mat_list,
            smooth=False,
            extras={
                "zone": cannon["zone"],
                "launch_velocity": float(cannon["launch_velocity"]),
                "direction": list(cannon["direction"]),
            },
        )


# ---------------------------------------------------------------------------
# 6. 16 Floating Golden Sky Boost Rings (y = 85..185 m)
# ---------------------------------------------------------------------------


def build_sky_boost_rings(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    """Build all 16 Floating Golden Sky Boost Rings strung gracefully across the Mega Island skies."""
    mat_list = [
        mats["gold"],       # 0
        mats["gold_glow"],  # 1
        mats["cyan_glow"],  # 2
    ]

    for ring in manifest["sky_rings"]:
        bm = bmesh.new()
        pos = tuple(ring["position"])
        normal = tuple(ring["direction"])
        rad = float(ring["radius"])

        u, v, _n = add_oriented_torus_gltf(
            bm, pos, normal, rad, 0.92, major_segs=12, minor_segs=5, mat_idx=0
        )
        add_oriented_torus_gltf(
            bm, pos, normal, rad - 0.95, 0.36, major_segs=12, minor_segs=4, mat_idx=2
        )

        # 4 cardinal golden wing-star crests around each sky ring
        cv = Vector(pos)
        for k in range(4):
            ang = k * math.pi * 0.5
            radial = u * math.cos(ang) + v * math.sin(ang)
            tip_base = cv + radial * (rad + 0.7)
            add_crystal_shard(
                bm,
                (tip_base.x, tip_base.y, tip_base.z),
                (radial.x, radial.y, radial.z),
                length=2.8,
                radius=0.72,
                mat_idx=1,
                sides=4,
            )

        finalize_mesh(
            ring["id"],
            bm,
            mat_list,
            smooth=True,
            extras={
                "ring_index": int(ring["index"]),
                "radius": rad,
                "boost_impulse": float(ring["boost_impulse"]),
                "direction": list(ring["direction"]),
            },
        )


# ---------------------------------------------------------------------------
# 7. Gameplay Interactive Nodes (Boost Pads, Ramps, Rails, Switches, Crates, Updrafts, Spawns)
# ---------------------------------------------------------------------------


def build_boost_pad_nodes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    mat_list = [mats["hangar_trim"], mats["boost_glow"], mats["gold"]]
    for pad in manifest["boost_pads"]:
        bm = bmesh.new()
        w, h, length = pad["size"]
        dx, _, dz = pad["direction"]
        yaw = math.atan2(dx, dz)
        add_box_gltf(bm, (0.0, 0.0, 0.0), (w, h, length), mat_idx=0, yaw_rad=yaw)
        add_box_gltf(bm, (0.0, h * 0.45, 0.0), (w * 0.78, h * 0.35, length * 0.84), mat_idx=1, yaw_rad=yaw)
        finalize_mesh(
            pad["id"],
            bm,
            mat_list,
            location=tuple(pad["position"]),
            smooth=False,
            extras={
                "zone": pad["zone"],
                "impulse": float(pad["impulse"]),
                "size": list(pad["size"]),
                "direction": list(pad["direction"]),
            },
        )


def build_ramp_nodes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    mat_list = [mats["ramp_body"], mats["gold_glow"]]
    for ramp in manifest["ramps"]:
        bm = bmesh.new()
        add_wedge_ramp_gltf(
            bm,
            (0.0, 0.0, 0.0),
            tuple(ramp["size"]),
            tuple(ramp["direction"]),
            mat_body=0,
            mat_trim=1,
        )
        finalize_mesh(
            ramp["id"],
            bm,
            mat_list,
            location=tuple(ramp["position"]),
            smooth=False,
            extras={
                "zone": ramp["zone"],
                "launch_velocity": float(ramp["launch_velocity"]),
                "size": list(ramp["size"]),
                "direction": list(ramp["direction"]),
            },
        )


def build_rail_nodes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    """Build glowing Sky-Rail Halo Grind Rails (`Rail_MegaSky_*`) with light-crystal pylons."""
    mat_list = [mats["rail_glow"], mats["gold"]]
    for rail in manifest["rails"]:
        bm = bmesh.new()
        pts = [tuple(p) for p in rail["points"]]
        for i in range(len(pts) - 1):
            add_oriented_cylinder_gltf(
                bm, pts[i], pts[i + 1], 0.38, 0.38, segs=6, mat_idx=0, cap_start=(i == 0), cap_end=(i == len(pts) - 2)
            )
        # Floating golden halo anchor rings every 2 control points
        for i in range(0, len(pts), 2):
            px, py, pz = pts[i]
            add_frustum_gltf(bm, (px, py - 2.2, pz), 0.12, 0.52, 2.0, segs=6, mat_idx=1)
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


def build_switch_nodes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    mat_list = [mats["gold"], mats["switch_emerald"]]
    for sw in manifest["switches"]:
        bm = bmesh.new()
        rad = float(sw["radius"])
        add_frustum_gltf(bm, (0.0, 0.0, 0.0), rad, rad * 0.92, 0.32, segs=10, mat_idx=0)
        add_frustum_gltf(bm, (0.0, 0.32, 0.0), rad * 0.74, rad * 0.70, 0.24, segs=10, mat_idx=1)
        finalize_mesh(
            sw["id"],
            bm,
            mat_list,
            location=tuple(sw["position"]),
            smooth=False,
            extras={
                "zone": sw["zone"],
                "action": sw["action"],
                "radius": rad,
            },
        )


def build_destructible_nodes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    mat_list = [mats["relic_crate"], mats["gold_glow"]]
    for item in manifest["destructibles"]:
        bm = bmesh.new()
        sx, sy, sz = item["size"]
        add_box_gltf(bm, (0.0, sy * 0.5, 0.0), (sx, sy, sz), mat_idx=0)
        add_box_gltf(bm, (0.0, sy * 0.5, 0.0), (sx * 1.05, sy * 0.22, sz * 1.05), mat_idx=1)
        finalize_mesh(
            item["id"],
            bm,
            mat_list,
            location=tuple(item["position"]),
            smooth=False,
            extras={
                "zone": item["zone"],
                "hp": float(item["hp"]),
                "reward_tier": item["reward_tier"],
            },
        )


def build_updraft_nodes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    mat_list = [mats["gold"], mats["cyan_glow"]]
    for upd in manifest["updrafts"]:
        bm = bmesh.new()
        rad = float(upd["radius"])
        add_oriented_torus_gltf(bm, (0.0, 0.4, 0.0), (0.0, 1.0, 0.0), rad * 0.62, 0.42, major_segs=14, minor_segs=5, mat_idx=0)
        add_oriented_torus_gltf(bm, (0.0, 4.5, 0.0), (0.0, 1.0, 0.0), rad * 0.48, 0.22, major_segs=12, minor_segs=4, mat_idx=1)
        add_oriented_torus_gltf(bm, (0.0, 11.0, 0.0), (0.0, 1.0, 0.0), rad * 0.56, 0.20, major_segs=12, minor_segs=4, mat_idx=1)
        finalize_mesh(
            upd["id"],
            bm,
            mat_list,
            location=tuple(upd["position"]),
            smooth=True,
            extras={
                "zone": upd["zone"],
                "radius": rad,
                "height": float(upd["height"]),
                "lift_velocity": float(upd["lift_velocity"]),
            },
        )


def build_item_spawn_nodes(manifest: dict[str, Any]) -> None:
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
# Authoritative Manifest Builder (Exact glTF +Y up anchors)
# ---------------------------------------------------------------------------


def build_sky_ring_circuit() -> list[dict[str, Any]]:
    """Build the exact 16 Floating Golden Sky Boost Rings (y = 85..185 m) forming a
    continuous high-altitude flight highway across all major Mega Island landmarks."""
    waypoints = [
        ("SkyRing_01_VolcanoUpdraftRise", (415.0, 162.0, -345.0), 10.5, 42.0, "volcano_updraft", "east_islet"),
        ("SkyRing_02_VolcanoRidgeGlide", (310.0, 172.0, -265.0), 10.0, 40.0, "volcano_updraft", "east_islet"),
        ("SkyRing_03_EastIsletApproach", (125.0, 178.0, -145.0), 10.0, 38.0, "east_islet", "sky_citadel"),
        ("SkyRing_04_CitadelCrownNorth", (0.0, 180.0, -242.0), 10.5, 42.0, "sky_citadel", "glacier_ski_jump"),
        ("SkyRing_05_GlacierApproach", (0.0, 168.0, -360.0), 10.0, 40.0, "sky_citadel", "glacier_ski_jump"),
        ("SkyRing_06_GlacierSkiJump", (-20.0, 152.0, -495.0), 10.5, 42.0, "glacier_ski_jump", "west_forest_islet"),
        ("SkyRing_07_ForestCanopyHigh", (-265.0, 156.0, -420.0), 10.0, 40.0, "glacier_ski_jump", "west_forest_islet"),
        ("SkyRing_08_WestIsletHalo", (-345.0, 146.0, -185.0), 10.0, 40.0, "west_forest_islet", "western_mesa_cliff"),
        ("SkyRing_09_MesaCanyonEntry", (-455.0, 142.0, 75.0), 10.0, 40.0, "west_forest_islet", "western_mesa_cliff"),
        ("SkyRing_10_WesternMesaCliff", (-470.0, 140.0, 335.0), 10.5, 42.0, "western_mesa_cliff", "harbor_lighthouse"),
        ("SkyRing_11_MeadowsHorizon", (-185.0, 118.0, 445.0), 10.0, 38.0, "western_mesa_cliff", "harbor_lighthouse"),
        ("SkyRing_12_SouthMeadowsArc", (165.0, 104.0, 455.0), 10.0, 38.0, "meadows", "harbor_lighthouse"),
        ("SkyRing_13_HarborLighthouse", (445.0, 92.0, 335.0), 10.5, 42.0, "harbor_lighthouse", "city_spire"),
        ("SkyRing_14_HarborAscent", (340.0, 108.0, 155.0), 10.0, 40.0, "harbor_lighthouse", "city_spire"),
        ("SkyRing_15_CitySpireOrbit", (115.0, 128.0, 35.0), 10.5, 42.0, "city_spire", "volcano_updraft"),
        ("SkyRing_16_SouthCitadelClimb", (215.0, 148.0, -110.0), 10.0, 42.0, "city_spire", "volcano_updraft"),
    ]

    rings: list[dict[str, Any]] = []
    count = len(waypoints)
    for idx, (ring_id, pos, radius, impulse, c_from, c_to) in enumerate(waypoints):
        nxt = waypoints[(idx + 1) % count][1]
        tangent = normalize3((nxt[0] - pos[0], nxt[1] - pos[1], nxt[2] - pos[2]))
        ground_y = terrain_height(pos[0], pos[2])
        clearance = pos[1] - ground_y
        if not (85.0 <= pos[1] <= 185.0):
            raise ValueError(f"{ring_id} altitude {pos[1]} outside 85..185 m band")
        if clearance < 22.0:
            raise ValueError(f"{ring_id} terrain clearance too low: {clearance:.1f} m")
        rings.append(
            {
                "id": ring_id,
                "index": idx + 1,
                "position": round3(pos),
                "direction": round3(tangent, 4),
                "radius": radius,
                "boost_impulse": impulse,
                "connects_from": c_from,
                "connects_to": c_to,
                "terrain_clearance_m": round(clearance, 2),
            }
        )
    return rings


def build_manifest_spec() -> dict[str, Any]:
    """Assemble the complete glTF +Y up gameplay & landmark manifest for `sky_citadel.json`."""
    # Parabolic bridge helper for matching Halo Grind Rails alongside each Rainbow Bridge
    def bridge_rail_points(
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        arch_h: float,
        side_offset: float,
        steps: int = 6,
    ) -> list[list[float]]:
        v0, v1 = Vector(p0), Vector(p1)
        horiz = Vector((v1.x - v0.x, 0.0, v1.z - v0.z)).normalized()
        right = Vector((-horiz.z, 0.0, horiz.x))
        pts = []
        for i in range(steps + 1):
            t = i / steps
            p = v0.lerp(v1, t)
            p.y += arch_h * 4.0 * t * (1.0 - t) + 2.4
            p += right * side_offset
            pts.append(round3((p.x, p.y, p.z)))
        return pts

    # Citadel Halo Grind Rail sweeping around the East rim toward the Radiant Sky-Dive Ring
    citadel_halo_pts = []
    for deg in (-35.0, -10.0, 15.0, 40.0, 62.0, 80.0):
        ang = math.radians(deg)
        r = 86.0
        px = CITADEL_CX + r * math.cos(ang)
        pz = CITADEL_CZ + r * math.sin(ang)
        py = CITADEL_Y + 3.2 + 3.0 * math.sin((deg + 35.0) / 115.0 * math.pi)
        citadel_halo_pts.append(round3((px, py, pz)))

    west_rail_pts = bridge_rail_points(
        (-82.0, CITADEL_Y + 0.1, -118.0), (-160.0, ISLET_WEST[1] + 0.1, -150.0), 8.2, 6.8
    )
    east_rail_pts = bridge_rail_points(
        (82.0, CITADEL_Y + 0.1, -122.0), (168.0, ISLET_EAST[1] + 0.1, -165.0), 8.6, -6.8
    )
    south_rail_pts = bridge_rail_points(
        (0.0, CITADEL_Y - 0.1, 2.0), (0.0, ISLET_SOUTH[1] + 0.1, 115.0), 10.2, 7.2
    )

    sky_rings = build_sky_ring_circuit()

    return {
        "region": "sky_citadel",
        "model": "models/mega/sky_citadel.glb",
        "coordinate_system": "gltf_yup_meters",
        "elevation_range": [145.0, 195.0],
        "zones": {
            "grand_sky_citadel": {
                "center": [CITADEL_CX, CITADEL_Y, CITADEL_CZ],
                "radius": CITADEL_RADIUS,
                "elevation_range": [165.0, 195.0],
            },
            "sky_vault_hangar": {
                "center": [HANGAR_X, HANGAR_Y, HANGAR_Z],
                "size": [44.0, 20.0, 64.0],
            },
            "west_forest_islet": {
                "center": list(ISLET_WEST),
                "radius": 30.0,
                "over_biome": "forest",
                "biome_center": [BIOME_CENTERS["forest"][0], BIOME_CENTERS["forest"][1]],
            },
            "east_volcano_islet": {
                "center": list(ISLET_EAST),
                "radius": 30.0,
                "over_biome": "volcano",
                "biome_center": [BIOME_CENTERS["volcano"][0], BIOME_CENTERS["volcano"][1]],
            },
            "south_city_islet": {
                "center": list(ISLET_SOUTH),
                "radius": 32.0,
                "over_biome": "city_meadows",
                "biome_center": [BIOME_CENTERS["city"][0], BIOME_CENTERS["city"][1]],
            },
        },
        "garages": [
            {
                "id": "Garage_MegaSky_VaultHangar",
                "anchor_key": "sky_vault_hangar",
                "biome": "sky_citadel",
                "position": [HANGAR_X, HANGAR_Y, HANGAR_Z],
                "size": [44.0, 19.0, 42.0],
                "facing": [0.0, 0.0, -1.0],
                "entrance_south": [HANGAR_X, HANGAR_Y, HANGAR_Z + 18.0],
                "runway_exit_north": [HANGAR_X, HANGAR_Y, HANGAR_Z - 57.0],
                "turntable_bays": [
                    [HANGAR_X - 11.0, HANGAR_Y + 0.48, HANGAR_Z],
                    [HANGAR_X, HANGAR_Y + 0.48, HANGAR_Z],
                    [HANGAR_X + 11.0, HANGAR_Y + 0.48, HANGAR_Z],
                ],
                "rare_machine_slots": 3,
            }
        ],
        "cannons": [
            {
                "id": "Cannon_MegaSky_CitadelStar",
                "zone": "grand_sky_citadel",
                "position": list(CANNON_CITADEL_POS),
                "direction": round3(normalize3((-0.62, 0.42, 0.66)), 4),
                "launch_velocity": 96.0,
                "target_hint": "cross_island_western_mesa_and_city_sky",
            },
            {
                "id": "Cannon_MegaSky_SouthReturn",
                "zone": "south_city_islet",
                "position": list(CANNON_SOUTH_POS),
                "direction": round3(normalize3((0.12, 0.46, -0.88)), 4),
                "launch_velocity": 68.0,
                "target_hint": "sky_citadel_dive_ring_return",
            },
        ],
        "boost_pads": [
            {
                "id": "BoostPad_MegaSky_DiveRunway",
                "zone": "grand_sky_citadel",
                "position": [0.0, CITADEL_Y + 1.62, -26.0],
                "size": [8.5, 0.24, 12.0],
                "impulse": 34.0,
                "direction": [0.0, 0.0, 1.0],
            },
            {
                "id": "BoostPad_MegaSky_HangarRunway",
                "zone": "sky_vault_hangar",
                "position": [HANGAR_X, HANGAR_Y + 0.16, HANGAR_Z - 36.0],
                "size": [9.0, 0.24, 13.0],
                "impulse": 36.0,
                "direction": [0.0, 0.0, -1.0],
            },
            {
                "id": "BoostPad_MegaSky_NorthPromenade",
                "zone": "grand_sky_citadel",
                "position": [0.0, CITADEL_Y + 1.15, -126.0],
                "size": [8.0, 0.22, 10.0],
                "impulse": 28.0,
                "direction": [0.0, 0.0, -1.0],
            },
            {
                "id": "BoostPad_MegaSky_WestBridgeApproach",
                "zone": "grand_sky_citadel",
                "position": [-66.0, CITADEL_Y + 0.65, -110.0],
                "size": [7.5, 0.22, 10.0],
                "impulse": 30.0,
                "direction": round3(normalize3((-0.92, 0.0, -0.39)), 4),
            },
            {
                "id": "BoostPad_MegaSky_EastBridgeApproach",
                "zone": "grand_sky_citadel",
                "position": [66.0, CITADEL_Y + 0.65, -114.0],
                "size": [7.5, 0.22, 10.0],
                "impulse": 30.0,
                "direction": round3(normalize3((0.90, 0.0, -0.44)), 4),
            },
            {
                "id": "BoostPad_MegaSky_WestIslet",
                "zone": "west_forest_islet",
                "position": [ISLET_WEST[0] + 6.0, ISLET_WEST[1] + 0.42, ISLET_WEST[2] + 4.0],
                "size": [7.0, 0.22, 9.5],
                "impulse": 30.0,
                "direction": round3(normalize3((-0.78, 0.0, -0.62)), 4),
            },
            {
                "id": "BoostPad_MegaSky_EastIslet",
                "zone": "east_volcano_islet",
                "position": [ISLET_EAST[0] - 6.0, ISLET_EAST[1] + 0.42, ISLET_EAST[2] + 4.0],
                "size": [7.0, 0.22, 9.5],
                "impulse": 30.0,
                "direction": round3(normalize3((0.78, 0.0, -0.62)), 4),
            },
            {
                "id": "BoostPad_MegaSky_SouthIslet",
                "zone": "south_city_islet",
                "position": [ISLET_SOUTH[0], ISLET_SOUTH[1] + 0.42, ISLET_SOUTH[2] - 8.0],
                "size": [8.0, 0.22, 10.0],
                "impulse": 32.0,
                "direction": [0.0, 0.0, 1.0],
            },
        ],
        "ramps": [
            {
                "id": "Ramp_MegaSky_DiveLaunch",
                "zone": "grand_sky_citadel",
                "position": [0.0, CITADEL_Y + 3.2, -13.0],
                "size": [12.0, 3.4, 14.0],
                "launch_velocity": 36.0,
                "direction": [0.0, 0.0, 1.0],
            },
            {
                "id": "Ramp_MegaSky_HangarCliffDrop",
                "zone": "sky_vault_hangar",
                "position": [HANGAR_X, HANGAR_Y + 1.5, HANGAR_Z - 52.0],
                "size": [12.0, 2.8, 10.0],
                "launch_velocity": 38.0,
                "direction": [0.0, 0.0, -1.0],
            },
            {
                "id": "Ramp_MegaSky_WestIsletGlide",
                "zone": "west_forest_islet",
                "position": [ISLET_WEST[0] - 18.0, ISLET_WEST[1] + 1.5, ISLET_WEST[2] - 10.0],
                "size": [9.0, 2.6, 11.0],
                "launch_velocity": 34.0,
                "direction": round3(normalize3((-0.85, 0.0, -0.52)), 4),
            },
            {
                "id": "Ramp_MegaSky_EastIsletGlide",
                "zone": "east_volcano_islet",
                "position": [ISLET_EAST[0] + 18.0, ISLET_EAST[1] + 1.5, ISLET_EAST[2] - 10.0],
                "size": [9.0, 2.6, 11.0],
                "launch_velocity": 34.0,
                "direction": round3(normalize3((0.84, 0.0, -0.54)), 4),
            },
            {
                "id": "Ramp_MegaSky_SouthIsletGlide",
                "zone": "south_city_islet",
                "position": [ISLET_SOUTH[0], ISLET_SOUTH[1] + 1.5, ISLET_SOUTH[2] + 24.0],
                "size": [10.0, 2.8, 12.0],
                "launch_velocity": 36.0,
                "direction": [0.0, 0.0, 1.0],
            },
        ],
        "rails": [
            {
                "id": "Rail_MegaSky_CitadelHalo",
                "zone": "grand_sky_citadel",
                "points": citadel_halo_pts,
            },
            {
                "id": "Rail_MegaSky_WestBridge",
                "zone": "west_forest_islet",
                "points": west_rail_pts,
            },
            {
                "id": "Rail_MegaSky_EastBridge",
                "zone": "east_volcano_islet",
                "points": east_rail_pts,
            },
            {
                "id": "Rail_MegaSky_SouthBridge",
                "zone": "south_city_islet",
                "points": south_rail_pts,
            },
        ],
        "switches": [
            {
                "id": "Switch_MegaSky_VaultTurntable",
                "zone": "sky_vault_hangar",
                "position": [HANGAR_X, HANGAR_Y + 0.08, HANGAR_Z + 22.0],
                "radius": 2.4,
                "action": "cycle_sky_vault_rare_turntables",
            },
            {
                "id": "Switch_MegaSky_CathedralChime",
                "zone": "grand_sky_citadel",
                "position": [CITADEL_CX, CITADEL_PLAZA_Y + 0.08, CITADEL_CZ + 34.0],
                "radius": 2.4,
                "action": "surge_sky_rings_and_spawn_jackpot",
            },
        ],
        "destructibles": [
            {
                "id": "Destructible_MegaSky_ColonnadeWest01",
                "zone": "grand_sky_citadel",
                "position": [-60.0, CITADEL_Y + 0.5, -72.0],
                "size": [2.6, 2.6, 2.6],
                "hp": 35.0,
                "reward_tier": "rare_patches",
            },
            {
                "id": "Destructible_MegaSky_ColonnadeEast01",
                "zone": "grand_sky_citadel",
                "position": [60.0, CITADEL_Y + 0.5, -72.0],
                "size": [2.6, 2.6, 2.6],
                "hp": 35.0,
                "reward_tier": "rare_patches",
            },
            {
                "id": "Destructible_MegaSky_HangarFlankW",
                "zone": "sky_vault_hangar",
                "position": [-15.5, HANGAR_Y + 0.08, HANGAR_Z + 12.0],
                "size": [2.8, 2.8, 2.8],
                "hp": 40.0,
                "reward_tier": "solar_box_bonus",
            },
            {
                "id": "Destructible_MegaSky_HangarFlankE",
                "zone": "sky_vault_hangar",
                "position": [15.5, HANGAR_Y + 0.08, HANGAR_Z + 12.0],
                "size": [2.8, 2.8, 2.8],
                "hp": 40.0,
                "reward_tier": "solar_box_bonus",
            },
            {
                "id": "Destructible_MegaSky_WestIsletRelic",
                "zone": "west_forest_islet",
                "position": [ISLET_WEST[0] + 10.0, ISLET_WEST[1] + 0.35, ISLET_WEST[2] - 12.0],
                "size": [2.6, 2.6, 2.6],
                "hp": 35.0,
                "reward_tier": "rare_patches",
            },
            {
                "id": "Destructible_MegaSky_EastIsletRelic",
                "zone": "east_volcano_islet",
                "position": [ISLET_EAST[0] - 10.0, ISLET_EAST[1] + 0.35, ISLET_EAST[2] - 12.0],
                "size": [2.6, 2.6, 2.6],
                "hp": 35.0,
                "reward_tier": "rare_patches",
            },
        ],
        "item_spawns": [
            # Cathedral & Citadel Jackpots
            {
                "id": "PatchSpawn_MegaSky_CathedralJackpot",
                "zone": "grand_sky_citadel",
                "position": [CITADEL_CX, CITADEL_DAIS_Y + 1.2, CITADEL_CZ],
                "category": "box",
                "preferred_item": "solar_box",
            },
            {
                "id": "PatchSpawn_MegaSky_ColonnadeWestBox",
                "zone": "grand_sky_citadel",
                "position": [-64.0, CITADEL_Y + 1.4, -90.0],
                "category": "box",
                "preferred_item": "solar_box",
            },
            {
                "id": "PatchSpawn_MegaSky_ColonnadeEastBox",
                "zone": "grand_sky_citadel",
                "position": [64.0, CITADEL_Y + 1.4, -90.0],
                "category": "box",
                "preferred_item": "solar_box",
            },
            # 3 Rare Parked Machine Pads on Sky-Vault Floating Hangar Turntables
            {
                "id": "PatchSpawn_MegaSky_HangarBayWest",
                "zone": "sky_vault_hangar",
                "position": [HANGAR_X - 11.0, HANGAR_Y + 0.9, HANGAR_Z],
                "category": "machine_pad",
                "preferred_item": "rare_celestial",
            },
            {
                "id": "PatchSpawn_MegaSky_HangarBayCenter",
                "zone": "sky_vault_hangar",
                "position": [HANGAR_X, HANGAR_Y + 0.9, HANGAR_Z],
                "category": "machine_pad",
                "preferred_item": "legendary_star",
            },
            {
                "id": "PatchSpawn_MegaSky_HangarBayEast",
                "zone": "sky_vault_hangar",
                "position": [HANGAR_X + 11.0, HANGAR_Y + 0.9, HANGAR_Z],
                "category": "machine_pad",
                "preferred_item": "rare_glide",
            },
            # Stat patches around Cathedral Reflecting Pools & Gardens
            {
                "id": "PatchSpawn_MegaSky_PatchNW",
                "zone": "grand_sky_citadel",
                "position": [-28.0, CITADEL_PLAZA_Y + 1.1, -118.0],
                "category": "stat_patch",
                "preferred_item": "glide",
            },
            {
                "id": "PatchSpawn_MegaSky_PatchNE",
                "zone": "grand_sky_citadel",
                "position": [28.0, CITADEL_PLAZA_Y + 1.1, -118.0],
                "category": "stat_patch",
                "preferred_item": "top_speed",
            },
            {
                "id": "PatchSpawn_MegaSky_PatchSW",
                "zone": "grand_sky_citadel",
                "position": [-28.0, CITADEL_PLAZA_Y + 1.1, -62.0],
                "category": "stat_patch",
                "preferred_item": "boost",
            },
            {
                "id": "PatchSpawn_MegaSky_PatchSE",
                "zone": "grand_sky_citadel",
                "position": [28.0, CITADEL_PLAZA_Y + 1.1, -62.0],
                "category": "stat_patch",
                "preferred_item": "charge",
            },
            {
                "id": "PatchSpawn_MegaSky_PromenadeLeft",
                "zone": "grand_sky_citadel",
                "position": [-6.5, CITADEL_Y + 2.2, -40.0],
                "category": "stat_patch",
                "preferred_item": "glide",
            },
            {
                "id": "PatchSpawn_MegaSky_PromenadeRight",
                "zone": "grand_sky_citadel",
                "position": [6.5, CITADEL_Y + 2.2, -40.0],
                "category": "stat_patch",
                "preferred_item": "boost",
            },
            # Satellite Cloud Islet Boxes & Rare Patches
            {
                "id": "PatchSpawn_MegaSky_WestIsletBox",
                "zone": "west_forest_islet",
                "position": [ISLET_WEST[0], ISLET_WEST[1] + 1.2, ISLET_WEST[2] - 6.0],
                "category": "box",
                "preferred_item": "solar_box",
            },
            {
                "id": "PatchSpawn_MegaSky_WestIsletPatch",
                "zone": "west_forest_islet",
                "position": [ISLET_WEST[0] - 8.0, ISLET_WEST[1] + 1.1, ISLET_WEST[2] + 8.0],
                "category": "stat_patch",
                "preferred_item": "glide",
            },
            {
                "id": "PatchSpawn_MegaSky_EastIsletBox",
                "zone": "east_volcano_islet",
                "position": [ISLET_EAST[0], ISLET_EAST[1] + 1.2, ISLET_EAST[2] - 7.0],
                "category": "box",
                "preferred_item": "solar_box",
            },
            {
                "id": "PatchSpawn_MegaSky_EastIsletPatch",
                "zone": "east_volcano_islet",
                "position": [ISLET_EAST[0] + 8.0, ISLET_EAST[1] + 1.1, ISLET_EAST[2] + 8.0],
                "category": "stat_patch",
                "preferred_item": "top_speed",
            },
            {
                "id": "PatchSpawn_MegaSky_SouthIsletBox",
                "zone": "south_city_islet",
                "position": [ISLET_SOUTH[0], ISLET_SOUTH[1] + 1.8, ISLET_SOUTH[2] + 9.0],
                "category": "box",
                "preferred_item": "solar_box",
            },
            {
                "id": "PatchSpawn_MegaSky_SouthIsletPatchW",
                "zone": "south_city_islet",
                "position": [ISLET_SOUTH[0] - 11.0, ISLET_SOUTH[1] + 1.1, ISLET_SOUTH[2] + 2.0],
                "category": "stat_patch",
                "preferred_item": "turn",
            },
            {
                "id": "PatchSpawn_MegaSky_SouthIsletPatchE",
                "zone": "south_city_islet",
                "position": [ISLET_SOUTH[0] + 11.0, ISLET_SOUTH[1] + 1.1, ISLET_SOUTH[2] + 2.0],
                "category": "stat_patch",
                "preferred_item": "boost",
            },
            {
                "id": "PatchSpawn_MegaSky_DiveRingApex",
                "zone": "grand_sky_citadel",
                "position": [DIVE_RING_POS[0], DIVE_RING_POS[1], DIVE_RING_POS[2]],
                "category": "stat_patch",
                "preferred_item": "all_up",
            },
        ],
        "updrafts": [
            {
                "id": "Updraft_MegaSky_WestIslet",
                "zone": "west_forest_islet",
                "position": [ISLET_WEST[0] - 22.0, ISLET_WEST[1] - 4.0, ISLET_WEST[2] + 18.0],
                "radius": 11.0,
                "height": 42.0,
                "lift_velocity": 32.0,
            },
            {
                "id": "Updraft_MegaSky_EastIslet",
                "zone": "east_volcano_islet",
                "position": [ISLET_EAST[0] + 22.0, ISLET_EAST[1] - 4.0, ISLET_EAST[2] + 18.0],
                "radius": 11.0,
                "height": 42.0,
                "lift_velocity": 34.0,
            },
            {
                "id": "Updraft_MegaSky_SouthIslet",
                "zone": "south_city_islet",
                "position": [ISLET_SOUTH[0] + 24.0, ISLET_SOUTH[1] - 4.0, ISLET_SOUTH[2] - 16.0],
                "radius": 12.0,
                "height": 44.0,
                "lift_velocity": 32.0,
            },
        ],
        "landmarks": [
            {
                "id": "Landmark_MegaSky_GrandCitadel",
                "name": "Grand Floating Sky Citadel",
                "position": [CITADEL_CX, CITADEL_Y, CITADEL_CZ],
                "radius": CITADEL_RADIUS,
            },
            {
                "id": "Landmark_MegaSky_GoldenStarCathedral",
                "name": "Golden Star Cathedral Gazebo",
                "position": [CITADEL_CX, 195.0, CITADEL_CZ],
                "radius": 24.0,
            },
            {
                "id": "Landmark_MegaSky_RadiantDiveRing",
                "name": "Radiant Sky-Dive Launch Ring",
                "position": list(DIVE_RING_POS),
                "radius": DIVE_RING_RADIUS,
            },
            {
                "id": "Landmark_MegaSky_VaultHangar",
                "name": "Sky-Vault Floating Hangar",
                "position": [HANGAR_X, HANGAR_Y, HANGAR_Z],
                "radius": 30.0,
            },
            {
                "id": "Landmark_MegaSky_WestForestIslet",
                "name": "West Forest Cloud Islet",
                "position": list(ISLET_WEST),
                "radius": 30.0,
            },
            {
                "id": "Landmark_MegaSky_EastVolcanoIslet",
                "name": "East Volcano Cloud Islet",
                "position": list(ISLET_EAST),
                "radius": 30.0,
            },
            {
                "id": "Landmark_MegaSky_SouthCityIslet",
                "name": "South City Cloud Islet",
                "position": list(ISLET_SOUTH),
                "radius": 32.0,
            },
            {
                "id": "Landmark_MegaSky_StarCannon",
                "name": "Sky Citadel Star Launch Cannon",
                "position": list(CANNON_CITADEL_POS),
                "radius": 9.0,
            },
        ],
        "sky_rings": sky_rings,
    }


# ---------------------------------------------------------------------------
# Export & Main Entry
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

    # 1. Grand Floating Sky Citadel
    build_citadel_platform(mats)
    build_golden_star_cathedral(mats)
    build_curved_colonnades(mats)
    build_sky_dive_launch_ring(mats)

    # 2. Sky-Vault Floating Hangar Garage
    build_sky_vault_hangar(mats)

    # 3. Floating Satellite Cloud Islets & Aerial Rainbow Hard-Light Bridges
    build_satellite_islets(mats)
    build_rainbow_hardlight_bridges(mats)

    # 4. Billowing Smooth Cloud Banks & Blooming Cherry Blossom Groves
    build_cloud_banks(mats)
    build_cherry_blossom_groves(mats)

    # 5. Star Launch Cannons & 16 Floating Golden Sky Boost Rings
    build_star_cannons(manifest, mats)
    build_sky_boost_rings(manifest, mats)

    # 6. Interactive Gameplay Anchors
    build_boost_pad_nodes(manifest, mats)
    build_ramp_nodes(manifest, mats)
    build_rail_nodes(manifest, mats)
    build_switch_nodes(manifest, mats)
    build_destructible_nodes(manifest, mats)
    build_updraft_nodes(manifest, mats)
    build_item_spawn_nodes(manifest)

    export_scene(OUTPUT_GLB)
    write_manifest(manifest, OUTPUT_MANIFEST)

    total_tris = sum(
        sum(len(p.vertices) - 2 for p in obj.data.polygons)
        for obj in bpy.context.scene.objects
        if obj.type == "MESH"
    )
    size_kb = OUTPUT_GLB.stat().st_size / 1024.0
    print(
        f"Exported {OUTPUT_GLB.relative_to(REPO_ROOT)} "
        f"({size_kb:.1f} KB, {total_tris:,} tris, {len(manifest['sky_rings'])} sky rings)"
    )
    print(f"Wrote {OUTPUT_MANIFEST.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
