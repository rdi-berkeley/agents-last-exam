"""Stage 2 evaluator API: ONE joint-space computed-torque controller for any MuJoCo model (any n, joint order,
actuator order, gear, gain, armature, damping, springs).  Only numpy + mujoco + the standard library.

    make_controller(mjcf_path, config_path) -> ComputedTorqueController
        .control_period (s)   .reset()   .compute(t, qpos, qvel, q_ref, dq_ref, ddq_ref) -> ctrl (length nu)

Control law (evaluated once per control tick; the caller holds ctrl between ticks):
    e = q_ref - q,  de = dq_ref - dq,  z <- clip(z + e*control_period, -integral_limit, +integral_limit)
    tau_req = M(q) (ddq_ref + Kp e + Kd de + Ki z) + c(q, dq) - tau_passive(q, dq)
              + F_c * tanh((dq_ref + lambda * e) / v_s)            (Coulomb friction feedforward, v2; default off)
    tau = clip(tau_req, -torque_limit, +torque_limit),   ctrl[a] = tau_j / (gear_a * gain_a)
with, from MuJoCo's equation of motion  M qacc + qfrc_bias = qfrc_passive + qfrc_actuator + qfrc_constraint:
    M = mj_fullM (contains dof_armature, so armature is not added again),
    c = qfrc_bias (gravity + Coriolis/centrifugal; gravity is NOT compensated anywhere else, no gravcomp),
    tau_passive = qfrc_passive (joint damping + springs [+ gravcomp/fluid, none in our models]); it is removed once
    here and nowhere else.  Every term is taken at the measured (qpos, qvel) on a private MjData, so the caller's
    simulation is never touched and the inputs are never modified.
Rows/columns of M and the force vectors are restricted to the controlled DOFs (config joint_names order).
"""
import json
import numpy as np
import mujoco

__all__ = ['make_controller', 'ComputedTorqueController', 'QuinticTrajectory', 'HoldTrajectory', 'run_closed_loop',
           'load_controller_config']


def load_controller_config(path):
    cfg = json.load(open(path))
    n = len(cfg['joint_names'])
    for k in ('torque_limit', 'kp', 'kd', 'ki', 'integral_limit', 'friction_coulomb', 'friction_lambda'):
        if k not in cfg:
            continue
        if len(cfg[k]) != n:
            raise ValueError(f'controller config: {k} has {len(cfg[k])} entries, joint_names has {n}')
    return cfg


class ComputedTorqueController:
    def __init__(self, model, cfg):
        self.model = model
        self.data = mujoco.MjData(model)               # private; never the caller's data
        self.cfg = cfg
        self.joint_names = list(cfg['joint_names'])
        self.n = n = len(self.joint_names)
        self.control_period = float(cfg['control_period_s'])
        ratio = self.control_period / model.opt.timestep
        if abs(ratio - round(ratio)) > 1e-9 or round(ratio) < 1:
            raise ValueError('control_period_s must be an integer multiple of the MJCF timestep')
        self.substeps = int(round(ratio))
        f = lambda k: np.asarray(cfg[k], dtype=float).copy()
        self.kp, self.kd, self.ki = f('kp'), f('kd'), f('ki')
        self.integral_limit, self.torque_limit = np.abs(f('integral_limit')), np.abs(f('torque_limit'))
        self.fc = np.asarray(cfg.get('friction_coulomb', [0.0] * n), dtype=float).copy()
        self.flam = np.asarray(cfg.get('friction_lambda', [0.0] * n), dtype=float).copy()
        self.fvs = float(cfg.get('friction_vs', 0.01))
        if self.fc.shape != (n,) or self.flam.shape != (n,) or not self.fvs > 0:
            raise ValueError('friction_coulomb / friction_lambda must have n entries and friction_vs must be > 0')
        jid = []
        for name in self.joint_names:
            j = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name)
            if j < 0:
                raise ValueError(f'joint {name!r} not in the model')
            if int(model.jnt_type[j]) not in (int(mujoco.mjtJoint.mjJNT_HINGE), int(mujoco.mjtJoint.mjJNT_SLIDE)):
                raise ValueError(f'joint {name!r} is not a 1-DOF hinge/slide joint')
            jid.append(j)
        self.jnt_id = np.array(jid, dtype=int)
        self.qadr = model.jnt_qposadr[self.jnt_id].copy()
        self.dadr = model.jnt_dofadr[self.jnt_id].copy()
        # actuator mapping: one joint-transmission actuator per controlled joint, in the model's actuator order
        self.act_of_joint = np.full(n, -1, dtype=int)
        self.act_scale = np.ones(n)
        for a in range(model.nu):
            if int(model.actuator_trntype[a]) != int(mujoco.mjtTrn.mjTRN_JOINT):
                continue
            j = model.actuator_trnid[a, 0]
            hit = np.nonzero(self.jnt_id == j)[0]
            if hit.size == 0:
                continue
            i = int(hit[0])
            if self.act_of_joint[i] >= 0:
                raise ValueError(f'joint {self.joint_names[i]!r} has more than one actuator')
            if int(model.actuator_gaintype[a]) != int(mujoco.mjtGain.mjGAIN_FIXED) or int(model.actuator_biastype[a]) != int(mujoco.mjtBias.mjBIAS_NONE):
                raise ValueError(f'actuator {a} is not a plain motor (fixed gain, no bias)')
            gear, gain = float(model.actuator_gear[a, 0]), float(model.actuator_gainprm[a, 0])
            if gear * gain == 0:
                raise ValueError(f'actuator {a}: gear*gain = 0')
            self.act_of_joint[i], self.act_scale[i] = a, gear * gain
        if (self.act_of_joint < 0).any():
            raise ValueError('joints without actuator: ' + str([self.joint_names[i] for i in np.nonzero(self.act_of_joint < 0)[0]]))
        self._M = np.zeros((model.nv, model.nv))
        self.reset()

    def reset(self):
        self.z = np.zeros(self.n)
        self.last = None            # dict with tau_requested, tau_applied, ctrl, e, de of the last compute()

    def dynamics_terms(self, qpos, qvel):
        """M (controlled block), c, tau_passive at (qpos, qvel) on the private data."""
        d = self.data
        d.qpos[:] = qpos
        d.qvel[:] = qvel
        d.ctrl[:] = 0.0
        if self.model.na:
            d.act[:] = 0.0
        mujoco.mj_forward(self.model, d)
        mujoco.mj_fullM(self.model, d, self._M)
        ix = np.ix_(self.dadr, self.dadr)
        return self._M[ix].copy(), d.qfrc_bias[self.dadr].copy(), d.qfrc_passive[self.dadr].copy()

    def compute(self, t, qpos, qvel, q_ref, dq_ref, ddq_ref):
        qpos = np.array(qpos, dtype=float, copy=True)
        qvel = np.array(qvel, dtype=float, copy=True)
        q_ref = np.array(q_ref, dtype=float, copy=True).reshape(self.n)
        dq_ref = np.array(dq_ref, dtype=float, copy=True).reshape(self.n)
        ddq_ref = np.array(ddq_ref, dtype=float, copy=True).reshape(self.n)
        M, c, tau_passive = self.dynamics_terms(qpos, qvel)
        q, dq = qpos[self.qadr], qvel[self.dadr]
        e, de = q_ref - q, dq_ref - dq
        self.z = np.clip(self.z + e * self.control_period, -self.integral_limit, self.integral_limit)
        v = ddq_ref + self.kp * e + self.kd * de + self.ki * self.z
        tau_req = M @ v + c - tau_passive + self.fc * np.tanh((dq_ref + self.flam * e) / self.fvs)
        tau = np.clip(tau_req, -self.torque_limit, self.torque_limit)
        ctrl = np.zeros(self.model.nu)
        ctrl[self.act_of_joint] = tau / self.act_scale
        self.last = dict(t=float(t), tau_requested=tau_req, tau_applied=tau, ctrl=ctrl.copy(), e=e, de=de)
        return ctrl


def make_controller(mjcf_path, config_path):
    return ComputedTorqueController(mujoco.MjModel.from_xml_path(str(mjcf_path)), load_controller_config(config_path))


# ---------------------------------------------------------------- trajectories (reusable reference interface)
class HoldTrajectory:
    """Constant reference: sample(t) -> (q, dq, ddq)."""
    def __init__(self, q):
        self.q = np.asarray(q, float)
        self.duration = 0.0

    def sample(self, t):
        z = np.zeros_like(self.q)
        return self.q.copy(), z, z.copy()


class QuinticTrajectory:
    """Piecewise quintic through joint waypoints with zero velocity and acceleration at every waypoint.
    Any object with sample(t) -> (q, dq, ddq) can be used as a reference instead (e.g. a Stage 3 path)."""
    def __init__(self, waypoints, durations):
        self.wp = np.asarray(waypoints, float)
        self.dur = np.asarray(durations, float)
        if len(self.wp) != len(self.dur) + 1 or (self.dur <= 0).any():
            raise ValueError('need len(waypoints) = len(durations) + 1, durations > 0')
        self.t0 = np.concatenate([[0.0], np.cumsum(self.dur)])
        self.duration = float(self.t0[-1])

    def sample(self, t):
        if t <= 0:
            k, s, T = 0, 0.0, self.dur[0]
        elif t >= self.duration:
            k, s, T = len(self.dur) - 1, 1.0, self.dur[-1]
        else:
            k = int(np.searchsorted(self.t0, t, side='right') - 1); T = self.dur[k]; s = (t - self.t0[k]) / T
        a, b = self.wp[k], self.wp[k + 1]
        p = 10 * s**3 - 15 * s**4 + 6 * s**5
        dp = (30 * s**2 - 60 * s**3 + 30 * s**4) / T
        ddp = (60 * s - 180 * s**2 + 120 * s**3) / T**2
        return a + (b - a) * p, (b - a) * dp, (b - a) * ddp


def run_closed_loop(model, controller, reference, duration, q0, dq0=None, ee_body=None, log_ee_ref=True):
    """The canonical loop: reset data, set the arm state ONCE from (q0, dq0), mj_forward; then per control tick k:
    log t, q, dq -> ctrl = compute(...) at that state and the reference of tick k -> data.ctrl = ctrl ->
    mj_step round(control_period / timestep) times.  qpos/qvel are never written after the initial state."""
    d = mujoco.MjData(model)
    mujoco.mj_resetData(model, d)
    c = controller
    d.qpos[c.qadr] = q0
    d.qvel[c.dadr] = 0.0 if dq0 is None else dq0
    mujoco.mj_forward(model, d)
    c.reset()
    K = int(round(duration / c.control_period)) + 1
    n = c.n
    L = {k: np.zeros((K, n)) for k in ('q_ref', 'dq_ref', 'ddq_ref', 'q', 'dq', 'tau_requested', 'tau_applied', 'qfrc_actuator')}
    L['ctrl'] = np.zeros((K, model.nu)); L['t'] = np.zeros(K); L['ncon'] = np.zeros(K, dtype=np.int64)
    L['ee_pos'] = np.zeros((K, 3)); L['ee_pos_ref'] = np.zeros((K, 3))
    bid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, ee_body) if ee_body else -1
    dref = mujoco.MjData(model)
    warn0 = [int(w.number) for w in d.warning]
    for k in range(K):
        t = k * c.control_period
        q, dq = d.qpos[c.qadr].copy(), d.qvel[c.dadr].copy()
        qr, dqr, ddqr = reference.sample(t)
        ctrl = c.compute(t, d.qpos, d.qvel, qr, dqr, ddqr)
        L['t'][k] = t; L['q'][k] = q; L['dq'][k] = dq
        L['q_ref'][k], L['dq_ref'][k], L['ddq_ref'][k] = qr, dqr, ddqr
        L['tau_requested'][k] = c.last['tau_requested']; L['tau_applied'][k] = c.last['tau_applied']
        L['ctrl'][k] = ctrl; L['ncon'][k] = d.ncon
        if bid >= 0:
            L['ee_pos'][k] = d.xpos[bid]
            if log_ee_ref:
                dref.qpos[:] = d.qpos; dref.qpos[c.qadr] = qr; mujoco.mj_kinematics(model, dref)
                L['ee_pos_ref'][k] = dref.xpos[bid]
        d.ctrl[:] = ctrl
        # qfrc_actuator produced by this ctrl (joint space, controlled DOFs)
        mujoco.mj_fwdActuation(model, d)
        L['qfrc_actuator'][k] = d.qfrc_actuator[c.dadr]
        for _ in range(c.substeps):
            mujoco.mj_step(model, d)
    warnings = {int(i): int(w.number) - warn0[i] for i, w in enumerate(d.warning) if int(w.number) - warn0[i] > 0}
    return L, warnings
