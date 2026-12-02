#!/usr/bin/env python3
"""Blender 5.2 procedural generator for Starstride's Mega Island Magma Caldera Volcano.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_volcano.py

Outputs:
    assets/models/mega/volcano.glb
    tools/mega_island/volcano.json

Coordinate convention:
    - Author all geometry and gameplay anchors in glTF/Bevy world space:
      +X east, +Y up, +Z south, 1 unit = 1 meter.
    - Convert to Blender Z-up via g2b(x, y, z) = (x, -z, y) and export with
      export_yup=True so GLB coordinates match volcano.json identically.
    - No circular ground pad is generated; every structure is planted directly
      onto mega_field.terrain_height(x, z) with deep slope-conforming footings.
"""

from __future__ import annotations

import json
import math
import re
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

from mega_field import GARAGE_ANCHORS, terrain_height  # noqa: E402

GLB_OUTPUT_PATH = REPO_ROOT / "assets" / "models" / "mega" / "volcano.glb"
MANIFEST_OUTPUT_PATH = SCRIPT_DIR / "volcano.json"

# Authoritative Mega Island Volcano coordinates (glTF +Y up)
VCX, VCZ = 440.0, -360.0
VOLCANO_RADIUS = 270.0
CALDERA_LAKE_Y = 99.5
CALDERA_LAKE_RADIUS = 45.0
SUMMIT_CROWN_HEIGHT = 145.0
UPDRAFT_MIN_Y = 100.0
UPDRAFT_RING_MIN_Y = 110.0
UPDRAFT_MAX_Y = 220.0
UPDRAFT_RADIUS = 32.0
SKY_CITADEL_TARGET = (0.0, 165.0, -90.0)

FORGE_GX, FORGE_GZ, _FORGE_BIOME = GARAGE_ANCHORS["volcano_forge_hangar"]
FORGE_DECK_Y = round(terrain_height(FORGE_GX, FORGE_GZ) + 0.55, 2)  # ~53.04 m

PRIVATE_PATH_RE = re.compile(
    r"/(?:home|Users)/|[A-Z]:[\\/]|\blocalhost\b|"
    r"\b[\w-]+\.(?:local|lan|internal|home\.arpa|ts\.net)\b|"
    r"(?:https?|file)://[a-z][\w-]*(?=[:/]|$)",
    re.I,
)


# ---------------------------------------------------------------------------
# Coordinate & Math Utilities
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (+X east, +Y up, +Z south) to Blender (+Z up)."""
    return Vector((x, -z, y))


def polar_v(ang_deg: float, radius: float) -> tuple[float, float]:
    """Return (x, z) at polar angle (deg, +X=0, +Z=90) around caldera center."""
    rad = math.radians(ang_deg)
    return (VCX + radius * math.cos(rad), VCZ + radius * math.sin(rad))


def round3(p: tuple[float, float, float]) -> list[float]:
    return [round(p[0], 3), round(p[1], 3), round(p[2], 3)]


def gltf_yaw_from_dir(dx: float, dz: float) -> float:
    """Return glTF Y-axis yaw (radians) so local -Z points along (dx, dz)."""
    return math.atan2(-dx, -dz)


def normalize3(dx: float, dy: float, dz: float) -> tuple[float, float, float]:
    mag = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    return (dx / mag, dy / mag, dz / mag)


def min_terrain_in_radius(cx: float, cz: float, radius: float, samples: int = 8) -> float:
    """Sample minimum terrain_height around a footprint to prevent floating skirts."""
    lo = terrain_height(cx, cz)
    for i in range(samples):
        ang = (2.0 * math.pi * i) / samples
        lo = min(lo, terrain_height(cx + radius * math.cos(ang), cz + radius * math.sin(ang)))
    return lo


def max_terrain_in_radius(cx: float, cz: float, radius: float, samples: int = 8) -> float:
    hi = terrain_height(cx, cz)
    for i in range(samples):
        ang = (2.0 * math.pi * i) / samples
        hi = max(hi, terrain_height(cx + radius * math.cos(ang), cz + radius * math.sin(ang)))
    return hi


def srgb_to_linear(c: float) -> float:
    c = max(0.0, min(1.0, c))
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


def local_to_world_g(
    origin: tuple[float, float, float],
    lx: float,
    ly: float,
    lz: float,
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
) -> tuple[float, float, float]:
    """Transform local point (lx, ly, lz) by X-pitch then Y-yaw around origin in glTF space."""
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    # Pitch around X: positive pitch raises -Z nose toward +Y
    py = ly * cp - lz * sp
    pz = ly * sp + lz * cp
    cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
    wx = lx * cy + pz * sy
    wz = -lx * sy + pz * cy
    return (origin[0] + wx, origin[1] + py, origin[2] + wz)


# ---------------------------------------------------------------------------
# Blender Scene & Material Helpers
# ---------------------------------------------------------------------------


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.55,
    coat_weight: float = 0.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
    double_sided: bool = False,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing on {name}")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    if alpha < 0.999:
        bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
        double_sided = True
    if double_sided and hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        "obsidian_dark": make_material(
            "MegaVolcano_ObsidianDark", "#18131F", metallic=0.22, roughness=0.30, coat_weight=0.32
        ),
        "basalt_rock": make_material(
            "MegaVolcano_BasaltRock", "#2C2534", metallic=0.06, roughness=0.76
        ),
        "basalt_warm": make_material(
            "MegaVolcano_BasaltWarm", "#492B2B", metallic=0.05, roughness=0.70
        ),
        "forged_iron": make_material(
            "MegaVolcano_ForgedIron", "#52464D", metallic=0.80, roughness=0.34
        ),
        "forged_gold": make_material(
            "MegaVolcano_ForgedGold",
            "#F5B82E",
            metallic=0.84,
            roughness=0.24,
            emission_hex="#FF9D1A",
            emission_strength=1.2,
        ),
        "lava_molten": make_material(
            "MegaVolcano_LavaMolten",
            "#FF4E08",
            metallic=0.0,
            roughness=0.22,
            emission_hex="#FF6610",
            emission_strength=4.2,
            double_sided=True,
        ),
        "lava_core": make_material(
            "MegaVolcano_LavaCore",
            "#FFE04A",
            metallic=0.0,
            roughness=0.15,
            emission_hex="#FFD230",
            emission_strength=6.0,
            double_sided=True,
        ),
        "amber_crystal": make_material(
            "MegaVolcano_AmberCrystal",
            "#FF8A18",
            metallic=0.12,
            roughness=0.12,
            coat_weight=0.82,
            emission_hex="#FFA824",
            emission_strength=3.4,
        ),
        "thermal_ring": make_material(
            "MegaVolcano_ThermalRing",
            "#FFBF38",
            metallic=0.0,
            roughness=0.14,
            emission_hex="#FFB020",
            emission_strength=4.4,
            alpha=0.58,
            double_sided=True,
        ),
        "thermal_stream": make_material(
            "MegaVolcano_ThermalStream",
            "#FF9420",
            metallic=0.0,
            roughness=0.16,
            emission_hex="#FFA628",
            emission_strength=3.2,
            alpha=0.34,
            double_sided=True,
        ),
        "energy_bridge": make_material(
            "MegaVolcano_EnergyBridge",
            "#FFAA22",
            metallic=0.15,
            roughness=0.12,
            emission_hex="#FFC438",
            emission_strength=4.0,
            alpha=0.68,
            double_sided=True,
        ),
        "switch_glow": make_material(
            "MegaVolcano_SwitchGlow",
            "#38F0FF",
            metallic=0.20,
            roughness=0.18,
            emission_hex="#26E5FF",
            emission_strength=4.5,
        ),
        "cracked_fissure": make_material(
            "MegaVolcano_CrackedFissure",
            "#FF5C10",
            metallic=0.0,
            roughness=0.20,
            emission_hex="#FF7A18",
            emission_strength=5.2,
        ),
        "rail_gold": make_material(
            "MegaVolcano_RailGold",
            "#FFC83D",
            metallic=0.72,
            roughness=0.20,
            emission_hex="#FFAE20",
            emission_strength=2.8,
        ),
        "boost_pad": make_material(
            "MegaVolcano_BoostPad",
            "#FF9214",
            metallic=0.22,
            roughness=0.22,
            emission_hex="#FF8C10",
            emission_strength=3.6,
        ),
        "ramp_deck": make_material(
            "MegaVolcano_RampDeck", "#2F3549", metallic=0.38, roughness=0.38
        ),
    }


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    parent: bpy.types.Object,
    materials: list[bpy.types.Material],
    *,
    smooth: bool = False,
    recalc_normals: bool = True,
) -> bpy.types.Object:
    if recalc_normals and len(bm.faces) > 0:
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
# BMesh Geometric Primitives (glTF +Y up -> g2b)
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
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
    mat_idx: int = 0,
) -> None:
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    local = [
        (-hx, -hy, -hz),
        (hx, -hy, -hz),
        (hx, hy, -hz),
        (-hx, hy, -hz),
        (-hx, -hy, hz),
        (hx, -hy, hz),
        (hx, hy, hz),
        (-hx, hy, hz),
    ]
    verts = [
        bm.verts.new(g2b(*local_to_world_g(center, lx, ly, lz, yaw_rad, pitch_rad)))
        for lx, ly, lz in local
    ]
    faces = [
        (0, 1, 2, 3),
        (7, 6, 5, 4),
        (0, 4, 5, 1),
        (3, 2, 6, 7),
        (0, 3, 7, 4),
        (1, 5, 6, 2),
    ]
    for idx in faces:
        try:
            f = bm.faces.new([verts[i] for i in idx])
            f.material_index = mat_idx
        except ValueError:
            pass


def add_tapered_prism_g(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    bottom_rx: float,
    bottom_rz: float,
    top_rx: float,
    top_rz: float,
    height: float,
    sides: int = 6,
    yaw_rad: float = 0.0,
    tilt_x: float = 0.0,
    tilt_z: float = 0.0,
    mat_idx: int = 0,
    cap_top: bool = True,
    cap_bottom: bool = False,
) -> None:
    """Add a vertical or slightly leaning tapered N-gon prism grounded at base_center."""
    bx, by, bz = base_center
    cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
    bot_v = []
    top_v = []
    for i in range(sides):
        ang = (2.0 * math.pi * i) / sides
        ca, sa = math.cos(ang), math.sin(ang)
        lx0, lz0 = bottom_rx * ca, bottom_rz * sa
        lx1, lz1 = top_rx * ca, top_rz * sa
        wx0, wz0 = lx0 * cy + lz0 * sy, -lx0 * sy + lz0 * cy
        wx1, wz1 = lx1 * cy + lz1 * sy, -lx1 * sy + lz1 * cy
        bot_v.append(bm.verts.new(g2b(bx + wx0, by, bz + wz0)))
        top_v.append(bm.verts.new(g2b(bx + wx1 + tilt_x, by + height, bz + wz1 + tilt_z)))

    for i in range(sides):
        ni = (i + 1) % sides
        try:
            f = bm.faces.new((bot_v[i], bot_v[ni], top_v[ni], top_v[i]))
            f.material_index = mat_idx
        except ValueError:
            pass
    if cap_top and sides >= 3:
        try:
            f = bm.faces.new(top_v)
            f.material_index = mat_idx
        except ValueError:
            pass
    if cap_bottom and sides >= 3:
        try:
            f = bm.faces.new(list(reversed(bot_v)))
            f.material_index = mat_idx
        except ValueError:
            pass


def add_cylinder_along_g(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    r0: float,
    r1: float,
    sides: int = 8,
    mat_idx: int = 0,
    cap_ends: bool = True,
) -> None:
    """Add a tapered tube from glTF p0 to glTF p1."""
    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < 1e-4:
        return
    tx, ty, tz = dx / length, dy / length, dz / length
    ref = (0.0, 1.0, 0.0) if abs(ty) < 0.92 else (1.0, 0.0, 0.0)
    # right = normalize(cross(tangent, ref))
    rx = ty * ref[2] - tz * ref[1]
    ry = tz * ref[0] - tx * ref[2]
    rz = tx * ref[1] - ty * ref[0]
    rx, ry, rz = normalize3(rx, ry, rz)
    # up = cross(right, tangent)
    ux = ry * tz - rz * ty
    uy = rz * tx - rx * tz
    uz = rx * ty - ry * tx

    ring0 = []
    ring1 = []
    for i in range(sides):
        ang = (2.0 * math.pi * i) / sides
        ca, sa = math.cos(ang), math.sin(ang)
        ox = rx * ca + ux * sa
        oy = ry * ca + uy * sa
        oz = rz * ca + uz * sa
        ring0.append(bm.verts.new(g2b(p0[0] + r0 * ox, p0[1] + r0 * oy, p0[2] + r0 * oz)))
        ring1.append(bm.verts.new(g2b(p1[0] + r1 * ox, p1[1] + r1 * oy, p1[2] + r1 * oz)))

    for i in range(sides):
        ni = (i + 1) % sides
        try:
            f = bm.faces.new((ring0[i], ring0[ni], ring1[ni], ring1[i]))
            f.material_index = mat_idx
        except ValueError:
            pass
    if cap_ends:
        try:
            f = bm.faces.new(list(reversed(ring0)))
            f.material_index = mat_idx
        except ValueError:
            pass
        try:
            f = bm.faces.new(ring1)
            f.material_index = mat_idx
        except ValueError:
            pass


def add_torus_ring_g(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    major_r: float,
    minor_r: float,
    major_seg: int = 24,
    minor_seg: int = 6,
    tilt_x_rad: float = 0.0,
    tilt_z_rad: float = 0.0,
    yaw_rad: float = 0.0,
    mat_idx: int = 0,
) -> None:
    """Add a glowing tilted & yawed torus ring centered at glTF center."""
    cx, cy, cz = center
    ctx, stx = math.cos(tilt_x_rad), math.sin(tilt_x_rad)
    ctz, stz = math.cos(tilt_z_rad), math.sin(tilt_z_rad)
    cyw, syw = math.cos(yaw_rad), math.sin(yaw_rad)
    rings: list[list[bmesh.types.BMVert]] = []
    for i in range(major_seg):
        theta = (2.0 * math.pi * i) / major_seg
        ct, st = math.cos(theta), math.sin(theta)
        ring = []
        for j in range(minor_seg):
            phi = (2.0 * math.pi * j) / minor_seg
            cp, sp = math.cos(phi), math.sin(phi)
            rr = major_r + minor_r * cp
            lx = rr * ct
            ly = minor_r * sp
            lz = rr * st
            # Tilt around X, then Z, then Y-yaw into glTF world
            y1 = ly * ctx - lz * stx
            z1 = ly * stx + lz * ctx
            x2 = lx * ctz - y1 * stz
            y2 = lx * stz + y1 * ctz
            x3 = x2 * cyw + z1 * syw
            z3 = -x2 * syw + z1 * cyw
            ring.append(bm.verts.new(g2b(cx + x3, cy + y2, cz + z3)))
        rings.append(ring)

    for i in range(major_seg):
        ni = (i + 1) % major_seg
        for j in range(minor_seg):
            nj = (j + 1) % minor_seg
            try:
                f = bm.faces.new((rings[i][j], rings[ni][j], rings[ni][nj], rings[i][nj]))
                f.material_index = mat_idx
            except ValueError:
                pass


def add_crystal_spire_g(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    radius: float,
    height: float,
    tilt_x: float = 0.0,
    tilt_z: float = 0.0,
    yaw_rad: float = 0.0,
    mat_idx: int = 0,
) -> None:
    """Add a 6-sided pointed amber/obsidian crystal spire."""
    bx, by, bz = base
    sides = 6
    mid_h = height * 0.68
    bot_v = []
    mid_v = []
    for i in range(sides):
        ang = yaw_rad + (2.0 * math.pi * i) / sides
        ca, sa = math.cos(ang), math.sin(ang)
        bot_v.append(bm.verts.new(g2b(bx + radius * 0.92 * ca, by, bz + radius * 0.92 * sa)))
        mid_v.append(
            bm.verts.new(
                g2b(
                    bx + radius * 1.08 * ca + tilt_x * 0.68,
                    by + mid_h,
                    bz + radius * 1.08 * sa + tilt_z * 0.68,
                )
            )
        )
    tip = bm.verts.new(g2b(bx + tilt_x, by + height, bz + tilt_z))
    for i in range(sides):
        ni = (i + 1) % sides
        try:
            f1 = bm.faces.new((bot_v[i], bot_v[ni], mid_v[ni], mid_v[i]))
            f1.material_index = mat_idx
            f2 = bm.faces.new((mid_v[i], mid_v[ni], tip))
            f2.material_index = mat_idx
        except ValueError:
            pass


def add_wedge_ramp_g(
    bm: bmesh.types.BMesh,
    origin: tuple[float, float, float],
    width: float,
    length: float,
    back_height: float,
    front_height: float,
    footing_depth: float,
    yaw_rad: float,
    deck_mat: int,
    side_mat: int,
    glow_mat: int,
) -> None:
    """Build a solid obsidian launch ramp rising along local -Z from back (+Z/2) to lip (-Z/2)."""
    hw = width * 0.5
    hl = length * 0.5
    # 8 vertices: bottom sunk by footing_depth, top sloped from back_height to front_height
    corners = [
        (-hw, -footing_depth, hl),   # 0 back-left-bot
        (hw, -footing_depth, hl),    # 1 back-right-bot
        (hw, -footing_depth, -hl),   # 2 front-right-bot
        (-hw, -footing_depth, -hl),  # 3 front-left-bot
        (-hw, back_height, hl),      # 4 back-left-top
        (hw, back_height, hl),       # 5 back-right-top
        (hw, front_height, -hl),     # 6 front-right-top
        (-hw, front_height, -hl),    # 7 front-left-top
    ]
    verts = [bm.verts.new(g2b(*local_to_world_g(origin, *c, yaw_rad))) for c in corners]
    specs = [
        ((4, 5, 6, 7), deck_mat),
        ((0, 3, 2, 1), side_mat),
        ((0, 1, 5, 4), side_mat),
        ((2, 3, 7, 6), side_mat),
        ((0, 4, 7, 3), side_mat),
        ((1, 2, 6, 5), side_mat),
    ]
    for idxs, mi in specs:
        try:
            f = bm.faces.new([verts[i] for i in idxs])
            f.material_index = mi
        except ValueError:
            pass

    # Glowing side guide rails + 3 boost chevrons on ramp deck
    pitch = math.atan2(front_height - back_height, length)
    for side in (-1.0, 1.0):
        mid_y = (back_height + front_height) * 0.5 + 0.35
        rc = local_to_world_g(origin, side * (hw - 0.35), mid_y, 0.0, yaw_rad)
        add_box_g(bm, rc, (0.55, 0.72, length * 0.96), yaw_rad=yaw_rad, pitch_rad=pitch, mat_idx=glow_mat)

    for k in range(3):
        t = 0.25 + k * 0.25
        lz = hl * (1.0 - 2.0 * t)
        ly = back_height + (front_height - back_height) * t + 0.08
        for side in (-1.0, 1.0):
            p_tip = local_to_world_g(origin, 0.0, ly + 0.10, lz - 1.1, yaw_rad)
            p_wing = local_to_world_g(origin, side * (hw * 0.58), ly - 0.04, lz + 0.7, yaw_rad)
            add_cylinder_along_g(bm, p_tip, p_wing, 0.28, 0.28, sides=5, mat_idx=glow_mat)


# ---------------------------------------------------------------------------
# 1. Molten Caldera Lake & Obsidian Caldera Crown (Rising to ~145 m)
# ---------------------------------------------------------------------------


def build_caldera_lake_and_crown(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm_lake = bmesh.new()
    lake_mats = [mats["lava_molten"], mats["lava_core"], mats["obsidian_dark"]]

    # Concentric molten caldera lake discs at y = CALDERA_LAKE_Y (99.5 m)
    segs = 28
    rings_spec = [
        (0.0, CALDERA_LAKE_Y + 0.65),
        (12.0, CALDERA_LAKE_Y + 0.48),
        (24.0, CALDERA_LAKE_Y + 0.22),
        (36.0, CALDERA_LAKE_Y + 0.05),
        (CALDERA_LAKE_RADIUS + 4.0, CALDERA_LAKE_Y - 1.4),  # Outer skirt tucked into crater slope
    ]
    center_v = bm_lake.verts.new(g2b(VCX, rings_spec[0][1], VCZ))
    ring_verts: list[list[bmesh.types.BMVert]] = []
    for r, y in rings_spec[1:]:
        rv = []
        for i in range(segs):
            ang = (2.0 * math.pi * i) / segs
            # Subtle organic magma ripple
            wob = 1.0 + 0.04 * math.sin(5.0 * ang) if r > 30.0 else 1.0
            px = VCX + r * wob * math.cos(ang)
            pz = VCZ + r * wob * math.sin(ang)
            py = y
            if r > 40.0:
                py = min(y, terrain_height(px, pz) - 1.5)
            rv.append(bm_lake.verts.new(g2b(px, py, pz)))
        ring_verts.append(rv)

    # Inner super-bright golden magma core
    for i in range(segs):
        ni = (i + 1) % segs
        f = bm_lake.faces.new((center_v, ring_verts[0][i], ring_verts[0][ni]))
        f.material_index = 1

    # Outer molten orange rings
    for ri in range(len(ring_verts) - 1):
        mat_i = 1 if ri == 0 else 0
        for i in range(segs):
            ni = (i + 1) % segs
            f = bm_lake.faces.new(
                (ring_verts[ri][i], ring_verts[ri + 1][i], ring_verts[ri + 1][ni], ring_verts[ri][ni])
            )
            f.material_index = mat_i

    # Floating cooled obsidian crust plates & glowing magma vent rib ring
    for i in range(9):
        ang = math.radians(i * 40.0 + 14.0)
        dist = 18.5 + (i % 3) * 6.5
        px = VCX + dist * math.cos(ang)
        pz = VCZ + dist * math.sin(ang)
        add_tapered_prism_g(
            bm_lake,
            (px, CALDERA_LAKE_Y - 0.6, pz),
            bottom_rx=4.2 + (i % 2) * 1.4,
            bottom_rz=3.0 + (i % 3) * 0.8,
            top_rx=3.2 + (i % 2) * 1.0,
            top_rz=2.2 + (i % 3) * 0.6,
            height=1.6 + (i % 2) * 0.5,
            sides=6,
            yaw_rad=ang,
            mat_idx=2,
            cap_top=True,
        )

    # Incandescent vent ring right around the thermal throat
    add_torus_ring_g(
        bm_lake,
        (VCX, CALDERA_LAKE_Y + 0.9, VCZ),
        major_r=14.5,
        minor_r=1.1,
        major_seg=22,
        minor_seg=6,
        mat_idx=1,
    )
    finalize_mesh("MegaVolcano_CalderaLake", bm_lake, root, lake_mats, smooth=True, recalc_normals=False)

    # Sculpted Obsidian Caldera Crown Teeth & Jagged Rim Peaks rising to y ≈ 145 m!
    bm_crown = bmesh.new()
    crown_mats = [mats["obsidian_dark"], mats["basalt_warm"], mats["lava_molten"], mats["amber_crystal"]]

    # Dramatic monumental obsidian caldera crown spires planted directly on terrain_height
    crown_peaks = [
        # (ang_deg, r, base_r, height, tilt_inward, has_crystal)
        (28.0, 64.0, 11.0, 27.0, 5.0, True),   # Highest ENE crown peak -> ~145 m!
        (46.0, 66.0, 10.5, 25.5, 4.5, True),   # SE high crown -> ~144 m!
        (74.0, 66.0, 9.5, 24.0, 4.0, False),   # SSE spire -> ~140 m
        (96.0, 64.0, 10.0, 25.0, 4.2, True),   # South sentinel crown -> ~141 m
        (178.0, 64.0, 9.0, 23.0, 3.8, True),   # West tooth spire -> ~130 m
        (214.0, 65.0, 9.5, 25.0, 4.5, False),  # WNW crown -> ~134 m
        (238.0, 65.0, 11.0, 28.0, 5.2, True),  # NW twin crown -> ~141 m!
        (268.0, 63.0, 10.0, 26.0, 4.8, True),  # North crown -> ~138 m
        (298.0, 56.0, 9.5, 24.0, 3.5, False),  # NNE dam spire reinforcing NE caldera lip
        (325.0, 52.0, 10.5, 26.0, 4.0, True),  # NE cliff retaining tooth spire
        (348.0, 55.0, 9.0, 22.0, 3.5, False),  # ENE retaining tooth
    ]
    for idx, (ang, r, br, h, tilt_in, has_crys) in enumerate(crown_peaks):
        px, pz = polar_v(ang, r)
        base_y = min_terrain_in_radius(px, pz, br * 0.8) - 4.5
        rad = math.radians(ang)
        # Lean slightly inward over the molten caldera for iconic volcanic silhouette
        tx = -math.cos(rad) * tilt_in
        tz = -math.sin(rad) * tilt_in
        add_tapered_prism_g(
            bm_crown,
            (px, base_y, pz),
            bottom_rx=br,
            bottom_rz=br * 0.85,
            top_rx=br * 0.20,
            top_rz=br * 0.16,
            height=h + (terrain_height(px, pz) - base_y),
            sides=6,
            yaw_rad=rad + 0.3,
            tilt_x=tx,
            tilt_z=tz,
            mat_idx=0 if idx % 2 == 0 else 1,
            cap_top=True,
        )
        # Glowing magma vein rib running up the inner face of each major spire
        top_y = terrain_height(px, pz) + h * 0.72
        v_bot = (px - math.cos(rad) * (br * 0.65), terrain_height(px, pz) - 1.0, pz - math.sin(rad) * (br * 0.65))
        v_top = (px + tx * 0.72 - math.cos(rad) * 1.4, top_y, pz + tz * 0.72 - math.sin(rad) * 1.4)
        add_cylinder_along_g(bm_crown, v_bot, v_top, 0.85, 0.30, sides=5, mat_idx=2)
        if has_crys:
            cx = px - math.cos(rad) * (br * 0.35)
            cz = pz - math.sin(rad) * (br * 0.35)
            cy = terrain_height(cx, cz) - 1.5
            add_crystal_spire_g(
                bm_crown,
                (cx, cy, cz),
                radius=2.4,
                height=14.0 + (idx % 3) * 3.0,
                tilt_x=tx * 0.8,
                tilt_z=tz * 0.8,
                yaw_rad=rad,
                mat_idx=3,
            )

    # Reinforce NE caldera rim lip (ang 295..355) with obsidian retaining crag wall so lake is framed
    for step in range(6):
        ang = 296.0 + step * 11.0
        px, pz = polar_v(ang, 49.0)
        ty = terrain_height(px, pz)
        base_y = min(ty - 6.0, CALDERA_LAKE_Y - 12.0)
        top_target = max(ty + 4.5, CALDERA_LAKE_Y + 6.5)
        add_tapered_prism_g(
            bm_crown,
            (px, base_y, pz),
            bottom_rx=8.5,
            bottom_rz=7.0,
            top_rx=5.8,
            top_rz=4.6,
            height=top_target - base_y,
            sides=6,
            yaw_rad=math.radians(ang),
            mat_idx=0,
            cap_top=True,
        )

    finalize_mesh("MegaVolcano_CalderaCrown", bm_crown, root, crown_mats, smooth=False)


# ---------------------------------------------------------------------------
# 2. Colossal Super-Thermal Updraft Chimney (y = 110 m .. 220 m)
# ---------------------------------------------------------------------------


def build_super_thermal_updraft(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm = bmesh.new()
    up_mats = [mats["thermal_ring"], mats["thermal_stream"], mats["lava_core"]]

    # 11 swirling glowing golden-amber updraft rings rising from y = 110 m to y = 220 m
    num_rings = 11
    for i in range(num_rings):
        t = i / (num_rings - 1)
        y = UPDRAFT_RING_MIN_Y + (UPDRAFT_MAX_Y - UPDRAFT_RING_MIN_Y) * t
        # Gently flare outward with helical sway toward top
        major_r = 21.0 + 10.5 * t + 1.8 * math.sin(t * math.pi * 3.0)
        minor_r = 0.85 + 0.35 * (1.0 - t * 0.4)
        tilt_phase = i * 0.72
        tilt_x = math.radians(7.5 * math.sin(tilt_phase))
        tilt_z = math.radians(7.5 * math.cos(tilt_phase))
        sway_x = 2.0 * math.cos(tilt_phase)
        sway_z = 2.0 * math.sin(tilt_phase)
        add_torus_ring_g(
            bm,
            (VCX + sway_x, y, VCZ + sway_z),
            major_r=major_r,
            minor_r=minor_r,
            major_seg=22,
            minor_seg=5,
            tilt_x_rad=tilt_x,
            tilt_z_rad=tilt_z,
            mat_idx=0 if i % 3 != 0 else 2,
        )

    # 3 sweeping translucent golden-amber helical air-stream ribbons from y = 104 m to y = 222 m
    helix_steps = 28
    for strand in range(3):
        base_ang = (2.0 * math.pi * strand) / 3.0
        prev_l = prev_r = None
        for s in range(helix_steps + 1):
            t = s / helix_steps
            y = 104.0 + 118.0 * t
            ang = base_ang + t * math.pi * 3.2
            r = 19.5 + 11.0 * t
            rib_h = 3.2 * (1.0 - 0.25 * abs(2.0 * t - 1.0))
            px = VCX + r * math.cos(ang)
            pz = VCZ + r * math.sin(ang)
            # Vertical-tilted ribbon edge pair
            p_lo = (px, y - rib_h * 0.5, pz)
            p_hi = (px + 0.9 * math.cos(ang), y + rib_h * 0.5, pz + 0.9 * math.sin(ang))
            v_lo = bm.verts.new(g2b(*p_lo))
            v_hi = bm.verts.new(g2b(*p_hi))
            if prev_l is not None and prev_r is not None:
                try:
                    f = bm.faces.new((prev_l, v_lo, v_hi, prev_r))
                    f.material_index = 1
                except ValueError:
                    pass
            prev_l, prev_r = v_lo, v_hi

    # Rising luminous ember diamonds swirling inside the chimney
    for k in range(18):
        t = (k + 0.5) / 18.0
        y = 108.0 + 108.0 * t
        ang = k * 1.45
        r = 12.0 + (k % 4) * 4.5
        ex = VCX + r * math.cos(ang)
        ez = VCZ + r * math.sin(ang)
        add_box_g(bm, (ex, y, ez), (1.3, 2.8, 1.3), yaw_rad=ang, pitch_rad=0.35, mat_idx=2)

    finalize_mesh("MegaVolcano_SuperThermalUpdraft", bm, root, up_mats, smooth=True, recalc_normals=False)


# ---------------------------------------------------------------------------
# 3. Summit Sky-Jump Takeoff Deck (Perched on WSW Caldera Lip -> Sky Citadel)
# ---------------------------------------------------------------------------


def build_summit_sky_jump_deck(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[dict[str, Any], dict[str, Any]]:
    bm = bmesh.new()
    deck_mats = [
        mats["obsidian_dark"],
        mats["ramp_deck"],
        mats["forged_gold"],
        mats["lava_molten"],
        mats["boost_pad"],
    ]

    # Perched on WSW caldera lip at ang = 148.5 deg, r = 64 m -> aimed at Sky Citadel (0, 165, -90)
    dx_t = SKY_CITADEL_TARGET[0] - VCX
    dz_t = SKY_CITADEL_TARGET[2] - VCZ
    dir_x, _, dir_z = normalize3(dx_t, 0.0, dz_t)
    lip_ang_deg = math.degrees(math.atan2(dir_z, dir_x))  # ~148.5 deg
    deck_x, deck_z = polar_v(lip_ang_deg, 65.0)
    deck_y = terrain_height(deck_x, deck_z) + 1.8  # ~110.4 m
    yaw = gltf_yaw_from_dir(dir_x, dir_z)

    # Massive tapered obsidian piers extending deep into terrain_height underneath deck
    for side in (-6.8, 0.0, 6.8):
        for depth_off in (-8.5, 4.5):
            px, _, pz = local_to_world_g((deck_x, deck_y, deck_z), side, 0.0, depth_off, yaw)
            py_ground = terrain_height(px, pz) - 5.5
            pier_h = max(6.0, deck_y - py_ground)
            add_tapered_prism_g(
                bm,
                (px, py_ground, pz),
                bottom_rx=3.2,
                bottom_rz=3.2,
                top_rx=2.1,
                top_rz=2.1,
                height=pier_h,
                sides=6,
                yaw_rad=yaw,
                mat_idx=0,
                cap_top=True,
            )

    # Broad cantilevered obsidian takeoff platform
    add_box_g(bm, (deck_x, deck_y - 1.1, deck_z), (19.0, 2.2, 24.0), yaw_rad=yaw, mat_idx=0)
    # Glowing gold trim cornice around deck
    add_box_g(bm, (deck_x, deck_y - 0.1, deck_z), (19.6, 0.45, 24.6), yaw_rad=yaw, mat_idx=2)

    # Sweeping upward-angled Sky-Jump Launch Ramp on the forward half of the deck
    ramp_pos = local_to_world_g((deck_x, deck_y, deck_z), 0.0, 0.0, -5.5, yaw)
    add_wedge_ramp_g(
        bm,
        ramp_pos,
        width=13.5,
        length=16.0,
        back_height=0.25,
        front_height=4.8,
        footing_depth=1.8,
        yaw_rad=yaw,
        deck_mat=1,
        side_mat=0,
        glow_mat=4,
    )

    # Twin flaming obsidian beacon pylons flanking the takeoff lip
    for side in (-8.8, 8.8):
        bx, by, bz = local_to_world_g((deck_x, deck_y, deck_z), side, 0.0, -10.5, yaw)
        add_tapered_prism_g(
            bm, (bx, by - 1.0, bz), 1.9, 1.9, 0.9, 0.9, 12.5, sides=6, yaw_rad=yaw, mat_idx=0
        )
        # Flaming golden brazier crown
        add_torus_ring_g(bm, (bx, by + 11.8, bz), 1.5, 0.35, major_seg=12, minor_seg=5, mat_idx=2)
        add_crystal_spire_g(bm, (bx, by + 11.4, bz), 1.0, 4.2, yaw_rad=yaw, mat_idx=3)

    # Pre-launch boost strip at rear of takeoff deck
    bp_pos = local_to_world_g((deck_x, deck_y + 0.16, deck_z), 0.0, 0.0, 7.2, yaw)
    add_box_g(bm, bp_pos, (8.2, 0.24, 9.0), yaw_rad=yaw, mat_idx=4)

    finalize_mesh("MegaVolcano_SummitSkyJumpDeck", bm, root, deck_mats, smooth=False)

    ramp_manifest = {
        "id": "Ramp_MegaVolcano_SummitSkyJump",
        "position": round3((ramp_pos[0], ramp_pos[1] + 2.4, ramp_pos[2])),
        "size": [13.5, 4.8, 16.0],
        "yaw_deg": round(math.degrees(yaw), 2),
        "aim_direction": [round(dir_x, 3), 0.28, round(dir_z, 3)],
        "launch_velocity": 48.0,
        "biome": "volcano",
        "notes": "Cantilevered obsidian summit sky-jump deck on the WSW caldera lip aimed straight at Floating Sky Citadel (0, 165, -90).",
    }
    boost_manifest = {
        "id": "BoostPad_MegaVolcano_SummitDeck",
        "position": round3(bp_pos),
        "size": [8.2, 0.24, 9.0],
        "yaw_deg": round(math.degrees(yaw), 2),
        "impulse": 32.0,
        "biome": "volcano",
    }
    return ramp_manifest, boost_manifest


# ---------------------------------------------------------------------------
# 4. Volcanic Forge Blast-Door Hangar Garage at (+320, -255)
# ---------------------------------------------------------------------------


def build_volcano_forge_hangar(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Build the armored obsidian Volcanic Forge Blast-Door Hangar Garage."""
    bm = bmesh.new()
    h_mats = [
        mats["obsidian_dark"],   # 0
        mats["forged_iron"],     # 1
        mats["basalt_rock"],     # 2
        mats["lava_molten"],     # 3
        mats["forged_gold"],     # 4
        mats["lava_core"],       # 5
        mats["ramp_deck"],       # 6
        mats["boost_pad"],       # 7
    ]

    # Face SW downhill toward City center (0, 0) along the volcanic flank
    dir_x, _, dir_z = normalize3(-FORGE_GX, 0.0, -FORGE_GZ)
    yaw = gltf_yaw_from_dir(dir_x, dir_z)
    origin = (FORGE_GX, FORGE_DECK_Y, FORGE_GZ)
    roof_y = FORGE_DECK_Y + 18.0

    # Deep foundation plinth locking into the sloped mountainside (zero floating edges)
    min_g = min_terrain_in_radius(FORGE_GX, FORGE_GZ, 26.0, samples=12) - 5.0
    plinth_h = max(8.0, FORGE_DECK_Y - min_g)
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, -plinth_h * 0.5, -2.5, yaw),
        (46.0, plinth_h, 46.0),
        yaw_rad=yaw,
        mat_idx=2,
    )
    # Armored forecourt deck cap & retaining buttresses on downhill front (-Z)
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, -0.35, -2.5, yaw),
        (47.2, 0.7, 47.2),
        yaw_rad=yaw,
        mat_idx=0,
    )
    for bx in (-19.0, -9.5, 0.0, 9.5, 19.0):
        px, _, pz = local_to_world_g(origin, bx, 0.0, -25.8, yaw)
        gy = terrain_height(px, pz) - 4.0
        add_tapered_prism_g(
            bm, (px, gy, pz), 3.4, 3.8, 2.2, 2.2, max(6.0, FORGE_DECK_Y - gy), sides=6, yaw_rad=yaw, mat_idx=0
        )

    # Smooth wide SW approach drive-up ramp connecting downhill terrain to the forecourt (-Z)
    appr_origin = local_to_world_g(origin, 0.0, 0.0, -37.0, yaw)
    appr_foot_pt = local_to_world_g(origin, 0.0, 0.0, -50.0, yaw)
    appr_front_y = terrain_height(appr_foot_pt[0], appr_foot_pt[2])
    add_wedge_ramp_g(
        bm,
        (appr_origin[0], appr_front_y, appr_origin[2]),
        width=18.5,
        length=26.5,
        back_height=FORGE_DECK_Y - appr_front_y,
        front_height=0.0,
        footing_depth=5.5,
        yaw_rad=yaw,
        deck_mat=6,
        side_mat=0,
        glow_mat=3,
    )

    # --- Main Armored Obsidian Fortress Hangar Shell (W=38, D=28, H=18) ---
    # Back wall (+Z = +18), Side walls (X = +-18.5), Roof slab (Y = +18)
    # Left & Right armored bunker walls
    for side in (-1.0, 1.0):
        add_box_g(
            bm,
            local_to_world_g(origin, side * 17.5, 9.0, 4.0, yaw),
            (3.8, 18.0, 28.0),
            yaw_rad=yaw,
            mat_idx=0,
        )
        # Sloped outer armor glacis plates & magma exhaust ribs
        for k in range(4):
            rz = -6.0 + k * 6.8
            add_box_g(
                bm,
                local_to_world_g(origin, side * 20.0, 7.5, rz, yaw),
                (2.4, 15.5, 3.0),
                yaw_rad=yaw,
                mat_idx=1,
            )
            # Glowing magma exhaust vent slits
            add_box_g(
                bm,
                local_to_world_g(origin, side * 21.3, 8.2, rz, yaw),
                (0.4, 10.5, 0.85),
                yaw_rad=yaw,
                mat_idx=3,
            )
        # Towering forge smoke/magma exhaust chimney stacks on back flanks
        sx, _, sz = local_to_world_g(origin, side * 16.5, 0.0, 14.0, yaw)
        add_tapered_prism_g(
            bm, (sx, FORGE_DECK_Y + 16.0, sz), 3.4, 3.4, 2.2, 2.2, 12.0, sides=8, yaw_rad=yaw, mat_idx=1
        )
        add_torus_ring_g(bm, (sx, FORGE_DECK_Y + 27.6, sz), 2.1, 0.42, major_seg=14, minor_seg=5, mat_idx=3)

    # Heavy fortified rear wall (+Z = +17)
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, 9.0, 17.2, yaw),
        (38.0, 18.0, 3.4),
        yaw_rad=yaw,
        mat_idx=0,
    )
    # Interior glowing magma forge furnace backdrop wall
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, 7.0, 15.2, yaw),
        (20.0, 9.0, 0.6),
        yaw_rad=yaw,
        mat_idx=3,
    )
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, 6.8, 14.8, yaw),
        (12.0, 5.2, 0.4),
        yaw_rad=yaw,
        mat_idx=5,
    )

    # Armored Roof Slab + Parapet (roof_y = FORGE_DECK_Y + 18.0)
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, 17.5, 4.0, yaw),
        (40.0, 2.2, 30.0),
        yaw_rad=yaw,
        mat_idx=0,
    )
    # Front lintel visor over blast doors
    add_box_g(
        bm,
        local_to_world_g(origin, 0.0, 14.8, -10.5, yaw),
        (39.0, 5.2, 3.2),
        yaw_rad=yaw,
        mat_idx=1,
    )
    # Glowing Starstride Forged-Gold Emblem Crest above Hangar Portal
    add_torus_ring_g(
        bm,
        local_to_world_g(origin, 0.0, 15.2, -12.3, yaw),
        major_r=2.3,
        minor_r=0.38,
        major_seg=16,
        minor_seg=5,
        tilt_x_rad=math.pi * 0.5,
        yaw_rad=yaw,
        mat_idx=4,
    )

    # --- Glowing Magma-Vented Blast Doors (Parted wide open for drive-in bay!) ---
    for side in (-1.0, 1.0):
        # Armored jamb pillar
        add_box_g(
            bm,
            local_to_world_g(origin, side * 14.2, 6.5, -10.2, yaw),
            (5.4, 13.0, 3.6),
            yaw_rad=yaw,
            mat_idx=0,
        )
        # Parted heavy blast-door leaf retracted partially into portal with glowing magma vent slats
        add_box_g(
            bm,
            local_to_world_g(origin, side * 10.6, 6.0, -9.8, yaw),
            (3.4, 11.8, 1.5),
            yaw_rad=yaw,
            mat_idx=1,
        )
        for slat in range(4):
            sy = 2.0 + slat * 2.5
            add_box_g(
                bm,
                local_to_world_g(origin, side * 10.6, sy, -10.65, yaw),
                (2.6, 0.45, 0.35),
                yaw_rad=yaw,
                mat_idx=3 if slat % 2 == 0 else 5,
            )

    # --- 3 Turntable Machine Showcase Bays (Center Hero + 2 Side Bays) ---
    bay_locals = [
        (0.0, 0.0, 4.5, 5.2),     # Central hero showcase turntable inside hangar
        (-10.2, 0.0, 5.5, 4.2),   # Left machine showcase bay
        (10.2, 0.0, 5.5, 4.2),    # Right machine showcase bay
    ]
    turntable_world: list[list[float]] = []
    for bx, by, bz, br in bay_locals:
        pos = local_to_world_g(origin, bx, by, bz, yaw)
        add_tapered_prism_g(bm, pos, br, br, br * 0.94, br * 0.94, 0.55, sides=16, yaw_rad=yaw, mat_idx=1)
        add_torus_ring_g(
            bm, (pos[0], pos[1] + 0.52, pos[2]), br * 0.96, 0.22, major_seg=18, minor_seg=5, mat_idx=4
        )
        add_torus_ring_g(
            bm, (pos[0], pos[1] + 0.58, pos[2]), br * 0.55, 0.16, major_seg=14, minor_seg=5, mat_idx=5
        )
        turntable_world.append(round3((pos[0], pos[1] + 0.60, pos[2])))

    # --- Towering Forge Anvil Crane on West Forecourt Apron ---
    crane_base = local_to_world_g(origin, -17.0, 0.0, -17.5, yaw)
    add_tapered_prism_g(bm, crane_base, 3.2, 3.2, 2.2, 2.2, 22.0, sides=6, yaw_rad=yaw, mat_idx=1)
    # Crane horizontal jib boom swinging over forecourt
    jib_tip = local_to_world_g(origin, -6.0, 21.0, -17.5, yaw)
    jib_root = local_to_world_g(origin, -19.5, 21.0, -17.5, yaw)
    add_cylinder_along_g(bm, jib_root, jib_tip, 1.0, 0.75, sides=6, mat_idx=1)
    # Diagonal tension tie-rod
    add_cylinder_along_g(
        bm,
        local_to_world_g(origin, -17.0, 25.0, -17.5, yaw),
        local_to_world_g(origin, -7.5, 21.2, -17.5, yaw),
        0.32,
        0.28,
        sides=5,
        mat_idx=4,
    )
    # Hoist cable suspending a glowing Forge Anvil above an obsidian pedestal
    anvil_pos = local_to_world_g(origin, -8.5, 11.2, -17.5, yaw)
    add_cylinder_along_g(
        bm,
        local_to_world_g(origin, -8.5, 20.8, -17.5, yaw),
        (anvil_pos[0], anvil_pos[1] + 1.4, anvil_pos[2]),
        0.22,
        0.22,
        sides=5,
        mat_idx=4,
    )
    # Stylized suspended Forge Anvil (base + narrow waist + broad horned crown)
    add_box_g(bm, (anvil_pos[0], anvil_pos[1] - 0.8, anvil_pos[2]), (3.6, 1.0, 2.2), yaw_rad=yaw, mat_idx=0)
    add_box_g(bm, (anvil_pos[0], anvil_pos[1] + 0.1, anvil_pos[2]), (2.2, 1.1, 1.6), yaw_rad=yaw, mat_idx=1)
    add_box_g(bm, (anvil_pos[0], anvil_pos[1] + 1.0, anvil_pos[2]), (5.4, 1.2, 2.4), yaw_rad=yaw, mat_idx=4)
    # Glowing lava forge quench basin beneath the suspended anvil
    quench_pos = local_to_world_g(origin, -8.5, 0.0, -17.5, yaw)
    add_tapered_prism_g(bm, quench_pos, 4.2, 4.2, 3.6, 3.6, 1.6, sides=8, yaw_rad=yaw, mat_idx=0)
    add_tapered_prism_g(
        bm, (quench_pos[0], quench_pos[1] + 1.35, quench_pos[2]), 3.0, 3.0, 3.0, 3.0, 0.35, sides=8, mat_idx=5
    )

    # --- Rooftop Jump Pad & Uphill Roof Access Ramp (y = roof_y) ---
    roof_ramp_pos = local_to_world_g(origin, 0.0, 18.6, -5.5, yaw)
    add_wedge_ramp_g(
        bm,
        roof_ramp_pos,
        width=11.0,
        length=12.5,
        back_height=0.2,
        front_height=3.6,
        footing_depth=0.6,
        yaw_rad=yaw,
        deck_mat=6,
        side_mat=0,
        glow_mat=7,
    )
    roof_bp_pos = local_to_world_g(origin, 0.0, 18.72, 6.2, yaw)
    add_box_g(bm, roof_bp_pos, (7.6, 0.24, 8.5), yaw_rad=yaw, mat_idx=7)

    # Uphill curved/angled obsidian drive-onto-roof ramp from the NE mountain slope (+Z)
    back_slope_pt = local_to_world_g(origin, 0.0, 0.0, 34.0, yaw)
    back_ground_y = terrain_height(back_slope_pt[0], back_slope_pt[2])
    roof_bridge_mid = local_to_world_g(origin, 0.0, 0.0, 25.0, yaw)
    add_wedge_ramp_g(
        bm,
        (roof_bridge_mid[0], min(back_ground_y, roof_y), roof_bridge_mid[2]),
        width=10.5,
        length=18.0,
        back_height=max(0.4, back_ground_y - min(back_ground_y, roof_y)),
        front_height=max(0.4, roof_y - min(back_ground_y, roof_y) + 0.5),
        footing_depth=6.0,
        yaw_rad=yaw,
        deck_mat=6,
        side_mat=2,
        glow_mat=3,
    )

    # Forecourt boost pad guiding riders out of the Forge Hangar
    fore_bp_pos = local_to_world_g(origin, 6.5, 0.16, -18.0, yaw)
    add_box_g(bm, fore_bp_pos, (6.5, 0.22, 9.0), yaw_rad=yaw, mat_idx=7)

    finalize_mesh("MegaVolcano_ForgeHangarGarage", bm, root, h_mats, smooth=False)

    door_world = local_to_world_g(origin, 0.0, 0.2, -10.5, yaw)
    garage_manifest = {
        "id": "Garage_VolcanoForgeHangar",
        "anchor_key": "volcano_forge_hangar",
        "name": "Volcanic Forge Blast-Door Hangar",
        "biome": "volcano",
        "position": round3(origin),
        "door_position": round3(door_world),
        "rooftop_position": round3((FORGE_GX, roof_y + 0.6, FORGE_GZ)),
        "yaw_deg": round(math.degrees(yaw), 2),
        "size": [38.0, 18.0, 28.0],
        "turntable_bays": turntable_world,
        "notes": "Armored obsidian volcanic forge hangar with magma-vented blast doors, forge anvil crane, 3 turntable showcase bays, and rooftop sky-jump pad.",
    }
    roof_ramp_manifest = {
        "id": "Ramp_MegaVolcano_ForgeRooftop",
        "position": round3((roof_ramp_pos[0], roof_ramp_pos[1] + 1.8, roof_ramp_pos[2])),
        "size": [11.0, 3.6, 12.5],
        "yaw_deg": round(math.degrees(yaw), 2),
        "aim_direction": [round(dir_x, 3), 0.25, round(dir_z, 3)],
        "launch_velocity": 34.0,
        "biome": "volcano",
        "notes": "Rooftop jump pad atop the Volcanic Forge Hangar launching riders out over the SW volcanic cliffs.",
    }
    hangar_boosts = [
        {
            "id": "BoostPad_MegaVolcano_ForgeRoof",
            "position": round3(roof_bp_pos),
            "size": [7.6, 0.24, 8.5],
            "yaw_deg": round(math.degrees(yaw), 2),
            "impulse": 28.0,
            "biome": "volcano",
        },
        {
            "id": "BoostPad_MegaVolcano_ForgeForecourt",
            "position": round3(fore_bp_pos),
            "size": [6.5, 0.22, 9.0],
            "yaw_deg": round(math.degrees(yaw), 2),
            "impulse": 26.0,
            "biome": "volcano",
        },
    ]
    return garage_manifest, roof_ramp_manifest, hangar_boosts


# ---------------------------------------------------------------------------
# 5. Monumental Obsidian Forge Gate Arches (3 Volcanic Portals)
# ---------------------------------------------------------------------------


def build_obsidian_forge_gates(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    bm = bmesh.new()
    g_mats = [mats["obsidian_dark"], mats["forged_iron"], mats["forged_gold"], mats["lava_molten"]]

    gate_specs = [
        ("Landmark_MegaVolcano_SWForgeGate", "Grand SW Obsidian Forge Gate", 138.8, 224.0, 22.0, 22.0),
        ("Landmark_MegaVolcano_UpperCalderaGate", "Upper Caldera Forge Gate", 142.0, 108.0, 18.0, 19.0),
        ("Landmark_MegaVolcano_SouthHarborGate", "South Ridge Obsidian Gate", 96.0, 188.0, 18.5, 19.5),
    ]
    landmarks: list[dict[str, Any]] = []

    for gid, gname, ang_deg, r, span, height in gate_specs:
        gx, gz = polar_v(ang_deg, r)
        # Gate faces radially outward along the approach path
        rad = math.radians(ang_deg)
        yaw = gltf_yaw_from_dir(math.cos(rad), math.sin(rad))
        gy = terrain_height(gx, gz)
        half_span = span * 0.5

        # Left & Right monumental stepped obsidian horn pillars planted deep into terrain_height
        pillar_top_y = gy + height
        for side in (-1.0, 1.0):
            px, _, pz = local_to_world_g((gx, gy, gz), side * half_span, 0.0, 0.0, yaw)
            py_base = min_terrain_in_radius(px, pz, 4.0) - 5.0
            ph = pillar_top_y - py_base
            add_tapered_prism_g(
                bm, (px, py_base, pz), 3.9, 4.4, 2.5, 2.8, ph, sides=6, yaw_rad=yaw, mat_idx=0
            )
            # Sweeping volcanic horn crown curving outward at the top
            horn_tip = local_to_world_g((gx, pillar_top_y, gz), side * (half_span + 3.2), 6.5, 0.0, yaw)
            add_cylinder_along_g(
                bm, (px, pillar_top_y - 1.5, pz), horn_tip, 2.0, 0.45, sides=6, mat_idx=0
            )
            # Vertical glowing magma rune strips on both faces
            for face_z in (-2.9, 2.9):
                rp = local_to_world_g((gx, gy + height * 0.5, gz), side * half_span, 0.0, face_z, yaw)
                add_box_g(bm, rp, (0.75, height * 0.72, 0.45), yaw_rad=yaw, mat_idx=3)
            # Flaming forge brazier bowl mounted inside pillar shoulder
            bp = local_to_world_g((gx, gy + height * 0.62, gz), side * (half_span - 2.6), 0.0, 0.0, yaw)
            add_tapered_prism_g(bm, (bp[0], bp[1] - 1.4, bp[2]), 0.8, 0.8, 1.6, 1.6, 1.8, sides=6, mat_idx=1)
            add_crystal_spire_g(bm, (bp[0], bp[1] + 0.3, bp[2]), 1.1, 2.8, yaw_rad=yaw, mat_idx=3)

        # Monumental Stepped Forged-Obsidian Anvil Lintel Beam
        lintel_c = (gx, pillar_top_y - 1.6, gz)
        add_box_g(bm, lintel_c, (span + 7.0, 3.4, 4.6), yaw_rad=yaw, mat_idx=0)
        add_box_g(bm, (gx, pillar_top_y + 1.0, gz), (span + 10.0, 1.8, 5.2), yaw_rad=yaw, mat_idx=1)
        # Glowing forged-gold keystone emblem in center of lintel
        add_box_g(bm, (gx, pillar_top_y - 1.2, gz), (4.2, 4.8, 5.4), yaw_rad=yaw, mat_idx=2)
        add_torus_ring_g(
            bm,
            (gx, pillar_top_y + 3.4, gz),
            major_r=2.4,
            minor_r=0.45,
            major_seg=14,
            minor_seg=5,
            tilt_x_rad=math.pi * 0.5,
            yaw_rad=yaw,
            mat_idx=3,
        )

        landmarks.append(
            {
                "id": gid,
                "name": gname,
                "position": round3((gx, gy, gz)),
                "yaw_deg": round(math.degrees(yaw), 2),
                "description": f"Monumental horned obsidian forge gate arch ({span:.0f} m span, {height:.0f} m tall) framing the volcanic approach.",
            }
        )

    finalize_mesh("MegaVolcano_ObsidianForgeGates", bm, root, g_mats, smooth=False)
    return landmarks


# ---------------------------------------------------------------------------
# 6. 3 Dramatic Glowing Lava Waterfalls Cascading Down Volcanic Ridges
# ---------------------------------------------------------------------------


def build_lava_waterfalls(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    bm = bmesh.new()
    wf_mats = [mats["lava_molten"], mats["lava_core"], mats["obsidian_dark"]]

    # Three cascades following the real natural gorges of mega_field.terrain_height!
    waterfall_specs = [
        ("Landmark_MegaVolcano_LavaWaterfall_SSW", "SSW Magma Chasm Waterfall", 118.0, 62.0, 218.0, 11.5),
        ("Landmark_MegaVolcano_LavaWaterfall_WNW", "WNW Glacier-Edge Lava Waterfall", 200.0, 62.0, 212.0, 10.0),
        ("Landmark_MegaVolcano_LavaWaterfall_SE", "SE Caldera Spillway Waterfall", 60.0, 66.0, 206.0, 10.5),
    ]
    landmarks: list[dict[str, Any]] = []

    for wid, wname, ang_deg, r_start, r_end, width in waterfall_specs:
        steps = 22
        rad = math.radians(ang_deg)
        dir_x, dir_z = math.cos(rad), math.sin(rad)
        perp_x, perp_z = -dir_z, dir_x

        prev_ring = None
        for i in range(steps + 1):
            t = i / steps
            r = r_start + (r_end - r_start) * t
            # Slight organic S-meander along the gorge floor
            meander = math.sin(t * math.pi * 2.5) * 4.5 * math.sin(t * math.pi)
            cx = VCX + r * dir_x + meander * perp_x
            cz = VCZ + r * dir_z + meander * perp_z
            cy = terrain_height(cx, cz)
            hw = width * (0.48 + 0.16 * math.sin(t * math.pi))
            core_hw = hw * 0.42

            # Cross-section: [left bank, left edge, core-left, core-right, right edge, right bank]
            offsets = [
                (-hw * 1.38, -1.8),
                (-hw, 0.85),
                (-core_hw, 1.25),
                (core_hw, 1.25),
                (hw, 0.85),
                (hw * 1.38, -1.8),
            ]
            ring = []
            for off, y_add in offsets:
                px = cx + off * perp_x
                pz = cz + off * perp_z
                py = terrain_height(px, pz) + y_add
                if abs(off) <= hw:
                    # Smooth molten stream slightly above local center terrain
                    py = max(py, cy + y_add * 0.7)
                ring.append(bm.verts.new(g2b(px, py, pz)))

            if prev_ring is not None:
                band_mats = [2, 0, 1, 0, 2]
                for b_idx, mi in enumerate(band_mats):
                    try:
                        f = bm.faces.new(
                            (prev_ring[b_idx], prev_ring[b_idx + 1], ring[b_idx + 1], ring[b_idx])
                        )
                        f.material_index = mi
                    except ValueError:
                        pass
            prev_ring = ring

        # Molten splash basin pool at the bottom of the waterfall
        ex, ez = polar_v(ang_deg, r_end + 4.0)
        ey = terrain_height(ex, ez) + 0.7
        pool_r = width * 1.35
        add_tapered_prism_g(
            bm, (ex, ey - 3.5, ez), pool_r * 1.18, pool_r * 1.18, pool_r * 1.05, pool_r * 1.05, 3.6, sides=12, mat_idx=2
        )
        add_tapered_prism_g(
            bm, (ex, ey - 0.1, ez), pool_r * 0.92, pool_r * 0.92, pool_r * 0.86, pool_r * 0.86, 0.55, sides=12, mat_idx=0
        )
        add_tapered_prism_g(
            bm, (ex, ey + 0.35, ez), pool_r * 0.45, pool_r * 0.45, pool_r * 0.42, pool_r * 0.42, 0.35, sides=10, mat_idx=1
        )

        # Glowing spillway chute arch at the upper caldera lip
        sx, sz = polar_v(ang_deg, r_start + 2.0)
        sy = terrain_height(sx, sz)
        for side in (-1.0, 1.0):
            bx = sx + side * (width * 0.72) * perp_x
            bz = sz + side * (width * 0.72) * perp_z
            by = terrain_height(bx, bz) - 3.0
            add_tapered_prism_g(bm, (bx, by, bz), 3.4, 3.4, 2.0, 2.0, 10.5, sides=6, yaw_rad=rad, mat_idx=2)

        mid_x, mid_z = polar_v(ang_deg, (r_start + r_end) * 0.5)
        landmarks.append(
            {
                "id": wid,
                "name": wname,
                "position": round3((mid_x, terrain_height(mid_x, mid_z) + 1.2, mid_z)),
                "top_position": round3((sx, sy + 1.0, sz)),
                "bottom_position": round3((ex, ey, ez)),
                "description": f"Glowing molten lava waterfall cascading from the caldera rim down the natural {ang_deg:.0f}-deg volcanic gorge.",
            }
        )

    finalize_mesh("MegaVolcano_LavaWaterfalls", bm, root, wf_mats, smooth=True, recalc_normals=False)
    return landmarks


# ---------------------------------------------------------------------------
# 7. Switch-Activated Energy Magma Bridge Spanning the SSW Lava Chasm
# ---------------------------------------------------------------------------


def build_energy_magma_bridge(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[dict[str, Any], dict[str, Any]]:
    bm = bmesh.new()
    b_mats = [
        mats["obsidian_dark"],   # 0
        mats["forged_iron"],     # 1
        mats["energy_bridge"],   # 2
        mats["forged_gold"],     # 3
        mats["switch_glow"],     # 4
    ]

    # Spans directly across the real 18-meter-deep SSW Magma Gorge (ang = 118 deg, r = 148 m)!
    wx, wz = polar_v(129.0, 148.0)  # West abutment near Forge Hangar
    ex, ez = polar_v(106.0, 148.0)  # East abutment on South Ridge
    deck_y = 53.6
    cx, cz = (wx + ex) * 0.5, (wz + ez) * 0.5
    span = math.hypot(ex - wx, ez - wz)
    dir_x, _, dir_z = normalize3(ex - wx, 0.0, ez - wz)
    yaw = gltf_yaw_from_dir(dir_x, dir_z)
    bridge_w = 10.5

    # Twin Obsidian Energy Emitter Abutment Towers planted deeply on each chasm lip
    for end_pt in ((wx, wz), (ex, ez)):
        px, pz = end_pt
        py_ground = min_terrain_in_radius(px, pz, 5.5) - 5.5
        # Solid obsidian abutment deck pier
        add_box_g(
            bm,
            (px, (deck_y + py_ground) * 0.5, pz),
            (bridge_w + 4.0, max(6.0, deck_y - py_ground), 8.5),
            yaw_rad=yaw,
            mat_idx=0,
        )
        # Left & Right glowing energy-emitter pylons flanking bridge entrance
        for side in (-1.0, 1.0):
            ep = local_to_world_g((px, deck_y, pz), side * (bridge_w * 0.5 + 1.5), 0.0, 0.0, yaw)
            add_tapered_prism_g(bm, (ep[0], deck_y - 0.5, ep[2]), 1.9, 1.9, 1.0, 1.0, 11.5, sides=6, yaw_rad=yaw, mat_idx=1)
            add_torus_ring_g(bm, (ep[0], deck_y + 10.5, ep[2]), 1.4, 0.35, major_seg=12, minor_seg=5, mat_idx=4)
            add_crystal_spire_g(bm, (ep[0], deck_y + 10.8, ep[2]), 0.85, 3.2, yaw_rad=yaw, mat_idx=4)

    # Segmented glowing translucent Golden-Amber Energy Magma Bridge Deck spanning the chasm!
    num_panels = 9
    panel_len = (span - 6.0) / num_panels
    for i in range(num_panels):
        t = (i + 0.5) / num_panels
        px = wx + (ex - wx) * (0.05 + 0.90 * t)
        pz = wz + (ez - wz) * (0.05 + 0.90 * t)
        # Slight elegant parabolic arch (+1.8 m at center)
        arch_y = deck_y + 1.8 * math.sin(t * math.pi)
        add_box_g(
            bm,
            (px, arch_y, pz),
            (bridge_w, 0.55, panel_len * 0.88),
            yaw_rad=yaw,
            mat_idx=2,
        )
        # Forged-gold energy rib bars along edges
        for side in (-1.0, 1.0):
            rp = local_to_world_g((px, arch_y + 0.55, pz), side * (bridge_w * 0.5 + 0.2), 0.0, 0.0, yaw)
            add_box_g(bm, rp, (0.45, 0.85, panel_len * 0.95), yaw_rad=yaw, mat_idx=3)

    # Twin glowing cyan-gold overhead energy containment beams arching from pylon to pylon
    for side in (-1.0, 1.0):
        prev_pt = None
        for s in range(13):
            t = s / 12.0
            lx = side * (bridge_w * 0.5 + 1.5)
            bx = wx + (ex - wx) * t
            bz = wz + (ez - wz) * t
            by = deck_y + 10.5 + 4.5 * math.sin(t * math.pi)
            pt = local_to_world_g((bx, by, bz), lx, 0.0, 0.0, yaw)
            if prev_pt is not None:
                add_cylinder_along_g(bm, prev_pt, pt, 0.28, 0.28, sides=5, mat_idx=4)
            prev_pt = pt

    # --- Floor Switch Pedestal (Switch_MegaVolcano_EnergyBridge) on West Side ---
    sw_x, sw_z = polar_v(132.2, 149.5)
    sw_y = terrain_height(sw_x, sw_z)
    add_tapered_prism_g(bm, (sw_x, sw_y - 3.5, sw_z), 3.6, 3.6, 3.0, 3.0, 4.1, sides=8, mat_idx=0)
    add_tapered_prism_g(bm, (sw_x, sw_y + 0.55, sw_z), 2.3, 2.3, 2.1, 2.1, 0.45, sides=8, mat_idx=4)
    add_torus_ring_g(bm, (sw_x, sw_y + 0.95, sw_z), 2.5, 0.25, major_seg=14, minor_seg=5, mat_idx=3)
    # Glowing conduit linking switch pedestal directly to the West emitter abutment
    add_cylinder_along_g(
        bm, (sw_x, sw_y + 0.6, sw_z), (wx, deck_y + 0.6, wz), 0.35, 0.35, sides=5, mat_idx=4
    )

    finalize_mesh("MegaVolcano_EnergyMagmaBridge", bm, root, b_mats, smooth=False)

    switch_manifest = {
        "id": "Switch_MegaVolcano_EnergyBridge",
        "name": "Energy Magma Bridge Switch",
        "biome": "volcano",
        "position": round3((sw_x, sw_y + 0.85, sw_z)),
        "radius": 3.0,
        "target_id": "Bridge_MegaVolcano_EnergySpan",
        "bridge_start": round3((wx, deck_y, wz)),
        "bridge_end": round3((ex, deck_y, ez)),
        "bridge_center": round3((cx, deck_y + 1.8, cz)),
        "bridge_width": bridge_w,
        "bridge_yaw_deg": round(math.degrees(yaw), 2),
        "duration_secs": 25.0,
        "notes": "Glowing volcanic floor switch on the Forge Hangar chasm lip activating the 59 m Energy Magma Bridge across the SSW Lava Waterfall gorge.",
    }
    landmark = {
        "id": "Bridge_MegaVolcano_EnergySpan",
        "name": "Switch-Activated Energy Magma Bridge",
        "position": round3((cx, deck_y + 1.8, cz)),
        "description": "59 m glowing golden-amber energy bridge spanning 18 m above the roaring SSW Magma Chasm Waterfall.",
    }
    return switch_manifest, landmark


# ---------------------------------------------------------------------------
# 8. Breakable Cracked-Obsidian Secret Magma Cave Wall & Recessed Cavern
# ---------------------------------------------------------------------------


def build_secret_magma_cave_wall(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    bm_cave = bmesh.new()
    cave_mats = [mats["obsidian_dark"], mats["basalt_warm"], mats["lava_molten"], mats["forged_gold"]]

    # Embedded into the steep South Ridge cliff wall just uphill from the East Bridge abutment!
    cx, cz = polar_v(106.5, 134.0)  # ~(401.9, -231.5), terrain_height ~59.6 m, cliff faces WSW
    cy = terrain_height(cx, cz) - 0.5
    # Face WSW outward from cliff toward Forge Hangar & Energy Bridge
    out_x, _, out_z = normalize3(-0.92, 0.0, 0.39)
    yaw = gltf_yaw_from_dir(out_x, out_z)
    origin = (cx, cy, cz)

    # Outer volcanic rock archway hood framing the secret cave mouth & merging into cliff
    add_box_g(bm_cave, local_to_world_g(origin, -6.2, 4.2, 1.5, yaw), (3.4, 11.5, 8.0), yaw_rad=yaw, mat_idx=1)
    add_box_g(bm_cave, local_to_world_g(origin, 6.2, 4.2, 1.5, yaw), (3.4, 11.5, 8.0), yaw_rad=yaw, mat_idx=1)
    add_box_g(bm_cave, local_to_world_g(origin, 0.0, 9.8, 2.0, yaw), (16.5, 3.6, 9.5), yaw_rad=yaw, mat_idx=1)
    # Level obsidian cave floor extending from mouth (-Z) deep inside mountain (+Z = +14 m)
    add_box_g(bm_cave, local_to_world_g(origin, 0.0, -1.5, 5.5, yaw), (13.0, 3.0, 18.0), yaw_rad=yaw, mat_idx=0)
    # Recessed secret cavern walls, ceiling, and rear wall buried inside the steep ridge
    add_box_g(bm_cave, local_to_world_g(origin, -5.8, 4.5, 9.0, yaw), (2.2, 10.0, 12.0), yaw_rad=yaw, mat_idx=0)
    add_box_g(bm_cave, local_to_world_g(origin, 5.8, 4.5, 9.0, yaw), (2.2, 10.0, 12.0), yaw_rad=yaw, mat_idx=0)
    add_box_g(bm_cave, local_to_world_g(origin, 0.0, 9.0, 9.0, yaw), (13.6, 2.0, 12.0), yaw_rad=yaw, mat_idx=0)
    add_box_g(bm_cave, local_to_world_g(origin, 0.0, 4.5, 14.5, yaw), (13.0, 10.0, 2.2), yaw_rad=yaw, mat_idx=0)

    # Secret glowing treasure dais inside the hidden magma cave
    dais_pos = local_to_world_g(origin, 0.0, 0.0, 9.5, yaw)
    add_tapered_prism_g(bm_cave, dais_pos, 3.4, 3.4, 2.8, 2.8, 0.85, sides=8, mat_idx=3)
    add_torus_ring_g(bm_cave, (dais_pos[0], dais_pos[1] + 0.9, dais_pos[2]), 2.6, 0.25, major_seg=14, minor_seg=5, mat_idx=2)

    finalize_mesh("MegaVolcano_SecretMagmaCaveAlcove", bm_cave, root, cave_mats, smooth=False)

    # Separate named Breakable Cracked-Obsidian Secret Wall mesh so gameplay can shatter/hide it!
    bm_wall = bmesh.new()
    wall_mats = [mats["obsidian_dark"], mats["cracked_fissure"]]
    wall_center = local_to_world_g(origin, 0.0, 4.2, -1.6, yaw)
    # Faceted interlocking obsidian slabs sealing the cave mouth
    slab_specs = [
        (-2.8, 2.0, 0.0, 4.6, 4.2, 2.2),
        (2.4, 2.2, 0.1, 4.8, 4.5, 2.2),
        (-2.4, 6.2, -0.1, 4.8, 4.0, 2.1),
        (2.6, 6.3, 0.0, 4.6, 3.9, 2.1),
        (0.0, 4.1, -0.25, 3.4, 3.2, 2.3),
    ]
    for lx, ly, lz, sx, sy, sz in slab_specs:
        add_box_g(
            bm_wall,
            local_to_world_g(origin, lx, ly, -1.6 + lz, yaw),
            (sx, sy, sz),
            yaw_rad=yaw,
            mat_idx=0,
        )

    # Bright incandescent orange-gold magma fracture fissures crisscrossing the breakable wall!
    crack_segments = [
        ((-4.5, 1.2, -2.85), (-0.4, 4.0, -2.95)),
        ((-0.4, 4.0, -2.95), (4.4, 6.8, -2.85)),
        ((-3.8, 7.2, -2.85), (0.2, 4.2, -2.95)),
        ((0.2, 4.2, -2.95), (4.2, 1.4, -2.85)),
        ((0.0, 0.6, -2.85), (0.1, 7.8, -2.85)),
    ]
    for p0_l, p1_l in crack_segments:
        p0_w = local_to_world_g(origin, *p0_l, yaw)
        p1_w = local_to_world_g(origin, *p1_l, yaw)
        add_cylinder_along_g(bm_wall, p0_w, p1_w, 0.34, 0.30, sides=5, mat_idx=1)

    finalize_mesh("Destructible_MegaVolcano_SecretCaveWall", bm_wall, root, wall_mats, smooth=False)

    reward_box_pos = local_to_world_g(origin, 0.0, 1.6, 9.5, yaw)
    reward_patch_pos = local_to_world_g(origin, 0.0, 1.4, 6.2, yaw)

    destructible_manifest = {
        "id": "Destructible_MegaVolcano_SecretCaveWall",
        "name": "Cracked-Obsidian Secret Magma Cave Wall",
        "biome": "volcano",
        "position": round3(wall_center),
        "size": [10.2, 8.4, 2.5],
        "yaw_deg": round(math.degrees(yaw), 2),
        "hp": 100.0,
        "reward_positions": [round3(reward_box_pos), round3(reward_patch_pos)],
        "notes": "Glowing magma-cracked obsidian wall sealing a hidden volcanic treasure cave behind the East Energy Bridge cliff.",
    }
    landmark = {
        "id": "Landmark_MegaVolcano_SecretMagmaCave",
        "name": "Secret Magma Treasure Cave",
        "position": round3(dais_pos),
        "description": "Hidden obsidian treasure cavern concealed behind a breakable cracked-obsidian magma wall.",
    }
    secret_spawns = [
        {
            "id": "PatchSpawn_MegaVolcano_SecretBox",
            "position": round3(reward_box_pos),
            "category": "box",
            "preferred_id": "solar_box",
            "location": "Secret Magma Cave Treasure Dais",
            "biome": "volcano",
        },
        {
            "id": "PatchSpawn_MegaVolcano_SecretAllUp",
            "position": round3(reward_patch_pos),
            "category": "patch",
            "preferred_id": "all_up",
            "location": "Secret Magma Cave Inner Chamber",
            "biome": "volcano",
        },
    ]
    return destructible_manifest, landmark, secret_spawns


# ---------------------------------------------------------------------------
# 9. Volcano Star Launch Cannon (Blasting Riders Straight to Caldera Summit!)
# ---------------------------------------------------------------------------


def build_volcano_star_cannon(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[dict[str, Any], dict[str, Any]]:
    bm = bmesh.new()
    c_mats = [
        mats["obsidian_dark"],
        mats["forged_iron"],
        mats["forged_gold"],
        mats["lava_core"],
        mats["lava_molten"],
    ]

    # Perched on commanding West-Mid Flank Bastion -> blasts riders straight up to the Caldera Rim / Super-Thermal!
    cx, cz = polar_v(162.0, 162.0)  # ~(285.9, -309.9), terrain_height ~49.8 m
    cy = terrain_height(cx, cz) + 1.2
    target = (412.0, 138.0, -342.0)  # High arc right over the Summit Caldera & Super-Thermal!
    dx, dy, dz = target[0] - cx, target[1] - (cy + 4.5), target[2] - cz
    horiz = math.hypot(dx, dz)
    yaw = gltf_yaw_from_dir(dx, dz)
    pitch = math.radians(38.0)

    # Heavy octagonal obsidian bastion plinth grounded deeply into terrain_height
    min_g = min_terrain_in_radius(cx, cz, 8.5) - 4.5
    add_tapered_prism_g(
        bm, (cx, min_g, cz), 9.2, 9.2, 7.6, 7.6, max(5.0, cy - min_g), sides=8, yaw_rad=yaw, mat_idx=0
    )
    add_torus_ring_g(bm, (cx, cy + 0.2, cz), 7.5, 0.45, major_seg=16, minor_seg=5, mat_idx=2)

    # Twin forged-iron trunnion cradle cheeks
    for side in (-2.9, 2.9):
        add_box_g(
            bm,
            local_to_world_g((cx, cy, cz), side, 3.0, 0.0, yaw),
            (1.3, 5.8, 4.6),
            yaw_rad=yaw,
            mat_idx=1,
        )

    # Massive Star-Emblazoned Volcanic Barrel angled skyward toward Caldera Summit
    barrel_origin = (cx, cy + 4.2, cz)
    b_back = local_to_world_g(barrel_origin, 0.0, 0.0, 4.2, yaw, pitch)
    b_mid = local_to_world_g(barrel_origin, 0.0, 0.0, -2.5, yaw, pitch)
    b_muzzle = local_to_world_g(barrel_origin, 0.0, 0.0, -8.5, yaw, pitch)
    add_cylinder_along_g(bm, b_back, b_mid, 2.5, 2.8, sides=12, mat_idx=0)
    add_cylinder_along_g(bm, b_mid, b_muzzle, 2.8, 2.35, sides=12, mat_idx=1)

    # Gilded star cannon muzzle collar & glowing molten bore core
    b_lip = local_to_world_g(barrel_origin, 0.0, 0.0, -9.2, yaw, pitch)
    add_cylinder_along_g(bm, b_muzzle, b_lip, 2.75, 2.75, sides=12, mat_idx=2)
    b_core_in = local_to_world_g(barrel_origin, 0.0, 0.0, -7.8, yaw, pitch)
    add_cylinder_along_g(bm, b_core_in, b_lip, 1.7, 1.7, sides=10, mat_idx=3)

    # Glowing molten barrel bands
    for lz in (1.5, -1.5, -5.2):
        p0 = local_to_world_g(barrel_origin, 0.0, 0.0, lz + 0.4, yaw, pitch)
        p1 = local_to_world_g(barrel_origin, 0.0, 0.0, lz - 0.4, yaw, pitch)
        add_cylinder_along_g(bm, p0, p1, 3.05, 3.05, sides=12, mat_idx=4 if lz < 0 else 2)

    # Floating glowing star-launch aiming ring concentrically ahead of the muzzle
    ring_pos = local_to_world_g(barrel_origin, 0.0, 0.0, -12.5, yaw, pitch)
    add_torus_ring_g(
        bm,
        ring_pos,
        major_r=3.2,
        minor_r=0.35,
        major_seg=16,
        minor_seg=5,
        tilt_x_rad=math.pi * 0.5 + pitch,
        yaw_rad=yaw,
        mat_idx=3,
    )

    finalize_mesh("MegaVolcano_StarLaunchCannon", bm, root, c_mats, smooth=False)

    cannon_manifest = {
        "id": "Cannon_MegaVolcano_StarLauncher",
        "name": "Volcano Star Launch Cannon",
        "biome": "volcano",
        "position": round3((cx, cy + 1.5, cz)),
        "muzzle_position": round3(b_lip),
        "target": round3(target),
        "launch_velocity": 72.0,
        "yaw_deg": round(math.degrees(yaw), 2),
        "pitch_deg": round(math.degrees(pitch), 2),
        "radius": 5.5,
        "notes": "Gilded obsidian Star Launch Cannon on the West volcanic bastion blasting riders directly into the Caldera Summit & Super-Thermal Updraft.",
    }
    landmark = {
        "id": "Landmark_MegaVolcano_StarCannon",
        "name": "Volcano Star Launch Cannon",
        "position": round3((cx, cy, cz)),
        "description": f"High-powered volcanic Star Launch Cannon spanning {horiz:.0f} m uphill straight into the Summit Caldera.",
    }
    return cannon_manifest, landmark


# ---------------------------------------------------------------------------
# 10. Two High-Speed Coaster Grind Rails (Rail_MegaVolcano_*)
# ---------------------------------------------------------------------------


def build_coaster_grind_rails(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    bm = bmesh.new()
    r_mats = [mats["rail_gold"], mats["obsidian_dark"], mats["lava_molten"]]

    def build_rail_mesh(
        points: list[tuple[float, float, float]], pylon_every: int = 2
    ) -> None:
        # Swept hexagonal glowing gold coaster rail tube + obsidian under-spine
        for i in range(len(points) - 1):
            p0, p1 = points[i], points[i + 1]
            add_cylinder_along_g(bm, p0, p1, 0.52, 0.52, sides=6, mat_idx=0, cap_ends=(i == 0 or i == len(points) - 2))
            s0 = (p0[0], p0[1] - 0.62, p0[2])
            s1 = (p1[0], p1[1] - 0.62, p1[2])
            add_cylinder_along_g(bm, s0, s1, 0.34, 0.34, sides=5, mat_idx=1, cap_ends=False)

        # Grounded support pylons planted cleanly into terrain_height(x, z)
        for i, (px, py, pz) in enumerate(points):
            if i == 0 or i == len(points) - 1 or i % pylon_every == 0:
                gy = terrain_height(px, pz) - 3.5
                if py - gy > 1.0:
                    add_tapered_prism_g(
                        bm, (px, gy, pz), 1.35, 1.35, 0.62, 0.62, py - 0.5 - gy, sides=6, mat_idx=1
                    )
                    # Glowing lava collar at top of pylon
                    add_torus_ring_g(bm, (px, py - 0.7, pz), 0.95, 0.22, major_seg=10, minor_seg=4, mat_idx=2)

    # Rail 1: High-Speed Magma Caldera Rim Coaster Rail (250 deg scenic swoop around summit!)
    rim_pts: list[tuple[float, float, float]] = []
    rim_samples = 17
    for i in range(rim_samples):
        t = i / (rim_samples - 1)
        # Sweep from NW Rim (215 deg) around North -> East -> South -> WSW Summit Deck (465 deg = 105 deg? Wait: 215 -> 465 goes 215..360..105; let's go 165 -> 415 -> no, 170 -> 130 counter-clockwise around North/East/South!)
        # Actually: 162 deg (WSW) -> 225 (NW) -> 270 (N) -> 360/0 (E) -> 90 (S) -> 132 (SW near Summit Deck!)
        ang_deg = 166.0 + 324.0 * t  # 166 -> 490 (130 deg), leaves opening right at Summit Deck (148 deg)!
        r = 69.0 + 5.5 * math.sin(t * math.pi * 2.0)
        x, z = polar_v(ang_deg, r)
        # Keep exhilarating coaster clearance smoothly above the caldera rim terrain
        ty = terrain_height(x, z)
        y = max(ty + 4.2, 114.5 + 8.5 * math.sin(t * math.pi * 2.5))
        rim_pts.append((x, y, z))
    build_rail_mesh(rim_pts, pylon_every=2)

    # Rail 2: High-Speed Lava-Cascade Coaster Rail weaving from Upper Caldera Gate past Forge Hangar & SSW Lava Waterfall!
    cascade_anchors = [
        (140.0, 96.0, 5.5),
        (134.0, 114.0, 7.0),
        (126.0, 130.0, 10.5),   # Banks high over the SSW Lava Waterfall gorge!
        (117.0, 146.0, 18.0),   # Dramatic soaring arc right over the roaring lava chasm & Energy Bridge!
        (114.0, 165.0, 12.5),
        (122.0, 182.0, 8.5),
        (131.0, 198.0, 6.5),
        (138.0, 214.0, 5.5),    # Sweeps smoothly toward the Grand SW Obsidian Forge Gate!
        (142.0, 232.0, 4.2),
    ]
    cascade_pts: list[tuple[float, float, float]] = []
    for ang_deg, r, h_off in cascade_anchors:
        x, z = polar_v(ang_deg, r)
        y = terrain_height(x, z) + h_off
        cascade_pts.append((x, y, z))
    build_rail_mesh(cascade_pts, pylon_every=2)

    finalize_mesh("MegaVolcano_CoasterGrindRails", bm, root, r_mats, smooth=False)

    return [
        {
            "id": "Rail_MegaVolcano_CalderaRim",
            "name": "Magma Caldera Rim Coaster Rail",
            "biome": "volcano",
            "closed": False,
            "points": [round3(p) for p in rim_pts],
        },
        {
            "id": "Rail_MegaVolcano_LavaCascade",
            "name": "Lava-Cascade Gorge Coaster Rail",
            "biome": "volcano",
            "closed": False,
            "points": [round3(p) for p in cascade_pts],
        },
    ]


# ---------------------------------------------------------------------------
# 11. Clustered Hexagonal Basalt Crags & Glowing Amber Crystal Spires
# ---------------------------------------------------------------------------


def build_basalt_crags_and_crystals(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm = bmesh.new()
    bc_mats = [mats["basalt_rock"], mats["obsidian_dark"], mats["basalt_warm"], mats["amber_crystal"]]

    # 18 dramatic hexagonal basalt column clusters planted directly onto terrain_height(x, z)
    crag_sites = [
        (78.0, 118.0, 1.25),
        (92.0, 148.0, 1.15),
        (108.0, 174.0, 1.10),
        (128.0, 192.0, 1.05),
        (148.0, 195.0, 1.20),
        (165.0, 132.0, 1.15),
        (182.0, 165.0, 1.25),
        (194.0, 118.0, 1.15),
        (212.0, 152.0, 1.20),
        (228.0, 128.0, 1.30),
        (246.0, 160.0, 1.15),
        (264.0, 116.0, 1.10),
        (46.0, 134.0, 1.25),
        (68.0, 178.0, 1.10),
        (152.0, 88.0, 1.05),
        (184.0, 92.0, 1.15),
        (114.0, 92.0, 1.10),
        (236.0, 195.0, 1.20),
    ]
    hex_offsets = [
        (0.0, 0.0, 1.00, 1.00),
        (3.4, 1.8, 0.78, 0.74),
        (-3.2, 2.1, 0.82, 0.68),
        (1.6, -3.5, 0.74, 0.56),
        (-2.8, -2.6, 0.70, 0.48),
        (5.2, -1.6, 0.64, 0.42),
    ]
    for c_idx, (ang_deg, r, scale) in enumerate(crag_sites):
        cx, cz = polar_v(ang_deg, r)
        rot = math.radians(ang_deg * 1.7 + c_idx * 29.0)
        cr, sr = math.cos(rot), math.sin(rot)
        for h_idx, (ox, oz, rad_mul, h_mul) in enumerate(hex_offsets):
            px = cx + (ox * cr - oz * sr) * scale
            pz = cz + (ox * sr + oz * cr) * scale
            ty = terrain_height(px, pz)
            col_r = 2.2 * rad_mul * scale
            col_h = (11.5 + (c_idx % 4) * 2.8) * h_mul * scale
            base_y = ty - 4.5
            add_tapered_prism_g(
                bm,
                (px, base_y, pz),
                bottom_rx=col_r * 1.08,
                bottom_rz=col_r * 1.08,
                top_rx=col_r * 0.94,
                top_rz=col_r * 0.94,
                height=col_h + 4.5,
                sides=6,
                yaw_rad=rot + h_idx * 0.4,
                mat_idx=(c_idx + h_idx) % 3,
                cap_top=True,
            )

    # 14 glowing amber magma crystal spire clusters bursting out of volcanic ridges & flanks
    crystal_sites = [
        (82.0, 102.0, 1.2),
        (114.0, 124.0, 1.1),
        (124.0, 174.0, 1.05),
        (150.0, 134.0, 1.15),
        (170.0, 185.0, 1.05),
        (196.0, 145.0, 1.25),
        (218.0, 108.0, 1.20),
        (238.0, 154.0, 1.15),
        (54.0, 114.0, 1.20),
        (68.0, 152.0, 1.10),
        (100.0, 210.0, 1.00),
        (134.0, 206.0, 1.00),
        (164.0, 96.0, 1.15),
        (256.0, 132.0, 1.15),
    ]
    for s_idx, (ang_deg, r, scale) in enumerate(crystal_sites):
        cx, cz = polar_v(ang_deg, r)
        for k in range(3):
            a = math.radians(s_idx * 47.0 + k * 120.0)
            px = cx + math.cos(a) * (1.8 * scale if k > 0 else 0.0)
            pz = cz + math.sin(a) * (1.8 * scale if k > 0 else 0.0)
            ty = terrain_height(px, pz) - 2.2
            h = (11.0 if k == 0 else 7.2 + (k % 2) * 1.8) * scale
            crad = (1.9 if k == 0 else 1.25) * scale
            tilt_mag = 0.0 if k == 0 else 2.2 * scale
            add_crystal_spire_g(
                bm,
                (px, ty, pz),
                radius=crad,
                height=h,
                tilt_x=math.cos(a) * tilt_mag,
                tilt_z=math.sin(a) * tilt_mag,
                yaw_rad=a,
                mat_idx=3,
            )

    finalize_mesh("MegaVolcano_BasaltCragsAndCrystals", bm, root, bc_mats, smooth=False)


# ---------------------------------------------------------------------------
# 12. Extra Boost Pads, Flank Ramps & Item Spawn Pedestals
# ---------------------------------------------------------------------------


def build_extra_ramps_and_boost_pads(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    bm = bmesh.new()
    m_list = [mats["obsidian_dark"], mats["ramp_deck"], mats["boost_pad"]]
    ramps: list[dict[str, Any]] = []
    boosts: list[dict[str, Any]] = []

    # 2 Extra Flank Launch Ramps (West Waterfall Cross-Jump & South Ridge Overlook)
    extra_ramp_specs = [
        (
            "Ramp_MegaVolcano_WestCascadeJump",
            188.0,
            155.0,
            (-0.35, -0.94),
            11.0,
            14.0,
            3.6,
            34.0,
            "Obsidian canyon ramp launching riders cleanly across the WNW Lava Waterfall gorge toward Frostpeak Glacier.",
        ),
        (
            "Ramp_MegaVolcano_SouthRidgeLeap",
            78.0,
            165.0,
            (-0.85, 0.52),
            11.0,
            14.0,
            3.8,
            36.0,
            "South volcanic ridge jump pad launching riders over the SSW Magma Chasm toward the Forge Hangar.",
        ),
    ]
    for rid, ang_deg, r, aim_xz, w, l, h, vel, notes in extra_ramp_specs:
        rx, rz = polar_v(ang_deg, r)
        ry = terrain_height(rx, rz)
        ax, _, az = normalize3(aim_xz[0], 0.0, aim_xz[1])
        yaw = gltf_yaw_from_dir(ax, az)
        add_wedge_ramp_g(
            bm,
            (rx, ry, rz),
            width=w,
            length=l,
            back_height=0.25,
            front_height=h,
            footing_depth=5.5,
            yaw_rad=yaw,
            deck_mat=1,
            side_mat=0,
            glow_mat=2,
        )
        ramps.append(
            {
                "id": rid,
                "position": round3((rx, ry + h * 0.5, rz)),
                "size": [w, h, l],
                "yaw_deg": round(math.degrees(yaw), 2),
                "aim_direction": [round(ax, 3), 0.24, round(az, 3)],
                "launch_velocity": vel,
                "biome": "volcano",
                "notes": notes,
            }
        )

    # 3 Additional Volcanic Highway Boost Pads planted on terrain_height
    extra_boost_specs = [
        ("BoostPad_MegaVolcano_SWApproach", 138.8, 212.0, (0.75, -0.66), 26.0),
        ("BoostPad_MegaVolcano_UpperAscent", 142.0, 100.0, (0.78, -0.62), 30.0),
        ("BoostPad_MegaVolcano_SouthGate", 96.0, 178.0, (-0.10, -0.99), 26.0),
    ]
    for bid, ang_deg, r, dir_xz, imp in extra_boost_specs:
        bx, bz = polar_v(ang_deg, r)
        by = terrain_height(bx, bz) + 0.35
        dx, _, dz = normalize3(dir_xz[0], 0.0, dir_xz[1])
        yaw = gltf_yaw_from_dir(dx, dz)
        # Grounded obsidian bed + glowing boost strip
        add_box_g(bm, (bx, by - 1.6, bz), (7.6, 3.2, 10.6), yaw_rad=yaw, mat_idx=0)
        add_box_g(bm, (bx, by + 0.12, bz), (6.6, 0.24, 9.4), yaw_rad=yaw, mat_idx=2)
        boosts.append(
            {
                "id": bid,
                "position": round3((bx, by + 0.12, bz)),
                "size": [6.6, 0.24, 9.4],
                "yaw_deg": round(math.degrees(yaw), 2),
                "impulse": imp,
                "biome": "volcano",
            }
        )

    finalize_mesh("MegaVolcano_ExtraRampsAndBoostPads", bm, root, m_list, smooth=False)
    return ramps, boosts


def build_item_spawns(
    garage_manifest: dict[str, Any],
    rails: list[dict[str, Any]],
    secret_spawns: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    spawns: list[dict[str, Any]] = []

    def terrain_pt(ang_deg: float, r: float, y_off: float = 1.2) -> list[float]:
        x, z = polar_v(ang_deg, r)
        return round3((x, terrain_height(x, z) + y_off, z))

    # Rim, Forge Hangar, Rail, Waterfall, and Gate item spawns
    rim_rail_mid = rails[0]["points"][len(rails[0]["points"]) // 2]
    casc_rail_mid = rails[1]["points"][3]
    hero_bay = garage_manifest["turntable_bays"][0]

    spawns.extend(
        [
            {
                "id": "PatchSpawn_MegaVolcano_01",
                "position": terrain_pt(45.0, 62.0, 1.4),
                "category": "box",
                "preferred_id": "solar_box",
                "location": "SE Caldera Crown Solar Strongbox",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_02",
                "position": terrain_pt(232.0, 63.0, 1.4),
                "category": "box",
                "preferred_id": "solar_box",
                "location": "NW Caldera Crown Solar Strongbox",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_03",
                "position": round3((rim_rail_mid[0], rim_rail_mid[1] + 1.1, rim_rail_mid[2])),
                "category": "patch",
                "preferred_id": "all_up",
                "location": "Caldera Rim Coaster Rail Apex",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_04",
                "position": round3((casc_rail_mid[0], casc_rail_mid[1] + 1.1, casc_rail_mid[2])),
                "category": "patch",
                "preferred_id": "boost",
                "location": "Lava-Cascade Coaster Rail Chasm Apex",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_05",
                "position": terrain_pt(148.5, 72.0, 2.2),
                "category": "patch",
                "preferred_id": "glide",
                "location": "Summit Sky-Jump Takeoff Deck Approach",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_06",
                "position": round3((hero_bay[0], hero_bay[1] + 0.4, hero_bay[2])),
                "category": "machine_pad",
                "preferred_id": "wing_star",
                "location": "Volcanic Forge Hangar Central Showcase Turntable",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_07",
                "position": garage_manifest["rooftop_position"],
                "category": "ability",
                "preferred_id": "solar_flare",
                "location": "Volcanic Forge Hangar Rooftop Pad",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_08",
                "position": terrain_pt(138.8, 224.0, 1.2),
                "category": "patch",
                "preferred_id": "top_speed",
                "location": "Grand SW Obsidian Forge Gate Plaza",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_09",
                "position": terrain_pt(142.0, 108.0, 1.2),
                "category": "patch",
                "preferred_id": "charge",
                "location": "Upper Caldera Forge Gate",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_10",
                "position": terrain_pt(96.0, 188.0, 1.2),
                "category": "box",
                "preferred_id": "crimson_box",
                "location": "South Ridge Obsidian Gate Strongbox",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_11",
                "position": terrain_pt(162.0, 152.0, 1.3),
                "category": "ability",
                "preferred_id": "plasma_arc",
                "location": "Volcano Star Launch Cannon Bastion",
                "biome": "volcano",
            },
            {
                "id": "PatchSpawn_MegaVolcano_12",
                "position": terrain_pt(208.0, 162.0, 1.3),
                "category": "patch",
                "preferred_id": "offense",
                "location": "WNW Lava Waterfall Overlook",
                "biome": "volcano",
            },
        ]
    )
    spawns.extend(secret_spawns)
    return spawns


# ---------------------------------------------------------------------------
# Export, Verification & Manifest Generation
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


def _iter_json_strings(obj: Any):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _iter_json_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_json_strings(v)
    elif isinstance(obj, str):
        yield obj


def verify_glb(glb_path: Path) -> dict[str, Any]:
    raw = glb_path.read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise RuntimeError(f"Invalid GLB header in {glb_path}")
    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise RuntimeError("Missing JSON chunk in GLB")
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
    if not gltf.get("scenes") or not gltf["scenes"][0].get("nodes"):
        raise RuntimeError("GLB missing valid scenes[0]")

    for s in _iter_json_strings(gltf):
        if PRIVATE_PATH_RE.search(s):
            raise RuntimeError(f"Private path/hostname leaked into GLB metadata: {s}")

    extensions = set(gltf.get("extensionsUsed", [])) | set(gltf.get("extensionsRequired", []))
    if "KHR_draco_mesh_compression" in extensions:
        raise RuntimeError("Draco mesh compression must be disabled")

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
    garages: list[dict[str, Any]],
    cannons: list[dict[str, Any]],
    boost_pads: list[dict[str, Any]],
    ramps: list[dict[str, Any]],
    rails: list[dict[str, Any]],
    switches: list[dict[str, Any]],
    destructibles: list[dict[str, Any]],
    item_spawns: list[dict[str, Any]],
    updrafts: list[dict[str, Any]],
    landmarks: list[dict[str, Any]],
) -> None:
    manifest = {
        "biome_id": "volcano",
        "name": "Magma Caldera Volcano",
        "model": "models/mega/volcano.glb",
        "center": [VCX, CALDERA_LAKE_Y, VCZ],
        "radius": VOLCANO_RADIUS,
        "summit_height": SUMMIT_CROWN_HEIGHT,
        "sky_citadel_target": list(SKY_CITADEL_TARGET),
        "garages": garages,
        "cannons": cannons,
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": rails,
        "switches": switches,
        "destructibles": destructibles,
        "item_spawns": item_spawns,
        "updrafts": updrafts,
        "landmarks": landmarks,
    }
    MANIFEST_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_OUTPUT_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("MegaVolcanoRegion", None)
    bpy.context.scene.collection.objects.link(root)

    build_caldera_lake_and_crown(root, mats)
    build_super_thermal_updraft(root, mats)

    summit_ramp, summit_boost = build_summit_sky_jump_deck(root, mats)
    garage_manifest, roof_ramp, hangar_boosts = build_volcano_forge_hangar(root, mats)
    gate_landmarks = build_obsidian_forge_gates(root, mats)
    waterfall_landmarks = build_lava_waterfalls(root, mats)
    switch_manifest, bridge_landmark = build_energy_magma_bridge(root, mats)
    destructible_manifest, cave_landmark, secret_spawns = build_secret_magma_cave_wall(root, mats)
    cannon_manifest, cannon_landmark = build_volcano_star_cannon(root, mats)
    rails = build_coaster_grind_rails(root, mats)
    build_basalt_crags_and_crystals(root, mats)
    extra_ramps, extra_boosts = build_extra_ramps_and_boost_pads(root, mats)

    ramps = [summit_ramp, roof_ramp] + extra_ramps
    boost_pads = [summit_boost] + hangar_boosts + extra_boosts
    item_spawns = build_item_spawns(garage_manifest, rails, secret_spawns)

    updrafts = [
        {
            "id": "Updraft_MegaVolcano_SuperThermal",
            "name": "Colossal Caldera Super-Thermal Updraft Chimney",
            "biome": "volcano",
            "position": [VCX, UPDRAFT_MIN_Y, VCZ],
            "radius": UPDRAFT_RADIUS,
            "min_y": UPDRAFT_MIN_Y,
            "max_y": UPDRAFT_MAX_Y,
            "ring_min_y": UPDRAFT_RING_MIN_Y,
            "ring_max_y": UPDRAFT_MAX_Y,
            "lift_velocity": 38.0,
            "target_height": UPDRAFT_MAX_Y,
            "notes": "Swirling golden-amber super-thermal updraft chimney blasting gliders from the Molten Caldera Lake up to y=220 m straight toward Floating Sky Citadel.",
        }
    ]

    landmarks = [
        {
            "id": "Landmark_MegaVolcano_CalderaLake",
            "name": "Molten Caldera Lake & Obsidian Crown",
            "position": [VCX, CALDERA_LAKE_Y, VCZ],
            "radius": CALDERA_LAKE_RADIUS,
            "description": "Incandescent molten lava lake ringed by jagged obsidian caldera spires rising to ~145 m.",
        },
        {
            "id": "Landmark_MegaVolcano_SuperThermal",
            "name": "Colossal Super-Thermal Updraft Chimney",
            "position": [VCX, 165.0, VCZ],
            "radius": UPDRAFT_RADIUS,
            "description": "Towering column of swirling golden-amber updraft rings rising from y=110 m to y=220 m.",
        },
        {
            "id": "Landmark_MegaVolcano_SummitSkyJump",
            "name": "Summit Sky-Jump Takeoff Deck",
            "position": summit_ramp["position"],
            "description": "Cantilevered obsidian takeoff deck perched on the WSW caldera lip aimed directly at Floating Sky Citadel.",
        },
        {
            "id": "Landmark_MegaVolcano_ForgeHangar",
            "name": "Volcanic Forge Blast-Door Hangar",
            "position": garage_manifest["position"],
            "description": "Armored obsidian fortress garage at (+320, -255) with magma-vented blast doors, forge anvil crane, turntable showcase bays, and rooftop jump pad.",
        },
        bridge_landmark,
        cave_landmark,
        cannon_landmark,
    ] + gate_landmarks + waterfall_landmarks

    export_glb(GLB_OUTPUT_PATH)
    stats = verify_glb(GLB_OUTPUT_PATH)
    write_manifest(
        garages=[garage_manifest],
        cannons=[cannon_manifest],
        boost_pads=boost_pads,
        ramps=ramps,
        rails=rails,
        switches=[switch_manifest],
        destructibles=[destructible_manifest],
        item_spawns=item_spawns,
        updrafts=updrafts,
        landmarks=landmarks,
    )

    print("Mega Island Magma Caldera Volcano generated successfully:")
    print(f"  GLB:       {GLB_OUTPUT_PATH.relative_to(REPO_ROOT)}")
    print(f"  Manifest:  {MANIFEST_OUTPUT_PATH.relative_to(REPO_ROOT)}")
    print(f"  Size:      {stats['file_bytes']:,} bytes ({stats['file_bytes'] / 1024:.1f} KB)")
    print(f"  Triangles: {stats['triangles']:,}")
    print(f"  Nodes:     {stats['nodes']}, Meshes: {stats['meshes']}, Materials: {stats['materials']}")
    print(f"  Bounds Y-up: min={stats['bounds_min']} max={stats['bounds_max']}")


if __name__ == "__main__":
    main()
