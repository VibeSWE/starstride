"""Rebuild the Grand Island scenery kit with Blender 5.2."""
import math
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parents[1] / "assets/models/props"
TAU = math.tau
palette = {}


def material(name, color, metal=0, glow=0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    shader = mat.node_tree.nodes["Principled BSDF"]
    for key, value in {"Base Color": (*color, 1), "Metallic": metal,
                       "Roughness": .54, "Emission Color": (*color, 1),
                       "Emission Strength": glow}.items():
        shader.inputs[key].default_value = value
    palette[name] = mat


def finish(name, mat):
    obj = bpy.context.object
    obj.name = obj.data.name = name
    obj.data.materials.append(palette[mat])
    return obj


def box(name, pos, size, mat):
    bpy.ops.mesh.primitive_cube_add(size=1, location=pos)
    obj = finish(name, mat)
    obj.scale = size
    return obj


def ring(name, pos, bottom, top, height, mat, sides=12):
    bpy.ops.mesh.primitive_cone_add(vertices=sides, radius1=bottom, radius2=top,
                                    depth=height, location=pos)
    return finish(name, mat)


def beam(name, start, end, radius, mat, sides=8):
    direction = Vector(end) - Vector(start)
    obj = ring(name, (Vector(start) + Vector(end)) / 2, radius, radius,
               direction.length, mat, sides)
    obj.rotation_euler = direction.to_track_quat("Z", "Y").to_euler()
    return obj


def profile(name, levels, mat, sides, rib=0, scallop=0):
    verts = []
    for x, y, z, radius in levels:
        for i in range(sides):
            a = i * TAU / sides
            r = radius * (1 - rib * (i % 2))
            verts.append((x+r*math.cos(a), y+r*math.sin(a), z+scallop*(i%2)))
    faces = [tuple(reversed(range(sides)))]
    for j in range(len(levels)-1):
        for i in range(sides):
            k = (i+1) % sides
            faces.append((j*sides+i, j*sides+k, (j+1)*sides+k, (j+1)*sides+i))
    faces.append(tuple(range(len(verts)-sides, len(verts))))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    mesh.materials.append(palette[mat])


def pine():
    ring("Tapered bark", (0,0,1.1), .44,.22,2.2,"Bark",9)
    for i in range(4):
        z = 1.15+i*.94
        r = 1.72-i*.32
        profile("Needle mantle %d" % i, [(0,0,z,r*.67),(0,0,z+.14,r),
                (.05,0,z+.69,r*.75),(.09,0,z+1.85,r*.04)],
                ["Fir","Pine","Spruce","Tips"][i],16,.18,.11)


def cactus():
    profile("Pleated trunk", [(0,0,z,r) for z,r in
            [(0,.34),(.35,.4),(2.95,.34),(3.34,.25),(3.5,.055)]],"Jade",32,.17)
    for side, z, height in [(-1,1.05,2.48),(1,1.62,3.02)]:
        profile("Saguaro arm", [(side*x,0,h,r) for x,h,r in
                [(.25,z,.19),(.67,z+.08,.26),(.85,z+.31,.25),
                 (.88,height-.2,.21),(.88,height-.06,.15),(.88,height,.035)]],
                "Sage",24,.15)


def sign():
    box("Hewn upright",(-.97,0,1.96),(.26,.28,3.92),"Wood")
    box("Blackened foot",(-.97,0,.18),(.31,.32,.36),"Iron")
    box("Overhanging timber",(.02,0,3.73),(2.45,.29,.24),"Wood")
    beam("Knee brace",(-.95,0,2.88),(-.14,0,3.68),.09,"Bark",4)
    for x in [-.44,.92]:
        beam("Hanger",(x,0,3.63),(x,0,3.22),.035,"Gold")
    for i in range(3):
        box("Painted sign plank",(.24,0,2.44+i*.32),(1.95,.16,.31),"Oxide")
    for y in [-.09,.09]:
        for z in [2.33,3.16]:
            box("Gilt border",(.24,y,z),(1.82,.023,.032),"Gold")
        bpy.ops.object.text_add(location=(.24,y*1.2,2.76))
        o=bpy.context.object
        o.name="Frontier lettering"
        o.data.body="SALOON"
        o.data.align_x=o.data.align_y="CENTER"
        o.data.size=.39
        o.rotation_euler=(math.pi/2,0,0 if y<0 else math.pi)
        o.data.materials.append(palette["Ivory"])
        bpy.ops.object.convert(target="MESH")


def crystal():
    ring("Basalt bed",(0,0,.17),1.06,.83,.34,"Basalt",9)
    for i,(x,y,h,r,dx) in enumerate([(0,0,3,.39,.18),(-.48,.09,2,.32,-.42),
            (.48,.13,2.32,.28,.4),(.1,-.49,1.37,.24,-.07),(-.2,.47,1.6,.26,-.1)]):
        profile("Magma shard %d"%i,[(x,y,.18,r*.7),(x+dx*.25,y,h*.45,r),
                (x+dx*.8,y,h*.79,r*.87),(x+dx,y,h,.018)],"Ember",6)
        obj=bpy.context.collection.objects.get("Magma shard %d"%i)
        obj.data.materials.append(palette["Lava"])
        for face in obj.data.polygons:
            if face.index%6 in (2,3):
                face.material_index=1


def lamp():
    for label,z,r,t,h,m in [("Pedestal",.12,.42,.38,.24,"Iron"),
            ("Socket",.38,.31,.21,.28,"Teal"),("Shaft",2.19,.14,.09,3.34,"Teal"),
            ("Neck",3.92,.14,.27,.12,"Gold"),("Lamp bowl",4.07,.23,.43,.18,"Iron")]:
        ring(label,(0,0,z),r,t,h,m)
    profile("Opaline globe",[(0,0,z,r) for z,r in [(4.15,.34),(4.34,.46),
            (4.58,.46),(4.78,.31),(4.82,.21)]],"Opal",16)
    ring("Crown",(0,0,4.83),.32,.17,.13,"Teal")
    ring("Finial",(0,0,4.945),.1,.02,.11,"Gold")


def buoy():
    for label,z,r,t,h,m in [("Keel",.15,.43,.78,.3,"Red"),("Hull stripe",.43,.78,.76,.26,"Ivory"),
            ("Upper float",.68,.76,.51,.24,"Red"),("Deck",.83,.55,.55,.06,"Iron"),
            ("Bell skirt",1.32,.28,.17,.24,"Gold"),("Bell shoulder",1.51,.17,.09,.14,"Gold"),
            ("Beacon deck",1.94,.42,.37,.12,"Red"),("Lens",2.18,.19,.18,.36,"Opal"),
            ("Hood",2.43,.27,.07,.14,"Red")]:
        ring(label,(0,0,z),r,t,h,m)
    beam("Bell suspension",(0,0,1.56),(0,0,1.93),.035,"Iron")
    for i in range(4):
        a=i*TAU/4+TAU/8
        beam("Tower strut",(.48*math.cos(a),.48*math.sin(a),.83),
             (.29*math.cos(a),.29*math.sin(a),1.94),.047,"Red")


def pillar():
    for label,z,r,t,h,m in [("Plinth",.14,.85,.85,.28,"Marble"),("Lower moulding",.39,.77,.63,.22,"Marble"),
            ("Gilt torus",.55,.64,.61,.10,"Gold"),("Collar",4.34,.48,.58,.18,"Gold"),
            ("Capital",4.57,.58,.83,.28,"Marble"),("Abacus trim",4.76,.83,.83,.10,"Gold"),
            ("Abacus",4.905,.88,.88,.19,"Marble")]:
        ring(label,(0,0,z),r,t,h,m,4 if label in ("Plinth","Abacus","Abacus trim") else 16)
    profile("Fluted marble shaft",[(0,0,.59,.57),(0,0,1.1,.57),(0,0,4.27,.47)],"Marble",48,.13)


def cart():
    box("Chassis",(0,0,.51),(1.76,.89,.19),"Iron")
    for x in [-.65,.65]:
        beam("Axle",(x,-.61,.29),(x,.61,.29),.09,"Iron")
        for side in [-1,1]:
            y=side*.54
            beam("Rail wheel",(x,y-.07,.29),(x,y+.07,.29),.29,"Iron",16)
            beam("Hub",(x,y-.09,.29),(x,y+.09,.29),.105,"Gold",12)
    box("Bed",(0,0,.66),(1.68,1.0,.14),"Wood")
    for i in range(4):
        x=.82+i*.05
        y=.48+i*.028
        z=.78+i*.17
        for s in [-1,1]:
            box("Side board",(0,s*y,z),(2*x,.09,.164),"Wood" if i%2 else "Oak")
            box("End board",(s*x,0,z),(.08,2*y,.164),"Oak")
    for x in [-.68,.68]:
        for s in [-1,1]:
            beam("Iron binding",(x,s*.53,.71),(x,s*.622,1.37),.048,"Iron",4)


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system="METRIC"
    for name,color in {"Bark":(.18,.069,.031),"Wood":(.40,.175,.062),"Oak":(.56,.27,.09),
            "Fir":(.018,.17,.085),"Pine":(.026,.26,.12),"Spruce":(.046,.34,.15),
            "Tips":(.098,.44,.19),"Jade":(.067,.34,.17),"Sage":(.12,.43,.22),
            "Ivory":(.94,.84,.61),"Oxide":(.27,.067,.032),"Basalt":(.071,.054,.076),
            "Teal":(.034,.18,.19),"Red":(.71,.056,.032),"Marble":(.85,.85,.77)}.items():
        material(name,color)
    material("Iron",(.08,.10,.12),.74)
    material("Gold",(.76,.42,.095),.65)
    material("Ember",(.93,.083,.012),glow=.75)
    material("Lava",(1,.33,.023),glow=2)
    material("Opal",(1,.77,.38),glow=1.8)
    for name,build in [("pine_tree",pine),("western_cactus",cactus),("saloon_sign",sign),
            ("volcano_crystal",crystal),("city_lamppost",lamp),("harbor_buoy",buoy),
            ("sky_gazebo_pillar",pillar),("mine_cart",cart)]:
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete()
        build()
        bpy.ops.export_scene.gltf(filepath=str(OUT/f"{name}.glb"),export_format="GLB",
                                  export_yup=True,export_draco_mesh_compression_enable=False)


if __name__=="__main__":
    main()
