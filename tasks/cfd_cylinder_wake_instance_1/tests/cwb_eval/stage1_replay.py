from pathlib import Path
import shutil

import numpy as np

from cwbench import postproc
from cwbench.config import derived
from cwbench.errors import CandidateDataError

from .common import safe_file


CHANNELS = (("forces", "forces.dat"), ("probes", "U"), ("probes", "p"),
            ("surfacePressure", "p"), ("flowIn", "surfaceFieldValue.dat"),
            ("flowOut", "surfaceFieldValue.dat"))


def stage_raw(first: Path, name: str, target: Path) -> Path:
    for function, field in CHANNELS:
        destination = target / "postProcessing" / function / "0" / field
        destination.parent.mkdir(parents=True, exist_ok=True)
        if function in {"flowIn", "flowOut"}:
            table = postproc.read_table(first / "cases" / name, function, field)
            np.savetxt(destination, table, fmt="%.17g")
        else:
            relative = f"forces/{name}.dat" if function == "forces" else f"probes/{name}_{function}_{field}.dat"
            source = safe_file(first, relative)
            if source is None:
                raise CandidateDataError(f"missing {relative}")
            shutil.copyfile(source, destination)
    return target


def record_end(case: Path, cfg: dict) -> float:
    table = postproc.read_table(case, "forces", "forces.dat")
    physics = derived(cfg)
    if table.shape[1] != 13 or len(table) < 2 or abs(table[0, 0]) > physics["dt"] + 1e-12:
        raise CandidateDataError("force record must start at the initial solver step")
    if np.max(abs(np.diff(table[:, 0]) - physics["dt"])) > 1e-6 * physics["dt"] + 1e-12:
        raise CandidateDataError("invalid force-record cadence")
    return float(table[-1, 0])


def compare_table(actual, replay, scale, dt):
    if actual.shape != replay.shape or len(actual) < 2:
        return False, {"error": "incomplete replay coverage", "submitted_shape": list(actual.shape),
                       "replayed_shape": list(replay.shape)}
    if not np.all(np.isfinite(actual)) or not np.all(np.isfinite(replay)):
        return False, {"error": "nonfinite raw evidence"}
    time_error = float(np.max(abs(actual[:, 0] - replay[:, 0])))
    value_error = float(np.max(abs(actual[:, 1:] - replay[:, 1:]) / np.asarray(scale)))
    passed = time_error <= 1e-6 * dt + 1e-12 and value_error <= 1e-6
    return passed, {"rows": len(actual), "start_s": float(replay[0, 0]), "end_s": float(replay[-1, 0]),
                    "time_error_s": time_error, "scaled_value_error": value_error}


def compare_replay(submitted: Path, run: Path | None, cfg: dict):
    if run is None:
        return False, {"error": "failed native replay"}
    physics = derived(cfg)
    velocity = float(cfg["physics"]["U_ref"])
    diameter = float(cfg["physics"]["D"])
    force_scale = physics["q_ref"] * physics["A_ref"]
    scales = {"forces": [force_scale] * 6 + [force_scale * diameter] * 6,
              "probes/U": velocity, "probes/p": 0.5 * velocity**2,
              "surfacePressure/p": 0.5 * velocity**2,
              "flowIn": velocity * 2 * cfg["geometry"]["far_field_radius"] * physics["span"],
              "flowOut": velocity * 2 * cfg["geometry"]["far_field_radius"] * physics["span"]}
    observations, passed = {}, True
    for function, field in CHANNELS:
        key = function + "/" + field if function in {"probes", "surfacePressure"} else function
        try:
            actual = postproc.read_table(submitted, function, field)
            replay = postproc.read_table(run, function, field)
            if function in {"probes", "surfacePressure"}:
                submitted_probes = postproc.read_probes(submitted, function, field)
                replay_probes = postproc.read_probes(run, function, field)
                order = postproc.probe_order(submitted_probes["points"], replay_probes["points"], 1e-6 * diameter)
                actual_values = submitted_probes["values"][:, order]
                replay_values = replay_probes["values"]
                actual = np.column_stack((submitted_probes["t"], actual_values.reshape(len(actual_values), -1)))
                replay = np.column_stack((replay_probes["t"], replay_values.reshape(len(replay_values), -1)))
            expected = 13 if function == "forces" else 2 if function in {"flowIn", "flowOut"} else replay.shape[1]
            if actual.shape[1] != expected or replay.shape[1] != expected:
                raise CandidateDataError("unexpected raw channel count")
            valid, evidence = compare_table(actual, replay, scales[key], physics["dt"])
        except CandidateDataError as exc:
            valid, evidence = False, {"error": str(exc)}
        observations[key] = {"passed": valid, **evidence}
        passed = passed and valid
    return passed, {"channels": observations}
