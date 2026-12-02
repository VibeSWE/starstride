#!/usr/bin/env python3
"""Audit Starstride feel tuning, obstacle clearance, compact effects and WASM safety."""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from validate_all_assets import decode, require
from validate_animations import audio, effect
from validate_mega_island import FAILURES, finite, privacy

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "assets/data"
MODULES = "drift wall_collision rail_feel flight_assist touchdown_feedback input_conditioning perf_cache camera_feel"
DOCS = "DRIFT_RAILS_COLLISION_DESIGN PERF_AND_FRAME_PACING BILATERAL_RIG_SPLIT_REPORT"


def vector(values, count):
    require(isinstance(values, list) and len(values) == count and all(map(finite, values)),
            "invalid coordinates")
    return values


def protected(track):
    yield "spawn", vector(track["spawn"], 3), [0] * 3
    for group in ("boost_pads", "ramps"):
        for i, row in enumerate(track[group]):
            size = vector(row["size"], 3)
            require(min(size) > 0, "invalid track feature dimensions")
            yield f"{group}[{i}]", vector(row["position"], 3), [s / 2 for s in size]
    for rail in track["rails"]:
        for i, point in enumerate(rail["points"]):
            yield f"{rail['id']}[{i}]", vector(point, 3), [0] * 3


def capsule_hits(a, b, radius, low, high):
    # Clip the segment to each of the two side strips of the rounded rectangle.
    dx, dz = b[0] - a[0], b[1] - a[1]
    for ex, ez in ((radius, 0), (0, radius)):
        start, end = 0.0, 1.0
        for origin, delta, lo, hi, extra in zip(a, (dx, dz), low, high, (ex, ez)):
            if delta == 0:
                if not lo - extra <= origin <= hi + extra:
                    break
            else:
                near, far = sorted(((lo-extra-origin)/delta, (hi+extra-origin)/delta))
                start, end = max(start, near), min(end, far)
        else:
            if start <= end:
                return True
    # The remaining regions are the four circular corners.
    length2 = dx*dx + dz*dz
    for x in (low[0], high[0]):
        for z in (low[1], high[1]):
            t = max(0, min(1, ((x-a[0])*dx + (z-a[1])*dz)/length2)) if length2 else 0
            if math.hypot(x-a[0]-t*dx, z-a[1]-t*dz) <= radius:
                return True
    return False


def obstacle(row, features):
    for key in ("bounciness", "wall_slide_grip"):
        require(finite(row[key]), f"invalid {key}")
    kind = row["kind"]
    if kind == "box":
        lo, hi = vector(row["min"], 3), vector(row["max"], 3)
        require(all(x < y for x, y in zip(lo, hi)), "invalid box bounds")
    else:
        require(kind in ("wall", "cylinder"), "unknown obstacle kind")
        ymin, ymax = row["y_min"], row["y_max"]
        require(finite(ymin) and finite(ymax) and ymin < ymax, "invalid vertical bounds")
        if kind == "wall":
            a, b = vector(row["a_xz"], 2), vector(row["b_xz"], 2)
            require(a != b, "degenerate wall")
            radius = row["half_thickness"]
        else:
            a = b = vector(row["center_xz"], 2)
            radius = row["radius"]
        require(finite(radius) and radius > 0, "invalid thickness or radius")
    for label, center, half in features:
        low = [c-h for c, h in zip(center, half)]
        high = [c+h for c, h in zip(center, half)]
        if kind == "box":
            hit = all(l <= h2 and l2 <= h for l, h, l2, h2 in zip(lo, hi, low, high))
        else:
            hit = low[1] <= ymax and ymin <= high[1] and capsule_hits(
                a, b, radius, low[::2], high[::2])
        require(not hit, f"{row['id']} overlaps {label}")


SHARED_OBSTACLE_ALIAS = {"sunport_free_run": "sunport_city"}


def obstacles(path):
    tracks = decode((DATA / "tracks.json").read_bytes())["tracks"]
    groups = decode(path.read_bytes())["tracks"]
    by_group = {g["track_id"]: g["obstacles"] for g in groups}
    refs = {t["id"]: list(protected(t)) for t in tracks}
    expected_groups = {SHARED_OBSTACLE_ALIAS.get(tid, tid) for tid in refs}
    require(len(groups) == len(expected_groups) and set(by_group) == expected_groups,
            "expected obstacle groups for every unique track geometry")
    for tid, features in refs.items():
        group_id = SHARED_OBSTACLE_ALIAS.get(tid, tid)
        rows = by_group[group_id]
        require(isinstance(rows, list) and rows, f"empty obstacles for {group_id}")
        for row in rows:
            obstacle(row, features)


def tuning(path):
    data = decode(path.read_bytes())
    machines = decode((DATA / "machines.json").read_bytes())["machines"]
    profiles = data["archetype_drift_profiles"]
    require(len(profiles) == 8 and set(profiles) == {m["archetype"] for m in machines},
            "expected all eight machine archetypes")
    fields = set("grip_cruise grip_drift slide_drag drift_charge_bonus boost_snap_align max_slip_deg countersteer_bite".split())
    for name, profile in profiles.items():
        require(fields <= profile.keys(), f"incomplete profile {name}")
    groups = "input_conditioning rail_feel wall_collision flight_assist performance_budgets".split()
    for row in [*profiles.values(), *(data[g] for g in groups)]:
        require(isinstance(row, dict) and row, "empty tuning group")
        for key, value in row.items():
            require(finite(value) and value > 0, f"{key} must be finite and positive")
            if key.endswith("_deg"):
                require(value <= 180, f"{key} exceeds 180 degrees")
            if key in ("boost_snap_align", "countersteer_bite", "glancing_speed_retention"):
                require(value <= 1, f"{key} exceeds one")
    require(data["input_conditioning"]["pad_deadzone"] < 1, "invalid deadzone")
    require(data["flight_assist"]["perfect_align_deg"] < data["flight_assist"]["nose_bonk_deg"],
            "invalid touchdown angle range")


def sound(path):
    require(path.stat().st_size <= 30_000, "exceeds 30 KB")
    audio(path)
    raw = path.read_bytes()
    pos = 0
    while pos < len(raw):
        require(len(raw)-pos >= 27 and raw[pos:pos+5] == b"OggS\0", "invalid Ogg page")
        end = pos + 27 + raw[pos+26]
        require(end <= len(raw), "truncated Ogg segment table")
        pos = end + sum(raw[pos+27:end])
        require(pos <= len(raw), "truncated Ogg payload")


GUARD = re.compile(r'#\s*\[\s*cfg\s*\(\s*not\s*\(\s*target_arch\s*=\s*"wasm32"\s*\)\s*\)\s*\]')
LEX = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', re.S)
API = re.compile(r'\bstd\s*::\s*(?:(?:fs|thread|net)\b|\{[^{};]*?\b(?:fs|thread|net)\b)')


def source(path):
    content = path.read_text(encoding="utf-8")
    privacy(content)
    if path.suffix != ".rs":
        return
    masked = LEX.sub(lambda m: " " * len(m[0]), content)
    guards = []
    for match in GUARD.finditer(content):
        if masked[match.start()] != "#":
            continue
        depth = 0
        for token in re.finditer(r"[{};]", masked[match.end():]):
            char = token[0]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            if depth == 0:
                guards.append((match.end(), match.end() + token.end()))
                break
    for match in API.finditer(masked):
        require(any(start <= match.start() < end for start, end in guards),
                f"unguarded native API on line {content.count(chr(10), 0, match.start()) + 1}")


def audit(partial):
    checks = [(DATA / "mega_obstacles.json", obstacles), (DATA / "drift_and_rails.json", tuning)]
    for name in "drift_sparks wall_scrape_sparks align_halo moving_platform_deck".split():
        checks.append((ROOT / f"assets/models/interact/{name}.glb", effect))
    for name in "drift_tire_scrape wall_scrape wall_slam rail_chain align_ready".split():
        checks.append((ROOT / f"assets/audio/{name}.ogg", sound))
    paths = [f"src/mechanics/{name}.rs" for name in MODULES.split()]
    paths.extend(["src/world_interact/mega_obstacles.rs", "src/game/schedule.rs"])
    paths.extend(f"docs/{name}.md" for name in DOCS.split())
    checks.extend((ROOT / name, source) for name in paths)
    errors, skipped = [], []
    for path, check in checks:
        label = str(path.relative_to(ROOT))
        if partial and not path.exists():
            skipped.append(label)
            continue
        try:
            check(path)
        except FAILURES as exc:
            detail = str(exc) if isinstance(exc, (KeyError, ValueError)) else type(exc).__name__
            errors.append(f"{label}: {detail}")
    return dict(ok=not errors, errors=errors, warnings=[], skipped=skipped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-partial", action="store_true", help="skip missing deliverables")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    args = parser.parse_args()
    report = audit(args.allow_partial)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for error in report["errors"]:
            print(error)
        print(f"Feel/perf audit {'passed' if report['ok'] else 'failed'} "
              f"({len(report['skipped'])} skipped)")
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
