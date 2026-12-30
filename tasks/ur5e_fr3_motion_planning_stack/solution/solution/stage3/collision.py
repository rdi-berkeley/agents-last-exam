"""Shared collision-checking interface and its MuJoCo backend.

Interface (the MoveIt backend in ros/moveit_checker.py has the same methods):
    is_state_valid(q) -> bool          joint bounds + robot-obstacle + disallowed self-collision (incl. tool/gripper)
    is_edge_valid(a, b) -> bool        every state of the documented subdivision (cspace.JointSpace.edge_states)
    check_state(q) -> StateReport      the same with reasons (contacts with body names and depth, bound violations)
    counters: state_queries, edge_queries, edge_states_checked

The backend owns a private MjData: queries never touch an active simulation state (Stage 2 runner / adapter data).
Moving contacts use MuJoCo's configured collision filters. Fixed robot geometry is also tested explicitly against
every non-floor obstacle using signed geometry distance, since static/static pairs are absent from generated contacts.
Only floor/fixed-base contact is exempt. Obstacles are already inflated by the scene margin; dist <= 0 is a collision.
"""
import json
import os
import sys
from dataclasses import dataclass, field

import mujoco
import numpy as np

from .cspace import JointSpace
from .mujoco_scene import STAGE2, STAGE3, build_scene
from .spec import SceneSpec

sys.path.insert(0, STAGE2)
from rmp_sim.model_adapter import RobotModelAdapter  # noqa: E402


def subtree_sweep_radii(m, joint_ids):
    """R_j: upper bound (any configuration) on the distance from joint j's anchor to any collision geom distal to j.
    Chain rule: |p - anchor_j| <= |jnt_pos| + sum of |body_pos| down the tree + |geom_pos| + geom_rbound."""
    children = {b: [] for b in range(m.nbody)}
    for b in range(1, m.nbody):
        children[m.body_parentid[b]].append(b)
    R = []
    for j in joint_ids:
        b0 = m.jnt_bodyid[j]
        best = 0.0
        stack = [(b0, float(np.linalg.norm(m.jnt_pos[j])))]
        while stack:
            b, d = stack.pop()
            for g in range(m.ngeom):
                if m.geom_bodyid[g] == b and (m.geom_contype[g] or m.geom_conaffinity[g]):
                    best = max(best, d + float(np.linalg.norm(m.geom_pos[g])) + float(m.geom_rbound[g]))
            for c in children[b]:
                stack.append((c, d + float(np.linalg.norm(m.body_pos[c]))))
        R.append(best)
    return np.array(R)


@dataclass
class StateReport:
    valid: bool
    bound_violations: list = field(default_factory=list)
    contacts: list = field(default_factory=list)       # [(body1, body2, dist, category)]

    @property
    def categories(self):
        return sorted({c[3] for c in self.contacts})


class MujocoCollisionChecker:
    def __init__(self, scene_path, model_id, eps=0.02, scene_model=None):
        self.spec = SceneSpec(scene_path)
        self.model_id = model_id
        self.adapter = RobotModelAdapter(model_id)            # Stage 2 adapter: joint order, MoveIt bounds, topology
        xml, meta = build_scene(scene_path, model_id) if scene_model is None else scene_model
        self.xml, self.meta = xml, meta
        self.model = mujoco.MjModel.from_xml_path(xml)
        self.data = mujoco.MjData(self.model)                 # private state for hypothetical queries
        m = self.model
        self.jids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in self.adapter.joint_names]
        self.qpos_idx = np.array([m.jnt_qposadr[j] for j in self.jids])
        if m.nq != len(self.jids):
            raise ValueError('scene model has joints outside the planning group')
        self.body_name = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or 'world' for b in range(m.nbody)]
        self.obstacle_bodies = set(meta['obstacle_bodies'])
        self.tool_bodies = set(meta['tool_bodies'])
        self.gripper_links = set(self.spec.tool(model_id).get('gripper_links', []))
        obstacle_geoms = [geom for geom in range(m.ngeom)
                          if self.body_name[m.geom_bodyid[geom]] in self.obstacle_bodies
                          and self.body_name[m.geom_bodyid[geom]] != 'obs_floor']
        base_geoms = [geom for geom in range(m.ngeom)
                      if m.body_weldid[m.geom_bodyid[geom]] == 0
                      and self.body_name[m.geom_bodyid[geom]] not in self.obstacle_bodies
                      and (m.geom_contype[geom] or m.geom_conaffinity[geom])]
        self.static_pairs = [(base, obstacle) for base in base_geoms for obstacle in obstacle_geoms]
        mujoco.mj_kinematics(m, self.data)
        self.static_contacts = []
        for base, obstacle in self.static_pairs:
            distance = mujoco.mj_geomDistance(m, self.data, base, obstacle, 0.1, None)
            if distance <= 0:
                base_body, obstacle_body = m.geom_bodyid[base], m.geom_bodyid[obstacle]
                self.static_contacts.append((self.body_name[base_body], self.body_name[obstacle_body],
                                             float(distance), self._category(base_body, obstacle_body)))
        self.eps = float(eps)
        self.space = JointSpace(self.planning_model())
        self.reset_counters()

    # ---------- planning model shared with the ROS side ----------
    def planning_model(self):
        ad = self.adapter
        import xml.etree.ElementTree as ET
        js = {j.get('name'): j for j in ET.parse(os.path.join(STAGE2, ad.cfg['description']['urdf'])).getroot().findall('joint')}
        return {'model_id': self.model_id, 'joint_names': ad.joint_names,
                'joint_types': [js[j].get('type') for j in ad.joint_names],
                'lower': ad.moveit_bounds[:, 0].tolist(), 'upper': ad.moveit_bounds[:, 1].tolist(),
                'bounds_source': 'MoveIt bounds (URDF safety_controller soft limits clipped to hard limits), Stage 2 adapter',
                'sweep_radius': subtree_sweep_radii(self.model, self.jids).tolist(),
                'fixed_joints': self.spec.fixed_joints(self.model_id),
                'scene_id': self.spec.scene_id, 'scene_sha256': self.spec.sha256}

    def reset_counters(self):
        self.state_queries = 0
        self.edge_queries = 0
        self.edge_states_checked = 0

    def counters(self):
        return {'state_queries': self.state_queries, 'edge_queries': self.edge_queries,
                'edge_states_checked': self.edge_states_checked}

    # ---------- state queries ----------
    def _category(self, b1, b2):
        n1, n2 = self.body_name[b1], self.body_name[b2]
        if n1 in self.obstacle_bodies or n2 in self.obstacle_bodies:
            other = n2 if n1 in self.obstacle_bodies else n1
            if other in self.tool_bodies or other in self.gripper_links:
                return 'tool-obstacle'
            return 'robot-obstacle'
        if n1 in self.tool_bodies or n2 in self.tool_bodies or n1 in self.gripper_links or n2 in self.gripper_links:
            return 'tool-self'
        return 'self'

    def check_state(self, q, full=True):
        self.state_queries += 1
        q = np.asarray(q, dtype=float)
        viol = self.space.bound_violations(q)
        if viol and not full:
            return StateReport(False, viol, [])
        m, d = self.model, self.data
        d.qpos[self.qpos_idx] = q
        mujoco.mj_kinematics(m, d)
        mujoco.mj_collision(m, d)
        contacts = list(self.static_contacts)
        for i in range(d.ncon):
            c = d.contact[i]
            if c.dist > 0:
                continue
            b1, b2 = m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]
            contacts.append((self.body_name[b1], self.body_name[b2], float(c.dist), self._category(b1, b2)))
            if not full:
                break
        return StateReport(not viol and not contacts, viol, contacts)

    def is_state_valid(self, q):
        return self.check_state(q, full=False).valid

    # ---------- edge queries ----------
    def is_edge_valid(self, a, b, eps=None, check_endpoints=True):
        """True iff every state of the subdivision rule (cspace docstring) is valid. Checks from both ends inward
        (a collision near either end is found early); counts every state checked."""
        self.edge_queries += 1
        states, N = self.space.edge_states(a, b, self.eps if eps is None else eps, include_endpoints=True)
        idx = list(range(len(states))) if check_endpoints else list(range(1, len(states) - 1))
        order = []
        lo, hi = 0, len(idx) - 1
        while lo <= hi:                      # interleave from the ends: a, b, a+1, b-1, ...
            order.append(idx[lo])
            if hi != lo:
                order.append(idx[hi])
            lo, hi = lo + 1, hi - 1
        for k in order:
            self.edge_states_checked += 1
            if not self.check_state(states[k], full=False).valid:
                return False
        return True

    def first_invalid_on_edge(self, a, b, eps):
        """Diagnostics: (s, report) of the first invalid state along a -> b, or None."""
        states, N = self.space.edge_states(a, b, eps)
        for k, q in enumerate(states):
            r = self.check_state(q)
            if not r.valid:
                return k / N, r
        return None

    def min_obstacle_distance(self, q, cutoff=0.5):
        """Signed distance [m] between the robot (incl. tool) and the TRUE (un-inflated) obstacles: distance to the
        inflated geometry + margin (exact for faces; conservative at inflated box corners). Uses mj_geomDistance."""
        m, d = self.model, self.data
        d.qpos[self.qpos_idx] = np.asarray(q, dtype=float)
        mujoco.mj_kinematics(m, d)
        best = cutoff
        if not hasattr(self, '_dist_pairs'):
            obs_g = [g for g in range(m.ngeom) if self.body_name[m.geom_bodyid[g]] in self.obstacle_bodies]
            rob_g = [g for g in range(m.ngeom) if m.body_weldid[m.geom_bodyid[g]] != 0]   # moving robot geoms (+tool)
            self._dist_pairs = [(go, gr) for go in obs_g for gr in rob_g] + self.static_pairs
        ft = np.zeros(6)
        for go, gr in self._dist_pairs:
            if True:
                dist = mujoco.mj_geomDistance(m, d, go, gr, cutoff, ft)
                best = min(best, dist)
        return best + self.spec.margin


def export_planning_model(scene_path, model_id, out=None):
    ck = MujocoCollisionChecker(scene_path, model_id)
    pm = ck.planning_model()
    out = out or os.path.join(STAGE3, 'generated', ck.spec.scene_id, f'{model_id}_planning_model.json')
    json.dump(pm, open(out, 'w'), indent=1)
    return out, pm
