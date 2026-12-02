#!/usr/bin/env python3
"""Blender 5.2 generator for Starstride's Sunport Mega-Downtown (r <= 240 m).

Run headless with Blender 5.2+:
    blender --background --python tools/mega_island/region_city.py

Outputs:
    assets/models/mega/city.glb
    tools/mega_island/city.json

Coordinate contract:
    - glTF +Y up, -Z north, +Z south, +X east, -X west, 1 unit = 1 meter.
    - No flat circular ground disc: every landmark, skyscraper, arch, pylon,
      and prop is planted directly onto `terrain_height(x, z)` from mega_field.py.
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
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mega_field import BIOME_CENTERS, GARAGE_ANCHORS, terrain_height

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GLB_PATH = REPO_ROOT / "assets" / "models" / "mega" / "city.glb"
MANIFEST_PATH = Path(__file__).resolve().parent / "city.json"


# ---------------------------------------------------------------------------
# Coordinate, Terrain & Material Helpers (glTF +Y up <-> Blender +Z up)
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (x, y_up, z) to Blender (x, -z, y_up)."""
    return Vector((x, -z, y))


def r3(v: float) -> float:
    return round(float(v), 3)


def v3(x: float, y: float, z: float) -> list[float]:
    return [r3(x), r3(y), r3(z)]


def footprint_heights(cx: float, cz: float, radius: float, samples: int = 12) -> tuple[float, float, float]:
    """Return (center_y, min_y, max_y) sampled across a circular footprint."""
    cy = terrain_height(cx, cz)
    lo, hi = cy, cy
    for i in range(samples):
        ang = 2.0 * math.pi * i / samples
        ca, sa = math.cos(ang), math.sin(ang)
        for frac in (0.5, 1.0):
            y = terrain_height(cx + radius * frac * ca, cz + radius * frac * sa)
            if y < lo:
                lo = y
            if y > hi:
                hi = y
    return cy, lo, hi


def srgb_to_linear_channel(c: float) -> float:
    c = max(0.0, min(1.0, c))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    r = srgb_to_linear_channel(int(h[0:2], 16) / 255.0)
    g = srgb_to_linear_channel(int(h[2:4], 16) / 255.0)
    b = srgb_to_linear_channel(int(h[4:6], 16) / 255.0)
    return (r, g, b, alpha)


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_mat(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.50,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
    alpha: float = 1.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for material {name}")
    bsdf.inputs["Base Color"].default_value = hex_rgba(hex_color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs and coat_weight > 0.0:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if alpha < 0.999:
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Architectural stone, marble & decks
        "marble_cream": make_mat("MegaCity_MarbleCream", "#F4EFE2", roughness=0.38, coat_weight=0.22),
        "marble_warm": make_mat("MegaCity_MarbleWarm", "#E5DCC8", roughness=0.52),
        "plaza_teal": make_mat("MegaCity_PlazaTeal", "#3EC7CC", roughness=0.35, coat_weight=0.18),
        "plaza_stone": make_mat("MegaCity_PlazaStone", "#D6CFC0", roughness=0.68),
        "deck_asphalt": make_mat("MegaCity_DeckAsphalt", "#58657D", roughness=0.76),
        "concrete": make_mat("MegaCity_Concrete", "#CAC7BE", roughness=0.72),
        # Metals & safety accents
        "gold_metal": make_mat("MegaCity_GoldMetal", "#F7C53A", metallic=0.84, roughness=0.22),
        "steel": make_mat("MegaCity_Steel", "#C8D6E8", metallic=0.72, roughness=0.28),
        "safety_orange": make_mat("MegaCity_SafetyOrange", "#FA7A24", roughness=0.40),
        # Kirby Air Ride pastel skyscraper palettes
        "ivory": make_mat("MegaCity_Ivory", "#FAF6EE", roughness=0.30, coat_weight=0.24),
        "cobalt": make_mat("MegaCity_Cobalt", "#3472EE", roughness=0.34, coat_weight=0.18),
        "cobalt_deep": make_mat("MegaCity_CobaltDeep", "#2146A0", roughness=0.42),
        "mint": make_mat("MegaCity_Mint", "#52DCA8", roughness=0.38, coat_weight=0.12),
        "coral": make_mat("MegaCity_Coral", "#F87D6A", roughness=0.40, coat_weight=0.12),
        "lavender": make_mat("MegaCity_Lavender", "#8D84F0", roughness=0.38, coat_weight=0.12),
        "butter": make_mat("MegaCity_Butter", "#FAD24E", roughness=0.38, coat_weight=0.12),
        "sky": make_mat("MegaCity_SkyPastel", "#5BC6FA", roughness=0.34, coat_weight=0.16),
        "peach": make_mat("MegaCity_Peach", "#FFAC7D", roughness=0.40, coat_weight=0.10),
        "rose": make_mat("MegaCity_Rose", "#F478B8", roughness=0.38, coat_weight=0.12),
        "teal": make_mat("MegaCity_Teal", "#32B8BC", roughness=0.36, coat_weight=0.14),
        "periwinkle": make_mat("MegaCity_Periwinkle", "#7A9CF5", roughness=0.38, coat_weight=0.12),
        # Botanical & water
        "garden_grass": make_mat("MegaCity_GardenGrass", "#3EC96B", roughness=0.74),
        "leaf_bright": make_mat("MegaCity_LeafBright", "#30B85A", roughness=0.64),
        "tree_trunk": make_mat("MegaCity_TreeTrunk", "#94643E", roughness=0.84),
        "canal_water": make_mat(
            "MegaCity_CanalWater",
            "#2ADCF2",
            roughness=0.12,
            coat_weight=0.6,
            emission_hex="#18C6E8",
            emission_strength=0.65,
        ),
        # Translucent sky-glass & hard-light
        "sky_glass": make_mat(
            "MegaCity_SkyGlass",
            "#7CEEFF",
            metallic=0.12,
            roughness=0.10,
            coat_weight=0.65,
            emission_hex="#4FE0FF",
            emission_strength=0.75,
            alpha=0.52,
        ),
        "hard_light": make_mat(
            "MegaCity_HardLight",
            "#64F4FF",
            roughness=0.14,
            emission_hex="#3CE8FF",
            emission_strength=1.95,
            alpha=0.74,
        ),
        # Emissive arcade trims & gameplay beacons
        "glow_gold": make_mat(
            "MegaCity_GlowGold",
            "#FFE56B",
            metallic=0.25,
            roughness=0.20,
            emission_hex="#FFD236",
            emission_strength=2.1,
        ),
        "glow_cyan": make_mat(
            "MegaCity_GlowCyan",
            "#64F4FF",
            roughness=0.18,
            emission_hex="#2CEEFF",
            emission_strength=2.3,
        ),
        "glow_magenta": make_mat(
            "MegaCity_GlowMagenta",
            "#FF6AE0",
            roughness=0.20,
            emission_hex="#FF44D0",
            emission_strength=2.1,
        ),
        "glow_green": make_mat(
            "MegaCity_GlowGreen",
            "#54FF88",
            roughness=0.20,
            emission_hex="#24F066",
            emission_strength=2.3,
        ),
        "glow_orange": make_mat(
            "MegaCity_GlowOrange",
            "#FFA43A",
            roughness=0.20,
            emission_hex="#FF8018",
            emission_strength=2.2,
        ),
        "window_neon_cyan": make_mat(
            "MegaCity_WindowNeonCyan",
            "#82F2FF",
            roughness=0.16,
            emission_hex="#46E4FF",
            emission_strength=1.55,
        ),
        "window_neon_warm": make_mat(
            "MegaCity_WindowNeonWarm",
            "#FFF0A6",
            roughness=0.16,
            emission_hex="#FFDC6B",
            emission_strength=1.45,
        ),
        "window_neon_pink": make_mat(
            "MegaCity_WindowNeonPink",
            "#FF9AE8",
            roughness=0.16,
            emission_hex="#FF66D8",
            emission_strength=1.50,
        ),
    }


# ---------------------------------------------------------------------------
# BMesh Geometry Builder (glTF +Y up world inputs)
# ---------------------------------------------------------------------------


class GeoBuilder:
    """Clean low-poly bmesh accumulator accepting glTF +Y up world coords."""

    def __init__(self, mat_lib: dict[str, bpy.types.Material]) -> None:
        self.bm = bmesh.new()
        self.mat_lib = mat_lib
        self.mat_order: list[str] = []
        self.mat_idx: dict[str, int] = {}

    def _m(self, mat_name: str) -> int:
        if mat_name not in self.mat_idx:
            self.mat_idx[mat_name] = len(self.mat_order)
            self.mat_order.append(mat_name)
        return self.mat_idx[mat_name]

    def _assign_mat(
        self,
        faces: list[bmesh.types.BMFace],
        mat_name: str,
        smooth: bool = False,
    ) -> None:
        idx = self._m(mat_name)
        for f in faces:
            f.material_index = idx
            f.smooth = smooth

    def add_box(
        self,
        center: tuple[float, float, float],
        size: tuple[float, float, float],
        mat: str,
        yaw_deg: float = 0.0,
        pitch_deg: float = 0.0,
    ) -> None:
        sx, sy, sz = size
        scale_m = Matrix.Diagonal((sx, sz, sy, 1.0))
        rot_m = Matrix.Rotation(math.radians(yaw_deg), 4, "Z") @ Matrix.Rotation(
            math.radians(pitch_deg), 4, "X"
        )
        xf = Matrix.Translation(g2b(*center)) @ rot_m @ scale_m
        res = bmesh.ops.create_cube(self.bm, size=1.0, matrix=xf)
        verts = set(res["verts"])
        faces = [f for f in self.bm.faces if all(v in verts for v in f.verts)]
        self._assign_mat(faces, mat)

    def add_frustum(
        self,
        center_bottom: tuple[float, float, float],
        r_bottom: float,
        r_top: float,
        height: float,
        mat: str,
        segments: int = 12,
        cap_ends: bool = True,
        yaw_deg: float = 0.0,
        smooth: bool = True,
    ) -> None:
        cx, cy, cz = center_bottom
        mid = g2b(cx, cy + height * 0.5, cz)
        xf = Matrix.Translation(mid) @ Matrix.Rotation(math.radians(yaw_deg), 4, "Z")
        res = bmesh.ops.create_cone(
            self.bm,
            cap_ends=cap_ends,
            cap_tris=False,
            segments=segments,
            radius1=r_bottom,
            radius2=r_top,
            depth=height,
            matrix=xf,
        )
        verts = set(res["verts"])
        faces = [f for f in self.bm.faces if all(v in verts for v in f.verts)]
        self._assign_mat(faces, mat, smooth=smooth)

    def add_ring_prism(
        self,
        center_bottom: tuple[float, float, float],
        r_inner: float,
        r_outer: float,
        height: float,
        mat: str,
        segments: int = 20,
        angle_start_deg: float = 0.0,
        angle_end_deg: float = 360.0,
        include_bottom: bool = False,
    ) -> None:
        cx, y0, cz = center_bottom
        y1 = y0 + height
        full_circle = abs(angle_end_deg - angle_start_deg) >= 359.99
        count = segments if full_circle else segments + 1
        a0 = math.radians(angle_start_deg)
        a1 = math.radians(angle_end_deg)
        r_bi, r_bo, r_ti, r_to = [], [], [], []
        for i in range(count):
            t = i / segments
            ang = a0 + (a1 - a0) * t
            ca, sa = math.cos(ang), math.sin(ang)
            r_bi.append(self.bm.verts.new(g2b(cx + r_inner * ca, y0, cz + r_inner * sa)))
            r_bo.append(self.bm.verts.new(g2b(cx + r_outer * ca, y0, cz + r_outer * sa)))
            r_ti.append(self.bm.verts.new(g2b(cx + r_inner * ca, y1, cz + r_inner * sa)))
            r_to.append(self.bm.verts.new(g2b(cx + r_outer * ca, y1, cz + r_outer * sa)))

        mi = self._m(mat)
        for i in range(segments):
            j = (i + 1) % segments if full_circle else i + 1
            quads = [
                (r_ti[i], r_to[i], r_to[j], r_ti[j]),
                (r_bo[i], r_bo[j], r_to[j], r_to[i]),
                (r_bi[j], r_bi[i], r_ti[i], r_ti[j]),
            ]
            if include_bottom:
                quads.append((r_bo[i], r_bi[i], r_bi[j], r_bo[j]))
            for q in quads:
                try:
                    f = self.bm.faces.new(q)
                    f.material_index = mi
                except ValueError:
                    pass
        if not full_circle:
            for cap in [
                (r_bi[0], r_bo[0], r_to[0], r_ti[0]),
                (r_bo[-1], r_bi[-1], r_ti[-1], r_to[-1]),
            ]:
                try:
                    f = self.bm.faces.new(cap)
                    f.material_index = mi
                except ValueError:
                    pass

    def add_torus(
        self,
        center: tuple[float, float, float],
        major_r: float,
        minor_r: float,
        mat: str,
        major_seg: int = 20,
        minor_seg: int = 6,
        tilt_x_deg: float = 0.0,
        tilt_z_deg: float = 0.0,
    ) -> None:
        rot_m = Matrix.Rotation(math.radians(tilt_x_deg), 4, "X") @ Matrix.Rotation(
            math.radians(tilt_z_deg), 4, "Y"
        )
        c_vec = g2b(*center)
        rings: list[list[bmesh.types.BMVert]] = []
        for i in range(major_seg):
            theta = 2.0 * math.pi * i / major_seg
            ct, st = math.cos(theta), math.sin(theta)
            ring = []
            for j in range(minor_seg):
                phi = 2.0 * math.pi * j / minor_seg
                r = major_r + minor_r * math.cos(phi)
                local_b = Vector((r * ct, -r * st, minor_r * math.sin(phi)))
                ring.append(self.bm.verts.new(c_vec + (rot_m @ local_b)))
            rings.append(ring)

        mi = self._m(mat)
        for i in range(major_seg):
            r0 = rings[i]
            r1 = rings[(i + 1) % major_seg]
            for j in range(minor_seg):
                jn = (j + 1) % minor_seg
                f = self.bm.faces.new((r0[j], r1[j], r1[jn], r0[jn]))
                f.material_index = mi
                f.smooth = True

    def add_dome(
        self,
        center_base: tuple[float, float, float],
        radius: float,
        height: float,
        mat: str,
        segments: int = 12,
        rings: int = 4,
        oculus_frac: float = 0.0,
        double_sided: bool = False,
    ) -> None:
        """Add a smooth hemisphere/ellipsoid dome rising from center_base.

        If oculus_frac > 0 (0..1), leaves an open circular oculus at the top.
        """
        cx, cy, cz = center_base
        max_phi = math.pi * 0.5 * (1.0 - max(0.0, min(0.85, oculus_frac)))
        ring_verts: list[list[bmesh.types.BMVert]] = []
        for r_i in range(rings + 1):
            phi = max_phi * (r_i / rings)
            rr = radius * math.cos(phi)
            yy = cy + height * math.sin(phi)
            if oculus_frac <= 0.0 and r_i == rings:
                apex = self.bm.verts.new(g2b(cx, cy + height, cz))
                ring_verts.append([apex])
            else:
                rv = []
                for s_i in range(segments):
                    ang = 2.0 * math.pi * s_i / segments
                    rv.append(self.bm.verts.new(g2b(cx + rr * math.cos(ang), yy, cz + rr * math.sin(ang))))
                ring_verts.append(rv)

        mi = self._m(mat)
        for r_i in range(rings):
            a = ring_verts[r_i]
            b = ring_verts[r_i + 1]
            if len(b) == 1:
                apex = b[0]
                for s_i in range(segments):
                    sn = (s_i + 1) % segments
                    try:
                        f = self.bm.faces.new((a[s_i], a[sn], apex))
                        f.material_index = mi
                        f.smooth = True
                    except ValueError:
                        pass
            else:
                for s_i in range(segments):
                    sn = (s_i + 1) % segments
                    for quad in ([(a[s_i], a[sn], b[sn], b[s_i])] + ([(b[s_i], b[sn], a[sn], a[s_i])] if double_sided else [])):
                        try:
                            f = self.bm.faces.new(quad)
                            f.material_index = mi
                            f.smooth = True
                        except ValueError:
                            pass

    def add_sphere(
        self,
        center: tuple[float, float, float],
        radius: float,
        mat: str,
        segments: int = 10,
        rings: int = 6,
    ) -> None:
        xf = Matrix.Translation(g2b(*center))
        res = bmesh.ops.create_uvsphere(
            self.bm, u_segments=segments, v_segments=rings, radius=radius, matrix=xf
        )
        verts = set(res["verts"])
        faces = [f for f in self.bm.faces if all(v in verts for v in f.verts)]
        self._assign_mat(faces, mat, smooth=True)

    def add_tube_segment(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        r0: float,
        r1: float,
        mat: str,
        segments: int = 6,
        cap_ends: bool = True,
    ) -> None:
        """Connect two 3D glTF points with a cylindrical/tapered strut."""
        v0 = g2b(*p0)
        v1 = g2b(*p1)
        delta = v1 - v0
        length = delta.length
        if length < 1e-4:
            return
        mid = (v0 + v1) * 0.5
        quat = Vector((0.0, 0.0, 1.0)).rotation_difference(delta.normalized())
        xf = Matrix.Translation(mid) @ quat.to_matrix().to_4x4()
        res = bmesh.ops.create_cone(
            self.bm,
            cap_ends=cap_ends,
            cap_tris=False,
            segments=segments,
            radius1=r0,
            radius2=r1,
            depth=length,
            matrix=xf,
        )
        verts = set(res["verts"])
        faces = [f for f in self.bm.faces if all(v in verts for v in f.verts)]
        self._assign_mat(faces, mat, smooth=True)

    def add_ramp_wedge(
        self,
        base_center: tuple[float, float, float],
        width: float,
        length: float,
        height: float,
        mat: str,
        yaw_deg: float = 0.0,
        sink: float = 0.4,
    ) -> None:
        """Add a drivable wedge ramp rising along local forward (-Z in glTF when yaw=0)."""
        hw = width * 0.5
        hl = length * 0.5
        # Local glTF coords before yaw: low end at +hl (south), high end at -hl (north)
        local_pts = [
            (-hw, -sink, hl),    # 0 back-left bottom
            (hw, -sink, hl),     # 1 back-right bottom
            (hw, -sink, -hl),    # 2 front-right bottom
            (-hw, -sink, -hl),   # 3 front-left bottom
            (-hw, 0.08, hl),     # 4 entry lip left
            (hw, 0.08, hl),      # 5 entry lip right
            (hw, height, -hl),   # 6 launch lip right
            (-hw, height, -hl),  # 7 launch lip left
        ]
        rot = Matrix.Rotation(math.radians(yaw_deg), 4, "Z")
        origin = g2b(*base_center)
        verts = [self.bm.verts.new(origin + (rot @ g2b(*p))) for p in local_pts]
        mi = self._m(mat)
        quads = [
            (verts[4], verts[5], verts[6], verts[7]),  # sloped top surface
            (verts[3], verts[2], verts[6], verts[7]),  # front tall wall
            (verts[0], verts[4], verts[7], verts[3]),  # left side
            (verts[1], verts[2], verts[6], verts[5]),  # right side
            (verts[0], verts[1], verts[5], verts[4]),  # entry lip
        ]
        for q in quads:
            try:
                f = self.bm.faces.new(q)
                f.material_index = mi
            except ValueError:
                pass

    def add_swept_ribbon(
        self,
        pts: list[tuple[float, float, float]],
        width: float,
        thickness: float,
        mat: str,
        closed: bool = False,
    ) -> None:
        """Sweep a horizontal deck/beam ribbon along a 3D glTF polyline."""
        n = len(pts)
        if n < 2:
            return
        hw = width * 0.5
        rings: list[tuple[bmesh.types.BMVert, bmesh.types.BMVert, bmesh.types.BMVert, bmesh.types.BMVert]] = []
        for i in range(n):
            p = Vector(pts[i])
            if closed:
                p_prev = Vector(pts[(i - 1) % n])
                p_next = Vector(pts[(i + 1) % n])
                tangent = p_next - p_prev
            elif i == 0:
                tangent = Vector(pts[1]) - p
            elif i == n - 1:
                tangent = p - Vector(pts[-2])
            else:
                tangent = Vector(pts[i + 1]) - Vector(pts[i - 1])
            horiz = Vector((tangent.x, 0.0, tangent.z))
            if horiz.length < 1e-4:
                horiz = Vector((0.0, 0.0, -1.0))
            horiz.normalize()
            # Right vector in glTF (+Y up): tangent x up = (-tz, 0, tx) -> wait:
            # In glTF right-handed (+X east, +Y up, +Z south):
            # forward = (0,0,-1), up = (0,1,0) => right = forward x up = (1,0,0) = (-fz, 0, fx)
            right = Vector((-horiz.z, 0.0, horiz.x))
            tl = self.bm.verts.new(g2b(*(p - right * hw)))
            tr = self.bm.verts.new(g2b(*(p + right * hw)))
            br = self.bm.verts.new(g2b(*(p + right * hw + Vector((0.0, -thickness, 0.0)))))
            bl = self.bm.verts.new(g2b(*(p - right * hw + Vector((0.0, -thickness, 0.0)))))
            rings.append((tl, tr, br, bl))

        mi = self._m(mat)
        seg_count = n if closed else n - 1
        for i in range(seg_count):
            j = (i + 1) % n
            a0, a1, a2, a3 = rings[i]
            b0, b1, b2, b3 = rings[j]
            for q in [
                (a0, a1, b1, b0),  # top
                (a1, a2, b2, b1),  # right
                (a2, a3, b3, b2),  # bottom
                (a3, a0, b0, b3),  # left
            ]:
                try:
                    f = self.bm.faces.new(q)
                    f.material_index = mi
                except ValueError:
                    pass
        if not closed:
            for cap in [
                (rings[0][0], rings[0][3], rings[0][2], rings[0][1]),
                (rings[-1][0], rings[-1][1], rings[-1][2], rings[-1][3]),
            ]:
                try:
                    f = self.bm.faces.new(cap)
                    f.material_index = mi
                except ValueError:
                    pass

    def add_swept_rail_tube(
        self,
        pts: list[tuple[float, float, float]],
        radius: float,
        mat: str,
        sides: int = 6,
        closed: bool = True,
    ) -> None:
        """Sweep an n-sided glowing grind-rail tube smoothly along a 3D glTF polyline."""
        n = len(pts)
        if n < 2:
            return
        rings: list[list[bmesh.types.BMVert]] = []
        up_ref = Vector((0.0, 1.0, 0.0))
        for i in range(n):
            p = Vector(pts[i])
            if closed:
                t_vec = Vector(pts[(i + 1) % n]) - Vector(pts[(i - 1) % n])
            elif i == 0:
                t_vec = Vector(pts[1]) - p
            elif i == n - 1:
                t_vec = p - Vector(pts[-2])
            else:
                t_vec = Vector(pts[i + 1]) - Vector(pts[i - 1])
            if t_vec.length < 1e-4:
                t_vec = Vector((0.0, 0.0, -1.0))
            t_vec.normalize()
            right = t_vec.cross(up_ref)
            if right.length < 1e-4:
                right = Vector((1.0, 0.0, 0.0))
            right.normalize()
            up_local = right.cross(t_vec).normalized()
            ring = []
            for s in range(sides):
                ang = 2.0 * math.pi * s / sides
                off = right * (radius * math.cos(ang)) + up_local * (radius * math.sin(ang))
                ring.append(self.bm.verts.new(g2b(*(p + off))))
            rings.append(ring)

        mi = self._m(mat)
        seg_count = n if closed else n - 1
        for i in range(seg_count):
            r0 = rings[i]
            r1 = rings[(i + 1) % n]
            for s in range(sides):
                sn = (s + 1) % sides
                try:
                    f = self.bm.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                    f.material_index = mi
                    f.smooth = True
                except ValueError:
                    pass

    def add_lathed_profile(
        self,
        cx: float,
        cz: float,
        profile: list[tuple[float, float, str | None]],
        segments: int = 10,
        cap_top: bool = False,
        smooth: bool = True,
    ) -> None:
        """Build a clean watertight lathed body from (y, radius, mat_of_band_above) rings with zero internal caps."""
        rings: list[list[bmesh.types.BMVert]] = []
        for y, r, _ in profile:
            rv = []
            for s in range(segments):
                ang = 2.0 * math.pi * s / segments
                rv.append(self.bm.verts.new(g2b(cx + r * math.cos(ang), y, cz + r * math.sin(ang))))
            rings.append(rv)

        for idx in range(len(profile) - 1):
            mat_name = profile[idx][2]
            if mat_name is None:
                continue
            mi = self._m(mat_name)
            a, b = rings[idx], rings[idx + 1]
            for s in range(segments):
                sn = (s + 1) % segments
                try:
                    f = self.bm.faces.new((a[s], a[sn], b[sn], b[s]))
                    f.material_index = mi
                    f.smooth = smooth
                except ValueError:
                    pass

        if cap_top and len(profile) >= 2:
            top_mat = profile[-1][2] or profile[-2][2]
            if top_mat is not None:
                mi = self._m(top_mat)
                try:
                    f = self.bm.faces.new(rings[-1])
                    f.material_index = mi
                except ValueError:
                    pass

    def finalize(self, name: str, parent: bpy.types.Object) -> bpy.types.Object:
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        mesh = bpy.data.meshes.new(name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        for mat_name in self.mat_order:
            mesh.materials.append(self.mat_lib[mat_name])
        obj = bpy.data.objects.new(name, mesh)
        obj.parent = parent
        bpy.context.scene.collection.objects.link(obj)
        return obj


def add_empty(name: str, pos: tuple[float, float, float], parent: bpy.types.Object) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.location = g2b(*pos)
    obj.parent = parent
    bpy.context.scene.collection.objects.link(obj)
    return obj


# ---------------------------------------------------------------------------
# 1. Grand Central Star Plaza & 140 m Starlight Spire at (0, 0)
# ---------------------------------------------------------------------------


def build_star_plaza_and_spire(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
) -> tuple[float, list[dict[str, Any]]]:
    """Build concentric marble terraces, glowing turquoise canal rings, and 140 m Starlight Spire."""
    _, min_y, max_y = footprint_heights(0.0, 0.0, 56.0, samples=16)
    skirt_y = min_y - 3.5
    tier1_y = max_y + 0.25   # ~3.66 m outer marble ring
    tier2_y = tier1_y + 0.55  # ~4.21 m middle canal terrace
    dais_y = tier2_y + 0.55   # ~4.76 m inner Starlight Spire dais

    g = GeoBuilder(mats)

    # Outer marble terrace (r=54 m) seated deeply into terrain (NOT a giant island disc!)
    g.add_frustum((0.0, skirt_y, 0.0), 56.0, 54.0, tier1_y - skirt_y, "marble_warm", segments=24, smooth=False)
    g.add_ring_prism((0.0, tier1_y, 0.0), 52.6, 54.0, 0.22, "gold_metal", segments=24)

    # 4 wide drivable N/S/E/W sloped plaza aprons descending seamlessly to terrain_height
    for yaw_deg, dx, dz in (
        (0.0, 0.0, -56.5),
        (180.0, 0.0, 56.5),
        (-90.0, 56.5, 0.0),
        (90.0, -56.5, 0.0),
    ):
        edge_y = terrain_height(dx * 1.15, dz * 1.15)
        ramp_h = max(0.35, tier1_y - edge_y + 0.25)
        g.add_ramp_wedge(
            (dx, edge_y - 0.15, dz),
            width=16.0,
            length=10.5,
            height=ramp_h,
            mat="marble_cream",
            yaw_deg=yaw_deg + 180.0,  # climbs inward toward plaza center
            sink=1.8,
        )

    # Outer glowing turquoise canal ring (r=42..47 m)
    g.add_ring_prism((0.0, tier1_y - 0.05, 0.0), 42.0, 47.0, 0.18, "canal_water", segments=24)
    g.add_ring_prism((0.0, tier1_y, 0.0), 47.0, 48.2, 0.30, "marble_cream", segments=24)
    g.add_ring_prism((0.0, tier1_y, 0.0), 40.8, 42.0, 0.35, "marble_cream", segments=24)

    # Middle marble terrace (r=41 m)
    g.add_frustum((0.0, tier1_y, 0.0), 41.2, 40.5, tier2_y - tier1_y, "marble_cream", segments=24, smooth=False)

    # Inner glowing turquoise canal ring (r=24..31 m)
    g.add_ring_prism((0.0, tier2_y - 0.05, 0.0), 24.0, 31.0, 0.20, "canal_water", segments=24)
    g.add_ring_prism((0.0, tier2_y, 0.0), 31.0, 32.0, 0.28, "gold_metal", segments=24)
    g.add_ring_prism((0.0, tier2_y, 0.0), 23.0, 24.0, 0.34, "gold_metal", segments=24)

    # Inner Starlight Spire marble dais (r=23 m) + 8-point golden star inlay
    g.add_frustum((0.0, tier2_y, 0.0), 23.2, 22.5, dais_y - tier2_y, "ivory", segments=20, smooth=False)
    for k in range(8):
        ang = k * 45.0
        rad = math.radians(ang)
        g.add_box(
            (15.5 * math.cos(rad), dais_y + 0.04, 15.5 * math.sin(rad)),
            (2.2, 0.12, 12.0),
            "glow_gold" if k % 2 == 0 else "plaza_teal",
            yaw_deg=-ang + 90.0,
        )

    # 4 cardinal arched marble-and-gold bridges spanning both canals smoothly
    for yaw_deg in (0.0, 90.0, 180.0, 270.0):
        rad = math.radians(yaw_deg)
        fx, fz = -math.sin(rad), -math.cos(rad)
        # Outer canal bridge (r=44.5)
        g.add_box((fx * 44.5, tier1_y + 0.30, fz * 44.5), (10.5, 0.55, 11.5), "marble_cream", yaw_deg=yaw_deg)
        g.add_box((fx * 44.5, tier1_y + 0.65, fz * 44.5), (10.9, 0.22, 11.5), "glow_cyan", yaw_deg=yaw_deg)
        # Inner canal bridge (r=27.5)
        g.add_box((fx * 27.5, tier2_y + 0.30, fz * 27.5), (9.5, 0.55, 11.5), "ivory", yaw_deg=yaw_deg)
        g.add_box((fx * 27.5, tier2_y + 0.65, fz * 27.5), (9.9, 0.22, 11.5), "glow_gold", yaw_deg=yaw_deg)

    g.finalize("MegaCity_GrandCentralStarPlaza", root)

    # --- 140 m Starlight Spire ---
    s = GeoBuilder(mats)
    # Sculpted pedestal base
    s.add_frustum((0.0, dais_y, 0.0), 13.5, 11.2, 8.0, "ivory", segments=12)
    s.add_frustum((0.0, dais_y + 8.0, 0.0), 11.2, 9.6, 4.0, "cobalt", segments=12)
    s.add_ring_prism((0.0, dais_y + 11.6, 0.0), 9.2, 10.6, 0.9, "glow_gold", segments=16)

    # Main 140 m tiered tapered shaft (dais_y + 12 .. dais_y + 128)
    tiers = [
        (12.0, 38.0, 9.4, 7.2, "ivory"),
        (38.0, 42.0, 7.2, 6.8, "cobalt"),
        (42.0, 76.0, 6.8, 5.1, "ivory"),
        (76.0, 80.0, 5.1, 4.7, "cobalt"),
        (80.0, 112.0, 4.7, 3.1, "ivory"),
        (112.0, 115.5, 3.1, 2.7, "cobalt"),
        (115.5, 132.0, 2.7, 0.9, "gold_metal"),
        (132.0, 140.0, 0.9, 0.12, "glow_gold"),
    ]
    for y_lo, y_hi, r_lo, r_hi, mat in tiers:
        s.add_frustum((0.0, dais_y + y_lo, 0.0), r_lo, r_hi, y_hi - y_lo, mat, segments=10, cap_ends=False)

    # 6 vertical glowing cyan spire light strips along the lower & mid shaft
    for k in range(6):
        ang = 2.0 * math.pi * k / 6.0
        ca, sa = math.cos(ang), math.sin(ang)
        s.add_tube_segment(
            (9.6 * ca, dais_y + 12.0, 9.6 * sa),
            (5.3 * ca, dais_y + 76.0, 5.3 * sa),
            0.35,
            0.24,
            "glow_cyan",
            segments=4,
            cap_ends=False,
        )
        s.add_tube_segment(
            (4.8 * ca, dais_y + 80.0, 4.8 * sa),
            (3.1 * ca, dais_y + 112.0, 3.1 * sa),
            0.24,
            0.16,
            "glow_gold",
            segments=4,
            cap_ends=False,
        )

    # 3 Panoramic Observation Decks (y+38 m, y+76 m, y+112 m)
    obs_decks = [
        (38.0, 15.8, 14.5, 3.8),  # Deck 1: connects to Hard-Light Rooftop Bridge!
        (76.0, 12.4, 11.4, 3.4),  # Deck 2
        (112.0, 9.2, 8.4, 3.0),   # Deck 3
    ]
    for h_off, r_deck, r_glass, deck_h in obs_decks:
        y_deck = dais_y + h_off
        s.add_frustum((0.0, y_deck - 2.2, 0.0), r_deck * 0.52, r_deck, 2.2, "cobalt_deep", segments=12, cap_ends=False)
        s.add_frustum((0.0, y_deck, 0.0), r_deck, r_deck, 0.9, "ivory", segments=12)
        s.add_ring_prism((0.0, y_deck + 0.85, 0.0), r_deck - 0.6, r_deck + 0.25, 0.45, "glow_gold", segments=12)
        s.add_frustum((0.0, y_deck + 0.9, 0.0), r_glass * 0.72, r_glass * 0.80, deck_h, "window_neon_cyan", segments=12, cap_ends=False)
        s.add_frustum((0.0, y_deck + 0.9 + deck_h, 0.0), r_deck * 0.88, r_deck * 0.58, 1.8, "ivory", segments=12)

    # 3 Floating Golden Halo Rings orbiting the Spire
    s.add_torus((0.0, dais_y + 56.0, 0.0), 19.5, 0.85, "glow_gold", major_seg=18, minor_seg=5, tilt_x_deg=14.0, tilt_z_deg=8.0)
    s.add_torus((0.0, dais_y + 94.0, 0.0), 15.5, 0.75, "glow_gold", major_seg=16, minor_seg=5, tilt_x_deg=-16.0, tilt_z_deg=10.0)
    s.add_torus((0.0, dais_y + 125.0, 0.0), 10.5, 0.62, "glow_cyan", major_seg=14, minor_seg=5, tilt_x_deg=11.0, tilt_z_deg=-12.0)

    # 4 Aerodynamic Sweeping Spire Fins (lower buttress fins + upper crown fins)
    for k in range(4):
        yaw = k * 90.0 + 45.0
        rad = math.radians(yaw)
        fx, fz = -math.sin(rad), -math.cos(rad)
        s.add_tube_segment(
            (fx * 18.5, dais_y + 0.5, fz * 18.5),
            (fx * 9.0, dais_y + 34.0, fz * 9.0),
            1.65,
            0.75,
            "ivory",
            segments=5,
            cap_ends=False,
        )
        s.add_tube_segment(
            (fx * 19.2, dais_y + 1.2, fz * 19.2),
            (fx * 9.5, dais_y + 34.0, fz * 9.5),
            0.42,
            0.22,
            "glow_gold",
            segments=4,
            cap_ends=False,
        )
        s.add_tube_segment(
            (fx * 11.2, dais_y + 44.0, fz * 11.2),
            (fx * 5.2, dais_y + 74.0, fz * 5.2),
            0.95,
            0.45,
            "cobalt",
            segments=4,
            cap_ends=False,
        )
        s.add_tube_segment(
            (fx * 7.8, dais_y + 84.0, fz * 7.8),
            (fx * 3.0, dais_y + 111.0, fz * 3.0),
            0.65,
            0.30,
            "gold_metal",
            segments=4,
            cap_ends=False,
        )

    # Starlight Crystal Crown Beacon at y+140 m
    s.add_sphere((0.0, dais_y + 137.5, 0.0), 2.4, "glow_gold", segments=8, rings=5)
    s.add_torus((0.0, dais_y + 137.5, 0.0), 4.2, 0.35, "glow_cyan", major_seg=12, minor_seg=4, tilt_x_deg=45.0)

    s.finalize("MegaCity_StarlightSpire", root)

    landmarks = [
        {
            "id": "starlight_spire",
            "name": "Grand Central Star Plaza & 140m Starlight Spire",
            "position": v3(0.0, dais_y, 0.0),
            "bounds_min": v3(-56.0, skirt_y, -56.0),
            "bounds_max": v3(56.0, dais_y + 140.0, 56.0),
            "description": "Concentric marble terraces, glowing turquoise canal rings, and a 140m fluted spire with 3 observation decks, floating golden halo rings, and aerodynamic fins.",
        }
    ]
    return dais_y, landmarks


# ---------------------------------------------------------------------------
# 2. Grand Botanical Glass Coliseum Dome at (-105, -80)
# ---------------------------------------------------------------------------


def build_botanical_coliseum_dome(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build Grand Botanical Glass Coliseum Dome with golden ribs, sky-glass dome & interior launch jump."""
    cx, cz = -105.0, -80.0
    _, min_y, max_y = footprint_heights(cx, cz, 36.0, samples=16)
    skirt_y = min_y - 3.0
    floor_y = max(max_y + 0.55, 4.2)  # cleanly above river channel & surrounding slope

    g = GeoBuilder(mats)

    # Deep aqueduct/coliseum stone plinth so zero geometry ever floats over the river bend
    g.add_frustum((cx, skirt_y, cz), 36.8, 35.2, floor_y - skirt_y, "plaza_stone", segments=20, smooth=False)
    g.add_frustum((cx, floor_y - 0.1, cz), 35.0, 35.0, 0.25, "marble_cream", segments=20, smooth=False)
    g.add_ring_prism((cx, floor_y + 0.15, cz), 33.4, 35.0, 0.55, "gold_metal", segments=20)

    # 4 broad entry bridge ramps at SE (45°), SW (135°), NW (225°), NE (315°)
    for ang_deg in (45.0, 135.0, 225.0, 315.0):
        rad = math.radians(ang_deg)
        ca, sa = math.cos(ang_deg * math.pi / 180.0), math.sin(ang_deg * math.pi / 180.0)
        rx = cx + 40.5 * ca
        rz = cz + 40.5 * sa
        outer_y = max(terrain_height(cx + 46.0 * ca, cz + 46.0 * sa), 0.2)
        ramp_h = max(0.4, floor_y + 0.12 - outer_y)
        # glTF yaw pointing inward toward (cx, cz): fwd=(-sin(yaw), -cos(yaw)) = (-ca, -sa) => yaw = atan2(ca, sa)
        yaw_inward = math.degrees(math.atan2(ca, sa))
        g.add_ramp_wedge(
            (rx, outer_y, rz),
            width=12.5,
            length=12.0,
            height=ramp_h,
            mat="marble_warm",
            yaw_deg=yaw_inward,
            sink=4.0,
        )

    # 12 fluted coliseum colonnade columns around perimeter
    col_h = 10.6
    entablature_y = floor_y + col_h
    for k in range(12):
        ang = math.radians(k * 30.0)
        px = cx + 33.4 * math.cos(ang)
        pz = cz + 33.4 * math.sin(ang)
        g.add_frustum((px, floor_y + 0.2, pz), 1.45, 1.20, col_h, "ivory", segments=6, cap_ends=False)
        g.add_frustum((px, floor_y + col_h - 0.6, pz), 1.55, 1.75, 0.75, "gold_metal", segments=6, cap_ends=False)

    # Golden entablature ring supporting the glass dome
    g.add_ring_prism((cx, entablature_y, cz), 31.6, 34.8, 1.45, "marble_cream", segments=18)
    g.add_ring_prism((cx, entablature_y + 1.45, cz), 32.2, 34.4, 0.55, "glow_gold", segments=18)

    # 12 Sweeping Golden Structural Meridian Ribs arching up to Open Oculus (y + 34.5 m)
    dome_base_y = entablature_y + 1.6
    dome_r = 33.2
    dome_h = 22.5
    oculus_phi = math.pi * 0.5 * 0.70
    rib_steps = 4
    for k in range(12):
        ang = math.radians(k * 30.0)
        ca, sa = math.cos(ang), math.sin(ang)
        for s_i in range(rib_steps):
            phi0 = oculus_phi * (s_i / rib_steps)
            phi1 = oculus_phi * ((s_i + 1) / rib_steps)
            p0 = (cx + dome_r * math.cos(phi0) * ca, dome_base_y + dome_h * math.sin(phi0), cz + dome_r * math.cos(phi0) * sa)
            p1 = (cx + dome_r * math.cos(phi1) * ca, dome_base_y + dome_h * math.sin(phi1), cz + dome_r * math.cos(phi1) * sa)
            g.add_tube_segment(p0, p1, 0.58, 0.50, "gold_metal", segments=4, cap_ends=False)

    # 2 horizontal glowing gold/cyan lattice rings + Open Golden Oculus Crown Ring
    for frac, mat_ring, minor in ((0.35, "gold_metal", 0.45), (0.68, "glow_cyan", 0.42), (1.0, "glow_gold", 0.78)):
        phi = oculus_phi * frac
        g.add_torus(
            (cx, dome_base_y + dome_h * math.sin(phi), cz),
            dome_r * math.cos(phi),
            minor,
            mat_ring,
            major_seg=16,
            minor_seg=5,
        )

    # Lush botanical garden planter arcs & 6 stylized botanical trees around inner ring (r=22..29)
    for k in range(6):
        ang_deg = k * 60.0 + 15.0
        g.add_ring_prism(
            (cx, floor_y + 0.15, cz),
            21.5,
            27.5,
            0.75,
            "garden_grass",
            segments=4,
            angle_start_deg=ang_deg - 16.0,
            angle_end_deg=ang_deg + 16.0,
        )
        rad = math.radians(ang_deg)
        tx = cx + 24.5 * math.cos(rad)
        tz = cz + 24.5 * math.sin(rad)
        g.add_frustum((tx, floor_y + 0.85, tz), 0.75, 0.48, 5.4, "tree_trunk", segments=5, cap_ends=False)
        g.add_sphere((tx, floor_y + 7.2, tz), 3.1, "leaf_bright", segments=6, rings=4)

    # Interior Launch Jump: glowing runway + big steep jump ramp launching SE-upward through the open oculus!
    # Runway starts NW inside dome, rises toward SE (+X, +Z -> yaw = -135°)
    jump_yaw = -135.0
    g.add_ramp_wedge(
        (cx + 3.0, floor_y + 0.15, cz + 3.0),
        width=11.0,
        length=18.5,
        height=7.8,
        mat="cobalt",
        yaw_deg=jump_yaw,
        sink=0.2,
    )
    # Glowing arcade chevron rails on interior launch ramp
    rad_j = math.radians(jump_yaw)
    fwd_x, fwd_z = -math.sin(rad_j), -math.cos(rad_j)
    right_x, right_z = math.cos(rad_j), -math.sin(rad_j)
    for side in (-5.2, 5.2):
        p0 = (cx + 3.0 - fwd_x * 9.0 + right_x * side, floor_y + 0.35, cz + 3.0 - fwd_z * 9.0 + right_z * side)
        p1 = (cx + 3.0 + fwd_x * 9.0 + right_x * side, floor_y + 8.15, cz + 3.0 + fwd_z * 9.0 + right_z * side)
        g.add_tube_segment(p0, p1, 0.34, 0.34, "glow_gold", segments=5)

    g.finalize("MegaCity_BotanicalColiseumDome", root)

    # Separate translucent Glowing Sky-Glass Dome shell (open oculus!)
    glass = GeoBuilder(mats)
    glass.add_dome(
        (cx, dome_base_y, cz),
        radius=dome_r - 0.35,
        height=dome_h,
        mat="sky_glass",
        segments=18,
        rings=4,
        oculus_frac=0.30,
        double_sided=False,
    )
    glass.finalize("Visual_Botanical_SkyGlassDome", root)

    ramps = [
        {
            "id": "ramp_megacity_botanical_launch",
            "node": "Ramp_MegaCity_BotanicalLaunch",
            "position": v3(cx + 3.0, floor_y + 4.05, cz + 3.0),
            "size": [11.0, 7.8, 18.5],
            "launch_velocity": 36.0,
            "yaw_deg": jump_yaw,
            "direction": v3(fwd_x * 0.72, 0.69, fwd_z * 0.72),
        }
    ]
    boost_pads = [
        {
            "id": "boostpad_megacity_botanical_runway",
            "node": "BoostPad_MegaCity_BotanicalRunway",
            "position": v3(cx - 8.5, floor_y + 0.24, cz - 8.5),
            "size": [8.0, 0.22, 11.0],
            "impulse": 28.0,
            "yaw_deg": jump_yaw,
            "direction": v3(fwd_x, 0.0, fwd_z),
        }
    ]
    updrafts = [
        {
            "id": "updraft_megacity_botanical_oculus",
            "name": "Botanical Coliseum Oculus Thermal",
            "position": v3(cx + 8.0, floor_y + 4.5, cz + 8.0),
            "radius": 9.5,
            "height": 68.0,
            "lift": 34.0,
        }
    ]
    landmarks = [
        {
            "id": "botanical_glass_coliseum",
            "name": "Grand Botanical Glass Coliseum Dome",
            "position": v3(cx, floor_y, cz),
            "bounds_min": v3(cx - 42.0, skirt_y, cz - 42.0),
            "bounds_max": v3(cx + 42.0, dome_base_y + dome_h, cz + 42.0),
            "description": "Sunlit botanical glass coliseum with golden structural ribs, open sky-glass oculus, lush planters, and an interior arcade launch jump.",
        }
    ]
    return ramps, boost_pads, updrafts, landmarks


# ---------------------------------------------------------------------------
# 3. 4-Story Grand Central Turntable Garage at GARAGE_ANCHORS["city_turntable_garage"]
# ---------------------------------------------------------------------------


def build_turntable_garage(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build 4-story open garage (y+0,+10,+20,+30 m), spiral ramp, blast-door bay, 4 turntables, ski-jump & green repair ring."""
    gx, gz, _ = GARAGE_ANCHORS["city_turntable_garage"]  # (125.0, 82.0)
    _, min_y, max_y = footprint_heights(gx, gz, 38.0, samples=16)
    skirt_y = min_y - 3.0
    y0 = max(max_y + 0.15, 4.0)  # Ground deck elevation

    g = GeoBuilder(mats)

    # Solid sculpted foundation skirt seated deeply into terrain
    g.add_frustum((gx, skirt_y, gz), 29.0, 27.6, y0 - skirt_y, "concrete", segments=12, smooth=False, cap_ends=False)

    # 4 Open Showroom Decks at y0 + 0, +10, +20, +30 m
    deck_r = 27.0
    deck_offsets = (0.0, 10.0, 20.0, 30.0)
    turntable_pads: list[dict[str, Any]] = []
    item_spawns: list[dict[str, Any]] = []

    for floor_idx, dy in enumerate(deck_offsets):
        yd = y0 + dy
        # Open circular/12-sided parking deck slab
        g.add_frustum((gx, yd - 0.95, gz), deck_r, deck_r, 0.95, "deck_asphalt", segments=12, smooth=False)
        # Bright neon-gold / cyan perimeter fascia ring
        trim_mat = "glow_cyan" if floor_idx % 2 == 0 else "glow_gold"
        g.add_ring_prism((gx, yd - 0.85, gz), deck_r - 0.3, deck_r + 0.45, 0.85, trim_mat, segments=12)
        # Low safety curb parapet on non-entry arcs
        g.add_ring_prism((gx, yd, gz), deck_r - 0.8, deck_r + 0.1, 0.85, "ivory", segments=8, angle_start_deg=25.0, angle_end_deg=155.0)
        g.add_ring_prism((gx, yd, gz), deck_r - 0.8, deck_r + 0.1, 0.85, "ivory", segments=8, angle_start_deg=205.0, angle_end_deg=335.0)

        # 8 perimeter cobalt-and-ivory structural columns supporting the next deck
        if floor_idx < 3:
            for k in range(8):
                ang = math.radians(k * 45.0 + 22.5)
                px = gx + (deck_r - 2.2) * math.cos(ang)
                pz = gz + (deck_r - 2.2) * math.sin(ang)
                g.add_frustum((px, yd, pz), 1.35, 1.25, 9.05, "cobalt" if k % 2 == 0 else "ivory", segments=6, cap_ends=False)
                g.add_frustum((px, yd + 7.8, pz), 1.50, 1.50, 0.45, "safety_orange", segments=6, cap_ends=False)

        # Circular Rotating Turntable Machine Showroom Pad (1 grand turntable per deck!)
        pad_x = gx + (7.5 if floor_idx == 0 else 0.0)
        pad_z = gz + (-4.0 if floor_idx == 0 else 0.0)
        pad_r = 7.4 if floor_idx < 3 else 6.8
        g.add_frustum((pad_x, yd, pad_z), pad_r + 0.8, pad_r + 0.6, 0.32, "steel", segments=12)
        g.add_ring_prism((pad_x, yd + 0.28, pad_z), pad_r - 0.4, pad_r + 0.45, 0.18, "glow_gold" if floor_idx % 2 == 0 else "glow_cyan", segments=12)
        g.add_frustum((pad_x, yd + 0.30, pad_z), pad_r - 0.5, pad_r - 0.5, 0.12, "cobalt_deep", segments=12)
        # Turntable directional star bar
        g.add_box((pad_x, yd + 0.44, pad_z), (pad_r * 1.15, 0.08, 1.1), "glow_gold", yaw_deg=floor_idx * 45.0)
        g.add_box((pad_x, yd + 0.44, pad_z), (1.1, 0.08, pad_r * 1.15), "glow_cyan", yaw_deg=floor_idx * 45.0)

        pad_id = f"turntable_garage_deck{floor_idx}"
        turntable_pads.append(
            {
                "id": pad_id,
                "deck": floor_idx,
                "position": v3(pad_x, yd + 0.45, pad_z),
                "radius": pad_r,
                "rotation_speed_deg_s": 24.0 if floor_idx % 2 == 0 else -24.0,
            }
        )
        item_spawns.append(
            {
                "id": f"machine_spawn_garage_deck{floor_idx}",
                "node": f"MachineSpawn_MegaCity_GarageDeck{floor_idx}",
                "position": v3(pad_x, yd + 0.85, pad_z),
                "category": "machine",
            }
        )
        add_empty(f"MachineSpawn_MegaCity_GarageDeck{floor_idx}", (pad_x, yd + 0.85, pad_z), root)

    # --- Sweeping Spiral Exterior Ramp (y0+0 -> y0+10 -> y0+20 -> y0+30 m, 3 full turns) ---
    spiral_r = 31.8
    spiral_w = 8.4
    total_steps = 36  # 12 segments per 360° turn -> smooth & clean tri budget
    start_ang = math.radians(195.0)
    spiral_pts: list[tuple[float, float, float]] = []
    lead_ang = start_ang - math.radians(18.0)
    lead_x = gx + (spiral_r + 2.5) * math.cos(lead_ang)
    lead_z = gz + (spiral_r + 2.5) * math.sin(lead_ang)
    spiral_pts.append((lead_x, terrain_height(lead_x, lead_z) + 0.18, lead_z))
    for i in range(total_steps + 1):
        t = i / total_steps
        ang = start_ang + t * (3.0 * 2.0 * math.pi)
        yy = y0 + t * 30.0
        spiral_pts.append((gx + spiral_r * math.cos(ang), yy, gz + spiral_r * math.sin(ang)))
    g.add_swept_ribbon(spiral_pts, width=spiral_w, thickness=0.95, mat="marble_cream", closed=False)

    # Glowing outer neon bumper strip along spiral exterior ramp
    outer_guard_pts = []
    for i in range(0, total_steps + 1, 2):
        t = i / total_steps
        ang = start_ang + t * (3.0 * 2.0 * math.pi)
        yy = y0 + t * 30.0 + 0.65
        outer_guard_pts.append((gx + (spiral_r + spiral_w * 0.46) * math.cos(ang), yy, gz + (spiral_r + spiral_w * 0.46) * math.sin(ang)))
    g.add_swept_rail_tube(outer_guard_pts, radius=0.32, mat="glow_cyan", sides=4, closed=False)

    # Support struts under spiral ramp every 60° + Deck connector bridges at y+10, +20, +30 m
    for k in range(6):
        ang = start_ang + math.radians(k * 60.0)
        sx = gx + (spiral_r + 1.5) * math.cos(ang)
        sz = gz + (spiral_r + 1.5) * math.sin(ang)
        sy = terrain_height(sx, sz) - 2.0
        top_y = y0 + (2.0 + k / 6.0) * 10.0 - 0.6
        g.add_frustum((sx, sy, sz), 0.95, 0.78, top_y - sy, "steel", segments=5, cap_ends=False)

    for floor_idx in (1, 2, 3):
        # At each full turn (ang = start_ang), bridge smoothly from spiral_r into deck_r
        ang = start_ang
        ca, sa = math.cos(ang), math.sin(ang)
        bx = gx + (deck_r + 2.2) * ca
        bz = gz + (deck_r + 2.2) * sa
        yaw_bridge = -math.degrees(ang)
        g.add_box((bx, y0 + floor_idx * 10.0 - 0.42, bz), (8.2, 0.85, 9.6), "marble_cream", yaw_deg=yaw_bridge)
        g.add_box((bx, y0 + floor_idx * 10.0 + 0.05, bz), (6.5, 0.08, 2.2), "glow_gold", yaw_deg=yaw_bridge)

    # --- Glowing Rolling Blast-Door Entry Bay (West side, facing Star Plaza) ---
    bay_x = gx - deck_r - 0.4
    bay_z = gz
    bay_w = 13.5
    bay_h = 8.4
    # Heavy safety-orange & cobalt industrial doorway frame
    g.add_box((bay_x, y0 + bay_h * 0.5, bay_z - bay_w * 0.5), (3.2, bay_h, 2.2), "safety_orange")
    g.add_box((bay_x, y0 + bay_h * 0.5, bay_z + bay_w * 0.5), (3.2, bay_h, 2.2), "safety_orange")
    g.add_box((bay_x, y0 + bay_h + 0.9, bay_z), (3.8, 2.0, bay_w + 3.2), "cobalt")
    g.add_box((bay_x - 1.95, y0 + bay_h + 1.0, bay_z), (0.35, 1.1, bay_w + 1.2), "glow_gold")
    # Partially rolled glowing ribbed blast-door slats at top of opening (leaving 5.8 m clear headroom!)
    for slat_i in range(4):
        g.add_box(
            (bay_x, y0 + 6.1 + slat_i * 0.55, bay_z),
            (0.65, 0.36, bay_w - 1.8),
            "glow_cyan" if slat_i % 2 == 0 else "steel",
        )
    # Smooth sloped entry apron descending West from Blast-Door Entry Bay onto terrain
    entry_outer_y = terrain_height(bay_x - 12.0, bay_z)
    g.add_ramp_wedge(
        (bay_x - 6.2, entry_outer_y - 0.1, bay_z),
        width=bay_w,
        length=12.5,
        height=max(0.35, y0 - entry_outer_y + 0.12),
        mat="deck_asphalt",
        yaw_deg=-90.0,  # climbs East (+X) into garage!
        sink=2.5,
    )

    # --- Green Repair Bay Ring on Deck 0 (SW quadrant of ground floor) ---
    rep_x = gx - 9.5
    rep_z = gz + 9.5
    g.add_ring_prism((rep_x, y0 + 0.04, rep_z), 4.6, 6.2, 0.24, "glow_green", segments=16)
    g.add_frustum((rep_x, y0 + 0.02, rep_z), 4.6, 4.6, 0.14, "steel", segments=16)
    # Glowing emerald repair cross inlay
    g.add_box((rep_x, y0 + 0.18, rep_z), (5.2, 0.08, 1.35), "glow_green")
    g.add_box((rep_x, y0 + 0.18, rep_z), (1.35, 0.08, 5.2), "glow_green")
    # Curved glowing green overhead repair gantry arch
    arch_pts = []
    for i in range(9):
        a = math.pi * i / 8.0
        arch_pts.append((rep_x + 5.8 * math.cos(a), y0 + 0.2 + 5.6 * math.sin(a), rep_z))
    g.add_swept_rail_tube(arch_pts, radius=0.38, mat="glow_green", sides=6, closed=False)

    # --- Rooftop Mega Ski-Jump Takeoff Deck (Deck 3, y0+30 m -> y0+43.5 m, aimed SE toward Harbor!) ---
    # Vector from (125, 82) toward Harbor (420, 350): dx=295, dz=268 => normalized (0.740, 0.672)
    # In glTF: fwd = (-sin(yaw), -cos(yaw)) = (0.740, 0.672) => yaw = atan2(-0.740, -0.672) ≈ -132.2°
    harbor_dx = BIOME_CENTERS["harbor"][0] - gx
    harbor_dz = BIOME_CENTERS["harbor"][1] - gz
    harbor_len = math.hypot(harbor_dx, harbor_dz)
    h_fx, h_fz = harbor_dx / harbor_len, harbor_dz / harbor_len
    ski_yaw = math.degrees(math.atan2(-h_fx, -h_fz))

    roof_y = y0 + 30.0
    # Sweeping Mega Ski-Jump Ramp extending out over the SE rooftop rim!
    ski_cx = gx + h_fx * 17.5
    ski_cz = gz + h_fz * 17.5
    g.add_ramp_wedge(
        (ski_cx, roof_y, ski_cz),
        width=13.5,
        length=28.0,
        height=13.5,
        mat="cobalt",
        yaw_deg=ski_yaw,
        sink=0.3,
    )
    # Glowing side launch rails & takeoff chevron beacons on the Mega Ski-Jump
    h_rx, h_rz = -h_fz, h_fx  # right vector perpendicular to (h_fx, h_fz)
    for side in (-6.5, 6.5):
        p0 = (ski_cx - h_fx * 13.5 + h_rx * side, roof_y + 0.4, ski_cz - h_fz * 13.5 + h_rz * side)
        p1 = (ski_cx + h_fx * 14.0 + h_rx * side, roof_y + 13.9, ski_cz + h_fz * 14.0 + h_rz * side)
        g.add_tube_segment(p0, p1, 0.48, 0.56, "glow_gold", segments=5)
    # Support struts beneath cantilevered ski-jump lip
    tip_x = ski_cx + h_fx * 12.5
    tip_z = ski_cz + h_fz * 12.5
    for side in (-5.0, 5.0):
        px = tip_x + h_rx * side
        pz = tip_z + h_rz * side
        g.add_tube_segment((gx + h_fx * 24.0 + h_rx * side, roof_y - 10.0, gz + h_fz * 24.0 + h_rz * side), (px, roof_y + 12.8, pz), 0.72, 0.60, "steel", segments=6)

    # Secondary NW Rooftop Launch Lip aimed toward Starlight Spire / Sky Citadel!
    sky_dx = BIOME_CENTERS["sky_citadel"][0] - gx
    sky_dz = BIOME_CENTERS["sky_citadel"][1] - gz
    sky_len = math.hypot(sky_dx, sky_dz)
    s_fx, s_fz = sky_dx / sky_len, sky_dz / sky_len
    sky_yaw = math.degrees(math.atan2(-s_fx, -s_fz))
    sky_rx = gx + s_fx * 18.0
    sky_rz = gz + s_fz * 18.0
    g.add_ramp_wedge(
        (sky_rx, roof_y, sky_rz),
        width=9.5,
        length=14.0,
        height=6.2,
        mat="teal",
        yaw_deg=sky_yaw,
        sink=0.25,
    )

    g.finalize("MegaCity_GrandCentralTurntableGarage", root)

    garage_manifest = {
        "id": "city_turntable_garage",
        "name": "4-Story Grand Central Turntable Garage",
        "node": "MegaCity_GrandCentralTurntableGarage",
        "biome": "city",
        "position": v3(gx, y0, gz),
        "decks": [r3(y0 + d) for d in deck_offsets],
        "entry_bay": {
            "position": v3(bay_x, y0 + 2.5, bay_z),
            "size": [3.8, 6.0, bay_w],
            "facing_yaw_deg": 90.0,
        },
        "repair_bay": {
            "position": v3(rep_x, y0 + 0.25, rep_z),
            "radius": 6.2,
        },
        "turntable_pads": turntable_pads,
        "rooftop_ski_jump": {
            "position": v3(ski_cx + h_fx * 12.0, roof_y + 13.5, ski_cz + h_fz * 12.0),
            "yaw_deg": r3(ski_yaw),
            "direction": v3(h_fx * 0.80, 0.60, h_fz * 0.80),
            "launch_velocity": 46.0,
            "target_biome": "harbor",
        },
    }

    ramps = [
        {
            "id": "ramp_megacity_garage_skijump",
            "node": "Ramp_MegaCity_GarageSkiJump",
            "position": v3(ski_cx, roof_y + 6.75, ski_cz),
            "size": [13.5, 13.5, 28.0],
            "launch_velocity": 46.0,
            "yaw_deg": r3(ski_yaw),
            "direction": v3(h_fx * 0.80, 0.60, h_fz * 0.80),
        },
        {
            "id": "ramp_megacity_garage_skyjump",
            "node": "Ramp_MegaCity_GarageSkyJump",
            "position": v3(sky_rx, roof_y + 3.1, sky_rz),
            "size": [9.5, 6.2, 14.0],
            "launch_velocity": 34.0,
            "yaw_deg": r3(sky_yaw),
            "direction": v3(s_fx * 0.78, 0.62, s_fz * 0.78),
        },
    ]
    boost_pads = [
        {
            "id": "boostpad_megacity_garage_entry",
            "node": "BoostPad_MegaCity_GarageEntry",
            "position": v3(bay_x - 5.5, y0 - 0.1, bay_z),
            "size": [9.0, 0.22, 6.5],
            "impulse": 24.0,
            "yaw_deg": -90.0,
            "direction": [1.0, 0.0, 0.0],
        },
        {
            "id": "boostpad_megacity_garage_skirunway",
            "node": "BoostPad_MegaCity_GarageSkiRunway",
            "position": v3(gx + h_fx * 2.0, roof_y + 0.15, gz + h_fz * 2.0),
            "size": [8.5, 0.22, 11.0],
            "impulse": 34.0,
            "yaw_deg": r3(ski_yaw),
            "direction": v3(h_fx, 0.0, h_fz),
        },
    ]
    landmarks = [
        {
            "id": "city_turntable_garage",
            "name": "4-Story Grand Central Turntable Garage",
            "position": v3(gx, y0, gz),
            "bounds_min": v3(gx - 38.0, skirt_y, gz - 38.0),
            "bounds_max": v3(gx + 38.0, roof_y + 14.5, gz + 38.0),
            "description": "4-story open showroom garage with sweeping exterior spiral ramp, rolling glowing blast-door entry bay, 4 circular rotating turntable machine pads, green repair bay ring, and rooftop Mega Ski-Jump aimed toward Harbor Bay.",
        }
    ]
    return garage_manifest, ramps, boost_pads, item_spawns, landmarks


# ---------------------------------------------------------------------------
# 4. 14 Rounded Pastel Kirby Air Ride Skyscrapers + 6 Elevated Sky-Bridges
# ---------------------------------------------------------------------------


SKYSCRAPERS: list[dict[str, Any]] = [
    # NE Quadrant (4)
    {"id": "T01", "name": "Cobalt Prism Tower",      "x":  78.0, "z":  -72.0, "r": 14.5, "h": 88.0, "body": "cobalt",     "win": "window_neon_cyan", "dome": "ivory"},
    {"id": "T02", "name": "Mint Cloud Spire",        "x": 142.0, "z":  -62.0, "r": 15.0, "h": 74.0, "body": "mint",       "win": "window_neon_warm", "dome": "butter"},
    {"id": "T03", "name": "Butter Sunburst Tower",   "x":  62.0, "z": -148.0, "r": 14.0, "h": 66.0, "body": "butter",     "win": "window_neon_cyan", "dome": "coral"},
    {"id": "T04", "name": "Lavender Horizon Hall",   "x": 148.0, "z": -142.0, "r": 15.5, "h": 92.0, "body": "lavender",   "win": "window_neon_pink", "dome": "ivory"},
    # NW Quadrant (3, clear of Botanical Dome at -105, -80)
    {"id": "T05", "name": "Coral Starlight Suites",  "x": -62.0, "z": -158.0, "r": 14.5, "h": 78.0, "body": "coral",      "win": "window_neon_warm", "dome": "ivory"},
    {"id": "T06", "name": "Skyglass Conservatory",   "x": -176.0,"z":  -64.0, "r": 14.0, "h": 62.0, "body": "sky",        "win": "window_neon_cyan", "dome": "mint"},
    {"id": "T07", "name": "Peach Aurora Tower",      "x": -148.0,"z": -152.0, "r": 15.0, "h": 84.0, "body": "peach",      "win": "window_neon_warm", "dome": "lavender"},
    # SW Quadrant (4)
    {"id": "T08", "name": "Rose Carousel Tower",     "x": -74.0, "z":   76.0, "r": 14.5, "h": 82.0, "body": "rose",       "win": "window_neon_pink", "dome": "ivory"},
    {"id": "T09", "name": "Turquoise Arcade Spire",  "x": -148.0,"z":   64.0, "r": 15.0, "h": 68.0, "body": "teal",       "win": "window_neon_cyan", "dome": "butter"},
    {"id": "T10", "name": "Ivory Grand Hotel",       "x": -66.0, "z":  156.0, "r": 15.5, "h": 94.0, "body": "ivory",      "win": "window_neon_warm", "dome": "cobalt"},
    {"id": "T11", "name": "Periwinkle Vista Tower",  "x": -152.0,"z":  144.0, "r": 14.0, "h": 56.0, "body": "periwinkle", "win": "window_neon_cyan", "dome": "peach"},
    # SE Quadrant (3, clear of Turntable Garage at 125, 82 & its SE ski-jump corridor)
    {"id": "T12", "name": "Citrine Metro Tower",     "x":  58.0, "z":  148.0, "r": 14.5, "h": 72.0, "body": "butter",     "win": "window_neon_warm", "dome": "teal"},
    {"id": "T13", "name": "Mint Harbor Gateway",     "x": 192.0, "z":   42.0, "r": 13.5, "h": 38.0, "body": "mint",       "win": "window_neon_cyan", "dome": "ivory"},
    {"id": "T14", "name": "Coral Promenade Tower",   "x": 102.0, "z":  194.0, "r": 13.5, "h": 44.0, "body": "coral",      "win": "window_neon_pink", "dome": "butter"},
]


def build_skyscrapers_and_skybridges(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
) -> tuple[dict[str, dict[str, float]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build 14 rounded pastel Kirby skyscrapers (38..94 m) with recessed neon window rings, domed roofs & 6 sky-bridges."""
    g = GeoBuilder(mats)
    tower_info: dict[str, dict[str, float]] = {}
    item_spawns: list[dict[str, Any]] = []
    landmarks: list[dict[str, Any]] = []

    for idx, t in enumerate(SKYSCRAPERS):
        tx, tz, tr, th = t["x"], t["z"], t["r"], t["h"]
        cy, min_y, max_y = footprint_heights(tx, tz, tr + 2.0, samples=10)
        skirt_y = min_y - 4.5
        base_y = max_y + 0.15

        # Single continuous lathed watertight skyscraper profile:
        # Podium -> golden belt -> alternating pastel bands & genuinely RECESSED glowing neon window rings -> roof terrace!
        podium_h = 8.5
        shaft_bot = base_y + podium_h
        shaft_top = base_y + th - tr * 0.62
        band_count = max(3, min(4, int((shaft_top - shaft_bot) / 16.0)))
        band_span = (shaft_top - shaft_bot) / band_count

        podium_mat = "ivory" if idx % 2 == 0 else "marble_cream"
        profile: list[tuple[float, float, str | None]] = [
            (skirt_y, tr + 2.0, podium_mat),
            (base_y + podium_h - 0.6, tr + 1.4, "gold_metal"),
            (base_y + podium_h, tr + 1.7, podium_mat),
            (shaft_bot, tr, t["body"]),
        ]

        cur_y = shaft_bot
        for b_i in range(band_count):
            taper0 = 1.0 - 0.04 * b_i
            taper1 = 1.0 - 0.04 * (b_i + 0.65)
            r0 = tr * taper0
            r1 = tr * taper1
            solid_h = band_span * 0.68
            win_h = band_span * 0.32
            y_win_bot = cur_y + solid_h
            y_win_top = cur_y + band_span

            # Pastel band rises to sill, steps inward by 1.35 m for genuine recessed neon window ring, then steps back out
            profile.append((y_win_bot, r1, "ivory"))
            profile.append((y_win_bot + 0.15, r1 - 1.35, t["win"]))
            profile.append((y_win_top - 0.15, r1 - 1.35, "ivory"))
            next_r = tr * (1.0 - 0.04 * (b_i + 1))
            profile.append((y_win_top, next_r, t["body"] if b_i < band_count - 1 else "ivory"))
            cur_y = y_win_top

        # Rooftop parapet & neon crown lip
        top_r = tr * (1.0 - 0.04 * band_count) + 0.9
        roof_y = shaft_top
        crown_mat = "glow_gold" if idx % 2 == 0 else "glow_cyan"
        profile.append((roof_y + 1.1, top_r + 0.35, crown_mat))
        profile.append((roof_y + 1.75, top_r + 0.35, "ivory"))

        g.add_lathed_profile(tx, tz, profile, segments=10, cap_top=True, smooth=True)

        # Domed Roof + Golden Finial Spire
        dome_r = top_r * 0.72
        dome_h = max(6.5, (base_y + th) - (roof_y + 1.2))
        g.add_dome((tx, roof_y + 1.65, tz), dome_r, dome_h, t["dome"], segments=10, rings=3)
        g.add_frustum((tx, roof_y + 1.65 + dome_h - 0.4, tz), 0.72, 0.12, 5.2, "gold_metal", segments=5, cap_ends=False)

        tower_info[t["id"]] = {
            "x": tx,
            "z": tz,
            "r": tr,
            "base_y": base_y,
            "roof_y": roof_y + 1.75,
            "mid_y": base_y + min(th * 0.50, 39.0),
            "top_y": roof_y + 1.65 + dome_h + 4.8,
        }

        # Rooftop item/patch spawn on alternate skyscrapers
        if idx % 2 == 0:
            sx = tx + (top_r - 2.2) * math.cos(idx)
            sz = tz + (top_r - 2.2) * math.sin(idx)
            sy = roof_y + 2.8
            cat = "ability" if idx % 4 == 0 else "patch"
            node_name = f"ItemSpawn_MegaCity_{t['id']}Roof"
            item_spawns.append({"id": node_name.lower(), "node": node_name, "position": v3(sx, sy, sz), "category": cat})
            add_empty(node_name, (sx, sy, sz), root)

    # --- 6 Elevated Sky-Bridges linking skyscraper rooftops / upper terraces ---
    bridge_pairs = [
        ("T01", "T02", 44.0, "glow_cyan"),
        ("T03", "T04", 46.0, "glow_gold"),
        ("T03", "T05", 48.0, "glow_magenta"),  # Spans North Boulevard high above North Cannon!
        ("T05", "T07", 50.0, "glow_cyan"),
        ("T08", "T09", 44.0, "glow_gold"),
        ("T10", "T12", 48.0, "glow_cyan"),     # Spans South Boulevard grandly!
    ]
    for b_idx, (a_id, b_id, y_bridge, rail_mat) in enumerate(bridge_pairs):
        a = tower_info[a_id]
        b = tower_info[b_id]
        dx, dz = b["x"] - a["x"], b["z"] - a["z"]
        dist = math.hypot(dx, dz)
        ux, uz = dx / dist, dz / dist
        p0 = (a["x"] + ux * (a["r"] * 0.78), y_bridge, a["z"] + uz * (a["r"] * 0.78))
        p1 = (b["x"] - ux * (b["r"] * 0.78), y_bridge, b["z"] - uz * (b["r"] * 0.78))
        pts = []
        for s_i in range(5):
            u = s_i / 4.0
            arch = 3.2 * math.sin(math.pi * u)
            pts.append((p0[0] + (p1[0] - p0[0]) * u, y_bridge + arch, p0[2] + (p1[2] - p0[2]) * u))
        g.add_swept_ribbon(pts, width=7.2, thickness=1.15, mat="ivory", closed=False)

        rx, rz = -uz, ux
        for side in (-3.45, 3.45):
            r_pts = [(p[0] + rx * side, p[1] + 0.95, p[2] + rz * side) for p in pts]
            g.add_swept_rail_tube(r_pts, radius=0.28, mat=rail_mat, sides=4, closed=False)
        mid = pts[2]
        g.add_tube_segment((mid[0] - rx * 3.5, mid[1], mid[2] - rz * 3.5), (mid[0], mid[1] + 5.2, mid[2]), 0.34, 0.30, "gold_metal", segments=4, cap_ends=False)
        g.add_tube_segment((mid[0] + rx * 3.5, mid[1], mid[2] + rz * 3.5), (mid[0], mid[1] + 5.2, mid[2]), 0.34, 0.30, "gold_metal", segments=4, cap_ends=False)

        node_name = f"ItemSpawn_MegaCity_SkyBridge{b_idx + 1}"
        item_spawns.append({"id": node_name.lower(), "node": node_name, "position": v3(mid[0], mid[1] + 1.3, mid[2]), "category": "patch"})
        add_empty(node_name, (mid[0], mid[1] + 1.3, mid[2]), root)

    g.finalize("MegaCity_SkyscrapersAndSkyBridges", root)

    landmarks.append(
        {
            "id": "mega_downtown_skyline",
            "name": "Sunport Pastel Skyscraper Ring & Sky-Bridges",
            "position": v3(0.0, 48.0, 0.0),
            "bounds_min": v3(-210.0, 0.0, -210.0),
            "bounds_max": v3(210.0, 106.0, 210.0),
            "description": "14 rounded pastel Kirby skyscrapers (38..94 m) with recessed glowing neon window rings, domed roofs, and 6 elevated rooftop sky-bridges.",
        }
    )
    return tower_info, item_spawns, landmarks


# ---------------------------------------------------------------------------
# 5. Glowing Boulevard Welcome Arches & Terrain-Planted Streetlamps
# ---------------------------------------------------------------------------


def build_boulevard_arches_and_streetlamps(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
) -> None:
    """Build 6 glowing Boulevard Welcome Arches and 24 streetlamps planted onto terrain_height(x, z)."""
    g = GeoBuilder(mats)

    # 4 cardinal Boulevard Welcome Arches + 2 diagonal district gateway arches
    arches = [
        (0.0, -188.0, 0.0, 28.0, 17.5, "glow_cyan"),     # North Boulevard (to Glacier / Cavern)
        (0.0, 188.0, 0.0, 28.0, 17.5, "glow_gold"),      # South Boulevard (to Emerald Meadows)
        (188.0, 0.0, 90.0, 28.0, 17.5, "glow_magenta"),  # East Boulevard (to Volcano / Harbor)
        (-188.0, 0.0, 90.0, 28.0, 17.5, "glow_cyan"),    # West Boulevard (to Forest / Western)
        (110.0, -110.0, -45.0, 22.0, 14.5, "glow_gold"), # NE Plaza Approach
        (-110.0, 110.0, -45.0, 22.0, 14.5, "glow_magenta"),  # SW Plaza Approach
    ]
    for cx, cz, yaw_deg, span, height, glow_mat in arches:
        rad = math.radians(yaw_deg)
        # Span direction along local X: (cos(yaw), -sin(yaw)) in glTF
        sx_dir, sz_dir = math.cos(rad), -math.sin(rad)
        half = span * 0.5
        ly0 = terrain_height(cx - sx_dir * half, cz - sz_dir * half)
        ly1 = terrain_height(cx + sx_dir * half, cz + sz_dir * half)
        base_y = max(ly0, ly1)

        # Anchor both legs deeply into terrain
        for sign, leg_y in ((-1.0, ly0), (1.0, ly1)):
            lx = cx + sx_dir * half * sign
            lz = cz + sz_dir * half * sign
            g.add_frustum((lx, leg_y - 2.8, lz), 2.1, 1.6, (base_y - leg_y) + 5.2, "ivory", segments=6, cap_ends=False)
            g.add_frustum((lx, base_y + 2.2, lz), 2.2, 1.9, 0.7, "gold_metal", segments=6, cap_ends=False)

        # Sweeping arched portal beam (8 segments)
        arch_pts = []
        for i in range(9):
            u = i / 8.0
            a = math.pi * u
            px = cx - sx_dir * half * math.cos(a)
            pz = cz - sz_dir * half * math.cos(a)
            py = base_y + 2.4 + height * math.sin(a)
            arch_pts.append((px, py, pz))
        g.add_swept_rail_tube(arch_pts, radius=1.25, mat="cobalt", sides=5, closed=False)
        glow_pts = [(p[0], p[1] - 1.15, p[2]) for p in arch_pts]
        g.add_swept_rail_tube(glow_pts, radius=0.45, mat=glow_mat, sides=4, closed=False)
        # Golden star crest at apex
        apex = arch_pts[4]
        g.add_sphere((apex[0], apex[1] + 2.1, apex[2]), 1.65, "glow_gold", segments=6, rings=4)

    # 24 Boulevard & Plaza Ring Streetlamps planted individually on terrain_height(x, z)
    lamp_coords: list[tuple[float, float]] = []
    for d in (-150.0, -90.0, 90.0, 150.0):
        lamp_coords.extend([(15.5, d), (-15.5, d), (d, 15.5), (d, -15.5)])
    # 8 Plaza perimeter lamps at r=58.5 m
    for k in range(8):
        ang = math.radians(k * 45.0 + 22.5)
        lamp_coords.append((58.5 * math.cos(ang), 58.5 * math.sin(ang)))

    # Keep 24 nicely spaced streetlamps (every lamp cleanly grounded)
    for lx, lz in lamp_coords[:24]:
        ly = terrain_height(lx, lz)
        g.add_frustum((lx, ly - 1.5, lz), 0.55, 0.28, 8.6, "steel", segments=5, cap_ends=False)
        g.add_sphere((lx, ly + 7.8, lz), 0.85, "glow_gold", segments=5, rings=3)

    g.finalize("MegaCity_BoulevardArchesAndLamps", root)


# ---------------------------------------------------------------------------
# 6. 2 Multi-Tier Elevated Neon City Monorail Grind Rails (Rail_MegaCity_*)
# ---------------------------------------------------------------------------


def build_monorail_grind_rails(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build 2 multi-tier elevated neon monorail grind rails with terrain-planted pylons."""
    rails_manifest: list[dict[str, Any]] = []
    landmarks: list[dict[str, Any]] = []

    # Tier 1: Rail_MegaCity_LowerLoop — Inner downtown undulating neon-cyan loop (r ≈ 62..74 m, y ≈ 15..24 m)
    lower_pts: list[tuple[float, float, float]] = []
    n_low = 28
    for i in range(n_low):
        theta = 2.0 * math.pi * i / n_low
        rad = 66.0 + 6.5 * math.cos(4.0 * theta)
        x = rad * math.cos(theta)
        z = rad * math.sin(theta)
        y = max(terrain_height(x, z), 3.0) + 15.5 + 4.8 * math.sin(2.0 * theta + 0.5)
        lower_pts.append((x, y, z))

    g_low = GeoBuilder(mats)
    g_low.add_swept_rail_tube(lower_pts, radius=0.68, mat="glow_cyan", sides=5, closed=True)
    lower_top = [(p[0], p[1] + 0.56, p[2]) for p in lower_pts]
    g_low.add_swept_rail_tube(lower_top, radius=0.28, mat="glow_gold", sides=4, closed=True)
    # 14 sleek tapered support pylons planted directly into terrain_height
    for i in range(0, n_low, 2):
        px, py, pz = lower_pts[i]
        ty = terrain_height(px, pz) - 2.5
        g_low.add_frustum((px, ty, pz), 1.35, 0.72, (py - 0.65) - ty, "ivory", segments=5, cap_ends=False)
        g_low.add_frustum((px, py - 1.5, pz), 1.25, 1.05, 0.9, "cobalt", segments=5, cap_ends=False)
    g_low.finalize("Rail_MegaCity_LowerLoop", root)

    rails_manifest.append(
        {
            "id": "rail_megacity_lower_loop",
            "node": "Rail_MegaCity_LowerLoop",
            "name": "Sunport Inner Plaza Neon Monorail",
            "tier": 1,
            "closed": True,
            "grind_speed": 36.0,
            "points": [v3(*p) for p in lower_pts],
        }
    )

    # Tier 2: Rail_MegaCity_UpperSkyline — High-altitude express magenta/cyan skyline loop (r ≈ 134..166 m, y ≈ 34..52 m)
    upper_pts: list[tuple[float, float, float]] = []
    n_hi = 32
    for i in range(n_hi):
        theta = 2.0 * math.pi * i / n_hi
        rad = 148.0 + 16.0 * math.sin(3.0 * theta - 0.4)
        x = rad * math.cos(theta)
        z = rad * math.sin(theta)
        y = max(terrain_height(x, z), 3.0) + 39.0 + 9.5 * math.cos(2.0 * theta - 0.7)
        upper_pts.append((x, y, z))

    g_hi = GeoBuilder(mats)
    g_hi.add_swept_rail_tube(upper_pts, radius=0.76, mat="glow_magenta", sides=5, closed=True)
    upper_top = [(p[0], p[1] + 0.62, p[2]) for p in upper_pts]
    g_hi.add_swept_rail_tube(upper_top, radius=0.30, mat="glow_cyan", sides=4, closed=True)
    for i in range(0, n_hi, 3):
        px, py, pz = upper_pts[i]
        ty = terrain_height(px, pz) - 3.0
        g_hi.add_frustum((px, ty, pz), 1.85, 0.85, (py - 0.75) - ty, "steel", segments=5, cap_ends=False)
        g_hi.add_frustum((px, py - 2.0, pz), 1.55, 1.25, 1.2, "glow_gold", segments=5, cap_ends=False)
    g_hi.finalize("Rail_MegaCity_UpperSkyline", root)

    rails_manifest.append(
        {
            "id": "rail_megacity_upper_skyline",
            "node": "Rail_MegaCity_UpperSkyline",
            "name": "Sunport High-Altitude Skyline Express Rail",
            "tier": 2,
            "closed": True,
            "grind_speed": 44.0,
            "points": [v3(*p) for p in upper_pts],
        }
    )

    landmarks.append(
        {
            "id": "megacity_dual_monorail",
            "name": "Dual-Tier Elevated Neon City Monorails",
            "position": v3(0.0, 32.0, 0.0),
            "bounds_min": v3(-166.0, 0.0, -166.0),
            "bounds_max": v3(166.0, 56.0, 166.0),
            "description": "Two stacked closed glowing neon monorail grind loops (Lower Plaza Loop at y=15..24 m and Upper Skyline Express at y=34..52 m).",
        }
    )
    return rails_manifest, landmarks


# ---------------------------------------------------------------------------
# 7. Downtown Star Launch Cannon (0, y, -110) & Switch-Activated Hard-Light Bridge
# ---------------------------------------------------------------------------


def build_star_cannon_and_hardlight_bridge(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    dais_y: float,
    tower_info: dict[str, dict[str, float]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build North Plaza Star Launch Cannon aimed at Sky Citadel + Switch-Activated Hard-Light Rooftop Bridge."""
    # --- Downtown Star Launch Cannon at (0, y, -110) ---
    cx, cz = 0.0, -110.0
    _, min_y, max_y = footprint_heights(cx, cz, 14.0, samples=10)
    terrace_y = max_y + 0.55
    skirt_y = min_y - 3.0

    g = GeoBuilder(mats)
    # Star-engraved North Plaza Cannon Terrace
    g.add_frustum((cx, skirt_y, cz), 15.2, 14.0, terrace_y - skirt_y, "marble_cream", segments=16, smooth=False)
    g.add_ring_prism((cx, terrace_y, cz), 12.6, 14.0, 0.45, "glow_gold", segments=16)
    g.add_frustum((cx, terrace_y, cz), 6.2, 5.8, 0.45, "cobalt", segments=12)

    # N and S sloped entry ramps onto the Cannon Terrace
    for side_z, yaw_in in ((-15.5, 180.0), (15.5, 0.0)):
        ey = terrain_height(cx, cz + side_z * 1.15)
        g.add_ramp_wedge(
            (cx, ey - 0.1, cz + side_z),
            width=10.5,
            length=8.5,
            height=max(0.4, terrace_y - ey + 0.15),
            mat="marble_warm",
            yaw_deg=yaw_in,
            sink=2.0,
        )

    # Aim vector from Cannon (0, terrace_y + 4.0, -110) directly toward Floating Sky Citadel (0, 170, -90)!
    sky_cx, sky_cz = BIOME_CENTERS["sky_citadel"][0], BIOME_CENTERS["sky_citadel"][1]
    sky_target = (sky_cx, 170.0, sky_cz)
    barrel_base = (cx, terrace_y + 3.2, cz)
    aim_vec = Vector((sky_target[0] - barrel_base[0], sky_target[1] - barrel_base[1], sky_target[2] - barrel_base[2]))
    aim_dir = aim_vec.normalized()
    barrel_tip = (
        barrel_base[0] + aim_dir.x * 11.5,
        barrel_base[1] + aim_dir.y * 11.5,
        barrel_base[2] + aim_dir.z * 11.5,
    )

    # Cannon cradle & sculpted Kirby Star Barrel
    g.add_box((cx - 3.6, terrace_y + 2.4, cz), (1.8, 4.6, 5.2), "gold_metal")
    g.add_box((cx + 3.6, terrace_y + 2.4, cz), (1.8, 4.6, 5.2), "gold_metal")
    g.add_sphere(barrel_base, 3.1, "cobalt_deep", segments=10, rings=6)
    g.add_tube_segment(barrel_base, barrel_tip, 2.85, 3.25, "cobalt", segments=12)
    # Glowing gold star muzzle collar & mid-ring
    mid_ring_a = (barrel_base[0] + aim_dir.x * 5.5, barrel_base[1] + aim_dir.y * 5.5, barrel_base[2] + aim_dir.z * 5.5)
    mid_ring_b = (barrel_base[0] + aim_dir.x * 6.5, barrel_base[1] + aim_dir.y * 6.5, barrel_base[2] + aim_dir.z * 6.5)
    g.add_tube_segment(mid_ring_a, mid_ring_b, 3.35, 3.35, "glow_gold", segments=12)
    muzzle_a = (barrel_base[0] + aim_dir.x * 10.6, barrel_base[1] + aim_dir.y * 10.6, barrel_base[2] + aim_dir.z * 10.6)
    muzzle_b = (barrel_base[0] + aim_dir.x * 12.1, barrel_base[1] + aim_dir.y * 12.1, barrel_base[2] + aim_dir.z * 12.1)
    g.add_tube_segment(muzzle_a, muzzle_b, 3.65, 3.85, "glow_gold", segments=12)
    g.add_sphere(barrel_tip, 2.3, "glow_cyan", segments=8, rings=5)

    g.finalize("Cannon_MegaCity_NorthStarLaunch", root)

    cannons = [
        {
            "id": "cannon_megacity_sky_citadel",
            "node": "Cannon_MegaCity_NorthStarLaunch",
            "name": "Downtown Star Launch Cannon",
            "position": v3(cx, terrace_y + 2.2, cz),
            "muzzle": v3(*barrel_tip),
            "target": v3(*sky_target),
            "aim_direction": v3(aim_dir.x, aim_dir.y, aim_dir.z),
            "launch_velocity": 86.0,
            "trigger_radius": 5.5,
        }
    ]

    # --- Switch-Activated Hard-Light Rooftop Bridge ---
    # Links T01 Cobalt Prism Tower (78, y_link, -72) directly to Starlight Spire Observation Deck 1 (0, dais_y + 38.9, 0)!
    t01 = tower_info["T01"]
    link_y = dais_y + 38.9  # ~43.66 m — aligns seamlessly with Spire Observation Deck 1!
    dx, dz = 0.0 - t01["x"], 0.0 - t01["z"]
    dist = math.hypot(dx, dz)
    ux, uz = dx / dist, dz / dist

    # Switch pedestal mounted on T01's mid-level Sky-Balcony projecting toward Spire!
    sw_x = t01["x"] + ux * (t01["r"] + 3.2)
    sw_z = t01["z"] + uz * (t01["r"] + 3.2)
    sw_g = GeoBuilder(mats)
    sw_g.add_frustum((sw_x, link_y - 2.2, sw_z), 5.6, 6.2, 2.2, "ivory", segments=10)
    sw_g.add_ring_prism((sw_x, link_y, sw_z), 3.6, 5.0, 0.38, "gold_metal", segments=12)
    sw_g.add_frustum((sw_x, link_y + 0.15, sw_z), 3.4, 3.2, 0.45, "glow_magenta", segments=12)
    sw_g.add_box((sw_x, link_y + 0.65, sw_z), (3.8, 0.18, 1.0), "glow_gold", yaw_deg=45.0)
    sw_g.add_box((sw_x, link_y + 0.65, sw_z), (1.0, 0.18, 3.8), "glow_gold", yaw_deg=45.0)
    sw_g.finalize("Switch_MegaCity_HardLightBridge", root)

    # Hard-Light Rooftop Bridge spanning from Switch Balcony into Spire Observation Deck 1!
    b_start = (sw_x + ux * 5.2, link_y, sw_z + uz * 5.2)
    b_end = (0.0 - ux * 15.2, link_y, 0.0 - uz * 15.2)
    hl_pts = []
    for i in range(9):
        u = i / 8.0
        hl_pts.append((b_start[0] + (b_end[0] - b_start[0]) * u, link_y + 1.4 * math.sin(math.pi * u), b_start[2] + (b_end[2] - b_start[2]) * u))
    hl_g = GeoBuilder(mats)
    hl_g.add_swept_ribbon(hl_pts, width=7.4, thickness=0.55, mat="hard_light", closed=False)
    rx, rz = -uz, ux
    for side in (-3.6, 3.6):
        edge_pts = [(p[0] + rx * side, p[1] + 0.45, p[2] + rz * side) for p in hl_pts]
        hl_g.add_swept_rail_tube(edge_pts, radius=0.26, mat="glow_gold", sides=5, closed=False)
    hl_g.finalize("HardLightBridge_MegaCity_SpireLink", root)

    switches = [
        {
            "id": "switch_megacity_hardlight_bridge",
            "node": "Switch_MegaCity_HardLightBridge",
            "target_node": "HardLightBridge_MegaCity_SpireLink",
            "name": "Starlight Spire Hard-Light Rooftop Bridge Switch",
            "position": v3(sw_x, link_y + 0.5, sw_z),
            "trigger_radius": 4.2,
            "action": "toggle_hard_light_bridge",
            "bridge_start": v3(*b_start),
            "bridge_end": v3(*b_end),
            "duration_sec": 35.0,
        }
    ]
    landmarks = [
        {
            "id": "north_star_cannon",
            "name": "Downtown Star Launch Cannon",
            "position": v3(cx, terrace_y, cz),
            "bounds_min": v3(cx - 16.0, skirt_y, cz - 20.0),
            "bounds_max": v3(cx + 16.0, terrace_y + 16.0, cz + 20.0),
            "description": "North plaza marble terrace with a golden-cobalt Kirby Star Launch Cannon aimed directly up at the Floating Sky Citadel.",
        },
        {
            "id": "hardlight_rooftop_bridge",
            "name": "Switch-Activated Hard-Light Rooftop Bridge",
            "position": v3((b_start[0] + b_end[0]) * 0.5, link_y, (b_start[2] + b_end[2]) * 0.5),
            "bounds_min": v3(min(b_start[0], b_end[0]) - 5.0, link_y - 1.0, min(b_start[2], b_end[2]) - 5.0),
            "bounds_max": v3(max(b_start[0], b_end[0]) + 5.0, link_y + 3.0, max(b_start[2], b_end[2]) + 5.0),
            "description": "Translucent cyan-gold hard-light sky-bridge activated by a glowing floor switch linking Cobalt Prism Tower directly to the Starlight Spire's Observation Deck 1.",
        },
    ]
    return cannons, switches, landmarks


# ---------------------------------------------------------------------------
# 8. Boost Pads, Arcade Ramps, Destructibles, Updrafts & Item Spawns
# ---------------------------------------------------------------------------


def build_interactive_props(
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    dais_y: float,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """Build freestanding boost pads, ramps, destructibles, updraft vents & item spawns planted on terrain."""
    boost_pads: list[dict[str, Any]] = []
    ramps: list[dict[str, Any]] = []
    destructibles: list[dict[str, Any]] = []
    updrafts: list[dict[str, Any]] = []
    item_spawns: list[dict[str, Any]] = []

    # --- Freestanding Boost Pads (9 across boulevards & plaza ring) ---
    bp_g = GeoBuilder(mats)
    bp_specs = [
        ("NorthBlvd_Outer",   0.0, -152.0,  0.0, 28.0),
        ("NorthBlvd_Inner",   0.0,  -72.0,  0.0, 26.0),
        ("SouthBlvd_Inner",   0.0,   78.0,180.0, 26.0),
        ("SouthBlvd_Outer",   0.0,  156.0,180.0, 28.0),
        ("EastBlvd_Inner",   76.0,    0.0,-90.0, 26.0),
        ("EastBlvd_Outer",  156.0,    0.0,-90.0, 28.0),
        ("WestBlvd_Inner",  -76.0,    0.0, 90.0, 26.0),
        ("WestBlvd_Outer", -156.0,    0.0, 90.0, 28.0),
        ("Plaza_StarRing",   36.0,    0.0,  0.0, 25.0),
    ]
    for label, x, z, yaw_deg, impulse in bp_specs:
        y = (dais_y - 0.55) if math.hypot(x, z) < 42.0 else terrain_height(x, z)
        bp_g.add_box((x, y + 0.10, z), (7.6, 0.24, 11.2), "cobalt_deep", yaw_deg=yaw_deg)
        bp_g.add_box((x, y + 0.24, z), (6.4, 0.08, 9.8), "glow_cyan", yaw_deg=yaw_deg)
        bp_g.add_box((x, y + 0.28, z), (3.6, 0.08, 4.6), "glow_gold", yaw_deg=yaw_deg)
        rad = math.radians(yaw_deg)
        fx, fz = -math.sin(rad), -math.cos(rad)
        node_name = f"BoostPad_MegaCity_{label}"
        boost_pads.append(
            {
                "id": node_name.lower(),
                "node": node_name,
                "position": v3(x, y + 0.24, z),
                "size": [7.6, 0.26, 11.2],
                "impulse": impulse,
                "yaw_deg": yaw_deg,
                "direction": v3(fx, 0.0, fz),
            }
        )
    bp_g.finalize("MegaCity_BoostPads", root)

    # --- Freestanding Kirby Arcade Jump Ramps (6 planted onto terrain_height) ---
    rmp_g = GeoBuilder(mats)
    ramp_specs = [
        ("NorthBoulevardJump",  -16.0, -130.0,  0.0,  8.5, 14.0, 4.2, 26.0),
        ("SouthBoulevardJump",   16.0,  122.0,180.0,  8.5, 14.0, 4.2, 26.0),
        ("EastRailApproach",     92.0,  -18.0,-90.0,  8.5, 15.0, 4.8, 28.0),
        ("WestRailApproach",    -92.0,   18.0, 90.0,  8.5, 15.0, 4.8, 28.0),
        ("NE_SkywayLaunch",     106.0,  -94.0,-45.0,  9.0, 16.0, 5.2, 30.0),
        ("SW_PlazaLeap",        -98.0,   98.0,135.0,  9.0, 16.0, 5.2, 30.0),
    ]
    for label, x, z, yaw_deg, w, l, h, vel in ramp_specs:
        y = terrain_height(x, z)
        rmp_g.add_ramp_wedge((x, y, z), width=w, length=l, height=h, mat="safety_orange", yaw_deg=yaw_deg, sink=1.8)
        rmp_g.add_ramp_wedge((x, y + 0.08, z), width=w - 1.6, length=l - 0.6, height=h + 0.04, mat="glow_gold", yaw_deg=yaw_deg, sink=0.4)
        rad = math.radians(yaw_deg)
        fx, fz = -math.sin(rad), -math.cos(rad)
        node_name = f"Ramp_MegaCity_{label}"
        ramps.append(
            {
                "id": node_name.lower(),
                "node": node_name,
                "position": v3(x, y + h * 0.5, z),
                "size": [w, h, l],
                "launch_velocity": vel,
                "yaw_deg": yaw_deg,
                "direction": v3(fx * 0.85, 0.53, fz * 0.85),
            }
        )
    rmp_g.finalize("MegaCity_ArcadeRamps", root)

    # --- Destructibles (12 Star Supply Crates, Neon Crystal Pillars & Glass Kiosks) ---
    dst_g = GeoBuilder(mats)
    destructible_specs = [
        ("StarCrate_PlazaNE",       20.0,  -20.0, "star_crate",    3.2, 35.0),
        ("StarCrate_PlazaNW",      -20.0,  -20.0, "star_crate",    3.2, 35.0),
        ("StarCrate_PlazaSE",       20.0,   20.0, "star_crate",    3.2, 35.0),
        ("StarCrate_PlazaSW",      -20.0,   20.0, "star_crate",    3.2, 35.0),
        ("CrystalPillar_NorthE",    24.0,  -95.0, "neon_pillar",   2.8, 55.0),
        ("CrystalPillar_NorthW",   -24.0,  -95.0, "neon_pillar",   2.8, 55.0),
        ("GlassKiosk_SouthE",       26.0,   98.0, "glass_kiosk",   4.2, 45.0),
        ("GlassKiosk_SouthW",      -26.0,   98.0, "glass_kiosk",   4.2, 45.0),
        ("StarCrate_EastBlvd",     116.0,  -18.0, "star_crate",    3.2, 35.0),
        ("StarCrate_WestBlvd",    -122.0,   18.0, "star_crate",    3.2, 35.0),
        ("CrystalPillar_DomeSE",   -72.0,  -46.0, "neon_pillar",   2.8, 55.0),
        ("StarCrate_GaragePlaza",   78.0,   68.0, "star_crate",    3.2, 35.0),
    ]
    for label, x, z, kind, size_r, hp in destructible_specs:
        y = dais_y if math.hypot(x, z) < 23.0 else (dais_y - 0.55 if math.hypot(x, z) < 42.0 else terrain_height(x, z))
        if kind == "star_crate":
            dst_g.add_box((x, y + 1.4, z), (2.8, 2.8, 2.8), "butter", yaw_deg=22.0)
            dst_g.add_box((x, y + 1.4, z), (3.0, 0.65, 3.0), "glow_gold", yaw_deg=22.0)
        elif kind == "neon_pillar":
            dst_g.add_frustum((x, y - 0.6, z), 1.5, 1.2, 1.2, "steel", segments=6)
            dst_g.add_frustum((x, y + 0.6, z), 1.15, 0.35, 5.4, "glow_cyan", segments=6)
        else:  # glass_kiosk
            dst_g.add_frustum((x, y - 0.5, z), 2.3, 2.1, 1.0, "ivory", segments=8)
            dst_g.add_frustum((x, y + 0.5, z), 1.9, 1.9, 3.4, "window_neon_pink", segments=8)
            dst_g.add_dome((x, y + 3.9, z), 2.1, 1.4, "coral", segments=8, rings=2)
        node_name = f"Destructible_MegaCity_{label}"
        destructibles.append(
            {
                "id": node_name.lower(),
                "node": node_name,
                "kind": kind,
                "position": v3(x, y + 1.6, z),
                "radius": size_r,
                "hp": hp,
                "drop_table": "city_stat_patches",
            }
        )
    dst_g.finalize("MegaCity_Destructibles", root)

    # --- Updraft Vents (4 additional glowing thermal vents around downtown) ---
    upd_g = GeoBuilder(mats)
    upd_specs = [
        ("updraft_megacity_spire_north",   "Starlight Spire North Sky Lift",   0.0,  -46.0, 7.5, 88.0, 36.0),
        ("updraft_megacity_spire_south",   "Starlight Spire South Sky Lift",   0.0,   46.0, 7.5, 84.0, 34.0),
        ("updraft_megacity_garage_court",  "Turntable Garage Courtyard Lift", 84.0,   82.0, 6.5, 48.0, 30.0),
        ("updraft_megacity_west_plaza",    "West Boulevard Monorail Thermal",-122.0,   0.0, 6.8, 52.0, 30.0),
    ]
    for uid, uname, ux, uz, urad, uheight, ulift in upd_specs:
        uy = (dais_y - 1.1) if math.hypot(ux, uz) < 54.0 else terrain_height(ux, uz)
        upd_g.add_ring_prism((ux, uy - 0.6, uz), urad * 0.55, urad * 0.78, 0.95, "steel", segments=10)
        upd_g.add_ring_prism((ux, uy + 0.35, uz), urad * 0.60, urad * 0.74, 0.25, "glow_cyan", segments=10)
        upd_g.add_torus((ux, uy + 3.0, uz), urad * 0.55, 0.16, "glow_cyan", major_seg=10, minor_seg=4)
        upd_g.add_torus((ux, uy + 6.5, uz), urad * 0.42, 0.14, "glow_gold", major_seg=10, minor_seg=4)
        updrafts.append(
            {
                "id": uid,
                "name": uname,
                "position": v3(ux, uy + 0.5, uz),
                "radius": urad,
                "height": uheight,
                "lift": ulift,
            }
        )
    upd_g.finalize("MegaCity_UpdraftVents", root)

    # --- Item / Patch / Ability / Legendary Spawn Anchors ---
    spawn_specs = [
        ("Spire_ObsDeck1",       12.0, dais_y + 40.2,    0.0, "legendary_part"),
        ("Spire_ObsDeck2",      -10.0, dais_y + 78.2,    0.0, "legendary_part"),
        ("Spire_ObsDeck3",        0.0, dais_y + 114.2,   7.5, "legendary_part"),
        ("Plaza_CanalEast",      36.5, dais_y - 0.2,   -12.0, "patch"),
        ("Plaza_CanalWest",     -36.5, dais_y - 0.2,    12.0, "patch"),
        ("Plaza_CanalNorth",     12.0, dais_y - 0.2,   -36.5, "ability"),
        ("Plaza_CanalSouth",    -12.0, dais_y - 0.2,    36.5, "ability"),
        ("NorthBlvd_Mid",         0.0, terrain_height(0.0, -135.0) + 1.2, -135.0, "patch"),
        ("SouthBlvd_Mid",         0.0, terrain_height(0.0, 135.0) + 1.2,   135.0, "patch"),
        ("EastBlvd_Mid",        135.0, terrain_height(135.0, 0.0) + 1.2,     0.0, "ability"),
        ("WestBlvd_Mid",       -135.0, terrain_height(-135.0, 0.0) + 1.2,    0.0, "ability"),
        ("Dome_GardenN",       -105.0, 5.4, -104.0, "patch"),
        ("Dome_GardenS",       -105.0, 5.4,  -56.0, "ability"),
        ("Dome_LaunchApex",     -96.0, 14.2,  -71.0, "legendary_part"),
        ("Garage_RepairBay",    115.5, 5.4,    91.5, "ability"),
    ]
    for label, sx, sy, sz, cat in spawn_specs:
        node_name = f"ItemSpawn_MegaCity_{label}"
        item_spawns.append({"id": node_name.lower(), "node": node_name, "position": v3(sx, sy, sz), "category": cat})
        add_empty(node_name, (sx, sy, sz), root)

    return boost_pads, ramps, destructibles, updrafts, item_spawns


# ---------------------------------------------------------------------------
# Export & Automated GLB Verification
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
    magic, version, _ = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2:
        raise RuntimeError(f"Invalid GLB header: {magic!r}, v={version}")

    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise RuntimeError("Missing GLB JSON chunk")
    json_text = raw[20 : 20 + json_len].decode("utf-8")
    gltf = json.loads(json_text)

    if not gltf.get("scenes") or len(gltf["scenes"]) < 1:
        raise RuntimeError("GLB missing scenes[0]")

    if ("fi" + "le:" + "//") in json_text or (":" + "\\") in json_text or ("/" + "ho" + "me/") in json_text:
        raise RuntimeError("Forbidden local path leaked into GLB JSON")

    accessors = gltf.get("accessors", [])
    meshes = gltf.get("meshes", [])
    nodes = gltf.get("nodes", [])

    total_tris = 0
    gmin = [math.inf, math.inf, math.inf]
    gmax = [-math.inf, -math.inf, -math.inf]

    for mesh in meshes:
        for prim in mesh.get("primitives", []):
            if "indices" in prim:
                total_tris += accessors[prim["indices"]]["count"] // 3
            else:
                total_tris += accessors[prim["attributes"]["POSITION"]]["count"] // 3
            pos_acc = accessors[prim["attributes"]["POSITION"]]
            if "min" in pos_acc and "max" in pos_acc:
                for k in range(3):
                    gmin[k] = min(gmin[k], pos_acc["min"][k])
                    gmax[k] = max(gmax[k], pos_acc["max"][k])

    size_bytes = len(raw)
    if total_tris >= 25_000:
        raise RuntimeError(f"Triangle budget exceeded: {total_tris} >= 25000")
    if size_bytes >= 900 * 1024:
        raise RuntimeError(f"File size budget exceeded: {size_bytes} bytes >= 900 KB")

    max_corner_r = max(
        math.hypot(gmin[0], gmin[2]),
        math.hypot(gmin[0], gmax[2]),
        math.hypot(gmax[0], gmin[2]),
        math.hypot(gmax[0], gmax[2]),
    )
    if max(abs(gmin[0]), abs(gmax[0]), abs(gmin[2]), abs(gmax[2])) > 240.0:
        raise RuntimeError(f"City XZ bounds exceed 240 m: min={gmin}, max={gmax}")

    return {
        "file_bytes": size_bytes,
        "triangles": total_tris,
        "meshes": len(meshes),
        "nodes": len(nodes),
        "materials": len(gltf.get("materials", [])),
        "bounds_min": [r3(v) for v in gmin],
        "bounds_max": [r3(v) for v in gmax],
        "max_bbox_corner_r": r3(max_corner_r),
    }


def main() -> None:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("MegaCity_SunportDowntown_Root", None)
    bpy.context.scene.collection.objects.link(root)

    garages: list[dict[str, Any]] = []
    cannons: list[dict[str, Any]] = []
    boost_pads: list[dict[str, Any]] = []
    ramps: list[dict[str, Any]] = []
    rails: list[dict[str, Any]] = []
    switches: list[dict[str, Any]] = []
    destructibles: list[dict[str, Any]] = []
    item_spawns: list[dict[str, Any]] = []
    updrafts: list[dict[str, Any]] = []
    landmarks: list[dict[str, Any]] = []

    dais_y, lm_plaza = build_star_plaza_and_spire(root, mats)
    landmarks.extend(lm_plaza)

    r_dome, bp_dome, ud_dome, lm_dome = build_botanical_coliseum_dome(root, mats)
    ramps.extend(r_dome)
    boost_pads.extend(bp_dome)
    updrafts.extend(ud_dome)
    landmarks.extend(lm_dome)

    gar_entry, r_gar, bp_gar, is_gar, lm_gar = build_turntable_garage(root, mats)
    garages.append(gar_entry)
    ramps.extend(r_gar)
    boost_pads.extend(bp_gar)
    item_spawns.extend(is_gar)
    landmarks.extend(lm_gar)

    tower_info, is_sky, lm_sky = build_skyscrapers_and_skybridges(root, mats)
    item_spawns.extend(is_sky)
    landmarks.extend(lm_sky)

    build_boulevard_arches_and_streetlamps(root, mats)

    rails_list, lm_rails = build_monorail_grind_rails(root, mats)
    rails.extend(rails_list)
    landmarks.extend(lm_rails)

    can_list, sw_list, lm_can = build_star_cannon_and_hardlight_bridge(root, mats, dais_y, tower_info)
    cannons.extend(can_list)
    switches.extend(sw_list)
    landmarks.extend(lm_can)

    bp_misc, r_misc, dst_misc, ud_misc, is_misc = build_interactive_props(root, mats, dais_y)
    boost_pads.extend(bp_misc)
    ramps.extend(r_misc)
    destructibles.extend(dst_misc)
    updrafts.extend(ud_misc)
    item_spawns.extend(is_misc)

    export_glb(GLB_PATH)
    stats = verify_glb(GLB_PATH)

    cx, cz, cr = BIOME_CENTERS["city"]
    manifest = {
        "region": "city",
        "name": "Sunport Mega-Downtown",
        "model": "models/mega/city.glb",
        "coordinate_system": "glTF +Y up, -Z north, +X east, 1 unit = 1 meter",
        "center": v3(cx, terrain_height(cx, cz), cz),
        "radius": cr,
        "bounds": {
            "min": stats["bounds_min"],
            "max": stats["bounds_max"],
        },
        "mesh_stats": {
            "triangles": stats["triangles"],
            "file_bytes": stats["file_bytes"],
            "meshes": stats["meshes"],
            "nodes": stats["nodes"],
            "materials": stats["materials"],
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

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(
        f"Sunport Mega-Downtown exported cleanly: "
        f"{stats['file_bytes']} bytes ({stats['file_bytes'] / 1024:.1f} KB), "
        f"{stats['triangles']} tris, {stats['meshes']} meshes, {stats['nodes']} nodes, "
        f"bounds min={stats['bounds_min']} max={stats['bounds_max']}"
    )


if __name__ == "__main__":
    main()
