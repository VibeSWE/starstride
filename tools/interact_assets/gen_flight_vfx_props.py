"""Generate Starstride arcade flight VFX props with Blender 5.2 headless.

Coordinate convention: Blender +Y exports as Bevy -Z (forward), Blender +Z
exports as Bevy +Y (up), and Blender +X exports as Bevy +X (right).

Outputs:
  - assets/models/interact/glide_wind_rings.glb
  - assets/models/interact/stall_sparks.glb
"""

import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"
TAU = math.tau


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(name, color, metallic=0.12, roughness=0.2, glow=2.0):
    mat = bpy.data.materials.new(name)
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    rgba = (*color, 1.0)
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Emission Color"].default_value = rgba
    bsdf.inputs["Emission Strength"].default_value = glow
    return mat


def create_solid(name, verts, faces, mats, face_mats=None, smooth=False):
    """Create a watertight mesh object with consistently outward-facing normals."""
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    for mat in mats:
        data.materials.append(mat)
    if face_mats is not None:
        for poly, mat_idx in zip(data.polygons, face_mats):
            poly.material_index = mat_idx

    bm = bmesh.new()
    bm.from_mesh(data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(data)
    bm.free()

    for poly in data.polygons:
        poly.use_smooth = smooth
    data.update()

    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return obj


def closed_ring_ribbon(
    name,
    segments,
    rx,
    rz,
    y_center,
    sweep_y,
    wave_y,
    width_fwd,
    width_aft,
    radial_thick,
    twist_rad,
    mats,
    strip_mats,
):
    """Build a closed 3-sided aerodynamic blade ring wrapping the flight axis (Y)."""
    verts = []
    faces = []
    face_mats = []
    k = 3  # Sharp outer edge + upper-inner bevel + lower-inner bevel

    for i in range(segments):
        a = TAU * i / segments
        ca, sa = math.cos(a), math.sin(a)
        # Forward crown & belly sweep back toward wingtips for an aerodynamic slipstream arc.
        y_off = y_center + sweep_y * (sa * sa - ca * ca) + wave_y * math.sin(2.0 * a)
        center = Vector((rx * ca, y_off, rz * sa))

        # Local outward radial and tangent vectors in X-Z plane.
        outward = Vector((ca / rx, 0.0, sa / rz)).normalized()
        forward = Vector((0.0, 1.0, 0.0))

        # Slight banking twist along the azimuth for lively airflow read.
        bank = twist_rad * math.sin(a)
        cb, sb = math.cos(bank), math.sin(bank)
        r_dir = outward * cb + forward * sb
        f_dir = forward * cb - outward * sb

        # 3-vertex airfoil cross-section: outer razor ridge, inner front edge, inner rear edge.
        p_outer = center + r_dir * radial_thick
        p_front = center - r_dir * (radial_thick * 0.55) + f_dir * width_fwd
        p_back = center - r_dir * (radial_thick * 0.55) - f_dir * width_aft
        verts.extend([p_outer, p_front, p_back])

    for i in range(segments):
        nxt = (i + 1) % segments
        for j in range(k):
            jn = (j + 1) % k
            v0 = i * k + j
            v1 = i * k + jn
            v2 = nxt * k + jn
            v3 = nxt * k + j
            faces.append((v0, v1, v2, v3))
            face_mats.append(strip_mats[j])

    return create_solid(name, verts, faces, mats, face_mats, smooth=True)


def tapered_ribbon_arc(name, points, widths, thicks, mat):
    """Build a closed, double-pointed 3-sided slipstream vortex ribbon along a 3D curve."""
    assert len(points) >= 4
    verts = [points[0]]  # Leading tip
    rings = []

    for idx in range(1, len(points) - 1):
        p = points[idx]
        tangent = (points[idx + 1] - points[idx - 1]).normalized()
        radial = Vector((p.x, 0.0, p.z))
        if radial.length < 1e-4:
            radial = Vector((1.0, 0.0, 0.0))
        else:
            radial.normalize()
        side = tangent.cross(radial)
        if side.length < 1e-4:
            side = Vector((0.0, 0.0, 1.0))
        else:
            side.normalize()
        normal = side.cross(tangent).normalized()

        w = widths[idx]
        h = thicks[idx]
        base = len(verts)
        verts.extend(
            [
                p + normal * h,
                p + side * w - normal * (h * 0.4),
                p - side * w - normal * (h * 0.4),
            ]
        )
        rings.append(base)

    tail_idx = len(verts)
    verts.append(points[-1])

    faces = []
    # Leading pointed cap
    r0 = rings[0]
    for j in range(3):
        jn = (j + 1) % 3
        faces.append((0, r0 + jn, r0 + j))

    # Intermediate ribbon quads
    for r_idx in range(len(rings) - 1):
        a = rings[r_idx]
        b = rings[r_idx + 1]
        for j in range(3):
            jn = (j + 1) % 3
            faces.append((a + j, a + jn, b + jn, b + j))

    # Trailing pointed cap
    rl = rings[-1]
    for j in range(3):
        jn = (j + 1) % 3
        faces.append((tail_idx, rl + j, rl + jn))

    return create_solid(name, verts, faces, [mat], smooth=True)


def solid_chevron(name, center, rot_euler, half_w, sweep, chord, thick, mat):
    """Build a crisp 24-tri watertight 3D arcade V-chevron pointing along local +Y."""
    x_mid = half_w * 0.70
    y_mid = -sweep * 0.68

    def diamond(x, y_base, scale):
        c = chord * scale
        t = thick * scale
        return [
            Vector((x, y_base + c * 0.62, 0.0)),  # Front edge
            Vector((x, y_base + c * 0.08, +t)),  # Top ridge
            Vector((x, y_base - c * 0.38, 0.0)),  # Back edge
            Vector((x, y_base + c * 0.08, -t)),  # Bottom keel
        ]

    left_tip = Vector((-half_w, -sweep, 0.0))
    right_tip = Vector((+half_w, -sweep, 0.0))
    local_verts = (
        [left_tip]
        + diamond(-x_mid, y_mid, 0.78)
        + diamond(0.0, 0.0, 1.0)
        + diamond(+x_mid, y_mid, 0.78)
        + [right_tip]
    )

    xform = Matrix.Translation(Vector(center)) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
    verts = [xform @ v for v in local_verts]

    # Station indices: 0 = left_tip, 1..4 = mid_L, 5..8 = center, 9..12 = mid_R, 13 = right_tip
    faces = []
    for j in range(4):
        jn = (j + 1) % 4
        faces.append((0, 1 + jn, 1 + j))
        faces.append((1 + j, 1 + jn, 5 + jn, 5 + j))
        faces.append((5 + j, 5 + jn, 9 + jn, 9 + j))
        faces.append((13, 9 + j, 9 + jn))

    return create_solid(name, verts, faces, [mat], smooth=False)


def kinked_spark_shard(name, base_pos, direction, length, radius, kink_vec, mat):
    """Build a 16-tri jagged lightning/crystal spark shard radiating outward."""
    d = Vector(direction).normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u = d.cross(ref).normalized()
    v = d.cross(u).normalized()

    p0 = Vector(base_pos)
    p1 = p0 + d * (length * 0.24)
    p2 = p0 + d * (length * 0.62) + Vector(kink_vec)
    p3 = p0 + d * length

    def ring4(center, r, angle_off):
        pts = []
        for i in range(4):
            a = angle_off + i * (TAU / 4.0)
            pts.append(center + (u * math.cos(a) + v * math.sin(a)) * r)
        return pts

    verts = [p0] + ring4(p1, radius, 0.0) + ring4(p2, radius * 0.62, math.pi / 4.0) + [p3]
    faces = []
    for j in range(4):
        jn = (j + 1) % 4
        faces.append((0, 1 + jn, 1 + j))
        faces.append((1 + j, 1 + jn, 5 + jn, 5 + j))
        faces.append((9, 5 + j, 5 + jn))

    return create_solid(name, verts, faces, [mat], smooth=False)


def ember_diamond(name, center, direction, half_len, radius, mat):
    """Build an 8-tri stretched bipyramid ember spark."""
    d = Vector(direction).normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u = d.cross(ref).normalized()
    v = d.cross(u).normalized()
    c = Vector(center)

    verts = [c - d * half_len]
    for i in range(4):
        a = i * (TAU / 4.0)
        verts.append(c + (u * math.cos(a) + v * math.sin(a)) * radius)
    verts.append(c + d * half_len)

    faces = []
    for j in range(4):
        jn = (j + 1) % 4
        faces.append((0, 1 + jn, 1 + j))
        faces.append((5, 1 + j, 1 + jn))

    return create_solid(name, verts, faces, [mat], smooth=False)


def build_glide_wind_rings():
    """Dual swept sky-cyan slipstream wind-ribbon rings + trailing airflow chevrons (~3.2 m wide)."""
    reset_scene()

    cyan_core = make_material("SlipstreamCyan", (0.14, 0.88, 1.0), metallic=0.10, roughness=0.18, glow=2.6)
    ice_edge = make_material("AeroIceEdge", (0.76, 0.98, 1.0), metallic=0.14, roughness=0.14, glow=3.2)
    azure_wake = make_material("AzureWake", (0.04, 0.56, 0.98), metallic=0.12, roughness=0.22, glow=2.0)

    # Primary front slipstream ring: exact outer width ~3.20 m (rx=1.54 + radial_thick=0.06).
    closed_ring_ribbon(
        name="FrontSlipstreamRing",
        segments=28,
        rx=1.54,
        rz=0.84,
        y_center=0.52,
        sweep_y=0.28,
        wave_y=0.06,
        width_fwd=0.22,
        width_aft=0.20,
        radial_thick=0.06,
        twist_rad=0.16,
        mats=[ice_edge, cyan_core],
        strip_mats=[0, 1, 1],
    )

    # Secondary aft slipstream ring: slightly tighter, staggered rearward for layered depth.
    closed_ring_ribbon(
        name="AftSlipstreamRing",
        segments=24,
        rx=1.28,
        rz=0.68,
        y_center=-0.20,
        sweep_y=0.22,
        wave_y=-0.05,
        width_fwd=0.18,
        width_aft=0.17,
        radial_thick=0.05,
        twist_rad=-0.14,
        mats=[cyan_core, azure_wake],
        strip_mats=[0, 1, 1],
    )

    # Twin sweeping wingtip vortex ribbons curving from front ring past aft ring into the wake.
    for side in (-1.0, 1.0):
        pts = []
        widths = []
        thicks = []
        steps = 9
        for i in range(steps):
            t = i / (steps - 1)
            angle = (0.08 if side > 0 else math.pi - 0.08) + side * (0.28 * math.sin(t * math.pi))
            r_x = 1.50 - 0.36 * t + 0.06 * math.sin(t * math.pi)
            r_z = 0.78 - 0.22 * t
            y = 0.74 - 1.88 * t
            z_lift = 0.16 * math.sin(t * math.pi) - 0.08 * t
            pts.append(Vector((r_x * math.cos(angle), y, r_z * math.sin(angle) + z_lift)))
            env = math.sin(t * math.pi) ** 0.75
            widths.append(0.11 * env)
            thicks.append(0.036 * env)
        tapered_ribbon_arc(f"WingtipVortex_{'R' if side > 0 else 'L'}", pts, widths, thicks, ice_edge)

    # Dorsal & ventral centerline slipstream streaks bridging both rings.
    for sign, label in ((1.0, "Top"), (-1.0, "Bottom")):
        pts = []
        widths = []
        thicks = []
        steps = 7
        for i in range(steps):
            t = i / (steps - 1)
            y = 0.88 - 1.78 * t
            z = sign * (0.86 - 0.22 * t + 0.05 * math.sin(t * math.pi))
            x = sign * 0.12 * math.sin(t * TAU * 0.5)
            pts.append(Vector((x, y, z)))
            env = math.sin(t * math.pi) ** 0.8
            widths.append(0.085 * env)
            thicks.append(0.028 * env)
        tapered_ribbon_arc(f"CenterStreak_{label}", pts, widths, thicks, cyan_core)

    # Six trailing 3D airflow chevrons pointing forward (+Y) in staggered slipstream formation.
    chevron_specs = [
        # (name, center, rot_euler, half_w, sweep, chord, thick, mat)
        ("WakeChevronTop", (0.0, -0.76, 0.54), (math.radians(-8), 0.0, 0.0), 0.44, 0.30, 0.18, 0.032, ice_edge),
        ("WakeChevronBot", (0.0, -1.04, -0.46), (math.radians(8), 0.0, 0.0), 0.38, 0.27, 0.16, 0.030, cyan_core),
        ("FlankChevronL", (-1.10, -0.58, 0.16), (0.0, math.radians(-26), math.radians(-8)), 0.34, 0.24, 0.15, 0.028, cyan_core),
        ("FlankChevronR", (1.10, -0.58, 0.16), (0.0, math.radians(26), math.radians(8)), 0.34, 0.24, 0.15, 0.028, cyan_core),
        ("TailChevronL", (-0.80, -1.16, -0.14), (0.0, math.radians(22), math.radians(-10)), 0.30, 0.22, 0.14, 0.026, azure_wake),
        ("TailChevronR", (0.80, -1.16, -0.14), (0.0, math.radians(-22), math.radians(10)), 0.30, 0.22, 0.14, 0.026, azure_wake),
    ]
    for name, center, rot, hw, sw, ch, th, mat in chevron_specs:
        solid_chevron(name, center, rot, hw, sw, ch, th, mat)


def build_stall_sparks():
    """Compact starburst cluster of amber-crimson warning shards & downward turbulence wedges (~2.4 m wide)."""
    reset_scene()

    spark_gold = make_material("SparkGoldCore", (1.0, 0.78, 0.14), metallic=0.10, roughness=0.16, glow=3.4)
    warn_amber = make_material("WarningAmber", (1.0, 0.36, 0.04), metallic=0.14, roughness=0.20, glow=2.6)
    stall_crimson = make_material("StallCrimson", (0.94, 0.07, 0.09), metallic=0.16, roughness=0.24, glow=2.3)

    # 8 primary jagged radial warning spark shards bursting outward to ~1.20 m radius (~2.4 m wide).
    for i in range(8):
        az = TAU * i / 8.0 + (0.14 if i % 2 else -0.06)
        elev = 0.42 if i % 2 == 0 else -0.36
        ca, sa = math.cos(az), math.sin(az)
        ce, se = math.cos(elev), math.sin(elev)
        direction = Vector((ca * ce, sa * ce, se)).normalized()

        # Keep outer radial span tightly balanced at ~1.20 m along X.
        inner_r = 0.54 if i % 2 == 0 else 0.60
        length = 0.70 if i % 2 == 0 else 0.56
        tangent = Vector((-sa, ca, 0.0))
        kink_dir = tangent * (0.075 if i % 2 == 0 else -0.07) + Vector((0.0, 0.0, 0.065 if i % 2 == 0 else -0.065))
        mat = spark_gold if i % 2 == 0 else warn_amber

        kinked_spark_shard(
            name=f"StallShard_{i}",
            base_pos=direction * inner_r,
            direction=direction,
            length=length,
            radius=0.068 if i % 2 == 0 else 0.056,
            kink_vec=kink_dir,
            mat=mat,
        )

    # 10 secondary crackling ember micro-shards orbiting the starburst shell.
    for i in range(10):
        az = TAU * (i + 0.5) / 10.0
        elev = 0.64 * math.sin(i * 1.9 + 0.4)
        r = 0.84 + 0.16 * (i % 3) * 0.5
        ca, sa = math.cos(az), math.sin(az)
        ce, se = math.cos(elev), math.sin(elev)
        pos = Vector((r * ca * ce, r * sa * ce, r * se))
        # Point slightly outward + downward to echo stalling turbulence.
        dir_vec = (pos.normalized() + Vector((0.0, 0.0, -0.35))).normalized()
        ember_diamond(
            name=f"EmberSpark_{i}",
            center=pos,
            direction=dir_vec,
            half_len=0.14 + 0.03 * (i % 2),
            radius=0.044,
            mat=spark_gold if i % 3 == 0 else warn_amber,
        )

    # 6 downward-pointing turbulence wedges (local +Y rotated to world -Z => Bevy -Y downward!).
    for i in range(6):
        az = TAU * i / 6.0 + math.radians(15.0)
        ca, sa = math.cos(az), math.sin(az)
        ring_r = 0.90 if i % 2 == 0 else 0.82
        z_pos = 0.46 if i % 2 == 0 else -0.38
        pos = Vector((ring_r * ca, ring_r * sa, z_pos))

        # Local chevron apex (+Y) pitched straight downward (-Z) with outward radial yaw facing out.
        # Euler XYZ: rot_x = -pi/2 maps local +Y -> (0, 0, -1) (downward) and local +Z -> (0, +1, 0).
        # Then rot_z aligns the face normal radially outward around the stall ring.
        rot_euler = (math.radians(-90.0), 0.0, az - math.pi / 2.0)
        solid_chevron(
            name=f"DownTurbulenceWedge_{i}",
            center=pos,
            rot_euler=rot_euler,
            half_w=0.28,
            sweep=0.22,
            chord=0.15,
            thick=0.032,
            mat=stall_crimson if i % 2 == 0 else warn_amber,
        )

    # 4 fractured stall-ring brackets (broken crimson caution arcs conveying lost lift).
    for b in range(4):
        base_az = TAU * b / 4.0 + math.radians(22.0)
        arc_span = math.radians(46.0)
        r_arc = 1.04
        z_base = 0.14 if b % 2 == 0 else -0.14
        pts = []
        widths = []
        thicks = []
        steps = 6
        for i in range(steps):
            t = i / (steps - 1)
            a = base_az + (t - 0.5) * arc_span
            # Slight downward droop across each broken arc to reinforce stall/drop.
            z = z_base - 0.16 * (t - 0.5)
            r_jit = r_arc + (0.04 if i % 2 == 1 else -0.02)
            pts.append(Vector((r_jit * math.cos(a), r_jit * math.sin(a), z)))
            env = math.sin(t * math.pi) ** 0.65
            widths.append(0.085 * env)
            thicks.append(0.032 * env)
        tapered_ribbon_arc(f"StallBracket_{b}", pts, widths, thicks, stall_crimson)


def finalize_and_export(stem, target_width_x=None):
    """Join all scene meshes into one origin-centered mesh and export as uncompressed GLB."""
    bpy.ops.object.select_all(action="SELECT")
    objs = list(bpy.context.selected_objects)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()

    obj = bpy.context.object
    obj.name = stem
    mesh = obj.data
    mesh.name = stem

    # Compute exact bounding box, recenter strictly to (0, 0, 0), and scale X if requested.
    xs = [v.co.x for v in mesh.vertices]
    ys = [v.co.y for v in mesh.vertices]
    zs = [v.co.z for v in mesh.vertices]
    center = Vector(((min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5, (min(zs) + max(zs)) * 0.5))
    scale = 1.0
    if target_width_x is not None and (max(xs) - min(xs)) > 1e-6:
        scale = target_width_x / (max(xs) - min(xs))

    for v in mesh.vertices:
        v.co = (v.co - center) * scale
    mesh.update()

    OUT.mkdir(parents=True, exist_ok=True)
    out_path = OUT / f"{stem}.glb"
    bpy.ops.export_scene.gltf(
        filepath=str(out_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_draco_mesh_compression_enable=False,
    )

    mesh.calc_loop_triangles()
    tri_count = len(mesh.loop_triangles)
    size_bytes = out_path.stat().st_size
    xs2 = [v.co.x for v in mesh.vertices]
    ys2 = [v.co.y for v in mesh.vertices]
    zs2 = [v.co.z for v in mesh.vertices]
    print(
        f"[flight_vfx] {out_path.name}: {tri_count} tris, {size_bytes} bytes, "
        f"bbox_blender=({max(xs2)-min(xs2):.2f}w x {max(ys2)-min(ys2):.2f}d x {max(zs2)-min(zs2):.2f}h)"
    )


def main():
    build_glide_wind_rings()
    finalize_and_export("glide_wind_rings", target_width_x=3.20)

    build_stall_sparks()
    finalize_and_export("stall_sparks", target_width_x=2.40)


if __name__ == "__main__":
    main()
