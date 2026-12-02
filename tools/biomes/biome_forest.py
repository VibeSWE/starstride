"""Generate the Starstride Whisperwood Forest biome (.glb + gameplay manifest .json).

Run with Blender 5.2+:
    blender --background --python tools/biomes/biome_forest.py

Outputs:
    assets/models/biomes/forest_district.glb
    tools/biomes/forest_district.json

Grand Island Shared Coordinate Contract (glTF +Y up, 1 unit = 1m):
    - Center: (-125.0, 0.0, -110.0), playable biome radius: 80.0m
    - Gentle rolling hills: y = 0..14m
    - Great Ancient Tree centerpiece: (-145.0, 0..38m, -130.0)
    - Connectors: SE toward City (0, 0), E toward Volcano (+125, -110),
      S toward Western (-125, +115).

Coordinate Mapping:
    All spatial logic is authored in glTF world space (X east, Y up, Z south)
    and converted into Blender space (X east, Y north, Z up) via:
        to_blender(x, y, z) = Vector((x, -z, y))
    When exported with `export_yup=True`, Blender maps (xb, yb, zb) -> (xb, zb, -yb),
    producing exact glTF world coordinates (x, y, z).
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GLB_OUTPUT = REPO_ROOT / "assets" / "models" / "biomes" / "forest_district.glb"
MANIFEST_OUTPUT = REPO_ROOT / "tools" / "biomes" / "forest_district.json"

# Biome contract constants (glTF world space)
BIOME_CX = -125.0
BIOME_CZ = -110.0
BIOME_RADIUS = 80.0

GREAT_TREE_X = -145.0
GREAT_TREE_Z = -130.0
GREAT_TREE_BASE_Y = 2.2

BRIDGE_X = -98.0
BRIDGE_Z = -106.0

RUINS_X = -112.0
RUINS_Z = -62.0

ALCOVE_X = -130.0
ALCOVE_Z = -56.0

WEST_GLADE_X = -170.0
WEST_GLADE_Z = -106.0

NORTH_GLADE_X = -132.0
NORTH_GLADE_Z = -166.0

WATER_Y = 0.44


# ---------------------------------------------------------------------------
# Coordinate & Math Helpers
# ---------------------------------------------------------------------------


def to_blender(x: float, y: float, z: float) -> Vector:
    """Convert glTF world (X, Y-up, Z) to Blender (X, Y-north, Z-up)."""
    return Vector((x, -z, y))


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def catmull_rom_2d(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    t2 = t * t
    t3 = t2 * t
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
    return (x, z)


def catmull_rom_3d(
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


def sample_spline_2d(
    pts: list[tuple[float, float]], subdivs: int = 10
) -> list[tuple[float, float]]:
    if len(pts) < 2:
        return list(pts)
    out: list[tuple[float, float]] = []
    n = len(pts)
    for i in range(n - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(n - 1, i + 2)]
        for s in range(subdivs):
            out.append(catmull_rom_2d(p0, p1, p2, p3, s / subdivs))
    out.append(pts[-1])
    return out


def sample_spline_3d(
    pts: list[tuple[float, float, float]], subdivs: int = 8
) -> list[tuple[float, float, float]]:
    if len(pts) < 2:
        return list(pts)
    out: list[tuple[float, float, float]] = []
    n = len(pts)
    for i in range(n - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(n - 1, i + 2)]
        for s in range(subdivs):
            out.append(catmull_rom_3d(p0, p1, p2, p3, s / subdivs))
    out.append(pts[-1])
    return out


def dist_to_polyline_2d(
    x: float, z: float, poly: list[tuple[float, float]]
) -> float:
    best_sq = 1e18
    for i in range(len(poly) - 1):
        ax, az = poly[i]
        bx, bz = poly[i + 1]
        abx = bx - ax
        abz = bz - az
        len_sq = abx * abx + abz * abz
        if len_sq < 1e-8:
            t = 0.0
        else:
            t = clamp(((x - ax) * abx + (z - az) * abz) / len_sq, 0.0, 1.0)
        px = ax + abx * t
        pz = az + abz * t
        d_sq = (x - px) ** 2 + (z - pz) ** 2
        if d_sq < best_sq:
            best_sq = d_sq
    return math.sqrt(best_sq)


def yaw_from_xz(dx: float, dz: float) -> float:
    """Return glTF +Y rotation (radians) that aligns local -Z forward to (dx, dz)."""
    return math.atan2(-dx, -dz)


# ---------------------------------------------------------------------------
# Biome Path & Stream Definitions (glTF XZ)
# ---------------------------------------------------------------------------

STREAM_CONTROL = [
    (-96.0, -154.0),
    (-97.0, -132.0),
    (-98.0, -106.0),
    (-89.0, -90.0),
    (-75.0, -85.0),
]
STREAM_SAMPLES = sample_spline_2d(STREAM_CONTROL, subdivs=10)

# Curved forest dirt trails connecting City (SE), Volcano (E), Western (S),
# Great Tree tunnels, Ruins Circle, and the two secret glades.
TRAIL_SPECS: list[tuple[str, float, list[tuple[float, float]]]] = [
    # E (Volcano) -> Footbridge -> Crossroads -> Great Tree -> NW back loop
    (
        "east_to_tree",
        4.6,
        [
            (-47.0, -110.0),
            (-72.0, -109.0),
            (-98.0, -106.0),
            (-118.0, -104.0),
            (-133.0, -118.0),
            (-145.0, -130.0),
            (-156.0, -142.0),
            (-150.0, -160.0),
            (-132.0, -166.0),
        ],
    ),
    # SE (City) -> Crossroads
    (
        "se_to_crossroads",
        4.6,
        [
            (-68.5, -60.0),
            (-82.0, -70.0),
            (-100.0, -86.0),
            (-118.0, -104.0),
        ],
    ),
    # S (Western) -> Ruins Circle -> Crossroads
    (
        "south_to_ruins",
        4.6,
        [
            (-125.0, -34.5),
            (-117.0, -48.0),
            (-112.0, -62.0),
            (-114.0, -84.0),
            (-118.0, -104.0),
        ],
    ),
    # West Mushroom Glade loop connecting Great Tree SW portal & Crossroads
    (
        "west_glade_loop",
        4.0,
        [
            (-145.0, -130.0),
            (-156.0, -119.0),
            (-170.0, -106.0),
            (-154.0, -98.0),
            (-134.0, -98.0),
            (-118.0, -104.0),
        ],
    ),
    # NE Overlook approach spur from East Trail up to the Canopy Rail launch terrace
    (
        "ne_overlook_spur",
        3.8,
        [
            (-72.0, -109.0),
            (-71.0, -128.0),
            (-78.5, -148.5),
        ],
    ),
]

TRAIL_POLYLINES: list[tuple[str, float, list[tuple[float, float]]]] = [
    (name, half_w, sample_spline_2d(pts, subdivs=8))
    for name, half_w, pts in TRAIL_SPECS
]

# Elevated Canopy Vine/Log Grind Rail control points (glTF XYZ)
CANOPY_RAIL_POINTS: list[tuple[float, float, float]] = [
    (-88.0, 12.8, -143.0),
    (-106.0, 15.2, -134.0),
    (-124.0, 16.4, -118.0),
    (-144.0, 14.6, -98.0),
    (-162.0, 11.4, -80.0),
]


# ---------------------------------------------------------------------------
# Analytical Heightfield (glTF Y in [0, 14m])
# ---------------------------------------------------------------------------


def min_trail_dist(x: float, z: float) -> float:
    best = 1e9
    for _name, half_w, poly in TRAIL_POLYLINES:
        d = dist_to_polyline_2d(x, z, poly) - half_w
        if d < best:
            best = d
    return best


def terrain_height(x: float, z: float) -> float:
    """Smooth Kirby-style rolling hills (0..14m) with trails, stream & pads."""
    dx_c = x - BIOME_CX
    dz_c = z - BIOME_CZ
    r_c = math.hypot(dx_c, dz_c)

    # Outer island skirt: cleanly reaches 0.0 at r >= 78m
    edge_mask = 1.0 - smoothstep(64.0, 78.0, r_c)
    if edge_mask <= 1e-5:
        return 0.0

    # Gentle organic meadow base
    h = 0.75 + 0.35 * math.sin(0.052 * x + 0.028 * z) * math.cos(
        0.046 * z - 0.022 * x
    )

    # Rolling hills (cx, cz, amplitude, sigma)
    hills = [
        (GREAT_TREE_X, GREAT_TREE_Z, 1.9, 25.0),
        (-84.0, -148.0, 10.6, 18.5),   # NE Overlook Hill (~11.4m)
        (-166.0, -78.0, 9.4, 17.5),    # SW Mossy Knoll (~10.2m)
        (-168.0, -146.0, 12.4, 16.5),  # NW Moss Crest (~13.4m)
        (-68.0, -80.0, 5.4, 13.0),     # East Fern Ridge (~6.2m)
        (-122.0, -162.0, 4.6, 14.0),   # North Saddle (~5.3m)
        (-146.0, -68.0, 3.8, 13.0),    # South-West Moss Mound
    ]
    for hx, hz, amp, sigma in hills:
        d2 = (x - hx) ** 2 + (z - hz) ** 2
        h += amp * math.exp(-d2 / (2.0 * sigma * sigma))

    # Gently calm height along main low-elevation dirt trails (skip NE hill spur)
    low_trail_d = 1e9
    for name, half_w, poly in TRAIL_POLYLINES:
        if name == "ne_overlook_spur":
            continue
        d = dist_to_polyline_2d(x, z, poly)
        eff = d - half_w
        if eff < low_trail_d:
            low_trail_d = eff
    if low_trail_d < 7.0:
        t_flat = 1.0 - smoothstep(0.0, 7.0, low_trail_d)
        target_trail = min(h, 1.85)
        h = h * (1.0 - 0.68 * t_flat) + target_trail * (0.68 * t_flat)

    # Flat terraced pads for key landmarks & hilltop launch terrace
    pads = [
        (GREAT_TREE_X, GREAT_TREE_Z, GREAT_TREE_BASE_Y, 13.5, 22.0),
        (RUINS_X, RUINS_Z, 1.6, 13.0, 20.0),
        (ALCOVE_X, ALCOVE_Z, 1.5, 5.5, 11.0),
        (WEST_GLADE_X, WEST_GLADE_Z, 2.0, 10.0, 17.0),
        (NORTH_GLADE_X, NORTH_GLADE_Z, 2.8, 8.0, 14.0),
        (-79.0, -148.0, 10.2, 6.5, 13.5),  # NE Overlook ramp launch terrace
    ]
    for px, pz, py, r_in, r_out in pads:
        d = math.hypot(x - px, z - pz)
        if d < r_out:
            w = 1.0 - smoothstep(r_in, r_out, d)
            h = h * (1.0 - w) + py * w

    # Carve gentle turquoise woodland stream bed (plus spring & splash ponds)
    d_stream = dist_to_polyline_2d(x, z, STREAM_SAMPLES)
    d_spring = math.hypot(x - (-96.0), z - (-154.0)) - 4.2
    d_lagoon = math.hypot(x - (-75.0), z - (-85.0)) - 5.8
    d_water = min(d_stream - 2.6, d_spring, d_lagoon)
    if d_water < 5.5:
        w_stream = 1.0 - smoothstep(-0.5, 5.5, d_water)
        h = h * (1.0 - w_stream) + 0.14 * w_stream

    # Keep within 0..13.9m and smoothly feather to 0.0 at island edge
    h = clamp(h, 0.06, 13.9) * edge_mask
    return round(h, 4) if edge_mask < 1e-4 else h


# ---------------------------------------------------------------------------
# Blender Scene & Material Helpers
# ---------------------------------------------------------------------------


def srgb_to_linear_channel(c: float) -> float:
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    r = srgb_to_linear_channel(int(h[0:2], 16) / 255.0)
    g = srgb_to_linear_channel(int(h[2:4], 16) / 255.0)
    b = srgb_to_linear_channel(int(h[4:6], 16) / 255.0)
    return (r, g, b, alpha)


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.65,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for {name}")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if coat_weight > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Ground & landscape
        "grass_meadow": make_material("Forest_GrassMeadow", "#3FA84A", roughness=0.82),
        "grass_moss": make_material("Forest_GrassMoss", "#5AC451", roughness=0.78),
        "grass_deep": make_material("Forest_GrassDeep", "#2B7D3C", roughness=0.84),
        "dirt_trail": make_material("Forest_DirtTrail", "#C99A64", roughness=0.88),
        "dirt_edge": make_material("Forest_DirtEdge", "#9E784D", roughness=0.88),
        "stream_bed": make_material("Forest_StreamBed", "#65898C", roughness=0.75),
        "stream_water": make_material(
            "Forest_StreamWater",
            "#25CED6",
            roughness=0.12,
            coat_weight=0.65,
            emission_hex="#18A8B8",
            emission_strength=0.22,
        ),
        "water_foam": make_material(
            "Forest_WaterFoam",
            "#BDF9FA",
            roughness=0.25,
            emission_hex="#8CF2F5",
            emission_strength=0.35,
        ),
        # Wood & foliage
        "bark_ancient": make_material("Forest_BarkAncient", "#694127", roughness=0.86),
        "bark_warm": make_material("Forest_BarkWarm", "#855233", roughness=0.84),
        "timber_plank": make_material("Forest_TimberPlank", "#BA8249", roughness=0.72),
        "timber_dark": make_material("Forest_TimberDark", "#5D3B23", roughness=0.80),
        "leaf_emerald": make_material("Forest_LeafEmerald", "#2FA646", roughness=0.68),
        "leaf_sunlit": make_material("Forest_LeafSunlit", "#68D451", roughness=0.62),
        "leaf_pine": make_material("Forest_LeafPine", "#1E6F3C", roughness=0.72),
        "leaf_blossom": make_material("Forest_LeafBlossom", "#F586A8", roughness=0.58),
        "vine_glow": make_material(
            "Forest_VineGlow",
            "#6AF06E",
            roughness=0.35,
            emission_hex="#4DE864",
            emission_strength=0.85,
        ),
        # Stone & ruins
        "stone_ruins": make_material("Forest_StoneRuins", "#8D998E", roughness=0.82),
        "stone_dark": make_material("Forest_StoneDark", "#636E68", roughness=0.86),
        "stone_moss": make_material("Forest_StoneMoss", "#4CA246", roughness=0.76),
        # Props & whimsical details
        "mushroom_red": make_material(
            "Forest_MushroomRed", "#E03B42", roughness=0.38, coat_weight=0.25
        ),
        "mushroom_cream": make_material("Forest_MushroomCream", "#F7EBD2", roughness=0.62),
        "lantern_gold": make_material(
            "Forest_LanternGold",
            "#FFD647",
            roughness=0.18,
            emission_hex="#FFB829",
            emission_strength=2.2,
        ),
        "rune_cyan": make_material(
            "Forest_RuneCyan",
            "#42F2E8",
            roughness=0.2,
            emission_hex="#28E6DC",
            emission_strength=1.8,
        ),
        # Gameplay markers
        "boost_base": make_material(
            "Forest_BoostBase", "#203D3B", metallic=0.25, roughness=0.4
        ),
        "boost_glow": make_material(
            "Forest_BoostGlow",
            "#FFE047",
            roughness=0.18,
            emission_hex="#FFBD1F",
            emission_strength=2.4,
        ),
        "boost_cyan": make_material(
            "Forest_BoostCyan",
            "#38F0C4",
            roughness=0.2,
            emission_hex="#24E5B8",
            emission_strength=1.9,
        ),
        "ramp_stripe": make_material(
            "Forest_RampStripe",
            "#FF9C2E",
            roughness=0.3,
            emission_hex="#FF8C1A",
            emission_strength=1.2,
        ),
        "updraft_ring": make_material(
            "Forest_UpdraftRing",
            "#7CF8B8",
            roughness=0.2,
            emission_hex="#4CF09C",
            emission_strength=2.0,
        ),
        "machine_pad_gold": make_material(
            "Forest_MachinePadGold",
            "#F5C238",
            metallic=0.6,
            roughness=0.28,
            emission_hex="#F0AA1A",
            emission_strength=0.9,
        ),
    }


def finalize_bmesh(
    name: str,
    bm: bmesh.types.BMesh,
    materials: list[bpy.types.Material],
    *,
    parent: bpy.types.Object | None = None,
    location: Vector | None = None,
    rotation_z: float = 0.0,
    smooth: bool = True,
    recalc_normals: bool = False,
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

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    if location is not None:
        obj.location = location
    if abs(rotation_z) > 1e-6:
        obj.rotation_euler = Euler((0.0, 0.0, rotation_z), "XYZ")
    return obj


# ---------------------------------------------------------------------------
# BMesh Primitive Builders (operating directly in Blender space)
# ---------------------------------------------------------------------------


def add_box_bm(
    bm: bmesh.types.BMesh,
    center: Vector,
    size: tuple[float, float, float],
    *,
    rot_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    mat_idx: int = 0,
) -> None:
    mat = (
        Matrix.Translation(center)
        @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
        @ Matrix.Diagonal((size[0], size[1], size[2], 1.0))
    )
    ret = bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
    verts = set(ret["verts"])
    for f in bm.faces:
        if all(v in verts for v in f.verts):
            f.material_index = mat_idx


def add_cylinder_bm(
    bm: bmesh.types.BMesh,
    base_center: Vector,
    height: float,
    r_bottom: float,
    r_top: float,
    *,
    segments: int = 10,
    rot_euler: tuple[float, float, float] = (0.0, 0.0, 0.0),
    mat_idx: int = 0,
    cap_ends: bool = True,
) -> None:
    rot = Euler(rot_euler, "XYZ").to_matrix().to_4x4()
    local_mid = Vector((0.0, 0.0, height * 0.5))
    world_mid = base_center + (rot @ local_mid)
    mat = Matrix.Translation(world_mid) @ rot
    ret = bmesh.ops.create_cone(
        bm,
        cap_ends=cap_ends,
        cap_tris=False,
        segments=segments,
        radius1=r_bottom,
        radius2=r_top,
        depth=height,
        matrix=mat,
    )
    verts = set(ret["verts"])
    for f in bm.faces:
        if all(v in verts for v in f.verts):
            f.material_index = mat_idx


def add_icosphere_bm(
    bm: bmesh.types.BMesh,
    center: Vector,
    scale: tuple[float, float, float],
    *,
    subdivisions: int = 2,
    rot_z: float = 0.0,
    mat_idx: int = 0,
) -> None:
    mat = (
        Matrix.Translation(center)
        @ Euler((0.0, 0.0, rot_z), "XYZ").to_matrix().to_4x4()
        @ Matrix.Diagonal((scale[0], scale[1], scale[2], 1.0))
    )
    ret = bmesh.ops.create_icosphere(
        bm, subdivisions=subdivisions, radius=1.0, matrix=mat
    )
    verts = set(ret["verts"])
    for f in bm.faces:
        if all(v in verts for v in f.verts):
            f.material_index = mat_idx


def add_tube_along_points(
    bm: bmesh.types.BMesh,
    pts_blender: list[Vector],
    radii: list[float],
    *,
    sides: int = 8,
    mat_idx: int = 0,
    cap_start: bool = True,
    cap_end: bool = True,
) -> None:
    """Sweep a circular cross-section tube along a 3D polyline in Blender space."""
    n = len(pts_blender)
    if n < 2:
        return
    rings: list[list[bmesh.types.BMVert]] = []
    up_ref = Vector((0.0, 0.0, 1.0))

    prev_norm: Vector | None = None
    for i, p in enumerate(pts_blender):
        if i == 0:
            tangent = (pts_blender[1] - pts_blender[0]).normalized()
        elif i == n - 1:
            tangent = (pts_blender[-1] - pts_blender[-2]).normalized()
        else:
            tangent = (pts_blender[i + 1] - pts_blender[i - 1]).normalized()
        if tangent.length < 1e-6:
            tangent = Vector((0.0, 0.0, 1.0))

        if prev_norm is None:
            ref = up_ref if abs(tangent.dot(up_ref)) < 0.92 else Vector((1.0, 0.0, 0.0))
            side = tangent.cross(ref).normalized()
            norm = side.cross(tangent).normalized()
        else:
            # Parallel transport to avoid sudden twists
            proj = prev_norm - tangent * prev_norm.dot(tangent)
            if proj.length < 1e-5:
                ref = up_ref if abs(tangent.dot(up_ref)) < 0.92 else Vector((1.0, 0.0, 0.0))
                side = tangent.cross(ref).normalized()
                norm = side.cross(tangent).normalized()
            else:
                norm = proj.normalized()
                side = tangent.cross(norm).normalized()
        prev_norm = norm

        r = radii[i]
        ring = []
        for s in range(sides):
            ang = 2.0 * math.pi * s / sides
            offset = (side * math.cos(ang) + norm * math.sin(ang)) * r
            ring.append(bm.verts.new(p + offset))
        rings.append(ring)

    for i in range(n - 1):
        r0 = rings[i]
        r1 = rings[i + 1]
        for s in range(sides):
            sn = (s + 1) % sides
            try:
                f = bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                f.material_index = mat_idx
            except ValueError:
                pass

    if cap_start and len(rings[0]) >= 3:
        try:
            f = bm.faces.new(list(reversed(rings[0])))
            f.material_index = mat_idx
        except ValueError:
            pass
    if cap_end and len(rings[-1]) >= 3:
        try:
            f = bm.faces.new(rings[-1])
            f.material_index = mat_idx
        except ValueError:
            pass


# ---------------------------------------------------------------------------
# 1. Rolling Mossy Terrain (`Collider_Forest_Terrain`)
# ---------------------------------------------------------------------------


def build_terrain(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    bm = bmesh.new()
    rings = 30
    sectors = 64

    center_y = terrain_height(BIOME_CX, BIOME_CZ)
    center_vert = bm.verts.new(to_blender(BIOME_CX, center_y, BIOME_CZ))

    ring_verts: list[list[bmesh.types.BMVert]] = []
    ring_coords: list[list[tuple[float, float, float]]] = []

    for ri in range(1, rings + 1):
        t = ri / rings
        # Slight concentration near mid-radii where trails/hills live
        r = BIOME_RADIUS * (t ** 0.96)
        verts = []
        coords = []
        for si in range(sectors):
            theta = 2.0 * math.pi * si / sectors
            x = BIOME_CX + r * math.cos(theta)
            z = BIOME_CZ + r * math.sin(theta)
            y = terrain_height(x, z)
            verts.append(bm.verts.new(to_blender(x, y, z)))
            coords.append((x, y, z))
        ring_verts.append(verts)
        ring_coords.append(coords)

    def choose_mat(x: float, y: float, z: float) -> int:
        # 0: grass_meadow, 1: grass_moss, 2: grass_deep, 3: stream_bed
        d_stream = dist_to_polyline_2d(x, z, STREAM_SAMPLES)
        d_spring = math.hypot(x - (-96.0), z - (-154.0)) - 4.0
        d_lagoon = math.hypot(x - (-75.0), z - (-85.0)) - 5.5
        if min(d_stream - 2.4, d_spring, d_lagoon) < 0.8:
            return 3
        if y > 5.8:
            return 1
        if y < 1.25 and math.hypot(x - BIOME_CX, z - BIOME_CZ) < 65.0:
            return 2
        return 0

    # Inner fan (ensure CCW in Blender XY so normal points +Z)
    for si in range(sectors):
        sn = (si + 1) % sectors
        v0 = center_vert
        v1 = ring_verts[0][sn]
        v2 = ring_verts[0][si]
        f = bm.faces.new((v0, v1, v2))
        cx, cy, cz = ring_coords[0][si]
        f.material_index = choose_mat(cx, cy, cz)

    # Outer concentric rings
    for ri in range(rings - 1):
        r0 = ring_verts[ri]
        r1 = ring_verts[ri + 1]
        c0 = ring_coords[ri]
        c1 = ring_coords[ri + 1]
        for si in range(sectors):
            sn = (si + 1) % sectors
            # Winding so cross product points +Z in Blender (+Y in glTF)
            f = bm.faces.new((r0[si], r0[sn], r1[sn], r1[si]))
            mx = 0.25 * (c0[si][0] + c0[sn][0] + c1[sn][0] + c1[si][0])
            my = 0.25 * (c0[si][1] + c0[sn][1] + c1[sn][1] + c1[si][1])
            mz = 0.25 * (c0[si][2] + c0[sn][2] + c1[sn][2] + c1[si][2])
            f.material_index = choose_mat(mx, my, mz)

    bm.normal_update()
    for f in bm.faces:
        if f.normal.z < 0.0:
            f.normal_flip()

    return finalize_bmesh(
        "Collider_Forest_Terrain",
        bm,
        [
            mats["grass_meadow"],
            mats["grass_moss"],
            mats["grass_deep"],
            mats["stream_bed"],
        ],
        parent=root,
        smooth=True,
    )


# ---------------------------------------------------------------------------
# 2. Curved Forest Dirt Trail Ribbons & Turquoise Woodland Stream
# ---------------------------------------------------------------------------


def build_trails_and_stream(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    # Dirt trail ribbons conforming smoothly just above terrain
    bm_trails = bmesh.new()
    for name, half_w, poly in TRAIL_POLYLINES:
        n = len(poly)
        left_outer: list[bmesh.types.BMVert] = []
        left_inner: list[bmesh.types.BMVert] = []
        right_inner: list[bmesh.types.BMVert] = []
        right_outer: list[bmesh.types.BMVert] = []

        for i, (px, pz) in enumerate(poly):
            if i == 0:
                tx, tz = poly[1][0] - px, poly[1][1] - pz
            elif i == n - 1:
                tx, tz = px - poly[-2][0], pz - poly[-2][1]
            else:
                tx, tz = poly[i + 1][0] - poly[i - 1][0], poly[i + 1][1] - poly[i - 1][1]
            tlen = math.hypot(tx, tz) or 1.0
            tx /= tlen
            tz /= tlen
            # Perpendicular in XZ
            nx, nz = -tz, tx

            # Skip drawing dirt above water where the footbridge spans
            y_lift = 0.075
            if name == "east_to_tree" and math.hypot(px - BRIDGE_X, pz - BRIDGE_Z) < 6.4:
                y_lift = -0.06  # gently tucked under stream bed (>= 0.0)

            inner_w = half_w * 0.78
            outer_w = half_w * 1.06

            for offset, target_list, lift in [
                (-outer_w, left_outer, y_lift - 0.045),
                (-inner_w, left_inner, y_lift),
                (inner_w, right_inner, y_lift),
                (outer_w, right_outer, y_lift - 0.045),
            ]:
                wx = px + nx * offset
                wz = pz + nz * offset
                wy = max(0.01, terrain_height(wx, wz) + lift)
                target_list.append(bm_trails.verts.new(to_blender(wx, wy, wz)))

        for i in range(n - 1):
            for col_a, col_b, mat_idx in [
                (left_outer, left_inner, 1),
                (left_inner, right_inner, 0),
                (right_inner, right_outer, 1),
            ]:
                try:
                    f = bm_trails.faces.new(
                        (col_a[i], col_b[i], col_b[i + 1], col_a[i + 1])
                    )
                    f.material_index = mat_idx
                except ValueError:
                    pass

    bm_trails.normal_update()
    for f in bm_trails.faces:
        if f.normal.z < 0.0:
            f.normal_flip()

    finalize_bmesh(
        "Visual_Forest_Trails",
        bm_trails,
        [mats["dirt_trail"], mats["dirt_edge"]],
        parent=root,
        smooth=True,
    )

    # Turquoise woodland stream ribbon + spring pool + splash lagoon
    bm_water = bmesh.new()
    n = len(STREAM_SAMPLES)
    w_left: list[bmesh.types.BMVert] = []
    w_right: list[bmesh.types.BMVert] = []
    for i, (px, pz) in enumerate(STREAM_SAMPLES):
        if i == 0:
            tx, tz = STREAM_SAMPLES[1][0] - px, STREAM_SAMPLES[1][1] - pz
        elif i == n - 1:
            tx, tz = px - STREAM_SAMPLES[-2][0], pz - STREAM_SAMPLES[-2][1]
        else:
            tx = STREAM_SAMPLES[i + 1][0] - STREAM_SAMPLES[i - 1][0]
            tz = STREAM_SAMPLES[i + 1][1] - STREAM_SAMPLES[i - 1][1]
        tlen = math.hypot(tx, tz) or 1.0
        tx /= tlen
        tz /= tlen
        nx, nz = -tz, tx

        # Gently vary stream width for natural flow
        half_w = 3.2 + 0.65 * math.sin(i * 0.45)
        w_left.append(
            bm_water.verts.new(to_blender(px - nx * half_w, WATER_Y, pz - nz * half_w))
        )
        w_right.append(
            bm_water.verts.new(to_blender(px + nx * half_w, WATER_Y, pz + nz * half_w))
        )

    for i in range(n - 1):
        try:
            f = bm_water.faces.new((w_left[i], w_right[i], w_right[i + 1], w_left[i + 1]))
            f.material_index = 0
        except ValueError:
            pass

    # Spring pool & SE splash lagoon discs + sparkling foam rings
    for cx, cz, rad in [(-96.0, -154.0, 5.2), (-75.0, -85.0, 6.8)]:
        segs = 18
        vc = bm_water.verts.new(to_blender(cx, WATER_Y + 0.01, cz))
        ring = [
            bm_water.verts.new(
                to_blender(
                    cx + rad * math.cos(2.0 * math.pi * k / segs),
                    WATER_Y,
                    cz + rad * math.sin(2.0 * math.pi * k / segs),
                )
            )
            for k in range(segs)
        ]
        for k in range(segs):
            kn = (k + 1) % segs
            f = bm_water.faces.new((vc, ring[kn], ring[k]))
            f.material_index = 0

        # Glowing foam ripple ring inside the pool
        r_in = rad * 0.42
        r_out = rad * 0.54
        ring_a = [
            bm_water.verts.new(
                to_blender(
                    cx + r_in * math.cos(2.0 * math.pi * k / segs),
                    WATER_Y + 0.03,
                    cz + r_in * math.sin(2.0 * math.pi * k / segs),
                )
            )
            for k in range(segs)
        ]
        ring_b = [
            bm_water.verts.new(
                to_blender(
                    cx + r_out * math.cos(2.0 * math.pi * k / segs),
                    WATER_Y + 0.03,
                    cz + r_out * math.sin(2.0 * math.pi * k / segs),
                )
            )
            for k in range(segs)
        ]
        for k in range(segs):
            kn = (k + 1) % segs
            f = bm_water.faces.new((ring_a[k], ring_a[kn], ring_b[kn], ring_b[k]))
            f.material_index = 1

    # Add a few cheerful lily pads floating on the stream & lagoon
    lily_spots = [
        (-95.0, -152.0, 0.95),
        (-98.2, -155.5, 0.78),
        (-95.6, -124.0, 0.85),
        (-73.0, -83.5, 1.10),
        (-77.5, -87.0, 0.90),
        (-72.2, -88.2, 0.72),
    ]
    for lx, lz, lrad in lily_spots:
        add_cylinder_bm(
            bm_water,
            to_blender(lx, WATER_Y + 0.02, lz),
            0.06,
            lrad,
            lrad * 0.96,
            segments=9,
            mat_idx=2,
        )

    bm_water.normal_update()
    for f in bm_water.faces:
        if f.normal.z < 0.0:
            f.normal_flip()

    finalize_bmesh(
        "Visual_Forest_Stream",
        bm_water,
        [mats["stream_water"], mats["water_foam"], mats["leaf_sunlit"]],
        parent=root,
        smooth=True,
    )


# ---------------------------------------------------------------------------
# 3. Great Ancient Tree at (-145, -130) (y = 0..38m)
# ---------------------------------------------------------------------------


def build_great_tree(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm_trunk = bmesh.new()
    bm_canopy = bmesh.new()
    bm_lanterns = bmesh.new()

    base_y = GREAT_TREE_BASE_Y

    # 4 Colossal Arched Buttress Roots oriented at 0°, 90°, 180°, 270°
    # leaving 4 wide hover-through tunnel portals at 45° (SE), 135° (SW),
    # 225° (NW), 315° (NE) (~10m wide, ~7.6m tall clearance!).
    # Each root arches gracefully inward and spirals gently up into a hollow
    # sunlit upper trunk core (inner radius ~4.4m) so the Emerald Updraft
    # lifts gliders cleanly up to the upper canopy perch at y = 23.5m!
    for idx in range(4):
        base_ang = idx * (math.pi * 0.5)
        pts_b: list[Vector] = []
        radii: list[float] = []
        steps = 14
        for s in range(steps):
            t = s / (steps - 1)
            # Outer foot spreads to r = 17.0m on ground, rises into arch at y = 10..22m
            if t < 0.48:
                u = t / 0.48
                r = 17.2 - 11.2 * (u ** 0.85)
                y = (base_y - 0.8) + 11.2 * (math.sin(u * math.pi * 0.5) ** 1.15)
                ang = base_ang + 0.12 * u
                rad = 2.45 - 0.55 * u
            else:
                u = (t - 0.48) / 0.52
                # Intertwined upper trunk pillar curving slightly outward toward canopy boughs
                r = 6.0 + 1.1 * math.sin(u * math.pi)
                y = (base_y + 10.4) + 11.6 * u
                ang = base_ang + 0.12 + 0.42 * u
                rad = 1.90 - 0.42 * u

            wx = GREAT_TREE_X + r * math.cos(ang)
            wz = GREAT_TREE_Z + r * math.sin(ang)
            pts_b.append(to_blender(wx, y, wz))
            radii.append(rad)

        add_tube_along_points(bm_trunk, pts_b, radii, sides=9, mat_idx=0)

        # Secondary sprawling surface root spur flanking each buttress foot
        for side_sign in (-1.0, 1.0):
            spur_pts: list[Vector] = []
            spur_rads: list[float] = []
            for s in range(6):
                u = s / 5.0
                ang = base_ang + side_sign * (0.14 + 0.20 * u)
                r = 12.2 + 8.5 * u
                y = max(
                    0.55,
                    terrain_height(
                        GREAT_TREE_X + r * math.cos(ang),
                        GREAT_TREE_Z + r * math.sin(ang),
                    )
                    + (1.4 * (1.0 - u) ** 1.3 - 0.20 * u),
                )
                spur_pts.append(
                    to_blender(
                        GREAT_TREE_X + r * math.cos(ang),
                        y,
                        GREAT_TREE_Z + r * math.sin(ang),
                    )
                )
                spur_rads.append(1.15 * (1.0 - 0.68 * u))
            add_tube_along_points(bm_trunk, spur_pts, spur_rads, sides=6, mat_idx=1)

    # Archway timber-bark collar ring connecting the 4 buttress pillars at y = 11.5m
    # (framed around the open central chimney, radius = 6.2m, tube radius = 1.35m)
    collar_pts: list[Vector] = []
    collar_rads: list[float] = []
    collar_segs = 20
    for s in range(collar_segs + 1):
        ang = 2.0 * math.pi * s / collar_segs
        r = 6.15 + 0.35 * math.cos(4.0 * ang)
        y = base_y + 9.4 + 0.55 * math.sin(4.0 * ang + math.pi * 0.5)
        collar_pts.append(
            to_blender(
                GREAT_TREE_X + r * math.cos(ang),
                y,
                GREAT_TREE_Z + r * math.sin(ang),
            )
        )
        collar_rads.append(1.25)
    add_tube_along_points(
        bm_trunk, collar_pts, collar_rads, sides=8, mat_idx=0, cap_start=False, cap_end=False
    )

    # Upper canopy perch ring (flat mossy branch shelf around y = 21.8m for updraft exit)
    perch_pts: list[Vector] = []
    perch_rads: list[float] = []
    for s in range(collar_segs + 1):
        ang = 2.0 * math.pi * s / collar_segs
        r = 6.4
        perch_pts.append(
            to_blender(
                GREAT_TREE_X + r * math.cos(ang),
                21.8,
                GREAT_TREE_Z + r * math.sin(ang),
            )
        )
        perch_rads.append(1.15)
    add_tube_along_points(
        bm_trunk, perch_pts, perch_rads, sides=7, mat_idx=1, cap_start=False, cap_end=False
    )

    # 6 Sweeping Gnarled Canopy Boughs reaching out to support the broad tiered emerald crown
    bough_tips: list[tuple[float, float, float]] = []
    for bi in range(6):
        ang = bi * (math.pi / 3.0) + 0.32
        b_pts: list[Vector] = []
        b_rads: list[float] = []
        for s in range(7):
            u = s / 6.0
            r = 5.8 + 14.5 * u
            y = 18.8 + 6.4 * (u ** 0.85) + 1.2 * math.sin(u * math.pi)
            a_twist = ang + 0.14 * math.sin(u * math.pi)
            wx = GREAT_TREE_X + r * math.cos(a_twist)
            wz = GREAT_TREE_Z + r * math.sin(a_twist)
            b_pts.append(to_blender(wx, y, wz))
            b_rads.append(1.45 * (1.0 - 0.62 * u))
        add_tube_along_points(bm_trunk, b_pts, b_rads, sides=7, mat_idx=1)
        tip_ang = ang + 0.04
        bough_tips.append(
            (
                GREAT_TREE_X + 18.5 * math.cos(tip_ang),
                24.8,
                GREAT_TREE_Z + 18.5 * math.sin(tip_ang),
            )
        )

    # 3 Broad Tiered Emerald Canopy Layers (y = 20..37.5m)
    # Tier 1: 6 plump outer emerald lobes resting on the 6 boughs
    for bi, (tx, ty, tz) in enumerate(bough_tips):
        mat_idx = 0 if bi % 2 == 0 else 1
        add_icosphere_bm(
            bm_canopy,
            to_blender(tx, ty + 0.8, tz),
            (8.6, 8.2, 4.9),
            subdivisions=2,
            rot_z=bi * 0.55,
            mat_idx=mat_idx,
        )

    # Tier 2: 5 rich mid-crown lobes bridging upward
    for mi in range(5):
        ang = mi * (2.0 * math.pi / 5.0) + 0.2
        mx = GREAT_TREE_X + 10.5 * math.cos(ang)
        mz = GREAT_TREE_Z + 10.5 * math.sin(ang)
        add_icosphere_bm(
            bm_canopy,
            to_blender(mx, 30.2, mz),
            (8.4, 8.0, 4.8),
            subdivisions=2,
            rot_z=ang,
            mat_idx=1 if mi % 2 == 0 else 0,
        )

    # Tier 3: Sunlit grand crown dome reaching y = 37.5m (within 0..38m!)
    add_icosphere_bm(
        bm_canopy,
        to_blender(GREAT_TREE_X, 33.4, GREAT_TREE_Z),
        (10.2, 10.2, 4.1),
        subdivisions=2,
        rot_z=0.4,
        mat_idx=1,
    )
    # Cheerful pink blossom accent puffs tucked on the sunlit south-east crown
    for bx_off, by, bz_off, br in [
        (13.5, 27.6, 8.2, 3.2),
        (-9.5, 28.4, 13.8, 2.8),
        (4.5, 34.4, 7.6, 2.7),
    ]:
        add_icosphere_bm(
            bm_canopy,
            to_blender(GREAT_TREE_X + bx_off, by, GREAT_TREE_Z + bz_off),
            (br, br * 0.92, br * 0.72),
            subdivisions=1,
            mat_idx=2,
        )

    # Glowing Golden Fruit / Lantern Orbs suspended beneath the canopy & root arches!
    # 6 hanging beneath outer boughs
    for bi, (tx, ty, tz) in enumerate(bough_tips):
        ang = bi * (math.pi / 3.0) + 0.32
        lx = GREAT_TREE_X + 15.2 * math.cos(ang)
        lz = GREAT_TREE_Z + 15.2 * math.sin(ang)
        ly = 19.2 + (bi % 2) * 1.4
        # Vine stem connecting orb up into the bough
        add_cylinder_bm(
            bm_lanterns,
            to_blender(lx, ly + 0.9, lz),
            3.6,
            0.14,
            0.16,
            segments=5,
            mat_idx=1,
        )
        # Glowing golden fruit orb
        add_icosphere_bm(
            bm_lanterns,
            to_blender(lx, ly, lz),
            (1.15, 1.15, 1.32),
            subdivisions=1,
            mat_idx=0,
        )

    # 4 glowing lantern orbs crowning the 4 hover-through root tunnel portals!
    for pi in range(4):
        ang = pi * (math.pi * 0.5) + math.pi * 0.25
        lx = GREAT_TREE_X + 7.2 * math.cos(ang)
        lz = GREAT_TREE_Z + 7.2 * math.sin(ang)
        ly = base_y + 7.4
        add_cylinder_bm(
            bm_lanterns,
            to_blender(lx, ly + 0.65, lz),
            1.6,
            0.12,
            0.12,
            segments=5,
            mat_idx=1,
        )
        add_icosphere_bm(
            bm_lanterns,
            to_blender(lx, ly, lz),
            (0.85, 0.85, 0.98),
            subdivisions=1,
            mat_idx=0,
        )

    finalize_bmesh(
        "Collider_Forest_GreatTree",
        bm_trunk,
        [mats["bark_ancient"], mats["bark_warm"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )
    finalize_bmesh(
        "Visual_Forest_GreatTreeCanopy",
        bm_canopy,
        [mats["leaf_emerald"], mats["leaf_sunlit"], mats["leaf_blossom"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )
    finalize_bmesh(
        "Visual_Forest_GreatTreeLanterns",
        bm_lanterns,
        [mats["lantern_gold"], mats["vine_glow"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )


# ---------------------------------------------------------------------------
# 4. Arched Wooden Footbridge (`Collider_Forest_Bridge` + rails)
# ---------------------------------------------------------------------------


def build_wooden_footbridge(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm_deck = bmesh.new()
    bm_rails = bmesh.new()

    # Span East-West across stream at (-98, -106), slightly rotated to match East Trail
    span_len = 20.0
    width = 7.4
    yaw = math.radians(-8.0)  # slight tilt aligned with (-72,-109) -> (-118,-104)
    cos_y = math.cos(yaw)
    sin_y = math.sin(yaw)

    def bridge_world(local_u: float, local_v: float, local_y: float) -> Vector:
        # local_u along bridge length (-10..+10), local_v across width (-3.7..+3.7)
        wx = BRIDGE_X + local_u * cos_y - local_v * sin_y
        wz = BRIDGE_Z + local_u * sin_y + local_v * cos_y
        return to_blender(wx, local_y, wz)

    west_end_y = terrain_height(
        BRIDGE_X - (span_len * 0.5) * cos_y, BRIDGE_Z - (span_len * 0.5) * sin_y
    )
    east_end_y = terrain_height(
        BRIDGE_X + (span_len * 0.5) * cos_y, BRIDGE_Z + (span_len * 0.5) * sin_y
    )

    def arch_y(local_u: float) -> float:
        # Smooth arch blending cleanly into both banks and peaking at 2.8m crown
        t = clamp(local_u / (span_len * 0.5), -1.0, 1.0)
        frac = 0.5 * (t + 1.0)
        bank_y = west_end_y * (1.0 - frac) + east_end_y * frac
        crown_lift = max(0.0, 2.80 - bank_y)
        return bank_y + crown_lift * (math.cos(t * math.pi * 0.5) ** 1.35)

    # Smooth solid collider deck ribbon (14 segments along the arch)
    segs = 14
    half_w = width * 0.5
    deck_thick = 0.42
    top_l: list[bmesh.types.BMVert] = []
    top_r: list[bmesh.types.BMVert] = []
    bot_l: list[bmesh.types.BMVert] = []
    bot_r: list[bmesh.types.BMVert] = []

    for i in range(segs + 1):
        u = -span_len * 0.5 + span_len * (i / segs)
        y_top = arch_y(u)
        y_bot = y_top - deck_thick
        top_l.append(bm_deck.verts.new(bridge_world(u, -half_w, y_top)))
        top_r.append(bm_deck.verts.new(bridge_world(u, half_w, y_top)))
        bot_l.append(bm_deck.verts.new(bridge_world(u, -half_w, y_bot)))
        bot_r.append(bm_deck.verts.new(bridge_world(u, half_w, y_bot)))

    for i in range(segs):
        # Top deck
        f = bm_deck.faces.new((top_l[i], top_r[i], top_r[i + 1], top_l[i + 1]))
        f.material_index = 0
        # Underside
        f = bm_deck.faces.new((bot_r[i], bot_l[i], bot_l[i + 1], bot_r[i + 1]))
        f.material_index = 1
        # Left & right side fascia beams
        f = bm_deck.faces.new((bot_l[i], top_l[i], top_l[i + 1], bot_l[i + 1]))
        f.material_index = 1
        f = bm_deck.faces.new((top_r[i], bot_r[i], bot_r[i + 1], top_r[i + 1]))
        f.material_index = 1

    # End caps
    bm_deck.faces.new((bot_l[0], bot_r[0], top_r[0], top_l[0])).material_index = 1
    bm_deck.faces.new((top_l[-1], top_r[-1], bot_r[-1], bot_l[-1])).material_index = 1

    # Decorative wooden posts, arched top handrails & glowing amber corner lanterns
    post_us = [-8.4, -4.2, 0.0, 4.2, 8.4]
    for side_sign in (-1.0, 1.0):
        v_rail = side_sign * (half_w + 0.15)
        rail_pts: list[Vector] = []
        rail_rads: list[float] = []
        for u in post_us:
            y_base = arch_y(u) - 0.35
            post_h = 1.95 if abs(u) > 7.5 else 1.55
            add_box_bm(
                bm_rails,
                bridge_world(u, v_rail, y_base + post_h * 0.5),
                (0.42, 0.42, post_h),
                rot_euler=(0.0, 0.0, -yaw),
                mat_idx=0,
            )
            rail_pts.append(bridge_world(u, v_rail, y_base + 1.45))
            rail_rads.append(0.16)
            # Glowing lantern orb on the 4 corner entrance posts!
            if abs(u) > 7.5:
                add_icosphere_bm(
                    bm_rails,
                    bridge_world(u, v_rail, y_base + post_h + 0.38),
                    (0.38, 0.38, 0.44),
                    subdivisions=1,
                    mat_idx=2,
                )
        add_tube_along_points(bm_rails, rail_pts, rail_rads, sides=6, mat_idx=1)

    finalize_bmesh(
        "Collider_Forest_Bridge",
        bm_deck,
        [mats["timber_plank"], mats["timber_dark"]],
        parent=root,
        smooth=False,
        recalc_normals=True,
    )
    finalize_bmesh(
        "Visual_Forest_BridgeRails",
        bm_rails,
        [mats["timber_dark"], mats["timber_plank"], mats["lantern_gold"]],
        parent=root,
        smooth=False,
        recalc_normals=True,
    )


# ---------------------------------------------------------------------------
# 5. Sunlit Mossy Stone Ruins Circle & Hidden Machine Pad Alcove
# ---------------------------------------------------------------------------


def build_ruins_circle(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm_ruins = bmesh.new()
    bm_decor = bmesh.new()

    base_y = terrain_height(RUINS_X, RUINS_Z)

    # Low stepped circular flagstone dais (hover-friendly 0.28m step)
    add_cylinder_bm(
        bm_ruins,
        to_blender(RUINS_X, base_y - 0.15, RUINS_Z),
        0.42,
        12.4,
        11.8,
        segments=20,
        mat_idx=0,
    )
    # Glowing inlaid rune circle on the sunlit stone floor
    rune_segs = 24
    r_in, r_out = 5.6, 6.2
    ring_in = [
        bm_decor.verts.new(
            to_blender(
                RUINS_X + r_in * math.cos(2.0 * math.pi * k / rune_segs),
                base_y + 0.30,
                RUINS_Z + r_in * math.sin(2.0 * math.pi * k / rune_segs),
            )
        )
        for k in range(rune_segs)
    ]
    ring_out = [
        bm_decor.verts.new(
            to_blender(
                RUINS_X + r_out * math.cos(2.0 * math.pi * k / rune_segs),
                base_y + 0.30,
                RUINS_Z + r_out * math.sin(2.0 * math.pi * k / rune_segs),
            )
        )
        for k in range(rune_segs)
    ]
    for k in range(rune_segs):
        kn = (k + 1) % rune_segs
        f = bm_decor.faces.new((ring_in[k], ring_in[kn], ring_out[kn], ring_out[k]))
        f.material_index = 0

    # 8 weathered stone pillars around r = 10.6m, leaving wide North & South entrances
    # Angles in degrees (glTF XZ: 0=+X east, 90=+Z south, 180=-X west, 270=-Z north)
    pillar_specs = [
        (-58.0, 6.2),
        (-22.0, 6.2),
        (16.0, 5.8),
        (52.0, 3.6),   # broken half pillar
        (128.0, 6.0),
        (164.0, 6.0),
        (202.0, 3.9),  # broken half pillar
        (238.0, 5.6),
    ]
    pillar_tops: list[tuple[float, float, float]] = []
    for deg, h in pillar_specs:
        ang = math.radians(deg)
        px = RUINS_X + 10.6 * math.cos(ang)
        pz = RUINS_Z + 10.6 * math.sin(ang)
        py = base_y + 0.25
        # Pedestal plinth
        add_box_bm(
            bm_ruins,
            to_blender(px, py + 0.45, pz),
            (2.2, 2.2, 0.9),
            rot_euler=(0.0, 0.0, -ang),
            mat_idx=1,
        )
        # Fluted octagonal column shaft
        add_cylinder_bm(
            bm_ruins,
            to_blender(px, py + 0.9, pz),
            h,
            0.88,
            0.78,
            segments=8,
            mat_idx=0,
        )
        # Mossy cap
        add_box_bm(
            bm_ruins,
            to_blender(px, py + 0.9 + h + 0.22, pz),
            (2.0, 2.0, 0.44),
            rot_euler=(0.0, 0.0, -ang),
            mat_idx=2,
        )
        pillar_tops.append((px, py + 0.9 + h + 0.44, pz))

    # 2 mossy stone lintel arches bridging intact pairs (NE pair & W pair)
    for i0, i1 in [(0, 1), (4, 5)]:
        p0 = pillar_tops[i0]
        p1 = pillar_tops[i1]
        mx = 0.5 * (p0[0] + p1[0])
        my = 0.5 * (p0[1] + p1[1]) + 0.55
        mz = 0.5 * (p0[2] + p1[2])
        span = math.hypot(p1[0] - p0[0], p1[2] - p0[2]) + 1.8
        ang_l = math.atan2(p1[2] - p0[2], p1[0] - p0[0])
        add_box_bm(
            bm_ruins,
            to_blender(mx, my, mz),
            (span, 1.7, 1.1),
            rot_euler=(0.0, 0.0, -ang_l),
            mat_idx=0,
        )
        # Soft moss cap atop lintel
        add_box_bm(
            bm_ruins,
            to_blender(mx, my + 0.62, mz),
            (span * 0.92, 1.85, 0.28),
            rot_euler=(0.0, 0.0, -ang_l),
            mat_idx=2,
        )

    # Hidden Machine Pad Alcove just west of the Ruins Circle at (-130, -56)
    alc_y = terrain_height(ALCOVE_X, ALCOVE_Z)
    # Recessed glowing golden star machine pedestal
    add_cylinder_bm(
        bm_ruins,
        to_blender(ALCOVE_X, alc_y - 0.1, ALCOVE_Z),
        0.38,
        3.6,
        3.2,
        segments=12,
        mat_idx=1,
    )
    add_cylinder_bm(
        bm_decor,
        to_blender(ALCOVE_X, alc_y + 0.28, ALCOVE_Z),
        0.14,
        2.6,
        2.4,
        segments=12,
        mat_idx=1,
    )
    # Framing mossy stone horseshoe arch around the hidden alcove (open toward E/SE!)
    for deg in (110.0, 155.0, 205.0, 250.0):
        ang = math.radians(deg)
        ax = ALCOVE_X + 4.8 * math.cos(ang)
        az = ALCOVE_Z + 4.8 * math.sin(ang)
        add_cylinder_bm(
            bm_ruins,
            to_blender(ax, alc_y, az),
            4.2,
            0.78,
            0.66,
            segments=7,
            mat_idx=0,
        )
        add_icosphere_bm(
            bm_ruins,
            to_blender(ax, alc_y + 4.35, az),
            (1.15, 1.15, 0.65),
            subdivisions=1,
            mat_idx=2,
        )
    # Overarching mossy stone lintel capping the hidden alcove back
    add_box_bm(
        bm_ruins,
        to_blender(ALCOVE_X - 4.2, alc_y + 4.5, ALCOVE_Z),
        (1.6, 5.2, 0.95),
        mat_idx=0,
    )

    bm_decor.normal_update()
    for f in bm_decor.faces:
        if f.normal.z < 0.0:
            f.normal_flip()

    finalize_bmesh(
        "Collider_Forest_Ruins",
        bm_ruins,
        [mats["stone_ruins"], mats["stone_dark"], mats["stone_moss"]],
        parent=root,
        smooth=False,
        recalc_normals=True,
    )
    finalize_bmesh(
        "Visual_Forest_RuinsDecor",
        bm_decor,
        [mats["rune_cyan"], mats["machine_pad_gold"]],
        parent=root,
        smooth=False,
    )


# ---------------------------------------------------------------------------
# 6. Elevated Canopy Vine/Log Grind Rail (`Rail_Forest_CanopyVine`)
# ---------------------------------------------------------------------------


def build_canopy_rail(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    bm = bmesh.new()
    sampled = sample_spline_3d(CANOPY_RAIL_POINTS, subdivs=7)
    pts_b = [to_blender(x, y, z) for (x, y, z) in sampled]

    # Core polished ancient log rail
    add_tube_along_points(
        bm, pts_b, [0.44] * len(pts_b), sides=10, mat_idx=0, cap_start=True, cap_end=True
    )

    # Helical glowing canopy vine wrapped smoothly along the log rail!
    vine_pts: list[Vector] = []
    n = len(pts_b)
    up_ref = Vector((0.0, 0.0, 1.0))
    for i, p in enumerate(pts_b):
        if i == 0:
            t_vec = (pts_b[1] - pts_b[0]).normalized()
        elif i == n - 1:
            t_vec = (pts_b[-1] - pts_b[-2]).normalized()
        else:
            t_vec = (pts_b[i + 1] - pts_b[i - 1]).normalized()
        side = t_vec.cross(up_ref).normalized()
        norm = side.cross(t_vec).normalized()
        phase = i * 0.72
        offset = (side * math.cos(phase) + norm * math.sin(phase)) * 0.50
        vine_pts.append(p + offset)
    add_tube_along_points(
        bm, vine_pts, [0.14] * len(vine_pts), sides=6, mat_idx=1, cap_start=True, cap_end=True
    )

    # Grounded wooden branch-cradle support stilts at key sample points
    support_indices = [1, len(sampled) // 4, len(sampled) // 2, (3 * len(sampled)) // 4, len(sampled) - 2]
    for si in support_indices:
        rx, ry, rz = sampled[si]
        gy = terrain_height(rx, rz)
        post_h = max(1.0, (ry - 0.35) - (gy - 0.6))
        add_cylinder_bm(
            bm,
            to_blender(rx, gy - 0.6, rz),
            post_h,
            0.62,
            0.38,
            segments=7,
            mat_idx=2,
        )
        # Glowing lantern ring collar near top of each stilt
        add_cylinder_bm(
            bm,
            to_blender(rx, ry - 0.9, rz),
            0.36,
            0.56,
            0.56,
            segments=8,
            mat_idx=1,
        )

    finalize_bmesh(
        "Rail_Forest_CanopyVine",
        bm,
        [mats["timber_plank"], mats["vine_glow"], mats["bark_ancient"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )


# ---------------------------------------------------------------------------
# 7. Wooden Log Launch Ramps & Forest Boost Pads
# ---------------------------------------------------------------------------


def build_ramps_and_boost_pads(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # 2 Wooden Log Launch Ramps
    ramp_defs = [
        {
            "id": "Ramp_Forest_EastLog",
            "x": -78.5,
            "z": -148.5,
            "target": (-88.0, -143.0),
            "size": [8.5, 2.6, 12.0],
            "launch_velocity": 21.5,
        },
        {
            "id": "Ramp_Forest_CrossroadsLog",
            "x": -122.0,
            "z": -88.0,
            "target": (-145.0, -130.0),
            "size": [9.0, 2.4, 12.0],
            "launch_velocity": 20.5,
        },
    ]

    ramp_manifest: list[dict[str, Any]] = []
    for rdef in ramp_defs:
        rx, rz = rdef["x"], rdef["z"]
        gy = terrain_height(rx, rz)
        sx, sy, sz = rdef["size"]
        py = gy + sy * 0.5
        dx = rdef["target"][0] - rx
        dz = rdef["target"][1] - rz
        yaw = yaw_from_xz(dx, dz)

        # Build ramp centered at local origin (low at +Z glTF / -Y Blender, high at -Z glTF / +Y Blender)
        bm = bmesh.new()
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5

        # Local Blender coords: X=width, Y=+hz (high launch lip) / -hz (low entry), Z=height
        v_fl_b = bm.verts.new(Vector((-hx, -hz, -hy)))
        v_fr_b = bm.verts.new(Vector((hx, -hz, -hy)))
        v_bl_b = bm.verts.new(Vector((-hx, hz, -hy)))
        v_br_b = bm.verts.new(Vector((hx, hz, -hy)))
        v_bl_t = bm.verts.new(Vector((-hx, hz, hy)))
        v_br_t = bm.verts.new(Vector((hx, hz, hy)))
        # Low entry toe lip (0.18m high so it sits cleanly above ground)
        v_fl_t = bm.verts.new(Vector((-hx, -hz, -hy + 0.18)))
        v_fr_t = bm.verts.new(Vector((hx, -hz, -hy + 0.18)))

        # Sloped launch surface (mat 0: timber plank)
        bm.faces.new((v_fl_t, v_fr_t, v_br_t, v_bl_t)).material_index = 0
        # Back vertical wall (mat 1: bark)
        bm.faces.new((v_br_b, v_bl_b, v_bl_t, v_br_t)).material_index = 1
        # Front toe (mat 1)
        bm.faces.new((v_fl_b, v_fr_b, v_fr_t, v_fl_t)).material_index = 1
        # Left & right triangular-trapezoid walls (mat 1)
        bm.faces.new((v_bl_b, v_fl_b, v_fl_t, v_bl_t)).material_index = 1
        bm.faces.new((v_fr_b, v_br_b, v_br_t, v_fr_t)).material_index = 1
        # Bottom face
        bm.faces.new((v_bl_b, v_br_b, v_fr_b, v_fl_b)).material_index = 1

        # Side log rails flanking the ramp
        for side_s in (-1.0, 1.0):
            pts_rail = [
                Vector((side_s * (hx - 0.35), -hz, -hy + 0.35)),
                Vector((side_s * (hx - 0.35), hz, hy + 0.28)),
            ]
            add_tube_along_points(bm, pts_rail, [0.42, 0.42], sides=7, mat_idx=1)

        # Glowing amber launch chevron bars embedded on slope
        slope_angle = math.atan2(sy - 0.18, sz)
        for frac in (0.35, 0.72):
            ly = -hz + sz * frac
            lz = (-hy + 0.18) + (sy - 0.18) * frac + 0.08
            add_box_bm(
                bm,
                Vector((0.0, ly, lz)),
                (sx * 0.68, 0.85, 0.12),
                rot_euler=(slope_angle, 0.0, 0.0),
                mat_idx=2,
            )

        finalize_bmesh(
            rdef["id"],
            bm,
            [mats["timber_plank"], mats["bark_ancient"], mats["ramp_stripe"]],
            parent=root,
            location=to_blender(rx, py, rz),
            rotation_z=yaw,
            smooth=False,
            recalc_normals=True,
        )

        ramp_manifest.append(
            {
                "id": rdef["id"],
                "position": [round(rx, 2), round(py, 2), round(rz, 2)],
                "size": rdef["size"],
                "yaw_deg": round(math.degrees(yaw), 1),
                "launch_velocity": rdef["launch_velocity"],
            }
        )

    # 4 Forest Boost Pads
    pad_defs = [
        {
            "id": "BoostPad_Forest_SEEntry",
            "x": -84.0,
            "z": -71.5,
            "target": (-118.0, -104.0),
            "size": [6.5, 0.22, 8.5],
            "impulse": 24.0,
        },
        {
            "id": "BoostPad_Forest_EastTrail",
            "x": -68.0,
            "z": -109.2,
            "target": (-98.0, -106.0),
            "size": [6.5, 0.22, 8.5],
            "impulse": 24.0,
        },
        {
            "id": "BoostPad_Forest_TreeTunnel",
            "x": -133.0,
            "z": -118.0,
            "target": (-145.0, -130.0),
            "size": [6.5, 0.22, 8.5],
            "impulse": 26.0,
        },
        {
            "id": "BoostPad_Forest_GladeExit",
            "x": -158.0,
            "z": -100.0,
            "target": (-118.0, -104.0),
            "size": [6.0, 0.22, 8.0],
            "impulse": 23.0,
        },
    ]

    pad_manifest: list[dict[str, Any]] = []
    for pdef in pad_defs:
        px, pz = pdef["x"], pdef["z"]
        gy = terrain_height(px, pz)
        sx, sy, sz = pdef["size"]
        py = gy + 0.14
        dx = pdef["target"][0] - px
        dz = pdef["target"][1] - pz
        yaw = yaw_from_xz(dx, dz)

        bm = bmesh.new()
        # Base frame
        add_box_bm(bm, Vector((0.0, 0.0, 0.0)), (sx, sz, sy), mat_idx=0)
        # Side neon rails
        for side_s in (-1.0, 1.0):
            add_box_bm(
                bm,
                Vector((side_s * (sx * 0.45), 0.0, sy * 0.55)),
                (0.45, sz * 0.94, 0.14),
                mat_idx=2,
            )
        # 3 Glowing forward chevrons (pointing toward local +Y Blender = -Z glTF)
        for cy in (-sz * 0.28, 0.0, sz * 0.28):
            for wing in (-1.0, 1.0):
                add_box_bm(
                    bm,
                    Vector((wing * sx * 0.16, cy, sy * 0.62)),
                    (sx * 0.34, 0.72, 0.10),
                    rot_euler=(0.0, 0.0, -wing * 0.42),
                    mat_idx=1,
                )

        finalize_bmesh(
            pdef["id"],
            bm,
            [mats["boost_base"], mats["boost_glow"], mats["boost_cyan"]],
            parent=root,
            location=to_blender(px, py, pz),
            rotation_z=yaw,
            smooth=False,
            recalc_normals=True,
        )

        pad_manifest.append(
            {
                "id": pdef["id"],
                "position": [round(px, 2), round(py, 2), round(pz, 2)],
                "size": pdef["size"],
                "yaw_deg": round(math.degrees(yaw), 1),
                "impulse": pdef["impulse"],
            }
        )

    return pad_manifest, ramp_manifest


# ---------------------------------------------------------------------------
# 8. Stylized Pine & Round-Canopy Trees, Giant Toadstools, Boulders & Updrafts
# ---------------------------------------------------------------------------


def is_tree_spot_clear(x: float, z: float) -> bool:
    """Keep trees completely clear of trails, stream, bridge, landmarks & ramps."""
    r_c = math.hypot(x - BIOME_CX, z - BIOME_CZ)
    if r_c > 71.0:
        return False
    # Clear of Great Tree footprint & root tunnels
    if math.hypot(x - GREAT_TREE_X, z - GREAT_TREE_Z) < 23.5:
        return False
    # Clear of Ruins Circle & hidden alcove
    if math.hypot(x - RUINS_X, z - RUINS_Z) < 15.5:
        return False
    if math.hypot(x - ALCOVE_X, z - ALCOVE_Z) < 8.5:
        return False
    # Clear of secret glade centers (ring them on the outside!)
    if math.hypot(x - WEST_GLADE_X, z - WEST_GLADE_Z) < 9.5:
        return False
    if math.hypot(x - NORTH_GLADE_X, z - NORTH_GLADE_Z) < 8.5:
        return False
    # Clear of Footbridge & stream
    if math.hypot(x - BRIDGE_X, z - BRIDGE_Z) < 12.0:
        return False
    if dist_to_polyline_2d(x, z, STREAM_SAMPLES) < 6.2:
        return False
    if math.hypot(x - (-75.0), z - (-85.0)) < 8.8:
        return False
    # Clear of dirt trails
    if min_trail_dist(x, z) < 3.4:
        return False
    # Clear of launch ramps & hilltop targets
    for ex, ez, er in [
        (-78.5, -148.5, 10.5),
        (-122.0, -88.0, 9.5),
        (-84.0, -148.0, 8.0),
        (-166.0, -78.0, 7.5),
        (-146.0, -84.0, 6.5),
    ]:
        if math.hypot(x - ex, z - ez) < er:
            return False
    return True


def build_trees_and_props(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    rng = random.Random(20261202)
    bm_trunks = bmesh.new()
    bm_foliage = bmesh.new()
    bm_props = bmesh.new()

    # Curated + procedurally scattered stylized forest clusters
    candidate_spots: list[tuple[float, float, str, float]] = [
        # Framing the SE City entrance & East Fern Ridge
        (-66.0, -78.0, "pine", 1.15),
        (-62.0, -88.0, "round", 1.05),
        (-74.0, -98.0, "pine", 0.95),
        (-88.0, -56.0, "round", 1.12),
        (-96.0, -64.0, "pine", 1.00),
        # Framing East Volcano entrance
        (-62.0, -124.0, "pine", 1.18),
        (-58.0, -96.0, "round", 1.08),
        # Framing NE Overlook Hill
        (-74.0, -152.0, "pine", 1.25),
        (-88.0, -162.0, "pine", 1.15),
        (-104.0, -148.0, "round", 1.05),
        (-70.0, -140.0, "round", 0.95),
        # Framing North Hollow Glade & NW Moss Crest
        (-116.0, -168.0, "pine", 1.18),
        (-146.0, -172.0, "pine", 1.22),
        (-164.0, -158.0, "pine", 1.25),
        (-174.0, -144.0, "round", 1.15),
        (-180.0, -132.0, "pine", 1.10),
        (-172.0, -124.0, "round", 1.00),
        # Framing West Mushroom Glade & SW Mossy Knoll
        (-184.0, -110.0, "round", 1.18),
        (-182.0, -94.0, "pine", 1.12),
        (-174.0, -68.0, "pine", 1.15),
        (-156.0, -68.0, "round", 1.10),
        (-146.0, -76.0, "round", 0.98),
        (-142.0, -56.0, "pine", 1.08),
        # Framing South Western entrance & Ruins backdrop
        (-136.0, -44.0, "round", 1.05),
        (-102.0, -44.0, "pine", 1.06),
        (-108.0, -118.0, "round", 0.96),
        (-114.0, -138.0, "pine", 1.12),
        (-124.0, -146.0, "round", 1.02),
    ]

    placed: list[tuple[float, float]] = []
    for tx, tz, kind, scale in candidate_spots:
        if not is_tree_spot_clear(tx, tz):
            continue
        if any(math.hypot(tx - ox, tz - oz) < 7.2 for ox, oz in placed):
            continue
        placed.append((tx, tz))
        gy = terrain_height(tx, tz)

        if kind == "pine":
            # Clustered Kirby-style layered pine tree
            trunk_h = 3.2 * scale
            base_z = max(0.02, gy - 0.35)
            add_cylinder_bm(
                bm_trunks,
                to_blender(tx, base_z, tz),
                (gy + trunk_h) - base_z,
                0.72 * scale,
                0.45 * scale,
                segments=6,
                mat_idx=0,
            )
            # 3 stacked stylized cones
            for tier, (y_off, r_bot, h_cone, m_idx) in enumerate(
                [
                    (2.4, 3.5, 4.4, 0),
                    (5.2, 2.8, 3.8, 1),
                    (7.8, 1.9, 3.1, 2),
                ]
            ):
                add_cylinder_bm(
                    bm_foliage,
                    to_blender(tx, gy + y_off * scale, tz),
                    h_cone * scale,
                    r_bot * scale,
                    0.18 * scale,
                    segments=8,
                    rot_euler=(0.0, 0.0, tier * 0.45 + rng.uniform(-0.2, 0.2)),
                    mat_idx=m_idx,
                )
        else:
            # Whimsical round-canopy tree with plump overlapping foliage puffs
            trunk_h = 4.6 * scale
            lean_x = rng.uniform(-0.08, 0.08)
            lean_y = rng.uniform(-0.08, 0.08)
            base_z = max(0.02, gy - 0.35)
            add_cylinder_bm(
                bm_trunks,
                to_blender(tx, base_z, tz),
                (gy + trunk_h) - base_z,
                0.78 * scale,
                0.48 * scale,
                segments=7,
                rot_euler=(lean_x, lean_y, 0.0),
                mat_idx=0,
            )
            crown_y = gy + (trunk_h + 1.4 * scale)
            # Main crown sphere + 2 plump side lobes
            is_blossom = rng.random() < 0.18
            main_mat = 3 if is_blossom else 1
            accent_mat = 2 if not is_blossom else 3
            add_icosphere_bm(
                bm_foliage,
                to_blender(tx, crown_y, tz),
                (3.1 * scale, 3.0 * scale, 2.5 * scale),
                subdivisions=1,
                rot_z=rng.uniform(0.0, 6.28),
                mat_idx=main_mat,
            )
            for li in range(2):
                ang = rng.uniform(0.0, 6.28) + li * 2.8
                add_icosphere_bm(
                    bm_foliage,
                    to_blender(
                        tx + 1.8 * scale * math.cos(ang),
                        crown_y - 0.5 * scale,
                        tz + 1.8 * scale * math.sin(ang),
                    ),
                    (2.2 * scale, 2.1 * scale, 1.8 * scale),
                    subdivisions=1,
                    mat_idx=accent_mat,
                )

    # Whimsical Giant Red-and-Cream Toadstool Mushrooms (around glades, Great Tree & alcove!)
    mushroom_spots = [
        (-164.0, -112.0, 1.35),
        (-176.5, -110.5, 1.15),
        (-175.0, -96.0, 0.95),
        (-136.0, -172.0, 1.20),
        (-125.0, -171.0, 0.90),
        (-155.0, -124.0, 1.10),
        (-135.0, -138.0, 1.05),
        (-134.5, -52.5, 1.15),
        (-126.5, -51.0, 0.85),
        (-92.0, -101.0, 0.90),
    ]
    for mx, mz, ms in mushroom_spots:
        gy = terrain_height(mx, mz)
        # Plump cream stem
        add_cylinder_bm(
            bm_props,
            to_blender(mx, gy - 0.2, mz),
            1.65 * ms,
            0.52 * ms,
            0.38 * ms,
            segments=7,
            mat_idx=1,
        )
        # Domed red toadstool cap
        add_icosphere_bm(
            bm_props,
            to_blender(mx, gy + 1.55 * ms, mz),
            (1.55 * ms, 1.55 * ms, 0.92 * ms),
            subdivisions=1,
            mat_idx=0,
        )
        # 3 cute cream spots perched on the cap
        for si in range(3):
            ang = si * 2.09 + mx * 0.3
            add_icosphere_bm(
                bm_props,
                to_blender(
                    mx + 0.85 * ms * math.cos(ang),
                    gy + 2.02 * ms,
                    mz + 0.85 * ms * math.sin(ang),
                ),
                (0.28 * ms, 0.28 * ms, 0.20 * ms),
                subdivisions=1,
                mat_idx=1,
            )

    # Stylized Mossy River & Forest Boulders
    boulder_spots = [
        (-92.0, -148.0, 1.8),
        (-101.5, -142.0, 1.5),
        (-92.5, -118.0, 1.6),
        (-81.0, -82.0, 2.0),
        (-70.5, -90.5, 1.7),
        (-103.5, -72.0, 1.5),
        (-154.0, -152.0, 2.1),
        (-160.0, -86.0, 1.7),
    ]
    for bx, bz, bs in boulder_spots:
        gy = terrain_height(bx, bz)
        add_icosphere_bm(
            bm_trunks,
            to_blender(bx, gy + 0.35 * bs, bz),
            (bs * 1.15, bs * 0.92, bs * 0.72),
            subdivisions=1,
            rot_z=bx * 0.2,
            mat_idx=1,
        )
        add_icosphere_bm(
            bm_props,
            to_blender(bx, gy + 0.72 * bs, bz),
            (bs * 0.88, bs * 0.74, bs * 0.36),
            subdivisions=1,
            rot_z=bx * 0.2,
            mat_idx=2,
        )

    finalize_bmesh(
        "Collider_Forest_TreeTrunks",
        bm_trunks,
        [mats["bark_warm"], mats["stone_dark"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )
    finalize_bmesh(
        "Visual_Forest_TreesFoliage",
        bm_foliage,
        [
            mats["leaf_pine"],
            mats["leaf_emerald"],
            mats["leaf_sunlit"],
            mats["leaf_blossom"],
        ],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )
    finalize_bmesh(
        "Visual_Forest_MushroomsAndProps",
        bm_props,
        [mats["mushroom_red"], mats["mushroom_cream"], mats["stone_moss"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )


# ---------------------------------------------------------------------------
# 9. Updraft Visuals & PatchSpawn Anchor Nodes (`PatchSpawn_Forest_*`)
# ---------------------------------------------------------------------------


def build_updrafts_and_patch_nodes(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    updrafts = [
        {
            "id": "Updraft_Forest_GreatTreeHollow",
            "position": [GREAT_TREE_X, GREAT_TREE_BASE_Y, GREAT_TREE_Z],
            "radius": 5.2,
            "height": 26.0,
            "lift_velocity": 22.0,
        },
        {
            "id": "Updraft_Forest_KnollBreeze",
            "position": [-146.0, round(terrain_height(-146.0, -84.0), 2), -84.0],
            "radius": 4.6,
            "height": 16.0,
            "lift_velocity": 19.0,
        },
    ]

    bm_up = bmesh.new()
    for ud in updrafts:
        ux, uy, uz = ud["position"]
        ur = ud["radius"] * 0.68
        # 2 floating glowing emerald wind rings marking the updraft column
        for ring_h, rad_mul in [(0.45, 1.0), (2.4, 0.84)]:
            segs = 16
            ring_pts = [
                to_blender(
                    ux + ur * rad_mul * math.cos(2.0 * math.pi * k / segs),
                    uy + ring_h,
                    uz + ur * rad_mul * math.sin(2.0 * math.pi * k / segs),
                )
                for k in range(segs + 1)
            ]
            add_tube_along_points(
                bm_up,
                ring_pts,
                [0.14] * len(ring_pts),
                sides=5,
                mat_idx=0,
                cap_start=False,
                cap_end=False,
            )

    finalize_bmesh(
        "Visual_Forest_UpdraftRings",
        bm_up,
        [mats["updraft_ring"]],
        parent=root,
        smooth=True,
        recalc_normals=True,
    )

    # Item spawns: patch, box, ability, machine_pad
    # (id, x, y, z, label, is_aerial)
    patch_coords: list[tuple[str, float, float, float, str, bool]] = [
        ("PatchSpawn_Forest_01", RUINS_X, terrain_height(RUINS_X, RUINS_Z) + 1.45, RUINS_Z, "Ruins Circle Center", False),
        ("PatchSpawn_Forest_02", -105.0, terrain_height(-105.0, -58.0) + 1.45, -58.0, "Ruins East Plinth", False),
        ("PatchSpawn_Forest_03", -124.0, 17.6, -118.0, "Canopy Vine Rail Apex", True),
        ("PatchSpawn_Forest_04", GREAT_TREE_X, 23.5, GREAT_TREE_Z, "Great Tree Canopy Perch", True),
        ("PatchSpawn_Forest_05", -84.0, terrain_height(-84.0, -148.0) + 1.2, -148.0, "NE Overlook Hilltop", False),
        ("PatchSpawn_Forest_06", -166.0, terrain_height(-166.0, -78.0) + 1.2, -78.0, "SW Mossy Knoll", False),
        ("PatchSpawn_Forest_07", -104.5, terrain_height(-104.5, -153.5) + 1.2, -153.5, "Turquoise Spring Bank", False),
        ("PatchSpawn_Forest_08", -168.0, terrain_height(-168.0, -146.0) + 1.2, -146.0, "NW Moss Crest", False),
    ]

    item_spawns: list[dict[str, Any]] = []

    # Create named `PatchSpawn_Forest_*` nodes in the glTF hierarchy
    for pid, px, py, pz, label, is_aerial in patch_coords:
        bm_p = bmesh.new()
        if is_aerial:
            # Floating glowing halo ring just below aerial patches
            segs = 12
            ring_pts = [
                Vector((0.95 * math.cos(2.0 * math.pi * k / segs), 0.95 * math.sin(2.0 * math.pi * k / segs), -0.45))
                for k in range(segs + 1)
            ]
            add_tube_along_points(
                bm_p, ring_pts, [0.10] * len(ring_pts), sides=5, mat_idx=0, cap_start=False, cap_end=False
            )
        else:
            # Ground-level glowing rune marker seated directly on terrain/dais
            local_ground_z = (terrain_height(px, pz) + 0.08) - py
            if math.hypot(px - RUINS_X, pz - RUINS_Z) < 11.5:
                local_ground_z = (terrain_height(RUINS_X, RUINS_Z) + 0.28) - py
            add_cylinder_bm(
                bm_p,
                Vector((0.0, 0.0, local_ground_z)),
                0.12,
                0.85,
                0.72,
                segments=8,
                mat_idx=0,
            )
        finalize_bmesh(
            pid,
            bm_p,
            [mats["rune_cyan"]],
            parent=root,
            location=to_blender(px, py, pz),
            smooth=is_aerial,
            recalc_normals=True,
        )
        item_spawns.append(
            {
                "id": pid,
                "position": [round(px, 2), round(py, 2), round(pz, 2)],
                "category": "patch",
                "label": label,
            }
        )

    # Boxes in secret glades, bridge crown & behind Great Tree
    box_coords: list[tuple[float, float, float, str]] = [
        (WEST_GLADE_X, terrain_height(WEST_GLADE_X, WEST_GLADE_Z) + 1.0, WEST_GLADE_Z, "West Mushroom Glade Center"),
        (-175.5, terrain_height(-175.5, -101.0) + 1.0, -101.0, "West Mushroom Glade North"),
        (-168.0, terrain_height(-168.0, -112.0) + 1.0, -112.0, "West Mushroom Glade South"),
        (NORTH_GLADE_X, terrain_height(NORTH_GLADE_X, NORTH_GLADE_Z) + 1.0, NORTH_GLADE_Z, "North Hollow Glade Center"),
        (-138.0, terrain_height(-138.0, -163.0) + 1.0, -163.0, "North Hollow Glade West"),
        (-126.0, terrain_height(-126.0, -168.0) + 1.0, -168.0, "North Hollow Glade East"),
        (BRIDGE_X, 2.75 + 1.0, BRIDGE_Z, "Wooden Footbridge Crown"),
        (-156.0, terrain_height(-156.0, -142.0) + 1.0, -142.0, "Great Tree NW Trail"),
    ]
    for bx, by, bz, label in box_coords:
        item_spawns.append(
            {
                "position": [round(bx, 2), round(by, 2), round(bz, 2)],
                "category": "box",
                "label": label,
            }
        )

    # Copy abilities
    ability_coords: list[tuple[float, float, float, str]] = [
        (-118.0, terrain_height(-118.0, -104.0) + 1.2, -104.0, "Forest Crossroads"),
        (-154.0, terrain_height(-154.0, -139.0) + 1.2, -139.0, "Great Tree NW Archway"),
        (-130.0, terrain_height(-130.0, -158.0) + 1.2, -158.0, "North Glade Entry"),
        (-116.0, terrain_height(-116.0, -48.0) + 1.2, -48.0, "Ruins South Gate"),
    ]
    for ax, ay, az, label in ability_coords:
        item_spawns.append(
            {
                "position": [round(ax, 2), round(ay, 2), round(az, 2)],
                "category": "ability",
                "label": label,
            }
        )

    # Hidden machine_pad in the mossy stone Ruins alcove
    item_spawns.append(
        {
            "position": [
                round(ALCOVE_X, 2),
                round(terrain_height(ALCOVE_X, ALCOVE_Z) + 0.55, 2),
                round(ALCOVE_Z, 2),
            ],
            "category": "machine_pad",
            "label": "Hidden Mossy Ruins Alcove",
        }
    )

    return updrafts, item_spawns


# ---------------------------------------------------------------------------
# Main Build, Export & Manifest Generation
# ---------------------------------------------------------------------------


def build_forest_biome() -> dict[str, Any]:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("Biome_Forest_Root", None)
    bpy.context.scene.collection.objects.link(root)

    build_terrain(root, mats)
    build_trails_and_stream(root, mats)
    build_great_tree(root, mats)
    build_wooden_footbridge(root, mats)
    build_ruins_circle(root, mats)
    build_canopy_rail(root, mats)
    boost_pads, ramps = build_ramps_and_boost_pads(root, mats)
    build_trees_and_props(root, mats)
    updrafts, item_spawns = build_updrafts_and_patch_nodes(root, mats)

    landmarks = [
        {
            "id": "great_ancient_tree",
            "name": "Great Ancient Tree",
            "position": [GREAT_TREE_X, GREAT_TREE_BASE_Y, GREAT_TREE_Z],
            "radius": 22.0,
            "height": 37.5,
            "description": "Towering ancient emerald tree with four wide hover-through root tunnels, glowing golden lantern orbs, and an interior updraft chimney.",
        },
        {
            "id": "wooden_footbridge",
            "name": "Whisperwood Footbridge",
            "position": [BRIDGE_X, 2.75, BRIDGE_Z],
            "radius": 10.0,
            "description": "Arched timber footbridge with glowing corner lanterns spanning the winding turquoise woodland stream.",
        },
        {
            "id": "mossy_ruins_circle",
            "name": "Sunlit Mossy Stone Ruins",
            "position": [RUINS_X, round(terrain_height(RUINS_X, RUINS_Z), 2), RUINS_Z],
            "radius": 13.0,
            "description": "Ancient mossy stone pillar ring with glowing ground runes, rare stat patches, and a hidden western machine pad alcove.",
        },
        {
            "id": "hidden_ruins_alcove",
            "name": "Hidden Ruins Machine Alcove",
            "position": [ALCOVE_X, round(terrain_height(ALCOVE_X, ALCOVE_Z), 2), ALCOVE_Z],
            "radius": 5.5,
            "description": "Mossy stone archway tucked west of the Ruins Circle housing a hidden machine swap pad.",
        },
        {
            "id": "west_mushroom_glade",
            "name": "West Mushroom Box Glade",
            "position": [WEST_GLADE_X, round(terrain_height(WEST_GLADE_X, WEST_GLADE_Z), 2), WEST_GLADE_Z],
            "radius": 11.0,
            "description": "Secret clearing ringed by giant toadstools and round-canopy trees packed with treasure boxes.",
        },
        {
            "id": "north_hollow_glade",
            "name": "North Hollow Box Glade",
            "position": [NORTH_GLADE_X, round(terrain_height(NORTH_GLADE_X, NORTH_GLADE_Z), 2), NORTH_GLADE_Z],
            "radius": 9.5,
            "description": "Secluded woodland hollow behind the Great Ancient Tree stocked with item boxes.",
        },
        {
            "id": "canopy_vine_rail",
            "name": "Canopy Vine Grind Rail",
            "position": [-124.0, 16.4, -118.0],
            "radius": 48.0,
            "description": "Elevated glowing vine-wrapped log grind rail sweeping between the NE Overlook and SW Mossy Knoll.",
        },
    ]

    manifest = {
        "biome_id": "forest",
        "name": "Whisperwood Forest",
        "quadrant": "NW",
        "model": "models/biomes/forest_district.glb",
        "center": [BIOME_CX, 0.0, BIOME_CZ],
        "radius": BIOME_RADIUS,
        "terrain_elevation_range": [0.0, 14.0],
        "max_landmark_height": 38.0,
        "connectors": {
            "se_city": [-68.5, 0.0, -60.0],
            "e_volcano": [-47.0, 0.0, -110.0],
            "s_western": [-125.0, 0.0, -34.5],
        },
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": [
            {
                "id": "Rail_Forest_CanopyVine",
                "points": [[round(x, 2), round(y, 2), round(z, 2)] for (x, y, z) in CANOPY_RAIL_POINTS],
            }
        ],
        "item_spawns": item_spawns,
        "updrafts": updrafts,
        "landmarks": landmarks,
    }
    return manifest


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
    manifest = build_forest_biome()
    export_glb(GLB_OUTPUT)

    MANIFEST_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_OUTPUT.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    total_tris = 0
    for obj in bpy.data.objects:
        if obj.type == "MESH":
            mesh = obj.data
            mesh.calc_loop_triangles()
            total_tris += len(mesh.loop_triangles)

    glb_size = GLB_OUTPUT.stat().st_size
    print(
        f"Whisperwood Forest exported: {glb_size} bytes ({glb_size / 1024:.1f} KB), "
        f"{total_tris} triangles, {len(bpy.data.objects)} objects."
    )


if __name__ == "__main__":
    main()
