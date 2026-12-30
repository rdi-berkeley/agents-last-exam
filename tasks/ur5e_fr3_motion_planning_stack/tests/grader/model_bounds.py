import copy
import math


def limit_errors(actual, expected, hard_limits=None):
    errors = []
    for joint, reference in expected.items():
        values = actual.get(joint, {})
        try:
            values = {key: float(values[key]) for key in ('lower', 'upper', 'velocity', 'effort')}
            if not all(math.isfinite(value) for value in values.values()):
                raise ValueError('non-finite limit')
            for key in ('velocity', 'effort'):
                if abs(values[key] - reference[key]) > 1e-6:
                    errors.append(f'{joint}.{key} differs from the official model')
            if hard_limits is None:
                if any(abs(values[key] - reference[key]) > 1e-6 for key in ('lower', 'upper')):
                    errors.append(f'{joint}: position bounds differ from the official model')
            else:
                lower, upper = hard_limits[joint]
                if values['lower'] < lower - 1e-6 or values['upper'] > upper + 1e-6:
                    errors.append(f'{joint}: position bounds exceed official hard limits')
            if values['lower'] >= values['upper']:
                errors.append(f'{joint}: empty position interval')
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append(f'{joint}: missing or invalid limits')
    return errors


def live_limits(joints, expected, hard_limits, optional_safety=False):
    actual, errors = {}, []
    for joint in expected:
        model = joints.get(joint, {})
        hard = model.get('limit', {})
        soft = model.get('soft', {})
        try:
            lower, upper = (float(hard[key]) for key in ('lower', 'upper'))
            if not all(math.isfinite(value) for value in (lower, upper)):
                raise ValueError('non-finite hard bound')
            if any(abs(value - reference) > 1e-6 for value, reference in zip((lower, upper), hard_limits[joint])):
                errors.append(f'{joint}: URDF hard bounds differ from the official model')
            if soft:
                soft_lower, soft_upper = (float(soft[key]) for key in ('soft_lower_limit', 'soft_upper_limit'))
                if not (math.isfinite(soft_lower) and math.isfinite(soft_upper)
                        and lower - 1e-6 <= soft_lower < soft_upper <= upper + 1e-6):
                    errors.append(f'{joint}: invalid safety-controller bounds')
                lower, upper = max(lower, soft_lower), min(upper, soft_upper)
            actual[joint] = dict(lower=lower, upper=upper, velocity=hard.get('velocity'), effort=hard.get('effort'))
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append(f'{joint}: missing or invalid URDF limits')
    errors.extend(limit_errors(actual, expected, hard_limits if optional_safety else None))
    return actual, errors


def consistency_errors(manifest, actual):
    errors = []
    for robot in ('ur5e', 'fr3'):
        limits = actual.get(robot)
        if not limits:
            errors.append(f'{robot}: no independently validated live model limits')
            continue
        recorded = (manifest.get('robots', {}).get(robot, {}) or {}).get('joint_limits', {})
        errors.extend(f'{robot}.{message}' for message in limit_errors(recorded, limits))
    return errors


def bounds(limits, names):
    return ([limits[name]['lower'] for name in names], [limits[name]['upper'] for name in names])


def adapt_queries(queries, old_lower, old_upper, lower, upper, state_key='states'):
    for state, category in zip(queries[state_key], queries['categories']):
        if category == 'limit':
            for index, value in enumerate(state):
                if value < old_lower[index]:
                    state[index] = lower[index] - (old_lower[index] - value)
                elif value > old_upper[index]:
                    state[index] = upper[index] + (value - old_upper[index])
    for index, state in enumerate(queries[state_key]):
        if any(value < low or value > high for value, low, high in zip(state, lower, upper)):
            queries['labels'][index] = False
    for index, edge in enumerate(queries.get('edges', [])):
        if any(value < low or value > high for state in edge for value, low, high in zip(state, lower, upper)):
            queries['edge_labels'][index] = False


def adapt_stage3(expected, actual):
    result = copy.deepcopy(expected)
    for robot, limits in actual.items():
        spec = result['robots'][robot]
        lower, upper = bounds(limits, spec['arm_joints'])
        for queries in result['check_states'][robot]:
            adapt_queries(queries, spec['lower'], spec['upper'], lower, upper)
        spec.update(lower=lower, upper=upper)
        spec['ref_spec'].update(lower=lower, upper=upper)
    return result


def adapt_moveit(expected, original, actual):
    result = copy.deepcopy(expected)
    for robot, limits in actual.items():
        names = result[robot]['arm_joints']
        lower, upper = bounds(limits, names)
        old_lower, old_upper = bounds(original[robot]['limits'], names)
        for queries in result[robot]['scenes']:
            adapt_queries(queries, old_lower, old_upper, lower, upper, 'probe_states')
    return result


def adapt_cell(expected, actual):
    result = copy.deepcopy(expected)
    old_lower, old_upper = result['lower'], result['upper']
    for robot, key in (('ur5e', 'spec_ur'), ('fr3', 'spec_fr')):
        if robot in actual:
            spec = result[key]
            lower, upper = bounds(actual[robot], spec['arm_joints'])
            spec.update(lower=lower, upper=upper)
    lower = result['spec_ur']['lower'] + result['spec_fr']['lower']
    upper = result['spec_ur']['upper'] + result['spec_fr']['upper']
    for queries in result['cells']:
        adapt_queries(queries, old_lower, old_upper, lower, upper)
    result.update(lower=lower, upper=upper)
    return result
