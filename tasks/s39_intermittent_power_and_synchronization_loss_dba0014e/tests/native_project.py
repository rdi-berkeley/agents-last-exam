import json
from pathlib import Path
import threading
import time

from PIL import ImageGrab
from playwright.sync_api import Error as PlaywrightError

from native_import import NativeImportUnavailable, open_project
from native_startup import NativeStartupUnavailable, connect_editor


IMPORT_ATTEMPTS = 3
IMPORT_SECONDS = 240


class NativeEnvironmentUnavailable(RuntimeError):
    pass


def attempt_evidence(work, environment, error=None):
    state_path = Path(work, 'import-events.json')
    if not state_path.exists():
        state_path.write_text(json.dumps({'last_state': 'editor_unavailable', 'events': []}, indent=2))
    state = json.loads(state_path.read_text())
    if error is not None:
        state['failure'] = {'type': type(error).__name__, 'message': str(error),
                            'cause': str(error.__cause__) if error.__cause__ else None}
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    dialogs = Path(work, 'visible-dialogs.json')
    if not dialogs.exists():
        dialogs.write_text(json.dumps({'dialogs': [], 'state': state['last_state'],
                                     'inspection': 'No browser state was available; see startup-events.json'}, indent=2))
    if not Path(work, 'attempt.png').exists():
        ImageGrab.grab(xdisplay=environment['DISPLAY']).save(Path(work, 'attempt.png'))
    return state['last_state']


def acquire_project(manager, restart_editor, process_status, copied, environment, work, *, interrupt_editor, attempts=IMPORT_ATTEMPTS):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    events = []
    started = time.monotonic()
    last_error = None
    last_state = 'starting'
    try:
        for attempt in range(1, attempts + 1):
            attempt_work = work / ('import-attempt-' + str(attempt))
            attempt_work.mkdir(exist_ok=True)
            expired = threading.Event()

            def interrupt():
                expired.set()
                interrupt_editor()

            watchdog = threading.Timer(IMPORT_SECONDS, interrupt)
            deadline = time.monotonic() + IMPORT_SECONDS
            watchdog.daemon = True
            watchdog.start()
            failure = None
            try:
                browser, page = connect_editor(manager, restart_editor, process_status, attempt_work,
                                               deadline=deadline)
                events.append({'attempt': attempt, 'state': 'editor_ready', 'seconds': time.monotonic() - started})
                rule_name = open_project(page, copied, environment, attempt_work, deadline=deadline)
                if expired.is_set():
                    raise NativeImportUnavailable('Native project acquisition exceeded its wall deadline')
            except (PlaywrightError, NativeImportUnavailable, NativeStartupUnavailable) as error:
                failure = last_error = error
            finally:
                watchdog.cancel()
                watchdog.join()
                last_state = attempt_evidence(attempt_work, environment, failure)
            if failure is None:
                events.append({'attempt': attempt, 'state': 'pcb_ready', 'seconds': time.monotonic() - started})
                return browser, page, rule_name
            events.append({'attempt': attempt, 'state': 'import_unavailable', 'last_state': last_state,
                           'error_type': type(failure).__name__, 'error': str(failure),
                           'deadline_expired': expired.is_set(), 'seconds': time.monotonic() - started})
        raise NativeImportUnavailable('Native project unavailable after bounded state-driven recovery; last state: ' + last_state,
                                      last_state) from last_error
    finally:
        (work / 'project-import-events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2))


def acquire_with_control(manager, restart_editor, process_status, copied, control, environment, work, *, interrupt_editor):
    arguments = (manager, restart_editor, process_status)
    try:
        return acquire_project(*arguments, copied, environment, work, interrupt_editor=interrupt_editor), None
    except NativeImportUnavailable as candidate_error:
        attribution = {'available': False, 'status': 'candidate_not_openable', 'last_state': candidate_error.last_state,
                       'candidate_error': str(candidate_error), 'candidate_cause': str(candidate_error.__cause__),
                       'control_opened': False}
        try:
            acquire_project(*arguments, control, environment, Path(work) / 'control',
                            interrupt_editor=interrupt_editor, attempts=1)
        except NativeImportUnavailable as control_error:
            attribution.update(control_error=str(control_error), control_cause=str(control_error.__cause__))
            (Path(work) / 'import-attribution.json').write_text(json.dumps(attribution, ensure_ascii=False, indent=2))
            raise NativeEnvironmentUnavailable('Candidate and issued control both failed native acquisition; editor unusable. '
                                               f'Candidate last state: {candidate_error.last_state}; '
                                               f'control last state: {control_error.last_state}') from control_error
        attribution['control_opened'] = True
        (Path(work) / 'import-attribution.json').write_text(json.dumps(attribution, ensure_ascii=False, indent=2))
        return None, attribution
