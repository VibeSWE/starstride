#!/usr/bin/env python3
"""Blender 5.2 generator for the Starstride Sunport City Downtown biome.

Run headless with Blender 5.2+:
    blender --background --python tools/biomes/biome_city.py

Outputs:
    assets/models/biomes/city_district.glb
    tools/biomes/city_district.json

Shared Grand Island Coordinate Contract:
    - glTF +Y up, -Z north, +Z south, +X east, -X west, 1 unit = 1 meter.
    - City Downtown center (0, 0), playable radius 85m, bounds inside [-90, 90].
    - Wide drivable boulevards radiating N/S/E/W to connect cleanly with
      Forest NW, Volcano NE, Western SW, and Harbor SE.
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
GLB_PATH = REPO_ROOT / "assets" / "models" / "biomes" / "city_district.glb"
MANIFEST_PATH = REPO_ROOT / "tools" / "biomes" / "city_district.json"


# ---------------------------------------------------------------------------
# Coordinate & Color Helpers (glTF +Y up <-> Blender +Z up)
# ---------------------------------------------------------------------------


def g2b(x: float, y: float, z: float) -> Vector:
    """Convert glTF world point (x, y_up, z) to Blender (x, -z, y_up)."""
    return Vector((x, -z, y))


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
    roughness: float = 0.55,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing for material {name}")
    bsdf.inputs["Base Color"].default_value = hex_rgba(hex_color)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs and coat_weight > 0.0:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if emission_hex is not None and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    return {
        # Ground, roads & plaza
        "asphalt": make_mat("City_Asphalt", "#465169", roughness=0.82),
        "road_stripe": make_mat("City_RoadStripe", "#F6F3EB", roughness=0.50),
        "sidewalk": make_mat("City_Sidewalk", "#DDD7C8", roughness=0.72),
        "curb_gold": make_mat("City_CurbGold", "#F2BA38", roughness=0.45),
        "plaza_cream": make_mat("City_PlazaCream", "#EFE7D5", roughness=0.60),
        "plaza_teal": make_mat("City_PlazaTeal", "#45C2C8", roughness=0.42),
        "grass_park": make_mat("City_GrassPark", "#48BA6E", roughness=0.80),
        "water": make_mat("City_FountainWater", "#2CD2EE", roughness=0.14, coat_weight=0.5),
        "water_foam": make_mat(
            "City_WaterFoam",
            "#CBF8FF",
            roughness=0.25,
            emission_hex="#9AF2FF",
            emission_strength=0.45,
        ),
        # Sky Spire & architectural palettes
        "ivory": make_mat("City_Ivory", "#F7F3EA", roughness=0.30, coat_weight=0.22),
        "cobalt": make_mat("City_Cobalt", "#2D6AE6", roughness=0.35, coat_weight=0.18),
        "cobalt_deep": make_mat("City_CobaltDeep", "#1F449C", roughness=0.42),
        "mint": make_mat("City_Mint", "#4FD4AA", roughness=0.40),
        "coral": make_mat("City_Coral", "#F27966", roughness=0.42),
        "lavender": make_mat("City_Lavender", "#807EE8", roughness=0.42),
        "butter": make_mat("City_Butter", "#F8CE48", roughness=0.40),
        "concrete": make_mat("City_Concrete", "#D5D2C9", roughness=0.72),
        "parking_deck": make_mat("City_ParkingDeck", "#68748A", roughness=0.78),
        "safety_orange": make_mat("City_SafetyOrange", "#FA7A28", roughness=0.42),
        "teal_trim": make_mat("City_TealTrim", "#2FAEB0", roughness=0.38),
        "steel": make_mat("City_Steel", "#C8D5E6", metallic=0.72, roughness=0.28),
        "gold_metal": make_mat("City_GoldMetal", "#F4BF36", metallic=0.82, roughness=0.24),
        "tree_trunk": make_mat("City_TreeTrunk", "#946240", roughness=0.85),
        "tree_leaf": make_mat("City_TreeLeaf", "#36C26B", roughness=0.68),
        # Emissive arcade trims & gameplay surfaces
        "glow_gold": make_mat(
            "City_GlowGold",
            "#FFE066",
            metallic=0.25,
            roughness=0.22,
            emission_hex="#FFD038",
            emission_strength=2.0,
        ),
        "glow_cyan": make_mat(
            "City_GlowCyan",
            "#5CF2FF",
            roughness=0.20,
            emission_hex="#2CEEFF",
            emission_strength=2.2,
        ),
        "glow_magenta": make_mat(
            "City_GlowMagenta",
            "#FF6AD8",
            roughness=0.22,
            emission_hex="#FF48C8",
            emission_strength=2.0,
        ),
        "glow_orange": make_mat(
            "City_GlowOrange",
            "#FFA238",
            roughness=0.22,
            emission_hex="#FF8418",
            emission_strength=2.1,
        ),
        "window_warm": make_mat(
            "City_WindowWarm",
            "#FFF0A8",
            roughness=0.18,
            emission_hex="#FFE17A",
            emission_strength=1.25,
        ),
        "window_cyan": make_mat(
            "City_WindowCyan",
            "#82F4FF",
            roughness=0.18,
            emission_hex="#4BE8FF",
            emission_strength=1.45,
        ),
    }


# ---------------------------------------------------------------------------
# BMesh Mesh Builder Helper (all inputs in glTF +Y up coordinates)
# ---------------------------------------------------------------------------


class GeoBuilder:
    """Accumulates clean low-poly geometry in a bmesh using glTF world coords."""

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

    def _assign_mat(self, faces: list[bmesh.types.BMFace], mat_name: str) -> None:
        idx = self._m(mat_name)
        for f in faces:
            f.material_index = idx

    def add_box(
        self,
        center: tuple[float, float, float],
        size: tuple[float, float, float],
        mat: str,
        yaw_deg: float = 0.0,
    ) -> None:
        """Add an oriented box centered at glTF `center` with glTF `size=(sx, sy, sz)`."""
        sx, sy, sz = size
        # In Blender local space: X=sx, Y=sz, Z=sy
        scale_m = Matrix.Diagonal((sx, sz, sy, 1.0))
        rot_m = Matrix.Rotation(math.radians(yaw_deg), 4, "Z")
        trans_m = Matrix.Translation(g2b(*center))
        xf = trans_m @ rot_m @ scale_m
        res = bmesh.ops.create_cube(self.bm, size=1.0, matrix=xf)
        verts = set(res["verts"])
        faces = [f for f in self.bm.faces if all(v in verts for v in f.verts)]
        self._assign_mat(faces, mat)

    def add_box_bounds(
        self,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        z0: float,
        z1: float,
        mat: str,
    ) -> None:
        self.add_box(
            ((x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5),
            (abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)),
            mat,
        )

    def add_frustum(
        self,
        center_bottom: tuple[float, float, float],
        r_bottom: float,
        r_top: float,
        height: float,
        mat: str,
        segments: int = 16,
        cap_ends: bool = True,
        yaw_deg: float = 0.0,
    ) -> None:
        """Add a vertical cylinder or cone frustum rising along +Y from center_bottom."""
        cx, cy, cz = center_bottom
        mid = g2b(cx, cy + height * 0.5, cz)
        rot_m = Matrix.Rotation(math.radians(yaw_deg), 4, "Z")
        xf = Matrix.Translation(mid) @ rot_m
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
        self._assign_mat(faces, mat)

    def add_ring_prism(
        self,
        center_bottom: tuple[float, float, float],
        r_inner: float,
        r_outer: float,
        height: float,
        mat: str,
        segments: int = 24,
        angle_start_deg: float = 0.0,
        angle_end_deg: float = 360.0,
        include_bottom: bool = False,
    ) -> None:
        """Add a flat annular ring (or arc) extruded vertically along +Y."""
        cx, y0, cz = center_bottom
        y1 = y0 + height
        full_circle = abs(angle_end_deg - angle_start_deg) >= 359.99
        count = segments if full_circle else segments + 1
        a0 = math.radians(angle_start_deg)
        a1 = math.radians(angle_end_deg)
        ring_bi, ring_bo, ring_ti, ring_to = [], [], [], []
        for i in range(count):
            t = i / segments
            ang = a0 + (a1 - a0) * t
            ca, sa = math.cos(ang), math.sin(ang)
            ring_bi.append(self.bm.verts.new(g2b(cx + r_inner * ca, y0, cz + r_inner * sa)))
            ring_bo.append(self.bm.verts.new(g2b(cx + r_outer * ca, y0, cz + r_outer * sa)))
            ring_ti.append(self.bm.verts.new(g2b(cx + r_inner * ca, y1, cz + r_inner * sa)))
            ring_to.append(self.bm.verts.new(g2b(cx + r_outer * ca, y1, cz + r_outer * sa)))

        mi = self._m(mat)
        step_count = segments
        for i in range(step_count):
            j = (i + 1) % segments if full_circle else i + 1
            quads = [
                (ring_ti[i], ring_to[i], ring_to[j], ring_ti[j]),  # top
                (ring_bo[i], ring_bo[j], ring_to[j], ring_to[i]),  # outer
                (ring_bi[j], ring_bi[i], ring_ti[i], ring_ti[j]),  # inner
            ]
            if include_bottom:
                quads.append((ring_bo[i], ring_bi[i], ring_bi[j], ring_bo[j]))
            for q in quads:
                try:
                    f = self.bm.faces.new(q)
                    f.material_index = mi
                except ValueError:
                    pass
        if not full_circle:
            for cap in [
                (ring_bi[0], ring_bo[0], ring_to[0], ring_ti[0]),
                (ring_bo[-1], ring_bi[-1], ring_ti[-1], ring_to[-1]),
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
        major_seg: int = 28,
        minor_seg: int = 8,
        tilt_x_deg: float = 0.0,
        tilt_z_deg: float = 0.0,
    ) -> None:
        """Add a horizontal torus in glTF XZ plane (optional subtle tilt)."""
        rot_m = (
            Matrix.Rotation(math.radians(tilt_x_deg), 4, "X")
            @ Matrix.Rotation(math.radians(tilt_z_deg), 4, "Y")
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

    def add_uv_sphere(
        self,
        center: tuple[float, float, float],
        radius: tuple[float, float, float],
        mat: str,
        u_seg: int = 10,
        v_seg: int = 6,
    ) -> None:
        rx, ry, rz = radius
        xf = Matrix.Translation(g2b(*center)) @ Matrix.Diagonal((rx, rz, ry, 1.0))
        res = bmesh.ops.create_uvsphere(
            self.bm, u_segments=u_seg, v_segments=v_seg, radius=1.0, matrix=xf
        )
        verts = set(res["verts"])
        faces = [f for f in self.bm.faces if all(v in verts for v in f.verts)]
        self._assign_mat(faces, mat)
        for f in faces:
            f.smooth = True

    def add_sloped_slab(
        self,
        p_start: tuple[float, float, float],
        p_end: tuple[float, float, float],
        width: float,
        thickness: float,
        mat: str,
    ) -> None:
        """Add a drivable ramp slab whose top surface connects p_start -> p_end."""
        sx, sy, sz = p_start
        ex, ey, ez = p_end
        dx, dz = ex - sx, ez - sz
        horiz = math.hypot(dx, dz)
        if horiz < 1e-5:
            return
        # Right perpendicular in XZ plane
        rx, rz = -dz / horiz * (width * 0.5), dx / horiz * (width * 0.5)
        pts = [
            # Top 4 corners (at y = sy/ey)
            (sx - rx, sy, sz - rz),
            (sx + rx, sy, sz + rz),
            (ex + rx, ey, ez + rz),
            (ex - rx, ey, ez - rz),
            # Bottom 4 corners
            (sx - rx, sy - thickness, sz - rz),
            (sx + rx, sy - thickness, sz + rz),
            (ex + rx, ey - thickness, ez + rz),
            (ex - rx, ey - thickness, ez - rz),
        ]
        vs = [self.bm.verts.new(g2b(*p)) for p in pts]
        mi = self._m(mat)
        for q in [
            (vs[0], vs[1], vs[2], vs[3]),  # top
            (vs[7], vs[6], vs[5], vs[4]),  # bottom
            (vs[0], vs[4], vs[5], vs[1]),  # start
            (vs[2], vs[6], vs[7], vs[3]),  # end
            (vs[1], vs[5], vs[6], vs[2]),  # right
            (vs[3], vs[7], vs[4], vs[0]),  # left
        ]:
            f = self.bm.faces.new(q)
            f.material_index = mi

    def add_wedge_ramp(
        self,
        center: tuple[float, float, float],
        size: tuple[float, float, float],
        yaw_deg: float,
        mat_body: str,
        mat_deck: str,
        mat_trim: str,
    ) -> None:
        """Add a Kirby Air Ride wedge launch ramp centered at `center`.

        At yaw_deg = 0, low lip is at +Z (South) and high launch lip is at -Z (North).
        """
        sx, sy, sz = size
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        yaw = math.radians(yaw_deg)
        cy, syaw = math.cos(yaw), math.sin(yaw)

        def to_world(lx: float, ly: float, lz: float) -> Vector:
            wx = center[0] + lx * cy + lz * syaw
            wy = center[1] + ly
            wz = center[2] - lx * syaw + lz * cy
            return g2b(wx, wy, wz)

        # 6 wedge vertices: low front at +hz, high back at -hz
        p = [
            to_world(-hx, -hy, hz),   # 0: front-left bottom
            to_world(hx, -hy, hz),    # 1: front-right bottom
            to_world(hx, -hy, -hz),   # 2: back-right bottom
            to_world(-hx, -hy, -hz),  # 3: back-left bottom
            to_world(-hx, hy, -hz),   # 4: back-left top
            to_world(hx, hy, -hz),    # 5: back-right top
        ]
        vs = [self.bm.verts.new(v) for v in p]
        m_body = self._m(mat_body)
        m_deck = self._m(mat_deck)
        for verts_seq, mat_i in [
            ((vs[0], vs[1], vs[5], vs[4]), m_deck),  # sloped launch deck
            ((vs[3], vs[2], vs[1], vs[0]), m_body),  # bottom
            ((vs[2], vs[3], vs[4], vs[5]), m_body),  # back wall
            ((vs[0], vs[4], vs[3]), m_body),         # left triangle
            ((vs[1], vs[2], vs[5]), m_body),         # right triangle
        ]:
            f = self.bm.faces.new(verts_seq)
            f.material_index = mat_i

        # Glowing side neon rails along the sloped edges
        for side in (-1.0, 1.0):
            x_off = side * (hx - 0.35)
            p0 = (
                center[0] + x_off * cy + hz * syaw,
                center[1] - hy + 0.14,
                center[2] - x_off * syaw + hz * cy,
            )
            p1 = (
                center[0] + x_off * cy - hz * syaw,
                center[1] + hy + 0.14,
                center[2] - x_off * syaw - hz * cy,
            )
            self.add_sloped_slab(p0, p1, 0.45, 0.18, mat_trim)

    def add_tube_path(
        self,
        points: list[tuple[float, float, float]],
        radius_x: float,
        radius_y: float,
        mat: str,
        closed: bool = False,
        profile_sides: int = 6,
    ) -> None:
        """Extrude an elliptical/hexagonal beam smoothly along glTF points."""
        n = len(points)
        if n < 2:
            return
        bpts = [g2b(*p) for p in points]
        rings: list[list[bmesh.types.BMVert]] = []
        up = Vector((0.0, 0.0, 1.0))  # Blender +Z is glTF +Y
        for i in range(n):
            if closed:
                prev_p = bpts[(i - 1) % n]
                next_p = bpts[(i + 1) % n]
            else:
                prev_p = bpts[max(0, i - 1)]
                next_p = bpts[min(n - 1, i + 1)]
            tang = next_p - prev_p
            if tang.length < 1e-6:
                tang = Vector((1.0, 0.0, 0.0))
            tang.normalize()
            side = tang.cross(up)
            if side.length < 1e-5:
                side = Vector((1.0, 0.0, 0.0))
            side.normalize()
            local_up = side.cross(tang).normalized()
            ring = []
            for j in range(profile_sides):
                ang = 2.0 * math.pi * j / profile_sides
                off = side * (math.cos(ang) * radius_x) + local_up * (math.sin(ang) * radius_y)
                ring.append(self.bm.verts.new(bpts[i] + off))
            rings.append(ring)

        mi = self._m(mat)
        seg_count = n if closed else n - 1
        for i in range(seg_count):
            r0 = rings[i]
            r1 = rings[(i + 1) % n]
            for j in range(profile_sides):
                jn = (j + 1) % profile_sides
                f = self.bm.faces.new((r0[j], r1[j], r1[jn], r0[jn]))
                f.material_index = mi
                f.smooth = True
        if not closed:
            for cap in (list(reversed(rings[0])), list(rings[-1])):
                try:
                    f = self.bm.faces.new(cap)
                    f.material_index = mi
                except ValueError:
                    pass

    def finalize(
        self,
        name: str,
        parent: bpy.types.Object | None = None,
        smooth: bool = False,
    ) -> bpy.types.Object:
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        mesh = bpy.data.meshes.new(name)
        self.bm.to_mesh(mesh)
        self.bm.free()

        for mname in self.mat_order:
            mesh.materials.append(self.mat_lib[mname])
        if smooth:
            mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        mesh.update()

        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        if parent is not None:
            obj.parent = parent
        return obj


def add_empty_anchor(
    name: str,
    pos_gltf: tuple[float, float, float],
    parent: bpy.types.Object,
) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = 1.0
    obj.location = g2b(*pos_gltf)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


# ---------------------------------------------------------------------------
# Spline Sampling for Smooth Elevated Monorail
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
    for k in range(3):
        v = 0.5 * (
            (2.0 * p1[k])
            + (-p0[k] + p2[k]) * t
            + (2.0 * p0[k] - 5.0 * p1[k] + 4.0 * p2[k] - p3[k]) * t2
            + (-p0[k] + 3.0 * p1[k] - 3.0 * p2[k] + p3[k]) * t3
        )
        res.append(v)
    return (res[0], res[1], res[2])


def sample_spline(
    pts: list[tuple[float, float, float]], subdivs: int = 4, closed: bool = False
) -> list[tuple[float, float, float]]:
    n = len(pts)
    out: list[tuple[float, float, float]] = []
    if closed:
        for i in range(n):
            p0 = pts[(i - 1) % n]
            p1 = pts[i]
            p2 = pts[(i + 1) % n]
            p3 = pts[(i + 2) % n]
            for s in range(subdivs):
                out.append(catmull_rom(p0, p1, p2, p3, s / subdivs))
    else:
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


def build_ground_and_boulevards(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Base city island disc (r=85m) + wide N/S/E/W boulevards + outer ring."""
    g = GeoBuilder(mats)

    # Main circular city foundation slab (y = -0.35 .. 0.0)
    g.add_frustum((0.0, -0.35, 0.0), 85.5, 85.0, 0.35, "sidewalk", segments=36)

    # Green pocket-park inlays in the 4 quadrants around the roads
    for sx in (-1.0, 1.0):
        for sz in (-1.0, 1.0):
            if sx > 0 and sz > 0:
                # SE has Parking Deck; place subtle park trim near outer corner
                g.add_box((18.0, 0.015, 65.0), (14.0, 0.03, 12.0), "grass_park")
            else:
                g.add_box((sx * 45.0, 0.015, sz * 45.0), (50.0, 0.03, 50.0), "grass_park")

    # Wide N/S and E/W drivable boulevards (width 16m, asphalt y = 0.025)
    g.add_box((0.0, 0.015, 0.0), (16.0, 0.03, 170.0), "asphalt")
    g.add_box((0.0, 0.015, 0.0), (170.0, 0.03, 16.0), "asphalt")

    # Outer perimeter ring boulevard connecting N/S/E/W cleanly (r = 71..82m)
    g.add_ring_prism((0.0, 0.0, 0.0), 71.0, 82.0, 0.03, "asphalt", segments=36)
    g.add_ring_prism((0.0, 0.0, 0.0), 82.0, 84.8, 0.05, "sidewalk", segments=36)

    # Boulevard sidewalk curbs along N/S and E/W (leaving plaza r<25 and outer r>71 clear)
    for sign in (-1.0, 1.0):
        for side in (-1.0, 1.0):
            # N/S curbs
            g.add_box((side * 8.6, 0.09, sign * 48.0), (1.2, 0.18, 44.0), "sidewalk")
            g.add_box((side * 8.05, 0.10, sign * 48.0), (0.25, 0.20, 44.0), "curb_gold")
            # E/W curbs
            g.add_box((sign * 48.0, 0.09, side * 8.6), (44.0, 0.18, 1.2), "sidewalk")
            g.add_box((sign * 48.0, 0.10, side * 8.05), (44.0, 0.20, 0.25), "curb_gold")

    # Crisp dashed center lane markings & crosswalk bars
    for d in (-78, -66, -54, -42, -30, 30, 42, 54, 66, 78):
        g.add_box((0.0, 0.035, float(d)), (0.45, 0.015, 4.6), "road_stripe")
        g.add_box((float(d), 0.035, 0.0), (4.6, 0.015, 0.45), "road_stripe")

    # Crosswalks where boulevards meet the Central Plaza ring (at ±25.5m)
    for sign in (-1.0, 1.0):
        for offset in (-5.4, -3.2, -1.0, 1.0, 3.2, 5.4):
            g.add_box((offset, 0.038, sign * 25.5), (1.1, 0.015, 3.2), "road_stripe")
            g.add_box((sign * 25.5, 0.038, offset), (3.2, 0.015, 1.1), "road_stripe")

    g.finalize("Collider_City_Ground_And_Boulevards", root)


def build_central_plaza_and_fountain(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Central Plaza circular promenade + glowing turquoise Fountain Terrace."""
    g = GeoBuilder(mats)

    # Outer plaza ring road & sunlit mosaic tiles (r = 14..25m, flush drivable y = 0.035)
    g.add_ring_prism((0.0, 0.0, 0.0), 14.0, 25.0, 0.035, "plaza_cream", segments=28)
    g.add_ring_prism((0.0, 0.035, 0.0), 23.6, 25.0, 0.015, "plaza_teal", segments=28)
    g.add_ring_prism((0.0, 0.035, 0.0), 14.0, 15.2, 0.02, "curb_gold", segments=28)

    # Radial sunburst paving spokes across the plaza ring
    for i in range(12):
        ang_deg = i * 30.0
        rad = math.radians(ang_deg)
        mx, mz = math.cos(rad) * 19.5, math.sin(rad) * 19.5
        g.add_box((mx, 0.042, mz), (8.2, 0.012, 0.65), "plaza_teal", yaw_deg=-ang_deg)

    # Fountain outer sculpted basin rim (r = 13.0..14.0, y = 0..0.72)
    g.add_ring_prism((0.0, 0.0, 0.0), 13.0, 14.0, 0.72, "ivory", segments=24)
    g.add_ring_prism((0.0, 0.72, 0.0), 12.9, 14.1, 0.10, "gold_metal", segments=24)

    # Sparkling turquoise fountain water surface (r = 9.0..13.1, y = 0.50)
    g.add_ring_prism((0.0, 0.05, 0.0), 8.9, 13.1, 0.48, "water", segments=24)
    g.add_ring_prism((0.0, 0.53, 0.0), 9.0, 9.6, 0.04, "water_foam", segments=24)

    # 4 cardinal stone promenade bridges crossing the fountain into the Sky Spire terrace
    for yaw_deg in (0.0, 90.0, 180.0, 270.0):
        rad = math.radians(yaw_deg)
        bx, bz = math.sin(rad) * 11.4, math.cos(rad) * 11.4
        g.add_box((bx, 0.42, bz), (3.8, 0.84, 5.2), "ivory", yaw_deg=yaw_deg)
        g.add_box((bx, 0.86, bz), (3.2, 0.06, 5.0), "plaza_teal", yaw_deg=yaw_deg)

    # 8 stylized arching water jet streams & foam droplets around the fountain
    for i in range(8):
        ang = math.radians(i * 45.0 + 22.5)
        ca, sa = math.cos(ang), math.sin(ang)
        jet_pts = [
            (ca * 12.4, 0.60, sa * 12.4),
            (ca * 11.6, 2.20, sa * 11.6),
            (ca * 10.4, 2.60, sa * 10.4),
            (ca * 9.5, 1.35, sa * 9.5),
        ]
        g.add_tube_path(jet_pts, 0.16, 0.16, "water_foam", closed=False, profile_sides=5)
        g.add_uv_sphere((ca * 12.4, 0.75, sa * 12.4), (0.35, 0.35, 0.35), "gold_metal", 6, 4)

    g.finalize("Collider_City_Central_Plaza_Fountain", root)


def build_sky_spire(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Gleaming tiered Sunport Sky Spire tower (0, 0), y = 0..46m with golden halo rings."""
    g = GeoBuilder(mats)

    # Stepped octagonal plinth base (y = 0 .. 4.6m)
    g.add_frustum((0.0, 0.0, 0.0), 9.2, 8.6, 1.4, "ivory", segments=16)
    g.add_frustum((0.0, 1.4, 0.0), 8.2, 7.2, 1.8, "cobalt", segments=16)
    g.add_frustum((0.0, 3.2, 0.0), 7.4, 6.4, 1.4, "ivory", segments=16)
    g.add_ring_prism((0.0, 4.5, 0.0), 6.2, 7.6, 0.35, "gold_metal", segments=16)

    # Tier 1: Lower gleaming tower shaft (y = 4.6 .. 17.5m)
    g.add_frustum((0.0, 4.6, 0.0), 6.0, 5.1, 12.9, "ivory", segments=16)
    # 8 cobalt architectural buttress ribs & glowing cyan vertical window flutes
    for i in range(8):
        ang_deg = i * 45.0
        rad = math.radians(ang_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        g.add_box((ca * 5.7, 11.0, sa * 5.7), (1.05, 12.4, 0.95), "cobalt", yaw_deg=-ang_deg)
        # Window flutes in between ribs
        ang2 = math.radians(ang_deg + 22.5)
        g.add_box(
            (math.cos(ang2) * 5.55, 11.0, math.sin(ang2) * 5.55),
            (0.42, 10.6, 0.95),
            "window_cyan",
            yaw_deg=-(ang_deg + 22.5),
        )

    # Tier 1 Observation Collar (y = 17.5 .. 19.6m)
    g.add_frustum((0.0, 17.5, 0.0), 5.3, 7.2, 1.1, "cobalt", segments=16)
    g.add_frustum((0.0, 18.6, 0.0), 7.2, 6.8, 1.0, "ivory", segments=16)
    g.add_ring_prism((0.0, 18.9, 0.0), 6.7, 7.35, 0.32, "glow_gold", segments=24)

    # Tier 2: Mid tapering shaft (y = 19.6 .. 30.8m)
    g.add_frustum((0.0, 19.6, 0.0), 4.9, 3.8, 11.2, "ivory", segments=16)
    g.add_frustum((0.0, 24.4, 0.0), 4.7, 4.5, 1.4, "plaza_teal", segments=16)
    for i in range(6):
        ang_deg = i * 60.0
        rad = math.radians(ang_deg)
        g.add_box(
            (math.cos(rad) * 4.4, 25.2, math.sin(rad) * 4.4),
            (0.65, 10.0, 0.75),
            "cobalt",
            yaw_deg=-ang_deg,
        )
        ang2 = math.radians(ang_deg + 30.0)
        g.add_box(
            (math.cos(ang2) * 4.35, 25.2, math.sin(ang2) * 4.35),
            (0.35, 8.8, 0.72),
            "window_warm",
            yaw_deg=-(ang_deg + 30.0),
        )

    # Tier 2 Sky Deck Crown (y = 30.8 .. 32.4m)
    g.add_frustum((0.0, 30.8, 0.0), 4.0, 5.4, 0.9, "cobalt", segments=16)
    g.add_frustum((0.0, 31.7, 0.0), 5.4, 4.8, 0.7, "gold_metal", segments=16)

    # Tier 3: Upper Glowing Lantern & Finial Spire (y = 32.4 .. 46.0m)
    g.add_frustum((0.0, 32.4, 0.0), 3.3, 2.5, 6.4, "window_cyan", segments=12)
    for i in range(4):
        ang_deg = i * 90.0
        rad = math.radians(ang_deg)
        g.add_box(
            (math.cos(rad) * 2.95, 35.6, math.sin(rad) * 2.95),
            (0.55, 6.6, 0.55),
            "ivory",
            yaw_deg=-ang_deg,
        )
    # Golden beacon dome + slender needle tip reaching exactly y = 46.0m
    g.add_uv_sphere((0.0, 39.2, 0.0), (2.5, 2.0, 2.5), "glow_gold", u_seg=14, v_seg=8)
    g.add_frustum((0.0, 40.6, 0.0), 0.75, 0.14, 4.9, "gold_metal", segments=10)
    g.add_uv_sphere((0.0, 45.65, 0.0), (0.38, 0.35, 0.38), "glow_gold", u_seg=10, v_seg=6)

    # 3 Iconic Glowing Golden Halo Rings orbiting the Sky Spire!
    g.add_torus((0.0, 18.8, 0.0), 9.4, 0.42, "glow_gold", 24, 6, tilt_x_deg=7.0, tilt_z_deg=-4.0)
    g.add_torus((0.0, 31.2, 0.0), 7.2, 0.36, "glow_gold", 22, 6, tilt_x_deg=-8.0, tilt_z_deg=6.0)
    g.add_torus((0.0, 40.2, 0.0), 4.6, 0.28, "glow_gold", 20, 6, tilt_x_deg=5.0, tilt_z_deg=5.0)

    g.finalize("Collider_City_SkySpire", root)


def build_parking_deck(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """2-story open Parking Deck in X:[26..64], Z:[18..52], upper deck at y=7.0m."""
    g = GeoBuilder(mats)

    # Ground deck slab (y = 0.0..0.08)
    g.add_box_bounds(26.0, 64.0, 0.0, 0.08, 18.0, 52.0, "parking_deck")
    # Ground floor painted bay stripes
    for x in (34.0, 42.0, 50.0, 58.0):
        g.add_box((x, 0.095, 25.0), (0.3, 0.02, 8.0), "road_stripe")

    # Upper deck slab at y = 7.0m (thickness 0.55m -> y = 6.45 .. 7.00)
    # Main open-air deck covering Z:[18..41.2], leaving Z:[41.2..51.2], X:[26..53] open for ramp!
    g.add_box_bounds(26.0, 64.0, 6.45, 7.00, 18.0, 41.2, "parking_deck")
    # SE turnaround apron at top of ramp (X:[53..64], Z:[41.2..52.0])
    g.add_box_bounds(53.0, 64.0, 6.45, 7.00, 41.2, 52.0, "parking_deck")
    # Outer architectural cream fascia band wrapping upper deck edge
    g.add_box_bounds(25.8, 64.2, 6.30, 7.05, 17.8, 18.3, "ivory")
    g.add_box_bounds(63.7, 64.2, 6.30, 7.05, 18.0, 52.2, "ivory")
    g.add_box_bounds(25.8, 26.3, 6.30, 7.05, 18.0, 41.2, "ivory")
    g.add_box_bounds(53.0, 64.2, 6.30, 7.05, 51.7, 52.2, "ivory")

    # Smooth Drivable Ramp from Ground (X=27.5, y=0.05) -> Upper Deck (X=53.0, y=7.00)
    # Centered at Z = 46.4, width 9.4m (Z in [41.7..51.1])
    g.add_sloped_slab((27.5, 0.05, 46.4), (53.0, 7.00, 46.4), 9.4, 0.30, "parking_deck")
    # Glowing orange chevron center strip & protective side curbs on the ramp
    g.add_sloped_slab((28.0, 0.10, 46.4), (52.5, 7.05, 46.4), 1.2, 0.08, "glow_orange")
    g.add_sloped_slab((27.5, 0.55, 41.6), (53.0, 7.50, 41.6), 0.45, 0.55, "safety_orange")
    g.add_sloped_slab((27.5, 0.55, 51.2), (53.0, 7.50, 51.2), 0.45, 0.55, "safety_orange")
    # Ramp underside support piers (solid arcade look without blocking West entry)
    for rx, ry in ((38.0, 2.85), (46.0, 5.05)):
        g.add_box((rx, ry * 0.5, 42.0), (1.1, ry, 0.9), "concrete")
        g.add_box((rx, ry * 0.5, 50.8), (1.1, ry, 0.9), "concrete")

    # Structural perimeter & interior columns supporting upper deck (with safety orange collars)
    col_positions = [
        (27.2, 19.2), (38.0, 19.2), (50.0, 19.2), (62.8, 19.2),
        (27.2, 30.0), (45.0, 30.0), (62.8, 30.0),
        (27.2, 40.0), (54.0, 40.0), (62.8, 40.0),
        (54.0, 50.8), (62.8, 50.8),
    ]
    for cx, cz in col_positions:
        g.add_box((cx, 3.25, cz), (1.3, 6.45, 1.3), "concrete")
        g.add_box((cx, 1.4, cz), (1.42, 0.65, 1.42), "safety_orange")

    # Upper Deck Parapet Walls (y = 7.0 .. 8.1m) with openings for:
    # - East Highway Overpass exit at North wall X:[39..49], Z=18
    # - West rooftop launch ramp at West wall Z:[27..35], X=26
    g.add_box_bounds(26.0, 38.8, 7.0, 8.05, 18.0, 18.6, "teal_trim")
    g.add_box_bounds(49.2, 64.0, 7.0, 8.05, 18.0, 18.6, "teal_trim")
    g.add_box_bounds(63.4, 64.0, 7.0, 8.15, 18.0, 52.0, "teal_trim")
    g.add_box_bounds(53.0, 64.0, 7.0, 8.05, 51.4, 52.0, "teal_trim")
    g.add_box_bounds(26.0, 26.6, 7.0, 8.05, 18.0, 26.8, "teal_trim")
    g.add_box_bounds(26.0, 26.6, 7.0, 8.05, 35.2, 41.2, "teal_trim")
    g.add_box_bounds(26.0, 53.0, 7.0, 7.85, 40.8, 41.3, "safety_orange")

    # Iconic "P" Parking Sign Tower at NW corner (27.5, y=8..13.5, 19.5)
    g.add_box((27.5, 10.2, 19.5), (0.8, 5.2, 0.8), "cobalt")
    g.add_box((27.5, 12.6, 19.5), (3.6, 2.8, 1.1), "cobalt")
    g.add_box((27.5, 12.6, 19.5), (3.0, 2.2, 1.2), "glow_cyan")

    # 3 Overhead Neon Bay Arches on Upper Deck framing the 3 machine_pad bays
    bay_specs = [
        (22.5, "glow_cyan"),
        (30.5, "glow_gold"),
        (38.5, "glow_magenta"),
    ]
    for bz, glow_mat in bay_specs:
        # Side stall divider stripes
        g.add_box((58.0, 7.03, bz - 3.6), (8.2, 0.04, 0.28), "road_stripe")
        g.add_box((58.0, 7.03, bz + 3.6), (8.2, 0.04, 0.28), "road_stripe")
        # Back glowing canopy arch over each parked machine bay
        g.add_box((61.8, 8.9, bz - 2.9), (0.65, 3.8, 0.65), "cobalt")
        g.add_box((61.8, 8.9, bz + 2.9), (0.65, 3.8, 0.65), "cobalt")
        g.add_box((59.6, 10.75, bz), (5.0, 0.55, 6.4), "ivory")
        g.add_box((57.2, 10.75, bz), (0.35, 0.42, 6.0), glow_mat)

    g.finalize("Collider_City_ParkingDeck", root)


def build_arcade_building(
    name: str,
    root: bpy.types.Object,
    mats: dict[str, bpy.types.Material],
    *,
    center: tuple[float, float],
    podium_size: tuple[float, float, float],
    tower_offset: tuple[float, float] = (0.0, 0.0),
    tower_size: tuple[float, float, float] | None = None,
    body_mat: str,
    accent_mat: str,
    window_mat: str,
    awning_side: str | None = None,
    awning_mat: str = "coral",
    roof_trim_mat: str = "glow_cyan",
) -> None:
    """Build a stylized Kirby Air Ride stepped arcade tower with glowing window strips."""
    g = GeoBuilder(mats)
    cx, cz = center
    px, py, pz = podium_size

    # Lower podium block
    g.add_box((cx, py * 0.5, cz), (px, py, pz), body_mat)
    # Base plinth trim
    g.add_box((cx, 0.55, cz), (px + 0.5, 1.1, pz + 0.5), accent_mat)
    # Podium cornice / drivable rooftop trim
    g.add_box((cx, py + 0.25, cz), (px + 0.5, 0.5, pz + 0.5), "ivory")
    g.add_box((cx, py + 0.58, cz), (px + 0.58, 0.22, pz + 0.58), roof_trim_mat)

    # Horizontal glowing window bands on podium
    band_levels = [y for y in (3.2, 6.2, 8.6) if y < py - 1.0]
    for by in band_levels:
        g.add_box((cx, by, cz), (px + 0.18, 1.05, pz - 2.2), window_mat)
        g.add_box((cx, by, cz), (px - 2.2, 1.05, pz + 0.18), window_mat)

    # Colorful street-level arcade awning
    if awning_side is not None:
        ay = 3.0
        if awning_side == "+Z":
            g.add_box((cx, ay, cz + pz * 0.5 + 1.3), (px * 0.72, 0.45, 2.6), awning_mat)
            g.add_box((cx, ay + 0.26, cz + pz * 0.5 + 1.3), (px * 0.72, 0.12, 2.6), "ivory")
        elif awning_side == "-Z":
            g.add_box((cx, ay, cz - pz * 0.5 - 1.3), (px * 0.72, 0.45, 2.6), awning_mat)
            g.add_box((cx, ay + 0.26, cz - pz * 0.5 - 1.3), (px * 0.72, 0.12, 2.6), "ivory")
        elif awning_side == "+X":
            g.add_box((cx + px * 0.5 + 1.3, ay, cz), (2.6, 0.45, pz * 0.72), awning_mat)
            g.add_box((cx + px * 0.5 + 1.3, ay + 0.26, cz), (2.6, 0.12, pz * 0.72), "ivory")
        elif awning_side == "-X":
            g.add_box((cx - px * 0.5 - 1.3, ay, cz), (2.6, 0.45, pz * 0.72), awning_mat)
            g.add_box((cx - px * 0.5 - 1.3, ay + 0.26, cz), (2.6, 0.12, pz * 0.72), "ivory")

    # Optional stepped upper tower leaving a drivable podium terrace!
    if tower_size is not None:
        tx, ty, tz = tower_size
        tcx = cx + tower_offset[0]
        tcz = cz + tower_offset[1]
        base_y = py
        g.add_box((tcx, base_y + ty * 0.5, tcz), (tx, ty, tz), accent_mat)
        # Upper window strips
        step = 3.2
        wy = base_y + 2.4
        while wy < base_y + ty - 1.4:
            g.add_box((tcx, wy, tcz), (tx + 0.18, 1.0, tz - 1.8), window_mat)
            g.add_box((tcx, wy, tcz), (tx - 1.8, 1.0, tz + 0.18), window_mat)
            wy += step
        # Stepped penthouse crown & spire antenna
        top_y = base_y + ty
        g.add_box((tcx, top_y + 0.45, tcz), (tx + 0.4, 0.9, tz + 0.4), "ivory")
        g.add_box((tcx, top_y + 1.6, tcz), (tx * 0.55, 1.5, tz * 0.55), body_mat)
        g.add_box((tcx, top_y + 2.5, tcz), (tx * 0.58, 0.35, tz * 0.58), roof_trim_mat)
        g.add_frustum((tcx, top_y + 2.65, tcz), 0.22, 0.08, 3.2, "gold_metal", segments=8)

    g.finalize(name, root)


def build_city_buildings(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Populate NW, NE, SW, SE city blocks around the wide N/S/E/W boulevards."""
    # NW Quadrant — Sunport Grand Hotel (drivable podium at y=9.5m connects to West Overpass!)
    build_arcade_building(
        "Collider_City_Building_NW_GrandHotel",
        root,
        mats,
        center=(-44.0, -38.0),
        podium_size=(20.0, 9.5, 16.0),
        tower_offset=(-4.0, -3.0),
        tower_size=(10.5, 13.5, 9.0),
        body_mat="ivory",
        accent_mat="mint",
        window_mat="window_warm",
        awning_side="+X",
        awning_mat="coral",
        roof_trim_mat="glow_gold",
    )
    # NW Skyline Cinema
    build_arcade_building(
        "Collider_City_Building_NW_Cinema",
        root,
        mats,
        center=(-22.0, -55.0),
        podium_size=(14.0, 11.5, 12.0),
        tower_offset=(0.0, -1.0),
        tower_size=(8.0, 5.5, 7.0),
        body_mat="lavender",
        accent_mat="cobalt",
        window_mat="window_cyan",
        awning_side="+X",
        awning_mat="butter",
        roof_trim_mat="glow_magenta",
    )

    # NE Quadrant — Cobalt Metro Center (drivable podium at y=9.2m connects to East Overpass!)
    build_arcade_building(
        "Collider_City_Building_NE_MetroCenter",
        root,
        mats,
        center=(44.0, -38.0),
        podium_size=(18.0, 9.2, 18.0),
        tower_offset=(3.5, -3.5),
        tower_size=(9.5, 14.0, 9.5),
        body_mat="cobalt",
        accent_mat="ivory",
        window_mat="window_cyan",
        awning_side="-X",
        awning_mat="butter",
        roof_trim_mat="glow_cyan",
    )
    # NE Tangerine Tower
    build_arcade_building(
        "Collider_City_Building_NE_Tangerine",
        root,
        mats,
        center=(22.0, -55.0),
        podium_size=(13.0, 12.5, 12.0),
        tower_offset=(0.0, 0.0),
        tower_size=(7.5, 6.0, 7.0),
        body_mat="coral",
        accent_mat="ivory",
        window_mat="window_warm",
        awning_side="-X",
        awning_mat="teal_trim",
        roof_trim_mat="glow_gold",
    )
    # NE Eastside Arcade Block
    build_arcade_building(
        "Collider_City_Building_NE_EastArcade",
        root,
        mats,
        center=(60.0, -23.0),
        podium_size=(12.0, 10.5, 14.0),
        tower_offset=(1.0, -1.0),
        tower_size=(7.0, 5.0, 7.0),
        body_mat="ivory",
        accent_mat="butter",
        window_mat="window_cyan",
        awning_side="+Z",
        awning_mat="cobalt",
        roof_trim_mat="glow_orange",
    )

    # SW Quadrant — Starlight Arcade Tower (drivable podium at y=9.5m connects to West Overpass!)
    build_arcade_building(
        "Collider_City_Building_SW_StarlightArcade",
        root,
        mats,
        center=(-44.0, 38.0),
        podium_size=(18.0, 9.5, 18.0),
        tower_offset=(-3.5, 3.5),
        tower_size=(9.5, 12.5, 9.5),
        body_mat="cobalt",
        accent_mat="coral",
        window_mat="window_cyan",
        awning_side="+X",
        awning_mat="mint",
        roof_trim_mat="glow_magenta",
    )
    # SW Coral Terrace Apartments
    build_arcade_building(
        "Collider_City_Building_SW_CoralTerrace",
        root,
        mats,
        center=(-22.0, 54.0),
        podium_size=(14.0, 11.5, 12.0),
        tower_offset=(0.0, 1.0),
        tower_size=(8.0, 6.5, 7.0),
        body_mat="coral",
        accent_mat="ivory",
        window_mat="window_warm",
        awning_side="+X",
        awning_mat="cobalt",
        roof_trim_mat="glow_gold",
    )
    # SW Mint Boutique (low flat accessible roof at y=7.5m + ramp bridge to Arcade podium!)
    build_arcade_building(
        "Collider_City_Building_SW_MintBoutique",
        root,
        mats,
        center=(-59.0, 23.0),
        podium_size=(14.0, 7.5, 14.0),
        tower_size=None,
        body_mat="mint",
        accent_mat="ivory",
        window_mat="window_warm",
        awning_side="-Z",
        awning_mat="butter",
        roof_trim_mat="glow_cyan",
    )

    # SE Quadrant — Harbor Corner Cafe Kiosk (cleanly clear of Parking Deck X:[26..64])
    build_arcade_building(
        "Collider_City_Building_SE_CornerCafe",
        root,
        mats,
        center=(18.0, 56.0),
        podium_size=(9.0, 10.0, 9.0),
        tower_offset=(0.0, 0.0),
        tower_size=(5.2, 4.5, 5.2),
        body_mat="butter",
        accent_mat="ivory",
        window_mat="window_warm",
        awning_side="-X",
        awning_mat="coral",
        roof_trim_mat="glow_cyan",
    )


def build_overpasses_and_gates(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> None:
    """Elevated Highway Overpasses spanning West, East, North & South boulevards."""
    # 1. West Highway Overpass (X = -46, Z: [-30..+29], deck y = 9.5m)
    gw = GeoBuilder(mats)
    gw.add_box_bounds(-50.5, -41.5, 8.95, 9.50, -30.5, 29.5, "asphalt")
    # Road lane stripe & glowing neon guardrails
    gw.add_box((-46.0, 9.53, 0.0), (0.4, 0.04, 58.0), "road_stripe")
    gw.add_box_bounds(-50.7, -50.1, 9.50, 10.35, -30.0, 29.0, "cobalt")
    gw.add_box_bounds(-41.9, -41.3, 9.50, 10.35, -30.0, 29.0, "cobalt")
    gw.add_box_bounds(-50.75, -50.05, 10.35, 10.60, -30.0, 29.0, "glow_cyan")
    gw.add_box_bounds(-41.95, -41.25, 10.35, 10.60, -30.0, 29.0, "glow_cyan")
    # Support piers safely outside West Boulevard (Z = ±12.5m)
    for pz in (-13.0, 13.0):
        gw.add_box((-46.0, 4.5, pz), (2.2, 9.0, 1.8), "ivory")
        gw.add_box((-46.0, 8.6, pz), (8.6, 0.8, 2.0), "cobalt")
    # Connector ramp from SW Mint Boutique rooftop (y=7.5) up to SW Arcade podium (y=9.5)
    gw.add_sloped_slab((-53.0, 7.55, 28.0), (-49.5, 9.50, 32.5), 6.2, 0.4, "asphalt")
    gw.add_sloped_slab((-53.0, 7.62, 28.0), (-49.5, 9.56, 32.5), 1.0, 0.08, "glow_cyan")
    gw.finalize("Collider_City_Overpass_West", root)

    # 2. East Highway Overpass (X = 44, Z: [-29..+18], rises from Parking Deck y=7.0 -> y=9.2m)
    ge = GeoBuilder(mats)
    # South ascending ramp segment from Parking Deck (Z=18, y=7.0) -> East Blvd arch (Z=8, y=9.2)
    ge.add_sloped_slab((44.0, 7.00, 18.2), (44.0, 9.20, 7.8), 9.2, 0.55, "asphalt")
    # Flat upper bridge span over East Boulevard to NE Metro Center podium (Z: [-29.5..8.0], y=9.2)
    ge.add_box_bounds(39.4, 48.6, 8.65, 9.20, -29.5, 8.0, "asphalt")
    ge.add_box((44.0, 9.23, -10.5), (0.4, 0.04, 36.0), "road_stripe")
    ge.add_box_bounds(39.2, 39.8, 9.20, 10.05, -29.0, 8.0, "cobalt")
    ge.add_box_bounds(48.2, 48.8, 9.20, 10.05, -29.0, 8.0, "cobalt")
    ge.add_box_bounds(39.15, 39.85, 10.05, 10.30, -29.0, 8.0, "glow_gold")
    ge.add_box_bounds(48.15, 48.85, 10.05, 10.30, -29.0, 8.0, "glow_gold")
    for pz in (-13.0, 12.0):
        h = 8.7 if pz < 0 else 7.9
        ge.add_box((44.0, h * 0.5, pz), (2.2, h, 1.8), "ivory")
        ge.add_box((44.0, h - 0.3, pz), (8.6, 0.75, 2.0), "cobalt")
    ge.finalize("Collider_City_Overpass_East", root)

    # 3. North Boulevard Overpass Arch Gate (Z = -66, X: [-18..+18], deck y = 9.5m)
    gn = GeoBuilder(mats)
    gn.add_box_bounds(-17.5, 17.5, 8.95, 9.55, -69.5, -62.5, "ivory")
    gn.add_box_bounds(-17.5, 17.5, 9.55, 10.25, -69.5, -69.0, "cobalt")
    gn.add_box_bounds(-17.5, 17.5, 9.55, 10.25, -63.0, -62.5, "cobalt")
    gn.add_box_bounds(-16.5, 16.5, 10.25, 10.55, -69.5, -68.95, "glow_cyan")
    gn.add_box_bounds(-16.5, 16.5, 10.25, 10.55, -63.05, -62.5, "glow_cyan")
    for sx in (-13.5, 13.5):
        gn.add_box((sx, 4.7, -66.0), (2.8, 9.4, 5.0), "cobalt")
        gn.add_box((sx, 10.8, -66.0), (3.2, 2.4, 5.4), "ivory")
        gn.add_box((sx, 12.2, -66.0), (2.6, 0.5, 4.6), "glow_gold")
    gn.finalize("Collider_City_Overpass_NorthGate", root)

    # 4. South Boulevard Sunport Welcome Arch Gate (Z = +68, X: [-14..+14], clearance 9.2m)
    gs = GeoBuilder(mats)
    for sx in (-11.5, 11.5):
        gs.add_box((sx, 5.2, 68.0), (2.2, 10.4, 2.6), "ivory")
        gs.add_box((sx, 2.0, 68.0), (2.4, 1.4, 2.8), "cobalt")
    gs.add_box((0.0, 10.4, 68.0), (25.2, 1.8, 2.4), "cobalt")
    gs.add_box((0.0, 11.45, 68.0), (24.0, 0.45, 2.6), "glow_gold")
    gs.add_box((0.0, 9.45, 68.0), (18.0, 0.35, 2.55), "glow_cyan")
    gs.finalize("Collider_City_SouthGate", root)


def build_monorail_rails(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Elevated curved City Monorail Loop around plaza (y=6..10m) + Parking Express rail."""
    # 1. Main Closed City Monorail Loop encircling Central Plaza (r ~ 27.8m)
    loop_ctrl: list[tuple[float, float, float]] = []
    num_ctrl = 16
    for i in range(num_ctrl):
        ang = 2.0 * math.pi * i / num_ctrl
        # Gentle organic radius and vertical wave: 6.4m at N/S boulevards, 9.6m at E/W crests
        r = 27.8 + 0.8 * math.cos(4.0 * ang)
        y = 8.0 + 1.6 * math.cos(2.0 * ang)
        loop_ctrl.append((round(r * math.cos(ang), 2), round(y, 2), round(r * math.sin(ang), 2)))

    loop_dense = sample_spline(loop_ctrl, subdivs=2, closed=True)
    gm = GeoBuilder(mats)
    # Main silver structural monorail guideway beam
    gm.add_tube_path(loop_dense, 0.58, 0.42, "steel", closed=True, profile_sides=6)
    # Top glowing neon cyan grind rail strip
    top_strip = [(p[0], p[1] + 0.46, p[2]) for p in loop_dense]
    gm.add_tube_path(top_strip, 0.24, 0.16, "glow_cyan", closed=True, profile_sides=4)
    # Lower cobalt trim bar
    low_strip = [(p[0], p[1] - 0.40, p[2]) for p in loop_dense]
    gm.add_tube_path(low_strip, 0.36, 0.16, "cobalt", closed=True, profile_sides=4)

    # 8 sculpted Y-shaped support pylons placed ONLY at safe diagonal angles (never in N/S/E/W lanes!)
    for deg in (28.0, 62.0, 118.0, 152.0, 208.0, 242.0, 298.0, 332.0):
        ang = math.radians(deg)
        r = 27.8 + 0.8 * math.cos(4.0 * ang)
        y = 8.0 + 1.6 * math.cos(2.0 * ang)
        px, pz = r * math.cos(ang), r * math.sin(ang)
        gm.add_frustum((px, 0.0, pz), 0.78, 0.52, y - 0.5, "ivory", segments=8)
        gm.add_frustum((px, 0.0, pz), 1.15, 0.92, 0.85, "cobalt", segments=8)
        gm.add_box((px, y - 0.65, pz), (2.2, 0.55, 1.2), "cobalt", yaw_deg=-deg)
    gm.finalize("Rail_City_Monorail_Loop", root)

    # 2. Parking-to-Metro Express Grind Rail (curves off Parking Deck Upper Level to NE Metro podium)
    express_ctrl = [
        (33.0, 7.6, 22.0),
        (31.0, 8.4, 8.0),
        (31.5, 9.2, -8.0),
        (35.5, 9.7, -26.0),
    ]
    express_dense = sample_spline(express_ctrl, subdivs=6, closed=False)
    ge = GeoBuilder(mats)
    ge.add_tube_path(express_dense, 0.42, 0.30, "steel", closed=False, profile_sides=6)
    ge.add_tube_path(
        [(p[0], p[1] + 0.34, p[2]) for p in express_dense],
        0.20,
        0.14,
        "glow_gold",
        closed=False,
        profile_sides=4,
    )
    # 2 slender pylons outside East Boulevard (Z = ±11m)
    for px, py, pz in ((31.2, 8.2, 11.5), (32.2, 9.3, -12.5)):
        ge.add_frustum((px, 0.0, pz), 0.55, 0.40, py - 0.3, "ivory", segments=8)
        ge.add_frustum((px, 0.0, pz), 0.85, 0.70, 0.7, "cobalt", segments=8)
    ge.finalize("Rail_City_Parking_Express", root)

    # Return rail anchor specs for JSON manifest (closed loop closes back to point[0])
    loop_manifest_pts = [[p[0], p[1], p[2]] for p in loop_ctrl] + [
        [loop_ctrl[0][0], loop_ctrl[0][1], loop_ctrl[0][2]]
    ]
    express_manifest_pts = [[p[0], p[1], p[2]] for p in express_ctrl]
    return [
        {
            "id": "city_monorail_loop",
            "node": "Rail_City_Monorail_Loop",
            "closed": True,
            "points": loop_manifest_pts,
        },
        {
            "id": "city_parking_express",
            "node": "Rail_City_Parking_Express",
            "closed": False,
            "points": express_manifest_pts,
        },
    ]


def build_boost_pads(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build glowing chevron boost pads and return manifest specs."""
    pads = [
        ("BoostPad_City_NorthBlvd", (0.0, 0.08, -50.0), (6.5, 0.16, 9.0), 24.0, 0.0),
        ("BoostPad_City_SouthBlvd", (0.0, 0.08, 48.0), (6.5, 0.16, 9.0), 24.0, 0.0),
        ("BoostPad_City_EastBlvd", (48.0, 0.08, 0.0), (9.0, 0.16, 6.5), 24.0, 90.0),
        ("BoostPad_City_WestBlvd", (-48.0, 0.08, 0.0), (9.0, 0.16, 6.5), 24.0, 90.0),
        ("BoostPad_City_PlazaEast", (19.5, 0.08, 0.0), (5.0, 0.16, 8.0), 22.0, 0.0),
        ("BoostPad_City_PlazaWest", (-19.5, 0.08, 0.0), (5.0, 0.16, 8.0), 22.0, 0.0),
        ("BoostPad_City_ParkingEntry", (21.0, 0.08, 46.4), (8.0, 0.16, 5.5), 23.0, 90.0),
        ("BoostPad_City_EastOverpass", (44.0, 9.28, -2.0), (5.5, 0.16, 9.0), 25.0, 0.0),
        ("BoostPad_City_WestOverpass", (-46.0, 9.58, 0.0), (5.5, 0.16, 9.0), 25.0, 0.0),
        ("BoostPad_City_NorthGate", (0.0, 0.08, -76.0), (7.0, 0.16, 8.5), 26.0, 0.0),
    ]
    manifest: list[dict[str, Any]] = []
    for node_name, pos, size, impulse, yaw_deg in pads:
        g = GeoBuilder(mats)
        sx, sy, sz = size
        # Outer metallic frame + glowing cyan pad + golden chevron bars
        g.add_box(pos, (sx, sy, sz), "cobalt_deep")
        g.add_box((pos[0], pos[1] + 0.04, pos[2]), (sx * 0.84, sy * 0.7, sz * 0.86), "glow_cyan")
        # 2 bright golden speed bars across pad
        if sx >= sz:
            for ox in (-sx * 0.2, sx * 0.2):
                g.add_box((pos[0] + ox, pos[1] + 0.09, pos[2]), (sx * 0.14, 0.05, sz * 0.72), "glow_gold")
        else:
            for oz in (-sz * 0.2, sz * 0.2):
                g.add_box((pos[0], pos[1] + 0.09, pos[2] + oz), (sx * 0.72, 0.05, sz * 0.14), "glow_gold")
        g.finalize(node_name, root)
        manifest.append(
            {
                "id": node_name.lower(),
                "node": node_name,
                "position": [pos[0], pos[1], pos[2]],
                "size": [sx, sy, sz],
                "impulse": impulse,
                "yaw_deg": yaw_deg,
            }
        )
    return manifest


def build_ramps(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Build street launch ramps and neon rooftop glide ramps."""
    # yaw_deg = 0 launches North (-Z); 90 launches West (-X); 180 launches South (+Z); -90 launches East (+X)
    ramps = [
        ("Ramp_City_NorthApproach", (-14.0, 1.3, -38.0), (7.5, 2.6, 11.5), 20.0, 180.0, "glow_cyan"),
        ("Ramp_City_SouthApproach", (14.0, 1.3, 38.0), (7.5, 2.6, 11.5), 20.0, 0.0, "glow_cyan"),
        ("Ramp_City_SWBoutiqueAccess", (-72.0, 2.2, 23.0), (8.0, 4.4, 12.0), 19.5, -90.0, "glow_orange"),
        ("Ramp_City_ParkingRoofWest", (30.5, 8.2, 31.0), (8.0, 2.4, 9.5), 22.5, 90.0, "glow_gold"),
        ("Ramp_City_NWHotelRoof", (-37.0, 10.7, -33.0), (7.5, 2.4, 9.5), 24.0, -135.0, "glow_magenta"),
        ("Ramp_City_NEMetroRoof", (37.5, 10.4, -33.0), (7.5, 2.4, 9.5), 24.0, 135.0, "glow_cyan"),
        ("Ramp_City_SWArcadeRoof", (-37.5, 10.7, 33.0), (7.5, 2.4, 9.5), 23.5, -45.0, "glow_magenta"),
        ("Ramp_City_NWCornerPark", (-62.0, 1.5, -56.0), (9.0, 3.0, 11.5), 21.5, 45.0, "glow_orange"),
    ]
    manifest: list[dict[str, Any]] = []
    for node_name, pos, size, launch_vel, yaw_deg, trim_mat in ramps:
        g = GeoBuilder(mats)
        g.add_wedge_ramp(pos, size, yaw_deg, "cobalt", "ivory", trim_mat)
        g.finalize(node_name, root)
        manifest.append(
            {
                "id": node_name.lower(),
                "node": node_name,
                "position": [pos[0], pos[1], pos[2]],
                "size": [size[0], size[1], size[2]],
                "launch_velocity": launch_vel,
                "yaw_deg": yaw_deg,
            }
        )
    return manifest


def build_item_spawns_and_machine_pads(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Create 3 glowing parked-machine bay pads on Parking Deck + item spawn anchors."""
    spawns: list[tuple[str, tuple[float, float, float], str, str | None]] = [
        # 3 Glowing Parked-Machine Bay Pads on Parking Deck Upper Floor (y=7.0)
        ("PatchSpawn_City_MachineBay_01", (58.0, 7.25, 22.5), "machine_pad", "glow_cyan"),
        ("PatchSpawn_City_MachineBay_02", (58.0, 7.25, 30.5), "machine_pad", "glow_gold"),
        ("PatchSpawn_City_MachineBay_03", (58.0, 7.25, 38.5), "machine_pad", "glow_magenta"),
        # Breakable Boxes (8)
        ("PatchSpawn_City_Box_PlazaSE", (16.5, 1.0, 16.5), "box", None),
        ("PatchSpawn_City_Box_PlazaNW", (-16.5, 1.0, -16.5), "box", None),
        ("PatchSpawn_City_Box_ParkingLow1", (44.0, 1.0, 28.0), "box", None),
        ("PatchSpawn_City_Box_ParkingLow2", (36.0, 1.0, 35.0), "box", None),
        ("PatchSpawn_City_Box_WestOverpass", (-46.0, 10.5, 15.0), "box", None),
        ("PatchSpawn_City_Box_EastOverpass", (44.0, 10.2, -15.0), "box", None),
        ("PatchSpawn_City_Box_NEBlvd", (28.0, 1.0, -14.0), "box", None),
        ("PatchSpawn_City_Box_SWBlvd", (-28.0, 1.0, 14.0), "box", None),
        # Stat Patches (10)
        ("PatchSpawn_City_Patch_PlazaSouth", (0.0, 1.2, 20.0), "patch", None),
        ("PatchSpawn_City_Patch_PlazaNorth", (0.0, 1.2, -20.0), "patch", None),
        ("PatchSpawn_City_Patch_MonorailEast", (28.6, 10.4, 0.0), "patch", None),
        ("PatchSpawn_City_Patch_MonorailWest", (-28.6, 10.4, 0.0), "patch", None),
        ("PatchSpawn_City_Patch_MonorailNorth", (0.0, 7.4, -28.6), "patch", None),
        ("PatchSpawn_City_Patch_ParkingUpper", (45.0, 8.2, 30.5), "patch", None),
        ("PatchSpawn_City_Patch_NWHotelRoof", (-46.0, 10.7, -33.0), "patch", None),
        ("PatchSpawn_City_Patch_NEMetroRoof", (46.0, 10.4, -33.0), "patch", None),
        ("PatchSpawn_City_Patch_SWArcadeRoof", (-46.0, 10.7, 33.0), "patch", None),
        ("PatchSpawn_City_Patch_SouthGate", (0.0, 1.2, 68.0), "patch", None),
        # Copy Abilities (5)
        ("PatchSpawn_City_Ability_FountainEast", (11.5, 1.4, 0.0), "ability", None),
        ("PatchSpawn_City_Ability_FountainWest", (-11.5, 1.4, 0.0), "ability", None),
        ("PatchSpawn_City_Ability_ParkingLowSE", (58.0, 1.2, 46.0), "ability", None),
        ("PatchSpawn_City_Ability_SWBoutiqueRoof", (-59.0, 8.7, 23.0), "ability", None),
        ("PatchSpawn_City_Ability_NorthArchDeck", (0.0, 10.7, -66.0), "ability", None),
    ]

    manifest: list[dict[str, Any]] = []
    for node_name, pos, category, glow_mat in spawns:
        if category == "machine_pad" and glow_mat is not None:
            # Build gleaming hexagonal glowing machine-bay pad right on the Parking Deck!
            gp = GeoBuilder(mats)
            px, py, pz = pos
            deck_y = py - 0.25
            gp.add_frustum((px, deck_y, pz), 2.8, 2.55, 0.18, "cobalt_deep", segments=8)
            gp.add_frustum((px, deck_y + 0.18, pz), 2.25, 2.15, 0.08, glow_mat, segments=8)
            gp.add_ring_prism((px, deck_y + 0.14, pz), 2.35, 2.70, 0.12, "gold_metal", segments=8)
            gp.finalize(node_name, root)
        else:
            add_empty_anchor(node_name, pos, root)

        manifest.append(
            {
                "id": node_name.lower(),
                "node": node_name,
                "position": [pos[0], pos[1], pos[2]],
                "category": category,
            }
        )
    return manifest


def build_props_and_updrafts(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[dict[str, Any]]:
    """Stylized city trees, plaza streetlamps, and glowing updraft wind vents."""
    g = GeoBuilder(mats)

    # Stylized arcade boulevard trees in pocket parks & plaza corners
    tree_coords = [
        (-58.0, -48.0), (-64.0, -40.0), (-34.0, -64.0),
        (34.0, -64.0), (64.0, -42.0), (54.0, -54.0),
        (-64.0, 42.0), (-54.0, 56.0), (-34.0, 64.0),
        (16.0, 66.0),
    ]
    for tx, tz in tree_coords:
        g.add_frustum((tx, 0.0, tz), 1.4, 1.3, 0.55, "ivory", segments=8)
        g.add_frustum((tx, 0.55, tz), 0.45, 0.30, 3.2, "tree_trunk", segments=6)
        g.add_uv_sphere((tx, 4.6, tz), (2.2, 2.1, 2.2), "tree_leaf", u_seg=8, v_seg=5)
        g.add_uv_sphere((tx + 0.9, 3.9, tz - 0.6), (1.35, 1.3, 1.35), "tree_leaf", u_seg=6, v_seg=4)

    # Arcade globe streetlamps flanking the 4 cardinal boulevards
    lamp_coords = [
        (-9.2, -34.0), (9.2, -34.0), (-9.2, -56.0), (9.2, -56.0),
        (-9.2, 34.0), (9.2, 34.0), (-9.2, 56.0), (9.2, 56.0),
        (-34.0, -9.2), (-34.0, 9.2), (-58.0, -9.2), (-58.0, 9.2),
        (34.0, -9.2), (34.0, 9.2), (58.0, -9.2), (58.0, 9.2),
    ]
    for lx, lz in lamp_coords:
        g.add_frustum((lx, 0.15, lz), 0.24, 0.14, 5.2, "cobalt_deep", segments=6)
        g.add_uv_sphere((lx, 5.55, lz), (0.52, 0.52, 0.52), "glow_gold", u_seg=6, v_seg=4)

    # Glowing Updraft Wind-Vent Rings (visual landmarks for vertical air currents)
    updrafts = [
        {
            "id": "updraft_city_sky_garden",
            "name": "Sky Garden Plaza Updraft",
            "position": [0.0, 0.5, -35.0],
            "radius": 6.5,
            "height": 60.0,
            "lift": 28.0,
        },
        {
            "id": "updraft_city_plaza_sw",
            "name": "Plaza Southwest Thermal Vent",
            "position": [-17.5, 0.5, 17.5],
            "radius": 4.8,
            "height": 22.0,
            "lift": 22.0,
        },
        {
            "id": "updraft_city_parking_shortcut",
            "name": "Parking Deck Corner Lift Vent",
            "position": [22.0, 0.5, 24.0],
            "radius": 4.0,
            "height": 14.0,
            "lift": 20.0,
        },
    ]
    for ud in updrafts:
        ux, uy, uz = ud["position"]
        r = ud["radius"] * 0.65
        g.add_ring_prism((ux, 0.04, uz), r * 0.72, r, 0.24, "steel", segments=16)
        g.add_ring_prism((ux, 0.26, uz), r * 0.78, r * 0.94, 0.10, "glow_cyan", segments=16)
        # Floating glowing wind rings hinting upward lift
        g.add_torus((ux, 2.2, uz), r * 0.65, 0.11, "glow_cyan", major_seg=16, minor_seg=5)
        g.add_torus((ux, 4.6, uz), r * 0.50, 0.09, "glow_gold", major_seg=14, minor_seg=5)

    g.finalize("Collider_City_Props", root)
    return updrafts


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
    """Parse the exported GLB to verify scenes[0], bounds, triangle count, size & cleanliness."""
    raw = glb_path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2:
        raise RuntimeError(f"Invalid GLB header: {magic!r}, v={version}")

    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise RuntimeError("Missing GLB JSON chunk")
    json_text = raw[20 : 20 + json_len].decode("utf-8")
    gltf = json.loads(json_text)

    if not gltf.get("scenes") or len(gltf["scenes"]) < 1:
        raise RuntimeError("GLB missing scenes[0]")

    # Ensure zero absolute host filesystem URIs leaked into GLB JSON
    if "file://" in json_text or ":\\" in json_text or json_text.count("/" + "home/") > 0:
        raise RuntimeError("Forbidden local path string found in GLB JSON")

    # Compute world-space bounds & total triangle count across all mesh primitives
    accessors = gltf.get("accessors", [])
    meshes = gltf.get("meshes", [])
    nodes = gltf.get("nodes", [])

    # Build parent->world translation map (our mesh objects are at origin, empties may translate)
    total_tris = 0
    gmin = [math.inf, math.inf, math.inf]
    gmax = [-math.inf, -math.inf, -math.inf]

    for mesh in meshes:
        for prim in mesh.get("primitives", []):
            if "indices" in prim:
                total_tris += accessors[prim["indices"]]["count"] // 3
            else:
                pos_acc = accessors[prim["attributes"]["POSITION"]]
                total_tris += pos_acc["count"] // 3
            pos_acc = accessors[prim["attributes"]["POSITION"]]
            if "min" in pos_acc and "max" in pos_acc:
                for k in range(3):
                    gmin[k] = min(gmin[k], pos_acc["min"][k])
                    gmax[k] = max(gmax[k], pos_acc["max"][k])

    size_bytes = len(raw)
    if total_tris >= 25_000:
        raise RuntimeError(f"Triangle budget exceeded: {total_tris} >= 25000")
    if size_bytes >= 800 * 1024:
        raise RuntimeError(f"File size budget exceeded: {size_bytes} bytes >= 800 KB")
    if gmin[0] < -90.0 or gmax[0] > 90.0 or gmin[2] < -90.0 or gmax[2] > 90.0:
        raise RuntimeError(f"XZ bounds outside [-90, 90]: min={gmin}, max={gmax}")

    return {
        "file_bytes": size_bytes,
        "triangles": total_tris,
        "meshes": len(meshes),
        "nodes": len(nodes),
        "materials": len(gltf.get("materials", [])),
        "bounds_min": [round(v, 3) for v in gmin],
        "bounds_max": [round(v, 3) for v in gmax],
    }


def main() -> None:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("City_District_Root", None)
    bpy.context.scene.collection.objects.link(root)

    build_ground_and_boulevards(root, mats)
    build_central_plaza_and_fountain(root, mats)
    build_sky_spire(root, mats)
    build_parking_deck(root, mats)
    build_city_buildings(root, mats)
    build_overpasses_and_gates(root, mats)
    rails = build_monorail_rails(root, mats)
    boost_pads = build_boost_pads(root, mats)
    ramps = build_ramps(root, mats)
    item_spawns = build_item_spawns_and_machine_pads(root, mats)
    updrafts = build_props_and_updrafts(root, mats)

    export_glb(GLB_PATH)
    stats = verify_glb(GLB_PATH)

    landmarks = [
        {
            "id": "sky_spire",
            "name": "Sunport Sky Spire",
            "position": [0.0, 0.0, 0.0],
            "bounds_min": [-9.5, 0.0, -9.5],
            "bounds_max": [9.5, 46.0, 9.5],
            "description": "Gleaming tiered central tower with 3 orbiting golden halo rings.",
        },
        {
            "id": "plaza_fountain",
            "name": "Central Plaza Fountain Terrace",
            "position": [0.0, 0.5, 0.0],
            "bounds_min": [-25.0, 0.0, -25.0],
            "bounds_max": [25.0, 2.8, 25.0],
            "description": "Sunlit circular plaza ring road and turquoise water fountain with 4 bridges.",
        },
        {
            "id": "parking_deck",
            "name": "Sunport 2-Story Parking Deck",
            "position": [45.0, 7.0, 35.0],
            "bounds_min": [26.0, 0.0, 18.0],
            "bounds_max": [64.0, 13.5, 52.0],
            "description": "Two-level open parking deck with drivable ramp to y=7m and 3 glowing machine bays.",
        },
        {
            "id": "west_overpass",
            "name": "West Boulevard Highway Overpass",
            "position": [-46.0, 9.5, 0.0],
            "bounds_min": [-50.8, 0.0, -30.5],
            "bounds_max": [-41.2, 10.6, 29.5],
            "description": "Elevated neon highway viaduct linking SW Starlight Arcade and NW Grand Hotel.",
        },
        {
            "id": "east_overpass",
            "name": "East Boulevard Highway Overpass",
            "position": [44.0, 9.2, -5.0],
            "bounds_min": [39.2, 0.0, -29.5],
            "bounds_max": [48.8, 10.3, 18.2],
            "description": "Elevated bridge connecting Parking Deck upper level to NE Cobalt Metro Center.",
        },
        {
            "id": "city_monorail",
            "name": "Central Plaza Monorail Loop",
            "position": [0.0, 8.0, 0.0],
            "bounds_min": [-29.5, 0.0, -29.5],
            "bounds_max": [29.5, 10.2, 29.5],
            "description": "Elevated glowing cyan grind rail encircling the central plaza at y=6.4..9.6m.",
        },
    ]

    manifest = {
        "biome": "city",
        "name": "Sunport City Downtown",
        "model": "models/biomes/city_district.glb",
        "coordinate_system": "glTF +Y up, -Z north, 1 unit = 1 meter",
        "center": [0.0, 0.0, 0.0],
        "radius": 85.0,
        "bounds": {
            "min": stats["bounds_min"],
            "max": stats["bounds_max"],
        },
        "mesh_stats": {
            "triangles": stats["triangles"],
            "file_bytes": stats["file_bytes"],
            "nodes": stats["nodes"],
            "materials": stats["materials"],
        },
        "boulevard_connections": {
            "north": [0.0, 0.0, -85.0],
            "south": [0.0, 0.0, 85.0],
            "east": [85.0, 0.0, 0.0],
            "west": [-85.0, 0.0, 0.0],
        },
        "boost_pads": boost_pads,
        "ramps": ramps,
        "rails": rails,
        "item_spawns": item_spawns,
        "updrafts": updrafts,
        "landmarks": landmarks,
    }

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    print(
        f"Sunport City Downtown exported cleanly: "
        f"{stats['file_bytes']} bytes ({stats['file_bytes'] / 1024:.1f} KB), "
        f"{stats['triangles']} triangles, "
        f"bounds min={stats['bounds_min']} max={stats['bounds_max']}"
    )


if __name__ == "__main__":
    main()
