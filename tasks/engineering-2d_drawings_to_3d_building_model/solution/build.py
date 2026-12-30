"""Betonwerk Katzenberger - Hall + Tower reconstruction (Blender 4.5, run with -b --python).

All coordinates below are in METERS in the anchor frame of input/base_model.obj
(+X east, +Y north, +Z up, ground floor z=0); geometry is written in millimeters.
"""
import bpy, math, os, sys
from mathutils import Vector

OUT_DIR = '/media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/output'
MM = 1000.0

# ----------------------------------------------------------------------------- helpers
def area2(poly):
    return sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
               for i in range(len(poly))) / 2.0

def ccw(poly):
    poly = [tuple(map(float, p)) for p in poly]
    return poly if area2(poly) > 0 else poly[::-1]

class Acc:
    """Accumulates closed polyhedra (prisms) into one mesh object."""
    def __init__(self, name):
        self.name, self.v, self.f = name, [], []

    def prism(self, poly, z0, z1):
        """Vertical extrusion of a simple 2D polygon (meters)."""
        poly = ccw(poly); n = len(poly); b = len(self.v)
        self.v += [(x * MM, y * MM, z0 * MM) for x, y in poly]
        self.v += [(x * MM, y * MM, z1 * MM) for x, y in poly]
        self.f.append([b + i for i in range(n - 1, -1, -1)])
        self.f.append([b + n + i for i in range(n)])
        for i in range(n):
            j = (i + 1) % n
            self.f.append([b + i, b + j, b + n + j, b + n + i])

    def box(self, x0, x1, y0, y1, z0, z1):
        self.prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1)

    def hexa(self, bot, top):
        """General hexahedron: bot/top = 4 xyz points each (meters), bottom CCW seen from above."""
        b = len(self.v)
        self.v += [tuple(c * MM for c in p) for p in bot] + [tuple(c * MM for c in p) for p in top]
        self.f.append([b + 3, b + 2, b + 1, b + 0])
        self.f.append([b + 4, b + 5, b + 6, b + 7])
        for i in range(4):
            j = (i + 1) % 4
            self.f.append([b + i, b + j, b + 4 + j, b + 4 + i])

    def profile_x(self, prof, x0, x1):
        """Extrude a (y,z) profile polygon along X from x0 to x1."""
        prof = ccw(prof)  # CCW in (y,z)
        n = len(prof); b = len(self.v)
        self.v += [(x0 * MM, y * MM, z * MM) for y, z in prof]
        self.v += [(x1 * MM, y * MM, z * MM) for y, z in prof]
        # (y,z) CCW seen from +X -> face at x1 keeps order, face at x0 reversed
        self.f.append([b + i for i in range(n - 1, -1, -1)])
        self.f.append([b + n + i for i in range(n)])
        for i in range(n):
            j = (i + 1) % n
            self.f.append([b + i, b + j, b + n + j, b + n + i])

    def obj(self, coll):
        me = bpy.data.meshes.new(self.name)
        me.from_pydata(self.v, [], self.f)
        me.validate(clean_customdata=False)
        me.update()
        # make normals consistent / outward per closed shell
        import bmesh
        bm = bmesh.new(); bm.from_mesh(me)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(me); bm.free()
        ob = bpy.data.objects.new(self.name, me)
        coll.objects.link(ob)
        return ob

def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

def unit(a, b):
    d = Vector((b[0] - a[0], b[1] - a[1])); L = d.length
    return d / L, L

def offset_poly(poly, d):
    """Mitered inward offset of a CCW polygon by d."""
    n = len(poly); lines = []
    for i in range(n):
        t, _ = unit(poly[i], poly[(i + 1) % n])
        nrm = Vector((-t.y, t.x))
        lines.append((Vector(poly[i]) + nrm * d, t))
    out = []
    for i in range(n):
        p1, t1 = lines[i - 1]; p2, t2 = lines[i]
        den = t1.x * t2.y - t1.y * t2.x
        a = ((p2.x - p1.x) * t2.y - (p2.y - p1.y) * t2.x) / den
        q = p1 + t1 * a
        out.append((q.x, q.y))
    return out

def seg_interval_in_convex(p, q, poly):
    """Parameter interval [t0,t1] of segment p->q inside convex CCW polygon (or None)."""
    t0, t1 = 0.0, 1.0
    poly = ccw(poly); n = len(poly)
    for i in range(n):
        a = poly[i]; b = poly[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        # inside: cross(e, x-a) >= 0
        fp = ex * (p[1] - a[1]) - ey * (p[0] - a[0])
        fq = ex * (q[1] - a[1]) - ey * (q[0] - a[0])
        if fp < 0 and fq < 0:
            return None
        if fp < 0 or fq < 0:
            t = fp / (fp - fq)
            if fp < 0: t0 = max(t0, t)
            else: t1 = min(t1, t)
    return (t0, t1) if t1 > t0 else None

def subtract_intervals(base, cuts):
    out = [base]
    for c0, c1 in cuts:
        nxt = []
        for a, b in out:
            if c1 <= a or c0 >= b:
                nxt.append((a, b)); continue
            if c0 > a: nxt.append((a, c0))
            if c1 < b: nxt.append((c1, b))
        out = nxt
    return [(a, b) for a, b in out if b - a > 1e-6]

class Frame:
    """Local 2D frame: origin + rotation (deg). u along local x, v along local y."""
    def __init__(self, origin, ang_deg):
        self.o = Vector(origin); a = math.radians(ang_deg)
        self.ex = Vector((math.cos(a), math.sin(a))); self.ey = Vector((-math.sin(a), math.cos(a)))
    def w(self, u, v):
        p = self.o + self.ex * u + self.ey * v
        return (p.x, p.y)
    def rect(self, u0, u1, v0, v1):
        return [self.w(u0, v0), self.w(u1, v0), self.w(u1, v1), self.w(u0, v1)]

def frame_from_edge(a, b):
    t, L = unit(a, b)
    return Frame(a, math.degrees(math.atan2(t.y, t.x))), L

def wall_with_openings(acc, a, b, thick, z0, z1, openings=(), inward=True):
    """Wall on the left (inward for CCW outline) of edge a->b. openings: (s0,s1,zb,zt) in meters along edge."""
    fr, L = frame_from_edge(a, b)
    v0, v1 = (0.0, thick) if inward else (-thick, 0.0)
    cuts = sorted(openings)
    # full-height pieces between openings
    s_prev = 0.0
    for s0, s1, zb, zt in cuts:
        if s0 > s_prev: acc.prism(fr.rect(s_prev, s0, v0, v1), z0, z1)
        if zb > z0: acc.prism(fr.rect(s0, s1, v0, v1), z0, zb)
        if zt < z1: acc.prism(fr.rect(s0, s1, v0, v1), zt, z1)
        s_prev = s1
    if s_prev < L: acc.prism(fr.rect(s_prev, L, v0, v1), z0, z1)

# ----------------------------------------------------------------------------- scene setup
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.name = 'Betonwerk_Katzenberger'
us = scene.unit_settings
us.system = 'METRIC'; us.scale_length = 0.001; us.length_unit = 'MILLIMETERS'

def new_coll(name):
    c = bpy.data.collections.new(name); scene.collection.children.link(c); return c

C_HALL = new_coll('Hall'); C_STRUCT = new_coll('Structure'); C_MOD = new_coll('Workshop_Modules')
C_FC = new_coll('Foodcourt'); C_TOWER = new_coll('Tower')

# ----------------------------------------------------------------------------- key dimensions
WT = 0.30                       # wall thickness
Z_CEIL, Z_ROOF = 11.82, 12.22   # hall ceiling / roof top
HALL = [(10.227, 2.9), (40.10, 2.9), (40.10, 50.31), (34.32, 61.01), (5.31, 45.24), (2.54, 36.40)]
HALL_IN = offset_poly(HALL, WT)

MOD_H = 16.30
HOSTEL = [(15.041, 0.0), (26.041, 0.0), (26.041, 16.5), (15.041, 16.5)]
AT_SW = (4.586, 23.19); AT_NW = (1.838, 34.871)
_at_ang = math.degrees(math.atan2(AT_NW[1] - AT_SW[1], AT_NW[0] - AT_SW[0])) - 90.0   # ~ +13.24 deg
AT_FR = Frame(AT_SW, _at_ang)
AT_W, AT_D = 12.40, math.dist(AT_SW, AT_NW)
ATELIER = AT_FR.rect(0, AT_W, 0, AT_D)
CAFE = [(28.32, 27.16), (42.05, 22.60), (46.38, 35.64), (32.65, 40.20)]
FOODCOURT = [(6.46, 44.80), (27.80, 49.46), (31.178, 67.94), (0.013, 67.85)]
FC_H = 7.70

TW_X0, TW_X1, TW_Y0, TW_Y1, TW_H = 40.10, 54.90, 40.47, 49.17, 36.00
# nine storeys on a uniform 4.0 m grid (snapshot transoms read 0, 4.00, 8.01 ... 36.04 m)
TW_LEVELS = [4.0 * k for k in range(10)]
CORE_X0, CORE_X1, CORE_Y0, CORE_Y1 = 54.90, 58.022, 43.10, 47.40
CAP_X0, CAP_Z1 = 47.20, 40.00

# ============================================================================= HALL
walls = Acc('Hall_Walls')
n = len(HALL)
def edge_cuts(i, polys):
    a, b = HALL[i], HALL[(i + 1) % n]
    ai, bi = HALL_IN[i], HALL_IN[(i + 1) % n]
    L = math.dist(a, b)
    cuts = []
    for poly in polys:
        r1 = seg_interval_in_convex(a, b, poly)
        r2 = seg_interval_in_convex(ai, bi, poly)
        if r1 and r2:
            t0, t1 = max(r1[0], r2[0]), min(r1[1], r2[1])
            if t1 > t0: cuts.append((t0, t1))
    return cuts

for i in range(1, n):          # edge 0 (south) is the open structural frame
    a, b = HALL[i], HALL[(i + 1) % n]
    ai, bi = HALL_IN[i], HALL_IN[(i + 1) % n]
    cuts = edge_cuts(i, [CAFE, ATELIER])
    for t0, t1 in subtract_intervals((0.0, 1.0), cuts):
        po0, po1 = lerp(a, b, t0), lerp(a, b, t1)
        # inner points: mitred at true corners, perpendicular elsewhere
        fr, L = frame_from_edge(a, b)
        pi0 = ai if t0 == 0.0 else fr.w(t0 * L, WT)
        pi1 = bi if t1 == 1.0 else fr.w(t1 * L, WT)
        walls.prism([po0, po1, pi1, pi0], 0.0, Z_ROOF)
walls.obj(C_HALL)

roof = Acc('Hall_Roof')
roof.prism(HALL_IN, Z_CEIL, Z_ROOF)
roof.obj(C_HALL)

# vertical metal-panel cladding ribs on the north-facing walls (edges 2,3,4)
clad = Acc('Hall_North_Cladding')
for i in (2, 3, 4):
    a, b = HALL[i], HALL[(i + 1) % n]
    fr, L = frame_from_edge(a, b)
    k = int(L // 1.0)
    for j in range(1, k + 1):
        s = j * L / (k + 1)
        clad.prism(fr.rect(s - 0.05, s + 0.05, -0.06, 0.0), 0.0, Z_ROOF)
    # top coping
    clad.prism(fr.rect(0.0, L, -0.08, WT), Z_ROOF, Z_ROOF + 0.10)
clad.obj(C_HALL)

# open south structural frame (y = 2.9)
sf = Acc('Hall_South_Frame')
X_SW, X_SE, Y_S = 10.227, 40.10, 2.90
HX0, HX1 = 15.041, 26.041
for x0, x1 in ((X_SW, HX0), (HX1, X_SE)):
    sf.box(x0, x1, Y_S, Y_S + 0.40, 10.30, Z_ROOF)          # fascia / edge beam
sf.box(X_SW, X_SW + 0.40, Y_S, Y_S + 0.40, 0.0, 10.30)      # corner posts
sf.box(X_SE - 0.40, X_SE, Y_S, Y_S + 0.40, 0.0, 10.30)
for x0, x1 in ((X_SW + 0.40, HX0), (HX1, X_SE - 0.40)):     # opaque lower wall
    sf.box(x0, x1, Y_S, Y_S + 0.20, 0.0, 5.00)
    sf.box(x0, x1, Y_S, Y_S + 0.35, 4.90, 5.05)              # sill
sf.obj(C_HALL)

# ============================================================================= STRUCTURE
cols = Acc('Structure_Columns')
beams = Acc('Structure_Crane_Runways')
Z_CB, Z_BT = 7.83, 8.63        # runway beam underside / top
rows = {
    # name: (column y0, y1, beam sides(list of (y0,y1)), column x centres, beam x range)
    'S': (2.90, 3.50, [(3.50, 4.00)], [10.527, 13.83, 26.73, 39.63, 52.531], (10.227, 105.90)),
    'M': (21.50, 22.10, [(21.10, 21.50), (22.10, 22.50)], [6.83, 13.83, 26.73, 39.63, 52.53], (5.90, 98.70)),
    'N': (39.45, 40.05, [(40.05, 40.55)], [4.40, 13.83, 26.73, 39.63, 53.53], (3.80, 98.70)),
}
OUT_TOP = {'S': 10.75, 'M': 10.40, 'N': 11.00}   # free-standing column tops east of the hall (snapshot)
for rname, (cy0, cy1, bsides, xs, (bx0, bx1)) in rows.items():
    cym = 0.5 * (cy0 + cy1)
    for xc in xs:
        top = OUT_TOP[rname] if xc > 41.0 else Z_CEIL
        x0, x1 = xc - 0.30, xc + 0.30
        cols.box(x0, x1, cy0, cy1, 0.0, Z_CB)                      # lower shaft
        cols.box(x0 + 0.10, x1 - 0.10, cym - 0.20, cym + 0.20, Z_CB, top)   # upper shaft
        for by0, by1 in bsides:                                     # tapered corbel(s)
            if by0 >= cy1 - 1e-6:   # beam north of column
                prof = [(cy0, Z_CB), (cy0, 6.70), (cy1, 6.70), (by1 + 0.05, 7.35), (by1 + 0.05, Z_CB)]
            else:                    # beam south of column
                prof = [(cy1, Z_CB), (cy1, 6.70), (cy0, 6.70), (by0 - 0.05, 7.35), (by0 - 0.05, Z_CB)]
            cols.profile_x(prof, x0, x1)
    for by0, by1 in bsides:
        beams.box(bx0, bx1, by0, by1, Z_CB, Z_BT)
        beams.box(bx0, bx1, by0 + 0.10, by1 - 0.10, Z_BT, Z_BT + 0.08)   # rail
cols.obj(C_STRUCT); beams.obj(C_STRUCT)

# ============================================================================= WORKSHOP MODULES
def module(name, corners, slabs, openings=None, partial=None):
    """corners: 4 CCW points (SW,SE,NE,NW). slabs: list of z (top of slab).
    openings: {edge_index: [(s0,s1,zb,zt), ...]}; partial: {z: (v0_frac, v1_frac)} along edge 0 normal."""
    acc = Acc(name)
    corners = ccw(corners)
    inner = offset_poly(corners, WT)
    for i in range(4):
        a, b = corners[i], corners[(i + 1) % 4]
        ai, bi = inner[i], inner[(i + 1) % 4]
        ops = (openings or {}).get(i, [])
        if not ops:
            acc.prism([a, b, bi, ai], 0.0, MOD_H)
        else:
            fr, L = frame_from_edge(a, b)
            s_prev = 0.0; pieces = []
            for s0, s1, zb, zt in sorted(ops):
                pieces.append((s_prev, s0, 0.0, MOD_H))
                pieces.append((s0, s1, zt, MOD_H))
                if zb > 0: pieces.append((s0, s1, 0.0, zb))
                s_prev = s1
            pieces.append((s_prev, L, 0.0, MOD_H))
            for s0, s1, z0, z1 in pieces:
                if s1 - s0 < 1e-6 or z1 - z0 < 1e-6: continue
                o0, o1 = fr.w(s0, 0), fr.w(s1, 0)
                i0 = ai if s0 == 0.0 else fr.w(s0, WT)
                i1 = bi if abs(s1 - L) < 1e-9 else fr.w(s1, WT)
                acc.prism([o0, o1, i1, i0], z0, z1)
    acc.prism(inner, MOD_H - 0.30, MOD_H)                    # roof slab
    fr0, L0 = frame_from_edge(corners[0], corners[1])
    D = math.dist(corners[1], corners[2])
    for z in slabs:
        f0, f1 = (partial or {}).get(z, (0.0, 1.0))
        v0 = WT + f0 * (D - 2 * WT); v1 = WT + f1 * (D - 2 * WT)
        acc.prism(fr0.rect(WT, L0 - WT, v0, v1), z - 0.25, z)
    return acc.obj(C_MOD)

module('Module_Hostel', HOSTEL, [4.03, 7.83])
module('Module_Atelier', ATELIER, [4.03, 7.83])
# cafe: east face (edge 1, SE->NE) has an exterior door; 1.OG gallery at 6.13 (partial, north part)
module('Module_Cafe', CAFE, [6.13], openings={1: [(3.62, 5.02, 0.0, 2.50)]}, partial={6.13: (0.40, 1.0)})

# ============================================================================= FOODCOURT
fc = Acc('Foodcourt')
fcp = ccw(FOODCOURT); fci = offset_poly(fcp, WT)
for i in range(4):
    fc.prism([fcp[i], fcp[(i + 1) % 4], fci[(i + 1) % 4], fci[i]], 0.0, FC_H)
fc.prism(fci, FC_H - 0.30, FC_H)
fc.obj(C_FC)

# ============================================================================= TOWER
tw = Acc('Tower_Main_Block')
x0, x1, y0, y1 = TW_X0, TW_X1, TW_Y0, TW_Y1
tw.box(x0, x1, y0, y0 + WT, 0.0, TW_H)                      # south facade
tw.box(x0, x1, y1 - WT, y1, 0.0, TW_H)                      # north facade
tw.box(x0, x0 + WT, y0 + WT, y1 - WT, 0.0, TW_H)            # west facade
tw.box(x1 - WT, x1, y0 + WT, y1 - WT, 0.0, TW_H)            # east facade
tw.box(x0 + WT, x1 - WT, y0 + WT, y1 - WT, TW_H - 0.35, TW_H)   # roof slab
tw.box(x0, x1, y0, y1, TW_H, TW_H + 0.05)                   # roof edge / coping
tw.obj(C_TOWER)

slabs = Acc('Tower_Floor_Slabs')
for z in TW_LEVELS[1:-1]:
    slabs.box(x0 + WT, x1 - WT, y0 + WT, y1 - WT, z - 0.30, z)
slabs.box(x0 + WT, x1 - WT, y0 + WT, y1 - WT, 0.0, 0.05)
# 1.OG / 2.OG rooms projecting west into the hall (library / gallery)
PX0 = 37.30
slabs.box(PX0, x0, y0 + 0.03, y1 - 0.08, TW_LEVELS[1] - 0.30, TW_LEVELS[1])
slabs.box(PX0, x0, y0 + 0.03, y1 - 0.08, TW_LEVELS[2] - 0.30, TW_LEVELS[2])
slabs.box(PX0, PX0 + 0.25, y0 + 0.03, y1 - 0.08, TW_LEVELS[1], Z_CEIL)          # glazed/solid front
slabs.box(PX0, x0, y0 + 0.03, y0 + 0.28, TW_LEVELS[1], Z_CEIL)
slabs.box(PX0, x0, y1 - 0.33, y1 - 0.08, TW_LEVELS[1], Z_CEIL)
slabs.obj(C_TOWER)

# ---- glass circulation core (curtain wall) ---------------------------------
glass = Acc('Tower_Core_CurtainWall_Glass')
mull = Acc('Tower_Core_CurtainWall_Mullions')
cx0, cx1, cy0, cy1 = CORE_X0, CORE_X1, CORE_Y0, CORE_Y1
MD, MW, GI = 0.15, 0.06, 0.07      # mullion depth, width, glass inset
glass.box(cx0, cx1 - GI, cy0 + GI, cy0 + GI + 0.02, 0.0, TW_H)              # south
glass.box(cx1 - GI - 0.02, cx1 - GI, cy0 + GI, cy1 - GI, 0.0, TW_H)         # east
glass.box(cx0, cx1 - GI, cy1 - GI - 0.02, cy1 - GI, 0.0, TW_H)              # north
glass.obj(C_TOWER)

def div(a, b, nb):
    return [a + (b - a) * k / nb for k in range(nb + 1)]
for x in div(cx0 + 0.10, cx1, 4)[:-1]:                     # south/north faces
    mull.box(x - MW / 2, x + MW / 2, cy0, cy0 + MD, 0.0, TW_H)
    mull.box(x - MW / 2, x + MW / 2, cy1 - MD, cy1, 0.0, TW_H)
for y in div(cy0, cy1, 8)[1:-1]:                           # east face
    mull.box(cx1 - MD, cx1, y - MW / 2, y + MW / 2, 0.0, TW_H)
mull.box(cx1 - MD, cx1, cy0, cy0 + MD, 0.0, TW_H)          # corner posts
mull.box(cx1 - MD, cx1, cy1 - MD, cy1, 0.0, TW_H)
for z in TW_LEVELS:                                         # transoms at floor levels
    zb, zt = max(0.0, z - 0.10), min(TW_H, z + 0.10) if z > 0 else 0.20
    mull.box(cx0, cx1, cy0, cy0 + MD, zb, zt)
    mull.box(cx0, cx1, cy1 - MD, cy1, zb, zt)
    mull.box(cx1 - MD, cx1, cy0, cy1, zb, zt)
mull.obj(C_TOWER)

# ---- stair inside the core: four flights per storey around an open well -----
st = Acc('Tower_Core_Stair')
ix0, ix1, iy0, iy1 = cx0 + 0.05, cx1 - MD - 0.05, cy0 + MD + 0.05, cy1 - MD - 0.05
SW_ = 1.00   # stair width
T = 0.20     # waist / landing thickness
corners_l = [(ix1 - SW_, ix1, iy0, iy0 + SW_), (ix1 - SW_, ix1, iy1 - SW_, iy1),
             (ix0, ix0 + SW_, iy1 - SW_, iy1), (ix0, ix0 + SW_, iy0, iy0 + SW_)]   # SE, NE, NW, SW
runs = [(ix1 - SW_) - (ix0 + SW_), (iy1 - SW_) - (iy0 + SW_)]
perim = 2 * runs[0] + 2 * runs[1]
for k in range(len(TW_LEVELS) - 1):
    za, zb = TW_LEVELS[k], TW_LEVELS[k + 1]
    h = zb - za
    z = za
    # floor landing (SW corner) at storey level
    lx0, lx1, ly0, ly1 = corners_l[3]
    st.box(lx0, lx1, ly0, ly1, max(0.0, z - T), z if z > 0 else 0.05)
    flights = [('S', runs[0]), ('E', runs[1]), ('N', runs[0]), ('W', runs[1])]
    for fi, (side, run) in enumerate(flights):
        dz = h * run / perim
        z2 = z + dz
        if side == 'S':
            bot = [(ix0 + SW_, iy0, z - T), (ix1 - SW_, iy0, z2 - T), (ix1 - SW_, iy0 + SW_, z2 - T), (ix0 + SW_, iy0 + SW_, z - T)]
        elif side == 'E':
            bot = [(ix1 - SW_, iy0 + SW_, z - T), (ix1, iy0 + SW_, z - T), (ix1, iy1 - SW_, z2 - T), (ix1 - SW_, iy1 - SW_, z2 - T)]
        elif side == 'N':
            bot = [(ix0 + SW_, iy1 - SW_, z2 - T), (ix1 - SW_, iy1 - SW_, z - T), (ix1 - SW_, iy1, z - T), (ix0 + SW_, iy1, z2 - T)]
        else:
            bot = [(ix0, iy0 + SW_, z2 - T), (ix0 + SW_, iy0 + SW_, z2 - T), (ix0 + SW_, iy1 - SW_, z - T), (ix0, iy1 - SW_, z - T)]
        top = [(p[0], p[1], max(p[2] + T, max(p[2], 0.0) + 0.05)) for p in bot]
        bot = [(p[0], p[1], max(p[2], 0.0)) for p in bot]
        st.hexa(bot, top)
        z = z2
        if fi < 3:   # intermediate corner landing after this flight (SE, NE, NW)
            lx0, lx1, ly0, ly1 = corners_l[fi]
            st.box(lx0, lx1, ly0, ly1, z - T, z)
st.obj(C_TOWER)

# ---- metal cap above the curtain wall ---------------------------------------
cap = Acc('Tower_Metal_Cap')
cap.box(CAP_X0, cx1, cy0, cy1, TW_H, CAP_Z1)
RD, RW = 0.12, 0.08
for x in div(CAP_X0, cx1, 14)[1:-1]:
    cap.box(x - RW / 2, x + RW / 2, cy0 - RD, cy0, TW_H, CAP_Z1)
    cap.box(x - RW / 2, x + RW / 2, cy1, cy1 + RD, TW_H, CAP_Z1)
for y in div(cy0, cy1, 6)[1:-1]:
    cap.box(cx1, cx1 + RD, y - RW / 2, y + RW / 2, TW_H, CAP_Z1)
    cap.box(CAP_X0 - RD, CAP_X0, y - RW / 2, y + RW / 2, TW_H, CAP_Z1)
for (xx, yy) in ((CAP_X0, cy0), (cx1, cy0), (cx1, cy1), (CAP_X0, cy1)):   # corner angles
    cap.box(xx - RD, xx + RD, yy - RD, yy + RD, TW_H, CAP_Z1)
cap.box(CAP_X0 - RD, cx1 + RD, cy0 - RD, cy1 + RD, CAP_Z1, CAP_Z1 + 0.05)   # top edge plate
cap.obj(C_TOWER)

# ============================================================================= finalize
# Plain mesh objects only (no modifiers, no instances) -> evaluated == stored geometry.

os.makedirs(OUT_DIR, exist_ok=True)
blend_path = os.path.join(OUT_DIR, 'model.blend')
obj_path = os.path.join(OUT_DIR, 'model.obj')

# simple viewport materials to help readability (not scored)
def mat(name, rgba):
    m = bpy.data.materials.new(name); m.diffuse_color = rgba; return m
MATS = {'Glass': mat('Glass', (0.55, 0.65, 0.7, 0.35)), 'Metal': mat('Metal', (0.35, 0.36, 0.38, 1)),
        'Concrete': mat('Concrete', (0.85, 0.85, 0.83, 1)), 'Steel': mat('Steel', (0.6, 0.6, 0.62, 1))}
for ob in scene.objects:
    key = 'Glass' if 'Glass' in ob.name else 'Metal' if ('Mullion' in ob.name or 'Cap' in ob.name or 'Cladding' in ob.name) \
        else 'Steel' if 'Runway' in ob.name else 'Concrete'
    ob.data.materials.append(MATS[key])

bpy.ops.file.pack_all()
bpy.context.preferences.filepaths.save_version = 0      # no model.blend1 backup next to the deliverable
bpy.ops.wm.save_as_mainfile(filepath=blend_path, compress=False)
bpy.ops.wm.obj_export(filepath=obj_path, forward_axis='Y', up_axis='Z', global_scale=1.0,
                      apply_modifiers=True, export_selected_objects=False, export_materials=False,
                      export_uv=False, export_normals=True, export_triangulated_mesh=False,
                      export_object_groups=False, path_mode='AUTO')
tot_v = sum(len(o.data.vertices) for o in scene.objects); tot_f = sum(len(o.data.polygons) for o in scene.objects)
print('BUILD OK objects=%d verts=%d faces=%d' % (len(scene.objects), tot_v, tot_f))
