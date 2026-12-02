"""Generate the Starstride character model for Mr. Flying Jelly Bean.

Run with Blender 5.2+:
    blender --background --python tools/generate_mr_flying_jelly_bean.py

Exports:
    assets/models/characters/mr_flying_jelly_bean.glb

Coordinate convention (matching existing Starstride riders such as pip.glb):
    - Built in Blender space with +Z up and +Y forward (face/toes toward +Y).
    - Exported with `export_yup=True`, producing glTF +Y up and -Z forward.
    - Ground plane at Z = 0 (glTF Y = 0), origin centered between the shoes.
"""

from __future__ import annotations

import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector


ROOT_NAME = "mr_flying_jelly_bean"
OUTPUT_PATH = (
    Path(__file__).resolve().parent.parent
    / "assets"
    / "models"
    / "characters"
    / "mr_flying_jelly_bean.glb"
)

# Bean body envelope constants (Blender space: +Z up, +Y forward)
BEAN_Z_MIN = 0.095
BEAN_Z_MAX = 0.705
BEAN_Z_MID = 0.5 * (BEAN_Z_MIN + BEAN_Z_MAX)
BEAN_HALF_H = 0.5 * (BEAN_Z_MAX - BEAN_Z_MIN)


def srgb_to_linear_channel(c: float) -> float:
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgba(hex_code: str) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    r = srgb_to_linear_channel(int(h[0:2], 16) / 255.0)
    g = srgb_to_linear_channel(int(h[2:4], 16) / 255.0)
    b = srgb_to_linear_channel(int(h[4:6], 16) / 255.0)
    return (r, g, b, 1.0)


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.4,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.08,
    specular_ior_level: float = 0.5,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF not found for material {name}")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = coat_roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular_ior_level
    return mat


def create_materials() -> dict[str, bpy.types.Material]:
    candy_kwargs = dict(
        metallic=0.0,
        roughness=0.20,
        coat_weight=0.48,
        coat_roughness=0.06,
        specular_ior_level=0.58,
    )
    return {
        "candy_red": make_material("candy_red", "#DC142C", **candy_kwargs),
        "candy_orange": make_material("candy_orange", "#F8590C", **candy_kwargs),
        "candy_yellow": make_material("candy_yellow", "#F5B808", **candy_kwargs),
        "candy_green": make_material("candy_green", "#12B248", **candy_kwargs),
        "candy_blue": make_material("candy_blue", "#1074F5", **candy_kwargs),
        "candy_violet": make_material("candy_violet", "#7428F0", **candy_kwargs),
        "silk_black": make_material(
            "silk_black", "#101118", metallic=0.04, roughness=0.30, coat_weight=0.18
        ),
        "patent_black": make_material(
            "patent_black", "#101118", metallic=0.06, roughness=0.14, coat_weight=0.65
        ),
        "gold": make_material(
            "gold", "#F0B224", metallic=0.88, roughness=0.22, specular_ior_level=0.65
        ),
        "gold_tip": make_material(
            "gold_tip", "#F4C23D", metallic=0.68, roughness=0.24, specular_ior_level=0.60
        ),
        "mustache_white": make_material(
            "mustache_white", "#F6F3EA", metallic=0.0, roughness=0.44
        ),
        "feather_white": make_material(
            "feather_white", "#FAF6ED", metallic=0.0, roughness=0.36, coat_weight=0.12
        ),
        "glove_white": make_material(
            "glove_white", "#F5F5FA", metallic=0.0, roughness=0.34
        ),
        "spat_cream": make_material(
            "spat_cream", "#ECE6D8", metallic=0.0, roughness=0.42
        ),
        "eye_sclera": make_material(
            "eye_sclera", "#FCFCFF", metallic=0.0, roughness=0.16, coat_weight=0.45
        ),
        "eye_blue_iris": make_material(
            "eye_blue_iris",
            "#0D7AFF",
            metallic=0.0,
            roughness=0.14,
            coat_weight=0.65,
            specular_ior_level=0.6,
        ),
        "eye_dark": make_material(
            "eye_dark", "#080B16", metallic=0.0, roughness=0.10, coat_weight=0.80
        ),
        "eye_shine": make_material(
            "eye_shine", "#FFFFFF", metallic=0.0, roughness=0.06
        ),
    }


def finalize_mesh_object(
    name: str,
    bm: bmesh.types.BMesh,
    parent: bpy.types.Object,
    materials: list[bpy.types.Material],
    *,
    smooth: bool = True,
) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    if smooth and len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


def bean_surface(t: float, phi: float) -> Vector:
    """Evaluate a point on Mr. Flying Jelly Bean's curved kidney-bean body.

    Parameters
    ----------
    t : float in [0, 1]
        Normalized height from bottom pole (0) to top pole (1).
    phi : float in [0, 2*pi)
        Azimuth around +Z: phi=0 is +X, phi=pi/2 is +Y (front), phi=-pi/2 is -Y (back).
    """
    t_clamped = max(0.0, min(1.0, t))
    s = 2.0 * t_clamped - 1.0  # [-1, 1]
    z = BEAN_Z_MID + BEAN_HALF_H * s

    # Plump superellipsoid radial envelope so top/bottom read as lush candy domes.
    p = 2.45
    r_env = max(0.0, 1.0 - abs(s) ** p) ** (1.0 / p)
    c_mid = math.sqrt(max(0.0, 1.0 - s * s))

    # Distinct jelly-bean waist curve + fuller grounded lower lobe.
    waist = 1.0 - 0.115 * math.exp(-(((s + 0.06) / 0.34) ** 2))
    taper = 1.0 - 0.048 * s

    rx = 0.226 * r_env * waist * taper
    ry = 0.194 * r_env * waist * taper

    # Pronounced kidney-bean spine curve in Y-Z: bows smoothly back (-Y) at mid-torso
    # and curves gracefully forward (+Y) at the head and plump lower belly.
    y_spine = 0.036 - 0.076 * (c_mid ** 1.35)

    sin_p = math.sin(phi)
    cos_p = math.cos(phi)

    # Classic concave jelly-bean dimple on the front (+Y) waist below the face/mustache.
    dimple = 0.0
    if sin_p > 0.0:
        dimple = (
            -0.038
            * (sin_p ** 1.8)
            * math.exp(-(((s + 0.14) / 0.31) ** 2))
            * (r_env ** 1.35)
        )

    # Smooth convex kidney-bean outer arch along the back (-Y).
    back_swell = 0.0
    if sin_p < 0.0:
        back_swell = -0.020 * ((-sin_p) ** 1.45) * (c_mid ** 1.15)

    x = rx * cos_p
    y = y_spine + ry * sin_p + dimple + back_swell
    return Vector((x, y, z))


def bean_normal(t: float, phi: float) -> Vector:
    eps_t = 0.004
    eps_p = 0.01
    t0 = max(0.002, t - eps_t)
    t1 = min(0.998, t + eps_t)
    dp_dt = (bean_surface(t1, phi) - bean_surface(t0, phi)) / (t1 - t0)
    dp_dphi = (bean_surface(t, phi + eps_p) - bean_surface(t, phi - eps_p)) / (
        2.0 * eps_p
    )
    n = dp_dphi.cross(dp_dt)
    if n.length < 1e-6:
        return Vector((0.0, 0.0, 1.0 if t > 0.5 else -1.0))
    return n.normalized()


def build_rainbow_body(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build the 6-band glossy rainbow jelly bean mesh with crisp horizontal bands."""
    band_stops = [0.0, 0.19, 0.345, 0.50, 0.655, 0.805, 1.0]
    band_materials = [
        mats["candy_violet"],
        mats["candy_blue"],
        mats["candy_green"],
        mats["candy_yellow"],
        mats["candy_orange"],
        mats["candy_red"],
    ]

    t_values: list[float] = []
    subdivs_per_band = [5, 4, 4, 4, 4, 5]
    for idx in range(len(band_materials)):
        t_a = band_stops[idx]
        t_b = band_stops[idx + 1]
        steps = subdivs_per_band[idx]
        for k in range(steps):
            frac = k / steps
            if idx == 0:
                t_val = t_a + (t_b - t_a) * (1.0 - math.cos(0.5 * math.pi * frac))
            elif idx == len(band_materials) - 1:
                t_val = t_a + (t_b - t_a) * math.sin(0.5 * math.pi * frac)
            else:
                t_val = t_a + (t_b - t_a) * frac
            if idx == 0 and k == 0:
                continue
            t_values.append(t_val)

    seg_phi = 32
    bm = bmesh.new()

    bottom_pole = bm.verts.new(bean_surface(0.0, 0.0))
    rings: list[list[bmesh.types.BMVert]] = []
    for t in t_values:
        ring = []
        for j in range(seg_phi):
            phi = 2.0 * math.pi * j / seg_phi
            ring.append(bm.verts.new(bean_surface(t, phi)))
        rings.append(ring)
    top_pole = bm.verts.new(bean_surface(1.0, 0.0))

    def band_index_for_t(t_mid: float) -> int:
        for idx in range(len(band_materials)):
            if t_mid <= band_stops[idx + 1] + 1e-6:
                return idx
        return len(band_materials) - 1

    first_ring = rings[0]
    for j in range(seg_phi):
        jn = (j + 1) % seg_phi
        f = bm.faces.new((bottom_pole, first_ring[jn], first_ring[j]))
        f.material_index = 0

    for r_idx in range(len(rings) - 1):
        r0 = rings[r_idx]
        r1 = rings[r_idx + 1]
        t_mid = 0.5 * (t_values[r_idx] + t_values[r_idx + 1])
        m_idx = band_index_for_t(t_mid)
        for j in range(seg_phi):
            jn = (j + 1) % seg_phi
            f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            f.material_index = m_idx

    last_ring = rings[-1]
    for j in range(seg_phi):
        jn = (j + 1) % seg_phi
        f = bm.faces.new((last_ring[j], last_ring[jn], top_pole))
        f.material_index = len(band_materials) - 1

    return finalize_mesh_object("body", bm, parent, band_materials, smooth=True)


def catmull_rom(p0: Vector, p1: Vector, p2: Vector, p3: Vector, u: float) -> Vector:
    u2 = u * u
    u3 = u2 * u
    return 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * u
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * u2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * u3
    )


def sample_spline(
    control_pts: list[tuple[Vector, float]], samples_per_seg: int
) -> list[tuple[Vector, float]]:
    n = len(control_pts)
    pts = [p for p, _ in control_pts]
    rads = [r for _, r in control_pts]
    ext_p = [pts[0]] + pts + [pts[-1]]
    ext_r = [rads[0]] + rads + [rads[-1]]

    out: list[tuple[Vector, float]] = []
    for i in range(n - 1):
        steps = samples_per_seg if i < n - 2 else samples_per_seg + 1
        for k in range(steps):
            u = k / samples_per_seg
            pos = catmull_rom(ext_p[i], ext_p[i + 1], ext_p[i + 2], ext_p[i + 3], u)
            r0, r1, r2, r3 = ext_r[i], ext_r[i + 1], ext_r[i + 2], ext_r[i + 3]
            u2 = u * u
            u3 = u2 * u
            rad = 0.5 * (
                (2.0 * r1)
                + (-r0 + r2) * u
                + (2.0 * r0 - 5.0 * r1 + 4.0 * r2 - r3) * u2
                + (-r0 + 3.0 * r1 - 3.0 * r2 + r3) * u3
            )
            out.append((pos, max(0.0018, rad)))
    return out


def add_swept_tube(
    bm: bmesh.types.BMesh,
    samples: list[tuple[Vector, float]],
    *,
    radial_segs: int = 10,
    aspect_z: float = 1.0,
    aspect_y: float = 1.0,
    flute_amp: float = 0.0,
    flute_freq: int = 5,
    material_index: int = 0,
    cap_start: bool = True,
    cap_end: bool = True,
) -> None:
    """Sweep a smooth parallel-transported cross-section along 3D spline samples."""
    n = len(samples)
    tangents: list[Vector] = []
    for i in range(n):
        if i == 0:
            t = samples[1][0] - samples[0][0]
        elif i == n - 1:
            t = samples[-1][0] - samples[-2][0]
        else:
            t = samples[i + 1][0] - samples[i - 1][0]
        tangents.append(t.normalized() if t.length > 1e-6 else Vector((1.0, 0.0, 0.0)))

    t0 = tangents[0]
    ref_up = Vector((0.0, 0.0, 1.0))
    if abs(t0.dot(ref_up)) > 0.92:
        ref_up = Vector((0.0, 1.0, 0.0))
    binorm = t0.cross(ref_up).normalized()
    norm = binorm.cross(t0).normalized()

    rings: list[list[bmesh.types.BMVert]] = []
    prev_t = t0
    for i, (center, rad) in enumerate(samples):
        ti = tangents[i]
        if i > 0:
            axis = prev_t.cross(ti)
            if axis.length > 1e-6:
                angle = math.acos(max(-1.0, min(1.0, prev_t.dot(ti))))
                rot = Matrix.Rotation(angle, 3, axis.normalized())
                norm = (rot @ norm).normalized()
                binorm = (ti.cross(norm)).normalized()
                norm = (binorm.cross(ti)).normalized()
            prev_t = ti

        ring: list[bmesh.types.BMVert] = []
        for j in range(radial_segs):
            ang = 2.0 * math.pi * j / radial_segs
            flute = 1.0 + flute_amp * math.cos(flute_freq * ang)
            local_n = math.cos(ang) * rad * aspect_z * flute
            local_b = math.sin(ang) * rad * aspect_y * flute
            p = center + norm * local_n + binorm * local_b
            ring.append(bm.verts.new(p))
        rings.append(ring)

    for i in range(n - 1):
        r0 = rings[i]
        r1 = rings[i + 1]
        for j in range(radial_segs):
            jn = (j + 1) % radial_segs
            f = bm.faces.new((r0[j], r1[j], r1[jn], r0[jn]))
            f.material_index = material_index

    if cap_start:
        c0 = bm.verts.new(samples[0][0] - tangents[0] * (samples[0][1] * 0.45))
        r0 = rings[0]
        for j in range(radial_segs):
            jn = (j + 1) % radial_segs
            f = bm.faces.new((c0, r0[jn], r0[j]))
            f.material_index = material_index

    if cap_end:
        c1 = bm.verts.new(samples[-1][0] + tangents[-1] * (samples[-1][1] * 0.55))
        r1 = rings[-1]
        for j in range(radial_segs):
            jn = (j + 1) % radial_segs
            f = bm.faces.new((c1, r1[j], r1[jn]))
            f.material_index = material_index


def build_mustache(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build a plush, symmetrical Monopoly-Man handlebar mustache with crisp spiral tips."""
    bm = bmesh.new()

    front_mid = bean_surface(0.60, 0.5 * math.pi)
    y0 = front_mid.y

    # Right half (+X) control points: full bushy Monopoly-Man body sweeping into a tight upward curl.
    right_ctrl = [
        (Vector((0.006, y0 + 0.011, 0.468)), 0.019),
        (Vector((0.040, y0 + 0.028, 0.466)), 0.036),
        (Vector((0.092, y0 + 0.018, 0.450)), 0.041),
        (Vector((0.150, y0 - 0.005, 0.436)), 0.031),
        (Vector((0.200, y0 - 0.020, 0.448)), 0.019),
        (Vector((0.232, y0 - 0.026, 0.480)), 0.013),
        (Vector((0.218, y0 - 0.025, 0.506)), 0.0095),
        (Vector((0.194, y0 - 0.022, 0.498)), 0.0065),
        (Vector((0.197, y0 - 0.021, 0.481)), 0.0038),
    ]

    for sign in (1.0, -1.0):
        mirrored = [(Vector((sign * p.x, p.y, p.z)), r) for p, r in right_ctrl]
        samples = sample_spline(mirrored, samples_per_seg=3)
        add_swept_tube(
            bm,
            samples,
            radial_segs=10,
            aspect_z=1.18,
            aspect_y=0.78,
            flute_amp=0.085,
            flute_freq=5,
            material_index=0,
            cap_start=True,
            cap_end=True,
        )

    # Lower cheek-tuft under-layer on each side for rich Victorian sculpted volume.
    tuft_ctrl = [
        (Vector((0.014, y0 + 0.004, 0.450)), 0.016),
        (Vector((0.058, y0 + 0.014, 0.438)), 0.024),
        (Vector((0.114, y0 - 0.002, 0.428)), 0.018),
        (Vector((0.158, y0 - 0.016, 0.432)), 0.008),
    ]
    for sign in (1.0, -1.0):
        mirrored = [(Vector((sign * p.x, p.y, p.z)), r) for p, r in tuft_ctrl]
        samples = sample_spline(mirrored, samples_per_seg=3)
        add_swept_tube(
            bm,
            samples,
            radial_segs=8,
            aspect_z=1.08,
            aspect_y=0.75,
            flute_amp=0.05,
            flute_freq=4,
            material_index=0,
            cap_start=True,
            cap_end=True,
        )

    return finalize_mesh_object(
        "mustache", bm, parent, [mats["mustache_white"]], smooth=True
    )


def add_transformed_uv_sphere(
    bm: bmesh.types.BMesh,
    center: Vector,
    scale: Vector,
    rot_matrix: Matrix | None = None,
    *,
    u_segments: int = 12,
    v_segments: int = 8,
    material_index: int = 0,
) -> None:
    mat = Matrix.Translation(center)
    if rot_matrix is not None:
        mat = mat @ rot_matrix.to_4x4()
    mat = mat @ Matrix.Diagonal((scale.x, scale.y, scale.z, 1.0))
    res = bmesh.ops.create_uvsphere(
        bm, u_segments=u_segments, v_segments=v_segments, radius=1.0, matrix=mat
    )
    verts_set = set(res["verts"])
    for f in bm.faces:
        if all(v in verts_set for v in f.verts):
            f.material_index = material_index


def basis_from_normal(normal: Vector) -> Matrix:
    """Return a 3x3 rotation matrix whose local +Y aligns with `normal` and +Z is near world +Z."""
    y_axis = normal.normalized()
    up_ref = Vector((0.0, 0.0, 1.0))
    if abs(y_axis.dot(up_ref)) > 0.95:
        up_ref = Vector((0.0, -1.0, 0.0))
    x_axis = y_axis.cross(up_ref).normalized()
    z_axis = x_axis.cross(y_axis).normalized()
    return Matrix((x_axis, y_axis, z_axis)).transposed()


def build_eyes_and_brows(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object]:
    """Build expressive bright blue eyes (white sclera, azure iris, dark pupil, shines) & white brows."""
    bm_eyes = bmesh.new()
    bm_shine = bmesh.new()
    bm_brows = bmesh.new()

    eye_t = 0.752
    eye_dphi = 0.36

    for sign in (-1.0, 1.0):
        phi = 0.5 * math.pi - sign * eye_dphi
        surf = bean_surface(eye_t, phi)
        nrm = bean_normal(eye_t, phi)
        rot = basis_from_normal(nrm)

        # 1. White sclera oval embedded cleanly into the face.
        eye_center = surf - nrm * 0.0045
        add_transformed_uv_sphere(
            bm_eyes,
            eye_center,
            Vector((0.032, 0.017, 0.043)),
            rot,
            u_segments=14,
            v_segments=9,
            material_index=0,  # eye_sclera
        )

        # 2. Large vivid bright blue iris so the blue eyes pop unmistakably!
        iris_center = eye_center + nrm * 0.0068
        add_transformed_uv_sphere(
            bm_eyes,
            iris_center,
            Vector((0.0255, 0.0135, 0.033)),
            rot,
            u_segments=14,
            v_segments=9,
            material_index=1,  # eye_blue_iris
        )

        # 3. Crisp deep dark pupil centered inside the vivid blue iris.
        pupil_center = eye_center + nrm * 0.0120
        add_transformed_uv_sphere(
            bm_eyes,
            pupil_center,
            Vector((0.0120, 0.0102, 0.0160)),
            rot,
            u_segments=12,
            v_segments=8,
            material_index=2,  # eye_dark
        )

        # 4. Crisp white glossy specular highlights.
        shine_offset_1 = rot @ Vector((-0.0095, 0.0210, 0.0145))
        add_transformed_uv_sphere(
            bm_shine,
            eye_center + shine_offset_1,
            Vector((0.0090, 0.0045, 0.0110)),
            rot,
            u_segments=10,
            v_segments=6,
            material_index=0,
        )
        shine_offset_2 = rot @ Vector((0.0105, 0.0198, -0.0120))
        add_transformed_uv_sphere(
            bm_shine,
            eye_center + shine_offset_2,
            Vector((0.0045, 0.0032, 0.0052)),
            rot,
            u_segments=8,
            v_segments=6,
            material_index=0,
        )

        # Expressive plush white eyebrows; subtly raised over monocle side (+X).
        brow_lift = 0.014 if sign > 0 else 0.0
        brow_pts = []
        for u_off, z_off, rad in [
            (-0.032, 0.060 + brow_lift * 0.4, 0.0075),
            (-0.006, 0.072 + brow_lift, 0.0115),
            (0.024, 0.068 + brow_lift * 0.9, 0.0105),
            (0.048, 0.056 + brow_lift * 0.5, 0.006),
        ]:
            phi_b = 0.5 * math.pi - sign * (eye_dphi + u_off * 4.2)
            t_b = min(0.95, eye_t + z_off / (2.0 * BEAN_HALF_H))
            p_b = bean_surface(t_b, phi_b) + bean_normal(t_b, phi_b) * 0.006
            brow_pts.append((p_b, rad))
        samples = sample_spline(brow_pts, samples_per_seg=2)
        add_swept_tube(
            bm_brows,
            samples,
            radial_segs=8,
            aspect_z=1.0,
            aspect_y=0.75,
            material_index=0,
        )

    eyes_obj = finalize_mesh_object(
        "eyes",
        bm_eyes,
        parent,
        [mats["eye_sclera"], mats["eye_blue_iris"], mats["eye_dark"]],
        smooth=True,
    )
    shine_obj = finalize_mesh_object(
        "eye_highlights", bm_shine, parent, [mats["eye_shine"]], smooth=True
    )
    brows_obj = finalize_mesh_object(
        "eyebrows", bm_brows, parent, [mats["mustache_white"]], smooth=True
    )
    return eyes_obj, shine_obj, brows_obj


def build_monocle(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build a gleaming golden monocle rim around the right eye (+X) with a clean cheek-hugging chain."""
    bm = bmesh.new()

    eye_t = 0.752
    phi = 0.5 * math.pi - 0.36  # Right eye (+X, viewer's left)
    surf = bean_surface(eye_t, phi)
    nrm = bean_normal(eye_t, phi)
    rot = basis_from_normal(nrm)

    center = surf + nrm * 0.015
    major_r = 0.050
    minor_r = 0.0056
    seg_major = 24
    seg_minor = 8

    rings: list[list[bmesh.types.BMVert]] = []
    for i in range(seg_major):
        a = 2.0 * math.pi * i / seg_major
        ca, sa = math.cos(a), math.sin(a)
        ring_center = Vector((major_r * ca, 0.0, major_r * sa))
        radial_dir = Vector((ca, 0.0, sa))
        ring = []
        for j in range(seg_minor):
            b = 2.0 * math.pi * j / seg_minor
            local_p = ring_center + radial_dir * (minor_r * math.cos(b)) + Vector(
                (0.0, minor_r * math.sin(b), 0.0)
            )
            ring.append(bm.verts.new(center + rot @ local_p))
        rings.append(ring)

    for i in range(seg_major):
        inext = (i + 1) % seg_major
        r0, r1 = rings[i], rings[inext]
        for j in range(seg_minor):
            jnext = (j + 1) % seg_minor
            f = bm.faces.new((r0[j], r1[j], r1[jnext], r0[jnext]))
            f.material_index = 0

    # Gold eyelet bead positioned at outer 3 o'clock edge (+X) of the monocle rim.
    lug_local = Vector((major_r + 0.006, 0.0, 0.0))
    if (rot @ lug_local).x < 0.0:
        lug_local = Vector((-major_r - 0.006, 0.0, 0.0))
    lug_world = center + rot @ lug_local
    add_transformed_uv_sphere(
        bm, lug_world, Vector((0.0075, 0.0075, 0.0075)), u_segments=8, v_segments=6
    )

    # Graceful golden chain sweeping neatly BACKWARD around the cheek behind the mustache
    # curl, hugging the candy shell cleanly down to tuck beside the shoulder!
    chain_pts: list[tuple[Vector, float]] = [(lug_world, 0.0030)]
    for t_c, phi_c, lift in [
        (0.73, 0.5 * math.pi - 0.88, 0.006),
        (0.65, 0.5 * math.pi - 1.25, 0.005),
        (0.54, 0.5 * math.pi - 1.48, 0.0045),
        (0.45, 0.5 * math.pi - 1.56, -0.005),
    ]:
        p_c = bean_surface(t_c, phi_c) + bean_normal(t_c, phi_c) * lift
        chain_pts.append((p_c, 0.0028))
    samples = sample_spline(chain_pts, samples_per_seg=3)
    add_swept_tube(bm, samples, radial_segs=6, material_index=0)

    return finalize_mesh_object("monocle", bm, parent, [mats["gold"]], smooth=True)


def build_top_hat(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build a jaunty Victorian silk top hat with curved curled brim and metallic gold ribbon."""
    bm = bmesh.new()

    hat_base = Vector((-0.012, -0.004, 0.672))
    hat_rot = Euler((math.radians(4.5), math.radians(-6.5), 0.0), "XYZ").to_matrix()

    def to_world(p_local: Vector) -> Vector:
        return hat_base + hat_rot @ p_local

    seg = 32

    # 1. Curved Victorian brim (saddle-curled up on +/-X sides, smoothly beveled rim)
    brim_profile = [
        (0.105, -0.010),
        (0.146, -0.008),
        (0.200, -0.004),
        (0.242, 0.004),
        (0.254, 0.015),
        (0.246, 0.025),
        (0.212, 0.015),
        (0.168, 0.010),
        (0.138, 0.011),
        (0.105, 0.010),
    ]
    brim_rings: list[list[bmesh.types.BMVert]] = []
    for r_val, z_val in brim_profile:
        ring = []
        outer_fac = max(0.0, (r_val - 0.142) / (0.254 - 0.142))
        for j in range(seg):
            phi = 2.0 * math.pi * j / seg
            curl = 0.024 * (outer_fac ** 1.65) * math.cos(2.0 * phi)
            tilt_z = -0.005 * outer_fac * math.sin(phi)
            p = Vector((r_val * math.cos(phi), r_val * math.sin(phi), z_val + curl + tilt_z))
            ring.append(bm.verts.new(to_world(p)))
        brim_rings.append(ring)

    for i in range(len(brim_rings)):
        r0 = brim_rings[i]
        r1 = brim_rings[(i + 1) % len(brim_rings)]
        for j in range(seg):
            jn = (j + 1) % seg
            f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            f.material_index = 0  # silk_black

    # 2. Slightly flared tall stovepipe crown
    crown_profile = [
        (0.142, 0.000),
        (0.139, 0.056),
        (0.143, 0.115),
        (0.153, 0.185),
        (0.166, 0.245),
        (0.173, 0.276),
        (0.166, 0.287),
        (0.142, 0.292),
        (0.080, 0.295),
    ]
    crown_rings: list[list[bmesh.types.BMVert]] = []
    for r_val, z_val in crown_profile:
        ring = []
        for j in range(seg):
            phi = 2.0 * math.pi * j / seg
            p = Vector((r_val * 0.98 * math.cos(phi), r_val * 1.03 * math.sin(phi), z_val))
            ring.append(bm.verts.new(to_world(p)))
        crown_rings.append(ring)

    for i in range(len(crown_rings) - 1):
        r0, r1 = crown_rings[i], crown_rings[i + 1]
        for j in range(seg):
            jn = (j + 1) % seg
            f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            f.material_index = 0

    top_center = bm.verts.new(to_world(Vector((0.0, 0.0, 0.296))))
    last_crown = crown_rings[-1]
    for j in range(seg):
        jn = (j + 1) % seg
        f = bm.faces.new((last_crown[j], last_crown[jn], top_center))
        f.material_index = 0

    bot_center = bm.verts.new(to_world(Vector((0.0, 0.0, -0.012))))
    first_crown = crown_rings[0]
    for j in range(seg):
        jn = (j + 1) % seg
        f = bm.faces.new((bot_center, first_crown[jn], first_crown[j]))
        f.material_index = 0

    # 3. Metallic Gold Hatband Ribbon
    band_profile = [
        (0.140, 0.010),
        (0.147, 0.014),
        (0.148, 0.048),
        (0.146, 0.055),
        (0.139, 0.058),
    ]
    band_rings: list[list[bmesh.types.BMVert]] = []
    for r_val, z_val in band_profile:
        ring = []
        for j in range(seg):
            phi = 2.0 * math.pi * j / seg
            p = Vector((r_val * 0.98 * math.cos(phi), r_val * 1.03 * math.sin(phi), z_val))
            ring.append(bm.verts.new(to_world(p)))
        band_rings.append(ring)

    for i in range(len(band_rings) - 1):
        r0, r1 = band_rings[i], band_rings[i + 1]
        for j in range(seg):
            jn = (j + 1) % seg
            f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            f.material_index = 1  # gold

    # Small beveled gold ribbon clasp on front-left side of the hatband.
    clasp_phi = math.radians(110.0)
    clasp_pos = Vector(
        (0.148 * 0.98 * math.cos(clasp_phi), 0.148 * 1.03 * math.sin(clasp_phi), 0.034)
    )
    res = bmesh.ops.create_cube(bm, size=1.0)
    clasp_verts = set(res["verts"])
    local_clasp_rot = Euler((0.0, 0.0, clasp_phi - 0.5 * math.pi), "XYZ").to_matrix()
    for v in clasp_verts:
        v.co = to_world(
            clasp_pos
            + local_clasp_rot @ Vector((v.co.x * 0.038, v.co.y * 0.014, v.co.z * 0.050))
        )
    bmesh.ops.bevel(
        bm,
        geom=list(clasp_verts)
        + [e for e in bm.edges if e.verts[0] in clasp_verts and e.verts[1] in clasp_verts],
        offset=0.003,
        segments=1,
        affect="EDGES",
    )
    clasp_world = to_world(clasp_pos)
    for f in bm.faces:
        if all((v.co - clasp_world).length < 0.048 for v in f.verts):
            f.material_index = 1

    return finalize_mesh_object(
        "top_hat", bm, parent, [mats["silk_black"], mats["gold"]], smooth=True
    )


def add_sculpted_feather(
    bm: bmesh.types.BMesh,
    root: Vector,
    tip: Vector,
    bend_offset: Vector,
    width_max: float,
    thickness: float,
    wing_normal: Vector,
    *,
    tip_gold_start: float = 0.72,
    radial_segs: int = 8,
    main_mat_idx: int = 0,
    tip_mat_idx: int = 1,
) -> None:
    """Build a single plump stylized 3D curved angel feather with a soft rounded tip."""
    ctrl = 0.5 * (root + tip) + bend_offset

    def bezier(u: float) -> Vector:
        inv = 1.0 - u
        return (inv * inv) * root + (2.0 * inv * u) * ctrl + (u * u) * tip

    def bezier_tan(u: float) -> Vector:
        t = 2.0 * (1.0 - u) * (ctrl - root) + 2.0 * u * (tip - ctrl)
        return t.normalized() if t.length > 1e-6 else (tip - root).normalized()

    # Careful non-uniform stations with extra density near the tip for a lush, rounded paddle end!
    if tip_gold_start < 0.98:
        u_vals = [0.12, 0.34, 0.56, 0.76, 0.89, 0.96, 0.99]
        if all(abs(u - tip_gold_start) > 0.025 for u in u_vals):
            u_vals.append(tip_gold_start)
            u_vals.sort()
    else:
        u_vals = [0.15, 0.42, 0.70, 0.88, 0.97]

    rings: list[list[bmesh.types.BMVert]] = []
    ring_us: list[float] = []

    root_v = bm.verts.new(bezier(0.0))
    for u in u_vals:
        pos = bezier(u)
        tan = bezier_tan(u)
        w_axis = tan.cross(wing_normal)
        if w_axis.length < 1e-5:
            w_axis = Vector((0.0, 0.0, 1.0))
        else:
            w_axis.normalize()
        n_axis = w_axis.cross(tan).normalized()

        # Soft rounded angel-feather paddle envelope: plump rounded tip instead of sharp point!
        if u < 0.72:
            width_env = 0.48 + 0.52 * math.sin(0.5 * math.pi * (u / 0.72))
        else:
            # Smooth quarter-ellipse rounding across the final 28% of the feather
            k = (u - 0.72) / 0.28
            width_env = math.sqrt(max(0.02, 1.0 - k * k))

        w = max(0.005, width_max * width_env)
        th = max(0.0032, thickness * (0.45 + 0.55 * width_env) * (1.0 - 0.30 * u))

        ring = []
        for j in range(radial_segs):
            ang = 2.0 * math.pi * j / radial_segs
            ca = math.cos(ang)
            sa = math.sin(ang)
            camber = 0.25 * th * (1.0 - ca * ca)
            p = pos + w_axis * (w * ca) + n_axis * (th * sa + camber)
            ring.append(bm.verts.new(p))
        rings.append(ring)
        ring_us.append(u)

    tip_v = bm.verts.new(bezier(1.0))

    r0 = rings[0]
    for j in range(radial_segs):
        jn = (j + 1) % radial_segs
        f = bm.faces.new((root_v, r0[jn], r0[j]))
        f.material_index = main_mat_idx

    for i in range(len(rings) - 1):
        ra, rb = rings[i], rings[i + 1]
        u_mid = 0.5 * (ring_us[i] + ring_us[i + 1])
        m_idx = tip_mat_idx if u_mid >= tip_gold_start else main_mat_idx
        for j in range(radial_segs):
            jn = (j + 1) % radial_segs
            f = bm.faces.new((ra[j], ra[jn], rb[jn], rb[j]))
            f.material_index = m_idx

    rlast = rings[-1]
    tip_mat = tip_mat_idx if tip_gold_start < 0.99 else main_mat_idx
    for j in range(radial_segs):
        jn = (j + 1) % radial_segs
        f = bm.faces.new((rlast[j], rlast[jn], tip_v))
        f.material_index = tip_mat


def build_wings(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build symmetrical, layered feathered angel wings anchored cleanly to the back (-Y)."""
    bm = bmesh.new()

    for sign in (1.0, -1.0):
        anchor = Vector((sign * 0.088, -0.175, 0.485))
        wing_norm = Vector((-sign * 0.25, -0.92, 0.28)).normalized()

        # 1. Sculpted wing-shoulder leading arch bridging cleanly into the back.
        arch_ctrl = [
            (Vector((sign * 0.068, -0.165, 0.478)), 0.044),
            (Vector((sign * 0.145, -0.215, 0.535)), 0.047),
            (Vector((sign * 0.245, -0.262, 0.605)), 0.038),
            (Vector((sign * 0.345, -0.298, 0.658)), 0.025),
            (Vector((sign * 0.415, -0.315, 0.680)), 0.012),
        ]
        arch_samples = sample_spline(arch_ctrl, samples_per_seg=3)
        add_swept_tube(
            bm,
            arch_samples,
            radial_segs=8,
            aspect_z=1.08,
            aspect_y=0.72,
            material_index=0,
        )

        # 2. Six plump primary flight feathers with soft rounded golden tips.
        primary_specs = [
            (
                Vector((0.26, -0.262, 0.605)),
                Vector((0.485, -0.355, 0.742)),
                Vector((0.02, -0.020, 0.032)),
                0.040,
                0.015,
            ),
            (
                Vector((0.23, -0.255, 0.575)),
                Vector((0.470, -0.352, 0.635)),
                Vector((0.02, -0.024, 0.020)),
                0.042,
                0.015,
            ),
            (
                Vector((0.20, -0.245, 0.545)),
                Vector((0.435, -0.342, 0.535)),
                Vector((0.018, -0.024, 0.012)),
                0.042,
                0.015,
            ),
            (
                Vector((0.17, -0.235, 0.515)),
                Vector((0.388, -0.325, 0.445)),
                Vector((0.015, -0.022, 0.005)),
                0.040,
                0.014,
            ),
            (
                Vector((0.145, -0.222, 0.485)),
                Vector((0.330, -0.302, 0.370)),
                Vector((0.012, -0.018, 0.000)),
                0.038,
                0.013,
            ),
            (
                Vector((0.125, -0.208, 0.460)),
                Vector((0.265, -0.275, 0.312)),
                Vector((0.008, -0.015, -0.004)),
                0.035,
                0.012,
            ),
        ]

        for idx, (r_p, t_p, b_p, w_p, th_p) in enumerate(primary_specs):
            y_shingle = -0.0045 * idx
            add_sculpted_feather(
                bm,
                Vector((sign * r_p.x, r_p.y + y_shingle, r_p.z)),
                Vector((sign * t_p.x, t_p.y + y_shingle, t_p.z)),
                Vector((sign * b_p.x, b_p.y, b_p.z)),
                width_max=w_p,
                thickness=th_p,
                wing_normal=wing_norm,
                tip_gold_start=0.76,
                radial_segs=8,
                main_mat_idx=0,
                tip_mat_idx=1,
            )

        # 3. Five shorter rounded covert feathers layered cleanly on the back (-Y).
        covert_specs = [
            (Vector((0.18, -0.245, 0.565)), Vector((0.360, -0.335, 0.625)), 0.034),
            (Vector((0.16, -0.238, 0.538)), Vector((0.335, -0.328, 0.545)), 0.035),
            (Vector((0.14, -0.228, 0.510)), Vector((0.295, -0.315, 0.472)), 0.034),
            (Vector((0.125, -0.216, 0.482)), Vector((0.250, -0.296, 0.405)), 0.032),
            (Vector((0.110, -0.204, 0.456)), Vector((0.205, -0.272, 0.355)), 0.030),
        ]
        for idx, (r_p, t_p, w_p) in enumerate(covert_specs):
            y_off = -0.015 - 0.003 * idx
            add_sculpted_feather(
                bm,
                Vector((sign * r_p.x, r_p.y + y_off, r_p.z)),
                Vector((sign * t_p.x, t_p.y + y_off, t_p.z)),
                Vector((sign * 0.012, -0.018, 0.012)),
                width_max=w_p,
                thickness=0.013,
                wing_normal=wing_norm,
                tip_gold_start=1.1,
                radial_segs=6,
                main_mat_idx=0,
                tip_mat_idx=1,
            )

        # Fluffy wing-root cushion bridging cleanly into the jelly bean back.
        add_transformed_uv_sphere(
            bm,
            anchor + Vector((sign * 0.022, -0.020, 0.010)),
            Vector((0.048, 0.036, 0.062)),
            Euler((0.0, sign * math.radians(-16.0), sign * math.radians(18.0)), "XYZ").to_matrix(),
            u_segments=10,
            v_segments=8,
            material_index=0,
        )

    return finalize_mesh_object(
        "wings", bm, parent, [mats["feather_white"], mats["gold_tip"]], smooth=True
    )


def build_hands(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build compact, chunky-cute white-gloved hands tucked snugly at the bean's sides."""
    bm = bmesh.new()

    for sign in (1.0, -1.0):
        phi_side = 0.0 if sign > 0 else math.pi
        side_surf = bean_surface(0.41, phi_side)

        # Compact glove cuff seated snugly against the jelly bean side (zero spindly arm!).
        cuff_center = Vector((side_surf.x + sign * 0.010, side_surf.y + 0.020, 0.346))
        cuff_rot = Euler(
            (math.radians(-10.0), sign * math.radians(-62.0), sign * math.radians(24.0)),
            "XYZ",
        ).to_matrix()
        add_transformed_uv_sphere(
            bm,
            cuff_center,
            Vector((0.038, 0.038, 0.018)),
            cuff_rot,
            u_segments=12,
            v_segments=8,
            material_index=0,
        )

        # Plump stylized white-gloved mitten palm poised slightly forward.
        palm_center = Vector((side_surf.x + sign * 0.044, side_surf.y + 0.046, 0.338))
        palm_rot = Euler(
            (math.radians(-8.0), sign * math.radians(-20.0), sign * math.radians(22.0)),
            "XYZ",
        ).to_matrix()
        add_transformed_uv_sphere(
            bm,
            palm_center,
            Vector((0.046, 0.056, 0.046)),
            palm_rot,
            u_segments=12,
            v_segments=9,
            material_index=0,
        )

        # Cute thumb bud pointing slightly inward & upward.
        thumb_center = palm_center + Vector((-sign * 0.025, 0.026, 0.025))
        thumb_rot = Euler(
            (math.radians(25.0), sign * math.radians(35.0), sign * math.radians(-15.0)),
            "XYZ",
        ).to_matrix()
        add_transformed_uv_sphere(
            bm,
            thumb_center,
            Vector((0.020, 0.028, 0.019)),
            thumb_rot,
            u_segments=10,
            v_segments=6,
            material_index=0,
        )

    return finalize_mesh_object(
        "hands", bm, parent, [mats["glove_white"]], smooth=True
    )


def build_feet(
    parent: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Build polished patent-black dress shoes with Victorian cream spats and gold buttons.

    Rests cleanly on Z = 0.000.
    """
    bm = bmesh.new()

    for sign in (1.0, -1.0):
        shoe_origin = Vector((sign * 0.125, 0.032, 0.0))
        yaw = sign * math.radians(-12.0)
        rot_z = Euler((0.0, 0.0, yaw), "XYZ").to_matrix()

        def to_world(p_local: Vector) -> Vector:
            return shoe_origin + rot_z @ p_local

        stations = [
            (-0.088, 0.010, 0.006, 0.022),
            (-0.078, 0.044, 0.000, 0.052),
            (-0.048, 0.056, 0.000, 0.072),
            (0.000, 0.058, 0.000, 0.078),
            (0.055, 0.059, 0.000, 0.068),
            (0.105, 0.054, 0.000, 0.055),
            (0.136, 0.036, 0.002, 0.038),
            (0.148, 0.012, 0.008, 0.022),
        ]
        rad_segs = 14
        shoe_rings: list[list[bmesh.types.BMVert]] = []
        for y_val, rx, z_bot, z_top in stations:
            ring = []
            z_mid = 0.5 * (z_bot + z_top)
            rz = 0.5 * (z_top - z_bot)
            for j in range(rad_segs):
                ang = 2.0 * math.pi * j / rad_segs
                ca = math.cos(ang)
                sa = math.sin(ang)
                if sa < 0.0:
                    z_p = z_bot if sa < -0.55 else z_bot + rz * (1.0 - ((-sa) ** 0.55))
                else:
                    z_p = z_mid + rz * (sa ** 0.85)
                x_p = rx * ca * (1.06 if sa < 0.0 else 0.96)
                ring.append(bm.verts.new(to_world(Vector((x_p, y_val, z_p)))))
            shoe_rings.append(ring)

        for i in range(len(shoe_rings) - 1):
            r0, r1 = shoe_rings[i], shoe_rings[i + 1]
            for j in range(rad_segs):
                jn = (j + 1) % rad_segs
                f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
                f.material_index = 0  # patent_black

        heel_c = bm.verts.new(to_world(Vector((0.0, -0.092, 0.014))))
        for j in range(rad_segs):
            jn = (j + 1) % rad_segs
            f = bm.faces.new((heel_c, shoe_rings[0][jn], shoe_rings[0][j]))
            f.material_index = 0
        toe_c = bm.verts.new(to_world(Vector((0.0, 0.152, 0.015))))
        for j in range(rad_segs):
            jn = (j + 1) % rad_segs
            f = bm.faces.new((shoe_rings[-1][j], shoe_rings[-1][jn], toe_c))
            f.material_index = 0

        # Cream Victorian spat / ankle cuff bridging cleanly into the violet bean bottom.
        spat_profile = [
            (0.056, 0.064, 0.042),
            (0.059, 0.066, 0.058),
            (0.055, 0.060, 0.088),
            (0.051, 0.054, 0.114),
            (0.047, 0.049, 0.134),
        ]
        spat_rings: list[list[bmesh.types.BMVert]] = []
        for rx_s, ry_s, z_s in spat_profile:
            ring = []
            for j in range(rad_segs):
                ang = 2.0 * math.pi * j / rad_segs
                p = Vector((rx_s * math.cos(ang), -0.014 + ry_s * math.sin(ang), z_s))
                ring.append(bm.verts.new(to_world(p)))
            spat_rings.append(ring)

        for i in range(len(spat_rings) - 1):
            r0, r1 = spat_rings[i], spat_rings[i + 1]
            for j in range(rad_segs):
                jn = (j + 1) % rad_segs
                f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
                f.material_index = 1  # spat_cream

        spat_top_c = bm.verts.new(to_world(Vector((0.0, -0.014, 0.136))))
        for j in range(rad_segs):
            jn = (j + 1) % rad_segs
            f = bm.faces.new((spat_rings[-1][j], spat_rings[-1][jn], spat_top_c))
            f.material_index = 1

        # Two tiny gleaming gold spat buttons on the outer ankle side.
        for b_z, b_y in [(0.062, -0.008), (0.086, -0.014)]:
            btn_world = to_world(Vector((sign * 0.058, b_y, b_z)))
            add_transformed_uv_sphere(
                bm,
                btn_world,
                Vector((0.008, 0.009, 0.009)),
                rot_z,
                u_segments=8,
                v_segments=6,
                material_index=2,  # gold
            )

    return finalize_mesh_object(
        "feet",
        bm,
        parent,
        [mats["patent_black"], mats["spat_cream"], mats["gold"]],
        smooth=True,
    )


def build_character() -> bpy.types.Object:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new(ROOT_NAME, None)
    bpy.context.scene.collection.objects.link(root)

    build_rainbow_body(root, mats)
    build_eyes_and_brows(root, mats)
    build_mustache(root, mats)
    build_monocle(root, mats)
    build_top_hat(root, mats)
    build_wings(root, mats)
    build_hands(root, mats)
    build_feet(root, mats)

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


def main() -> None:
    build_character()
    export_glb(OUTPUT_PATH)
    print(f"Exported {OUTPUT_PATH} ({OUTPUT_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
