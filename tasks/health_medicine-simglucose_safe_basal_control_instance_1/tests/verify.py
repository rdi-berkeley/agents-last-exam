"""Score the submitted controller on the 72 hidden episodes.

The verifier hosts the simulator itself, with SimGlucose's full patient table (assets/
vpatient_params.csv, the one SimGlucose 0.2.11 ships, held-out patients #009 and #010
included; the image's copy has them removed) and the reseeded hidden manifest
(assets/hidden_episode_specs.json). benchmark_core.py, isolated_runner.py, public/ and
scoring_config.yaml are copies of the ones the agent sees in input/; nothing is read from the
solver's input/.

Each episode's controller runs in a non-dumpable process of its own (isolated_runner.py),
which can read only the submission and a copy of the public API, write only its own
per-episode $TMPDIR (0700), and has no network. Episodes run 8 at a time, and each of the 8
workers runs its controllers as an account of its own, controller0 to controller7, so
controllers that run at the same time cannot read each other's /proc environment or memory,
write into each other's $TMPDIR or signal each other. The episodes run in a random order,
drawn anew at each evaluation (the manifest is grouped by patient), so the order in which
controllers start, and with it their PIDs and the time, says nothing about an episode's
patient. Only the observation goes to a controller and only the action comes back; the
metrics, the safety gates and the reward are computed here, in manifest order.

Reward: the mean CGM TIR 70-180 over the 72 episodes when every safety gate in
scoring_config.yaml holds (no catastrophic episode, mean TBR<54 <= 1%, mean TBR<70 <= 4%),
otherwise 0. v1.1 paid mean TIR x (1 - catastrophic share)^1.5 and ignored the gates.

A missing or invalid submission scores 0, as in v1.1. A failure of the runner or of this
script is a verifier error, never a 0.
"""

import os
import secrets
import shutil
import stat
from pathlib import Path

import yaml
from orbit_verify import write

import benchmark_core as bc

BASE = Path("/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base")
SUBMISSION = BASE / "output" / "submission"
HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
# Episodes run at the same time: one per CPU of [verifier.environment].cpus in task.toml.
WORKERS = 8
# One account per worker (the image creates them), so concurrent controllers never share one.
CHILD_USERS = tuple(f"controller{slot}" for slot in range(WORKERS))
EVAL_ROOT = Path("/opt/simglucose-eval")
# Directories every account may write to in this image; the controller accounts must not keep
# anything there from one episode to the next, or pass it to another.
SHARED_WRITABLE = ("/tmp", "/var/tmp", "/run/lock", "/dev/shm", "/dev/mqueue")
PUBLIC_API = ("benchmark_core.py", "isolated_runner.py", "scoring_config.yaml",
              "public/__init__.py", "public/task_api.py")


def _make_readable(root: Path) -> None:
    """Root-owned and world-readable, so the controller accounts can read but not change it."""
    os.chown(root, 0, 0)
    root.chmod(0o755)
    for directory, names, files in os.walk(root):
        for name in names + files:
            path = Path(directory) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                path.unlink()
                continue
            os.chown(path, 0, 0)
            if stat.S_ISDIR(info.st_mode):
                path.chmod(0o755)
            else:
                path.chmod(0o755 if info.st_mode & 0o111 else 0o644)


def _prepare() -> Path:
    for name in SHARED_WRITABLE:
        if os.path.isdir(name):
            os.chmod(name, 0o755)
    _make_readable(SUBMISSION)
    if EVAL_ROOT.exists():
        shutil.rmtree(EVAL_ROOT)
    child_root = EVAL_ROOT / "public_api"
    for name in PUBLIC_API:
        (child_root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / name, child_root / name)
    _make_readable(EVAL_ROOT)
    episodes = EVAL_ROOT / "episodes"
    episodes.mkdir()
    episodes.chmod(0o711)
    return child_root


def main() -> None:
    for path in (SUBMISSION, SUBMISSION / "controller.py", SUBMISSION / "metadata.json"):
        if not path.exists():
            write({"reward": 0.0, "error": f"missing: {path}"})
            return
    try:
        bc.validate_submission_dir(SUBMISSION)
    except (OSError, ValueError, TypeError) as exc:
        write({"reward": 0.0, "error": f"invalid metadata.json: {exc}"})
        return

    child_root = _prepare()
    specs = bc.load_episode_specs(ASSETS / "hidden_episode_specs.json")
    scoring_cfg = yaml.safe_load((HERE / "scoring_config.yaml").read_text())
    order = list(range(len(specs)))
    secrets.SystemRandom().shuffle(order)
    shuffled = bc.run_episodes(
        SUBMISSION, [specs[index] for index in order], jobs=WORKERS,
        patient_params_file=ASSETS / "vpatient_params.csv",
        child_root=child_root, child_cwd=BASE, child_users=CHILD_USERS,
        workdir_root=EVAL_ROOT / "episodes",
    )
    results = [None] * len(specs)
    for position, index in enumerate(order):
        results[index] = shuffled[position]
    summary = bc.aggregate_results(results)
    eligible = bc.eligibility(summary, scoring_cfg)
    failures: dict[str, int] = {}
    for row in results:
        if row.failure_reason:
            kind = row.failure_reason.split(":", 1)[0]
            failures[kind] = failures.get(kind, 0) + 1
    write({
        "reward": bc.reward(summary, scoring_cfg),
        **{key: value for key, value in summary.items() if key != "task_name"},
        "eligible_for_ranking": eligible,
        "failed_gates": bc.failed_gates(summary, scoring_cfg),
        "gates": scoring_cfg["eligibility_gates"],
        "failures": failures,
        "max_step_seconds": max(row.max_step_seconds for row in results),
        "max_startup_seconds": max(row.startup_seconds for row in results),
        "episodes_detail": bc.results_to_jsonable(results),
    })


if __name__ == "__main__":
    main()
