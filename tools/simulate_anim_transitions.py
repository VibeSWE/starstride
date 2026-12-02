"""Replay a fixed-step reference animation model and write its transition trace."""

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HZ = 60
ORDER = """idle_hover cruise_glide drift_carve charge_crouch boost_snap ramp_takeoff
soar_flight dive_tuck low_lift_flutter stall_wobble landing_impact rail_grind_surf
quick_spin_twirl cannon_ballistic signature_flourish""".split()
PRIORITY = """cannon_ballistic quick_spin_twirl rail_grind_surf signature_flourish
landing_impact ramp_takeoff stall_wobble low_lift_flutter dive_tuck soar_flight
boost_snap charge_crouch drift_carve cruise_glide idle_hover""".split()


def inputs(frame):
    # Alternate either side of cruise/drift entry after entering the exit band.
    speed = 14 if frame >= 96 else 0
    if 48 <= frame < 96:
        speed = 2.1 if frame % 2 == 0 else 1.9
    return {
        "speed": speed,
        "held": 96 <= frame < 192,
        "steer": (0.46 if frame % 2 == 0 else 0.44) if frame < 144 else 0,
        "charge": 0.8 if 144 <= frame < 192 else 0,
        "boost": 192 <= frame < 240,
        "air": 240 <= frame < 480,
        "rising": 240 <= frame < 288,
        "dive": 336 <= frame < 384,
        "low": 384 <= frame < 480,
        "stall": 432 <= frame < 480,
        "touchdown": frame == 480,
        "rail": 486 <= frame < 576,
        "spin": 576 <= frame < 624,
        "cannon": 624 <= frame < 672,
        "signature": frame >= 672,
    }


def target(frame, current):
    i = inputs(frame)
    steer = i.get("steer", 0)
    held = i.get("held")
    speed = i["speed"]
    for signal, state in zip(
        ("cannon", "spin", "rail", "signature", "touchdown", "rising", "stall",
         "low", "dive", "air", "boost"), PRIORITY
    ):
        if i.get(signal):
            return state
    if held and i["charge"] > 0.08 and steer < 0.45:
        return "charge_crouch"
    if held and speed > 5 and steer >= (0.35 if current == "drift_carve" else 0.45):
        return "drift_carve"
    if speed > (1.5 if current == "cruise_glide" else 2):
        return "cruise_glide"
    return "idle_hover"


def landing(pitch, airtime, impact):
    # Flat terrain and zero roll for both touchdown fixtures.
    if pitch < -0.35 or abs(pitch) > math.radians(32):
        return "nose_bonk", 0.58
    if airtime >= 0.75 and abs(pitch) <= 0.21 and impact <= 30:
        return "perfect_flat_landing", 1.12
    return ("hard", 0.82) if impact > 18 else ("clean", 1.0)


def simulate():
    tuning = {s["id"]: s for s in json.loads(
        (ROOT / "assets/data/animations.json").read_text()
    )["states"]}
    assert set(ORDER) == tuning.keys()
    state = previous = ORDER[0]
    start = airborne_frames = 0
    value, velocity = 1.0, 0.0
    peak_velocity = 0.0
    timeline, grades, alphas, positions = [], [], [], []
    for frame in range(720):
        desired = target(frame, state)
        elapsed = (frame - start) / HZ
        if desired != state and (
            elapsed >= tuning[state]["min_hold_secs"]
            or PRIORITY.index(desired) < PRIORITY.index(state)
            or desired in ("ramp_takeoff", "quick_spin_twirl", "cannon_ballistic")
        ):
            previous, state, start = state, desired, frame
        if frame == start:
            timeline.append(dict(frame=frame, seconds=round(frame / HZ, 3), state=state))
        if inputs(frame).get("air"):
            airborne_frames += 1
        if inputs(frame).get("touchdown"):
            assert state == "landing_impact"
            for pitch, expected in [(0.0, "perfect_flat_landing"), (-0.6, "nose_bonk")]:
                grade, multiplier = landing(pitch, airborne_frames / HZ, 12)
                assert grade == expected
                grades.append(dict(frame=frame, pitch_rad=pitch, grade=grade,
                                   speed_multiplier=multiplier))
        progress = min(1, (frame - start) / HZ / tuning[state]["blend_in_secs"])
        alpha = 1.0 if previous == state else progress**2 * (3 - 2 * progress)
        assert 0 <= alpha <= 1, (frame, alpha)
        alphas.append(alpha)
        y0, y1 = (tuning[s]["squash_scale"][1] for s in (previous, state))
        goal = y0 + alpha * (y1 - y0)
        for _ in range(2):  # Semi-implicit Euler at 120 Hz.
            velocity += (100 * (goal - value) - 16 * velocity) / 120
            value += velocity / 120
            assert math.isfinite(value) and 0.4 <= value <= 1.6, (frame, value)
            assert math.isfinite(velocity) and abs(velocity) <= 8, (frame, velocity)
            positions.append(value)
            peak_velocity = max(peak_velocity, abs(velocity))
    assert [entry["state"] for entry in timeline] == ORDER
    assert len(grades) == 2
    starts = [entry["frame"] for entry in timeline] + [720]
    shortest = min(b - a for a, b in zip(starts, starts[1:]))
    assert shortest > 1
    return dict(hz=HZ, steps=720, seconds=12, states_visited=len(timeline),
                shortest_state_frames=shortest, blend_alpha_range=[min(alphas), max(alphas)],
                squash_y_range=[round(f(positions), 5) for f in (min, max)],
                peak_abs_squash_velocity=round(peak_velocity, 5),
                landing_branches=grades, timeline=timeline)


if __name__ == "__main__":
    trace = simulate()
    path = ROOT / "docs/animation_state_trace.json"
    path.write_text(json.dumps(trace, indent=2, allow_nan=False) + "\n")
