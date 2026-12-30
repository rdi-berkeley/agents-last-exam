#!/usr/bin/env python3
"""moveit_apply.py <model_id> <scene.json>: load a task scene file into the RUNNING move_group (system python3 + ROS)
through ros/moveit_backend.py (obstacles inflated in the planning frame, tool attached with touch links, ACM
allowed pairs / revoked exemptions from config/acm.json), read the planning scene back and verify it numerically.
Exit status 0 only if the read-back matches."""
import json
import os
import sys
import tempfile

S3 = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, S3)
sys.path.insert(0, os.path.join(S3, 'ros'))
import rclpy  # noqa: E402
from moveit_backend import MoveItClient, MoveItSceneLoader  # noqa: E402
from rmp_plan.scene_convert import convert_file, load_acm  # noqa: E402
from rmp_plan.spec import SceneSpec  # noqa: E402

model_id, scene_json = sys.argv[1], sys.argv[2]
tmp = tempfile.mkdtemp(prefix='moveit_apply_')
y = convert_file(scene_json, os.path.join(tmp, 'scene.yaml'), load_acm(os.path.join(S3, 'config', 'acm.json')))
rclpy.init()
cl = MoveItClient()
spec = SceneSpec(y)
ld = MoveItSceneLoader(cl, model_id)
ld.apply(spec)
res = ld.verify(spec)
print(json.dumps({'scene_id': spec.scene_id, 'model_id': model_id, 'pass': res['pass']}))
cl.destroy_node()
rclpy.shutdown()
sys.exit(0 if res['pass'] else 1)
