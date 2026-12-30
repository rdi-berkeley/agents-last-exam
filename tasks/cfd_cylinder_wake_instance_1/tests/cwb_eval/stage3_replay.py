from pathlib import Path

import numpy as np

from cwbench.config import derived

from .common import load_csv, num


FORCE_FIELDS = ("t_star", "t_s", "Cd", "Cl", "Mz_Nm", "alpha", "omega_rad_s", "P_act_W")
ACTION_FIELDS = ("t_star", "t", "k", "alpha_applied", "alpha_cmd_raw", "alpha_cmd",
                 "violation_bound", "violation_rate")


def table(rows, fields):
    values = [[num(row.get(field)) for field in fields] for row in rows]
    if not values or any(value is None for row in values for value in row):
        return None
    result = np.asarray(values, dtype=float)
    return result[np.argsort(result[:, 0], kind="stable")]


def compare_history(rows, native_rows, fields, cfg, baseline):
    native = table(native_rows, fields)
    if native is None or len(native) < 2 or np.any(np.diff(native[:, 0]) <= 0):
        raise RuntimeError("completed native Stage 3 run has invalid chronological evidence")
    actual = table(rows, fields)
    omitted_boundary = None
    if actual is not None and len(actual) == len(native) - 1:
        aligned = native[1:] if fields == FORCE_FIELDS else native[:-1]
        if np.max(np.abs(actual[:, 0] - aligned[:, 0])) <= 2e-6:
            native = aligned
            omitted_boundary = "initial snapshot force" if fields == FORCE_FIELDS else "terminal unused command"
    if actual is None or actual.shape != native.shape:
        return {"passed": False, "error": "missing, nonfinite or incomplete chronological evidence",
                "submitted_rows": len(rows), "native_rows": len(native)}
    physics = derived(cfg)
    alpha_scale = cfg["control"]["alpha_max"]
    moment_scale = physics["q_ref"] * physics["A_ref"] * cfg["physics"]["D"]
    power_scale = physics["q_ref"] * physics["A_ref"] * cfg["physics"]["U_ref"]
    evidence = {}
    for column, field in enumerate(fields):
        values = native[:, column]
        rms = float(np.sqrt(np.mean(values**2)))
        if field == "t_star":
            tolerance = 2e-6
        elif field in {"t", "t_s"}:
            tolerance = 2e-8
        elif field in {"k", "violation_bound", "violation_rate"}:
            tolerance = 0.0
        elif field == "Cd":
            tolerance = 0.002 * abs(baseline["Cd_mean"])
        elif field == "Cl":
            tolerance = 0.02 * rms + 0.001
        elif field == "Mz_Nm":
            tolerance = 0.02 * rms + 1e-6 * moment_scale
        elif field == "P_act_W":
            tolerance = 0.05 * rms + 1e-5 * power_scale
        elif field == "omega_rad_s":
            tolerance = 0.02 * rms + 1e-6 * alpha_scale * physics["omega_per_alpha"]
        else:
            tolerance = 0.02 * rms + 1e-6 * alpha_scale
        error = float(np.max(np.abs(actual[:, column] - values)))
        evidence[field] = {"passed": error <= tolerance, "max_absolute_error": error,
                           "tolerance": tolerance}
    return {"passed": all(item["passed"] for item in evidence.values()), "rows": len(native),
            "omitted_boundary": omitted_boundary,
            "start_t_star": float(native[0, 0]), "end_t_star": float(native[-1, 0]), "fields": evidence}


def authenticate_history(forces, actions, run, cfg, baseline):
    if not run or run.get("host", {}).get("status") != "complete":
        return {"passed": False, "error": "no completed independent controller/CFD replay"}
    case = Path(run["case"])
    force_check = compare_history(forces, load_csv(case, "forces_and_power.csv") or [],
                                  FORCE_FIELDS, cfg, baseline)
    action_check = compare_history(actions, load_csv(case, "actions.csv") or [],
                                   ACTION_FIELDS, cfg, baseline)
    return {"passed": force_check["passed"] and action_check["passed"],
            "forces": force_check, "actions": action_check}
