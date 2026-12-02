#!/usr/bin/env python3
"""Audit Mega Island assets and scene geometry. Budgets use decimal MB."""
import argparse
import json
import math
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True
from validate_all_assets import chunks, decode, entry, natural, PRIVATE, require, strings, triangles

ROOT = Path(__file__).resolve().parents[1]
PROPS = """star_cannon garage_door turntable_pad repair_ring floor_switch energy_bridge
drawbridge_plank cracked_rock_wall cracked_crystal_wall cracked_brick_wall mega_ski_jump
sky_boost_ring geyser_vent""".split()
SOUNDS = """cannon_charge cannon_fire garage_door switch_chime bridge_extend wall_shatter
sky_ring_pass geyser_whoosh""".split()
COUNTS = dict(cannons=8, sky_rings=16, destructibles=8, switch_bridges=6, air_currents=12)
TOKEN = re.compile(r'\b(?:gh[pousr]_[a-zA-Z0-9]{20,}|github_pat_[\w]{30,}|'
                   r'sk-(?:proj-)?[\w-]{20,}|AKIA[A-Z0-9]{16}|xox[baprs]-[\w-]{10,}|'
                   r'tskey-[\w-]{15,})\b|-----BEGIN [\w ]*PRIVATE KEY-----')
IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
FAILURES = (ValueError, TypeError, KeyError, IndexError, struct.error, OverflowError,
            AttributeError, OSError, RecursionError)


def privacy(value):
    require(not (PRIVATE.search(value) or TOKEN.search(value)), "private path, host or token")


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def transform(node):
    if "matrix" in node:
        matrix = node["matrix"]
        require(len(matrix) == 16 and all(map(finite, matrix)), "invalid matrix")
        return matrix
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    tx, ty, tz = node.get("translation", (0, 0, 0))
    require(all(map(finite, (x, y, z, w, sx, sy, sz, tx, ty, tz))), "invalid transform")
    return ((1-2*(y*y+z*z))*sx, 2*(x*y+w*z)*sx, 2*(x*z-w*y)*sx, 0,
            2*(x*y-w*z)*sy, (1-2*(x*x+z*z))*sy, 2*(y*z+w*x)*sy, 0,
            2*(x*z+w*y)*sz, 2*(y*z-w*x)*sz, (1-2*(x*x+y*y))*sz, 0,
            tx, ty, tz, 1)


def inspect(raw, island):
    tris = triangles(raw)
    doc, binary = chunks(raw)
    for value in strings(doc):
        privacy(value)
        require("file://" not in value.lower(), "file URI")
    views = doc["bufferViews"]
    for view in views:
        end = natural(view.get("byteOffset", 0)) + natural(view["byteLength"])
        require(view["buffer"] == 0 and end <= doc["buffers"][0]["byteLength"],
                "bufferView outside embedded buffer")

    def layout(view_id, offset, count, size, alignment):
        view = entry(views, view_id)
        start = view.get("byteOffset", 0) + natural(offset)
        stride = natural(view.get("byteStride", size))
        require(start % alignment == 0 and stride >= size and stride % alignment == 0
                and offset + (count-1)*stride + size <= view["byteLength"],
                "invalid accessor layout")
        return start, stride

    positions = {p["attributes"]["POSITION"] for m in doc["meshes"] for p in m["primitives"]}
    coordinates = {}
    for index, acc in enumerate(doc["accessors"]):
        count = natural(acc["count"])
        require(count > 0, "empty accessor")
        width = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}[acc["componentType"]]
        kind = acc["type"]
        if kind in ("MAT2", "MAT3", "MAT4"):
            cols = int(kind[-1])
            size = cols * ((cols * width + 3) // 4 * 4)
        else:
            size = width * {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[kind]
        collect = island and index in positions
        if "bufferView" in acc:
            start, stride = layout(acc["bufferView"], acc.get("byteOffset", 0), count, size, width)
            if collect:
                coordinates[index] = [struct.unpack_from("<3f", binary, start+i*stride)
                                      for i in range(count)]
        elif collect:
            coordinates[index] = [(0., 0., 0.)] * count
        if "sparse" in acc:
            sparse = acc["sparse"]
            n = natural(sparse["count"])
            require(0 < n <= count, "invalid sparse count")
            ids, vals = sparse["indices"], sparse["values"]
            fmt = {5121: "<B", 5123: "<H", 5125: "<I"}[ids["componentType"]]
            iw = struct.calcsize(fmt)
            a, step = layout(ids["bufferView"], ids.get("byteOffset", 0), n, iw, iw)
            b, stride = layout(vals["bufferView"], vals.get("byteOffset", 0), n, size, width)
            last = -1
            for i in range(n):
                key, = struct.unpack_from(fmt, binary, a+i*step)
                require(last < key < count, "invalid sparse indices")
                last = key
                if collect:
                    coordinates[index][key] = struct.unpack_from("<3f", binary, b+i*stride)
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            attrs = primitive["attributes"]
            count = entry(doc["accessors"], attrs["POSITION"])["count"]
            for attributes in (attrs, *primitive.get("targets", [])):
                for accessor in attributes.values():
                    require(entry(doc["accessors"], accessor)["count"] == count,
                            "attribute count differs from POSITION")
    vertices = 0
    pending = [(i, IDENTITY) for i in doc["scenes"][0]["nodes"]]
    while pending:
        i, parent = pending.pop()
        node = doc["nodes"][i]
        local = transform(node)
        matrix = tuple(sum(parent[k*4+r]*local[c*4+k] for k in range(4))
                       for c in range(4) for r in range(4))
        pending.extend((child, matrix) for child in node.get("children", []))
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                idx = prim["attributes"]["POSITION"]
                vertices += doc["accessors"][idx]["count"]
                for x, y, z in coordinates.get(idx, ()):
                    X = matrix[0]*x + matrix[4]*y + matrix[8]*z + matrix[12]
                    Y = matrix[1]*x + matrix[5]*y + matrix[9]*z + matrix[13]
                    Z = matrix[2]*x + matrix[6]*y + matrix[10]*z + matrix[14]
                    require(-40 <= Y <= 350 and X*X + Z*Z <= 1350**2,
                            "scene vertex outside island bounds")
    return dict(bytes=len(raw), vertices=vertices, triangles=tris)


def check_data(value, catalogs, key=""):
    if isinstance(value, dict):
        for x in value:
            if x == "x" or x.endswith("_x"):
                z = x[:-1] + "z"
                require(z in value and finite(value[x]) and finite(value[z])
                        and math.hypot(value[x], value[z]) <= 820, "invalid island coordinates")
        for field, child in value.items():
            check_data(child, catalogs, field)
    elif isinstance(value, list):
        if (key in {"position", "pos", "center", "target", "start", "end", "anchor",
                    "origin", "destination", "spawn", "xz"} or key.endswith(("_position", "_pos", "_start", "_end", "_xz"))):
            if len(value) in (2, 3) and all(map(finite, value)):
                require(math.hypot(value[0], value[-1]) <= 820, "invalid island coordinates")
            else:
                raise ValueError(f"invalid coordinates for {key}")
        for child in value:
            check_data(child, catalogs, key)
    elif isinstance(value, (float, int)) and not isinstance(value, bool):
        require(finite(value), "nonfinite number")
    if key == "bonus_patch_id":
        key = "item_id"
    for category, ids in catalogs.items():
        if key in {category, category+"s", category+"_id", category+"_ids"} or key.endswith(
                ("_"+category, "_"+category+"s", "_"+category+"_id", "_"+category+"_ids")):
            if not isinstance(value, (list, dict)) and ids is not None:
                require(value in ids, f"unknown {category} ID")


def audit(partial):
    errors, warnings, models = [], [], {}
    def checked(name, action):
        try:
            return action(ROOT / name)
        except FileNotFoundError:
            (warnings if partial else errors).append(f"{name}: missing")
        except FAILURES as exc:
            errors.append(f"{name}: {exc if isinstance(exc, ValueError) else type(exc).__name__}")

    region_dir = ROOT / "assets/models/mega"
    expected = "mega_base city forest volcano western harbor glacier meadows cavern sky_citadel".split()
    regions = set(region_dir.glob("*.glb")) | {region_dir/(name+".glb") for name in expected}
    props = ROOT / "assets/models/interact"
    city = ROOT / "assets/models/tracks/sunport_city.glb"
    for path in sorted({city, *regions, *props.glob("*.glb"), *(props/(p+".glb") for p in PROPS)}):
        name = str(path.relative_to(ROOT))
        stats = checked(name, lambda p: inspect(p.read_bytes(), p.parent != props))
        if stats is None:
            continue
        models[name] = stats
        if path.parent == props and (stats["triangles"] > 2500 or stats["bytes"] > 250_000):
            errors.append(f"{name}: exceeds interactive prop budget")
        if path == city and stats["bytes"] > 5_000_000:
            (errors if stats["bytes"] > 8_000_000 else warnings).append(f"{name}: {stats['bytes']} bytes")
    interact_bytes = sum(p.stat().st_size for p in props.rglob("*") if p.is_file())
    if interact_bytes > 2_500_000:
        errors.append("interactive models directory exceeds 2.5 MB")
    catalogs = {}
    for category, groups in (("machine", ["machines"]), ("item", ["abilities", "boxes", "stat_patches"])):
        def catalog(p):
            doc = decode(p.read_bytes())
            return {row["id"] for group in groups for row in doc[group]}
        catalogs[category] = checked(f"assets/data/{category}s.json", catalog)
    for stem, counts in (("mega_garages", {"garages": 9}), ("mega_interactives", COUNTS)):
        def data(p):
            doc = decode(p.read_bytes())
            for key, n in counts.items():
                require(isinstance(doc[key], list) and len(doc[key]) == n, f"expected {n} {key}")
                require(all(isinstance(row, dict) for row in doc[key]), f"invalid {key} records")
            check_data(doc, catalogs)
        checked(f"assets/data/{stem}.json", data)
    def audio(p):
        with p.open("rb") as stream:
            require(stream.read(4) == b"OggS" and 4 < p.stat().st_size <= 64_000, "invalid Ogg size/header")
    for name in SOUNDS:
        checked(f"assets/audio/{name}.ogg", audio)
    for pattern in ("tools/mega_island/*.py", "tools/interact_assets/*.py", "assets/data/mega_*.json",
                    "src/world_interact/*.rs", "docs/MEGA_ISLAND_GUIDE.md"):
        for path in ROOT.glob(pattern):
            checked(path.relative_to(ROOT), lambda p: privacy(p.read_text(encoding="utf-8")))
    total = {key: sum(m[key] for m in models.values()) for key in ("triangles", "vertices", "bytes")}
    return dict(passed=not errors, models=models, total=total, interact_bytes=interact_bytes,
                warnings=warnings, errors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-partial", action="store_true", help="warn on missing assets")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    args = parser.parse_args()
    report = audit(args.allow_partial)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for name, row in [*report["models"].items(), ("TOTAL", report["total"])]:
            print(f"{name}: {row['triangles']:,} triangles, {row['vertices']:,} vertices, {row['bytes']:,} bytes")
        for kind in ("warnings", "errors"):
            for msg in report[kind]:
                print(f"{kind[:-1].upper()}  {msg}")
        print("PASS" if report["passed"] else "FAIL")
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
