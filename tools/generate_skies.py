"""Bake lightweight, single-draw, vertex-coloured sky meshes for the chase camera."""

import random
from math import cos, pi, sin, tau
from pathlib import Path

from generate_maps import GltfBuilder, MeshBuilder, srgb_to_linear

SKIES = Path(__file__).resolve().parents[1] / "assets/models/skies"
# From nadir to zenith. Match the falloff around the horizon to the fog tint.
STOPS = (-90, -14, -2, 4, 13, 26, 48, 90)
PALETTES = {
    "breeze": ("80b4ff", "9aeaff", "fffadd", "9ae9ff", "53bdff", "3388fc", "4557dc", "373799"),
    "sunset": ("502e82", "ff756a", "ffe497", "ff9965", "e45069", "9c427f", "432573", "1d1547"),
    "orbit": ("160f38", "3d2586", "b054ba", "5a379b", "282069", "151347", "100b31", "050820"),
}


class Sky:
    def __init__(self):
        self.mesh = MeshBuilder()
        self.p = self.mesh.prim("Sky")
        self.colors = bytearray()

    def vertex(self, pos, rgb):
        color = srgb_to_linear([c / 255 for c in bytes.fromhex(rgb)])
        self.colors.extend(round(c * 255) for c in color)
        return self.p.add_vertex(pos, tuple(-c for c in pos))

    def join(self, lower, upper):
        for i in range(len(lower)):
            self.p.indices.extend(
                (lower[i - 1], lower[i], upper[i], lower[i - 1], upper[i], upper[i - 1])
            )

    def dome(self, palette):
        last = None
        for altitude, color in zip(STOPS, palette):
            h = altitude * pi / 180
            row = [
                self.vertex((cos(a) * cos(h), sin(h), sin(a) * cos(h)), color)
                for a in (i * tau / 48 for i in range(48))
            ]
            if last:
                self.join(last, row)
            last = row

    def ellipsoid(self, center, radii, colors, sides=10, azimuth=0):
        last = None
        for i, color in enumerate(colors):
            h = pi * (i / (len(colors) - 1) - 0.5)
            row = []
            for j in range(sides):
                a = j * tau / sides
                d = (cos(a) * cos(h), sin(h), sin(a) * cos(h))
                x, y, z = (r * u for r, u in zip(radii, d))
                c, s = cos(azimuth), sin(azimuth)
                row.append(
                    self.vertex(
                        (center[0] + c * x - s * z, center[1] + y, center[2] + s * x + c * z), color
                    )
                )
            if last:
                self.join(last, row)
            last = row

    def clouds(self, rng, sunset):
        # Each bank has a long, cool underside and sunlit, scalloped tops.
        shade = (
            ("b04b85", "e96479", "ffac76", "ffde99")
            if sunset
            else ("a4c8fa", "d1edff", "fffef9", "ffffff")
        )
        for i in range(19):
            a = i * tau / 19 + rng.uniform(-0.07, 0.07)
            h = rng.uniform(0.04, 0.23) if i % 3 else rng.uniform(0.30, 0.45)
            s = rng.uniform(0.6, 1.15)
            for k in range(-2, 3):
                b = a + 0.057 * s * k
                r = (0.062 - abs(k) * 0.015) * s * rng.uniform(0.8, 1.2)
                self.ellipsoid(
                    (0.77 * cos(b), h + 0.46 * r, 0.77 * sin(b)),
                    (r * 0.85, r * 1.08, r * 1.25),
                    shade,
                    9,
                    b,
                )
            self.ellipsoid(
                (0.785 * cos(a), h - 0.013, 0.785 * sin(a)),
                (0.038 * s, 0.018 * s, 0.143 * s),
                shade,
                12,
                a,
            )

    def orbit(self, rng):
        # Four-point starbursts and a pair of ringed worlds at different bearings.
        for i in range(320):
            a, h = rng.random() * tau, rng.uniform(-0.24, 0.86)
            r = rng.uniform(0.001, 0.005) * (2 if i % 9 == 0 else 1)
            color = rng.choice(("ffeabe", "d8ddff", "89eaff"))
            cx, cz = 0.89 * cos(a), 0.89 * sin(a)
            middle = self.vertex((cx, h, cz), color)
            points = []
            for j in range(8):
                t = j * tau / 8
                d = r if j % 2 == 0 else r * 0.27
                points.append(
                    self.vertex(
                        (cx - d * cos(t) * sin(a), h + 1.45 * d * sin(t), cz + d * cos(t) * cos(a)),
                        color,
                    )
                )
            for j in range(8):
                self.p.indices.extend((middle, points[j - 1], points[j]))
        for a, h, r, colors in [
            (
                -0.42,
                0.14,
                0.106,
                (
                    "491880",
                    "5d2e9e",
                    "8751dc",
                    "c567cb",
                    "ed71be",
                    "ff93ab",
                    "ffcc9b",
                    "ffe3be",
                    "fff6db",
                ),
            ),
            (
                2.25,
                0.17,
                0.068,
                (
                    "332b79",
                    "43449f",
                    "5064c3",
                    "518eed",
                    "50c9ed",
                    "7be7fa",
                    "abefff",
                    "d3faff",
                    "eaffff",
                ),
            ),
        ]:
            x, z = 0.66 * cos(a), 0.66 * sin(a)
            self.ellipsoid((x, h, z), (r, r, r), colors, 32)
            for size, width, color in [(1.35, 0.24, "ffc59f"), (1.74, 0.06, "fdf6ff")]:
                rings = []
                for radius in (size, size + width):
                    d = radius * r
                    rings.append(
                        [
                            self.vertex(
                                (x + d * cos(t), h + d * 0.29 * sin(t + 0.7), z + d * sin(t)), color
                            )
                            for t in (i * tau / 56 for i in range(56))
                        ]
                    )
                self.join(*rings)

    def save(self, name):
        g = GltfBuilder(name)
        g.add_material("Sky", (1.0, 1.0, 1.0), double_sided=True)
        g.add_mesh_node("Horizon", self.mesh)
        view = g._add_buffer_view(self.colors, target=34962)
        g.meshes[0]["primitives"][0]["attributes"]["COLOR_0"] = len(g.accessors)
        g.accessors.append(
            {
                "bufferView": view,
                "componentType": 5121,
                "normalized": True,
                "count": len(self.p.positions),
                "type": "VEC4",
            }
        )
        (SKIES / f"{name}.glb").write_bytes(g.build_glb())


if __name__ == "__main__":
    SKIES.mkdir(parents=True, exist_ok=True)
    for name, palette in PALETTES.items():
        sky = Sky()
        rng = random.Random(448)
        sky.dome(palette)
        if name == "orbit":
            sky.orbit(rng)
        else:
            sky.clouds(rng, name == "sunset")
            sky.ellipsoid(
                (0.32, 0.175, -0.80),
                (0.058,) * 3,
                ("ffb759", "ffe69b", "fffbd2", "fffdf8", "ffffff"),
                32,
            )
        sky.save(name)
