"""Generate Starstride's Mega Island region: Emerald Meadow Hills & Windmill Farms.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_meadows.py

Exports:
    assets/models/mega/meadows.glb
    tools/mega_island/meadows.json

Shared Mega-Island Contract (glTF +Y up, 1 unit = 1 m, North = -Z, East = +X):
    - Imports terrain_height, coast_radius, and GARAGE_ANCHORS from mega_field.py.
    - NO circular ground pad: every structure is planted directly onto
      terrain_height(x, z) with deep buried foundation skirts so no corner floats.
    - Region center: (0, +520), rolling sunny hills bridging Western Canyon & Harbor.
    - Landmarks & features:
        * 3 Giant Kirby-Style Hilltop Windmills (30-36 m tall) atop (-95, 545),
          (110, 525), and (0, 610) with huge colorful sail blades & wind-tunnel drafts.
        * Barn-Hangar Secret Country Garage at (55, 485) (meadows_barn_hangar):
          vaulted red-and-cream gambrel mega-barn, giant flung-open double doors,
          3 glowing turntable machine bays, hay-loft upper jump deck, farm silo,
          and rear tractor-ramp roof launch.
        * 7-Arch Pastel Stone Viaduct Bridge sweeping across the meadow valley.
        * 5 Giant Colorful Star-Flower Arches & terrain-hugging Manicured Hedgerow Maze.
        * Southern Coastal Cliff Mega Launch Ramp overlooking the turquoise sea.
        * Meadows Star Launch Cannon aimed straight back into Downtown (0, 0).
        * 2 Sweeping Hilltop Clover-Loop Grind Rails (Rail_MegaMeadows_*).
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

# Ensure sibling mega_field.py is importable when launched via Blender.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import GARAGE_ANCHORS, coast_radius, terrain_height  # noqa: E402

# ---------------------------------------------------------------------------
# Output Paths & Region Constants (glTF +Y up)
# ---------------------------------------------------------------------------

REPO_ROOT = SCRIPT_DIR.parent.parent
GLB_OUTPUT_PATH = REPO_ROOT / "assets" / "models" / "mega" / "meadows.glb"
MANIFEST_OUTPUT_PATH = SCRIPT_DIR / "meadows.json"

REGION_ID = "meadows"
REGION_NAME = "Emerald Meadow Hills & Windmill Farms"
MEADOWS_CX = 0.0
MEADOWS_CZ = 520.0
MEADOWS_RADIUS = 220.0

BARN_X, BARN_Z, _BARN_BIOME = GARAGE_ANCHORS["meadows_barn_hangar"]
BARN_GROUND_Y = terrain_height(BARN_X, BARN_Z)
BARN_FLOOR_Y = round(BARN_GROUND_Y + 0.35, 2)  # Solid terraced barn slab just above hill center

WINDMILL_SPECS: list[dict[str, Any]] = [
    {
        "id": "west_windmill",
        "node_id": "Windmill_West",
        "name": "Breeze Crown Hilltop Windmill",
        "x": -95.0,
        "z": 545.0,
        "height": 34.0,
        "base_r": 7.2,
        "top_r": 4.5,
        "blade_len": 15.5,
        "face_yaw_deg": 42.0,  # Faces NE toward central meadow & barn
        "roof_mat": "windmill_roof_blue",
        "sail_mats": ("sail_gold", "sail_cyan"),
        "updraft_id": "Updraft_MegaMeadows_WestWindmill",
        "boost_id": "BoostPad_MegaMeadows_WestWindDraft",
    },
    {
        "id": "east_windmill",
        "node_id": "Windmill_East",
        "name": "Sunpetal Hilltop Windmill",
        "x": 110.0,
        "z": 525.0,
        "height": 36.0,
        "base_r": 7.5,
        "top_r": 4.7,
        "blade_len": 16.5,
        "face_yaw_deg": -52.0,  # Faces NW toward barn & viaduct
        "roof_mat": "windmill_roof_coral",
        "sail_mats": ("sail_pink", "sail_gold"),
        "updraft_id": "Updraft_MegaMeadows_EastWindmill",
        "boost_id": "BoostPad_MegaMeadows_EastWindDraft",
    },
    {
        "id": "south_windmill",
        "node_id": "Windmill_South",
        "name": "Clover Beacon Coastal Windmill",
        "x": 0.0,
        "z": 610.0,
        "height": 30.0,
        "base_r": 6.8,
        "top_r": 4.3,
        "blade_len": 14.2,
        "face_yaw_deg": 180.0,  # Faces N toward central meadow & Downtown
        "roof_mat": "windmill_roof_mint",
        "sail_mats": ("sail_orange", "sail_cream"),
        "updraft_id": "Updraft_MegaMeadows_SouthWindmill",
        "boost_id": None,
    },
]

CANNON_X = 0.0
CANNON_Z = 495.0
CLIFF_RAMP_X = -48.0
CLIFF_RAMP_Z = 636.0
MAZE_CX = -58.0
MAZE_CZ = 488.0


# ---------------------------------------------------------------------------
# Coordinate & Terrain Helpers
# ---------------------------------------------------------------------------


def _r(val: float) -> float:
    return round(val, 2)


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF (+Y up) coordinates to Blender (+Z up) for export_yup=True."""
    return Vector((x, -z, y))


def rot_y(lx: float, ly: float, lz: float, yaw_rad: float) -> tuple[float, float, float]:
    """Rotate around glTF +Y so local +Z points along (sin(yaw), 0, cos(yaw))."""
    c = math.cos(yaw_rad)
    s = math.sin(yaw_rad)
    return (lx * c + lz * s, ly, -lx * s + lz * c)


def footprint_min_max_y(cx: float, cz: float, rx: float, rz: float, samples: int = 5) -> tuple[float, float]:
    """Sample terrain_height across an axis-aligned footprint to guarantee zero floating."""
    lo = 1e9
    hi = -1e9
    for ix in range(samples):
        fx = -1.0 + 2.0 * ix / max(1, samples - 1)
        for iz in range(samples):
            fz = -1.0 + 2.0 * iz / max(1, samples - 1)
            y = terrain_height(cx + fx * rx, cz + fz * rz)
            if y < lo:
                lo = y
            if y > hi:
                hi = y
    return lo, hi


def viaduct_point(u: float) -> tuple[float, float, float, float]:
    """Parametric curve for the 7-Arch Pastel Stone Viaduct Bridge (u in [-1, 1]).

    Returns (x, deck_y, z, yaw_rad) where yaw_rad points eastward (+u direction).
    """
    x = 165.0 * u
    z = 420.0 + 30.0 * u * u
    dx = 165.0
    dz = 60.0 * u
    yaw = math.atan2(dx, dz)  # local +Z maps to (sin(yaw), cos(yaw))
    end_y_west = terrain_height(-165.0, 450.0)
    end_y_east = terrain_height(165.0, 450.0)
    t_end = 0.5 * (u + 1.0)
    base_line = end_y_west * (1.0 - t_end) + end_y_east * t_end
    arch_t = max(0.0, math.cos(min(1.0, abs(u)) * math.pi * 0.5)) ** 0.78
    deck_y = base_line + (26.2 - base_line) * arch_t
    return x, deck_y, z, yaw


# ---------------------------------------------------------------------------
# Color & Material Library (Blender 5.2 Principled BSDF)
# ---------------------------------------------------------------------------


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgba(hex_color: str) -> tuple[float, float, float, float]:
    h = hex_color.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (srgb_to_linear(r), srgb_to_linear(g), srgb_to_linear(b), 1.0)


def make_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.65,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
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
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Stone & Pastel Viaduct Masonry
        "cream_stone": make_material("Meadows_CreamStone", "#F5EDE0", roughness=0.78),
        "warm_plinth": make_material("Meadows_WarmPlinth", "#C8BA9F", roughness=0.86),
        "pastel_peach": make_material("Meadows_PastelPeach", "#F4D9BD", roughness=0.72),
        "pastel_mint_stone": make_material("Meadows_PastelMintStone", "#8CE0C6", roughness=0.58),
        "pastel_lavender": make_material("Meadows_PastelLavender", "#CBB9F2", roughness=0.62),
        "cobble_deck": make_material("Meadows_CobbleDeck", "#E6D8BE", roughness=0.76),
        # Windmill Roofs & Sails
        "windmill_roof_blue": make_material("Meadows_RoofBlue", "#2E84E4", roughness=0.40, coat_weight=0.18),
        "windmill_roof_coral": make_material("Meadows_RoofCoral", "#F04E68", roughness=0.40, coat_weight=0.18),
        "windmill_roof_mint": make_material("Meadows_RoofMint", "#28B872", roughness=0.40, coat_weight=0.18),
        "sail_gold": make_material("Meadows_SailGold", "#FFD43B", roughness=0.55, double_sided=True),
        "sail_cyan": make_material("Meadows_SailCyan", "#35D4F2", roughness=0.55, double_sided=True),
        "sail_pink": make_material("Meadows_SailPink", "#FF6B9D", roughness=0.55, double_sided=True),
        "sail_orange": make_material("Meadows_SailOrange", "#FF8C32", roughness=0.55, double_sided=True),
        "sail_cream": make_material("Meadows_SailCream", "#FFF8E8", roughness=0.58, double_sided=True),
        # Barn-Hangar & Countryside Wood
        "barn_red": make_material("Meadows_BarnRed", "#DB3038", roughness=0.46, coat_weight=0.12),
        "barn_cream": make_material("Meadows_BarnCream", "#FFF6E5", roughness=0.50),
        "barn_roof": make_material("Meadows_BarnRoof", "#347488", roughness=0.45, metallic=0.18),
        "barn_floor": make_material("Meadows_BarnFloor", "#8E7E6C", roughness=0.74),
        "timber_oak": make_material("Meadows_TimberOak", "#A86E3B", roughness=0.74),
        "timber_dark": make_material("Meadows_TimberDark", "#5D3B1F", roughness=0.82),
        "hay_gold": make_material("Meadows_HayGold", "#F0C442", roughness=0.86),
        "silo_silver": make_material("Meadows_SiloSilver", "#D6DDE4", metallic=0.72, roughness=0.30),
        # Tractor & Hardware
        "tractor_red": make_material("Meadows_TractorRed", "#E5362B", metallic=0.22, roughness=0.34, coat_weight=0.25),
        "tractor_yellow": make_material("Meadows_TractorYellow", "#FAC922", metallic=0.18, roughness=0.36),
        "tire_dark": make_material("Meadows_TireDark", "#23272D", roughness=0.88),
        "brass_gold": make_material("Meadows_BrassGold", "#EBB636", metallic=0.82, roughness=0.26),
        "dark_iron": make_material("Meadows_DarkIron", "#303842", metallic=0.76, roughness=0.42),
        "window_glow": make_material(
            "Meadows_WindowGlow",
            "#FFF0A6",
            roughness=0.22,
            emission_hex="#FFD866",
            emission_strength=2.6,
        ),
        # Star-Flower Arches & Hedgerow Maze
        "hedge_deep": make_material("Meadows_HedgeDeep", "#2B9B42", roughness=0.78),
        "hedge_bright": make_material("Meadows_HedgeBright", "#56CC4E", roughness=0.72),
        "stem_green": make_material("Meadows_StemGreen", "#30B24C", roughness=0.64),
        "petal_yellow": make_material("Meadows_PetalYellow", "#FFE033", roughness=0.38, coat_weight=0.15),
        "petal_magenta": make_material("Meadows_PetalMagenta", "#FF5298", roughness=0.38, coat_weight=0.15),
        "petal_sky": make_material("Meadows_PetalSky", "#54AEFF", roughness=0.38, coat_weight=0.15),
        "petal_coral": make_material("Meadows_PetalCoral", "#FF7844", roughness=0.38, coat_weight=0.15),
        "star_core": make_material(
            "Meadows_StarCore",
            "#FFF176",
            roughness=0.24,
            emission_hex="#FFE042",
            emission_strength=3.0,
        ),
        # Cannon & Interactive Gameplay Markers
        "cannon_blue": make_material("Meadows_CannonBlue", "#2E7EF2", metallic=0.42, roughness=0.30, coat_weight=0.28),
        "cannon_glow": make_material(
            "Meadows_CannonGlow",
            "#44F0FF",
            roughness=0.18,
            emission_hex="#20E0FF",
            emission_strength=4.2,
        ),
        "boost_glow": make_material(
            "Meadows_BoostGlow",
            "#22F5E8",
            roughness=0.20,
            emission_hex="#18E8FF",
            emission_strength=3.8,
        ),
        "ramp_chevron": make_material(
            "Meadows_RampChevron",
            "#FFB51E",
            roughness=0.30,
            emission_hex="#FF9810",
            emission_strength=1.8,
        ),
        "rail_clover": make_material(
            "Meadows_RailClover",
            "#3BF7A4",
            metallic=0.36,
            roughness=0.20,
            emission_hex="#24EC92",
            emission_strength=2.8,
        ),
        "rail_gold": make_material(
            "Meadows_RailGold",
            "#FFE44D",
            metallic=0.42,
            roughness=0.22,
            emission_hex="#FFC824",
            emission_strength=2.8,
        ),
        "turntable_glow": make_material(
            "Meadows_TurntableGlow",
            "#FFE566",
            metallic=0.52,
            roughness=0.24,
            emission_hex="#FFCE30",
            emission_strength=2.2,
        ),
        "switch_ruby": make_material(
            "Meadows_SwitchRuby",
            "#FF3D6E",
            roughness=0.24,
            emission_hex="#FF2A62",
            emission_strength=3.4,
        ),
        "updraft_ring": make_material(
            "Meadows_UpdraftRing",
            "#A8F8FF",
            roughness=0.20,
            emission_hex="#70EEFF",
            emission_strength=2.4,
            double_sided=True,
        ),
        "spawn_ring": make_material(
            "Meadows_SpawnRing",
            "#FFE268",
            metallic=0.45,
            roughness=0.28,
            emission_hex="#FFC830",
            emission_strength=1.9,
        ),
        "barrel_wood": make_material("Meadows_BarrelWood", "#BF7D3E", roughness=0.76),
        "crate_pastel": make_material("Meadows_CratePastel", "#F28B50", roughness=0.68),
    }


# ---------------------------------------------------------------------------
# BMesh Mesh Builder Helper
# ---------------------------------------------------------------------------


class MeshBuilder:
    """Ergonomic glTF-space (+Y up) BMesh builder with automatic material indexing."""

    def __init__(self, name: str, mats: dict[str, bpy.types.Material], parent: bpy.types.Object) -> None:
        self.name = name
        self.mats = mats
        self.parent = parent
        self.bm = bmesh.new()
        self._mat_order: list[str] = []
        self._mat_map: dict[str, int] = {}

    def mat(self, key: str) -> int:
        if key not in self._mat_map:
            self._mat_map[key] = len(self._mat_order)
            self._mat_order.append(key)
        return self._mat_map[key]

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        mat_key: str,
        smooth: bool = False,
    ) -> None:
        idx = self.mat(mat_key)
        verts = [self.bm.verts.new(g2b(*p)) for p in (p0, p1, p2, p3)]
        try:
            f = self.bm.faces.new(verts)
            f.material_index = idx
            f.smooth = smooth
        except ValueError:
            pass

    def add_tri(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        mat_key: str,
        smooth: bool = False,
    ) -> None:
        idx = self.mat(mat_key)
        verts = [self.bm.verts.new(g2b(*p)) for p in (p0, p1, p2)]
        try:
            f = self.bm.faces.new(verts)
            f.material_index = idx
            f.smooth = smooth
        except ValueError:
            pass

    def add_box(
        self,
        center: tuple[float, float, float],
        size: tuple[float, float, float],
        mat_key: str,
        *,
        yaw_rad: float = 0.0,
        pitch_rad: float = 0.0,
        roll_rad: float = 0.0,
    ) -> None:
        """Add an oriented box centered at `center` (glTF coords)."""
        hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
        cr, sr = math.cos(roll_rad), math.sin(roll_rad)
        cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
        cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
        cx, cy_c, cz = center

        def xf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            # Roll around local Z
            x1 = lx * cr - ly * sr
            y1 = lx * sr + ly * cr
            z1 = lz
            # Pitch around local X (positive pitch tilts +Z upward)
            x2 = x1
            y2 = y1 * cp + z1 * sp
            z2 = -y1 * sp + z1 * cp
            # Yaw around glTF +Y
            wx = x2 * cy + z2 * sy
            wz = -x2 * sy + z2 * cy
            return (cx + wx, cy_c + y2, cz + wz)

        corners = [
            xf(-hx, -hy, -hz),  # 0
            xf(hx, -hy, -hz),   # 1
            xf(hx, -hy, hz),    # 2
            xf(-hx, -hy, hz),   # 3
            xf(-hx, hy, -hz),   # 4
            xf(hx, hy, -hz),    # 5
            xf(hx, hy, hz),     # 6
            xf(-hx, hy, hz),    # 7
        ]
        # Outward-facing CCW winding in glTF right-handed space
        faces = [
            (0, 1, 2, 3),  # bottom (-Y)
            (4, 7, 6, 5),  # top (+Y)
            (0, 4, 5, 1),  # -Z face
            (3, 2, 6, 7),  # +Z face
            (0, 3, 7, 4),  # -X face
            (1, 5, 6, 2),  # +X face
        ]
        idx = self.mat(mat_key)
        bverts = [self.bm.verts.new(g2b(*p)) for p in corners]
        for a, b, c, d in faces:
            try:
                f = self.bm.faces.new((bverts[a], bverts[b], bverts[c], bverts[d]))
                f.material_index = idx
                f.smooth = False
            except ValueError:
                pass

    def add_wedge(
        self,
        origin_base: tuple[float, float, float],
        width: float,
        length: float,
        height: float,
        mat_key: str,
        *,
        yaw_rad: float = 0.0,
        lip_base_y: float = 0.0,
    ) -> None:
        """Add a ramp wedge rising from local z=0 (height=lip_base_y) to z=length (height=height)."""
        hw = width * 0.5
        ox, oy, oz = origin_base

        def xf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            rx, ry, rz = rot_y(lx, ly, lz, yaw_rad)
            return (ox + rx, oy + ry, oz + rz)

        # Bottom corners (0..3) and top lip corners (4..5 at z=length, 6..7 at z=0)
        p0 = xf(-hw, 0.0, 0.0)
        p1 = xf(hw, 0.0, 0.0)
        p2 = xf(hw, 0.0, length)
        p3 = xf(-hw, 0.0, length)
        p4 = xf(-hw, height, length)
        p5 = xf(hw, height, length)

        if lip_base_y > 0.05:
            p6 = xf(-hw, lip_base_y, 0.0)
            p7 = xf(hw, lip_base_y, 0.0)
            self.add_quad(p6, p4, p5, p7, mat_key)  # sloped deck (+Y)
            self.add_quad(p0, p1, p2, p3, mat_key)  # bottom (-Y)
            self.add_quad(p3, p2, p5, p4, mat_key)  # tall back (+Z)
            self.add_quad(p0, p6, p7, p1, mat_key)  # low front (-Z)
            self.add_quad(p0, p3, p4, p6, mat_key)  # left (-X)
            self.add_quad(p1, p7, p5, p2, mat_key)  # right (+X)
        else:
            self.add_quad(p0, p4, p5, p1, mat_key)  # sloped deck (+Y)
            self.add_quad(p0, p1, p2, p3, mat_key)  # bottom (-Y)
            self.add_quad(p3, p2, p5, p4, mat_key)  # tall back (+Z)
            self.add_tri(p0, p3, p4, mat_key)       # left (-X)
            self.add_tri(p1, p5, p2, mat_key)       # right (+X)

    def add_frustum(
        self,
        base_center: tuple[float, float, float],
        r_bottom: float,
        r_top: float,
        height: float,
        sides: int,
        mat_key: str,
        *,
        cap_bottom: bool = True,
        cap_top: bool = True,
        smooth: bool = True,
        rot_offset: float = 0.0,
    ) -> None:
        """Vertical cylinder/frustum/cone along glTF +Y."""
        cx, cy, cz = base_center
        idx = self.mat(mat_key)
        bot_verts = []
        top_verts = []
        for i in range(sides):
            ang = rot_offset + (2.0 * math.pi * i) / sides
            ca, sa = math.cos(ang), math.sin(ang)
            bot_verts.append(self.bm.verts.new(g2b(cx + r_bottom * ca, cy, cz + r_bottom * sa)))
            if r_top > 1e-4:
                top_verts.append(self.bm.verts.new(g2b(cx + r_top * ca, cy + height, cz + r_top * sa)))
        apex = self.bm.verts.new(g2b(cx, cy + height, cz)) if r_top <= 1e-4 else None

        for i in range(sides):
            j = (i + 1) % sides
            try:
                if apex is not None:
                    f = self.bm.faces.new((bot_verts[i], bot_verts[j], apex))
                else:
                    # Outward winding around +Y: angle increases from +X toward +Z (clockwise from above)
                    # Wait: (cos a, 0, sin a) -> cross(next-curr, up) points INWARD, so (j, i, top_i, top_j) points OUTWARD!
                    f = self.bm.faces.new((bot_verts[j], bot_verts[i], top_verts[i], top_verts[j]))
                f.material_index = idx
                f.smooth = smooth
            except ValueError:
                pass
        if apex is not None:
            # Fix cone face winding so outward normal faces out
            for f in list(self.bm.faces)[-sides:]:
                f.normal_flip()

        if cap_bottom and sides >= 3:
            try:
                f = self.bm.faces.new(tuple(bot_verts))
                f.material_index = idx
                f.smooth = False
            except ValueError:
                pass
        if cap_top and apex is None and sides >= 3:
            try:
                f = self.bm.faces.new(tuple(reversed(top_verts)))
                f.material_index = idx
                f.smooth = False
            except ValueError:
                pass

    def add_ring(
        self,
        center: tuple[float, float, float],
        r_outer: float,
        r_inner: float,
        thickness: float,
        sides: int,
        mat_key: str,
        *,
        smooth: bool = True,
    ) -> None:
        """Flat annular ring centered vertically at center.y using shared vertices."""
        cx, cy, cz = center
        hy = thickness * 0.5
        idx = self.mat(mat_key)
        ob, ot, ib, it = [], [], [], []
        for i in range(sides):
            ang = 2.0 * math.pi * i / sides
            ca, sa = math.cos(ang), math.sin(ang)
            ob.append(self.bm.verts.new(g2b(cx + r_outer * ca, cy - hy, cz + r_outer * sa)))
            ot.append(self.bm.verts.new(g2b(cx + r_outer * ca, cy + hy, cz + r_outer * sa)))
            ib.append(self.bm.verts.new(g2b(cx + r_inner * ca, cy - hy, cz + r_inner * sa)))
            it.append(self.bm.verts.new(g2b(cx + r_inner * ca, cy + hy, cz + r_inner * sa)))
        for i in range(sides):
            j = (i + 1) % sides
            for verts, sm in (
                ((it[i], ot[i], ot[j], it[j]), False),
                ((ib[j], ob[j], ob[i], ib[i]), False),
                ((ob[j], ob[i], ot[i], ot[j]), smooth),
                ((ib[i], ib[j], it[j], it[i]), smooth),
            ):
                try:
                    f = self.bm.faces.new(verts)
                    f.material_index = idx
                    f.smooth = sm
                except ValueError:
                    pass

    def add_oriented_cylinder(
        self,
        p_start: tuple[float, float, float],
        p_end: tuple[float, float, float],
        r_start: float,
        r_end: float,
        sides: int,
        mat_key: str,
        *,
        cap_start: bool = True,
        cap_end: bool = True,
        smooth: bool = True,
    ) -> None:
        """Cylinder/frustum between arbitrary 3D glTF points."""
        v0 = Vector(p_start)
        v1 = Vector(p_end)
        axis = v1 - v0
        length = axis.length
        if length < 1e-4:
            return
        t_dir = axis / length
        up_ref = Vector((0.0, 1.0, 0.0)) if abs(t_dir.y) < 0.92 else Vector((1.0, 0.0, 0.0))
        u_dir = t_dir.cross(up_ref).normalized()
        v_dir = t_dir.cross(u_dir).normalized()

        idx = self.mat(mat_key)
        ring0 = []
        ring1 = []
        for i in range(sides):
            ang = 2.0 * math.pi * i / sides
            ca, sa = math.cos(ang), math.sin(ang)
            radial = u_dir * ca + v_dir * sa
            q0 = v0 + radial * r_start
            q1 = v1 + radial * r_end
            ring0.append(self.bm.verts.new(g2b(q0.x, q0.y, q0.z)))
            ring1.append(self.bm.verts.new(g2b(q1.x, q1.y, q1.z)))

        for i in range(sides):
            j = (i + 1) % sides
            try:
                f = self.bm.faces.new((ring0[i], ring0[j], ring1[j], ring1[i]))
                f.material_index = idx
                f.smooth = smooth
            except ValueError:
                pass

        if cap_start:
            try:
                f = self.bm.faces.new(tuple(reversed(ring0)))
                f.material_index = idx
                f.smooth = False
            except ValueError:
                pass
        if cap_end:
            try:
                f = self.bm.faces.new(tuple(ring1))
                f.material_index = idx
                f.smooth = False
            except ValueError:
                pass

    def add_star(
        self,
        center: tuple[float, float, float],
        r_outer: float,
        r_inner: float,
        thickness: float,
        mat_key: str,
        *,
        yaw_rad: float = 0.0,
        pitch_rad: float = 0.0,
    ) -> None:
        """Chunky 5-pointed Kirby star facing local +Z (rotated by pitch then yaw)."""
        cx, cy, cz = center
        ht = thickness * 0.5
        cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
        cyw, syw = math.cos(yaw_rad), math.sin(yaw_rad)

        def xf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            y1 = ly * cp + lz * sp
            z1 = -ly * sp + lz * cp
            wx = lx * cyw + z1 * syw
            wz = -lx * syw + z1 * cyw
            return (cx + wx, cy + y1, cz + wz)

        front_c = xf(0.0, 0.0, ht)
        back_c = xf(0.0, 0.0, -ht)
        ring = []
        for i in range(10):
            ang = math.pi * 0.5 + (2.0 * math.pi * i) / 10.0
            rad = r_outer if i % 2 == 0 else r_inner
            ring.append(xf(rad * math.cos(ang), rad * math.sin(ang), 0.0))

        for i in range(10):
            j = (i + 1) % 10
            self.add_tri(front_c, ring[i], ring[j], mat_key, smooth=False)
            self.add_tri(back_c, ring[j], ring[i], mat_key, smooth=False)

    def add_tube_polyline(
        self,
        points: list[tuple[float, float, float]],
        radius: float,
        sides: int,
        mat_key: str,
    ) -> None:
        """Smooth swept tubular mesh along a 3D glTF polyline (for grind rails & arches)."""
        if len(points) < 2:
            return
        idx = self.mat(mat_key)
        vecs = [Vector(p) for p in points]
        rings: list[list[Any]] = []
        prev_u = None

        for i, p in enumerate(vecs):
            if i == 0:
                t = (vecs[1] - vecs[0]).normalized()
            elif i == len(vecs) - 1:
                t = (vecs[-1] - vecs[-2]).normalized()
            else:
                t = (vecs[i + 1] - vecs[i - 1]).normalized()

            if prev_u is None:
                up = Vector((0.0, 1.0, 0.0)) if abs(t.y) < 0.92 else Vector((1.0, 0.0, 0.0))
                u = t.cross(up).normalized()
            else:
                # Parallel transport to prevent twist
                u = prev_u - t * prev_u.dot(t)
                if u.length < 1e-4:
                    u = t.cross(Vector((0.0, 1.0, 0.0))).normalized()
                else:
                    u.normalize()
            v = t.cross(u).normalized()
            prev_u = u

            ring = []
            for s in range(sides):
                ang = 2.0 * math.pi * s / sides
                q = p + (u * math.cos(ang) + v * math.sin(ang)) * radius
                ring.append(self.bm.verts.new(g2b(q.x, q.y, q.z)))
            rings.append(ring)

        for i in range(len(rings) - 1):
            r0, r1 = rings[i], rings[i + 1]
            for s in range(sides):
                s2 = (s + 1) % sides
                try:
                    f = self.bm.faces.new((r0[s], r0[s2], r1[s2], r1[s]))
                    f.material_index = idx
                    f.smooth = True
                except ValueError:
                    pass

        # Cap both ends
        try:
            f0 = self.bm.faces.new(tuple(reversed(rings[0])))
            f0.material_index = idx
            f1 = self.bm.faces.new(tuple(rings[-1]))
            f1.material_index = idx
        except ValueError:
            pass

    def to_mesh(self, recalc_normals: bool = False) -> bpy.types.Mesh:
        bmesh.ops.remove_doubles(self.bm, verts=self.bm.verts, dist=1e-4)
        if recalc_normals:
            bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        mesh = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        for key in self._mat_order:
            mesh.materials.append(self.mats[key])
        return mesh

    def finish(self, recalc_normals: bool = False) -> bpy.types.Object:
        mesh = self.to_mesh(recalc_normals=recalc_normals)
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = self.parent
        return obj


# ---------------------------------------------------------------------------
# 1. Three Giant Kirby-Style Hilltop Windmills (30-36 m tall)
# ---------------------------------------------------------------------------


def build_hilltop_windmills(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    decor_sails = MeshBuilder("Decor_MegaMeadows_WindmillSails", mats, root)

    for wm in WINDMILL_SPECS:
        wx, wz = wm["x"], wm["z"]
        ground_y = terrain_height(wx, wz)
        min_y, _max_y = footprint_min_max_y(wx, wz, wm["base_r"] + 2.0, wm["base_r"] + 2.0)
        total_h = wm["height"]
        base_r = wm["base_r"]
        top_r = wm["top_r"]
        yaw = math.radians(wm["face_yaw_deg"])
        roof_mat = wm["roof_mat"]
        sail_a, sail_b = wm["sail_mats"]

        mb = MeshBuilder(f"Collider_MegaMeadows_{wm['node_id']}", mats, root)

        # Deep buried octagonal stone plinth planted into hillside
        plinth_bot = min_y - 4.0
        plinth_top = ground_y + 2.8
        mb.add_frustum(
            (wx, plinth_bot, wz),
            base_r + 1.8,
            base_r + 0.7,
            plinth_top - plinth_bot,
            8,
            "warm_plinth",
            smooth=False,
        )

        # Tapered cream-stone tower shaft (2 decorative stone tiers)
        # Calibrated so total height from ground_y to star finial equals total_h (30-36 m).
        shaft_h = total_h - 14.5
        mid_h = shaft_h * 0.48
        mid_r = base_r * 0.56 + top_r * 0.44
        mb.add_frustum(
            (wx, plinth_top - 0.2, wz),
            base_r,
            mid_r,
            mid_h + 0.2,
            8,
            "cream_stone",
            smooth=False,
        )
        # Decorative pastel stone belt molding around mid-tower
        mb.add_ring((wx, plinth_top + mid_h, wz), mid_r + 0.45, mid_r - 0.2, 0.75, 8, "pastel_peach", smooth=False)
        mb.add_frustum(
            (wx, plinth_top + mid_h, wz),
            mid_r,
            top_r,
            shaft_h - mid_h,
            8,
            "cream_stone",
            smooth=False,
        )

        # Wrap-around timber balcony observation deck at +11.5 m above ground
        balcony_y = ground_y + 11.5
        balcony_r = mid_r + 2.6
        mb.add_ring((wx, balcony_y, wz), balcony_r, mid_r - 0.3, 0.65, 8, "timber_oak", smooth=False)
        # 8 diagonal timber support struts & railing posts
        for i in range(8):
            ang = (2.0 * math.pi * i) / 8.0
            ca, sa = math.cos(ang), math.sin(ang)
            mb.add_oriented_cylinder(
                (wx + (mid_r - 0.1) * ca, balcony_y - 3.0, wz + (mid_r - 0.1) * sa),
                (wx + (balcony_r - 0.3) * ca, balcony_y - 0.2, wz + (balcony_r - 0.3) * sa),
                0.24,
                0.22,
                5,
                "timber_dark",
                smooth=False,
            )
            mb.add_box(
                (wx + (balcony_r - 0.22) * ca, balcony_y + 0.9, wz + (balcony_r - 0.22) * sa),
                (0.26, 1.3, 0.26),
                "timber_oak",
                yaw_rad=-ang,
            )
        mb.add_ring((wx, balcony_y + 1.45, wz), balcony_r - 0.1, balcony_r - 0.4, 0.22, 8, "barn_cream", smooth=False)

        # Arched stone doorway & glowing round Kirby windows on tower
        dx, _, dz = rot_y(0.0, 0.0, base_r + 0.3, yaw)
        mb.add_box((wx + dx, ground_y + 3.2, wz + dz), (3.4, 4.2, 1.8), "pastel_peach", yaw_rad=yaw)
        mb.add_box((wx + dx * 1.06, ground_y + 2.9, wz + dz * 1.06), (2.2, 3.2, 1.5), "timber_dark", yaw_rad=yaw)
        for win_h_off, win_ang_off in ((7.2, 0.0), (16.5, math.pi * 0.5), (16.5, -math.pi * 0.5)):
            wa = yaw + win_ang_off
            t_frac = (win_h_off - 2.8) / max(1.0, shaft_h)
            wr = base_r * (1.0 - t_frac) + top_r * t_frac + 0.15
            wx_o, _, wz_o = rot_y(0.0, 0.0, wr, wa)
            mb.add_box((wx + wx_o, ground_y + win_h_off, wz + wz_o), (1.7, 2.2, 0.6), "barn_cream", yaw_rad=wa)
            mb.add_box((wx + wx_o * 1.02, ground_y + win_h_off, wz + wz_o * 1.02), (1.2, 1.6, 0.55), "window_glow", yaw_rad=wa)

        # Bold Kirby-style colorful domed cap roof + collar + golden star finial
        cap_base_y = plinth_top + shaft_h
        mb.add_ring((wx, cap_base_y, wz), top_r + 1.15, top_r - 0.4, 0.85, 8, "barn_cream", smooth=False)
        mb.add_frustum((wx, cap_base_y + 0.3, wz), top_r + 1.0, top_r * 0.65, 3.8, 8, roof_mat, smooth=True)
        mb.add_frustum((wx, cap_base_y + 4.0, wz), top_r * 0.65, 0.0, 4.4, 8, roof_mat, smooth=True)
        # Golden star weathervane finial at very top
        finial_y = cap_base_y + 8.4
        mb.add_frustum((wx, finial_y - 0.3, wz), 0.22, 0.14, 2.2, 6, "brass_gold", smooth=False)
        mb.add_star((wx, finial_y + 2.3, wz), 1.6, 0.72, 0.55, "star_core", yaw_rad=yaw)

        # Windmill rotor nacelle & hub protruding forward along +Z(yaw)
        hub_y = cap_base_y - 1.4
        hub_dist = top_r + 1.4
        hx_off, _, hz_off = rot_y(0.0, 0.0, hub_dist, yaw)
        hub_x, hub_z = wx + hx_off, wz + hz_off
        mb.add_oriented_cylinder(
            (wx, hub_y, wz),
            (hub_x + hx_off * 0.18, hub_y, hub_z + hz_off * 0.18),
            1.25,
            0.95,
            8,
            "brass_gold",
            smooth=True,
        )
        mb.add_star((hub_x + hx_off * 0.22, hub_y, hub_z + hz_off * 0.22), 1.55, 0.72, 0.55, "star_core", yaw_rad=yaw)

        # 4 Huge Colorful Kirby Sail Blades (tilted slightly at 22 deg for lively silhouette)
        blade_len = wm["blade_len"]
        blade_plane_dist = hub_dist + 0.65
        for b_idx in range(4):
            roll = math.radians(22.0 + 90.0 * b_idx)
            s_mat = sail_a if b_idx % 2 == 0 else sail_b
            # Main timber spar from hub outward
            tip_lx = math.cos(roll) * blade_len
            tip_ly = math.sin(roll) * blade_len
            p0_rx, _, p0_rz = rot_y(0.0, 0.0, blade_plane_dist, yaw)
            p1_rx, _, p1_rz = rot_y(tip_lx, 0.0, blade_plane_dist, yaw)
            decor_sails.add_oriented_cylinder(
                (wx + p0_rx, hub_y, wz + p0_rz),
                (wx + p1_rx, hub_y + tip_ly, wz + p1_rz),
                0.34,
                0.18,
                5,
                "timber_oak",
                smooth=False,
            )

            # Colorful sail cloth banner offset to trailing side of spar
            perp_x = -math.sin(roll)
            perp_y = math.cos(roll)
            r0 = 2.6
            r1 = blade_len - 0.4
            w0 = 2.4
            w1 = 3.8
            c_dir_x, c_dir_y = math.cos(roll), math.sin(roll)

            def blade_pt(rad: float, lat: float, z_off: float = 0.14) -> tuple[float, float, float]:
                lx = c_dir_x * rad + perp_x * lat
                ly = c_dir_y * rad + perp_y * lat
                rx, _, rz = rot_y(lx, 0.0, blade_plane_dist + z_off, yaw)
                return (wx + rx, hub_y + ly, wz + rz)

            q0 = blade_pt(r0, 0.15)
            q1 = blade_pt(r1, 0.15)
            q2 = blade_pt(r1, w1)
            q3 = blade_pt(r0, w0)
            decor_sails.add_quad(q0, q1, q2, q3, s_mat, smooth=False)

            # 3 wooden cross-battens across sail lattice
            for frac in (0.05, 0.50, 0.96):
                rr = r0 + (r1 - r0) * frac
                ww = w0 + (w1 - w0) * frac
                decor_sails.add_oriented_cylinder(
                    blade_pt(rr, -0.35, 0.0),
                    blade_pt(rr, ww + 0.1, 0.0),
                    0.12,
                    0.12,
                    4,
                    "barn_cream",
                    smooth=False,
                )

        mb.finish(recalc_normals=True)

        # Wind-tunnel boost draft (updraft column in front of blades + optional boost pad)
        ux_off, _, uz_off = rot_y(0.0, 0.0, base_r + 13.0, yaw)
        ux, uz = wx + ux_off, wz + uz_off
        uy = terrain_height(ux, uz)
        manifest["updrafts"].append(
            {
                "id": wm["updraft_id"],
                "position": [_r(ux), _r(uy + 2.0), _r(uz)],
                "radius": 11.5,
                "height": 34.0,
                "lift": 20.0,
            }
        )
        if wm["boost_id"]:
            bx_off, _, bz_off = rot_y(0.0, 0.0, base_r + 16.0, yaw)
            bx, bz = wx + bx_off, wz + bz_off
            by = terrain_height(bx, bz)
            manifest["boost_pads"].append(
                {
                    "id": wm["boost_id"],
                    "position": [_r(bx), _r(by + 0.25), _r(bz)],
                    "size": [7.5, 0.22, 11.0],
                    "impulse": 28.0,
                    "yaw_deg": _r(wm["face_yaw_deg"]),
                }
            )

        # Balcony item spawn perched on windmill observation deck
        sx_off, _, sz_off = rot_y(0.0, 0.0, balcony_r - 1.2, yaw + math.pi * 0.5)
        manifest["item_spawns"].append(
            {
                "id": f"PatchSpawn_MegaMeadows_{wm['node_id']}Balcony",
                "position": [_r(wx + sx_off), _r(balcony_y + 1.1), _r(wz + sz_off)],
                "category": "ability" if wm["id"] == "east_windmill" else "patch",
            }
        )

        manifest["landmarks"].append(
            {
                "id": wm["id"],
                "name": wm["name"],
                "position": [_r(wx), _r(ground_y), _r(wz)],
                "radius": 18.0,
                "height": _r(total_h),
            }
        )

    decor_sails.finish(recalc_normals=False)


# ---------------------------------------------------------------------------
# 2. Barn-Hangar Secret Country Garage at (55, 485)
# ---------------------------------------------------------------------------


def build_barn_hangar_garage(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """Cheerful red-and-cream vaulted mega-barn with giant opening double doors,
    3 glowing turntable machine bays, hay-loft upper jump deck, attached farm silo,
    and rear tractor-ramp roof launch!
    """
    bx, bz = BARN_X, BARN_Z
    floor_y = BARN_FLOOR_Y
    # Orient Barn facing North (-Z, yaw = 180 deg) toward central meadow & Viaduct!
    # In local barn coords:
    #   local -Z (world +Z south) = rear hillside & tractor-ramp roof launch
    #   local +Z (world -Z north) = giant front opening double doors & hay-loft balcony
    yaw = math.pi  # local +Z -> world -Z (North), local +X -> world -X (West)

    half_w = 13.0  # 26 m wide
    half_l = 16.5  # 33 m long
    eave_h = 8.8
    knee_h = 14.5
    ridge_h = 18.4
    wall_t = 1.1

    min_y, _max_y = footprint_min_max_y(bx, bz, half_w + 6.0, half_l + 6.0)
    skirt_bot = min_y - 3.5

    def to_world(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        rx, ry, rz = rot_y(lx, ly, lz, yaw)
        return (bx + rx, floor_y + ry, bz + rz)

    mb = MeshBuilder("Collider_MegaMeadows_BarnHangar", mats, root)

    # 1) Deep stone foundation skirt + solid interior garage floor slab
    slab_h = floor_y - skirt_bot
    mb.add_box((bx, skirt_bot + slab_h * 0.5, bz), (half_w * 2.0 + 1.6, slab_h, half_l * 2.0 + 1.6), "warm_plinth", yaw_rad=yaw)
    mb.add_box((bx, floor_y + 0.08, bz), (half_w * 2.0 - 0.6, 0.16, half_l * 2.0 - 0.6), "barn_floor", yaw_rad=yaw)

    # Smooth drive-in front stone apron ramp (world -Z north side) descending cleanly to terrain
    front_edge_z = bz - half_l - 0.8
    front_far_z = front_edge_z - 12.0
    front_far_y = terrain_height(bx, front_far_z) - 0.6
    apron_h = max(0.5, floor_y - front_far_y)
    mb.add_wedge(
        (bx, front_far_y, front_far_z),
        width=18.0,
        length=12.4,
        height=apron_h,
        mat_key="cobble_deck",
        yaw_rad=0.0,  # rises southward (+Z) up onto barn floor
    )

    # 2) Side Walls (left & right along local X = +-half_w) with cream trim & windows
    for side in (-1.0, 1.0):
        wx_loc = side * (half_w - wall_t * 0.5)
        mb.add_box(to_world(wx_loc, eave_h * 0.5, 0.0), (wall_t, eave_h, half_l * 2.0), "barn_red", yaw_rad=yaw)
        # Cream horizontal belt & corner pilasters
        mb.add_box(to_world(side * (half_w + 0.06), eave_h - 0.45, 0.0), (0.35, 0.7, half_l * 2.0 + 0.6), "barn_cream", yaw_rad=yaw)
        for z_off in (-11.0, 0.0, 11.0):
            mb.add_box(to_world(side * (half_w + 0.14), 5.2, z_off), (0.4, 3.2, 3.6), "barn_cream", yaw_rad=yaw)
            mb.add_box(to_world(side * (half_w + 0.22), 5.2, z_off), (0.3, 2.3, 2.7), "window_glow", yaw_rad=yaw)

    # 3) Front & Rear Gable Walls (with massive open central portal: 13 m wide x 7.8 m tall!)
    portal_hw = 6.5
    portal_h = 7.8
    pillar_w = half_w - portal_hw
    for end_sign in (-1.0, 1.0):  # +1 = front (north), -1 = rear (south)
        ez = end_sign * (half_l - wall_t * 0.5)
        # Left & right doorway cheek walls
        for side in (-1.0, 1.0):
            cx_loc = side * (portal_hw + pillar_w * 0.5)
            mb.add_box(to_world(cx_loc, eave_h * 0.5, ez), (pillar_w, eave_h, wall_t), "barn_red", yaw_rad=yaw)
        # Doorway cream lintel beam
        mb.add_box(to_world(0.0, portal_h + 0.65, ez), (portal_hw * 2.0 + 1.4, 1.3, wall_t + 0.35), "barn_cream", yaw_rad=yaw)

        # Upper gambrel gable face: rear is solid red with star emblem; front has wide Hay-Loft jump window!
        if end_sign < 0.0:
            # Solid rear upper gambrel panels
            p_bl = to_world(-half_w, eave_h, ez)
            p_br = to_world(half_w, eave_h, ez)
            p_kl = to_world(-half_w * 0.62, knee_h, ez)
            p_kr = to_world(half_w * 0.62, knee_h, ez)
            p_pk = to_world(0.0, ridge_h, ez)
            mb.add_quad(p_bl, p_br, p_kr, p_kl, "barn_red")
            mb.add_quad(p_kl, p_kr, p_br, p_bl, "barn_red")
            mb.add_tri(p_kl, p_kr, p_pk, "barn_red")
            mb.add_tri(p_kr, p_kl, p_pk, "barn_red")
        else:
            # Front upper gable with wide open 10 m x 5.2 m Hay-Loft Jump Portal!
            mb.add_box(to_world(-9.0, eave_h + 2.8, ez), (7.6, 5.6, wall_t), "barn_red", yaw_rad=yaw)
            mb.add_box(to_world(9.0, eave_h + 2.8, ez), (7.6, 5.6, wall_t), "barn_red", yaw_rad=yaw)
            # Peak triangle above hay-loft opening
            p_kl = to_world(-half_w * 0.62, knee_h, ez)
            p_kr = to_world(half_w * 0.62, knee_h, ez)
            p_pk = to_world(0.0, ridge_h, ez)
            mb.add_tri(p_kl, p_kr, p_pk, "barn_red")
            mb.add_tri(p_kr, p_kl, p_pk, "barn_red")
            # Iconic golden Kirby star badge on front gable peak
            mb.add_star(to_world(0.0, ridge_h - 2.1, ez + 0.75), 1.9, 0.85, 0.5, "star_core", yaw_rad=yaw)

    # 4) Vaulted Gambrel Barn Roof (4 sweeping slopes + overhangs + cream bargeboards)
    roof_len = half_l * 2.0 + 3.0
    roof_t = 0.65
    gambrel_pts = [
        (-half_w - 1.1, eave_h - 0.3),
        (-half_w * 0.62, knee_h),
        (0.0, ridge_h),
        (half_w * 0.62, knee_h),
        (half_w + 1.1, eave_h - 0.3),
    ]
    for i in range(4):
        x0, y0 = gambrel_pts[i]
        x1, y1 = gambrel_pts[i + 1]
        seg_w = math.hypot(x1 - x0, y1 - y0) + 0.35
        mx = 0.5 * (x0 + x1)
        my = 0.5 * (y0 + y1)
        slope_ang = math.atan2(y1 - y0, x1 - x0)
        mb.add_box(
            to_world(mx, my + 0.15, 0.0),
            (seg_w, roof_t, roof_len),
            "barn_roof",
            yaw_rad=yaw,
            roll_rad=slope_ang,
        )

    # Rooftop Cupola Bell-Tower with glowing lantern & golden star weathervane
    cup_y = ridge_h + 0.3
    mb.add_box(to_world(0.0, cup_y + 1.8, 4.0), (4.6, 3.6, 4.6), "barn_cream", yaw_rad=yaw)
    mb.add_box(to_world(0.0, cup_y + 1.9, 4.0), (4.85, 1.8, 3.0), "window_glow", yaw_rad=yaw)
    mb.add_box(to_world(0.0, cup_y + 1.9, 4.0), (3.0, 1.8, 4.85), "window_glow", yaw_rad=yaw)
    mb.add_frustum(to_world(0.0, cup_y + 3.6, 4.0), 3.6, 0.0, 3.2, 4, "barn_red", smooth=False, rot_offset=math.pi * 0.25)
    mb.add_star(to_world(0.0, cup_y + 7.7, 4.0), 1.4, 0.62, 0.45, "star_core", yaw_rad=yaw)

    # 5) Hay-Loft Upper Jump Deck inside front of barn (+8.5 m above barn floor) + climb ramp
    loft_y = 8.5
    mb.add_box(to_world(0.0, loft_y, 11.2), (half_w * 2.0 - 2.2, 0.65, 10.6), "timber_oak", yaw_rad=yaw)
    # Cantilevered front hay-loft jump deck poking out through upper gable portal
    mb.add_box(to_world(0.0, loft_y, 18.0), (9.8, 0.55, 4.6), "timber_oak", yaw_rad=yaw)
    mb.add_box(to_world(0.0, loft_y + 0.32, 19.6), (8.8, 0.14, 1.2), "ramp_chevron", yaw_rad=yaw)
    # Interior wooden climb ramp rising along west interior wall up to the hay-loft deck
    mb.add_wedge(
        to_world(9.2, 0.16, -9.5),
        width=4.6,
        length=15.8,
        height=loft_y + 0.15,
        mat_key="timber_oak",
        yaw_rad=yaw,
    )
    # Golden hay-bale stacks on the hay-loft wings
    for hx_l, hz_l in ((-9.2, 12.0), (-8.5, 9.2), (8.8, 13.0)):
        mb.add_box(to_world(hx_l, loft_y + 1.15, hz_l), (2.8, 1.7, 2.2), "hay_gold", yaw_rad=yaw + 0.12)

    # 6) Attached East Farm Silo (local -X -> world +X east of barn)
    silo_wx, _, silo_wz = to_world(-half_w - 4.4, 0.0, -5.0)
    silo_min_y, _ = footprint_min_max_y(silo_wx, silo_wz, 5.2, 5.2)
    silo_bot = silo_min_y - 3.5
    silo_top = floor_y + 21.5
    mb.add_frustum((silo_wx, silo_bot, silo_wz), 4.6, 4.4, silo_top - silo_bot, 12, "barn_cream", smooth=True)
    for band_y in (floor_y + 4.0, floor_y + 10.0, floor_y + 16.0, floor_y + 20.8):
        mb.add_ring((silo_wx, band_y, silo_wz), 4.65, 4.3, 0.45, 12, "barn_red", smooth=False)
    mb.add_frustum((silo_wx, silo_top, silo_wz), 4.5, 2.8, 2.4, 12, "silo_silver", smooth=True)
    mb.add_frustum((silo_wx, silo_top + 2.4, silo_wz), 2.8, 0.0, 2.0, 12, "silo_silver", smooth=True)

    # 7) 3 Glowing Octagonal Turntable Machine Bays inside the Barn-Hangar!
    bay_locals = [
        ("Bay_Center", 0.0, 0.0, 4.2),
        ("Bay_West", 7.6, -6.5, 3.2),
        ("Bay_East", -7.6, -6.5, 3.2),
    ]
    bay_world_positions: list[list[float]] = []
    for bay_name, blx, blz, br in bay_locals:
        bwx, bwy, bwz = to_world(blx, 0.16, blz)
        mb.add_frustum((bwx, bwy, bwz), br, br - 0.15, 0.28, 8, "dark_iron", smooth=False)
        mb.add_ring((bwx, bwy + 0.30, bwz), br - 0.25, br - 0.95, 0.14, 8, "turntable_glow", smooth=False)
        bay_world_positions.append([_r(bwx), _r(bwy + 0.45), _r(bwz)])
        manifest["item_spawns"].append(
            {
                "id": f"PatchSpawn_MegaMeadows_Barn{bay_name}",
                "position": [_r(bwx), _r(bwy + 0.55), _r(bwz)],
                "category": "machine_pad",
            }
        )

    # 8) Rear Tractor-Ramp Roof Launch (world +Z south side climbing onto barn roof ridge!)
    # Starts on the rising south meadow hill around world z = bz + half_l + 20 = 521.5
    # and sweeps northward (-Z, yaw = pi) right up over the barn roof to launch skyward!
    tramp_start_x = bx - 5.2  # offset slightly west of rear door so rear portal stays open too
    tramp_start_z = bz + half_l + 18.0
    tramp_start_y = terrain_height(tramp_start_x, tramp_start_z) - 0.4
    tramp_end_z = bz + 2.0
    tramp_len = tramp_start_z - tramp_end_z  # ~32.5 m
    tramp_lip_y = floor_y + ridge_h + 1.2
    tramp_h = tramp_lip_y - tramp_start_y

    mb.add_wedge(
        (tramp_start_x, tramp_start_y, tramp_start_z),
        width=8.6,
        length=tramp_len,
        height=tramp_h,
        mat_key="timber_oak",
        yaw_rad=math.pi,  # climbs northward (-Z) onto barn roof
    )
    # Glowing gold chevron launch stripes on tractor-ramp deck
    for frac in (0.35, 0.62, 0.88):
        cz_s = tramp_start_z - tramp_len * frac
        cy_s = tramp_start_y + tramp_h * frac + 0.18
        pitch = math.atan2(tramp_h, tramp_len)
        mb.add_box((tramp_start_x, cy_s, cz_s), (6.6, 0.18, 2.2), "ramp_chevron", yaw_rad=math.pi, pitch_rad=pitch)

    # Stylized Chunky Red-and-Yellow Farm Tractor parked beside the roof ramp!
    tx, tz = bx + 9.5, bz + half_l + 11.5
    ty = terrain_height(tx, tz)
    t_yaw = math.radians(-155.0)
    # Tractor chassis & hood
    mb.add_box((tx, ty + 2.1, tz), (3.4, 2.0, 5.8), "tractor_red", yaw_rad=t_yaw)
    # Tractor cab
    cab_rx, _, cab_rz = rot_y(0.0, 0.0, -1.2, t_yaw)
    mb.add_box((tx + cab_rx, ty + 4.1, tz + cab_rz), (3.0, 2.4, 2.6), "barn_cream", yaw_rad=t_yaw)
    mb.add_box((tx + cab_rx, ty + 5.45, tz + cab_rz), (3.4, 0.35, 3.0), "tractor_yellow", yaw_rad=t_yaw)
    # Exhaust chimney
    ex_rx, _, ex_rz = rot_y(1.1, 0.0, 1.8, t_yaw)
    mb.add_frustum((tx + ex_rx, ty + 3.0, tz + ex_rz), 0.22, 0.26, 2.6, 6, "dark_iron", smooth=False)
    # 4 oversized chunky wheels (huge rear wheels, medium front wheels)
    for w_side in (-1.0, 1.0):
        for w_z, w_r, w_w in ((-1.7, 1.55, 0.95), (1.9, 1.05, 0.72)):
            wrx, _, wrz = rot_y(w_side * 2.05, 0.0, w_z, t_yaw)
            p_in = (tx + wrx * 0.86, ty + w_r - 0.15, tz + wrz * 0.86)
            p_out = (tx + wrx * 1.14, ty + w_r - 0.15, tz + wrz * 1.14)
            mb.add_oriented_cylinder(p_in, p_out, w_r, w_r, 10, "tire_dark", smooth=True)
            mb.add_oriented_cylinder(
                (tx + wrx * 1.12, ty + w_r - 0.15, tz + wrz * 1.12),
                (tx + wrx * 1.18, ty + w_r - 0.15, tz + wrz * 1.18),
                w_r * 0.52,
                w_r * 0.52,
                8,
                "tractor_yellow",
                smooth=False,
            )

    mb.finish(recalc_normals=True)

    # 9) Giant Opening Double Barn Doors (separate named node for interactive door hooks!)
    door_mb = MeshBuilder("Door_MegaMeadows_BarnHangar", mats, root)
    for side in (-1.0, 1.0):
        # Hinged at x = +-portal_hw, z = +half_l, swung wide open at 118 deg outward
        hinge = to_world(side * portal_hw, 0.0, half_l + 0.25)
        open_yaw = yaw + side * math.radians(118.0)
        leaf_w = 6.4
        leaf_h = 7.7
        # Offset leaf center along rotated -side*X
        lx_c = -side * (leaf_w * 0.5)
        dx, _, dz = rot_y(lx_c, 0.0, 0.0, open_yaw)
        dc = (hinge[0] + dx, floor_y + leaf_h * 0.5, hinge[2] + dz)
        door_mb.add_box(dc, (leaf_w, leaf_h, 0.42), "barn_red", yaw_rad=open_yaw)
        # Cream X-bracing frame on giant barn door
        door_mb.add_box((dc[0], floor_y + 0.35, dc[2]), (leaf_w + 0.1, 0.55, 0.56), "barn_cream", yaw_rad=open_yaw)
        door_mb.add_box((dc[0], floor_y + leaf_h - 0.35, dc[2]), (leaf_w + 0.1, 0.55, 0.56), "barn_cream", yaw_rad=open_yaw)
        door_mb.add_box(dc, (leaf_w * 1.18, 0.45, 0.54), "barn_cream", yaw_rad=open_yaw, roll_rad=0.82)
        door_mb.add_box(dc, (leaf_w * 1.18, 0.45, 0.54), "barn_cream", yaw_rad=open_yaw, roll_rad=-0.82)
    door_mb.finish(recalc_normals=True)

    # Garage anchor marker empty + manifest records
    garage_anchor = bpy.data.objects.new("Garage_MegaMeadows_BarnHangar", None)
    garage_anchor.location = g2b(bx, floor_y, bz)
    bpy.context.scene.collection.objects.link(garage_anchor)
    garage_anchor.parent = root

    front_door_pos = to_world(0.0, 0.0, half_l + 0.6)
    hayloft_lip = to_world(0.0, loft_y + 0.5, 19.5)

    manifest["garages"].append(
        {
            "id": "meadows_barn_hangar",
            "name": "Barn-Hangar Secret Country Garage",
            "biome": "meadows",
            "position": [_r(bx), _r(floor_y), _r(bz)],
            "door_position": [_r(front_door_pos[0]), _r(front_door_pos[1]), _r(front_door_pos[2])],
            "size": [26.0, 18.4, 33.0],
            "yaw_deg": 180.0,
            "turntable_bays": bay_world_positions,
            "hayloft_deck": [_r(hayloft_lip[0]), _r(hayloft_lip[1]), _r(hayloft_lip[2])],
        }
    )

    manifest["ramps"].append(
        {
            "id": "Ramp_MegaMeadows_BarnTractorRoof",
            "position": [_r(tramp_start_x), _r(tramp_start_y + tramp_h * 0.55), _r(tramp_start_z - tramp_len * 0.55)],
            "size": [8.6, _r(tramp_h), _r(tramp_len)],
            "launch_velocity": 32.0,
            "yaw_deg": 180.0,
        }
    )
    manifest["ramps"].append(
        {
            "id": "Ramp_MegaMeadows_BarnHayLoft",
            "position": [_r(hayloft_lip[0]), _r(hayloft_lip[1]), _r(hayloft_lip[2])],
            "size": [9.8, 1.2, 4.6],
            "launch_velocity": 22.0,
            "yaw_deg": 180.0,
        }
    )
    manifest["boost_pads"].append(
        {
            "id": "BoostPad_MegaMeadows_BarnApproach",
            "position": [_r(bx), _r(terrain_height(bx, bz - 31.0) + 0.25), _r(bz - 31.0)],
            "size": [7.5, 0.22, 10.5],
            "impulse": 26.0,
            "yaw_deg": 0.0,  # Points South (+Z) straight into the Barn-Hangar open doors!
        }
    )
    manifest["switches"].append(
        {
            "id": "Switch_MegaMeadows_BarnDoor",
            "position": [_r(bx - 10.5), _r(terrain_height(bx - 10.5, bz - 22.0)), _r(bz - 22.0)],
            "target": "meadows_barn_hangar",
            "action": "toggle_barn_doors",
            "radius": 2.4,
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_BarnHayLoft",
            "position": [_r(hayloft_lip[0]), _r(hayloft_lip[1] + 0.9), _r(hayloft_lip[2] + 3.0)],
            "category": "ability",
        }
    )
    manifest["landmarks"].append(
        {
            "id": "barn_hangar_garage",
            "name": "Barn-Hangar Secret Country Garage",
            "position": [_r(bx), _r(floor_y), _r(bz)],
            "radius": 24.0,
            "height": 24.0,
        }
    )


# ---------------------------------------------------------------------------
# 3. Multi-Arch Pastel Stone Viaduct Bridge
# ---------------------------------------------------------------------------


def build_pastel_stone_viaduct(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """Sweeping 7-arch pastel limestone viaduct bridging the northern meadow valley."""
    mb = MeshBuilder("Collider_MegaMeadows_PastelViaduct", mats, root)

    deck_hw = 5.8  # 11.6 m wide road deck
    deck_thick = 1.6
    parapet_h = 1.25
    parapet_w = 0.65
    segs = 28

    # Build continuous curved deck + low pastel stone parapet walls
    pts: list[tuple[float, float, float, float]] = []
    for i in range(segs + 1):
        u = -1.03 + 2.06 * i / segs
        pts.append(viaduct_point(u))

    for i in range(segs):
        x0, y0, z0, yaw0 = pts[i]
        x1, y1, z1, yaw1 = pts[i + 1]
        # Right vector perpendicular to eastward +Z(yaw): (cos(yaw), 0, -sin(yaw))
        # Let's define lateral offset along local +X = (cos(yaw), -sin(yaw))
        rx0, rz0 = math.cos(yaw0), -math.sin(yaw0)
        rx1, rz1 = math.cos(yaw1), -math.sin(yaw1)

        # Ensure deck ends embed cleanly below terrain
        t_top0_l = (x0 - rx0 * deck_hw, y0, z0 - rz0 * deck_hw)
        t_top0_r = (x0 + rx0 * deck_hw, y0, z0 + rz0 * deck_hw)
        t_top1_l = (x1 - rx1 * deck_hw, y1, z1 - rz1 * deck_hw)
        t_top1_r = (x1 + rx1 * deck_hw, y1, z1 + rz1 * deck_hw)

        t_bot0_l = (t_top0_l[0], y0 - deck_thick, t_top0_l[2])
        t_bot0_r = (t_top0_r[0], y0 - deck_thick, t_top0_r[2])
        t_bot1_l = (t_top1_l[0], y1 - deck_thick, t_top1_l[2])
        t_bot1_r = (t_top1_r[0], y1 - deck_thick, t_top1_r[2])

        # Top road surface (normal +Y!)
        mb.add_quad(t_top0_l, t_top1_l, t_top1_r, t_top0_r, "cobble_deck")
        # Underside soffit
        mb.add_quad(t_bot0_r, t_bot1_r, t_bot1_l, t_bot0_l, "pastel_peach")
        # Outer stone fascia sides
        mb.add_quad(t_bot0_l, t_bot1_l, t_top1_l, t_top0_l, "cream_stone")
        mb.add_quad(t_top0_r, t_top1_r, t_bot1_r, t_bot0_r, "cream_stone")

        # Low stone parapets on both sides (skip very ends so entrance is flared open)
        if 1 <= i <= segs - 2:
            for side in (-1.0, 1.0):
                mx = 0.5 * (x0 + x1) + side * (deck_hw - parapet_w * 0.5) * 0.5 * (rx0 + rx1)
                mz = 0.5 * (z0 + z1) + side * (deck_hw - parapet_w * 0.5) * 0.5 * (rz0 + rz1)
                my = 0.5 * (y0 + y1) + parapet_h * 0.5
                seg_l = math.hypot(x1 - x0, z1 - z0) + 0.25
                seg_pitch = math.atan2(y1 - y0, max(0.1, seg_l))
                seg_yaw = math.atan2(x1 - x0, z1 - z0)
                p_mat = "pastel_peach" if i % 2 == 0 else "cream_stone"
                mb.add_box((mx, my, mz), (parapet_w, parapet_h, seg_l), p_mat, yaw_rad=seg_yaw, pitch_rad=seg_pitch)

    # 8 Deep-Rooted Pastel Stone Piers & 7 Graceful Semicircular Arches across u in [-0.84, +0.84]
    pier_us = [-0.84 + (1.68 * k) / 7.0 for k in range(8)]
    pier_data = []
    for k, pu in enumerate(pier_us):
        px, py, pz, pyaw = viaduct_point(pu)
        p_ground = terrain_height(px, pz)
        p_bot = p_ground - 4.0
        p_top = py - deck_thick + 0.25
        pier_h = max(2.0, p_top - p_bot)
        # Main stone pier shaft + wider base plinth
        mb.add_box((px, p_bot + pier_h * 0.5, pz), (deck_hw * 1.92, pier_h, 3.8), "cream_stone", yaw_rad=pyaw)
        mb.add_box((px, p_bot + 2.5, pz), (deck_hw * 2.15, 5.0, 5.2), "warm_plinth", yaw_rad=pyaw)
        # Decorative mint-stone pier cap molding
        mb.add_box((px, p_top - 0.5, pz), (deck_hw * 2.08, 0.9, 4.5), "pastel_mint_stone", yaw_rad=pyaw)
        pier_data.append((px, py, pz, pyaw))

        # Periodic pastel star lampposts on deck parapet above piers 1..6
        if 1 <= k <= 6:
            rx, rz = math.cos(pyaw), -math.sin(pyaw)
            for side in (-1.0, 1.0):
                lx = px + side * (deck_hw - 0.35) * rx
                lz = pz + side * (deck_hw - 0.35) * rz
                mb.add_frustum((lx, py + parapet_h, lz), 0.22, 0.16, 3.6, 6, "brass_gold", smooth=False)
                mb.add_box((lx, py + parapet_h + 3.9, lz), (0.85, 0.85, 0.85), "window_glow", yaw_rad=pyaw)

    # 7 Semicircular Pastel Arch Rings & Mint Keystones spanning between adjacent piers
    for k in range(7):
        x0, y0, z0, _ = pier_data[k]
        x1, y1, z1, _ = pier_data[k + 1]
        mx, mz = 0.5 * (x0 + x1), 0.5 * (z0 + z1)
        span = math.hypot(x1 - x0, z1 - z0)
        arch_yaw = math.atan2(x1 - x0, z1 - z0)
        crown_y = 0.5 * (y0 + y1) - deck_thick + 0.1
        arch_r = min(span * 0.44, 11.0)
        spring_y = crown_y - arch_r * 0.65

        # 6 faceted voussoir blocks forming each semicircular arch ring
        n_v = 6
        for vi in range(n_v):
            a0 = math.pi * (vi / n_v)
            a1 = math.pi * ((vi + 1) / n_v)
            am = 0.5 * (a0 + a1)
            # Local Z along span from -span/2 to +span/2
            lz = -math.cos(am) * (span * 0.42)
            ly = spring_y + math.sin(am) * (arch_r * 0.65)
            rx, _, rz = rot_y(0.0, 0.0, lz, arch_yaw)
            tangent_pitch = math.atan2(math.cos(am) * arch_r * 0.65, math.sin(am) * span * 0.42 + 1e-4)
            is_key = vi in (2, 3)
            v_mat = "pastel_mint_stone" if is_key else ("pastel_lavender" if k % 2 == 1 else "pastel_peach")
            mb.add_box(
                (mx + rx, ly, mz + rz),
                (deck_hw * 1.98, 1.35 if is_key else 1.1, span / n_v * 1.05),
                v_mat,
                yaw_rad=arch_yaw,
                pitch_rad=tangent_pitch,
            )

    mb.finish(recalc_normals=True)

    # Two viaduct deck boost pads & midpoint item spawns
    vx_w, vy_w, vz_w, vyaw_w = viaduct_point(-0.36)
    vx_e, vy_e, vz_e, vyaw_e = viaduct_point(0.36)
    vx_c, vy_c, vz_c, _ = viaduct_point(0.0)

    manifest["boost_pads"].append(
        {
            "id": "BoostPad_MegaMeadows_ViaductWest",
            "position": [_r(vx_w), _r(vy_w + 0.14), _r(vz_w)],
            "size": [6.5, 0.2, 10.0],
            "impulse": 28.0,
            "yaw_deg": _r(math.degrees(vyaw_w)),
        }
    )
    manifest["boost_pads"].append(
        {
            "id": "BoostPad_MegaMeadows_ViaductEast",
            "position": [_r(vx_e), _r(vy_e + 0.14), _r(vz_e)],
            "size": [6.5, 0.2, 10.0],
            "impulse": 28.0,
            "yaw_deg": _r(math.degrees(vyaw_e) + 180.0),
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_ViaductCrown",
            "position": [_r(vx_c), _r(vy_c + 1.1), _r(vz_c)],
            "category": "patch",
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_ViaductUnderpass",
            "position": [_r(vx_c), _r(terrain_height(vx_c, vz_c) + 1.1), _r(vz_c)],
            "category": "box",
        }
    )
    manifest["landmarks"].append(
        {
            "id": "pastel_stone_viaduct",
            "name": "Pastel Stone Seven-Arch Viaduct",
            "position": [_r(vx_c), _r(vy_c), _r(vz_c)],
            "radius": 165.0,
            "height": 27.0,
        }
    )


# ---------------------------------------------------------------------------
# 4. Giant Colorful Star-Flower Arches & Manicured Hedgerow Maze
# ---------------------------------------------------------------------------


def build_star_flower_arches(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """5 Giant Kirby Star-Flower Arches framing key meadow routes & bridge crossings."""
    vx_c, vy_c, vz_c, vyaw_c = viaduct_point(0.0)
    arch_specs = [
        ("NorthGateway", 0.0, 382.0, None, 0.0, 10.5, 14.5, "petal_yellow"),
        ("ViaductCrown", vx_c, vz_c, vy_c, math.degrees(vyaw_c), 7.4, 12.2, "petal_magenta"),
        ("BarnWelcome", BARN_X, BARN_Z - 35.0, None, 0.0, 9.5, 13.5, "petal_coral"),
        ("WestCanyonGate", -152.0, 495.0, None, 72.0, 10.0, 14.0, "petal_sky"),
        ("EastHarborGate", 152.0, 495.0, None, -72.0, 10.0, 14.0, "petal_yellow"),
    ]

    mb = MeshBuilder("Collider_MegaMeadows_StarFlowerArches", mats, root)
    for name, ax, az, forced_y, yaw_deg, half_span, arch_h, petal_mat in arch_specs:
        yaw = math.radians(yaw_deg)
        # Base ground height on both arch feet
        lx_f, _, lz_f = rot_y(-half_span, 0.0, 0.0, yaw)
        rx_f, _, rz_f = rot_y(half_span, 0.0, 0.0, yaw)
        base_y = forced_y if forced_y is not None else min(
            terrain_height(ax + lx_f, az + lz_f),
            terrain_height(ax + rx_f, az + rz_f),
        )
        foot_bury = 0.4 if forced_y is not None else 3.2

        # Curved emerald stem arch (13 points from left foot over crown to right foot)
        stem_pts: list[tuple[float, float, float]] = []
        steps = 12
        for i in range(steps + 1):
            ang = math.pi * (1.0 - i / steps)  # pi -> 0
            lx = math.cos(ang) * half_span
            ly = math.sin(ang) * arch_h
            if i in (0, steps):
                ly -= foot_bury
            wx_o, _, wz_o = rot_y(lx, 0.0, 0.0, yaw)
            stem_pts.append((ax + wx_o, base_y + ly, az + wz_o))
        mb.add_tube_polyline(stem_pts, 0.92, 7, "stem_green")

        # Pastel stone planter bases at both arch feet
        if forced_y is None:
            for side in (-1.0, 1.0):
                fx, _, fz = rot_y(side * half_span, 0.0, 0.0, yaw)
                fy = terrain_height(ax + fx, az + fz)
                mb.add_frustum((ax + fx, fy - 2.8, az + fz), 2.1, 1.7, 4.2, 7, "cream_stone", smooth=False)

        # Oversized lush leaf buttresses halfway up each arch leg
        for side in (-1.0, 1.0):
            ang = math.pi * 0.25 if side > 0 else math.pi * 0.75
            lx = math.cos(ang) * (half_span + 0.8)
            ly = math.sin(ang) * arch_h
            wx_o, _, wz_o = rot_y(lx, 0.0, 0.0, yaw)
            mb.add_box(
                (ax + wx_o, base_y + ly, az + wz_o),
                (3.6, 0.55, 1.8),
                "hedge_bright",
                yaw_rad=yaw,
                roll_rad=side * 0.55,
            )

        # Giant 5-Petal Star-Flower Blossom crowning the arch apex!
        crown_y = base_y + arch_h + 0.7
        for p_idx in range(5):
            pa = math.pi * 0.5 + (2.0 * math.pi * p_idx) / 5.0
            plx = math.cos(pa) * 2.45
            ply = math.sin(pa) * 2.45
            px_o, _, pz_o = rot_y(plx, 0.0, 0.0, yaw)
            mb.add_box(
                (ax + px_o, crown_y + ply, az + pz_o),
                (2.3, 2.7, 0.72),
                petal_mat,
                yaw_rad=yaw,
                roll_rad=pa - math.pi * 0.5,
            )
        mb.add_star((ax, crown_y, az), 2.1, 0.95, 1.15, "star_core", yaw_rad=yaw)

        if name in ("NorthGateway", "WestCanyonGate", "EastHarborGate"):
            manifest["item_spawns"].append(
                {
                    "id": f"PatchSpawn_MegaMeadows_{name}",
                    "position": [_r(ax), _r(terrain_height(ax, az) + 1.2), _r(az)],
                    "category": "patch",
                }
            )

    mb.finish(recalc_normals=True)


def build_hedgerow_maze(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """Terrain-hugging manicured emerald hedgerow maze at (-58, 488) with wide drivable
    corridors, corner star topiaries, central secret switch plaza, and hop ramp.
    """
    mb = MeshBuilder("Collider_MegaMeadows_HedgerowMaze", mats, root)
    cx, cz = MAZE_CX, MAZE_CZ

    def add_hedge_segment(x0: float, z0: float, x1: float, z1: float, thickness: float = 2.4, height: float = 3.6) -> None:
        """Subdivide wall segment every ~6 m so it hugs terrain_height(x, z) cleanly."""
        dist = math.hypot(x1 - x0, z1 - z0)
        steps = max(1, int(math.ceil(dist / 6.5)))
        yaw = math.atan2(x1 - x0, z1 - z0)
        for i in range(steps):
            t0 = i / steps
            t1 = (i + 1) / steps
            tm = 0.5 * (t0 + t1)
            mx = x0 + (x1 - x0) * tm
            mz = z0 + (z1 - z0) * tm
            ya = terrain_height(x0 + (x1 - x0) * t0, z0 + (z1 - z0) * t0)
            yb = terrain_height(x0 + (x1 - x0) * t1, z0 + (z1 - z0) * t1)
            ym = min(ya, yb, terrain_height(mx, mz))
            seg_len = dist / steps + 0.35
            bury = 2.4
            h_total = height + bury + abs(yb - ya) * 0.5
            # Deep emerald hedge body + slightly inset sunlit bright-lime topiary crown
            mb.add_box((mx, ym - bury + h_total * 0.5, mz), (thickness, h_total, seg_len), "hedge_deep", yaw_rad=yaw)
            mb.add_box(
                (mx, ym - bury + h_total + 0.38, mz),
                (thickness * 0.78, 0.85, seg_len * 0.96),
                "hedge_bright",
                yaw_rad=yaw,
            )

    # Outer square perimeter (42 m x 42 m) with 4 wide 10 m cardinal drive-through gates!
    hs = 21.0
    gate_hw = 5.2
    # North & South walls
    for sz in (-hs, hs):
        add_hedge_segment(cx - hs, cz + sz, cx - gate_hw, cz + sz)
        add_hedge_segment(cx + gate_hw, cz + sz, cx + hs, cz + sz)
    # West & East walls
    for sx in (-hs, hs):
        add_hedge_segment(cx + sx, cz - hs, cx + sx, cz - gate_hw)
        add_hedge_segment(cx + sx, cz + gate_hw, cx + sx, cz + hs)

    # Inner manicured labyrinth baffle ring (radius ~11.5 m, 7.5 m drivable lanes)
    ir = 11.5
    add_hedge_segment(cx - ir, cz - ir, cx + 3.0, cz - ir, thickness=2.1, height=3.2)
    add_hedge_segment(cx - 3.0, cz + ir, cx + ir, cz + ir, thickness=2.1, height=3.2)
    add_hedge_segment(cx - ir, cz - 3.0, cx - ir, cz + ir, thickness=2.1, height=3.2)
    add_hedge_segment(cx + ir, cz - ir, cx + ir, cz + 3.0, thickness=2.1, height=3.2)

    # 4 Corner Ornamental Topiary Pedestals crowned with golden stars
    for sx in (-hs, hs):
        for sz in (-hs, hs):
            tx, tz = cx + sx, cz + sz
            ty = terrain_height(tx, tz)
            mb.add_frustum((tx, ty - 2.2, tz), 2.1, 1.8, 3.4, 6, "cream_stone", smooth=False)
            mb.add_frustum((tx, ty + 1.2, tz), 1.9, 1.4, 2.2, 8, "hedge_bright", smooth=True)
            mb.add_frustum((tx, ty + 3.4, tz), 1.4, 0.0, 2.1, 8, "hedge_bright", smooth=True)
            mb.add_star((tx, ty + 6.2, tz), 1.05, 0.48, 0.38, "star_core", yaw_rad=0.4)

    # Central Maze Heart Plaza (pastel stone dais + spring hop ramp + secret switch)
    center_y = terrain_height(cx, cz)
    mb.add_frustum((cx, center_y - 2.4, cz), 5.6, 5.2, 2.9, 8, "pastel_peach", smooth=False)
    mb.add_ring((cx, center_y + 0.56, cz), 4.6, 3.6, 0.16, 8, "pastel_mint_stone", smooth=False)

    # Playful hop ramp exiting north from maze center so racers can vault over hedges!
    ramp_x, ramp_z = cx, cz - 4.8
    ramp_y = terrain_height(ramp_x, ramp_z) - 0.5
    mb.add_wedge((ramp_x, ramp_y, ramp_z + 3.2), width=4.8, length=6.4, height=2.6, mat_key="timber_oak", yaw_rad=math.pi)
    mb.add_box((ramp_x, ramp_y + 1.6, ramp_z), (3.6, 0.16, 2.0), "ramp_chevron", yaw_rad=math.pi, pitch_rad=0.38)

    mb.finish(recalc_normals=True)

    manifest["ramps"].append(
        {
            "id": "Ramp_MegaMeadows_MazeHop",
            "position": [_r(ramp_x), _r(ramp_y + 1.3), _r(ramp_z)],
            "size": [4.8, 2.6, 6.4],
            "launch_velocity": 19.5,
            "yaw_deg": 180.0,
        }
    )
    manifest["switches"].append(
        {
            "id": "Switch_MegaMeadows_MazeHeart",
            "position": [_r(cx), _r(center_y + 0.55), _r(cz + 2.2)],
            "target": "Updraft_MegaMeadows_WestWindmill",
            "action": "supercharge_meadow_updraft",
            "radius": 2.4,
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_MazeCenter",
            "position": [_r(cx), _r(center_y + 1.5), _r(cz)],
            "category": "ability",
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_MazeLaneW",
            "position": [_r(cx - 16.0), _r(terrain_height(cx - 16.0, cz) + 1.0), _r(cz)],
            "category": "box",
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_MazeLaneE",
            "position": [_r(cx + 16.0), _r(terrain_height(cx + 16.0, cz) + 1.0), _r(cz)],
            "category": "box",
        }
    )
    manifest["landmarks"].append(
        {
            "id": "hedgerow_maze",
            "name": "Emerald Topiary Hedgerow Maze",
            "position": [_r(cx), _r(center_y), _r(cz)],
            "radius": 24.0,
            "height": 6.5,
        }
    )


# ---------------------------------------------------------------------------
# 5. Southern Coastal Cliff Mega Launch Ramp Overlooking the Sea
# ---------------------------------------------------------------------------


def build_coastal_cliff_mega_ramp(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """Dramatic cantilevered timber-and-pastel-stone Mega Launch Ramp perched on the
    southern coastal bluff overlooking the turquoise sea, paired with a coastal updraft!
    """
    rx = CLIFF_RAMP_X
    z_start = 620.0
    z_end = 652.0  # Cantilevers boldly over the plunging coastal cliff
    length = z_end - z_start  # 32 m
    width = 13.6
    y_start = terrain_height(rx, z_start) - 0.3
    y_lip = 36.2

    # Check actual southern coast distance at this heading to confirm dramatic sea overlook
    theta = math.atan2(z_end, rx)
    _cr = coast_radius(theta)  # ~690 m -> cliff edge right ahead!

    mb = MeshBuilder("Collider_MegaMeadows_CoastalCliffRamp", mats, root)

    # Smooth 4-segment upward-curving launch deck (gently kicks steeper toward lip!)
    segs = 6
    hw = width * 0.5
    deck_t = 1.35
    for i in range(segs):
        t0 = i / segs
        t1 = (i + 1) / segs
        z0 = z_start + length * t0
        z1 = z_start + length * t1
        # Concave ski-jump curve: y(t) = y_start + (y_lip - y_start) * (0.45*t + 0.55*t^1.75)
        y0 = y_start + (y_lip - y_start) * (0.45 * t0 + 0.55 * (t0**1.75))
        y1 = y_start + (y_lip - y_start) * (0.45 * t1 + 0.55 * (t1**1.75))

        p0l = (rx - hw, y0, z0)
        p0r = (rx + hw, y0, z0)
        p1l = (rx - hw, y1, z1)
        p1r = (rx + hw, y1, z1)
        b0l = (rx - hw, y0 - deck_t, z0)
        b0r = (rx + hw, y0 - deck_t, z0)
        b1l = (rx - hw, y1 - deck_t, z1)
        b1r = (rx + hw, y1 - deck_t, z1)

        # Top deck (normal +Y!)
        mb.add_quad(p0l, p1l, p1r, p0r, "timber_oak")
        # Underside & sides
        mb.add_quad(b0r, b1r, b1l, b0l, "pastel_peach")
        mb.add_quad(b0l, b1l, p1l, p0l, "cream_stone")
        mb.add_quad(p0r, p1r, b1r, b0r, "cream_stone")

        # Glowing gold launch chevrons along deck center
        if i >= 1:
            zm = 0.5 * (z0 + z1)
            ym = 0.5 * (y0 + y1) + 0.14
            pitch = math.atan2(y1 - y0, z1 - z0)
            mb.add_box((rx, ym, zm), (width * 0.62, 0.18, 2.2), "ramp_chevron", pitch_rad=pitch)

        # Low timber guardrails flanking deck
        for side in (-1.0, 1.0):
            zm = 0.5 * (z0 + z1)
            ym = 0.5 * (y0 + y1) + 0.6
            pitch = math.atan2(y1 - y0, z1 - z0)
            seg_l = math.hypot(z1 - z0, y1 - y0) + 0.2
            mb.add_box((rx + side * (hw - 0.35), ym, zm), (0.65, 1.1, seg_l), "barn_cream", pitch_rad=pitch)

    # Heavy cliff buttress stone piers plunging deep into the coastal bluff
    for pz in (632.0, 642.0, 650.0):
        t = (pz - z_start) / length
        py_top = y_start + (y_lip - y_start) * (0.45 * t + 0.55 * (t**1.75)) - deck_t + 0.2
        py_bot = terrain_height(rx, pz) - 4.5
        ph = max(2.0, py_top - py_bot)
        for side in (-1.0, 1.0):
            mb.add_box((rx + side * (hw - 1.6), py_bot + ph * 0.5, pz), (2.6, ph, 2.8), "warm_plinth")
        # Cross-bracing timber tie beam
        mb.add_box((rx, py_top - 2.2, pz), (width - 2.0, 1.1, 1.1), "timber_dark")

    # Tall colorful pennant flagpoles framing the mega launch lip
    for side, p_mat in ((-1.0, "sail_pink"), (1.0, "sail_cyan")):
        fx = rx + side * (hw + 0.3)
        mb.add_frustum((fx, y_lip - 0.5, z_end - 0.6), 0.24, 0.14, 7.5, 6, "brass_gold", smooth=False)
        mb.add_tri(
            (fx, y_lip + 6.9, z_end - 0.6),
            (fx, y_lip + 4.9, z_end - 0.6),
            (fx + side * 0.4, y_lip + 5.9, z_end + 3.2),
            p_mat,
        )
        mb.add_tri(
            (fx, y_lip + 4.9, z_end - 0.6),
            (fx, y_lip + 6.9, z_end - 0.6),
            (fx + side * 0.4, y_lip + 5.9, z_end + 3.2),
            p_mat,
        )

    mb.finish(recalc_normals=True)

    # Run-up boost pad + Mega Launch Ramp + Sea-Breeze Updraft catching gliders off the cliff
    runup_z = 606.0
    manifest["boost_pads"].append(
        {
            "id": "BoostPad_MegaMeadows_CliffRunup",
            "position": [_r(rx), _r(terrain_height(rx, runup_z) + 0.25), _r(runup_z)],
            "size": [8.5, 0.22, 11.5],
            "impulse": 32.0,
            "yaw_deg": 0.0,  # Straight South (+Z) onto the Cliff Mega Launch Ramp!
        }
    )
    manifest["ramps"].append(
        {
            "id": "Ramp_MegaMeadows_CoastalCliff",
            "position": [_r(rx), _r(0.5 * (y_start + y_lip)), _r(0.5 * (z_start + z_end))],
            "size": [width, _r(y_lip - y_start), length],
            "launch_velocity": 36.0,
            "yaw_deg": 0.0,
        }
    )
    manifest["updrafts"].append(
        {
            "id": "Updraft_MegaMeadows_CoastalCliff",
            "position": [_r(rx), _r(terrain_height(rx, 668.0) + 4.0), 668.0],
            "radius": 16.0,
            "height": 52.0,
            "lift": 24.0,
        }
    )
    manifest["item_spawns"].append(
        {
            "id": "PatchSpawn_MegaMeadows_CliffLip",
            "position": [_r(rx), _r(y_lip + 1.5), _r(z_end - 1.5)],
            "category": "ability",
        }
    )
    manifest["landmarks"].append(
        {
            "id": "coastal_cliff_ramp",
            "name": "Southern Coastal Cliff Mega Launch Ramp",
            "position": [_r(rx), _r(y_lip), _r(z_end)],
            "radius": 22.0,
            "height": 14.0,
        }
    )


# ---------------------------------------------------------------------------
# 6. Meadows Star Launch Cannon Aimed Straight Back into Downtown (0, 0)
# ---------------------------------------------------------------------------


def build_downtown_star_cannon(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """Iconic Kirby Star Launch Cannon at (0, 495) aimed straight North (-Z) into Downtown!"""
    cx, cz = CANNON_X, CANNON_Z
    min_y, max_y = footprint_min_max_y(cx, cz, 8.0, 8.0)
    dais_y = max_y + 0.65
    yaw = math.pi  # Straight North (-Z) toward Downtown (0, 0)
    pitch = math.radians(38.0)  # High ballistic arc soaring clear over the Viaduct Arch!

    mb = MeshBuilder("Collider_MegaMeadows_DowntownCannon", mats, root)

    # Stepped pastel stone star-dais planted deep into hillside
    dais_bot = min_y - 3.5
    mb.add_frustum((cx, dais_bot, cz), 8.2, 7.6, dais_y - dais_bot, 10, "warm_plinth", smooth=False)
    mb.add_frustum((cx, dais_y, cz), 6.2, 5.8, 0.85, 10, "cream_stone", smooth=False)
    mb.add_ring((cx, dais_y + 0.92, cz), 5.4, 4.4, 0.16, 10, "cannon_glow", smooth=False)

    # Heavy twin brass cannon trunnion cheeks
    pivot_y = dais_y + 3.2
    for side in (-1.0, 1.0):
        mb.add_box((cx + side * 2.55, dais_y + 2.3, cz), (0.85, 3.2, 4.4), "brass_gold", yaw_rad=yaw)

    # Chunky tilted Star Launch Cannon Barrel pointing straight North (-Z) at 38 deg pitch
    dir_y = math.sin(pitch)
    dir_z = -math.cos(pitch)  # North (-Z)
    breech = (cx, pivot_y - dir_y * 2.6, cz - dir_z * 2.6)
    muzzle = (cx, pivot_y + dir_y * 6.8, cz + dir_z * 6.8)
    mb.add_oriented_cylinder(breech, muzzle, 2.35, 2.05, 12, "cannon_blue", smooth=True)
    # Flared golden brass breech & glowing cyan muzzle collar
    breech_cap = (cx, pivot_y - dir_y * 3.3, cz - dir_z * 3.3)
    muzzle_lip = (cx, pivot_y + dir_y * 7.5, cz + dir_z * 7.5)
    mb.add_oriented_cylinder(breech_cap, breech, 1.65, 2.48, 12, "brass_gold", smooth=True)
    mb.add_oriented_cylinder(
        (cx, pivot_y + dir_y * 6.3, cz + dir_z * 6.3),
        muzzle_lip,
        2.32,
        2.45,
        12,
        "cannon_glow",
        smooth=True,
    )
    # Side star emblems mounted on cannon barrel flanks
    for side in (-1.0, 1.0):
        mb.add_star(
            (cx + side * 2.35, pivot_y + dir_y * 1.6, cz + dir_z * 1.6),
            1.45,
            0.65,
            0.42,
            "star_core",
            yaw_rad=side * math.pi * 0.5,
        )

    mb.finish(recalc_normals=True)

    # Named cannon node for interactive triggers
    cannon_node = bpy.data.objects.new("Cannon_MegaMeadows_Downtown", None)
    cannon_node.location = g2b(cx, dais_y + 1.0, cz)
    bpy.context.scene.collection.objects.link(cannon_node)
    cannon_node.parent = root

    manifest["cannons"].append(
        {
            "id": "Cannon_MegaMeadows_Downtown",
            "name": "Meadows Star Launch Cannon",
            "position": [_r(cx), _r(dais_y + 1.0), _r(cz)],
            "muzzle_position": [_r(muzzle_lip[0]), _r(muzzle_lip[1]), _r(muzzle_lip[2])],
            "target": [0.0, 28.0, 0.0],
            "yaw_deg": 180.0,
            "pitch_deg": 38.0,
            "launch_speed": 96.0,
            "trigger_radius": 5.0,
        }
    )
    manifest["landmarks"].append(
        {
            "id": "downtown_star_cannon",
            "name": "Meadows Downtown Star Launch Cannon",
            "position": [_r(cx), _r(dais_y), _r(cz)],
            "radius": 10.0,
            "height": 11.0,
        }
    )


# ---------------------------------------------------------------------------
# 7. Two Sweeping Hilltop Clover-Loop Grind Rails (Rail_MegaMeadows_*)
# ---------------------------------------------------------------------------


def _catmull_rom_sample(pts: list[tuple[float, float, float]], subdivisions: int = 3) -> list[tuple[float, float, float]]:
    """Smooth Catmull-Rom spline interpolation for sweeping grind rails."""
    out: list[tuple[float, float, float]] = []
    n = len(pts)
    for i in range(n - 1):
        p0 = Vector(pts[max(0, i - 1)])
        p1 = Vector(pts[i])
        p2 = Vector(pts[i + 1])
        p3 = Vector(pts[min(n - 1, i + 2)])
        steps = subdivisions
        for s in range(steps):
            t = s / steps
            t2 = t * t
            t3 = t2 * t
            q = 0.5 * (
                (2.0 * p1)
                + (-p0 + p2) * t
                + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
            )
            out.append((q.x, q.y, q.z))
    out.append(pts[-1])
    return out


def build_clover_grind_rails(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    """Build 2 sweeping hilltop clover-loop grind rails planted on terrain_height."""
    # Rail 1: West Clover-Loop (Viaduct West -> West Windmill Balcony -> South Ridge -> Maze Rim -> Cannon Dais)
    west_ctrl_xz_h = [
        (-132.0, 468.0, 2.2),
        (-125.0, 505.0, 6.5),
        (-108.0, 540.0, 11.2),  # Sweeps right around West Windmill balcony!
        (-86.0, 572.0, 9.8),
        (-52.0, 598.0, 7.6),
        (-28.0, 566.0, 5.4),
        (-26.0, 522.0, 4.8),    # Skims past Hedgerow Maze east flank
        (-18.0, 480.0, 3.0),    # Drops smoothly near Central Star Cannon
    ]
    # Rail 2: East Windmill Clover-Loop (Barn Hay-Loft -> East Windmill -> South Windmill -> Barn Tractor Ramp)
    east_ctrl_xz_h = [
        (55.0, 460.0, 9.2),     # Launches out from Barn-Hangar Hay-Loft front!
        (88.0, 472.0, 10.6),
        (122.0, 512.0, 12.0),   # Sweeps dramatically around East Windmill!
        (114.0, 558.0, 11.2),
        (68.0, 598.0, 9.5),
        (14.0, 624.0, 10.4),    # Skims South Windmill coastal crest!
        (18.0, 572.0, 7.4),
        (42.0, 526.0, 4.2),     # Feeds right toward Barn Tractor-Ramp Roof Launch!
    ]

    rail_defs = [
        ("Rail_MegaMeadows_WestCloverLoop", west_ctrl_xz_h, "rail_clover"),
        ("Rail_MegaMeadows_EastWindmillLoop", east_ctrl_xz_h, "rail_gold"),
    ]

    for rail_id, ctrl_specs, mat_key in rail_defs:
        ctrl_pts = [(x, terrain_height(x, z) + h_off, z) for (x, z, h_off) in ctrl_specs]
        smooth_pts = _catmull_rom_sample(ctrl_pts, subdivisions=3)

        mb = MeshBuilder(rail_id, mats, root)
        mb.add_tube_polyline(smooth_pts, 0.30, 6, mat_key)

        # Grounded support pylons every 3rd sample + endpoints
        for i in range(0, len(smooth_pts), 3):
            px, py, pz = smooth_pts[i]
            gy = terrain_height(px, pz)
            mb.add_oriented_cylinder(
                (px, gy - 2.2, pz),
                (px, py - 0.25, pz),
                0.28,
                0.20,
                5,
                "timber_dark",
                smooth=False,
            )
            mb.add_frustum((px, gy - 2.2, pz), 0.72, 0.55, 2.6, 5, "warm_plinth", smooth=False)

        mb.finish(recalc_normals=False)

        manifest["rails"].append(
            {
                "id": rail_id,
                "points": [[_r(p[0]), _r(p[1]), _r(p[2])] for p in smooth_pts],
            }
        )


# ---------------------------------------------------------------------------
# 8. Gameplay Markers, Switches, Destructibles, Updraft Rings & Meadow Dressing
# ---------------------------------------------------------------------------


def build_gameplay_props_and_dressing(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    manifest: dict[str, Any],
) -> None:
    # Add 3rd meadow switch at South Windmill plaza (Windmill Overdrive)
    sw_x, sw_z = 0.0, 595.0
    sw_y = terrain_height(sw_x, sw_z)
    manifest["switches"].append(
        {
            "id": "Switch_MegaMeadows_WindmillOverdrive",
            "position": [_r(sw_x), _r(sw_y), _r(sw_z)],
            "target": "Updraft_MegaMeadows_SouthWindmill",
            "action": "boost_windmill_drafts",
            "radius": 2.4,
        }
    )

    # Extra scenic item spawns across hills & pasture approaches
    extra_spawns = [
        ("PatchSpawn_MegaMeadows_WestHillTrail", -62.0, 548.0, "patch"),
        ("PatchSpawn_MegaMeadows_EastHillTrail", 82.0, 535.0, "patch"),
        ("PatchSpawn_MegaMeadows_SouthRidge", -22.0, 608.0, "box"),
        ("PatchSpawn_MegaMeadows_BarnYard", 36.0, 472.0, "box"),
        ("PatchSpawn_MegaMeadows_MeadowCross", 15.0, 448.0, "patch"),
    ]
    for sid, sx, sz, cat in extra_spawns:
        manifest["item_spawns"].append(
            {
                "id": sid,
                "position": [_r(sx), _r(terrain_height(sx, sz) + 1.0), _r(sz)],
                "category": cat,
            }
        )

    # 10 Fun Countryside Destructibles (Hay Bales, Apple Barrels, Pastel Farm Crates)
    destructible_specs = [
        ("Destructible_MegaMeadows_HayBale01", 32.0, 488.0, "hay_bale"),
        ("Destructible_MegaMeadows_HayBale02", 78.0, 476.0, "hay_bale"),
        ("Destructible_MegaMeadows_HayBale03", 72.0, 514.0, "hay_bale"),
        ("Destructible_MegaMeadows_HayBale04", -32.0, 542.0, "hay_bale"),
        ("Destructible_MegaMeadows_Barrel01", 40.0, 456.0, "apple_barrel"),
        ("Destructible_MegaMeadows_Barrel02", -84.0, 526.0, "apple_barrel"),
        ("Destructible_MegaMeadows_Barrel03", 96.0, 512.0, "apple_barrel"),
        ("Destructible_MegaMeadows_Crate01", -24.0, 465.0, "farm_crate"),
        ("Destructible_MegaMeadows_Crate02", 18.0, 545.0, "farm_crate"),
        ("Destructible_MegaMeadows_Crate03", -34.0, 622.0, "farm_crate"),
    ]
    # Build reusable shared meshes for instanced gameplay markers (keeps GLB compact & WASM-friendly!)
    def make_instance(name: str, mesh: bpy.types.Mesh, pos_gltf: tuple[float, float, float]) -> None:
        obj = bpy.data.objects.new(name, mesh)
        obj.location = g2b(*pos_gltf)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = root

    mb_hay = MeshBuilder("Shared_HayBale", mats, root)
    mb_hay.add_oriented_cylinder((-1.3, 1.05, 0.0), (1.3, 1.05, 0.0), 1.15, 1.15, 8, "hay_gold", smooth=True)
    mesh_hay = mb_hay.to_mesh(recalc_normals=True)

    mb_barrel = MeshBuilder("Shared_AppleBarrel", mats, root)
    mb_barrel.add_frustum((0.0, -0.1, 0.0), 0.95, 1.05, 1.0, 8, "barrel_wood", smooth=True)
    mb_barrel.add_frustum((0.0, 0.9, 0.0), 1.05, 0.92, 1.0, 8, "barrel_wood", smooth=True)
    mb_barrel.add_ring((0.0, 0.45, 0.0), 1.06, 0.95, 0.16, 8, "dark_iron", smooth=False)
    mb_barrel.add_ring((0.0, 1.45, 0.0), 1.06, 0.95, 0.16, 8, "dark_iron", smooth=False)
    mesh_barrel = mb_barrel.to_mesh(recalc_normals=True)

    mb_crate = MeshBuilder("Shared_FarmCrate", mats, root)
    mb_crate.add_box((0.0, 1.05, 0.0), (2.2, 2.2, 2.2), "crate_pastel", yaw_rad=0.35)
    mb_crate.add_box((0.0, 1.05, 0.0), (2.3, 0.35, 2.3), "timber_oak", yaw_rad=0.35)
    mesh_crate = mb_crate.to_mesh(recalc_normals=True)

    mb_switch = MeshBuilder("Shared_MeadowSwitch", mats, root)
    mb_switch.add_frustum((0.0, -1.2, 0.0), 1.6, 1.35, 1.8, 8, "cream_stone", smooth=False)
    mb_switch.add_frustum((0.0, 0.6, 0.0), 1.05, 0.95, 0.55, 8, "switch_ruby", smooth=False)
    mesh_switch = mb_switch.to_mesh(recalc_normals=True)

    mb_spawn = MeshBuilder("Shared_SpawnRing", mats, root)
    mb_spawn.add_ring((0.0, -0.72, 0.0), 1.45, 1.05, 0.14, 8, "spawn_ring", smooth=False)
    mesh_spawn = mb_spawn.to_mesh(recalc_normals=False)

    destructible_meshes = {
        "hay_bale": mesh_hay,
        "apple_barrel": mesh_barrel,
        "farm_crate": mesh_crate,
    }

    for did, dx, dz, kind in destructible_specs:
        dy = terrain_height(dx, dz)
        make_instance(did, destructible_meshes[kind], (dx, dy, dz))
        manifest["destructibles"].append(
            {
                "id": did,
                "kind": kind,
                "position": [_r(dx), _r(dy + 1.0), _r(dz)],
                "radius": 1.6,
                "hp": 1,
            }
        )

    # Boost Pad visual strips (matching manifest boost_pads)
    for bp in manifest["boost_pads"]:
        px, py, pz = bp["position"]
        sx, sy, sz = bp["size"]
        yaw = math.radians(bp["yaw_deg"])
        mb_bp = MeshBuilder(bp["id"], mats, root)
        mb_bp.add_box((px, py, pz), (sx, sy, sz), "dark_iron", yaw_rad=yaw)
        for z_off in (-sz * 0.28, 0.0, sz * 0.28):
            rx, _, rz = rot_y(0.0, 0.0, z_off, yaw)
            mb_bp.add_box((px + rx, py + sy * 0.6, pz + rz), (sx * 0.78, 0.12, sz * 0.18), "boost_glow", yaw_rad=yaw)
        mb_bp.finish(recalc_normals=True)

    # Interactive Meadow Switch pedestals (instanced, matching manifest switches)
    for sw in manifest["switches"]:
        px, py, pz = sw["position"]
        make_instance(sw["id"], mesh_switch, (px, py, pz))

    # Item Spawn marker rings (instanced, matching manifest item_spawns)
    for sp in manifest["item_spawns"]:
        px, py, pz = sp["position"]
        make_instance(sp["id"], mesh_spawn, (px, py, pz))

    # Swirling Wind-Tunnel Updraft visual marker rings (matching manifest updrafts)
    for up in manifest["updrafts"]:
        px, py, pz = up["position"]
        ur = up["radius"]
        uh = up["height"]
        mb_u = MeshBuilder(up["id"], mats, root)
        for frac in (0.18, 0.52, 0.85):
            r_ring = ur * (0.62 + 0.25 * frac)
            mb_u.add_ring((px, py + uh * frac, pz), r_ring, r_ring - 0.45, 0.28, 12, "updraft_ring", smooth=True)
        mb_u.finish(recalc_normals=False)

    # Charming Kirby Meadow Dressing: Split-Rail Pasture Fences & Giant Oversized Meadow Daisies
    decor = MeshBuilder("Decor_MegaMeadows_PastureProps", mats, root)

    # Curved white-and-cream pasture fence lines flanking meadow trails (hug terrain_height)
    fence_arcs = [
        [(-18.0, 412.0), (-38.0, 424.0), (-58.0, 434.0), (-78.0, 444.0)],
        [(20.0, 412.0), (42.0, 424.0), (66.0, 435.0), (92.0, 446.0)],
        [(84.0, 494.0), (92.0, 512.0), (96.0, 534.0), (92.0, 558.0)],
        [(-94.0, 578.0), (-72.0, 594.0), (-48.0, 605.0), (-26.0, 610.0)],
    ]
    for arc in fence_arcs:
        for i in range(len(arc)):
            fx, fz = arc[i]
            fy = terrain_height(fx, fz)
            decor.add_box((fx, fy + 0.4, fz), (0.35, 2.4, 0.35), "barn_cream")
            if i < len(arc) - 1:
                nx, nz = arc[i + 1]
                ny = terrain_height(nx, nz)
                for rh in (0.65, 1.30):
                    decor.add_oriented_cylinder(
                        (fx, fy + rh, fz),
                        (nx, ny + rh, nz),
                        0.12,
                        0.12,
                        4,
                        "barn_cream",
                        smooth=False,
                    )

    # Giant Cheerful Kirby Meadow Flowers dotting the sunny hills!
    flower_spots = [
        (-74.0, 525.0, "petal_yellow"),
        (-112.0, 520.0, "petal_magenta"),
        (-78.0, 572.0, "petal_sky"),
        (88.0, 502.0, "petal_coral"),
        (126.0, 544.0, "petal_yellow"),
        (30.0, 588.0, "petal_magenta"),
        (-28.0, 594.0, "petal_sky"),
        (22.0, 518.0, "petal_coral"),
        (-26.0, 446.0, "petal_yellow"),
        (36.0, 444.0, "petal_magenta"),
    ]
    for fx, fz, p_mat in flower_spots:
        fy = terrain_height(fx, fz)
        decor.add_frustum((fx, fy - 0.8, fz), 0.24, 0.16, 4.2, 5, "stem_green", smooth=False)
        for p_idx in range(5):
            pa = (2.0 * math.pi * p_idx) / 5.0
            decor.add_box(
                (fx + math.cos(pa) * 1.05, fy + 3.45, fz + math.sin(pa) * 1.05),
                (0.95, 0.28, 1.15),
                p_mat,
                yaw_rad=-pa,
            )
        decor.add_frustum((fx, fy + 3.4, fz), 0.72, 0.52, 0.42, 6, "star_core", smooth=False)

    decor.finish(recalc_normals=True)


# ---------------------------------------------------------------------------
# Assembly, Export, Manifest Writer & Strict GLB Verification
# ---------------------------------------------------------------------------


def build_meadows_region() -> dict[str, Any]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = create_materials()

    root = bpy.data.objects.new("Mega_Meadows", None)
    bpy.context.scene.collection.objects.link(root)

    manifest: dict[str, Any] = {
        "id": REGION_ID,
        "name": REGION_NAME,
        "model": "models/mega/meadows.glb",
        "center": [MEADOWS_CX, _r(terrain_height(MEADOWS_CX, MEADOWS_CZ)), MEADOWS_CZ],
        "radius": MEADOWS_RADIUS,
        "elevation_range": [4.0, 62.0],
        "garages": [],
        "cannons": [],
        "boost_pads": [],
        "ramps": [],
        "rails": [],
        "switches": [],
        "destructibles": [],
        "item_spawns": [],
        "updrafts": [],
        "landmarks": [],
    }

    build_hilltop_windmills(root, mats, manifest)
    build_barn_hangar_garage(root, mats, manifest)
    build_pastel_stone_viaduct(root, mats, manifest)
    build_star_flower_arches(root, mats, manifest)
    build_hedgerow_maze(root, mats, manifest)
    build_coastal_cliff_mega_ramp(root, mats, manifest)
    build_downtown_star_cannon(root, mats, manifest)
    build_clover_grind_rails(root, mats, manifest)
    build_gameplay_props_and_dressing(root, mats, manifest)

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


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def validate_glb(glb_path: Path) -> dict[str, Any]:
    data = glb_path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total_len != len(data):
        raise AssertionError(f"Invalid GLB header for {glb_path}")

    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise AssertionError("Missing JSON chunk")
    json_raw = data[20 : 20 + json_len].decode("utf-8")
    doc = json.loads(json_raw)

    # Confirm zero local absolute paths leaked into GLB metadata
    for forbidden in ("/" + "ho" + "me/", "/" + "Us" + "ers/", "C" + ":" + "\\"):
        if forbidden in json_raw:
            raise AssertionError(f"Forbidden local path leaked in GLB JSON: {forbidden}")

    scenes = doc.get("scenes", [])
    if not scenes or not scenes[0].get("nodes"):
        raise AssertionError("GLB missing valid scenes[0] with nodes")

    accessors = doc.get("accessors", [])
    meshes = doc.get("meshes", [])
    nodes = doc.get("nodes", [])
    materials = doc.get("materials", [])

    bin_len, bin_type = struct.unpack_from("<I4s", data, 20 + json_len)
    if bin_type != b"BIN\x00" or bin_len == 0:
        raise AssertionError("Missing or empty BIN chunk")

    # Count total triangles across both unique meshes and all instanced scene nodes
    total_mesh_tris = 0
    mesh_tris: list[int] = []
    for mesh in meshes:
        mt = 0
        for prim in mesh.get("primitives", []):
            idx_acc = accessors[prim["indices"]]
            mt += idx_acc["count"] // 3
        mesh_tris.append(mt)
        total_mesh_tris += mt

    total_instanced_tris = sum(mesh_tris[n["mesh"]] for n in nodes if "mesh" in n)

    node_names = [n.get("name", "") for n in nodes]
    for required_prefix in (
        "Collider_MegaMeadows_Windmill_",
        "Collider_MegaMeadows_BarnHangar",
        "Door_MegaMeadows_BarnHangar",
        "Collider_MegaMeadows_PastelViaduct",
        "Collider_MegaMeadows_CoastalCliffRamp",
        "Collider_MegaMeadows_DowntownCannon",
        "Rail_MegaMeadows_",
        "BoostPad_MegaMeadows_",
        "Switch_MegaMeadows_",
        "Destructible_MegaMeadows_",
        "PatchSpawn_MegaMeadows_",
        "Updraft_MegaMeadows_",
    ):
        if not any(name.startswith(required_prefix) for name in node_names):
            raise AssertionError(f"Missing required GLB node prefix: {required_prefix}")

    if total_instanced_tris >= 25_000:
        raise AssertionError(f"Triangle budget exceeded: {total_instanced_tris} >= 25000")
    if len(data) >= 900_000:
        raise AssertionError(f"File size budget exceeded: {len(data)} bytes >= 900 KB")

    return {
        "bytes": len(data),
        "triangles": total_instanced_tris,
        "unique_triangles": total_mesh_tris,
        "nodes": len(nodes),
        "meshes": len(meshes),
        "materials": len(materials),
        "scenes": len(scenes),
    }


def main() -> None:
    manifest = build_meadows_region()
    export_glb(GLB_OUTPUT_PATH)
    write_manifest(MANIFEST_OUTPUT_PATH, manifest)
    stats = validate_glb(GLB_OUTPUT_PATH)
    print(
        f"[OK] Exported {GLB_OUTPUT_PATH.relative_to(REPO_ROOT)} "
        f"({stats['bytes']:,} bytes | {stats['triangles']:,} tris | "
        f"{stats['nodes']} nodes | {stats['meshes']} meshes | "
        f"{stats['materials']} mats | scenes={stats['scenes']})"
    )
    print(
        f"[OK] Wrote {MANIFEST_OUTPUT_PATH.relative_to(REPO_ROOT)} "
        f"(garages={len(manifest['garages'])}, cannons={len(manifest['cannons'])}, "
        f"boost_pads={len(manifest['boost_pads'])}, ramps={len(manifest['ramps'])}, "
        f"rails={len(manifest['rails'])}, switches={len(manifest['switches'])}, "
        f"destructibles={len(manifest['destructibles'])}, item_spawns={len(manifest['item_spawns'])}, "
        f"updrafts={len(manifest['updrafts'])}, landmarks={len(manifest['landmarks'])})"
    )


if __name__ == "__main__":
    main()
