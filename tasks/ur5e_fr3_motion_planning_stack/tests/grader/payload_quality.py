import mujoco
import numpy as np

from common import CandidateFailure, EvaluationError
from identification_contract import frame_group


PROBE_COUNT = 64


def _joint_addresses(model, names):
    joints = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name) for name in names]
    if any(joint < 0 or model.jnt_type[joint] != mujoco.mjtJoint.mjJNT_HINGE for joint in joints):
        raise CandidateFailure('Rigid-body accuracy requires the named arm hinge joints')
    return model.jnt_qposadr[joints], model.jnt_dofadr[joints], joints


def _probe(model, names, positions, payload=None):
    data = mujoco.MjData(model)
    qpos, dofs, joints = _joint_addresses(model, names)
    gravity, load_gravity, center_gravity = [], [], []
    for position in positions:
        mujoco.mj_resetData(model, data)
        data.qpos[qpos] = position
        mujoco.mj_forward(model, data)
        gravity.append(data.qfrc_bias[dofs].copy())
        if payload is None:
            continue
        mass, center, frame = payload
        body, origin, rotation = frame_group(model, data, frame)
        jacobian = np.zeros((3, model.nv))
        angular = np.zeros_like(jacobian)
        mujoco.mj_jac(model, data, jacobian, angular, origin + rotation @ center, int(body))
        jacobian, angular = jacobian[:, dofs], angular[:, dofs]
        load_gravity.append(-mass * jacobian.T @ model.opt.gravity)
        gravity_derivatives = []
        for direction in rotation.T:
            shifted = np.cross(angular.T, direction).T
            gravity_derivatives.append(-mass * shifted.T @ model.opt.gravity)
        center_gravity.append(np.stack(gravity_derivatives, axis=-1))
    return np.asarray(gravity), np.asarray(load_gravity), np.asarray(center_gravity)


def drive_scale(values, count, error_type):
    try:
        scale = np.asarray(values, dtype=float)
        if scale.shape != (count,) or not np.isfinite(scale).all() or np.any(scale <= 0):
            raise ValueError('expected one finite positive drive constant per arm joint')
    except (TypeError, ValueError, OverflowError) as error:
        raise error_type(f'Invalid drive scale: {error}') from error
    return scale


def common_drive_scale(values, count, error_type):
    scale = drive_scale(values, count, error_type)
    return float(np.exp(np.mean(np.log(scale))))


def gravity_reference(path, names, payload, tolerance, torque_scale):
    try:
        scale = common_drive_scale(torque_scale, len(names), EvaluationError)
        model = mujoco.MjModel.from_xml_path(path)
        qpos, dofs, joints = _joint_addresses(model, names)
        bounds = model.jnt_range[joints]
        if not np.isfinite(bounds).all() or np.any(bounds[:, 1] <= bounds[:, 0]):
            raise ValueError('invalid reference arm ranges')
        mass = float(payload['mass'])
        center = np.asarray(payload['com'], dtype=float)
        mass_tol, center_tol = float(tolerance['payload_mass_rel']), float(tolerance['payload_com_m'])
        if (not np.isfinite(mass) or mass <= 0 or center.shape != (3,) or not np.isfinite(center).all()
                or not np.isfinite([mass_tol, center_tol]).all() or min(mass_tol, center_tol) <= 0):
            raise ValueError('invalid reference payload or accuracy scales')
        fractions = np.random.default_rng(917355).uniform(0.05, 0.95, (PROBE_COUNT, len(names)))
        positions = bounds[:, 0] + fractions * (bounds[:, 1] - bounds[:, 0])
        signature, load_gravity, center_gravity = _probe(model, names, positions, (mass, center, payload['frame']))
        gravity_bound = (mass_tol * np.sqrt(np.mean(load_gravity ** 2, axis=0))
                         + (1 + mass_tol) * center_tol * np.sqrt(np.mean(np.sum(center_gravity ** 2, axis=2), axis=0)))
        if not np.isfinite(signature).all() or not np.isfinite(gravity_bound).all():
            raise ValueError('nonfinite reference gravity signature or tolerance envelope')
        return positions, signature / scale, gravity_bound / scale
    except Exception as error:
        raise EvaluationError(f'Cannot prepare required mass/first-moment accuracy reference {path}: {error}') from error


def signature_error(candidate, reference, bounds):
    if not np.isfinite(reference).all() or not np.isfinite(bounds).all():
        raise EvaluationError('Nonfinite reference gravity signature or tolerance envelope')
    if np.any(bounds < 0):
        raise EvaluationError('Negative reference gravity tolerance envelope')
    active = bounds > 1e-9 * max(1.0, float(np.max(bounds)))
    if not np.any(active):
        raise EvaluationError('Reference gravity probes contain no observable load moments')
    if not np.isfinite(candidate).all():
        return float('inf')
    with np.errstate(over='ignore', invalid='ignore'):
        residual = np.sqrt(np.mean((candidate - reference) ** 2, axis=0))
        scale = np.sqrt(np.mean(reference ** 2, axis=0))
        ratio = residual[active] / (bounds[active] + 1e-9 * np.maximum(1.0, scale[active]))
    return float(np.max(ratio)) if np.isfinite(ratio).all() else float('inf')


def gravity_error(model, names, reference, torque_scale):
    positions, signature, bounds = reference
    scale = common_drive_scale(torque_scale, len(names), CandidateFailure)
    candidate, unused_load, unused_center = _probe(model, names, positions)
    return signature_error(candidate / scale, signature, bounds)
