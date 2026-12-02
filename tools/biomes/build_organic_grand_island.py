"""Build Starstride's organic, smoothly-flowing 520 m Kirby Air Ride-style Grand Island.

Generates ONE continuous, smooth-shaded multi-biome island mesh with organic coastline,
seamless vertex-color biome blending (City Downtown, Whisperwood Forest, Magma Volcano,
Redrock Mountain & Western Frontier, Coastal Harbor, Crystal Cavern Underpass, and
Floating Sky Garden), terrain-draped curved avenues/trails, and whimsical rounded
architecture — zero circular biome pads or rigid spoke-wheel roads.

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
# Deterministic Organic Math & Shared Island Height/Biome Field (glTF +Y up)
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
    v00 = hash2(ix, iz)
    v10 = hash2(ix + 1, iz)
    v01 = hash2(ix, iz + 1)
    v11 = hash2(ix + 1, iz + 1)
    return lerp(lerp(v00, v10, ux), lerp(v01, v11, ux), uz)


def fbm(x: float, z: float, octaves: int = 4) -> float:
    total = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for _ in range(octaves):
        total += amp * (value_noise(x * freq, z * freq) * 2.0 - 1.0)
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return total / norm


def coast_radius(theta: float) -> float:
    """Organic asymmetric Kirby Air Ride-style island outline with SE harbor cove."""
    base = 236.0
    base += 19.0 * math.sin(2.0 * theta + 0.55)
    base += 15.0 * math.cos(3.0 * theta - 0.70)
    base += 9.5 * math.sin(5.0 * theta + 1.25)
    base += 5.0 * math.cos(7.0 * theta - 0.40)

    # Carve a natural crescent Harbor Cove bay in the SE (around theta = +0.76 rad, +X/+Z)
    d_cove = math.atan2(math.sin(theta - 0.76), math.cos(theta - 0.76))
    cove_inlet = 64.0 * math.exp(-((d_cove / 0.34) ** 2))
    # Subtle sandy promontory headland for the Lighthouse just east of the cove
    d_head = math.atan2(math.sin(theta - 0.38), math.cos(theta - 0.38))
    headland = 18.0 * math.exp(-((d_head / 0.18) ** 2))
    # Dramatic rocky peninsula in SW Redrock cliff
    d_mesa = math.atan2(math.sin(theta - 2.38), math.cos(theta - 2.38))
    mesa_point = 16.0 * math.exp(-((d_mesa / 0.28) ** 2))
    return base - cove_inlet + headland + mesa_point


def biome_weights(x: float, z: float) -> dict[str, float]:
    """Smooth softmax-like blending weights across all 5 surface biomes (no hard edges)."""
    # Organic domain warp so borders meander naturally like real geography
    wx = x + 22.0 * fbm(x * 0.0085 + 3.1, z * 0.0085 - 1.7, 3)
    wz = z + 22.0 * fbm(x * 0.0085 - 5.4, z * 0.0085 + 2.9, 3)

    anchors = {
        "city": ((0.0, 0.0), 78.0, 1.35),
        "forest": ((-128.0, -108.0), 108.0, 1.05),
        "volcano": ((130.0, -112.0), 102.0, 1.08),
        "western": ((-126.0, 114.0), 108.0, 1.06),
        "harbor": ((124.0, 112.0), 104.0, 1.05),
    }
    raw = {}
    for name, ((cx, cz), sigma, bias) in anchors.items():
        d2 = (wx - cx) ** 2 + (wz - cz) ** 2
        raw[name] = bias * math.exp(-d2 / (2.0 * sigma * sigma))

    # Keep central plaza cleanly city-dominant
    r_center = math.hypot(x, z)
    if r_center < 64.0:
        raw["city"] += 1.6 * smoothstep(64.0, 28.0, r_center)

    total = sum(raw.values()) + 1e-9
    return {k: v / total for k, v in raw.items()}


def river_distance(x: float, z: float) -> float:
    """Distance to an organic winding woodland stream flowing NW Forest -> N City -> SE Harbor."""
    # Curved stream path from (-148, -142) through (-86, -86), (-36, -32), (44, 34), (118, 108)
    pts = [
        (-152.0, -148.0),
        (-118.0, -108.0),
        (-86.0, -90.0),
        (-68.0, -46.0),
        (-42.0, -18.0),
        (16.0, 48.0),
        (78.0, 78.0),
        (124.0, 118.0),
    ]
    best = 1e9
    for i in range(len(pts) - 1):
        ax, az = pts[i]
        bx, bz = pts[i + 1]
        vx, vz = bx - ax, bz - az
        l2 = vx * vx + vz * vz
        t = clamp(((x - ax) * vx + (z - az) * vz) / max(l2, 1e-6), 0.0, 1.0)
        px, pz = ax + t * vx, az + t * vz
        best = min(best, math.hypot(x - px, z - pz))
    return best


def terrain_height(x: float, z: float) -> float:
    """Continuous smooth organic island elevation y(x, z) in glTF +Y meters."""
    r = math.hypot(x, z)
    theta = math.atan2(z, x)
    cr = coast_radius(theta)

    # Underwater seabed dropoff outside organic coastline
    shore_t = smoothstep(cr + 22.0, cr - 18.0, r)
    if shore_t <= 0.001:
        return -4.2

    w = biome_weights(x, z)
    n_broad = fbm(x * 0.012, z * 0.012, 4)
    n_detail = fbm(x * 0.032 + 11.7, z * 0.032 - 4.3, 3)

    # 1. City Valley: gentle terraced sunny meadow/plaza (y = 0.2..4.0m)
    city_h = 0.6 + 1.4 * n_broad + 0.35 * n_detail
    # Flat welcoming plaza bowl in the immediate core
    plaza_flat = smoothstep(56.0, 26.0, r)
    city_h = lerp(city_h, 0.35, plaza_flat)

    # 2. Whisperwood Forest (NW): lush rolling hills (y = 1.5..15.5m)
    d_forest = math.hypot(x + 132.0, z + 116.0)
    hill_a = 11.5 * math.exp(-(((x + 170.0) ** 2 + (z + 82.0) ** 2) / (2.0 * 36.0**2)))
    hill_b = 13.0 * math.exp(-(((x + 92.0) ** 2 + (z + 158.0) ** 2) / (2.0 * 38.0**2)))
    tree_knoll = 7.5 * math.exp(-(((x + 145.0) ** 2 + (z + 130.0) ** 2) / (2.0 * 32.0**2)))
    forest_h = 2.6 + hill_a + hill_b + tree_knoll + 3.6 * n_broad + 1.1 * n_detail
    # Soft natural glade clearing near ruins
    d_ruins = math.hypot(x + 104.0, z + 72.0)
    forest_h = lerp(forest_h, 2.2, smoothstep(26.0, 12.0, d_ruins))

    # 3. Magma Volcano (NE): sweeping volcanic foothills rising organically to 46m caldera
    vx, vz = x - 134.0, z + 118.0
    dv = math.hypot(vx, vz)
    v_ang = math.atan2(vz, vx)
    ridge_mod = 1.0 + 0.14 * math.sin(4.0 * v_ang + 0.6) + 0.08 * math.cos(7.0 * v_ang - 0.4)
    dv_eff = dv / ridge_mod
    cone = 47.0 * math.exp(-((dv_eff / 54.0) ** 2.15))
    # Subtle natural volcanic terraces (softly blended, not harsh boxes)
    cone_soft = cone + 1.2 * math.sin(cone * 0.55) * smoothstep(8.0, 22.0, cone)
    # Carve glowing crater bowl at summit
    crater_carve = 15.0 * smoothstep(23.0, 10.0, dv)
    volcano_h = 2.5 + max(0.0, cone_soft - crater_carve) + 2.4 * n_broad * smoothstep(10.0, 70.0, dv)

    # 4. Redrock Mountain & Western Frontier (SW): canyon valley + organically layered mesas
    # Frontier town sits in a natural sunlit canyon floor around (-94, +94)
    d_town = math.hypot(x + 94.0, z - 94.0)
    # Main high Redrock Mesa peak around (-164, +142) + secondary canyon ridge (-168, +72) & (-96, +168)
    dm1 = math.hypot((x + 164.0) * 0.92, (z - 142.0) * 1.05)
    dm2 = math.hypot((x + 174.0) * 1.0, (z - 72.0) * 0.85)
    dm3 = math.hypot((x + 98.0) * 0.9, (z - 168.0) * 1.15)

    def mesa_profile(dist: float, peak: float, plateau_r: float, base_r: float) -> float:
        t = smoothstep(base_r, plateau_r, dist)
        # Soft geological strata steps blended smoothly
        layered = t + 0.045 * math.sin(t * math.pi * 6.0) * smoothstep(0.05, 0.9, t)
        return peak * clamp(layered, 0.0, 1.0)

    m1 = mesa_profile(dm1, 36.0, 20.0, 68.0)
    m2 = mesa_profile(dm2, 23.0, 13.0, 44.0)
    m3 = mesa_profile(dm3, 21.0, 12.0, 42.0)
    western_h = 2.2 + max(m1, m2, m3) + 2.2 * n_broad + 0.7 * n_detail
    # Carve natural canyon floor for Western Frontier Main Street & Trestle Gulch
    western_h = lerp(western_h, 2.0, smoothstep(38.0, 18.0, d_town))
    # Carve gulch under the timber railroad trestle around (-134, +116)
    d_gulch = math.hypot((x + 132.0) * 1.1, (z - 118.0) * 0.7)
    western_h -= 4.5 * smoothstep(24.0, 8.0, d_gulch) * smoothstep(2.0, 14.0, western_h)

    # 5. Coastal Harbor (SE): gentle sloping sandy bay + rocky Lighthouse headland at (+164, +126)
    d_light = math.hypot(x - 166.0, z - 122.0)
    lighthouse_bluff = 8.5 * smoothstep(34.0, 12.0, d_light)
    harbor_h = 1.6 + lighthouse_bluff + 1.4 * n_broad + 0.4 * n_detail
    # Gentle beach slope into the SE cove
    d_cove_center = math.hypot(x - 148.0, z - 156.0)
    harbor_h = lerp(harbor_h, -1.6, smoothstep(56.0, 24.0, d_cove_center))

    # Smooth biome-weighted blend across the entire island!
    h = (
        w["city"] * city_h
        + w["forest"] * forest_h
        + w["volcano"] * volcano_h
        + w["western"] * western_h
        + w["harbor"] * harbor_h
    )

    # Gently carve the Forest->Harbor woodland creek bed (skip central plaza)
    if r > 44.0 and (x < 0.0 or z > 20.0):
        rd = river_distance(x, z)
        if rd < 11.0 and h < 12.0:
            creek = 2.1 * smoothstep(11.0, 3.0, rd) * smoothstep(12.0, 4.0, h)
            h -= creek

    # Gentle natural coastal bluff/beach transition into ocean
    return lerp(-4.2, h, shore_t)


def terrain_color(x: float, z: float, y: float, slope: float) -> tuple[float, float, float, float]:
    """Vibrant sunlit Kirby Air Ride vertex colors smoothly blended across biomes & elevation."""
    w = biome_weights(x, z)
    n = fbm(x * 0.03 + 7.2, z * 0.03 - 2.8, 3)

    # Bright, joyful Kirby Air Ride daylight palette (stored directly; Blender/glTF handles linear space)
    c_city = (0.44, 0.86, 0.46) if math.hypot(x, z) > 42.0 else (0.94, 0.91, 0.80)
    c_forest = lerp3((0.24, 0.78, 0.34), (0.46, 0.88, 0.40), clamp(0.5 + n * 0.75, 0.0, 1.0))
    c_volcano = lerp3((0.26, 0.22, 0.27), (0.44, 0.26, 0.20), smoothstep(10.0, 36.0, y))
    # Warm stratified terracotta / sunlit ochre bands on Western mesas
    band = 0.5 + 0.5 * math.sin(y * 0.80 + n * 1.3)
    c_western = lerp3((0.88, 0.48, 0.26), (0.96, 0.74, 0.40), band)
    c_harbor = lerp3((0.97, 0.89, 0.62), (0.46, 0.86, 0.48), smoothstep(3.2, 8.5, y))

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

    # Bright golden sandy shoreline near sea level (except volcanic shore)
    sand_t = smoothstep(2.4, -0.2, y) * (1.0 - w["volcano"] * 0.85)
    col = list(lerp3(col, (0.98, 0.90, 0.64), sand_t))

    # Crisp rocky cliff tint on steep slopes
    rock_t = smoothstep(0.36, 0.72, slope)
    rock_col = lerp3((0.58, 0.54, 0.50), (0.80, 0.40, 0.22), w["western"])
    rock_col = lerp3(rock_col, (0.20, 0.17, 0.22), w["volcano"])
    col = list(lerp3(col, rock_col, rock_t * 0.55))

    # Glowing magma rim inside volcano crater
    dv = math.hypot(x - 134.0, z + 118.0)
    if dv < 18.0 and y > 26.0:
        lava_t = smoothstep(18.0, 10.5, dv)
        col = list(lerp3(col, (1.0, 0.45, 0.08), lava_t))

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


def get_mat(name: str, rgb, roughness=0.55, metallic=0.0, emissive=None, emit_strength=0.0):
    if name in MAT_CACHE:
        return MAT_CACHE[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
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
    mat.use_nodes = True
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
        bm,
        cap_ends=True,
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


def add_sphere(bm, center_gltf, rx, ry, rz, segs=12, rings=8, mat_idx=0):
    scale = Matrix.Diagonal((rx, rz, ry, 1.0))
    xform = Matrix.Translation(to_b(center_gltf)) @ scale
    res = bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=rings, radius=1.0, matrix=xform)
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_box(bm, center_gltf, sx, sy, sz, yaw_deg=0.0, pitch_deg=0.0, mat_idx=0):
    rot = Euler((math.radians(pitch_deg), 0.0, math.radians(yaw_deg)), "XYZ").to_matrix().to_4x4()
    scale = Matrix.Diagonal((sx, sz, sy, 1.0))
    xform = Matrix.Translation(to_b(center_gltf)) @ rot @ scale
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=xform)
    for v in res["verts"]:
        for f in v.link_faces:
            f.material_index = mat_idx


def add_torus(bm, center_gltf, major_r, minor_r, maj_segs=24, min_segs=8, rot_euler=(0, 0, 0), mat_idx=0):
    xform = Matrix.Translation(to_b(center_gltf)) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
    ring_verts = []
    for i in range(maj_segs):
        a = 2.0 * math.pi * i / maj_segs
        ca, sa = math.cos(a), math.sin(a)
        ring = []
        for j in range(min_segs):
            b = 2.0 * math.pi * j / min_segs
            r = major_r + minor_r * math.cos(b)
            p = Vector((r * ca, r * sa, minor_r * math.sin(b)))
            ring.append(bm.verts.new(xform @ p))
        ring_verts.append(ring)
    for i in range(maj_segs):
        r0 = ring_verts[i]
        r1 = ring_verts[(i + 1) % maj_segs]
        for j in range(min_segs):
            jn = (j + 1) % min_segs
            f = bm.faces.new((r0[j], r1[j], r1[jn], r0[jn]))
            f.material_index = mat_idx


def add_ribbon(bm, pts_gltf, width, thickness=0.22, mat_idx=0, closed=False):
    """Extrude a smooth curved road/rail/bridge ribbon along 3D glTF points."""
    n = len(pts_gltf)
    if n < 2:
        return
    bpts = [to_b(p) for p in pts_gltf]
    rings = []
    for i in range(n):
        if closed:
            prev_p = bpts[(i - 1) % n]
            next_p = bpts[(i + 1) % n]
            tang = (next_p - prev_p).normalized()
        elif i == 0:
            tang = (bpts[1] - bpts[0]).normalized()
        elif i == n - 1:
            tang = (bpts[-1] - bpts[-2]).normalized()
        else:
            tang = (bpts[i + 1] - bpts[i - 1]).normalized()
        up = Vector((0.0, 0.0, 1.0))
        side = tang.cross(up)
        if side.length < 1e-4:
            side = Vector((1.0, 0.0, 0.0))
        else:
            side.normalize()
        hw = width * 0.5
        ht = thickness
        p = bpts[i]
        v0 = bm.verts.new(p - side * hw)
        v1 = bm.verts.new(p + side * hw)
        v2 = bm.verts.new(p + side * hw - up * ht)
        v3 = bm.verts.new(p - side * hw - up * ht)
        rings.append((v0, v1, v2, v3))

    count = n if closed else n - 1
    for i in range(count):
        a = rings[i]
        b = rings[(i + 1) % n]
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
        steps = samples_per_seg
        for s in range(steps):
            t = s / steps
            t2 = t * t
            t3 = t2 * t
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
# 1. Continuous Organic Sculpted Island Mesh + Ocean
# ---------------------------------------------------------------------------


def build_continuous_terrain(root):
    grid_n = 112
    extent = 278.0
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
            v00 = verts[iz][ix]
            v10 = verts[iz][ix + 1]
            v11 = verts[iz + 1][ix + 1]
            v01 = verts[iz + 1][ix]
            # Skip deep underwater outer cells to save triangles
            if max(heights[iz][ix], heights[iz][ix + 1], heights[iz + 1][ix + 1], heights[iz + 1][ix]) < -3.9:
                continue
            bm.faces.new((v00, v10, v11, v01))

    # Paint smooth vertex colors directly from biome/elevation/slope
    color_layer = bm.loops.layers.color.new("Col")
    bm.normal_update()
    for f in bm.faces:
        for loop in f.loops:
            v = loop.vert
            # Blender (x, y_b, z_b) -> glTF (x, z_b, -y_b)
            gx, gy, gz = v.co.x, v.co.z, -v.co.y
            slope = 1.0 - clamp(v.normal.z, 0.0, 1.0)
            loop[color_layer] = terrain_color(gx, gz, gy, slope)

    mesh = bpy.data.meshes.new("Collider_Ground_Island_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj = bpy.data.objects.new("Collider_Ground_Island", mesh)
    obj.data.materials.append(get_vcol_mat("IslandTerrainVCol", roughness=0.84))
    link_obj(obj, root)

    # Sparkling turquoise ocean disc + shoreline foam ring
    bm_sea = bmesh.new()
    rings = 16
    segs = 64
    sea_rings = []
    for ir in range(rings + 1):
        rad = 100.0 + (390.0 - 100.0) * (ir / rings)
        ring = []
        for s in range(segs):
            th = 2.0 * math.pi * s / segs
            sx, sz = rad * math.cos(th), rad * math.sin(th)
            sy = -0.95 + 0.14 * math.sin(sx * 0.06 + sz * 0.05)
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
            dist_coast = max(0.0, math.hypot(gx, gz) - coast_radius(th))
            t = smoothstep(0.0, 120.0, dist_coast)
            c = lerp3((0.24, 0.88, 0.94), (0.12, 0.48, 0.82), t)
            loop[sea_col] = (c[0], c[1], c[2], 1.0)
    sea_mesh = bpy.data.meshes.new("Island_Ocean_Mesh")
    bm_sea.normal_update()
    bm_sea.to_mesh(sea_mesh)
    bm_sea.free()
    set_smooth(sea_mesh)
    sea_obj = bpy.data.objects.new("Island_Ocean", sea_mesh)
    sea_obj.data.materials.append(get_vcol_mat("OceanVCol", roughness=0.22, metallic=0.05))
    link_obj(sea_obj, root)

    # Soft foam band hugging the asymmetric coastline
    bm_foam = bmesh.new()
    foam_pts = []
    for s in range(96):
        th = 2.0 * math.pi * s / 96
        rad = coast_radius(th) + 1.5
        foam_pts.append((rad * math.cos(th), -0.72, rad * math.sin(th)))
    add_ribbon(bm_foam, foam_pts, width=4.2, thickness=0.08, closed=True)
    make_mesh_obj(
        "Island_ShoreFoam",
        bm_foam,
        get_mat("ShoreFoam", (0.94, 0.98, 1.0), roughness=0.45, emissive=(0.75, 0.92, 1.0), emit_strength=0.18),
        smooth=True,
        parent=root,
    )


# ---------------------------------------------------------------------------
# 2. Organic Curved Roads, Trails & Woodland Creek (draped on terrain!)
# ---------------------------------------------------------------------------


def build_flowing_roads(root):
    # Main sunlit cream-stone flowing loop weaving organically through every biome valley
    loop_ctrl = [
        (0.0, 0.0, 48.0),
        (-52.0, 0.0, 56.0),
        (-96.0, 0.0, 92.0),   # Through Western Frontier Main St
        (-136.0, 0.0, 40.0),
        (-112.0, 0.0, -34.0),
        (-102.0, 0.0, -82.0), # Into Whisperwood Forest Glade
        (-36.0, 0.0, -76.0),  # Northern scenic ridge / Crystal Cavern edge
        (48.0, 0.0, -74.0),
        (96.0, 0.0, -48.0),   # Volcanic foothills
        (114.0, 0.0, 26.0),
        (106.0, 0.0, 92.0),   # Into Coastal Harbor Beachfront
        (56.0, 0.0, 74.0),
    ]
    loop_pts = []
    for x, _, z in catmull_rom(loop_ctrl, samples_per_seg=8, closed=True):
        y = max(0.2, terrain_height(x, z)) + 0.16
        loop_pts.append((x, y, z))

    bm_road = bmesh.new()
    add_ribbon(bm_road, loop_pts, width=10.5, thickness=0.25, mat_idx=0, closed=True)

    # Organic radial plaza connections (curved, NOT rigid compass spokes)
    branches = [
        [(0.0, 0.0, 48.0), (4.0, 0.0, 22.0), (0.0, 0.0, 0.0), (-8.0, 0.0, -34.0), (-36.0, 0.0, -76.0)],
        [(-52.0, 0.0, 56.0), (-26.0, 0.0, 22.0), (0.0, 0.0, 0.0), (34.0, 0.0, -14.0), (96.0, 0.0, -48.0)],
        [(56.0, 0.0, 74.0), (34.0, 0.0, 34.0), (0.0, 0.0, 0.0)],
    ]
    for br in branches:
        pts = [(x, max(0.2, terrain_height(x, z)) + 0.17, z) for x, _, z in catmull_rom(br, samples_per_seg=6)]
        add_ribbon(bm_road, pts, width=8.5, thickness=0.22, mat_idx=0, closed=False)

    # Volcano scenic spiral trail climbing organically to the crater rim!
    volc_ctrl = [
        (96.0, 0.0, -48.0),
        (158.0, 0.0, -68.0),
        (182.0, 0.0, -118.0),
        (158.0, 0.0, -162.0),
        (106.0, 0.0, -152.0),
        (104.0, 0.0, -114.0),
        (124.0, 0.0, -96.0),
    ]
    volc_pts = [(x, terrain_height(x, z) + 0.22, z) for x, _, z in catmull_rom(volc_ctrl, samples_per_seg=7)]
    add_ribbon(bm_road, volc_pts, width=8.0, thickness=0.30, mat_idx=1, closed=False)

    # Western Canyon switchback trail climbing to the Mesa Glide Cliff!
    west_ctrl = [
        (-96.0, 0.0, 92.0),
        (-130.0, 0.0, 148.0),
        (-174.0, 0.0, 166.0),
        (-182.0, 0.0, 134.0),
        (-164.0, 0.0, 142.0),
    ]
    west_pts = [(x, terrain_height(x, z) + 0.22, z) for x, _, z in catmull_rom(west_ctrl, samples_per_seg=7)]
    add_ribbon(bm_road, west_pts, width=7.5, thickness=0.28, mat_idx=2, closed=False)

    make_mesh_obj(
        "Collider_Track_FlowingRoads",
        bm_road,
        [
            get_mat("RoadCreamStone", (0.88, 0.85, 0.78), roughness=0.72),
            get_mat("RoadVolcanicStone", (0.28, 0.25, 0.28), roughness=0.78),
            get_mat("RoadCanyonDirt", (0.76, 0.54, 0.36), roughness=0.85),
        ],
        smooth=True,
        parent=root,
    )

    # Woodland creek water ribbon flowing from Forest to Harbor
    creek_ctrl = [
        (-152.0, 0.0, -148.0),
        (-118.0, 0.0, -108.0),
        (-86.0, 0.0, -90.0),
        (-68.0, 0.0, -46.0),
        (-42.0, 0.0, -18.0),
        (16.0, 0.0, 48.0),
        (78.0, 0.0, 78.0),
        (124.0, 0.0, 118.0),
    ]
    bm_creek = bmesh.new()
    creek_pts = [(x, terrain_height(x, z) + 0.55, z) for x, _, z in catmull_rom(creek_ctrl, samples_per_seg=6)]
    add_ribbon(bm_creek, creek_pts, width=7.5, thickness=0.25, closed=False)
    make_mesh_obj(
        "Visual_WoodlandCreek",
        bm_creek,
        get_mat("CreekWater", (0.22, 0.82, 0.90), roughness=0.18, emissive=(0.1, 0.55, 0.7), emit_strength=0.15),
        smooth=True,
        parent=root,
    )


# ---------------------------------------------------------------------------
# 3. Whimsical Curved Kirby Air Ride Landmarks & Setpieces (Planted on Terrain)
# ---------------------------------------------------------------------------


def build_city_downtown(root, manifest):
    """Curved pastel Kirby Air Ride City Downtown — open grass-fringed plaza, rounded domes, Spire & Parking Deck."""
    mat_ivory = get_mat("CityIvory", (0.96, 0.94, 0.89), roughness=0.45)
    mat_gold = get_mat("CityGold", (1.0, 0.82, 0.25), roughness=0.28, metallic=0.65, emissive=(0.95, 0.72, 0.12), emit_strength=0.35)
    mat_sky = get_mat("CitySkyBlue", (0.36, 0.74, 0.98), roughness=0.35)
    mat_coral = get_mat("CityCoral", (0.98, 0.52, 0.46), roughness=0.42)
    mat_mint = get_mat("CityMint", (0.44, 0.88, 0.70), roughness=0.42)
    mat_lav = get_mat("CityLavender", (0.72, 0.58, 0.96), roughness=0.42)
    mat_glass = get_mat("CityGlass", (0.58, 0.92, 1.0), roughness=0.12, metallic=0.2, emissive=(0.35, 0.85, 1.0), emit_strength=0.45)
    mat_plaza = get_mat("PlazaStone", (0.92, 0.89, 0.80), roughness=0.65)
    mats = [mat_ivory, mat_gold, mat_sky, mat_coral, mat_mint, mat_lav, mat_glass, mat_plaza]

    bm = bmesh.new()
    y0 = terrain_height(0.0, 0.0)
    # Soft stepped circular sunlit Plaza Terrace + Turquoise Fountain Basin
    add_cylinder(bm, (0.0, y0 + 0.15, 0.0), 26.0, 25.0, 0.5, segs=32, mat_idx=7)
    add_cylinder(bm, (0.0, y0 + 0.45, 0.0), 15.0, 14.2, 0.6, segs=28, mat_idx=0)
    add_cylinder(bm, (0.0, y0 + 0.65, 0.0), 11.2, 11.2, 0.35, segs=24, mat_idx=6)

    # Graceful Curved Star Spire at (0, 0)
    add_cylinder(bm, (0.0, y0 + 6.0, 0.0), 5.6, 4.0, 12.0, segs=18, mat_idx=0)
    add_cylinder(bm, (0.0, y0 + 18.0, 0.0), 4.0, 2.5, 13.0, segs=18, mat_idx=2)
    add_cylinder(bm, (0.0, y0 + 29.0, 0.0), 2.5, 1.0, 11.0, segs=18, mat_idx=0)
    add_sphere(bm, (0.0, y0 + 36.5, 0.0), 2.8, 3.2, 2.8, segs=16, rings=10, mat_idx=1)
    add_torus(bm, (0.0, y0 + 20.0, 0.0), 6.2, 0.65, 24, 8, (0.28, 0.15, 0.0), mat_idx=1)
    add_torus(bm, (0.0, y0 + 28.0, 0.0), 4.4, 0.48, 24, 8, (-0.25, 0.2, 0.4), mat_idx=6)

    # Whimsical rounded pastel Kirby Air Ride city towers & domed pavilions (NO sharp boxes!)
    towers = [
        (-34.0, -24.0, 7.5, 16.0, 2, 0),
        (-42.0, 12.0, 8.2, 13.5, 3, 1),
        (-22.0, 38.0, 7.0, 15.0, 4, 0),
        (24.0, -34.0, 8.5, 18.0, 5, 1),
        (46.0, -14.0, 7.2, 14.0, 2, 0),
        (-12.0, -48.0, 6.8, 12.5, 3, 0),
        (16.0, 44.0, 7.6, 13.0, 4, 1),
    ]
    for tx, tz, rad, h, body_m, dome_m in towers:
        ty = terrain_height(tx, tz)
        add_cylinder(bm, (tx, ty + h * 0.5, tz), rad, rad * 0.88, h, segs=16, mat_idx=body_m)
        # Glowing wrap-around observatory window bands
        add_cylinder(bm, (tx, ty + h * 0.62, tz), rad * 0.95, rad * 0.94, 1.8, segs=16, mat_idx=6)
        add_cylinder(bm, (tx, ty + h * 0.30, tz), rad * 0.98, rad * 0.97, 1.4, segs=16, mat_idx=6)
        # Rounded dome roof + golden finial
        add_sphere(bm, (tx, ty + h, tz), rad * 0.88, rad * 0.62, rad * 0.88, segs=16, rings=8, mat_idx=dome_m)
        add_cylinder(bm, (tx, ty + h + rad * 0.72, tz), 0.5, 0.1, 3.0, segs=8, mat_idx=1)

    # Open Curved 2-Story Parking Deck (SE edge of City, X=34..62, Z=14..42)
    px, pz = 48.0, 26.0
    py = terrain_height(px, pz)
    add_cylinder(bm, (px, py + 0.4, pz), 16.5, 16.5, 0.8, segs=24, mat_idx=7)
    add_cylinder(bm, (px, py + 7.2, pz), 16.0, 16.0, 0.9, segs=24, mat_idx=0)
    add_torus(bm, (px, py + 7.9, pz), 15.6, 0.42, 24, 6, (0, 0, 0), mat_idx=2)
    for k in range(6):
        a = k * math.pi / 3.0
        add_cylinder(bm, (px + 13.5 * math.cos(a), py + 3.8, pz + 13.5 * math.sin(a)), 0.9, 0.85, 6.8, segs=10, mat_idx=0)
    # Curved access ramp up to upper parking deck
    ramp_pts = [
        (px - 22.0, terrain_height(px - 22.0, pz + 10.0) + 0.3, pz + 10.0),
        (px - 15.0, py + 3.5, pz + 14.0),
        (px - 6.0, py + 7.3, pz + 12.0),
    ]
    add_ribbon(bm, ramp_pts, width=7.0, thickness=0.6, mat_idx=7)

    make_mesh_obj("Collider_City_Downtown", bm, mats, smooth=True, parent=root)

    # Glowing Curved City Monorail Grind Rail around Plaza
    mono_pts = []
    for k in range(25):
        a = 2.0 * math.pi * k / 24.0
        rx, rz = 30.0 * math.cos(a), 30.0 * math.sin(a)
        ry = terrain_height(rx, rz) + 7.5 + 1.8 * math.sin(2.0 * a)
        mono_pts.append((rx, ry, rz))
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, mono_pts, width=0.95, thickness=0.55, closed=True)
    for k in range(0, 24, 4):
        rx, ry, rz = mono_pts[k]
        gy = terrain_height(rx, rz)
        add_cylinder(bm_rail, (rx, (ry + gy) * 0.5, rz), 0.45, 0.35, ry - gy, segs=8)
    make_mesh_obj(
        "Rail_City_Monorail",
        bm_rail,
        get_mat("NeonRailCyan", (0.22, 0.94, 1.0), roughness=0.2, metallic=0.6, emissive=(0.15, 0.88, 1.0), emit_strength=0.85),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "city_monorail_loop", "points": [[round(v, 2) for v in p] for p in mono_pts]})
    manifest["landmarks"].append({"name": "Sunport Star Spire", "biome": "city", "position": [0.0, round(y0, 2), 0.0]})
    manifest["landmarks"].append({"name": "Open Parking Deck", "biome": "city", "position": [px, round(py, 2), pz]})

    # City machine swap pads on parking deck + plaza spawns
    for i, (mx, mz, my_off) in enumerate([(px - 5.0, pz - 4.0, 7.8), (px + 5.0, pz - 4.0, 7.8), (px, pz + 6.0, 7.8)]):
        manifest["item_spawns"].append({"position": [mx, round(py + my_off, 2), mz], "category": "machine_pad", "biome": "city"})
    for sx, sz, cat in [
        (0.0, 22.0, "patch"),
        (-18.0, 14.0, "box"),
        (18.0, -14.0, "box"),
        (-28.0, -8.0, "ability"),
        (28.0, 4.0, "patch"),
        (0.0, -28.0, "patch"),
        (12.0, 32.0, "box"),
        (-14.0, -30.0, "ability"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.1, 2), sz], "category": cat, "biome": "city"})


def build_whisperwood_forest(root, manifest):
    """Lush Whispy-Woods-inspired Great Tree, fluffy multi-sphere groves, wooden bridge, stone ruins & canopy rail."""
    mat_bark = get_mat("ForestBark", (0.44, 0.28, 0.16), roughness=0.88)
    mat_leaf1 = get_mat("ForestLeafLush", (0.18, 0.66, 0.30), roughness=0.72)
    mat_leaf2 = get_mat("ForestLeafBright", (0.34, 0.80, 0.36), roughness=0.68)
    mat_blossom = get_mat("ForestBlossom", (1.0, 0.68, 0.82), roughness=0.65)
    mat_gold = get_mat("ForestLantern", (1.0, 0.86, 0.30), roughness=0.3, emissive=(1.0, 0.78, 0.18), emit_strength=0.95)
    mat_stone = get_mat("RuinsStone", (0.72, 0.74, 0.68), roughness=0.85)
    mat_rune = get_mat("RuinsRune", (0.28, 0.96, 0.88), roughness=0.25, emissive=(0.2, 0.95, 0.85), emit_strength=0.9)
    mats = [mat_bark, mat_leaf1, mat_leaf2, mat_blossom, mat_gold, mat_stone, mat_rune]

    bm = bmesh.new()
    # Great Ancient Tree at (-145, -130) with hover-through arched root buttresses
    gx, gz = -145.0, -130.0
    gy = terrain_height(gx, gz)
    add_cylinder(bm, (gx, gy + 12.0, gz), 6.2, 4.8, 22.0, segs=14, mat_idx=0)
    # 5 sweeping arched buttress roots leaving wide hover tunnels
    for k in range(5):
        a = k * (2.0 * math.pi / 5.0) + 0.3
        r_pts = [
            (gx + 4.5 * math.cos(a), gy + 7.5, gz + 4.5 * math.sin(a)),
            (gx + 11.5 * math.cos(a), gy + 4.8, gz + 11.5 * math.sin(a)),
            (gx + 18.0 * math.cos(a), terrain_height(gx + 18.0 * math.cos(a), gz + 18.0 * math.sin(a)) - 0.5, gz + 18.0 * math.sin(a)),
        ]
        add_ribbon(bm, r_pts, width=3.2, thickness=2.6, mat_idx=0)
    # Billowing multi-puff lush canopy + glowing hanging fruit lanterns
    canopy_puffs = [
        (0, 26.0, 0, 14.5, 9.5, 14.5, 1),
        (-11, 23.0, -7, 10.5, 7.5, 10.5, 2),
        (11, 23.5, -6, 10.0, 7.5, 10.0, 2),
        (-8, 22.5, 10, 10.0, 7.0, 10.0, 1),
        (9, 22.0, 9, 9.5, 7.0, 9.5, 2),
        (0, 32.0, 0, 10.0, 7.0, 10.0, 2),
        (-6, 27.5, 5, 5.5, 4.5, 5.5, 3),
        (7, 26.5, -3, 5.0, 4.0, 5.0, 3),
    ]
    for ox, oy, oz, rx, ry, rz, mi in canopy_puffs:
        add_sphere(bm, (gx + ox, gy + oy, gz + oz), rx, ry, rz, segs=12, rings=8, mat_idx=mi)
    for k in range(8):
        a = k * math.pi / 4.0
        add_sphere(bm, (gx + 12.5 * math.cos(a), gy + 16.5, gz + 12.5 * math.sin(a)), 1.0, 1.2, 1.0, segs=8, rings=6, mat_idx=4)

    # Organic woodland grove scattered naturally across NW hills & transitions into City/Western
    trees = [
        (-182, -98, 1.2, 1), (-166, -74, 1.0, 2), (-190, -142, 1.3, 1), (-124, -172, 1.15, 2),
        (-96, -158, 1.25, 3), (-74, -138, 1.0, 1), (-68, -104, 0.95, 2), (-82, -52, 0.9, 3),
        (-146, -64, 1.1, 1), (-174, -46, 1.05, 2), (-106, -124, 0.95, 1), (-158, -166, 1.2, 2),
        (-60, -28, 0.85, 3), (-46, -66, 0.9, 1), (-132, -26, 1.0, 2), (-162, -16, 1.1, 1),
    ]
    for tx, tz, sc, mi in trees:
        ty = terrain_height(tx, tz)
        if ty < 0.2:
            continue
        add_cylinder(bm, (tx, ty + 3.6 * sc, tz), 1.1 * sc, 0.75 * sc, 7.5 * sc, segs=8, mat_idx=0)
        add_sphere(bm, (tx, ty + 8.5 * sc, tz), 4.6 * sc, 3.8 * sc, 4.6 * sc, segs=10, rings=7, mat_idx=mi)
        add_sphere(bm, (tx + 1.8 * sc, ty + 7.2 * sc, tz - 1.2 * sc), 3.1 * sc, 2.6 * sc, 3.1 * sc, segs=8, rings=6, mat_idx=mi)

    # Sunlit Mossy Stone Ruins Circle at (-104, -72)
    rx, rz = -104.0, -72.0
    ry = terrain_height(rx, rz)
    add_cylinder(bm, (rx, ry + 0.25, rz), 10.5, 10.0, 0.6, segs=20, mat_idx=5)
    add_torus(bm, (rx, ry + 0.55, rz), 7.5, 0.38, 24, 6, (0, 0, 0), mat_idx=6)
    for k in range(6):
        a = k * math.pi / 3.0 + 0.2
        px, pz = rx + 9.2 * math.cos(a), rz + 9.2 * math.sin(a)
        ph = 5.5 + (k % 2) * 2.2
        add_cylinder(bm, (px, ry + ph * 0.5, pz), 1.05, 0.9, ph, segs=8, mat_idx=5)

    # Arched Wooden Creek Bridge at (-86, -90)
    b_pts = [(-95.0, terrain_height(-95.0, -96.0) + 0.4, -96.0), (-86.0, terrain_height(-86.0, -90.0) + 2.8, -90.0), (-77.0, terrain_height(-77.0, -84.0) + 0.4, -84.0)]
    add_ribbon(bm, b_pts, width=7.2, thickness=0.65, mat_idx=0)

    make_mesh_obj("Collider_Forest_Whisperwood", bm, mats, smooth=True, parent=root)

    # Sweeping Elevated Canopy Vine Grind Rail
    rail_ctrl = [
        (-86.0, terrain_height(-86.0, -142.0) + 7.0, -142.0),
        (-126.0, gy + 14.0, -146.0),
        (-156.0, gy + 13.0, -112.0),
        (-142.0, terrain_height(-142.0, -74.0) + 7.5, -74.0),
    ]
    rail_pts = catmull_rom(rail_ctrl, samples_per_seg=6)
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rail_pts, width=0.95, thickness=0.55)
    make_mesh_obj(
        "Rail_Forest_CanopyVine",
        bm_rail,
        get_mat("VineRailGreen", (0.45, 0.96, 0.42), roughness=0.35, emissive=(0.25, 0.85, 0.25), emit_strength=0.45),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "forest_canopy_vine", "points": [[round(v, 2) for v in p] for p in rail_pts]})
    manifest["landmarks"].append({"name": "Whisperwood Great Tree", "biome": "forest", "position": [gx, round(gy, 2), gz]})
    manifest["landmarks"].append({"name": "Mossy Stone Ruins", "biome": "forest", "position": [rx, round(ry, 2), rz]})
    manifest["item_spawns"].append({"position": [rx, round(ry + 1.2, 2), rz], "category": "machine_pad", "biome": "forest"})
    for sx, sz, cat in [
        (-145.0, -114.0, "box"), (-162.0, -124.0, "patch"), (-124.0, -148.0, "patch"),
        (-114.0, -84.0, "box"), (-166.0, -88.0, "ability"), (-90.0, -118.0, "patch"),
        (-136.0, -86.0, "patch"), (-174.0, -138.0, "box"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "forest"})


def build_magma_volcano(root, manifest):
    """Volcanic magma crater lake, glowing thermal updraft rings, basalt spires, lava cascades & summit rim rail."""
    mat_basalt = get_mat("VolcanoBasalt", (0.16, 0.14, 0.18), roughness=0.82)
    mat_lava = get_mat("VolcanoLava", (1.0, 0.36, 0.05), roughness=0.25, emissive=(1.0, 0.40, 0.05), emit_strength=2.2)
    mat_updraft = get_mat("ThermalUpdraft", (1.0, 0.82, 0.28), roughness=0.2, emissive=(1.0, 0.78, 0.22), emit_strength=1.4)
    mat_crystal = get_mat("MagmaCrystal", (1.0, 0.56, 0.12), roughness=0.2, metallic=0.1, emissive=(1.0, 0.48, 0.08), emit_strength=1.2)
    mats = [mat_basalt, mat_lava, mat_updraft, mat_crystal]

    bm = bmesh.new()
    vx, vz = 134.0, -118.0
    # Glowing Molten Crater Lake at summit core
    add_cylinder(bm, (vx, 34.0, vz), 14.5, 15.0, 1.5, segs=24, mat_idx=1)

    # Shimmering Rising Thermal Updraft Column Rings launching to y = 72m!
    for k in range(7):
        ry = 38.0 + k * 5.2
        rr = 11.0 + 2.8 * math.sin(k * 0.9)
        add_torus(bm, (vx, ry, vz), rr, 0.45, 24, 6, (0.12 * math.sin(k), 0.12 * math.cos(k), 0.0), mat_idx=2)

    # Sculpted jagged volcanic crags & hexagonal basalt spire clusters
    crags = [
        (168, -144, 5.5, 16.0), (176, -98, 4.8, 13.0), (144, -170, 5.2, 15.0),
        (98, -158, 4.5, 12.0), (88, -94, 4.2, 11.0), (118, -62, 4.0, 10.0),
        (164, -64, 4.4, 11.5), (192, -124, 5.0, 14.0),
    ]
    for cx, cz, cr, ch in crags:
        cy = terrain_height(cx, cz)
        add_cylinder(bm, (cx, cy + ch * 0.45, cz), cr, cr * 0.45, ch, segs=6, mat_idx=0)
        add_cylinder(bm, (cx + cr * 0.7, cy + ch * 0.3, cz - cr * 0.5), cr * 0.65, cr * 0.25, ch * 0.68, segs=6, mat_idx=0)
        add_cylinder(bm, (cx - cr * 0.5, cy + ch * 0.28, cz + cr * 0.6), cr * 0.45, 0.2, ch * 0.55, segs=6, mat_idx=3)

    # Flowing molten lava ribbons running naturally down volcano gullies
    lava_streams = [
        [(122, 44.5, -104), (108, 30.0, -90), (96, 15.0, -76), (86, 4.0, -64)],
        [(148, 44.0, -104), (164, 28.0, -88), (176, 12.0, -72), (184, 2.5, -56)],
    ]
    for st in lava_streams:
        pts = [(x, terrain_height(x, z) + 0.35, z) for x, _, z in catmull_rom(st, samples_per_seg=5)]
        add_ribbon(bm, pts, width=4.2, thickness=0.35, mat_idx=1)

    make_mesh_obj("Collider_Volcano_Caldera", bm, mats, smooth=True, parent=root)

    # Exposed Crater-Rim Grind Rail
    rim_pts = []
    for k in range(17):
        a = -0.3 + (k / 16.0) * 4.3
        rx, rz = vx + 22.0 * math.cos(a), vz + 22.0 * math.sin(a)
        ry = terrain_height(rx, rz) + 2.2
        rim_pts.append((rx, ry, rz))
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rim_pts, width=0.95, thickness=0.55)
    make_mesh_obj(
        "Rail_Volcano_CraterRim",
        bm_rail,
        get_mat("RailEmberOrange", (1.0, 0.55, 0.14), roughness=0.25, metallic=0.5, emissive=(1.0, 0.42, 0.08), emit_strength=0.95),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "volcano_crater_rim", "points": [[round(v, 2) for v in p] for p in rim_pts]})
    manifest["updrafts"].append({
        "id": "volcano_crater_thermal",
        "position": [vx, 34.0, vz],
        "radius": 20.0,
        "height": 72.0,
        "lift": 42.0,
        "biome": "volcano",
    })
    manifest["landmarks"].append({"name": "Magma Caldera Peak", "biome": "volcano", "position": [vx, 45.0, vz]})
    manifest["item_spawns"].append({"position": [100.0, round(terrain_height(100.0, -72.0) + 1.2, 2), -72.0], "category": "machine_pad", "biome": "volcano"})
    for sx, sz, cat in [
        (114.0, -108.0, "box"), (154.0, -110.0, "patch"), (134.0, -142.0, "box"),
        (166.0, -86.0, "ability"), (108.0, -138.0, "patch"), (144.0, -82.0, "patch"),
        (120.0, -82.0, "ability"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "volcano"})


def build_western_frontier(root, manifest):
    """Mountain / Western Frontier: Sandstone Arch, Frontier Saloon Town, Water Tower, Windmill, Trestle Bridge, Mine Rails & Cacti."""
    mat_rock = get_mat("WesternRedrock", (0.76, 0.36, 0.20), roughness=0.86)
    mat_ochre = get_mat("WesternOchre", (0.88, 0.62, 0.34), roughness=0.84)
    mat_wood = get_mat("WesternTimber", (0.50, 0.31, 0.17), roughness=0.85)
    mat_wood_lt = get_mat("WesternPine", (0.68, 0.48, 0.28), roughness=0.82)
    mat_roof = get_mat("WesternRoof", (0.34, 0.20, 0.14), roughness=0.82)
    mat_iron = get_mat("WesternIron", (0.28, 0.28, 0.32), roughness=0.45, metallic=0.75)
    mat_cactus = get_mat("WesternCactus", (0.24, 0.60, 0.28), roughness=0.72)
    mat_gold = get_mat("WesternGold", (1.0, 0.80, 0.22), roughness=0.25, metallic=0.7, emissive=(0.95, 0.68, 0.12), emit_strength=0.4)
    mats = [mat_rock, mat_ochre, mat_wood, mat_wood_lt, mat_roof, mat_iron, mat_cactus, mat_gold]

    bm = bmesh.new()

    # Giant Curved Fly-Through Natural Sandstone Arch spanning (-146, 128) -> (-114, 108)
    arch_pts = []
    for k in range(15):
        t = k / 14.0
        ang = t * math.pi
        ax = lerp(-146.0, -112.0, t)
        az = lerp(130.0, 108.0, t)
        base_y = min(terrain_height(-146.0, 130.0), terrain_height(-112.0, 108.0))
        ay = base_y + 24.0 * math.sin(ang) + 2.0
        arch_pts.append((ax, ay, az))
    add_ribbon(bm, arch_pts, width=7.5, thickness=5.8, mat_idx=0)

    # Charming Western Frontier Town nestled in the natural canyon flat around (-94, +94)
    def build_frontier_building(bx, bz, w, h, d, yaw_deg, wall_m=3):
        by = terrain_height(bx, bz)
        add_box(bm, (bx, by + h * 0.5, bz), w, h, d, yaw_deg=yaw_deg, mat_idx=wall_m)
        # Classic Western false-front stepped parapet
        rad = math.radians(yaw_deg)
        fx, fz = -math.sin(rad) * (d * 0.48), -math.cos(rad) * (d * 0.48)
        add_box(bm, (bx + fx, by + h + 1.4, bz + fz), w * 0.92, 2.8, 0.8, yaw_deg=yaw_deg, mat_idx=2)
        add_box(bm, (bx, by + h + 0.35, bz), w + 0.8, 0.7, d + 0.8, yaw_deg=yaw_deg, mat_idx=4)
        # Porch canopy
        add_box(bm, (bx + fx * 1.35, by + 3.6, bz + fz * 1.35), w * 0.96, 0.45, 2.8, yaw_deg=yaw_deg, mat_idx=4)

    build_frontier_building(-82.0, 82.0, 11.0, 7.2, 8.5, yaw_deg=35.0, wall_m=3)   # Saloon
    build_frontier_building(-106.0, 80.0, 9.5, 6.2, 8.0, yaw_deg=-25.0, wall_m=2)  # General Store
    build_frontier_building(-80.0, 104.0, 8.8, 5.8, 7.5, yaw_deg=140.0, wall_m=3)  # Sheriff Outpost
    # Gold sheriff star accent
    sy = terrain_height(-80.0, 104.0)
    add_sphere(bm, (-82.5, sy + 7.2, 101.5), 0.9, 0.9, 0.4, segs=8, rings=6, mat_idx=7)

    # Tall Wooden Frontier Water Tower at (-72, 118)
    wtx, wtz = -72.0, 118.0
    wty = terrain_height(wtx, wtz)
    for ox, oz in [(-2.2, -2.2), (2.2, -2.2), (-2.2, 2.2), (2.2, 2.2)]:
        add_cylinder(bm, (wtx + ox, wty + 5.0, wtz + oz), 0.45, 0.38, 10.2, segs=6, mat_idx=2)
    add_cylinder(bm, (wtx, wty + 12.6, wtz), 3.6, 3.5, 5.4, segs=14, mat_idx=3)
    add_cylinder(bm, (wtx, wty + 16.6, wtz), 4.0, 0.2, 2.8, segs=14, mat_idx=4)

    # Ranch Windmill at (-112, 66)
    wmx, wmz = -112.0, 66.0
    wmy = terrain_height(wmx, wmz)
    add_cylinder(bm, (wmx, wmy + 7.0, wmz), 2.2, 0.65, 14.0, segs=8, mat_idx=2)
    add_sphere(bm, (wmx, wmy + 14.2, wmz), 0.9, 0.9, 1.3, segs=8, rings=6, mat_idx=5)
    for k in range(8):
        a = k * math.pi / 4.0
        add_box(bm, (wmx + 2.6 * math.cos(a), wmy + 14.2 + 2.6 * math.sin(a), wmz - 1.2), 0.75, 4.8, 0.18, yaw_deg=0.0, mat_idx=3)

    # Elevated Curved Timber Railroad Trestle Bridge spanning the Canyon Gulch
    trestle_ctrl = [
        (-112.0, terrain_height(-112.0, 128.0) + 1.0, 128.0),
        (-132.0, terrain_height(-132.0, 118.0) + 9.5, 118.0),
        (-152.0, terrain_height(-152.0, 104.0) + 1.5, 104.0),
    ]
    trestle_pts = catmull_rom(trestle_ctrl, samples_per_seg=6)
    add_ribbon(bm, trestle_pts, width=6.2, thickness=1.1, mat_idx=2)
    for i in range(2, len(trestle_pts) - 1, 2):
        px, py, pz = trestle_pts[i]
        gy = terrain_height(px, pz)
        if py - gy > 1.5:
            add_cylinder(bm, (px - 1.8, (py + gy) * 0.5, pz), 0.55, 0.45, py - gy, segs=6, mat_idx=2)
            add_cylinder(bm, (px + 1.8, (py + gy) * 0.5, pz), 0.55, 0.45, py - gy, segs=6, mat_idx=2)

    # Stylized Saguaro Cacti scattered naturally across the terracotta slopes
    cacti = [
        (-66, 72, 1.0), (-58, 106, 1.15), (-88, 134, 1.1), (-116, 152, 1.2),
        (-148, 86, 1.05), (-166, 112, 1.25), (-140, 62, 0.95), (-102, 50, 1.0),
        (-74, 142, 1.1), (-128, 174, 1.2), (-188, 116, 1.15), (-154, 166, 1.0),
    ]
    for cx, cz, sc in cacti:
        cy = terrain_height(cx, cz)
        if cy < 0.2:
            continue
        add_cylinder(bm, (cx, cy + 2.3 * sc, cz), 0.52 * sc, 0.46 * sc, 4.6 * sc, segs=8, mat_idx=6)
        add_sphere(bm, (cx, cy + 4.6 * sc, cz), 0.48 * sc, 0.48 * sc, 0.48 * sc, segs=8, rings=6, mat_idx=6)
        add_cylinder(bm, (cx + 0.95 * sc, cy + 3.0 * sc, cz), 0.34 * sc, 0.32 * sc, 1.8 * sc, segs=6, mat_idx=6)
        add_cylinder(bm, (cx - 0.95 * sc, cy + 2.5 * sc, cz), 0.34 * sc, 0.32 * sc, 1.6 * sc, segs=6, mat_idx=6)

    make_mesh_obj("Collider_Western_Frontier", bm, mats, smooth=True, parent=root)

    # Mine-Cart Iron Grind Rail curving from the Trestle Bridge up to the Mesa Rim
    rail_ctrl = [
        (-102.0, terrain_height(-102.0, 128.0) + 2.0, 128.0),
        (-132.0, terrain_height(-132.0, 118.0) + 10.8, 118.0),
        (-156.0, terrain_height(-156.0, 104.0) + 3.5, 104.0),
        (-174.0, terrain_height(-174.0, 126.0) + 3.0, 126.0),
    ]
    rail_pts = catmull_rom(rail_ctrl, samples_per_seg=6)
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rail_pts, width=0.95, thickness=0.55)
    make_mesh_obj(
        "Rail_Western_MineTrack",
        bm_rail,
        get_mat("WesternMineRail", (0.98, 0.78, 0.26), roughness=0.3, metallic=0.65, emissive=(0.85, 0.58, 0.10), emit_strength=0.45),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "western_mine_track", "points": [[round(v, 2) for v in p] for p in rail_pts]})
    manifest["updrafts"].append({
        "id": "western_canyon_thermal",
        "position": [-128.0, round(terrain_height(-128.0, 118.0) + 2.0, 2), 118.0],
        "radius": 14.0,
        "height": 48.0,
        "lift": 30.0,
        "biome": "western",
    })
    manifest["landmarks"].append({"name": "Redrock Mesa Cliff", "biome": "western", "position": [-164.0, round(terrain_height(-164.0, 142.0), 2), 142.0]})
    manifest["landmarks"].append({"name": "Frontier Saloon Town", "biome": "western", "position": [-94.0, round(terrain_height(-94.0, 94.0), 2), 94.0]})
    manifest["item_spawns"].append({"position": [-94.0, round(terrain_height(-94.0, 94.0) + 1.1, 2), 94.0], "category": "machine_pad", "biome": "western"})
    for sx, sz, cat in [
        (-164.0, 142.0, "box"), (-154.0, 138.0, "patch"), (-118.0, 108.0, "patch"),
        (-86.0, 92.0, "box"), (-146.0, 100.0, "ability"), (-106.0, 142.0, "patch"),
        (-174.0, 74.0, "box"), (-124.0, 76.0, "ability"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(terrain_height(sx, sz) + 1.2, 2), sz], "category": cat, "biome": "western"})


def build_coastal_harbor(root, manifest):
    """Sunny Coastal Harbor: Striped Lighthouse on rocky headland, wooden piers, Cargo Tugboat ramp, containers & curved palms."""
    mat_wood = get_mat("HarborPierWood", (0.56, 0.39, 0.24), roughness=0.85)
    mat_white = get_mat("LighthouseWhite", (0.97, 0.96, 0.94), roughness=0.45)
    mat_red = get_mat("LighthouseRed", (0.92, 0.24, 0.22), roughness=0.45)
    mat_glow = get_mat("LighthouseGlow", (1.0, 0.92, 0.55), roughness=0.15, emissive=(1.0, 0.88, 0.42), emit_strength=1.8)
    mat_c1 = get_mat("ContainerBlue", (0.20, 0.58, 0.92), roughness=0.55)
    mat_c2 = get_mat("ContainerYellow", (0.98, 0.78, 0.20), roughness=0.55)
    mat_palm = get_mat("PalmLeaf", (0.22, 0.72, 0.34), roughness=0.68)
    mat_hull = get_mat("TugHull", (0.18, 0.30, 0.48), roughness=0.5)
    mats = [mat_wood, mat_white, mat_red, mat_glow, mat_c1, mat_c2, mat_palm, mat_hull]

    bm = bmesh.new()

    # Striped Coastal Lighthouse perched on sculpted headland at (+166, +122)
    lx, lz = 166.0, 122.0
    ly = terrain_height(lx, lz)
    for k in range(6):
        h0 = ly + k * 4.2
        r0 = 4.6 - k * 0.32
        r1 = 4.6 - (k + 1) * 0.32
        add_cylinder(bm, (lx, h0 + 2.1, lz), r0, r1, 4.25, segs=18, mat_idx=1 if k % 2 == 0 else 2)
    add_cylinder(bm, (lx, ly + 26.8, lz), 2.8, 2.8, 3.2, segs=16, mat_idx=3)
    add_sphere(bm, (lx, ly + 29.0, lz), 3.0, 2.4, 3.0, segs=16, rings=8, mat_idx=2)

    # 2 Wooden Shipping Piers jutting gracefully into the SE Crescent Cove
    piers = [
        [(108.0, 1.5, 118.0), (128.0, 1.4, 140.0), (144.0, 1.4, 158.0)],
        [(132.0, 1.6, 102.0), (148.0, 1.5, 122.0), (160.0, 1.5, 136.0)],
    ]
    for p in piers:
        add_ribbon(bm, p, width=8.0, thickness=0.9, mat_idx=0)
        for px, py, pz in p:
            add_cylinder(bm, (px - 2.6, py - 2.4, pz), 0.48, 0.45, 5.0, segs=8, mat_idx=0)
            add_cylinder(bm, (px + 2.6, py - 2.4, pz), 0.48, 0.45, 5.0, segs=8, mat_idx=0)

    # Moored Cargo Tugboat angled as a playable dockside jump ramp
    add_box(bm, (134.0, 2.2, 162.0), 7.5, 3.4, 16.0, yaw_deg=-35.0, pitch_deg=-10.0, mat_idx=7)
    add_box(bm, (131.0, 4.6, 158.0), 3.6, 3.2, 4.5, yaw_deg=-35.0, mat_idx=1)

    # Colorful Container Stunt Yard along the sunny harbor promenade
    containers = [
        (92.0, 108.0, 4.2, 3.2, 9.0, 20.0, 4),
        (98.0, 98.0, 4.2, 3.2, 9.0, 20.0, 5),
        (98.0, 98.0, 4.2, 3.2, 9.0, 20.0, 2),
        (114.0, 88.0, 4.2, 3.2, 9.0, -15.0, 4),
    ]
    for idx, (cx, cz, sx, sy, sz, yaw, mi) in enumerate(containers):
        cy = terrain_height(cx, cz) + (sy * 0.5 if idx != 2 else sy * 1.5)
        add_box(bm, (cx, cy, cz), sx, sy, sz, yaw_deg=yaw, mat_idx=mi)

    # Curved Seaside Palm Trees framing the sandy cove beach
    palms = [
        (82, 128), (94, 144), (110, 158), (154, 104), (174, 96), (144, 82), (76, 98), (124, 72),
    ]
    for px, pz in palms:
        py = terrain_height(px, pz)
        if py < 0.0:
            continue
        p_pts = [(px, py, pz), (px + 1.2, py + 4.5, pz + 0.8), (px + 2.8, py + 9.0, pz + 1.6)]
        add_ribbon(bm, p_pts, width=0.85, thickness=0.75, mat_idx=0)
        for k in range(5):
            a = k * (2.0 * math.pi / 5.0)
            f_pts = [
                (px + 2.8, py + 9.2, pz + 1.6),
                (px + 2.8 + 2.8 * math.cos(a), py + 9.8, pz + 1.6 + 2.8 * math.sin(a)),
                (px + 2.8 + 5.0 * math.cos(a), py + 7.6, pz + 1.6 + 5.0 * math.sin(a)),
            ]
            add_ribbon(bm, f_pts, width=1.4, thickness=0.18, mat_idx=6)

    make_mesh_obj("Collider_Harbor_Cove", bm, mats, smooth=True, parent=root)

    # Sweeping Harbor Boardwalk Grind Rail
    rail_ctrl = [
        (84.0, terrain_height(84.0, 124.0) + 3.0, 124.0),
        (114.0, 4.5, 120.0),
        (146.0, 5.5, 114.0),
        (164.0, ly + 4.0, 126.0),
    ]
    rail_pts = catmull_rom(rail_ctrl, samples_per_seg=6)
    bm_rail = bmesh.new()
    add_ribbon(bm_rail, rail_pts, width=0.95, thickness=0.55)
    make_mesh_obj(
        "Rail_Harbor_Boardwalk",
        bm_rail,
        get_mat("HarborRailAqua", (0.20, 0.92, 0.88), roughness=0.25, metallic=0.5, emissive=(0.15, 0.85, 0.85), emit_strength=0.6),
        smooth=True,
        parent=root,
    )
    manifest["rails"].append({"id": "harbor_boardwalk", "points": [[round(v, 2) for v in p] for p in rail_pts]})
    manifest["landmarks"].append({"name": "Coastal Lighthouse", "biome": "harbor", "position": [lx, round(ly, 2), lz]})
    manifest["item_spawns"].append({"position": [112.0, round(terrain_height(112.0, 108.0) + 1.1, 2), 108.0], "category": "machine_pad", "biome": "harbor"})
    for sx, sz, cat in [
        (128.0, 140.0, "patch"), (148.0, 122.0, "box"), (96.0, 118.0, "patch"),
        (158.0, 116.0, "ability"), (88.0, 92.0, "box"), (124.0, 96.0, "patch"),
    ]:
        manifest["item_spawns"].append({"position": [sx, round(max(1.8, terrain_height(sx, sz) + 1.2), 2), sz], "category": cat, "biome": "harbor"})


def build_sky_garden_and_cavern(root, manifest):
    """Floating Sky Garden at y = 60m + Organic Hillside Crystal Cavern between Forest & Volcano."""
    mat_grass = get_mat("SkyGrass", (0.34, 0.84, 0.46), roughness=0.68)
    mat_marble = get_mat("SkyMarble", (0.98, 0.97, 0.94), roughness=0.38)
    mat_gold = get_mat("SkyGold", (1.0, 0.84, 0.24), roughness=0.25, metallic=0.75, emissive=(0.95, 0.72, 0.14), emit_strength=0.55)
    mat_cloud = get_mat("SkyCloud", (0.98, 0.99, 1.0), roughness=0.85, emissive=(0.85, 0.92, 1.0), emit_strength=0.22)
    mat_rock = get_mat("SkyUnderside", (0.64, 0.60, 0.56), roughness=0.85)
    mat_crys1 = get_mat("CavernCyan", (0.22, 0.94, 1.0), roughness=0.18, emissive=(0.15, 0.88, 1.0), emit_strength=1.2)
    mat_crys2 = get_mat("CavernAmethyst", (0.78, 0.36, 1.0), roughness=0.18, emissive=(0.68, 0.26, 0.98), emit_strength=1.1)
    mats = [mat_grass, mat_marble, mat_gold, mat_cloud, mat_rock, mat_crys1, mat_crys2]

    bm = bmesh.new()
    sx, sy, sz = 0.0, 60.0, -35.0
    # Sculpted floating lawn disc + tapered rocky underside + fluffy ring clouds
    add_cylinder(bm, (sx, sy - 0.6, sz), 36.0, 38.0, 1.6, segs=32, mat_idx=0)
    add_cylinder(bm, (sx, sy + 0.35, sz), 21.0, 20.0, 0.7, segs=28, mat_idx=1)
    add_cylinder(bm, (sx, sy - 9.5, sz), 6.0, 33.0, 16.5, segs=24, mat_idx=4)
    for k in range(12):
        a = k * (2.0 * math.pi / 12.0)
        add_sphere(bm, (sx + 38.5 * math.cos(a), sy - 2.5 + 1.4 * math.sin(k * 2.0), sz + 38.5 * math.sin(a)), 8.0, 4.8, 7.5, segs=10, rings=7, mat_idx=3)
    # Golden Star Gazebo Pavilion
    for k in range(8):
        a = k * math.pi / 4.0
        add_cylinder(bm, (sx + 9.5 * math.cos(a), sy + 5.0, sz + 9.5 * math.sin(a)), 0.75, 0.65, 9.2, segs=10, mat_idx=1)
    add_sphere(bm, (sx, sy + 10.5, sz), 11.2, 5.2, 11.2, segs=18, rings=8, mat_idx=1)
    add_torus(bm, (sx, sy + 9.8, sz), 10.8, 0.55, 24, 6, (0, 0, 0), mat_idx=2)
    add_sphere(bm, (sx, sy + 16.5, sz), 2.2, 2.2, 2.2, segs=10, rings=8, mat_idx=2)
    # Radiant South Launch Ring
    add_torus(bm, (sx, sy + 6.5, sz + 34.0), 7.5, 0.75, 24, 8, (math.pi * 0.5, 0.0, 0.0), mat_idx=2)

    # Organic Crystal Archway Tunnel between Forest & Volcano (x = -46..+46, z = -85)
    for k in range(5):
        cx = lerp(-44.0, 44.0, k / 4.0)
        cz = -85.0
        cy = terrain_height(cx, cz)
        add_torus(bm, (cx, cy + 1.0, cz), 11.5, 2.4, 18, 8, (math.pi * 0.5, 0.0, math.pi * 0.5), mat_idx=4)
        add_cylinder(bm, (cx, cy + 5.0, cz - 9.0), 1.4, 0.15, 7.0, segs=6, rot_euler=(0.35, 0.0, 0.0), mat_idx=5 if k % 2 == 0 else 6)
        add_cylinder(bm, (cx, cy + 5.0, cz + 9.0), 1.4, 0.15, 7.0, segs=6, rot_euler=(-0.35, 0.0, 0.0), mat_idx=6 if k % 2 == 0 else 5)

    make_mesh_obj("Collider_SkyGarden_And_Cavern", bm, mats, smooth=True, parent=root)

    manifest["landmarks"].append({"name": "Floating Sky Garden", "biome": "sky_garden", "position": [sx, sy, sz]})
    manifest["landmarks"].append({"name": "Crystal Cavern Archway", "biome": "cavern", "position": [0.0, round(terrain_height(0.0, -85.0), 2), -85.0]})
    manifest["item_spawns"].append({"position": [sx, sy + 1.2, sz - 24.0], "category": "machine_pad", "biome": "sky_garden"})
    for ox, oz, cat in [(0.0, 0.0, "box"), (-14.0, 8.0, "patch"), (14.0, 8.0, "patch"), (0.0, 18.0, "ability")]:
        manifest["item_spawns"].append({"position": [sx + ox, sy + 1.2, sz + oz], "category": cat, "biome": "sky_garden"})
    for cx, cat in [(-24.0, "box"), (0.0, "patch"), (24.0, "ability")]:
        manifest["item_spawns"].append({"position": [cx, round(terrain_height(cx, -85.0) + 1.2, 2), -85.0], "category": cat, "biome": "cavern"})


def build_boost_pads_and_ramps(root, manifest):
    """Terrain-grounded boost pads & glide launch ramps across all biomes."""
    mat_pad = get_mat("BoostPadGlow", (0.14, 0.96, 0.88), roughness=0.2, emissive=(0.12, 0.92, 0.88), emit_strength=1.2)
    mat_ramp = get_mat("RampSunset", (1.0, 0.56, 0.18), roughness=0.35, emissive=(0.95, 0.42, 0.10), emit_strength=0.65)

    pads = [
        (0.0, 48.0, 0.0, 24.0, "city"),
        (-52.0, 56.0, 35.0, 24.0, "city"),
        (56.0, 74.0, -35.0, 24.0, "city"),
        (-96.0, 92.0, 25.0, 24.0, "western"),
        (-136.0, 40.0, 10.0, 24.0, "western"),
        (-102.0, -82.0, -30.0, 24.0, "forest"),
        (-36.0, -76.0, 85.0, 26.0, "cavern"),
        (0.0, -85.0, 90.0, 28.0, "cavern"),
        (48.0, -74.0, 85.0, 26.0, "cavern"),
        (96.0, -48.0, -45.0, 26.0, "volcano"),
        (158.0, -68.0, -25.0, 28.0, "volcano"),
        (114.0, 26.0, 5.0, 24.0, "harbor"),
        (106.0, 92.0, 25.0, 24.0, "harbor"),
        (0.0, -12.0, 0.0, 28.0, "sky_garden"),
    ]
    bm_pad = bmesh.new()
    for x, z, yaw, imp, biome in pads:
        y = 60.2 if biome == "sky_garden" else terrain_height(x, z) + 0.28
        add_box(bm_pad, (x, y, z), 6.2, 0.25, 8.8, yaw_deg=yaw)
        manifest["boost_pads"].append({"position": [round(x, 2), round(y, 2), round(z, 2)], "size": [6.2, 0.25, 8.8], "impulse": imp, "biome": biome})
    make_mesh_obj("BoostPad_GrandIsland_All", bm_pad, mat_pad, smooth=False, parent=root)

    ramps = [
        (0.0, -44.0, 0.0, 20.0, "city"),
        (-124.0, -104.0, -40.0, 20.0, "forest"),
        (118.0, -104.0, 48.0, 30.0, "volcano"),     # Volcano summit Sky-Garden launch!
        (-156.0, 136.0, -45.0, 26.0, "western"),    # Western Mesa glide cliff!
        (134.0, 158.0, 145.0, 22.0, "harbor"),      # Harbor tugboat launch!
        (0.0, -4.0, 180.0, 24.0, "sky_garden"),     # Sky Garden launch ring!
    ]
    bm_ramp = bmesh.new()
    for x, z, yaw, vel, biome in ramps:
        y = 60.9 if biome == "sky_garden" else terrain_height(x, z) + 1.0
        add_box(bm_ramp, (x, y, z), 8.5, 2.0, 12.0, yaw_deg=yaw, pitch_deg=-14.0)
        manifest["ramps"].append({"position": [round(x, 2), round(y, 2), round(z, 2)], "size": [8.5, 2.0, 12.0], "launch_velocity": vel, "biome": biome})
    make_mesh_obj("Ramp_GrandIsland_All", bm_ramp, mat_ramp, smooth=False, parent=root)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MAT_CACHE.clear()

    root = bpy.data.objects.new("sunport_city", None)
    link_obj(root)

    manifest = {
        "island": {"name": "Sunport Grand Island", "diameter_m": 520.0, "radius_m": 260.0},
        "boost_pads": [],
        "ramps": [],
        "rails": [],
        "item_spawns": [],
        "updrafts": [],
        "landmarks": [],
    }

    build_continuous_terrain(root)
    build_flowing_roads(root)
    build_city_downtown(root, manifest)
    build_whisperwood_forest(root, manifest)
    build_magma_volcano(root, manifest)
    build_western_frontier(root, manifest)
    build_coastal_harbor(root, manifest)
    build_sky_garden_and_cavern(root, manifest)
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
    print(f"ORGANIC GRAND ISLAND EXPORTED: {OUT_GLB.name} | {size:,} bytes ({size/1048576:.2f} MiB) | {total_tris:,} tris")
    print(
        f"Anchors: {len(manifest['boost_pads'])} boost_pads, {len(manifest['ramps'])} ramps, "
        f"{len(manifest['rails'])} rails, {len(manifest['item_spawns'])} item_spawns, "
        f"{len(manifest['updrafts'])} updrafts, {len(manifest['landmarks'])} landmarks"
    )


if __name__ == "__main__":
    main()
