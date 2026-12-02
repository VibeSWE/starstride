#!/usr/bin/env python3
"""Audit finite-flight tuning, speedometer assets, and newly added files."""
import argparse
import json
import os
import re
from pathlib import Path
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
from validate_all_assets import chunks, decode, require, strings
from validate_mega_island import privacy

ROOT = Path(__file__).resolve().parents[1]
LIMITS = {
    "max_glide_secs": (1.5, 12.0),
    "glide_lift_cap_ratio": (0.40, 0.95),
    "stall_speed_ratio": (0.35, 0.80),
}
ASSETS = {
    "assets/audio": (("glide_wind", "stall_warning", "speed_overdrive"), ".ogg", 45000, b"OggS"),
    "assets/ui": (("speedometer_dial", "wing_icon"), ".png", 64000, b"\x89PNG\r\n\x1a\n"),
    "assets/models/interact": (("glide_wind_rings", "stall_sparks"), ".glb", 120000, b"glTF"),
}


def machines(doc, missing):
    rows = doc["machines"]
    require(isinstance(rows, list) and rows, "expected a non-empty machines array")
    durations = {}
    seen = set()
    for row in rows:
        name = row["id"]
        require(isinstance(name, str) and name and name not in seen, "invalid or duplicate machine id")
        seen.add(name)
        for key, (low, high) in LIMITS.items():
            if key not in row:
                missing.append(f"machines.json: {name} missing {key}")
                continue
            value = row[key]
            require(type(value) in (float, int) and low <= value <= high,
                    f"{name}.{key} must be in [{low}, {high}]")
            if key == "max_glide_secs":
                durations[name] = value
    for glider in ("zephyr_wing", "sky_chariot"):
        for heavy in ("anvil_cruiser", "turbo_wedge"):
            require(glider in seen and heavy in seen, "missing required comparison machine")
            if glider in durations and heavy in durations:
                require(durations[glider] > durations[heavy], f"{glider} must outlast {heavy}")


def tuning(doc):
    cap = doc["flight"]["absolute_max_glide_secs"]
    require(type(cap) in (float, int) and 0 < cap <= 16, "invalid absolute_max_glide_secs")
    require(doc["speedometer_hud"]["kmh_per_mps"] == 3.6, "kmh_per_mps must equal 3.6")


def model(raw):
    doc, _ = chunks(raw)
    require(doc["asset"]["version"] == "2.0", "expected glTF 2.0")
    nodes = doc["nodes"]
    roots = doc["scenes"][0]["nodes"]
    require(isinstance(nodes, list) and isinstance(roots, list) and roots
            and all(type(i) is int and 0 <= i < len(nodes) for i in roots),
            "first scene must contain valid root nodes")
    for value in strings(doc):
        privacy(value)
        require(value not in {"KHR_draco_mesh_compression", "EXT_meshopt_compression",
                              "KHR_meshopt_compression"}, "compressed mesh")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)


def added_files():
    try:
        base = git("merge-base", "HEAD", "origin/main").decode().strip()
    except subprocess.CalledProcessError:
        base = "HEAD"
    paths = git("diff", "--no-renames", "--name-only", "--diff-filter=A", "-z", base)
    paths += git("ls-files", "--others", "--exclude-standard", "-z")
    return {os.fsdecode(name) for name in paths.split(b"\0") if name}


def audit(partial):
    errors, warnings = [], []
    missing = warnings if partial else errors
    catalogs = {"assets/data/machines.json", "assets/data/flight_tuning.json"}
    binaries = {f"{folder}/{name}{ext}": (limit, signature)
                for folder, (names, ext, limit, signature) in ASSETS.items() for name in names}
    try:
        added = added_files()
    except (OSError, subprocess.CalledProcessError):
        added = set()
        errors.append("could not enumerate newly added files with git")
    for name in sorted(catalogs | binaries.keys() | added):
        path = ROOT / name
        try:
            privacy(name)
            require(not path.is_symlink(), "unexpected symbolic link")
            if not path.exists():
                missing.append(f"{name}: missing file")
                continue
            if name in binaries:
                limit, signature = binaries[name]
                require(path.stat().st_size <= limit, f"exceeds {limit} bytes")
            raw = path.read_bytes()
            if b"\0" in raw:
                # Match embedded metadata without treating random compressed bytes as paths.
                for match in re.finditer(rb"[ -~]{6,}", raw):
                    privacy(match.group().decode("ascii"))
            else:
                privacy(raw.decode("utf-8", errors="replace"))
            if name in binaries:
                require(raw.startswith(signature) and len(raw) > len(signature), "invalid header or empty payload")
                if name.endswith(".glb"):
                    model(raw)
            elif name in catalogs:
                doc = decode(raw)
                for value in strings(doc):
                    privacy(value)
                if name.endswith("/machines.json"):
                    machines(doc, missing)
                else:
                    tuning(doc)
        except (ValueError, KeyError, IndexError, TypeError, OSError, struct.error, RecursionError) as exc:
            errors.append(f"{name}: {exc}")
    return {"passed": not errors, "warnings": warnings, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-partial", action="store_true", help="warn on absent assets and machine fields")
    parser.add_argument("--json", action="store_true", help="emit a JSON report")
    args = parser.parse_args()
    report = audit(args.allow_partial)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for kind in ("warnings", "errors"):
            for message in report[kind]:
                print(f"{kind[:-1].upper()}  {message}")
        print("PASS" if report["passed"] else "FAIL")
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
