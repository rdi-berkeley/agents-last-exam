from __future__ import annotations

import copy
import json
import hashlib
import math
import os
from collections import Counter
from pathlib import Path
import subprocess
import sys
import time

from ale_verify import CheckResult, Verification
from formal_evidence import retain_formal_evidence

STAGE = Path(__file__).resolve().parent
EVALUATION = STAGE / 'assets/evaluation'
SOURCE = Path('/home/user/submission')
# ale_verify refuses a check whose raw_value exceeds 64 KiB of compact UTF-8 JSON. The
# case_score details also carry the formal-evidence summary (at most 19 fixed-shape file
# entries, under 11 KiB even with 255-byte names), so report_details() keeps its own part
# within 52 KiB.
REPORT_DETAILS_MAX_BYTES = 52 * 1024


def report_score(report):
    if report['outcome'] != 'scored':
        raise RuntimeError('Native assessment failed: ' + json.dumps(report['failures']))
    score = report['case_score']
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
        raise RuntimeError('Reviewed grader did not return a finite case score')
    return float(score)


def launch_note(source):
    path = source / 'SUBMISSION.md'
    if not path.is_file():
        return False, 'Required SUBMISSION.md launch note is missing'
    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        return False, 'SUBMISSION.md is not UTF-8 Markdown'
    if not any(interface in text for interface in ('scripts/run_agent.py', 'solution.launch.py')):
        return False, 'SUBMISSION.md does not identify the published launch interface'
    return True, 'Published launch interface documented'


def report_details(report):
    encoded = json.dumps(report, sort_keys=True, allow_nan=False).encode()
    failures = Counter(failure['code'] for failure in report['failures'])
    details = {
        'gates': {name: {'pass': gate['pass']} for name, gate in report['gates'].items()},
        'metrics': report['metrics'], 'normalized': report['normalized'],
        'success': report['success'], 'efficiency': report['efficiency'],
        'failure_counts': dict(failures),
        'failure_examples': [{'code': failure['code'], 'detail': failure['detail'][:400]}
                             for failure in report['failures'][:12]],
        'official_case_score': report['case_score'],
        'full_report': 'case-report.json', 'canonical_report_sha256': hashlib.sha256(encoded).hexdigest(),
        'report': report,
    }
    return bounded_report_details(details)


def json_bytes(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode())


def report_lists(value, path=''):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from report_lists(item, f'{path}/{key}')
    elif isinstance(value, list):
        yield path, value
        for index, item in enumerate(value):
            yield from report_lists(item, f'{path}/{index}')


def bounded_report_details(details, limit=REPORT_DETAILS_MAX_BYTES):
    """Return details unchanged when they fit; otherwise a deterministic bounded copy.

    The score is computed before this and does not depend on it. Only the embedded copy
    of the grader report is reduced first: its largest list is cut to the longest prefix
    (grader order) that fits, then the next largest, ties by path. Should even an empty-list
    copy not fit, the copy is left out, then trailing failure examples. Every cut is listed
    in report_bounding. The complete report remains case-report.json, identified by
    canonical_report_sha256 and retained in the formal evidence.
    """
    complete_bytes = json_bytes(details)
    if complete_bytes <= limit:
        return details
    report = copy.deepcopy(details['report'])
    truncated = []
    note = {'limit_bytes': limit, 'complete_bytes': complete_bytes, 'truncated_lists': truncated,
            'rule': 'report lists cut to their longest fitting prefix, largest list first; '
                    'omitted items are absent from this copy only, not from case-report.json'}
    bounded = dict(details, report=report, report_bounding=note)
    while json_bytes(bounded) > limit:
        candidates = sorted((-json_bytes(items), path, items) for path, items in report_lists(report) if items)
        if not candidates:
            break
        _, path, items = candidates[0]
        complete = list(items)
        record = next((entry for entry in truncated if entry['path'] == path), None)
        if record is None:
            record = {'path': path, 'total': len(complete)}
            truncated.append(record)
        low, high = 0, len(complete) - 1
        while low < high:
            middle = (low + high + 1) // 2
            items[:], record['kept'] = complete[:middle], middle
            if json_bytes(bounded) <= limit:
                low = middle
            else:
                high = middle - 1
        items[:], record['kept'] = complete[:low], low
    if json_bytes(bounded) > limit:
        del bounded['report']
        note.update(truncated_lists=[], report='omitted: does not fit even with every list emptied')
    examples = bounded['failure_examples'] = list(bounded['failure_examples'])
    if json_bytes(bounded) > limit and examples:
        note['failure_examples_total'] = len(examples)
        while examples and json_bytes(bounded) > limit:
            examples.pop()
        note['failure_examples_kept'] = len(examples)
    if json_bytes(bounded) > limit:
        kept = ('official_case_score', 'full_report', 'canonical_report_sha256', 'report_bounding')
        note['omitted_fields'] = [key for key in bounded if key not in kept]
        bounded = {key: bounded[key] for key in kept if key in bounded}
    return bounded


def emit_runtime_diagnostics(episode, names=('build.log', 'monitor.log', 'simulator.log', 'agent.log')):
    for name in names:
        path = episode / name
        if not path.is_file():
            continue
        with path.open('rb') as stream:
            start = stream.read(24576)
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(len(start), size - 8192))
            end = stream.read(8192)
            samples = []
            if size > 65536:
                for fraction in (0.2, 0.4, 0.6, 0.8):
                    offset = min(size - 12288, max(len(start), int(size * fraction)))
                    stream.seek(offset)
                    samples.append((offset, stream.read(4096)))
        separator = b'\n[intermediate log bytes omitted]\n' if size > len(start) + len(end) else b''
        sys.stderr.write(f'\n--- {name} ({size} bytes) ---\n')
        sys.stderr.write(start.decode('utf-8', errors='replace'))
        for offset, fragment in samples:
            sys.stderr.write(f'\n--- {name}: fixed sample at byte {offset} ---\n')
            sys.stderr.write(fragment.decode('utf-8', errors='replace'))
        sys.stderr.write((separator + end).decode('utf-8', errors='replace'))
        sys.stderr.write('\n')


def runtime_summary(path):
    if not path.is_file():
        return {'present': False}
    with path.open('rb') as stream:
        payload = stream.read(8 * 1024 * 1024)
        truncated = bool(stream.read(1))
    phases = {'STARTING', 'INITIAL_UNDOCK_TURN', 'INITIAL_UNDOCK', 'INITIAL_OBSERVATION',
              'RECHECKING', 'NAVIGATING', 'OBSERVING', 'SAMPLING', 'RETURNING', 'DOCKING',
              'EXPORTING', 'COMPLETE', 'ABORTED'}
    kinds = {'exploration', 'radio', 'return', 'backtrack', 'docking_predock'}
    dock_states = {'idle', 'acquire', 'navigating_predock', 'align', 'approach', 'hold', 'succeeded', 'failed'}
    durations, navigation, docking, goals, failures = (Counter() for _ in range(5))
    previous = None
    invalid = 0
    for line in payload.splitlines():
        if len(line) > 16384:
            invalid += 1
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            invalid += 1
            continue
        if not isinstance(event, dict):
            invalid += 1
            continue
        event_kind = event.get('kind')
        goal_kind = event.get('goal_kind')
        goal_kind = goal_kind if isinstance(goal_kind, str) and goal_kind in kinds else 'other'
        if event_kind == 'navigation_goal':
            goals[goal_kind] += 1
        if event_kind == 'navigation_result' and event.get('success') is False:
            failures[goal_kind] += 1
        if event_kind != 'telemetry':
            continue
        stamp = event.get('stamp_s')
        if type(stamp) not in (int, float) or not 0 <= stamp <= 1e9 or not math.isfinite(stamp):
            invalid += 1
            continue
        if previous is not None:
            elapsed = stamp - previous['stamp']
            if elapsed < 0:
                invalid += 1
                continue
            durations[previous['phase']] += elapsed
            if previous['phase'] == 'NAVIGATING':
                navigation[previous['goal_kind']] += elapsed
            if previous['phase'] == 'DOCKING':
                docking[previous['dock_state']] += elapsed
        phase = event.get('phase')
        phase = phase if isinstance(phase, str) and phase in phases else 'other'
        dock = event.get('docking')
        state = dock.get('state') if isinstance(dock, dict) else None
        state = state if isinstance(state, str) and state in dock_states else 'other'
        previous = {'stamp': stamp, 'phase': phase, 'goal_kind': goal_kind, 'dock_state': state}
    return {'present': True, 'truncated': truncated, 'bytes_read': len(payload),
            'invalid_records': invalid, 'phase_seconds': dict(durations),
            'navigation_seconds': dict(navigation), 'docking_seconds': dict(docking),
            'navigation_goals': dict(goals), 'navigation_failures': dict(failures)}


def main():
    STAGE.chmod(0o700)
    sys.path.insert(0, '/opt/survey/private')
    sys.path.insert(0, str(EVALUATION / 'benchmark'))
    from native_episode import CandidateError, execute, regular_tree
    from cases import load_test_cases
    from grader.params import load_parameters
    from grader.truth import build_case_truth
    from grader.inputs import select_case

    parameters = load_parameters(EVALUATION / 'benchmark/grader/calibration/params-v3.json')
    testset = load_test_cases(EVALUATION / 'testset')
    selected = next(case for case in testset['cases'] if case['case_id'] == 'T05')
    build_case_truth(select_case('T05', EVALUATION / 'testset'), parameters)
    for required in ('/opt/ros/jazzy/setup.bash', '/opt/survey/runtime/install/setup.bash'):
        if not Path(required).is_file():
            raise RuntimeError('Required runtime installation is unavailable: ' + required)
    verification = Verification()
    shared_memory = os.statvfs('/dev/shm')
    verification.stat('shared_memory_capacity_bytes', shared_memory.f_frsize * shared_memory.f_blocks)
    documented, documentation_reason = launch_note(SOURCE)
    verification.check('launch_documentation', CheckResult(float(documented), documentation_reason))
    score = 0.0
    details = {}
    started = time.monotonic()
    try:
        regular_tree(SOURCE)
        episode = STAGE / 'native-episode'
        testset_root = EVALUATION / 'testset'
        execute(SOURCE, episode, case_id='T05',
                world=testset_root / selected['world'],
                scenario=testset_root / selected['scenario'],
                scene=testset_root / selected['scene'],
                resources=testset_root / 'T05/models', source_root=testset_root,
                physics_seed=selected['physics_seed'])
        emit_runtime_diagnostics(episode, ('agent.log', 'episode.json'))
        sys.stderr.write('\n--- Optional controller runtime summary (not scored) ---\n')
        sys.stderr.write(json.dumps(runtime_summary(episode / 'agent/reference-events.jsonl'), sort_keys=True) + '\n')
        report_path = STAGE / 'case-report.json'
        environment = dict(os.environ)
        environment.update(PYTHONHASHSEED='0', OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
                           MKL_NUM_THREADS='1', TMPDIR=str(STAGE / 'scratch'))
        Path(environment['TMPDIR']).mkdir()
        command = [sys.executable, str(EVALUATION / 'benchmark/grade.py'), 'case',
                   '--episode', str(episode), '--case', 'T05',
                   '--params', str(EVALUATION / 'benchmark/grader/calibration/params-v3.json'),
                   '--testset-root', str(testset_root), '--work-dir', str(STAGE / 'parsed'),
                   '--output', str(report_path)]
        with (STAGE / 'grader.log').open('w') as logfile:
            subprocess.run(command, env=environment, stdout=logfile, stderr=subprocess.STDOUT,
                           check=True, timeout=1500)
        report = json.loads(report_path.read_text())
        score = report_score(report)
        details = report_details(report)
        reason = 'Reviewed native-episode case score; frozen metric parameters'
    except CandidateError as error:
        (STAGE / 'candidate-error.txt').write_text(str(error))
        reason = str(error)[:1800]
        details = {'candidate_error': reason}
    except Exception:
        emit_runtime_diagnostics(STAGE / 'native-episode')
        raise
    finally:
        details['formal_evidence'] = retain_formal_evidence(
            STAGE, sys.stderr, os.environ.get('ALE_EPISODE_ID'))
    verification.check('case_score', CheckResult(score, reason, details))
    verification.stat('verify_wall_seconds', time.monotonic() - started)
    verification.aggregate('overall', inputs=['case_score'])
    verification.write()


if __name__ == '__main__':
    main()
