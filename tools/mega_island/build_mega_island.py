#!/usr/bin/env python3
"""Blender 5.2 generator & regional assembler for Starstride's 1,600 m Mega Island.

Builds the cohesive 1,600 m (10x GameCube City Trial area) continuous sculpted
Mega-Island terrain base (`assets/models/mega/mega_base.glb`) and coordinates
full assembly (`--assemble`) with all regional biome and connector builders into the unified
playable world (`assets/models/tracks/sunport_city.glb`).

Coordinate convention: glTF +Y up, 1 unit = 1 meter, North = -Z, East = +X.
Blender maps (bx, by, bz) -> (bx, bz, -by) on glTF export with `export_yup=True`,
so `to_b((gx, gy, gz)) = Vector((gx, -gz, gy))`.

Usage:
  Default mode (build standalone terrain base + mega_base.json):
      blender --background --python tools/mega_island/build_mega_island.py

  Assemble mode (build base + import all available region GLBs + merge manifests):
      blender --background --python tools/mega_island/build_mega_island.py -- --assemble
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

# Ensure sibling `mega_field.py` is importable regardless of Blender's cwd/sys.path
SCRIPT_PATH = Path(__file__).resolve()
MEGA_TOOLS_DIR = SCRIPT_PATH.parent
REPO_ROOT = MEGA_TOOLS_DIR.parents[1]
if str(MEGA_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(MEGA_TOOLS_DIR))

from mega_field import (  # noqa: E402
    BIOME_CENTERS,
    GARAGE_ANCHORS,
    ISLAND_RADIUS,
    OCEAN_RADIUS,
    clamp,
    coast_radius,
    dominant_biome,
    lerp,
    lerp3,
    river_distance,
    smoothstep,
    terrain_color,
    terrain_height,
)

# ---------------------------------------------------------------------------
# Repository Paths (strictly relative to script location; no personal paths)
# ---------------------------------------------------------------------------

MEGA_MODELS_DIR = REPO_ROOT / "assets" / "models" / "mega"
TRACKS_MODELS_DIR = REPO_ROOT / "assets" / "models" / "tracks"

MEGA_BASE_GLB = MEGA_MODELS_DIR / "mega_base.glb"
MEGA_BASE_JSON = MEGA_TOOLS_DIR / "mega_base.json"
UNIFIED_ISLAND_GLB = TRACKS_MODELS_DIR / "sunport_city.glb"
MERGED_MANIFEST_JSON = MEGA_TOOLS_DIR / "mega_island_manifest.json"

OCEAN_Y = -1.55

CANONICAL_REGION_NAMES = [
    "city",
    "forest",
    "volcano",
    "western",
    "harbor",
    "glacier",
    "meadows",
    "cavern",
    "sky_citadel",
    "connectors",
]

CANONICAL_REGION_GLBS = [f"{name}.glb" for name in CANONICAL_REGION_NAMES]
CANONICAL_MANIFESTS = ["mega_base.json"] + [f"{name}.json" for name in CANONICAL_REGION_NAMES]


def rel_posix(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.name


# ---------------------------------------------------------------------------
# Blender Coordinate, Material & BMesh Utilities
# ---------------------------------------------------------------------------


def to_b(pos: tuple[float, float, float]) -> Vector:
    """Convert glTF (x, y_up, z_south) -> Blender (x, y_north, z_up)."""
    return Vector((float(pos[0]), -float(pos[2]), float(pos[1])))


def srgb_to_lin(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    out = []
    for c in rgb:
        c = clamp(float(c), 0.0, 1.0)
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (out[0], out[1], out[2])


MAT_CACHE: dict[str, bpy.types.Material] = {}


def get_mat(
    name: str,
    rgb: tuple[float, float, float],
    *,
    roughness: float = 0.55,
    metallic: float = 0.0,
    emissive: tuple[float, float, float] | None = None,
    emit_strength: float = 0.0,
) -> bpy.types.Material:
    if name in MAT_CACHE:
        return MAT_CACHE[name]
    mat = bpy.data.materials.new(name)
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    lin = srgb_to_lin(rgb)
    bsdf.inputs["Base Color"].default_value = (lin[0], lin[1], lin[2], 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emissive is not None and emit_strength > 0.0:
        elin = srgb_to_lin(emissive)
        bsdf.inputs["Emission Color"].default_value = (elin[0], elin[1], elin[2], 1.0)
        bsdf.inputs["Emission Strength"].default_value = emit_strength
    MAT_CACHE[name] = mat
    return mat


def get_vcol_mat(
    name: str,
    *,
    roughness: float = 0.82,
    metallic: float = 0.0,
    layer_name: str = "Col",
) -> bpy.types.Material:
    if name in MAT_CACHE:
        return MAT_CACHE[name]
    mat = bpy.data.materials.new(name)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    vcol = nt.nodes.new("ShaderNodeVertexColor")
    vcol.layer_name = layer_name
    nt.links.new(vcol.outputs["Color"], bsdf.inputs["Base Color"])
    MAT_CACHE[name] = mat
    return mat


def link_obj(obj: bpy.types.Object, parent: bpy.types.Object | None = None) -> bpy.types.Object:
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def set_smooth(mesh: bpy.types.Mesh, smooth: bool = True) -> None:
    if len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [smooth] * len(mesh.polygons))
    mesh.update()


def make_mesh_obj(
    name: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material | list[bpy.types.Material],
    *,
    smooth: bool = True,
    parent: bpy.types.Object | None = None,
) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh, smooth=smooth)
    obj = bpy.data.objects.new(name, mesh)
    if isinstance(mat, list):
        for m in mat:
            obj.data.materials.append(m)
    else:
        obj.data.materials.append(mat)
    return link_obj(obj, parent)


def add_cylinder(
    bm: bmesh.types.BMesh,
    center_gltf: tuple[float, float, float],
    r_bot: float,
    r_top: float,
    height: float,
    *,
    segs: int = 10,
    rot_matrix: Matrix | None = None,
    mat_idx: int = 0,
    cap_ends: bool = True,
) -> None:
    xform = Matrix.Translation(to_b(center_gltf))
    if rot_matrix is not None:
        xform = xform @ rot_matrix
    res = bmesh.ops.create_cone(
        bm,
        cap_ends=cap_ends,
        cap_tris=False,
        segments=segs,
        radius1=r_bot,
        radius2=r_top,
        depth=height,
        matrix=xform,
    )
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_sphere(
    bm: bmesh.types.BMesh,
    center_gltf: tuple[float, float, float],
    rx: float,
    ry: float,
    rz: float,
    *,
    segs: int = 8,
    rings: int = 5,
    mat_idx: int = 0,
) -> None:
    xform = Matrix.Translation(to_b(center_gltf)) @ Matrix.Diagonal((rx, rz, ry, 1.0))
    res = bmesh.ops.create_uvsphere(
        bm, u_segments=segs, v_segments=rings, radius=1.0, matrix=xform
    )
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_torus(
    bm: bmesh.types.BMesh,
    center_gltf: tuple[float, float, float],
    major_r: float,
    minor_r: float,
    *,
    maj_segs: int = 14,
    min_segs: int = 6,
    rot_matrix: Matrix | None = None,
    mat_idx: int = 0,
) -> None:
    xform = Matrix.Translation(to_b(center_gltf))
    if rot_matrix is not None:
        xform = xform @ rot_matrix
    ring_verts: list[list[bmesh.types.BMVert]] = []
    for i in range(maj_segs):
        a = 2.0 * math.pi * i / maj_segs
        ca, sa = math.cos(a), math.sin(a)
        ring = []
        for j in range(min_segs):
            b = 2.0 * math.pi * j / min_segs
            r = major_r + minor_r * math.cos(b)
            ring.append(bm.verts.new(xform @ Vector((r * ca, r * sa, minor_r * math.sin(b)))))
        ring_verts.append(ring)
    for i in range(maj_segs):
        r0, r1 = ring_verts[i], ring_verts[(i + 1) % maj_segs]
        for j in range(min_segs):
            jn = (j + 1) % min_segs
            f = bm.faces.new((r0[j], r1[j], r1[jn], r0[jn]))
            f.material_index = mat_idx


def add_flat_ribbon(
    bm: bmesh.types.BMesh,
    pts_gltf: list[tuple[float, float, float]],
    width: float | list[float],
    *,
    mat_idx: int = 0,
    closed: bool = False,
) -> None:
    """Single-sided upward-facing ribbon strip (2 tris per segment) for foam, water & lane stripes."""
    n = len(pts_gltf)
    if n < 2:
        return
    bpts = [to_b(p) for p in pts_gltf]
    up = Vector((0.0, 0.0, 1.0))
    pairs: list[tuple[bmesh.types.BMVert, bmesh.types.BMVert]] = []
    for i in range(n):
        if closed:
            tang = bpts[(i + 1) % n] - bpts[(i - 1) % n]
        elif i == 0:
            tang = bpts[1] - bpts[0]
        elif i == n - 1:
            tang = bpts[-1] - bpts[-2]
        else:
            tang = bpts[i + 1] - bpts[i - 1]
        tang = Vector((tang.x, tang.y, 0.0))
        if tang.length < 1e-5:
            tang = Vector((1.0, 0.0, 0.0))
        else:
            tang.normalize()
        side = tang.cross(up)
        side = Vector((1.0, 0.0, 0.0)) if side.length < 1e-5 else side.normalized()
        w = width[i] if isinstance(width, list) else width
        hw = w * 0.5
        p = bpts[i]
        pairs.append((bm.verts.new(p - side * hw), bm.verts.new(p + side * hw)))

    seg_count = n if closed else n - 1
    for i in range(seg_count):
        a0, a1 = pairs[i]
        b0, b1 = pairs[(i + 1) % n]
        # Winding: (a0 -> a1 = +side) x (a1 -> b1 = +tang) = +up (+Z)
        f = bm.faces.new((a0, a1, b1, b0))
        f.material_index = mat_idx


def catmull_rom_2d(
    ctrl_pts: list[tuple[float, float]],
    samples_per_seg: int = 8,
    closed: bool = False,
) -> list[tuple[float, float]]:
    n = len(ctrl_pts)
    out: list[tuple[float, float]] = []
    seg_count = n if closed else n - 1
    for i in range(seg_count):
        p0 = ctrl_pts[(i - 1) % n if closed else max(0, i - 1)]
        p1 = ctrl_pts[i % n]
        p2 = ctrl_pts[(i + 1) % n]
        p3 = ctrl_pts[(i + 2) % n if closed else min(n - 1, i + 2)]
        for s in range(samples_per_seg):
            t = s / samples_per_seg
            t2, t3 = t * t, t * t * t
            x = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            z = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, z))
    if not closed:
        out.append(ctrl_pts[-1])
    return out


# ---------------------------------------------------------------------------
# 1. Continuous 164x164 Sculpted Mega-Island Terrain Base
# ---------------------------------------------------------------------------


def build_continuous_terrain(root: bpy.types.Object) -> None:
    """152x152 smooth-shaded continuous organic terrain grid covering [-840..+840]."""
    grid_n = 152
    extent = 840.0
    step = (2.0 * extent) / grid_n

    bm = bmesh.new()
    verts: list[list[bmesh.types.BMVert | None]] = [
        [None] * (grid_n + 1) for _ in range(grid_n + 1)
    ]
    heights: list[list[float]] = [[0.0] * (grid_n + 1) for _ in range(grid_n + 1)]

    for iz in range(grid_n + 1):
        z = -extent + iz * step
        for ix in range(grid_n + 1):
            x = -extent + ix * step
            y = terrain_height(x, z)
            heights[iz][ix] = y

    # Only allocate vertices that belong to visible island/seabed quads (culls deep offshore floor)
    def get_vert(iz: int, ix: int) -> bmesh.types.BMVert:
        v = verts[iz][ix]
        if v is None:
            x = -extent + ix * step
            z = -extent + iz * step
            v = bm.verts.new(to_b((x, heights[iz][ix], z)))
            verts[iz][ix] = v
        return v

    for iz in range(grid_n):
        for ix in range(grid_n):
            h00 = heights[iz][ix]
            h10 = heights[iz][ix + 1]
            h11 = heights[iz + 1][ix + 1]
            h01 = heights[iz + 1][ix]
            if max(h00, h10, h11, h01) < -11.35:
                continue
            # Winding: v00->v01 is -Y_b (+Z_gltf), v01->v11 is +X_b; (-Y) x (+X) = +Z_b (UPWARD!)
            v00 = get_vert(iz, ix)
            v01 = get_vert(iz + 1, ix)
            v11 = get_vert(iz + 1, ix + 1)
            v10 = get_vert(iz, ix + 1)
            bm.faces.new((v00, v01, v11, v10))

    bm.normal_update()

    # Direct sRGB BYTE_COLOR vertex color (NO double sRGB->linear conversion!)
    color_layer = bm.loops.layers.color.new("Col")
    for f in bm.faces:
        for loop in f.loops:
            v = loop.vert
            gx, gy, gz = v.co.x, v.co.z, -v.co.y
            slope = 1.0 - clamp(v.normal.z, 0.0, 1.0)
            loop[color_layer] = terrain_color(gx, gz, gy, slope)

    mesh = bpy.data.meshes.new("Collider_Ground_MegaIsland_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh, smooth=True)

    obj = bpy.data.objects.new("Collider_Ground_MegaIsland", mesh)
    obj.data.materials.append(get_vcol_mat("MegaTerrainVCol", roughness=0.80, metallic=0.0))
    link_obj(obj, root)


# ---------------------------------------------------------------------------
# 2. Turquoise-to-Cobalt Ocean, Organic Surf Foam & 18 Offshore Sea Stacks
# ---------------------------------------------------------------------------


def find_waterline_radius(theta: float, water_y: float = OCEAN_Y) -> float:
    """Binary-search exact organic shoreline radius along ray `theta` around `coast_radius`."""
    cr = coast_radius(theta)
    ct, st = math.cos(theta), math.sin(theta)
    lo = max(280.0, cr - 185.0)
    hi = cr + 65.0
    # Ensure lo is inland (above water) if possible
    if terrain_height(lo * ct, lo * st) < water_y:
        lo = max(180.0, lo - 120.0)
    for _ in range(12):
        mid = 0.5 * (lo + hi)
        if terrain_height(mid * ct, mid * st) >= water_y:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def build_ocean_foam_and_seastacks(root: bpy.types.Object) -> None:
    """Sparkling ocean out to r=1,250 m, organic surf foam, and 18 offshore sea-stack islets."""
    # --- Sparkling Turquoise-to-Cobalt Ocean (r = 340..1,250 m) ---
    bm_sea = bmesh.new()
    segs = 72
    ring_radii = [
        340.0, 440.0, 520.0, 585.0, 645.0, 700.0, 755.0,
        815.0, 885.0, 965.0, 1055.0, 1150.0, float(OCEAN_RADIUS),
    ]
    sea_rings: list[list[bmesh.types.BMVert]] = []
    for rad in ring_radii:
        ring = []
        for s in range(segs):
            th = 2.0 * math.pi * s / segs
            sx, sz = rad * math.cos(th), rad * math.sin(th)
            sy = (
                OCEAN_Y
                + 0.24 * math.sin(sx * 0.022 + sz * 0.019)
                + 0.14 * math.cos(sx * 0.037 - sz * 0.031)
            )
            ring.append(bm_sea.verts.new(to_b((sx, sy, sz))))
        sea_rings.append(ring)

    for ir in range(len(ring_radii) - 1):
        for s in range(segs):
            sn = (s + 1) % segs
            # Winding: (s -> sn) x (ir -> ir+1) = +Z_b (UPWARD!)
            bm_sea.faces.new(
                (sea_rings[ir][s], sea_rings[ir][sn], sea_rings[ir + 1][sn], sea_rings[ir + 1][s])
            )

    bm_sea.normal_update()
    sea_col = bm_sea.loops.layers.color.new("Col")
    for f in bm_sea.faces:
        for loop in f.loops:
            gx, gz = loop.vert.co.x, -loop.vert.co.y
            th = math.atan2(gz, gx)
            offshore = max(0.0, math.hypot(gx, gz) - coast_radius(th))
            t_mid = smoothstep(0.0, 180.0, offshore)
            t_deep = smoothstep(140.0, 520.0, offshore)
            c = lerp3((0.18, 0.90, 0.96), (0.10, 0.62, 0.92), t_mid)
            c = lerp3(c, (0.06, 0.30, 0.74), t_deep)
            # Direct sRGB BYTE_COLOR
            loop[sea_col] = (c[0], c[1], c[2], 1.0)

    sea_mesh = bpy.data.meshes.new("Island_Ocean_Mesh")
    bm_sea.to_mesh(sea_mesh)
    bm_sea.free()
    set_smooth(sea_mesh, smooth=True)
    sea_obj = bpy.data.objects.new("Island_Ocean", sea_mesh)
    sea_obj.data.materials.append(get_vcol_mat("MegaOceanVCol", roughness=0.16, metallic=0.05))
    link_obj(sea_obj, root)

    # --- Organic White Surf Foam Hugging Waterline & Coastline ---
    bm_foam = bmesh.new()
    foam_segs = 144
    inner_foam: list[tuple[float, float, float]] = []
    outer_foam: list[tuple[float, float, float]] = []
    for s in range(foam_segs):
        th = 2.0 * math.pi * s / foam_segs
        wr = find_waterline_radius(th, OCEAN_Y)
        wobble = 3.2 * math.sin(th * 19.0 + 0.7) + 1.8 * math.cos(th * 31.0 - 0.4)
        r_in = wr + 4.5 + wobble
        r_out = wr + 19.0 + 4.5 * math.sin(th * 13.0 - 1.1)
        ct, st = math.cos(th), math.sin(th)
        inner_foam.append((r_in * ct, OCEAN_Y + 0.32, r_in * st))
        outer_foam.append((r_out * ct, OCEAN_Y + 0.24, r_out * st))

    add_flat_ribbon(bm_foam, inner_foam, width=10.5, mat_idx=0, closed=True)
    add_flat_ribbon(bm_foam, outer_foam, width=4.2, mat_idx=1, closed=True)

    make_mesh_obj(
        "Island_ShoreFoam",
        bm_foam,
        [
            get_mat(
                "ShoreFoamBright",
                (0.96, 0.99, 1.0),
                roughness=0.35,
                emissive=(0.82, 0.96, 1.0),
                emit_strength=0.28,
            ),
            get_mat(
                "ShoreFoamBreaker",
                (0.82, 0.96, 1.0),
                roughness=0.30,
                emissive=(0.55, 0.88, 0.98),
                emit_strength=0.18,
            ),
        ],
        smooth=True,
        parent=root,
    )

    # --- 18 Scenic Offshore Rocky Sea-Stack Islets ---
    bm_stacks = bmesh.new()
    mat_limestone = get_mat("SeaStackLimestone", (0.58, 0.54, 0.48), roughness=0.84)
    mat_grass = get_mat("SeaStackEmeraldCap", (0.28, 0.80, 0.38), roughness=0.72)
    mat_basalt = get_mat("SeaStackBasalt", (0.22, 0.19, 0.24), roughness=0.82)
    mat_redrock = get_mat("SeaStackRedrock", (0.84, 0.42, 0.22), roughness=0.80)
    mat_snow = get_mat("SeaStackFrostCap", (0.90, 0.96, 1.0), roughness=0.45)
    mat_sand = get_mat("SeaStackSandbar", (0.96, 0.88, 0.60), roughness=0.78)

    for k in range(18):
        ang = k * (2.0 * math.pi / 18.0) + 0.14 + 0.04 * math.sin(k * 2.3)
        cr = coast_radius(ang)
        offshore_dist = 82.0 + (k % 3) * 58.0 + ((k * 7) % 5) * 14.0
        dist = min(float(OCEAN_RADIUS) - 85.0, cr + offshore_dist)
        sx, sz = dist * math.cos(ang), dist * math.sin(ang)

        # Match offshore islet rock & cap palette to the neighboring coastal biome
        ang_signed = math.atan2(sz, sx)
        if -2.15 < ang_signed < -1.00:
            rock_m, cap_m = 0, 4  # Glacier northern icy sea stacks
        elif -1.00 <= ang_signed < 0.05:
            rock_m, cap_m = 2, 2  # Volcano NE basalt spires
        elif 1.95 < ang_signed < 3.05:
            rock_m, cap_m = 3, 3  # Western SW redrock sea stacks
        else:
            rock_m, cap_m = 0, 1  # Lush limestone & emerald-capped islets

        sh = 24.0 + (k % 4) * 13.5 + ((k * 3) % 3) * 6.0
        sr = 14.0 + (k % 3) * 8.5
        tilt = Euler(
            (0.06 * math.sin(k * 1.9), 0.06 * math.cos(k * 1.3), k * 0.7), "XYZ"
        ).to_matrix().to_4x4()

        # Sandbar / rocky shoal skirt at waterline
        add_cylinder(
            bm_stacks,
            (sx, OCEAN_Y - 0.3, sz),
            sr * 1.42,
            sr * 1.08,
            3.6,
            segs=8,
            mat_idx=5 if rock_m == 0 else rock_m,
        )
        # Main sculpted sea stack column
        add_cylinder(
            bm_stacks,
            (sx, OCEAN_Y + sh * 0.45, sz),
            sr,
            sr * 0.58,
            sh,
            segs=8,
            rot_matrix=tilt,
            mat_idx=rock_m,
        )
        # Organic lush/icy crown cap
        add_sphere(
            bm_stacks,
            (sx, OCEAN_Y + sh * 0.90, sz),
            sr * 0.74,
            5.8 + (k % 3) * 1.8,
            sr * 0.68,
            segs=8,
            rings=5,
            mat_idx=cap_m,
        )
        # Companion needle spire on every other sea stack for silhouette variety
        if k % 2 == 0:
            ox = sx + (sr * 1.25) * math.cos(ang + 1.15)
            oz = sz + (sr * 1.25) * math.sin(ang + 1.15)
            sh2 = sh * 0.56
            sr2 = sr * 0.48
            add_cylinder(
                bm_stacks,
                (ox, OCEAN_Y + sh2 * 0.44, oz),
                sr2,
                sr2 * 0.35,
                sh2,
                segs=7,
                mat_idx=rock_m,
            )

    make_mesh_obj(
        "Visual_OffshoreSeaStacks",
        bm_stacks,
        [mat_limestone, mat_grass, mat_basalt, mat_redrock, mat_snow, mat_sand],
        smooth=True,
        parent=root,
    )


# ---------------------------------------------------------------------------
# 3. 16 Billowing Sunlit Horizon Cloud Banks (y = 210..260 m)
# ---------------------------------------------------------------------------


def build_horizon_clouds(root: bpy.types.Object) -> None:
    """High sweeping ring of 16 billowing sunlit horizon cloud banks for flight parallax."""
    bm = bmesh.new()
    mat_cloud_sun = get_mat(
        "HorizonCloudSunlit",
        (1.0, 0.99, 0.97),
        roughness=0.92,
        emissive=(0.98, 0.97, 0.95),
        emit_strength=0.22,
    )
    mat_cloud_soft = get_mat(
        "HorizonCloudCream",
        (0.95, 0.97, 1.0),
        roughness=0.94,
        emissive=(0.86, 0.92, 1.0),
        emit_strength=0.16,
    )

    for k in range(16):
        ang = k * (2.0 * math.pi / 16.0) + 0.11
        rad = 910.0 + (k % 4) * 78.0
        cx, cz = rad * math.cos(ang), rad * math.sin(ang)
        cy = 212.0 + ((k * 13) % 16) * 3.1  # spans y = 212..258.5 m

        # Tangential direction along the horizon ring so clouds elongate gracefully
        tx, tz = -math.sin(ang), math.cos(ang)
        rx_dir, rz_dir = math.cos(ang), math.sin(ang)
        scale = 0.88 + (k % 3) * 0.16

        # Central billowing cumulus dome
        add_sphere(
            bm,
            (cx, cy + 7.5 * scale, cz),
            56.0 * scale,
            24.0 * scale,
            44.0 * scale,
            segs=8,
            rings=5,
            mat_idx=0,
        )
        # Left & right flanking cumulus lobes
        add_sphere(
            bm,
            (cx + tx * 46.0 * scale, cy - 1.5, cz + tz * 46.0 * scale),
            42.0 * scale,
            18.5 * scale,
            34.0 * scale,
            segs=8,
            rings=4,
            mat_idx=0,
        )
        add_sphere(
            bm,
            (cx - tx * 44.0 * scale, cy - 2.5, cz - tz * 44.0 * scale),
            40.0 * scale,
            17.5 * scale,
            32.0 * scale,
            segs=8,
            rings=4,
            mat_idx=1,
        )
        # Soft sunlit turret puff offset slightly inward/upward
        add_sphere(
            bm,
            (
                cx + tx * 15.0 * scale - rx_dir * 14.0 * scale,
                cy + 14.5 * scale,
                cz + tz * 15.0 * scale - rz_dir * 14.0 * scale,
            ),
            30.0 * scale,
            16.0 * scale,
            26.0 * scale,
            segs=7,
            rings=4,
            mat_idx=0,
        )

    make_mesh_obj(
        "Visual_HorizonClouds",
        bm,
        [mat_cloud_sun, mat_cloud_soft],
        smooth=True,
        parent=root,
    )


# ---------------------------------------------------------------------------
# 4. Flowing Curved Terrain-Draped Grand Scenic Freeway, Valley Roads & River
# ---------------------------------------------------------------------------


def road_elevation(x: float, z: float, clearance: float = 0.35) -> float:
    """Terrain-draped road height with gentle causeway vaulting over the carved river channel."""
    h = terrain_height(x, z)
    # Keep coastal roads dry above ocean surface
    base_y = max(1.15, h) + clearance
    # Gracefully bridge over the carved Woodland-to-Harbor riverbed
    r = math.hypot(x, z)
    if r > 115.0 and (x < 45.0 or z > 65.0):
        rd = river_distance(x, z)
        if rd < 28.0:
            bridge_lift = 3.2 * smoothstep(28.0, 9.0, rd)
            base_y = max(base_y, max(h + 2.8, 1.8) + bridge_lift * 0.45)
    return base_y


def add_terrain_draped_road(
    bm: bmesh.types.BMesh,
    pts_xz: list[tuple[float, float]],
    width: float,
    *,
    pavement_mat: int = 0,
    stripe_mat: int | None = 3,
    stripe_width: float = 1.4,
    skirt_depth: float = 2.0,
    clearance: float = 0.35,
    closed: bool = False,
) -> None:
    """Build a terrain-hugging road deck with sloped embankment skirts & optional golden stripe."""
    n = len(pts_xz)
    if n < 2:
        return

    hw = width * 0.5
    profiles: list[tuple[bmesh.types.BMVert, bmesh.types.BMVert, bmesh.types.BMVert, bmesh.types.BMVert]] = []
    stripe_pts: list[tuple[float, float, float]] = []

    for i in range(n):
        cx, cz = pts_xz[i]
        if closed:
            px, pz = pts_xz[(i - 1) % n]
            nx, nz = pts_xz[(i + 1) % n]
        elif i == 0:
            px, pz = pts_xz[0]
            nx, nz = pts_xz[1]
        elif i == n - 1:
            px, pz = pts_xz[-2]
            nx, nz = pts_xz[-1]
        else:
            px, pz = pts_xz[i - 1]
            nx, nz = pts_xz[i + 1]

        tx, tz = nx - px, nz - pz
        tl = math.hypot(tx, tz)
        if tl < 1e-5:
            tx, tz = 1.0, 0.0
        else:
            tx /= tl
            tz /= tl

        # Right-hand perpendicular in glTF XZ plane (in Blender XY: tang=(tx,-tz), right=tang x up=(-tz,-tx))
        # In glTF XZ: right = (-tz, tx) corresponds to Blender (-tz, -tx) = tang_b x up_b!
        rx, rz = -tz, tx

        lx, lz = cx - rx * hw, cz - rz * hw
        rxp, rzp = cx + rx * hw, cz + rz * hw

        yc = road_elevation(cx, cz, clearance=clearance)
        yl_raw = road_elevation(lx, lz, clearance=clearance)
        yr_raw = road_elevation(rxp, rzp, clearance=clearance)

        # Follow hillside cross-slope smoothly while capping extreme roll for comfortable driving
        max_bank = width * 0.14
        yl = clamp(yl_raw, yc - max_bank, yc + max_bank)
        yr = clamp(yr_raw, yc - max_bank, yc + max_bank)
        # Never dip below local terrain at edges
        yl = max(yl, yl_raw - 0.18)
        yr = max(yr, yr_raw - 0.18)

        # Slight crown lift at centerline for crisp golden stripe visibility
        ymid = 0.5 * (yl + yr) + 0.10
        stripe_pts.append((cx, ymid, cz))

        v_l_top = bm.verts.new(to_b((lx, yl, lz)))
        v_r_top = bm.verts.new(to_b((rxp, yr, rzp)))
        v_r_bot = bm.verts.new(to_b((rxp + rx * 1.1, yr - skirt_depth, rzp + rz * 1.1)))
        v_l_bot = bm.verts.new(to_b((lx - rx * 1.1, yl - skirt_depth, lz - rz * 1.1)))
        profiles.append((v_l_bot, v_l_top, v_r_top, v_r_bot))

    seg_count = n if closed else n - 1
    for i in range(seg_count):
        a = profiles[i]
        b = profiles[(i + 1) % n]
        # Left skirt, top pavement, right skirt (all outward/upward winding!)
        for k in range(3):
            f = bm.faces.new((a[k], a[k + 1], b[k + 1], b[k]))
            f.material_index = pavement_mat

    if stripe_mat is not None:
        add_flat_ribbon(bm, stripe_pts, width=stripe_width, mat_idx=stripe_mat, closed=closed)


def build_flowing_freeway_and_river(root: bpy.types.Object) -> None:
    """Grand Island Scenic Freeway, Inner City Parkway, Curved Valley Roads & Woodland-Harbor River."""
    bm_road = bmesh.new()

    # 1. Grand Island Scenic Freeway (17-point flowing closed loop linking all 6 outer biomes)
    grand_freeway_ctrl = [
        (0.0, 445.0),       # South Meadows Valley
        (165.0, 455.0),     # SE Meadows -> Harbor coastal sweep
        (295.0, 360.0),     # Harbor West Promenade
        (365.0, 225.0),     # Harbor North Waterfront
        (430.0, 75.0),      # East Coast Scenic Bluff
        (365.0, -105.0),    # SE Volcano Foothills
        (270.0, -255.0),    # Volcano Forge Foothills
        (175.0, -395.0),    # NE Volcano-Glacier Pass
        (50.0, -445.0),     # Glacier Basin East
        (-80.0, -455.0),    # Glacier Ice Chalet Drive
        (-240.0, -415.0),   # NW Forest High Ridge
        (-370.0, -300.0),   # Whisperwood Grove Road
        (-455.0, -145.0),   # West Forest Valley
        (-435.0, 65.0),     # West Canyon Pass
        (-355.0, 225.0),    # Western Boomtown North
        (-270.0, 345.0),    # Western Boomtown South
        (-150.0, 425.0),    # SW Meadows Connector
    ]
    grand_pts = catmull_rom_2d(grand_freeway_ctrl, samples_per_seg=7, closed=True)
    add_terrain_draped_road(
        bm_road,
        grand_pts,
        width=18.0,
        pavement_mat=0,
        stripe_mat=3,
        stripe_width=1.6,
        skirt_depth=2.4,
        clearance=0.35,
        closed=True,
    )

    # 2. Inner City Parkway (organic sunlit downtown beltway connecting smoothly to all valley roads)
    inner_parkway_ctrl = [
        (0.0, 158.0),
        (115.0, 128.0),
        (168.0, 25.0),
        (142.0, -108.0),
        (38.0, -162.0),
        (-95.0, -148.0),
        (-168.0, -42.0),
        (-142.0, 96.0),
    ]
    inner_pts = catmull_rom_2d(inner_parkway_ctrl, samples_per_seg=6, closed=True)
    add_terrain_draped_road(
        bm_road,
        inner_pts,
        width=14.0,
        pavement_mat=0,
        stripe_mat=3,
        stripe_width=1.25,
        skirt_depth=1.8,
        clearance=0.35,
        closed=True,
    )

    # 3. Flowing S-Curved Valley Roads linking City <-> Every Outer Biome (ZERO straight spokes!)
    valley_roads: list[tuple[list[tuple[float, float]], float, int, int | None]] = [
        # City NW -> Whisperwood Forest Glade -> Forest Grand Freeway
        (
            [(-115.0, -135.0), (-185.0, -195.0), (-295.0, -215.0), (-340.0, -255.0), (-370.0, -300.0)],
            13.0, 0, 3,
        ),
        # City NE -> Caldera Approach -> Volcano Foothills Freeway
        (
            [(145.0, -102.0), (195.0, -140.0), (225.0, -210.0), (270.0, -255.0)],
            13.0, 0, 3,
        ),
        # City SE -> Harbor Causeway beside the river -> Harbor Promenade
        (
            [(120.0, 122.0), (190.0, 165.0), (245.0, 265.0), (295.0, 360.0)],
            13.5, 0, 3,
        ),
        # City SW -> Frontier S-Curve -> Western Boomtown Valley
        (
            [(-142.0, 96.0), (-225.0, 130.0), (-265.0, 215.0), (-325.0, 285.0), (-270.0, 345.0)],
            13.0, 0, 3,
        ),
        # City North -> Glacier Valley Scenic Pass -> Glacier Skating Basin
        (
            [(38.0, -162.0), (65.0, -245.0), (22.0, -345.0), (50.0, -445.0)],
            12.5, 0, 3,
        ),
        # City South -> Emerald Meadows Winding Lane -> Meadows Freeway
        (
            [(0.0, 158.0), (-42.0, 255.0), (35.0, 355.0), (0.0, 445.0)],
            12.5, 0, 3,
        ),
        # Volcano Obsidian Scenic Climb (dark basalt mountain ribbon hugging the caldera flank)
        (
            [
                (270.0, -255.0), (345.0, -235.0), (455.0, -220.0),
                (545.0, -310.0), (525.0, -430.0), (415.0, -475.0), (335.0, -410.0),
            ],
            11.0, 1, 3,
        ),
        # Western Redrock Canyon Dirt Switchback (warm canyon trail looping through Boomtown & Mesa Pass)
        (
            [
                (-355.0, 225.0), (-445.0, 265.0), (-490.0, 345.0),
                (-410.0, 445.0), (-295.0, 445.0), (-270.0, 345.0),
            ],
            10.5, 2, None,
        ),
    ]
    for ctrl, width, pav_mat, str_mat in valley_roads:
        pts = catmull_rom_2d(ctrl, samples_per_seg=6, closed=False)
        add_terrain_draped_road(
            bm_road,
            pts,
            width=width,
            pavement_mat=pav_mat,
            stripe_mat=str_mat,
            stripe_width=1.2,
            skirt_depth=2.0,
            clearance=0.35,
            closed=False,
        )

    make_mesh_obj(
        "Collider_Track_MegaFreeway",
        bm_road,
        [
            get_mat("RoadCreamStone", (0.92, 0.89, 0.82), roughness=0.66),
            get_mat("RoadVolcanicObsidian", (0.26, 0.22, 0.28), roughness=0.74),
            get_mat("RoadCanyonTrail", (0.82, 0.56, 0.34), roughness=0.84),
            get_mat(
                "RoadGoldenStripe",
                (1.0, 0.84, 0.30),
                roughness=0.40,
                emissive=(0.94, 0.74, 0.16),
                emit_strength=0.26,
            ),
        ],
        smooth=True,
        parent=root,
    )

    # --- Sparkling Woodland-to-Harbor River Draped Along `river_distance` ---
    bm_river = bmesh.new()

    # Upper Forest-to-City Cascade (cascades down Whisperwood ridge into carved river gorge,
    # ending at the City Plaza north culvert edge r ~ 125 m so downtown plaza stays dry)
    upper_ctrl = [
        (-455.0, -385.0),
        (-390.0, -320.0),
        (-320.0, -265.0),
        (-250.0, -210.0),
        (-190.0, -145.0),
        (-130.0, -80.0),
        (-102.0, -52.0),
    ]
    upper_xz = catmull_rom_2d(upper_ctrl, samples_per_seg=6, closed=False)
    upper_pts: list[tuple[float, float, float]] = []
    upper_widths: list[float] = []
    cascade_foam_pts: list[tuple[float, float, float]] = []
    for i, (x, z) in enumerate(upper_xz):
        h = terrain_height(x, z)
        r = math.hypot(x, z)
        # Keep water nestled inside carved banks where carved (r > 125 & h < 30), and thin sheet over cascade
        if h > 16.0:
            wy = h + 0.45
            w = 14.5
            cascade_foam_pts.append((x, wy + 0.12, z))
        else:
            wy = max(OCEAN_Y + 0.35, h + 2.35)
            w = 21.0 if r > 140.0 else 16.0
        upper_pts.append((x, wy, z))
        upper_widths.append(w)

    add_flat_ribbon(bm_river, upper_pts, width=upper_widths, mat_idx=0, closed=False)
    if len(cascade_foam_pts) >= 2:
        add_flat_ribbon(bm_river, cascade_foam_pts, width=8.5, mat_idx=1, closed=False)

    # Lower City-to-Harbor River (emerges at SE city culvert (55, 110) and flows into Harbor Bay)
    lower_ctrl = [
        (55.0, 110.0),
        (135.0, 170.0),
        (230.0, 240.0),
        (325.0, 315.0),
        (410.0, 385.0),
        (448.0, 422.0),
    ]
    lower_xz = catmull_rom_2d(lower_ctrl, samples_per_seg=6, closed=False)
    lower_pts: list[tuple[float, float, float]] = []
    lower_widths: list[float] = []
    for i, (x, z) in enumerate(lower_xz):
        t = i / max(1, len(lower_xz) - 1)
        h = terrain_height(x, z)
        # Smoothly grade water down into ocean level at Harbor Bay mouth
        wy = max(OCEAN_Y + 0.18, h + 2.15 * (1.0 - 0.7 * smoothstep(0.70, 1.0, t)))
        w = lerp(20.0, 34.0, smoothstep(0.60, 1.0, t))
        lower_pts.append((x, wy, z))
        lower_widths.append(w)

    add_flat_ribbon(bm_river, lower_pts, width=lower_widths, mat_idx=0, closed=False)

    make_mesh_obj(
        "Visual_WoodlandHarborRiver",
        bm_river,
        [
            get_mat(
                "MegaRiverWater",
                (0.18, 0.88, 0.96),
                roughness=0.12,
                emissive=(0.12, 0.68, 0.84),
                emit_strength=0.24,
            ),
            get_mat(
                "RiverCascadeFoam",
                (0.94, 0.99, 1.0),
                roughness=0.32,
                emissive=(0.82, 0.96, 1.0),
                emit_strength=0.30,
            ),
        ],
        smooth=True,
        parent=root,
    )


# ---------------------------------------------------------------------------
# 5. 8 Iconic Brass-and-Gold Star Launch Cannons
# ---------------------------------------------------------------------------

STAR_CANNON_SPECS: list[dict[str, Any]] = [
    {
        "id": "cannon_city_plaza",
        "name": "Sunport Plaza Sky Cannon",
        "x": -105.0,
        "z": 118.0,
        "target": [0.0, 175.0, -90.0],
        "target_landmark": "Sky Citadel",
        "pitch_deg": 48.0,
        "launch_speed": 108.0,
    },
    {
        "id": "cannon_whisperwood_ridge",
        "name": "Whisperwood Overlook Star Cannon",
        "x": -485.0,
        "z": -245.0,
        "target": [-20.0, 155.0, -360.0],
        "target_landmark": "Frostpeak Glacier Ridge",
        "pitch_deg": 42.0,
        "launch_speed": 112.0,
    },
    {
        "id": "cannon_glacier_overlook",
        "name": "Frostpeak Alpine Star Cannon",
        "x": 45.0,
        "z": -450.0,
        "target": [0.0, 180.0, -95.0],
        "target_landmark": "Sky Citadel",
        "pitch_deg": 46.0,
        "launch_speed": 115.0,
    },
    {
        "id": "cannon_volcano_flank",
        "name": "Caldera Overlook Sky Cannon",
        "x": 330.0,
        "z": -335.0,
        "target": [10.0, 182.0, -95.0],
        "target_landmark": "Sky Citadel",
        "pitch_deg": 38.0,
        "launch_speed": 116.0,
    },
    {
        "id": "cannon_harbor_lighthouse_bluff",
        "name": "Harbor Bluff Horizon Cannon",
        "x": 470.0,
        "z": 325.0,
        "target": [140.0, 118.0, 15.0],
        "target_landmark": "Sunport Downtown",
        "pitch_deg": 40.0,
        "launch_speed": 110.0,
    },
    {
        "id": "cannon_meadows_windmill_hill",
        "name": "Emerald Hilltop Star Cannon",
        "x": -95.0,
        "z": 530.0,
        "target": [0.0, 110.0, 85.0],
        "target_landmark": "Sunport Downtown",
        "pitch_deg": 40.0,
        "launch_speed": 110.0,
    },
    {
        "id": "cannon_western_mesa_cliff",
        "name": "Redrock Mesa Cliff Cannon",
        "x": -465.0,
        "z": 415.0,
        "target": [-45.0, 178.0, -35.0],
        "target_landmark": "Sky Citadel",
        "pitch_deg": 34.0,
        "launch_speed": 124.0,
    },
    {
        "id": "cannon_northern_crossroads",
        "name": "Northern Pass Crossroads Cannon",
        "x": -155.0,
        "z": -355.0,
        "target": [275.0, 130.0, -295.0],
        "target_landmark": "Magma Volcano Flank",
        "pitch_deg": 42.0,
        "launch_speed": 114.0,
    },
]


def add_star_launch_cannon(
    bm_vis: bmesh.types.BMesh,
    bm_col: bmesh.types.BMesh,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Build one ornate Brass-and-Gold Star Launch Cannon and return its manifest record."""
    gx = float(spec["x"])
    gz = float(spec["z"])
    gy = terrain_height(gx, gz)
    tx, ty, tz = [float(v) for v in spec["target"]]

    dx = tx - gx
    dz = tz - gz
    horiz_dist = math.hypot(dx, dz)
    # glTF yaw from +X toward +Z; compute aim direction vector in Blender space
    pitch_rad = math.radians(float(spec["pitch_deg"]))
    yaw_rad = math.atan2(dz, dx)

    # Unit launch vector in glTF (+X, +Y, +Z)
    dir_gx = math.cos(pitch_rad) * math.cos(yaw_rad)
    dir_gy = math.sin(pitch_rad)
    dir_gz = math.cos(pitch_rad) * math.sin(yaw_rad)

    # Convert launch axis to Blender (+X, -Z, +Y) and build orthonormal barrel basis (local +Z = aim!)
    aim_b = Vector((dir_gx, -dir_gz, dir_gy)).normalized()
    world_up = Vector((0.0, 0.0, 1.0))
    right_b = aim_b.cross(world_up)
    right_b = Vector((1.0, 0.0, 0.0)) if right_b.length < 1e-5 else right_b.normalized()
    up_b = right_b.cross(aim_b).normalized()
    barrel_rot = Matrix((right_b, up_b, aim_b)).transposed().to_4x4()

    # Horizontal yaw-only matrix for pedestal & cradle arms
    horiz_aim_b = Vector((math.cos(yaw_rad), -math.sin(yaw_rad), 0.0)).normalized()
    horiz_right_b = horiz_aim_b.cross(world_up).normalized()
    yaw_rot = Matrix((horiz_right_b, horiz_aim_b, world_up)).transposed().to_4x4()

    # Material slots: 0=Brass, 1=PolishedGold, 2=IvoryStone, 3=RoyalCrimson, 4=StarEnergyCyan
    # 1. Deeply grounded octagonal stone & brass foundation pedestal (never floats on slopes!)
    add_cylinder(bm_vis, (gx, gy - 1.6, gz), 6.2, 5.4, 5.2, segs=8, rot_matrix=yaw_rot, mat_idx=2)
    add_cylinder(bm_vis, (gx, gy + 1.35, gz), 5.5, 4.9, 1.0, segs=8, rot_matrix=yaw_rot, mat_idx=1)
    add_cylinder(bm_vis, (gx, gy + 2.25, gz), 4.5, 4.1, 1.0, segs=10, rot_matrix=yaw_rot, mat_idx=3)

    # Simple collider pedestal for gameplay trigger/mount support
    add_cylinder(bm_col, (gx, gy + 0.8, gz), 5.6, 4.8, 3.6, segs=8, rot_matrix=yaw_rot, mat_idx=0)

    # 2. Twin trunnion cradle piers flanking the barrel
    pivot_g = (gx, gy + 5.2, gz)
    pivot_b = to_b(pivot_g)
    for side_sign in (-1.0, 1.0):
        pier_b = pivot_b + horiz_right_b * (side_sign * 3.1) - Vector((0.0, 0.0, 1.4))
        pier_g = (pier_b.x, pier_b.z, -pier_b.y)
        add_cylinder(bm_vis, pier_g, 0.95, 0.68, 3.8, segs=8, rot_matrix=yaw_rot, mat_idx=0)
        hub_b = pivot_b + horiz_right_b * (side_sign * 3.1)
        hub_g = (hub_b.x, hub_b.z, -hub_b.y)
        add_sphere(bm_vis, hub_g, 1.05, 1.05, 1.05, segs=8, rings=5, mat_idx=1)

    # 3. Tilted Brass-and-Gold Star Cannon Barrel along `aim_b`
    def along_barrel(dist: float) -> tuple[float, float, float]:
        p = pivot_b + aim_b * dist
        return (p.x, p.z, -p.y)

    # Rounded brass breech bulb
    add_sphere(bm_vis, along_barrel(-2.9), 2.75, 2.75, 2.75, segs=8, rings=5, mat_idx=0)
    add_sphere(bm_vis, along_barrel(-5.5), 1.15, 1.15, 1.15, segs=7, rings=4, mat_idx=1)
    # Main tapered brass barrel body
    add_cylinder(bm_vis, along_barrel(1.4), 2.65, 3.15, 7.8, segs=10, rot_matrix=barrel_rot, mat_idx=0)
    # Crimson decorative collar & twin raised gold barrel bands
    add_cylinder(bm_vis, along_barrel(0.2), 2.95, 3.00, 1.3, segs=10, rot_matrix=barrel_rot, mat_idx=3)
    add_torus(bm_vis, along_barrel(-0.6), 2.92, 0.34, maj_segs=10, min_segs=5, rot_matrix=barrel_rot, mat_idx=1)
    add_torus(bm_vis, along_barrel(3.2), 3.12, 0.36, maj_segs=10, min_segs=5, rot_matrix=barrel_rot, mat_idx=1)
    # Iconic flared Kirby muzzle bell + glowing cyan-gold star energy bore!
    add_cylinder(bm_vis, along_barrel(6.1), 3.15, 4.10, 2.2, segs=10, rot_matrix=barrel_rot, mat_idx=1)
    add_torus(bm_vis, along_barrel(7.15), 4.05, 0.48, maj_segs=10, min_segs=5, rot_matrix=barrel_rot, mat_idx=1)
    add_cylinder(bm_vis, along_barrel(6.95), 3.15, 3.35, 0.65, segs=10, rot_matrix=barrel_rot, mat_idx=4)
    # Glowing halo ring floating slightly ahead of the muzzle as a clear visual beacon
    add_torus(bm_vis, along_barrel(8.6), 3.65, 0.24, maj_segs=10, min_segs=5, rot_matrix=barrel_rot, mat_idx=4)

    # Compute clean parabolic launch arc waypoints for gameplay & manifest
    muzzle = along_barrel(7.5)
    peak_y = max(muzzle[1], ty) + max(28.0, horiz_dist * 0.16)
    arc_samples = []
    for k in range(5):
        t = k / 4.0
        ax = lerp(muzzle[0], tx, t)
        az = lerp(muzzle[2], tz, t)
        # Quadratic Bezier height passing through peak_y at t=0.5
        ctrl_y = 2.0 * peak_y - 0.5 * (muzzle[1] + ty)
        ay = (1.0 - t) ** 2 * muzzle[1] + 2.0 * (1.0 - t) * t * ctrl_y + t * t * ty
        arc_samples.append([round(ax, 2), round(ay, 2), round(az, 2)])

    return {
        "id": spec["id"],
        "name": spec["name"],
        "biome": dominant_biome(gx, gz, gy),
        "position": [round(gx, 2), round(gy, 2), round(gz, 2)],
        "muzzle_position": [round(muzzle[0], 2), round(muzzle[1], 2), round(muzzle[2], 2)],
        "target_position": [round(tx, 2), round(ty, 2), round(tz, 2)],
        "target_landmark": spec["target_landmark"],
        "yaw_deg": round(math.degrees(yaw_rad), 2),
        "pitch_deg": round(float(spec["pitch_deg"]), 2),
        "launch_direction": [round(dir_gx, 4), round(dir_gy, 4), round(dir_gz, 4)],
        "launch_speed": round(float(spec["launch_speed"]), 2),
        "arc_peak_y": round(peak_y, 2),
        "arc_waypoints": arc_samples,
        "trigger_radius": 7.5,
    }


def build_star_launch_cannons(root: bpy.types.Object) -> list[dict[str, Any]]:
    """Build all 8 Iconic Brass-and-Gold Star Launch Cannons across the Mega Island."""
    bm_vis = bmesh.new()
    bm_col = bmesh.new()
    records = [add_star_launch_cannon(bm_vis, bm_col, spec) for spec in STAR_CANNON_SPECS]

    mats = [
        get_mat("CannonBurnishedBrass", (0.76, 0.56, 0.22), roughness=0.30, metallic=0.82),
        get_mat(
            "CannonPolishedGold",
            (1.0, 0.82, 0.26),
            roughness=0.22,
            metallic=0.88,
            emissive=(0.95, 0.72, 0.14),
            emit_strength=0.18,
        ),
        get_mat("CannonIvoryStone", (0.94, 0.91, 0.84), roughness=0.62),
        get_mat("CannonRoyalCrimson", (0.86, 0.16, 0.22), roughness=0.40),
        get_mat(
            "CannonStarEnergy",
            (0.24, 0.98, 1.0),
            roughness=0.15,
            emissive=(0.24, 0.96, 1.0),
            emit_strength=1.85,
        ),
    ]
    make_mesh_obj("Visual_StarLaunchCannons", bm_vis, mats, smooth=True, parent=root)
    make_mesh_obj(
        "Collider_StarLaunchCannons",
        bm_col,
        get_mat("CannonColliderStone", (0.88, 0.85, 0.78), roughness=0.70),
        smooth=False,
        parent=root,
    )
    return records


# ---------------------------------------------------------------------------
# Base Scene Construction & Manifest Writer
# ---------------------------------------------------------------------------


def build_mega_base_scene() -> dict[str, Any]:
    """Reset Blender scene and build the complete 1,600 m Mega-Island terrain base."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MAT_CACHE.clear()

    root = bpy.data.objects.new("sunport_mega_island", None)
    link_obj(root)

    build_continuous_terrain(root)
    build_ocean_foam_and_seastacks(root)
    build_horizon_clouds(root)
    build_flowing_freeway_and_river(root)
    cannon_records = build_star_launch_cannons(root)

    bpy.context.view_layer.update()

    base_manifest: dict[str, Any] = {
        "region": "mega_base",
        "biome": "mega_base",
        "island": {
            "name": "Sunport Mega Island",
            "diameter_m": float(ISLAND_RADIUS * 2.0),
            "playable_radius_m": float(ISLAND_RADIUS),
            "ocean_radius_m": float(OCEAN_RADIUS),
            "ocean_y": OCEAN_Y,
            "biome_centers": {
                k: [v[0], v[1], v[2]] for k, v in BIOME_CENTERS.items()
            },
            "garage_anchors": {
                k: {"x": v[0], "z": v[1], "biome": v[2]}
                for k, v in GARAGE_ANCHORS.items()
            },
        },
        "star_launch_cannons": cannon_records,
        "landmarks": [
            {
                "id": c["id"],
                "name": c["name"],
                "biome": c["biome"],
                "category": "star_launch_cannon",
                "position": c["position"],
            }
            for c in cannon_records
        ],
    }

    MEGA_BASE_JSON.parent.mkdir(parents=True, exist_ok=True)
    MEGA_BASE_JSON.write_text(json.dumps(base_manifest, indent=2) + "\n", encoding="utf-8")
    return base_manifest


# ---------------------------------------------------------------------------
# Scene Cleanup, Geometry Stats, GLB Export & Manifest Merging (--assemble)
# ---------------------------------------------------------------------------


def remove_cameras_and_lights() -> tuple[int, int]:
    """Strip all Camera and Light objects and orphan datablocks from the scene."""
    removed_cams = 0
    removed_lights = 0
    for obj in list(bpy.data.objects):
        if obj.type == "CAMERA":
            bpy.data.objects.remove(obj, do_unlink=True)
            removed_cams += 1
        elif obj.type == "LIGHT":
            bpy.data.objects.remove(obj, do_unlink=True)
            removed_lights += 1
    for cam in list(bpy.data.cameras):
        if cam.users == 0:
            bpy.data.cameras.remove(cam)
    for light in list(bpy.data.lights):
        if light.users == 0:
            bpy.data.lights.remove(light)
    return removed_cams, removed_lights


def count_scene_geometry() -> tuple[int, int]:
    """Return (mesh_object_count, total_triangle_count) across the current scene."""
    mesh_objs = 0
    total_tris = 0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        mesh_objs += 1
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if mesh is not None:
            total_tris += sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)
            eval_obj.to_mesh_clear()
    return mesh_objs, total_tris


def export_glb(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_normals=True,
        export_materials="EXPORT",
        export_vertex_color="MATERIAL",
        export_cameras=False,
        export_lights=False,
        export_draco_mesh_compression_enable=False,
    )


def pack_assembled_glb(path: Path) -> None:
    """Pack Blender's static, embedded GLB using core glTF color and index formats."""
    raw = path.read_bytes()
    json_length = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20:20 + json_length])
    binary = memoryview(raw)[28 + json_length:]
    accessors = doc["accessors"]
    views = doc["bufferViews"]
    # This fast path is for the exporter's static mesh layout, one packed
    # accessor per view. Preserve other GLBs verbatim if new inputs use another layout.
    if (len(doc["buffers"]) != 1 or len(accessors) != len(views)
            or {a.get("bufferView") for a in accessors} != set(range(len(views)))
            or any(a.get("byteOffset", 0) or "sparse" in a for a in accessors)
            or any(v.get("target") not in (34962, 34963) or "byteStride" in v for v in views)
            or any(k in doc for k in ("images", "animations", "skins", "extensions"))):
        return
    primitives = [p for mesh in doc["meshes"] for p in mesh["primitives"]]
    colors = {p["attributes"]["COLOR_0"] for p in primitives if "COLOR_0" in p["attributes"]}
    groups = {}
    new_views = []
    for index, acc in enumerate(accessors):
        view = views[acc["bufferView"]]
        start = view.get("byteOffset", 0)
        blob = binary[start:start + view["byteLength"]]
        if index in colors and (acc["type"], acc["componentType"]) == ("VEC3", 5126):
            # COLOR_0 comes from painted byte colors. RGBA8 gives aligned 4-byte vertices.
            rgba = bytearray()
            for rgb in struct.iter_unpack("<3f", blob):
                rgba.extend(round(clamp(c, 0.0, 1.0) * 255) for c in rgb)
                rgba.append(255)
            blob = rgba
            acc.update(type="VEC4", componentType=5121, normalized=True)
        elif view["target"] == 34963 and acc["componentType"] == 5123:
            values = [n for (n,) in struct.iter_unpack("<H", blob)]
            if max(values) < 255:  # glTF reserves the all-ones primitive restart index.
                blob = bytes(values)
                acc["componentType"] = 5121

        # Accessors with the same vertex stride can share a GPU buffer view.
        # Index accessors in an element array buffer are always tightly packed.
        stride = len(blob) // acc["count"] if view["target"] == 34962 else 0
        key = (view["target"], stride)
        if key not in groups:
            header = {"buffer": 0, "target": view["target"]}
            if stride:
                header["byteStride"] = stride
            groups[key] = (len(new_views), bytearray())
            new_views.append(header)
        view_id, group = groups[key]
        group.extend(bytes(-len(group) % 4))
        acc.update(bufferView=view_id, byteOffset=len(group))
        group.extend(blob)

    packed = bytearray()
    for view_id, group in groups.values():
        packed.extend(bytes(-len(packed) % 4))
        new_views[view_id].update(byteOffset=len(packed), byteLength=len(group))
        packed.extend(group)
    doc["bufferViews"] = new_views
    doc["buffers"][0]["byteLength"] = len(packed)
    packed.extend(bytes(-len(packed) % 4))
    metadata = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    metadata += b" " * (-len(metadata) % 4)
    header = struct.pack("<4sIIII", b"glTF", 2, 28 + len(metadata) + len(packed),
                         len(metadata), 0x4E4F534A)
    path.write_bytes(header + metadata + struct.pack("<I4s", len(packed), b"BIN\0") + packed)


def discover_region_glbs() -> tuple[list[Path], list[str]]:
    """Find all existing regional GLBs (canonical regions first, plus any extras; never mega_base.glb)."""
    found: list[Path] = []
    missing: list[str] = []
    seen: set[str] = set()

    for name in CANONICAL_REGION_GLBS:
        seen.add(name)
        p = MEGA_MODELS_DIR / name
        if p.is_file():
            found.append(p)
        else:
            missing.append(name)

    if MEGA_MODELS_DIR.is_dir():
        for extra in sorted(MEGA_MODELS_DIR.glob("*.glb")):
            if extra.name == MEGA_BASE_GLB.name or extra.name in seen:
                continue
            found.append(extra)

    return found, missing


def discover_region_manifests() -> list[Path]:
    """Find all JSON manifests in tools/mega_island/ (excluding the merged output manifest)."""
    found: list[Path] = []
    seen: set[str] = set()

    for name in CANONICAL_MANIFESTS:
        seen.add(name)
        p = MEGA_TOOLS_DIR / name
        if p.is_file():
            found.append(p)

    if MEGA_TOOLS_DIR.is_dir():
        for extra in sorted(MEGA_TOOLS_DIR.glob("*.json")):
            if extra.name == MERGED_MANIFEST_JSON.name or extra.name in seen:
                continue
            found.append(extra)

    return found


def merge_mega_manifests(
    manifest_paths: list[Path],
    *,
    total_triangles: int,
    total_mesh_objects: int,
    glb_bytes: int,
    imported_glbs: list[Path],
) -> dict[str, Any]:
    """Merge all tools/mega_island/*.json manifests into mega_island_manifest.json."""
    region_entries: list[dict[str, Any]] = []
    merged_lists: dict[str, list[Any]] = {}
    sources: list[str] = []

    non_anchor_list_keys = {"center", "bounds", "bbox", "size", "color", "tags", "sources"}

    def append_anchor_items(key: str, items: list[Any], region_id: str) -> None:
        bucket = merged_lists.setdefault(key, [])
        for item in items:
            if isinstance(item, dict):
                copied = dict(item)
                copied.setdefault("biome", region_id)
                bucket.append(copied)
            else:
                bucket.append(item)

    for mpath in manifest_paths:
        rel_src = rel_posix(mpath)
        sources.append(rel_src)
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue

        region_id = str(
            data.get("region")
            or data.get("biome")
            or data.get("id")
            or data.get("district")
            or mpath.stem
        )
        entry = dict(data)
        entry["source_file"] = rel_src
        region_entries.append(entry)

        for key, value in data.items():
            if key in non_anchor_list_keys:
                continue
            if isinstance(value, list) and (len(value) == 0 or isinstance(value[0], (dict, list))):
                append_anchor_items(key, value, region_id)

        nested_anchors = data.get("anchors")
        if isinstance(nested_anchors, dict):
            for key, value in nested_anchors.items():
                if isinstance(value, list):
                    append_anchor_items(key, value, region_id)

    anchor_counts = {k: len(v) for k, v in sorted(merged_lists.items())}
    total_anchors = sum(anchor_counts.values())

    merged: dict[str, Any] = {
        "island": {
            "id": "sunport_city",
            "name": "Sunport Mega Island",
            "diameter_m": float(ISLAND_RADIUS * 2.0),
            "playable_radius_m": float(ISLAND_RADIUS),
            "ocean_radius_m": float(OCEAN_RADIUS),
            "ocean_y": OCEAN_Y,
            "model": "models/tracks/sunport_city.glb",
            "biome_centers": {k: [v[0], v[1], v[2]] for k, v in BIOME_CENTERS.items()},
            "garage_anchors": {
                k: {"x": v[0], "z": v[1], "biome": v[2]}
                for k, v in GARAGE_ANCHORS.items()
            },
        },
        "sources": sources,
        "imported_glbs": [rel_posix(p) for p in imported_glbs],
        "regions": region_entries,
        "counts": {
            "manifests_merged": len(region_entries),
            "total_anchors": total_anchors,
            **anchor_counts,
        },
        "stats": {
            "mesh_objects": total_mesh_objects,
            "total_triangles": total_triangles,
            "glb_bytes": glb_bytes,
            "glb_path": rel_posix(UNIFIED_ISLAND_GLB),
        },
    }

    for key, items in sorted(merged_lists.items()):
        if key not in merged:
            merged[key] = items

    MERGED_MANIFEST_JSON.parent.mkdir(parents=True, exist_ok=True)
    MERGED_MANIFEST_JSON.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    return merged


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        script_args = argv[argv.index("--") + 1 :]
    else:
        script_args = [a for a in argv[1:] if a == "--assemble"]

    parser = argparse.ArgumentParser(
        description="Build Starstride 1,600 m Mega Island base terrain or assemble full world."
    )
    parser.add_argument(
        "--assemble",
        action="store_true",
        help=(
            "Build mega terrain base, import all available regional GLBs from "
            "assets/models/mega/, export assets/models/tracks/sunport_city.glb, "
            "and merge tools/mega_island/*.json into tools/mega_island/mega_island_manifest.json."
        ),
    )
    return parser.parse_args(script_args)


def run_default_mode() -> None:
    base_manifest = build_mega_base_scene()
    remove_cameras_and_lights()
    mesh_objs, total_tris = count_scene_geometry()
    export_glb(MEGA_BASE_GLB)
    size_bytes = MEGA_BASE_GLB.stat().st_size

    print("=" * 72)
    print("Mega Island Terrain Base Build Complete")
    print(f"  Output GLB:    {rel_posix(MEGA_BASE_GLB)}")
    print(f"  Base Manifest: {rel_posix(MEGA_BASE_JSON)}")
    print(f"  Mesh Objects:  {mesh_objs}")
    print(f"  Triangles:     {total_tris:,}")
    print(f"  File Size:     {size_bytes:,} bytes ({size_bytes / 1_000_000:.2f} MB / {size_bytes / 1_048_576:.2f} MiB)")
    print(f"  Star Cannons:  {len(base_manifest['star_launch_cannons'])}")
    print("=" * 72)


def _material_signature(mat: bpy.types.Material) -> tuple[Any, ...] | None:
    """Compute a structural signature for pure Principled BSDF materials so duplicates can merge."""
    if mat is None or mat.node_tree is None:
        return None
    nodes = mat.node_tree.nodes
    if any(n.type == "TEX_IMAGE" for n in nodes):
        return None
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return None
    has_vcol = any(n.type in ("VERTEX_COLOR", "ATTRIBUTE") for n in nodes)

    def _f4(inp_name: str) -> tuple[float, ...]:
        inp = bsdf.inputs.get(inp_name)
        if inp is None:
            return ()
        val = inp.default_value
        if isinstance(val, (int, float)):
            return (round(float(val) * 25.0) / 25.0,)
        return tuple(round(float(x) * 25.0) / 25.0 for x in val)

    return (
        has_vcol,
        mat.blend_method if hasattr(mat, "blend_method") else "OPAQUE",
        _f4("Base Color"),
        _f4("Metallic"),
        _f4("Roughness"),
        _f4("Emission Color"),
        _f4("Emission Strength"),
        _f4("Alpha"),
    )


def _join_mesh_objects(objs: list[bpy.types.Object], merged_name: str) -> bpy.types.Object | None:
    """Bake transforms and join a list of mesh objects into a single clean mesh object."""
    mesh_objs = [o for o in objs if o.type == "MESH" and o.data is not None]
    if not mesh_objs:
        return None
    if len(mesh_objs) == 1:
        mesh_objs[0].name = merged_name
        return mesh_objs[0]

    bm_out = bmesh.new()
    out_mats: list[bpy.types.Material] = []
    mat_index_map: dict[bpy.types.Material | None, int] = {}

    def _slot_for(mat: bpy.types.Material | None) -> int:
        if mat in mat_index_map:
            return mat_index_map[mat]
        idx = len(out_mats)
        if mat is not None:
            out_mats.append(mat)
        mat_index_map[mat] = idx
        return idx

    for obj in mesh_objs:
        mesh = obj.data
        bm_in = bmesh.new()
        bm_in.from_mesh(mesh)
        bm_in.transform(obj.matrix_world)

        local_mats = list(mesh.materials)
        slot_remap = [
            _slot_for(local_mats[i] if i < len(local_mats) else None)
            for i in range(max(1, len(local_mats)))
        ]

        vert_map: list[bmesh.types.BMVert] = [bm_out.verts.new(v.co) for v in bm_in.verts]
        for f in bm_in.faces:
            try:
                nf = bm_out.faces.new([vert_map[v.index] for v in f.verts])
                nf.smooth = True
                nf.material_index = slot_remap[f.material_index] if f.material_index < len(slot_remap) else 0
            except ValueError:
                pass
        bm_in.free()

    bmesh.ops.remove_doubles(bm_out, verts=bm_out.verts, dist=0.008)

    new_mesh = bpy.data.meshes.new(f"{merged_name}_Mesh")
    bm_out.to_mesh(new_mesh)
    bm_out.free()
    for m in out_mats:
        new_mesh.materials.append(m)
    new_mesh.update()

    new_obj = bpy.data.objects.new(merged_name, new_mesh)
    link_obj(new_obj)

    for obj in mesh_objs:
        old_mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if old_mesh is not None and old_mesh.users == 0:
            bpy.data.meshes.remove(old_mesh)

    return new_obj


def optimize_assembled_scene(region_groups: dict[str, list[bpy.types.Object]]) -> tuple[int, int]:
    """Deduplicate identical PBR materials, join per-region meshes, and weld split vertices."""
    # 1. Deduplicate identical materials across all regions
    canonical: dict[tuple[Any, ...], bpy.types.Material] = {}
    remap: dict[bpy.types.Material, bpy.types.Material] = {}
    for mat in list(bpy.data.materials):
        sig = _material_signature(mat)
        if sig is None:
            continue
        if sig in canonical:
            remap[mat] = canonical[sig]
        else:
            canonical[sig] = mat

    deduped_mats = 0
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        mesh = obj.data
        for i, mat in enumerate(mesh.materials):
            if mat in remap:
                mesh.materials[i] = remap[mat]
                deduped_mats += 1

    # 2. Join each imported region's meshes into 1 clean region mesh (cuts JSON & draw calls ~5x!)
    joined_count = 0
    for region_name, objs in region_groups.items():
        live_objs = [o for o in objs if o.name in bpy.data.objects and o.type == "MESH"]
        if len(live_objs) > 1:
            joined_count += len(live_objs) - 1
        _join_mesh_objects(live_objs, f"Region_{region_name}")

    # Remove leftover empty parent transforms from imported region GLBs
    for obj in list(bpy.data.objects):
        if obj.type == "EMPTY" and obj.name != "sunport_mega_island" and len(obj.children) == 0:
            bpy.data.objects.remove(obj, do_unlink=True)

    # Remove unused UV layers on untextured PBR meshes
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.data is None or obj.data.color_attributes:
            continue
        while len(obj.data.uv_layers) > 0:
            obj.data.uv_layers.remove(obj.data.uv_layers[0])

    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)

    return deduped_mats, joined_count


def run_assemble_mode() -> None:
    build_mega_base_scene()
    remove_cameras_and_lights()
    export_glb(MEGA_BASE_GLB)

    region_glbs, missing_glbs = discover_region_glbs()
    imported_glbs: list[Path] = []
    region_groups: dict[str, list[bpy.types.Object]] = {}
    for glb_path in region_glbs:
        print(f"Importing region GLB: {rel_posix(glb_path)}")
        before_names = set(bpy.data.objects.keys())
        bpy.ops.import_scene.gltf(filepath=str(glb_path))
        new_objs = [bpy.data.objects[n] for n in bpy.data.objects.keys() if n not in before_names]
        region_groups[glb_path.stem] = new_objs
        imported_glbs.append(glb_path)

    removed_cams, removed_lights = remove_cameras_and_lights()
    deduped_mats, joined_count = optimize_assembled_scene(region_groups)
    print(f"Optimized assembled scene: deduplicated {deduped_mats} material slots, joined {joined_count} region meshes")
    mesh_objs, total_tris = count_scene_geometry()
    export_glb(UNIFIED_ISLAND_GLB)
    pack_assembled_glb(UNIFIED_ISLAND_GLB)
    size_bytes = UNIFIED_ISLAND_GLB.stat().st_size

    manifest_paths = discover_region_manifests()
    merged = merge_mega_manifests(
        manifest_paths,
        total_triangles=total_tris,
        total_mesh_objects=mesh_objs,
        glb_bytes=size_bytes,
        imported_glbs=imported_glbs,
    )

    print("=" * 72)
    print("Mega Island Assembly Complete")
    print(f"  Unified GLB:      {rel_posix(UNIFIED_ISLAND_GLB)}")
    print(f"  Base GLB:         {rel_posix(MEGA_BASE_GLB)}")
    print(f"  Merged Manifest:  {rel_posix(MERGED_MANIFEST_JSON)}")
    print(f"  Imported Regions: {len(imported_glbs)} / {len(CANONICAL_REGION_GLBS)}")
    for p in imported_glbs:
        print(f"    + {rel_posix(p)}")
    if missing_glbs:
        print("  Pending/Missing:")
        for m in missing_glbs:
            print(f"    - assets/models/mega/{m}")
    print(f"  Cleaned Extras:   {removed_cams} cameras, {removed_lights} lights")
    print(f"  Mesh Objects:     {mesh_objs}")
    print(f"  Total Triangles:  {total_tris:,}")
    print(f"  Unified Size:     {size_bytes:,} bytes ({size_bytes / 1_000_000:.2f} MB / {size_bytes / 1_048_576:.2f} MiB)")
    print("  Merged Anchors:")
    for key, val in merged.get("counts", {}).items():
        print(f"    * {key}: {val}")
    print("=" * 72)


def main() -> None:
    args = parse_args()
    if args.assemble:
        run_assemble_mode()
    else:
        run_default_mode()


if __name__ == "__main__":
    main()
