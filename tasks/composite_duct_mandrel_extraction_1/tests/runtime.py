import ctypes
import errno
import base64
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time


PYTHON = "/opt/mandrel/bin/python3"
RUNTIME_ENV = {
    "PATH": "/opt/mandrel/bin:/usr/local/bin:/usr/bin:/bin",
    "HOME": "/tmp",
    "PYTHONDONTWRITEBYTECODE": "1",
    "OMP_NUM_THREADS": "2",
}
LIMIT_SECONDS = 300
NOBODY = 65534
LOG_TAIL_BYTES = 4096


class InvalidProgramError(ValueError):
    pass


class ArgumentComparison(ctypes.Structure):
    _fields_ = [
        ("arg", ctypes.c_uint),
        ("op", ctypes.c_int),
        ("datum_a", ctypes.c_uint64),
        ("datum_b", ctypes.c_uint64),
    ]


def network_filter():
    library = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_syscall_resolve_name.restype = ctypes.c_int
    library.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
        ctypes.c_uint, ctypes.POINTER(ArgumentComparison),
    ]
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    context = library.seccomp_init(0x7FFF0000)
    if not context:
        raise RuntimeError("seccomp_init failed")
    try:
        syscall = library.seccomp_syscall_resolve_name(b"socket")
        if syscall < 0:
            raise RuntimeError("socket syscall unavailable")
        for family in (2, 10):
            comparison = ArgumentComparison(0, 4, family, 0)
            result = library.seccomp_rule_add_array(
                context, 0x00050000 | errno.EACCES, syscall, 1,
                ctypes.byref(comparison),
            )
            if result != 0:
                raise RuntimeError(f"seccomp rule failed: {result}")
        if library.seccomp_load(context) != 0:
            raise RuntimeError("seccomp_load failed")
    finally:
        library.seccomp_release(context)


def restrict_process():
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:2])
    resource.setrlimit(resource.RLIMIT_AS, (8 * 1024**3, 8 * 1024**3))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NPROC, (1024, 1024))
    os.setgroups([])
    os.setgid(NOBODY)
    os.setuid(NOBODY)
    network_filter()


def regular_file(path):
    try:
        return stat.S_ISREG(Path(path).lstat().st_mode)
    except FileNotFoundError:
        return False


def drain_log(stream, captured):
    digest = hashlib.sha256()
    tail = bytearray()
    total = 0
    try:
        while block := stream.read(8192):
            digest.update(block)
            total += len(block)
            tail.extend(block)
            del tail[:-LOG_TAIL_BYTES]
        captured["log"] = {
            "stream": "stdout+stderr",
            "bytes_total": total,
            "sha256": digest.hexdigest(),
            "tail_bytes": len(tail),
            "tail_sha256": hashlib.sha256(tail).hexdigest(),
            "truncated": total > len(tail),
            "tail_base64": base64.b64encode(tail).decode("ascii"),
            "tail": tail.decode("utf-8", errors="replace"),
        }
    except Exception as error:
        captured["error"] = error


def copy_program(source, destination):
    shutil.copytree(source, destination, symlinks=True)
    for current, directories, files in os.walk(destination):
        os.chown(current, NOBODY, NOBODY)
        os.chmod(current, 0o755)
        for name in directories + files:
            path = Path(current) / name
            if path.is_symlink():
                raise InvalidProgramError("program directory must contain regular files/directories")
            os.chown(path, NOBODY, NOBODY)
            os.chmod(path, 0o755 if path.is_dir() or os.access(path, os.X_OK) else 0o644)


def run_program(program, instance, evidence, limit_seconds=LIMIT_SECONDS):
    evidence = Path(evidence)
    evidence.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not regular_file(Path(program) / "solve.py"):
        return {"ok": False, "reason": "missing regular solve.py"}
    with tempfile.TemporaryDirectory(prefix="mandrel-case-") as temporary:
        work = Path(temporary)
        work.chmod(0o755)
        submitted = work / "program"
        try:
            copy_program(program, submitted)
        except InvalidProgramError as error:
            return {"ok": False, "reason": str(error)}
        inputs = work / "input"
        inputs.mkdir(mode=0o755)
        for name in ("cavity.json", "params.json"):
            shutil.copyfile(Path(instance) / name, inputs / name)
            (inputs / name).chmod(0o644)
        output = work / "out"
        output.mkdir(mode=0o755)
        os.chown(output, NOBODY, NOBODY)
        command = [
            PYTHON, "solve.py", "--cavity", str(inputs / "cavity.json"),
            "--params", str(inputs / "params.json"), "--out", str(output),
        ]
        started = time.monotonic()
        timed_out = False
        process = subprocess.Popen(
            command, cwd=submitted, env=RUNTIME_ENV,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True, preexec_fn=restrict_process,
        )
        captured = {}
        reader = threading.Thread(target=drain_log, args=(process.stdout, captured))
        reader.start()
        try:
            returncode = process.wait(timeout=limit_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGKILL)
            returncode = process.wait()
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            reader.join(timeout=10)
            if reader.is_alive():
                raise RuntimeError("program log pipe did not close after termination")
            process.stdout.close()
        if "error" in captured:
            raise captured["error"]
        info = {
            "ok": False, "returncode": returncode, "timeout": timed_out,
            "wall_s": round(time.monotonic() - started, 3),
            "log": captured["log"],
        }
        if returncode != 0 or timed_out:
            info["reason"] = "program exited unsuccessfully or exceeded 300 seconds"
        elif not regular_file(output / "plan.json"):
            info["reason"] = "missing regular plan.json"
        else:
            shutil.copyfile(output / "plan.json", evidence / "plan.json")
            info["ok"] = True
        (evidence / "run.json").write_text(json.dumps(info, indent=2))
        return info


def check_plan(instance, plan, checker):
    started = time.monotonic()
    result = subprocess.run(
        [PYTHON, str(Path(checker).with_name("score_plan.py")), str(instance), str(plan)],
        env=RUNTIME_ENV, capture_output=True, text=True, timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"checker failed ({result.returncode}): {result.stderr[-2000:]}")
    payload = json.loads(result.stdout)
    if not isinstance(payload.get("pass"), bool):
        raise RuntimeError("checker did not return a boolean pass field")
    payload["check_wall_s"] = round(time.monotonic() - started, 3)
    return payload
