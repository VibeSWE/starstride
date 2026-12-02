#!/usr/bin/env python3
"""Generate the Crystal Subterranean Cavern & Metro Tunnel Network for Starstride Mega Island.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_cavern.py

Outputs:
    assets/models/mega/cavern.glb
    tools/mega_island/cavern.json

Coordinate convention: glTF +Y up, 1 unit = 1 meter, North = -Z, East = +X.
Built directly against `terrain_height` and `GARAGE_ANCHORS` from `mega_field.py`
so every hillside portal, roadway apron, and mountain massif skirt blends cleanly
into the 1,600 m Mega Island with zero floating geometry or terrain clipping.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Callable

import bmesh
import bpy
from mathutils import Matrix, Vector

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import GARAGE_ANCHORS, clamp, lerp, smoothstep, terrain_height  # noqa: E402

OUTPUT_GLB = REPO_ROOT / "assets" / "models" / "mega" / "cavern.glb"
OUTPUT_MANIFEST = SCRIPT_DIR / "cavern.json"

# ---------------------------------------------------------------------------
# Authoritative Region Layout Constants (glTF +Y up, meters)
# ---------------------------------------------------------------------------

BUNKER_X, BUNKER_Z, _BUNKER_BIOME = GARAGE_ANCHORS["cavern_turbo_bunker"]  # (0.0, -280.0)

CORRIDOR_X_MIN = -180.0
CORRIDOR_X_MAX = 180.0
CORRIDOR_HALF_W = 11.5
CORRIDOR_WALL_H = 5.4
CORRIDOR_CROWN_H = 15.8
CORRIDOR_OUTER_HW = 25.5
CORRIDOR_OUTER_H = 21.5

ROTUNDA_R_IN = 30.5
ROTUNDA_R_OUT = 42.5
ROTUNDA_WALL_H = 7.5
ROTUNDA_CROWN_H = 21.0
ROTUNDA_ROOF_OFFSET = 23.0

# Elevator shaft sits in the SE quadrant of the Turbo Bunker rotunda,
# cleanly separated from the (0, -280) turntable, south portal, and east highway.
SHAFT_X = BUNKER_X + 14.5
SHAFT_Z = BUNKER_Z + 10.5
SHAFT_R_IN = 5.2
SHAFT_R_OUT = 6.3

# South portal branch connecting Central Rotunda to Sunport City north approach
SOUTH_BRANCH_Z_START = BUNKER_Z + 27.0  # -253.0
SOUTH_BRANCH_Z_END = BUNKER_Z + 40.0    # -240.0
SOUTH_APRON_Z_END = BUNKER_Z + 62.0     # -218.0
SOUTH_HALF_W = 9.0
SOUTH_WALL_H = 4.8
SOUTH_CROWN_H = 13.4

# North Amethyst Secret Vault sealed by Breakable Cracked-Crystal Wall (flush at rotunda north rim)
VAULT_WALL_Z = BUNKER_Z - 29.5   # -309.5
VAULT_BACK_Z = BUNKER_Z - 51.5   # -331.5
VAULT_HALF_X = 13.5
VAULT_MOUTH_HW = 7.2
VAULT_CROWN_H = 12.6

# Upper Crystal Mezzanine & Switch-Activated Energy Shortcut Bridge
BRIDGE_Z = BUNKER_Z - 10.5       # -290.5
BRIDGE_HALF_W = 2.7
BRIDGE_X_HALF = 18.0
MEZZ_DECK_X = 26.0
MEZZ_RAMP_OUT_X = 58.0
BRIDGE_H_OFFSET = 6.8


# ---------------------------------------------------------------------------
# Terrain-Grounded Elevation Functions
# ---------------------------------------------------------------------------


def _compute_bunker_floor_y() -> float:
    max_h = max(
        terrain_height(BUNKER_X + dx, BUNKER_Z + dz)
        for dx in range(-30, 31, 5)
        for dz in range(-28, 29, 4)
    )
    return round(max_h + 0.35, 3)


def _compute_vault_floor_y() -> float:
    max_h = max(
        terrain_height(BUNKER_X + dx, z)
        for dx in range(-14, 15, 4)
        for z in range(int(VAULT_BACK_Z), int(VAULT_WALL_Z) + 1, 4)
    )
    return round(max(BUNKER_FLOOR_Y + 0.65, max_h + 0.38), 3)


BUNKER_FLOOR_Y = _compute_bunker_floor_y()
VAULT_FLOOR_Y = _compute_vault_floor_y()
ROOF_Y = round(BUNKER_FLOOR_Y + ROTUNDA_ROOF_OFFSET, 3)
BRIDGE_Y = round(BUNKER_FLOOR_Y + BRIDGE_H_OFFSET, 3)


def _raw_corridor_y(x: float) -> float:
    return max(terrain_height(x, BUNKER_Z + dz) for dz in (-12.0, -6.0, 0.0, 6.0, 12.0)) + 0.38


def corridor_floor_y(x: float) -> float:
    """Smooth, drivable E-W corridor floor elevation always >= local terrain_height + 0.35."""
    # Level across the central Turbo Bunker Rotunda, smoothly blending into the E-W corridor
    ax = abs(x - BUNKER_X)
    if ax <= 24.0:
        return BUNKER_FLOOR_Y
    # 5-point smoothed envelope so the roadbed has zero kinks and never clips terrain
    samples = [_raw_corridor_y(x + dx) for dx in (-16.0, -8.0, 0.0, 8.0, 16.0)]
    weights = (0.14, 0.22, 0.28, 0.22, 0.14)
    smooth_y = sum(s * w for s, w in zip(samples, weights))
    safe_y = max(smooth_y, samples[2])
    blend = smoothstep(24.0, 44.0, ax)
    return lerp(BUNKER_FLOOR_Y, safe_y, blend)


def south_branch_floor_y(z: float) -> float:
    """Smooth roadbed from Central Rotunda south to City portal and terrain apron."""
    if z <= BUNKER_Z + 22.0:
        return BUNKER_FLOOR_Y
    portal_y = max(terrain_height(dx, SOUTH_BRANCH_Z_END) for dx in (-10.0, 0.0, 10.0)) + 0.38
    if z <= SOUTH_BRANCH_Z_END:
        t = smoothstep(BUNKER_Z + 22.0, SOUTH_BRANCH_Z_END, z)
        return lerp(BUNKER_FLOOR_Y, portal_y, t)
    # Taper smoothly onto exact terrain_height along the approach apron
    t = smoothstep(SOUTH_BRANCH_Z_END, SOUTH_APRON_Z_END, z)
    end_y = terrain_height(0.0, z) + 0.06
    return lerp(portal_y, end_y, t)


# ---------------------------------------------------------------------------
# Coordinate, Color & Material Helpers
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF (+Y up, -Z north) to Blender (+Z up, +Y north)."""
    return Vector((x, -z, y))


def srgb_to_linear(c: float) -> float:
    c = clamp(c, 0.0, 1.0)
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
        raise RuntimeError(f"Principled BSDF missing for {name}")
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
        "mountain_rock": make_material("CavernMountainRock", "#525B6B", roughness=0.88),
        "mountain_moss": make_material("CavernMountainMoss", "#3F944C", roughness=0.78),
        "stone_dark": make_material("CavernStoneDark", "#282E42", roughness=0.80),
        "stone_rib": make_material("CavernStoneRib", "#5D6882", roughness=0.58),
        "floor_slate": make_material(
            "CavernFloorSlate", "#23293A", roughness=0.40, coat_weight=0.14
        ),
        "curb_stone": make_material("CavernCurbStone", "#707D96", roughness=0.48),
        "bunker_titanium": make_material(
            "BunkerTitanium", "#465368", metallic=0.72, roughness=0.32
        ),
        "bunker_steel": make_material(
            "BunkerSteelLight", "#AABDD4", metallic=0.82, roughness=0.25
        ),
        "bunker_gold": make_material(
            "BunkerHazardGold",
            "#F5BC33",
            metallic=0.58,
            roughness=0.28,
            emission_hex="#F5A623",
            emission_strength=0.9,
        ),
        "crystal_cyan": make_material(
            "CrystalCyan",
            "#42F2FF",
            roughness=0.14,
            coat_weight=0.48,
            emission_hex="#1DD8FF",
            emission_strength=2.5,
        ),
        "crystal_amethyst": make_material(
            "CrystalAmethyst",
            "#C85CFF",
            roughness=0.15,
            coat_weight=0.48,
            emission_hex="#A93BFF",
            emission_strength=2.4,
        ),
        "crystal_emerald": make_material(
            "CrystalEmerald",
            "#32F590",
            roughness=0.15,
            coat_weight=0.48,
            emission_hex="#1CD974",
            emission_strength=2.3,
        ),
        "crack_glow": make_material(
            "CrystalCrackGlow",
            "#FFF5C2",
            roughness=0.12,
            emission_hex="#FFE15C",
            emission_strength=4.0,
        ),
        "boost_chevron": make_material(
            "BoostChevronGlow",
            "#32FAFF",
            roughness=0.18,
            emission_hex="#1CE2FF",
            emission_strength=3.2,
        ),
        "energy_bridge": make_material(
            "EnergyBridgeHolo",
            "#54FCFF",
            roughness=0.12,
            coat_weight=0.40,
            emission_hex="#26E6FF",
            emission_strength=2.8,
        ),
        "rail_cyan": make_material(
            "ExpressRailCyan",
            "#4DF6FF",
            metallic=0.45,
            roughness=0.18,
            emission_hex="#22DCFF",
            emission_strength=2.5,
        ),
        "rail_emerald": make_material(
            "ExpressRailEmerald",
            "#42FF9E",
            metallic=0.45,
            roughness=0.18,
            emission_hex="#1EE67F",
            emission_strength=2.5,
        ),
        "rail_pillar": make_material(
            "ExpressRailPillar", "#3E4A60", metallic=0.74, roughness=0.34
        ),
        "switch_pad": make_material(
            "SwitchPadEmerald",
            "#3EFF8E",
            roughness=0.18,
            emission_hex="#22F074",
            emission_strength=3.2,
        ),
        "cannon_body": make_material(
            "StarCannonBody", "#294D91", metallic=0.78, roughness=0.26
        ),
        "cannon_glow": make_material(
            "StarCannonGlow",
            "#FFA230",
            roughness=0.18,
            emission_hex="#FF7A14",
            emission_strength=3.4,
        ),
    }


# ---------------------------------------------------------------------------
# BMesh Primitives (glTF +Y up coordinate helpers)
# ---------------------------------------------------------------------------


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    materials: list[bpy.types.Material],
    *,
    smooth: bool = False,
    extras: dict[str, Any] | None = None,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    if smooth:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if extras:
        for k, v in extras.items():
            obj[k] = v
    return obj


def add_empty_node(
    name: str,
    pos_gltf: tuple[float, float, float],
    extras: dict[str, Any] | None = None,
) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = 1.5
    obj.location = g2b(*pos_gltf)
    bpy.context.scene.collection.objects.link(obj)
    if extras:
        for k, v in extras.items():
            obj[k] = v
    return obj


def add_box_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_idx: int,
    *,
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
    roll_rad: float = 0.0,
) -> None:
    """Create a box in glTF coordinates (size = sx, sy, sz)."""
    sx, sy, sz = size
    # In Blender space, glTF X->X, Y->Z, Z->-Y
    mat_scale = Matrix.Diagonal((sx, sz, sy, 1.0))
    # glTF yaw around +Y maps to Blender Z rotation; pitch around +X maps to Blender X; roll around +Z maps to Blender -Y
    mat_rot = (
        Matrix.Rotation(yaw_rad, 4, "Z")
        @ Matrix.Rotation(pitch_rad, 4, "X")
        @ Matrix.Rotation(-roll_rad, 4, "Y")
    )
    mat_trans = Matrix.Translation(g2b(*center))
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=mat_trans @ mat_rot @ mat_scale)
    verts = set(res["verts"])
    for f in bm.faces:
        if all(v in verts for v in f.verts):
            f.material_index = mat_idx


def add_frustum_gltf(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    r_bottom: float,
    r_top: float,
    height: float,
    segs: int,
    mat_idx: int,
    *,
    yaw_rad: float = 0.0,
    cap_bottom: bool = True,
    cap_top: bool = True,
) -> None:
    cx, cy, cz = base_center
    bot_ring: list[bmesh.types.BMVert] = []
    top_ring: list[bmesh.types.BMVert] = []
    for i in range(segs):
        ang = yaw_rad + 2.0 * math.pi * i / segs
        ca, sa = math.cos(ang), math.sin(ang)
        bot_ring.append(bm.verts.new(g2b(cx + r_bottom * ca, cy, cz + r_bottom * sa)))
        if r_top > 1e-4:
            top_ring.append(bm.verts.new(g2b(cx + r_top * ca, cy + height, cz + r_top * sa)))
    if r_top <= 1e-4:
        apex = bm.verts.new(g2b(cx, cy + height, cz))
        for i in range(segs):
            j = (i + 1) % segs
            f = bm.faces.new((bot_ring[i], bot_ring[j], apex))
            f.material_index = mat_idx
    else:
        for i in range(segs):
            j = (i + 1) % segs
            f = bm.faces.new((bot_ring[i], bot_ring[j], top_ring[j], top_ring[i]))
            f.material_index = mat_idx
        if cap_top:
            ft = bm.faces.new(top_ring)
            ft.material_index = mat_idx
    if cap_bottom:
        fb = bm.faces.new(list(reversed(bot_ring)))
        fb.material_index = mat_idx


def add_ring_gltf(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    r_inner: float,
    r_outer: float,
    height: float,
    segs: int,
    mat_idx: int,
) -> None:
    """Create a flat annular ring cylinder centered vertically on center.y."""
    cx, cy, cz = center
    y0, y1 = cy - height * 0.5, cy + height * 0.5
    bi, bo, ti, to = [], [], [], []
    for i in range(segs):
        a = 2.0 * math.pi * i / segs
        ca, sa = math.cos(a), math.sin(a)
        bi.append(bm.verts.new(g2b(cx + r_inner * ca, y0, cz + r_inner * sa)))
        bo.append(bm.verts.new(g2b(cx + r_outer * ca, y0, cz + r_outer * sa)))
        ti.append(bm.verts.new(g2b(cx + r_inner * ca, y1, cz + r_inner * sa)))
        to.append(bm.verts.new(g2b(cx + r_outer * ca, y1, cz + r_outer * sa)))
    for i in range(segs):
        j = (i + 1) % segs
        for quad in (
            (bo[i], bo[j], to[j], to[i]),
            (bi[j], bi[i], ti[i], ti[j]),
            (ti[i], ti[j], to[j], to[i]),
            (bo[i], bi[i], bi[j], bo[j]),
        ):
            f = bm.faces.new(quad)
            f.material_index = mat_idx


def add_crystal_shard(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    direction: tuple[float, float, float],
    length: float,
    radius: float,
    mat_idx: int,
    *,
    sides: int = 5,
    taper_start: float = 0.72,
) -> None:
    """Create a faceted crystal prism with a chiseled pyramid apex along an arbitrary glTF vector."""
    d_gltf = Vector(direction)
    if d_gltf.length < 1e-6:
        d_gltf = Vector((0.0, 1.0, 0.0))
    d_gltf.normalize()
    axis_b = Vector((d_gltf.x, -d_gltf.z, d_gltf.y)).normalized()

    up_ref = Vector((0.0, 0.0, 1.0)) if abs(axis_b.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u_vec = axis_b.cross(up_ref).normalized()
    v_vec = axis_b.cross(u_vec).normalized()

    origin = g2b(*base)
    mid_p = origin + axis_b * (length * taper_start)
    tip_p = origin + axis_b * length

    r0 = []
    r1 = []
    for i in range(sides):
        a = 2.0 * math.pi * i / sides
        offset = u_vec * math.cos(a) + v_vec * math.sin(a)
        r0.append(bm.verts.new(origin + offset * radius))
        r1.append(bm.verts.new(mid_p + offset * (radius * 0.78)))
    tip = bm.verts.new(tip_p)

    for i in range(sides):
        j = (i + 1) % sides
        f1 = bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
        f1.material_index = mat_idx
        f2 = bm.faces.new((r1[i], r1[j], tip))
        f2.material_index = mat_idx
    fb = bm.faces.new(list(reversed(r0)))
    fb.material_index = mat_idx


def add_crystal_cluster(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    main_dir: tuple[float, float, float],
    scale: float,
    mat_crystal: int,
    mat_rock: int,
    seed: int,
    *,
    shard_count: int = 3,
) -> None:
    """Add a rock-collared multi-shard glowing crystal cluster."""
    bx, by, bz = base
    # Grounding rock collar
    add_frustum_gltf(
        bm,
        (bx, by - 0.35 * scale, bz),
        1.15 * scale,
        0.78 * scale,
        0.75 * scale,
        segs=6,
        mat_idx=mat_rock,
        yaw_rad=(seed * 0.73),
    )
    dx, dy, dz = main_dir
    add_crystal_shard(
        bm,
        (bx, by, bz),
        (dx, dy, dz),
        length=4.6 * scale,
        radius=0.68 * scale,
        mat_idx=mat_crystal,
        sides=5,
    )
    for k in range(1, shard_count):
        ang = seed * 1.618 + k * (2.0 * math.pi / max(1, shard_count - 1))
        spread = 0.42 + 0.12 * (k % 2)
        sdx = dx + math.cos(ang) * spread
        sdy = dy * (0.85 if dy >= 0 else 0.9) + (0.18 if dy == 0 else 0.0)
        sdz = dz + math.sin(ang) * spread
        ox = bx + math.cos(ang) * 0.45 * scale
        oz = bz + math.sin(ang) * 0.45 * scale
        add_crystal_shard(
            bm,
            (ox, by, oz),
            (sdx, sdy, sdz),
            length=(2.7 + 0.75 * (k % 2)) * scale,
            radius=(0.44 + 0.08 * (k % 2)) * scale,
            mat_idx=mat_crystal,
            sides=5,
        )


def add_rail_tube_and_brackets(
    bm: bmesh.types.BMesh,
    points: list[tuple[float, float, float]],
    ground_fn: Callable[[float, float], float],
    *,
    radius: float,
    radial_segs: int,
    mat_rail: int,
    mat_pillar: int,
    bracket_step: int = 2,
) -> None:
    """Extrude a smooth glowing grind-rail tube and grounded support brackets."""
    b_pts = [g2b(*p) for p in points]
    rings: list[list[bmesh.types.BMVert]] = []
    for i, p in enumerate(b_pts):
        if i == 0:
            tang = (b_pts[1] - b_pts[0]).normalized()
        elif i == len(b_pts) - 1:
            tang = (b_pts[-1] - b_pts[-2]).normalized()
        else:
            tang = (b_pts[i + 1] - b_pts[i - 1]).normalized()
        up = Vector((0.0, 0.0, 1.0))
        right = tang.cross(up)
        if right.length < 1e-4:
            right = Vector((1.0, 0.0, 0.0))
        right.normalize()
        true_up = right.cross(tang).normalized()
        ring = []
        for s in range(radial_segs):
            a = 2.0 * math.pi * s / radial_segs
            v_pos = p + (right * math.cos(a) + true_up * math.sin(a)) * radius
            ring.append(bm.verts.new(v_pos))
        rings.append(ring)

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for s in range(radial_segs):
            sn = (s + 1) % radial_segs
            f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
            f.material_index = mat_rail
    bm.faces.new(list(reversed(rings[0]))).material_index = mat_rail
    bm.faces.new(rings[-1]).material_index = mat_rail

    # Grounded steel support pillars at regular intervals (skipping doorway spans automatically when high)
    for idx in range(0, len(points), bracket_step):
        px, py, pz = points[idx]
        # Avoid placing a vertical pillar directly inside the South Portal doorway
        if abs(px) < 11.0 and pz > BUNKER_Z + 12.0:
            continue
        gy = ground_fn(px, pz)
        h = py - gy - radius * 0.6
        if h > 0.6:
            add_frustum_gltf(
                bm,
                (px, gy - 0.1, pz),
                0.34,
                0.24,
                h + 0.1,
                segs=6,
                mat_idx=mat_pillar,
            )


# ---------------------------------------------------------------------------
# 1. Vaulted Crystal Cathedral Corridor (360 m E-W) + Hillside Mountain Massif
# ---------------------------------------------------------------------------


def arch_inner_profile(t: float, half_w: float, wall_h: float, crown_h: float) -> tuple[float, float]:
    """Pointed cathedral arch interior profile (t in [0, 1] from North base to South base)."""
    if t <= 0.18:
        u = t / 0.18
        return (-half_w, wall_h * u)
    if t >= 0.82:
        u = (1.0 - t) / 0.18
        return (half_w, wall_h * u)
    u = (t - 0.18) / 0.64  # 0..1
    ang = math.pi * (1.0 - u)
    z_off = half_w * math.cos(ang)
    # Slightly pointed cathedral arch crown
    sin_a = math.sin(ang)
    y_off = wall_h + (crown_h - wall_h) * (sin_a ** 0.88)
    return (z_off, y_off)


def build_corridor_floor_and_aprons(mats: dict[str, bpy.types.Material]) -> None:
    """Build the continuous 360 m corridor roadbed, curbs, cyan lane guides, and portal aprons."""
    bm = bmesh.new()
    mat_list = [
        mats["floor_slate"],  # 0
        mats["curb_stone"],   # 1
        mats["crystal_cyan"], # 2
        mats["stone_dark"],   # 3
    ]

    # Extrude segmented roadbed along X for West (-180..-28) and East (+28..+180)
    def add_road_strip(x_stops: list[float], hw: float) -> None:
        top_n, top_s, bot_n, bot_s = [], [], [], []
        for x in x_stops:
            fy = corridor_floor_y(x)
            by = min(terrain_height(x, BUNKER_Z - hw), terrain_height(x, BUNKER_Z + hw)) - 2.8
            top_n.append(bm.verts.new(g2b(x, fy, BUNKER_Z - hw)))
            top_s.append(bm.verts.new(g2b(x, fy, BUNKER_Z + hw)))
            bot_n.append(bm.verts.new(g2b(x, by, BUNKER_Z - hw - 0.6)))
            bot_s.append(bm.verts.new(g2b(x, by, BUNKER_Z + hw + 0.6)))
        for i in range(len(x_stops) - 1):
            for quad, m in (
                ((top_n[i], top_n[i + 1], top_s[i + 1], top_s[i]), 0),
                ((bot_s[i], bot_s[i + 1], bot_n[i + 1], bot_n[i]), 3),
                ((top_n[i], bot_n[i], bot_n[i + 1], top_n[i + 1]), 1),
                ((top_s[i], top_s[i + 1], bot_s[i + 1], bot_s[i]), 1),
            ):
                f = bm.faces.new(quad)
                f.material_index = m

        # Glowing cyan metro lane strips flanking the central boost highway
        for dz in (-8.4, 8.4):
            for i in range(len(x_stops) - 1):
                x0, x1 = x_stops[i], x_stops[i + 1]
                y0, y1 = corridor_floor_y(x0) + 0.04, corridor_floor_y(x1) + 0.04
                v0 = bm.verts.new(g2b(x0, y0, BUNKER_Z + dz - 0.24))
                v1 = bm.verts.new(g2b(x1, y1, BUNKER_Z + dz - 0.24))
                v2 = bm.verts.new(g2b(x1, y1, BUNKER_Z + dz + 0.24))
                v3 = bm.verts.new(g2b(x0, y0, BUNKER_Z + dz + 0.24))
                f = bm.faces.new((v0, v1, v2, v3))
                f.material_index = 2

        # Raised beveled side curbs
        for sign in (-1.0, 1.0):
            cz0 = BUNKER_Z + sign * (hw - 0.95)
            cz1 = BUNKER_Z + sign * hw
            for i in range(len(x_stops) - 1):
                x0, x1 = x_stops[i], x_stops[i + 1]
                y0, y1 = corridor_floor_y(x0), corridor_floor_y(x1)
                a0 = bm.verts.new(g2b(x0, y0, cz0))
                a1 = bm.verts.new(g2b(x1, y1, cz0))
                b0 = bm.verts.new(g2b(x0, y0 + 0.36, cz0 + sign * 0.25))
                b1 = bm.verts.new(g2b(x1, y1 + 0.36, cz0 + sign * 0.25))
                c0 = bm.verts.new(g2b(x0, y0 + 0.36, cz1))
                c1 = bm.verts.new(g2b(x1, y1 + 0.36, cz1))
                for q in ((a0, a1, b1, b0), (b0, b1, c1, c0)):
                    f = bm.faces.new(q if sign > 0 else tuple(reversed(q)))
                    f.material_index = 1

    west_xs = [CORRIDOR_X_MIN + i * 15.2 for i in range(11)]  # -180 .. -28
    east_xs = [28.0 + i * 15.2 for i in range(11)]            # +28 .. +180
    add_road_strip(west_xs, CORRIDOR_HALF_W + 0.4)
    add_road_strip(east_xs, CORRIDOR_HALF_W + 0.4)

    # Flared terrain-blended approach aprons outside West (-206..-180) and East (+180..+206) portals
    for sign in (-1.0, 1.0):
        x_in = sign * 180.0
        x_mid = sign * 193.0
        x_out = sign * 208.0
        xs = [x_in, x_mid, x_out] if sign > 0 else [x_out, x_mid, x_in]
        widths = [11.9, 13.8, 16.0] if sign > 0 else [16.0, 13.8, 11.9]
        top_rings = []
        bot_rings = []
        for idx, x in enumerate(xs):
            w = widths[idx]
            is_outer = (x == x_out)
            is_inner = (x == x_in)
            row_t, row_b = [], []
            for z_off in (-w, -w * 0.5, 0.0, w * 0.5, w):
                z = BUNKER_Z + z_off
                th = terrain_height(x, z)
                if is_inner:
                    y = corridor_floor_y(x)
                elif is_outer:
                    y = th + 0.04
                else:
                    y = max(lerp(corridor_floor_y(x_in), th + 0.05, 0.52), th + 0.16)
                row_t.append(bm.verts.new(g2b(x, y, z)))
                row_b.append(bm.verts.new(g2b(x, th - 3.2, z)))
            top_rings.append(row_t)
            bot_rings.append(row_b)
        for i in range(len(xs) - 1):
            for j in range(4):
                f = bm.faces.new(
                    (top_rings[i][j], top_rings[i + 1][j], top_rings[i + 1][j + 1], top_rings[i][j + 1])
                )
                f.material_index = 0
            # Side skirt walls embedding into terrain
            bm.faces.new((top_rings[i][0], bot_rings[i][0], bot_rings[i + 1][0], top_rings[i + 1][0])).material_index = 1
            bm.faces.new((top_rings[i][-1], top_rings[i + 1][-1], bot_rings[i + 1][-1], bot_rings[i][-1])).material_index = 1

    finalize_mesh("Collider_MegaCavern_CorridorFloor", bm, mat_list, smooth=False)


def build_corridor_vault_and_massif(mats: dict[str, bpy.types.Material]) -> None:
    """Build the 360 m vaulted stone tunnel interior + sculpted rocky foothill mountain massif + 12 cathedral ribs."""
    bm = bmesh.new()
    mat_list = [
        mats["stone_dark"],     # 0 - interior cavern vault
        mats["mountain_rock"],  # 1 - exterior rocky mountain flanks
        mats["mountain_moss"],  # 2 - grassy foothill ridge crest
        mats["stone_rib"],      # 3 - carved cathedral stone ribs
        mats["crystal_cyan"],   # 4 - glowing rib keystones
    ]

    t_samples = [0.0, 0.09, 0.18, 0.28, 0.39, 0.50, 0.61, 0.72, 0.82, 0.91, 1.0]

    def extrude_wing(x_stops: list[float]) -> None:
        in_rings: list[list[bmesh.types.BMVert]] = []
        out_rings: list[list[bmesh.types.BMVert]] = []
        for xi, x in enumerate(x_stops):
            fy = corridor_floor_y(x)
            is_end = (xi == 0) or (xi == len(x_stops) - 1)
            in_r, out_r = [], []
            for ti, t in enumerate(t_samples):
                zi, yi = arch_inner_profile(t, CORRIDOR_HALF_W, CORRIDOR_WALL_H, CORRIDOR_CROWN_H)
                # Subtle organic rock variation on inner vault (zero at floor & portals)
                wob = 0.0 if (is_end or t in (0.0, 1.0)) else 0.42
                n_in = wob * math.sin(x * 0.14 + t * 9.5)
                y_in = fy + max(0.0, yi + n_in * 0.45)
                z_in = BUNKER_Z + zi + n_in * 0.40
                in_r.append(bm.verts.new(g2b(x, y_in, z_in)))

                # Outer sculpted foothill mountain profile sloping smoothly below terrain_height
                s = (t - 0.5) * 2.0  # -1 (North) .. +1 (South)
                z_out = BUNKER_Z + s * CORRIDOR_OUTER_HW
                th_out = terrain_height(x, z_out)
                if ti in (0, len(t_samples) - 1):
                    # Outer skirt plunges deeply below terrain_height for zero seams
                    y_out = th_out - 4.2
                else:
                    ridge_arch = math.cos(s * math.pi * 0.5) ** 0.78
                    crag = 0.0 if is_end else (1.35 * math.sin(x * 0.085 + s * 4.2) + 0.75 * math.cos(x * 0.19 - s * 6.0))
                    target_y = fy + CORRIDOR_OUTER_H * ridge_arch + crag
                    # Guarantee solid roof thickness above interior vault
                    y_out = max(target_y, y_in + 2.4, th_out + 1.2)
                out_r.append(bm.verts.new(g2b(x, y_out, z_out)))
            in_rings.append(in_r)
            out_rings.append(out_r)

        n_t = len(t_samples)
        for xi in range(len(x_stops) - 1):
            in0, in1 = in_rings[xi], in_rings[xi + 1]
            out0, out1 = out_rings[xi], out_rings[xi + 1]
            for ti in range(n_t - 1):
                bm.faces.new((in0[ti], in0[ti + 1], in1[ti + 1], in1[ti])).material_index = 0
                f_out = bm.faces.new((out0[ti], out1[ti], out1[ti + 1], out0[ti + 1]))
                # Upper ridge crest gets lush foothill moss; steeper flanks stay granite rock
                f_out.material_index = 2 if (3 <= ti <= 6 and x_stops[xi] < 130.0) else 1
            # Close bases under floor
            bm.faces.new((in0[0], in1[0], out1[0], out0[0])).material_index = 1
            bm.faces.new((in0[-1], out0[-1], out1[-1], in1[-1])).material_index = 1

        # End portal rims (West & East faces of each wing)
        for ti in range(n_t - 1):
            bm.faces.new((in_rings[0][ti], out_rings[0][ti], out_rings[0][ti + 1], in_rings[0][ti + 1])).material_index = 1
            bm.faces.new((in_rings[-1][ti], in_rings[-1][ti + 1], out_rings[-1][ti + 1], out_rings[-1][ti])).material_index = 1

    # West wing (-180..-28) and East wing (+28..+180)
    west_stops = [-180.0 + i * 19.0 for i in range(9)]  # -180 .. -28
    east_stops = [28.0 + i * 19.0 for i in range(9)]    # +28 .. +180
    extrude_wing(west_stops)
    extrude_wing(east_stops)

    # 12 Carved Cathedral Stone Arch Ribs with glowing cyan crown keystones
    rib_xs = [-160.0, -135.0, -110.0, -85.0, -60.0, -35.0, 35.0, 60.0, 85.0, 110.0, 135.0, 160.0]
    rib_t = [0.0, 0.18, 0.34, 0.50, 0.66, 0.82, 1.0]
    for rx in rib_xs:
        fy = corridor_floor_y(rx)
        rib_hw = 1.15
        in_a, in_b, out_a, out_b = [], [], [], []
        for t in rib_t:
            zi, yi = arch_inner_profile(t, CORRIDOR_HALF_W - 0.65, CORRIDOR_WALL_H, CORRIDOR_CROWN_H - 0.65)
            zo, yo = arch_inner_profile(t, CORRIDOR_HALF_W + 0.45, CORRIDOR_WALL_H, CORRIDOR_CROWN_H + 0.45)
            in_a.append(bm.verts.new(g2b(rx - rib_hw, fy + yi, BUNKER_Z + zi)))
            in_b.append(bm.verts.new(g2b(rx + rib_hw, fy + yi, BUNKER_Z + zi)))
            out_a.append(bm.verts.new(g2b(rx - rib_hw, fy + yo, BUNKER_Z + zo)))
            out_b.append(bm.verts.new(g2b(rx + rib_hw, fy + yo, BUNKER_Z + zo)))
        for i in range(len(rib_t) - 1):
            for q in (
                (in_a[i], in_a[i + 1], in_b[i + 1], in_b[i]),
                (in_a[i], out_a[i], out_a[i + 1], in_a[i + 1]),
                (in_b[i], in_b[i + 1], out_b[i + 1], out_b[i]),
            ):
                bm.faces.new(q).material_index = 3
        # Glowing cyan crown keystone
        add_box_gltf(bm, (rx, fy + CORRIDOR_CROWN_H - 0.75, BUNKER_Z), (2.5, 0.75, 1.8), mat_idx=4)

    finalize_mesh("Collider_MegaCavern_CorridorVault", bm, mat_list, smooth=False)


# ---------------------------------------------------------------------------
# 2. Central Rotunda + Sub-City Turbo Bunker Garage + Vertical Elevator Shaft
# ---------------------------------------------------------------------------


def _ray_to_circle(ox: float, oz: float, dx: float, dz: float, cx: float, cz: float, r: float) -> float:
    """Positive distance t along ray (ox, oz) + t*(dx, dz) to circle (cx, cz, r)."""
    fx, fz = ox - cx, oz - cz
    b = 2.0 * (fx * dx + fz * dz)
    c = fx * fx + fz * fz - r * r
    disc = max(0.0, b * b - 4.0 * c)
    return (-b + math.sqrt(disc)) * 0.5


def build_rotunda_and_elevator_shell(mats: dict[str, bpy.types.Material]) -> None:
    """Build the Central Octagonal Cathedral Rotunda with a clean open circular Elevator Shaft piercing the roof."""
    bm = bmesh.new()
    mat_list = [
        mats["floor_slate"],    # 0
        mats["stone_dark"],     # 1
        mats["mountain_rock"],  # 2
        mats["mountain_moss"],  # 3
        mats["stone_rib"],      # 4
        mats["bunker_titanium"],# 5
        mats["crystal_cyan"],   # 6
        mats["bunker_gold"],    # 7
    ]

    # 1. Solid octagonal-circular rotunda floor slab grounded -4.0 m below terrain
    add_frustum_gltf(
        bm,
        (BUNKER_X, BUNKER_FLOOR_Y - 5.2, BUNKER_Z),
        ROTUNDA_R_IN + 2.5,
        ROTUNDA_R_IN + 2.0,
        5.2,
        segs=24,
        mat_idx=0,
    )

    # 2. Rotunda perimeter walls with 4 clean open portal bays:
    #    West (-X), East (+X), South (+Z), North (-Z to Amethyst Vault)
    n_wall = 32
    wall_top_y = BUNKER_FLOOR_Y + ROTUNDA_WALL_H + 5.5
    for i in range(n_wall):
        a0 = 2.0 * math.pi * i / n_wall
        a1 = 2.0 * math.pi * (i + 1) / n_wall
        am = 0.5 * (a0 + a1)
        mx = BUNKER_X + ROTUNDA_R_IN * math.cos(am)
        mz = BUNKER_Z + ROTUNDA_R_IN * math.sin(am)

        # Skip doorway openings (West, East, South, North Vault)
        is_west = (mx < BUNKER_X - 20.0) and abs(mz - BUNKER_Z) < CORRIDOR_HALF_W + 0.5
        is_east = (mx > BUNKER_X + 20.0) and abs(mz - BUNKER_Z) < CORRIDOR_HALF_W + 0.5
        is_south = (mz > BUNKER_Z + 20.0) and abs(mx - BUNKER_X) < SOUTH_HALF_W + 0.5
        is_north = (mz < BUNKER_Z - 20.0) and abs(mx - BUNKER_X) < VAULT_MOUTH_HW + 0.8
        door_top = (
            BUNKER_FLOOR_Y + CORRIDOR_CROWN_H - 1.5
            if (is_west or is_east)
            else (BUNKER_FLOOR_Y + SOUTH_CROWN_H - 1.0 if is_south else BUNKER_FLOOR_Y + 9.4)
        )

        x0i, z0i = BUNKER_X + ROTUNDA_R_IN * math.cos(a0), BUNKER_Z + ROTUNDA_R_IN * math.sin(a0)
        x1i, z1i = BUNKER_X + ROTUNDA_R_IN * math.cos(a1), BUNKER_Z + ROTUNDA_R_IN * math.sin(a1)
        x0o, z0o = BUNKER_X + ROTUNDA_R_OUT * math.cos(a0), BUNKER_Z + ROTUNDA_R_OUT * math.sin(a0)
        x1o, z1o = BUNKER_X + ROTUNDA_R_OUT * math.cos(a1), BUNKER_Z + ROTUNDA_R_OUT * math.sin(a1)

        if not (is_west or is_east or is_south or is_north):
            # Full floor-to-springline inner wall + exterior mountain slope
            vi0 = bm.verts.new(g2b(x0i, BUNKER_FLOOR_Y, z0i))
            vi1 = bm.verts.new(g2b(x1i, BUNKER_FLOOR_Y, z1i))
            vi2 = bm.verts.new(g2b(x1i, wall_top_y, z1i))
            vi3 = bm.verts.new(g2b(x0i, wall_top_y, z0i))
            bm.faces.new((vi0, vi3, vi2, vi1)).material_index = 1

            # Exterior mountain skirt plunging below terrain_height
            th0 = terrain_height(x0o, z0o) - 4.2
            th1 = terrain_height(x1o, z1o) - 4.2
            vo0 = bm.verts.new(g2b(x0o, th0, z0o))
            vo1 = bm.verts.new(g2b(x1o, th1, z1o))
            # Upper shoulder ring
            x0s, z0s = BUNKER_X + (ROTUNDA_R_IN + 3.2) * math.cos(a0), BUNKER_Z + (ROTUNDA_R_IN + 3.2) * math.sin(a0)
            x1s, z1s = BUNKER_X + (ROTUNDA_R_IN + 3.2) * math.cos(a1), BUNKER_Z + (ROTUNDA_R_IN + 3.2) * math.sin(a1)
            vo2 = bm.verts.new(g2b(x1s, ROOF_Y - 1.5, z1s))
            vo3 = bm.verts.new(g2b(x0s, ROOF_Y - 1.5, z0s))
            bm.faces.new((vo0, vo1, vo2, vo3)).material_index = 2
        else:
            # Header lintel above doorway opening up to dome springline
            if wall_top_y > door_top:
                v0 = bm.verts.new(g2b(x0i, door_top, z0i))
                v1 = bm.verts.new(g2b(x1i, door_top, z1i))
                v2 = bm.verts.new(g2b(x1i, wall_top_y, z1i))
                v3 = bm.verts.new(g2b(x0i, wall_top_y, z0i))
                bm.faces.new((v0, v3, v2, v1)).material_index = 4

    # 3. Watertight Rotunda Dome Ceiling + Surface Mountain Summit Terrace with EXACT circular hole
    #    at (SHAFT_X, SHAFT_Z) of radius SHAFT_R_IN (5.2 m), parameterized polar around the shaft!
    n_seg = 24
    radial_steps = (0.0, 0.28, 0.62, 1.0)
    in_dome_rings: list[list[bmesh.types.BMVert]] = []
    out_roof_rings: list[list[bmesh.types.BMVert]] = []

    for r_idx, frac in enumerate(radial_steps):
        in_ring, out_ring = [], []
        for s in range(n_seg):
            ang = 2.0 * math.pi * s / n_seg
            dx, dz = math.cos(ang), math.sin(ang)
            max_dist = _ray_to_circle(SHAFT_X, SHAFT_Z, dx, dz, BUNKER_X, BUNKER_Z, ROTUNDA_R_IN + 0.4)
            outer_dist = _ray_to_circle(SHAFT_X, SHAFT_Z, dx, dz, BUNKER_X, BUNKER_Z, ROTUNDA_R_IN + 3.2)

            dist_in = lerp(SHAFT_R_IN, max_dist, frac)
            px_in = SHAFT_X + dx * dist_in
            pz_in = SHAFT_Z + dz * dist_in
            # Interior dome arches gracefully from wall_top_y at outer wall up to BUNKER_FLOOR_Y + ROTUNDA_CROWN_H
            rc = math.hypot(px_in - BUNKER_X, pz_in - BUNKER_Z) / ROTUNDA_R_IN
            y_in = lerp(BUNKER_FLOOR_Y + ROTUNDA_CROWN_H, wall_top_y, clamp(rc * rc, 0.0, 1.0))
            in_ring.append(bm.verts.new(g2b(px_in, y_in, pz_in)))

            dist_out = lerp(SHAFT_R_IN, outer_dist, frac)
            px_out = SHAFT_X + dx * dist_out
            pz_out = SHAFT_Z + dz * dist_out
            # Flat-topped mountain summit helipad terrace at ROOF_Y tapering slightly at outer rim
            rc_out = math.hypot(px_out - BUNKER_X, pz_out - BUNKER_Z) / (ROTUNDA_R_IN + 3.2)
            y_out = ROOF_Y - 1.5 * smoothstep(0.72, 1.0, rc_out)
            out_ring.append(bm.verts.new(g2b(px_out, y_out, pz_out)))
        in_dome_rings.append(in_ring)
        out_roof_rings.append(out_ring)

    for r_idx in range(len(radial_steps) - 1):
        for s in range(n_seg):
            sn = (s + 1) % n_seg
            # Interior ceiling (normals pointing down into rotunda)
            bm.faces.new(
                (in_dome_rings[r_idx][s], in_dome_rings[r_idx + 1][s], in_dome_rings[r_idx + 1][sn], in_dome_rings[r_idx][sn])
            ).material_index = 1
            # Exterior surface mountain roof terrace (normals pointing up toward sky)
            f_top = bm.faces.new(
                (out_roof_rings[r_idx][s], out_roof_rings[r_idx][sn], out_roof_rings[r_idx + 1][sn], out_roof_rings[r_idx + 1][s])
            )
            f_top.material_index = 3 if r_idx == len(radial_steps) - 2 else 0

    # Stitch inner & outer shaft hole rim (creates the open chimney throat through the ceiling thickness)
    for s in range(n_seg):
        sn = (s + 1) % n_seg
        bm.faces.new(
            (in_dome_rings[0][s], in_dome_rings[0][sn], out_roof_rings[0][sn], out_roof_rings[0][s])
        ).material_index = 5

    # 4. Vertical Elevator Shaft Launch Frame & Illuminated Rings (from BUNKER_FLOOR_Y to ROOF_Y + 0.8)
    #    Open entry arches at the base so riders drive straight into the updraft column!
    for i in range(6):
        ang = i * (2.0 * math.pi / 6.0) + math.pi / 6.0
        px = SHAFT_X + (SHAFT_R_IN + 0.45) * math.cos(ang)
        pz = SHAFT_Z + (SHAFT_R_IN + 0.45) * math.sin(ang)
        # Skip the two west-facing piers at ground level (leave 5.5 m tall entry gap)
        base_y = BUNKER_FLOOR_Y + (5.5 if math.cos(ang) < -0.2 else 0.0)
        h = (ROOF_Y + 0.8) - base_y
        add_frustum_gltf(bm, (px, base_y, pz), 0.48, 0.42, h, segs=6, mat_idx=5)

    # Glowing cyan energy rings ascending the vertical elevator shaft
    for ring_y_off in (0.12, 5.8, 11.4, 17.0, ROTUNDA_ROOF_OFFSET + 0.35):
        ry = BUNKER_FLOOR_Y + ring_y_off
        add_ring_gltf(bm, (SHAFT_X, ry, SHAFT_Z), SHAFT_R_IN - 0.15, SHAFT_R_IN + 0.55, 0.42, segs=18, mat_idx=6)

    # Glowing floor launch bullseye pad at the bottom of the elevator shaft
    add_frustum_gltf(bm, (SHAFT_X, BUNKER_FLOOR_Y, SHAFT_Z), SHAFT_R_IN - 0.3, SHAFT_R_IN - 0.5, 0.12, segs=16, mat_idx=5)
    add_ring_gltf(bm, (SHAFT_X, BUNKER_FLOOR_Y + 0.12, SHAFT_Z), 2.2, 3.6, 0.08, segs=16, mat_idx=6)
    add_ring_gltf(bm, (SHAFT_X, BUNKER_FLOOR_Y + 0.12, SHAFT_Z), 4.4, 4.9, 0.08, segs=16, mat_idx=7)

    # Surface Elevator Hatch Rim & Helipad Beacons on top of the mountain terrace (ROOF_Y)
    add_ring_gltf(bm, (SHAFT_X, ROOF_Y + 0.45, SHAFT_Z), SHAFT_R_IN, SHAFT_R_OUT + 0.8, 0.9, segs=18, mat_idx=5)
    add_ring_gltf(bm, (SHAFT_X, ROOF_Y + 0.92, SHAFT_Z), SHAFT_R_IN + 0.2, SHAFT_R_IN + 0.8, 0.16, segs=18, mat_idx=7)

    # 8 carved gothic dome ribs fanning across the rotunda ceiling
    for i in range(8):
        ang = (i + 0.5) * (2.0 * math.pi / 8.0)
        rx = BUNKER_X + (ROTUNDA_R_IN - 0.8) * math.cos(ang)
        rz = BUNKER_Z + (ROTUNDA_R_IN - 0.8) * math.sin(ang)
        add_frustum_gltf(bm, (rx, BUNKER_FLOOR_Y, rz), 1.35, 1.05, ROTUNDA_WALL_H + 5.8, segs=6, mat_idx=4)

    finalize_mesh("Collider_MegaCavern_RotundaAndShaft", bm, mat_list, smooth=False)


def build_turbo_bunker_garage(mats: dict[str, bpy.types.Material]) -> None:
    """Build the Sub-City Turbo Bunker Garage at (0, -280): armored hydraulic gate, cyan turntable bay, consoles."""
    bm = bmesh.new()
    mat_list = [
        mats["bunker_titanium"], # 0
        mats["bunker_steel"],    # 1
        mats["crystal_cyan"],    # 2
        mats["bunker_gold"],     # 3
        mats["floor_slate"],     # 4
    ]

    fy = BUNKER_FLOOR_Y

    # 1. Glowing Cyan Turntable Machine Bay right at GARAGE_ANCHORS["cavern_turbo_bunker"] = (0, -280)
    add_frustum_gltf(bm, (BUNKER_X, fy, BUNKER_Z), 7.2, 6.7, 0.24, segs=20, mat_idx=0)
    add_frustum_gltf(bm, (BUNKER_X, fy + 0.24, BUNKER_Z), 6.2, 6.0, 0.12, segs=20, mat_idx=4)
    add_ring_gltf(bm, (BUNKER_X, fy + 0.34, BUNKER_Z), 5.3, 6.0, 0.10, segs=20, mat_idx=2)
    add_ring_gltf(bm, (BUNKER_X, fy + 0.34, BUNKER_Z), 2.2, 2.75, 0.08, segs=16, mat_idx=3)
    # 4 directional titanium wheel-bay alignment tabs around turntable
    for i in range(4):
        ang = i * math.pi * 0.5 + math.pi * 0.25
        tx = BUNKER_X + 6.4 * math.cos(ang)
        tz = BUNKER_Z + 6.4 * math.sin(ang)
        add_box_gltf(bm, (tx, fy + 0.36, tz), (1.4, 0.32, 0.8), mat_idx=1, yaw_rad=ang)

    # 2. Armored Hydraulic Gate Piers & Overhead Illuminated Tech Gantry (framing the bay at x = ±10.5)
    for sign in (-1.0, 1.0):
        px = BUNKER_X + sign * 10.6
        # Heavy armored gate stanchions (North & South pair)
        for z_off in (-3.6, 3.6):
            add_box_gltf(bm, (px, fy + 4.4, BUNKER_Z + z_off), (2.2, 8.8, 1.8), mat_idx=0)
            # Glowing vertical cyan light strip inlaid on inner face
            add_box_gltf(
                bm,
                (px - sign * 1.12, fy + 4.4, BUNKER_Z + z_off),
                (0.14, 7.2, 0.35),
                mat_idx=2,
            )
            # Gold hazard bumper collar at base
            add_box_gltf(bm, (px, fy + 0.55, BUNKER_Z + z_off), (2.5, 1.1, 2.1), mat_idx=3)
        # Angled hydraulic blast-door piston cylinders connecting pier pairs
        add_box_gltf(
            bm,
            (px, fy + 8.9, BUNKER_Z),
            (2.6, 1.4, 9.6),
            mat_idx=0,
        )
        add_frustum_gltf(bm, (px - sign * 1.3, fy + 6.8, BUNKER_Z), 0.45, 0.38, 2.2, segs=8, mat_idx=1)
        # Recessed raised hydraulic blast-door shutter leaves overhead
        add_box_gltf(
            bm,
            (px - sign * 1.8, fy + 8.3, BUNKER_Z),
            (3.0, 0.65, 6.2),
            mat_idx=1,
            roll_rad=sign * 0.28,
        )

    # Sleek overhead illuminated tech hangar bridge beam spanning x = -11.5..+11.5 at y = fy + 9.6
    add_box_gltf(bm, (BUNKER_X, fy + 9.6, BUNKER_Z), (23.6, 1.3, 3.8), mat_idx=0)
    add_box_gltf(bm, (BUNKER_X, fy + 8.92, BUNKER_Z), (18.5, 0.16, 1.6), mat_idx=2)
    add_box_gltf(bm, (BUNKER_X, fy + 10.35, BUNKER_Z), (14.0, 0.45, 0.7), mat_idx=3)

    # 3. Diagnostic Tech Consoles & Energy Charge Pylons flanking the West & NW bunker bay
    for cx, cz, yaw in (
        (BUNKER_X - 15.5, BUNKER_Z - 7.5, -0.55),
        (BUNKER_X - 16.5, BUNKER_Z + 8.0, 0.55),
        (BUNKER_X + 15.5, BUNKER_Z - 8.5, 2.55),
    ):
        add_box_gltf(bm, (cx, fy + 1.3, cz), (3.2, 2.6, 1.3), mat_idx=0, yaw_rad=yaw)
        add_box_gltf(bm, (cx, fy + 2.1, cz), (2.5, 0.85, 1.4), mat_idx=2, yaw_rad=yaw)
        add_box_gltf(bm, (cx, fy + 0.25, cz), (3.6, 0.5, 1.7), mat_idx=3, yaw_rad=yaw)

    # Glowing floor guidance chevrons from Turntable toward the Vertical Elevator Shaft
    for k in range(3):
        t = (k + 1) / 4.0
        gx = lerp(BUNKER_X + 4.5, SHAFT_X - 3.5, t)
        gz = lerp(BUNKER_Z + 2.5, SHAFT_Z - 2.5, t)
        add_box_gltf(bm, (gx, fy + 0.06, gz), (1.1, 0.08, 2.4), mat_idx=2, yaw_rad=-0.62)

    finalize_mesh(
        "Garage_Cavern_TurboBunker",
        bm,
        mat_list,
        smooth=False,
        extras={
            "garage_id": "cavern_turbo_bunker",
            "biome": "cavern",
            "turntable_radius": 6.2,
        },
    )


# ---------------------------------------------------------------------------
# 3. South Metro Branch & Monumental Carved Stone Hillside Portals (W / E / S)
# ---------------------------------------------------------------------------


def build_south_branch_and_portals(mats: dict[str, bpy.types.Material]) -> None:
    """Build the vaulted South City Metro branch + monumental carved stone West, East, and South hillside portals."""
    bm = bmesh.new()
    mat_list = [
        mats["floor_slate"],    # 0
        mats["stone_dark"],     # 1
        mats["mountain_rock"],  # 2
        mats["mountain_moss"],  # 3
        mats["stone_rib"],      # 4
        mats["crystal_cyan"],   # 5
        mats["crystal_amethyst"], # 6
        mats["crystal_emerald"],  # 7
        mats["bunker_gold"],    # 8
    ]

    # --- A. South Metro Branch (z = -253..-240 vaulted tunnel + -240..-218 plaza apron) ---
    z_stops = [SOUTH_BRANCH_Z_START, -246.5, SOUTH_BRANCH_Z_END]
    t_s = [0.0, 0.16, 0.33, 0.50, 0.67, 0.84, 1.0]
    in_rings, out_rings = [], []
    for zi_idx, z in enumerate(z_stops):
        fy = south_branch_floor_y(z)
        in_r, out_r = [], []
        for ti, t in enumerate(t_s):
            xi_off, yi_off = arch_inner_profile(t, SOUTH_HALF_W, SOUTH_WALL_H, SOUTH_CROWN_H)
            in_r.append(bm.verts.new(g2b(BUNKER_X + xi_off, fy + yi_off, z)))
            s = (t - 0.5) * 2.0
            xo_off = s * (SOUTH_HALF_W + 9.5)
            th = terrain_height(BUNKER_X + xo_off, z)
            if ti in (0, len(t_s) - 1):
                yo = th - 4.0
            else:
                yo = max(fy + (SOUTH_CROWN_H + 3.8) * (math.cos(s * math.pi * 0.5) ** 0.78), fy + yi_off + 2.0, th + 1.0)
            out_r.append(bm.verts.new(g2b(BUNKER_X + xo_off, yo, z)))
        in_rings.append(in_r)
        out_rings.append(out_r)

    for zi_idx in range(len(z_stops) - 1):
        for ti in range(len(t_s) - 1):
            bm.faces.new((in_rings[zi_idx][ti], in_rings[zi_idx + 1][ti], in_rings[zi_idx + 1][ti + 1], in_rings[zi_idx][ti + 1])).material_index = 1
            f_out = bm.faces.new((out_rings[zi_idx][ti], out_rings[zi_idx][ti + 1], out_rings[zi_idx + 1][ti + 1], out_rings[zi_idx + 1][ti]))
            f_out.material_index = 3 if (2 <= ti <= 3) else 2
        bm.faces.new((in_rings[zi_idx][0], out_rings[zi_idx][0], out_rings[zi_idx + 1][0], in_rings[zi_idx + 1][0])).material_index = 2
        bm.faces.new((in_rings[zi_idx][-1], in_rings[zi_idx + 1][-1], out_rings[zi_idx + 1][-1], out_rings[zi_idx][-1])).material_index = 2
    # South portal face rim
    for ti in range(len(t_s) - 1):
        bm.faces.new((in_rings[-1][ti], out_rings[-1][ti], out_rings[-1][ti + 1], in_rings[-1][ti + 1])).material_index = 4

    # South branch roadbed + terrain-blended plaza apron (z = -256..-218)
    s_zs = [-256.0, -248.0, SOUTH_BRANCH_Z_END, -229.0, SOUTH_APRON_Z_END]
    s_ws = [SOUTH_HALF_W + 0.5, SOUTH_HALF_W + 0.5, SOUTH_HALF_W + 0.8, 11.8, 14.2]
    s_top, s_bot = [], []
    for z, w in zip(s_zs, s_ws):
        is_end = (z == SOUTH_APRON_Z_END)
        row_t, row_b = [], []
        for x_off in (-w, -w * 0.5, 0.0, w * 0.5, w):
            th = terrain_height(x_off, z)
            y = (th + 0.04) if is_end else max(south_branch_floor_y(z), th + 0.18)
            row_t.append(bm.verts.new(g2b(x_off, y, z)))
            row_b.append(bm.verts.new(g2b(x_off, th - 3.2, z)))
        s_top.append(row_t)
        s_bot.append(row_b)
    for i in range(len(s_zs) - 1):
        for j in range(4):
            bm.faces.new((s_top[i][j], s_top[i][j + 1], s_top[i + 1][j + 1], s_top[i + 1][j])).material_index = 0
        bm.faces.new((s_top[i][0], s_top[i + 1][0], s_bot[i + 1][0], s_bot[i][0])).material_index = 4
        bm.faces.new((s_top[i][-1], s_bot[i][-1], s_bot[i + 1][-1], s_top[i + 1][-1])).material_index = 4

    # --- B. Monumental Carved Stone Portals (West Forest, East Volcano, South City) ---
    def add_monumental_portal(
        cx: float,
        cy: float,
        cz: float,
        hw: float,
        crown_h: float,
        yaw_rad: float,
        mat_crystal_accent: int,
    ) -> None:
        """Build a monumental carved stone hillside archway with wing-walls, keystone, and obelisk crystals."""
        # Local portal frame: +U = along portal width, +V = outward normal from tunnel
        cu, su = math.cos(yaw_rad), math.sin(yaw_rad)

        def to_world(u: float, y_off: float, v: float) -> tuple[float, float, float]:
            wx = cx + u * cu + v * su
            wz = cz - u * su + v * cu
            return (wx, cy + y_off, wz)

        # Twin massive stepped stone flanking pylons grounded -4 m below terrain
        for side in (-1.0, 1.0):
            px, _, pz = to_world(side * (hw + 2.2), 0.0, 0.8)
            base_y = terrain_height(px, pz) - 4.0
            pylon_h = (cy + crown_h + 2.5) - base_y
            add_box_gltf(bm, (px, base_y + pylon_h * 0.5, pz), (4.2, pylon_h, 4.6), mat_idx=4, yaw_rad=yaw_rad)
            # Crown capital & glowing crystal obelisk atop each pylon
            add_box_gltf(bm, (px, cy + crown_h + 2.8, pz), (5.0, 1.1, 5.2), mat_idx=4, yaw_rad=yaw_rad)
            add_crystal_shard(
                bm,
                (px, cy + crown_h + 3.2, pz),
                (side * 0.14 * cu, 1.0, -side * 0.14 * su),
                length=6.2,
                radius=1.05,
                mat_idx=mat_crystal_accent,
                sides=6,
            )
            # Flared carved hillside wing-wall extending outward into terrain
            wx, _, wz = to_world(side * (hw + 6.4), 0.0, 6.2)
            w_base = terrain_height(wx, wz) - 4.0
            w_top = cy + 6.2
            add_box_gltf(
                bm,
                (wx, 0.5 * (w_base + w_top), wz),
                (2.6, max(2.0, w_top - w_base), 11.0),
                mat_idx=4,
                yaw_rad=yaw_rad - side * 0.42,
            )

        # Monumental carved stone arch lintel & glowing metro crest
        lx, ly, lz = to_world(0.0, crown_h + 1.4, 0.8)
        add_box_gltf(bm, (lx, ly, lz), (hw * 2.0 + 7.2, 3.2, 4.2), mat_idx=4, yaw_rad=yaw_rad)
        # Glowing cyan/gold metro crest bar & central diamond keystone crystal
        kx, ky, kz = to_world(0.0, crown_h + 1.4, 2.95)
        add_box_gltf(bm, (kx, ky, kz), (hw * 1.45, 0.65, 0.35), mat_idx=8, yaw_rad=yaw_rad)
        add_crystal_shard(
            bm,
            to_world(0.0, crown_h + 2.8, 1.6),
            (0.0, 1.0, 0.0),
            length=4.5,
            radius=1.15,
            mat_idx=5,
            sides=6,
        )

    # West Portal (facing -X, yaw = -pi/2 so +V points to -X)
    add_monumental_portal(
        CORRIDOR_X_MIN, corridor_floor_y(CORRIDOR_X_MIN), BUNKER_Z, CORRIDOR_HALF_W, CORRIDOR_CROWN_H, -math.pi * 0.5, 7
    )
    # East Portal (facing +X, yaw = +pi/2 so +V points to +X)
    add_monumental_portal(
        CORRIDOR_X_MAX, corridor_floor_y(CORRIDOR_X_MAX), BUNKER_Z, CORRIDOR_HALF_W, CORRIDOR_CROWN_H, math.pi * 0.5, 6
    )
    # South Portal (facing +Z, yaw = 0 so +V points to +Z)
    add_monumental_portal(
        BUNKER_X, south_branch_floor_y(SOUTH_BRANCH_Z_END), SOUTH_BRANCH_Z_END, SOUTH_HALF_W, SOUTH_CROWN_H, 0.0, 5
    )

    finalize_mesh("Collider_MegaCavern_SouthAndPortals", bm, mat_list, smooth=False)


# ---------------------------------------------------------------------------
# 4. Amethyst Secret Treasure Chamber + Breakable Cracked-Crystal Wall
# ---------------------------------------------------------------------------


def build_amethyst_secret_vault(mats: dict[str, bpy.types.Material]) -> None:
    """Build the shimmering northern amethyst treasure geode chamber behind the breakable crystal wall."""
    bm = bmesh.new()
    mat_list = [
        mats["floor_slate"],      # 0
        mats["stone_dark"],       # 1
        mats["mountain_rock"],    # 2
        mats["mountain_moss"],    # 3
        mats["stone_rib"],        # 4
        mats["crystal_amethyst"], # 5
        mats["bunker_gold"],      # 6
        mats["crystal_cyan"],     # 7
    ]

    fy = VAULT_FLOOR_Y
    # Floor slab + smooth entry step from BUNKER_FLOOR_Y up to VAULT_FLOOR_Y
    add_box_gltf(bm, (BUNKER_X, fy - 2.2, 0.5 * (VAULT_WALL_Z + VAULT_BACK_Z)), (VAULT_HALF_X * 2.0 + 2.0, 4.4, abs(VAULT_BACK_Z - VAULT_WALL_Z) + 2.0), mat_idx=0)
    # Beveled ramp apron bridging bunker floor to vault floor through the doorway
    add_box_gltf(bm, (BUNKER_X, 0.5 * (BUNKER_FLOOR_Y + fy) - 0.15, VAULT_WALL_Z + 1.5), (VAULT_MOUTH_HW * 2.0, 0.85, 4.2), mat_idx=4, pitch_rad=0.14)

    # Vaulted amethyst geode shell (extruded along Z from VAULT_WALL_Z to VAULT_BACK_Z)
    z_stops = [VAULT_WALL_Z, VAULT_WALL_Z - 7.5, VAULT_WALL_Z - 15.0, VAULT_BACK_Z]
    t_s = [0.0, 0.18, 0.34, 0.50, 0.66, 0.82, 1.0]
    in_r_list, out_r_list = [], []
    for z in z_stops:
        ir, or_ = [], []
        for ti, t in enumerate(t_s):
            xi, yi = arch_inner_profile(t, VAULT_HALF_X, 4.2, VAULT_CROWN_H)
            ir.append(bm.verts.new(g2b(BUNKER_X + xi, fy + yi, z)))
            s = (t - 0.5) * 2.0
            xo = s * (VAULT_HALF_X + 10.5)
            th = terrain_height(BUNKER_X + xo, z)
            if ti in (0, len(t_s) - 1):
                yo = th - 4.0
            else:
                yo = max(fy + (VAULT_CROWN_H + 4.0) * (math.cos(s * math.pi * 0.5) ** 0.78), fy + yi + 2.2, th + 1.2)
            or_.append(bm.verts.new(g2b(BUNKER_X + xo, yo, z)))
        in_r_list.append(ir)
        out_r_list.append(or_)

    for zi in range(len(z_stops) - 1):
        for ti in range(len(t_s) - 1):
            bm.faces.new((in_r_list[zi][ti], in_r_list[zi][ti + 1], in_r_list[zi + 1][ti + 1], in_r_list[zi + 1][ti])).material_index = 1
            f_out = bm.faces.new((out_r_list[zi][ti], out_r_list[zi + 1][ti], out_r_list[zi + 1][ti + 1], out_r_list[zi][ti + 1]))
            f_out.material_index = 3 if (2 <= ti <= 3) else 2
    # Solid closed north back wall + exterior slope
    back_c_in = bm.verts.new(g2b(BUNKER_X, fy + 4.5, VAULT_BACK_Z))
    back_c_out = bm.verts.new(g2b(BUNKER_X, terrain_height(BUNKER_X, VAULT_BACK_Z - 9.0) - 3.5, VAULT_BACK_Z - 9.0))
    for ti in range(len(t_s) - 1):
        bm.faces.new((in_r_list[-1][ti], in_r_list[-1][ti + 1], back_c_in)).material_index = 1
        bm.faces.new((out_r_list[-1][ti], back_c_out, out_r_list[-1][ti + 1])).material_index = 2
    bm.faces.new((in_r_list[-1][0], back_c_in, in_r_list[-1][-1])).material_index = 1

    # Raised hexagonal Amethyst & Gold Treasure Pedestal inside the chamber
    ped_z = VAULT_WALL_Z - 13.5  # -317.5
    add_frustum_gltf(bm, (BUNKER_X, fy, ped_z), 5.6, 4.6, 0.55, segs=6, mat_idx=4)
    add_frustum_gltf(bm, (BUNKER_X, fy + 0.55, ped_z), 3.6, 3.2, 0.20, segs=6, mat_idx=5)
    add_ring_gltf(bm, (BUNKER_X, fy + 0.72, ped_z), 2.8, 3.4, 0.12, segs=6, mat_idx=6)

    # Shimmering amethyst crystal clusters framing the secret vault interior
    vault_crystals = [
        (-10.5, fy, VAULT_WALL_Z - 5.5, (0.45, 0.88, 0.12), 1.25, 5, 11),
        (10.5, fy, VAULT_WALL_Z - 5.5, (-0.45, 0.88, 0.12), 1.25, 5, 12),
        (-11.2, fy, VAULT_WALL_Z - 14.0, (0.50, 0.85, 0.15), 1.45, 5, 13),
        (11.2, fy, VAULT_WALL_Z - 14.0, (-0.50, 0.85, 0.15), 1.45, 5, 14),
        (-6.2, fy, VAULT_BACK_Z + 2.2, (0.25, 0.90, 0.35), 1.55, 5, 15),
        (6.2, fy, VAULT_BACK_Z + 2.2, (-0.25, 0.90, 0.35), 1.55, 5, 16),
        (0.0, fy + 0.4, VAULT_BACK_Z + 1.8, (0.0, 0.94, 0.32), 1.85, 7, 17),
    ]
    for cx, cy, cz, cdir, sc, m_c, sd in vault_crystals:
        add_crystal_cluster(bm, (cx, cy, cz), cdir, sc, m_c, 1, sd, shard_count=3)

    finalize_mesh("Collider_MegaCavern_AmethystVault", bm, mat_list, smooth=False)


def build_breakable_crystal_wall(mats: dict[str, bpy.types.Material]) -> None:
    """Build the Breakable Cracked-Crystal Secret Vault Wall as its own named destructible mesh."""
    bm = bmesh.new()
    mat_list = [
        mats["crystal_amethyst"], # 0 - fractured amethyst crystal blocks
        mats["crack_glow"],       # 1 - blazing golden-white weak-point crack veins
        mats["stone_rib"],        # 2 - doorway keystone trim
    ]

    fy = BUNKER_FLOOR_Y
    z0 = VAULT_WALL_Z + 0.4  # -303.6

    # Interlocking faceted amethyst crystal slabs sealing the 14 m x 9.2 m vault mouth
    blocks = [
        (-4.6, 2.3, 4.6, 4.6, 2.1, 0.04),
        (0.0, 2.5, 4.8, 5.0, 2.3, -0.03),
        (4.6, 2.3, 4.6, 4.6, 2.1, -0.05),
        (-4.4, 6.8, 4.8, 4.5, 2.0, -0.04),
        (0.1, 7.1, 4.9, 4.6, 2.2, 0.05),
        (4.5, 6.8, 4.8, 4.5, 2.0, 0.03),
    ]
    for bx, by_off, sx, sy, sz, yaw in blocks:
        add_box_gltf(bm, (BUNKER_X + bx, fy + by_off, z0), (sx, sy, sz), mat_idx=0, yaw_rad=yaw)

    # Jagged crystal shards erupting out of the sealed wall face
    for sx, sy_off, dir_v, ln in (
        (-5.2, 1.8, (0.25, 0.55, 0.80), 3.4),
        (-1.8, 4.8, (-0.18, 0.35, 0.92), 3.1),
        (2.4, 3.2, (0.22, 0.42, 0.88), 3.5),
        (5.0, 6.2, (-0.28, 0.50, 0.82), 3.2),
        (0.0, 7.6, (0.0, 0.30, 0.95), 2.8),
    ):
        add_crystal_shard(bm, (BUNKER_X + sx, fy + sy_off, z0 + 0.6), dir_v, ln, 0.65, mat_idx=0, sides=5)

    # Blazing golden-white fracture cracks zig-zagging across both faces (unmistakable breakable visual cue!)
    cracks = [
        (-2.2, 4.8, 0.32, 6.8, 0.38, 0.24),
        (2.1, 4.6, 0.32, 6.6, 0.38, -0.26),
        (0.0, 4.9, 9.6, 0.34, 0.38, 0.08),
        (-3.6, 2.6, 4.2, 0.28, 0.38, -0.48),
        (3.4, 6.4, 4.2, 0.28, 0.38, 0.44),
    ]
    for cx, cy_off, sx, sy, sz, roll in cracks:
        add_box_gltf(bm, (BUNKER_X + cx, fy + cy_off, z0 + 1.05), (sx, sy, sz), mat_idx=1, roll_rad=roll)
        add_box_gltf(bm, (BUNKER_X + cx, fy + cy_off, z0 - 1.05), (sx, sy, sz), mat_idx=1, roll_rad=roll)

    finalize_mesh(
        "Destructible_MegaCavern_CrystalVaultWall",
        bm,
        mat_list,
        smooth=False,
        extras={
            "destructible_id": "Destructible_MegaCavern_CrystalVaultWall",
            "biome": "cavern",
            "hp": 45.0,
            "reveals": "amethyst_secret_vault",
        },
    )


# ---------------------------------------------------------------------------
# 5. Upper Crystal Mezzanine, Switch-Activated Energy Shortcut Bridge & Switch
# ---------------------------------------------------------------------------


def build_mezzanine_and_energy_bridge(mats: dict[str, bpy.types.Material]) -> None:
    """Build the West/East Mezzanine decks + ramps, toggleable Energy Shortcut Bridge, and Switch Pad."""
    # --- A. Static Mezzanine Ramps & End Decks ---
    bm_m = bmesh.new()
    m_mats = [
        mats["stone_rib"],    # 0
        mats["floor_slate"],  # 1
        mats["crystal_cyan"], # 2
        mats["bunker_gold"],  # 3
    ]

    for sign in (-1.0, 1.0):
        # Upper stone landing deck at x = sign * [18..26]
        dx_c = sign * 22.0
        add_box_gltf(bm_m, (dx_c, BRIDGE_Y - 0.45, BRIDGE_Z), (8.2, 0.9, BRIDGE_HALF_W * 2.0 + 0.6), mat_idx=1)
        # Support columns grounding the upper landing deck to the rotunda floor
        for cx in (sign * 19.0, sign * 25.0):
            h = BRIDGE_Y - 0.9 - BUNKER_FLOOR_Y
            add_frustum_gltf(bm_m, (cx, BUNKER_FLOOR_Y, BRIDGE_Z), 0.72, 0.56, h, segs=6, mat_idx=0)
        # Holo-emitter emitter arch at the bridge abutment (x = ±18)
        for z_side in (-BRIDGE_HALF_W - 0.25, BRIDGE_HALF_W + 0.25):
            add_box_gltf(bm_m, (sign * BRIDGE_X_HALF, BRIDGE_Y + 1.1, BRIDGE_Z + z_side), (0.85, 2.2, 0.65), mat_idx=0)
            add_box_gltf(bm_m, (sign * BRIDGE_X_HALF, BRIDGE_Y + 1.5, BRIDGE_Z + z_side), (0.95, 0.75, 0.75), mat_idx=2)

        # Sloped launch/landing ramp connecting x = ±26 (BRIDGE_Y) down to x = ±58 (corridor_floor_y)
        x_hi = sign * MEZZ_DECK_X
        x_lo = sign * MEZZ_RAMP_OUT_X
        y_hi = BRIDGE_Y
        y_lo = corridor_floor_y(x_lo)
        hw = BRIDGE_HALF_W
        # Build clean wedge prism ramp
        z0, z1 = BRIDGE_Z - hw, BRIDGE_Z + hw
        v_hi0 = bm_m.verts.new(g2b(x_hi, y_hi, z0))
        v_hi1 = bm_m.verts.new(g2b(x_hi, y_hi, z1))
        v_lo0 = bm_m.verts.new(g2b(x_lo, y_lo + 0.04, z0))
        v_lo1 = bm_m.verts.new(g2b(x_lo, y_lo + 0.04, z1))
        vb_hi0 = bm_m.verts.new(g2b(x_hi, corridor_floor_y(x_hi) - 0.2, z0))
        vb_hi1 = bm_m.verts.new(g2b(x_hi, corridor_floor_y(x_hi) - 0.2, z1))
        vb_lo0 = bm_m.verts.new(g2b(x_lo, y_lo - 0.25, z0))
        vb_lo1 = bm_m.verts.new(g2b(x_lo, y_lo - 0.25, z1))
        quads = [
            ((v_hi0, v_hi1, v_lo1, v_lo0), 1),
            ((v_hi0, v_lo0, vb_lo0, vb_hi0), 0),
            ((v_hi1, vb_hi1, vb_lo1, v_lo1), 0),
            ((v_hi0, vb_hi0, vb_hi1, v_hi1), 0),
        ]
        for q, mi in quads:
            bm_m.faces.new(q if sign > 0 else tuple(reversed(q))).material_index = mi
        # Glowing cyan edge strips along the mezzanine ramp
        mid_x = 0.5 * (x_hi + x_lo)
        mid_y = 0.5 * (y_hi + y_lo) + 0.08
        ramp_len = math.hypot(x_hi - x_lo, y_hi - y_lo)
        slope_ang = math.atan2(y_hi - y_lo, abs(x_hi - x_lo)) * (-sign)
        for z_e in (z0 + 0.25, z1 - 0.25):
            add_box_gltf(bm_m, (mid_x, mid_y, z_e), (ramp_len, 0.10, 0.26), mat_idx=2, roll_rad=slope_ang)

    finalize_mesh("Collider_MegaCavern_Mezzanine", bm_m, m_mats, smooth=False)

    # --- B. Toggleable Switch-Activated Energy Shortcut Bridge (x = -18..+18, y = BRIDGE_Y) ---
    bm_b = bmesh.new()
    b_mats = [
        mats["energy_bridge"], # 0
        mats["bunker_gold"],   # 1
        mats["crystal_cyan"],  # 2
    ]
    # Main glowing holo-energy bridge deck
    add_box_gltf(bm_b, (BUNKER_X, BRIDGE_Y - 0.14, BRIDGE_Z), (BRIDGE_X_HALF * 2.0, 0.28, BRIDGE_HALF_W * 2.0), mat_idx=0)
    # Glowing low side energy guide rails
    for z_side in (-BRIDGE_HALF_W + 0.15, BRIDGE_HALF_W - 0.15):
        add_box_gltf(bm_b, (BUNKER_X, BRIDGE_Y + 0.28, BRIDGE_Z + z_side), (BRIDGE_X_HALF * 2.0, 0.36, 0.24), mat_idx=2)
    # Pulsing gold energy chevron ribs spaced across the 36 m span
    for rx in (-13.5, -7.5, -1.5, 4.5, 10.5, 15.0):
        add_box_gltf(bm_b, (rx, BRIDGE_Y + 0.03, BRIDGE_Z), (1.1, 0.08, BRIDGE_HALF_W * 1.65), mat_idx=1)

    finalize_mesh(
        "Bridge_MegaCavern_EnergyShortcut",
        bm_b,
        b_mats,
        smooth=False,
        extras={
            "bridge_id": "Bridge_MegaCavern_EnergyShortcut",
            "switch_id": "Switch_MegaCavern_EnergyBridge",
            "biome": "cavern",
        },
    )

    # --- C. Floor Activation Switch & Glowing Power Conduit ---
    bm_s = bmesh.new()
    s_mats = [
        mats["bunker_titanium"], # 0
        mats["switch_pad"],      # 1
        mats["bunker_gold"],     # 2
    ]
    sw_x = -34.0
    sw_z = BUNKER_Z + 8.0  # -272.0
    sw_y = corridor_floor_y(sw_x)
    add_frustum_gltf(bm_s, (sw_x, sw_y, sw_z), 2.5, 2.2, 0.26, segs=8, mat_idx=0)
    add_frustum_gltf(bm_s, (sw_x, sw_y + 0.26, sw_z), 1.85, 1.75, 0.16, segs=8, mat_idx=1)
    add_ring_gltf(bm_s, (sw_x, sw_y + 0.34, sw_z), 1.9, 2.35, 0.14, segs=8, mat_idx=2)
    # Illuminated beacon pylon beside the pressure pad
    add_box_gltf(bm_s, (sw_x, sw_y + 2.2, sw_z + 2.6), (0.85, 4.4, 0.85), mat_idx=0)
    add_crystal_shard(bm_s, (sw_x, sw_y + 4.3, sw_z + 2.6), (0.0, 1.0, 0.0), 1.9, 0.45, mat_idx=1, sides=5)

    # Glowing power conduit strip running from the switch pad north to the West Bridge Holo-Emitter
    add_box_gltf(bm_s, (sw_x + 7.5, sw_y + 0.04, sw_z - 9.2), (16.5, 0.06, 0.36), mat_idx=1, yaw_rad=-0.82)

    finalize_mesh(
        "Switch_MegaCavern_EnergyBridge",
        bm_s,
        s_mats,
        smooth=False,
        extras={
            "switch_id": "Switch_MegaCavern_EnergyBridge",
            "target_node": "Bridge_MegaCavern_EnergyShortcut",
            "biome": "cavern",
        },
    )


# ---------------------------------------------------------------------------
# 6. Glowing Crystal Cathedral Pillars & Stalactite Clusters
# ---------------------------------------------------------------------------


def build_cathedral_crystals(mats: dict[str, bpy.types.Material]) -> None:
    """Populate the 360 m corridor, rotunda, and portals with towering cyan, amethyst, and emerald crystal pillars."""
    bm = bmesh.new()
    mat_list = [
        mats["crystal_cyan"],     # 0
        mats["crystal_amethyst"], # 1
        mats["crystal_emerald"],  # 2
        mats["stone_dark"],       # 3
    ]

    # Alternating glowing crystal clusters along North & South cathedral walls (outside the roadway clearance)
    corridor_xs = [-168.0, -144.0, -120.0, -96.0, -72.0, -48.0, 48.0, 72.0, 96.0, 120.0, 144.0, 168.0]
    for idx, x in enumerate(corridor_xs):
        fy = corridor_floor_y(x)
        mat_n = idx % 3
        mat_s = (idx + 1) % 3
        # North wall cluster (lean slightly south into corridor, clear of mezzanine ramp on -58..-26)
        if not (-60.0 <= x <= -26.0 or 26.0 <= x <= 60.0):
            add_crystal_cluster(
                bm,
                (x, fy, BUNKER_Z - CORRIDOR_HALF_W + 0.8),
                (0.08, 0.94, 0.32),
                scale=1.35 + 0.25 * (idx % 2),
                mat_crystal=mat_n,
                mat_rock=3,
                seed=idx * 7 + 3,
                shard_count=3,
            )
        # South wall cluster (lean slightly north into corridor)
        add_crystal_cluster(
            bm,
            (x, fy, BUNKER_Z + CORRIDOR_HALF_W - 0.8),
            (-0.08, 0.94, -0.32),
            scale=1.35 + 0.25 * ((idx + 1) % 2),
            mat_crystal=mat_s,
            mat_rock=3,
            seed=idx * 11 + 5,
            shard_count=3,
        )
        # Hanging overhead ceiling crystal stalactites every second station
        if idx % 2 == 0:
            add_crystal_shard(
                bm,
                (x, fy + CORRIDOR_CROWN_H - 0.3, BUNKER_Z + (3.6 if idx % 4 == 0 else -3.6)),
                (0.0, -1.0, 0.0),
                length=3.4,
                radius=0.58,
                mat_idx=(idx + 2) % 3,
                sides=5,
            )

    # Grand crystal clusters around the Central Rotunda perimeter piers
    rotunda_angles = [0.62, 1.05, 2.08, 2.52, -2.48, -2.02, -1.12, -0.62]
    for i, ang in enumerate(rotunda_angles):
        cx = BUNKER_X + (ROTUNDA_R_IN - 2.0) * math.cos(ang)
        cz = BUNKER_Z + (ROTUNDA_R_IN - 2.0) * math.sin(ang)
        add_crystal_cluster(
            bm,
            (cx, BUNKER_FLOOR_Y, cz),
            (-0.32 * math.cos(ang), 0.92, -0.32 * math.sin(ang)),
            scale=1.55,
            mat_crystal=i % 3,
            mat_rock=3,
            seed=200 + i * 13,
            shard_count=3,
        )

    # Portal approach sentinel crystal clusters outside West, East, and South entrances
    portal_sentinels = [
        (-196.0, BUNKER_Z - 14.5, (0.18, 0.95, 0.24), 1.6, 2, 301),
        (-196.0, BUNKER_Z + 14.5, (0.18, 0.95, -0.24), 1.6, 0, 302),
        (196.0, BUNKER_Z - 14.5, (-0.18, 0.95, 0.24), 1.6, 1, 303),
        (196.0, BUNKER_Z + 14.5, (-0.18, 0.95, -0.24), 1.6, 0, 304),
        (-12.5, SOUTH_BRANCH_Z_END + 10.0, (0.22, 0.95, -0.18), 1.45, 0, 305),
        (12.5, SOUTH_BRANCH_Z_END + 10.0, (-0.22, 0.95, -0.18), 1.45, 2, 306),
    ]
    for sx, sz, sdir, sc, m_c, sd in portal_sentinels:
        add_crystal_cluster(bm, (sx, terrain_height(sx, sz) - 0.1, sz), sdir, sc, m_c, 3, sd, shard_count=3)

    finalize_mesh("Props_MegaCavern_CrystalPillars", bm, mat_list, smooth=False)


# ---------------------------------------------------------------------------
# 7. Gameplay Manifest & Interactive Nodes (Boosts, Ramps, Rails, Cannons, Spawns)
# ---------------------------------------------------------------------------


def build_manifest_spec() -> dict[str, Any]:
    """Build the authoritative glTF +Y up interactive manifest for tools/mega_island/cavern.json."""

    # 1. Garages (anchored directly to GARAGE_ANCHORS["cavern_turbo_bunker"])
    garages = [
        {
            "id": "cavern_turbo_bunker",
            "node": "Garage_Cavern_TurboBunker",
            "name": "Sub-City Turbo Bunker Garage",
            "biome": "cavern",
            "position": [BUNKER_X, round(BUNKER_FLOOR_Y + 0.36, 3), BUNKER_Z],
            "radius": 6.2,
            "heading_deg": 180.0,
            "has_turntable": True,
            "has_turbo_charge_pad": True,
            "elevator_updraft_id": "Updraft_MegaCavern_ElevatorShaft",
        }
    ]

    # 2. Star Launch Cannons on the Surface Mountain Summit Terrace beside the Elevator Hatch
    cannons = [
        {
            "id": "Cannon_MegaCavern_GlacierVent",
            "node": "Cannon_MegaCavern_GlacierVent",
            "biome": "cavern",
            "position": [BUNKER_X - 6.0, round(ROOF_Y + 1.1, 3), BUNKER_Z - 12.0],
            "direction": [0.0, 0.56, -0.8285],
            "launch_velocity": 68.0,
            "target_biome": "glacier",
        },
        {
            "id": "Cannon_MegaCavern_CityExpress",
            "node": "Cannon_MegaCavern_CityExpress",
            "biome": "cavern",
            "position": [BUNKER_X - 6.0, round(ROOF_Y + 1.1, 3), BUNKER_Z + 12.0],
            "direction": [0.0, 0.52, 0.8542],
            "launch_velocity": 66.0,
            "target_biome": "city",
        },
    ]

    # 3. Glowing Boost-Chevron Lane + Turbo Bunker Charge Pad + South/Vault Exits
    boost_pads: list[dict[str, Any]] = []
    for idx, bx in enumerate((-148.0, -98.0, -48.0, 48.0, 98.0, 148.0), start=1):
        boost_pads.append(
            {
                "id": f"BoostPad_MegaCavern_Lane_{idx:02d}",
                "biome": "cavern",
                "position": [bx, round(corridor_floor_y(bx) + 0.08, 3), BUNKER_Z],
                "size": [10.0, 0.16, 6.2],
                "impulse": 28.0,
                "direction": [1.0, 0.0, 0.0],
            }
        )
    boost_pads.extend(
        [
            {
                "id": "BoostPad_MegaCavern_TurboBunker",
                "biome": "cavern",
                "position": [BUNKER_X, round(BUNKER_FLOOR_Y + 0.08, 3), BUNKER_Z + 11.5],
                "size": [6.5, 0.16, 7.8],
                "impulse": 30.0,
                "direction": [0.0, 0.0, 1.0],
            },
            {
                "id": "BoostPad_MegaCavern_SouthMetro",
                "biome": "cavern",
                "position": [BUNKER_X, round(south_branch_floor_y(-247.0) + 0.08, 3), -247.0],
                "size": [6.5, 0.16, 8.2],
                "impulse": 27.0,
                "direction": [0.0, 0.0, 1.0],
            },
            {
                "id": "BoostPad_MegaCavern_VaultExit",
                "biome": "cavern",
                "position": [BUNKER_X, round(VAULT_FLOOR_Y + 0.08, 3), VAULT_WALL_Z - 5.5],
                "size": [5.5, 0.16, 6.5],
                "impulse": 26.0,
                "direction": [0.0, 0.0, 1.0],
            },
        ]
    )

    # 4. Ramps (Mezzanine Bridge Approaches + South Portal City Launch)
    south_ramp_z = -224.0
    south_ramp_y = max(south_branch_floor_y(south_ramp_z), terrain_height(0.0, south_ramp_z))
    ramps = [
        {
            "id": "Ramp_MegaCavern_WestMezzanine",
            "biome": "cavern",
            "position": [-42.0, round(0.5 * (corridor_floor_y(-58.0) + BRIDGE_Y), 3), BRIDGE_Z],
            "size": [32.0, round(BRIDGE_Y - corridor_floor_y(-58.0), 3), BRIDGE_HALF_W * 2.0],
            "launch_velocity": 20.0,
            "direction": [1.0, 0.0, 0.0],
        },
        {
            "id": "Ramp_MegaCavern_EastMezzanine",
            "biome": "cavern",
            "position": [42.0, round(0.5 * (corridor_floor_y(58.0) + BRIDGE_Y), 3), BRIDGE_Z],
            "size": [32.0, round(BRIDGE_Y - corridor_floor_y(58.0), 3), BRIDGE_HALF_W * 2.0],
            "launch_velocity": 20.0,
            "direction": [-1.0, 0.0, 0.0],
        },
        {
            "id": "Ramp_MegaCavern_SouthPortalLaunch",
            "biome": "cavern",
            "position": [0.0, round(south_ramp_y + 1.15, 3), south_ramp_z],
            "size": [8.4, 2.3, 10.5],
            "launch_velocity": 24.0,
            "direction": [0.0, 0.0, 1.0],
        },
    ]

    # 5. 2 High-Speed Subway Express Grind Rails (Rail_MegaCavern_*)
    north_rail_pts = [
        [-156.0, round(corridor_floor_y(-156.0) + 2.4, 3), BUNKER_Z - 8.8],
        [-120.0, round(corridor_floor_y(-120.0) + 4.2, 3), BUNKER_Z - 9.0],
        [-80.0, round(corridor_floor_y(-80.0) + 5.2, 3), BUNKER_Z - 9.2],
        [-38.0, round(BRIDGE_Y + 0.5, 3), BUNKER_Z - 14.5],
        [0.0, round(BRIDGE_Y + 1.1, 3), BUNKER_Z - 16.5],
        [38.0, round(BRIDGE_Y + 0.5, 3), BUNKER_Z - 14.5],
        [80.0, round(corridor_floor_y(80.0) + 5.2, 3), BUNKER_Z - 9.2],
        [120.0, round(corridor_floor_y(120.0) + 4.2, 3), BUNKER_Z - 9.0],
        [156.0, round(corridor_floor_y(156.0) + 2.4, 3), BUNKER_Z - 8.8],
    ]
    south_rail_pts = [
        [-148.0, round(corridor_floor_y(-148.0) + 2.4, 3), BUNKER_Z + 8.8],
        [-108.0, round(corridor_floor_y(-108.0) + 4.3, 3), BUNKER_Z + 9.0],
        [-64.0, round(corridor_floor_y(-64.0) + 5.0, 3), BUNKER_Z + 9.2],
        [-22.0, round(BUNKER_FLOOR_Y + 6.4, 3), BUNKER_Z + 18.0],
        [0.0, round(BUNKER_FLOOR_Y + 7.4, 3), BUNKER_Z + 20.5],
        [22.0, round(BUNKER_FLOOR_Y + 6.4, 3), BUNKER_Z + 18.0],
        [64.0, round(corridor_floor_y(64.0) + 5.0, 3), BUNKER_Z + 9.2],
        [108.0, round(corridor_floor_y(108.0) + 4.3, 3), BUNKER_Z + 9.0],
        [148.0, round(corridor_floor_y(148.0) + 2.4, 3), BUNKER_Z + 8.8],
    ]
    rails = [
        {
            "id": "Rail_MegaCavern_NorthExpress",
            "biome": "cavern",
            "points": north_rail_pts,
        },
        {
            "id": "Rail_MegaCavern_SouthExpress",
            "biome": "cavern",
            "points": south_rail_pts,
        },
    ]

    # 6. Switch-Activated Energy Shortcut Bridge
    sw_x, sw_z = -34.0, BUNKER_Z + 8.0
    switches = [
        {
            "id": "Switch_MegaCavern_EnergyBridge",
            "node": "Switch_MegaCavern_EnergyBridge",
            "biome": "cavern",
            "position": [sw_x, round(corridor_floor_y(sw_x) + 0.35, 3), sw_z],
            "radius": 2.6,
            "target_node": "Bridge_MegaCavern_EnergyShortcut",
            "target_position": [BUNKER_X, round(BRIDGE_Y, 3), BRIDGE_Z],
            "target_size": [BRIDGE_X_HALF * 2.0, 0.35, BRIDGE_HALF_W * 2.0],
            "action": "toggle_energy_bridge",
            "duration_secs": 30.0,
        }
    ]

    # 7. Breakable Cracked-Crystal Secret Vault Wall
    destructibles = [
        {
            "id": "Destructible_MegaCavern_CrystalVaultWall",
            "node": "Destructible_MegaCavern_CrystalVaultWall",
            "biome": "cavern",
            "position": [BUNKER_X, round(BUNKER_FLOOR_Y + 4.6, 3), round(VAULT_WALL_Z + 0.4, 3)],
            "size": [14.2, 9.2, 2.4],
            "hp": 45.0,
            "kind": "cracked_crystal_wall",
            "reveals_zone": "amethyst_secret_vault",
        }
    ]

    # 8. Updrafts (Vertical Bunker Elevator Shaft + West Forest Crystal Thermal)
    west_vent_x, west_vent_z = -212.0, BUNKER_Z
    updrafts = [
        {
            "id": "Updraft_MegaCavern_ElevatorShaft",
            "biome": "cavern",
            "position": [SHAFT_X, round(BUNKER_FLOOR_Y, 3), SHAFT_Z],
            "radius": SHAFT_R_IN,
            "height": 56.0,
            "lift_velocity": 42.0,
            "surface_exit_y": ROOF_Y,
        },
        {
            "id": "Updraft_MegaCavern_WestForestVent",
            "biome": "cavern",
            "position": [west_vent_x, round(terrain_height(west_vent_x, west_vent_z), 3), west_vent_z],
            "radius": 7.5,
            "height": 34.0,
            "lift_velocity": 28.0,
        },
    ]

    # 9. Item Spawns (Amethyst Vault jackpot solar_box & all_up + corridor/bridge/rail/bunker pickups)
    ped_z = VAULT_WALL_Z - 13.5
    item_spawns = [
        # --- Secret Amethyst Treasure Chamber Jackpot ---
        {
            "id": "Spawn_MegaCavern_VaultSolarBoxCenter",
            "biome": "cavern",
            "position": [BUNKER_X, round(VAULT_FLOOR_Y + 1.55, 3), ped_z],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "Spawn_MegaCavern_VaultSolarBoxNorth",
            "biome": "cavern",
            "position": [BUNKER_X, round(VAULT_FLOOR_Y + 1.15, 3), VAULT_BACK_Z + 4.2],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "Spawn_MegaCavern_VaultAllUpWest",
            "biome": "cavern",
            "position": [-6.5, round(VAULT_FLOOR_Y + 1.15, 3), ped_z + 1.5],
            "category": "patch",
            "preferred_item": "all_up",
        },
        {
            "id": "Spawn_MegaCavern_VaultAllUpEast",
            "biome": "cavern",
            "position": [6.5, round(VAULT_FLOOR_Y + 1.15, 3), ped_z + 1.5],
            "category": "patch",
            "preferred_item": "all_up",
        },
        {
            "id": "Spawn_MegaCavern_VaultAllUpAlcove",
            "biome": "cavern",
            "position": [0.0, round(VAULT_FLOOR_Y + 1.15, 3), ped_z + 6.5],
            "category": "patch",
            "preferred_item": "all_up",
        },
        {
            "id": "Spawn_MegaCavern_VaultAbility",
            "biome": "cavern",
            "position": [-7.5, round(VAULT_FLOOR_Y + 1.15, 3), VAULT_BACK_Z + 5.5],
            "category": "ability",
            "preferred_item": "frost_nova",
        },
        # --- Switch-Activated Energy Shortcut Bridge Reward ---
        {
            "id": "Spawn_MegaCavern_EnergyBridgeJackpot",
            "biome": "cavern",
            "position": [BUNKER_X, round(BRIDGE_Y + 1.15, 3), BRIDGE_Z],
            "category": "box",
            "preferred_item": "solar_box",
        },
        {
            "id": "Spawn_MegaCavern_EnergyBridgeAllUp",
            "biome": "cavern",
            "position": [9.5, round(BRIDGE_Y + 1.15, 3), BRIDGE_Z],
            "category": "patch",
            "preferred_item": "all_up",
        },
        # --- Subway Express Grind Rail Mid-Air Pickups ---
        {
            "id": "Spawn_MegaCavern_NorthRailApex",
            "biome": "cavern",
            "position": [0.0, round(BRIDGE_Y + 2.0, 3), BUNKER_Z - 16.5],
            "category": "patch",
            "preferred_item": "top_speed",
        },
        {
            "id": "Spawn_MegaCavern_SouthRailApex",
            "biome": "cavern",
            "position": [0.0, round(BUNKER_FLOOR_Y + 8.3, 3), BUNKER_Z + 20.5],
            "category": "patch",
            "preferred_item": "glide",
        },
        # --- 360 m Crystal Cathedral Corridor & Turbo Bunker Pickups ---
        {
            "id": "Spawn_MegaCavern_WestLaneSpeed",
            "biome": "cavern",
            "position": [-124.0, round(corridor_floor_y(-124.0) + 1.15, 3), BUNKER_Z],
            "category": "patch",
            "preferred_item": "top_speed",
        },
        {
            "id": "Spawn_MegaCavern_WestLaneBox",
            "biome": "cavern",
            "position": [-74.0, round(corridor_floor_y(-74.0) + 1.15, 3), BUNKER_Z + 5.5],
            "category": "box",
            "preferred_item": "cobalt_box",
        },
        {
            "id": "Spawn_MegaCavern_EastLaneBoost",
            "biome": "cavern",
            "position": [74.0, round(corridor_floor_y(74.0) + 1.15, 3), BUNKER_Z - 5.5],
            "category": "patch",
            "preferred_item": "boost",
        },
        {
            "id": "Spawn_MegaCavern_EastLaneBox",
            "biome": "cavern",
            "position": [124.0, round(corridor_floor_y(124.0) + 1.15, 3), BUNKER_Z],
            "category": "box",
            "preferred_item": "crimson_box",
        },
        {
            "id": "Spawn_MegaCavern_BunkerCharge",
            "biome": "cavern",
            "position": [-13.5, round(BUNKER_FLOOR_Y + 1.15, 3), BUNKER_Z - 3.0],
            "category": "patch",
            "preferred_item": "charge",
        },
        {
            "id": "Spawn_MegaCavern_BunkerAbility",
            "biome": "cavern",
            "position": [-13.5, round(BUNKER_FLOOR_Y + 1.15, 3), BUNKER_Z + 4.0],
            "category": "ability",
            "preferred_item": "plasma_arc",
        },
        {
            "id": "Spawn_MegaCavern_SouthBranchBox",
            "biome": "cavern",
            "position": [4.5, round(south_branch_floor_y(-234.0) + 1.15, 3), -234.0],
            "category": "box",
            "preferred_item": "emerald_box",
        },
        {
            "id": "Spawn_MegaCavern_RoofSummitPatch",
            "biome": "cavern",
            "position": [BUNKER_X + 2.0, round(ROOF_Y + 1.15, 3), BUNKER_Z],
            "category": "patch",
            "preferred_item": "glide",
        },
    ]

    # 10. Landmarks
    landmarks = [
        {
            "id": "landmark_cavern_turbo_bunker",
            "name": "Sub-City Turbo Bunker Garage",
            "biome": "cavern",
            "position": [BUNKER_X, round(BUNKER_FLOOR_Y + 1.0, 3), BUNKER_Z],
            "radius": 28.0,
            "description": "Illuminated subterranean tech hangar with armored hydraulic gate, cyan turntable machine bay, and vertical elevator shaft updraft.",
        },
        {
            "id": "landmark_cavern_west_portal",
            "name": "Crystal Cathedral West Portal (Forest Gateway)",
            "biome": "cavern",
            "position": [CORRIDOR_X_MIN, round(corridor_floor_y(CORRIDOR_X_MIN) + 5.0, 3), BUNKER_Z],
            "radius": 18.0,
            "description": "Monumental carved stone and emerald-crystal hillside entrance linking Whisperwood Forest to the 360 m crystal metro tunnel.",
        },
        {
            "id": "landmark_cavern_east_portal",
            "name": "Crystal Cathedral East Portal (Volcano Gateway)",
            "biome": "cavern",
            "position": [CORRIDOR_X_MAX, round(corridor_floor_y(CORRIDOR_X_MAX) + 5.0, 3), BUNKER_Z],
            "radius": 18.0,
            "description": "Monumental carved volcanic-slate and amethyst hillside entrance emerging into the Magma Volcano foothills.",
        },
        {
            "id": "landmark_cavern_south_portal",
            "name": "Sub-City South Metro Portal",
            "biome": "cavern",
            "position": [BUNKER_X, round(south_branch_floor_y(SOUTH_BRANCH_Z_END) + 4.5, 3), SOUTH_BRANCH_Z_END],
            "radius": 16.0,
            "description": "Southern vaulted hillside portal opening directly toward Sunport City Downtown.",
        },
        {
            "id": "landmark_cavern_amethyst_vault",
            "name": "Sealed Amethyst Secret Treasure Chamber",
            "biome": "cavern",
            "position": [BUNKER_X, round(VAULT_FLOOR_Y + 1.5, 3), ped_z],
            "radius": 14.0,
            "description": "Hidden amethyst crystal geode chamber behind a breakable cracked-crystal wall packed with solar_box and all_up spawns.",
        },
        {
            "id": "landmark_cavern_elevator_summit",
            "name": "Turbo Bunker Surface Elevator Hatch & Star Cannons",
            "biome": "cavern",
            "position": [SHAFT_X, round(ROOF_Y + 1.0, 3), SHAFT_Z],
            "radius": 18.0,
            "description": "Surface mountain ridge helipad crowning the vertical elevator updraft with dual Star Cannons to Frostpeak Glacier and Sunport City.",
        },
    ]

    return {
        "region": "cavern",
        "name": "Crystal Subterranean Cavern & Metro Tunnel Network",
        "model": "models/mega/cavern.glb",
        "coordinate_system": "gltf_yup_meters",
        "bounds": {
            "min": [-212.0, round(BUNKER_FLOOR_Y - 4.0, 2), VAULT_BACK_Z - 8.0],
            "max": [212.0, round(ROOF_Y + 6.0, 2), SOUTH_APRON_Z_END + 2.0],
        },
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


def build_interactive_meshes(manifest: dict[str, Any], mats: dict[str, bpy.types.Material]) -> None:
    """Create visual & named 3D meshes for boost pads, south ramp, express grind rails, cannons, and empty spawn anchors."""

    # 1. Boost-Chevron Pads (grouped into named meshes for clean scene hierarchy)
    bp_mats = [mats["bunker_titanium"], mats["boost_chevron"], mats["bunker_gold"]]
    for bp in manifest["boost_pads"]:
        bm = bmesh.new()
        px, py, pz = bp["position"]
        sx, sy, sz = bp["size"]
        dx, _, dz = bp["direction"]
        yaw = math.atan2(dx, dz)  # 0 => +Z, pi/2 => +X
        is_x = abs(dx) > abs(dz)
        slope_roll = (
            math.atan2(corridor_floor_y(px + 5.0) - corridor_floor_y(px - 5.0), 10.0)
            if is_x
            else 0.0
        )
        # Base plate flush with corridor grade
        add_box_gltf(bm, (px, py, pz), (sx, sy, sz), mat_idx=0, roll_rad=slope_roll)
        # 3 glowing directional chevron bars inside the pad
        span = sx if is_x else sz
        width = sz if is_x else sx
        for k in (-1, 0, 1):
            off = k * (span * 0.27)
            cx = px + (off if is_x else 0.0)
            cy = py + (off * math.tan(slope_roll) if is_x else 0.0) + 0.09
            cz = pz + (0.0 if is_x else off)
            # Two angled chevron arms forming an arrow pointing along direction
            for side in (-1.0, 1.0):
                arm_u = side * width * 0.20
                if is_x:
                    add_box_gltf(
                        bm,
                        (cx, cy, cz + arm_u),
                        (1.35, 0.06, width * 0.44),
                        mat_idx=1,
                        yaw_rad=side * 0.48,
                        roll_rad=slope_roll,
                    )
                else:
                    add_box_gltf(bm, (cx + arm_u, cy, cz), (width * 0.44, 0.06, 1.35), mat_idx=1, yaw_rad=-side * 0.48)
        finalize_mesh(
            bp["id"],
            bm,
            bp_mats,
            smooth=False,
            extras={"boost_pad_id": bp["id"], "impulse": bp["impulse"], "yaw": round(yaw, 4)},
        )

    # 2. South Portal Launch Ramp (mezzanine ramps are already built in Collider_MegaCavern_Mezzanine)
    south_ramp = manifest["ramps"][2]
    bm_r = bmesh.new()
    rx, ry, rz = south_ramp["position"]
    rsx, rsy, rsz = south_ramp["size"]
    base_y = ry - rsy * 0.5
    hw, hl = rsx * 0.5, rsz * 0.5
    v0 = bm_r.verts.new(g2b(rx - hw, base_y, rz - hl))
    v1 = bm_r.verts.new(g2b(rx + hw, base_y, rz - hl))
    v2 = bm_r.verts.new(g2b(rx + hw, base_y + rsy, rz + hl))
    v3 = bm_r.verts.new(g2b(rx - hw, base_y + rsy, rz + hl))
    vb2 = bm_r.verts.new(g2b(rx + hw, base_y - 0.6, rz + hl))
    vb3 = bm_r.verts.new(g2b(rx - hw, base_y - 0.6, rz + hl))
    vb0 = bm_r.verts.new(g2b(rx - hw, base_y - 0.6, rz - hl))
    vb1 = bm_r.verts.new(g2b(rx + hw, base_y - 0.6, rz - hl))
    for q, mi in (
        ((v0, v1, v2, v3), 0),
        ((v3, v2, vb2, vb3), 1),
        ((v0, v3, vb3, vb0), 1),
        ((v1, vb1, vb2, v2), 1),
    ):
        bm_r.faces.new(q).material_index = mi
    add_box_gltf(bm_r, (rx, ry + 0.06, rz), (rsx * 0.65, 0.08, rsz * 0.72), mat_idx=2, pitch_rad=-math.atan2(rsy, rsz))
    finalize_mesh(
        south_ramp["id"],
        bm_r,
        [mats["floor_slate"], mats["stone_rib"], mats["boost_chevron"]],
        smooth=False,
        extras={"ramp_id": south_ramp["id"], "launch_velocity": south_ramp["launch_velocity"]},
    )

    # 3. 2 High-Speed Subway Express Grind Rails (Rail_MegaCavern_NorthExpress & SouthExpress)
    rail_ground = lambda x, _z: corridor_floor_y(x)
    for idx, rail in enumerate(manifest["rails"]):
        bm = bmesh.new()
        pts = [tuple(p) for p in rail["points"]]
        r_mat = mats["rail_cyan"] if idx == 0 else mats["rail_emerald"]
        add_rail_tube_and_brackets(
            bm,
            pts,
            rail_ground,
            radius=0.38,
            radial_segs=8,
            mat_rail=0,
            mat_pillar=1,
            bracket_step=2,
        )
        finalize_mesh(
            rail["id"],
            bm,
            [r_mat, mats["rail_pillar"]],
            smooth=True,
            extras={"rail_id": rail["id"], "biome": "cavern", "point_count": len(pts)},
        )

    # 4. Dual Surface Star Launch Cannons on Mountain Summit Terrace
    c_mats = [mats["cannon_body"], mats["bunker_gold"], mats["cannon_glow"], mats["bunker_titanium"]]
    for cannon in manifest["cannons"]:
        bm = bmesh.new()
        cx, cy, cz = cannon["position"]
        dx, dy, dz = cannon["direction"]
        yaw = math.atan2(dx, dz)
        pitch = -math.atan2(dy, max(1e-4, math.hypot(dx, dz)))
        # Heavy armored pedestal
        add_frustum_gltf(bm, (cx, ROOF_Y - 0.1, cz), 2.5, 1.9, 1.35, segs=10, mat_idx=3)
        add_ring_gltf(bm, (cx, ROOF_Y + 0.4, cz), 2.1, 2.65, 0.25, segs=10, mat_idx=1)
        # Angled Star Cannon barrel & glowing muzzle core
        add_box_gltf(bm, (cx, cy + 1.0, cz), (2.2, 2.2, 5.2), mat_idx=0, yaw_rad=yaw, pitch_rad=pitch)
        # Muzzle ring & glowing plasma core shifted along launch direction
        mx, my, mz = cx + dx * 2.5, cy + 1.0 + dy * 2.5, cz + dz * 2.5
        add_box_gltf(bm, (mx, my, mz), (2.5, 2.5, 0.65), mat_idx=1, yaw_rad=yaw, pitch_rad=pitch)
        add_box_gltf(bm, (mx, my, mz), (1.7, 1.7, 0.72), mat_idx=2, yaw_rad=yaw, pitch_rad=pitch)
        finalize_mesh(
            cannon["id"],
            bm,
            c_mats,
            smooth=False,
            extras={
                "cannon_id": cannon["id"],
                "launch_velocity": cannon["launch_velocity"],
                "target_biome": cannon["target_biome"],
            },
        )

    # 5. Empty Anchor Nodes for Item Spawns & Updrafts
    for item in manifest["item_spawns"]:
        add_empty_node(
            item["id"],
            tuple(item["position"]),
            extras={
                "biome": item["biome"],
                "category": item["category"],
                "preferred_item": item["preferred_item"],
            },
        )
    for upd in manifest["updrafts"]:
        add_empty_node(
            upd["id"],
            tuple(upd["position"]),
            extras={
                "biome": upd["biome"],
                "radius": upd["radius"],
                "height": upd["height"],
                "lift_velocity": upd["lift_velocity"],
            },
        )


# ---------------------------------------------------------------------------
# Export & Entry Point
# ---------------------------------------------------------------------------


def export_glb(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_texcoords=False,
        export_normals=True,
        export_materials="EXPORT",
        export_extras=True,
        export_draco_mesh_compression_enable=False,
    )


def main() -> None:
    clear_scene()
    mats = create_materials()
    manifest = build_manifest_spec()

    build_corridor_floor_and_aprons(mats)
    build_corridor_vault_and_massif(mats)
    build_rotunda_and_elevator_shell(mats)
    build_turbo_bunker_garage(mats)
    build_south_branch_and_portals(mats)
    build_amethyst_secret_vault(mats)
    build_breakable_crystal_wall(mats)
    build_mezzanine_and_energy_bridge(mats)
    build_cathedral_crystals(mats)
    build_interactive_meshes(manifest, mats)

    # Compute exact scene triangle count for reporting
    depsgraph = bpy.context.evaluated_depsgraph_get()
    total_tris = 0
    mesh_count = 0
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH":
            mesh_count += 1
            ev = obj.evaluated_get(depsgraph)
            me = ev.to_mesh()
            me.calc_loop_triangles()
            total_tris += len(me.loop_triangles)
            ev.to_mesh_clear()

    export_glb(OUTPUT_GLB)
    size_bytes = OUTPUT_GLB.stat().st_size

    manifest["mesh_stats"] = {
        "triangles": total_tris,
        "file_bytes": size_bytes,
        "mesh_objects": mesh_count,
        "materials": len(bpy.data.materials),
    }
    OUTPUT_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(
        f"Exported assets/models/mega/cavern.glb: {total_tris} tris, "
        f"{size_bytes / 1024.0:.1f} KB, {mesh_count} meshes, {len(bpy.data.materials)} materials"
    )
    print("Wrote tools/mega_island/cavern.json")


if __name__ == "__main__":
    main()
