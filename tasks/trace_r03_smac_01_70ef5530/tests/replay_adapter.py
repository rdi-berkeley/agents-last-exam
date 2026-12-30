import argparse
import json
import os
from pathlib import Path
import pwd
import sys
import time


class CandidateFailure(RuntimeError):
    pass


def worker_command(cli, public, work, view):
    account = pwd.getpwnam('trace-policy')
    work.parent.chmod(0o711)
    for directory, folders, files in os.walk(work):
        os.chown(directory, account.pw_uid, account.pw_gid)
        for name in folders + files:
            os.chown(Path(directory) / name, account.pw_uid, account.pw_gid,
                     follow_symlinks=False)
    for name in ('tmp', 'shm'):
        path = work.parent / name
        os.chown(path, account.pw_uid, account.pw_gid)
        path.chmod(0o700)
    return [str(cli), '--reuid=trace-policy', '--regid=trace-policy', '--clear-groups',
            '--no-new-privs', '--bounding-set=-all', '--inh-caps=-all',
            '/usr/bin/env', f'HOME={work}', f'TMPDIR={work.parent / "tmp"}',
            f'TRACE_INPUT_DIR={public}', 'USER=trace-policy',
            '/usr/bin/python3', str(public / 'runtime/policy_worker.py'),
            str(work / 'submission/policy.py')]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--submission', type=Path, required=True)
    parser.add_argument('--case', required=True)
    parser.add_argument('--out', type=Path, required=True)
    options = parser.parse_args()
    bundle = options.bundle.resolve()
    sys.path[:0] = [str(bundle / 'runner'), str(bundle / 'input/runtime')]
    import isolated_policy
    import replay

    isolated_policy.sandbox_command = worker_command
    original_receive = isolated_policy.IsolatedPolicy.receive
    original_file = isolated_policy.regular_candidate_file
    original_relative = isolated_policy.candidate_relative
    original_commit = isolated_policy.IsolatedPolicy.commit_routes
    original_getattr = isolated_policy.IsolatedPolicy.__getattr__
    original_callback = isolated_policy.IsolatedPolicy.callback

    def candidate_file(root, name):
        try:
            return original_file(root, name)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError) as error:
            raise CandidateFailure(f'Invalid submitted file {name}: {error}') from error

    def candidate_relative(name):
        try:
            return original_relative(name)
        except (TypeError, ValueError) as error:
            raise CandidateFailure(f'Invalid relative route path: {name}') from error

    def commit_routes(self, reply, stage, method):
        try:
            return original_commit(self, reply, stage, method)
        except FileExistsError as error:
            raise CandidateFailure('Route path collides with an existing native record') from error

    def policy_method(self, method):
        if method in isolated_policy.POLICY_METHODS and method not in self.methods:
            def missing(*args):
                raise CandidateFailure(f'Missing policy callback: {method}')
            return missing
        return original_getattr(self, method)

    def callback(self, method, *args):
        try:
            result = original_callback(self, method, *args)
        except CandidateFailure as error:
            error.callback = method
            raise
        if method != 'controller':
            if not isinstance(result, dict):
                raise CandidateFailure(f'{method} must return an object')
            for field in ('rigs', 'dispatch', 'routes', 'current_routes', 'calibration',
                          'scanner_calibration', 'alignment_plan'):
                if field in result and not isinstance(result[field], dict):
                    raise CandidateFailure(f'{method}.{field} must be an object')
            if 'rigs' in result and not all(isinstance(value, dict)
                                           for value in result['rigs'].values()):
                raise CandidateFailure(f'{method}.rigs entries must be objects')
        return result

    def receive(self, until):
        try:
            result = original_receive(self, until)
        except TimeoutError as error:
            raise CandidateFailure('Policy exceeded its callback deadline') from error
        except json.JSONDecodeError as error:
            raise CandidateFailure('Policy returned invalid JSON') from error
        except RuntimeError as error:
            if str(error) != 'Policy process closed its output':
                raise
            raise CandidateFailure('Submitted policy process terminated') from error
        if not isinstance(result, dict):
            raise CandidateFailure('Policy response must be an object')
        if result.get('kind') == 'error':
            raise CandidateFailure(result['error'])
        return result

    isolated_policy.IsolatedPolicy.receive = receive
    isolated_policy.IsolatedPolicy.__getattr__ = policy_method
    isolated_policy.IsolatedPolicy.callback = callback
    isolated_policy.IsolatedPolicy.commit_routes = commit_routes
    isolated_policy.candidate_relative = candidate_relative
    isolated_policy.regular_candidate_file = candidate_file
    replay.regular_candidate_file = candidate_file
    options.reference = False
    options.verify_permissions = False
    options.codex = Path('/usr/bin/setpriv')
    started = time.monotonic()
    try:
        try:
            replay.formal_replay(options)
        except RuntimeError as error:
            if str(error) not in ('Planner refused CONFIGURE', 'Planner refused ACTIVATE'):
                raise
            raise CandidateFailure(f'Submitted planner configuration rejected: {error}') from error
    except CandidateFailure as error:
        options.out.mkdir(parents=True, exist_ok=True)
        causes=[]
        cause=error
        while cause is not None and len(causes)<4:
            causes.append({'kind':type(cause).__name__,'message':str(cause)[:4000]})
            cause=cause.__cause__
        (options.out / 'candidate_failure.json').write_text(json.dumps({
            'kind': type(error).__name__, 'message': str(error)[:4000],
            'callback': getattr(error, 'callback', None), 'causes': causes,
            'elapsed_wall_s': time.monotonic() - started,
        }, indent=2) + '\n')
    else:
        path = options.out / 'policy_isolation.json'
        record = json.loads(path.read_text())
        record['solver_permission_profile'] = 'dedicated_unprivileged_uid'
        record['solver_pid_namespace'] = 'managed_container'
        record['solver_network'] = 'managed_container_external_block'
        record['worker_launcher'] = record.pop('coding_cli')
        path.write_text(json.dumps(record, indent=2) + '\n')


if __name__ == '__main__':
    main()
