import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

STAGE_WEIGHTS = {1: 0.05, 2: 0.60, 3: 0.15, 4: 0.20}


def repository_evidence(output):
    root = Path(output).resolve()
    result = subprocess.run(
        ['/usr/bin/git', '-c', f'safe.directory={root}', '-c', 'core.hooksPath=/dev/null',
         '-c', 'core.fsmonitor=false', '-C', str(root), 'rev-parse', '--show-toplevel'],
        capture_output=True, text=True, timeout=15,
        env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'GIT_CONFIG_GLOBAL': '/dev/null',
             'GIT_CONFIG_SYSTEM': '/dev/null', 'GIT_OPTIONAL_LOCKS': '0'})
    if result.returncode not in (0, 1, 128) or any(message in result.stderr.lower() for message in (
            'input/output error', 'cannot allocate memory', 'resource temporarily unavailable', 'permission denied')):
        raise RuntimeError(f'Git working-tree inspection failed: {result.stderr[-1500:]}')
    top = result.stdout.strip()
    valid = result.returncode == 0 and bool(top) and Path(top).resolve() == root
    return {'valid_project_root': valid, 'detail': top if valid else result.stderr[:300] or
            'Output is not the root of a readable Git working tree'}


def unpack_output(output):
    root = Path(output).resolve()
    packed = root / 'project.tar.gz'
    parts = sorted(root.glob('project.tar.gz.part-*'))
    if not packed.is_file() and not parts:
        return
    with tempfile.TemporaryDirectory(prefix='.unpack-', dir=root.parent) as temporary:
        if parts:
            if packed.exists() or [path.name for path in parts] != [
                    f'project.tar.gz.part-{index:05d}' for index in range(len(parts))]:
                raise ValueError('Ambiguous or incomplete project archive parts')
            packed = Path(temporary) / 'project.tar.gz'
            with packed.open('wb') as destination:
                for path in parts:
                    with path.open('rb') as source:
                        shutil.copyfileobj(source, destination, length=1048576)
        with tarfile.open(packed, 'r|gz') as archive:
            for member in archive:
                destination = (root / member.name).resolve()
                if (not destination.is_relative_to(root) or destination == root / 'project.tar.gz'
                        or destination in parts or not (member.isfile() or member.isdir())):
                    raise ValueError(f'Invalid project archive entry: {member.name}')
                archive.extract(member, root, filter='data')


def torque_capacity_covers(force_range, gear, effort, rounding=0.0):
    capacity = [float(force) * float(gear) for force in force_range]
    if len(capacity) != 2 or not all(math.isfinite(value) for value in capacity):
        return False
    tolerance = max(effort * 1e-6, rounding)
    return min(capacity) <= -effort + tolerance and max(capacity) >= effort - tolerance


def normalize_checks(report, catalogue):
    if not isinstance(report, dict) or not isinstance(report.get('checks'), list):
        raise ValueError('Runtime evaluator omitted its checks array')
    if report.get('infra_errors'):
        raise RuntimeError('Reference evaluator failed: ' + json.dumps(report['infra_errors']))
    observed = {}
    for item in report['checks']:
        name = item['id']
        if name in observed:
            raise ValueError(f'Duplicate check: {name}')
        value = float(item['pass'])
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f'Invalid score for {name}: {value}')
        observed[name] = item
    unknown = set(observed) - {item['id'] for item in catalogue}
    if unknown:
        raise ValueError(f'Unmapped checks: {sorted(unknown)}')
    missing = {item['id'] for item in catalogue} - set(observed)
    if missing:
        raise ValueError(f'Runtime evaluator omitted required checks: {sorted(missing)}')
    return [dict(spec, **{'pass': observed[spec['id']]['pass'],
                         'detail': observed[spec['id']].get('detail', '')},
                 **({'success': observed[spec['id']]['success']} if 'success' in observed[spec['id']] else {}))
            for spec in catalogue]


def unavailable_checks(catalogue, detail='Required deliverable unavailable'):
    return [dict(spec, **{'pass': 0.0, 'detail': detail}) for spec in catalogue]


def stage_scores(checks, documentation):
    scores = {}
    for stage in STAGE_WEIGHTS:
        selected = [item for item in checks if item['stage'] == stage]
        total = sum(item['weight'] for item in selected) + 1.0
        signed = sum(item['weight'] * (2 * item['pass'] - 1) for item in selected)
        signed += 2 * documentation[stage] - 1
        scores[stage] = max(0.0, min(1.0, signed / total))
    return scores


def select_metric_paths(paths):
    groups = {}
    for path in sorted(paths):
        try:
            metadata = json.loads(Path(path).read_text())
            if not isinstance(metadata, dict):
                raise ValueError('metrics must be an object')
            kind = 'diagnostic' if metadata.get('diagnostic') else metadata.get('kind', 'invalid')
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError):
            kind = 'invalid'
            metadata = {}
        if kind not in ('hold', 'track', 'diagnostic'):
            kind = 'invalid'
        groups.setdefault(kind, []).append((path, metadata))
    selected = []
    for kind in sorted(groups):
        def priority(item):
            path, metadata = item
            try:
                offset = max((abs(float(value)) for value in metadata.get('initial_offset_rad', [])), default=0.0)
            except (TypeError, ValueError):
                offset = 0.0
            return metadata.get('pass') is not True, -offset, path
        ordered = sorted(groups[kind], key=priority)
        chosen = []
        if kind == 'hold':
            targets = set()
            for path, metadata in ordered:
                target = json.dumps(metadata.get('target', []), sort_keys=True)
                if target not in targets:
                    targets.add(target)
                    chosen.append(path)
                if len(chosen) == 4:
                    break
        chosen.extend(path for path, metadata in ordered if path not in chosen)
        selected.extend(chosen[:4])
    return selected
