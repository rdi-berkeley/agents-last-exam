import csv
import os
from pathlib import Path, PurePosixPath
import resource
import shutil
import signal
import stat
import subprocess
import time
import uuid

from audit import CANDIDATE_ERRORS, compare_replay, extra_artifact_checks, load_outputs, read_artifact, replay_summary
import scoring


REPLAY_SECONDS = 18000
REPLAY_UID = 65534
NUMERICAL_ENVIRONMENT = ("OPENBLAS_CORETYPE", "NUMBA_CPU_NAME", "PYTHONHASHSEED", "NPY_DISABLE_CPU_FEATURES")


def child_limits():
    os.setsid()
    resource.setrlimit(resource.RLIMIT_AS, (10 * 1024**3, 10 * 1024**3))
    resource.setrlimit(resource.RLIMIT_NPROC, (96, 96))
    resource.setrlimit(resource.RLIMIT_CPU, (REPLAY_SECONDS, REPLAY_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (100 * 1024**2, 100 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.setgroups([])
    os.setgid(REPLAY_UID)
    os.setuid(REPLAY_UID)


def generated_table(content):
    header = content[:65536].decode("utf-8-sig", errors="replace").splitlines()
    if not header:
        return False
    columns = set(next(csv.reader([header[0]])))
    return any(required <= columns for required in (
        {"event_id", "latitude", "longitude", "depth_km"},
        {"representative_raw_pick_id", "event_id", "pick_time"},
        {"event_id_1", "event_id_2", "observed_delta_seconds"},
        {"raw_pick_id", "representative_raw_pick_id"},
        {"representative_raw_pick_id", "window_id"},
    ))


def restore_replay_source(outputs, captured, source):
    files, modes = scoring.source_archive_files(outputs["source.zip"])
    written = set()
    directories = set()

    def write_source(name, content, mode):
        parents = {str(parent) for parent in PurePosixPath(name).parents if str(parent) != "."}
        if name in directories or parents & written:
            raise ValueError("Conflicting submitted source/configuration paths")
        destination = source / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        destination.chmod(mode)
        written.add(name)
        directories.update(parents)

    for name, content in files.items():
        write_source(name, content, modes[name])

    def raise_walk_error(error):
        raise error

    auxiliary_count = 0
    auxiliary_bytes = 0
    withheld_tables = 0
    for directory, subdirectories, filenames in os.walk(captured, onerror=raise_walk_error, followlinks=False):
        subdirectories.sort()
        for name in subdirectories:
            if not stat.S_ISDIR((Path(directory) / name).lstat().st_mode):
                raise ValueError("Submitted dependency directories may not be symbolic links")
        for name in sorted(filenames):
            path = Path(directory) / name
            relative = path.relative_to(captured).as_posix()
            metadata = path.lstat()
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("Submitted dependencies must be regular files")
            if (relative in scoring.REQUIRED_OUTPUTS or path.suffix == ".py"
                    or path.suffix.lower() in scoring.SERIALIZED_SUFFIXES):
                continue
            content = read_artifact(path)
            if not scoring.plain_text(content):
                continue
            if generated_table(content):
                withheld_tables += 1
                continue
            write_source(relative, content, 0o755 if metadata.st_mode & 0o111 else 0o644)
            auxiliary_count += 1
            auxiliary_bytes += len(content)
    for name in ("run.sh", "config.json", "source.zip"):
        write_source(name, outputs[name], 0o755 if name == "run.sh" else 0o644)
    return {"archive_files": len(files), "auxiliary_text_files": auxiliary_count,
            "auxiliary_text_bytes": auxiliary_bytes,
            "withheld_auxiliary_result_tables": withheld_tables,
            "policy": "Audited archive plus submitted auxiliary text; mandatory generated results and auxiliary tables with scientific output schemas withheld; Python modules from archive only"}


def independent_replay(outputs, references, public_root, stage_root):
    stage_root.chmod(0o700)
    captured = public_root / "output"
    os.chown(captured, 0, 0)
    captured.chmod(0o700)
    replay_root = public_root / ("replay-" + uuid.uuid4().hex)
    replay_root.mkdir(mode=0o755)
    started = time.monotonic()
    log_path = stage_root / "replay.log"
    try:
        source = replay_root / "source"
        source.mkdir()
        scratch = replay_root / "tmp"
        scratch.mkdir()
        shutil.copytree(public_root / "input", replay_root / "input")
        shutil.copytree(public_root / "software", replay_root / "software")
        try:
            dependencies = restore_replay_source(outputs, captured, source)
        except CANDIDATE_ERRORS as error:
            return False, {"reason": f"Replay dependencies: {type(error).__name__}: {error}"}
        for directory, subdirectories, files in os.walk(replay_root):
            os.chown(directory, REPLAY_UID, REPLAY_UID)
            for filename in files:
                os.chown(Path(directory) / filename, REPLAY_UID, REPLAY_UID)
        environment = {"PATH": "/opt/python/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(replay_root),
                       "TMPDIR": str(scratch), "TMP": str(scratch), "TEMP": str(scratch),
                       "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
        environment.update({name: "1" for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                                                  "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS")})
        environment.update({name: os.environ[name] for name in NUMERICAL_ENVIRONMENT if name in os.environ})
        with log_path.open("wb") as log:
            process = subprocess.Popen(["/bin/bash", str(source / "run.sh"), str(replay_root / "input"),
                                        str(replay_root / "output")], cwd=replay_root, env=environment,
                                       stdout=log, stderr=subprocess.STDOUT, preexec_fn=child_limits)
            try:
                returncode = process.wait(timeout=REPLAY_SECONDS)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                return False, {"reason": "Submitted replay exceeded the public 18000-second allocation",
                               "runtime_seconds": time.monotonic() - started}
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        details = {"returncode": returncode, "runtime_seconds": time.monotonic() - started,
                   "numerical_environment": {name: environment.get(name) for name in NUMERICAL_ENVIRONMENT},
                   "dependencies": dependencies,
                   "isolation": "fresh output; unprivileged UID; public input and submitted source/text only; no references, mandatory generated results or credentials"}
        if returncode:
            details["reason"] = "Submitted run.sh failed in a fresh output directory"
            with log_path.open("rb") as log:
                log.seek(max(0, log_path.stat().st_size - 6000))
                details["log_tail"] = log.read().decode("utf-8", errors="replace")
            return False, details
        try:
            repeated = load_outputs(replay_root / "output")
            scoring.artifact_gate(repeated, references)
            extra_artifact_checks(repeated)
            details["comparison"] = {"submitted": replay_summary(outputs), "replayed": replay_summary(repeated)}
            details.update(compare_replay(outputs, repeated))
        except CANDIDATE_ERRORS as error:
            details["reason"] = f"Replay deliverables: {type(error).__name__}: {error}"
            return False, details
        return True, details
    finally:
        shutil.rmtree(replay_root)
