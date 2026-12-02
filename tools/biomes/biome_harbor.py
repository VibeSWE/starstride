"""Generate the Starstride Sunport Coastal Harbor & Beach biome.

Run with Blender 5.2+:
    blender --background --python tools/biomes/biome_harbor.py

Exports:
    assets/models/biomes/harbor_district.glb
    tools/biomes/harbor_district.json

Grand Island Shared Coordinate Contract:
    - 520m diameter island (playable radius 260m), glTF +Y up, 1 unit = 1m.
    - Sunport Coastal Harbor & Beach (`harbor`) occupies the SE quadrant:
      center = (+125, 0, +115), radius = 80m.
    - Sloping golden sandy beach (y = 0..4m), sweeping timber boardwalk,
      colorful 3-tier stacked shipping container rooftop stunt path,
      3 sturdy wooden shipping piers over sparkling turquoise cove water,
      moored tilted cargo tugboat jump ramp, harbor crane arches,
      seaside palm trees & bright striped beach umbrellas, and a 32m
      red-and-white striped Coastal Lighthouse at (+165, 0, +145) with
      glowing lantern dome and exterior spiral jump/ramp terrace.
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Vector

# ---------------------------------------------------------------------------
# Paths & Shared Coordinate Constants (glTF +Y up)
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GLB_OUTPUT_PATH = REPO_ROOT / "assets" / "models" / "biomes" / "harbor_district.glb"
MANIFEST_OUTPUT_PATH = REPO_ROOT / "tools" / "biomes" / "harbor_district.json"

HARBOR_CX = 125.0
HARBOR_CZ = 115.0
HARBOR_RADIUS = 80.0

LIGHTHOUSE_X = 165.0
LIGHTHOUSE_Z = 145.0
LIGHTHOUSE_HEIGHT = 32.0

INV_SQRT2 = 1.0 / math.sqrt(2.0)

# Local harbor basis:
#   u = along shoreline toward NE (+X, -Z) / sqrt(2)
#   v = seaward toward SE (+X, +Z) / sqrt(2)


def uv_to_xz(u: float, v: float) -> tuple[float, float]:
    """Convert local shoreline coordinates (u along NE, v seaward SE) to glTF (x, z)."""
    return (
        HARBOR_CX + (u + v) * INV_SQRT2,
        HARBOR_CZ + (v - u) * INV_SQRT2,
    )


def xz_to_uv(x: float, z: float) -> tuple[float, float]:
    """Convert glTF (x, z) to local shoreline coordinates (u along NE, v seaward SE)."""
    dx = x - HARBOR_CX
    dz = z - HARBOR_CZ
    return (
        (dx - dz) * INV_SQRT2,
        (dx + dz) * INV_SQRT2,
    )


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF (+Y up) coordinates to Blender (+Z up) coordinates for export_yup=True."""
    return Vector((x, -z, y))


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge0 == edge1:
        return 0.0
    t = clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def shore_v(u: float) -> float:
    """Crescent shoreline curve v(u): concave cove hugging the boardwalk & piers."""
    return -1.5 + 0.0065 * u * u


def beach_height(x: float, z: float) -> float:
    """Continuous heightfield (glTF Y) for the golden sandy beach and cove seabed.

    - Feathers cleanly to y = 0.0 at r = 78m so inland connections toward
      City (NW), Volcano (N), and Western (W) are seamless.
    - Golden sandy beach slopes smoothly y = 0.0..3.7m inland of the boardwalk.
    - Flattened harbor yard terrace around y = 2.2m for shipping containers.
    - Gentle seabed slope down to y = -0.35m under the turquoise cove water,
      rising into the rocky Lighthouse headland at (+165, +145).
    """
    r = math.hypot(x - HARBOR_CX, z - HARBOR_CZ)
    edge_fade = smoothstep(78.5, 58.0, r)

    u, v = xz_to_uv(x, z)
    vs = shore_v(u)
    dv = v - vs  # negative = inland beach, positive = seaward cove

    # Base inland beach elevation (rises from 0.15m at surf line to 3.6m on dunes)
    inland_rise = smoothstep(2.0, -14.0, dv) * 2.25
    dune_swell = (
        smoothstep(-10.0, -34.0, dv)
        * (1.25 + 0.35 * math.sin(u * 0.09) + 0.22 * math.cos((u - 12.0) * 0.14))
    )
    seabed_dip = -0.40 * smoothstep(-1.0, 10.0, dv)

    h = (inland_rise + dune_swell + seabed_dip) * edge_fade

    # Flatten the Container Stunt Yard backing apron to y = 2.12m (cleanly below boardwalk 2.20m)
    yard_u = smoothstep(38.0, 26.0, abs(u - 2.0))
    yard_v = smoothstep(-28.0, -19.0, dv) * smoothstep(-8.5, -12.0, dv)
    yard_blend = yard_u * yard_v * edge_fade
    h = h * (1.0 - yard_blend) + 2.12 * yard_blend

    # Lighthouse rocky headland at (+165, +145) (kept 0.25m below stone quay y=2.60 to prevent z-fighting)
    d_lh = math.hypot(x - LIGHTHOUSE_X, z - LIGHTHOUSE_Z)
    lh_promontory = smoothstep(20.0, 12.0, d_lh) * 2.35
    h = max(h, lh_promontory)

    return h


# ---------------------------------------------------------------------------
# Single-Source-of-Truth Gameplay Manifest Data (glTF World Space)
# ---------------------------------------------------------------------------

def _r(val: float) -> float:
    return round(val, 2)


def _pt_uv(u: float, y: float, v: float) -> list[float]:
    x, z = uv_to_xz(u, v)
    return [_r(x), _r(y), _r(z)]


# Boost Pads (3) — local +Z maps to (sin(yaw), cos(yaw)):
#   SE (+u=0, +v=1) = yaw 45 deg; NE (+u=1, v=0) = yaw 135 deg
BOOST_PADS: list[dict[str, Any]] = [
    {
        "id": "BoostPad_Harbor_01",
        "position": _pt_uv(-12.0, 2.30, -5.0),
        "size": [7.0, 0.18, 9.0],
        "impulse": 24.0,
        "yaw_deg": 135.0,  # NE along boardwalk toward Pier 2
    },
    {
        "id": "BoostPad_Harbor_02",
        "position": _pt_uv(0.0, 2.30, 14.0),
        "size": [7.0, 0.18, 9.0],
        "impulse": 25.0,
        "yaw_deg": 45.0,  # SE down Central Pier 2 toward launch ramp
    },
    {
        "id": "BoostPad_Harbor_03",
        "position": _pt_uv(24.0, 2.30, 15.0),
        "size": [7.0, 0.18, 9.0],
        "impulse": 24.0,
        "yaw_deg": 45.0,  # SE down East Pier 3 toward Lighthouse
    },
]

# Launch Ramps (2)
RAMPS: list[dict[str, Any]] = [
    {
        "id": "Ramp_Harbor_01",
        "position": _pt_uv(0.0, 3.60, 29.0),
        "size": [10.0, 2.8, 12.0],
        "launch_velocity": 21.5,
        "yaw_deg": 45.0,  # SE off Pier 2 tip across cove toward Lighthouse
    },
    {
        "id": "Ramp_Harbor_02",
        "position": _pt_uv(-17.5, 3.30, 39.5),
        "size": [8.5, 2.6, 14.0],
        "launch_velocity": 20.5,
        "yaw_deg": 110.0,  # Tilted Cargo Tugboat bow launch across cove toward Lighthouse & Pier 2
    },
]

# Sweeping Harbor Boardwalk & Pier Grind Rail
RAILS: list[dict[str, Any]] = [
    {
        "id": "Rail_Harbor_BoardwalkPier",
        "points": [
            _pt_uv(-34.0, 4.2, -1.0),
            _pt_uv(-18.0, 5.8, -5.5),
            _pt_uv(-2.0, 8.2, -6.5),
            _pt_uv(5.0, 7.6, 10.0),
            _pt_uv(14.0, 6.4, 18.0),
            _pt_uv(22.0, 6.8, 28.0),
            [161.0, 9.2, 138.0],
        ],
    }
]

# Coastal Item Spawns (box, patch, ability, machine_pad)
ITEM_SPAWNS: list[dict[str, Any]] = [
    # Machine Pads (2)
    {"id": "PatchSpawn_Harbor_01", "position": _pt_uv(-26.0, 2.7, -3.5), "category": "machine_pad"},
    {"id": "PatchSpawn_Harbor_02", "position": _pt_uv(24.0, 2.7, -3.5), "category": "machine_pad"},
    # Item Boxes (4)
    {"id": "PatchSpawn_Harbor_03", "position": _pt_uv(-26.0, 3.4, -28.0), "category": "box"},
    {"id": "PatchSpawn_Harbor_04", "position": _pt_uv(0.0, 3.2, 4.0), "category": "box"},
    {"id": "PatchSpawn_Harbor_05", "position": _pt_uv(26.0, 3.4, -26.0), "category": "box"},
    {"id": "PatchSpawn_Harbor_06", "position": [163.0, 3.6, 134.5], "category": "box"},
    # Stat Patches (5)
    {"id": "PatchSpawn_Harbor_07", "position": _pt_uv(-10.0, 5.8, -14.0), "category": "patch"},
    {"id": "PatchSpawn_Harbor_08", "position": _pt_uv(8.0, 8.4, -14.0), "category": "patch"},
    {"id": "PatchSpawn_Harbor_09", "position": _pt_uv(-16.0, 4.6, 40.5), "category": "patch"},
    {"id": "PatchSpawn_Harbor_10", "position": _pt_uv(14.0, 7.6, 18.0), "category": "patch"},
    {"id": "PatchSpawn_Harbor_11", "position": [172.2, 10.6, 145.0], "category": "patch"},
    # Copy Abilities (3)
    {"id": "PatchSpawn_Harbor_12", "position": _pt_uv(24.0, 11.0, -14.0), "category": "ability"},
    {"id": "PatchSpawn_Harbor_13", "position": [163.5, 16.0, 137.8], "category": "ability"},
    {"id": "PatchSpawn_Harbor_14", "position": _pt_uv(-42.0, 2.6, -12.0), "category": "ability"},
]

# Coastal Sea-Breeze Updrafts (2)
UPDRAFTS: list[dict[str, Any]] = [
    {
        "id": "Updraft_Harbor_Lighthouse",
        "position": [157.0, 14.0, 143.0],
        "radius": 10.0,
        "height": 26.0,
        "lift": 18.0,
    },
    {
        "id": "Updraft_Harbor_CoveBreeze",
        "position": _pt_uv(-7.0, 4.0, 34.0),
        "radius": 11.0,
        "height": 18.0,
        "lift": 14.5,
    },
]

# Major Landmarks (5)
LANDMARKS: list[dict[str, Any]] = [
    {
        "id": "coastal_lighthouse",
        "name": "Sunport Coastal Lighthouse",
        "position": [LIGHTHOUSE_X, 0.0, LIGHTHOUSE_Z],
        "radius": 15.0,
        "height": LIGHTHOUSE_HEIGHT,
    },
    {
        "id": "container_stunt_yard",
        "name": "Container Rooftop Stunt Yard",
        "position": _pt_uv(7.0, 2.2, -14.0),
        "radius": 28.0,
        "height": 10.0,
    },
    {
        "id": "wooden_shipping_piers",
        "name": "Sunport Wooden Shipping Piers",
        "position": _pt_uv(0.0, 2.2, 16.0),
        "radius": 34.0,
        "height": 13.0,
    },
    {
        "id": "cargo_tugboat_ramp",
        "name": "Moored Cargo Tugboat Ramp",
        "position": _pt_uv(-17.5, 1.5, 39.5),
        "radius": 10.0,
        "height": 8.5,
    },
    {
        "id": "golden_sand_beach",
        "name": "Sunport Golden Beach & Boardwalk",
        "position": _pt_uv(0.0, 2.2, -22.0),
        "radius": 45.0,
        "height": 4.0,
    },
]


# ---------------------------------------------------------------------------
# Blender Material Palette
# ---------------------------------------------------------------------------


def srgb_to_linear_channel(c: float) -> float:
    c = clamp(c, 0.0, 1.0)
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
    metallic: float = 0.0,
    roughness: float = 0.65,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
    specular_ior_level: float = 0.5,
    double_sided: bool = False,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.use_backface_culling = not double_sided
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for {name}")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular_ior_level
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Beach, water & coastal rock
        "sand_gold": make_material("Harbor_SandGold", "#F2C97D", roughness=0.88),
        "sand_wet": make_material("Harbor_SandWet", "#C99A58", roughness=0.42),
        "dune_grass": make_material("Harbor_DuneGrass", "#6EA853", roughness=0.82),
        "water_turquoise": make_material(
            "Harbor_WaterTurquoise",
            "#15B7C9",
            roughness=0.14,
            coat_weight=0.65,
            specular_ior_level=0.78,
        ),
        "water_shallow": make_material(
            "Harbor_WaterShallow",
            "#4BE0DF",
            roughness=0.16,
            coat_weight=0.55,
            specular_ior_level=0.72,
        ),
        "water_foam": make_material(
            "Harbor_WaterFoam",
            "#EBF9FC",
            roughness=0.35,
            emission_hex="#CCF4FA",
            emission_strength=0.15,
        ),
        "coastal_rock": make_material("Harbor_CoastalRock", "#6B7278", roughness=0.88),
        "stone_quay": make_material("Harbor_StoneQuay", "#BEB8AC", roughness=0.78),
        # Wood & maritime timber
        "wood_boardwalk": make_material("Harbor_WoodBoardwalk", "#B88450", roughness=0.74),
        "wood_pier": make_material("Harbor_WoodPier", "#9C6B3E", roughness=0.78),
        "wood_piling": make_material("Harbor_WoodPiling", "#5E432C", roughness=0.86),
        "wood_crate": make_material("Harbor_WoodCrate", "#CC985E", roughness=0.76),
        # Lighthouse & harbor structures
        "lighthouse_red": make_material("Harbor_LighthouseRed", "#D92B2B", roughness=0.38, coat_weight=0.15),
        "lighthouse_white": make_material("Harbor_LighthouseWhite", "#F7F4EC", roughness=0.42),
        "lantern_glow": make_material(
            "Harbor_LanternGlow",
            "#FFF1A8",
            roughness=0.18,
            emission_hex="#FFD86B",
            emission_strength=5.5,
        ),
        "brass": make_material("Harbor_Brass", "#D9A438", metallic=0.85, roughness=0.28),
        "dark_iron": make_material("Harbor_DarkIron", "#2C333B", metallic=0.75, roughness=0.42),
        "steel_frame": make_material("Harbor_SteelFrame", "#6E7B87", metallic=0.68, roughness=0.38),
        # Shipping containers & cranes
        "container_red": make_material("Harbor_ContainerRed", "#E04438", metallic=0.22, roughness=0.48),
        "container_blue": make_material("Harbor_ContainerBlue", "#2274C7", metallic=0.22, roughness=0.48),
        "container_yellow": make_material("Harbor_ContainerYellow", "#F2B624", metallic=0.18, roughness=0.44),
        "container_teal": make_material("Harbor_ContainerTeal", "#1AA698", metallic=0.22, roughness=0.48),
        "container_orange": make_material("Harbor_ContainerOrange", "#F26E22", metallic=0.20, roughness=0.46),
        "crane_orange": make_material("Harbor_CraneOrange", "#EC5528", metallic=0.35, roughness=0.40),
        "crane_yellow": make_material("Harbor_CraneYellow", "#F5BE24", metallic=0.30, roughness=0.40),
        # Tugboat
        "tug_hull_red": make_material("Harbor_TugHullRed", "#B8292F", metallic=0.15, roughness=0.45),
        "tug_hull_navy": make_material("Harbor_TugHullNavy", "#1E3A5C", metallic=0.18, roughness=0.42),
        "tug_deck": make_material("Harbor_TugDeck", "#7D6A54", roughness=0.76),
        "rubber_black": make_material("Harbor_RubberBlack", "#1D2024", roughness=0.86),
        "window_glass": make_material(
            "Harbor_WindowGlass",
            "#5CC8F0",
            metallic=0.15,
            roughness=0.12,
            coat_weight=0.6,
        ),
        # Foliage & beach umbrellas
        "palm_trunk": make_material("Harbor_PalmTrunk", "#8C6239", roughness=0.84),
        "palm_frond": make_material("Harbor_PalmFrond", "#339944", roughness=0.68, double_sided=True),
        "umbrella_coral": make_material("Harbor_UmbrellaCoral", "#F25764", roughness=0.62, double_sided=True),
        "umbrella_cyan": make_material("Harbor_UmbrellaCyan", "#20B9D6", roughness=0.62, double_sided=True),
        "umbrella_sun": make_material("Harbor_UmbrellaSun", "#F7C531", roughness=0.62, double_sided=True),
        "umbrella_white": make_material("Harbor_UmbrellaWhite", "#F9F7F1", roughness=0.58, double_sided=True),
        # Gameplay markers (Boost pads, Ramps, Grind Rail, Spawn rings)
        "boost_glow": make_material(
            "Harbor_BoostGlow",
            "#22F2E8",
            roughness=0.22,
            emission_hex="#18E8FF",
            emission_strength=3.6,
        ),
        "ramp_stripe": make_material(
            "Harbor_RampStripe",
            "#FFAE1A",
            roughness=0.34,
            emission_hex="#FF9500",
            emission_strength=1.4,
        ),
        "rail_glow": make_material(
            "Harbor_RailGlow",
            "#3EF7EC",
            metallic=0.35,
            roughness=0.20,
            emission_hex="#20E4F5",
            emission_strength=2.8,
        ),
        "spawn_ring": make_material(
            "Harbor_SpawnRing",
            "#FFE066",
            metallic=0.45,
            roughness=0.28,
            emission_hex="#FFC933",
            emission_strength=1.8,
        ),
    }


# ---------------------------------------------------------------------------
# BMesh Geometry Primitives (Built in glTF Space -> Converted via g2b)
# ---------------------------------------------------------------------------


def _rot_y_point(p: tuple[float, float, float], yaw_rad: float) -> tuple[float, float, float]:
    c = math.cos(yaw_rad)
    s = math.sin(yaw_rad)
    return (p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c)


def add_quad(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    mat_idx: int,
    smooth: bool = False,
) -> None:
    verts = [bm.verts.new(g2b(*p)) for p in (p0, p1, p2, p3)]
    try:
        face = bm.faces.new(verts)
        face.material_index = mat_idx
        face.smooth = smooth
    except ValueError:
        pass


def add_tri(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    mat_idx: int,
    smooth: bool = False,
) -> None:
    verts = [bm.verts.new(g2b(*p)) for p in (p0, p1, p2)]
    try:
        face = bm.faces.new(verts)
        face.material_index = mat_idx
        face.smooth = smooth
    except ValueError:
        pass


def add_box(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_idx: int,
    *,
    yaw_rad: float = 0.0,
    pitch_rad: float = 0.0,
) -> None:
    """Add an oriented box centered at `center` (glTF coords) with `size=(sx, sy, sz)`.

    Pitch tilts local +Z upward (around local X), then yaw rotates around glTF +Y.
    """
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
    cx, cy_c, cz = center

    def xform(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        # Pitch around local X (positive pitch raises +Z)
        py = ly * cp + lz * sp
        pz = -ly * sp + lz * cp
        # Yaw around glTF +Y
        wx = lx * cy + pz * sy_
        wz = -lx * sy_ + pz * cy
        return (cx + wx, cy_c + py, cz + wz)

    corners = [
        xform(-hx, -hy, -hz),  # 0
        xform(+hx, -hy, -hz),  # 1
        xform(+hx, +hy, -hz),  # 2
        xform(-hx, +hy, -hz),  # 3
        xform(-hx, -hy, +hz),  # 4
        xform(+hx, -hy, +hz),  # 5
        xform(+hx, +hy, +hz),  # 6
        xform(-hx, +hy, +hz),  # 7
    ]
    bm_verts = [bm.verts.new(g2b(*p)) for p in corners]
    faces = (
        (0, 3, 2, 1),  # -Z
        (4, 5, 6, 7),  # +Z
        (0, 1, 5, 4),  # -Y
        (3, 7, 6, 2),  # +Y
        (0, 4, 7, 3),  # -X
        (1, 2, 6, 5),  # +X
    )
    for fidx in faces:
        f = bm.faces.new([bm_verts[i] for i in fidx])
        f.material_index = mat_idx
        f.smooth = False


def add_wedge_ramp(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    mat_body: int,
    mat_top: int,
    *,
    yaw_rad: float = 0.0,
) -> None:
    """Add a smooth launch wedge ramp centered at `center`, ascending toward local +Z."""
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
    cx, cy_c, cz = center

    def xform(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        wx = lx * cy + lz * sy_
        wz = -lx * sy_ + lz * cy
        return (cx + wx, cy_c + ly, cz + wz)

    # Low entry lip at local -Z, high launch lip at local +Z
    p_bl = xform(-hx, -hy, -hz)
    p_br = xform(+hx, -hy, -hz)
    p_fl = xform(-hx, -hy, +hz)
    p_fr = xform(+hx, -hy, +hz)
    p_tl = xform(-hx, +hy, +hz)
    p_tr = xform(+hx, +hy, +hz)
    # Slight 0.14m lip at entry for clean solid geometry
    p_el = xform(-hx, -hy + 0.14, -hz)
    p_er = xform(+hx, -hy + 0.14, -hz)

    add_quad(bm, p_el, p_er, p_tr, p_tl, mat_top)       # Sloped top driving face
    add_quad(bm, p_bl, p_fl, p_fr, p_br, mat_body)      # Bottom
    add_quad(bm, p_fl, p_tl, p_tr, p_fr, mat_body)      # High back wall
    add_quad(bm, p_bl, p_br, p_er, p_el, mat_body)      # Low entry face
    add_quad(bm, p_bl, p_el, p_tl, p_fl, mat_body)      # Left side
    add_quad(bm, p_br, p_fr, p_tr, p_er, mat_body)      # Right side


def add_cylinder(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    r_bottom: float,
    r_top: float,
    height: float,
    segments: int,
    mat_idx: int,
    *,
    cap_bottom: bool = True,
    cap_top: bool = True,
    smooth: bool = True,
) -> None:
    cx, by, cz = base_center
    bot_ring: list[bmesh.types.BMVert] = []
    top_ring: list[bmesh.types.BMVert] = []
    for i in range(segments):
        ang = (i / segments) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        bot_ring.append(bm.verts.new(g2b(cx + ca * r_bottom, by, cz + sa * r_bottom)))
        top_ring.append(bm.verts.new(g2b(cx + ca * r_top, by + height, cz + sa * r_top)))

    for i in range(segments):
        j = (i + 1) % segments
        f = bm.faces.new((bot_ring[i], bot_ring[j], top_ring[j], top_ring[i]))
        f.material_index = mat_idx
        f.smooth = smooth

    if cap_bottom and r_bottom > 1e-4:
        c_bot = bm.verts.new(g2b(cx, by, cz))
        for i in range(segments):
            j = (i + 1) % segments
            f = bm.faces.new((c_bot, bot_ring[j], bot_ring[i]))
            f.material_index = mat_idx
            f.smooth = False

    if cap_top and r_top > 1e-4:
        c_top = bm.verts.new(g2b(cx, by + height, cz))
        for i in range(segments):
            j = (i + 1) % segments
            f = bm.faces.new((c_top, top_ring[i], top_ring[j]))
            f.material_index = mat_idx
            f.smooth = False


def add_dome(
    bm: bmesh.types.BMesh,
    base_center: tuple[float, float, float],
    radius: float,
    height: float,
    rings: int,
    segments: int,
    mat_idx: int,
    *,
    smooth: bool = True,
) -> None:
    cx, by, cz = base_center
    ring_verts: list[list[bmesh.types.BMVert]] = []
    for r_idx in range(rings):
        phi = (r_idx / rings) * (math.pi * 0.5)
        rr = radius * math.cos(phi)
        yy = by + height * math.sin(phi)
        row: list[bmesh.types.BMVert] = []
        for s_idx in range(segments):
            ang = (s_idx / segments) * math.tau
            row.append(bm.verts.new(g2b(cx + math.cos(ang) * rr, yy, cz + math.sin(ang) * rr)))
        ring_verts.append(row)

    apex = bm.verts.new(g2b(cx, by + height, cz))
    for r_idx in range(rings - 1):
        r0, r1 = ring_verts[r_idx], ring_verts[r_idx + 1]
        for s_idx in range(segments):
            s_next = (s_idx + 1) % segments
            f = bm.faces.new((r0[s_idx], r0[s_next], r1[s_next], r1[s_idx]))
            f.material_index = mat_idx
            f.smooth = smooth

    top_row = ring_verts[-1]
    for s_idx in range(segments):
        s_next = (s_idx + 1) % segments
        f = bm.faces.new((top_row[s_idx], top_row[s_next], apex))
        f.material_index = mat_idx
        f.smooth = smooth


def add_beam_between(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    radius: float,
    segments: int,
    mat_idx: int,
    *,
    smooth: bool = False,
) -> None:
    """Create a cylindrical or square strut connecting two glTF points."""
    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < 1e-5:
        return
    ax = (dx / length, dy / length, dz / length)
    ref = (0.0, 1.0, 0.0) if abs(ax[1]) < 0.92 else (1.0, 0.0, 0.0)
    # side = normalize(cross(ax, ref))
    sx = ax[1] * ref[2] - ax[2] * ref[1]
    sy = ax[2] * ref[0] - ax[0] * ref[2]
    sz = ax[0] * ref[1] - ax[1] * ref[0]
    sl = math.sqrt(sx * sx + sy * sy + sz * sz)
    sx, sy, sz = sx / sl, sy / sl, sz / sl
    # up = cross(side, ax)
    ux = sy * ax[2] - sz * ax[1]
    uy = sz * ax[0] - sx * ax[2]
    uz = sx * ax[1] - sy * ax[0]

    r0: list[bmesh.types.BMVert] = []
    r1: list[bmesh.types.BMVert] = []
    for i in range(segments):
        ang = (i / segments) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        ox = (sx * ca + ux * sa) * radius
        oy = (sy * ca + uy * sa) * radius
        oz = (sz * ca + uz * sa) * radius
        r0.append(bm.verts.new(g2b(p0[0] + ox, p0[1] + oy, p0[2] + oz)))
        r1.append(bm.verts.new(g2b(p1[0] + ox, p1[1] + oy, p1[2] + oz)))

    for i in range(segments):
        j = (i + 1) % segments
        f = bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
        f.material_index = mat_idx
        f.smooth = smooth


def finalize_object(
    name: str,
    bm: bmesh.types.BMesh,
    materials: list[bpy.types.Material],
    parent: bpy.types.Object | None = None,
    location_gltf: tuple[float, float, float] | None = None,
    ensure_upward_normals: bool = False,
) -> bpy.types.Object:
    if ensure_upward_normals:
        bm.normal_update()
        for face in bm.faces:
            if face.normal.z < 0.0:
                face.normal_flip()
        bm.normal_update()
    else:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    if location_gltf is not None:
        obj.location = g2b(*location_gltf)
    return obj


# ---------------------------------------------------------------------------
# Catmull-Rom Spline Helper for Grind Rail
# ---------------------------------------------------------------------------


def catmull_rom(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    t2 = t * t
    t3 = t2 * t
    res = []
    for i in range(3):
        val = 0.5 * (
            2.0 * p1[i]
            + (-p0[i] + p2[i]) * t
            + (2.0 * p0[i] - 5.0 * p1[i] + 4.0 * p2[i] - p3[i]) * t2
            + (-p0[i] + 3.0 * p1[i] - 3.0 * p2[i] + p3[i]) * t3
        )
        res.append(val)
    return (res[0], res[1], res[2])


def sample_open_spline(
    control_points: list[tuple[float, float, float]], subdivs: int = 8
) -> list[tuple[float, float, float]]:
    n = len(control_points)
    if n < 2:
        return list(control_points)
    out: list[tuple[float, float, float]] = []
    for i in range(n - 1):
        p0 = control_points[max(0, i - 1)]
        p1 = control_points[i]
        p2 = control_points[i + 1]
        p3 = control_points[min(n - 1, i + 2)]
        for s in range(subdivs):
            out.append(catmull_rom(p0, p1, p2, p3, s / subdivs))
    out.append(control_points[-1])
    return out


# ---------------------------------------------------------------------------
# Biome Section Builders
# ---------------------------------------------------------------------------


def build_beach_terrain(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Sloping golden sandy beach (y = 0..4m) and rocky Lighthouse promontory."""
    bm = bmesh.new()
    mat_list = [mats["sand_gold"], mats["sand_wet"], mats["dune_grass"], mats["coastal_rock"]]

    rings = 22
    sectors = 44
    max_r = 78.5

    center_h = beach_height(HARBOR_CX, HARBOR_CZ)
    center_v = bm.verts.new(g2b(HARBOR_CX, center_h, HARBOR_CZ))
    ring_grid: list[list[bmesh.types.BMVert]] = []
    ring_pos: list[list[tuple[float, float, float]]] = []

    for ri in range(1, rings + 1):
        r = max_r * (ri / rings)
        row_v: list[bmesh.types.BMVert] = []
        row_p: list[tuple[float, float, float]] = []
        for si in range(sectors):
            ang = (si / sectors) * math.tau
            x = HARBOR_CX + math.cos(ang) * r
            z = HARBOR_CZ + math.sin(ang) * r
            y = beach_height(x, z)
            row_v.append(bm.verts.new(g2b(x, y, z)))
            row_p.append((x, y, z))
        ring_grid.append(row_v)
        ring_pos.append(row_p)

    def choose_mat(mx: float, my: float, mz: float) -> int:
        if math.hypot(mx - LIGHTHOUSE_X, mz - LIGHTHOUSE_Z) < 16.5 and my > 0.3:
            return 3  # coastal_rock
        u, v = xz_to_uv(mx, mz)
        dv = v - shore_v(u)
        if dv > -2.5:
            return 1  # sand_wet
        if dv < -34.0 and my > 1.3 and math.sin(u * 0.12) > -0.15:
            return 2  # dune_grass accents on upper dunes
        return 0  # sand_gold

    # Inner fan
    for si in range(sectors):
        sj = (si + 1) % sectors
        p1, p2 = ring_pos[0][si], ring_pos[0][sj]
        mx = (HARBOR_CX + p1[0] + p2[0]) / 3.0
        my = (center_h + p1[1] + p2[1]) / 3.0
        mz = (HARBOR_CZ + p1[2] + p2[2]) / 3.0
        f = bm.faces.new((center_v, ring_grid[0][si], ring_grid[0][sj]))
        f.material_index = choose_mat(mx, my, mz)
        f.smooth = True

    # Concentric quads
    for ri in range(rings - 1):
        r0, r1 = ring_grid[ri], ring_grid[ri + 1]
        p0, p1 = ring_pos[ri], ring_pos[ri + 1]
        for si in range(sectors):
            sj = (si + 1) % sectors
            mx = 0.25 * (p0[si][0] + p0[sj][0] + p1[sj][0] + p1[si][0])
            my = 0.25 * (p0[si][1] + p0[sj][1] + p1[sj][1] + p1[si][1])
            mz = 0.25 * (p0[si][2] + p0[sj][2] + p1[sj][2] + p1[si][2])
            f = bm.faces.new((r0[si], r1[si], r1[sj], r0[sj]))
            f.material_index = choose_mat(mx, my, mz)
            f.smooth = True

    finalize_object("Collider_Harbor_BeachTerrain", bm, mat_list, parent=root, ensure_upward_normals=True)


def build_cove_water(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Sparkling turquoise cove water with shallow aqua band and white shoreline surf."""
    bm = bmesh.new()
    mat_list = [mats["water_turquoise"], mats["water_shallow"], mats["water_foam"]]

    u_steps = 30
    v_steps = 12
    u_min, u_max = -58.0, 58.0

    # Build a clean clipped mesh over the seaward cove region inside r <= 79m
    grid: list[list[bmesh.types.BMVert | None]] = []
    grid_dv: list[list[float]] = []

    for ui in range(u_steps + 1):
        u = u_min + (u_max - u_min) * (ui / u_steps)
        vs = shore_v(u)
        max_v_at_u = math.sqrt(max(0.0, 78.5 * 78.5 - u * u))
        v_start = max(-max_v_at_u, vs - 2.2)
        v_end = max(v_start + 1.0, max_v_at_u)

        row_v: list[bmesh.types.BMVert | None] = []
        row_dv: list[float] = []
        for vi in range(v_steps + 1):
            frac = vi / v_steps
            v = v_start + (v_end - v_start) * frac
            x, z = uv_to_xz(u, v)
            dv = v - vs
            # Gentle sparkling wave height modulation
            wave = 0.04 * math.sin(u * 0.22 + v * 0.18) * smoothstep(-1.0, 12.0, dv)
            y = 0.07 + wave
            row_v.append(bm.verts.new(g2b(x, y, z)))
            row_dv.append(dv)
        grid.append(row_v)
        grid_dv.append(row_dv)

    for ui in range(u_steps):
        for vi in range(v_steps):
            v00 = grid[ui][vi]
            v10 = grid[ui + 1][vi]
            v11 = grid[ui + 1][vi + 1]
            v01 = grid[ui][vi + 1]
            if not (v00 and v10 and v11 and v01):
                continue
            avg_dv = 0.25 * (
                grid_dv[ui][vi]
                + grid_dv[ui + 1][vi]
                + grid_dv[ui + 1][vi + 1]
                + grid_dv[ui][vi + 1]
            )
            if avg_dv < 2.8:
                m_idx = 2  # white surf foam fringe
            elif avg_dv < 18.0:
                m_idx = 1  # bright shallow aqua
            else:
                m_idx = 0  # deep sparkling turquoise cove
            f = bm.faces.new((v00, v10, v11, v01))
            f.material_index = m_idx
            f.smooth = True

    finalize_object("Decor_Harbor_CoveWater", bm, mat_list, parent=root, ensure_upward_normals=True)


def build_boardwalk(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Sweeping timber coastal boardwalk with smooth beach ramps and pilings."""
    bm = bmesh.new()
    mat_list = [mats["wood_boardwalk"], mats["wood_piling"], mats["wood_pier"]]

    segs = 22
    u_min, u_max = -46.0, 46.0
    half_w = 4.6
    deck_y = 2.20
    deck_h = 0.42

    for i in range(segs):
        u0 = u_min + (u_max - u_min) * (i / segs)
        u1 = u_min + (u_max - u_min) * ((i + 1) / segs)
        vm0 = shore_v(u0) - 4.2
        vm1 = shore_v(u1) - 4.2

        in0 = uv_to_xz(u0, vm0 - half_w)
        out0 = uv_to_xz(u0, vm0 + half_w)
        in1 = uv_to_xz(u1, vm1 - half_w)
        out1 = uv_to_xz(u1, vm1 + half_w)

        # Top deck, bottom, and side fascia
        add_quad(
            bm,
            (in0[0], deck_y, in0[1]),
            (in1[0], deck_y, in1[1]),
            (out1[0], deck_y, out1[1]),
            (out0[0], deck_y, out0[1]),
            0,
        )
        add_quad(
            bm,
            (out0[0], deck_y - deck_h, out0[1]),
            (out1[0], deck_y - deck_h, out1[1]),
            (in1[0], deck_y - deck_h, in1[1]),
            (in0[0], deck_y - deck_h, in0[1]),
            1,
        )
        add_quad(
            bm,
            (out0[0], deck_y - deck_h, out0[1]),
            (out0[0], deck_y, out0[1]),
            (out1[0], deck_y, out1[1]),
            (out1[0], deck_y - deck_h, out1[1]),
            2,
        )
        add_quad(
            bm,
            (in1[0], deck_y - deck_h, in1[1]),
            (in1[0], deck_y, in1[1]),
            (in0[0], deck_y, in0[1]),
            (in0[0], deck_y - deck_h, in0[1]),
            2,
        )

        # Pilings every 2 segments
        if i % 2 == 0:
            for side_off in (-half_w + 0.6, half_w - 0.6):
                px, pz = uv_to_xz(u0, vm0 + side_off)
                add_cylinder(bm, (px, -0.5, pz), 0.32, 0.28, deck_y + 0.5, 6, 1, cap_bottom=False)

    # Smooth end access ramps from boardwalk (y=2.2) down to golden beach
    for end_u, sign in ((-46.0, -1.0), (46.0, 1.0)):
        u_a = end_u
        u_b = end_u + sign * 11.0
        va = shore_v(u_a) - 4.2
        vb = shore_v(u_b) - 4.2
        ya = deck_y
        xb_mid, zb_mid = uv_to_xz(u_b, vb)
        yb = max(0.05, beach_height(xb_mid, zb_mid) - 0.15)

        a_in = uv_to_xz(u_a, va - half_w)
        a_out = uv_to_xz(u_a, va + half_w)
        b_in = uv_to_xz(u_b, vb - half_w)
        b_out = uv_to_xz(u_b, vb + half_w)
        if sign > 0:
            add_quad(bm, (a_in[0], ya, a_in[1]), (b_in[0], yb, b_in[1]), (b_out[0], yb, b_out[1]), (a_out[0], ya, a_out[1]), 0)
        else:
            add_quad(bm, (b_in[0], yb, b_in[1]), (a_in[0], ya, a_in[1]), (a_out[0], ya, a_out[1]), (b_out[0], yb, b_out[1]), 0)
        # Side skirt walls
        add_quad(bm, (a_out[0], 0.0, a_out[1]), (a_out[0], ya, a_out[1]), (b_out[0], yb, b_out[1]), (b_out[0], 0.0, b_out[1]), 2)
        add_quad(bm, (b_in[0], 0.0, b_in[1]), (b_in[0], yb, b_in[1]), (a_in[0], ya, a_in[1]), (a_in[0], 0.0, a_in[1]), 2)

    # 2 wide inland beach ramps connecting sand to boardwalk between piers
    for u_ramp in (-35.0, 34.0):
        vr = shore_v(u_ramp) - 4.2 - half_w
        p_bot = uv_to_xz(u_ramp, vr - 9.0)
        y_bot = max(0.15, beach_height(p_bot[0], p_bot[1]) - 0.10)
        tl = uv_to_xz(u_ramp - 4.2, vr)
        tr = uv_to_xz(u_ramp + 4.2, vr)
        bl = uv_to_xz(u_ramp - 4.2, vr - 8.5)
        br = uv_to_xz(u_ramp + 4.2, vr - 8.5)
        add_quad(bm, (bl[0], y_bot, bl[1]), (br[0], y_bot, br[1]), (tr[0], deck_y, tr[1]), (tl[0], deck_y, tl[1]), 0)

    finalize_object("Collider_Harbor_Boardwalk", bm, mat_list, parent=root)


def _add_pier_section(
    bm: bmesh.types.BMesh,
    u_center: float,
    v_start: float,
    v_end: float,
    width: float,
    deck_y: float,
    mat_deck: int,
    mat_trim: int,
    mat_piling: int,
    mat_bollard: int,
) -> None:
    """Build a sturdy wooden shipping pier jutting SE along +v."""
    length = v_end - v_start
    v_mid = 0.5 * (v_start + v_end)
    cx, cz = uv_to_xz(u_center, v_mid)
    yaw_se = math.radians(45.0)  # local +Z = (sin 45, cos 45) points along +v (SE)

    # Main heavy timber deck
    add_box(bm, (cx, deck_y - 0.24, cz), (width, 0.48, length), mat_deck, yaw_rad=yaw_se)

    # Timber side curb stringers
    for side in (-1.0, 1.0):
        sx, sz = uv_to_xz(u_center + side * (width * 0.5 - 0.25), v_mid)
        add_box(bm, (sx, deck_y + 0.12, sz), (0.45, 0.28, length), mat_trim, yaw_rad=yaw_se)

    # Transverse support bents: sturdy pilings + cross-beams every 6.5m
    steps = max(3, int(round(length / 6.5)))
    for i in range(steps + 1):
        vv = v_start + length * (i / steps)
        # Cross header beam under deck
        bx, bz = uv_to_xz(u_center, vv)
        add_box(bm, (bx, deck_y - 0.65, bz), (width + 0.6, 0.42, 0.48), mat_piling, yaw_rad=yaw_se)

        piling_offsets = (-width * 0.44, 0.0, width * 0.44) if width >= 11.5 else (-width * 0.43, width * 0.43)
        for po in piling_offsets:
            px, pz = uv_to_xz(u_center + po, vv)
            # Extend outer pilings slightly above deck as mooring posts
            post_h = deck_y + (1.35 if abs(po) > 1.0 and i % 2 == 0 else 0.5)
            add_cylinder(bm, (px, -0.5, pz), 0.36, 0.32, post_h, 7, mat_piling, cap_bottom=False)

        # Diagonal timber cross-bracing between outer pilings
        if i > 0 and i % 2 == 0:
            p_left_bot = uv_to_xz(u_center - width * 0.42, vv)
            p_right_bot = uv_to_xz(u_center + width * 0.42, vv)
            add_beam_between(
                bm,
                (p_left_bot[0], 0.1, p_left_bot[1]),
                (p_right_bot[0], deck_y - 0.55, p_right_bot[1]),
                0.13,
                5,
                mat_piling,
            )
            add_beam_between(
                bm,
                (p_right_bot[0], 0.1, p_right_bot[1]),
                (p_left_bot[0], deck_y - 0.55, p_left_bot[1]),
                0.13,
                5,
                mat_piling,
            )

        # Cast-iron mooring bollards along outer pier edges
        if i % 2 == 1:
            for side in (-1.0, 1.0):
                mx, mz = uv_to_xz(u_center + side * (width * 0.5 - 0.65), vv)
                add_cylinder(bm, (mx, deck_y, mz), 0.28, 0.22, 0.52, 7, mat_bollard)
                add_cylinder(bm, (mx, deck_y + 0.45, mz), 0.34, 0.30, 0.16, 7, mat_bollard)


def build_shipping_piers(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """3 sturdy wooden shipping piers jutting over turquoise cove water + Lighthouse causeway."""
    mat_list = [mats["wood_pier"], mats["wood_boardwalk"], mats["wood_piling"], mats["dark_iron"]]

    # Pier 1 (West Pier — leads directly onto the Moored Cargo Tugboat ramp!)
    # deck_y = 2.22m (2cm above boardwalk 2.20m to eliminate coplanar z-fighting at pier junctions)
    bm1 = bmesh.new()
    _add_pier_section(bm1, u_center=-26.0, v_start=-1.5, v_end=35.0, width=10.0, deck_y=2.22,
                      mat_deck=0, mat_trim=1, mat_piling=2, mat_bollard=3)
    finalize_object("Collider_Harbor_Pier1_TugDock", bm1, mat_list, parent=root)

    # Pier 2 (Central Grand Container Pier — hosts BoostPad_02, Crane Arches, Ramp_01)
    bm2 = bmesh.new()
    _add_pier_section(bm2, u_center=0.0, v_start=-4.5, v_end=33.5, width=13.0, deck_y=2.22,
                      mat_deck=0, mat_trim=1, mat_piling=2, mat_bollard=3)
    finalize_object("Collider_Harbor_Pier2_Central", bm2, mat_list, parent=root)

    # Pier 3 (East Pier — connects seamlessly via curved causeway onto Lighthouse Headland!)
    bm3 = bmesh.new()
    _add_pier_section(bm3, u_center=24.0, v_start=-1.5, v_end=31.0, width=10.0, deck_y=2.22,
                      mat_deck=0, mat_trim=1, mat_piling=2, mat_bollard=3)

    # Curved timber causeway bridge from Pier 3 end (u=24, v=30) to Lighthouse headland (165, 145)
    p_start = uv_to_xz(24.0, 29.5)
    p_mid = (166.5, 128.5)
    p_end = (165.0, 138.0)
    causeway_pts = [
        (p_start[0], 2.20, p_start[1]),
        (165.2, 2.30, 124.2),
        (p_mid[0], 2.42, p_mid[1]),
        (166.0, 2.52, 133.5),
        (p_end[0], 2.60, p_end[1]),
    ]
    cw_half_w = 4.6
    for i in range(len(causeway_pts) - 1):
        a = causeway_pts[i]
        b = causeway_pts[i + 1]
        dx, dz = b[0] - a[0], b[2] - a[2]
        seg_l = math.hypot(dx, dz)
        nx, nz = -dz / seg_l, dx / seg_l

        al = (a[0] - nx * cw_half_w, a[1], a[2] - nz * cw_half_w)
        ar = (a[0] + nx * cw_half_w, a[1], a[2] + nz * cw_half_w)
        bl = (b[0] - nx * cw_half_w, b[1], b[2] - nz * cw_half_w)
        br = (b[0] + nx * cw_half_w, b[1], b[2] + nz * cw_half_w)

        add_quad(bm3, al, bl, br, ar, 0)
        # Side skirt & underside
        add_quad(bm3, (al[0], al[1] - 0.45, al[2]), al, bl, (bl[0], bl[1] - 0.45, bl[2]), 1)
        add_quad(bm3, (br[0], br[1] - 0.45, br[2]), br, ar, (ar[0], ar[1] - 0.45, ar[2]), 1)
        add_quad(bm3, (ar[0], ar[1] - 0.45, ar[2]), (br[0], br[1] - 0.45, br[2]), (bl[0], bl[1] - 0.45, bl[2]), (al[0], al[1] - 0.45, al[2]), 2)

        # Pilings under causeway
        for side_pt in (bl, br):
            add_cylinder(bm3, (side_pt[0], -0.5, side_pt[2]), 0.34, 0.30, side_pt[1] + 0.5, 6, 2, cap_bottom=False)

    finalize_object("Collider_Harbor_Pier3_LighthouseCauseway", bm3, mat_list, parent=root)


def build_cargo_tugboat(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Moored Cargo Tugboat tilted into a playable dock-to-deck jump ramp off Pier 1."""
    bm = bmesh.new()
    mat_list = [
        mats["tug_hull_red"],
        mats["tug_hull_navy"],
        mats["tug_deck"],
        mats["lighthouse_white"],
        mats["rubber_black"],
        mats["window_glass"],
        mats["crane_yellow"],
        mats["wood_boardwalk"],
    ]

    # Tugboat centered at Ramp_Harbor_02 anchor, yaw=110 deg (aimed ENE from Pier 1 tip toward Lighthouse!)
    cx, cz = uv_to_xz(-17.5, 39.5)
    yaw_rad = math.radians(110.0)
    pitch_rad = math.radians(10.5)  # Raised bow forming playable jump ramp!

    cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)

    def boat_pt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        py = ly * cp + lz * sp
        pz = -ly * sp + lz * cp
        wx = lx * cy + pz * sy_
        wz = -lx * sy_ + pz * cy
        return (cx + wx, 2.35 + py, cz + wz)

    # Hull lower red waterline + upper navy bulwark (tapered bow at +Z, wide stern at -Z)
    # Cross-section stations along length z in [-7.8 .. +8.4]
    stations = [
        (-7.8, 3.6, 3.9, -2.1, 0.35),
        (-4.0, 4.1, 4.4, -2.1, 0.35),
        (1.5, 4.1, 4.4, -2.1, 0.35),
        (5.5, 2.9, 3.4, -1.9, 0.45),
        (8.4, 0.45, 0.9, -1.2, 0.55),
    ]
    for i in range(len(stations) - 1):
        z0, wb0, wt0, yb0, yt0 = stations[i]
        z1, wb1, wt1, yb1, yt1 = stations[i + 1]
        ym0 = 0.5 * (yb0 + yt0)
        ym1 = 0.5 * (yb1 + yt1)
        wm0 = 0.5 * (wb0 + wt0)
        wm1 = 0.5 * (wb1 + wt1)

        for sign in (-1.0, 1.0):
            # Lower red hull side
            p0 = boat_pt(sign * wb0, yb0, z0)
            p1 = boat_pt(sign * wb1, yb1, z1)
            p2 = boat_pt(sign * wm1, ym1, z1)
            p3 = boat_pt(sign * wm0, ym0, z0)
            if sign > 0:
                add_quad(bm, p0, p1, p2, p3, 0)
            else:
                add_quad(bm, p1, p0, p3, p2, 0)

            # Upper navy hull side
            q0 = p3
            q1 = p2
            q2 = boat_pt(sign * wt1, yt1, z1)
            q3 = boat_pt(sign * wt0, yt0, z0)
            if sign > 0:
                add_quad(bm, q0, q1, q2, q3, 1)
            else:
                add_quad(bm, q1, q0, q3, q2, 1)

        # Flat playable tilted wooden cargo deck across top!
        d0 = boat_pt(-wt0, yt0, z0)
        d1 = boat_pt(wt0, yt0, z0)
        d2 = boat_pt(wt1, yt1, z1)
        d3 = boat_pt(-wt1, yt1, z1)
        add_quad(bm, d0, d3, d2, d1, 2)

    # Transom stern & bow nose caps
    z0, wb0, wt0, yb0, yt0 = stations[0]
    add_quad(
        bm,
        boat_pt(-wb0, yb0, z0),
        boat_pt(wb0, yb0, z0),
        boat_pt(wt0, yt0, z0),
        boat_pt(-wt0, yt0, z0),
        1,
    )
    z1, wb1, wt1, yb1, yt1 = stations[-1]
    add_quad(
        bm,
        boat_pt(wb1, yb1, z1),
        boat_pt(-wb1, yb1, z1),
        boat_pt(-wt1, yt1, z1),
        boat_pt(wt1, yt1, z1),
        1,
    )

    # Raised central timber ramp deck overlay (gives crisp launch runway from stern to bow!)
    add_box(bm, boat_pt(-0.6, 0.55, 0.2), (5.2, 0.26, 14.5), 7, yaw_rad=yaw_rad, pitch_rad=pitch_rad)

    # Side-offset Tugboat Wheelhouse Cabin & Red/Black Smokestack Funnel (starboard +X side so runway is clear!)
    cabin_pos = boat_pt(2.5, 2.0, -2.2)
    add_box(bm, cabin_pos, (2.6, 2.9, 5.2), 3, yaw_rad=yaw_rad, pitch_rad=pitch_rad)
    # Cabin roof visor
    add_box(bm, boat_pt(2.5, 3.6, -2.1), (3.1, 0.35, 5.7), 1, yaw_rad=yaw_rad, pitch_rad=pitch_rad)
    # Wheelhouse bridge windows
    add_box(bm, boat_pt(2.5, 2.6, 0.45), (2.2, 0.9, 0.22), 5, yaw_rad=yaw_rad, pitch_rad=pitch_rad)
    add_box(bm, boat_pt(1.18, 2.6, -1.8), (0.20, 0.9, 3.8), 5, yaw_rad=yaw_rad, pitch_rad=pitch_rad)
    # Smokestack funnel behind wheelhouse
    funnel_base = boat_pt(2.5, 3.5, -3.6)
    add_cylinder(bm, funnel_base, 0.72, 0.62, 2.2, 10, 0)
    add_cylinder(bm, (funnel_base[0], funnel_base[1] + 2.2, funnel_base[2]), 0.64, 0.58, 0.65, 10, 4)
    # Yellow radar mast
    mast_base = boat_pt(2.5, 3.75, -1.0)
    add_cylinder(bm, mast_base, 0.14, 0.08, 3.0, 6, 6)
    add_box(bm, (mast_base[0], mast_base[1] + 2.2, mast_base[2]), (1.8, 0.14, 0.16), 6, yaw_rad=yaw_rad)

    # Rubber tire fenders along port & starboard hull sides
    for fz in (-5.2, -1.8, 1.6, 4.4):
        for side in (-1.0, 1.0):
            fw = 4.35 if fz < 2.5 else 3.2
            fp = boat_pt(side * fw, -0.35, fz)
            add_box(bm, fp, (0.45, 0.95, 0.95), 4, yaw_rad=yaw_rad, pitch_rad=pitch_rad)

    # Heavy wooden dock-to-tugboat boarding gangway bridging Pier 1 tip (u=-26, v=34.5) -> Tugboat stern
    p1_l_xz = uv_to_xz(-22.8, 34.5)
    p1_r_xz = uv_to_xz(-28.5, 34.5)
    stern_l = boat_pt(-3.3, 0.45, -7.6)
    stern_r = boat_pt(1.9, 0.45, -7.6)
    p1_l = (p1_l_xz[0], 2.22, p1_l_xz[1])
    p1_r = (p1_r_xz[0], 2.22, p1_r_xz[1])
    add_quad(bm, p1_r, stern_r, stern_l, p1_l, 7)
    # Thick underside & sides of gangway
    add_quad(bm, (p1_l[0], 1.75, p1_l[2]), p1_l, stern_l, (stern_l[0], stern_l[1] - 0.45, stern_l[2]), 2)
    add_quad(bm, (stern_r[0], stern_r[1] - 0.45, stern_r[2]), stern_r, p1_r, (p1_r[0], 1.75, p1_r[2]), 2)

    finalize_object("Collider_Harbor_CargoTugboat", bm, mat_list, parent=root)


def build_coastal_lighthouse(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Tall red-and-white striped Coastal Lighthouse at (+165, +145), y=0..32m,
    with glowing lantern dome and exterior spiral jump/ramp terrace!
    """
    bm = bmesh.new()
    mat_list = [
        mats["stone_quay"],       # 0
        mats["lighthouse_red"],   # 1
        mats["lighthouse_white"], # 2
        mats["lantern_glow"],     # 3
        mats["dark_iron"],        # 4
        mats["brass"],            # 5
        mats["wood_boardwalk"],   # 6
        mats["coastal_rock"],     # 7
        mats["ramp_stripe"],      # 8
    ]

    lx, lz = LIGHTHOUSE_X, LIGHTHOUSE_Z
    plaza_y = 2.60

    # 1. Stone headland quay platform (y = -0.5 .. 2.60)
    add_cylinder(bm, (lx, -0.5, lz), 14.5, 13.0, plaza_y + 0.5, 16, 0, cap_bottom=False, smooth=False)
    # Low stone quay rim parapet on seaward half (leaves NW causeway & ramp entries open!)
    for i in range(16):
        ang = (i / 16) * math.tau
        # Keep NW/N entry open (ang near -135 deg to -60 deg)
        deg = math.degrees(ang)
        if 205.0 <= deg <= 300.0:
            continue
        rx = lx + math.cos(ang) * 12.2
        rz = lz + math.sin(ang) * 12.2
        add_box(bm, (rx, plaza_y + 0.45, rz), (4.6, 0.9, 0.85), 0, yaw_rad=math.pi * 0.5 - ang)

    # 2. Tapered Red-and-White Striped Tower (y = 2.60 .. 25.00m, 7 crisp bands)
    tower_base_y = plaza_y
    tower_top_y = 25.00
    r_base = 4.90
    r_top = 3.05
    bands = 7
    band_h = (tower_top_y - tower_base_y) / bands
    for b in range(bands):
        y0 = tower_base_y + b * band_h
        t0 = b / bands
        t1 = (b + 1) / bands
        rb = r_base + (r_top - r_base) * t0
        rt = r_base + (r_top - r_base) * t1
        mat_idx = 1 if b % 2 == 0 else 2  # Red / White alternating stripes
        add_cylinder(bm, (lx, y0, lz), rb, rt, band_h, 16, mat_idx, cap_bottom=(b == 0), cap_top=(b == bands - 1))

    # Recessed brass porthole windows on tower
    for wy, wang in ((8.5, 0.5), (14.5, 2.6), (20.5, 4.7)):
        t = (wy - tower_base_y) / (tower_top_y - tower_base_y)
        wr = r_base + (r_top - r_base) * t + 0.12
        wx = lx + math.cos(wang) * wr
        wz = lz + math.sin(wang) * wr
        add_box(bm, (wx, wy, wz), (0.35, 1.3, 0.95), 5, yaw_rad=-wang)
        add_box(bm, (lx + math.cos(wang) * (wr + 0.08), wy, lz + math.sin(wang) * (wr + 0.08)), (0.25, 0.9, 0.65), 3, yaw_rad=-wang)

    # 3. Gallery Deck (y = 25.0 .. 25.8m)
    add_cylinder(bm, (lx, 24.75, lz), 3.10, 4.05, 0.75, 16, 0, smooth=False)
    add_cylinder(bm, (lx, 25.50, lz), 4.05, 4.05, 0.30, 16, 4, smooth=False)
    # Gallery railing posts & ring
    for i in range(12):
        ang = (i / 12) * math.tau
        px = lx + math.cos(ang) * 3.82
        pz = lz + math.sin(ang) * 3.82
        add_cylinder(bm, (px, 25.80, pz), 0.09, 0.09, 1.15, 6, 4)

    # 4. Glowing Lantern Room & Red Cupola Dome (y = 25.8 .. 32.0m)
    add_cylinder(bm, (lx, 25.80, lz), 2.75, 2.75, 0.60, 14, 1)  # Red base plinth
    add_cylinder(bm, (lx, 26.40, lz), 2.55, 2.55, 2.75, 14, 3)  # Bright glowing Fresnel lantern core!
    # Vertical crimson mullions around lantern glass
    for i in range(8):
        ang = (i / 8) * math.tau
        mx = lx + math.cos(ang) * 2.66
        mz = lz + math.sin(ang) * 2.66
        add_cylinder(bm, (mx, 26.40, mz), 0.12, 0.12, 2.75, 6, 1)
    # Lantern cornice & Crimson Dome Cupola + Brass Spire to exactly y = 32.0m
    add_cylinder(bm, (lx, 29.15, lz), 2.95, 2.85, 0.35, 14, 1)
    add_dome(bm, (lx, 29.50, lz), 2.75, 1.65, 5, 14, 1)
    add_cylinder(bm, (lx, 31.10, lz), 0.24, 0.05, 0.90, 8, 5)  # Finial tip at y = 32.00m!

    # 5. Exterior Spiral Jump / Ramp Terrace (y = 2.60 .. 15.20m)
    # Starts on NW plaza (ang = -140 deg), spirals 320 deg counter-clockwise around tower,
    # ending in an elevated launch lip facing NW/W back over the cove toward Pier 2!
    spiral_segs = 28
    ang_start = math.radians(-145.0)
    ang_sweep = math.radians(315.0)
    r_inner = 5.15
    r_outer = 9.25
    deck_thick = 0.55

    for i in range(spiral_segs):
        t0 = i / spiral_segs
        t1 = (i + 1) / spiral_segs
        a0 = ang_start + ang_sweep * t0
        a1 = ang_start + ang_sweep * t1

        # Smooth rise with a subtle launch kick on the final 4 segments
        kick0 = 1.2 * smoothstep(0.84, 1.0, t0) ** 1.6
        kick1 = 1.2 * smoothstep(0.84, 1.0, t1) ** 1.6
        y0 = plaza_y + 11.4 * t0 + kick0
        y1 = plaza_y + 11.4 * t1 + kick1

        # Slight widening at top terrace launch lip
        ro0 = r_outer + 0.8 * smoothstep(0.80, 1.0, t0)
        ro1 = r_outer + 0.8 * smoothstep(0.80, 1.0, t1)

        in0 = (lx + math.cos(a0) * r_inner, y0, lz + math.sin(a0) * r_inner)
        out0 = (lx + math.cos(a0) * ro0, y0, lz + math.sin(a0) * ro0)
        in1 = (lx + math.cos(a1) * r_inner, y1, lz + math.sin(a1) * r_inner)
        out1 = (lx + math.cos(a1) * ro1, y1, lz + math.sin(a1) * ro1)

        # Driving surface (highlight final launch lip in luminous ramp stripe!)
        top_mat = 8 if i >= spiral_segs - 3 else 6
        add_quad(bm, in0, out0, out1, in1, top_mat)
        # Underside
        add_quad(
            bm,
            (in0[0], y0 - deck_thick, in0[2]),
            (in1[0], y1 - deck_thick, in1[2]),
            (out1[0], y1 - deck_thick, out1[2]),
            (out0[0], y0 - deck_thick, out0[2]),
            0,
        )
        # Outer rim curb & stone fascia
        add_quad(bm, (out0[0], y0 - deck_thick, out0[2]), (out1[0], y1 - deck_thick, out1[2]), out1, out0, 0)
        if i < spiral_segs - 2:
            curb_h = 0.55
            c_in0 = (lx + math.cos(a0) * (ro0 - 0.38), y0 + curb_h, lz + math.sin(a0) * (ro0 - 0.38))
            c_in1 = (lx + math.cos(a1) * (ro1 - 0.38), y1 + curb_h, lz + math.sin(a1) * (ro1 - 0.38))
            c_out0 = (out0[0], y0 + curb_h, out0[2])
            c_out1 = (out1[0], y1 + curb_h, out1[2])
            add_quad(bm, out0, out1, c_out1, c_out0, 1 if i % 2 == 0 else 2)
            add_quad(bm, c_out0, c_out1, c_in1, c_in0, 0)
            add_quad(bm, c_in0, c_in1, (lx + math.cos(a1) * (ro1 - 0.38), y1, lz + math.sin(a1) * (ro1 - 0.38)), (lx + math.cos(a0) * (ro0 - 0.38), y0, lz + math.sin(a0) * (ro0 - 0.38)), 0)

        # Support pillars down to headland every 3 segments
        if i > 0 and i % 3 == 0:
            px = lx + math.cos(a0) * (ro0 - 0.8)
            pz = lz + math.sin(a0) * (ro0 - 0.8)
            add_cylinder(bm, (px, plaza_y - 0.2, pz), 0.45, 0.36, y0 - plaza_y, 7, 0)

    # Cap the launch lip end face
    a_end = ang_start + ang_sweep
    y_end = plaza_y + 11.4 + 1.2
    ro_end = r_outer + 0.8
    e_in = (lx + math.cos(a_end) * r_inner, y_end, lz + math.sin(a_end) * r_inner)
    e_out = (lx + math.cos(a_end) * ro_end, y_end, lz + math.sin(a_end) * ro_end)
    add_quad(bm, e_in, e_out, (e_out[0], y_end - deck_thick, e_out[2]), (e_in[0], y_end - deck_thick, e_in[2]), 8)

    # Rugged coastal breakwater boulders ringing the headland waterline
    boulder_specs = [
        (14.5, 0.35, 3.4, 2.4),
        (15.2, 1.05, 3.8, 2.8),
        (14.8, 1.85, 3.2, 2.3),
        (14.6, 2.55, 3.6, 2.5),
        (15.0, 3.30, 3.0, 2.1),
        (14.4, 5.75, 3.5, 2.6),
    ]
    for br, bang, b_rad, b_h in boulder_specs:
        bx = lx + math.cos(bang) * br
        bz = lz + math.sin(bang) * br
        add_cylinder(bm, (bx, -0.4, bz), b_rad, b_rad * 0.52, b_h, 6, 7, cap_bottom=False, smooth=False)

    finalize_object("Collider_Harbor_CoastalLighthouse", bm, mat_list, parent=root)


def _add_corrugated_container(
    bm: bmesh.types.BMesh,
    center: tuple[float, float, float],
    length: float,
    width: float,
    height: float,
    yaw_rad: float,
    mat_body: int,
    mat_trim: int,
) -> None:
    """Add a shipping container with subtle ribbed corrugation bands & corner posts."""
    add_box(bm, center, (width, height, length), mat_body, yaw_rad=yaw_rad)
    # 3 subtle exterior steel rib bands for crisp silhouette readability
    cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
    for frac in (-0.30, 0.0, 0.30):
        lz = length * frac
        rx = center[0] + lz * sy_
        rz = center[2] + lz * cy
        add_box(bm, (rx, center[1], rz), (width + 0.16, height * 0.86, 0.34), mat_trim, yaw_rad=yaw_rad)


def build_container_stunt_yard(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Colorful stacked shipping containers forming a 3-tier step-up rooftop stunt path!"""
    bm = bmesh.new()
    mat_list = [
        mats["container_red"],    # 0
        mats["container_blue"],   # 1
        mats["container_yellow"], # 2
        mats["container_teal"],   # 3
        mats["container_orange"], # 4
        mats["dark_iron"],        # 5
        mats["steel_frame"],      # 6
        mats["ramp_stripe"],      # 7
    ]

    yaw_ne = math.radians(135.0)  # local +Z = (sin 135, cos 135) points along +u (NE along shoreline)
    base_y = 2.14
    ch = 2.60  # single container height
    cw = 3.20  # single container width

    # --- TIER 1 (u = -10, v = -14, roof y = 4.80m): Double-wide Coral Red + Teal ---
    for dv_off, m_idx in ((-1.75, 0), (1.75, 3)):
        x, z = uv_to_xz(-10.0, -14.0 + dv_off)
        _add_corrugated_container(bm, (x, base_y + ch * 0.5, z), 11.5, cw, ch, yaw_ne, m_idx, 5)
    # Roof bridge slab unifying Tier 1 double-wide into one smooth 6.8m runway
    t1x, t1z = uv_to_xz(-10.0, -14.0)
    add_box(bm, (t1x, base_y + ch + 0.08, t1z), (6.9, 0.18, 11.6), 6, yaw_rad=yaw_ne)

    # Entry Cargo Ramp 0 -> 1 (u = -22..-15.8, climbs y = 2.20 -> 4.85m)
    r01x, r01z = uv_to_xz(-19.8, -14.0)
    add_wedge_ramp(bm, (r01x, base_y + ch * 0.5, r01z), (6.4, ch + 0.12, 8.2), 6, 7, yaw_rad=yaw_ne)

    # --- TIER 2 (u = +8, v = -14, roof y = 7.40m): 2-High Cobalt Blue & Sunshine Yellow ---
    for level, mats_pair in ((0, (1, 0)), (1, (2, 1))):
        ly = base_y + ch * (level + 0.5)
        for dv_off, m_idx in ((-1.75, mats_pair[0]), (1.75, mats_pair[1])):
            x, z = uv_to_xz(8.0, -14.0 + dv_off)
            _add_corrugated_container(bm, (x, ly, z), 11.5, cw, ch, yaw_ne, m_idx, 5)
    t2x, t2z = uv_to_xz(8.0, -14.0)
    add_box(bm, (t2x, base_y + ch * 2.0 + 0.08, t2z), (6.9, 0.18, 11.6), 6, yaw_rad=yaw_ne)

    # Step-Up Bridge Ramp 1 -> 2 (u = -4.2..+2.2, climbs y = 4.85 -> 7.45m)
    r12x, r12z = uv_to_xz(-1.0, -14.0)
    add_wedge_ramp(bm, (r12x, base_y + ch * 1.5, r12z), (6.2, ch + 0.12, 6.8), 6, 7, yaw_rad=yaw_ne)

    # --- TIER 3 SUMMIT (u = +24, v = -14, roof y = 10.00m): 3-High Tangerine Summit ---
    for level, mats_pair in ((0, (3, 1)), (1, (0, 3)), (2, (4, 2))):
        ly = base_y + ch * (level + 0.5)
        for dv_off, m_idx in ((-1.75, mats_pair[0]), (1.75, mats_pair[1])):
            x, z = uv_to_xz(24.0, -14.0 + dv_off)
            _add_corrugated_container(bm, (x, ly, z), 10.5, cw, ch, yaw_ne, m_idx, 5)
    t3x, t3z = uv_to_xz(24.0, -14.0)
    add_box(bm, (t3x, base_y + ch * 3.0 + 0.08, t3z), (6.9, 0.18, 10.6), 6, yaw_rad=yaw_ne)

    # Step-Up Bridge Ramp 2 -> 3 (u = +13.7..+18.8, climbs y = 7.45 -> 10.05m)
    r23x, r23z = uv_to_xz(16.3, -14.0)
    add_wedge_ramp(bm, (r23x, base_y + ch * 2.5, r23z), (6.0, ch + 0.12, 5.4), 6, 7, yaw_rad=yaw_ne)

    # Side accent container stacks framing the inland harbor yard (clear of roads & crane legs!)
    accent_stacks = [
        (-19.0, -26.5, 0, 2, math.radians(15.0)),
        (10.0, -31.0, 3, 4, math.radians(52.0)),
        (29.0, -26.5, 1, 2, math.radians(38.0)),
    ]
    for au, av, m0, m1, ayaw in accent_stacks:
        ax, az = uv_to_xz(au, av)
        gy = max(2.0, beach_height(ax, az) - 0.15)
        _add_corrugated_container(bm, (ax, gy + ch * 0.5, az), 9.5, 3.1, ch, ayaw, m0, 5)
        _add_corrugated_container(bm, (ax, gy + ch * 1.5, az), 9.2, 3.0, ch, ayaw + 0.08, m1, 5)

    finalize_object("Collider_Harbor_ContainerStuntYard", bm, mat_list, parent=root)


def build_harbor_crane_arches(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """3 iconic Harbor Portal Crane Arches straddling Pier 2 and the Container Yard."""
    bm = bmesh.new()
    mat_list = [
        mats["crane_orange"],   # 0
        mats["crane_yellow"],   # 1
        mats["dark_iron"],      # 2
        mats["window_glass"],   # 3
        mats["lighthouse_white"],  # 4
    ]

    def add_crane_arch(
        u_pos: float,
        v_pos: float,
        span_w: float,
        clear_h: float,
        yaw_rad: float,
        mat_primary: int,
        mat_accent: int,
        boom_overhang: float = 7.5,
    ) -> None:
        cx, cz = uv_to_xz(u_pos, v_pos)
        base_y = max(2.20, beach_height(cx, cz))
        cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)

        def pt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (cx + lx * cy + lz * sy_, base_y + ly, cz - lx * sy_ + lz * cy)

        hs = span_w * 0.5
        leg_dz = 2.6

        # Twin A-frame portal legs on left (-hs) and right (+hs)
        for side in (-1.0, 1.0):
            sx = side * hs
            # Lower longitudinal bogie sill
            add_box(bm, pt(sx, 0.55, 0.0), (1.35, 1.1, 6.4), 2, yaw_rad=yaw_rad)
            # Front & back angled legs meeting at top portal beam
            add_beam_between(bm, pt(sx, 0.9, -leg_dz), pt(sx * 0.92, clear_h, -0.5), 0.42, 6, mat_primary)
            add_beam_between(bm, pt(sx, 0.9, +leg_dz), pt(sx * 0.92, clear_h, +0.5), 0.42, 6, mat_primary)
            # Horizontal mid-tie strut
            add_beam_between(bm, pt(sx, clear_h * 0.48, -1.65), pt(sx, clear_h * 0.48, +1.65), 0.24, 6, mat_accent)
            # Corner knee brace to overhead beam
            add_beam_between(bm, pt(sx * 0.95, clear_h - 2.6, 0.0), pt(sx * 0.65, clear_h, 0.0), 0.26, 6, mat_accent)

        # Top main portal arch girder + cantilevered cargo boom
        add_box(bm, pt(0.0, clear_h + 0.55, 0.0), (span_w + boom_overhang, 1.35, 1.75), mat_primary, yaw_rad=yaw_rad)
        # Upper truss apex & tension stays
        apex = pt(0.0, clear_h + 4.0, 0.0)
        add_box(bm, pt(0.0, clear_h + 2.4, 0.0), (1.1, 3.2, 1.1), mat_accent, yaw_rad=yaw_rad)
        add_beam_between(bm, apex, pt(-hs - boom_overhang * 0.45, clear_h + 1.0, 0.0), 0.16, 5, 2)
        add_beam_between(bm, apex, pt(+hs + boom_overhang * 0.45, clear_h + 1.0, 0.0), 0.16, 5, 2)

        # Operator trolley cab suspended off-center (still high above driving lane!)
        cab_x = hs * 0.45
        add_box(bm, pt(cab_x, clear_h - 1.1, 0.0), (2.4, 1.8, 2.2), mat_accent, yaw_rad=yaw_rad)
        add_box(bm, pt(cab_x, clear_h - 1.1, 1.05), (1.9, 1.0, 0.2), 3, yaw_rad=yaw_rad)

    # 2 Grand Gantry Crane Arches straddling Central Pier 2 (14.8m span > 13m pier, 12.2m clearance!)
    yaw_pier = math.radians(45.0)
    add_crane_arch(0.0, 6.5, span_w=14.8, clear_h=12.2, yaw_rad=yaw_pier, mat_primary=0, mat_accent=1, boom_overhang=8.0)
    add_crane_arch(0.0, 20.5, span_w=14.8, clear_h=12.2, yaw_rad=yaw_pier, mat_primary=1, mat_accent=0, boom_overhang=8.0)

    # 1 Yard Gantry Crane Arch spanning over Container Tier 2 & Stunt Path
    yaw_yard = math.radians(135.0)
    add_crane_arch(8.0, -14.0, span_w=13.6, clear_h=13.5, yaw_rad=yaw_yard, mat_primary=0, mat_accent=4, boom_overhang=5.0)

    finalize_object("Collider_Harbor_CraneArches", bm, mat_list, parent=root)


def build_harbor_welcome_arch(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Sunny maritime welcome gate on the NW City-to-Harbor coastal approach."""
    bm = bmesh.new()
    mat_list = [
        mats["lighthouse_white"],  # 0
        mats["container_teal"],    # 1
        mats["lighthouse_red"],    # 2
        mats["lantern_glow"],      # 3
        mats["stone_quay"],        # 4
    ]

    cx, cz = uv_to_xz(-4.0, -44.0)
    gy = beach_height(cx, cz)
    yaw_se = math.radians(45.0)
    cy, sy_ = math.cos(yaw_se), math.sin(yaw_se)

    def pt(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        return (cx + lx * cy + lz * sy_, gy + ly, cz - lx * sy_ + lz * cy)

    span = 16.5
    for side in (-1.0, 1.0):
        sx = side * (span * 0.5)
        add_cylinder(bm, pt(sx, -0.5, 0.0), 1.35, 1.05, 2.0, 8, 4)
        add_cylinder(bm, pt(sx, 1.5, 0.0), 0.95, 0.72, 7.6, 10, 0)
        add_cylinder(bm, pt(sx, 5.2, 0.0), 0.90, 0.85, 1.3, 10, 2)
        add_cylinder(bm, pt(sx, 9.1, 0.0), 0.78, 0.78, 1.1, 10, 3)
        add_dome(bm, pt(sx, 10.2, 0.0), 0.88, 0.85, 4, 10, 2)

    # Overhead coastal signboard arch beam (plenty of clearance: 8.6m!)
    add_box(bm, pt(0.0, 8.8, 0.0), (span + 1.2, 1.8, 1.2), 1, yaw_rad=yaw_se)
    add_box(bm, pt(0.0, 9.85, 0.0), (span * 0.72, 0.65, 1.35), 2, yaw_rad=yaw_se)
    add_box(bm, pt(0.0, 8.8, 0.64), (span * 0.68, 0.95, 0.14), 0, yaw_rad=yaw_se)
    add_box(bm, pt(0.0, 8.8, -0.64), (span * 0.68, 0.95, 0.14), 0, yaw_rad=yaw_se)

    finalize_object("Collider_Harbor_WelcomeArch", bm, mat_list, parent=root)


def build_gameplay_nodes(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Build named BoostPad_Harbor_*, Ramp_Harbor_*, Rail_Harbor_*, PatchSpawn_Harbor_* nodes."""
    # 1. Boost Pads (3)
    boost_mats = [mats["dark_iron"], mats["boost_glow"], mats["crane_yellow"]]
    for pad in BOOST_PADS:
        bm = bmesh.new()
        sx, sy, sz = pad["size"]
        yaw_rad = math.radians(pad["yaw_deg"])
        add_box(bm, (0.0, 0.0, 0.0), (sx, sy, sz), 0, yaw_rad=yaw_rad)
        add_box(bm, (0.0, sy * 0.35, 0.0), (sx * 0.82, sy * 0.75, sz * 0.86), 1, yaw_rad=yaw_rad)
        # 3 luminous directional chevron bars
        cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
        for k in (-1, 0, 1):
            lz = k * sz * 0.25
            add_box(bm, (lz * sy_, sy * 0.80, lz * cy), (sx * 0.64, sy * 0.32, sz * 0.13), 2, yaw_rad=yaw_rad)
        finalize_object(pad["id"], bm, boost_mats, parent=root, location_gltf=tuple(pad["position"]))

    # 2. Launch Ramps (2)
    ramp_mats = [mats["steel_frame"], mats["ramp_stripe"], mats["boost_glow"]]
    for ramp in RAMPS:
        bm = bmesh.new()
        sx, sy, sz = ramp["size"]
        yaw_rad = math.radians(ramp["yaw_deg"])
        if ramp["id"] == "Ramp_Harbor_01":
            # Full steel & glowing launch ramp at seaward tip of Pier 2
            add_wedge_ramp(bm, (0.0, 0.0, 0.0), (sx, sy, sz), 0, 1, yaw_rad=yaw_rad)
            # Glowing launch edge strip along top lip
            cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
            lz = sz * 0.44
            add_box(bm, (lz * sy_, sy * 0.48, lz * cy), (sx * 0.88, 0.22, 0.85), 2, yaw_rad=yaw_rad)
        else:
            # Tugboat deck luminous launch chevrons overlay (matches tilted tugboat deck!)
            pitch_rad = math.radians(10.5)
            cy, sy_ = math.cos(yaw_rad), math.sin(yaw_rad)
            cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
            for k in (-1, 0, 1):
                lz = k * 3.4
                py = lz * sp - 0.15
                pz = lz * cp
                add_box(bm, (pz * sy_, py, pz * cy), (4.4, 0.16, 1.15), 2 if k == 1 else 1, yaw_rad=yaw_rad, pitch_rad=pitch_rad)
        finalize_object(ramp["id"], bm, ramp_mats, parent=root, location_gltf=tuple(ramp["position"]))

    # 3. Sweeping Harbor Boardwalk & Pier Grind Rail
    rail_mats = [mats["rail_glow"], mats["dark_iron"], mats["crane_yellow"]]
    for rail in RAILS:
        bm = bmesh.new()
        ctrl = [tuple(p) for p in rail["points"]]
        pts = sample_open_spline(ctrl, subdivs=8)
        n = len(pts)
        radius = 0.28
        rad_segs = 8
        rings_v: list[list[bmesh.types.BMVert]] = []

        for i in range(n):
            p_prev = pts[max(0, i - 1)]
            p_next = pts[min(n - 1, i + 1)]
            tx, ty, tz = p_next[0] - p_prev[0], p_next[1] - p_prev[1], p_next[2] - p_prev[2]
            tl = math.sqrt(tx * tx + ty * ty + tz * tz) or 1.0
            tx, ty, tz = tx / tl, ty / tl, tz / tl
            # side = normalize(cross(tang, (0,1,0)))
            sx, sy_, sz = -tz, 0.0, tx
            sl = math.hypot(sx, sz) or 1.0
            sx, sz = sx / sl, sz / sl
            # up = cross(side, tang)
            ux = -sz * ty
            uy = sz * tx - sx * tz
            uz = sx * ty

            ring: list[bmesh.types.BMVert] = []
            for k in range(rad_segs):
                ang = (k / rad_segs) * math.tau
                ca, sa = math.cos(ang), math.sin(ang)
                px = pts[i][0] + (sx * ca + ux * sa) * radius
                py = pts[i][1] + (sy_ * ca + uy * sa) * radius
                pz = pts[i][2] + (sz * ca + uz * sa) * radius
                ring.append(bm.verts.new(g2b(px, py, pz)))
            rings_v.append(ring)

        for i in range(n - 1):
            r0, r1 = rings_v[i], rings_v[i + 1]
            for k in range(rad_segs):
                k2 = (k + 1) % rad_segs
                f = bm.faces.new((r0[k], r1[k], r1[k2], r0[k2]))
                f.material_index = 0 if k % 2 == 0 else 2
                f.smooth = True

        # Grounded steel support stanchions at each control point
        for cp in ctrl:
            gy = max(-0.4, beach_height(cp[0], cp[2]))
            add_cylinder(bm, (cp[0], gy, cp[2]), 0.24, 0.18, cp[1] - gy - 0.15, 7, 1)
            add_cylinder(bm, (cp[0], cp[1] - 0.35, cp[2]), 0.36, 0.36, 0.22, 8, 2)

        finalize_object(rail["id"], bm, rail_mats, parent=root)

    # 4. Coastal Item Spawn Anchor Markers (PatchSpawn_Harbor_01..14)
    spawn_mats = [mats["spawn_ring"], mats["dark_iron"], mats["boost_glow"]]
    for sp in ITEM_SPAWNS:
        bm = bmesh.new()
        is_pad = sp["category"] == "machine_pad"
        r_outer = 1.65 if is_pad else 0.78
        h = 0.16 if is_pad else 0.10
        add_cylinder(bm, (0.0, -0.45 if not is_pad else -0.10, 0.0), r_outer, r_outer * 0.92, h, 10, 1)
        add_cylinder(
            bm,
            (0.0, (-0.45 if not is_pad else -0.10) + h, 0.0),
            r_outer * 0.78,
            r_outer * 0.72,
            0.08,
            10,
            2 if is_pad else 0,
        )
        finalize_object(sp["id"], bm, spawn_mats, parent=root, location_gltf=tuple(sp["position"]))


def build_palm_trees(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """16 stylized seaside palm trees dotting the golden sandy beach & dunes."""
    bm = bmesh.new()
    mat_list = [mats["palm_trunk"], mats["palm_frond"], mats["wood_piling"]]

    # (u, v, height, lean_angle_deg, lean_amount)
    palms = [
        (-46.0, -22.0, 9.2, 35.0, 1.8),
        (-38.0, -34.0, 10.4, 110.0, 2.0),
        (-34.0, -18.0, 8.6, -20.0, 1.5),
        (-28.0, -40.0, 11.0, 75.0, 2.2),
        (-18.0, -38.0, 9.4, 145.0, 1.7),
        (-12.0, -46.0, 10.2, 20.0, 1.9),
        (4.0, -42.0, 9.8, -55.0, 1.8),
        (16.0, -38.0, 10.6, 85.0, 2.1),
        (26.0, -40.0, 9.0, 160.0, 1.6),
        (36.0, -30.0, 10.0, 40.0, 1.9),
        (42.0, -18.0, 8.8, -30.0, 1.6),
        (46.0, -6.0, 9.5, 125.0, 1.8),
        (-44.0, 2.0, 8.5, 65.0, 1.5),
        (-36.0, -4.0, 9.1, 15.0, 1.4),
        (38.0, -4.0, 9.3, -75.0, 1.5),
        # Lighthouse headland accent palm
        (4.0, 41.5, 8.4, 210.0, 1.6),
    ]

    for idx, (pu, pv, h, lean_deg, lean) in enumerate(palms):
        if idx == len(palms) - 1:
            px, pz = LIGHTHOUSE_X - 10.6, LIGHTHOUSE_Z + 6.4
            py = 2.45
        else:
            px, pz = uv_to_xz(pu, pv)
            py = max(0.2, beach_height(px, pz) - 0.25)

        lean_rad = math.radians(lean_deg)
        lx_dir, lz_dir = math.cos(lean_rad), math.sin(lean_rad)

        # Curved 5-segment trunk
        segs = 5
        pts: list[tuple[float, float, float]] = []
        for s in range(segs + 1):
            t = s / segs
            curve = (t * t) * lean
            pts.append((px + lx_dir * curve, py + h * t, pz + lz_dir * curve))
        for s in range(segs):
            r0 = 0.42 * (1.0 - 0.50 * (s / segs))
            add_beam_between(bm, pts[s], pts[s + 1], r0, 6, 0, smooth=True)

        # Crown at top of trunk
        cx, cy_top, cz = pts[-1]
        # 3 coconuts under fronds
        for c_i in range(3):
            c_ang = (c_i / 3.0) * math.tau + idx
            add_dome(
                bm,
                (cx + math.cos(c_ang) * 0.38, cy_top - 0.42, cz + math.sin(c_ang) * 0.38),
                0.24,
                0.30,
                2,
                6,
                2,
            )

        # 6 arching tropical palm fronds
        fronds = 6
        for f_i in range(fronds):
            ang = (f_i / fronds) * math.tau + (idx * 0.47)
            fx, fz = math.cos(ang), math.sin(ang)
            sx, sz = -fz, fx
            frond_len = 3.8 + 0.4 * ((f_i + idx) % 2)

            p0 = (cx, cy_top, cz)
            p1 = (cx + fx * frond_len * 0.38, cy_top + 0.95, cz + fz * frond_len * 0.38)
            p2 = (cx + fx * frond_len * 0.78, cy_top + 0.35, cz + fz * frond_len * 0.78)
            p3 = (cx + fx * frond_len, cy_top - 0.95, cz + fz * frond_len)

            w1 = 0.75
            w2 = 0.62
            add_quad(
                bm,
                (p0[0] - sx * 0.18, p0[1], p0[2] - sz * 0.18),
                (p1[0] - sx * w1, p1[1] - 0.12, p1[2] - sz * w1),
                (p1[0] + sx * w1, p1[1] - 0.12, p1[2] + sz * w1),
                (p0[0] + sx * 0.18, p0[1], p0[2] + sz * 0.18),
                1,
            )
            add_quad(
                bm,
                (p1[0] - sx * w1, p1[1] - 0.12, p1[2] - sz * w1),
                (p2[0] - sx * w2, p2[1] - 0.15, p2[2] - sz * w2),
                (p2[0] + sx * w2, p2[1] - 0.15, p2[2] + sz * w2),
                (p1[0] + sx * w1, p1[1] - 0.12, p1[2] + sz * w1),
                1,
            )
            add_tri(
                bm,
                (p2[0] - sx * w2, p2[1] - 0.15, p2[2] - sz * w2),
                p3,
                (p2[0] + sx * w2, p2[1] - 0.15, p2[2] + sz * w2),
                1,
            )

    finalize_object("Decor_Harbor_PalmTrees", bm, mat_list, parent=root)


def build_beach_umbrellas_and_props(root: bpy.types.Object, mats: dict[str, bpy.types.Material]) -> None:
    """Bright striped beach umbrellas, loungers, lifeguard watchtower, boardwalk lamps, crates & buoys."""
    bm = bmesh.new()
    mat_list = [
        mats["umbrella_coral"],    # 0
        mats["umbrella_white"],    # 1
        mats["umbrella_cyan"],     # 2
        mats["umbrella_sun"],      # 3
        mats["wood_boardwalk"],    # 4
        mats["wood_crate"],        # 5
        mats["lighthouse_red"],    # 6
        mats["lantern_glow"],      # 7
        mats["dark_iron"],         # 8
    ]

    # 1. Bright Striped Beach Umbrellas + Towels (10 sets across sunny sand)
    umbrella_spots = [
        (-40.0, -24.0, 0),
        (-33.0, -29.0, 2),
        (-24.0, -34.0, 3),
        (-16.0, -32.0, 0),
        (12.0, -34.0, 2),
        (20.0, -32.0, 3),
        (30.0, -34.0, 0),
        (36.0, -22.0, 2),
        (-36.0, -10.0, 3),
        (39.0, -12.0, 0),
    ]
    for idx, (uu, uv, col_mat) in enumerate(umbrella_spots):
        ux, uz = uv_to_xz(uu, uv)
        uy = max(0.3, beach_height(ux, uz) - 0.08)
        pole_h = 2.75
        tilt_ang = (idx * 0.8) % math.tau
        tx = ux + math.cos(tilt_ang) * 0.35
        tz = uz + math.sin(tilt_ang) * 0.35
        # Tilted wooden pole
        add_beam_between(bm, (ux, uy, uz), (tx, uy + pole_h, tz), 0.07, 6, 4)
        # 8-segment scalloped alternating-color canopy
        segs = 8
        rad = 2.15
        apex = (tx, uy + pole_h + 0.42, tz)
        rim_y = uy + pole_h - 0.28
        for s in range(segs):
            a0 = (s / segs) * math.tau
            a1 = ((s + 1) / segs) * math.tau
            p0 = (tx + math.cos(a0) * rad, rim_y, tz + math.sin(a0) * rad)
            p1 = (tx + math.cos(a1) * rad, rim_y, tz + math.sin(a1) * rad)
            add_tri(bm, p0, p1, apex, col_mat if s % 2 == 0 else 1)
        # Bright beach towel resting on sand beside umbrella
        add_box(bm, (ux + 1.35, uy + 0.08, uz + 0.55), (1.15, 0.08, 2.35), col_mat, yaw_rad=math.radians(135.0))

    # 2. Classic Coastal Lifeguard Watchtower on the West Golden Beach
    lgx, lgz = uv_to_xz(-31.0, -19.0)
    lgy = max(0.5, beach_height(lgx, lgz) - 0.15)
    yaw_se = math.radians(135.0)
    for sx in (-1.35, 1.35):
        for sz in (-1.35, 1.35):
            add_cylinder(bm, (lgx + sx, lgy, lgz + sz), 0.16, 0.14, 3.3, 6, 4)
    add_box(bm, (lgx, lgy + 3.4, lgz), (3.8, 0.32, 3.8), 4, yaw_rad=yaw_se)
    add_box(bm, (lgx, lgy + 4.7, lgz), (2.7, 2.3, 2.7), 1, yaw_rad=yaw_se)
    add_box(bm, (lgx, lgy + 6.05, lgz), (3.5, 0.35, 3.5), 6, yaw_rad=yaw_se)
    add_dome(bm, (lgx, lgy + 6.2, lgz), 1.65, 0.9, 3, 8, 6)

    # 3. Harbor Boardwalk Warm Lamp Posts (placed strictly between piers so entrances stay clear!)
    for lu in (-40.0, -34.0, -17.0, -11.0, 11.0, 17.0, 34.0, 40.0):
        lv = shore_v(lu) - 4.2 + 4.1
        lx, lz = uv_to_xz(lu, lv)
        add_cylinder(bm, (lx, 2.20, lz), 0.16, 0.10, 4.4, 6, 8)
        add_cylinder(bm, (lx, 6.60, lz), 0.36, 0.32, 0.65, 8, 7)
        add_dome(bm, (lx, 7.25, lz), 0.44, 0.32, 3, 8, 8)

    # 4. Dockside Wooden Crates & Cargo Stacks
    crate_clusters = [
        (-28.5, 6.0, 2.20),
        (-23.5, 18.0, 2.20),
        (21.5, 8.0, 2.20),
        (26.5, 22.0, 2.20),
        (-16.0, -6.5, 2.20),
    ]
    for cu, cv, cy_base in crate_clusters:
        cx, cz = uv_to_xz(cu, cv)
        add_box(bm, (cx, cy_base + 0.65, cz), (1.35, 1.30, 1.35), 5, yaw_rad=math.radians(40.0))
        add_box(bm, (cx + 1.3, cy_base + 0.55, cz - 0.4), (1.10, 1.10, 1.10), 5, yaw_rad=math.radians(62.0))
        add_box(bm, (cx + 0.45, cy_base + 1.72, cz - 0.15), (1.05, 1.00, 1.05), 5, yaw_rad=math.radians(52.0))

    # 5. Red-and-White Floating Cove Channel Buoys
    buoy_spots = [
        (-40.0, 24.0),
        (-34.0, 48.0),
        (-8.0, 56.0),
        (28.0, 48.0),
        (44.0, 22.0),
    ]
    for bu, bv in buoy_spots:
        bx, bz = uv_to_xz(bu, bv)
        add_cylinder(bm, (bx, -0.1, bz), 1.15, 0.85, 0.85, 10, 6)
        add_cylinder(bm, (bx, 0.75, bz), 0.75, 0.42, 0.95, 10, 1)
        add_cylinder(bm, (bx, 1.70, bz), 0.32, 0.32, 0.50, 8, 7)

    finalize_object("Decor_Harbor_BeachProps", bm, mat_list, parent=root)


# ---------------------------------------------------------------------------
# Export, Manifest Writer, and Strict GLB Validation
# ---------------------------------------------------------------------------


def write_manifest(path: Path) -> None:
    manifest: dict[str, Any] = {
        "id": "harbor",
        "name": "Sunport Coastal Harbor & Beach",
        "model": "models/biomes/harbor_district.glb",
        "center": [HARBOR_CX, 0.0, HARBOR_CZ],
        "radius": HARBOR_RADIUS,
        "elevation_range": [0.0, LIGHTHOUSE_HEIGHT],
        "boost_pads": BOOST_PADS,
        "ramps": RAMPS,
        "rails": RAILS,
        "item_spawns": ITEM_SPAWNS,
        "updrafts": UPDRAFTS,
        "landmarks": LANDMARKS,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def build_harbor_biome() -> bpy.types.Object:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = create_materials()

    root = bpy.data.objects.new("Harbor_District", None)
    bpy.context.scene.collection.objects.link(root)

    build_beach_terrain(root, mats)
    build_cove_water(root, mats)
    build_boardwalk(root, mats)
    build_shipping_piers(root, mats)
    build_cargo_tugboat(root, mats)
    build_coastal_lighthouse(root, mats)
    build_container_stunt_yard(root, mats)
    build_harbor_crane_arches(root, mats)
    build_harbor_welcome_arch(root, mats)
    build_gameplay_nodes(root, mats)
    build_palm_trees(root, mats)
    build_beach_umbrellas_and_props(root, mats)

    return root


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


def validate_glb(glb_path: Path) -> dict[str, Any]:
    data = glb_path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total_len != len(data):
        raise AssertionError(f"Invalid GLB header for {glb_path}")

    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise AssertionError("Missing JSON chunk")
    doc = json.loads(data[20 : 20 + json_len].decode("utf-8"))

    scenes = doc.get("scenes", [])
    if not scenes or not scenes[0].get("nodes"):
        raise AssertionError("GLB missing valid scenes[0] with nodes")

    accessors = doc.get("accessors", [])
    buffer_views = doc.get("bufferViews", [])
    meshes = doc.get("meshes", [])
    nodes = doc.get("nodes", [])
    materials = doc.get("materials", [])

    bin_len, bin_type = struct.unpack_from("<I4s", data, 20 + json_len)
    if bin_type != b"BIN\x00":
        raise AssertionError("Missing BIN chunk")
    bin_bytes = data[20 + json_len + 8 : 20 + json_len + 8 + bin_len]

    total_tris = 0
    for mesh in meshes:
        for prim in mesh.get("primitives", []):
            idx_acc = accessors[prim["indices"]]
            total_tris += idx_acc["count"] // 3

    # Verify upward-facing normals on open terrain & water surfaces
    for surf_name in ("Collider_Harbor_BeachTerrain", "Decor_Harbor_CoveWater"):
        surf_node = next((n for n in nodes if n.get("name") == surf_name), None)
        if surf_node is None or "mesh" not in surf_node:
            raise AssertionError(f"Missing surface node: {surf_name}")
        ny_sum = 0.0
        n_cnt = 0
        for prim in meshes[surf_node["mesh"]].get("primitives", []):
            na = accessors[prim["attributes"]["NORMAL"]]
            nbv = buffer_views[na["bufferView"]]
            noff = nbv.get("byteOffset", 0) + na.get("byteOffset", 0)
            nvals = struct.unpack_from(f"<{na['count'] * 3}f", bin_bytes, noff)
            for i in range(1, len(nvals), 3):
                ny_sum += nvals[i]
                n_cnt += 1
        avg_ny = ny_sum / max(1, n_cnt)
        if avg_ny < 0.8:
            raise AssertionError(f"{surf_name} normals inverted (avg Y={avg_ny:.3f})")

    node_names = [n.get("name", "") for n in nodes]
    for prefix in (
        "Collider_Harbor_",
        "BoostPad_Harbor_",
        "Ramp_Harbor_",
        "Rail_Harbor_",
        "PatchSpawn_Harbor_",
    ):
        if not any(name.startswith(prefix) for name in node_names):
            raise AssertionError(f"Missing required node prefix: {prefix}")

    if total_tris >= 25_000:
        raise AssertionError(f"Triangle budget exceeded: {total_tris} >= 25000")
    if len(data) >= 800 * 1024:
        raise AssertionError(f"File size budget exceeded: {len(data)} bytes >= 800 KB")

    return {
        "bytes": len(data),
        "triangles": total_tris,
        "nodes": len(nodes),
        "meshes": len(meshes),
        "materials": len(materials),
        "scenes": len(scenes),
    }


def main() -> None:
    build_harbor_biome()
    export_glb(GLB_OUTPUT_PATH)
    write_manifest(MANIFEST_OUTPUT_PATH)
    stats = validate_glb(GLB_OUTPUT_PATH)
    print(
        f"[OK] Exported {GLB_OUTPUT_PATH.relative_to(REPO_ROOT)} "
        f"({stats['bytes']:,} bytes | {stats['triangles']:,} tris | "
        f"{stats['nodes']} nodes | {stats['meshes']} meshes | {stats['materials']} mats | "
        f"scenes={stats['scenes']})"
    )
    print(f"[OK] Wrote {MANIFEST_OUTPUT_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
