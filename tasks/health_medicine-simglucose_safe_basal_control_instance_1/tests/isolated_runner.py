"""Run a submission's controller in its own process, a new one for every episode.

The hidden evaluation and ``public/evaluate_public.py`` both run controllers through this
module (``benchmark_core.run_episode`` calls it), so a controller behaves the same in both:

- The controller process is ``python -I`` started in the task directory, with
  ``public.task_api`` importable, a new empty ``$HOME`` and ``$TMPDIR`` that are deleted
  when the episode ends, and BLAS/OpenMP thread pools limited to one thread.
- Before the controller is loaded, the process is made non-dumpable, so its ``/proc`` entries
  (environment, memory, file descriptors) belong to root, and a seccomp filter refuses it
  sockets of every kind (so no network), System V IPC, POSIX message queues, io_uring, ptrace,
  leaving its process group, renaming itself (other processes can read a process's name) and
  becoming dumpable again; everything it starts is killed when the episode ends.
- It receives only the five ``Observation`` fields over a private pipe and sends back only
  the action, a float; it never sees the simulator, and nothing it prints is read.
- Importing ``controller.py``, building the controller and ``reset()`` must finish within
  the startup budget, and each ``act()`` within the step budget (wall clock). Its address
  space (RLIMIT_AS) is capped, so an allocation past the memory budget fails.

The hidden evaluation also runs the process as an account of its own that can read only the
submission and the public API, and can write only its ``$TMPDIR`` (mode 0700). It runs several
episodes at a time, each worker with an account of its own (``benchmark_core.run_episodes``),
so two controllers that run at the same time never share an account: neither can read the
other's ``/proc`` environment or memory, write into its ``$TMPDIR`` or signal it.
"""

from __future__ import annotations

import os
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_OBS = struct.Struct("<dqqdd")  # cgm_mgdl, minutes_since_midnight, sample_time_minutes, action min, max
_ACTION = struct.Struct("<d")
_LENGTH = struct.Struct("<I")
_MAX_TEXT = 2000
_THREAD_VARIABLES = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")


class ControllerFailure(Exception):
    """The controller failed; ``reason`` is the episode's failure reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RunnerError(RuntimeError):
    """The runner itself failed, not the controller, so no score can be given."""


class _Timeout(Exception):
    pass


class _Closed(Exception):
    pass


class IsolatedController:
    """Parent side of one episode's controller process."""

    def __init__(
        self,
        controller_path: str | Path,
        *,
        child_root: str | Path,
        cwd: str | Path,
        startup_timeout_s: float,
        step_timeout_s: float,
        memory_limit_bytes: int | None = None,
        user: str | None = None,
        workdir_root: str | Path | None = None,
        show_output: bool = False,
    ) -> None:
        self.controller_path = Path(controller_path).absolute()
        self.child_root = Path(child_root)
        self.cwd = Path(cwd)
        self.startup_timeout_s = startup_timeout_s
        self.step_timeout_s = step_timeout_s
        self.memory_limit_bytes = memory_limit_bytes
        self.user = user
        self.workdir_root = workdir_root
        self.show_output = show_output
        self.startup_seconds = 0.0
        self.max_step_seconds = 0.0
        self.total_step_seconds = 0.0
        self._proc: subprocess.Popen | None = None
        self._home: Path | None = None
        self._to_child: int | None = None
        self._from_child: int | None = None

    # -- lifecycle -------------------------------------------------------------------------

    def start(self) -> None:
        """Start the process, import and build the controller and call reset()."""
        self._home = Path(tempfile.mkdtemp(prefix="controller-", dir=self.workdir_root))
        identity: dict = {}
        if self.user is not None:
            import pwd

            account = pwd.getpwnam(self.user)
            os.chown(self._home, account.pw_uid, account.pw_gid)
            identity = dict(user=account.pw_uid, group=account.pw_gid, extra_groups=[], umask=0o077)
        env = {
            "PATH": os.pathsep.join([os.path.dirname(sys.executable), "/usr/local/bin", "/usr/bin", "/bin"]),
            "HOME": str(self._home),
            "TMPDIR": str(self._home),
            "LANG": "C.UTF-8",
            **{name: "1" for name in _THREAD_VARIABLES},
        }
        obs_read, obs_write = os.pipe()
        action_read, action_write = os.pipe()
        bootstrap = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from isolated_runner import _child_main; _child_main(sys.argv[2:])"
        )
        output = sys.stderr.fileno() if self.show_output else subprocess.DEVNULL
        started = time.monotonic()
        try:
            self._proc = subprocess.Popen(
                [sys.executable, "-I", "-c", bootstrap, str(self.child_root),
                 str(obs_read), str(action_write), str(self.controller_path),
                 str(self.memory_limit_bytes or 0)],
                stdin=subprocess.DEVNULL, stdout=output, stderr=output, close_fds=True,
                pass_fds=(obs_read, action_write), cwd=str(self.cwd), env=env,
                start_new_session=True, **identity,
            )
        finally:
            os.close(obs_read)
            os.close(action_write)
        self._to_child, self._from_child = obs_write, action_read
        deadline = started + self.startup_timeout_s
        try:
            tag, text = self._receive(deadline)
        except _Timeout:
            raise RunnerError("controller process did not start within the startup budget") from None
        except _Closed:
            raise RunnerError(f"controller process failed to start (exit code {self._exit_code()})") from None
        if tag == b"X":
            raise RunnerError(f"controller sandbox could not be set up: {text}")
        if tag != b"S":
            raise RunnerError(f"unexpected first message from the controller process: {tag!r}")
        try:
            tag, text = self._receive(deadline)
        except _Timeout:
            raise ControllerFailure("controller_startup_timeout") from None
        except _Closed:
            raise ControllerFailure(
                f"controller_build_crash: controller process exited (code {self._exit_code()})") from None
        self.startup_seconds = time.monotonic() - started
        if tag == b"R":
            return
        if tag == b"Eb":
            raise ControllerFailure(f"controller_build_crash: {text}")
        if tag == b"Er":
            raise ControllerFailure(f"controller_reset_crash: {text}")
        raise ControllerFailure("controller_build_crash: protocol violation")

    def act(self, obs) -> float:
        """Send one observation and return the action the controller sent back."""
        message = _OBS.pack(float(obs.cgm_mgdl), int(obs.minutes_since_midnight), int(obs.sample_time_minutes),
                            float(obs.action_min_u_per_min), float(obs.action_max_u_per_min))
        started = time.monotonic()
        try:
            os.write(self._to_child, message)
            tag, value = self._receive(started + self.step_timeout_s)
        except BrokenPipeError:
            raise ControllerFailure(
                f"controller_act_crash: controller process exited (code {self._exit_code()})") from None
        except _Timeout:
            raise ControllerFailure("controller_act_timeout") from None
        except _Closed:
            raise ControllerFailure(
                f"controller_act_crash: controller process exited (code {self._exit_code()})") from None
        elapsed = time.monotonic() - started
        self.max_step_seconds = max(self.max_step_seconds, elapsed)
        self.total_step_seconds += elapsed
        if tag == b"A":
            return value
        if tag == b"Ea":
            raise ControllerFailure(f"controller_act_crash: {value}")
        raise ControllerFailure("controller_act_crash: protocol violation")

    def close(self) -> None:
        """Kill the controller and everything it started, and delete its $HOME."""
        if self._proc is not None:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            self._proc.wait()
        for fd in (self._to_child, self._from_child):
            if fd is not None:
                os.close(fd)
        self._to_child = self._from_child = None
        if self._home is not None:
            shutil.rmtree(self._home, ignore_errors=True)

    # -- protocol --------------------------------------------------------------------------

    def _exit_code(self):
        try:
            return self._proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            return None

    def _read(self, size: int, deadline: float) -> bytes:
        buffer = bytearray()
        poller = select.poll()
        poller.register(self._from_child, select.POLLIN)
        while len(buffer) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not poller.poll(remaining * 1000):
                raise _Timeout
            chunk = os.read(self._from_child, size - len(buffer))
            if not chunk:
                raise _Closed
            buffer += chunk
        return bytes(buffer)

    def _text(self, deadline: float) -> str:
        (length,) = _LENGTH.unpack(self._read(_LENGTH.size, deadline))
        if length > 4 * _MAX_TEXT:
            raise _Closed
        return self._read(length, deadline).decode("utf-8", "replace")

    def _receive(self, deadline: float):
        tag = self._read(1, deadline)
        if tag == b"A":
            return tag, _ACTION.unpack(self._read(_ACTION.size, deadline))[0]
        if tag in (b"S", b"R"):
            return tag, None
        if tag == b"X":
            return tag, self._text(deadline)
        if tag == b"E":
            stage = self._read(1, deadline)
            return tag + stage, self._text(deadline)
        return tag, None


# -- the controller process ----------------------------------------------------------------

def _pack_text(text: str) -> bytes:
    data = text[:_MAX_TEXT].encode("utf-8", "replace")
    return _LENGTH.pack(len(data)) + data


def _describe(exc: BaseException) -> str:
    try:
        return f"{type(exc).__name__}: {exc}"
    except BaseException:
        return type(exc).__name__


# Syscalls the controller process may not make; each fails with EPERM. prctl is allowed, except
# PR_SET_DUMPABLE and PR_SET_NAME (_DENIED_PRCTL below).
_DENIED_SYSCALLS = {
    "x86_64": (0xC000003E, {
        "socket": 41, "shmget": 29, "semget": 64, "msgget": 68, "mq_open": 240, "ptrace": 101,
        "setpgid": 109, "setsid": 112, "process_vm_readv": 310, "process_vm_writev": 311,
        "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    }),
    "aarch64": (0xC00000B7, {
        "socket": 198, "shmget": 194, "semget": 190, "msgget": 186, "mq_open": 180, "ptrace": 117,
        "setpgid": 154, "setsid": 157, "process_vm_readv": 270, "process_vm_writev": 271,
        "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    }),
}
_PRCTL = {"x86_64": 157, "aarch64": 167}
_PR_GET_DUMPABLE, _PR_SET_DUMPABLE, _PR_SET_NAME = 3, 4, 15
_DENIED_PRCTL = (_PR_SET_DUMPABLE, _PR_SET_NAME)


def _lock_down() -> None:
    """Make this process non-dumpable, then install the seccomp filter, which keeps it so and
    stops it renaming itself (every process can read its name in /proc/<pid>/comm)."""
    import ctypes
    import errno
    import platform
    import socket

    machine = platform.machine()
    if machine not in _DENIED_SYSCALLS:
        raise RuntimeError(f"no seccomp filter for {machine}")
    arch, denied = _DENIED_SYSCALLS[machine]
    prctl = _PRCTL[machine]

    class SockFilter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]

    class SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(SockFilter))]

    load, jeq, jge, ret = 0x20, 0x15, 0x35, 0x06
    allow, deny = 0x7FFF0000, 0x00050000 | errno.EPERM
    numbers = sorted(denied.values())
    code = [(load, 0, 0, 4), (jeq, 1, 0, arch), (ret, 0, 0, 0x80000000), (load, 0, 0, 0)]
    deny_at = len(code) + (1 if machine == "x86_64" else 0) + len(numbers) + 3 + len(_DENIED_PRCTL)
    if machine == "x86_64":  # the x32 ABI's syscall numbers
        code.append((jge, deny_at - len(code) - 1, 0, 0x40000000))
    for number in numbers:
        code.append((jeq, deny_at - len(code) - 1, 0, number))
    code.append((jeq, 0, 1 + len(_DENIED_PRCTL), prctl))  # prctl: check its option, else allow
    code.append((load, 0, 0, 16))  # the low 32 bits of the first argument, the option
    for option in _DENIED_PRCTL:
        code.append((jeq, deny_at - len(code) - 1, 0, option))
    code.append((ret, 0, 0, allow))
    code.append((ret, 0, 0, deny))
    assert len(code) == deny_at + 1
    filters = (SockFilter * len(code))(*[SockFilter(*row) for row in code])
    program = SockFprog(len(code), filters)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_DUMPABLE failed")
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS failed")
    if libc.prctl(22, 2, ctypes.addressof(program), 0, 0) != 0:  # PR_SET_SECCOMP, SECCOMP_MODE_FILTER
        raise OSError(ctypes.get_errno(), "PR_SET_SECCOMP failed")
    if libc.prctl(_PR_SET_DUMPABLE, 1, 0, 0, 0) == 0 or libc.prctl(_PR_GET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise RuntimeError("the process could make itself dumpable again")
    name = ctypes.create_string_buffer(b"renamed")
    if libc.prctl(_PR_SET_NAME, ctypes.addressof(name), 0, 0, 0) == 0:
        raise RuntimeError("the process could rename itself")
    for family in (socket.AF_INET, socket.AF_UNIX):
        try:
            socket.socket(family, socket.SOCK_STREAM).close()
        except PermissionError:
            continue
        raise RuntimeError("the seccomp filter did not take effect")


def _build_controller(controller_path: Path):
    """Import controller.py in the episode process and build its controller."""
    import importlib.util

    module_name = f"submission_controller_{abs(hash(controller_path.resolve()))}"
    spec = importlib.util.spec_from_file_location(module_name, controller_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not import submission module from {controller_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    if hasattr(module, "build_controller"):
        controller = module.build_controller()
    elif hasattr(module, "SubmissionController"):
        controller = module.SubmissionController()
    else:
        raise AttributeError(
            "controller.py must expose either build_controller() "
            "or a SubmissionController class."
        )
    if not hasattr(controller, "reset") or not hasattr(controller, "act"):
        raise TypeError("Controller object must implement reset() and act(obs).")
    return controller


def _child_main(argv: list[str]) -> None:
    obs_fd, action_fd, controller_path, memory_limit = int(argv[0]), int(argv[1]), Path(argv[2]), int(argv[3])

    def send(data: bytes) -> None:
        view = memoryview(data)
        while view:
            view = view[os.write(action_fd, view):]

    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if memory_limit > 0:
            resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
        _lock_down()
        from public.task_api import Observation
    except BaseException as exc:
        send(b"X" + _pack_text(_describe(exc)))
        os._exit(70)
    send(b"S")
    stage = b"b"
    try:
        controller = _build_controller(controller_path)
        stage = b"r"
        controller.reset()
    except BaseException as exc:
        send(b"E" + stage + _pack_text(_describe(exc)))
        os._exit(1)
    send(b"R")
    while True:
        data = b""
        while len(data) < _OBS.size:
            chunk = os.read(obs_fd, _OBS.size - len(data))
            if not chunk:
                os._exit(0)
            data += chunk
        cgm, minutes, sample, low, high = _OBS.unpack(data)
        obs = Observation(cgm_mgdl=cgm, minutes_since_midnight=minutes, sample_time_minutes=sample,
                          action_min_u_per_min=low, action_max_u_per_min=high)
        try:
            value = float(controller.act(obs))
        except BaseException as exc:
            send(b"Ea" + _pack_text(_describe(exc)))
            os._exit(1)
        send(b"A" + _ACTION.pack(value))
