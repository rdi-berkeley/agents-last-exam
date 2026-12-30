import numpy as np

from common import CandidateFailure
from refmath import close


JOINT_ARRAYS = ('q_ref', 'dq_ref', 'ddq_ref', 'q', 'dq', 'tau_requested', 'tau_applied', 'qfrc_actuator')


def validate_timeseries(series, metrics, joint_names, actuator_count, timestep, config=None):
    time_axis = series.get('t')
    if not isinstance(time_axis, np.ndarray) or time_axis.ndim != 1 or not len(time_axis):
        raise CandidateFailure('t must be a nonempty one-dimensional tick array')
    ticks, joints = len(time_axis), len(joint_names)
    shapes = {name: (ticks, joints) for name in JOINT_ARRAYS}
    shapes.update(t=(ticks,), ncon=(ticks,), ctrl=(ticks, actuator_count), ee_pos=(ticks, 3), ee_pos_ref=(ticks, 3))
    for name, shape in shapes.items():
        values = series.get(name)
        if not isinstance(values, np.ndarray) or values.shape != shape or values.dtype.kind not in 'iuf' or not np.isfinite(values).all():
            raise CandidateFailure(f'{name}: expected finite numeric array of shape {shape}')
    if np.any(series['ncon'] < 0) or np.any(series['ncon'] != np.floor(series['ncon'])):
        raise CandidateFailure('ncon must contain nonnegative integer counts')
    if metrics['joint_names'] != joint_names:
        raise CandidateFailure('metrics joint_names differ from model order')
    for name in ('torque_limit', 'target', 'initial_offset_rad'):
        if name in metrics and np.asarray(metrics[name]).shape != (joints,):
            raise CandidateFailure(f'metrics {name} must have one value per joint')
    per_joint_fields = ('rms_error_rad', 'max_abs_error_rad', 'final_error_rad', 'max_abs_velocity_rad_s',
                        'max_abs_tau_requested_nm', 'max_abs_tau_applied_nm')
    if any(np.asarray(metrics['per_joint'][name]).shape != (joints,) for name in per_joint_fields if name in metrics['per_joint']):
        raise CandidateFailure('per-joint metrics have wrong dimensions')
    period = metrics['control_period_s']
    physics = metrics['physics_timestep_s']
    if period <= 0 or physics <= 0 or np.any(np.asarray(metrics['torque_limit']) <= 0):
        raise CandidateFailure('periods and torque limits must be positive')
    if abs(time_axis[0]) > 1e-9 or np.any(np.abs(np.diff(time_axis) - period) > 1e-9):
        raise CandidateFailure('entire time axis must start at zero and advance one control period per tick')
    if not metrics.get('diagnostic', False):
        if abs(physics - timestep) > 1e-9 or abs(round(period / timestep) * timestep - period) > 1e-12:
            raise CandidateFailure('logged integration/control periods do not match the model')
        if config is not None and (abs(period - config['control_period_s']) > 1e-9 or not close(metrics['torque_limit'], config['torque_limit'])):
            raise CandidateFailure('logged period/torque limits differ from delivered controller configuration')
    return ticks


def actuator_force_phases(logged, before_update, after_update):
    return tuple(name for name, values in (('before_update', before_update), ('after_update', after_update))
                 if np.shape(logged) == np.shape(values) and close(logged, values, 1e-6, 1e-6))


def torque_errors(series, metrics, actuator_indices, actuator_scale):
    errors = []
    if metrics.get('diagnostic', False):
        return errors
    limit = np.asarray(metrics['torque_limit'])
    if not close(series['tau_applied'], np.clip(series['tau_requested'], -limit, limit), 1e-6, 1e-6):
        errors.append('tau_applied differs from clipped tau_requested')
    applied = series['tau_applied']
    before_update = np.concatenate((np.zeros_like(applied[:1]), applied[:-1]), axis=0)
    if not actuator_force_phases(series['qfrc_actuator'], before_update, applied):
        errors.append('qfrc_actuator matches neither consistent before-update nor after-update applied force')
    if not close(series['ctrl'][:, actuator_indices] * actuator_scale, series['tau_applied'], 1e-6, 1e-6):
        errors.append('ctrl through the model gear/gain differs from applied torque')
    return errors


def replay_errors(series, replay, failures, position_tolerance):
    errors = list(failures)
    ticks = len(series['t'])
    if replay is None or replay.get('ticks') != ticks or replay.get('ticks_planned') != ticks:
        return errors + ['incomplete replay: remaining log ticks are unverified']
    for logged, measured in (('q', 'q'), ('dq', 'dq'), ('ctrl', 'ctrl'), ('tau_applied', 'tau'), ('ncon', 'ncon')):
        if np.shape(replay.get(measured)) != series[logged].shape:
            errors.append(f'{logged}: incomplete replay array')
        elif not np.isfinite(replay[measured]).all():
            errors.append(f'{logged}: nonfinite replay state')
        elif logged == 'q':
            if np.max(np.abs(replay[measured] - series[logged])) > position_tolerance:
                errors.append('q differs from canonical replay')
        elif logged == 'ncon' and not np.array_equal(series[logged], replay[measured]):
            errors.append('contact counts differ from canonical replay')
        elif logged != 'ncon' and not close(series[logged], replay[measured], 1e-6, 1e-6):
            errors.append(f'{logged} differs from canonical replay')
    before_update = replay['tau_before_update']
    after_update = replay['tau']
    if any(np.shape(values) != series['qfrc_actuator'].shape or not np.isfinite(values).all()
           for values in (before_update, after_update)):
        errors.append('qfrc_actuator: incomplete or nonfinite replay force snapshots')
    elif not actuator_force_phases(series['qfrc_actuator'], before_update, after_update):
        errors.append('qfrc_actuator differs from both physical sampling phases of canonical replay')
    if (np.shape(replay.get('t')) != series['t'].shape or not np.isfinite(replay['t']).all()
            or abs(series['t'][0] - replay['t'][0]) > 1e-9
            or np.any(np.abs(np.diff(series['t']) - np.diff(replay['t'])) > 1e-9)):
        errors.append('time axis differs from canonical replay')
    return errors
