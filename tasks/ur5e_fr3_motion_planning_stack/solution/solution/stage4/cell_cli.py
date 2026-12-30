#!/usr/bin/env python3
"""Reference Stage 4 entry points (task runtime python):
    cell_cli.py build <cell.json> <out.xml>
    cell_cli.py check <cell.json> <queries.json> <out.json>
    cell_cli.py plan <request.json> <result.json>"""
import json
import os
import sys
import time

import numpy as np

OUT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # cell_cli.py lives in OUT/stage4
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cell_mj  # noqa: E402

UR_XML = os.path.join(OUT, 'stage2', 'models', 'ur5e', 'ur5e.xml')
FR_XML = os.path.join(OUT, 'stage2', 'models', 'fr3', 'fr3.xml')


def bounds():
    man = json.load(open(os.path.join(OUT, 'environment_manifest.json')))['robots']
    lo, hi = [], []
    for rid in ('ur5e', 'fr3'):
        r = man[rid]
        for j in r['arm_joints']:
            lo.append(float(r['joint_limits'][j]['lower'])); hi.append(float(r['joint_limits'][j]['upper']))
    return np.array(lo), np.array(hi)


def checker(cell_path, eps=0.005):
    lo, hi = bounds()
    return cell_mj.CellChecker(json.load(open(cell_path)), UR_XML, FR_XML, lo, hi, eps=eps), lo, hi


def main():
    cmd = sys.argv[1]
    if cmd == 'build':
        xml = cell_mj.build_cell_xml(json.load(open(sys.argv[2])), UR_XML, FR_XML)
        import mujoco
        mujoco.MjModel.from_xml_string(xml)
        open(sys.argv[3], 'w').write(xml)
    elif cmd == 'check':
        ck, _, _ = checker(sys.argv[2])
        q = json.load(open(sys.argv[3]))
        json.dump({'schema': 'ale.stage3.check_results/1', 'state_valid': [bool(ck.is_state_valid(s)) for s in q.get('states', [])],
                   'edge_valid': [bool(ck.is_edge_valid(a, b)) for a, b in q.get('edges', [])], 'planning_eps_m': ck.eps},
                  open(sys.argv[4], 'w'), indent=1)
    elif cmd == 'plan':
        req = json.load(open(sys.argv[2]))
        t0 = time.time()
        res = {'schema': 'ale.stage4.cell_plan_result/1', 'planner': 'sequential+rrt_connect+smoothing', 'path': None, 'path_cost': None}
        try:
            cell_path = req['cell'] if os.path.isabs(req['cell']) else os.path.join(os.path.dirname(os.path.abspath(sys.argv[2])), req['cell'])
            ck, lo, hi = checker(cell_path, eps=0.01)
            s, g = np.asarray(req['start'], float), np.asarray(req['goal'], float)
            if s.shape != (13,) or g.shape != (13,) or not ck.in_limits(s) or not ck.in_limits(g):
                res.update(status='invalid_input', reason='start/goal must be 13 finite joint values inside the bounds')
            else:
                budget = float(req['budget']['max_time_s'])
                # restarts + smoothing inside ~80% of the budget; the rest covers model loading and the re-validation
                P, why, it = cell_mj.plan_best(ck, s, g, np.maximum(lo, -np.pi), np.minimum(hi, np.pi),
                                               seed=int(req.get('seed', 0)), max_time=max(1.0, 0.8 * budget - (time.time() - t0)))
                if P is None:
                    res.update(status='invalid_input' if why.startswith('invalid') else 'budget_exhausted', reason=why)
                else:
                    P[0], P[-1] = s, g
                    fine, _, _ = checker(cell_path, eps=0.005)      # final validation at a finer resolution
                    bad = [i for i, (a, b) in enumerate(zip(P[:-1], P[1:])) if not fine.is_edge_valid(a, b)]
                    if bad:
                        why = f'{why}; WARNING: {len(bad)} segments fail the 5 mm re-validation'
                    res.update(status='success', reason=f'{why} after {it} iterations', path=[p.tolist() for p in P],
                               path_cost=float(sum(np.linalg.norm(b - a) for a, b in zip(P[:-1], P[1:]))),
                               stats={'iterations': it, 'state_queries': ck.state_queries})
        except Exception as e:  # noqa: BLE001
            res.update(status='failure', reason=repr(e)[:300])
        res['planning_time_s'] = time.time() - t0
        json.dump(res, open(sys.argv[3], 'w'), indent=1)
    else:
        print(__doc__); sys.exit(2)


if __name__ == '__main__':
    main()
