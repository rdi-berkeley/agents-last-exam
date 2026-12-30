#!/usr/bin/env python3
"""Reference solution, Stage 2 v2 deliverables (task venv). Run after the v1 reference solution has produced OUT.

    make_deliverables.py <OUT> <IN>

For each robot: identify.py on IN/hardware_logs/<rid> with the published model OUT/stage2/models/<rid>/<rid>.xml;
  -> OUT/stage2/models/<rid>/<rid>_identified.xml        (meshdir relative, next to the published model)
  -> OUT/stage2/identification/<rid>.json               (identification.schema.json)
  -> OUT/stage2/config/<rid>.controller.json            (hardware period, gains for the delay, friction feedforward)
  -> OUT/api/controller_api.py                          (the v2 controller with the friction feedforward)
  -> OUT/stage2/docs/identification_report.md"""
import json
import os
import re
import shutil
import subprocess
import sys

OUT, IN = sys.argv[1], sys.argv[2]
HERE = os.path.dirname(os.path.abspath(__file__))
ARM = {'ur5e': ['shoulder_pan_joint', 'shoulder_lift_joint', 'elbow_joint', 'wrist_1_joint', 'wrist_2_joint', 'wrist_3_joint'],
       'fr3': [f'fr3_joint{i}' for i in range(1, 8)]}
EFFORT = {'ur5e': [150.0, 150.0, 150.0, 28.0, 28.0, 28.0], 'fr3': [87.0, 87.0, 87.0, 87.0, 12.0, 12.0, 12.0]}
W, LAM, VS = 25.0, 15.0, 0.01
report = ['# Identification of the real robots (reference solution)', '']
for rid in ('ur5e', 'fr3'):
    mdir = os.path.join(OUT, 'stage2', 'models', rid)
    work = os.path.join(OUT, 'stage2', 'identification', f'_work_{rid}')
    os.makedirs(work, exist_ok=True)
    subprocess.run([sys.executable, os.path.join(HERE, 'identify.py'), rid, os.path.join(mdir, f'{rid}.xml'),
                    os.path.join(IN, 'hardware_logs', rid), work], check=True)
    rep = json.load(open(os.path.join(work, f'{rid}_identification.json')))
    xml = open(os.path.join(work, f'{rid}_identified.xml')).read()
    md = re.search(r'meshdir="([^"]*)"', xml)
    if md and os.path.isabs(md.group(1)):
        xml = xml.replace(md.group(0), f'meshdir="{os.path.relpath(md.group(1), mdir)}"')
    open(os.path.join(mdir, f'{rid}_identified.xml'), 'w').write(xml)
    ident = dict(schema='ale.stage2.identification/1', model_id=rid, joint_names=ARM[rid], payload=rep['payload'],
                 armature=rep['armature'], coulomb=rep['coulomb'], viscous=rep['viscous'], torque_scale=rep['torque_scale'],
                 delay_ticks=rep['delay_ticks'], identified_mjcf=f'stage2/models/{rid}/{rid}_identified.xml',
                 method=rep['method'], validation=dict(nrmse_per_file=rep['validation_nrmse'], weighted_residual=rep['weighted_residual'],
                                                       delay_sse=rep.get('delay_sse')))
    json.dump(ident, open(os.path.join(OUT, 'stage2', 'identification', f'{rid}.json'), 'w'), indent=1)
    shutil.rmtree(work)
    n = len(ARM[rid])
    cfg = dict(schema='ale.stage2.controller_config/1', model_id=rid, joint_names=ARM[rid], control_period_s=0.002,
               torque_limit=EFFORT[rid], kp=[3 * W * W] * n, kd=[3 * W] * n, ki=[W ** 3] * n, integral_limit=[0.03] * n,
               friction_coulomb=rep['coulomb'], friction_lambda=[LAM] * n, friction_vs=VS,
               extra=dict(design='triple pole at -25 rad/s (Kd = 3w, Kp = 3w^2, Ki = w^3); Coulomb feedforward on dq_ref + 15 e'))
    json.dump(cfg, open(os.path.join(OUT, 'stage2', 'config', f'{rid}.controller.json'), 'w'), indent=1)
    p = rep['payload']
    report += [f'## {rid}', '', f"- delay: {rep['delay_ticks']} ticks (torque-step responses)",
               f"- payload: {p['mass']:.3f} kg, COM {[round(x, 4) for x in p['com']]} m in `{p['frame']}`",
               f"- Coulomb friction [N m]: {[round(x, 3) for x in rep['coulomb']]}",
               f"- viscous friction [N m s/rad]: {[round(x, 3) for x in rep['viscous']]}",
               f"- armature [kg m^2]: {[round(x, 4) for x in rep['armature']]}",
               f"- validation NRMSE per joint (max over files): {[round(max(c), 3) for c in zip(*rep['validation_nrmse'])]}", '']
shutil.copy(os.path.join(HERE, 'api', 'controller_api.py'), os.path.join(OUT, 'api', 'controller_api.py'))
os.makedirs(os.path.join(OUT, 'stage2', 'docs'), exist_ok=True)
open(os.path.join(OUT, 'stage2', 'docs', 'identification_report.md'), 'w').write('\n'.join(report) + '\n')
print('stage2 v2 deliverables written')
