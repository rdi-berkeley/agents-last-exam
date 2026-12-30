import json
import os
from pathlib import Path
import signal
import subprocess
import time


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def processes():
    result = {}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            fields = (entry / 'stat').read_text().rsplit(') ', 1)[1].split()
            result[int(entry.name)] = (int(fields[1]), fields[19])
        except (FileNotFoundError, ProcessLookupError):
            continue
    return result


class OwnedProcess:
    def __init__(self, command, **options):
        self.process = subprocess.Popen(command, start_new_session=True, **options)
        self.owned = {}
        self.collect()

    def collect(self):
        current = processes()
        roots = {pid for pid, identity in self.owned.items()
                 if pid in current and current[pid][1] == identity}
        if not self.owned and self.process.pid in current and current[self.process.pid][0] == os.getpid():
            roots.add(self.process.pid)
        while True:
            children = {pid for pid, (parent, identity) in current.items() if parent in roots}
            if children <= roots:
                break
            roots |= children
        for pid in roots:
            if pid in current:
                self.owned[pid] = current[pid][1]
        return current

    def stop(self):
        stopped = set()
        for attempt in range(5):
            current = self.collect()
            pending = {pid for pid, identity in self.owned.items()
                       if pid in current and current[pid][1] == identity} - stopped
            for pid in pending:
                try:
                    os.kill(pid, signal.SIGSTOP)
                except ProcessLookupError:
                    pass
            stopped |= pending
            if not pending:
                break
        current = processes()
        killed = []
        for pid, identity in self.owned.items():
            if pid in current and current[pid][1] == identity:
                try:
                    os.kill(pid, signal.SIGKILL)
                    killed.append(pid)
                except ProcessLookupError:
                    pass
        self.process.wait(timeout=5)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            remaining = []
            for pid in killed:
                try:
                    fields = Path('/proc', str(pid), 'stat').read_text().rsplit(') ', 1)[1].split()
                    if fields[19] == self.owned[pid] and fields[0] != 'Z':
                        remaining.append(pid)
                except (FileNotFoundError, ProcessLookupError):
                    pass
            if not remaining:
                break
            time.sleep(.01)
        return killed


class StepJournal:
    def __init__(self, work):
        self.path = Path(work) / 'native-steps.json'
        self.started = time.monotonic()
        self.state = {'step': 'worker_startup', 'started': self.started, 'status': 'running',
                      'method': None, 'last_event': None, 'events': [], 'event_count': 0}
        self.save()

    def save(self):
        atomic_json(self.path, self.state)

    def event(self, name):
        self.state['last_event'] = name
        self.record('cdp_event', event=name)

    def record(self, state, **details):
        self.state['event_count'] += 1
        self.state['events'].append({'state': state, 'seconds': time.monotonic() - self.started, **details})
        self.state['events'] = self.state['events'][-128:]
        self.save()

    def call(self, step, operation, method=None):
        self.state.update(step=step, started=time.monotonic(), status='running', method=method)
        self.record('step_started', step=step, method=method)
        result = operation()
        self.state['status'] = 'completed'
        self.record('step_completed', step=step, method=method)
        return result
