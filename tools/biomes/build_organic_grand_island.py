"""Build Starstride's polished, monumental 520 m Kirby Air Ride-style Grand Island.

Generates ONE continuous, organically sculpted multi-biome island mesh with rich
architectural landmarks, dense layered foliage, canyon corridors, waterfalls & lava
falls, curved terrain-draped avenues, glowing aerial Sky Boost Rings, distant horizon
clouds & sea stacks, and seamless vertex-color biome transitions — designed to feel
vibrant, vertical, and exhilarating from rider eye level and high-altitude flight.

Usage:
    blender --background --python tools/biomes/build_organic_grand_island.py
"""

import json
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_GLB = REPO_ROOT / "assets" / "models" / "tracks" / "sunport_city.glb"
OUT_MANIFEST = REPO_ROOT / "tools" / "biomes" / "grand_island_manifest.json"


# ---------------------------------------------------------------------------
# Deterministic Organic Terrain & Biome Field (glTF +Y up, 1 unit = 1 m)
# ---------------------------------------------------------------------------


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp3(a, b, t: float):
    return (lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t))


def hash2(ix: int, iz: int) -> float:
    n = (ix * 374761393 + iz * 668265263) ^ 0x5BF03635
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFFFF) / float(0x1000000)


def value_noise(x: float, z: float) -> float:
    ix = math.floor(x)
    iz = math.floor(z)
    fx = x - ix
    fz = z - iz
    ux = fx * fx * (3.0 - 2.0 * fx)
    uz = fz * fz * (3.0 - 2.0 * fz)
    return lerp(
        lerp(hash2(ix, iz), hash2(ix + 1, iz), ux),
        lerp(hash2(ix, iz + 1), hash2(ix + 1, iz + 1), ux),
        uz,
    )


def fbm(x: float, z: float, octaves: int = 4) -> float:
    total, amp, freq, norm = 0.0, 0.5, 1.0, 0.0
    for _ in range(octaves):
        total += amp * (value_noise(x * freq, z * freq) * 2.0 - 1.0)
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return total / norm


def coast_radius(theta: float) -> float:
    """Organic asymmetric Kirby Air Ride coastline with SE Harbor Cove & dramatic headlands."""
    base = 238.0
    base += 20.0 * math.sin(2.0 * theta + 0.55)
    base += 16.0 * math.cos(3.0 * theta - 0.72)
    base += 10.0 * math.sin(5.0 * theta + 1.25)
    base += 5.0 * math.cos(7.0 * theta - 0.40)

    # Natural SE Crescent Harbor Cove
    d_cove = math.atan2(math.sin(theta - 0.78), math.cos(theta - 0.78))
    cove = 66.0 * math.exp(-((d_cove / 0.34) ** 2))
    # Rocky Lighthouse headland
    d_head = math.atan2(math.sin(theta - 0.38), math.cos(theta - 0.38))
    headland = 20.0 * math.exp(-((d_head / 0.18) ** 2))
    # Dramatic SW Redrock Mesa cliff headland
    d_mesa = math.atan2(math.sin(theta - 2.38), math.cos(theta - 2.38))
    mesa_point = 18.0 * math.exp(-((d_mesa / 0.28) ** 2))
    return base - cove + headland + mesa_point


def biome_weights(x: float, z: float) -> dict[str, float]:
    """Domain-warped smooth biome blend weights — zero circular seams."""
    wx = x + 24.0 * fbm(x * 0.0085 + 3.1, z * 0.0085 - 1.7, 3)
    wz = z + 24.0 * fbm(x * 0.0085 - 5.4, z * 0.0085 + 2.9, 3)

    anchors = {
        "city": ((0.0, 0.0), 76.0, 1.40),
        "forest": ((-128.0, -108.0), 108.0, 1.08),
        "volcano": ((130.0, -112.0), 100.0, 1.10),
        "western": ((-126.0, 114.0), 108.0, 1.08),
        "harbor": ((124.0, 112.0), 102.0, 1.08),
    }
    raw = {}
    for name, ((cx, cz), sigma, bias) in anchors.items():
        d2 = (wx - cx) ** 2 + (wz - cz) ** 2
        raw[name] = bias * math.exp(-d2 / (2.0 * sigma * sigma))

    r_center = math.hypot(x, z)
    if r_center < 64.0:
        raw["city"] += 1.8 * smoothstep(64.0, 26.0, r_center)

    total = sum(raw.values()) + 1e-9
    return {k: v / total for k, v in raw.items()}


def river_distance(x: float, z: float) -> float:
    pts = [
        (-168.0, -152.0),
        (-136.0, -122.0),
        (-96.0, -92.0),
        (-66.0, -48.0),
        (-36.0, -16.0),
        (16.0, 46.0),
        (78.0, 82.0),
        (124.0, 122.0),
    ]
    best = 1e9
    for i in range(len(pts) - 1):
        ax, az = pts[i]
        bx, bz = pts[i + 1]
        vx, vz = bx - ax, bz - az
        l2 = vx * vx + vz * vz
        t = clamp(((x - ax) * vx + (z - az) * vz) / max(l2, 1e-6), 0.0, 1.0)
        best = min(best, math.hypot(x - (ax + t * vx), z - (az + t * vz)))
    return best


def terrain_height(x: float, z: float) -> float:
    """Rich, dramatic, smooth multi-biome elevation field y(x, z)."""
    r = math.hypot(x, z)
    theta = math.atan2(z, x)
    cr = coast_radius(theta)
    shore_t = smoothstep(cr + 22.0, cr - 18.0, r)
    if shore_t <= 0.001:
        return -4.5

    w = biome_weights(x, z)
    n_broad = fbm(x * 0.012, z * 0.012, 4)
    n_detail = fbm(x * 0.032 + 11.7, z * 0.032 - 4.3, 3)

    # 1. City Valley: sunlit terraced bowl framed by gently rising green hills
    city_h = 1.2 + 2.2 * n_broad + 0.4 * n_detail
    city_h = lerp(city_h, 0.5, smoothstep(58.0, 24.0, r))

    # 2. Whisperwood Forest (NW): rolling highland bluffs + mossy glades
    hill_a = 15.0 * math.exp(-(((x + 174.0) ** 2 + (z + 78.0) ** 2) / (2.0 * 38.0**2)))
    hill_b = 17.0 * math.exp(-(((x + 92.0) ** 2 + (z + 164.0) ** 2) / (2.0 * 40.0**2)))
    tree_knoll = 9.5 * math.exp(-(((x + 145.0) ** 2 + (z + 130.0) ** 2) / (2.0 * 34.0**2)))
    forest_h = 3.2 + hill_a + hill_b + tree_knoll + 4.2 * n_broad + 1.2 * n_detail
    forest_h = lerp(forest_h, 2.5, smoothstep(26.0, 12.0, math.hypot(x + 104.0, z + 72.0)))

    # 3. Magma Volcano (NE): towering 52m ribbed volcanic caldera
    vx, vz = x - 134.0, z + 118.0
    dv = math.hypot(vx, vz)
    v_ang = math.atan2(vz, vx)
    ridge_mod = 1.0 + 0.16 * math.sin(5.0 * v_ang + 0.5) + 0.09 * math.cos(8.0 * v_ang - 0.3)
    dv_eff = dv / ridge_mod
    cone = 53.0 * math.exp(-((dv_eff / 58.0) ** 2.05))
    cone_soft = cone + 1.6 * math.sin(cone * 0.5) * smoothstep(8.0, 24.0, cone)
    crater_carve = 16.5 * smoothstep(24.0, 10.5, dv)
    volcano_h = 3.0 + max(0.0, cone_soft - crater_carve) + 2.8 * n_broad * smoothstep(10.0, 75.0, dv)

    # 4. Redrock Mountain & Western Frontier (SW): dramatic canyon walls framing Frontier Town!
    def mesa_profile(dist: float, peak: float, plateau_r: float, base_r: float) -> float:
        t = smoothstep(base_r, plateau_r, dist)
        layered = t + 0.055 * math.sin(t * math.pi * 6.0) * smoothstep(0.05, 0.9, t)
        return peak * clamp(layered, 0.0, 1.0)

    m1 = mesa_profile(math.hypot((x + 166.0) * 0.90, (z - 144.0) * 1.02), 40.0, 21.0, 70.0)
    m2 = mesa_profile(math.hypot((x + 178.0) * 0.95, (z - 68.0) * 0.85), 29.0, 14.0, 46.0)
    m3 = mesa_profile(math.hypot((x + 96.0) * 0.92, (z - 174.0) * 1.12), 27.0, 13.0, 44.0)
    m4 = mesa_profile(math.hypot((x + 54.0) * 1.0, (z - 142.0) * 0.9), 18.0, 9.0, 32.0)
    western_h = 2.6 + max(m1, m2, m3, m4) + 2.5 * n_broad + 0.8 * n_detail
    # Carve dramatic Canyon Valley floor cradling Western Town & Trestle Gulch
    western_h = lerp(western_h, 2.2, smoothstep(38.0, 18.0, math.hypot(x + 94.0, z - 94.0)))
    western_h -= 5.5 * smoothstep(24.0, 8.0, math.hypot((x + 132.0) * 1.1, (z - 118.0) * 0.7)) * smoothstep(2.0, 14.0, western_h)

    # 5. Coastal Harbor (SE): crescent golden bay + dramatic rocky Lighthouse bluff
    lighthouse_bluff = 10.5 * smoothstep(36.0, 12.0, math.hypot(x - 166.0, z - 122.0))
    harbor_h = 2.0 + lighthouse_bluff + 1.6 * n_broad + 0.4 * n_detail
    harbor_h = lerp(harbor_h, -1.8, smoothstep(58.0, 24.0, math.hypot(x - 148.0, z - 156.0)))

    h = (
        w["city"] * city_h
        + w["forest"] * forest_h
        + w["volcano"] * volcano_h
        + w["western"] * western_h
        + w["harbor"] * harbor_h
    )

    # Subtle scenic coastal bluffs around outer non-cove rim
    rim_bluff = 5.5 * smoothstep(cr - 52.0, cr - 22.0, r) * (1.0 - w["harbor"] * 0.8) * smoothstep(24.0, 6.0, h)
    h += rim_bluff

    # Carve woodland river channel
    if r > 44.0 and (x < 0.0 or z > 20.0):
        rd = river_distance(x, z)
        if rd < 11.0 and h < 14.0:
            h -= 2.4 * smoothstep(11.0, 3.0, rd) * smoothstep(14.0, 4.0, h)

    return lerp(-4.5, h, shore_t)


def terrain_color(x: float, z: float, y: float, slope: float) -> tuple[float, float, float, float]:
    """Joyful, vivid Kirby Air Ride sunlit daylight terrain palette."""
    w = biome_weights(x, z)
    n = fbm(x * 0.028 + 7.2, z * 0.028 - 2.8, 3)

    c_city = (0.34, 0.84, 0.42) if math.hypot(x, z) > 40.0 else (0.95, 0.92, 0.82)
    c_forest = lerp3((0.18, 0.74, 0.30), (0.44, 0.88, 0.38), clamp(0.5 + n * 0.8, 0.0, 1.0))
    c_volcano = lerp3((0.24, 0.20, 0.25), (0.44, 0.24, 0.18), smoothstep(12.0, 42.0, y))
    band = 0.5 + 0.5 * math.sin(y * 0.78 + n * 1.4)
    c_western = lerp3((0.88, 0.44, 0.22), (0.97, 0.72, 0.36), band)
    c_harbor = lerp3((0.98, 0.89, 0.60), (0.36, 0.84, 0.44), smoothstep(3.5, 9.5, y))

    col = [0.0, 0.0, 0.0]
    for k, c in (
        ("city", c_city),
        ("forest", c_forest),
        ("volcano", c_volcano),
        ("western", c_western),
        ("harbor", c_harbor),
    ):
        for i in range(3):
            col[i] += w[k] * c[i]

    sand_t = smoothstep(2.6, -0.2, y) * (1.0 - w["volcano"] * 0.85)
    col = list(lerp3(col, (0.98, 0.90, 0.62), sand_t))

    rock_t = smoothstep(0.32, 0.68, slope)
    rock_col = lerp3((0.60, 0.56, 0.52), (0.82, 0.38, 0.20), w["western"])
    rock_col = lerp3(rock_col, (0.18, 0.15, 0.20), w["volcano"])
    col = list(lerp3(col, rock_col, rock_t * 0.60))

    dv = math.hypot(x - 134.0, z + 118.0)
    if dv < 19.0 and y > 28.0:
        col = list(lerp3(col, (1.0, 0.44, 0.06), smoothstep(19.0, 11.0, dv)))

    return (clamp(col[0], 0.0, 1.0), clamp(col[1], 0.0, 1.0), clamp(col[2], 0.0, 1.0), 1.0)


# ---------------------------------------------------------------------------
# Blender Helpers (glTF +Y up <-> Blender +Z up: B(x, -z, y))
# ---------------------------------------------------------------------------


def to_b(pos) -> Vector:
    return Vector((float(pos[0]), -float(pos[2]), float(pos[1])))


def srgb_to_lin(rgb):
    out = []
    for c in rgb:
        c = clamp(c, 0.0, 1.0)
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


MAT_CACHE: dict[str, bpy.types.Material] = {}


def get_mat(name: str, rgb, roughness=0.52, metallic=0.0, emissive=None, emit_strength=0.0):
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


def get_vcol_mat(name: str, roughness=0.82, metallic=0.0):
    if name in MAT_CACHE:
        return MAT_CACHE[name]
    mat = bpy.data.materials.new(name)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    attr = nt.nodes.new("ShaderNodeVertexColor")
    attr.layer_name = "Col"
    nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    MAT_CACHE[name] = mat
    return mat


def link_obj(obj, parent=None):
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def set_smooth(mesh):
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()


def make_mesh_obj(name: str, bm: bmesh.types.BMesh, mat, smooth=True, parent=None):
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    if smooth:
        set_smooth(mesh)
    obj = bpy.data.objects.new(name, mesh)
    if isinstance(mat, list):
        for m in mat:
            obj.data.materials.append(m)
    else:
        obj.data.materials.append(mat)
    return link_obj(obj, parent)


def add_cylinder(bm, center_gltf, r_bot, r_top, height, segs=12, rot_euler=(0, 0, 0), mat_idx=0):
    xform = Matrix.Translation(to_b(center_gltf)) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
    res = bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r_bot, radius2=r_top, depth=height, matrix=xform
    )
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_sphere(bm, center_gltf, rx, ry, rz, segs=12, rings=8, mat_idx=0):
    xform = Matrix.Translation(to_b(center_gltf)) @ Matrix.Diagonal((rx, rz, ry, 1.0))
    res = bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=1.0, matrix=xform)
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_box(bm, center_gltf, sx, sy, sz, yaw_deg=0.0, pitch_deg=0.0, mat_idx=0):
    rot = Euler((math.radians(pitch_deg), 0.0, math.radians(yaw_deg)), "XYZ").to_matrix().to_4x4()
    xform = Matrix.Translation(to_b(center_gltf)) @ rot @ Matrix.Diagonal((sx, sz, sy, 1.0))
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=xform)
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_torus(bm, center_gltf, major_r, minor_r, maj_segs=22, min_segs=8, rot_euler=(0, 0, 0), mat_idx=0):
    xform = Matrix.Translation(to_b(center_gltf)) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
    ring_verts = []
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


def add_arch(bm, start_gltf, end_gltf, peak_h, width, thickness, segs=12, mat_idx=0):
    pts = []
    for k in range(segs + 1):
        t = k / segs
        x = lerp(start_gltf[0], end_gltf[0], t)
        z = lerp(start_gltf[2], end_gltf[2], t)
        y = lerp(start_gltf[1], end_gltf[1], t) + peak_h * math.sin(t * math.pi)
        pts.append((x, y, z))
    add_ribbon(bm, pts, width=width, thickness=thickness, mat_idx=mat_idx)


def add_ribbon(bm, pts_gltf, width, thickness=0.25, mat_idx=0, closed=False):
    n = len(pts_gltf)
    if n < 2:
        return
    bpts = [to_b(p) for p in pts_gltf]
    rings = []
    for i in range(n):
        if closed:
            tang = (bpts[(i + 1) % n] - bpts[(i - 1) % n]).normalized()
        elif i == 0:
            tang = (bpts[1] - bpts[0]).normalized()
        elif i == n - 1:
            tang = (bpts[-1] - bpts[-2]).normalized()
        else:
            tang = (bpts[i + 1] - bpts[i - 1]).normalized()
        up = Vector((0.0, 0.0, 1.0))
        side = tang.cross(up)
        side = Vector((1.0, 0.0, 0.0)) if side.length < 1e-4 else side.normalized()
        hw = width * 0.5
        p = bpts[i]
        rings.append((
            bm.verts.new(p - side * hw),
            bm.verts.new(p + side * hw),
            bm.verts.new(p + side * hw - up * thickness),
            bm.verts.new(p - side * hw - up * thickness),
        ))
    count = n if closed else n - 1
    for i in range(count):
        a, b = rings[i], rings[(i + 1) % n]
        for k in range(4):
            kn = (k + 1) % 4
            f = bm.faces.new((a[k], a[kn], b[kn], b[k]))
            f.material_index = mat_idx


def catmull_rom(ctrl_pts, samples_per_seg=8, closed=False):
    n = len(ctrl_pts)
    out = []
    seg_count = n if closed else n - 1
    for i in range(seg_count):
        p0 = Vector(ctrl_pts[(i - 1) % n if closed else max(0, i - 1)])
        p1 = Vector(ctrl_pts[i % n])
        p2 = Vector(ctrl_pts[(i + 1) % n])
        p3 = Vector(ctrl_pts[(i + 2) % n if closed else min(n - 1, i + 2)])
        for s in range(samples_per_seg):
            t = s / samples_per_seg
            t2, t3 = t * t, t * t * t
            pt = 0.5 * (
                (2.0 * p1)
                + (-p0 + p2) * t
                + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
            )
            out.append((pt.x, pt.y, pt.z))
    if not closed:
        out.append(tuple(ctrl_pts[-1]))
    return out


# ---------------------------------------------------------------------------
# 1. Continuous Organic Sculpted Terrain + Ocean + Distant Sea Stacks
# ---------------------------------------------------------------------------


def build_continuous_terrain(root):
    grid_n = 116
    extent = 282.0
    step = (2.0 * extent) / grid_n

    bm = bmesh.new()
    verts = [[None] * (grid_n + 1) for _ in range(grid_n + 1)]
    heights = [[0.0] * (grid_n + 1) for _ in range(grid_n + 1)]

    for iz in range(grid_n + 1):
        z = -extent + iz * step
        for ix in range(grid_n + 1):
            x = -extent + ix * step
            y = terrain_height(x, z)
            heights[iz][ix] = y
            verts[iz][ix] = bm.verts.new(to_b((x, y, z)))

    bm.verts.ensure_lookup_table()
    for iz in range(grid_n):
        for ix in range(grid_n):
            if max(heights[iz][ix], heights[iz][ix + 1], heights[iz + 1][ix + 1], heights[iz + 1][ix]) < -4.1:
                continue
            bm.faces.new((verts[iz][ix], verts[iz][ix + 1], verts[iz + 1][ix + 1], verts[iz + 1][ix]))

    color_layer = bm.loops.layers.color.new("Col")
    bm.normal_update()
    for f in bm.faces:
        for loop in f.loops:
            v = loop.vert
            gx, gy, gz = v.co.x, v.co.z, -v.co.y
            slope = 1.0 - clamp(v.normal.z, 0.0, 1.0)
            loop[color_layer] = terrain_color(gx, gz, gy, slope)

    mesh = bpy.data.meshes.new("Collider_Ground_Island_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj = bpy.data.objects.new("Collider_Ground_Island", mesh)
    obj.data.materials.append(get_vcol_mat("IslandTerrainVCol", roughness=0.82))
    link_obj(obj, root)

    # Sparkling turquoise-to-cobalt ocean
    bm_sea = bmesh.new()
    rings, segs = 16, 64
    sea_rings = []
    for ir in range(rings + 1):
        rad = 100.0 + (480.0 - 100.0) * (ir / rings)
        ring = []
        for s in range(segs):
            th = 2.0 * math.pi * s / segs
            sx, sz = rad * math.cos(th), rad * math.sin(th)
            sy = -0.95 + 0.16 * math.sin(sx * 0.05 + sz * 0.05)
            ring.append(bm_sea.verts.new(to_b((sx, sy, sz))))
        sea_rings.append(ring)
    for ir in range(rings):
        for s in range(segs):
            sn = (s + 1) % segs
            bm_sea.faces.new((sea_rings[ir][s], sea_rings[ir + 1][s], sea_rings[ir + 1][sn], sea_rings[ir][sn]))
    sea_col = bm_sea.loops.layers.color.new("Col")
    for f in bm_sea.faces:
        for loop in f.loops:
            gx, gz = loop.vert.co.x, -loop.vert.co.y
            th = math.atan2(gz, gx)
            t = smoothstep(0.0, 150.0, max(0.0, math.hypot(gx, gz) - coast_radius(th)))
            c = lerp3((0.20, 0.88, 0.94), (0.09, 0.42, 0.80), t)
            loop[sea_col] = (c[0], c[1], c[2], 1.0)
    sea_mesh = bpy.data.meshes.new("Island_Ocean_Mesh")
    bm_sea.normal_update()
    bm_sea.to_mesh(sea_mesh)
    bm_sea.free()
    set_smooth(sea_mesh)
    sea_obj = bpy.data.objects.new("Island_Ocean", sea_mesh)
    sea_obj.data.materials.append(get_vcol_mat("OceanVCol", roughness=0.20, metallic=0.06))
    link_obj(sea_obj, root)

    # White surf foam band + offshore scenic sea-stack islets for horizon depth
    bm_foam = bmesh.new()
    foam_pts = [((coast_radius(2.0 * math.pi * s / 96) + 1.8) * math.cos(2.0 * math.pi * s / 96), -0.68, (coast_radius(2.0 * math.pi * s / 96) + 1.8) * math.sin(2.0 * math.pi * s / 96)) for s in range(96)]
    add_ribbon(bm_foam, foam_pts, width=4.6, thickness=0.08, closed=True)
    make_mesh_obj(
        "Island_ShoreFoam",
        bm_foam,
        get_mat("ShoreFoam", (0.95, 0.99, 1.0), roughness=0.4, emissive=(0.78, 0.94, 1.0), emit_strength=0.22),
        smooth=True,
        parent=root,
    )

    bm_stacks = bmesh.new()
    mat_rock = get_mat("SeaStackRock", (0.56, 0.52, 0.48), roughness=0.86)
    mat_grass = get_mat("SeaStackCap", (0.28, 0.78, 0.36), roughness=0.75)
    for k in range(12):
        ang = k * (2.0 * math.pi / 12.0) + 0.18
        dist = coast_radius(ang) + 46.0 + (k % 3) * 28.0
        sx, sz = dist * math.cos(ang), dist * math.sin(ang)
        sh = 14.0 + (k % 4) * 7.5
        sr = 8.0 + (k % 3) * 4.5
        add_cylinder(bm_stacks, (sx, sh * 0.42 - 1.5, sz), sr, sr * 0.65, sh, segs=9, mat_idx=0)
        add_sphere(bm_stacks, (sx, sh * 0.85, sz), sr * 0.75, 3.2, sr * 0.75, segs=9, rings=5, mat_idx=1)
    make_mesh_obj("Visual_OffshoreSeaStacks", bm_stacks, [mat_rock, mat_grass], smooth=True, parent=root)


# ---------------------------------------------------------------------------
# 2. Curved Flowing Roads, Elevated Skyways & River/Waterfalls
# ---------------------------------------------------------------------------


def build_flowing_roads_and_water(root):
    loop_ctrl = [
        (0.0, 0.0, 48.0),
        (-52.0, 0.0, 56.0),
        (-96.0, 0.0, 92.0),
        (-136.0, 0.0, 40.0),
        (-112.0, 0.0, -34.0),
        (-102.0, 0.0, -82.0),
        (-36.0, 0.0, -76.0),
        (48.0, 0.0, -74.0),
        (96.0, 0.0, -48.0),
        (114.0, 0.0, 26.0),
        (106.0, 0.0, 92.0),
        (56.0, 0.0, 74.0),
    ]
    bm_road = bmesh.new()
    loop_pts = [(x, max(0.3, terrain_height(x, z)) + 0.20, z) for x, _, z in catmull_rom(loop_ctrl, 8, True)]
    add_ribbon(bm_road, loop_pts, width=11.0, thickness=0.28, mat_idx=0, closed=True)
    # Center sunlit golden lane stripe along the main avenue
    stripe_pts = [(x, y + 0.08, z) for x, y, z in loop_pts]
    add_ribbon(bm_road, stripe_pts, width=1.1, thickness=0.06, mat_idx=3, closed=True)

    branches = [
        [(0.0, 0.0, 48.0), (4.0, 0.0, 22.0), (0.0, 0.0, 0.0), (-8.0, 0.0, -34.0), (-36.0, 0.0, -76.0)],
        [(-52.0, 0.0, 56.0), (-26.0, 0.0, 22.0), (0.0, 0.0, 0.0), (34.0, 0.0, -14.0), (96.0, 0.0, -48.0)],
        [(56.0, 0.0, 74.0), (34.0, 0.0, 34.0), (0.0, 0.0, 0.0)],
    ]
    for br in branches:
        pts = [(x, max(0.3, terrain_height(x, z)) + 0.21, z) for x, _, z in catmull_rom(br, 6)]
        add_ribbon(bm_road, pts, width=9.0, thickness=0.26, mat_idx=0)

    # Volcano spiral obsidian road
    volc_ctrl = [
        (96.0, 0.0, -48.0), (158.0, 0.0, -68.0), (182.0, 0.0, -118.0),
        (158.0, 0.0, -162.0), (106.0, 0.0, -152.0), (104.0, 0.0, -114.0), (122.0, 0.0, -96.0),
    ]
    volc_pts = [(x, terrain_height(x, z) + 0.25, z) for x, _, z in catmull_rom(volc_ctrl, 7)]
    add_ribbon(bm_road, volc_pts, width=8.5, thickness=0.32, mat_idx=1)

    # Western canyon switchback road
    west_ctrl = [(-96.0, 0.0, 92.0), (-130.0, 0.0, 148.0), (-174.0, 0.0, 166.0), (-182.0, 0.0, 134.0), (-166.0, 0.0, 144.0)]
    west_pts = [(x, terrain_height(x, z) + 0.25, z) for x, _, z in catmull_rom(west_ctrl, 7)]
    add_ribbon(bm_road, west_pts, width=8.0, thickness=0.30, mat_idx=2)

    make_mesh_obj(
        "Collider_Track_FlowingRoads",
        bm_road,
        [
            get_mat("RoadCreamStone", (0.91, 0.88, 0.81), roughness=0.68),
            get_mat("RoadVolcanicStone", (0.28, 0.24, 0.28), roughness=0.76),
            get_mat("RoadCanyonDirt", (0.80, 0.56, 0.36), roughness=0.84),
            get_mat("RoadGoldStripe", (1.0, 0.84, 0.32), roughness=0.45, emissive=(0.9, 0.72, 0.18), emit_strength=0.22),
        ],
        smooth=True,
        parent=root,
    )

    # Sparkling turquoise river flowing from Forest waterfall through City to Harbor Cove
    creek_ctrl = [
        (-168.0, 0.0, -152.0), (-136.0, 0.0, -122.0), (-96.0, 0.0, -92.0),
        (-66.0, 0.0, -48.0), (-36.0, 0.0, -16.0), (16.0, 0.0, 46.0), (78.0, 0.0, 82.0), (124.0, 0.0, 122.0),
    ]
    bm_creek = bmesh.new()
    creek_pts = [(x, terrain_height(x, z) + 0.65, z) for x, _, z in catmull_rom(creek_ctrl, 6)]
    add_ribbon(bm_creek, creek_pts, width=8.2, thickness=0.30)
    make_mesh_obj(
        "Visual_WoodlandCreek",
        bm_creek,
        get_mat("CreekWater", (0.20, 0.86, 0.94), roughness=0.14, emissive=(0.12, 0.65, 0.80), emit_strength=0.24),
        smooth=True,
        parent=root,
    )


# ---------------------------------------------------------------------------
# 3. Monumental Polished Biomes & Sky Layer
# ---------------------------------------------------------------------------


def build_city_downtown(root, manifest):
    """Polished Nintendo-grade Sunport Downtown: 56m Starlight Spire, Grand Glass Dome, Sky-Arches, Pastel Towers, Streetlamps & Parking Deck."""
    mat_ivory = get_mat("CityIvory", (0.97, 0.95, 0.90), roughness=0.40)
    mat_gold = get_mat("CityGold", (1.0, 0.82, 0.24), roughness=0.24, metallic=0.70, emissive=(0.95, 0.74, 0.14), emit_strength=0.40)
    mat_sky = get_mat("CitySkyBlue", (0.30, 0.72, 0.98), roughness=0.32)
    mat_coral = get_mat("CityCoral", (0.98, 0.48, 0.44), roughness=0.38)
    mat_mint = get_mat("CityMint", (0.36, 0.88, 0.68), roughness=0.38)
    mat_lav = get_mat("CityLavender", (0.70, 0.54, 0.98), roughness=0.38)
    mat_glass = get_mat("CityGlass", (0.56, 0.94, 1.0), roughness=0.10, metallic=0.25, emissive=(0.35, 0.88, 1.0), emit_strength=0.58)
    mat_plaza = get_mat("PlazaMarble", (0.94, 0.91, 0.83), roughness=0.58)
    mats = [mat_ivory, mat_gold, mat_sky, mat_coral, mat_mint, mat_lav, mat_glass, mat_plaza]

    bm = bmesh.new()
    y0 = terrain_height(0.0, 0.0)

    # Grand Concentric Stepped Star Plaza + Fountain Pool + 4 Arched Entry Bridges
    add_cylinder(bm, (0.0, y0 + 0.18, 0.0), 28.0, 27.0, 0.55, segs=32, mat_idx=7)
    add_cylinder(bm, (0.0, y0 + 0.50, 0.0), 17.0, 16.2, 0.65, segs=28, mat_idx=0)
    add_cylinder(bm, (0.0, y0 + 0.72, 0.0), 13.0, 13.0, 0.35, segs=24, mat_idx=6)

    # Soaring 56 m Starlight Spire with Observation Decks & Floating Golden Rings
    add_cylinder(bm, (0.0, y0 + 8.0, 0.0), 6.8, 4.8, 16.0, segs=20, mat_idx=0)
    add_cylinder(bm, (0.0, y0 + 16.0, 0.0), 8.2, 7.6, 2.2, segs=20, mat_idx=1)
    add_cylinder(bm, (0.0, y0 + 25.0, 0.0), 4.8, 3.0, 17.0, segs=20, mat_idx=2)
    add_cylinder(bm, (0.0, y0 + 34.0, 0.0), 5.8, 5.2, 1.8, segs=20, mat_idx=6)
    add_cylinder(bm, (0.0, y0 + 42.0, 0.0), 3.0, 0.9, 15.0, segs=18, mat_idx=0)
    add_sphere(bm, (0.0, y0 + 52.0, 0.0), 3.4, 3.8, 3.4, segs=16, rings=10, mat_idx=1)
    add_torus(bm, (0.0, y0 + 23.0, 0.0), 9.2, 0.75, 24, 8, (0.28, 0.14, 0.0), mat_idx=1)
    add_torus(bm, (0.0, y0 + 36.0, 0.0), 6.8, 0.55, 24, 8, (-0.25, 0.22, 0.4), mat_idx=6)

    # Iconic Kirby Air Ride Grand Glass Coliseum Dome (NW of Plaza at (-36, -26))
    dx, dz = -36.0, -26.0
    dy = terrain_height(dx, dz)
    add_cylinder(bm, (dx, dy + 4.5, dz), 16.5, 15.5, 9.0, segs=24, mat_idx=0)
    add_sphere(bm, (dx, dy + 9.0, dz), 15.0, 11.5, 15.0, segs=20, rings=10, mat_idx=6)
    for k in range(6):
        a = k * math.pi / 3.0
        add_arch(bm, (dx + 15.2 * math.cos(a), dy + 8.5, dz + 15.2 * math.sin(a)), (dx - 15.2 * math.cos(a), dy + 8.5, dz - 15.2 * math.sin(a)), 12.2, 1.1, 1.1, segs=12, mat_idx=1)

    # 8 Multi-Tiered Pastel Rounded Arcade Towers with Recessed Balconies & Spires
    towers = [
        (-48.0, 14.0, 8.8, 22.0, 3, 1),
        (-24.0, 42.0, 7.8, 20.0, 4, 0),
        (26.0, -38.0, 9.5, 28.0, 5, 1),
        (52.0, -14.0, 8.2, 24.0, 2, 0),
        (-10.0, -52.0, 7.6, 18.0, 3, 0),
        (18.0, 48.0, 8.4, 21.0, 4, 1),
        (52.0, -44.0, 7.0, 19.0, 2, 1),
        (-54.0, -2.0, 7.4, 17.0, 5, 0),
    ]
    for tx, tz, rad, h, body_m, dome_m in towers:
        ty = terrain_height(tx, tz)
        add_cylinder(bm, (tx, ty + h * 0.25, tz), rad * 1.12, rad * 1.02, h * 0.5, segs=16, mat_idx=0)
        add_cylinder(bm, (tx, ty + h * 0.72, tz), rad * 0.95, rad * 0.82, h * 0.52, segs=16, mat_idx=body_m)
        add_torus(bm, (tx, ty + h * 0.48, tz), rad * 1.05, 0.55, 20, 6, (0, 0, 0), mat_idx=1)
        add_cylinder(bm, (tx, ty + h * 0.68, tz), rad * 0.96, rad * 0.94, 2.0, segs=16, mat_idx=6)
        add_cylinder(bm, (tx, ty + h * 0.30, tz), rad * 1.08, rad * 1.06, 1.6, segs=16, mat_idx=6)
        add_sphere(bm, (tx, ty + h, tz), rad * 0.84, rad * 0.65, rad * 0.84, segs=16, rings=8, mat_idx=dome_m)
        add_cylinder(bm, (tx, ty + h + rad * 0.8, tz), 0.55, 0.12, 4.2, segs=8, mat_idx=1)

    # Grand Glowing Boulevard Welcome Arches framing the City approaches at Rider Eye Level!
    arches = [
        ((-12.0, 46.0), (12.0, 46.0), 14.0),
        ((-42.0, 18.0), (-30.0, 36.0), 13.0),
        ((38.0, -28.0), (48.0, -8.0), 14.0),
        ((-18.0, -34.0), (6.0, -36.0), 14.0),
    ]
    for (ax, az), (bx, bz), ah in arches:
        ay, by = terrain_height(ax, az), terrain_height(bx, bz)
        add_arch(bm, (ax, ay, az), (bx, bz, bz) if False else (bx, by, bz), ah, 2.2, 1.8, segs=12, mat_idx=0)
        add_arch(bm, (ax, ay + 0.5, az), (bx, by + 0.5, bz), ah + 0.9, 1.1, 0.7, segs=12, mat_idx=6)

    # Curved 2-Story Open Parking Deck (SE of Plaza at (48, 28))
    px, pz = 48.0, 28.0
    py = terrain_height(px, pz)
    add_cylinder(bm, (px, py + 0.4, pz), 17.5, 17.5, 0.8, segs=24, mat_idx=7)
    add_cylinder(bm, (px, py + 7.5, pz), 17.0, 17.0, 1.0, segs=24, mat_idx=0)
    add_torus(bm, (px, py + 8.3, pz), 16.5, 0.48, 24, 6, (0, 0, 0), mat_idx=2)
    for k in range(6):
        a = k * math.pi / 3.0
        add_cylinder(bm, (px + 14.2 * math.cos(a), py + 3.9, pz + 14.2 * math.sin(a)), 1.0, 0.9, 7.2, segs=10, mat_idx=0)
    add_ribbon(bm, [(px - 23.0, terrain_height(px - 23.0, pz + 11.0) + 0.3, pz + 11.0), (px - 15.0, py + 3.8, pz + 15.0), (px - 6.0, py + 7.6, pz + 12.0)], width=7.5, thickness=0.65, mat_idx=7)

    # Sleek Glowing Boulevard Streetlamps around Plaza & Avenues
    for k in range(16):
        a = k * (2.0 * math.pi / 16.0)
        rad = 33.0 if k % 2 == 0 else 58.0
        lx, lz = rad * math.cos(a), rad * math.sin(a)
        ly = terrain_height(lx, lz)
        add_cylinder(bm, (lx, ly + 3.5, lz), 0.25, 0.16, 7.0, segs=6, mat_idx=0)
        add_sphere(bm, (lx, ly + 7.2, lz), 0.72, 0.72, 0.72, segs=8, rings=6, mat_idx=1)

    make_mesh_obj("Collider_City_Downtown", bm, mats, smooth=True, parent=root)

    # Glowing Elevated City Monorail Grind Rail
    mono_pts = [
        (31.0 * math.cos(2.0 * math.pi * k / 24.0), terrain_height(31.0 * math.cos(2.0 * math.pi * k / 24.0), 31.0 * math.sin(2.0 * math.pi * k / 24.0)) + 8.2 + 2.2 * math.sin(4.0 * math.pi * k / 24.0), 31.0 * math.sin(2.0 * math.pi * k / 24.0))
        for k in range(25)
    ]
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, mono_pts, width=1.05, thickness=0.60, closed=True)
    for k in range(0, 24, 4):
        rx, ry, rz = mono_pts[k]
        gy = terrain_height(rx, rz)
        add_cylinder(bm_rail, (rx, (ry + gy) * 0.5, rz), 0.52, 0.38, ry - gy, segs=8)
    make_mesh_obj(
        "Rail_City_Monorail",
        bm_rail,
        get_mat("NeonRailCyan", (0.20, 0.96, 1.0), roughness=0.18, metallic=0.65, emissive=(0.15, 0.90, 1.0), emit_strength=0.95),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "city_monorail_loop", "points": [[round(v, 2) for v in p] for p in mono_pts]})
    manifest["landmarks"].append({"name": "Sunport Starlight Spire", "biome": "city", "position": [0.0, round(y0, 2), 0.0]})
    manifest["landmarks"].append({"name": "Grand Glass Coliseum", "biome": "city", "position": [dx, round(dy, 2), dz]})
    manifest["landmarks"].append({"name": "Open Parking Deck", "biome": "city", "position": [px, round(py, 2), pz]})

    for mx, mz in [(px - 5.0, pz - 4.0), (px + 5.0, pz - 4.0), (px, pz + 6.0)]:
        manifest["item_spawns"].append({"position": [mx, round(py + 8.1, 2), mz], "category": "machine_pad", "biome": "city"})
    for sx, sz, cat in [
        (0.0, 22.0, "patch"), (-18.0, 14.0, "box"), (18.0, -14.0, "box"), (-28.0, -8.0, "ability"),
        (28.0, 4.0, "patch"), (0.0, -28.0, "patch"), (12.0, 32.0, "box"), (-14.0, -30.0, "ability"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "city"})


def build_whisperwood_forest(root, manifest):
    """Dense storybook Whisperwood Forest: 48m World Tree, 55+ layered trees, stone aqueduct waterfall, giant toadstools & canopy rail."""
    mat_bark = get_mat("ForestBark", (0.44, 0.27, 0.15), roughness=0.88)
    mat_leaf1 = get_mat("ForestLeafDeep", (0.14, 0.60, 0.26), roughness=0.72)
    mat_leaf2 = get_mat("ForestLeafBright", (0.32, 0.82, 0.34), roughness=0.66)
    mat_blossom = get_mat("ForestBlossom", (1.0, 0.66, 0.82), roughness=0.62)
    mat_gold = get_mat("ForestLantern", (1.0, 0.86, 0.28), roughness=0.25, emissive=(1.0, 0.78, 0.16), emit_strength=1.1)
    mat_stone = get_mat("RuinsStone", (0.76, 0.78, 0.72), roughness=0.82)
    mat_rune = get_mat("RuinsRune", (0.26, 0.96, 0.88), roughness=0.22, emissive=(0.2, 0.95, 0.85), emit_strength=1.0)
    mat_cap = get_mat("MushroomCap", (0.94, 0.26, 0.28), roughness=0.55)
    mats = [mat_bark, mat_leaf1, mat_leaf2, mat_blossom, mat_gold, mat_stone, mat_rune, mat_cap]

    bm = bmesh.new()
    # Colossal Great World Tree at (-145, -130)
    gx, gz = -145.0, -130.0
    gy = terrain_height(gx, gz)
    add_cylinder(bm, (gx, gy + 15.0, gz), 7.5, 5.4, 28.0, segs=16, mat_idx=0)
    for k in range(6):
        a = k * (2.0 * math.pi / 6.0) + 0.25
        add_ribbon(bm, [
            (gx + 5.0 * math.cos(a), gy + 9.5, gz + 5.0 * math.sin(a)),
            (gx + 13.0 * math.cos(a), gy + 5.5, gz + 13.0 * math.sin(a)),
            (gx + 21.0 * math.cos(a), terrain_height(gx + 21.0 * math.cos(a), gz + 21.0 * math.sin(a)) - 0.8, gz + 21.0 * math.sin(a)),
        ], width=3.6, thickness=3.0, mat_idx=0)
    for ox, oy, oz, rx, ry, rz, mi in [
        (0, 32, 0, 17, 11, 17, 1), (-13, 28, -8, 12, 8.5, 12, 2), (13, 29, -7, 11.5, 8.5, 11.5, 2),
        (-9, 27, 12, 11.5, 8, 11.5, 1), (10, 27, 11, 11, 8, 11, 2), (0, 39, 0, 11.5, 8, 11.5, 2),
        (-8, 33, 6, 6.5, 5.2, 6.5, 3), (8, 32, -4, 6.0, 4.8, 6.0, 3),
    ]:
        add_sphere(bm, (gx + ox, gy + oy, gz + oz), rx, ry, rz, segs=12, rings=8, mat_idx=mi)
    for k in range(10):
        a = k * (2.0 * math.pi / 10.0)
        add_sphere(bm, (gx + 14.5 * math.cos(a), gy + 20.5, gz + 14.5 * math.sin(a)), 1.2, 1.4, 1.2, segs=8, rings=6, mat_idx=4)

    # Dense storybook forest (54 lush multi-puff & pine trees filling NW hills & blending naturally into City/Western!)
    for idx in range(58):
        ang = idx * 2.39996  # Golden angle organic distribution!
        rad = 26.0 + 96.0 * math.sqrt((idx + 0.5) / 58.0)
        tx = -128.0 + rad * math.cos(ang)
        tz = -104.0 + rad * math.sin(ang)
        # Keep roads, central plaza, ruins, river & coast clear
        if math.hypot(tx, tz) < 58.0 or math.hypot(tx, tz) > coast_radius(math.atan2(tz, tx)) - 14.0:
            continue
        if math.hypot(tx - gx, tz - gz) < 24.0 or math.hypot(tx + 104.0, tz + 72.0) < 18.0:
            continue
        if river_distance(tx, tz) < 10.0 or tx > 18.0 or tz > 46.0:
            continue
        ty = terrain_height(tx, tz)
        if ty < 0.8:
            continue
        sc = 0.85 + 0.65 * hash2(idx * 3, idx * 7)
        mi = 3 if (idx % 7 == 0) else (2 if idx % 2 == 0 else 1)
        add_cylinder(bm, (tx, ty + 3.8 * sc, tz), 1.15 * sc, 0.72 * sc, 8.0 * sc, segs=7, mat_idx=0)
        if idx % 3 == 0:
            # Tiered pine tree silhouette
            add_cylinder(bm, (tx, ty + 7.5 * sc, tz), 4.2 * sc, 0.8 * sc, 6.2 * sc, segs=8, mat_idx=mi)
            add_cylinder(bm, (tx, ty + 11.4 * sc, tz), 3.0 * sc, 0.2 * sc, 5.2 * sc, segs=8, mat_idx=mi)
        else:
            # Fluffy Kirby-style billowing canopy puffs
            add_sphere(bm, (tx, ty + 8.8 * sc, tz), 4.8 * sc, 4.0 * sc, 4.8 * sc, segs=9, rings=6, mat_idx=mi)
            add_sphere(bm, (tx + 2.0 * sc, ty + 7.4 * sc, tz - 1.4 * sc), 3.3 * sc, 2.8 * sc, 3.3 * sc, segs=8, rings=5, mat_idx=mi)

    # Giant Whimsical Red-Cap Toadstools in secret forest glades
    for mx, mz, sc in [(-168, -108, 1.3), (-174, -114, 0.9), (-120, -162, 1.2), (-112, -156, 0.85), (-82, -112, 1.0)]:
        my = terrain_height(mx, mz)
        add_cylinder(bm, (mx, my + 2.0 * sc, mz), 0.95 * sc, 0.75 * sc, 4.0 * sc, segs=8, mat_idx=5)
        add_sphere(bm, (mx, my + 4.2 * sc, mz), 3.0 * sc, 1.7 * sc, 3.0 * sc, segs=10, rings=6, mat_idx=7)

    # Multi-Arch Stone Aqueduct framing the Forest River Entry
    for k in range(4):
        ax0, az0 = lerp(-124.0, -76.0, k / 4.0), lerp(-112.0, -82.0, k / 4.0)
        ax1, az1 = lerp(-124.0, -76.0, (k + 1) / 4.0), lerp(-112.0, -82.0, (k + 1) / 4.0)
        add_arch(bm, (ax0, terrain_height(ax0, az0), az0), (ax1, terrain_height(ax1, az1), az1), 11.0, 2.4, 2.2, segs=10, mat_idx=5)

    # Sunlit Mossy Stone Ruins Circle at (-104, -72)
    rx, rz = -104.0, -72.0
    ry = terrain_height(rx, rz)
    add_cylinder(bm, (rx, ry + 0.3, rz), 11.5, 11.0, 0.7, segs=22, mat_idx=5)
    add_torus(bm, (rx, ry + 0.65, rz), 8.0, 0.42, 24, 6, (0, 0, 0), mat_idx=6)
    for k in range(6):
        a = k * math.pi / 3.0 + 0.2
        px, pz = rx + 9.8 * math.cos(a), rz + 9.8 * math.sin(a)
        ph = 6.5 + (k % 2) * 2.5
        add_cylinder(bm, (px, ry + ph * 0.5, pz), 1.15, 0.95, ph, segs=8, mat_idx=5)

    # Arched Wooden Bridge
    add_ribbon(bm, [(-102.0, terrain_height(-102.0, -98.0) + 0.4, -98.0), (-92.0, terrain_height(-92.0, -90.0) + 3.2, -90.0), (-82.0, terrain_height(-82.0, -82.0) + 0.4, -82.0)], width=7.5, thickness=0.75, mat_idx=0)

    make_mesh_obj("Collider_Forest_Whisperwood", bm, mats, smooth=True, parent=root)

    # Sweeping Elevated Canopy Vine Grind Rail
    rail_pts = catmull_rom([
        (-84.0, terrain_height(-84.0, -144.0) + 7.5, -144.0),
        (-126.0, gy + 15.0, -148.0),
        (-158.0, gy + 14.0, -110.0),
        (-142.0, terrain_height(-142.0, -72.0) + 8.0, -72.0),
    ], 6)
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rail_pts, width=1.0, thickness=0.55)
    make_mesh_obj(
        "Rail_Forest_CanopyVine",
        bm_rail,
        get_mat("VineRailGreen", (0.42, 0.98, 0.40), roughness=0.3, emissive=(0.25, 0.90, 0.25), emit_strength=0.55),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "forest_canopy_vine", "points": [[round(v, 2) for v in p] for p in rail_pts]})
    manifest["landmarks"].append({"name": "Whisperwood World Tree", "biome": "forest", "position": [gx, round(gy, 2), gz]})
    manifest["item_spawns"].append({"position": [rx, round(ry + 1.2, 2), rz], "category": "machine_pad", "biome": "forest"})
    for sx, sz, cat in [
        (-145.0, -112.0, "box"), (-164.0, -124.0, "patch"), (-124.0, -148.0, "patch"),
        (-114.0, -84.0, "box"), (-166.0, -88.0, "ability"), (-90.0, -118.0, "patch"),
        (-136.0, -86.0, "patch"), (-174.0, -138.0, "box"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "forest"})


def build_magma_volcano(root, manifest):
    """Monumental 54m Magma Caldera with Obsidian Forge Arches, Lava Waterfalls, Basalt Spires & Towering Golden Thermal Updraft."""
    mat_basalt = get_mat("VolcanoBasalt", (0.16, 0.13, 0.18), roughness=0.80)
    mat_lava = get_mat("VolcanoLava", (1.0, 0.36, 0.04), roughness=0.22, emissive=(1.0, 0.42, 0.05), emit_strength=2.4)
    mat_updraft = get_mat("ThermalUpdraft", (1.0, 0.84, 0.26), roughness=0.18, emissive=(1.0, 0.80, 0.22), emit_strength=1.6)
    mat_crystal = get_mat("MagmaCrystal", (1.0, 0.58, 0.12), roughness=0.2, emissive=(1.0, 0.50, 0.08), emit_strength=1.35)
    mats = [mat_basalt, mat_lava, mat_updraft, mat_crystal]

    bm = bmesh.new()
    vx, vz = 134.0, -118.0
    add_cylinder(bm, (vx, 39.5, vz), 15.5, 16.0, 1.6, segs=24, mat_idx=1)

    # Tall Glowing Swirling Thermal Updraft Column lifting gliders to y = 80m!
    for k in range(9):
        ry = 43.0 + k * 4.6
        rr = 11.5 + 3.0 * math.sin(k * 0.85)
        add_torus(bm, (vx, ry, vz), rr, 0.50, 24, 6, (0.12 * math.sin(k), 0.12 * math.cos(k), 0.0), mat_idx=2)

    # Monumental Obsidian Forge Gate Arches framing the Volcano Approach!
    add_arch(bm, (86.0, terrain_height(86.0, -56.0), -56.0), (106.0, terrain_height(106.0, -40.0), -40.0), 17.0, 3.6, 3.2, segs=12, mat_idx=0)
    add_arch(bm, (87.0, terrain_height(86.0, -56.0) + 0.5, -55.0), (105.0, terrain_height(106.0, -40.0) + 0.5, -41.0), 17.8, 1.2, 0.9, segs=12, mat_idx=3)
    add_arch(bm, (150.0, terrain_height(150.0, -76.0), -76.0), (168.0, terrain_height(168.0, -60.0), -60.0), 15.0, 3.2, 2.8, segs=12, mat_idx=0)

    # Dramatic Jagged Basalt Spire Clusters & Glowing Magma Crystals
    for cx, cz, cr, ch in [
        (170, -146, 6.8, 22.0), (180, -96, 5.8, 18.0), (144, -174, 6.2, 20.0),
        (96, -160, 5.5, 16.0), (86, -94, 5.0, 14.0), (118, -58, 4.8, 13.0),
        (168, -56, 5.2, 15.0), (196, -124, 6.0, 19.0), (198, -68, 5.4, 16.0), (156, -24, 4.5, 12.0),
    ]:
        cy = terrain_height(cx, cz)
        add_cylinder(bm, (cx, cy + ch * 0.45, cz), cr, cr * 0.35, ch, segs=6, mat_idx=0)
        add_cylinder(bm, (cx + cr * 0.72, cy + ch * 0.32, cz - cr * 0.48), cr * 0.65, cr * 0.22, ch * 0.72, segs=6, mat_idx=0)
        add_cylinder(bm, (cx - cr * 0.52, cy + ch * 0.28, cz + cr * 0.58), cr * 0.46, 0.18, ch * 0.60, segs=6, mat_idx=3)

    # Three Flowing Glowing Lava Waterfalls cascading down the caldera flanks!
    for st in [
        [(122, 48, -104), (108, 32, -90), (96, 16, -76), (86, 4, -64)],
        [(148, 48, -104), (164, 30, -88), (176, 13, -72), (184, 3, -56)],
        [(134, 48, -138), (132, 30, -158), (130, 12, -178), (128, 2, -196)],
    ]:
        pts = [(x, terrain_height(x, z) + 0.42, z) for x, _, z in catmull_rom(st, 5)]
        add_ribbon(bm, pts, width=5.0, thickness=0.45, mat_idx=1)

    make_mesh_obj("Collider_Volcano_Caldera", bm, mats, smooth=True, parent=root)

    rim_pts = [(vx + 23.0 * math.cos(-0.3 + k * 4.3 / 16.0), terrain_height(vx + 23.0 * math.cos(-0.3 + k * 4.3 / 16.0), vz + 23.0 * math.sin(-0.3 + k * 4.3 / 16.0)) + 2.4, vz + 23.0 * math.sin(-0.3 + k * 4.3 / 16.0)) for k in range(17)]
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rim_pts, width=1.05, thickness=0.6)
    make_mesh_obj(
        "Rail_Volcano_CraterRim",
        bm_rail,
        get_mat("RailEmberOrange", (1.0, 0.56, 0.14), roughness=0.22, metallic=0.5, emissive=(1.0, 0.44, 0.08), emit_strength=1.05),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "volcano_crater_rim", "points": [[round(v, 2) for v in p] for p in rim_pts]})
    manifest["updrafts"].append({"id": "volcano_crater_thermal", "position": [vx, 38.0, vz], "radius": 20.0, "height": 80.0, "lift": 44.0, "biome": "volcano"})
    manifest["landmarks"].append({"name": "Magma Caldera Fortress", "biome": "volcano", "position": [vx, 50.0, vz]})
    manifest["item_spawns"].append({"position": [100.0, round(terrain_height(100.0, -72.0) + 1.2, 2), -72.0], "category": "machine_pad", "biome": "volcano"})
    for sx, sz, cat in [
        (114.0, -108.0, "box"), (154.0, -110.0, "patch"), (134.0, -142.0, "box"),
        (166.0, -86.0, "ability"), (108.0, -138.0, "patch"), (144.0, -82.0, "patch"), (120.0, -82.0, "ability"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "volcano"})


def build_western_frontier(root, manifest):
    """Polished Redrock Canyon & Western Frontier Town: Giant Sandstone Arches, Bustling Frontier Main St, Trestle Bridge, Mine Tunnel, Windmill & 28 Cacti."""
    mat_rock = get_mat("WesternRedrock", (0.80, 0.36, 0.19), roughness=0.84)
    mat_ochre = get_mat("WesternOchre", (0.92, 0.64, 0.34), roughness=0.82)
    mat_wood = get_mat("WesternTimber", (0.52, 0.32, 0.17), roughness=0.84)
    mat_wood_lt = get_mat("WesternPine", (0.72, 0.50, 0.30), roughness=0.80)
    mat_roof = get_mat("WesternRoof", (0.34, 0.19, 0.13), roughness=0.80)
    mat_iron = get_mat("WesternIron", (0.28, 0.28, 0.32), roughness=0.42, metallic=0.75)
    mat_cactus = get_mat("WesternCactus", (0.22, 0.64, 0.28), roughness=0.68)
    mat_gold = get_mat("WesternGold", (1.0, 0.82, 0.24), roughness=0.22, metallic=0.7, emissive=(1.0, 0.72, 0.16), emit_strength=0.75)
    mat_awning = get_mat("WesternAwning", (0.90, 0.26, 0.24), roughness=0.6)
    mats = [mat_rock, mat_ochre, mat_wood, mat_wood_lt, mat_roof, mat_iron, mat_cactus, mat_gold, mat_awning]

    bm = bmesh.new()

    # Two Monumental Fly-Through Redrock Sandstone Arches framing the Canyon Flight Corridor!
    add_arch(bm, (-148.0, terrain_height(-148.0, 132.0), 132.0), (-110.0, terrain_height(-110.0, 108.0), 108.0), 26.0, 8.2, 6.2, segs=16, mat_idx=0)
    add_arch(bm, (-84.0, terrain_height(-84.0, 154.0), 154.0), (-58.0, terrain_height(-58.0, 132.0), 132.0), 18.0, 6.2, 4.8, segs=14, mat_idx=1)

    # Sculpted Monument Valley Rock Hoodoos & Canyon Pillars
    for hx, hz, hr, hh in [
        (-188, 96, 7.5, 22.0), (-148, 178, 8.0, 24.0), (-74, 176, 6.5, 19.0),
        (-138, 56, 5.5, 16.0), (-54, 96, 4.8, 13.0), (-186, 152, 7.0, 20.0),
    ]:
        hy = terrain_height(hx, hz)
        add_cylinder(bm, (hx, hy + hh * 0.45, hz), hr, hr * 0.58, hh, segs=8, mat_idx=0)
        add_cylinder(bm, (hx, hy + hh * 0.92, hz), hr * 0.72, hr * 0.68, 2.8, segs=8, mat_idx=1)

    # Bustling Western Frontier Town around (-94, +94) with warm lit windows & striped awnings!
    def build_western_building(bx, bz, w, h, d, yaw_deg, wall_m=3, awning_m=8):
        by = terrain_height(bx, bz)
        add_box(bm, (bx, by + h * 0.5, bz), w, h, d, yaw_deg=yaw_deg, mat_idx=wall_m)
        rad = math.radians(yaw_deg)
        fx, fz = -math.sin(rad) * (d * 0.49), -math.cos(rad) * (d * 0.49)
        add_box(bm, (bx + fx, by + h + 1.8, bz + fz), w * 0.94, 3.6, 0.9, yaw_deg=yaw_deg, mat_idx=2)
        add_box(bm, (bx, by + h + 0.35, bz), w + 1.0, 0.75, d + 1.0, yaw_deg=yaw_deg, mat_idx=4)
        add_box(bm, (bx + fx * 1.4, by + 4.0, bz + fz * 1.4), w * 0.96, 0.55, 3.2, yaw_deg=yaw_deg, mat_idx=awning_m)
        # Warm glowing saloon/storefront windows
        add_box(bm, (bx + fx * 1.04, by + 2.4, bz + fz * 1.04), w * 0.58, 1.8, 0.3, yaw_deg=yaw_deg, mat_idx=7)

    build_western_building(-80.0, 80.0, 12.5, 8.8, 9.5, yaw_deg=35.0, wall_m=3, awning_m=8)   # Grand Saloon
    build_western_building(-108.0, 78.0, 10.5, 7.0, 8.5, yaw_deg=-22.0, wall_m=2, awning_m=8)  # General Store
    build_western_building(-78.0, 106.0, 9.6, 6.8, 8.0, yaw_deg=142.0, wall_m=3, awning_m=4)   # Sheriff Outpost
    build_western_building(-108.0, 106.0, 10.0, 7.4, 8.2, yaw_deg=-145.0, wall_m=2, awning_m=8)  # Frontier Bank
    # Frontier Main Street Wooden Welcome Gate
    add_arch(bm, (-86.0, terrain_height(-86.0, 68.0), 68.0), (-68.0, terrain_height(-68.0, 78.0), 78.0), 11.5, 1.8, 1.4, segs=10, mat_idx=2)

    # Tall Wooden Water Tower & Spinning-Blade Ranch Windmill
    wtx, wtz = -68.0, 122.0
    wty = terrain_height(wtx, wtz)
    for ox, oz in [(-2.4, -2.4), (2.4, -2.4), (-2.4, 2.4), (2.4, 2.4)]:
        add_cylinder(bm, (wtx + ox, wty + 5.8, wtz + oz), 0.5, 0.4, 11.8, segs=6, mat_idx=2)
    add_cylinder(bm, (wtx, wty + 14.5, wtz), 4.0, 3.8, 6.2, segs=14, mat_idx=3)
    add_cylinder(bm, (wtx, wty + 19.0, wtz), 4.4, 0.2, 3.2, segs=14, mat_idx=4)

    wmx, wmz = -114.0, 62.0
    wmy = terrain_height(wmx, wmz)
    add_cylinder(bm, (wmx, wmy + 8.5, wmz), 2.5, 0.7, 17.0, segs=8, mat_idx=2)
    add_sphere(bm, (wmx, wmy + 17.2, wmz), 1.0, 1.0, 1.4, segs=8, rings=6, mat_idx=5)
    for k in range(10):
        a = k * (2.0 * math.pi / 10.0)
        add_box(bm, (wmx + 3.0 * math.cos(a), wmy + 17.2 + 3.0 * math.sin(a), wmz - 1.3), 0.75, 5.4, 0.18, mat_idx=3)

    # Monumental Curved Timber Railroad Trestle Bridge spanning the Canyon Gulch
    trestle_pts = catmull_rom([
        (-110.0, terrain_height(-110.0, 130.0) + 1.2, 130.0),
        (-132.0, terrain_height(-132.0, 118.0) + 11.5, 118.0),
        (-154.0, terrain_height(-154.0, 102.0) + 1.5, 102.0),
    ], 6)
    add_ribbon(bm, trestle_pts, width=6.8, thickness=1.3, mat_idx=2)
    for i in range(2, len(trestle_pts) - 1, 2):
        px, py, pz = trestle_pts[i]
        gy = terrain_height(px, pz)
        if py - gy > 1.5:
            add_cylinder(bm, (px - 2.1, (py + gy) * 0.5, pz), 0.65, 0.5, py - gy, segs=6, mat_idx=2)
            add_cylinder(bm, (px + 2.1, (py + gy) * 0.5, pz), 0.65, 0.5, py - gy, segs=6, mat_idx=2)

    # 28 Ribbed Saguaro Cacti scattered across the sunny Redrock slopes
    for idx in range(28):
        ang = idx * 2.39996 + 0.5
        rad = 24.0 + 78.0 * math.sqrt((idx + 0.5) / 28.0)
        cx = -124.0 + rad * math.cos(ang)
        cz = 114.0 + rad * math.sin(ang)
        if math.hypot(cx + 94.0, cz - 94.0) < 26.0 or math.hypot(cx, cz) > coast_radius(math.atan2(cz, cx)) - 14.0 or cx > -25.0 or cz < 36.0:
            continue
        cy = terrain_height(cx, cz)
        if cy < 0.5:
            continue
        sc = 0.9 + 0.55 * hash2(idx * 5, idx * 11)
        add_cylinder(bm, (cx, cy + 2.5 * sc, cz), 0.58 * sc, 0.50 * sc, 5.0 * sc, segs=8, mat_idx=6)
        add_sphere(bm, (cx, cy + 5.0 * sc, cz), 0.52 * sc, 0.52 * sc, 0.52 * sc, segs=8, rings=6, mat_idx=6)
        add_cylinder(bm, (cx + 1.05 * sc, cy + 3.2 * sc, cz), 0.36 * sc, 0.34 * sc, 2.0 * sc, segs=6, mat_idx=6)
        add_cylinder(bm, (cx - 1.05 * sc, cy + 2.7 * sc, cz), 0.36 * sc, 0.34 * sc, 1.8 * sc, segs=6, mat_idx=6)

    make_mesh_obj("Collider_Western_Frontier", bm, mats, smooth=True, parent=root)

    rail_pts = catmull_rom([
        (-100.0, terrain_height(-100.0, 130.0) + 2.2, 130.0),
        (-132.0, terrain_height(-132.0, 118.0) + 12.8, 118.0),
        (-156.0, terrain_height(-156.0, 102.0) + 3.8, 102.0),
        (-174.0, terrain_height(-174.0, 128.0) + 3.2, 128.0),
    ], 6)
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rail_pts, width=1.0, thickness=0.6)
    make_mesh_obj(
        "Rail_Western_MineTrack",
        bm_rail,
        get_mat("WesternMineRail", (1.0, 0.80, 0.24), roughness=0.28, metallic=0.68, emissive=(0.90, 0.62, 0.12), emit_strength=0.55),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "western_mine_track", "points": [[round(v, 2) for v in p] for p in rail_pts]})
    manifest["updrafts"].append({"id": "western_canyon_thermal", "position": [-128.0, round(terrain_height(-128.0, 118.0) + 2.0, 2), 118.0], "radius": 15.0, "height": 52.0, "lift": 34.0, "biome": "western"})
    manifest["landmarks"].append({"name": "Redrock Mesa & Sandstone Arch", "biome": "western", "position": [-166.0, round(terrain_height(-166.0, 144.0), 2), 144.0]})
    manifest["landmarks"].append({"name": "Frontier Saloon Town", "biome": "western", "position": [-94.0, round(terrain_height(-94.0, 94.0), 2), 94.0]})
    manifest["item_spawns"].append({"position": [-94.0, round(terrain_height(-94.0, 94.0) + 1.2, 2), 94.0], "category": "machine_pad", "biome": "western"})
    for sx, sz, cat in [
        (-166.0, 144.0, "box"), (-154.0, 138.0, "patch"), (-118.0, 108.0, "patch"), (-86.0, 92.0, "box"),
        (-146.0, 100.0, "ability"), (-106.0, 142.0, "patch"), (-174.0, 74.0, "box"), (-124.0, 76.0, "ability"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "western"})


def build_coastal_harbor(root, manifest):
    """Kinetic Coastal Harbor: 38m Striped Lighthouse, Giant Red Gantry Cranes, 3 Piers, Tugboat Ramp, Beach Umbrellas & 22 Palm Trees."""
    mat_wood = get_mat("HarborPierWood", (0.58, 0.40, 0.24), roughness=0.84)
    mat_white = get_mat("LighthouseWhite", (0.98, 0.97, 0.95), roughness=0.40)
    mat_red = get_mat("LighthouseRed", (0.94, 0.24, 0.22), roughness=0.40)
    mat_glow = get_mat("LighthouseGlow", (1.0, 0.94, 0.56), roughness=0.14, emissive=(1.0, 0.90, 0.42), emit_strength=2.0)
    mat_c1 = get_mat("ContainerBlue", (0.18, 0.58, 0.95), roughness=0.52)
    mat_c2 = get_mat("ContainerYellow", (1.0, 0.80, 0.20), roughness=0.52)
    mat_palm = get_mat("PalmLeaf", (0.20, 0.76, 0.34), roughness=0.64)
    mat_hull = get_mat("TugHull", (0.16, 0.30, 0.52), roughness=0.46)
    mats = [mat_wood, mat_white, mat_red, mat_glow, mat_c1, mat_c2, mat_palm, mat_hull]

    bm = bmesh.new()
    lx, lz = 166.0, 122.0
    ly = terrain_height(lx, lz)
    for k in range(7):
        h0 = ly + k * 4.6
        add_cylinder(bm, (lx, h0 + 2.3, lz), 5.0 - k * 0.32, 5.0 - (k + 1) * 0.32, 4.65, segs=18, mat_idx=1 if k % 2 == 0 else 2)
    add_cylinder(bm, (lx, ly + 34.0, lz), 3.1, 3.1, 3.8, segs=16, mat_idx=3)
    add_sphere(bm, (lx, ly + 36.6, lz), 3.3, 2.6, 3.3, segs=16, rings=8, mat_idx=2)

    # 3 Wooden Shipping Piers + Towering Red Maritime Gantry Crane Arches!
    for p in [
        [(108.0, 1.6, 118.0), (128.0, 1.5, 140.0), (144.0, 1.5, 158.0)],
        [(132.0, 1.7, 102.0), (148.0, 1.6, 122.0), (160.0, 1.6, 136.0)],
        [(88.0, 1.6, 134.0), (104.0, 1.5, 156.0), (118.0, 1.5, 174.0)],
    ]:
        add_ribbon(bm, p, width=8.2, thickness=1.0, mat_idx=0)
        for px, py, pz in p:
            add_cylinder(bm, (px - 2.8, py - 2.4, pz), 0.52, 0.48, 5.2, segs=8, mat_idx=0)
            add_cylinder(bm, (px + 2.8, py - 2.4, pz), 0.52, 0.48, 5.2, segs=8, mat_idx=0)

    # Giant Red Harbor Portal Cranes framing the dock skyline
    add_arch(bm, (118.0, 1.6, 134.0), (136.0, 1.6, 124.0), 20.0, 1.8, 1.8, segs=10, mat_idx=2)
    add_arch(bm, (94.0, terrain_height(94.0, 102.0), 102.0), (114.0, terrain_height(114.0, 90.0), 90.0), 16.0, 1.6, 1.6, segs=10, mat_idx=2)

    # Tilted Cargo Tugboat Jump Ramp + Containers
    add_box(bm, (134.0, 2.3, 162.0), 8.0, 3.6, 17.5, yaw_deg=-35.0, pitch_deg=-10.0, mat_idx=7)
    add_box(bm, (131.0, 5.0, 158.0), 3.8, 3.5, 4.8, yaw_deg=-35.0, mat_idx=1)
    for idx, (cx, cz, yaw, mi) in enumerate([
        (92.0, 108.0, 20.0, 4), (98.0, 98.0, 20.0, 5), (98.0, 98.0, 20.0, 2),
        (114.0, 88.0, -15.0, 4), (104.0, 82.0, -15.0, 5), (84.0, 118.0, 30.0, 2),
    ]):
        cy = terrain_height(cx, cz) + (1.7 if idx != 2 else 5.0)
        add_box(bm, (cx, cy, cz), 4.4, 3.3, 9.2, yaw_deg=yaw, mat_idx=mi)

    # 20 Curved Seaside Palm Trees & Colorful Beach Umbrellas
    palms = [
        (74, 128), (84, 142), (96, 156), (110, 168), (154, 104), (174, 96), (144, 82), (76, 98),
        (124, 72), (162, 74), (184, 110), (138, 62), (66, 114), (82, 166), (188, 86), (148, 44),
        (170, 54), (96, 68),
    ]
    for px, pz in palms:
        py = terrain_height(px, pz)
        if py < 0.0:
            continue
        add_ribbon(bm, [(px, py, pz), (px + 1.4, py + 5.0, pz + 0.9), (px + 3.2, py + 10.2, pz + 1.8)], width=0.92, thickness=0.82, mat_idx=0)
        for k in range(5):
            a = k * (2.0 * math.pi / 5.0)
            add_ribbon(bm, [
                (px + 3.2, py + 10.4, pz + 1.8),
                (px + 3.2 + 3.2 * math.cos(a), py + 11.0, pz + 1.8 + 3.2 * math.sin(a)),
                (px + 3.2 + 5.6 * math.cos(a), py + 8.4, pz + 1.8 + 5.6 * math.sin(a)),
            ], width=1.6, thickness=0.20, mat_idx=6)

    for ux, uz, mi in [(94, 134, 2), (106, 146, 4), (122, 124, 5), (146, 108, 2), (82, 136, 5)]:
        uy = terrain_height(ux, uz)
        if uy >= 0.0:
            add_cylinder(bm, (ux, uy + 1.8, uz), 0.14, 0.14, 3.6, segs=6, mat_idx=1)
            add_cylinder(bm, (ux, uy + 3.5, uz), 2.5, 0.15, 1.1, segs=10, mat_idx=mi)

    make_mesh_obj("Collider_Harbor_Cove", bm, mats, smooth=True, parent=root)

    rail_pts = catmull_rom([
        (82.0, terrain_height(82.0, 126.0) + 3.4, 126.0),
        (114.0, 5.2, 120.0),
        (146.0, 6.2, 114.0),
        (164.0, ly + 4.5, 126.0),
    ], 6)
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rail_pts, width=1.0, thickness=0.58)
    make_mesh_obj(
        "Rail_Harbor_Boardwalk",
        bm_rail,
        get_mat("HarborRailAqua", (0.18, 0.94, 0.90), roughness=0.22, metallic=0.5, emissive=(0.14, 0.88, 0.88), emit_strength=0.72),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "harbor_boardwalk", "points": [[round(v, 2) for v in p] for p in rail_pts]})
    manifest["landmarks"].append({"name": "Sunport Striped Lighthouse", "biome": "harbor", "position": [lx, round(ly, 2), lz]})
    manifest["item_spawns"].append({"position": [112.0, round(terrain_height(112.0, 108.0) + 1.2, 2), 108.0], "category": "machine_pad", "biome": "harbor"})
    for sx, sz, cat in [
        (128.0, 140.0, "patch"), (148.0, 122.0, "box"), (96.0, 118.0, "patch"),
        (158.0, 116.0, "ability"), (88.0, 92.0, "box"), (124.0, 96.0, "patch"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(max(1.8, terrain_height(sx, sz) + 1.2), 2), sz], "category": cat, "biome": "harbor"})


def build_sky_layer_and_cavern(root, manifest):
    """Floating Sky Garden + 6 Golden Aerial Sky Boost Rings + High Horizon Clouds + Crystal Cavern Archway."""
    mat_grass = get_mat("SkyGrass", (0.30, 0.86, 0.44), roughness=0.64)
    mat_marble = get_mat("SkyMarble", (0.98, 0.97, 0.94), roughness=0.35)
    mat_gold = get_mat("SkyGold", (1.0, 0.84, 0.24), roughness=0.22, metallic=0.78, emissive=(1.0, 0.76, 0.16), emit_strength=0.85)
    mat_cloud = get_mat("SkyCloud", (0.99, 0.99, 1.0), roughness=0.85, emissive=(0.88, 0.94, 1.0), emit_strength=0.26)
    mat_rock = get_mat("SkyUnderside", (0.64, 0.60, 0.56), roughness=0.84)
    mat_crys1 = get_mat("CavernCyan", (0.20, 0.96, 1.0), roughness=0.16, emissive=(0.15, 0.92, 1.0), emit_strength=1.35)
    mat_crys2 = get_mat("CavernAmethyst", (0.80, 0.36, 1.0), roughness=0.16, emissive=(0.72, 0.26, 0.98), emit_strength=1.25)
    mat_blossom = get_mat("SkyBlossom", (1.0, 0.70, 0.84), roughness=0.62)
    mats = [mat_grass, mat_marble, mat_gold, mat_cloud, mat_rock, mat_crys1, mat_crys2, mat_blossom]

    bm = bmesh.new()
    sx, sy, sz = 0.0, 62.0, -35.0
    add_cylinder(bm, (sx, sy - 0.6, sz), 37.0, 39.0, 1.6, segs=32, mat_idx=0)
    add_cylinder(bm, (sx, sy + 0.35, sz), 22.0, 21.0, 0.75, segs=28, mat_idx=1)
    add_cylinder(bm, (sx, sy - 10.0, sz), 6.0, 34.0, 17.5, segs=24, mat_idx=4)
    for k in range(14):
        a = k * (2.0 * math.pi / 14.0)
        add_sphere(bm, (sx + 39.5 * math.cos(a), sy - 2.6 + 1.6 * math.sin(k * 2.0), sz + 39.5 * math.sin(a)), 8.6, 5.2, 8.0, segs=10, rings=7, mat_idx=3)
    # Golden Star Gazebo + Cherry Blossom Trees on the Sky Garden
    for k in range(8):
        a = k * math.pi / 4.0
        add_cylinder(bm, (sx + 10.0 * math.cos(a), sy + 5.4, sz + 10.0 * math.sin(a)), 0.8, 0.7, 10.0, segs=10, mat_idx=1)
    add_sphere(bm, (sx, sy + 11.2, sz), 11.8, 5.6, 11.8, segs=18, rings=8, mat_idx=1)
    add_torus(bm, (sx, sy + 10.4, sz), 11.4, 0.6, 24, 6, (0, 0, 0), mat_idx=2)
    add_sphere(bm, (sx, sy + 17.6, sz), 2.5, 2.5, 2.5, segs=10, rings=8, mat_idx=2)
    for bx, bz in [(-22, -16), (22, -16), (-20, 14), (20, 14)]:
        add_cylinder(bm, (sx + bx, sy + 2.5, sz + bz), 0.7, 0.5, 5.0, segs=7, mat_idx=4)
        add_sphere(bm, (sx + bx, sy + 6.0, sz + bz), 3.6, 3.0, 3.6, segs=9, rings=6, mat_idx=7)

    # 6 Floating Golden Sky Boost Rings creating exhilarating aerial flight highways!
    sky_rings = [
        ((94.0, 68.0, -90.0), (math.pi * 0.5, 0.0, 0.65)),    # Volcano updraft -> Sky Garden
        ((52.0, 67.0, -64.0), (math.pi * 0.5, 0.0, 0.65)),    # Approaching Sky Garden
        ((0.0, 69.0, 1.0), (math.pi * 0.5, 0.0, 0.0)),        # Sky Garden south launch ring
        ((-56.0, 48.0, 56.0), (math.pi * 0.5, 0.0, -0.78)),   # Western Mesa <-> City glide ring
        ((66.0, 44.0, 62.0), (math.pi * 0.5, 0.0, 0.72)),     # Sky Garden -> Harbor dive ring
        ((-78.0, 38.0, -56.0), (math.pi * 0.5, 0.0, -0.60)),  # Forest canopy flight ring
    ]
    for rpos, rrot in sky_rings:
        add_torus(bm, rpos, 8.2, 0.85, 24, 8, rrot, mat_idx=2)
        add_torus(bm, rpos, 6.9, 0.35, 24, 6, rrot, mat_idx=5)

    # High Billowing Horizon Cloud Banks (gives exhilarating altitude parallax when flying!)
    for k in range(10):
        a = k * (2.0 * math.pi / 10.0) + 0.2
        rad = 290.0 + (k % 3) * 45.0
        cx, cz = rad * math.cos(a), rad * math.sin(a)
        cy = 82.0 + (k % 3) * 14.0
        add_sphere(bm, (cx, cy, cz), 26.0, 11.0, 18.0, segs=10, rings=6, mat_idx=3)
        add_sphere(bm, (cx + 18.0, cy - 2.0, cz + 6.0), 18.0, 9.0, 14.0, segs=9, rings=5, mat_idx=3)
        add_sphere(bm, (cx - 16.0, cy - 1.5, cz - 5.0), 17.0, 8.5, 13.0, segs=9, rings=5, mat_idx=3)

    # Organic Crystal Cavern Archway Tunnel between Forest & Volcano
    for k in range(5):
        cx = lerp(-44.0, 44.0, k / 4.0)
        cz = -85.0
        cy = terrain_height(cx, cz)
        add_torus(bm, (cx, cy + 1.0, cz), 12.2, 2.6, 18, 8, (math.pi * 0.5, 0.0, math.pi * 0.5), mat_idx=4)
        add_cylinder(bm, (cx, cy + 5.5, cz - 9.4), 1.6, 0.15, 7.6, segs=6, rot_euler=(0.35, 0.0, 0.0), mat_idx=5 if k % 2 == 0 else 6)
        add_cylinder(bm, (cx, cy + 5.5, cz + 9.4), 1.6, 0.15, 7.6, segs=6, rot_euler=(-0.35, 0.0, 0.0), mat_idx=6 if k % 2 == 0 else 5)

    make_mesh_obj("Collider_SkyGarden_And_Cavern", bm, mats, smooth=True, parent=root)

    manifest["landmarks"].append({"name": "Floating Sky Garden", "biome": "sky_garden", "position": [sx, sy, sz]})
    manifest["landmarks"].append({"name": "Crystal Cavern Archway", "biome": "cavern", "position": [0.0, round(terrain_height(0.0, -85.0), 2), -85.0]})
    manifest["item_spawns"].append({"position": [sx, sy + 1.2, sz - 24.0], "category": "machine_pad", "biome": "sky_garden"})
    for ox, oz, cat in [(0.0, 0.0, "box"), (-14.0, 8.0, "patch"), (14.0, 8.0, "patch"), (0.0, 18.0, "ability")]:
        manifest["item_spawns"].append({"position": [sx + ox, sy + 1.2, sz + oz], "category": cat, "biome": "sky_garden"})
    for cx, cat in [(-24.0, "box"), (0.0, "patch"), (24.0, "ability")]:
        manifest["item_spawns"].append({"position": [cx, round(terrain_height(cx, -85.0) + 1.2, 2), -85.0], "category": cat, "biome": "cavern"})


def build_boost_pads_and_ramps(root, manifest):
    mat_pad = get_mat("BoostPadGlow", (0.12, 0.98, 0.90), roughness=0.18, emissive=(0.12, 0.94, 0.90), emit_strength=1.35)
    mat_ramp = get_mat("RampSunset", (1.0, 0.56, 0.18), roughness=0.32, emissive=(0.98, 0.44, 0.10), emit_strength=0.75)

    pads = [
        (0.0, 48.0, 0.0, 24.0, "city"), (-52.0, 56.0, 35.0, 24.0, "city"), (56.0, 74.0, -35.0, 24.0, "city"),
        (-96.0, 92.0, 25.0, 24.0, "western"), (-136.0, 40.0, 10.0, 24.0, "western"), (-102.0, -82.0, -30.0, 24.0, "forest"),
        (-36.0, -76.0, 85.0, 26.0, "cavern"), (0.0, -85.0, 90.0, 28.0, "cavern"), (48.0, -74.0, 85.0, 26.0, "cavern"),
        (96.0, -48.0, -45.0, 26.0, "volcano"), (158.0, -68.0, -25.0, 28.0, "volcano"),
        (114.0, 26.0, 5.0, 24.0, "harbor"), (106.0, 92.0, 25.0, 24.0, "harbor"), (0.0, -12.0, 0.0, 28.0, "sky_garden"),
    ]
    bm_pad = bmesh.new()
    for x, z, yaw, imp, biome in pads:
        y = 62.2 if biome == "sky_garden" else terrain_height(x, z) + 0.30
        add_box(bm_pad, (x, y, z), 6.4, 0.25, 9.0, yaw_deg=yaw)
        manifest["boost_pads"].append({"position": [round(x, 2), round(y, 2), round(z, 2)], "size": [6.4, 0.25, 9.0], "impulse": imp, "biome": biome})
    make_mesh_obj("BoostPad_GrandIsland_All", bm_pad, mat_pad, smooth=False, parent=root)

    ramps = [
        (0.0, -44.0, 0.0, 20.0, "city"),
        (-124.0, -104.0, -40.0, 20.0, "forest"),
        (118.0, -104.0, 48.0, 32.0, "volcano"),
        (-156.0, 136.0, -45.0, 28.0, "western"),
        (134.0, 158.0, 145.0, 22.0, "harbor"),
        (0.0, -4.0, 180.0, 24.0, "sky_garden"),
    ]
    bm_ramp = bmesh.new()
    for x, z, yaw, vel, biome in ramps:
        y = 62.9 if biome == "sky_garden" else terrain_height(x, z) + 1.05
        add_box(bm_ramp, (x, y, z), 8.8, 2.0, 12.2, yaw_deg=yaw, pitch_deg=-14.0)
        manifest["ramps"].append({"position": [round(x, 2), round(y, 2), round(z, 2)], "size": [8.8, 2.0, 12.2], "launch_velocity": vel, "biome": biome})
    make_mesh_obj("Ramp_GrandIsland_All", bm_ramp, mat_ramp, smooth=False, parent=root)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MAT_CACHE.clear()
    root = bpy.data.objects.new("sunport_city", None)
    link_obj(root)

    manifest = {
        "island": {"name": "Sunport Grand Island", "diameter_m": 520.0, "radius_m": 260.0},
        "boost_pads": [], "ramps": [], "rails": [], "item_spawns": [], "updrafts": [], "landmarks": [],
    }

    build_continuous_terrain(root)
    build_flowing_roads_and_water(root)
    build_city_downtown(root, manifest)
    build_whisperwood_forest(root, manifest)
    build_magma_volcano(root, manifest)
    build_western_frontier(root, manifest)
    build_coastal_harbor(root, manifest)
    build_sky_layer_and_cavern(root, manifest)
    build_boost_pads_and_ramps(root, manifest)

    bpy.context.view_layer.update()
    total_tris = sum(len(o.data.loop_triangles) for o in bpy.data.objects if o.type == "MESH" and (o.data.calc_loop_triangles() or True))
    OUT_GLB.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(OUT_GLB),
        export_format="GLB",
        export_yup=True,
        export_draco_mesh_compression_enable=False,
    )
    OUT_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    size = OUT_GLB.stat().st_size
    print(f"POLISHED GRAND ISLAND EXPORTED: {OUT_GLB.name} | {size:,} bytes ({size/1048576:.2f} MiB) | {total_tris:,} tris")


if __name__ == "__main__":
    main()
