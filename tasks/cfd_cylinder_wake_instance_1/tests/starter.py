import hashlib
import json
import math
import os
from pathlib import Path
import pwd
import shutil
import signal
import subprocess

import yaml


FUNCTIONS = {
    'stage1': ('mesh.radial_ratio', 'case.p_file', 'case.fv_solution', 'postproc.coefficients',
               'postproc.surface_pressure_pa', 'signals.cycles', 'signals.stationary_window',
               'signals.steady_state', 'signals.spectrum_peak', 'signals.crossing_frequency', 'signals.window_stats'),
    'stage2': ('case.u_file',),
    'stage3': ('metrics.forces_and_power',),
}


def generated_file(relative):
    parts = Path(relative).parts
    return '__pycache__' in parts or Path(relative).suffix in ('.pyc', '.pyo') or any(
        part == 'Make' and index + 1 < len(parts) and parts[index + 1].startswith('linux')
        for index, part in enumerate(parts))


def integrity(starter, manifest):
    differences = []
    for relative, expected in manifest['files'].items():
        path = starter / relative
        if not path.is_file() or path.is_symlink():
            differences.append(relative + ': missing or replaced')
        elif hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            differences.append(relative + ': changed')
    for root in manifest['roots']:
        for path in sorted((starter / root).rglob('*')):
            relative = str(path.relative_to(starter))
            original = manifest['files'].get(str(Path(root) / path.name))
            if path.parent.name == 'lnInclude' and original and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == original:
                continue
            if (path.is_file() or path.is_symlink()) and relative not in manifest['files'] and not generated_file(relative):
                differences.append(relative + ': added protected content')
    path = starter / 'configs/benchmark.yaml'
    try:
        config = yaml.safe_load(path.read_text()) if not path.is_symlink() else None
    except (FileNotFoundError, UnicodeError, yaml.YAMLError):
        config = None
    for key, expected in manifest['config'].items():
        actual = config
        for component in key.split('.'):
            actual = actual.get(component) if isinstance(actual, dict) else None
        if actual != expected:
            differences.append('configs/benchmark.yaml:' + key)
    return differences


def scores(checks, differences):
    return {stage: sum(bool(checks.get(name, {}).get('ok')) for name in names) / len(names)
            if not differences else 0.0 for stage, names in FUNCTIONS.items()}


def completion_gates(delivery, documentation, implementation):
    return {criterion: delivery[stage] * delivery['overall'] * documentation * implementation[stage]
            for criterion, stage in (('S1.a.inputs', 'stage1'), ('S2.a.files', 'stage2'), ('S3.a.reported', 'stage3'))}


def dictionary_checks(payload, work):
    from cwbench import foam
    from cwbench.case import write_case
    from cwbench.config import derived
    from cwb_eval.dictionaries import inputs_are_safe
    from cwb_eval.foam_values import numerical_equivalent
    from cwb_eval.numerics import case_numerics, numerical_errors
    from cwb_eval.s1 import foamdict, last_number, vector

    checks = {}
    for name in ('p_file', 'fv_solution', 'u_file'):
        generated = payload.get(name, [])
        failures = []
        for index, item in enumerate(generated):
            config = item['cfg']
            case = work / f'{name}-{index}'
            write_case(config, case, end_time=2 * derived(config)['dt'])
            filename = {'p_file': '0/p', 'fv_solution': 'system/fvSolution', 'u_file': '0/U'}[name]
            (case / filename).write_text(item['text'])
            if not inputs_are_safe(case):
                failures.append('Invalid or unresolved dictionary')
                continue
            read = lambda file, entry: foamdict(case, file, entry)
            patches = config['geometry']['patches']
            if name == 'p_file':
                dimensions = read('0/p', 'dimensions')
                try:
                    dimensions = [float(value) for value in dimensions.strip('[] ').split()]
                except (AttributeError, ValueError):
                    dimensions = None
                if dimensions != [0, 2, -2, 0, 0, 0, 0]:
                    failures.append('Incorrect kinematic pressure dimensions')
                for patch, kind in [('inlet', 'zeroGradient'), ('cylinder', 'zeroGradient'),
                                    ('outlet', 'fixedValue'), ('frontBack', 'empty')]:
                    prefix = 'boundaryField/' + patches[patch]
                    actual = read('0/p', prefix + '/type')
                    equivalent_zero = kind == 'zeroGradient' and actual == 'fixedGradient' and last_number(read('0/p', prefix + '/gradient')) == 0
                    if actual != kind and not equivalent_zero:
                        failures.append('Incorrect pressure condition: ' + patch)
                if last_number(read('0/p', 'boundaryField/' + patches['outlet'] + '/value')) != 0:
                    failures.append('Outlet pressure must be zero')
            elif name == 'fv_solution':
                settings = case_numerics(read, config['numerics'])
                failures.extend(numerical_errors(settings))
                expected = config['numerics']
                for key in ('piso', 'U_solver', 'p_solver'):
                    if not numerical_equivalent(settings[key], expected[key]):
                        failures.append('Solver dictionary does not represent configured ' + key)
            else:
                prefix = 'boundaryField/' + patches['inlet']
                base = prefix + '/uniformValue'
                kind = read('0/U', base + '/type')
                if kind is None and read('0/U', base) == 'sine':
                    kind, base = 'sine', prefix + '/uniformValueCoeffs'
                amplitude = vector(read('0/U', base + '/amplitude'))
                level = vector(read('0/U', base + '/level'))
                frequency = last_number(read('0/U', base + '/frequency'))
                start = last_number(read('0/U', base + '/start')) or 0
                if read('0/U', prefix + '/type') != 'uniformFixedValue' or kind != 'sine' or amplitude is None or level is None or frequency is None:
                    failures.append('Missing valid modulated inlet')
                    continue
                modulation = config['run']['inlet_modulation']
                velocity = config['physics']['U_ref']
                for sample in (.13, .37, .81, 1.43):
                    expected = velocity * (1 + modulation['a'] * math.sin(2 * math.pi * modulation['f_hz'] * (sample - modulation['t0']) + modulation['phi_rad']))
                    actual = level[0] + amplitude[0] * math.sin(2 * math.pi * frequency * (sample - start))
                    if not math.isclose(actual, expected, rel_tol=1e-7, abs_tol=1e-7):
                        failures.append('Incorrect inlet phase, frequency, amplitude or mean')
                if any(abs(value) > 1e-10 for value in amplitude[1:] + level[1:]):
                    failures.append('Inlet must be streamwise')
            if not failures:
                for command in ('blockMesh', 'icoFoam'):
                    result = subprocess.run([command], cwd=case, env=foam.foam_env(),
                                            capture_output=True, text=True, timeout=120)
                    (case / f'log.{command}').write_text(result.stdout + result.stderr)
                    foam.check_runtime_exit(result.returncode, result.stdout + result.stderr)
                    if result.returncode:
                        failures.append(f'Generated {filename} is not runnable with {command}')
                        break
        checks['case.' + name] = {'ok': len(generated) == 2 and not failures, 'errors': failures}
    return checks


def stage_probe(folder):
    harness = folder / 'harness'
    source = Path(__file__).resolve().parent
    for relative in ('starter_probe.py', 'trusted_src/cwbench/__init__.py',
                     'trusted_src/cwbench/control/__init__.py',
                     'trusted_src/cwbench/control/worker.py'):
        destination = harness / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, destination)
        destination.chmod(0o644)
    for directory, _, _ in os.walk(harness):
        Path(directory).chmod(0o755)
    folder.chmod(0o755)
    return harness / 'starter_probe.py'


def assess_starter(starter, work, verification):
    from cwbench.config import load_config
    from starter_signals import assess_signals

    manifest = json.loads(Path('starter-manifest.json').read_text())
    differences = integrity(starter, manifest)
    folder = work / 'starter-check'
    folder.mkdir()
    work.chmod(0o755)
    probe = stage_probe(folder)
    sandbox = folder / 'candidate'
    sandbox.mkdir()
    if not (starter / 'src/cwbench').is_dir():
        checks = assess_signals(verification, {}, starter, folder)
        return scores(checks, differences), {'integrity': differences, 'checks': checks, 'error': 'starter source is absent'}
    shutil.copytree(starter, sandbox / 'input', symlinks=True, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    (sandbox / 'config.json').write_text(json.dumps(load_config()))
    user = pwd.getpwnam('cwb-controller')
    for directory, directories, files in os.walk(sandbox):
        os.chown(directory, user.pw_uid, user.pw_gid)
        for name in files:
            os.chown(Path(directory) / name, user.pw_uid, user.pw_gid, follow_symlinks=False)
    environment = {'PATH': '/usr/bin:/bin', 'TMPDIR': str(sandbox), 'PYTHONDONTWRITEBYTECODE': '1',
                   'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}
    stdout, stderr = folder / 'result.json', folder / 'stderr.txt'
    timed_out = False
    with stdout.open('w') as output, stderr.open('w') as errors:
        process = subprocess.Popen(['/usr/bin/python3.12', '-I', str(probe), str(sandbox)],
                                   cwd=sandbox, env=environment, user=user.pw_uid, group=user.pw_gid,
                                   extra_groups=[], start_new_session=True, stdout=output, stderr=errors)
        try:
            process.wait(timeout=90)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    if process.returncode:
        message = stderr.read_text()
        if not timed_out and process.returncode not in (-signal.SIGXCPU, -signal.SIGXFSZ):
            raise RuntimeError('Starter execution isolation/resource failure: ' + message)
        checks = {name: {'ok': False, 'error': f'Candidate execution exit {process.returncode}'}
                  for names in FUNCTIONS.values() for name in names}
        signal_results = {}
    else:
        result = json.loads(stdout.read_text())
        checks = result['checks']
        signal_results = result['signals']
        native = dictionary_checks(result['dictionaries'], folder)
        for name, check in native.items():
            if checks.get(name, {}).get('ok'):
                checks[name] = check
    checks.update(assess_signals(verification, signal_results, starter, folder))
    details = {'integrity': differences, 'checks': checks, 'worker_exit': process.returncode, 'timed_out': timed_out,
               'isolation': {'user': 'cwb-controller', 'network': 'seccomp blocked',
                             'cpu_seconds': 60, 'address_space_bytes': 2 * 1024 ** 3, 'pids': 64, 'timeout_seconds': 90}}
    (folder / 'assessment.json').write_text(json.dumps(details, indent=2))
    return scores(checks, differences), details
