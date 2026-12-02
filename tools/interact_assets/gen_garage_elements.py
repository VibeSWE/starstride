"""Generate Starstride garage props with Blender 5.2 in background mode."""

import math
from pathlib import Path

import bpy

OUT = Path(__file__).resolve().parents[2] / "assets/models/interact"
TAU = math.tau


def material(name, color, metallic, roughness, glow=0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF").inputs
    rgba = (*color, 1)
    shader["Base Color"].default_value = rgba
    shader["Metallic"].default_value = metallic
    shader["Roughness"].default_value = roughness
    if glow:
        shader["Emission Color"].default_value = rgba
        shader["Emission Strength"].default_value = glow
    return mat


def mesh(name, vertices, faces, mat):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    data.materials.append(mat)
    return obj


def box(name, center, size, mat):
    x, y, z = center
    w, d, h = (s / 2 for s in size)
    vertices = [(x+a*w, y+b*d, z+c*h) for c in (-1, 1)
                for a, b in [(-1,-1), (1,-1), (1,1), (-1,1)]]
    return mesh(name, vertices, [(3,2,1,0), (4,5,6,7)] +
                [(i,(i+1)%4,(i+1)%4+4,i+4) for i in range(4)], mat)


def polar(r, a, z):
    return (r * math.cos(a), r * math.sin(a), z)


def lathe(name, profile, count, mats, bands, closed=False):
    """Revolve a radial profile, assigning a material to each band."""
    verts = [polar(r, TAU*i/count, z) for r,z in profile for i in range(count)]
    faces = []
    for k in range(len(bands)):
        start = k*count
        end = ((k+1) % len(profile))*count
        for i in range(count):
            j = (i+1) % count
            faces.append((start+i,start+j,end+j,end+i))
    if not closed:
        faces.extend([tuple(reversed(range(count))), tuple(range(len(verts)-count,len(verts)))])
    obj = mesh(name, verts, faces, mats[0])
    for mat in mats[1:]:
        obj.data.materials.append(mat)
    for poly in obj.data.polygons[:len(bands)*count]:
        poly.material_index = bands[poly.index//count]
        poly.use_smooth = True


def garage():
    box("Shutter backing", (0,0,4), (13.4,.46,7.9), dark)
    for i in range(10):
        z = .8+i*.64
        # Folded steel profile extruded across the shutter span.
        section = [(-.23,z),(-.32,z+.07),(-.27,z+.56),(-.23,z+.61)]
        verts = [(x,y,h) for x in (-6.56,6.56) for y,h in section]
        mesh("Folded slat", verts, [(0,1,2,3),(7,6,5,4)] +
             [(i,i+4,(i+1)%4+4,(i+1)%4) for i in range(4)], steel)
    box("Impact sill",(0,0,.4),(13.3,.72,.8),dark)
    for i in range(16):
        x = -6.45+i*.8
        sign = 1 if i<8 else -1
        mesh("Safety chevron",[(x,-.361,.38),(x+.26,-.361,.38),
             (x+.26+sign*.28,-.361,.72),(x+sign*.28,-.361,.72)],
             [(0,1,2,3)],gold)
        mesh("Safety chevron",[(x+sign*.28,-.361,.04),(x+.26+sign*.28,-.361,.04),
             (x+.26,-.361,.38),(x,-.361,.38)],[(0,1,2,3)],gold)
    for x in (-6.78,6.78):
        box("Guide rail",(x,.02,4),(.44,.76,8),steel)
        for i in range(8):
            bpy.ops.mesh.primitive_cylinder_add(vertices=8,radius=.075,depth=.04,
                rotation=(math.pi/2,0,0),location=(x,-.38,.52+i))
            bpy.context.object.name = "Flush guide bolt"
            bpy.context.object.data.materials.append(dark)
    box("Header housing",(0,0,7.6),(13.25,.76,.8),dark)
    for x in (-4.28,0,4.28):
        box("Status light",(x,-.385,7.55),(4.16,.03,.105),cyan)


def turntable():
    lathe("Machined display plinth",[(3.59,0),(3.75,.1),(3.75,.18),
          (3.74,.21),(3.74,.28),(3.68,.38),(3.51,.41)],64,
          [dark,steel,cyan],[0,1,0,2,1,1])
    lathe("Slate deck",[(3.51,.409),(3.46,.425)],64,[slate],[0])
    for i in range(5):
        a = math.pi/2 + TAU*i/5
        tip = polar(2.5,a,.44)
        center = (0,0,.45)
        for side,mat in [(-1,gold),(1,brass)]:
            notch = polar(.97,a+side*math.pi/5,.44)
            face = (0,1,2) if side==1 else (0,2,1)
            mesh("Compass facet",[center,tip,notch],[face],mat)
    for i in range(40):
        a = TAU*i/40
        mesh("Dial engraving",[polar(r,a+b,.426) for r,b in
             [(3.19 if i%5==0 else 3.29,-.005),(3.39,-.005),
              (3.39,.005),(3.19 if i%5==0 else 3.29,.005)]],[(0,1,2,3)],brass)


def repair():
    profile = [(3.97+.13*math.cos(TAU*j/8),2.07+.13*math.sin(TAU*j/8))
               for j in range(8)]
    lathe("Energy torus",profile,48,[emerald],[0]*8,closed=True)
    for i in range(4):
        a = TAU*i/4
        levels = [(3.9,.35,.45,0),(3.9,.35,.45,.15),(3.94,.22,.26,1.28),
                  (3.97,.18,.32,1.62),(3.97,.13,.25,1.72)]
        verts = []
        for r,w,d,z in levels:
            for u,v in [(-w,-d),(w,-d),(w,d),(-w,d)]:
                verts.append(((r+u)*math.cos(a)-v*math.sin(a),
                              (r+u)*math.sin(a)+v*math.cos(a),z))
        faces = [(3,2,1,0)]
        for k in range(4):
            for j in range(4):
                p = k*4+j
                q = k*4+(j+1)%4
                faces.append((p,q,q+4,p+4))
        obj = mesh("Projector tower",verts,faces+[(16,17,18,19)],chrome)
        for mat in (dark,emerald):
            obj.data.materials.append(mat)
        for poly in obj.data.polygons:
            poly.material_index = 1 if poly.index<5 else 2 if poly.index>=13 else 0
        lathe_verts = []
        for z,radius in [(1.72,.095),(1.98,.035)]:
            for j in range(8):
                x,y,_ = polar(radius,TAU*j/8,z)
                lathe_verts.append((x+3.97*math.cos(a),y+3.97*math.sin(a),z))
        mesh("Projection ray",lathe_verts,[(j,(j+1)%8,(j+1)%8+8,j+8)
             for j in range(8)],emerald)
    for i in range(32):
        a = TAU*i/32
        mesh("Floor direction marker",[polar(r,a+b,.009) for r,b in
             [(3.02,-.06),(3.14,-.02),(3.26,-.06),(3.26,.008),
              (3.14,.048),(3.02,.008)]],[(0,1,4,5),(1,2,3,4)],jade)


OUT.mkdir(parents=True, exist_ok=True)
for name, build in [("garage_door",garage),("turntable_pad",turntable),("repair_ring",repair)]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    dark = material("Graphite",(.035,.041,.052),.65,.36)
    steel = material("Satin steel",(.26,.32,.38),.82,.33)
    slate = material("Slate",(.065,.085,.11),.46,.49)
    chrome = material("Pearl chrome",(.8,.87,.9),.74,.24)
    gold = material("Signal gold",(1,.61,.028),.52,.32)
    brass = material("Burnished gold",(.66,.33,.046),.73,.35)
    cyan = material("Cyan status",(.006,.76,1),.15,.25,3)
    emerald = material("Emerald plasma",(.009,1,.32),.18,.22,3)
    jade = material("Jade marker",(.02,.39,.18),.32,.41,.65)
    build()
    bpy.ops.object.select_all(action="SELECT")
    bpy.context.view_layer.objects.active = bpy.context.selected_objects[0]
    bpy.ops.object.join()
    bpy.context.object.name = name
    bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
    bpy.ops.export_scene.gltf(filepath=str(OUT / (name+".glb")),export_format="GLB",
        export_yup=True,export_apply=True,export_draco_mesh_compression_enable=False)
