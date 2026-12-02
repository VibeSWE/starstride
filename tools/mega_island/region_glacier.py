#!/usr/bin/env python3
"""Blender 5.2 procedural generator for Starstride's Mega Island:
Frostpeak Alpine Ridge & Glacier Valley (Far North, centered near (0, -540)).

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_glacier.py

Outputs:
    assets/models/mega/glacier.glb
    tools/mega_island/glacier.json

Coordinate convention:
    - All gameplay & geometry coordinates are authored in glTF/Bevy world space:
      +X east, +Y up, +Z south, 1 unit = 1 meter.
    - Points are converted to Blender space (+X east, +Y north, +Z up) via
      `g2b(x, y, z) = (x, -z, y)` and exported with `export_yup=True`, so the
      resulting GLB coordinates match `glacier.json` identically.
    - Every structure is planted directly onto `mega_field.terrain_height(x, z)`
      with zero circular ground pads and deep slope foundations.
"""

from __future__ import annotations

import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Vector

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import GARAGE_ANCHORS, coast_radius, terrain_height  # noqa: E402

GLB_OUTPUT_PATH = REPO_ROOT / "assets" / "models" / "mega" / "glacier.glb"
MANIFEST_OUTPUT_PATH = SCRIPT_DIR / "glacier.json"

BIOME_ID = "glacier"
BIOME_NAME = "Frostpeak Alpine Ridge & Glacier Valley"
BIOME_CENTER = (0.0, 0.0, -540.0)
BIOME_RADIUS = 220.0
SKY_CITADEL_TARGET = (0.0, 165.0, -90.0)

CHALET_X, CHALET_Z, _ = GARAGE_ANCHORS["glacier_ice_chalet"]  # (-45.0, -490.0)
CHALET_DECK_Y = 46.20  # Clears entire interior floor above terrain_height(-45,-490)=44.19m
CHALET_AIM = (0.50, 0.0, 0.8660254)  # Faces SE toward Frozen Lake & Ski-Jump

LAKE_CX, LAKE_CZ = 0.0, -430.0
LAKE_ICE_Y = 7.88

SKI_X = 10.0
SKI_Z_START = -568.0
SKI_Z_END = -456.0
SKI_START_Y = 120.0
SKI_KICKER_Y = 63.0

VAULT_X, VAULT_Z = 68.0, -482.0
VAULT_DECK_Y = 57.20  # Clears entire recessed chamber above rear slope terrain (56.62m)
VAULT_AIM = (-0.28, 0.0, 0.96)  # Faces SSW toward Frozen Lake & East Pass

CANNON_X, CANNON_Z = 84.0, -545.0


# ---------------------------------------------------------------------------
# Coordinate & Math Utilities
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (+X east, +Y up, +Z south) to Blender (+Z up)."""
    return Vector((x, -z, y))


def round3(p: tuple[float, float, float]) -> list[float]:
    return [round(p[0], 3), round(p[1], 3), round(p[2], 3)]


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def norm2(x: float, z: float) -> tuple[float, float]:
    l = math.hypot(x, z) or 1.0
    return (x / l, z / l)


def gltf_yaw_from_dir(ax: float, az: float) -> float:
    """Return Y-up yaw (radians) aligning local -Z with horizontal direction (ax, az)."""
    nx, nz = norm2(ax, az)
    return math.atan2(-nx, -nz)


def srgb_to_linear(c: float) -> float:
    c = clamp(c, 0.0, 1.0)
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    return (
        srgb_to_linear(int(h[0:2], 16) / 255.0),
        srgb_to_linear(int(h[2:4], 16) / 255.0),
        srgb_to_linear(int(h[4:6], 16) / 255.0),
        alpha,
    )


def ski_jump_center(t: float) -> tuple[float, float, float]:
    """Evaluate centerline (x, y, z) on the Olympic Alpine Mega Ski-Jump deck."""
    t = clamp(t, 0.0, 1.0)
    z = lerp(SKI_Z_START, SKI_Z_END, t)
    t_low = 0.78
    y_low = 55.5
    if t <= t_low:
        u = t / t_low
        # Smooth steep alpine descent: steeper upper slope, gentle compression into trough
        s = 0.5 - 0.5 * math.cos(math.pi * (u**0.92))
        y = lerp(SKI_START_Y, y_low, s)
    else:
        u = (t - t_low) / (1.0 - t_low)
        # Quadratic upward ski-jump kicker lip launching South toward Floating Sky Citadel
        y = y_low + (SKI_KICKER_Y - y_low) * (u * u)
    return (SKI_X, y, z)


def ski_jump_tangent(t: float) -> tuple[float, float, float]:
    dt = 1e-4
    p0 = ski_jump_center(max(0.0, t - dt))
    p1 = ski_jump_center(min(1.0, t + dt))
    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    l = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    return (dx / l, dy / l, dz / l)


def eval_polyline(pts: list[tuple[float, float, float]], t: float) -> tuple[float, float, float]:
    t = clamp(t, 0.0, 1.0)
    seg_f = t * (len(pts) - 1)
    i = min(int(seg_f), len(pts) - 2)
    u = seg_f - i
    a, b = pts[i], pts[i + 1]
    return (lerp(a[0], b[0], u), lerp(a[1], b[1], u), lerp(a[2], b[2], u))


def bezier3(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    u = 1.0 - t
    x = (u**3) * p0[0] + 3 * (u**2) * t * p1[0] + 3 * u * (t**2) * p2[0] + (t**3) * p3[0]
    z = (u**3) * p0[1] + 3 * (u**2) * t * p1[1] + 3 * u * (t**2) * p2[1] + (t**3) * p3[1]
    return (x, z)


def min_terrain_footprint(cx: float, cz: float, rx: float, rz: float, samples: int = 3) -> float:
    """Return lowest terrain_height across a rectangular footprint around (cx, cz)."""
    lo = terrain_height(cx, cz)
    for ix in range(-samples, samples + 1):
        for iz in range(-samples, samples + 1):
            x = cx + (ix / samples) * rx
            z = cz + (iz / samples) * rz
            lo = min(lo, terrain_height(x, z))
    return lo


# ---------------------------------------------------------------------------
# Blender Scene & Material Helpers
# ---------------------------------------------------------------------------


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(
    name: str,
    base_hex: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.5,
    coat_weight: float = 0.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    nodes = mat.node_tree.nodes
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(base_hex, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if coat_weight > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.08
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    if alpha < 0.999:
        bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
        if hasattr(mat, "use_backface_culling"):
            mat.use_backface_culling = False
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        "snow_bright": make_material(
            "Glacier_SnowBright", "#F0F8FF", metallic=0.0, roughness=0.62, coat_weight=0.12
        ),
        "snow_blue": make_material(
            "Glacier_SnowBlue", "#C8E4F8", metallic=0.0, roughness=0.58
        ),
        "glacier_rock": make_material(
            "Glacier_AlpineRock", "#546A84", metallic=0.04, roughness=0.78
        ),
        "stone_wall": make_material(
            "Glacier_StoneWall", "#6B7482", metallic=0.04, roughness=0.74
        ),
        "ice_solid": make_material(
            "Glacier_IceSolid",
            "#54B8F0",
            metallic=0.08,
            roughness=0.14,
            coat_weight=0.85,
            emission_hex="#2888D8",
            emission_strength=0.35,
        ),
        "ice_crystal": make_material(
            "Glacier_IceCrystal",
            "#82EAFF",
            metallic=0.06,
            roughness=0.08,
            coat_weight=0.95,
            emission_hex="#48D4FF",
            emission_strength=0.75,
            alpha=0.74,
        ),
        "ice_lake": make_material(
            "Glacier_FrozenLake",
            "#9EE4FF",
            metallic=0.10,
            roughness=0.09,
            coat_weight=0.92,
            emission_hex="#55B8F0",
            emission_strength=0.22,
        ),
        "ice_cracked": make_material(
            "Glacier_CrackedIce",
            "#B8F2FF",
            metallic=0.05,
            roughness=0.20,
            coat_weight=0.70,
            emission_hex="#40C8FF",
            emission_strength=0.45,
        ),
        "crack_glow": make_material(
            "Glacier_CrackGlow",
            "#FFF4A8",
            metallic=0.0,
            roughness=0.15,
            emission_hex="#68F2FF",
            emission_strength=4.2,
        ),
        "cyan_glow": make_material(
            "Glacier_CyanGlow",
            "#38E4FF",
            metallic=0.12,
            roughness=0.16,
            emission_hex="#2AD8FF",
            emission_strength=3.6,
        ),
        "cobalt_track": make_material(
            "Glacier_CobaltTrack",
            "#1E5CA8",
            metallic=0.24,
            roughness=0.26,
            coat_weight=0.55,
        ),
        "steel_bright": make_material(
            "Glacier_SteelBright", "#B8CADC", metallic=0.78, roughness=0.28
        ),
        "steel_dark": make_material(
            "Glacier_SteelDark", "#2E3A4C", metallic=0.64, roughness=0.42
        ),
        "timber_dark": make_material(
            "Glacier_TimberDark", "#5B3620", metallic=0.0, roughness=0.72
        ),
        "timber_warm": make_material(
            "Glacier_TimberWarm", "#8C542B", metallic=0.0, roughness=0.66
        ),
        "window_warm": make_material(
            "Glacier_WindowWarm",
            "#FFD066",
            metallic=0.05,
            roughness=0.18,
            emission_hex="#FFB438",
            emission_strength=3.8,
        ),
        "repair_amber": make_material(
            "Glacier_RepairAmber",
            "#FF8822",
            metallic=0.15,
            roughness=0.22,
            emission_hex="#FF7818",
            emission_strength=3.6,
        ),
        "alpine_red": make_material(
            "Glacier_AlpineRed", "#D83030", metallic=0.35, roughness=0.36
        ),
        "gold_trim": make_material(
            "Glacier_GoldTrim",
            "#FFD24A",
            metallic=0.72,
            roughness=0.22,
            emission_hex="#FFB828",
            emission_strength=1.4,
        ),
        "pine_green": make_material(
            "Glacier_PineGreen", "#1D5E3C", metallic=0.0, roughness=0.76
        ),
        "updraft_vortex": make_material(
            "Glacier_UpdraftVortex",
            "#8CF4FF",
            metallic=0.0,
            roughness=0.14,
            emission_hex="#5CE4FF",
            emission_strength=2.8,
            alpha=0.36,
        ),
    }


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    parent: bpy.types.Object,
    materials: list[bpy.types.Material],
    *,
    smooth: bool = False,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    if len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [smooth] * len(mesh.polygons))
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


# ---------------------------------------------------------------------------
# BMesh Geometric Primitives (Authored in glTF +Y Up -> Converted via g2b)
# ---------------------------------------------------------------------------


def add_face_g(
    bm: bmesh.types.BMesh,
    pts: list[tuple[float, float, float]],
    mat_idx: int = 0,
) -> None:
    verts = [bm.verts.new(g2b(*p)) for p in pts]
    try:
        f = bm.faces.new(verts)
        f.material_index = mat_idx
    except ValueError:
        pass


def add_box_g(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    *,
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
    mat_idx: int = 0,
    top_mat_idx: int | None = None,
) -> None:
    cx, cy, cz = center
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    cyaw, syaw = math.cos(yaw_rad), math.sin(yaw_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)

    def xform(lx: float, ly: float, lz: float) -> Vector:
        # Pitch around local X first, then yaw around global Y
        py = ly * cp - lz * sp
        pz = ly * sp + lz * cp
        wx = cx + lx * cyaw + pz * syaw
        wy = cy + py
        wz = cz - lx * syaw + pz * cyaw
        return g2b(wx, wy, wz)

    local_corners = [
        (-hx, -hy, -hz),
        (hx, -hy, -hz),
        (hx, -hy, hz),
        (-hx, -hy, hz),
        (-hx, hy, -hz),
        (hx, hy, -hz),
        (hx, hy, hz),
        (-hx, hy, hz),
    ]
    v = [bm.verts.new(xform(*c)) for c in local_corners]
    tmat = mat_idx if top_mat_idx is None else top_mat_idx
    faces = [
        ((v[0], v[3], v[2], v[1]), mat_idx),
        ((v[4], v[5], v[6], v[7]), tmat),
        ((v[0], v[1], v[5], v[4]), mat_idx),
        ((v[2], v[3], v[7], v[6]), mat_idx),
        ((v[1], v[2], v[6], v[5]), mat_idx),
        ((v[3], v[0], v[4], v[7]), mat_idx),
    ]
    for fv, mi in faces:
        try:
            f = bm.faces.new(fv)
            f.material_index = mi
        except ValueError:
            pass


def add_prism_g(
    bm: bmesh.types.BMesh,
    cx: float,
    y_bot: float,
    cz: float,
    r_bot: float,
    r_top: float,
    height: float,
    *,
    sides: int = 8,
    yaw_rad: float = 0.0,
    mat_side: int = 0,
    mat_top: int | None = None,
    cap_bottom: bool = True,
    cap_top: bool = True,
) -> None:
    """Create a vertical regular frustum/cylinder/cone in glTF space."""
    y_top = y_bot + height
    bot_ring = []
    top_ring = []
    for i in range(sides):
        a = yaw_rad + (2.0 * math.pi * i) / sides
        ca, sa = math.cos(a), math.sin(a)
        bot_ring.append(bm.verts.new(g2b(cx + r_bot * ca, y_bot, cz + r_bot * sa)))
        if r_top > 1e-4:
            top_ring.append(bm.verts.new(g2b(cx + r_top * ca, y_top, cz + r_top * sa)))

    if r_top <= 1e-4:
        apex = bm.verts.new(g2b(cx, y_top, cz))
        for i in range(sides):
            j = (i + 1) % sides
            try:
                f = bm.faces.new((bot_ring[i], bot_ring[j], apex))
                f.material_index = mat_side
            except ValueError:
                pass
    else:
        for i in range(sides):
            j = (i + 1) % sides
            try:
                f = bm.faces.new((bot_ring[i], bot_ring[j], top_ring[j], top_ring[i]))
                f.material_index = mat_side
            except ValueError:
                pass
        if cap_top:
            try:
                f = bm.faces.new(list(reversed(top_ring)))
                f.material_index = mat_side if mat_top is None else mat_top
            except ValueError:
                pass
    if cap_bottom:
        try:
            f = bm.faces.new(bot_ring)
            f.material_index = mat_side
        except ValueError:
            pass


def add_tube_along_points_g(
    bm: bmesh.types.BMesh,
    pts: list[tuple[float, float, float]],
    radius: float,
    *,
    sides: int = 6,
    mat_idx: int = 0,
    closed_caps: bool = True,
    radii: list[float] | None = None,
) -> None:
    if len(pts) < 2:
        return
    rings = []
    n_pts = len(pts)
    for idx, p in enumerate(pts):
        if idx == 0:
            tvec = (pts[1][0] - p[0], pts[1][1] - p[1], pts[1][2] - p[2])
        elif idx == n_pts - 1:
            tvec = (p[0] - pts[idx - 1][0], p[1] - pts[idx - 1][1], p[2] - pts[idx - 1][2])
        else:
            tvec = (
                pts[idx + 1][0] - pts[idx - 1][0],
                pts[idx + 1][1] - pts[idx - 1][1],
                pts[idx + 1][2] - pts[idx - 1][2],
            )
        tv = Vector(tvec)
        if tv.length < 1e-6:
            tv = Vector((0.0, 0.0, 1.0))
        else:
            tv.normalize()
        up = Vector((0.0, 1.0, 0.0))
        if abs(tv.dot(up)) > 0.96:
            up = Vector((1.0, 0.0, 0.0))
        right = tv.cross(up).normalized()
        binorm = right.cross(tv).normalized()
        r = radii[idx] if radii is not None else radius
        ring = []
        for s in range(sides):
            ang = (2.0 * math.pi * s) / sides
            off = right * (math.cos(ang) * r) + binorm * (math.sin(ang) * r)
            ring.append(bm.verts.new(g2b(p[0] + off.x, p[1] + off.y, p[2] + off.z)))
        rings.append(ring)

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for s in range(sides):
            sn = (s + 1) % sides
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.material_index = mat_idx
            except ValueError:
                pass
    if closed_caps:
        try:
            f0 = bm.faces.new(list(reversed(rings[0])))
            f0.material_index = mat_idx
        except ValueError:
            pass
        try:
            f1 = bm.faces.new(rings[-1])
            f1.material_index = mat_idx
        except ValueError:
            pass


def add_strut_g(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    radius: float,
    *,
    sides: int = 6,
    mat_idx: int = 0,
) -> None:
    add_tube_along_points_g(bm, [p0, p1], radius=radius, sides=sides, mat_idx=mat_idx)


def add_crystal_spire_g(
    bm: bmesh.types.BMesh,
    base_pt: tuple[float, float, float],
    direction: tuple[float, float, float],
    length: float,
    radius: float,
    *,
    sides: int = 6,
    mat_idx: int = 0,
) -> None:
    """Create a faceted pointed glacier crystal prism oriented along direction."""
    dv = Vector(direction)
    if dv.length < 1e-6:
        dv = Vector((0.0, 1.0, 0.0))
    else:
        dv.normalize()
    up = Vector((0.0, 1.0, 0.0))
    if abs(dv.dot(up)) > 0.94:
        up = Vector((1.0, 0.0, 0.0))
    u = dv.cross(up).normalized()
    v = dv.cross(u).normalized()
    bp = Vector(base_pt)
    mid = bp + dv * (length * 0.72)
    tip = bp + dv * length

    r0 = []
    r1 = []
    for i in range(sides):
        a = (2.0 * math.pi * i) / sides
        off0 = u * (math.cos(a) * radius) + v * (math.sin(a) * radius)
        off1 = off0 * 0.68
        p_a = bp + off0
        p_b = mid + off1
        r0.append(bm.verts.new(g2b(p_a.x, p_a.y, p_a.z)))
        r1.append(bm.verts.new(g2b(p_b.x, p_b.y, p_b.z)))
    v_tip = bm.verts.new(g2b(tip.x, tip.y, tip.z))

    for i in range(sides):
        j = (i + 1) % sides
        try:
            f = bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
            f.material_index = mat_idx
        except ValueError:
            pass
        try:
            f2 = bm.faces.new((r1[i], r1[j], v_tip))
            f2.material_index = mat_idx
        except ValueError:
            pass
    try:
        fb = bm.faces.new(list(reversed(r0)))
        fb.material_index = mat_idx
    except ValueError:
        pass


def add_ring_torus_g(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    major_r: float,
    minor_r: float,
    *,
    major_segs: int = 24,
    minor_segs: int = 6,
    mat_idx: int = 0,
    tilt_x: float = 0.0,
) -> None:
    cx, cy, cz = center
    ct, st = math.cos(tilt_x), math.sin(tilt_x)
    rings = []
    for i in range(major_segs):
        theta = (2.0 * math.pi * i) / major_segs
        ca, sa = math.cos(theta), math.sin(theta)
        ring = []
        for j in range(minor_segs):
            phi = (2.0 * math.pi * j) / minor_segs
            r = major_r + minor_r * math.cos(phi)
            lx = r * ca
            ly = minor_r * math.sin(phi)
            lz = r * sa
            ry = ly * ct - lz * st
            rz = ly * st + lz * ct
            ring.append(bm.verts.new(g2b(cx + lx, cy + ry, cz + rz)))
        rings.append(ring)
    for i in range(major_segs):
        r0 = rings[i]
        r1 = rings[(i + 1) % major_segs]
        for j in range(minor_segs):
            jn = (j + 1) % minor_segs
            try:
                f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
                f.material_index = mat_idx
            except ValueError:
                pass


# ---------------------------------------------------------------------------
# 1. Olympic Alpine Mega Ski-Jump Takeoff Deck & Summit Tower
# ---------------------------------------------------------------------------


def build_olympic_ski_jump(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> dict[str, Any]:
    """Build the iconic Olympic Alpine Mega Ski-Jump descending off Frostpeak crest."""
    bm = bmesh.new()
    # Material palette indices:
    # 0=cobalt_track, 1=ice_lake, 2=steel_bright, 3=steel_dark, 4=cyan_glow,
    # 5=ice_crystal, 6=snow_bright, 7=gold_trim, 8=window_warm, 9=glacier_rock
    mat_list = [
        mats["cobalt_track"],
        mats["ice_lake"],
        mats["steel_bright"],
        mats["steel_dark"],
        mats["cyan_glow"],
        mats["ice_crystal"],
        mats["snow_bright"],
        mats["gold_trim"],
        mats["window_warm"],
        mats["glacier_rock"],
    ]

    # --- A. Sweeping Olympic Ski-Jump Runway Deck (z = -568 .. -456) ---
    segs = 20
    half_w = 6.8
    deck_thick = 2.4
    wall_h = 1.35
    prev_sec = None

    for i in range(segs + 1):
        t = i / segs
        cx, cy, cz = ski_jump_center(t)
        _, ty, tz = ski_jump_tangent(t)
        # Local upward normal in YZ plane
        ny, nz = tz, -ty
        # Slight flare at the cantilevered Giant Launch Kicker (t > 0.84)
        flare = 1.0 + 0.16 * clamp((t - 0.84) / 0.16, 0.0, 1.0)
        hw = half_w * flare
        ice_w = hw * 0.68

        # Cross-section vertices (left to right across top, plus underside keel)
        sec = {
            "ol_top": (cx - hw - 0.55, cy + ny * wall_h, cz + nz * wall_h),
            "ol_in": (cx - hw, cy + ny * wall_h, cz + nz * wall_h),
            "fl_out": (cx - hw, cy, cz),
            "fl_ice": (cx - ice_w, cy + 0.04, cz),
            "fr_ice": (cx + ice_w, cy + 0.04, cz),
            "fr_out": (cx + hw, cy, cz),
            "or_in": (cx + hw, cy + ny * wall_h, cz + nz * wall_h),
            "or_top": (cx + hw + 0.55, cy + ny * wall_h, cz + nz * wall_h),
            "bl_out": (cx - hw - 0.55, cy - ny * 0.65, cz - nz * 0.65),
            "bl_keel": (cx - hw * 0.62, cy - ny * deck_thick, cz - nz * deck_thick),
            "br_keel": (cx + hw * 0.62, cy - ny * deck_thick, cz - nz * deck_thick),
            "br_out": (cx + hw + 0.55, cy - ny * 0.65, cz - nz * 0.65),
        }

        if prev_sec is not None:
            strips = [
                ("fl_out", "fl_ice", 0),   # left cobalt track lane
                ("fl_ice", "fr_ice", 1),   # center frosted blue-ice runway
                ("fr_ice", "fr_out", 0),   # right cobalt track lane
                ("ol_in", "fl_out", 2),    # left inner guardrail
                ("fr_out", "or_in", 2),    # right inner guardrail
                ("ol_top", "ol_in", 4),    # left glowing cyan rail top
                ("or_in", "or_top", 4),    # right glowing cyan rail top
                ("bl_out", "ol_top", 2),   # left outer fascia
                ("or_top", "br_out", 2),   # right outer fascia
                ("bl_keel", "bl_out", 3),  # underside left bevel
                ("br_out", "br_keel", 3),  # underside right bevel
                ("br_keel", "bl_keel", 3), # underside keel bottom
            ]
            for ka, kb, mi in strips:
                add_face_g(bm, [prev_sec[ka], prev_sec[kb], sec[kb], sec[ka]], mat_idx=mi)
        prev_sec = sec

    # Close front Giant Launch Kicker face with glowing gold-cyan takeoff lip
    lip_c = ski_jump_center(1.0)
    add_box_g(
        bm,
        (lip_c[0], lip_c[1] - 0.7, lip_c[2] + 0.5),
        (half_w * 2.38, 1.9, 1.3),
        pitch_rad=math.radians(-22.0),
        mat_idx=7,
        top_mat_idx=4,
    )
    # Dramatic aerodynamic launch wingfins on both sides of the kicker lip
    for sx in (-1.0, 1.0):
        add_crystal_spire_g(
            bm,
            (lip_c[0] + sx * (half_w * 1.18), lip_c[1] - 0.4, lip_c[2] - 4.0),
            (sx * 0.42, 0.36, 0.83),
            length=12.5,
            radius=1.15,
            sides=5,
            mat_idx=5,
        )
        # Forward diagonal brace struts anchoring the cantilevered kicker back into the cliff
        p_deck = (lip_c[0] + sx * (half_w * 0.65), lip_c[1] - 2.4, lip_c[2] - 4.0)
        bx, bz = lip_c[0] + sx * (half_w * 0.85), -492.0
        by = terrain_height(bx, bz) - 5.0
        add_strut_g(bm, p_deck, (bx, by, bz), radius=1.15, sides=6, mat_idx=3)

    # --- B. 5 Glowing Blue Olympic Runway Gates straddling the descent ---
    gate_ts = [0.09, 0.28, 0.48, 0.68, 0.90]
    for gt in gate_ts:
        gx, gy, gz = ski_jump_center(gt)
        span_x = half_w + 1.35
        gate_h = 10.2
        arch_pts = [
            (gx - span_x, gy - 0.8, gz),
            (gx - span_x - 0.6, gy + gate_h * 0.56, gz),
            (gx - span_x * 0.52, gy + gate_h * 0.96, gz),
            (gx, gy + gate_h * 1.08, gz),
            (gx + span_x * 0.52, gy + gate_h * 0.96, gz),
            (gx + span_x + 0.6, gy + gate_h * 0.56, gz),
            (gx + span_x, gy - 0.8, gz),
        ]
        # Outer brushed-steel structural rib
        add_tube_along_points_g(bm, arch_pts, radius=0.62, sides=5, mat_idx=2)
        # Inner glowing electric-blue Olympic runway light halo
        inner_pts = [
            (gx - (span_x - 0.55), gy + 0.3, gz + 0.45),
            (gx - (span_x - 0.25), gy + gate_h * 0.53, gz + 0.45),
            (gx - span_x * 0.48, gy + gate_h * 0.89, gz + 0.45),
            (gx, gy + gate_h * 0.99, gz + 0.45),
            (gx + span_x * 0.48, gy + gate_h * 0.89, gz + 0.45),
            (gx + (span_x - 0.25), gy + gate_h * 0.53, gz + 0.45),
            (gx + (span_x - 0.55), gy + 0.3, gz + 0.45),
        ]
        add_tube_along_points_g(bm, inner_pts, radius=0.34, sides=4, mat_idx=4)
        # Translucent sapphire-crystal shoulder wings on each gate
        for sx in (-1.0, 1.0):
            add_crystal_spire_g(
                bm,
                (gx + sx * (span_x + 0.2), gy + gate_h * 0.55, gz),
                (sx * 0.65, 0.72, 0.20),
                length=5.4,
                radius=0.75,
                sides=5,
                mat_idx=5,
            )

    # --- C. Twin A-Frame Support Trestle Piers grounded to terrain_height(x, z) - 5m ---
    for pt in (0.17, 0.35, 0.53, 0.71, 0.84):
        px, py, pz = ski_jump_center(pt)
        top_y = py - 2.1
        # Splay legs wider when taller above the mountain slope
        ground_c = terrain_height(px, pz)
        clearance = max(6.0, top_y - ground_c)
        foot_spread = half_w * 0.68 + clearance * 0.14
        for sx in (-1.0, 1.0):
            top_pt = (px + sx * (half_w * 0.56), top_y, pz)
            fx, fz = px + sx * foot_spread, pz
            fy = terrain_height(fx, fz) - 5.5
            add_strut_g(bm, top_pt, (fx, fy, fz), radius=1.05, sides=6, mat_idx=3)
            # Battered alpine rock & steel footing pad embedded in slope
            add_prism_g(
                bm, fx, fy, fz, r_bot=2.8, r_top=1.8, height=7.2, sides=6, mat_side=9, mat_top=2
            )
        # Horizontal steel cross-brace halfway down
        mid_y = lerp(top_y, ground_c + 2.0, 0.48)
        mid_w = lerp(half_w * 0.56, foot_spread, 0.48)
        add_strut_g(
            bm, (px - mid_w, mid_y, pz), (px + mid_w, mid_y, pz), radius=0.55, sides=6, mat_idx=2
        )

    # --- D. Olympic Summit Starting House & Observation Tower at (10, 120, -574) ---
    tx, tz = SKI_X, SKI_Z_START - 8.0  # (10, -576)
    deck_y = SKI_START_Y
    # Wide summit start plaza & rear updraft landing apron
    add_box_g(bm, (tx, deck_y - 1.4, tz - 1.5), (22.0, 2.8, 22.0), mat_idx=3, top_mat_idx=0)
    add_box_g(bm, (tx, deck_y + 0.08, tz - 1.5), (18.6, 0.22, 18.6), mat_idx=1)
    # Glowing perimeter deck trim
    for sx in (-1.0, 1.0):
        add_box_g(bm, (tx + sx * 10.6, deck_y + 0.7, tz - 1.5), (0.7, 1.3, 21.6), mat_idx=2, top_mat_idx=4)

    # Sweeping curved glass-and-steel Olympic Starting Pavilion rising above Start Deck
    add_box_g(bm, (tx, deck_y + 5.2, tz - 4.5), (17.5, 9.6, 11.5), mat_idx=2, top_mat_idx=6)
    # Warm glowing panoramic alpine lodge windows on the Summit Pavilion
    add_box_g(bm, (tx, deck_y + 5.6, tz + 1.35), (13.2, 4.4, 0.4), mat_idx=8)
    for sx in (-1.0, 1.0):
        add_box_g(bm, (tx + sx * 8.85, deck_y + 5.6, tz - 4.5), (0.4, 4.2, 8.2), mat_idx=8)
    # Aerodynamic snow-and-crystal pitched wing roof reaching y = 130.5 m
    add_prism_g(
        bm,
        tx,
        deck_y + 9.8,
        tz - 4.5,
        r_bot=12.4,
        r_top=3.4,
        height=4.8,
        sides=4,
        yaw_rad=math.pi * 0.25,
        mat_side=6,
        mat_top=5,
    )
    # Crown glowing cyan Olympic star spire reaching y = 139 m
    add_crystal_spire_g(
        bm, (tx, deck_y + 14.0, tz - 4.5), (0.0, 1.0, 0.0), length=9.5, radius=1.8, sides=6, mat_idx=4
    )
    add_ring_torus_g(
        bm, (tx, deck_y + 16.2, tz - 4.5), major_r=3.6, minor_r=0.36, major_segs=18, minor_segs=6, mat_idx=7
    )

    # Massive 4-legged splayed Olympic Tower foundation piers grounded into Frostpeak Crest
    tower_legs = [
        (-8.5, -8.5, -14.5, -13.5),
        (8.5, -8.5, 14.5, -13.5),
        (-8.5, 6.0, -13.5, 9.5),
        (8.5, 6.0, 13.5, 9.5),
    ]
    for tox, toz, fox, foz in tower_legs:
        p_top = (tx + tox, deck_y - 2.2, tz + toz)
        fx, fz = tx + fox, tz + foz
        fy = terrain_height(fx, fz) - 6.5
        add_strut_g(bm, p_top, (fx, fy, fz), radius=1.95, sides=6, mat_idx=3)
        add_prism_g(
            bm, fx, fy, fz, r_bot=4.4, r_top=2.9, height=9.5, sides=6, mat_side=9, mat_top=2
        )
    # Central elevator / ski-lift core shaft descending cleanly to the mountain crest
    core_ground = terrain_height(tx, tz - 2.0) - 5.0
    add_prism_g(
        bm,
        tx,
        core_ground,
        tz - 2.0,
        r_bot=5.6,
        r_top=4.2,
        height=(deck_y - 1.5) - core_ground,
        sides=8,
        mat_side=2,
        mat_top=3,
    )
    # Vertical cyan beacon strips up the central tower shaft
    for sx in (-1.0, 1.0):
        add_box_g(
            bm,
            (tx + sx * 4.5, lerp(core_ground + 6.0, deck_y - 2.0, 0.5), tz - 2.0),
            (0.65, (deck_y - core_ground) * 0.72, 0.65),
            mat_idx=4,
        )

    finalize_mesh("MegaGlacier_OlympicSkiJump", bm, root, mat_list, smooth=False)

    return {
        "summit_start": round3((SKI_X, SKI_START_Y, SKI_Z_START)),
        "kicker_lip": round3(lip_c),
        "tower_apex": round3((tx, deck_y + 23.5, tz - 4.5)),
    }


# ---------------------------------------------------------------------------
# 2. Ice-Chalet Mountain Garage at GARAGE_ANCHORS["glacier_ice_chalet"]
# ---------------------------------------------------------------------------


def build_ice_chalet_garage(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> dict[str, Any]:
    """Cozy timber-and-crystal A-frame alpine lodge garage at (-45, -490)."""
    bm = bmesh.new()
    # 0=timber_dark, 1=timber_warm, 2=snow_bright, 3=stone_wall, 4=window_warm,
    # 5=ice_crystal, 6=steel_bright, 7=steel_dark, 8=cyan_glow, 9=repair_amber, 10=gold_trim
    mat_list = [
        mats["timber_dark"],
        mats["timber_warm"],
        mats["snow_bright"],
        mats["stone_wall"],
        mats["window_warm"],
        mats["ice_crystal"],
        mats["steel_bright"],
        mats["steel_dark"],
        mats["cyan_glow"],
        mats["repair_amber"],
        mats["gold_trim"],
    ]

    yaw = gltf_yaw_from_dir(CHALET_AIM[0], CHALET_AIM[2])
    cyaw, syaw = math.cos(yaw), math.sin(yaw)

    def to_w(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        # Local -Z points along CHALET_AIM (SE front of garage!)
        wx = CHALET_X + lx * cyaw + lz * syaw
        wy = CHALET_DECK_Y + ly
        wz = CHALET_Z - lx * syaw + lz * cyaw
        return (wx, wy, wz)

    # --- A. Heavy Battered Alpine Stone Retaining Foundation & Terrace Deck ---
    # Local footprint: width 28m (-14..+14), depth 28m (rear +1.5 to front forecourt -25.5)
    min_g = min_terrain_footprint(CHALET_X + 7.0, CHALET_Z + 12.0, 22.0, 22.0, samples=3) - 6.0
    found_h = CHALET_DECK_Y - min_g

    # Main masonry base block plunged deep into the SE mountainside slope
    deck_center = to_w(0.0, -found_h * 0.5, -12.0)
    add_box_g(bm, deck_center, (28.0, found_h, 28.0), yaw_rad=yaw, mat_idx=3, top_mat_idx=7)

    # Timber deck trim and low alpine stone parapet along the front overlook terrace
    for sx in (-1.0, 1.0):
        add_box_g(bm, to_w(sx * 13.6, 0.75, -20.0), (1.0, 1.5, 11.0), yaw_rad=yaw, mat_idx=0, top_mat_idx=2)
    # Supporting timber diagonal corbels under front overhang
    for lx in (-10.0, -3.5, 3.5, 10.0):
        add_strut_g(bm, to_w(lx, -0.5, -25.2), to_w(lx, -8.5, -19.0), radius=0.65, sides=5, mat_idx=0)

    # --- B. Cozy Timber-and-Crystal A-Frame Lodge Structure ---
    # Lodge body spans X: [-11.5, +11.5], Z: [-14.5 (front mouth), +1.5 (rear wall against hillside)]
    w_half = 11.5
    z_front, z_back = -14.5, 1.5
    z_mid = (z_front + z_back) * 0.5
    lodge_d = z_back - z_front
    wall_h = 7.4
    ridge_h = 18.8

    # Side walls (warm timber lower + stone base)
    for sx in (-1.0, 1.0):
        add_box_g(bm, to_w(sx * (w_half - 0.5), wall_h * 0.5, z_mid), (1.1, wall_h, lodge_d), yaw_rad=yaw, mat_idx=1)
        # Warm glowing side gallery windows
        for wz in (-11.0, -6.5, -2.0):
            add_box_g(bm, to_w(sx * (w_half + 0.12), 4.0, wz), (0.35, 3.0, 3.2), yaw_rad=yaw, mat_idx=4)
            add_box_g(bm, to_w(sx * (w_half + 0.25), 4.0, wz), (0.2, 3.2, 0.24), yaw_rad=yaw, mat_idx=0)
            add_box_g(bm, to_w(sx * (w_half + 0.25), 4.0, wz), (0.2, 0.24, 3.4), yaw_rad=yaw, mat_idx=0)

    # Rear timber wall + glowing upper rear gable window
    add_box_g(bm, to_w(0.0, wall_h * 0.5, z_back), (w_half * 2.0, wall_h, 1.2), yaw_rad=yaw, mat_idx=1)
    # Front wall flanking pillars left & right of wide sliding hangar bay (13.4m opening)
    for sx in (-1.0, 1.0):
        add_box_g(bm, to_w(sx * 9.1, wall_h * 0.5, z_front), (4.8, wall_h, 1.3), yaw_rad=yaw, mat_idx=0)
    # Front timber lintel beam over hangar opening
    add_box_g(bm, to_w(0.0, wall_h + 0.55, z_front), (w_half * 2.05, 1.3, 1.6), yaw_rad=yaw, mat_idx=0)

    # Triangular front & rear A-frame gable panels with glowing alpine glass windows
    for gz, out_s in ((z_front, -1.0), (z_back, 1.0)):
        add_face_g(
            bm,
            [to_w(-w_half, wall_h, gz), to_w(w_half, wall_h, gz), to_w(0.0, ridge_h, gz)],
            mat_idx=1,
        )
        # Warm glowing triangular alpine chandelier window on both gables
        add_face_g(
            bm,
            [
                to_w(-6.4, wall_h + 1.3, gz + out_s * 0.35),
                to_w(6.4, wall_h + 1.3, gz + out_s * 0.35),
                to_w(0.0, ridge_h - 2.0, gz + out_s * 0.35),
            ],
            mat_idx=4,
        )
        # Cedar mullions crossing the gable window
        add_strut_g(
            bm,
            to_w(0.0, wall_h + 1.2, gz + out_s * 0.50),
            to_w(0.0, ridge_h - 1.8, gz + out_s * 0.50),
            radius=0.26,
            sides=4,
            mat_idx=0,
        )
        add_strut_g(
            bm,
            to_w(-3.8, wall_h + 4.4, gz + out_s * 0.50),
            to_w(3.8, wall_h + 4.4, gz + out_s * 0.50),
            radius=0.24,
            sides=4,
            mat_idx=0,
        )

    # Steep snow-laden A-frame roof planes with generous alpine overhanging eaves
    eave_x = w_half + 2.8
    eave_y = wall_h - 2.0
    roof_zf = z_front - 2.4
    roof_zb = z_back + 2.2
    roof_t = 0.85
    for sx in (-1.0, 1.0):
        # Upper snow-blanketed roof slope
        p_f_eave = to_w(sx * eave_x, eave_y, roof_zf)
        p_b_eave = to_w(sx * eave_x, eave_y, roof_zb)
        p_b_top = to_w(sx * 0.6, ridge_h + 0.5, roof_zb)
        p_f_top = to_w(sx * 0.6, ridge_h + 0.5, roof_zf)
        if sx < 0:
            add_face_g(bm, [p_f_eave, p_b_eave, p_b_top, p_f_top], mat_idx=2)
        else:
            add_face_g(bm, [p_b_eave, p_f_eave, p_f_top, p_b_top], mat_idx=2)
        # Underside dark-cedar timber roof soffit
        u_f_eave = to_w(sx * eave_x, eave_y - roof_t, roof_zf)
        u_b_eave = to_w(sx * eave_x, eave_y - roof_t, roof_zb)
        u_b_top = to_w(sx * 0.6, ridge_h + 0.5 - roof_t, roof_zb)
        u_f_top = to_w(sx * 0.6, ridge_h + 0.5 - roof_t, roof_zf)
        if sx < 0:
            add_face_g(bm, [u_b_eave, u_f_eave, u_f_top, u_b_top], mat_idx=0)
        else:
            add_face_g(bm, [u_f_eave, u_b_eave, u_b_top, u_f_top], mat_idx=0)
        # Exposed cedar roof rafters on front & rear eaves
        for rz in (roof_zf + 0.2, roof_zb - 0.2):
            add_strut_g(
                bm, to_w(sx * eave_x, eave_y - 0.3, rz), to_w(0.0, ridge_h + 0.2, rz), radius=0.45, sides=4, mat_idx=0
            )

    # Translucent sapphire-crystal skylight ridge crest running along the A-frame peak
    add_box_g(bm, to_w(0.0, ridge_h + 1.0, z_mid), (2.2, 2.0, lodge_d + 3.0), yaw_rad=yaw, mat_idx=5, top_mat_idx=8)
    # Cozy stone hearth chimney on the West roof slope with warm amber chimney glow
    add_box_g(bm, to_w(-7.6, ridge_h - 1.5, z_mid + 3.0), (3.0, 9.5, 3.0), yaw_rad=yaw, mat_idx=3, top_mat_idx=9)

    # --- C. Sliding Hangar Doors (Parted Open revealing lit garage interior!) ---
    # Upper steel sliding track rail across front facade
    add_box_g(bm, to_w(0.0, wall_h + 0.1, z_front - 0.9), (21.0, 0.55, 0.55), yaw_rad=yaw, mat_idx=6)
    # Glowing cyan/gold garage marquee sign bar
    add_box_g(bm, to_w(0.0, wall_h + 1.15, z_front - 0.85), (12.8, 0.65, 0.35), yaw_rad=yaw, mat_idx=8)
    for sx in (-1.0, 1.0):
        # Partially slid-open cedar & forged-steel hangar doors (leaving 10.6m clear entry!)
        door_x = sx * 8.2
        add_box_g(bm, to_w(door_x, 3.65, z_front - 0.72), (5.8, 7.1, 0.52), yaw_rad=yaw, mat_idx=0)
        add_box_g(bm, to_w(door_x, 3.65, z_front - 0.98), (4.6, 5.9, 0.18), yaw_rad=yaw, mat_idx=1)
        # Diagonal steel cross-brace on each sliding door
        add_strut_g(
            bm, to_w(door_x - 2.3, 0.8, z_front - 1.05), to_w(door_x + 2.3, 6.4, z_front - 1.05), radius=0.18, sides=4, mat_idx=6
        )
        add_strut_g(
            bm, to_w(door_x + 2.3, 0.8, z_front - 1.05), to_w(door_x - 2.3, 6.4, z_front - 1.05), radius=0.18, sides=4, mat_idx=6
        )

    # --- D. 2 Turntable Machine Bays & Heated Repair Ring ---
    bay1_w = to_w(0.0, 0.0, -6.5)     # Main interior garage turntable (completely clear of terrain!)
    bay2_w = to_w(5.6, 0.0, -20.5)    # Scenic forecourt turntable
    repair_w = to_w(-4.8, 0.0, -20.0) # Heated amber repair ring on forecourt
    forecourt_spawn_w = to_w(-7.8, 1.1, -18.0)

    for bx, by, bz, rad in (
        (bay1_w[0], bay1_w[1], bay1_w[2], 4.8),
        (bay2_w[0], bay2_w[1], bay2_w[2], 3.8),
    ):
        add_prism_g(bm, bx, by, bz, r_bot=rad + 0.55, r_top=rad + 0.35, height=0.22, sides=12, mat_side=6, mat_top=7)
        add_prism_g(bm, bx, by + 0.22, bz, r_bot=rad - 0.15, r_top=rad - 0.20, height=0.14, sides=12, mat_side=10, mat_top=6)
        add_ring_torus_g(bm, (bx, by + 0.34, bz), major_r=rad + 0.12, minor_r=0.14, major_segs=14, minor_segs=4, mat_idx=8)

    # Heated Repair Ring: concentric radiant amber-orange glowing thermal coil ring!
    add_prism_g(
        bm, repair_w[0], repair_w[1], repair_w[2], r_bot=5.2, r_top=5.0, height=0.18, sides=14, mat_side=7, mat_top=7
    )
    add_ring_torus_g(
        bm, (repair_w[0], repair_w[1] + 0.20, repair_w[2]), major_r=4.4, minor_r=0.22, major_segs=16, minor_segs=4, mat_idx=9
    )
    add_ring_torus_g(
        bm, (repair_w[0], repair_w[1] + 0.20, repair_w[2]), major_r=2.5, minor_r=0.18, major_segs=12, minor_segs=4, mat_idx=9
    )

    # --- E. Sweeping West Alpine Timber Access Bridge from Forest-Glacier Pass ---
    # Smoothly links (-86, terrain=38.8, -464) to Chalet West Forecourt
    b_p0 = (-86.0, terrain_height(-86.0, -464.0) + 0.2, -464.0)
    b_p3 = to_w(-13.8, 0.0, -19.5)
    b_segs = 8
    bw = 4.8
    prev_br = None
    for i in range(b_segs + 1):
        u = i / b_segs
        cx = lerp(b_p0[0], b_p3[0], u)
        cz = lerp(b_p0[2], b_p3[2], u) - 5.0 * math.sin(math.pi * u)
        cy = lerp(b_p0[1], b_p3[1], u) + 0.8 * math.sin(math.pi * u)
        dx = b_p3[0] - b_p0[0]
        dz = b_p3[2] - b_p0[2]
        nx, nz = norm2(-dz, dx)
        cur = (
            (cx - nx * bw, cy, cz - nz * bw),
            (cx + nx * bw, cy, cz + nz * bw),
            (cx - nx * bw, cy - 1.1, cz - nz * bw),
            (cx + nx * bw, cy - 1.1, cz + nz * bw),
            (cx - nx * (bw + 0.35), cy + 1.05, cz - nz * (bw + 0.35)),
            (cx + nx * (bw + 0.35), cy + 1.05, cz + nz * (bw + 0.35)),
        )
        if prev_br is not None:
            add_face_g(bm, [prev_br[0], prev_br[1], cur[1], cur[0]], mat_idx=1)
            add_face_g(bm, [prev_br[2], prev_br[0], cur[0], cur[2]], mat_idx=0)
            add_face_g(bm, [prev_br[1], prev_br[3], cur[3], cur[1]], mat_idx=0)
            add_face_g(bm, [prev_br[3], prev_br[2], cur[2], cur[3]], mat_idx=0)
            add_strut_g(bm, prev_br[4], cur[4], radius=0.22, sides=4, mat_idx=0)
            add_strut_g(bm, prev_br[5], cur[5], radius=0.22, sides=4, mat_idx=0)
        if i in (2, 4, 6):
            for s in (-1.0, 1.0):
                px = cx + s * nx * (bw * 0.72)
                pz = cz + s * nz * (bw * 0.72)
                py_bot = terrain_height(px, pz) - 4.5
                add_strut_g(bm, (px, cy - 0.8, pz), (px, py_bot, pz), radius=0.58, sides=5, mat_idx=0)
        prev_br = cur

    finalize_mesh("Garage_MegaGlacier_IceChalet", bm, root, mat_list, smooth=False)

    return {
        "id": "glacier_ice_chalet",
        "name": "Ice-Chalet Mountain Garage",
        "node": "Garage_MegaGlacier_IceChalet",
        "position": round3((CHALET_X, CHALET_DECK_Y, CHALET_Z)),
        "yaw_deg": round(math.degrees(yaw), 2),
        "aim_direction": round3(CHALET_AIM),
        "door_position": round3(to_w(0.0, 0.0, z_front)),
        "forecourt_spawn": round3(forecourt_spawn_w),
        "turntable_bays": [
            {"id": "Turntable_IceChalet_Interior", "position": round3((bay1_w[0], bay1_w[1] + 0.36, bay1_w[2])), "radius": 4.8},
            {"id": "Turntable_IceChalet_Forecourt", "position": round3((bay2_w[0], bay2_w[1] + 0.36, bay2_w[2])), "radius": 3.8},
        ],
        "repair_ring": {
            "position": round3((repair_w[0], repair_w[1] + 0.2, repair_w[2])),
            "radius": 5.0,
        },
        "notes": "Timber-and-crystal A-frame alpine lodge garage perched on the Frostpeak SE slope overlooking the Frozen Skating Lake.",
    }


# ---------------------------------------------------------------------------
# 3. Shimmering Frozen Skating Lake & Central Ice Sculpture Spire
# ---------------------------------------------------------------------------


def build_frozen_skating_lake(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> dict[str, Any]:
    """Organic scalloped frozen skating basin at (0, -430) with central ice sculpture spire."""
    bm = bmesh.new()
    # 0=ice_lake, 1=ice_solid, 2=ice_crystal, 3=snow_bright, 4=cyan_glow,
    # 5=glacier_rock, 6=gold_trim, 7=updraft_vortex
    mat_list = [
        mats["ice_lake"],
        mats["ice_solid"],
        mats["ice_crystal"],
        mats["snow_bright"],
        mats["cyan_glow"],
        mats["glacier_rock"],
        mats["gold_trim"],
        mats["updraft_vortex"],
    ]

    # --- A. Organic Scalloped Frozen Lake Surface (no hard circle!) ---
    n_seg = 28
    center_v = bm.verts.new(g2b(LAKE_CX, LAKE_ICE_Y, LAKE_CZ))
    inner_ring = []
    outer_ring = []
    skirt_ring = []
    for i in range(n_seg):
        ang = (2.0 * math.pi * i) / n_seg
        # Organic multi-lobe alpine lake contour snugly fitting the terrain bowl
        r_edge = (
            42.5
            + 3.8 * math.sin(2.0 * ang + 0.4)
            + 2.4 * math.cos(3.0 * ang - 0.7)
            + 1.4 * math.sin(5.0 * ang + 1.1)
        )
        r_in = r_edge * 0.58
        ca, sa = math.cos(ang), math.sin(ang)
        inner_ring.append(bm.verts.new(g2b(LAKE_CX + r_in * ca, LAKE_ICE_Y, LAKE_CZ + r_in * sa)))
        outer_ring.append(bm.verts.new(g2b(LAKE_CX + r_edge * ca, LAKE_ICE_Y, LAKE_CZ + r_edge * sa)))
        # Skirt tucks gently below snow shoreline so zero gaps ever appear
        skirt_ring.append(
            bm.verts.new(g2b(LAKE_CX + (r_edge + 3.2) * ca, LAKE_ICE_Y - 2.6, LAKE_CZ + (r_edge + 3.2) * sa))
        )

    for i in range(n_seg):
        j = (i + 1) % n_seg
        f0 = bm.faces.new((center_v, inner_ring[j], inner_ring[i]))
        f0.material_index = 0
        f1 = bm.faces.new((inner_ring[i], inner_ring[j], outer_ring[j], outer_ring[i]))
        f1.material_index = 0
        f2 = bm.faces.new((outer_ring[i], outer_ring[j], skirt_ring[j], skirt_ring[i]))
        f2.material_index = 3

    # Glowing inlaid ice-skating circuit rings on the lake surface
    add_ring_torus_g(
        bm, (LAKE_CX, LAKE_ICE_Y + 0.05, LAKE_CZ), major_r=26.5, minor_r=0.16, major_segs=22, minor_segs=4, mat_idx=4
    )
    add_ring_torus_g(
        bm, (LAKE_CX, LAKE_ICE_Y + 0.05, LAKE_CZ), major_r=14.0, minor_r=0.14, major_segs=16, minor_segs=4, mat_idx=1
    )

    # Frosted glacial shoreline rock/ice outcrops tucked organically around lake perimeter
    shore_angles = [0.25, 0.78, 1.35, 1.92, 2.48, 3.05, 3.65, 4.30, 4.95, 5.60]
    for idx, ang in enumerate(shore_angles):
        r_shore = 44.5 + 3.5 * math.sin(2.0 * ang + 0.4)
        bx = LAKE_CX + r_shore * math.cos(ang)
        bz = LAKE_CZ + r_shore * math.sin(ang)
        by = terrain_height(bx, bz) - 1.6
        add_prism_g(
            bm,
            bx,
            by,
            bz,
            r_bot=4.2 + (idx % 3) * 0.9,
            r_top=2.4 + (idx % 2) * 0.7,
            height=3.6 + (idx % 3) * 0.8,
            sides=6,
            yaw_rad=ang,
            mat_side=5,
            mat_top=3,
        )
        if idx % 2 == 0:
            add_crystal_spire_g(
                bm,
                (bx, by + 2.8, bz),
                (math.cos(ang) * 0.25, 0.95, math.sin(ang) * 0.25),
                length=5.8 + (idx % 3) * 1.4,
                radius=1.1,
                sides=5,
                mat_idx=2,
            )

    # --- B. Central Ice Sculpture Spire at (0, 7.75, -430) ---
    base_y = LAKE_ICE_Y - 0.4
    # 3-tier octagonal frosted-granite & sapphire ice pedestal
    add_prism_g(bm, LAKE_CX, base_y, LAKE_CZ, r_bot=8.2, r_top=6.6, height=1.6, sides=8, mat_side=5, mat_top=3)
    add_prism_g(bm, LAKE_CX, base_y + 1.6, LAKE_CZ, r_bot=5.6, r_top=4.4, height=1.4, sides=8, mat_side=1, mat_top=4)
    add_prism_g(bm, LAKE_CX, base_y + 3.0, LAKE_CZ, r_bot=3.4, r_top=2.2, height=1.2, sides=8, mat_side=2, mat_top=6)

    # Towering central faceted crystal obelisk rising to y = 32.5 m
    add_crystal_spire_g(
        bm, (LAKE_CX, base_y + 3.8, LAKE_CZ), (0.0, 1.0, 0.0), length=21.5, radius=2.6, sides=6, mat_idx=2
    )
    # 6 sculpted radiating swept ice-wing crystal blades
    for i in range(6):
        a = (2.0 * math.pi * i) / 6.0
        ca, sa = math.cos(a), math.sin(a)
        add_crystal_spire_g(
            bm,
            (LAKE_CX + ca * 2.2, base_y + 3.4, LAKE_CZ + sa * 2.2),
            (ca * 0.44, 0.89, sa * 0.44),
            length=12.8,
            radius=1.25,
            sides=5,
            mat_idx=1 if i % 2 == 0 else 2,
        )
        # Smaller low crystalline frost flares around the base
        add_crystal_spire_g(
            bm,
            (LAKE_CX + ca * 5.2, base_y + 1.2, LAKE_CZ + sa * 5.2),
            (ca * 0.65, 0.76, sa * 0.65),
            length=6.4,
            radius=0.85,
            sides=5,
            mat_idx=2,
        )

    # Luminous tilted aurora crown rings orbiting the ice sculpture spire
    add_ring_torus_g(
        bm,
        (LAKE_CX, base_y + 16.5, LAKE_CZ),
        major_r=5.2,
        minor_r=0.30,
        major_segs=16,
        minor_segs=4,
        mat_idx=4,
        tilt_x=math.radians(22.0),
    )
    add_ring_torus_g(
        bm,
        (LAKE_CX, base_y + 19.5, LAKE_CZ),
        major_r=3.6,
        minor_r=0.22,
        major_segs=14,
        minor_segs=4,
        mat_idx=6,
        tilt_x=math.radians(-26.0),
    )

    # Translucent cryo-updraft vortex rings rising around the sculpture
    for k in range(3):
        vy = base_y + 7.5 + k * 7.5
        vr = 7.4 - k * 0.7
        add_ring_torus_g(
            bm, (LAKE_CX, vy, LAKE_CZ), major_r=vr, minor_r=0.32, major_segs=14, minor_segs=4, mat_idx=7
        )

    finalize_mesh("MegaGlacier_FrozenSkatingLake", bm, root, mat_list, smooth=False)

    return {
        "lake_center": round3((LAKE_CX, LAKE_ICE_Y, LAKE_CZ)),
        "spire_apex": round3((LAKE_CX, base_y + 25.3, LAKE_CZ)),
    }


# ---------------------------------------------------------------------------
# 4. Faceted Translucent-Look Ice Crystal Tunnel Arches
# ---------------------------------------------------------------------------


def build_ice_crystal_tunnel(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> dict[str, Any]:
    """Curving translucent-look faceted glacial crystal tunnel arches linking Lake -> Volcano Pass."""
    bm = bmesh.new()
    # 0=ice_solid, 1=ice_crystal, 2=cyan_glow, 3=snow_bright, 4=glacier_rock
    mat_list = [
        mats["ice_solid"],
        mats["ice_crystal"],
        mats["cyan_glow"],
        mats["snow_bright"],
        mats["glacier_rock"],
    ]

    # Cubic Bezier path from East Frozen Lake Shore -> East Glacier Pass toward Volcano
    tp0 = (46.0, -425.0)
    tp1 = (76.0, -438.0)
    tp2 = (114.0, -456.0)
    tp3 = (150.0, -456.0)

    n_arches = 7
    half_span = 9.4
    arch_h = 13.8
    arch_profiles = []
    centers_3d = []

    for i in range(n_arches):
        u = i / (n_arches - 1)
        cx, cz = bezier3(tp0, tp1, tp2, tp3, u)
        u0, u1 = max(0.0, u - 0.01), min(1.0, u + 0.01)
        x0, z0 = bezier3(tp0, tp1, tp2, tp3, u0)
        x1, z1 = bezier3(tp0, tp1, tp2, tp3, u1)
        tx, tz = norm2(x1 - x0, z1 - z0)
        nx, nz = -tz, tx  # Left-right normal perpendicular to highway
        cy = terrain_height(cx, cz)
        centers_3d.append((cx, cy, cz))

        # Evaluate terrain at left & right arch footings so each foot buries cleanly
        lx, lz = cx - nx * half_span, cz - nz * half_span
        rx, rz = cx + nx * half_span, cz + nz * half_span
        ly = terrain_height(lx, lz) - 4.5
        ry = terrain_height(rx, rz) - 4.5
        apex_y = max(cy, terrain_height(lx, lz), terrain_height(rx, rz)) + arch_h

        # Faceted hexagonal gothic-crystal arch profile (7 points)
        prof = [
            (lx, ly, lz),
            (cx - nx * (half_span + 0.8), cy + arch_h * 0.46, cz - nz * (half_span + 0.8)),
            (cx - nx * (half_span * 0.62), apex_y - 2.4, cz - nz * (half_span * 0.62)),
            (cx, apex_y + 1.0, cz),
            (cx + nx * (half_span * 0.62), apex_y - 2.4, cz + nz * (half_span * 0.62)),
            (cx + nx * (half_span + 0.8), cy + arch_h * 0.46, cz + nz * (half_span + 0.8)),
            (rx, ry, rz),
        ]
        arch_profiles.append(prof)

        # Solid sapphire crystal structural rib
        add_tube_along_points_g(bm, prof, radius=1.35, sides=5, mat_idx=0)
        # Glowing cyan inner crystal vein
        inner_v = [(p[0], p[1] - 0.55, p[2]) for p in prof[1:6]]
        add_tube_along_points_g(bm, inner_v, radius=0.40, sides=4, mat_idx=2)

        # Dramatic jagged faceted translucent crystal shards erupting from arch crown & shoulders
        add_crystal_spire_g(bm, prof[3], (0.0, 1.0, 0.0), length=6.8 + (i % 2) * 1.8, radius=1.35, sides=5, mat_idx=1)
        for side_idx, sx in ((2, -1.0), (4, 1.0)):
            add_crystal_spire_g(
                bm,
                prof[side_idx],
                (nx * sx * 0.48, 0.86, nz * sx * 0.48),
                length=5.6,
                radius=1.05,
                sides=5,
                mat_idx=1,
            )
            # Hanging crystal icicle stalactite under upper shoulder
            add_crystal_spire_g(
                bm,
                (prof[side_idx][0], prof[side_idx][1] - 0.6, prof[side_idx][2]),
                (0.0, -1.0, 0.0),
                length=2.8 + (i % 2) * 0.7,
                radius=0.52,
                sides=4,
                mat_idx=1,
            )

        # Grounded frosted boulder footings at both arch bases
        for fx, fy, fz in ((lx, ly, lz), (rx, ry, rz)):
            add_prism_g(bm, fx, fy, fz, r_bot=3.4, r_top=2.2, height=6.5, sides=5, mat_side=4, mat_top=3, cap_bottom=False)

        # Glowing frost-highway curb beacons lining the snow road
        for sx in (-1.0, 1.0):
            bx = cx + sx * nx * (half_span - 1.6)
            bz = cz + sx * nz * (half_span - 1.6)
            by = terrain_height(bx, bz)
            add_prism_g(bm, bx, by - 0.8, bz, r_bot=0.65, r_top=0.45, height=1.8, sides=4, mat_side=0, mat_top=2, cap_bottom=False)

    # Translucent faceted crystal canopy facets bridging upper vault ribs between consecutive arches
    for i in range(n_arches - 1):
        p0 = arch_profiles[i]
        p1 = arch_profiles[i + 1]
        for seg_k in (1, 2, 3, 4):
            add_face_g(bm, [p0[seg_k], p0[seg_k + 1], p1[seg_k + 1], p1[seg_k]], mat_idx=1)
        # Longitudinal crystalline spine ridge connecting arch crowns
        add_strut_g(bm, p0[3], p1[3], radius=0.68, sides=5, mat_idx=0)

    finalize_mesh("MegaGlacier_IceCrystalTunnel", bm, root, mat_list, smooth=False)

    return {
        "entry": round3(centers_3d[0]),
        "mid": round3(centers_3d[len(centers_3d) // 2]),
        "exit": round3(centers_3d[-1]),
    }


# ---------------------------------------------------------------------------
# 5. Breakable Cracked-Ice Secret Vault Wall & Chamber
# ---------------------------------------------------------------------------


def build_cracked_ice_secret_vault(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> dict[str, Any]:
    """Glacial secret treasure alcove sealed by a breakable cracked-ice wall at (68, -482)."""
    vault_y = VAULT_DECK_Y
    yaw = gltf_yaw_from_dir(VAULT_AIM[0], VAULT_AIM[2])
    cyaw, syaw = math.cos(yaw), math.sin(yaw)

    def to_w(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        # Local -Z points outward along VAULT_AIM (SSW toward Frozen Lake)
        wx = VAULT_X + lx * cyaw + lz * syaw
        wy = vault_y + ly
        wz = VAULT_Z - lx * syaw + lz * cyaw
        return (wx, wy, wz)

    # --- A. Static Vault Alcove, Crystal Portal & Sloped Approach Ledge ---
    bm_frame = bmesh.new()
    # 0=glacier_rock, 1=ice_solid, 2=ice_crystal, 3=snow_bright, 4=gold_trim, 5=cyan_glow
    frame_mats = [
        mats["glacier_rock"],
        mats["ice_solid"],
        mats["ice_crystal"],
        mats["snow_bright"],
        mats["gold_trim"],
        mats["cyan_glow"],
    ]

    min_g = min_terrain_footprint(VAULT_X, VAULT_Z + 5.0, 12.0, 12.0, samples=2) - 6.5
    base_h = vault_y - min_g

    # Deeply rooted basalt-and-ice foundation apron under chamber & front approach terrace
    add_box_g(bm_frame, to_w(0.0, -base_h * 0.5, 2.5), (15.0, base_h, 18.0), yaw_rad=yaw, mat_idx=0, top_mat_idx=3)

    # Smooth sloped snow-and-stone approach ramp leading down from the vault forecourt onto the hillside
    r_front_w = to_w(0.0, 0.0, -16.5)
    r_front_gy = terrain_height(r_front_w[0], r_front_w[2]) - 1.5
    r_drop = r_front_gy - vault_y
    add_face_g(
        bm_frame,
        [to_w(-5.5, 0.0, -6.5), to_w(5.5, 0.0, -6.5), to_w(5.5, r_drop, -16.5), to_w(-5.5, r_drop, -16.5)],
        mat_idx=3,
    )
    add_face_g(
        bm_frame,
        [to_w(-5.5, -base_h, -6.5), to_w(-5.5, 0.0, -6.5), to_w(-5.5, r_drop, -16.5), to_w(-5.5, r_drop - 5.0, -16.5)],
        mat_idx=0,
    )
    add_face_g(
        bm_frame,
        [to_w(5.5, 0.0, -6.5), to_w(5.5, -base_h, -6.5), to_w(5.5, r_drop - 5.0, -16.5), to_w(5.5, r_drop, -16.5)],
        mat_idx=0,
    )

    # Chamber walls (left, right, back, vaulted ceiling) cut into the mountainside
    ch_w, ch_h, ch_d = 11.4, 8.4, 10.5
    for sx in (-1.0, 1.0):
        add_box_g(bm_frame, to_w(sx * (ch_w * 0.5 + 1.0), ch_h * 0.5, 4.5), (2.2, ch_h + 1.0, ch_d + 2.0), yaw_rad=yaw, mat_idx=0)
        # Flanking giant sapphire-crystal portal pillars
        add_crystal_spire_g(
            bm_frame, to_w(sx * 6.4, -2.5, -1.2), (sx * 0.14, 0.98, -0.10), length=14.2, radius=1.9, sides=6, mat_idx=1
        )
        add_crystal_spire_g(
            bm_frame, to_w(sx * 7.8, -3.0, -0.2), (sx * 0.34, 0.92, -0.16), length=9.6, radius=1.3, sides=5, mat_idx=2
        )
    # Back wall & thick snow-capped glacier vault roof
    add_box_g(bm_frame, to_w(0.0, ch_h * 0.5, 10.2), (ch_w + 4.4, ch_h + 1.2, 2.2), yaw_rad=yaw, mat_idx=0)
    add_box_g(bm_frame, to_w(0.0, ch_h + 1.2, 4.5), (ch_w + 5.2, 2.6, ch_d + 3.2), yaw_rad=yaw, mat_idx=1, top_mat_idx=3)

    # Vault header keystone crown with glowing cyan runic crystal
    add_crystal_spire_g(bm_frame, to_w(0.0, ch_h + 1.8, -1.0), (0.0, 0.85, -0.52), length=5.2, radius=1.3, sides=5, mat_idx=5)

    # Gilded ice-crystal jackpot treasure dais inside the hidden chamber
    dais_w = to_w(0.0, 0.0, 6.2)
    add_prism_g(bm_frame, dais_w[0], dais_w[1], dais_w[2], r_bot=3.1, r_top=2.4, height=0.85, sides=8, mat_side=1, mat_top=4)
    add_ring_torus_g(bm_frame, (dais_w[0], dais_w[1] + 0.90, dais_w[2]), major_r=2.5, minor_r=0.16, major_segs=16, minor_segs=5, mat_idx=5)

    finalize_mesh("MegaGlacier_SecretVaultChamber", bm_frame, root, frame_mats, smooth=False)

    # --- B. Separate Breakable Cracked-Ice Wall Mesh (Destructible!) ---
    bm_wall = bmesh.new()
    wall_mats = [mats["ice_cracked"], mats["crack_glow"], mats["ice_crystal"]]

    wall_w, wall_h, wall_t = 10.2, 7.8, 1.5
    wall_z = -0.75
    # Chunky faceted fractured ice blocks forming the sealed vault wall
    blocks = [
        (-3.2, 1.9, 3.6, 3.8),
        (0.2, 2.1, 3.4, 4.2),
        (3.4, 1.8, 3.3, 3.6),
        (-3.1, 5.7, 3.8, 3.8),
        (0.3, 5.9, 3.5, 3.6),
        (3.4, 5.5, 3.3, 4.0),
    ]
    for idx, (bx, by, bw, bh) in enumerate(blocks):
        jitter_z = ((idx % 2) - 0.5) * 0.22
        add_box_g(
            bm_wall,
            to_w(bx, by, wall_z + jitter_z),
            (bw - 0.14, bh - 0.14, wall_t + (idx % 3) * 0.16),
            yaw_rad=yaw,
            mat_idx=0 if idx % 3 != 1 else 2,
        )

    # Bold glowing cyan-gold spiderweb fracture seams across the front of the ice wall!
    crack_paths = [
        [to_w(-4.6, 0.5, wall_z - 0.88), to_w(-1.6, 3.9, wall_z - 0.92), to_w(0.3, 4.4, wall_z - 0.95), to_w(4.5, 7.2, wall_z - 0.88)],
        [to_w(-4.3, 7.1, wall_z - 0.88), to_w(-1.4, 4.8, wall_z - 0.92), to_w(0.3, 4.4, wall_z - 0.95), to_w(3.9, 1.1, wall_z - 0.88)],
        [to_w(0.3, 0.4, wall_z - 0.88), to_w(0.3, 4.4, wall_z - 0.95), to_w(-0.4, 7.4, wall_z - 0.88)],
    ]
    for path in crack_paths:
        add_tube_along_points_g(bm_wall, path, radius=0.22, sides=5, mat_idx=1)

    finalize_mesh("Destructible_MegaGlacier_IceVaultWall", bm_wall, root, wall_mats, smooth=False)

    return {
        "destructible": {
            "id": "Destructible_MegaGlacier_IceVaultWall",
            "node": "Destructible_MegaGlacier_IceVaultWall",
            "kind": "cracked_ice_wall",
            "position": round3(to_w(0.0, wall_h * 0.5, wall_z)),
            "size": [wall_w, wall_h, wall_t],
            "yaw_deg": round(math.degrees(yaw), 2),
            "hp": 25.0,
            "rewards": ["solar_box", "all_up"],
            "notes": "Glowing fractured glacial-ice wall sealing the Frostpeak Secret Treasure Vault.",
        },
        "treasure_pos": round3((dais_w[0], dais_w[1] + 1.25, dais_w[2])),
        "portal_pos": round3(to_w(0.0, 0.5, -3.5)),
    }


# ---------------------------------------------------------------------------
# 6. Glacier Star Launch Cannon Bastion
# ---------------------------------------------------------------------------


def build_glacier_star_cannon(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> dict[str, Any]:
    """Elevated octagonal crystal-and-stone bastion with Glacier Star Launch Cannon aimed at Sky Citadel."""
    bm = bmesh.new()
    # 0=glacier_rock, 1=snow_bright, 2=steel_dark, 3=steel_bright, 4=ice_solid,
    # 5=gold_trim, 6=cyan_glow, 7=ice_crystal
    mat_list = [
        mats["glacier_rock"],
        mats["snow_bright"],
        mats["steel_dark"],
        mats["steel_bright"],
        mats["ice_solid"],
        mats["gold_trim"],
        mats["cyan_glow"],
        mats["ice_crystal"],
    ]

    deck_y = terrain_height(CANNON_X, CANNON_Z) + 1.35
    min_g = min_terrain_footprint(CANNON_X, CANNON_Z, 10.5, 10.5, samples=2) - 5.5
    bastion_h = deck_y - min_g

    # Battered octagonal bastion foundation embedded deep into the East Frostpeak ridge
    add_prism_g(
        bm, CANNON_X, min_g, CANNON_Z, r_bot=10.8, r_top=8.6, height=bastion_h, sides=8, mat_side=0, mat_top=1
    )
    add_prism_g(
        bm, CANNON_X, deck_y, CANNON_Z, r_bot=6.2, r_top=5.6, height=0.45, sides=8, mat_side=2, mat_top=3
    )
    add_ring_torus_g(
        bm, (CANNON_X, deck_y + 0.45, CANNON_Z), major_r=5.8, minor_r=0.22, major_segs=20, minor_segs=5, mat_idx=6
    )

    # 4 corner sapphire-ice pylon bollards around the artillery deck
    for i in range(4):
        ang = math.radians(45.0 + i * 90.0)
        px = CANNON_X + 7.4 * math.cos(ang)
        pz = CANNON_Z + 7.4 * math.sin(ang)
        add_crystal_spire_g(bm, (px, deck_y - 0.5, pz), (0.0, 1.0, 0.0), length=4.6, radius=0.85, sides=5, mat_idx=7)

    # Aim directly toward Floating Sky Citadel (0, 165, -90)
    dx = SKY_CITADEL_TARGET[0] - CANNON_X
    dz = SKY_CITADEL_TARGET[2] - CANNON_Z
    ax, az = norm2(dx, dz)
    yaw = gltf_yaw_from_dir(ax, az)
    pitch_deg = 38.0
    pitch_rad = math.radians(pitch_deg)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    # 3D aim unit vector in glTF space
    aim3 = (ax * cp, sp, az * cp)
    pivot = (CANNON_X, deck_y + 2.8, CANNON_Z)

    # Forged-steel & gold trunnion cradle
    cyaw, syaw = math.cos(yaw), math.sin(yaw)
    for sx in (-1.0, 1.0):
        px = CANNON_X + sx * 2.5 * cyaw
        pz = CANNON_Z - sx * 2.5 * syaw
        add_box_g(bm, (px, deck_y + 1.8, pz), (1.1, 3.0, 3.4), yaw_rad=yaw, mat_idx=2, top_mat_idx=5)

    # Stepped hexagonal sapphire-and-gold star cannon barrel
    barrel_pts = [
        (pivot[0] - aim3[0] * 2.6, pivot[1] - aim3[1] * 2.6, pivot[2] - aim3[2] * 2.6),
        (pivot[0] + aim3[0] * 0.5, pivot[1] + aim3[1] * 0.5, pivot[2] + aim3[2] * 0.5),
        (pivot[0] + aim3[0] * 5.2, pivot[1] + aim3[1] * 5.2, pivot[2] + aim3[2] * 5.2),
        (pivot[0] + aim3[0] * 8.4, pivot[1] + aim3[1] * 8.4, pivot[2] + aim3[2] * 8.4),
        (pivot[0] + aim3[0] * 9.6, pivot[1] + aim3[1] * 9.6, pivot[2] + aim3[2] * 9.6),
    ]
    barrel_radii = [2.25, 2.55, 2.05, 1.85, 2.35]
    add_tube_along_points_g(bm, barrel_pts, radius=2.0, radii=barrel_radii, sides=8, mat_idx=4)

    # Gold star-bands & glowing cyan muzzle ring along barrel
    for dist, rad, mi in ((1.8, 2.55, 5), (5.8, 2.15, 5), (9.4, 2.42, 6)):
        rp = (pivot[0] + aim3[0] * dist, pivot[1] + aim3[1] * dist, pivot[2] + aim3[2] * dist)
        add_tube_along_points_g(
            bm,
            [
                (rp[0] - aim3[0] * 0.35, rp[1] - aim3[1] * 0.35, rp[2] - aim3[2] * 0.35),
                (rp[0] + aim3[0] * 0.35, rp[1] + aim3[1] * 0.35, rp[2] + aim3[2] * 0.35),
            ],
            radius=rad,
            sides=8,
            mat_idx=mi,
        )

    # Flanking crystal stabilizer fins on the barrel
    for sx in (-1.0, 1.0):
        fin_base = (
            pivot[0] + aim3[0] * 3.0 + sx * 2.1 * cyaw,
            pivot[1] + aim3[1] * 3.0,
            pivot[2] + aim3[2] * 3.0 - sx * 2.1 * syaw,
        )
        add_crystal_spire_g(
            bm, fin_base, (sx * 0.72 * cyaw + aim3[0] * 0.5, 0.35, -sx * 0.72 * syaw + aim3[2] * 0.5),
            length=4.8, radius=0.68, sides=4, mat_idx=7
        )

    # Glowing cryo-energy breach orb at rear of cannon
    rear_p = (pivot[0] - aim3[0] * 3.2, pivot[1] - aim3[1] * 3.2, pivot[2] - aim3[2] * 3.2)
    add_prism_g(bm, rear_p[0], rear_p[1] - 1.2, rear_p[2], r_bot=1.5, r_top=1.5, height=2.4, sides=8, mat_side=6, mat_top=5)

    finalize_mesh("Cannon_MegaGlacier_FrostPeak", bm, root, mat_list, smooth=False)

    muzzle = barrel_pts[-1]
    return {
        "id": "Cannon_MegaGlacier_FrostPeak",
        "node": "Cannon_MegaGlacier_FrostPeak",
        "position": round3((CANNON_X, deck_y + 1.2, CANNON_Z)),
        "muzzle_position": round3(muzzle),
        "yaw_deg": round(math.degrees(yaw), 2),
        "pitch_deg": pitch_deg,
        "aim_direction": round3(aim3),
        "target_position": round3(SKY_CITADEL_TARGET),
        "launch_velocity": 56.0,
        "notes": "East Frostpeak Glacier Star Launch Cannon launching riders skyward toward the Floating Sky Citadel.",
    }


# ---------------------------------------------------------------------------
# 7. 2 Grind Rails (Rail_MegaGlacier_Chairlift & Rail_MegaGlacier_GlacierCrest)
# ---------------------------------------------------------------------------


def build_grind_rails(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build 2 Alpine Chairlift & Glacier-Crest Grind Rails (Rail_MegaGlacier_*)."""
    rails_manifest: list[dict[str, Any]] = []

    # --- Rail 1: Alpine Chairlift Grind Rail (Frozen Lake -> Ice Chalet -> Ski-Jump Summit) ---
    chairlift_pts = [
        (-25.0, max(terrain_height(-25.0, -454.0) + 2.4, 10.2), -454.0),
        (-30.0, max(terrain_height(-30.0, -470.0) + 6.5, 22.0), -470.0),
        (-31.5, max(terrain_height(-31.5, -488.0) + 10.0, 46.8), -488.0),
        (-25.0, max(terrain_height(-25.0, -508.0) + 8.0, 68.5), -508.0),
        (-16.0, max(terrain_height(-16.0, -528.0) + 10.5, 86.5), -528.0),
        (-7.5, max(terrain_height(-7.5, -546.0) + 21.0, 104.5), -546.0),
        (1.5, SKI_START_Y + 0.9, -562.0),
    ]

    bm1 = bmesh.new()
    # 0=gold_trim (grind rail), 1=cyan_glow, 2=alpine_red, 3=steel_bright, 4=steel_dark, 5=glacier_rock
    r1_mats = [
        mats["gold_trim"],
        mats["cyan_glow"],
        mats["alpine_red"],
        mats["steel_bright"],
        mats["steel_dark"],
        mats["glacier_rock"],
    ]

    # Smooth subdivided grind cable spine
    dense_r1 = [eval_polyline(chairlift_pts, i / 24.0) for i in range(25)]
    add_tube_along_points_g(bm1, dense_r1, radius=0.34, sides=6, mat_idx=0)
    # Parallel return cable offset to the West (-4.2m) for iconic ski-lift look
    return_r1 = [(p[0] - 4.2, p[1], p[2]) for p in dense_r1]
    add_tube_along_points_g(bm1, return_r1, radius=0.16, sides=4, mat_idx=4)

    # 6 Alpine Chairlift Pylons + Crossarms + Hanging Cozy Chairlift Seats on return cable
    for idx in range(6):
        t = 0.08 + idx * 0.165
        px, py, pz = eval_polyline(chairlift_pts, t)
        # Tower center sits between grind cable (px) and return cable (px - 4.2)
        tcx = px - 2.1
        g_y = terrain_height(tcx, pz) - 4.5
        tower_top = py + 1.2
        # Tapered alpine-red steel pylon shaft + rock footing
        add_prism_g(bm1, tcx, g_y, pz, r_bot=1.9, r_top=1.2, height=6.0, sides=6, mat_side=5, mat_top=4)
        add_prism_g(bm1, tcx, g_y + 5.2, pz, r_bot=0.95, r_top=0.55, height=max(3.0, tower_top - (g_y + 5.2)), sides=6, mat_side=2, mat_top=3)
        # Crossarm supporting grind rail & return cable + glowing cyan indicator sheaves
        add_box_g(bm1, (tcx, py - 0.55, pz), (5.2, 0.55, 0.65), mat_idx=3, top_mat_idx=1)
        # Hanging miniature alpine chairlift double-seat off the return cable (well clear of grind line!)
        if idx < 5:
            st = t + 0.075
            sx, sy, sz = eval_polyline(chairlift_pts, st)
            cx_seat = sx - 4.2
            add_strut_g(bm1, (cx_seat, sy, sz), (cx_seat, sy - 2.8, sz), radius=0.12, sides=4, mat_idx=3)
            add_box_g(bm1, (cx_seat, sy - 3.1, sz), (2.2, 0.35, 1.0), mat_idx=2)
            add_box_g(bm1, (cx_seat, sy - 2.35, sz + 0.45), (2.2, 1.3, 0.25), mat_idx=2)

    finalize_mesh("Rail_MegaGlacier_Chairlift", bm1, root, r1_mats, smooth=False)
    rails_manifest.append(
        {
            "id": "Rail_MegaGlacier_Chairlift",
            "node": "Rail_MegaGlacier_Chairlift",
            "name": "Frostpeak Alpine Chairlift Grind Rail",
            "points": [round3(p) for p in chairlift_pts],
            "notes": "Climbs from the Frozen Lake north shore past the Ice-Chalet Garage straight onto the 120m Olympic Ski-Jump Takeoff Deck.",
        }
    )

    # --- Rail 2: Glacier-Crest Grind Rail (Ice Crystal Tunnel -> Secret Vault -> Cannon -> Mid Ski-Jump) ---
    crest_raw = [
        (64.0, -448.0, 5.2),
        (74.0, -468.0, 4.8),
        (82.0, -490.0, 4.8),
        (88.0, -514.0, 4.6),
        (88.0, -536.0, 5.0),
        (68.0, -540.0, 5.4),
        (46.0, -534.0, 5.2),
        (24.0, -522.0, 6.0),
    ]
    crest_pts = [(x, round(terrain_height(x, z) + h_off, 3), z) for x, z, h_off in crest_raw]

    bm2 = bmesh.new()
    # 0=cyan_glow, 1=ice_solid, 2=steel_bright, 3=glacier_rock, 4=gold_trim
    r2_mats = [
        mats["cyan_glow"],
        mats["ice_solid"],
        mats["steel_bright"],
        mats["glacier_rock"],
        mats["gold_trim"],
    ]
    dense_r2 = [eval_polyline(crest_pts, i / 24.0) for i in range(25)]
    add_tube_along_points_g(bm2, dense_r2, radius=0.36, sides=6, mat_idx=0)
    # Secondary underside crystalline keel rail
    under_r2 = [(p[0], p[1] - 0.55, p[2]) for p in dense_r2]
    add_tube_along_points_g(bm2, under_r2, radius=0.22, sides=5, mat_idx=1)

    for idx in range(len(crest_pts)):
        px, py, pz = crest_pts[idx]
        gy = terrain_height(px, pz) - 4.0
        add_strut_g(bm2, (px, py - 0.5, pz), (px, gy, pz), radius=0.46, sides=6, mat_idx=2)
        add_prism_g(bm2, px, gy, pz, r_bot=1.45, r_top=0.95, height=5.2, sides=6, mat_side=3, mat_top=1)
        # Gold accent collar at rail mount
        add_prism_g(bm2, px, py - 0.9, pz, r_bot=0.72, r_top=0.72, height=0.45, sides=6, mat_side=4, mat_top=4)

    finalize_mesh("Rail_MegaGlacier_GlacierCrest", bm2, root, r2_mats, smooth=False)
    rails_manifest.append(
        {
            "id": "Rail_MegaGlacier_GlacierCrest",
            "node": "Rail_MegaGlacier_GlacierCrest",
            "name": "Glacier-Crest Crystal Grind Rail",
            "points": [round3(p) for p in crest_pts],
            "notes": "Sweeps from above the Ice Crystal Tunnel past the Secret Vault and Star Launch Cannon toward the Olympic Ski-Jump mid-run.",
        }
    )

    return rails_manifest


# ---------------------------------------------------------------------------
# 8. Snow-Laden Alpine Pine Clusters & Glacial Boulders
# ---------------------------------------------------------------------------


def build_alpine_pine_clusters(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Build 7 natural clusters of snow-laden alpine pines planted directly on terrain_height(x, z)."""
    bm = bmesh.new()
    # 0=timber_dark, 1=pine_green, 2=snow_bright, 3=ice_crystal
    mat_list = [mats["timber_dark"], mats["pine_green"], mats["snow_bright"], mats["ice_crystal"]]

    # Clusters: West Forest-Glacier bridge, Ice-Chalet slopes, Frozen Lake banks,
    # South valley skirts, East Pass, and northern ridge skirts (all well inside coast_radius!)
    trees = [
        # Cluster 1: West Forest-Glacier Pass (bridging Whisperwood Forest!)
        (-138.0, -448.0, 1.25), (-128.0, -456.0, 1.05), (-122.0, -438.0, 1.15),
        (-112.0, -462.0, 0.95), (-104.0, -442.0, 1.20), (-96.0, -456.0, 1.00),
        # Cluster 2: Ice-Chalet West & North Timber Flank
        (-74.0, -496.0, 1.18), (-68.0, -512.0, 1.08), (-60.0, -524.0, 0.95),
        (-76.0, -478.0, 1.10), (-82.0, -506.0, 1.22),
        # Cluster 3: Frozen Lake West Bank
        (-58.0, -434.0, 1.08), (-62.0, -418.0, 1.20), (-54.0, -402.0, 1.00),
        (-48.0, -390.0, 0.92), (-68.0, -408.0, 1.12),
        # Cluster 4: Frozen Lake South Meadow Rim
        (-28.0, -380.0, 1.05), (-14.0, -374.0, 1.18), (24.0, -378.0, 1.10),
        (38.0, -386.0, 1.22), (48.0, -396.0, 0.98),
        # Cluster 5: East Glacier Pass & Volcano Bridge Flank
        (68.0, -412.0, 1.15), (84.0, -418.0, 1.05), (104.0, -424.0, 1.20),
        (124.0, -430.0, 1.10), (144.0, -434.0, 1.00), (160.0, -444.0, 1.12),
        # Cluster 6: East Ridge Flanking Vault & Cannon
        (112.0, -496.0, 1.05), (120.0, -512.0, 1.15), (108.0, -528.0, 0.92),
        (126.0, -486.0, 1.00), (136.0, -500.0, 1.10),
        # Cluster 7: North-West Frostpeak Shoulder
        (-52.0, -552.0, 0.98), (-66.0, -562.0, 1.10), (-42.0, -572.0, 0.90),
        (-78.0, -546.0, 1.05), (48.0, -572.0, 0.96), (62.0, -582.0, 1.06),
    ]

    for idx, (tx, tz, sc) in enumerate(trees):
        r = math.hypot(tx, tz)
        if r > coast_radius(math.atan2(tz, tx)) - 25.0:
            continue
        gy = terrain_height(tx, tz)
        yaw = (idx * 1.13) % (2.0 * math.pi)
        # Trunk rooted 1.6m below slope terrain
        trunk_h = 4.2 * sc
        add_prism_g(
            bm, tx, gy - 1.6, tz, r_bot=0.62 * sc, r_top=0.38 * sc, height=trunk_h + 1.6,
            sides=5, yaw_rad=yaw, mat_side=0, cap_bottom=False, cap_top=False
        )
        # 3 stacked conical pine tiers + crisp snow-laden white cap on every tier!
        tiers = [
            (2.4, 3.6, 4.4),
            (5.2, 2.8, 3.8),
            (7.7, 2.0, 3.3),
        ]
        for ti, (y_off, rad, th) in enumerate(tiers):
            base = gy + y_off * sc
            tyaw = yaw + ti * 0.45
            # Deep alpine evergreen needle tier
            add_prism_g(
                bm, tx, base, tz, r_bot=rad * sc, r_top=0.0, height=th * sc,
                sides=5, yaw_rad=tyaw, mat_side=1, cap_bottom=False
            )
            # Thick sculpted snow-cap mantle sitting cleanly atop the pine boughs
            add_prism_g(
                bm,
                tx,
                base + th * 0.36 * sc,
                tz,
                r_bot=rad * 0.72 * sc,
                r_top=0.0,
                height=th * 0.72 * sc,
                sides=5,
                yaw_rad=tyaw + 0.15,
                mat_side=2,
                cap_bottom=False,
            )

    # Also scatter 10 dramatic natural glacial sapphire-crystal clusters along the high Frostpeak ridge
    crystal_spots = [
        (-28.0, -565.0, 1.3), (-16.0, -582.0, 1.1), (42.0, -562.0, 1.4),
        (58.0, -552.0, 1.2), (-92.0, -522.0, 1.15), (108.0, -550.0, 1.25),
        (-36.0, -408.0, 0.9), (38.0, -405.0, 0.95), (-118.0, -482.0, 1.1),
        (140.0, -478.0, 1.15),
    ]
    for idx, (cx, cz, sc) in enumerate(crystal_spots):
        gy = terrain_height(cx, cz) - 1.2
        for k in range(3):
            a = idx * 1.4 + k * 2.1
            add_crystal_spire_g(
                bm,
                (cx + math.cos(a) * 1.1 * sc, gy, cz + math.sin(a) * 1.1 * sc),
                (math.cos(a) * 0.28, 0.94, math.sin(a) * 0.28),
                length=(6.8 - k * 1.5) * sc,
                radius=(1.15 - k * 0.2) * sc,
                sides=5,
                mat_idx=3,
            )

    finalize_mesh("MegaGlacier_AlpinePinesAndCrystals", bm, root, mat_list, smooth=False)


# ---------------------------------------------------------------------------
# 9. Boost Pads, Launch Ramps, Switches, Updrafts & Item Spawns
# ---------------------------------------------------------------------------


def build_boost_pads(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build 7 glowing cobalt-cyan boost pads across the Ski-Jump, Lake, Tunnel, and Passes."""
    ski_b1 = ski_jump_center(0.18)
    ski_b2 = ski_jump_center(0.54)
    ski_b3 = ski_jump_center(0.84)

    pad_defs = [
        ("BoostPad_MegaGlacier_01_SkiUpper", ski_b1, (0.0, 0.0, 1.0), 30.0, True),
        ("BoostPad_MegaGlacier_02_SkiMid", ski_b2, (0.0, 0.0, 1.0), 32.0, True),
        ("BoostPad_MegaGlacier_03_SkiKicker", ski_b3, (0.0, 0.0, 1.0), 36.0, True),
        ("BoostPad_MegaGlacier_04_LakeWest", (-24.0, LAKE_ICE_Y + 0.06, -430.0), (0.0, 0.0, -1.0), 26.0, False),
        ("BoostPad_MegaGlacier_05_LakeEast", (24.0, LAKE_ICE_Y + 0.06, -430.0), (0.0, 0.0, 1.0), 26.0, False),
        ("BoostPad_MegaGlacier_06_IceTunnel", (96.0, terrain_height(96.0, -448.0) + 0.14, -448.0), (0.94, 0.0, -0.34), 28.0, False),
        ("BoostPad_MegaGlacier_07_WestPass", (-118.0, terrain_height(-118.0, -446.0) + 0.14, -446.0), (0.98, 0.0, 0.18), 25.0, False),
    ]

    bm = bmesh.new()
    mat_list = [mats["steel_dark"], mats["cyan_glow"], mats["gold_trim"]]
    manifest: list[dict[str, Any]] = []

    for pid, pos, aim, impulse, on_ski in pad_defs:
        ax, _, az = aim
        yaw = gltf_yaw_from_dir(ax, az)
        w, h, l = (6.6, 0.24, 9.6)
        pitch = 0.0
        if on_ski:
            # Match ski-jump local slope pitch
            t_approx = clamp((pos[2] - SKI_Z_START) / (SKI_Z_END - SKI_Z_START), 0.0, 1.0)
            _, ty, tz = ski_jump_tangent(t_approx)
            pitch = math.atan2(ty, tz)
        add_box_g(bm, (pos[0], pos[1] + 0.12, pos[2]), (w, h, l), yaw_rad=yaw, pitch_rad=pitch, mat_idx=0, top_mat_idx=1)
        add_box_g(bm, (pos[0], pos[1] + 0.22, pos[2]), (w * 0.58, 0.08, l * 0.72), yaw_rad=yaw, pitch_rad=pitch, mat_idx=2)
        manifest.append(
            {
                "id": pid,
                "position": round3(pos),
                "size": [w, h, l],
                "yaw_deg": round(math.degrees(yaw), 2),
                "impulse": impulse,
            }
        )

    finalize_mesh("MegaGlacier_BoostPads", bm, root, mat_list, smooth=False)
    return manifest


def build_launch_ramps(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build 3 grounded alpine launch ramps plus register the Olympic Ski-Jump Giant Kicker."""
    lip_c = ski_jump_center(1.0)
    manifest: list[dict[str, Any]] = [
        {
            "id": "Ramp_MegaGlacier_01_OlympicSkiKicker",
            "position": round3(lip_c),
            "size": [15.8, 7.5, 24.0],
            "yaw_deg": 180.0,
            "aim_direction": [0.0, 0.38, 0.925],
            "launch_velocity": 54.0,
            "notes": "Olympic Alpine Mega Ski-Jump giant launch kicker aimed straight south toward the Floating Sky Citadel & City skyline.",
        }
    ]

    chalet_yaw = gltf_yaw_from_dir(CHALET_AIM[0], CHALET_AIM[2])
    c_cy, c_sy = math.cos(chalet_yaw), math.sin(chalet_yaw)
    chalet_ramp_x = CHALET_X + 10.5 * c_cy - 22.0 * c_sy
    chalet_ramp_z = CHALET_Z - 10.5 * c_sy - 22.0 * c_cy

    ramp_defs = [
        {
            "id": "Ramp_MegaGlacier_02_ChaletBalconyJump",
            "pos": (chalet_ramp_x, CHALET_DECK_Y, chalet_ramp_z),
            "size": (9.2, 2.6, 12.0),
            "aim": (0.55, 0.0, 0.835),
            "vel": 28.0,
            "notes": "Ice-Chalet Mountain Garage scenic terrace jump launching southeast over the Frozen Skating Lake.",
        },
        {
            "id": "Ramp_MegaGlacier_03_LakeSouthLeap",
            "pos": (0.0, terrain_height(0.0, -384.0), -384.0),
            "size": (10.5, 2.8, 13.0),
            "aim": (0.0, 0.0, 1.0),
            "vel": 27.0,
            "notes": "Frozen Lake south rim jump launching riders south toward the Cavern Overlook & Central City.",
        },
        {
            "id": "Ramp_MegaGlacier_04_EastPassVolcanoJump",
            "pos": (152.0, terrain_height(152.0, -456.0), -456.0),
            "size": (10.0, 2.8, 13.0),
            "aim": (0.86, 0.0, 0.51),
            "vel": 29.0,
            "notes": "Ice Crystal Tunnel east exit launch ramp bridging Glacier Valley toward Magma Volcano.",
        },
    ]

    bm = bmesh.new()
    mat_list = [mats["cobalt_track"], mats["steel_dark"], mats["cyan_glow"], mats["gold_trim"]]

    for rdef in ramp_defs:
        px, py, pz = rdef["pos"]
        w, h, l = rdef["size"]
        ax, _, az = rdef["aim"]
        ax, az = norm2(ax, az)
        yaw = gltf_yaw_from_dir(ax, az)
        cy, sy = math.cos(yaw), math.sin(yaw)

        def rw(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (px + lx * cy + lz * sy, py + ly, pz - lx * sy + lz * cy)

        hw, hl = w * 0.5, l * 0.5
        # Solid ramp wedge + buried base skirt so it never floats on sloped snow
        skirt = -4.2
        v_bl0 = bm.verts.new(g2b(*rw(-hw, 0.0, hl)))
        v_br0 = bm.verts.new(g2b(*rw(hw, 0.0, hl)))
        v_bl1 = bm.verts.new(g2b(*rw(-hw, skirt, -hl)))
        v_br1 = bm.verts.new(g2b(*rw(hw, skirt, -hl)))
        v_sl0 = bm.verts.new(g2b(*rw(-hw, skirt, hl)))
        v_sr0 = bm.verts.new(g2b(*rw(hw, skirt, hl)))
        v_tl1 = bm.verts.new(g2b(*rw(-hw, h, -hl)))
        v_tr1 = bm.verts.new(g2b(*rw(hw, h, -hl)))

        for fv, mi in (
            ((v_bl0, v_br0, v_tr1, v_tl1), 0),
            ((v_br1, v_bl1, v_tl1, v_tr1), 1),
            ((v_bl1, v_sl0, v_bl0, v_tl1), 1),
            ((v_sr0, v_br1, v_tr1, v_br0), 1),
            ((v_sl0, v_sr0, v_br0, v_bl0), 1),
        ):
            f = bm.faces.new(fv)
            f.material_index = mi

        # Glowing side guide rails & gold takeoff lip strip
        for sx in (-1.0, 1.0):
            add_strut_g(bm, rw(sx * (hw + 0.25), 0.3, hl), rw(sx * (hw + 0.25), h + 0.35, -hl), radius=0.22, sides=5, mat_idx=2)
        add_box_g(bm, rw(0.0, h - 0.15, -hl + 0.4), (w * 0.92, 0.3, 0.9), yaw_rad=yaw, mat_idx=3)

        manifest.append(
            {
                "id": rdef["id"],
                "position": round3((px, py + h * 0.5, pz)),
                "size": [w, h, l],
                "yaw_deg": round(math.degrees(yaw), 2),
                "aim_direction": round3((ax, 0.0, az)),
                "launch_velocity": rdef["vel"],
                "notes": rdef["notes"],
            }
        )

    finalize_mesh("MegaGlacier_LaunchRamps", bm, root, mat_list, smooth=False)
    return manifest


def build_switches_and_updraft_visuals(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build 2 interactive alpine crystal switches and summit access updraft vortex rings."""
    bm = bmesh.new()
    mat_list = [mats["steel_dark"], mats["cyan_glow"], mats["gold_trim"], mats["updraft_vortex"], mats["ice_crystal"]]

    switch_defs = [
        (
            "Switch_MegaGlacier_SkiOverdrive",
            (-20.0, terrain_height(-20.0, -455.0), -455.0),
            "Triggers Frostpeak Ski-Jump Overdrive Gates & boosts summit updraft lift.",
        ),
        (
            "Switch_MegaGlacier_AuroraBeacon",
            (18.0, terrain_height(18.0, -392.0), -392.0),
            "Activates the Frozen Lake Aurora Spire & reveals bonus high-altitude patches.",
        ),
    ]
    switches_manifest = []
    for sid, (sx, sy, sz), notes in switch_defs:
        add_prism_g(bm, sx, sy - 2.2, sz, r_bot=2.4, r_top=1.9, height=2.7, sides=8, mat_side=0, mat_top=2, cap_bottom=False)
        add_prism_g(bm, sx, sy + 0.5, sz, r_bot=1.35, r_top=1.25, height=0.55, sides=8, mat_side=1, mat_top=1, cap_bottom=False)
        add_ring_torus_g(bm, (sx, sy + 0.55, sz), major_r=1.8, minor_r=0.14, major_segs=12, minor_segs=4, mat_idx=1)
        switches_manifest.append(
            {
                "id": sid,
                "position": round3((sx, sy + 0.65, sz)),
                "radius": 2.2,
                "notes": notes,
            }
        )

    # Summit Access Crystal Updraft right behind the Olympic Ski-Jump Starting Tower
    up_x, up_z = SKI_X, SKI_Z_START - 24.0  # (10, -592)
    up_base_y = terrain_height(up_x, up_z)
    # Frosted crystal emitter ring planted into snow crest
    add_prism_g(bm, up_x, up_base_y - 3.5, up_z, r_bot=10.5, r_top=9.0, height=4.2, sides=10, mat_side=0, mat_top=4, cap_bottom=False)
    add_ring_torus_g(bm, (up_x, up_base_y + 0.8, up_z), major_r=8.2, minor_r=0.38, major_segs=14, minor_segs=4, mat_idx=1)
    # Rising translucent cryo-vortex rings guiding riders smoothly up from y=84m to y=126m!
    for k in range(4):
        ry = up_base_y + 7.5 + k * 10.2
        rr = 8.4 - k * 0.55
        add_ring_torus_g(bm, (up_x, ry, up_z), major_r=rr, minor_r=0.35, major_segs=14, minor_segs=4, mat_idx=3)

    finalize_mesh("MegaGlacier_SwitchesAndUpdrafts", bm, root, mat_list, smooth=False)

    updrafts_manifest = [
        {
            "id": "Updraft_MegaGlacier_SummitLift",
            "position": round3((up_x, up_base_y, up_z)),
            "radius": 11.5,
            "min_y": round(up_base_y - 1.0, 2),
            "max_y": 128.0,
            "lift_velocity": 29.0,
            "target_height": 126.0,
            "notes": "Frostpeak Summit Crystal Updraft lifting riders directly onto the 120m Olympic Ski-Jump Start Deck.",
        },
        {
            "id": "Updraft_MegaGlacier_LakeSpire",
            "position": round3((LAKE_CX, LAKE_ICE_Y, LAKE_CZ)),
            "radius": 10.5,
            "min_y": LAKE_ICE_Y,
            "max_y": 48.0,
            "lift_velocity": 22.0,
            "target_height": 46.0,
            "notes": "Frozen Skating Lake central ice-sculpture cryo-thermal column lifting gliders up to the Ice-Chalet terrace.",
        },
    ]

    return switches_manifest, updrafts_manifest


def build_item_spawns(
    root: bpy.types.Object,
    chalet_info: dict[str, Any],
    vault_info: dict[str, Any],
    rails: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Author 16 curated Kirby Air Ride item/box/ability/machine spawns across Glacier Valley."""
    ski_mid = ski_jump_center(0.42)
    rail1_mid = eval_polyline(rails[0]["points"], 0.55)
    rail2_mid = eval_polyline(rails[1]["points"], 0.50)
    bay_pos = chalet_info["turntable_bays"][0]["position"]

    spawn_defs = [
        ("PatchSpawn_MegaGlacier_01", (SKI_X, SKI_START_Y + 1.1, SKI_Z_START - 6.0), "box", "solar_box", "Olympic Ski-Jump Summit Start House"),
        ("PatchSpawn_MegaGlacier_02", (ski_mid[0], ski_mid[1] + 1.4, ski_mid[2]), "patch", "glide", "Olympic Ski-Jump Mid-Run Gate"),
        ("PatchSpawn_MegaGlacier_03", (SKI_X, SKI_KICKER_Y + 1.5, SKI_Z_END - 2.0), "patch", "top_speed", "Olympic Ski-Jump Launch Kicker Lip"),
        ("PatchSpawn_MegaGlacier_04", tuple(vault_info["treasure_pos"]), "box", "solar_box", "Secret Cracked-Ice Vault Jackpot Dais"),
        ("PatchSpawn_MegaGlacier_05", (vault_info["treasure_pos"][0] + 2.2, vault_info["treasure_pos"][1], vault_info["treasure_pos"][2]), "patch", "all_up", "Secret Cracked-Ice Vault Spectrum Crest"),
        ("PatchSpawn_MegaGlacier_06", tuple(bay_pos), "machine_pad", "zephyr_wing", "Ice-Chalet Mountain Garage Turntable Bay"),
        ("PatchSpawn_MegaGlacier_07", tuple(chalet_info["forecourt_spawn"]), "box", "cobalt_box", "Ice-Chalet Garage Forecourt"),
        ("PatchSpawn_MegaGlacier_08", (LAKE_CX + 16.0, LAKE_ICE_Y + 1.0, LAKE_CZ), "ability", "frost_nova", "Frozen Skating Lake East Ice Ring"),
        ("PatchSpawn_MegaGlacier_09", (LAKE_CX - 16.0, LAKE_ICE_Y + 1.0, LAKE_CZ + 12.0), "box", "emerald_box", "Frozen Skating Lake SW Rink"),
        ("PatchSpawn_MegaGlacier_10", (LAKE_CX, LAKE_ICE_Y + 12.5, LAKE_CZ - 7.5), "patch", "glide", "Frozen Lake Spire Updraft Halo"),
        ("PatchSpawn_MegaGlacier_11", (96.0, terrain_height(96.0, -448.0) + 1.2, -448.0), "box", "crimson_box", "Ice Crystal Tunnel Mid-Arcade"),
        ("PatchSpawn_MegaGlacier_12", (134.0, terrain_height(134.0, -458.0) + 1.2, -458.0), "ability", "aegis_orb", "Ice Crystal Tunnel East Arch"),
        ("PatchSpawn_MegaGlacier_13", (CANNON_X - 4.5, terrain_height(CANNON_X, CANNON_Z) + 2.4, CANNON_Z + 2.0), "patch", "boost", "Glacier Star Launch Cannon Bastion"),
        ("PatchSpawn_MegaGlacier_14", (rail1_mid[0], rail1_mid[1] + 1.1, rail1_mid[2]), "patch", "charge", "Alpine Chairlift Grind Rail Mid-Ascent"),
        ("PatchSpawn_MegaGlacier_15", (rail2_mid[0], rail2_mid[1] + 1.1, rail2_mid[2]), "patch", "offense", "Glacier-Crest Grind Rail Apex"),
        ("PatchSpawn_MegaGlacier_16", (-108.0, terrain_height(-108.0, -445.0) + 1.2, -445.0), "ability", "nitro_cell", "West Forest-Glacier Alpine Pass"),
    ]

    manifest = []
    for sid, pos, category, preferred_id, location in spawn_defs:
        empty = bpy.data.objects.new(sid, None)
        empty.location = g2b(*pos)
        bpy.context.scene.collection.objects.link(empty)
        empty.parent = root
        manifest.append(
            {
                "id": sid,
                "position": round3(pos),
                "category": category,
                "preferred_id": preferred_id,
                "location": location,
            }
        )
    return manifest


# ---------------------------------------------------------------------------
# Export, Verification & Manifest Output
# ---------------------------------------------------------------------------


def export_glb(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_normals=True,
        export_materials="EXPORT",
        export_draco_mesh_compression_enable=False,
    )


def verify_glb(glb_path: Path) -> dict[str, Any]:
    raw = glb_path.read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise RuntimeError(f"Invalid GLB header in {glb_path}")
    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise RuntimeError("Missing JSON chunk in GLB")
    json_str = raw[20 : 20 + json_len].decode("utf-8")
    gltf = json.loads(json_str)
    if not gltf.get("scenes") or not gltf["scenes"][0].get("nodes"):
        raise RuntimeError("GLB missing valid scenes[0]")
    if ("/" + "home/") in json_str or ("/" + "Users/") in json_str:
        raise RuntimeError("GLB contains forbidden local path metadata!")

    accessors = gltf.get("accessors", [])
    total_tris = 0
    g_min = [1e9, 1e9, 1e9]
    g_max = [-1e9, -1e9, -1e9]
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if "indices" in prim:
                total_tris += accessors[prim["indices"]]["count"] // 3
            pos_idx = prim.get("attributes", {}).get("POSITION")
            if pos_idx is not None:
                acc = accessors[pos_idx]
                if "min" in acc and "max" in acc:
                    for k in range(3):
                        g_min[k] = min(g_min[k], acc["min"][k])
                        g_max[k] = max(g_max[k], acc["max"][k])

    return {
        "file_bytes": len(raw),
        "scenes": len(gltf.get("scenes", [])),
        "nodes": len(gltf.get("nodes", [])),
        "meshes": len(gltf.get("meshes", [])),
        "materials": len(gltf.get("materials", [])),
        "triangles": total_tris,
        "bounds_min": [round(v, 2) for v in g_min],
        "bounds_max": [round(v, 2) for v in g_max],
    }


def write_manifest(
    chalet_info: dict[str, Any],
    cannon_info: dict[str, Any],
    boost_pads: list[dict[str, Any]],
    ramps: list[dict[str, Any]],
    rails: list[dict[str, Any]],
    switches: list[dict[str, Any]],
    vault_info: dict[str, Any],
    item_spawns: list[dict[str, Any]],
    updrafts: list[dict[str, Any]],
    ski_info: dict[str, Any],
    lake_info: dict[str, Any],
    tunnel_info: dict[str, Any],
) -> None:
    manifest = {
        "biome_id": BIOME_ID,
        "name": BIOME_NAME,
        "model": "models/mega/glacier.glb",
        "center": list(BIOME_CENTER),
        "radius": BIOME_RADIUS,
        "connections": {
            "forest_west_pass": round3((-145.0, terrain_height(-145.0, -445.0), -445.0)),
            "volcano_east_pass": round3((155.0, terrain_height(155.0, -456.0), -456.0)),
            "city_south_lake": round3((0.0, terrain_height(0.0, -384.0), -384.0)),
            "sky_citadel_target": list(SKY_CITADEL_TARGET),
        },
        "garages": [chalet_info],
        "cannons": [cannon_info],
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": rails,
        "switches": switches,
        "destructibles": [vault_info["destructible"]],
        "item_spawns": item_spawns,
        "updrafts": updrafts,
        "landmarks": [
            {
                "id": "MegaGlacier_OlympicSkiJump",
                "name": "Olympic Alpine Mega Ski-Jump Takeoff Deck",
                "position": ski_info["summit_start"],
                "kicker_position": ski_info["kicker_lip"],
                "apex_position": ski_info["tower_apex"],
                "description": "Dramatic 120m Olympic ski-jump tower and cobalt-ice descent deck with 5 glowing blue runway gates launching south toward the Floating Sky Citadel.",
            },
            {
                "id": "Garage_MegaGlacier_IceChalet",
                "name": "Ice-Chalet Mountain Garage",
                "position": chalet_info["position"],
                "description": "Cozy timber-and-crystal A-frame alpine lodge garage with warm glowing windows, sliding hangar doors, twin turntable bays, and heated repair ring.",
            },
            {
                "id": "MegaGlacier_FrozenSkatingLake",
                "name": "Frozen Skating Lake & Central Ice Sculpture Spire",
                "position": lake_info["lake_center"],
                "spire_apex": lake_info["spire_apex"],
                "radius": 43.0,
                "description": "Shimmering scalloped alpine skating lake nestled in the glacier basin around a 25m faceted crystal star spire and cryo-updraft.",
            },
            {
                "id": "MegaGlacier_IceCrystalTunnel",
                "name": "Faceted Ice Crystal Tunnel Arches",
                "position": tunnel_info["mid"],
                "entry_position": tunnel_info["entry"],
                "exit_position": tunnel_info["exit"],
                "description": "Seven curving translucent-look faceted glacial crystal arches spanning the East Glacier highway toward Magma Volcano.",
            },
            {
                "id": "MegaGlacier_SecretVaultChamber",
                "name": "Cracked-Ice Secret Treasure Vault",
                "position": vault_info["destructible"]["position"],
                "treasure_position": vault_info["treasure_pos"],
                "description": "Cliffside crystal treasure alcove sealed by a breakable cracked-ice wall hiding a Solar Strongbox and Spectrum Crest.",
            },
            {
                "id": "Cannon_MegaGlacier_FrostPeak",
                "name": "Glacier Star Launch Cannon",
                "position": cannon_info["position"],
                "description": "Elevated octagonal crystal artillery bastion firing riders skyward toward the Floating Sky Citadel.",
            },
        ],
    }
    MANIFEST_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_OUTPUT_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("MegaGlacierRegion", None)
    bpy.context.scene.collection.objects.link(root)

    ski_info = build_olympic_ski_jump(root, mats)
    chalet_info = build_ice_chalet_garage(root, mats)
    lake_info = build_frozen_skating_lake(root, mats)
    tunnel_info = build_ice_crystal_tunnel(root, mats)
    vault_info = build_cracked_ice_secret_vault(root, mats)
    cannon_info = build_glacier_star_cannon(root, mats)
    rails = build_grind_rails(root, mats)
    build_alpine_pine_clusters(root, mats)
    boost_pads = build_boost_pads(root, mats)
    ramps = build_launch_ramps(root, mats)
    switches, updrafts = build_switches_and_updraft_visuals(root, mats)
    item_spawns = build_item_spawns(root, chalet_info, vault_info, rails)

    export_glb(GLB_OUTPUT_PATH)
    stats = verify_glb(GLB_OUTPUT_PATH)
    write_manifest(
        chalet_info=chalet_info,
        cannon_info=cannon_info,
        boost_pads=boost_pads,
        ramps=ramps,
        rails=rails,
        switches=switches,
        vault_info=vault_info,
        item_spawns=item_spawns,
        updrafts=updrafts,
        ski_info=ski_info,
        lake_info=lake_info,
        tunnel_info=tunnel_info,
    )

    print(f"{BIOME_NAME} generated successfully:")
    print(f"  GLB:       {GLB_OUTPUT_PATH.relative_to(REPO_ROOT)}")
    print(f"  Manifest:  {MANIFEST_OUTPUT_PATH.relative_to(REPO_ROOT)}")
    print(f"  Size:      {stats['file_bytes']:,} bytes ({stats['file_bytes'] / 1024:.1f} KB)")
    print(f"  Triangles: {stats['triangles']:,}")
    print(f"  Nodes:     {stats['nodes']}, Meshes: {stats['meshes']}, Materials: {stats['materials']}")
    print(f"  Bounds Y-up: min={stats['bounds_min']} max={stats['bounds_max']}")


if __name__ == "__main__":
    main()
