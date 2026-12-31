"""Run independent native processes in parallel, each under its own memory cap."""

import hashlib
import json
import math
import os
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

from native_resources import (
    COORDINATOR_MEMORY_MIB,
    REPLAY_WORKERS,
    WORKER_MEMORY_MIB,
    ModelReplayFailure,
    ReplayBudgetExceeded,
)
from process_limits import (
    SAMPLE_SECONDS,
    ProcessMeter,
    memory_of,
    process_status,
    process_table,
)

# Exceptions that point at the machine (files, processes, disk), not at the submitted family.
INFRASTRUCTURE_ERRORS = {
    "OSError",
    "IOError",
    "FileNotFoundError",
    "FileExistsError",
    "PermissionError",
    "IsADirectoryError",
    "NotADirectoryError",
    "BlockingIOError",
    "ChildProcessError",
    "ConnectionError",
    "BrokenPipeError",
    "InterruptedError",
    "ProcessLookupError",
    "TimeoutError",
    "MemoryError",
}


def model_failure(destination, terminal):
    """The submitted family's own native failure of a finished worker, or None.

    A worker fails because of the family when its native runner, native state audit or monitor
    extraction raised (a nonconverged step, K0 drift, a source-fact or extraction error) or the
    native process died of a signal other than SIGKILL. Errors of the machine (file system,
    processes, memory) and anything without a native terminal are not the family's.
    """
    code = terminal.get("native_exit_code")
    error = terminal.get("source_audit_error") or terminal.get("reader_error")
    if error is None:
        if code in (None, 0, 124, -9):
            return None
        try:
            receipt = json.loads((Path(destination) / "receipt.json").read_text())
        except (OSError, ValueError):
            receipt = {}
        lines = [line.strip() for line in str(receipt.get("error") or "").splitlines()]
        lines = [line for line in lines if line]
        error = lines[-1] if lines else f"native process exit {code}"
    kind = error.split(":", 1)[0].strip()
    if kind in INFRASTRUCTURE_ERRORS or "No space left on device" in error:
        return None
    return error


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


class NativeWorkers:
    """Up to ``count`` single-threaded native workers at once, each held to ``memory_mib``.

    Every worker leads a session of its own. One thread samples all of them and kills a worker
    whose processes together pass the cap, which its record then reports as an OOM kill. A
    worker has one CPU because it has one thread. It is not pinned: the container's CPU quota
    is spread over the host's CPUs, and other containers may be pinned to the same ones.
    """

    def __init__(self, count=REPLAY_WORKERS, memory_mib=WORKER_MEMORY_MIB):
        if not 1 <= count <= REPLAY_WORKERS:
            raise ValueError("Native replay uses one to five workers")
        self.slots = tuple(range(count))
        self.memory_bytes = memory_mib * 1024**2
        self.started = []
        self.active = {}
        self.aggregate_peak_bytes = 0
        self.coordinator_peak_bytes = 0
        self.watch_error = None
        self.lock = threading.Lock()
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        try:
            while True:
                with self.lock:
                    table = process_table()
                    own, _ = memory_of(process_status(os.getpid()))
                    total = own
                    for worker in self.active.values():
                        total += worker["meter"].sample(table)
                        if worker["meter"].peak_bytes > self.memory_bytes:
                            worker["oom_kills"] = 1
                            worker["meter"].kill()
                    self.coordinator_peak_bytes = max(self.coordinator_peak_bytes, own)
                    self.aggregate_peak_bytes = max(self.aggregate_peak_bytes, total)
                time.sleep(SAMPLE_SECONDS)
        except Exception as error:
            # Unwatched workers must not run on; finish() raises for each of them.
            self.watch_error = error
            for worker in list(self.active.values()):
                worker["meter"].kill()

    def start(self, command, destination, slot):
        destination = Path(destination)
        environment = {
            **os.environ,
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        }
        with destination.with_name(destination.name + "-launcher.log").open("w") as log:
            process = subprocess.Popen(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment,
                start_new_session=True,
            )
        worker = {
            "process": process,
            "meter": ProcessMeter(session=process.pid),
            "oom_kills": 0,
            "started": time.monotonic(),
            "slot": slot,
        }
        with self.lock:
            self.active[slot] = worker
            self.started.append(worker)
        return worker

    def finish(self, worker):
        with self.lock:
            self.active.pop(worker["slot"], None)
            worker["meter"].kill()
        if self.watch_error is not None:
            raise RuntimeError(f"The worker monitor failed: {self.watch_error}")
        return {
            "cpu_s": worker["meter"].cpu_s,
            "peak_memory_bytes": worker["meter"].peak_bytes,
            "memory_limit_bytes": self.memory_bytes,
            "oom_kills": worker["oom_kills"],
        }

    def stop(self, worker):
        with self.lock:
            worker["meter"].kill()
        worker["process"].wait(timeout=10)

    def aggregate_usage(self):
        own = resource.getrusage(resource.RUSAGE_SELF)
        workers_cpu_s = sum(worker["meter"].cpu_s for worker in self.started)
        return {
            "aggregate_cpu_s": own.ru_utime + own.ru_stime + workers_cpu_s,
            "aggregate_peak_memory_bytes": self.aggregate_peak_bytes,
            "aggregate_memory_limit_bytes": (
                len(self.slots) * self.memory_bytes + COORDINATOR_MEMORY_MIB * 1024**2
            ),
            "coordinator_peak_memory_bytes": self.coordinator_peak_bytes,
            "workers": len(self.slots),
            "worker_memory_limit_bytes": self.memory_bytes,
        }


def run_cases(
    family,
    output,
    review_path,
    positions,
    checkpoint,
    record,
    workers,
    deadline,
    max_iterations,
    *,
    case_script=None,
    immutable=None,
    poll_seconds=0.25,
    until="full",
):
    pending = [(position, checkpoint, 0) for position in positions]
    active = {}
    failures = []
    resource_failures = []
    model_failures = []
    previous_hash = {}
    if checkpoint:
        metadata = json.loads(Path(checkpoint).with_suffix(".json").read_text())
        previous_hash = {position: metadata["native_state_sha256"] for position in positions}
    output = Path(output)
    last_receipt = 0
    script = Path(case_script) if case_script else Path(__file__).with_name("native_replay_case.py")
    while pending or active:
        remaining = deadline - time.monotonic()
        if remaining <= 0 and pending:
            resource_failures.append(
                (
                    "wall_time",
                    "Family runtime exhausted before pending attempts; checkpoints retained",
                )
            )
            pending.clear()
        if not failures and not resource_failures and not model_failures:
            for slot in workers.slots:
                if slot in active or not pending:
                    continue
                position, restart, attempt = pending.pop(0)
                name = "common-prefix" if until == "stage7" else f"pos_{position}m"
                destination = output / f"{name}-attempt{attempt}"
                if destination.exists():
                    raise FileExistsError(
                        f"Native attempt must have fresh writable state: {destination}"
                    )
                if restart and destination in Path(restart).resolve().parents:
                    raise ValueError("Worker output overlaps its immutable restart source")
                command = [
                    sys.executable,
                    str(script),
                    str(family),
                    str(destination),
                    str(review_path),
                    "--position",
                    str(position),
                    "--runtime",
                    str(max(1, math.ceil(remaining))),
                    "--max-iterations",
                    str(max_iterations),
                ]
                if until != "full":
                    command.extend(["--until", until])
                if restart:
                    command.extend(["--restart", str(restart)])
                try:
                    worker = workers.start(command, destination, slot)
                except (OSError, ValueError) as error:
                    failures.append(f"pos_{position}m worker launch: {error}")
                    pending.clear()
                    break
                worker.update(
                    position=position,
                    restart=str(restart) if restart else None,
                    destination=destination,
                    attempt=attempt,
                    command=command,
                )
                active[slot] = worker
                last_receipt = 0
        for slot, worker in list(active.items()):
            process = worker["process"]
            if time.monotonic() >= deadline and process.poll() is None:
                workers.stop(worker)
                worker["coordinator_timeout"] = True
            if process.poll() is None:
                continue
            del active[slot]
            destination = worker["destination"]
            terminal_path = destination / "terminal.json"
            try:
                terminal = json.loads(terminal_path.read_text()) if terminal_path.exists() else {}
            except (OSError, ValueError) as error:
                terminal = {}
                failures.append(f"pos_{worker['position']}m terminal receipt: {error}")
            measured = workers.finish(worker)
            wall_elapsed = time.monotonic() - worker["started"]
            attempt_record = {
                "position": worker["position"],
                "scope": until,
                "directory": str(destination),
                "native_exit_code": terminal.get("native_exit_code"),
                "worker_exit_code": process.returncode,
                "elapsed_s": terminal.get("elapsed_s", wall_elapsed),
                "elapsed_source": "native_terminal"
                if "elapsed_s" in terminal
                else "worker_wall_fallback",
                "wall_elapsed_s": wall_elapsed,
                "restart": worker["restart"],
                "slot": slot,
                **measured,
                "coordinator_timeout": worker.get("coordinator_timeout", False),
            }
            record["attempts"].append(attempt_record)
            last_receipt = 0
            if immutable and any(file_digest(path) != digest for path, digest in immutable.items()):
                failures.append("Common checkpoint changed during native branching")
            position = worker["position"]
            if worker.get("cancelled_after_failure"):
                pass
            elif worker.get("coordinator_timeout"):
                resource_failures.append(
                    ("wall_time", f"Native pos_{position}m exceeded the family deadline")
                )
            elif measured.get("oom_kills", 0) > 0:
                resource_failures.append(
                    ("worker_memory", f"Native pos_{position}m exceeded its worker memory limit")
                )
            elif process.returncode == 0 and terminal.get("native_exit_code") == 0:
                if until == "stage7":
                    if not terminal.get("common_stage7_ready"):
                        failures.append("Native common Stage7 prefix did not complete")
                    else:
                        record["common_prefix_directory"] = str(destination)
                elif not terminal.get("source_fact_audit", {}).get("passed") or not terminal.get(
                    "extraction", {}
                ).get("native_replay_and_reader_completed"):
                    failures.append(
                        f"Native pos_{position}m missing source audit or physical reader"
                    )
                else:
                    record["cases"][f"pos_{position}m"] = {
                        "directory": str(destination),
                        "terminal_sha256": file_digest(terminal_path),
                        "extraction": terminal["extraction"],
                    }
            elif process.returncode == 124 and terminal.get("native_exit_code") == 124:
                if time.monotonic() >= deadline:
                    resource_failures.append(
                        ("wall_time", f"Native pos_{position}m exceeded the family deadline")
                    )
                    pending.clear()
                    continue
                latest = destination / "restart/latest"
                try:
                    metadata = json.loads(latest.with_suffix(".json").read_text())
                    digest = file_digest(latest.with_suffix(".rest"))
                    if (
                        digest != metadata["native_state_sha256"]
                        or metadata["input_hashes"] != record["input_hashes"]
                    ):
                        raise ValueError("Continuation checkpoint identity differs")
                    if previous_hash.get(position) == digest:
                        raise TimeoutError("Native continuation made no committed progress")
                    previous_hash[position] = digest
                    if not failures:
                        pending.append((position, latest, worker["attempt"] + 1))
                except (ValueError, OSError, KeyError, TimeoutError) as error:
                    failures.append(f"pos_{position}m continuation: {error}")
            else:
                cause = model_failure(destination, terminal)
                detail = cause or terminal.get(
                    "source_audit_error", terminal.get("reader_error", "native execution incomplete")
                )
                label = "common Stage7 prefix" if until == "stage7" else f"pos_{position}m"
                (model_failures if cause else failures).append(
                    f"Native {label} worker exit {process.returncode}: {detail}"
                )
            if failures or resource_failures or model_failures:
                pending.clear()
                for running in active.values():
                    if (resource_failures or model_failures) and running["process"].poll() is None:
                        workers.stop(running)
                        running["cancelled_after_failure"] = True
        if time.monotonic() - last_receipt >= 45 or not active:
            record["native_compute_s"] = sum(row["elapsed_s"] for row in record["attempts"])
            record["worker_cpu_s"] = sum(row["cpu_s"] for row in record["attempts"])
            record["elapsed_s"] = time.monotonic() - record["started_monotonic"]
            record["active_workers"] = [
                {
                    "position": row["position"],
                    "slot": slot,
                    "pid": row["process"].pid,
                    "directory": str(row["destination"]),
                }
                for slot, row in active.items()
            ]
            (output / "family-replay.json").write_text(json.dumps(record, indent=2))
            last_receipt = time.monotonic()
        if active:
            time.sleep(poll_seconds)
    if failures:
        raise RuntimeError("; ".join(failures))
    if resource_failures:
        raise ReplayBudgetExceeded(
            resource_failures[0][0], "; ".join(row[1] for row in resource_failures)
        )
    if model_failures:
        raise ModelReplayFailure("; ".join(model_failures))
