#!/usr/bin/env python3
"""Stage 3 deliverables in the task's formats (run from OUT with OUT/.venv/bin/python).

  contract_stage3.py scenes     stage3/scenes/<id>.json (task scene schema) are the source of truth; the internal
                                stage3/scenes/<id>.yaml the project's tools read are regenerated from them (+ acm.json)
  contract_stage3.py freeze     stage3/config/benchmark.json (task schema) from config/benchmark.yaml, BEFORE the runs
  contract_stage3.py results    per run result.json + path_<m>_<s>_<run>_{raw,final}.json (task schemas), summary.json,
                                results/regression_<id>.json; the project's own files stay as *_internal.json
"""
import copy
import glob
import hashlib
import json
import os
import sys

import yaml

OUT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
S3 = os.path.join(OUT, 'stage3')
sys.path.insert(0, S3)
from rmp_plan.scene_convert import DEFAULT_ACM, convert_file  # noqa: E402

TASK_KEYS = ('schema', 'scene_id', 'description', 'conventions', 'robots', 'tools', 'collision', 'obstacles')
SCENES = ('open', 'blocked', 'cluttered', 'regression_ur5e', 'regression_fr3')
REQUIREMENT = {'open': 'open', 'blocked': 'direct_edge_blocked', 'cluttered': 'constrained'}


def sha(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()


def scenes():
    json.dump(DEFAULT_ACM, open(os.path.join(S3, 'config', 'acm.json'), 'w'), indent=1)
    for sid in SCENES:
        yp, jp = os.path.join(S3, 'scenes', f'{sid}.yaml'), os.path.join(S3, 'scenes', f'{sid}.json')
        if not os.path.exists(jp):
            d = yaml.safe_load(open(yp))
            s = {k: copy.deepcopy(d[k]) for k in TASK_KEYS if k in d}
            s['schema'] = 'ale.scene/1'
            s['conventions'] = {k: v for k, v in s['conventions'].items() if k != 'note'}
            for r in s['robots'].values():
                r.pop('planning_frame', None)
            s['tools']['ur5e'].pop('gripper_links', None)
            s['tools']['fr3'].pop('gripper_links', None)
            s['collision'] = {'obstacle_margin': d['collision']['obstacle_margin']}
            json.dump(s, open(jp, 'w'), indent=1)
        convert_file(jp, yp)          # the internal YAML is generated from the task scene file
    print('scenes: task JSON files are the source; internal YAML regenerated')


def freeze():
    b = yaml.safe_load(open(os.path.join(S3, 'config', 'benchmark.yaml')))
    cfg = {'schema': 'ale.stage3.benchmark_config/1',
           'scenarios': [{'scene_id': s, 'scene_file': f'stage3/scenes/{s}.json', 'requirement': REQUIREMENT[s]} for s in b['scenarios']],
           'problems': {m: {'start': p['start'], 'goal': p['goal']} for m, p in b['problems'].items()},
           'budget': b['budget'], 'astar': b['astar'], 'rrt': b['rrt'], 'postprocess': b['postprocess'],
           'planning_eps_m': b['collision']['planning_eps_m'], 'validation_eps_m': b['collision']['validation_eps_m'],
           'moveit_crosscheck_eps_m': b['collision']['moveit_crosscheck_eps_m'],
           'internal_config': 'stage3/config/benchmark.yaml', 'internal_config_sha256': sha(os.path.join(S3, 'config', 'benchmark.yaml'))}
    json.dump(cfg, open(os.path.join(S3, 'config', 'benchmark.json'), 'w'), indent=1)
    print('benchmark.json written (commit it before the runs)')


def path_file(src, dst, variant):
    if os.path.abspath(src) == os.path.abspath(dst):          # raw: same file name -> keep the project's version
        internal = src[:-len('.json')] + '_internal.json'
        if not os.path.exists(internal):
            os.rename(src, internal)
        src = internal
    p = json.load(open(src))
    if p.get('schema') == 'ale.stage3.joint_path/1':          # already in the task format (earlier conversion)
        json.dump(p, open(dst, 'w'), indent=1)
        return p
    out = {'schema': 'ale.stage3.joint_path/1', 'model_id': p['model_id'], 'joint_names': p['joint_names'],
           'interpolation': 'linear_joint_space', 'waypoints': p['waypoints'], 'scene_id': p['scene_id'],
           'scene_sha256': sha(os.path.join(S3, 'scenes', f"{p['scene_id']}.json")), 'planner': p['planner'],
           'variant': variant, 'seed': p.get('seed'), 'path_length_rad': p['path_length_rad'],
           'validation_eps_m': p['validation_eps_m'], 'valid': bool(p['valid_at_validation_eps']),
           'fixed_joints': p.get('fixed_joints'), 'time_parameterization': None}
    json.dump(out, open(dst, 'w'), indent=1)
    return out


def results():
    bj = os.path.join(S3, 'config', 'benchmark.json')
    rows = []
    for rp in sorted(glob.glob(os.path.join(S3, 'results', 'benchmark', '*', '*', '*', 'result.json'))):
        rd = os.path.dirname(rp)
        ri = os.path.join(rd, 'result_internal.json')
        if not os.path.exists(ri):
            os.rename(rp, ri)
        r = json.load(open(ri))
        m, run = r['model_id'], r['run_id']
        s = r['scene']['scene_id'] if isinstance(r['scene'], dict) else r['scene']
        files = {}
        for var, tag in (('raw', 'raw'), ('final', 'shortcut')):
            src = os.path.join(rd, f'path_{m}_{s}_{run}_{tag}.json')
            if os.path.exists(src):
                dst = os.path.join(rd, f'path_{m}_{s}_{run}_{var}.json')
                files[var] = (path_file(src, dst, var), os.path.relpath(dst, OUT))
        st = r.get('stats', {})
        res = {'schema': 'ale.stage3.plan_result/1', 'planner': r['planner'], 'status': r['status'], 'reason': r['reason'],
               'path': r.get('path'), 'path_cost': r.get('path_length_rad'), 'planning_time_s': r['planning_time_s'],
               'stats': {'expansions_or_iterations': int(st.get('expansions', st.get('iterations', 0))),
                         'nodes': int(st.get('stored_nodes', st.get('tree_size', 0))), 'details': st},
               'collision': {'state_queries': int(r['collision']['state_queries']), 'edge_queries': int(r['collision']['edge_queries'])},
               'start_error_rad': r.get('start_error_rad'), 'goal_error_rad': r.get('goal_error_rad'),
               'model_id': m, 'scene_id': s, 'run_id': run, 'seed': st.get('seed', 0 if r['planner'] == 'astar' else None),
               'budget': r.get('budget'), 'final_path_files': {k: v[1] for k, v in files.items()}}
        json.dump(res, open(rp, 'w'), indent=1)
        fin = files.get('final')
        rows.append({'model_id': m, 'scene_id': s, 'run_id': run, 'planner': r['planner'],
                     'seed': None if r['planner'] == 'astar' else int(st.get('seed')), 'status': r['status'],
                     'planning_time_s': r['planning_time_s'], 'expansions_or_iterations': res['stats']['expansions_or_iterations'],
                     'nodes': res['stats']['nodes'], 'state_queries': res['collision']['state_queries'],
                     'path_length_raw_rad': files['raw'][0]['path_length_rad'] if 'raw' in files else None,
                     'path_length_final_rad': fin[0]['path_length_rad'] if fin else None,
                     'start_error_rad': r.get('start_error_rad'), 'goal_error_rad': r.get('goal_error_rad'),
                     'final_valid': fin[0]['valid'] if fin else None,
                     'path_raw': files['raw'][1] if 'raw' in files else None, 'path_final': fin[1] if fin else None,
                     'result': os.path.relpath(rp, OUT)})
    json.dump({'schema': 'ale.stage3.benchmark_summary/1', 'benchmark_config': 'stage3/config/benchmark.json',
               'benchmark_config_sha256': sha(bj), 'rows': rows},
              open(os.path.join(S3, 'results', 'benchmark', 'summary.json'), 'w'), indent=1)
    # regression cases (task 4.2)
    for m in ('ur5e', 'fr3'):
        R = os.path.join(S3, 'results', 'regression')
        states, edges = json.load(open(os.path.join(R, f'{m}_states.json'))), json.load(open(os.path.join(R, f'{m}_edges.json')))
        cmp_ = json.load(open(os.path.join(R, f'{m}_compare.json')))['cases']
        desc = {1: 'valid configuration', 2: 'intermediate arm-link collision, end effector clear', 3: 'tool/hand collision',
                4: 'disallowed self-collision', 5: 'valid endpoints, colliding configuration between them'}
        key = {1: '1_valid', 2: '2_arm_link', 3: '3_tool', 4: '4_self', 5: '5_edge'}
        cases = []
        for k in (1, 2, 3, 4, 5):
            c = cmp_[key[k]]
            if k == 5:          # edge case: validity of the whole subdivided edge in each backend
                mv, iv = c['mujoco']['is_edge_valid'], c['moveit_edge_valid']
                col = {'mujoco': c['mujoco'].get('first_invalid_contacts', []), 'moveit_invalid_s': c.get('moveit_invalid_s', [])[:5]}
            else:
                mv, iv = c['mujoco_valid'], c['moveit_valid']
                col = {'mujoco': c.get('mujoco_bodies', []), 'moveit': c.get('moveit_bodies', [])}
            e = {'case': k, 'description': desc[k], 'expected_valid': k == 1, 'mujoco_valid': bool(mv),
                 'moveit_valid': bool(iv), 'colliding': col}
            if k == 5:
                e['edge'] = edges['5_edge']
            else:
                e['q'] = states[key[k]]
            cases.append(e)
        json.dump({'schema': 'ale.stage3.regression/1', 'model_id': m, 'scene': f'stage3/scenes/regression_{m}.json',
                   'cases': cases}, open(os.path.join(S3, 'results', f'regression_{m}.json'), 'w'), indent=1)
    print(f'results converted: {len(rows)} runs')


if __name__ == '__main__':
    {'scenes': scenes, 'freeze': freeze, 'results': results}[sys.argv[1]]()
