"""Controller worker process: loads a submitted controller and answers JSON-line requests.

stdin  <- {"cmd": "init", "spec": {...}} | {"cmd": "act", "obs": {...}} | {"cmd": "end"}
stdout -> {"ok": true} | {"alpha": float} | {"candidate_error": true, "error": "..."}
The controller's own prints are redirected to stderr so they cannot corrupt the protocol.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import traceback


class ControllerAccessError(PermissionError):
    pass


def candidate_failure(error, controller_dir):
    def owned(path):
        return path is not None and os.path.realpath(path).startswith(os.path.realpath(controller_dir) + os.sep)

    if isinstance(error, ControllerAccessError):
        return True
    if isinstance(error, MemoryError):
        return False
    if isinstance(error, OSError):
        return isinstance(error, (FileNotFoundError, NotADirectoryError, IsADirectoryError)) and owned(error.filename)
    if isinstance(error, ImportError):
        module = (error.name or "").split(".")[0]
        if module in sys.stdlib_module_names or module in {"numpy", "scipy", "yaml"}:
            return False
        frames = traceback.extract_tb(error.__traceback__)
        sources = [frame.filename for frame in frames if not frame.filename.startswith("<frozen importlib")]
        return bool(sources) and owned(sources[-1]) and (error.path is None or owned(error.path))
    return True


def restrict_worker(controller_dir, read_roots=()):
    import ctypes
    import errno
    import resource
    for kind, requested in ((resource.RLIMIT_AS, 16 * 1024**3), (resource.RLIMIT_NPROC, 64)):
        hard = resource.getrlimit(kind)[1]
        limit = requested if hard == resource.RLIM_INFINITY else min(requested, hard)
        resource.setrlimit(kind, (limit, limit))
    library = ctypes.CDLL("libseccomp.so.2")
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    context = library.seccomp_init(0x7FFF0000)
    if not context:
        raise RuntimeError("controller network isolation unavailable")
    for syscall in (b"socket", b"connect", b"socketpair"):
        number = library.seccomp_syscall_resolve_name(syscall)
        if library.seccomp_rule_add(context, 0x00050000 | errno.EPERM, number, 0) != 0:
            raise RuntimeError("cannot install controller network isolation")
    if library.seccomp_load(context) != 0:
        raise RuntimeError("cannot enforce controller network isolation")
    library.seccomp_release(context)

    def audit(event, arguments):
        if event == "open" and isinstance(arguments[0], (str, bytes, os.PathLike)):
            path = os.path.realpath(os.fsdecode(arguments[0]))
            allowed = (controller_dir + os.sep, "/usr/lib/", "/usr/local/lib/")
            readonly = tuple(os.path.realpath(root) + os.sep for root in read_roots)
            reading = not (arguments[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if not path.startswith(allowed) and not (reading and path.startswith(readonly)):
                raise ControllerAccessError("controller may read only its own data and installed Python modules")

    sys.addaudithook(audit)


def load(controller_dir: str):
    path = os.path.join(controller_dir, "controller.py")
    spec = importlib.util.spec_from_file_location("submitted_controller", path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, controller_dir)
    spec.loader.exec_module(mod)
    return mod.Controller


def main():
    controller_dir = os.path.abspath(sys.argv[1])
    if os.environ.get("CWB_WORKER_RESTRICT"):
        restrict_worker(controller_dir)
    proto = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)                      # controller prints go to stderr
    sys.stdout = sys.stderr
    proto.write(json.dumps({"ready": True}) + "\n")
    ctrl = None
    for line in sys.stdin:
        msg = json.loads(line)
        if msg["cmd"] == "end":
            break
        command = msg["cmd"]
        if command not in ("init", "act"):
            raise RuntimeError("unknown trusted host command")
        payload = msg["spec"] if command == "init" else msg["obs"]
        try:
            if command == "init":
                cls = load(controller_dir)
                ctrl = cls(payload)
                response = {"ok": True}
            else:
                a = float(ctrl.act(payload))
                response = {"alpha": a}
        except Exception as exc:
            if not candidate_failure(exc, controller_dir):
                raise
            proto.write(json.dumps({"candidate_error": True, "error": f"{type(exc).__name__}: {exc}",
                                    "trace": traceback.format_exc()[-2000:]}) + "\n")
            break
        proto.write(json.dumps(response) + "\n")


if __name__ == "__main__":
    main()
