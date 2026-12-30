"""Semantic checks for the delivered two-sided FK comparison."""
import math

import mujoco
import numpy as np

from common import CandidateFailure, EvaluationError
from frame_equivalence import equivalent_frame
from identification_contract import end_effector_frame, frame_group
from refmath import pose_T, rot_angle


POSITION_PRECISION = 1e-6
ORIENTATION_PRECISION = 3e-6


def report_pose(value, label):
    quaternion = np.asarray(value['quat_wxyz'], dtype=float)
    if abs(float(np.linalg.norm(quaternion)) - 1.0) > 2e-6:
        raise CandidateFailure(f'{label}: orientation is not a unit quaternion')
    return np.asarray(value['position'], dtype=float), pose_T(value)[:3, :3]


def joint_addresses(model, names, failure):
    joints = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name) for name in names]
    if any(joint < 0 or model.jnt_type[joint] != mujoco.mjtJoint.mjJNT_HINGE for joint in joints):
        raise failure('FK arm mapping requires the declared hinge joints')
    return model.jnt_qposadr[joints], model.jnt_dofadr[joints]


def measured_pose(model, data, addresses, config, base, end):
    data.qpos[:] = model.qpos0
    data.qpos[addresses] = config
    mujoco.mj_kinematics(model, data)
    base_group, base_position, base_rotation = frame_group(model, data, base)
    end_group, end_position, end_rotation = frame_group(model, data, *end)
    position = base_rotation.T @ (end_position - base_position)
    rotation = base_rotation.T @ end_rotation
    return position, rotation, (base_group, base_position, base_rotation, end_group, end_position)


def nonsingular(model, data, addresses, frames):
    base_group, base_position, base_rotation, end_group, end_position = frames
    mujoco.mj_comPos(model, data)
    base_linear, base_angular = np.zeros((3, model.nv)), np.zeros((3, model.nv))
    end_linear, end_angular = np.zeros((3, model.nv)), np.zeros((3, model.nv))
    mujoco.mj_jac(model, data, base_linear, base_angular, base_position, base_group)
    mujoco.mj_jac(model, data, end_linear, end_angular, end_position, end_group)
    offset = end_position - base_position
    linear = base_rotation.T @ (end_linear - base_linear - np.cross(base_angular.T, offset).T)
    angular = base_rotation.T @ (end_angular - base_angular)
    values = np.linalg.svd(np.vstack((linear, angular))[:, addresses], compute_uv=False)
    return len(values) >= 6 and values[-1] > 1e-8 * max(1.0, values[0])


def distinct(config, previous):
    return all(np.max(np.abs((config - other + np.pi) % (2 * np.pi) - np.pi)) > 1e-8
               for other in previous)


def consistent_error(value, expected, precision):
    return value >= 0 and math.isclose(value, expected, rel_tol=1e-6, abs_tol=precision)


def equivalent_report_frame(model, data, reported, mapped, failure):
    """Return rigid identity equivalence, or None if the reported name is absent."""
    try:
        expected_frame = frame_group(model, data, *mapped)
    except CandidateFailure as error:
        raise failure(f'Invalid required FK frame mapping: {error}') from error
    try:
        actual_frame = frame_group(model, data, reported, mapped[1] if reported == mapped[0] else None)
    except CandidateFailure:
        return None
    return equivalent_frame({'reported': actual_frame, 'mapped': expected_frame}, 'reported', 'mapped')


def validate_fk_report(report, model, info, expected, reference, robot):
    if info is None or info['joint_names'] != expected['arm_joints']:
        raise CandidateFailure('FK report requires a valid model_info arm mapping')
    if report['model_id'] != robot:
        raise CandidateFailure('FK report model_id differs from the selected robot')
    end = end_effector_frame(info)
    data, ref_data = mujoco.MjData(model), mujoco.MjData(reference)
    mujoco.mj_kinematics(model, data)
    mujoco.mj_kinematics(reference, ref_data)
    for field, official, mapped in (
            ('base_frame', (expected['base_body'], None), (info['base_body'], None)),
            ('ee_frame', (expected['ee_body'], None), end)):
        matches = equivalent_report_frame(reference, ref_data, report[field], official, EvaluationError)
        if matches is None:
            matches = equivalent_report_frame(model, data, report[field], mapped, CandidateFailure)
        if not matches:
            raise CandidateFailure('FK report frames disagree with the common base/end-effector mapping')
    addresses, velocities = joint_addresses(model, expected['arm_joints'], CandidateFailure)
    ref_addresses, ref_velocities = joint_addresses(reference, expected['arm_joints'], EvaluationError)
    if list(info['qpos_index']) != addresses.tolist() or list(info['qvel_index']) != velocities.tolist():
        raise CandidateFailure('FK report model_info indices disagree with the submitted model')
    limits = np.asarray([expected['hard_limits'][name] for name in expected['arm_joints']], dtype=float)
    unique, regular = [], []
    reported_maxima, measured_maxima = np.zeros(2), np.zeros(2)
    for index, case in enumerate(report['configs']):
        label = f'config {index} ({case["name"]})'
        config = np.asarray(case['q'], dtype=float)
        if config.shape != (len(expected['arm_joints']),) or not np.isfinite(config).all():
            raise CandidateFailure(f'{label}: invalid arm configuration dimension or values')
        in_limits = bool(np.all(config >= limits[:, 0] - 1e-6) and np.all(config <= limits[:, 1] + 1e-6))
        actual = measured_pose(model, data, addresses, config, info['base_body'], end)
        try:
            official = measured_pose(reference, ref_data, ref_addresses, config,
                                     expected['base_body'], (expected['ee_body'], None))
        except CandidateFailure as error:
            raise EvaluationError(f'Invalid required reference FK mapping: {error}') from error
        reported = [report_pose(case[side], f'{label} {side}') for side in ('moveit', 'mujoco')]
        for side, stated, computed in zip(('moveit', 'mujoco'), reported, (official, actual)):
            if (np.linalg.norm(stated[0] - computed[0]) > POSITION_PRECISION
                    or rot_angle(stated[1], computed[1]) > ORIENTATION_PRECISION):
                raise CandidateFailure(f'{label}: {side} pose disagrees with independently computed FK')
        reported_errors = (float(np.linalg.norm(reported[0][0] - reported[1][0])),
                           rot_angle(reported[0][1], reported[1][1]))
        measured_errors = (float(np.linalg.norm(official[0] - actual[0])), rot_angle(official[1], actual[1]))
        for field, stated, measured, precision in zip(
                ('position_error_m', 'orientation_error_rad'), reported_errors, measured_errors,
                (2 * POSITION_PRECISION, 2 * ORIENTATION_PRECISION)):
            if not consistent_error(case[field], stated, precision) or not consistent_error(case[field], measured, precision):
                raise CandidateFailure(f'{label}: {field} disagrees with the two FK poses')
        reported_maxima = np.maximum(reported_maxima, reported_errors)
        measured_maxima = np.maximum(measured_maxima, measured_errors)
        if in_limits and len(unique) < 12 and distinct(config, unique):
            unique.append(config)
        if in_limits and len(regular) < 10 and distinct(config, regular):
            if nonsingular(reference, ref_data, ref_velocities, official[2]) and nonsingular(model, data, velocities, actual[2]):
                regular.append(config)
    if len(unique) < 12 or len(regular) < 10:
        raise CandidateFailure(f'FK coverage: {len(unique)}/12 distinct valid configurations and '
                               f'{len(regular)}/10 distinct nonsingular configurations (including additional home/test poses)')
    for field, tolerance_field, stated, measured, precision in zip(
            ('max_position_error_m', 'max_orientation_error_rad'),
            ('tolerance_position_m', 'tolerance_orientation_rad'), reported_maxima, measured_maxima,
            (2 * POSITION_PRECISION, 2 * ORIENTATION_PRECISION)):
        if not consistent_error(report[field], stated, precision) or not consistent_error(report[field], measured, precision):
            raise CandidateFailure(f'{field} disagrees with the maximum recomputed row error')
        if report[tolerance_field] < 0 or max(report[field], stated, measured) > report[tolerance_field] + precision:
            raise CandidateFailure(f'{field} exceeds the declared tolerance')
    return (f'{len(report["configs"])} configs: both MoveIt and submitted-model FK poses verified; '
            f'row errors/maxima recomputed ({measured_maxima[0]:.3g} m, {measured_maxima[1]:.3g} rad); '
            'at least 12 distinct valid and 10 nonsingular configurations')
