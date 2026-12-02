#!/usr/bin/env python3
"""Blender 5.2 generator & biome assembler for Starstride's Grand Island (Sunport Trial).

Shared Coordinate Contract (glTF +Y up, 1 unit = 1 meter):
  - Playable island diameter: 520m (radius 260m), ground level at y = 0.0
  - Ocean disc: radius 380m at y = -1.2m with white seafoam coastline ring
  - Biome centers (glTF X, Z):
      * City Center: (   0,    0), r = 85m
      * Forest (NW): (-125, -110), r = 80m
      * Volcano(NE): (+125, -110), r = 85m
      * Western(SW): (-125, +115), r = 85m
      * Harbor (SE): (+125, +115), r = 80m
      * Sky Garden:  (   0,  -35, y = 58..64) & Cavern (-60..+60, -85)

Usage:
  Default mode (build standalone island terrain base):
      blender --background --python tools/biomes/build_grand_island.py

  Assemble mode (build base + import all available biome .glbs + merge manifests):
      blender --background --python tools/biomes/build_grand_island.py -- --assemble
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
from mathutils import Matrix, Vector

# ---------------------------------------------------------------------------
# Repository Paths (strictly relative to script location; no local usernames)
# ---------------------------------------------------------------------------

SCRIPT_PATH = Path(__file__).resolve()
BIOMES_TOOLS_DIR = SCRIPT_PATH.parent
REPO_ROOT = BIOMES_TOOLS_DIR.parent.parent

BIOMES_MODELS_DIR = REPO_ROOT / "assets" / "models" / "biomes"
TRACKS_MODELS_DIR = REPO_ROOT / "assets" / "models" / "tracks"

ISLAND_BASE_GLB = BIOMES_MODELS_DIR / "island_base.glb"
UNIFIED_ISLAND_GLB = TRACKS_MODELS_DIR / "sunport_city.glb"
MERGED_MANIFEST_JSON = BIOMES_TOOLS_DIR / "grand_island_manifest.json"

CANONICAL_BIOME_GLBS = [
    "city_district.glb",
    "forest_district.glb",
    "volcano_district.glb",
    "western_district.glb",
    "harbor_district.glb",
    "sky_and_cavern.glb",
]

CANONICAL_MANIFESTS = [
    "city_district.json",
    "forest_district.json",
    "volcano_district.json",
    "western_district.json",
    "harbor_district.json",
    "sky_and_cavern.json",
]

# ---------------------------------------------------------------------------
# Shared Grand Island Geometry Constants (glTF +Y up, meters)
# ---------------------------------------------------------------------------

ISLAND_RADIUS = 260.0
OCEAN_RADIUS = 380.0
OCEAN_Y = -1.20

PLAZA_RING_RADIUS = 58.0
PLAZA_RING_WIDTH = 9.0

RING_HIGHWAY_RADIUS = 145.0
RING_HIGHWAY_WIDTH = 13.0

CARDINAL_BOULEVARD_WIDTH = 11.0
DIAGONAL_BOULEVARD_WIDTH = 10.5

# Strict vertical layering to eliminate Z-fighting at all viewing distances
Y_GROUND = 0.000
Y_RADIAL_DECK = 0.022
Y_PLAZA_RING_DECK = 0.026
Y_RING_HIGHWAY_DECK = 0.030
Y_JUNCTION_DECK = 0.035
Y_MARKING_OFFSET = 0.012

# Biome centers in glTF (X, Z)
BIOME_CENTERS: dict[str, tuple[float, float]] = {
    "city": (0.0, 0.0),
    "forest": (-125.0, -110.0),
    "volcano": (125.0, -110.0),
    "western": (-125.0, 115.0),
    "harbor": (125.0, 115.0),
}


# ---------------------------------------------------------------------------
# Coordinate, Color & Math Utilities
# ---------------------------------------------------------------------------


def gltf_to_blender(gx: float, gy: float, gz: float) -> Vector:
    """Convert glTF (+X east, +Y up, +Z south) to Blender (+X, +Y north, +Z up).

    Blender's glTF exporter with `export_yup=True` maps (bx, by, bz) -> (bx, bz, -by),
    so setting (bx, by, bz) = (gx, -gz, gy) produces exact glTF coordinates (gx, gy, gz).
    """
    return Vector((gx, -gz, gy))


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0 if x < edge0 else 1.0
    t = clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def srgb_to_linear_channel(c: float) -> float:
    c = clamp(c, 0.0, 1.0)
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_to_srgb(hex_code: str) -> tuple[float, float, float]:
    h = hex_code.lstrip("#")
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
    )


def srgb_to_linear_rgba(
    rgb: tuple[float, float, float], alpha: float = 1.0
) -> tuple[float, float, float, float]:
    return (
        srgb_to_linear_channel(rgb[0]),
        srgb_to_linear_channel(rgb[1]),
        srgb_to_linear_channel(rgb[2]),
        alpha,
    )


def hex_to_linear_rgba(hex_code: str) -> tuple[float, float, float, float]:
    return srgb_to_linear_rgba(hex_to_srgb(hex_code), 1.0)


def mix_rgb(
    a: tuple[float, float, float], b: tuple[float, float, float], t: float
) -> tuple[float, float, float]:
    t = clamp(t, 0.0, 1.0)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def weighted_rgb(
    entries: list[tuple[float, tuple[float, float, float]]],
) -> tuple[float, float, float]:
    total = sum(w for w, _ in entries)
    if total <= 1e-8:
        return (0.5, 0.5, 0.5)
    inv = 1.0 / total
    return (
        sum(w * c[0] for w, c in entries) * inv,
        sum(w * c[1] for w, c in entries) * inv,
        sum(w * c[2] for w, c in entries) * inv,
    )


def wrap_angle_diff(a: float, b: float) -> float:
    """Signed shortest angular distance a - b in [-pi, pi]."""
    d = (a - b + math.pi) % (2.0 * math.pi) - math.pi
    return d


def rel_posix(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.name


# ---------------------------------------------------------------------------
# Coastline & Biome Weight Field (glTF XZ plane)
# ---------------------------------------------------------------------------


def coast_radius(theta: float) -> float:
    """Organic 520m-diameter island coastline contour around r = 260m."""
    return (
        ISLAND_RADIUS
        + 2.8 * math.sin(3.0 * theta + 0.45)
        + 1.6 * math.cos(5.0 * theta - 0.80)
        + 0.85 * math.sin(7.0 * theta + 1.15)
    )


def biome_weights(gx: float, gz: float) -> dict[str, float]:
    """Smooth biome blending weights across the 520m island in glTF (X, Z)."""
    r = math.hypot(gx, gz)
    theta = math.atan2(gz, gx)

    # Central city plaza blends gracefully between r = 74m and r = 98m
    city_edge = 86.0 + 3.5 * math.sin(4.0 * theta + 0.3)
    w_city = 1.0 - smoothstep(city_edge - 12.0, city_edge + 12.0, r)

    # Gentle organic curve on the N/S and E/W biome borders
    dx = 6.5 * math.sin(gz * 0.032 + 0.4) + 3.2 * math.cos(gz * 0.068)
    dz = 6.5 * math.sin(gx * 0.032 - 0.3) + 3.2 * math.cos(gx * 0.068)

    east_t = smoothstep(-28.0, 28.0, gx + dx)
    south_t = smoothstep(-28.0, 28.0, gz + dz)

    outer = 1.0 - w_city
    return {
        "city": w_city,
        "forest": outer * (1.0 - east_t) * (1.0 - south_t),
        "volcano": outer * east_t * (1.0 - south_t),
        "western": outer * (1.0 - east_t) * south_t,
        "harbor": outer * east_t * south_t,
    }


def shoreline_beach_factor(theta: float) -> float:
    """How beach-like (1.0) vs cliff-like (0.0) the coastline is at angle theta."""
    r = ISLAND_RADIUS
    w = biome_weights(r * math.cos(theta), r * math.sin(theta))
    return clamp(w["harbor"] * 1.0 + w["western"] * 0.18 + w["forest"] * 0.08, 0.0, 1.0)


def shoreline_waterline_radius(theta: float) -> float:
    """Radius where the island coastline crosses y = OCEAN_Y (-1.2m)."""
    rc = coast_radius(theta)
    beach = shoreline_beach_factor(theta)
    # Beach slopes gently out to rc + 4.0m at waterline; cliffs drop steeper around rc + 1.8m
    return rc + 1.8 + 2.2 * beach


# Palette (sRGB)
PALETTE_SRGB = {
    # Ground biomes
    "city_inner": hex_to_srgb("#E6DEC9"),
    "city_outer": hex_to_srgb("#D4C8B2"),
    "forest_base": hex_to_srgb("#2F9450"),
    "forest_light": hex_to_srgb("#41AE60"),
    "forest_moss": hex_to_srgb("#23783E"),
    "volcano_base": hex_to_srgb("#3B343B"),
    "volcano_dark": hex_to_srgb("#2C272D"),
    "volcano_warm": hex_to_srgb("#4D3D3C"),
    "western_base": hex_to_srgb("#CD673F"),
    "western_ochre": hex_to_srgb("#DC824D"),
    "western_rust": hex_to_srgb("#B3502F"),
    "harbor_sand": hex_to_srgb("#EDD08C"),
    "harbor_light": hex_to_srgb("#F6E1AA"),
    "harbor_wet": hex_to_srgb("#C9A361"),
    # Cliffs
    "cliff_limestone": hex_to_srgb("#8B9382"),
    "cliff_basalt": hex_to_srgb("#242026"),
    "cliff_redrock": hex_to_srgb("#9E4429"),
    "cliff_sand": hex_to_srgb("#D6B673"),
    # Ocean
    "ocean_shallow": hex_to_srgb("#37E3E5"),
    "ocean_mid": hex_to_srgb("#14BDD4"),
    "ocean_deep": hex_to_srgb("#0B84B3"),
}


def ground_color_srgb(
    gx: float, gz: float, gy: float, shore_t: float
) -> tuple[float, float, float]:
    """Compute smooth painterly sRGB vertex color for the island ground mesh."""
    w = biome_weights(gx, gz)
    r = math.hypot(gx, gz)

    # Subtle low-frequency painterly tonal variation per biome
    n1 = 0.5 + 0.5 * math.sin(gx * 0.045 + gz * 0.037) * math.cos(gx * 0.029 - gz * 0.051)
    n2 = 0.5 + 0.5 * math.sin(gx * 0.083 - gz * 0.061 + 1.1)

    city_col = mix_rgb(
        PALETTE_SRGB["city_inner"],
        PALETTE_SRGB["city_outer"],
        smoothstep(42.0, 82.0, r),
    )
    forest_col = mix_rgb(
        mix_rgb(PALETTE_SRGB["forest_moss"], PALETTE_SRGB["forest_base"], n1),
        PALETTE_SRGB["forest_light"],
        n2 * 0.45,
    )
    volcano_col = mix_rgb(
        mix_rgb(PALETTE_SRGB["volcano_dark"], PALETTE_SRGB["volcano_base"], n1),
        PALETTE_SRGB["volcano_warm"],
        n2 * 0.35,
    )
    western_col = mix_rgb(
        mix_rgb(PALETTE_SRGB["western_rust"], PALETTE_SRGB["western_base"], n1),
        PALETTE_SRGB["western_ochre"],
        n2 * 0.45,
    )
    harbor_col = mix_rgb(
        PALETTE_SRGB["harbor_sand"],
        PALETTE_SRGB["harbor_light"],
        n1 * 0.65,
    )

    surface_col = weighted_rgb(
        [
            (w["city"], city_col),
            (w["forest"], forest_col),
            (w["volcano"], volcano_col),
            (w["western"], western_col),
            (w["harbor"], harbor_col),
        ]
    )

    if shore_t <= 0.0:
        return surface_col

    # Shoreline cliff / beach face coloring
    cliff_col = weighted_rgb(
        [
            (w["city"] + w["forest"], PALETTE_SRGB["cliff_limestone"]),
            (w["volcano"], PALETTE_SRGB["cliff_basalt"]),
            (w["western"], PALETTE_SRGB["cliff_redrock"]),
            (w["harbor"], PALETTE_SRGB["cliff_sand"]),
        ]
    )
    col = mix_rgb(surface_col, cliff_col, smoothstep(0.05, 0.55, shore_t))

    # Darken slightly near and below the waterline for natural wet-edge depth
    wet_t = smoothstep(-0.25, -1.35, gy)
    wet_tint = mix_rgb(PALETTE_SRGB["cliff_basalt"], PALETTE_SRGB["harbor_wet"], w["harbor"])
    return mix_rgb(col, wet_tint, wet_t * 0.48)


# ---------------------------------------------------------------------------
# Blender Scene & Material Helpers
# ---------------------------------------------------------------------------


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_pbr_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.65,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.1,
    specular_ior_level: float = 0.5,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing in material {name}")
    bsdf.inputs["Base Color"].default_value = hex_to_linear_rgba(hex_color)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = coat_roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular_ior_level
    if emission_hex and emission_strength > 0.0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = hex_to_linear_rgba(emission_hex)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def make_vertex_color_material(
    name: str,
    color_attr_name: str = "Color",
    *,
    metallic: float = 0.0,
    roughness: float = 0.82,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.1,
    specular_ior_level: float = 0.45,
) -> bpy.types.Material:
    """Create a Principled BSDF material driven by a mesh Color Attribute (glTF COLOR_0)."""
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF missing in material {name}")

    vc = nodes.new(type="ShaderNodeVertexColor")
    vc.layer_name = color_attr_name
    vc.location = (-300, 300)
    links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])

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
    return {
        "island_ground": make_vertex_color_material(
            "Island_Ground_BiomeBlend",
            color_attr_name="Color",
            metallic=0.0,
            roughness=0.86,
            specular_ior_level=0.35,
        ),
        "ocean_water": make_vertex_color_material(
            "Island_Ocean_Turquoise",
            color_attr_name="Color",
            metallic=0.04,
            roughness=0.14,
            coat_weight=0.38,
            coat_roughness=0.07,
            specular_ior_level=0.72,
        ),
        "ocean_foam": make_pbr_material(
            "Island_Ocean_Foam",
            "#F4FDFF",
            metallic=0.0,
            roughness=0.52,
            specular_ior_level=0.45,
            emission_hex="#C6F5FF",
            emission_strength=0.18,
        ),
        "coastal_rocks": make_vertex_color_material(
            "Island_Coastal_Rocks",
            color_attr_name="Color",
            metallic=0.0,
            roughness=0.84,
            specular_ior_level=0.38,
        ),
        "road_asphalt": make_pbr_material(
            "Island_Road_Asphalt",
            "#3C424E",
            metallic=0.0,
            roughness=0.78,
            specular_ior_level=0.42,
        ),
        "road_plaza_stone": make_pbr_material(
            "Island_Road_PlazaStone",
            "#CFC5B2",
            metallic=0.0,
            roughness=0.74,
            specular_ior_level=0.42,
        ),
        "stripe_yellow": make_pbr_material(
            "Island_Stripe_Yellow",
            "#F6C945",
            metallic=0.0,
            roughness=0.46,
            emission_hex="#F6C945",
            emission_strength=0.06,
        ),
        "stripe_white": make_pbr_material(
            "Island_Stripe_White",
            "#F4F1E8",
            metallic=0.0,
            roughness=0.48,
        ),
        "curb_concrete": make_pbr_material(
            "Island_Curb_Concrete",
            "#D8D4C9",
            metallic=0.0,
            roughness=0.68,
        ),
        "accent_forest": make_pbr_material(
            "Island_Accent_Forest",
            "#34C96C",
            roughness=0.35,
            emission_hex="#34C96C",
            emission_strength=0.18,
        ),
        "accent_volcano": make_pbr_material(
            "Island_Accent_Volcano",
            "#F26C29",
            roughness=0.35,
            emission_hex="#F26C29",
            emission_strength=0.22,
        ),
        "accent_western": make_pbr_material(
            "Island_Accent_Western",
            "#E69238",
            roughness=0.35,
            emission_hex="#E69238",
            emission_strength=0.18,
        ),
        "accent_harbor": make_pbr_material(
            "Island_Accent_Harbor",
            "#2AD4DF",
            roughness=0.35,
            emission_hex="#2AD4DF",
            emission_strength=0.20,
        ),
    }


def finalize_mesh_object(
    name: str,
    bm: bmesh.types.BMesh,
    parent: bpy.types.Object,
    materials: list[bpy.types.Material],
    *,
    smooth: bool = True,
    vertex_colors: dict[int, tuple[float, float, float, float]] | None = None,
    ensure_upward_normals: bool = False,
    ensure_upward_mat_indices: set[int] | None = None,
) -> bpy.types.Object:
    """Convert a BMesh into a linked Blender Object with optional per-vertex Color Attribute."""
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    if ensure_upward_normals:
        for face in bm.faces:
            face.normal_update()
            if face.normal.z < 0.0:
                face.normal_flip()
    else:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        if ensure_upward_mat_indices:
            for face in bm.faces:
                if face.material_index in ensure_upward_mat_indices:
                    face.normal_update()
                    if face.normal.z < 0.0:
                        face.normal_flip()

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()

    for mat in materials:
        mesh.materials.append(mat)

    if smooth:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))

    if vertex_colors is not None:
        attr = mesh.color_attributes.new(
            name="Color", type="FLOAT_COLOR", domain="CORNER"
        )
        # Assign per-loop color from the source vertex index
        for loop in mesh.loops:
            col = vertex_colors.get(loop.vertex_index, (1.0, 1.0, 1.0, 1.0))
            attr.data[loop.index].color = col

    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


# ---------------------------------------------------------------------------
# 1. Biome-Colored 520m Island Ground Mesh + Cliff/Beach Shoreline
# ---------------------------------------------------------------------------


def build_island_ground(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    bm = bmesh.new()
    vert_colors: dict[int, tuple[float, float, float, float]] = {}

    segments = 96
    # Interior flat rings (r in meters, y = 0.0) for smooth biome blending
    interior_radii = [
        18.0,
        38.0,
        58.0,
        74.0,
        90.0,
        108.0,
        128.0,
        145.0,
        165.0,
        188.0,
        212.0,
        234.0,
        248.0,
    ]

    # Center vertex
    center_v = bm.verts.new(gltf_to_blender(0.0, Y_GROUND, 0.0))
    center_col = srgb_to_linear_rgba(ground_color_srgb(0.0, 0.0, Y_GROUND, 0.0))

    rings: list[list[bmesh.types.BMVert]] = []
    ring_cols: list[list[tuple[float, float, float, float]]] = []

    # Build interior flat rings
    for r in interior_radii:
        ring: list[bmesh.types.BMVert] = []
        cols: list[tuple[float, float, float, float]] = []
        for i in range(segments):
            theta = 2.0 * math.pi * i / segments
            gx = r * math.cos(theta)
            gz = r * math.sin(theta)
            v = bm.verts.new(gltf_to_blender(gx, Y_GROUND, gz))
            ring.append(v)
            cols.append(srgb_to_linear_rgba(ground_color_srgb(gx, gz, Y_GROUND, 0.0)))
        rings.append(ring)
        ring_cols.append(cols)

    # Build outer shoreline transition rings (5 profile rings per angle):
    #   0: shoulder (playable rim, y = 0.0)
    #   1: upper lip (subtle bevel)
    #   2: mid slope / cliff ledge
    #   3: waterline crossing (y = -1.2m on beach, -1.45m on cliff)
    #   4: submerged coastal seabed skirt (tucked cleanly below ocean at y = -2.4m)
    shore_profiles = [
        # (beach_dr, cliff_dr, beach_y, cliff_y, shore_t)
        (-6.0, -4.5, 0.00, 0.00, 0.00),
        (-1.5, -1.0, -0.06, -0.10, 0.25),
        (1.6, 0.4, -0.58, -0.68, 0.65),
        (4.5, 2.2, -1.24, -1.48, 0.92),
        (9.0, 6.0, -2.30, -2.50, 1.00),
    ]

    for beach_dr, cliff_dr, beach_y, cliff_y, shore_t in shore_profiles:
        ring = []
        cols = []
        for i in range(segments):
            theta = 2.0 * math.pi * i / segments
            rc = coast_radius(theta)
            beach = shoreline_beach_factor(theta)
            dr = cliff_dr + (beach_dr - cliff_dr) * beach
            gy = cliff_y + (beach_y - cliff_y) * beach
            r = max(249.5, rc + dr)
            gx = r * math.cos(theta)
            gz = r * math.sin(theta)
            v = bm.verts.new(gltf_to_blender(gx, gy, gz))
            ring.append(v)
            cols.append(srgb_to_linear_rgba(ground_color_srgb(gx, gz, gy, shore_t)))
        rings.append(ring)
        ring_cols.append(cols)

    # Center fan faces
    first_ring = rings[0]
    for i in range(segments):
        inext = (i + 1) % segments
        bm.faces.new((center_v, first_ring[inext], first_ring[i]))

    # Quad rings
    for r_idx in range(len(rings) - 1):
        r0 = rings[r_idx]
        r1 = rings[r_idx + 1]
        for i in range(segments):
            inext = (i + 1) % segments
            bm.faces.new((r0[i], r0[inext], r1[inext], r1[i]))

    # Populate vertex-index -> color mapping
    bm.verts.index_update()
    vert_colors[center_v.index] = center_col
    for ring, cols in zip(rings, ring_cols):
        for v, c in zip(ring, cols):
            vert_colors[v.index] = c

    return finalize_mesh_object(
        "Collider_Ground_Island",
        bm,
        root,
        [mats["island_ground"]],
        smooth=True,
        vertex_colors=vert_colors,
        ensure_upward_normals=True,
    )


# ---------------------------------------------------------------------------
# 2. Sparkling Turquoise Ocean Disc (r = 380m at y = -1.2m) & Seafoam Ring
# ---------------------------------------------------------------------------


def build_ocean(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    bm = bmesh.new()
    vert_colors: dict[int, tuple[float, float, float, float]] = {}

    segments = 96
    radii = [120.0, 210.0, 248.0, 262.0, 276.0, 296.0, 322.0, 350.0, OCEAN_RADIUS]

    center_v = bm.verts.new(gltf_to_blender(0.0, OCEAN_Y, 0.0))
    center_col = srgb_to_linear_rgba(PALETTE_SRGB["ocean_shallow"])

    rings: list[list[bmesh.types.BMVert]] = []
    ring_cols: list[list[tuple[float, float, float, float]]] = []

    for r in radii:
        ring: list[bmesh.types.BMVert] = []
        cols: list[tuple[float, float, float, float]] = []
        for i in range(segments):
            theta = 2.0 * math.pi * i / segments
            gx = r * math.cos(theta)
            gz = r * math.sin(theta)

            # Subtle gentle wave shimmer outside the coastline for sparkling highlights
            ripple_amp = smoothstep(266.0, 295.0, r) * (1.0 - smoothstep(365.0, 380.0, r))
            ripple = ripple_amp * (
                0.055 * math.sin(10.0 * theta + r * 0.14)
                + 0.035 * math.cos(17.0 * theta - r * 0.09)
            )
            gy = OCEAN_Y + ripple

            v = bm.verts.new(gltf_to_blender(gx, gy, gz))
            ring.append(v)

            # Depth color gradient from luminous coastal turquoise to rich cerulean
            if r <= 278.0:
                col_srgb = mix_rgb(
                    PALETTE_SRGB["ocean_shallow"],
                    PALETTE_SRGB["ocean_mid"],
                    smoothstep(256.0, 282.0, r),
                )
            else:
                col_srgb = mix_rgb(
                    PALETTE_SRGB["ocean_mid"],
                    PALETTE_SRGB["ocean_deep"],
                    smoothstep(282.0, 368.0, r),
                )
            cols.append(srgb_to_linear_rgba(col_srgb))
        rings.append(ring)
        ring_cols.append(cols)

    for i in range(segments):
        inext = (i + 1) % segments
        bm.faces.new((center_v, rings[0][inext], rings[0][i]))

    for r_idx in range(len(rings) - 1):
        r0 = rings[r_idx]
        r1 = rings[r_idx + 1]
        for i in range(segments):
            inext = (i + 1) % segments
            bm.faces.new((r0[i], r0[inext], r1[inext], r1[i]))

    bm.verts.index_update()
    vert_colors[center_v.index] = center_col
    for ring, cols in zip(rings, ring_cols):
        for v, c in zip(ring, cols):
            vert_colors[v.index] = c

    return finalize_mesh_object(
        "Island_Ocean",
        bm,
        root,
        [mats["ocean_water"]],
        smooth=True,
        vertex_colors=vert_colors,
        ensure_upward_normals=True,
    )


def build_ocean_foam(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Create a double-ring scalloped white seafoam ribbon hugging the island coastline."""
    bm = bmesh.new()
    segments = 128

    def add_foam_band(
        inner_offset: float,
        outer_offset: float,
        y_height: float,
        scallop_amp: float,
        freq1: float,
        freq2: float,
        phase: float,
    ) -> None:
        inner_ring: list[bmesh.types.BMVert] = []
        outer_ring: list[bmesh.types.BMVert] = []
        for i in range(segments):
            theta = 2.0 * math.pi * i / segments
            rw = shoreline_waterline_radius(theta)
            wave = scallop_amp * (
                0.65 * math.sin(freq1 * theta + phase)
                + 0.35 * math.cos(freq2 * theta - phase * 1.3)
            )
            r_in = rw + inner_offset + wave * 0.35
            r_out = rw + outer_offset + wave
            inner_ring.append(
                bm.verts.new(
                    gltf_to_blender(r_in * math.cos(theta), y_height, r_in * math.sin(theta))
                )
            )
            outer_ring.append(
                bm.verts.new(
                    gltf_to_blender(r_out * math.cos(theta), y_height, r_out * math.sin(theta))
                )
            )
        for i in range(segments):
            inext = (i + 1) % segments
            bm.faces.new((inner_ring[i], inner_ring[inext], outer_ring[inext], outer_ring[i]))

    # Primary shoreline surf foam hugging the island coast
    add_foam_band(-1.6, 3.8, OCEAN_Y + 0.055, 1.15, 18.0, 29.0, 0.3)
    # Delicate secondary offshore wave-crest ribbon
    add_foam_band(7.4, 9.5, OCEAN_Y + 0.040, 1.45, 14.0, 23.0, 1.7)

    return finalize_mesh_object(
        "Island_Ocean_Foam",
        bm,
        root,
        [mats["ocean_foam"]],
        smooth=False,
        ensure_upward_normals=True,
    )


# ---------------------------------------------------------------------------
# 3. Stylized Offshore Coastal Rocks (Framing Each Quadrant)
# ---------------------------------------------------------------------------


def build_coastal_rocks(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> bpy.types.Object:
    """Place low-poly biome-colored offshore sea stacks outside the playable shoreline."""
    bm = bmesh.new()
    vert_colors: dict[int, tuple[float, float, float, float]] = {}

    # 20 scenic angles well outside the playable 260m shore
    rock_specs = [
        # (angle_deg, extra_r, rx, ry, rz, yaw_deg)
        (-168.0, 11.0, 4.2, 3.4, 3.8, 12.0),
        (-150.0, 14.0, 5.4, 4.6, 4.4, 48.0),
        (-130.0, 10.5, 3.8, 3.0, 3.4, 80.0),
        (-112.0, 15.0, 4.8, 4.0, 4.2, 22.0),
        (-95.0, 13.0, 3.6, 3.2, 3.2, 65.0),
        (-74.0, 12.0, 5.2, 5.8, 4.6, 35.0),
        (-54.0, 15.5, 6.2, 7.2, 5.0, 15.0),
        (-34.0, 11.5, 4.8, 5.4, 4.2, 92.0),
        (-14.0, 14.0, 5.5, 6.0, 4.6, 55.0),
        (10.0, 15.0, 3.8, 2.2, 3.6, 25.0),
        (32.0, 17.0, 4.4, 2.0, 4.0, 70.0),
        (56.0, 14.5, 3.6, 1.9, 3.2, 110.0),
        (78.0, 16.0, 4.2, 2.3, 3.8, 42.0),
        (102.0, 12.5, 4.8, 4.2, 4.0, 18.0),
        (124.0, 15.0, 5.6, 5.2, 4.6, 62.0),
        (146.0, 12.0, 5.0, 4.8, 4.2, 85.0),
        (166.0, 14.5, 4.4, 3.8, 3.8, 30.0),
    ]

    for idx, (ang_deg, extra_r, rx, ry, rz, yaw_deg) in enumerate(rock_specs):
        theta = math.radians(ang_deg)
        r = shoreline_waterline_radius(theta) + extra_r
        gx = r * math.cos(theta)
        gz = r * math.sin(theta)
        gy = OCEAN_Y + ry * 0.35

        w = biome_weights(ISLAND_RADIUS * math.cos(theta), ISLAND_RADIUS * math.sin(theta))
        rock_srgb = weighted_rgb(
            [
                (w["forest"] + w["city"], PALETTE_SRGB["cliff_limestone"]),
                (w["volcano"], PALETTE_SRGB["cliff_basalt"]),
                (w["western"], PALETTE_SRGB["cliff_redrock"]),
                (w["harbor"], PALETTE_SRGB["cliff_sand"]),
            ]
        )

        # Create faceted icosphere rock with subtle organic vertical shaping
        res = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=1.0)
        verts: list[bmesh.types.BMVert] = res["verts"]
        yaw = math.radians(yaw_deg)
        rot = Matrix.Rotation(yaw, 3, "Z")
        center_b = gltf_to_blender(gx, gy, gz)

        for v in verts:
            p = v.co.copy()
            # Facet/crag displacement deterministic per rock
            crag = 1.0 + 0.16 * math.sin(p.x * 3.7 + idx) * math.cos(p.y * 4.1 - idx)
            # Flatten bottom slightly and taper top on volcanic/western spires
            z_scale = ry * (1.15 if p.z > 0.0 else 0.75)
            local = Vector((p.x * rx * crag, p.y * rz * crag, p.z * z_scale))
            v.co = center_b + (rot @ local)

        bm.verts.index_update()
        for v in verts:
            # Slight lighter highlight near rock top
            top_t = clamp((v.co.z - OCEAN_Y) / max(1.0, ry * 1.4), 0.0, 1.0)
            c_srgb = mix_rgb(rock_srgb, (min(1.0, rock_srgb[0] + 0.12), min(1.0, rock_srgb[1] + 0.12), min(1.0, rock_srgb[2] + 0.12)), top_t * 0.45)
            vert_colors[v.index] = srgb_to_linear_rgba(c_srgb)

    return finalize_mesh_object(
        "Island_Coastal_Rocks",
        bm,
        root,
        [mats["coastal_rocks"]],
        smooth=False,
        vertex_colors=vert_colors,
    )


# ---------------------------------------------------------------------------
# 4. Inter-Biome Ring Highway, Radial Boulevards, Markings & Guard Curbs
# ---------------------------------------------------------------------------


def radial_boulevard_specs() -> list[dict[str, Any]]:
    """Return the 8 radial boulevards: 4 cardinal + 4 diagonal biome links."""
    specs: list[dict[str, Any]] = [
        # 4 Cardinal Radial Boulevards (N, E, S, W)
        {
            "name": "North_Cavern_Corridor",
            "angle": -0.5 * math.pi,
            "width": CARDINAL_BOULEVARD_WIDTH,
            "is_cardinal": True,
            "curb_gaps": [(76.0, 96.0)],  # Keep cavern entrance clear
        },
        {
            "name": "East_Volcano_Harbor_Link",
            "angle": 0.0,
            "width": CARDINAL_BOULEVARD_WIDTH,
            "is_cardinal": True,
            "curb_gaps": [],
        },
        {
            "name": "South_Sunport_Promenade",
            "angle": 0.5 * math.pi,
            "width": CARDINAL_BOULEVARD_WIDTH,
            "is_cardinal": True,
            "curb_gaps": [],
        },
        {
            "name": "West_Forest_Western_Link",
            "angle": math.pi,
            "width": CARDINAL_BOULEVARD_WIDTH,
            "is_cardinal": True,
            "curb_gaps": [],
        },
    ]

    # 4 Diagonal Direct Biome Boulevards (City <-> Forest/Volcano/Western/Harbor)
    for biome_key in ("forest", "volcano", "western", "harbor"):
        bx, bz = BIOME_CENTERS[biome_key]
        specs.append(
            {
                "name": f"City_to_{biome_key.title()}",
                "angle": math.atan2(bz, bx),
                "width": DIAGONAL_BOULEVARD_WIDTH,
                "is_cardinal": False,
                "biome": biome_key,
                "curb_gaps": [],
            }
        )
    return specs


def add_quad_gltf(
    bm: bmesh.types.BMesh,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    mat_idx: int,
) -> None:
    v0 = bm.verts.new(gltf_to_blender(*p0))
    v1 = bm.verts.new(gltf_to_blender(*p1))
    v2 = bm.verts.new(gltf_to_blender(*p2))
    v3 = bm.verts.new(gltf_to_blender(*p3))
    f = bm.faces.new((v0, v1, v2, v3))
    f.material_index = mat_idx


def add_ring_strip(
    bm: bmesh.types.BMesh,
    r_inner: float,
    r_outer: float,
    y_top: float,
    segments: int,
    mat_idx: int,
    *,
    add_skirts: bool = False,
    y_skirt: float = 0.0,
) -> None:
    in_ring = []
    out_ring = []
    for i in range(segments):
        theta = 2.0 * math.pi * i / segments
        c, s = math.cos(theta), math.sin(theta)
        in_ring.append(bm.verts.new(gltf_to_blender(r_inner * c, y_top, r_inner * s)))
        out_ring.append(bm.verts.new(gltf_to_blender(r_outer * c, y_top, r_outer * s)))

    for i in range(segments):
        inext = (i + 1) % segments
        f = bm.faces.new((in_ring[i], in_ring[inext], out_ring[inext], out_ring[i]))
        f.material_index = mat_idx

    if add_skirts:
        in_bot = []
        out_bot = []
        for i in range(segments):
            theta = 2.0 * math.pi * i / segments
            c, s = math.cos(theta), math.sin(theta)
            in_bot.append(
                bm.verts.new(gltf_to_blender((r_inner - 0.18) * c, y_skirt, (r_inner - 0.18) * s))
            )
            out_bot.append(
                bm.verts.new(gltf_to_blender((r_outer + 0.18) * c, y_skirt, (r_outer + 0.18) * s))
            )
        for i in range(segments):
            inext = (i + 1) % segments
            f1 = bm.faces.new((in_bot[i], in_bot[inext], in_ring[inext], in_ring[i]))
            f1.material_index = mat_idx
            f2 = bm.faces.new((out_ring[i], out_ring[inext], out_bot[inext], out_bot[i]))
            f2.material_index = mat_idx


def add_disc_gltf(
    bm: bmesh.types.BMesh,
    cx: float,
    cz: float,
    radius: float,
    y_height: float,
    segments: int,
    mat_idx: int,
) -> None:
    center = bm.verts.new(gltf_to_blender(cx, y_height, cz))
    ring = []
    for i in range(segments):
        theta = 2.0 * math.pi * i / segments
        ring.append(
            bm.verts.new(
                gltf_to_blender(cx + radius * math.cos(theta), y_height, cz + radius * math.sin(theta))
            )
        )
    for i in range(segments):
        inext = (i + 1) % segments
        f = bm.faces.new((center, ring[inext], ring[i]))
        f.material_index = mat_idx


def add_beveled_curb_strip(
    bm: bmesh.types.BMesh,
    centerline: list[tuple[float, float]],
    half_width: float,
    height: float,
    mat_idx: int,
) -> None:
    """Extrude a clean, low-profile beveled guard curb along a 2D glTF (x, z) polyline."""
    if len(centerline) < 2:
        return

    # 4-point cross-section in (lateral_offset, height):
    #   bottom-left, top-left, top-right, bottom-right
    top_hw = half_width * 0.62
    profile = [
        (-half_width, 0.0),
        (-top_hw, height),
        (top_hw, height),
        (half_width, 0.0),
    ]

    rings: list[list[bmesh.types.BMVert]] = []
    n = len(centerline)
    for idx, (px, pz) in enumerate(centerline):
        if idx == 0:
            tx = centerline[1][0] - px
            tz = centerline[1][1] - pz
        elif idx == n - 1:
            tx = px - centerline[n - 2][0]
            tz = pz - centerline[n - 2][1]
        else:
            tx = centerline[idx + 1][0] - centerline[idx - 1][0]
            tz = centerline[idx + 1][1] - centerline[idx - 1][1]
        tlen = math.hypot(tx, tz)
        if tlen < 1e-6:
            tx, tz = 1.0, 0.0
        else:
            tx /= tlen
            tz /= tlen
        # Right-hand perpendicular in XZ
        nx, nz = -tz, tx

        ring = []
        for lat, h in profile:
            ring.append(bm.verts.new(gltf_to_blender(px + nx * lat, h, pz + nz * lat)))
        rings.append(ring)

    # Side & top quads
    for i in range(n - 1):
        r0, r1 = rings[i], rings[i + 1]
        for k in range(len(profile) - 1):
            f = bm.faces.new((r0[k], r0[k + 1], r1[k + 1], r1[k]))
            f.material_index = mat_idx

    # End caps (clean sloped/closed ends)
    f_start = bm.faces.new((rings[0][3], rings[0][2], rings[0][1], rings[0][0]))
    f_start.material_index = mat_idx
    f_end = bm.faces.new((rings[-1][0], rings[-1][1], rings[-1][2], rings[-1][3]))
    f_end.material_index = mat_idx


def biome_accent_mat_index(gx: float, gz: float) -> int:
    """Return accent material slot index (1..4) for a glTF (x, z) point."""
    # Materials list on curb mesh:
    # 0 = curb_concrete, 1 = accent_forest, 2 = accent_volcano, 3 = accent_western, 4 = accent_harbor
    if gx < 0.0 and gz < 0.0:
        return 1
    if gx >= 0.0 and gz < 0.0:
        return 2
    if gx < 0.0 and gz >= 0.0:
        return 3
    return 4


def build_road_network(
    root: bpy.types.Object, mats: dict[str, bpy.types.Material]
) -> list[bpy.types.Object]:
    """Build Ring Highway, Central Plaza Ring, 8 Radial Boulevards, Stripes & Curbs."""
    boulevards = radial_boulevard_specs()
    boul_angles = [b["angle"] for b in boulevards]
    biome_portal_angles = [
        math.atan2(BIOME_CENTERS[k][1], BIOME_CENTERS[k][0])
        for k in ("forest", "volcano", "western", "harbor")
    ]

    # ------------------------------------------------------------------
    # A. Ring Highway + Central Plaza Ring + 8 Intersection Junction Pads
    # ------------------------------------------------------------------
    bm_ring = bmesh.new()
    # mat 0 = road_asphalt, mat 1 = road_plaza_stone
    add_ring_strip(
        bm_ring,
        RING_HIGHWAY_RADIUS - 0.5 * RING_HIGHWAY_WIDTH,
        RING_HIGHWAY_RADIUS + 0.5 * RING_HIGHWAY_WIDTH,
        Y_RING_HIGHWAY_DECK,
        segments=96,
        mat_idx=0,
        add_skirts=True,
        y_skirt=0.0,
    )
    add_ring_strip(
        bm_ring,
        PLAZA_RING_RADIUS - 0.5 * PLAZA_RING_WIDTH,
        PLAZA_RING_RADIUS + 0.5 * PLAZA_RING_WIDTH,
        Y_PLAZA_RING_DECK,
        segments=64,
        mat_idx=0,
        add_skirts=True,
        y_skirt=0.0,
    )

    # 8 roundabout junction aprons where radial boulevards meet Ring Highway
    for spec in boulevards:
        ang = spec["angle"]
        jx = RING_HIGHWAY_RADIUS * math.cos(ang)
        jz = RING_HIGHWAY_RADIUS * math.sin(ang)
        add_disc_gltf(bm_ring, jx, jz, 9.6, Y_JUNCTION_DECK, segments=16, mat_idx=0)
        add_disc_gltf(
            bm_ring, jx, jz, 4.4, Y_JUNCTION_DECK + 0.008, segments=16, mat_idx=1
        )

    ring_obj = finalize_mesh_object(
        "Island_Ring_Highway",
        bm_ring,
        root,
        [mats["road_asphalt"], mats["road_plaza_stone"]],
        smooth=False,
        ensure_upward_normals=True,
    )

    # ------------------------------------------------------------------
    # B. 8 Radial Boulevards (4 Cardinal + 4 Diagonal Biome Connectors)
    # ------------------------------------------------------------------
    bm_rad = bmesh.new()
    r_start = PLAZA_RING_RADIUS
    r_end = RING_HIGHWAY_RADIUS

    for spec in boulevards:
        ang = spec["angle"]
        hw = 0.5 * spec["width"]
        dx, dz = math.cos(ang), math.sin(ang)
        nx, nz = -dz, dx

        # Split along length for clean vertex density
        steps = 6
        for s in range(steps):
            ra = r_start + (r_end - r_start) * (s / steps)
            rb = r_start + (r_end - r_start) * ((s + 1) / steps)
            p0 = (ra * dx - hw * nx, Y_RADIAL_DECK, ra * dz - hw * nz)
            p1 = (ra * dx + hw * nx, Y_RADIAL_DECK, ra * dz + hw * nz)
            p2 = (rb * dx + hw * nx, Y_RADIAL_DECK, rb * dz + hw * nz)
            p3 = (rb * dx - hw * nx, Y_RADIAL_DECK, rb * dz - hw * nz)
            add_quad_gltf(bm_rad, p0, p1, p2, p3, mat_idx=0)

    rad_obj = finalize_mesh_object(
        "Island_Radial_Boulevards",
        bm_rad,
        root,
        [mats["road_asphalt"]],
        smooth=False,
        ensure_upward_normals=True,
    )

    # ------------------------------------------------------------------
    # C. Crisp Dashed Road Stripes & Shoulder Lines
    # ------------------------------------------------------------------
    bm_marks = bmesh.new()
    # mat 0 = stripe_yellow, mat 1 = stripe_white

    # 1) Ring Highway golden-yellow dashed centerline (skip inside junction plazas)
    dash_count = 48
    dash_arc = (2.0 * math.pi / dash_count) * 0.48
    ring_mark_y = Y_RING_HIGHWAY_DECK + Y_MARKING_OFFSET
    junction_clear_rad = 10.6 / RING_HIGHWAY_RADIUS

    for i in range(dash_count):
        a_mid = 2.0 * math.pi * (i + 0.5) / dash_count
        if any(abs(wrap_angle_diff(a_mid, ba)) < junction_clear_rad for ba in boul_angles):
            continue
        a0 = a_mid - 0.5 * dash_arc
        a1 = a_mid + 0.5 * dash_arc
        r_in = RING_HIGHWAY_RADIUS - 0.22
        r_out = RING_HIGHWAY_RADIUS + 0.22
        add_quad_gltf(
            bm_marks,
            (r_in * math.cos(a0), ring_mark_y, r_in * math.sin(a0)),
            (r_in * math.cos(a1), ring_mark_y, r_in * math.sin(a1)),
            (r_out * math.cos(a1), ring_mark_y, r_out * math.sin(a1)),
            (r_out * math.cos(a0), ring_mark_y, r_out * math.sin(a0)),
            mat_idx=0,
        )

    # 2) Ring Highway white inner/outer shoulder lines (skip junction plazas)
    shoulder_segs = 96
    for side in (-1.0, 1.0):
        r_mid = RING_HIGHWAY_RADIUS + side * (0.5 * RING_HIGHWAY_WIDTH - 0.65)
        r_in = r_mid - 0.14
        r_out = r_mid + 0.14
        for i in range(shoulder_segs):
            a0 = 2.0 * math.pi * i / shoulder_segs
            a1 = 2.0 * math.pi * (i + 1) / shoulder_segs
            a_mid = 0.5 * (a0 + a1)
            if any(abs(wrap_angle_diff(a_mid, ba)) < junction_clear_rad for ba in boul_angles):
                continue
            add_quad_gltf(
                bm_marks,
                (r_in * math.cos(a0), ring_mark_y, r_in * math.sin(a0)),
                (r_in * math.cos(a1), ring_mark_y, r_in * math.sin(a1)),
                (r_out * math.cos(a1), ring_mark_y, r_out * math.sin(a1)),
                (r_out * math.cos(a0), ring_mark_y, r_out * math.sin(a0)),
                mat_idx=1,
            )

    # 3) Junction plaza decorative golden accent rings
    for spec in boulevards:
        ang = spec["angle"]
        jx = RING_HIGHWAY_RADIUS * math.cos(ang)
        jz = RING_HIGHWAY_RADIUS * math.sin(ang)
        jy = Y_JUNCTION_DECK + Y_MARKING_OFFSET
        segs = 16
        for i in range(segs):
            t0 = 2.0 * math.pi * i / segs
            t1 = 2.0 * math.pi * (i + 1) / segs
            add_quad_gltf(
                bm_marks,
                (jx + 4.35 * math.cos(t0), jy, jz + 4.35 * math.sin(t0)),
                (jx + 4.35 * math.cos(t1), jy, jz + 4.35 * math.sin(t1)),
                (jx + 4.75 * math.cos(t1), jy, jz + 4.75 * math.sin(t1)),
                (jx + 4.75 * math.cos(t0), jy, jz + 4.75 * math.sin(t0)),
                mat_idx=0,
            )

    # 4) Central Plaza Ring subtle cream dashed centerline
    plaza_mark_y = Y_PLAZA_RING_DECK + Y_MARKING_OFFSET
    plaza_dashes = 32
    plaza_dash_arc = (2.0 * math.pi / plaza_dashes) * 0.45
    plaza_clear_rad = 8.0 / PLAZA_RING_RADIUS
    for i in range(plaza_dashes):
        a_mid = 2.0 * math.pi * (i + 0.5) / plaza_dashes
        if any(abs(wrap_angle_diff(a_mid, ba)) < plaza_clear_rad for ba in boul_angles):
            continue
        a0 = a_mid - 0.5 * plaza_dash_arc
        a1 = a_mid + 0.5 * plaza_dash_arc
        add_quad_gltf(
            bm_marks,
            ((PLAZA_RING_RADIUS - 0.16) * math.cos(a0), plaza_mark_y, (PLAZA_RING_RADIUS - 0.16) * math.sin(a0)),
            ((PLAZA_RING_RADIUS - 0.16) * math.cos(a1), plaza_mark_y, (PLAZA_RING_RADIUS - 0.16) * math.sin(a1)),
            ((PLAZA_RING_RADIUS + 0.16) * math.cos(a1), plaza_mark_y, (PLAZA_RING_RADIUS + 0.16) * math.sin(a1)),
            ((PLAZA_RING_RADIUS + 0.16) * math.cos(a0), plaza_mark_y, (PLAZA_RING_RADIUS + 0.16) * math.sin(a0)),
            mat_idx=1,
        )

    # 5) Radial Boulevard dashed centerlines & shoulder stripes
    rad_mark_y = Y_RADIAL_DECK + Y_MARKING_OFFSET
    for spec in boulevards:
        ang = spec["angle"]
        hw = 0.5 * spec["width"]
        dx, dz = math.cos(ang), math.sin(ang)
        nx, nz = -dz, dx
        center_mat = 0 if spec["is_cardinal"] else 1

        # Dashed centerline from r = 66m to r = 132m
        r_pos = 67.0
        while r_pos + 4.8 <= 133.0:
            ra, rb = r_pos, r_pos + 4.8
            add_quad_gltf(
                bm_marks,
                (ra * dx - 0.18 * nx, rad_mark_y, ra * dz - 0.18 * nz),
                (ra * dx + 0.18 * nx, rad_mark_y, ra * dz + 0.18 * nz),
                (rb * dx + 0.18 * nx, rad_mark_y, rb * dz + 0.18 * nz),
                (rb * dx - 0.18 * nx, rad_mark_y, rb * dz - 0.18 * nz),
                mat_idx=center_mat,
            )
            r_pos += 9.6

        # Crisp white shoulder lines along both sides
        for side in (-1.0, 1.0):
            lat = side * (hw - 0.58)
            ra, rb = 65.5, 134.0
            add_quad_gltf(
                bm_marks,
                (ra * dx + (lat - 0.12) * nx, rad_mark_y, ra * dz + (lat - 0.12) * nz),
                (ra * dx + (lat + 0.12) * nx, rad_mark_y, ra * dz + (lat + 0.12) * nz),
                (rb * dx + (lat + 0.12) * nx, rad_mark_y, rb * dz + (lat + 0.12) * nz),
                (rb * dx + (lat - 0.12) * nx, rad_mark_y, rb * dz + (lat - 0.12) * nz),
                mat_idx=1,
            )

    marks_obj = finalize_mesh_object(
        "Island_Road_Markings",
        bm_marks,
        root,
        [mats["stripe_yellow"], mats["stripe_white"]],
        smooth=False,
        ensure_upward_normals=True,
    )

    # ------------------------------------------------------------------
    # D. Beveled Guard Curbs with Generous Biome Entry Openings
    # ------------------------------------------------------------------
    bm_curbs = bmesh.new()
    # mat 0 = curb_concrete, 1..4 = biome reflector accents
    curb_hw = 0.34
    curb_h = 0.24

    # 1) Ring Highway inner & outer curbs broken cleanly at all 8 intersections
    #    and outer biome entry portals
    ring_curb_segs = 144
    inner_gap_rad = 12.2 / RING_HIGHWAY_RADIUS
    outer_portal_gap_rad = 18.0 / RING_HIGHWAY_RADIUS

    for side in (-1.0, 1.0):
        r_curb = RING_HIGHWAY_RADIUS + side * (0.5 * RING_HIGHWAY_WIDTH + curb_hw - 0.08)
        run: list[tuple[float, float]] = []

        def flush_run(pts: list[tuple[float, float]]) -> None:
            if len(pts) < 2:
                return
            add_beveled_curb_strip(bm_curbs, pts, curb_hw, curb_h, mat_idx=0)
            # Add a crisp biome-colored reflector cap strip at the midpoint of each curb arc
            mid = len(pts) // 2
            if 0 < mid < len(pts) - 1:
                mx, mz = pts[mid]
                px, pz = pts[mid - 1]
                nx_p, nz_p = pts[mid + 1]
                tx, tz = nx_p - px, nz_p - pz
                tlen = math.hypot(tx, tz)
                if tlen > 1e-5:
                    tx /= tlen
                    tz /= tlen
                    rx, rz = -tz, tx
                    accent_idx = biome_accent_mat_index(mx, mz)
                    hl, hw_a = 1.6, 0.16
                    ay = curb_h + 0.008
                    add_quad_gltf(
                        bm_curbs,
                        (mx - hl * tx - hw_a * rx, ay, mz - hl * tz - hw_a * rz),
                        (mx - hl * tx + hw_a * rx, ay, mz - hl * tz + hw_a * rz),
                        (mx + hl * tx + hw_a * rx, ay, mz + hl * tz + hw_a * rz),
                        (mx + hl * tx - hw_a * rx, ay, mz + hl * tz - hw_a * rz),
                        mat_idx=accent_idx,
                    )

        for i in range(ring_curb_segs + 1):
            ang = 2.0 * math.pi * (i % ring_curb_segs) / ring_curb_segs
            blocked = any(abs(wrap_angle_diff(ang, ba)) < inner_gap_rad for ba in boul_angles)
            if side > 0.0 and not blocked:
                blocked = any(
                    abs(wrap_angle_diff(ang, pa)) < outer_portal_gap_rad
                    for pa in biome_portal_angles
                )
            if blocked:
                flush_run(run)
                run = []
            else:
                run.append((r_curb * math.cos(ang), r_curb * math.sin(ang)))
        flush_run(run)

    # 2) Radial Boulevard low side curbs (broken at intersections & cavern entrance)
    for spec in boulevards:
        ang = spec["angle"]
        hw = 0.5 * spec["width"]
        dx, dz = math.cos(ang), math.sin(ang)
        nx, nz = -dz, dx
        gaps: list[tuple[float, float]] = spec["curb_gaps"]

        # Build intervals from r = 70m to r = 130m minus any gaps
        intervals: list[tuple[float, float]] = [(70.0, 130.0)]
        for g0, g1 in gaps:
            next_intervals: list[tuple[float, float]] = []
            for a, b in intervals:
                if g1 <= a or g0 >= b:
                    next_intervals.append((a, b))
                else:
                    if g0 > a + 3.0:
                        next_intervals.append((a, g0))
                    if g1 < b - 3.0:
                        next_intervals.append((g1, b))
            intervals = next_intervals

        for side in (-1.0, 1.0):
            lat = side * (hw + curb_hw - 0.08)
            for ra, rb in intervals:
                pts = [
                    (ra * dx + lat * nx, ra * dz + lat * nz),
                    (0.5 * (ra + rb) * dx + lat * nx, 0.5 * (ra + rb) * dz + lat * nz),
                    (rb * dx + lat * nx, rb * dz + lat * nz),
                ]
                add_beveled_curb_strip(bm_curbs, pts, curb_hw * 0.9, curb_h * 0.88, mat_idx=0)

    curbs_obj = finalize_mesh_object(
        "Island_Road_Curbs",
        bm_curbs,
        root,
        [
            mats["curb_concrete"],
            mats["accent_forest"],
            mats["accent_volcano"],
            mats["accent_western"],
            mats["accent_harbor"],
        ],
        smooth=False,
        ensure_upward_mat_indices={1, 2, 3, 4},
    )

    return [ring_obj, rad_obj, marks_obj, curbs_obj]


# ---------------------------------------------------------------------------
# Complete Island Base Assembly
# ---------------------------------------------------------------------------


def build_island_base_scene() -> bpy.types.Object:
    clear_scene()
    mats = create_materials()

    root = bpy.data.objects.new("GrandIslandBase", None)
    bpy.context.scene.collection.objects.link(root)

    build_island_ground(root, mats)
    build_ocean(root, mats)
    build_ocean_foam(root, mats)
    build_coastal_rocks(root, mats)
    build_road_network(root, mats)

    return root


# ---------------------------------------------------------------------------
# Scene Cleanup, Statistics, Export & Manifest Merge (--assemble)
# ---------------------------------------------------------------------------


def remove_cameras_and_lights() -> tuple[int, int]:
    """Strip all Camera and Light objects (and data blocks) from the scene."""
    removed_cams = 0
    removed_lights = 0
    for obj in list(bpy.data.objects):
        if obj.type == "CAMERA":
            bpy.data.objects.remove(obj, do_unlink=True)
            removed_cams += 1
        elif obj.type == "LIGHT":
            bpy.data.objects.remove(obj, do_unlink=True)
            removed_lights += 1
    for cam in list(bpy.data.cameras):
        if cam.users == 0:
            bpy.data.cameras.remove(cam)
    for light in list(bpy.data.lights):
        if light.users == 0:
            bpy.data.lights.remove(light)
    return removed_cams, removed_lights


def count_scene_geometry() -> tuple[int, int]:
    """Return (mesh_object_count, total_triangle_count) across the current scene."""
    mesh_objs = 0
    total_tris = 0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        mesh_objs += 1
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if mesh is not None:
            total_tris += sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)
            eval_obj.to_mesh_clear()
    return mesh_objs, total_tris


def export_glb(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_path),
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_normals=True,
        export_materials="EXPORT",
        export_vertex_color="MATERIAL",
        export_cameras=False,
        export_lights=False,
        export_draco_mesh_compression_enable=False,
    )


def discover_biome_glbs() -> tuple[list[Path], list[str]]:
    """Find all existing biome .glbs (canonical order first, plus any extras; never island_base)."""
    found: list[Path] = []
    missing: list[str] = []
    seen: set[str] = set()

    for name in CANONICAL_BIOME_GLBS:
        seen.add(name)
        p = BIOMES_MODELS_DIR / name
        if p.is_file():
            found.append(p)
        else:
            missing.append(name)

    if BIOMES_MODELS_DIR.is_dir():
        for extra in sorted(BIOMES_MODELS_DIR.glob("*.glb")):
            if extra.name == ISLAND_BASE_GLB.name or extra.name in seen:
                continue
            found.append(extra)

    return found, missing


def discover_biome_manifests() -> list[Path]:
    """Find all biome JSON manifests in tools/biomes/ (canonical order first, excluding output)."""
    found: list[Path] = []
    seen: set[str] = set()

    for name in CANONICAL_MANIFESTS:
        seen.add(name)
        p = BIOMES_TOOLS_DIR / name
        if p.is_file():
            found.append(p)

    if BIOMES_TOOLS_DIR.is_dir():
        for extra in sorted(BIOMES_TOOLS_DIR.glob("*.json")):
            if extra.name == MERGED_MANIFEST_JSON.name or extra.name in seen:
                continue
            if extra.name.endswith("_district.json") or extra.name == "sky_and_cavern.json":
                found.append(extra)

    return found


def merge_biome_manifests(
    manifest_paths: list[Path],
    *,
    total_triangles: int,
    total_mesh_objects: int,
    glb_bytes: int,
    imported_glbs: list[Path],
) -> dict[str, Any]:
    """Merge all tools/biomes/*_district.json + sky_and_cavern.json into grand_island_manifest.json."""
    biomes_entries: list[dict[str, Any]] = []
    merged_lists: dict[str, list[Any]] = {}
    sources: list[str] = []

    # Metadata list keys that are NOT gameplay anchor lists
    non_anchor_list_keys = {"center", "bounds", "bbox", "size", "color", "tags", "sources"}

    def append_anchor_items(key: str, items: list[Any], biome_id: str) -> None:
        bucket = merged_lists.setdefault(key, [])
        for item in items:
            if isinstance(item, dict):
                copied = dict(item)
                copied.setdefault("biome", biome_id)
                bucket.append(copied)
            else:
                bucket.append(item)

    for mpath in manifest_paths:
        rel_src = rel_posix(mpath)
        sources.append(rel_src)
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue

        biome_id = str(
            data.get("biome")
            or data.get("id")
            or data.get("district")
            or mpath.stem
        )
        entry = dict(data)
        entry["source_file"] = rel_src
        biomes_entries.append(entry)

        # Collect top-level anchor lists
        for key, value in data.items():
            if key in non_anchor_list_keys:
                continue
            if isinstance(value, list) and (len(value) == 0 or isinstance(value[0], (dict, list))):
                append_anchor_items(key, value, biome_id)

        # Also support nested "anchors": { ... } containers if a biome script uses that layout
        nested_anchors = data.get("anchors")
        if isinstance(nested_anchors, dict):
            for key, value in nested_anchors.items():
                if isinstance(value, list):
                    append_anchor_items(key, value, biome_id)

    anchor_counts = {k: len(v) for k, v in sorted(merged_lists.items())}
    total_anchors = sum(anchor_counts.values())

    merged: dict[str, Any] = {
        "island": {
            "id": "sunport_city",
            "name": "Sunport Grand Island",
            "diameter_m": ISLAND_RADIUS * 2.0,
            "playable_radius_m": ISLAND_RADIUS,
            "ocean_radius_m": OCEAN_RADIUS,
            "ocean_y": OCEAN_Y,
            "ring_highway_radius_m": RING_HIGHWAY_RADIUS,
            "plaza_ring_radius_m": PLAZA_RING_RADIUS,
            "model": "models/tracks/sunport_city.glb",
        },
        "sources": sources,
        "imported_glbs": [rel_posix(p) for p in imported_glbs],
        "biomes": biomes_entries,
        "counts": {
            "biomes_merged": len(biomes_entries),
            "total_anchors": total_anchors,
            **anchor_counts,
        },
        "stats": {
            "mesh_objects": total_mesh_objects,
            "total_triangles": total_triangles,
            "glb_bytes": glb_bytes,
            "glb_path": rel_posix(UNIFIED_ISLAND_GLB),
        },
    }

    # Attach every merged anchor list cleanly at top level
    for key, items in sorted(merged_lists.items()):
        if key not in merged:
            merged[key] = items

    MERGED_MANIFEST_JSON.parent.mkdir(parents=True, exist_ok=True)
    MERGED_MANIFEST_JSON.write_text(
        json.dumps(merged, indent=2) + "\n", encoding="utf-8"
    )
    return merged


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        script_args = argv[argv.index("--") + 1 :]
    else:
        # Also tolerate passing --assemble directly if Blender forwarded it
        script_args = [a for a in argv[1:] if a == "--assemble"]

    parser = argparse.ArgumentParser(
        description="Build Starstride Grand Island base terrain or assemble full island."
    )
    parser.add_argument(
        "--assemble",
        action="store_true",
        help=(
            "Build island base, import all available biome .glbs from "
            "assets/models/biomes/, export assets/models/tracks/sunport_city.glb, "
            "and merge tools/biomes/*.json into tools/biomes/grand_island_manifest.json."
        ),
    )
    return parser.parse_args(script_args)


def run_default_mode() -> None:
    build_island_base_scene()
    remove_cameras_and_lights()
    mesh_objs, total_tris = count_scene_geometry()
    export_glb(ISLAND_BASE_GLB)
    size_bytes = ISLAND_BASE_GLB.stat().st_size

    print("=" * 68)
    print("Grand Island Base Build Complete")
    print(f"  Output:    {rel_posix(ISLAND_BASE_GLB)}")
    print(f"  Objects:   {mesh_objs} meshes")
    print(f"  Triangles: {total_tris:,}")
    print(f"  File size: {size_bytes:,} bytes ({size_bytes / (1024 * 1024):.2f} MiB)")
    print("=" * 68)


def run_assemble_mode() -> None:
    build_island_base_scene()
    # Keep standalone island_base.glb fresh before importing districts
    remove_cameras_and_lights()
    export_glb(ISLAND_BASE_GLB)

    biome_glbs, missing_glbs = discover_biome_glbs()
    imported_glbs: list[Path] = []
    for glb_path in biome_glbs:
        print(f"Importing biome GLB: {rel_posix(glb_path)}")
        bpy.ops.import_scene.gltf(filepath=str(glb_path))
        imported_glbs.append(glb_path)

    removed_cams, removed_lights = remove_cameras_and_lights()
    mesh_objs, total_tris = count_scene_geometry()
    export_glb(UNIFIED_ISLAND_GLB)
    size_bytes = UNIFIED_ISLAND_GLB.stat().st_size

    manifest_paths = discover_biome_manifests()
    merged = merge_biome_manifests(
        manifest_paths,
        total_triangles=total_tris,
        total_mesh_objects=mesh_objs,
        glb_bytes=size_bytes,
        imported_glbs=imported_glbs,
    )

    print("=" * 68)
    print("Grand Island Assembly Complete")
    print(f"  Unified GLB:      {rel_posix(UNIFIED_ISLAND_GLB)}")
    print(f"  Base GLB:         {rel_posix(ISLAND_BASE_GLB)}")
    print(f"  Merged Manifest:  {rel_posix(MERGED_MANIFEST_JSON)}")
    print(f"  Imported Biomes:  {len(imported_glbs)} / {len(CANONICAL_BIOME_GLBS)}")
    for p in imported_glbs:
        print(f"    + {rel_posix(p)}")
    if missing_glbs:
        print("  Pending/Missing:")
        for m in missing_glbs:
            print(f"    - assets/models/biomes/{m}")
    print(f"  Cleaned Extras:   {removed_cams} cameras, {removed_lights} lights")
    print(f"  Mesh Objects:     {mesh_objs}")
    print(f"  Total Triangles:  {total_tris:,}")
    print(f"  Unified Size:     {size_bytes:,} bytes ({size_bytes / (1024 * 1024):.2f} MiB)")
    print("  Merged Anchors:")
    counts = merged.get("counts", {})
    for key, val in counts.items():
        print(f"    * {key}: {val}")
    print("=" * 68)


def main() -> None:
    args = parse_args()
    if args.assemble:
        run_assemble_mode()
    else:
        run_default_mode()


if __name__ == "__main__":
    main()
