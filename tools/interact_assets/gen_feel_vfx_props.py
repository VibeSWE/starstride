"""Generate lightweight arcade effects in Blender coordinates (+Z up)."""
import math
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"


def finish(name, geometry, palette):
    vertices, faces, colors = [], [], []
    for points, color in geometry:
        faces.append(tuple(range(len(vertices), len(vertices) + len(points))))
        vertices.extend(points)
        colors.append(color)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    for label, rgb, metal, glow, alpha in palette:
        mat = bpy.data.materials.new(label)
        shader = mat.node_tree.nodes["Principled BSDF"]
        for slot in ("Base Color", "Emission Color"):
            shader.inputs[slot].default_value = (*rgb, 1)
        for slot, value in [("Metallic", metal), ("Roughness", .32),
                            ("Emission Strength", glow), ("Alpha", alpha)]:
            shader.inputs[slot].default_value = value
        mesh.materials.append(mat)
    for polygon, color in zip(mesh.polygons, colors):
        polygon.material_index = color
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.ops.export_scene.gltf(filepath=str(OUT / (name + ".glb")),
                              export_format='GLB', export_yup=True, export_apply=True,
                              export_draco_mesh_compression_enable=False)


SPARK = [("Amber", (1, .21, .014), .28, .85, 1),
         ("Gold", (1, .64, .09), .6, .95, 1),
         ("Platinum", (.92, .96, 1), .8, .65, 1)]


def spark(start, end, width):
    x, y, z = [a + .28 * (b - a) for a, b in zip(start, end)]
    crest = [(x-width, y, z), (x, y, z+width), (x+width, y, z), (x, y, z-width)]
    for i, p in enumerate(crest):
        q = crest[(i+1) % 4]
        yield [start, p, q], 1 + i % 2
        yield [q, p, end], 1 + i % 2


def drift():
    for side in (-1, 1):
        prev = None
        for i in range(17):
            t = i / 16
            x = side * (.38 + .75*t*t)
            y, z = -2.4*t, .04 + .24*t*t
            w = .009 + .055*math.sin(math.pi*t)
            row = [(x-w, y, z), (x, y, z+w*.45), (x+w, y, z)]
            if prev:
                for j in range(2):
                    yield [prev[j], row[j], row[j+1], prev[j+1]], j
            prev = row
        for k in range(3):
            yield from spark((x, y, z), (x+side*(.12+.24*k), y-.65+.12*k,
                                         z+.09+.1*k), .035-.006*k)


def scrape():
    for i in range(16):
        angle = -.18 + i*.064
        length = 1.3 + .21*((7*i) % 9)
        offset = -.07*(i % 4)
        yield from spark((.018*i, offset, .025*(i % 3)),
                         (length*math.sin(angle), offset-length*math.cos(angle),
                          .08+.12*((5*i) % 6)), .014+.004*(i % 4))


def halo():
    def point(r, a):
        return r*math.cos(a), r*math.sin(a), 0
    for i in range(48):
        a, b = [math.tau*j/48 for j in (i, i+1)]
        for lo, hi, color in [(1, 1.095, 0), (1.095, 1.11, 1)]:
            yield [point(lo, a), point(hi, a), point(hi, b), point(lo, b)], color
        if i % 12 == 0:
            for sign in (-1, 1):
                yield [point(1.15, a), point(1.24, a+sign*.14),
                       point(1.29, a+sign*.14), point(1.21, a)], 2


def hull(rings, sides, bands, cap):
    for lower, upper, color in zip(rings, rings[1:], bands):
        for i in range(sides):
            j = (i+1) % sides
            yield [lower[i], lower[j], upper[j], upper[i]], color
    yield rings[0][::-1], cap
    yield rings[-1], cap


def deck():
    outline = [(-5, -6), (5, -6), (6, -5), (6, 5),
               (5, 6), (-5, 6), (-6, 5), (-6, -5)]
    rings = [[(x*s, y*s, z) for x, y in outline] for s, z in
             [(.9, -.30), (1, .12), (1, .24), (.98, .48), (.95, .60)]]
    yield from hull(rings, 8, [0, 2, 0, 1], 1)
    for x in (-3.9, 3.9):
        for y in (-3.9, 3.9):
            rings = [[(x+r*math.cos(i*math.tau/8), y+r*math.sin(i*math.tau/8), z)
                      for i in range(8)] for r, z in
                     [(.51, -.60), (.58, -.55), (.59, -.48), (.82, -.30)]]
            yield from hull(rings, 8, [0, 2, 1], 2)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, build, palette in [
        ("drift_sparks", drift, SPARK), ("wall_scrape_sparks", scrape, SPARK),
        ("align_halo", halo, [("Emerald glass", (.02, .9, .38), .1, .85, .45),
                              ("Mint edge", (.28, 1, .64), .2, 1, .9), SPARK[1]]),
        ("moving_platform_deck", deck, [("Gunmetal", (.035, .06, .085), .72, 0, 1),
                                        ("Titanium", (.16, .23, .27), .66, 0, 1),
                                        ("Ion cyan", (.015, .9, 1), .24, 1, 1)])]:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        finish(name, build(), palette)
