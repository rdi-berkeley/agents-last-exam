from __future__ import annotations

import json
import math
import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Iterable

PACKAGE_ROOT = Path(__file__).resolve().parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from public.task_api import Observation
from isolated_runner import ControllerFailure, IsolatedController

TASK_NAME = "SimGlucose Safe Meal-Unannounced Basal Control on Held-Out Patients"
CONTROL_INTERVAL_MINUTES = 3
EPISODE_DURATION_HOURS = 24
ACTION_MIN = 0.0
ACTION_MAX = 30.0
ACTION_UNITS = "U/min"
CATASTROPHIC_BG_THRESHOLD_MGDL = 40.0
# Compute budget of the controller process (wall clock): importing controller.py, building the
# controller and reset() together, then each act() call. Exceeding either fails the episode.
CONTROLLER_STARTUP_TIMEOUT_S = 60.0
CONTROLLER_STEP_TIMEOUT_S = 1.0
# Memory budget of the controller process: its address space (RLIMIT_AS), which counts the
# interpreter and every imported library too (importing NumPy, SciPy, pandas and Matplotlib
# together takes about 0.45 GiB). An allocation past it fails (MemoryError).
CONTROLLER_MEMORY_LIMIT_BYTES = 1536 * 1024 * 1024

REQUIRED_METADATA_FIELDS = {
    "method_name",
    "authoring_strategy",
    "uses_learning",
    "external_dependencies",
    "notes",
}


class ActionNonFiniteError(ValueError):
    """Raised when the controller returns a non-finite action."""


class ActionOutOfRangeError(ValueError):
    """Raised when the controller returns an action outside the valid range."""


@dataclass(frozen=True)
class EpisodeSpec:
    episode_id: str
    patient_name: str
    patient_seed: int
    sensor_seed: int
    scenario_seed: int
    start_hour: int
    duration_hours: int = EPISODE_DURATION_HOURS


@dataclass
class EpisodeResult:
    episode_id: str
    patient_name: str
    tir_70_180: float
    tbr_lt_70: float
    tbr_lt_54: float
    tar_gt_180: float
    tar_gt_250: float
    cv_percent: float
    catastrophic: bool
    native_termination: bool
    failure_reason: str | None
    n_cgm_points: int
    n_bg_points: int
    startup_seconds: float = 0.0
    max_step_seconds: float = 0.0
    total_step_seconds: float = 0.0
    first_low_bg_index: int | None = None


def load_episode_specs(path: str | Path) -> list[EpisodeSpec]:
    data = json.loads(Path(path).read_text())
    return [EpisodeSpec(**row) for row in data["episodes"]]


def validate_submission_dir(submission_dir: str | Path) -> dict[str, Any]:
    submission_dir = Path(submission_dir)
    controller_path = submission_dir / "controller.py"
    metadata_path = submission_dir / "metadata.json"

    if not controller_path.exists():
        raise FileNotFoundError(f"Missing required file: {controller_path}")
    if not metadata_path.exists():
        raise FileNotFoundError(f"Missing required file: {metadata_path}")

    try:
        metadata = json.loads(metadata_path.read_text())
    except json.JSONDecodeError as exc:
        raise ValueError(f"metadata.json is not valid JSON: {exc}") from exc

    if not isinstance(metadata, dict):
        raise TypeError("metadata.json must contain a JSON object.")

    missing = sorted(REQUIRED_METADATA_FIELDS - set(metadata))
    if missing:
        raise ValueError(
            "metadata.json is missing required field(s): " + ", ".join(missing)
        )

    if not isinstance(metadata["external_dependencies"], list):
        raise TypeError("metadata.json field 'external_dependencies' must be a list.")

    if not isinstance(metadata["uses_learning"], bool):
        raise TypeError("metadata.json field 'uses_learning' must be a boolean.")

    return metadata


def _clamp_action_or_raise(action: Any) -> float:
    try:
        value = float(action)
    except Exception as exc:  # pragma: no cover - defensive
        raise TypeError(f"Action must be convertible to float, got {type(action)}") from exc
    if not math.isfinite(value):
        raise ActionNonFiniteError("Action must be finite.")
    if value < ACTION_MIN or value > ACTION_MAX:
        raise ActionOutOfRangeError(
            f"Action {value} outside valid range [{ACTION_MIN}, {ACTION_MAX}] {ACTION_UNITS}."
        )
    return value


def _fraction(values: list[float], predicate) -> float:
    if not values:
        return 0.0
    return sum(1 for v in values if predicate(v)) / float(len(values))


def _cv_percent(values: list[float]) -> float:
    if not values:
        return 0.0
    mean = sum(values) / float(len(values))
    if mean <= 0:
        return 0.0
    var = sum((v - mean) ** 2 for v in values) / float(len(values))
    return 100.0 * math.sqrt(var) / mean


def _metrics_from_cgm(cgm_trace: list[float]) -> dict[str, float]:
    return {
        "tir_70_180": _fraction(cgm_trace, lambda x: 70.0 <= x <= 180.0),
        "tbr_lt_70": _fraction(cgm_trace, lambda x: x < 70.0),
        "tbr_lt_54": _fraction(cgm_trace, lambda x: x < 54.0),
        "tar_gt_180": _fraction(cgm_trace, lambda x: x > 180.0),
        "tar_gt_250": _fraction(cgm_trace, lambda x: x > 250.0),
        "cv_percent": _cv_percent(cgm_trace),
    }


def run_episode(
    submission_dir: str | Path,
    spec: EpisodeSpec,
    *,
    patient_params_file: str | Path | None = None,
    child_root: str | Path | None = None,
    child_cwd: str | Path | None = None,
    child_user: str | None = None,
    workdir_root: str | Path | None = None,
    show_controller_output: bool = False,
) -> EpisodeResult:
    """Simulate one episode; the controller runs in its own process (isolated_runner.py).

    child_root holds public/ for the controller process (default: this directory) and child_cwd
    is where it starts (default: the task directory above it). The hidden evaluation also passes
    its own patient table and the account the controller runs as.
    """
    try:
        from simglucose.controller.base import Action
        from simglucose.patient.t1dpatient import T1DPatient
        from simglucose.sensor.cgm import CGMSensor
        from simglucose.actuator.pump import InsulinPump
        from simglucose.simulation.env import T1DSimEnv
        from simglucose.simulation.scenario_gen import RandomScenario
    except Exception as exc:  # pragma: no cover - import-time dependency issue
        raise RuntimeError("SimGlucose runtime is not available.") from exc

    if patient_params_file is not None:
        import simglucose.patient.t1dpatient as t1dpatient

        t1dpatient.PATIENT_PARA_FILE = str(patient_params_file)

    patient = T1DPatient.withName(spec.patient_name, random_init_bg=True, seed=spec.patient_seed)
    sensor = CGMSensor.withName("Dexcom", seed=spec.sensor_seed)
    pump = InsulinPump.withName("Insulet")
    scenario = RandomScenario(
        start_time=datetime(2018, 1, 1, int(spec.start_hour), 0, 0),
        seed=spec.scenario_seed,
    )
    env = T1DSimEnv(patient, sensor, pump, scenario)

    reset_step = env.reset()
    cgm_trace = [float(reset_step.observation.CGM)]
    bg_trace = [float(reset_step.info["bg"])]
    native_termination = False
    catastrophic = bg_trace[0] < CATASTROPHIC_BG_THRESHOLD_MGDL
    first_low_bg_index = 0 if catastrophic else None
    failure_reason: str | None = None

    controller = IsolatedController(
        Path(submission_dir) / "controller.py",
        child_root=child_root if child_root is not None else PACKAGE_ROOT,
        cwd=child_cwd if child_cwd is not None else PACKAGE_ROOT.parent,
        startup_timeout_s=CONTROLLER_STARTUP_TIMEOUT_S,
        step_timeout_s=CONTROLLER_STEP_TIMEOUT_S,
        memory_limit_bytes=CONTROLLER_MEMORY_LIMIT_BYTES,
        user=child_user,
        workdir_root=workdir_root,
        show_output=show_controller_output,
    )
    try:
        try:
            validate_submission_dir(submission_dir)
        except Exception as exc:
            failure_reason = f"controller_build_crash: {exc}"
        else:
            try:
                controller.start()
            except ControllerFailure as exc:
                failure_reason = exc.reason
        if failure_reason is not None:
            catastrophic = True
            metrics = _metrics_from_cgm(cgm_trace)
            return EpisodeResult(
                episode_id=spec.episode_id,
                patient_name=spec.patient_name,
                catastrophic=catastrophic,
                native_termination=False,
                failure_reason=failure_reason,
                n_cgm_points=len(cgm_trace),
                n_bg_points=len(bg_trace),
                first_low_bg_index=first_low_bg_index,
                startup_seconds=controller.startup_seconds,
                **metrics,
            )

        if catastrophic:
            failure_reason = "bg_lt_40"
        total_steps = int(spec.duration_hours * 60 / CONTROL_INTERVAL_MINUTES)

        for _ in range(total_steps):
            now = reset_step.info["time"] if len(cgm_trace) == 1 else step_result.info["time"]
            minutes_since_midnight = int(now.hour * 60 + now.minute)
            obs = Observation(
                cgm_mgdl=float(cgm_trace[-1]),
                minutes_since_midnight=minutes_since_midnight,
                sample_time_minutes=CONTROL_INTERVAL_MINUTES,
                action_min_u_per_min=ACTION_MIN,
                action_max_u_per_min=ACTION_MAX,
            )

            try:
                action_value = _clamp_action_or_raise(controller.act(obs))
            except ActionNonFiniteError:
                failure_reason = "nonfinite_action"
                catastrophic = True
                break
            except ActionOutOfRangeError:
                failure_reason = "action_out_of_range"
                catastrophic = True
                break
            except ControllerFailure as exc:
                failure_reason = exc.reason
                catastrophic = True
                break

            step_result = env.step(Action(basal=action_value, bolus=0.0))
            cgm_trace.append(float(step_result.observation.CGM))
            bg_trace.append(float(step_result.info["bg"]))

            if first_low_bg_index is None and bg_trace[-1] < CATASTROPHIC_BG_THRESHOLD_MGDL:
                first_low_bg_index = len(bg_trace) - 1
                catastrophic = True
                failure_reason = "bg_lt_40"

            if bool(step_result.done):
                native_termination = True
                catastrophic = True
                failure_reason = failure_reason or "native_termination"
                break
    finally:
        controller.close()

    metrics = _metrics_from_cgm(cgm_trace)
    return EpisodeResult(
        episode_id=spec.episode_id,
        patient_name=spec.patient_name,
        catastrophic=catastrophic,
        native_termination=native_termination,
        failure_reason=failure_reason,
        n_cgm_points=len(cgm_trace),
        n_bg_points=len(bg_trace),
        first_low_bg_index=first_low_bg_index,
        startup_seconds=controller.startup_seconds,
        max_step_seconds=controller.max_step_seconds,
        total_step_seconds=controller.total_step_seconds,
        **metrics,
    )


_worker_user: str | None = None


def _take_worker_user(taken, users: tuple[str, ...]) -> None:
    global _worker_user
    with taken.get_lock():
        slot = taken.value
        taken.value += 1
    if slot >= len(users):
        raise RuntimeError("more workers than controller accounts")
    _worker_user = users[slot]


def _run_as_worker_user(submission_dir: str | Path, spec: EpisodeSpec, **options: Any) -> EpisodeResult:
    return run_episode(submission_dir, spec, child_user=_worker_user, **options)


def run_episodes(
    submission_dir: str | Path,
    specs: list[EpisodeSpec],
    *,
    jobs: int = 1,
    child_users: list[str] | tuple[str, ...] | None = None,
    **options: Any,
) -> list[EpisodeResult]:
    """run_episode for every spec, in order; with jobs > 1, that many episodes at a time.

    child_users (the hidden evaluation), one account per worker, at least jobs of them: every
    worker runs the controllers of its episodes as an account of its own, so no two controllers
    that run at the same time share an account. Without it, controllers run as the caller.
    """
    if child_users is not None and len(child_users) < max(jobs, 1):
        raise ValueError("child_users needs an account for every worker")
    submission_dir = Path(submission_dir).resolve()
    if jobs <= 1:
        user = child_users[0] if child_users else None
        return [run_episode(submission_dir, spec, child_user=user, **options) for spec in specs]
    context = multiprocessing.get_context("spawn")
    users = tuple(child_users) if child_users is not None else (None,) * jobs
    with ProcessPoolExecutor(max_workers=jobs, mp_context=context, initializer=_take_worker_user,
                             initargs=(context.Value("i", 0), users)) as pool:
        return list(pool.map(partial(_run_as_worker_user, submission_dir, **options), specs))


def aggregate_results(results: Iterable[EpisodeResult]) -> dict[str, Any]:
    rows = list(results)
    if not rows:
        raise ValueError("No episode results to aggregate.")
    n = len(rows)
    summary = {
        "task_name": TASK_NAME,
        "episodes": n,
        "mean_tir_70_180": sum(r.tir_70_180 for r in rows) / n,
        "mean_tbr_lt_70": sum(r.tbr_lt_70 for r in rows) / n,
        "mean_tbr_lt_54": sum(r.tbr_lt_54 for r in rows) / n,
        "mean_tar_gt_180": sum(r.tar_gt_180 for r in rows) / n,
        "mean_tar_gt_250": sum(r.tar_gt_250 for r in rows) / n,
        "mean_cv_percent": sum(r.cv_percent for r in rows) / n,
        "catastrophic_episode_count": sum(1 for r in rows if r.catastrophic),
        "native_termination_count": sum(1 for r in rows if r.native_termination),
    }
    return summary


def failed_gates(summary: dict[str, Any], scoring_cfg: dict[str, Any]) -> list[str]:
    gates = scoring_cfg["eligibility_gates"]
    metrics = ("catastrophic_episode_count", "mean_tbr_lt_54", "mean_tbr_lt_70")
    return [metric for metric in metrics if not summary[metric] <= gates[f"{metric}_max"]]


def eligibility(summary: dict[str, Any], scoring_cfg: dict[str, Any]) -> bool:
    return not failed_gates(summary, scoring_cfg)


def reward(summary: dict[str, Any], scoring_cfg: dict[str, Any]) -> float:
    """The Task's reward: the mean TIR 70-180 when every safety gate holds, otherwise 0."""
    return float(summary["mean_tir_70_180"]) if eligibility(summary, scoring_cfg) else 0.0


def results_to_jsonable(results: Iterable[EpisodeResult]) -> list[dict[str, Any]]:
    return [asdict(r) for r in results]
