"""Evaluator-facing controller API (task section 3.2).

    make_controller(mjcf_path, config_path) -> controller with .control_period, .reset(), .compute(...)

The controller is stage2/rmp_sim/controller.py:ComputedTorqueController, the same class the project's own runner uses
for both robots. Everything model-specific comes from the MJCF (joint and actuator lookup by name, gear x gain,
M / qfrc_bias / qfrc_passive from a PRIVATE MjData) and from the config (joint order, gains, limits). The simulation
state passed in is never modified.
"""
import json
import os
import sys

import mujoco
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'stage2'))
from rmp_sim.controller import ComputedTorqueController  # noqa: E402


class _ModelView:
    """The minimal adapter interface ComputedTorqueController needs (n, tau_limit), built from any MJCF."""

    def __init__(self, m, cfg):
        self.joint_names = list(cfg['joint_names'])
        self.n = len(self.joint_names)
        jids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in self.joint_names]
        if min(jids) < 0:
            raise ValueError(f'joints missing in the MJCF: {[j for j, i in zip(self.joint_names, jids) if i < 0]}')
        self.qpos_idx = np.array([m.jnt_qposadr[j] for j in jids])
        self.qvel_idx = np.array([m.jnt_dofadr[j] for j in jids])
        by_joint = {int(m.actuator_trnid[a, 0]): a for a in range(m.nu) if m.actuator_trntype[a] == mujoco.mjtTrn.mjTRN_JOINT}
        self.act_idx = np.array([by_joint[j] for j in jids])
        for a in self.act_idx:
            if (m.actuator_gaintype[a] != mujoco.mjtGain.mjGAIN_FIXED or m.actuator_biastype[a] != mujoco.mjtBias.mjBIAS_NONE
                    or m.actuator_dyntype[a] != mujoco.mjtDyn.mjDYN_NONE):
                raise ValueError(f'actuator {a} is not a fixed-gain motor')
        self.scale = m.actuator_gear[self.act_idx, 0] * m.actuator_gainprm[self.act_idx, 0]   # joint torque per ctrl unit
        self.tau_limit = np.asarray(cfg['torque_limit'], dtype=float)


class Controller:
    def __init__(self, mjcf_path, config_path):
        cfg = json.load(open(config_path))
        self.m = mujoco.MjModel.from_xml_path(mjcf_path)
        self.d = mujoco.MjData(self.m)                        # private: never the caller's simulation state
        self.view = _ModelView(self.m, cfg)
        self.control_period = float(cfg['control_period_s'])
        self.ctrl = ComputedTorqueController(self.view, {
            'control_period': self.control_period, 'kp': cfg['kp'], 'kd': cfg['kd'], 'ki': cfg['ki'],
            'integral_limit': cfg['integral_limit']})
        self._M = np.zeros((self.m.nv, self.m.nv))

    def reset(self):
        self.ctrl.reset()

    def compute(self, t, qpos, qvel, q_ref, dq_ref, ddq_ref):
        m, d, v = self.m, self.d, self.view
        d.qpos[:] = qpos
        d.qvel[:] = qvel
        mujoco.mj_forward(m, d)
        mujoco.mj_fullM(m, d, self._M)
        M = self._M[np.ix_(v.qvel_idx, v.qvel_idx)]
        q, dq = d.qpos[v.qpos_idx].copy(), d.qvel[v.qvel_idx].copy()
        tau, _, _ = self.ctrl.update(q, dq, np.asarray(q_ref, float), np.asarray(dq_ref, float), np.asarray(ddq_ref, float),
                                     M, d.qfrc_bias[v.qvel_idx].copy(), d.qfrc_passive[v.qvel_idx].copy())
        u = np.zeros(m.nu)
        u[v.act_idx] = tau / v.scale
        return u


def make_controller(mjcf_path, config_path):
    return Controller(mjcf_path, config_path)
