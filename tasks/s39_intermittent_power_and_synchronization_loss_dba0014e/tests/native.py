import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from native_project import NativeEnvironmentUnavailable
from watchdog import OwnedProcess, atomic_json


NATIVE_SECONDS = 1200
STEP_SECONDS = {'worker_startup': 30, 'acquisition': 1020, 'cdp_attach': 30,
                'runtime_enable': 30, 'page_enable': 30, 'drc': 120, 'pour_listing': 30,
                'copper_rebuild': 120, 'copper_compare': 60, 'cdp_close': 30, 'playwright_shutdown': 30, 'cleanup': 60}
PROBE_SECONDS = 5


class NativeStepExpired(RuntimeError):
    def __init__(self, step, reason):
        super().__init__(reason)
        self.step = step


def probe(work, seconds):
    with (Path(work) / 'timeout-probe.log').open('wb') as output:
        owned = OwnedProcess([sys.executable, str(Path(__file__).with_name('native_probe.py')), str(work)],
                             stdout=output, stderr=subprocess.STDOUT)
        started = time.monotonic()
        try:
            while owned.process.poll() is None and time.monotonic() - started < seconds:
                owned.collect()
                time.sleep(.05)
        finally:
            killed = owned.stop()
    return {'exit_code': owned.process.returncode, 'seconds': time.monotonic() - started,
            'terminated_pids': killed, 'snapshot_available': (Path(work) / 'timeout.png').exists()}


def run_worker(command, work, deadline, *, bounds=STEP_SECONDS, inspection=probe):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    for name in ('native-steps.json', 'worker-result.json'):
        (work / name).unlink(missing_ok=True)
    started = time.monotonic()
    progress = {'step': 'worker_startup', 'started': started, 'status': 'running'}
    expired = None
    diagnostics = None
    with (work / 'worker.log').open('wb') as output:
        owned = OwnedProcess(command, stdout=output, stderr=subprocess.STDOUT)
        try:
            while owned.process.poll() is None:
                owned.collect()
                state = work / 'native-steps.json'
                if state.exists():
                    progress = json.loads(state.read_text())
                step = progress['step']
                if step not in bounds:
                    raise RuntimeError('Native worker published an unknown step: ' + step)
                now = time.monotonic()
                if now >= deadline or now - progress['started'] >= bounds[step]:
                    expired = 'native_stage' if now >= deadline else step
                    diagnostics = inspection(work, min(PROBE_SECONDS, max(0, deadline - now)))
                    break
                time.sleep(.1)
        finally:
            killed = owned.stop()
    record = {'expired': expired, 'last_step': progress, 'seconds': time.monotonic() - started,
              'exit_code': owned.process.returncode, 'terminated_pids': killed, 'inspection': diagnostics}
    atomic_json(work / 'worker-status.json', record)
    if expired:
        raise NativeStepExpired(expired, 'Native worker exceeded wall bound at ' + expired)
    if owned.process.returncode:
        raise NativeEnvironmentUnavailable('Native worker failed; see ' + str(work / 'worker.log'))
    return json.loads((work / 'worker-result.json').read_text())


def inspect_with_recovery(board_path, work, scratch, *, runner=run_worker, seconds=NATIVE_SECONDS):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + seconds - min(10, seconds / 10)
    events = []
    failed_step = None

    def execute(name, control=False):
        directory = work / name
        command = [sys.executable, str(Path(__file__).with_name('native_worker.py')),
                   '--board', str(Path(board_path).resolve()), '--work', str(directory.resolve()),
                   '--scratch', str(Path(scratch).resolve())]
        if control:
            command.append('--control')
        events.append({'attempt': name, 'state': 'started', 'seconds': time.monotonic() - started})
        atomic_json(work / 'native-recovery.json', events)
        result = runner(command, directory, deadline)
        events.append({'attempt': name, 'state': 'completed', 'seconds': time.monotonic() - started})
        return result

    try:
        for attempt in range(1, 3):
            try:
                result = execute('candidate-' + str(attempt))
                result['seconds'] = time.monotonic() - started
                atomic_json(work / 'native-drc.json', result)
                return result
            except NativeStepExpired as error:
                failed_step = error.step
                events.append({'attempt': 'candidate-' + str(attempt), 'state': 'expired', 'step': error.step,
                               'seconds': time.monotonic() - started})
                if error.step == 'native_stage':
                    raise NativeEnvironmentUnavailable('Whole native stage exhausted before attribution completed') from error
        try:
            control = execute('issued-control', control=True)
        except NativeStepExpired as error:
            raise NativeEnvironmentUnavailable('Candidate and issued control exceeded native wall bounds; '
                                               f'candidate step: {failed_step}; control step: {error.step}') from error
        if not control.get('available'):
            raise NativeEnvironmentUnavailable('Issued control did not complete full native inspection')
        result = {'available': False, 'status': 'candidate_native_step_unresponsive', 'control_opened': True,
                  'control_completed': True, 'failed_step': failed_step, 'last_state': failed_step,
                  'engine': 'LCEDA Professional bounded native inspection', 'errors': None,
                  'regions': None, 'copper_rebuild': None, 'seconds': time.monotonic() - started}
        atomic_json(work / 'native-drc.json', result)
        return result
    finally:
        atomic_json(work / 'native-recovery.json', events)


def inspect_native(board_path, work):
    with tempfile.TemporaryDirectory(prefix='.native-verification-', dir='/home/user') as scratch:
        Path(scratch).chmod(0o755)
        return inspect_with_recovery(board_path, work, scratch)
