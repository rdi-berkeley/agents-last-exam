"""Unprivileged sandbox for submission-authored code (VM-side evaluator; stdlib only).

The evaluator runs as root (main.evaluate escalates with sudo). The only submission-authored code it executes is the
colcon build of the two submitted fleet packages (mbot, mbot_follower) and their `ros2 launch mbot fleet.launch.py`
during the held-out missions. Both run as a dedicated throwaway user through :class:`Sandbox`:
  * no supplementary groups (`setpriv --clear-groups`) and PR_SET_NO_NEW_PRIVS, so sudo/setuid cannot escalate;
  * a private HOME/TMPDIR/ROS_HOME per session;
  * the hidden missions, the evaluator's OWN SEALED copy of the site (reference/site/, used only to build the
    hidden bags and ground truth), the grader code and the trusted trial outputs live in root-owned 0700
    directories the sandbox user cannot enter. This is separate from the ordinary, world-readable map.yaml/map.pgm
    pair heldout.py copies into the sandbox user's own directory and passes to the launch as `map:=`: that copy IS
    readable, exactly like any ROS 2 map server's map, because nav2_map_server/AMCL need to read it. The fleet
    stack learns each phase of a held-out mission only over DDS, when the trusted fleet manager (root) publishes
    it; the ground truth never leaves the root process.
The colcon build additionally runs in a private network namespace when `unshare --net` is available. The launch
keeps host networking because DDS runs over loopback UDP (FastDDS UDPv4 profile, no shared memory, so root and the
sandbox user can talk).
"""
import os
import pwd
import secrets
import shutil
import signal
import subprocess

SANDBOX_USER = os.environ.get('ALE_SANDBOX_USER', 'alefleet')
_LO_UP = ("import socket,struct,fcntl;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);"
          "fcntl.ioctl(s,0x8914,struct.pack('16sH',b'lo',0x1|0x40))")


class SandboxError(RuntimeError):
    pass


def _run(cmd, timeout=60):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def ensure_user(name=SANDBOX_USER):
    try:
        return pwd.getpwnam(name)
    except KeyError:
        pass
    rc, _, e = _run(['useradd', '--system', '--create-home', '--home-dir', f'/var/lib/{name}',
                     '--shell', '/usr/sbin/nologin', name])
    try:
        return pwd.getpwnam(name)
    except KeyError:
        raise SandboxError(f'cannot create sandbox user {name!r}: useradd rc={rc} {e[-200:]}')


def lock_root_only(path):
    """Make `path` (file or tree) readable/writable by root only."""
    rc, _, e = _run(['chown', '-R', '0:0', str(path)], timeout=600)
    rc2, _, e2 = _run(['chmod', '-R', 'go-rwx', str(path)], timeout=600)
    if rc != 0 or rc2 != 0:
        raise SandboxError(f'cannot lock {path}: {(e + e2)[-300:]}')


class Sandbox:
    """Owns a throwaway identity and a user-owned exchange tree `xchg` (never anything secret)."""

    def __init__(self, base='/var/tmp'):
        # Real evaluation always runs as root. When not root (maintainer unit tests), degrade to a passthrough
        # that runs commands as the current user so the grading logic can still be exercised.
        self.privileged = os.geteuid() == 0
        if self.privileged:
            pw = ensure_user()
            self.uid, self.gid = pw.pw_uid, pw.pw_gid
        else:
            self.uid, self.gid = os.getuid(), os.getgid()
        self.xchg = os.path.join(base, f'ale_fleet_xchg_{secrets.token_hex(4)}')
        os.makedirs(self.xchg)
        os.chmod(self.xchg, 0o755)
        self._net_ok = None
        self.net_degraded = False

    def user_dir(self, name, mode=0o700):
        d = os.path.join(self.xchg, name)
        os.makedirs(d, exist_ok=True)
        os.chmod(d, mode)
        if self.privileged:
            os.chown(d, self.uid, self.gid)
        return d

    def chown_tree(self, path):
        if self.privileged:
            rc, _, e = _run(['chown', '-R', f'{self.uid}:{self.gid}', str(path)], timeout=600)
            if rc:
                raise SandboxError(f'chown {path}: {e[-200:]}')

    def net_available(self):
        if self._net_ok is None:
            try:
                self._net_ok = self.privileged and _run(['unshare', '--net', 'true'], timeout=10)[0] == 0
            except Exception:
                self._net_ok = False
        if not self._net_ok:
            self.net_degraded = True
        return self._net_ok

    def env(self, tag, extra=None):
        home = self.user_dir(f'home_{tag}')
        for sub in ('tmp', '.ros'):
            self.user_dir(f'home_{tag}/{sub}')
        env = {'HOME': home, 'TMPDIR': os.path.join(home, 'tmp'), 'USER': SANDBOX_USER, 'LOGNAME': SANDBOX_USER,
               'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'ROS_HOME': os.path.join(home, '.ros'),
               'PATH': '/opt/fleet/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
               'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'PYTHONDONTWRITEBYTECODE': '1',
               'ALE_LOUP': _LO_UP}
        env.update(extra or {})
        return env

    def wrap(self, argv, isolate_net=False):
        if not self.privileged:
            return list(argv)
        drop = ['setpriv', '--reuid', str(self.uid), '--regid', str(self.gid), '--clear-groups',
                '--no-new-privs', '--'] + list(argv)
        if isolate_net and self.net_available():
            inner = 'python3 -c "$ALE_LOUP" 2>/dev/null || true; exec "$@"'
            return ['unshare', '--net', '--', 'bash', '-c', inner, 'ale'] + drop
        return drop

    def popen(self, argv, *, tag, env=None, isolate_net=False, stdout=None, stderr=None, cwd=None):
        return subprocess.Popen(self.wrap(argv, isolate_net), env=self.env(tag, env), cwd=cwd,
                                stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)

    def run(self, argv, timeout, *, tag, env=None, isolate_net=False, cwd=None, log=None):
        """Run to completion; output goes to `log` (a path) when given. Returns returncode or None on timeout."""
        out = open(log, 'wb') if log else subprocess.DEVNULL
        try:
            p = self.popen(argv, tag=tag, env=env, isolate_net=isolate_net, stdout=out, stderr=subprocess.STDOUT,
                           cwd=cwd)
            try:
                return p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(p)
                return None
        finally:
            if log:
                out.close()

    def cleanup(self):
        shutil.rmtree(self.xchg, ignore_errors=True)


def kill_group(p, grace=(8, 3, 1)):
    """SIGINT -> SIGTERM -> SIGKILL a process group created with start_new_session=True."""
    for sig, timeout in zip((signal.SIGINT, signal.SIGTERM, signal.SIGKILL), grace):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            return
        try:
            p.wait(timeout=timeout)
            # the leader exited; still sweep the rest of the group
        except subprocess.TimeoutExpired:
            continue
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def kill_user(uid):
    """SIGKILL every process owned by `uid` (the throwaway sandbox user) - daemons included."""
    if uid == 0:
        return 0
    n = 0
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            if os.stat(f'/proc/{pid}').st_uid == uid:
                os.kill(int(pid), signal.SIGKILL)
                n += 1
        except OSError:
            pass
    return n
