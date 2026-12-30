import ast
from contextvars import ContextVar
from datetime import date, datetime, time
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
import sys
import threading
import traceback


ACTIVE_CONDITION = ContextVar('verification_condition', default=None)


def failure_location(error):
    return [{'file': entry.filename, 'line': entry.lineno, 'function': entry.name}
            for entry in traceback.extract_tb(error.__traceback__)]


def failed_check(error, dependency=None):
    result = {'status': 'FAILED', 'actual': str(error), 'failure_location': failure_location(error),
              'exception_type': type(error).__name__,
              'traceback': ''.join(traceback.format_exception(type(error), error, error.__traceback__))}
    if dependency is not None:
        result['dependency'] = dependency
    return result


def incomplete_check(error):
    """A probe the verifier itself could not finish reliably (its own tool, checkpoint or process failed).

    Nothing is inferred from it: the unfinished conditions are neither failed assertions nor successes,
    and they earn no credit unless other independent evidence supports them."""
    result = failed_check(error)
    result.update(status='INCOMPLETE', reason='Verifier inspection did not complete: ' + str(error),
                  inference='No failed assertion and no success is inferred for conditions this probe did not finish.')
    return result


def value_snapshot(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [value_snapshot(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((value_snapshot(item) for item in value), key=str)
    if isinstance(value, dict):
        return {str(key): value_snapshot(item) for key, item in value.items()}
    return {'unserialized_type': type(value).__name__}


@lru_cache(maxsize=128)
def assertion_sites(filename):
    source = Path(filename).read_text(encoding='utf-8-sig')
    result = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assert):
            names = sorted({entry.id for entry in ast.walk(node) if isinstance(entry, ast.Name)})
            result[node.lineno] = (node.end_lineno, ast.get_source_segment(source, node), names)
    return result


class AssertionRecorder:
    def __init__(self, root):
        self.root = str(Path(root).resolve()) + '/'
        self.pending = {}
        self.records = []

    def finish(self, frame, status, error=None):
        pending = self.pending.pop(id(frame), None)
        if pending is None:
            return
        end, record = pending
        record['status'] = status
        if error is not None:
            record['exception'] = {'type': type(error).__name__, 'message': str(error)}
        self.records.append(record)

    def trace(self, frame, event, argument):
        filename = frame.f_code.co_filename
        if not filename.startswith(self.root) or filename == __file__:
            return None
        pending = self.pending.get(id(frame))
        if event == 'exception':
            self.finish(frame, 'FAILED' if isinstance(argument[1], AssertionError) else 'INCOMPLETE', argument[1])
        elif event == 'return':
            self.finish(frame, 'PASSED')
        elif event == 'line':
            if pending and not pending[1]['line'] <= frame.f_lineno <= pending[0]:
                self.finish(frame, 'PASSED')
            if id(frame) not in self.pending:
                site = assertion_sites(filename).get(frame.f_lineno)
                if site:
                    end, expression, names = site
                    record = {'file': filename, 'line': frame.f_lineno, 'function': frame.f_code.co_name,
                              'assertion': expression, 'condition': ACTIVE_CONDITION.get(),
                              'operands': {name: value_snapshot(frame.f_locals[name]) for name in names
                                           if name in frame.f_locals}}
                    self.pending[id(frame)] = (end, record)
        return self.trace

    def __enter__(self):
        self.previous = sys.gettrace()
        self.previous_threads = threading.gettrace()
        sys.settrace(self.trace)
        threading.settrace(self.trace)
        return self

    def __exit__(self, *unused):
        sys.settrace(self.previous)
        threading.settrace(self.previous_threads)


class DependencyUnavailable(Exception):
    pass


class ConditionSuite:
    def __init__(self, candidate, candidate_error):
        self.candidate = candidate
        self.candidate_error = candidate_error
        self.stages = {}
        candidate.probe_evidence = self.stages

    def run(self, name, function):
        token = ACTIVE_CONDITION.set(name)
        try:
            actual = function()
        except DependencyUnavailable as error:
            self.stages[name] = {'status': 'NOT_RUN', 'dependency': str(error)}
        except (AssertionError, self.candidate_error) as error:
            self.stages[name] = failed_check(error, name)
        else:
            self.stages[name] = {'status': 'OBSERVED', 'actual': actual}
        finally:
            ACTIVE_CONDITION.reset(token)

    def require(self, name):
        stage = self.stages[name]
        if stage['status'] != 'OBSERVED':
            raise DependencyUnavailable(name)
        return stage['actual']

    def finish(self):
        failed = [name for name, stage in self.stages.items() if stage['status'] != 'OBSERVED']
        if failed:
            raise self.candidate_error('Independent conditions incomplete: ' + ', '.join(failed))
        return self.stages


def read_call_journal(path, offset=0):
    if not path.exists():
        return []
    with path.open(encoding='utf-8') as source:
        source.seek(offset)
        return [json.loads(line) for line in source if line.strip()]
