#!/usr/bin/env python3
"""Plan AND execute a joint-space goal through the MoveGroup action (fake hardware), then compare /joint_states with
the goal.   execute_test.py --group G --joints j1,j2,... --target v1,v2,... --out result.json"""
import argparse
import json
import time

import rclpy
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import Constraints, JointConstraint, MotionPlanRequest, MoveItErrorCodes, PlanningOptions, RobotState
from rclpy.action import ActionClient
from rclpy.node import Node
from sensor_msgs.msg import JointState

ap = argparse.ArgumentParser()
ap.add_argument('--group', required=True)
ap.add_argument('--joints', required=True)
ap.add_argument('--target', required=True)
ap.add_argument('--out', required=True)
a = ap.parse_args()
joints, target = a.joints.split(','), [float(x) for x in a.target.split(',')]
rclpy.init()
node = Node('stage1_execute_test')
js = {}
node.create_subscription(JointState, '/joint_states', lambda m: js.update(dict(zip(m.name, m.position))), 20)
ac = ActionClient(node, MoveGroup, '/move_action')
res = {'group': a.group, 'joints': joints, 'target': target}
try:
    assert ac.wait_for_server(timeout_sec=30), '/move_action not available'
    t0 = time.time()
    while time.time() - t0 < 10 and not all(j in js for j in joints):
        rclpy.spin_once(node, timeout_sec=0.1)
    res['start'] = [js.get(j) for j in joints]
    req = MotionPlanRequest(group_name=a.group, num_planning_attempts=5, allowed_planning_time=10.0,
                            max_velocity_scaling_factor=0.5, max_acceleration_scaling_factor=0.5,
                            start_state=RobotState(is_diff=True))
    req.goal_constraints = [Constraints(joint_constraints=[JointConstraint(joint_name=j, position=v, tolerance_above=1e-4,
                                        tolerance_below=1e-4, weight=1.0) for j, v in zip(joints, target)])]
    goal = MoveGroup.Goal(request=req, planning_options=PlanningOptions(plan_only=False))
    f = ac.send_goal_async(goal)
    rclpy.spin_until_future_complete(node, f, timeout_sec=30)
    gh = f.result()
    assert gh is not None and gh.accepted, 'goal rejected'
    rf = gh.get_result_async()
    rclpy.spin_until_future_complete(node, rf, timeout_sec=120)
    res['error_code'] = rf.result().result.error_code.val
    t0 = time.time()
    while time.time() - t0 < 2:
        rclpy.spin_once(node, timeout_sec=0.05)
    res['final'] = [js.get(j) for j in joints]
    res['max_error_rad'] = max(abs(x - y) for x, y in zip(res['final'], target))
    res['state_must_follow'] = True
    res['pass'] = res['error_code'] == MoveItErrorCodes.SUCCESS and res['max_error_rad'] <= 1e-3
except Exception as e:  # noqa: BLE001
    res['error'], res['pass'] = repr(e), False
json.dump(res, open(a.out, 'w'), indent=1)
print(json.dumps(res))
node.destroy_node()
rclpy.shutdown()
raise SystemExit(0 if res['pass'] else 1)
