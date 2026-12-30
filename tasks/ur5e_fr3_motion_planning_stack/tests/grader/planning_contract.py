import json
import math
from pathlib import Path

from common import CandidateFailure, EvaluationError


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_elapsed(result, budget, measured_time):
    if not finite_number(measured_time) or measured_time < 0:
        raise EvaluationError('Invalid trusted planning duration')
    reported = result['planning_time_s']
    if not finite_number(reported) or reported < 0:
        raise CandidateFailure('planning time must be finite and nonnegative')
    if result['status'] == 'success' and max(reported, measured_time) > budget['max_time_s'] + 1e-9:
        raise CandidateFailure(f'success exceeds max_time_s: {max(reported, measured_time)} > {budget["max_time_s"]}')


def validate_budget(result, budget, measured_time=None, measured_queries=None):
    values = {'max_time_s': result['planning_time_s'],
              'max_state_queries': result['collision']['state_queries'],
              'max_expansions_or_iterations': result['stats']['expansions_or_iterations'],
              'max_nodes': result['stats']['nodes']}
    if any(not finite_number(value) or value < 0 for value in values.values()):
        raise CandidateFailure('planning statistics must be finite and nonnegative')
    if measured_queries is not None:
        if type(measured_queries) is not int or measured_queries < 0:
            raise EvaluationError('Invalid trusted checker count')
        if values['max_state_queries'] != measured_queries:
            raise CandidateFailure(f'reported state_queries {values["max_state_queries"]} != measured {measured_queries}')
        values['max_state_queries'] = measured_queries
    if measured_time is not None:
        if not finite_number(measured_time) or measured_time < 0:
            raise EvaluationError('Invalid trusted planning duration')
        if abs(values['max_time_s'] - measured_time) > max(0.02, 0.05 * measured_time):
            raise CandidateFailure('reported planning time differs from measured call duration')
        values['max_time_s'] = max(values['max_time_s'], measured_time)
    if result['status'] == 'success':
        for limit, value in values.items():
            tolerance = 1e-9 if limit == 'max_time_s' else 0
            if limit in budget and value > budget[limit] + tolerance:
                raise CandidateFailure(f'success exceeds {limit}: measured/reported {value} > {budget[limit]}')


def validate_cli_budget(result, budget, command_time, planning_time):
    if not finite_number(command_time) or command_time < 0:
        raise EvaluationError('Invalid trusted command duration')
    validate_budget(result, budget, measured_time=planning_time)
    if planning_time - command_time > max(0.02, 0.05 * command_time):
        raise EvaluationError('Trusted planning interval exceeds the entire command duration')
    if result['planning_time_s'] - command_time > max(0.02, 0.05 * command_time):
        raise CandidateFailure('reported planning time exceeds the entire command duration')


def read_cli_measurement(path):
    path = Path(path)
    try:
        content = path.read_text()
    except FileNotFoundError as error:
        if not Path(str(path) + '.startup').is_file():
            raise EvaluationError('CLI Python startup did not load the trusted planning observer') from error
        raise CandidateFailure('CLI did not invoke the shared request/checker planning interface') from error
    except OSError as error:
        raise EvaluationError(f'Cannot read trusted CLI call timing: {error}') from error
    try:
        records = [json.loads(line) for line in content.splitlines()]
        if not records:
            raise ValueError('no completed planning intervals')
        intervals, public_intervals = [], []
        for record in records:
            started, finished = record['started_s'], record['finished_s']
            if not finite_number(started) or not finite_number(finished) or not 0 <= started <= finished:
                raise ValueError('invalid planning interval')
            boundary = record.get('boundary', 'shared')
            if boundary not in ('public', 'shared'):
                raise ValueError('invalid planning boundary')
            (public_intervals if boundary == 'public' else intervals).append((started, finished))
        intervals = public_intervals or intervals
        intervals.sort()
        elapsed = 0.0
        start, end = intervals[0]
        for next_start, next_end in intervals[1:]:
            if next_start <= end:
                end = max(end, next_end)
            else:
                elapsed += end - start
                start, end = next_start, next_end
        elapsed += end - start
        if not finite_number(elapsed):
            raise ValueError('nonfinite measured duration')
        return elapsed
    except (ValueError, TypeError, KeyError) as error:
        raise EvaluationError(f'Invalid trusted CLI call timing: {error}') from error


def validate_reported_cost(result, cost):
    if not finite_number(cost) or cost < 0:
        raise CandidateFailure('path length is not representable as a finite nonnegative number')
    reported = result.get('path_cost')
    if (not finite_number(reported) or reported < 0
            or abs(reported - cost) > 1e-6 * max(1, cost)):
        raise CandidateFailure(f'reported path_cost {reported} != measured length {cost:.9g}')


def validate_command_exit(returncode):
    if returncode is None:
        raise CandidateFailure('planning command timed out')
    if returncode != 0:
        raise CandidateFailure(f'planning command exited {returncode}')


def read_plan_measurement(path):
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size > 65536:
            raise ValueError('measurement unavailable or oversized')
        with path.open('rb') as handle:
            content = handle.read(65537)
        if len(content) > 65536:
            raise ValueError('measurement oversized')
        records = [json.loads(line) for line in content.decode('utf-8').splitlines()]
        if not records or any(not finite_number(record.get('elapsed_s')) or record['elapsed_s'] < 0
                              or type(record.get('state_queries')) is not int or record['state_queries'] < 0
                              for record in records):
            raise ValueError('invalid measurement')
        elapsed = sum(record['elapsed_s'] for record in records)
        if not finite_number(elapsed):
            raise ValueError('nonfinite total duration')
        return elapsed, sum(record['state_queries'] for record in records)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError) as error:
        raise EvaluationError(f'CLI planner measurement cannot establish budget compliance: {error}') from error
