"""Deterministic identity of declared actuator gains and physics settings."""
import re

from serialization import serialized_number_equal


def integrator_name(value):
    if not isinstance(value, str):
        return None
    token = re.sub(r'[^a-z0-9]', '', value.casefold())
    token = token.removeprefix('mjtintegrator').removeprefix('mjint')
    if token in ('1', '2', '3') and re.search(r'[-\u2212]\s*[0-9]', value):
        return None
    aliases = {
        'euler': 'euler', 'semiimpliciteuler': 'euler', '0': 'euler',
        'rk4': 'rk4', 'rungekutta': 'rk4', 'rungekutta4': 'rk4',
        'fourthorderrungekutta': 'rk4', '4thorderrungekutta': 'rk4', '1': 'rk4',
        'implicit': 'implicit', 'impliciteuler': 'implicit', '2': 'implicit',
        'implicitfast': 'implicitfast', 'fastimplicit': 'implicitfast', '3': 'implicitfast',
    }
    return aliases.get(token)


def numeric_value_equal(actual, expected, absolute=1e-9):
    if not isinstance(actual, (int, float)) or isinstance(actual, bool):
        return False
    try:
        return serialized_number_equal(actual, expected, absolute=absolute, relative=1e-4)
    except OverflowError:
        return False


def numeric_vector_equal(actual, expected, absolute=1e-9):
    return (isinstance(actual, (list, tuple)) and len(actual) == len(expected)
            and all(numeric_value_equal(value, reference, absolute=absolute)
                    for value, reference in zip(actual, expected)))


def physical_metadata_errors(info, compiled):
    errors = []
    if not numeric_vector_equal(info.get('actuator_gain'), compiled['actuator_gain'], absolute=0):
        errors.append('actuator_gain disagrees with the MJCF in arm joint order')
    physics = info.get('physics')
    if not isinstance(physics, dict):
        return errors + ['physics settings missing or malformed']
    if not numeric_value_equal(physics.get('timestep'), compiled['physics']['timestep']):
        errors.append('physics.timestep disagrees with the MJCF')
    if not numeric_vector_equal(physics.get('gravity'), compiled['physics']['gravity']):
        errors.append('physics.gravity disagrees with the MJCF')
    expected_integrator = integrator_name(compiled['physics']['integrator'])
    if expected_integrator is None:
        raise ValueError('Unrecognized compiled MuJoCo integrator')
    if integrator_name(physics.get('integrator')) != expected_integrator:
        errors.append('physics.integrator disagrees with the MJCF')
    return errors
