"""Build the Starstride item library from its catalog, in meters."""
import json
import math
import struct
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
TAU = math.tau


def circle(radius, sides, phase=0):
    return [(radius * math.cos(phase + TAU*i/sides),
             radius * math.sin(phase + TAU*i/sides)) for i in range(sides)]


class Mesh:
    def __init__(self, item):
        self.item = item
        self.faces = {}
        self.colors = [item["color"], [.055, .08, .13], [.82, .97, 1]]

    def solid(self, rings, mat):
        """Join convex sections and orient each face away from their center."""
        points = sum(rings, [])
        center = [sum(axis)/len(points) for axis in zip(*points)]
        faces = [rings[0], rings[-1]]
        for a, b in zip(rings, rings[1:]):
            for i in range(len(a)):
                faces.append([a[i-1], a[i], b[i], b[i-1]])
        out = self.faces.setdefault(mat, [])
        for face in faces:
            for i in range(1, len(face)-1):
                a, b, c = face[0], face[i], face[i+1]
                u = [y-x for x, y in zip(a, b)]
                v = [y-x for x, y in zip(a, c)]
                n = [u[(k+1)%3]*v[(k+2)%3]-u[(k+2)%3]*v[(k+1)%3] for k in range(3)]
                length = math.hypot(*n)
                if length < 1e-9:
                    continue
                if sum(t*(x-y) for t, x, y in zip(n, a, center)) < 0:
                    b, c = c, b
                    length = -length
                normal = tuple(t/length for t in n)
                out.extend((p, normal) for p in (a, b, c))

    def badge(self, polygon, near, far, mat):
        self.solid([[(x, y, z) for x, y in polygon] for z in (near, far)], mat)

    def stroke(self, a, b, width, mat=2, z=.13):
        dx, dy = b[0]-a[0], b[1]-a[1]
        scale = width/(2*math.hypot(dx, dy))
        x, y = -dy*scale, dx*scale
        self.badge([(a[0]+x,a[1]+y),(b[0]+x,b[1]+y),
                    (b[0]-x,b[1]-y),(a[0]-x,a[1]-y)], -z, z, mat)

    def lathe(self, profile, sides, mat, x=0, z=0):
        self.solid([[(x+a,y,z+b) for a,b in circle(r,sides,math.pi/4)]
                    for y,r in profile], mat)

    def write(self):
        blob = bytearray()
        views, accessors, primitives = [], [], []
        for mat, vertices in sorted(self.faces.items()):
            attrs = {}
            for col, semantic in enumerate(("POSITION", "NORMAL")):
                points = [v[col] for v in vertices]
                raw = b''.join(struct.pack('<3f', *p) for p in points)
                attrs[semantic] = len(accessors)
                acc = dict(bufferView=len(views), componentType=5126,
                           count=len(points), type="VEC3")
                if col == 0:
                    axes = list(zip(*struct.iter_unpack('<3f', raw)))
                    acc.update(min=list(map(min, axes)), max=list(map(max, axes)))
                accessors.append(acc)
                views.append(dict(buffer=0,byteOffset=len(blob),byteLength=len(raw),target=34962))
                blob.extend(raw)
            primitives.append(dict(attributes=attrs, material=mat))
        materials = [dict(pbrMetallicRoughness=dict(baseColorFactor=[*c,1],
                          metallicFactor=.35,roughnessFactor=.45),
                          emissiveFactor=[v*(.45 if i != 1 else 0) for v in c])
                     for i,c in enumerate(self.colors)]
        doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])],
                   nodes=[dict(mesh=0,name=self.item["id"])], meshes=[dict(primitives=primitives)],
                   materials=materials,accessors=accessors,bufferViews=views,buffers=[dict(byteLength=len(blob))])
        js = json.dumps(doc,separators=(',', ':')).encode()
        js += b' '*(-len(js)%4)
        chunks = struct.pack('<I4s',len(js),b'JSON')+js+struct.pack('<I4s',len(blob),b'BIN\0')+blob
        (ASSETS/self.item['model']).write_bytes(struct.pack('<4sII',b'glTF',2,12+len(chunks))+chunks)


# Glyph paths on a small integer grid, mirrored onto both faces by extrusion.
GLYPHS = {
    'top_speed': ['02 22 12', '02 21 00'],
    'boost': ['02 12 21', '01 11 20'],
    'charge': ['22 01 21 00'],
    'glide': ['02 10 22 11'],
    'turn': ['00 01 12 22','21 22 12'],
    'weight': ['00 20 12 00'],
    'offense': ['00 22','01 10'],
    'defense': ['02 22 21 10 01 02'],
    'max_hp': ['01 21','10 12'],
    'all_up': ['00 12 20','10 12'],
    'curse_down': ['02 10 22','10 12'],
}


def patch(m, key):
    m.badge(circle(.50,6,math.pi/2),-.08,.08,1)
    m.badge(circle(.44,6,math.pi/2),-.105,.105,0)
    if key == 'all_up':
        rim = circle(.48,6,math.pi/2)
        for i,color in enumerate([[1,.1,.2],[1,.5,.1],[1,.9,.1],[.1,1,.3],[.1,.6,1],[.7,.2,1]]):
            m.colors.append(color)
            m.stroke(rim[i-1],rim[i],.045,len(m.colors)-1,.11)
    for path in GLYPHS[key]:
        points = [tuple((int(k)-1)*.21 for k in p) for p in path.split()]
        for a,b in zip(points, points[1:]):
            m.stroke(a,b,.075)


def crate(m, count):
    m.lathe([(-.60,.78),(-.51,.93),(.51,.93),(.60,.78)],4,0)
    for y in (-.48,.40):
        m.lathe([(y,.96),(y+.08,.96)],4,1)
    for i in range(count):
        x = (i-(count-1)/2)*.22
        m.badge([(x-.08,.1),(x,.22),(x+.08,.1),(x,-.09)],-.69,.69,2)


def ability(m, key):
    if key == 'plasma_arc':
        for poly in [[(.12,.64),(-.38,-.07),(.15,-.03)],[(.38,.1),(-.12,.08),(-.21,-.64)]]:
            m.badge(poly,-.12,.12,0)
        m.stroke((.08,.37),(-.12,.05),.05)
    elif key == 'frost_nova':
        for x,h in [(0,.68),(-.28,.34),(.28,.45)]:
            m.lathe([(-.5,0),(-.18,.22),(h-.19,.15),(h,0)],5,0 if x==0 else 2,x)
    elif key == 'solar_flare':
        m.lathe([(-.48,.08),(-.24,.4),(.04,.43),(.32,.25),(.68,0)],7,0)
        m.badge([(-.24,-.24),(.04,.29),(.18,-.19),(0,-.36)],-.38,.38,2)
    elif key in ('whirl_blade','grav_magnet'):
        ring = circle(.37,16)
        for i in range(16):
            if key == 'grav_magnet' and i < 8:
                continue
            m.stroke(ring[i-1 if key=='whirl_blade' else i],ring[i if key=='whirl_blade' else (i+1)%16],.14,0)
        for sign in (-1,1):
            if key=='grav_magnet':
                m.stroke((sign*.37,-.02),(sign*.37,.33),.16,0)
                m.stroke((sign*.37,.31),(sign*.37,.47),.16,2)
            else:
                m.badge([(sign*x,sign*y) for x,y in [(.32,-.17),(.66,.27),(.29,.12)]],-.07,.07,2)
    elif key == 'aegis_orb':
        m.lathe([(-.61,0),(.09,.51),(.55,0)],4,0)
        m.lathe([(.04,.52),(.13,.52)],4,2)
    elif key == 'nitro_cell':
        m.lathe([(-.54,.22),(-.42,.33),(.32,.33),(.43,.21),(.55,.21)],8,0)
        for y in (-.39,.24,.48):
            m.lathe([(y,.34 if y<.4 else .23),(y+.06,.34 if y<.4 else .23)],8,1 if y>.4 else 2)
    elif key == 'star_mine':
        m.lathe([(-.34,.08),(-.18,.32),(.18,.32),(.34,.08)],8,1)
        for x,y in circle(1,8):
            m.badge([(.24*x-.13*y,.24*y+.13*x),(.67*x,.67*y),
                     (.24*x+.13*y,.24*y-.13*x)],-.11,.11,0)
        m.badge(circle(.14,8),-.33,.33,2)


def main():
    catalog = json.loads((ASSETS/'data/items.json').read_text())
    for section, entries in catalog.items():
        for index,item in enumerate(entries):
            mesh = Mesh(item)
            if section == 'stat_patches':
                patch(mesh,item['id'])
            elif section == 'boxes':
                crate(mesh,index+1)
            else:
                ability(mesh,item['id'])
            mesh.write()


if __name__ == '__main__':
    main()
