#!/usr/bin/python3
"""Apply a cell file (task scene format: both robots' base transforms, tools, inflated obstacles) to the running cell
move_group and verify it by reading the planning scene back.   cell_scene.py <cell.json>   (exit 0 = verified)
Obstacles: world frame (= planning frame of the cell), inflated by the margin (box + 2m, cylinder radius + m, length + 2m),
quaternions converted wxyz -> xyzw. UR5e tool: AttachedCollisionObject on ur_<tool link> with ur_-prefixed touch links.
ACM: obstacle 'floor' may touch the two fixed base links; everything else between robots and obstacles is checked."""
import json
import math
import sys
import time

import rclpy
from rclpy.node import Node
from geometry_msgs.msg import Pose
from moveit_msgs.msg import (AllowedCollisionEntry, AttachedCollisionObject, CollisionObject, PlanningScene,
                             PlanningSceneComponents)
from moveit_msgs.srv import ApplyPlanningScene, GetPlanningScene
from shape_msgs.msg import SolidPrimitive

BASE_LINKS = ['ur_base_link_inertia', 'fr3_link0']


def pose(p, q):
    P = Pose()
    P.position.x, P.position.y, P.position.z = [float(v) for v in p]
    n = math.sqrt(sum(v * v for v in q))
    w, x, y, z = [v / n for v in q]
    P.orientation.x, P.orientation.y, P.orientation.z, P.orientation.w = x, y, z, w
    return P


def prim(o, m):
    s = SolidPrimitive()
    if o['type'] == 'box':
        s.type = SolidPrimitive.BOX
        s.dimensions = [float(v) + 2 * m for v in o['size']]
    else:
        s.type = SolidPrimitive.CYLINDER
        d = [0.0, 0.0]
        d[SolidPrimitive.CYLINDER_HEIGHT] = float(o['length']) + 2 * m
        d[SolidPrimitive.CYLINDER_RADIUS] = float(o['radius']) + m
        s.dimensions = d
    return s


class C(Node):
    def __init__(self):
        super().__init__('ale_cell_scene')

    def call(self, t, name, req, timeout=60.0):
        cli = self.create_client(t, name)
        t0 = time.time()
        while not cli.wait_for_service(timeout_sec=1.0):
            if time.time() - t0 > timeout:
                raise RuntimeError(f'{name} unavailable')
        f = cli.call_async(req)
        rclpy.spin_until_future_complete(self, f, timeout_sec=timeout)
        if f.result() is None:
            raise RuntimeError(f'{name} did not answer')
        return f.result()


def main():
    cell = json.load(open(sys.argv[1]))
    m = float(cell['collision']['obstacle_margin'])
    rclpy.init()
    n = C()
    comp = PlanningSceneComponents.WORLD_OBJECT_NAMES | PlanningSceneComponents.ALLOWED_COLLISION_MATRIX | \
        PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
    cur = n.call(GetPlanningScene, '/get_planning_scene', GetPlanningScene.Request(components=PlanningSceneComponents(components=comp))).scene
    ps = PlanningScene(); ps.is_diff = True; ps.robot_state.is_diff = True
    ids = {o['id'] for o in cell['obstacles']}
    for co in cur.world.collision_objects:
        if co.id not in ids:
            r = CollisionObject(); r.id = co.id; r.header.frame_id = 'world'; r.operation = CollisionObject.REMOVE
            ps.world.collision_objects.append(r)
    for o in cell['obstacles']:
        co = CollisionObject(); co.id = o['id']; co.header.frame_id = 'world'; co.operation = CollisionObject.ADD
        co.pose = pose(o['pose']['position'], o['pose']['quat_wxyz'])
        co.primitives = [prim(o, m)]; co.primitive_poses = [pose([0, 0, 0], [1, 0, 0, 0])]
        ps.world.collision_objects.append(co)
    for a in cur.robot_state.attached_collision_objects:
        d = AttachedCollisionObject(); d.link_name = a.link_name; d.object.id = a.object.id
        d.object.operation = CollisionObject.REMOVE
        ps.robot_state.attached_collision_objects.append(d)
    tool = cell['tools'].get('ur5e', {})
    if tool.get('type') == 'attached_primitives':
        a = AttachedCollisionObject(); a.link_name = 'ur_' + tool['link']
        a.touch_links = ['ur_' + l for l in tool['touch_links']]
        a.object.id = 'ur_tool'; a.object.header.frame_id = a.link_name; a.object.operation = CollisionObject.ADD
        a.object.pose = pose([0, 0, 0], [1, 0, 0, 0])
        for sh in tool['shapes']:
            a.object.primitives.append(prim(sh, 0.0))
            a.object.primitive_poses.append(pose(sh['pose']['position'], sh['pose']['quat_wxyz']))
        ps.robot_state.attached_collision_objects.append(a)
    # ACM: keep the robot's own entries (SRDF), add obstacles: only floor vs the fixed bases is allowed
    acm = cur.allowed_collision_matrix
    names = list(acm.entry_names)
    vals = [list(e.enabled) for e in acm.entry_values]
    for oid in sorted(ids):
        if oid in names:
            continue
        for row in vals:
            row.append(False)
        names.append(oid)
        vals.append([False] * len(names))
    idx = {k: i for i, k in enumerate(names)}
    for oid in ids:
        for l in names:
            allowed = oid == 'floor' and l in BASE_LINKS or (l in ids)
            vals[idx[oid]][idx[l]] = allowed
            vals[idx[l]][idx[oid]] = allowed
    ps.allowed_collision_matrix.entry_names = names
    ps.allowed_collision_matrix.entry_values = [AllowedCollisionEntry(enabled=r) for r in vals]
    ok = n.call(ApplyPlanningScene, '/apply_planning_scene', ApplyPlanningScene.Request(scene=ps)).success
    # read back
    comp = PlanningSceneComponents.WORLD_OBJECT_GEOMETRY | PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
    back = n.call(GetPlanningScene, '/get_planning_scene', GetPlanningScene.Request(components=PlanningSceneComponents(components=comp))).scene
    got = {c.id: c for c in back.world.collision_objects}
    bad = sorted(ids - set(got)) + sorted(set(got) - ids)
    for o in cell['obstacles']:
        c = got.get(o['id'])
        if c is None:
            continue
        p = c.pose.position
        if max(abs(p.x - o['pose']['position'][0]), abs(p.y - o['pose']['position'][1]), abs(p.z - o['pose']['position'][2])) > 1e-9:
            bad.append(f"{o['id']} pose")
        if [round(v, 12) for v in c.primitives[0].dimensions] != [round(v, 12) for v in prim(o, m).dimensions]:
            bad.append(f"{o['id']} dims")
    att = [a.object.id for a in back.robot_state.attached_collision_objects]
    if tool.get('type') == 'attached_primitives' and 'ur_tool' not in att:
        bad.append('tool not attached')
    print(json.dumps({'apply': bool(ok), 'objects': sorted(got), 'attached': att, 'problems': bad}))
    n.destroy_node(); rclpy.shutdown()
    sys.exit(0 if ok and not bad else 1)


if __name__ == '__main__':
    main()
