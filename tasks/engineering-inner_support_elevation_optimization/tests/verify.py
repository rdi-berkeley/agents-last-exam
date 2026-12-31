"""Separate verifier for engineering/inner_support_elevation_optimization.

It runs in a fresh container of the Task image that holds only the declared artifacts (restored to
their paths under output/), never the agent's processes or restart checkpoints. As in v1.1:

1. The numerical answer must be valid and the family must pass the
   admissibility preflight (model_definition.md), or the score is 0 (isa/evaluate.py check).
2. The evaluator replays the submitted family itself with Kratos 10.4.3: the common Stage 7
   prefix once, then the five case suffixes in parallel, one CPU and 4 GiB per worker, 24 GiB in
   all, swapped memory included, 6600 s of wall time, up to 1000 nonlinear iterations per step
   (isa/scripts/native_replay_family.py). Exceeding the time or a confirmed
   worker memory cap scores 0; so does a failure of the family itself (a nonconverged step, K0
   drift, a failed native state audit or monitor extraction). Faults of the evaluator are
   checked before the replay starts and raise, so they never become a score.
3. Compare the answer, summary, raw tables, native fields, images and memo with that replay.
   Missing monitor evidence affects the corresponding responses and dependent claims.
4. The run's LLM Judge reviews each figure and the memo that passed v1.1's proxies against the
   replayed maxima (isa/presentation.py); the images (0.10) and memo (0.06) components count
   only what it approves. A Judge failure fails verification.

Every step that reads the submission runs as an unprivileged account under
/opt/ale-kratos/bin/python. This process starts it, samples its memory and kills it when it
passes its memory cap or time limit (isa/scripts/process_limits.py: a container has no cgroup of
its own to set limits on); beyond that it only calls the Judge and writes the result.
"""

import json
import os
import pwd
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from orbit_verify import judge, write

STAGE = Path(__file__).resolve().parent
sys.path.insert(0, str(STAGE / "isa" / "scripts"))
sys.path.insert(0, str(STAGE / "isa"))
import presentation  # noqa: E402  (standard library only)
import scoring  # noqa: E402  (numpy and Pillow are imported only by the steps that need them)
from native_resources import (  # noqa: E402  (standard library only)
    COORDINATOR_MEMORY_MIB,
    REPLAY_MAX_ITERATIONS,
    REPLAY_SECONDS,
    REPLAY_WORKERS,
    WORKER_MEMORY_MIB,
    replay_resources,
)
from process_limits import (  # noqa: E402  (standard library only)
    SAMPLE_SECONDS,
    ProcessMeter,
    memory_of,
    process_status,
)

OUTPUT = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/output")
MODEL = "model_family_support_position"
CASES = tuple(f"pos_{position}m" for position in range(5))
ROOT_FILES = (
    "answer.json",
    "case_summary.csv",
    "support_position_engineering_memo.md",
    "pos_0m_output_view.png",
    "pos_2m_output_view.png",
    "pos_4m_output_view.png",
    "settlement_vs_support_position.png",
    "lateral_disp_vs_support_position.png",
)
FAMILY_FILES = ("family.json", "model.mdpa", "Materials.json")
CASE_FILES = (
    "crown_geometry.json",
    "receipt.json",
    "stage_1_k0_equilibrium_hold.npz",
    "native_model.mdpa",
    "native_nodal_fields.tsv",
    "monitoring.csv",
    "monitoring.tsv",
    "independent_monitors.json",
)
KRATOS = "/opt/ale-kratos/bin/python"
ACCOUNT = "isareplay"
REPLAY_MEMORY_MIB = REPLAY_WORKERS * WORKER_MEMORY_MIB + COORDINATOR_MEMORY_MIB
DISK_RESERVE_BYTES = 12 * 1024**3
THREADS = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}


class EvaluatorFault(RuntimeError):
    """The evaluator could not establish a score; never the submission's fault."""


def llm_judge(name, prompt, schema, files):
    return judge("llm", name, prompt=prompt, output_schema=schema, files=[str(path) for path in files])


@dataclass
class Step:
    """How a confined step ended. ``exceeded`` is "timeout" or "memory" when it was killed for it."""
    returncode: int
    exceeded: str | None
    peak_memory_bytes: int
    elapsed_s: float
    output: str

    @property
    def failed(self):
        return bool(self.returncode or self.exceeded)


def confined(work, label, argv, *, memory, runtime, own_memory=None):
    """Run one step as the replay account within ``memory`` MiB for all its processes together,
    ``own_memory`` MiB for the first of them alone, and ``runtime`` seconds. Nothing of the
    account is left running when this returns."""
    uid = pwd.getpwnam(ACCOUNT).pw_uid
    log = work / f"{label}.log"  # root's: the step only inherits the open file
    # The step is what the kernel should kill first if the container ever runs out of memory.
    command = ["choom", "-n", "1000", "--", "setpriv", f"--reuid={ACCOUNT}", f"--regid={ACCOUNT}",
               "--clear-groups", "--no-new-privs", "--", "prlimit", "--core=0:0", "--", *argv]
    environment = {**THREADS, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
                   "HOME": str(work / "run"), "PYTHONDONTWRITEBYTECODE": "1"}
    meter = ProcessMeter(uid=uid)
    meter.kill()
    exceeded = None
    started = time.monotonic()
    with log.open("wb") as stream:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
            cwd=work / "isa" / "scripts", env=environment, start_new_session=True,
        )
    try:
        while process.poll() is None:
            meter.sample()
            own = memory_of(process_status(process.pid) or {})[1] if own_memory else 0
            if meter.peak_bytes > memory * 1024**2 or own > (own_memory or 0) * 1024**2:
                exceeded = "memory"
            elif time.monotonic() - started > runtime:
                exceeded = "timeout"
            if exceeded:
                break
            time.sleep(SAMPLE_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()  # also when it has not become the replay account yet
        meter.kill()
        process.wait()
    return Step(process.returncode, exceeded, meter.peak_bytes, time.monotonic() - started,
                log.read_text(errors="replace"))


def prepare(work):
    """The evaluator code (root-owned, read-only to the account) and a copy of the declared
    artifacts: regular files only, never links."""
    work.mkdir(parents=True, mode=0o755)
    shutil.copytree(STAGE / "isa", work / "isa", ignore=shutil.ignore_patterns("__pycache__"))
    # The scripts read v1.1's benchmark facts and source manifest from ../assets (tests/assets).
    (work / "isa" / "assets").mkdir()
    for name in ("benchmark.json", "source_manifest.json"):
        shutil.copyfile(STAGE / "assets" / name, work / "isa" / "assets" / name)
    submission = work / "submission"
    names = [*ROOT_FILES, *(f"{MODEL}/{name}" for name in FAMILY_FILES)]
    names += [
        f"{MODEL}/{folder}{case}/{name}"
        for folder in ("results/", "")
        for case in CASES
        for name in CASE_FILES
    ]
    for name in names:
        source = OUTPUT / name
        if any(part.is_symlink() for part in (source, *source.parents)) or not source.is_file():
            continue
        target = submission / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    submission.mkdir(exist_ok=True)
    for path in [work, *work.rglob("*")]:
        os.chown(path, 0, 0)
        path.chmod(0o755 if path.is_dir() else 0o644)
    (work / "run").mkdir(mode=0o700)
    shutil.chown(work / "run", ACCOUNT, ACCOUNT)
    return submission


def probe(work):
    """Evaluator faults are found here, before the replay, and raise."""
    usage = shutil.disk_usage(work)
    if usage.free < DISK_RESERVE_BYTES:
        raise EvaluatorFault(f"Only {usage.free} bytes free for the replay")
    try:
        resources = replay_resources()
    except ValueError as error:
        raise EvaluatorFault(str(error)) from error
    step = confined(work, "probe", [KRATOS, "-s", str(work / "isa" / "probe.py")],
                    memory=REPLAY_MEMORY_MIB, runtime=300)
    if step.failed:
        raise EvaluatorFault(f"Infrastructure probe failed ({step.exceeded}): {step.output[-3000:]}")
    # Kratos prints its banner and "Deregistering ..." lines around the probe's own JSON line.
    lines = [line for line in step.output.splitlines() if line.startswith("{")]
    if not lines:
        raise EvaluatorFault(f"Infrastructure probe printed no record: {step.output[-2000:]}")
    return {**json.loads(lines[-1]), **resources}


def replay(work, review_path, submission):
    """The family replay with the published resources; returns (record, step)."""
    output = work / "run" / "replay"
    step = confined(
        work, "replay",
        [KRATOS, "-s", "-u", str(work / "isa" / "scripts" / "native_replay_family.py"),
         str(submission / MODEL), str(output), str(review_path),
         "--total-seconds", str(REPLAY_SECONDS), "--max-iterations", str(REPLAY_MAX_ITERATIONS)],
        memory=REPLAY_MEMORY_MIB, own_memory=COORDINATOR_MEMORY_MIB, runtime=REPLAY_SECONDS + 30,
    )
    try:
        record = json.loads((output / "family-replay.json").read_text())
    except (OSError, ValueError) as error:
        raise EvaluatorFault(
            f"Replay left no terminal record ({step.returncode}, {step.exceeded}): {step.output[-3000:]}"
        ) from error
    return record, step


def compact_replay(record, step):
    return {
        "completed": record.get("completed"),
        "failure_kind": record.get("failure_kind"),
        "exhausted_resource": record.get("exhausted_resource"),
        "error": record.get("error"),
        "elapsed_s": record.get("elapsed_s"),
        "runtime_budget_s": record.get("runtime_budget_s"),
        "native_compute_s": record.get("native_compute_s"),
        "worker_cpu_s": record.get("worker_cpu_s"),
        "resources": record.get("resources"),
        "attempts": [
            {
                key: row.get(key)
                for key in ("position", "scope", "native_exit_code", "worker_exit_code", "elapsed_s",
                            "slot", "cpu_s", "peak_memory_bytes", "memory_limit_bytes", "oom_kills",
                            "coordinator_timeout")
            }
            for row in record.get("attempts", [])
        ],
        "cases": {
            case: {
                key: row.get("extraction", {}).get(key)
                for key in ("max_settlement_mm", "max_disp_mm", "station_count", "profile_rows")
            }
            for case, row in record.get("cases", {}).items()
        },
        "process": {
            "exit_code": step.returncode,
            "exceeded": step.exceeded,
            "peak_memory_bytes": step.peak_memory_bytes,
            "wall_s": step.elapsed_s,
        },
    }


def replay_zero(record, step):
    """The zero a failed replay earns, or None when the evaluator must raise instead."""
    if step.exceeded or step.returncode < 0 or record.get("completed"):
        return None
    kind = record.get("failure_kind")
    if kind == "resource_exhausted" and record.get("runtime_budget_s") == REPLAY_SECONDS:
        exhausted = record.get("exhausted_resource")
        confirmed = (exhausted == "wall_time" and record.get("elapsed_s", 0) >= REPLAY_SECONDS) or (
            exhausted == "worker_memory"
            and any(
                row.get("oom_kills", 0) > 0
                and row.get("memory_limit_bytes") == WORKER_MEMORY_MIB * 1024**2
                for row in record.get("attempts", [])
            )
        )
        if confirmed:
            return "resource_budget_exceeded"
    if kind == "model_failure":
        return "model_replay_failure"
    return None


def verify():
    work = Path("/var/lib/isa-verify") / uuid.uuid4().hex[:12]
    started = time.monotonic()
    submission = prepare(work)
    environment = probe(work)
    check_path = work / "run" / "check.json"
    step = confined(
        work, "check",
        [KRATOS, "-s", str(work / "isa" / "evaluate.py"), "check", str(submission), str(check_path)],
        memory=8192, runtime=900,
    )
    if step.failed:
        if step.exceeded:
            # 8 GiB and 900 s for the preflight alone; the replay gives each worker 4 GiB.
            return {"reward": 0.0, "evaluation_status": "source_review_resources_exceeded",
                    "exceeded": step.exceeded}
        raise EvaluatorFault(f"Submission check failed ({step.returncode}): {step.output[-3000:]}")
    check = json.loads(check_path.read_text())
    if check["status"] == "zero":
        return {"reward": 0.0, "evaluation_status": check.pop("reason"), **check}
    review_path = work / "review.json"
    review_path.write_text(json.dumps(check["review"], indent=2))
    review_path.chmod(0o644)
    record, step = replay(work, review_path, submission)
    summary = compact_replay(record, step)
    if not record.get("completed") or step.failed:
        outcome = replay_zero(record, step)
        if outcome is None:
            raise EvaluatorFault(f"Native replay incomplete: {json.dumps(summary)[-4000:]}")
        return {"reward": 0.0, "evaluation_status": outcome, "replay": summary,
                "review_geometry": check["review"].get("geometry")}
    delivery_path = work / "run" / "native-delivery.json"
    step = confined(
        work, "delivery",
        [KRATOS, "-s", str(work / "isa" / "scripts" / "native_verify_delivery.py"),
         str(submission / MODEL), str(work / "run" / "replay" / "family-replay.json"),
         str(review_path), str(delivery_path)],
        memory=WORKER_MEMORY_MIB, runtime=900,
    )
    if step.failed:
        if not step.exceeded:
            raise EvaluatorFault(f"Delivered-field reader failed ({step.returncode}): {step.output[-3000:]}")
        # Delivered native fields too large to read within a worker's resources are unreadable.
        delivery_path.write_text(json.dumps({"cases": {
            case: {"native_result_read": False, "error": f"reader exceeded its {step.exceeded} limit"} for case in CASES
        }}))
        shutil.chown(delivery_path, ACCOUNT, ACCOUNT)
    score_path = work / "run" / "score.json"
    step = confined(
        work, "score",
        [KRATOS, "-s", str(work / "isa" / "evaluate.py"), "score", str(submission),
         str(work / "run" / "replay" / "family-replay.json"), str(delivery_path), str(score_path)],
        memory=WORKER_MEMORY_MIB, runtime=600,
    )
    if step.failed:
        raise EvaluatorFault(
            f"Scoring failed ({step.returncode}, {step.exceeded}): {step.output[-3000:]}"
        )
    record_score = json.loads(score_path.read_text())
    judged = None
    if "engineering_components" in record_score:
        path = submission / "support_position_engineering_memo.md"
        memo = path.read_bytes() if path.is_file() else b''
        record_score["utilities"] = presentation.utility_evidence(
            OUTPUT / MODEL, record_score["presentation_checks"].get("rerun_text")
        )
        verdicts = presentation.review(record_score, work / "run", memo, llm_judge)
        figures, memo_checks = presentation.judged_checks(record_score, verdicts)
        record_score = scoring.judged_score(record_score, figures, memo_checks)
        judged = {"images": figures, "memo": memo_checks, "judge": verdicts,
                  "utilities": record_score["utilities"]}
    reward = min(1.0, max(0.0, float(record_score["score"])))
    return {
        "reward": reward,
        "evaluation_status": "scored",
        "score_unrounded": record_score["score"],
        "reason": record_score.get("reason"),
        "numeric_subscore": record_score.get("numeric_subscore"),
        "engineering_components": record_score.get("engineering_components"),
        "failed_fields": sorted(
            name for name, row in record_score.get("fields", {}).items() if not row["passed"]
        ),
        "csv_consistent_with_answer": record_score.get("csv_consistent_with_answer"),
        "delivery_findings": record_score.get("delivery_checks", {}).get("findings"),
        'saved_cases': record_score.get('delivery_checks', {}).get('saved_cases'),
        'comparison_checks': record_score.get('comparison_checks'),
        "images_fraction": (
            sum(judged["images"].values()) / len(judged["images"]) if judged else 0.0
        ),
        "memo_fraction": sum(judged["memo"].values()) / len(judged["memo"]) if judged else 0.0,
        "presentation": judged,
        "presentation_proxies": {
            key: record_score.get("presentation_checks", {}).get(key) for key in ("images", "memo")
        },
        "replay_reference": record_score.get("reference"),
        "replay_minima": record_score.get("equal_native_minima"),
        "replay": summary,
        "environment": environment,
        "verifier_elapsed_s": time.monotonic() - started,
    }


# A JSON round trip turns tuples into lists, which orbit_verify requires.
write(json.loads(json.dumps(verify())))
