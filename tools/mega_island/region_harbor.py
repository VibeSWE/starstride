"""Generate Starstride's Sunport Grand Harbor & Tropical Crescent Bay region.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_harbor.py

Exports:
    assets/models/mega/harbor.glb
    tools/mega_island/harbor.json

Coordinate Contract:
    - Imports authoritative `terrain_height`, `coast_radius`, `GARAGE_ANCHORS`
      from `tools/mega_island/mega_field.py` (glTF +Y up, 1 unit = 1 m).
    - NO circular ground pad is created; every landmark, quay, piling, palm,
      umbrella, container plinth, gantry footing, cannon bastion, and geyser
      is planted directly onto `terrain_height(x, z)`.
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

# Ensure mega_field can be imported when run via `blender --background --python ...`
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import GARAGE_ANCHORS, coast_radius, terrain_height  # noqa: E402

# ---------------------------------------------------------------------------
# Output Paths & Authoritative Anchors (glTF +Y up)
# ---------------------------------------------------------------------------

REPO_ROOT = SCRIPT_DIR.parent.parent
GLB_OUTPUT_PATH = REPO_ROOT / "assets" / "models" / "mega" / "harbor.glb"
MANIFEST_OUTPUT_PATH = SCRIPT_DIR / "harbor.json"

HARBOR_CENTER = (420.0, 350.0)
LIGHTHOUSE_X = 510.0
LIGHTHOUSE_Z = 360.0
LIGHTHOUSE_TOTAL_HEIGHT = 95.0  # 95 m Striped Coastal Lighthouse above bluff base

DRYDOCK_X, DRYDOCK_Z, _ = GARAGE_ANCHORS["harbor_drydock"]  # (370.0, 390.0)
DRYDOCK_YAW_DEG = 14.0  # Local +X points ESE into Crescent Bay

WATER_LEVEL = 0.0
SEABED_DEPTH = -12.5

# Manifest collectors populated with exact glTF +Y up coordinates
GARAGES: list[dict[str, Any]] = []
CANNONS: list[dict[str, Any]] = []
BOOST_PADS: list[dict[str, Any]] = []
RAMPS: list[dict[str, Any]] = []
RAILS: list[dict[str, Any]] = []
SWITCHES: list[dict[str, Any]] = []
DESTRUCTIBLES: list[dict[str, Any]] = []
ITEM_SPAWNS: list[dict[str, Any]] = []
UPDRAFTS: list[dict[str, Any]] = []
LANDMARKS: list[dict[str, Any]] = []


# ---------------------------------------------------------------------------
# Coordinate & Math Helpers
# ---------------------------------------------------------------------------


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF (+Y up) coordinates to Blender (+Z up) for export_yup=True."""
    return Vector((x, -z, y))


def r3(x: float, y: float, z: float) -> list[float]:
    return [round(float(x), 2), round(float(y), 2), round(float(z), 2)]


def local_to_world_xz(
    ox: float, oz: float, yaw_rad: float, lx: float, lz: float
) -> tuple[float, float]:
    """Rotate local (lx, lz) by yaw_rad around +Y in glTF space.

    yaw_rad = 0 => local +X is world +X, local +Z is world +Z.
    Positive yaw rotates +X toward +Z (clockwise when viewed from +Y).
    """
    c = math.cos(yaw_rad)
    s = math.sin(yaw_rad)
    return (ox + lx * c - lz * s, oz + lx * s + lz * c)


def sample_min_terrain(
    cx: float, cz: float, half_x: float, half_z: float, yaw_rad: float = 0.0
) -> float:
    """Return lowest terrain height across a footprint so foundations never float."""
    ys = [terrain_height(cx, cz)]
    for sx in (-1.0, 0.0, 1.0):
        for sz in (-1.0, 0.0, 1.0):
            wx, wz = local_to_world_xz(cx, cz, yaw_rad, sx * half_x, sz * half_z)
            ys.append(terrain_height(wx, wz))
    return min(ys)


def sample_max_terrain(
    cx: float, cz: float, half_x: float, half_z: float, yaw_rad: float = 0.0
) -> float:
    ys = [terrain_height(cx, cz)]
    for sx in (-1.0, 0.0, 1.0):
        for sz in (-1.0, 0.0, 1.0):
            wx, wz = local_to_world_xz(cx, cz, yaw_rad, sx * half_x, sz * half_z)
            ys.append(terrain_height(wx, wz))
    return max(ys)


# ---------------------------------------------------------------------------
# Blender 5.2 Material Palette
# ---------------------------------------------------------------------------


def srgb_to_linear(c: float) -> float:
    c = clamp(c, 0.0, 1.0)
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    return (
        srgb_to_linear(int(h[0:2], 16) / 255.0),
        srgb_to_linear(int(h[2:4], 16) / 255.0),
        srgb_to_linear(int(h[4:6], 16) / 255.0),
        alpha,
    )


def make_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.65,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
    double_sided: bool = False,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.use_backface_culling = not double_sided
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for {name}")
    bsdf.inputs["Base Color"].default_value = hex_rgba(hex_color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if alpha < 1.0 and "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Lighthouse & Masonry
        "lh_red": make_material("Harbor_LH_Red", "#E82C2A", roughness=0.42),
        "lh_white": make_material("Harbor_LH_White", "#FAF6EE", roughness=0.45),
        "stone_wall": make_material("Harbor_StoneWall", "#8C8A82", roughness=0.82),
        "stone_dark": make_material("Harbor_StoneDark", "#585A5E", roughness=0.85),
        "copper_roof": make_material("Harbor_CopperRoof", "#2CA68E", metallic=0.55, roughness=0.38),
        "beacon_glow": make_material(
            "Harbor_BeaconGlow",
            "#FFE57A",
            roughness=0.18,
            emission_hex="#FFD24C",
            emission_strength=4.5,
        ),
        "cottage_roof": make_material("Harbor_CottageRoof", "#D95238", roughness=0.58),
        "window_warm": make_material(
            "Harbor_WindowWarm",
            "#FFE49C",
            roughness=0.22,
            emission_hex="#FFB84D",
            emission_strength=1.8,
        ),
        # Timber & Piers
        "wood_plank": make_material("Harbor_WoodPlank", "#B88450", roughness=0.74),
        "wood_dark": make_material("Harbor_WoodDark", "#6B4A2E", roughness=0.80),
        "wood_piling": make_material("Harbor_WoodPiling", "#4A3525", roughness=0.86),
        "concrete": make_material("Harbor_Concrete", "#A9AEB2", roughness=0.78),
        # Drydock & Maritime Steel
        "hangar_blue": make_material("Harbor_HangarBlue", "#2278B5", metallic=0.25, roughness=0.44),
        "steel_dark": make_material("Harbor_SteelDark", "#2E3944", metallic=0.68, roughness=0.42),
        "steel_light": make_material("Harbor_SteelLight", "#B8C4CC", metallic=0.72, roughness=0.34),
        "crane_red": make_material("Harbor_CraneRed", "#DF2929", metallic=0.35, roughness=0.38),
        "hazard_yellow": make_material("Harbor_HazardYellow", "#FFCB2B", metallic=0.18, roughness=0.42),
        "canal_water": make_material(
            "Harbor_CanalWater",
            "#15D2DC",
            roughness=0.14,
            emission_hex="#0FB8C9",
            emission_strength=0.65,
            double_sided=True,
        ),
        "repair_glow": make_material(
            "Harbor_RepairGlow",
            "#38FFBE",
            roughness=0.18,
            emission_hex="#24F0A8",
            emission_strength=3.4,
        ),
        # Containers & Cargo Ship
        "cont_red": make_material("Harbor_ContRed", "#E03A3A", metallic=0.28, roughness=0.48),
        "cont_blue": make_material("Harbor_ContBlue", "#226ED8", metallic=0.28, roughness=0.48),
        "cont_yellow": make_material("Harbor_ContYellow", "#F4BE28", metallic=0.24, roughness=0.48),
        "cont_teal": make_material("Harbor_ContTeal", "#17A89E", metallic=0.28, roughness=0.48),
        "cont_orange": make_material("Harbor_ContOrange", "#F27424", metallic=0.26, roughness=0.48),
        "hull_navy": make_material("Harbor_HullNavy", "#1D3C66", metallic=0.28, roughness=0.46),
        "hull_crimson": make_material("Harbor_HullCrimson", "#B82828", metallic=0.22, roughness=0.52),
        # Gameplay Accents
        "boost_cyan": make_material(
            "Harbor_BoostCyan",
            "#22E8FF",
            roughness=0.20,
            emission_hex="#18DCFF",
            emission_strength=3.0,
        ),
        "boost_gold": make_material(
            "Harbor_BoostGold",
            "#FFE042",
            roughness=0.24,
            emission_hex="#FFC818",
            emission_strength=2.4,
        ),
        "rail_gold": make_material(
            "Harbor_RailGold",
            "#FFD348",
            metallic=0.82,
            roughness=0.22,
            emission_hex="#FFB018",
            emission_strength=0.55,
        ),
        "cannon_gold": make_material("Harbor_CannonGold", "#F5B828", metallic=0.76, roughness=0.26),
        "cannon_blue": make_material("Harbor_CannonBlue", "#1C52B8", metallic=0.45, roughness=0.36),
        "switch_green": make_material(
            "Harbor_SwitchGreen",
            "#32E864",
            roughness=0.25,
            emission_hex="#24D854",
            emission_strength=2.2,
        ),
        # Nature & Beach
        "palm_trunk": make_material("Harbor_PalmTrunk", "#9C6E42", roughness=0.84),
        "palm_frond": make_material("Harbor_PalmFrond", "#34B844", roughness=0.56, double_sided=True),
        "coconut": make_material("Harbor_Coconut", "#613C1E", roughness=0.78),
        "umbrella_coral": make_material("Harbor_UmbrellaCoral", "#FF5A4E", roughness=0.55, double_sided=True),
        "umbrella_teal": make_material("Harbor_UmbrellaTeal", "#1ECAD3", roughness=0.55, double_sided=True),
        "umbrella_sun": make_material("Harbor_UmbrellaSun", "#FFD43B", roughness=0.55, double_sided=True),
        "geyser_foam": make_material(
            "Harbor_GeyserFoam",
            "#CFFBFF",
            roughness=0.18,
            emission_hex="#70F2FF",
            emission_strength=1.45,
            alpha=0.72,
            double_sided=True,
        ),
        "crate_wood": make_material("Harbor_CrateWood", "#D49B54", roughness=0.72),
    }


# ---------------------------------------------------------------------------
# BMesh Geometry Primitives (glTF +Y up input -> Blender +Z up output)
# ---------------------------------------------------------------------------


def finalize_object(
    name: str,
    bm: bmesh.types.BMesh,
    mat_list: list[bpy.types.Material],
    parent: bpy.types.Object | None = None,
    recalc_normals: bool = True,
) -> bpy.types.Object:
    if recalc_normals and len(bm.faces) > 0:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for m in mat_list:
        mesh.materials.append(m)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def _set_mat(faces: list[bmesh.types.BMFace], mat_idx: int, smooth: bool = False) -> None:
    for f in faces:
        f.material_index = mat_idx
        f.smooth = smooth


def add_box(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_idx: int,
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
) -> None:
    """Add an oriented box centered at glTF (cx, cy, cz) with (sx, sy, sz).

    pitch_rad tilts local +X upward into +Y when positive.
    yaw_rad rotates local +X toward world +Z.
    """
    cx, cy, cz = center
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    cyw, syw = math.cos(yaw_rad), math.sin(yaw_rad)

    corners_local = [
        (-hx, -hy, -hz),
        (hx, -hy, -hz),
        (hx, hy, -hz),
        (-hx, hy, -hz),
        (-hx, -hy, hz),
        (hx, -hy, hz),
        (hx, hy, hz),
        (-hx, hy, hz),
    ]
    verts = []
    for lx, ly, lz in corners_local:
        # Pitch around local Z (tilts +X toward +Y)
        px = lx * cp - ly * sp
        py = lx * sp + ly * cp
        pz = lz
        # Yaw around world Y (+X toward +Z)
        wx = cx + px * cyw - pz * syw
        wy = cy + py
        wz = cz + px * syw + pz * cyw
        verts.append(bm.verts.new(g2b(wx, wy, wz)))

    face_defs = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (0, 4, 7, 3),
        (1, 2, 6, 5),
    ]
    faces = [bm.faces.new([verts[i] for i in fd]) for fd in face_defs]
    _set_mat(faces, mat_idx)


def add_ramp_wedge(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    length: float,
    width: float,
    height: float,
    mat_idx: int,
    yaw_rad: float = 0.0,
    lip_height: float = 0.25,
) -> None:
    """Add a drivable wedge ramp sloping UP along local +X (high end at +length/2)."""
    cx, cy, cz = base_center
    hl, hw = length * 0.5, width * 0.5
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)

    def v(lx: float, ly: float, lz: float) -> bmesh.types.BMVert:
        wx = cx + lx * c - lz * s
        wz = cz + lx * s + lz * c
        return bm.verts.new(g2b(wx, cy + ly, wz))

    # 8 vertices: low end has small lip_height so base never z-fights
    v0 = v(-hl, 0.0, -hw)
    v1 = v(hl, 0.0, -hw)
    v2 = v(hl, 0.0, hw)
    v3 = v(-hl, 0.0, hw)
    v4 = v(-hl, lip_height, -hw)
    v5 = v(hl, height, -hw)
    v6 = v(hl, height, hw)
    v7 = v(-hl, lip_height, hw)

    faces = [
        bm.faces.new((v0, v3, v2, v1)),  # bottom
        bm.faces.new((v4, v5, v6, v7)),  # sloped top deck
        bm.faces.new((v0, v1, v5, v4)),  # -Z side
        bm.faces.new((v2, v3, v7, v6)),  # +Z side
        bm.faces.new((v0, v4, v7, v3)),  # low entry face
        bm.faces.new((v1, v2, v6, v5)),  # high back face
    ]
    _set_mat(faces, mat_idx)


def add_cylinder(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    r_bottom: float,
    r_top: float,
    height: float,
    segments: int,
    mat_idx: int,
    cap_bottom: bool = True,
    cap_top: bool = True,
    smooth: bool = True,
) -> None:
    """Add a vertical frustum/cylinder along glTF +Y starting at base_center."""
    cx, cy, cz = base_center
    bot_ring = []
    top_ring = []
    for i in range(segments):
        ang = (2.0 * math.pi * i) / segments
        ca, sa = math.cos(ang), math.sin(ang)
        bot_ring.append(bm.verts.new(g2b(cx + r_bottom * ca, cy, cz + r_bottom * sa)))
        if r_top > 1e-4:
            top_ring.append(bm.verts.new(g2b(cx + r_top * ca, cy + height, cz + r_top * sa)))

    side_faces = []
    cap_faces = []
    if r_top <= 1e-4:
        apex = bm.verts.new(g2b(cx, cy + height, cz))
        for i in range(segments):
            j = (i + 1) % segments
            side_faces.append(bm.faces.new((bot_ring[i], bot_ring[j], apex)))
    else:
        for i in range(segments):
            j = (i + 1) % segments
            side_faces.append(bm.faces.new((bot_ring[i], bot_ring[j], top_ring[j], top_ring[i])))
        if cap_top:
            cap_faces.append(bm.faces.new(list(reversed(top_ring))))

    if cap_bottom and r_bottom > 1e-4:
        cap_faces.append(bm.faces.new(bot_ring))
    _set_mat(side_faces, mat_idx, smooth=smooth)
    _set_mat(cap_faces, mat_idx, smooth=False)


def add_tube_segment(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    r0: float,
    r1: float,
    segments: int,
    mat_idx: int,
    cap_ends: bool = False,
) -> None:
    """Add a cylinder/frustum between arbitrary glTF 3D points p0 -> p1."""
    v0 = Vector(p0)
    v1 = Vector(p1)
    axis = v1 - v0
    length = axis.length
    if length < 1e-5:
        return
    t = axis.normalized()
    up = Vector((0.0, 1.0, 0.0)) if abs(t.y) < 0.92 else Vector((1.0, 0.0, 0.0))
    u = t.cross(up).normalized()
    v = t.cross(u).normalized()

    ring0 = []
    ring1 = []
    for i in range(segments):
        ang = (2.0 * math.pi * i) / segments
        ca, sa = math.cos(ang), math.sin(ang)
        n = u * ca + v * sa
        q0 = v0 + n * r0
        q1 = v1 + n * r1
        ring0.append(bm.verts.new(g2b(q0.x, q0.y, q0.z)))
        ring1.append(bm.verts.new(g2b(q1.x, q1.y, q1.z)))

    side_faces = []
    cap_faces = []
    for i in range(segments):
        j = (i + 1) % segments
        side_faces.append(bm.faces.new((ring0[i], ring0[j], ring1[j], ring1[i])))
    if cap_ends:
        cap_faces.append(bm.faces.new(list(reversed(ring0))))
        cap_faces.append(bm.faces.new(ring1))
    _set_mat(side_faces, mat_idx, smooth=True)
    _set_mat(cap_faces, mat_idx, smooth=False)


def add_polyline_tube(
    bm: bmesh.types.BMesh,
    points: list[tuple[float, float, float]],
    radius: float | list[float],
    segments: int,
    mat_idx: int,
    cap_ends: bool = True,
) -> None:
    """Sweep a smooth continuous cylindrical/tapered tube along glTF 3D points."""
    if len(points) < 2:
        return
    vecs = [Vector(p) for p in points]
    radii = [radius] * len(points) if isinstance(radius, (int, float)) else radius
    rings = []
    prev_u = None
    for idx, p in enumerate(vecs):
        if idx == 0:
            t = (vecs[1] - vecs[0]).normalized()
        elif idx == len(vecs) - 1:
            t = (vecs[-1] - vecs[-2]).normalized()
        else:
            t = (vecs[idx + 1] - vecs[idx - 1]).normalized()
        if prev_u is None:
            ref = Vector((0.0, 1.0, 0.0)) if abs(t.y) < 0.92 else Vector((1.0, 0.0, 0.0))
            u = t.cross(ref).normalized()
        else:
            u = prev_u - t * prev_u.dot(t)
            if u.length < 1e-4:
                ref = Vector((0.0, 1.0, 0.0)) if abs(t.y) < 0.92 else Vector((1.0, 0.0, 0.0))
                u = t.cross(ref).normalized()
            else:
                u.normalize()
        prev_u = u
        v = t.cross(u).normalized()
        r_curr = radii[idx]
        ring = []
        for s in range(segments):
            ang = (2.0 * math.pi * s) / segments
            q = p + (u * math.cos(ang) + v * math.sin(ang)) * r_curr
            ring.append(bm.verts.new(g2b(q.x, q.y, q.z)))
        rings.append(ring)

    side_faces = []
    for k in range(len(rings) - 1):
        r0, r1 = rings[k], rings[k + 1]
        for s in range(segments):
            sn = (s + 1) % segments
            side_faces.append(bm.faces.new((r0[s], r0[sn], r1[sn], r1[s])))
    _set_mat(side_faces, mat_idx, smooth=True)
    if cap_ends:
        cap_faces = [
            bm.faces.new(list(reversed(rings[0]))),
            bm.faces.new(rings[-1]),
        ]
        _set_mat(cap_faces, mat_idx, smooth=False)


def add_pitched_roof(
    bm: bmesh.types.BMesh,
    eave_center: tuple[float, float, float],
    length: float,
    width: float,
    ridge_height: float,
    mat_idx: int,
    yaw_rad: float = 0.0,
) -> None:
    """Add a gable/pitched roof with ridge along local X."""
    cx, cy, cz = eave_center
    hl, hw = length * 0.5, width * 0.5
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)

    def v(lx: float, ly: float, lz: float) -> bmesh.types.BMVert:
        wx = cx + lx * c - lz * s
        wz = cz + lx * s + lz * c
        return bm.verts.new(g2b(wx, cy + ly, wz))

    v0 = v(-hl, 0.0, -hw)
    v1 = v(hl, 0.0, -hw)
    v2 = v(hl, 0.0, hw)
    v3 = v(-hl, 0.0, hw)
    r0 = v(-hl, ridge_height, 0.0)
    r1 = v(hl, ridge_height, 0.0)

    faces = [
        bm.faces.new((v0, v1, r1, r0)),
        bm.faces.new((v2, v3, r0, r1)),
        bm.faces.new((v0, r0, v3)),
        bm.faces.new((v1, v2, r1)),
        bm.faces.new((v0, v3, v2, v1)),
    ]
    _set_mat(faces, mat_idx)


def add_torus_arch(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    major_r: float,
    minor_r: float,
    arc_steps: int,
    tube_segs: int,
    mat_idx: int,
    yaw_rad: float = 0.0,
    start_ang: float = 0.0,
    end_ang: float = math.pi,
) -> None:
    """Add a glowing arch or full ring standing upright in local YZ plane."""
    cx, cy, cz = center
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    full_loop = abs((end_ang - start_ang) - 2.0 * math.pi) < 1e-3
    rings = []
    n_pts = arc_steps if full_loop else arc_steps + 1
    for i in range(n_pts):
        t = i / arc_steps
        theta = lerp(start_ang, end_ang, t)
        ct, st = math.cos(theta), math.sin(theta)
        # Center on local YZ circle (arch spans Z, rises in Y)
        ring = []
        for j in range(tube_segs):
            phi = (2.0 * math.pi * j) / tube_segs
            cp, sp = math.cos(phi), math.sin(phi)
            lx = minor_r * sp
            ly = (major_r + minor_r * cp) * st
            lz = (major_r + minor_r * cp) * ct
            wx = cx + lx * c - lz * s
            wz = cz + lx * s + lz * c
            ring.append(bm.verts.new(g2b(wx, cy + ly, wz)))
        rings.append(ring)

    faces = []
    seg_count = arc_steps if full_loop else arc_steps
    for i in range(seg_count):
        r0 = rings[i]
        r1 = rings[(i + 1) % len(rings)]
        for j in range(tube_segs):
            jn = (j + 1) % tube_segs
            faces.append(bm.faces.new((r0[j], r0[jn], r1[jn], r1[j])))
    _set_mat(faces, mat_idx, smooth=True)


# ---------------------------------------------------------------------------
# 1. 95 m Striped Coastal Lighthouse, Spiral Glide-Takeoff Ramp & Cottage
# ---------------------------------------------------------------------------


def build_coastal_lighthouse(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """95 m red-and-white striped lighthouse at (+510, +360) + Spiral Ramp + Keeper's Cottage."""
    mat_list = [
        mats["stone_wall"],     # 0
        mats["stone_dark"],     # 1
        mats["lh_red"],         # 2
        mats["lh_white"],       # 3
        mats["steel_dark"],     # 4
        mats["beacon_glow"],    # 5
        mats["copper_roof"],    # 6
        mats["wood_plank"],     # 7
        mats["boost_cyan"],     # 8
        mats["boost_gold"],     # 9
        mats["cottage_roof"],   # 10
        mats["window_warm"],    # 11
        mats["wood_dark"],      # 12
    ]
    bm = bmesh.new()

    lx, lz = LIGHTHOUSE_X, LIGHTHOUSE_Z
    y_base = terrain_height(lx, lz)  # ~6.76 m
    y_top = y_base + LIGHTHOUSE_TOTAL_HEIGHT  # ~101.76 m
    y_terrace = 19.0  # Main stone promenade terrace, connected to bluff ridge to the north

    # 1A. Stepped Rocky/Masonry Bastion embedded deep into seaward cliff (-10 m -> 19 m)
    add_cylinder(bm, (lx, -10.0, lz), 17.5, 15.2, 18.0, 14, 1)  # -10 -> 8 m
    add_cylinder(bm, (lx, 8.0, lz), 15.2, 13.4, y_terrace - 8.0, 14, 0)  # 8 -> 19 m
    # Stone parapet coping ring around terrace
    add_cylinder(bm, (lx, y_terrace - 0.5, lz), 14.0, 14.0, 0.85, 16, 0)

    # 1B. Stone-Arched Approach Causeway connecting North Bluff Ridge (510, 330, y=26.6)
    #     down onto Lighthouse Terrace (510, 347, y=19.0) so racers drive smoothly onto the ramp!
    causeway_steps = 5
    for i in range(causeway_steps):
        t0 = i / causeway_steps
        t1 = (i + 1) / causeway_steps
        tm = 0.5 * (t0 + t1)
        z0 = lerp(328.0, 347.5, t0)
        z1 = lerp(328.0, 347.5, t1)
        zm = 0.5 * (z0 + z1)
        y0 = lerp(terrain_height(510.0, 328.0) - 0.1, y_terrace, t0)
        y1 = lerp(terrain_height(510.0, 328.0) - 0.1, y_terrace, t1)
        ym = 0.5 * (y0 + y1)
        seg_len = math.hypot(z1 - z0, y1 - y0) + 0.4
        pitch = math.atan2(y1 - y0, z1 - z0)
        # Roadway slab (local +X oriented along +Z => yaw = +pi/2)
        add_box(bm, (510.0, ym - 0.35, zm), (seg_len, 0.8, 9.6), 0, yaw_rad=math.pi * 0.5, pitch_rad=pitch)
        # Side guardrails
        for side in (-4.4, 4.4):
            add_box(bm, (510.0 + side, ym + 0.45, zm), (seg_len, 0.85, 0.45), 1, yaw_rad=math.pi * 0.5, pitch_rad=pitch)
        # Grounded masonry pier down into cliff
        pier_bot = min(terrain_height(510.0, zm) - 3.5, ym - 12.0)
        pier_h = max(1.0, (ym - 0.5) - pier_bot)
        add_box(bm, (510.0, pier_bot + pier_h * 0.5, zm), (2.4, pier_h, 8.6), 1)

    # 1C. 8 Alternating Crimson-Red & Crisp-White Striped Tapered Tower Bands (y=19.0 -> 81.5 m)
    tower_bot = y_terrace
    tower_top = y_top - 20.2  # ~81.56 m
    num_bands = 8
    r_tower_bot = 10.4
    r_tower_top = 5.6
    for i in range(num_bands):
        t0 = i / num_bands
        t1 = (i + 1) / num_bands
        yb = lerp(tower_bot, tower_top, t0)
        yt = lerp(tower_bot, tower_top, t1)
        rb = lerp(r_tower_bot, r_tower_top, t0)
        rt = lerp(r_tower_bot, r_tower_top, t1)
        mat_i = 2 if i % 2 == 0 else 3  # Alternating vibrant red & white
        add_cylinder(bm, (lx, yb, lz), rb, rt, yt - yb, 16, mat_i, cap_bottom=(i == 0), cap_top=(i == num_bands - 1))

        # Recessed glowing porthole windows on white bands
        if i % 2 == 1:
            ym = 0.5 * (yb + yt)
            rm = 0.5 * (rb + rt) + 0.15
            for w_idx in range(4):
                wang = w_idx * (math.pi * 0.5) + i * 0.4
                wx = lx + rm * math.cos(wang)
                wz = lz + rm * math.sin(wang)
                add_box(bm, (wx, ym, wz), (0.65, 2.2, 1.35), 11, yaw_rad=wang)

    # 1D. Watch Gallery Deck, Glowing Fresnel Beacon Lantern & Copper Cupola (81.56 -> 101.76 m)
    y_gal = tower_top
    add_cylinder(bm, (lx, y_gal - 1.2, lz), 5.6, 8.8, 1.8, 16, 1)  # Corbelled stone bracket
    add_cylinder(bm, (lx, y_gal + 0.6, lz), 8.8, 8.8, 1.1, 16, 0)  # Gallery floor deck
    # Iron gallery handrail ring + posts
    for p in range(12):
        ang = (2.0 * math.pi * p) / 12
        px = lx + 8.3 * math.cos(ang)
        pz = lz + 8.3 * math.sin(ang)
        add_box(bm, (px, y_gal + 2.6, pz), (0.32, 2.0, 0.32), 4)
    gal_ring_pts = [
        (lx + 8.3 * math.cos(2.0 * math.pi * k / 16), y_gal + 3.5, lz + 8.3 * math.sin(2.0 * math.pi * k / 16))
        for k in range(17)
    ]
    add_polyline_tube(bm, gal_ring_pts, 0.22, 5, 4)

    # Glowing Fresnel Lantern Room (y_gal + 1.7 -> y_gal + 11.4)
    y_lan = y_gal + 1.7
    lan_h = 9.7
    add_cylinder(bm, (lx, y_lan, lz), 5.9, 5.9, 1.6, 14, 2)  # Red watch-room drum base
    add_cylinder(bm, (lx, y_lan + 1.6, lz), 5.3, 5.3, lan_h - 1.6, 14, 5)  # Glowing golden Fresnel glass
    # Dark vertical lantern mullions
    for m in range(8):
        ang = (2.0 * math.pi * m) / 8
        mx = lx + 5.55 * math.cos(ang)
        mz = lz + 5.55 * math.sin(ang)
        add_box(bm, (mx, y_lan + 1.6 + (lan_h - 1.6) * 0.5, mz), (0.38, lan_h - 1.4, 0.38), 4, yaw_rad=ang)

    # Dual glowing rotating beacon light cones projecting across Crescent Bay!
    for b_yaw in (math.radians(215.0), math.radians(35.0)):
        bx0 = lx + 5.6 * math.cos(b_yaw)
        bz0 = lz + 5.6 * math.sin(b_yaw)
        bx1 = lx + 24.0 * math.cos(b_yaw)
        bz1 = lz + 24.0 * math.sin(b_yaw)
        add_tube_segment(bm, (bx0, y_lan + 5.8, bz0), (bx1, y_lan + 4.4, bz1), 1.8, 5.2, 8, 5, cap_ends=False)

    # Copper Cupola Dome & Lightning Spire reaching exact y_top (95 m above bluff base!)
    y_cup = y_lan + lan_h
    add_cylinder(bm, (lx, y_cup, lz), 6.4, 5.8, 1.0, 14, 4)  # Eave cornice
    add_cylinder(bm, (lx, y_cup + 1.0, lz), 5.8, 3.2, 3.0, 14, 6)  # Lower dome
    add_cylinder(bm, (lx, y_cup + 4.0, lz), 3.2, 0.5, 2.2, 12, 6)  # Upper dome
    spire_h = max(1.8, y_top - (y_cup + 6.2))
    add_cylinder(bm, (lx, y_cup + 6.2, lz), 0.45, 0.06, spire_h, 8, 9)  # Golden lightning finial

    # 1E. Exterior Spiral Glide-Takeoff Ramp winding 1.65 turns (y=19.2 -> 59.0 m)
    spiral_segs = 38
    ang_start = -math.pi * 0.52  # Starts on north side right off the stone causeway
    ang_end = ang_start + 1.62 * 2.0 * math.pi  # Ends facing SW (~225 deg) over Crescent Bay!
    y_sp_start = y_terrace + 0.35
    y_sp_end = 58.0
    ramp_w = 5.4

    prev_pts = None
    launch_end_pos = (lx, y_sp_end, lz)
    launch_yaw_deg = 225.0
    for i in range(spiral_segs + 1):
        t = i / spiral_segs
        ang = lerp(ang_start, ang_end, t)
        y_curr = lerp(y_sp_start, y_sp_end, t)
        # Hug the tapering lighthouse tower cleanly
        tower_r = lerp(r_tower_bot, r_tower_top, clamp((y_curr - tower_bot) / (tower_top - tower_bot), 0.0, 1.0))
        r_in = tower_r - 0.3
        r_out = tower_r + ramp_w
        ca, sa = math.cos(ang), math.sin(ang)

        p_in_top = (lx + r_in * ca, y_curr, lz + r_in * sa)
        p_out_top = (lx + r_out * ca, y_curr + 0.35, lz + r_out * sa)  # Slight outer banking!
        p_in_bot = (lx + r_in * ca, y_curr - 0.75, lz + r_in * sa)
        p_out_bot = (lx + r_out * ca, y_curr - 0.45, lz + r_out * sa)

        curr_verts = [
            bm.verts.new(g2b(*p_in_top)),
            bm.verts.new(g2b(*p_out_top)),
            bm.verts.new(g2b(*p_out_bot)),
            bm.verts.new(g2b(*p_in_bot)),
        ]
        if prev_pts is not None:
            # Top drivable wooden surface, outer edge, bottom soffit
            f_top = bm.faces.new((prev_pts[0], prev_pts[1], curr_verts[1], curr_verts[0]))
            f_out = bm.faces.new((prev_pts[1], prev_pts[2], curr_verts[2], curr_verts[1]))
            f_bot = bm.faces.new((prev_pts[2], prev_pts[3], curr_verts[3], curr_verts[2]))
            f_top.material_index = 7 if i < spiral_segs - 4 else 8
            f_out.material_index = 2 if (i % 3 == 0) else 3
            f_bot.material_index = 4
        prev_pts = curr_verts

        # Cantilever steel support strut every 3 segments anchoring ramp into tower
        if i % 3 == 0 and i > 0:
            strut_top = (lx + (r_out - 0.7) * ca, y_curr - 0.4, lz + (r_out - 0.7) * sa)
            strut_base = (lx + (tower_r - 0.4) * ca, y_curr - 4.2, lz + (tower_r - 0.4) * sa)
            add_tube_segment(bm, strut_base, strut_top, 0.36, 0.32, 6, 4)

        if i == spiral_segs:
            r_mid = 0.5 * (r_in + r_out)
            launch_end_pos = (lx + r_mid * ca, y_curr + 0.2, lz + r_mid * sa)
            # Tangent direction (+ang goes clockwise in XZ => (-sin(ang), cos(ang)))
            tx, tz = -sa, ca
            launch_yaw_deg = math.degrees(math.atan2(tz, tx))

    # Dramatic cantilevered Glide-Takeoff Lip extending 11 m tangent off the spiral summit!
    lyaw = math.radians(launch_yaw_deg)
    lip_cx = launch_end_pos[0] + 5.0 * math.cos(lyaw)
    lip_cz = launch_end_pos[2] + 5.0 * math.sin(lyaw)
    add_ramp_wedge(bm, (lip_cx, y_sp_end - 0.2, lip_cz), 11.5, 6.6, 2.8, 8, yaw_rad=lyaw, lip_height=0.45)
    # Glowing gold chevron bar at takeoff tip
    tip_x = launch_end_pos[0] + 10.2 * math.cos(lyaw)
    tip_z = launch_end_pos[2] + 10.2 * math.sin(lyaw)
    add_box(bm, (tip_x, y_sp_end + 2.75, tip_z), (1.0, 0.3, 6.2), 9, yaw_rad=lyaw)

    RAMPS.append(
        {
            "id": "Ramp_MegaHarbor_LighthouseSpiral",
            "position": r3(lip_cx, y_sp_end + 1.3, lip_cz),
            "size": [11.5, 2.8, 6.6],
            "launch_velocity": 34.0,
            "yaw_deg": round(launch_yaw_deg, 1),
        }
    )

    # 1F. Lighthouse Keeper's Cottage nestled on the upper rocky bluff at (526, 334)
    kx, kz = 526.0, 334.0
    ky_yaw = math.radians(-18.0)
    ky_floor = sample_max_terrain(kx, kz, 6.5, 5.0, ky_yaw) + 0.25  # ~27.8 m
    ky_min = sample_min_terrain(kx, kz, 7.2, 5.8, ky_yaw) - 3.5
    fnd_h = max(2.0, ky_floor - ky_min)
    # Grounded stone cellar plinth
    add_box(bm, (kx, ky_min + fnd_h * 0.5, kz), (13.6, fnd_h, 10.4), 0, yaw_rad=ky_yaw)
    # Crisp whitewashed cottage walls
    add_box(bm, (kx, ky_floor + 3.0, kz), (12.6, 6.0, 9.2), 3, yaw_rad=ky_yaw)
    # Coral-red pitched roof
    add_pitched_roof(bm, (kx, ky_floor + 6.0, kz), 14.0, 10.8, 4.4, 10, yaw_rad=ky_yaw)
    # Stone chimney
    ch_x, ch_z = local_to_world_xz(kx, kz, ky_yaw, 3.8, -2.2)
    add_box(bm, (ch_x, ky_floor + 9.2, ch_z), (1.7, 5.0, 1.7), 1, yaw_rad=ky_yaw)
    # Warm glowing cottage windows + timber door
    for w_lx in (-3.4, 0.2, 3.6):
        wx, wz = local_to_world_xz(kx, kz, ky_yaw, w_lx, 4.68)
        add_box(bm, (wx, ky_floor + 3.1, wz), (1.7, 1.8, 0.25), 11, yaw_rad=ky_yaw)
    px, pz = local_to_world_xz(kx, kz, ky_yaw, 0.0, 6.1)
    add_box(bm, (px, ky_floor - 0.15, pz), (11.0, 0.4, 3.2), 7, yaw_rad=ky_yaw)
    for post_lx in (-5.0, -1.8, 1.8, 5.0):
        post_x, post_z = local_to_world_xz(kx, kz, ky_yaw, post_lx, 7.3)
        add_box(bm, (post_x, ky_floor + 1.8, post_z), (0.35, 3.6, 0.35), 12, yaw_rad=ky_yaw)
    # Porch overhang roof
    add_box(bm, (px, ky_floor + 3.7, pz), (11.4, 0.45, 3.6), 10, yaw_rad=ky_yaw, pitch_rad=0.0)

    finalize_object("Collider_MegaHarbor_LighthouseComplex", bm, mat_list, parent=root)

    # Lighthouse Sea-Breeze Thermal Updraft right off the Spiral Takeoff Lip
    UPDRAFTS.append(
        {
            "id": "Updraft_MegaHarbor_LighthouseThermal",
            "position": r3(lx - 18.0, y_terrace + 12.0, lz + 18.0),
            "radius": 16.0,
            "height": 68.0,
            "lift": 24.0,
        }
    )

    LANDMARKS.append(
        {
            "id": "sunport_striped_lighthouse",
            "name": "95 m Sunport Striped Coastal Lighthouse & Keeper's Cottage",
            "position": r3(lx, y_base, lz),
            "radius": 28.0,
            "height": LIGHTHOUSE_TOTAL_HEIGHT,
        }
    )


# ---------------------------------------------------------------------------
# 2. Harbor Drydock Boat-Shed Garage at (+370, +390)
# ---------------------------------------------------------------------------


def build_drydock_garage(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Vaulted timber-and-steel boat hangar straddling a turquoise drydock canal."""
    mat_list = [
        mats["concrete"],       # 0
        mats["wood_plank"],     # 1
        mats["wood_dark"],      # 2
        mats["hangar_blue"],    # 3
        mats["steel_dark"],     # 4
        mats["steel_light"],    # 5
        mats["crane_red"],      # 6
        mats["hazard_yellow"],  # 7
        mats["canal_water"],    # 8
        mats["repair_glow"],    # 9
        mats["boost_cyan"],     # 10
        mats["boost_gold"],     # 11
        mats["lh_white"],       # 12
    ]
    bm = bmesh.new()

    gx, gz = DRYDOCK_X, DRYDOCK_Z
    yaw = math.radians(DRYDOCK_YAW_DEG)
    y_deck = terrain_height(gx, gz) + 0.35  # ~6.34 m

    def wpt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        wx, wz = local_to_world_xz(gx, gz, yaw, lx, lz)
        return (wx, y_deck + ly, wz)

    hangar_len = 44.0
    hangar_w = 30.0
    canal_w = 7.4
    quay_w = (hangar_w - canal_w) * 0.5  # 11.3 m each side

    # 2A. Massive Grounded Concrete Quay Foundations (y = -9.0 -> y_deck) flanking central canal
    quay_bot = -9.0
    quay_h = y_deck - quay_bot
    for side in (-1.0, 1.0):
        qz = side * (canal_w * 0.5 + quay_w * 0.5)
        add_box(bm, wpt(0.0, -quay_h * 0.5, qz), (hangar_len + 4.0, quay_h, quay_w), 0, yaw_rad=yaw)
        # Warm timber boat-shed planking top apron
        add_box(bm, wpt(0.0, 0.14, qz), (hangar_len + 2.0, 0.28, quay_w - 0.6), 1, yaw_rad=yaw)

    # 2B. Shimmering Turquoise Drydock Canal Trough down the center (recessed -1.1 m below deck)
    add_box(bm, wpt(2.0, -4.8, 0.0), (hangar_len + 8.0, 7.2, canal_w + 0.6), 0, yaw_rad=yaw)  # Canal bed
    add_box(bm, wpt(2.0, -0.95, 0.0), (hangar_len + 8.0, 0.35, canal_w), 8, yaw_rad=yaw)  # Turquoise water surface
    # Heavy drive-over timber & steel catwalk bridges across the canal so players roll smoothly inside!
    for bx in (-17.0, 0.0, 17.0):
        add_box(bm, wpt(bx, 0.02, 0.0), (7.6, 0.38, canal_w + 1.2), 1, yaw_rad=yaw)
        add_box(bm, wpt(bx, 0.12, 0.0), (6.6, 0.22, canal_w - 0.8), 5, yaw_rad=yaw)

    # 2C. West Landward Approach Ramp connecting terrain (~8.2 m at lx=-28) smoothly into y_deck (~6.34 m)
    west_tx, west_tz = local_to_world_xz(gx, gz, yaw, -28.0, 0.0)
    y_west = terrain_height(west_tx, west_tz)
    slope_dy = y_west - y_deck
    ramp_len = 11.0
    pitch_in = math.atan2(-slope_dy, ramp_len)
    add_box(
        bm,
        wpt(-25.5, slope_dy * 0.5 - 0.25, 0.0),
        (ramp_len, 0.8, 16.0),
        1,
        yaw_rad=yaw,
        pitch_rad=pitch_in,
    )

    # 2D. Vaulted Coastal Timber-and-Steel Boat Hangar Ribs & Roof (arch apex y_deck + 17.5 m)
    wall_h = 9.2
    arch_r = hangar_w * 0.5  # 15.0 m
    rib_xs = [-21.0, -14.0, -7.0, 0.0, 7.0, 14.0, 21.0]
    for rx in rib_xs:
        # Timber side columns
        for side in (-1.0, 1.0):
            add_box(bm, wpt(rx, wall_h * 0.5, side * (arch_r - 0.7)), (1.1, wall_h, 1.2), 2, yaw_rad=yaw)
        # Steel-and-timber arched roof rib
        add_torus_arch(
            bm,
            wpt(rx, wall_h, 0.0),
            arch_r - 0.6,
            0.55,
            10,
            5,
            4,
            yaw_rad=yaw,
            start_ang=0.0,
            end_ang=math.pi,
        )

    # Side coastal timber walls with open airy breezeway windows
    for side in (-1.0, 1.0):
        wz = side * (arch_r - 0.35)
        add_box(bm, wpt(0.0, 2.0, wz), (hangar_len, 4.0, 0.65), 12, yaw_rad=yaw)  # Lower white wainscoting
        add_box(bm, wpt(0.0, 8.2, wz), (hangar_len, 2.2, 0.65), 3, yaw_rad=yaw)  # Upper maritime fascia

    # Vaulted Blue-Teal Barrel Roof Shell spanning all ribs (9 faceted barrel panels, low-poly & clean!)
    barrel_segs = 8
    for i in range(barrel_segs):
        a0 = math.pi * (i / barrel_segs)
        a1 = math.pi * ((i + 1) / barrel_segs)
        am = 0.5 * (a0 + a1)
        chord = 2.0 * (arch_r + 0.2) * math.sin(math.pi / (2.0 * barrel_segs)) + 0.35
        ry = wall_h + (arch_r + 0.15) * math.sin(am)
        rz = (arch_r + 0.15) * math.cos(am)
        # Skip thin skylight slot near crown or make crown panel crisp white skylight!
        roof_mat = 12 if i in (3, 4) else 3
        # Build panel directly from 4 corners for exact orientation
        p_a = (-(hangar_len * 0.5 + 1.0), wall_h + (arch_r + 0.2) * math.sin(a0), (arch_r + 0.2) * math.cos(a0))
        p_b = (hangar_len * 0.5 + 1.0, wall_h + (arch_r + 0.2) * math.sin(a0), (arch_r + 0.2) * math.cos(a0))
        p_c = (hangar_len * 0.5 + 1.0, wall_h + (arch_r + 0.2) * math.sin(a1), (arch_r + 0.2) * math.cos(a1))
        p_d = (-(hangar_len * 0.5 + 1.0), wall_h + (arch_r + 0.2) * math.sin(a1), (arch_r + 0.2) * math.cos(a1))
        thick = 0.55
        v_top = [bm.verts.new(g2b(*wpt(*p))) for p in (p_a, p_b, p_c, p_d)]
        v_bot = [
            bm.verts.new(g2b(*wpt(p[0], p[1] - thick * math.sin(am), p[2] - thick * math.cos(am))))
            for p in (p_a, p_b, p_c, p_d)
        ]
        f_list = [
            bm.faces.new((v_top[0], v_top[1], v_top[2], v_top[3])),
            bm.faces.new((v_bot[3], v_bot[2], v_bot[1], v_bot[0])),
            bm.faces.new((v_top[0], v_bot[0], v_bot[1], v_top[1])),
            bm.faces.new((v_top[2], v_bot[2], v_bot[3], v_top[3])),
            bm.faces.new((v_top[1], v_bot[1], v_bot[2], v_top[2])),
            bm.faces.new((v_top[3], v_bot[3], v_bot[0], v_top[0])),
        ]
        _set_mat(f_list, roof_mat)

    # Bold Front & Rear Gable Header Beams (high clearance for flying/gliding machines!)
    for end_x in (-hangar_len * 0.5, hangar_len * 0.5):
        add_box(bm, wpt(end_x, wall_h + 1.6, 0.0), (1.1, 2.2, hangar_w - 2.0), 6, yaw_rad=yaw)
        add_box(bm, wpt(end_x, wall_h + 1.6, 0.0), (1.25, 0.55, 16.0), 11, yaw_rad=yaw)

    # 2E. Overhead Hoist Gantry Crane inside the vaulted hangar
    for side in (-1.0, 1.0):
        add_box(bm, wpt(0.0, wall_h + 0.4, side * 11.4), (hangar_len - 2.0, 0.9, 0.8), 7, yaw_rad=yaw)
    # Cross bridge beam at lx = 4.0 m
    add_box(bm, wpt(4.0, wall_h + 1.2, 0.0), (2.2, 1.2, 23.6), 7, yaw_rad=yaw)
    add_box(bm, wpt(4.0, wall_h + 0.3, 0.0), (2.6, 1.3, 3.2), 6, yaw_rad=yaw)  # Hoist winch trolley
    # Suspended steel cables & spreader hoist bar
    for cz_off in (-1.2, 1.2):
        add_tube_segment(bm, wpt(4.0, wall_h - 0.3, cz_off), wpt(4.0, wall_h - 4.2, cz_off), 0.12, 0.12, 5, 4)
    add_box(bm, wpt(4.0, wall_h - 4.4, 0.0), (1.0, 0.65, 3.4), 7, yaw_rad=yaw)

    # 2F. 3 Circular Turntable Machine Bays (with brushed steel discs & glowing cyan rims)
    turntable_locals = [
        (-9.0, -9.2),
        (9.0, -9.2),
        (-2.0, 9.2),
    ]
    turntable_world = []
    for tx_l, tz_l in turntable_locals:
        pos = wpt(tx_l, 0.28, tz_l)
        add_cylinder(bm, pos, 4.3, 4.1, 0.28, 16, 5)
        add_cylinder(bm, (pos[0], pos[1] + 0.04, pos[2]), 4.55, 4.55, 0.14, 16, 10)
        turntable_world.append(r3(pos[0], pos[1] + 0.35, pos[2]))

    # 2G. Iconic Glowing Emerald-Cyan Repair Ring at the center of the Drydock Garage!
    add_torus_arch(
        bm,
        wpt(0.0, 0.35, 0.0),
        5.8,
        0.42,
        14,
        6,
        9,
        yaw_rad=yaw,
        start_ang=0.0,
        end_ang=math.pi,
    )
    # Glowing floor halo ring at drydock center
    add_cylinder(bm, wpt(0.0, 0.24, 0.0), 4.6, 4.6, 0.10, 18, 9)
    add_cylinder(bm, wpt(0.0, 0.28, 0.0), 3.6, 3.6, 0.12, 18, 5)

    # 2H. Dramatic Bow Launch Ramp extending out the seaward East mouth over the bay!
    bow_cx, bow_cy, bow_cz = wpt(29.0, 0.0, 0.0)
    add_ramp_wedge(bm, (bow_cx, bow_cy, bow_cz), 15.0, 10.6, 4.6, 1, yaw_rad=yaw, lip_height=0.35)
    # Glowing boost chevrons on bow launch ramp
    add_box(bm, wpt(31.0, 3.05, 0.0), (4.0, 0.25, 7.6), 10, yaw_rad=yaw, pitch_rad=math.atan2(4.25, 15.0))
    add_box(bm, wpt(35.8, 4.55, 0.0), (1.1, 0.35, 10.4), 11, yaw_rad=yaw)
    # Grounded concrete support piers beneath the Bow Launch Ramp down to seabed
    for p_lx in (24.0, 34.0):
        for p_lz in (-4.4, 4.4):
            px, py, pz = wpt(p_lx, 0.0, p_lz)
            add_cylinder(bm, (px, SEABED_DEPTH, pz), 0.95, 0.75, (y_deck + 0.2) - SEABED_DEPTH, 8, 0)

    finalize_object("Collider_MegaHarbor_DrydockGarage", bm, mat_list, parent=root)

    # Register Garage, Bow Launch Ramp, Entry Boost Pad, and Landmark in manifest
    GARAGES.append(
        {
            "id": "harbor_drydock",
            "name": "Sunport Harbor Drydock Boat-Shed Garage",
            "biome": "harbor",
            "position": r3(gx, y_deck + 0.3, gz),
            "yaw_deg": DRYDOCK_YAW_DEG,
            "size": [hangar_len, 22.0, hangar_w],
            "repair_ring": r3(gx, y_deck + 0.35, gz),
            "turntable_bays": turntable_world,
            "entrance": r3(*wpt(-22.0, 0.3, 0.0)),
            "bow_launch_exit": r3(*wpt(36.0, 4.6, 0.0)),
        }
    )
    RAMPS.append(
        {
            "id": "Ramp_MegaHarbor_DrydockBow",
            "position": r3(bow_cx, y_deck + 2.3, bow_cz),
            "size": [15.0, 4.6, 10.6],
            "launch_velocity": 26.5,
            "yaw_deg": DRYDOCK_YAW_DEG,
        }
    )
    LANDMARKS.append(
        {
            "id": "harbor_drydock_garage",
            "name": "Harbor Drydock Boat-Shed Garage",
            "position": r3(gx, y_deck, gz),
            "radius": 26.0,
            "height": 23.0,
        }
    )


# ---------------------------------------------------------------------------
# 3. Grand Maritime Port: Boardwalk, 4 Long Wooden Shipping Piers & Drawbridge
# ---------------------------------------------------------------------------


def build_boardwalk_piers_and_drawbridge(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Sweeping coastal boardwalk, 4 long wooden shipping piers, and switch-activated Drawbridge."""
    mat_list = [
        mats["wood_plank"],     # 0
        mats["wood_dark"],      # 1
        mats["wood_piling"],    # 2
        mats["crane_red"],      # 3
        mats["lh_white"],       # 4
        mats["steel_dark"],     # 5
        mats["hazard_yellow"],  # 6
        mats["beacon_glow"],    # 7
        mats["boost_cyan"],     # 8
        mats["boost_gold"],     # 9
        mats["switch_green"],   # 10
        mats["concrete"],       # 11
    ]
    bm = bmesh.new()

    # 3A. Sweeping Coastal Timber Boardwalk hugging Crescent Bay shoreline
    bw_pts = [
        (338.0, 544.0),
        (350.0, 518.0),
        (360.0, 492.0),  # Pier 4 junction
        (370.0, 462.0),
        (380.0, 434.0),  # Pier 3 junction
        (392.0, 408.0),  # Drydock south quay
        (400.0, 376.0),  # Pier 2 junction
        (424.0, 368.0),
        (448.0, 366.0),  # Pier 1 junction
        (476.0, 362.0),  # Lighthouse cove boardwalk
    ]
    bw_y = [max(terrain_height(x, z) + 0.45, 3.2) for x, z in bw_pts]
    bw_w = 8.4

    for i in range(len(bw_pts) - 1):
        x0, z0 = bw_pts[i]
        x1, z1 = bw_pts[i + 1]
        y0, y1 = bw_y[i], bw_y[i + 1]
        xm, ym, zm = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
        dx, dz = x1 - x0, z1 - z0
        horiz = math.hypot(dx, dz)
        seg_len = math.hypot(horiz, y1 - y0) + 1.0
        yaw = math.atan2(dz, dx)
        pitch = math.atan2(y1 - y0, horiz)
        add_box(bm, (xm, ym - 0.25, zm), (seg_len, 0.55, bw_w), 0, yaw_rad=yaw, pitch_rad=pitch)
        # Side timber curbs
        for side in (-bw_w * 0.47, bw_w * 0.47):
            cx_s, cz_s = local_to_world_xz(xm, zm, yaw, 0.0, side)
            add_box(bm, (cx_s, ym + 0.22, cz_s), (seg_len, 0.42, 0.45), 1, yaw_rad=yaw, pitch_rad=pitch)
        # Grounded timber pilings down into sand/seabed
        for frac in (0.15, 0.85):
            px = lerp(x0, x1, frac)
            pz = lerp(z0, z1, frac)
            py = lerp(y0, y1, frac)
            for side in (-bw_w * 0.42, bw_w * 0.42):
                wx, wz = local_to_world_xz(px, pz, yaw, 0.0, side)
                bot_y = min(terrain_height(wx, wz) - 2.5, -2.0)
                add_cylinder(bm, (wx, bot_y, wz), 0.42, 0.38, py - bot_y, 6, 2)

    # 3B. 4 Long Wooden Shipping Piers extending into the Turquoise Crescent Bay
    piers = [
        # (name, start_xz, end_xz, width, deck_y, has_tip_ramp)
        ("Pier1_NorthPort", (448.0, 366.0), (454.0, 428.0), 11.2, 3.2, False),
        ("Pier2_CentralGrand", (400.0, 376.0), (442.0, 434.0), 12.0, 3.4, True),
        ("Pier3_SouthQuay", (380.0, 434.0), (442.0, 456.0), 11.2, 3.4, False),
        ("Pier4_BeachPromenade", (360.0, 492.0), (422.0, 502.0), 10.0, 3.0, False),
    ]
    for pname, (sx, sz), (ex, ez), pw, py, has_tip_ramp in piers:
        dx, dz = ex - sx, ez - sz
        plen = math.hypot(dx, dz)
        yaw = math.atan2(dz, dx)
        mx, mz = 0.5 * (sx + ex), 0.5 * (sz + ez)

        # Main timber plank deck + dark structural under-stringers
        add_box(bm, (mx, py - 0.30, mz), (plen + 2.0, 0.60, pw), 0, yaw_rad=yaw)
        for side in (-pw * 0.45, pw * 0.45):
            ux, uz = local_to_world_xz(mx, mz, yaw, 0.0, side)
            add_box(bm, (ux, py - 0.78, uz), (plen + 1.5, 0.55, 0.65), 1, yaw_rad=yaw)

        # Grounded timber pilings driven down into seabed (-12.5 m) every ~14 m + bollards
        num_bents = max(4, int(plen // 14.0))
        for b in range(num_bents + 1):
            t = b / num_bents
            bx, bz = lerp(sx, ex, t), lerp(sz, ez, t)
            for side in (-pw * 0.44, pw * 0.44):
                px, pz = local_to_world_xz(bx, bz, yaw, 0.0, side)
                p_bot = min(terrain_height(px, pz) - 2.0, SEABED_DEPTH)
                p_top = py + 1.1 if (b % 2 == 1) else py - 0.25
                add_cylinder(bm, (px, p_bot, pz), 0.48, 0.42, p_top - p_bot, 6, 2, cap_bottom=False, cap_top=(b % 2 == 1))
                # Red mooring bollard cap on alternating outer posts
                if b % 2 == 1:
                    add_cylinder(bm, (px, py + 1.05, pz), 0.52, 0.48, 0.26, 6, 3, cap_bottom=False)

        # Pier-head coastal beacon lanterns on both seaward corners
        for side in (-pw * 0.43, pw * 0.43):
            lx, lz = local_to_world_xz(ex, ez, yaw, -1.2, side)
            add_cylinder(bm, (lx, py, lz), 0.24, 0.18, 4.4, 6, 5)
            add_box(bm, (lx, py + 4.65, lz), (0.85, 1.05, 0.85), 7)
            add_cylinder(bm, (lx, py + 5.2, lz), 0.68, 0.06, 0.55, 6, 3)

        # Pier 2 dramatic seaward Launch Ramp aimed straight across cove toward Cargo Ship & Geyser 1!
        if has_tip_ramp:
            rx, rz = local_to_world_xz(ex, ez, yaw, -5.5, 0.0)
            add_ramp_wedge(bm, (rx, py, rz), 13.0, 9.2, 3.4, 0, yaw_rad=yaw, lip_height=0.25)
            cx_b, cz_b = local_to_world_xz(ex, ez, yaw, -3.5, 0.0)
            add_box(bm, (cx_b, py + 2.3, cz_b), (3.6, 0.22, 6.8), 8, yaw_rad=yaw, pitch_rad=math.atan2(3.15, 13.0))
            RAMPS.append(
                {
                    "id": "Ramp_MegaHarbor_Pier2Tip",
                    "position": r3(rx, py + 1.7, rz),
                    "size": [13.0, 3.4, 9.2],
                    "launch_velocity": 24.5,
                    "yaw_deg": round(math.degrees(yaw), 1),
                }
            )

    # 3C. Switch-Activated Twin-Leaf Bascule Harbor Drawbridge spanning Pier 2 <-> Pier 3!
    # Connects Pier 2 side (425.0, 412.0) to Pier 3 side (414.0, 444.0) at deck y = 3.4 m
    db_p2 = (424.5, 412.5)
    db_p3 = (414.5, 444.5)
    db_dx = db_p3[0] - db_p2[0]
    db_dz = db_p3[1] - db_p2[1]
    db_span = math.hypot(db_dx, db_dz)  # ~33.5 m
    db_yaw = math.atan2(db_dz, db_dx)
    db_mid = (0.5 * (db_p2[0] + db_p3[0]), 0.5 * (db_p2[1] + db_p3[1]))
    db_y = 3.4
    db_w = 9.4

    # Twin red-and-white counterweighted bascule towers at both abutments
    for end_pt, flip in ((db_p2, 1.0), (db_p3, -1.0)):
        ax, az = end_pt
        for side in (-db_w * 0.56, db_w * 0.56):
            tx, tz = local_to_world_xz(ax, az, db_yaw, flip * 1.2, side)
            # Grounded underwater marine caisson + red steel tower
            add_cylinder(bm, (tx, SEABED_DEPTH, tz), 1.35, 1.15, db_y - SEABED_DEPTH, 8, 11)
            add_box(bm, (tx, db_y + 5.8, tz), (2.2, 11.6, 2.2), 3, yaw_rad=db_yaw)
            add_box(bm, (tx, db_y + 12.1, tz), (1.3, 1.1, 1.3), 7, yaw_rad=db_yaw)  # Beacon lamp
        # Overhead truss portal & yellow counterweight beam
        px, pz = local_to_world_xz(ax, az, db_yaw, flip * 1.2, 0.0)
        add_box(bm, (px, db_y + 10.6, pz), (2.0, 1.8, db_w + 2.8), 4, yaw_rad=db_yaw)
        add_box(bm, (px, db_y + 12.0, pz), (2.4, 1.4, db_w + 1.0), 6, yaw_rad=db_yaw)

    # Twin steel bascule deck leaves (drivable bridge deck with yellow/dark hazard stripes)
    leaf_len = db_span * 0.5 - 0.35
    for sign in (-1.0, 1.0):
        lx, lz = local_to_world_xz(db_mid[0], db_mid[1], db_yaw, sign * (db_span * 0.25), 0.0)
        add_box(bm, (lx, db_y - 0.22, lz), (leaf_len, 0.52, db_w), 5, yaw_rad=db_yaw)
        # Side truss curbs
        for side in (-db_w * 0.46, db_w * 0.46):
            cx_l, cz_l = local_to_world_xz(lx, lz, db_yaw, 0.0, side)
            add_box(bm, (cx_l, db_y + 0.55, cz_l), (leaf_len, 1.1, 0.42), 3, yaw_rad=db_yaw)
    # Center glowing seam strip
    add_box(bm, (db_mid[0], db_y + 0.08, db_mid[1]), (1.1, 0.16, db_w - 0.8), 6, yaw_rad=db_yaw)

    # 2 Glowing Floor Pressure Switches controlling the Harbor Drawbridge
    sw_north = (416.0, 398.0, 3.45)  # On Pier 2 approach
    sw_south = (398.0, 440.5, 3.45)  # On Pier 3 approach
    for sw_id, (sx, sz, sy) in (
        ("Switch_MegaHarbor_Drawbridge_North", sw_north),
        ("Switch_MegaHarbor_Drawbridge_South", sw_south),
    ):
        add_cylinder(bm, (sx, sy, sz), 2.35, 2.25, 0.28, 12, 5)
        add_cylinder(bm, (sx, sy + 0.22, sz), 1.75, 1.65, 0.26, 12, 10)
        SWITCHES.append(
            {
                "id": sw_id,
                "position": r3(sx, sy + 0.35, sz),
                "radius": 2.35,
                "target": "Drawbridge_MegaHarbor_Channel",
                "action": "toggle_drawbridge_ramp",
            }
        )

    finalize_object("Collider_MegaHarbor_PiersAndDrawbridge", bm, mat_list, parent=root)

    LANDMARKS.append(
        {
            "id": "sunport_wooden_piers",
            "name": "Sunport 4 Grand Wooden Shipping Piers",
            "position": r3(422.0, 3.4, 438.0),
            "radius": 68.0,
            "height": 14.0,
        }
    )
    LANDMARKS.append(
        {
            "id": "harbor_drawbridge",
            "name": "Switch-Activated Harbor Bascule Drawbridge",
            "position": r3(db_mid[0], db_y, db_mid[1]),
            "radius": 20.0,
            "height": 15.0,
        }
    )


# ---------------------------------------------------------------------------
# 4. 3 Giant Red Portal Gantry Cranes
# ---------------------------------------------------------------------------


def build_red_gantry_cranes(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """3 towering maritime crimson red portal gantry cranes straddling yard & piers."""
    mat_list = [
        mats["crane_red"],      # 0
        mats["hazard_yellow"],  # 1
        mats["steel_dark"],     # 2
        mats["lh_white"],       # 3
        mats["window_warm"],    # 4
        mats["cont_yellow"],    # 5
        mats["concrete"],       # 6
    ]
    bm = bmesh.new()

    crane_specs = [
        # (name, x, z, base_y, yaw_deg, span_z, height, boom_len, has_suspended_box)
        ("Crane1_ContainerYard", 416.0, 326.0, terrain_height(416.0, 326.0), 8.0, 17.0, 29.0, 26.0, True),
        ("Crane2_Pier1Wharf", 450.0, 384.0, 3.2, 85.0, 13.5, 32.0, 30.0, False),
        ("Crane3_Pier3Quay", 406.0, 443.0, 3.4, 20.0, 13.5, 29.0, 26.0, True),
    ]

    for cname, cx, cz, by, yaw_deg, span_z, h, boom_len, has_box in crane_specs:
        yaw = math.radians(yaw_deg)

        def cpt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            wx, wz = local_to_world_xz(cx, cz, yaw, lx, lz)
            return (wx, by + ly, wz)

        hs = span_z * 0.5
        leg_x = 5.2

        # 4 Grounded Footing Caissons / Rails (always anchored into terrain or seabed!)
        for sx in (-leg_x, leg_x):
            for sz in (-hs, hs):
                fx, _, fz = cpt(sx, 0.0, sz)
                f_bot = min(terrain_height(fx, fz) - 2.5, by - 2.5)
                if f_bot < 0.0:
                    f_bot = SEABED_DEPTH
                add_box(bm, (fx, 0.5 * (f_bot + by), fz), (2.4, by - f_bot, 2.4), 6, yaw_rad=yaw)
                # Yellow/black hazard wheel bogie block
                add_box(bm, (fx, by + 1.0, fz), (2.8, 2.0, 2.0), 1, yaw_rad=yaw)

        # Side sill beams linking front & rear bogies
        for sz in (-hs, hs):
            add_box(bm, cpt(0.0, 1.3, sz), (leg_x * 2.0 + 2.4, 1.3, 1.3), 0, yaw_rad=yaw)

        # 4 Towering Red Portal A-Frame Legs tapering inward toward upper girder
        top_x = 2.8
        top_z = hs - 1.6
        for sx in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                p_bot = cpt(sx * leg_x, 2.0, sz * hs)
                p_top = cpt(sx * top_x, h - 4.0, sz * top_z)
                add_tube_segment(bm, p_bot, p_top, 0.88, 0.72, 6, 0, cap_ends=True)

        # Portal cross-braces & high clear-span bridge girder
        for sz in (-1.0, 1.0):
            add_box(bm, cpt(0.0, h * 0.55, sz * (hs - 0.9)), (leg_x * 1.5, 1.1, 0.9), 0, yaw_rad=yaw)
        add_box(bm, cpt(0.0, h - 4.0, 0.0), (top_x * 2.4, 2.2, span_z + 1.0), 0, yaw_rad=yaw)

        # Tall Apex A-Frame Mast & Diagonal Tension Stay Cables
        mast_top = h + 6.5
        for sz in (-top_z * 0.75, top_z * 0.75):
            add_tube_segment(bm, cpt(0.0, h - 3.0, sz), cpt(0.0, mast_top, sz * 0.55), 0.65, 0.45, 6, 0)
        add_box(bm, cpt(0.0, mast_top, 0.0), (1.6, 1.4, top_z * 1.1), 1, yaw_rad=yaw)

        # Long Cantilevered Red Steel Boom Jib extending forward (+X) & counter-jib (-X)
        boom_y = h - 1.8
        add_box(bm, cpt(boom_len * 0.25, boom_y, 0.0), (boom_len * 1.35, 1.8, 3.6), 0, yaw_rad=yaw)
        # White & red beacon tip at end of boom
        add_box(bm, cpt(boom_len * 0.9, boom_y + 1.2, 0.0), (1.8, 1.4, 3.8), 3, yaw_rad=yaw)
        # Tension stays from mast apex to boom tip & tail
        for sz in (-1.4, 1.4):
            add_tube_segment(bm, cpt(0.0, mast_top, sz * 1.6), cpt(boom_len * 0.85, boom_y + 0.8, sz), 0.16, 0.16, 4, 2)
            add_tube_segment(bm, cpt(0.0, mast_top, sz * 1.6), cpt(-boom_len * 0.40, boom_y + 0.8, sz), 0.16, 0.16, 4, 2)

        # Elevated Operator Glass Cab & Machinery House
        add_box(bm, cpt(-3.5, h - 0.2, 0.0), (5.8, 3.4, 4.4), 3, yaw_rad=yaw)
        add_box(bm, cpt(4.5, boom_y - 2.2, 0.0), (3.4, 2.8, 2.8), 4, yaw_rad=yaw)

        # Rolling Spreader Trolley & Optional Suspended Shipping Container
        trol_x = boom_len * 0.42
        add_box(bm, cpt(trol_x, boom_y - 1.5, 0.0), (3.6, 1.2, 3.2), 1, yaw_rad=yaw)
        if has_box:
            hang_y = boom_y - 10.5
            for cz_s in (-1.3, 1.3):
                add_tube_segment(bm, cpt(trol_x, boom_y - 2.0, cz_s), cpt(trol_x, hang_y + 1.6, cz_s), 0.10, 0.10, 4, 2)
            add_box(bm, cpt(trol_x, hang_y, 0.0), (9.6, 3.1, 3.2), 5, yaw_rad=yaw)

    finalize_object("Collider_MegaHarbor_RedGantryCranes", bm, mat_list, parent=root)


# ---------------------------------------------------------------------------
# 5. Huge Multi-Tier Shipping Container Stunt Park + Rooftop Ramps
# ---------------------------------------------------------------------------


def build_container_stunt_park(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Colorful 3-tier shipping container park with grounded concrete plinths & rooftop ramps."""
    mat_list = [
        mats["cont_red"],       # 0
        mats["cont_blue"],      # 1
        mats["cont_yellow"],    # 2
        mats["cont_teal"],      # 3
        mats["cont_orange"],    # 4
        mats["lh_white"],       # 5
        mats["concrete"],       # 6
        mats["steel_dark"],     # 7
        mats["boost_cyan"],     # 8
        mats["boost_gold"],     # 9
    ]
    bm = bmesh.new()

    cont_l = 12.2
    cont_h = 3.4
    cont_w = 3.8

    def add_grounded_container(
        cx: float,
        cz: float,
        tier: int,
        base_y: float,
        yaw_deg: float,
        mat_idx: int,
        length: float = cont_l,
        width: float = cont_w,
    ) -> float:
        """Place container at exact tier above base_y; tier 0 gets a grounded concrete plinth."""
        yaw = math.radians(yaw_deg)
        yb = base_y + tier * cont_h
        if tier == 0:
            min_t = sample_min_terrain(cx, cz, length * 0.5, width * 0.5, yaw) - 2.2
            plinth_h = max(0.8, yb - min_t)
            add_box(bm, (cx, min_t + plinth_h * 0.5, cz), (length + 0.6, plinth_h, width + 0.6), 6, yaw_rad=yaw)
        add_box(bm, (cx, yb + cont_h * 0.5, cz), (length, cont_h, width), mat_idx, yaw_rad=yaw)
        # Subtle corner frame trim posts so containers pop vividly in sunlight
        add_box(bm, (cx, yb + cont_h - 0.14, cz), (length + 0.12, 0.28, width + 0.12), 7, yaw_rad=yaw)
        return yb + cont_h  # Return exact roof elevation

    # 3 Stepped Yard Terraces matching the gentle natural eastward rise of the port apron
    y_west = sample_max_terrain(394.0, 318.0, 12.0, 12.0) + 0.15   # ~7.2 m
    y_mid = sample_max_terrain(416.0, 326.0, 14.0, 14.0) + 0.15    # ~10.4 m
    y_east = sample_max_terrain(440.0, 336.0, 12.0, 12.0) + 0.15   # ~13.8 m

    # --- Cluster A: West Container Stunt Yard (Tier 1 & Tier 2) ---
    add_grounded_container(390.0, 314.0, 0, y_west, 8.0, 1)
    add_grounded_container(390.0, 319.0, 0, y_west, 8.0, 3)
    add_grounded_container(390.0, 324.0, 0, y_west, 8.0, 2)
    # Tier 2 stunt deck platform
    r_west_t2 = add_grounded_container(393.0, 316.5, 1, y_west, 8.0, 0, width=7.8)

    # Entry ramp climbing from West Harbor Road (376, 315) onto Tier 1 -> Tier 2
    entry_y = terrain_height(376.0, 314.0)
    add_ramp_wedge(
        bm,
        (378.5, entry_y - 0.2, 315.5),
        12.5,
        8.6,
        (y_west + cont_h) - (entry_y - 0.2),
        7,
        yaw_rad=math.radians(8.0),
    )
    # Step-up ramp from West Tier 1 to West Tier 2
    add_ramp_wedge(bm, (382.5, y_west + cont_h, 316.5), 9.5, 7.2, cont_h, 7, yaw_rad=math.radians(8.0))

    # --- Cluster B: Central Mega Stunt Stack under Red Portal Gantry Crane 1 (Tier 1..3) ---
    add_grounded_container(415.0, 318.0, 0, y_mid, 8.0, 4)
    add_grounded_container(415.0, 323.0, 0, y_mid, 8.0, 0)
    add_grounded_container(415.0, 328.0, 0, y_mid, 8.0, 1)
    add_grounded_container(415.0, 333.0, 0, y_mid, 8.0, 5)
    # Tier 2 wide container runway
    r_mid_t2 = add_grounded_container(416.0, 322.0, 1, y_mid, 8.0, 2, length=13.5, width=8.2)
    add_grounded_container(416.0, 331.0, 1, y_mid, 8.0, 3, length=13.5, width=5.6)
    # Tier 3 apex rooftop stunt box!
    r_mid_t3 = add_grounded_container(419.0, 324.0, 2, y_mid, 8.0, 0, length=11.0, width=7.2)

    # Rooftop bridge connecting West Tier 2 (399, 317, r_west_t2) to Central Tier 2 (409, 322, r_mid_t2)
    br_y0, br_y1 = r_west_t2, r_mid_t2
    br_pitch = math.atan2(br_y1 - br_y0, 13.5)
    add_box(bm, (404.0, 0.5 * (br_y0 + br_y1) - 0.25, 319.5), (14.0, 0.55, 7.4), 7, yaw_rad=math.radians(20.0), pitch_rad=br_pitch)
    # Ramp from Central Tier 2 up onto Central Tier 3
    add_ramp_wedge(bm, (409.5, r_mid_t2, 324.0), 9.0, 6.8, cont_h, 7, yaw_rad=math.radians(8.0))

    # --- Cluster C: East Rooftop Launch Stack overlooking Pier 1 & Crescent Bay ---
    add_grounded_container(440.0, 330.0, 0, y_east, 12.0, 1)
    add_grounded_container(440.0, 335.0, 0, y_east, 12.0, 2)
    add_grounded_container(440.0, 340.0, 0, y_east, 12.0, 4)
    r_east_t2 = add_grounded_container(441.0, 335.0, 1, y_east, 12.0, 3, length=12.6, width=8.2)

    # Rooftop bridge from Central Tier 3 (425, 325, r_mid_t3) across to East Tier 2 (435, 334, r_east_t2)
    b2_y0, b2_y1 = r_mid_t3, r_east_t2
    add_box(
        bm,
        (429.5, 0.5 * (b2_y0 + b2_y1) - 0.22, 329.5),
        (13.5, 0.52, 7.2),
        7,
        yaw_rad=math.radians(38.0),
        pitch_rad=math.atan2(b2_y1 - b2_y0, 13.0),
    )

    # Dramatic Rooftop Stunt Launch Ramp perched on East Tier 2 aiming south down Pier 1 & into the Cove!
    add_ramp_wedge(bm, (443.0, r_east_t2, 338.5), 11.5, 7.6, 3.2, 8, yaw_rad=math.radians(82.0), lip_height=0.25)
    add_box(bm, (443.8, r_east_t2 + 3.25, 344.0), (1.0, 0.30, 7.4), 9, yaw_rad=math.radians(82.0))

    # Additional waterfront scatter container stack beside Pier 1 entrance
    y_p1_side = sample_max_terrain(432.0, 354.0, 6.0, 4.0) + 0.1
    add_grounded_container(432.0, 354.0, 0, y_p1_side, -6.0, 0)
    add_grounded_container(432.0, 354.0, 1, y_p1_side, -6.0, 5, length=10.0)

    finalize_object("Collider_MegaHarbor_ContainerStuntPark", bm, mat_list, parent=root)

    RAMPS.append(
        {
            "id": "Ramp_MegaHarbor_ContainerRooftop",
            "position": r3(443.0, r_east_t2 + 1.6, 338.5),
            "size": [11.5, 3.2, 7.6],
            "launch_velocity": 28.0,
            "yaw_deg": 82.0,
        }
    )
    BOOST_PADS.append(
        {
            "id": "BoostPad_MegaHarbor_ContainerTier2",
            "position": r3(415.0, r_mid_t2 + 0.15, 322.0),
            "size": [8.5, 0.20, 6.0],
            "impulse": 26.0,
            "yaw_deg": 8.0,
        }
    )
    LANDMARKS.append(
        {
            "id": "container_stunt_park",
            "name": "Multi-Tier Shipping Container Stunt Park",
            "position": r3(416.0, y_mid, 326.0),
            "radius": 38.0,
            "height": 18.0,
        }
    )


# ---------------------------------------------------------------------------
# 6. Tilted Mega Cargo Ship Takeoff Ramp Moored in Crescent Bay
# ---------------------------------------------------------------------------


def build_mega_cargo_ship(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """46 m tilted coastal cargo vessel moored in the cove with dramatic bow takeoff ramp."""
    mat_list = [
        mats["hull_navy"],      # 0
        mats["hull_crimson"],   # 1
        mats["lh_white"],       # 2
        mats["steel_dark"],     # 3
        mats["wood_plank"],     # 4
        mats["cont_orange"],    # 5
        mats["cont_teal"],      # 6
        mats["boost_cyan"],     # 7
        mats["boost_gold"],     # 8
        mats["window_warm"],    # 9
        mats["crane_red"],      # 10
    ]
    bm = bmesh.new()

    # Center in deep turquoise Crescent Bay; stern near Pier 3 tip, prow aiming NNE toward Geyser 1 & Lighthouse!
    sx, sz = 472.0, 456.0
    yaw = math.radians(-30.0)  # Local +X points ENE/NE (+0.866, -0.500) directly toward Geyser 1 & Lighthouse!
    tilt_pitch = math.radians(11.5)  # Dramatic nose-up takeoff tilt!

    def spt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        cp, sp = math.cos(tilt_pitch), math.sin(tilt_pitch)
        px = lx * cp - ly * sp
        py = lx * sp + ly * cp
        wx, wz = local_to_world_xz(sx, sz, yaw, px, lz)
        return (wx, py, wz)

    # 6A. Sleek Multi-Section Ship Hull (46 m long, 14.5 m beam, crimson waterline + navy freeboard)
    stations = [
        # (lx, half_beam, keel_y, deck_y)
        (-22.0, 5.4, -4.2, 2.8),
        (-12.0, 7.2, -4.6, 3.0),
        (4.0, 7.2, -4.6, 3.2),
        (16.0, 5.2, -4.0, 4.0),
        (24.5, 0.8, -2.0, 5.2),
    ]
    rings_bot = []
    rings_mid = []
    rings_top = []
    for lx, hb, ky, dy in stations:
        my = 0.0  # Waterline seam
        p_bl = bm.verts.new(g2b(*spt(lx, ky, -hb * 0.68)))
        p_br = bm.verts.new(g2b(*spt(lx, ky, hb * 0.68)))
        p_ml = bm.verts.new(g2b(*spt(lx, my, -hb)))
        p_mr = bm.verts.new(g2b(*spt(lx, my, hb)))
        p_tl = bm.verts.new(g2b(*spt(lx, dy, -hb)))
        p_tr = bm.verts.new(g2b(*spt(lx, dy, hb)))
        rings_bot.append((p_bl, p_br))
        rings_mid.append((p_ml, p_mr))
        rings_top.append((p_tl, p_tr))

    for i in range(len(stations) - 1):
        # Crimson lower hull sides & keel bottom
        f_ls = bm.faces.new((rings_bot[i][0], rings_bot[i + 1][0], rings_mid[i + 1][0], rings_mid[i][0]))
        f_rs = bm.faces.new((rings_mid[i][1], rings_mid[i + 1][1], rings_bot[i + 1][1], rings_bot[i][1]))
        f_kb = bm.faces.new((rings_bot[i][1], rings_bot[i + 1][1], rings_bot[i + 1][0], rings_bot[i][0]))
        for f in (f_ls, f_rs, f_kb):
            f.material_index = 1
        # Navy upper hull sides
        f_ul = bm.faces.new((rings_mid[i][0], rings_mid[i + 1][0], rings_top[i + 1][0], rings_top[i][0]))
        f_ur = bm.faces.new((rings_top[i][1], rings_top[i + 1][1], rings_mid[i + 1][1], rings_mid[i][1]))
        for f in (f_ul, f_ur):
            f.material_index = 0
        # Main deck plating
        f_dk = bm.faces.new((rings_top[i][0], rings_top[i + 1][0], rings_top[i + 1][1], rings_top[i][1]))
        f_dk.material_index = 4

    # Stern transom & bow stem closures
    for end_idx, flip in ((0, False), (-1, True)):
        b0, b1 = rings_bot[end_idx]
        m0, m1 = rings_mid[end_idx]
        t0, t1 = rings_top[end_idx]
        if not flip:
            f1 = bm.faces.new((b0, m0, m1, b1))
            f2 = bm.faces.new((m0, t0, t1, m1))
        else:
            f1 = bm.faces.new((b1, m1, m0, b0))
            f2 = bm.faces.new((m1, t1, t0, m0))
        f1.material_index = 1
        f2.material_index = 0

    # 6B. Aft White Superstructure Bridge Tower & Red-White Striped Smokestack (offset to port side so runway is clear!)
    add_box(bm, spt(-15.5, 6.2, -4.6), (8.4, 6.4, 4.6), 2, yaw_rad=yaw, pitch_rad=tilt_pitch)
    add_box(bm, spt(-14.0, 10.6, -4.6), (5.2, 2.8, 5.4), 2, yaw_rad=yaw, pitch_rad=tilt_pitch)
    add_box(bm, spt(-11.3, 10.7, -4.6), (0.35, 1.35, 4.8), 9, yaw_rad=yaw, pitch_rad=tilt_pitch)  # Bridge windows
    # Red & white maritime smokestack funnel
    add_box(bm, spt(-17.8, 12.8, -4.6), (2.4, 4.2, 2.2), 10, yaw_rad=yaw, pitch_rad=tilt_pitch)
    add_box(bm, spt(-17.8, 15.2, -4.6), (2.45, 0.9, 2.25), 3, yaw_rad=yaw, pitch_rad=tilt_pitch)

    # Side deck cargo containers framing the central takeoff runway
    add_box(bm, spt(-2.0, 4.9, -5.2), (10.5, 3.2, 3.2), 5, yaw_rad=yaw, pitch_rad=tilt_pitch)
    add_box(bm, spt(-2.0, 4.9, 5.2), (10.5, 3.2, 3.2), 6, yaw_rad=yaw, pitch_rad=tilt_pitch)

    # 6C. Wide Chevron-Painted Mega Takeoff Runway running up the tilted foredeck to the Bow Lip!
    add_box(bm, spt(5.5, 3.9, 0.0), (34.0, 0.65, 6.8), 3, yaw_rad=yaw, pitch_rad=tilt_pitch)
    # Bright cyan & gold boost runway chevrons
    for ch_x in (-4.0, 5.0, 14.0):
        add_box(bm, spt(ch_x, 4.28, 0.0), (3.2, 0.18, 5.4), 7, yaw_rad=yaw, pitch_rad=tilt_pitch)
    add_box(bm, spt(22.2, 4.55, 0.0), (1.4, 0.35, 6.8), 8, yaw_rad=yaw, pitch_rad=tilt_pitch)

    # Stern boarding ramp bridge connecting Pier 3's tip (442, 456, 3.4) smoothly onto the ship's aft deck!
    stern_entry = spt(-21.5, 2.8, 0.0)
    pier3_tip = (442.0, 3.4, 456.0)
    gx_m = 0.5 * (pier3_tip[0] + stern_entry[0])
    gy_m = 0.5 * (pier3_tip[1] + stern_entry[1])
    gz_m = 0.5 * (pier3_tip[2] + stern_entry[2])
    g_dx = stern_entry[0] - pier3_tip[0]
    g_dz = stern_entry[2] - pier3_tip[2]
    g_len = math.hypot(g_dx, g_dz) + 2.0
    g_yaw = math.atan2(g_dz, g_dx)
    g_pitch = math.atan2(stern_entry[1] - pier3_tip[1], max(1.0, math.hypot(g_dx, g_dz)))
    add_box(bm, (gx_m, gy_m - 0.25, gz_m), (g_len, 0.55, 7.6), 4, yaw_rad=g_yaw, pitch_rad=g_pitch)

    # Forward cargo mast pylon (also visually supports the Suspension-Cable Grind Rail!)
    mast_base = spt(13.5, 4.2, -5.6)
    mast_top = (mast_base[0], mast_base[1] + 13.5, mast_base[2])
    add_tube_segment(bm, mast_base, mast_top, 0.55, 0.32, 6, 2)
    add_box(bm, (mast_top[0], mast_top[1] - 1.5, mast_top[2]), (0.45, 0.45, 6.2), 10, yaw_rad=yaw)

    finalize_object("Collider_MegaHarbor_CargoShipRamp", bm, mat_list, parent=root)

    bow_launch = spt(18.0, 4.5, 0.0)
    RAMPS.append(
        {
            "id": "Ramp_MegaHarbor_CargoShipBow",
            "position": r3(*bow_launch),
            "size": [22.0, 6.8, 7.0],
            "launch_velocity": 30.0,
            "yaw_deg": -30.0,
        }
    )
    LANDMARKS.append(
        {
            "id": "mega_cargo_ship_ramp",
            "name": "Tilted Mega Cargo Ship Takeoff Ramp",
            "position": r3(sx, 3.5, sz),
            "radius": 26.0,
            "height": 18.0,
        }
    )


# ---------------------------------------------------------------------------
# 7. 2 Coastal Water-Spout Geyser Vents & Harbor Star Launch Cannon
# ---------------------------------------------------------------------------


def build_geysers_and_star_cannon(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """2 swirling coastal water-spout geyser vents + Kirby-style golden Star Launch Cannon."""
    mat_list = [
        mats["stone_dark"],     # 0
        mats["stone_wall"],     # 1
        mats["steel_dark"],     # 2
        mats["geyser_foam"],    # 3
        mats["boost_cyan"],     # 4
        mats["cannon_gold"],    # 5
        mats["cannon_blue"],    # 6
        mats["boost_gold"],     # 7
        mats["crane_red"],      # 8
    ]
    bm = bmesh.new()

    # 7A. 2 Coastal Water-Spout Geyser Vents embedded in Crescent Bay reef
    geysers = [
        ("Updraft_MegaHarbor_GeyserNorth", 476.0, 408.0, 34.0, 46.0, 24.5),
        ("Updraft_MegaHarbor_GeyserSouth", 434.0, 482.0, 26.0, 38.0, 21.5),
    ]
    for gid, gx, gz, vis_h, eff_h, lift in geysers:
        # Submerged rocky reef cone from seabed (-12.5 m) to +1.2 m above water
        add_cylinder(bm, (gx, SEABED_DEPTH, gz), 10.5, 5.2, 1.2 - SEABED_DEPTH, 10, 0)
        # Coastal vent nozzle collar & cyan glowing energy throat
        add_cylinder(bm, (gx, 1.0, gz), 4.6, 3.8, 1.2, 10, 2)
        add_cylinder(bm, (gx, 1.8, gz), 3.3, 3.3, 0.55, 10, 4)
        # Swirling multi-stage translucent water-spout column & foam crown
        add_cylinder(bm, (gx, 2.0, gz), 2.8, 1.9, vis_h * 0.45, 10, 3, cap_bottom=False, cap_top=False)
        add_cylinder(bm, (gx, 2.0 + vis_h * 0.45, gz), 1.9, 3.6, vis_h * 0.42, 10, 3, cap_bottom=False, cap_top=False)
        add_cylinder(bm, (gx, 2.0 + vis_h * 0.87, gz), 3.6, 5.6, vis_h * 0.13, 10, 3, cap_bottom=False, cap_top=True)
        # Water spray halo rings rising along the spout
        for frac in (0.28, 0.62, 0.90):
            add_cylinder(bm, (gx, 2.0 + vis_h * frac, gz), 4.4, 4.8, 0.45, 10, 4, cap_bottom=False, cap_top=False)

        UPDRAFTS.append(
            {
                "id": gid,
                "position": r3(gx, 1.5, gz),
                "radius": 12.5,
                "height": eff_h,
                "lift": lift,
            }
        )

    # 7B. Iconic Harbor Star Launch Cannon on octagonal coastal bastion at (346, 452)
    cx, cz = 346.0, 452.0
    cy_base = terrain_height(cx, cz)  # ~5.83 m
    cy_deck = cy_base + 1.8
    # Octagonal stone bastion deeply embedded into beach hillside
    add_cylinder(bm, (cx, cy_base - 4.5, cz), 7.6, 6.6, (cy_deck - (cy_base - 4.5)), 8, 1)
    add_cylinder(bm, (cx, cy_deck, cz), 5.6, 5.4, 0.75, 8, 6)  # Cobalt turret turntable

    # Aim cannon ENE/NE across Crescent Bay directly toward Lighthouse Spiral Terrace (506, 56, 362)!
    target = (506.0, 56.0, 362.0)
    c_yaw = math.atan2(target[2] - cz, target[0] - cx)  # ~-29 deg
    c_elev = math.radians(36.0)

    # Heavy twin brass trunnion cheek mounts
    for side in (-2.5, 2.5):
        tx, tz = local_to_world_xz(cx, cz, c_yaw, -0.4, side)
        add_box(bm, (tx, cy_deck + 2.6, tz), (3.4, 3.8, 0.95), 5, yaw_rad=c_yaw)

    # Oversized Golden-and-Cobalt Star Cannon Barrel!
    pivot = Vector((cx, cy_deck + 3.5, cz))
    dir_v = Vector((math.cos(c_elev) * math.cos(c_yaw), math.sin(c_elev), math.cos(c_elev) * math.sin(c_yaw)))
    p_breech = pivot - dir_v * 3.8
    p_mid = pivot + dir_v * 3.4
    p_muzzle = pivot + dir_v * 9.8
    p_lip = pivot + dir_v * 11.2
    add_tube_segment(bm, tuple(p_breech), tuple(p_mid), 2.35, 2.75, 12, 6, cap_ends=True)
    add_tube_segment(bm, tuple(p_mid), tuple(p_muzzle), 2.75, 2.30, 12, 5, cap_ends=True)
    add_tube_segment(bm, tuple(p_muzzle), tuple(p_lip), 2.90, 3.05, 12, 7, cap_ends=True)
    # Glowing cyan launch throat inside muzzle
    add_tube_segment(bm, tuple(p_muzzle + dir_v * 0.4), tuple(p_lip + dir_v * 0.15), 2.1, 2.2, 10, 4, cap_ends=True)
    # Breech star knob & crimson trim collar
    add_tube_segment(bm, tuple(p_breech - dir_v * 1.4), tuple(p_breech), 0.7, 1.6, 8, 5, cap_ends=True)
    add_tube_segment(bm, tuple(pivot - dir_v * 0.5), tuple(pivot + dir_v * 0.5), 2.95, 2.95, 12, 8)

    # Entry ramp up onto the cannon bastion from the west beach
    rx, rz = local_to_world_xz(cx, cz, c_yaw, -8.2, 0.0)
    add_ramp_wedge(bm, (rx, cy_base - 0.3, rz), 7.2, 5.4, 2.2, 1, yaw_rad=c_yaw)

    finalize_object("Collider_MegaHarbor_GeysersAndCannon", bm, mat_list, parent=root)

    CANNONS.append(
        {
            "id": "Cannon_MegaHarbor_StarLaunch",
            "name": "Sunport Harbor Star Launch Cannon",
            "position": r3(cx, cy_deck + 1.2, cz),
            "target": r3(*target),
            "yaw_deg": round(math.degrees(c_yaw), 1),
            "elevation_deg": 36.0,
            "launch_speed": 68.0,
        }
    )
    LANDMARKS.append(
        {
            "id": "harbor_star_cannon",
            "name": "Harbor Star Launch Cannon Bastion",
            "position": r3(cx, cy_base, cz),
            "radius": 14.0,
            "height": 14.0,
        }
    )


# ---------------------------------------------------------------------------
# 8. 2 Sweeping Grind Rails (Boardwalk-Pier & Aerial Suspension Cable)
# ---------------------------------------------------------------------------


def build_grind_rails(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """2 sweeping grind rails: Boardwalk/Pier Rail + Aerial Suspension-Cable Rail."""
    mat_list = [
        mats["rail_gold"],      # 0
        mats["steel_dark"],     # 1
        mats["crane_red"],      # 2
        mats["boost_cyan"],     # 3
        mats["concrete"],       # 4
    ]

    # Rail 1: Sweeping Boardwalk & Pier-Hopping Grind Rail
    rail1_pts = [
        (344.0, max(terrain_height(344.0, 532.0) + 1.8, 5.2), 532.0),
        (356.0, max(terrain_height(356.0, 502.0) + 2.2, 5.4), 502.0),
        (368.0, max(terrain_height(368.0, 468.0) + 2.5, 6.2), 468.0),
        (382.0, 6.4, 436.0),
        (396.0, 8.8, 412.0),
        (408.0, 6.2, 388.0),
        (420.0, 7.6, 372.0),
        (434.0, 12.4, 354.0),
        (440.0, 18.8, 336.0),
        (424.0, 21.8, 324.0),
    ]
    bm1 = bmesh.new()
    add_polyline_tube(bm1, rail1_pts, 0.36, 6, 0)
    # Sleek grounded stanchion posts along Rail 1
    for px, py, pz in rail1_pts:
        ground = max(terrain_height(px, pz) - 1.5, 3.0 if pz > 372.0 and px > 382.0 else terrain_height(px, pz) - 1.5)
        if terrain_height(px, pz) < 0.0:
            ground = SEABED_DEPTH
        add_cylinder(bm1, (px, ground, pz), 0.28, 0.22, py - ground, 5, 1)
        add_cylinder(bm1, (px, py - 0.55, pz), 0.45, 0.45, 0.35, 6, 3)
    finalize_object("Rail_MegaHarbor_BoardwalkPier", bm1, mat_list, parent=root)

    RAILS.append(
        {
            "id": "Rail_MegaHarbor_BoardwalkPier",
            "name": "Sunport Boardwalk & Container Grind Rail",
            "points": [r3(*p) for p in rail1_pts],
        }
    )

    # Rail 2: Dramatic High-Altitude Suspension-Cable Grind Rail
    # Swoops from Lighthouse Mid-Gallery (500, 36.5, 366) -> Gantry Crane 2 Boom -> Cargo Ship Foremast -> Pier 3 Tip!
    rail2_pts = [
        (500.0, 36.5, 366.0),
        (482.0, 30.8, 374.0),
        (462.0, 27.6, 384.0),
        (456.0, 25.0, 404.0),
        (466.0, 21.8, 426.0),
        (481.0, 19.6, 444.0),
        (472.0, 14.5, 456.0),
        (458.0, 9.4, 458.0),
        (444.0, 5.2, 456.0),
    ]
    bm2 = bmesh.new()
    add_polyline_tube(bm2, rail2_pts, 0.42, 6, 0)

    # Twin red maritime suspension pylons & taut stay cables anchoring the aerial rail
    pylon_anchors = [
        (462.0, 27.6, 384.0),
        (466.0, 21.8, 426.0),
    ]
    for px, py, pz in pylon_anchors:
        p_bot = SEABED_DEPTH if terrain_height(px, pz) < 0.0 else terrain_height(px, pz) - 2.0
        add_cylinder(bm2, (px, p_bot, pz), 1.2, 0.9, (py + 7.5) - p_bot, 6, 2)
        add_cylinder(bm2, (px, p_bot, pz), 2.1, 1.8, max(2.0, 1.5 - p_bot), 6, 4)
        add_cylinder(bm2, (px, py + 7.3, pz), 0.75, 0.75, 0.8, 6, 3)
        # Diagonal suspension stay cables fanning out along the rail
        for dx_off, dz_off in ((-14.0, -10.0), (14.0, 10.0)):
            add_tube_segment(bm2, (px, py + 6.8, pz), (px + dx_off, py - 2.0, pz + dz_off), 0.14, 0.14, 4, 1)

    finalize_object("Rail_MegaHarbor_SuspensionCable", bm2, mat_list, parent=root)

    RAILS.append(
        {
            "id": "Rail_MegaHarbor_SuspensionCable",
            "name": "Sunport Lighthouse-to-Bay Suspension Cable Rail",
            "points": [r3(*p) for p in rail2_pts],
        }
    )


# ---------------------------------------------------------------------------
# 9. 35 Curving Seaside Palm Trees & 14 Bright Striped Beach Umbrellas
# ---------------------------------------------------------------------------


def build_palms_and_beach_umbrellas(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """35 curving seaside palm trees + 14 bright striped beach umbrellas planted on terrain_height."""
    mat_list = [
        mats["palm_trunk"],      # 0
        mats["palm_frond"],      # 1
        mats["coconut"],         # 2
        mats["umbrella_coral"],  # 3
        mats["umbrella_teal"],   # 4
        mats["umbrella_sun"],    # 5
        mats["lh_white"],        # 6
        mats["wood_dark"],       # 7
    ]

    # 9A. Exactly 35 Curving Seaside Palm Trees planted directly onto terrain_height(x, z)
    palm_specs = [
        # Golden Crescent Beach & Dunes (15 palms)
        (312.0, 442.0, 12.5, 22.0),
        (320.0, 464.0, 11.2, 48.0),
        (310.0, 486.0, 13.0, 12.0),
        (328.0, 504.0, 10.8, 65.0),
        (306.0, 518.0, 12.2, 34.0),
        (322.0, 532.0, 11.8, 82.0),
        (302.0, 548.0, 13.4, 18.0),
        (334.0, 558.0, 10.6, 52.0),
        (316.0, 574.0, 11.5, 95.0),
        (348.0, 522.0, 10.2, 38.0),
        (356.0, 474.0, 11.4, 62.0),
        (340.0, 428.0, 12.0, 16.0),
        (326.0, 412.0, 11.6, 120.0),
        (316.0, 392.0, 12.4, 72.0),
        (334.0, 374.0, 10.9, 44.0),
        # Drydock & Inner Harbor Green Terraces (7 palms)
        (352.0, 412.0, 11.2, 55.0),
        (366.0, 422.0, 10.4, 28.0),
        (344.0, 366.0, 12.6, 88.0),
        (362.0, 358.0, 11.0, 110.0),
        (330.0, 342.0, 12.2, 32.0),
        (354.0, 322.0, 11.8, 15.0),
        (368.0, 304.0, 10.8, 68.0),
        # Container Park Perimeter & Waterfront Promenade (6 palms)
        (382.0, 290.0, 11.5, 42.0),
        (408.0, 294.0, 12.4, 18.0),
        (434.0, 298.0, 11.8, 76.0),
        (456.0, 306.0, 12.0, 104.0),
        (458.0, 354.0, 10.6, 58.0),
        (472.0, 350.0, 11.2, 84.0),
        # Lighthouse Bluff Rocky Headland Slopes (7 palms)
        (484.0, 330.0, 11.8, 140.0),
        (492.0, 314.0, 12.6, 165.0),
        (518.0, 312.0, 11.4, 195.0),
        (542.0, 322.0, 12.0, 220.0),
        (546.0, 344.0, 11.2, 245.0),
        (536.0, 354.0, 10.4, 205.0),
        (494.0, 352.0, 11.0, 125.0),
    ]
    assert len(palm_specs) == 35, f"Expected 35 palms, got {len(palm_specs)}"

    bm_palms = bmesh.new()
    for idx, (px, pz, height, lean_deg) in enumerate(palm_specs):
        py = terrain_height(px, pz)
        if py < 0.8:
            # Safety nudge inland if ever close to surf line
            py = max(py, 0.8)
        lean = math.radians(lean_deg)
        curve_amt = 2.6 + (idx % 3) * 0.75

        # 4-segment gracefully curving continuous tapered trunk embedded 1.0 m into terrain
        trunk_pts = []
        trunk_radii = []
        segs = 4
        for s in range(segs + 1):
            t = s / segs
            bend = curve_amt * (t * t)
            tx = px + bend * math.cos(lean)
            tz = pz + bend * math.sin(lean)
            ty = (py - 1.0) + (height + 1.0) * t
            trunk_pts.append((tx, ty, tz))
            trunk_radii.append(lerp(0.56, 0.24, t))
        add_polyline_tube(bm_palms, trunk_pts, trunk_radii, 5, 0, cap_ends=False)

        crown_x, crown_y, crown_z = trunk_pts[-1]
        # Cluster of 2 low-poly coconuts right under the fronds
        for c_i in range(2):
            ca = c_i * math.pi + lean
            add_cylinder(
                bm_palms,
                (crown_x + 0.40 * math.cos(ca), crown_y - 0.65, crown_z + 0.40 * math.sin(ca)),
                0.28,
                0.22,
                0.42,
                4,
                2,
                cap_bottom=False,
            )

        # 6 arched vibrant tropical palm fronds (ultra-clean 2-quad arched blades = 4 tris each!)
        num_fronds = 6
        frond_len = 4.4 + (idx % 3) * 0.45
        for f_i in range(num_fronds):
            fa = (2.0 * math.pi * f_i) / num_fronds + lean * 0.5
            cfa, sfa = math.cos(fa), math.sin(fa)
            side_x, side_z = -sfa, cfa

            # Base, mid-arch (rises then droops), and pointed tip
            p_base = (crown_x, crown_y, crown_z)
            p_mid_l = (crown_x + frond_len * 0.48 * cfa - 0.85 * side_x, crown_y + 1.15, crown_z + frond_len * 0.48 * sfa - 0.85 * side_z)
            p_mid_r = (crown_x + frond_len * 0.48 * cfa + 0.85 * side_x, crown_y + 1.15, crown_z + frond_len * 0.48 * sfa + 0.85 * side_z)
            p_tip = (crown_x + frond_len * cfa, crown_y - 1.25, crown_z + frond_len * sfa)

            vb = bm_palms.verts.new(g2b(*p_base))
            vl = bm_palms.verts.new(g2b(*p_mid_l))
            vr = bm_palms.verts.new(g2b(*p_mid_r))
            vt = bm_palms.verts.new(g2b(*p_tip))
            f1 = bm_palms.faces.new((vb, vl, vr))
            f2 = bm_palms.faces.new((vl, vt, vr))
            f1.material_index = 1
            f2.material_index = 1

    finalize_object("Decor_MegaHarbor_PalmTrees35", bm_palms, mat_list, parent=root, recalc_normals=False)

    # 9B. 14 Bright Striped Beach Umbrellas + Colorful Towels planted onto golden sand
    umbrella_spots = [
        (332.0, 448.0, 3),
        (338.0, 462.0, 4),
        (330.0, 474.0, 5),
        (344.0, 480.0, 3),
        (336.0, 494.0, 4),
        (326.0, 506.0, 5),
        (342.0, 512.0, 3),
        (334.0, 526.0, 4),
        (320.0, 540.0, 5),
        (332.0, 548.0, 3),
        (350.0, 444.0, 4),
        (356.0, 464.0, 5),
        (350.0, 498.0, 3),
        (366.0, 442.0, 4),
    ]
    bm_umb = bmesh.new()
    for idx, (ux, uz, color_mat) in enumerate(umbrella_spots):
        uy = terrain_height(ux, uz)
        # Wooden pole embedded 0.6 m into sand
        tilt_x = 0.25 if idx % 2 == 0 else -0.25
        add_tube_segment(bm_umb, (ux, uy - 0.6, uz), (ux + tilt_x, uy + 3.2, uz), 0.11, 0.09, 5, 7)

        # 8-gore bright striped umbrella canopy alternating color_mat & crisp white!
        cx, cy, cz = ux + tilt_x, uy + 3.25, uz
        apex = bm_umb.verts.new(g2b(cx, cy + 0.85, cz))
        rim_r = 2.45
        rim_verts = [
            bm_umb.verts.new(g2b(cx + rim_r * math.cos(2.0 * math.pi * k / 8), cy - 0.22, cz + rim_r * math.sin(2.0 * math.pi * k / 8)))
            for k in range(8)
        ]
        for k in range(8):
            kn = (k + 1) % 8
            f = bm_umb.faces.new((apex, rim_verts[k], rim_verts[kn]))
            f.material_index = color_mat if k % 2 == 0 else 6

        # Bright beach towel laid on the sand beside each umbrella
        t_yaw = math.radians(25.0 + idx * 17.0)
        tx, tz = ux + 1.5, uz + 0.9
        ty = terrain_height(tx, tz)
        add_box(bm_umb, (tx, ty + 0.08, tz), (2.4, 0.12, 1.35), color_mat, yaw_rad=t_yaw)

    finalize_object("Decor_MegaHarbor_BeachUmbrellas", bm_umb, mat_list, parent=root, recalc_normals=False)


# ---------------------------------------------------------------------------
# 10. Boost Pads, Destructible Crates, Channel Buoys & Item Spawns
# ---------------------------------------------------------------------------


def build_gameplay_props(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Visual boost pads, destructible harbor crate stacks, floating buoys, and manifest spawns."""
    mat_list = [
        mats["boost_cyan"],     # 0
        mats["boost_gold"],     # 1
        mats["steel_dark"],     # 2
        mats["crate_wood"],     # 3
        mats["wood_dark"],      # 4
        mats["crane_red"],      # 5
        mats["lh_white"],       # 6
        mats["beacon_glow"],    # 7
    ]
    bm = bmesh.new()

    # 10A. 5 Additional Glowing Harbor Boost Pads (6 total including Container Tier 2)
    extra_pads = [
        ("BoostPad_MegaHarbor_BoardwalkSouth", 358.0, max(terrain_height(358.0, 496.0) + 0.45, 3.25), 496.0, -72.0, 25.0),
        ("BoostPad_MegaHarbor_DrydockEntry", 346.0, terrain_height(346.0, 384.0) + 0.25, 384.0, DRYDOCK_YAW_DEG, 26.0),
        ("BoostPad_MegaHarbor_Pier2Sprint", 420.0, 3.45, 404.0, 54.0, 27.0),
        ("BoostPad_MegaHarbor_Pier4Sprint", 392.0, 3.05, 497.0, 9.0, 25.0),
        ("BoostPad_MegaHarbor_LighthouseApproach", 510.0, terrain_height(510.0, 326.0) + 0.25, 326.0, 90.0, 27.0),
    ]
    for pid, px, py, pz, yaw_deg, impulse in extra_pads:
        yaw = math.radians(yaw_deg)
        add_box(bm, (px, py + 0.08, pz), (9.0, 0.16, 6.2), 2, yaw_rad=yaw)
        add_box(bm, (px, py + 0.18, pz), (7.6, 0.10, 4.8), 0, yaw_rad=yaw)
        for off in (-2.0, 2.0):
            cx, cz = local_to_world_xz(px, pz, yaw, off, 0.0)
            add_box(bm, (cx, py + 0.24, cz), (1.3, 0.08, 4.0), 1, yaw_rad=yaw)
        BOOST_PADS.append(
            {
                "id": pid,
                "position": r3(px, py + 0.15, pz),
                "size": [9.0, 0.20, 6.2],
                "impulse": impulse,
                "yaw_deg": yaw_deg,
            }
        )

    # 10B. 10 Destructible Harbor Wooden Crate Clusters (modeled + exported in manifest!)
    crate_spots = [
        ("Destructible_MegaHarbor_Crate01", 448.0, 3.2, 396.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate02", 452.0, 3.2, 418.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate03", 408.0, 3.4, 388.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate04", 390.0, 3.4, 437.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate05", 430.0, 3.4, 452.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate06", 376.0, 3.0, 495.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate07", 360.0, terrain_height(360.0, 412.0), 412.0, "beach_barrel_stack"),
        ("Destructible_MegaHarbor_Crate08", 402.0, terrain_height(402.0, 344.0), 344.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate09", 464.0, terrain_height(464.0, 362.0), 362.0, "wood_crate_stack"),
        ("Destructible_MegaHarbor_Crate10", 514.0, 19.0, 350.0, "lighthouse_supply_crates"),
    ]
    for cid, cx, cy, cz, kind in crate_spots:
        add_box(bm, (cx, cy + 0.85, cz), (1.7, 1.7, 1.7), 3, yaw_rad=0.25)
        add_box(bm, (cx + 1.8, cy + 0.72, cz - 0.4), (1.45, 1.45, 1.45), 4, yaw_rad=0.72)
        add_box(bm, (cx + 0.7, cy + 2.35, cz - 0.15), (1.35, 1.35, 1.35), 3, yaw_rad=0.50)
        DESTRUCTIBLES.append(
            {
                "id": cid,
                "position": r3(cx + 0.6, cy + 1.0, cz - 0.1),
                "radius": 2.4,
                "kind": kind,
                "hp": 1,
            }
        )

    # 10C. 6 Floating Red-and-White Cove Channel Buoys marking the Crescent Bay shipping lane
    buoys = [
        (434.0, 410.0),
        (466.0, 430.0),
        (498.0, 424.0),
        (492.0, 488.0),
        (456.0, 506.0),
        (414.0, 524.0),
    ]
    for bx, bz in buoys:
        add_cylinder(bm, (bx, -0.4, bz), 1.4, 1.1, 1.2, 8, 5)
        add_cylinder(bm, (bx, 0.8, bz), 0.9, 0.55, 1.4, 8, 6)
        add_cylinder(bm, (bx, 2.2, bz), 0.42, 0.42, 0.65, 8, 7)

    finalize_object("Decor_MegaHarbor_GameplayProps", bm, mat_list, parent=root)

    # 10D. 18 Well-Distributed Item Spawns across every Harbor zone
    spawns = [
        # Machine Pads (3)
        ("ItemSpawn_MegaHarbor_01", 361.0, terrain_height(370.0, 390.0) + 0.9, 381.0, "machine_pad"),
        ("ItemSpawn_MegaHarbor_02", 422.0, 3.8, 368.0, "machine_pad"),
        ("ItemSpawn_MegaHarbor_03", 346.0, terrain_height(346.0, 484.0) + 0.8, 484.0, "machine_pad"),
        # Item Boxes (6)
        ("ItemSpawn_MegaHarbor_04", 450.0, 4.0, 412.0, "box"),
        ("ItemSpawn_MegaHarbor_05", 426.0, 4.2, 416.0, "box"),
        ("ItemSpawn_MegaHarbor_06", 418.0, 4.2, 446.0, "box"),
        ("ItemSpawn_MegaHarbor_07", 408.0, 3.8, 499.0, "box"),
        ("ItemSpawn_MegaHarbor_08", 386.0, terrain_height(386.0, 304.0) + 0.9, 304.0, "box"),
        ("ItemSpawn_MegaHarbor_09", 522.0, terrain_height(522.0, 344.0) + 0.9, 344.0, "box"),
        # Stat Patches (6)
        ("ItemSpawn_MegaHarbor_10", 393.0, sample_max_terrain(394.0, 318.0, 12.0, 12.0) + 7.6, 316.5, "patch"),
        ("ItemSpawn_MegaHarbor_11", 419.0, sample_max_terrain(416.0, 326.0, 14.0, 14.0) + 11.1, 324.0, "patch"),
        ("ItemSpawn_MegaHarbor_12", 476.0, 8.2, 452.0, "patch"),
        ("ItemSpawn_MegaHarbor_13", 510.0, 20.0, 346.0, "patch"),
        ("ItemSpawn_MegaHarbor_14", 328.0, terrain_height(328.0, 514.0) + 0.9, 514.0, "patch"),
        ("ItemSpawn_MegaHarbor_15", 464.0, 24.5, 424.0, "patch"),
        # Copy Abilities (3)
        ("ItemSpawn_MegaHarbor_16", 441.0, sample_max_terrain(440.0, 336.0, 12.0, 12.0) + 7.8, 335.0, "ability"),
        ("ItemSpawn_MegaHarbor_17", 502.0, 38.0, 366.0, "ability"),
        ("ItemSpawn_MegaHarbor_18", 370.0, terrain_height(370.0, 390.0) + 1.0, 390.0, "ability"),
    ]
    for sid, sx, sy, sz, cat in spawns:
        ITEM_SPAWNS.append({"id": sid, "position": r3(sx, sy, sz), "category": cat})

    LANDMARKS.append(
        {
            "id": "tropical_crescent_beach",
            "name": "Tropical Crescent Beach & Palm Promenade",
            "position": r3(336.0, terrain_height(336.0, 496.0), 496.0),
            "radius": 62.0,
            "height": 14.0,
        }
    )


# ---------------------------------------------------------------------------
# Build, Export, Manifest Writer, and Strict GLB Validation
# ---------------------------------------------------------------------------


def build_harbor_region() -> bpy.types.Object:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = create_materials()

    root = bpy.data.objects.new("MegaIsland_Harbor_Root", None)
    bpy.context.scene.collection.objects.link(root)

    # Confirm coast_radius is actively used & verified for SE Crescent Bay
    cove_cr = coast_radius(math.atan2(HARBOR_CENTER[1], HARBOR_CENTER[0]))
    if cove_cr <= 0.0:
        raise RuntimeError("Invalid coast_radius from mega_field.py")

    build_coastal_lighthouse(root, mats)
    build_drydock_garage(root, mats)
    build_boardwalk_piers_and_drawbridge(root, mats)
    build_red_gantry_cranes(root, mats)
    build_container_stunt_park(root, mats)
    build_mega_cargo_ship(root, mats)
    build_geysers_and_star_cannon(root, mats)
    build_grind_rails(root, mats)
    build_palms_and_beach_umbrellas(root, mats)
    build_gameplay_props(root, mats)

    return root


def export_glb(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_normals=True,
        export_texcoords=False,
        export_materials="EXPORT",
        export_draco_mesh_compression_enable=False,
    )


def write_manifest(output_path: Path) -> None:
    manifest: dict[str, Any] = {
        "id": "harbor",
        "name": "Sunport Grand Harbor & Tropical Crescent Bay",
        "model": "models/mega/harbor.glb",
        "center": [HARBOR_CENTER[0], 0.0, HARBOR_CENTER[1]],
        "radius": 260.0,
        "elevation_range": [SEABED_DEPTH, round(terrain_height(LIGHTHOUSE_X, LIGHTHOUSE_Z) + LIGHTHOUSE_TOTAL_HEIGHT, 2)],
        "garages": GARAGES,
        "cannons": CANNONS,
        "boost_pads": BOOST_PADS,
        "ramps": RAMPS,
        "rails": RAILS,
        "switches": SWITCHES,
        "destructibles": DESTRUCTIBLES,
        "item_spawns": ITEM_SPAWNS,
        "updrafts": UPDRAFTS,
        "landmarks": LANDMARKS,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def validate_glb(glb_path: Path) -> dict[str, Any]:
    data = glb_path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total_len != len(data):
        raise AssertionError(f"Invalid GLB header for {glb_path}")

    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise AssertionError("Missing JSON chunk")
    raw_json = data[20 : 20 + json_len].decode("utf-8")
    doc = json.loads(raw_json)

    # Check for private paths/hostnames & banned extensions
    private_re = re.compile(
        r"/(?:home|Users)/|[A-Z]:[\\/]|\blocalhost\b|"
        r"\b[\w-]+\.(?:local|lan|internal|home\.arpa|ts\.net)\b|"
        r"(?:https?|file)://[a-z][\w-]*(?=[:/]|$)",
        re.I,
    )
    if private_re.search(raw_json):
        raise AssertionError("Private path or hostname detected in GLB JSON metadata")

    banned = {
        "KHR_draco_mesh_compression",
        "EXT_meshopt_compression",
        "KHR_mesh_quantization",
        "KHR_texture_basisu",
    }
    for ext in doc.get("extensionsUsed", []) + doc.get("extensionsRequired", []):
        if ext in banned:
            raise AssertionError(f"Unsupported glTF extension: {ext}")

    scenes = doc.get("scenes", [])
    if not scenes or not scenes[0].get("nodes"):
        raise AssertionError("GLB missing valid scenes[0] with nodes")

    accessors = doc.get("accessors", [])
    meshes = doc.get("meshes", [])
    nodes = doc.get("nodes", [])
    materials = doc.get("materials", [])

    total_tris = 0
    min_xyz = [1e9, 1e9, 1e9]
    max_xyz = [-1e9, -1e9, -1e9]
    for mesh in meshes:
        for prim in mesh.get("primitives", []):
            idx_acc = accessors[prim["indices"]]
            total_tris += idx_acc["count"] // 3
            pos_acc = accessors[prim["attributes"]["POSITION"]]
            if "min" in pos_acc and "max" in pos_acc:
                for k in range(3):
                    min_xyz[k] = min(min_xyz[k], pos_acc["min"][k])
                    max_xyz[k] = max(max_xyz[k], pos_acc["max"][k])

    node_names = [n.get("name", "") for n in nodes]
    for req_name in (
        "Rail_MegaHarbor_BoardwalkPier",
        "Rail_MegaHarbor_SuspensionCable",
        "Collider_MegaHarbor_LighthouseComplex",
        "Collider_MegaHarbor_DrydockGarage",
    ):
        if req_name not in node_names:
            raise AssertionError(f"Missing required GLB node: {req_name}")

    if total_tris >= 25_000:
        raise AssertionError(f"Triangle budget exceeded: {total_tris} >= 25000")
    if len(data) >= 900 * 1024:
        raise AssertionError(f"File size budget exceeded: {len(data)} bytes >= 900 KB")

    return {
        "bytes": len(data),
        "triangles": total_tris,
        "nodes": len(nodes),
        "meshes": len(meshes),
        "materials": len(materials),
        "scenes": len(scenes),
        "bbox_min": [round(v, 1) for v in min_xyz],
        "bbox_max": [round(v, 1) for v in max_xyz],
    }


def main() -> None:
    build_harbor_region()
    export_glb(GLB_OUTPUT_PATH)
    write_manifest(MANIFEST_OUTPUT_PATH)
    stats = validate_glb(GLB_OUTPUT_PATH)
    print(
        f"[OK] Exported {GLB_OUTPUT_PATH.relative_to(REPO_ROOT)} "
        f"({stats['bytes']:,} bytes | {stats['triangles']:,} tris | "
        f"{stats['nodes']} nodes | {stats['meshes']} meshes | {stats['materials']} mats | "
        f"scenes={stats['scenes']} | bbox={stats['bbox_min']}..{stats['bbox_max']})"
    )
    print(f"[OK] Wrote {MANIFEST_OUTPUT_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
