#!/usr/bin/env python3
"""Extract comprehensive solid 3D colliders from Starstride's Mega Island and Air Ride GLBs.

Parses binary glTF 2.0 (.glb) meshes directly using Python's standard library, clips
steep architectural/natural wall triangles to the drivable collision height slab so
archways, gateways, tunnels, Starlight Spire, and gantry cranes automatically split
into passable Left & Right solid pillars, partitions hollow open-interior structures
(domes, garages, mazes, calderas, tunnels) while keeping closed buildings/hills/peaks
as single solid volumes, and enforces strict clearance around every spawn, checkpoint,
boost pad, ramp, grind rail, item spawn, garage bay, warp hub, showroom pedestal, and
drivable road/track ribbon.

Usage:
    PYTHONDONTWRITEBYTECODE=1 python3 tools/extract_solid_colliders.py
    PYTHONDONTWRITEBYTECODE=1 python3 tools/extract_solid_colliders.py --audit-image path/to/audit.png
"""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
import json
import math
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mega_island"))

from mega_field import GARAGE_ANCHORS, coast_radius, terrain_height  # noqa: E402

MEGA_MODELS_DIR = ROOT / "assets" / "models" / "mega"
TRACK_MODELS_DIR = ROOT / "assets" / "models" / "tracks"
DATA_DIR = ROOT / "assets" / "data"
OUTPUT_JSON = DATA_DIR / "mega_obstacles.json"
TRACKS_JSON = DATA_DIR / "tracks.json"
CONNECTORS_JSON = ROOT / "tools" / "mega_island" / "connectors.json"

MEGA_REGION_GLBS = [
    ("city", MEGA_MODELS_DIR / "city.glb"),
    ("forest", MEGA_MODELS_DIR / "forest.glb"),
    ("volcano", MEGA_MODELS_DIR / "volcano.glb"),
    ("western", MEGA_MODELS_DIR / "western.glb"),
    ("harbor", MEGA_MODELS_DIR / "harbor.glb"),
    ("glacier", MEGA_MODELS_DIR / "glacier.glb"),
    ("meadows", MEGA_MODELS_DIR / "meadows.glb"),
    ("cavern", MEGA_MODELS_DIR / "cavern.glb"),
    ("sky_citadel", MEGA_MODELS_DIR / "sky_citadel.glb"),
    ("connectors", MEGA_MODELS_DIR / "connectors.glb"),
]

AIR_RIDE_GLBS = [
    ("sky_meadow", TRACK_MODELS_DIR / "sky_meadow.glb"),
    ("ember_caldera", TRACK_MODELS_DIR / "ember_caldera.glb"),
    ("glacier_drift", TRACK_MODELS_DIR / "glacier_drift.glb"),
    ("nebula_rails", TRACK_MODELS_DIR / "nebula_rails.glb"),
]

# Free Run biome warp hubs (mirroring src/game/free_run.rs BIOME_WARP_HUBS).
FREE_RUN_WARP_HUBS = [
    ("city_showroom", 0.0, 128.0, False, False),
    ("forest_world_tree", -405.0, -320.0, False, False),
    ("volcano_rim", 393.11, -331.24, False, False),
    ("western_canyon", -415.0, 305.0, False, False),
    ("harbor_marina", 390.0, 340.0, False, False),
    ("glacier_ski_jump", 10.0, -561.0, False, False),
    ("meadows_hub", -16.0, 495.0, False, False),
    ("cavern_hub", 0.0, -260.0, False, True),
    ("sky_citadel_hub", 0.0, -90.0, True, False),
]

SHOWROOM_CENTER = (0.0, 102.0)
SHOWROOM_RADIUS = 22.0
SKY_CITADEL_DECK_Y = 165.0
CAVERN_SUB_FLOOR_Y = -16.0

# Explicit allowlist for composite solid mesh nodes whose name includes a skip substring.
SOLID_NODE_ALLOWLIST = {
    "MegaCity_SkyscrapersAndSkyBridges",
    "MegaCity_GrandCentralTurntableGarage",
}

# Non-solid / drivable / decorative-ground substrings (case-insensitive).
SKIP_NODE_TOKENS = (
    "ground",
    "track",
    "road",
    "freeway",
    "ocean",
    "water",
    "river",
    "lake",
    "foam",
    "cloud",
    "boostpad",
    "ramp",
    "skijump",
    "skyjump",
    "runway",
    "bridge",
    "viaduct",
    "promenade",
    "rail",
    "checkpoint",
    "itemspawn",
    "patchspawn",
    "machine_spawn",
    "switch",
    "geyser",
    "updraft",
    "cannon",
    "destructible",
    "secretvaultwall",
    "door",
    "turntable",
    "showroom",
    "skyring",
    "skat",
    "icelake",
    "canal",
    "plaza",
    "umbrella",
    "corridorfloor",
    "mezzanine",
    "citadelplatform",
    "islet",
    "piers",
    "rotor",
    "windmillsails",
    "skyglassdome",
    "worldtree_canopy",
)

# Open-interior / hollow structures that MUST be partitioned into wall/pillar segments
# so their interiors, courtyards, drive-through bays, tunnels, and maze lanes remain open.
HOLLOW_INTERIOR_NODES = {
    "MegaCity_BotanicalColiseumDome",
    "MegaCity_GrandCentralTurntableGarage",
    "MegaForest_WorldTree_Trunk",
    "MegaForest_RootVault_Garage",
    "MegaForest_Ruins_Amphitheater",
    "MegaForest_Aqueduct",
    "MegaVolcano_CalderaCrown",
    "MegaVolcano_ForgeHangarGarage",
    "MegaVolcano_SecretMagmaCaveAlcove",
    "Western_Roundhouse_Garage",
    "Western_Gold_Mine_Tunnel",
    "Collider_MegaHarbor_DrydockGarage",
    "Collider_MegaHarbor_RedGantryCranes",
    "Garage_MegaGlacier_IceChalet",
    "MegaGlacier_IceCrystalTunnel",
    "MegaGlacier_SecretVaultChamber",
    "Collider_MegaMeadows_BarnHangar",
    "Collider_MegaMeadows_HedgerowMaze",
    "Collider_MegaCavern_CorridorVault",
    "Collider_MegaCavern_RotundaAndShaft",
    "Collider_MegaCavern_AmethystVault",
    "Collider_MegaCavern_SouthAndPortals",
    "Garage_Cavern_TurboBunker",
    "Garage_MegaSky_VaultHangar",
    "MegaSky_GoldenStarCathedral",
    "MegaSky_CurvedColonnades",
}

# Material physics profiles per region / track: (bounciness, wall_slide_grip).
REGION_MATERIAL = {
    "city": (0.38, 0.28),
    "forest": (0.24, 0.65),
    "volcano": (0.26, 0.58),
    "western": (0.26, 0.55),
    "harbor": (0.42, 0.35),
    "glacier": (0.32, 0.14),
    "meadows": (0.25, 0.58),
    "cavern": (0.36, 0.36),
    "sky_citadel": (0.36, 0.25),
    "connectors": (0.35, 0.32),
    "sky_meadow": (0.30, 0.45),
    "ember_caldera": (0.26, 0.58),
    "glacier_drift": (0.30, 0.14),
    "nebula_rails": (0.44, 0.30),
}

# Minor decorative scatter nodes get lower priority and a slightly larger footprint cutoff.
DECOR_SCATTER_NODES = {
    "Western_Saguaro_Cacti",
    "Decor_MegaHarbor_PalmTrees35",
    "Decor_MegaHarbor_GameplayProps",
    "Decor_MegaMeadows_PastureProps",
    "MegaSky_CherryBlossomGroves",
    "Collider_Landmark_Scenery",
}


# ---------------------------------------------------------------------------
# Pure-Python binary glTF 2.0 (.glb) loader with full node hierarchy matrices
# ---------------------------------------------------------------------------

def mat4_identity() -> list[float]:
    return [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def mat4_mul(a: list[float], b: list[float]) -> list[float]:
    """Multiply two column-major 4x4 matrices (glTF convention)."""
    out = [0.0] * 16
    for col in range(4):
        c4 = col * 4
        b0, b1, b2, b3 = b[c4], b[c4 + 1], b[c4 + 2], b[c4 + 3]
        out[c4] = a[0] * b0 + a[4] * b1 + a[8] * b2 + a[12] * b3
        out[c4 + 1] = a[1] * b0 + a[5] * b1 + a[9] * b2 + a[13] * b3
        out[c4 + 2] = a[2] * b0 + a[6] * b1 + a[10] * b2 + a[14] * b3
        out[c4 + 3] = a[3] * b0 + a[7] * b1 + a[11] * b2 + a[15] * b3
    return out


def node_local_matrix(node: dict) -> list[float]:
    if "matrix" in node:
        return [float(v) for v in node["matrix"]]
    tx, ty, tz = (float(v) for v in node.get("translation", (0.0, 0.0, 0.0)))
    qx, qy, qz, qw = (float(v) for v in node.get("rotation", (0.0, 0.0, 0.0, 1.0)))
    sx, sy, sz = (float(v) for v in node.get("scale", (1.0, 1.0, 1.0)))
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    return [
        (1.0 - 2.0 * (yy + zz)) * sx,
        (2.0 * (xy + wz)) * sx,
        (2.0 * (xz - wy)) * sx,
        0.0,
        (2.0 * (xy - wz)) * sy,
        (1.0 - 2.0 * (xx + zz)) * sy,
        (2.0 * (yz + wx)) * sy,
        0.0,
        (2.0 * (xz + wy)) * sz,
        (2.0 * (yz - wx)) * sz,
        (1.0 - 2.0 * (xx + yy)) * sz,
        0.0,
        tx,
        ty,
        tz,
        1.0,
    ]


def transform_point(m: list[float], p: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = p
    return (
        m[0] * x + m[4] * y + m[8] * z + m[12],
        m[1] * x + m[5] * y + m[9] * z + m[13],
        m[2] * x + m[6] * y + m[10] * z + m[14],
    )


def parse_glb(path: Path) -> list[tuple[str, list[tuple[tuple[float, float, float], ...]]]]:
    """Parse a binary .glb and return [(node_name, [(v0, v1, v2), ...]), ...] in world space."""
    raw = path.read_bytes()
    if len(raw) < 20:
        raise ValueError(f"{path}: truncated GLB header")
    magic, version, _total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2:
        raise ValueError(f"{path}: unsupported GLB header ({magic!r}, v{version})")

    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise ValueError(f"{path}: first GLB chunk is not JSON")
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))

    bin_offset = 20 + json_len
    bin_buf = b""
    if bin_offset + 8 <= len(raw):
        bin_len, bin_type = struct.unpack_from("<II", raw, bin_offset)
        if bin_type == 0x004E4942:
            bin_buf = raw[bin_offset + 8 : bin_offset + 8 + bin_len]

    fmt_map = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
    comp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    accessor_cache: dict[int, list] = {}

    def read_accessor(acc_idx: int) -> list:
        if acc_idx in accessor_cache:
            return accessor_cache[acc_idx]
        acc = gltf["accessors"][acc_idx]
        bv = gltf["bufferViews"][acc["bufferView"]]
        offset = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        fmt = fmt_map[acc["componentType"]]
        ncomp = comp_map[acc["type"]]
        elem_size = struct.calcsize(fmt) * ncomp
        stride = bv.get("byteStride", elem_size)
        count = acc["count"]
        if stride == elem_size:
            unpacked = struct.unpack_from(f"<{count * ncomp}{fmt}", bin_buf, offset)
            if ncomp == 1:
                result = list(unpacked)
            else:
                result = [
                    unpacked[i : i + ncomp]
                    for i in range(0, count * ncomp, ncomp)
                ]
        else:
            pack_fmt = f"<{ncomp}{fmt}"
            if ncomp == 1:
                result = [
                    struct.unpack_from(pack_fmt, bin_buf, offset + i * stride)[0]
                    for i in range(count)
                ]
            else:
                result = [
                    struct.unpack_from(pack_fmt, bin_buf, offset + i * stride)
                    for i in range(count)
                ]
        accessor_cache[acc_idx] = result
        return result

    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])
    scenes = gltf.get("scenes", [])
    scene_idx = gltf.get("scene", 0)
    if scenes and 0 <= scene_idx < len(scenes):
        root_indices = scenes[scene_idx].get("nodes", [])
    else:
        child_set = {c for n in nodes for c in n.get("children", [])}
        root_indices = [i for i in range(len(nodes)) if i not in child_set]

    results: list[tuple[str, list[tuple[tuple[float, float, float], ...]]]] = []
    ident = mat4_identity()

    def visit(node_idx: int, parent_m: list[float]) -> None:
        node = nodes[node_idx]
        world_m = mat4_mul(parent_m, node_local_matrix(node))
        is_identity = all(abs(world_m[i] - ident[i]) < 1e-6 for i in range(16))
        if "mesh" in node:
            mesh = meshes[node["mesh"]]
            name = node.get("name") or mesh.get("name") or f"node_{node_idx}"
            tris: list[tuple[tuple[float, float, float], ...]] = []
            for prim in mesh.get("primitives", []):
                if prim.get("mode", 4) != 4:
                    continue
                pos_idx = prim.get("attributes", {}).get("POSITION")
                if pos_idx is None:
                    continue
                raw_pos = read_accessor(pos_idx)
                if is_identity:
                    verts = [(float(p[0]), float(p[1]), float(p[2])) for p in raw_pos]
                else:
                    verts = [
                        transform_point(world_m, (float(p[0]), float(p[1]), float(p[2])))
                        for p in raw_pos
                    ]
                indices = read_accessor(prim["indices"]) if "indices" in prim else list(range(len(verts)))
                for i in range(0, len(indices) - 2, 3):
                    tris.append((verts[indices[i]], verts[indices[i + 1]], verts[indices[i + 2]]))
            if tris:
                results.append((name, tris))
        for child_idx in node.get("children", []):
            visit(child_idx, world_m)

    for r_idx in root_indices:
        visit(r_idx, ident)
    return results


# ---------------------------------------------------------------------------
# Node filtering, height-slab clipping & geometry helpers
# ---------------------------------------------------------------------------

def should_skip_mega_node(name: str) -> bool:
    if name in SOLID_NODE_ALLOWLIST:
        return False
    low = name.lower()
    return any(tok in low for tok in SKIP_NODE_TOKENS)


def should_keep_air_ride_node(name: str) -> bool:
    return name.startswith("Collider_Landmark_")


def is_air_ride_arch_node(name: str) -> bool:
    return any(tok in name for tok in ("Arch", "Gate"))


def tri_normal_y_abs(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> tuple[float, float]:
    """Return (|normal.y|, triangle_area)."""
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag < 1e-8:
        return 1.0, 0.0
    return abs(ny) / mag, 0.5 * mag


def clip_polygon_y_ge(poly: list[tuple[float, float, float]], y_min: float) -> list[tuple[float, float, float]]:
    if not poly:
        return []
    out: list[tuple[float, float, float]] = []
    prev = poly[-1]
    prev_in = prev[1] >= y_min
    for cur in poly:
        cur_in = cur[1] >= y_min
        if cur_in != prev_in:
            dy = cur[1] - prev[1]
            t = (y_min - prev[1]) / dy if abs(dy) > 1e-9 else 0.0
            out.append((
                prev[0] + (cur[0] - prev[0]) * t,
                y_min,
                prev[2] + (cur[2] - prev[2]) * t,
            ))
        if cur_in:
            out.append(cur)
        prev, prev_in = cur, cur_in
    return out


def clip_polygon_y_le(poly: list[tuple[float, float, float]], y_max: float) -> list[tuple[float, float, float]]:
    if not poly:
        return []
    out: list[tuple[float, float, float]] = []
    prev = poly[-1]
    prev_in = prev[1] <= y_max
    for cur in poly:
        cur_in = cur[1] <= y_max
        if cur_in != prev_in:
            dy = cur[1] - prev[1]
            t = (y_max - prev[1]) / dy if abs(dy) > 1e-9 else 0.0
            out.append((
                prev[0] + (cur[0] - prev[0]) * t,
                y_max,
                prev[2] + (cur[2] - prev[2]) * t,
            ))
        if cur_in:
            out.append(cur)
        prev, prev_in = cur, cur_in
    return out


def clip_tri_to_y_band(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
    y_lo: float,
    y_hi: float,
) -> list[tuple[float, float, float]]:
    """Sutherland-Hodgman clip a triangle to horizontal slab [y_lo, y_hi].

    Crucial for tall sloped arch legs, Starlight Spire struts, and dome ribs so a
    single 30 m diagonal triangle only contributes its ground-level cross-section!
    """
    poly = clip_polygon_y_ge([a, b, c], y_lo)
    poly = clip_polygon_y_le(poly, y_hi)
    return poly if len(poly) >= 3 else []


def band_for_region(
    region: str,
    x: float,
    z: float,
    tri_ymin: float,
    tri_ymax: float,
    air_ride_hill_base: bool = False,
) -> tuple[float, float, float] | None:
    """Return (ground_y, band_lo, band_hi) if triangle intersects region's collision slab."""
    if region == "sky_citadel":
        dist_citadel = math.hypot(x, z + 90.0)
        if dist_citadel <= 105.0:
            lo, hi = SKY_CITADEL_DECK_Y + 0.45, SKY_CITADEL_DECK_Y + 5.5
            if tri_ymax >= lo and tri_ymin <= hi:
                return SKY_CITADEL_DECK_Y, lo, hi
            return None
        for deck_y in (147.0, 155.0, 165.0):
            lo, hi = deck_y + 0.45, deck_y + 5.5
            if tri_ymax >= lo and tri_ymin <= hi:
                return deck_y, lo, hi
        return None

    if region == "cavern":
        if tri_ymax >= -15.5 and tri_ymin <= -10.0:
            return CAVERN_SUB_FLOOR_Y, -15.5, -10.0
        th = terrain_height(x, z)
        lo, hi = th + 0.45, th + 5.5
        if tri_ymax >= lo and tri_ymin <= hi:
            return th, lo, hi
        return None

    if region in ("sky_meadow", "ember_caldera", "glacier_drift", "nebula_rails"):
        # Sample off-track conical/domed hills and peaks down to y = 0.15 m so their
        # full visible base skirts are solid and racers bounce off the hillside surface.
        lo = 0.15 if air_ride_hill_base else 0.45
        hi = 5.5
        if tri_ymax >= lo and tri_ymin <= hi:
            return 0.0, lo, hi
        return None

    th = terrain_height(x, z)
    if region == "connectors":
        # Slice above the 1.45 m Showroom Plaza marble footing and 1.0 m bridge curbs so
        # Showroom arch legs, Biome Gateway legs, and Sky Pylon legs detach cleanly!
        lo, hi = th + 2.25, th + 6.5
    else:
        lo, hi = th + 0.45, th + 5.5
    if tri_ymax >= lo and tri_ymin <= hi:
        return th, lo, hi
    return None


# ---------------------------------------------------------------------------
# Spatial connected components & hollow-structure partitioning
# ---------------------------------------------------------------------------

def cluster_polygons_xz(
    polys: list[list[tuple[float, float, float]]],
    link_radius: float = 1.0,
) -> list[list[int]]:
    """Group slab-clipped polygons whose XZ AABBs are within link_radius."""
    n = len(polys)
    if n == 0:
        return []
    cell = max(link_radius, 0.5)
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    aabbs: list[tuple[float, float, float, float]] = []

    for idx, poly in enumerate(polys):
        xs = [p[0] for p in poly]
        zs = [p[2] for p in poly]
        min_x, max_x = min(xs), max(xs)
        min_z, max_z = min(zs), max(zs)
        aabbs.append((min_x, max_x, min_z, max_z))
        ix0 = math.floor((min_x - 0.5 * link_radius) / cell)
        ix1 = math.floor((max_x + 0.5 * link_radius) / cell)
        iz0 = math.floor((min_z - 0.5 * link_radius) / cell)
        iz1 = math.floor((max_z + 0.5 * link_radius) / cell)
        for ix in range(ix0, ix1 + 1):
            for iz in range(iz0, iz1 + 1):
                grid[(ix, iz)].append(idx)

    parent = list(range(n))

    def find(u: int) -> int:
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u

    def union(u: int, v: int) -> None:
        ru, rv = find(u), find(v)
        if ru != rv:
            if ru < rv:
                parent[rv] = ru
            else:
                parent[ru] = rv

    for bucket in grid.values():
        m = len(bucket)
        if m <= 1:
            continue
        if m <= 64:
            for i in range(m):
                u = bucket[i]
                ux0, ux1, uz0, uz1 = aabbs[u]
                for j in range(i + 1, m):
                    v = bucket[j]
                    vx0, vx1, vz0, vz1 = aabbs[v]
                    if (
                        ux0 - link_radius <= vx1
                        and vx0 - link_radius <= ux1
                        and uz0 - link_radius <= vz1
                        and vz0 - link_radius <= uz1
                    ):
                        union(u, v)
        else:
            first = bucket[0]
            for j in range(1, m):
                union(first, bucket[j])

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    return list(groups.values())


def partition_hollow_component(
    polys: list[list[tuple[float, float, float]]],
    indices: list[int],
    block_size: float = 5.5,
    max_patch_span: float = 16.0,
    max_blocks_per_patch: int = 4,
) -> list[list[int]]:
    """Partition an open-interior/hollow structure into tight solid wall patches."""
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in indices:
        poly = polys[i]
        cx = sum(p[0] for p in poly) / len(poly)
        cz = sum(p[2] for p in poly) / len(poly)
        buckets[(math.floor(cx / block_size), math.floor(cz / block_size))].append(i)

    visited: set[tuple[int, int]] = set()
    sub_clusters: list[list[int]] = []
    for key in sorted(buckets.keys()):
        if key in visited:
            continue
        patch_keys = [key]
        visited.add(key)
        patch_items = list(buckets[key])
        queue = deque([key])
        while queue and len(patch_keys) < max_blocks_per_patch:
            kx, kz = queue.popleft()
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nk = (kx + dx, kz + dz)
                if nk in visited or nk not in buckets:
                    continue
                cand_keys = patch_keys + [nk]
                c_xs = [k[0] for k in cand_keys]
                c_zs = [k[1] for k in cand_keys]
                span_x = (max(c_xs) - min(c_xs) + 1) * block_size
                span_z = (max(c_zs) - min(c_zs) + 1) * block_size
                grid_fill = len(cand_keys) / float((max(c_xs) - min(c_xs) + 1) * (max(c_zs) - min(c_zs) + 1))
                if max(span_x, span_z) <= max_patch_span and grid_fill >= 0.74:
                    visited.add(nk)
                    patch_keys.append(nk)
                    patch_items.extend(buckets[nk])
                    queue.append(nk)
        sub_clusters.append(patch_items)
    return sub_clusters


# ---------------------------------------------------------------------------
# Full vertical extent lookup (so skyscrapers/spires are solid all the way up)
# ---------------------------------------------------------------------------

class NodeHeightIndex:
    """Fast 2D grid index of all triangles in a node to find full vertical extent above a footprint."""

    def __init__(self, tris: list[tuple[tuple[float, float, float], ...]], cell: float = 4.0) -> None:
        self.cell = cell
        self.grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] = defaultdict(list)
        for a, b, c in tris:
            ymax = max(a[1], b[1], c[1])
            ymin = min(a[1], b[1], c[1])
            cx = (a[0] + b[0] + c[0]) / 3.0
            cz = (a[2] + b[2] + c[2]) / 3.0
            self.grid[(math.floor(cx / cell), math.floor(cz / cell))].append((cx, cz, ymin, ymax))

    def column_ymax(
        self,
        min_x: float,
        max_x: float,
        min_z: float,
        max_z: float,
        base_ymax: float,
        ground_y: float,
    ) -> float:
        """Trace upward continuously from base_ymax within the footprint."""
        ix0, ix1 = math.floor(min_x / self.cell), math.floor(max_x / self.cell)
        iz0, iz1 = math.floor(min_z / self.cell), math.floor(max_z / self.cell)
        intervals: list[tuple[float, float]] = []
        pad = 0.4
        for ix in range(ix0, ix1 + 1):
            for iz in range(iz0, iz1 + 1):
                for cx, cz, ymin, ymax in self.grid.get((ix, iz), ()):
                    if min_x - pad <= cx <= max_x + pad and min_z - pad <= cz <= max_z + pad:
                        if ymax >= ground_y:
                            intervals.append((ymin, ymax))
        if not intervals:
            return base_ymax
        intervals.sort(key=lambda iv: iv[0])
        reached = base_ymax
        for ymin, ymax in intervals:
            if ymin <= reached + 3.5 and ymax > reached:
                reached = ymax
        return reached


# ---------------------------------------------------------------------------
# Gameplay clearance guards (tracks.json, garages, warp hubs, showroom, roads)
# ---------------------------------------------------------------------------

def dist_point_to_segment_2d(px: float, pz: float, ax: float, az: float, bx: float, bz: float) -> float:
    dx, dz = bx - ax, bz - az
    l2 = dx * dx + dz * dz
    if l2 < 1e-9:
        return math.hypot(px - ax, pz - az)
    t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / l2))
    return math.hypot(px - (ax + t * dx), pz - (az + t * dz))


def obstacle_distance_to_point(obs: dict, px: float, py: float, pz: float) -> float:
    """Euclidean 3D distance from point (px, py, pz) to an obstacle volume (0 if inside)."""
    kind = obs["kind"]
    if kind == "box":
        lo, hi = obs["min"], obs["max"]
        dx = max(lo[0] - px, 0.0, px - hi[0])
        dy = max(lo[1] - py, 0.0, py - hi[1])
        dz = max(lo[2] - pz, 0.0, pz - hi[2])
        return math.sqrt(dx * dx + dy * dy + dz * dz)
    if kind == "cylinder":
        cx, cz = obs["center_xz"]
        dxz = max(math.hypot(px - cx, pz - cz) - obs["radius"], 0.0)
        dy = max(obs["y_min"] - py, 0.0, py - obs["y_max"])
        return math.hypot(dxz, dy)
    ax, az = obs["a_xz"]
    bx, bz = obs["b_xz"]
    dxz = max(dist_point_to_segment_2d(px, pz, ax, az, bx, bz) - obs["half_thickness"], 0.0)
    dy = max(obs["y_min"] - py, 0.0, py - obs["y_max"])
    return math.hypot(dxz, dy)


def obstacle_distance_to_aabb(
    obs: dict,
    bmin: tuple[float, float, float],
    bmax: tuple[float, float, float],
) -> float:
    """Exact 3D distance between an obstacle and an axis-aligned box (0 if overlapping)."""
    kind = obs["kind"]
    if kind == "box":
        lo, hi = obs["min"], obs["max"]
        dx = max(lo[0] - bmax[0], bmin[0] - hi[0], 0.0)
        dy = max(lo[1] - bmax[1], bmin[1] - hi[1], 0.0)
        dz = max(lo[2] - bmax[2], bmin[2] - hi[2], 0.0)
        return math.sqrt(dx * dx + dy * dy + dz * dz)
    if kind == "cylinder":
        cx, cz = obs["center_xz"]
        clx = max(bmin[0], min(cx, bmax[0]))
        clz = max(bmin[2], min(cz, bmax[2]))
        dxz = max(math.hypot(cx - clx, cz - clz) - obs["radius"], 0.0)
        dy = max(obs["y_min"] - bmax[1], bmin[1] - obs["y_max"], 0.0)
        return math.hypot(dxz, dy)
    ax, az = obs["a_xz"]
    bx, bz = obs["b_xz"]
    dy = max(obs["y_min"] - bmax[1], bmin[1] - obs["y_max"], 0.0)
    best_xz = 1e9
    steps = max(2, int(math.ceil(math.hypot(bx - ax, bz - az) / 0.5)))
    for s in range(steps + 1):
        t = s / steps
        sx = ax + (bx - ax) * t
        sz = az + (bz - az) * t
        clx = max(bmin[0], min(sx, bmax[0]))
        clz = max(bmin[2], min(sz, bmax[2]))
        best_xz = min(best_xz, math.hypot(sx - clx, sz - clz))
    dxz = max(best_xz - obs["half_thickness"], 0.0)
    return math.hypot(dxz, dy)


def build_air_ride_centerline(track: dict) -> list[tuple[float, float, float]]:
    """Mirror mega_obstacles.rs racing_line() polar centerline spline for Air Ride tracks."""
    anchors = []
    pts = [track["spawn"]]
    pts.extend(c["position"] for c in track.get("checkpoints", []))
    pts.extend(r["position"] for r in track.get("ramps", []))
    pts.extend(b["position"] for b in track.get("boost_pads", []))
    for x, _y, z in pts:
        anchors.append((math.atan2(z, x), math.hypot(x, z)))
    anchors.sort()
    dedup = []
    for a in anchors:
        if not dedup or abs(a[0] - dedup[-1][0]) > 1e-5 or abs(a[1] - dedup[-1][1]) > 1e-5:
            dedup.append(a)
    line: list[tuple[float, float, float]] = []
    n = len(dedup)
    for i in range(n):
        a, r = dedup[i]
        b, s = dedup[(i + 1) % n]
        if i == n - 1:
            b += math.tau
        steps = max(1, int(math.ceil((b - a) / 0.02)))
        for j in range(steps):
            t = j / steps
            ang = a + (b - a) * t
            rad = r + (s - r) * t
            line.append((rad * math.cos(ang), 1.5, rad * math.sin(ang)))
    return line


def extract_freeway_road_grid() -> tuple[
    dict[tuple[int, int], list[tuple[float, float, float]]],
    list[tuple[float, float, float, float, float, float]],
]:
    """Load drivable Mega Island road samples from mega_base.glb + bridge decks from connectors.json."""
    road_grid: dict[tuple[int, int], list[tuple[float, float, float]]] = defaultdict(list)
    base_glb = MEGA_MODELS_DIR / "mega_base.glb"
    if base_glb.is_file():
        for name, tris in parse_glb(base_glb):
            if name != "Collider_Track_MegaFreeway":
                continue
            for a, b, c in tris:
                pts = [
                    ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0),
                    ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5),
                    ((b[0] + c[0]) * 0.5, (b[1] + c[1]) * 0.5, (b[2] + c[2]) * 0.5),
                    ((c[0] + a[0]) * 0.5, (c[1] + a[1]) * 0.5, (c[2] + a[2]) * 0.5),
                ]
                for px, py, pz in pts:
                    road_grid[(math.floor(px / 4.0), math.floor(pz / 4.0))].append((px, py, pz))

    bridge_segments: list[tuple[float, float, float, float, float, float]] = []
    if CONNECTORS_JSON.is_file():
        conn_data = json.loads(CONNECTORS_JSON.read_text(encoding="utf-8"))
        for br in conn_data.get("connector_bridges", []):
            half_w = float(br.get("width", 14.4)) * 0.5
            secs = br.get("deck_sections", [])
            for s0, s1 in zip(secs, secs[1:]):
                c0, c1 = s0["center"], s1["center"]
                y_mid = 0.5 * (c0[1] + c1[1])
                bridge_segments.append((c0[0], c0[2], c1[0], c1[2], half_w, y_mid))
                steps = max(2, int(math.ceil(math.hypot(c1[0] - c0[0], c1[2] - c0[2]) / 3.0)))
                for k in range(steps + 1):
                    t = k / steps
                    px = c0[0] + (c1[0] - c0[0]) * t
                    py = c0[1] + (c1[1] - c0[1]) * t
                    pz = c0[2] + (c1[2] - c0[2]) * t
                    road_grid[(math.floor(px / 4.0), math.floor(pz / 4.0))].append((px, py, pz))
    return road_grid, bridge_segments


class ClearanceGuard:
    """Strict spatial clearance guard against all gameplay features for a track."""

    def __init__(
        self,
        track_id: str,
        tracks_data: list[dict],
        road_grid: dict[tuple[int, int], list[tuple[float, float, float]]] | None = None,
        bridge_segments: list[tuple[float, float, float, float, float, float]] | None = None,
    ) -> None:
        self.track_id = track_id
        self.is_mega = track_id == "sunport_city"
        self.points: list[tuple[str, float, float, float, float]] = []
        self.boxes: list[tuple[str, tuple[float, float, float], tuple[float, float, float], float]] = []
        self.road_grid = road_grid or {}
        self.bridge_segments = bridge_segments or []
        self.arena_radius = 800.0
        self.air_ride_centerline: list[tuple[float, float, float]] = []

        matching_ids = {"sunport_city", "sunport_free_run"} if self.is_mega else {track_id}
        seen_features: set[tuple] = set()

        for tr in tracks_data:
            if tr["id"] not in matching_ids:
                continue
            self.arena_radius = float(tr.get("arena_radius", 800.0))

            sx, sy, sz = (float(v) for v in tr["spawn"])
            self._add_point("spawn", sx, sy, sz, 5.5 if self.is_mega else 7.5, seen_features)

            for i, cp in enumerate(tr.get("checkpoints", [])):
                cx, cy, cz = (float(v) for v in cp["position"])
                self._add_point(
                    f"checkpoint[{i}]",
                    cx,
                    cy,
                    cz,
                    3.8 if self.is_mega else 7.5,
                    seen_features,
                )

            for group in ("boost_pads", "ramps"):
                for i, row in enumerate(tr.get(group, [])):
                    px, py, pz = (float(v) for v in row["position"])
                    hx, hy, hz = (float(v) * 0.5 for v in row["size"])
                    margin = 3.6 if self.is_mega else 4.0
                    key = (group, round(px, 2), round(py, 2), round(pz, 2))
                    if key not in seen_features:
                        seen_features.add(key)
                        self.boxes.append(
                            (
                                f"{group}[{i}]",
                                (px - hx, py - hy, pz - hz),
                                (px + hx, py + hy, pz + hz),
                                margin,
                            )
                        )

            for rail in tr.get("rails", []):
                pts = rail.get("points", [])
                for a, b in zip(pts, pts[1:]):
                    ax, ay, az = (float(v) for v in a)
                    bx, by, bz = (float(v) for v in b)
                    dist = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)
                    steps = max(1, int(math.ceil(dist / 1.5)))
                    for s in range(steps + 1):
                        t = s / steps
                        rx = ax + (bx - ax) * t
                        ry = ay + (by - ay) * t
                        rz = az + (bz - az) * t
                        self._add_point(
                            f"rail:{rail['id']}",
                            rx,
                            ry,
                            rz,
                            3.6 if self.is_mega else 4.0,
                            seen_features,
                        )

            for i, sp in enumerate(tr.get("item_spawns", [])):
                ix, iy, iz = (float(v) for v in sp["position"])
                self._add_point(f"item_spawn[{i}]", ix, iy, iz, 2.8, seen_features)

            if not self.is_mega:
                self.air_ride_centerline = build_air_ride_centerline(tr)

        if self.is_mega:
            # 1. All 9 GARAGE_ANCHORS open interior bays & front entrances.
            for gid, (gx, gz, biome) in GARAGE_ANCHORS.items():
                gy = SKY_CITADEL_DECK_Y + 2.0 if biome == "sky_citadel" else terrain_height(gx, gz) + 2.0
                self._add_point(f"garage:{gid}", gx, gy, gz, 13.5, seen_features)

            # Extra open entrance bay & turntable deck guards for Grand Central 4-story garage.
            # Entrance opening at (97.6, 82) is 13.5 m wide (half-width 6.75 m); 8.8 m keeps
            # the doorway & approach 100% open while admitting the flanking structural columns
            # at (102.09, 72.51) and (102.09, 91.49).
            self._add_point("city_garage_entry_bay", 97.6, 6.5, 82.0, 8.8, seen_features)
            self._add_point("city_garage_repair_bay", 115.5, 4.3, 91.5, 8.5, seen_features)
            for deck_y in (4.5, 14.5, 24.5, 34.5):
                self._add_point(f"city_garage_turntable_{int(deck_y)}", 125.0, deck_y, 82.0, 10.5, seen_features)

            # 2. All 9 Free Run biome warp hubs.
            for label, wx, wz, is_sky, is_cavern in FREE_RUN_WARP_HUBS:
                if is_sky:
                    wy = SKY_CITADEL_DECK_Y + 2.5
                elif is_cavern:
                    wy = terrain_height(wx, wz) + 2.5
                    self._add_point(f"warp_sub:{label}", wx, CAVERN_SUB_FLOOR_Y + 2.5, wz, 8.0, seen_features)
                else:
                    wy = terrain_height(wx, wz) + 2.5
                self._add_point(f"warp:{label}", wx, wy, wz, 8.0, seen_features)

            # 3. Showroom Plaza 8 display pedestals from connectors.json.
            if CONNECTORS_JSON.is_file():
                conn_data = json.loads(CONNECTORS_JSON.read_text(encoding="utf-8"))
                for pad in conn_data.get("display_pedestals", []):
                    px, py, pz = (float(v) for v in pad["position"])
                    self._add_point(
                        f"showroom:{pad['id']}",
                        px,
                        py,
                        pz,
                        float(pad.get("radius", 2.4)) + 3.6,
                        seen_features,
                    )

        # Spatial hash for fast point/box queries (16m grid).
        self.pt_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for idx, (_lbl, x, _y, z, r) in enumerate(self.points):
            span = int(math.ceil(r / 16.0)) + 1
            gx, gz = math.floor(x / 16.0), math.floor(z / 16.0)
            for ix in range(gx - span, gx + span + 1):
                for iz in range(gz - span, gz + span + 1):
                    self.pt_grid[(ix, iz)].append(idx)

        self.box_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for idx, (_lbl, lo, hi, margin) in enumerate(self.boxes):
            ix0 = math.floor((lo[0] - margin) / 16.0)
            ix1 = math.floor((hi[0] + margin) / 16.0)
            iz0 = math.floor((lo[2] - margin) / 16.0)
            iz1 = math.floor((hi[2] + margin) / 16.0)
            for ix in range(ix0, ix1 + 1):
                for iz in range(iz0, iz1 + 1):
                    self.box_grid[(ix, iz)].append(idx)

    def _add_point(
        self,
        label: str,
        x: float,
        y: float,
        z: float,
        radius: float,
        seen: set[tuple],
    ) -> None:
        key = ("pt", round(x, 2), round(y, 2), round(z, 2), round(radius, 2))
        if key not in seen:
            seen.add(key)
            self.points.append((label, x, y, z, radius))

    def _obs_xz_bounds(self, obs: dict) -> tuple[float, float, float, float, float, float]:
        if obs["kind"] == "box":
            lo, hi = obs["min"], obs["max"]
            return lo[0], hi[0], lo[2], hi[2], lo[1], hi[1]
        if obs["kind"] == "cylinder":
            cx, cz = obs["center_xz"]
            r = obs["radius"]
            return cx - r, cx + r, cz - r, cz + r, obs["y_min"], obs["y_max"]
        ax, az = obs["a_xz"]
        bx, bz = obs["b_xz"]
        ht = obs["half_thickness"]
        return min(ax, bx) - ht, max(ax, bx) + ht, min(az, bz) - ht, max(az, bz) + ht, obs["y_min"], obs["y_max"]

    def check_violation(
        self,
        obs: dict,
        is_showroom_arch_leg: bool = False,
        is_air_ride_arch_leg: bool = False,
        allow_plaza_center_landmark: bool = False,
        is_boulevard_lamp: bool = False,
        is_garage_column: bool = False,
    ) -> str | None:
        """Return violation reason string if `obs` encroaches on any protected feature, else None."""
        min_x, max_x, min_z, max_z, y_min, y_max = self._obs_xz_bounds(obs)
        cx, cz = 0.5 * (min_x + max_x), 0.5 * (min_z + max_z)

        # Air Ride arena radius & racing ribbon guard
        if not self.is_mega:
            if math.hypot(cx, cz) >= self.arena_radius - 1.0:
                return "outside_arena_radius"
            # Track gateway arch legs flank the road edge (~8.0-8.5 m inner clearance,
            # leaving a 16+ m clear drive-through); all off-track hills/spires/pillars
            # stay >= 10.0 m from the racing centerline!
            ribbon_req = 7.4 if is_air_ride_arch_leg else 10.0
            for px, py, pz in self.air_ride_centerline:
                if obstacle_distance_to_point(obs, px, py, pz) < ribbon_req:
                    return "air_ride_racing_ribbon"

        # Showroom Plaza interior guard (r < 22 m at (0, 102) except outer arch legs and narrow boulevard lamps)
        if self.is_mega and not (is_showroom_arch_leg or is_boulevard_lamp) and y_min < 25.0:
            clx = max(min_x, min(SHOWROOM_CENTER[0], max_x))
            clz = max(min_z, min(SHOWROOM_CENTER[1], max_z))
            if math.hypot(clx - SHOWROOM_CENTER[0], clz - SHOWROOM_CENTER[1]) < SHOWROOM_RADIUS:
                return "showroom_plaza_interior"

        # Protected points (spawns, checkpoints, rails, item spawns, garages, warp hubs, showroom pads)
        ix0, ix1 = math.floor(min_x / 16.0), math.floor(max_x / 16.0)
        iz0, iz1 = math.floor(min_z / 16.0), math.floor(max_z / 16.0)
        checked_pts: set[int] = set()
        for ix in range(ix0, ix1 + 1):
            for iz in range(iz0, iz1 + 1):
                for pidx in self.pt_grid.get((ix, iz), ()):
                    if pidx in checked_pts:
                        continue
                    checked_pts.add(pidx)
                    label, px, py, pz, req = self.points[pidx]
                    if allow_plaza_center_landmark and label == "checkpoint[0]":
                        continue
                    req_eff = req
                    if is_boulevard_lamp and label.startswith("showroom:"):
                        # Pedestals have radius 2.4 m; 4.5 m surface distance to center guarantees
                        # >= 2.55 m clearance from pedestal edge to lamp center (~0.45 m radius).
                        req_eff = max(req - 1.5, 4.5)
                    if obstacle_distance_to_point(obs, px, py, pz) < req_eff:
                        return label

        # Protected boxes (boost pads, ramps)
        checked_boxes: set[int] = set()
        for ix in range(ix0, ix1 + 1):
            for iz in range(iz0, iz1 + 1):
                for bidx in self.box_grid.get((ix, iz), ()):
                    if bidx in checked_boxes:
                        continue
                    checked_boxes.add(bidx)
                    label, bmin, bmax, margin = self.boxes[bidx]
                    if is_garage_column and bmin[1] >= 33.5 and y_max <= bmin[1] - 0.5:
                        # Rooftop Deck 3 ramps sit above the solid Deck 3 concrete ceiling slab
                        # (y = 33.10..34.05); structural columns underneath never intrude on them.
                        continue
                    if obstacle_distance_to_aabb(obs, bmin, bmax) < margin:
                        return label

        # Mega Island freeway / road & connector bridge deck guard
        if self.is_mega and y_min < 130.0:
            for ax, az, bx, bz, half_w, y_mid in self.bridge_segments:
                if y_max < y_mid - 0.5 or y_min > y_mid + 6.0:
                    continue
                if dist_point_to_segment_2d(cx, cz, ax, az, bx, bz) < half_w + 0.8:
                    return "connector_bridge_deck"

            # Reject obstacles that actually sit ON drivable MegaFreeway road lanes,
            # while allowing adjacent city skyscrapers & arch pillars flanking the curb.
            rx0, rx1 = math.floor((min_x - 0.5) / 4.0), math.floor((max_x + 0.5) / 4.0)
            rz0, rz1 = math.floor((min_z - 0.5) / 4.0), math.floor((max_z + 0.5) / 4.0)
            road_hits = 0
            for rx in range(rx0, rx1 + 1):
                for rz in range(rz0, rz1 + 1):
                    for px, py, pz in self.road_grid.get((rx, rz), ()):
                        if obstacle_distance_to_point(obs, px, py + 1.2, pz) < 0.35:
                            road_hits += 1
                            if road_hits >= 4:
                                return "mega_freeway_road"
        return None

    def trim_box_off_road(
        self,
        min_x: float,
        max_x: float,
        min_z: float,
        max_z: float,
        y_min: float,
        y_max: float,
    ) -> tuple[float, float, float, float] | None:
        """Trim the side(s) of a building AABB that graze MegaFreeway pavement so the
        building remains solid while leaving the drivable road lane 100% open."""
        if not self.is_mega:
            return None
        lo_x, hi_x, lo_z, hi_z = min_x, max_x, min_z, max_z
        for _ in range(8):
            rx0, rx1 = math.floor((lo_x - 0.5) / 4.0), math.floor((hi_x + 0.5) / 4.0)
            rz0, rz1 = math.floor((lo_z - 0.5) / 4.0), math.floor((hi_z + 0.5) / 4.0)
            hits: list[tuple[float, float]] = []
            for rx in range(rx0, rx1 + 1):
                for rz in range(rz0, rz1 + 1):
                    for px, py, pz in self.road_grid.get((rx, rz), ()):
                        if y_min <= py + 1.2 <= y_max:
                            dx = max(lo_x - px, 0.0, px - hi_x)
                            dz = max(lo_z - pz, 0.0, pz - hi_z)
                            if math.hypot(dx, dz) < 0.35:
                                hits.append((px, pz))
            if len(hits) < 4:
                if hi_x - lo_x >= 4.0 and hi_z - lo_z >= 4.0:
                    return lo_x, hi_x, lo_z, hi_z
                return None
            # Find average offset of hitting road points relative to box center and trim that face.
            cx, cz = 0.5 * (lo_x + hi_x), 0.5 * (lo_z + hi_z)
            avg_dx = sum(px - cx for px, _ in hits) / len(hits)
            avg_dz = sum(pz - cz for _, pz in hits) / len(hits)
            step = 2.0
            if abs(avg_dx) >= abs(avg_dz):
                if avg_dx > 0:
                    hi_x -= step
                else:
                    lo_x += step
            else:
                if avg_dz > 0:
                    hi_z -= step
                else:
                    lo_z += step
            if hi_x - lo_x < 4.0 or hi_z - lo_z < 4.0:
                return None
        return None

    def max_safe_ymax_for_high_features(self, obs: dict, ground_y: float) -> float | None:
        """If `obs` only conflicts with elevated rooftop rails/item_spawns (y > ground + 12 m),
        return a capped y_max that keeps the lower building solid while clearing the rooftop feature."""
        if not self.is_mega:
            return None
        min_x, max_x, min_z, max_z, _y_min, y_max = self._obs_xz_bounds(obs)
        if y_max <= ground_y + 14.0:
            return None
        ix0, ix1 = math.floor(min_x / 16.0), math.floor(max_x / 16.0)
        iz0, iz1 = math.floor(min_z / 16.0), math.floor(max_z / 16.0)
        capped = y_max
        checked: set[int] = set()
        for ix in range(ix0, ix1 + 1):
            for iz in range(iz0, iz1 + 1):
                for pidx in self.pt_grid.get((ix, iz), ()):
                    if pidx in checked:
                        continue
                    checked.add(pidx)
                    label, px, py, pz, req = self.points[pidx]
                    if not (label.startswith("rail:") or label.startswith("item_spawn")):
                        continue
                    if py <= ground_y + 12.0:
                        continue
                    if obstacle_distance_to_point(obs, px, py, pz) < req:
                        capped = min(capped, py - req - 0.25)
        if capped < y_max and capped >= ground_y + 8.0:
            return capped
        return None


# ---------------------------------------------------------------------------
# Candidate extraction & shape fitting
# ---------------------------------------------------------------------------

def sanitize_slug(text: str) -> str:
    out = []
    for ch in text.lower():
        if ch.isalnum():
            out.append(ch)
        elif not out or out[-1] != "_":
            out.append("_")
    slug = "".join(out).strip("_")
    for prefix in (
        "collider_landmark_",
        "collider_mega",
        "collider_",
        "mega",
        "decor_mega",
        "props_mega",
        "garage_mega",
        "garage_",
    ):
        if slug.startswith(prefix) and len(slug) > len(prefix) + 2:
            slug = slug[len(prefix) :]
    # Strip duplicated region name prefix if present (e.g. city_city_ -> city_)
    for region_word in ("city_", "forest_", "volcano_", "western_", "harbor_", "glacier_", "meadows_", "cavern_", "sky_"):
        if slug.startswith(region_word) and len(slug) > len(region_word) + 2:
            slug = slug[len(region_word) :]
    return slug[:30].strip("_") or "solid"


def build_obstacle_from_bounds(
    obs_id: str,
    min_x: float,
    max_x: float,
    min_z: float,
    max_z: float,
    y_min: float,
    y_max: float,
    bounciness: float,
    wall_slide_grip: float,
    force_cylinder: bool = False,
) -> dict:
    wx = max_x - min_x
    wz = max_z - min_z
    aspect = max(wx, wz) / max(min(wx, wz), 0.05)
    if force_cylinder or (aspect < 1.35 and max(wx, wz) <= 26.0):
        cx = 0.5 * (min_x + max_x)
        cz = 0.5 * (min_z + max_z)
        radius = max(0.30, 0.25 * (wx + wz))
        return {
            "id": obs_id,
            "kind": "cylinder",
            "center_xz": [round(cx, 2), round(cz, 2)],
            "radius": round(radius, 2),
            "y_min": round(y_min, 2),
            "y_max": round(y_max, 2),
            "bounciness": round(bounciness, 2),
            "wall_slide_grip": round(wall_slide_grip, 2),
        }
    return {
        "id": obs_id,
        "kind": "box",
        "min": [round(min_x, 2), round(y_min, 2), round(min_z, 2)],
        "max": [round(max_x, 2), round(y_max, 2), round(max_z, 2)],
        "bounciness": round(bounciness, 2),
        "wall_slide_grip": round(wall_slide_grip, 2),
    }


def try_fit_with_clearance(
    obs_id: str,
    min_x: float,
    max_x: float,
    min_z: float,
    max_z: float,
    y_min: float,
    y_max: float,
    ground_y: float,
    bounciness: float,
    wall_slide_grip: float,
    guard: ClearanceGuard,
    is_showroom_arch_leg: bool = False,
    is_air_ride_arch_leg: bool = False,
    allow_plaza_center_landmark: bool = False,
    is_boulevard_lamp: bool = False,
    is_garage_column: bool = False,
    force_cylinder: bool = False,
    min_width: float = 0.60,
) -> tuple[dict | None, str | None]:
    """Try original bounds, rooftop-rail y_max capping, and gentle XZ trim if a corner grazes clearance."""
    cx = 0.5 * (min_x + max_x)
    cz = 0.5 * (min_z + max_z)
    hx = 0.5 * (max_x - min_x)
    hz = 0.5 * (max_z - min_z)
    last_reason = None
    scales = (1.0, 0.92, 0.84, 0.72) if is_showroom_arch_leg else (1.0, 0.92, 0.85)
    for scale in scales:
        shx, shz = hx * scale, hz * scale
        if 2.0 * max(shx, shz) < min_width:
            break
        cand = build_obstacle_from_bounds(
            obs_id,
            cx - shx,
            cx + shx,
            cz - shz,
            cz + shz,
            y_min,
            y_max,
            bounciness,
            wall_slide_grip,
            force_cylinder=force_cylinder,
        )
        reason = guard.check_violation(
            cand,
            is_showroom_arch_leg=is_showroom_arch_leg,
            is_air_ride_arch_leg=is_air_ride_arch_leg,
            allow_plaza_center_landmark=allow_plaza_center_landmark,
            is_boulevard_lamp=is_boulevard_lamp,
            is_garage_column=is_garage_column,
        )
        if reason is None:
            return cand, None
        # If conflict is purely with an elevated rooftop rail or rooftop item_spawn,
        # cap y_max below that elevated feature so the ground-level building stays 100% solid!
        if reason.startswith("rail:") or reason.startswith("item_spawn"):
            capped_ymax = guard.max_safe_ymax_for_high_features(cand, ground_y)
            if capped_ymax is not None:
                cand_capped = build_obstacle_from_bounds(
                    obs_id,
                    cx - shx,
                    cx + shx,
                    cz - shz,
                    cz + shz,
                    y_min,
                    capped_ymax,
                    bounciness,
                    wall_slide_grip,
                    force_cylinder=force_cylinder,
                )
                reason2 = guard.check_violation(
                    cand_capped,
                    is_showroom_arch_leg=is_showroom_arch_leg,
                    is_air_ride_arch_leg=is_air_ride_arch_leg,
                    allow_plaza_center_landmark=allow_plaza_center_landmark,
                    is_boulevard_lamp=is_boulevard_lamp,
                    is_garage_column=is_garage_column,
                )
                if reason2 is None:
                    return cand_capped, None
                reason = reason2
        if reason == "mega_freeway_road" and min(2.0 * shx, 2.0 * shz) >= 12.0:
            trimmed = guard.trim_box_off_road(cx - shx, cx + shx, cz - shz, cz + shz, y_min, y_max)
            if trimmed is not None:
                t_x0, t_x1, t_z0, t_z1 = trimmed
                cand_trim = build_obstacle_from_bounds(
                    obs_id,
                    t_x0,
                    t_x1,
                    t_z0,
                    t_z1,
                    y_min,
                    y_max,
                    bounciness,
                    wall_slide_grip,
                    force_cylinder=False,
                )
                r_trim = guard.check_violation(
                    cand_trim,
                    is_showroom_arch_leg=is_showroom_arch_leg,
                    is_air_ride_arch_leg=is_air_ride_arch_leg,
                    allow_plaza_center_landmark=allow_plaza_center_landmark,
                    is_boulevard_lamp=is_boulevard_lamp,
                    is_garage_column=is_garage_column,
                )
                if r_trim is None:
                    return cand_trim, None
                if r_trim.startswith("rail:") or r_trim.startswith("item_spawn"):
                    capped_ymax = guard.max_safe_ymax_for_high_features(cand_trim, ground_y)
                    if capped_ymax is not None:
                        cand_trim2 = build_obstacle_from_bounds(
                            obs_id,
                            t_x0,
                            t_x1,
                            t_z0,
                            t_z1,
                            y_min,
                            capped_ymax,
                            bounciness,
                            wall_slide_grip,
                            force_cylinder=False,
                        )
                        if (
                            guard.check_violation(
                                cand_trim2,
                                is_showroom_arch_leg=is_showroom_arch_leg,
                                is_air_ride_arch_leg=is_air_ride_arch_leg,
                                allow_plaza_center_landmark=allow_plaza_center_landmark,
                                is_boulevard_lamp=is_boulevard_lamp,
                                is_garage_column=is_garage_column,
                            )
                            is None
                        ):
                            return cand_trim2, None
        last_reason = reason
    return None, last_reason


def extract_spire_upper_shaft(
    tris: list[tuple[tuple[float, float, float], ...]],
    base_ymax: float,
    bounciness: float,
    wall_slide_grip: float,
    guard: ClearanceGuard,
) -> list[tuple[float, dict]]:
    """Extract stacked tapered shaft cylinders for Starlight Spire above its base tier.

    Samples steep triangles strictly between observation deck overhangs, separates the
    central structural shaft from orbiting decorative halo rings via XZ clustering, and
    fits tight concentric cylinders up to the Spire's full 145.5 m crown while clearing
    every observation-deck item spawn and rail.
    """
    spire_top_y = max(v[1] for tri in tris for v in tri)
    if spire_top_y <= base_ymax + 5.0:
        return []

    bands = [
        ("mid", base_ymax, 80.0),
        ("upper", 80.0, 116.0),
        ("crown", 116.0, spire_top_y),
    ]
    out: list[tuple[float, dict]] = []
    for tag, b_lo, b_hi in bands:
        if b_hi <= b_lo + 1.0:
            continue
        sample_lo = b_lo + 5.0 if (b_hi - b_lo) > 10.0 else b_lo + 1.0
        sample_hi = b_hi - 3.0 if (b_hi - b_lo) > 10.0 else b_hi - 0.5
        polys: list[list[tuple[float, float, float]]] = []
        for a, b, c in tris:
            ny_abs, area = tri_normal_y_abs(a, b, c)
            if ny_abs >= 0.72 or area < 1e-4:
                continue
            clipped = clip_tri_to_y_band(a, b, c, sample_lo, sample_hi)
            if clipped:
                polys.append(clipped)
        if not polys:
            continue

        comps = cluster_polygons_xz(polys, link_radius=0.8)
        best_comp = None
        best_min_r = 1e9
        for comp in comps:
            min_r = min(math.hypot(p[0], p[2]) for i in comp for p in polys[i])
            if min_r < best_min_r:
                best_min_r = min_r
                best_comp = comp
        if best_comp is None or best_min_r > 8.0:
            continue

        rs = sorted(math.hypot(p[0], p[2]) for i in best_comp for p in polys[i])
        r_shaft = max(0.8, rs[len(rs) // 2])
        obs_id = f"city_starlightspire_{tag}_01"
        obs, _reason = try_fit_with_clearance(
            obs_id,
            -r_shaft,
            r_shaft,
            -r_shaft,
            r_shaft,
            b_lo,
            b_hi,
            b_lo,
            bounciness,
            wall_slide_grip,
            guard,
            allow_plaza_center_landmark=True,
            force_cylinder=True,
            min_width=0.60,
        )
        if obs is not None:
            out.append((600_000.0, obs))
    return out


def extract_grand_central_garage_columns(
    tris: list[tuple[tuple[float, float, float], ...]],
    bounciness: float,
    wall_slide_grip: float,
    guard: ClearanceGuard,
) -> tuple[list[tuple[float, dict]], dict[str, int]]:
    """Extract all 8 structural perimeter columns & clear spiral ramp struts of Grand Central Garage.

    Slices strictly vertical narrow faces (|ny| < 0.15, span <= 2.5 m) inside the Deck 0
    open vertical band (y = 6.0..11.5 m) so every column detaches cleanly from the floor
    slabs and exterior spiral ramp, leaving the west entrance bay at (97.6, 82), all 4
    turntable decks, the repair bay, and the spiral ramp 100% unobstructed.
    """
    gx, gz, _ = GARAGE_ANCHORS["city_turntable_garage"]
    height_index = NodeHeightIndex(tris, cell=4.0)
    col_polys: list[list[tuple[float, float, float]]] = []
    strut_polys: list[list[tuple[float, float, float]]] = []

    for a, b, c in tris:
        ny_abs, area = tri_normal_y_abs(a, b, c)
        if ny_abs >= 0.15 or area < 1e-4:
            continue
        clipped = clip_tri_to_y_band(a, b, c, 6.0, 11.5)
        if not clipped:
            continue
        xs = [p[0] for p in clipped]
        zs = [p[2] for p in clipped]
        if max(xs) - min(xs) > 2.5 or max(zs) - min(zs) > 2.5:
            continue
        cx = sum(xs) / len(xs)
        cz = sum(zs) / len(zs)
        d_ctr = math.hypot(cx - gx, cz - gz)
        if 20.0 < d_ctr < 26.4:
            col_polys.append(clipped)
        elif 31.0 < d_ctr < 36.0:
            strut_polys.append(clipped)

    out: list[tuple[float, dict]] = []
    stats: dict[str, int] = defaultdict(int)

    # 1. All 8 perimeter structural columns (y = 3.20..33.10 m, spanning Decks 0..2 under Deck 3 slab).
    col_comps = cluster_polygons_xz(col_polys, link_radius=0.5)
    col_items = []
    for comp in col_comps:
        xs = [p[0] for i in comp for p in col_polys[i]]
        zs = [p[2] for i in comp for p in col_polys[i]]
        min_x, max_x = min(xs), max(xs)
        min_z, max_z = min(zs), max(zs)
        cx, cz = 0.5 * (min_x + max_x), 0.5 * (min_z + max_z)
        ang = math.atan2(cz - gz, cx - gx)
        if ang < 0.0:
            ang += math.tau
        col_items.append((ang, min_x, max_x, min_z, max_z, cx, cz))
    col_items.sort(key=lambda item: item[0])

    for idx, (_ang, min_x, max_x, min_z, max_z, cx, cz) in enumerate(col_items, start=1):
        c_ys = []
        for a, b, c in tris:
            ny_abs, _ = tri_normal_y_abs(a, b, c)
            if ny_abs >= 0.15:
                continue
            tcx, tcz = (a[0] + b[0] + c[0]) / 3.0, (a[2] + b[2] + c[2]) / 3.0
            if math.hypot(tcx - cx, tcz - cz) <= 1.65:
                c_ys.extend([a[1], b[1], c[1]])
        y_min = min(c_ys) if c_ys else 3.20
        # Physical columns terminate at y = 33.10 m directly beneath Deck 3's concrete slab.
        y_max = min(max(c_ys) if c_ys else 33.10, 33.10)
        obs_id = f"city_grandcentralturntablegarage_col_{idx:02d}"
        obs, reason = try_fit_with_clearance(
            obs_id,
            min_x,
            max_x,
            min_z,
            max_z,
            y_min,
            y_max,
            terrain_height(cx, cz),
            bounciness,
            wall_slide_grip,
            guard,
            is_garage_column=True,
            force_cylinder=True,
            min_width=0.60,
        )
        if obs is None:
            stats[f"rejected:{reason}"] += 1
        else:
            out.append((550_000.0, obs))
            stats["accepted"] += 1

    # 2. Exterior spiral ramp steel support struts that clear the entry bay and pads.
    strut_comps = cluster_polygons_xz(strut_polys, link_radius=0.5)
    strut_items = []
    for comp in strut_comps:
        xs = [p[0] for i in comp for p in strut_polys[i]]
        zs = [p[2] for i in comp for p in strut_polys[i]]
        min_x, max_x = min(xs), max(xs)
        min_z, max_z = min(zs), max(zs)
        cx, cz = 0.5 * (min_x + max_x), 0.5 * (min_z + max_z)
        ang = math.atan2(cz - gz, cx - gx)
        if ang < 0.0:
            ang += math.tau
        strut_items.append((ang, min_x, max_x, min_z, max_z, cx, cz))
    strut_items.sort(key=lambda item: item[0])

    strut_idx = 0
    for _ang, min_x, max_x, min_z, max_z, cx, cz in strut_items:
        th = terrain_height(cx, cz)
        full_ymax = height_index.column_ymax(min_x, max_x, min_z, max_z, 11.5, th)
        if full_ymax < th + 18.0:
            stats["too_low"] += 1
            continue
        strut_idx += 1
        obs_id = f"city_grandcentralturntablegarage_strut_{strut_idx:02d}"
        obs, reason = try_fit_with_clearance(
            obs_id,
            min_x,
            max_x,
            min_z,
            max_z,
            th - 2.0,
            full_ymax,
            th,
            bounciness,
            wall_slide_grip,
            guard,
            force_cylinder=True,
            min_width=0.60,
        )
        if obs is None:
            stats[f"rejected:{reason}"] += 1
        else:
            out.append((250_000.0, obs))
            stats["accepted"] += 1

    return out, stats


def extract_region_candidates(
    region: str,
    glb_path: Path,
    guard: ClearanceGuard,
    is_air_ride: bool = False,
) -> tuple[list[tuple[float, dict]], dict[str, int]]:
    """Extract candidate solid obstacles from one GLB with priority scores."""
    nodes = parse_glb(glb_path)
    bounciness, wall_slide_grip = REGION_MATERIAL[region]
    stats: dict[str, int] = defaultdict(int)
    candidates: list[tuple[float, dict]] = []
    slug_counts: dict[str, int] = defaultdict(int)

    for node_name, tris in nodes:
        if is_air_ride:
            if not should_keep_air_ride_node(node_name):
                stats["skipped_node"] += 1
                continue
        else:
            if should_skip_mega_node(node_name):
                stats["skipped_node"] += 1
                continue

        stats["kept_node"] += 1
        if region == "city" and node_name == "MegaCity_GrandCentralTurntableGarage":
            gar_cands, gar_stats = extract_grand_central_garage_columns(
                tris, bounciness, wall_slide_grip, guard
            )
            candidates.extend(gar_cands)
            for k, v in gar_stats.items():
                stats[k] += v
            continue

        is_arch = is_air_ride and is_air_ride_arch_node(node_name)
        is_air_ride_solid_hill = is_air_ride and any(
            tok in node_name for tok in ("Hill_", "GlacierPeak_", "VolcanoCore", "BasaltPillar_", "Sunspire", "IceSpire", "NebulaCore")
        )
        is_hollow = (not is_air_ride) and (node_name in HOLLOW_INTERIOR_NODES)

        # Filter steep triangles (|ny| < 0.72) and CLIP them to the collision height slab!
        band_polys: list[list[tuple[float, float, float]]] = []
        band_grounds: list[float] = []
        for a, b, c in tris:
            ny_abs, area = tri_normal_y_abs(a, b, c)
            if ny_abs >= 0.72 or area < 1e-4:
                continue
            ymin = min(a[1], b[1], c[1])
            ymax = max(a[1], b[1], c[1])
            cx = (a[0] + b[0] + c[0]) / 3.0
            cz = (a[2] + b[2] + c[2]) / 3.0
            band = band_for_region(region, cx, cz, ymin, ymax, air_ride_hill_base=is_air_ride_solid_hill)
            if band is None:
                continue
            g_y, y_lo, y_hi = band
            clipped = clip_tri_to_y_band(a, b, c, y_lo, y_hi)
            if not clipped:
                continue
            band_polys.append(clipped)
            band_grounds.append(g_y)

        if not band_polys:
            continue

        height_index = NodeHeightIndex(tris, cell=4.0)

        # Tighter clustering for arches, pillars, Starlight Spire, connectors, cavern, sky citadel.
        if is_arch or region in ("connectors", "cavern", "sky_citadel") or node_name == "MegaCity_StarlightSpire":
            link_r = 0.8
        else:
            link_r = 1.0

        components = cluster_polygons_xz(band_polys, link_radius=link_r)

        is_decor = node_name in DECOR_SCATTER_NODES
        min_footprint = 1.30 if (is_decor and not is_air_ride) else 0.60
        max_span_limit = 105.0 if is_air_ride_solid_hill else 75.0
        node_slug = sanitize_slug(node_name)

        for comp in components:
            xs_c = [p[0] for i in comp for p in band_polys[i]]
            zs_c = [p[2] for i in comp for p in band_polys[i]]
            cwx, cwz = max(xs_c) - min(xs_c), max(zs_c) - min(zs_c)

            # Decide whether to hollow-partition this component:
            # - Named Air Ride solid hills/peaks/cores/pillars NEVER split (each is a single solid cone/cylinder!)
            # - Mega Island hollow interior nodes ALWAYS split if large (> 18 m)
            # - Any giant multi-building shell (> 42 m on Mega Island) also splits
            if is_air_ride_solid_hill:
                sub_comps = [comp]
            elif is_hollow and max(cwx, cwz) > 18.0:
                if region == "cavern":
                    sub_comps = partition_hollow_component(
                        band_polys, comp, block_size=9.5, max_patch_span=28.0, max_blocks_per_patch=4
                    )
                else:
                    sub_comps = partition_hollow_component(
                        band_polys, comp, block_size=6.5, max_patch_span=18.0, max_blocks_per_patch=4
                    )
            elif (not is_air_ride) and max(cwx, cwz) > 42.0:
                sub_comps = partition_hollow_component(
                    band_polys, comp, block_size=7.0, max_patch_span=22.0, max_blocks_per_patch=4
                )
            elif is_air_ride and (not is_air_ride_solid_hill) and max(cwx, cwz) > 36.0:
                sub_comps = partition_hollow_component(
                    band_polys, comp, block_size=6.0, max_patch_span=18.0, max_blocks_per_patch=4
                )
            else:
                sub_comps = [comp]

            for sub in sub_comps:
                xs = [p[0] for i in sub for p in band_polys[i]]
                ys = [p[1] for i in sub for p in band_polys[i]]
                zs = [p[2] for i in sub for p in band_polys[i]]
                min_x, max_x = min(xs), max(xs)
                min_z, max_z = min(zs), max(zs)
                wx, wz = max_x - min_x, max_z - min_z
                if max(wx, wz) < min_footprint:
                    stats["too_small"] += 1
                    continue
                if max(wx, wz) > max_span_limit:
                    stats["too_large"] += 1
                    continue

                grounds = [band_grounds[i] for i in sub]
                ground_min = min(grounds)
                ground_med = sorted(grounds)[len(grounds) // 2]
                sub_ymax = max(ys)
                full_ymax = height_index.column_ymax(min_x, max_x, min_z, max_z, sub_ymax, ground_med)

                # Filter low curbs, flat aprons, and tiny ground ledges.
                min_above_ground = 3.2 if region == "connectors" else 1.9
                if full_ymax < ground_med + min_above_ground:
                    stats["too_low"] += 1
                    continue

                if region == "sky_citadel":
                    y_min = ground_min - 0.5
                elif is_air_ride:
                    y_min = -1.0
                else:
                    y_min = ground_min - 3.0

                y_max = max(full_ymax, y_min + 2.0)

                cx, cz = 0.5 * (min_x + max_x), 0.5 * (min_z + max_z)
                is_showroom_leg = (
                    region == "connectors"
                    and math.hypot(cx - SHOWROOM_CENTER[0], cz - SHOWROOM_CENTER[1]) < 24.0
                    and cz < 88.0
                    and full_ymax >= ground_med + 6.0
                )
                is_boulevard_lamp = (
                    region == "city"
                    and node_name == "MegaCity_BoulevardArchesAndLamps"
                    and max(wx, wz) <= 1.25
                )

                slug_counts[node_slug] += 1
                obs_id = f"{region}_{node_slug}_{slug_counts[node_slug]:02d}"

                # Preserve the full base skirt footprint down to y = 0.15 m for Air Ride
                # hills/peaks/volcano cores; try_fit_with_clearance still trims gently if
                # any corner ever encroaches on the road centerline or a track feature.
                fit_min_x, fit_max_x, fit_min_z, fit_max_z = min_x, max_x, min_z, max_z

                is_spire = region == "city" and node_name == "MegaCity_StarlightSpire"
                obs, reason = try_fit_with_clearance(
                    obs_id,
                    fit_min_x,
                    fit_max_x,
                    fit_min_z,
                    fit_max_z,
                    y_min,
                    y_max,
                    ground_med,
                    bounciness,
                    wall_slide_grip,
                    guard,
                    is_showroom_arch_leg=is_showroom_leg,
                    is_air_ride_arch_leg=is_arch,
                    allow_plaza_center_landmark=is_spire,
                    is_boulevard_lamp=is_boulevard_lamp,
                    force_cylinder=is_air_ride_solid_hill or is_arch or is_showroom_leg or is_spire or is_boulevard_lamp,
                    min_width=min_footprint,
                )
                if obs is None:
                    stats[f"rejected:{reason}"] += 1
                    continue

                # Priority score: guarantee signature landmarks, arch legs, towers, and
                # balanced biome coverage beat minor scatter props.
                volume_score = (wx * wz) * max(1.0, y_max - ground_med)
                if is_decor:
                    volume_score *= 0.12
                if is_arch or is_air_ride_solid_hill or is_showroom_leg or is_spire:
                    volume_score += 500_000.0
                if is_boulevard_lamp:
                    volume_score += 250_000.0
                if node_name in (
                    "MegaCity_SkyscrapersAndSkyBridges",
                    "MegaCity_StarlightSpire",
                    "MegaCity_BoulevardArchesAndLamps",
                    "Collider_MegaHarbor_LighthouseComplex",
                    "Collider_MegaMeadows_Windmill_East",
                    "Collider_MegaMeadows_Windmill_South",
                    "Collider_MegaMeadows_Windmill_West",
                    "MegaSky_GoldenStarCathedral",
                    "MegaSky_CurvedColonnades",
                    "Region_connectors",
                ):
                    volume_score += 200_000.0
                candidates.append((volume_score, obs))
                stats["accepted"] += 1

                if is_spire:
                    base_top = obs["y_max"] if obs["kind"] != "box" else obs["max"][1]
                    spire_upper = extract_spire_upper_shaft(
                        tris, base_top, bounciness, wall_slide_grip, guard
                    )
                    candidates.extend(spire_upper)
                    stats["accepted"] += len(spire_upper)

    return candidates, stats


def deduplicate_overlapping_obstacles(
    scored_obstacles: list[tuple[float, dict]],
    max_count: int,
) -> list[dict]:
    """Keep highest-priority solid obstacles, removing near-duplicate concentric overlaps."""
    ordered = sorted(scored_obstacles, key=lambda item: (-item[0], item[1]["id"]))
    kept: list[dict] = []
    kept_centers: list[tuple[str, float, float, float, float, float]] = []

    for _score, obs in ordered:
        if len(kept) >= max_count:
            break
        if obs["kind"] == "cylinder":
            cx, cz = obs["center_xz"]
            rad = obs["radius"]
            y0, y1 = obs["y_min"], obs["y_max"]
        else:
            lo, hi = obs["min"], obs["max"]
            cx, cz = 0.5 * (lo[0] + hi[0]), 0.5 * (lo[2] + hi[2])
            rad = 0.5 * math.hypot(hi[0] - lo[0], hi[2] - lo[2])
            y0, y1 = lo[1], hi[1]

        duplicate = False
        for kkind, kcx, kcz, krad, ky0, ky1 in kept_centers:
            if y1 <= ky0 + 0.05 or ky1 <= y0 + 0.05:
                continue
            d = math.hypot(cx - kcx, cz - kcz)
            if d < 0.45 * min(rad, krad) and abs(rad - krad) < max(rad, krad) * 0.65:
                duplicate = True
                break
            # Also drop any smaller cylinder wholly contained inside an already-kept larger cylinder.
            if (
                obs["kind"] == "cylinder"
                and kkind == "cylinder"
                and d + rad <= krad + 0.05
                and y0 >= ky0 - 0.05
                and y1 <= ky1 + 0.05
            ):
                duplicate = True
                break
        if not duplicate:
            kept.append(obs)
            kept_centers.append((obs["kind"], cx, cz, rad, y0, y1))

    kept.sort(key=lambda o: o["id"])
    return kept


def format_catalog_json(catalog: dict) -> str:
    """Compact, deterministic, strictly ASCII JSON (one obstacle per line)."""
    lines = ["{", f'  "version": {catalog["version"]},', '  "tracks": [']
    tracks = catalog["tracks"]
    for ti, track in enumerate(tracks):
        lines.append("    {")
        lines.append(f'      "track_id": {json.dumps(track["track_id"], ensure_ascii=True)},')
        lines.append('      "obstacles": [')
        obs_list = track["obstacles"]
        for oi, obs in enumerate(obs_list):
            comma = "," if oi + 1 < len(obs_list) else ""
            row = json.dumps(obs, ensure_ascii=True, separators=(", ", ": "))
            lines.append(f"        {row}{comma}")
        lines.append("      ]")
        tcomma = "," if ti + 1 < len(tracks) else ""
        lines.append(f"    }}{tcomma}")
    lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Pure-Python crisp 2-panel PNG Audit Renderer (zero external dependencies)
# ---------------------------------------------------------------------------

FONT_5X7 = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01110"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "00010", "10010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10011", "10101", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00110", "01000", "10000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["01110", "10000", "11110", "10001", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00001", "01110"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "+": ["00000", "00100", "00100", "11111", "00100", "00100", "00000"],
    ":": ["00000", "00100", "00100", "00000", "00100", "00100", "00000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "00100", "00100"],
    ",": ["00000", "00000", "00000", "00000", "00000", "00100", "01000"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
    "=": ["00000", "00000", "11111", "00000", "11111", "00000", "00000"],
    " ": ["00000", "00000", "00000", "00000", "00000", "00000", "00000"],
}


def write_png(path: Path, width: int, height: int, rgb: bytearray) -> None:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    rows = bytearray()
    stride = width * 3
    for y in range(height):
        rows.append(0)
        rows.extend(rgb[y * stride : (y + 1) * stride])
    compressed = zlib.compress(bytes(rows), level=6)
    png = bytearray(b"\x89PNG\r\n\x1a\n")
    png.extend(chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)))
    png.extend(chunk(b"IDAT", compressed))
    png.extend(chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(png))


def render_audit_png(
    output_path: Path,
    mega_obstacles: list[dict],
    sunport_track: dict,
    road_grid: dict[tuple[int, int], list[tuple[float, float, float]]],
    track_counts: dict[str, int],
) -> None:
    """Render a crisp 2-panel diagnostic map (1840x980 PNG)."""
    W, H = 1840, 980
    img = bytearray(W * H * 3)
    bg = (16, 20, 30)
    for i in range(0, len(img), 3):
        img[i], img[i + 1], img[i + 2] = bg

    def put_px(x: int, y: int, col: tuple[int, int, int], alpha: float = 1.0) -> None:
        if 0 <= x < W and 0 <= y < H:
            idx = (y * W + x) * 3
            if alpha >= 0.999:
                img[idx], img[idx + 1], img[idx + 2] = col
            else:
                inv = 1.0 - alpha
                img[idx] = int(img[idx] * inv + col[0] * alpha)
                img[idx + 1] = int(img[idx + 1] * inv + col[1] * alpha)
                img[idx + 2] = int(img[idx + 2] * inv + col[2] * alpha)

    def fill_rect(x0: int, y0: int, x1: int, y1: int, col: tuple[int, int, int], alpha: float = 1.0, clip=None) -> None:
        if clip:
            x0, y0 = max(x0, clip[0]), max(y0, clip[1])
            x1, y1 = min(x1, clip[2]), min(y1, clip[3])
        for yy in range(max(0, y0), min(H, y1 + 1)):
            for xx in range(max(0, x0), min(W, x1 + 1)):
                put_px(xx, yy, col, alpha)

    def stroke_rect(x0: int, y0: int, x1: int, y1: int, col: tuple[int, int, int], clip=None) -> None:
        for xx in range(x0, x1 + 1):
            if not clip or (clip[0] <= xx <= clip[2] and clip[1] <= y0 <= clip[3]):
                put_px(xx, y0, col)
            if not clip or (clip[0] <= xx <= clip[2] and clip[1] <= y1 <= clip[3]):
                put_px(xx, y1, col)
        for yy in range(y0, y1 + 1):
            if not clip or (clip[0] <= x0 <= clip[2] and clip[1] <= yy <= clip[3]):
                put_px(x0, yy, col)
            if not clip or (clip[0] <= x1 <= clip[2] and clip[1] <= yy <= clip[3]):
                put_px(x1, yy, col)

    def draw_circle(cx: int, cy: int, rad: int, col: tuple[int, int, int], fill: bool = True, alpha: float = 1.0, clip=None) -> None:
        r2 = rad * rad
        r_in2 = max(0, (rad - 1) * (rad - 1))
        for dy in range(-rad, rad + 1):
            yy = cy + dy
            if clip and not (clip[1] <= yy <= clip[3]):
                continue
            for dx in range(-rad, rad + 1):
                xx = cx + dx
                if clip and not (clip[0] <= xx <= clip[2]):
                    continue
                d2 = dx * dx + dy * dy
                if fill:
                    if d2 <= r2:
                        put_px(xx, yy, col, alpha)
                else:
                    if r_in2 <= d2 <= r2 + rad:
                        put_px(xx, yy, col, alpha)

    def draw_line(x0: int, y0: int, x1: int, y1: int, col: tuple[int, int, int], thick: int = 1, clip=None) -> None:
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for s in range(steps + 1):
            xx = int(round(x0 + (x1 - x0) * s / steps))
            yy = int(round(y0 + (y1 - y0) * s / steps))
            for ox in range(-thick // 2, thick // 2 + 1):
                for oy in range(-thick // 2, thick // 2 + 1):
                    px, py = xx + ox, yy + oy
                    if not clip or (clip[0] <= px <= clip[2] and clip[1] <= py <= clip[3]):
                        put_px(px, py, col)

    def draw_text(x: int, y: int, text: str, col: tuple[int, int, int], scale: int = 2) -> None:
        cur_x = x
        for ch in text.upper():
            glyph = FONT_5X7.get(ch, FONT_5X7[" "])
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit == "1":
                        for sy in range(scale):
                            for sx in range(scale):
                                put_px(cur_x + gx * scale + sx, y + gy * scale + sy, col)
            cur_x += 6 * scale

    draw_text(40, 20, "STARSTRIDE SOLID COLLIDERS AUDIT - ZERO CLIPPING AND OPEN ROADS", (240, 245, 255), scale=2)
    summary_str = (
        f"MEGA:{track_counts.get('sunport_city', 0)}  "
        f"MEADOW:{track_counts.get('sky_meadow', 0)}  "
        f"CALDERA:{track_counts.get('ember_caldera', 0)}  "
        f"GLACIER:{track_counts.get('glacier_drift', 0)}  "
        f"NEBULA:{track_counts.get('nebula_rails', 0)}"
    )
    draw_text(40, 48, summary_str, (150, 210, 255), scale=2)

    panels = [
        ("SUNPORT DOWNTOWN ZOOM (-220..220 M)", (40, 90, 880, 930), (-220.0, 220.0, -220.0, 220.0), 40.0),
        ("FULL 1600 M MEGA ISLAND OVERVIEW (-800..800 M)", (940, 90, 1780, 930), (-800.0, 800.0, -800.0, 800.0), 200.0),
    ]

    region_colors = {
        "city": (255, 110, 95),
        "connectors": (255, 195, 70),
        "forest": (80, 215, 115),
        "volcano": (255, 95, 50),
        "western": (235, 155, 85),
        "harbor": (85, 195, 245),
        "glacier": (175, 235, 255),
        "meadows": (155, 235, 95),
        "cavern": (205, 115, 255),
        "sky_citadel": (255, 240, 145),
    }

    all_road_pts = [pt for bucket in road_grid.values() for pt in bucket]

    for title, (px0, py0, px1, py1), (wx0, wx1, wz0, wz1), grid_step in panels:
        clip = (px0, py0, px1, py1)
        fill_rect(px0, py0, px1, py1, (22, 28, 42))
        draw_text(px0, py0 - 20, title, (225, 235, 245), scale=2)
        pw, ph = px1 - px0, py1 - py0

        def w2p(wx: float, wz: float) -> tuple[int, int]:
            u = (wx - wx0) / (wx1 - wx0)
            v = (wz - wz0) / (wz1 - wz0)
            return int(round(px0 + u * pw)), int(round(py0 + v * ph))

        scale_px = pw / (wx1 - wx0)

        if wx1 - wx0 > 1000:
            for yy in range(py0, py1, 3):
                wz = wz0 + (yy - py0) / ph * (wz1 - wz0)
                for xx in range(px0, px1, 3):
                    wx = wx0 + (xx - px0) / pw * (wx1 - wx0)
                    r = math.hypot(wx, wz)
                    if r < coast_radius(math.atan2(wz, wx)):
                        fill_rect(xx, yy, xx + 2, yy + 2, (34, 46, 56), clip=clip)

        g = math.ceil(wx0 / grid_step) * grid_step
        while g <= wx1:
            gx, _ = w2p(g, wz0)
            draw_line(gx, py0, gx, py1, (38, 48, 66), clip=clip)
            _, gz = w2p(wx0, g)
            draw_line(px0, gz, px1, gz, (38, 48, 66), clip=clip)
            g += grid_step

        road_r = max(1, int(round(3.5 * scale_px)))
        for rx, _ry, rz in all_road_pts:
            if wx0 - 10 <= rx <= wx1 + 10 and wz0 - 10 <= rz <= wz1 + 10:
                sx, sy = w2p(rx, rz)
                draw_circle(sx, sy, road_r, (74, 82, 102), fill=True, alpha=0.85, clip=clip)

        scx, scy = w2p(SHOWROOM_CENTER[0], SHOWROOM_CENTER[1])
        srad = max(3, int(round(SHOWROOM_RADIUS * scale_px)))
        draw_circle(scx, scy, srad, (70, 200, 185), fill=True, alpha=0.22, clip=clip)
        draw_circle(scx, scy, srad, (90, 240, 220), fill=False, clip=clip)

        for rail in sunport_track.get("rails", []):
            pts = rail["points"]
            for a, b in zip(pts, pts[1:]):
                x0, y0 = w2p(a[0], a[2])
                x1, y1 = w2p(b[0], b[2])
                draw_line(x0, y0, x1, y1, (65, 225, 255), thick=2 if scale_px > 1 else 1, clip=clip)

        for pad in sunport_track.get("boost_pads", []):
            px, _py, pz = pad["position"]
            if wx0 <= px <= wx1 and wz0 <= pz <= wz1:
                sx, sy = w2p(px, pz)
                draw_circle(sx, sy, max(2, int(round(3.2 * scale_px))), (70, 245, 110), fill=True, clip=clip)
        for rmp in sunport_track.get("ramps", []):
            px, _py, pz = rmp["position"]
            if wx0 <= px <= wx1 and wz0 <= pz <= wz1:
                sx, sy = w2p(px, pz)
                draw_circle(sx, sy, max(2, int(round(3.8 * scale_px))), (255, 220, 65), fill=True, clip=clip)

        for _gid, (gx, gz, _b) in GARAGE_ANCHORS.items():
            if wx0 <= gx <= wx1 and wz0 <= gz <= wz1:
                sx, sy = w2p(gx, gz)
                draw_circle(sx, sy, max(4, int(round(13.0 * scale_px))), (245, 90, 225), fill=False, clip=clip)

        # Draw extracted SOLID colliders (skip elevated y_min >= 18 on ground zoom for clarity, show dashed ring)
        for obs in mega_obstacles:
            prefix = "sky_citadel" if obs["id"].startswith("sky_citadel") else obs["id"].split("_")[0]
            col = region_colors.get(prefix, (255, 120, 90))
            is_elevated = (obs["min"][1] if obs["kind"] == "box" else obs["y_min"]) >= 17.5
            if wx1 - wx0 < 600 and is_elevated and prefix == "sky_citadel":
                # Draw floating Sky Citadel columns softly in downtown zoom so ground roads stay readable
                alpha = 0.28
            elif wx1 - wx0 < 600 and is_elevated:
                alpha = 0.25
            else:
                alpha = 0.82

            if obs["kind"] == "cylinder":
                cx, cz = obs["center_xz"]
                if not (wx0 - 30 <= cx <= wx1 + 30 and wz0 - 30 <= cz <= wz1 + 30):
                    continue
                sx, sy = w2p(cx, cz)
                rr = max(2, int(round(obs["radius"] * scale_px)))
                draw_circle(sx, sy, rr, col, fill=True, alpha=alpha, clip=clip)
                draw_circle(sx, sy, rr, (255, 255, 255), fill=False, alpha=min(0.75, alpha), clip=clip)
            elif obs["kind"] == "box":
                lo, hi = obs["min"], obs["max"]
                if hi[0] < wx0 - 30 or lo[0] > wx1 + 30 or hi[2] < wz0 - 30 or lo[2] > wz1 + 30:
                    continue
                bx0, by0 = w2p(lo[0], lo[2])
                bx1, by1 = w2p(hi[0], hi[2])
                bx0, bx1 = min(bx0, bx1), max(bx0, bx1)
                by0, by1 = min(by0, by1), max(by0, by1)
                if bx1 - bx0 < 2:
                    bx1 = bx0 + 2
                if by1 - by0 < 2:
                    by1 = by0 + 2
                fill_rect(bx0, by0, bx1, by1, col, alpha=alpha, clip=clip)
                stroke_rect(bx0, by0, bx1, by1, (255, 255, 255), clip=clip)

        spx, _spy, spz = sunport_track["spawn"]
        sx, sy = w2p(spx, spz)
        draw_circle(sx, sy, 6, (255, 255, 255), fill=True, clip=clip)
        draw_circle(sx, sy, 3, (40, 140, 255), fill=True, clip=clip)

        if wx1 - wx0 < 600:
            draw_text(scx - 42, scy + srad + 6, "SHOWROOM", (120, 250, 235), scale=1)
            draw_text(sx + 10, sy - 4, "SPAWN", (255, 255, 255), scale=1)
            cx0, cy0 = w2p(0.0, 0.0)
            draw_text(cx0 - 15, cy0 - 4, "SPIRE", (255, 230, 150), scale=1)
            gx0, gy0 = w2p(125.0, 82.0)
            draw_text(gx0 - 18, gy0 - 4, "GARAGE", (255, 160, 240), scale=1)
        else:
            for lbl, bx, bz in [
                ("GLACIER", 0, -560),
                ("FOREST", -430, -350),
                ("VOLCANO", 430, -350),
                ("CITY", 0, 0),
                ("WESTERN", -430, 350),
                ("HARBOR", 430, 360),
                ("MEADOWS", 0, 540),
            ]:
                lx, ly = w2p(bx, bz)
                draw_text(lx - 26, ly - 4, lbl, (240, 245, 255), scale=1)

        stroke_rect(px0, py0, px1, py1, (110, 130, 160))

    legend_y = 948
    legend_items = [
        ((74, 82, 102), "ROADS"),
        ((255, 110, 95), "CITY/BLDGS"),
        ((255, 195, 70), "GATES/ARCHES"),
        ((80, 215, 115), "BIOME SOLIDS"),
        ((70, 245, 110), "PADS"),
        ((255, 220, 65), "RAMPS"),
        ((65, 225, 255), "RAILS"),
        ((245, 90, 225), "GARAGE BAYS"),
        ((255, 255, 255), "SPAWN"),
    ]
    lx = 40
    for col, label in legend_items:
        fill_rect(lx, legend_y, lx + 14, legend_y + 14, col)
        draw_text(lx + 20, legend_y + 2, label, (215, 225, 240), scale=2)
        lx += 26 + len(label) * 12 + 18

    write_png(output_path, W, H, img)


# ---------------------------------------------------------------------------
# Main extraction pipeline
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT_JSON, help="Output catalog JSON path")
    parser.add_argument("--audit-image", type=Path, default=None, help="Optional PNG audit plot output path")
    parser.add_argument("--mega-cap", type=int, default=535, help="Maximum Mega Island solid obstacles")
    parser.add_argument("--air-ride-cap", type=int, default=44, help="Maximum obstacles per Air Ride circuit")
    args = parser.parse_args()

    tracks_data = json.loads(TRACKS_JSON.read_text(encoding="utf-8"))["tracks"]
    road_grid, bridge_segments = extract_freeway_road_grid()

    mega_guard = ClearanceGuard("sunport_city", tracks_data, road_grid=road_grid, bridge_segments=bridge_segments)
    mega_candidates: list[tuple[float, dict]] = []
    print("=== Extracting Mega Island (sunport_city / sunport_free_run) ===")
    for region, glb_path in MEGA_REGION_GLBS:
        if not glb_path.is_file():
            raise FileNotFoundError(f"Missing Mega Island GLB: {glb_path}")
        cands, stats = extract_region_candidates(region, glb_path, mega_guard, is_air_ride=False)
        # Keep per-region count balanced so dense forest tree scatter never crowds out
        # major landmarks in harbor, western, meadows, glacier, or sky_citadel.
        region_cap = 115 if region == "forest" else 90
        cands = sorted(cands, key=lambda item: (-item[0], item[1]["id"]))[:region_cap]
        mega_candidates.extend(cands)
        rejected = sum(v for k, v in stats.items() if k.startswith("rejected:"))
        print(
            f"  {region:12s}: kept_nodes={stats['kept_node']:2d} accepted={stats['accepted']:4d} "
            f"rejected_clearance={rejected:4d} low={stats['too_low']:3d} small={stats['too_small']:3d}"
        )

    mega_obstacles = deduplicate_overlapping_obstacles(mega_candidates, max_count=args.mega_cap)
    print(f"  => Mega Island final obstacles: {len(mega_obstacles)} (from {len(mega_candidates)} accepted)")

    catalog_tracks = [{"track_id": "sunport_city", "obstacles": mega_obstacles}]
    track_counts = {"sunport_city": len(mega_obstacles)}

    print("\n=== Extracting Air Ride Circuits ===")
    for track_id, glb_path in AIR_RIDE_GLBS:
        if not glb_path.is_file():
            raise FileNotFoundError(f"Missing Air Ride GLB: {glb_path}")
        guard = ClearanceGuard(track_id, tracks_data)
        cands, stats = extract_region_candidates(track_id, glb_path, guard, is_air_ride=True)
        final_obs = deduplicate_overlapping_obstacles(cands, max_count=args.air_ride_cap)
        catalog_tracks.append({"track_id": track_id, "obstacles": final_obs})
        track_counts[track_id] = len(final_obs)
        rejected = sum(v for k, v in stats.items() if k.startswith("rejected:"))
        print(
            f"  {track_id:14s}: kept_nodes={stats['kept_node']:2d} accepted={stats['accepted']:4d} "
            f"final={len(final_obs):3d} rejected_clearance={rejected:4d}"
        )

    catalog = {"version": 1, "tracks": catalog_tracks}
    json_text = format_catalog_json(catalog)
    if not json_text.isascii():
        raise ValueError("Generated mega_obstacles.json contains non-ASCII characters!")
    args.output.write_text(json_text, encoding="utf-8")
    size_kb = len(json_text.encode("utf-8")) / 1024.0
    print(f"\nWrote {args.output.relative_to(ROOT)} ({size_kb:.1f} KB, {sum(track_counts.values())} total obstacles)")

    if args.audit_image is not None:
        sunport_track = next(t for t in tracks_data if t["id"] == "sunport_city")
        render_audit_png(args.audit_image, mega_obstacles, sunport_track, road_grid, track_counts)
        print(f"Rendered audit image to {args.audit_image}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
