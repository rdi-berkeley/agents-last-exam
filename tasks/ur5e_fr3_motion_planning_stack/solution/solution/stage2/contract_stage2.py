#!/usr/bin/env python3
"""Stage 2 deliverables in the task's formats (run from OUT with OUT/.venv/bin/python).

  contract_stage2.py declare   models/<id>/model_info.json (+ provenance), config/<id>.controller.json,
                               config/thresholds.json   -- BEFORE any validation run (committed first)
  contract_stage2.py results   results/<id>/fk_comparison.json and, per run, metrics.json (task definitions) and the
                               task key names in timeseries.npz (the project's own metrics stay in metrics_internal.json)
"""
import hashlib
import json
import os
import sys
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import yaml

OUT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
S2 = os.path.join(OUT, 'stage2')
sys.path.insert(0, S2)
from rmp_sim.controller import ComputedTorqueController  # noqa: E402
from rmp_sim.model_adapter import RobotModelAdapter  # noqa: E402

MODELS = ('ur5e', 'fr3')


def urdf_links(urdf):
    return {l.get('name'): l for l in ET.parse(urdf).getroot().findall('link')}


def declare():
    th = yaml.safe_load(open(os.path.join(S2, 'config', 'thresholds.yaml')))
    th['schema'] = 'ale.stage2.thresholds/1'
    th['rationale'] = ('see the comments in config/thresholds.yaml (identical values): 1e-3 rad per joint is < 1 mm at the '
                       'EE; a missing or doubled gravity term leaves ~0.02 rad; FR3 dry friction ~1e-3 rad before the '
                       'integral acts; tracking bounds a few times above the expected residuals')
    json.dump(th, open(os.path.join(S2, 'config', 'thresholds.json'), 'w'), indent=1)
    for mid in MODELS:
        ad = RobotModelAdapter(mid)
        m = ad.model
        cfg = ad.cfg
        ctrl = ComputedTorqueController(ad)
        c = cfg['controller']
        cc = {'schema': 'ale.stage2.controller_config/1', 'model_id': mid, 'joint_names': ad.joint_names,
              'control_period_s': ctrl.control_period, 'torque_limit': ad.tau_limit.tolist(),
              'kp': ctrl.Kp.tolist(), 'kd': ctrl.Kd.tolist(), 'ki': ctrl.Ki.tolist(),
              'integral_limit': [ctrl.z_limit] * ad.n,
              'extra': {'derived_from': f'config/{mid}.yaml controller: Kp = wn^2, Kd = 2 zeta wn, Ki = integral_factor wn^3',
                        'natural_frequency': c['natural_frequency'], 'damping_ratio': c['damping_ratio'],
                        'integral_factor': c['integral_factor'], 'anti_windup': 'integral frozen on joints saturated at '
                        'the previous update; clamp integral_limit'}}
        json.dump(cc, open(os.path.join(S2, 'config', f'{mid}.controller.json'), 'w'), indent=1)
        # ---- model_info.json (task schema) with a provenance entry for every physical parameter
        urdf = os.path.join(S2, cfg['description']['urdf'])
        links = urdf_links(urdf)
        src = '; '.join(f'{k}: {v}' for k, v in cfg['description']['sources'].items())
        prov = []

        def P(parameter, element, value, unit, source, status):
            prov.append({'parameter': parameter, 'element': element, 'value': value, 'unit': unit, 'source': source,
                         'status': status, 'calibrated': False})
        for b in range(1, m.nbody):
            if m.body_mass[b] <= 0:
                continue
            nm = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b)
            where = f'URDF <inertial> of link {nm} in stage2/{cfg["description"]["urdf"]} ({src})'
            if nm not in links or links[nm].find('inertial') is None:
                where = f'URDF inertials of links rigidly attached to {nm}, combined ({src})'
            P('body_mass', nm, float(m.body_mass[b]), 'kg', where, 'published_description')
            P('body_com', nm, m.body_ipos[b].tolist(), 'm (body frame)', where, 'published_description')
            P('body_inertia', nm, {'principal': m.body_inertia[b].tolist(), 'iquat_wxyz': m.body_iquat[b].tolist()},
              'kg m^2', where + ' (full tensor diagonalised by the MJCF writer)', 'published_description')
        jd = cfg['physics']['joint_dynamics']
        arm_src = jd['default'].get('source', '')
        for j, v in zip(ad.joint_names, ad.qvel_idx):
            P('dof_damping', j, float(m.dof_damping[v]), 'N m s/rad', arm_src, 'published_description')
            P('dof_frictionloss', j, float(m.dof_frictionloss[v]), 'N m', arm_src, 'published_description')
            P('dof_armature', j, float(m.dof_armature[v]), 'kg m^2',
              jd.get('armature_source', arm_src) + (f" rule {jd['armature_rule']}" if 'armature_rule' in jd else ''),
              'derived_from_published' if 'armature_rule' in jd else 'published_description')
            jid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j)
            P('joint_range', j, m.jnt_range[jid].tolist(), 'rad', f'URDF <limit lower/upper> of {j} ({src})', 'published_description')
        for a, j in zip(ad.act_idx, ad.joint_names):
            P('actuator_gear', j, float(m.actuator_gear[a, 0]), '1', cfg['actuators'].get('torque_limit_source', ''),
              'nominal_simulation_choice')
            P('actuator_ctrlrange', j, m.actuator_ctrlrange[a].tolist(), 'N m (ctrl units)',
              'URDF <limit effort> / (gear * gain): ' + cfg['actuators'].get('torque_limit_source', ''), 'derived_from_published')
        P('gravity', 'model', m.opt.gravity.tolist(), 'm/s^2', 'nominal 9.81 along -z of the base frame', 'nominal_simulation_choice')
        P('timestep', 'model', float(m.opt.timestep), 's', 'config physics.timestep', 'nominal_simulation_choice')
        P('integrator', 'model', int(m.opt.integrator), 'enum', 'config physics.integrator (implicitfast)', 'nominal_simulation_choice')
        info = {'schema': 'ale.stage2.model_info/1', 'model_id': mid, 'mjcf': f'{mid}.xml', 'mujoco_version': mujoco.__version__,
                'joint_names': ad.joint_names, 'qpos_index': ad.qpos_idx.tolist(), 'qvel_index': ad.qvel_idx.tolist(),
                'actuator_index': ad.act_idx.tolist(), 'actuator_gear': ad.gear.tolist(), 'actuator_gain': ad.gain.tolist(),
                'ctrlrange': ad.ctrl_range.tolist(), 'joint_torque_limit': ad.tau_limit.tolist(),
                'base_body': cfg['moveit']['base_frame'], 'ee_body': cfg['moveit']['ee_frame'], 'ee_site': 'ee_site',
                'fixed_joints': cfg.get('fixed_joints') or {},
                'physics': {'timestep': float(m.opt.timestep), 'integrator': 'implicitfast', 'gravity': m.opt.gravity.tolist()},
                'moveit': cfg['moveit'], 'build_info': 'build_info.json', 'provenance': prov}
        json.dump(info, open(os.path.join(S2, 'models', mid, 'model_info.json'), 'w'), indent=1)
    print('declared: thresholds.json, <id>.controller.json, model_info.json')


def mat_quat(R):
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.ascontiguousarray(R, dtype=float).flatten())
    return q.tolist()


def results():
    th_sha = hashlib.sha256(open(os.path.join(S2, 'config', 'thresholds.json'), 'rb').read()).hexdigest()
    th = json.load(open(os.path.join(S2, 'config', 'thresholds.json')))
    for mid in MODELS:
        ad = RobotModelAdapter(mid)
        fkd = os.path.join(S2, 'results', mid, 'fk')
        mf = {r['name']: r for r in json.load(open(os.path.join(fkd, 'moveit_fk.json')))['results']}
        cmp_ = json.load(open(os.path.join(fkd, 'fk_comparison.json')))
        cfgs = []
        for c in cmp_['configs']:
            if not c.get('nonsingular', True) or c.get('fk_error_code') != 1:
                continue
            mv = mf[c['name']]
            x, y, z, w = mv['quat_xyzw']
            p, R = ad.fk(np.asarray(c['q']))
            cfgs.append({'name': c['name'], 'q': c['q'], 'moveit': {'position': mv['position'], 'quat_wxyz': [w, x, y, z]},
                         'mujoco': {'position': p.tolist(), 'quat_wxyz': mat_quat(R)},
                         'position_error_m': c['position_error_m'], 'orientation_error_rad': c['orientation_error_rad'],
                         'min_singular_value': c.get('min_singular_value')})
        fk = {'schema': 'ale.stage2.fk_comparison/1', 'model_id': mid, 'base_frame': cmp_['base_frame'], 'ee_frame': cmp_['ee_frame'],
              'configs': cfgs, 'max_position_error_m': max(c['position_error_m'] for c in cfgs),
              'max_orientation_error_rad': max(c['orientation_error_rad'] for c in cfgs),
              'tolerance_position_m': cmp_['tolerance']['position_m'], 'tolerance_orientation_rad': cmp_['tolerance']['orientation_rad'],
              'convention': cmp_['convention'], 'moveit_source': 'Stage 1 move_group /compute_fk (results/<id>/fk/moveit_fk.json)'}
        json.dump(fk, open(os.path.join(S2, 'results', mid, 'fk_comparison.json'), 'w'), indent=1)
        for run in sorted(os.listdir(os.path.join(S2, 'results', mid))):
            rd = os.path.join(S2, 'results', mid, run)
            mp = os.path.join(rd, 'metrics.json')
            if not os.path.exists(os.path.join(rd, 'timeseries.npz')):
                continue
            mi = os.path.join(rd, 'metrics_internal.json')
            if not os.path.exists(mi):
                os.rename(mp, mi)
            own = json.load(open(mi))
            ts = dict(np.load(os.path.join(rd, 'timeseries.npz')))
            if 'tau_requested' not in ts:
                ts['tau_requested'], ts['tau_applied'] = ts['tau_req'], ts['tau_cmd']
                np.savez_compressed(os.path.join(rd, 'timeseries.npz'), **ts)
            e = ts['q_ref'] - ts['q']
            K = len(ts['t'])
            lim = np.asarray(own['controller']['tau_limit'])
            per = {'rms_error_rad': np.sqrt(np.mean(e ** 2, axis=0)), 'max_abs_error_rad': np.max(np.abs(e), axis=0),
                   'final_error_rad': np.abs(e[-1]), 'max_abs_velocity_rad_s': np.max(np.abs(ts['dq']), axis=0),
                   'max_abs_tau_requested_nm': np.max(np.abs(ts['tau_requested']), axis=0),
                   'max_abs_tau_applied_nm': np.max(np.abs(ts['tau_applied']), axis=0)}
            agg = {k: float(np.max(v)) for k, v in per.items()}
            agg['saturation_fraction'] = float(np.mean(np.any(np.abs(ts['tau_requested']) > lim[None, :], axis=1)))
            agg['contact_ticks'] = int(np.sum(ts['ncon'].reshape(K) > 0))
            band = th['hold']['settle_band_rad']
            inside = np.max(np.abs(e), axis=1) <= band
            if not inside[-1]:
                agg['settling_time_s'] = None
            else:
                out_ = np.nonzero(~inside)[0]
                agg['settling_time_s'] = float(ts['t'][0 if len(out_) == 0 else int(out_[-1]) + 1])
            ref = json.load(open(os.path.join(rd, 'reference.json')))
            met = {'schema': 'ale.stage2.run_metrics/1', 'model_id': mid, 'run_id': run, 'kind': own['kind'],
                   'joint_names': ad.joint_names, 'control_period_s': own['controller']['control_period'],
                   'physics_timestep_s': own['controller']['physics_dt'], 'torque_limit': lim.tolist(),
                   'settle_band_rad': band, 'thresholds_sha256': th_sha,
                   'per_joint': {k: v.tolist() for k, v in per.items()}, 'aggregate': agg, 'pass': bool(own['pass']),
                   'failures': [c['check'] for c in own.get('checks', []) if not c['pass']],
                   'diagnostic': bool(own.get('ablation')), 'ablation': own.get('ablation'),
                   'internal_metrics': 'metrics_internal.json'}
            if own['kind'] == 'hold':
                met['target'] = (np.asarray(own['initial_state']['q0']) - np.asarray(own['initial_state']['offset_from_target'])).tolist()
                met['initial_offset_rad'] = own['initial_state']['offset_from_target']
            else:
                met['reference'] = {'type': 'quintic rest-to-rest segments', 'spec': ref.get('spec'), 'duration_s': ref.get('duration')}
            json.dump(met, open(mp, 'w'), indent=1)
    print('results converted to the task formats')


if __name__ == '__main__':
    {'declare': declare, 'results': results}[sys.argv[1]]()
