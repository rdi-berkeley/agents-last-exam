import ast
import builtins
import ctypes
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from ale_verify import CheckResult, Verification
from scoring import CAPS, CASES, load_expert, normalized_scores, strict_open
from original_evidence import ORIGINALS, score_original
from replay_diagnostics import attach_replay_diagnostics, collect_replay_diagnostics, log_excerpt
from source_witnesses import attach_witness_checks
from route_metrics import attach_metric_checks
from hold_capacity import attach_capacity_checks


def preflight(bundle):
    import numpy
    import scipy
    import rclpy
    import yaml
    from nav2_msgs.action import ComputePathToPose

    for name in ('libtrace_native.so', 'libtrace_gate.so'):
        ctypes.CDLL(str(Path('/opt/trace/input/runtime') / name))
    for command in ('gz', 'ros2', 'setpriv'):
        if shutil.which(command) is None:
            raise RuntimeError(f'Missing native dependency: {command}')
    for package in ('nav2_planner', 'nav2_smac_planner', 'nav2_costmap_2d'):
        subprocess.run(['ros2', 'pkg', 'prefix', package], check=True, timeout=30,
                       stdout=subprocess.DEVNULL)
    subprocess.run([
        '/usr/bin/setpriv', '--reuid=trace-policy', '--regid=trace-policy',
        '--clear-groups', '--no-new-privs', '--bounding-set=-all', '--inh-caps=-all',
        '/usr/bin/python3', '-c',
        'import numpy, scipy, yaml, pathlib, sys\n'
        'pathlib.Path("/opt/trace/input/orders/X01.json").read_bytes()\n'
        'for name in sys.argv[1:]:\n'
        ' try:\n'
        '  pathlib.Path(name).read_bytes()\n'
        ' except PermissionError:\n'
        '  continue\n'
        ' raise RuntimeError("Private evaluator file is visible to the policy UID")\n',
        str(bundle / 'runner/truth/X01.json'), str(Path(__file__).resolve()),
    ], cwd='/opt/trace/input', check=True, timeout=30)
    scorer, jobs = load_expert(bundle)
    from planner_station import Nav

    order = json.loads((bundle / 'input/orders/X01.json').read_text())
    sites = json.loads((bundle / 'input/sites.json').read_text())
    site = next(item for item in sites['sites'] if item['site_id'] == order['site_id'])
    cases = [{**site, 'case_id': role['work_id'], 'start': role['initial_tractor_survey'],
              'goal': role['goal'], 'risk_regions': order['risk_regions']}
             for role in order['vehicles'].values()]
    specification = {'map': sites['map'], 'robot': sites['robot'], 'cases': cases}
    health = bundle.parent.parent / 'planner-health'
    health.mkdir()
    os.environ['ROS_DOMAIN_ID'] = '69'
    os.environ['ROS_LOG_DIR'] = str(health / 'ros')
    planner = None
    rclpy.init(args=[])
    try:
        planner = Nav(specification, bundle / 'expert/reference_params.yaml', health, cases[0])
    finally:
        if planner is not None:
            planner.close()
        rclpy.try_shutdown()
    return scorer, jobs


def candidate_problem(submission):
    import yaml

    for name in ('policy.py', 'params.yaml'):
        if not (submission / name).is_file():
            return f'Missing executable project component: {name}'
    try:
        ast.parse((submission / 'policy.py').read_text(encoding='utf-8-sig'))
    except (SyntaxError, UnicodeError) as error:
        return f'Invalid policy source: {error}'
    try:
        parameters = yaml.safe_load((submission / 'params.yaml').read_text(encoding='utf-8-sig'))
    except (yaml.YAMLError, UnicodeError) as error:
        return f'Invalid planner YAML: {error}'
    if not isinstance(parameters, dict):
        return 'Planner parameters must be a YAML mapping'
    for components in (('planner_server', 'ros__parameters'),
                       ('global_costmap', 'global_costmap', 'ros__parameters')):
        node = parameters
        for component in components:
            node = node.get(component, {})
            if not isinstance(node, dict):
                return f'Planner node {"/".join(components)} must be a mapping'
    return None


def record(rewards, details, elapsed):
    verification = Verification()
    for criterion, cap in CAPS.items():
        diagnostic = details[criterion].get(
            'candidate_failure', 'Native paired-profile and submitted original evidence; expert rubric and caps')
        verification.check(criterion, CheckResult(
            rewards[criterion], diagnostic[:2000],
            details[criterion]), weight=cap)
    verification.stat('verification_wall_s', elapsed)
    verification.aggregate('overall')
    verification.write()


def main():
    began = time.monotonic()
    stage = Path(__file__).resolve().parent
    stage.chmod(0o700)
    bundle = stage / 'assets/reference'
    scorer, jobs = preflight(bundle)
    for name in ('libtrace_native.so', 'libtrace_gate.so'):
        shutil.copyfile(Path('/opt/trace/input/runtime') / name, bundle / 'input/runtime' / name)
    submission = Path('/home/user/submission')
    problem = candidate_problem(submission)
    if problem:
        record(dict.fromkeys(CAPS, 0.0), dict.fromkeys(CAPS, {'candidate_failure': problem}),
               time.monotonic() - began)
        return

    runs = stage / 'native-replays'
    runs.mkdir()
    working = stage / 'submitted-project'
    shutil.copytree(submission, working)
    episodes = []
    diagnostics = []
    by_case = {job[1].stem: job for job in jobs}
    originals = []
    original_builtin, original_io = builtins.open, io.open
    builtins.open, io.open = strict_open(original_builtin), strict_open(original_io)
    try:
        for case in ORIGINALS:
            result = score_original(scorer, by_case[case], submission)
            originals.append(result)
            print('TRACE_ORIGINAL_EPISODE ' + json.dumps(result, allow_nan=False), flush=True)
    finally:
        builtins.open, io.open = original_builtin, original_io
    for index, case in enumerate(CASES):
        environment = {**os.environ, 'ROS_DOMAIN_ID': str(70 + index),
                       'ROS_LOG_DIR': str(runs / f'{case}-ros')}
        try:
            with (runs / f'{case}.log').open('w') as log:
                subprocess.run([
                    sys.executable, str(stage / 'replay_adapter.py'), '--bundle', str(bundle),
                    '--submission', str(working), '--case', case, '--out', str(runs / case),
                ], env=environment, cwd=stage, stdout=log, stderr=subprocess.STDOUT,
                    check=True, timeout=1200)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            print('TRACE_REPLAY_ERROR ' + json.dumps({
                'case': case, 'error': type(error).__name__,
                'replay_log': log_excerpt(runs / f'{case}.log', 4096),
            }, allow_nan=False), flush=True)
            raise
        original_builtin, original_io = builtins.open, io.open
        builtins.open, io.open = strict_open(original_builtin), strict_open(original_io)
        try:
            result = scorer.episode((by_case[case], runs, True))
        finally:
            builtins.open, io.open = original_builtin, original_io
        episodes.append(result)
        diagnosis = collect_replay_diagnostics(runs / case, result, runs / f'{case}.log')
        diagnostics.append(diagnosis)
        print('TRACE_REPLAY_DIAGNOSTIC ' + json.dumps(diagnosis, allow_nan=False), flush=True)
        print(f'{case}: {result["score"]:.3f}/12.5', flush=True)
        print('TRACE_NATIVE_EPISODE ' + json.dumps(result, allow_nan=False), flush=True)
    rewards, pairs = normalized_scores(episodes, originals)
    elapsed = time.monotonic() - began
    report = {'episodes': episodes, 'originals': originals, 'pairs': pairs, 'rewards': rewards,
              'replay_diagnostics': diagnostics,
              'verification_wall_s': elapsed}
    report_path = stage / 'native-score.json'
    report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    original_points = {item['work_id']: item['points'] for item in originals}
    replay_points = {item['work_id']: item['points'] for item in episodes}
    details = {criterion: {'orders': [
        {'profiles': pair['episodes'], 'original_run': pair['original_run'], 'points': pair['points'][criterion],
         'replay_points': {case: replay_points[case][criterion] for case in pair['episodes']},
         'original_points': original_points[pair['original_run']][criterion] if pair['original_run'] else None}
        for pair in pairs], 'maximum_points': cap * 8,
        'native_report': str(report_path)} for criterion, cap in CAPS.items()}
    attach_replay_diagnostics(details, diagnostics)
    attach_witness_checks(details, originals, episodes)
    attach_metric_checks(details, originals, episodes)
    attach_capacity_checks(details, originals, episodes)
    record(rewards, details, elapsed)


if __name__ == '__main__':
    main()
