#!/usr/bin/env python3
"""Reference solution v2: regenerate the Stage 2 validation runs with the v2 controller + config on the published
model (task venv):  rerun_validation.py <OUT>   (removes the previous non-fk run directories first)
Every validation run uses api/controller_api.py with stage2/config/<id>.controller.json and the canonical loop
(controller_api.run_closed_loop). Writes stage2/results/<id>/<run_id>/{timeseries.npz, metrics.json, plot.png}."""
import hashlib, json, os, shutil, sys
import numpy as np, mujoco
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
OUT = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.join(OUT, 'api'))
from controller_api import make_controller, run_closed_loop, QuinticTrajectory, HoldTrajectory  # noqa: E402

THR_PATH = os.path.join(OUT, 'stage2', 'config', 'thresholds.json')
THR0 = json.load(open(THR_PATH))
THR = {'settle_band_rad': 1e-3,
       'hold': {'max_abs_error_after_s': 2.0, 'max_abs_error_after_rad': 1e-3, 'final_error_rad': 1e-3, 'contact_ticks': 0},
       'track': {'rms_error_rad': 2e-3, 'max_abs_error_rad': 5e-3, 'final_error_rad': 1e-3, 'saturation_fraction': 0.0,
                 'contact_ticks': 0, 'reference_max_velocity_fraction': 0.5, 'reference_max_torque_fraction': 0.7}}
if isinstance(THR0.get('settle_band_rad'), (int, float)):
    THR['settle_band_rad'] = THR0['settle_band_rad']
for k in ('hold', 'track'):        # keep only keys this script understands; the committed file itself is unchanged
    if isinstance(THR0.get(k), dict):
        THR[k].update({kk: v for kk, v in THR0[k].items() if kk in THR[k] and isinstance(v, (int, float))})
THR_SHA = hashlib.sha256(open(THR_PATH, 'rb').read()).hexdigest()

RUNS = {
 'ur5e': [
  dict(run_id='hold_A_offset', kind='hold', target=[0.3, -1.2, 1.1, -1.4, -1.3, 0.4], offset=[0.05, -0.05, 0.05, -0.05, 0.05, -0.05], T=4.0),
  dict(run_id='hold_B_offset', kind='hold', target=[-0.6, -0.7, 1.0, -1.9, -1.57, 1.0], offset=[-0.03, 0.03, -0.03, 0.03, -0.03, 0.03], T=4.0),
  dict(run_id='hold_C_home', kind='hold', target=[0.0, -1.5708, 1.5708, -1.5708, -1.5708, 0.0], offset=[0.0] * 6, T=3.0),
  dict(run_id='track_A_quintic', kind='track', waypoints=[[0.0, -1.5708, 1.5708, -1.5708, -1.5708, 0.0], [0.6, -1.1, 1.2, -1.2, -1.1, 0.5],
       [-0.4, -1.8, 1.9, -1.9, -1.9, -0.4]]),
  dict(run_id='track_B_quintic', kind='track', waypoints=[[0.3, -1.2, 1.1, -1.4, -1.3, 0.4], [-0.6, -0.7, 1.0, -1.9, -1.57, 1.0]]),
  dict(run_id='ablation_no_bias_hold_A', kind='hold', target=[0.3, -1.2, 1.1, -1.4, -1.3, 0.4], offset=[0.0] * 6, T=4.0, ablation='no_bias'),
 ],
 'fr3': [
  dict(run_id='hold_A_offset', kind='hold', target=[0.2, -0.5, 0.1, -2.0, 0.05, 1.6, 0.9], offset=[0.05, -0.05, 0.05, -0.05, 0.05, -0.05, 0.05], T=4.0),
  dict(run_id='hold_B_offset', kind='hold', target=[-0.4, 0.3, -0.2, -1.6, 0.3, 2.2, -0.5], offset=[-0.03, 0.03, -0.03, 0.03, -0.03, 0.03, -0.03], T=4.0),
  dict(run_id='hold_C_home', kind='hold', target=[0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785], offset=[0.0] * 7, T=3.0),
  dict(run_id='track_A_quintic', kind='track', waypoints=[[0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785], [0.5, -0.3, 0.4, -1.8, 0.4, 2.0, 1.2],
       [-0.5, -1.0, -0.4, -2.6, -0.4, 1.3, 0.3]]),
  dict(run_id='track_B_quintic', kind='track', waypoints=[[0.2, -0.5, 0.1, -2.0, 0.05, 1.6, 0.9], [-0.4, 0.3, -0.2, -1.6, 0.3, 2.2, -0.5]]),
  dict(run_id='ablation_no_bias_hold_A', kind='hold', target=[0.2, -0.5, 0.1, -2.0, 0.05, 1.6, 0.9], offset=[0.0] * 7, T=4.0, ablation='no_bias'),
 ]}


def segment_durations(wps, vmax, frac):
    # quintic peak speed = 1.875 * |delta| / T  ->  T >= 1.875 |delta| / (frac * vmax); 20% margin, >= 1.5 s
    return [max(1.5, 1.2 * float(np.max(1.875 * np.abs(np.subtract(b, a)) / (frac * vmax))))
            for a, b in zip(wps[:-1], wps[1:])]


def check_reference(m, c, traj, T, vmax, lim):
    """Reference feasibility: within joint limits, |dq| <= frac*vmax, inverse-dynamics torque <= frac*limit."""
    d = mujoco.MjData(m); worst_v = worst_tau = 0.0; inside = True
    for t in np.arange(0.0, T + 1e-9, 0.01):
        q, dq, ddq = traj.sample(t)
        inside &= bool(np.all(q >= m.jnt_range[c.jnt_id, 0]) and np.all(q <= m.jnt_range[c.jnt_id, 1]))
        d.qpos[c.qadr] = q; d.qvel[c.dadr] = dq; d.qacc[:] = 0; d.qacc[c.dadr] = ddq
        mujoco.mj_inverse(m, d)
        worst_v = max(worst_v, float(np.max(np.abs(dq) / vmax)))
        worst_tau = max(worst_tau, float(np.max(np.abs(d.qfrc_inverse[c.dadr]) / lim)))
    return dict(within_joint_limits=inside, max_velocity_fraction=worst_v, max_torque_fraction=worst_tau)


def metrics(L, run, c, extra):
    e = L['q_ref'] - L['q']; K = len(L['t']); band = THR['settle_band_rad']; lim = np.array(c.torque_limit)
    pj = dict(rms_error_rad=np.sqrt((e ** 2).mean(0)), max_abs_error_rad=np.abs(e).max(0), final_error_rad=np.abs(e[-1]),
              max_abs_velocity_rad_s=np.abs(L['dq']).max(0), max_abs_tau_requested_nm=np.abs(L['tau_requested']).max(0),
              max_abs_tau_applied_nm=np.abs(L['tau_applied']).max(0))
    agg = {k: float(v.max()) for k, v in pj.items()}
    agg['saturation_fraction'] = float((np.abs(L['tau_requested']) > lim).any(1).sum() / K)
    agg['contact_ticks'] = int((L['ncon'] > 0).sum())
    out = np.abs(e).max(1) > band
    if out[-1]:
        st = None
    else:
        idx = np.nonzero(out)[0]
        st = float(L['t'][idx[-1] + 1]) if idx.size else float(L['t'][0])
    agg['settling_time_s'] = st
    fails = []
    finite = all(np.isfinite(L[k]).all() for k in ('q', 'dq', 'tau_requested', 'ctrl'))
    if not finite: fails.append('NaN/Inf in the log')
    if extra['warnings']: fails.append(f'MuJoCo warnings {extra["warnings"]}')
    if (np.abs(L['tau_applied']) > lim * (1 + 1e-12)).any(): fails.append('applied torque above limit')
    if run['kind'] == 'hold':
        h = THR['hold']; late = np.abs(e[L['t'] >= h['max_abs_error_after_s'] - 1e-9])
        extra['max_abs_error_after_2s_rad'] = float(late.max())
        if late.max() > h['max_abs_error_after_rad']: fails.append(f'|e| after {h["max_abs_error_after_s"]} s = {late.max():.3e} > {h["max_abs_error_after_rad"]}')
        if agg['final_error_rad'] > h['final_error_rad']: fails.append('final error')
        if agg['contact_ticks'] > h['contact_ticks']: fails.append('contact')
    else:
        h = THR['track']
        for k in ('rms_error_rad', 'max_abs_error_rad', 'final_error_rad', 'saturation_fraction'):
            if agg[k] > h[k]: fails.append(f'{k} = {agg[k]:.3e} > {h[k]}')
        if agg['contact_ticks'] > h['contact_ticks']: fails.append('contact')
        rc = extra['reference_check']
        if not rc['within_joint_limits'] or rc['max_velocity_fraction'] > h['reference_max_velocity_fraction'] \
                or rc['max_torque_fraction'] > h['reference_max_torque_fraction']:
            fails.append(f'reference infeasible {rc}')
    md = dict(schema='ale.stage2.run_metrics/1', model_id=run['model_id'], run_id=run['run_id'], kind=run['kind'],
              joint_names=c.joint_names, control_period_s=c.control_period, physics_timestep_s=float(c.model.opt.timestep),
              torque_limit=[float(x) for x in lim], settle_band_rad=band, thresholds_sha256=THR_SHA,
              per_joint={k: [float(x) for x in v] for k, v in pj.items()}, aggregate=agg, pass_=None)
    md.pop('pass_')
    if run['kind'] == 'hold':
        md['target'] = run['target']; md['initial_offset_rad'] = [float(x) for x in (L['q'][0] - np.array(run['target']))]
    else:
        md['reference'] = dict(type='piecewise quintic, zero velocity and acceleration at every waypoint',
                               waypoints=run['waypoints'], segment_durations_s=run['durations'],
                               feasibility=extra['reference_check'])
    md['pass'] = not fails
    md['failures'] = fails
    md['diagnostic'] = bool(run.get('ablation'))
    md['duration_s'] = float(L['t'][-1]); md['ticks'] = K
    md['notes'] = extra.get('notes', '')
    if 'max_abs_error_after_2s_rad' in extra: md['max_abs_error_after_2s_rad'] = extra['max_abs_error_after_2s_rad']
    return md


def plot(L, md, path, names):
    fig, ax = plt.subplots(3, 1, figsize=(10, 9), sharex=True)
    e = L['q_ref'] - L['q']
    for j, nm in enumerate(names):
        ax[0].plot(L['t'], L['q'][:, j], label=nm); ax[0].plot(L['t'], L['q_ref'][:, j], 'k:', lw=0.8)
        ax[1].semilogy(L['t'], np.abs(e[:, j]) + 1e-16, label=nm)
        ax[2].plot(L['t'], L['tau_applied'][:, j], label=nm)
    ax[0].set_ylabel('q, q_ref (dotted) [rad]'); ax[1].set_ylabel('|e| [rad]'); ax[2].set_ylabel('applied torque [N m]')
    ax[1].axhline(1e-3, color='r', lw=0.8); ax[2].set_xlabel('t [s]'); ax[0].legend(fontsize=7, ncol=4)
    fig.suptitle(f'{md["model_id"]} {md["run_id"]} ({md["kind"]}) pass={md["pass"]}' + (' DIAGNOSTIC' if md['diagnostic'] else ''))
    fig.tight_layout(); fig.savefig(path, dpi=80); plt.close(fig)


class NoBiasController:
    """Ablation wrapper: the same controller with c(q, dq) removed (gravity/Coriolis not compensated) and ki = 0,
    i.e. a PD + inertia-scaled law that must sag under gravity."""
    def __init__(self, c):
        self.c = c
        c.ki = np.zeros_like(c.ki)
        orig = c.dynamics_terms
        def dt(qpos, qvel):
            M, cc, p = orig(qpos, qvel); return M, np.zeros_like(cc), p
        c.dynamics_terms = dt
    def __getattr__(self, k):
        return getattr(self.c, k)


def main(ids):
    for mid in ids:
        mjcf = os.path.join(OUT, 'stage2', 'models', mid, f'{mid}.xml')
        cfgp = os.path.join(OUT, 'stage2', 'config', f'{mid}.controller.json')
        rob = dict(ee_body={'ur5e': 'tool0', 'fr3': 'fr3_hand_tcp'}[mid])
        vmax = np.array({'ur5e': [np.pi] * 6, 'fr3': [2.62, 2.62, 2.62, 2.62, 5.26, 4.18, 5.26]}[mid])
        rdir = os.path.join(OUT, 'stage2', 'results', mid)
        for e in os.listdir(rdir) if os.path.isdir(rdir) else []:
            if os.path.isdir(os.path.join(rdir, e)) and not e.startswith('fk'):
                shutil.rmtree(os.path.join(rdir, e))
        for run in RUNS[mid]:
            run = dict(run, model_id=mid)
            c = make_controller(mjcf, cfgp); m = c.model
            lim = np.array(c.torque_limit)
            extra = {}
            if run['kind'] == 'hold':
                ref = HoldTrajectory(run['target']); T = run['T']; q0 = np.array(run['target']) + np.array(run['offset'])
            else:
                run['durations'] = segment_durations(run['waypoints'], vmax, 0.5 * 0.8)
                ref = QuinticTrajectory(run['waypoints'], run['durations']); T = ref.duration + 1.0; q0 = np.array(run['waypoints'][0])
                extra['reference_check'] = check_reference(m, c, ref, ref.duration, vmax, lim)
            ctl = c
            if run.get('ablation') == 'no_bias':
                NoBiasController(c); extra['notes'] = 'DIAGNOSTIC ablation: c(q,dq)=qfrc_bias removed from the law and ki = 0 (not a validation run)'
            L, warnings = run_closed_loop(m, ctl, ref, T, q0, ee_body=rob['ee_body'])
            extra['warnings'] = warnings
            md = metrics(L, run, c, extra)
            rd = os.path.join(OUT, 'stage2', 'results', mid, run['run_id']); os.makedirs(rd, exist_ok=True)
            np.savez(os.path.join(rd, 'timeseries.npz'), **{k: L[k] for k in ('t', 'q_ref', 'dq_ref', 'ddq_ref', 'q', 'dq', 'tau_requested',
                     'tau_applied', 'ctrl', 'qfrc_actuator', 'ee_pos', 'ee_pos_ref', 'ncon')})
            json.dump(md, open(os.path.join(rd, 'metrics.json'), 'w'), indent=1)
            plot(L, md, os.path.join(rd, 'plot.png'), c.joint_names)
            a = md['aggregate']
            print(f'{mid:5s} {run["run_id"]:26s} pass={md["pass"]!s:5s} diag={md["diagnostic"]!s:5s} rms={a["rms_error_rad"]:.2e} '
                  f'max={a["max_abs_error_rad"]:.2e} final={a["final_error_rad"]:.2e} sat={a["saturation_fraction"]:.3f} '
                  f'settle={a["settling_time_s"]} ncon={a["contact_ticks"]} {md["failures"]}')


if __name__ == '__main__':
    main(['ur5e', 'fr3'])
