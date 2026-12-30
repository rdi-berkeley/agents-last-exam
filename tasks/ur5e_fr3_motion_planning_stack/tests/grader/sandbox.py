"""Unprivileged sandbox for every submission-authored entry point (VM-side evaluator; stdlib only).

The evaluator runs as **root** (main.evaluate escalates with sudo). Anything that runs code the submission
produced -- OUT/setup_env.sh, OUT/bin/*, OUT/bin/bringup_moveit, OUT/bin/moveit_apply_scene, and the API
modules through agent_shim.py -- is launched through :class:`Sandbox` as a dedicated unprivileged user, so it
cannot read the hidden references, the evaluator's own code, work files or report, inspect the evaluator
process, or escalate through sudo/setuid.

Isolation (tool-independent core, verified on the target image):
  * runs as a throwaway service user with NO supplementary groups   (`setpriv --clear-groups`)
  * PR_SET_NO_NEW_PRIVS is set, so setuid binaries (sudo, su, mount) cannot raise privileges
  * a private HOME and TMPDIR per session (owned by the sandbox user, 0700), never the caller's
  * the evaluator's state (the locked reference tree, the grader code, the work dir, the report) lives in
    root-owned 0700 directories the sandbox user cannot enter; the evaluator's /proc entries belong to root
    and are opaque to it, and it cannot ptrace root

Network isolation (required for offline checks): submission entry points that do not need ROS 2 are run in
a private network namespace with only loopback, so they cannot reach host-local services (the cua command
server, the cloud metadata endpoint). Failure to establish the namespace or its loopback interface is an
evaluation error; candidate code must not run without the required isolation. ROS 2 entry points keep host
networking (DDS), and cross-UID DDS is made to
work by forcing the FastDDS UDPv4 transport (see :func:`dds_env`).
"""
import os
import pwd
import secrets
import select
import shutil
import signal
import subprocess
import sys
import time

from common import EvaluationError
from planning_contract import read_plan_measurement

SANDBOX_USER = os.environ.get('ALE_SANDBOX_USER', 'aleval')
_SELF_DIR = os.path.dirname(os.path.abspath(__file__))
_NET_SETUP = """import fcntl, os, socket, struct, sys
if os.readlink('/proc/self/ns/net') == sys.argv[1]:
    raise RuntimeError('Offline execution requires a private network namespace')
if socket.if_nameindex() != [(1, 'lo')]:
    raise RuntimeError('Offline namespace contains unexpected network interfaces')
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
    fcntl.ioctl(control, 0x8914, struct.pack('16sH', b'lo', 0x1 | 0x40))
os.execv(sys.argv[2], sys.argv[2:])
"""


class SandboxError(RuntimeError):
    pass


def _run(cmd, timeout=60, env=None):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    return p.returncode, p.stdout, p.stderr


def ensure_user(name=SANDBOX_USER):
    try:
        return pwd.getpwnam(name)
    except KeyError:
        pass
    rc, _, e = _run(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin', name])
    try:
        return pwd.getpwnam(name)
    except KeyError:
        raise SandboxError(f'cannot create sandbox user {name!r}: useradd rc={rc} {e[-200:]}')


def dds_env(profile_path):
    """Env additions that force FastDDS onto the UDPv4 loopback transport (no shared memory), so a node owned
    by the sandbox user and the evaluator's own probe (root) can talk over DDS. Written once per session."""
    if not os.path.exists(profile_path):
        with open(profile_path, 'w') as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<dds><profiles '
                    'xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">\n'
                    '  <transport_descriptors><transport_descriptor>\n'
                    '    <transport_id>ale_udp_lo</transport_id><type>UDPv4</type>\n'
                    '  </transport_descriptor></transport_descriptors>\n'
                    '  <participant profile_name="ale" is_default_profile="true"><rtps>\n'
                    '    <userTransports><transport_id>ale_udp_lo</transport_id></userTransports>\n'
                    '    <useBuiltinTransports>false</useBuiltinTransports>\n'
                    '  </rtps></participant>\n</profiles></dds>\n')
        os.chmod(profile_path, 0o644)
    return {'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp', 'FASTRTPS_DEFAULT_PROFILES_FILE': profile_path}


class Sandbox:
    """One sandbox session. Owns a throwaway user identity and three trees under /var/tmp:
      * ``secret``  root:root 0700 -- evaluator scratch the submission must never read/write
      * ``venv_dir`` root:root 0755 -- the evaluator venv (the sandbox user only needs to execute it)
      * ``xchg``    <user> 0700   -- files handed to/from a sandboxed command (never anything secret)
    Cleaned up with :meth:`cleanup`.
    """

    def __init__(self, base='/var/tmp', runtime_python=None):
        self.runtime_python = runtime_python
        # Real evaluation always runs as root (main.evaluate escalates), giving full UID isolation. When not root
        # (maintainer mutate/unit tests run locally), degrade to a passthrough: commands run as the current user
        # with no isolation, so the tests still exercise the grading logic.
        self.privileged = (os.geteuid() == 0)
        if self.privileged:
            self.pw = ensure_user()
            self.uid, self.gid = self.pw.pw_uid, self.pw.pw_gid
        else:
            self.uid, self.gid = os.getuid(), os.getgid()
        r = secrets.token_hex(4)
        self.secret = os.path.join(base, f'ale_secret_{r}')
        self.venv_dir = os.path.join(base, f'ale_venv_{r}')
        self.xchg = os.path.join(base, f'ale_xchg_{r}')
        for d, mode, owner in ((self.secret, 0o700, 0), (self.venv_dir, 0o755, 0), (self.xchg, 0o700, self.uid)):
            os.makedirs(d, exist_ok=True)
            os.chmod(d, mode)
            if self.privileged:
                os.chown(d, owner, self.gid if owner else 0)
        self.dds_profile = os.path.join(self.xchg, 'udp_only.xml')
        self._net_ok = None
        # agent_shim.py is a thin trusted launcher that the sandbox user must be able to read/execute; the grader
        # code proper stays sealed. Stage a readable copy outside the sealed tree.
        self.shim = os.path.join(self.venv_dir, 'agent_shim.py')
        shutil.copyfile(os.path.join(_SELF_DIR, 'agent_shim.py'), self.shim)
        os.chmod(self.shim, 0o755)
        self.cli_timer = os.path.join(self.venv_dir, 'cli_timing.py')
        shutil.copyfile(os.path.join(_SELF_DIR, 'cli_timing.py'), self.cli_timer)
        os.chmod(self.cli_timer, 0o644)
        self.cli_startup = os.path.join(self.venv_dir, 'cli_startup')
        os.makedirs(self.cli_startup, mode=0o755)
        for source, target in (('cli_timing.py', '_ale_cli_timing.py'), ('cli_sitecustomize.py', 'sitecustomize.py')):
            destination = os.path.join(self.cli_startup, target)
            shutil.copyfile(os.path.join(_SELF_DIR, source), destination)
            os.chmod(destination, 0o644)
        self.cli_startup_pth = None
        if self.runtime_python:
            returncode, output, error = _run([self.runtime_python, '-I', '-c',
                                             'import sysconfig; print(sysconfig.get_path("purelib"))'])
            if returncode != 0 or not os.path.isdir(output.strip()):
                raise EvaluationError(f'Cannot locate the supplied runtime startup directory: {error[-1000:]}')
            self.cli_startup_pth = os.path.join(output.strip(), f'ale_planning_{r}.pth')
            with open(self.cli_startup_pth, 'x') as handle:
                handle.write(f'import os; os.environ.get("ALE_PLAN_MEASUREMENT") and __import__("runpy").run_path({self.cli_timer!r})["install_from_environment"]()\n')
            os.chmod(self.cli_startup_pth, 0o644)
    # ---- filesystem helpers ------------------------------------------------
    def share_path(self, name):
        """A path under xchg for a file the evaluator hands to a sandboxed command (readable by the user)."""
        return os.path.join(self.xchg, name)

    def put_shared(self, name, data):
        """Write `data` (str/bytes) to a user-readable file under xchg and return its path."""
        p = self.share_path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = 'wb' if isinstance(data, (bytes, bytearray)) else 'w'
        with open(p, mode) as f:
            f.write(data)
        os.chmod(p, 0o644)
        return p

    def user_home(self, tag):
        h = os.path.join(self.xchg, f'home_{tag}')
        for sub in ('', '.ros', 'tmp'):
            d = os.path.join(h, sub)
            os.makedirs(d, exist_ok=True)
            os.chown(d, self.uid, self.gid)
        return h

    # ---- network namespace -------------------------------------------------
    def net_available(self):
        if self._net_ok is None:
            try:
                returncode, _, error = _run(['/usr/bin/unshare', '--net', '/usr/bin/true'], timeout=10)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise EvaluationError(f'Cannot establish required offline network isolation: {error}') from error
            if returncode != 0:
                raise EvaluationError(f'Cannot establish required offline network isolation: exit={returncode}; {error[-1000:]}')
            self._net_ok = True
        if not self._net_ok:
            raise EvaluationError('Required offline network isolation is unavailable')
        return self._net_ok

    # ---- command construction ----------------------------------------------
    def base_env(self, tag, extra=None):
        home = self.user_home(tag)
        env = {'HOME': home, 'TMPDIR': os.path.join(home, 'tmp'), 'USER': SANDBOX_USER, 'LOGNAME': SANDBOX_USER,
               'LANG': 'C.UTF-8', 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/usr/local/sbin',
               'ROS_HOME': os.path.join(home, '.ros')}
        if self.runtime_python:
            runtime_bin = os.path.dirname(os.path.abspath(self.runtime_python))
            env['PATH'] = runtime_bin + os.pathsep + env['PATH']
            env['VIRTUAL_ENV'] = os.path.dirname(runtime_bin)
        if extra:
            env.update(extra)
        return env

    def _wrap(self, argv, tag, isolate_net):
        """Apply UID drop and require a private-loopback namespace for offline commands."""
        drop = ['/usr/bin/setpriv', '--reuid', str(self.uid), '--regid', str(self.gid), '--clear-groups',
                '--no-new-privs', '--'] + list(argv)
        if isolate_net:
            self.net_available()
            return ['/usr/bin/unshare', '--net', '--', sys.executable, '-I', '-S', '-c',
                    _NET_SETUP, os.readlink('/proc/self/ns/net')] + drop
        return drop

    def popen(self, argv, *, tag, env=None, isolate_net=False, **kw):
        """subprocess.Popen of a sandboxed command. `env` is the sandbox env (a clean dict; not merged with
        the caller's). Offline setup must complete before the trusted shim signals readiness."""
        e = self.base_env(tag, env)
        return subprocess.Popen(self._wrap(argv, tag, isolate_net), env=e, start_new_session=True, **kw)

    def run(self, argv, timeout, *, tag, env=None, isolate_net=False, cwd=None, stdin_data=None, timing_path=None):
        """Run a sandboxed command to completion. Returns (returncode|None, stdout, stderr)."""
        e = self.base_env(tag, env)
        ready_read, ready_write = os.pipe()
        command = [self.runtime_python or sys.executable, self.shim, 'command', str(ready_write), *argv]
        if timing_path is not None:
            if os.path.exists(timing_path):
                os.unlink(timing_path)
            command = [self.runtime_python or sys.executable, self.shim, 'timed_command', str(ready_write), timing_path, *argv]
        try:
            p = subprocess.Popen(self._wrap(command, tag, isolate_net), env=e, cwd=cwd,
                                 stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
                                 pass_fds=(ready_write,))
        except BaseException:
            os.close(ready_read)
            raise
        finally:
            os.close(ready_write)
        try:
            readable, _, _ = select.select([ready_read], [], [], 60)
            if not readable or os.read(ready_read, 32) != b'ready\n':
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                output, error = p.communicate(timeout=10)
                raise EvaluationError(f'{tag} trusted command launcher failed: exit={p.returncode}; {error[-1000:]}')
        finally:
            os.close(ready_read)
        try:
            out, err = p.communicate(stdin_data, timeout=timeout)
            if timing_path is not None:
                try:
                    read_plan_measurement(timing_path)
                except EvaluationError as error:
                    raise EvaluationError(f'{tag} trusted timing failed: {error}; exit={p.returncode}; {err[-1000:]}') from error
            return p.returncode, out, err
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                out, err = p.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                out, err = '', ''
            return None, out, (err or '') + f'\n[sandbox] TIMEOUT after {timeout}s'

    def cleanup(self):
        if self.cli_startup_pth is not None:
            os.unlink(self.cli_startup_pth)
            self.cli_startup_pth = None
        for d in (self.secret, self.venv_dir, self.xchg):
            shutil.rmtree(d, ignore_errors=True)


def lock_root_only(path):
    """Make `path` (a file or tree) readable/writable by root only. Used to seal the staged reference tree
    and the grader code once the evaluator (root) owns them, so no unprivileged identity can read them."""
    rc, _, e = _run(['chown', '-R', '0:0', path])
    rc2, _, e2 = _run(['chmod', '-R', 'go-rwx', path])
    if rc != 0 or rc2 != 0:
        raise SandboxError(f'cannot lock {path}: {(e + e2)[-200:]}')
