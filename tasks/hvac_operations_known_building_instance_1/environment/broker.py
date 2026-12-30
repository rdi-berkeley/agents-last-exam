import json
import os
from pathlib import Path
import socket
import subprocess


def main():
    os.umask(0o022)
    ledger = Path("/home/hvac/submission/attempt_ledger.jsonl")
    environment = {
        "PATH": "/opt/hvac-venv/bin:" + os.defpath,
        "HOME": "/home/hvac", "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1", "TF_NUM_INTRAOP_THREADS": "1",
        "TF_NUM_INTEROP_THREADS": "1", "TF_CPP_MIN_LOG_LEVEL": "3",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    process = None
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind("/run/hvac/control.sock")
        os.chmod("/run/hvac/control.sock", 0o666)
        listener.listen(4)
        while True:
            connection, _address = listener.accept()
            with connection:
                if process is not None and process.poll() is None:
                    message = "REFUSING: a live session is already active."
                elif ledger.exists() and ledger.stat().st_size:
                    message = "REFUSING: this building's live attempt is spent."
                else:
                    with open("/home/hvac/engine.log", "ab") as error_log:
                        os.chmod("/home/hvac/engine.log", 0o600)
                        process = subprocess.Popen(
                            ["/opt/hvac-venv/bin/python", "-I",
                             "/opt/hvac-engine/ale_benchmark/run_evaluation.py",
                             "--bundles-dir", "/opt/hvac-engine/ale_benchmark/task1/bundle",
                             "--submission-root", "/home/hvac/submission"],
                            stdin=connection, stdout=connection, stderr=error_log,
                            cwd="/opt/hvac-engine", env=environment,
                            start_new_session=True,
                        )
                    continue
                connection.sendall((json.dumps({"type": "error", "message": message}) + "\n").encode())


if __name__ == "__main__":
    main()
