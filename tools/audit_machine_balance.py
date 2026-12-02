#!/usr/bin/env python3
"""Audit steady machine stats for stacks of Spectrum Crest (all-up) patches."""
import argparse
import json
import math
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "assets" / "data"
LEVELS = (0, 5, 20)
JELLY = "mr_flying_jelly_bean"


def load(name):
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def clamp(value, low, high):
    if not math.isfinite(value):
        raise ValueError(f"nonfinite stat {value}")
    return min(max(value, low), high)


def stats(machine, rider, tiers):
    mod = rider["stat_modifiers"]
    speed = machine["max_speed"] * mod["speed_mult"] + 2 * tiers
    cruise = machine["cruise_speed"] * mod["speed_mult"]
    if min(cruise, speed) < 0 or not 0 < machine["gravity"] < math.inf:
        raise ValueError("invalid ground speed or gravity")
    speed = clamp(speed, 1, 300)
    cruise = clamp(cruise, 1, speed)
    boost = clamp(machine["boost_impulse"] * mod["boost_mult"] + 1.5 * tiers, 0, 150)
    turn = clamp(machine["turn_rate"] * mod["turn_mult"] + 0.12 * tiers, 0.1, 15)
    defaults = {"glider": 9.5, "soarer": 8.0, "heavy": 2.2, "drift_boost": 3.0,
                "sprinter": 3.4, "top_speed": 4.2, "handling": 5.0}
    glide = machine.get("max_glide_secs", defaults.get(machine["archetype"], 5.5))
    cap = machine.get("glide_lift_cap_ratio", 0.80)
    if not 0 < glide <= 14 or not 0 <= cap < 0.96:
        raise ValueError(f"invalid glide duration {glide} or lift cap {cap}")
    # Mirror derive_flight_tuning using effective lift and collected glide bonus.
    bonus = 0.8 * tiers
    lift = clamp(machine["glide_lift"] * mod["glide_mult"] + bonus, 0, 80)
    efficiency = clamp(lift / clamp(machine["gravity"], 1, 150), 0, 1)
    glide = min(14.0, glide + 0.4 * (efficiency - 0.5) + math.sqrt(bonus))
    if not 0 < glide <= 14:
        raise ValueError(f"invalid effective glide duration {glide}")
    return cruise * 3.6, speed * 3.6, boost, turn, glide


def audit(markdown):
    machines = load("machines")["machines"]
    riders = load("characters")["characters"]
    patches = {p["id"]: p for p in load("items")["stat_patches"]}
    crest = patches["all_up"]
    if crest["stat"] != "all" or not crest["delta"] > 0:
        raise ValueError("expected a positive all_up patch")
    if (len(machines), len(riders)) != (8, 7) or (
        len({m["id"] for m in machines}), len({r["id"] for r in riders})
    ) != (8, 7):
        raise ValueError("expected eight distinct machines and seven distinct riders")
    if markdown:
        print("| Patches | Machine | Rider | Cruise km/h | Max km/h | Boost impulse | Turn rad/s | Glide s |")
        print("|---:|---|---|---:|---:|---:|---:|---:|")
    for level in LEVELS:
        rows = {}
        for m in machines:
            for r in riders:
                key = m["id"], r["id"]
                try:
                    rows[key] = stats(m, r, level * crest["delta"])
                except ValueError as error:
                    raise ValueError(f"{key}, {level} patches: {error}") from error
                if markdown:
                    values = " | ".join(f"{x:.2f}" for x in rows[key])
                    print(f"| {level} | {m['name']} | {r['name']} | {values} |")
        for r in riders:
            rid = r["id"]
            dart = rows["shadow_dart", rid][1]
            if dart <= max(260, *(v[1] for (mid, rider), v in rows.items()
                                  if rider == rid and mid != "shadow_dart")):
                raise ValueError(f"Shadow Dart loses speed crown for {rid} at {level} patches")
        # Total heading change available over one full glide, including air steering.
        def heading(row):
            return row[3] * 0.65 * row[4]

        chariot = rows["sky_chariot", JELLY]
        rank = 1 + sum(heading(v) > heading(chariot) for v in rows.values())
        if rank > len(rows) // 4 or chariot[4] >= rows["zephyr_wing", JELLY][4]:
            raise ValueError(f"glide specialization fails at {level} patches (agility rank {rank})")
        print(f"{level} patches: 56 combinations, Shadow Dart peak "
              f"{max(v[1] for (mid, _), v in rows.items() if mid == 'shadow_dart'):.2f} km/h, "
              f"Sky Chariot + Jelly Bean agility rank {rank}/56", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markdown", action="store_true", help="print all 168 rows")
    try:
        audit(parser.parse_args().markdown)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        sys.exit(f"Balance audit failed: {exc}")
