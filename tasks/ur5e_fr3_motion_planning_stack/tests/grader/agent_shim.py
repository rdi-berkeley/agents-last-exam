#!/usr/bin/env python3
"""Runs submission code in its OWN process (evaluator venv python), launched by the evaluator through the
sandbox so it runs as an unprivileged user with no access to the hidden references or the evaluator state.

  agent_shim.py controller <OUT/api>          line protocol on stdin/stdout (JSON per line):
      {"cmd": "init", "mjcf": ..., "config": ...}        -> {"ok": true, "control_period": dt}
      {"cmd": "reset"}                                  -> {"ok": true}
      {"cmd": "compute", "t", "qpos", "qvel", "q_ref", "dq_ref", "ddq_ref"} -> {"ctrl": [...], "mutated": bool}

  agent_shim.py planner <OUT/api> <fd>         request/response service on the inherited socket <fd>:
      parent -> {"op":"plan","request":{...}}   child runs planner_api.plan(request, proxy) and, WHILE it runs,
      child  -> {"op":"ck_state","q":[...]}      asks the parent to validate states/edges; the analytic obstacle
      child  -> {"op":"ck_edge","a":[...],"b":[...]}   set (the "checker") never enters this process, so hidden
      parent -> {"sq":<int>, "ok":<bool>}         checker specifications and expected costs stay in the evaluator.
      child  -> {"op":"result","result":{...}}   (or {"op":"error","error":"..."}) per problem
      parent -> {"op":"quit"}

The evaluator process never imports submission code. The submission's own stdout is redirected to stderr so its
prints cannot corrupt either protocol; the authoritative simulation state and the obstacle set stay in the parent.
"""
import errno
import json
import os
import signal
import socket
import subprocess
import sys
import time
import traceback


def _protocol_stdout():
    fd = os.dup(1)
    os.dup2(2, 1)                     # anything the submission prints goes to stderr
    sys.stdout = sys.stderr
    return os.fdopen(fd, 'w', buffering=1)


class Timeout(Exception):
    pass


class ShimTransportError(Exception):
    pass


def _alarm(sig, frm):
    raise Timeout()


def _import(api_dir, name):
    api_dir = os.path.abspath(api_dir)
    for p in (api_dir, os.path.dirname(api_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(api_dir, f'{name}.py'))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _tolist(x):
    import numpy as np
    return np.asarray(x, dtype=float).tolist()


# ============================================================================ controller
def controller(api_dir):
    import numpy as np
    proto = _protocol_stdout()
    signal.signal(signal.SIGALRM, _alarm)
    mod, ctrl = None, None

    def reply(obj):
        proto.write(json.dumps(obj) + '\n')

    reply({'ready': True})
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            cmd = msg.get('cmd')
            if cmd == 'init':
                signal.alarm(120)
                mod = mod or _import(api_dir, 'controller_api')
                ctrl = mod.make_controller(msg['mjcf'], msg['config'])
                signal.alarm(0)
                reply({'ok': True, 'control_period': float(ctrl.control_period)})
            elif cmd == 'reset':
                signal.alarm(30)
                ctrl.reset()
                signal.alarm(0)
                reply({'ok': True})
            elif cmd == 'compute':
                args = [np.array(msg[k], dtype=float) for k in ('qpos', 'qvel', 'q_ref', 'dq_ref', 'ddq_ref')]
                copies = [a.copy() for a in args]
                signal.alarm(10)
                u = ctrl.compute(float(msg['t']), *args)
                signal.alarm(0)
                mutated = any(not np.array_equal(a, c) for a, c in zip(args, copies))
                reply({'ctrl': _tolist(u), 'mutated': bool(mutated)})
            elif cmd == 'quit':
                break
            else:
                reply({'error': f'unknown command {cmd!r}'})
        except Timeout:
            signal.alarm(0)
            reply({'error': 'timeout in submission code', 'error_kind': 'budget'})
        except BaseException:  # noqa: BLE001 - report every submission failure to the evaluator
            signal.alarm(0)
            reply({'error': traceback.format_exc()[-3000:], 'error_kind': 'candidate'})


# ============================================================================ planner (service client)
class _Line:
    """Newline-delimited JSON over a socket."""

    def __init__(self, sock):
        self.sock = sock
        self.f = sock.makefile('rwb', buffering=0)

    def send(self, obj):
        try:
            self.sock.sendall((json.dumps(obj) + '\n').encode())
        except OSError as error:
            raise ShimTransportError(str(error)) from error

    def recv(self):
        try:
            line = self.f.readline()
            if not line:
                raise ShimTransportError('parent closed the connection')
            return json.loads(line)
        except (OSError, ValueError) as error:
            raise ShimTransportError(str(error)) from error


class ProxyChecker:
    """The `checker` handed to the submission's plan(): every query is answered by the parent, which owns the
    obstacle set. Matches the task contract: is_state_valid, is_edge_valid, and an integer `state_queries`."""

    def __init__(self, link):
        self.link = link
        self.state_queries = 0

    def _ask(self, msg):
        self.link.send(msg)
        r = self.link.recv()
        if not isinstance(r, dict) or 'sq' not in r or ('error' not in r and type(r.get('ok')) is not bool):
            raise ShimTransportError('Malformed evaluator checker response')
        if 'error' in r:
            raise ValueError(r['error'])
        self.state_queries = int(r.get('sq', self.state_queries))
        return bool(r['ok'])

    def is_state_valid(self, q):
        return self._ask({'op': 'ck_state', 'q': _tolist(q)})

    def is_edge_valid(self, q_start, q_end):
        return self._ask({'op': 'ck_edge', 'a': _tolist(q_start), 'b': _tolist(q_end)})


def planner(api_dir, fd):
    sys.stdout = sys.stderr
    signal.signal(signal.SIGALRM, _alarm)
    link = _Line(socket.socket(fileno=int(fd)))
    _tolist([])
    mod = None
    link.send({'op': 'ready'})
    while True:
        try:
            msg = link.recv()
        except ShimTransportError:
            raise
        op = msg.get('op')
        if op == 'quit':
            break
        if op != 'plan':
            link.send({'op': 'error', 'error': f'unknown op {op!r}'})
            continue
        req = msg['request']
        try:
            signal.alarm(int(msg.get('wall_timeout_s', 120)) + 5)
            mod = mod or _import(api_dir, 'planner_api')
            request, checker = json.loads(json.dumps(req)), ProxyChecker(link)
            signal.setitimer(signal.ITIMER_REAL, float(req['budget']['max_time_s']) + 5)
            started = time.perf_counter()
            res = mod.plan(request, checker)
            elapsed = time.perf_counter() - started
            signal.alarm(0)
            res = json.loads(json.dumps(res, default=lambda o: o.tolist() if hasattr(o, 'tolist') else str(o)))
            link.send({'op': 'result', 'result': res, 'planning_time_s': elapsed})
        except Timeout:
            signal.alarm(0)
            link.send({'op': 'error', 'error': 'wall-clock timeout', 'error_kind': 'budget'})
        except ShimTransportError:
            raise
        except BaseException:  # noqa: BLE001
            signal.alarm(0)
            link.send({'op': 'error', 'error': traceback.format_exc()[-3000:], 'error_kind': 'candidate'})


if __name__ == '__main__':
    if sys.argv[1] in ('command', 'timed_command'):
        descriptor = int(sys.argv[2])
        os.write(descriptor, b'ready\n')
        os.close(descriptor)
        if sys.argv[1] == 'timed_command':
            started = time.perf_counter()
            try:
                returncode = subprocess.run(sys.argv[4:]).returncode
            except OSError as error:
                if error.errno not in (errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.ENOEXEC):
                    raise
                print(str(error), file=sys.stderr)
                returncode = 127 if error.errno in (errno.ENOENT, errno.ENOTDIR) else 126
            with open(sys.argv[3], 'w') as measurement:
                json.dump({'elapsed_s': time.perf_counter() - started, 'state_queries': 0}, measurement)
            sys.exit(returncode)
        os.execvpe(sys.argv[3], sys.argv[3:], os.environ)
    elif sys.argv[1] == 'controller':
        controller(sys.argv[2])
    elif sys.argv[1] == 'planner':
        planner(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == 'planner_targets':
        import runpy
        shared_targets = runpy.run_path(os.path.join(os.path.dirname(__file__), 'cli_timing.py'))['shared_targets']
        protocol = _protocol_stdout()
        try:
            module = _import(sys.argv[2], 'planner_api')
            targets = shared_targets(module.plan)
        except BaseException:
            protocol.write(json.dumps({'candidate_error': traceback.format_exc()[-3000:]}))
        else:
            protocol.write(json.dumps({'targets': targets}))
    else:
        sys.exit(f'unknown mode {sys.argv[1]}')
