#!/usr/bin/env python3
"""Live probe of the submission's shared cell (bin/bringup_cell running). System python3 + /opt/ros/humble only.
    cell_probe.py --expected stage4.json --cell-index i --cell-file <cell.json> --out result.json --wait 240
Checks (ids): model, fk, scene, validity (raw answers for scoring by the caller), execute."""
import argparse
import json
import math
import time
import xml.etree.ElementTree as ET

from common import CandidateFailure
from model_bounds import limit_errors, live_limits
from ros_probe import urdf_joints
from ros_services import ProbeDeadline, ReadOnlyServices
from scene_geometry import cell_scene_errors

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import Constraints, JointConstraint, MoveItErrorCodes, PlanningSceneComponents, RobotState
from moveit_msgs.srv import GetPlanningScene, GetPositionFK, GetStateValidity
from rcl_interfaces.srv import GetParameters
from sensor_msgs.msg import JointState

UR_TIP, FR_TIP = 'ur_tool0', 'fr3_hand_tcp'


def rot_angle(Ra, Rb):
    E = [[sum(Ra[k][i] * Rb[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    v = [E[2][1] - E[1][2], E[0][2] - E[2][0], E[1][0] - E[0][1]]
    return math.atan2(math.sqrt(sum(x * x for x in v)), E[0][0] + E[1][1] + E[2][2] - 1)


def quat_R(x, y, z, w):
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


class Probe(Node):
    def __init__(self):
        super().__init__('ale_cell_probe')
        self.deadline = ProbeDeadline('cell')
        self.read_services = ReadOnlyServices(self, rclpy.spin_until_future_complete, self.deadline)
        self.js = None
        self.create_subscription(JointState, '/joint_states', lambda m: setattr(self, 'js', m), 10)

    def call(self, t, name, req, timeout=20.0):
        return self.read_services.call(t, name, req, timeout, response_timeout=3 * timeout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--expected', required=True)
    ap.add_argument('--cell-index', type=int, required=True)
    ap.add_argument('--cell-file', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--wait', type=float, default=240)
    a = ap.parse_args()
    E = json.load(open(a.expected))
    X = E['cells'][a.cell_index]
    cell = json.load(open(a.cell_file))
    J = E['joint_names']
    rclpy.init()
    n = Probe()
    res = {'checks': [], 'info': {}}
    add = lambda cid, ok, det: res['checks'].append({'id': cid, 'pass': float(ok), 'detail': str(det)[:1500]})
    try:
        # ---- wait for move_group and for the cell's obstacles in the planning scene
        t0 = time.monotonic(); ready = False; objs = []
        end = t0 + n.deadline.remaining(a.wait)
        comp = PlanningSceneComponents.WORLD_OBJECT_GEOMETRY | PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        want = {o['id'] for o in cell['obstacles']}
        while time.monotonic() < end:
            try:
                sc = n.call(GetPlanningScene, '/get_planning_scene',
                            GetPlanningScene.Request(components=PlanningSceneComponents(components=comp)), 10).scene
                objs = sc.world.collision_objects
                if want <= {o.id for o in objs}:
                    ready = True
                    break
            except CandidateFailure:
                pass
            time.sleep(n.deadline.remaining(2))
        res['info']['ready_after_s'] = round(time.monotonic() - t0, 1)
        if not ready:
            raise CandidateFailure(f'cell not ready within {a.wait} s (objects present: {sorted(o.id for o in objs)})')
        # ---- model: groups, joints, frame, tips
        p = n.call(GetParameters, '/move_group/get_parameters',
                   GetParameters.Request(names=['robot_description', 'robot_description_semantic']), 30).values
        urdf, srdf = ET.fromstring(p[0].string_value), ET.fromstring(p[1].string_value)
        links = {l.get('name') for l in urdf.findall('link')}
        joints = {j.get('name'): j for j in urdf.findall('joint')}
        groups = {g.get('name'): g for g in srdf.findall('group')}
        errs = []
        child = {j.find('child').get('link') for j in urdf.findall('joint')}
        roots = [l for l in links if l not in child]
        if roots != ['world']:
            errs.append(f'root links {roots} (expected world)')
        for jn in J:
            if jn not in joints or joints[jn].get('type') not in ('revolute', 'continuous'):
                errs.append(f'joint {jn} missing / not revolute')
        for g in ('ur_manipulator', 'fr3_arm', 'both_arms'):
            if g not in groups:
                errs.append(f'group {g} missing')
        for tip in (UR_TIP, FR_TIP):
            if tip not in links:
                errs.append(f'link {tip} missing')
        _, parsed_joints = urdf_joints(p[0].string_value)
        for robot, prefix in (('ur5e', 'ur_'), ('fr3', '')):
            names = E['official_limits'][robot]['arm_joints']
            robot_joints = {name: parsed_joints.get(prefix + name, {}) for name in names}
            actual, limit_failures = live_limits(robot_joints, E['official_limits'][robot]['limits'],
                                                 E['hard_limits'][robot], robot == 'ur5e')
            errs.extend(limit_failures)
            if robot in E['model_limits']:
                errs.extend(limit_errors(actual, E['model_limits'][robot]))
        add('model', not errs, '; '.join(errs[:6]) or 'world root, ur_-prefixed UR5e, FR3, groups ur_manipulator/fr3_arm/both_arms')
        # ---- FK of both tips in world
        worst, nok = [0.0, 0.0], 0
        requests = []
        for c in X['fk_cases']:
            rq = GetPositionFK.Request(); rq.header.frame_id = 'world'; rq.fk_link_names = [UR_TIP, FR_TIP]
            rq.robot_state.joint_state.name = J; rq.robot_state.joint_state.position = [float(v) for v in c['q']]
            requests.append(rq)
        responses, errors = n.read_services.call_batch(
            GetPositionFK, '/compute_fk', requests, 20, response_timeout=60)
        res['info']['fk_errors'] = errors
        for c, r in zip(X['fk_cases'], responses):
            if r is None:
                continue
            ok = r.error_code.val == 1 and len(r.pose_stamped) == 2
            if ok:
                for ps, key in zip(r.pose_stamped, ('ur_tool0', 'fr3_hand_tcp')):
                    e = c[key]; pp = ps.pose.position; o = ps.pose.orientation
                    dp = math.dist([pp.x, pp.y, pp.z], e['position']); dr = rot_angle(quat_R(o.x, o.y, o.z, o.w), e['R'])
                    worst = [max(worst[0], dp), max(worst[1], dr)]
                    ok &= dp <= 1e-5 and dr <= 1e-5 and ps.header.frame_id.lstrip('/') == 'world'
            nok += ok
        add('fk', nok / len(X['fk_cases']), f"{nok}/{len(X['fk_cases'])} configurations: both tips in world; worst {worst[0]:.2e} m {worst[1]:.2e} rad")
        # ---- scene read-back
        bad = cell_scene_errors(cell, sc)
        add('scene', not bad, '; '.join(bad[:6]) or f"{len(want)} obstacles + attached tool verified")
        # ---- validity of the hidden states (answers returned; the caller scores per category)
        requests = []
        for q in X['states']:
            rq = GetStateValidity.Request(); rq.group_name = ''
            rq.robot_state = RobotState(); rq.robot_state.is_diff = True
            rq.robot_state.joint_state.name = J; rq.robot_state.joint_state.position = [float(v) for v in q]
            requests.append(rq)
        responses, errors = n.read_services.call_batch(
            GetStateValidity, '/check_state_validity', requests, 20, response_timeout=60)
        res['info']['state_valid'] = [None if response is None else bool(response.valid) for response in responses]
        res['info']['validity_errors'] = errors
        # ---- simultaneous plan + execute of both arms
        ac = ActionClient(n, MoveGroup, '/move_action')
        tgt = X['execute_target']
        if not ac.wait_for_server(timeout_sec=n.deadline.remaining(30)):
            add('execute', False, 'move_action unavailable')
        else:
            g = MoveGroup.Goal(); g.request.group_name = 'both_arms'; g.request.allowed_planning_time = 30.0
            g.request.num_planning_attempts = 5; g.request.max_velocity_scaling_factor = 0.5
            g.request.max_acceleration_scaling_factor = 0.5; g.request.start_state.is_diff = True
            c = Constraints()
            c.joint_constraints = [JointConstraint(joint_name=j, position=float(v), tolerance_above=1e-4, tolerance_below=1e-4,
                                                   weight=1.0) for j, v in zip(J, tgt)]
            g.request.goal_constraints = [c]; g.planning_options.plan_only = False
            sf = ac.send_goal_async(g); rclpy.spin_until_future_complete(n, sf, timeout_sec=n.deadline.remaining(60))
            gh = sf.result()
            code = None
            if gh is not None and gh.accepted:
                rf = gh.get_result_async(); rclpy.spin_until_future_complete(n, rf, timeout_sec=n.deadline.remaining(180))
                code = rf.result().result.error_code.val if rf.result() else None
            n.js = None; end = time.monotonic() + n.deadline.remaining(3)
            while time.monotonic() < end:
                rclpy.spin_once(n, timeout_sec=max(0.0, min(0.1, end - time.monotonic())))
            err = None
            if n.js is not None:
                mp = dict(zip(n.js.name, n.js.position))
                if all(j in mp for j in J):
                    err = max(abs(mp[j] - v) for j, v in zip(J, tgt))
            ok = code == MoveItErrorCodes.SUCCESS and err is not None and err <= 1e-3
            add('execute', ok, f'MoveGroup both_arms result {code}; final joint state max error {err}')
    except (CandidateFailure, ET.ParseError) as e:
        res['candidate_failure'] = True
        res['error'] = repr(e)
    finally:
        json.dump(res, open(a.out, 'w'), indent=1)
        n.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
