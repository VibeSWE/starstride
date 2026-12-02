"""Shared authoritative 1,600 m (10x area) organic Mega City Trial Island field.

Every biome builder (Neon 4 #1..#10), Rust heightfield port (Opus 5.5 #8),
and interactive catalog (Astra 6.2 #6..#7) shares these exact coordinates,
coastline outline, and continuous smooth height/color functions so all 10
regions blend seamlessly with zero circular seams or floating geometry.

Coordinate convention: glTF +Y up, 1 unit = 1 meter, North = -Z, East = +X.
Playable island radius ~800 m (1,600 m diameter), ocean out to 1,250 m.
"""

import math

ISLAND_RADIUS = 800.0
OCEAN_RADIUS = 1250.0

BIOME_CENTERS = {
    "city": (0.0, 0.0, 240.0),
    "forest": (-420.0, -340.0, 260.0),
    "volcano": (430.0, -340.0, 270.0),
    "western": (-430.0, 340.0, 270.0),
    "harbor": (420.0, 350.0, 260.0),
    "glacier": (0.0, -540.0, 220.0),
    "meadows": (0.0, 520.0, 220.0),
    "sky_citadel": (0.0, -90.0, 140.0),  # Floating at y = 165 m
    "cavern": (0.0, -280.0, 220.0),      # Subterranean underpass y = -16..+12 m
}

GARAGE_ANCHORS = {
    "city_turntable_garage": (125.0, 82.0, "city"),
    "forest_root_vault": (-445.0, -370.0, "forest"),
    "volcano_forge_hangar": (320.0, -255.0, "volcano"),
    "western_roundhouse": (-330.0, 290.0, "western"),
    "harbor_drydock": (370.0, 390.0, "harbor"),
    "glacier_ice_chalet": (-45.0, -490.0, "glacier"),
    "meadows_barn_hangar": (55.0, 485.0, "meadows"),
    "cavern_turbo_bunker": (0.0, -280.0, "cavern"),
    "sky_vault_hangar": (0.0, -155.0, "sky_citadel"),
}


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def smoothstep(e0: float, e1: float, x: float) -> float:
    if e1 == e0:
        return 0.0
    t = clamp((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp3(a, b, t: float):
    return (lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t))


def hash2(ix: int, iz: int) -> float:
    n = (ix * 374761393 + iz * 668265263) ^ 0x5BF03635
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFFFF) / float(0x1000000)


def value_noise(x: float, z: float) -> float:
    ix, iz = math.floor(x), math.floor(z)
    fx, fz = x - ix, z - iz
    ux, uz = fx * fx * (3.0 - 2.0 * fx), fz * fz * (3.0 - 2.0 * fz)
    return lerp(
        lerp(hash2(ix, iz), hash2(ix + 1, iz), ux),
        lerp(hash2(ix, iz + 1), hash2(ix + 1, iz + 1), ux),
        uz,
    )


def fbm(x: float, z: float, octaves: int = 4) -> float:
    total, amp, freq, norm = 0.0, 0.5, 1.0, 0.0
    for _ in range(octaves):
        total += amp * (value_noise(x * freq, z * freq) * 2.0 - 1.0)
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return total / norm


def coast_radius(theta: float) -> float:
    """Organic 1,600 m asymmetric archipelago coastline with carved SE Harbor Bay."""
    base = 745.0
    base += 58.0 * math.sin(2.0 * theta + 0.52)
    base += 46.0 * math.cos(3.0 * theta - 0.68)
    base += 30.0 * math.sin(5.0 * theta + 1.20)
    base += 16.0 * math.cos(7.0 * theta - 0.35)
    # Deep SE Crescent Harbor Cove
    d_cove = math.atan2(math.sin(theta - 0.76), math.cos(theta - 0.76))
    cove = 195.0 * math.exp(-((d_cove / 0.32) ** 2))
    # Rocky Lighthouse promontory
    d_head = math.atan2(math.sin(theta - 0.36), math.cos(theta - 0.36))
    headland = 65.0 * math.exp(-((d_head / 0.16) ** 2))
    # SW Redrock canyon peninsula
    d_mesa = math.atan2(math.sin(theta - 2.38), math.cos(theta - 2.38))
    mesa_point = 54.0 * math.exp(-((d_mesa / 0.25) ** 2))
    # Far-north Glacier fjord cape
    d_north = math.atan2(math.sin(theta + math.pi * 0.5), math.cos(theta + math.pi * 0.5))
    north_cape = 48.0 * math.exp(-((d_north / 0.22) ** 2))
    return base - cove + headland + mesa_point + north_cape


def biome_weights(x: float, z: float) -> dict[str, float]:
    """Domain-warped smooth weights across all 7 ground biomes."""
    wx = x + 68.0 * fbm(x * 0.0028 + 3.1, z * 0.0028 - 1.7, 3)
    wz = z + 68.0 * fbm(x * 0.0028 - 5.4, z * 0.0028 + 2.9, 3)

    anchors = {
        "city": ((0.0, 0.0), 215.0, 1.45),
        "forest": ((-420.0, -340.0), 285.0, 1.12),
        "volcano": ((430.0, -340.0), 275.0, 1.14),
        "western": ((-430.0, 340.0), 285.0, 1.12),
        "harbor": ((420.0, 350.0), 275.0, 1.12),
        "glacier": ((0.0, -540.0), 235.0, 1.16),
        "meadows": ((0.0, 520.0), 235.0, 1.12),
    }
    raw = {}
    for name, ((cx, cz), sigma, bias) in anchors.items():
        d2 = (wx - cx) ** 2 + (wz - cz) ** 2
        raw[name] = bias * math.exp(-d2 / (2.0 * sigma * sigma))

    r_center = math.hypot(x, z)
    if r_center < 185.0:
        raw["city"] += 1.9 * smoothstep(185.0, 75.0, r_center)

    total = sum(raw.values()) + 1e-9
    return {k: v / total for k, v in raw.items()}


def dominant_biome(x: float, z: float, y: float = 0.0) -> str:
    if y >= 140.0 and math.hypot(x, z + 90.0) <= 155.0:
        return "sky_citadel"
    if y < -2.0 and abs(x) <= 180.0 and abs(z + 280.0) <= 70.0:
        return "cavern"
    w = biome_weights(x, z)
    return max(w, key=w.get)


def river_distance(x: float, z: float) -> float:
    pts = [
        (-520.0, -450.0),
        (-390.0, -320.0),
        (-250.0, -210.0),
        (-130.0, -80.0),
        (55.0, 110.0),
        (230.0, 240.0),
        (410.0, 385.0),
    ]
    best = 1e9
    for i in range(len(pts) - 1):
        ax, az = pts[i]
        bx, bz = pts[i + 1]
        vx, vz = bx - ax, bz - az
        l2 = vx * vx + vz * vz
        t = clamp(((x - ax) * vx + (z - az) * vz) / max(l2, 1e-6), 0.0, 1.0)
        best = min(best, math.hypot(x - (ax + t * vx), z - (az + t * vz)))
    return best


def terrain_height(x: float, z: float) -> float:
    """Continuous smooth organic 1,600 m Mega-Island elevation y(x, z)."""
    r = math.hypot(x, z)
    theta = math.atan2(z, x)
    cr = coast_radius(theta)
    shore_t = smoothstep(cr + 60.0, cr - 48.0, r)
    if shore_t <= 0.001:
        return -12.0

    w = biome_weights(x, z)
    n_broad = fbm(x * 0.0042, z * 0.0042, 4)
    n_detail = fbm(x * 0.012 + 11.7, z * 0.012 - 4.3, 3)

    # 1. City Downtown: sunlit terraced metropolitan valley (y = 2..14 m)
    city_h = 3.5 + 4.8 * n_broad + 1.2 * n_detail
    city_h = lerp(city_h, 2.0, smoothstep(170.0, 80.0, r))

    # 2. Whisperwood Forest (NW): sweeping lush rolling hills & valley glades (y = 4..44 m)
    h_f1 = 36.0 * math.exp(-(((x + 540.0) ** 2 + (z + 240.0) ** 2) / (2.0 * 115.0**2)))
    h_f2 = 40.0 * math.exp(-(((x + 290.0) ** 2 + (z + 490.0) ** 2) / (2.0 * 118.0**2)))
    h_tree = 22.0 * math.exp(-(((x + 445.0) ** 2 + (z + 370.0) ** 2) / (2.0 * 95.0**2)))
    forest_h = 6.0 + h_f1 + h_f2 + h_tree + 10.0 * n_broad + 2.6 * n_detail
    forest_h = lerp(forest_h, 5.5, smoothstep(75.0, 32.0, math.hypot(x + 310.0, z + 215.0)))

    # 3. Magma Volcano (NE): towering 145 m caldera peak with ribbed volcanic ridges
    vx, vz = x - 440.0, z + 360.0
    dv = math.hypot(vx, vz)
    v_ang = math.atan2(vz, vx)
    ridge = 1.0 + 0.16 * math.sin(5.0 * v_ang + 0.5) + 0.09 * math.cos(8.0 * v_ang - 0.3)
    cone = 148.0 * math.exp(-(((dv / ridge) / 172.0) ** 2.05))
    cone += 3.5 * math.sin(cone * 0.22) * smoothstep(20.0, 60.0, cone)
    crater = 46.0 * smoothstep(68.0, 28.0, dv)
    volcano_h = 6.0 + max(0.0, cone - crater) + 7.5 * n_broad * smoothstep(30.0, 210.0, dv)

    # 4. Redrock Mountain & Western Frontier (SW): colossal 115 m mesas & canyon pass
    def mesa(dist: float, peak: float, top_r: float, base_r: float) -> float:
        t = smoothstep(base_r, top_r, dist)
        layered = t + 0.05 * math.sin(t * math.pi * 7.0) * smoothstep(0.05, 0.9, t)
        return peak * clamp(layered, 0.0, 1.0)

    m1 = mesa(math.hypot((x + 520.0) * 0.90, (z - 430.0) * 1.02), 112.0, 62.0, 210.0)
    m2 = mesa(math.hypot((x + 555.0) * 0.95, (z - 205.0) * 0.85), 82.0, 42.0, 145.0)
    m3 = mesa(math.hypot((x + 295.0) * 0.92, (z - 525.0) * 1.12), 78.0, 38.0, 140.0)
    western_h = 5.5 + max(m1, m2, m3) + 6.5 * n_broad + 2.0 * n_detail
    # Wide sunlit Frontier Boomtown valley around (-320, +290)
    western_h = lerp(western_h, 4.5, smoothstep(115.0, 52.0, math.hypot(x + 320.0, z - 290.0)))
    # Carve deep canyon gulch under Railroad Trestle
    western_h -= 18.0 * smoothstep(75.0, 24.0, math.hypot((x + 415.0) * 1.1, (z - 355.0) * 0.72)) * smoothstep(6.0, 36.0, western_h)

    # 5. Coastal Harbor (SE): crescent bay & 28 m Lighthouse Bluff
    light_bluff = 28.0 * smoothstep(110.0, 36.0, math.hypot(x - 510.0, z - 360.0))
    harbor_h = 3.5 + light_bluff + 4.0 * n_broad + 1.0 * n_detail
    harbor_h = lerp(harbor_h, -4.5, smoothstep(175.0, 72.0, math.hypot(x - 455.0, z - 475.0)))

    # 6. Frostpeak Glacier Ridge (Far North): dramatic 125 m snow-capped alpine range + ski bowl
    dg = math.hypot((x - 10.0) * 0.72, (z + 565.0) * 1.15)
    g_peak = 122.0 * math.exp(-((dg / 155.0) ** 2.1))
    glacier_h = 10.0 + g_peak + 10.0 * n_broad + 3.0 * n_detail
    # Carve smooth frozen alpine skating basin at (0, -430)
    glacier_h = lerp(glacier_h, 9.0, smoothstep(90.0, 42.0, math.hypot(x, z + 430.0)))

    # 7. Emerald Windmill Meadows (Far South): lush Kirby rolling hills (y = 4..36 m)
    h_m1 = 28.0 * math.exp(-(((x + 95.0) ** 2 + (z - 545.0) ** 2) / (2.0 * 95.0**2)))
    h_m2 = 30.0 * math.exp(-(((x - 110.0) ** 2 + (z - 525.0) ** 2) / (2.0 * 95.0**2)))
    meadows_h = 5.0 + h_m1 + h_m2 + 7.5 * n_broad + 2.0 * n_detail

    h = (
        w["city"] * city_h
        + w["forest"] * forest_h
        + w["volcano"] * volcano_h
        + w["western"] * western_h
        + w["harbor"] * harbor_h
        + w["glacier"] * glacier_h
        + w["meadows"] * meadows_h
    )

    # Coastal scenic bluffs along non-harbor outer shoreline
    rim_bluff = 12.0 * smoothstep(cr - 140.0, cr - 55.0, r) * (1.0 - w["harbor"] * 0.85) * smoothstep(55.0, 12.0, h)
    h += rim_bluff

    # Carve winding river bed from Whisperwood through City into Harbor Bay
    if r > 120.0 and (x < 40.0 or z > 70.0):
        rd = river_distance(x, z)
        if rd < 28.0 and h < 36.0:
            h -= 5.8 * smoothstep(28.0, 8.0, rd) * smoothstep(36.0, 10.0, h)

    return lerp(-12.0, h, shore_t)


def terrain_color(x: float, z: float, y: float, slope: float) -> tuple[float, float, float, float]:
    """Vibrant sunlit Kirby Air Ride vertex color smoothly blended across all 7 ground biomes."""
    w = biome_weights(x, z)
    n = fbm(x * 0.010 + 7.2, z * 0.010 - 2.8, 3)

    c_city = (0.34, 0.85, 0.42) if math.hypot(x, z) > 120.0 else (0.95, 0.92, 0.83)
    c_forest = lerp3((0.18, 0.75, 0.30), (0.45, 0.89, 0.39), clamp(0.5 + n * 0.8, 0.0, 1.0))
    c_volcano = lerp3((0.24, 0.20, 0.26), (0.48, 0.25, 0.18), smoothstep(30.0, 115.0, y))
    band = 0.5 + 0.5 * math.sin(y * 0.32 + n * 1.4)
    c_western = lerp3((0.88, 0.43, 0.22), (0.97, 0.72, 0.36), band)
    c_harbor = lerp3((0.98, 0.89, 0.60), (0.36, 0.85, 0.44), smoothstep(7.0, 22.0, y))
    c_glacier = lerp3((0.76, 0.92, 1.0), (0.97, 0.99, 1.0), smoothstep(14.0, 60.0, y))
    c_meadows = lerp3((0.30, 0.86, 0.40), (0.58, 0.92, 0.42), clamp(0.5 + n * 0.9, 0.0, 1.0))

    col = [0.0, 0.0, 0.0]
    for k, c in (
        ("city", c_city),
        ("forest", c_forest),
        ("volcano", c_volcano),
        ("western", c_western),
        ("harbor", c_harbor),
        ("glacier", c_glacier),
        ("meadows", c_meadows),
    ):
        for i in range(3):
            col[i] += w[k] * c[i]

    sand_t = smoothstep(5.5, -0.5, y) * (1.0 - w["volcano"] * 0.85 - w["glacier"] * 0.85)
    col = list(lerp3(col, (0.98, 0.90, 0.62), clamp(sand_t, 0.0, 1.0)))

    rock_t = smoothstep(0.30, 0.66, slope)
    rock_col = lerp3((0.60, 0.56, 0.52), (0.82, 0.38, 0.20), w["western"])
    rock_col = lerp3(rock_col, (0.18, 0.15, 0.20), w["volcano"])
    rock_col = lerp3(rock_col, (0.58, 0.78, 0.95), w["glacier"])
    col = list(lerp3(col, rock_col, rock_t * 0.58))

    dv = math.hypot(x - 440.0, z + 360.0)
    if dv < 56.0 and y > 78.0:
        col = list(lerp3(col, (1.0, 0.44, 0.06), smoothstep(56.0, 30.0, dv)))

    return (clamp(col[0], 0.0, 1.0), clamp(col[1], 0.0, 1.0), clamp(col[2], 0.0, 1.0), 1.0)
