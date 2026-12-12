#!/usr/bin/env python3
"""Pure-stdlib glTF 2.0 (.glb) track and City Trial arena generator for Starstride.

Reads `assets/data/tracks.json` and generates a valid, self-contained glTF 2.0
binary (`.glb`) scene for every track entry at `assets/<track.model>`, following
the repository's Blender/Bevy node naming conventions:
  - Collider_Ground
  - Collider_Track_*
  - Collider_Landmark_*
  - BoostPad_*
  - Ramp_*
  - Rail_*
  - Spawn_01
  - PatchSpawn_*

Requires Python 3.10+ standard library only (no third-party packages).
"""

from __future__ import annotations

import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"
TRACKS_JSON = ASSETS_DIR / "data" / "tracks.json"

# ---------------------------------------------------------------------------
# Vector & Color Math Helpers
# ---------------------------------------------------------------------------

Vec3 = tuple[float, float, float]


def v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a: Vec3) -> float:
    return math.sqrt(v_dot(a, a))


def v_norm(a: Vec3, fallback: Vec3 = (0.0, 1.0, 0.0)) -> Vec3:
    length = v_len(a)
    if length < 1e-8:
        return fallback
    inv = 1.0 / length
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def rot_y(v: Vec3, yaw: float) -> Vec3:
    c = math.cos(yaw)
    s = math.sin(yaw)
    return (v[0] * c + v[2] * s, v[1], -v[0] * s + v[2] * c)


def srgb_to_linear_channel(c: float) -> float:
    c = max(0.0, min(1.0, c))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def srgb_to_linear(rgb: tuple[float, float, float] | list[float]) -> list[float]:
    return [
        round(srgb_to_linear_channel(rgb[0]), 6),
        round(srgb_to_linear_channel(rgb[1]), 6),
        round(srgb_to_linear_channel(rgb[2]), 6),
        1.0,
    ]


def clamp01_rgb(rgb: tuple[float, float, float]) -> list[float]:
    return [
        round(max(0.0, min(1.0, rgb[0])), 6),
        round(max(0.0, min(1.0, rgb[1])), 6),
        round(max(0.0, min(1.0, rgb[2])), 6),
    ]


def catmull_rom(p0: Vec3, p1: Vec3, p2: Vec3, p3: Vec3, t: float) -> Vec3:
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


def circuit_route(track, cfg):
    """The same polar arcs and winding as Circuit::build in src/mechanics/circuit.rs."""
    points = [track["spawn"]] + [
        v["position"] for key in ("checkpoints", "ramps", "boost_pads") for v in track[key]
    ]
    anchors = sorted({(math.atan2(z, x), math.hypot(x, z)) for x, _, z in points})
    route = []
    for i, (a, r) in enumerate(anchors):
        b, s = anchors[(i + 1) % len(anchors)]
        if i == len(anchors) - 1:
            b += math.tau
        n = max(1, math.ceil((b - a) / cfg["segment_radians"]))
        for j in range(n):
            t = j / n
            angle = a + (b - a) * t
            radius = r + (s - r) * t
            route.append((radius * math.cos(angle), -0.20, radius * math.sin(angle)))
    yaw = math.radians(track["spawn_yaw_deg"])
    x, _, z = track["spawn"]
    winding = math.copysign(1, z * math.sin(yaw) - x * math.cos(yaw))
    if winding < 0:
        route.reverse()
    return route, winding


def sample_open_spline(control_pts: list[Vec3], subdivs: int = 8) -> list[Vec3]:
    n = len(control_pts)
    if n < 2:
        return list(control_pts)
    samples: list[Vec3] = []
    for i in range(n - 1):
        p0 = control_pts[max(0, i - 1)]
        p1 = control_pts[i]
        p2 = control_pts[i + 1]
        p3 = control_pts[min(n - 1, i + 2)]
        for s in range(subdivs):
            t = s / subdivs
            samples.append(catmull_rom(p0, p1, p2, p3, t))
    samples.append(control_pts[-1])
    return samples


# ---------------------------------------------------------------------------
# Multi-Material Mesh Builder
# ---------------------------------------------------------------------------


class PrimitiveBuf:
    def __init__(self, material_name: str) -> None:
        self.material_name = material_name
        self.positions: list[Vec3] = []
        self.normals: list[Vec3] = []
        self.indices: list[int] = []

    def add_vertex(self, pos: Vec3, normal: Vec3) -> int:
        idx = len(self.positions)
        self.positions.append(pos)
        self.normals.append(v_norm(normal))
        return idx

    def add_tri_flat(self, p0: Vec3, p1: Vec3, p2: Vec3) -> None:
        n = v_cross(v_sub(p1, p0), v_sub(p2, p0))
        if v_len(n) < 1e-8:
            return
        n = v_norm(n)
        i0 = self.add_vertex(p0, n)
        i1 = self.add_vertex(p1, n)
        i2 = self.add_vertex(p2, n)
        self.indices.extend((i0, i1, i2))

    def add_quad_flat(self, p0: Vec3, p1: Vec3, p2: Vec3, p3: Vec3) -> None:
        # CCW quad: (p0, p1, p2) and (p0, p2, p3)
        n = v_cross(v_sub(p1, p0), v_sub(p2, p0))
        if v_len(n) < 1e-8:
            n = v_cross(v_sub(p2, p0), v_sub(p3, p0))
            if v_len(n) < 1e-8:
                return
        n = v_norm(n)
        i0 = self.add_vertex(p0, n)
        i1 = self.add_vertex(p1, n)
        i2 = self.add_vertex(p2, n)
        i3 = self.add_vertex(p3, n)
        self.indices.extend((i0, i1, i2, i0, i2, i3))


class MeshBuilder:
    def __init__(self) -> None:
        self.primitives: dict[str, PrimitiveBuf] = {}

    def prim(self, mat: str) -> PrimitiveBuf:
        if mat not in self.primitives:
            self.primitives[mat] = PrimitiveBuf(mat)
        return self.primitives[mat]

    def is_empty(self) -> bool:
        return all(len(p.indices) == 0 for p in self.primitives.values())

    def add_box(
        self,
        center: Vec3,
        size: Vec3,
        mat: str,
        yaw: float = 0.0,
    ) -> None:
        hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
        local_corners = [
            (-hx, -hy, -hz),  # 0
            (hx, -hy, -hz),   # 1
            (hx, hy, -hz),    # 2
            (-hx, hy, -hz),   # 3
            (-hx, -hy, hz),   # 4
            (hx, -hy, hz),    # 5
            (hx, hy, hz),     # 6
            (-hx, hy, hz),    # 7
        ]
        pts = [v_add(center, rot_y(c, yaw)) for c in local_corners]
        p = self.prim(mat)
        # Outward CCW faces
        p.add_quad_flat(pts[4], pts[5], pts[6], pts[7])  # +Z
        p.add_quad_flat(pts[1], pts[0], pts[3], pts[2])  # -Z
        p.add_quad_flat(pts[5], pts[1], pts[2], pts[6])  # +X
        p.add_quad_flat(pts[0], pts[4], pts[7], pts[3])  # -X
        p.add_quad_flat(pts[7], pts[6], pts[2], pts[3])  # +Y
        p.add_quad_flat(pts[0], pts[1], pts[5], pts[4])  # -Y

    def add_wedge_ramp(
        self,
        size: Vec3,
        mat_body: str,
        mat_trim: str,
        slope_dir: str = "-Z",
    ) -> None:
        """Build a launch ramp wedge centered at origin matching `size` AABB."""
        hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
        # Determine yaw so default wedge (low at +Z, high at -Z) points along slope_dir
        if slope_dir == "-Z":
            yaw = 0.0
            rx, rz = hx, hz
        elif slope_dir == "+Z":
            yaw = math.pi
            rx, rz = hx, hz
        elif slope_dir == "+X":
            yaw = -math.pi * 0.5
            rx, rz = hz, hx
        else:  # "-X"
            yaw = math.pi * 0.5
            rx, rz = hz, hx

        # Keep the low lip height in sync with mechanics/launch.rs.
        low_y = -hy + min(0.28, size[1] * 0.14)
        verts = [
            (-rx, -hy, rz),   # 0: front-left bottom
            (rx, -hy, rz),    # 1: front-right bottom
            (rx, low_y, rz),  # 2: front-right low lip
            (-rx, low_y, rz), # 3: front-left low lip
            (-rx, -hy, -rz),  # 4: back-left bottom
            (rx, -hy, -rz),   # 5: back-right bottom
            (rx, hy, -rz),    # 6: back-right peak
            (-rx, hy, -rz),   # 7: back-left peak
        ]
        pts = [rot_y(v, yaw) for v in verts]
        p = self.prim(mat_body)
        # Top inclined deck (CCW looking down from +Y/+Z)
        p.add_quad_flat(pts[3], pts[2], pts[6], pts[7])
        # Back vertical face (-Z)
        p.add_quad_flat(pts[5], pts[4], pts[7], pts[6])
        # Front low lip (+Z)
        p.add_quad_flat(pts[0], pts[1], pts[2], pts[3])
        # Right side (+X)
        p.add_quad_flat(pts[1], pts[5], pts[6], pts[2])
        # Left side (-X)
        p.add_quad_flat(pts[4], pts[0], pts[3], pts[7])
        # Bottom (-Y)
        p.add_quad_flat(pts[4], pts[5], pts[1], pts[0])

        # Glowing edge rails along the left & right slope edges
        rail_w = min(0.45, rx * 0.14)
        for sign in (-1.0, 1.0):
            cx = sign * (rx - rail_w * 0.5)
            r_verts = [
                (cx - rail_w * 0.5, low_y, rz),
                (cx + rail_w * 0.5, low_y, rz),
                (cx + rail_w * 0.5, low_y + 0.18, rz),
                (cx - rail_w * 0.5, low_y + 0.18, rz),
                (cx - rail_w * 0.5, hy, -rz),
                (cx + rail_w * 0.5, hy, -rz),
                (cx + rail_w * 0.5, hy + 0.18, -rz),
                (cx - rail_w * 0.5, hy + 0.18, -rz),
            ]
            rpts = [rot_y(v, yaw) for v in r_verts]
            pt = self.prim(mat_trim)
            pt.add_quad_flat(rpts[3], rpts[2], rpts[6], rpts[7])
            pt.add_quad_flat(rpts[1], rpts[5], rpts[6], rpts[2])
            pt.add_quad_flat(rpts[4], rpts[0], rpts[3], rpts[7])
            pt.add_quad_flat(rpts[5], rpts[4], rpts[7], rpts[6])

    def add_cylinder(
        self,
        base_center: Vec3,
        r_bottom: float,
        r_top: float,
        height: float,
        segments: int,
        mat: str,
        cap_top: bool = True,
        cap_bottom: bool = True,
        smooth_sides: bool = True,
    ) -> None:
        p = self.prim(mat)
        bx, by, bz = base_center
        ty = by + height
        ring_b: list[Vec3] = []
        ring_t: list[Vec3] = []
        normals: list[Vec3] = []
        slope = (r_bottom - r_top) / max(height, 1e-6)
        for i in range(segments):
            ang = (i / segments) * math.tau
            ca = math.cos(ang)
            sa = math.sin(ang)
            ring_b.append((bx + ca * r_bottom, by, bz + sa * r_bottom))
            ring_t.append((bx + ca * r_top, ty, bz + sa * r_top))
            normals.append(v_norm((ca, slope, sa)))

        for i in range(segments):
            j = (i + 1) % segments
            if smooth_sides:
                # Note: angle goes around +Y from +X toward +Z; outward CCW needs j -> i on bottom
                v0 = p.add_vertex(ring_b[j], normals[j])
                v1 = p.add_vertex(ring_b[i], normals[i])
                v2 = p.add_vertex(ring_t[i], normals[i])
                v3 = p.add_vertex(ring_t[j], normals[j])
                if r_top > 1e-5:
                    p.indices.extend((v0, v1, v2, v0, v2, v3))
                else:
                    p.indices.extend((v0, v1, v2))
            else:
                if r_top > 1e-5:
                    p.add_quad_flat(ring_b[j], ring_b[i], ring_t[i], ring_t[j])
                else:
                    p.add_tri_flat(ring_b[j], ring_b[i], ring_t[i])

        if cap_top and r_top > 1e-5:
            center_t = (bx, ty, bz)
            for i in range(segments):
                j = (i + 1) % segments
                p.add_tri_flat(center_t, ring_t[j], ring_t[i])
        if cap_bottom and r_bottom > 1e-5:
            center_b = (bx, by, bz)
            for i in range(segments):
                j = (i + 1) % segments
                p.add_tri_flat(center_b, ring_b[i], ring_b[j])

    def add_dome(
        self,
        base_center: Vec3,
        radius_xz: float,
        height: float,
        stacks: int,
        slices: int,
        mat: str,
        faceted: bool = False,
    ) -> None:
        p = self.prim(mat)
        bx, by, bz = base_center
        rings: list[list[Vec3]] = []
        for st in range(stacks + 1):
            phi = (st / stacks) * (math.pi * 0.5)
            r = math.cos(phi) * radius_xz
            y = by + math.sin(phi) * height
            ring: list[Vec3] = []
            for sl in range(slices):
                theta = (sl / slices) * math.tau
                ring.append((bx + math.cos(theta) * r, y, bz + math.sin(theta) * r))
            rings.append(ring)

        for st in range(stacks):
            for sl in range(slices):
                sl2 = (sl + 1) % slices
                p00 = rings[st][sl2]
                p10 = rings[st][sl]
                p11 = rings[st + 1][sl]
                p01 = rings[st + 1][sl2]
                if st == stacks - 1:
                    apex = (bx, by + height, bz)
                    p.add_tri_flat(p00, p10, apex)
                elif faceted:
                    p.add_quad_flat(p00, p10, p11, p01)
                else:
                    # Smooth ellipsoidal normals
                    def norm_pt(pt: Vec3) -> Vec3:
                        dx = (pt[0] - bx) / max(radius_xz * radius_xz, 1e-6)
                        dy = (pt[1] - by) / max(height * height, 1e-6)
                        dz = (pt[2] - bz) / max(radius_xz * radius_xz, 1e-6)
                        return v_norm((dx, dy, dz))

                    i0 = p.add_vertex(p00, norm_pt(p00))
                    i1 = p.add_vertex(p10, norm_pt(p10))
                    i2 = p.add_vertex(p11, norm_pt(p11))
                    i3 = p.add_vertex(p01, norm_pt(p01))
                    p.indices.extend((i0, i1, i2, i0, i2, i3))

    def add_torus(
        self,
        center: Vec3,
        major_r: float,
        minor_r: float,
        major_seg: int,
        minor_seg: int,
        mat: str,
        tilt_x: float = 0.0,
        tilt_z: float = 0.0,
    ) -> None:
        p = self.prim(mat)
        cx_t, sx_t = math.cos(tilt_x), math.sin(tilt_x)
        cz_t, sz_t = math.cos(tilt_z), math.sin(tilt_z)

        def transform(v: Vec3) -> Vec3:
            # Rotate X then Z
            x, y, z = v
            y1 = y * cx_t - z * sx_t
            z1 = y * sx_t + z * cx_t
            x2 = x * cz_t - y1 * sz_t
            y2 = x * sz_t + y1 * cz_t
            return (x2, y2, z1)

        grid_pos: list[list[Vec3]] = []
        grid_nrm: list[list[Vec3]] = []
        for i in range(major_seg):
            u = (i / major_seg) * math.tau
            cu, su = math.cos(u), math.sin(u)
            ring_p: list[Vec3] = []
            ring_n: list[Vec3] = []
            for j in range(minor_seg):
                v = (j / minor_seg) * math.tau
                cv, sv = math.cos(v), math.sin(v)
                r = major_r + minor_r * cv
                local_p = (r * cu, minor_r * sv, r * su)
                local_n = (cv * cu, sv, cv * su)
                ring_p.append(v_add(center, transform(local_p)))
                ring_n.append(v_norm(transform(local_n)))
            grid_pos.append(ring_p)
            grid_nrm.append(ring_n)

        for i in range(major_seg):
            i2 = (i + 1) % major_seg
            for j in range(minor_seg):
                j2 = (j + 1) % minor_seg
                v0 = p.add_vertex(grid_pos[i2][j], grid_nrm[i2][j])
                v1 = p.add_vertex(grid_pos[i][j], grid_nrm[i][j])
                v2 = p.add_vertex(grid_pos[i][j2], grid_nrm[i][j2])
                v3 = p.add_vertex(grid_pos[i2][j2], grid_nrm[i2][j2])
                p.indices.extend((v0, v1, v2, v0, v2, v3))

    def add_arch(
        self,
        center: Vec3,
        yaw: float,
        span: float,
        height: float,
        thickness: float,
        mat_main: str,
        mat_accent: str,
        segments: int,
    ) -> None:
        """Sweep a two-tone arch, from a faceted orbital gate to a vaulted bridge."""
        radius = span * 0.5
        rise = height * 0.30
        spring = height - rise

        def world(x, y, z=0):
            return v_add(center, rot_y((x, y, z), yaw))

        for sign in (-1, 1):
            x = sign * radius
            self.add_box(world(x, spring / 2), (thickness, spring, thickness), mat_main, yaw)
            for y, h in [(0.68, 1.36), (1.83, 0.26), (spring - 0.35, 0.75)]:
                self.add_box(world(x, y), (thickness * 1.25, h, thickness * 1.25), mat_accent, yaw)
            self.add_box(
                world(x - sign * thickness * 0.48, spring / 2),
                (thickness * 0.16, spring - 1, thickness * 0.38),
                mat_accent,
                yaw,
            )

        def section(i, offset, depth):
            a = math.pi * i / segments
            return world(
                (radius + offset) * math.cos(a),
                spring + (rise + offset) * math.sin(a),
                depth,
            )

        # Adjacent faces share the same end points, including on the inside
        # of a turn where a low chase camera sees the back of the arch.
        t = thickness / 2
        for i in range(segments):
            outer = self.prim(mat_accent if segments > 3 and i == segments // 2 else mat_main)
            inner = self.prim(mat_accent)
            for face in (-1, 1):
                for lo, hi, mat in [(-t, -0.64 * t, inner), (-0.64 * t, t, outer)]:
                    vertices = [
                        section(i, hi, face * t),
                        section(i + 1, hi, face * t),
                        section(i + 1, lo, face * t),
                        section(i, lo, face * t),
                    ]
                    mat.add_quad_flat(*(vertices if face > 0 else vertices[::-1]))
            outer.add_quad_flat(
                section(i, t, -t),
                section(i + 1, t, -t),
                section(i + 1, t, t),
                section(i, t, t),
            )
            inner.add_quad_flat(
                section(i, -t, t),
                section(i + 1, -t, t),
                section(i + 1, -t, -t),
                section(i, -t, -t),
            )

    def add_track_ribbon(
        self,
        points: list[Vec3],
        width: float,
        thickness: float,
        curb_width: float,
        curb_height: float,
        mat_road: str,
        mat_curb: str,
        closed: bool = True,
    ) -> None:
        """Sweep a solid road deck + left/right raised curbs along a polyline."""
        n = len(points)
        if n < 2:
            return
        half_w = width * 0.5
        ring_frames: list[tuple[Vec3, Vec3]] = []
        for i in range(n):
            if closed:
                prev_p = points[(i - 1) % n]
                next_p = points[(i + 1) % n]
            else:
                prev_p = points[max(0, i - 1)]
                next_p = points[min(n - 1, i + 1)]
            fwd = v_norm((next_p[0] - prev_p[0], 0.0, next_p[2] - prev_p[2]), (0.0, 0.0, -1.0))
            right = v_norm((-fwd[2], 0.0, fwd[0]), (1.0, 0.0, 0.0))
            ring_frames.append((points[i], right))

        road = self.prim(mat_road)
        curb = self.prim(mat_curb)
        seg_count = n if closed else n - 1

        for i in range(seg_count):
            j = (i + 1) % n
            c0, r0 = ring_frames[i]
            c1, r1 = ring_frames[j]

            l0 = v_add(c0, v_scale(r0, -half_w))
            r0p = v_add(c0, v_scale(r0, half_w))
            l1 = v_add(c1, v_scale(r1, -half_w))
            r1p = v_add(c1, v_scale(r1, half_w))

            # Top road deck (+Y)
            l0_t = (l0[0], l0[1] + thickness, l0[2])
            r0_t = (r0p[0], r0p[1] + thickness, r0p[2])
            l1_t = (l1[0], l1[1] + thickness, l1[2])
            r1_t = (r1p[0], r1p[1] + thickness, r1p[2])
            road.add_quad_flat(l0_t, r0_t, r1_t, l1_t)

            # Raised curbs along both edges
            for sign in (-1.0, 1.0):
                in_off = sign * half_w
                out_off = sign * (half_w + curb_width)
                a0 = v_add(c0, v_scale(r0, in_off))
                b0 = v_add(c0, v_scale(r0, out_off))
                a1 = v_add(c1, v_scale(r1, in_off))
                b1 = v_add(c1, v_scale(r1, out_off))

                ct_h = thickness + curb_height
                a0_t = (a0[0], a0[1] + ct_h, a0[2])
                b0_t = (b0[0], b0[1] + ct_h, b0[2])
                a1_t = (a1[0], a1[1] + ct_h, a1[2])
                b1_t = (b1[0], b1[1] + ct_h, b1[2])

                a0_b = (a0[0], a0[1], a0[2])
                b0_b = (b0[0], b0[1], b0[2])
                a1_b = (a1[0], a1[1], a1[2])
                b1_b = (b1[0], b1[1], b1[2])

                if sign > 0:
                    # Right curb
                    curb.add_quad_flat(a0_t, b0_t, b1_t, a1_t)  # top
                    curb.add_quad_flat(b0_b, b1_b, b1_t, b0_t)  # outer wall
                    curb.add_quad_flat(a1_b, a0_b, a0_t, a1_t)  # inner wall
                else:
                    # Left curb
                    curb.add_quad_flat(b0_t, a0_t, a1_t, b1_t)  # top
                    curb.add_quad_flat(b1_b, b0_b, b0_t, b1_t)  # outer wall
                    curb.add_quad_flat(a0_b, a1_b, a1_t, a0_t)  # inner wall

    def add_tube_spline(
        self,
        control_points: list[Vec3],
        radius: float,
        radial_segs: int,
        mat_rail: str,
        mat_pillar: str | None = None,
    ) -> None:
        """Sweep a glowing tubular grind rail along a smooth open Catmull-Rom spline."""
        pts = sample_open_spline(control_points, subdivs=6)
        n = len(pts)
        if n < 2:
            return
        p = self.prim(mat_rail)
        rings_p: list[list[Vec3]] = []
        rings_n: list[list[Vec3]] = []
        up_ref: Vec3 = (0.0, 1.0, 0.0)

        for i in range(n):
            prev_p = pts[max(0, i - 1)]
            next_p = pts[min(n - 1, i + 1)]
            tang = v_norm(v_sub(next_p, prev_p), (0.0, 0.0, -1.0))
            side = v_cross(tang, up_ref)
            if v_len(side) < 1e-4:
                side = v_cross(tang, (1.0, 0.0, 0.0))
            side = v_norm(side)
            up = v_norm(v_cross(side, tang))

            rp: list[Vec3] = []
            rn: list[Vec3] = []
            for k in range(radial_segs):
                ang = (k / radial_segs) * math.tau
                ca, sa = math.cos(ang), math.sin(ang)
                nrm = v_norm(v_add(v_scale(side, ca), v_scale(up, sa)))
                rp.append(v_add(pts[i], v_scale(nrm, radius)))
                rn.append(nrm)
            rings_p.append(rp)
            rings_n.append(rn)

        for i in range(n - 1):
            for k in range(radial_segs):
                k2 = (k + 1) % radial_segs
                v0 = p.add_vertex(rings_p[i][k], rings_n[i][k])
                v1 = p.add_vertex(rings_p[i + 1][k], rings_n[i + 1][k])
                v2 = p.add_vertex(rings_p[i + 1][k2], rings_n[i + 1][k2])
                v3 = p.add_vertex(rings_p[i][k2], rings_n[i][k2])
                p.indices.extend((v0, v1, v2, v0, v2, v3))

        # Support stanchions at control points so rails visually connect to the terrain
        if mat_pillar:
            for cp in control_points:
                if cp[1] > 0.6:
                    self.add_cylinder(
                        (cp[0], 0.0, cp[2]),
                        radius * 0.9,
                        radius * 0.55,
                        cp[1] - radius * 0.5,
                        8,
                        mat_pillar,
                    )

    def add_boost_pad(self, size: Vec3, mat_pad: str, mat_frame: str) -> None:
        sx, sy, sz = size
        self.add_box((0.0, 0.0, 0.0), (sx, sy, sz), mat_frame)
        self.add_box((0.0, sy * 0.25, 0.0), (sx * 0.82, sy * 0.8, sz * 0.86), mat_pad)
        # Raised luminous chevron bars
        bar_count = 3
        along_z = sz >= sx
        for k in range(bar_count):
            frac = (k - 1) * 0.26
            if along_z:
                self.add_box((0.0, sy * 0.62, sz * frac), (sx * 0.62, sy * 0.35, sz * 0.12), mat_pad)
            else:
                self.add_box((sx * frac, sy * 0.62, 0.0), (sx * 0.12, sy * 0.35, sz * 0.62), mat_pad)

    def add_ring_bowl(
        self,
        center: Vec3,
        inner_r: float,
        outer_r: float,
        rim_h: float,
        segments: int,
        mat_outer: str,
        mat_inner: str,
    ) -> None:
        """Build an open amphitheater / crater rim ring around `center`."""
        cx, cy, cz = center
        mid_r = (inner_r + outer_r) * 0.52
        outer_p = self.prim(mat_outer)
        inner_p = self.prim(mat_inner)
        for i in range(segments):
            a0 = (i / segments) * math.tau
            a1 = ((i + 1) / segments) * math.tau
            c0, s0 = math.cos(a0), math.sin(a0)
            c1, s1 = math.cos(a1), math.sin(a1)

            in0 = (cx + c0 * inner_r, cy, cz + s0 * inner_r)
            in1 = (cx + c1 * inner_r, cy, cz + s1 * inner_r)
            top_in0 = (cx + c0 * (mid_r - 1.8), cy + rim_h, cz + s0 * (mid_r - 1.8))
            top_in1 = (cx + c1 * (mid_r - 1.8), cy + rim_h, cz + s1 * (mid_r - 1.8))
            top_out0 = (cx + c0 * (mid_r + 1.8), cy + rim_h, cz + s0 * (mid_r + 1.8))
            top_out1 = (cx + c1 * (mid_r + 1.8), cy + rim_h, cz + s1 * (mid_r + 1.8))
            out0 = (cx + c0 * outer_r, cy, cz + s0 * outer_r)
            out1 = (cx + c1 * outer_r, cy, cz + s1 * outer_r)

            # Inner sloped wall facing inward
            inner_p.add_quad_flat(in0, in1, top_in1, top_in0)
            # Top ridge
            outer_p.add_quad_flat(top_in0, top_in1, top_out1, top_out0)
            # Outer sloped wall facing outward
            outer_p.add_quad_flat(out1, out0, top_out0, top_out1)


# ---------------------------------------------------------------------------
# Strict glTF 2.0 Binary (.glb) Builder
# ---------------------------------------------------------------------------


class GltfBuilder:
    def __init__(self, scene_name: str) -> None:
        self.scene_name = scene_name
        self.materials: list[dict[str, Any]] = []
        self.material_index: dict[str, int] = {}
        self.meshes: list[dict[str, Any]] = []
        self.nodes: list[dict[str, Any]] = []
        self.accessors: list[dict[str, Any]] = []
        self.buffer_views: list[dict[str, Any]] = []
        self.bin_data = bytearray()
        self.root_children: list[int] = []

    def add_material(
        self,
        name: str,
        srgb_color: tuple[float, float, float] | list[float],
        roughness: float = 0.7,
        metallic: float = 0.0,
        emissive: tuple[float, float, float] | None = None,
        double_sided: bool = False,
    ) -> int:
        if name in self.material_index:
            return self.material_index[name]
        mat: dict[str, Any] = {
            "name": name,
            "pbrMetallicRoughness": {
                "baseColorFactor": srgb_to_linear(srgb_color),
                "metallicFactor": round(max(0.0, min(1.0, metallic)), 4),
                "roughnessFactor": round(max(0.04, min(1.0, roughness)), 4),
            },
        }
        if emissive is not None:
            mat["emissiveFactor"] = clamp01_rgb(emissive)
        if double_sided:
            mat["doubleSided"] = True
        idx = len(self.materials)
        self.materials.append(mat)
        self.material_index[name] = idx
        return idx

    def _align_bin(self) -> None:
        rem = len(self.bin_data) % 4
        if rem:
            self.bin_data.extend(b"\x00" * (4 - rem))

    def _add_buffer_view(self, raw: bytes, target: int) -> int:
        self._align_bin()
        offset = len(self.bin_data)
        self.bin_data.extend(raw)
        bv_idx = len(self.buffer_views)
        self.buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": offset,
                "byteLength": len(raw),
                "target": target,
            }
        )
        return bv_idx

    def _add_vec3_accessor(self, vecs: list[Vec3], compute_bounds: bool) -> int:
        raw = bytearray()
        min_v = [float("inf"), float("inf"), float("inf")]
        max_v = [float("-inf"), float("-inf"), float("-inf")]
        for x, y, z in vecs:
            raw.extend(struct.pack("<fff", x, y, z))
            if compute_bounds:
                if x < min_v[0]:
                    min_v[0] = x
                if y < min_v[1]:
                    min_v[1] = y
                if z < min_v[2]:
                    min_v[2] = z
                if x > max_v[0]:
                    max_v[0] = x
                if y > max_v[1]:
                    max_v[1] = y
                if z > max_v[2]:
                    max_v[2] = z
        bv_idx = self._add_buffer_view(bytes(raw), target=34962)  # ARRAY_BUFFER
        acc: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": 5126,  # FLOAT
            "count": len(vecs),
            "type": "VEC3",
        }
        if compute_bounds:
            acc["min"] = [round(v, 6) for v in min_v]
            acc["max"] = [round(v, 6) for v in max_v]
        idx = len(self.accessors)
        self.accessors.append(acc)
        return idx

    def _add_index_accessor(self, indices: list[int]) -> int:
        raw = struct.pack(f"<{len(indices)}I", *indices)
        bv_idx = self._add_buffer_view(raw, target=34963)  # ELEMENT_ARRAY_BUFFER
        acc = {
            "bufferView": bv_idx,
            "componentType": 5125,  # UNSIGNED_INT
            "count": len(indices),
            "type": "SCALAR",
        }
        idx = len(self.accessors)
        self.accessors.append(acc)
        return idx

    def add_mesh_node(
        self,
        name: str,
        builder: MeshBuilder,
        translation: Vec3 | None = None,
        rotation: tuple[float, float, float, float] | None = None,
        extras: dict[str, Any] | None = None,
    ) -> int:
        gltf_prims: list[dict[str, Any]] = []
        for mat_name, pbuf in builder.primitives.items():
            if not pbuf.indices:
                continue
            if mat_name not in self.material_index:
                raise KeyError(f"Material '{mat_name}' was not registered before mesh '{name}'")
            pos_acc = self._add_vec3_accessor(pbuf.positions, compute_bounds=True)
            nrm_acc = self._add_vec3_accessor(pbuf.normals, compute_bounds=False)
            idx_acc = self._add_index_accessor(pbuf.indices)
            gltf_prims.append(
                {
                    "attributes": {
                        "POSITION": pos_acc,
                        "NORMAL": nrm_acc,
                    },
                    "indices": idx_acc,
                    "material": self.material_index[mat_name],
                    "mode": 4,  # TRIANGLES
                }
            )
        if not gltf_prims:
            raise ValueError(f"Mesh node '{name}' has no geometry")
        mesh_idx = len(self.meshes)
        self.meshes.append({"name": f"{name}_Mesh", "primitives": gltf_prims})

        node: dict[str, Any] = {"name": name, "mesh": mesh_idx}
        if translation is not None:
            node["translation"] = [round(v, 5) for v in translation]
        if rotation is not None:
            node["rotation"] = [round(v, 6) for v in rotation]
        if extras is not None:
            node["extras"] = extras
        node_idx = len(self.nodes)
        self.nodes.append(node)
        self.root_children.append(node_idx)
        return node_idx

    def add_empty_node(
        self,
        name: str,
        translation: Vec3,
        rotation: tuple[float, float, float, float] | None = None,
        extras: dict[str, Any] | None = None,
    ) -> int:
        node: dict[str, Any] = {
            "name": name,
            "translation": [round(v, 5) for v in translation],
        }
        if rotation is not None:
            node["rotation"] = [round(v, 6) for v in rotation]
        if extras is not None:
            node["extras"] = extras
        node_idx = len(self.nodes)
        self.nodes.append(node)
        self.root_children.append(node_idx)
        return node_idx

    def build_glb(self) -> bytes:
        self._align_bin()
        root_idx = len(self.nodes)
        self.nodes.append(
            {
                "name": self.scene_name,
                "children": self.root_children,
            }
        )
        gltf_doc: dict[str, Any] = {
            "asset": {
                "version": "2.0",
                "generator": "Starstride Map Generator",
            },
            "scene": 0,
            "scenes": [
                {
                    "name": self.scene_name,
                    "nodes": [root_idx],
                }
            ],
            "nodes": self.nodes,
            "meshes": self.meshes,
            "materials": self.materials,
            "accessors": self.accessors,
            "bufferViews": self.buffer_views,
            "buffers": [
                {
                    "byteLength": len(self.bin_data),
                }
            ],
        }

        json_bytes = json.dumps(gltf_doc, separators=(",", ":")).encode("utf-8")
        json_pad = (4 - (len(json_bytes) % 4)) % 4
        json_chunk = json_bytes + (b" " * json_pad)

        bin_chunk = bytes(self.bin_data)
        assert len(bin_chunk) % 4 == 0

        total_length = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
        header = struct.pack("<4sII", b"glTF", 2, total_length)
        json_header = struct.pack("<I4s", len(json_chunk), b"JSON")
        bin_header = struct.pack("<I4s", len(bin_chunk), b"BIN\x00")
        return header + json_header + json_chunk + bin_header + bin_chunk


# ---------------------------------------------------------------------------
# Common Gameplay Node Population (Driven directly from tracks.json)
# ---------------------------------------------------------------------------


def infer_ramp_slope_dir(ramp: dict[str, Any], tangent_hint: Vec3 | None = None) -> str:
    sx, _, sz = ramp["size"]
    if tangent_hint is not None:
        tx, _, tz = tangent_hint
        if abs(tx) > abs(tz):
            return "+X" if tx >= 0 else "-X"
        return "+Z" if tz >= 0 else "-Z"
    return "-Z" if sz >= sx else "+X"


def nearest_spline_tangent(pos: Vec3, spline: list[Vec3]) -> Vec3:
    best_i = 0
    best_d2 = float("inf")
    for i, pt in enumerate(spline):
        dx = pt[0] - pos[0]
        dz = pt[2] - pos[2]
        d2 = dx * dx + dz * dz
        if d2 < best_d2:
            best_d2 = d2
            best_i = i
    prev_p = spline[(best_i - 1) % len(spline)]
    next_p = spline[(best_i + 1) % len(spline)]
    return v_norm((next_p[0] - prev_p[0], 0.0, next_p[2] - prev_p[2]), (0.0, 0.0, -1.0))


def add_circuit(gltf, track):
    cfg = json.loads((ASSETS_DIR / "data/circuit.json").read_text())
    route, _ = circuit_route(track, cfg)
    deck = MeshBuilder()
    deck.add_track_ribbon(
        route,
        2 * cfg["half_width"],
        0.2,
        cfg["curb_width"],
        cfg["curb_mesh_height"],
        "Track",
        "TrackCurb",
    )
    gltf.add_mesh_node("Collider_Track_Main", deck)
    return route, cfg["half_width"] + cfg["curb_width"]


def add_gateway(gltf, route, curb, name, anchor, height, thickness, main, accent, segments):
    """Set both feet just outside the actual curbs, normal to the bend."""
    p = min(route, key=lambda v: (v[0] - anchor[0]) ** 2 + (v[2] - anchor[2]) ** 2)
    tangent = nearest_spline_tangent(p, route)
    yaw = math.atan2(-tangent[0], -tangent[2])
    arch = MeshBuilder()
    span = 2 * (curb + 0.50 * thickness)
    arch.add_arch((p[0], 0, p[2]), yaw, span, height, thickness, main, accent, segments)
    gltf.add_mesh_node(name, arch)


def deck_chevrons(mesh, width, length, heading, low, high, material):
    """Three broad forward arrows, following the incline of a pad or jump."""

    def point(side, depth):
        pos = (side * width, low + (high - low) * depth, length * (0.5 - depth))
        return rot_y(pos, heading)

    for i in range(3):
        d = 0.08 + 0.265 * i
        for side in (-0.35, 0):
            a = d if side < 0 else d + 0.13
            b = d + 0.13 if side < 0 else d
            mesh.prim(material).add_quad_flat(
                point(side, a),
                point(side + 0.35, b),
                point(side + 0.35, b + 0.105),
                point(side, a + 0.105),
            )


def circuit_pad(gltf, mesh, pad, track):
    """Direction is the tangent in race order, including clockwise courses."""
    sx, sy, sz = pad["size"]
    x, _, z = pad["position"]
    px, _, pz = track["spawn"]
    yaw = math.radians(track["spawn_yaw_deg"])
    winding = math.copysign(1, pz * math.sin(yaw) - px * math.cos(yaw))
    if abs(x) >= abs(z):
        heading = math.pi if winding * x > 0 else 0
        w, length = sx, sz
    else:
        heading = math.copysign(math.pi / 2, winding * z)
        w, length = sz, sx
    gltf.add_material("PadGlass", (0.06, 0.24, 0.60), metallic=0.15, roughness=0.29)
    gltf.add_material("PadArrow", (0.60, 1, 1), emissive=(0.22, 0.94, 1.0))
    mesh.add_box((0, 0, 0), (sx, sy, sz), "BoostPadFrame")
    mesh.add_box((0, sy * 0.42, 0), (w * 0.94, sy * 0.4, length * 0.96), "BoostPadGlow", heading)
    mesh.add_box((0, sy * 0.60, 0), (w * 0.81, sy * 0.36, length * 0.9), "PadGlass", heading)
    deck_chevrons(mesh, w, length, heading, sy * 0.92, sy * 0.92, "PadArrow")


def add_common_gameplay_nodes(
    gltf: GltfBuilder,
    track: dict[str, Any],
    spline: list[Vec3] | None,
    ramp_dirs: list[str] | None = None,
) -> None:
    # Spawn_01 (exact translation & yaw quaternion matching HoverKinematics)
    yaw_rad = math.radians(float(track["spawn_yaw_deg"]))
    spawn_rot = (0.0, math.sin(yaw_rad * 0.5), 0.0, math.cos(yaw_rad * 0.5))
    gltf.add_empty_node(
        "Spawn_01",
        tuple(track["spawn"]),
        rotation=spawn_rot,
        extras={"spawn_yaw_deg": track["spawn_yaw_deg"]},
    )

    # BoostPad_* nodes
    for idx, pad in enumerate(track.get("boost_pads", []), start=1):
        mb = MeshBuilder()
        if track["mode"] == "air_ride":
            circuit_pad(gltf, mb, pad, track)
        else:
            mb.add_boost_pad(tuple(pad["size"]), "BoostPadGlow", "BoostPadFrame")
        gltf.add_mesh_node(
            f"BoostPad_{idx:02d}",
            mb,
            translation=tuple(pad["position"]),
            extras={"impulse": pad["impulse"], "size": pad["size"]},
        )

    # Ramp_* nodes
    for idx, ramp in enumerate(track.get("ramps", []), start=1):
        mb = MeshBuilder()
        rotation = None
        if track["mode"] == "air_ride" and "takeoff" in ramp:
            x, z = ramp["takeoff"]["forward"]
            # Rotate the finished wedge and arrows together around the takeoff center.
            gltf.add_material("JumpArrow", (1, 0.92, 0.34), emissive=(1, 0.59, 0.06))
            sx, sy, sz = ramp["size"]
            w = sz if abs(x) > abs(z) else sx
            length = 2 * ramp["takeoff"]["lip"]
            mb.add_wedge_ramp((w, sy, length), "RampBody", "RampTrim")
            low = -sy / 2 + min(0.28, sy * 0.14)
            deck_chevrons(mb, w, length, 0.0, low + 0.04, sy / 2 + 0.04, "JumpArrow")
            half = math.atan2(-x, -z) * 0.5
            rotation = (0, math.sin(half), 0, math.cos(half))
        else:
            if ramp_dirs is not None and idx - 1 < len(ramp_dirs):
                sdir = ramp_dirs[idx - 1]
            elif spline is not None:
                tang = nearest_spline_tangent(tuple(ramp["position"]), spline)
                sdir = infer_ramp_slope_dir(ramp, tang)
            else:
                sdir = infer_ramp_slope_dir(ramp)
            mb.add_wedge_ramp(tuple(ramp["size"]), "RampBody", "RampTrim", slope_dir=sdir)
        gltf.add_mesh_node(
            f"Ramp_{idx:02d}",
            mb,
            translation=tuple(ramp["position"]),
            rotation=rotation,
            extras={"launch_velocity": ramp["launch_velocity"], "size": ramp["size"]},
        )

    # Rail_* nodes
    for idx, rail in enumerate(track.get("rails", []), start=1):
        pts = [tuple(p) for p in rail["points"]]
        mb = MeshBuilder()
        # Magnetic rails float above the racing line. A solid stanchion here
        # would run straight through the pads, ramps and riders beneath it.
        circuit = track["mode"] == "air_ride"
        mb.add_tube_spline(
            pts,
            radius=0.31 if circuit else 0.38,
            radial_segs=10,
            mat_rail="RailGlow",
            mat_pillar=None if circuit else "RailPillar",
        )
        if circuit:
            for x, y, z in (pts[0], pts[-1]):
                mb.add_cylinder((x, y - 0.49, z), 0.0, 0.51, 0.49, 6, "RampTrim", cap_top=False)
                mb.add_cylinder((x, y, z), 0.51, 0.0, 0.35, 6, "RailGlow", cap_bottom=False)
        gltf.add_mesh_node(
            f"Rail_{idx:02d}_{rail['id']}",
            mb,
            extras={"rail_id": rail["id"], "points": rail["points"]},
        )

    # PatchSpawn_* nodes (+ ground parking pads for machine_pad spawns)
    machine_pad_idx = 0
    for idx, item in enumerate(track.get("item_spawns", []), start=1):
        cat = item["category"]
        pos = tuple(item["position"])
        gltf.add_empty_node(
            f"PatchSpawn_{idx:02d}_{cat}",
            pos,
            extras={"category": cat},
        )
        if cat == "machine_pad":
            machine_pad_idx += 1
            pad_mb = MeshBuilder()
            pad_mb.add_cylinder((pos[0], 0.0, pos[2]), 3.8, 3.5, 0.22, 16, "MachinePadBase")
            pad_mb.add_cylinder((pos[0], 0.22, pos[2]), 2.8, 2.8, 0.08, 16, "BoostPadGlow")
            gltf.add_mesh_node(f"Collider_Landmark_MachinePad_{machine_pad_idx:02d}", pad_mb)


def add_ground_slab(gltf: GltfBuilder, radius: float, mat_ground: str, thickness: float = 2.0) -> None:
    mb = MeshBuilder()
    mb.add_cylinder((0.0, -thickness, 0.0), radius, radius, thickness, 36, mat_ground)
    gltf.add_mesh_node("Collider_Ground", mb)


# ---------------------------------------------------------------------------
# Map 1: Sky Meadow Circuit
# ---------------------------------------------------------------------------


SKY_MEADOW_HILLS = [
    ((-16.0, 0.0, -16.0), 16.0, 8.5),
    ((18.0, 0.0, 18.0), 14.0, 7.2),
    ((82.0, 0.0, -40.0), 26.0, 15.0),
    ((-84.0, 0.0, -34.0), 28.0, 17.0),
    ((-78.0, 0.0, 64.0), 25.0, 14.0),
    ((76.0, 0.0, 66.0), 24.0, 13.5),
]


def build_sky_meadow(track: dict[str, Any]) -> GltfBuilder:
    g = GltfBuilder(track["id"])
    g.add_material("Ground", track["ground_color"], roughness=0.92)
    g.add_material("Track", track["track_color"], roughness=0.72)
    g.add_material("TrackCurb", (0.94, 0.90, 0.78), roughness=0.68)
    g.add_material("Stone", (0.91, 0.89, 0.84), roughness=0.76)
    g.add_material("Gold", (0.98, 0.80, 0.26), roughness=0.28, metallic=0.65, emissive=(0.45, 0.30, 0.04))
    g.add_material("HillGreen", (0.20, 0.58, 0.34), roughness=0.90)
    g.add_material("Foliage", (0.14, 0.48, 0.26), roughness=0.85)
    g.add_material("Wood", (0.45, 0.30, 0.18), roughness=0.88)
    g.add_material("BoostPadFrame", (0.16, 0.28, 0.34), roughness=0.45, metallic=0.4)
    g.add_material("BoostPadGlow", (0.14, 0.95, 0.86), roughness=0.2, emissive=(0.08, 0.75, 0.68))
    g.add_material("RampBody", (0.96, 0.52, 0.20), roughness=0.48)
    g.add_material("RampTrim", (1.0, 0.82, 0.28), roughness=0.25, emissive=(0.75, 0.45, 0.08))
    g.add_material("RailGlow", (0.35, 0.88, 1.0), roughness=0.2, metallic=0.35, emissive=(0.18, 0.62, 0.88))
    g.add_material("RailPillar", (0.80, 0.78, 0.72), roughness=0.65)
    g.add_material("MachinePadBase", (0.78, 0.78, 0.82), roughness=0.5)

    add_ground_slab(g, radius=145.0, mat_ground="Ground")

    spline, curb = add_circuit(g, track)

    # Central Sunspire Bell Tower + floating gold halo
    spire_mb = MeshBuilder()
    spire_mb.add_cylinder((0.0, 0.0, 0.0), 8.0, 6.2, 4.0, 12, "Stone")
    spire_mb.add_cylinder((0.0, 4.0, 0.0), 5.4, 4.2, 22.0, 16, "Stone")
    spire_mb.add_cylinder((0.0, 26.0, 0.0), 5.0, 0.4, 8.5, 12, "Gold")
    spire_mb.add_torus((0.0, 24.5, 0.0), 6.8, 0.65, 24, 10, "Gold")
    g.add_mesh_node("Collider_Landmark_Sunspire", spire_mb)

    # The south arch spans the camera path after a boosted rail jump.
    for suffix, pos, height in [
        ("Start", (48, 0, 14), 16),
        ("North", (-4, 0, -62), 17),
        ("South", (16, 0, 60), 22),
    ]:
        add_gateway(
            g,
            spline,
            curb,
            f"Collider_Landmark_Arch_{suffix}",
            pos,
            height,
            2.2,
            "Stone",
            "Gold",
            15,
        )

    # Rolling emerald meadow hills + cypress groves framing the circuit
    for idx, (pos, rad, h) in enumerate(SKY_MEADOW_HILLS, start=1):
        hmb = MeshBuilder()
        hmb.add_dome(pos, rad, h, stacks=5, slices=14, mat="HillGreen")
        # Pair of stylized pine trees on each outer hill
        for dx, dz in ((-rad * 0.35, rad * 0.2), (rad * 0.3, -rad * 0.25)):
            tx, tz = pos[0] + dx, pos[2] + dz
            ty = h * 0.62
            hmb.add_cylinder((tx, ty, tz), 0.6, 0.45, 2.8, 6, "Wood")
            hmb.add_cylinder((tx, ty + 2.4, tz), 2.8, 0.2, 6.2, 8, "Foliage")
        g.add_mesh_node(f"Collider_Landmark_Hill_{idx:02d}", hmb)

    add_common_gameplay_nodes(g, track, spline)
    return g


# ---------------------------------------------------------------------------
# Map 2: Ember Caldera
# ---------------------------------------------------------------------------


def build_ember_caldera(track: dict[str, Any]) -> GltfBuilder:
    g = GltfBuilder(track["id"])
    g.add_material("Ground", track["ground_color"], roughness=0.94)
    g.add_material("Track", track["track_color"], roughness=0.55, metallic=0.18)
    g.add_material("TrackCurb", (0.92, 0.36, 0.10), roughness=0.45, emissive=(0.55, 0.16, 0.02))
    g.add_material("Basalt", (0.18, 0.16, 0.20), roughness=0.86)
    g.add_material("Obsidian", (0.12, 0.10, 0.15), roughness=0.38, metallic=0.35)
    g.add_material("Lava", (1.0, 0.34, 0.05), roughness=0.25, emissive=(0.95, 0.28, 0.02))
    g.add_material("BoostPadFrame", (0.20, 0.16, 0.18), roughness=0.5, metallic=0.45)
    g.add_material("BoostPadGlow", (1.0, 0.64, 0.12), roughness=0.2, emissive=(0.95, 0.46, 0.04))
    g.add_material("RampBody", (0.34, 0.22, 0.20), roughness=0.55)
    g.add_material("RampTrim", (1.0, 0.42, 0.08), roughness=0.22, emissive=(0.92, 0.30, 0.04))
    g.add_material("RailGlow", (1.0, 0.56, 0.14), roughness=0.22, metallic=0.3, emissive=(0.88, 0.38, 0.04))
    g.add_material("RailPillar", (0.20, 0.18, 0.22), roughness=0.75)
    g.add_material("MachinePadBase", (0.26, 0.24, 0.28), roughness=0.55)

    add_ground_slab(g, radius=160.0, mat_ground="Ground")

    spline, curb = add_circuit(g, track)

    # Central molten lava lake + jagged volcanic caldera core
    volcano_mb = MeshBuilder()
    volcano_mb.add_cylinder((0.0, 0.02, 0.0), 42.0, 42.0, 0.12, 28, "Lava")
    volcano_mb.add_ring_bowl((0.0, 0.0, 0.0), 34.0, 45.0, 5.5, 24, "Basalt", "Obsidian")
    volcano_mb.add_cylinder((0.0, 0.0, 0.0), 22.0, 10.5, 24.0, 10, "Basalt", smooth_sides=False)
    volcano_mb.add_cylinder((0.0, 23.6, 0.0), 9.6, 9.6, 0.8, 10, "Lava")
    volcano_mb.add_torus((0.0, 27.5, 0.0), 12.5, 0.75, 24, 8, "Lava", tilt_x=0.18)
    g.add_mesh_node("Collider_Landmark_VolcanoCore", volcano_mb)

    for suffix, pos in [("South", (0, 0, 68)), ("West", (-70, 0, -14))]:
        add_gateway(
            g,
            spline,
            curb,
            f"Collider_Landmark_ForgeArch_{suffix}",
            pos,
            21,
            2.4,
            "Obsidian",
            "Lava",
            7,
        )

    # Hexagonal Basalt Canyon Pillars ringing the outer volcanic crater
    pillars = [
        (-98.0, 46.0, 9.0, 28.0),
        (-102.0, -10.0, 11.0, 34.0),
        (-86.0, -68.0, 10.0, 30.0),
        (-28.0, -100.0, 12.0, 36.0),
        (42.0, -96.0, 10.5, 32.0),
        (96.0, -52.0, 11.0, 34.0),
        (102.0, 16.0, 9.5, 29.0),
        (82.0, 74.0, 10.0, 26.0),
    ]
    for idx, (px, pz, rad, h) in enumerate(pillars, start=1):
        pmb = MeshBuilder()
        pmb.add_cylinder((px, 0.0, pz), rad, rad * 0.65, h, 6, "Basalt", smooth_sides=False)
        pmb.add_cylinder((px + rad * 0.7, 0.0, pz - rad * 0.4), rad * 0.55, rad * 0.42, h * 0.68, 6, "Obsidian", smooth_sides=False)
        g.add_mesh_node(f"Collider_Landmark_BasaltPillar_{idx:02d}", pmb)

    add_common_gameplay_nodes(g, track, spline)
    return g


# ---------------------------------------------------------------------------
# Map 3: Glacier Drift
# ---------------------------------------------------------------------------


def build_glacier_drift(track: dict[str, Any]) -> GltfBuilder:
    g = GltfBuilder(track["id"])
    g.add_material("Ground", track["ground_color"], roughness=0.88)
    g.add_material("Track", track["track_color"], roughness=0.22, metallic=0.10)
    g.add_material("TrackCurb", (0.94, 0.98, 1.0), roughness=0.40)
    g.add_material("GlacierIce", (0.42, 0.78, 0.96), roughness=0.18, metallic=0.15)
    g.add_material("CrystalGlow", (0.48, 0.92, 1.0), roughness=0.15, emissive=(0.24, 0.68, 0.85))
    g.add_material("SnowPeak", (0.93, 0.96, 1.0), roughness=0.82)
    g.add_material("AlpineRock", (0.44, 0.52, 0.62), roughness=0.86)
    g.add_material("BoostPadFrame", (0.24, 0.36, 0.48), roughness=0.35, metallic=0.35)
    g.add_material("BoostPadGlow", (0.25, 0.96, 1.0), roughness=0.16, emissive=(0.15, 0.78, 0.92))
    g.add_material("RampBody", (0.34, 0.68, 0.90), roughness=0.25)
    g.add_material("RampTrim", (0.68, 0.96, 1.0), roughness=0.18, emissive=(0.35, 0.82, 0.95))
    g.add_material("RailGlow", (0.55, 0.95, 1.0), roughness=0.16, metallic=0.25, emissive=(0.26, 0.72, 0.92))
    g.add_material("RailPillar", (0.72, 0.86, 0.96), roughness=0.42)
    g.add_material("MachinePadBase", (0.74, 0.84, 0.92), roughness=0.45)

    add_ground_slab(g, radius=160.0, mat_ground="Ground")

    spline, curb = add_circuit(g, track)

    # Central Faceted Ice Spire + Aurora Halo
    spire_mb = MeshBuilder()
    spire_mb.add_cylinder((0.0, 0.0, 0.0), 16.0, 9.0, 6.0, 7, "AlpineRock", smooth_sides=False)
    spire_mb.add_cylinder((0.0, 6.0, 0.0), 8.2, 0.5, 29.0, 6, "GlacierIce", smooth_sides=False)
    spire_mb.add_cylinder((11.0, 0.0, 6.0), 5.0, 0.3, 17.0, 5, "CrystalGlow", smooth_sides=False)
    spire_mb.add_cylinder((-10.0, 0.0, -7.0), 5.5, 0.3, 19.0, 5, "GlacierIce", smooth_sides=False)
    spire_mb.add_torus((0.0, 26.0, 0.0), 10.0, 0.55, 24, 8, "CrystalGlow", tilt_z=0.22)
    g.add_mesh_node("Collider_Landmark_IceSpire", spire_mb)

    for idx, tz in enumerate([24, 10, -4, -18, -32], start=1):
        add_gateway(
            g,
            spline,
            curb,
            f"Collider_Landmark_CrystalArch_{idx:02d}",
            (62, 0, tz),
            21,
            2.0,
            "GlacierIce",
            "CrystalGlow",
            9,
        )

    # Alpine Glacier Mountain Peaks around perimeter
    peaks = [
        (-95.0, -48.0, 24.0, 34.0),
        (-92.0, 48.0, 22.0, 30.0),
        (-12.0, 106.0, 26.0, 36.0),
        (96.0, 62.0, 22.0, 32.0),
        (98.0, -42.0, 25.0, 38.0),
        (20.0, -104.0, 24.0, 35.0),
    ]
    for idx, (px, pz, rad, h) in enumerate(peaks, start=1):
        pmb = MeshBuilder()
        pmb.add_cylinder((px, 0.0, pz), rad, rad * 0.42, h * 0.55, 6, "AlpineRock", smooth_sides=False)
        pmb.add_cylinder((px, h * 0.55, pz), rad * 0.42, 0.6, h * 0.45, 6, "SnowPeak", smooth_sides=False)
        g.add_mesh_node(f"Collider_Landmark_GlacierPeak_{idx:02d}", pmb)

    add_common_gameplay_nodes(g, track, spline)
    return g


# ---------------------------------------------------------------------------
# Map 4: Nebula Railpark
# ---------------------------------------------------------------------------


def build_nebula_rails(track: dict[str, Any]) -> GltfBuilder:
    g = GltfBuilder(track["id"])
    g.add_material("Ground", track["ground_color"], roughness=0.82)
    g.add_material("Track", track["track_color"], roughness=0.35, metallic=0.45)
    g.add_material("TrackCurb", (0.20, 0.88, 1.0), roughness=0.22, emissive=(0.12, 0.68, 0.90))
    g.add_material("DeckMetal", (0.16, 0.15, 0.30), roughness=0.38, metallic=0.60)
    g.add_material("NeonCyan", (0.15, 0.95, 1.0), roughness=0.18, emissive=(0.10, 0.82, 0.98))
    g.add_material("NeonMagenta", (0.96, 0.24, 0.82), roughness=0.18, emissive=(0.88, 0.16, 0.72))
    g.add_material("StarGold", (1.0, 0.86, 0.34), roughness=0.22, emissive=(0.85, 0.65, 0.15))
    g.add_material("BoostPadFrame", (0.14, 0.12, 0.28), roughness=0.35, metallic=0.65)
    g.add_material("BoostPadGlow", (0.18, 0.96, 1.0), roughness=0.15, emissive=(0.12, 0.85, 0.98))
    g.add_material("RampBody", (0.24, 0.18, 0.46), roughness=0.38, metallic=0.45)
    g.add_material("RampTrim", (0.96, 0.28, 0.84), roughness=0.20, emissive=(0.86, 0.20, 0.74))
    g.add_material("RailGlow", (0.98, 0.36, 0.88), roughness=0.15, metallic=0.3, emissive=(0.90, 0.24, 0.78))
    g.add_material("RailPillar", (0.26, 0.24, 0.46), roughness=0.45, metallic=0.55)
    g.add_material("MachinePadBase", (0.22, 0.20, 0.40), roughness=0.4, metallic=0.5)

    add_ground_slab(g, radius=165.0, mat_ground="Ground")

    spline, curb = add_circuit(g, track)

    # Central Floating Cosmic Astrolabe Core
    core_mb = MeshBuilder()
    core_mb.add_cylinder((0.0, 0.0, 0.0), 10.0, 7.0, 3.5, 8, "DeckMetal")
    core_mb.add_dome((0.0, 15.0, 0.0), 7.5, 7.5, 5, 14, "StarGold")
    core_mb.add_torus((0.0, 18.0, 0.0), 13.5, 0.65, 28, 8, "NeonCyan", tilt_x=0.45)
    core_mb.add_torus((0.0, 18.0, 0.0), 16.5, 0.65, 28, 8, "NeonMagenta", tilt_z=-0.52)
    core_mb.add_torus((0.0, 18.0, 0.0), 20.0, 0.55, 32, 8, "StarGold", tilt_x=-0.22, tilt_z=0.30)
    g.add_mesh_node("Collider_Landmark_NebulaCore", core_mb)

    # 4 Cardinal Elevated Orbital Sky Platforms
    decks = [
        ("Collider_Landmark_SkyPlatform_South", (0.0, 0.0, 64.0), 16.0),
        ("Collider_Landmark_SkyPlatform_East", (66.0, 0.0, 0.0), 16.0),
        ("Collider_Landmark_SkyPlatform_North", (0.0, 0.0, -66.0), 17.0),
        ("Collider_Landmark_SkyPlatform_West", (-66.0, 0.0, 0.0), 16.0),
    ]
    for name, (dx, _, dz), rad in decks:
        dmb = MeshBuilder()
        dmb.add_cylinder((dx, 0.0, dz), rad, rad, 0.22, 8, "DeckMetal")
        # Outer glowing beacon spires flanking each deck
        nx, nz = v_norm((dx, 0.0, dz), (0.0, 0.0, 1.0))[0], v_norm((dx, 0.0, dz), (0.0, 0.0, 1.0))[2]
        bx, bz = dx + nx * (rad + 7.0), dz + nz * (rad + 7.0)
        dmb.add_cylinder((bx, 0.0, bz), 3.4, 1.2, 22.0, 6, "DeckMetal", smooth_sides=False)
        dmb.add_torus((bx, 18.0, bz), 3.8, 0.42, 16, 6, "NeonCyan")
        g.add_mesh_node(name, dmb)

    for idx, pad in enumerate(track.get("boost_pads", []), start=1):
        glow = "NeonCyan" if idx % 2 == 1 else "NeonMagenta"
        add_gateway(
            g,
            spline,
            curb,
            f"Collider_Landmark_BoostGate_{idx:02d}",
            pad["position"],
            22,
            1.7,
            "DeckMetal",
            glow,
            3,
        )

    add_common_gameplay_nodes(g, track, spline)
    return g


# ---------------------------------------------------------------------------
# Map 5: Sunport Trial (City Trial Open Sandbox Island)
# ---------------------------------------------------------------------------


def build_sunport_city(track: dict[str, Any]) -> GltfBuilder:
    g = GltfBuilder(track["id"])
    g.add_material("Ground", track["ground_color"], roughness=0.90)
    g.add_material("OceanWater", (0.10, 0.56, 0.84), roughness=0.18, metallic=0.12)
    g.add_material("Track", track["track_color"], roughness=0.72)
    g.add_material("TrackCurb", (0.90, 0.88, 0.82), roughness=0.68)
    g.add_material("PlazaStone", (0.92, 0.90, 0.85), roughness=0.60)
    g.add_material("GlassBlue", (0.36, 0.74, 0.94), roughness=0.15, metallic=0.35)
    g.add_material("Gold", (0.98, 0.80, 0.24), roughness=0.26, metallic=0.65, emissive=(0.42, 0.28, 0.04))
    g.add_material("WoodDeck", (0.56, 0.39, 0.24), roughness=0.84)
    g.add_material("ContainerRed", (0.86, 0.24, 0.22), roughness=0.58)
    g.add_material("ContainerBlue", (0.18, 0.46, 0.84), roughness=0.58)
    g.add_material("ContainerYellow", (0.94, 0.76, 0.16), roughness=0.55)
    g.add_material("Concrete", (0.64, 0.66, 0.69), roughness=0.78)
    g.add_material("CraterRock", (0.48, 0.40, 0.34), roughness=0.90)
    g.add_material("CraterInner", (0.34, 0.28, 0.25), roughness=0.92)
    g.add_material("ParkGrass", (0.22, 0.68, 0.36), roughness=0.88)
    g.add_material("Foliage", (0.15, 0.52, 0.25), roughness=0.85)
    g.add_material("DomeMetal", (0.82, 0.86, 0.92), roughness=0.32, metallic=0.55)
    g.add_material("DomeGlow", (0.20, 0.92, 1.0), roughness=0.20, emissive=(0.12, 0.72, 0.88))
    g.add_material("BoostPadFrame", (0.22, 0.28, 0.34), roughness=0.45, metallic=0.4)
    g.add_material("BoostPadGlow", (0.14, 0.95, 0.86), roughness=0.18, emissive=(0.10, 0.78, 0.70))
    g.add_material("RampBody", (0.96, 0.50, 0.18), roughness=0.46)
    g.add_material("RampTrim", (1.0, 0.84, 0.26), roughness=0.22, emissive=(0.78, 0.48, 0.08))
    g.add_material("RailGlow", (0.22, 0.90, 1.0), roughness=0.18, metallic=0.30, emissive=(0.14, 0.66, 0.86))
    g.add_material("RailPillar", (0.72, 0.74, 0.78), roughness=0.60)
    g.add_material("MachinePadBase", (0.78, 0.80, 0.84), roughness=0.48)

    # Island terrain + surrounding turquoise ocean apron
    ground_mb = MeshBuilder()
    ground_mb.add_cylinder((0.0, -2.0, 0.0), 132.0, 130.0, 2.0, 40, "Ground")
    ground_mb.add_cylinder((0.0, -2.6, 0.0), 190.0, 190.0, 2.0, 40, "OceanWater")
    g.add_mesh_node("Collider_Ground", ground_mb)

    # Urban Boulevard Ring + 4 Cardinal Avenues + Central Roundabout
    road_mb = MeshBuilder()
    ring_pts: list[Vec3] = [
        (math.cos(i / 24.0 * math.tau) * 62.0, 0.0, math.sin(i / 24.0 * math.tau) * 62.0)
        for i in range(24)
    ]
    road_mb.add_track_ribbon(ring_pts, width=13.0, thickness=0.14, curb_width=0.9, curb_height=0.22, mat_road="Track", mat_curb="TrackCurb", closed=True)
    # Cardinal boulevards
    road_mb.add_box((0.0, 0.07, 0.0), (14.0, 0.14, 176.0), "Track")
    road_mb.add_box((0.0, 0.07, 0.0), (168.0, 0.14, 14.0), "Track")
    # Central roundabout plaza apron
    road_mb.add_cylinder((0.0, 0.0, 0.0), 28.0, 28.0, 0.16, 28, "PlazaStone")
    g.add_mesh_node("Collider_Track_Boulevards", road_mb)

    # 1. Central Plaza Tower (0, 0, 0)
    plaza_mb = MeshBuilder()
    plaza_mb.add_cylinder((0.0, 0.0, 0.0), 11.5, 9.5, 4.5, 16, "PlazaStone")
    plaza_mb.add_cylinder((0.0, 4.5, 0.0), 6.5, 5.2, 28.0, 16, "PlazaStone")
    plaza_mb.add_cylinder((0.0, 12.0, 0.0), 6.8, 6.8, 4.0, 16, "GlassBlue")
    plaza_mb.add_cylinder((0.0, 22.0, 0.0), 6.2, 6.2, 4.0, 16, "GlassBlue")
    plaza_mb.add_cylinder((0.0, 32.5, 0.0), 8.2, 7.6, 3.2, 16, "GlassBlue")
    plaza_mb.add_cylinder((0.0, 35.7, 0.0), 5.4, 0.4, 10.5, 12, "Gold")
    plaza_mb.add_torus((0.0, 34.0, 0.0), 10.2, 0.7, 24, 8, "Gold")
    g.add_mesh_node("Collider_Landmark_CentralPlazaTower", plaza_mb)

    # 2. Coastal Docks (0, 0, 96)
    docks_mb = MeshBuilder()
    # Main boardwalk & 3 piers extending into South Bay
    docks_mb.add_box((0.0, 0.35, 96.0), (76.0, 0.7, 20.0), "WoodDeck")
    for px in (-26.0, 0.0, 26.0):
        docks_mb.add_box((px, 0.35, 114.0), (11.0, 0.7, 22.0), "WoodDeck")
    # Shipping containers
    docks_mb.add_box((-28.0, 2.2, 92.0), (10.0, 3.6, 4.4), "ContainerRed")
    docks_mb.add_box((-28.0, 5.8, 92.0), (9.6, 3.6, 4.2), "ContainerYellow")
    docks_mb.add_box((26.0, 2.2, 92.0), (10.0, 3.6, 4.4), "ContainerBlue")
    docks_mb.add_box((26.0, 2.2, 98.0), (10.0, 3.6, 4.4), "ContainerRed")
    # Coastal Lighthouse on east pier
    docks_mb.add_cylinder((34.0, 0.7, 106.0), 4.2, 3.4, 7.0, 12, "PlazaStone")
    docks_mb.add_cylinder((34.0, 7.7, 106.0), 3.4, 2.7, 7.0, 12, "ContainerRed")
    docks_mb.add_cylinder((34.0, 14.7, 106.0), 2.7, 2.2, 5.5, 12, "PlazaStone")
    docks_mb.add_cylinder((34.0, 20.2, 106.0), 2.5, 2.5, 3.0, 12, "Gold")
    docks_mb.add_cylinder((34.0, 23.2, 106.0), 2.8, 0.2, 3.5, 12, "ContainerRed")
    g.add_mesh_node("Collider_Landmark_CoastalDocks", docks_mb)

    # 3. Sky Launch Dome (0, 0, -92)
    dome_mb = MeshBuilder()
    dome_mb.add_cylinder((0.0, 0.0, -92.0), 26.0, 24.5, 3.0, 20, "DomeMetal")
    dome_mb.add_dome((0.0, 3.0, -92.0), 22.0, 18.0, 6, 16, "GlassBlue", faceted=True)
    dome_mb.add_torus((0.0, 12.0, -92.0), 22.4, 0.8, 24, 8, "DomeGlow")
    dome_mb.add_torus((0.0, 22.5, -92.0), 8.5, 0.65, 20, 8, "DomeGlow")
    for sx in (-16.0, 16.0):
        dome_mb.add_cylinder((sx, 0.0, -76.0), 2.2, 1.4, 16.0, 8, "DomeMetal")
        dome_mb.add_torus((sx, 15.5, -76.0), 2.4, 0.4, 14, 6, "DomeGlow")
    g.add_mesh_node("Collider_Landmark_SkyLaunchDome", dome_mb)

    # 4. Crater Bowl (-86, 0, -14)
    crater_mb = MeshBuilder()
    crater_mb.add_ring_bowl((-86.0, 0.0, -14.0), 22.0, 36.0, 11.0, 24, "CraterRock", "CraterInner")
    crater_mb.add_cylinder((-86.0, 0.0, -14.0), 22.0, 22.0, 0.14, 24, "CraterInner")
    # Dramatic crater boulders on rim
    for ang in (0.4, 1.9, 3.6, 5.1):
        bx = -86.0 + math.cos(ang) * 31.0
        bz = -14.0 + math.sin(ang) * 31.0
        crater_mb.add_cylinder((bx, 8.0, bz), 4.5, 2.2, 7.5, 6, "CraterRock", smooth_sides=False)
    g.add_mesh_node("Collider_Landmark_CraterBowl", crater_mb)

    # 5. Emerald Park (86, 0, -18)
    park_mb = MeshBuilder()
    park_mb.add_dome((86.0, 0.0, -18.0), 26.0, 4.2, 4, 16, "ParkGrass")
    # Marble Gazebo Pavilion
    park_mb.add_cylinder((86.0, 4.0, -18.0), 7.5, 7.5, 0.8, 12, "PlazaStone")
    for i in range(6):
        ang = (i / 6.0) * math.tau
        px = 86.0 + math.cos(ang) * 5.8
        pz = -18.0 + math.sin(ang) * 5.8
        park_mb.add_cylinder((px, 4.8, pz), 0.55, 0.48, 6.2, 8, "PlazaStone")
    park_mb.add_dome((86.0, 11.0, -18.0), 7.6, 4.4, 4, 12, "Gold")
    # Stylized Emerald Park Grove
    trees = [
        (72.0, -34.0), (98.0, -36.0), (104.0, -14.0),
        (98.0, 2.0), (72.0, 0.0), (76.0, -24.0),
    ]
    for tx, tz in trees:
        park_mb.add_cylinder((tx, 0.0, tz), 0.75, 0.55, 4.5, 6, "WoodDeck")
        park_mb.add_dome((tx, 4.2, tz), 3.8, 5.5, 4, 8, "Foliage")
    g.add_mesh_node("Collider_Landmark_EmeraldPark", park_mb)

    # 6. Multi-Level Parking Deck (72, 0, 64)
    deck_mb = MeshBuilder()
    cx, cz = 72.0, 64.0
    deck_w, deck_d = 30.0, 24.0
    floor_heights = [0.4, 6.0, 11.6]
    for fy in floor_heights:
        deck_mb.add_box((cx, fy, cz), (deck_w, 0.8, deck_d), "Concrete")
        # Low perimeter safety curbs on upper decks
        if fy > 1.0:
            deck_mb.add_box((cx, fy + 0.9, cz + deck_d * 0.5 - 0.35), (deck_w, 1.0, 0.7), "PlazaStone")
            deck_mb.add_box((cx, fy + 0.9, cz - deck_d * 0.5 + 0.35), (deck_w, 1.0, 0.7), "PlazaStone")
            deck_mb.add_box((cx + deck_w * 0.5 - 0.35, fy + 0.9, cz), (0.7, 1.0, deck_d), "PlazaStone")
    # Support columns
    for sx in (-12.5, 0.0, 12.5):
        for sz in (-9.5, 9.5):
            deck_mb.add_box((cx + sx, 6.0, cz + sz), (1.4, 11.4, 1.4), "Concrete")
    # Rooftop beacon sign
    deck_mb.add_box((cx + 10.0, 14.2, cz + 9.0), (6.0, 4.2, 1.2), "ContainerYellow")
    g.add_mesh_node("Collider_Landmark_ParkingDeck", deck_mb)

    # Explicit City Trial ramp directions so each launch points into scenic open space!
    ramp_dirs = [
        "+Z",  # Sky Launch Dome Mega Ramp -> fires South across Central Plaza!
        "-Z",  # Coastal Docks Pier Jump -> fires North into city
        "+X",  # Crater Bowl Rim Ejector -> fires East out of crater
        "-Z",  # Parking Deck Ramp -> fires North toward Emerald Park
        "-Z",  # Emerald Park Vista Ramp
        "+X",  # West Boulevard Kicker
    ]
    add_common_gameplay_nodes(g, track, spline=None, ramp_dirs=ramp_dirs)
    return g


# ---------------------------------------------------------------------------
# Strict glTF 2.0 .glb Validator
# ---------------------------------------------------------------------------


def validate_glb(glb_path: Path, track: dict[str, Any]) -> dict[str, Any]:
    data = glb_path.read_bytes()
    if len(data) < 20:
        raise AssertionError(f"{glb_path}: file too small ({len(data)} bytes)")
    if len(data) % 4 != 0:
        raise AssertionError(f"{glb_path}: file length {len(data)} not 4-byte aligned")

    magic, version, declared_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise AssertionError(f"{glb_path}: invalid GLB magic {magic!r}")
    if version != 2:
        raise AssertionError(f"{glb_path}: expected glTF version 2, got {version}")
    if declared_len != len(data):
        raise AssertionError(f"{glb_path}: declared length {declared_len} != actual {len(data)}")

    # Chunk 0: JSON
    json_len, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON" or json_len % 4 != 0:
        raise AssertionError(f"{glb_path}: invalid JSON chunk header ({json_type!r}, {json_len})")
    json_start = 20
    json_end = json_start + json_len
    doc = json.loads(data[json_start:json_end].decode("utf-8"))

    # Chunk 1: BIN
    bin_len, bin_type = struct.unpack_from("<I4s", data, json_end)
    if bin_type != b"BIN\x00" or bin_len % 4 != 0:
        raise AssertionError(f"{glb_path}: invalid BIN chunk header ({bin_type!r}, {bin_len})")
    bin_start = json_end + 8
    bin_end = bin_start + bin_len
    if bin_end != len(data):
        raise AssertionError(f"{glb_path}: trailing bytes after BIN chunk")
    bin_bytes = data[bin_start:bin_end]

    # Top-level checks
    if doc.get("asset", {}).get("version") != "2.0":
        raise AssertionError(f"{glb_path}: asset.version != '2.0'")
    buffers = doc.get("buffers", [])
    if len(buffers) != 1 or buffers[0]["byteLength"] > len(bin_bytes):
        raise AssertionError(f"{glb_path}: invalid buffers declaration")

    buffer_views = doc.get("bufferViews", [])
    accessors = doc.get("accessors", [])
    meshes = doc.get("meshes", [])
    nodes = doc.get("nodes", [])
    materials = doc.get("materials", [])

    if not meshes or not nodes or not materials:
        raise AssertionError(f"{glb_path}: empty meshes/nodes/materials")

    # Validate bufferViews and accessors + check POSITION min/max & NORMAL unit lengths
    total_tris = 0
    for m in meshes:
        for prim in m["primitives"]:
            attrs = prim["attributes"]
            pos_acc = accessors[attrs["POSITION"]]
            nrm_acc = accessors[attrs["NORMAL"]]
            idx_acc = accessors[prim["indices"]]

            if pos_acc["count"] != nrm_acc["count"] or pos_acc["count"] == 0:
                raise AssertionError(f"{glb_path}: POSITION/NORMAL count mismatch")
            if "min" not in pos_acc or "max" not in pos_acc:
                raise AssertionError(f"{glb_path}: POSITION accessor missing min/max")
            if idx_acc["count"] % 3 != 0:
                raise AssertionError(f"{glb_path}: triangle index count not multiple of 3")
            total_tris += idx_acc["count"] // 3

            # Verify POSITION bounds
            pbv = buffer_views[pos_acc["bufferView"]]
            p_off = pbv["byteOffset"] + pos_acc.get("byteOffset", 0)
            p_vals = struct.unpack_from(f"<{pos_acc['count'] * 3}f", bin_bytes, p_off)
            for axis in range(3):
                axis_vals = p_vals[axis::3]
                lo, hi = min(axis_vals), max(axis_vals)
                if any(not math.isfinite(v) for v in axis_vals):
                    raise AssertionError(f"{glb_path}: non-finite POSITION value")
                if abs(lo - pos_acc["min"][axis]) > 1e-4 or abs(hi - pos_acc["max"][axis]) > 1e-4:
                    raise AssertionError(f"{glb_path}: POSITION min/max mismatch on axis {axis}")

            # Verify NORMAL unit length
            nbv = buffer_views[nrm_acc["bufferView"]]
            n_off = nbv["byteOffset"] + nrm_acc.get("byteOffset", 0)
            n_vals = struct.unpack_from(f"<{nrm_acc['count'] * 3}f", bin_bytes, n_off)
            for k in range(0, len(n_vals), 3):
                l = math.sqrt(n_vals[k] ** 2 + n_vals[k + 1] ** 2 + n_vals[k + 2] ** 2)
                if not math.isfinite(l) or abs(l - 1.0) > 1e-3:
                    raise AssertionError(f"{glb_path}: non-normalized NORMAL (len={l})")

            # Verify indices in range
            ibv = buffer_views[idx_acc["bufferView"]]
            i_off = ibv["byteOffset"] + idx_acc.get("byteOffset", 0)
            i_vals = struct.unpack_from(f"<{idx_acc['count']}I", bin_bytes, i_off)
            if max(i_vals) >= pos_acc["count"]:
                raise AssertionError(f"{glb_path}: index out of vertex bounds")

    # Verify required Blender/Bevy node naming conventions
    node_names = [n.get("name", "") for n in nodes]
    required_prefixes = [
        "Collider_Ground",
        "Collider_Track_",
        "Collider_Landmark_",
        "BoostPad_",
        "Ramp_",
        "Rail_",
        "Spawn_01",
        "PatchSpawn_",
    ]
    for prefix in required_prefixes:
        if not any(name == prefix or name.startswith(prefix) for name in node_names):
            raise AssertionError(f"{glb_path}: missing required node prefix '{prefix}'")

    # Verify gameplay node counts match tracks.json
    boost_nodes = [n for n in node_names if n.startswith("BoostPad_")]
    ramp_nodes = [n for n in node_names if n.startswith("Ramp_")]
    rail_nodes = [n for n in node_names if n.startswith("Rail_")]
    patch_nodes = [n for n in node_names if n.startswith("PatchSpawn_")]
    assert len(boost_nodes) == len(track["boost_pads"]), f"{glb_path}: BoostPad count mismatch"
    assert len(ramp_nodes) == len(track["ramps"]), f"{glb_path}: Ramp count mismatch"
    assert len(rail_nodes) == len(track.get("rails", [])), f"{glb_path}: Rail count mismatch"
    assert len(patch_nodes) == len(track.get("item_spawns", [])), f"{glb_path}: PatchSpawn count mismatch"

    return {
        "id": track["id"],
        "path": str(glb_path.relative_to(REPO_ROOT)),
        "bytes": len(data),
        "nodes": len(nodes),
        "meshes": len(meshes),
        "materials": len(materials),
        "triangles": total_tris,
    }


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------


BUILDERS = {
    "sky_meadow": build_sky_meadow,
    "ember_caldera": build_ember_caldera,
    "glacier_drift": build_glacier_drift,
    "nebula_rails": build_nebula_rails,
    "sunport_city": build_sunport_city,
}


def main() -> int:
    if not TRACKS_JSON.exists():
        print(f"ERROR: missing {TRACKS_JSON}", file=sys.stderr)
        return 1

    catalog = json.loads(TRACKS_JSON.read_text(encoding="utf-8"))
    tracks = catalog.get("tracks", [])
    if not tracks:
        print("ERROR: tracks.json defines no tracks", file=sys.stderr)
        return 1

    summaries: list[dict[str, Any]] = []
    for track in tracks:
        tid = track["id"]
        if tid not in BUILDERS:
            print(f"ERROR: no map builder registered for track id '{tid}'", file=sys.stderr)
            return 1
        out_path = ASSETS_DIR / track["model"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        gltf = BUILDERS[tid](track)
        glb_bytes = gltf.build_glb()
        out_path.write_bytes(glb_bytes)
        info = validate_glb(out_path, track)
        summaries.append(info)
        print(
            f"[OK] {info['id']:14s} -> {info['path']} "
            f"({info['bytes']:,} B | {info['nodes']} nodes | {info['meshes']} meshes | "
            f"{info['materials']} mats | {info['triangles']:,} tris)"
        )

    print(f"\nGenerated and validated {len(summaries)} glTF 2.0 map scenes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
