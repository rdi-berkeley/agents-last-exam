"""Run the agent's compiler call and generator as an unprivileged account, offline, under limits,
and read what they wrote without trusting it. Copied from
education_info/marc_remediation_folio_overlay/tests/isolation.py (itself from
transport_safety/fds_single_compartment_detector_reconstruction and
causal_ihdp_ite_estimation_6a_v1); changed here: the account is ``cpgen``, the rlimits are the
caller's (``Limits``), and a run may get a file of root's choosing as its stdout.

The verifier (verify.py, root) never imports or runs agent code in its own process. It starts a
launcher (``python -I -S -c <this module's source>``, root code read from the stage directory
before any account process ran, never an import from a directory), which before it executes the
program:

- raises its OOM score to 1000 and sets the caller's rlimits (no core dumps; a cap on address
  space, file size, CPU seconds and open files), so a runaway program is what the kernel kills;
- drops every group and becomes the account ``cpgen`` (created by the Task's image), which owns
  only the run's own directories: it cannot read the stage directory (0700, root), which holds the
  hidden submissions, or the verifier's work directories (root's, 0700 or 0711), or write the
  interpreter, its site-packages or the verifier's result directory, all root's;
- sets no_new_privs and installs a seccomp filter, inherited by everything it starts, that refuses
  socket() for every address family (the verifier's Sandbox itself has open egress, and a runc
  container cannot make a network namespace), io_uring (which can make sockets) and the x32 ABI,
  and allows socketpair() only for AF_UNIX; a call from another architecture kills the process.

The program gets a fixed environment (nothing inherited), stdin from /dev/null, its own session,
its stdout either in the file the caller opened (a generator's output) or with its stderr in a
pipe whose tail is kept for the report (never forwarded). As soon as it exits or its time limit
passes, every thread group of the account is killed, every live thread counted (a group whose
leader exited is still killed), and its files at the top of /tmp, /var/tmp, /dev/shm and
/run/lock are removed; only then does the parent read anything.

The verifier's container boots the base image's desktop (supervisord: Xvnc :1 without -auth on a
world-writable socket, PulseAudio, a GNOME session with its D-Bus buses, the system bus, noVNC).
Through the X server a process could type a command into the desktop and so start a process of
the desktop user, outside the filter and the uid, with network access and beyond the cleanup; the
filter already refuses the socket that takes. Before the first account process, quiet_container()
also stops all of it: supervisord (root, PID 1, the container ends with it) is reloaded with its
program directory moved aside, so it stops its programs and starts none, and every process that
is not root's is killed until none has appeared for QUIET_S seconds. After each run, once the
account's processes are dead, every process that is not root's is killed (until none has appeared
for RUN_QUIET_S seconds, shorter than marc's 3 s: this verifier makes 52 runs) and one of another
account is reported (RunResult.foreign_after): nothing is left to start one but the run.
"""

from __future__ import annotations

import os
import pwd
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

ACCOUNT = "cpgen"
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
THREADS = 4  # the Task's CPUs; the image sets the same thread variables for the agent
THREAD_VARIABLES = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")
SHARED_TMP = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock")
SUPERVISOR_PROGRAMS = Path("/etc/supervisor/conf.d")  # the base image's desktop programs
QUIET_S = 3.0  # no process of another account for this long counts as stopped
RUN_QUIET_S = 0.5  # the same after a run, once the desktop is stopped: nothing is left to start one
try:  # read once, when the verifier imports this module (the launcher runs it from -c)
    _SOURCE = Path(__file__).read_text(encoding="utf-8")
except NameError:
    _SOURCE = None

_AF_UNIX = 1
_EPERM = 1
# Per architecture: the audit arch, socket(), socketpair() and the syscalls refused outright.
_FILTERS = {
    "x86_64": (0xC000003E, 41, 53, (425, 426, 427)),
    "aarch64": (0xC00000B7, 198, 199, (425, 426, 427)),
}


class LaunchError(RuntimeError):
    """The isolation could not be set up: a verifier error, never a score."""


@dataclass(frozen=True)
class Limits:
    """rlimits of a run: address space and file size in bytes, CPU seconds, open files."""
    address_space: int
    file_size: int
    cpu_seconds: int
    open_files: int = 1024


@dataclass
class RunResult:
    exit_code: int | None
    seconds: float
    timed_out: bool
    killed: int
    log_tail: str
    foreign_after: list[str]


# -- the launcher process (root until it drops to the account) --------------------------------

def _seccomp() -> None:
    import ctypes
    import platform
    import socket

    machine = platform.machine()
    if machine not in _FILTERS:
        raise RuntimeError(f"no seccomp filter for {machine}")
    arch, sys_socket, sys_socketpair, refused = _FILTERS[machine]
    load, jeq, jge, ret = 0x20, 0x15, 0x35, 0x06
    allow, deny, kill = 0x7FFF0000, 0x00050000 | _EPERM, 0x80000000
    code = [(load, 0, 0, 4), (jeq, 1, 0, arch), (ret, 0, 0, kill), (load, 0, 0, 0)]
    denied = sorted((sys_socket, *refused))
    # Layout after the checks: [allow] [load family] [family == AF_UNIX ? allow : deny] [deny]
    allow_at = len(code) + (1 if machine == "x86_64" else 0) + len(denied) + 1
    family_at, deny_at = allow_at + 1, allow_at + 4
    if machine == "x86_64":  # the x32 ABI's syscall numbers
        code.append((jge, deny_at - len(code) - 1, 0, 0x40000000))
    for number in denied:
        code.append((jeq, deny_at - len(code) - 1, 0, number))
    code.append((jeq, family_at - len(code) - 1, 0, sys_socketpair))
    code.append((ret, 0, 0, allow))                 # allow_at
    code.append((load, 0, 0, 16))                   # family_at: low 32 bits of the first argument
    code.append((jeq, 0, 1, _AF_UNIX))
    code.append((ret, 0, 0, allow))
    code.append((ret, 0, 0, deny))                  # deny_at
    assert len(code) == deny_at + 1

    class SockFilter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]

    class SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(SockFilter))]

    filters = (SockFilter * len(code))(*[SockFilter(*row) for row in code])
    program = SockFprog(len(code), filters)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS failed")
    if libc.prctl(22, 2, ctypes.addressof(program), 0, 0) != 0:  # PR_SET_SECCOMP, SECCOMP_MODE_FILTER
        raise OSError(ctypes.get_errno(), "PR_SET_SECCOMP failed")
    for family in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX, socket.AF_NETLINK, socket.AF_PACKET):
        try:
            socket.socket(family, socket.SOCK_DGRAM).close()
        except PermissionError:
            continue
        raise RuntimeError(f"the seccomp filter did not refuse socket family {family}")
    try:
        socket.socketpair(socket.AF_INET)
    except PermissionError:
        pass
    else:
        raise RuntimeError("the seccomp filter did not refuse socketpair(AF_INET)")
    left, right = socket.socketpair()
    left.close()
    right.close()


def _launch(argv: list[str]) -> None:
    """Entry of the launcher: ``status_fd uid gid cwd as_bytes fsize_bytes cpu_s nofile program [args...]``."""
    import resource

    status_fd, uid, gid, cwd = int(argv[0]), int(argv[1]), int(argv[2]), argv[3]
    address_space, file_size, cpu_seconds, open_files = (int(value) for value in argv[4:8])
    program = argv[8:]
    try:
        os.set_inheritable(status_fd, False)
        # No RLIMIT_NPROC: the kernel counts it per uid across every container on the Host, so
        # another Sandbox's processes under the same uid would make execve fail with EAGAIN.
        for limit, value in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, file_size),
                             (resource.RLIMIT_AS, address_space), (resource.RLIMIT_CPU, cpu_seconds),
                             (resource.RLIMIT_NOFILE, open_files)):
            resource.setrlimit(limit, (value, value))
        with open("/proc/self/oom_score_adj", "w") as handle:
            handle.write("1000")
        os.setgroups([])
        os.setresgid(gid, gid, gid)
        os.setresuid(uid, uid, uid)
        if os.getresuid() != (uid, uid, uid) or os.getresgid() != (gid, gid, gid) or os.getgroups():
            raise RuntimeError("could not drop to the cpgen account")
        _seccomp()
        os.umask(0o022)
        os.chdir(cwd)
        os.execve(program[0], program, os.environ)
    except BaseException as exc:  # reported to the parent, which raises LaunchError
        try:
            os.write(status_fd, f"{type(exc).__name__}: {exc}".encode("utf-8", "replace")[:2000])
        finally:
            os._exit(70)


# -- the parent (verify.py, root) ---------------------------------------------------------------

def account() -> pwd.struct_passwd:
    return pwd.getpwnam(ACCOUNT)


def _unlisted_group(entry: str) -> dict[str, str] | None:
    """The status of a thread group whose task directory cannot be listed, when it stands for a
    live group. gVisor cannot list the task directory of a group whose leader has exited while
    another thread runs on; there the group's own status, a zombie that still counts more than one
    thread, stands for it."""
    try:
        with open(f"/proc/{entry}/status") as handle:
            fields = dict(line.split(":", 1) for line in handle if ":" in line)
    except OSError:
        return None
    zombie = fields.get("State", "").strip()[:1] in ("Z", "X")
    if zombie and int((fields.get("Threads") or "1").strip() or 1) < 2:
        return None
    return fields


def account_pids(uid: int) -> list[int]:
    """Thread groups with a live thread whose real, effective or saved uid is the account's. Every
    thread is looked at, not only the group leader: a leader that ended with SYS_exit is a zombie
    while its sibling threads keep running, and SIGKILL to its tgid kills them."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            tids = os.listdir(f"/proc/{entry}/task")
        except OSError:
            fields = _unlisted_group(entry)
            if fields is not None and str(uid) in fields.get("Uid", "").split()[:3]:
                found.append(int(entry))
            continue
        for tid in tids:
            try:
                with open(f"/proc/{entry}/task/{tid}/status") as handle:
                    fields = dict(line.split(":", 1) for line in handle if ":" in line)
            except OSError:
                continue
            state = fields.get("State", "").split()
            if state and state[0] in ("Z", "X"):
                continue
            if str(uid) in fields.get("Uid", "").split()[:3]:
                found.append(int(entry))
                break
    return found


def kill_account(uid: int) -> int:
    """SIGKILL every thread group of the account until none is left; return how many were alive
    the first time."""
    first = None
    for _ in range(600):
        pids = account_pids(uid)
        if first is None:
            first = len(pids)
        if not pids:
            return first
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.05)
    raise RuntimeError(f"threads of uid {uid} survive SIGKILL: {account_pids(uid)}")


def _non_root() -> list[tuple[int, int, str]]:
    """(pid, its highest uid, its name) of every thread group with a live thread that has a real,
    effective, saved or file-system uid other than root's."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            tids = os.listdir(f"/proc/{entry}/task")
        except OSError:
            fields = _unlisted_group(entry)
            if fields is not None:
                uids = {int(u) for u in fields.get("Uid", "").split()[:4]}
                if uids - {0}:
                    found.append((int(entry), max(uids), fields.get("Name", "").strip()))
            continue
        uids, name = set(), ""
        for tid in tids:
            try:
                with open(f"/proc/{entry}/task/{tid}/status") as handle:
                    fields = dict(line.split(":", 1) for line in handle if ":" in line)
            except OSError:
                continue
            state = fields.get("State", "").split()
            if state and state[0] in ("Z", "X"):
                continue
            uids.update(int(u) for u in fields.get("Uid", "").split()[:4])
            name = name or fields.get("Name", "").strip()
        if uids - {0}:
            found.append((int(entry), max(uids), name))
    return found


def _kill_non_root(timeout_s: float, quiet_s: float = QUIET_S) -> list[tuple[int, str]]:
    """SIGKILL every process that is not root's until none has appeared for quiet_s seconds;
    return (uid, name) of each one killed."""
    killed, quiet_since, deadline = {}, None, time.monotonic() + timeout_s
    while True:
        now = time.monotonic()
        alive = _non_root()
        if alive:
            quiet_since = None
            for pid, uid, name in alive:
                try:
                    os.kill(pid, signal.SIGKILL)
                    killed[pid] = (uid, name)
                except ProcessLookupError:
                    pass
        elif quiet_since is None:
            quiet_since = now
        elif now - quiet_since >= quiet_s:
            return sorted(killed.values())
        if now > deadline:
            raise LaunchError(f"processes of other accounts keep running: {[f'{u}:{n}' for _, u, n in alive]}")
        time.sleep(0.1)


def quiet_container(timeout_s: float = 120.0) -> list[str]:
    """Stop the desktop and every process that is not root's (see the module docstring); return
    'uid:name' of each process killed."""
    supervisors = []
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                with open(f"/proc/{entry}/status") as handle:
                    fields = dict(line.split(":", 1) for line in handle if ":" in line)
            except OSError:
                continue
            if fields.get("Name", "").strip().startswith("supervisord") and set(fields.get("Uid", "").split()) == {"0"}:
                supervisors.append(int(entry))
    programs = os.path.lexists(SUPERVISOR_PROGRAMS) and stat.S_ISDIR(os.lstat(SUPERVISOR_PROGRAMS).st_mode)
    confs = sorted(SUPERVISOR_PROGRAMS.glob("*.conf")) if programs else []
    if supervisors and confs:
        aside = Path(tempfile.mkdtemp(prefix="supervisor-programs-", dir=SUPERVISOR_PROGRAMS.parent))
        for conf in confs:
            os.rename(conf, aside / conf.name)
        for pid in supervisors:
            os.kill(pid, signal.SIGHUP)
    return [f"{uid}:{name}" for uid, name in _kill_non_root(timeout_s)]


def remove_account_files(uid: int) -> int:
    """Delete what the account left at the top of the world-writable directories (its processes
    are dead). Entries are judged by lstat; shutil.rmtree never follows links."""
    import shutil

    removed = 0
    for top in SHARED_TMP:
        try:
            entries = list(os.scandir(top))
        except OSError:
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
                if info.st_uid != uid:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    shutil.rmtree(entry.path)
                else:
                    os.unlink(entry.path)
                removed += 1
            except OSError:
                continue
    return removed


def _drain(fd: int, tail: bytearray, limit: int) -> None:
    with os.fdopen(fd, "rb", buffering=0) as stream:
        while chunk := stream.read(65536):
            tail += chunk
            del tail[:-limit]


def run(cwd: Path, program: list[str], home: Path, time_limit_s: float, limits: Limits,
        stdout_fd: int | None = None) -> RunResult:
    """Run ``program`` in ``cwd`` as the account, under ``limits`` and a wall-clock limit of
    ``time_limit_s``; its stdout is ``stdout_fd`` when given (the caller opened it), else the log
    pipe with its stderr. Every process of the account is dead when this returns."""
    user = account()
    env = {
        "PATH": PATH,
        "HOME": str(home),
        "USER": user.pw_name,
        "LOGNAME": user.pw_name,
        "SHELL": "/bin/bash",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        **{name: str(THREADS) for name in THREAD_VARIABLES},
    }
    if not _SOURCE:
        raise LaunchError("the launcher source was not read at import")
    kill_account(user.pw_uid)
    status_read, status_write = os.pipe()
    log_read, log_write = os.pipe()
    bootstrap = _SOURCE + "\n\n_launch(sys.argv[1:])\n"
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", bootstrap, str(status_write),
             str(user.pw_uid), str(user.pw_gid), str(cwd),
             str(limits.address_space), str(limits.file_size), str(limits.cpu_seconds),
             str(limits.open_files), *program],
            stdin=subprocess.DEVNULL, stdout=log_write if stdout_fd is None else stdout_fd,
            stderr=log_write, close_fds=True,
            pass_fds=(status_write,), cwd="/", env=env, start_new_session=True,
        )
    finally:
        os.close(status_write)
        os.close(log_write)
    tail = bytearray()
    reader = threading.Thread(target=_drain, args=(log_read, tail, 4000), daemon=True)
    reader.start()
    with os.fdopen(status_read, "rb") as status:
        failure = status.read()  # empty once the program is executing: the pipe is close-on-exec
    if failure:
        proc.wait()
        kill_account(user.pw_uid)
        raise LaunchError(failure.decode("utf-8", "replace"))
    timed_out = False
    try:
        proc.wait(timeout=max(0.0, time_limit_s - (time.monotonic() - started)))
    except subprocess.TimeoutExpired:
        timed_out = True
    seconds = time.monotonic() - started
    killed = kill_account(user.pw_uid)
    remove_account_files(user.pw_uid)
    proc.wait()
    reader.join(timeout=30)
    foreign = [f"{uid}:{name}" for uid, name in _kill_non_root(60.0, RUN_QUIET_S) if uid != user.pw_uid]
    return RunResult(exit_code=None if timed_out else proc.returncode, seconds=round(seconds, 2),
                     timed_out=timed_out, killed=killed, log_tail=bytes(tail).decode("utf-8", "replace"),
                     foreign_after=foreign)


# -- trees and files ----------------------------------------------------------------------------

def hand_over(path: Path, owner: pwd.struct_passwd, mode: int) -> Path:
    """Give a directory root has just made to the account, through its descriptor."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchown(fd, owner.pw_uid, owner.pw_gid)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    return path


class TreeTooLarge(Exception):
    pass


def copy_tree(src: Path, dst: Path, owner: pwd.struct_passwd | None, max_entries: int, max_bytes: int) -> None:
    """Copy the regular files and directories of src (trusted: root's, or restored by ALE) into the
    new directory dst, owned by ``owner`` (root when None). Links and special files are skipped.
    Every file is created with O_CREAT|O_EXCL|O_NOFOLLOW and its owner changed through its
    descriptor; dst's parent is root's and no account process is alive while this runs."""
    uid, gid = (owner.pw_uid, owner.pw_gid) if owner else (0, 0)
    os.mkdir(dst, 0o755)
    entries, total = 0, 0

    def own_dir(path: Path) -> None:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(fd, uid, gid)
            os.fchmod(fd, 0o755)
        finally:
            os.close(fd)

    own_dir(dst)
    for directory, names, files in os.walk(src, followlinks=False):
        rel = Path(directory).relative_to(src)
        keep = []
        for name in names:
            if stat.S_ISDIR(os.lstat(Path(directory) / name).st_mode):
                keep.append(name)
                os.mkdir(dst / rel / name, 0o755)
                own_dir(dst / rel / name)
                entries += 1
        names[:] = keep
        for name in files:
            source = Path(directory) / name
            info = os.lstat(source)
            if not stat.S_ISREG(info.st_mode):
                continue
            entries += 1
            total += info.st_size
            if entries > max_entries or total > max_bytes:
                raise TreeTooLarge(f"more than {max_entries} entries or {max_bytes >> 20} MiB")
            mode = 0o755 if info.st_mode & 0o111 else 0o644
            fin = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                fout = os.open(dst / rel / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                try:
                    while chunk := os.read(fin, 1 << 20):
                        os.write(fout, chunk)
                    os.fchown(fout, uid, gid)
                    os.fchmod(fout, mode)
                finally:
                    os.close(fout)
            finally:
                os.close(fin)


def read_files(directory: Path, names: tuple[str, ...], limit: int, owner_uid: int | None,
               below: tuple[str, ...] = ()) -> dict[str, tuple[bytes | None, str | None]]:
    """Read each name in directory/below[0]/below[1]/...: directory is opened, then each step of
    ``below`` through the previous step's descriptor, all with O_DIRECTORY|O_NOFOLLOW|O_NONBLOCK, so
    a step that is missing, a link, a FIFO or anything but a directory makes every name (None, why).
    Each name is then opened through the last descriptor with O_NOFOLLOW|O_NONBLOCK, and fstat must
    show a regular file of at most ``limit`` bytes with one link, owned by owner_uid when given. A
    link, directory, FIFO or anything else is (None, why), as is a missing file."""
    result: dict[str, tuple[bytes | None, str | None]] = {}
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        dir_fd = os.open(directory, flags)
    except OSError as exc:
        return {name: (None, f"output directory unusable ({exc.strerror})") for name in names}
    for step in below:
        try:
            next_fd = os.open(step, flags, dir_fd=dir_fd)
        except OSError as exc:
            os.close(dir_fd)
            return {name: (None, f"output directory {step} unusable ({exc.strerror})") for name in names}
        os.close(dir_fd)
        dir_fd = next_fd
    try:
        for name in names:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
            except FileNotFoundError:
                result[name] = (None, "missing")
                continue
            except OSError as exc:
                result[name] = (None, f"not a readable regular file ({exc.strerror})")
                continue
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    result[name] = (None, "not a regular file")
                elif owner_uid is not None and info.st_uid != owner_uid:
                    result[name] = (None, f"owned by uid {info.st_uid}")
                elif info.st_nlink != 1:
                    result[name] = (None, "has other links")
                elif info.st_size > limit:
                    result[name] = (None, f"larger than {limit} bytes")
                else:
                    chunks, size = [], 0
                    while size <= limit and (chunk := os.read(fd, 1 << 20)):
                        chunks.append(chunk)
                        size += len(chunk)
                    data = b"".join(chunks)
                    result[name] = (None, f"larger than {limit} bytes") if size > limit else (data, None)
            finally:
                os.close(fd)
    finally:
        os.close(dir_fd)
    return result
