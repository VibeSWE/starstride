#!/usr/bin/env python3
"""Audit Starstride animation tuning, rig bindings, effects, audio and source privacy."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from validate_all_assets import chunks, decode, require, strings, triangles
from validate_mega_island import FAILURES, finite, privacy

ROOT = Path(__file__).resolve().parents[1]
STATES = set("""idle_hover cruise_glide drift_carve charge_crouch boost_snap ramp_takeoff
soar_flight dive_tuck low_lift_flutter stall_wobble quick_spin_twirl rail_grind_surf
landing_impact cannon_ballistic signature_flourish""".split())
GRADES = ("perfect", "clean", "hard", "nose_bonk")
SPRINGS = ("headgear", "trailing", "flair")


def positive(row, key):
    value = row[key]
    require(finite(value) and value > 0, f"{key} must be finite and positive")
    return value


def animations(path):
    data = decode(path.read_bytes())
    states = data["states"]
    require(len(states) == len(STATES) and {s["id"] for s in states} == STATES,
            "expected exactly one entry for each of the 15 animation states")
    for state in states:
        positive(state, "blend_in_secs")
        scale = state["squash_scale"]
        require(isinstance(scale, list) and len(scale) == 3 and all(map(finite, scale)),
                f"{state['id']}: expected three finite squash scales")
    previous_angle = -1
    grades = data["landing_grades"]
    require(set(grades) == set(GRADES), "invalid landing grades")
    for name in GRADES:
        grade = grades[name]
        angle = positive(grade, "max_angle_deg")
        require(previous_angle < angle <= 180, f"{name}: invalid landing angle threshold")
        previous_angle = angle
        positive(grade, "speed_multiplier")
        positive(grade, "rebound_duration_secs")
    springs = data["springs"]
    require(set(springs) == set(SPRINGS), "invalid spring groups")
    for spring in springs.values():
        for key in ("stiffness", "damping", "clamp_abs"):
            positive(spring, key)


def read_rigs(path, group, key):
    rows = decode(path.read_bytes())[key]
    require(isinstance(rows, list) and rows, "empty rig roster")
    rigs = {}
    for row in rows:
        name = row["id"]
        require(re.fullmatch(r"[a-z0-9_]+", name) and name not in rigs, "invalid or duplicate rig ID")
        require(row["model"] == f"models/{group}/{name}.glb", f"{name}: model path mismatch")
        bindings = row["node_bindings"]
        require(isinstance(bindings, dict) and bindings, f"{name}: missing binding groups")
        names = set()
        for role, nodes in bindings.items():
            require(isinstance(nodes, list) and all(isinstance(n, str) and n for n in nodes),
                    f"{name}: invalid {role} bindings")
            names.update(nodes)
        require(names, f"{name}: no bound nodes")
        rigs[name] = names
    return rigs


def model(path, bindings):
    doc, _ = chunks(path.read_bytes())
    require(doc["asset"]["version"] == "2.0", "invalid glTF version")
    names = {node.get("name") for node in doc["nodes"]}
    missing = sorted(bindings - names)
    require(not missing, "missing bound nodes: " + ", ".join(missing))


def effect(path):
    require(path.stat().st_size <= 50_000, "exceeds 50 KB")
    raw = path.read_bytes()
    doc, _ = chunks(raw)
    require("KHR_meshopt_compression" not in strings(doc), "unsupported meshopt extension")
    require(triangles(raw) <= 600, "exceeds 600 triangles")


def audio(path):
    require(27 <= path.stat().st_size <= 40_000, "invalid Ogg size (40 KB maximum)")
    raw = path.read_bytes()
    require(raw.startswith(b"OggS\x00"), "invalid Ogg header")
    segments = raw[26]
    end = 27 + segments
    payload = sum(raw[27:end])
    require(payload > 0 and end + payload <= len(raw), "empty or truncated Ogg page")


def audit(partial):
    errors, warnings = [], []

    def checked(path, check, *args):
        label = path.relative_to(ROOT)
        try:
            return check(path, *args)
        except FileNotFoundError:
            (warnings if partial else errors).append(f"{label}: missing")
        except FAILURES as exc:
            detail = str(exc) if isinstance(exc, (ValueError, KeyError)) else type(exc).__name__
            errors.append(f"{label}: {detail}")

    assets = ROOT / "assets"
    data = assets / "data"
    checked(data / "animations.json", animations)
    for group, key in (("characters", "rigs"), ("machines", "machines")):
        roster = data / f"{group[:-1]}_rigs.json"
        rigs = checked(roster, read_rigs, group, key)
        folder = assets / "models" / group
        present = {p.stem for p in folder.glob("*.glb")}
        if rigs is not None:
            for name in sorted(present - rigs.keys()):
                errors.append(f"{roster.relative_to(ROOT)}: missing rig for {name}")
        for name in sorted(present | set(rigs or {})):
            checked(folder / f"{name}.glb", model, (rigs or {}).get(name, set()))
    for name in ("charge_sparks", "boost_cone", "landing_ring", "rail_sparks"):
        checked(assets / "models/interact" / f"{name}.glb", effect)
    for name in ("perfect_landing", "hard_bonk", "wing_flap", "charge_hum", "rail_spark"):
        checked(assets / "audio" / f"{name}.ogg", audio)
    paths = {ROOT / "tools/generate_anim_audio.py"}
    for pattern in ("src/animation/*.rs", "assets/data/*animations*", "assets/data/*rigs*",
                    "docs/ANIMATION_*.md"):
        paths.update(ROOT.glob(pattern))
    for path in sorted(paths):
        checked(path, lambda p: privacy(p.read_text(encoding="utf-8")))
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-partial", action="store_true", help="warn on missing files")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    args = parser.parse_args()
    report = audit(args.allow_partial)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for category in ("warnings", "errors"):
            for issue in report[category]:
                print(f"{category}: {issue}")
        print("Animation audit " + ("passed" if report["ok"] else "failed"))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
