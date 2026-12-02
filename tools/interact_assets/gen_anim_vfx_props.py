"""Build four mesh-based motion effects. Blender -Y is aft, +Z is up."""
import math
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"
TAU = math.tau


def material(name, rgb, alpha=1.0):
    mat = bpy.data.materials.new(name)
    shader = mat.node_tree.nodes["Principled BSDF"]
    for slot in ("Base Color", "Emission Color"):
        shader.inputs[slot].default_value = (*rgb, 1)
    shader.inputs["Emission Strength"].default_value = 1.0
    shader.inputs["Alpha"].default_value = alpha
    return mat


class Effect:
    def __init__(self):
        self.vertices = []
        self.faces = []
        self.colors = []

    def face(self, points, color):
        start = len(self.vertices)
        self.vertices.extend(points)
        self.faces.append(tuple(range(start, len(self.vertices))))
        self.colors.append(color)

    def strip(self, pairs, color):
        for (a, b), (c, d) in zip(pairs, pairs[1:]):
            self.face([a, c, d, b], color)

    def export(self, name, motion):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        palette = [
            ("Amber", (1, .19, .012), 1), ("Marigold", (1, .58, .035), 1),
            ("Hot core", (1, .95, .68), 1), ("Ion veil", (.025, .69, 1), .28),
            ("Ion edge", (.18, .96, 1), .85),
        ]
        for index in sorted(set(self.colors)):
            mesh.materials.append(material(*palette[index]))
        used = sorted(set(self.colors))
        for polygon, color in zip(mesh.polygons, self.colors):
            polygon.material_index = used.index(color)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        attr, keys = motion
        for frame, value in keys:
            setattr(obj, attr, value)
            obj.keyframe_insert(data_path=attr, frame=frame)
        bpy.context.scene.frame_end = keys[-1][0]
        bpy.context.scene.frame_set(1)
        bpy.ops.export_scene.gltf(filepath=str(OUT / (name + ".glb")),
                                  export_format='GLB', export_yup=True, export_apply=True,
                                  export_draco_mesh_compression_enable=False)


def polar(radius, angle, height=0):
    return radius * math.cos(angle), radius * math.sin(angle), height


def charge(e):
    for sector in range(8):
        angle = TAU * sector / 8
        ribbon = []
        for i in range(10):
            t = i / 9
            a = angle + .74 * t
            r = .89 + .15 * t
            width = .055 * math.sin(math.pi * t) + .003
            ribbon.append((polar(r - width, a, .025 + .07*t),
                           polar(r + width, a, .025 + .07*t)))
        e.strip(ribbon, sector % 2)
        bolt = [(1.02, .03, .06), (1.13, .14, .28), (1.09, .16, .20),
                (1.24, .29, .45), (1.14, .18, .14), (1.16, .14, .21)]
        pts = [polar(r, angle+a, h) for r, a, h in bolt]
        for indices, color in [((0, 1, 5), 0), ((1, 2, 5), 1),
                               ((2, 4, 5), 1), ((2, 3, 4), 2)]:
            e.face([pts[j] for j in indices], color)
    return 'rotation_euler', [(1, (0, 0, 0)), (25, (0, 0, TAU))]


def nozzle(radius, depth, angle):
    return radius * math.cos(angle), -depth, radius * math.sin(angle)


def boost(e):
    for i in range(24):
        a, b = TAU*i/24, TAU*(i+1)/24
        for inner, outer, color in [((.17, 0), (.69, .94), 3),
                                    ((.69, .94), (.71, .98), 1)]:
            e.strip([(nozzle(*inner, t), nozzle(*outer, t)) for t in (a, b)], color)
        if i % 4 == 0:
            tip = nozzle(.82, 1.8, a+.10)
            crest = nozzle(.73, .96, a+.06)
            e.face([nozzle(.22, .10, a), crest, tip], 4)
            e.face([crest, nozzle(.65, .94, a+.18), tip], 2)
    return 'scale', [(1, (.55, .25, .55)), (5, (1, 1, 1)), (10, (.92, 1.14, .92))]


def landing(e):
    for i in range(64):
        a, b = TAU*i/64, TAU*(i+1)/64
        e.strip([(polar(.91, t), polar(.96, t)) for t in (a, b)], 1)
        if i % 4 == 0:
            radius = 1.46 if i % 8 == 0 else 1.18
            base, tip = polar(.98, a), polar(radius, a)
            e.face([polar(.94, a-.085), tip, base], 0)
            e.face([base, tip, polar(.94, a+.085)], 2)
    return 'scale', [(1, (.2, .2, 1)), (12, (1, 1, 1))]


def rail(e):
    for side in (-1, 1):
        for i in range(9):
            t = i/8
            depth = 1.1 + .85 * ((i*5) % 9)/8
            start = (.06+.16*t, .07+.21*((i*2) % 5), -.035)
            end = (.28+.83*t, depth, -.13+.29*((i*7) % 9)/8)
            def point(f, offset=0):
                x, y, z = [a + f*(b-a) for a, b in zip(start, end)]
                return (side*(x+offset), -y, z+.07*math.sin(math.pi*f))
            middle = point(.45)
            for offset, color in [(-.018, 1), (.018, 2)]:
                e.face([point(.08*(i % 4)), point(.45, offset), middle], color)
                e.face([middle, point(.45, offset), point(1)], color)
    return 'scale', [(1, (1, .83, 1)), (4, (.92, 1, .87)), (7, (1, .83, 1))]


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for filename, build in [('charge_sparks', charge), ('boost_cone', boost),
                            ('landing_ring', landing), ('rail_sparks', rail)]:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.preferences.edit.keyframe_new_interpolation_type = 'LINEAR'
        effect = Effect()
        effect.export(filename, build(effect))
