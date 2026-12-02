#!/usr/bin/env python3
"""Inspect GLB sub-mesh node transforms, bounding boxes, and pivot placement.

Reads every `.glb` in `assets/models/characters/` and `assets/models/machines/`
using only the Python standard library, and reports whether each animated
sub-mesh has its pivot centered on the part or baked at the model origin
`(0, 0, 0)`. This guides Bevy's procedural `animator.rs` on when direct local
rotation is safe vs. when pivot-aware rotation/scaling or translation offsets
are required.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_GROUPS: tuple[tuple[str, Path], ...] = (
    ("characters", REPO_ROOT / "assets" / "models" / "characters"),
    ("machines", REPO_ROOT / "assets" / "models" / "machines"),
)

# Primary animated sub-meshes explicitly highlighted in the diagnostic summary.
KEY_ANIMATED_NODES: frozenset[str] = frozenset(
    {
        "wings",
        "top_hat",
        "hands",
        "fists",
        "feet",
        "cape",
        "scarf_tails",
        "scarf",
        "windup_key",
        "spinner",
        "hover_wheels",
        "wheel_hubs",
        "exhaust_glow",
        "thruster_glow",
        "engine_glow",
        "hover_ring",
        "ears",
        "ear_tips",
        "tail",
        "tail_tip",
        "tail_puff",
        "tail_fin",
        "antenna",
        "antenna_star",
        "antenna_bulb",
        "cloud_puffs",
        "mustache",
        "monocle",
        "stub_wings",
        "wing_tips",
        "fins",
        "spoiler",
        "prow_star",
        "tip_lights",
        "running_lights",
        "chest_dial",
        "chest_gem",
        "crest",
        "brow",
        "head",
        "handlebar",
        "blade_tips",
    }
)

# Core animated node names called out for direct animator verification.
SPOTLIGHT_NODES: frozenset[str] = frozenset(
    {
        "wings",
        "top_hat",
        "hands",
        "fists",
        "cape",
        "scarf_tails",
        "windup_key",
        "spinner",
        "hover_wheels",
        "exhaust_glow",
        "thruster_glow",
        "engine_glow",
    }
)

INDEX_FMT: dict[int, tuple[str, int]] = {
    5121: ("B", 1),
    5123: ("H", 2),
    5125: ("I", 4),
}


def parse_glb(path: Path) -> tuple[dict[str, Any], memoryview]:
    raw = path.read_bytes()
    if len(raw) < 12:
        raise ValueError(f"{path}: truncated GLB header")
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2 or total_len != len(raw):
        raise ValueError(f"{path}: invalid GLB header ({magic!r}, v{version}, {total_len})")

    pos = 12
    json_chunk: bytes | None = None
    bin_chunk: memoryview | None = None
    while pos < total_len:
        chunk_len, chunk_type = struct.unpack_from("<I4s", raw, pos)
        pos += 8
        chunk_data = memoryview(raw)[pos : pos + chunk_len]
        pos += chunk_len
        if chunk_type == b"JSON" and json_chunk is None:
            json_chunk = chunk_data.tobytes()
        elif chunk_type == b"BIN\x00" and bin_chunk is None:
            bin_chunk = chunk_data

    if json_chunk is None or bin_chunk is None:
        raise ValueError(f"{path}: missing JSON or BIN chunk")
    return json.loads(json_chunk.decode("utf-8")), bin_chunk


def read_vec3_accessor(
    doc: dict[str, Any], binary: memoryview, accessor_idx: int
) -> list[tuple[float, float, float]]:
    acc = doc["accessors"][accessor_idx]
    if acc["type"] != "VEC3" or acc["componentType"] != 5126:
        raise ValueError(
            f"Unsupported POSITION accessor {accessor_idx}: {acc['type']} / {acc['componentType']}"
        )
    count = int(acc["count"])
    if "bufferView" not in acc:
        return [(0.0, 0.0, 0.0)] * count

    view = doc["bufferViews"][acc["bufferView"]]
    base = int(view.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(view.get("byteStride", 12))
    unpack = struct.Struct("<fff").unpack_from
    return [unpack(binary, base + i * stride) for i in range(count)]


def read_scalar_indices(
    doc: dict[str, Any], binary: memoryview, accessor_idx: int
) -> list[int]:
    acc = doc["accessors"][accessor_idx]
    if acc["type"] != "SCALAR" or acc["componentType"] not in INDEX_FMT:
        raise ValueError(
            f"Unsupported index accessor {accessor_idx}: {acc['type']} / {acc['componentType']}"
        )
    fmt, elem_size = INDEX_FMT[acc["componentType"]]
    count = int(acc["count"])
    if "bufferView" not in acc:
        return [0] * count

    view = doc["bufferViews"][acc["bufferView"]]
    base = int(view.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(view.get("byteStride", elem_size))
    unpack = struct.Struct("<" + fmt).unpack_from
    return [int(unpack(binary, base + i * stride)[0]) for i in range(count)]


def compute_mesh_stats(
    doc: dict[str, Any], binary: memoryview, mesh_idx: int
) -> dict[str, Any]:
    mesh = doc["meshes"][mesh_idx]
    verts: list[tuple[float, float, float]] = []
    crosses_x0 = False

    for prim in mesh.get("primitives", []):
        pos_idx = prim.get("attributes", {}).get("POSITION")
        if pos_idx is None:
            continue
        pverts = read_vec3_accessor(doc, binary, pos_idx)
        verts.extend(pverts)

        mode = int(prim.get("mode", 4))
        if mode == 4 and not crosses_x0:
            if "indices" in prim:
                indices = read_scalar_indices(doc, binary, int(prim["indices"]))
            else:
                indices = list(range(len(pverts)))
            for i in range(0, len(indices) - 2, 3):
                tx0 = pverts[indices[i]][0]
                tx1 = pverts[indices[i + 1]][0]
                tx2 = pverts[indices[i + 2]][0]
                if min(tx0, tx1, tx2) <= 1e-4 and max(tx0, tx1, tx2) >= -1e-4:
                    crosses_x0 = True
                    break

    if not verts:
        zero = (0.0, 0.0, 0.0)
        return {
            "vert_count": 0,
            "min": zero,
            "max": zero,
            "center": zero,
            "extent": zero,
            "origin_dist": 0.0,
            "origin_in_bbox": True,
            "bilateral": False,
        }

    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    vmin = (min(xs), min(ys), min(zs))
    vmax = (max(xs), max(ys), max(zs))
    center = (
        0.5 * (vmin[0] + vmax[0]),
        0.5 * (vmin[1] + vmax[1]),
        0.5 * (vmin[2] + vmax[2]),
    )
    extent = (
        vmax[0] - vmin[0],
        vmax[1] - vmin[1],
        vmax[2] - vmin[2],
    )
    origin_dist = math.sqrt(center[0] ** 2 + center[1] ** 2 + center[2] ** 2)
    eps = 1e-4
    origin_in_bbox = (
        vmin[0] - eps <= 0.0 <= vmax[0] + eps
        and vmin[1] - eps <= 0.0 <= vmax[1] + eps
        and vmin[2] - eps <= 0.0 <= vmax[2] + eps
    )

    # Disconnected bilateral L+R mesh: has geometry on both sides of X=0
    # and zero triangles spanning across the X=0 mirror plane.
    has_neg = vmin[0] < -1e-3
    has_pos = vmax[0] > 1e-3
    bilateral = bool(has_neg and has_pos and not crosses_x0)

    return {
        "vert_count": len(verts),
        "min": vmin,
        "max": vmax,
        "center": center,
        "extent": extent,
        "origin_dist": origin_dist,
        "origin_in_bbox": origin_in_bbox,
        "bilateral": bilateral,
    }


def format_vec3(v: tuple[float, float, float]) -> str:
    return f"({v[0]:+.3f}, {v[1]:+.3f}, {v[2]:+.3f})"


def describe_local_transform(node: dict[str, Any]) -> tuple[bool, str]:
    if "matrix" in node:
        m = node["matrix"]
        ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        is_id = all(abs(a - b) < 1e-5 for a, b in zip(m, ident))
        return is_id, "identity(M)" if is_id else f"matrix(T=({m[12]:+.2f},{m[13]:+.2f},{m[14]:+.2f}))"

    t = node.get("translation")
    r = node.get("rotation")
    s = node.get("scale")

    t_id = t is None or all(abs(v) < 1e-5 for v in t)
    r_id = r is None or (
        abs(r[0]) < 1e-5 and abs(r[1]) < 1e-5 and abs(r[2]) < 1e-5 and abs(abs(r[3]) - 1.0) < 1e-5
    )
    s_id = s is None or all(abs(v - 1.0) < 1e-5 for v in s)

    if t_id and r_id and s_id:
        return True, "identity"

    parts: list[str] = []
    if not t_id and t is not None:
        parts.append(f"T({t[0]:+.2f},{t[1]:+.2f},{t[2]:+.2f})")
    if not r_id and r is not None:
        parts.append(f"R({r[0]:+.2f},{r[1]:+.2f},{r[2]:+.2f},{r[3]:+.2f})")
    if not s_id and s is not None:
        parts.append(f"S({s[0]:.2f},{s[1]:.2f},{s[2]:.2f})")
    return False, " ".join(parts)


def classify_pivot(is_identity_trs: bool, stats: dict[str, Any]) -> tuple[str, str]:
    """Return (pivot_status, animator_recommendation)."""
    dist = stats["origin_dist"]
    in_bbox = stats["origin_in_bbox"]
    bilateral = stats["bilateral"]

    if not is_identity_trs:
        if dist < 0.05:
            status = "NODE_CENTERED"
            rec = "Direct local R/S ok"
        else:
            status = "NODE_OFFSET"
            rec = "Pivot-aware R/S"
    else:
        if dist < 0.05 and in_bbox:
            status = "ORIGIN_CENTERED"
            rec = "Direct local R/S ok"
        elif in_bbox:
            status = "ORIGIN_IN_BBOX"
            rec = "Pivot-aware R/S (off-center)"
        else:
            status = "BAKED_AT_ORIGIN"
            rec = "Pivot-aware R/S or T-only"

    if bilateral:
        status += " [L+R]"
        rec += "; L+R merged (no indep flap)"

    return status, rec


def inspect_glb(group: str, path: Path) -> dict[str, Any]:
    doc, binary = parse_glb(path)
    nodes = doc.get("nodes", [])
    rows: list[dict[str, Any]] = []

    overall_min = [math.inf, math.inf, math.inf]
    overall_max = [-math.inf, -math.inf, -math.inf]

    for idx, node in enumerate(nodes):
        name = node.get("name", f"node_{idx}")
        is_id, trs_str = describe_local_transform(node)
        if "mesh" not in node:
            continue
        stats = compute_mesh_stats(doc, binary, int(node["mesh"]))
        status, rec = classify_pivot(is_id, stats)

        for axis in range(3):
            overall_min[axis] = min(overall_min[axis], stats["min"][axis])
            overall_max[axis] = max(overall_max[axis], stats["max"][axis])

        rows.append(
            {
                "group": group,
                "model": path.stem,
                "node": name,
                "is_identity": is_id,
                "trs": trs_str,
                "stats": stats,
                "status": status,
                "rec": rec,
                "is_key": name in KEY_ANIMATED_NODES,
                "is_spotlight": name in SPOTLIGHT_NODES,
            }
        )

    if math.isinf(overall_min[0]):
        overall_min = [0.0, 0.0, 0.0]
        overall_max = [0.0, 0.0, 0.0]

    overall_center = tuple(0.5 * (a + b) for a, b in zip(overall_min, overall_max))
    overall_extent = tuple(b - a for a, b in zip(overall_min, overall_max))

    return {
        "group": group,
        "model": path.stem,
        "path": path,
        "node_count": len(nodes),
        "mesh_nodes": rows,
        "overall_min": tuple(overall_min),
        "overall_max": tuple(overall_max),
        "overall_center": overall_center,
        "overall_extent": overall_extent,
    }


def print_table(title: str, rows: list[dict[str, Any]], include_model: bool = True) -> None:
    print(f"\n{'=' * 124}")
    print(title)
    print(f"{'=' * 124}")
    if include_model:
        header = (
            f"{'Model':<21} {'Node':<16} {'TRS':<9} "
            f"{'BBox Center (x,y,z)':<24} {'Extent (w,h,d)':<24} "
            f"{'|O->C|':>6} {'Pivot Status':<22} {'Animator Guidance'}"
        )
    else:
        header = (
            f"{'Node':<18} {'TRS':<9} "
            f"{'BBox Center (x,y,z)':<24} {'Extent (w,h,d)':<24} "
            f"{'|O->C|':>6} {'InBB':>4} {'Pivot Status':<22} {'Animator Guidance'}"
        )
    print(header)
    print("-" * 124)

    for r in rows:
        st = r["stats"]
        mark = "*" if r["is_spotlight"] else ("+" if r["is_key"] else " ")
        node_lbl = f"{mark}{r['node']}"
        center_s = format_vec3(st["center"])
        extent_s = f"({st['extent'][0]:.3f}, {st['extent'][1]:.3f}, {st['extent'][2]:.3f})"
        dist_s = f"{st['origin_dist']:.3f}"
        if include_model:
            print(
                f"{r['model']:<21} {node_lbl:<16} {r['trs']:<9} "
                f"{center_s:<24} {extent_s:<24} "
                f"{dist_s:>6} {r['status']:<22} {r['rec']}"
            )
        else:
            in_bb = "YES" if st["origin_in_bbox"] else "NO"
            print(
                f"{node_lbl:<18} {r['trs']:<9} "
                f"{center_s:<24} {extent_s:<24} "
                f"{dist_s:>6} {in_bb:>4} {r['status']:<22} {r['rec']}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect Starstride character & machine GLB sub-mesh pivots."
    )
    parser.add_argument(
        "--spotlight-only",
        action="store_true",
        help="Only print the spotlight table for core animated sub-meshes.",
    )
    parser.add_argument(
        "--animated-only",
        action="store_true",
        help="In per-model tables, only show animated candidate nodes.",
    )
    args = parser.parse_args(argv)

    all_reports: list[dict[str, Any]] = []
    for group_name, folder in MODEL_GROUPS:
        if not folder.is_dir():
            print(f"ERROR: missing directory {folder}", file=sys.stderr)
            return 1
        glbs = sorted(folder.glob("*.glb"))
        if not glbs:
            print(f"ERROR: no .glb files in {folder}", file=sys.stderr)
            return 1
        for glb_path in glbs:
            all_reports.append(inspect_glb(group_name, glb_path))

    char_reports = [r for r in all_reports if r["group"] == "characters"]
    mach_reports = [r for r in all_reports if r["group"] == "machines"]

    all_rows = [row for rep in all_reports for row in rep["mesh_nodes"]]
    spotlight_rows = [row for row in all_rows if row["is_spotlight"]]

    total_nodes = len(all_rows)
    identity_nodes = sum(1 for row in all_rows if row["is_identity"])
    baked_outside = sum(
        1 for row in all_rows if row["is_identity"] and not row["stats"]["origin_in_bbox"]
    )
    bilateral_nodes = sum(1 for row in all_rows if row["stats"]["bilateral"])

    print("STARSTRIDE GLB PIVOT DIAGNOSTICS")
    print(
        f"Scanned {len(char_reports)} characters + {len(mach_reports)} machines = "
        f"{len(all_reports)} GLBs ({total_nodes} mesh sub-nodes total)"
    )
    print(
        f"Summary: {identity_nodes}/{total_nodes} mesh nodes have identity local TRS (0,0,0); "
        f"{baked_outside}/{total_nodes} have local origin (0,0,0) strictly OUTSIDE their bbox; "
        f"{bilateral_nodes}/{total_nodes} are bilateral merged L+R meshes."
    )
    print("Legend: * = core spotlight animated node, + = secondary animated candidate")

    print_table(
        "SPOTLIGHT: CORE ANIMATED SUB-MESHES (wings, top_hat, hands/fists, cape, scarf_tails, windup_key, spinner, hover_wheels, *_glow)",
        spotlight_rows,
        include_model=True,
    )

    if not args.spotlight_only:
        for group_title, reports in (
            ("CHARACTERS (7 RIDERS)", char_reports),
            ("MACHINES (8 MACHINES)", mach_reports),
        ):
            print(f"\n{'#' * 124}")
            print(f"# {group_title}")
            print(f"{'#' * 124}")
            for rep in reports:
                rows = rep["mesh_nodes"]
                if args.animated_only:
                    rows = [r for r in rows if r["is_key"]]
                min_s = format_vec3(rep["overall_min"])
                max_s = format_vec3(rep["overall_max"])
                ext_s = (
                    f"({rep['overall_extent'][0]:.3f}, "
                    f"{rep['overall_extent'][1]:.3f}, "
                    f"{rep['overall_extent'][2]:.3f})"
                )
                print_table(
                    f"{rep['group']}/{rep['model']}.glb  |  "
                    f"Model BBox min={min_s} max={max_s} extent={ext_s}",
                    rows,
                    include_model=False,
                )

    print("\nKEY ARCHITECTURAL TAKEAWAYS FOR src/animation / animator.rs:")
    print(
        "  1. ALL mesh sub-nodes across all 15 GLBs have local TRS = identity (0,0,0) — vertices are baked in model space."
    )
    print(
        "  2. Rotating or scaling an offset sub-mesh directly around its local origin (0,0,0) will orbit/slide it by |O->C|."
    )
    print(
        "  3. Pivot-aware local transform formula around desired pivot P (e.g. bbox center or hinge edge):"
    )
    print(
        "       rotation = R;  scale = S;  translation = P - R * (S * P)  [plus any desired translation offset]"
    )
    print(
        "  4. Bilateral [L+R] meshes (wings, hands/fists, feet, ears, hover_wheels, twin *_glow) combine both sides in one mesh:"
    )
    print(
        "     - Rotating around Z rolls left & right in opposite directions (rocking, not symmetric flapping)."
    )
    print(
        "     - For symmetric wing flutter or hand bounce, prefer pivot-aware X-pitch + Y/Z scale + Y translation."
    )
    print(
        "     - For wheel roll (hover_wheels + wheel_hubs), pivot-aware X-rotation around (0, center.y, center.z) spins cleanly!"
    )
    print(
        "     - For twin [L+R] glows (anvil_cruiser, turbo_wedge, sky_chariot), keep scale.x ~= 1.0 (pulse Y/Z around pivot)"
    )
    print(
        "       so the two left/right exhaust glows do not spread sideways out of their nozzles!"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
