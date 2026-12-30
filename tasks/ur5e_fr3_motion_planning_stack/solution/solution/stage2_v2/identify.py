#!/usr/bin/env python3
"""Reference identification for ale_rmp v2 (task venv: numpy, scipy, mujoco).

    identify.py <rid> <published_mjcf> <hardware_logs/<rid>> <out_dir>

Model (per joint j, at every control tick t, with the applied torque = s_j * tau_cmd_j(t - d)):
    s_j tau_cmd_j(t - d) = sum_b Y_jb(q, dq, ddq) pi_b + a_j ddq_j + v_j dq_j + c_j tanh(dq_j / v_eps)
pi_b = [m, m c, I_origin] (10 numbers) of every moving rigid body group b (a jointed body + its welded children),
expressed in the group's root body frame; the end-effector group absorbs the payload. Columns Y_b come from MuJoCo
inverse dynamics (linear in pi) evaluated on a basis of 10 parameter sets. With s_j = 1 + sigma_j the model is linear in
(pi, a, v, c, sigma). Ridge prior towards the published parameters (weak on links, none on the end-effector group,
friction, armature, sigma); the delay d is chosen by the smallest residual. q, dq, ddq: zero-phase low-pass filtering of
the encoder signal (Butterworth, 8 Hz) and central differences.

Outputs: <out_dir>/<rid>_identified.xml (published MJCF + payload body + armature/damping/frictionloss + actuator gain = s),
<out_dir>/<rid>_identification.json (all estimates + fit statistics on the validation recordings)."""
import glob
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

import numpy as np
import mujoco
from scipy.signal import butter, filtfilt

DT = 0.002
V_EPS = 0.01
V_SLIDE = 0.03      # rad/s: samples slower than this are not used for that joint's equation (0.15 removes the reversals
                    # that make the UR5e rotor inertias observable: elbow armature 10x too low -> unstable on the real robot)
EE = {'ur5e': 'tool0', 'fr3': 'fr3_hand_tcp'}
ARM = {'ur5e': ['shoulder_pan_joint', 'shoulder_lift_joint', 'elbow_joint', 'wrist_1_joint', 'wrist_2_joint', 'wrist_3_joint'],
       'fr3': [f'fr3_joint{i}' for i in range(1, 8)]}


# ---------------------------------------------------------------- inertial parameter algebra
def quat2mat(q):
    R = np.zeros(9)
    mujoco.mju_quat2Mat(R, np.asarray(q, float))
    return R.reshape(3, 3)


def pi_of(mass, ipos, inertia_diag, iquat):
    """pi = [m, m c, Ixx, Iyy, Izz, Ixy, Ixz, Iyz] with I about the body frame origin."""
    c = np.asarray(ipos, float)
    R = quat2mat(iquat)
    Ic = R @ np.diag(inertia_diag) @ R.T
    Io = Ic + mass * (c @ c * np.eye(3) - np.outer(c, c))
    return np.array([mass, *(mass * c), Io[0, 0], Io[1, 1], Io[2, 2], Io[0, 1], Io[0, 2], Io[1, 2]])


def phys_of(pi):
    """pi -> (mass, com, inertia about com 3x3)."""
    m = pi[0]
    c = pi[1:4] / m if m > 1e-9 else np.zeros(3)
    Io = np.array([[pi[4], pi[7], pi[8]], [pi[7], pi[5], pi[9]], [pi[8], pi[9], pi[6]]])
    Ic = Io - m * (c @ c * np.eye(3) - np.outer(c, c))
    return m, c, Ic


BASIS = []
for k in range(10):
    if k == 0:
        BASIS.append((1.0, [0, 0, 0], [0, 0, 0], [1, 0, 0, 0]))
    elif k <= 3:
        e = [0, 0, 0]; e[k - 1] = 1.0
        BASIS.append((1.0, e, [0, 0, 0], [1, 0, 0, 0]))
    elif k <= 6:
        e = [0, 0, 0]; e[k - 4] = 1.0
        BASIS.append((0.0, [0, 0, 0], e, [1, 0, 0, 0]))
    else:
        ax = [[0, 0, 1], [0, 1, 0], [1, 0, 0]][k - 7]
        h = math.pi / 8
        BASIS.append((0.0, [0, 0, 0], [1.0, 0.3, 0.0], [math.cos(h)] + [math.sin(h) * a for a in ax]))
PI_BASIS = np.array([pi_of(*b) for b in BASIS]).T            # 10 x 10
assert np.linalg.matrix_rank(PI_BASIS) == 10
PI_BASIS_INV = np.linalg.inv(PI_BASIS)


class Regressor:
    def __init__(self, xml_path, rid):
        self.m = mujoco.MjModel.from_xml_path(xml_path)
        self.d = mujoco.MjData(self.m)
        m = self.m
        jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in ARM[rid]]
        self.qa = np.array([m.jnt_qposadr[j] for j in jid]); self.va = np.array([m.jnt_dofadr[j] for j in jid])
        # moving groups: jointed bodies; members: bodies whose weld root is that body
        self.groups = [int(m.jnt_bodyid[j]) for j in jid]
        self.members = {g: [b for b in range(m.nbody) if m.body_weldid[b] == g] for g in self.groups}
        # published pi of each group (expressed in the group root frame)
        dd = mujoco.MjData(m); mujoco.mj_kinematics(m, dd)
        self.pi_pub = {}
        for g in self.groups:
            Rg, pg = dd.xmat[g].reshape(3, 3), dd.xpos[g]
            tot = np.zeros(10)
            for b in self.members[g]:
                if m.body_mass[b] <= 0:
                    continue
                Rb, pb = dd.xmat[b].reshape(3, 3), dd.xpos[b]
                Rrel, prel = Rg.T @ Rb, Rg.T @ (pb - pg)
                c = prel + Rrel @ m.body_ipos[b]
                Ri = Rrel @ quat2mat(m.body_iquat[b])
                Ic = Ri @ np.diag(m.body_inertia[b]) @ Ri.T
                mb = m.body_mass[b]
                Io = Ic + mb * (c @ c * np.eye(3) - np.outer(c, c))
                tot += np.array([mb, *(mb * c), Io[0, 0], Io[1, 1], Io[2, 2], Io[0, 1], Io[0, 2], Io[1, 2]])
            self.pi_pub[g] = tot
        self.saved = (m.body_mass.copy(), m.body_ipos.copy(), m.body_inertia.copy(), m.body_iquat.copy(),
                      m.dof_armature.copy(), m.dof_damping.copy())
        m.dof_armature[:] = 0; m.dof_damping[:] = 0
        # rigid-body regressor only: no joint dry friction, limits or contacts in mj_inverse
        m.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_CONSTRAINT)
        self.n = len(jid)

    def rows(self, q, dq, ddq):
        """Y (n x 10*G) at one sample."""
        m, d = self.m, self.d
        Y = np.zeros((self.n, 10 * len(self.groups)))
        for gi, g in enumerate(self.groups):
            m.body_mass[:] = 0; m.body_inertia[:] = 0
            T = np.zeros((self.n, 10))
            for k, (mass, ipos, idiag, iq) in enumerate(BASIS):
                m.body_mass[g] = mass; m.body_ipos[g] = ipos; m.body_inertia[g] = idiag; m.body_iquat[g] = iq
                d.qpos[:] = 0; d.qvel[:] = 0; d.qacc[:] = 0
                d.qpos[self.qa], d.qvel[self.va], d.qacc[self.va] = q, dq, ddq
                mujoco.mj_inverse(m, d)
                T[:, k] = d.qfrc_inverse[self.va]
            Y[:, 10 * gi:10 * gi + 10] = T @ PI_BASIS_INV
        m.body_mass[:], m.body_ipos[:], m.body_inertia[:], m.body_iquat[:] = self.saved[:4]
        return Y


def load(path):
    z = np.load(path)
    return {k: z[k].astype(float) for k in z.files}


def kinematics(R, fc=8.0):
    b, a = butter(4, fc / (0.5 / DT))
    q = filtfilt(b, a, R['q_meas'], axis=0)
    dq = np.gradient(q, DT, axis=0)
    ddq = np.gradient(dq, DT, axis=0)
    return q, dq, ddq


def lag_filter(tau, tau_lag):
    """Causal first-order drive model: the torque the drive applies for a commanded sequence (tau_lag = 0: identity)."""
    if tau_lag <= 0:
        return np.asarray(tau, float)
    a = 1.0 - math.exp(-DT / tau_lag)
    out = np.zeros_like(tau, dtype=float); acc = np.array(tau[0], float)
    for k in range(len(tau)):
        acc = acc + a * (tau[k] - acc); out[k] = acc
    return out


def build(rec, files, delay, stride=4, trim=100, tau_lag=0.0):
    blocks = []
    for f in files:
        R = load(f)
        q, dq, ddq = kinematics(R)
        tau = lag_filter(R['tau_cmd'], tau_lag)
        N = len(q)
        idx = np.arange(trim + delay, N - trim, stride)
        Ys, Ts, Qd, Qdd, Tc = [], [], [], [], []
        for i in idx:
            Ys.append(rec.rows(q[i], dq[i], ddq[i]))
        blocks.append(dict(Y=np.array(Ys), dq=dq[idx], ddq=ddq[idx], tau=tau[idx - delay], file=os.path.basename(f)))
    return blocks


def design(rec, blocks):
    n, G = rec.n, len(rec.groups)
    npi = 10 * G
    A_rows, b_rows, w_rows = [], [], []
    for B in blocks:
        for j in range(n):
            # dry friction is only modelled while the joint slides: near zero velocity MuJoCo's (and a real joint's)
            # friction force is anything in [-Fc, Fc], so those samples are excluded from joint j's equation
            sl = np.abs(B['dq'][:, j]) > V_SLIDE
            S = int(sl.sum())
            A = np.zeros((S, npi + 4 * n))
            A[:, :npi] = B['Y'][sl, j, :]
            A[:, npi + j] = B['ddq'][sl, j]                        # armature
            A[:, npi + n + j] = B['dq'][sl, j]                     # viscous
            A[:, npi + 2 * n + j] = np.sign(B['dq'][sl, j])        # Coulomb
            A[:, npi + 3 * n + j] = -B['tau'][sl, j]               # sigma (fixed at 0 by its prior)
            A_rows.append(A); b_rows.append(B['tau'][sl, j]); w_rows.append(np.full(S, j))
    return np.vstack(A_rows), np.concatenate(b_rows), np.concatenate(w_rows)


def solve(rec, A, b, jrow, prior_scale=0.05, sigma_std=0.03, resid=0.04):
    """MAP estimate: row-normalized least squares + Gaussian priors. Links: published parameters with a relative std of
    prior_scale (floor 2% of the link mass scale); end-effector group (payload), armature, friction: uninformative;
    torque-scale deviations sigma: N(0, sigma_std^2). resid = expected normalized residual std."""
    n, G = rec.n, len(rec.groups)
    npi = 10 * G
    w = np.zeros(len(b))
    for j in range(n):
        w[jrow == j] = 1.0 / (np.std(b[jrow == j]) + 1e-3)
    Aw, bw = A * w[:, None], b * w
    theta0 = np.zeros(A.shape[1])
    prec = np.full(A.shape[1], 1e-8)                       # ~uninformative
    for gi, g in enumerate(rec.groups):
        p0 = rec.pi_pub[g]
        theta0[10 * gi:10 * gi + 10] = p0
        if gi < G - 1:
            mscale = max(p0[0], 1e-3)
            floor = np.array([0.02 * mscale] + [0.02 * mscale * 0.05] * 3 + [0.02 * mscale * 0.01] * 6)
            std = np.maximum(prior_scale * np.abs(p0), floor)
            prec[10 * gi:10 * gi + 10] = 1.0 / std ** 2
    prec[npi + 3 * n:] = 1e12      # torque scale fixed at 1: (s, theta) and (a s, a theta) explain the data equally well
    AtA = Aw.T @ Aw + resid ** 2 * np.diag(prec)
    Atb = Aw.T @ bw + resid ** 2 * prec * theta0
    theta = np.linalg.solve(AtA, Atb)
    res = Aw @ theta - bw
    return theta, float(np.sqrt(np.mean(res ** 2)))


def nearest_physical(m, c, Ic):
    Ic = 0.5 * (Ic + Ic.T)
    w, V = np.linalg.eigh(Ic)
    w = np.maximum(w, 1e-5 * max(m, 1e-3))
    # triangle inequality
    for _ in range(5):
        for i in range(3):
            o = [k for k in range(3) if k != i]
            w[i] = min(w[i], 0.98 * (w[o[0]] + w[o[1]]))
    return max(m, 1e-4), c, V @ np.diag(w) @ V.T


def write_identified(rid, pub_xml, rec, theta, delay, out_xml, use_links):
    m = rec.m
    n, G = rec.n, len(rec.groups)
    npi = 10 * G
    tree = ET.parse(pub_xml); root = tree.getroot()
    base = os.path.dirname(os.path.abspath(pub_xml))
    comp = root.find('compiler'); comp.set('meshdir', os.path.join(base, comp.get('meshdir', '.')))
    bodies = {b.get('name'): b for b in root.iter('body')}
    dd = mujoco.MjData(m); mujoco.mj_kinematics(m, dd)
    ee = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, EE[rid])
    report = {}
    for gi, g in enumerate(rec.groups):
        dpi = theta[10 * gi:10 * gi + 10] - rec.pi_pub[g]
        last = gi == G - 1
        if not last and not use_links:
            continue
        # deviation expressed as an extra body welded to the group root (last group: the payload, in the EE frame)
        gname = m.body(g).name
        mm, c, Ic = phys_of(dpi) if abs(dpi[0]) > 1e-6 else (0.0, np.zeros(3), np.zeros((3, 3)))
        if last:
            Rg, pg = dd.xmat[g].reshape(3, 3), dd.xpos[g]
            Re, pe = dd.xmat[ee].reshape(3, 3), dd.xpos[ee]
            Rge, pge = Rg.T @ Re, Rg.T @ (pe - pg)          # EE frame in the group frame
            c_ee = Rge.T @ (c - pge); I_ee = Rge.T @ Ic @ Rge
            mm, c_ee, I_ee = nearest_physical(mm, c_ee, I_ee)
            report['payload'] = dict(mass=float(mm), com=c_ee.tolist(),
                                     inertia_com=[I_ee[0, 0], I_ee[1, 1], I_ee[2, 2], I_ee[0, 1], I_ee[0, 2], I_ee[1, 2]], frame=EE[rid])
            pb = ET.SubElement(bodies[EE[rid]], 'body', {'name': 'payload'})
            ET.SubElement(pb, 'inertial', {'pos': ' '.join(map(repr, map(float, c_ee))), 'mass': repr(float(mm)),
                                           'fullinertia': ' '.join(repr(float(x)) for x in report['payload']['inertia_com'])})
        elif mm > 1e-4:
            mm, c, Ic = nearest_physical(mm, c, Ic)
            pb = ET.SubElement(bodies[gname], 'body', {'name': f'{gname}_correction'})
            ET.SubElement(pb, 'inertial', {'pos': ' '.join(map(repr, map(float, c))), 'mass': repr(float(mm)),
                                           'fullinertia': ' '.join(repr(float(x)) for x in [Ic[0, 0], Ic[1, 1], Ic[2, 2], Ic[0, 1], Ic[0, 2], Ic[1, 2]])})
    arm = theta[npi:npi + n]; vis = theta[npi + n:npi + 2 * n]; cou = theta[npi + 2 * n:npi + 3 * n]; sig = theta[npi + 3 * n:]
    pub_arm = rec.saved[4][rec.va]
    for j, jn in enumerate(ARM[rid]):
        e = [x for x in root.iter('joint') if x.get('name') == jn][0]
        e.set('armature', repr(float(max(arm[j] + 0 * pub_arm[j], 0.0))))
        e.set('damping', repr(float(max(vis[j], 0.0))))
        e.set('frictionloss', repr(float(max(cou[j], 0.0))))
    for a in root.find('actuator'):
        jn = a.get('joint'); j = ARM[rid].index(jn)
        s = 1.0 + float(sig[j])
        a.set('gear', repr(s))
        lo, hi = [float(x) for x in a.get('ctrlrange').split()]
        a.set('ctrlrange', f'{lo / s!r} {hi / s!r}')
    ET.indent(tree)
    open(out_xml, 'w').write(ET.tostring(root, encoding='unicode'))
    report.update(armature=[float(max(x, 0)) for x in arm], viscous=[float(max(x, 0)) for x in vis],
                  coulomb=[float(max(x, 0)) for x in cou], torque_scale=[float(1 + x) for x in sig], delay_ticks=int(delay))
    return report


def predict(xml, rid, R, delay, cou, tau_lag=0.0):
    """Commanded torque predicted by an identified MJCF from a recording (filtered kinematics)."""
    m = mujoco.MjModel.from_xml_path(xml); d = mujoco.MjData(m)
    jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in ARM[rid]]
    qa = [m.jnt_qposadr[j] for j in jid]; va = [m.jnt_dofadr[j] for j in jid]
    acts = [[a for a in range(m.nu) if m.actuator_trnid[a, 0] == j][0] for j in jid]
    gain = np.array([m.actuator_gear[a, 0] * m.actuator_gainprm[a, 0] for a in acts])
    q, dq, ddq = kinematics(R)
    P = np.zeros_like(q)
    for i in range(len(q)):
        d.qpos[qa], d.qvel[va], d.qacc[va] = q[i], dq[i], ddq[i]
        mujoco.mj_inverse(m, d)
        P[i] = d.qfrc_inverse[va] / gain           # includes the frictionloss (dry friction) constraint force
    meas = lag_filter(R['tau_cmd'], tau_lag)
    sl = slice(100 + delay, len(q) - 100)
    err = P[sl] - meas[slice(100, len(q) - 100 - delay)]
    return np.sqrt(np.mean(err ** 2, 0)) / (np.std(meas[100:-100], 0) + 1e-9)


LAGS = (0.0, 0.001, 0.0015, 0.002, 0.0025, 0.003, 0.004)


def delay_from_steps(logs, k0=500, pre=80, win=12, delays=range(0, 7), lags=LAGS):
    """Transport delay from the torque-step recordings (the stepped joint slides at constant speed, so friction is
    kinetic). Around the step, the position deviation from the pre-step trend is the double integral of the commanded
    torque deviation, delayed by d ticks: r(k) = c * sum_{i<k} sum_{l<=i} dtau(l - d) (this includes the lab
    controller's own reaction). Grid search over d with c fitted by least squares; SSE summed over the recordings."""
    sse = {(d, L): 0.0 for d in delays for L in lags}
    for f in sorted(glob.glob(os.path.join(logs, 'step_*.npz'))):
        R = load(f)
        j = int(np.argmax(np.abs(R['tau_cmd'][k0] - R['tau_cmd'][k0 - 1])))     # the stepped joint
        q, tau = R['q_meas'][:, j], R['tau_cmd'][:, j]
        kk = np.arange(k0 - pre, k0)
        qt, tt = np.polyfit(kk - k0, q[kk], 2), np.polyfit(kk - k0, tau[kk], 1)
        ks = np.arange(k0 - 10, k0 + win)
        r = q[ks] - np.polyval(qt, ks - k0)
        dtau = tau - np.polyval(tt, np.arange(len(tau)) - k0)
        for L in lags:
            dtau_f = lag_filter(np.where(np.arange(len(tau)) >= k0, dtau, 0.0), L)   # drive lag on the step
            for d in delays:
                src = ks - d
                u = np.where(src >= k0, dtau_f[np.clip(src, 0, len(tau) - 1)], 0.0)
                v = np.concatenate([[0.0], np.cumsum(u)[:-1]])          # velocity at the start of each tick
                x = np.concatenate([[0.0], np.cumsum(v + 0.5 * u)[:-1]])  # position: v dt + a dt^2 / 2 per tick
                c = float(x @ r / max(x @ x, 1e-18))
                sse[(d, L)] += float(np.sum((r - c * x) ** 2)) / (np.var(r) + 1e-18)
    best = min(sse, key=sse.get)
    return best[0], best[1], {f'{d}+{L * 1000:g}ms': v for (d, L), v in sse.items()}


def main():
    rid, pub, logs, out = sys.argv[1:5]
    os.makedirs(out, exist_ok=True)
    rec = Regressor(pub, rid)
    # static_poses.npz is left out: between the holds the arm creeps inside the stiction regime of the real joints, and
    # those samples bias the (small) FR3 payload by about 20% (v4 plant; checked against the true plant at build time)
    files = sorted(glob.glob(os.path.join(logs, 'excite_*.npz'))) + sorted(glob.glob(os.path.join(logs, 'sweep_*.npz')))
    delay, lag, sse = delay_from_steps(logs)
    print(f'{rid}: step-response SSE by (delay, drive lag)', {k: round(v, 3) for k, v in sorted(sse.items(), key=lambda kv: kv[1])[:6]},
          '-> delay', delay, 'lag', lag, flush=True)
    blocks = build(rec, files, delay, stride=3, tau_lag=lag)
    A, b, jr = design(rec, blocks)
    theta, r = solve(rec, A, b, jr)
    results = {}
    for use_links in (False, True):
        xml = os.path.join(out, f'{rid}_identified{"_links" if use_links else ""}.xml')
        rep = write_identified(rid, pub, rec, theta, delay, xml, use_links)
        try:
            nrmse = [predict(xml, rid, load(f), delay, rep['coulomb'], tau_lag=lag).tolist() for f in sorted(glob.glob(os.path.join(logs, 'validate_*.npz')))]
        except ValueError as e:          # a link-correction inertia MuJoCo rejects: keep the other variant
            print(f'{rid}: links={use_links} variant rejected: {e}', flush=True)
            continue
        results[use_links] = (xml, rep, nrmse)
        print(f'{rid}: links={use_links} validation NRMSE per joint {np.round(np.max(nrmse, 0), 3)}', flush=True)
    pick = min(results, key=lambda k: float(np.max(results[k][2])))
    xml, rep, nrmse = results[pick]
    os.replace(xml, os.path.join(out, f'{rid}_identified.xml'))
    rep.update(model_id=rid, method='weighted ridge least squares, full rigid-body regressor (MuJoCo inverse dynamics), '
               f'friction/armature/torque-scale columns; delay and first-order drive lag ({lag * 1000:g} ms) from the torque-step responses', delay_sse=sse,
               link_corrections=bool(pick), validation_nrmse=nrmse, weighted_residual=r)
    json.dump(rep, open(os.path.join(out, f'{rid}_identification.json'), 'w'), indent=1)
    print(json.dumps({k: v for k, v in rep.items() if k in ('payload', 'coulomb', 'viscous', 'armature', 'torque_scale', 'delay_ticks')}))


if __name__ == '__main__':
    main()
