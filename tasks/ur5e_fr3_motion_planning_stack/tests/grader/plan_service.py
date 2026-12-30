"""Evaluator side of the planner collision service (runs in the evaluator venv, as root).

The analytic obstacle set (`checker`) and the expected optimal costs never leave the evaluator. For each
problem the evaluator hands the sandboxed submission only the plan `request` (planner, joints, bounds, start,
goal, settings, budget) and answers is_state_valid / is_edge_valid queries over a private socket, using the
real BallChecker. The submission's planner_api.plan runs in agent_shim.py as an unprivileged user.
"""
import json
import os
import signal
import socket
import time

from common import CandidateFailure, EvaluationError
from benchmark_checks import path_values
from cspace import from_spec

HERE = os.path.dirname(os.path.abspath(__file__))


class _Link:
    def __init__(self, sock):
        self.sock = sock
        self.f = sock.makefile('rwb', buffering=0)

    def send(self, obj):
        self.sock.sendall((json.dumps(obj) + '\n').encode())

    def recv(self):
        line = self.f.readline()
        if not line:
            raise EOFError('shim closed the connection')
        return json.loads(line)


class PlannerService:
    """Run planner calls after trusted readiness, preserving failure attribution."""

    def __init__(self, sandbox, venv_py, api_dir, log_path):
        self.sb = sandbox
        self.venv_py = venv_py
        self.api_dir = api_dir
        self.log = open(log_path, 'ab')
        self.proc = None
        self.link = None
        try:
            self._spawn()
        except BaseException:
            self._kill()
            self.log.close()
            raise

    def _spawn(self):
        self._kill()
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        os.set_inheritable(child.fileno(), True)
        argv = [self.venv_py, self.sb.shim, 'planner', self.api_dir, str(child.fileno())]
        try:
            self.proc = self.sb.popen(argv, tag='planner', isolate_net=True, stdin=None, stdout=self.log,
                                      stderr=self.log, pass_fds=(child.fileno(),))
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()
        self.link = _Link(parent)
        parent.settimeout(60)
        try:
            if self.link.recv() != {'op': 'ready'}:
                raise EvaluationError('Planner shim failed its startup handshake')
        except (OSError, EOFError, ValueError) as error:
            raise EvaluationError(f'Planner shim startup failed: {error}; exit={self.proc.poll()}') from error

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self.link:
            self.link.f.close()
            self.link.sock.close()
            self.link = None
        if self.proc:
            self.proc.wait(10)

    def run_problem(self, prob):
        """Return a record like the old batch results: {'id', 'result'|'error', 'wall_s', 'checker_state_queries'}."""
        if self.link is None:
            self._spawn()
        ck = from_spec(prob['checker'])
        wall = float(prob.get('wall_timeout_s', 120))
        rec = {'id': prob['id']}
        t0 = time.monotonic()
        deadline = t0 + wall + 10
        try:
            self.link.send({'op': 'plan', 'request': prob['request'], 'wall_timeout_s': wall})
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('wall-clock timeout')
                self.link.sock.settimeout(remaining)
                msg = self.link.recv()
                if not isinstance(msg, dict):
                    raise EvaluationError('Planner shim message is not an object')
                op = msg.get('op')
                if op in ('ck_state', 'ck_edge'):
                    keys = ('q',) if op == 'ck_state' else ('a', 'b')
                    if any(key not in msg for key in keys):
                        raise EvaluationError('Incomplete planner checker message')
                    try:
                        for key in keys:
                            path_values([msg[key], msg[key]], len(prob['request']['start']))
                    except CandidateFailure as error:
                        self.link.send({'sq': ck.state_queries, 'error': str(error)})
                        continue
                    ok = ck.is_state_valid(msg['q']) if op == 'ck_state' else ck.is_edge_valid(msg['a'], msg['b'])
                    self.link.send({'sq': ck.state_queries, 'ok': bool(ok)})
                elif op == 'result':
                    if 'result' not in msg or 'planning_time_s' not in msg:
                        raise EvaluationError('Incomplete planner result message')
                    rec['result'] = msg['result']
                    rec['planning_time_s'] = msg['planning_time_s']
                    break
                elif op == 'error':
                    if msg.get('error_kind') not in ('candidate', 'budget') or not isinstance(msg.get('error'), str):
                        raise EvaluationError(f'Unattributed planner error: {msg}')
                    rec['error'] = msg['error']
                    rec['error_kind'] = msg['error_kind']
                    break
                else:
                    raise EvaluationError(f'Unknown planner shim operation: {op!r}')
        except TimeoutError as error:
            rec.update(error=f'Candidate planner did not complete within {wall + 10}s: {error}', error_kind='budget')
            self._kill()
        except (EOFError, BrokenPipeError, ConnectionResetError) as error:
            rec.update(error=f'Candidate planner terminated without a result: {error}', error_kind='candidate')
            self._kill()
        except (OSError, ValueError) as error:
            raise EvaluationError(f'Planner transport/protocol failed for {prob["id"]}: {error}') from error
        rec['wall_s'] = time.monotonic() - t0
        rec['checker_state_queries'] = ck.state_queries
        return rec

    def close(self):
        try:
            self._kill()
        finally:
            self.log.close()
