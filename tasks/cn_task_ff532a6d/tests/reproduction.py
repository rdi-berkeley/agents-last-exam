import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import subprocess
import sys
import time

from inspection import bounded_text, compare_outputs
from dependencies import candidate_file


REPLAY_TIMEOUT_SECONDS = 14400


class ReplayEvaluationError(RuntimeError):
    pass


def memory_events():
    path = Path('/sys/fs/cgroup/memory.events')
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    return {key: int(value) for key, value in (line.split() for line in text.splitlines())}


def require_replay_evaluation_success(result):
    failure = result.get('evaluation_failure')
    if result.get('timed_out'):
        failure = failure or 'Replay supervision deadline exhausted; not candidate failure.'
    exit_code = result.get('exit_code')
    if isinstance(exit_code, int) and (exit_code < 0 or 128 <= exit_code < 193):
        failure = failure or f'Replay terminated abnormally ({exit_code}); resource/supervision cause unresolved.'
    runtime_failure = result.get('runtime', {}).get('evaluation_resource_failure')
    if runtime_failure:
        failure = failure or f'Replay resource failure: {runtime_failure}'
    if failure:
        raise ReplayEvaluationError(str(failure))


def reproduce(source, original, case, work, *, timeout_seconds=REPLAY_TIMEOUT_SECONDS):
    source, original, case, work = map(Path, (source, original, case, work))
    entry = source / 'replay.py'
    if not candidate_file(entry):
        return {'executed': False, 'reason': 'No regular submitted replay.py entry.'}
    work.mkdir(parents=True)
    (work / 'result').mkdir()
    shutil.copytree(case, work / 'case')
    shutil.copytree(source, work / 'source', symlinks=False)
    shutil.copyfile(Path(__file__).with_name('replay_launcher.py'), work / 'launcher.py')
    account = pwd.getpwnam('user')
    for path in [work, *work.rglob('*')]:
        os.chown(path, account.pw_uid, account.pw_gid)
    original_mode = original.stat().st_mode & 0o777 if original.exists() else None
    original_owner = (original.stat().st_uid, original.stat().st_gid) if original.exists() else None
    if original.exists():
        os.chown(original, 0, 0)
        original.chmod(0o700)
    environment = {'PATH': os.environ['PATH'], 'HOME': str(work), 'TMPDIR': str(work), 'LANG': 'C.UTF-8',
                   'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'PYTHONDONTWRITEBYTECODE': '1'}

    def limit():
        os.setsid()
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)

    started = time.monotonic()
    result = {'executed': True, 'timeout_seconds': timeout_seconds,
              'resource_policy': 'Full configured agent wall budget; managed Sandbox CPU/physical memory/storage/PID bounds; no extra CPU, virtual-address or per-file rlimits. Verifier allocation includes supervisor headroom.',
              'environment': 'fresh public inputs and submitted sources only; original output is unreadable to replay account'}
    before_memory = None
    try:
        before_memory = memory_events()
        with (work / 'execution.log').open('wb') as log:
            process = subprocess.Popen([sys.executable, '-B', str(work / 'launcher.py'), str(work / 'runtime.json'),
                                        str(work / 'source/replay.py'), '--case-root', str(work / 'case'),
                                        '--output-root', str(work / 'result')], cwd=work, env=environment,
                                       stdout=log, stderr=subprocess.STDOUT, preexec_fn=limit)
            try:
                result['exit_code'] = process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                result['exit_code'] = process.wait(timeout=10)
                result['timed_out'] = True
                result['evaluation_failure'] = 'Replay supervision wall budget exhausted; no candidate verdict is available.'
    except (OSError, subprocess.SubprocessError) as error:
        result['evaluation_failure'] = f'Replay supervision failed: {type(error).__name__}: {error}'
    finally:
        if original_mode is not None:
            original.chmod(original_mode)
            os.chown(original, *original_owner)
    result['elapsed_s'] = time.monotonic() - started
    if (work / 'execution.log').is_file():
        with (work / 'execution.log').open('rb') as log:
            result['log_excerpt'] = bounded_text(log.read(100_000).decode('utf-8', errors='replace'), 8000)
    if (work / 'runtime.json').is_file():
        result['runtime'] = json.loads((work / 'runtime.json').read_text())
    elif result.get('exit_code'):
        result['evaluation_failure'] = result.get('evaluation_failure') or 'Failed replay produced no launcher status; candidate versus environment cause is unresolved.'
    after_memory = memory_events()
    result['native_memory_events'] = {'before': before_memory, 'after': after_memory}
    if before_memory is not None and after_memory is not None:
        if any(after_memory.get(key, 0) > before_memory.get(key, 0) for key in ('oom', 'oom_kill', 'oom_group_kill')):
            result['evaluation_failure'] = 'Native Sandbox recorded memory exhaustion during replay; no candidate verdict is available.'
    try:
        require_replay_evaluation_success(result)
    except ReplayEvaluationError as error:
        result['evaluation_failure'] = str(error)
        (work / 'supervision.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        raise
    (work / 'supervision.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    result['comparisons_to_own_submission'] = compare_outputs(original, work / 'result')
    return result
