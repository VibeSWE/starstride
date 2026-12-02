"""Expressive Kirby Air Ride-inspired Starstride animation math for Blender 5.2.

Zero-dependency pure Python 3 module that computes articulated local delta
transforms for all 16 key Starstride player animation states across all 7
riders and 8 machines, plus a 2-line Blender rig application helper.

Coordinate convention (matching Blender 5.2 glTF 2.0 imports of Starstride GLBs):
    * Right-handed Z-up: +X = right, +Y = forward (nose/face), +Z = up.
    * Pitch (rot_deg[0], about +X): +rx = nose up / lean back, -rx = nose down / lean forward.
    * Roll  (rot_deg[1], about +Y): +ry = bank right,          -ry = bank left.
    * Yaw   (rot_deg[2], about +Z): +rz = yaw left,            -rz = yaw right.

Every child mesh node in the Starstride machine and character GLBs has its
object origin at the asset root (0, 0, 0) with vertices baked in local space.
Part transforms returned by :func:`eval_state_pose` automatically apply exact
pivot-compensation offsets so spinning parts (``windup_key``, ``spinner``,
``hover_wheels``), tipping headwear (``top_hat``), flapping wings, and pulsing
thrusters articulate cleanly in place without detaching from their mounts.
"""

from __future__ import annotations

import math
import re
from typing import Any

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]
TransformDict = dict[str, Vec3]
PoseDict = dict[str, Any]

TAU = math.tau

# ---------------------------------------------------------------------------
# Public catalog constants
# ---------------------------------------------------------------------------

ANIMATION_STATES: tuple[str, ...] = (
    "idle_hover",
    "cruise_glide",
    "drift_carve",
    "charge_crouch",
    "boost_snap",
    "ramp_takeoff",
    "soar_flight",
    "dive_tuck",
    "low_lift_flutter",
    "stall_wobble",
    "quick_spin_twirl",
    "rail_grind_surf",
    "perfect_landing",
    "hard_bonk",
    "cannon_ballistic",
    "signature_flourish",
)

CHARACTER_IDS: tuple[str, ...] = (
    "pip",
    "nimba",
    "blitz",
    "bolder",
    "vesper",
    "tock",
    "mr_flying_jelly_bean",
)

MACHINE_IDS: tuple[str, ...] = (
    "comet_star",
    "zephyr_wing",
    "turbo_wedge",
    "anvil_cruiser",
    "shadow_dart",
    "jet_skimmer",
    "swerve_blade",
    "sky_chariot",
)

MACHINE_PART_KEYS: tuple[str, ...] = (
    "wings",
    "wing_tips",
    "thruster_glow",
    "exhaust_glow",
    "engine_glow",
    "hover_wheels",
    "wheel_hubs",
    "hover_ring",
    "spinner",
    "spoiler",
    "ram_plate",
)

RIDER_PART_KEYS: tuple[str, ...] = (
    "body",
    "hands",
    "fists",
    "feet",
    "wings",
    "top_hat",
    "monocle",
    "mustache",
    "ears",
    "ear_tips",
    "tail",
    "tail_tip",
    "cape",
    "scarf_tails",
    "antenna_star",
    "windup_key",
    "chest_gem",
    "cloud_puffs",
)

# ---------------------------------------------------------------------------
# Archetype tuning profiles (personality + feel multipliers)
# ---------------------------------------------------------------------------

_DEFAULT_MACHINE_PROFILE: dict[str, float] = {
    "hover_amp": 1.0,
    "hover_freq": 1.0,
    "bank_mult": 1.0,
    "pitch_mult": 1.0,
    "squash_mult": 1.0,
    "charge_shake": 1.0,
    "boost_stretch": 1.0,
    "wing_span_flap": 1.0,
    "weight_lag": 1.0,
}

MACHINE_PROFILES: dict[str, dict[str, float]] = {
    "comet_star": {
        "hover_amp": 1.0,
        "hover_freq": 1.0,
        "bank_mult": 1.0,
        "pitch_mult": 1.0,
        "squash_mult": 1.05,
        "charge_shake": 1.0,
        "boost_stretch": 1.05,
        "wing_span_flap": 0.9,
        "weight_lag": 1.0,
    },
    "zephyr_wing": {
        "hover_amp": 1.28,
        "hover_freq": 0.88,
        "bank_mult": 1.15,
        "pitch_mult": 1.15,
        "squash_mult": 0.92,
        "charge_shake": 0.88,
        "boost_stretch": 0.96,
        "wing_span_flap": 1.32,
        "weight_lag": 0.82,
    },
    "turbo_wedge": {
        "hover_amp": 0.78,
        "hover_freq": 1.18,
        "bank_mult": 0.95,
        "pitch_mult": 1.1,
        "squash_mult": 1.22,
        "charge_shake": 1.38,
        "boost_stretch": 1.32,
        "wing_span_flap": 0.75,
        "weight_lag": 1.12,
    },
    "anvil_cruiser": {
        "hover_amp": 0.65,
        "hover_freq": 0.75,
        "bank_mult": 0.72,
        "pitch_mult": 0.82,
        "squash_mult": 1.30,
        "charge_shake": 1.18,
        "boost_stretch": 1.12,
        "wing_span_flap": 0.65,
        "weight_lag": 1.35,
    },
    "shadow_dart": {
        "hover_amp": 0.76,
        "hover_freq": 1.12,
        "bank_mult": 1.20,
        "pitch_mult": 1.05,
        "squash_mult": 0.94,
        "charge_shake": 1.15,
        "boost_stretch": 1.28,
        "wing_span_flap": 0.88,
        "weight_lag": 0.92,
    },
    "jet_skimmer": {
        "hover_amp": 0.86,
        "hover_freq": 1.25,
        "bank_mult": 1.06,
        "pitch_mult": 1.08,
        "squash_mult": 1.08,
        "charge_shake": 1.30,
        "boost_stretch": 1.18,
        "wing_span_flap": 0.80,
        "weight_lag": 0.96,
    },
    "swerve_blade": {
        "hover_amp": 0.94,
        "hover_freq": 1.10,
        "bank_mult": 1.32,
        "pitch_mult": 1.04,
        "squash_mult": 1.02,
        "charge_shake": 1.08,
        "boost_stretch": 1.06,
        "wing_span_flap": 0.95,
        "weight_lag": 0.86,
    },
    "sky_chariot": {
        "hover_amp": 1.22,
        "hover_freq": 0.85,
        "bank_mult": 0.96,
        "pitch_mult": 1.12,
        "squash_mult": 0.96,
        "charge_shake": 0.95,
        "boost_stretch": 1.10,
        "wing_span_flap": 1.28,
        "weight_lag": 1.08,
    },
}

_DEFAULT_CHARACTER_PROFILE: dict[str, Any] = {
    "bounce": 1.0,
    "lean": 1.0,
    "squash": 1.0,
    "energy": 1.0,
    "flourish": "sugar_flutter",
}

CHARACTER_PROFILES: dict[str, dict[str, Any]] = {
    "pip": {
        "bounce": 1.20,
        "lean": 1.10,
        "squash": 1.16,
        "energy": 1.18,
        "flourish": "star_spark",
    },
    "nimba": {
        "bounce": 1.26,
        "lean": 0.94,
        "squash": 1.10,
        "energy": 0.92,
        "flourish": "updraft",
    },
    "blitz": {
        "bounce": 1.08,
        "lean": 1.28,
        "squash": 1.12,
        "energy": 1.32,
        "flourish": "afterburner",
    },
    "bolder": {
        "bounce": 0.70,
        "lean": 0.80,
        "squash": 0.88,
        "energy": 0.86,
        "flourish": "ground_pound",
    },
    "vesper": {
        "bounce": 0.86,
        "lean": 1.14,
        "squash": 0.90,
        "energy": 1.06,
        "flourish": "phase_dash",
    },
    "tock": {
        "bounce": 0.92,
        "lean": 0.96,
        "squash": 0.84,
        "energy": 1.15,
        "flourish": "overclock",
    },
    "mr_flying_jelly_bean": {
        "bounce": 1.14,
        "lean": 1.08,
        "squash": 1.22,
        "energy": 1.12,
        "flourish": "sugar_flutter",
    },
}

# ---------------------------------------------------------------------------
# Measured local mesh pivot points (Blender space: +X right, +Y fwd, +Z up)
# ---------------------------------------------------------------------------

_DEFAULT_MACHINE_PIVOTS: dict[str, Vec3] = {
    "wings": (0.0, -0.35, 0.50),
    "wing_tips": (0.0, -0.25, 0.45),
    "thruster_glow": (0.0, -0.66, 0.11),
    "exhaust_glow": (0.0, -0.95, 0.22),
    "engine_glow": (0.0, -0.93, 0.30),
    "hover_wheels": (0.0, -0.20, 0.28),
    "wheel_hubs": (0.0, -0.20, 0.29),
    "hover_ring": (0.0, 0.0, 0.03),
    "spinner": (0.0, 1.01, 0.38),
    "spoiler": (0.0, -0.82, 0.58),
    "ram_plate": (0.0, 0.90, 0.25),
}

_MACHINE_PIVOTS: dict[str, dict[str, Vec3]] = {
    "sky_chariot": {
        "wings": (0.0, -0.32, 0.65),
        "thruster_glow": (0.0, -0.66, 0.11),
        "hover_wheels": (0.0, -0.20, 0.28),
        "wheel_hubs": (0.0, -0.20, 0.29),
    },
    "zephyr_wing": {
        "wings": (0.0, 0.02, 0.42),
        "wing_tips": (0.0, -0.25, 0.45),
        "engine_glow": (0.0, -0.93, 0.30),
    },
    "comet_star": {
        "exhaust_glow": (0.0, -0.66, 0.13),
        "hover_ring": (0.0, 0.0, 0.03),
    },
    "turbo_wedge": {
        "spoiler": (0.0, -0.82, 0.58),
        "exhaust_glow": (0.0, -1.08, 0.19),
    },
    "anvil_cruiser": {
        "ram_plate": (0.0, 0.90, 0.25),
        "exhaust_glow": (0.0, -1.02, 0.28),
    },
    "shadow_dart": {
        "wings": (0.0, -0.58, 0.17),
        "exhaust_glow": (0.0, -1.06, 0.19),
    },
    "jet_skimmer": {
        "spinner": (0.0, 1.01, 0.38),
        "exhaust_glow": (0.0, -1.10, 0.38),
    },
    "swerve_blade": {
        "exhaust_glow": (0.0, -1.06, 0.24),
    },
}

_DEFAULT_RIDER_PIVOTS: dict[str, Vec3] = {
    "body": (0.0, 0.0, 0.38),
    "hands": (0.0, 0.03, 0.33),
    "fists": (0.0, 0.03, 0.27),
    "feet": (0.0, 0.04, 0.07),
    "wings": (0.0, -0.18, 0.54),
    "top_hat": (-0.02, -0.01, 0.70),
    "monocle": (0.11, 0.11, 0.54),
    "mustache": (0.0, 0.14, 0.46),
    "ears": (0.0, 0.0, 0.62),
    "ear_tips": (0.0, 0.0, 0.62),
    "tail": (0.0, -0.18, 0.24),
    "tail_tip": (0.0, -0.18, 0.24),
    "cape": (0.0, -0.22, 0.32),
    "scarf_tails": (0.02, -0.26, 0.28),
    "antenna_star": (0.0, -0.04, 0.84),
    "windup_key": (0.0, -0.39, 0.34),
    "chest_gem": (0.0, 0.25, 0.29),
    "cloud_puffs": (0.0, -0.08, 0.62),
}

_RIDER_PIVOTS: dict[str, dict[str, Vec3]] = {
    "mr_flying_jelly_bean": {
        "body": (0.0, -0.04, 0.39),
        "hands": (0.0, 0.0, 0.33),
        "feet": (0.0, 0.06, 0.07),
        "wings": (0.0, -0.18, 0.54),
        "top_hat": (-0.02, -0.01, 0.70),
        "monocle": (0.11, 0.11, 0.54),
        "mustache": (0.0, 0.14, 0.46),
    },
    "pip": {
        "body": (0.0, 0.0, 0.39),
        "hands": (0.0, 0.03, 0.36),
        "feet": (0.0, 0.04, 0.07),
        "antenna_star": (0.0, -0.04, 0.84),
    },
    "nimba": {
        "body": (0.0, 0.0, 0.36),
        "hands": (0.0, 0.02, 0.33),
        "feet": (0.0, 0.04, 0.06),
        "cloud_puffs": (0.0, -0.08, 0.62),
        "scarf_tails": (0.02, -0.26, 0.28),
    },
    "blitz": {
        "body": (0.0, 0.0, 0.38),
        "hands": (0.0, 0.04, 0.34),
        "feet": (0.0, 0.04, 0.06),
        "ears": (0.0, 0.0, 0.62),
        "ear_tips": (0.0, 0.0, 0.62),
        "tail": (0.0, -0.18, 0.24),
        "tail_tip": (0.0, -0.18, 0.24),
    },
    "bolder": {
        "body": (0.0, 0.0, 0.40),
        "fists": (0.0, 0.03, 0.27),
        "feet": (0.0, 0.02, 0.06),
        "chest_gem": (0.0, 0.25, 0.29),
    },
    "vesper": {
        "body": (0.0, 0.0, 0.40),
        "hands": (0.0, 0.03, 0.33),
        "feet": (0.0, 0.04, 0.06),
        "ears": (0.0, 0.0, 0.62),
        "cape": (0.0, -0.22, 0.32),
    },
    "tock": {
        "body": (0.0, 0.0, 0.31),
        "hands": (0.0, 0.04, 0.28),
        "feet": (0.0, 0.02, 0.07),
        "windup_key": (0.0, -0.39, 0.34),
    },
}

# ---------------------------------------------------------------------------
# Pure-Python math helpers
# ---------------------------------------------------------------------------

_BLENDER_SUFFIX_RE = re.compile(r"\.\d+$")


def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


def _lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    u = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def _pulse(u: float, start: float, peak: float, end: float) -> float:
    """Smooth bell curve rising from start to peak and decaying to end."""
    if u <= start or u >= end:
        return 0.0
    if u < peak:
        return _smoothstep(start, peak, u)
    return 1.0 - _smoothstep(peak, end, u)


def _damped_osc(u: float, freq: float, decay: float) -> float:
    """Damped cosine oscillation starting at 1.0 when u=0."""
    return math.exp(-decay * max(0.0, u)) * math.cos(TAU * freq * max(0.0, u))


def _rotate_vec_xyz(v: Vec3, rot_deg: Vec3) -> Vec3:
    """Apply Blender XYZ Euler rotation Rz(rz) * Ry(ry) * Rx(rx) to vector v."""
    rx = math.radians(rot_deg[0])
    ry = math.radians(rot_deg[1])
    rz = math.radians(rot_deg[2])
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    x, y, z = v
    y, z = y * cx - z * sx, y * sx + z * cx
    x, z = x * cy + z * sy, -x * sy + z * cy
    x, y = x * cz - y * sz, x * sz + y * cz
    return (x, y, z)


def _safe_scale(scale: Vec3) -> Vec3:
    return (
        max(0.05, float(scale[0])),
        max(0.05, float(scale[1])),
        max(0.05, float(scale[2])),
    )


def _tf(
    offset: Vec3 = (0.0, 0.0, 0.0),
    rot_deg: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
) -> TransformDict:
    return {
        "offset": (float(offset[0]), float(offset[1]), float(offset[2])),
        "rot_deg": (float(rot_deg[0]), float(rot_deg[1]), float(rot_deg[2])),
        "scale": _safe_scale(scale),
    }


def _pivot_tf(
    pivot: Vec3,
    *,
    offset: Vec3 = (0.0, 0.0, 0.0),
    rot_deg: Vec3 = (0.0, 0.0, 0.0),
    scale: Vec3 = (1.0, 1.0, 1.0),
) -> TransformDict:
    """Build a local transform that scales and rotates around ``pivot`` cleanly.

    Because GLB child meshes share the root origin (0, 0, 0), transforming a
    vertex ``v`` by ``R(S * v) + t`` equals ``R(S * (v - p)) + p + d`` when
    ``t = p + d - R(S * p)``.
    """
    sc = _safe_scale(scale)
    scaled_p = (pivot[0] * sc[0], pivot[1] * sc[1], pivot[2] * sc[2])
    rot_p = _rotate_vec_xyz(scaled_p, rot_deg)
    comp_offset = (
        pivot[0] + offset[0] - rot_p[0],
        pivot[1] + offset[1] - rot_p[1],
        pivot[2] + offset[2] - rot_p[2],
    )
    return _tf(comp_offset, rot_deg, sc)


def _euler_xyz_to_quat(rx: float, ry: float, rz: float) -> Quat:
    """Convert XYZ Euler radians to (w, x, y, z) unit quaternion matching Blender."""
    cx, sx = math.cos(0.5 * rx), math.sin(0.5 * rx)
    cy, sy = math.cos(0.5 * ry), math.sin(0.5 * ry)
    cz, sz = math.cos(0.5 * rz), math.sin(0.5 * rz)
    w = cx * cy * cz + sx * sy * sz
    x = sx * cy * cz - cx * sy * sz
    y = cx * sy * cz + sx * cy * sz
    z = cx * cy * sz - sx * sy * cz
    return (w, x, y, z)


def _quat_mul(a: Quat, b: Quat) -> Quat:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _quat_normalize(q: Quat) -> Quat:
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if n < 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def _quat_to_euler_xyz(q: Quat) -> Vec3:
    """Convert (w, x, y, z) unit quaternion to Blender XYZ Euler radians."""
    w, x, y, z = _quat_normalize(q)
    # Roll / X
    sinr_cosp = 2.0 * (w * x + y * z)
    cosr_cosp = 1.0 - 2.0 * (x * x + y * y)
    rx = math.atan2(sinr_cosp, cosr_cosp)
    # Pitch / Y
    sinp = _clamp(2.0 * (w * y - z * x), -1.0, 1.0)
    ry = math.asin(sinp)
    # Yaw / Z
    siny_cosp = 2.0 * (w * z + x * y)
    cosy_cosp = 1.0 - 2.0 * (y * y + z * z)
    rz = math.atan2(siny_cosp, cosy_cosp)
    return (rx, ry, rz)


def _quat_to_axis_angle(q: Quat) -> tuple[float, float, float, float]:
    w, x, y, z = _quat_normalize(q)
    angle = 2.0 * math.acos(_clamp(w, -1.0, 1.0))
    s = math.sqrt(max(0.0, 1.0 - w * w))
    if s < 1e-8:
        return (0.0, 1.0, 0.0, 0.0)
    return (angle, x / s, y / s, z / s)


def _machine_pivot(machine_id: str, part: str) -> Vec3:
    overrides = _MACHINE_PIVOTS.get(machine_id)
    if overrides and part in overrides:
        return overrides[part]
    return _DEFAULT_MACHINE_PIVOTS[part]


def _rider_pivot(character_id: str, part: str) -> Vec3:
    overrides = _RIDER_PIVOTS.get(character_id)
    if overrides and part in overrides:
        return overrides[part]
    return _DEFAULT_RIDER_PIVOTS[part]


# ---------------------------------------------------------------------------
# Articulated part synthesizer (shared energy bus -> exact GLB node poses)
# ---------------------------------------------------------------------------


def _build_machine_parts(
    machine_id: str,
    mprof: dict[str, float],
    t: float,
    *,
    wing_flap: float = 0.0,
    wing_sweep: float = 0.0,
    wing_spread: float = 1.0,
    wing_tip_flex: float = 0.0,
    thruster_power: float = 1.0,
    thruster_flicker: float = 0.0,
    wheel_spin_deg: float = 0.0,
    wheel_cant_deg: float = 0.0,
    wheel_tuck_z: float = 0.0,
    hover_ring_pulse: float = 1.0,
    hover_ring_z: float = 0.0,
    spinner_deg: float = 0.0,
    spoiler_pitch: float = 0.0,
    spoiler_yaw: float = 0.0,
    spoiler_lift: float = 0.0,
    ram_brace_y: float = 0.0,
    ram_recoil_pitch: float = 0.0,
    ram_scale: float = 1.0,
) -> dict[str, TransformDict]:
    """Produce pivot-accurate transforms for all 11 machine GLB part nodes."""
    wmult = mprof["wing_span_flap"]
    flap_z = 0.035 * wing_flap * wmult
    flap_pitch = 8.5 * wing_flap * wmult - 6.0 * wing_sweep
    wing_sx = _clamp(wing_spread, 0.72, 1.24)
    wing_sy = _clamp(1.0 + 0.14 * wing_sweep, 0.80, 1.24)
    wing_sz = _clamp(1.0 + 0.12 * abs(wing_flap) * wmult, 0.84, 1.22)

    wings_tf = _pivot_tf(
        _machine_pivot(machine_id, "wings"),
        offset=(0.0, -0.05 * wing_sweep, flap_z),
        rot_deg=(flap_pitch, 0.0, 0.0),
        scale=(wing_sx, wing_sy, wing_sz),
    )

    tip_pitch = flap_pitch + 11.0 * wing_tip_flex * wmult
    wing_tips_tf = _pivot_tf(
        _machine_pivot(machine_id, "wing_tips"),
        offset=(0.0, -0.06 * wing_sweep, flap_z + 0.025 * wing_tip_flex * wmult),
        rot_deg=(tip_pitch, 0.0, 0.0),
        scale=(
            _clamp(wing_sx * (1.0 + 0.04 * abs(wing_tip_flex)), 0.72, 1.28),
            wing_sy,
            _clamp(1.0 + 0.14 * abs(wing_tip_flex), 0.84, 1.24),
        ),
    )

    # Thruster / exhaust / engine glow pulsing around exact nozzle pivots.
    flick = 1.0 + thruster_flicker * math.sin(TAU * 11.0 * t)
    glow_xy = _clamp((0.82 + 0.34 * thruster_power) * flick, 0.45, 1.85)
    glow_len = _clamp((0.75 + 0.65 * thruster_power) * flick, 0.40, 2.45)
    glow_scale = (glow_xy, glow_len, glow_xy)
    glow_pull = -0.025 * max(0.0, thruster_power - 0.8)

    thruster_tf = _pivot_tf(
        _machine_pivot(machine_id, "thruster_glow"),
        offset=(0.0, glow_pull, 0.0),
        scale=glow_scale,
    )
    exhaust_tf = _pivot_tf(
        _machine_pivot(machine_id, "exhaust_glow"),
        offset=(0.0, glow_pull, 0.0),
        scale=glow_scale,
    )
    engine_tf = _pivot_tf(
        _machine_pivot(machine_id, "engine_glow"),
        offset=(0.0, glow_pull, 0.0),
        scale=glow_scale,
    )

    # Sky Chariot hover_wheels & wheel_hubs stay locked together on the axle.
    # Spinning forward rolls vertices around +X (top moves +Y forward -> -rx!).
    wheel_rot = (-wheel_spin_deg, 0.0, wheel_cant_deg)
    wheel_scale = (1.0 + 0.04 * abs(wheel_cant_deg) / 30.0, 1.0, 1.0)
    wheels_tf = _pivot_tf(
        _machine_pivot(machine_id, "hover_wheels"),
        offset=(0.0, 0.0, wheel_tuck_z),
        rot_deg=wheel_rot,
        scale=wheel_scale,
    )
    hubs_tf = _pivot_tf(
        _machine_pivot(machine_id, "wheel_hubs"),
        offset=(0.0, 0.0, wheel_tuck_z),
        rot_deg=wheel_rot,
        scale=wheel_scale,
    )

    # Comet Star hover_ring breathes horizontally under the board.
    hr_xy = _clamp(hover_ring_pulse, 0.65, 1.55)
    hr_z = _clamp(1.0 / math.sqrt(hr_xy), 0.70, 1.35)
    hover_ring_tf = _pivot_tf(
        _machine_pivot(machine_id, "hover_ring"),
        offset=(0.0, 0.0, hover_ring_z),
        rot_deg=(0.0, 0.0, (t * 95.0) % 360.0),
        scale=(hr_xy, hr_xy, hr_z),
    )

    # Jet Skimmer nose spinner rotates around its +Y turbine shaft.
    spinner_tf = _pivot_tf(
        _machine_pivot(machine_id, "spinner"),
        rot_deg=(0.0, spinner_deg % 360.0, 0.0),
    )

    # Turbo Wedge active rear spoiler tilts for airbrake/downforce/carve.
    spoiler_tf = _pivot_tf(
        _machine_pivot(machine_id, "spoiler"),
        offset=(0.0, -0.015 * spoiler_lift, 0.03 * spoiler_lift),
        rot_deg=(spoiler_pitch, 0.0, spoiler_yaw),
        scale=(1.0 + 0.05 * max(0.0, spoiler_lift), 1.0, 1.0),
    )

    # Anvil Cruiser heavy front ram_plate braces on boost/charge and recoils on bonk.
    ram_tf = _pivot_tf(
        _machine_pivot(machine_id, "ram_plate"),
        offset=(0.0, ram_brace_y, 0.0),
        rot_deg=(ram_recoil_pitch, 0.0, 0.0),
        scale=(ram_scale, 1.0 + 0.12 * ram_brace_y, ram_scale),
    )

    return {
        "wings": wings_tf,
        "wing_tips": wing_tips_tf,
        "thruster_glow": thruster_tf,
        "exhaust_glow": exhaust_tf,
        "engine_glow": engine_tf,
        "hover_wheels": wheels_tf,
        "wheel_hubs": hubs_tf,
        "hover_ring": hover_ring_tf,
        "spinner": spinner_tf,
        "spoiler": spoiler_tf,
        "ram_plate": ram_tf,
    }


def _build_rider_parts(
    character_id: str,
    cprof: dict[str, Any],
    t: float,
    *,
    body_squash: Vec3 = (1.0, 1.0, 1.0),
    body_pitch: float = 0.0,
    body_roll: float = 0.0,
    hands_offset: Vec3 = (0.0, 0.0, 0.0),
    hands_rot: Vec3 = (0.0, 0.0, 0.0),
    hands_spread: float = 1.0,
    feet_offset: Vec3 = (0.0, 0.0, 0.0),
    feet_rot: Vec3 = (0.0, 0.0, 0.0),
    wing_flap: float = 0.0,
    wing_spread: float = 1.0,
    hat_lift: float = 0.0,
    hat_rot: Vec3 = (0.0, 0.0, 0.0),
    monocle_tilt: float = 0.0,
    monocle_jiggle: float = 0.0,
    mustache_perk: float = 0.0,
    mustache_twitch: float = 0.0,
    ear_sweep: float = 0.0,
    ear_perk: float = 0.0,
    ear_wiggle: float = 0.0,
    tail_wag_z: float = 0.0,
    tail_lift_x: float = 0.0,
    tail_whip: float = 0.0,
    cape_billow: float = 0.0,
    cape_flutter: float = 0.0,
    cape_sway_z: float = 0.0,
    scarf_billow: float = 0.0,
    scarf_flutter: float = 0.0,
    scarf_sway_z: float = 0.0,
    star_bob_z: float = 0.0,
    star_spin_deg: float = 0.0,
    star_pulse: float = 1.0,
    windup_spin_deg: float = 0.0,
    gem_pulse: float = 1.0,
    cloud_puff_scale: float = 1.0,
    cloud_bob_z: float = 0.0,
) -> dict[str, TransformDict]:
    """Produce pivot-accurate transforms for all 18 rider GLB part nodes."""
    sq_mult = float(cprof["squash"])
    bsx = _clamp(1.0 + (body_squash[0] - 1.0) * sq_mult, 0.72, 1.32)
    bsy = _clamp(1.0 + (body_squash[1] - 1.0) * sq_mult, 0.72, 1.32)
    bsz = _clamp(1.0 + (body_squash[2] - 1.0) * sq_mult, 0.72, 1.32)

    body_tf = _pivot_tf(
        _rider_pivot(character_id, "body"),
        rot_deg=(body_pitch, body_roll, 0.0),
        scale=(bsx, bsy, bsz),
    )

    h_scale = (_clamp(hands_spread, 0.78, 1.28), 1.0, 1.0)
    hands_tf = _pivot_tf(
        _rider_pivot(character_id, "hands"),
        offset=hands_offset,
        rot_deg=hands_rot,
        scale=h_scale,
    )
    # Bolder's fists track hands with slightly punchier scale.
    fists_tf = _pivot_tf(
        _rider_pivot(character_id, "fists"),
        offset=(hands_offset[0] * 0.9, hands_offset[1] * 1.1, hands_offset[2] * 1.15),
        rot_deg=(hands_rot[0] * 0.85, hands_rot[1] * 0.85, hands_rot[2] * 0.85),
        scale=(_clamp(hands_spread * 1.02, 0.82, 1.30), 1.0, 1.0),
    )

    feet_tf = _pivot_tf(
        _rider_pivot(character_id, "feet"),
        offset=feet_offset,
        rot_deg=feet_rot,
    )

    # Mr. Flying Jelly Bean's dapper wings.
    rw_tf = _pivot_tf(
        _rider_pivot(character_id, "wings"),
        offset=(0.0, -0.02 * abs(wing_flap), 0.032 * wing_flap),
        rot_deg=(12.0 * wing_flap, 0.0, 0.0),
        scale=(
            _clamp(wing_spread + 0.08 * abs(wing_flap), 0.78, 1.30),
            1.0,
            _clamp(1.0 + 0.16 * wing_flap, 0.76, 1.28),
        ),
    )

    # Top hat sits cleanly at the brim pivot (0, 0, 0.70) so tipping looks noble.
    hat_tf = _pivot_tf(
        _rider_pivot(character_id, "top_hat"),
        offset=(0.0, -0.01 * hat_lift, hat_lift),
        rot_deg=hat_rot,
        scale=(1.0, 1.0, _clamp(1.0 + 0.06 * hat_lift, 0.92, 1.12)),
    )

    # Monocle catches light with crisp tilt / dazed rattle.
    mon_osc = monocle_jiggle * math.sin(TAU * 9.0 * t)
    monocle_tf = _pivot_tf(
        _rider_pivot(character_id, "monocle"),
        offset=(0.008 * mon_osc, 0.004 * abs(monocle_tilt), 0.006 * abs(mon_osc)),
        rot_deg=(monocle_tilt * 0.5, monocle_tilt + 10.0 * mon_osc, 4.0 * mon_osc),
    )

    # Mustache perks up proudly or twitches rapidly with excitement.
    tw = mustache_twitch * math.sin(TAU * 7.0 * t)
    mustache_tf = _pivot_tf(
        _rider_pivot(character_id, "mustache"),
        offset=(0.0, 0.006 * max(0.0, mustache_perk), 0.008 * mustache_perk),
        rot_deg=(6.0 * mustache_perk + 5.0 * tw, 4.0 * tw, 0.0),
        scale=(_clamp(1.0 + 0.08 * mustache_perk + 0.04 * abs(tw), 0.88, 1.18), 1.0, 1.0),
    )

    # Ears + ear_tips share the ear-base pivot so they stay seamlessly joined!
    ear_rx = -22.0 * ear_sweep + 10.0 * ear_perk + 6.0 * ear_wiggle
    ear_ry = 5.0 * ear_wiggle
    ears_tf = _pivot_tf(
        _rider_pivot(character_id, "ears"),
        offset=(0.0, -0.015 * ear_sweep, 0.012 * ear_perk),
        rot_deg=(ear_rx, ear_ry, 0.0),
        scale=(1.0, 1.0, _clamp(1.0 + 0.06 * ear_perk, 0.88, 1.14)),
    )
    ear_tips_tf = _pivot_tf(
        _rider_pivot(character_id, "ear_tips"),
        offset=(0.0, -0.015 * ear_sweep, 0.012 * ear_perk),
        rot_deg=(ear_rx - 4.0 * ear_sweep + 3.0 * ear_wiggle, ear_ry * 1.15, 0.0),
        scale=(1.0, 1.0, _clamp(1.0 + 0.06 * ear_perk, 0.88, 1.14)),
    )

    # Tail + tail_tip share the tail-base pivot with whip follow-through on tip.
    tail_rx = tail_lift_x
    tail_rz = tail_wag_z
    tail_tf = _pivot_tf(
        _rider_pivot(character_id, "tail"),
        rot_deg=(tail_rx, 0.0, tail_rz),
        scale=(1.0, _clamp(1.0 + 0.08 * abs(tail_whip), 0.90, 1.16), 1.0),
    )
    tail_tip_tf = _pivot_tf(
        _rider_pivot(character_id, "tail_tip"),
        rot_deg=(tail_rx + 4.0 * tail_whip, 0.0, tail_rz + 6.5 * tail_whip),
        scale=(1.0, _clamp(1.0 + 0.10 * abs(tail_whip), 0.90, 1.18), 1.0),
    )

    # Vesper's cape billows behind from its collar pivot (+rx raises the back hem!).
    # Wait: for a point behind origin (y < 0), Rx(+theta) gives:
    #   z' = y*sin(theta) + z*cos(theta) -> negative y * +sin(theta) lowers z!
    #   So to LIFT the trailing cape/scarf hem (y < 0) upward in the wind, use -rx!
    cape_rx = -28.0 * cape_billow - 9.0 * cape_flutter
    cape_tf = _pivot_tf(
        _rider_pivot(character_id, "cape"),
        offset=(0.0, -0.025 * cape_billow, 0.018 * cape_billow),
        rot_deg=(cape_rx, 4.0 * cape_flutter, cape_sway_z),
        scale=(
            _clamp(1.0 + 0.14 * cape_billow, 0.88, 1.28),
            _clamp(1.0 + 0.16 * cape_billow, 0.88, 1.32),
            1.0,
        ),
    )

    # Nimba's scarf_tails stream aft from the collar pivot (-rx lifts rear tail!).
    scarf_rx = -24.0 * scarf_billow - 10.0 * scarf_flutter
    scarf_tf = _pivot_tf(
        _rider_pivot(character_id, "scarf_tails"),
        offset=(0.0, -0.03 * scarf_billow, 0.02 * scarf_billow),
        rot_deg=(scarf_rx, 6.0 * scarf_flutter, scarf_sway_z),
        scale=(1.0, _clamp(1.0 + 0.18 * scarf_billow, 0.86, 1.34), 1.0),
    )

    # Pip's antenna_star bobs, spins, and pulses at the antenna tip.
    sp = _clamp(star_pulse, 0.72, 1.55)
    star_tf = _pivot_tf(
        _rider_pivot(character_id, "antenna_star"),
        offset=(0.0, 0.0, star_bob_z),
        rot_deg=(8.0 * math.sin(TAU * 2.0 * t), 0.0, star_spin_deg % 360.0),
        scale=(sp, sp, sp),
    )

    # Tock's windup_key rotates crisply around its +Y rear shaft!
    windup_tf = _pivot_tf(
        _rider_pivot(character_id, "windup_key"),
        rot_deg=(0.0, windup_spin_deg % 360.0, 0.0),
    )

    # Bolder's chest_gem pulses rhythmically with crystal energy.
    gp = _clamp(gem_pulse, 0.75, 1.55)
    gem_tf = _pivot_tf(
        _rider_pivot(character_id, "chest_gem"),
        scale=(gp, gp, gp),
    )

    # Nimba's cloud_puffs float and swell softly.
    cp = _clamp(cloud_puff_scale, 0.82, 1.32)
    cloud_tf = _pivot_tf(
        _rider_pivot(character_id, "cloud_puffs"),
        offset=(0.0, 0.0, cloud_bob_z),
        rot_deg=(0.0, 0.0, 4.0 * math.sin(TAU * 1.0 * t)),
        scale=(cp, cp, _clamp(1.0 + (cp - 1.0) * 0.8, 0.84, 1.28)),
    )

    return {
        "body": body_tf,
        "hands": hands_tf,
        "fists": fists_tf,
        "feet": feet_tf,
        "wings": rw_tf,
        "top_hat": hat_tf,
        "monocle": monocle_tf,
        "mustache": mustache_tf,
        "ears": ears_tf,
        "ear_tips": ear_tips_tf,
        "tail": tail_tf,
        "tail_tip": tail_tip_tf,
        "cape": cape_tf,
        "scarf_tails": scarf_tf,
        "antenna_star": star_tf,
        "windup_key": windup_tf,
        "chest_gem": gem_tf,
        "cloud_puffs": cloud_tf,
    }


# ---------------------------------------------------------------------------
# Main pose evaluator across all 16 Starstride states
# ---------------------------------------------------------------------------


def eval_state_pose(
    state: str,
    t: float,
    *,
    character_id: str = "mr_flying_jelly_bean",
    machine_id: str = "sky_chariot",
    steer: float = 0.0,
    charge: float = 0.85,
    pitch_input: float = 0.0,
) -> PoseDict:
    """Compute exact Blender local delta transforms for a Starstride animation state.

    Args:
        state: One of the 16 canonical state names in :data:`ANIMATION_STATES`.
        t: Animation time in seconds (periodic states loop seamlessly on integer
            seconds; event states wrap cleanly on ``t % 1.0``).
        character_id: Rider ID from ``assets/data/characters.json``.
        machine_id: Machine ID from ``assets/data/machines.json``.
        steer: Normalized steering input in ``[-1.0, 1.0]`` (+right, -left).
        charge: Normalized boost-charge level in ``[0.0, 1.5]``.
        pitch_input: Normalized flight pitch stick in ``[-1.0, 1.0]`` (+up, -down).

    Returns:
        Dictionary with keys ``"machine_root"``, ``"rider_root"``,
        ``"machine_parts"``, and ``"rider_parts"``. Every leaf transform is
        ``{"offset": (dx, dy, dz), "rot_deg": (rx, ry, rz), "scale": (sx, sy, sz)}``.
    """
    if state not in ANIMATION_STATES:
        raise ValueError(
            f"Unknown animation state {state!r}. Valid states: {', '.join(ANIMATION_STATES)}"
        )

    t = float(t) if math.isfinite(t) else 0.0
    steer_c = _clamp(float(steer) if math.isfinite(steer) else 0.0, -1.0, 1.0)
    charge_c = _clamp(float(charge) if math.isfinite(charge) else 0.85, 0.0, 1.5)
    pitch_c = _clamp(float(pitch_input) if math.isfinite(pitch_input) else 0.0, -1.0, 1.0)

    mprof = MACHINE_PROFILES.get(machine_id, _DEFAULT_MACHINE_PROFILE)
    cprof = CHARACTER_PROFILES.get(character_id, _DEFAULT_CHARACTER_PROFILE)

    h_amp = mprof["hover_amp"]
    h_freq = mprof["hover_freq"]
    bank_m = mprof["bank_mult"]
    pitch_m = mprof["pitch_mult"]
    sq_m = mprof["squash_mult"]
    ch_shk = mprof["charge_shake"]
    bst_m = mprof["boost_stretch"]

    r_bounce = float(cprof["bounce"])
    r_lean = float(cprof["lean"])
    r_energy = float(cprof["energy"])

    # Phase helpers
    u = t % 1.0
    s1 = math.sin(TAU * 1.0 * t)
    c1 = math.cos(TAU * 1.0 * t)
    s2 = math.sin(TAU * 2.0 * t)
    c2 = math.cos(TAU * 2.0 * t)
    s3 = math.sin(TAU * 3.0 * t)
    s4 = math.sin(TAU * 4.0 * t)
    c4 = math.cos(TAU * 4.0 * t)

    # Defaults for root transforms and part control bus
    m_off: Vec3 = (0.0, 0.0, 0.0)
    m_rot: Vec3 = (0.0, 0.0, 0.0)
    m_scl: Vec3 = (1.0, 1.0, 1.0)

    r_off: Vec3 = (0.0, 0.0, 0.0)
    r_rot: Vec3 = (0.0, 0.0, 0.0)
    r_scl: Vec3 = (1.0, 1.0, 1.0)

    mp_kw: dict[str, Any] = {}
    rp_kw: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 1. idle_hover — Buoyant breathing float, playful anticipation
    # ------------------------------------------------------------------
    if state == "idle_hover":
        bob = math.sin(TAU * h_freq * t)
        bob2 = math.sin(TAU * 2.0 * h_freq * t + 0.5)
        sway = math.sin(TAU * 0.5 * t)

        m_off = (0.025 * sway * h_amp, 0.015 * c1, 0.055 * bob * h_amp)
        m_rot = (
            (2.4 * math.cos(TAU * h_freq * t) + 1.2 * pitch_c) * pitch_m,
            (3.2 * sway + 8.0 * steer_c) * bank_m,
            (-4.0 * steer_c + 1.5 * sway),
        )
        m_scl = (1.0 - 0.018 * bob, 1.0 + 0.012 * bob, 1.0 + 0.024 * bob)

        r_off = (0.0, 0.0, 0.022 * math.sin(TAU * h_freq * t - 0.45) * r_bounce)
        r_rot = (
            -1.5 + 2.2 * bob,
            -2.0 * sway + 5.0 * steer_c * r_lean,
            3.0 * math.sin(TAU * 0.5 * t + 0.4) - 6.0 * steer_c,
        )
        r_scl = (1.0 - 0.016 * bob, 1.0 - 0.010 * bob, 1.0 + 0.022 * bob)

        mp_kw = dict(
            wing_flap=0.28 * bob,
            wing_tip_flex=0.22 * bob2,
            thruster_power=0.45 + 0.12 * bob2,
            thruster_flicker=0.04,
            wheel_spin_deg=t * 45.0,
            hover_ring_pulse=1.0 + 0.09 * bob,
            spinner_deg=t * 180.0,
            spoiler_pitch=2.0 * bob,
        )
        rp_kw = dict(
            body_squash=(1.0 - 0.018 * bob, 1.0, 1.0 + 0.022 * bob),
            hands_offset=(0.0, 0.01 * bob, 0.018 * bob),
            hands_rot=(4.0 * bob, 0.0, 0.0),
            wing_flap=0.35 * math.sin(TAU * 2.0 * t),
            hat_lift=0.010 * max(0.0, bob),
            hat_rot=(2.0 * bob, 2.5 * sway, 0.0),
            monocle_tilt=2.0 * sway,
            mustache_perk=0.15 + 0.12 * bob,
            ear_perk=0.25 + 0.15 * bob,
            ear_wiggle=0.18 * s2,
            tail_wag_z=12.0 * s1,
            tail_lift_x=6.0 + 4.0 * bob,
            tail_whip=0.3 * c1,
            cape_billow=0.14 + 0.08 * bob,
            cape_flutter=0.22 * s2,
            scarf_billow=0.18 + 0.10 * bob,
            scarf_flutter=0.28 * s2,
            star_bob_z=0.018 * s2,
            star_spin_deg=t * 50.0,
            star_pulse=1.0 + 0.06 * s2,
            windup_spin_deg=t * 70.0,
            gem_pulse=1.0 + 0.08 * s1,
            cloud_puff_scale=1.0 + 0.04 * bob,
            cloud_bob_z=0.015 * bob,
        )

    # ------------------------------------------------------------------
    # 2. cruise_glide — Sleek forward air-ride cruising
    # ------------------------------------------------------------------
    elif state == "cruise_glide":
        eff_steer = steer_c if abs(steer_c) > 1e-4 else 0.28 * s1
        hum = s4

        m_off = (0.04 * eff_steer, 0.03, 0.038 * s2 * h_amp)
        m_rot = (
            (-4.5 + 1.8 * c2 + 5.0 * pitch_c) * pitch_m,
            (18.0 * eff_steer + 1.8 * s2) * bank_m,
            -9.0 * eff_steer,
        )
        m_scl = (0.985, 1.045, 0.985)

        r_off = (0.025 * eff_steer, 0.025, 0.016 * math.sin(TAU * 2.0 * t - 0.35) * r_bounce)
        r_rot = (
            -9.0 * r_lean + 2.0 * s2,
            10.0 * eff_steer * r_lean,
            -6.0 * eff_steer,
        )

        mp_kw = dict(
            wing_flap=0.18 * s2,
            wing_sweep=0.35,
            wing_tip_flex=0.25 * c2,
            thruster_power=1.05 + 0.10 * hum,
            thruster_flicker=0.06,
            wheel_spin_deg=t * 360.0,
            wheel_cant_deg=6.0 * eff_steer,
            hover_ring_pulse=1.06 + 0.06 * s4,
            spinner_deg=t * 720.0,
            spoiler_pitch=-5.0,
            spoiler_yaw=-6.0 * eff_steer,
        )
        rp_kw = dict(
            body_pitch=-5.0 * r_lean,
            hands_offset=(0.0, 0.035, -0.01),
            hands_rot=(-10.0, 0.0, -8.0 * eff_steer),
            wing_flap=0.30 * s3,
            hat_rot=(-6.0, 4.0 * eff_steer, 0.0),
            mustache_perk=0.25,
            mustache_twitch=0.22,
            ear_sweep=0.42,
            ear_wiggle=0.20 * s4,
            tail_wag_z=-14.0 * eff_steer + 8.0 * s3,
            tail_lift_x=-8.0,
            tail_whip=0.45 * s3,
            cape_billow=0.68,
            cape_flutter=0.55 * s4,
            cape_sway_z=-12.0 * eff_steer,
            scarf_billow=0.78,
            scarf_flutter=0.68 * s4,
            scarf_sway_z=-15.0 * eff_steer,
            star_bob_z=0.015 * s3,
            star_spin_deg=t * 160.0,
            windup_spin_deg=t * 240.0,
            gem_pulse=1.05 + 0.06 * s2,
            cloud_puff_scale=1.02 + 0.03 * s2,
        )

    # ------------------------------------------------------------------
    # 3. drift_carve — Deep power-slide carving into a hairpin
    # ------------------------------------------------------------------
    elif state == "drift_carve":
        # Default to a bold right carve when steer == 0 so showcases are iconic.
        eff_steer = steer_c if abs(steer_c) > 1e-4 else 0.88
        carve_dir = 1.0 if eff_steer >= 0.0 else -1.0
        mag = abs(eff_steer)
        chatter = math.sin(TAU * 9.0 * t)

        m_off = (
            -0.08 * eff_steer + 0.008 * chatter,
            -0.04 * mag,
            -0.065 * mag + 0.014 * s3 * h_amp,
        )
        m_rot = (
            (-5.5 * mag + 1.6 * chatter) * pitch_m,
            (27.0 * eff_steer + 2.2 * s3) * bank_m,
            (-24.0 * eff_steer - 3.0 * carve_dir * s2),
        )
        m_scl = (1.0 + 0.055 * mag * sq_m, 1.0 - 0.03 * mag, 1.0 - 0.075 * mag * sq_m)

        r_off = (0.075 * eff_steer, 0.01, -0.04 * mag)
        r_rot = (
            -12.0 * mag * r_lean,
            18.0 * eff_steer * r_lean,
            14.0 * eff_steer,  # Rider looks into the apex!
        )

        mp_kw = dict(
            wing_flap=-0.22 * mag,
            wing_sweep=0.55 * mag,
            wing_tip_flex=0.45 * chatter,
            thruster_power=1.25 + 0.18 * mag,
            thruster_flicker=0.10,
            wheel_spin_deg=t * 480.0,
            wheel_cant_deg=18.0 * eff_steer,
            hover_ring_pulse=1.18 + 0.08 * s4,
            hover_ring_z=-0.015,
            spinner_deg=t * 900.0,
            spoiler_pitch=14.0 * mag,
            spoiler_yaw=16.0 * eff_steer,
            spoiler_lift=0.6 * mag,
            ram_brace_y=0.025 * mag,
        )
        rp_kw = dict(
            body_squash=(1.04, 0.98, 0.94),
            body_pitch=-7.0 * mag * r_lean,
            body_roll=12.0 * eff_steer * r_lean,
            hands_offset=(0.04 * eff_steer, 0.03, 0.025),
            hands_rot=(-8.0, 14.0 * eff_steer, -14.0 * eff_steer),
            hands_spread=1.12,
            feet_offset=(-0.02 * eff_steer, 0.0, 0.0),
            wing_flap=0.45 * s4,
            hat_lift=0.018 * mag,
            hat_rot=(-8.0 * mag, -14.0 * eff_steer, 6.0 * eff_steer),
            monocle_tilt=-10.0 * eff_steer,
            mustache_perk=0.35,
            mustache_twitch=0.45,
            ear_sweep=0.65 * mag,
            ear_wiggle=0.35 * chatter,
            tail_wag_z=-28.0 * eff_steer + 10.0 * s4,
            tail_lift_x=8.0,
            tail_whip=-1.2 * eff_steer,
            cape_billow=0.92,
            cape_flutter=0.80 * s4,
            cape_sway_z=-28.0 * eff_steer,
            scarf_billow=1.0,
            scarf_flutter=0.90 * s4,
            scarf_sway_z=-32.0 * eff_steer,
            star_bob_z=0.02 * s4,
            star_spin_deg=t * 260.0,
            windup_spin_deg=t * 420.0,
            gem_pulse=1.12 + 0.08 * s4,
            cloud_puff_scale=1.06,
        )

    # ------------------------------------------------------------------
    # 4. charge_crouch — Coiled Kirby Air Ride boost-charge compression
    # ------------------------------------------------------------------
    elif state == "charge_crouch":
        c = _clamp(charge_c, 0.15, 1.4)
        tremble_x = math.sin(TAU * 13.0 * t)
        tremble_y = math.cos(TAU * 11.0 * t)
        pulse_hot = 0.5 + 0.5 * s4

        m_off = (
            0.014 * c * ch_shk * tremble_x,
            -0.06 * c + 0.008 * c * ch_shk * tremble_y,
            -0.14 * c + 0.010 * c * s4,
        )
        m_rot = (
            (-11.0 * c + 2.0 * c * tremble_y) * pitch_m,
            (10.0 * steer_c + 2.5 * c * ch_shk * tremble_x) * bank_m,
            -8.0 * steer_c,
        )
        m_scl = (
            1.0 + 0.14 * c * sq_m,
            1.0 - 0.11 * c * sq_m,
            1.0 - 0.22 * c * sq_m,
        )

        r_off = (0.008 * c * tremble_x, 0.03 * c, -0.095 * c)
        r_rot = (
            -18.0 * c * r_lean,
            6.0 * steer_c + 2.0 * c * tremble_x,
            -5.0 * steer_c,
        )
        r_scl = (1.0 + 0.11 * c, 1.0 + 0.06 * c, 1.0 - 0.16 * c)

        mp_kw = dict(
            wing_flap=-0.55 * c,
            wing_sweep=0.65 * c,
            wing_spread=1.0 + 0.08 * c,
            wing_tip_flex=0.55 * c * tremble_x,
            thruster_power=1.35 + 0.65 * c * pulse_hot,
            thruster_flicker=0.16 * c,
            wheel_spin_deg=t * 120.0,
            wheel_cant_deg=-12.0 * c,
            wheel_tuck_z=-0.03 * c,
            hover_ring_pulse=1.22 + 0.18 * c * pulse_hot,
            hover_ring_z=-0.02 * c,
            spinner_deg=t * (900.0 + 600.0 * c),
            spoiler_pitch=24.0 * c,
            spoiler_lift=0.8 * c,
            ram_brace_y=0.055 * c,
            ram_scale=1.0 + 0.08 * c,
        )
        rp_kw = dict(
            body_squash=(1.12, 1.06, 0.84),
            body_pitch=-12.0 * c * r_lean,
            hands_offset=(0.0, 0.045 * c, -0.035 * c),
            hands_rot=(-22.0 * c, 0.0, 0.0),
            hands_spread=1.10,
            feet_offset=(0.0, -0.015 * c, 0.0),
            wing_flap=-0.45 * c + 0.35 * c * tremble_x,
            hat_lift=-0.018 * c,
            hat_rot=(-10.0 * c, 3.0 * tremble_x, 0.0),
            monocle_jiggle=0.45 * c,
            mustache_perk=0.55 * c,
            mustache_twitch=0.75 * c,
            ear_sweep=0.85 * c,
            ear_wiggle=0.50 * c * tremble_x,
            tail_wag_z=12.0 * c * tremble_x,
            tail_lift_x=-14.0 * c,
            tail_whip=0.8 * c * tremble_x,
            cape_billow=0.45 * c,
            cape_flutter=0.85 * c * tremble_x,
            scarf_billow=0.55 * c,
            scarf_flutter=0.95 * c * tremble_x,
            star_bob_z=-0.02 * c + 0.015 * pulse_hot,
            star_spin_deg=t * 540.0,
            star_pulse=1.18 + 0.22 * c * pulse_hot,
            windup_spin_deg=t * (720.0 + 480.0 * c),
            gem_pulse=1.18 + 0.25 * c * pulse_hot,
            cloud_puff_scale=1.0 - 0.08 * c + 0.06 * pulse_hot,
        )

    # ------------------------------------------------------------------
    # 5. boost_snap — Explosive charge release & high-G supersonic surge
    # ------------------------------------------------------------------
    elif state == "boost_snap":
        snap = _pulse(u, 0.0, 0.22, 0.92)
        sustain = 0.45 + 0.55 * snap
        rebound = _damped_osc(u, 2.5, 4.0) * 0.25
        pwr = _clamp(0.7 + 0.45 * charge_c, 0.7, 1.35) * bst_m

        m_off = (0.015 * steer_c, 0.18 * sustain * pwr, 0.075 * sustain + 0.02 * rebound)
        m_rot = (
            (13.5 * sustain + 3.5 * rebound) * pitch_m,
            (14.0 * steer_c) * bank_m,
            -7.0 * steer_c,
        )
        m_scl = (
            1.0 - 0.12 * sustain * sq_m,
            1.0 + 0.24 * sustain * pwr,
            1.0 - 0.10 * sustain * sq_m,
        )

        # Rider slammed slightly back against G-forces, then leans heroically in.
        r_off = (0.0, -0.075 * sustain, 0.045 * sustain * r_bounce)
        r_rot = (
            15.0 * sustain * r_lean - 6.0 * (1.0 - sustain),
            8.0 * steer_c,
            -5.0 * steer_c,
        )
        r_scl = (0.92, 1.12 + 0.06 * sustain, 0.96)

        mp_kw = dict(
            wing_flap=-0.35 * sustain,
            wing_sweep=0.95 * sustain,
            wing_spread=0.90,
            wing_tip_flex=-0.75 * sustain,
            thruster_power=1.65 + 0.75 * sustain,
            thruster_flicker=0.14,
            wheel_spin_deg=t * 960.0,
            wheel_cant_deg=14.0 * sustain,
            hover_ring_pulse=0.84 + 0.30 * snap,
            spinner_deg=t * 1620.0,
            spoiler_pitch=-16.0 * sustain,
            ram_brace_y=0.06 * sustain,
            ram_scale=1.08,
        )
        rp_kw = dict(
            body_squash=(0.91, 1.15, 0.96),
            body_pitch=10.0 * sustain * r_lean,
            hands_offset=(0.0, -0.03 * sustain, 0.045 * sustain),
            hands_rot=(18.0 * sustain, 0.0, 0.0),
            hands_spread=1.16,
            feet_offset=(0.0, 0.03 * sustain, 0.015 * sustain),
            feet_rot=(-14.0 * sustain, 0.0, 0.0),
            wing_flap=-0.55 * sustain + 0.25 * s4,
            hat_lift=0.045 * snap,
            hat_rot=(18.0 * sustain, -6.0 * snap, 0.0),
            monocle_tilt=12.0 * sustain,
            mustache_perk=0.75 * sustain,
            mustache_twitch=0.65,
            ear_sweep=1.0 * sustain,
            tail_wag_z=8.0 * s4,
            tail_lift_x=-20.0 * sustain,
            tail_whip=1.1 * s4,
            cape_billow=1.15 * sustain,
            cape_flutter=1.0 * s4,
            scarf_billow=1.22 * sustain,
            scarf_flutter=1.1 * s4,
            star_bob_z=0.035 * sustain,
            star_spin_deg=t * 900.0,
            star_pulse=1.35 * sustain + 0.9 * (1.0 - sustain),
            windup_spin_deg=t * 1260.0,
            gem_pulse=1.35,
            cloud_puff_scale=1.14,
        )

    # ------------------------------------------------------------------
    # 6. ramp_takeoff — Skyward launch vault off a star ramp
    # ------------------------------------------------------------------
    elif state == "ramp_takeoff":
        arc = math.sin(math.pi * u)
        kick = _pulse(u, 0.0, 0.30, 1.0)
        lift = 0.14 + 0.24 * arc

        m_off = (0.03 * steer_c, 0.05 * arc, lift * h_amp)
        m_rot = (
            (22.0 + 12.0 * kick + 6.0 * pitch_c) * pitch_m,
            (12.0 * steer_c + 4.0 * math.sin(TAU * u)) * bank_m,
            -6.0 * steer_c,
        )
        m_scl = (0.94, 1.08 + 0.06 * kick, 1.08 + 0.06 * kick)

        r_off = (0.0, -0.025 * arc, 0.075 * arc * r_bounce)
        r_rot = (-8.0 * arc + 6.0 * kick, 5.0 * steer_c, 0.0)
        r_scl = (0.94, 0.98, 1.09 + 0.05 * kick)

        mp_kw = dict(
            wing_flap=0.75 * arc,
            wing_sweep=-0.18 * arc,
            wing_spread=1.14 + 0.06 * arc,
            wing_tip_flex=0.75 * kick,
            thruster_power=1.45 + 0.35 * kick,
            thruster_flicker=0.08,
            wheel_spin_deg=t * 420.0,
            wheel_cant_deg=32.0 * arc,
            wheel_tuck_z=0.035 * arc,
            hover_ring_pulse=1.15 + 0.15 * kick,
            spinner_deg=t * 1080.0,
            spoiler_pitch=-12.0 * arc,
        )
        rp_kw = dict(
            body_squash=(0.94, 0.98, 1.10),
            hands_offset=(0.0, 0.02, 0.075 * arc + 0.02),
            hands_rot=(26.0 * arc + 10.0, 0.0, 0.0),
            hands_spread=1.20,
            feet_offset=(0.0, -0.02 * arc, -0.02 * arc),
            feet_rot=(-18.0 * arc, 0.0, 0.0),
            wing_flap=0.85 * math.sin(TAU * 2.0 * t) + 0.35,
            hat_lift=0.065 * arc + 0.015,
            hat_rot=(12.0 * arc, -6.0 * arc, 0.0),
            monocle_tilt=-8.0 * arc,
            mustache_perk=0.65,
            ear_perk=0.75 * arc,
            ear_sweep=0.30,
            tail_wag_z=16.0 * s2,
            tail_lift_x=-18.0 * arc,
            cape_billow=0.95,
            cape_flutter=0.70 * s3,
            scarf_billow=1.05,
            scarf_flutter=0.80 * s3,
            star_bob_z=0.04 * arc,
            star_spin_deg=t * 480.0,
            star_pulse=1.22,
            windup_spin_deg=t * 540.0,
            gem_pulse=1.20,
            cloud_puff_scale=1.12,
            cloud_bob_z=0.03 * arc,
        )

    # ------------------------------------------------------------------
    # 7. soar_flight — Effortless high-altitude Kirby Air Ride gliding
    # ------------------------------------------------------------------
    elif state == "soar_flight":
        glide_wave = s1
        wing_beat = math.sin(TAU * 1.0 * t + 0.35)
        eff_steer = steer_c if abs(steer_c) > 1e-4 else 0.32 * math.sin(TAU * 0.5 * t)

        m_off = (0.05 * eff_steer, 0.02, (0.18 + 0.085 * glide_wave) * h_amp)
        m_rot = (
            (6.5 + 14.0 * pitch_c + 3.5 * c1) * pitch_m,
            (21.0 * eff_steer + 3.5 * s1) * bank_m,
            -10.0 * eff_steer,
        )
        m_scl = (1.03, 1.02, 0.98)

        r_off = (0.02 * eff_steer, 0.01, 0.032 * math.sin(TAU * 1.0 * t - 0.5) * r_bounce)
        r_rot = (
            -4.0 + 7.0 * pitch_c + 2.5 * c1,
            12.0 * eff_steer * r_lean,
            -6.0 * eff_steer,
        )

        mp_kw = dict(
            wing_flap=0.68 * wing_beat,
            wing_sweep=-0.12 + 0.18 * pitch_c,
            wing_spread=1.18,
            wing_tip_flex=0.78 * math.cos(TAU * 1.0 * t + 0.35),
            thruster_power=0.88 + 0.14 * s2,
            thruster_flicker=0.04,
            wheel_spin_deg=t * 140.0,
            wheel_cant_deg=42.0,  # Hover wheels cant flat into aero flight pods!
            wheel_tuck_z=0.045,
            hover_ring_pulse=1.10 + 0.08 * s1,
            spinner_deg=t * 540.0,
            spoiler_pitch=-8.0 + 5.0 * pitch_c,
        )
        rp_kw = dict(
            body_pitch=-4.0 + 4.0 * pitch_c,
            hands_offset=(0.0, 0.015, 0.035 + 0.015 * wing_beat),
            hands_rot=(10.0 + 8.0 * wing_beat, 8.0 * eff_steer, 0.0),
            hands_spread=1.18,
            feet_rot=(-10.0, 0.0, 0.0),
            wing_flap=0.75 * math.sin(TAU * 2.0 * t),
            wing_spread=1.18,
            hat_lift=0.018 + 0.010 * glide_wave,
            hat_rot=(4.0 + 3.0 * c1, 6.0 * eff_steer, 0.0),
            monocle_tilt=4.0 * eff_steer,
            mustache_perk=0.45,
            ear_sweep=0.35,
            ear_perk=0.30,
            tail_wag_z=-12.0 * eff_steer + 8.0 * s1,
            tail_lift_x=-6.0 + 5.0 * c1,
            cape_billow=0.88,
            cape_flutter=0.42 * s2,
            cape_sway_z=-14.0 * eff_steer,
            scarf_billow=0.96,
            scarf_flutter=0.52 * s2,
            scarf_sway_z=-16.0 * eff_steer,
            star_bob_z=0.025 * s1,
            star_spin_deg=t * 140.0,
            windup_spin_deg=t * 200.0,
            gem_pulse=1.08 + 0.06 * s1,
            cloud_puff_scale=1.10 + 0.05 * s1,
            cloud_bob_z=0.025 * s1,
        )

    # ------------------------------------------------------------------
    # 8. dive_tuck — Steep aerodynamic nose-dive to harvest airspeed
    # ------------------------------------------------------------------
    elif state == "dive_tuck":
        dive_extra = 10.0 * max(0.0, -pitch_c)
        buzz = math.sin(TAU * 12.0 * t)

        m_off = (0.01 * buzz, 0.08, -0.05 + 0.018 * s2)
        m_rot = (
            (-28.0 - dive_extra + 1.5 * buzz) * pitch_m,
            (16.0 * steer_c + 1.8 * buzz) * bank_m,
            -8.0 * steer_c,
        )
        m_scl = (0.91, 1.15, 0.92)

        r_off = (0.0, 0.065, -0.055)
        r_rot = (-24.0 * r_lean, 8.0 * steer_c, -4.0 * steer_c)
        r_scl = (0.93, 1.09, 0.90)

        mp_kw = dict(
            wing_flap=-0.50,
            wing_sweep=1.05,
            wing_spread=0.82,
            wing_tip_flex=-0.65 + 0.18 * buzz,
            thruster_power=1.40 + 0.15 * s4,
            thruster_flicker=0.12,
            wheel_spin_deg=t * 840.0,
            wheel_cant_deg=48.0,
            wheel_tuck_z=0.05,
            hover_ring_pulse=0.82,
            spinner_deg=t * 1440.0,
            spoiler_pitch=-18.0,
            ram_brace_y=0.04,
        )
        rp_kw = dict(
            body_squash=(0.92, 1.10, 0.90),
            body_pitch=-16.0 * r_lean,
            hands_offset=(0.0, 0.055, -0.035),
            hands_rot=(-26.0, 0.0, 0.0),
            hands_spread=0.86,
            feet_offset=(0.0, -0.03, 0.02),
            feet_rot=(-22.0, 0.0, 0.0),
            wing_flap=-0.65,
            wing_spread=0.84,
            hat_lift=-0.015,
            hat_rot=(-14.0, 2.0 * buzz, 0.0),
            mustache_perk=0.20,
            mustache_twitch=0.55,
            ear_sweep=1.10,
            tail_wag_z=4.0 * buzz,
            tail_lift_x=-22.0,
            cape_billow=1.12,
            cape_flutter=1.05 * buzz,
            scarf_billow=1.18,
            scarf_flutter=1.15 * buzz,
            star_bob_z=-0.015,
            star_spin_deg=t * 720.0,
            windup_spin_deg=t * 960.0,
            gem_pulse=1.14,
            cloud_puff_scale=0.92,
        )

    # ------------------------------------------------------------------
    # 9. low_lift_flutter — Urgent frantic flapping when glide runs low
    # ------------------------------------------------------------------
    elif state == "low_lift_flutter":
        flap = math.sin(TAU * 4.0 * t)
        flap_c = math.cos(TAU * 4.0 * t)
        sink_wave = math.sin(TAU * 1.0 * t)

        m_off = (0.02 * s2, -0.02, 0.04 + 0.065 * flap + 0.035 * sink_wave)
        m_rot = (
            (10.0 + 8.5 * flap_c) * pitch_m,
            (9.0 * s2 + 12.0 * steer_c) * bank_m,
            -6.0 * steer_c + 4.0 * s2,
        )
        m_scl = (1.0 - 0.04 * flap, 1.0, 1.0 + 0.06 * flap)

        r_off = (0.0, 0.0, 0.048 * math.sin(TAU * 4.0 * t - 0.35) * r_bounce)
        r_rot = (-4.0 + 9.0 * flap, 7.0 * s2, 0.0)

        mp_kw = dict(
            wing_flap=1.25 * flap,
            wing_sweep=-0.10,
            wing_spread=1.12 + 0.08 * flap,
            wing_tip_flex=1.35 * flap_c,
            thruster_power=0.65 + 0.45 * max(0.0, flap),
            thruster_flicker=0.22,
            wheel_spin_deg=t * 280.0,
            wheel_cant_deg=24.0 + 14.0 * flap,
            hover_ring_pulse=0.92 + 0.16 * max(0.0, flap),
            spinner_deg=t * 600.0,
            spoiler_pitch=10.0 * flap,
        )
        rp_kw = dict(
            body_squash=(1.0 - 0.05 * flap, 1.0, 1.0 + 0.07 * flap),
            hands_offset=(0.0, 0.02, 0.045 + 0.055 * flap),
            hands_rot=(18.0 + 28.0 * flap, 0.0, 0.0),
            hands_spread=1.22,
            feet_offset=(0.0, 0.015 * flap, 0.022 * abs(flap)),
            feet_rot=(16.0 * flap, 0.0, 0.0),
            wing_flap=1.35 * flap,
            wing_spread=1.22,
            hat_lift=0.055 * max(0.0, -flap_c) + 0.015,
            hat_rot=(10.0 * flap_c, 8.0 * s2, 0.0),
            monocle_jiggle=0.65,
            mustache_perk=0.35,
            mustache_twitch=0.80,
            ear_perk=0.55 + 0.35 * flap,
            ear_wiggle=0.75 * flap,
            tail_wag_z=24.0 * flap,
            tail_lift_x=14.0 * flap,
            tail_whip=1.0 * flap_c,
            cape_billow=0.65 + 0.25 * flap,
            cape_flutter=1.05 * flap,
            scarf_billow=0.72 + 0.25 * flap,
            scarf_flutter=1.15 * flap,
            star_bob_z=0.038 * flap,
            star_spin_deg=t * 520.0,
            windup_spin_deg=t * 640.0,
            gem_pulse=1.0 + 0.15 * abs(flap),
            cloud_puff_scale=1.06 + 0.08 * flap,
            cloud_bob_z=0.03 * flap,
        )

    # ------------------------------------------------------------------
    # 10. stall_wobble — Aerodynamic stall warning & teetering pitch
    # ------------------------------------------------------------------
    elif state == "stall_wobble":
        wob_a = math.sin(TAU * 2.0 * t)
        wob_b = math.sin(TAU * 3.0 * t + 0.9)
        sputter = 0.5 + 0.5 * math.sin(TAU * 7.0 * t)

        m_off = (
            0.09 * wob_a,
            -0.04 + 0.025 * wob_b,
            -0.04 + 0.045 * math.cos(TAU * 2.0 * t) - 0.03 * abs(wob_b),
        )
        m_rot = (
            (15.0 + 11.0 * wob_b) * pitch_m,
            (19.0 * wob_a + 7.0 * wob_b) * bank_m,
            11.0 * math.cos(TAU * 2.0 * t),
        )
        m_scl = (1.0 + 0.04 * wob_b, 0.97, 1.0 - 0.04 * wob_b)

        r_off = (-0.045 * wob_a, -0.02, 0.035 * abs(wob_b) * r_bounce)
        r_rot = (12.0 + 9.0 * wob_b, -15.0 * wob_a, 14.0 * wob_b)

        mp_kw = dict(
            wing_flap=0.55 * wob_b,
            wing_sweep=-0.22,
            wing_tip_flex=0.95 * wob_a,
            thruster_power=0.25 + 0.35 * sputter,
            thruster_flicker=0.35,
            wheel_spin_deg=t * 90.0,
            wheel_cant_deg=18.0 * wob_a,
            hover_ring_pulse=0.78 + 0.22 * sputter,
            spinner_deg=t * 210.0,
            spoiler_pitch=16.0 * wob_b,
            spoiler_yaw=14.0 * wob_a,
        )
        rp_kw = dict(
            body_squash=(1.04, 0.96, 0.96),
            body_roll=-12.0 * wob_a,
            hands_offset=(0.04 * wob_a, 0.01, 0.065),
            hands_rot=(24.0 + 16.0 * wob_b, 22.0 * wob_a, 12.0 * wob_a),
            hands_spread=1.26,
            feet_rot=(14.0 * wob_a, 0.0, 0.0),
            wing_flap=0.85 * wob_b,
            hat_lift=0.075 + 0.03 * abs(wob_a),
            hat_rot=(16.0 + 8.0 * wob_b, -20.0 * wob_a, 10.0 * wob_b),
            monocle_tilt=-16.0 * wob_a,
            monocle_jiggle=0.95,
            mustache_perk=-0.25,
            mustache_twitch=0.95,
            ear_perk=0.90,
            ear_wiggle=1.10 * wob_b,
            tail_wag_z=30.0 * wob_a,
            tail_lift_x=22.0,
            tail_whip=1.2 * wob_b,
            cape_billow=0.55,
            cape_flutter=1.10 * wob_b,
            cape_sway_z=24.0 * wob_a,
            scarf_billow=0.65,
            scarf_flutter=1.20 * wob_b,
            scarf_sway_z=28.0 * wob_a,
            star_bob_z=0.04 * wob_b,
            star_spin_deg=t * 180.0,
            windup_spin_deg=t * 95.0,
            gem_pulse=0.82 + 0.28 * sputter,
            cloud_puff_scale=1.12,
        )

    # ------------------------------------------------------------------
    # 11. quick_spin_twirl — Snappy 360-degree Quick Spin attack!
    # ------------------------------------------------------------------
    elif state == "quick_spin_twirl":
        # Crisp ease-in-out 360° spin per 1.0s cycle, with snappy attack.
        spin_u = _smoothstep(0.0, 0.88, u)
        spin_deg = 360.0 * spin_u
        spin_vel = _pulse(u, 0.0, 0.35, 0.88)
        hop = math.sin(math.pi * _clamp(u / 0.90, 0.0, 1.0))

        m_off = (0.0, 0.0, 0.16 * hop * h_amp)
        m_rot = (
            (8.0 * math.sin(TAU * spin_u)) * pitch_m,
            (14.0 * math.cos(TAU * spin_u) * spin_vel) * bank_m,
            spin_deg,
        )
        m_scl = (1.0 + 0.10 * spin_vel, 1.0 + 0.10 * spin_vel, 1.0 - 0.06 * spin_vel)

        # Rider adds extra buoyant follow-through twist!
        r_off = (0.0, 0.0, 0.065 * hop * r_bounce)
        r_rot = (-6.0 * spin_vel, 0.0, 18.0 * math.sin(TAU * u))
        r_scl = (1.0 + 0.06 * spin_vel, 1.0 + 0.06 * spin_vel, 1.04)

        mp_kw = dict(
            wing_flap=0.45 * spin_vel,
            wing_spread=1.18 + 0.06 * spin_vel,
            wing_tip_flex=0.65 * spin_vel,
            thruster_power=1.45 + 0.45 * spin_vel,
            thruster_flicker=0.12,
            wheel_spin_deg=t * 720.0,
            wheel_cant_deg=26.0 * spin_vel,
            hover_ring_pulse=1.28 * spin_vel + 1.0 * (1.0 - spin_vel),
            spinner_deg=t * 1440.0,
            spoiler_yaw=18.0 * spin_vel,
            ram_scale=1.12,
        )
        rp_kw = dict(
            hands_offset=(0.0, 0.02, 0.045 * spin_vel),
            hands_rot=(12.0 * spin_vel, 0.0, 22.0 * spin_vel),
            hands_spread=1.28,
            wing_flap=0.90 * spin_vel,
            wing_spread=1.24,
            hat_lift=0.055 * hop,
            hat_rot=(8.0 * spin_vel, 0.0, -28.0 * spin_vel),
            monocle_tilt=10.0 * spin_vel,
            mustache_perk=0.70 * spin_vel,
            ear_sweep=0.50 * spin_vel,
            tail_wag_z=-34.0 * spin_vel,
            tail_lift_x=12.0 * spin_vel,
            tail_whip=-1.3 * spin_vel,
            cape_billow=1.18 * spin_vel + 0.25,
            cape_flutter=0.80 * s4,
            cape_sway_z=-35.0 * spin_vel,
            scarf_billow=1.24 * spin_vel + 0.25,
            scarf_flutter=0.90 * s4,
            scarf_sway_z=-38.0 * spin_vel,
            star_bob_z=0.04 * hop,
            star_spin_deg=t * 1080.0,
            star_pulse=1.32,
            windup_spin_deg=t * 1080.0,
            gem_pulse=1.28,
            cloud_puff_scale=1.15,
        )

    # ------------------------------------------------------------------
    # 12. rail_grind_surf — Stylish sideways rail-grind surfing!
    # ------------------------------------------------------------------
    elif state == "rail_grind_surf":
        surf_dir = 1.0 if steer_c >= 0.0 else -1.0
        balance = math.sin(TAU * 2.0 * t)
        rail_buzz = math.sin(TAU * 14.0 * t)

        m_off = (0.025 * balance, 0.02, -0.05 + 0.008 * rail_buzz)
        m_rot = (
            (-3.5 + 2.5 * c2) * pitch_m,
            (11.0 * balance + 10.0 * steer_c) * bank_m,
            surf_dir * (28.0 + 4.5 * s1),
        )
        m_scl = (1.02, 1.04, 0.95)

        # Rider counter-balances stylishly like a sky-snowboarder!
        r_off = (-0.03 * balance, 0.0, -0.02 + 0.015 * abs(balance))
        r_rot = (
            -7.0 * r_lean,
            -14.0 * balance * r_lean,
            -surf_dir * 22.0 + 6.0 * balance,
        )

        mp_kw = dict(
            wing_flap=0.25 * balance,
            wing_sweep=0.48,
            wing_tip_flex=0.35 * rail_buzz,
            thruster_power=1.42 + 0.16 * s4,
            thruster_flicker=0.14,
            wheel_spin_deg=t * 720.0,
            wheel_cant_deg=-10.0 * balance,
            hover_ring_pulse=1.22 + 0.08 * rail_buzz,
            hover_ring_z=-0.02,
            spinner_deg=t * 1080.0,
            spoiler_pitch=10.0,
            spoiler_yaw=-12.0 * surf_dir,
        )
        rp_kw = dict(
            body_squash=(1.04, 1.0, 0.94),
            body_roll=-10.0 * balance,
            hands_offset=(0.03 * balance, 0.01, 0.05),
            hands_rot=(10.0, -20.0 * balance, 16.0 * surf_dir),
            hands_spread=1.26,
            feet_rot=(0.0, 8.0 * balance, 10.0 * surf_dir),
            wing_flap=0.45 * balance,
            hat_lift=0.014,
            hat_rot=(-4.0, -12.0 * balance, -8.0 * surf_dir),
            monocle_tilt=-8.0 * balance,
            mustache_perk=0.50,
            ear_sweep=0.55,
            tail_wag_z=24.0 * balance,
            tail_lift_x=8.0,
            cape_billow=0.95,
            cape_flutter=0.75 * s4,
            cape_sway_z=-22.0 * surf_dir + 10.0 * balance,
            scarf_billow=1.05,
            scarf_flutter=0.85 * s4,
            scarf_sway_z=-26.0 * surf_dir + 12.0 * balance,
            star_bob_z=0.02 * abs(balance),
            star_spin_deg=t * 360.0,
            windup_spin_deg=t * 540.0,
            gem_pulse=1.18,
            cloud_puff_scale=1.06,
        )

    # ------------------------------------------------------------------
    # 13. perfect_landing — Crisp cushioned touchdown & poised rebound!
    # ------------------------------------------------------------------
    elif state == "perfect_landing":
        # Impact squash peaks at u=0.18, crisp elastic rebound peaks at u=0.52.
        squash = _pulse(u, 0.0, 0.18, 0.44)
        rebound = _pulse(u, 0.30, 0.56, 0.96)
        settle = squash - 0.45 * rebound

        m_off = (0.0, 0.04 * rebound, -0.145 * squash + 0.065 * rebound)
        m_rot = (
            (-7.0 * squash + 4.5 * rebound) * pitch_m,
            (4.0 * steer_c) * bank_m,
            -3.0 * steer_c,
        )
        m_scl = (
            1.0 + 0.14 * squash * sq_m - 0.04 * rebound,
            1.0 + 0.09 * squash * sq_m + 0.03 * rebound,
            1.0 - 0.19 * squash * sq_m + 0.07 * rebound,
        )

        # Rider absorbs cleanly with knee-bend, then snaps proudly upright.
        r_off = (0.0, 0.015 * squash, -0.075 * squash + 0.045 * rebound * r_bounce)
        r_rot = (-10.0 * squash * r_lean + 4.0 * rebound, 0.0, 0.0)
        r_scl = (
            1.0 + 0.10 * squash - 0.03 * rebound,
            1.0 + 0.06 * squash,
            1.0 - 0.14 * squash + 0.06 * rebound,
        )

        mp_kw = dict(
            wing_flap=-0.45 * squash + 0.40 * rebound,
            wing_spread=1.0 + 0.10 * squash + 0.06 * rebound,
            wing_tip_flex=-0.50 * squash + 0.45 * rebound,
            thruster_power=1.15 + 0.55 * rebound,
            thruster_flicker=0.05,
            wheel_spin_deg=t * 360.0,
            wheel_cant_deg=0.0,
            wheel_tuck_z=-0.03 * squash,
            hover_ring_pulse=1.32 * squash + 1.08 * rebound + (1.0 - squash - rebound),
            hover_ring_z=-0.025 * squash,
            spinner_deg=t * 720.0,
            spoiler_pitch=10.0 * squash - 6.0 * rebound,
        )
        rp_kw = dict(
            body_squash=(1.0 + 0.10 * squash, 1.0 + 0.05 * squash, 1.0 - 0.13 * squash + 0.05 * rebound),
            hands_offset=(0.0, 0.02 * squash, -0.025 * squash + 0.055 * rebound),
            hands_rot=(-10.0 * squash + 18.0 * rebound, 0.0, 0.0),
            hands_spread=1.0 + 0.14 * rebound,
            wing_flap=0.55 * rebound,
            hat_lift=-0.015 * squash + 0.045 * rebound,
            hat_rot=(-6.0 * squash + 10.0 * rebound, 5.0 * rebound, 0.0),
            monocle_tilt=6.0 * rebound,
            mustache_perk=0.65 * rebound + 0.20,
            ear_perk=0.65 * rebound,
            ear_sweep=0.35 * squash,
            tail_wag_z=18.0 * rebound * math.sin(TAU * 2.0 * u),
            tail_lift_x=-8.0 * settle,
            cape_billow=0.55 + 0.35 * rebound,
            cape_flutter=0.45 * s3,
            scarf_billow=0.62 + 0.35 * rebound,
            scarf_flutter=0.50 * s3,
            star_bob_z=-0.02 * squash + 0.04 * rebound,
            star_spin_deg=t * 360.0,
            star_pulse=1.0 + 0.30 * rebound,
            windup_spin_deg=t * 360.0,
            gem_pulse=1.0 + 0.32 * rebound,
            cloud_puff_scale=1.0 + 0.10 * rebound,
        )

    # ------------------------------------------------------------------
    # 14. hard_bonk — Comedic cartoon wall-bonk crush & dazed recoil
    # ------------------------------------------------------------------
    elif state == "hard_bonk":
        crush = _pulse(u, 0.0, 0.14, 0.42)
        daze = _pulse(u, 0.18, 0.55, 1.0)
        shudder = math.exp(-4.5 * u) * math.sin(TAU * 12.0 * u)
        daze_sway = math.sin(TAU * 2.0 * u) * daze

        m_off = (
            0.035 * shudder + 0.04 * daze_sway,
            -0.22 * crush - 0.07 * daze,
            0.055 * crush - 0.045 * daze,
        )
        m_rot = (
            (19.0 * crush - 6.0 * daze + 5.0 * shudder) * pitch_m,
            (14.0 * shudder + 12.0 * daze_sway) * bank_m,
            -12.0 * crush + 9.0 * daze_sway,
        )
        m_scl = (
            1.0 + 0.18 * crush * sq_m,
            1.0 - 0.22 * crush * sq_m,
            1.0 + 0.15 * crush * sq_m,
        )

        # Rider whipped forward on impact, then flung back dazed!
        r_off = (0.04 * shudder, 0.06 * crush - 0.05 * daze, 0.07 * crush)
        r_rot = (-20.0 * crush + 16.0 * daze, 18.0 * daze_sway, -10.0 * daze_sway)
        r_scl = (1.0 + 0.14 * crush, 1.0 - 0.16 * crush, 1.0 + 0.10 * crush)

        mp_kw = dict(
            wing_flap=-0.75 * crush + 0.35 * shudder,
            wing_sweep=-0.45 * crush,
            wing_spread=1.18 * crush + 0.94 * (1.0 - crush),
            wing_tip_flex=1.2 * shudder,
            thruster_power=0.18 + 0.18 * abs(shudder),
            thruster_flicker=0.40,
            wheel_spin_deg=-90.0 * crush,
            wheel_cant_deg=-22.0 * crush + 10.0 * daze_sway,
            hover_ring_pulse=0.72 + 0.25 * crush,
            spinner_deg=-120.0 * crush,
            spoiler_pitch=24.0 * crush,
            ram_brace_y=-0.08 * crush,
            ram_recoil_pitch=16.0 * crush + 8.0 * shudder,
            ram_scale=1.14 * crush + 1.0 * (1.0 - crush),
        )
        rp_kw = dict(
            body_squash=(1.0 + 0.14 * crush, 1.0 - 0.14 * crush, 1.0 + 0.08 * crush),
            body_roll=14.0 * daze_sway,
            hands_offset=(0.03 * shudder, -0.03, 0.08 * crush + 0.03 * daze),
            hands_rot=(32.0 * crush + 14.0 * daze, 18.0 * daze_sway, 0.0),
            hands_spread=1.28,
            feet_offset=(0.0, 0.04 * daze, 0.025 * crush),
            feet_rot=(20.0 * crush, 0.0, 0.0),
            wing_flap=-0.85 * crush + 0.45 * daze_sway,
            # Top hat pops dramatically off the head & tilts askew!
            hat_lift=0.17 * crush + 0.085 * daze,
            hat_rot=(24.0 * crush - 14.0 * daze, 28.0 * crush + 22.0 * daze_sway, -18.0 * daze),
            monocle_tilt=22.0 * crush - 16.0 * daze_sway,
            monocle_jiggle=1.25,
            mustache_perk=-0.55,
            mustache_twitch=1.10,
            ear_perk=0.95 * crush,
            ear_sweep=0.65 * daze,
            ear_wiggle=1.2 * shudder,
            tail_wag_z=28.0 * shudder,
            tail_lift_x=28.0 * crush,
            tail_whip=1.3 * shudder,
            cape_billow=0.85 * crush + 0.20,
            cape_flutter=1.1 * shudder,
            scarf_billow=0.95 * crush + 0.25,
            scarf_flutter=1.2 * shudder,
            star_bob_z=0.06 * crush,
            star_spin_deg=-180.0 * u,
            windup_spin_deg=-90.0 * crush,
            gem_pulse=0.72 + 0.22 * abs(shudder),
            cloud_puff_scale=1.18 * crush + 0.94 * (1.0 - crush),
        )

    # ------------------------------------------------------------------
    # 15. cannon_ballistic — Star-Cannon corkscrew ballistic launch!
    # ------------------------------------------------------------------
    elif state == "cannon_ballistic":
        corkscrew = (t * 360.0) % 360.0
        rumble = math.sin(TAU * 15.0 * t)

        m_off = (0.015 * rumble, 0.14, 0.26 + 0.03 * s2)
        m_rot = (
            (34.0 + 3.0 * s2) * pitch_m,
            corkscrew,
            0.0,
        )
        m_scl = (0.85, 1.28, 0.85)

        r_off = (0.0, -0.04, -0.045)
        r_rot = (-20.0 * r_lean, 0.0, 0.0)
        r_scl = (0.90, 1.15, 0.90)

        mp_kw = dict(
            wing_flap=-0.60,
            wing_sweep=1.15,
            wing_spread=0.76,
            wing_tip_flex=-0.80,
            thruster_power=2.10 + 0.25 * rumble,
            thruster_flicker=0.18,
            wheel_spin_deg=t * 1440.0,
            wheel_cant_deg=55.0,
            wheel_tuck_z=0.06,
            hover_ring_pulse=0.76,
            spinner_deg=t * 2160.0,
            spoiler_pitch=-22.0,
            ram_brace_y=0.07,
            ram_scale=1.12,
        )
        rp_kw = dict(
            body_squash=(0.89, 1.16, 0.90),
            body_pitch=-16.0 * r_lean,
            hands_offset=(0.0, 0.04, -0.04),
            hands_rot=(-26.0, 0.0, 0.0),
            hands_spread=0.84,
            feet_rot=(-24.0, 0.0, 0.0),
            wing_flap=-0.75,
            wing_spread=0.80,
            hat_lift=-0.02,
            hat_rot=(-16.0, 0.0, 0.0),
            mustache_perk=0.55,
            mustache_twitch=0.90,
            ear_sweep=1.20,
            tail_lift_x=-26.0,
            tail_whip=1.2 * rumble,
            cape_billow=1.30,
            cape_flutter=1.25 * rumble,
            scarf_billow=1.35,
            scarf_flutter=1.30 * rumble,
            star_bob_z=-0.02,
            star_spin_deg=t * 1440.0,
            star_pulse=1.35,
            windup_spin_deg=t * 1800.0,
            gem_pulse=1.40,
            cloud_puff_scale=0.88,
        )

    # ------------------------------------------------------------------
    # 16. signature_flourish — Bespoke hero ability / victory flourish!
    # ------------------------------------------------------------------
    elif state == "signature_flourish":
        flourish = str(cprof["flourish"])
        arc = math.sin(math.pi * u)
        peak = _pulse(u, 0.05, 0.45, 0.95)
        sparkle = 0.5 + 0.5 * s4

        if flourish == "sugar_flutter":
            # Mr. Flying Jelly Bean: graceful mid-air lift, jaunty top-hat tip,
            # sparkling fairy-wing flutter, proud mustache flourish!
            m_off = (0.04 * s1, 0.02, 0.14 + 0.08 * arc)
            m_rot = (8.0 * peak * pitch_m, 9.0 * s1 * bank_m, 14.0 * s1)
            m_scl = (1.02, 1.02, 1.0 + 0.04 * arc)

            r_off = (0.0, 0.0, 0.12 * arc + 0.03 * s3)
            r_rot = (6.0 * peak, -8.0 * peak, 16.0 * math.sin(TAU * u))
            r_scl = (0.96, 0.98, 1.07 * peak + 1.0 * (1.0 - peak))

            mp_kw = dict(
                wing_flap=0.85 * math.sin(TAU * 3.0 * t),
                wing_spread=1.18,
                wing_tip_flex=0.90 * math.cos(TAU * 3.0 * t),
                thruster_power=1.30 + 0.25 * sparkle,
                wheel_spin_deg=t * 360.0,
                wheel_cant_deg=30.0 * peak,
                hover_ring_pulse=1.22 + 0.12 * sparkle,
                spinner_deg=t * 720.0,
            )
            rp_kw = dict(
                body_squash=(0.95, 0.98, 1.08),
                hands_offset=(0.03 * peak, 0.03, 0.085 * peak),
                hands_rot=(26.0 * peak, -14.0 * peak, 12.0 * peak),
                hands_spread=1.22,
                feet_rot=(-14.0 * arc, 0.0, 0.0),
                wing_flap=1.15 * math.sin(TAU * 4.0 * t),
                wing_spread=1.26,
                # Signature noble top-hat tip!
                hat_lift=0.11 * peak + 0.015,
                hat_rot=(-22.0 * peak, 24.0 * peak, 18.0 * peak),
                monocle_tilt=-12.0 * peak,
                mustache_perk=0.95 * peak + 0.2,
                mustache_twitch=0.45,
                star_spin_deg=t * 540.0,
                windup_spin_deg=t * 540.0,
                gem_pulse=1.25,
                cloud_puff_scale=1.15,
            )

        elif flourish == "star_spark":
            # Pip: joyful star-jump pop with blazing spinning antenna_star!
            hop = math.sin(math.pi * u)
            m_off = (0.0, 0.0, 0.10 + 0.10 * hop)
            m_rot = (10.0 * hop * pitch_m, 8.0 * s2 * bank_m, 0.0)
            m_scl = (0.96, 1.04, 1.06)
            r_off = (0.0, 0.0, 0.16 * hop)
            r_rot = (-6.0 * hop, 0.0, 360.0 * _smoothstep(0.10, 0.85, u))
            r_scl = (0.94, 0.96, 1.12 * hop + 1.0 * (1.0 - hop))
            mp_kw = dict(
                wing_flap=0.75 * s3,
                wing_spread=1.14,
                thruster_power=1.45,
                hover_ring_pulse=1.30 * hop + 1.0 * (1.0 - hop),
                spinner_deg=t * 900.0,
                wheel_spin_deg=t * 480.0,
            )
            rp_kw = dict(
                hands_offset=(0.0, 0.02, 0.095 * hop + 0.02),
                hands_rot=(34.0 * hop + 10.0, 0.0, 0.0),
                hands_spread=1.26,
                feet_rot=(-20.0 * hop, 0.0, 0.0),
                star_bob_z=0.055 * hop,
                star_spin_deg=t * 1080.0,
                star_pulse=1.48 * peak + 1.0 * (1.0 - peak),
                hat_lift=0.05 * hop,
                wing_flap=0.9 * s4,
                windup_spin_deg=t * 720.0,
                gem_pulse=1.25,
                cloud_puff_scale=1.14,
            )

        elif flourish == "updraft":
            # Nimba: serene rising updraft swirl with billowing scarf & cloud puffs!
            swirl = (t * 180.0) % 360.0
            m_off = (0.04 * c1, 0.04 * s1, 0.22 + 0.10 * arc)
            m_rot = (8.0 * s1 * pitch_m, 10.0 * c1 * bank_m, 16.0 * s1)
            r_off = (0.0, 0.0, 0.14 * arc + 0.03 * s2)
            r_rot = (8.0 * peak, 6.0 * s1, 18.0 * c1)
            mp_kw = dict(
                wing_flap=0.80 * s2,
                wing_spread=1.22,
                wing_tip_flex=0.90 * c2,
                thruster_power=1.25,
                wheel_cant_deg=42.0,
                hover_ring_pulse=1.24 + 0.10 * s2,
                spinner_deg=t * 640.0,
            )
            rp_kw = dict(
                hands_offset=(0.0, 0.02, 0.065 * peak),
                hands_rot=(22.0 * peak, 10.0 * s2, 0.0),
                hands_spread=1.24,
                scarf_billow=1.30,
                scarf_flutter=1.05 * s3,
                scarf_sway_z=30.0 * s1,
                cloud_puff_scale=1.28 * peak + 1.04 * (1.0 - peak),
                cloud_bob_z=0.045 * arc,
                cape_billow=1.15,
                wing_flap=0.75 * s2,
                star_spin_deg=swirl,
                windup_spin_deg=t * 360.0,
                gem_pulse=1.20,
            )

        elif flourish == "afterburner":
            # Blitz: crouch-and-ignite daredevil flare with whipping fox tail!
            ignite = _pulse(u, 0.20, 0.48, 0.96)
            coil = _pulse(u, 0.0, 0.16, 0.30)
            m_off = (0.0, 0.16 * ignite - 0.06 * coil, 0.08 * ignite - 0.08 * coil)
            m_rot = ((15.0 * ignite - 10.0 * coil) * pitch_m, 6.0 * s3 * bank_m, 0.0)
            m_scl = (1.0 + 0.10 * coil - 0.10 * ignite, 1.0 - 0.08 * coil + 0.20 * ignite, 1.0 - 0.14 * coil)
            r_off = (0.0, 0.04 * coil - 0.05 * ignite, -0.05 * coil + 0.06 * ignite)
            r_rot = (-18.0 * coil + 12.0 * ignite, 0.0, 0.0)
            mp_kw = dict(
                wing_sweep=0.95 * ignite,
                thruster_power=1.2 + 1.15 * ignite,
                thruster_flicker=0.16,
                wheel_spin_deg=t * 1080.0,
                spoiler_pitch=16.0 * coil - 16.0 * ignite,
                spinner_deg=t * 1620.0,
                hover_ring_pulse=1.25,
            )
            rp_kw = dict(
                body_squash=(0.94, 1.12, 0.96),
                hands_offset=(0.0, 0.04, 0.04 * ignite),
                hands_rot=(20.0 * ignite - 16.0 * coil, 0.0, 0.0),
                hands_spread=1.22,
                ear_sweep=1.05 * ignite + 0.4 * coil,
                ear_perk=0.4 * coil,
                tail_wag_z=34.0 * s4,
                tail_lift_x=-14.0 * ignite + 14.0 * coil,
                tail_whip=1.4 * c4,
                cape_billow=1.15 * ignite,
                scarf_billow=1.20 * ignite,
                windup_spin_deg=t * 960.0,
                gem_pulse=1.32,
            )

        elif flourish == "ground_pound":
            # Bolder: rise, heavy fist slam, resonant crystal chest-gem shockwave!
            rise = _pulse(u, 0.0, 0.28, 0.50)
            slam = _pulse(u, 0.42, 0.58, 0.92)
            m_off = (0.0, 0.0, 0.20 * rise - 0.16 * slam)
            m_rot = ((10.0 * rise - 8.0 * slam) * pitch_m, 0.0, 0.0)
            m_scl = (1.0 + 0.18 * slam, 1.0 + 0.14 * slam, 1.0 + 0.08 * rise - 0.22 * slam)
            r_off = (0.0, 0.02 * slam, 0.10 * rise - 0.08 * slam)
            r_rot = (8.0 * rise - 16.0 * slam, 0.0, 0.0)
            mp_kw = dict(
                thruster_power=1.0 + 0.8 * slam,
                hover_ring_pulse=1.45 * slam + 1.0 * (1.0 - slam),
                ram_brace_y=0.07 * slam,
                ram_scale=1.16 * slam + 1.0 * (1.0 - slam),
                wheel_tuck_z=0.04 * rise - 0.03 * slam,
                spinner_deg=t * 720.0,
            )
            rp_kw = dict(
                body_squash=(1.0 + 0.12 * slam, 1.0 + 0.08 * slam, 1.0 - 0.14 * slam),
                hands_offset=(0.0, 0.04 * slam, 0.10 * rise - 0.08 * slam),
                hands_rot=(32.0 * rise - 28.0 * slam, 0.0, 0.0),
                hands_spread=1.22,
                gem_pulse=1.0 + 0.52 * slam + 0.18 * rise,
                star_pulse=1.35,
                windup_spin_deg=t * 480.0,
            )

        elif flourish == "phase_dash":
            # Vesper: phantom afterimage dart with dramatic sweeping twilight cape!
            dash = _pulse(u, 0.12, 0.42, 0.88)
            m_off = (0.08 * math.sin(TAU * u), 0.16 * dash, 0.10 * dash)
            m_rot = (-6.0 * dash * pitch_m, 22.0 * dash * bank_m, -16.0 * dash)
            m_scl = (0.88, 1.24 * dash + 1.0 * (1.0 - dash), 0.94)
            r_off = (0.04 * dash, 0.03 * dash, 0.04 * dash)
            r_rot = (-14.0 * dash, 16.0 * dash, -10.0 * dash)
            mp_kw = dict(
                wing_sweep=1.10 * dash,
                wing_spread=0.88,
                thruster_power=1.80 * dash + 0.85 * (1.0 - dash),
                thruster_flicker=0.14,
                spinner_deg=t * 1440.0,
                wheel_spin_deg=t * 960.0,
                hover_ring_pulse=1.20,
            )
            rp_kw = dict(
                body_pitch=-12.0 * dash,
                hands_offset=(0.0, -0.02, 0.03 * dash),
                hands_rot=(-12.0 * dash, 18.0 * dash, -16.0 * dash),
                hands_spread=1.24,
                ear_sweep=0.85 * dash,
                cape_billow=1.32 * dash + 0.35,
                cape_flutter=1.05 * s4,
                cape_sway_z=-34.0 * dash,
                scarf_billow=1.25 * dash + 0.3,
                star_spin_deg=t * 720.0,
                windup_spin_deg=t * 720.0,
                gem_pulse=1.30,
            )

        else:  # "overclock" (Tock)
            # Tock: crisp clockwork piston-pops & hyper-revving windup_key!
            tick = math.sin(TAU * 4.0 * t)
            tick_pop = max(0.0, tick)
            m_off = (0.0, 0.05 * peak, 0.07 + 0.055 * tick_pop)
            m_rot = ((6.0 * tick_pop) * pitch_m, (5.0 * s2) * bank_m, 0.0)
            m_scl = (1.0 - 0.05 * tick_pop, 1.0 + 0.08 * peak, 1.0 + 0.07 * tick_pop)
            r_off = (0.0, 0.0, 0.065 * tick_pop)
            r_rot = (-4.0 + 6.0 * tick_pop, 0.0, 12.0 * s2)
            mp_kw = dict(
                thruster_power=1.45 + 0.45 * tick_pop,
                thruster_flicker=0.14,
                spinner_deg=t * 2160.0,
                wheel_spin_deg=t * 1080.0,
                hover_ring_pulse=1.18 + 0.14 * tick_pop,
                spoiler_pitch=12.0 * tick,
            )
            rp_kw = dict(
                body_squash=(1.0 - 0.04 * tick_pop, 1.0, 1.0 + 0.06 * tick_pop),
                hands_offset=(0.0, 0.03, 0.055 * tick_pop),
                hands_rot=(20.0 * tick_pop, 0.0, 0.0),
                hands_spread=1.16,
                windup_spin_deg=t * 2160.0,
                star_spin_deg=t * 1080.0,
                star_pulse=1.25 + 0.15 * tick_pop,
                gem_pulse=1.25 + 0.15 * tick_pop,
            )

    # Apply subtle character energy scaling on rider root bounce if non-flourish
    if state != "signature_flourish" and r_energy != 1.0:
        r_rot = (
            r_rot[0] * _lerp(1.0, r_energy, 0.35),
            r_rot[1] * _lerp(1.0, r_energy, 0.35),
            r_rot[2],
        )

    machine_parts = _build_machine_parts(machine_id, mprof, t, **mp_kw)
    rider_parts = _build_rider_parts(character_id, cprof, t, **rp_kw)

    return {
        "machine_root": _tf(m_off, m_rot, m_scl),
        "rider_root": _tf(r_off, r_rot, r_scl),
        "machine_parts": machine_parts,
        "rider_parts": rider_parts,
    }


# ---------------------------------------------------------------------------
# Blender 5.2 rig helpers
# ---------------------------------------------------------------------------


def _normalize_node_name(name: str) -> str:
    """Strip Blender's duplicate numeric suffix (e.g. ``wings.001`` -> ``wings``)."""
    return _BLENDER_SUFFIX_RE.sub("", name)


def _iter_subtree(root: Any, *, exclude: Any = None) -> list[Any]:
    """Return ``root`` and all descendants, skipping ``exclude`` and its subtree."""
    if root is None:
        return []
    out: list[Any] = []
    stack = [root]
    visited: set[int] = set()
    while stack:
        obj = stack.pop()
        if obj is None or obj is exclude or id(obj) in visited:
            continue
        visited.add(id(obj))
        out.append(obj)
        children = getattr(obj, "children", None)
        if children:
            for ch in children:
                if ch is not exclude:
                    stack.append(ch)
    return out


def _snapshot_obj_rest(obj: Any) -> dict[str, Any]:
    loc = getattr(obj, "location", (0.0, 0.0, 0.0))
    scl = getattr(obj, "scale", (1.0, 1.0, 1.0))
    mode = getattr(obj, "rotation_mode", "XYZ")
    rot_eul = getattr(obj, "rotation_euler", (0.0, 0.0, 0.0))
    rot_quat = getattr(obj, "rotation_quaternion", (1.0, 0.0, 0.0, 0.0))
    rot_aa = getattr(obj, "rotation_axis_angle", (0.0, 1.0, 0.0, 0.0))
    return {
        "location": (float(loc[0]), float(loc[1]), float(loc[2])),
        "scale": (float(scl[0]), float(scl[1]), float(scl[2])),
        "rotation_mode": str(mode),
        "rotation_euler": (float(rot_eul[0]), float(rot_eul[1]), float(rot_eul[2])),
        "rotation_quaternion": (
            float(rot_quat[0]),
            float(rot_quat[1]),
            float(rot_quat[2]),
            float(rot_quat[3]),
        ),
        "rotation_axis_angle": (
            float(rot_aa[0]),
            float(rot_aa[1]),
            float(rot_aa[2]),
            float(rot_aa[3]),
        ),
    }


def capture_rest_map(machine_root: Any, rider_root: Any) -> dict[Any, dict[str, Any]]:
    """Capture original rest transforms for every object in a machine + rider rig.

    Returns a dictionary keyed by ``obj.name`` containing each object's rest
    location, rotation (quaternion/euler/axis-angle + mode), and scale so
    :func:`apply_pose_to_blender_rig` can apply any pose cleanly without drift.
    """
    rest_map: dict[Any, dict[str, Any]] = {}
    for obj in _iter_subtree(machine_root, exclude=rider_root):
        rest_map[obj.name] = _snapshot_obj_rest(obj)
    for obj in _iter_subtree(rider_root):
        rest_map[obj.name] = _snapshot_obj_rest(obj)
    return rest_map


def _extract_rest(obj: Any, rest_map: dict[Any, Any] | None, role: str, part_key: str) -> tuple[Vec3, Quat, Vec3]:
    """Resolve ``(rest_loc, rest_quat, rest_scale)`` from flexible ``rest_map`` formats."""
    entry: Any = None
    if rest_map:
        for candidate in (
            obj,
            getattr(obj, "name", None),
            (role, part_key),
            f"{role}:{part_key}",
            part_key,
        ):
            if candidate is not None and candidate in rest_map:
                entry = rest_map[candidate]
                break

    if entry is None:
        return (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), (1.0, 1.0, 1.0)

    # Support tuple/list form: (loc, rot, scale)
    if isinstance(entry, (tuple, list)) and len(entry) == 3:
        raw_loc, raw_rot, raw_scl = entry
        loc = (float(raw_loc[0]), float(raw_loc[1]), float(raw_loc[2]))
        scl = (float(raw_scl[0]), float(raw_scl[1]), float(raw_scl[2]))
        if len(raw_rot) == 4:
            quat = _quat_normalize(
                (float(raw_rot[0]), float(raw_rot[1]), float(raw_rot[2]), float(raw_rot[3]))
            )
        else:
            quat = _euler_xyz_to_quat(float(raw_rot[0]), float(raw_rot[1]), float(raw_rot[2]))
        return loc, quat, scl

    # Support dict form (from capture_rest_map or caller-authored dicts)
    if isinstance(entry, dict):
        raw_loc = entry.get("location", entry.get("loc", (0.0, 0.0, 0.0)))
        raw_scl = entry.get("scale", entry.get("scl", (1.0, 1.0, 1.0)))
        loc = (float(raw_loc[0]), float(raw_loc[1]), float(raw_loc[2]))
        scl = (float(raw_scl[0]), float(raw_scl[1]), float(raw_scl[2]))

        mode = str(entry.get("rotation_mode", getattr(obj, "rotation_mode", "QUATERNION")))
        if "rotation_quaternion" in entry and mode == "QUATERNION":
            rq = entry["rotation_quaternion"]
            quat = _quat_normalize((float(rq[0]), float(rq[1]), float(rq[2]), float(rq[3])))
        elif "rotation_euler" in entry and mode != "QUATERNION":
            reul = entry["rotation_euler"]
            quat = _euler_xyz_to_quat(float(reul[0]), float(reul[1]), float(reul[2]))
        elif "rotation_quaternion" in entry:
            rq = entry["rotation_quaternion"]
            quat = _quat_normalize((float(rq[0]), float(rq[1]), float(rq[2]), float(rq[3])))
        elif "rot" in entry:
            rr = entry["rot"]
            if len(rr) == 4:
                quat = _quat_normalize((float(rr[0]), float(rr[1]), float(rr[2]), float(rr[3])))
            else:
                quat = _euler_xyz_to_quat(float(rr[0]), float(rr[1]), float(rr[2]))
        else:
            quat = (1.0, 0.0, 0.0, 0.0)
        return loc, quat, scl

    return (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), (1.0, 1.0, 1.0)


def _apply_delta_to_object(
    obj: Any,
    rest_loc: Vec3,
    rest_quat: Quat,
    rest_scl: Vec3,
    delta: TransformDict,
) -> None:
    """Apply a single local delta transform dict onto a Blender object."""
    off = delta.get("offset", (0.0, 0.0, 0.0))
    rot_deg = delta.get("rot_deg", (0.0, 0.0, 0.0))
    scl = delta.get("scale", (1.0, 1.0, 1.0))

    obj.location = (
        rest_loc[0] + float(off[0]),
        rest_loc[1] + float(off[1]),
        rest_loc[2] + float(off[2]),
    )
    obj.scale = (
        rest_scl[0] * max(0.05, float(scl[0])),
        rest_scl[1] * max(0.05, float(scl[1])),
        rest_scl[2] * max(0.05, float(scl[2])),
    )

    q_delta = _euler_xyz_to_quat(
        math.radians(float(rot_deg[0])),
        math.radians(float(rot_deg[1])),
        math.radians(float(rot_deg[2])),
    )
    q_final = _quat_normalize(_quat_mul(rest_quat, q_delta))

    mode = str(getattr(obj, "rotation_mode", "QUATERNION"))
    if mode == "QUATERNION":
        obj.rotation_quaternion = q_final
    elif mode == "AXIS_ANGLE":
        obj.rotation_axis_angle = _quat_to_axis_angle(q_final)
    elif mode == "XYZ":
        obj.rotation_euler = _quat_to_euler_xyz(q_final)
    else:
        # Non-XYZ Euler orders: use Blender's mathutils if running inside Blender.
        try:
            from mathutils import Quaternion as _BlenderQuat  # type: ignore

            obj.rotation_euler = _BlenderQuat(q_final).to_euler(mode)
        except Exception:
            obj.rotation_euler = _quat_to_euler_xyz(q_final)


def apply_pose_to_blender_rig(
    machine_root: Any,
    rider_root: Any,
    rest_map: dict[Any, Any] | None,
    pose: PoseDict,
) -> None:
    """Apply a pose from :func:`eval_state_pose` onto a Blender machine + rider rig.

    Handles Blender 5.2 glTF imports seamlessly:
      * Respects ``QUATERNION``, ``XYZ``/Euler, and ``AXIS_ANGLE`` rotation modes.
      * Strips Blender's ``.001`` duplicate-name suffixes when matching GLB node
        names under ``machine_root`` vs ``rider_root`` (e.g. ``wings`` on both
        ``sky_chariot`` and ``mr_flying_jelly_bean``).
      * Skips ``rider_root``'s subtree when traversing ``machine_root`` so the
        helper works whether ``rider_root`` is parented to ``machine_root`` or not.
      * Resets any rig part absent from ``pose`` back to its exact ``rest_map``
        transform so switching states between frames leaves zero stale motion.
    """
    identity_tf = _tf()

    if machine_root is not None:
        m_root_delta = pose.get("machine_root", identity_tf)
        rl, rq, rs = _extract_rest(machine_root, rest_map, "machine", "root")
        _apply_delta_to_object(machine_root, rl, rq, rs, m_root_delta)

        m_parts: dict[str, TransformDict] = pose.get("machine_parts", {})
        for obj in _iter_subtree(machine_root, exclude=rider_root):
            if obj is machine_root:
                continue
            key = _normalize_node_name(getattr(obj, "name", ""))
            delta = m_parts.get(key, identity_tf)
            rl, rq, rs = _extract_rest(obj, rest_map, "machine", key)
            _apply_delta_to_object(obj, rl, rq, rs, delta)

    if rider_root is not None:
        r_root_delta = pose.get("rider_root", identity_tf)
        rl, rq, rs = _extract_rest(rider_root, rest_map, "rider", "root")
        _apply_delta_to_object(rider_root, rl, rq, rs, r_root_delta)

        r_parts: dict[str, TransformDict] = pose.get("rider_parts", {})
        for obj in _iter_subtree(rider_root):
            if obj is rider_root:
                continue
            key = _normalize_node_name(getattr(obj, "name", ""))
            delta = r_parts.get(key, identity_tf)
            rl, rq, rs = _extract_rest(obj, rest_map, "rider", key)
            _apply_delta_to_object(obj, rl, rq, rs, delta)
