#!/usr/bin/env python3
"""Stage 1 check: confirm a running move_group has loaded a robot model, planning group,
joint limits and end-effector frame, by querying the live node (not package files).

Usage: verify_moveit.py --robot ur5e --group ur_manipulator --ee tool0 --dof 6 --out result.json
Exit status 0 only if every check passes.
"""
import argparse
import json
import sys
import time
import xml.etree.ElementTree as ET

import rclpy
from rclpy.node import Node
from rcl_interfaces.srv import GetParameters, ListParameters
from sensor_msgs.msg import JointState
from moveit_msgs.srv import GetPositionFK, GetMotionPlan, QueryPlannerInterfaces
from moveit_msgs.msg import Constraints, JointConstraint, MotionPlanRequest, RobotState, MoveItErrorCodes


def call(node, client, req, timeout=30.0):
    if not client.wait_for_service(timeout_sec=timeout):
        raise RuntimeError(f'service {client.srv_name} not available after {timeout}s')
    fut = client.call_async(req)
    rclpy.spin_until_future_complete(node, fut, timeout_sec=timeout)
    if not fut.done() or fut.result() is None:
        raise RuntimeError(f'service {client.srv_name} did not answer within {timeout}s')
    return fut.result()


def plan_motion(node, request):
    client = node.create_client(GetMotionPlan, '/plan_kinematic_path')
    attempts = []
    retryable = {MoveItErrorCodes.PLANNING_FAILED, MoveItErrorCodes.INVALID_MOTION_PLAN,
                 MoveItErrorCodes.TIMED_OUT}
    for attempt in range(3):
        response = call(node, client, GetMotionPlan.Request(motion_plan_request=request), timeout=60.0)
        result = response.motion_plan_response
        attempts.append({'attempt': attempt + 1, 'error_code': result.error_code.val,
                         'planning_time_s': result.planning_time,
                         'n_points': len(result.trajectory.joint_trajectory.points)})
        if result.error_code.val not in retryable:
            break
    return response, attempts


def bound_goal(active, positions, joint, position):
    return Constraints(joint_constraints=[
        JointConstraint(joint_name=joint_name,
                        position=position if joint_name == joint else positions[joint_name],
                        tolerance_above=0.001, tolerance_below=0.001, weight=1.0)
        for joint_name in active
    ])


def get_params(node, target, names, timeout=30.0):
    cli = node.create_client(GetParameters, f'{target}/get_parameters')
    res = call(node, cli, GetParameters.Request(names=names), timeout)
    out = {}
    for n, v in zip(names, res.values):
        # ParameterType: 1 bool, 2 int, 3 double, 4 string
        out[n] = {1: v.bool_value, 2: v.integer_value, 3: v.double_value, 4: v.string_value}.get(v.type)
    return out


def list_params(node, target, prefix, timeout=30.0):
    cli = node.create_client(ListParameters, f'{target}/list_parameters')
    res = call(node, cli, ListParameters.Request(prefixes=[prefix], depth=0), timeout)
    return list(res.result.names)


def urdf_joints(urdf_xml):
    root = ET.fromstring(urdf_xml)
    joints = {}
    for j in root.findall('joint'):
        lim = j.find('limit')
        sc = j.find('safety_controller')
        mimic = j.find('mimic')
        joints[j.get('name')] = {
            'type': j.get('type'),
            'parent': j.find('parent').get('link'),
            'child': j.find('child').get('link'),
            'mimic': mimic.get('joint') if mimic is not None else None,
            'limit': None if lim is None else {k: float(lim.get(k)) for k in ('lower', 'upper', 'velocity', 'effort') if lim.get(k) is not None},
            'safety_controller': None if sc is None else {k: float(sc.get(k)) for k in ('soft_lower_limit', 'soft_upper_limit') if sc.get(k) is not None},
        }
    links = [l.get('name') for l in root.findall('link')]
    return root.get('name'), links, joints


def mesh_uris(urdf_xml):
    root = ET.fromstring(urdf_xml)
    return sorted({m.get('filename') for m in root.iter('mesh')})


def group_joints(srdf_root, group_name, joints):
    """Resolve an SRDF group to URDF joint names (chain / joints / links / subgroups)."""
    g = next((g for g in srdf_root.findall('group') if g.get('name') == group_name), None)
    if g is None:
        return None, None
    names, tip = [], None
    child_to_joint = {v['child']: k for k, v in joints.items()}
    for el in g:
        if el.tag == 'chain':
            base, tip = el.get('base_link'), el.get('tip_link')
            chain, link = [], tip
            while link != base and link in child_to_joint:
                jn = child_to_joint[link]
                chain.append(jn)
                link = joints[jn]['parent']
            names += list(reversed(chain))
        elif el.tag == 'joint':
            names.append(el.get('name'))
        elif el.tag == 'link':
            jn = child_to_joint.get(el.get('name'))
            if jn:
                names.append(jn)
        elif el.tag == 'group':
            sub, sub_tip = group_joints(srdf_root, el.get('name'), joints)
            names += sub or []
            tip = tip or sub_tip
    if tip is None and names:
        tip = joints[names[-1]]['child'] if names[-1] in joints else None
    return names, tip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--robot', required=True)
    ap.add_argument('--group', required=True)
    ap.add_argument('--ee', required=True, help='expected end-effector frame')
    ap.add_argument('--dof', type=int, required=True)
    ap.add_argument('--move-group', default='/move_group')
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    rclpy.init()
    node = Node(f'stage1_verify_{args.robot}')
    checks, info = [], {'robot': args.robot, 'group': args.group}

    def check(name, ok, detail=''):
        checks.append({'check': name, 'pass': bool(ok), 'detail': detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    try:
        p = get_params(node, args.move_group, ['robot_description', 'robot_description_semantic'])
        urdf, srdf = p['robot_description'] or '', p['robot_description_semantic'] or ''
        check('move_group has robot_description (URDF)', len(urdf) > 0, f'{len(urdf)} chars')
        check('move_group has robot_description_semantic (SRDF)', len(srdf) > 0, f'{len(srdf)} chars')
        import os
        odir = os.path.dirname(os.path.abspath(args.out))
        open(os.path.join(odir, 'live_robot_description.urdf'), 'w').write(urdf)
        open(os.path.join(odir, 'live_robot_description_semantic.srdf'), 'w').write(srdf)
        robot_name, links, joints = urdf_joints(urdf)
        srdf_root = ET.fromstring(srdf)
        info['urdf_robot_name'] = robot_name
        info['srdf_robot_name'] = srdf_root.get('name')
        info['srdf_groups'] = [g.get('name') for g in srdf_root.findall('group')]
        info['srdf_end_effectors'] = [dict(e.attrib) for e in srdf_root.findall('end_effector')]
        info['mesh_uris'] = mesh_uris(urdf)
        check(f'SRDF defines planning group {args.group}', args.group in info['srdf_groups'], f"groups={info['srdf_groups']}")

        gj, tip = group_joints(srdf_root, args.group, joints)
        gj = gj or []
        active = [j for j in gj if joints.get(j, {}).get('type') not in (None, 'fixed') and not joints[j]['mimic']]
        info['group_joints_from_srdf'] = active
        info['group_tip_link'] = tip
        ee_srdf = [e['parent_link'] for e in info['srdf_end_effectors'] if e.get('parent_group') == args.group or e.get('group') == args.group]
        info['ee_frame'] = args.ee
        info['ee_frame_source'] = 'SRDF end_effector parent_link' if args.ee in ee_srdf else 'SRDF chain tip_link' if tip == args.ee else 'not found in SRDF'
        check(f'end-effector frame {args.ee} is the group tip or an SRDF end_effector', args.ee in ee_srdf or tip == args.ee,
              f'tip_link={tip} srdf_end_effectors={ee_srdf}')
        check(f'end-effector frame {args.ee} exists in URDF', args.ee in links)

        # joint limits: URDF + MoveIt joint_limits (robot_description_planning.*) loaded on move_group
        lim_names = list_params(node, args.move_group, 'robot_description_planning.joint_limits')
        lim_vals = get_params(node, args.move_group, lim_names) if lim_names else {}
        limits = {}
        for j in active:
            u = joints[j]['limit'] or {}
            m = {k.split('.')[-1]: v for k, v in lim_vals.items() if k.startswith(f'robot_description_planning.joint_limits.{j}.')}
            # MoveIt uses <safety_controller> soft limits when present, clipped to the hard <limit> (robot_model.cpp)
            sc = joints[j]['safety_controller'] or {}
            lo, hi = u.get('lower'), u.get('upper')
            if 'soft_lower_limit' in sc and lo is not None:
                lo = max(lo, sc['soft_lower_limit'])
            if 'soft_upper_limit' in sc and hi is not None:
                hi = min(hi, sc['soft_upper_limit'])
            limits[j] = {'type': joints[j]['type'], 'urdf': u, 'urdf_safety_controller': sc,
                         'moveit_position_bounds': [lo, hi], 'moveit_joint_limits': m}
        info['joint_limits'] = limits
        has_pos = all(joints[j]['type'] == 'continuous' or ('lower' in limits[j]['urdf'] and 'upper' in limits[j]['urdf']) for j in active)
        has_vel = all('velocity' in limits[j]['urdf'] or 'max_velocity' in limits[j]['moveit_joint_limits'] for j in active)
        n_set = sum(v is not None for v in lim_vals.values())
        check('every arm joint has position and velocity limits in move_group robot_description (URDF <limit>)', has_pos and has_vel and len(active) > 0,
              f'{len(lim_names)} robot_description_planning.joint_limits parameters declared, {n_set} with a value')

        # kinematics solver (UR: robot_description_kinematics.<group>.*, FR3 moveit.launch.py: <group>.*)
        kin = get_params(node, args.move_group, [f'robot_description_kinematics.{args.group}.kinematics_solver', f'{args.group}.kinematics_solver'])
        info['kinematics_solver'] = next((v for v in kin.values() if v), None)
        info['kinematics_solver_param'] = next((k for k, v in kin.items() if v), None)
        check(f'kinematics solver configured for {args.group}', bool(info['kinematics_solver']), f"{info['kinematics_solver_param']}={info['kinematics_solver']}")

        # current state
        js = {}
        def cb(msg):
            js.update(dict(zip(msg.name, msg.position)))
        node.create_subscription(JointState, '/joint_states', cb, 10)
        t0 = time.time()
        while time.time() - t0 < 20 and not all(j in js for j in active):
            rclpy.spin_once(node, timeout_sec=0.2)
        check('/joint_states publishes every arm joint', all(j in js for j in active), f'{len(js)} joints seen')

        # FK on the end-effector frame through MoveIt
        fk_cli = node.create_client(GetPositionFK, '/compute_fk')
        req = GetPositionFK.Request()
        req.header.frame_id = ''
        req.fk_link_names = [args.ee]
        req.robot_state = RobotState(is_diff=True)
        fk = call(node, fk_cli, req)
        ok = fk.error_code.val == MoveItErrorCodes.SUCCESS and len(fk.pose_stamped) == 1
        if ok:
            ps = fk.pose_stamped[0]
            info['ee_pose_at_start'] = {'frame': ps.header.frame_id, 'xyz': [ps.pose.position.x, ps.pose.position.y, ps.pose.position.z],
                                        'quat_xyzw': [ps.pose.orientation.x, ps.pose.orientation.y, ps.pose.orientation.z, ps.pose.orientation.w]}
        check(f'MoveIt /compute_fk resolves {args.ee}', ok, f'error_code={fk.error_code.val} {info.get("ee_pose_at_start", "")}')

        # planner interface
        qp = call(node, node.create_client(QueryPlannerInterfaces, '/query_planner_interface'), QueryPlannerInterfaces.Request())
        info['planner_interfaces'] = [{'name': p.name, 'pipeline': p.pipeline_id, 'n_planners': len(p.planner_ids)} for p in qp.planner_interfaces]
        check('move_group reports a planning pipeline', len(qp.planner_interfaces) > 0, str(info['planner_interfaces']))

        # a real joint-space plan for the group (no execution)
        goal = Constraints()
        for j in active:
            cur = js.get(j, 0.0)
            lo, hi = limits[j]['moveit_position_bounds']
            tgt = cur + 0.2
            if hi is not None and tgt > hi - 0.05:
                tgt = cur - 0.2
            if lo is not None and tgt < lo + 0.05:
                tgt = cur
            goal.joint_constraints.append(JointConstraint(joint_name=j, position=tgt, tolerance_above=0.01, tolerance_below=0.01, weight=1.0))
        mpr = MotionPlanRequest(group_name=args.group, num_planning_attempts=3, allowed_planning_time=10.0,
                                max_velocity_scaling_factor=0.1, max_acceleration_scaling_factor=0.1,
                                start_state=RobotState(is_diff=True), goal_constraints=[goal])
        plan, attempts = plan_motion(node, mpr)
        mr = plan.motion_plan_response
        traj_joints = list(mr.trajectory.joint_trajectory.joint_names)
        info['plan'] = {'error_code': mr.error_code.val, 'planner_id': getattr(mr, 'planner_id', None),  # not in Humble's moveit_msgs
                        'planning_time_s': mr.planning_time,
                        'n_points': len(mr.trajectory.joint_trajectory.points), 'joint_names': traj_joints,
                        'attempts': attempts}
        check(f'MoveIt plans a joint-space goal for {args.group}', mr.error_code.val == MoveItErrorCodes.SUCCESS,
              f"error_code={mr.error_code.val} points={info['plan']['n_points']} time={mr.planning_time:.3f}s")
        # joint bounds as MoveIt itself applies them. MoveIt's JointConstraint::configure clamps a joint goal that lies
        # outside the variable bounds to the bound (warning "Assuming maximum bounds instead"), so an out-of-bounds goal
        # still plans; the evidence is that the planned trajectory ends AT the bound MoveIt uses and never exceeds it.
        # Prefer a joint whose URDF soft limit is tighter than its hard limit, so the goal is still inside the hard limit
        # (this distinguishes MoveIt's soft-limit bounds from the URDF hard limits).
        def plan_single(joint, position):
            goal = bound_goal(active, js, joint, position)
            request = MotionPlanRequest(group_name=args.group, num_planning_attempts=3, allowed_planning_time=10.0,
                                        max_velocity_scaling_factor=0.1, max_acceleration_scaling_factor=0.1,
                                        start_state=RobotState(is_diff=True), goal_constraints=[goal])
            response, attempts = plan_motion(node, request)
            trajectory = response.motion_plan_response.trajectory.joint_trajectory
            index = list(trajectory.joint_names).index(joint) if joint in trajectory.joint_names else None
            positions = [point.positions[index] for point in trajectory.points] if index is not None else []
            return (response.motion_plan_response.error_code.val, positions[-1] if positions else None,
                    max(positions) if positions else None, attempts)
        bounded = [j for j in active if None not in limits[j]['moveit_position_bounds']]
        soft = [j for j in bounded if limits[j]['moveit_position_bounds'][1] < limits[j]['urdf'].get('upper', float('inf')) - 1e-6]
        bj = (soft or bounded or [None])[0]
        if bj:
            lo, hi = limits[bj]['moveit_position_bounds']
            outside, inside = hi + 0.05, hi - 0.1
            ec_o, end_o, max_o, attempts_o = plan_single(bj, outside)
            ec_i, end_i, max_i, attempts_i = plan_single(bj, inside)
            info['bound_test'] = {'joint': bj, 'moveit_upper_bound': hi, 'urdf_hard_upper': limits[bj]['urdf'].get('upper'),
                                  'goal_outside': outside, 'error_code_outside': ec_o, 'final_position_outside': end_o, 'max_position_outside': max_o,
                                  'goal_inside': inside, 'error_code_inside': ec_i, 'final_position_inside': end_i,
                                  'attempts_outside': attempts_o, 'attempts_inside': attempts_i,
                                  'outside_goal_within_hard_limit': outside < limits[bj]['urdf'].get('upper', float('inf'))}
            ok = (ec_o == MoveItErrorCodes.SUCCESS and end_o is not None and abs(end_o - hi) < 2e-3 and max_o <= hi + 1e-6
                  and ec_i == MoveItErrorCodes.SUCCESS and end_i is not None and abs(end_i - inside) < 2e-3)
            check(f'MoveIt applies the {bj} upper bound {hi:.4f}: goal {outside:.4f} is clamped to it, goal {inside:.4f} is reached',
                  ok, f"outside: code={ec_o} end={end_o} max={max_o}; inside: code={ec_i} end={end_i}; hard URDF upper={limits[bj]['urdf'].get('upper')}")
        info['arm_joints'] = traj_joints or active
        check(f'planning group has {args.dof} arm joints (grippers excluded)', len(info['arm_joints']) == args.dof and traj_joints == active,
              f"moveit_order={traj_joints} srdf_order={active}")
    except Exception as e:  # report instead of crashing so the log shows what failed
        check('verification ran without exceptions', False, repr(e))
    finally:
        info['checks'] = checks
        info['all_pass'] = all(c['pass'] for c in checks) and len(checks) > 0
        with open(args.out, 'w') as f:
            json.dump(info, f, indent=2)
        node.destroy_node()
        rclpy.shutdown()
    print(f"RESULT {'PASS' if info['all_pass'] else 'FAIL'} ({sum(c['pass'] for c in checks)}/{len(checks)} checks) -> {args.out}")
    sys.exit(0 if info['all_pass'] else 1)


if __name__ == '__main__':
    main()
