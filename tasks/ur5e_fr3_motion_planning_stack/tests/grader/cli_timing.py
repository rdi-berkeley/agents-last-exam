import dis
import functools
import inspect
import json
import os
import sys
import threading
import time
import types


def callable_targets(function):
    targets = []
    seen = set()
    while id(function) not in seen:
        seen.add(id(function))
        if isinstance(function, functools.partial):
            function = function.func
            continue
        if inspect.ismethod(function):
            function = function.__func__
        if not inspect.isfunction(function):
            function = type(function).__call__
        code = getattr(function, '__code__', None)
        if code is None:
            raise ValueError('The public planner must be a Python callable')
        targets.append([os.path.realpath(code.co_filename), code.co_firstlineno, code.co_name])
        if not hasattr(function, '__wrapped__'):
            break
        function = function.__wrapped__
    return targets


def shared_targets(function):
    targets = callable_targets(function)
    pending = set()

    class Checker:
        state_queries = 0

        def is_state_valid(self, configuration):
            self.state_queries += 1
            return True

        def is_edge_valid(self, start, goal):
            return self.is_state_valid(start) and self.is_state_valid(goal)

    def profile(frame, event, result):
        if event == 'call':
            values = tuple(frame.f_locals.values())
            request = any(isinstance(value, dict) and {'planner', 'start', 'goal', 'budget'} <= value.keys()
                          for value in values)
            if request and any(callable(getattr(value, 'is_state_valid', None))
                               and callable(getattr(value, 'is_edge_valid', None)) for value in values):
                pending.add(id(frame))
        elif event == 'return' and id(frame) in pending:
            pending.remove(id(frame))
            if isinstance(result, dict) and result.get('schema') == 'ale.stage3.plan_result/1':
                code = frame.f_code
                target = [os.path.realpath(code.co_filename), code.co_firstlineno, code.co_name]
                if target not in targets:
                    targets.append(target)

    for planner in ('astar', 'rrt'):
        request = {'schema': 'ale.stage3.plan_request/1', 'planner': planner,
                   'joint_names': ['probe_x', 'probe_y'], 'lower': [-1, -1], 'upper': [1, 1],
                   'continuous': [False, False], 'start': [0, 0], 'goal': [.1, .1],
                   'settings': {'resolution': [.1, .1], 'origin': [0, 0]} if planner == 'astar'
                   else {'step': .2, 'goal_bias': 1.0, 'connect_tolerance': .1, 'seed': 17},
                   'budget': {'max_time_s': .05, 'max_state_queries': 100,
                              'max_expansions_or_iterations': 100, 'max_nodes': 100}}
        previous = sys.getprofile()
        try:
            sys.setprofile(profile)
            function(request, Checker())
        except Exception:
            pass
        finally:
            sys.setprofile(previous)
            pending.clear()
    return targets


def discover_targets(sandbox, python, api_dir):
    from common import CandidateFailure, EvaluationError

    returncode, output, error = sandbox.run(
        [python, sandbox.shim, 'planner_targets', str(api_dir)], 60,
        tag='planner_targets', isolate_net=True)
    if returncode is None:
        raise CandidateFailure('Planner API import timed out')
    if returncode != 0:
        raise EvaluationError(f'Planner boundary probe failed: {error[-1000:]}')
    try:
        result = json.loads(output)
    except ValueError as error:
        raise EvaluationError('Planner boundary probe returned invalid telemetry') from error
    if result.get('candidate_error'):
        raise CandidateFailure(f'Planner API import failed: {result["candidate_error"]}')
    targets = result.get('targets')
    if not isinstance(targets, list) or not targets or any(
            not isinstance(target, list) or len(target) != 3
            or not isinstance(target[0], str) or type(target[1]) is not int
            or not isinstance(target[2], str) for target in targets):
        raise EvaluationError('Planner boundary probe omitted its callable identities')
    return targets


def timing_environment(sandbox, targets, measurement):
    return {'PYTHONPATH': sandbox.cli_startup,
            'ALE_PLAN_TARGETS': json.dumps(targets), 'ALE_PLAN_MEASUREMENT': str(measurement),
            'PYTHONDONTWRITEBYTECODE': '1'}


def install_boundary_timer(targets, measurement):
    targets = {tuple(target) for target in targets}
    files = {target[0] for target in targets}
    wrappers = {}
    local = threading.local()

    def wrap(function):
        if not isinstance(function, types.FunctionType):
            return function
        code = function.__code__
        identity = (os.path.realpath(code.co_filename), code.co_firstlineno, code.co_name)
        if identity not in targets:
            return function
        if function in wrappers:
            return wrappers[function]

        @functools.wraps(function)
        def measured(*args, **kwargs):
            if getattr(local, 'active', False):
                return function(*args, **kwargs)
            previous_trace = sys.gettrace()
            sys.settrace(None)
            local.active = True
            started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                finished = time.perf_counter()
                local.active = False
                record = {'started_s': started, 'finished_s': finished,
                          'elapsed_s': finished - started, 'boundary': 'public'}
                with open(measurement, 'a') as handle:
                    handle.write(json.dumps(record) + '\n')
                sys.settrace(previous_trace)

        wrappers[function] = measured
        return measured

    def binding(namespace, name):
        value = namespace.get(name)
        replacement = wrap(value)
        if replacement is not value:
            namespace[name] = replacement
        elif isinstance(value, type) and value.__module__ == namespace.get('__name__'):
            for attribute, member in tuple(vars(value).items()):
                original = member.__func__ if isinstance(member, (staticmethod, classmethod)) else member
                replacement = wrap(original)
                if replacement is not original:
                    setattr(value, attribute, type(member)(replacement)
                            if isinstance(member, (staticmethod, classmethod)) else replacement)

    def trace(frame, event, argument):
        if event != 'call' or frame.f_code.co_name != '<module>':
            return None
        if os.path.realpath(frame.f_code.co_filename) not in files:
            return None
        pending_binding = None
        stores = {instruction.offset: instruction.argval for instruction in dis.get_instructions(frame.f_code)
                  if instruction.opname in ('STORE_NAME', 'STORE_GLOBAL')}
        frame.f_trace_lines = False
        frame.f_trace_opcodes = True

        def module_trace(current, kind, value):
            nonlocal pending_binding
            if pending_binding is not None:
                binding(current.f_globals, pending_binding)
                pending_binding = None
            if kind == 'opcode':
                pending_binding = stores.get(current.f_lasti)
            return module_trace

        return module_trace

    sys._getframe().f_trace_opcodes = True
    sys.settrace(trace)


def install_from_environment():
    measurement = os.environ.get('ALE_PLAN_MEASUREMENT')
    targets = os.environ.get('ALE_PLAN_TARGETS')
    if (measurement and targets and os.path.basename(sys.argv[0]) != 'agent_shim.py'
            and '_ale_planning_boundary_observer' not in sys.modules):
        sys.modules['_ale_planning_boundary_observer'] = types.ModuleType('_ale_planning_boundary_observer')
        with open(measurement + '.startup', 'a') as handle:
            handle.write(json.dumps({'pid': os.getpid(), 'entry': sys.argv[0]}) + '\n')
        install_boundary_timer(json.loads(targets), measurement)
