"""Build the three Starstride vault plugs with Blender's bundled Python."""

import math
import random
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"
OUT.mkdir(parents=True, exist_ok=True)


class Surface:
    def __init__(self):
        self.vertices = []
        self.faces = []
        self.slots = []
        self.materials = []

    def material(self, name, rgb, roughness, emission=0):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = (*rgb, 1)
        shader.inputs["Roughness"].default_value = roughness
        if emission:
            shader.inputs["Emission Color"].default_value = (*rgb, 1)
            shader.inputs["Emission Strength"].default_value = emission
        self.materials.append(mat)
        return len(self.materials) - 1

    def ring(self, coords):
        start = len(self.vertices)
        self.vertices.extend(coords)
        return list(range(start, len(self.vertices)))

    def face(self, indices, slot):
        self.faces.append(indices)
        self.slots.append(slot)

    def finish(self, name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        for mat in self.materials:
            mesh.materials.append(mat)
        for poly, slot in zip(mesh.polygons, self.slots):
            poly.material_index = slot


def clip(poly, a, b, limit):
    result = []
    for p, q in zip(poly, poly[1:] + poly[:1]):
        dp = a*p[0] + b*p[1] - limit
        dq = a*q[0] + b*q[1] - limit
        if dp <= 0:
            result.append(p)
        if (dp <= 0) != (dq <= 0):
            t = dp / (dp - dq)
            result.append(tuple(x + t*(y-x) for x, y in zip(p, q)))
    return result


def cells(kind, rng):
    outline = [(-5, 0), (5, 0), (5, 6.7), (4.5, 7.5),
               (-4.6, 7.5), (-5, 6.95)]
    if kind == "brick":
        for row in range(7):
            left = -5
            while left < 4.99:
                width = 1 if row % 2 and left == -5 else rng.uniform(1.95, 2.45)
                right = min(5, left + width)
                if 5-right < .55:
                    right = 5
                poly = outline
                for plane in [(-1, 0, -left), (1, 0, right),
                              (0, -1, -row*7.5/7), (0, 1, (row+1)*7.5/7)]:
                    poly = clip(poly, *plane)
                if len(poly) >= 3:
                    yield poly
                left = right
        return
    crystal = kind == "crystal"
    cols, rows = (10, 2) if crystal else (6, 4)
    seeds = [(-5+(x+rng.uniform(.12,.88))*10/cols,
              (z+rng.uniform(.12,.88))*7.5/rows)
             for x in range(cols) for z in range(rows)]
    # Tilt the anisotropic distance metric to grow oblique crystal blades.
    def metric(x, z):
        return (x-.22*z, .38*z) if crystal else (x, z)
    for p in seeds:
        poly = outline
        u, v = metric(*p)
        for q in seeds:
            if q == p:
                continue
            s, t = metric(*q)
            dx, dz = s-u, t-v
            poly = clip(poly, dx, -.22*dx+.38*dz if crystal else dz,
                        (s*s+t*t-u*u-v*v)/2)
        yield poly


def build(kind, colors, light, seed):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rng = random.Random(seed)
    model = Surface()
    rough = .18 if kind == "crystal" else .89
    palette = [model.material(f"{kind} facet {i+1}", rgb, rough)
               for i, rgb in enumerate(colors)]
    glow = model.material("Exposed fracture", light, .42, 3)
    for poly in cells(kind, rng):
        cx, cz = (sum(p[i] for p in poly)/len(poly) for i in (0, 1))
        def ring(scale, depth):
            return model.ring([(cx+(x-cx)*scale, depth, cz+(z-cz)*scale)
                               for x, z in poly])
        # Adjoining luminous shoulders meet at the original cell boundary.
        rim = ring(1, 0)
        base = rng.choice(palette)
        for side in [-1, 1]:
            shoulder = ring(.956, side*.13)
            if side == 1:
                tip = model.ring([(cx, 1.25, cz)])[0]
                for i in range(len(poly)):
                    j = (i+1) % len(poly)
                    model.face([shoulder[i], shoulder[j], rim[j], rim[i]], glow)
                    model.face([tip, shoulder[j], shoulder[i]], base)
                continue
            bevel = ring(.92, side*rng.uniform(.7, .97))
            crown = ring(.79 if kind == "brick" else .63, side*rng.uniform(1, 1.18))
            tip = model.ring([(cx+.11, side*1.25, cz+.08)])[0]
            def face(ids, slot):
                model.face(ids if side == -1 else ids[::-1], slot)
            for i in range(len(poly)):
                j = (i+1) % len(poly)
                for outer, inner, mat in [(rim, shoulder, glow),
                                          (shoulder, bevel, base),
                                          (bevel, crown, rng.choice(palette))]:
                    face([outer[i], outer[j], inner[j], inner[i]], mat)
                face([crown[i], crown[j], tip],
                     base if kind == "brick" else rng.choice(palette))
    name = f"cracked_{kind}_wall"
    model.finish(name)
    bpy.ops.export_scene.gltf(filepath=str(OUT / (name + ".glb")),
                              export_format='GLB', export_yup=True, export_apply=True,
                              export_draco_mesh_compression_enable=False)


build("rock", [(.082,.045,.052), (.15,.076,.063), (.105,.069,.079),
               (.20,.113,.088)], (1,.22,.009), 71)
build("crystal", [(.11,.041,.36), (.24,.09,.54), (.075,.23,.53),
                  (.12,.69,.85)], (1,.25,.84), 94)
build("brick", [(.35,.12,.066), (.23,.103,.072), (.29,.21,.16),
                (.42,.245,.16)], (1,.54,.09), 32)
