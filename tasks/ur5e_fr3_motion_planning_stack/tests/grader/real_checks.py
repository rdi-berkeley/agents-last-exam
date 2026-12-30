"""Stage 2 checks: identification of the emulated robot and the closed loop on the hidden true plant.

Hidden data (reference/hidden/): stage2_real.json, true_plant/<rid>.{json,xml}, heldout/<rid>/*.npz.
Called from mj_checks.stage2 with its helpers (RemoteController, ArmMap, schema_ok, jload, assert_safe_mjcf).
"""
import copy
import glob
import json
import math
import os

import mujoco
import numpy as np

import realcell
from common import CandidateFailure, EvaluationError, raise_evaluation_error, required_json
from identification_contract import IdentificationResults, end_effector_frame, validate_identification
from numeric_quality import aggressive_quality, combined_quality, residual_quality
from payload_quality import common_drive_scale, gravity_error, gravity_reference

SAT_GRACE_S = 0.5      # saturation is counted from this time on (start transient of offset holds)


def _rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def _load_ident(out, rid, X, h):
    p = os.path.join(out, 'stage2', 'identification', f'{rid}.json')
    ident = h.jload(p)
    ok, why = h.schema_ok(ident, 'identification', h.schema_dir)
    if not ok:
        raise CandidateFailure(f'{p}: {why}')
    if ident['joint_names'] != X['arm_joints']:
        raise CandidateFailure(f'{p}: joint_names differ from the arm joints {X["arm_joints"]}')
    mj = os.path.realpath(os.path.join(out, ident['identified_mjcf']))
    if not mj.startswith(os.path.realpath(out) + os.sep):
        raise CandidateFailure('identified_mjcf must be inside OUT')
    h.assert_safe_mjcf(mj, h.sb.uid, h.sb.gid)
    m = h.candidate_model(mj)
    nominal_path = os.path.join(out, 'stage2', 'models', rid, f'{rid}.xml')
    h.assert_safe_mjcf(nominal_path, h.sb.uid, h.sb.gid)
    nominal = h.candidate_model(nominal_path)
    if ident['model_id'] != rid:
        raise CandidateFailure('identification model_id differs from selected robot')
    info = h.jload(os.path.join(out, 'stage2', 'models', rid, 'model_info.json'))
    ok, why = h.schema_ok(info, 'model_info', h.schema_dir)
    if not ok:
        raise CandidateFailure(f'model_info: {why}')
    if not isinstance(h.fk_cases, list) or not h.fk_cases:
        raise EvaluationError(f'Required {rid} FK reference cases are missing')
    for label, model in (('nominal', nominal), ('identified', m)):
        data = mujoco.MjData(model)
        frames = h.model_frames(model, data, info)
        if any(frame is None for frame in frames):
            raise CandidateFailure(f'{label}: model_info end-effector/base mapping is absent from MJCF')
        mapping = _ArmMapLite(model, X['arm_joints'])
        value, detail = h.fk_measurements(model, data, mapping.qadr, frames, h.fk_cases)
        if value != 1:
            raise CandidateFailure(f'{label}: model_info end-effector mapping differs from public FK: {detail}')
    consistency = validate_identification(ident, h.candidate_model(mj, preserve_bodies=True),
                            h.candidate_model(nominal_path, preserve_bodies=True), X['arm_joints'],
                            'tool0' if rid == 'ur5e' else 'fr3_hand_tcp',
                            *end_effector_frame(info))
    return ident, mj, m, consistency['issues']


def id_checks(R, tag, ident, X, truth, payload_error):
    tol = X['id_tolerance']
    p, t = ident['payload'], truth['payload']
    if p.get('frame') != t['frame']:
        R.add(f'{tag}.id_payload', 2, 0, f'payload frame {p.get("frame")!r} (expected {t["frame"]!r})', success=False)
    else:
        quality, success = residual_quality(payload_error, 1.0)
        R.add(f'{tag}.id_payload', 2, quality,
              f'common-scale-normalized mass/first-moment gravity residual {payload_error:.6g} tolerance envelopes; '
              f'envelope scales: load mass {100 * tol["payload_mass_rel"]:.4g}%, COM {1000 * tol["payload_com_m"]:.4g} mm; '
              f'64 fixed configurations; accuracy_success={success}; zero at twice the envelope', success=success)
    n = len(X['arm_joints'])
    candidate_scale = common_drive_scale(ident['torque_scale'], n, CandidateFailure)
    reference_scale = common_drive_scale(truth['torque_scale'], n, EvaluationError)
    outcomes = [combined_quality([_rel(ident['coulomb'][index] / candidate_scale,
                                       truth['coulomb'][index] / reference_scale),
                                  _rel(ident['viscous'][index] / candidate_scale,
                                       truth['viscous'][index] / reference_scale)],
                                 [tol['coulomb_rel'], tol['viscous_rel']]) for index in range(n)]
    R.add(f'{tag}.id_friction', 2, sum(value for value, success in outcomes) / n,
          f'Common-scale-normalized friction per-joint (quality, accuracy_success): {outcomes}; Coulomb tolerance {tol["coulomb_rel"]}; '
          f'viscous tolerance {tol["viscous_rel"]}; zero at twice each tolerance',
          success=all(success for value, success in outcomes))
    dtol = int(X.get('delay_tol_ticks', 0))     # v4: the drive lag makes the integer delay ambiguous by about a tick
    quality, success = residual_quality(abs(int(ident['delay_ticks']) - int(truth['delay_ticks'])), dtol,
                                        decay_span=max(2, dtol))
    R.add(f'{tag}.id_delay', 0.5, quality,
          f'delay {ident["delay_ticks"]} ticks (true {truth["delay_ticks"]}, tolerance {dtol}); '
          f'accuracy_success={success}; zero at error {dtol + max(2, dtol)} ticks', success=success)


def load_heldout(heldout_dir, joints):
    files = sorted(glob.glob(os.path.join(heldout_dir, 'excite_*.npz')))
    if not files:
        raise EvaluationError(f'No required held-out excitation recordings in {heldout_dir}')
    recordings = []
    for path in files:
        try:
            with np.load(path, allow_pickle=False) as archive:
                arrays = tuple(archive[key].astype(float) for key in ('q_true', 'dq_true', 'ddq_true', 'tau_cmd'))
            shape = arrays[0].shape
            if len(shape) != 2 or shape[0] <= 100 or shape[1] != joints or any(
                    array.shape != shape or not np.isfinite(array).all() for array in arrays):
                raise ValueError('invalid recording dimensions, length or nonfinite values')
        except (OSError, ValueError, KeyError, EOFError) as error:
            raise EvaluationError(f'Invalid required recording {path}: {error}') from error
        recordings.append(arrays)
    return recordings


def prediction(m, ident, X, heldout_dir, tag, R, recordings=None):
    """MuJoCo inverse dynamics of the identified MJCF (its armature, damping, frictionloss = dry friction constraint,
    payload, actuator gear = torque constant) on hidden held-out recordings (true kinematics), shifted by the identified
    delay -> predicted commanded torque; NRMSE per joint against the recorded command. The true plant scores <= 2%."""
    arm = X['arm_joints']
    amap = _ArmMapLite(m, arm)
    d = mujoco.MjData(m)
    m2, d2 = m, d
    D = int(ident['delay_ticks'])
    worst = np.zeros(len(arm))
    # excitation recordings only: in a single-joint sweep the other joints sit in stiction with almost no torque
    # variation, where a normalized error is meaningless
    if recordings is None:
        recordings = load_heldout(heldout_dir, len(arm))
    for q, dq, ddq, cmd in recordings:
        N = len(q)
        if D < 0 or max(D, 50) >= N - 50:
            R.add(f'{tag}.id_prediction', 3, 0, 'Identified delay leaves no evaluable samples', success=False)
            return
        ks = np.arange(max(D, 50), N - 50)
        P = np.zeros((len(ks), len(arm)))
        for i, k in enumerate(ks):
            d2.qpos[:] = 0; d2.qvel[:] = 0; d2.qacc[:] = 0
            d2.qpos[amap.qadr], d2.qvel[amap.vadr], d2.qacc[amap.vadr] = q[k], dq[k], ddq[k]
            mujoco.mj_inverse(m2, d2)
            P[i] = d2.qfrc_inverse[amap.vadr] / amap.scale     # MuJoCo inverse dynamics incl. the MJCF's dry friction
        meas = cmd[ks - D]
        e = np.sqrt(np.mean((P - meas) ** 2, 0)) / (np.std(meas, 0) + 1e-9)
        worst = np.maximum(worst, e)
    thr = np.asarray(X['prediction_nrmse'], float)      # scalar (v2) or per joint (v4, calibrated on the plant)
    outcomes = [residual_quality(error, tolerance) for error, tolerance in zip(worst, np.broadcast_to(thr, worst.shape))]
    R.add(f'{tag}.id_prediction', 3, float(np.mean([value for value, success in outcomes])),
          f'{len(recordings)} held-out excitation recordings; worst NRMSE per joint {np.round(worst, 3).tolist()} '
          f'(tolerance {np.round(thr, 3).tolist() if thr.ndim else float(thr)}); '
          f'accuracy_success={all(success for value, success in outcomes)}; zero at twice each tolerance',
          success=all(success for value, success in outcomes))


class _ArmMapLite:
    def __init__(self, m, names):
        jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in names]
        if min(jid) < 0:
            raise CandidateFailure('identified MJCF lacks arm joints')
        self.qadr = np.array([m.jnt_qposadr[j] for j in jid])
        self.vadr = np.array([m.jnt_dofadr[j] for j in jid])
        act = []
        for j in jid:
            a = [i for i in range(m.nu) if m.actuator_trnid[i, 0] == j and m.actuator_trntype[i] == mujoco.mjtTrn.mjTRN_JOINT]
            if len(a) != 1:
                raise CandidateFailure('identified MJCF must have exactly one joint actuator per arm joint')
            act.append(a[0])
        self.act = np.array(act)
        self.scale = m.actuator_gear[self.act, 0] * m.actuator_gainprm[self.act, 0]


def _no_frictionloss(m):
    """Copy of the model without joint frictionloss (the identified Coulomb friction enters the prediction explicitly,
    as a smooth tanh term, instead of MuJoCo's soft dry-friction constraint)."""
    m2 = copy.copy(m)
    m2.dof_frictionloss[:] = 0
    return m2


def real_loop(rc, amap, m_agent, robot, ref_at, q0, T, noise_seed):
    """The evaluator-owned closed loop on the TRUE plant: measured (noisy, quantized, filtered) state in, ctrl out;
    the drive applies ctrl[a] as commanded joint torque [N*m] with its delay, torque constant and saturation."""
    robot.rng = np.random.default_rng(noise_seed)
    robot.reset(q0)
    rc.reset()
    N = int(round(T / realcell.CONTROL_PERIOD))
    n = robot.n
    E = np.zeros((N, n)); tt = np.zeros(N)
    sat, ncon, fails = 0, 0, []
    done = 0                       # ticks actually run (a run that aborts early returns only those)
    for k in range(N):
        done = k + 1
        t = k * realcell.CONTROL_PERIOD
        qm, dqm = robot.measure()
        qt, _ = robot.true_state()
        qr, dqr, ddqr = ref_at(t)
        E[k] = qr - qt; tt[k] = t
        qpos = np.zeros(m_agent.nq); qvel = np.zeros(m_agent.nv)
        qpos[amap.qadr], qvel[amap.vadr] = qm, dqm
        u, mut = rc.compute(t, qpos, qvel, qr, dqr, ddqr)
        if mut:
            fails.append('compute() modified its inputs'); break
        if u.shape != (m_agent.nu,) or not np.all(np.isfinite(u)):
            fails.append(f'tick {k}: ctrl not finite / wrong length'); break
        cmd = u[amap.act]
        if t >= SAT_GRACE_S:      # a hold starting 0.1 rad off target may saturate briefly: count only after the transient
            sat += bool(np.any(np.abs(cmd * robot.scale) > robot.limit * (1 + 1e-6)))
        _, nc = robot.step(cmd)
        ncon += nc > 0
        if not np.all(np.isfinite(robot.true_state()[0])) or np.max(np.abs(E[k])) > 1.0:
            fails.append(f'tick {k}: unstable (|e| > 1 rad or non-finite)'); break
    if ncon:
        fails.append(f'contact during {ncon} ticks')
    n_after = max(1, int(np.sum(tt >= SAT_GRACE_S)))
    if sat / n_after > 0.01:
        fails.append(f'torque saturation during {100 * sat / n_after:.1f}% of the ticks after t = {SAT_GRACE_S} s')
    return dict(t=tt[:done], e=E[:done], sat=sat / N, ticks=done, ticks_planned=N), fails


def stage2_real(R, out, X, rid, h):
    """All v2 checks of one robot. X = stage2_real['robots'][rid]; h = helper namespace."""
    tag = f'S2.{rid}'
    hid = h.hidden_dir
    names = ['id_payload', 'id_friction', 'id_delay', 'id_prediction', 'real_hold', 'real_track', 'real_track_fast',
             'real_track_hard']
    W = {'id_payload': 2, 'id_friction': 2, 'id_delay': 0.5, 'id_prediction': 3,
         'real_hold': 2, 'real_track': 3, 'real_track_fast': 3, 'real_track_hard': 5}
    for collection in ('arm_joints', 'holds', 'tracks', 'fast_tracks', 'hard_tracks'):
        if not isinstance(X.get(collection), list) or not X[collection]:
            raise EvaluationError(f'Required {rid} reference collection is empty or invalid: {collection}')
    truth = required_json(os.path.join(hid, 'true_plant', f'{rid}.json'))
    reference = gravity_reference(os.path.join(hid, 'true_plant', f'{rid}.xml'), X['arm_joints'],
                                   truth['payload'], X['id_tolerance'], truth['torque_scale'])
    recordings = load_heldout(os.path.join(hid, 'heldout', rid), len(X['arm_joints']))
    try:
        ident, mj, m, consistency = _load_ident(out, rid, X, h)
        mapping = _ArmMapLite(m, X['arm_joints'])
        payload_error = gravity_error(m, X['arm_joints'], reference, mapping.scale)
    except Exception as e:  # noqa: BLE001
        raise_evaluation_error(e)
        for c in names:
            R.add(f'{tag}.{c}', W[c], 0, f'identification unavailable: {e}', success=False)
        return
    identification_results = IdentificationResults(R, consistency)
    id_checks(identification_results, tag, ident, X, truth, payload_error)
    prediction(m, ident, X, os.path.join(hid, 'heldout', rid), tag, identification_results, recordings)
    # ---------------- closed loop on the true plant with the submission's controller and identified model
    cfgp = os.path.join(out, 'stage2', 'config', f'{rid}.controller.json')
    real = names[4:]
    try:
        cfg = h.jload(cfgp)
        ok, why = h.schema_ok(cfg, 'controller_config', h.schema_dir)
        if not ok:
            raise CandidateFailure(why)
        if cfg['joint_names'] != X['arm_joints']:
            raise CandidateFailure('controller joint_names differ from the arm joints')
        if not np.isfinite(float(cfg['control_period_s'])) or abs(float(cfg['control_period_s']) - realcell.CONTROL_PERIOD) > 1e-12:
            raise CandidateFailure(f'control_period_s must be the hardware period {realcell.CONTROL_PERIOD}')
        amap = _ArmMapLite(m, X['arm_joints'])
    except Exception as e:  # noqa: BLE001
        raise_evaluation_error(e)
        for c in real:
            R.add(f'{tag}.{c}', W[c], 0, f'controller unavailable: {e}', success=False)
        return
    try:
        rc = h.RemoteController(h.sb, h.venv_py, os.path.join(out, 'api'), mj, cfgp, os.path.join(h.work, f'{rid}_real_ctrl.log'))
    except CandidateFailure as error:
        for criterion in real:
            R.add(f'{tag}.{criterion}', W[criterion], 0, f'controller unavailable: {error}', success=False)
        return
    plant = open(os.path.join(hid, 'true_plant', f'{rid}.xml')).read().replace(
        f'../ref_models/{rid}/meshes', os.path.join(hid, 'ref_models', rid, 'meshes'))
    robot = realcell.RealRobot(plant, truth, noise_seed=0)
    thr = X['thresholds']
    results, gate = {}, []
    try:
        hs, notes = [], []
        for i, c in enumerate(X['holds']):
            g = np.asarray(c['target'], float)
            res, fails = real_loop(rc, amap, m, robot, lambda t: (g, np.zeros(len(g)), np.zeros(len(g))), np.asarray(c['q0']),
                                   c['duration'], 1000 + i)
            win = res['e'][res['t'] >= 2.0 - 1e-9]
            late = float(np.max(np.abs(win))) if win.size and not fails else float('inf')
            gate += fails
            tol = float(c.get('tol', {}).get('hold_late_rad', thr['hold_late_rad']))     # v4: per-case band
            hs.append(combined_quality([late], [tol], gated=bool(fails) or res['ticks'] != res['ticks_planned']))
            notes.append(f"{c['name']}: max|e| after 2 s {late:.2e} (tol {tol:.1e}); quality={hs[-1][0]:.6f}; "
                         f"accuracy_success={hs[-1][1]}{'; ' + '; '.join(fails) if fails else ''}")
        results['real_hold'] = (sum(value for value, success in hs) / len(hs), ' | '.join(notes),
                                all(success for value, success in hs))
        for key, cases, rk in (('real_track', X['tracks'], 'track'), ('real_track_fast', X['fast_tracks'], 'fast')):
            ok_, notes = [], []
            for i, c in enumerate(cases):
                path = realcell.QuinticPath(c['waypoints'], c['durations'], c['hold_after'])
                res, fails = real_loop(rc, amap, m, robot, path.sample, np.asarray(c['waypoints'][0]), path.duration, 2000 + i)
                e = res['e']
                if not e.size:
                    e = np.full((1, robot.n), np.inf)
                rms, mx, fin = (float(np.max(np.sqrt(np.mean(e ** 2, 0)))), float(np.max(np.abs(e))), float(np.max(np.abs(e[-1]))))
                gate += fails
                ct = c.get('tol', {})                                   # v4: per-case band
                t_rms, t_max, t_fin = (float(ct.get(k, thr[f'{rk}_{k}'])) for k in ('rms_rad', 'max_rad', 'final_rad'))
                ok_.append(combined_quality([rms, mx, fin], [t_rms, t_max, t_fin],
                                             gated=bool(fails) or res['ticks'] != res['ticks_planned']))
                notes.append(f"{c['name']}: rms {rms:.2e} max {mx:.2e} final {fin:.2e} (tol {t_rms:.1e}/{t_max:.1e}/{t_fin:.1e})"
                             f"; quality={ok_[-1][0]:.6f}; accuracy_success={ok_[-1][1]}{'; ' + '; '.join(fails) if fails else ''}")
            results[key] = (sum(value for value, success in ok_) / len(ok_), ' | '.join(notes),
                            all(success for value, success in ok_))
        # v4: aggressive tracking, scored continuously against the hidden target error of each case:
        # per case (target_rms / rms)^2 clamped to [0, 1]; the check is the mean over the cases.
        vals, notes = [], []
        for i, c in enumerate(X.get('hard_tracks', [])):
            path = realcell.QuinticPath(c['waypoints'], c['durations'], c['hold_after'])
            res, fails = real_loop(rc, amap, m, robot, path.sample, np.asarray(c['waypoints'][0]), path.duration, 3000 + i)
            e = res['e']
            rms = float(np.max(np.sqrt(np.mean(e ** 2, 0)))) if len(e) else float('inf')
            gate += fails
            v, success = aggressive_quality(rms, c['target_rms_rad'],
                                             gated=bool(fails) or res['ticks'] != res['ticks_planned'])
            vals.append((v, success))
            notes.append(f"{c['name']}: rms {rms:.2e} (target {c['target_rms_rad']:.2e}) -> {v:.2f}"
                         f"; accuracy_success={success}{'; ' + '; '.join(fails) if fails else ''}")
        if vals:
            results['real_track_hard'] = (float(np.mean([value for value, success in vals])), ' | '.join(notes),
                                         all(success for value, success in vals))
    except CandidateFailure as e:
        for c in real:
            if c not in results:
                results[c] = (0.0, f'closed loop failed: {e}', False)
    finally:
        rc.close()
    for c in real:
        v, why, success = results.get(c, (0.0, 'not run', False))
        if gate:
            v, why, success = 0.0, f'GATE (stability/saturation/contact): {gate[0]} || {why}', False
        R.add(f'{tag}.{c}', W[c], v, why, success=success)
