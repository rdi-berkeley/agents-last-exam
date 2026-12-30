#!/usr/bin/env python3
"""Probe a running move_group (the submission's OUT/bin/bringup_moveit) from a CLEAN ROS environment
(system python3, only /opt/ros/humble sourced).

  ros_probe.py stage1 --robot ur5e --expected stage1.json --out result.json [--wait 240]
      robot model / planning group / arm joints / MoveIt joint limits from the live URDF+SRDF parameters,
      /compute_fk at hidden configurations, /joint_states, plan-and-execute to a hidden joint target
  ros_probe.py scene --robot ur5e --expected stage3_moveit.json --scene-index 0 --out result.json
      /get_planning_scene read-back of the obstacles and the attached tool after OUT/bin/moveit_apply_scene,
      then /check_state_validity (full robot, current attached objects) on hidden labeled states
Prints nothing essential; everything goes to --out (JSON).
"""
import argparse
import json
import math
import time
import xml.etree.ElementTree as ET

from common import CandidateFailure, execution_follows
from model_bounds import live_limits
from ros_services import ProbeDeadline, ReadOnlyServices
from scene_geometry import attached_geometry_errors, world_geometry_errors

import rclpy
from control_msgs.action import FollowJointTrajectory
from controller_manager_msgs.srv import ListControllers
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import (Constraints, JointConstraint, MotionPlanRequest, MoveItErrorCodes, PlanningOptions,
                             PlanningSceneComponents, RobotState)
from moveit_msgs.srv import GetPlanningScene, GetPositionFK, GetStateValidity
from rcl_interfaces.srv import GetParameters
from rclpy.action import ActionClient
from rclpy.node import Node
from sensor_msgs.msg import JointState


# ---------------------------------------------------------------- math
def quat_xyzw_to_mat(x, y, z, w):
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def pose_T(p):
    R = quat_xyzw_to_mat(p.orientation.x, p.orientation.y, p.orientation.z, p.orientation.w)
    return [R[0] + [p.position.x], R[1] + [p.position.y], R[2] + [p.position.z], [0, 0, 0, 1]]


def matmul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def rot_angle(Ra, Rb):
    c = (sum(Ra[k][i] * Rb[k][i] for i in range(3) for k in range(3)) - 1.0) / 2.0
    # robust small-angle: use the skew part as well
    s = math.sqrt(sum(((sum(Ra[k][i] * Rb[k][j] for k in range(3)) - sum(Ra[k][j] * Rb[k][i] for k in range(3))) / 2) ** 2
                      for i, j in ((0, 1), (0, 2), (1, 2))))
    return math.atan2(s, max(-1.0, min(1.0, c)))


# ---------------------------------------------------------------- ROS helpers
class Probe(Node):
    def __init__(self, name, mode):
        super().__init__(name)
        self.deadline = ProbeDeadline(mode)
        self.read_services = ReadOnlyServices(self, rclpy.spin_until_future_complete, self.deadline)
        self.js = {}
        self.js_stamp = 0.0
        self.create_subscription(JointState, '/joint_states', self._js, 50)

    def _js(self, msg):
        self.js.update(dict(zip(msg.name, msg.position)))
        self.js_stamp = time.time()

    def call(self, srv_type, name, req, timeout=30.0):
        return self.read_services.call(srv_type, name, req, timeout)

    def params(self, target, names, timeout=10.0):
        res = self.call(GetParameters, f'{target}/get_parameters', GetParameters.Request(names=names), timeout)
        return {n: {1: v.bool_value, 2: v.integer_value, 3: v.double_value, 4: v.string_value}.get(v.type)
                for n, v in zip(names, res.values)}

    def spin_for(self, seconds):
        end = time.monotonic() + self.deadline.remaining(seconds)
        while time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=max(0.0, min(0.05, end - time.monotonic())))


def wait_move_group(node, wait_s):
    t0 = time.monotonic()
    end = t0 + node.deadline.remaining(wait_s)
    last = ''
    while time.monotonic() < end:
        try:
            p = node.params('/move_group', ['robot_description', 'robot_description_semantic'], timeout=5.0)
            if p.get('robot_description') and p.get('robot_description_semantic'):
                cli = node.read_services.client(GetPositionFK, '/compute_fk')
                if cli.wait_for_service(timeout_sec=node.deadline.remaining(5.0)):
                    return p['robot_description'], p['robot_description_semantic'], time.monotonic() - t0
        except CandidateFailure as e:
            last = repr(e)
        node.spin_for(1.0)
    raise CandidateFailure(f'move_group not ready after {wait_s}s ({last})')


def wait_arm_controller(node, joints, timeout=90.0):
    """Wait until ros2_control reports an ACTIVE controller that claims command interfaces of every arm joint and its
    FollowJointTrajectory action server is discoverable (launch files often print 'You can start planning now' before
    their controller spawners have finished; DDS discovery is asynchronous)."""
    t0, last = time.monotonic(), ''
    end = t0 + node.deadline.remaining(timeout)
    while time.monotonic() < end:
        try:
            res = node.call(ListControllers, '/controller_manager/list_controllers', ListControllers.Request(), 5.0)
            for c in res.controller:
                claimed = ' '.join(c.claimed_interfaces)
                if c.state == 'active' and all(f'{j}/' in claimed for j in joints):
                    ac = ActionClient(node, FollowJointTrajectory, f'/{c.name}/follow_joint_trajectory')
                    found = ac.wait_for_server(timeout_sec=max(0.0, end - time.monotonic()))
                    node.spin_for(3.0)
                    return True, (f'{c.name} active after {time.monotonic() - t0:.1f}s; action server '
                                  f"{'discovered' if found else 'NOT discovered'}")
            last = str([(c.name, c.state) for c in res.controller])
        except CandidateFailure as e:
            last = repr(e)
        node.spin_for(1.0)
    return False, f'no active controller claims all arm joints after {timeout:.0f}s ({last[:300]})'


def urdf_joints(urdf):
    root = ET.fromstring(urdf)
    joints = {}
    for j in root.findall('joint'):
        lim, sc, mimic = j.find('limit'), j.find('safety_controller'), j.find('mimic')
        joints[j.get('name')] = {
            'type': j.get('type'), 'parent': j.find('parent').get('link'), 'child': j.find('child').get('link'),
            'mimic': mimic is not None,
            'limit': {} if lim is None else {k: float(lim.get(k)) for k in ('lower', 'upper', 'velocity', 'effort') if lim.get(k) is not None},
            'soft': {} if sc is None else {k: float(sc.get(k)) for k in ('soft_lower_limit', 'soft_upper_limit') if sc.get(k) is not None}}
    return [l.get('name') for l in root.findall('link')], joints


def group_joints(srdf_root, name, joints):
    g = next((g for g in srdf_root.findall('group') if g.get('name') == name), None)
    if g is None:
        return None, None
    by_child = {v['child']: k for k, v in joints.items()}
    out, tip = [], None
    for el in g:
        if el.tag == 'chain':
            base, tip = el.get('base_link'), el.get('tip_link')
            chain, link = [], tip
            while link != base and link in by_child:
                jn = by_child[link]
                chain.append(jn)
                link = joints[jn]['parent']
            out += chain[::-1]
        elif el.tag == 'joint':
            out.append(el.get('name'))
        elif el.tag == 'group':
            sub, st = group_joints(srdf_root, el.get('name'), joints)
            out += sub or []
            tip = tip or st
    return [j for j in out if joints.get(j, {}).get('type') not in (None, 'fixed') and not joints[j]['mimic']], tip


def moveit_bounds(J):
    lo, hi = J['limit'].get('lower'), J['limit'].get('upper')
    if 'soft_lower_limit' in J['soft'] and lo is not None:
        lo = max(lo, J['soft']['soft_lower_limit'])
    if 'soft_upper_limit' in J['soft'] and hi is not None:
        hi = min(hi, J['soft']['soft_upper_limit'])
    return lo, hi


def robot_state(names, values, is_diff):
    rs = RobotState(is_diff=is_diff)
    rs.joint_state.name = list(names)
    rs.joint_state.position = [float(v) for v in values]
    return rs


# ---------------------------------------------------------------- stage 1
def stage1(node, E, wait_s, hard_limits, optional_safety=False):
    checks, info = [], {}

    def add(cid, ok, detail, weight):
        checks.append({'id': cid, 'pass': float(ok), 'detail': str(detail)[:1500], 'weight': weight})

    urdf, srdf, t_ready = wait_move_group(node, wait_s)
    info['ready_after_s'] = t_ready
    links, joints = urdf_joints(urdf)
    sroot = ET.fromstring(srdf)
    arm, tip = group_joints(sroot, E['planning_group'], joints)
    ok = arm == E['arm_joints']
    add('model', ok, f"group {E['planning_group']!r}: joints {arm} (expected {E['arm_joints']})", 2)
    actual, errs = live_limits(joints, E['limits'], hard_limits, optional_safety)
    if not errs:
        info['validated_limits'] = actual
    add('limits', not errs, '; '.join(errs[:8]) or
        'Official hard limits and optional safety bounds validated: ' + json.dumps(actual), 1.5)
    ee_ok = E['ee_frame'] in links and (tip == E['ee_frame'] or any(
        e.get('parent_link') == E['ee_frame'] for e in sroot.findall('end_effector')))
    add('ee_frame', ee_ok, f"ee {E['ee_frame']} in URDF={E['ee_frame'] in links}, group tip={tip}", 0.5)

    # forward kinematics through MoveIt at the hidden configurations
    fixed = E.get('fixed_joints', {})
    n_ok, worst = 0, (0.0, 0.0)
    requests = []
    for case in E['fk_cases']:
        # both links in the PLANNING frame (header.frame_id empty): no TF lookup involved; EE relative to base here
        req = GetPositionFK.Request()
        req.header.frame_id = ''
        req.fk_link_names = [E['base_frame'], E['ee_frame']]
        req.robot_state = robot_state(E['arm_joints'] + list(fixed), case['q'] + list(fixed.values()), True)
        requests.append(req)
    responses, errors = node.read_services.call_batch(GetPositionFK, '/compute_fk', requests, 20.0)
    info['fk_errors'] = errors
    for case, res in zip(E['fk_cases'], responses):
        if res is None or res.error_code.val != MoveItErrorCodes.SUCCESS or len(res.pose_stamped) != 2:
            info.setdefault('fk_errors', []).append(f'error_code {None if res is None else res.error_code.val}')
            continue
        Tb, Te = pose_T(res.pose_stamped[0].pose), pose_T(res.pose_stamped[1].pose)
        Rbt = [[Tb[k][i] for k in range(3)] for i in range(3)]              # R_base^T
        dpos = [Te[k][3] - Tb[k][3] for k in range(3)]
        T = [[sum(Rbt[i][k] * Te[k][j] for k in range(3)) for j in range(3)] + [sum(Rbt[i][k] * dpos[k] for k in range(3))]
             for i in range(3)] + [[0, 0, 0, 1]]
        dp = math.dist([T[0][3], T[1][3], T[2][3]], case['position'])
        dr = rot_angle([r[:3] for r in T[:3]], case['R'])
        worst = (max(worst[0], dp), max(worst[1], dr))
        n_ok += dp <= 1e-6 and dr <= 1e-6
    add('fk', n_ok / max(1, len(E['fk_cases'])),
        f"{n_ok}/{len(E['fk_cases'])} configs within 1e-6 m / 1e-6 rad; worst {worst[0]:.2e} m {worst[1]:.2e} rad "
        f"{info.get('fk_errors', [])[:2]}", 3)

    end = time.monotonic() + node.deadline.remaining(15)
    while time.monotonic() < end and not all(j in node.js for j in E['arm_joints']):
        rclpy.spin_once(node, timeout_sec=max(0.0, min(0.1, end - time.monotonic())))
    js_ok = all(j in node.js for j in E['arm_joints'])
    add('joint_states', js_ok, f'/joint_states has {sum(j in node.js for j in E["arm_joints"])}/{len(E["arm_joints"])} arm joints', 0.5)

    # plan and EXECUTE (fake hardware + trajectory controllers)
    tgt = E['execute_target']
    ex_ok, detail = False, ''
    ctl_ok, ctl_detail = wait_arm_controller(node, E['arm_joints'])
    info['arm_controller'] = ctl_detail
    try:
        if not ctl_ok:
            raise CandidateFailure(ctl_detail)
        ac = ActionClient(node, MoveGroup, '/move_action')
        if not ac.wait_for_server(timeout_sec=node.deadline.remaining(30)):
            raise CandidateFailure('/move_action not available')
        goal = MoveGroup.Goal()
        mpr = MotionPlanRequest(group_name=E['planning_group'], num_planning_attempts=5, allowed_planning_time=15.0,
                                max_velocity_scaling_factor=0.5, max_acceleration_scaling_factor=0.5,
                                start_state=RobotState(is_diff=True))
        mpr.goal_constraints = [Constraints(joint_constraints=[
            JointConstraint(joint_name=j, position=float(v), tolerance_above=1e-4, tolerance_below=1e-4, weight=1.0)
            for j, v in zip(E['arm_joints'], tgt)])]
        goal.request = mpr
        goal.planning_options = PlanningOptions(plan_only=False, replan=False)
        attempts = []
        for attempt in range(3):            # CONTROL_FAILED right after start-up can be a transient discovery delay
            fut = ac.send_goal_async(goal)
            rclpy.spin_until_future_complete(node, fut, timeout_sec=node.deadline.remaining(30))
            gh = fut.result()
            if gh is None or not gh.accepted:
                raise CandidateFailure('MoveGroup goal rejected')
            rf = gh.get_result_async()
            rclpy.spin_until_future_complete(node, rf, timeout_sec=node.deadline.remaining(150))
            if not rf.done():
                raise CandidateFailure('MoveGroup result timeout (150 s)')
            code = rf.result().result.error_code.val
            attempts.append(code)
            if code != MoveItErrorCodes.CONTROL_FAILED:
                break
            node.spin_for(5.0)
        info['execute_attempts'] = attempts
        node.spin_for(2.0)
        q = [node.js.get(j) for j in E['arm_joints']]
        ex_ok, err = execution_follows(code, MoveItErrorCodes.SUCCESS, q, tgt)
        detail = f'MoveGroup error_code={code} (attempts {attempts}); final /joint_states max |q - target| = {err:.2e} rad'
    except CandidateFailure as e:
        detail = f'execution failed: {e!r}'
    add('execute', ex_ok, detail, 3)
    return checks, info


# ---------------------------------------------------------------- stage 3 (MoveIt side)


def scene(node, E, idx):
    S = E['scenes'][idx]
    checks, info = [], {}

    def add(cid, ok, detail, weight):
        checks.append({'id': cid, 'pass': float(ok), 'detail': str(detail)[:1500], 'weight': weight})

    comps = (PlanningSceneComponents.SCENE_SETTINGS | PlanningSceneComponents.ROBOT_STATE |
             PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS | PlanningSceneComponents.WORLD_OBJECT_NAMES |
             PlanningSceneComponents.WORLD_OBJECT_GEOMETRY | PlanningSceneComponents.ALLOWED_COLLISION_MATRIX)
    ps = node.call(GetPlanningScene, '/get_planning_scene',
                   GetPlanningScene.Request(components=PlanningSceneComponents(components=comps)), 30).scene
    errs = world_geometry_errors(ps.world.collision_objects, S['expected_objects'], S['planning_frame'])
    add('objects', not errs, '; '.join(errs[:8]) or f"{len(S['expected_objects'])} obstacles match (inflated, planning frame)", 3)

    if S.get('expected_tool'):
        t = S['expected_tool']
        errs = attached_geometry_errors(ps.robot_state.attached_collision_objects, t['link'], [t])
        add('tool', not errs, '; '.join(errs[:8]) or f'tool geometry attached to {t["link"]}', 1)

    # full-robot state validity (group '' = whole robot; is_diff keeps the attached tool and the scene)
    fixed = E.get('fixed_joints', {})
    requests = []
    for q in S['probe_states']:
        req = GetStateValidity.Request(group_name='')
        req.robot_state = robot_state(E['arm_joints'] + list(fixed), list(q) + list(fixed.values()), True)
        requests.append(req)
    responses, errors = node.read_services.call_batch(GetStateValidity, '/check_state_validity', requests, 20)
    info['state_valid'] = [None if response is None else bool(response.valid) for response in responses]
    info['validity_errors'] = errors
    return checks, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['stage1', 'scene', 'ready'])
    ap.add_argument('--robot', required=True)
    ap.add_argument('--expected', required=True)
    ap.add_argument('--hard-limits')
    ap.add_argument('--scene-index', type=int, default=0)
    ap.add_argument('--wait', type=float, default=240)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    E = json.load(open(a.expected))[a.robot]
    rclpy.init()
    node = Probe(f'ale_eval_probe_{a.robot}_{a.mode}', a.mode)
    out = {'robot': a.robot, 'mode': a.mode}
    try:
        if a.mode == 'stage1':
            hard_limits = json.load(open(a.hard_limits))['robots'][a.robot]['hard_limits']
            out['checks'], out['info'] = stage1(node, E, a.wait, hard_limits, a.robot == 'ur5e')
        elif a.mode == 'ready':
            wait_move_group(node, a.wait)
            out['checks'] = [{'id': 'ready', 'pass': 1.0, 'detail': 'fresh move_group ready'}]
        else:
            out['checks'], out['info'] = scene(node, E, a.scene_index)
    except (CandidateFailure, ET.ParseError) as e:
        out['candidate_failure'] = True
        out['error'] = repr(e)
    finally:
        json.dump(out, open(a.out, 'w'), indent=1)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
