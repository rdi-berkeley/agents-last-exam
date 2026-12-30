import copy
import importlib
import inspect
import json
import math
import os
from pathlib import Path
import resource
import sys

import numpy as np
import scipy.signal
import yaml


def close(actual, expected, tolerance=1e-7):
    assert np.allclose(actual, expected, rtol=tolerance, atol=tolerance), 'Incorrect numerical result'


def describe(value, depth=0):
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return value if len(value) <= 2000 else {'text_prefix': value[:2000], 'characters': len(value)}
    if depth >= 8:
        return {'type': type(value).__name__, 'omitted': 'depth limit'}
    if hasattr(value, '_asdict'):
        value = value._asdict()
    if isinstance(value, dict):
        items = list(value.items())
        result = {str(key): describe(item, depth + 1) for key, item in items[:40]}
        if len(items) > 40:
            result['omitted_keys'] = len(items) - 40
        return result
    if isinstance(value, (list, tuple, np.ndarray)):
        if isinstance(value, np.ndarray) and value.ndim == 0:
            return describe(value.item(), depth + 1)
        if len(value) <= 32:
            return [describe(item, depth + 1) for item in value]
        indices = sorted(set(np.linspace(0, len(value) - 1, 32, dtype=int).tolist()))
        return {'length': len(value), 'sampled_indices': indices,
                'sampled_values': [describe(value[index], depth + 1) for index in indices]}
    if hasattr(value, '__dict__'):
        return {'type': type(value).__name__, 'attributes': describe(vars(value), depth + 1)}
    if hasattr(type(value), '__slots__'):
        slots = type(value).__slots__
        slots = [slots] if isinstance(slots, str) else slots
        return {'type': type(value).__name__, 'attributes': describe(
            {key: getattr(value, key) for key in slots if hasattr(value, key)}, depth + 1)}
    return {'type': type(value).__name__, 'representation': repr(value)[:2000]}


def signal_evidence(function):
    evidence = {}
    times = np.linspace(.13, 200.13, 20001)
    lift = .2 + np.sin(2 * np.pi * times / 8)
    drag = 1.3 + .1 * np.cos(4 * np.pi * times / 8)

    def sample(name, label, expected, *arguments, **keywords):
        record = {'fixture': label, 'expected_semantics': expected}
        group = evidence.setdefault('signals.' + name, {'samples': []})
        try:
            operation = function('signals', name)
            if 'implementation' not in group:
                try:
                    source = inspect.getsource(operation)
                except (OSError, TypeError):
                    source = '[source unavailable; judge executed semantics]'
                group['implementation'] = source[:16000]
                group['implementation_characters'] = len(source)
            record['returned'] = describe(operation(*arguments, **keywords))
        except Exception as error:
            if isinstance(error, MemoryError):
                raise
            if isinstance(error, ModuleNotFoundError) and error.name in {'numpy', 'scipy', 'yaml'}:
                raise
            record['exception'] = {'type': type(error).__name__, 'message': str(error)[:2000]}
        group['samples'].append(record)

    for level in (.2, None):
        actual_level = float(np.median(lift[len(lift) // 2:])) if level is None else level
        phase = math.asin(actual_level - .2) * 8 / (2 * math.pi)
        expected = {'cycle_count': 24, 'first_start': 8 + phase, 'last_end': 200 + phase,
                    'each_period': 8, 'each_amplitude': 1, 'each_drag_mean': 1.3,
                    'absolute_tolerance': .0003,
                    'note': 'Consecutive upward crossings. No requirement to return the level or lift mean.'}
        sample('cycles', 'uniform sinusoid, level=' + str(level), expected, times, lift, drag, level=level)
    sample('stationary_window', 'stable 24-cycle record',
           'stationary; earliest start in [7.8,8.2], end in [199.8,200.2], at least 23 complete cycles',
           times, lift, drag)
    amplitude = np.where(times < 40, .5, np.where((times > 80) & (times < 88), 1.5, 1))
    sample('stationary_window', 'early transient AND late amplitude defect',
           'stationary; start in [87.8,96.2], end in [199.8,200.2]. Must exclude the late defect too.',
           times, .2 + amplitude * (lift - .2), drag)
    sample('stationary_window', 'late drag defect with stable lift',
           'insufficient_duration; only 8 or 9 cycles remain after the drag defect at t=120..128. '
           'If bounds returned, start in [127.8,136.2], end in [199.8,200.2].',
           times, lift, drag + np.where((times > 120) & (times < 128), .1, 0))
    sample('stationary_window', 'only about five complete cycles', 'insufficient_duration',
           times[:5000], lift[:5000], drag[:5000])
    sample('stationary_window', 'lift amplitude 1e-5', 'no_shedding', times, lift * 1e-5, drag)
    sample('stationary_window', 'fewer than three cycles', 'no_shedding',
           times[:1000], lift[:1000], drag[:1000])
    for label, candidate_drag, candidate_lift, expected in (
        ('small drag slope, zero lift', 1.4 + times * 1e-6, times * 0, True),
        ('excessive drag slope, zero lift', 1.4 + times * .001, times * 0, False),
        ('constant drag, excessive lift range', times * 0 + 1.4, lift * .001, False),
        ('early transient, steady final five units', 1.4 + np.maximum(0, 80 - times),
         np.where(times < 80, lift, 0), True),
    ):
        sample('steady_state', label, {'steady': expected}, times, candidate_drag, candidate_lift)
    for scale in (1, .17):
        sample_times = times * scale + 1.7
        signal_values = 3 + np.sin(2 * np.pi * times / 8)
        expected = {'frequency': .125 / scale, 'absolute_tolerance': .001,
                    'note': 'Frequency in reciprocal INPUT time units, not sample index. '
                            'Auxiliary resolution/count fields are not required from this helper.'}
        for name in ('spectrum_peak', 'crossing_frequency'):
            sample(name, 'nonzero mean, time scale=' + str(scale), expected, sample_times, signal_values)
    sample_times = np.linspace(0, 12, 12001)
    for label, values, start, end in (
        ('linear nonzero mean, interior window', 2 + 3 * sample_times, 1.3, 9.7),
        ('periodic nonzero mean, one period', 2 + 3 * np.sin(2 * np.pi * sample_times / 4), 4, 8),
    ):
        selected = values[(sample_times >= start) & (sample_times <= end)]
        expected = {'mean': float(selected.mean()), 'fluctuation_rms': float(selected.std()),
                    'raw_rms': float(np.sqrt(np.mean(selected ** 2))), 'relative_tolerance': .0003,
                    'note': 'Uniform samples; sampled averages OR endpoint-interpolated quadrature '
                            'are valid within discretization tolerance.'}
        sample('window_stats', label, expected, sample_times, values, start, end)
    return evidence


def raw_case(folder, cfg):
    times = np.arange(8) * .01
    pressure = np.column_stack((30 + times, -4 + times, 0 * times))
    viscous = np.column_stack((2 + times, 1 - times, 0 * times))
    torque = np.array([-3, 2, -1, 4, -5, 6, -7, 8], dtype=float)
    moment = np.column_stack((0 * times, 0 * times, torque))
    directory = folder / 'postProcessing/forces/0'
    directory.mkdir(parents=True)
    rows = ['# Forces', '# CofR : (0 0 0)', '# Time forces(pressure viscous) moments(pressure viscous)']
    for index, time_value in enumerate(times):
        vectors = ['(' + ' '.join(f'{value:.12e}' for value in values[index]) + ')'
                   for values in (pressure, viscous, moment, moment * .25)]
        rows.append(f'{time_value:.12e} ({vectors[0]} {vectors[1]}) ({vectors[2]} {vectors[3]})')
    (directory / 'forces.dat').write_text('\n'.join(rows) + '\n')
    directory = folder / 'postProcessing/surfacePressure/0'
    directory.mkdir(parents=True)
    angles = cfg['outputs']['surface_pressure_angles_deg']
    center = cfg['geometry']['center']
    radius = .501 * cfg['physics']['D']
    header = '\n'.join(f'Probe {index} ({center[0] + radius * math.cos(math.radians(angle))} '
                       f'{center[1] + radius * math.sin(math.radians(angle))} 0)'
                       for index, angle in enumerate(angles))
    taps = np.arange(len(times) * len(angles)).reshape(len(times), len(angles)) * .37 - 5
    header += '\nTime ' + ' '.join(str(index) for index in range(len(angles)))
    np.savetxt(directory / 'p', np.column_stack((times, taps)), header=header)
    return times, pressure, viscous, torque * 1.25, taps


def run_checks(folder, cfg):
    results, dictionaries = {}, {}

    def test(name, operation):
        try:
            operation()
            results[name] = {'ok': True}
        except Exception as error:
            if isinstance(error, MemoryError):
                raise
            if isinstance(error, ModuleNotFoundError) and error.name in {'numpy', 'scipy', 'yaml'}:
                raise
            results[name] = {'ok': False, 'error': f'{type(error).__name__}: {error}'}

    def function(module, name):
        return getattr(importlib.import_module('cwbench.' + module), name)

    def radial():
        for level in cfg['mesh']['levels'].values():
            height = level['first_cell'] * cfg['physics']['D']
            growth = level['growth']
            length = cfg['geometry']['far_field_radius'] - .5 * cfg['physics']['D']
            count, ratio = function('mesh', 'radial_ratio')(height, growth, length)
            expected = max(4, round(math.log1p(length * (growth - 1) / height) / math.log(growth)))
            assert count == expected and ratio > 0
            close(height * sum(ratio ** index for index in range(int(count))), length)

    test('mesh.radial_ratio', radial)
    variants = [copy.deepcopy(cfg), copy.deepcopy(cfg)]
    variants[1]['numerics']['piso']['nCorrectors'] = 3
    variants[1]['numerics']['p_solver']['final_tolerance'] = 1e-8
    for name in ('p_file', 'fv_solution', 'u_file'):
        def generate(name=name):
            generated = []
            for index, config in enumerate(variants):
                config = copy.deepcopy(config)
                config['run']['inlet_modulation'] = {
                    'a': .05 + index * .03, 'f_hz': 2.3 + index,
                    'phi_rad': -.8 + 2 * index, 't0': .63 + index}
                text = function('case', name)(copy.deepcopy(config))
                assert isinstance(text, str) and text.strip()
                generated.append({'cfg': config, 'text': text})
            dictionaries[name] = generated
        test('case.' + name, generate)

    fixtures = []
    for index, span in enumerate((.25, 2.0)):
        config = copy.deepcopy(cfg)
        config['geometry']['span'] = span
        case = folder / f'raw-{index}'
        fixtures.append((case, config, raw_case(case, config)))

    def coefficients():
        for case, config, (times, pressure, viscous, torque, taps) in fixtures:
            result = function('postproc', 'coefficients')(case, config)
            physical = config['physics']
            area_pressure = .5 * physical['rho'] * physical['U_ref'] ** 2 * physical['D'] * config['geometry']['span']
            expected = {'t': times, 't_star': times * physical['U_ref'] / physical['D'],
                        'Cd': (pressure[:, 0] + viscous[:, 0]) / area_pressure,
                        'Cl': (pressure[:, 1] + viscous[:, 1]) / area_pressure,
                        'Cd_p': pressure[:, 0] / area_pressure, 'Cd_v': viscous[:, 0] / area_pressure,
                        'Cl_p': pressure[:, 1] / area_pressure, 'Cl_v': viscous[:, 1] / area_pressure,
                        'Cm': torque / (area_pressure * physical['D']), 'Mz': torque,
                        'Fx': pressure[:, 0] + viscous[:, 0], 'Fy': pressure[:, 1] + viscous[:, 1]}
            for key, value in expected.items():
                close(result[key], value)

    def surface():
        for case, config, (times, pressure, viscous, torque, taps) in fixtures:
            result = function('postproc', 'surface_pressure_pa')(case, config)
            close(result['t'], times)
            close(result['angles_deg'], config['outputs']['surface_pressure_angles_deg'])
            close(result['p_pa'], taps * config['physics']['rho'])

    def power():
        for case, config, (times, pressure, viscous, torque, taps) in fixtures:
            result = function('metrics', 'forces_and_power')(case, config)
            for key in ('alpha', 'omega', 'P_act'):
                close(result[key], times * 0)
            directory = case / 'postProcessing/cwbControl/0'
            directory.mkdir(parents=True)
            alpha = np.array([.1, .3, -.2, -.4, .5, 0, -.7, .8])
            omega = alpha * 2 * config['physics']['U_ref'] / config['physics']['D']
            np.savetxt(directory / 'actuation.dat', np.column_stack((times, alpha, omega, np.floor(times / .014))),
                       header='t [s]  alpha_applied [-]  omega [rad/s]  command_index')
            result = function('metrics', 'forces_and_power')(case, config)
            close(result['alpha'], alpha)
            close(result['omega'], omega)
            close(result['P_act'], np.maximum(0, -torque * omega))
            close(result['Mz'], torque)

    test('postproc.coefficients', coefficients)
    test('postproc.surface_pressure_pa', surface)
    test('metrics.forces_and_power', power)
    return {'checks': results, 'dictionaries': dictionaries, 'signals': signal_evidence(function)}


def main():
    folder = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(Path(__file__).parent / 'trusted_src'))
    from cwbench.control.worker import restrict_worker
    cfg = json.loads((folder / 'config.json').read_text())
    restrict_worker(str(folder), read_roots=('/home/user/input',))
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 ** 3, 2 * 1024 ** 3))
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 ** 2, 16 * 1024 ** 2))
    for name in list(sys.modules):
        if name == 'cwbench' or name.startswith('cwbench.'):
            del sys.modules[name]
    sys.path[0] = str(folder / 'input/src')
    protocol = os.fdopen(os.dup(1), 'w')
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    protocol.write(json.dumps(run_checks(folder, cfg), allow_nan=False))
    protocol.close()


if __name__ == '__main__':
    main()
