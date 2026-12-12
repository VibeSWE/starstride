"""Bake the service deck for the ride selector as one mesh, batched by material."""
from math import cos, pi, sin, tau
from pathlib import Path

from generate_maps import GltfBuilder, MeshBuilder

MODEL = Path(__file__).resolve().parents[1] / "assets/models/garage/service_deck.glb"


def ring(mesh, inner, outer, y, material, span=tau, offset=0., segments=64):
    def point(radius, angle):
        return radius * cos(angle), y, radius * sin(angle)

    strip = mesh.prim(material)
    for i in range(segments):
        a, b = (offset + span * j / segments for j in (i, i + 1))
        strip.add_quad_flat(point(inner, a), point(inner, b), point(outer, b), point(outer, a))


def build():
    scene = GltfBuilder("ServiceDeck")
    for name, color, glow in [
        ("Hull", "182748", None), ("Trim", "405d8a", None),
        ("Deck", "253c69", None), ("Porcelain", "b6d8ef", None),
        ("Cyan", "54f6ff", (0.08, 0.8, 1.0)), ("Amber", "ffb12a", (0.65, 0.25, 0.01)),
        ("Lamp", "f1fcff", (0.9, 1.0, 1.0)),
    ]:
        scene.add_material(name, [v / 255 for v in bytes.fromhex(color)], emissive=glow)
    mesh = MeshBuilder()
    box = mesh.add_box
    # A recessed launch cradle, two concentric light strips and timing marks.
    box((0, -0.57, 0), (55, 0.5, 40), "Hull")
    for y, r, top, h, material in [
        (-0.33, 2.50, 2.35, 0.14, "Trim"), (-0.19, 2.35, 2.33, 0.05, "Cyan"),
        (-0.14, 2.33, 2.17, 0.14, "Deck"), (0, 2.17, 2.08, 0.05, "Porcelain"),
        (0.05, 2.03, 2.00, 0.05, "Hull"), (0.10, 1.66, 1.61, 0.04, "Trim"),
    ]:
        mesh.add_cylinder((0, y, 0), r, top, h, 64, material, cap_bottom=False)
    ring(mesh, 1.51, 1.56, 0.143, "Cyan")
    ring(mesh, 1.22, 1.24, 0.143, "Porcelain")
    for i in range(12):
        ring(mesh, 1.71, 1.95, 0.104, "Deck", 0.48, i * tau / 12, 5)
        ring(mesh, 1.74, 1.90, 0.109, "Amber" if i % 3 == 0 else "Cyan",
             0.18, i * tau / 12 + 0.15, 3)
    # Recessed star in the centre gives the hovering machine a contact reference.
    for i in range(10):
        def star(n):
            angle = n * pi / 5
            radius = 1.07 if n % 2 == 0 else 0.58
            return radius * sin(angle), 0.144, radius * cos(angle)

        mesh.prim("Deck").add_tri_flat((0., 0.144, 0.), star(i), star(i + 1))
    ring(mesh, 2.84, 2.90, -0.313, "Trim")
    for side in (-1, 1):
        for i in range(4):
            ring(mesh, 2.98, 3.10, -0.313, "Amber", 0.128, side * pi / 2 + i * 0.17 - 0.33, 3)
        # Runway rails and inset lamps.
        for x, width, material in [(3.63, 0.39, "Trim"), (3.36, 0.05, "Cyan"),
                                   (2.91, 0.06, "Trim"), (6.4, 0.88, "Deck")]:
            box((side * x, -0.32, 0), (width, 0.02, 18), material)
        for m in range(-4, 5):
            box((side * 3.63, -0.30, m * 1.25), (0.22, 0.03, 0.52), "Lamp")
            box((side * 4.7, -0.32, m * 1.25), (1.6, 0.02, 0.04), "Trim")
        for i in range(5):
            box((side * (2.6 + i * 0.27), -0.29, -3.3), (0.14, 0.03, 0.87),
                "Amber", side * -0.42)
    # Curved sill, gantry uprights and open windows out onto the course sky.
    for i in range(-5, 6):
        a = i * 0.335

        def wall(x, y, z, w, h, d, mat):
            box((x * cos(a) + z * sin(a), y, z * cos(a) - x * sin(a)), (w, h, d), mat, a)

        wall(0, 0.43, -6.4, 2.2, 1.52, 0.42, "Deck")
        wall(0, 1.28, -6.4, 2.22, 0.18, 0.58, "Trim")
        wall(0, 1.18, -6.08, 2.07, 0.06, 0.07, "Cyan")
        wall(0, 0.48, -6.12, 1.38, 0.52, 0.09, "Hull")
        for j in range(-2, 3):
            wall(j * 0.21, 0.48, -6.06, 0.11, 0.26, 0.08, "Trim")
        wall(0.99, 3.15, -6.35, 0.23, 6.86, 0.52, "Hull")
        wall(0.99, 2.49, -6.01, 0.08, 1.33, 0.12, "Lamp")
        wall(0, 5.15, -6.3, 2.24, 0.55, 0.62, "Trim")
        wall(0, 4.82, -6.25, 1.43, 0.11, 0.38, "Cyan")
    scene.add_mesh_node("LaunchCradle", mesh)
    MODEL.parent.mkdir(exist_ok=True)
    MODEL.write_bytes(scene.build_glb())


if __name__ == "__main__":
    build()
