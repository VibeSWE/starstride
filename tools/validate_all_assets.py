#!/usr/bin/env python3
"""Audit Starstride's downloadable assets. Budgets use decimal MB."""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import struct
import sys

ASSETS = Path(__file__).resolve().parents[1] / "assets"
BANNED = {"KHR_draco_mesh_compression", "EXT_meshopt_compression",
          "KHR_mesh_quantization", "KHR_texture_basisu"}
PRIVATE = re.compile(r"/(?:home|Users)/|(?<![A-Za-z])[A-Z]:[\\/]|\blocalhost\b|"
                     r"\b[\w-]+\.(?:local|lan|internal|home\.arpa|ts\.net)\b|"
                     r"(?:https?|file)://[a-z][\w-]*(?=[:/]|$)", re.I)
GROUPS = {"machines": ["machines"], "characters": ["characters"], "tracks": ["tracks"],
          "items": ["abilities", "boxes", "stat_patches"], "biomes": ["biomes"]}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def natural(value):
    require(type(value) is int and value >= 0, "expected nonnegative integer")
    return value


def entry(sequence, index):
    return sequence[natural(index)]


def decode(raw):
    def invalid(_):
        raise ValueError("invalid JSON numeric constant")
    return json.loads(raw.decode("utf-8"), parse_constant=invalid)


def strings(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from strings(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from strings(value)
    elif isinstance(obj, str):
        yield obj


def chunks(raw):
    magic, version, size = struct.unpack_from("<4sII", raw)
    require((magic, version, size) == (b"glTF", 2, len(raw)), "invalid GLB header")
    pos = 12
    result = []
    while pos < size:
        length, kind = struct.unpack_from("<I4s", raw, pos)
        pos += 8
        require(length % 4 == 0 and pos + length <= size, "invalid chunk length")
        result.append((kind, memoryview(raw)[pos:pos + length]))
        pos += length
    require(result and result[0][0] == b"JSON", "missing first JSON chunk")
    require(len(result) >= 2 and result[1][0] == b"BIN\0", "missing second BIN chunk")
    require(all(k not in (b"JSON", b"BIN\0") for k, _ in result[2:]), "duplicate chunk")
    return decode(result[0][1].tobytes()), result[1][1]


def triangles(raw):
    doc, binary = chunks(raw)
    require(doc["asset"]["version"] == "2.0", "invalid glTF version")
    for value in strings(doc):
        require(value not in BANNED, "unsupported glTF extension")
        require(not PRIVATE.search(value), "private path or hostname in metadata")
    for image in doc.get("images", []):
        require("uri" not in image or image["uri"].startswith("data:"), "external image URI")
    buffer, = doc["buffers"]
    length = natural(buffer["byteLength"])
    require("uri" not in buffer and 0 <= len(binary) - length <= 3, "invalid BIN buffer")

    def rows(view_id, offset, count, fmt):
        view = entry(doc["bufferViews"], view_id)
        base = natural(view.get("byteOffset", 0))
        end = base + natural(view["byteLength"])
        start = base + natural(offset)
        row = struct.Struct("<" + fmt)
        stride = natural(view.get("byteStride", row.size))
        require(view["buffer"] == 0 and end <= length and stride >= row.size
                and start + (count - 1) * stride + row.size <= end, "invalid accessor range")
        return [row.unpack_from(binary, start + i * stride) for i in range(count)]

    @lru_cache(None)
    def accessor(index, positions):
        acc = entry(doc["accessors"], index)
        count = natural(acc["count"])
        require(0 < count <= 5_000_000, "invalid or excessive accessor count")
        if positions:
            require((acc["type"], acc["componentType"]) == ("VEC3", 5126), "invalid POSITION type")
            fmt = "fff"
        else:
            require(acc["type"] == "SCALAR", "invalid index type")
            fmt = {5121: "B", 5123: "H", 5125: "I"}[acc["componentType"]]
        if "bufferView" in acc:
            values = rows(acc["bufferView"], acc.get("byteOffset", 0), count, fmt)
        else:
            values = [(0,) * len(fmt)] * count
        if "sparse" in acc:
            sparse = acc["sparse"]
            n = natural(sparse["count"])
            require(0 < n <= count, "invalid sparse count")
            ids, data = sparse["indices"], sparse["values"]
            keys = rows(ids["bufferView"], ids.get("byteOffset", 0), n,
                        {5121: "B", 5123: "H", 5125: "I"}[ids["componentType"]])
            replacements = rows(data["bufferView"], data.get("byteOffset", 0), n, fmt)
            previous = -1
            for (key,), val in zip(keys, replacements):
                require(previous < key < count, "invalid sparse index")
                values[key] = val
                previous = key
        if positions:
            low, high = acc["min"], acc["max"]
            require(len(low) == len(high) == 3, "invalid POSITION bounds")
            for axis in range(3):
                coords = [v[axis] for v in values]
                require(all(map(math.isfinite, coords)), "nonfinite POSITION")
                for actual, expected in ((min(coords), low[axis]), (max(coords), high[axis])):
                    require(type(expected) in (float, int) and math.isfinite(expected)
                            and math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-7),
                            "POSITION bounds disagree with vertices")
            return count
        return count, max(v[0] for v in values)

    meshes = []
    for mesh in doc["meshes"]:
        total = 0
        for prim in mesh["primitives"]:
            count = accessor(prim["attributes"]["POSITION"], True)
            if "indices" in prim:
                n, maximum = accessor(prim["indices"], False)
                require(maximum < count, "index exceeds POSITION count")
                count = n
            mode = natural(prim.get("mode", 4))
            require(mode <= 6, "invalid primitive mode")
            if mode == 4:
                require(count % 3 == 0, "incomplete triangle list")
                total += count // 3
            elif mode in (5, 6):
                require(count >= 3, "empty triangle strip/fan")
                total += count - 2
        meshes.append(total)

    seen = set()
    total = 0
    pending = list(doc["scenes"][0]["nodes"])
    while pending:
        index = pending.pop()
        node = entry(doc["nodes"], index)
        require(index not in seen, "repeated scene node or cycle")
        seen.add(index)
        pending.extend(node.get("children", []))
        if "mesh" in node:
            total += entry(meshes, node["mesh"])
    require(total > 0, "scene 0 contains no triangles")
    return total


def audit():
    errors, warnings = [], []
    categories = defaultdict(Counter)
    records = defaultdict(list)
    ids = defaultdict(set)
    json_files = sorted((ASSETS / "data").glob("*.json"))
    for name in GROUPS.keys() - {"biomes"} - {p.stem for p in json_files}:
        errors.append(f"data/{name}.json missing")

    failures = (ValueError, KeyError, TypeError, IndexError, AttributeError,
                OverflowError, RecursionError, OSError, struct.error)
    def issue(path, exc):
        detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        errors.append(f"{path.relative_to(ASSETS)}: {detail}")

    for path in json_files:
        try:
            doc = decode(path.read_bytes())
            groups = GROUPS.get(path.stem, [])
            if path.stem == "biomes" and "updrafts" in doc:
                groups = [*groups, "updrafts"]
            for group in groups:
                require(isinstance(doc[group], list), f"invalid {group} array")
                for record in doc[group]:
                    key = record["id"]
                    require(isinstance(key, str) and key.strip() and key not in ids[group],
                            f"missing or duplicate {group} id")
                    ids[group].add(key)
                    records[group].append((path, record))
        except failures as exc:
            issue(path, exc)

    for group, rows in records.items():
        for path, row in rows:
            try:
                if group not in ("biomes", "updrafts") or "model" in row:
                    model = Path(row["model"])
                    require(model.parts[:1] == ("models",) and ".." not in model.parts
                            and model.suffix == ".glb" and (ASSETS / model).is_file(),
                            "invalid or missing model")
                if group == "machines":
                    icon = ASSETS / "ui" / "garage" / (row["id"] + ".png")
                    with icon.open("rb") as stream:
                        header = stream.read(24)
                    require(header.startswith(b"\x89PNG\r\n\x1a\n") and
                            header[16:24] == struct.pack(">II", 168, 112),
                            "expected a 168 x 112 garage thumbnail")
                if group == "characters":
                    require(row["favorite_machine"] in ids["machines"], "unknown favorite machine")
                if group == "biomes":
                    for neighbor in row.get("connected_biomes", []):
                        require(neighbor in ids["biomes"], "unknown connected biome")
                if group == "boxes":
                    require(row["loot_table"] in ("stat_patch", "active_item", "ability", "jackpot"),
                            "unknown loot table")
                if group == "tracks":
                    for spawn in row.get("item_spawns", []):
                        require(spawn["category"] in ("patch", "box", "ability", "machine_pad"),
                                "unknown spawn category")
            except failures as exc:
                issue(path, ValueError(f"{group}/{row['id']}: {exc}"))

    models = ASSETS / "models"
    deck = models / "garage" / "service_deck.glb"
    if not deck.is_file():
        issue(deck, ValueError("missing garage service deck"))
    for path in sorted(models.rglob("*")):
        if not path.is_file():
            continue
        category = path.relative_to(models).parts[0] if path.parent != models else "(root)"
        stats = categories[category]
        try:
            size = path.stat().st_size
            stats["bytes"] += size
            if path.suffix.lower() != ".glb":
                continue
            stats["glbs"] += 1
            label = path.relative_to(ASSETS)
            if category in ("tracks", "biomes") and size > 1_500_000:
                warnings.append(f"{label}: exceeds 1.5 MB")
            require(size <= 5_000_000, "exceeds 5 MB")
            stats["triangles"] += triangles(path.read_bytes())
        except failures as exc:
            issue(path, exc)
    total = {k: sum(row[k] for row in categories.values()) for k in ("bytes", "triangles", "glbs")}
    if total["bytes"] > 20_000_000:
        errors.append("models directory exceeds 20 MB")
    audio = sorted(p for p in (ASSETS / "audio").rglob("*") if p.suffix.lower() == ".ogg")
    for path in audio:
        try:
            with path.open("rb") as stream:
                require(stream.read(4) == b"OggS", "invalid OggS header")
        except failures as exc:
            issue(path, exc)
    return dict(passed=not errors, json_files=len(json_files), ogg_files=len(audio),
                categories={k: {field: v[field] for field in total} for k, v in categories.items()},
                total=total, warnings=warnings, errors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    args = parser.parse_args()
    report = audit()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{'Category':<16} {'GLBs':>6} {'Scene 0 tris':>14} {'Model bytes':>14}")
        for name, stats in [*sorted(report["categories"].items()), ("TOTAL", report["total"])]:
            print(f"{name:<16} {stats['glbs']:>6} {stats['triangles']:>14,} {stats['bytes']:>14,}")
        for kind in ("warnings", "errors"):
            for message in report[kind]:
                print(f"{kind[:-1].upper()}  {message}")
        print(f"{'PASS' if report['passed'] else 'FAIL'} | {report['json_files']} JSON | "
              f"{report['ogg_files']} Ogg | {len(report['errors'])} errors | "
              f"{len(report['warnings'])} warnings")
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
