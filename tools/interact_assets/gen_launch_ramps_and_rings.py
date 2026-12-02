"""Build Starstride flight props in meters. Blender +Y exports as game -Z."""
import math
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"
TAU = math.tau


def material(name, color, metal=0, rough=.4, glow=0, alpha=1):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF").inputs
    for key, value in {"Base Color": (*color, 1), "Metallic": metal,
                       "Roughness": rough, "Emission Color": (*color, 1),
                       "Emission Strength": glow, "Alpha": alpha}.items():
        shader[key].default_value = value
    return mat


def mesh(name, verts, faces, mats, indices=None):
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    for mat in mats:
        data.materials.append(mat)
    if indices:
        for poly, index in zip(data.polygons, indices):
            poly.material_index = index
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)


def loft(name, rows, mats, pattern, caps=False):
    """Connect closed cross sections, assigning materials along the perimeter."""
    n = len(rows[0])
    faces, ids = [], []
    for i in range(len(rows)-1):
        for j in range(n):
            a = i*n+j
            b = i*n+(j+1) % n
            faces.append((a, b, b+n, a+n))
            ids.append(pattern[j])
    if caps:
        end = (len(rows)-1)*n
        faces.extend([tuple(reversed(range(n))), tuple(range(end, end+n))])
        ids.extend([0, 0])
    mesh(name, sum(rows, []), faces, mats, ids)


def spar(name, a, b, radius, mat, sides=4):
    start, end = Vector(a), Vector(b)
    axis = (end-start).normalized()
    u = axis.orthogonal().normalized()*radius
    v = axis.cross(u)
    rows = [[p+u*math.cos(TAU*j/sides)+v*math.sin(TAU*j/sides)
             for j in range(sides)] for p in (start, end)]
    loft(name, rows, [mat], [0]*sides, True)


def ramp():
    white = material("Ceramic pearl", (.83,.89,.97), .3)
    blue = material("Cobalt enamel", (.024,.09,.36), .55)
    alloy = material("Satin titanium", (.27,.36,.44), .8,.43)
    cyan = material("Accelerator ice", (.02,.83,1), .2,.24, 2)
    gold = material("Signal amber", (1,.49,.035), .3,.29, 1.6)

    def h(y):
        return 14*(y/36)**2

    rows = []
    for y in range(0,37,2):
        top = h(y)
        base = max(0, top-.65)
        rows.append([(x,y,z) for x,z in [(-6,top),(-4.8,top),
                     (4.8,top),(6,top),(5.75,base),(-5.75,base)]])
    loft("Porcelain flight deck", rows, [white,blue,alloy], [1,0,1,1,2,1], True)
    for sign in (-1,1):
        x = 5.7*sign
        for y in range(0,36,3):
            spar("Guard rail", (x,y,h(y)+.8),(x,y+3,h(y+3)+.8),.085,alloy)
            spar("Stanchion", (x,y,h(y)),(x,y,h(y)+.8),.08,blue)
        for y in range(12,37,6):
            x = 4.9*sign
            spar("Portal leg",(x,y,.05),(x,y,h(y)-.36),.28,alloy)
            spar("Bent diagonal",(x,y-6,.22),(x,y,h(y)-.46),.16,alloy)
        x = 5.6*sign
        spar("Beacon casing",(x,35.7,h(35.7)),(x,35.7,15.6),.35,blue,6)
        spar("Beacon lens",(x,35.7,15.6),(x,35.7,16.2),.27,gold,6)
    for y in [5,10,15,20,25,30,33]:
        for side in (-1,1):
            pts = [(0,y+1.7),(4.25,y),(4.25,y+.44),(0,y+2.14)]
            verts = [(side*x,v,h(v)+.032) for x,v in pts]
            mesh("Boost chevron",verts,[(0,1,2,3) if side==1 else (3,2,1,0)],
                 [gold if y in (15,30) else cyan])


def ring():
    gold = material("Champagne gold", (.97,.56,.09), .78,.28)
    dark = material("Antique bronze", (.39,.15,.024), .8)
    light = material("Sunlit facets", (1,.78,.27), .65,.25)
    ice = material("Ion halo", (.015,.87,1), .15,.2, 3)
    def hoop(name, section, mats, ids):
        rows = []
        for i in range(49):
            a = TAU*i/48
            rows.append([(r*math.cos(a),y,r*math.sin(a)) for r,y in section])
        loft(name, rows, mats, ids)
    hoop("Bevelled victory hoop", [(6.42,-.28),(6.63,-.51),(7.72,-.51),
         (8,-.21),(8,.21),(7.72,.51),(6.63,.51),(6.42,.28)],
         [gold,dark,light],[2,0,2,1,0,0,2,1])
    hoop("Energy filament",[(6.25,0),(6.36,-.18),(6.48,0),(6.36,.18)],
         [ice],[0]*4)

    def relief(name, outline, center):
        x,z = center
        n = len(outline)
        verts = [(u,0,v) for u,v in outline]+[(x,-.78,z),(x,.78,z)]
        area = sum(u*outline[(i+1)%n][1]-v*outline[(i+1)%n][0]
                   for i,(u,v) in enumerate(outline))
        faces = []
        for j in range(n):
            k = (j+1)%n
            faces.extend([(j,k,n),(k,j,n+1)])
        if area < 0:
            faces = [f[::-1] for f in faces]
        mesh(name,verts,faces,[gold,light,dark],[1,0,0,2]*(n//2)+[1,0]*(n%2))
    for s in (-1,1):
        for j in range(3):
            z = 1.3-j*.98
            relief("Swept pinion",[(s*x,z+v) for x,v in
                   [(7.48,-.6),(8.48,-.28),(10.9-j*.66,1.55),(7.57,.51)]],
                   (s*8.09,z+.12))
    for i in range(4):
        a = TAU*(i+.5)/4
        x,z = 7.49*math.cos(a),7.49*math.sin(a)
        relief("Compass star",[(x+r*math.cos(a+j*TAU/8),z+r*math.sin(a+j*TAU/8))
               for j,r in enumerate([.95,.23,.67,.23,.7,.23,.67,.23])],(x,z))


def vent():
    basalt = material("Basalt", (.08,.105,.14), .12,.82)
    slate = material("Fractured slate", (.17,.24,.28), .16,.72)
    vein = material("Verdigris mineral", (.07,.5,.45), .35,.44)
    pool = material("Thermal spring", (.015,.67,.7), .32,.17,1.3)
    mist = material("Aurora vapor", (.33,.96,1), .06,.35,1.15,.52)
    n = 32
    rows = []
    for r,h in [(4.5,0),(4.25,.55),(3.78,.94),(3.96,1.08),(3.42,2.06),
                (2.78,1.9),(2.22,.81)]:
        row = []
        for j in range(n):
            a = TAU*j/n
            fac = .965+.035*math.cos(5*a)+.014*math.sin(9*a)
            height = h*(1+.083*math.sin(7*a)+.035*math.cos(3*a))
            row.append((r*fac*math.cos(a),r*fac*math.sin(a),height))
        rows.append(row)
    for k in range(len(rows)-1):
        loft("Mineral stratum",rows[k:k+2],[basalt,slate,vein],
             [2 if k==2 else int((j*7+k)%9 < (6 if k==4 else 3)) for j in range(n)])
    mesh("Thermal pool",rows[-1]+[(0,0,.85)],[(j,(j+1)%n,n) for j in range(n)],[pool])
    for i in range(3):
        verts = []
        for j in range(35):
            t = j/34
            a = TAU*(i/3+t*1.16)
            r = .9+1.05*math.sin(t*math.pi*.9)
            w = .018+.32*math.sin(t*math.pi)**.8
            for side in (-1,1):
                verts.append(((r+side*w)*math.cos(a),(r+side*w)*math.sin(a),
                              1+t*(7.1-i*.35)+side*w*.75))
        mesh("Rising thermal spiral",verts,[(j,j+1,j+3,j+2) for j in range(0,68,2)],[mist])


for stem, build in [("mega_ski_jump",ramp),("sky_boost_ring",ring),("geyser_vent",vent)]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    build()
    # Bake geometry into one origin-centered mesh with named material slots.
    bpy.ops.object.select_all(action="SELECT")
    bpy.context.view_layer.objects.active = bpy.context.selected_objects[0]
    bpy.ops.object.join()
    bpy.context.object.name = stem
    OUT.mkdir(parents=True,exist_ok=True)
    bpy.ops.export_scene.gltf(filepath=str(OUT / (stem+".glb")),export_format="GLB",
                              export_yup=True,export_apply=True,
                              export_draco_mesh_compression_enable=False)
