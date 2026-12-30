import mujoco
import numpy as np

from common import CandidateFailure

PARAMETER_FLOORS = {'armature': 1e-5, 'viscous': 1e-4, 'coulomb': 1e-4, 'torque_scale': 1e-4,
                    'mass': 1e-5, 'com': 1e-5, 'inertia': 1e-6}


def parameter_tolerance(field, scale):
    return PARAMETER_FLOORS[field] + 1e-4 * abs(float(scale))


def parameter_equal(actual, expected, field):
    actual, expected = float(actual), float(expected)
    return (np.isfinite(actual) and np.isfinite(expected)
            and abs(actual - expected) <= parameter_tolerance(field, max(abs(actual), abs(expected))))


class IdentificationResults:
    def __init__(self, results, issues):
        self.results, self.issues = results, issues

    def add(self, criterion, weight, value, detail='', success=None):
        issues = self.issues.get(criterion.rsplit('.', 1)[-1], [])
        if issues:
            detail = f'JSON/MJCF inconsistency: {"; ".join(issues)}; measured quality={value}; {detail}'
            value, success = 0, False
        return self.results.add(criterion, weight, value, detail, success=success)


def end_effector_frame(info):
    return (info['ee_site'], 'site') if info.get('ee_site') else (info['ee_body'], None)


def frame_group(model, data, name, kind=None):
    if kind != 'site':
        body = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, name)
        if body >= 0:
            return model.body_weldid[body], data.xpos[body], data.xmat[body].reshape(3, 3)
    site = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, name)
    if site >= 0:
        return model.body_weldid[model.site_bodyid[site]], data.site_xpos[site], data.site_xmat[site].reshape(3, 3)
    raise CandidateFailure(f'payload frame {name!r} is absent from model')


def rigid_moments(model, frame, kind=None):
    data = mujoco.MjData(model)
    mujoco.mj_kinematics(model, data)
    group, position, rotation = frame_group(model, data, frame, kind)
    mass = 0.0
    first = np.zeros(3)
    inertia = np.zeros((3, 3))
    for body in np.flatnonzero(model.body_weldid == group):
        weight = model.body_mass[body]
        center = rotation.T @ (data.xipos[body] - position)
        principal_rotation = rotation.T @ data.ximat[body].reshape(3, 3)
        tensor = principal_rotation @ np.diag(model.body_inertia[body]) @ principal_rotation.T
        mass += weight
        first += weight * center
        inertia += tensor + weight * (np.dot(center, center) * np.eye(3) - np.outer(center, center))
    return mass, first, inertia


def payload_subassemblies(model, nominal, frame, kind=None):
    data = mujoco.MjData(model)
    mujoco.mj_kinematics(model, data)
    group, position, rotation = frame_group(model, data, frame, kind)
    original = set(np.flatnonzero(model.body_jntnum > 0))
    anchors = set(original)
    for body in range(1, model.nbody):
        name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, body)
        baseline = mujoco.mj_name2id(nominal, mujoco.mjtObj.mjOBJ_BODY, name) if name else -1
        if baseline >= 0:
            anchors.add(body)
            if nominal.body_mass[baseline] > 0:
                original.add(body)
    for kind_id, owners, baseline_owners in (
            (mujoco.mjtObj.mjOBJ_GEOM, model.geom_bodyid, nominal.geom_bodyid),
            (mujoco.mjtObj.mjOBJ_SITE, model.site_bodyid, nominal.site_bodyid)):
        for item, body in enumerate(owners):
            name = mujoco.mj_id2name(model, kind_id, item)
            baseline = mujoco.mj_name2id(nominal, kind_id, name) if name else -1
            if baseline >= 0:
                anchors.add(int(body))
                if nominal.body_mass[baseline_owners[baseline]] > 0:
                    original.add(int(body))
    members = np.flatnonzero(model.body_weldid == group)
    moments = np.zeros((model.nbody, 13))
    attachment = np.zeros(model.nbody, dtype=int)
    for body in range(1, model.nbody):
        attachment[body] = body if body in anchors else attachment[model.body_parentid[body]]
    for body in members:
        if body in original:
            continue
        weight = model.body_mass[body]
        center = rotation.T @ (data.xipos[body] - position)
        principal_rotation = rotation.T @ data.ximat[body].reshape(3, 3)
        tensor = principal_rotation @ np.diag(model.body_inertia[body]) @ principal_rotation.T
        tensor += weight * (np.dot(center, center) * np.eye(3) - np.outer(center, center))
        moments[attachment[body]] += np.concatenate(([weight], weight * center, tensor.ravel()))
    if not np.any(moments[:, 0]):
        return [(0.0, np.zeros(3), np.zeros((3, 3)))]
    return [(moments[body, 0], moments[body, 1:4], moments[body, 4:].reshape(3, 3))
            for body in np.flatnonzero(moments[:, 0] > 0)]


def _validate_identification(ident, model, nominal, names, frame, mapped_frame, mapped_kind):
    issues = {'id_payload': [], 'id_friction': [], 'id_prediction': []}
    if ident['joint_names'] != names or ident['payload']['frame'] != frame:
        raise CandidateFailure('identification joint order or payload frame differs from public robot convention')
    for field in ('armature', 'viscous', 'coulomb', 'torque_scale'):
        values = np.asarray(ident[field], dtype=float)
        if values.shape != (len(names),) or not np.isfinite(values).all():
            raise CandidateFailure(f'identification {field} must have one finite value per joint')
        invalid = np.any(values <= 0) if field == 'torque_scale' else np.any(values < 0)
        if invalid:
            raise CandidateFailure(f'identification {field} has a nonphysical value')
    for index, name in enumerate(names):
        joint = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name)
        nominal_joint = mujoco.mj_name2id(nominal, mujoco.mjtObj.mjOBJ_JOINT, name)
        if joint < 0 or nominal_joint < 0 or model.jnt_type[joint] != mujoco.mjtJoint.mjJNT_HINGE:
            raise CandidateFailure(f'identification joint mapping unavailable: {name}')
        address = model.jnt_dofadr[joint]
        for field, values in (('armature', model.dof_armature), ('viscous', model.dof_damping), ('coulomb', model.dof_frictionloss)):
            if not np.isfinite(values[address]) or values[address] < 0:
                raise CandidateFailure(f'{name}: nonphysical MJCF {field}')
            if not parameter_equal(values[address], ident[field][index], field):
                criterion = 'id_prediction' if field == 'armature' else 'id_friction'
                issues[criterion].append(f'{name}: JSON {field} differs from identified MJCF')
        actuators = [actuator for actuator in range(model.nu) if model.actuator_trnid[actuator, 0] == joint
                     and model.actuator_trntype[actuator] == mujoco.mjtTrn.mjTRN_JOINT]
        if len(actuators) != 1:
            raise CandidateFailure(f'{name}: identified model needs one joint actuator')
        actuator = actuators[0]
        actuator_name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_ACTUATOR, actuator)
        nominal_actuator = mujoco.mj_name2id(nominal, mujoco.mjtObj.mjOBJ_ACTUATOR, actuator_name or '')
        if nominal_actuator < 0 or nominal.actuator_trnid[nominal_actuator, 0] != nominal_joint:
            raise CandidateFailure(f'{name}: identified actuator name/mapping differs from published model')
        if (model.actuator_gaintype[actuator] != mujoco.mjtGain.mjGAIN_FIXED
                or model.actuator_biastype[actuator] != mujoco.mjtBias.mjBIAS_NONE
                or model.actuator_dyntype[actuator] != mujoco.mjtDyn.mjDYN_NONE):
            raise CandidateFailure(f'{name}: actuator is not a fixed direct torque drive')
        drive = model.actuator_gear[actuator, 0] * model.actuator_gainprm[actuator, 0]
        if not np.isfinite(drive) or drive <= 0:
            raise CandidateFailure(f'{name}: nonphysical MJCF torque scale')
        if not parameter_equal(drive, ident['torque_scale'][index], 'torque_scale'):
            issues['id_prediction'].append(f'{name}: JSON torque_scale differs from identified MJCF gear*gain')
    payload = ident['payload']
    center = np.asarray(payload['com'], dtype=float)
    packed = np.asarray(payload['inertia_com'], dtype=float)
    if center.shape != (3,) or packed.shape != (6,) or not np.isfinite(center).all() or not np.isfinite(packed).all():
        raise CandidateFailure('invalid payload COM or inertia')
    mass = float(payload['mass'])
    if not np.isfinite(mass) or mass < 0:
        raise CandidateFailure('invalid payload mass')
    inertia = np.diag(packed[:3])
    inertia[0, 1] = inertia[1, 0] = packed[3]
    inertia[0, 2] = inertia[2, 0] = packed[4]
    inertia[1, 2] = inertia[2, 1] = packed[5]
    expected = (mass, mass * center, inertia + mass * (np.dot(center, center) * np.eye(3) - np.outer(center, center)))
    actual_moments = rigid_moments(model, mapped_frame, mapped_kind)
    nominal_moments = rigid_moments(nominal, mapped_frame, mapped_kind)
    scales = [max(float(np.max(np.abs(actual))), float(np.max(np.abs(baseline))), float(np.max(np.abs(added))))
              for actual, baseline, added in zip(actual_moments, nominal_moments, expected)]
    mass_bound = parameter_tolerance('mass', mass)
    center_bound = parameter_tolerance('com', np.max(np.abs(center)))
    center_norm = np.linalg.norm(center)
    center_error = np.sqrt(3) * center_bound
    tolerances = (mass_bound,
                  mass_bound * np.max(np.abs(center)) + (mass + mass_bound) * center_bound,
                  parameter_tolerance('inertia', np.max(np.abs(inertia))) + mass_bound * center_norm ** 2
                  + (mass + mass_bound) * (2 * center_norm * center_error + center_error ** 2))
    for actual in payload_subassemblies(model, nominal, mapped_frame, mapped_kind):
        if all(np.allclose(value, added, rtol=0, atol=max(tolerance, 1e-9 + 1e-5 * scale))
               for value, added, scale, tolerance in zip(actual, expected, scales, tolerances)):
            return {'frame': frame, 'mass': float(actual[0]), 'first_moment': actual[1].tolist(),
                    'inertia_about_frame_origin': actual[2].tolist(), 'issues': issues}
    issues['id_payload'].append(f'JSON payload moments differ from the welded payload bodies in {frame}')
    return {'frame': frame, 'issues': issues}


def validate_identification(ident, model, nominal, names, frame, mapped_frame, mapped_kind=None):
    try:
        return _validate_identification(ident, model, nominal, names, frame, mapped_frame, mapped_kind)
    except (KeyError, OverflowError, TypeError, ValueError) as error:
        raise CandidateFailure(f'Invalid identification parameter: {error}') from error
