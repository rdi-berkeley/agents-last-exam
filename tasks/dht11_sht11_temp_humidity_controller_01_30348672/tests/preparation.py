import time
import traceback


class Preparation:
    def __init__(self, facts):
        self.facts = facts
        self.values = {}
        self.caps = {}
        facts['preparation_steps'] = {}
        facts['failed_checks'] = []

    def invoke(self, name, function):
        return function()

    def run(self, name, function, effects=None, requires=(), available=True):
        effects = effects or {}
        started = time.monotonic()
        unavailable = [step for step in requires if self.facts['preparation_steps'][step]['status'] != 'ok']
        record = {'criteria': sorted(effects), 'dependencies': list(requires)}
        self.facts['preparation_steps'][name] = record
        if unavailable or not available:
            record.update(status='blocked' if unavailable else 'absent', unavailable_dependencies=unavailable)
        else:
            try:
                self.values[name] = self.invoke(name, function)
                record['status'] = 'ok'
            except Exception as error:
                if isinstance(error, (MemoryError, ImportError, OSError)):
                    raise
                record.update(status='failed', exception_type=type(error).__name__, message=str(error),
                              traceback=traceback.format_exc())
                self.facts['failed_checks'].append({'step': name, **record})
        record['elapsed_seconds'] = time.monotonic() - started
        if record['status'] != 'ok':
            for criterion, cap in effects.items():
                self.caps[criterion] = min(self.caps.get(criterion, 1.0), cap)
        return self.values.get(name)

    def ok(self, name):
        return self.facts['preparation_steps'][name]['status'] == 'ok'


def zero_effects(*criteria):
    return dict.fromkeys(criteria, 0.0)
