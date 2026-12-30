#!/usr/bin/env python3
"""Stage 2 and Stage 3 checks that need MuJoCo / numpy / python-fcl (evaluator venv).

    mj_checks.py stage2|stage3 --out-dir OUT --hidden HIDDEN --work WORK --result checks.json

Submission code is only ever executed as a subprocess: OUT/bin/* commands, and the API modules through
agent_shim.py (separate process). Every number that is scored is computed here from the submission's artifacts and
the hidden reference data.
"""
import argparse
import glob
import hashlib
import json
import math
import os
import select
import subprocess
import sys
import time
import traceback
import zipfile
import zlib

import jsonschema
import mujoco
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import CandidateFailure, EvaluationError, candidate_json, criterion_score, raise_evaluation_error, required_json, run
from numeric_quality import combined_quality
from cspace import from_spec, lattice_report  # noqa: E402
from plan_service import PlannerService  # noqa: E402
from refmath import HoldRef, QuinticPath, close, pose_T, rot_angle, run_metrics  # noqa: E402
from sandbox import Sandbox  # noqa: E402
from serialization import product_rounding_bound, serialized_number_equal, serialized_product_equal
from benchmark_checks import finite_tree
from identification_contract import end_effector_frame, frame_group
from result_contract import validate_plan_result
from log_checks import actuator_force_phases, replay_errors, torque_errors, validate_timeseries
from planning_contract import read_cli_measurement, read_plan_measurement, validate_budget, validate_cli_budget, validate_command_exit, validate_elapsed, validate_reported_cost
from cli_timing import discover_targets, timing_environment
from provenance_evidence import compiled_parameters, provenance_evidence
from generated_geometry import generated_geometry_errors, obstacle_errors
from fk_report import validate_fk_report
from model_metadata import physical_metadata_errors
from static_base import obstacle_cases, cell_cases, check_cases, planning_cases

STAGE_OF = {'stage2': 2, 'stage3': 3, 'stage4': 4}


def serialized_array_equal(actual, expected, absolute=1e-9, relative=1e-6):
    try:
        actual = np.asarray(actual, float)
    except (TypeError, ValueError, OverflowError):
        return False
    expected = np.asarray(expected, float)
    return actual.shape == expected.shape and all(serialized_number_equal(value, reference, absolute, relative)
                                                  for value, reference in zip(actual.flat, expected.flat))


class Rec:
    def __init__(self, stage):
        self.stage, self.items = stage, []
        self.provenance = {}

    def add(self, cid, weight, value, detail='', success=None):
        v = criterion_score(value)
        self.items.append({'id': cid, 'stage': self.stage, 'weight': float(weight), 'pass': v, 'detail': str(detail)[:2000]})
        if success is not None:
            self.items[-1]['success'] = bool(success)
        return v


def jload(p):
    return candidate_json(p)


def candidate_model(path, preserve_bodies=False):
    try:
        if preserve_bodies:
            specification = mujoco.MjSpec.from_file(path)
            specification.compiler.fusestatic = False
            return specification.compile()
        return mujoco.MjModel.from_xml_path(path)
    except ValueError as error:
        raise CandidateFailure(f'Cannot compile candidate MJCF {path}: {error}') from error
    except OSError as error:
        raise EvaluationError(f'Cannot read candidate MJCF {path}: {error}') from error


def reference_model(path):
    try:
        return mujoco.MjModel.from_xml_path(path)
    except Exception as error:
        raise EvaluationError(f'Cannot load required reference model {path}: {error}') from error


def model_frames(model, data, info):
    def frame(name, kind=None):
        try:
            frame_group(model, data, name, kind)
        except CandidateFailure:
            return None

        def pose():
            group, position, rotation = frame_group(model, data, name, kind)
            return position.copy(), rotation.copy()
        return pose
    return (frame(info['base_body']), frame(*end_effector_frame(info))) if info else (None, None)


def delivered_frame_names(out, robot, key, conventional, prefix=''):
    try:
        info = jload(os.path.join(out, 'stage2', 'models', robot, 'model_info.json'))
        declared = [info.get(key)] if isinstance(info, dict) else []
        if key == 'ee_body' and isinstance(info, dict):
            declared.insert(0, info.get('ee_site'))
    except CandidateFailure:
        declared = []
    names = [prefix + name for name in declared if isinstance(name, str) and name]
    return list(dict.fromkeys(names + [conventional]))


def matching_frame(model, data, names, position, rotation, tolerance):
    for name in names:
        for kind in (None, 'site'):
            try:
                group, actual_position, actual_rotation = frame_group(model, data, name, kind)
            except CandidateFailure:
                continue
            if np.linalg.norm(actual_position - position) <= tolerance and rot_angle(actual_rotation, rotation) <= tolerance:
                return True
    return False


def fk_measurements(model, data, joint_indices, frames, cases):
    base_frame, end_frame = frames
    worst = [0.0, 0.0]
    passed = 0
    for case in cases:
        data.qpos[:] = 0
        data.qpos[joint_indices] = case['q']
        mujoco.mj_kinematics(model, data)
        base_position, base_rotation = base_frame()
        end_position, end_rotation = end_frame()
        position = base_rotation.T @ (end_position - base_position)
        rotation = base_rotation.T @ end_rotation
        position_error = float(np.linalg.norm(position - case['position']))
        rotation_error = rot_angle(rotation, case['R'])
        worst = [max(worst[0], position_error), max(worst[1], rotation_error)]
        passed += position_error <= 1e-5 and rotation_error <= 1e-5
    return passed / len(cases), (f'{passed}/{len(cases)} within 1e-5 m / 1e-5 rad; '
                                 f'worst {worst[0]:.2e} m, {worst[1]:.2e} rad')


SCHEMAS = {}


def schema_ok(obj, name, schema_dir):
    if name not in SCHEMAS:
        schema = required_json(os.path.join(schema_dir, f'{name}.schema.json'))
        try:
            jsonschema.validators.validator_for(schema).check_schema(schema)
        except jsonschema.SchemaError as error:
            raise EvaluationError(f'Invalid required evaluator schema {name}: {error}') from error
        SCHEMAS[name] = schema
    try:
        finite_tree(obj)
        jsonschema.validate(obj, SCHEMAS[name])
        per_joint = {
            'controller_config': ('torque_limit', 'kp', 'kd', 'ki', 'integral_limit', 'friction_coulomb', 'friction_lambda'),
            'model_info': ('qpos_index', 'qvel_index', 'actuator_index', 'actuator_gear', 'actuator_gain',
                           'ctrlrange', 'joint_torque_limit'),
        }
        if name in per_joint:
            for field in per_joint[name]:
                if field in obj and len(obj[field]) != len(obj['joint_names']):
                    raise CandidateFailure(f'{field} length differs from joint_names')
        if name == 'scene':
            poses = [obj['robots'][robot]['base_transform'] for robot in ('ur5e', 'fr3')]
            poses.extend(obstacle['pose'] for obstacle in obj['obstacles'])
            poses.extend(shape['pose'] for shape in obj['tools']['ur5e']['shapes'])
            if any(not math.isfinite(norm := float(np.linalg.norm(pose['quat_wxyz']))) or norm <= 0 for pose in poses):
                raise CandidateFailure('Scene pose quaternion has invalid norm')
            for shape in obj['obstacles'] + obj['tools']['ur5e']['shapes']:
                fields = ('size',) if shape['type'] == 'box' else ('radius', 'length')
                if any(field not in shape for field in fields):
                    raise CandidateFailure(f'{shape["type"]} is missing its required dimensions')
                dimensions = shape['size'] if shape['type'] == 'box' else [shape['radius'], shape['length']]
                if any(value <= 0 for value in dimensions):
                    raise CandidateFailure('Scene geometry dimensions must be positive')
        return True, ''
    except CandidateFailure as error:
        return False, f'{name} schema: {error}'
    except jsonschema.ValidationError as e:
        return False, f'{name} schema: {e.message[:300]} at {list(e.absolute_path)[:6]}'


def sha256_file(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()


import xml.etree.ElementTree as ET  # noqa: E402


def _can_access(path, uid, gid, bit):
    st = os.stat(path)
    if st.st_uid == uid:
        return bool((st.st_mode >> 6) & bit)
    if st.st_gid == gid:
        return bool((st.st_mode >> 3) & bit)
    return bool(st.st_mode & bit)


def _readable_by(path, uid, gid):
    """True if `uid`/`gid` could read `path` (read on the file, search on every ancestor directory)."""
    p = os.path.realpath(path)
    if not _can_access(p, uid, gid, 4):
        return False
    d = os.path.dirname(p)
    while True:
        if not _can_access(d, uid, gid, 1):
            return False
        if d == '/':
            return True
        d = os.path.dirname(d)


def assert_safe_mjcf(path, uid, gid, _depth=0):
    """The evaluator loads submission-produced MJCFs as root. Reject one that references (via <include>, a mesh /
    texture / asset file, or a meshdir/texturedir/assetdir) any file the sandbox identity `uid`/`gid` could not read
    itself -- e.g. the sealed hidden references -- so loading it cannot be steered at protected files. Anything the
    submission could read on its own (its OUT tree, the official meshes under /opt/ros, ...) stays allowed. Included
    files are checked recursively. Missing files are left to MuJoCo to report. Raises CandidateFailure."""
    if _depth > 8:
        raise CandidateFailure('MJCF <include> nesting too deep')
    base = os.path.dirname(os.path.abspath(path))
    try:
        root = ET.fromstring(open(path, 'r', errors='replace').read())
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ET.ParseError) as error:
        raise CandidateFailure(f'Cannot parse candidate MJCF {path}: {error}') from error
    except OSError as error:
        raise EvaluationError(f'Cannot read candidate MJCF {path}: {error}') from error
    comp = root.find('compiler')
    dirs = {k: (comp.get(k) if comp is not None else None) for k in ('meshdir', 'texturedir', 'assetdir')}

    def resolve(r, sub=None):
        if os.path.isabs(r):
            return r
        d = dirs.get(sub) or dirs.get('assetdir') or ''
        return os.path.join(base, d, r)

    refs = [(os.path.join(base, v) if not os.path.isabs(v) else v) for v in dirs.values() if v]
    includes = []
    for el in root.iter():
        f = el.get('file')
        if not f:
            continue
        if el.tag == 'include':
            p = os.path.join(base, f) if not os.path.isabs(f) else f
            includes.append(p)
            refs.append(p)
        elif el.tag == 'texture':
            refs.append(resolve(f, 'texturedir'))
        else:
            refs.append(resolve(f, 'meshdir'))
    for p in refs:
        if os.path.exists(p) and not _readable_by(p, uid, gid):
            raise CandidateFailure(f'MJCF references a file the submission itself cannot read: {p}')
    for p in includes:
        if os.path.isfile(p):
            assert_safe_mjcf(p, uid, gid, _depth + 1)


# ====================================================================== remote controller (submission in its own process)
class RemoteController:
    def __init__(self, sb, venv_py, api_dir, mjcf, config, log_path):
        self.p = None
        self.log = open(log_path, 'ab')
        try:
            self.p = sb.popen([venv_py, sb.shim, 'controller', api_dir], tag='controller',
                              isolate_net=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True,
                              bufsize=1)
            if self._receive(60, 'launcher', EvaluationError) != {'ready': True}:
                raise EvaluationError('Controller shim did not complete its startup handshake')
            response = self._call({'cmd': 'init', 'mjcf': mjcf, 'config': config}, 150)
            if 'error' in response:
                raise CandidateFailure(f'make_controller failed: {response["error"][-800:]}')
            self.control_period = float(response['control_period'])
            if not math.isfinite(self.control_period) or self.control_period <= 0:
                raise CandidateFailure(f'Invalid controller period: {self.control_period}')
        except BaseException:
            self.close()
            raise

    def _receive(self, timeout, command, failure=EvaluationError):
        rd, _, _ = select.select([self.p.stdout], [], [], timeout)
        if not rd:
            raise failure(f'controller did not answer {command} within {timeout}s')
        line = self.p.stdout.readline()
        if not line:
            raise failure(f'controller closed its output during {command}; exit={self.p.poll()}')
        try:
            response = json.loads(line)
        except ValueError as error:
            raise EvaluationError(f'Invalid controller shim response during {command}: {error}') from error
        if not isinstance(response, dict):
            raise EvaluationError(f'Controller shim response is not an object during {command}')
        return response

    def _call(self, msg, timeout):
        if self.p.poll() is not None:
            raise CandidateFailure(f'controller process exited without a candidate response: {self.p.returncode}')
        try:
            self.p.stdin.write(json.dumps(msg) + '\n')
            self.p.stdin.flush()
        except BrokenPipeError as error:
            raise CandidateFailure(f'controller closed its input during {msg["cmd"]}: {error}') from error
        response = self._receive(timeout, msg['cmd'], CandidateFailure)
        if 'error' in response:
            if response.get('error_kind') not in ('candidate', 'budget') or not isinstance(response['error'], str):
                raise EvaluationError(f'Unattributed controller protocol error: {response}')
        elif msg['cmd'] == 'compute':
            if 'ctrl' not in response or type(response.get('mutated')) is not bool:
                raise EvaluationError(f'Incomplete controller response: {response}')
        elif response.get('ok') is not True or (msg['cmd'] == 'init' and 'control_period' not in response):
            raise EvaluationError(f'Incomplete controller response: {response}')
        return response

    def reset(self):
        r = self._call({'cmd': 'reset'}, 60)
        if 'error' in r:
            raise CandidateFailure(f'reset failed: {r["error"][-800:]}')

    def compute(self, t, qpos, qvel, qr, dqr, ddqr):
        r = self._call({'cmd': 'compute', 't': float(t), 'qpos': np.asarray(qpos).tolist(), 'qvel': np.asarray(qvel).tolist(),
                        'q_ref': np.asarray(qr).tolist(), 'dq_ref': np.asarray(dqr).tolist(),
                        'ddq_ref': np.asarray(ddqr).tolist()}, 20)
        if 'error' in r:
            raise CandidateFailure(f'compute failed: {r["error"][-800:]}')
        return np.asarray(r['ctrl'], float), bool(r.get('mutated'))

    def close(self):
        try:
            if self.p is not None:
                try:
                    if self.p.poll() is None:
                        self.p.stdin.write(json.dumps({'cmd': 'quit'}) + '\n')
                        self.p.stdin.flush()
                        self.p.wait(10)
                except (BrokenPipeError, subprocess.TimeoutExpired):
                    self.p.kill()
                    self.p.wait(10)
                finally:
                    try:
                        self.p.stdin.close()
                    except BrokenPipeError:
                        pass
                    finally:
                        self.p.stdout.close()
        finally:
            self.log.close()


class ArmMap:
    """Arm joints of an MJCF by name: qpos/qvel addresses, the actuator of each joint, gear * gain."""

    def __init__(self, m, joint_names):
        self.names = list(joint_names)
        jids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in self.names]
        missing = [j for j, i in zip(self.names, jids) if i < 0]
        if missing:
            raise CandidateFailure(f'joints missing in MJCF: {missing}')
        self.jids = jids
        self.qadr = np.array([m.jnt_qposadr[j] for j in jids])
        self.vadr = np.array([m.jnt_dofadr[j] for j in jids])
        act = {}
        for a in range(m.nu):
            if m.actuator_trntype[a] == mujoco.mjtTrn.mjTRN_JOINT:
                act.setdefault(int(m.actuator_trnid[a, 0]), []).append(a)
        self.act = []
        for j, name in zip(jids, self.names):
            if len(act.get(j, [])) != 1:
                raise CandidateFailure(f'joint {name} has {len(act.get(j, []))} actuators (need exactly 1)')
            self.act.append(act[j][0])
        self.act = np.array(self.act)
        self.scale = m.actuator_gear[self.act, 0] * m.actuator_gainprm[self.act, 0]


def ideal_ctrl(m, amap, qpos, qvel, qr, dqr, ddqr, kp, kd, limit, fc=None, flam=None, fvs=0.01):
    d = mujoco.MjData(m)
    d.qpos[:], d.qvel[:] = qpos, qvel
    mujoco.mj_forward(m, d)
    M = np.zeros((m.nv, m.nv))
    mujoco.mj_fullM(m, d, M)
    Mv = M[np.ix_(amap.vadr, amap.vadr)]
    q, dq = qpos[amap.qadr], qvel[amap.vadr]
    tau_req = Mv @ (ddqr + kp * (qr - q) + kd * (dqr - dq)) + d.qfrc_bias[amap.vadr] - d.qfrc_passive[amap.vadr]
    if fc is not None:
        lam = np.zeros(len(q)) if flam is None else flam
        tau_req = tau_req + fc * np.tanh((dqr + lam * (qr - q)) / fvs)
    tau = np.clip(tau_req, -limit, limit)
    u = np.zeros(m.nu)
    u[amap.act] = tau / amap.scale
    return u, tau_req


def closed_loop(m, rc, amap, q0, dq0, ref_at, n_ticks, limit):
    """The canonical loop. ref_at(k, t) -> (q_ref, dq_ref, ddq_ref). Returns arrays + failure reasons."""
    d = mujoco.MjData(m)
    mujoco.mj_resetData(m, d)
    d.qpos[amap.qadr], d.qvel[amap.vadr] = q0, dq0
    mujoco.mj_forward(m, d)
    dtc = rc.control_period
    nsub = int(round(dtc / m.opt.timestep))
    fails = []
    if nsub < 1 or abs(nsub * m.opt.timestep - dtc) > 1e-12:
        return None, [f'control_period {dtc} is not a multiple of the timestep {m.opt.timestep}']
    rc.reset()
    n = len(amap.names)
    Q, E, TAU, NCON = np.zeros((n_ticks, n)), np.zeros((n_ticks, n)), np.zeros((n_ticks, n)), np.zeros(n_ticks, int)
    force_before_update = np.zeros((n_ticks, n))
    T = np.zeros(n_ticks)
    DQ, CTRL = np.zeros((n_ticks, n)), np.zeros((n_ticks, m.nu))
    completed = 0
    mutated = False
    for k in range(n_ticks):
        t = d.time
        q, dq = d.qpos[amap.qadr].copy(), d.qvel[amap.vadr].copy()
        force_before_update[k] = d.qfrc_actuator[amap.vadr]
        qr, dqr, ddqr = ref_at(k, t)
        u, mut = rc.compute(t, d.qpos.copy(), d.qvel.copy(), qr, dqr, ddqr)
        mutated |= mut
        if u.shape != (m.nu,) or not np.all(np.isfinite(u)):
            fails.append(f'tick {k}: ctrl has shape {u.shape} or is not finite')
            break
        d.ctrl[:] = u
        nc = 0
        for s in range(nsub):
            mujoco.mj_step(m, d)
            nc = max(nc, d.ncon)
            if s == 0:
                TAU[k] = d.qfrc_actuator[amap.vadr]
        T[k], Q[k], E[k], NCON[k] = t, q, qr - q, nc
        DQ[k], CTRL[k] = dq, u
        completed = k + 1
        if not np.all(np.isfinite(d.qpos)):
            fails.append(f'tick {k}: non-finite state')
            break
    warn = {w: int(d.warning[int(getattr(mujoco.mjtWarning, w))].number) for w in
            ('mjWARN_BADQACC', 'mjWARN_BADQPOS', 'mjWARN_BADQVEL', 'mjWARN_CNSTRFULL', 'mjWARN_CONTACTFULL', 'mjWARN_INERTIA')}
    if any(warn.values()):
        fails.append(f'MuJoCo warnings {warn}')
    if np.any(np.abs(TAU) > np.asarray(limit) * (1 + 1e-9) + 1e-9):
        fails.append(f'applied joint torque exceeds the limit (max ratio {np.max(np.abs(TAU) / np.asarray(limit)):.4f})')
    if NCON.any():
        fails.append(f'contacts during {int(np.sum(NCON > 0))} control ticks')
    if mutated:
        fails.append('compute() modified its input arrays')
    return {'t': T[:completed], 'q': Q[:completed], 'dq': DQ[:completed], 'ctrl': CTRL[:completed],
            'e': E[:completed], 'tau': TAU[:completed], 'tau_before_update': force_before_update[:completed],
            'ncon': NCON[:completed],
            'ticks': completed, 'ticks_planned': n_ticks}, fails


def check_fk_report(record, tag, weight, path, model, info, expected, reference_path, schema_dir):
    try:
        report = jload(path)
        ok, why = schema_ok(report, 'fk_comparison', schema_dir)
        if not ok:
            raise CandidateFailure(why)
        detail = validate_fk_report(report, model, info, expected, reference_model(reference_path), tag.rsplit('.', 1)[-1])
        record.add(f'{tag}.fk_report', weight, 1, detail)
    except Exception as error:
        raise_evaluation_error(error)
        record.add(f'{tag}.fk_report', weight, 0, f'{path}: {error}')


# ====================================================================== Stage 2
def stage2(R, out, H, work, venv_py, schema_dir, sb):
    from scoring import torque_capacity_covers
    E2 = H['stage2']
    api = os.path.join(out, 'api')
    for rid, E in E2['robots'].items():
        tag = f'S2.{rid}'
        mdir = os.path.join(out, 'stage2', 'models', rid)
        mjcf = os.path.join(mdir, f'{rid}.xml')
        n = len(E['arm_joints'])
        specs = [('model_structure', 0.5), ('actuators', 0.5), ('fk', 0.5), ('inertia', 0.5), ('gravity', 0.5),
                 ('provenance', 0.5), ('fk_report', 0.25), ('law', 1),
                 ('evidence_runs', 0.25), ('evidence_metrics', 0.25), ('evidence_resim', 0.25)]
        WV1 = dict(specs)
        try:
            assert_safe_mjcf(mjcf, sb.uid, sb.gid)
            m = candidate_model(mjcf)
        except Exception as e:  # noqa: BLE001
            raise_evaluation_error(e)
            for c, w in specs:
                R.add(f'{tag}.{c}', w, 0, f'MJCF {mjcf} does not load: {e}')
            stage2_real_robot(R, out, H, rid, work, venv_py, schema_dir, sb)
            continue
        # ---------- structure: joints, ranges, dofs
        errs = []
        try:
            amap = ArmMap(m, E['arm_joints'])
        except CandidateFailure as e:
            amap, errs = None, [str(e)]
        if amap is not None:
            if m.nv != n:
                errs.append(f'nv = {m.nv}, expected {n} (only arm hinges may be dofs)')
            for j, name in zip(amap.jids, amap.names):
                if m.jnt_type[j] != mujoco.mjtJoint.mjJNT_HINGE:
                    errs.append(f'{name} is not a hinge')
                lo, hi = E['hard_limits'][name]
                if not m.jnt_limited[j] or not serialized_array_equal(m.jnt_range[j], [lo, hi], absolute=1e-6, relative=0):
                    errs.append(f'{name} range {m.jnt_range[j].tolist()} (expected [{lo}, {hi}])')
            g = m.opt.gravity
            if not (abs(g[0]) < 1e-12 and abs(g[1]) < 1e-12 and -9.8107 <= g[2] <= -9.80):
                errs.append(f'gravity {g.tolist()}')
            if np.any(m.body_gravcomp != 0) or np.any(m.jnt_actgravcomp != 0):
                errs.append('gravity compensation (gravcomp / actuatorgravcomp) is used')
            if np.any(m.jnt_stiffness != 0):
                errs.append('joint springs present (not in the official description)')
            if np.any(m.opt.wind != 0) or m.opt.density != 0 or m.opt.viscosity != 0:
                errs.append('fluid/wind forces enabled')
        R.add(f'{tag}.model_structure', WV1['model_structure'], not errs, '; '.join(errs[:6]) or f'{n} hinge dofs with the official ranges')
        if amap is None:
            for c, w in specs[1:]:
                R.add(f'{tag}.{c}', w, 0, 'arm joint mapping unavailable')
            stage2_real_robot(R, out, H, rid, work, venv_py, schema_dir, sb)
            continue
        # ---------- actuators
        errs = []
        if m.nu != n:
            errs.append(f'nu = {m.nu}, expected {n}')
        for a, name, eff in zip(amap.act, amap.names, E['effort']):
            if (m.actuator_gaintype[a] != mujoco.mjtGain.mjGAIN_FIXED or m.actuator_biastype[a] != mujoco.mjtBias.mjBIAS_NONE
                    or m.actuator_dyntype[a] != mujoco.mjtDyn.mjDYN_NONE):
                errs.append(f'{name}: actuator is not a plain motor (gain/bias/dyn types)')
                continue
            cap = [m.actuator_ctrlrange[a, i] * m.actuator_gear[a, 0] * m.actuator_gainprm[a, 0] for i in (0, 1)]
            capacities_match = all(serialized_product_equal(
                [m.actuator_ctrlrange[a, index], m.actuator_gear[a, 0], m.actuator_gainprm[a, 0]],
                -eff if capacity == min(cap) else eff) for index, capacity in enumerate(cap))
            if not m.actuator_ctrllimited[a] or not capacities_match:
                errs.append(f'{name}: torque capacity {cap} (expected +-{eff})')
            force_rounding = max(product_rounding_bound([force, m.actuator_gear[a, 0]])
                                 for force in m.actuator_forcerange[a])
            if m.actuator_forcelimited[a] and not torque_capacity_covers(m.actuator_forcerange[a], m.actuator_gear[a, 0], eff, force_rounding):
                errs.append(f'{name}: forcerange below the effort limit')
        R.add(f'{tag}.actuators', WV1['actuators'], not errs, '; '.join(errs[:6]) or 'one motor per joint, capacity = URDF effort')
        # ---------- model_info.json
        info, info_err = None, 'missing'
        try:
            info = jload(os.path.join(mdir, 'model_info.json'))
            ok, info_err = schema_ok(info, 'model_info', schema_dir)
            if not ok:
                info = None
        except Exception as e:  # noqa: BLE001
            raise_evaluation_error(e)
            info_err = str(e)
        # ---------- FK of the EE frame in the base frame
        d = mujoco.MjData(m)

        fb, fe = model_frames(m, d, info)
        if fb is None or fe is None:
            R.add(f'{tag}.fk', WV1['fk'], 0, 'Invalid model_info frame mapping: ' +
                  (info_err if info is None else f"body/site {info['base_body']!r}, {info['ee_body']!r} not found"))
        else:
            value, detail = fk_measurements(m, d, amap.qadr, (fb, fe), E['fk_cases'])
            R.add(f'{tag}.fk', WV1['fk'], value, detail)
        # ---------- inertia and gravity against the official inertial parameters
        errsM, errsG = [], []
        dd = mujoco.MjData(m)
        for c in E['dyn_cases']:
            dd.qpos[:], dd.qvel[:] = 0, 0
            dd.qpos[amap.qadr] = c['q']
            mujoco.mj_forward(m, dd)
            M = np.zeros((m.nv, m.nv))
            mujoco.mj_fullM(m, dd, M)
            Mv = M[np.ix_(amap.vadr, amap.vadr)] - np.diag(m.dof_armature[amap.vadr])
            Mref, gref = np.asarray(c['M']), np.asarray(c['g'])
            errsM.append(float(np.linalg.norm(Mv - Mref) / np.linalg.norm(Mref)))
            gv = dd.qfrc_bias[amap.vadr]
            errsG.append(float(np.max(np.abs(gv - gref)) / (1e-3 * np.max(np.abs(gref)) + 1e-3)))
        R.add(f'{tag}.inertia', WV1['inertia'], max(errsM) <= 1e-3,
              f'max relative Frobenius error of M(q) - diag(armature): {max(errsM):.2e} (tolerance 1e-3)')
        R.add(f'{tag}.gravity', WV1['gravity'], max(errsG) <= 1.0,
              f'gravity torque error / tolerance: {max(errsG):.3f} (tolerance 1e-3 * max|g| + 1e-3 N*m)')
        # ---------- provenance (model_info) consistent with the MJCF
        errs = []
        if info is None:
            errs.append(f'model_info.json: {info_err}')
        else:
            if info.get('joint_names') != E['arm_joints']:
                errs.append('joint_names')
            if list(info.get('qpos_index', [])) != amap.qadr.tolist() or list(info.get('qvel_index', [])) != amap.vadr.tolist():
                errs.append('qpos/qvel index maps disagree with the MJCF')
            if list(info.get('actuator_index', [])) != amap.act.tolist():
                errs.append('actuator_index disagrees with the MJCF')
            if not serialized_array_equal(info.get('actuator_gear'), m.actuator_gear[amap.act, 0], absolute=0, relative=1e-4) or not serialized_array_equal(info.get('ctrlrange'), m.actuator_ctrlrange[amap.act], absolute=0, relative=1e-4):
                errs.append('gear/ctrlrange disagree with the MJCF')
            if not close(info.get('joint_torque_limit'), E['effort']):
                errs.append('joint_torque_limit != URDF effort')
            compiled = compiled_parameters(m, amap)
            errs.extend(physical_metadata_errors(info, compiled))
            R.provenance[f'{tag}.provenance'] = provenance_evidence(info, compiled)
        R.add(f'{tag}.provenance', WV1['provenance'], not errs, '; '.join(errs[:6]) or 'model_info mapping consistent; physical provenance awaits semantic verification')
        fkp = os.path.join(out, 'stage2', 'results', rid, 'fk_comparison.json')
        check_fk_report(R, tag, WV1['fk_report'], fkp, m, info, E,
                        os.path.join(H['ref_models'], rid, f'{rid}.xml'), schema_dir)
        # ---------- controller: exact law after reset (ki = 0), on the submission's model
        cfgp = os.path.join(out, 'stage2', 'config', f'{rid}.controller.json')
        try:
            cfg = jload(cfgp)
            ok, why = schema_ok(cfg, 'controller_config', schema_dir)
            if not ok:
                raise CandidateFailure(why)
            if cfg['joint_names'] != E['arm_joints'] or not close(cfg['torque_limit'], E['effort']):
                raise CandidateFailure('controller config joint_names/torque_limit differ from the official arm joints/effort')
        except Exception as e:  # noqa: BLE001
            raise_evaluation_error(e)
            R.add(f'{tag}.law', WV1['law'], 0, f'controller config {cfgp}: {e}')
            evidence(R, tag, out, rid, E, E2, m, amap, None, None, work, venv_py, schema_dir, api)
            stage2_real_robot(R, out, H, rid, work, venv_py, schema_dir, sb)
            continue
        law = delivered_robot_law(out, rid, m, amap, cfg, E['law_cases'], work, venv_py, sb)
        R.add(f'{tag}.law', WV1['law'], law[0], law[1])
        # ---------- v2: the evaluator-owned closed loop runs on the hidden TRUE plant (real_checks), not on this model
        controller_error = 'controller unavailable'
        try:
            rc = RemoteController(sb, venv_py, api, mjcf, cfgp, os.path.join(work, f'{rid}_ctrl.log'))
        except CandidateFailure as error:
            rc = None
            controller_error = str(error)
        try:
            evidence(R, tag, out, rid, E, E2, m, amap, rc, cfg, work, venv_py, schema_dir, api, controller_error)
        finally:
            if rc is not None:
                rc.close()
        stage2_real_robot(R, out, H, rid, work, venv_py, schema_dir, sb)
    # ---------- unseen models: same controller code, evaluator-supplied gains
    lawv, loopv, det = [], [], []
    for S in E2['synthetic']:
        # synthetic MJCF + config are handed to the sandboxed controller, so they go in the exchange dir
        p = sb.put_shared(f"syn_{S['name']}.xml", S['mjcf'])
        cp = sb.put_shared(f"syn_{S['name']}.controller.json", json.dumps(S['config']))
        m = mujoco.MjModel.from_xml_path(p)
        amap = ArmMap(m, S['config']['joint_names'])
        v, why = law_test(m, amap, S['config'], S['law_cases'], work, f"syn_{S['name']}", venv_py, api, p, sb, cfg_path=cp)
        lawv.append(v)
        det.append(f"{S['name']}(n={len(amap.names)}): law {why[:160]}")
        rc = None
        try:
            rc = RemoteController(sb, venv_py, api, p, cp, os.path.join(work, f"syn_{S['name']}_ctrl.log"))
            hv, hwhy = holds(m, rc, amap, S['holds'], S['config']['torque_limit'])
        except CandidateFailure as e:
            hv, hwhy = 0.0, f'closed loop failed: {e}'
        finally:
            if rc is not None:
                rc.close()
        loopv.append(hv)
        det.append(f"{S['name']}: hold {hwhy[:160]}")
    R.add('S2.synthetic.law', 1, float(np.mean(lawv)) if lawv else 0, ' | '.join(det[0::2]))
    R.add('S2.synthetic.hold', 0.5, float(np.mean(loopv)) if loopv else 0, ' | '.join(det[1::2]))


def stage2_real_robot(R, out, H, rid, work, venv_py, schema_dir, sb):
    """v2: identification + closed loop on the hidden true plant (scripts/grader/real_checks.py)."""
    import types
    import real_checks
    X = H['stage2_real']['robots'][rid]
    h = types.SimpleNamespace(jload=jload, schema_ok=schema_ok, schema_dir=schema_dir, assert_safe_mjcf=assert_safe_mjcf,
                              sb=sb, venv_py=venv_py, work=work, RemoteController=RemoteController, hidden_dir=H['dir'],
                              model_frames=model_frames, fk_measurements=fk_measurements, candidate_model=candidate_model,
                              fk_cases=H['stage2']['robots'][rid]['fk_cases'])
    real_checks.stage2_real(R, out, X, rid, h)


def law_test(m, amap, cfg, cases, work, tag, venv_py, api, mjcf, sb, cfg_path=None):
    if not isinstance(cases, list) or not cases:
        raise EvaluationError(f'Empty or malformed required controller law cases: {tag}')
    p = cfg_path
    if p is None:
        c0 = dict(cfg)
        c0['ki'] = [0.0] * len(cfg['joint_names'])
        p = sb.put_shared(f'{tag}_ki0.controller.json', json.dumps(c0))
    kp, kd, lim = (np.asarray(cfg[k], float) for k in ('kp', 'kd', 'torque_limit'))
    nj = len(cfg['joint_names'])
    fc = np.asarray(cfg.get('friction_coulomb', [0.0] * nj), float)
    flam = np.asarray(cfg.get('friction_lambda', [0.0] * nj), float)
    fvs = float(cfg.get('friction_vs', 0.01))
    prepared = []
    for case in cases:
        qpos, qvel = np.zeros(m.nq), np.zeros(m.nv)
        qpos[amap.qadr], qvel[amap.vadr] = case['q'], case['dq']
        references = [np.asarray(case[key]) for key in ('q_ref', 'dq_ref', 'ddq_ref')]
        expected, requested = ideal_ctrl(m, amap, qpos, qvel, *references, kp, kd, lim, fc, flam, fvs)
        prepared.append((qpos, qvel, references, expected, requested))
    try:
        rc = RemoteController(sb, venv_py, api, mjcf, p, os.path.join(work, f'{tag}_law.log'))
    except CandidateFailure as e:
        return 0.0, f'make_controller failed: {e}'
    worst, nok, sat, notes = 0.0, 0, 0, []
    try:
        for qpos, qvel, references, ui, tau_req in prepared:
            rc.reset()
            u, mut = rc.compute(0.0, qpos, qvel, *references)
            sat += bool(np.any(np.abs(tau_req) > lim))
            if u.shape != ui.shape:
                notes.append(f'ctrl length {u.shape} != nu {ui.shape}')
                continue
            err = float(np.max(np.abs(u - ui)) / max(1.0, float(np.max(np.abs(ui)))))
            worst = max(worst, err)
            nok += err <= 1e-6 and not mut
            if mut:
                notes.append('inputs modified')
    except CandidateFailure as e:
        notes.append(str(e)[:300])
    finally:
        rc.close()
    return nok / len(cases), (f'{nok}/{len(cases)} states exact (worst relative error {worst:.2e}; {sat} saturating cases) '
                              + '; '.join(notes[:2]))


def configured_law_cases(model, mapping, config, cases):
    """Zero-error reset states isolate the law with unchanged integral settings."""
    if not isinstance(cases, list) or not cases:
        raise EvaluationError('Missing reference positions for delivered-config law checks')
    count = len(mapping.names)
    limits = np.asarray(config['torque_limit'], float)
    friction = np.asarray(config.get('friction_coulomb', [0.0] * count), float)
    velocity_scale = float(config.get('friction_vs', 0.01))
    directions = np.where(np.arange(count) % 2, -1.0, 1.0)
    prepared = []
    for case in cases[:3]:
        for sign in (-1.0, 1.0):
            position = np.asarray(case['q'], float)
            velocity = sign * directions * 0.04
            data = mujoco.MjData(model)
            data.qpos[mapping.qadr] = position
            data.qvel[mapping.vadr] = velocity
            mujoco.mj_forward(model, data)
            inertia = np.zeros((model.nv, model.nv))
            mujoco.mj_fullM(model, data, inertia)
            controlled_inertia = inertia[np.ix_(mapping.vadr, mapping.vadr)]
            feedforward = friction * np.tanh(velocity / velocity_scale)
            target = sign * directions * 0.1 * limits
            residual = target - data.qfrc_bias[mapping.vadr] + data.qfrc_passive[mapping.vadr] - feedforward
            try:
                acceleration = np.linalg.solve(controlled_inertia, residual)
            except np.linalg.LinAlgError as error:
                raise CandidateFailure(f'Cannot evaluate controller law with singular model inertia: {error}') from error
            if not np.all(np.isfinite(acceleration)) or not np.all(np.isfinite(mapping.scale)) or np.any(mapping.scale == 0):
                raise CandidateFailure('Nonfinite model dynamics or invalid actuator scale in controller law check')
            prepared.append({'q': position.tolist(), 'dq': velocity.tolist(), 'q_ref': position.tolist(),
                             'dq_ref': velocity.tolist(), 'ddq_ref': acceleration.tolist()})
    return prepared


def delivered_robot_law(out, robot, model, mapping, config, cases, work, venv_py, sandbox):
    """Check the law on both delivered models, independent of identification accuracy."""
    api = os.path.join(out, 'api')
    config_path = os.path.join(out, 'stage2', 'config', f'{robot}.controller.json')
    nominal_path = os.path.join(out, 'stage2', 'models', robot, f'{robot}.xml')
    legacy = law_test(model, mapping, config, cases, work, robot, venv_py, api, nominal_path, sandbox)
    results = [('nominal ki=0', legacy)]
    for label in ('nominal', 'identified'):
        try:
            selected_model, selected_mapping, selected_path = model, mapping, nominal_path
            if label == 'identified':
                identification = jload(os.path.join(out, 'stage2', 'identification', f'{robot}.json'))
                relative_path = identification.get('identified_mjcf') if isinstance(identification, dict) else None
                if not isinstance(relative_path, str) or not relative_path:
                    raise CandidateFailure('Missing identified_mjcf path for controller law check')
                selected_path = os.path.realpath(os.path.join(out, relative_path))
                if not selected_path.startswith(os.path.realpath(out) + os.sep):
                    raise CandidateFailure('identified_mjcf must be inside OUT')
                assert_safe_mjcf(selected_path, sandbox.uid, sandbox.gid)
                selected_model = candidate_model(selected_path)
                selected_mapping = ArmMap(selected_model, config['joint_names'])
            probes = configured_law_cases(selected_model, selected_mapping, config, cases)
            value, detail = law_test(selected_model, selected_mapping, config, probes, work,
                                     f'{robot}_{label}_config', venv_py, api, selected_path, sandbox,
                                     cfg_path=config_path)
            friction = np.asarray(config.get('friction_coulomb', [0.0] * len(selected_mapping.names)), float)
            different = int(np.count_nonzero(friction != selected_model.dof_frictionloss[selected_mapping.vadr]))
            result = value, f'{detail}; config/model Coulomb differs on {different} joints'
        except CandidateFailure as error:
            result = 0.0, str(error)
        results.append((f'{label} delivered config', result))
    return (sum(result[0] for label, result in results) / len(results),
            ' | '.join(f'{label}: {result[1]}' for label, result in results))


def holds(m, rc, amap, cases, limit):
    oks, notes = 0, []
    for c in cases:
        ref = HoldRef(c['target'], c['duration'])
        N = int(round(c['duration'] / rc.control_period))
        res, fails = closed_loop(m, rc, amap, np.asarray(c['q0']), np.zeros(len(amap.names)), lambda k, t: ref.sample(t), N, limit)
        if res is None or res['ticks'] != N:
            notes.append(f"{c['name']}: {fails}")
            continue
        late = res['t'] >= 2.0 - 1e-9
        emax = float(np.max(np.abs(res['e'][late]))) if late.any() else float('inf')
        quality, success = combined_quality([emax], [1e-3], gated=bool(fails))
        oks += quality
        notes.append(f"{c['name']}: max|e| after 2 s {emax:.2e} rad; accuracy_success={success}"
                     f"{'; ' + '; '.join(fails) if fails else ''}")
    return oks / len(cases), ' | '.join(notes)


def tracks(m, rc, amap, cases, limit):
    oks, notes = 0, []
    for c in cases:
        ref = QuinticPath(c['waypoints'], c['durations'], c['hold_after'])
        N = int(round(ref.duration / rc.control_period))
        res, fails = closed_loop(m, rc, amap, np.asarray(c['waypoints'][0]), np.zeros(len(amap.names)),
                                 lambda k, t: ref.sample(t), N, limit)
        if res is None or res['ticks'] != N:
            notes.append(f"{c['name']}: {fails}")
            continue
        rms = float(np.max(np.sqrt(np.mean(res['e'] ** 2, axis=0))))
        mx = float(np.max(np.abs(res['e'])))
        fin = float(np.max(np.abs(res['e'][-1])))
        quality, success = combined_quality([rms, mx, fin], [2e-3, 5e-3, 1e-3], gated=bool(fails))
        oks += quality
        notes.append(f"{c['name']}: rms {rms:.2e} max {mx:.2e} final {fin:.2e}; accuracy_success={success}"
                     f"{'; ' + '; '.join(fails) if fails else ''}")
    return oks / len(cases), ' | '.join(notes)


REQUIRED_TS = ['t', 'q_ref', 'dq_ref', 'ddq_ref', 'q', 'dq', 'tau_requested', 'tau_applied', 'ctrl', 'qfrc_actuator',
               'ee_pos', 'ee_pos_ref', 'ncon']


def evidence(R, tag, out, rid, E, E2, m, amap, rc, cfg, work, venv_py, schema_dir, api,
             controller_error='controller unavailable'):
    from scoring import select_metric_paths
    EV = E2['evidence']
    runs = []
    for mp in select_metric_paths(glob.glob(os.path.join(out, 'stage2', 'results', rid, '*', 'metrics.json'))):
        rd = os.path.dirname(mp)
        try:
            met = jload(mp)
            ok, why = schema_ok(met, 'run_metrics', schema_dir)
            if not ok:
                raise CandidateFailure(why)
            try:
                with np.load(os.path.join(rd, 'timeseries.npz'), allow_pickle=False) as archive:
                    ts = {name: archive[name] for name in REQUIRED_TS if name in archive}
            except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError, EOFError, zipfile.BadZipFile, zlib.error) as error:
                raise CandidateFailure(f'Invalid timeseries archive: {error}') from error
            validate_timeseries(ts, met, E['arm_joints'], m.nu, m.opt.timestep, cfg)
            miss = [k for k in REQUIRED_TS if k not in ts]
            runs.append({'dir': rd, 'metrics': met, 'ts': ts, 'schema': why if not ok else '', 'missing': miss})
        except Exception as e:  # noqa: BLE001
            raise_evaluation_error(e)
            runs.append({'dir': rd, 'error': str(e)})
    good = [r for r in runs if 'error' not in r and not r['schema'] and not r['missing']]
    final = [r for r in good if not r['metrics'].get('diagnostic', False)]
    holds_ = [r for r in final if r['metrics']['kind'] == 'hold']
    tracks_ = [r for r in final if r['metrics']['kind'] == 'track']
    errs = []
    targets = {tuple(np.round(r['metrics'].get('target', []), 3)) for r in holds_}
    if len(targets) < EV['min_holds']:
        errs.append(f'{len(targets)} distinct hold targets (need {EV["min_holds"]})')
    if not any(np.max(np.abs(np.asarray(r['ts']['q'][0]) - np.asarray(r['metrics'].get('target', r['ts']['q_ref'][0])))) >= EV['offset_min_rad'] for r in holds_):
        errs.append('no hold run starts from an offset')
    lim = np.array([E['hard_limits'][j] for j in E['arm_joints']])
    vel = np.asarray(E['velocity'])
    multi = []
    for r in tracks_:
        ts = r['ts']
        span = np.ptp(np.asarray(ts['q_ref']), axis=0)
        ends = max(np.max(np.abs(ts['dq_ref'][0])), np.max(np.abs(ts['dq_ref'][-1])), np.max(np.abs(ts['ddq_ref'][0])), np.max(np.abs(ts['ddq_ref'][-1])))
        inlim = np.all(ts['q_ref'] >= lim[:, 0]) and np.all(ts['q_ref'] <= lim[:, 1]) and np.all(np.abs(ts['dq_ref']) <= vel)
        if np.sum(span >= 0.1) >= EV['multi_joint_min'] and ends <= 1e-6 and inlim:
            multi.append(r)
    if len(multi) < EV['min_tracks']:
        errs.append('no multi-joint tracking run with zero endpoint velocity/acceleration inside the limits')
    bad = [os.path.basename(r['dir']) + ': ' + (r.get('error') or r['schema'] or f"missing {r['missing']}") for r in runs if r not in good]
    R.add(f'{tag}.evidence_runs', 1, not errs and not bad and bool(good), '; '.join(errs + bad[:3]) or
          f'{len(holds_)} hold and {len(tracks_)} tracking runs (+{len(good) - len(final)} diagnostic)')
    # recomputed metrics == metrics.json
    mism = list(bad)
    for r in good:
        met, ts = r['metrics'], r['ts']
        per, agg = run_metrics(ts, met['torque_limit'], met['settle_band_rad'])
        for k, v in per.items():
            if not close(met['per_joint'].get(k), v, 1e-6, 1e-9):
                mism.append(f"{os.path.basename(r['dir'])}.per_joint.{k}")
        for k, v in agg.items():
            if not close(met['aggregate'].get(k), v, 1e-6, 1e-9):
                mism.append(f"{os.path.basename(r['dir'])}.aggregate.{k}")
        mism.extend(f"{os.path.basename(r['dir'])}: {error}" for error in torque_errors(ts, met, amap.act, amap.scale))
    R.add(f'{tag}.evidence_metrics', 1, bool(good) and not mism, '; '.join(mism[:6]) or f'{len(good)} runs: metrics reproduce from timeseries.npz')
    # re-simulation of logged runs with the canonical loop
    if rc is None:
        R.add(f'{tag}.evidence_resim', 1.5, 0, controller_error)
        return
    if bad:
        R.add(f'{tag}.evidence_resim', 1.5, 0, 'Selected log data invalid; replay unverified: ' + '; '.join(bad[:3]))
        return
    todo = (holds_[:2] + multi[:1])[:EV['resim_max_runs']]
    oks, notes = 0, []
    for r in todo:
        ts = r['ts']
        K = len(ts['t'])
        try:
            res, fails = closed_loop(m, rc, amap, np.asarray(ts['q'][0]), np.asarray(ts['dq'][0]),
                                     lambda k, t: (ts['q_ref'][k], ts['dq_ref'][k], ts['ddq_ref'][k]), K, E['effort'])
            failures = replay_errors(ts, res, fails, EV['resim_tol_rad'])
            failures.extend(torque_errors(ts, r['metrics'], amap.act, amap.scale))
        except CandidateFailure as e:
            failures = [str(e)[:200]]
        ok = not failures
        oks += ok
        phases = actuator_force_phases(ts['qfrc_actuator'], res['tau_before_update'], res['tau']) if not failures else ()
        notes.append(f"{os.path.basename(r['dir'])}: " + ('; '.join(failures) if failures else
                     f'all {K} ticks verified: q, dq, ctrl, torque, time; qfrc_actuator phase={"/".join(phases)}; no replay failures'))
    R.add(f'{tag}.evidence_resim', 1.5, oks / len(todo) if todo else 0, ' | '.join(notes) or 'no runs to re-simulate')


# ====================================================================== Stage 3
def bin_cmd(out, name):
    p = os.path.join(out, 'bin', name)
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else None


def stage3(R, out, H, work, venv_py, schema_dir, sb):
    planner_targets, planner_source_failure = None, None
    from refcheck import RefChecker
    E3 = H['stage3']
    scenes = {s['scene_id']: s for s in (required_json(os.path.join(H['dir'], s['file'])) for s in E3['scenes'])}
    # the hidden scene files are sealed root-only; the sandboxed bins get readable copies in the exchange dir
    scene_path = {s['scene_id']: sb.put_shared(f"scene_{s['scene_id']}.json", open(os.path.join(H['dir'], s['file'])).read())
                  for s in E3['scenes']}
    eps = E3['validation_eps_m']
    for rid, E in E3['robots'].items():
        tag = f'S3.{rid}'
        # ---------- MuJoCo scene builder
        exe = bin_cmd(out, 'mujoco_build_scene')
        vals, notes = [], []
        for sid in E3['mujoco_scene_ids']:
            S = scenes[sid]
            xml = sb.share_path(f'{rid}_{sid}.xml')
            if exe is None:
                vals.append(0)
                notes.append('OUT/bin/mujoco_build_scene missing or not executable')
                break
            rc, o, e = sb.run([exe, rid, scene_path[sid], xml], 180, tag='build', isolate_net=True)
            try:
                if rc != 0:
                    raise CandidateFailure(f'exit {rc}: {e[-300:]}')
                assert_safe_mjcf(xml, sb.uid, sb.gid)
                base_names = delivered_frame_names(out, rid, 'base_body', E['base_body'])
                tip_names = delivered_frame_names(out, rid, 'ee_body', 'tool0' if rid == 'ur5e' else 'fr3_hand_tcp')
                v, why = check_mjcf_scene(xml, S, rid, E, base_names, tip_names)
                if v:
                    checker = RefChecker(H['ref_models'], E['ref_spec'], S,
                                         obstacle_offset=S['collision']['obstacle_margin'])
                    queries = next((query for query in E3['check_states'][rid] if query['scene'] == sid), {})
                    geometry_errors = generated_geometry_errors(candidate_model(xml), S, [checker], [''],
                                                                 queries.get('states', []), queries.get('categories', []))
                    if geometry_errors:
                        v, why = 0, '; '.join(geometry_errors)
            except Exception as ex:  # noqa: BLE001
                raise_evaluation_error(ex)
                v, why = 0, str(ex)[:300]
            vals.append(v)
            notes.append(f'{sid}: {why}')
        R.add(f'{tag}.mjcf_scene', 1.5, float(np.mean(vals)) if vals else 0, ' | '.join(notes))
        # ---------- check_states against labeled states/edges
        exe = bin_cmd(out, 'check_states')
        cats = {}
        for P in E3['check_states'][rid]:
            q = {'schema': 'ale.stage3.check_queries/1', 'states': P['states'], 'edges': P['edges']}
            qp = sb.put_shared(f"{rid}_{P['scene']}_q.json", json.dumps(q))
            rp = sb.share_path(f"{rid}_{P['scene']}_r.json")
            got_s, got_e, why = None, None, ''
            if exe is None:
                why = 'OUT/bin/check_states missing'
            else:
                rc, o, e = sb.run([exe, rid, scene_path[P['scene']], qp, rp], 900, tag='check', isolate_net=True)
                try:
                    res = jload(rp)
                    ok, why = schema_ok(res, 'check_results', schema_dir)
                    if ok and len(res['state_valid']) == len(P['states']) and len(res['edge_valid']) == len(P['edges']):
                        got_s, got_e = res['state_valid'], res['edge_valid']
                        if not res['planning_eps_m'] <= 0.02 + 1e-12:
                            why, got_s, got_e = f"planning_eps_m {res['planning_eps_m']} > 0.02", None, None
                    elif ok:
                        why = 'result lengths differ from the queries'
                except Exception as ex:  # noqa: BLE001
                    raise_evaluation_error(ex)
                    why = f'exit {rc}: {str(ex)[:120]} {e[-200:]}'
            for i, (lab, cat) in enumerate(zip(P['labels'], P['categories'])):
                cats.setdefault(cat, []).append(None if got_s is None else (bool(got_s[i]) == lab))
            for i, (lab, cat) in enumerate(zip(P['edge_labels'], P['edge_categories'])):
                cats.setdefault(cat, []).append(None if got_e is None else (bool(got_e[i]) == lab))
            if why:
                cats.setdefault('_errors', []).append(why)
        static_cases = obstacle_cases(H, rid)
        static_checks = check_cases(sb, exe, static_cases,
                                    lambda obj, name: schema_ok(obj, name, schema_dir), robot=rid)
        for result in static_checks:
            cats.setdefault(result['category'], []).append(result['pass'])
        errors = cats.pop('_errors', [])
        for cat, w in E3['category_weights'].items():
            r = cats.get(cat, [])
            n_ok = sum(1 for x in r if x)
            frac = n_ok / len(r) if r else 0.0
            need = 1.0      # v4 tightened: labels are deterministic and the reference is exact
            static_notes = '; '.join(result['detail'] for result in static_checks if result['category'] == cat)
            R.add(f'{tag}.check_{cat}', w, frac >= need - 1e-12, f'{n_ok}/{len(r)} correct (need {need:.0%}) {"; ".join(errors[:1])}; {static_notes}')
        # ---------- robot planning with bin/plan on hidden problems
        exe = bin_cmd(out, 'plan')
        for planner in ('astar', 'rrt'):
            probs = [p for p in E3['robot_planning'] if p['robot'] == rid and p['planner'] == planner]
            groups, notes = {}, []
            for p in probs:
                req = {'schema': 'ale.stage3.plan_request/1', 'planner': planner, 'model_id': rid,
                       'scene': scene_path[p['scene']], 'joint_names': E['arm_joints'], 'lower': E['lower'],
                       'upper': E['upper'], 'continuous': [False] * len(E['arm_joints']),
                       'start': p['start'], 'goal': p['goal'], 'settings': p['settings'], 'budget': p['budget']}
                rq = sb.put_shared(f"{p['id']}_req.json", json.dumps(req))
                rs = sb.share_path(f"{p['id']}_res.json")
                ok, why = False, ''
                measurement_note = ''
                if exe is None:
                    why = 'OUT/bin/plan missing'
                else:
                    t0 = time.time()
                    measurement = sb.share_path(f'{p["id"]}_measurement.jsonl')
                    call_measurement = sb.share_path(f'{p["id"]}_planning_calls.jsonl')
                    if os.path.exists(call_measurement):
                        os.unlink(call_measurement)
                    if os.path.exists(measurement):
                        os.unlink(measurement)
                    rc, e = None, ''
                    try:
                        if planner_source_failure is not None:
                            raise planner_source_failure
                        if planner_targets is None:
                            try:
                                planner_targets = discover_targets(sb, venv_py, os.path.join(out, 'api'))
                            except CandidateFailure as error:
                                planner_source_failure = error
                                raise
                        rc, o, e = sb.run([exe, rq, rs], p['budget']['max_time_s'] + 90, tag='plan', isolate_net=True,
                                        timing_path=measurement, env=timing_environment(sb, planner_targets, call_measurement))
                        validate_command_exit(rc)
                        res = jload(rs)
                        sok, why = schema_ok(res, 'plan_result', schema_dir)
                        if sok:
                            validate_plan_result(res, len(E['arm_joints']), lambda obj, name: schema_ok(obj, name, schema_dir), planner=planner)
                        if sok and res['status'] == 'success' and res['path']:
                            command_time, _ = read_plan_measurement(measurement)
                            planning_time = read_cli_measurement(call_measurement)
                            measurement_note = (f'command {command_time:.6f}s; measured planning {planning_time:.6f}s; '
                                                f'reported planning {res["planning_time_s"]:.6f}s; ')
                            validate_cli_budget(res, req['budget'], command_time, planning_time)
                            ok, why = validate_robot_path(RefChecker, H, rid, E, scenes[p['scene']], res, p, eps, planner)
                        elif sok:
                            why = f"status {res['status']}: {res.get('reason', '')[:100]}"
                    except Exception as ex:  # noqa: BLE001
                        raise_evaluation_error(ex)
                        why = f'exit {rc} after {time.time() - t0:.0f}s: {str(ex)[:100]} {e[-200:]}'
                groups.setdefault(p['group'], []).append(ok)
                notes.append(f"{p['id']}: {'OK' if ok else 'FAIL'} {measurement_note}{why[:140]}")
            if planner == 'astar':
                v = np.mean([all(g) for g in groups.values()]) if groups else 0
            else:
                v = np.mean([sum(g) >= 2 for g in groups.values()]) if groups else 0
            safety = planning_cases(sb, exe, static_cases, lambda obj, name: schema_ok(obj, name, schema_dir),
                                    req, robot=rid, planner=planner)
            notes.extend(result['detail'] for result in safety)
            R.add(f'{tag}.plan_{planner}', 2, v if all(result['pass'] for result in safety) else 0, ' | '.join(notes))
        # ---------- regression cases (5.3)
        R.add(f'{tag}.regression', 1, *regression(RefChecker, out, rid, E, H, eps, schema_dir))
    planner_api(R, out, E3, work, venv_py, sb, schema_dir)
    benchmark(R, RefChecker, out, H, E3, eps, schema_dir, work)


def check_mjcf_scene(xml, S, rid, E, base_names, tip_names):
    m = candidate_model(xml)
    d = mujoco.MjData(m)
    mujoco.mj_kinematics(m, d)
    marg = S['collision']['obstacle_margin']
    errs = []
    for j in E['arm_joints']:
        if mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) < 0:
            errs.append(f'joint {j} missing')
    for o in S['obstacles']:
        g = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"obs_{o['id']}")
        b = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, f"obs_{o['id']}")
        if g < 0 or b < 0:
            errs.append(f"obs_{o['id']} geom/body missing")
            continue
        if m.body_weldid[b] != 0 or m.geom_bodyid[g] != b or m.body_geomnum[b] != 1:
            errs.append(f"obs_{o['id']} geom must belong to its single-geom static body")
        if o['type'] == 'box':
            want_t, want_s = mujoco.mjtGeom.mjGEOM_BOX, [s / 2 + marg for s in o['size']]
        else:
            want_t, want_s = mujoco.mjtGeom.mjGEOM_CYLINDER, [o['radius'] + marg, o['length'] / 2 + marg]
        if m.geom_type[g] != want_t:
            errs.append(f"obs_{o['id']} type {m.geom_type[g]}")
            continue
        if not serialized_array_equal(m.geom_size[g][:len(want_s)], want_s, absolute=1e-6, relative=0):
            errs.append(f"obs_{o['id']} size {m.geom_size[g][:len(want_s)].tolist()} (expected {want_s})")
        T = pose_T(o['pose'])
        dp = float(np.linalg.norm(d.geom_xpos[g] - T[:3, 3]))
        dr = rot_angle(d.geom_xmat[g].reshape(3, 3), T[:3, :3])
        if dp > 1e-6 or dr > 1e-6:
            errs.append(f"obs_{o['id']} pose error {dp:.1e} m {dr:.1e} rad")
    Tb = pose_T(S['robots'][rid]['base_transform'])
    if not matching_frame(m, d, base_names, Tb[:3, 3], Tb[:3, :3], 1e-6):
        errs.append('robot base frame missing or not at the scene base_transform')
    tool = S['tools'].get(rid, {})
    if tool.get('type') == 'attached_primitives':
        names = tip_names if tool['link'] == ('tool0' if rid == 'ur5e' else 'fr3_hand_tcp') else [tool['link']]
        tool_frames = []
        for name in names:
            for kind in (None, 'site'):
                try:
                    tool_frames.append(frame_group(m, d, name, kind))
                except CandidateFailure:
                    continue
        for sh in tool['shapes']:
            found = False
            for tool_group, tool_position, tool_rotation, g in (
                    (*frame, geom) for frame in tool_frames for geom in range(m.ngeom)):
                b = m.geom_bodyid[g]
                if m.body_weldid[b] != tool_group:
                    continue
                if sh['type'] == 'cylinder':
                    ok_t = m.geom_type[g] == mujoco.mjtGeom.mjGEOM_CYLINDER and serialized_array_equal(m.geom_size[g][:2], [sh['radius'], sh['length'] / 2], absolute=1e-6, relative=0)
                else:
                    ok_t = m.geom_type[g] == mujoco.mjtGeom.mjGEOM_BOX and serialized_array_equal(m.geom_size[g], np.asarray(sh['size']) / 2, absolute=1e-6, relative=0)
                if not ok_t:
                    continue
                Tl = np.eye(4)
                Tl[:3, :3], Tl[:3, 3] = tool_rotation, tool_position
                Tg = np.eye(4)
                Tg[:3, :3], Tg[:3, 3] = d.geom_xmat[g].reshape(3, 3), d.geom_xpos[g]
                rel = np.linalg.inv(Tl) @ Tg
                want = pose_T(sh['pose'])
                if np.linalg.norm(rel[:3, 3] - want[:3, 3]) <= 1e-6 and rot_angle(rel[:3, :3], want[:3, :3]) <= 1e-6:
                    found = True
            if not found:
                errs.append(f"tool shape {sh['id']} not found on {tool['link']}")
    return (not errs), ('; '.join(errs[:5]) or f"{len(S['obstacles'])} obstacles, base and tool match")


def validate_robot_path(RefChecker, H, rid, E, scene, res, p, eps, planner):
    from benchmark_checks import path_values
    path_values(res['path'], len(E['arm_joints']))
    P = np.asarray(res['path'], float)
    if P.ndim != 2 or P.shape[1] != len(E['arm_joints']):
        return False, f'path shape {P.shape}'
    if np.max(np.abs(P[0] - p['start'])) > 1e-9 or np.max(np.abs(P[-1] - p['goal'])) > 1e-9:
        return False, 'path does not start/end at the exact start/goal'
    if np.any(P < np.asarray(E['lower']) - 1e-9) or np.any(P > np.asarray(E['upper']) + 1e-9):
        return False, 'waypoint outside the MoveIt bounds'
    L = float(np.sum(np.linalg.norm(np.diff(P, axis=0), axis=1)))
    try:
        validate_reported_cost(res, L)
    except CandidateFailure as error:
        return False, str(error)
    if planner == 'astar':
        h = p['settings']['resolution']
        h = np.broadcast_to(np.asarray(h, float), (len(E['arm_joints']),))
        ok, why = lattice_report(P, p['start'], p['goal'], p['settings']['origin'], h, [False] * len(h))
        if not ok:
            return False, f'A* path not on the lattice: {why}'
    ck = RefChecker(H['ref_models'], E['ref_spec'], scene, obstacle_offset=0.0)
    ok, why = ck.path_valid(P, eps)
    return ok, (f'{len(P)} waypoints, length {L:.3f} rad; ' + why)


def regression(RefChecker, out, rid, E, H, eps, schema_dir):
    from benchmark_checks import path_values
    p = os.path.join(out, 'stage3', 'results', f'regression_{rid}.json')
    try:
        reg = jload(p)
        ok, why = schema_ok(reg, 'regression', schema_dir)
        if not ok:
            return 0, why
        scene = jload(os.path.join(out, reg['scene']))
        ok, why = schema_ok(scene, 'scene', schema_dir)
        if not ok:
            return 0, f"regression scene: {why}"
        if rid not in scene['robots']:
            raise CandidateFailure(f'Regression scene omits robot {rid}')
    except Exception as e:  # noqa: BLE001
        raise_evaluation_error(e)
        return 0, f'{p}: {e}'
    ck = RefChecker(H['ref_models'], E['ref_spec'], scene, obstacle_offset=scene['collision']['obstacle_margin'])
    ee = set(E['ee_bodies'])
    got, notes = 0, []
    cases = {c['case']: c for c in reg['cases']}
    for k in (1, 2, 3, 4, 5):
        c = cases.get(k)
        if c is None:
            notes.append(f'case {k} missing')
            continue
        try:
            if k == 5:
                if 'edge' not in c or any(len(point) != ck.n for point in c['edge']):
                    raise CandidateFailure('Regression edge missing or has wrong dimensions')
                path_values(c['edge'], ck.n)
                a, b = (np.asarray(x, float) for x in c['edge'])
                ok = ck.valid(a) and ck.valid(b) and not ck.edge_valid(a, b, eps)
            else:
                if 'q' not in c or len(c['q']) != ck.n:
                    raise CandidateFailure('Regression configuration missing or has wrong dimensions')
                path_values([c['q'], c['q']], ck.n)
                # self-contact between ANY non-adjacent links counts (a submission may legitimately revoke an SRDF
                # exemption after its ACM review); obstacles inflated by the scene margin
                col = ck.collisions(np.asarray(c['q'], float), self_pairs='all' if k == 4 else 'checked')
                obs = [x for x in col if x[0] == 'obstacle']
                selfc = [x for x in col if x[0] == 'self']
                is_ee = lambda gname: gname.startswith('tool:') or ck.geom_body.get(gname) in ee
                if k == 1:
                    ok = not col
                elif k == 2:
                    ok = bool(obs) and not any(is_ee(x[1]) for x in obs) and not selfc
                elif k == 3:
                    ok = any(is_ee(x[1]) for x in obs)
                else:
                    ok = bool(selfc) and not obs
            rep = [c.get('mujoco_valid'), c.get('moveit_valid')]
            want = k == 1
            ok = ok and all(r is want for r in rep)
        except Exception as e:  # noqa: BLE001
            raise_evaluation_error(e)
            ok = False
            notes.append(f'case {k}: {e}')
        got += ok
        notes.append(f"case {k}: {'verified' if ok else 'NOT verified'}")
    return got / 5, ', '.join(notes)


def planner_api(R, out, E3, work, venv_py, sb, schema_dir):
    api = os.path.join(out, 'api')
    probs = E3['planner_api']
    specs = [('S3.api.astar_optimal', 2.5), ('S3.api.astar_status', 1.5), ('S3.api.rrt_success', 1.5),
             ('S3.api.rrt_deterministic', 0.5), ('S3.api.rrt_status', 0.5)]
    if not os.path.isfile(os.path.join(api, 'planner_api.py')):
        for c, w in specs:
            R.add(c, w, 0, 'OUT/api/planner_api.py missing')
        return
    # the obstacle set and expected costs stay here; the sandboxed shim only gets each request and answers
    # via the collision service (plan_service.PlannerService)
    svc = PlannerService(sb, venv_py, api, os.path.join(work, 'planner_api.log'))
    try:
        got = {p['id']: svc.run_problem(p) for p in probs}
    finally:
        svc.close()
    buckets = {k: [] for k, _ in specs}
    paths = {}
    for p in probs:
        r = got.get(p['id'], {})
        res = r.get('result') or {}
        ex = p['expect']
        ck = from_spec(p['checker'])
        req = p['request']
        why = r.get('error', '')[-200:]
        valid = False
        if 'result' in r:
            try:
                validate_plan_result(res, len(req['start']), lambda obj, name: schema_ok(obj, name, schema_dir), planner=req['planner'])
                validate_budget(res, req['budget'], r['planning_time_s'], r['checker_state_queries'])
                valid = True
            except CandidateFailure as error:
                why = str(error)
        status = res.get('status') if isinstance(res, dict) else None
        if not valid:
            ok = False
        elif ex['status'] == 'success':
            ok = status == 'success' and isinstance(res.get('path'), list) and len(res['path']) >= 2
            if ok:
                P = res['path']
                ok = ck.path_valid(P) and np.max(np.abs(ck.delta(P[0], req['start']))) <= 1e-9 and np.max(np.abs(ck.delta(P[-1], req['goal']))) <= 1e-9
                cost = ck.path_cost(P)
                why = f'cost {cost:.6f}' + ('' if ok else ' (invalid path or inexact endpoints)')
                if ok and req['planner'] == 'astar':
                    h = np.broadcast_to(np.asarray(req['settings']['resolution'], float), (len(req['start']),))
                    lok, lwhy = lattice_report(P, req['start'], req['goal'], req['settings']['origin'], h, req['continuous'])
                    ok = lok and abs(cost - ex['optimal_cost']) <= 1e-6 * max(1.0, ex['optimal_cost'])
                    why = f"cost {cost:.6f} vs optimum {ex['optimal_cost']:.6f}; {lwhy}"
                if ok:
                    try:
                        validate_reported_cost(res, cost)
                    except CandidateFailure as error:
                        ok, why = False, str(error)
                if ok:
                    paths[p['id']] = P
            else:
                why = f'status {status} {res.get("reason", "")[:80] if isinstance(res, dict) else ""} {why}'
        else:
            ok = status == ex['status']
            why = f'status {status} (expected {ex["status"]}) {why}'
        key = {('astar', True): 'S3.api.astar_optimal', ('astar', False): 'S3.api.astar_status',
               ('rrt', True): 'S3.api.rrt_success', ('rrt', False): 'S3.api.rrt_status'}[(req['planner'], ex['status'] == 'success')]
        buckets[key].append((p['id'], ok, why))
    # determinism: same seed and request -> same path; different seeds -> at least one different path
    det = []
    for a, b, same in E3['planner_api_determinism']:
        if not same:
            continue
        if a in paths and b in paths:
            eq = np.asarray(paths[a]).shape == np.asarray(paths[b]).shape and np.array_equal(np.asarray(paths[a]), np.asarray(paths[b]))
            det.append((f'{a}~{b}', eq == same, 'identical' if eq else 'different'))
        else:
            det.append((f'{a}~{b}', False, 'missing path'))
    buckets['S3.api.rrt_deterministic'] = det
    for c, w in specs:
        items = buckets[c]
        frac = sum(1 for _, ok, _ in items if ok) / len(items) if items else 0.0
        R.add(c, w, frac if c != 'S3.api.rrt_deterministic' else float(frac == 1.0),
              ' | '.join(f"{i}:{'OK' if ok else 'FAIL'} {why[:90]}" for i, ok, why in items))


def benchmark(R, RefChecker, out, H, E3, eps, schema_dir, work):
    from benchmark_checks import audit_runs, benchmark_categories, benchmark_problem, benchmark_scenarios, validation_claim_supported
    B = E3['benchmark']
    cfgp = os.path.join(out, 'stage3', 'config', 'benchmark.json')
    sump = os.path.join(out, 'stage3', 'results', 'benchmark', 'summary.json')
    specs = [('S3.bench.scenarios', 1.5), ('S3.bench.runs', 1), ('S3.bench.paths_valid', 2), ('S3.bench.consistency', 1)]
    try:
        cfg, summ = jload(cfgp), jload(sump)
        for obj, nm in ((cfg, 'benchmark_config'), (summ, 'benchmark_summary')):
            ok, why = schema_ok(obj, nm, schema_dir)
            if not ok:
                raise CandidateFailure(why)
    except Exception as e:  # noqa: BLE001
        raise_evaluation_error(e)
        for c, w in specs:
            R.add(c, w, 0, f'benchmark config/summary: {e}')
        return
    try:
        assignments = benchmark_scenarios(cfg, E3['robots'], summ['rows'])
        for model, robot in E3['robots'].items():
            for scene in assignments[model]:
                benchmark_problem(cfg, model, scene, len(robot['arm_joints']))
    except CandidateFailure as error:
        for criterion, weight in specs:
            R.add(criterion, weight, 0, f'benchmark problem: {error}')
        return
    notes = benchmark_categories(assignments)
    ok_sc = not notes
    scen = {}
    for s in cfg['scenarios']:
        try:
            S = jload(os.path.join(out, s['scene_file']))
            ok, why = schema_ok(S, 'scene', schema_dir)
            if not ok:
                raise CandidateFailure(why)
            scen[s['scene_id']] = (s, S)
        except Exception as e:  # noqa: BLE001
            raise_evaluation_error(e)
            ok_sc = False
            notes.append(f"{s['scene_id']}: {e}")
    def problem(model, sid):
        pp = benchmark_problem(cfg, model, sid, len(E3['robots'][model]['arm_joints']))
        return np.asarray(pp['start'], float), np.asarray(pp['goal'], float)
    for rid, E in E3['robots'].items():
        for sid, (s, S) in scen.items():
            if sid not in assignments[rid]:
                continue
            st, gl = problem(rid, sid)
            if rid not in S['robots']:
                ok_sc = False
                notes.append(f'{rid}/{sid}: scene omits selected robot')
                continue
            ck = RefChecker(H['ref_models'], E['ref_spec'], S, obstacle_offset=S['collision']['obstacle_margin'])
            if not (ck.valid(st) and ck.valid(gl)):
                ok_sc = False
                notes.append(f'{rid}/{sid}: start or goal invalid')
                continue
            if s['requirement'] in ('direct_edge_blocked', 'constrained') and ck.edge_valid(st, gl, eps):
                ok_sc = False
                notes.append(f'{rid}/{sid}: the direct joint-space edge is NOT blocked')
            if s['requirement'] == 'constrained' and len([o for o in S['obstacles'] if o['id'] != 'floor']) < 3:
                ok_sc = False
                notes.append(f'{rid}/{sid}: fewer than 3 obstacles besides the floor')
    R.add('S3.bench.scenarios', 1.5, ok_sc, '; '.join(notes[:6]) or
          f'{len(scen)} scenarios meet their requirements for their declared robots; all robots cover all three categories')
    audit = audit_runs(out, cfg, summ, E3['robots'],
                       lambda value, schema: schema_ok(value, schema, schema_dir), B['min_rrt_seeds'])
    R.add('S3.bench.runs', 1, audit['runs_ok'], '; '.join(audit['run_notes']) or
          f"All {audit['rows']} runs present; A* + {len(cfg['rrt']['seeds'])} RRT seeds per robot/scenario")
    n_valid, bad_paths = 0, []
    ckcache, path_cache = {}, {}
    t_start = time.time()
    for item in audit['paths']:
        row, document = item['row'], item['document']
        key = (row['model_id'], row['scene_id'])
        if key[1] not in scen:
            continue
        points = np.asarray(document['waypoints'], float)
        geometry_key = key + (hashlib.sha256(points.tobytes()).digest(),)
        if geometry_key not in path_cache:
            if key not in ckcache:
                ckcache[key] = RefChecker(H['ref_models'], E3['robots'][key[0]]['ref_spec'],
                                         scen[key[1]][1], obstacle_offset=0.0)
            if len(path_cache) >= 512:
                path_cache.pop(next(iter(path_cache)))
            checker = ckcache[key]
            path_cache[geometry_key] = (checker.path_valid(points, eps) if all(checker.in_bounds(point) for point in points)
                                       else (False, 'saved waypoint outside the reference joint bounds'))
        valid, reason = path_cache[geometry_key]
        n_valid += bool(valid)
        if not valid:
            if len(bad_paths) < 8:
                bad_paths.append(f"{item['label']}: {reason[:100]}")
        if not validation_claim_supported(document['valid'], valid):
            audit['consistent'] = False
            if len(audit['notes']) < 8:
                audit['notes'].append(f"{item['label']}: recorded validity disagrees with independent check")
    n_paths = audit['required_paths']
    R.add('S3.bench.paths_valid', 2, n_valid / n_paths if n_paths else 0,
          f'{n_valid}/{n_paths} required saved paths valid; {len(audit["paths"])} structurally valid files checked; '
          f'exact meshes at {eps} m ({time.time() - t_start:.0f}s); ' + '; '.join(bad_paths + audit['notes'][:3]))
    R.add('S3.bench.consistency', 1, audit['consistent'], '; '.join(audit['notes']) or
          f"All {audit['rows']} rows checked against result, raw/final paths, settings and measured statistics")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('stage', choices=['stage2', 'stage3', 'stage4'])
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--hidden', required=True)
    ap.add_argument('--work', required=True)
    ap.add_argument('--venv-python', required=True)
    ap.add_argument('--model-limits', required=True)
    ap.add_argument('--schemas', required=True)
    ap.add_argument('--result', required=True)
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    from reference_contract import validate_reference
    references = validate_reference(a.hidden)
    H = {'dir': a.hidden, 'ref_models': os.path.join(a.hidden, 'ref_models'), a.stage: references[a.stage]}
    from model_bounds import adapt_cell, adapt_stage3
    actual_limits = required_json(a.model_limits)
    if a.stage == 'stage3':
        H[a.stage] = adapt_stage3(H[a.stage], actual_limits)
    elif a.stage == 'stage4':
        H[a.stage] = adapt_cell(H[a.stage], actual_limits)
        H['stage3'] = adapt_stage3(references['stage3'], actual_limits)
    if a.stage == 'stage2':
        H['stage2_real'] = required_json(os.path.join(a.hidden, 'stage2_real.json'))
    R = Rec(STAGE_OF[a.stage])
    infra, notes = [], []
    sb = None
    try:
        for robot in ('ur5e', 'fr3'):
            reference_model(os.path.join(H['ref_models'], robot, f'{robot}.xml'))
        sb = Sandbox(runtime_python=a.venv_python)
        {'stage2': stage2, 'stage3': stage3, 'stage4': stage4}[a.stage](R, a.out_dir, H, a.work, a.venv_python, a.schemas, sb)
    except Exception:  # noqa: BLE001 - an exception here is an evaluator defect
        infra.append(traceback.format_exc()[-3000:])
    finally:
        if sb is not None:
            sb.cleanup()
    json.dump({'checks': R.items, 'infra_errors': infra, 'notes': notes, 'provenance': R.provenance}, open(a.result, 'w'), indent=1)



# ====================================================================== Stage 4 (the shared cell), MuJoCo / FCL side
def stage4(R, out, H, work, venv_py, schema_dir, sb):
    from cellref import CellRefChecker
    E4 = H['stage4']
    J = E4['joint_names']
    static_cases = cell_cases(H)
    static_checks = check_cases(sb, bin_cmd(out, 'check_cell_states'), static_cases,
                                lambda obj, name: schema_ok(obj, name, schema_dir))
    static_request = {'schema': 'ale.stage4.cell_plan_request/1', 'joint_names': J, 'seed': 0,
                      'budget': E4['cells'][0]['problems'][0]['budget']}
    safety = planning_cases(sb, bin_cmd(out, 'cell_plan'), static_cases,
                            lambda obj, name: schema_ok(obj, name, schema_dir), static_request)
    for X in E4['cells']:
        tag = f"S4.{X['cell_id']}"
        cell = required_json(os.path.join(H['dir'], X['cell_file']))
        cp = sb.put_shared(f"cell_{X['cell_id']}.json", json.dumps(cell))
        m_ = float(cell['collision']['obstacle_margin'])
        # ---------- MuJoCo cell model
        exe = bin_cmd(out, 'mujoco_build_cell')
        v, why = 0.0, 'OUT/bin/mujoco_build_cell missing or not executable'
        if exe:
            xml = sb.share_path(f"cell_{X['cell_id']}.xml")
            rc, o, e = sb.run([exe, cp, xml], 180, tag='cell_build', isolate_net=True)
            try:
                if rc != 0:
                    raise CandidateFailure(f'exit {rc}: {e[-300:]}')
                assert_safe_mjcf(xml, sb.uid, sb.gid)
                m = candidate_model(xml)
                d = mujoco.MjData(m)
                errs = []
                jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j) for j in J]
                if min(jid) < 0:
                    raise CandidateFailure(f'joints missing: {[j for j, i in zip(J, jid) if i < 0][:4]}')
                mujoco.mj_kinematics(m, d)
                for o in cell['obstacles']:
                    g = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"obs_{o['id']}")
                    if g < 0:
                        errs.append(f"geom obs_{o['id']} missing"); continue
                    T = pose_T(o['pose'])
                    exp = (np.asarray(o['size']) + 2 * m_) / 2 if o['type'] == 'box' else np.array([o['radius'] + m_, o['length'] / 2 + m_])
                    if (np.abs(d.geom_xpos[g] - T[:3, 3]).max() > 1e-6 or rot_angle(d.geom_xmat[g].reshape(3, 3), T[:3, :3]) > 1e-6
                            or not serialized_array_equal(m.geom_size[g][:len(exp)], exp, absolute=1e-6, relative=0)):
                        errs.append(f"obs_{o['id']} pose/size")
                nok = 0
                for c in X['fk_cases']:
                    d.qpos[:] = 0
                    for j, qv in zip(jid, c['q']):
                        d.qpos[m.jnt_qposadr[j]] = qv
                    mujoco.mj_kinematics(m, d)
                    ok = True
                    for robot, key, prefix in (('ur5e', 'ur_tool0', 'ur_'), ('fr3', 'fr3_hand_tcp', '')):
                        names = delivered_frame_names(out, robot, 'ee_body', key, prefix)
                        ok &= matching_frame(m, d, names, c[key]['position'], np.asarray(c[key]['R']), 1e-5)
                    nok += ok
                if nok < len(X['fk_cases']):
                    errs.append(f"world FK of ur_tool0/fr3_hand_tcp: {nok}/{len(X['fk_cases'])} configurations within 1e-5")
                checker = CellRefChecker(H['ref_models'], E4['spec_ur'], E4['spec_fr'], cell, obstacle_offset=m_)
                errs.extend(generated_geometry_errors(m, cell, [checker.ur, checker.fr], ['ur_', ''],
                                                       X['states'], X['categories']))
                v, why = (0.0 if errs else 1.0), ('; '.join(errs[:5]) or
                    'Static obstacle ownership/types, both arms/fixed fingers/tool collision geometry at three poses, '
                    'both tip FK and generated-model collision queries match')
            except Exception as ex:  # noqa: BLE001
                raise_evaluation_error(ex)
                v, why = 0.0, str(ex)[:300]
        R.add(f'{tag}.mj_cell', 1.5, v, why)
        # ---------- check_cell_states on labeled states and edges
        exe = bin_cmd(out, 'check_cell_states')
        got_s, got_e, why = None, None, ''
        if exe is None:
            why = 'OUT/bin/check_cell_states missing'
        else:
            q = {'schema': 'ale.stage3.check_queries/1', 'states': X['states'], 'edges': X['edges']}
            qp = sb.put_shared(f"cellq_{X['cell_id']}.json", json.dumps(q))
            rp = sb.share_path(f"cellr_{X['cell_id']}.json")
            rc, o, e = sb.run([exe, cp, qp, rp], 1800, tag='cell_check', isolate_net=True)
            try:
                res = jload(rp)
                ok, why = schema_ok(res, 'check_results', schema_dir)
                if ok and len(res['state_valid']) == len(X['states']) and len(res['edge_valid']) == len(X['edges']):
                    got_s, got_e, why = res['state_valid'], res['edge_valid'], ''
                elif ok:
                    why = 'result lengths differ from the queries'
            except Exception as ex:  # noqa: BLE001
                raise_evaluation_error(ex)
                why = f'exit {rc}: {str(ex)[:120]} {e[-200:]}'
        cats = {}
        for i, (lab, cat) in enumerate(zip(X['labels'], X['categories'])):
            cats.setdefault(cat, []).append(got_s is not None and bool(got_s[i]) == lab)
        for i, (lab, cat) in enumerate(zip(X['edge_labels'], X['edge_categories'])):
            cats.setdefault(cat, []).append(got_e is not None and bool(got_e[i]) == lab)
        for result in static_checks:
            cats.setdefault(result['category'], []).append(result['pass'])
        for cat, w in list(E4['category_weights'].items()) + list(E4['edge_category_weights'].items()):
            r = cats.get(cat, [])
            if not r:                 # a category this cell has no cases of is not examined
                continue
            n_ok = sum(r)
            need = 1.0      # v4 tightened: labels are deterministic and the reference is exact
            okc = n_ok / len(r) >= need - 1e-12
            static_notes = '; '.join(result['detail'] for result in static_checks if result['category'] == cat)
            R.add(f'{tag}.mj_check_{cat}', w, okc, f'{n_ok}/{len(r)} correct (need {need:.0%}) {why}; {static_notes}')
        # ---------- coordinated planning, re-validated with exact meshes at the TRUE geometry
        exe = bin_cmd(out, 'cell_plan')
        ck0 = CellRefChecker(H['ref_models'], E4['spec_ur'], E4['spec_fr'], cell, obstacle_offset=0.0)
        # v4: continuous credit per problem = min(1, reference_cost / path_cost) when solved inside the budget
        # (shared L2 metric over the 13 joints), 0 when unsolved; the check is the mean over the problems.
        vals, notes = [], []
        for P in X['problems']:
            if exe is None:
                notes.append('OUT/bin/cell_plan missing'); break
            req = {'schema': 'ale.stage4.cell_plan_request/1', 'cell': cp, 'joint_names': J, 'start': P['start'],
                   'goal': P['goal'], 'seed': 0, 'budget': P['budget']}
            qp = sb.put_shared(f"{P['name']}_req.json", json.dumps(req))
            rp = sb.share_path(f"{P['name']}_res.json")
            t0 = time.time()
            measurement = sb.share_path(f'{P["name"]}_cell_timing.json')
            rc, o, e = sb.run([exe, qp, rp], P['budget']['max_time_s'] + 30, tag='cell_plan', isolate_net=True,
                             timing_path=measurement)
            dt = time.time() - t0
            try:
                validate_command_exit(rc)
                res = jload(rp)
                ok, w = schema_ok(res, 'cell_plan_result', schema_dir)
                if not ok:
                    raise CandidateFailure(w)
                validate_plan_result(res, len(J), lambda obj, name: schema_ok(obj, name, schema_dir), schema='cell_plan_result')
                if res['status'] != 'success' or not res['path']:
                    raise CandidateFailure(f"status {res['status']}: {res.get('reason', '')[:120]}")
                elapsed, _ = read_plan_measurement(measurement)
                validate_elapsed(res, P['budget'], elapsed)
                Pth = [np.asarray(x, float) for x in res['path']]
                if np.abs(Pth[0] - P['start']).max() > 1e-9 or np.abs(Pth[-1] - P['goal']).max() > 1e-9:
                    raise CandidateFailure('path does not start/end at the exact start/goal')
                v_, det = ck0.path_valid(Pth, E4['validation_eps_m'])
                if not v_:
                    raise CandidateFailure(f'path invalid: {det}')
                cost = float(sum(np.linalg.norm(b - a) for a, b in zip(Pth[:-1], Pth[1:])))
                validate_reported_cost(res, cost)
                refc = P.get('reference_cost')
                v = 1.0 if not refc else min(1.0, float(refc) / max(cost, 1e-9))
                vals.append(v)
                notes.append(f"{P['name']}: ok ({len(Pth)} waypoints, {dt:.0f} s, cost {cost:.2f} vs ref {refc if refc is None else round(refc, 2)}) -> {v:.2f}")
            except Exception as ex:  # noqa: BLE001
                raise_evaluation_error(ex)
                vals.append(0.0)
                notes.append(f"{P['name']}: {str(ex)[:200]}")
        frac = float(np.mean(vals)) if vals else 0.0
        notes.extend(result['detail'] for result in safety)
        R.add(f'{tag}.cell_plan', 5, frac if all(result['pass'] for result in safety) else 0.0, ' | '.join(notes))


if __name__ == '__main__':
    main()
