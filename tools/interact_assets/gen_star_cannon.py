"""Generate Starstride's launch cannon. Blender +Y forward maps to glTF -Z."""
import bpy
import json
import math
import struct
from pathlib import Path
from mathutils import Vector

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact/star_cannon.glb"
bpy.ops.wm.read_factory_settings(use_empty=True)


def material(name, rgb, metal, rough, glow=0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    mat.use_nodes = True
    shader = mat.node_tree.nodes["Principled BSDF"]
    for key, value in {"Base Color": (*rgb, 1), "Metallic": metal, "Roughness": rough,
                       "Emission Color": (*rgb, 1), "Emission Strength": glow}.items():
        shader.inputs[key].default_value = value
    return mat


stone = material("Blue basalt", (.12, .18, .24), .22, .68)
steel = material("Midnight steel", (.05, .09, .14), .76, .32)
brass = material("Honey brass", (.68, .31, .055), .72, .28)
gold = material("Gilded edges", (.97, .62, .14), .68, .23)
silver = material("Polished wing chrome", (.67, .82, .92), .85, .19)
cyan = material("Starlight turquoise", (.04, .88, 1), .18, .24, 2.4)
spark = material("Starlight amber", (1, .68, .12), .25, .25, 1.8)
X, Y, Z = (Vector(v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
angle = math.radians(42)
axis = Y * math.cos(angle) + Z * math.sin(angle)
up = Z * math.cos(angle) - Y * math.sin(angle)
pivot = Vector((0, 0, 2.78))


def mesh(name, vertices, faces, materials, indices):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    for mat in materials:
        data.materials.append(mat)
    for face, index in zip(data.polygons, indices, strict=True):
        face.material_index = index
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return data


def lathe(name, center, u, v, profile, mats, bands, n, closed=False):
    normal = u.cross(v)
    verts = []
    for height, radius in profile:
        for j in range(n):
            a = math.tau * (j + .5) / n
            verts.append(center + normal * height + radius * (u * math.cos(a) + v * math.sin(a)))
    faces, inds = [], []
    for i, band in enumerate(bands):
        k = (i + 1) % len(profile)
        for j in range(n):
            h = (j + 1) % n
            faces.append((i*n+j, i*n+h, k*n+h, k*n+j))
            inds.append(band)
    if not closed:
        faces.extend([tuple(reversed(range(n))), tuple(range(len(verts)-n, len(verts)))])
        inds.extend([0, bands[-1]])
    return mesh(name, verts, faces, mats, inds)


def relief(name, center, u, v, outline, depth, crown, mats):
    """Faceted, raised silhouette with a central ridge."""
    w = u.cross(v)
    n = len(outline)
    verts = [center + u*x + v*y + w*z for z in (0, depth) for x, y in outline]
    verts.append(center + w*(depth+crown))
    faces = [tuple(reversed(range(n)))]
    inds = [0]
    for j in range(n):
        k = (j+1) % n
        faces.extend([(j, k, k+n, j+n), (j+n, k+n, 2*n)])
        inds.extend([0, 1])
    return mesh(name, verts, faces, mats, inds)


lathe("Octagonal foundation", Z*0, X, Y,
      [(0,2.27),(.13,2.43),(.29,2.43),(.36,2.31),(.74,2.19),(.85,2.22),(.97,2.08)],
      [stone, steel, gold], [1,1,2,0,1,0], 8)
lathe("Rotating carriage", Z*0, X, Y, [(.96,1.8),(1.06,1.91),(1.23,1.91),(1.32,1.74)],
      [steel, brass], [0,1,0], 12)
lathe("Bell and recessed bore", pivot, X, -up,
      [(-1.55,.59),(-1.35,.84),(-.89,1.0),(.58,.94),(1.4,1.04),(2.16,1.29),
       (2.37,1.35),(2.49,1.27),(2.49,1.11),(2.35,1.04),(1.93,.89)],
      [brass,gold,steel], [1,0,0,0,0,1,1,1,0,2], 16)
for pos, rad in [(-1.03,1.01),(.44,1.0),(1.63,1.17)]:
    lathe("Barrel hoop", pivot, X, -up,
          [(pos-.1,rad-.055),(pos-.055,rad+.025),(pos+.055,rad+.025),(pos+.1,rad-.035)],
          [gold], [0,0,0,0], 16, True)

star = [(math.cos(i*math.pi/5+math.pi/2)*(1 if i%2 == 0 else .46),
         math.sin(i*math.pi/5+math.pi/2)*(1 if i%2 == 0 else .46)) for i in range(10)]
relief("Ignition star", pivot+axis*2.05, -X, up, [(x*.97,y*.97) for x,y in star],
       .09,.14,[spark,cyan])
for side in (-1,1):
    u = Y*side
    outline = [(-1.22,1.24),(1.22,1.24),(.84,1.55),(.62,2.25),(.59,2.84),
               (.38,3.16),(0,3.31),(-.43,3.13),(-.62,2.8),(-.68,2.12),(-.92,1.54)]
    relief("Swept trunnion support", X*side*.94+Z*2.15, u,Z,
           [(a,b-2.15) for a,b in outline], .33,.08,[brass,steel])
    lathe("Pivot medallion", pivot+X*side*1.26,u,Z,[(0,.56),(.15,.6),(.23,.51)],
          [brass,gold],[0,1],12)
    relief("Pivot seal", pivot+X*side*1.50,u,Z,[(a*.41,b*.41) for a,b in star],
           .02,.055,[brass,gold])
    # Swept chrome feathers surround a gold five-point flank badge.
    p = pivot + axis*.89 + X*side*.98
    wing = [(-.88,.65),(-.59,.11),(-.72,.16),(-.47,-.15),(-.52,-.17),
            (-.17,-.32),(.21,-.18),(.32,.05),(.08,.18)]
    relief("Chrome flight wing", p,axis*side,up,
           [(a*side,b) for a,b in (wing if side==1 else reversed(wing))], .08,.1,[steel,silver])
    relief("Wing star",p+X*side*.18,axis*side,up,[(a*.28,b*.28) for a,b in star],
           .025,.06,[brass,gold])

lathe("Sight halo",pivot,X,-up,[(2.88,.89),(2.92,.95),(2.97,.89),(2.94,.84)],
      [gold,cyan],[0,0,1,1],24,True)

OUT.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(filepath=str(OUT),export_format='GLB',export_yup=True,
                          export_apply=True,export_draco_mesh_compression_enable=False)
raw = OUT.read_bytes()
length = struct.unpack_from("<I",raw,12)[0]
doc = json.loads(raw[20:20+length])
assert doc["scenes"][0]["nodes"]
assert not set(doc.get("extensionsUsed",[])) & {
    "KHR_draco_mesh_compression","EXT_meshopt_compression","KHR_mesh_quantization","KHR_texture_basisu"}
prims = [p for m in doc["meshes"] for p in m["primitives"]]
triangles = sum(doc["accessors"][p["indices"]]["count"]//3 for p in prims)
positions = [doc["accessors"][p["attributes"]["POSITION"]] for p in prims]
bounds = [[round(op(a[key][i] for a in positions),4) for i in range(3)]
          for op,key in ((min,"min"),(max,"max"))]
assert triangles <= 1800 and len(raw) < 180000
print(f"{len(raw)} bytes, {triangles} triangles, glTF bounds {bounds}")
