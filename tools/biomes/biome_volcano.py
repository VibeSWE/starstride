#!/usr/bin/env python3
"""Blender 5.2 procedural generator for the Starstride Magma Volcano biome.

Run with Blender 5.2+:
    blender --background --python tools/biomes/biome_volcano.py

Outputs:
    assets/models/biomes/volcano_district.glb
    tools/biomes/volcano_district.json

Coordinate convention:
    - All gameplay & geometry coordinates are authored in glTF/Bevy world space:
      +X east, +Y up, +Z south, 1 unit = 1 meter.
    - Points are converted to Blender space (+X east, +Y north, +Z up) via
      `g2b(x, y, z) = (x, -z, y)` and exported with `export_yup=True`, so the
      resulting GLB coordinates match `volcano_district.json` identically.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Matrix, Vector

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GLB_OUTPUT_PATH = REPO_ROOT / "assets" / "models" / "biomes" / "volcano_district.glb"
MANIFEST_OUTPUT_PATH = REPO_ROOT / "tools" / "biomes" / "volcano_district.json"

# Shared Grand Island biome contract (glTF +Y up)
BIOME_CENTER = (125.0, 0.0, -110.0)
BIOME_RADIUS = 85.0
VCX, VCZ = 135.0, -120.0  # Volcano cone & crater center
SUMMIT_Y = 46.0
CRATER_LAKE_Y = 33.2
CRATER_UPDRAFT_RADIUS = 18.0
SKY_GARDEN_TARGET = (0.0, 60.0, -35.0)

# Spiral Obsidian Ascent Road parameters (glTF polar around VCX, VCZ)
SPIRAL_THETA_START = math.radians(135.0)  # SW approach facing City
SPIRAL_THETA_END = math.radians(585.0)  # +1.25 turns -> NW Crater Rim (225 deg)
SPIRAL_R_START = 66.0
SPIRAL_R_END = 26.8
SPIRAL_Y_START = 0.15
SPIRAL_Y_END = 45.95
SPIRAL_HALF_WIDTH = 5.4  # 10.8m wide drivable obsidian ascent road

# Lava-Tube Cave Tunnel Bezier control points (glTF world space)
# Runs cleanly through the SE volcano base underneath the upper spiral road
TUNNEL_P0 = (112.0, 0.20, -61.0)  # SSW Portal (City / Harbor side)
TUNNEL_P1 = (156.0, 1.10, -82.0)  # Deep volcanic cavern midpoint
TUNNEL_P2 = (192.0, 0.20, -98.0)  # ESE Portal (Outer basalt terrace)
TUNNEL_HALF_W = 6.8
TUNNEL_HEIGHT = 10.2


# ---------------------------------------------------------------------------
# Coordinate & Math Utilities
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (+X east, +Y up, +Z south) to Blender (+Z up)."""
    return Vector((x, -z, y))


def g2b_vec(v: tuple[float, float, float]) -> Vector:
    return g2b(v[0], v[1], v[2])


def round3(p: tuple[float, float, float]) -> list[float]:
    return [round(p[0], 3), round(p[1], 3), round(p[2], 3)]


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


def spiral_point(t: float) -> tuple[float, float, float]:
    """Evaluate centerline point (x, y, z) on the Spiral Obsidian Ascent Road."""
    t = max(0.0, min(1.0, t))
    theta = SPIRAL_THETA_START + (SPIRAL_THETA_END - SPIRAL_THETA_START) * t
    r = SPIRAL_R_START + (SPIRAL_R_END - SPIRAL_R_START) * t
    # Smooth ease-in/out slightly at bottom/top while keeping constant steady grade
    y = SPIRAL_Y_START + (SPIRAL_Y_END - SPIRAL_Y_START) * t
    x = VCX + r * math.cos(theta)
    z = VCZ + r * math.sin(theta)
    return (x, y, z)


def spiral_tangent(t: float) -> tuple[float, float, float]:
    dt = 1e-4
    p0 = spiral_point(max(0.0, t - dt))
    p1 = spiral_point(min(1.0, t + dt))
    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    return (dx / length, dy / length, dz / length)


def bezier2(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    u = 1.0 - t
    return (
        u * u * p0[0] + 2.0 * u * t * p1[0] + t * t * p2[0],
        u * u * p0[1] + 2.0 * u * t * p1[1] + t * t * p2[1],
        u * u * p0[2] + 2.0 * u * t * p1[2] + t * t * p2[2],
    )


def bezier2_tangent(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    u = 1.0 - t
    dx = 2.0 * u * (p1[0] - p0[0]) + 2.0 * t * (p2[0] - p1[0])
    dy = 2.0 * u * (p1[1] - p0[1]) + 2.0 * t * (p2[1] - p1[1])
    dz = 2.0 * u * (p1[2] - p0[2]) + 2.0 * t * (p2[2] - p1[2])
    length = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    return (dx / length, dy / length, dz / length)


def dist_to_tunnel_xz(x: float, z: float) -> tuple[float, float, float]:
    """Return (min_horizontal_dist, closest_tunnel_y, closest_t) to Lava-Tube centerline."""
    best_d2 = 1e18
    best_y = 0.0
    best_t = 0.0
    steps = 40
    for i in range(steps + 1):
        t = i / steps
        px, py, pz = bezier2(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, t)
        d2 = (x - px) ** 2 + (z - pz) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_y = py
            best_t = t
    return (math.sqrt(best_d2), best_y, best_t)


def gltf_yaw_from_dir(dx: float, dz: float) -> float:
    """Return glTF Y-axis yaw (radians) so local -Z faces (dx, dz)."""
    return math.atan2(-dx, -dz)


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
        if hasattr(mat, "use_backface_culling"):
            mat.use_backface_culling = False
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        "obsidian_dark": make_material(
            "Volcano_ObsidianDark", "#18141E", metallic=0.18, roughness=0.32, coat_weight=0.28
        ),
        "basalt_rock": make_material(
            "Volcano_BasaltRock", "#2B2632", metallic=0.05, roughness=0.78
        ),
        "basalt_warm": make_material(
            "Volcano_BasaltWarm", "#442B2C", metallic=0.04, roughness=0.72
        ),
        "road_obsidian": make_material(
            "Volcano_RoadObsidian", "#3A3646", metallic=0.10, roughness=0.52
        ),
        "forged_iron": make_material(
            "Volcano_ForgedIron", "#4E4246", metallic=0.76, roughness=0.38
        ),
        "lava_molten": make_material(
            "Volcano_LavaMolten",
            "#FF5508",
            metallic=0.0,
            roughness=0.24,
            emission_hex="#FF6A10",
            emission_strength=3.6,
        ),
        "lava_core": make_material(
            "Volcano_LavaCore",
            "#FFD444",
            metallic=0.0,
            roughness=0.18,
            emission_hex="#FFCC30",
            emission_strength=5.0,
        ),
        "magma_crystal": make_material(
            "Volcano_MagmaCrystal",
            "#FF3B14",
            metallic=0.10,
            roughness=0.14,
            coat_weight=0.72,
            emission_hex="#FF5018",
            emission_strength=2.8,
        ),
        "thermal_updraft": make_material(
            "Volcano_ThermalUpdraft",
            "#FFB833",
            metallic=0.0,
            roughness=0.12,
            emission_hex="#FFAA22",
            emission_strength=3.6,
            alpha=0.38,
        ),
        "rail_gold": make_material(
            "Volcano_RailGold",
            "#FFC83D",
            metallic=0.68,
            roughness=0.22,
            emission_hex="#FFAE20",
            emission_strength=2.6,
        ),
        "boost_pad": make_material(
            "Volcano_BoostPad",
            "#FF9214",
            metallic=0.20,
            roughness=0.22,
            emission_hex="#FF8C10",
            emission_strength=3.4,
        ),
        "ramp_deck": make_material(
            "Volcano_RampDeck", "#2F364A", metallic=0.35, roughness=0.40
        ),
    }


def finalize_mesh(
    name: str,
    bm: bmesh.types.BMesh,
    parent: bpy.types.Object,
    materials: list[bpy.types.Material],
    *,
    smooth: bool = False,
    location: Vector | None = None,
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
    if location is not None:
        obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


# ---------------------------------------------------------------------------
# BMesh Geometric Primitives (Authored in glTF Space -> Converted via g2b)
# ---------------------------------------------------------------------------


def add_quad_g(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    mat_idx: int = 0,
) -> None:
    v0 = bm.verts.new(g2b(*p0))
    v1 = bm.verts.new(g2b(*p1))
    v2 = bm.verts.new(g2b(*p2))
    v3 = bm.verts.new(g2b(*p3))
    try:
        f = bm.faces.new((v0, v1, v2, v3))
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
    """Add an oriented box defined in glTF space (center, full size, Y-yaw, X-pitch)."""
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
    cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    verts = []
    for lx, ly, lz in local:
        # Pitch around X (raises -Z nose when pitch > 0)
        y1 = ly * cp - lz * sp
        z1 = ly * sp + lz * cp
        # Yaw around Y
        x2 = lx * cy + z1 * sy
        z2 = -lx * sy + z1 * cy
        verts.append(bm.verts.new(g2b(center[0] + x2, center[1] + y1, center[2] + z2)))

    face_indices = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (1, 2, 6, 5),
        (0, 4, 7, 3),
    ]
    for fi in face_indices:
        try:
            f = bm.faces.new(tuple(verts[i] for i in fi))
            f.material_index = mat_idx
        except ValueError:
            pass


def add_hex_prism_g(
    bm: bmesh.types.BMesh,
    cx: float,
    base_y: float,
    cz: float,
    radius: float,
    height: float,
    *,
    sides: int = 6,
    rot_offset: float = 0.0,
    top_taper: float = 0.94,
    cap_tilt_x: float = 0.0,
    cap_tilt_z: float = 0.0,
    mat_side: int = 0,
    mat_top: int = 1,
) -> None:
    """Add a faceted basalt prism column rooted at (cx, base_y, cz)."""
    bot = []
    top = []
    for i in range(sides):
        ang = rot_offset + 2.0 * math.pi * i / sides
        ca, sa = math.cos(ang), math.sin(ang)
        bx = cx + radius * ca
        bz = cz + radius * sa
        tx = cx + radius * top_taper * ca
        tz = cz + radius * top_taper * sa
        ty = base_y + height + cap_tilt_x * ca + cap_tilt_z * sa
        bot.append(bm.verts.new(g2b(bx, base_y, bz)))
        top.append(bm.verts.new(g2b(tx, ty, tz)))

    for i in range(sides):
        inext = (i + 1) % sides
        try:
            f = bm.faces.new((bot[i], bot[inext], top[inext], top[i]))
            f.material_index = mat_side
        except ValueError:
            pass
    try:
        ft = bm.faces.new(tuple(top))
        ft.material_index = mat_top
    except ValueError:
        pass


def add_crystal_shard_g(
    bm: bmesh.types.BMesh,
    base: tuple[float, float, float],
    direction: tuple[float, float, float],
    length: float,
    radius: float,
    *,
    sides: int = 5,
    mat_idx: int = 0,
) -> None:
    """Add a pointed faceted glowing crystal shard starting at `base` along `direction`."""
    d = Vector(direction).normalized()
    up_ref = Vector((0.0, 1.0, 0.0)) if abs(d.y) < 0.9 else Vector((1.0, 0.0, 0.0))
    right = d.cross(up_ref).normalized()
    fwd = right.cross(d).normalized()
    origin = Vector(base)

    r0 = []
    r1 = []
    for i in range(sides):
        ang = 2.0 * math.pi * i / sides
        radial = right * math.cos(ang) + fwd * math.sin(ang)
        p_base = origin + radial * (radius * 0.72)
        p_shoulder = origin + d * (length * 0.72) + radial * radius
        r0.append(bm.verts.new(g2b(p_base.x, p_base.y, p_base.z)))
        r1.append(bm.verts.new(g2b(p_shoulder.x, p_shoulder.y, p_shoulder.z)))

    p_tip = origin + d * length
    v_tip = bm.verts.new(g2b(p_tip.x, p_tip.y, p_tip.z))

    for i in range(sides):
        inext = (i + 1) % sides
        try:
            f1 = bm.faces.new((r0[i], r0[inext], r1[inext], r1[i]))
            f1.material_index = mat_idx
            f2 = bm.faces.new((r1[i], r1[inext], v_tip))
            f2.material_index = mat_idx
        except ValueError:
            pass


def add_ribbon_g(
    bm: bmesh.types.BMesh,
    centerline: list[tuple[float, float, float]],
    half_widths: list[float],
    thickness: float = 0.25,
    mat_top: int = 0,
    mat_side: int = 1,
) -> None:
    """Extrude a solid flat-topped ribbon along a 3D glTF centerline."""
    n = len(centerline)
    if n < 2:
        return
    rings_top = []
    rings_bot = []
    for i in range(n):
        p = centerline[i]
        p_prev = centerline[max(0, i - 1)]
        p_next = centerline[min(n - 1, i + 1)]
        tx, dz = p_next[0] - p_prev[0], p_next[2] - p_prev[2]
        tlen = math.hypot(tx, dz) or 1.0
        tx, dz = tx / tlen, dz / tlen
        # Right perpendicular in XZ
        rx, rz = -dz, tx
        hw = half_widths[i]
        lt = bm.verts.new(g2b(p[0] - rx * hw, p[1], p[2] - rz * hw))
        rt = bm.verts.new(g2b(p[0] + rx * hw, p[1], p[2] + rz * hw))
        lb = bm.verts.new(g2b(p[0] - rx * hw, p[1] - thickness, p[2] - rz * hw))
        rb = bm.verts.new(g2b(p[0] + rx * hw, p[1] - thickness, p[2] + rz * hw))
        rings_top.append((lt, rt))
        rings_bot.append((lb, rb))

    for i in range(n - 1):
        lt0, rt0 = rings_top[i]
        lt1, rt1 = rings_top[i + 1]
        lb0, rb0 = rings_bot[i]
        lb1, rb1 = rings_bot[i + 1]
        for quad, mi in [
            ((lt0, rt0, rt1, lt1), mat_top),
            ((lt0, lt1, lb1, lb0), mat_side),
            ((rt0, rb0, rb1, rt1), mat_side),
        ]:
            try:
                f = bm.faces.new(quad)
                f.material_index = mi
            except ValueError:
                pass


def add_tube_along_points_g(
    bm: bmesh.types.BMesh,
    points: list[tuple[float, float, float]],
    radius: float,
    sides: int = 8,
    mat_idx: int = 0,
    closed: bool = False,
) -> None:
    """Sweep a circular tube along a 3D glTF polyline."""
    n = len(points)
    if n < 2:
        return
    rings = []
    for i in range(n):
        p = Vector(points[i])
        if closed:
            p_prev = Vector(points[(i - 1) % n])
            p_next = Vector(points[(i + 1) % n])
        else:
            p_prev = Vector(points[max(0, i - 1)])
            p_next = Vector(points[min(n - 1, i + 1)])
        tangent = (p_next - p_prev).normalized()
        up = Vector((0.0, 1.0, 0.0)) if abs(tangent.y) < 0.92 else Vector((1.0, 0.0, 0.0))
        right = tangent.cross(up).normalized()
        binorm = right.cross(tangent).normalized()
        ring = []
        for s in range(sides):
            ang = 2.0 * math.pi * s / sides
            offset = right * (radius * math.cos(ang)) + binorm * (radius * math.sin(ang))
            wp = p + offset
            ring.append(bm.verts.new(g2b(wp.x, wp.y, wp.z)))
        rings.append(ring)

    seg_count = n if closed else n - 1
    for i in range(seg_count):
        r0 = rings[i]
        r1 = rings[(i + 1) % n]
        for s in range(sides):
            sn = (s + 1) % sides
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.material_index = mat_idx
            except ValueError:
                pass


def catmull_rom(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    t2 = t * t
    t3 = t2 * t
    return tuple(
        0.5
        * (
            (2.0 * p1[k])
            + (-p0[k] + p2[k]) * t
            + (2.0 * p0[k] - 5.0 * p1[k] + 4.0 * p2[k] - p3[k]) * t2
            + (-p0[k] + 3.0 * p1[k] - 3.0 * p2[k] + p3[k]) * t3
        )
        for k in range(3)
    )


def sample_open_spline(
    pts: list[tuple[float, float, float]], subdivs: int = 6
) -> list[tuple[float, float, float]]:
    n = len(pts)
    if n < 2:
        return list(pts)
    out = []
    for i in range(n - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(n - 1, i + 2)]
        for s in range(subdivs):
            out.append(catmull_rom(p0, p1, p2, p3, s / subdivs))
    out.append(pts[-1])
    return out


# ---------------------------------------------------------------------------
# Biome Builders
# ---------------------------------------------------------------------------


def build_volcano_base_apron(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Sculpted scorched volcanic base apron feathering smoothly to y=0 at perimeter."""
    bm = bmesh.new()
    cx, _, cz = BIOME_CENTER
    rings = [
        (78.5, -0.35),
        (72.0, 0.04),
        (56.0, 0.14),
        (36.0, 0.18),
    ]
    n_ang = 40
    ring_verts = []
    for r, y in rings:
        row = []
        for i in range(n_ang):
            ang = 2.0 * math.pi * i / n_ang
            wobble = 1.0 + 0.045 * math.sin(3.0 * ang + 0.4) + 0.03 * math.cos(5.0 * ang)
            rr = r * wobble if r > 60.0 else r
            px = cx + rr * math.cos(ang)
            pz = cz + rr * math.sin(ang)
            # Keep inside island playable radius cleanly
            dist_origin = math.hypot(px, pz)
            if dist_origin > 250.0:
                scale = 250.0 / dist_origin
                px *= scale
                pz *= scale
            row.append(bm.verts.new(g2b(px, y, pz)))
        ring_verts.append(row)

    for ri in range(len(rings) - 1):
        r0, r1 = ring_verts[ri], ring_verts[ri + 1]
        for i in range(n_ang):
            inext = (i + 1) % n_ang
            f = bm.faces.new((r0[i], r0[inext], r1[inext], r1[i]))
            f.material_index = 0 if ri == 0 else 1

    center_v = bm.verts.new(g2b(cx, 0.18, cz))
    inner = ring_verts[-1]
    for i in range(n_ang):
        inext = (i + 1) % n_ang
        f = bm.faces.new((inner[i], inner[inext], center_v))
        f.material_index = 1

    # Add sculpted volcanic perimeter rim stones around the NE outer island edge
    for i in range(12):
        ang = math.radians(-115.0 + i * 16.0)
        rx = VCX + 67.0 * math.cos(ang)
        rz = VCZ + 67.0 * math.sin(ang)
        if math.hypot(rx, rz) < 246.0:
            add_hex_prism_g(
                bm,
                rx,
                -0.2,
                rz,
                radius=4.8 + (i % 3) * 1.1,
                height=5.5 + (i % 4) * 2.4,
                sides=6,
                rot_offset=i * 0.4,
                top_taper=0.72,
                mat_side=0,
                mat_top=1,
            )

    finalize_mesh(
        "Collider_Volcano_Base",
        bm,
        root,
        [mats["basalt_rock"], mats["obsidian_dark"]],
        smooth=False,
    )


def build_terraced_volcano_cone(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Rising terraced obsidian volcano cone climbing to y=46m with carved tunnel portals."""
    bm = bmesh.new()
    # (radius, y, mat_index_to_next_ring)
    # 0=obsidian_dark, 1=basalt_rock, 2=basalt_warm, 3=road_obsidian
    profile = [
        (66.5, -0.4, 1),
        (62.5, 0.12, 0),
        (57.5, 6.2, 1),
        (53.2, 7.0, 0),
        (48.8, 14.8, 1),
        (44.8, 15.8, 0),
        (40.2, 24.8, 1),
        (36.8, 25.9, 0),
        (32.5, 35.6, 1),
        (29.2, 36.8, 0),
        (27.4, 45.6, 3),  # Wide drivable Crater Rim outer edge
        (20.4, 46.0, 2),  # Crater Rim inner edge
        (18.2, 39.2, 2),  # Inner caldera steep wall
        (16.8, 32.0, 2),  # Inner caldera floor (below Crater Lake y=33.2)
    ]
    n_ang = 52
    grid: list[list[tuple[bmesh.types.BMVert, tuple[float, float, float]]]] = []

    for ri, (base_r, base_y, _) in enumerate(profile):
        row = []
        # Geological ridge faceting fades smoothly to zero on the walkable rim & caldera
        ridge_amp = 2.1 if 1 <= ri <= 8 else (0.5 if ri == 9 else 0.0)
        for ai in range(n_ang):
            theta = 2.0 * math.pi * ai / n_ang
            ridge = ridge_amp * (
                0.55 * math.sin(6.0 * theta + ri * 0.25)
                + 0.45 * math.cos(11.0 * theta - ri * 0.15)
            )
            r = base_r + ridge
            x = VCX + r * math.cos(theta)
            z = VCZ + r * math.sin(theta)
            y = base_y

            # Carve a clean drivable bench underneath the Spiral Obsidian Ascent Road
            # so zero volcanic rock ever pokes through the road deck
            if ri <= 10:
                best_road_y = None
                for turn_k in (0, 1):
                    th_cand = theta + turn_k * 2.0 * math.pi
                    if SPIRAL_THETA_START - 0.15 <= th_cand <= SPIRAL_THETA_END + 0.15:
                        t_s = max(0.0, min(1.0, (th_cand - SPIRAL_THETA_START) / (SPIRAL_THETA_END - SPIRAL_THETA_START)))
                        r_road = SPIRAL_R_START + (SPIRAL_R_END - SPIRAL_R_START) * t_s
                        y_road = SPIRAL_Y_START + (SPIRAL_Y_END - SPIRAL_Y_START) * t_s
                        if abs(r - r_road) < SPIRAL_HALF_WIDTH + 1.2 and y > y_road - 0.35 and y < y_road + 6.5:
                            if best_road_y is None or y_road < best_road_y:
                                best_road_y = y_road
                if best_road_y is not None:
                    y = min(y, best_road_y - 0.25)

            # Sculpt outer flank gently above the Lava-Tube Cave Tunnel where it passes beneath
            d_tun, tun_y, _ = dist_to_tunnel_xz(x, z)
            if ri <= 5 and d_tun < TUNNEL_HALF_W + 2.5 and y > 1.0 and y < tun_y + TUNNEL_HEIGHT + 1.4:
                # Arch rock ridge gracefully over the cave entrance
                arch_factor = max(0.0, 1.0 - (d_tun / (TUNNEL_HALF_W + 2.5)) ** 2)
                y = max(y, tun_y + TUNNEL_HEIGHT + 0.8 + 1.8 * arch_factor)

            v = bm.verts.new(g2b(x, y, z))
            row.append((v, (x, y, z)))
        grid.append(row)

    for ri in range(len(profile) - 1):
        mat_idx = profile[ri][2]
        r0 = grid[ri]
        r1 = grid[ri + 1]
        for ai in range(n_ang):
            an = (ai + 1) % n_ang
            v00, p00 = r0[ai]
            v01, p01 = r0[an]
            v11, p11 = r1[an]
            v10, p10 = r1[ai]

            # Carve clean open portals where the Lava-Tube Cave Tunnel enters/exits the base
            if ri <= 5:
                cx_f = 0.25 * (p00[0] + p01[0] + p11[0] + p10[0])
                cy_f = 0.25 * (p00[1] + p01[1] + p11[1] + p10[1])
                cz_f = 0.25 * (p00[2] + p01[2] + p11[2] + p10[2])
                d_tun, tun_y, _ = dist_to_tunnel_xz(cx_f, cz_f)
                if d_tun < TUNNEL_HALF_W + 1.0 and cy_f < tun_y + TUNNEL_HEIGHT + 0.5:
                    continue

            try:
                f = bm.faces.new((v00, v01, v11, v10))
                f.material_index = mat_idx
            except ValueError:
                pass

    # Dramatic jagged obsidian summit crown spires along the far NE rim (visual silhouette)
    crown_specs = [
        (-82.0, 26.5, 3.8, 7.5),
        (-66.0, 27.2, 4.4, 11.2),
        (-50.0, 27.0, 4.8, 13.5),
        (-34.0, 27.2, 4.1, 10.0),
        (-18.0, 26.8, 3.6, 7.2),
        (12.0, 26.8, 3.4, 6.2),
    ]
    for deg, cr_r, rad, h in crown_specs:
        th = math.radians(deg)
        sx = VCX + cr_r * math.cos(th)
        sz = VCZ + cr_r * math.sin(th)
        add_hex_prism_g(
            bm,
            sx,
            44.2,
            sz,
            radius=rad,
            height=h,
            sides=6,
            rot_offset=th,
            top_taper=0.22,
            mat_side=0,
            mat_top=2,
        )

    finalize_mesh(
        "Collider_Volcano_Cone",
        bm,
        root,
        [
            mats["obsidian_dark"],
            mats["basalt_rock"],
            mats["basalt_warm"],
            mats["road_obsidian"],
        ],
        smooth=False,
    )


def build_crater_lake_and_updraft(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Glowing molten orange/gold Crater Lake + visible rising Thermal Updraft Column."""
    # 1. Molten Crater Lake
    bm_lake = bmesh.new()
    segs = 32
    rings_lake = [(18.2, 33.15), (12.8, 33.28), (6.5, 33.36)]
    ring_vs = []
    for r, y in rings_lake:
        row = []
        for i in range(segs):
            ang = 2.0 * math.pi * i / segs
            row.append(bm_lake.verts.new(g2b(VCX + r * math.cos(ang), y, VCZ + r * math.sin(ang))))
        ring_vs.append(row)

    for ri in range(len(rings_lake) - 1):
        for i in range(segs):
            inext = (i + 1) % segs
            f = bm_lake.faces.new((ring_vs[ri][i], ring_vs[ri][inext], ring_vs[ri + 1][inext], ring_vs[ri + 1][i]))
            f.material_index = 0 if ri == 0 else 1

    c_vert = bm_lake.verts.new(g2b(VCX, 33.42, VCZ))
    for i in range(segs):
        inext = (i + 1) % segs
        f = bm_lake.faces.new((ring_vs[-1][i], ring_vs[-1][inext], c_vert))
        f.material_index = 1

    # Floating dark obsidian crust plates bobbing in the outer magma ring
    crust_specs = [
        (13.5, 25.0, 2.5, 0.55),
        (12.2, 115.0, 2.8, 0.60),
        (14.0, 200.0, 2.3, 0.50),
        (11.8, 295.0, 2.6, 0.58),
    ]
    for cr, deg, rad, h in crust_specs:
        ang = math.radians(deg)
        add_hex_prism_g(
            bm_lake,
            VCX + cr * math.cos(ang),
            33.1,
            VCZ + cr * math.sin(ang),
            radius=rad,
            height=h,
            sides=6,
            rot_offset=ang,
            top_taper=0.84,
            mat_side=2,
            mat_top=2,
        )

    finalize_mesh(
        "Volcano_CraterLake",
        bm_lake,
        root,
        [mats["lava_molten"], mats["lava_core"], mats["obsidian_dark"]],
        smooth=False,
    )

    # 2. Visible Glowing Rising Thermal Updraft Column (rings + spiraling heat ribbons)
    bm_up = bmesh.new()
    ring_heights = [36.5, 41.5, 47.0, 52.5, 58.0, 63.5, 69.0]
    ring_segs = 28
    for idx, ry in enumerate(ring_heights):
        t = idx / (len(ring_heights) - 1)
        major_r = 14.2 + 3.6 * math.sin(t * math.pi * 0.85)
        band_h = 0.85 + 0.25 * (1.0 - t)
        band_thick = 0.45
        tilt_x = 0.055 * math.sin(idx * 1.4)
        tilt_z = 0.055 * math.cos(idx * 1.4)
        top_out, bot_out, top_in, bot_in = [], [], [], []
        for s in range(ring_segs):
            ang = 2.0 * math.pi * s / ring_segs
            ca, sa = math.cos(ang), math.sin(ang)
            dy_tilt = major_r * (tilt_x * ca + tilt_z * sa)
            ro = major_r + band_thick * 0.5
            ri = major_r - band_thick * 0.5
            top_out.append(bm_up.verts.new(g2b(VCX + ro * ca, ry + dy_tilt + band_h * 0.5, VCZ + ro * sa)))
            bot_out.append(bm_up.verts.new(g2b(VCX + ro * ca, ry + dy_tilt - band_h * 0.5, VCZ + ro * sa)))
            top_in.append(bm_up.verts.new(g2b(VCX + ri * ca, ry + dy_tilt + band_h * 0.4, VCZ + ri * sa)))
            bot_in.append(bm_up.verts.new(g2b(VCX + ri * ca, ry + dy_tilt - band_h * 0.4, VCZ + ri * sa)))

        mat_i = 0 if idx % 2 == 0 else 1
        for s in range(ring_segs):
            sn = (s + 1) % ring_segs
            for q in [
                (bot_out[s], bot_out[sn], top_out[sn], top_out[s]),
                (top_in[s], top_in[sn], bot_in[sn], bot_in[s]),
                (top_out[s], top_out[sn], top_in[sn], top_in[s]),
                (bot_in[s], bot_in[sn], bot_out[sn], bot_out[s]),
            ]:
                f = bm_up.faces.new(q)
                f.material_index = mat_i

    # 4 spiraling vertical thermal wind ribbons lifting toward y=70m
    for strand in range(4):
        base_ang = strand * (math.pi * 0.5)
        steps = 18
        strip_l, strip_r = [], []
        for k in range(steps + 1):
            u = k / steps
            y = 35.0 + 35.0 * u
            ang = base_ang + u * math.pi * 1.45
            rad = 15.2 + 2.4 * math.sin(u * math.pi)
            w_ang = 0.085
            p_l = (VCX + rad * math.cos(ang - w_ang), y, VCZ + rad * math.sin(ang - w_ang))
            p_r = (VCX + rad * math.cos(ang + w_ang), y, VCZ + rad * math.sin(ang + w_ang))
            strip_l.append(bm_up.verts.new(g2b(*p_l)))
            strip_r.append(bm_up.verts.new(g2b(*p_r)))
        for k in range(steps):
            f = bm_up.faces.new((strip_l[k], strip_r[k], strip_r[k + 1], strip_l[k + 1]))
            f.material_index = 0

    finalize_mesh(
        "Volcano_ThermalUpdraft",
        bm_up,
        root,
        [mats["thermal_updraft"], mats["lava_core"]],
        smooth=True,
    )


def build_spiral_ascent_road(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Wide, smoothly graded Spiral Obsidian Ascent Road climbing to the Crater Rim."""
    bm = bmesh.new()
    steps = 76
    inner_top, outer_top = [], []
    inner_bot, outer_bot = [], []
    curb_in_top, curb_out_top = [], []

    for i in range(steps + 1):
        t = i / steps
        theta = SPIRAL_THETA_START + (SPIRAL_THETA_END - SPIRAL_THETA_START) * t
        r = SPIRAL_R_START + (SPIRAL_R_END - SPIRAL_R_START) * t
        y = SPIRAL_Y_START + (SPIRAL_Y_END - SPIRAL_Y_START) * t
        ca, sa = math.cos(theta), math.sin(theta)

        r_in = r - SPIRAL_HALF_WIDTH
        r_out = r + SPIRAL_HALF_WIDTH
        # Retaining skirt drops cleanly into the mountain slope
        skirt_drop = 2.2 if t < 0.05 else 6.8

        inner_top.append(bm.verts.new(g2b(VCX + r_in * ca, y, VCZ + r_in * sa)))
        outer_top.append(bm.verts.new(g2b(VCX + r_out * ca, y, VCZ + r_out * sa)))
        inner_bot.append(bm.verts.new(g2b(VCX + (r_in - 1.5) * ca, max(-0.4, y - skirt_drop), VCZ + (r_in - 1.5) * sa)))
        outer_bot.append(bm.verts.new(g2b(VCX + (r_out + 1.4) * ca, max(-0.4, y - skirt_drop), VCZ + (r_out + 1.4) * sa)))

        # Raised outer glowing-trimmed safety curb along the cliff drop-off
        curb_in_top.append(bm.verts.new(g2b(VCX + (r_out - 0.7) * ca, y + 0.55, VCZ + (r_out - 0.7) * sa)))
        curb_out_top.append(bm.verts.new(g2b(VCX + (r_out + 0.2) * ca, y + 0.55, VCZ + (r_out + 0.2) * sa)))

    for i in range(steps):
        # Road deck
        f_deck = bm.faces.new((inner_top[i], outer_top[i], outer_top[i + 1], inner_top[i + 1]))
        f_deck.material_index = 0  # road_obsidian
        # Outer stone retaining wall
        f_out = bm.faces.new((outer_top[i], outer_bot[i], outer_bot[i + 1], outer_top[i + 1]))
        f_out.material_index = 1  # obsidian_dark
        # Inner anchor wall
        f_in = bm.faces.new((inner_bot[i], inner_top[i], inner_top[i + 1], inner_bot[i + 1]))
        f_in.material_index = 1
        # Outer forged curb
        curb_mat = 3 if (i % 4 == 0) else 2  # periodic glowing ember markers along the spiral
        for q in [
            (outer_top[i], curb_out_top[i], curb_out_top[i + 1], outer_top[i + 1]),
            (curb_out_top[i], curb_in_top[i], curb_in_top[i + 1], curb_out_top[i + 1]),
            (curb_in_top[i], outer_top[i], outer_top[i + 1], curb_in_top[i + 1]),
        ]:
            try:
                fc = bm.faces.new(q)
                fc.material_index = curb_mat
            except ValueError:
                pass

    # Glowing forged-iron roadside ember bollards every 6 segments
    for i in range(4, steps, 6):
        t = i / steps
        theta = SPIRAL_THETA_START + (SPIRAL_THETA_END - SPIRAL_THETA_START) * t
        r = SPIRAL_R_START + (SPIRAL_R_END - SPIRAL_R_START) * t + SPIRAL_HALF_WIDTH - 0.3
        y = SPIRAL_Y_START + (SPIRAL_Y_END - SPIRAL_Y_START) * t
        bx = VCX + r * math.cos(theta)
        bz = VCZ + r * math.sin(theta)
        add_box_g(bm, (bx, y + 1.05, bz), (0.65, 1.5, 0.65), yaw_rad=-theta, mat_idx=2)
        add_box_g(bm, (bx, y + 1.95, bz), (0.50, 0.35, 0.50), yaw_rad=-theta, mat_idx=3)

    finalize_mesh(
        "Collider_Volcano_SpiralRoad",
        bm,
        root,
        [
            mats["road_obsidian"],
            mats["obsidian_dark"],
            mats["forged_iron"],
            mats["lava_molten"],
        ],
        smooth=False,
    )


def build_lava_tube_tunnel(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Dramatic Lava-Tube Cave Tunnel cutting cleanly through the SE volcano base."""
    bm = bmesh.new()
    segs = 26
    arch_pts = 9  # Cross-section arch points from left floor -> crown -> right floor

    floor_l, floor_r = [], []
    lava_l, lava_r = [], []
    arch_rings = []
    outer_rings = []

    for i in range(segs + 1):
        t = i / segs
        cx, cy, cz = bezier2(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, t)
        tx, _, tz = bezier2_tangent(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, t)
        tlen = math.hypot(tx, tz) or 1.0
        tx, tz = tx / tlen, tz / tlen
        rx, rz = -tz, tx  # Right perpendicular

        # Roadway floor + glowing lava drainage channel on the inner left wall
        hw = TUNNEL_HALF_W
        floor_l.append(bm.verts.new(g2b(cx - rx * hw, cy, cz - rz * hw)))
        floor_r.append(bm.verts.new(g2b(cx + rx * hw, cy, cz + rz * hw)))
        lava_l.append(bm.verts.new(g2b(cx - rx * (hw - 0.3), cy + 0.06, cz - rz * (hw - 0.3))))
        lava_r.append(bm.verts.new(g2b(cx - rx * (hw - 2.1), cy + 0.06, cz - rz * (hw - 2.1))))

        # Cave arch profile (inner & outer shell)
        rib_scale = 1.0 + (0.06 if i % 4 == 0 else 0.0)
        in_ring = []
        out_ring = []
        for k in range(arch_pts):
            ang = math.pi * k / (arch_pts - 1)  # 0 (right) -> pi/2 (crown) -> pi (left)
            lat = math.cos(ang) * hw * rib_scale
            ht = math.sin(ang) * TUNNEL_HEIGHT * rib_scale
            in_ring.append(bm.verts.new(g2b(cx + rx * lat, cy + ht, cz + rz * lat)))
            out_ring.append(bm.verts.new(g2b(cx + rx * (lat * 1.24), cy + ht * 1.18 + 0.8, cz + rz * (lat * 1.24))))
        arch_rings.append(in_ring)
        outer_rings.append(out_ring)

    for i in range(segs):
        # Tunnel floor deck
        ff = bm.faces.new((floor_l[i], floor_r[i], floor_r[i + 1], floor_l[i + 1]))
        ff.material_index = 0  # road_obsidian
        # Glowing molten lava channel hugging the left cave wall
        fl = bm.faces.new((lava_l[i], lava_r[i], lava_r[i + 1], lava_l[i + 1]))
        fl.material_index = 3  # lava_molten

        # Inner cave vault & exterior rock shell
        for k in range(arch_pts - 1):
            # Inner ceiling/walls (visible from inside)
            fi = bm.faces.new((arch_rings[i][k], arch_rings[i + 1][k], arch_rings[i + 1][k + 1], arch_rings[i][k + 1]))
            fi.material_index = 2 if (i % 4 == 0) else 1
            # Outer rock casing
            fo = bm.faces.new((outer_rings[i][k], outer_rings[i][k + 1], outer_rings[i + 1][k + 1], outer_rings[i + 1][k]))
            fo.material_index = 1

    # Portal rim masonry collars at both ends (i = 0 and i = segs)
    for end_idx in (0, segs):
        for k in range(arch_pts - 1):
            if end_idx == 0:
                q = (arch_rings[0][k], outer_rings[0][k], outer_rings[0][k + 1], arch_rings[0][k + 1])
            else:
                q = (arch_rings[segs][k + 1], outer_rings[segs][k + 1], outer_rings[segs][k], arch_rings[segs][k])
            fp = bm.faces.new(q)
            fp.material_index = 4  # forged_iron portal arch

    # Hanging glowing magma stalactites & volcanic ceiling ribs inside the cavern
    for i in range(4, segs - 3, 4):
        t = i / segs
        cx, cy, cz = bezier2(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, t)
        tx, _, tz = bezier2_tangent(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, t)
        tlen = math.hypot(tx, tz) or 1.0
        rx, rz = -tz / tlen, tx / tlen
        for side_s in (-2.8, 0.0, 2.8):
            sy_top = cy + TUNNEL_HEIGHT - (0.6 if side_s == 0.0 else 1.5)
            add_crystal_shard_g(
                bm,
                (cx + rx * side_s, sy_top, cz + rz * side_s),
                (0.0, -1.0, 0.0),
                length=1.9 if side_s == 0.0 else 1.5,
                radius=0.42,
                sides=5,
                mat_idx=3 if side_s == 0.0 else 2,
            )

    finalize_mesh(
        "Collider_Volcano_LavaTube",
        bm,
        root,
        [
            mats["road_obsidian"],
            mats["obsidian_dark"],
            mats["basalt_warm"],
            mats["lava_molten"],
            mats["forged_iron"],
        ],
        smooth=False,
    )


def build_lava_rivers_and_bridges(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Three glowing lava rivers cascading into magma basins, crossed by 3 forged-stone bridges."""
    bm_lava = bmesh.new()

    # 1. Western Lava Cascade -> crosses under Western Magma Bridge at (60, -114) -> SW Lava Pool
    west_river_ctrl = [
        (88.0, 11.2, -148.0),
        (74.0, 4.6, -138.0),
        (63.0, 0.30, -126.0),
        (60.0, 0.14, -114.0),  # Under Western Magma Bridge
        (61.0, 0.14, -95.0),
        (74.0, 0.14, -64.0),   # Under SW Magma Bridge
        (92.0, 0.16, -46.0),   # Southern Magma Basin Pool
    ]
    west_samples = sample_open_spline(west_river_ctrl, subdivs=4)
    west_widths = [2.6 + 1.8 * math.sin(i / len(west_samples) * math.pi) for i in range(len(west_samples))]
    add_ribbon_g(bm_lava, west_samples, west_widths, thickness=0.22, mat_top=0, mat_side=2)
    # Bright incandescent core strip down the center of the river
    west_core = [(p[0], p[1] + 0.04, p[2]) for p in west_samples]
    add_ribbon_g(bm_lava, west_core, [w * 0.42 for w in west_widths], thickness=0.06, mat_top=1, mat_side=1)

    # 2. Southern Lava Cascade -> erupts from SE fissure -> crosses under Southern Magma Bridge at (124, -44) -> merges into Basin
    south_river_ctrl = [
        (164.0, 5.2, -58.0),
        (148.0, 1.2, -49.0),
        (124.0, 0.14, -44.0),  # Under Southern Magma Bridge
        (106.0, 0.14, -45.0),
        (92.0, 0.16, -46.0),   # Merges into Southern Magma Basin Pool
    ]
    south_samples = sample_open_spline(south_river_ctrl, subdivs=4)
    south_widths = [2.8 + 1.2 * math.sin(i / len(south_samples) * math.pi) for i in range(len(south_samples))]
    add_ribbon_g(bm_lava, south_samples, south_widths, thickness=0.22, mat_top=0, mat_side=2)
    south_core = [(p[0], p[1] + 0.04, p[2]) for p in south_samples]
    add_ribbon_g(bm_lava, south_core, [w * 0.42 for w in south_widths], thickness=0.06, mat_top=1, mat_side=1)

    # 3. Flank Magma Overflow Stream (dramatic visual lava fall pouring from upper WSW flank)
    fall_ctrl = [
        (114.0, 34.5, -110.0),
        (104.0, 24.0, -104.0),
        (94.0, 14.0, -96.0),
        (82.0, 4.5, -86.0),
        (73.0, 0.20, -68.0),
    ]
    fall_samples = sample_open_spline(fall_ctrl, subdivs=3)
    add_ribbon_g(bm_lava, fall_samples, [1.8] * len(fall_samples), thickness=0.35, mat_top=0, mat_side=2)

    # Southern Glowing Magma Basin Pool at (92, -46)
    pool_segs = 18
    pool_ring = []
    for i in range(pool_segs):
        ang = 2.0 * math.pi * i / pool_segs
        pr = 8.5 + 1.6 * math.sin(3.0 * ang)
        pool_ring.append(bm_lava.verts.new(g2b(92.0 + pr * math.cos(ang), 0.15, -46.0 + pr * math.sin(ang))))
    pool_c = bm_lava.verts.new(g2b(92.0, 0.22, -46.0))
    for i in range(pool_segs):
        inext = (i + 1) % pool_segs
        f = bm_lava.faces.new((pool_ring[i], pool_ring[inext], pool_c))
        f.material_index = 1 if i % 2 == 0 else 0

    finalize_mesh(
        "Volcano_LavaRivers",
        bm_lava,
        root,
        [mats["lava_molten"], mats["lava_core"], mats["basalt_warm"]],
        smooth=False,
    )

    # 3 Forged-Stone Magma Bridges (collidable)
    bridge_specs = [
        (
            "Collider_Volcano_Bridge_West",
            (60.0, 0.14, -114.0),
            (1.0, 0.0),  # East-West connecting Forest -> Volcano
            22.0,
            11.5,
            2.1,
        ),
        (
            "Collider_Volcano_Bridge_SW",
            (74.0, 0.14, -64.0),
            (0.75, -0.66),  # NE-SW connecting City -> Spiral Road start
            22.0,
            12.0,
            2.2,
        ),
        (
            "Collider_Volcano_Bridge_South",
            (124.0, 0.14, -44.0),
            (0.0, -1.0),  # North-South connecting Harbor -> Lava-Tube Tunnel
            22.0,
            11.5,
            2.1,
        ),
    ]
    for bname, center, fwd_xz, length, width, arch_h in bridge_specs:
        bm_b = bmesh.new()
        flen = math.hypot(fwd_xz[0], fwd_xz[1])
        fx, fz = fwd_xz[0] / flen, fwd_xz[1] / flen
        rx, rz = -fz, fx
        yaw = gltf_yaw_from_dir(fx, fz)

        b_segs = 10
        hw = width * 0.5
        deck_l, deck_r, bot_l, bot_r = [], [], [], []
        for i in range(b_segs + 1):
            u = i / b_segs
            s = (u - 0.5) * length
            y = center[1] + arch_h * math.sin(u * math.pi)
            thick = 0.75 + 0.55 * (1.0 - math.sin(u * math.pi))
            px = center[0] + fx * s
            pz = center[2] + fz * s
            deck_l.append(bm_b.verts.new(g2b(px - rx * hw, y, pz - rz * hw)))
            deck_r.append(bm_b.verts.new(g2b(px + rx * hw, y, pz + rz * hw)))
            bot_l.append(bm_b.verts.new(g2b(px - rx * hw, y - thick, pz - rz * hw)))
            bot_r.append(bm_b.verts.new(g2b(px + rx * hw, y - thick, pz + rz * hw)))

        for i in range(b_segs):
            for q, mi in [
                ((deck_l[i], deck_r[i], deck_r[i + 1], deck_l[i + 1]), 0),
                ((deck_l[i], deck_l[i + 1], bot_l[i + 1], bot_l[i]), 1),
                ((deck_r[i], bot_r[i], bot_r[i + 1], deck_r[i + 1]), 1),
                ((bot_l[i], bot_l[i + 1], bot_r[i + 1], bot_r[i]), 1),
            ]:
                f = bm_b.faces.new(q)
                f.material_index = mi

            # Low side forged parapets with glowing ember inlays
            u_mid = (i + 0.5) / b_segs
            s_mid = (u_mid - 0.5) * length
            y_mid = center[1] + arch_h * math.sin(u_mid * math.pi)
            seg_len = length / b_segs
            for side_sign in (-1.0, 1.0):
                px = center[0] + fx * s_mid + rx * (hw - 0.45) * side_sign
                pz = center[2] + fz * s_mid + rz * (hw - 0.45) * side_sign
                add_box_g(bm_b, (px, y_mid + 0.55, pz), (0.75, 0.95, seg_len * 0.92), yaw_rad=yaw, mat_idx=2)

        # 4 Chunky Forged-Stone Bridge Entrance Pylons with glowing braziers
        for end_s in (-length * 0.46, length * 0.46):
            for side_sign in (-1.0, 1.0):
                px = center[0] + fx * end_s + rx * (hw + 0.35) * side_sign
                pz = center[2] + fz * end_s + rz * (hw + 0.35) * side_sign
                add_box_g(bm_b, (px, center[1] + 2.1, pz), (1.7, 4.2, 1.7), yaw_rad=yaw, mat_idx=1)
                add_box_g(bm_b, (px, center[1] + 4.45, pz), (1.15, 0.75, 1.15), yaw_rad=yaw, mat_idx=3)

        finalize_mesh(
            bname,
            bm_b,
            root,
            [mats["road_obsidian"], mats["obsidian_dark"], mats["forged_iron"], mats["lava_core"]],
            smooth=False,
        )


def build_basalt_columns_and_crystals(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Clustered hexagonal Basalt Columns + glowing Magma Crystal Spires."""
    # 1. Hexagonal Basalt Columns (collidable)
    bm_basalt = bmesh.new()
    basalt_clusters = [
        # (cx, base_y, cz, num_cols, max_h, spread)
        (54.0, 0.0, -126.0, 9, 13.5, 5.2),   # NW of Western Magma Bridge
        (54.0, 0.0, -98.0, 8, 11.0, 4.8),    # SW of Western Magma Bridge
        (64.0, 0.0, -76.0, 9, 12.5, 5.0),    # North of SW Magma Bridge
        (82.0, 0.0, -48.0, 9, 14.0, 5.4),    # Framing Southern Magma Basin
        (106.0, 0.0, -54.0, 8, 13.0, 4.6),   # Left of SSW Lava-Tube Portal
        (134.0, 0.0, -36.0, 9, 12.0, 5.0),   # East of Southern Magma Bridge
        (158.0, 0.0, -46.0, 9, 15.5, 5.5),   # SE volcanic shore cliff
        (194.0, 0.0, -84.0, 9, 16.5, 5.8),   # South of ESE Lava-Tube Portal
        (196.0, 0.0, -114.0, 8, 15.0, 5.2),  # North of ESE Lava-Tube Portal
        (88.0, 0.0, -162.0, 9, 14.5, 5.5),   # NW foothill basalt ridge
    ]
    for ci, (cx, by, cz, count, max_h, spread) in enumerate(basalt_clusters):
        # Central tall column
        add_hex_prism_g(
            bm_basalt,
            cx,
            by - 0.3,
            cz,
            radius=2.1,
            height=max_h,
            sides=6,
            rot_offset=ci * 0.35,
            top_taper=0.95,
            cap_tilt_x=0.35,
            mat_side=0,
            mat_top=1,
        )
        # Surrounding stepped ring of hexagonal basalt prisms
        for k in range(count - 1):
            ang = 2.0 * math.pi * k / (count - 1) + ci * 0.4
            dist = spread * (0.55 + 0.45 * ((k * 7 + ci) % 3) / 2.0)
            col_h = max_h * (0.34 + 0.48 * (((k * 5 + ci * 3) % 5) / 4.0))
            col_r = 1.45 + 0.45 * ((k + ci) % 2)
            add_hex_prism_g(
                bm_basalt,
                cx + dist * math.cos(ang),
                by - 0.3,
                cz + dist * math.sin(ang),
                radius=col_r,
                height=col_h,
                sides=6,
                rot_offset=ang * 0.5,
                top_taper=0.95,
                cap_tilt_z=0.22 * (1 if k % 2 == 0 else -1),
                mat_side=0 if k % 2 == 0 else 2,
                mat_top=1,
            )

    finalize_mesh(
        "Collider_Volcano_Basalt",
        bm_basalt,
        root,
        [mats["basalt_rock"], mats["obsidian_dark"], mats["basalt_warm"]],
        smooth=False,
    )

    # 2. Glowing Magma Crystal Spires (dramatic emissive accents)
    bm_crys = bmesh.new()
    crystal_sites = [
        (68.0, 0.2, -104.0, 7.5),   # Near Western Lava River
        (78.0, 0.2, -54.0, 8.2),    # Beside SW Magma Bridge
        (98.0, 0.3, -44.0, 9.0),    # Southern Magma Basin edge
        (117.0, 0.2, -55.0, 7.8),   # SSW Lava-Tube Portal beacon
        (134.0, 0.2, -48.0, 7.2),   # Southern Magma Bridge east
        (189.0, 0.2, -90.0, 8.8),   # ESE Lava-Tube Portal beacon
        (154.0, 1.0, -80.0, 6.2),   # Inside Lava-Tube cavern glowing cluster
        (158.0, 45.4, -124.0, 7.5), # East Crater Rim crystal spire
        (114.0, 45.4, -128.0, 6.8), # West Crater Rim crystal spire
    ]
    for si, (cx, by, cz, main_h) in enumerate(crystal_sites):
        # Dark obsidian plinth base
        add_hex_prism_g(bm_crys, cx, by - 0.3, cz, radius=2.1, height=1.1, sides=6, mat_side=2, mat_top=2)
        # Main central spire + 3 angled side shards
        add_crystal_shard_g(
            bm_crys,
            (cx, by + 0.4, cz),
            (0.08 * math.sin(si), 1.0, 0.08 * math.cos(si)),
            length=main_h,
            radius=1.05,
            sides=5,
            mat_idx=0,
        )
        for k in range(3):
            ang = si * 1.1 + k * (2.0 * math.pi / 3.0)
            dx = 0.42 * math.cos(ang)
            dz = 0.42 * math.sin(ang)
            add_crystal_shard_g(
                bm_crys,
                (cx + 0.9 * math.cos(ang), by + 0.3, cz + 0.9 * math.sin(ang)),
                (dx, 0.88, dz),
                length=main_h * (0.55 + 0.14 * k),
                radius=0.68,
                sides=5,
                mat_idx=1 if k == 0 else 0,
            )

    finalize_mesh(
        "Volcano_MagmaCrystals",
        bm_crys,
        root,
        [mats["magma_crystal"], mats["lava_core"], mats["obsidian_dark"]],
        smooth=False,
    )


# ---------------------------------------------------------------------------
# Gameplay Structures (Ramps, Boost Pads, Grind Rails, Spawn Markers)
# ---------------------------------------------------------------------------


def build_launch_ramps(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build 3 dramatic launch ramps including the Summit Sky-Garden Glide Ramp."""
    # Exact vector from SW Crater Rim (113.6, 45.6, -106.6) to Floating Sky Garden (0, 60, -35)
    sg_dx = SKY_GARDEN_TARGET[0] - 113.6
    sg_dz = SKY_GARDEN_TARGET[2] - (-106.6)
    sg_len = math.hypot(sg_dx, sg_dz)
    sg_dir = (sg_dx / sg_len, 0.0, sg_dz / sg_len)

    ramp_defs = [
        {
            "id": "Ramp_Volcano_01_SummitSkyGarden",
            "base_y": 45.6,
            "position": (113.6, 47.0, -106.6),
            "size": (10.5, 2.8, 14.5),
            "aim_dir": sg_dir,
            "launch_velocity": 32.0,
            "notes": "Summit obsidian glide ramp aimed directly at the Floating Sky Garden (0, 60, -35).",
        },
        {
            "id": "Ramp_Volcano_02_WestFlankLeap",
            "base_y": 7.4,
            "position": (81.5, 8.7, -144.5),
            "size": (10.0, 2.6, 13.0),
            "aim_dir": (-0.88, 0.0, -0.475),
            "launch_velocity": 23.0,
            "notes": "Mid-west spiral overlook jump launching out toward the Forest border.",
        },
        {
            "id": "Ramp_Volcano_03_MagmaGateJump",
            "base_y": 0.15,
            "position": (92.0, 1.45, -62.0),
            "size": (10.0, 2.6, 13.0),
            "aim_dir": (0.64, 0.0, -0.768),
            "launch_velocity": 21.5,
            "notes": "SW volcanic gate ramp launching toward the volcano flank and Lava Cascade rail.",
        },
    ]

    manifest_ramps = []
    for rdef in ramp_defs:
        bm = bmesh.new()
        pos = rdef["position"]
        w, h, l = rdef["size"]
        ax, _, az = rdef["aim_dir"]
        alen = math.hypot(ax, az)
        ax, az = ax / alen, az / alen
        yaw = gltf_yaw_from_dir(ax, az)
        cy, sy = math.cos(yaw), math.sin(yaw)

        def to_world(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            wx = pos[0] + lx * cy + lz * sy
            wy = rdef["base_y"] + ly
            wz = pos[2] - lx * sy + lz * cy
            return (wx, wy, wz)

        hw, hl = w * 0.5, l * 0.5
        # Wedge ramp: entry low at +hl, launch lip high at -hl (local -Z is aim_dir!)
        v_bl0 = bm.verts.new(g2b(*to_world(-hw, 0.0, hl)))
        v_br0 = bm.verts.new(g2b(*to_world(hw, 0.0, hl)))
        v_bl1 = bm.verts.new(g2b(*to_world(-hw, 0.0, -hl)))
        v_br1 = bm.verts.new(g2b(*to_world(hw, 0.0, -hl)))
        v_tl1 = bm.verts.new(g2b(*to_world(-hw, h, -hl)))
        v_tr1 = bm.verts.new(g2b(*to_world(hw, h, -hl)))

        # Sloped launch surface, back wall, sides, underside
        for face_verts, mi in [
            ((v_bl0, v_br0, v_tr1, v_tl1), 0),  # ramp_deck
            ((v_br1, v_bl1, v_tl1, v_tr1), 1),  # forged_iron back wall
            ((v_bl1, v_bl0, v_tl1), 1),
            ((v_br0, v_br1, v_tr1), 1),
            ((v_bl0, v_bl1, v_br1, v_br0), 1),
        ]:
            f = bm.faces.new(face_verts)
            f.material_index = mi

        # 3 glowing molten-gold launch chevrons embedded slightly above the sloped deck
        for ci in range(3):
            u = 0.25 + ci * 0.28
            z_front = hl - (u + 0.10) * l
            z_back = hl - (u - 0.04) * l
            y_front = (u + 0.10) * h + 0.08
            y_back = (u - 0.04) * h + 0.08
            cw = hw * 0.62
            add_quad_g(
                bm,
                to_world(-cw, y_back, z_back),
                to_world(0.0, y_front, z_front),
                to_world(0.0, y_front + 0.02, z_front - 0.9),
                to_world(-cw, y_back + 0.02, z_back - 0.9),
                mat_idx=2,
            )
            add_quad_g(
                bm,
                to_world(0.0, y_front, z_front),
                to_world(cw, y_back, z_back),
                to_world(cw, y_back + 0.02, z_back - 0.9),
                to_world(0.0, y_front + 0.02, z_front - 0.9),
                mat_idx=2,
            )

        # Glowing side launch guide rails
        for side_s in (-1.0, 1.0):
            gx = side_s * (hw + 0.28)
            p_start = to_world(gx, 0.35, hl)
            p_end = to_world(gx, h + 0.45, -hl)
            add_tube_along_points_g(bm, [p_start, p_end], radius=0.22, sides=6, mat_idx=3)

        # Support plinth under mid-flank ramp so it anchors solidly into the mountain slope
        if rdef["id"] == "Ramp_Volcano_02_WestFlankLeap":
            add_box_g(
                bm,
                (pos[0], rdef["base_y"] - 3.6, pos[2]),
                (w + 1.4, 7.2, l + 1.4),
                yaw_rad=yaw,
                mat_idx=1,
            )

        finalize_mesh(
            rdef["id"],
            bm,
            root,
            [mats["ramp_deck"], mats["forged_iron"], mats["lava_core"], mats["lava_molten"]],
            smooth=False,
        )

        manifest_ramps.append(
            {
                "id": rdef["id"],
                "position": round3(pos),
                "size": round3(rdef["size"]),
                "yaw_deg": round(math.degrees(yaw), 2),
                "aim_direction": round3((ax, 0.0, az)),
                "launch_velocity": rdef["launch_velocity"],
                "notes": rdef["notes"],
            }
        )

    return manifest_ramps


def build_boost_pads(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build 5 glowing volcanic boost pads aligned with approaches, spiral road, and tunnel."""
    sp_mid_p = spiral_point(0.30)
    sp_mid_t = spiral_tangent(0.30)
    sp_top_p = spiral_point(0.70)
    sp_top_t = spiral_tangent(0.70)
    tun_mid_p = bezier2(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, 0.50)
    tun_mid_t = bezier2_tangent(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, 0.50)

    pad_defs = [
        (
            "BoostPad_Volcano_01",
            (85.5, 0.26, -71.5),
            (6.5, 0.18, 9.0),
            (0.75, 0.0, -0.66),
            24.0,
        ),
        (
            "BoostPad_Volcano_02",
            (sp_mid_p[0], sp_mid_p[1] + 0.12, sp_mid_p[2]),
            (6.2, 0.18, 9.0),
            sp_mid_t,
            25.0,
        ),
        (
            "BoostPad_Volcano_03",
            (sp_top_p[0], sp_top_p[1] + 0.12, sp_top_p[2]),
            (6.2, 0.18, 9.0),
            sp_top_t,
            26.0,
        ),
        (
            "BoostPad_Volcano_04",
            (tun_mid_p[0], tun_mid_p[1] + 0.12, tun_mid_p[2]),
            (6.4, 0.18, 9.5),
            tun_mid_t,
            28.0,
        ),
        (
            "BoostPad_Volcano_05",
            (124.0, 0.24, -32.0),
            (6.5, 0.18, 9.0),
            (0.0, 0.0, -1.0),
            24.0,
        ),
    ]

    manifest_pads = []
    for pid, pos, size, tangent, impulse in pad_defs:
        bm = bmesh.new()
        tx, ty, tz = tangent
        horiz = math.hypot(tx, tz) or 1.0
        yaw = gltf_yaw_from_dir(tx / horiz, tz / horiz)
        pitch = math.atan2(ty, horiz)
        w, h, l = size

        # Dark forged border + bright glowing inner pad + 2 hot gold chevrons
        add_box_g(bm, pos, (w + 0.7, h, l + 0.7), yaw_rad=yaw, pitch_rad=pitch, mat_idx=0)
        add_box_g(bm, (pos[0], pos[1] + 0.06, pos[2]), (w * 0.86, h * 0.75, l * 0.88), yaw_rad=yaw, pitch_rad=pitch, mat_idx=1)
        for offset_z in (-l * 0.2, l * 0.2):
            cy, sy = math.cos(yaw), math.sin(yaw)
            cx_c = pos[0] + offset_z * sy
            cz_c = pos[2] + offset_z * cy
            cy_c = pos[1] + 0.14 - offset_z * math.sin(pitch)
            add_box_g(bm, (cx_c, cy_c, cz_c), (w * 0.65, 0.08, 0.9), yaw_rad=yaw, pitch_rad=pitch, mat_idx=2)

        finalize_mesh(
            pid,
            bm,
            root,
            [mats["forged_iron"], mats["boost_pad"], mats["lava_core"]],
            smooth=False,
        )

        manifest_pads.append(
            {
                "id": pid,
                "position": round3(pos),
                "size": round3(size),
                "yaw_deg": round(math.degrees(yaw), 2),
                "impulse": impulse,
            }
        )

    return manifest_pads


def build_grind_rails(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build the high-risk Crater Rim Grind Rail + Lava Cascade Foothill Rail."""
    # 1. Crater Rim Grind Rail: curves 250 degrees around the exposed inner caldera rim
    crater_rail_pts = []
    crater_angles = [230.0, 260.0, 290.0, 325.0, 360.0, 35.0, 70.0, 105.0, 130.0]
    for idx, deg in enumerate(crater_angles):
        ang = math.radians(deg)
        u = idx / (len(crater_angles) - 1)
        r = 21.4
        y = 47.1 + 1.45 * math.sin(u * math.pi)
        crater_rail_pts.append((VCX + r * math.cos(ang), y, VCZ + r * math.sin(ang)))

    # 2. Lava Cascade Grind Rail: sweeps over the glowing SW magma pool
    cascade_rail_pts = [
        (106.0, 4.2, -57.0),
        (98.0, 5.8, -50.5),
        (90.0, 6.2, -48.5),
        (81.0, 5.2, -52.5),
        (74.0, 3.8, -58.5),
    ]

    rail_defs = [
        ("Rail_Volcano_CraterRim", crater_rail_pts, 45.6),
        ("Rail_Volcano_LavaCascade", cascade_rail_pts, 0.15),
    ]

    manifest_rails = []
    for rid, ctrl_pts, anchor_y in rail_defs:
        bm = bmesh.new()
        sampled = sample_open_spline(ctrl_pts, subdivs=4)
        # Main glowing molten-gold grind bar
        add_tube_along_points_g(bm, sampled, radius=0.34, sides=8, mat_idx=0)
        # Under-spine forged iron girder
        under_pts = [(p[0], p[1] - 0.42, p[2]) for p in sampled]
        add_tube_along_points_g(bm, under_pts, radius=0.22, sides=6, mat_idx=1)

        # Stanchion pillars anchoring the rail down to rock
        for idx, p in enumerate(ctrl_pts):
            if idx % 2 == 0 or idx == len(ctrl_pts) - 1:
                h_stanchion = max(1.2, p[1] - anchor_y)
                add_box_g(
                    bm,
                    (p[0], anchor_y + h_stanchion * 0.5, p[2]),
                    (0.55, h_stanchion, 0.55),
                    mat_idx=1,
                )
                add_box_g(
                    bm,
                    (p[0], anchor_y + 0.35, p[2]),
                    (1.3, 0.7, 1.3),
                    mat_idx=2,
                )

        finalize_mesh(
            rid,
            bm,
            root,
            [mats["rail_gold"], mats["forged_iron"], mats["obsidian_dark"]],
            smooth=False,
        )

        manifest_rails.append(
            {
                "id": rid,
                "points": [round3(p) for p in ctrl_pts],
            }
        )

    return manifest_rails


def build_item_spawn_markers(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Create high-value item/box/ability/machine_pad spawn anchors and pedestal markers."""
    sp_w = spiral_point(0.10)
    sp_e = spiral_point(0.50)
    sp_u = spiral_point(0.85)
    sp_top = spiral_point(1.00)
    tun_a = bezier2(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, 0.35)
    tun_b = bezier2(TUNNEL_P0, TUNNEL_P1, TUNNEL_P2, 0.72)

    spawn_defs = [
        ("PatchSpawn_Volcano_01", (159.5, 46.8, -120.0), "box", "solar_box", "East Crater Rim Solar Strongbox"),
        ("PatchSpawn_Volcano_02", (119.5, 46.8, -101.0), "box", "solar_box", "Summit Launch Deck Solar Strongbox"),
        ("PatchSpawn_Volcano_03", (135.0, 49.4, -141.4), "patch", "all_up", "Crater Rim Grind Rail North Apex"),
        ("PatchSpawn_Volcano_04", (135.0, 46.8, -96.0), "ability", "solar_flare", "South Crater Rim Overlook"),
        ("PatchSpawn_Volcano_05", (sp_top[0], sp_top[1] + 1.2, sp_top[2]), "patch", "glide", "NW Crater Rim Spiral Arrival"),
        ("PatchSpawn_Volcano_06", (tun_a[0] + 2.0, tun_a[1] + 1.1, tun_a[2]), "box", "solar_box", "Lava-Tube Cavern Hidden Strongbox"),
        ("PatchSpawn_Volcano_07", (tun_b[0], tun_b[1] + 1.1, tun_b[2]), "patch", "boost", "Lava-Tube East Bend"),
        ("PatchSpawn_Volcano_08", (193.5, 1.3, -98.0), "ability", "solar_flare", "ESE Lava-Tube Exit Terrace"),
        ("PatchSpawn_Volcano_09", (sp_w[0], sp_w[1] + 1.2, sp_w[2]), "patch", "top_speed", "West Spiral Ascent Curve"),
        ("PatchSpawn_Volcano_10", (sp_e[0], sp_e[1] + 1.2, sp_e[2]), "patch", "charge", "East Spiral Ascent Curve"),
        ("PatchSpawn_Volcano_11", (sp_u[0], sp_u[1] + 1.2, sp_u[2]), "ability", "plasma_arc", "Upper WSW Spiral Overlook"),
        ("PatchSpawn_Volcano_12", (55.5, 1.2, -108.0), "box", "crimson_box", "Western Magma Bridge Basalt Plaza"),
        ("PatchSpawn_Volcano_13", (90.0, 7.2, -48.5), "patch", "offense", "Lava Cascade Grind Rail Apex"),
        ("PatchSpawn_Volcano_14", (82.0, 0.55, -56.0), "machine_pad", "wing_star", "SW Volcanic Gate Machine Pad"),
    ]

    manifest_spawns = []
    for sid, pos, category, preferred_id, location_label in spawn_defs:
        # Place clean forged basalt spawn node marker in GLB (pedestal for grounded/machine_pad spawns)
        if category == "machine_pad":
            bm = bmesh.new()
            add_hex_prism_g(bm, pos[0], 0.1, pos[2], radius=3.4, height=0.45, sides=8, mat_side=0, mat_top=1)
            add_hex_prism_g(bm, pos[0], 0.52, pos[2], radius=2.5, height=0.10, sides=8, mat_side=2, mat_top=2)
            finalize_mesh(
                sid,
                bm,
                root,
                [mats["forged_iron"], mats["obsidian_dark"], mats["lava_core"]],
                smooth=False,
            )
        else:
            # Lightweight Empty anchor node in GLB following PatchSpawn_Volcano_* naming
            empty = bpy.data.objects.new(sid, None)
            empty.location = g2b(*pos)
            bpy.context.scene.collection.objects.link(empty)
            empty.parent = root

        manifest_spawns.append(
            {
                "id": sid,
                "position": round3(pos),
                "category": category,
                "preferred_id": preferred_id,
                "location": location_label,
            }
        )

    return manifest_spawns


# ---------------------------------------------------------------------------
# Export & Verification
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
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
    if not gltf.get("scenes") or not gltf["scenes"][0].get("nodes"):
        raise RuntimeError("GLB missing valid scenes[0]")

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
    boost_pads: list[dict[str, Any]],
    ramps: list[dict[str, Any]],
    rails: list[dict[str, Any]],
    item_spawns: list[dict[str, Any]],
) -> None:
    manifest = {
        "biome_id": "volcano",
        "name": "Magma Volcano",
        "model": "models/biomes/volcano_district.glb",
        "center": list(BIOME_CENTER),
        "radius": BIOME_RADIUS,
        "crater_center": [VCX, CRATER_LAKE_Y, VCZ],
        "summit_height": SUMMIT_Y,
        "connections": {
            "city_sw": [74.0, 0.2, -64.0],
            "forest_w": [60.0, 0.2, -114.0],
            "harbor_s": [124.0, 0.2, -44.0],
            "sky_garden_target": list(SKY_GARDEN_TARGET),
        },
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": rails,
        "item_spawns": item_spawns,
        "updrafts": [
            {
                "id": "Updraft_Volcano_CraterThermal",
                "position": [VCX, CRATER_LAKE_Y, VCZ],
                "radius": CRATER_UPDRAFT_RADIUS,
                "min_y": CRATER_LAKE_Y,
                "max_y": 70.0,
                "lift_velocity": 26.0,
                "target_height": 70.0,
                "notes": "Glowing molten crater thermal column launching gliders toward y=70m to reach the Floating Sky Garden.",
            }
        ],
        "landmarks": [
            {
                "id": "Volcano_CraterLake",
                "name": "Molten Crater Lake",
                "position": [VCX, CRATER_LAKE_Y, VCZ],
                "radius": 18.0,
                "description": "Incandescent molten orange-gold lava lake recessed inside the 46m terraced obsidian caldera.",
            },
            {
                "id": "Collider_Volcano_SpiralRoad",
                "name": "Spiral Obsidian Ascent Road",
                "position": round3(spiral_point(0.0)),
                "summit_position": round3(spiral_point(1.0)),
                "description": "Wide 10.8m volcanic ascent highway winding 1.25 turns from the SW City approach up to the NW Crater Rim.",
            },
            {
                "id": "Collider_Volcano_LavaTube",
                "name": "Lava-Tube Cave Tunnel",
                "position": round3(TUNNEL_P1),
                "portals": [round3(TUNNEL_P0), round3(TUNNEL_P2)],
                "description": "Subterranean volcanic cavern slicing through the SE base of the volcano with a molten gutter and hidden Solar Strongbox.",
            },
            {
                "id": "Collider_Volcano_Bridge_West",
                "name": "Western Magma Bridge",
                "position": [60.0, 2.2, -114.0],
                "description": "Forged-stone arched bridge crossing the Western Lava Cascade toward the Forest biome.",
            },
            {
                "id": "Collider_Volcano_Bridge_SW",
                "name": "Southwestern Magma Bridge",
                "position": [74.0, 2.3, -64.0],
                "description": "Forged-stone arched bridge connecting the Central City road onto the volcano's Spiral Ascent.",
            },
            {
                "id": "Collider_Volcano_Bridge_South",
                "name": "Southern Magma Bridge",
                "position": [124.0, 2.2, -44.0],
                "description": "Forged-stone arched bridge crossing the Southern Lava Cascade from the Harbor biome.",
            },
        ],
    }
    MANIFEST_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_OUTPUT_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("VolcanoDistrict", None)
    bpy.context.scene.collection.objects.link(root)

    build_volcano_base_apron(root, mats)
    build_terraced_volcano_cone(root, mats)
    build_crater_lake_and_updraft(root, mats)
    build_spiral_ascent_road(root, mats)
    build_lava_tube_tunnel(root, mats)
    build_lava_rivers_and_bridges(root, mats)
    build_basalt_columns_and_crystals(root, mats)

    ramps = build_launch_ramps(root, mats)
    boost_pads = build_boost_pads(root, mats)
    rails = build_grind_rails(root, mats)
    item_spawns = build_item_spawn_markers(root, mats)

    export_glb(GLB_OUTPUT_PATH)
    stats = verify_glb(GLB_OUTPUT_PATH)
    write_manifest(boost_pads, ramps, rails, item_spawns)

    print("Magma Volcano biome generated successfully:")
    print(f"  GLB:       {GLB_OUTPUT_PATH.relative_to(REPO_ROOT)}")
    print(f"  Manifest:  {MANIFEST_OUTPUT_PATH.relative_to(REPO_ROOT)}")
    print(f"  Size:      {stats['file_bytes']:,} bytes ({stats['file_bytes'] / 1024:.1f} KB)")
    print(f"  Triangles: {stats['triangles']:,}")
    print(f"  Nodes:     {stats['nodes']}, Meshes: {stats['meshes']}, Materials: {stats['materials']}")
    print(f"  Bounds Y-up: min={stats['bounds_min']} max={stats['bounds_max']}")


if __name__ == "__main__":
    main()
