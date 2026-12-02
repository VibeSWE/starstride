"""Generate Redrock Canyon & Western Frontier for Starstride's 1,600 m Mega Island.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_western.py

Outputs:
    assets/models/mega/western.glb
    tools/mega_island/western.json

Coordinate Contract:
    - Authoritative continuous heightfield imported from tools/mega_island/mega_field.py
      (terrain_height, coast_radius, GARAGE_ANCHORS).
    - ZERO circular ground pads: every structure, pillar, trestle bent, arch foot,
      cactus, and prop is planted directly onto terrain_height(x, z).
    - Authored in glTF +Y up (North = -Z, East = +X, 1 unit = 1 m), converted to
      Blender +Z up via w2b(x, y, z) = (x, -z, y) for exact export_yup=True round-trip.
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
REPO_ROOT = SCRIPT_DIR.parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import GARAGE_ANCHORS, coast_radius, terrain_height

GLB_OUTPUT = REPO_ROOT / "assets" / "models" / "mega" / "western.glb"
MANIFEST_OUTPUT = SCRIPT_DIR / "western.json"

BIOME_CENTER = (-430.0, 0.0, 340.0)
BIOME_RADIUS = 270.0
ROUNDHOUSE_X, ROUNDHOUSE_Z, _ = GARAGE_ANCHORS["western_roundhouse"]


# ---------------------------------------------------------------------------
# Coordinate & Vector Helpers (glTF +Y up -> Blender +Z up)
# ---------------------------------------------------------------------------


def w2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (x, y_up, z) to Blender (x, -z, y_up)."""
    return Vector((x, -z, y))


def v3_add(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v3_sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v3_scale(a: tuple[float, float, float], s: float) -> tuple[float, float, float]:
    return (a[0] * s, a[1] * s, a[2] * s)


def v3_cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v3_len(a: tuple[float, float, float]) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def v3_norm(
    a: tuple[float, float, float],
    fallback: tuple[float, float, float] = (0.0, 1.0, 0.0),
) -> tuple[float, float, float]:
    length = v3_len(a)
    if length < 1e-8:
        return fallback
    inv = 1.0 / length
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def rot_y(p: tuple[float, float, float], yaw: float) -> tuple[float, float, float]:
    """Rotate point around glTF +Y axis (CCW looking from +Y down)."""
    c = math.cos(yaw)
    s = math.sin(yaw)
    return (p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c)


def local_to_world(
    origin: tuple[float, float, float],
    yaw: float,
    lx: float,
    ly: float,
    lz: float,
) -> tuple[float, float, float]:
    rx, ry, rz = rot_y((lx, ly, lz), yaw)
    return (origin[0] + rx, origin[1] + ry, origin[2] + rz)


def footprint_min_y(cx: float, cz: float, rx: float, rz: float, yaw: float = 0.0) -> float:
    """Sample terrain_height across a rotated rectangle and return the minimum elevation."""
    ys = [terrain_height(cx, cz)]
    for sx in (-1.0, 0.0, 1.0):
        for sz in (-1.0, 0.0, 1.0):
            wx, _, wz = local_to_world((cx, 0.0, cz), yaw, sx * rx, 0.0, sz * rz)
            ys.append(terrain_height(wx, wz))
    return min(ys)


def footprint_avg_y(cx: float, cz: float, rx: float, rz: float, yaw: float = 0.0) -> float:
    ys = [terrain_height(cx, cz)]
    for sx in (-1.0, 1.0):
        for sz in (-1.0, 1.0):
            wx, _, wz = local_to_world((cx, 0.0, cz), yaw, sx * rx, 0.0, sz * rz)
            ys.append(terrain_height(wx, wz))
    return sum(ys) / len(ys)


def catmull_rom(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    t2 = t * t
    t3 = t2 * t
    out = []
    for i in range(3):
        val = 0.5 * (
            (2.0 * p1[i])
            + (-p0[i] + p2[i]) * t
            + (2.0 * p0[i] - 5.0 * p1[i] + 4.0 * p2[i] - p3[i]) * t2
            + (-p0[i] + 3.0 * p1[i] - 3.0 * p2[i] + p3[i]) * t3
        )
        out.append(val)
    return (out[0], out[1], out[2])


def sample_spline(
    control_pts: list[tuple[float, float, float]], subdivs: int = 5
) -> list[tuple[float, float, float]]:
    n = len(control_pts)
    if n < 2:
        return list(control_pts)
    pts: list[tuple[float, float, float]] = []
    for i in range(n - 1):
        p0 = control_pts[max(0, i - 1)]
        p1 = control_pts[i]
        p2 = control_pts[i + 1]
        p3 = control_pts[min(n - 1, i + 2)]
        for s in range(subdivs):
            pts.append(catmull_rom(p0, p1, p2, p3, s / subdivs))
    pts.append(control_pts[-1])
    return pts


def round3(p: tuple[float, float, float]) -> list[float]:
    return [round(p[0], 2), round(p[1], 2), round(p[2], 2)]


# ---------------------------------------------------------------------------
# Color & Material Library (Blender 5.2 Principled BSDF)
# ---------------------------------------------------------------------------


def srgb_to_linear(c: float) -> float:
    c = max(0.0, min(1.0, c))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    return (
        srgb_to_linear(int(h[0:2], 16) / 255.0),
        srgb_to_linear(int(h[2:4], 16) / 255.0),
        srgb_to_linear(int(h[4:6], 16) / 255.0),
        alpha,
    )


def make_mat(
    name: str,
    hex_color: str,
    *,
    roughness: float = 0.78,
    metallic: float = 0.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for material {name}")
    bsdf.inputs["Base Color"].default_value = hex_rgba(hex_color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if alpha < 0.999 and "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
        mat.blend_method = "BLEND" if hasattr(mat, "blend_method") else "OPAQUE"
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> tuple[list[bpy.types.Material], dict[str, int]]:
    specs: list[tuple[str, str, dict[str, Any]]] = [
        ("Mat_Redrock_Deep", "#B84726", {"roughness": 0.90}),
        ("Mat_Redrock_Warm", "#D96634", {"roughness": 0.86}),
        ("Mat_Sandstone_Ochre", "#E89B4C", {"roughness": 0.84}),
        ("Mat_Sandstone_Cream", "#F2C679", {"roughness": 0.82}),
        ("Mat_Timber_Sunlit", "#B87A43", {"roughness": 0.80}),
        ("Mat_Timber_Dark", "#6E4427", {"roughness": 0.84}),
        ("Mat_Timber_Redwood", "#964129", {"roughness": 0.78}),
        ("Mat_Timber_Plank", "#CFA06B", {"roughness": 0.80}),
        ("Mat_Brick_Depot", "#A63D2E", {"roughness": 0.84}),
        ("Mat_Adobe_Warm", "#EBD0A4", {"roughness": 0.86}),
        ("Mat_Saloon_Crimson", "#C4342D", {"roughness": 0.68}),
        ("Mat_Awning_Cream", "#FAF1DC", {"roughness": 0.75}),
        ("Mat_Turquoise_Trim", "#2AB3A6", {"roughness": 0.55}),
        ("Mat_Roof_Shingle", "#4B3B35", {"roughness": 0.88}),
        ("Mat_Stone_Masonry", "#8E7A69", {"roughness": 0.90}),
        ("Mat_Iron_Dark", "#33363C", {"roughness": 0.45, "metallic": 0.82}),
        ("Mat_Steel_Rail", "#C8D0D8", {"roughness": 0.28, "metallic": 0.92}),
        ("Mat_Brass_Gold", "#F0B638", {"roughness": 0.30, "metallic": 0.85}),
        ("Mat_Window_Amber", "#FFE08A", {"roughness": 0.25, "emission_hex": "#FFAE33", "emission_strength": 2.8}),
        ("Mat_Gold_Glow", "#FFD447", {"roughness": 0.25, "metallic": 0.75, "emission_hex": "#FFB824", "emission_strength": 2.4}),
        ("Mat_Boost_Cyan", "#28F0FF", {"roughness": 0.20, "emission_hex": "#1EE6FF", "emission_strength": 3.4}),
        ("Mat_Boost_Frame", "#FF7B29", {"roughness": 0.40, "metallic": 0.35}),
        ("Mat_Ramp_Deck", "#F7B733", {"roughness": 0.48}),
        ("Mat_Mine_Dark", "#1C1412", {"roughness": 0.96}),
        ("Mat_Secret_Crack", "#FFAA22", {"roughness": 0.30, "emission_hex": "#FF8C1A", "emission_strength": 3.8}),
        ("Mat_Saguaro_Green", "#2E9A4E", {"roughness": 0.72}),
        ("Mat_Cactus_Blossom", "#FFF2A6", {"roughness": 0.50, "emission_hex": "#FFE270", "emission_strength": 0.9}),
        ("Mat_Updraft_Air", "#B8F5FF", {"roughness": 0.20, "emission_hex": "#8EEBFF", "emission_strength": 1.6, "alpha": 0.42}),
        ("Mat_Switch_Red", "#FF3B30", {"roughness": 0.32, "emission_hex": "#FF453A", "emission_strength": 2.2}),
    ]
    mats: list[bpy.types.Material] = []
    idx: dict[str, int] = {}
    for name, hx, kwargs in specs:
        idx[name] = len(mats)
        mats.append(make_mat(name, hx, **kwargs))
    return mats, idx


# ---------------------------------------------------------------------------
# Low-Poly BMesh Geometry Primitives (glTF +Y up inputs)
# ---------------------------------------------------------------------------


def finalize_mesh_obj(
    name: str,
    bm: bmesh.types.BMesh,
    mats: list[bpy.types.Material],
    parent: bpy.types.Object | None = None,
    location_gltf: tuple[float, float, float] | None = None,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    # Attach only materials actually used by faces so GLB stays super clean
    used_indices = sorted({p.material_index for p in mesh.polygons})
    if used_indices:
        remap = {old_i: new_i for new_i, old_i in enumerate(used_indices)}
        for old_i in used_indices:
            mesh.materials.append(mats[old_i])
        for p in mesh.polygons:
            p.material_index = remap[p.material_index]
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    if location_gltf is not None:
        obj.location = w2b(*location_gltf)
    return obj


def add_quad(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    mat_idx: int,
) -> None:
    verts = [bm.verts.new(w2b(*p)) for p in (p0, p1, p2, p3)]
    try:
        f = bm.faces.new(verts)
        f.material_index = mat_idx
    except ValueError:
        pass


def add_box(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_idx: int,
    yaw: float = 0.0,
) -> None:
    """Add an oriented box centered at `center` with dimensions (sx, sy, sz) in glTF space."""
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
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
    verts = [bm.verts.new(w2b(*local_to_world(center, yaw, *c))) for c in corners_local]
    faces_idx = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (1, 2, 6, 5),
        (3, 0, 4, 7),
    ]
    for fi in faces_idx:
        f = bm.faces.new([verts[i] for i in fi])
        f.material_index = mat_idx


def add_box_bottom(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_idx: int,
    yaw: float = 0.0,
) -> None:
    add_box(bm, (base_center[0], base_center[1] + size[1] * 0.5, base_center[2]), size, mat_idx, yaw)


def add_beam(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    width: float,
    height: float,
    mat_idx: int,
    *,
    cap_ends: bool = False,
) -> None:
    """Add a 4-sided timber/steel strut connecting arbitrary 3D glTF points p0 -> p1."""
    d = v3_sub(p1, p0)
    length = v3_len(d)
    if length < 1e-4:
        return
    fwd = v3_scale(d, 1.0 / length)
    up_ref = (0.0, 1.0, 0.0) if abs(fwd[1]) < 0.92 else (1.0, 0.0, 0.0)
    right = v3_norm(v3_cross(fwd, up_ref))
    up = v3_norm(v3_cross(right, fwd))
    hw, hh = width * 0.5, height * 0.5
    offs = [
        v3_add(v3_scale(right, -hw), v3_scale(up, -hh)),
        v3_add(v3_scale(right, hw), v3_scale(up, -hh)),
        v3_add(v3_scale(right, hw), v3_scale(up, hh)),
        v3_add(v3_scale(right, -hw), v3_scale(up, hh)),
    ]
    v0 = [bm.verts.new(w2b(*v3_add(p0, o))) for o in offs]
    v1 = [bm.verts.new(w2b(*v3_add(p1, o))) for o in offs]
    for i in range(4):
        ni = (i + 1) % 4
        f = bm.faces.new([v0[i], v0[ni], v1[ni], v1[i]])
        f.material_index = mat_idx
    if cap_ends:
        bm.faces.new(list(reversed(v0))).material_index = mat_idx
        bm.faces.new(v1).material_index = mat_idx


def add_swept_rect_strip(
    bm: bmesh.types.BMesh,
    pts: list[tuple[float, float, float]],
    width: float,
    height: float,
    mat_idx: int,
    *,
    offset_right: float = 0.0,
    offset_y: float = 0.0,
    smooth: bool = True,
) -> None:
    """Sweep a continuous 4-sided rectangular rail/girder along a 3D glTF polyline."""
    if len(pts) < 2:
        return
    hw, hh = width * 0.5, height * 0.5
    rings: list[list[bmesh.types.BMVert]] = []
    for i, p in enumerate(pts):
        if i == 0:
            tang = v3_norm(v3_sub(pts[1], pts[0]))
        elif i == len(pts) - 1:
            tang = v3_norm(v3_sub(pts[-1], pts[-2]))
        else:
            tang = v3_norm(v3_sub(pts[i + 1], pts[i - 1]))
        horiz = v3_norm((tang[0], 0.0, tang[2]), fallback=(1.0, 0.0, 0.0))
        right = (-horiz[2], 0.0, horiz[0])
        up = (0.0, 1.0, 0.0)
        c = (p[0] + right[0] * offset_right, p[1] + offset_y, p[2] + right[2] * offset_right)
        offs = [
            v3_add(v3_scale(right, -hw), v3_scale(up, -hh)),
            v3_add(v3_scale(right, hw), v3_scale(up, -hh)),
            v3_add(v3_scale(right, hw), v3_scale(up, hh)),
            v3_add(v3_scale(right, -hw), v3_scale(up, hh)),
        ]
        rings.append([bm.verts.new(w2b(*v3_add(c, o))) for o in offs])

    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for s in range(4):
            ns = (s + 1) % 4
            f = bm.faces.new([r0[s], r0[ns], r1[ns], r1[s]])
            f.material_index = mat_idx
            f.smooth = smooth
    bm.faces.new(list(reversed(rings[0]))).material_index = mat_idx
    bm.faces.new(rings[-1]).material_index = mat_idx


def add_cylinder(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    radius_bottom: float,
    radius_top: float,
    height: float,
    segments: int,
    mat_idx: int,
    *,
    cap_bottom: bool = True,
    cap_top: bool = True,
    rib_amp: float = 0.0,
    smooth: bool = True,
) -> None:
    """Add a vertical cylinder/frustum (optionally ribbed for Saguaro cacti)."""
    cx, cy, cz = base_center
    bot_verts = []
    top_verts = []
    for i in range(segments):
        ang = (2.0 * math.pi * i) / segments
        rib = 1.0 + rib_amp * (1.0 if i % 2 == 0 else -1.0)
        ca, sa = math.cos(ang), math.sin(ang)
        bot_verts.append(bm.verts.new(w2b(cx + ca * radius_bottom * rib, cy, cz + sa * radius_bottom * rib)))
        top_verts.append(bm.verts.new(w2b(cx + ca * radius_top * rib, cy + height, cz + sa * radius_top * rib)))
    for i in range(segments):
        ni = (i + 1) % segments
        f = bm.faces.new([bot_verts[i], bot_verts[ni], top_verts[ni], top_verts[i]])
        f.material_index = mat_idx
        f.smooth = smooth
    if cap_bottom and radius_bottom > 1e-4:
        bm.faces.new(list(reversed(bot_verts))).material_index = mat_idx
    if cap_top and radius_top > 1e-4:
        bm.faces.new(top_verts).material_index = mat_idx


def add_tube_along_points(
    bm: bmesh.types.BMesh,
    pts: list[tuple[float, float, float]],
    radii: list[float],
    segments: int,
    mat_idx: int,
    *,
    cap_ends: bool = True,
    rib_amp: float = 0.0,
    smooth: bool = True,
) -> None:
    """Sweep a circular/ribbed cross-section along a 3D glTF polyline."""
    if len(pts) < 2:
        return
    rings: list[list[bmesh.types.BMVert]] = []
    prev_up = (0.0, 1.0, 0.0)
    for idx, p in enumerate(pts):
        if idx == 0:
            tangent = v3_norm(v3_sub(pts[1], pts[0]))
        elif idx == len(pts) - 1:
            tangent = v3_norm(v3_sub(pts[-1], pts[-2]))
        else:
            tangent = v3_norm(v3_sub(pts[idx + 1], pts[idx - 1]))
        ref = prev_up if abs(tangent[0] * prev_up[0] + tangent[1] * prev_up[1] + tangent[2] * prev_up[2]) < 0.9 else (1.0, 0.0, 0.0)
        right = v3_norm(v3_cross(tangent, ref))
        up = v3_norm(v3_cross(right, tangent))
        prev_up = up
        r = radii[idx]
        ring = []
        for s in range(segments):
            ang = (2.0 * math.pi * s) / segments
            rib = 1.0 + rib_amp * (1.0 if s % 2 == 0 else -1.0)
            ca, sa = math.cos(ang) * r * rib, math.sin(ang) * r * rib
            wp = v3_add(p, v3_add(v3_scale(right, ca), v3_scale(up, sa)))
            ring.append(bm.verts.new(w2b(*wp)))
        rings.append(ring)

    for r_i in range(len(rings) - 1):
        r0, r1 = rings[r_i], rings[r_i + 1]
        for s in range(segments):
            ns = (s + 1) % segments
            f = bm.faces.new([r0[s], r0[ns], r1[ns], r1[s]])
            f.material_index = mat_idx
            f.smooth = smooth

    if cap_ends:
        bm.faces.new(list(reversed(rings[0]))).material_index = mat_idx
        bm.faces.new(rings[-1]).material_index = mat_idx


def add_wedge_ramp(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    width: float,
    height: float,
    length: float,
    yaw: float,
    body_mat: int,
    deck_mat: int,
    sink: float = 2.0,
) -> None:
    """Add a drivable ramp rising toward local +Z (yaw rotates +Z in XZ)."""
    hw, hl = width * 0.5, length * 0.5
    # Bottom vertices sunk by `sink` below base_center[1] for seamless terrain grounding
    y_bot = -sink
    y_low = 0.08
    y_hi = height
    pts_local = [
        (-hw, y_bot, -hl),  # 0 back-left-bot
        (hw, y_bot, -hl),   # 1 back-right-bot
        (hw, y_bot, hl),    # 2 front-right-bot
        (-hw, y_bot, hl),   # 3 front-left-bot
        (-hw, y_low, -hl),  # 4 entry-left
        (hw, y_low, -hl),   # 5 entry-right
        (hw, y_hi, hl),     # 6 lip-right
        (-hw, y_hi, hl),    # 7 lip-left
    ]
    v = [bm.verts.new(w2b(*local_to_world(base_center, yaw, *p))) for p in pts_local]
    # Deck surface
    bm.faces.new([v[4], v[5], v[6], v[7]]).material_index = deck_mat
    # Front vertical lip
    bm.faces.new([v[3], v[2], v[6], v[7]]).material_index = body_mat
    # Entry kick
    bm.faces.new([v[0], v[4], v[5], v[1]]).material_index = body_mat
    # Sides
    bm.faces.new([v[1], v[5], v[6], v[2]]).material_index = body_mat
    bm.faces.new([v[0], v[3], v[7], v[4]]).material_index = body_mat
    # Bottom
    bm.faces.new([v[0], v[1], v[2], v[3]]).material_index = body_mat


def add_pitched_roof(
    bm: bmesh.types.BMesh,
    origin: tuple[float, float, float],
    yaw: float,
    width: float,
    depth: float,
    base_y: float,
    ridge_h: float,
    mat_idx: int,
    gable_mat: int,
) -> None:
    """Add a simple gable roof running along local Z (ridge along Z)."""
    hw, hd = width * 0.5, depth * 0.5
    pts = [
        (-hw, base_y, -hd),
        (hw, base_y, -hd),
        (0.0, base_y + ridge_h, -hd),
        (-hw, base_y, hd),
        (hw, base_y, hd),
        (0.0, base_y + ridge_h, hd),
    ]
    v = [bm.verts.new(w2b(*local_to_world(origin, yaw, *p))) for p in pts]
    bm.faces.new([v[0], v[1], v[2]]).material_index = gable_mat
    bm.faces.new([v[3], v[5], v[4]]).material_index = gable_mat
    bm.faces.new([v[0], v[2], v[5], v[3]]).material_index = mat_idx
    bm.faces.new([v[1], v[4], v[5], v[2]]).material_index = mat_idx
    bm.faces.new([v[0], v[3], v[4], v[1]]).material_index = gable_mat


# ---------------------------------------------------------------------------
# 1. Western Train-Depot Roundhouse Garage at GARAGE_ANCHORS["western_roundhouse"]
# ---------------------------------------------------------------------------


def build_western_roundhouse(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> dict[str, Any]:
    """Iconic semicircular brick-and-timber locomotive roundhouse at (-330, 290)."""
    cx, cz = ROUNDHOUSE_X, ROUNDHOUSE_Z
    gy = terrain_height(cx, cz)
    min_y = footprint_min_y(cx, cz, 26.0, 26.0)
    floor_y = gy + 0.18
    sink_h = max(2.2, floor_y - (min_y - 2.0))

    # Orientation: open front turntable bay faces ENE (+X, -Z) toward Boomtown Main Street!
    # Forward = (cos(-0.35), sin(-0.35)) in XZ -> yaw_open = 0.35 rad
    open_angle = -0.32  # radians from +X toward +Z (slightly N of East)

    bm = bmesh.new()

    # 1. Turntable concrete/stone pit rim ring (radius 9.2..11.2 m)
    pit_segs = 20
    r_in, r_out = 9.0, 11.4
    for i in range(pit_segs):
        a0 = (2.0 * math.pi * i) / pit_segs
        a1 = (2.0 * math.pi * (i + 1)) / pit_segs
        p0_in = (cx + math.cos(a0) * r_in, floor_y, cz + math.sin(a0) * r_in)
        p1_in = (cx + math.cos(a1) * r_in, floor_y, cz + math.sin(a1) * r_in)
        p0_out = (cx + math.cos(a0) * r_out, floor_y + 0.25, cz + math.sin(a0) * r_out)
        p1_out = (cx + math.cos(a1) * r_out, floor_y + 0.25, cz + math.sin(a1) * r_out)
        p0_bot = (p0_out[0], floor_y - sink_h, p0_out[2])
        p1_bot = (p1_out[0], floor_y - sink_h, p1_out[2])
        add_quad(bm, p0_in, p1_in, p1_out, p0_out, m["Mat_Stone_Masonry"])
        add_quad(bm, p0_out, p1_out, p1_bot, p0_bot, m["Mat_Stone_Masonry"])

    # Recessed stone pit floor
    add_cylinder(bm, (cx, floor_y - 1.6, cz), r_in + 0.3, r_in + 0.3, 1.35, 16, m["Mat_Stone_Masonry"])

    # 2. Semicircular 4-Stall Roundhouse Shed wrapping behind turntable (from open_angle+pi-1.15 to open_angle+pi+1.15)
    back_center_ang = open_angle + math.pi
    arc_half = 1.24  # ~142 degrees total fan for 4 wide locomotive stalls
    num_stalls = 4
    r_inner = 13.0
    r_outer = 25.5
    wall_h = 8.4
    roof_h_inner = 9.2
    roof_h_outer = 7.8

    # Foundation apron under roundhouse arc
    for s in range(num_stalls):
        a0 = back_center_ang - arc_half + (2.0 * arc_half * s) / num_stalls
        a1 = back_center_ang - arc_half + (2.0 * arc_half * (s + 1)) / num_stalls
        amid = 0.5 * (a0 + a1)
        ca0, sa0 = math.cos(a0), math.sin(a0)
        ca1, sa1 = math.cos(a1), math.sin(a1)
        cam, sam = math.cos(amid), math.sin(amid)

        # Stall concrete slab + skirt sunk into terrain
        p_in0 = (cx + ca0 * (r_inner - 1.4), floor_y, cz + sa0 * (r_inner - 1.4))
        p_in1 = (cx + ca1 * (r_inner - 1.4), floor_y, cz + sa1 * (r_inner - 1.4))
        p_out0 = (cx + ca0 * (r_outer + 1.0), floor_y, cz + sa0 * (r_outer + 1.0))
        p_out1 = (cx + ca1 * (r_outer + 1.0), floor_y, cz + sa1 * (r_outer + 1.0))
        add_quad(bm, p_in0, p_in1, p_out1, p_out0, m["Mat_Stone_Masonry"])
        add_quad(
            bm,
            p_out0,
            p_out1,
            (p_out1[0], floor_y - sink_h, p_out1[2]),
            (p_out0[0], floor_y - sink_h, p_out0[2]),
            m["Mat_Stone_Masonry"],
        )

        # Twin radial steel locomotive tracks running from turntable rim deep into each stall
        radial = (cam, 0.0, sam)
        perp = (-sam, 0.0, cam)
        for rail_off in (-1.15, 1.15):
            rp0 = (
                cx + radial[0] * (r_in + 0.4) + perp[0] * rail_off,
                floor_y + 0.14,
                cz + radial[2] * (r_in + 0.4) + perp[2] * rail_off,
            )
            rp1 = (
                cx + radial[0] * (r_outer - 1.6) + perp[0] * rail_off,
                floor_y + 0.14,
                cz + radial[2] * (r_outer - 1.6) + perp[2] * rail_off,
            )
            add_beam(bm, rp0, rp1, 0.22, 0.18, m["Mat_Steel_Rail"])

        # Back brick wall with glowing arched depot window
        wall_bot0 = (cx + ca0 * r_outer, floor_y, cz + sa0 * r_outer)
        wall_bot1 = (cx + ca1 * r_outer, floor_y, cz + sa1 * r_outer)
        wall_top0 = (cx + ca0 * r_outer, floor_y + wall_h, cz + sa0 * r_outer)
        wall_top1 = (cx + ca1 * r_outer, floor_y + wall_h, cz + sa1 * r_outer)
        add_quad(bm, wall_bot0, wall_bot1, wall_top1, wall_top0, m["Mat_Brick_Depot"])
        # Inner face of back wall (thick brick)
        ri_w = r_outer - 0.85
        wb0_i = (cx + ca0 * ri_w, floor_y, cz + sa0 * ri_w)
        wb1_i = (cx + ca1 * ri_w, floor_y, cz + sa1 * ri_w)
        wt0_i = (cx + ca0 * ri_w, floor_y + wall_h, cz + sa0 * ri_w)
        wt1_i = (cx + ca1 * ri_w, floor_y + wall_h, cz + sa1 * ri_w)
        add_quad(bm, wb1_i, wb0_i, wt0_i, wt1_i, m["Mat_Brick_Depot"])

        # Warm glowing factory window on outer wall
        win_center = (cx + cam * (r_outer + 0.15), floor_y + 4.3, cz + sam * (r_outer + 0.15))
        stall_yaw = math.atan2(-cam, sam)
        add_box(bm, win_center, (4.2, 3.0, 0.25), m["Mat_Window_Amber"], stall_yaw)
        add_box(bm, (cx + cam * (r_outer + 0.28), floor_y + 4.3, cz + sam * (r_outer + 0.28)), (4.5, 0.28, 0.2), m["Mat_Timber_Dark"], stall_yaw)

        # Timber stall roof segment + raised clerestory monitor + smokestack
        rf_in0 = (cx + ca0 * (r_inner - 0.8), floor_y + roof_h_inner, cz + sa0 * (r_inner - 0.8))
        rf_in1 = (cx + ca1 * (r_inner - 0.8), floor_y + roof_h_inner, cz + sa1 * (r_inner - 0.8))
        rf_out0 = (cx + ca0 * (r_outer + 1.1), floor_y + roof_h_outer, cz + sa0 * (r_outer + 1.1))
        rf_out1 = (cx + ca1 * (r_outer + 1.1), floor_y + roof_h_outer, cz + sa1 * (r_outer + 1.1))
        add_quad(bm, rf_in0, rf_in1, rf_out1, rf_out0, m["Mat_Roof_Shingle"])
        # Roof fascia beam along inner entrance
        add_beam(bm, rf_in0, rf_in1, 0.9, 1.35, m["Mat_Timber_Redwood"])
        # Clerestory glowing monitor lantern atop each bay
        cl_c = (cx + cam * 18.2, floor_y + 9.8, cz + sam * 18.2)
        add_box(bm, cl_c, (5.0, 1.6, 3.4), m["Mat_Timber_Dark"], stall_yaw)
        add_box(bm, (cl_c[0] - cam * 1.75, cl_c[1], cl_c[2] - sam * 1.75), (4.2, 0.95, 0.25), m["Mat_Window_Amber"], stall_yaw)
        # Vintage iron locomotive smokestack on roof
        st_x = cx + cam * 21.8
        st_z = cz + sam * 21.8
        add_cylinder(bm, (st_x, floor_y + 8.1, st_z), 0.55, 0.42, 3.2, 8, m["Mat_Iron_Dark"])
        add_cylinder(bm, (st_x, floor_y + 11.1, st_z), 0.72, 0.65, 0.45, 8, m["Mat_Brass_Gold"])

    # 5 Brick & Timber Piers framing the 4 open locomotive bay entrances
    for p_i in range(num_stalls + 1):
        ang = back_center_ang - arc_half + (2.0 * arc_half * p_i) / num_stalls
        ca, sa = math.cos(ang), math.sin(ang)
        yaw_p = math.atan2(-ca, sa)
        # Front pier
        add_box_bottom(bm, (cx + ca * r_inner, floor_y - 1.0, cz + sa * r_inner), (1.35, wall_h + 1.6, 1.45), m["Mat_Brick_Depot"], yaw_p)
        # Mid support timber column
        add_box_bottom(bm, (cx + ca * 19.2, floor_y, cz + sa * 19.2), (0.75, wall_h + 0.4, 0.75), m["Mat_Timber_Dark"], yaw_p)
        # End side walls on first and last pier
        if p_i in (0, num_stalls):
            w_mid_r = 0.5 * (r_inner + r_outer)
            add_box_bottom(
                bm,
                (cx + ca * w_mid_r, floor_y - 1.5, cz + sa * w_mid_r),
                (0.95, wall_h + 1.5, (r_outer - r_inner)),
                m["Mat_Brick_Depot"],
                yaw_p,
            )

    # 3. Trackside Locomotive Water Spout (right next to Stall 1 north wing)
    sp_ang = back_center_ang - arc_half - 0.16
    sp_x = cx + math.cos(sp_ang) * 14.5
    sp_z = cz + math.sin(sp_ang) * 14.5
    sp_y = terrain_height(sp_x, sp_z)
    add_cylinder(bm, (sp_x, sp_y - 1.2, sp_z), 0.55, 0.45, 7.2, 8, m["Mat_Iron_Dark"])
    add_cylinder(bm, (sp_x, sp_y + 5.8, sp_z), 0.75, 0.75, 0.7, 8, m["Mat_Brass_Gold"])
    spout_tip = (sp_x + math.cos(open_angle) * 3.8, sp_y + 5.1, sp_z + math.sin(open_angle) * 3.8)
    add_beam(bm, (sp_x, sp_y + 6.0, sp_z), spout_tip, 0.42, 0.42, m["Mat_Iron_Dark"])
    add_cylinder(bm, (spout_tip[0], spout_tip[1] - 1.4, spout_tip[2]), 0.35, 0.25, 1.4, 8, m["Mat_Brass_Gold"])

    # 4. Roof Takeoff Ramp climbing up onto the South-East Roundhouse Roof & launching NE!
    # Placed smoothly alongside the south wing of the roundhouse
    roof_ramp_base = (cx + 4.5, floor_y, cz + 21.5)
    roof_ramp_yaw = 2.62  # climbs NW up onto the curved roof edge
    add_wedge_ramp(
        bm,
        roof_ramp_base,
        width=7.4,
        height=8.6,
        length=22.0,
        yaw=roof_ramp_yaw,
        body_mat=m["Mat_Timber_Redwood"],
        deck_mat=m["Mat_Ramp_Deck"],
        sink=2.2,
    )
    # Takeoff kicker lip perched on top of the roundhouse roof facing NE toward Boomtown!
    kicker_ang = back_center_ang + 0.15
    kx = cx + math.cos(kicker_ang) * 17.5
    kz = cz + math.sin(kicker_ang) * 17.5
    add_wedge_ramp(
        bm,
        (kx, floor_y + 8.6, kz),
        width=7.8,
        height=2.6,
        length=10.5,
        yaw=math.radians(58.0),
        body_mat=m["Mat_Timber_Dark"],
        deck_mat=m["Mat_Boost_Cyan"],
        sink=0.6,
    )

    finalize_mesh_obj("Western_Roundhouse_Garage", bm, mats, parent=root)

    # 5. Separate Central Rotating Turntable Bay Mesh (pivoted right at (-330, gy, 290))
    bm_tt = bmesh.new()
    # Local origin is at (cx, floor_y, cz) so animation/rotation spins around local Y cleanly
    add_cylinder(bm_tt, (0.0, -0.45, 0.0), 8.6, 8.6, 0.55, 20, m["Mat_Timber_Dark"])
    add_cylinder(bm_tt, (0.0, 0.08, 0.0), 7.6, 7.6, 0.12, 20, m["Mat_Timber_Plank"])
    # Central brass star hub
    add_cylinder(bm_tt, (0.0, 0.18, 0.0), 2.1, 1.8, 0.22, 12, m["Mat_Brass_Gold"])
    add_cylinder(bm_tt, (0.0, 0.36, 0.0), 1.2, 1.2, 0.12, 12, m["Mat_Boost_Cyan"])
    # Heavy bridge steel girders + twin rails across turntable diameter
    for side in (-1.0, 1.0):
        add_box(bm_tt, (0.0, 0.35, side * 2.15), (17.2, 0.85, 0.55), m["Mat_Iron_Dark"], open_angle)
        add_box(bm_tt, (0.0, 0.22, side * 1.15), (17.4, 0.18, 0.22), m["Mat_Steel_Rail"], open_angle)
    # Glowing indicator chevrons on turntable deck
    for side in (-4.8, 4.8):
        px, _, pz = rot_y((side, 0.0, 0.0), open_angle)
        add_box(bm_tt, (px, 0.24, pz), (1.8, 0.08, 1.4), m["Mat_Gold_Glow"], open_angle)
    finalize_mesh_obj(
        "Garage_Western_Roundhouse_Turntable",
        bm_tt,
        mats,
        parent=root,
        location_gltf=(cx, floor_y, cz),
    )

    return {
        "id": "western_roundhouse",
        "name": "Western Train-Depot Roundhouse Garage",
        "biome": "western",
        "node": "Western_Roundhouse_Garage",
        "turntable_node": "Garage_Western_Roundhouse_Turntable",
        "position": round3((cx, floor_y + 0.3, cz)),
        "entry_position": round3((cx + math.cos(open_angle) * 14.0, floor_y + 0.3, cz + math.sin(open_angle) * 14.0)),
        "yaw_deg": round(math.degrees(open_angle), 1),
        "stalls": 4,
        "turntable_radius": 8.6,
        "roof_ramp_position": round3((kx, floor_y + 9.8, kz)),
    }


# ---------------------------------------------------------------------------
# 2. Frontier Boomtown (Saloon, General Store, Sheriff, Bank, Hotel, Arch,
#    Water Tower, 2 Spinning-Blade Ranch Windmills)
# ---------------------------------------------------------------------------


def build_saloon(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    cx: float,
    cz: float,
    yaw: float,
) -> tuple[float, float, float]:
    """Grand 2-Story Golden Horseshoe Saloon with porch, columns, balcony & glowing horseshoe."""
    y = footprint_avg_y(cx, cz, 9.5, 7.5, yaw)
    min_y = footprint_min_y(cx, cz, 9.5, 7.5, yaw)
    sink = max(1.8, y - (min_y - 1.5))
    o = (cx, y, cz)

    # Sunk stone foundation + boardwalk porch
    add_box_bottom(bm, (cx, y - sink, cz), (18.4, sink + 0.5, 14.2), m["Mat_Stone_Masonry"], yaw)
    # Main 2-story timber hull
    add_box_bottom(bm, (cx, y + 0.45, cz), (17.2, 9.8, 10.6), m["Mat_Timber_Sunlit"], yaw)
    # Front wooden boardwalk porch (+Z local is front)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 0.3, 6.8), (18.2, 0.55, 3.6), m["Mat_Timber_Plank"], yaw)
    # Porch roof / 2nd-floor balcony floor
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 4.85, 6.9), (18.2, 0.45, 3.8), m["Mat_Timber_Dark"], yaw)
    # 6 Porch columns + balcony railing
    for ix in (-7.8, -4.6, -1.6, 1.6, 4.6, 7.8):
        add_box_bottom(bm, local_to_world(o, yaw, ix, 0.8, 8.3), (0.45, 4.1, 0.45), m["Mat_Timber_Dark"], yaw)
        add_box_bottom(bm, local_to_world(o, yaw, ix, 5.25, 8.3), (0.35, 1.35, 0.35), m["Mat_Timber_Dark"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 6.45, 8.3), (16.4, 0.25, 0.35), m["Mat_Timber_Redwood"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 5.85, 8.3), (16.0, 0.16, 0.22), m["Mat_Timber_Plank"], yaw)

    # Grand western stepped false-front parapet
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 10.2, 5.1), (17.6, 2.8, 0.85), m["Mat_Saloon_Crimson"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 13.0, 5.1), (9.6, 1.9, 0.9), m["Mat_Saloon_Crimson"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 14.9, 5.1), (10.2, 0.42, 1.15), m["Mat_Brass_Gold"], yaw)
    add_pitched_roof(bm, o, yaw, 17.6, 10.8, 10.2, 2.4, m["Mat_Roof_Shingle"], m["Mat_Timber_Dark"])

    # Glowing Golden Horseshoe Marquee Sign on parapet!
    hs_center = local_to_world(o, yaw, 0.0, 12.6, 5.75)
    hs_pts = []
    for k in range(9):
        a = math.radians(-40.0 + 260.0 * (k / 8.0))
        lx = math.cos(a) * 1.85
        ly = math.sin(a) * 1.95
        hs_pts.append(local_to_world(hs_center, yaw, lx, ly, 0.0))
    add_tube_along_points(bm, hs_pts, [0.34] * len(hs_pts), 6, m["Mat_Gold_Glow"])

    # Swinging saloon double doors + warm lit amber windows (ground + 2nd floor)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 0.85, 5.38), (2.8, 3.2, 0.25), m["Mat_Timber_Redwood"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 1.5, 5.52), (2.2, 1.9, 0.14), m["Mat_Window_Amber"], yaw)
    for wx in (-5.6, -2.8, 2.8, 5.6):
        add_box_bottom(bm, local_to_world(o, yaw, wx, 1.6, 5.38), (1.8, 2.2, 0.25), m["Mat_Window_Amber"], yaw)
        add_box_bottom(bm, local_to_world(o, yaw, wx, 6.2, 5.38), (1.7, 2.3, 0.25), m["Mat_Window_Amber"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 6.0, 5.38), (2.2, 2.8, 0.25), m["Mat_Window_Amber"], yaw)
    return (cx, y, cz)


def build_frontier_shop(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    cx: float,
    cz: float,
    yaw: float,
    width: float,
    depth: float,
    height: float,
    wall_mat: int,
    parapet_mat: int,
    *,
    has_awning: bool = False,
    has_balcony: bool = False,
    badge_kind: str = "none",
) -> tuple[float, float, float]:
    """Modular frontier western building (General Store, Sheriff, Bank, Hotel)."""
    y = footprint_avg_y(cx, cz, width * 0.55, depth * 0.55, yaw)
    min_y = footprint_min_y(cx, cz, width * 0.55, depth * 0.55, yaw)
    sink = max(1.8, y - (min_y - 1.5))
    o = (cx, y, cz)
    hd = depth * 0.5

    # Foundation + main block
    add_box_bottom(bm, (cx, y - sink, cz), (width + 0.8, sink + 0.45, depth + 2.8), m["Mat_Stone_Masonry"], yaw)
    add_box_bottom(bm, (cx, y + 0.4, cz), (width, height, depth), wall_mat, yaw)
    # Porch deck on +Z front
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 0.3, hd + 1.5), (width + 0.6, 0.48, 3.0), m["Mat_Timber_Plank"], yaw)
    # False-front parapet
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, height + 0.35, hd - 0.35), (width + 0.4, 2.2, 0.75), parapet_mat, yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, height + 2.55, hd - 0.35), (width + 0.8, 0.35, 0.95), m["Mat_Timber_Dark"], yaw)
    add_pitched_roof(bm, o, yaw, width + 0.4, depth + 0.3, height + 0.35, 1.8, m["Mat_Roof_Shingle"], m["Mat_Timber_Dark"])

    # Porch posts
    n_posts = 4 if width >= 12.0 else 3
    for i in range(n_posts):
        lx = -width * 0.44 + (width * 0.88) * (i / (n_posts - 1))
        add_box_bottom(bm, local_to_world(o, yaw, lx, 0.75, hd + 2.65), (0.38, 3.6, 0.38), m["Mat_Timber_Dark"], yaw)

    if has_awning:
        # Striped red-and-cream General Store awning
        n_stripes = 5
        sw = width / n_stripes
        for s in range(n_stripes):
            lx = -width * 0.5 + (s + 0.5) * sw
            s_mat = m["Mat_Saloon_Crimson"] if s % 2 == 0 else m["Mat_Awning_Cream"]
            add_beam(
                bm,
                local_to_world(o, yaw, lx, 4.6, hd),
                local_to_world(o, yaw, lx, 3.9, hd + 2.9),
                sw * 0.98,
                0.24,
                s_mat,
            )
    elif has_balcony:
        # 2-story Hotel wrap balcony
        add_box_bottom(bm, local_to_world(o, yaw, 0.0, 4.3, hd + 1.5), (width + 0.6, 0.38, 3.1), m["Mat_Timber_Dark"], yaw)
        add_box_bottom(bm, local_to_world(o, yaw, 0.0, 5.55, hd + 2.7), (width + 0.4, 0.24, 0.28), m["Mat_Timber_Plank"], yaw)
        for i in range(n_posts):
            lx = -width * 0.44 + (width * 0.88) * (i / (n_posts - 1))
            add_box_bottom(bm, local_to_world(o, yaw, lx, 4.65, hd + 2.7), (0.30, 1.1, 0.30), m["Mat_Timber_Dark"], yaw)
    else:
        add_box_bottom(bm, local_to_world(o, yaw, 0.0, 4.25, hd + 1.5), (width + 0.6, 0.35, 3.0), m["Mat_Timber_Dark"], yaw)

    # Door & glowing windows
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, 0.75, hd + 0.08), (2.2, 2.9, 0.22), m["Mat_Timber_Dark"], yaw)
    for wx in (-width * 0.28, width * 0.28):
        add_box_bottom(bm, local_to_world(o, yaw, wx, 1.5, hd + 0.08), (1.8, 1.9, 0.22), m["Mat_Window_Amber"], yaw)
    if height >= 7.5:
        for wx in (-width * 0.30, 0.0, width * 0.30):
            add_box_bottom(bm, local_to_world(o, yaw, wx, 5.6, hd + 0.08), (1.7, 2.0, 0.22), m["Mat_Window_Amber"], yaw)

    if badge_kind == "sheriff_star":
        # Glowing brass Sheriff Star medallion on parapet
        sc = local_to_world(o, yaw, 0.0, height + 1.45, hd + 0.15)
        add_box(bm, sc, (1.55, 1.55, 0.28), m["Mat_Gold_Glow"], yaw)
        add_box(bm, sc, (1.55, 1.55, 0.28), m["Mat_Gold_Glow"], yaw + math.pi * 0.25)
    elif badge_kind == "bank_pediment":
        # Sandstone triangular pediment & brass vault medallion
        add_box_bottom(bm, local_to_world(o, yaw, 0.0, height + 2.75, hd - 0.2), (6.4, 1.4, 0.8), m["Mat_Sandstone_Cream"], yaw)
        add_box(bm, local_to_world(o, yaw, 0.0, height + 1.45, hd + 0.18), (4.6, 1.1, 0.22), m["Mat_Brass_Gold"], yaw)
    return (cx, y, cz)


def build_welcome_arch(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    cx: float,
    cz: float,
    yaw: float,
) -> tuple[float, float, float]:
    """Wooden Boomtown Welcome Arch spanning the NE entrance road."""
    y = footprint_avg_y(cx, cz, 8.5, 2.5, yaw)
    min_y = footprint_min_y(cx, cz, 8.5, 2.5, yaw)
    o = (cx, y, cz)
    half_span = 8.4
    arch_h = 9.4

    for side in (-1.0, 1.0):
        px = side * half_span
        py_g = terrain_height(*local_to_world(o, yaw, px, 0.0, 0.0)[::2])
        # Twin A-frame timber posts per side
        for dz in (-1.3, 1.3):
            p_bot = local_to_world(o, yaw, px, py_g - y - 1.8, dz)
            p_top = local_to_world(o, yaw, px * 0.93, arch_h, dz * 0.45)
            add_beam(bm, p_bot, p_top, 0.72, 0.72, m["Mat_Timber_Dark"])
        # Cross bracing on each tower
        add_beam(
            bm,
            local_to_world(o, yaw, px, 2.2, -1.1),
            local_to_world(o, yaw, px * 0.96, 6.2, 0.8),
            0.32,
            0.32,
            m["Mat_Timber_Sunlit"],
        )
        add_beam(
            bm,
            local_to_world(o, yaw, px, 2.2, 1.1),
            local_to_world(o, yaw, px * 0.96, 6.2, -0.8),
            0.32,
            0.32,
            m["Mat_Timber_Sunlit"],
        )
        # Glowing frontier lantern on inner leg
        add_box(bm, local_to_world(o, yaw, px - side * 1.1, 6.8, 0.0), (0.65, 0.95, 0.65), m["Mat_Window_Amber"], yaw)

    # Overhead arched timber sign beam + glowing golden star crest
    add_box(bm, local_to_world(o, yaw, 0.0, arch_h + 0.2, 0.0), (half_span * 2.05, 1.05, 1.25), m["Mat_Timber_Redwood"], yaw)
    add_box(bm, local_to_world(o, yaw, 0.0, arch_h + 1.55, 0.0), (11.5, 1.9, 0.55), m["Mat_Timber_Plank"], yaw)
    add_box(bm, local_to_world(o, yaw, 0.0, arch_h + 2.85, 0.0), (2.2, 2.2, 0.4), m["Mat_Gold_Glow"], yaw)
    return (cx, min_y, cz)


def build_water_tower(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    cx: float,
    cz: float,
) -> tuple[float, float, float]:
    """Tall cross-braced Frontier Water Tower with redwood tank, iron hoops & water spout."""
    y = terrain_height(cx, cz)
    min_y = footprint_min_y(cx, cz, 4.2, 4.2)
    base_y = min_y - 1.6
    plat_y = y + 11.2

    # 4 canted corner legs + 2 tiers of X-bracing
    bot_r, top_r = 4.0, 2.8
    legs_bot = []
    legs_top = []
    for i in range(4):
        ang = math.pi * 0.25 + i * math.pi * 0.5
        ca, sa = math.cos(ang), math.sin(ang)
        pb = (cx + ca * bot_r, base_y, cz + sa * bot_r)
        pt = (cx + ca * top_r, plat_y, cz + sa * top_r)
        legs_bot.append(pb)
        legs_top.append(pt)
        add_beam(bm, pb, pt, 0.52, 0.52, m["Mat_Timber_Dark"])
        add_box_bottom(bm, (pb[0], base_y, pb[2]), (1.1, (y - base_y) + 0.6, 1.1), m["Mat_Stone_Masonry"])

    # 2 tiers of horizontal ties + X braces
    mid_y = 0.5 * (y + plat_y)
    for i in range(4):
        ni = (i + 1) % 4
        pb0, pb1 = legs_bot[i], legs_bot[ni]
        pt0, pt1 = legs_top[i], legs_top[ni]
        pm0 = tuple(0.5 * (pb0[k] + pt0[k]) for k in range(3))
        pm1 = tuple(0.5 * (pb1[k] + pt1[k]) for k in range(3))
        p_low0 = (pb0[0], y + 0.9, pb0[2])
        p_low1 = (pb1[0], y + 0.9, pb1[2])
        add_beam(bm, pm0, pm1, 0.30, 0.30, m["Mat_Timber_Sunlit"])
        add_beam(bm, p_low0, pm1, 0.24, 0.24, m["Mat_Timber_Sunlit"])
        add_beam(bm, p_low1, pm0, 0.24, 0.24, m["Mat_Timber_Sunlit"])
        add_beam(bm, pm0, pt1, 0.24, 0.24, m["Mat_Timber_Sunlit"])
        add_beam(bm, pm1, pt0, 0.24, 0.24, m["Mat_Timber_Sunlit"])

    # Timber platform deck
    add_cylinder(bm, (cx, plat_y - 0.3, cz), 4.6, 4.6, 0.65, 10, m["Mat_Timber_Dark"])
    # Cylindrical redwood water tank + 3 iron hoops
    add_cylinder(bm, (cx, plat_y + 0.35, cz), 3.7, 3.6, 5.8, 12, m["Mat_Timber_Redwood"])
    for hy in (1.3, 3.2, 5.1):
        add_cylinder(bm, (cx, plat_y + hy, cz), 3.78, 3.78, 0.24, 12, m["Mat_Iron_Dark"], cap_bottom=False, cap_top=False)
    # Conical shingled roof + brass finial
    add_cylinder(bm, (cx, plat_y + 6.1, cz), 4.35, 0.15, 2.8, 12, m["Mat_Roof_Shingle"])
    add_cylinder(bm, (cx, plat_y + 8.75, cz), 0.16, 0.08, 1.3, 6, m["Mat_Brass_Gold"])
    # Articulated iron train water spout
    add_beam(bm, (cx + 3.4, plat_y + 1.6, cz - 0.6), (cx + 6.8, plat_y - 0.8, cz - 1.2), 0.45, 0.45, m["Mat_Iron_Dark"])
    return (cx, y + 11.0, cz)


def build_ranch_windmill(
    root: bpy.types.Object,
    bm_static: bmesh.types.BMesh,
    mats: list[bpy.types.Material],
    m: dict[str, int],
    name_rotor: str,
    cx: float,
    cz: float,
    yaw: float,
) -> tuple[float, float, float]:
    """Tall cross-braced Ranch Windmill with separate spinning 12-blade rotor wheel."""
    y = terrain_height(cx, cz)
    min_y = footprint_min_y(cx, cz, 3.0, 3.0)
    base_y = min_y - 1.5
    hub_h = 15.2
    hub_y = y + hub_h

    bot_r, top_r = 2.9, 0.85
    legs_b = []
    legs_t = []
    for i in range(4):
        ang = math.pi * 0.25 + i * math.pi * 0.5
        ca, sa = math.cos(ang), math.sin(ang)
        pb = (cx + ca * bot_r, base_y, cz + sa * bot_r)
        pt = (cx + ca * top_r, hub_y - 0.4, cz + sa * top_r)
        legs_b.append(pb)
        legs_t.append(pt)
        add_beam(bm_static, pb, pt, 0.34, 0.34, m["Mat_Timber_Dark"])

    for tier in (0.33, 0.66):
        for i in range(4):
            ni = (i + 1) % 4
            p0 = tuple(legs_b[i][k] + (legs_t[i][k] - legs_b[i][k]) * tier for k in range(3))
            p1 = tuple(legs_b[ni][k] + (legs_t[ni][k] - legs_b[ni][k]) * tier for k in range(3))
            add_beam(bm_static, p0, p1, 0.22, 0.22, m["Mat_Timber_Sunlit"])
            if tier < 0.5:
                p_low = (legs_b[ni][0], y + 0.6, legs_b[ni][2])
                add_beam(bm_static, p0, p_low, 0.18, 0.18, m["Mat_Timber_Sunlit"])
            else:
                add_beam(bm_static, p0, legs_t[ni], 0.18, 0.18, m["Mat_Timber_Sunlit"])

    # Gearbox platform & tail vane
    o = (cx, hub_y, cz)
    add_box(bm_static, (cx, hub_y - 0.5, cz), (2.2, 0.35, 2.2), m["Mat_Timber_Dark"], yaw)
    add_box(bm_static, (cx, hub_y, cz), (0.85, 0.85, 1.8), m["Mat_Iron_Dark"], yaw)
    # Tail boom & red-cream rudder fin (-Z local)
    add_beam(bm_static, local_to_world(o, yaw, 0.0, 0.0, -0.7), local_to_world(o, yaw, 0.0, 0.1, -4.6), 0.24, 0.24, m["Mat_Iron_Dark"])
    add_box(bm_static, local_to_world(o, yaw, 0.0, 0.25, -4.4), (0.16, 1.9, 2.4), m["Mat_Saloon_Crimson"], yaw)

    # Separate spinning 12-blade turbine wheel centered at hub front (+Z local)
    rotor_origin = local_to_world(o, yaw, 0.0, 0.0, 1.35)
    bm_r = bmesh.new()
    # Hub cylinder along local Z (rotated by yaw)
    add_beam(
        bm_r,
        rot_y((0.0, 0.0, -0.55), yaw),
        rot_y((0.0, 0.0, 0.45), yaw),
        0.75,
        0.75,
        m["Mat_Brass_Gold"],
    )
    n_blades = 12
    wheel_r = 4.2
    for b in range(n_blades):
        ang = (2.0 * math.pi * b) / n_blades
        ca, sa = math.cos(ang), math.sin(ang)
        # Blade radial spoke & angled metal vane
        p_in = rot_y((ca * 0.55, sa * 0.55, 0.0), yaw)
        p_out = rot_y((ca * wheel_r, sa * wheel_r, 0.0), yaw)
        add_beam(bm_r, p_in, p_out, 0.14, 0.14, m["Mat_Iron_Dark"])
        # Vane quad
        perp = (-sa, ca)
        q0 = rot_y((ca * 1.1 + perp[0] * 0.22, sa * 1.1 + perp[1] * 0.22, 0.12), yaw)
        q1 = rot_y((ca * 1.1 - perp[0] * 0.22, sa * 1.1 - perp[1] * 0.22, -0.12), yaw)
        q2 = rot_y((ca * (wheel_r - 0.1) - perp[0] * 0.52, sa * (wheel_r - 0.1) - perp[1] * 0.52, -0.22), yaw)
        q3 = rot_y((ca * (wheel_r - 0.1) + perp[0] * 0.52, sa * (wheel_r - 0.1) + perp[1] * 0.52, 0.22), yaw)
        v_mat = m["Mat_Awning_Cream"] if b % 3 != 0 else m["Mat_Turquoise_Trim"]
        add_quad(bm_r, q0, q1, q2, q3, v_mat)
        # Outer rim segment
        ang_next = (2.0 * math.pi * (b + 1)) / n_blades
        r_p0 = rot_y((ca * (wheel_r - 0.15), sa * (wheel_r - 0.15), 0.0), yaw)
        r_p1 = rot_y((math.cos(ang_next) * (wheel_r - 0.15), math.sin(ang_next) * (wheel_r - 0.15), 0.0), yaw)
        add_beam(bm_r, r_p0, r_p1, 0.16, 0.16, m["Mat_Iron_Dark"])

    finalize_mesh_obj(name_rotor, bm_r, mats, parent=root, location_gltf=rotor_origin)
    return (cx, y + 8.0, cz)


def build_frontier_boomtown(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> dict[str, tuple[float, float, float]]:
    bm = bmesh.new()

    # 1. Grand 2-Story Golden Horseshoe Saloon (facing SW toward town square & Roundhouse)
    p_saloon = build_saloon(bm, m, -284.0, 264.0, math.radians(-34.0))
    # 2. Grand Frontier Hotel (2-story, North side of town square facing SE)
    p_hotel = build_frontier_shop(
        bm, m, -322.0, 240.0, math.radians(24.0),
        width=15.0, depth=9.6, height=9.2,
        wall_mat=m["Mat_Timber_Plank"], parapet_mat=m["Mat_Turquoise_Trim"],
        has_balcony=True,
    )
    # 3. Sheriff Outpost (East Main Street facing W)
    p_sheriff = build_frontier_shop(
        bm, m, -256.0, 286.0, math.radians(-82.0),
        width=11.0, depth=8.2, height=5.8,
        wall_mat=m["Mat_Adobe_Warm"], parapet_mat=m["Mat_Timber_Dark"],
        badge_kind="sheriff_star",
    )
    # 4. Frontier Bank (SE corner facing NW)
    p_bank = build_frontier_shop(
        bm, m, -268.0, 318.0, math.radians(-130.0),
        width=12.6, depth=9.0, height=6.8,
        wall_mat=m["Mat_Brick_Depot"], parapet_mat=m["Mat_Sandstone_Cream"],
        badge_kind="bank_pediment",
    )
    # 5. General Store (South side facing N toward Saloon)
    p_store = build_frontier_shop(
        bm, m, -298.0, 330.0, math.radians(174.0),
        width=14.0, depth=8.8, height=6.2,
        wall_mat=m["Mat_Timber_Sunlit"], parapet_mat=m["Mat_Saloon_Crimson"],
        has_awning=True,
    )
    # 6. Wooden Welcome Arch spanning NE Main Street entrance
    p_arch = build_welcome_arch(bm, m, -246.0, 244.0, math.radians(-42.0))
    # 7. Tall Cross-Braced Water Tower alongside the depot tracks
    p_tower = build_water_tower(bm, m, -346.0, 334.0)
    # 8. Two Spinning-Blade Ranch Windmills
    p_wm1 = build_ranch_windmill(root, bm, mats, m, "Windmill_Western_Rotor_01", -262.0, 206.0, math.radians(-35.0))
    p_wm2 = build_ranch_windmill(root, bm, mats, m, "Windmill_Western_Rotor_02", -384.0, 250.0, math.radians(48.0))

    # 9. Corral timber rail fences framing the north ranch & town edges
    corral_runs = [
        [(-282.0, 218.0), (-268.0, 224.0), (-254.0, 222.0)],
        [(-366.0, 238.0), (-378.0, 232.0), (-394.0, 236.0)],
        [(-316.0, 342.0), (-330.0, 348.0), (-342.0, 352.0)],
    ]
    for run in corral_runs:
        for i in range(len(run) - 1):
            x0, z0 = run[i]
            x1, z1 = run[i + 1]
            y0, y1 = terrain_height(x0, z0), terrain_height(x1, z1)
            if i == 0:
                add_beam(bm, (x0, y0 - 0.8, z0), (x0, y0 + 2.1, z0), 0.30, 0.30, m["Mat_Timber_Dark"])
            add_beam(bm, (x1, y1 - 0.8, z1), (x1, y1 + 2.1, z1), 0.30, 0.30, m["Mat_Timber_Dark"])
            for ry in (0.95, 1.75):
                add_beam(bm, (x0, y0 + ry, z0), (x1, y1 + ry, z1), 0.18, 0.22, m["Mat_Timber_Sunlit"])

    finalize_mesh_obj("Western_Frontier_Boomtown", bm, mats, parent=root)

    return {
        "saloon": p_saloon,
        "hotel": p_hotel,
        "sheriff": p_sheriff,
        "bank": p_bank,
        "general_store": p_store,
        "welcome_arch": p_arch,
        "water_tower": p_tower,
        "windmill_1": p_wm1,
        "windmill_2": p_wm2,
    }


# ---------------------------------------------------------------------------
# 3. 3 Colossal Fly-Through Redrock Sandstone Arches & Monument Valley Hoodoos
# ---------------------------------------------------------------------------


def add_sandstone_arch(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    center_xz: tuple[float, float],
    span_dir_xz: tuple[float, float],
    half_span: float,
    arch_rise: float,
    base_thick: float,
    crown_thick: float,
    seed: int = 1,
) -> tuple[float, float, float]:
    """Build a sculpted natural fly-through redrock sandstone arch rooted deep into terrain."""
    cx, cz = center_xz
    dl = math.hypot(span_dir_xz[0], span_dir_xz[1])
    dx, dz = span_dir_xz[0] / dl, span_dir_xz[1] / dl
    px, pz = -dz, dx

    # Sample terrain under left and right feet
    lx, lz = cx - dx * half_span, cz - dz * half_span
    rx, rz = cx + dx * half_span, cz + dz * half_span
    yl = terrain_height(lx, lz)
    yr = terrain_height(rx, rz)
    yc = terrain_height(cx, cz)
    # Arch base anchor well below terrain so zero gap on steep cliffs
    spring_y = max(yl, yr, yc)
    foot_l_y = yl - 7.5
    foot_r_y = yr - 7.5

    steps = 16
    segs = 8
    rings: list[list[bmesh.types.BMVert]] = []
    ring_mats: list[int] = []

    for i in range(steps + 1):
        u = i / steps  # 0 -> 1 from left foot over crown to right foot
        theta = math.pi * (1.0 - u)  # pi -> 0
        # Slight natural sandstone overhang taper & organic rock offset
        s_along = math.cos(theta) * half_span
        if u <= 0.12:
            t_foot = u / 0.12
            y_pos = foot_l_y + (spring_y - foot_l_y) * t_foot
            s_along = -half_span * (1.16 - 0.16 * t_foot)
        elif u >= 0.88:
            t_foot = (1.0 - u) / 0.12
            y_pos = foot_r_y + (spring_y - foot_r_y) * t_foot
            s_along = half_span * (1.16 - 0.16 * t_foot)
        else:
            u_arc = (u - 0.12) / 0.76
            ang_a = math.pi * (1.0 - u_arc)
            s_along = math.cos(ang_a) * half_span
            y_pos = spring_y + (math.sin(ang_a) ** 0.86) * arch_rise

        # Slight wobble in perpendicular direction
        wobble = math.sin(u * math.pi * 3.0 + seed * 1.7) * 1.4
        wx = cx + dx * s_along + px * wobble
        wz = cz + dz * s_along + pz * wobble

        # Tangent along arch curve
        if u < 0.12:
            tang = (0.0, 1.0, 0.0)
        elif u > 0.88:
            tang = (0.0, -1.0, 0.0)
        else:
            u_arc = (u - 0.12) / 0.76
            ang_a = math.pi * (1.0 - u_arc)
            tx = math.sin(ang_a) * dx
            tz = math.sin(ang_a) * dz
            ty = math.cos(ang_a) * (arch_rise / max(half_span, 1.0))
            tang = v3_norm((tx, ty, tz))

        side_v = (px, 0.0, pz)
        norm_v = v3_norm(v3_cross(side_v, tang))

        # Thick feet tapering gracefully to rugged flat-topped sandstone bridge crown
        crown_t = math.sin(u * math.pi)
        rad_n = base_thick * (1.0 - crown_t) + crown_thick * crown_t
        rad_s = rad_n * 1.28

        ring = []
        for s in range(segs):
            a = (2.0 * math.pi * s) / segs
            facet = 1.0 + 0.13 * math.sin(a * 3.0 + i * 1.3 + seed)
            ca, sa = math.cos(a) * rad_s * facet, math.sin(a) * rad_n * facet
            # Flatten top of sandstone arch slightly for authentic erosion strata
            if sa > 0.0 and crown_t > 0.5:
                sa *= 0.78
            pt = (
                wx + side_v[0] * ca + norm_v[0] * sa,
                y_pos + side_v[1] * ca + norm_v[1] * sa,
                wz + side_v[2] * ca + norm_v[2] * sa,
            )
            ring.append(bm.verts.new(w2b(*pt)))
        rings.append(ring)

        # Stratified sandstone color banding by height
        band = int((y_pos + seed * 3.0) / 7.0) % 3
        ring_mats.append(
            [m["Mat_Redrock_Deep"], m["Mat_Redrock_Warm"], m["Mat_Sandstone_Ochre"]][band]
        )

    for i in range(steps):
        r0, r1 = rings[i], rings[i + 1]
        mat_i = ring_mats[i]
        for s in range(segs):
            ns = (s + 1) % segs
            f = bm.faces.new([r0[s], r0[ns], r1[ns], r1[s]])
            f.material_index = mat_i
            f.smooth = True
    bm.faces.new(list(reversed(rings[0]))).material_index = m["Mat_Redrock_Deep"]
    bm.faces.new(rings[-1]).material_index = m["Mat_Redrock_Deep"]

    return (cx, spring_y + arch_rise * 0.55, cz)


def add_monument_hoodoo(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    cx: float,
    cz: float,
    base_r: float,
    height: float,
    seed: int,
) -> None:
    """Stratified Monument Valley rock hoodoo / eroded sandstone butte."""
    gy = terrain_height(cx, cz)
    min_y = footprint_min_y(cx, cz, base_r * 0.9, base_r * 0.9)
    y0 = min_y - 3.0
    total_h = height + (gy - y0)

    # Profile tiers: wide talus base -> pinched eroded neck -> overhanging sandstone cap!
    profile = [
        (0.00, 1.15, m["Mat_Redrock_Deep"]),
        (0.24, 0.85, m["Mat_Redrock_Warm"]),
        (0.50, 0.52, m["Mat_Sandstone_Ochre"]),
        (0.68, 0.44, m["Mat_Redrock_Warm"]),
        (0.82, 0.96, m["Mat_Sandstone_Ochre"]),
        (0.94, 1.04, m["Mat_Redrock_Deep"]),
        (1.00, 0.72, m["Mat_Sandstone_Cream"]),
    ]
    segs = 8
    rings = []
    for t_i, (frac, r_mul, _) in enumerate(profile):
        y_ring = y0 + total_h * frac
        r_now = base_r * r_mul
        ring = []
        for s in range(segs):
            ang = (2.0 * math.pi * s) / segs + seed * 0.41
            jit = 1.0 + 0.16 * math.sin(s * 2.0 + t_i * 1.1 + seed)
            ring.append(bm.verts.new(w2b(cx + math.cos(ang) * r_now * jit, y_ring, cz + math.sin(ang) * r_now * jit)))
        rings.append(ring)

    for i in range(len(rings) - 1):
        mat_i = profile[i][2]
        r0, r1 = rings[i], rings[i + 1]
        for s in range(segs):
            ns = (s + 1) % segs
            f = bm.faces.new([r0[s], r0[ns], r1[ns], r1[s]])
            f.material_index = mat_i
            f.smooth = True
    bm.faces.new(rings[-1]).material_index = m["Mat_Sandstone_Cream"]


def build_arches_and_hoodoos(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> list[dict[str, Any]]:
    bm = bmesh.new()

    # 3 Colossal Fly-Through Redrock Sandstone Arches
    arch_specs = [
        (
            "western_arch_canyon_gateway",
            "Canyon Gateway Sandstone Arch",
            (-388.0, 276.0),
            (0.71, 0.71),
            21.0,
            30.0,
            6.0,
            3.2,
            1,
        ),
        (
            "western_arch_skyjump_corona",
            "Sky-Jump Corona Sandstone Arch",
            (-444.0, 376.0),
            (0.57, 0.82),
            23.0,
            38.0,
            6.8,
            3.5,
            2,
        ),
        (
            "western_arch_twin_mesa_saddle",
            "Twin-Mesa Saddle Sandstone Arch",
            (-518.0, 296.0),
            (0.92, 0.39),
            24.0,
            36.0,
            7.0,
            3.6,
            3,
        ),
    ]
    arch_landmarks: list[dict[str, Any]] = []
    for aid, aname, c_xz, s_dir, hspan, rise, bt, ct, sd in arch_specs:
        pos = add_sandstone_arch(bm, m, c_xz, s_dir, hspan, rise, bt, ct, seed=sd)
        arch_landmarks.append({
            "id": aid,
            "name": aname,
            "position": round3(pos),
            "radius": round(hspan + 6.0, 1),
        })

    # 9 Iconic Monument Valley Rock Hoodoos & Spires framing canyon skies
    hoodoos = [
        (-428.0, 244.0, 7.5, 28.0, 11),
        (-468.0, 212.0, 8.8, 34.0, 12),
        (-592.0, 250.0, 9.5, 32.0, 13),
        (-592.0, 386.0, 9.2, 26.0, 14),
        (-564.0, 488.0, 8.6, 28.0, 15),
        (-448.0, 504.0, 8.4, 30.0, 16),
        (-286.0, 486.0, 7.4, 24.0, 17),
        (-242.0, 388.0, 6.8, 22.0, 18),
        (-340.0, 192.0, 6.2, 20.0, 19),
    ]
    for hx, hz, br, hh, sd in hoodoos:
        add_monument_hoodoo(bm, m, hx, hz, br, hh, sd)

    finalize_mesh_obj("Western_Redrock_Arches_And_Hoodoos", bm, mats, parent=root)
    return arch_landmarks


# ---------------------------------------------------------------------------
# 4. Monumental Curved Timber Railroad Trestle Viaduct around (-415, 355)
# ---------------------------------------------------------------------------


TRESTLE_CONTROL_PTS: list[tuple[float, float, float]] = [
    (-466.0, 69.2, 326.0),
    (-442.0, 68.6, 338.0),
    (-415.0, 67.8, 355.0),
    (-392.0, 65.5, 386.0),
    (-374.0, 61.8, 426.0),
    (-358.0, 57.6, 466.0),
    (-336.0, 53.8, 498.0),
]


def build_railroad_trestle(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> list[tuple[float, float, float]]:
    """Curved multi-story X-braced timber railroad trestle spanning the canyon gulch."""
    bm = bmesh.new()
    # Continuous curved plank deck + swept guard timbers + swept twin steel rails
    deck_pts = sample_spline(TRESTLE_CONTROL_PTS, subdivs=3)
    half_w = 3.8
    deck_thick = 0.85

    prev_l = prev_r = prev_bl = prev_br = None
    for i, p in enumerate(deck_pts):
        if i == 0:
            tang = v3_norm(v3_sub(deck_pts[1], deck_pts[0]))
        elif i == len(deck_pts) - 1:
            tang = v3_norm(v3_sub(deck_pts[-1], deck_pts[-2]))
        else:
            tang = v3_norm(v3_sub(deck_pts[i + 1], deck_pts[i - 1]))
        horiz = v3_norm((tang[0], 0.0, tang[2]))
        right = (-horiz[2], 0.0, horiz[0])

        pl = (p[0] - right[0] * half_w, p[1], p[2] - right[2] * half_w)
        pr = (p[0] + right[0] * half_w, p[1], p[2] + right[2] * half_w)
        pbl = (pl[0], pl[1] - deck_thick, pl[2])
        pbr = (pr[0], pr[1] - deck_thick, pr[2])

        if prev_l is not None:
            add_quad(bm, prev_l, prev_r, pr, pl, m["Mat_Timber_Plank"])
            add_quad(bm, pbl, pbr, prev_br, prev_bl, m["Mat_Timber_Dark"])
            add_quad(bm, prev_bl, prev_l, pl, pbl, m["Mat_Timber_Redwood"])
            add_quad(bm, prev_r, prev_br, pbr, pr, m["Mat_Timber_Redwood"])

        prev_l, prev_r, prev_bl, prev_br = pl, pr, pbl, pbr

    # Continuous swept guard timbers & steel rails along viaduct deck
    for side in (-1.0, 1.0):
        add_swept_rect_strip(bm, deck_pts, 0.45, 0.55, m["Mat_Timber_Dark"], offset_right=side * (half_w - 0.32), offset_y=0.32)
        add_swept_rect_strip(bm, deck_pts, 0.22, 0.20, m["Mat_Steel_Rail"], offset_right=side * 1.35, offset_y=0.14)

    # Stone masonry abutments at both ends anchored deeply into terrain
    for end_idx in (0, len(deck_pts) - 1):
        ep = deck_pts[end_idx]
        t_dir = v3_norm(v3_sub(deck_pts[1], deck_pts[0])) if end_idx == 0 else v3_norm(v3_sub(deck_pts[-1], deck_pts[-2]))
        eyaw = math.atan2(t_dir[0], t_dir[2])
        min_ey = footprint_min_y(ep[0], ep[2], 5.0, 5.0, eyaw)
        ah = max(5.0, (ep[1] - 0.2) - (min_ey - 3.5))
        add_box_bottom(bm, (ep[0], ep[1] - 0.2 - ah, ep[2]), (9.4, ah, 7.0), m["Mat_Stone_Masonry"], eyaw)

    # Towering Multi-Story X-Braced Timber Trestle Bents every 2nd sample
    bent_indices = list(range(2, len(deck_pts) - 1, 2))
    prev_bent_tops: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    prev_bent_mids: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None

    for bi in bent_indices:
        p = deck_pts[bi]
        tang = v3_norm(v3_sub(deck_pts[min(len(deck_pts) - 1, bi + 1)], deck_pts[max(0, bi - 1)]))
        horiz = v3_norm((tang[0], 0.0, tang[2]))
        right = (-horiz[2], 0.0, horiz[0])

        ty_c = terrain_height(p[0], p[2])
        clear_h = p[1] - deck_thick - ty_c
        if clear_h < 2.2:
            prev_bent_tops = None
            prev_bent_mids = None
            continue

        # Battered (splayed outward) timber legs from deck down to terrain - 2.5m
        top_splay = 3.1
        bot_splay = 3.1 + clear_h * 0.16
        pl_top = (p[0] - right[0] * top_splay, p[1] - deck_thick, p[2] - right[2] * top_splay)
        pr_top = (p[0] + right[0] * top_splay, p[1] - deck_thick, p[2] + right[2] * top_splay)
        pl_x, pl_z = p[0] - right[0] * bot_splay, p[2] - right[2] * bot_splay
        pr_x, pr_z = p[0] + right[0] * bot_splay, p[2] + right[2] * bot_splay
        pl_bot = (pl_x, terrain_height(pl_x, pl_z) - 2.6, pl_z)
        pr_bot = (pr_x, terrain_height(pr_x, pr_z) - 2.6, pr_z)

        # Heavy cap beam & 2 outer battered timber legs + 2 inner vertical posts
        add_beam(bm, pl_top, pr_top, 0.72, 0.78, m["Mat_Timber_Dark"])
        add_beam(bm, pl_bot, pl_top, 0.62, 0.62, m["Mat_Timber_Dark"])
        add_beam(bm, pr_bot, pr_top, 0.62, 0.62, m["Mat_Timber_Dark"])

        # Inner posts
        for side in (-1.2, 1.2):
            ix, iz = p[0] + right[0] * side, p[2] + right[2] * side
            add_beam(bm, (ix, terrain_height(ix, iz) - 2.4, iz), (ix, p[1] - deck_thick, iz), 0.48, 0.48, m["Mat_Timber_Sunlit"])

        # Multi-story horizontal ledgers & X-bracing
        tiers = max(1, min(3, int(clear_h / 7.5) + 1))
        for t in range(tiers):
            f0 = t / tiers
            f1 = (t + 1) / tiers
            l0 = tuple(pl_top[k] + (pl_bot[k] - pl_top[k]) * f0 for k in range(3))
            r0 = tuple(pr_top[k] + (pr_bot[k] - pr_top[k]) * f0 for k in range(3))
            l1 = tuple(pl_top[k] + (pl_bot[k] - pl_top[k]) * f1 for k in range(3))
            r1 = tuple(pr_top[k] + (pr_bot[k] - pr_top[k]) * f1 for k in range(3))
            if t > 0:
                add_beam(bm, l0, r0, 0.42, 0.42, m["Mat_Timber_Sunlit"])
            add_beam(bm, l0, r1, 0.30, 0.30, m["Mat_Timber_Sunlit"])
            add_beam(bm, r0, l1, 0.30, 0.30, m["Mat_Timber_Sunlit"])

        # Longitudinal strut connecting consecutive tall bents for authentic railroad trestle look
        mid_l = tuple(0.5 * (pl_top[k] + pl_bot[k]) for k in range(3))
        mid_r = tuple(0.5 * (pr_top[k] + pr_bot[k]) for k in range(3))
        if prev_bent_mids is not None and prev_bent_tops is not None:
            add_beam(bm, prev_bent_mids[0], mid_l, 0.34, 0.34, m["Mat_Timber_Dark"])
            add_beam(bm, prev_bent_mids[1], mid_r, 0.34, 0.34, m["Mat_Timber_Dark"])
        prev_bent_tops = (pl_top, pr_top)
        prev_bent_mids = (mid_l, mid_r)

    finalize_mesh_obj("Western_Railroad_Trestle_Viaduct", bm, mats, parent=root)
    return deck_pts


# ---------------------------------------------------------------------------
# 5. Gold Mine Tunnel + Breakable Cracked-Timber Secret Mine Wall
# ---------------------------------------------------------------------------


def build_gold_mine_and_secret_wall(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Timber-framed Gold Mine Tunnel cut into the redrock cliff + breakable secret mine wall."""
    # Cliff at (-390, 343) rises steeply toward WSW (-0.894, +0.447); front faces ENE (+0.894, -0.447)
    mx, mz = -390.0, 343.0
    my = 11.4  # clean terraced floor height matching front bench (-384, 340, y=10.8)
    # Local +Z points OUTWARD toward ENE (+0.894, -0.447)
    yaw = math.atan2(0.894, -0.447)
    o = (mx, my, mz)

    bm = bmesh.new()

    # 1. Level timber ore-yard deck apron extending out in front (+Z) of the mine portal
    min_apron_y = footprint_min_y(*local_to_world(o, yaw, 0.0, 0.0, 5.5)[::2], 6.5, 5.0, yaw)
    apron_h = max(2.4, my - (min_apron_y - 2.0))
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, -apron_h, 5.5), (12.6, apron_h, 9.6), m["Mat_Stone_Masonry"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, -0.2, 5.5), (12.8, 0.35, 9.8), m["Mat_Timber_Plank"], yaw)

    # 2. Recessed dark mine tunnel enclosure carved back into the steep redrock hillside (-Z)
    tunnel_w = 6.6
    tunnel_h = 5.4
    tunnel_depth = 13.5
    # Floor, ceiling, side walls, and dark back chamber
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, -0.4, -tunnel_depth * 0.5 + 1.0), (tunnel_w + 1.4, 0.55, tunnel_depth), m["Mat_Stone_Masonry"], yaw)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, tunnel_h, -tunnel_depth * 0.5 + 1.0), (tunnel_w + 2.2, 1.8, tunnel_depth + 1.0), m["Mat_Redrock_Deep"], yaw)
    for side in (-1.0, 1.0):
        add_box_bottom(
            bm,
            local_to_world(o, yaw, side * (tunnel_w * 0.5 + 0.65), -0.4, -tunnel_depth * 0.5 + 1.0),
            (1.3, tunnel_h + 1.2, tunnel_depth + 0.5),
            m["Mat_Mine_Dark"],
            yaw,
        )
    # Back secret gold vault wall behind the breakable timber barrier (glowing gold veins!)
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, -0.4, -tunnel_depth + 1.2), (tunnel_w + 1.2, tunnel_h + 0.8, 1.2), m["Mat_Mine_Dark"], yaw)
    for gx, gy_off, gz_off in ((-1.8, 2.2, -11.4), (1.4, 3.1, -11.4), (0.0, 1.5, -11.4), (-2.6, 2.5, -9.2), (2.5, 2.8, -9.4)):
        add_box(bm, local_to_world(o, yaw, gx, gy_off, gz_off), (0.9, 0.7, 0.7), m["Mat_Gold_Glow"], yaw + 0.4)

    # 3. 5 Heavy Timber Portal Square-Set Bents framing entrance & interior
    for bz in (1.2, -1.6, -4.4, -7.2, -10.0):
        for side in (-1.0, 1.0):
            add_box_bottom(bm, local_to_world(o, yaw, side * (tunnel_w * 0.5 - 0.1), 0.0, bz), (0.68, tunnel_h, 0.68), m["Mat_Timber_Dark"], yaw)
            # Corner knee brace
            add_beam(
                bm,
                local_to_world(o, yaw, side * (tunnel_w * 0.5 - 0.1), tunnel_h - 1.5, bz),
                local_to_world(o, yaw, side * (tunnel_w * 0.5 - 1.6), tunnel_h - 0.1, bz),
                0.36,
                0.36,
                m["Mat_Timber_Sunlit"],
            )
        add_box_bottom(bm, local_to_world(o, yaw, 0.0, tunnel_h - 0.35, bz), (tunnel_w + 1.2, 0.72, 0.76), m["Mat_Timber_Dark"], yaw)

    # Mine overhead timber sign board + twin hanging warm lanterns
    add_box_bottom(bm, local_to_world(o, yaw, 0.0, tunnel_h + 0.4, 1.45), (7.6, 1.65, 0.45), m["Mat_Timber_Plank"], yaw)
    add_box(bm, local_to_world(o, yaw, 0.0, tunnel_h + 1.22, 1.72), (5.2, 0.55, 0.18), m["Mat_Gold_Glow"], yaw)
    for side in (-1.0, 1.0):
        add_box(bm, local_to_world(o, yaw, side * 3.55, 3.8, 1.65), (0.55, 0.85, 0.55), m["Mat_Window_Amber"], yaw)

    # Ore cart tracks emerging from mine onto apron + vintage gold-filled Mine Cart!
    for side in (-0.85, 0.85):
        add_beam(
            bm,
            local_to_world(o, yaw, side, 0.22, -7.5),
            local_to_world(o, yaw, side, 0.22, 9.8),
            0.18,
            0.16,
            m["Mat_Steel_Rail"],
        )
    # Stylized Ore Cart on front apron
    cart_o = local_to_world(o, yaw, 0.0, 0.32, 6.2)
    add_box_bottom(bm, cart_o, (2.2, 1.35, 3.0), m["Mat_Iron_Dark"], yaw)
    add_box(bm, local_to_world(o, yaw, 0.0, 1.82, 6.2), (1.7, 0.75, 2.3), m["Mat_Gold_Glow"], yaw)
    for wx in (-1.0, 1.0):
        for wz in (-0.95, 0.95):
            add_box(bm, local_to_world(o, yaw, wx, 0.52, 6.2 + wz), (0.28, 0.65, 0.65), m["Mat_Brass_Gold"], yaw)

    finalize_mesh_obj("Western_Gold_Mine_Tunnel", bm, mats, parent=root)

    # 4. Separate Named Breakable Cracked-Timber Secret Mine Wall sealing the inner gold vault!
    wall_world = local_to_world(o, yaw, 0.0, 0.15, -6.2)
    bm_wall = bmesh.new()
    # Local coords centered at wall_world so destruction FX / physics spawn cleanly
    # Horizontal cracked timber planks with glowing amber fissure seams peeking through!
    for idx_p in range(5):
        py = 0.55 + idx_p * 1.02
        tilt = 0.04 if idx_p % 2 == 0 else -0.04
        add_box(bm_wall, (0.0, py, 0.0), (5.8, 0.86, 0.45), m["Mat_Timber_Redwood"], yaw + tilt)
        if idx_p < 4:
            add_box(bm_wall, (0.0, py + 0.50, 0.08), (4.8, 0.14, 0.36), m["Mat_Secret_Crack"], yaw)
    # Diagonal crisscrossed X-brace timbers & glowing crack core
    add_beam(
        bm_wall,
        rot_y((-2.6, 0.4, 0.28), yaw),
        rot_y((2.6, 4.8, 0.28), yaw),
        0.48,
        0.30,
        m["Mat_Timber_Dark"],
    )
    add_beam(
        bm_wall,
        rot_y((2.6, 0.4, 0.28), yaw),
        rot_y((-2.6, 4.8, 0.28), yaw),
        0.48,
        0.30,
        m["Mat_Timber_Dark"],
    )
    add_box(bm_wall, rot_y((0.0, 2.6, 0.35), yaw), (1.4, 1.4, 0.25), m["Mat_Secret_Crack"], yaw + 0.35)
    finalize_mesh_obj(
        "Destructible_Western_SecretMineWall",
        bm_wall,
        mats,
        parent=root,
        location_gltf=wall_world,
    )

    # 3 Bonus Breakable Frontier Props (Ore Crates / Supply Barrels / Cracked Boulder Cache)
    extra_destructibles: list[dict[str, Any]] = [
        {
            "id": "western_secret_mine_wall",
            "node": "Destructible_Western_SecretMineWall",
            "kind": "cracked_timber_wall",
            "position": round3((wall_world[0], wall_world[1] + 2.5, wall_world[2])),
            "size": [6.0, 5.2, 0.9],
            "yaw_deg": round(math.degrees(yaw), 1),
            "hp": 45,
            "reward": "secret_gold_vault",
        }
    ]

    crate_spots = [
        ("western_mine_ore_crates", "Destructible_Western_OreCrates_01", -380.0, 336.0, "crate_cluster", 20),
        ("western_boomtown_barrels", "Destructible_Western_Barrels_01", -282.0, 286.0, "supply_barrels", 15),
        ("western_mesa_boulder_cache", "Destructible_Western_BoulderCache_01", -502.0, 418.0, "cracked_boulder", 35),
    ]
    for did, dnode, dx, dz, dkind, dhp in crate_spots:
        dy = terrain_height(dx, dz)
        bm_d = bmesh.new()
        if dkind == "crate_cluster":
            add_box_bottom(bm_d, (-0.7, 0.0, 0.0), (1.3, 1.3, 1.3), m["Mat_Timber_Plank"], 0.2)
            add_box_bottom(bm_d, (0.75, 0.0, 0.3), (1.2, 1.2, 1.2), m["Mat_Timber_Sunlit"], -0.3)
            add_box_bottom(bm_d, (0.0, 1.25, 0.1), (1.15, 1.15, 1.15), m["Mat_Secret_Crack"], 0.5)
        elif dkind == "supply_barrels":
            for bx, bz in ((-0.65, 0.0), (0.65, 0.15), (0.0, -0.75)):
                add_cylinder(bm_d, (bx, 0.0, bz), 0.55, 0.52, 1.45, 8, m["Mat_Timber_Redwood"])
                add_cylinder(bm_d, (bx, 0.55, bz), 0.58, 0.58, 0.18, 8, m["Mat_Iron_Dark"], cap_bottom=False, cap_top=False)
        else:
            add_cylinder(bm_d, (0.0, -0.3, 0.0), 2.1, 1.5, 2.2, 7, m["Mat_Redrock_Warm"])
            add_box(bm_d, (0.0, 1.1, 0.0), (2.4, 0.35, 2.4), m["Mat_Secret_Crack"], 0.4)
        finalize_mesh_obj(dnode, bm_d, mats, parent=root, location_gltf=(dx, dy, dz))
        extra_destructibles.append({
            "id": did,
            "node": dnode,
            "kind": dkind,
            "position": round3((dx, dy + 1.0, dz)),
            "size": [3.2, 2.4, 3.2],
            "yaw_deg": 0.0,
            "hp": dhp,
            "reward": "stat_patch_burst",
        })

    mine_landmark = {
        "id": "western_gold_mine",
        "name": "Redrock Gold Mine & Secret Vault",
        "position": round3((mx, my + 2.5, mz)),
        "radius": 18.0,
    }
    return mine_landmark, extra_destructibles


# ---------------------------------------------------------------------------
# 6. 110 m Mesa Sky-Jump Takeoff Cliff at (-520, +430)
# ---------------------------------------------------------------------------


def build_mesa_sky_jump(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Monumental 110 m Mesa Sky-Jump runway & cantilevered ski-jump cliff at (-520, 430)."""
    # Runway starts around (-532, 439) and accelerates NE (+0.82, -0.57) right over (-520, 430)
    # launching off a cantilevered cliff ramp peaking at y ~ 112.5 m aimed through Arch 2!
    yaw = math.atan2(0.82, -0.57)  # ~124.8 deg; local +Z points NE (+0.82, -0.57)
    start_x, start_z = -520.0, 430.0
    base_y = terrain_height(start_x, start_z)  # ~105.1 m
    o = (start_x, base_y, start_z)

    bm = bmesh.new()

    # 1. Flat timber launch runway spanning local z = -18..+22 m across (-520, 430)
    runway_w = 13.5
    runway_len = 40.0
    r_mid = local_to_world(o, yaw, 0.0, 0.35, 2.0)
    min_ry = footprint_min_y(r_mid[0], r_mid[2], runway_w * 0.5, runway_len * 0.5, yaw)
    crib_h = max(2.2, (base_y + 0.35) - (min_ry - 2.0))
    add_box_bottom(bm, (r_mid[0], base_y + 0.35 - crib_h, r_mid[2]), (runway_w - 0.6, crib_h, runway_len), m["Mat_Timber_Dark"], yaw)
    add_box_bottom(bm, (r_mid[0], base_y + 0.35, r_mid[2]), (runway_w, 0.55, runway_len), m["Mat_Timber_Plank"], yaw)

    # Glowing sky-jump runway center chevrons & side safety timber rails
    for cz_l in (-12.0, -4.0, 4.0, 12.0, 19.0):
        add_box_bottom(bm, local_to_world(o, yaw, 0.0, 0.92, cz_l), (4.8, 0.14, 2.2), m["Mat_Boost_Cyan"], yaw)
    for side in (-1.0, 1.0):
        add_beam(
            bm,
            local_to_world(o, yaw, side * (runway_w * 0.48), 1.75, -17.5),
            local_to_world(o, yaw, side * (runway_w * 0.48), 1.75, 21.5),
            0.42,
            0.42,
            m["Mat_Timber_Redwood"],
        )
        for pz_l in (-16.0, -6.0, 4.0, 14.0, 21.0):
            add_box_bottom(bm, local_to_world(o, yaw, side * (runway_w * 0.48), 0.85, pz_l), (0.45, 1.25, 0.45), m["Mat_Timber_Dark"], yaw)

    # 2. Cantilevered 110 m+ Ski-Jump Takeoff Ramp extending from z = +22 to +46 m out over the cliff!
    ramp_len = 24.0
    ramp_rise = 7.2  # base_y (~105.1) + 0.85 + 7.2 = 113.15 m peak lip!
    ramp_base = local_to_world(o, yaw, 0.0, 0.82, 22.0 + ramp_len * 0.5)
    add_wedge_ramp(
        bm,
        ramp_base,
        width=13.2,
        height=ramp_rise,
        length=ramp_len,
        yaw=yaw,
        body_mat=m["Mat_Timber_Redwood"],
        deck_mat=m["Mat_Ramp_Deck"],
        sink=2.4,
    )
    # Glowing boost takeoff lip bar at 113 m!
    lip_pos = local_to_world(o, yaw, 0.0, 0.82 + ramp_rise + 0.08, 22.0 + ramp_len - 1.0)
    add_box(bm, lip_pos, (12.8, 0.35, 1.8), m["Mat_Gold_Glow"], yaw)

    # Heavy diagonal steel/timber cantilever struts anchoring ramp down into cliff face
    for side in (-5.4, 0.0, 5.4):
        p_lip_under = local_to_world(o, yaw, side, 0.82 + ramp_rise - 1.2, 22.0 + ramp_len - 2.0)
        p_cliff_xz = local_to_world(o, yaw, side, 0.0, 26.0)
        p_cliff_y = terrain_height(p_cliff_xz[0], p_cliff_xz[2]) - 3.0
        add_beam(bm, (p_cliff_xz[0], p_cliff_y, p_cliff_xz[2]), p_lip_under, 0.72, 0.72, m["Mat_Iron_Dark"])
        p_lip_drop = local_to_world(o, yaw, side, 0.0, 22.0 + ramp_len - 2.5)
        add_beam(bm, (p_lip_drop[0], terrain_height(p_lip_drop[0], p_lip_drop[2]) - 3.0, p_lip_drop[2]), p_lip_under, 0.65, 0.65, m["Mat_Timber_Dark"])

    # Twin Tall Frontier Beacon Towers flanking the takeoff lip
    for side in (-7.4, 7.4):
        bp = local_to_world(o, yaw, side, 0.85, 22.0 + ramp_len - 3.5)
        b_ground = terrain_height(bp[0], bp[2]) - 2.0
        add_cylinder(bm, (bp[0], b_ground, bp[2]), 0.42, 0.24, (bp[1] - b_ground) + 12.5, 6, m["Mat_Timber_Dark"])
        add_box(bm, (bp[0], bp[1] + 10.8, bp[2]), (0.2, 2.4, 3.8), m["Mat_Saloon_Crimson"], yaw)
        add_box(bm, (bp[0], bp[1] + 12.6, bp[2]), (1.1, 1.1, 1.1), m["Mat_Gold_Glow"], yaw)

    finalize_mesh_obj("Western_Mesa_SkyJump_Cliff", bm, mats, parent=root)

    ramp_manifest = {
        "id": "western_mesa_skyjump_takeoff",
        "node": "Western_Mesa_SkyJump_Cliff",
        "position": round3((ramp_base[0], ramp_base[1] + ramp_rise * 0.5, ramp_base[2])),
        "size": [13.2, ramp_rise, ramp_len],
        "yaw_deg": round(math.degrees(yaw), 1),
        "launch_velocity": 36.0,
    }
    landmark = {
        "id": "western_mesa_sky_jump",
        "name": "110m Redrock Mesa Sky-Jump Takeoff Cliff",
        "position": round3((-520.0, base_y + 5.0, 430.0)),
        "radius": 42.0,
    }
    return ramp_manifest, landmark


# ---------------------------------------------------------------------------
# 7. Western Star Launch Cannons
# ---------------------------------------------------------------------------


def build_star_cannons(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> list[dict[str, Any]]:
    """Build 2 iconic Western Star Launch Cannons (Canyon Ascent + Mesa Express)."""
    cannon_specs = [
        (
            "western_canyon_ascent_cannon",
            "Cannon_Western_CanyonAscent",
            (-364.0, 308.0),
            (-520.0, 112.0, 430.0),
            44.0,
            68.0,
        ),
        (
            "western_mesa_express_cannon",
            "Cannon_Western_MesaExpress",
            (-548.0, 212.0),
            (-160.0, 115.0, 40.0),
            34.0,
            82.0,
        ),
    ]
    out: list[dict[str, Any]] = []

    for cid, cnode, (cx, cz), target, pitch_deg, launch_speed in cannon_specs:
        gy = terrain_height(cx, cz)
        min_y = footprint_min_y(cx, cz, 4.5, 4.5)
        tx, ty, tz = target
        yaw = math.atan2(tx - cx, tz - cz)
        pitch = math.radians(pitch_deg)
        o = (cx, gy, cz)

        bm = bmesh.new()
        # Stone & timber gun platform sunk solidly into terrain
        plat_h = max(2.0, gy - (min_y - 2.0))
        add_cylinder(bm, (cx, gy - plat_h, cz), 5.2, 4.8, plat_h + 0.55, 10, m["Mat_Stone_Masonry"])
        add_cylinder(bm, (cx, gy + 0.52, cz), 4.6, 4.6, 0.22, 10, m["Mat_Timber_Plank"])

        # Heavy frontier wooden gun carriage + 2 spoked wheels
        add_box_bottom(bm, (cx, gy + 0.72, cz), (3.4, 2.2, 5.2), m["Mat_Timber_Redwood"], yaw)
        for side in (-2.05, 2.05):
            wc = local_to_world(o, yaw, side, 2.0, 0.2)
            add_beam(bm, local_to_world(o, yaw, side - 0.35, 2.0, 0.2), local_to_world(o, yaw, side + 0.35, 2.0, 0.2), 2.8, 2.8, m["Mat_Timber_Dark"])
            add_box(bm, wc, (0.85, 1.1, 1.1), m["Mat_Brass_Gold"], yaw)

        # Tilted colossal brass-banded iron cannon barrel
        breech = local_to_world(o, yaw, 0.0, 2.8, -1.6)
        b_dir = (
            math.sin(yaw) * math.cos(pitch),
            math.sin(pitch),
            math.cos(yaw) * math.cos(pitch),
        )
        barrel_len = 8.4
        barrel_pts = [
            v3_add(breech, v3_scale(b_dir, barrel_len * f))
            for f in (0.0, 0.15, 0.45, 0.78, 0.94, 1.0)
        ]
        barrel_rads = [1.55, 1.72, 1.48, 1.32, 1.62, 1.45]
        add_tube_along_points(bm, barrel_pts, barrel_rads, 10, m["Mat_Iron_Dark"])

        # Glowing golden star collar & brass reinforcement bands
        for bf, rad in ((0.22, 1.74), (0.62, 1.46), (0.94, 1.72)):
            p0 = v3_add(breech, v3_scale(b_dir, barrel_len * (bf - 0.03)))
            p1 = v3_add(breech, v3_scale(b_dir, barrel_len * (bf + 0.03)))
            mat_b = m["Mat_Gold_Glow"] if bf > 0.8 else m["Mat_Brass_Gold"]
            add_tube_along_points(bm, [p0, p1], [rad, rad], 10, mat_b, cap_ends=False)

        muzzle = barrel_pts[-1]
        # Glowing cyan launch vortex ring inside muzzle
        add_tube_along_points(
            bm,
            [v3_add(muzzle, v3_scale(b_dir, -0.35)), v3_add(muzzle, v3_scale(b_dir, 0.15))],
            [1.15, 1.15],
            10,
            m["Mat_Boost_Cyan"],
        )

        finalize_mesh_obj(cnode, bm, mats, parent=root)
        out.append({
            "id": cid,
            "node": cnode,
            "position": round3((cx, gy + 2.8, cz)),
            "muzzle_position": round3(muzzle),
            "target": round3(target),
            "yaw_deg": round(math.degrees(yaw), 1),
            "pitch_deg": pitch_deg,
            "launch_speed": launch_speed,
        })

    return out


# ---------------------------------------------------------------------------
# 8. 3 Long Roller-Coaster Mine-Cart Grind Rails (Rail_MegaWestern_01..03)
# ---------------------------------------------------------------------------


def build_mine_cart_rails(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> list[dict[str, Any]]:
    """Build 3 thrilling roller-coaster mine-cart grind rails (Rail_MegaWestern_01..03)."""
    def g_off(x: float, z: float, h: float) -> tuple[float, float, float]:
        return (x, round(terrain_height(x, z) + h, 2), z)

    # Rail 1: Trestle Canyon Coaster Rail (260 m+)
    # Starts from Gold Mine / Boomtown rim -> swoops up onto the entire Curved Trestle Viaduct -> dives down Mesa 3!
    r1_ctrl = [
        g_off(-362.0, 326.0, 6.5),
        g_off(-392.0, 326.0, 14.0),
        g_off(-434.0, 318.0, 22.0),
        (-466.0, 71.2, 326.0),
        (-442.0, 70.6, 338.0),
        (-415.0, 69.8, 355.0),
        (-392.0, 67.5, 386.0),
        (-374.0, 63.8, 426.0),
        (-358.0, 59.6, 466.0),
        (-336.0, 55.8, 498.0),
        g_off(-302.0, 522.0, 6.5),
        g_off(-266.0, 496.0, 5.5),
    ]

    # Rail 2: Mesa Summit Spiral Roller-Coaster Rail (280 m+)
    # Launches off Mesa 2 -> swoops through Twin-Mesa Saddle Arch -> climbs Mesa 1 rim -> circles onto 110 m Sky-Jump!
    r2_ctrl = [
        g_off(-546.0, 224.0, 4.5),
        g_off(-534.0, 258.0, 8.0),
        g_off(-518.0, 296.0, 12.5),
        g_off(-506.0, 334.0, 14.0),
        g_off(-542.0, 368.0, 9.5),
        g_off(-572.0, 408.0, 7.0),
        g_off(-560.0, 456.0, 6.5),
        g_off(-524.0, 440.0, 4.0),
    ]

    # Rail 3: Boomtown Express Frontier Coaster (250 m+)
    # Sweeps from Roundhouse / Water Tower -> zooms through Canyon Gateway Arch -> banks past Windmill 2 & Hotel -> arches over Main Street!
    r3_ctrl = [
        g_off(-340.0, 324.0, 8.5),
        g_off(-364.0, 304.0, 12.0),
        g_off(-388.0, 276.0, 15.5),
        g_off(-378.0, 232.0, 11.0),
        g_off(-342.0, 214.0, 9.5),
        g_off(-296.0, 220.0, 11.5),
        g_off(-262.0, 246.0, 12.5),
        g_off(-248.0, 286.0, 9.0),
        g_off(-268.0, 334.0, 7.0),
        g_off(-304.0, 344.0, 5.5),
    ]

    rail_defs = [
        ("western_trestle_coaster_rail", "Rail_MegaWestern_01", r1_ctrl, (3, 9)),
        ("western_mesa_spiral_rail", "Rail_MegaWestern_02", r2_ctrl, (-1, -1)),
        ("western_boomtown_express_rail", "Rail_MegaWestern_03", r3_ctrl, (-1, -1)),
    ]

    manifest_rails: list[dict[str, Any]] = []
    for rid, rnode, ctrl, skip_stanchion_ctrl_range in rail_defs:
        bm = bmesh.new()
        subdivs = 3
        pts = sample_spline(ctrl, subdivs=subdivs)
        n_pts = len(pts)

        # Continuous swept twin bright steel grind rails + center golden guide rail
        add_swept_rect_strip(bm, pts, 0.22, 0.24, m["Mat_Steel_Rail"], offset_right=-0.58)
        add_swept_rect_strip(bm, pts, 0.22, 0.24, m["Mat_Steel_Rail"], offset_right=0.58)
        add_swept_rect_strip(bm, pts, 0.30, 0.16, m["Mat_Gold_Glow"], offset_y=-0.14)

        # Periodic wooden sleeper ties + grounded timber support stanchions
        for i in range(0, n_pts - 1, 2):
            p0, p1 = pts[i], pts[i + 1]
            tang = v3_norm(v3_sub(p1, p0))
            horiz = v3_norm((tang[0], 0.0, tang[2]))
            right = (-horiz[2], 0.0, horiz[0])
            tl = (p0[0] - right[0] * 0.92, p0[1] - 0.18, p0[2] - right[2] * 0.92)
            tr = (p0[0] + right[0] * 0.92, p0[1] - 0.18, p0[2] + right[2] * 0.92)
            add_beam(bm, tl, tr, 0.26, 0.20, m["Mat_Timber_Dark"])

            ctrl_i = i / subdivs
            on_trestle = skip_stanchion_ctrl_range[0] <= ctrl_i <= skip_stanchion_ctrl_range[1]
            if i % 4 == 0 and not on_trestle:
                ty = terrain_height(p0[0], p0[2])
                if p0[1] - ty > 1.2:
                    add_beam(bm, (p0[0], ty - 2.0, p0[2]), (p0[0], p0[1] - 0.22, p0[2]), 0.44, 0.44, m["Mat_Timber_Dark"])

        finalize_mesh_obj(rnode, bm, mats, parent=root)
        manifest_pts = [round3(pts[i]) for i in range(0, n_pts, 2)]
        if manifest_pts[-1] != round3(pts[-1]):
            manifest_pts.append(round3(pts[-1]))
        manifest_rails.append({
            "id": rid,
            "node": rnode,
            "points": manifest_pts,
        })

    return manifest_rails


# ---------------------------------------------------------------------------
# 9. 45 Ribbed Saguaro Cacti planted onto terrain_height(x, z)
# ---------------------------------------------------------------------------


def add_saguaro_cactus(
    bm: bmesh.types.BMesh,
    m: dict[str, int],
    cx: float,
    cz: float,
    height: float,
    yaw: float,
    num_arms: int,
) -> None:
    """Low-poly 8-ribbed Saguaro cactus with curving asymmetrical arms & desert blossom crown."""
    gy = terrain_height(cx, cz)
    base_y = gy - 0.55
    trunk_r = 0.44 + height * 0.025
    # Ribbed columnar main stem (8 verts -> crisp 8-flute star silhouette, smooth-shaded)
    add_cylinder(
        bm,
        (cx, base_y, cz),
        trunk_r,
        trunk_r * 0.88,
        height + 0.55,
        8,
        m["Mat_Saguaro_Green"],
        cap_bottom=False,
        cap_top=True,
        rib_amp=0.14,
        smooth=True,
    )
    # Desert blossom crown cap
    add_cylinder(
        bm,
        (cx, gy + height, cz),
        trunk_r * 0.42,
        trunk_r * 0.14,
        0.38,
        6,
        m["Mat_Cactus_Blossom"],
        cap_bottom=False,
        cap_top=True,
        smooth=True,
    )

    # 1 or 2 curving iconic saguaro arms
    arm_configs = [
        (0.0, 0.44, 0.38, 1.35),
        (math.pi * 0.92, 0.56, 0.32, 1.15),
    ]
    for a_i in range(num_arms):
        ang_off, h_frac, arm_h_frac, reach = arm_configs[a_i]
        ang = yaw + ang_off
        ca, sa = math.cos(ang), math.sin(ang)
        ay = gy + height * h_frac
        arm_top = ay + height * arm_h_frac
        arm_r = trunk_r * 0.68
        pts = [
            (cx + ca * (trunk_r * 0.50), ay, cz + sa * (trunk_r * 0.50)),
            (cx + ca * reach, ay + 0.25, cz + sa * reach),
            (cx + ca * (reach + 0.10), arm_top, cz + sa * (reach + 0.10)),
        ]
        add_tube_along_points(bm, pts, [arm_r, arm_r * 0.92, arm_r * 0.72], 6, m["Mat_Saguaro_Green"], rib_amp=0.10, smooth=True)


def build_45_saguaro_cacti(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
) -> int:
    """Deterministically scatter exactly 45 ribbed Saguaro cacti across Redrock Canyon & Frontier."""
    # Exclusion zones (cx, cz, clear_radius) so cacti never clip buildings, roundhouse, or sky-jump
    exclusions = [
        (ROUNDHOUSE_X, ROUNDHOUSE_Z, 30.0),  # Roundhouse Garage
        (-284.0, 264.0, 15.0),  # Saloon
        (-322.0, 240.0, 13.0),  # Hotel
        (-256.0, 286.0, 11.0),  # Sheriff
        (-268.0, 318.0, 12.0),  # Bank
        (-298.0, 330.0, 13.0),  # General Store
        (-246.0, 244.0, 12.0),  # Welcome Arch
        (-346.0, 334.0, 10.0),  # Water Tower
        (-262.0, 206.0, 8.0),   # Windmill 1
        (-384.0, 250.0, 8.0),   # Windmill 2
        (-390.0, 343.0, 16.0),  # Gold Mine
        (-520.0, 430.0, 26.0),  # Mesa 1 Sky-Jump runway
        (-486.0, 406.0, 22.0),  # Sky-Jump ramp
        (-364.0, 308.0, 9.0),   # Cannon 1
        (-548.0, 212.0, 10.0),  # Cannon 2
        (-388.0, 276.0, 14.0),  # Arch 1
        (-444.0, 376.0, 14.0),  # Arch 2
        (-518.0, 296.0, 14.0),  # Arch 3
    ]

    # Hand-curated scenic zones + golden-angle deterministic fill to hit EXACTLY 45 cacti
    candidates: list[tuple[float, float]] = [
        # Boomtown outskirts & Main Street borders
        (-228.0, 226.0), (-234.0, 264.0), (-226.0, 302.0), (-240.0, 342.0),
        (-266.0, 358.0), (-308.0, 366.0), (-366.0, 368.0), (-374.0, 214.0),
        (-336.0, 210.0), (-296.0, 198.0), (-248.0, 188.0), (-404.0, 222.0),
        (-418.0, 268.0), (-408.0, 302.0), (-356.0, 248.0),
        # Canyon floor, gulch benches & trestle flanks
        (-436.0, 308.0), (-462.0, 286.0), (-438.0, 354.0), (-406.0, 374.0),
        (-380.0, 396.0), (-352.0, 416.0), (-322.0, 412.0), (-294.0, 406.0),
        (-262.0, 424.0), (-336.0, 454.0), (-396.0, 452.0), (-426.0, 476.0),
        # Mesa 1 summit flanks & outer canyon rim
        (-564.0, 444.0), (-582.0, 412.0), (-558.0, 376.0), (-496.0, 466.0),
        (-534.0, 484.0), (-474.0, 456.0),
        # Mesa 2 summit & north canyon bench
        (-516.0, 192.0), (-578.0, 188.0), (-586.0, 224.0), (-532.0, 246.0),
        (-484.0, 244.0), (-488.0, 178.0),
        # Mesa 3 summit & south frontier overlooks
        (-284.0, 514.0), (-314.0, 542.0), (-268.0, 548.0), (-254.0, 480.0),
        (-356.0, 526.0), (-404.0, 516.0),
        # Extra fallbacks if any fail exclusion/coast check
        (-452.0, 194.0), (-318.0, 176.0), (-232.0, 452.0), (-464.0, 518.0),
    ]

    bm = bmesh.new()
    placed = 0
    for idx, (cx, cz) in enumerate(candidates):
        if placed >= 45:
            break
        r = math.hypot(cx, cz)
        cr = coast_radius(math.atan2(cz, cx))
        if r > cr - 28.0:
            continue
        gy = terrain_height(cx, cz)
        if gy < 2.5:
            continue
        if any(math.hypot(cx - ex, cz - ez) < er for ex, ez, er in exclusions):
            continue
        h = 4.6 + ((idx * 17) % 11) * 0.42  # 4.6 m .. 8.8 m varied heights
        yaw = (idx * 2.399963) % (2.0 * math.pi)
        arms = 2 if (idx % 3 != 0) else 1
        add_saguaro_cactus(bm, m, cx, cz, h, yaw, arms)
        placed += 1

    if placed != 45:
        raise RuntimeError(f"Expected 45 Saguaro cacti, placed {placed}")

    finalize_mesh_obj("Western_Saguaro_Cacti", bm, mats, parent=root)
    return placed


# ---------------------------------------------------------------------------
# 10. Boost Pads, Ramps, Switches, Updraft Visuals & Item Spawn Anchors
# ---------------------------------------------------------------------------


def build_gameplay_interactables(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
    skyjump_ramp: dict[str, Any],
) -> dict[str, Any]:
    """Build Boost Pads, Ramps, Switches, Updraft visual rings & Item Spawn pads/anchors."""
    # --- Boost Pads ---
    boost_specs = [
        ("western_welcome_boost", "BoostPad_Western_01", -254.0, 252.0, None, -135.0, 26.0),
        ("western_main_street_boost", "BoostPad_Western_02", -298.0, 290.0, None, -125.0, 25.0),
        ("western_roundhouse_exit_boost", "BoostPad_Western_03", -312.0, 284.0, None, 72.0, 25.0),
        ("western_gateway_canyon_boost", "BoostPad_Western_04", -388.0, 276.0, None, -140.0, 27.0),
        ("western_trestle_deck_boost", "BoostPad_Western_05", -415.0, 355.0, 67.85, 148.0, 28.0),
        ("western_mesa1_runway_boost", "BoostPad_Western_06", -524.0, 433.0, 106.05, 124.8, 32.0),
        ("western_mesa2_summit_boost", "BoostPad_Western_07", -554.0, 224.0, None, 170.0, 26.0),
        ("western_mesa3_ridge_boost", "BoostPad_Western_08", -312.0, 514.0, None, -36.0, 26.0),
    ]
    boost_pads: list[dict[str, Any]] = []
    for bid, bnode, bx, bz, override_y, yaw_deg, imp in boost_specs:
        by = override_y if override_y is not None else terrain_height(bx, bz) + 0.14
        yaw = math.radians(yaw_deg)
        bm = bmesh.new()
        add_box(bm, (bx, by, bz), (6.6, 0.28, 9.2), m["Mat_Boost_Frame"], yaw)
        add_box(bm, (bx, by + 0.16, bz), (5.2, 0.12, 7.6), m["Mat_Boost_Cyan"], yaw)
        # Glowing directional chevron bars
        for cz_l in (-2.0, 1.4):
            add_box(bm, local_to_world((bx, by + 0.24, bz), yaw, 0.0, 0.0, cz_l), (4.0, 0.08, 1.0), m["Mat_Gold_Glow"], yaw)
        finalize_mesh_obj(bnode, bm, mats, parent=root)
        boost_pads.append({
            "id": bid,
            "node": bnode,
            "position": round3((bx, by, bz)),
            "size": [6.6, 0.3, 9.2],
            "yaw_deg": yaw_deg,
            "impulse": imp,
        })

    # --- Additional Ramps (plus Mesa Sky-Jump Takeoff Cliff) ---
    ramp_specs = [
        ("western_roundhouse_roof_ramp", "Western_Roundhouse_Garage", -325.5, 311.5, None, 7.4, 8.6, 22.0, 150.1, 24.0, False),
        ("western_boomtown_canyon_ramp", "Ramp_Western_02", -358.0, 268.0, None, 9.2, 3.4, 13.0, -128.0, 22.0, True),
        ("western_mesa2_glide_ramp", "Ramp_Western_03", -532.0, 232.0, None, 9.8, 3.8, 14.0, 152.0, 26.0, True),
        ("western_mesa3_trestle_ramp", "Ramp_Western_04", -326.0, 506.0, None, 8.6, 3.2, 12.5, -35.0, 23.0, True),
        ("western_east_frontier_ramp", "Ramp_Western_05", -232.0, 294.0, None, 9.0, 3.0, 12.0, 78.0, 21.0, True),
    ]
    ramps: list[dict[str, Any]] = [skyjump_ramp]
    for rid, rnode, rx, rz, override_y, rw, rh, rl, yaw_deg, lvel, build_mesh in ramp_specs:
        ry = override_y if override_y is not None else terrain_height(rx, rz)
        if build_mesh:
            bm = bmesh.new()
            add_wedge_ramp(bm, (rx, ry, rz), rw, rh, rl, math.radians(yaw_deg), m["Mat_Timber_Redwood"], m["Mat_Ramp_Deck"], sink=2.2)
            finalize_mesh_obj(rnode, bm, mats, parent=root)
        ramps.append({
            "id": rid,
            "node": rnode,
            "position": round3((rx, ry + rh * 0.5, rz)),
            "size": [rw, rh, rl],
            "yaw_deg": yaw_deg,
            "launch_velocity": lvel,
        })

    # --- Switches ---
    switch_specs = [
        ("western_turntable_switch", "Switch_Western_Turntable", -317.5, 285.5, "rotate_roundhouse_turntable"),
        ("western_mine_blaster_switch", "Switch_Western_MinePlunger", -382.0, 338.5, "crack_secret_mine_wall"),
    ]
    switches: list[dict[str, Any]] = []
    for sid, snode, sx, sz, action in switch_specs:
        sy = terrain_height(sx, sz)
        bm = bmesh.new()
        add_box_bottom(bm, (sx, sy - 0.6, sz), (1.8, 1.5, 1.8), m["Mat_Timber_Dark"])
        add_cylinder(bm, (sx, sy + 0.9, sz), 0.72, 0.72, 0.38, 10, m["Mat_Switch_Red"])
        add_box(bm, (sx, sy + 1.45, sz), (1.1, 0.25, 0.35), m["Mat_Brass_Gold"])
        finalize_mesh_obj(snode, bm, mats, parent=root)
        switches.append({
            "id": sid,
            "node": snode,
            "position": round3((sx, sy + 0.9, sz)),
            "radius": 2.4,
            "action": action,
        })

    # --- Updrafts (desert canyon thermals) ---
    updraft_specs = [
        ("western_gulch_thermal", -415.0, 355.0, 14.0, 62.0, 26.0),
        ("western_skyjump_cliff_thermal", -444.0, 376.0, 15.0, 56.0, 28.0),
        ("western_twin_mesa_thermal", -518.0, 296.0, 14.0, 52.0, 25.0),
        ("western_mesa3_valley_thermal", -342.0, 446.0, 13.0, 48.0, 24.0),
    ]
    bm_up = bmesh.new()
    updrafts: list[dict[str, Any]] = []
    for uid, ux, uz, urad, uheight, ulift in updraft_specs:
        uy = terrain_height(ux, uz)
        # Subtle rising translucent wind-rings marking the thermal column
        for rf in (0.18, 0.50, 0.82):
            ry = uy + uheight * rf
            ring_r = urad * (0.52 + 0.14 * rf)
            add_cylinder(bm_up, (ux, ry, uz), ring_r, ring_r * 1.04, 0.65, 12, m["Mat_Updraft_Air"], cap_bottom=False, cap_top=False)
        updrafts.append({
            "id": uid,
            "position": round3((ux, uy, uz)),
            "radius": urad,
            "height": uheight,
            "lift": ulift,
        })
    finalize_mesh_obj("Western_Thermal_Updraft_Rings", bm_up, mats, parent=root)

    # --- Item Spawns (Machine Pads, Boxes, Stat Patches, Copy Abilities) ---
    spawn_specs: list[tuple[str, float, float, float | None, str]] = [
        # 4 Machine Spawn Pads (with grounded visual pads)
        ("PatchSpawn_Western_01", -330.0, 290.0, terrain_height(-330.0, 290.0) + 0.65, "machine_pad"),
        ("PatchSpawn_Western_02", -532.0, 438.0, terrain_height(-532.0, 438.0) + 1.05, "machine_pad"),
        ("PatchSpawn_Western_03", -555.0, 205.0, None, "machine_pad"),
        ("PatchSpawn_Western_04", -384.0, 340.0, 11.95, "machine_pad"),
        # Boxes (red/blue/green City Trial item crates)
        ("PatchSpawn_Western_05", -292.0, 286.0, None, "box"),
        ("PatchSpawn_Western_06", -272.0, 272.0, None, "box"),
        ("PatchSpawn_Western_07", -312.0, 260.0, None, "box"),
        ("PatchSpawn_Western_08", -280.0, 314.0, None, "box"),
        ("PatchSpawn_Western_09", -342.0, 326.0, None, "box"),
        ("PatchSpawn_Western_10", -378.0, 280.0, None, "box"),
        ("PatchSpawn_Western_11", -415.0, 355.0, 69.0, "box"),
        ("PatchSpawn_Western_12", -518.0, 296.0, None, "box"),
        ("PatchSpawn_Western_13", -544.0, 444.0, None, "box"),
        ("PatchSpawn_Western_14", -300.0, 520.0, None, "box"),
        # Stat Patches (including secret Gold Vault jackpot!)
        ("PatchSpawn_Western_15", -398.5, 347.2, 12.6, "patch"),
        ("PatchSpawn_Western_16", -399.8, 347.9, 12.6, "patch"),
        ("PatchSpawn_Western_17", -246.0, 244.0, None, "patch"),
        ("PatchSpawn_Western_18", -262.0, 214.0, None, "patch"),
        ("PatchSpawn_Western_19", -384.0, 258.0, None, "patch"),
        ("PatchSpawn_Western_20", -392.0, 386.0, 66.8, "patch"),
        ("PatchSpawn_Western_21", -358.0, 466.0, 58.9, "patch"),
        ("PatchSpawn_Western_22", -486.0, 405.0, 112.2, "patch"),
        # Copy-Ability Pedestals
        ("PatchSpawn_Western_23", -290.0, 304.0, None, "ability"),
        ("PatchSpawn_Western_24", -444.0, 376.0, None, "ability"),
        ("PatchSpawn_Western_25", -542.0, 226.0, None, "ability"),
        ("PatchSpawn_Western_26", -295.0, 525.0, None, "ability"),
    ]
    bm_pads = bmesh.new()
    item_spawns: list[dict[str, Any]] = []
    for snode, sx, sz, sy_override, cat in spawn_specs:
        sy = sy_override if sy_override is not None else terrain_height(sx, sz) + (0.45 if cat == "machine_pad" else 1.2)
        if cat == "machine_pad" and snode != "PatchSpawn_Western_01":
            add_cylinder(bm_pads, (sx, sy - 0.55, sz), 3.4, 3.2, 0.55, 12, m["Mat_Stone_Masonry"])
            add_cylinder(bm_pads, (sx, sy - 0.04, sz), 2.5, 2.5, 0.10, 12, m["Mat_Gold_Glow"])
        # Empty anchor node in scene hierarchy
        empty = bpy.data.objects.new(snode, None)
        empty.location = w2b(sx, sy, sz)
        empty.parent = root
        bpy.context.scene.collection.objects.link(empty)
        item_spawns.append({
            "node": snode,
            "position": round3((sx, sy, sz)),
            "category": cat,
        })
    finalize_mesh_obj("Western_Machine_Spawn_Pads", bm_pads, mats, parent=root)

    return {
        "boost_pads": boost_pads,
        "ramps": ramps,
        "switches": switches,
        "updrafts": updrafts,
        "item_spawns": item_spawns,
    }


# ---------------------------------------------------------------------------
# Scene Assembly, Export & Verification
# ---------------------------------------------------------------------------


def count_scene_triangles() -> int:
    total = 0
    for obj in bpy.data.objects:
        if obj.type == "MESH" and obj.data is not None:
            mesh = obj.data
            mesh.calc_loop_triangles()
            total += len(mesh.loop_triangles)
    return total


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


def main() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats, m = create_materials()

    root = bpy.data.objects.new("Mega_Western_Root", None)
    bpy.context.scene.collection.objects.link(root)

    garage = build_western_roundhouse(root, mats, m)
    town_pts = build_frontier_boomtown(root, mats, m)
    arch_landmarks = build_arches_and_hoodoos(root, mats, m)
    build_railroad_trestle(root, mats, m)
    mine_landmark, destructibles = build_gold_mine_and_secret_wall(root, mats, m)
    skyjump_ramp, skyjump_landmark = build_mesa_sky_jump(root, mats, m)
    cannons = build_star_cannons(root, mats, m)
    rails = build_mine_cart_rails(root, mats, m)
    cacti_count = build_45_saguaro_cacti(root, mats, m)
    interactables = build_gameplay_interactables(root, mats, m, skyjump_ramp)

    landmarks = [
        {
            "id": "western_frontier_boomtown",
            "name": "Frontier Boomtown & Golden Horseshoe Saloon",
            "position": round3(town_pts["saloon"]),
            "radius": 52.0,
        },
        {
            "id": "western_roundhouse_depot",
            "name": "Western Train-Depot Roundhouse",
            "position": garage["position"],
            "radius": 28.0,
        },
        {
            "id": "western_railroad_trestle",
            "name": "Curved Timber Railroad Trestle Viaduct",
            "position": [-415.0, 67.8, 355.0],
            "radius": 85.0,
        },
        skyjump_landmark,
        mine_landmark,
        {
            "id": "western_water_tower",
            "name": "Frontier Cross-Braced Water Tower",
            "position": round3(town_pts["water_tower"]),
            "radius": 10.0,
        },
        {
            "id": "western_ranch_windmills",
            "name": "Frontier Ranch Windmills",
            "position": round3(town_pts["windmill_1"]),
            "radius": 14.0,
        },
        *arch_landmarks,
    ]

    tris = count_scene_triangles()
    export_glb(GLB_OUTPUT)
    size_bytes = GLB_OUTPUT.stat().st_size

    manifest = {
        "region": "western",
        "name": "Redrock Canyon & Western Frontier",
        "model": "models/mega/western.glb",
        "coordinate_system": "glTF +Y up, -Z north, 1 unit = 1 meter",
        "center": list(BIOME_CENTER),
        "radius": BIOME_RADIUS,
        "elevation_range": [4.0, 122.0],
        "stats": {
            "triangles": tris,
            "file_bytes": size_bytes,
            "saguaro_cacti": cacti_count,
            "arches": len(arch_landmarks),
            "rails": len(rails),
        },
        "garages": [garage],
        "cannons": cannons,
        "boost_pads": interactables["boost_pads"],
        "ramps": interactables["ramps"],
        "rails": rails,
        "switches": interactables["switches"],
        "destructibles": destructibles,
        "item_spawns": interactables["item_spawns"],
        "updrafts": interactables["updrafts"],
        "landmarks": landmarks,
    }

    MANIFEST_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_OUTPUT.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(
        f"Exported assets/models/mega/western.glb "
        f"({tris} tris, {size_bytes / 1024.0:.1f} KB, {cacti_count} Saguaro cacti)"
    )
    print("Wrote tools/mega_island/western.json")


if __name__ == "__main__":
    main()
