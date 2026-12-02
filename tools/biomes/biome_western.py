"""Generate the Redrock Mountain & Western Frontier biome for Starstride Grand Island.

Run with Blender 5.2+:
    blender --background --python tools/biomes/biome_western.py

Outputs:
    assets/models/biomes/western_district.glb
    tools/biomes/western_district.json

Shared Grand Island Coordinate Contract:
    - 520m diameter island (playable radius 260m), glTF +Y up, 1 unit = 1m.
    - Western Frontier & Redrock Mountain centered at glTF (-125, 0, +115), radius 85m.
    - Western Frontier town on lower flat around (-95, 0, +95).
    - High Redrock Mesa Glide Cliff at (-160, 36, +145), rim up to y = 38m.
    - Connectors: NE toward City (0,0), N toward Forest (-125,-110), E toward Harbor (+125,+115).

Coordinate Mapping:
    All geometry is authored directly in glTF/Bevy world coordinates (gx, gy, gz)
    with +Y up and converted into Blender (+Z up) via w2b(x, y, z) = (x, -z, y),
    which is the exact inverse of Blender's glTF exporter (`export_yup=True`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Vector

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GLB_OUTPUT = REPO_ROOT / "assets" / "models" / "biomes" / "western_district.glb"
MANIFEST_OUTPUT = REPO_ROOT / "tools" / "biomes" / "western_district.json"

BIOME_CENTER = (-125.0, 0.0, 115.0)
BIOME_RADIUS = 85.0


# ---------------------------------------------------------------------------
# Coordinate & Math Helpers (glTF +Y up -> Blender +Z up)
# ---------------------------------------------------------------------------


def w2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (x, y_up, z) to Blender (x, -z, y_up)."""
    return Vector((x, -z, y))


def w2b_vec(v: tuple[float, float, float]) -> Vector:
    return Vector((v[0], -v[2], v[1]))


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


def rot_y_gltf(p: tuple[float, float, float], yaw_rad: float) -> tuple[float, float, float]:
    """Rotate a point around glTF +Y axis (CCW looking from +Y down)."""
    c = math.cos(yaw_rad)
    s = math.sin(yaw_rad)
    return (p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c)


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


def sample_open_spline(
    control_pts: list[tuple[float, float, float]], subdivs: int = 7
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


# ---------------------------------------------------------------------------
# Color & Material Helpers (Blender 5.2 Principled BSDF)
# ---------------------------------------------------------------------------


def srgb_to_linear_channel(c: float) -> float:
    c = max(0.0, min(1.0, c))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgba(hex_code: str) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    return (
        srgb_to_linear_channel(int(h[0:2], 16) / 255.0),
        srgb_to_linear_channel(int(h[2:4], 16) / 255.0),
        srgb_to_linear_channel(int(h[4:6], 16) / 255.0),
        1.0,
    )


def make_material(
    name: str,
    hex_color: str,
    *,
    roughness: float = 0.78,
    metallic: float = 0.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for {name}")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> tuple[list[bpy.types.Material], dict[str, int]]:
    specs = [
        ("terracotta_base", "#C85A34", 0.85, 0.0, None, 0.0),
        ("terracotta_deep", "#963622", 0.88, 0.0, None, 0.0),
        ("ochre_strata", "#E28D43", 0.82, 0.0, None, 0.0),
        ("sandstone_cream", "#EDC58C", 0.78, 0.0, None, 0.0),
        ("desert_sand", "#DA9D64", 0.90, 0.0, None, 0.0),
        ("dirt_road", "#B37A4B", 0.92, 0.0, None, 0.0),
        ("wood_timber", "#754424", 0.82, 0.0, None, 0.0),
        ("wood_plank", "#AC703E", 0.78, 0.0, None, 0.0),
        ("wood_pale", "#C99660", 0.80, 0.0, None, 0.0),
        ("roof_shingle", "#4B3026", 0.84, 0.0, None, 0.0),
        ("awning_red", "#C83B2E", 0.70, 0.0, None, 0.0),
        ("awning_cream", "#F3E5CA", 0.72, 0.0, None, 0.0),
        ("iron_dark", "#3A3D45", 0.36, 0.82, None, 0.0),
        ("iron_bright", "#98A2B0", 0.28, 0.80, None, 0.0),
        ("gold_ore", "#F5BC2A", 0.22, 0.86, "#F5B824", 0.22),
        ("cactus_green", "#3A8C4B", 0.68, 0.0, None, 0.0),
        ("cactus_flower", "#F4607A", 0.55, 0.0, None, 0.0),
        ("lantern_glow", "#FFBE4F", 0.30, 0.0, "#FFB838", 2.2),
        ("boost_gold", "#FF9A18", 0.24, 0.10, "#FF8C14", 2.6),
        ("boost_frame", "#463125", 0.45, 0.50, None, 0.0),
        ("mine_void", "#141014", 0.95, 0.0, None, 0.0),
        ("thermal_ring", "#FFE19C", 0.40, 0.0, "#FFD278", 0.9),
    ]
    mat_list: list[bpy.types.Material] = []
    mat_idx: dict[str, int] = {}
    for idx, (name, color, rough, metal, em_hex, em_str) in enumerate(specs):
        mat_list.append(
            make_material(
                name,
                color,
                roughness=rough,
                metallic=metal,
                emission_hex=em_hex,
                emission_strength=em_str,
            )
        )
        mat_idx[name] = idx
    return mat_list, mat_idx


# ---------------------------------------------------------------------------
# BMesh Primitives (authored directly in glTF world coords)
# ---------------------------------------------------------------------------


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    parent: bpy.types.Object,
    all_materials: list[bpy.types.Material],
    *,
    smooth: bool = False,
    recalc_normals: bool = True,
) -> bpy.types.Object:
    """Convert BMesh into a Blender object, keeping only referenced materials."""
    if recalc_normals and bm.faces:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

    used_indices = sorted({f.material_index for f in bm.faces})
    remap = {old: new for new, old in enumerate(used_indices)}
    for f in bm.faces:
        f.material_index = remap[f.material_index]
        f.smooth = smooth

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()

    for old_i in used_indices:
        mesh.materials.append(all_materials[old_i])

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


def add_face_safe(bm: bmesh.types.BMesh, verts: list[bmesh.types.BMVert], mat_i: int) -> None:
    try:
        f = bm.faces.new(verts)
        f.material_index = mat_i
    except ValueError:
        pass


def add_box(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_i: int,
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
) -> None:
    """Add an oriented box centered at `center` (glTF coords)."""
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)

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
    cx, cy_pos, cz = center
    for lx, ly, lz in corners_local:
        # Pitch around local X
        py = ly * cp - lz * sp
        pz = ly * sp + lz * cp
        # Yaw around glTF Y
        rx = lx * cy + pz * sy
        rz = -lx * sy + pz * cy
        verts.append(bm.verts.new(w2b(cx + rx, cy_pos + py, cz + rz)))

    quads = [
        (0, 3, 2, 1),  # -Z
        (4, 5, 6, 7),  # +Z
        (0, 1, 5, 4),  # -Y
        (3, 7, 6, 2),  # +Y
        (0, 4, 7, 3),  # -X
        (1, 2, 6, 5),  # +X
    ]
    for a, b, c, d in quads:
        add_face_safe(bm, [verts[a], verts[b], verts[c], verts[d]], mat_i)


def add_beam(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    width: float,
    height: float,
    mat_i: int,
) -> None:
    """Add a rectangular timber/iron beam connecting glTF points p0 -> p1."""
    d = v3_sub(p1, p0)
    length = v3_len(d)
    if length < 1e-4:
        return
    tang = v3_scale(d, 1.0 / length)
    up_ref = (0.0, 1.0, 0.0) if abs(tang[1]) < 0.96 else (1.0, 0.0, 0.0)
    side = v3_norm(v3_cross(tang, up_ref))
    up = v3_norm(v3_cross(side, tang))

    hw, hh = width * 0.5, height * 0.5
    offsets = [
        v3_add(v3_scale(side, -hw), v3_scale(up, -hh)),
        v3_add(v3_scale(side, hw), v3_scale(up, -hh)),
        v3_add(v3_scale(side, hw), v3_scale(up, hh)),
        v3_add(v3_scale(side, -hw), v3_scale(up, hh)),
    ]
    v0 = [bm.verts.new(w2b_vec(v3_add(p0, o))) for o in offsets]
    v1 = [bm.verts.new(w2b_vec(v3_add(p1, o))) for o in offsets]

    for k in range(4):
        kn = (k + 1) % 4
        add_face_safe(bm, [v0[k], v0[kn], v1[kn], v1[k]], mat_i)
    add_face_safe(bm, [v0[3], v0[2], v0[1], v0[0]], mat_i)
    add_face_safe(bm, [v1[0], v1[1], v1[2], v1[3]], mat_i)


def add_cylinder(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    r_bot: float,
    r_top: float,
    height: float,
    segs: int,
    mat_i: int,
    *,
    cap_bot: bool = True,
    cap_top: bool = True,
) -> None:
    cx, cy, cz = base_center
    bot_ring = []
    top_ring = []
    for i in range(segs):
        ang = (i / segs) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        bot_ring.append(bm.verts.new(w2b(cx + r_bot * ca, cy, cz + r_bot * sa)))
        if r_top > 1e-4:
            top_ring.append(bm.verts.new(w2b(cx + r_top * ca, cy + height, cz + r_top * sa)))

    if r_top > 1e-4:
        for i in range(segs):
            inext = (i + 1) % segs
            add_face_safe(bm, [bot_ring[i], bot_ring[inext], top_ring[inext], top_ring[i]], mat_i)
        if cap_top:
            add_face_safe(bm, list(reversed(top_ring)), mat_i)
    else:
        apex = bm.verts.new(w2b(cx, cy + height, cz))
        for i in range(segs):
            inext = (i + 1) % segs
            add_face_safe(bm, [bot_ring[i], bot_ring[inext], apex], mat_i)

    if cap_bot:
        add_face_safe(bm, bot_ring, mat_i)


def add_faceted_rock(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    radii: tuple[float, float, float],
    mat_i: int,
    seed: float = 0.0,
) -> None:
    """Create a stylized low-poly faceted desert boulder."""
    cx, cy, cz = center
    rx, ry, rz = radii
    segs = 5
    bot_c = bm.verts.new(w2b(cx, cy - ry * 0.72, cz))
    top_c = bm.verts.new(w2b(cx + rx * 0.08 * math.sin(seed), cy + ry * 0.90, cz + rz * 0.08 * math.cos(seed)))
    ring_lo = []
    ring_hi = []
    for i in range(segs):
        ang = (i / segs) * math.tau + seed
        jit_lo = 0.86 + 0.22 * math.sin(i * 2.3 + seed * 1.7)
        jit_hi = 0.72 + 0.20 * math.cos(i * 1.9 + seed * 2.1)
        ca, sa = math.cos(ang), math.sin(ang)
        ring_lo.append(bm.verts.new(w2b(cx + rx * jit_lo * ca, cy - ry * 0.16, cz + rz * jit_lo * sa)))
        ring_hi.append(bm.verts.new(w2b(cx + rx * jit_hi * ca, cy + ry * 0.44, cz + rz * jit_hi * sa)))
    for i in range(segs):
        inext = (i + 1) % segs
        add_face_safe(bm, [bot_c, ring_lo[inext], ring_lo[i]], mat_i)
        add_face_safe(bm, [ring_lo[i], ring_lo[inext], ring_hi[inext], ring_hi[i]], mat_i)
        add_face_safe(bm, [ring_hi[i], ring_hi[inext], top_c], mat_i)


def add_wedge_ramp(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    yaw_rad: float,
    mat_deck: int,
    mat_timber: int,
    mat_chevron: int,
) -> None:
    """Build a wooden stunt launch ramp (sloping upward along local -Z forward)."""
    sx, sy, sz = size
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5

    def to_world(lx: float, ly: float, lz: float) -> Vector:
        rx, ry, rz = rot_y_gltf((lx, ly, lz), yaw_rad)
        return w2b(center[0] + rx, center[1] + ry, center[2] + rz)

    # Low entry at local +hz, high launch lip at local -hz
    p_fl_b = bm.verts.new(to_world(-hx, -hy, -hz))
    p_fr_b = bm.verts.new(to_world(hx, -hy, -hz))
    p_fl_t = bm.verts.new(to_world(-hx, hy, -hz))
    p_fr_t = bm.verts.new(to_world(hx, hy, -hz))
    p_bl = bm.verts.new(to_world(-hx, -hy, hz))
    p_br = bm.verts.new(to_world(hx, -hy, hz))
    p_bl_t = bm.verts.new(to_world(-hx, -hy + 0.14, hz))
    p_br_t = bm.verts.new(to_world(hx, -hy + 0.14, hz))

    # Sloped wooden plank deck
    add_face_safe(bm, [p_bl_t, p_br_t, p_fr_t, p_fl_t], mat_deck)
    # Back vertical wall (under launch lip)
    add_face_safe(bm, [p_fl_b, p_fl_t, p_fr_t, p_fr_b], mat_timber)
    # Side walls
    add_face_safe(bm, [p_bl, p_bl_t, p_fl_t, p_fl_b], mat_timber)
    add_face_safe(bm, [p_br, p_fr_b, p_fr_t, p_br_t], mat_timber)
    # Entry lip & bottom
    add_face_safe(bm, [p_bl, p_br, p_br_t, p_bl_t], mat_timber)
    add_face_safe(bm, [p_bl, p_fl_b, p_fr_b, p_br], mat_timber)

    # Side wooden guard rails along sloped deck edges
    for sx_sign in (-1.0, 1.0):
        x_rail = sx_sign * (hx - 0.25)
        p0 = v3_add(center, rot_y_gltf((x_rail, -hy + 0.35, hz * 0.92), yaw_rad))
        p1 = v3_add(center, rot_y_gltf((x_rail, hy + 0.28, -hz * 0.94), yaw_rad))
        add_beam(bm, p0, p1, 0.32, 0.34, mat_timber)

    # Glowing chevron boost strips painted onto the ramp slope
    for frac in (-0.28, 0.0, 0.28):
        z_mid = hz * frac
        t_slope = (hz - z_mid) / sz
        y_surf = (-hy + 0.14) + t_slope * (sy - 0.14) + 0.05
        # Build angled chevron bar on slope
        dz = sz * 0.055
        y_a = (-hy + 0.14) + ((hz - (z_mid + dz)) / sz) * (sy - 0.14) + 0.05
        y_b = (-hy + 0.14) + ((hz - (z_mid - dz)) / sz) * (sy - 0.14) + 0.05
        bw = hx * 0.56
        c0 = bm.verts.new(to_world(-bw, y_a, z_mid + dz))
        c1 = bm.verts.new(to_world(bw, y_a, z_mid + dz))
        c2 = bm.verts.new(to_world(bw, y_b, z_mid - dz))
        c3 = bm.verts.new(to_world(-bw, y_b, z_mid - dz))
        add_face_safe(bm, [c0, c1, c2, c3], mat_chevron)


def add_striated_mesa(
    bm: bmesh.types.BMesh,
    poly_xz: list[tuple[float, float]],
    y_base: float,
    y_top: float,
    strata: list[tuple[float, float, int]],
    cap_mat: int,
    *,
    bottom_expand: float = 1.18,
    top_scale: float = 0.88,
) -> None:
    """Extrude a multi-tiered striated redrock mesa from a CCW 2D XZ polygon.

    `strata` is a list of (frac_height_end, inset_factor, material_index)
    increasing from 0..1.
    """
    n = len(poly_xz)
    cx = sum(p[0] for p in poly_xz) / n
    cz = sum(p[1] for p in poly_xz) / n
    h = y_top - y_base

    def make_ring(y_val: float, scale: float) -> list[bmesh.types.BMVert]:
        ring = []
        for px, pz in poly_xz:
            nx = cx + (px - cx) * scale
            nz = cz + (pz - cz) * scale
            ring.append(bm.verts.new(w2b(nx, y_val, nz)))
        return ring

    prev_ring = make_ring(y_base, bottom_expand)
    for frac_h, s_factor, mat_i in strata:
        scale = bottom_expand + (top_scale - bottom_expand) * s_factor
        y_cur = y_base + h * frac_h
        cur_ring = make_ring(y_cur, scale)
        for i in range(n):
            inext = (i + 1) % n
            add_face_safe(bm, [prev_ring[i], prev_ring[inext], cur_ring[inext], cur_ring[i]], mat_i)
        prev_ring = cur_ring

    # Flat caprock top face (fan around centroid to keep triangles clean for convex/star polygons)
    center_v = bm.verts.new(w2b(cx, y_top, cz))
    for i in range(n):
        inext = (i + 1) % n
        add_face_safe(bm, [center_v, prev_ring[i], prev_ring[inext]], cap_mat)


def add_road_ribbon(
    bm: bmesh.types.BMesh,
    pts: list[tuple[float, float, float]],
    width: float,
    thickness: float,
    mat_top: int,
    mat_side: int,
    *,
    curb_height: float = 0.0,
) -> None:
    """Sweep a solid drivable road / switchback ramp ribbon along 3D glTF points."""
    n = len(pts)
    if n < 2:
        return
    hw = width * 0.5
    left_top: list[bmesh.types.BMVert] = []
    right_top: list[bmesh.types.BMVert] = []
    left_bot: list[bmesh.types.BMVert] = []
    right_bot: list[bmesh.types.BMVert] = []

    for i in range(n):
        p_prev = pts[max(0, i - 1)]
        p_next = pts[min(n - 1, i + 1)]
        dx = p_next[0] - p_prev[0]
        dz = p_next[2] - p_prev[2]
        dlen = math.hypot(dx, dz)
        if dlen < 1e-5:
            sx, sz = 1.0, 0.0
        else:
            # Right vector perpendicular to horizontal tangent (dx, dz)
            sx, sz = -dz / dlen, dx / dlen

        x, y, z = pts[i]
        y_bot = max(0.0, y - thickness)
        left_top.append(bm.verts.new(w2b(x - sx * hw, y, z - sz * hw)))
        right_top.append(bm.verts.new(w2b(x + sx * hw, y, z + sz * hw)))
        left_bot.append(bm.verts.new(w2b(x - sx * (hw + 1.2), y_bot, z - sz * (hw + 1.2))))
        right_bot.append(bm.verts.new(w2b(x + sx * (hw + 1.2), y_bot, z + sz * (hw + 1.2))))

    for i in range(n - 1):
        add_face_safe(bm, [left_top[i], right_top[i], right_top[i + 1], left_top[i + 1]], mat_top)
        add_face_safe(bm, [left_bot[i], left_top[i], left_top[i + 1], left_bot[i + 1]], mat_side)
        add_face_safe(bm, [right_top[i], right_bot[i], right_bot[i + 1], right_top[i + 1]], mat_side)

    # End caps
    add_face_safe(bm, [left_bot[0], right_bot[0], right_top[0], left_top[0]], mat_side)
    add_face_safe(bm, [left_top[-1], right_top[-1], right_bot[-1], left_bot[-1]], mat_side)

    # Optional continuous swept sandstone safety curbs along elevated switchbacks
    if curb_height > 0.01:
        cw = 0.55
        for side_s in (-1.0, 1.0):
            in_b: list[bmesh.types.BMVert] = []
            out_b: list[bmesh.types.BMVert] = []
            in_t: list[bmesh.types.BMVert] = []
            out_t: list[bmesh.types.BMVert] = []
            for i in range(n):
                p_prev = pts[max(0, i - 1)]
                p_next = pts[min(n - 1, i + 1)]
                dx, dz = p_next[0] - p_prev[0], p_next[2] - p_prev[2]
                dlen = math.hypot(dx, dz)
                sx, sz = (-dz / dlen, dx / dlen) if dlen > 1e-5 else (1.0, 0.0)
                x, y, z = pts[i]
                o_in = side_s * (hw - cw)
                o_out = side_s * hw
                in_b.append(bm.verts.new(w2b(x + sx * o_in, y, z + sz * o_in)))
                out_b.append(bm.verts.new(w2b(x + sx * o_out, y, z + sz * o_out)))
                in_t.append(bm.verts.new(w2b(x + sx * o_in, y + curb_height, z + sz * o_in)))
                out_t.append(bm.verts.new(w2b(x + sx * o_out, y + curb_height, z + sz * o_out)))
            for i in range(n - 1):
                if side_s > 0:
                    add_face_safe(bm, [in_t[i], out_t[i], out_t[i + 1], in_t[i + 1]], mat_side)
                    add_face_safe(bm, [in_b[i], in_t[i], in_t[i + 1], in_b[i + 1]], mat_side)
                    add_face_safe(bm, [out_t[i], out_b[i], out_b[i + 1], out_t[i + 1]], mat_side)
                else:
                    add_face_safe(bm, [out_t[i], in_t[i], in_t[i + 1], out_t[i + 1]], mat_side)
                    add_face_safe(bm, [out_b[i], out_t[i], out_t[i + 1], out_b[i + 1]], mat_side)
                    add_face_safe(bm, [in_t[i], in_b[i], in_b[i + 1], in_t[i + 1]], mat_side)


# ---------------------------------------------------------------------------
# Biome Builders
# ---------------------------------------------------------------------------


def build_desert_floor_and_roads(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build seamless circular desert terrain skirt + dusty Frontier road network."""
    bm_floor = bmesh.new()
    cx, _, cz = BIOME_CENTER

    # Concentric rings tapering cleanly to y = 0.0 at r = 84m (zero seam with Grand Island)
    rings_spec = [
        (0.0, 0.04),
        (24.0, 0.04),
        (52.0, 0.04),
        (72.0, 0.03),
        (84.0, 0.00),
    ]
    segs = 32
    center_v = bm_floor.verts.new(w2b(cx, 0.04, cz))
    rings: list[list[bmesh.types.BMVert]] = []
    for rad, y_h in rings_spec[1:]:
        ring = []
        for i in range(segs):
            ang = (i / segs) * math.tau
            x = cx + math.cos(ang) * rad
            z = cz + math.sin(ang) * rad
            ring.append(bm_floor.verts.new(w2b(x, y_h, z)))
        rings.append(ring)

    mat_sand = m["desert_sand"]
    mat_terra = m["terracotta_base"]
    # Inner fan
    for i in range(segs):
        inext = (i + 1) % segs
        add_face_safe(bm_floor, [center_v, rings[0][inext], rings[0][i]], mat_sand)
    # Concentric bands
    for r_i in range(len(rings) - 1):
        r0, r1 = rings[r_i], rings[r_i + 1]
        face_mat = mat_sand if r_i < 2 else mat_terra
        for i in range(segs):
            inext = (i + 1) % segs
            add_face_safe(bm_floor, [r0[i], r0[inext], r1[inext], r1[i]], face_mat)

    finalize_mesh("Collider_Western_DesertFloor", bm_floor, root, mats, smooth=False, recalc_normals=False)

    # Dusty Frontier Road ribbons (Main Street NE->SW, Harbor Connector E, Forest Trail N)
    bm_roads = bmesh.new()
    main_street = sample_open_spline(
        [
            (-64.0, 0.08, 64.0),
            (-78.0, 0.08, 78.0),
            (-95.0, 0.08, 95.0),
            (-112.0, 0.08, 112.0),
            (-126.0, 0.08, 120.0),
        ],
        subdivs=4,
    )
    add_road_ribbon(bm_roads, main_street, 14.0, 0.08, m["dirt_road"], m["desert_sand"])

    east_harbor_road = sample_open_spline(
        [
            (-92.0, 0.075, 96.0),
            (-74.0, 0.075, 110.0),
            (-56.0, 0.075, 114.0),
            (-44.0, 0.06, 115.0),
        ],
        subdivs=4,
    )
    add_road_ribbon(bm_roads, east_harbor_road, 10.0, 0.07, m["dirt_road"], m["desert_sand"])

    north_forest_trail = sample_open_spline(
        [
            (-104.0, 0.075, 86.0),
            (-118.0, 0.075, 68.0),
            (-124.0, 0.075, 50.0),
            (-125.0, 0.06, 35.0),
        ],
        subdivs=4,
    )
    add_road_ribbon(bm_roads, north_forest_trail, 10.0, 0.07, m["dirt_road"], m["desert_sand"])

    finalize_mesh("Collider_Western_Roads", bm_roads, root, mats, smooth=False)


def build_redrock_mesas_and_switchbacks(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build stepped striated Redrock Mesas climbing to y=36m (+38m rim), buttes & drivable switchbacks."""
    bm = bmesh.new()

    strata_high = [
        (0.16, 0.14, m["terracotta_deep"]),
        (0.32, 0.30, m["terracotta_base"]),
        (0.46, 0.45, m["ochre_strata"]),
        (0.60, 0.58, m["sandstone_cream"]),
        (0.76, 0.74, m["terracotta_base"]),
        (0.90, 0.88, m["terracotta_deep"]),
        (1.00, 1.00, m["ochre_strata"]),
    ]
    strata_mid = [
        (0.24, 0.20, m["terracotta_deep"]),
        (0.50, 0.48, m["terracotta_base"]),
        (0.76, 0.76, m["ochre_strata"]),
        (1.00, 1.00, m["sandstone_cream"]),
    ]
    strata_low = [
        (0.38, 0.32, m["terracotta_deep"]),
        (0.72, 0.70, m["terracotta_base"]),
        (1.00, 1.00, m["ochre_strata"]),
    ]

    # 1. Tier 1 Redrock Terrace (y = 10.5m) — hosts Gold Mine Entrance & Ore Yard
    tier1_poly = [
        (-136.0, 92.0),
        (-141.0, 107.0),
        (-159.0, 108.0),
        (-166.0, 93.0),
        (-154.0, 79.0),
        (-140.0, 82.0),
    ]
    add_striated_mesa(bm, tier1_poly, 0.0, 10.5, strata_low, m["desert_sand"], bottom_expand=1.18, top_scale=0.96)

    # 2. Tier 2 Mid-Canyon Mesa (y = 23.0m) — wraps SW behind Tier 1
    tier2_poly = [
        (-146.0, 114.0),
        (-143.0, 134.0),
        (-156.0, 155.0),
        (-178.0, 152.0),
        (-182.0, 128.0),
        (-168.0, 108.0),
    ]
    add_striated_mesa(bm, tier2_poly, 0.0, 23.0, strata_mid, m["ochre_strata"], bottom_expand=1.14, top_scale=0.95)

    # 3. Tier 3 High Redrock Mesa & Glide Cliff (y = 36.0m) centered at (-160, +145)
    # Grounded all the way to y = 0.0 so the sheer cliff wall never overhangs in midair
    tier3_poly = [
        (-145.0, 135.0),
        (-143.0, 148.0),
        (-155.0, 161.0),
        (-171.0, 157.0),
        (-175.0, 140.0),
        (-162.0, 129.0),
    ]
    add_striated_mesa(
        bm,
        tier3_poly,
        0.0,
        36.0,
        strata_high,
        m["sandstone_cream"],
        bottom_expand=1.20,
        top_scale=0.98,
    )

    # Caprock Rim Boulders along the SW crown of the High Mesa (reaching y = 38.0m)
    rim_boulders = [
        ((-172.0, 36.6, 146.0), (3.4, 1.35, 2.8), 0.3),
        ((-168.0, 36.7, 155.0), (3.8, 1.40, 3.0), 1.4),
        ((-160.0, 36.6, 158.5), (3.0, 1.30, 2.4), 2.5),
        ((-170.5, 36.5, 138.0), (2.6, 1.15, 2.2), 3.7),
    ]
    for pos, rad, sd in rim_boulders:
        add_faceted_rock(bm, pos, rad, m["terracotta_base"], seed=sd)

    # 4. Scenic Canyon Buttes & Trestle Abutments
    # East Trestle Abutment Butte (flat y = 12.0m)
    east_abut_poly = [
        (-83.0, 133.0),
        (-81.0, 148.0),
        (-95.0, 152.0),
        (-102.0, 142.0),
        (-96.0, 131.0),
    ]
    add_striated_mesa(bm, east_abut_poly, 0.0, 12.0, strata_low, m["desert_sand"], bottom_expand=1.22, top_scale=0.96)

    # Flanking Spire behind East Trestle Abutment (y = 22.0m)
    east_spire_poly = [
        (-77.0, 147.0),
        (-79.0, 159.0),
        (-91.0, 160.0),
        (-93.0, 149.0),
    ]
    add_striated_mesa(bm, east_spire_poly, 0.0, 22.0, strata_mid, m["sandstone_cream"], bottom_expand=1.26, top_scale=0.68)

    # West Trestle Abutment Spur (flat y = 12.0m)
    west_abut_poly = [
        (-135.0, 150.0),
        (-137.0, 165.0),
        (-152.0, 166.0),
        (-155.0, 154.0),
        (-146.0, 147.0),
    ]
    add_striated_mesa(bm, west_abut_poly, 0.0, 12.0, strata_low, m["desert_sand"], bottom_expand=1.20, top_scale=0.96)

    # Iconic South Canyon Monument Butte (y = 26.5m)
    south_butte_poly = [
        (-109.0, 164.0),
        (-112.0, 179.0),
        (-127.0, 181.0),
        (-132.0, 169.0),
        (-121.0, 161.0),
    ]
    add_striated_mesa(bm, south_butte_poly, 0.0, 26.5, strata_high, m["ochre_strata"], bottom_expand=1.26, top_scale=0.65)
    # Companion "Mitten" pinnacle finger beside South Butte
    mitten_poly = [
        (-105.0, 168.0),
        (-106.0, 174.0),
        (-111.0, 174.0),
        (-111.0, 167.0),
    ]
    add_striated_mesa(bm, mitten_poly, 0.0, 19.5, strata_mid, m["terracotta_base"], bottom_expand=1.25, top_scale=0.52)

    # North Gate Redrock Butte (y = 23.0m) framing Forest pass
    north_butte_poly = [
        (-139.0, 49.0),
        (-137.0, 65.0),
        (-152.0, 68.0),
        (-158.0, 56.0),
        (-149.0, 46.0),
    ]
    add_striated_mesa(bm, north_butte_poly, 0.0, 23.0, strata_mid, m["sandstone_cream"], bottom_expand=1.24, top_scale=0.66)

    # 3 Whimsical Desert Hoodoo Spires around biome edges
    hoodoos = [
        ((-103.0, 0.0, 54.0), 9.5, 2.2),
        ((-62.0, 0.0, 134.0), 8.5, 2.0),
        ((-162.0, 0.0, 74.0), 11.0, 2.4),
    ]
    for (hx, hy, hz), hh, hr in hoodoos:
        add_cylinder(bm, (hx, hy, hz), hr * 1.15, hr * 0.58, hh * 0.45, 7, m["terracotta_deep"])
        add_cylinder(bm, (hx, hy + hh * 0.45, hz), hr * 0.58, hr * 0.44, hh * 0.25, 7, m["terracotta_base"])
        add_cylinder(bm, (hx, hy + hh * 0.70, hz), hr * 0.48, hr * 1.05, hh * 0.18, 7, m["ochre_strata"])
        add_cylinder(bm, (hx, hy + hh * 0.88, hz), hr * 1.05, hr * 0.72, hh * 0.12, 7, m["sandstone_cream"])

    # 5. Continuous Drivable Switchback Ramps (y=0 -> 10.5 -> 23.0 -> 36.0m)
    # Ramp A: North Canyon Trail (y=0) -> Tier 1 Shelf (y=10.5m)
    ramp_a = sample_open_spline(
        [
            (-125.0, 0.06, 58.0),
            (-131.0, 3.2, 68.0),
            (-138.0, 6.8, 78.0),
            (-146.0, 10.55, 86.0),
        ],
        subdivs=3,
    )
    add_road_ribbon(bm, ramp_a, 9.5, 11.0, m["dirt_road"], m["terracotta_base"], curb_height=0.55)

    # Ramp B: Tier 1 (y=10.5m) -> Mid-Landing (y=18.0m) -> Tier 2 (y=23.0m)
    ramp_b = sample_open_spline(
        [
            (-156.0, 10.55, 90.0),
            (-168.0, 14.2, 100.0),
            (-176.5, 18.0, 114.0),
            (-178.0, 18.2, 122.0),
            (-175.0, 23.05, 134.0),
        ],
        subdivs=3,
    )
    add_road_ribbon(bm, ramp_b, 9.0, 18.0, m["dirt_road"], m["terracotta_deep"], curb_height=0.6)

    # Ramp C: Tier 2 (y=23.0m) -> High Mesa Summit (y=36.0m)
    ramp_c = sample_open_spline(
        [
            (-174.0, 23.05, 138.0),
            (-178.0, 27.6, 152.0),
            (-168.0, 32.4, 164.0),
            (-157.0, 36.05, 157.0),
        ],
        subdivs=3,
    )
    add_road_ribbon(bm, ramp_c, 8.8, 16.0, m["dirt_road"], m["terracotta_base"], curb_height=0.6)

    # East Trestle Approach Ramp (Frontier South Road y=0 -> East Trestle Abutment y=12.0m)
    ramp_trestle_e = sample_open_spline(
        [
            (-67.0, 0.08, 117.0),
            (-76.0, 4.2, 125.0),
            (-84.0, 8.4, 132.0),
            (-92.0, 12.05, 138.0),
        ],
        subdivs=3,
    )
    add_road_ribbon(bm, ramp_trestle_e, 8.0, 12.5, m["dirt_road"], m["terracotta_base"], curb_height=0.45)

    # West Trestle Exit Ramp (West Trestle Abutment y=12.0m -> Canyon Floor y=0.05m)
    ramp_trestle_w = sample_open_spline(
        [
            (-144.0, 12.05, 154.0),
            (-140.0, 8.0, 146.0),
            (-134.0, 4.0, 138.0),
            (-128.0, 0.08, 129.0),
        ],
        subdivs=3,
    )
    add_road_ribbon(bm, ramp_trestle_w, 7.2, 12.5, m["dirt_road"], m["ochre_strata"], curb_height=0.4)

    finalize_mesh("Collider_Western_RedrockMesas", bm, root, mats, smooth=False)


def build_sandstone_arch(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build the Giant Natural Sandstone Arch positioned right in the Mesa Glide Cliff path."""
    bm = bmesh.new()

    center_x, center_z = -128.0, 118.0
    # Span perpendicular to NE glide vector (+0.78, -0.62) -> (+0.62, +0.78)
    span_dir = (0.62, 0.0, 0.78)
    fly_dir = (0.78, 0.0, -0.62)

    half_span = 16.5
    crown_y = 35.5  # Centerline of arch ring -> underside ~33.4m, crown top ~37.6m
    steps = 22
    radial_segs = 8

    # Material lookup by elevation for natural striated sedimentary banding
    def strata_mat_for_y(y_val: float) -> int:
        band = int(y_val / 5.5) % 4
        return [
            m["terracotta_deep"],
            m["terracotta_base"],
            m["ochre_strata"],
            m["sandstone_cream"],
        ][band]

    rings: list[tuple[list[bmesh.types.BMVert], float]] = []
    for i in range(steps + 1):
        u = (i / steps) * 2.0 - 1.0  # -1 .. +1
        # Smooth natural arch curve: slightly wider base, tall rounded vault
        theta = u * (math.pi * 0.5)
        horiz = math.sin(theta) * half_span
        y_val = (math.cos(theta) ** 0.72) * crown_y
        if i == 0 or i == steps:
            y_val = -0.5

        # Organic rock thickness: thicker sturdy legs (3.6m), graceful sculpted crown (2.1m)
        taper = 0.58 + 0.42 * (abs(u) ** 1.4)
        rad_span = 3.5 * taper
        rad_fly = 4.2 * taper

        # Tangent along arch curve
        u_prev = max(-1.0, u - 0.04)
        u_next = min(1.0, u + 0.04)
        h_prev = math.sin(u_prev * math.pi * 0.5) * half_span
        y_prev = (math.cos(u_prev * math.pi * 0.5) ** 0.72) * crown_y
        h_next = math.sin(u_next * math.pi * 0.5) * half_span
        y_next = (math.cos(u_next * math.pi * 0.5) ** 0.72) * crown_y

        p_cur = (
            center_x + span_dir[0] * horiz,
            y_val,
            center_z + span_dir[2] * horiz,
        )
        tang = v3_norm(
            (
                span_dir[0] * (h_next - h_prev),
                y_next - y_prev,
                span_dir[2] * (h_next - h_prev),
            )
        )
        inward = v3_norm(v3_cross(fly_dir, tang))

        ring = []
        for k in range(radial_segs):
            ang = (k / radial_segs) * math.tau
            # Slight faceted sandstone irregularity
            rock_jit = 0.90 + 0.16 * math.sin(k * 2.1 + i * 0.7)
            ca, sa = math.cos(ang), math.sin(ang)
            off = v3_add(
                v3_scale(inward, ca * rad_span * rock_jit),
                v3_scale(fly_dir, sa * rad_fly * rock_jit),
            )
            ring.append(bm.verts.new(w2b_vec(v3_add(p_cur, off))))
        rings.append((ring, y_val))

    for i in range(steps):
        r0, y0 = rings[i]
        r1, y1 = rings[i + 1]
        seg_mat = strata_mat_for_y(0.5 * (y0 + y1))
        for k in range(radial_segs):
            kn = (k + 1) % radial_segs
            add_face_safe(bm, [r0[k], r0[kn], r1[kn], r1[k]], seg_mat)

    # Cap arch leg bases cleanly
    add_face_safe(bm, rings[0][0], m["terracotta_deep"])
    add_face_safe(bm, list(reversed(rings[-1][0])), m["terracotta_deep"])

    # Stepped buttress plinths anchoring both arch feet into the canyon floor
    for sign in (-1.0, 1.0):
        px = center_x + span_dir[0] * half_span * sign
        pz = center_z + span_dir[2] * half_span * sign
        add_cylinder(bm, (px, 0.0, pz), 6.2, 4.6, 3.6, 8, m["terracotta_deep"])
        add_cylinder(bm, (px, 3.6, pz), 4.6, 3.8, 2.8, 8, m["terracotta_base"])

    finalize_mesh("Collider_Western_SandstoneArch", bm, root, mats, smooth=False)


def build_trestle_bridge(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build the iconic elevated Old West Timber Railroad Trestle Bridge across the canyon gulch."""
    bm = bmesh.new()

    p_start = (-93.0, 12.0, 138.0)
    p_end = (-139.0, 12.0, 155.0)
    span_vec = v3_sub(p_end, p_start)
    span_len = v3_len(span_vec)
    fwd = v3_scale(span_vec, 1.0 / span_len)
    right = v3_norm(v3_cross(fwd, (0.0, 1.0, 0.0)))
    yaw = math.atan2(-fwd[0], -fwd[2])

    deck_w = 6.6
    hw = deck_w * 0.5
    deck_y = 12.0
    mid = v3_scale(v3_add(p_start, p_end), 0.5)

    # Solid wooden plank bridge deck (drivable!)
    add_box(bm, (mid[0], deck_y - 0.18, mid[2]), (deck_w, 0.36, span_len + 2.0), m["wood_plank"], yaw_rad=yaw)

    # Heavy longitudinal under-deck timber stringers (3 beams)
    for lat in (-hw + 0.55, 0.0, hw - 0.55):
        a = v3_add(p_start, v3_scale(right, lat))
        b = v3_add(p_end, v3_scale(right, lat))
        add_beam(bm, (a[0], deck_y - 0.65, a[2]), (b[0], deck_y - 0.65, b[2]), 0.48, 0.62, m["wood_timber"])

    # Low timber side guardrails + posts
    for side_s in (-1.0, 1.0):
        lat = side_s * (hw - 0.25)
        a = v3_add(p_start, v3_scale(right, lat))
        b = v3_add(p_end, v3_scale(right, lat))
        add_beam(bm, (a[0], deck_y + 0.72, a[2]), (b[0], deck_y + 0.72, b[2]), 0.24, 0.24, m["wood_pale"])
        add_beam(bm, (a[0], deck_y + 0.36, a[2]), (b[0], deck_y + 0.36, b[2]), 0.20, 0.18, m["wood_timber"])

    # Spaced railroad crossties & twin iron tracks embedded along deck
    tie_count = 14
    for i in range(tie_count):
        t = (i + 0.5) / tie_count
        pt = v3_add(p_start, v3_scale(span_vec, t))
        a = v3_add(pt, v3_scale(right, -2.0))
        b = v3_add(pt, v3_scale(right, 2.0))
        add_beam(bm, (a[0], deck_y + 0.04, a[2]), (b[0], deck_y + 0.04, b[2]), 0.32, 0.10, m["wood_timber"])

    for rail_lat in (-1.15, 1.15):
        a = v3_add(p_start, v3_scale(right, rail_lat))
        b = v3_add(p_end, v3_scale(right, rail_lat))
        add_beam(bm, (a[0], deck_y + 0.13, a[2]), (b[0], deck_y + 0.13, b[2]), 0.16, 0.14, m["iron_dark"])

    # 7 Classic Battered A-Frame Timber Trestle Bents with X-bracing down to y = 0
    bent_count = 7
    for i in range(bent_count):
        t = (i + 0.5) / bent_count
        bp = v3_add(p_start, v3_scale(span_vec, t))

        top_l = v3_add((bp[0], deck_y - 0.8, bp[2]), v3_scale(right, -hw + 0.35))
        top_r = v3_add((bp[0], deck_y - 0.8, bp[2]), v3_scale(right, hw - 0.35))
        bot_l = v3_add((bp[0], 0.0, bp[2]), v3_scale(right, -hw - 1.55))
        bot_r = v3_add((bp[0], 0.0, bp[2]), v3_scale(right, hw + 1.55))

        # Outer battered legs + inner vertical posts
        add_beam(bm, bot_l, top_l, 0.44, 0.44, m["wood_timber"])
        add_beam(bm, bot_r, top_r, 0.44, 0.44, m["wood_timber"])
        for inner_lat in (-1.15, 1.15):
            ib = v3_add((bp[0], 0.0, bp[2]), v3_scale(right, inner_lat * 1.15))
            it = v3_add((bp[0], deck_y - 0.8, bp[2]), v3_scale(right, inner_lat))
            add_beam(bm, ib, it, 0.36, 0.36, m["wood_timber"])

        # Top cap beam & mid horizontal ledger beam
        add_beam(
            bm,
            v3_add(top_l, v3_scale(right, -0.4)),
            v3_add(top_r, v3_scale(right, 0.4)),
            0.52,
            0.48,
            m["wood_timber"],
        )
        mid_l = v3_scale(v3_add(bot_l, top_l), 0.5)
        mid_r = v3_scale(v3_add(bot_r, top_r), 0.5)
        add_beam(bm, mid_l, mid_r, 0.34, 0.34, m["wood_timber"])

        # Upper & lower X-bracing diagonals
        add_beam(bm, bot_l, mid_r, 0.24, 0.24, m["wood_plank"])
        add_beam(bm, bot_r, mid_l, 0.24, 0.24, m["wood_plank"])
        add_beam(bm, mid_l, top_r, 0.24, 0.24, m["wood_plank"])
        add_beam(bm, mid_r, top_l, 0.24, 0.24, m["wood_plank"])

        # Guardrail side posts at each bent
        for side_s in (-1.0, 1.0):
            lat = side_s * (hw - 0.25)
            p_base = v3_add((bp[0], deck_y, bp[2]), v3_scale(right, lat))
            p_top = v3_add((bp[0], deck_y + 0.92, bp[2]), v3_scale(right, lat))
            add_beam(bm, p_base, p_top, 0.24, 0.24, m["wood_timber"])

    finalize_mesh("Collider_Western_TrestleBridge", bm, root, mats, smooth=False)


def add_western_building(
    bm: bmesh.types.BMesh,
    center_xz: tuple[float, float],
    yaw_rad: float,
    w: float,
    d: float,
    h: float,
    parapet_h: float,
    m: dict[str, int],
    *,
    kind: str,
) -> None:
    """Build a charming stylized Old West false-front building with porch, windows & details.

    Local space: front facade faces +Z (so porch extends toward +Z), width along X, depth along Z.
    """
    cx, cz = center_xz

    def pt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        rx, ry, rz = rot_y_gltf((lx, ly, lz), yaw_rad)
        return (cx + rx, ry, cz + rz)

    # Main clapboard building volume
    body_mat = m["wood_plank"] if kind != "sheriff" else m["wood_timber"]
    add_box(bm, pt(0.0, h * 0.5, 0.0), (w, h, d), body_mat, yaw_rad=yaw_rad)

    # Stepped / peaked Western False-Front Facade wall at +d/2
    fz = d * 0.5 + 0.22
    add_box(bm, pt(0.0, parapet_h * 0.5, fz), (w + 0.4, parapet_h, 0.45), m["wood_pale"], yaw_rad=yaw_rad)
    # Raised center pediment crest on Saloon & Sheriff
    if kind in ("saloon", "sheriff"):
        crest_h = 1.4 if kind == "saloon" else 1.0
        add_box(
            bm,
            pt(0.0, parapet_h + crest_h * 0.5, fz),
            (w * 0.56, crest_h, 0.52),
            m["wood_plank"],
            yaw_rad=yaw_rad,
        )
        # Crown cornice trim
        add_box(
            bm,
            pt(0.0, parapet_h + crest_h + 0.14, fz + 0.12),
            (w * 0.62, 0.26, 0.72),
            m["wood_timber"],
            yaw_rad=yaw_rad,
        )
    else:
        add_box(bm, pt(0.0, parapet_h + 0.16, fz + 0.12), (w + 0.8, 0.30, 0.76), m["wood_timber"], yaw_rad=yaw_rad)

    # Pitched shingle gable roof behind the false front
    roof_rise = 1.6 if kind != "store" else 1.2
    slope_w = math.hypot(w * 0.52, roof_rise)
    slope_ang = math.atan2(roof_rise, w * 0.52)
    for side_s in (-1.0, 1.0):
        # Build roof slope quad using transformed vertices
        x_eave = side_s * (w * 0.54)
        z0, z1 = -d * 0.54, d * 0.50
        v0 = bm.verts.new(w2b_vec(pt(0.0, h + roof_rise, z0)))
        v1 = bm.verts.new(w2b_vec(pt(0.0, h + roof_rise, z1)))
        v2 = bm.verts.new(w2b_vec(pt(x_eave, h - 0.1, z1)))
        v3 = bm.verts.new(w2b_vec(pt(x_eave, h - 0.1, z0)))
        if side_s > 0:
            add_face_safe(bm, [v0, v1, v2, v3], m["roof_shingle"])
        else:
            add_face_safe(bm, [v1, v0, v3, v2], m["roof_shingle"])
        # Gable rear triangle
        vg0 = bm.verts.new(w2b_vec(pt(0.0, h + roof_rise, -d * 0.5)))
        vg1 = bm.verts.new(w2b_vec(pt(side_s * w * 0.5, h, -d * 0.5)))
        vg2 = bm.verts.new(w2b_vec(pt(0.0, h, -d * 0.5)))
        add_face_safe(bm, [vg0, vg1, vg2] if side_s < 0 else [vg0, vg2, vg1], body_mat)
    _ = (slope_w, slope_ang)

    # Raised wooden boardwalk porch in front
    porch_d = 2.6 if kind == "saloon" else 2.2
    porch_z = fz + porch_d * 0.5 + 0.15
    add_box(bm, pt(0.0, 0.24, porch_z), (w + 0.6, 0.48, porch_d), m["wood_timber"], yaw_rad=yaw_rad)

    # Porch columns & overhang roof
    porch_h = 3.2
    post_count = 4 if w >= 10.0 else 3
    for i in range(post_count):
        lx = -w * 0.46 + (w * 0.92) * (i / (post_count - 1))
        add_beam(
            bm,
            pt(lx, 0.48, fz + porch_d - 0.15),
            pt(lx, porch_h, fz + porch_d - 0.15),
            0.24,
            0.24,
            m["wood_timber"],
        )

    if kind == "store":
        # Striped red-and-cream frontier awning over General Store porch
        stripes = 7
        sw = (w + 0.4) / stripes
        for i in range(stripes):
            lx = -(w + 0.4) * 0.5 + (i + 0.5) * sw
            smat = m["awning_red"] if i % 2 == 0 else m["awning_cream"]
            add_box(
                bm,
                pt(lx, porch_h + 0.22, porch_z),
                (sw - 0.02, 0.16, porch_d + 0.35),
                smat,
                yaw_rad=yaw_rad,
                pitch_rad=math.radians(12.0),
            )
    else:
        add_box(
            bm,
            pt(0.0, porch_h + 0.18, porch_z),
            (w + 0.8, 0.24, porch_d + 0.4),
            m["roof_shingle"],
            yaw_rad=yaw_rad,
            pitch_rad=math.radians(8.0),
        )

    # Saloon 2nd-story wooden balcony rail & swinging batwing doors
    if kind == "saloon":
        bal_y = porch_h + 0.35
        bal_z = fz + porch_d - 0.15
        add_beam(bm, pt(-w * 0.46, bal_y + 0.85, bal_z), pt(w * 0.46, bal_y + 0.85, bal_z), 0.22, 0.20, m["wood_pale"])
        for i in range(7):
            lx = -w * 0.44 + (w * 0.88) * (i / 6.0)
            add_beam(bm, pt(lx, bal_y, bal_z), pt(lx, bal_y + 0.85, bal_z), 0.14, 0.14, m["wood_pale"])
        # Swinging saloon doors (warm timber)
        for sx_s in (-1.0, 1.0):
            add_box(bm, pt(sx_s * 0.52, 1.55, fz + 0.26), (0.86, 1.45, 0.14), m["awning_red"], yaw_rad=yaw_rad)
        # Golden sign plaque on false front
        add_box(bm, pt(0.0, parapet_h - 0.65, fz + 0.30), (w * 0.66, 0.95, 0.16), m["wood_timber"], yaw_rad=yaw_rad)
        add_box(bm, pt(0.0, parapet_h - 0.65, fz + 0.38), (w * 0.58, 0.62, 0.10), m["gold_ore"], yaw_rad=yaw_rad)
    elif kind == "sheriff":
        # Prominent 6-point Golden Sheriff Star emblem mounted on false front!
        star_y = parapet_h - 0.35
        star_z = fz + 0.34
        for rot_deg in (0.0, 45.0):
            # Overlapping diamond boxes form an unmistakable bright gold star
            rad = math.radians(rot_deg)
            c, s = math.cos(rad), math.sin(rad)
            sz = 0.72
            pts_l = [(-sz, -sz), (sz, -sz), (sz, sz), (-sz, sz)]
            v_front = [bm.verts.new(w2b_vec(pt(x * c - y * s, star_y + x * s + y * c, star_z + 0.12))) for x, y in pts_l]
            v_back = [bm.verts.new(w2b_vec(pt(x * c - y * s, star_y + x * s + y * c, star_z))) for x, y in pts_l]
            add_face_safe(bm, v_front, m["gold_ore"])
            add_face_safe(bm, list(reversed(v_back)), m["gold_ore"])
            for k in range(4):
                kn = (k + 1) % 4
                add_face_safe(bm, [v_back[k], v_back[kn], v_front[kn], v_front[k]], m["gold_ore"])
        # Jail barred window on left wall
        add_box(bm, pt(-w * 0.5 - 0.08, 2.4, 0.0), (0.16, 1.3, 1.5), m["mine_void"], yaw_rad=yaw_rad)
        for bz in (-0.42, 0.0, 0.42):
            add_beam(bm, pt(-w * 0.5 - 0.14, 1.75, bz), pt(-w * 0.5 - 0.14, 3.05, bz), 0.08, 0.08, m["iron_dark"])
        # Front door
        add_box(bm, pt(0.0, 1.55, fz + 0.24), (1.4, 2.3, 0.16), m["wood_plank"], yaw_rad=yaw_rad)
    elif kind == "blacksmith":
        # Tapered redrock stone chimney stack on side
        add_cylinder(bm, pt(w * 0.5 + 0.85, 0.0, -0.8), 1.05, 0.65, h + 3.0, 6, m["terracotta_deep"])
        add_box(bm, pt(0.0, 1.5, fz + 0.24), (1.8, 2.2, 0.16), m["wood_timber"], yaw_rad=yaw_rad)
    else:
        # General Store front doorway + signboard
        add_box(bm, pt(0.0, 1.55, fz + 0.24), (1.6, 2.3, 0.16), m["wood_timber"], yaw_rad=yaw_rad)
        add_box(bm, pt(0.0, parapet_h - 0.75, fz + 0.30), (w * 0.68, 0.90, 0.16), m["awning_red"], yaw_rad=yaw_rad)
        add_box(bm, pt(0.0, parapet_h - 0.75, fz + 0.38), (w * 0.58, 0.54, 0.08), m["awning_cream"], yaw_rad=yaw_rad)

    # Warm glowing amber multi-pane front windows
    win_offsets = [-w * 0.30, w * 0.30]
    for wx in win_offsets:
        add_box(bm, pt(wx, 1.85, fz + 0.24), (1.65, 1.35, 0.14), m["wood_timber"], yaw_rad=yaw_rad)
        add_box(bm, pt(wx, 1.85, fz + 0.29), (1.35, 1.05, 0.08), m["lantern_glow"], yaw_rad=yaw_rad)
    if h >= 6.0:
        for wx in (-w * 0.30, 0.0, w * 0.30):
            add_box(bm, pt(wx, 4.95, fz + 0.24), (1.45, 1.45, 0.14), m["wood_timber"], yaw_rad=yaw_rad)
            add_box(bm, pt(wx, 4.95, fz + 0.29), (1.15, 1.15, 0.08), m["lantern_glow"], yaw_rad=yaw_rad)

    # Hitching rail & wooden barrels beside the boardwalk
    hz = fz + porch_d + 1.1
    add_beam(bm, pt(-w * 0.34, 0.0, hz), pt(-w * 0.34, 1.15, hz), 0.16, 0.16, m["wood_timber"])
    add_beam(bm, pt(-w * 0.10, 0.0, hz), pt(-w * 0.10, 1.15, hz), 0.16, 0.16, m["wood_timber"])
    add_beam(bm, pt(-w * 0.38, 1.05, hz), pt(-w * 0.06, 1.05, hz), 0.14, 0.14, m["wood_pale"])
    # Pair of wooden frontier barrels on right porch corner
    add_cylinder(bm, pt(w * 0.42, 0.48, porch_z + 0.35), 0.40, 0.38, 0.95, 8, m["wood_plank"])
    add_cylinder(bm, pt(w * 0.42, 0.85, porch_z + 0.35), 0.43, 0.43, 0.10, 8, m["iron_dark"])


def build_frontier_town(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build Western Frontier Town around (-95, +95): Saloon, General Store, Sheriff, Blacksmith, Welcome Arch."""
    bm = bmesh.new()

    # Main street runs NE (-77,77) -> SW (-112,112).
    # Yaw such that local +Z faces SE (+1, +1) -> yaw = +45 deg; facing NW (-1, -1) -> yaw = -135 deg
    yaw_se = math.radians(45.0)
    yaw_nw = math.radians(-135.0)

    # 1. Wooden Saloon (NW side of Main Street, facing SE)
    add_western_building(bm, (-101.0, 81.0), yaw_se, 12.2, 8.2, 6.8, 8.6, m, kind="saloon")

    # 2. General Store (SE side of Main Street, facing NW)
    add_western_building(bm, (-81.0, 101.0), yaw_nw, 11.4, 7.8, 5.6, 7.4, m, kind="store")

    # 3. Sheriff Outpost (NW side, SW of Saloon, facing SE)
    add_western_building(bm, (-114.0, 94.0), yaw_se, 8.6, 6.8, 4.8, 6.4, m, kind="sheriff")

    # 4. Assay & Blacksmith Cabin (SE side, NE of General Store, facing NW)
    add_western_building(bm, (-69.0, 89.0), yaw_nw, 7.6, 6.4, 4.5, 5.8, m, kind="blacksmith")

    # 5. Tall Timber Frontier Welcome Arch straddling Main Street NE entrance at (-77, +77)
    ax, az = -77.0, 77.0
    # Perpendicular to Main Street SW (-0.707, +0.707) is (+0.707, +0.707)
    px, pz = 0.7071, 0.7071
    arch_hw = 8.4  # 16.8m clear width!
    arch_h = 8.6
    for s in (-1.0, 1.0):
        bx, bz = ax + px * s * arch_hw, az + pz * s * arch_hw
        # Twin heavy braced log posts on each side
        add_cylinder(bm, (bx - 0.65 * pz, 0.0, bz + 0.65 * px), 0.42, 0.34, arch_h, 8, m["wood_timber"])
        add_cylinder(bm, (bx + 0.65 * pz, 0.0, bz - 0.65 * px), 0.42, 0.34, arch_h, 8, m["wood_timber"])
        # Stone base plinth
        add_cylinder(bm, (bx, 0.0, bz), 1.25, 1.05, 0.9, 6, m["terracotta_deep"])
        # Diagonal knee brace up to overhead crossbeam
        add_beam(
            bm,
            (bx, arch_h - 2.6, bz),
            (ax + px * s * (arch_hw - 2.8), arch_h - 0.3, az + pz * s * (arch_hw - 2.8)),
            0.30,
            0.30,
            m["wood_plank"],
        )
        # Warm glowing corner lantern hanging under arch
        lx, lz = ax + px * s * (arch_hw - 1.4), az + pz * s * (arch_hw - 1.4)
        add_box(bm, (lx, arch_h - 1.15, lz), (0.65, 0.85, 0.65), m["lantern_glow"], yaw_rad=yaw_se)

    # Overhead heavy timber signboard beam
    add_beam(
        bm,
        (ax - px * (arch_hw + 0.8), arch_h, az - pz * (arch_hw + 0.8)),
        (ax + px * (arch_hw + 0.8), arch_h, az + pz * (arch_hw + 0.8)),
        0.55,
        0.55,
        m["wood_timber"],
    )
    add_box(bm, (ax, arch_h + 0.85, az), (9.6, 1.35, 0.48), m["wood_plank"], yaw_rad=math.radians(-45.0))
    add_box(bm, (ax, arch_h + 0.85, az), (8.6, 0.85, 0.56), m["gold_ore"], yaw_rad=math.radians(-45.0))

    finalize_mesh("Collider_Western_FrontierTown", bm, root, mats, smooth=False)


def build_water_tower_and_windmill(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build iconic Old West Wooden Water Tower and 12-Blade Ranch Windmill."""
    # --- 1. Tall Wooden Water Tower at (-78, 0, +114) ---
    bm_wt = bmesh.new()
    wx, wz = -78.0, 114.0
    plat_y = 9.2
    leg_bot = 2.6
    leg_top = 1.9

    legs_b = []
    legs_t = []
    for sx in (-1.0, 1.0):
        for sz in (-1.0, 1.0):
            pb = (wx + sx * leg_bot, 0.0, wz + sz * leg_bot)
            pt = (wx + sx * leg_top, plat_y, wz + sz * leg_top)
            legs_b.append(pb)
            legs_t.append(pt)
            add_beam(bm_wt, pb, pt, 0.36, 0.36, m["wood_timber"])

    # Horizontal girts & X-bracing on all 4 faces
    face_pairs = [(0, 1), (1, 3), (3, 2), (2, 0)]
    for i, j in face_pairs:
        m0 = v3_scale(v3_add(legs_b[i], legs_t[i]), 0.5)
        m1 = v3_scale(v3_add(legs_b[j], legs_t[j]), 0.5)
        add_beam(bm_wt, m0, m1, 0.24, 0.24, m["wood_timber"])
        add_beam(bm_wt, legs_b[i], m1, 0.20, 0.20, m["wood_plank"])
        add_beam(bm_wt, legs_b[j], m0, 0.20, 0.20, m["wood_plank"])
        add_beam(bm_wt, m0, legs_t[j], 0.20, 0.20, m["wood_plank"])
        add_beam(bm_wt, m1, legs_t[i], 0.20, 0.20, m["wood_plank"])

    # Timber tank deck platform
    add_box(bm_wt, (wx, plat_y + 0.22, wz), (5.6, 0.44, 5.6), m["wood_timber"])
    # Wooden stave tank cylinder + 4 iron tension hoops
    tank_y = plat_y + 0.44
    tank_h = 5.4
    add_cylinder(bm_wt, (wx, tank_y, wz), 2.55, 2.55, tank_h, 14, m["wood_plank"])
    for h_frac in (0.14, 0.38, 0.64, 0.88):
        add_cylinder(bm_wt, (wx, tank_y + tank_h * h_frac, wz), 2.63, 2.63, 0.14, 14, m["iron_dark"], cap_bot=False, cap_top=False)
    # Conical shingled roof + iron finial
    roof_y = tank_y + tank_h
    add_cylinder(bm_wt, (wx, roof_y, wz), 3.15, 0.0, 2.7, 14, m["roof_shingle"])
    add_cylinder(bm_wt, (wx, roof_y + 2.5, wz), 0.14, 0.04, 1.0, 6, m["iron_dark"])
    # Hinged water-fill spout pipe pointing NW toward street
    add_beam(bm_wt, (wx - 2.3, tank_y + 1.2, wz - 1.2), (wx - 4.4, tank_y + 2.8, wz - 2.4), 0.34, 0.34, m["iron_dark"])

    finalize_mesh("Collider_Western_WaterTower", bm_wt, root, mats, smooth=False)

    # --- 2. Spinning-Blade Ranch Windmill at (-116, 0, +72) ---
    bm_wm = bmesh.new()
    mx, mz = -116.0, 72.0
    tower_h = 15.6
    b_rad, t_rad = 2.4, 0.65

    w_bot = []
    w_top = []
    for sx in (-1.0, 1.0):
        for sz in (-1.0, 1.0):
            pb = (mx + sx * b_rad, 0.0, mz + sz * b_rad)
            pt = (mx + sx * t_rad, tower_h, mz + sz * t_rad)
            w_bot.append(pb)
            w_top.append(pt)
            add_beam(bm_wm, pb, pt, 0.28, 0.28, m["wood_timber"])

    # 3 tiers of lattice X-bracing
    tiers = [0.0, 0.33, 0.66, 1.0]
    for k in range(3):
        f0, f1 = tiers[k], tiers[k + 1]
        for i, j in face_pairs:
            p00 = v3_add(v3_scale(w_bot[i], 1.0 - f0), v3_scale(w_top[i], f0))
            p01 = v3_add(v3_scale(w_bot[j], 1.0 - f0), v3_scale(w_top[j], f0))
            p10 = v3_add(v3_scale(w_bot[i], 1.0 - f1), v3_scale(w_top[i], f1))
            p11 = v3_add(v3_scale(w_bot[j], 1.0 - f1), v3_scale(w_top[j], f1))
            add_beam(bm_wm, p10, p11, 0.18, 0.18, m["wood_timber"])
            add_beam(bm_wm, p00, p11, 0.14, 0.14, m["wood_plank"])
            add_beam(bm_wm, p01, p10, 0.14, 0.14, m["wood_plank"])

    # Top maintenance platform & iron gearbox hub
    add_box(bm_wm, (mx, tower_h + 0.16, mz), (2.2, 0.28, 2.2), m["wood_pale"])
    hub_y = tower_h + 0.85
    rotor_yaw = math.radians(38.0)  # Faces SE toward Frontier Town & City
    add_box(bm_wm, (mx, hub_y, mz), (0.9, 0.9, 1.7), m["iron_dark"], yaw_rad=rotor_yaw)

    def wm_pt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        rx, ry, rz = rot_y_gltf((lx, ly, lz), rotor_yaw)
        return (mx + rx, hub_y + ry, mz + rz)

    # Tail vane boom + red-and-cream painted fin (-Z behind hub)
    add_beam(bm_wm, wm_pt(0.0, 0.0, -0.7), wm_pt(0.0, 0.2, -4.1), 0.18, 0.18, m["iron_dark"])
    add_box(bm_wm, wm_pt(0.0, 0.35, -3.5), (0.14, 1.55, 2.1), m["awning_red"], yaw_rad=rotor_yaw)
    add_box(bm_wm, wm_pt(0.0, 0.35, -3.5), (0.18, 0.55, 1.5), m["awning_cream"], yaw_rad=rotor_yaw)

    # Iconic 12-blade circular galvanized metal rotor wheel (+Z in front of hub)
    wheel_z = 1.25
    add_beam(bm_wm, wm_pt(0.0, 0.0, 0.5), wm_pt(0.0, 0.0, wheel_z + 0.35), 0.26, 0.26, m["iron_dark"])
    blade_count = 12
    r_inner = 0.85
    r_outer = 3.25
    for i in range(blade_count):
        ang = (i / blade_count) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        # Tangential direction in XY plane of wheel
        tx, ty = -sa, ca
        # Spoke strut every 2nd blade
        if i % 2 == 0:
            add_beam(
                bm_wm,
                wm_pt(0.0, 0.0, wheel_z),
                wm_pt(ca * r_outer, sa * r_outer, wheel_z),
                0.10,
                0.10,
                m["iron_dark"],
            )
        # Pitched metallic windmill blade quad (thick thin prism via 2-sided quad + thickness)
        w_in, w_out = 0.18, 0.58
        pitch_dz = 0.22
        v0 = bm_wm.verts.new(w2b_vec(wm_pt(ca * r_inner - tx * w_in, sa * r_inner - ty * w_in, wheel_z - pitch_dz * 0.5)))
        v1 = bm_wm.verts.new(w2b_vec(wm_pt(ca * r_inner + tx * w_in, sa * r_inner + ty * w_in, wheel_z + pitch_dz * 0.5)))
        v2 = bm_wm.verts.new(w2b_vec(wm_pt(ca * r_outer + tx * w_out, sa * r_outer + ty * w_out, wheel_z + pitch_dz)))
        v3 = bm_wm.verts.new(w2b_vec(wm_pt(ca * r_outer - tx * w_out, sa * r_outer - ty * w_out, wheel_z - pitch_dz)))
        add_face_safe(bm_wm, [v0, v1, v2, v3], m["iron_bright"])
        add_face_safe(bm_wm, [v3, v2, v1, v0], m["iron_bright"])

    # Outer & inner circular reinforcement rims of rotor wheel
    for rim_r in (1.35, r_outer - 0.12):
        for i in range(blade_count):
            a0 = (i / blade_count) * math.tau
            a1 = ((i + 1) / blade_count) * math.tau
            add_beam(
                bm_wm,
                wm_pt(math.cos(a0) * rim_r, math.sin(a0) * rim_r, wheel_z),
                wm_pt(math.cos(a1) * rim_r, math.sin(a1) * rim_r, wheel_z),
                0.09,
                0.09,
                m["iron_dark"],
            )

    finalize_mesh("Collider_Western_Windmill", bm_wm, root, mats, smooth=False, recalc_normals=False)


def build_corral_fences(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build split-rail wooden ranch corral fences with wide open gateways."""
    bm = bmesh.new()

    def add_fence_run(p0: tuple[float, float], p1: tuple[float, float]) -> None:
        dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        posts = max(2, int(round(dist / 4.4)) + 1)
        for i in range(posts):
            t = i / (posts - 1)
            x = p0[0] + (p1[0] - p0[0]) * t
            z = p0[1] + (p1[1] - p0[1]) * t
            add_beam(bm, (x, 0.0, z), (x, 1.55, z), 0.22, 0.22, m["wood_timber"])
        for ry in (0.62, 1.26):
            add_beam(bm, (p0[0], ry, p0[1]), (p1[0], ry, p1[1]), 0.14, 0.16, m["wood_pale"])

    # SE Ranch Corral around (-66, 104) with open W & S gateways
    add_fence_run((-72.0, 99.0), (-60.0, 99.0))
    add_fence_run((-60.0, 99.0), (-60.0, 109.0))
    add_fence_run((-60.0, 109.0), (-65.0, 109.0))
    add_fence_run((-72.0, 109.0), (-72.0, 104.0))

    # NW Windmill Corral around (-110, 62) with open E gateway
    add_fence_run((-116.0, 57.0), (-105.0, 57.0))
    add_fence_run((-116.0, 57.0), (-116.0, 66.0))
    add_fence_run((-116.0, 66.0), (-106.0, 66.0))

    # Roadside split-rail accents framing Main Street SW approach
    add_fence_run((-103.0, 114.0), (-93.0, 108.0))
    add_fence_run((-86.0, 74.0), (-94.0, 68.0))

    finalize_mesh("Collider_Western_CorralFences", bm, root, mats, smooth=False)


def build_gold_mine_and_cart(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build the timber-framed Gold Mine Entrance on Tier-1 terrace + gleaming gold Mine Cart."""
    bm = bmesh.new()

    mx, my, mz = -150.0, 10.5, 101.0
    yaw = math.radians(45.0)  # Faces NE (+X, -Z)? Wait: let's check rot_y_gltf((0,0,1), yaw): (sin, 0, cos)
    # To face NE (+0.707, -0.707), we want local +Z -> (+0.707, -0.707), so sin(yaw)=+0.707, cos(yaw)=-0.707 => yaw = 135 deg!
    yaw = math.radians(135.0)

    def pt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        rx, ry, rz = rot_y_gltf((lx, ly, lz), yaw)
        return (mx + rx, my + ry, mz + rz)

    # Recessed dark rock & tunnel box set into the Tier-2 cliff wall behind Tier 1
    add_box(bm, pt(0.0, 2.35, -1.6), (5.6, 4.7, 3.6), m["terracotta_deep"], yaw_rad=yaw)
    add_box(bm, pt(0.0, 2.05, 0.12), (3.8, 3.9, 0.55), m["mine_void"], yaw_rad=yaw)

    # Heavy squared timber portal frames (2 sets projecting forward)
    for fz in (0.35, 1.55):
        add_beam(bm, pt(-2.25, 0.0, fz), pt(-2.05, 4.35, fz), 0.48, 0.48, m["wood_timber"])
        add_beam(bm, pt(2.25, 0.0, fz), pt(2.05, 4.35, fz), 0.48, 0.48, m["wood_timber"])
        add_beam(bm, pt(-2.65, 4.45, fz), pt(2.65, 4.45, fz), 0.54, 0.54, m["wood_timber"])
        # Diagonal knee braces
        add_beam(bm, pt(-2.10, 3.1, fz), pt(-1.15, 4.25, fz), 0.28, 0.28, m["wood_plank"])
        add_beam(bm, pt(2.10, 3.1, fz), pt(1.15, 4.25, fz), 0.28, 0.28, m["wood_plank"])

    # Overhead lagging roof beams connecting front & back portal frames
    for lx in (-2.0, -1.0, 0.0, 1.0, 2.0):
        add_beam(bm, pt(lx, 4.82, 0.10), pt(lx, 4.82, 1.80), 0.34, 0.26, m["wood_plank"])

    # Timber signboard & golden emblem above portal
    add_box(bm, pt(0.0, 5.45, 1.65), (4.6, 0.95, 0.26), m["wood_plank"], yaw_rad=yaw)
    add_box(bm, pt(0.0, 5.45, 1.80), (3.6, 0.50, 0.12), m["gold_ore"], yaw_rad=yaw)

    # Two warm glowing mine lanterns hanging from front portal beam
    for sx in (-1.55, 1.55):
        add_beam(bm, pt(sx, 4.25, 1.55), pt(sx, 3.65, 1.55), 0.08, 0.08, m["iron_dark"])
        add_box(bm, pt(sx, 3.35, 1.55), (0.48, 0.62, 0.48), m["lantern_glow"], yaw_rad=yaw)

    # Short mine spur track & wooden crossties leading out of the tunnel
    for tz in (0.6, 1.5, 2.4, 3.3, 4.2, 5.1, 6.0):
        add_beam(bm, pt(-1.35, 0.06, tz), pt(1.35, 0.06, tz), 0.28, 0.10, m["wood_timber"])
    for rx in (-0.82, 0.82):
        add_beam(bm, pt(rx, 0.16, 0.2), pt(rx, 0.16, 6.4), 0.14, 0.14, m["iron_dark"])

    # Stylized Mine Cart parked on spur rails heaped with gleaming gold nuggets!
    cart_z = 3.8
    # Lower axle chassis
    add_box(bm, pt(0.0, 0.48, cart_z), (1.75, 0.22, 2.3), m["iron_dark"], yaw_rad=yaw)
    # 4 iron wheels
    for wx in (-0.86, 0.86):
        for wz_off in (-0.72, 0.72):
            add_box(bm, pt(wx, 0.36, cart_z + wz_off), (0.18, 0.46, 0.46), m["iron_bright"], yaw_rad=yaw)
    # Flared mine-cart hopper body
    add_box(bm, pt(0.0, 1.08, cart_z), (1.85, 0.96, 2.45), m["wood_plank"], yaw_rad=yaw)
    add_box(bm, pt(0.0, 1.58, cart_z), (2.02, 0.16, 2.62), m["iron_dark"], yaw_rad=yaw)
    # Gleaming gold ore mound inside cart + ore pile beside portal
    for gx, gy, gz, gr in [
        (-0.35, 1.72, cart_z - 0.35, (0.48, 0.38, 0.45)),
        (0.32, 1.76, cart_z + 0.25, (0.52, 0.42, 0.48)),
        (0.0, 1.88, cart_z - 0.05, (0.44, 0.36, 0.44)),
        (3.4, 0.55, 2.2, (1.05, 0.65, 0.95)),
        (3.1, 1.05, 2.0, (0.55, 0.42, 0.52)),
    ]:
        add_faceted_rock(bm, pt(gx, gy, gz), gr, m["gold_ore"], seed=gx * 3.1 + gz)

    finalize_mesh("Collider_Western_GoldMine", bm, root, mats, smooth=False)


def build_mine_cart_rails(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
    rails_spec: list[dict[str, Any]],
) -> None:
    """Build smooth Mine-Cart Iron Grind Rails (`Rail_Western_01..03`) with timber trestle pylons."""
    for rail in rails_spec:
        bm = bmesh.new()
        ctrl = [tuple(p) for p in rail["points"]]
        pts = sample_open_spline(ctrl, subdivs=5)
        n = len(pts)

        # Twin-flange stylized iron grind rail (6-sided smooth iron crown + dark iron web)
        radial_segs = 6
        radius = 0.26
        rings: list[list[bmesh.types.BMVert]] = []
        up_ref = (0.0, 1.0, 0.0)

        for i in range(n):
            p_prev = pts[max(0, i - 1)]
            p_next = pts[min(n - 1, i + 1)]
            tang = v3_norm(v3_sub(p_next, p_prev), (0.0, 0.0, -1.0))
            side = v3_cross(tang, up_ref)
            if v3_len(side) < 1e-4:
                side = v3_cross(tang, (1.0, 0.0, 0.0))
            side = v3_norm(side)
            up = v3_norm(v3_cross(side, tang))

            ring = []
            for k in range(radial_segs):
                ang = (k / radial_segs) * math.tau
                ca, sa = math.cos(ang), math.sin(ang)
                off = v3_add(v3_scale(side, ca * radius), v3_scale(up, sa * radius))
                ring.append(bm.verts.new(w2b_vec(v3_add(pts[i], off))))
            rings.append(ring)

        for i in range(n - 1):
            for k in range(radial_segs):
                kn = (k + 1) % radial_segs
                # Bright metallic top rail crown, dark iron underside
                mat_i = m["iron_bright"] if k in (1, 2) else m["iron_dark"]
                add_face_safe(bm, [rings[i][k], rings[i + 1][k], rings[i + 1][kn], rings[i][kn]], mat_i)

        # End caps
        add_face_safe(bm, list(reversed(rings[0])), m["iron_dark"])
        add_face_safe(bm, rings[-1], m["iron_dark"])

        # Wooden crosstie collars spaced along the rail
        for i in range(0, n, 3):
            p_prev = pts[max(0, i - 1)]
            p_next = pts[min(n - 1, i + 1)]
            tang = v3_norm(v3_sub(p_next, p_prev), (0.0, 0.0, -1.0))
            side = v3_norm(v3_cross(tang, up_ref))
            c = pts[i]
            a = v3_add((c[0], c[1] - 0.30, c[2]), v3_scale(side, -0.72))
            b = v3_add((c[0], c[1] - 0.30, c[2]), v3_scale(side, 0.72))
            add_beam(bm, a, b, 0.24, 0.18, m["wood_timber"])

        # Sturdy timber support posts at control points reaching down to ground/mesa
        for cp, base_y in zip(ctrl, rail["support_base_y"]):
            if cp[1] - base_y > 0.6:
                add_cylinder(
                    bm,
                    (cp[0], base_y, cp[2]),
                    0.34,
                    0.24,
                    cp[1] - base_y - 0.25,
                    6,
                    m["wood_timber"],
                )

        finalize_mesh(rail["node"], bm, root, mats, smooth=True)


def build_boost_pads(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
    pads_spec: list[dict[str, Any]],
) -> None:
    """Build glowing Western bronze-and-gold Boost Pads (`BoostPad_Western_01..06`)."""
    for pad in pads_spec:
        bm = bmesh.new()
        pos = tuple(pad["position"])
        sx, sy, sz = pad["size"]
        yaw = math.radians(pad["yaw_deg"])

        # Outer bronze frame
        add_box(bm, pos, (sx, sy, sz), m["boost_frame"], yaw_rad=yaw)
        # Inner glowing amber pad surface
        add_box(bm, (pos[0], pos[1] + sy * 0.25, pos[2]), (sx * 0.80, sy * 0.75, sz * 0.86), m["boost_gold"], yaw_rad=yaw)

        # 3 raised bright chevron bars along local Z
        for frac in (-0.28, 0.0, 0.28):
            off = rot_y_gltf((0.0, sy * 0.58, sz * frac), yaw)
            add_box(bm, v3_add(pos, off), (sx * 0.58, sy * 0.35, sz * 0.13), m["lantern_glow"], yaw_rad=yaw)

        finalize_mesh(pad["node"], bm, root, mats, smooth=False)


def build_ramps(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
    ramps_spec: list[dict[str, Any]],
) -> None:
    """Build stylized Western wooden launch ramps (`Ramp_Western_01..04`)."""
    for ramp in ramps_spec:
        bm = bmesh.new()
        pos = tuple(ramp["position"])
        size = tuple(ramp["size"])
        yaw = math.radians(ramp["yaw_deg"])
        add_wedge_ramp(bm, pos, size, yaw, m["wood_plank"], m["wood_timber"], m["boost_gold"])
        finalize_mesh(ramp["node"], bm, root, mats, smooth=False)


def build_flora_and_rocks(
    root: bpy.types.Object, mats: list[bpy.types.Material], m: dict[str, int]
) -> None:
    """Build stylized Saguaro Cacti with curved arms & blossoms + sculpted Redrock Boulder Clusters."""
    bm_cacti = bmesh.new()
    bm_rocks = bmesh.new()

    def add_saguaro(x: float, y: float, z: float, h: float, yaw_deg: float, arms: int, bloom: bool) -> None:
        r = 0.34 + h * 0.032
        # Main ribbed trunk + rounded cap (6-sided smooth for clean stylized silhouette)
        add_cylinder(bm_cacti, (x, y, z), r * 0.92, r, h * 0.88, 6, m["cactus_green"], cap_bot=False)
        add_cylinder(bm_cacti, (x, y + h * 0.88, z), r, r * 0.32, h * 0.12, 6, m["cactus_green"], cap_bot=False)
        if bloom:
            add_faceted_rock(bm_cacti, (x, y + h + 0.14, z), (0.30, 0.24, 0.30), m["cactus_flower"], seed=x + z)

        yaw = math.radians(yaw_deg)
        arm_specs = [
            (1.0, 0.44, 0.36, 0.95),
            (-1.0, 0.56, 0.30, 0.85),
            (0.4, 0.34, 0.26, 0.78),
        ]
        for idx in range(arms):
            side_s, y_frac, arm_h_frac, reach = arm_specs[idx]
            a_yaw = yaw + (0.0 if idx < 2 else math.radians(85.0))
            dx, _, dz = rot_y_gltf((side_s, 0.0, 0.0), a_yaw)
            ay = y + h * y_frac
            elbow = (x + dx * (r + reach), ay + 0.12, z + dz * (r + reach))
            tip = (elbow[0], elbow[1] + h * arm_h_frac, elbow[2])
            ar = r * 0.72
            add_beam(bm_cacti, (x + dx * r * 0.5, ay, z + dz * r * 0.5), elbow, ar * 1.45, ar * 1.45, m["cactus_green"])
            add_cylinder(bm_cacti, (elbow[0], elbow[1] - 0.12, elbow[2]), ar, ar * 0.86, h * arm_h_frac, 5, m["cactus_green"], cap_bot=False)
            add_cylinder(bm_cacti, (tip[0], tip[1] - 0.12, tip[2]), ar * 0.86, ar * 0.30, 0.30, 5, m["cactus_green"], cap_bot=False)

    # 18 Stylized Saguaro Cacti placed cleanly off roads/buildings/ramps
    cacti = [
        (-86.0, 0.04, 65.0, 5.6, 20.0, 2, True),
        (-66.0, 0.04, 78.0, 4.8, 110.0, 2, False),
        (-56.0, 0.04, 96.0, 6.2, 45.0, 3, True),
        (-54.0, 0.04, 126.0, 5.2, 160.0, 2, False),
        (-74.0, 0.04, 134.0, 5.8, 80.0, 2, True),
        (-96.0, 0.04, 120.0, 4.6, 15.0, 1, False),
        (-112.0, 0.04, 132.0, 6.4, 130.0, 3, True),
        (-125.0, 0.04, 162.0, 5.4, 60.0, 2, False),
        (-136.0, 0.04, 122.0, 5.0, 200.0, 2, True),
        (-118.0, 0.04, 82.0, 4.4, 90.0, 1, False),
        (-131.0, 0.04, 46.0, 6.0, 35.0, 3, True),
        (-110.0, 0.04, 46.0, 5.1, 145.0, 2, False),
        (-94.0, 0.04, 58.0, 4.5, 250.0, 2, True),
        (-154.0, 0.04, 48.0, 5.7, 70.0, 2, False),
        (-168.0, 0.04, 84.0, 5.3, 180.0, 2, True),
        (-140.0, 10.5, 90.0, 4.2, 40.0, 2, True),
        (-162.0, 23.0, 120.0, 4.6, 125.0, 2, False),
        (-152.0, 23.0, 124.0, 4.4, 15.0, 2, True),
    ]
    for c_spec in cacti:
        add_saguaro(*c_spec)

    # 24 Sculpted Redrock Boulder Clusters framing roads, mesas, corrals & arch legs
    boulders = [
        ((-88.0, 0.7, 68.0), (2.2, 1.3, 1.8), m["terracotta_base"], 0.2),
        ((-85.5, 0.5, 69.8), (1.3, 0.85, 1.2), m["ochre_strata"], 1.1),
        ((-61.0, 0.8, 86.0), (2.5, 1.5, 2.0), m["terracotta_deep"], 2.3),
        ((-59.0, 0.5, 88.5), (1.4, 0.9, 1.3), m["terracotta_base"], 3.4),
        ((-58.0, 0.9, 128.0), (2.8, 1.6, 2.3), m["ochre_strata"], 4.1),
        ((-84.0, 0.7, 124.0), (2.1, 1.2, 1.9), m["terracotta_base"], 0.8),
        ((-106.0, 0.9, 126.0), (2.6, 1.5, 2.2), m["terracotta_deep"], 1.7),
        ((-108.5, 0.6, 128.0), (1.5, 0.9, 1.4), m["sandstone_cream"], 2.9),
        ((-124.0, 1.0, 140.0), (2.8, 1.7, 2.5), m["terracotta_base"], 3.6),
        ((-134.0, 0.9, 114.0), (2.4, 1.4, 2.0), m["terracotta_deep"], 4.8),
        ((-122.0, 0.8, 102.0), (2.0, 1.2, 1.7), m["ochre_strata"], 5.2),
        ((-118.0, 0.6, 100.5), (1.2, 0.75, 1.1), m["terracotta_base"], 6.1),
        ((-132.0, 0.9, 60.0), (2.5, 1.6, 2.2), m["terracotta_deep"], 0.5),
        ((-115.0, 0.8, 48.0), (2.3, 1.3, 1.9), m["ochre_strata"], 1.4),
        ((-100.0, 0.7, 50.0), (1.9, 1.1, 1.6), m["terracotta_base"], 2.2),
        ((-146.0, 0.9, 72.0), (2.7, 1.6, 2.1), m["terracotta_deep"], 3.1),
        ((-166.0, 1.1, 92.0), (3.1, 1.9, 2.6), m["terracotta_base"], 4.4),
        ((-146.0, 11.2, 105.0), (1.8, 1.1, 1.5), m["ochre_strata"], 5.5),
        ((-156.0, 11.2, 84.0), (1.9, 1.1, 1.7), m["terracotta_deep"], 6.3),
        ((-166.0, 23.7, 146.0), (2.2, 1.2, 1.8), m["terracotta_base"], 0.9),
        ((-98.0, 12.6, 148.0), (1.9, 1.1, 1.6), m["sandstone_cream"], 1.8),
        ((-148.0, 12.6, 162.0), (2.1, 1.2, 1.8), m["ochre_strata"], 2.7),
        ((-72.0, 0.6, 110.0), (1.6, 0.9, 1.4), m["terracotta_base"], 3.9),
        ((-64.0, 0.6, 98.0), (1.5, 0.85, 1.3), m["sandstone_cream"], 4.6),
    ]
    for pos, rad, mat_i, sd in boulders:
        add_faceted_rock(bm_rocks, pos, rad, mat_i, seed=sd)

    finalize_mesh("Collider_Western_Cacti", bm_cacti, root, mats, smooth=True)
    finalize_mesh("Collider_Western_Boulders", bm_rocks, root, mats, smooth=False)


def build_machine_pads_and_updraft_visuals(
    root: bpy.types.Object,
    mats: list[bpy.types.Material],
    m: dict[str, int],
    item_spawns: list[dict[str, Any]],
    updrafts: list[dict[str, Any]],
) -> None:
    """Add crisp timber-and-gold platforms under machine_pads and sunlit dust rings for updrafts."""
    bm_pads = bmesh.new()
    for sp in item_spawns:
        if sp["category"] == "machine_pad":
            x, y, z = sp["position"]
            base_y = max(0.04, y - 0.5)
            add_cylinder(bm_pads, (x, base_y, z), 2.5, 2.2, 0.16, 10, m["wood_timber"])
            add_cylinder(bm_pads, (x, base_y + 0.16, z), 1.9, 1.8, 0.08, 10, m["gold_ore"])
    finalize_mesh("Collider_Western_MachinePads", bm_pads, root, mats, smooth=False)

    # Non-colliding visual thermal rings showing canyon updraft columns (continuous thin ribbon rings)
    bm_vfx = bmesh.new()
    for up in updrafts:
        ux, uy, uz = up["position"]
        rad = up["radius"] * 0.55
        h = up["height"]
        for ring_i in range(4):
            frac = (ring_i + 0.6) / 4.2
            ry = uy + h * frac
            rr = rad * (0.72 + 0.28 * math.sin(frac * math.pi))
            segs = 12
            v_bot = []
            v_top = []
            for k in range(segs):
                a = (k / segs) * math.tau + ring_i * 0.5
                ca, sa = math.cos(a), math.sin(a)
                v_bot.append(bm_vfx.verts.new(w2b(ux + ca * rr, ry, uz + sa * rr)))
                v_top.append(bm_vfx.verts.new(w2b(ux + ca * rr, ry + 0.34, uz + sa * rr)))
            for k in range(segs):
                kn = (k + 1) % segs
                add_face_safe(bm_vfx, [v_bot[k], v_bot[kn], v_top[kn], v_top[k]], m["thermal_ring"])
                add_face_safe(bm_vfx, [v_top[k], v_top[kn], v_bot[kn], v_bot[k]], m["thermal_ring"])
    finalize_mesh("VFX_Western_ThermalRings", bm_vfx, root, mats, smooth=True, recalc_normals=False)


def build_spawn_anchors(root: bpy.types.Object, item_spawns: list[dict[str, Any]]) -> None:
    """Create named Empty anchor nodes (`PatchSpawn_Western_01..NN`) at exact world coords."""
    for sp in item_spawns:
        empty = bpy.data.objects.new(sp["node"], None)
        empty.empty_display_type = "PLAIN_AXES"
        empty.empty_display_size = 1.0
        empty.location = w2b_vec(tuple(sp["position"]))
        bpy.context.scene.collection.objects.link(empty)
        empty.parent = root


# ---------------------------------------------------------------------------
# Gameplay Manifest Data (Exact World Coordinates in glTF +Y up)
# ---------------------------------------------------------------------------


def build_manifest_data() -> dict[str, Any]:
    boost_pads = [
        {
            "id": "western_main_street_ne",
            "node": "BoostPad_Western_01",
            "position": [-86.0, 0.16, 86.0],
            "size": [6.6, 0.20, 8.8],
            "yaw_deg": 45.0,
            "impulse": 24.0,
        },
        {
            "id": "western_main_street_sw",
            "node": "BoostPad_Western_02",
            "position": [-103.0, 0.16, 103.0],
            "size": [6.6, 0.20, 8.8],
            "yaw_deg": 45.0,
            "impulse": 24.0,
        },
        {
            "id": "western_north_pass",
            "node": "BoostPad_Western_03",
            "position": [-124.0, 0.16, 52.0],
            "size": [6.4, 0.20, 8.6],
            "yaw_deg": 170.0,
            "impulse": 25.0,
        },
        {
            "id": "western_canyon_switchback",
            "node": "BoostPad_Western_04",
            "position": [-177.2, 18.22, 118.0],
            "size": [5.8, 0.20, 8.2],
            "yaw_deg": 175.0,
            "impulse": 25.0,
        },
        {
            "id": "western_mesa_runway",
            "node": "BoostPad_Western_05",
            "position": [-161.5, 36.14, 146.5],
            "size": [7.0, 0.20, 9.2],
            "yaw_deg": -52.0,
            "impulse": 28.0,
        },
        {
            "id": "western_trestle_deck",
            "node": "BoostPad_Western_06",
            "position": [-116.0, 12.14, 146.5],
            "size": [4.4, 0.20, 8.4],
            "yaw_deg": 70.0,
            "impulse": 24.0,
        },
    ]

    ramps = [
        {
            "id": "western_summit_cliff_launcher",
            "node": "Ramp_Western_01",
            "position": [-153.5, 37.35, 139.5],
            "size": [10.2, 2.7, 11.8],
            "yaw_deg": -52.0,
            "launch_velocity": 25.0,
        },
        {
            "id": "western_town_canyon_ramp",
            "node": "Ramp_Western_02",
            "position": [-110.0, 1.35, 110.0],
            "size": [9.5, 2.5, 12.0],
            "yaw_deg": 135.0,
            "launch_velocity": 19.5,
        },
        {
            "id": "western_canyon_tier1_ramp",
            "node": "Ramp_Western_03",
            "position": [-156.5, 11.75, 98.0],
            "size": [8.4, 2.4, 11.0],
            "yaw_deg": 118.0,
            "launch_velocity": 20.5,
        },
        {
            "id": "western_east_gateway_ramp",
            "node": "Ramp_Western_04",
            "position": [-60.0, 1.25, 114.0],
            "size": [8.6, 2.3, 11.2],
            "yaw_deg": 86.0,
            "launch_velocity": 18.5,
        },
    ]

    rails = [
        {
            "id": "western_mine_canyon_rail",
            "node": "Rail_Western_01",
            "points": [
                [-145.0, 12.0, 94.0],
                [-139.0, 14.5, 76.0],
                [-122.0, 13.2, 60.0],
                [-106.0, 6.8, 70.0],
                [-94.0, 3.8, 84.0],
            ],
            "support_base_y": [10.5, 0.0, 0.0, 0.0, 0.0],
        },
        {
            "id": "western_trestle_rail",
            "node": "Rail_Western_02",
            "points": [
                [-85.0, 10.2, 135.2],
                [-97.0, 13.5, 142.2],
                [-115.2, 14.2, 149.0],
                [-135.2, 14.2, 156.2],
                [-151.0, 16.5, 160.2],
            ],
            "support_base_y": [6.5, 12.0, 12.0, 12.0, 12.0],
        },
        {
            "id": "western_mesa_rim_rail",
            "node": "Rail_Western_03",
            "points": [
                [-175.0, 24.6, 128.0],
                [-180.0, 30.8, 146.0],
                [-168.0, 37.4, 160.0],
                [-154.0, 37.4, 146.0],
            ],
            "support_base_y": [23.0, 0.0, 23.0, 36.0],
        },
    ]

    raw_spawns: list[tuple[list[float], str]] = [
        # Machine Pads (3)
        ([-95.0, 0.54, 95.0], "machine_pad"),
        ([-165.0, 36.54, 149.0], "machine_pad"),
        ([-143.0, 11.04, 93.0], "machine_pad"),
        # Breakable Western Loot Boxes (7)
        ([-107.0, 1.0, 75.0], "box"),       # Behind Saloon alley
        ([-78.0, 1.0, 114.0], "box"),       # Directly beneath Water Tower trestle
        ([-66.0, 1.0, 104.0], "box"),       # Inside SE Ranch Corral
        ([-116.0, 1.0, 146.5], "box"),      # Canyon Gulch underneath Trestle Bridge
        ([-146.0, 11.5, 102.0], "box"),     # Gold Mine Ore Yard
        ([-170.0, 24.0, 136.0], "box"),     # Mid-Mesa Overlook Ledge
        ([-168.0, 37.0, 153.0], "box"),     # High Mesa Summit Treasure Cache
        # Stat Patches (10)
        ([-77.0, 1.2, 77.0], "patch"),      # Under Frontier Welcome Arch
        ([-116.0, 1.2, 72.0], "patch"),     # Under Ranch Windmill tower
        ([-128.0, 26.0, 118.0], "patch"),   # Aerial reward centered in Sandstone Arch!
        ([-116.0, 13.6, 146.5], "patch"),   # Mid-span on Railroad Trestle Bridge
        ([-132.0, 15.0, 68.0], "patch"),    # Along Mine Canyon Grind Rail
        ([-146.0, 11.7, 86.0], "patch"),    # Top of Tier-1 Switchback Ramp
        ([-177.0, 19.4, 118.0], "patch"),   # Mid-Canyon Switchback Boost Landing
        ([-174.0, 32.5, 152.0], "patch"),   # High Mesa Rim Rail apex
        ([-155.0, 37.2, 141.0], "patch"),   # Mesa Glide Cliff Runway approach
        ([-91.0, 13.2, 142.0], "patch"),    # East Trestle Butte Overlook
        # Equippable Abilities (5)
        ([-108.0, 1.2, 97.0], "ability"),   # Sheriff Outpost porch
        ([-86.0, 1.2, 98.0], "ability"),    # General Store front plaza
        ([-145.5, 11.7, 96.5], "ability"),  # Gold Mine Portal entrance
        ([-158.0, 37.2, 146.0], "ability"), # High Redrock Mesa Summit
        ([-128.0, 1.2, 122.0], "ability"),  # Gulch floor under Sandstone Arch
    ]

    item_spawns = [
        {
            "node": f"PatchSpawn_Western_{idx:02d}",
            "position": pos,
            "category": cat,
        }
        for idx, (pos, cat) in enumerate(raw_spawns, start=1)
    ]

    updrafts = [
        {
            "id": "western_gulch_thermal",
            "position": [-128.0, 0.0, 120.0],
            "radius": 10.5,
            "height": 34.0,
            "lift": 22.0,
        },
        {
            "id": "western_mesa_cliff_thermal",
            "position": [-134.0, 0.0, 137.0],
            "radius": 9.5,
            "height": 37.0,
            "lift": 24.0,
        },
    ]

    landmarks = [
        {
            "id": "western_frontier_town",
            "name": "Starstride Frontier Town",
            "position": [-95.0, 0.0, 95.0],
            "radius": 28.0,
        },
        {
            "id": "western_mesa_glide_cliff",
            "name": "Redrock Mesa Glide Cliff",
            "position": [-160.0, 36.0, 145.0],
            "radius": 22.0,
        },
        {
            "id": "western_sandstone_arch",
            "name": "Giant Sandstone Arch",
            "position": [-128.0, 18.0, 118.0],
            "radius": 18.0,
        },
        {
            "id": "western_trestle_bridge",
            "name": "Canyon Railroad Trestle",
            "position": [-116.0, 12.0, 146.5],
            "radius": 24.0,
        },
        {
            "id": "western_gold_mine",
            "name": "Redrock Gold Mine",
            "position": [-150.0, 10.5, 101.0],
            "radius": 12.0,
        },
        {
            "id": "western_water_tower",
            "name": "Frontier Water Tower",
            "position": [-78.0, 9.0, 114.0],
            "radius": 8.0,
        },
        {
            "id": "western_ranch_windmill",
            "name": "Canyon Ranch Windmill",
            "position": [-116.0, 8.0, 72.0],
            "radius": 8.0,
        },
    ]

    return {
        "biome": "western",
        "name": "Redrock Mountain & Western Frontier",
        "model": "models/biomes/western_district.glb",
        "center": list(BIOME_CENTER),
        "radius": BIOME_RADIUS,
        "elevation_range": [0.0, 38.0],
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": rails,
        "item_spawns": item_spawns,
        "updrafts": updrafts,
        "landmarks": landmarks,
    }


def write_manifest(manifest: dict[str, Any], path: Path) -> None:
    """Write clean public JSON manifest (stripping internal Blender-only keys)."""
    public_manifest = dict(manifest)
    public_manifest["rails"] = [
        {"id": r["id"], "node": r["node"], "points": r["points"]}
        for r in manifest["rails"]
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(public_manifest, indent=2) + "\n", encoding="utf-8")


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


def build_scene() -> dict[str, Any]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats, m = create_materials()
    manifest = build_manifest_data()

    root = bpy.data.objects.new("Western_District_Root", None)
    bpy.context.scene.collection.objects.link(root)

    build_desert_floor_and_roads(root, mats, m)
    build_redrock_mesas_and_switchbacks(root, mats, m)
    build_sandstone_arch(root, mats, m)
    build_trestle_bridge(root, mats, m)
    build_frontier_town(root, mats, m)
    build_water_tower_and_windmill(root, mats, m)
    build_corral_fences(root, mats, m)
    build_gold_mine_and_cart(root, mats, m)
    build_mine_cart_rails(root, mats, m, manifest["rails"])
    build_boost_pads(root, mats, m, manifest["boost_pads"])
    build_ramps(root, mats, m, manifest["ramps"])
    build_flora_and_rocks(root, mats, m)
    build_machine_pads_and_updraft_visuals(root, mats, m, manifest["item_spawns"], manifest["updrafts"])
    build_spawn_anchors(root, manifest["item_spawns"])

    return manifest


def main() -> None:
    manifest = build_scene()
    export_glb(GLB_OUTPUT)
    write_manifest(manifest, MANIFEST_OUTPUT)
    size_kb = GLB_OUTPUT.stat().st_size / 1024.0
    print(f"Exported {GLB_OUTPUT.relative_to(REPO_ROOT)} ({size_kb:.1f} KB)")
    print(f"Wrote {MANIFEST_OUTPUT.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
