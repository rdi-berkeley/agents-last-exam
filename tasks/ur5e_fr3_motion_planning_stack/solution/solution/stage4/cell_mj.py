"""Shared cell on MuJoCo (reference solution, task venv): combined MJCF, 13-DoF full collision checker, RRT-Connect.

Cell file = task scene format with both robots' base transforms. Joint order of every 13-vector (= MoveIt group
both_arms): ur_shoulder_pan_joint ... ur_wrist_3_joint, fr3_joint1 ... fr3_joint7.

build_cell_xml(cell, ur_xml, fr3_xml): both published Stage 2 MJCFs merged into one model. Every UR name and name
reference gets the prefix 'ur_'; plane geoms and <contact> excludes of the inputs are dropped (exemptions are applied
explicitly by the checker); meshes are referenced by absolute path; each robot hangs from a body '<prefix>mount' placed
at its base transform; the UR5e tool primitives are geoms of ur_<tool link>; every obstacle is a static body + geom
obs_<id> with the inflated geometry.
CellChecker: limits (MoveIt bounds), robot-obstacle contact (floor vs the fixed base links allowed), self-collision of
non-adjacent links of the same arm, ANY contact between the two arms, tool vs non-touch links. Robot geoms carry a
contact margin of MARGIN (contact reported below that distance) as a safety buffer for the exact-mesh re-check.
Edges: N = ceil(sum_j R_j |dq_j| / eps) subdivisions, R_j bounding the motion of every point moved by joint j."""
import copy
import math
import os
import time
import xml.etree.ElementTree as ET

import numpy as np
import mujoco

UR_J = ['shoulder_pan_joint', 'shoulder_lift_joint', 'elbow_joint', 'wrist_1_joint', 'wrist_2_joint', 'wrist_3_joint']
FR_J = [f'fr3_joint{i}' for i in range(1, 8)]
JOINTS = ['ur_' + j for j in UR_J] + FR_J
MARGIN = 0.008      # contact margin of robot geoms: covers the <= eps (1 cm) motion between checked states
FMT = lambda a: ' '.join(repr(float(x)) for x in np.ravel(a))
REF_ATTRS = ('mesh', 'joint', 'body1', 'body2', 'site', 'material', 'class', 'childclass', 'body', 'geom1', 'geom2',
             'tendon', 'jointparent', 'objname', 'target')


def _robot_tree(xml_path, prefix):
    """(worldbody children, mesh assets, actuators) of a published MJCF with names prefixed; no planes/excludes."""
    root = ET.parse(xml_path).getroot()
    base = os.path.dirname(os.path.abspath(xml_path))
    comp = root.find('compiler')
    mdir = os.path.join(base, comp.get('meshdir', '.')) if comp is not None else base
    meshes = []
    for a in root.iter('asset'):
        for msh in a.findall('mesh'):
            msh = copy.deepcopy(msh)
            f = msh.get('file')
            msh.set('file', f if os.path.isabs(f) else os.path.join(mdir, f))
            meshes.append(msh)
    wb = root.find('worldbody')
    bodies = [copy.deepcopy(b) for b in wb if b.tag == 'body']
    acts = [copy.deepcopy(a) for a in (root.find('actuator') or [])]
    def ren(el):
        for e in el.iter():
            if e.get('name'):
                e.set('name', prefix + e.get('name'))
            for k in REF_ATTRS:
                if e.get(k) and k not in ('class', 'childclass', 'material'):
                    e.set(k, prefix + e.get(k))
            for k in ('class', 'childclass', 'material'):
                if e.get(k):
                    del e.attrib[k]
            if e.tag == 'geom':
                e.set('contype', '1'); e.set('conaffinity', '1')
    for x in meshes + bodies + acts:
        ren(x)
    for b in bodies:      # drop plane geoms (a floor of the input model)
        for parent in b.iter():
            for g in list(parent):
                if g.tag == 'geom' and g.get('type') == 'plane':
                    parent.remove(g)
    return bodies, meshes, acts


def build_cell_xml(cell, ur_xml, fr3_xml):
    m = float(cell['collision']['obstacle_margin'])
    root = ET.Element('mujoco', model=f"cell_{cell['scene_id']}")
    ET.SubElement(root, 'compiler', angle='radian', autolimits='true', inertiafromgeom='false', balanceinertia='false',
                  boundmass='0', boundinertia='0')
    ET.SubElement(root, 'option', timestep='0.001', integrator='implicitfast', gravity='0 0 -9.81')
    asset = ET.SubElement(root, 'asset')
    wb = ET.SubElement(root, 'worldbody')
    act = ET.SubElement(root, 'actuator')
    for rid, path, prefix in (('ur5e', ur_xml, 'ur_'), ('fr3', fr3_xml, '')):
        bodies, meshes, acts = _robot_tree(path, prefix)
        for x in meshes:
            asset.append(x)
        bt = cell['robots'][rid]['base_transform']
        mount = ET.SubElement(wb, 'body', name=f'{rid}_mount', pos=FMT(bt['position']),
                              quat=FMT(np.asarray(bt['quat_wxyz']) / np.linalg.norm(bt['quat_wxyz'])))
        for b in bodies:
            mount.append(b)
        for a in acts:
            act.append(a)
    tool = cell['tools'].get('ur5e', {})
    if tool.get('type') == 'attached_primitives':
        tb = [b for b in wb.iter('body') if b.get('name') == 'ur_' + tool['link']][0]
        for sh in tool['shapes']:
            if sh['type'] == 'box':
                t, size = 'box', np.asarray(sh['size']) / 2
            else:
                t, size = 'cylinder', [sh['radius'], sh['length'] / 2]
            ET.SubElement(tb, 'geom', name=f"tool_{sh['id']}", type=t, size=FMT(size), pos=FMT(sh['pose']['position']),
                          quat=FMT(np.asarray(sh['pose']['quat_wxyz']) / np.linalg.norm(sh['pose']['quat_wxyz'])),
                          contype='1', conaffinity='1', rgba='0.9 0.6 0.1 1')
    for o in cell['obstacles']:
        q = np.asarray(o['pose']['quat_wxyz'], float); q /= np.linalg.norm(q)
        b = ET.SubElement(wb, 'body', name=f"obs_{o['id']}", pos=FMT(o['pose']['position']), quat=FMT(q))
        if o['type'] == 'box':
            ET.SubElement(b, 'geom', name=f"obs_{o['id']}", type='box', size=FMT((np.asarray(o['size']) + 2 * m) / 2),
                          rgba='0.3 0.5 0.9 0.5')
        else:
            ET.SubElement(b, 'geom', name=f"obs_{o['id']}", type='cylinder',
                          size=FMT([o['radius'] + m, o['length'] / 2 + m]), rgba='0.3 0.5 0.9 0.5')
    ET.indent(root)
    return ET.tostring(root, encoding='unicode')


class CellChecker:
    def __init__(self, cell, ur_xml, fr3_xml, lower, upper, eps=0.005, touch=('wrist_3_link', 'flange', 'tool0')):
        self.cell = cell
        self.xml = build_cell_xml(cell, ur_xml, fr3_xml)
        m = self.m = mujoco.MjModel.from_xml_string(self.xml)
        m.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_FILTERPARENT)
        m.geom_margin[:] = 0.0
        self.d = mujoco.MjData(m)
        self.eps = eps
        self.lower, self.upper = np.asarray(lower, float), np.asarray(upper, float)
        jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in JOINTS]
        assert min(jid) >= 0, 'cell model lacks arm joints'
        self.qadr = np.array([m.jnt_qposadr[j] for j in jid])
        self.n = len(jid)
        gname = lambda g: mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) or ''
        bname = lambda b: mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or ''
        def robot_of(b):
            while b > 0:
                n = bname(b)
                if n in ('ur5e_mount', 'fr3_mount'):
                    return n[:-6]
                b = m.body_parentid[b]
            return None
        def geo_root(b):     # collapse bodies without collision geoms into their parent
            while b > 0 and not any(m.geom_bodyid[g] == b and m.geom_contype[g] for g in range(m.ngeom)):
                b = m.body_parentid[b]
            return b
        def fixed(b):
            while b > 0:
                if m.body_jntnum[b]:
                    return False
                b = m.body_parentid[b]
            return True
        self.kind = []
        for g in range(m.ngeom):
            n = gname(g); b = int(m.geom_bodyid[g])
            if n.startswith('obs_'):
                self.kind.append(('obs', n[4:], None))
            elif n.startswith('tool_'):
                self.kind.append(('tool', 'ur5e', b))
            else:
                self.kind.append(('link', robot_of(b), b))
        touch_b = {mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, 'ur_' + l) for l in touch}
        gb = [k[2] for k in self.kind]
        G = m.ngeom
        self.exempt = np.zeros((G, G), dtype=bool)
        for i in range(G):
            for k in range(G):
                a, b = self.kind[i], self.kind[k]
                if a[0] == 'obs' and b[0] == 'obs':
                    ex = True
                elif a[0] == 'obs' or b[0] == 'obs':
                    o, r = (a, b) if a[0] == 'obs' else (b, a)
                    ex = o[1] == 'floor' and r[0] == 'link' and fixed(r[2])
                elif a[0] == 'tool' or b[0] == 'tool':
                    other = b if a[0] == 'tool' else a
                    ex = other[0] == 'tool' or other[2] in touch_b or (other[1] == 'ur5e' and geo_root(other[2]) == geo_root(a[2] if a[0] == 'tool' else b[2]))
                elif a[1] != b[1]:
                    ex = False                                   # different arms: always checked
                else:
                    ra, rb = geo_root(a[2]), geo_root(b[2])
                    ex = ra == rb or geo_root(m.body_parentid[ra]) == rb or geo_root(m.body_parentid[rb]) == ra
                    ex = ex or (fixed(a[2]) and fixed(b[2]))
                self.exempt[i, k] = ex
        # fingers of the hand touch each other at the fixed opening
        lf, rf = (mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, n) for n in ('fr3_leftfinger', 'fr3_rightfinger'))
        for i in range(G):
            for k in range(G):
                if {gb[i], gb[k]} == {lf, rf}:
                    self.exempt[i, k] = True
        for g in range(G):
            if self.kind[g][0] != 'obs':
                m.geom_margin[g] = MARGIN
        static_geoms = [geom for geom in range(G)
                        if m.body_weldid[m.geom_bodyid[geom]] == 0
                        and (m.geom_contype[geom] or m.geom_conaffinity[geom])]
        mujoco.mj_kinematics(m, self.d)
        self.static_collisions = []
        for position, first in enumerate(static_geoms):
            for second in static_geoms[position + 1:]:
                if self.exempt[first, second]:
                    continue
                margin = max(m.geom_margin[first], m.geom_margin[second])
                distance = mujoco.mj_geomDistance(m, self.d, first, second, max(0.1, margin), None)
                if distance < margin:
                    first_kind, second_kind = self.kind[first], self.kind[second]
                    category = 'obstacle' if 'obs' in (first_kind[0], second_kind[0]) else 'inter_arm'
                    first_name = first_kind[1] if first_kind[0] == 'obs' else bname(first_kind[2])
                    second_name = second_kind[1] if second_kind[0] == 'obs' else bname(second_kind[2])
                    self.static_collisions.append((category, first_name, second_name, float(distance)))
        self.state_queries = 0
        self.reach = self._reach(jid)

    def _reach(self, jid):
        m = self.m; d = mujoco.MjData(m); mujoco.mj_kinematics(m, d)
        R = np.zeros(len(jid))
        anchors = {j: d.xanchor[j].copy() for j in jid}
        body_joint = {int(m.jnt_bodyid[j]): j for j in jid}
        for g in range(m.ngeom):
            if self.kind[g][0] == 'obs':
                continue
            p = d.geom_xpos[g]; rb = float(m.geom_rbound[g])
            if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
                mid = m.geom_dataid[g]; a = m.mesh_vertadr[mid]
                V = m.mesh_vert[a:a + m.mesh_vertnum[mid]] @ d.geom_xmat[g].reshape(3, 3).T + p
            else:
                V = None
            b, chain = int(m.geom_bodyid[g]), []
            while b > 0:
                if b in body_joint:
                    chain.append(body_joint[b])
                b = m.body_parentid[b]
            chain = chain[::-1]
            for i, j in enumerate(chain):
                L = sum(np.linalg.norm(anchors[chain[k + 1]] - anchors[chain[k]]) for k in range(i, len(chain) - 1))
                last = anchors[chain[-1]]
                L += float(np.max(np.linalg.norm(V - last, axis=1))) if V is not None else np.linalg.norm(p - last) + rb
                k = jid.index(j)
                R[k] = max(R[k], L + MARGIN)
        return R

    def in_limits(self, q):
        q = np.asarray(q, float)
        return q.shape == (self.n,) and bool(np.all(np.isfinite(q)) and np.all(q >= self.lower - 1e-12) and np.all(q <= self.upper + 1e-12))

    def _contacts(self, q):
        m, d = self.m, self.d
        d.qpos[:] = 0; d.qpos[self.qadr] = q
        fr = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in ('fr3_finger_joint1', 'fr3_finger_joint2')]
        mujoco.mj_kinematics(m, d); mujoco.mj_collision(m, d)
        return d.contact[:d.ncon]

    def collisions(self, q):
        out = list(self.static_collisions)
        for c in self._contacts(q):
            if c.dist < c.includemargin and not self.exempt[c.geom1, c.geom2]:
                a, b = self.kind[c.geom1], self.kind[c.geom2]
                nm = lambda k, g: k[1] if k[0] == 'obs' else (mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_BODY, k[2]) or '')
                typ = 'obstacle' if 'obs' in (a[0], b[0]) else ('inter_arm' if a[1] != b[1] else 'self')
                out.append((typ, nm(a, c.geom1), nm(b, c.geom2), float(c.dist)))
        return out

    def is_state_valid(self, q):
        self.state_queries += 1
        if not self.in_limits(q) or self.static_collisions:
            return False
        d = self.d
        cs = self._contacts(q)
        n = len(cs)
        if n == 0:
            return True
        g = d.contact.geom[:n]
        return not bool(np.any((d.contact.dist[:n] < d.contact.includemargin[:n]) & ~self.exempt[g[:, 0], g[:, 1]]))

    def substeps(self, a, b):
        return max(1, int(math.ceil(float(self.reach @ np.abs(np.asarray(b) - np.asarray(a))) / self.eps)))

    def is_edge_valid(self, a, b):
        a, b = np.asarray(a, float), np.asarray(b, float)
        if not (self.is_state_valid(a) and self.is_state_valid(b)):
            return False
        N = self.substeps(a, b)
        return all(self.is_state_valid(a + (b - a) * (i / N)) for i in range(1, N))


def rrt_connect(chk, start, goal, lo, hi, seed=0, step=0.3, max_time=60.0, max_iter=200000, dims=None):
    """Bidirectional RRT-Connect in the 13-DoF space with the shared metric (L2), then greedy shortcutting.
    dims: indices of the joints that move (the others stay at their start values, which must equal the goal values);
    None = all 13."""
    rng = np.random.default_rng(seed)
    t0 = time.time()
    s, g = np.asarray(start, float), np.asarray(goal, float)
    if not chk.is_state_valid(s) or not chk.is_state_valid(g):
        return None, 'invalid start or goal', 0
    if chk.is_edge_valid(s, g):
        return [s, g], 'direct', 0
    if dims is not None:
        dims = np.asarray(dims, int)
        fixed = np.ones(len(s), bool); fixed[dims] = False
        if np.any(np.abs(s[fixed] - g[fixed]) > 1e-12):
            return None, 'fixed joints differ between start and goal', 0

    def sample():
        if dims is None:
            return rng.uniform(lo, hi)
        x = s.copy(); x[dims] = rng.uniform(lo[dims], hi[dims])
        return x
    A = ([s], [-1]); B = ([g], [-1])

    def extend(T, x):
        V = np.array(T[0]); i = int(np.argmin(np.sum((V - x) ** 2, 1))); near = V[i]
        dlt = x - near; dist = float(np.linalg.norm(dlt))
        new = x if dist <= step else near + dlt * (step / dist)
        if chk.is_edge_valid(near, new):
            T[0].append(new); T[1].append(i)
            return len(T[0]) - 1, float(np.linalg.norm(x - new)) < 1e-9
        return None, False

    def path(T, i):
        P = []
        while i >= 0:
            P.append(T[0][i]); i = T[1][i]
        return P

    it = 0
    while time.time() - t0 < max_time and it < max_iter:
        it += 1
        x = sample()
        i, _ = extend(A, x)
        if i is not None:
            target = A[0][i]
            while time.time() - t0 < max_time:
                k, reached = extend(B, target)
                if k is None:
                    break
                if reached:
                    pa, pb = path(A, i), path(B, k)
                    P = (pa[::-1] + pb) if A[0][0] is s else (pb[::-1] + pa)
                    if not np.allclose(P[0], s):
                        P = P[::-1]
                    return shortcut(chk, P, rng, deadline=t0 + max_time), 'success', it
        A, B = B, A
    return None, 'budget exhausted', it


def shortcut(chk, P, rng, attempts=150, deadline=None):
    P = [np.asarray(p, float) for p in P]
    for _ in range(attempts):
        if len(P) < 3 or (deadline is not None and time.time() > deadline):
            break
        i, j = sorted(rng.choice(len(P), 2, replace=False))
        if j - i > 1 and chk.is_edge_valid(P[i], P[j]):
            P = P[:i + 1] + P[j:]
    return P


def path_cost(P):
    return float(sum(np.linalg.norm(np.asarray(b) - np.asarray(a)) for a, b in zip(P[:-1], P[1:])))


def smooth(chk, P, rng, deadline, attempts=400):
    """Partial shortcuts: connect two random interior points of two random segments when the connection is valid
    (strictly shortens the path). Stops at the deadline."""
    P = [np.asarray(p, float) for p in P]
    for _ in range(attempts):
        if time.time() > deadline or len(P) < 3:
            break
        i, j = sorted(rng.choice(len(P) - 1, 2, replace=False))
        if i == j:
            continue
        a = P[i] + (P[i + 1] - P[i]) * rng.uniform(0, 1)
        b = P[j] + (P[j + 1] - P[j]) * rng.uniform(0, 1)
        old = path_cost(P[i:j + 2])
        new = np.linalg.norm(a - P[i]) + np.linalg.norm(b - a) + np.linalg.norm(P[j + 1] - b)
        if new < old - 1e-6 and chk.is_edge_valid(a, b):
            P = P[:i + 1] + [a, b] + P[j + 1:]
    return P


UR_DIMS, FR_DIMS = np.arange(0, 6), np.arange(6, 13)


def plan_sequential(chk, s, g, lo, hi, seed, step, max_time, order):
    """One arm at a time: the first arm moves to its goal with the other arm fixed at its start, then the second arm
    moves with the first fixed at its goal. Each leg is a lower-dimensional RRT-Connect. Returns (path or None, iters)."""
    t0 = time.time()
    first, second = (UR_DIMS, FR_DIMS) if order == 'ur_first' else (FR_DIMS, UR_DIMS)
    mid = s.copy(); mid[first] = g[first]
    if not chk.is_state_valid(mid):
        return None, 0
    P1, w1, i1 = rrt_connect(chk, s, mid, lo, hi, seed=seed, step=step, max_time=0.35 * max_time, dims=first)
    if P1 is None:
        return None, i1
    P2, w2, i2 = rrt_connect(chk, mid, g, lo, hi, seed=seed + 1, step=step, max_time=max(0.5, t0 + max_time - time.time()), dims=second)
    if P2 is None:
        return None, i1 + i2
    return P1[:-1] + P2, i1 + i2


def plan_best(chk, start, goal, lo, hi, seed=0, step=0.3, max_time=60.0, stats=None):
    """Strategy ladder inside the budget: direct edge; one arm at a time (both orders, lower-dimensional searches);
    full 13-D RRT-Connect restarts with the remaining time. Every solution is smoothed in 13-D (partial shortcuts
    move both arms together); the cheapest is returned. Returns (path or None, reason, iterations); if `stats` is a
    dict it receives first_solution_s (time to the first solution) and solutions (count)."""
    t0 = time.time()
    deadline = t0 + max_time
    rng = np.random.default_rng(seed)
    s, g = np.asarray(start, float), np.asarray(goal, float)
    if stats is None:
        stats = {}
    stats.update(first_solution_s=None, solutions=0)
    if not chk.is_state_valid(s) or not chk.is_state_valid(g):
        return None, 'invalid start or goal', 0
    if chk.is_edge_valid(s, g):
        stats.update(first_solution_s=time.time() - t0, solutions=1)
        return [s, g], 'direct', 0
    best, why, its = None, 'budget exhausted', 0

    def consider(P, w):
        nonlocal best, why
        if P is None:
            return
        if stats['first_solution_s'] is None:
            stats['first_solution_s'] = time.time() - t0
        stats['solutions'] += 1
        P = smooth(chk, P, rng, min(deadline, time.time() + 0.1 * max_time))
        if best is None or path_cost(P) < path_cost(best):
            best, why = P, w
    # order heuristic: the arm whose own leg is a straight shot (with the other arm at its start) moves first
    orders = ['ur_first', 'fr_first']
    for order in ('fr_first', 'ur_first'):
        first = UR_DIMS if order == 'ur_first' else FR_DIMS
        mid = s.copy(); mid[first] = g[first]
        if chk.is_state_valid(mid) and chk.is_edge_valid(s, mid):
            orders = [order] + [o for o in orders if o != order]
    for k, order in enumerate(orders):
        if time.time() > deadline - 0.25 * max_time:
            break
        share = 0.45 if best is None else 0.25
        P, it = plan_sequential(chk, s, g, lo, hi, seed * 1000 + k, step, min(share * max_time, deadline - time.time() - 0.15 * max_time), order)
        its += it
        consider(P, f'sequential {order}')
    k = 10
    while time.time() < deadline - (0.15 * max_time if best is not None else 1.0):
        remaining = deadline - time.time()
        slot = max(0.5, remaining - 0.12 * max_time if best is None else min(remaining - 0.15 * max_time, 0.4 * max_time))
        if k % 3 != 2:      # restarts alternate: sequential (both orders) and the full 13-D search
            order = 'ur_first' if k % 3 == 0 else 'fr_first'
            P, it = plan_sequential(chk, s, g, lo, hi, seed * 1000 + k, step, min(slot, 0.3 * max_time), order)
            w = f'sequential {order}'
        else:
            P, w, it = rrt_connect(chk, s, g, lo, hi, seed=seed * 1000 + k, step=step, max_time=slot)
        its += it
        k += 1
        consider(P, w)
        if P is None and time.time() >= deadline - 1.0:
            break
    return best, why, its
