"""Generate Whisperwood Ancient Forest for Starstride's 1,600 m Mega Island.

Run with Blender 5.2+:
    blender --background --python tools/mega_island/region_forest.py

Outputs:
    assets/models/mega/forest.glb
    tools/mega_island/forest.json

Coordinate convention (authoritative glTF +Y up, 1 unit = 1 meter):
    - X = East, Y = Up, Z = South (North = -Z)
    - All structures are planted directly onto mega_field.terrain_height(x, z)
      with zero circular ground pad.
    - Converted to Blender space via to_blender(x, y, z) = (x, -z, y) so
      glTF export with export_yup=True lands at exact world coordinates.
"""

from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Matrix, Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mega_field import (  # noqa: E402
    GARAGE_ANCHORS,
    coast_radius,
    river_distance,
    terrain_height,
)

REPO_ROOT = SCRIPT_DIR.parent.parent
GLB_OUTPUT = REPO_ROOT / "assets" / "models" / "mega" / "forest.glb"
MANIFEST_OUTPUT = SCRIPT_DIR / "forest.json"

# Region coordinates (glTF +Y up)
FOREST_CX = -420.0
FOREST_CZ = -340.0
FOREST_RADIUS = 260.0

# Authoritative Root-Vault Secret Garage anchor inside the 110 m World Tree
WORLD_TREE_X, WORLD_TREE_Z, _WORLD_TREE_BIOME = GARAGE_ANCHORS["forest_root_vault"]
WORLD_TREE_HEIGHT = 110.0

# Key landmarks
RUINS_X = -310.0
RUINS_Z = -215.0

VAULT_WALL_X = -339.0
VAULT_WALL_Z = -212.0

CANNON_RUINS_X = -295.0
CANNON_RUINS_Z = -196.0

CANNON_HIGHLAND_X = -292.0
CANNON_HIGHLAND_Z = -482.0

AQUEDUCT_START = (-394.0, -342.0)
AQUEDUCT_END = (-322.0, -267.0)
WATERFALL_POOL = (-312.0, -257.0)

BRIDGE_UPPER_CENTER = (-288.0, -240.0)
BRIDGE_UPPER_NE = (-271.0, -261.5)
BRIDGE_UPPER_SW = (-305.0, -218.5)

BRIDGE_LOWER_CENTER = (-222.0, -179.0)
BRIDGE_LOWER_NE = (-202.0, -197.5)
BRIDGE_LOWER_SW = (-242.0, -160.5)


# ---------------------------------------------------------------------------
# Coordinate & Curve Helpers
# ---------------------------------------------------------------------------


def to_blender(x: float, y: float, z: float) -> Vector:
    """Convert glTF world (X east, Y up, Z south) to Blender (X east, Y north, Z up)."""
    return Vector((x, -z, y))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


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
        v = 0.5 * (
            (2.0 * p1[i])
            + (-p0[i] + p2[i]) * t
            + (2.0 * p0[i] - 5.0 * p1[i] + 4.0 * p2[i] - p3[i]) * t2
            + (-p0[i] + 3.0 * p1[i] - 3.0 * p2[i] + p3[i]) * t3
        )
        out.append(v)
    return (out[0], out[1], out[2])


def sample_catmull_chain(
    points: list[tuple[float, float, float]], subdivisions: int = 4
) -> list[tuple[float, float, float]]:
    if len(points) < 2:
        return list(points)
    ext = [points[0]] + list(points) + [points[-1]]
    result: list[tuple[float, float, float]] = []
    for i in range(len(points) - 1):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        for s in range(subdivisions):
            t = s / float(subdivisions)
            result.append(catmull_rom_3d(p0, p1, p2, p3, t))
    result.append(points[-1])
    return result


def dist_to_segment_2d(
    px: float, pz: float, ax: float, az: float, bx: float, bz: float
) -> float:
    vx, vz = bx - ax, bz - az
    l2 = vx * vx + vz * vz
    if l2 < 1e-8:
        return math.hypot(px - ax, pz - az)
    t = clamp(((px - ax) * vx + (pz - az) * vz) / l2, 0.0, 1.0)
    return math.hypot(px - (ax + t * vx), pz - (az + t * vz))


def yaw_deg_between(ax: float, az: float, bx: float, bz: float) -> float:
    """Compute yaw in degrees where 0 faces +Z and 90 faces +X."""
    return round(math.degrees(math.atan2(bx - ax, bz - az)), 1)


# ---------------------------------------------------------------------------
# Scene & Material Setup
# ---------------------------------------------------------------------------


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if bpy.context.scene is None:
        bpy.data.scenes.new("Scene")


def make_material(
    name: str,
    base_color: tuple[float, float, float],
    roughness: float = 0.72,
    metallic: float = 0.0,
    emission: tuple[float, float, float] | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emission is not None and emission_strength > 0.0:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    if alpha < 0.999:
        bsdf.inputs["Alpha"].default_value = alpha
        mat.blend_method = "BLEND"
    return mat


def build_materials() -> dict[str, bpy.types.Material]:
    return {
        "bark_ancient": make_material("ForestBarkAncient", (0.31, 0.19, 0.11), roughness=0.86),
        "bark_warm": make_material("ForestBarkWarm", (0.38, 0.24, 0.14), roughness=0.84),
        "bark_pine": make_material("ForestBarkPine", (0.28, 0.17, 0.10), roughness=0.86),
        "timber": make_material("ForestTimber", (0.56, 0.35, 0.17), roughness=0.74),
        "timber_dark": make_material("ForestTimberDark", (0.34, 0.20, 0.10), roughness=0.78),
        "foliage_emerald": make_material("ForestEmerald", (0.12, 0.62, 0.22), roughness=0.66),
        "foliage_lime": make_material("ForestLime", (0.34, 0.78, 0.24), roughness=0.64),
        "foliage_pine": make_material("ForestPine", (0.08, 0.44, 0.20), roughness=0.70),
        "blossom_pink": make_material("ForestBlossomPink", (0.98, 0.52, 0.72), roughness=0.58),
        "blossom_pale": make_material("ForestBlossomPale", (1.00, 0.74, 0.85), roughness=0.56),
        "stone_mossy": make_material("ForestStoneMossy", (0.48, 0.50, 0.44), roughness=0.84),
        "stone_light": make_material("ForestStoneLight", (0.66, 0.64, 0.56), roughness=0.78),
        "stone_dark": make_material("ForestStoneDark", (0.32, 0.34, 0.32), roughness=0.86),
        "moss_bright": make_material("ForestMossBright", (0.22, 0.68, 0.25), roughness=0.74),
        "water_turquoise": make_material(
            "ForestWaterTurquoise",
            (0.08, 0.76, 0.84),
            roughness=0.14,
            emission=(0.06, 0.62, 0.74),
            emission_strength=0.45,
        ),
        "water_foam": make_material(
            "ForestWaterFoam",
            (0.84, 0.98, 1.00),
            roughness=0.25,
            emission=(0.68, 0.95, 1.00),
            emission_strength=0.65,
        ),
        "lantern_gold": make_material(
            "ForestLanternGold",
            (1.00, 0.84, 0.30),
            roughness=0.28,
            emission=(1.00, 0.74, 0.20),
            emission_strength=2.6,
        ),
        "rune_cyan": make_material(
            "ForestRuneCyan",
            (0.18, 0.94, 1.00),
            roughness=0.22,
            emission=(0.14, 0.88, 1.00),
            emission_strength=2.4,
        ),
        "gold_trim": make_material(
            "ForestGoldTrim",
            (0.95, 0.76, 0.24),
            roughness=0.32,
            metallic=0.78,
            emission=(0.88, 0.62, 0.14),
            emission_strength=0.35,
        ),
        "boost_pad": make_material(
            "ForestBoostGlow",
            (0.16, 0.96, 0.56),
            roughness=0.25,
            emission=(0.14, 0.94, 0.52),
            emission_strength=1.9,
        ),
        "vine_rail": make_material(
            "ForestVineRail",
            (0.24, 0.82, 0.34),
            roughness=0.42,
            emission=(0.18, 0.68, 0.26),
            emission_strength=0.55,
        ),
        "toadstool_red": make_material("ForestToadstoolRed", (0.94, 0.16, 0.18), roughness=0.44),
        "toadstool_gold": make_material("ForestToadstoolGold", (0.98, 0.58, 0.12), roughness=0.44),
        "toadstool_cream": make_material("ForestToadstoolCream", (0.96, 0.91, 0.78), roughness=0.68),
        "crack_glow": make_material(
            "ForestVaultCrackGlow",
            (1.00, 0.78, 0.22),
            roughness=0.20,
            emission=(1.00, 0.72, 0.14),
            emission_strength=2.8,
        ),
        "cannon_brass": make_material(
            "ForestCannonBrass",
            (0.86, 0.64, 0.22),
            roughness=0.34,
            metallic=0.82,
        ),
        "cannon_star": make_material(
            "ForestCannonStarGlow",
            (1.00, 0.92, 0.38),
            roughness=0.22,
            emission=(1.00, 0.86, 0.26),
            emission_strength=2.8,
        ),
    }


# ---------------------------------------------------------------------------
# Multi-Material BMesh Builder
# ---------------------------------------------------------------------------


class MeshBuilder:
    """Builds a single clean multi-material Blender mesh object in glTF world space."""

    def __init__(self, name: str, mats: dict[str, bpy.types.Material]) -> None:
        self.name = name
        self.mats = mats
        self.bm = bmesh.new()
        self.mat_order: list[str] = []
        self.mat_indices: dict[str, int] = {}

    def mat_idx(self, mat_key: str) -> int:
        idx = self.mat_indices.get(mat_key)
        if idx is None:
            idx = len(self.mat_order)
            self.mat_order.append(mat_key)
            self.mat_indices[mat_key] = idx
        return idx

    def _assign_mat(
        self, faces: list[bmesh.types.BMFace], mat_key: str, smooth: bool = False
    ) -> None:
        mi = self.mat_idx(mat_key)
        for f in faces:
            f.material_index = mi
            f.smooth = smooth

    def add_box(
        self,
        center: tuple[float, float, float],
        size: tuple[float, float, float],
        mat_key: str,
        yaw: float = 0.0,
        pitch: float = 0.0,
        roll: float = 0.0,
    ) -> None:
        """Add an oriented box in glTF coordinates (sx, sy-up, sz)."""
        sx, sy, sz = size
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        cy, syw = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        cr, sr = math.cos(roll), math.sin(roll)

        def xform(lx: float, ly: float, lz: float) -> Vector:
            # Roll (around Z), then pitch (around X), then yaw (around Y)
            x1 = lx * cr - ly * sr
            y1 = lx * sr + ly * cr
            z1 = lz
            y2 = y1 * cp - z1 * sp
            z2 = y1 * sp + z1 * cp
            x2 = x1
            x3 = x2 * cy + z2 * syw
            z3 = -x2 * syw + z2 * cy
            y3 = y2
            return to_blender(center[0] + x3, center[1] + y3, center[2] + z3)

        corners = [
            xform(-hx, -hy, -hz),
            xform(hx, -hy, -hz),
            xform(hx, -hy, hz),
            xform(-hx, -hy, hz),
            xform(-hx, hy, -hz),
            xform(hx, hy, -hz),
            xform(hx, hy, hz),
            xform(-hx, hy, hz),
        ]
        verts = [self.bm.verts.new(p) for p in corners]
        quads = [
            (0, 1, 2, 3),  # bottom
            (7, 6, 5, 4),  # top
            (0, 4, 5, 1),  # -z
            (2, 6, 7, 3),  # +z
            (1, 5, 6, 2),  # +x
            (3, 7, 4, 0),  # -x
        ]
        mi = self.mat_idx(mat_key)
        for q in quads:
            try:
                f = self.bm.faces.new([verts[i] for i in q])
                f.material_index = mi
            except ValueError:
                pass

    def add_cylinder(
        self,
        base: tuple[float, float, float],
        top: tuple[float, float, float],
        r_bottom: float,
        r_top: float,
        segments: int,
        mat_key: str,
        cap_bottom: bool = True,
        cap_top: bool = True,
    ) -> None:
        """Add a tapered cylinder/frustum between two glTF 3D points."""
        p0 = to_blender(*base)
        p1 = to_blender(*top)
        axis = p1 - p0
        length = axis.length
        if length < 1e-4:
            return
        z_dir = axis.normalized()
        up_ref = Vector((0.0, 0.0, 1.0)) if abs(z_dir.z) < 0.92 else Vector((1.0, 0.0, 0.0))
        x_dir = z_dir.cross(up_ref).normalized()
        y_dir = z_dir.cross(x_dir).normalized()

        ring0 = []
        ring1 = []
        for i in range(segments):
            a = 2.0 * math.pi * i / segments
            ca, sa = math.cos(a), math.sin(a)
            radial = x_dir * ca + y_dir * sa
            ring0.append(self.bm.verts.new(p0 + radial * r_bottom))
            ring1.append(self.bm.verts.new(p1 + radial * r_top))

        mi = self.mat_idx(mat_key)
        for i in range(segments):
            j = (i + 1) % segments
            try:
                f = self.bm.faces.new([ring0[i], ring0[j], ring1[j], ring1[i]])
                f.material_index = mi
                f.smooth = True
            except ValueError:
                pass

        if cap_bottom and r_bottom > 1e-4:
            try:
                f = self.bm.faces.new(list(reversed(ring0)))
                f.material_index = mi
                f.smooth = False
            except ValueError:
                pass
        if cap_top and r_top > 1e-4:
            try:
                f = self.bm.faces.new(ring1)
                f.material_index = mi
                f.smooth = False
            except ValueError:
                pass

    def add_cone(
        self,
        base: tuple[float, float, float],
        radius: float,
        height: float,
        segments: int,
        mat_key: str,
        cap_bottom: bool = True,
    ) -> None:
        """Add a vertical cone in glTF space (apex at +Y)."""
        bx, by, bz = base
        ring = []
        for i in range(segments):
            a = 2.0 * math.pi * i / segments
            ring.append(
                self.bm.verts.new(
                    to_blender(bx + math.cos(a) * radius, by, bz + math.sin(a) * radius)
                )
            )
        apex = self.bm.verts.new(to_blender(bx, by + height, bz))
        mi = self.mat_idx(mat_key)
        for i in range(segments):
            j = (i + 1) % segments
            try:
                f = self.bm.faces.new([ring[i], ring[j], apex])
                f.material_index = mi
                f.smooth = True
            except ValueError:
                pass
        if cap_bottom:
            try:
                f = self.bm.faces.new(list(reversed(ring)))
                f.material_index = mi
                f.smooth = False
            except ValueError:
                pass

    def add_puff(
        self,
        center: tuple[float, float, float],
        rx: float,
        ry: float,
        rz: float,
        mat_key: str,
        subdivisions: int = 1,
        jitter: float = 0.0,
        rng: random.Random | None = None,
    ) -> None:
        """Add an organic stylized storybook icosphere puff (low-poly, smooth-shaded)."""
        res = bmesh.ops.create_icosphere(
            self.bm, subdivisions=subdivisions, radius=1.0
        )
        verts = res["verts"]
        c_bl = to_blender(*center)
        for v in verts:
            # In Blender space: X=rx, Y=rz, Z=ry
            lx, ly, lz = v.co.x * rx, v.co.y * rz, v.co.z * ry
            if jitter > 0.0 and rng is not None:
                s = 1.0 + rng.uniform(-jitter, jitter)
                lx *= s
                ly *= s
                lz *= s
            v.co = Vector((c_bl.x + lx, c_bl.y + ly, c_bl.z + lz))
        faces = list({f for v in verts for f in v.link_faces})
        self._assign_mat(faces, mat_key, smooth=True)

    def add_tube(
        self,
        points: list[tuple[float, float, float]],
        radii: list[float] | float,
        segments: int,
        mat_key: str,
        cap_ends: bool = True,
    ) -> None:
        """Sweep a tubular cross-section along a 3D glTF polyline."""
        n = len(points)
        if n < 2:
            return
        if isinstance(radii, (int, float)):
            r_list = [float(radii)] * n
        else:
            r_list = list(radii)

        pts_bl = [to_blender(*p) for p in points]
        rings: list[list[bmesh.types.BMVert]] = []
        prev_up = Vector((0.0, 0.0, 1.0))

        for i in range(n):
            if i == 0:
                tangent = (pts_bl[1] - pts_bl[0]).normalized()
            elif i == n - 1:
                tangent = (pts_bl[-1] - pts_bl[-2]).normalized()
            else:
                tangent = (pts_bl[i + 1] - pts_bl[i - 1]).normalized()
            if tangent.length < 1e-6:
                tangent = Vector((1.0, 0.0, 0.0))

            # Parallel-transport-like stable frame
            side = tangent.cross(prev_up)
            if side.length < 1e-4:
                alt = Vector((1.0, 0.0, 0.0)) if abs(tangent.x) < 0.8 else Vector((0.0, 1.0, 0.0))
                side = tangent.cross(alt)
            side.normalize()
            up = side.cross(tangent).normalized()
            prev_up = up

            r = r_list[i]
            ring = []
            for s in range(segments):
                a = 2.0 * math.pi * s / segments
                offset = (side * math.cos(a) + up * math.sin(a)) * r
                ring.append(self.bm.verts.new(pts_bl[i] + offset))
            rings.append(ring)

        mi = self.mat_idx(mat_key)
        for i in range(n - 1):
            r0, r1 = rings[i], rings[i + 1]
            for s in range(segments):
                sn = (s + 1) % segments
                try:
                    f = self.bm.faces.new([r0[s], r0[sn], r1[sn], r1[s]])
                    f.material_index = mi
                    f.smooth = True
                except ValueError:
                    pass

        if cap_ends:
            try:
                f0 = self.bm.faces.new(list(reversed(rings[0])))
                f0.material_index = mi
            except ValueError:
                pass
            try:
                f1 = self.bm.faces.new(rings[-1])
                f1.material_index = mi
            except ValueError:
                pass

    def add_ring_torus(
        self,
        center: tuple[float, float, float],
        major_r: float,
        minor_r: float,
        major_seg: int,
        minor_seg: int,
        mat_key: str,
    ) -> None:
        """Add a horizontal torus ring in glTF space (around +Y axis)."""
        cx, cy, cz = center
        rings = []
        for i in range(major_seg):
            a = 2.0 * math.pi * i / major_seg
            ca, sa = math.cos(a), math.sin(a)
            ring = []
            for j in range(minor_seg):
                b = 2.0 * math.pi * j / minor_seg
                cb, sb = math.cos(b), math.sin(b)
                rr = major_r + minor_r * cb
                px = cx + rr * ca
                py = cy + minor_r * sb
                pz = cz + rr * sa
                ring.append(self.bm.verts.new(to_blender(px, py, pz)))
            rings.append(ring)

        mi = self.mat_idx(mat_key)
        for i in range(major_seg):
            inext = (i + 1) % major_seg
            for j in range(minor_seg):
                jnext = (j + 1) % minor_seg
                try:
                    f = self.bm.faces.new(
                        [rings[i][j], rings[inext][j], rings[inext][jnext], rings[i][jnext]]
                    )
                    f.material_index = mi
                    f.smooth = True
                except ValueError:
                    pass

    def add_hollow_cylinder(
        self,
        cx: float,
        cz: float,
        y_levels: list[tuple[float, float, float]],
        segments: int,
        outer_mat: str,
        inner_mat: str,
        flute_amp: float = 0.0,
        flute_freq: int = 6,
    ) -> None:
        """Build a hollow cylindrical shell (outer + inner walls + top/bottom rims).

        y_levels is a list of (y, outer_r, inner_r).
        """
        outer_rings: list[list[bmesh.types.BMVert]] = []
        inner_rings: list[list[bmesh.types.BMVert]] = []
        for y, ro, ri in y_levels:
            o_ring = []
            i_ring = []
            for s in range(segments):
                a = 2.0 * math.pi * s / segments
                flute = 1.0 + flute_amp * math.cos(flute_freq * a)
                r_out = ro * flute
                o_ring.append(
                    self.bm.verts.new(
                        to_blender(cx + math.cos(a) * r_out, y, cz + math.sin(a) * r_out)
                    )
                )
                i_ring.append(
                    self.bm.verts.new(
                        to_blender(cx + math.cos(a) * ri, y, cz + math.sin(a) * ri)
                    )
                )
            outer_rings.append(o_ring)
            inner_rings.append(i_ring)

        mo = self.mat_idx(outer_mat)
        mi = self.mat_idx(inner_mat)
        for k in range(len(y_levels) - 1):
            for s in range(segments):
                sn = (s + 1) % segments
                try:
                    fo = self.bm.faces.new(
                        [
                            outer_rings[k][s],
                            outer_rings[k][sn],
                            outer_rings[k + 1][sn],
                            outer_rings[k + 1][s],
                        ]
                    )
                    fo.material_index = mo
                    fo.smooth = True
                except ValueError:
                    pass
                try:
                    fi = self.bm.faces.new(
                        [
                            inner_rings[k][sn],
                            inner_rings[k][s],
                            inner_rings[k + 1][s],
                            inner_rings[k + 1][sn],
                        ]
                    )
                    fi.material_index = mi
                    fi.smooth = True
                except ValueError:
                    pass

        # Bottom & top rim rings
        for s in range(segments):
            sn = (s + 1) % segments
            try:
                fb = self.bm.faces.new(
                    [outer_rings[0][sn], outer_rings[0][s], inner_rings[0][s], inner_rings[0][sn]]
                )
                fb.material_index = mo
            except ValueError:
                pass
            try:
                ft = self.bm.faces.new(
                    [outer_rings[-1][s], outer_rings[-1][sn], inner_rings[-1][sn], inner_rings[-1][s]]
                )
                ft.material_index = mo
            except ValueError:
                pass

    def add_quad_ribbon(
        self,
        left_pts: list[tuple[float, float, float]],
        right_pts: list[tuple[float, float, float]],
        mat_key: str,
        thickness: float = 0.0,
        smooth: bool = True,
    ) -> None:
        """Create a ribbon surface (or thick slab if thickness > 0) along paired edge polylines."""
        n = min(len(left_pts), len(right_pts))
        if n < 2:
            return
        mi = self.mat_idx(mat_key)
        l_top = [self.bm.verts.new(to_blender(*p)) for p in left_pts[:n]]
        r_top = [self.bm.verts.new(to_blender(*p)) for p in right_pts[:n]]

        for i in range(n - 1):
            try:
                f = self.bm.faces.new([l_top[i], r_top[i], r_top[i + 1], l_top[i + 1]])
                f.material_index = mi
                f.smooth = smooth
            except ValueError:
                pass

        if thickness > 1e-4:
            l_bot = [
                self.bm.verts.new(to_blender(p[0], p[1] - thickness, p[2]))
                for p in left_pts[:n]
            ]
            r_bot = [
                self.bm.verts.new(to_blender(p[0], p[1] - thickness, p[2]))
                for p in right_pts[:n]
            ]
            for i in range(n - 1):
                for quad in (
                    [l_bot[i + 1], r_bot[i + 1], r_bot[i], l_bot[i]],
                    [l_bot[i], l_top[i], l_top[i + 1], l_bot[i + 1]],
                    [r_top[i], r_bot[i], r_bot[i + 1], r_top[i + 1]],
                ):
                    try:
                        f = self.bm.faces.new(quad)
                        f.material_index = mi
                    except ValueError:
                        pass
            for quad in (
                [l_bot[0], r_bot[0], r_top[0], l_top[0]],
                [l_top[-1], r_top[-1], r_bot[-1], l_bot[-1]],
            ):
                try:
                    f = self.bm.faces.new(quad)
                    f.material_index = mi
                except ValueError:
                    pass

    def finalize(self, recalc_normals: bool = True) -> bpy.types.Object:
        if recalc_normals and len(self.bm.faces) > 0:
            bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        mesh = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        for mat_key in self.mat_order:
            mesh.materials.append(self.mats[mat_key])
        obj = bpy.data.objects.new(self.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj


# ---------------------------------------------------------------------------
# 1. 110 m Colossal World Tree + Root-Vault Secret Garage + Spirit Chimney
# ---------------------------------------------------------------------------


def build_world_tree_and_garage(
    mats: dict[str, bpy.types.Material],
    rng: random.Random,
) -> dict[str, Any]:
    cx, cz = WORLD_TREE_X, WORLD_TREE_Z
    base_y = terrain_height(cx, cz)

    trunk_mb = MeshBuilder("MegaForest_WorldTree_Trunk", mats)
    canopy_mb = MeshBuilder("MegaForest_WorldTree_Canopy", mats)
    garage_mb = MeshBuilder("MegaForest_RootVault_Garage", mats)

    # --- A. 6 Monumental Arched Buttress Root Tunnels (22 m wide hover portals!) ---
    # Place buttresses at 30, 90, 150, 210, 270, 330 deg -> portals open at 0, 60 (SE), 120, 180, 240, 300 deg.
    buttress_angles_deg = [30.0, 90.0, 150.0, 210.0, 270.0, 330.0]
    portal_angles_deg = [0.0, 60.0, 120.0, 180.0, 240.0, 300.0]

    for b_deg in buttress_angles_deg:
        a = math.radians(b_deg)
        ca, sa = math.cos(a), math.sin(a)
        # Main sweeping arched buttress leg from upper trunk collar (r=13.5, y=+23)
        # arching high over r=22..32 to plant deeply into terrain at r=46
        pts: list[tuple[float, float, float]] = []
        rads: list[float] = []
        spec = [
            (13.0, base_y + 25.0, 4.6),
            (18.5, base_y + 20.5, 4.2),
            (25.5, base_y + 15.0, 3.8),
            (32.5, base_y + 9.2, 3.6),
            (39.0, terrain_height(cx + ca * 39.0, cz + sa * 39.0) + 2.8, 3.8),
            (46.0, terrain_height(cx + ca * 46.0, cz + sa * 46.0) - 4.5, 4.4),
        ]
        for rr, yy, rad in spec:
            pts.append((cx + ca * rr, yy, cz + sa * rr))
            rads.append(rad)
        trunk_mb.add_tube(pts, rads, segments=8, mat_key="bark_ancient", cap_ends=True)

        # Twin flaring surface roots anchoring each buttress out to r=54 m
        for side_sign in (-1.0, 1.0):
            sa_ang = a + side_sign * 0.20
            sca, ssa = math.cos(sa_ang), math.sin(sa_ang)
            r_pts = []
            r_rads = []
            for rr, y_off, rad in (
                (34.0, 4.2, 2.4),
                (42.0, 1.4, 2.0),
                (49.5, 0.2, 1.4),
                (55.0, -1.6, 0.9),
            ):
                px = cx + sca * rr
                pz = cz + ssa * rr
                r_pts.append((px, terrain_height(px, pz) + y_off, pz))
                r_rads.append(rad)
            trunk_mb.add_tube(r_pts, r_rads, segments=6, mat_key="bark_ancient", cap_ends=True)

    # Sculpted arched lintel ribs bridging adjacent buttress shoulders above the 22 m portals
    for p_deg in portal_angles_deg:
        a_mid = math.radians(p_deg)
        a0 = math.radians(p_deg - 28.0)
        a1 = math.radians(p_deg + 28.0)
        arch_pts = []
        arch_rads = []
        for s in range(7):
            t = s / 6.0
            ang = lerp(a0, a1, t)
            rr = lerp(24.0, 21.5, math.sin(t * math.pi))
            yy = base_y + 15.0 + 5.2 * math.sin(t * math.pi)
            arch_pts.append((cx + math.cos(ang) * rr, yy, cz + math.sin(ang) * rr))
            arch_rads.append(2.4 - 0.5 * math.sin(t * math.pi))
        trunk_mb.add_tube(arch_pts, arch_rads, segments=6, mat_key="bark_warm", cap_ends=True)

        # Hanging golden lantern suspended cleanly from each portal arch keystone
        lx = cx + math.cos(a_mid) * 21.5
        lz = cz + math.sin(a_mid) * 21.5
        ly_top = base_y + 19.6
        ly_bot = base_y + 15.6
        trunk_mb.add_cylinder((lx, ly_bot + 1.0, lz), (lx, ly_top, lz), 0.14, 0.14, 5, "vine_rail", False, False)
        trunk_mb.add_puff((lx, ly_bot, lz), 1.35, 1.75, 1.35, "lantern_gold", subdivisions=1)
        trunk_mb.add_cone((lx, ly_bot + 1.3, lz), 1.65, 1.0, 6, "timber_dark")

    # --- B. Hollow Fluted Trunk Column (y = base + 17..86 m) with Interior Spirit Shaft ---
    # Open hollow chimney radius = 8.2 m all the way up to the sky exit!
    y_levels = [
        (base_y + 16.5, 19.5, 10.5),
        (base_y + 26.0, 15.8, 8.6),
        (base_y + 42.0, 13.4, 8.2),
        (base_y + 60.0, 12.6, 8.2),
        (base_y + 76.0, 14.5, 8.6),
        (base_y + 88.0, 16.8, 9.2),
    ]
    trunk_mb.add_hollow_cylinder(
        cx,
        cz,
        y_levels,
        segments=18,
        outer_mat="bark_ancient",
        inner_mat="bark_warm",
        flute_amp=0.075,
        flute_freq=6,
    )

    # Glowing Spirit Updraft Guide Rings climbing inside the hollow trunk chimney
    for y_off, maj_r in ((14.0, 9.2), (32.0, 7.6), (52.0, 7.4), (72.0, 7.6), (92.0, 9.4)):
        trunk_mb.add_ring_torus(
            (cx, base_y + y_off, cz),
            major_r=maj_r,
            minor_r=0.45,
            major_seg=14,
            minor_seg=5,
            mat_key="rune_cyan",
        )

    # --- C. 6 Colossal Canopy Boughs + Multi-Tiered Emerald & Cherry-Blossom Canopy (up to 110 m!) ---
    for idx, b_deg in enumerate(buttress_angles_deg):
        a = math.radians(b_deg + 15.0)
        ca, sa = math.cos(a), math.sin(a)
        # Main sweeping lower-mid bough reaching r = 52 m
        b_pts = [
            (cx + ca * 12.0, base_y + 58.0, cz + sa * 12.0),
            (cx + ca * 26.0, base_y + 64.0, cz + sa * 26.0),
            (cx + ca * 40.0, base_y + 68.5, cz + sa * 40.0),
            (cx + ca * 52.0, base_y + 65.5, cz + sa * 52.0),
        ]
        trunk_mb.add_tube(b_pts, [3.6, 2.8, 2.0, 1.1], segments=6, mat_key="bark_warm", cap_ends=True)

        # Upper crown fork bough reaching r = 34 m at y = base + 88 m
        a_up = a + 0.48
        uca, usa = math.cos(a_up), math.sin(a_up)
        u_pts = [
            (cx + uca * 13.5, base_y + 78.0, cz + usa * 13.5),
            (cx + uca * 24.0, base_y + 86.0, cz + usa * 24.0),
            (cx + uca * 33.0, base_y + 92.0, cz + usa * 33.0),
        ]
        trunk_mb.add_tube(u_pts, [2.7, 2.0, 1.2], segments=6, mat_key="bark_warm", cap_ends=True)

        # Hanging golden canopy lanterns suspended under each outer bough (2 per bough = 12 canopy lanterns)
        for lr, ly_hang in ((33.0, base_y + 56.0), (47.0, base_y + 58.0)):
            lx = cx + ca * lr
            lz = cz + sa * lr
            trunk_mb.add_cylinder(
                (lx, ly_hang + 1.4, lz), (lx, ly_hang + 7.5, lz), 0.14, 0.14, 4, "vine_rail", False, False
            )
            trunk_mb.add_puff((lx, ly_hang, lz), 1.5, 2.0, 1.5, "lantern_gold", subdivisions=1)

    # Lower Canopy Tier (12 broad lush emerald & sunlit lime storybook puffs, y = base + 65..78)
    for i in range(12):
        a = math.radians(i * 30.0 + 12.0)
        rr = 44.0 if i % 2 == 0 else 33.0
        px = cx + math.cos(a) * rr
        pz = cz + math.sin(a) * rr
        py = base_y + (69.0 if i % 2 == 0 else 74.5) + rng.uniform(-1.8, 1.8)
        mat_k = "foliage_emerald" if i % 3 != 0 else "foliage_lime"
        canopy_mb.add_puff((px, py, pz), 17.5, 11.5, 17.5, mat_k, subdivisions=2, jitter=0.05, rng=rng)

    # Mid Blossom Tier (12 alternating vibrant emerald & cherry-blossom pink puffs, y = base + 80..94)
    for i in range(12):
        a = math.radians(i * 30.0 + 25.0)
        rr = 31.0 if i % 2 == 0 else 23.0
        px = cx + math.cos(a) * rr
        pz = cz + math.sin(a) * rr
        py = base_y + (83.0 if i % 2 == 0 else 89.5) + rng.uniform(-1.5, 1.5)
        if i % 2 == 0:
            mat_k = "blossom_pink" if (i // 2) % 2 == 0 else "blossom_pale"
        else:
            mat_k = "foliage_lime" if (i // 2) % 2 == 0 else "foliage_emerald"
        canopy_mb.add_puff((px, py, pz), 15.0, 10.2, 15.0, mat_k, subdivisions=2, jitter=0.05, rng=rng)

    # Crown Apex Wreath (8 crowning puffs at y = base + 98..110 m, keeping center open for the Spirit Updraft!)
    for i in range(8):
        a = math.radians(i * 45.0 + 10.0)
        rr = 17.0
        px = cx + math.cos(a) * rr
        pz = cz + math.sin(a) * rr
        py = base_y + 101.0 + (2.4 if i % 2 == 0 else 0.0)
        mat_k = "blossom_pink" if i % 2 == 0 else "foliage_lime"
        canopy_mb.add_puff((px, py, pz), 11.5, 8.6, 11.5, mat_k, subdivisions=2, jitter=0.04, rng=rng)

    # --- D. Interactive Root-Vault Secret Garage inside the glowing hollow trunk ---
    # Flush circular stone-and-timber garage deck skirted down into the hilltop (zero floating!)
    garage_mb.add_cylinder(
        (cx, base_y - 3.5, cz),
        (cx, base_y + 0.35, cz),
        r_bottom=18.5,
        r_top=17.5,
        segments=18,
        mat_key="stone_mossy",
    )
    # Recessed wooden turntable machine pad at exact GARAGE_ANCHORS["forest_root_vault"]
    garage_mb.add_cylinder(
        (cx, base_y + 0.35, cz),
        (cx, base_y + 0.72, cz),
        r_bottom=9.8,
        r_top=9.4,
        segments=18,
        mat_key="timber",
    )
    garage_mb.add_ring_torus(
        (cx, base_y + 0.78, cz),
        major_r=9.6,
        minor_r=0.38,
        major_seg=18,
        minor_seg=6,
        mat_key="gold_trim",
    )
    garage_mb.add_ring_torus(
        (cx, base_y + 0.80, cz),
        major_r=6.8,
        minor_r=0.26,
        major_seg=18,
        minor_seg=5,
        mat_key="rune_cyan",
    )
    # 6 warm lantern totem pedestals marking the inner Root-Vault garage ring
    for b_deg in buttress_angles_deg:
        a = math.radians(b_deg)
        tx = cx + math.cos(a) * 14.2
        tz = cz + math.sin(a) * 14.2
        garage_mb.add_cylinder((tx, base_y - 1.5, tz), (tx, base_y + 3.6, tz), 1.1, 0.85, 6, "timber_dark")
        garage_mb.add_puff((tx, base_y + 4.4, tz), 0.95, 1.1, 0.95, "lantern_gold", subdivisions=1)

    trunk_mb.finalize()
    canopy_mb.finalize()
    garage_mb.finalize()

    return {
        "base_y": base_y,
        "crown_y": base_y + WORLD_TREE_HEIGHT,
        "garage": {
            "id": "forest_root_vault",
            "name": "World Tree Root-Vault Secret Garage",
            "biome": "forest",
            "position": [round(cx, 2), round(base_y + 0.72, 2), round(cz, 2)],
            "turntable_radius": 9.4,
            "portal_count": 6,
            "portal_width_m": 22.0,
            "yaw_deg": 60.0,
        },
        "updraft": {
            "id": "Updraft_MegaForest_WorldTreeSpirit",
            "position": [round(cx, 2), round(base_y + 1.0, 2), round(cz, 2)],
            "radius": 8.0,
            "height": 108.0,
            "lift_velocity": 34.0,
            "description": "Spirit updraft shaft climbing straight through the 110 m hollow World Tree canopy.",
        },
        "landmark": {
            "id": "colossal_world_tree",
            "name": "Whisperwood Colossal World Tree",
            "position": [round(cx, 2), round(base_y, 2), round(cz, 2)],
            "radius": 52.0,
            "height": WORLD_TREE_HEIGHT,
            "description": (
                "110 m colossal ancient tree with 6 monumental 22 m wide buttress root tunnels, "
                "tiered emerald and cherry-blossom canopy, hanging golden lanterns, Root-Vault "
                "Secret Garage, and a central spirit updraft chimney."
            ),
        },
    }


# ---------------------------------------------------------------------------
# 2. Multi-Arch Mossy Stone Aqueduct, Cascading Waterfall & 2 Timber Bridges
# ---------------------------------------------------------------------------


def build_aqueduct_waterfall_and_bridges(
    mats: dict[str, bpy.types.Material],
    rng: random.Random,
) -> dict[str, Any]:
    aq_mb = MeshBuilder("MegaForest_Aqueduct", mats)
    wf_mb = MeshBuilder("MegaForest_Waterfall_And_River", mats)

    ax0, az0 = AQUEDUCT_START
    ax1, az1 = AQUEDUCT_END
    dx, dz = ax1 - ax0, az1 - az0
    aq_len = math.hypot(dx, dz)
    ux, uz = dx / aq_len, dz / aq_len
    px, pz = -uz, ux  # perpendicular left
    aq_yaw = math.atan2(dx, dz)

    y_deck_start = 37.8
    y_deck_end = 35.5
    num_arches = 5
    deck_w = 7.4

    # 6 sturdy tapered mossy stone piers anchored 5 m below terrain_height(x, z)
    pier_pts: list[tuple[float, float, float]] = []
    for i in range(num_arches + 1):
        t = i / float(num_arches)
        x = lerp(ax0, ax1, t)
        z = lerp(az0, az1, t)
        dy = lerp(y_deck_start, y_deck_end, t)
        ty = terrain_height(x, z)
        pier_pts.append((x, dy, z))
        foot_y = ty - 5.0
        pier_h = max(3.0, (dy - 1.4) - foot_y)
        mid_y = foot_y + pier_h * 0.5
        aq_mb.add_box((x, mid_y, z), (deck_w + 1.2, pier_h, 4.4), "stone_mossy", yaw=aq_yaw)
        # Flared mossy pier plinth near ground
        aq_mb.add_box((x, ty - 0.5, z), (deck_w + 2.6, 5.2, 5.8), "stone_dark", yaw=aq_yaw)
        # Moss cap ledge below springline
        aq_mb.add_box((x, dy - 1.6, z), (deck_w + 1.8, 0.9, 5.0), "moss_bright", yaw=aq_yaw)

    # Semicircular mossy stone arch spans between consecutive piers
    for i in range(num_arches):
        x0, y0, z0 = pier_pts[i]
        x1, y1, z1 = pier_pts[i + 1]
        span_len = math.hypot(x1 - x0, z1 - z0)
        arch_r = span_len * 0.36
        # Segmented arch ring (7 voussoir blocks)
        seg_count = 7
        for s in range(seg_count):
            u = (s + 0.5) / seg_count
            ang = math.pi * (1.0 - u)
            lx = lerp(x0, x1, u)
            lz = lerp(z0, z1, u)
            deck_here = lerp(y0, y1, u)
            arch_y = deck_here - 2.2 - arch_r * (1.0 - math.sin(ang))
            # Spandrel fill up to deck
            sp_h = max(1.6, deck_here - arch_y)
            aq_mb.add_box(
                (lx, arch_y + sp_h * 0.5, lz),
                (deck_w, sp_h, span_len / seg_count + 0.5),
                "stone_light" if s % 2 == 0 else "stone_mossy",
                yaw=aq_yaw,
            )

    # Top trough floor + twin parapet walls + mossy trim along full aqueduct
    mid_x = (ax0 + ax1) * 0.5
    mid_z = (az0 + az1) * 0.5
    mid_deck = (y_deck_start + y_deck_end) * 0.5
    slope_pitch = math.atan2(y_deck_start - y_deck_end, aq_len)

    aq_mb.add_box((mid_x, mid_deck - 0.4, mid_z), (deck_w + 0.6, 1.0, aq_len + 4.0), "stone_light", yaw=aq_yaw, pitch=slope_pitch)
    for side in (-1.0, 1.0):
        wx = mid_x + px * side * (deck_w * 0.46)
        wz = mid_z + pz * side * (deck_w * 0.46)
        aq_mb.add_box((wx, mid_deck + 1.1, wz), (1.1, 2.2, aq_len + 3.0), "stone_mossy", yaw=aq_yaw, pitch=slope_pitch)

    # Turquoise water channel ribbon rushing along top of aqueduct
    aq_l, aq_r = [], []
    for i in range(9):
        t = i / 8.0
        x = lerp(ax0, ax1 + ux * 2.5, t)
        z = lerp(az0, az1 + uz * 2.5, t)
        y = lerp(y_deck_start, y_deck_end, t) + 0.45
        aq_l.append((x + px * 2.4, y, z + pz * 2.4))
        aq_r.append((x - px * 2.4, y, z - pz * 2.4))
    wf_mb.add_quad_ribbon(aq_l, aq_r, "water_turquoise", thickness=0.35)

    # Sculpted stone spillway gargoyle lip at waterfall head
    aq_mb.add_box((ax1 + ux * 1.8, y_deck_end - 0.6, az1 + uz * 1.8), (8.6, 2.0, 4.5), "stone_dark", yaw=aq_yaw)

    # --- Cascading 35 m Turquoise Waterfall plunging off the bluff into the river ---
    pool_x, pool_z = WATERFALL_POOL
    pool_y = max(0.35, terrain_height(pool_x, pool_z) + 0.85)
    wf_l, wf_r = [], []
    foam_l, foam_r = [], []
    steps = 12
    for i in range(steps + 1):
        t = i / float(steps)
        # Parabolic plunge trajectory from spillway (ax1+2.5*ux, y_deck_end+0.4) to pool
        horiz_d = 12.5 * (t ** 0.78)
        cx_w = ax1 + ux * (2.5 + horiz_d)
        cz_w = az1 + uz * (2.5 + horiz_d)
        cy_w = lerp(y_deck_end + 0.4, pool_y - 0.5, t * t * 0.68 + t * 0.32)
        half_w = lerp(2.6, 6.2, t)
        wf_l.append((cx_w + px * half_w, cy_w, cz_w + pz * half_w))
        wf_r.append((cx_w - px * half_w, cy_w, cz_w - pz * half_w))
        fw = half_w * 0.42
        foam_l.append((cx_w + px * fw + ux * 0.45, cy_w + 0.25, cz_w + pz * fw + uz * 0.45))
        foam_r.append((cx_w - px * fw + ux * 0.45, cy_w + 0.25, cz_w - pz * fw + uz * 0.45))

    wf_mb.add_quad_ribbon(wf_l, wf_r, "water_turquoise", thickness=0.9)
    wf_mb.add_quad_ribbon(foam_l, foam_r, "water_foam", thickness=0.3)

    # Frothy plunge-pool mist puffs & turquoise splash ring at waterfall base
    wf_mb.add_cylinder((pool_x, pool_y - 1.2, pool_z), (pool_x, pool_y + 0.15, pool_z), 12.5, 11.8, 16, "water_turquoise")
    wf_mb.add_ring_torus((pool_x, pool_y + 0.35, pool_z), major_r=7.2, minor_r=1.1, major_seg=14, minor_seg=5, mat_key="water_foam")
    for k in range(7):
        ang = math.radians(k * 51.4)
        mx = pool_x + math.cos(ang) * rng.uniform(3.0, 6.5)
        mz = pool_z + math.sin(ang) * rng.uniform(3.0, 6.5)
        wf_mb.add_puff((mx, pool_y + rng.uniform(0.9, 2.8), mz), 2.8, 1.9, 2.8, "water_foam", subdivisions=1)

    # Mossy cliff boulders flanking the waterfall plunge pool
    for side in (-1.0, 1.0):
        for step_b, dist_f, rad_b in ((0, 5.5, 5.2), (1, 10.5, 4.4)):
            bx = ax1 + ux * dist_f + px * side * (7.8 + step_b * 2.2)
            bz = az1 + uz * dist_f + pz * side * (7.8 + step_b * 2.2)
            by = terrain_height(bx, bz)
            aq_mb.add_puff((bx, by + rad_b * 0.25, bz), rad_b, rad_b * 0.8, rad_b * 0.9, "stone_dark", subdivisions=1, jitter=0.12, rng=rng)
            aq_mb.add_puff((bx, by + rad_b * 0.72, bz), rad_b * 0.82, rad_b * 0.35, rad_b * 0.82, "moss_bright", subdivisions=1)

    # --- Winding Turquoise Woodland River Ribbon downstream through both bridges ---
    river_spine = [
        (-314.0, -259.0),
        (-298.0, -247.0),
        (-280.0, -234.0),
        (-262.0, -220.0),
        (-244.0, -203.0),
        (-224.0, -181.0),
        (-202.0, -158.0),
        (-182.0, -137.0),
    ]
    riv_l, riv_r = [], []
    for i, (rx, rz) in enumerate(river_spine):
        if i == 0:
            tx, tz = river_spine[1][0] - rx, river_spine[1][1] - rz
        elif i == len(river_spine) - 1:
            tx, tz = rx - river_spine[i - 1][0], rz - river_spine[i - 1][1]
        else:
            tx, tz = river_spine[i + 1][0] - river_spine[i - 1][0], river_spine[i + 1][1] - river_spine[i - 1][1]
        tl = max(math.hypot(tx, tz), 1e-4)
        rnx, rnz = -tz / tl, tx / tl
        # Sit gently inside the carved riverbed so it never hovers above banks
        ty_c = terrain_height(rx, rz)
        ty_l = terrain_height(rx + rnx * 14.0, rz + rnz * 14.0)
        ty_r = terrain_height(rx - rnx * 14.0, rz - rnz * 14.0)
        water_y = min(max(ty_c + 1.15, 0.35), min(ty_l, ty_r) - 0.15)
        hw = 12.0 if i > 0 else 10.5
        riv_l.append((rx + rnx * hw, water_y, rz + rnz * hw))
        riv_r.append((rx - rnx * hw, water_y, rz - rnz * hw))
    wf_mb.add_quad_ribbon(riv_l, riv_r, "water_turquoise", thickness=0.25)

    aq_mb.finalize()
    wf_mb.finalize()

    # --- 2 Curved Timber Lantern Bridges spanning the winding river ---
    def build_timber_bridge(
        obj_name: str,
        end_a: tuple[float, float],
        end_b: tuple[float, float],
        arch_lift: float,
        deck_width: float = 11.0,
    ) -> dict[str, Any]:
        b_mb = MeshBuilder(obj_name, mats)
        x0, z0 = end_a
        x1, z1 = end_b
        y0 = terrain_height(x0, z0) + 0.15
        y1 = terrain_height(x1, z1) + 0.15
        span = math.hypot(x1 - x0, z1 - z0)
        ux_b, uz_b = (x1 - x0) / span, (z1 - z0) / span
        px_b, pz_b = -uz_b, ux_b
        b_yaw = math.atan2(x1 - x0, z1 - z0)

        # Stone bridgehead abutments skirted deep into both banks
        for ex, ey, ez in ((x0, y0, z0), (x1, y1, z1)):
            b_mb.add_box((ex, ey - 2.4, ez), (deck_width + 2.4, 5.2, 5.2), "stone_mossy", yaw=b_yaw)

        # Arched timber deck ribbon
        segs = 10
        left_d, right_d = [], []
        rail_l, rail_r = [], []
        hw = deck_width * 0.5
        for s in range(segs + 1):
            t = s / float(segs)
            bx = lerp(x0, x1, t)
            bz = lerp(z0, z1, t)
            by = lerp(y0, y1, t) + arch_lift * math.sin(t * math.pi)
            left_d.append((bx + px_b * hw, by, bz + pz_b * hw))
            right_d.append((bx - px_b * hw, by, bz - pz_b * hw))
            rail_l.append((bx + px_b * (hw - 0.35), by + 1.55, bz + pz_b * (hw - 0.35)))
            rail_r.append((bx - px_b * (hw - 0.35), by + 1.55, bz - pz_b * (hw - 0.35)))

        b_mb.add_quad_ribbon(left_d, right_d, "timber", thickness=0.9)
        # Under-deck arched timber support beams
        for side in (-1.0, 1.0):
            beam_pts = [
                (
                    lerp(x0, x1, s / float(segs)) + px_b * side * (hw - 0.8),
                    lerp(y0, y1, s / float(segs)) + arch_lift * math.sin((s / float(segs)) * math.pi) - 1.1,
                    lerp(z0, z1, s / float(segs)) + pz_b * side * (hw - 0.8),
                )
                for s in range(segs + 1)
            ]
            b_mb.add_tube(beam_pts, 0.55, segments=6, mat_key="timber_dark", cap_ends=True)

        # Curved timber handrails + 6 glowing golden lantern posts (3 per side)
        b_mb.add_tube(rail_l, 0.24, segments=5, mat_key="timber_dark", cap_ends=True)
        b_mb.add_tube(rail_r, 0.24, segments=5, mat_key="timber_dark", cap_ends=True)

        for idx in (1, 5, 9):
            t = idx / float(segs)
            bx = lerp(x0, x1, t)
            bz = lerp(z0, z1, t)
            by = lerp(y0, y1, t) + arch_lift * math.sin(t * math.pi)
            for side in (-1.0, 1.0):
                px_p = bx + px_b * side * (hw - 0.35)
                pz_p = bz + pz_b * side * (hw - 0.35)
                b_mb.add_cylinder((px_p, by - 0.2, pz_p), (px_p, by + 3.4, pz_p), 0.30, 0.24, 6, "timber_dark")
                b_mb.add_puff((px_p, by + 3.8, pz_p), 0.62, 0.78, 0.62, "lantern_gold", subdivisions=1)
                b_mb.add_cone((px_p, by + 4.45, pz_p), 0.85, 0.55, 6, "timber_dark")

        b_mb.finalize()
        mid_y = (y0 + y1) * 0.5 + arch_lift
        return {
            "center": [round((x0 + x1) * 0.5, 2), round(mid_y, 2), round((z0 + z1) * 0.5, 2)],
            "yaw_deg": yaw_deg_between(x0, z0, x1, z1),
            "span_m": round(span, 1),
        }

    br1 = build_timber_bridge("MegaForest_Bridge_Upper", BRIDGE_UPPER_NE, BRIDGE_UPPER_SW, arch_lift=4.2)
    br2 = build_timber_bridge("MegaForest_Bridge_Lower", BRIDGE_LOWER_NE, BRIDGE_LOWER_SW, arch_lift=4.0)

    return {
        "bridge_upper": br1,
        "bridge_lower": br2,
        "waterfall_pool_y": pool_y,
    }


# ---------------------------------------------------------------------------
# 3. Ancient Sunlit Stone Ruins Amphitheater + Runic Switch + Breakable Vault + Cannons
# ---------------------------------------------------------------------------


def build_ruins_vault_and_cannons(
    mats: dict[str, bpy.types.Material],
    rng: random.Random,
) -> dict[str, Any]:
    rx, rz = RUINS_X, RUINS_Z
    ry = terrain_height(rx, rz)

    ruins_mb = MeshBuilder("MegaForest_Ruins_Amphitheater", mats)
    switch_mb = MeshBuilder("MegaForest_RunicSwitch", mats)
    vault_mb = MeshBuilder("MegaForest_SecretVaultWall", mats)

    # --- A. Central Sunlit Stone Amphitheater Floor Medallion (flush with terrain, skirted) ---
    ruins_mb.add_cylinder((rx, ry - 3.2, rz), (rx, ry + 0.25, rz), 16.5, 15.8, 20, "stone_light")
    ruins_mb.add_ring_torus((rx, ry + 0.30, rz), major_r=12.2, minor_r=0.25, major_seg=20, minor_seg=5, mat_key="rune_cyan")
    ruins_mb.add_ring_torus((rx, ry + 0.32, rz), major_r=6.8, minor_r=0.22, major_seg=18, minor_seg=5, mat_key="gold_trim")

    # 3-tier semicircular mossy stone amphitheater seating (spanning 60..270 deg -> S, SW, W, NW; open NE toward river/waterfall!)
    tier_angles_deg = [68 + i * 16.5 for i in range(13)]  # 68..266 deg
    for tier in range(3):
        r_mid = 17.5 + tier * 3.6
        t_height = 1.6 + tier * 1.65
        for idx in range(len(tier_angles_deg) - 1):
            a0 = math.radians(tier_angles_deg[idx])
            a1 = math.radians(tier_angles_deg[idx + 1])
            am = 0.5 * (a0 + a1)
            # Leave clear entry doorway on West (175..195 deg) leading straight to Secret Vault Wall!
            if 168.0 <= math.degrees(am) <= 198.0:
                continue
            bx = rx + math.cos(am) * r_mid
            bz = rz + math.sin(am) * r_mid
            ty = terrain_height(bx, bz)
            arc_len = r_mid * (a1 - a0) + 0.5
            top_y = ry + t_height
            bot_y = min(ry, ty) - 2.6
            h_seg = max(1.8, top_y - bot_y)
            ruins_mb.add_box(
                (bx, bot_y + h_seg * 0.5, bz),
                (3.4, h_seg, arc_len),
                "stone_mossy" if (tier + idx) % 2 == 0 else "stone_light",
                yaw=math.atan2(math.cos(am), math.sin(am)),
            )

    # 12 Ancient Weathered Stone Columns framing the amphitheater rim (8 tall w/ lintels, 4 broken)
    col_angles_deg = [70, 92, 114, 136, 158, 206, 228, 250, 272, 20, 42, 345]
    standing_tops: list[tuple[float, float, float] | None] = []
    for idx, c_deg in enumerate(col_angles_deg):
        a = math.radians(c_deg)
        rad = 26.5 if idx < 9 else 18.5
        cx_c = rx + math.cos(a) * rad
        cz_c = rz + math.sin(a) * rad
        cy_c = terrain_height(cx_c, cz_c)
        broken = idx in (2, 6, 9, 11)
        col_h = rng.uniform(4.2, 6.8) if broken else 11.8
        ruins_mb.add_box((cx_c, cy_c - 0.4, cz_c), (3.0, 2.4, 3.0), "stone_dark")
        ruins_mb.add_cylinder((cx_c, cy_c + 0.6, cz_c), (cx_c, cy_c + 0.6 + col_h, cz_c), 1.05, 0.92, 8, "stone_light")
        if not broken:
            ruins_mb.add_box((cx_c, cy_c + 0.8 + col_h, cz_c), (2.8, 0.9, 2.8), "stone_mossy")
            standing_tops.append((cx_c, cy_c + 1.3 + col_h, cz_c))
        else:
            standing_tops.append(None)

    # Architrave stone lintels spanning adjacent intact amphitheater columns
    for i in range(len(standing_tops) - 1):
        p0 = standing_tops[i]
        p1 = standing_tops[i + 1]
        if p0 is not None and p1 is not None and i != 4 and i < 8:
            mx = 0.5 * (p0[0] + p1[0])
            my = 0.5 * (p0[1] + p1[1]) + 0.5
            mz = 0.5 * (p0[2] + p1[2])
            dist = math.hypot(p1[0] - p0[0], p1[2] - p0[2])
            ruins_mb.add_box(
                (mx, my, mz),
                (2.2, 1.5, dist + 1.4),
                "stone_mossy",
                yaw=math.atan2(p1[0] - p0[0], p1[2] - p0[2]),
            )

    # --- B. Glowing Runic Switch at Center of Ruins Amphitheater ---
    switch_y = ry + 0.25
    switch_mb.add_cylinder((rx, switch_y - 0.5, rz), (rx, switch_y + 0.95, rz), 3.4, 2.8, 8, "stone_dark")
    switch_mb.add_cylinder((rx, switch_y + 0.95, rz), (rx, switch_y + 1.30, rz), 2.3, 2.1, 8, "rune_cyan")
    switch_mb.add_ring_torus((rx, switch_y + 1.35, rz), major_r=2.5, minor_r=0.22, major_seg=12, minor_seg=5, mat_key="gold_trim")
    # Floating crystal prism beacon hovering above the switch
    switch_mb.add_cone((rx, switch_y + 2.4, rz), 0.75, 1.4, 6, "rune_cyan", cap_bottom=False)
    switch_mb.add_cone((rx, switch_y + 2.4, rz), 0.75, -1.1, 6, "rune_cyan", cap_bottom=False)

    # --- C. Secret Mossy Stone Vault Chamber + Breakable Cracked-Moss Secret Vault Wall ---
    vx, vz = VAULT_WALL_X, VAULT_WALL_Z
    vy = terrain_height(vx, vz)
    # Recessed vaulted stone treasure chamber behind x = -339 (from x = -339 to -353)
    chamber_cx = vx - 7.0
    chamber_y = terrain_height(chamber_cx, vz)
    floor_y = min(vy, chamber_y)
    # Left/right mossy chamber walls, back wall, and arched mossy stone roof
    ruins_mb.add_box((chamber_cx, floor_y + 3.4, vz - 5.2), (14.5, 9.0, 2.0), "stone_mossy")
    ruins_mb.add_box((chamber_cx, floor_y + 3.4, vz + 5.2), (14.5, 9.0, 2.0), "stone_mossy")
    ruins_mb.add_box((vx - 13.8, floor_y + 3.6, vz), (2.2, 9.4, 12.0), "stone_dark")
    ruins_mb.add_box((chamber_cx, floor_y + 7.8, vz), (15.5, 2.2, 12.6), "stone_mossy")
    ruins_mb.add_box((chamber_cx, floor_y + 9.0, vz), (14.0, 1.2, 11.0), "moss_bright")
    # Vault portal stone frame flanking the breakable wall
    ruins_mb.add_box((vx + 0.6, vy + 3.6, vz - 4.9), (2.4, 9.2, 2.2), "stone_light")
    ruins_mb.add_box((vx + 0.6, vy + 3.6, vz + 4.9), (2.4, 9.2, 2.2), "stone_light")
    ruins_mb.add_box((vx + 0.6, vy + 7.6, vz), (2.8, 2.0, 12.2), "stone_light")
    # Vault interior floor slab
    ruins_mb.add_box((chamber_cx, floor_y - 0.8, vz), (14.0, 2.4, 10.0), "stone_light")

    # Breakable Cracked-Moss Secret Vault Wall (distinct named object!)
    # Interlocking cracked boulders + glowing golden treasure fissure veins
    vault_mb.add_box((vx, vy + 3.2, vz), (1.7, 6.8, 8.2), "stone_mossy")
    for dz_b, dy_b, sz_b, sy_b in (
        (-2.4, 1.5, 2.8, 2.4),
        (0.2, 1.4, 2.5, 2.2),
        (2.5, 1.6, 2.6, 2.5),
        (-1.8, 4.1, 3.0, 2.3),
        (1.6, 4.2, 3.1, 2.4),
        (0.0, 5.8, 4.2, 1.6),
    ):
        vault_mb.add_box((vx + 0.35, vy + dy_b, vz + dz_b), (1.4, sy_b, sz_b), "stone_dark")
    # Glowing golden fissure seams signaling breakability!
    vault_mb.add_box((vx + 0.85, vy + 3.2, vz - 0.6), (0.35, 5.4, 0.38), "crack_glow", roll=0.0, pitch=0.22)
    vault_mb.add_box((vx + 0.85, vy + 3.0, vz + 1.4), (0.35, 4.6, 0.34), "crack_glow", roll=0.0, pitch=-0.28)
    vault_mb.add_box((vx + 0.85, vy + 2.9, vz), (0.35, 0.38, 6.4), "crack_glow", roll=0.0, pitch=0.08)

    ruins_mb.finalize()
    switch_mb.finalize()
    vault_mb.finalize()

    # --- D. Forest Star Launch Cannons (Ruins -> Sky Citadel & Highland -> Glacier Ridge) ---
    def build_star_cannon(
        obj_name: str,
        cx_k: float,
        cz_k: float,
        target: tuple[float, float, float],
        elev_deg: float,
    ) -> dict[str, Any]:
        c_mb = MeshBuilder(obj_name, mats)
        cy_k = terrain_height(cx_k, cz_k)
        tx, ty, tz = target
        yaw = math.atan2(tx - cx_k, tz - cz_k)
        elev = math.radians(elev_deg)
        dir_x = math.sin(yaw) * math.cos(elev)
        dir_y = math.sin(elev)
        dir_z = math.cos(yaw) * math.cos(elev)

        # Ancient mossy octagonal launch bastion planted deeply into terrain
        c_mb.add_cylinder((cx_k, cy_k - 3.0, cz_k), (cx_k, cy_k + 1.8, cz_k), 6.2, 5.4, 8, "stone_mossy")
        c_mb.add_ring_torus((cx_k, cy_k + 1.85, cz_k), major_r=5.2, minor_r=0.32, major_seg=12, minor_seg=5, mat_key="gold_trim")
        # Twin carved stone trunnion cradle cheeks
        px_c, pz_c = math.cos(yaw), -math.sin(yaw)
        for side in (-1.0, 1.0):
            c_mb.add_box(
                (cx_k + px_c * side * 2.5, cy_k + 3.2, cz_k + pz_c * side * 2.5),
                (1.1, 3.2, 4.4),
                "stone_dark",
                yaw=yaw,
            )

        # Star Cannon barrel tilted along launch vector
        pivot = (cx_k, cy_k + 3.8, cz_k)
        breech = (pivot[0] - dir_x * 2.8, pivot[1] - dir_y * 2.8, pivot[2] - dir_z * 2.8)
        muzzle = (pivot[0] + dir_x * 6.8, pivot[1] + dir_y * 6.8, pivot[2] + dir_z * 6.8)
        c_mb.add_cylinder(breech, muzzle, r_bottom=2.1, r_top=2.55, segments=10, mat_key="cannon_brass")
        # Flared muzzle lip & glowing golden star ring inside bore
        muzzle_lip = (muzzle[0] + dir_x * 0.9, muzzle[1] + dir_y * 0.9, muzzle[2] + dir_z * 0.9)
        c_mb.add_cylinder(muzzle, muzzle_lip, r_bottom=2.85, r_top=2.75, segments=10, mat_key="gold_trim")
        c_mb.add_puff(
            (muzzle[0] + dir_x * 0.3, muzzle[1] + dir_y * 0.3, muzzle[2] + dir_z * 0.3),
            1.7,
            1.7,
            1.7,
            "cannon_star",
            subdivisions=1,
        )
        # Glowing breech orb
        c_mb.add_puff(breech, 2.0, 2.0, 2.0, "stone_dark", subdivisions=1)
        c_mb.add_puff(
            (breech[0] - dir_x * 1.4, breech[1] - dir_y * 1.4, breech[2] - dir_z * 1.4),
            0.95,
            0.95,
            0.95,
            "cannon_star",
            subdivisions=1,
        )

        c_mb.finalize()
        return {
            "position": [round(cx_k, 2), round(cy_k + 2.2, 2), round(cz_k, 2)],
            "muzzle": [round(muzzle[0], 2), round(muzzle[1], 2), round(muzzle[2], 2)],
            "target": [round(tx, 2), round(ty, 2), round(tz, 2)],
            "yaw_deg": round(math.degrees(yaw), 1),
            "pitch_deg": round(elev_deg, 1),
            "launch_speed": 96.0,
        }

    cannon_ruins = build_star_cannon(
        "MegaForest_StarCannon_RuinsSky",
        CANNON_RUINS_X,
        CANNON_RUINS_Z,
        target=(0.0, 175.0, -90.0),
        elev_deg=38.0,
    )
    cannon_highland = build_star_cannon(
        "MegaForest_StarCannon_GlacierRidge",
        CANNON_HIGHLAND_X,
        CANNON_HIGHLAND_Z,
        target=(0.0, 105.0, -540.0),
        elev_deg=32.0,
    )

    return {
        "ruins_y": ry,
        "switch": {
            "id": "Switch_MegaForest_RuinsRune",
            "name": "Ancient Ruins Runic Switch",
            "position": [round(rx, 2), round(switch_y + 1.3, 2), round(rz, 2)],
            "radius": 2.6,
            "effect": "activates_ruins_updraft_and_vault_beacon",
        },
        "destructible": {
            "id": "Destructible_MegaForest_SecretVaultWall",
            "name": "Cracked-Moss Secret Vault Wall",
            "position": [round(vx, 2), round(vy + 3.2, 2), round(vz, 2)],
            "size": [1.8, 6.8, 8.4],
            "hp": 60,
            "rewards": "3 rare jackpot boxes inside hidden ruins vault chamber",
        },
        "cannons": [
            {
                "id": "Cannon_MegaForest_RuinsSkyLaunch",
                "name": "Forest Ruins Sky-Citadel Star Cannon",
                "destination": "sky_citadel",
                **cannon_ruins,
            },
            {
                "id": "Cannon_MegaForest_GlacierLaunch",
                "name": "Whisperwood Highland Glacier Star Cannon",
                "destination": "glacier",
                **cannon_highland,
            },
        ],
        "vault_jackpots": [
            {
                "id": "Item_MegaForest_VaultJackpot_1",
                "position": [round(vx - 6.0, 2), round(floor_y + 1.0, 2), round(vz - 2.2, 2)],
                "category": "jackpot_box",
                "label": "Hidden Ruins Vault Jackpot Left",
            },
            {
                "id": "Item_MegaForest_VaultJackpot_2",
                "position": [round(vx - 8.5, 2), round(floor_y + 1.0, 2), round(vz, 2)],
                "category": "jackpot_box",
                "label": "Hidden Ruins Vault Jackpot Center",
            },
            {
                "id": "Item_MegaForest_VaultJackpot_3",
                "position": [round(vx - 6.0, 2), round(floor_y + 1.0, 2), round(vz + 2.2, 2)],
                "category": "jackpot_box",
                "label": "Hidden Ruins Vault Jackpot Right",
            },
        ],
    }


# ---------------------------------------------------------------------------
# 4. Two Sweeping Elevated Canopy Vine-Coaster Grind Rails + Log Ramps + Boost Pads
# ---------------------------------------------------------------------------


def build_rails_ramps_and_pads(
    mats: dict[str, bpy.types.Material],
) -> dict[str, Any]:
    # Rail 1: CanopyLoop sweeping high from SW Highland around World Tree canopy to NE Ridge
    rail1_ctrl = [
        (-535.0, 44.0, -255.0),
        (-522.0, 56.0, -305.0),
        (-506.0, 66.0, -358.0),
        (-486.0, 72.0, -412.0),
        (-438.0, 70.0, -448.0),
        (-382.0, 62.0, -458.0),
        (-328.0, 49.0, -452.0),
    ]
    # Rail 2: WaterfallGlide weaving from World Tree East boughs over Aqueduct & Waterfall to Ruins
    rail2_ctrl = [
        (-398.0, 52.0, -384.0),
        (-382.0, 51.0, -352.0),
        (-360.0, 46.5, -322.0),
        (-336.0, 38.0, -290.0),
        (-312.0, 27.0, -262.0),
        (-294.0, 18.0, -238.0),
        (-300.0, 11.0, -214.0),
    ]

    def build_vine_rail(obj_name: str, ctrl: list[tuple[float, float, float]]) -> list[list[float]]:
        r_mb = MeshBuilder(obj_name, mats)
        dense = sample_catmull_chain(ctrl, subdivisions=4)
        # Main glowing emerald vine grind tube
        r_mb.add_tube(dense, 0.72, segments=6, mat_key="vine_rail", cap_ends=True)
        # Lower bark spine ribbon underneath for solid silhouette
        under = [(p[0], p[1] - 0.65, p[2]) for p in dense]
        r_mb.add_tube(under, 0.45, segments=5, mat_key="bark_warm", cap_ends=True)

        # Periodic glowing golden blossom guide rings + sturdy tree-stilt support trunks
        for i in range(0, len(dense), 4):
            px_r, py_r, pz_r = dense[i]
            r_mb.add_puff((px_r, py_r - 0.1, pz_r), 1.15, 0.55, 1.15, "lantern_gold", subdivisions=1)
            ty = terrain_height(px_r, pz_r)
            # Only drop wooden support stilts where not directly over the deep river/waterfall chasm
            if river_distance(px_r, pz_r) > 16.0 and py_r - ty < 34.0:
                r_mb.add_cylinder(
                    (px_r, ty - 2.5, pz_r),
                    (px_r, py_r - 0.6, pz_r),
                    r_bottom=1.35,
                    r_top=0.85,
                    segments=6,
                    mat_key="bark_ancient",
                )
        r_mb.finalize()
        return [[round(p[0], 2), round(p[1], 2), round(p[2], 2)] for p in ctrl]

    rail1_pts = build_vine_rail("Rail_MegaForest_CanopyLoop", rail1_ctrl)
    rail2_pts = build_vine_rail("Rail_MegaForest_WaterfallGlide", rail2_ctrl)

    # --- 4 Mossy Log Launch Ramps ---
    ramp_specs = [
        ("Ramp_MegaForest_SWCanopyLog", -542.0, -238.0, 165.0, 9.0, 3.8, 15.0, 32.0),
        ("Ramp_MegaForest_EastBoughLog", -406.0, -402.0, 154.0, 9.0, 4.0, 15.0, 30.0),
        ("Ramp_MegaForest_WaterfallBankLog", -328.0, -242.0, 42.0, 8.5, 3.2, 13.5, 28.0),
        ("Ramp_MegaForest_RuinsSouthLog", -312.0, -182.0, -18.0, 9.0, 3.0, 14.0, 27.0),
    ]
    ramp_mb = MeshBuilder("MegaForest_LogRamps", mats)
    ramps_manifest = []
    for rid, rx_p, rz_p, yaw_d, rw, rh, rl, vel in ramp_specs:
        ry_p = terrain_height(rx_p, rz_p)
        yaw = math.radians(yaw_d)
        pitch = math.atan2(rh, rl)
        # Main inclined mossy log-plank ramp deck + underside earth-hugging support crib
        ramp_mb.add_box(
            (rx_p, ry_p + rh * 0.45, rz_p),
            (rw, 0.9, rl),
            "timber",
            yaw=yaw,
            pitch=-pitch,
        )
        # Flanking carved log rails along sides of ramp
        px_r, pz_r = math.cos(yaw), -math.sin(yaw)
        for side in (-1.0, 1.0):
            ramp_mb.add_box(
                (rx_p + px_r * side * (rw * 0.48), ry_p + rh * 0.48 + 0.35, rz_p + pz_r * side * (rw * 0.48)),
                (0.95, 1.15, rl + 0.4),
                "bark_warm",
                yaw=yaw,
                pitch=-pitch,
            )
        # Glowing chevron strip up the center of the log ramp
        ramp_mb.add_box(
            (rx_p, ry_p + rh * 0.50 + 0.42, rz_p),
            (2.2, 0.18, rl * 0.78),
            "lantern_gold",
            yaw=yaw,
            pitch=-pitch,
        )
        # Solid mossy base wedge anchoring into slope so ramp never floats
        ramp_mb.add_box(
            (rx_p + math.sin(yaw) * (rl * 0.28), ry_p + rh * 0.25 - 1.2, rz_p + math.cos(yaw) * (rl * 0.28)),
            (rw - 0.6, rh + 2.6, rl * 0.45),
            "stone_mossy",
            yaw=yaw,
        )
        ramps_manifest.append(
            {
                "id": rid,
                "position": [round(rx_p, 2), round(ry_p, 2), round(rz_p, 2)],
                "size": [rw, rh, rl],
                "yaw_deg": yaw_d,
                "launch_velocity": vel,
            }
        )
    ramp_mb.finalize()

    # --- 6 Forest Glow Boost Pads ---
    pad_specs = [
        ("BoostPad_MegaForest_WorldTreeSE", -414.0, -352.0, 120.0, 7.5, 10.5, 28.0),
        ("BoostPad_MegaForest_WorldTreeNW", -476.0, -388.0, -60.0, 7.5, 10.5, 28.0),
        ("BoostPad_MegaForest_UpperBridge", BRIDGE_UPPER_CENTER[0], BRIDGE_UPPER_CENTER[1], yaw_deg_between(*BRIDGE_UPPER_NE, *BRIDGE_UPPER_SW), 6.8, 9.5, 26.0),
        ("BoostPad_MegaForest_LowerBridge", BRIDGE_LOWER_CENTER[0], BRIDGE_LOWER_CENTER[1], yaw_deg_between(*BRIDGE_LOWER_NE, *BRIDGE_LOWER_SW), 6.8, 9.5, 26.0),
        ("BoostPad_MegaForest_RuinsEntry", -274.0, -195.0, -64.0, 7.2, 10.0, 26.0),
        ("BoostPad_MegaForest_GlacierPass", -345.0, -455.0, 62.0, 7.2, 10.0, 28.0),
    ]
    pad_mb = MeshBuilder("MegaForest_BoostPads", mats)
    pads_manifest = []
    for pid, bx, bz, yaw_d, bw, bl, impulse in pad_specs:
        # Bridge pads sit on top of the bridge crest; terrain pads sit flush on terrain_height
        if pid == "BoostPad_MegaForest_UpperBridge":
            by = 0.5 * (terrain_height(*BRIDGE_UPPER_NE) + terrain_height(*BRIDGE_UPPER_SW)) + 4.35
        elif pid == "BoostPad_MegaForest_LowerBridge":
            by = 0.5 * (terrain_height(*BRIDGE_LOWER_NE) + terrain_height(*BRIDGE_LOWER_SW)) + 4.15
        else:
            by = terrain_height(bx, bz) + 0.15
        yaw = math.radians(yaw_d)
        pad_mb.add_box((bx, by - 0.45, bz), (bw + 0.9, 1.1, bl + 0.9), "stone_dark", yaw=yaw)
        pad_mb.add_box((bx, by + 0.14, bz), (bw, 0.24, bl), "boost_pad", yaw=yaw)
        pad_mb.add_box((bx, by + 0.28, bz), (bw * 0.45, 0.12, bl * 0.65), "lantern_gold", yaw=yaw)
        pads_manifest.append(
            {
                "id": pid,
                "position": [round(bx, 2), round(by, 2), round(bz, 2)],
                "size": [bw, 0.3, bl],
                "yaw_deg": yaw_d,
                "impulse": impulse,
            }
        )
    pad_mb.finalize()

    return {
        "rails": [
            {"id": "Rail_MegaForest_CanopyLoop", "points": rail1_pts},
            {"id": "Rail_MegaForest_WaterfallGlide", "points": rail2_pts},
        ],
        "ramps": ramps_manifest,
        "boost_pads": pads_manifest,
    }


# ---------------------------------------------------------------------------
# 5. 90+ Storybook Emerald, Pine & Cherry-Blossom Trees + Boulders + Giant Toadstools
# ---------------------------------------------------------------------------


def is_clear_for_prop(x: float, z: float, min_corridor_r: float = 15.0) -> bool:
    """Keep wide sunlit forest corridors, ocean, river, World Tree, Aqueduct, Ruins & Bridges clean."""
    r = math.hypot(x, z)
    cr = coast_radius(math.atan2(z, x))
    if r > cr - 62.0:
        return False
    # Stay in Whisperwood quadrant
    if math.hypot(x - FOREST_CX, z - FOREST_CZ) > FOREST_RADIUS - 8.0:
        return False
    # Clear around Colossal World Tree + its 6 buttresses
    if math.hypot(x - WORLD_TREE_X, z - WORLD_TREE_Z) < 60.0:
        return False
    # Clear around Ruins Amphitheater, Secret Vault & Cannons
    if math.hypot(x - RUINS_X, z - RUINS_Z) < 38.0:
        return False
    if math.hypot(x - VAULT_WALL_X, z - VAULT_WALL_Z) < 22.0:
        return False
    if math.hypot(x - CANNON_RUINS_X, z - CANNON_RUINS_Z) < 16.0:
        return False
    if math.hypot(x - CANNON_HIGHLAND_X, z - CANNON_HIGHLAND_Z) < 18.0:
        return False
    # Clear around Aqueduct & Waterfall plunge pool
    if dist_to_segment_2d(x, z, *AQUEDUCT_START, *AQUEDUCT_END) < 20.0:
        return False
    if math.hypot(x - WATERFALL_POOL[0], z - WATERFALL_POOL[1]) < 24.0:
        return False
    # Clear around Bridges & lower carved river
    if math.hypot(x - BRIDGE_UPPER_CENTER[0], z - BRIDGE_UPPER_CENTER[1]) < 28.0:
        return False
    if math.hypot(x - BRIDGE_LOWER_CENTER[0], z - BRIDGE_LOWER_CENTER[1]) < 28.0:
        return False
    if river_distance(x, z) < 22.0 and terrain_height(x, z) < 28.0:
        return False

    # Wide sunlit racing corridors connecting major forest zones
    corridors = [
        ((WORLD_TREE_X, WORLD_TREE_Z), (RUINS_X, RUINS_Z)),
        ((WORLD_TREE_X, WORLD_TREE_Z), (-542.0, -238.0)),
        ((WORLD_TREE_X, WORLD_TREE_Z), (-292.0, -482.0)),
        ((RUINS_X, RUINS_Z), BRIDGE_UPPER_CENTER),
        ((RUINS_X, RUINS_Z), (-210.0, -165.0)),
        ((-542.0, -238.0), (-470.0, -140.0)),
    ]
    for a, b in corridors:
        if dist_to_segment_2d(x, z, a[0], a[1], b[0], b[1]) < min_corridor_r:
            return False
    return True


def build_trees_boulders_and_toadstools(
    mats: dict[str, bpy.types.Material],
    rng: random.Random,
) -> dict[str, Any]:
    trees_mb = MeshBuilder("MegaForest_StorybookTrees", mats)
    boulders_mb = MeshBuilder("MegaForest_MossyBoulders", mats)
    toad_mb = MeshBuilder("MegaForest_GiantToadstools", mats)

    # --- A. Generate 104 Dense Storybook Trees (Emerald Multi-Puff, Layered Pine, Pink Blossom) ---
    placed_trees: list[tuple[float, float, str]] = []

    # Curated hero cherry-blossom & emerald framing groves near Ruins, Bridges, and World Tree portals
    curated_blossoms = [
        (-372.0, -238.0),
        (-352.0, -174.0),
        (-268.0, -174.0),
        (-258.0, -284.0),
        (-395.0, -432.0),
        (-498.0, -435.0),
        (-516.0, -326.0),
        (-490.0, -282.0),
        (-334.0, -372.0),
        (-284.0, -322.0),
    ]
    for tx, tz in curated_blossoms:
        if is_clear_for_prop(tx, tz, min_corridor_r=11.0):
            placed_trees.append((tx, tz, "blossom"))

    # Organic Poisson-disc scatter across Whisperwood hills & glades
    target_total = 104
    attempts = 0
    while len(placed_trees) < target_total and attempts < 2400:
        attempts += 1
        ang = rng.uniform(0.0, 2.0 * math.pi)
        rad = math.sqrt(rng.uniform(0.06, 1.0)) * (FOREST_RADIUS - 12.0)
        tx = FOREST_CX + math.cos(ang) * rad
        tz = FOREST_CZ + math.sin(ang) * rad
        if not is_clear_for_prop(tx, tz, min_corridor_r=14.5):
            continue
        if any(math.hypot(tx - ox, tz - oz) < 17.5 for ox, oz, _ in placed_trees):
            continue

        # Species distribution biased organically by sub-zone
        if tz < -420.0 or terrain_height(tx, tz) > 35.0:
            roll = rng.random()
            species = "pine" if roll < 0.52 else ("emerald" if roll < 0.82 else "blossom")
        else:
            roll = rng.random()
            species = "emerald" if roll < 0.56 else ("pine" if roll < 0.78 else "blossom")
        placed_trees.append((tx, tz, species))

    species_counts = {"emerald": 0, "pine": 0, "blossom": 0}
    for tx, tz, species in placed_trees:
        species_counts[species] += 1
        ty = terrain_height(tx, tz)
        scale = rng.uniform(0.85, 1.48)

        if species == "emerald":
            trunk_h = 8.0 * scale
            r_b = 1.25 * scale
            r_t = 0.72 * scale
            trees_mb.add_cylinder((tx, ty - 2.2, tz), (tx, ty + trunk_h, tz), r_b, r_t, 5, "bark_warm", False, False)
            # 3 overlapping storybook multi-puff foliage lobes (subdivisions=1 -> crisp 20-tri puffs!)
            base_mat = "foliage_emerald" if rng.random() < 0.68 else "foliage_lime"
            accent_mat = "foliage_lime" if base_mat == "foliage_emerald" else "foliage_emerald"
            trees_mb.add_puff((tx, ty + trunk_h + 3.2 * scale, tz), 4.8 * scale, 3.6 * scale, 4.8 * scale, base_mat, subdivisions=1)
            a0 = rng.uniform(0.0, 2.0 * math.pi)
            for k in range(2):
                ak = a0 + k * 2.5 + rng.uniform(-0.3, 0.3)
                ox = tx + math.cos(ak) * 2.6 * scale
                oz = tz + math.sin(ak) * 2.6 * scale
                oy = ty + trunk_h + (1.6 + k * 1.4) * scale
                trees_mb.add_puff((ox, oy, oz), 3.4 * scale, 2.7 * scale, 3.4 * scale, accent_mat if k == 1 else base_mat, subdivisions=1)

        elif species == "pine":
            trunk_h = 6.5 * scale
            trees_mb.add_cylinder((tx, ty - 2.2, tz), (tx, ty + trunk_h, tz), 1.05 * scale, 0.55 * scale, 5, "bark_pine", False, False)
            # 3 stacked stylized pine cone tiers
            tiers = [
                (trunk_h * 0.58, 4.8 * scale, 6.4 * scale),
                (trunk_h * 0.58 + 3.6 * scale, 3.8 * scale, 5.8 * scale),
                (trunk_h * 0.58 + 7.0 * scale, 2.7 * scale, 5.2 * scale),
            ]
            for y_off, cr, ch in tiers:
                trees_mb.add_cone((tx, ty + y_off, tz), cr, ch, 6, "foliage_pine", cap_bottom=True)

        else:  # cherry blossom
            trunk_h = 7.4 * scale
            lean_x = rng.uniform(-1.1, 1.1) * scale
            lean_z = rng.uniform(-1.1, 1.1) * scale
            trees_mb.add_cylinder(
                (tx, ty - 2.2, tz),
                (tx + lean_x, ty + trunk_h, tz + lean_z),
                1.15 * scale,
                0.65 * scale,
                5,
                "bark_ancient",
                False,
                False,
            )
            cx_b, cz_b = tx + lean_x, tz + lean_z
            trees_mb.add_puff((cx_b, ty + trunk_h + 2.8 * scale, cz_b), 4.8 * scale, 3.2 * scale, 4.8 * scale, "blossom_pink", subdivisions=1)
            a0 = rng.uniform(0.0, 2.0 * math.pi)
            for k in range(2):
                ak = a0 + k * 2.7
                trees_mb.add_puff(
                    (cx_b + math.cos(ak) * 2.8 * scale, ty + trunk_h + (1.4 + k * 1.1) * scale, cz_b + math.sin(ak) * 2.8 * scale),
                    3.5 * scale,
                    2.4 * scale,
                    3.5 * scale,
                    "blossom_pale" if k == 0 else "blossom_pink",
                    subdivisions=1,
                )

    # --- B. 34 Mossy Boulders organically scattered along trails, cliff edges & glades ---
    boulder_count = 0
    b_attempts = 0
    while boulder_count < 34 and b_attempts < 800:
        b_attempts += 1
        ang = rng.uniform(0.0, 2.0 * math.pi)
        rad = math.sqrt(rng.uniform(0.08, 0.96)) * (FOREST_RADIUS - 18.0)
        bx = FOREST_CX + math.cos(ang) * rad
        bz = FOREST_CZ + math.sin(ang) * rad
        if not is_clear_for_prop(bx, bz, min_corridor_r=11.0):
            continue
        by = terrain_height(bx, bz)
        rx_b = rng.uniform(2.2, 5.0)
        ry_b = rx_b * rng.uniform(0.58, 0.85)
        rz_b = rx_b * rng.uniform(0.75, 1.15)
        boulders_mb.add_puff((bx, by + ry_b * 0.25, bz), rx_b, ry_b, rz_b, "stone_mossy", subdivisions=1, jitter=0.14, rng=rng)
        boulders_mb.add_puff((bx, by + ry_b * 0.82, bz), rx_b * 0.78, ry_b * 0.34, rz_b * 0.78, "moss_bright", subdivisions=1)
        boulder_count += 1

    # --- C. 18 Giant Spotted Toadstools (6 Oversized Springy Jump Pads + 12 Decorative Grove Toadstools!) ---
    # Hero bounce-pad toadstools placed at rewarding vertical shortcut spots:
    hero_toadstools = [
        ("ToadstoolPad_MegaForest_WaterfallBounce", -332.0, -258.0, 5.2, 4.4, "toadstool_red", 36.0),
        ("ToadstoolPad_MegaForest_WorldTreeSouth", -454.0, -304.0, 5.4, 4.6, "toadstool_red", 34.0),
        ("ToadstoolPad_MegaForest_WorldTreeNorth", -436.0, -432.0, 5.2, 4.5, "toadstool_gold", 34.0),
        ("ToadstoolPad_MegaForest_SWMushroomGlade", -524.0, -268.0, 5.6, 4.8, "toadstool_red", 36.0),
        ("ToadstoolPad_MegaForest_RuinsOverlook", -342.0, -184.0, 4.8, 4.0, "toadstool_gold", 32.0),
        ("ToadstoolPad_MegaForest_NEHighlandSpring", -324.0, -432.0, 5.0, 4.2, "toadstool_red", 34.0),
    ]

    deco_toadstools = [
        (-534.0, -280.0, 3.4, 3.2, "toadstool_red"),
        (-514.0, -278.0, 2.8, 2.6, "toadstool_gold"),
        (-516.0, -256.0, 3.2, 3.0, "toadstool_red"),
        (-468.0, -298.0, 3.0, 2.8, "toadstool_red"),
        (-444.0, -296.0, 2.6, 2.4, "toadstool_gold"),
        (-340.0, -264.0, 3.1, 2.8, "toadstool_red"),
        (-352.0, -190.0, 2.9, 2.7, "toadstool_red"),
        (-320.0, -424.0, 3.2, 3.0, "toadstool_gold"),
        (-424.0, -438.0, 3.0, 2.8, "toadstool_red"),
        (-495.0, -365.0, 3.4, 3.2, "toadstool_red"),
        (-378.0, -275.0, 2.8, 2.6, "toadstool_gold"),
        (-270.0, -214.0, 2.9, 2.6, "toadstool_red"),
    ]

    def add_spotted_toadstool(
        tx_m: float, tz_m: float, cap_r: float, stem_h: float, cap_mat: str
    ) -> float:
        ty_m = terrain_height(tx_m, tz_m)
        # Plump cream stalk skirted cleanly into ground
        toad_mb.add_cylinder(
            (tx_m, ty_m - 2.0, tz_m),
            (tx_m, ty_m + stem_h, tz_m),
            r_bottom=cap_r * 0.36,
            r_top=cap_r * 0.28,
            segments=7,
            mat_key="toadstool_cream",
        )
        # Underside gills ring
        toad_mb.add_cylinder(
            (tx_m, ty_m + stem_h - 0.3, tz_m),
            (tx_m, ty_m + stem_h + 0.35, tz_m),
            r_bottom=cap_r * 0.88,
            r_top=cap_r * 0.94,
            segments=8,
            mat_key="toadstool_cream",
        )
        # Bouncy rounded spotted toadstool cap
        cap_y = ty_m + stem_h + cap_r * 0.24
        toad_mb.add_puff((tx_m, cap_y, tz_m), cap_r, cap_r * 0.48, cap_r, cap_mat, subdivisions=1)
        # 5 cream storybook spots dotted across the top of the cap (crisp low-poly cones)
        toad_mb.add_cone((tx_m, cap_y + cap_r * 0.42, tz_m), cap_r * 0.24, cap_r * 0.14, 6, "toadstool_cream", cap_bottom=False)
        for s_i in range(4):
            sa = math.radians(s_i * 90.0 + 35.0)
            toad_mb.add_cone(
                (tx_m + math.cos(sa) * cap_r * 0.56, cap_y + cap_r * 0.24, tz_m + math.sin(sa) * cap_r * 0.56),
                cap_r * 0.22,
                cap_r * 0.14,
                6,
                "toadstool_cream",
                cap_bottom=False,
            )
        return ty_m + stem_h + cap_r * 0.72

    toadstool_jump_pads = []
    for tid, tx_m, tz_m, cap_r, stem_h, cap_mat, lift_v in hero_toadstools:
        top_y = add_spotted_toadstool(tx_m, tz_m, cap_r, stem_h, cap_mat)
        # Subtle glowing spring ring around hero jump-pad toadstool stems
        toad_mb.add_ring_torus(
            (tx_m, top_y - cap_r * 0.45, tz_m),
            major_r=cap_r * 1.02,
            minor_r=0.20,
            major_seg=10,
            minor_seg=4,
            mat_key="lantern_gold",
        )
        toadstool_jump_pads.append(
            {
                "id": tid,
                "position": [round(tx_m, 2), round(top_y, 2), round(tz_m, 2)],
                "radius": cap_r,
                "height": 18.0,
                "lift_velocity": lift_v,
                "kind": "toadstool_jump_pad",
            }
        )

    for tx_m, tz_m, cap_r, stem_h, cap_mat in deco_toadstools:
        add_spotted_toadstool(tx_m, tz_m, cap_r, stem_h, cap_mat)

    trees_mb.finalize()
    boulders_mb.finalize()
    toad_mb.finalize()

    return {
        "tree_count": len(placed_trees),
        "species_counts": species_counts,
        "boulder_count": boulder_count,
        "toadstool_count": len(hero_toadstools) + len(deco_toadstools),
        "toadstool_jump_pads": toadstool_jump_pads,
    }


# ---------------------------------------------------------------------------
# Assembly, Manifest & Export
# ---------------------------------------------------------------------------


def build_forest_region() -> dict[str, Any]:
    clear_scene()
    rng = random.Random(4242)
    mats = build_materials()

    wt_info = build_world_tree_and_garage(mats, rng)
    aq_info = build_aqueduct_waterfall_and_bridges(mats, rng)
    ruins_info = build_ruins_vault_and_cannons(mats, rng)
    rail_info = build_rails_ramps_and_pads(mats)
    flora_info = build_trees_boulders_and_toadstools(mats, rng)

    # Rich item spawn network across groves, aqueduct top, waterfall pool, ruins, bridges & World Tree portals
    item_spawns: list[dict[str, Any]] = list(ruins_info["vault_jackpots"])
    raw_spawns = [
        ("Item_MegaForest_WorldTree_NPortal", WORLD_TREE_X, WORLD_TREE_Z - 26.0, 1.1, "stat_box", "World Tree North Root Portal"),
        ("Item_MegaForest_WorldTree_SPortal", WORLD_TREE_X, WORLD_TREE_Z + 26.0, 1.1, "stat_box", "World Tree South Root Portal"),
        ("Item_MegaForest_WorldTree_EPortal", WORLD_TREE_X + 26.0, WORLD_TREE_Z, 1.1, "stat_box", "World Tree East Root Portal"),
        ("Item_MegaForest_WorldTree_WPortal", WORLD_TREE_X - 26.0, WORLD_TREE_Z, 1.1, "stat_box", "World Tree West Root Portal"),
        ("Item_MegaForest_AqueductTop_Mid", -358.0, -304.5, None, "rare_box", "Mossy Aqueduct Water Channel"),
        ("Item_MegaForest_WaterfallPool", WATERFALL_POOL[0] - 7.0, WATERFALL_POOL[1] + 5.0, 1.4, "stat_box", "Cascading Waterfall Plunge Pool"),
        ("Item_MegaForest_Ruins_North", RUINS_X + 5.0, RUINS_Z - 11.0, 1.0, "stat_box", "Ruins Amphitheater North"),
        ("Item_MegaForest_Ruins_South", RUINS_X - 6.0, RUINS_Z + 11.0, 1.0, "stat_box", "Ruins Amphitheater South"),
        ("Item_MegaForest_SWMushroomGlade_1", -526.0, -258.0, 1.0, "stat_box", "SW Giant Mushroom Glade"),
        ("Item_MegaForest_SWMushroomGlade_2", -518.0, -276.0, 1.0, "rare_box", "SW Toadstool Ring Stash"),
        ("Item_MegaForest_NEHighland_1", -306.0, -470.0, 1.0, "stat_box", "NE Highland Pine Overlook"),
        ("Item_MegaForest_NEHighland_2", -338.0, -440.0, 1.0, "stat_box", "NE Canopy Rail Landing"),
        ("Item_MegaForest_NWBlossomGrove", -498.0, -412.0, 1.0, "stat_box", "NW Cherry Blossom Grove"),
        ("Item_MegaForest_RiverBank_SE", -248.0, -182.0, 1.0, "stat_box", "Lower Lantern Bridge Bank"),
    ]
    for iid, ix, iz, y_off, cat, label in raw_spawns:
        iy = 37.6 if y_off is None else terrain_height(ix, iz) + y_off
        item_spawns.append(
            {
                "id": iid,
                "position": [round(ix, 2), round(iy, 2), round(iz, 2)],
                "category": cat,
                "label": label,
            }
        )

    updrafts = [wt_info["updraft"]] + flora_info["toadstool_jump_pads"]

    landmarks = [
        wt_info["landmark"],
        {
            "id": "mossy_stone_aqueduct",
            "name": "Whisperwood Multi-Arch Mossy Aqueduct & Waterfall",
            "position": [
                round(0.5 * (AQUEDUCT_START[0] + AQUEDUCT_END[0]), 2),
                36.6,
                round(0.5 * (AQUEDUCT_START[1] + AQUEDUCT_END[1]), 2),
            ],
            "radius": 58.0,
            "height": 36.0,
            "description": (
                "5-arch mossy stone aqueduct carrying turquoise water off the NW highland bluff "
                "into a 35 m cascading waterfall and woodland river plunge pool."
            ),
        },
        {
            "id": "timber_lantern_bridge_upper",
            "name": "Upper Timber Lantern Bridge",
            "position": aq_info["bridge_upper"]["center"],
            "radius": 24.0,
            "description": "Curved timber lantern bridge linking the Ruins Amphitheater across the turquoise river.",
        },
        {
            "id": "timber_lantern_bridge_lower",
            "name": "Lower Timber Lantern Bridge",
            "position": aq_info["bridge_lower"]["center"],
            "radius": 24.0,
            "description": "Curved timber lantern bridge welcoming gliders from City Downtown into Whisperwood.",
        },
        {
            "id": "sunlit_ruins_amphitheater",
            "name": "Ancient Sunlit Stone Ruins Amphitheater",
            "position": [round(RUINS_X, 2), round(ruins_info["ruins_y"], 2), round(RUINS_Z, 2)],
            "radius": 32.0,
            "description": (
                "Stepped mossy stone amphitheater with weathered columns, glowing central runic switch, "
                "breakable cracked-moss secret vault wall, and Sky-Citadel Star Launch Cannon."
            ),
        },
        {
            "id": "canopy_vine_coaster_rails",
            "name": "Canopy Vine-Coaster Grind Rails",
            "position": [-420.0, 58.0, -370.0],
            "radius": 140.0,
            "description": "Two sweeping elevated glowing vine-coaster grind rails weaving between forest boughs and over the waterfall.",
        },
    ]

    manifest = {
        "region_id": "forest",
        "name": "Whisperwood Ancient Forest",
        "quadrant": "NW",
        "model": "models/mega/forest.glb",
        "center": [FOREST_CX, 0.0, FOREST_CZ],
        "radius": FOREST_RADIUS,
        "stats": {
            "tree_count": flora_info["tree_count"],
            "tree_species": flora_info["species_counts"],
            "boulder_count": flora_info["boulder_count"],
            "toadstool_count": flora_info["toadstool_count"],
        },
        "garages": [wt_info["garage"]],
        "cannons": ruins_info["cannons"],
        "boost_pads": rail_info["boost_pads"],
        "ramps": rail_info["ramps"],
        "rails": rail_info["rails"],
        "switches": [ruins_info["switch"]],
        "destructibles": [ruins_info["destructible"]],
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
    manifest = build_forest_region()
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
        f"Whisperwood Ancient Forest exported: {glb_size} bytes ({glb_size / 1024:.1f} KB), "
        f"{total_tris} triangles, {len(bpy.data.objects)} objects, "
        f"{manifest['stats']['tree_count']} trees."
    )


if __name__ == "__main__":
    main()
