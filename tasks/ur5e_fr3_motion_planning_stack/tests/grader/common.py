"""Shared helpers for the VM-side evaluator (standard library only; imported by every grader process).

Scoring (v4): every check has a stage (1-4), a weight inside its stage and a pass value p in [0, 1]. A check
contributes w * (p - NEG_MARK * (1 - p)): a correct answer earns its weight, a wrong or missing one COSTS it. A stage
score is the clamped weighted sum, sum_i w_i (p_i - NEG_MARK (1 - p_i)) / sum_i w_i, in [0, 1]; the task score is
0.05 * S1 + 0.60 * S2 + 0.15 * S3 + 0.20 * S4 minus the wall-clock penalty: TIME_PENALTY_PER_MIN for every minute the
agent used beyond TIME_BUDGET_S (start() epoch to the last commit of OUT, capped by the evaluation time), clamped to
[0, 1]. A check that could not run because a deliverable is missing or broken is recorded with pass 0 and the reason
(that is the submission's fault). Evaluator defects (missing hidden data, a crash inside the evaluator itself) are
reported as `infra_errors` and make main.py raise.
"""
import json
import math
import os
import pwd
import select
import signal
import stat
import subprocess
import time
import xml.etree.ElementTree as ET

STAGE_WEIGHTS = {1: 0.05, 2: 0.60, 3: 0.15, 4: 0.20}
NEG_MARK = 1.0                      # a wrong answer costs as much as a right one earns
TIME_BUDGET_S = 2 * 3600            # wall clock the agent may use without penalty
TIME_PENALTY_PER_MIN = 0.02         # 2 points (of 100) per minute beyond the budget

# The agent's own identity, deprivileged of new privileges (no sudo/setuid). Used for the Stage 1 submission entry
# points that must see the real interactive-shell scenario (~/.bashrc sourcing the pre-existing workspace fork).
UNPRIV_USER = os.environ.get('ALE_UNPRIV_USER', 'user')
# A distinct throwaway identity for submission code that needs nothing from the agent's home (git over the submission
# repo, whose config is untrusted).
SANDBOX_USER = os.environ.get('ALE_SANDBOX_USER', 'aleval')


class EvaluationError(RuntimeError):
    pass


class CandidateFailure(RuntimeError):
    pass


def candidate_file(path):
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return False


def execution_follows(code, success_code, positions, target):
    if len(positions) != len(target) or not target or any(
            value is None or not math.isfinite(value) for value in (*positions, *target)):
        return False, float('inf')
    error = max(abs(position - goal) for position, goal in zip(positions, target))
    return code == success_code and error <= 1e-3, error


def criterion_score(value):
    try:
        score = float(value)
    except (TypeError, ValueError) as error:
        raise EvaluationError(f'Invalid criterion score: {value!r}') from error
    if not math.isfinite(score) or not 0 <= score <= 1:
        raise EvaluationError(f'Invalid criterion score: {value!r}')
    return score


def raise_evaluation_error(error):
    if isinstance(error, CandidateFailure):
        return
    if isinstance(error, EvaluationError):
        raise error
    raise EvaluationError(f'Internal evaluator failure: {type(error).__name__}: {error}') from error


def candidate_json(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, json.JSONDecodeError, UnicodeError) as error:
        raise CandidateFailure(f'Cannot parse candidate JSON {path}: {error}') from error
    except OSError as error:
        raise EvaluationError(f'Cannot read candidate JSON {path}: {error}') from error


def required_json(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except (OSError, ValueError) as error:
        raise EvaluationError(f'Cannot read required evaluator JSON {path}: {error}') from error


def probe_result(path, returncode, stderr, required, state_count=None):
    if returncode != 0:
        raise EvaluationError(f'Evaluator probe exited {returncode}: {stderr[-1500:]}')
    result = required_json(path)
    if not isinstance(result, dict) or result.get('infra_errors'):
        raise EvaluationError(f'Invalid evaluator probe result: {result!r}')
    if 'error' in result and not result.get('candidate_failure'):
        raise EvaluationError(f'Evaluator probe failed: {result["error"]}')
    checks = result.get('checks', [])
    names = [item['id'] for item in checks]
    if len(names) != len(set(names)):
        raise EvaluationError('Evaluator probe returned duplicate checks')
    for item in checks:
        criterion_score(item['pass'])
    if not result.get('candidate_failure') and not set(required) <= set(names):
        raise EvaluationError(f'Evaluator probe omitted checks: {set(required) - set(names)}')
    if state_count is not None and not result.get('candidate_failure'):
        states = result.get('info', {}).get('state_valid')
        if not isinstance(states, list) or len(states) != state_count or any(
                value is not None and type(value) is not bool for value in states):
            raise EvaluationError('Evaluator probe omitted or malformed state validity results')
    return result


def deprivilege(argv, user):
    """Wrap argv with setpriv so it runs as `user` with NO supplementary groups and PR_SET_NO_NEW_PRIVS (setuid
    binaries such as sudo cannot raise privileges). Only when the evaluator is root; otherwise argv is returned
    unchanged (non-root local testing)."""
    if os.geteuid() != 0 or not user:
        return list(argv)
    try:
        pw = pwd.getpwnam(user)
    except KeyError as error:
        raise EvaluationError(f'Required evaluation identity is unavailable: {user}') from error
    return ['setpriv', '--reuid', str(pw.pw_uid), '--regid', str(pw.pw_gid), '--clear-groups', '--no-new-privs',
            '--'] + list(argv)


class Checks:
    def __init__(self):
        self.items = []
        self.infra_errors = []
        self.elapsed_s = None           # agent wall clock (set by run_eval when known)

    def set_elapsed(self, seconds):
        self.elapsed_s = None if seconds is None else max(0.0, float(seconds))

    def time_penalty(self):
        if self.elapsed_s is None:
            return 0.0
        over_min = max(0.0, self.elapsed_s - TIME_BUDGET_S) / 60.0
        return TIME_PENALTY_PER_MIN * over_min

    def add(self, cid, stage, weight, value, detail='', success=None):
        v = criterion_score(value)
        self.items.append({'id': cid, 'stage': int(stage), 'weight': float(weight), 'pass': v, 'detail': str(detail)[:2000]})
        if success is not None:
            self.items[-1]['success'] = bool(success)
        return v

    def fail_all(self, specs, reason):
        """specs: [(cid, stage, weight)] -> all recorded as failed with the same reason."""
        for cid, stage, weight in specs:
            self.add(cid, stage, weight, 0.0, reason)

    def extend(self, items):
        for it in items:
            self.add(it['id'], it['stage'], it['weight'], it['pass'], it.get('detail', ''), it.get('success'))

    def infra(self, msg):
        self.infra_errors.append(str(msg)[:4000])

    def stage_scores(self):
        """Negative marking: sum_i w_i (p_i - NEG_MARK (1 - p_i)) / sum_i w_i, clamped to [0, 1]."""
        out = {}
        for s in STAGE_WEIGHTS:
            its = [c for c in self.items if c['stage'] == s]
            w = sum(c['weight'] for c in its)
            raw = (sum(c['weight'] * (c['pass'] - NEG_MARK * (1.0 - c['pass'])) for c in its) / w) if w > 0 else 0.0
            out[s] = min(1.0, max(0.0, raw))
        return out

    def stage_scores_plain(self):
        """Weighted pass fractions without negative marking (reported for diagnosis only)."""
        out = {}
        for s in STAGE_WEIGHTS:
            its = [c for c in self.items if c['stage'] == s]
            w = sum(c['weight'] for c in its)
            out[s] = (sum(c['weight'] * c['pass'] for c in its) / w) if w > 0 else 0.0
        return out

    def score(self):
        ss = self.stage_scores()
        raw = sum(STAGE_WEIGHTS[s] * ss[s] for s in STAGE_WEIGHTS)
        return min(1.0, max(0.0, raw - self.time_penalty()))

    def to_json(self):
        ss = self.stage_scores()
        return {'score': self.score(), 'stage_scores': {str(k): v for k, v in ss.items()},
                'stage_scores_plain': {str(k): v for k, v in self.stage_scores_plain().items()},
                'stage_weights': {str(k): v for k, v in STAGE_WEIGHTS.items()},
                'negative_marking': NEG_MARK,
                'time': {'elapsed_s': self.elapsed_s, 'budget_s': TIME_BUDGET_S, 'penalty_per_min': TIME_PENALTY_PER_MIN,
                         'penalty': self.time_penalty()},
                'checks': self.items, 'infra_errors': self.infra_errors}


def _default_signals():
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(s, signal.SIG_DFL)


def popen_candidate(argv, user, **kwargs):
    ready_read, ready_write = os.pipe()
    wrapper = ['/bin/bash', '-c', 'printf "ready\\n" >&"$1"; shift; exec "$@"', 'ale-ready', str(ready_write), *argv]
    try:
        process = subprocess.Popen(deprivilege(wrapper, user), pass_fds=(ready_write,), **kwargs)
    except BaseException:
        os.close(ready_read)
        raise
    finally:
        os.close(ready_write)
    try:
        readable, _, _ = select.select([ready_read], [], [], 60)
        if not readable or os.read(ready_read, 32) != b'ready\n':
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(10)
            raise EvaluationError(f'Trusted privilege/shell launcher failed before candidate execution: exit={process.returncode}')
    finally:
        os.close(ready_read)
    return process


def run(cmd, timeout, env=None, cwd=None, stdin_data=None, user=None):
    """Run cmd (list or shell string) in its own process group; kill the whole group on timeout.
    Returns (returncode or None on timeout, stdout, stderr)."""
    shell = isinstance(cmd, str)
    options = dict(env=env, cwd=cwd, stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True,
                   preexec_fn=_default_signals)
    p = popen_candidate(cmd, user, **options) if user else subprocess.Popen(
        cmd, shell=shell, executable='/bin/bash' if shell else None, **options)
    try:
        out, err = p.communicate(stdin_data, timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        kill_group(p.pid)
        try:
            out, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = '', ''
        return None, out, (err or '') + f'\n[evaluator] TIMEOUT after {timeout}s'


def group_running(group):
    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        try:
            if os.getpgid(int(entry)) != group:
                continue
            with open(f'/proc/{entry}/stat') as handle:
                state = handle.read().rsplit(')', 1)[1].split()[0]
            if state not in ('Z', 'X'):
                return True
        except (FileNotFoundError, ProcessLookupError):
            continue
    return False


def kill_group(pid, sig_first=signal.SIGINT, grace=20):
    """Signal the process group, wait up to `grace` s for it to disappear (reaping the leader), then SIGKILL.
    Returns True if the group stopped by itself."""
    try:
        os.killpg(pid, sig_first)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + grace
    while True:
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True
        if not group_running(pid):
            return True
        if time.monotonic() >= deadline:
            break
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return False


_CLEAN_ENV = None


def ros_env(domain_id=None):
    """Environment with ONLY /opt/ros/humble sourced (evaluator-side ROS tools never use the submission's overlay)."""
    global _CLEAN_ENV
    if _CLEAN_ENV is None:
        base = {'HOME': os.environ.get('HOME', '/home/user'), 'PATH': '/usr/bin:/bin:/usr/local/bin',
                'LANG': 'C.UTF-8', 'USER': os.environ.get('USER', 'user')}
        rc, out, err = run(['bash', '--noprofile', '--norc', '-c', 'source /opt/ros/humble/setup.bash >/dev/null && env -0'],
                           60, env=base)
        if rc != 0:
            raise RuntimeError(f'cannot source /opt/ros/humble/setup.bash: {err[-500:]}')
        _CLEAN_ENV = dict(kv.split('=', 1) for kv in out.split('\0') if '=' in kv)
    env = dict(_CLEAN_ENV)
    if domain_id is not None:
        env['ROS_DOMAIN_ID'] = str(domain_id)
    return env


def load_json(path):
    with open(path) as f:
        return json.load(f)


def _git_argv(out_dir, args):
    # Neutralise repo/global/system git config that could execute code (hooks, fsmonitor, aliases, pager) when the
    # evaluator runs git over the submission's own repository.
    return (['git', '-C', out_dir, '-c', 'safe.directory=*', '-c', 'core.hooksPath=/dev/null',
             '-c', 'core.fsmonitor=', '-c', 'core.pager=cat', '-c', 'protocol.ext.allow=never', *args])


def _git_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update({'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null', 'GIT_TERMINAL_PROMPT': '0',
                'GIT_ALLOW_PROTOCOL': 'file'})
    return env


def git(out_dir, *args, timeout=60):
    # run as the throwaway sandbox user (when root) so untrusted repo config cannot act with evaluator privileges
    rc, o, e = run(_git_argv(out_dir, args), timeout, env=_git_env(), user=SANDBOX_USER)
    if rc is None or rc not in (0, 1, 128) or any(message in e.lower() for message in (
            'input/output error', 'cannot allocate memory', 'resource temporarily unavailable', 'permission denied')):
        raise EvaluationError(f'Git inspection failed (exit {rc}): {e[-1500:]}')
    return (o.strip() if rc == 0 else None), e


def committed_before(out_dir, first_path, later_glob):
    """Validate the frozen configuration's ancestry in the delivered Git artifact."""
    result_paths = [later_glob] if isinstance(later_glob, str) else list(later_glob)
    if not result_paths:
        return False, 'No final result paths identify the frozen configuration'
    changes, error = git(out_dir, 'log', '--full-history', '--format=%H', '--', first_path)
    if not changes:
        return False, f'{first_path} is not committed ({error.strip()[:200]})'
    additions, error = git(out_dir, 'log', '--full-history', '--diff-filter=A', '--format=%H', '--', *result_paths)
    if not additions:
        return False, f'no committed files match {later_glob}'
    graph, error = git(out_dir, 'rev-list', '--parents', '--topo-order', 'HEAD')
    if not graph:
        return False, f'Unreadable delivered Git graph: {error[:200]}'
    config_bits = {commit: 1 << index for index, commit in enumerate(changes.splitlines())}
    required = (1 << len(config_bits)) - 1
    result_commits = set(additions.splitlines())
    ancestors = {}
    for line in reversed(graph.splitlines()):
        commit, *parents = line.split()
        inherited = 0
        for parent in parents:
            inherited |= ancestors.get(parent, 0)
        if commit in result_commits and (commit in config_bits or inherited != required):
            return False, f'{first_path} changed in, after or outside the strict ancestry of results {commit[:10]}'
        ancestors[commit] = inherited | config_bits.get(commit, 0)
    dirty, error = git(out_dir, 'status', '--porcelain', '--', first_path, *result_paths)
    if dirty is None or dirty:
        return False, f'configuration/results have uncommitted or unreadable changes: {dirty or error[:200]}'
    return True, f'Every version of {first_path} strictly precedes committed results; final bytes are committed'
