"""Replay four deterministic handling fixtures and emit their measured outcomes."""

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HZ = 60
DT = 1 / HZ
# Drift grip, slide drag, carve charge bonus, snap alignment, slip limit (rad).
PROFILES = {
    "balanced": (7.5, 3.2, 1.10, .95, .60),
    "handling": (13, 6, 1.12, 1, .42),
    "drift_boost": (5.5, 2.5, 1.28, .97, .80),
    "heavy": (4, 1.4, 1, .88, .85),
    "top_speed": (4.4, 1.6, 1.05, .90, .80),
    "glider": (5, 1, 1.08, .92, .70),
    "soarer": (5.2, 1.1, 1.06, .92, .70),
    "sprinter": (7, 3, 1.15, .95, .60),
}


def hairpin(machine, surface):
    grip, drag, bonus, snap, limit = PROFILES[machine["archetype"]]
    traction = surface / math.sqrt(machine["weight"])
    speed = machine["cruise_speed"]
    nose = heading = peak = charge = width = 0.0
    full_frame = None
    for frame in range(1, 601):
        nose = min(math.pi, nose + .5 * machine["drift_turn_rate"] * DT)
        lateral = speed * math.sin(heading - nose) * math.exp(-grip * traction * DT)
        lateral = math.copysign(max(0, abs(lateral) - drag * traction * DT), lateral)
        slip = max(-limit, min(limit, math.asin(lateral / speed)))
        heading = nose + slip
        width += speed * math.sin(heading) * DT
        peak = max(peak, abs(slip))
        charge = min(1, charge + machine["charge_rate"] * bonus * DT)
        if charge == 1 and full_frame is None:
            full_frame = frame
        if nose == math.pi:
            break
    assert nose == math.pi and full_frame is not None
    exit_speed = min(machine["max_speed"], speed + charge * machine["boost_impulse"]
                     + .35 * snap * speed * abs(math.sin(slip)))
    return dict(peak_slip_deg=round(math.degrees(peak), 2),
                turn_radius_m=round(width / 2, 2),  # half the hairpin's lateral span
                drift_charge_s=round(full_frame * DT, 3),
                boost_snap_exit_kmh=round(exit_speed * 3.6, 2))


def wall(machine, angle):
    # Signed hull clearance to an infinite skyscraper face. Split the impact tick.
    clearance = 3.0
    speed = machine["cruise_speed"]
    normal = -speed * math.sin(math.radians(angle))
    tangent = speed * math.cos(math.radians(angle))
    hits = 0
    penetration = 0.0
    for _ in range(HZ):
        if normal < 0 and clearance + normal * DT <= 0:
            remaining = DT - clearance / -normal
            normal *= -(.16 + .20 * machine["weight"])
            tangent *= .97
            clearance = remaining * normal
            hits += 1
        else:
            clearance += normal * DT
        penetration = max(penetration, -clearance)
    assert hits == 1 and normal > 0 and penetration == 0
    # Mass cancels in the ratio of outgoing to incoming momentum magnitude.
    retention = math.hypot(normal, tangent) / speed
    return dict(incidence_deg=angle, momentum_retained=round(retention, 4),
                speed_retained=round(retention, 4), max_penetration_m=penetration)


def rails(machine):
    # Parallel segments with gaps and lateral offsets inside the magnet radius.
    segments = [(0, 50, .9), (54, 114, -.6), (118, 185, .5)]
    x, y, z, vertical = 0., 5., 0., 0.
    speed, cap = machine["cruise_speed"], 1.2 * machine["max_speed"]
    attached = None
    captures = []
    charge = cooldown = peak = 0.
    for frame in range(600):
        x += speed * DT
        if attached is None:
            cooldown = max(0, cooldown - DT)
            vertical -= machine["gravity"] * DT
            y += vertical * DT
            for index, (start, end, center) in enumerate(segments):
                if (start <= x <= end and vertical < 0 and cooldown == 0
                        and math.hypot(y, z - center) <= 2.5):
                    attached = index
                    captures.append(dict(rail=index + 1, frame=frame,
                                         multiplier=min(2., 1 + .25 * len(captures))))
                    y, z, vertical, charge = .35, center, 0., 0.
                    break
        else:
            speed = min(cap, speed + 14 * DT)
            charge = min(1, charge + machine["charge_rate"] * DT)
            if x >= segments[attached][1] - speed * DT:
                assert charge > .25
                speed = min(cap, speed + machine["boost_impulse"] * charge
                            * captures[-1]["multiplier"])
                captures[-1]["jump_speed_mps"] = round(speed, 2)
                attached, vertical, cooldown = None, 9., .45
        peak = max(peak, speed)
        assert 0 < speed <= cap
        if len(captures) == 3 and attached is None:
            break
    assert [entry["rail"] for entry in captures] == [1, 2, 3]
    assert [entry["multiplier"] for entry in captures] == [1, 1.25, 1.5]
    assert peak == cap
    return dict(captures=captures, peak_mps=peak, speed_cap_mps=cap)


def landing(machine):
    slope = math.radians(12)
    threshold = machine["stall_speed_ratio"] * machine["cruise_speed"]
    speed, pitch = threshold + 1, math.radians(8)
    x, y, vertical = 0., 30., 0.
    state = "Glide"
    events = {}
    for frame in range(1, 601):
        if state == "Glide":
            speed -= 2 * DT
            if speed < threshold:
                state = "Stalled"
                events[state] = frame
        elif state == "Stalled":
            pitch = max(-.65, pitch - 1.4 * DT)
            if pitch < -.4:
                events["stall_pitch_deg"] = round(math.degrees(pitch), 2)
                state = "RecoveryDive"
                events[state] = frame
        elif state == "RecoveryDive":
            speed -= machine["gravity"] * math.sin(pitch) * DT
            if speed > threshold * 1.2:
                state = "SpaceFastDrop"
                events[state] = frame
        else:
            pitch += (slope - pitch) * (1 - math.exp(-6 * DT))
        gravity = machine["gravity"]
        lift = machine["glide_lift"] if state == "Glide" else 0
        sink_limit = 22 if state == "SpaceFastDrop" else 14
        vertical = max(-sink_limit, vertical + (lift - gravity) * DT)
        x += speed * DT
        y += vertical * DT
        if y <= x * math.tan(slope):
            impact = speed * math.sin(slope) - vertical * math.cos(slope)
            error = abs(pitch - slope)
            grade = "Perfect" if error <= .21 and impact <= 30 and frame * DT >= .75 else "Hard"
            assert events["stall_pitch_deg"] < 0 and state == "SpaceFastDrop" and grade == "Perfect"
            return dict(events=events, slope_deg=12, landing_frame=frame,
                        pitch_error_deg=round(math.degrees(error), 2), grade=grade)
    raise AssertionError("Missed hillside touchdown")


def simulate():
    specs = json.loads((ROOT / "assets/data/machines.json").read_text())["machines"]
    machines = {spec["id"]: spec for spec in specs}
    assert len(machines) == 8
    turns = {}
    for name, grip in [("Road", 1.), ("Ice", .35)]:
        runs = {key: hairpin(spec, grip) for key, spec in machines.items()}
        assert runs["anvil_cruiser"]["turn_radius_m"] > runs["swerve_blade"]["turn_radius_m"]
        turbo = machines["turbo_wedge"]
        straight_time = math.ceil(HZ / turbo["charge_rate"]) * DT
        assert runs["turbo_wedge"]["drift_charge_s"] < straight_time
        turns[name] = dict(grip=grip, machines=runs)
    for key in machines:
        assert turns["Ice"]["machines"][key]["peak_slip_deg"] > turns["Road"]["machines"][key]["peak_slip_deg"]
    walls = {key: [wall(machines[key], angle) for angle in (20, 85)]
             for key in ("zephyr_wing", "anvil_cruiser")}
    assert all(pair[0]["speed_retained"] > .88 for pair in walls.values())
    assert walls["anvil_cruiser"][1]["momentum_retained"] > walls["zephyr_wing"][1]["momentum_retained"]
    return dict(hz=HZ, hairpins=turns, walls=walls, rail_chain=rails(machines["comet_star"]),
                hillside_landing=landing(machines["zephyr_wing"]))


if __name__ == "__main__":
    trace = simulate()
    (ROOT / "docs/drift_wall_trace.json").write_text(json.dumps(trace, indent=2, allow_nan=False) + "\n")
