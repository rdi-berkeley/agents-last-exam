"""The emulated cell of ale_rmp: hidden true plants (MuJoCo hardware emulations of the two robots) and the hardware-like closed loop.

Shared by build/make_real_cell.py (true plants, hardware logs, hidden held-out logs) and the evaluator
(scripts/grader/mj_checks.py, closed loop on the true plant). numpy + mujoco only.

True plant = the official reference MJCF (ref_models/<rid>/<rid>.xml) plus
  * a payload body welded to the end effector (mass, COM, full inertia),
  * inertial deviations on every link except the last rigid body (so the payload stays identifiable),
  * reflected rotor inertia (armature), viscous friction (damping) and Coulomb friction (frictionloss) per joint,
and, outside the MJCF (drive and sensors):
  * per-joint torque-constant error (applied = scale * commanded), actuation delay of D control ticks,
    saturation at the URDF effort,
  * encoders: Gaussian noise + quantization; drive velocity: first-order low-pass of the true velocity + noise.
"""
import copy
import math
import xml.etree.ElementTree as ET

import numpy as np
import mujoco

CONTROL_PERIOD = 0.002          # 500 Hz, fixed by the hardware
PLANT_TIMESTEP = 0.0005

ROBOTS = {
    'ur5e': dict(
        arm=['shoulder_pan_joint', 'shoulder_lift_joint', 'elbow_joint', 'wrist_1_joint', 'wrist_2_joint', 'wrist_3_joint'],
        ee='tool0', last_rigid=['wrist_3_link', 'flange', 'tool0', 'ft_frame'], big=3,
        payload_mass=(2.0, 2.8), payload_com_r=(0.04, 0.09), payload_com_axis=2,
        armature_big=(0.10, 0.50), armature_small=(0.02, 0.08), armature_rel=None,
        coulomb_big=(4.0, 9.0), coulomb_small=(1.5, 3.0), viscous_big=(3.0, 8.0), viscous_small=(0.5, 2.0),
        delay_ticks=2, enc_bits=18, enc_sigma=1e-5, vel_tau=0.003, vel_sigma=2e-3,
        payload_label='tool assembly, approx. 2.5 kg'),
    'fr3': dict(
        arm=[f'fr3_joint{i}' for i in range(1, 8)],
        ee='fr3_hand_tcp', last_rigid=['fr3_link7', 'fr3_link8', 'fr3_hand', 'fr3_hand_tcp', 'fr3_leftfinger', 'fr3_rightfinger'],
        big=4,
        payload_mass=(0.6, 1.0), payload_com_r=(0.02, 0.06), payload_com_axis=2,
        armature_big=None, armature_small=None, armature_rel=0.20,
        coulomb_big=(0.6, 1.2), coulomb_small=(0.3, 0.7), viscous_big=(0.8, 2.0), viscous_small=(0.5, 1.2),
        delay_ticks=1, enc_bits=20, enc_sigma=5e-6, vel_tau=0.002, vel_sigma=1e-3,
        payload_label='grasped part, approx. 0.8 kg'),
}


def _rand_rot(rng, max_angle):
    ax = rng.normal(size=3)
    ax /= np.linalg.norm(ax)
    a = rng.uniform(-max_angle, max_angle)
    K = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


def sample_truth(rid, ref_xml, seed):
    """Secret parameters of the emulated robot, i.e. the hidden true plant (JSON-serializable)."""
    P = ROBOTS[rid]
    rng = np.random.default_rng(seed)
    m = mujoco.MjModel.from_xml_path(ref_xml)
    n = len(P['arm'])
    # payload: mass, COM mostly along the tool axis, a solid-cylinder-like inertia about its COM (random orientation)
    pm = rng.uniform(*P['payload_mass'])
    r = rng.uniform(*P['payload_com_r'])
    com = rng.normal(0, 0.012, 3)
    com[P['payload_com_axis']] = r
    rad, length = rng.uniform(0.03, 0.05), rng.uniform(0.08, 0.14)
    Ic = np.diag([pm * (3 * rad ** 2 + length ** 2) / 12] * 2 + [pm * rad ** 2 / 2])
    Rr = _rand_rot(rng, 0.3)
    Ic = Rr @ Ic @ Rr.T
    payload = dict(mass=pm, com=com.tolist(), inertia_com=[Ic[0, 0], Ic[1, 1], Ic[2, 2], Ic[0, 1], Ic[0, 2], Ic[1, 2]],
                   frame=P['ee'])
    # link deviations (not on the last rigid body)
    links = {}
    for b in range(1, m.nbody):
        name = m.body(b).name
        if m.body_mass[b] <= 0 or name in P['last_rigid']:
            continue
        links[name] = dict(mass_scale=1 + rng.uniform(-0.05, 0.05), com_shift=rng.uniform(-0.005, 0.005, 3).tolist(),
                           inertia_scale=1 + rng.uniform(-0.10, 0.10))
    jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in P['arm']]
    pub_arm = np.array([m.dof_armature[m.jnt_dofadr[j]] for j in jid])
    arm, cou, vis = [], [], []
    for i in range(n):
        big = i < P['big']
        if P['armature_rel'] is not None:
            arm.append(float(pub_arm[i] * (1 + rng.uniform(-P['armature_rel'], P['armature_rel']))))
        else:
            arm.append(float(rng.uniform(*(P['armature_big'] if big else P['armature_small']))))
        cou.append(float(rng.uniform(*(P['coulomb_big'] if big else P['coulomb_small']))))
        vis.append(float(rng.uniform(*(P['viscous_big'] if big else P['viscous_small']))))
    # v4: unmodelled effects beyond the identifiable rigid-body + Coulomb/viscous model
    #   - Stribeck stiction: an extra breakaway friction of peak_rel * Coulomb that decays with exp(-(v / v_s)^2);
    #   - torque ripple: the drive delivers tau * (1 + amp * sin(harmonic * q + phase));
    #   - drive lag: the commanded torque passes a first-order filter with time constant tau_act (on top of the delay).
    hard = dict(stribeck=dict(peak_rel=float(rng.uniform(0.3, 0.6)), v_s=float(rng.uniform(0.02, 0.05))),
                ripple=dict(amp=rng.uniform(0.02, 0.04, n).tolist(), harmonic=[int(h) for h in rng.choice([6, 8, 12], n)],
                            phase=rng.uniform(0, 2 * math.pi, n).tolist()),
                actuator_tau=float(rng.uniform(0.0015, 0.003)))
    return dict(model_id=rid, seed=int(seed), payload=payload, links=links, armature=arm, coulomb=cou, viscous=vis,
                torque_scale=(1 + rng.uniform(-0.03, 0.03, n)).tolist(), delay_ticks=P['delay_ticks'],
                encoder=dict(bits=P['enc_bits'], sigma=P['enc_sigma']),
                velocity=dict(tau=P['vel_tau'], sigma=P['vel_sigma']), hard=hard,
                control_period=CONTROL_PERIOD, plant_timestep=PLANT_TIMESTEP, arm_joints=P['arm'])


def _fmt(a):
    return ' '.join(repr(float(x)) for x in np.ravel(a))


def plant_xml(ref_xml, truth, meshdir=None):
    """MJCF text of the true plant."""
    tree = ET.parse(ref_xml)
    root = tree.getroot()
    if meshdir:
        root.find('compiler').set('meshdir', meshdir)
    root.find('option').set('timestep', repr(truth['plant_timestep']))
    bodies = {b.get('name'): b for b in root.iter('body')}
    for name, dev in truth['links'].items():
        ine = bodies[name].find('inertial')
        mass = float(ine.get('mass'))
        ine.set('mass', repr(mass * dev['mass_scale']))
        pos = np.array([float(x) for x in ine.get('pos', '0 0 0').split()]) + np.array(dev['com_shift'])
        ine.set('pos', _fmt(pos))
        for k in ('diaginertia', 'fullinertia'):
            if ine.get(k):
                ine.set(k, _fmt(np.array([float(x) for x in ine.get(k).split()]) * dev['inertia_scale'] * dev['mass_scale']))
    for jn, a, c, v in zip(truth['arm_joints'], truth['armature'], truth['coulomb'], truth['viscous']):
        j = [e for e in root.iter('joint') if e.get('name') == jn][0]
        j.set('armature', repr(a))
        j.set('damping', repr(v))
        j.set('frictionloss', repr(c))
    p = truth['payload']
    pb = ET.SubElement(bodies[p['frame']], 'body', {'name': 'payload_true'})
    ET.SubElement(pb, 'inertial', {'pos': _fmt(p['com']), 'mass': repr(p['mass']), 'fullinertia': _fmt(p['inertia_com'])})
    return ET.tostring(root, encoding='unicode')


class RealRobot:
    """Hardware-like stepping of a true plant at the fixed control period."""

    def __init__(self, xml, truth, noise_seed=0):
        self.m = mujoco.MjModel.from_xml_string(xml)
        self.d = mujoco.MjData(self.m)
        self.T = truth
        jid = [mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in truth['arm_joints']]
        self.qadr = np.array([self.m.jnt_qposadr[j] for j in jid])
        self.vadr = np.array([self.m.jnt_dofadr[j] for j in jid])
        self.act = []
        for j in jid:
            self.act.append([a for a in range(self.m.nu) if self.m.actuator_trnid[a, 0] == j][0])
        self.act = np.array(self.act)
        self.gear = self.m.actuator_gear[self.act, 0] * self.m.actuator_gainprm[self.act, 0]
        self.limit = self.m.actuator_ctrlrange[self.act, 1] * self.gear
        self.scale = np.array(truth['torque_scale'])
        self.nsub = int(round(truth['control_period'] / self.m.opt.timestep))
        self.q_lsb = 2 * math.pi / 2 ** truth['encoder']['bits']
        self.rng = np.random.default_rng(noise_seed)
        self.n = len(jid)
        hard = truth.get('hard')                       # v4 unmodelled effects (absent in v2 plants)
        self.hard = hard
        if hard:
            self.cou = np.array(truth['coulomb'])
            self.rip_amp = np.array(hard['ripple']['amp']); self.rip_h = np.array(hard['ripple']['harmonic'], float)
            self.rip_ph = np.array(hard['ripple']['phase'])
            self.act_a = 1.0 - math.exp(-truth['control_period'] / max(hard['actuator_tau'], 1e-12))
        self.tau_f = None

    def true_bias(self, q):
        d = mujoco.MjData(self.m)
        d.qpos[self.qadr] = q
        mujoco.mj_forward(self.m, d)
        return d.qfrc_bias[self.vadr].copy()

    def reset(self, q0, hold_torque=True):
        mujoco.mj_resetData(self.m, self.d)
        self.d.qpos[self.qadr] = q0
        mujoco.mj_forward(self.m, self.d)
        self.vf = np.zeros(self.n)
        tau0 = self.true_bias(q0) / self.scale if hold_torque else np.zeros(self.n)
        self.buf = [tau0.copy() for _ in range(self.T['delay_ticks'])]
        self.tau_f = np.clip(self.scale * tau0, -self.limit, self.limit)     # drive filter state
        self.t = 0.0

    def measure(self):
        q = self.d.qpos[self.qadr] + self.rng.normal(0, self.T['encoder']['sigma'], self.n)
        q = np.round(q / self.q_lsb) * self.q_lsb
        dq = self.vf + self.rng.normal(0, self.T['velocity']['sigma'], self.n)
        return q, dq

    def true_state(self):
        return self.d.qpos[self.qadr].copy(), self.d.qvel[self.vadr].copy()

    def step(self, tau_cmd):
        """Apply one control period. Returns (applied torque, max contacts)."""
        self.buf.append(np.asarray(tau_cmd, float).copy())
        cmd = self.buf.pop(0)
        tau = np.clip(self.scale * cmd, -self.limit, self.limit)
        if self.hard:
            self.tau_f += self.act_a * (tau - self.tau_f)          # drive lag
            tau = self.tau_f.copy()
            q = self.d.qpos[self.qadr]
            tau = tau * (1.0 + self.rip_amp * np.sin(self.rip_h * q + self.rip_ph))     # torque ripple
        self.d.ctrl[self.act] = tau / self.gear
        nc = 0
        a = 1.0 - math.exp(-self.m.opt.timestep / max(self.T['velocity']['tau'], 1e-12))
        for _ in range(self.nsub):
            if self.hard:          # Stribeck stiction beyond MuJoCo's Coulomb frictionloss, as an applied joint force
                v = self.d.qvel[self.vadr]
                sb = self.hard['stribeck']
                self.d.qfrc_applied[self.vadr] = -sb['peak_rel'] * self.cou * np.exp(-(v / sb['v_s']) ** 2) * np.tanh(v / (0.1 * sb['v_s']))
            mujoco.mj_step(self.m, self.d)
            self.vf += a * (self.d.qvel[self.vadr] - self.vf)
            nc = max(nc, self.d.ncon)
        self.t += self.T['control_period']
        return tau, nc


class QuinticPath:
    def __init__(self, waypoints, durations, hold_after=0.0):
        self.W = np.asarray(waypoints, float)
        self.D = np.asarray(durations, float)
        self.t0 = np.concatenate([[0], np.cumsum(self.D)])
        self.duration = float(self.t0[-1] + hold_after)

    def sample(self, t):
        if t >= self.t0[-1]:
            z = np.zeros(self.W.shape[1])
            return self.W[-1].copy(), z, z.copy()
        k = int(np.searchsorted(self.t0, t, side='right') - 1)
        T = self.D[k]
        s = (t - self.t0[k]) / T
        a, b = self.W[k], self.W[k + 1]
        p = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
        dp = (30 * s ** 2 - 60 * s ** 3 + 30 * s ** 4) / T
        ddp = (60 * s - 180 * s ** 2 + 120 * s ** 3) / T ** 2
        return a + (b - a) * p, (b - a) * dp, (b - a) * ddp
