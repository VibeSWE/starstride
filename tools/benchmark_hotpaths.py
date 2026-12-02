"""Deterministic CPU workload models and a GLB inventory. Standard library only."""

import json
import math
import random
import statistics
import struct
import time
from collections import defaultdict
from pathlib import Path


def collisions():
    rng = random.Random(2026)
    circles = [(rng.uniform(-500, 500), rng.uniform(-500, 500), rng.uniform(2, 12))
               for _ in range(200)]
    probes = [(rng.uniform(-500, 500), rng.uniform(-500, 500)) for _ in range(10000)]
    grid = defaultdict(list)
    for i, (x, z, radius) in enumerate(circles):
        for cx in range(math.floor((x-radius)/48), math.floor((x+radius)/48)+1):
            for cz in range(math.floor((z-radius)/48), math.floor((z+radius)/48)+1):
                grid[cx, cz].append(i)

    def run(indexed):
        results = []
        checks = 0
        all_ids = range(len(circles))
        for x, z in probes:
            ids = grid.get((math.floor(x/48), math.floor(z/48)), ()) if indexed else all_ids
            checks += len(ids)
            hits = []
            for i in ids:
                ox, oz, r = circles[i]
                if (x-ox)**2 + (z-oz)**2 <= r*r:
                    hits.append(i)
            results.append(hits)
        return results, checks

    reference = None
    for indexed in (False, True):
        times = []
        for _ in range(3):
            start = time.perf_counter()
            result, checks = run(indexed)
            times.append((time.perf_counter()-start)*1000)
        if reference is not None and result != reference:
            raise ValueError("grid disagrees with exhaustive collision queries")
        reference = result
        print(f"{'grid' if indexed else 'brute'}: {checks:,} tests, "
              f"{statistics.median(times):.2f} ms")


def terrain():
    for speed in (4, 12, 30):
        slots = [None]*256
        hits = 0
        for frame in range(3600):
            t = frame/60
            # Constant-speed circle, gentle vertical bob, one ground probe/frame.
            x = math.floor(2*50*math.sin(speed*t/50))
            z = math.floor(2*50*math.cos(speed*t/50))
            y = 3 + math.sin(t)
            band = 1 if y > 120 else 2 if y < -2 else 0
            key = (x, z, band)
            h = ((x*0x9E3779B1) ^ (z*0x85EBCA77) ^ (band*0xC2B2AE3D)) & 0xffffffff
            h = ((h ^ (h >> 15))*0x2C1B3C6D) & 0xffffffff
            slot = (h ^ (h >> 12)) & 255
            hits += slots[slot] == key
            slots[slot] = key
        print(f"terrain {speed} m/s: {hits}/3600 hits ({hits/36:.1f}%)")


def hud():
    previous = None
    calls = [0, 0]
    for frame in range(3600):
        value = round(70 + 12*math.sin(frame/180))
        format(value, "03d")
        calls[0] += 1
        if frame % 3 == 0 and previous != value:
            format(value, "03d")
            calls[1] += 1
            previous = value
    print(f"HUD speed formats: {calls[0]} -> {calls[1]} ({1-calls[1]/calls[0]:.1%} fewer)")


def assets():
    root = Path(__file__).resolve().parents[1] / "assets/models"
    files = sorted(root.rglob("*.glb"))
    if not files:
        raise ValueError("no GLBs found")
    size = draws = triangles = 0
    largest = (0, "")
    for path in files:
        with path.open("rb") as stream:
            magic, version, length, chunk, kind = struct.unpack("<4sIII4s", stream.read(20))
            if (magic, version, kind) != (b"glTF", 2, b"JSON") or length != path.stat().st_size:
                raise ValueError(f"invalid GLB header in {path.name}")
            doc = json.loads(stream.read(chunk))
        size += length
        largest = max(largest, (length, path.name))
        nodes = list(doc["scenes"][0].get("nodes", []))
        while nodes:
            node = doc["nodes"][nodes.pop()]
            nodes.extend(node.get("children", []))
            if "mesh" not in node:
                continue
            for primitive in doc["meshes"][node["mesh"]]["primitives"]:
                accessor = primitive.get("indices", primitive["attributes"]["POSITION"])
                n = doc["accessors"][accessor]["count"]
                mode = primitive.get("mode", 4)
                draws += 1
                if mode == 4:
                    triangles += n//3
                elif mode in (5, 6):
                    triangles += max(0, n-2)
    print(f"{len(files)} GLBs, {size:,} bytes; scene 0 across catalog: "
          f"{draws:,} primitive draws, {triangles:,} triangles")
    print(f"largest: {largest[1]} ({largest[0]:,} bytes)")


if __name__ == "__main__":
    collisions()
    terrain()
    hud()
    assets()
