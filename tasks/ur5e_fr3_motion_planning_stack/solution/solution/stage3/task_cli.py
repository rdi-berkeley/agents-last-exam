#!/usr/bin/env python3
"""Command-line entry points of Stage 3 (OUT/bin wrappers call these with OUT/.venv/bin/python):

  task_cli.py build_scene  <model_id> <scene.json> <out.xml>
  task_cli.py check_states <model_id> <scene.json> <queries.json> <out.json>
  task_cli.py plan         <request.json> <result.json>

Every command converts the task scene file (ale.scene/1) to the internal spec with rmp_plan/scene_convert.py (adding
config/acm.json), builds the MuJoCo scene with rmp_plan/mujoco_scene.py, and uses rmp_plan/collision.py's
MujocoCollisionChecker (planning eps 0.02 m) and the shared planners (api/planner_api.py -> rmp_plan astar/rrt).
"""
import json
import os
import shutil
import sys
import tempfile

S3 = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
OUT = os.path.abspath(os.path.join(S3, '..'))
sys.path.insert(0, S3)
sys.path.insert(0, os.path.join(OUT, 'api'))
from rmp_plan.scene_convert import convert_file, load_acm  # noqa: E402

PLANNING_EPS = 0.02


def internal_scene(scene_json, tmp):
    return convert_file(scene_json, os.path.join(tmp, 'scene.yaml'), load_acm(os.path.join(S3, 'config', 'acm.json')))


def checker(model_id, scene_json, tmp):
    from rmp_plan.collision import MujocoCollisionChecker
    from rmp_plan.mujoco_scene import build_scene
    y = internal_scene(scene_json, tmp)
    return MujocoCollisionChecker(y, model_id, eps=PLANNING_EPS, scene_model=build_scene(y, model_id, out_dir=tmp))


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    tmp = tempfile.mkdtemp(prefix='s3cli_')
    try:
        if cmd == 'build_scene':
            from rmp_plan.mujoco_scene import build_scene
            model_id, scene_json, out_xml = args
            xml, meta = build_scene(internal_scene(scene_json, tmp), model_id, out_dir=tmp)
            os.makedirs(os.path.dirname(os.path.abspath(out_xml)), exist_ok=True)
            shutil.copy(xml, out_xml)
            json.dump(meta, open(os.path.splitext(out_xml)[0] + '_meta.json', 'w'), indent=1)
        elif cmd == 'check_states':
            model_id, scene_json, qf, of = args
            ck = checker(model_id, scene_json, tmp)
            q = json.load(open(qf))
            res = {'schema': 'ale.stage3.check_results/1',
                   'state_valid': [bool(ck.is_state_valid(s)) for s in q.get('states', [])],
                   'edge_valid': [bool(ck.is_edge_valid(a, b)) for a, b in q.get('edges', [])],
                   'planning_eps_m': PLANNING_EPS, 'backend': 'MuJoCo (convex-hull meshes, inflated primitives)',
                   'subdivision': 'N = ceil(sum_j R_j |dq_j| / eps) steps, R_j = sweep radius bound of joint j'}
            json.dump(res, open(of, 'w'))
        elif cmd == 'plan':
            from planner_api import run_planner
            req = json.load(open(args[0]))
            ck = checker(req['model_id'], req['scene'], tmp)
            if req.get('joint_names') not in (None, ck.space.joint_names):
                res = {'schema': 'ale.stage3.plan_result/1', 'planner': req['planner'], 'status': 'invalid_input',
                       'reason': f"joint_names {req['joint_names']} differ from the robot's {ck.space.joint_names}",
                       'path': None, 'path_cost': None, 'planning_time_s': 0.0,
                       'stats': {'expansions_or_iterations': 0, 'nodes': 0}, 'collision': {'state_queries': 0, 'edge_queries': 0}}
            else:
                res = run_planner(req, ck)
            json.dump(res, open(args[1], 'w'))
        else:
            sys.exit(f'unknown command {cmd}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
