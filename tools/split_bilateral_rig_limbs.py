#!/usr/bin/env python3
"""Audit baked glTF triangle meshes for a future bilateral rig re-export."""

import argparse
from pathlib import Path
from statistics import mean

from anim_showcase.verify_glb_pivots import (
    MODEL_GROUPS, REPO_ROOT, format_vec3, parse_glb, read_scalar_indices, read_vec3_accessor,
)

TARGETS = set("wings wing_tips hands fists feet ears ear_tips hover_wheels wheel_hubs "
              "thruster_glow exhaust_glow".split())


def inspect_mesh(doc, binary, mesh):
    left = right = mixed = crossing = 0
    sides = [set(), set()]
    for primitive in mesh["primitives"]:
        if primitive.get("mode", 4) != 4:
            raise ValueError("Expected a TRIANGLES primitive")
        positions = read_vec3_accessor(doc, binary, primitive["attributes"]["POSITION"])
        indices = (read_scalar_indices(doc, binary, primitive["indices"])
                   if "indices" in primitive else range(len(positions)))
        if len(indices) % 3:
            raise ValueError("Incomplete triangle")
        for offset in range(0, len(indices), 3):
            points = [positions[i] for i in indices[offset:offset + 3]]
            xs = [p[0] for p in points]
            if max(xs) < 0:
                left += 1
            elif min(xs) >= 0:
                right += 1
            else:
                mixed += 1
                crossing += max(xs) > 0
            for p in points:
                sides[p[0] >= 0].add(p)

    pivots = ["—", "—"]
    if left and right and not mixed:
        roots = []
        for side in sides:
            inner = min(abs(p[0]) for p in side)
            outer = max(abs(p[0]) for p in side)
            band = [p for p in side if abs(p[0]) <= inner + (outer - inner) * 0.1]
            roots.append(tuple(mean(axis) for axis in zip(*band)))
        (lx, ly, lz), (rx, ry, rz) = roots
        x, y, z = (rx - lx) / 2, (ly + ry) / 2, (lz + rz) / 2
        pivots = [format_vec3((-x, y, z)), format_vec3((x, y, z))]
    return left, right, mixed, crossing, *pivots


def report():
    sections = []
    models = nodes = clean = 0
    for group, folder in MODEL_GROUPS:
        files = sorted(folder.glob("*.glb"))
        sections.extend([
            "", f"## {group.title()} ({len(files)} GLBs)", "",
            "| Model | Node | L | R | Mixed | Straddling | L pivot | R pivot |",
            "|---|---|---:|---:|---:|---:|---|---|",
        ])
        for path in files:
            models += 1
            doc, binary = parse_glb(path)
            if any(set(n) & {"translation", "rotation", "scale", "matrix", "skin"}
                   for n in doc["nodes"]):
                raise ValueError(f"{path.name} requires model-space transformation")
            if any("sparse" in a for a in doc["accessors"]):
                raise ValueError(f"{path.name} contains sparse accessors")
            matches = [n for n in doc["nodes"] if n.get("name") in TARGETS and "mesh" in n]
            if not matches:
                sections.append(f"| {path.stem} | No target nodes | — | — | — | — | — | — |")
            for node in matches:
                values = inspect_mesh(doc, binary, doc["meshes"][node["mesh"]])
                clean += values[-1] != "—"
                nodes += 1
                cells = " | ".join(map(str, values))
                sections.append(f"| {path.stem} | `{node['name']}` | {cells} |")

    return "\n".join([
        "# Bilateral rig split audit", "",
        f"Across {models} GLBs, {clean} of {nodes} target nodes can split into two "
        "populated sides by assigning whole triangles. Review the remaining rows in Blender.", "",
        "L counts triangles entirely at x < 0. R counts triangles entirely at x ≥ 0. "
        "Mixed counts the remainder. Straddling is the subset of mixed triangles with "
        "vertices strictly on both sides. L + R + Mixed equals the source triangle count.", "",
        "Pivot coordinates are model-space attachment estimates for clean pairs. On each side, "
        "take the centroid of unique referenced positions in the innermost 10% of its X span. "
        "Reflect the left centroid across X=0, average it with the right centroid, then mirror "
        "the result for the left pivot. Check shoulder and hip placement against the body in Blender.",
        *sections, "", "## Future Blender re-export", "",
        "Keep the source node stem and append `_L` for negative X and `_R` for nonnegative X "
        "(e.g. `wings_L` and `wings_R`). Put each origin at the verified hinge and preserve "
        "the rest pose. For tips that move with a parent limb, use the matching side’s hinge. "
        "Review centerline geometry before splitting a glow or other continuous surface. "
        "Update the corresponding rig manifest bindings together with the future model export.", "",
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Generate the read-only audit (default)")
    parser.parse_args()
    result = report()
    (REPO_ROOT / "docs/BILATERAL_RIG_SPLIT_REPORT.md").write_text(result, encoding="utf-8")
    print(result, end="")
