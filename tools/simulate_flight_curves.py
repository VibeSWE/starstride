"""Generate deterministic 60 Hz free-flight benchmarks from the machine roster."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DT = 1 / 60
# Endurance (s), sustained lift cap (fraction of gravity).
DEFAULTS = {
    "balanced": (5.5, 0.8, 0.54),
    "glider": (9.5, 0.93, 0.44),
    "drift_boost": (3.0, 0.65, 0.65),
    "heavy": (2.2, 0.56, 0.7),
    "top_speed": (4.2, 0.74, 0.62),
    "sprinter": (3.4, 0.68, 0.6),
    "handling": (5.0, 0.78, 0.52),
    "soarer": (8.0, 0.9, 0.48),
}
SCENARIOS = {
    "standard_ramp": (2, 0, 18, 1.0),
    "frostpeak_ski_jump": (63, 2, 22, 0.65),
    "sky_citadel_stress": (165, 2, 22, 1.0),
}
RANK = ("zephyr_wing", "sky_chariot", "comet_star", "anvil_cruiser")


def simulate(machine, scenario):
    height, floor, vy, pitch = SCENARIOS[scenario]
    default_secs, default_cap, default_stall = DEFAULTS[machine["archetype"]]
    endurance = machine.get("max_glide_secs", default_secs)
    cap = machine.get("glide_lift_cap_ratio", default_cap)
    patches = 25 if scenario == "sky_citadel_stress" and machine["id"] == "zephyr_wing" else 0
    if patches:
        endurance = min(14.0, endurance + patches)
        assert endurance == 14.0
    cruise, speed = machine["cruise_speed"], min(45.0, machine["max_speed"])
    stall_speed = machine.get("stall_speed", cruise * machine.get("stall_speed_ratio", default_stall))
    gravity = machine["gravity"]
    energy, distance = 1.0, 0.0
    for frame in range(60 * 120):
        energy = max(0.0, energy - DT / endurance * (1 + 0.45 * max(0, pitch)))
        t = min(1.0, energy / 0.28)
        taper = t * t * (3 - 2 * t)
        factor = min(1.8, max(0.2, speed / max(1, cruise)))
        raw_lift = (machine["glide_lift"] + patches) * factor * (0.45 + 0.55 * max(0, pitch))
        lift = min(raw_lift, gravity * cap) * taper
        sink = 14 if energy <= 0.05 or speed < stall_speed else 0
        vy = min(28, max(-35, vy + (lift - gravity - sink) * DT))
        speed = min(machine["max_speed"], max(cruise * 0.4, speed - pitch * 6.5 * DT))
        next_height = height + vy * DT
        if next_height <= floor:
            fraction = (height - floor) / (height - next_height)
            return {
                "landed": True,
                "airtime_s": round((frame + fraction) * DT, 4),
                "distance_m": round(distance + speed * DT * fraction, 4),
                "max_glide_secs": endurance,
                "glide_patches": patches,
            }
        height = next_height
        distance += speed * DT
    raise AssertionError(f"{machine['id']} failed to land in {scenario}")


def main():
    machines = json.loads((ROOT / "assets/data/machines.json").read_text())["machines"]
    results = {}
    for scenario in SCENARIOS:
        flights = {m["id"]: simulate(m, scenario) for m in machines}
        assert len(flights) == 8 and all(f["landed"] for f in flights.values())
        for metric in ("airtime_s", "distance_m"):
            values = [flights[key][metric] for key in RANK]
            assert all(a > b for a, b in zip(values, values[1:])), (scenario, metric, values)
        results[scenario] = flights
    report = {
        "frequency_hz": 60,
        "launch_horizontal_speed_mps": 45.0,
        "scenarios": {
            name: dict(zip(("start_y_m", "landing_y_m", "launch_vy_mps", "pitch"), setup),
                       flights=results[name])
            for name, setup in SCENARIOS.items()
        },
    }
    (ROOT / "docs/flight_benchmarks.json").write_text(json.dumps(report, indent=2) + "\n")
    print("| Machine | Cruise km/h | Max km/h | Ramp s | Ramp m | Ski-jump s | Ski-jump m |")
    print("|:---|---:|---:|---:|---:|---:|---:|")
    for m in machines:
        ramp = results["standard_ramp"][m["id"]]
        ski = results["frostpeak_ski_jump"][m["id"]]
        print(f"| {m['name']} | {3.6*m['cruise_speed']:.1f} | {3.6*m['max_speed']:.1f} "
              f"| {ramp['airtime_s']:.2f} | {ramp['distance_m']:.1f} "
              f"| {ski['airtime_s']:.2f} | {ski['distance_m']:.1f} |")


if __name__ == "__main__":
    main()
