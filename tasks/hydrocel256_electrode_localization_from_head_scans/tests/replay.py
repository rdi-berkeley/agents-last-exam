import json
import os
from contextlib import contextmanager
from pathlib import Path
import pwd
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

from files import regular_file

def preflight_replay(staging, input_directory):
    probe = """import json, os, socket, sys, tempfile
assert os.geteuid() != 0
for location, device, inode in json.loads(sys.argv[2]):
    metadata = os.stat(location)
    assert (metadata.st_dev, metadata.st_ino) != (device, inode)
    assert not os.listdir(location)
    with tempfile.TemporaryDirectory(dir=location) as temporary:
        filename = os.path.join(temporary, 'test')
        with open(filename, 'w') as stream:
            stream.write('private replay temporary file')
        with open(filename) as stream:
            assert stream.read() == 'private replay temporary file'
for family in (socket.AF_INET, socket.AF_INET6):
    try:
        connection = socket.socket(family, socket.SOCK_STREAM)
    except PermissionError:
        continue
    connection.close()
    raise RuntimeError('Replay Internet sockets are not blocked')
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM):
    pass
try:
    open(sys.argv[1], 'rb')
except PermissionError:
    pass
else:
    raise RuntimeError('Replay can read outside its allowed filesystem')
print('offline replay filter ready')
"""
    with tempfile.TemporaryDirectory(prefix="hydrocel-probe-", dir="/home/user") as directory:
        account = pwd.getpwnam("nobody")
        os.chown(directory, account.pw_uid, account.pw_gid)
        forbidden = Path(directory).with_suffix(".private")
        forbidden.write_text("private verifier probe")
        forbidden.chmod(0o644)
        parent_directories = [(path, os.stat(path).st_dev, os.stat(path).st_ino)
                              for path in ("/tmp", "/var/tmp", "/dev/shm")]
        command = [sys.executable, str(Path(staging) / "offline_exec.py"), directory, str(input_directory), directory, sys.executable, "-c", probe, str(forbidden), json.dumps(parent_directories)]
        try:
            result = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=30, env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": directory})
        finally:
            forbidden.unlink()
    if result.returncode != 0:
        raise RuntimeError("Verifier replay isolation is unavailable: " + result.stderr[-4000:])


@contextmanager
def expose_code_copy(output, copied_code, staging):
    with tempfile.TemporaryDirectory(prefix="protected-submission-", dir=staging) as directory:
        snapshot = Path(directory) / "snapshot"
        output.rename(snapshot)
        try:
            output.mkdir(mode=0o755)
            copied_code.rename(output / "code")
            yield output / "code" / "run.sh"
        finally:
            if output.exists():
                shutil.rmtree(output)
            snapshot.rename(output)


def execute_replay(output, input_directory, staging, replay_directory, seconds=1200):
    output = Path(output)
    launcher = output / "code" / "run.sh"
    if not regular_file(launcher):
        return None, {"passed": False, "note": "code/run.sh is missing or not a regular file"}
    if launcher.parent.is_symlink():
        return None, {"passed": False, "note": "code must be a regular directory"}
    for directory, directories, files in os.walk(launcher.parent):
        for name in directories + files:
            mode = (Path(directory) / name).lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                return None, {"passed": False, "note": "code contains a symbolic link or nonregular entry"}
    replay_directory = Path(replay_directory)
    copied_code = replay_directory / "code"
    shutil.copytree(launcher.parent, copied_code)
    account = pwd.getpwnam("nobody")
    os.chown(replay_directory, account.pw_uid, account.pw_gid)
    for directory, directories, files in os.walk(copied_code):
        os.chown(directory, account.pw_uid, account.pw_gid)
        Path(directory).chmod(Path(directory).stat().st_mode | 0o700)
        for name in files:
            path = Path(directory) / name
            os.chown(path, account.pw_uid, account.pw_gid)
            path.chmod(path.stat().st_mode | 0o600)
    with expose_code_copy(output, copied_code, staging) as launcher:
        return run_replay_process(launcher, input_directory, staging, replay_directory, seconds)


def run_replay_process(launcher, input_directory, staging, replay_directory, seconds):
    target = replay_directory / "electrodes.csv"
    environment = {
        "PATH": "/opt/hydrocel/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(replay_directory),
        "TMPDIR": str(replay_directory),
        "OMP_NUM_THREADS": "4",
        "OPENBLAS_NUM_THREADS": "4",
        "MPLBACKEND": "Agg",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    command = [sys.executable, str(Path(staging) / "offline_exec.py"), str(replay_directory), str(input_directory), str(launcher.parent)]
    command.extend(["bash", str(launcher), str(input_directory), str(target)])
    started = time.monotonic()
    process = subprocess.Popen(command, cwd=launcher.parent, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    captured = bytearray()
    emitted = 0
    timed_out = False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while selector.get_map():
                if time.monotonic() - started >= seconds:
                    timed_out = True
                    break
                for key, events in selector.select(timeout=0.25):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    else:
                        emitted += len(chunk)
                        captured.extend(chunk[:max(0, 32768 - len(captured))])
            if not timed_out:
                try:
                    process.wait(timeout=max(0.01, seconds - (time.monotonic() - started)))
                except subprocess.TimeoutExpired:
                    timed_out = True
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        process.stdout.close()
    (Path(staging) / "replay.log").write_bytes(captured)
    details = {
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "elapsed_seconds": time.monotonic() - started,
        "log_bytes": emitted,
        "saved_log_bytes": len(captured),
        "log_excerpt": captured[:2048].decode("utf-8", errors="replace"),
        "passed": not timed_out and process.returncode == 0 and regular_file(target),
    }
    return target, details
