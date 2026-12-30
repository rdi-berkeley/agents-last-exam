"""Evaluator reference collision checker: EXACT collision meshes (python-fcl BVH of the official URDF collision meshes),
exact primitives for obstacles and the tool, MuJoCo only for kinematics (a reference MJCF built from the official
URDF, verified against MoveIt FK). Independent of every submission artifact.

  RefChecker(ref_dir, robot_spec, scene, obstacle_offset)
    obstacle_offset: added to every obstacle's half-extent / radius (scene margin -> the submission's inflated scene;
                     0 -> true geometry; negative -> shrunk, used to label robust collisions)
  .collisions(q)        -> list of ('limit'|'obstacle'|'self', a, b)
  .valid(q)             -> bool   (joint bounds + obstacles + self-collision of non-exempt pairs)
  .distances(q)         -> {'obstacle': min over robot geoms/tool vs obstacles (floor-base exempt),
                            'self_all': min over ALL non-adjacent body pairs, 'self_checked': min over checked pairs}
  .edge_states(a, b, eps), .path_valid(P, eps)

Self-collision pairs checked: every pair of robot bodies except parent/child pairs, pairs of bodies rigidly attached to
each other, the official SRDF disable_collisions pairs (robot_spec['acm_disabled']), and the tool against its touch
links. Contact between the obstacle `floor` and the fixed base bodies is allowed.
"""
import itertools
import math
import os

import fcl
import mujoco
import numpy as np

from refmath import pose_T


def _tf(R, t):
    return fcl.Transform(np.ascontiguousarray(R, dtype=float), np.ascontiguousarray(t, dtype=float))


class RefChecker:
    def __init__(self, ref_dir, spec, scene, obstacle_offset=0.0):
        self.spec = spec
        mid = spec['model_id']
        self.m = mujoco.MjModel.from_xml_path(os.path.join(ref_dir, mid, f'{mid}.xml'))
        self.d = mujoco.MjData(self.m)
        m = self.m
        self.joint_names = list(spec['arm_joints'])
        self.n = len(self.joint_names)
        jids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in self.joint_names]
        assert min(jids) >= 0, 'reference model lacks an arm joint'
        self.jids = jids
        self.qadr = np.array([m.jnt_qposadr[j] for j in jids])
        self.lower = np.array(spec['lower'], float)
        self.upper = np.array(spec['upper'], float)
        self.T_wr = pose_T(scene['robots'][mid]['base_transform'])
        bname = lambda b: mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or f'body{b}'
        # ---- robot geometry (every non-plane geom with collision enabled)
        self.geoms = []    # (geom id or None, body id, fcl object, rbound, local T for tool geoms)
        for g in range(m.ngeom):
            if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE or m.geom_bodyid[g] == 0:
                continue
            if m.geom_contype[g] == 0 and m.geom_conaffinity[g] == 0:
                continue
            self.geoms.append({'g': g, 'body': int(m.geom_bodyid[g]), 'obj': self._fcl_geom(g), 'rbound': float(m.geom_rbound[g]),
                               'name': mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) or f'geom{g}', 'tool': False})
        # ---- tool primitives attached to a link (UR5e); the FR3 hand is part of the reference model
        tool = scene['tools'].get(mid, {})
        self.tool_touch = set()
        if tool.get('type') == 'attached_primitives':
            tb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, tool['link'])
            assert tb >= 0, f"tool link {tool['link']} not in the reference model"
            self.tool_touch = {mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, l) for l in tool['touch_links']} - {-1}
            for sh in tool['shapes']:
                if sh['type'] == 'box':
                    geo, rb = fcl.Box(*sh['size']), 0.5 * float(np.linalg.norm(sh['size']))
                else:
                    geo, rb = fcl.Cylinder(sh['radius'], sh['length']), math.hypot(sh['radius'], sh['length'] / 2)
                self.geoms.append({'g': None, 'body': tb, 'obj': fcl.CollisionObject(geo, _tf(np.eye(3), np.zeros(3))),
                                   'rbound': rb, 'local': pose_T(sh['pose']), 'name': f"tool:{sh['id']}", 'tool': True})
        # ---- obstacles
        self.obstacles = []
        for o in scene['obstacles']:
            T = pose_T(o['pose'])
            if o['type'] == 'box':
                size = [max(1e-4, s + 2 * obstacle_offset) for s in o['size']]
                geo, rb = fcl.Box(*size), 0.5 * float(np.linalg.norm(size))
            else:
                r, L = max(1e-4, o['radius'] + obstacle_offset), max(1e-4, o['length'] + 2 * obstacle_offset)
                geo, rb = fcl.Cylinder(r, L), math.hypot(r, L / 2)
            self.obstacles.append({'id': o['id'], 'obj': fcl.CollisionObject(geo, _tf(T[:3, :3], T[:3, 3])),
                                   'c': T[:3, 3].copy(), 'rbound': rb})
        # ---- which bodies are rigidly fixed to the world (base) and which body pairs are exempt
        def has_joint_path(b):
            while b > 0:
                if m.body_jntnum[b] > 0:
                    return True
                b = m.body_parentid[b]
            return False
        self.fixed_base = {b for b in range(1, m.nbody) if not has_joint_path(b)}

        def rigid_root(b):     # nearest ancestor-or-self that has a joint (rigid clusters share it)
            while b > 0 and m.body_jntnum[b] == 0:
                b = m.body_parentid[b]
            return b
        names = {bname(b): b for b in range(m.nbody)}
        disabled = {frozenset((names[a], names[b])) for a, b in spec['acm_disabled'] if a in names and b in names}
        bodies = sorted({gg['body'] for gg in self.geoms if not gg['tool']})
        self.pairs_all, self.pairs_checked = [], []
        for b1, b2 in itertools.combinations(bodies, 2):
            if b1 in self.fixed_base and b2 in self.fixed_base:
                continue
            r1, r2 = rigid_root(b1), rigid_root(b2)
            adjacent = (r1 == r2 or m.body_parentid[r1] == r2 or m.body_parentid[r2] == r1
                        or rigid_root(m.body_parentid[r1]) == r2 or rigid_root(m.body_parentid[r2]) == r1)
            if adjacent:
                continue
            self.pairs_all.append((b1, b2))
            if frozenset((b1, b2)) not in disabled:
                self.pairs_checked.append((b1, b2))
        self.body_name = bname
        self.geom_body = {gg['name']: bname(gg['body']) for gg in self.geoms}
        # tool geoms: never checked against their touch links; checked against everything else
        # (tool geoms are handled separately: they must not inherit the SRDF exemptions of the link they hang on)
        self._geom_by_body = {}
        for i, gg in enumerate(self.geoms):
            if not gg['tool']:
                self._geom_by_body.setdefault(gg['body'], []).append(i)
        self._sweep = self._sweep_radii()

    # ------------------------------------------------------------ geometry
    def _fcl_geom(self, g):
        m = self.m
        t = m.geom_type[g]
        s = m.geom_size[g]
        if t == mujoco.mjtGeom.mjGEOM_MESH:
            mid = m.geom_dataid[g]
            va, vn = m.mesh_vertadr[mid], m.mesh_vertnum[mid]
            fa, fn = m.mesh_faceadr[mid], m.mesh_facenum[mid]
            V = np.array(m.mesh_vert[va:va + vn], dtype=float)
            F = np.array(m.mesh_face[fa:fa + fn], dtype=np.int64)
            bvh = fcl.BVHModel()
            bvh.beginModel(len(V), len(F))
            bvh.addSubModel(V, F)
            bvh.endModel()
            geo = bvh
        elif t == mujoco.mjtGeom.mjGEOM_BOX:
            geo = fcl.Box(*(2 * s))
        elif t == mujoco.mjtGeom.mjGEOM_CYLINDER:
            geo = fcl.Cylinder(s[0], 2 * s[1])
        elif t == mujoco.mjtGeom.mjGEOM_CAPSULE:
            geo = fcl.Capsule(s[0], 2 * s[1])
        elif t == mujoco.mjtGeom.mjGEOM_SPHERE:
            geo = fcl.Sphere(s[0])
        else:
            raise ValueError(f'unsupported reference geom type {t}')
        return fcl.CollisionObject(geo, _tf(np.eye(3), np.zeros(3)))

    def _sweep_radii(self):
        """R_j bounds how far any robot collision point moves per radian of joint j (configuration independent)."""
        m, d = self.m, self.d
        d.qpos[:] = 0
        mujoco.mj_kinematics(m, d)
        anchor = {j: d.xanchor[j].copy() for j in self.jids}
        body_joint = {int(m.jnt_bodyid[j]): j for j in self.jids}
        R = np.zeros(self.n)
        for gg in self.geoms:
            p_c = self._geom_world(gg, d)[:3, 3]
            chain, b = [], gg['body']
            while b > 0:
                if b in body_joint:
                    chain.append(body_joint[b])
                b = m.body_parentid[b]
            chain = chain[::-1]    # proximal -> distal
            for i, j in enumerate(chain):
                L = sum(np.linalg.norm(anchor[chain[k + 1]] - anchor[chain[k]]) for k in range(i, len(chain) - 1))
                L += np.linalg.norm(p_c - anchor[chain[-1]]) + gg['rbound']
                k = self.jids.index(j)
                R[k] = max(R[k], L)
        return R

    def _geom_world(self, gg, d):
        if gg['tool']:
            Tb = np.eye(4)
            Tb[:3, :3] = d.xmat[gg['body']].reshape(3, 3)
            Tb[:3, 3] = d.xpos[gg['body']]
            T = Tb @ gg['local']
        else:
            T = np.eye(4)
            T[:3, :3] = d.geom_xmat[gg['g']].reshape(3, 3)
            T[:3, 3] = d.geom_xpos[gg['g']]
        return self.T_wr @ T

    def _pose(self, q):
        d = self.d
        d.qpos[:] = 0
        d.qpos[self.qadr] = q
        mujoco.mj_kinematics(self.m, d)
        for gg in self.geoms:
            T = self._geom_world(gg, d)
            gg['obj'].setTransform(_tf(T[:3, :3], T[:3, 3]))
            gg['c'] = T[:3, 3]

    # ------------------------------------------------------------ queries
    def in_bounds(self, q):
        q = np.asarray(q, float)
        return q.shape == (self.n,) and bool(np.all(np.isfinite(q)) and np.all(q >= self.lower - 1e-9) and np.all(q <= self.upper + 1e-9))

    def _obstacle_exempt(self, gg, ob):
        return ob['id'] == 'floor' and gg['body'] in self.fixed_base

    def _pair_geoms(self, pairs):
        for b1, b2 in pairs:
            for i in self._geom_by_body.get(b1, []):
                for k in self._geom_by_body.get(b2, []):
                    yield self.geoms[i], self.geoms[k]
        # tool geoms against every robot body except its touch links and its own body
        for gt in (g for g in self.geoms if g['tool']):
            for gg in self.geoms:
                if gg['tool'] or gg['body'] in self.tool_touch or gg['body'] == gt['body']:
                    continue
                yield gt, gg

    def collisions(self, q, first_only=False, self_pairs='checked'):
        out = []
        if not self.in_bounds(q):
            out.append(('limit', '', ''))
            if first_only:
                return out
            q = np.clip(np.asarray(q, float), self.lower, self.upper) if np.all(np.isfinite(q)) else np.zeros(self.n)
        self._pose(q)
        req = fcl.CollisionRequest()
        for gg in self.geoms:
            for ob in self.obstacles:
                if self._obstacle_exempt(gg, ob) or np.linalg.norm(gg['c'] - ob['c']) > gg['rbound'] + ob['rbound']:
                    continue
                if fcl.collide(gg['obj'], ob['obj'], req, fcl.CollisionResult()):
                    out.append(('obstacle', gg['name'], ob['id']))
                    if first_only:
                        return out
        pairs = self.pairs_checked if self_pairs == 'checked' else self.pairs_all
        for g1, g2 in self._pair_geoms(pairs):
            if np.linalg.norm(g1['c'] - g2['c']) > g1['rbound'] + g2['rbound']:
                continue
            if fcl.collide(g1['obj'], g2['obj'], req, fcl.CollisionResult()):
                out.append(('self', g1['name'], g2['name']))
                if first_only:
                    return out
        return out

    def valid(self, q):
        return not self.collisions(q, first_only=True)

    def distances(self, q):
        self._pose(q)
        dreq = fcl.DistanceRequest()
        res = {'obstacle': math.inf, 'self_all': math.inf, 'self_checked': math.inf, 'obstacle_pair': None}
        for gg in self.geoms:
            for ob in self.obstacles:
                if self._obstacle_exempt(gg, ob):
                    continue
                if np.linalg.norm(gg['c'] - ob['c']) - gg['rbound'] - ob['rbound'] > res['obstacle']:
                    continue
                dist = fcl.distance(gg['obj'], ob['obj'], dreq, fcl.DistanceResult())
                if dist < res['obstacle']:
                    res['obstacle'], res['obstacle_pair'] = dist, (gg['name'], ob['id'])
        for g1, g2 in ((a, b) for a, b in self._pair_geoms([])):
            dist = fcl.distance(g1['obj'], g2['obj'], dreq, fcl.DistanceResult())
            res['self_all'] = min(res['self_all'], dist)
            res['self_checked'] = min(res['self_checked'], dist)
        checked = set(self.pairs_checked)
        for b1, b2 in self.pairs_all:
            for i in self._geom_by_body.get(b1, []):
                for k in self._geom_by_body.get(b2, []):
                    g1, g2 = self.geoms[i], self.geoms[k]
                    lb = np.linalg.norm(g1['c'] - g2['c']) - g1['rbound'] - g2['rbound']
                    if lb > min(res['self_all'], 0.05):
                        continue
                    dist = fcl.distance(g1['obj'], g2['obj'], dreq, fcl.DistanceResult())
                    res['self_all'] = min(res['self_all'], dist)
                    if (b1, b2) in checked:
                        res['self_checked'] = min(res['self_checked'], dist)
        return res

    def edge_states(self, a, b, eps):
        a, b = np.asarray(a, float), np.asarray(b, float)
        N = max(1, int(math.ceil(float(self._sweep @ np.abs(b - a)) / eps)))
        return [a + (b - a) * (k / N) for k in range(N + 1)]

    def edge_valid(self, a, b, eps):
        return all(self.valid(q) for q in self.edge_states(a, b, eps))

    def path_valid(self, P, eps):
        """(ok, detail) with the first violation."""
        P = [np.asarray(p, float) for p in P]
        for i, (a, b) in enumerate(zip(P[:-1], P[1:])):
            for q in self.edge_states(a, b, eps):
                c = self.collisions(q, first_only=True)
                if c:
                    return False, f'segment {i}: {c[0]} at q={np.round(q, 4).tolist()}'
        return True, f'{len(P) - 1} segments collision-free at {eps} m (exact meshes)'
