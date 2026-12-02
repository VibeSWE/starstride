"""Generate Starstride's modular switch and bridge meshes with Blender."""
from math import cos, sin, pi
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"
parts = {}


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    parts.clear()


def material(name, rgb, metal=0, rough=.4, glow=0):
    mat = bpy.data.materials.new(name)
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Metallic"].default_value = metal
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Emission Color"].default_value = (*rgb, 1)
    bsdf.inputs["Emission Strength"].default_value = glow
    parts[mat] = ([], [])
    return mat


def solid(mat, lower, upper):
    verts, faces = parts[mat]
    offset = len(verts)
    n = len(lower)
    verts.extend(lower + upper)
    faces.extend([tuple(offset+i for i in reversed(range(n))),
                  tuple(offset+n+i for i in range(n))])
    for i in range(n):
        a, b = offset+i, offset+(i+1) % n
        faces.append((a, b, b+n, a+n))


def prism(mat, xy, z, top, taper=1):
    cx = sum(x for x, y in xy)/len(xy)
    cy = sum(y for x, y in xy)/len(xy)
    solid(mat, [(x, y, z) for x, y in xy],
          [(cx+(x-cx)*taper, cy+(y-cy)*taper, top) for x, y in xy])


def box(mat, x, y, w, d, z, top, taper=1):
    prism(mat, [(x-w/2, y-d/2), (x+w/2, y-d/2),
                (x+w/2, y+d/2), (x-w/2, y+d/2)], z, top, taper)


def radial(x, y, radii):
    return [(x+r*cos(pi/2+2*pi*i/len(radii)), y+r*sin(pi/2+2*pi*i/len(radii)))
            for i, r in enumerate(radii)]


def export(name):
    for mat, (vertices, faces) in parts.items():
        mesh = bpy.data.meshes.new(mat.name)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(mat.name, mesh)
        bpy.context.collection.objects.link(obj)
        obj.data.materials.append(mat)
    OUT.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(filepath=str(OUT / (name + ".glb")), export_format="GLB",
                              export_yup=True, export_apply=True,
                              export_draco_mesh_compression_enable=False)


def switch():
    reset()
    steel = material("Gunmetal chassis", (.075, .093, .10), .8)
    bronze = material("Brushed antique bronze", (.49, .245, .075), .78)
    silver = material("Machined fasteners", (.48, .54, .53), .88)
    amber = material("Amber perimeter", (1, .26, .012), .22, .24, .6)
    gold = material("Star lens", (1, .58, .048), .18, .22, 1.2)
    for mat, radius, z, top, taper in [
            (steel, 2.10, 0, .14, 1), (bronze, 2.10, .14, .32, .95),
            (steel, 1.66, .32, .35, .98), (amber, 1.51, .35, .37, 1),
            (steel, 1.45, .37, .39, .98)]:
        prism(mat, radial(0, 0, [radius]*8), z, top, taper)
    for x, y in radial(0, 0, [1.80]*8):
        prism(silver, radial(x, y, [.105]*6), .32, .37, .87)
        box(steel, x, y, .102, .022, .37, .373)
    prism(bronze, radial(0, 0, [1.38, .70]*5), .39, .48, .98)
    prism(gold, radial(0, 0, [1.28, .62]*5), .48, .55, .97)
    export("floor_switch")


def energy():
    reset()
    blue = material("Deep cyan field", (.018, .33, .54), .37, .15, .28)
    aqua = material("Ion light", (.055, .89, 1), .16, .18, 2.1)
    white = material("Porcelain emitter casing", (.79, .86, .85), .45, .24)
    brass = material("Emitter gold", (.76, .41, .09), .77, .27)
    navy = material("Rail core", (.026, .068, .10), .72)
    box(blue, 0, 0, 7.36, 24, .24, .51)
    for side in (-1, 1):
        box(navy, side*3.76, 0, .48, 24, 0, .55)
        box(aqua, side*3.38, 0, .065, 24, .51, .53)
        for y in (-10, -6, -2, 2, 6, 10):
            box(brass, side*3.70, y, .60, 3.55, .55, .68, .97)
            box(white, side*3.70, y, .57, 3.4, .68, .895, .76)
            box(aqua, side*3.70, y+.80, .12, .73, .895, .90)
    for y in range(-10, 11, 4):
        prism(aqua, [(-2.72,y-.90), (0,y+.20), (2.72,y-.90),
                     (2.72,y-.62), (0,y+.60), (-2.72,y-.62)], .51, .54)
    export("energy_bridge")


def axle(mat, x, width, y, z, radii):
    ring = radial(y, z, radii)
    solid(mat, [(x-width/2, a, b) for a, b in ring],
          [(x+width/2, a, b) for a, b in ring])


def drawbridge():
    reset()
    wood = [material(name, rgb, rough=.64) for name, rgb in [
        ("Honey oak", (.43,.21,.075)), ("Heart oak", (.33,.14,.049)),
        ("Golden oak", (.51,.27,.105))]]
    iron = material("Forged iron", (.073,.085,.09), .81, .48)
    bronze = material("Hinge bronze", (.54,.27,.076), .80)
    for i in range(24):
        depth = 21.06/24
        box(wood[(i*7+i//4)%3], 0, .48+(i+.5)*depth, 7.46, depth-.025, .21, .60)
    for side in (-1, 1):
        x = side*3.76
        box(iron, x, 10.99, .48, 21.10, 0, .64)
        for y in (2.4, 6.8, 11.2, 15.6, 20):
            box(iron, x, y, .46, .46, .64, .92, .80)
            box(bronze, x, y, .40, .40, .92, 1, .89)
        axle(bronze, side*3.84, .30, .51, .50, [.49,.49,.39,.39]*8)
        axle(iron, side*3.98, .04, .51, .50, [.21]*8)
    for x in (-2.8,-1.4,0,1.4,2.8):
        axle(iron, x, 1.27, 0, .48, [.46]*12)
    axle(bronze, 0, 7.38, 0, .48, [.23]*8)
    export("drawbridge_plank")


if __name__ == "__main__":
    switch()
    energy()
    drawbridge()
