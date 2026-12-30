#!/usr/bin/env python3
"""verification.md from the recorded checks (verification/results.txt) and their logs."""
import json
import os
import sys

OUT = sys.argv[1]
V = os.path.join(OUT, 'verification')
rows = [l.split() for l in open(os.path.join(V, 'results.txt')) if l.startswith('CHECK')]
lines = ['# Stage 1 verification', '', 'All checks ran headless from new interactive shells (`bash -i`, so this machine\'s '
         '`~/.bashrc` ran first) after `source setup_env.sh`. Script: `scripts/verify_stage1.sh`; raw outputs in '
         '`verification/`.', '', '| check | exit status |', '|---|---|']
lines += [f'| {r[1]} | {r[2].split("=")[1]} |' for r in rows]
lines += ['', '## Details', '']
for r in ('ur5e', 'fr3'):
    mc = json.load(open(os.path.join(V, r, 'moveit_check.json')))
    ex = json.load(open(os.path.join(V, r, 'execute_test.json')))
    lines += [f'### {r}', '', f"- `{OUT}/bin/bringup_moveit {r}`; group `{mc['group']}`, EE frame `{mc['ee_frame']}` "
              f"({mc['ee_frame_source']}), kinematics `{mc.get('kinematics_solver')}`",
              f"- arm joints (MoveIt order): {', '.join(mc['arm_joints'])}",
              f"- live checks: {sum(c['pass'] for c in mc['checks'])}/{len(mc['checks'])} passed (verification/{r}/moveit_check.json)"]
    lines += [f"  - {'PASS' if c['pass'] else 'FAIL'} {c['check']}: {c['detail'][:160]}" for c in mc['checks']]
    lines += [f"- plan and execute (fake hardware): MoveIt error code {ex.get('error_code')}, final |q - target| max "
              f"{ex.get('max_error_rad', float('nan')):.2e} rad; state following required", '']
lines += ['## Not verified', '', '- Visual checks (RViz screenshots): no display in this run, so the RViz views of both '
          'robots were not inspected. The geometry was checked numerically instead (meshes resolve, live URDF/SRDF).']
open(os.path.join(OUT, 'verification.md'), 'w').write('\n'.join(lines) + '\n')
print('verification.md written')
