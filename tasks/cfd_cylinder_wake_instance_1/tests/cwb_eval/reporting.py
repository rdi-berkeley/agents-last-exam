import copy
import math
import numpy as np

from cwbench.config import derived
from cwbench.stage3 import timing

from .common import load_csv, load_json, num, rel_err
from .stage3_replay import authenticate_history


SCENARIOS = ("D1", "D2", "D3", "D1_L2")
METRICS = ("Cd_mean", "Cl_mean", "Cl_rms", "CP_act", "alpha_sq_mean", "J", "improvement")
REPORT_CHECKS = ("window", "level", "baseline", *METRICS, "feasible")


def near(value, expected, tolerance):
    actual = num(value)
    return not isinstance(value, bool) and actual is not None and math.isfinite(expected) and \
        math.isfinite(tolerance) and abs(actual - expected) <= tolerance


def numeric_rows(rows, fields):
    values = [[num(row.get(field)) for field in fields] for row in rows]
    if not values or any(value is None for row in values for value in row):
        return None
    return np.asarray(values, dtype=float)


def scenario_report(reported, forces, actions, cfg, scenario, baseline):
    level = "L2" if scenario == "D1_L2" else "L1"
    local = copy.deepcopy(cfg)
    local["mesh"]["level"] = level
    settings = cfg["stage3"]
    protocol = timing(local, settings["dev_scenarios"][scenario.split("_")[0]])
    physics = derived(local)
    start, end = protocol["t_snap_star"], protocol["t_end_star"]
    lower, upper = protocol["window_star"]
    period = cfg["control"]["period_s"] / physics["t_ref"]
    delta = physics["dt_star"]
    checks = {name: False for name in (*REPORT_CHECKS, "actions", "power", "sampling", "metrics")}
    expected = {"window_t_star": [lower, upper], "level": level}
    reported = reported if isinstance(reported, dict) else {}
    checks["level"] = reported.get("level") == level
    checks["metrics"] = all(not isinstance(reported.get(field), bool) and num(reported.get(field)) is not None
                            for field in METRICS) and \
        isinstance(reported.get("feasible"), bool) and isinstance(reported.get("baseline"), dict)
    checks["baseline"] = all(rel_err(num(reported.get("baseline", {}).get(field)), baseline[field]) <= tolerance
                             for field, tolerance in (("Cd_mean", .005), ("Cl_rms", .02))) \
        if isinstance(reported.get("baseline"), dict) else False
    force_data = numeric_rows(forces, ("t_star", "t_s", "Cd", "Cl", "Mz_Nm", "alpha", "omega_rad_s", "P_act_W"))
    action_data = numeric_rows(actions, ("t_star", "t", "alpha_applied", "alpha_cmd_raw", "alpha_cmd",
                                        "violation_bound", "violation_rate"))
    if force_data is None:
        return {"checks": checks, "expected": expected}
    if action_data is None:
        action_data = np.empty((0, 7))
    force_data = force_data[np.argsort(force_data[:, 0], kind="stable")]
    action_data = action_data[np.argsort(action_data[:, 0], kind="stable")]
    force_times, action_times = force_data[:, 0], action_data[:, 0]
    force_sampling = len(forces) > 1 and np.all(np.abs(np.diff(force_times) - delta) <= 2e-6) and \
        start - 2e-6 <= force_times[0] <= start + delta + 2e-6 and abs(force_times[-1] - end) <= 2e-6
    action_sampling = len(action_data) > 1 and np.all(np.abs(np.diff(action_times) - period) <= 2e-6) and \
        abs(action_times[0] - start) <= 2e-6 and end - period - 2e-6 <= action_times[-1] <= end + 2e-6
    checks["sampling"] = bool(force_sampling and action_sampling and
                              np.all(np.abs(force_times - force_data[:, 1] / physics["t_ref"]) <= 2e-6) and
                              np.all(np.abs(action_times - action_data[:, 1] / physics["t_ref"]) <= 2e-6))
    applied, raw, command = action_data[:, 2], action_data[:, 3], action_data[:, 4]
    bound = cfg["control"]["alpha_max"]
    step = cfg["control"]["rate_max"] * period
    bounded = np.clip(raw, -bound, bound)
    expected_bound = np.abs(raw) > bound + 1e-12
    expected_rate = np.abs(bounded - applied) > step + 1e-12
    clipped = np.clip(bounded, applied - step, applied + step)
    force_alpha = np.interp(force_times, np.append(action_times, action_times[-1] + period),
                            np.append(applied, command[-1])) if len(action_data) else np.full(len(forces), np.nan)
    checks["actions"] = bool(action_sampling and
                             np.all(np.abs(command - clipped) <= 1e-6) and
                             np.all(action_data[:, 5] == expected_bound) and
                             np.all(action_data[:, 6] == expected_rate) and
                             abs(applied[0]) <= 1e-6 and
                             np.all(np.abs(applied[1:] - command[:-1]) <= 1e-6) and
                             np.all(np.abs(applied) <= bound + 1e-6) and
                             np.all(np.abs(force_data[:, 5] - force_alpha) <= 1e-6))
    actuator_feasible = bool(action_sampling and not np.any(expected_bound | expected_rate) and
                             np.all(np.abs(command) <= bound + 1e-6) and
                             np.all(np.abs(command - applied) <= step + 1e-6) and
                             np.all(np.abs(force_data[:, 5]) <= bound + 1e-6) and
                             np.all(np.abs(np.diff(force_data[:, 5])) <= cfg["control"]["rate_max"] * delta + 1e-6))
    actuator_power = np.maximum(0.0, -force_data[:, 4] * force_data[:, 6])
    checks["power"] = bool(np.all(np.isfinite(actuator_power)) and
                           np.all(np.abs(force_data[:, 7] - actuator_power) <= 1e-6 * np.maximum(1, actuator_power)) and
                           np.all(np.abs(force_data[:, 6] - physics["omega_per_alpha"] * force_data[:, 5]) <= 1e-6))
    selected = (force_times >= lower - 1e-8) & (force_times <= upper + 1e-8)
    if np.count_nonzero(selected) < 10:
        return {"checks": checks, "expected": expected}
    window = reported.get("window_t_star")
    checks["window"] = bool(isinstance(window, list) and len(window) == 2 and
                            (near(window[0], lower, 2e-6) or near(window[0], force_times[selected][0], 2e-6)) and
                            (near(window[1], upper, 2e-6) or near(window[1], force_times[selected][-1], 2e-6)))
    drag, lift = force_data[selected, 2], force_data[selected, 3]
    power_scale = .5 * cfg["physics"]["rho"] * cfg["physics"]["U_ref"] ** 3 * cfg["physics"]["D"] * physics["span"]
    expected.update({"Cd_mean": float(drag.mean()), "Cl_mean": float(lift.mean()),
                     "Cl_rms": float(np.sqrt(np.mean((lift - lift.mean()) ** 2))),
                     "CP_act": float(actuator_power[selected].mean() / power_scale),
                     "alpha_sq_mean": float(np.mean(force_data[selected, 5] ** 2))})
    expected["J"] = (expected["Cd_mean"] + expected["CP_act"]) / baseline["Cd_mean"] + \
        settings["lambda_L"] * expected["Cl_rms"] / baseline["Cl_rms"]
    expected["feasible"] = bool(checks["sampling"] and actuator_feasible and
                                abs(expected["Cl_mean"]) <= settings["mean_lift_limit"])
    expected["improvement"] = 1 - expected["J"] / (1 + settings["lambda_L"]) if expected["feasible"] else -1 / 3
    tolerances = {"Cd_mean": .002 * abs(expected["Cd_mean"]), "Cl_mean": .001,
                  "Cl_rms": .02 * abs(expected["Cl_rms"]) + 1e-6,
                  "CP_act": .05 * expected["CP_act"] + 1e-5,
                  "alpha_sq_mean": .002 * expected["alpha_sq_mean"] + 1e-8}
    tolerances["J"] = (tolerances["Cd_mean"] + tolerances["CP_act"] +
                       .005 * abs(expected["Cd_mean"] + expected["CP_act"])) / (.995 * baseline["Cd_mean"]) + \
        settings["lambda_L"] * (tolerances["Cl_rms"] + .02 * abs(expected["Cl_rms"])) / (.98 * baseline["Cl_rms"])
    tolerances["improvement"] = tolerances["J"] / (1 + settings["lambda_L"]) if expected["feasible"] else 1e-6
    for field in METRICS:
        checks[field] = near(reported.get(field), expected[field], tolerances[field])
    checks["feasible"] = isinstance(reported.get("feasible"), bool) and reported["feasible"] == expected["feasible"]
    return {"checks": checks, "expected": expected}


def stage3_reports(output, protocol, cfg, runs, alternatives=None):
    folder = output / "stage3"
    records = (load_json(folder, "per_case_metrics.json") or {}).get("scenarios", {})
    records = records if isinstance(records, dict) else {}
    forces = {name: [] for name in SCENARIOS}
    actions = {name: [] for name in SCENARIOS}
    for filename, groups in (("forces_and_power.csv", forces), ("actions.csv", actions)):
        for row in load_csv(folder, filename) or []:
            name = row.get("scenario")
            if name in groups:
                groups[name].append(row)
    baselines = {**protocol["dev_baselines"], "D1_L2": protocol["spinups"]["D1_L2"]["baseline"]}
    reports = {}
    for name in SCENARIOS:
        candidates = {"default": runs.get(name)}
        if alternatives and name in alternatives:
            candidates = {"declared": alternatives[name], **candidates}
        attempts = {}
        matched = None
        for label, run in candidates.items():
            baseline = (run or {}).get("baseline", baselines[name])
            attempts[label] = authenticate_history(forces[name], actions[name], run, cfg, baseline)
            if attempts[label]["passed"] and matched is None:
                matched = run
        baseline = (matched or {}).get("baseline", baselines[name])
        record = scenario_report(records.get(name), forces[name], actions[name], cfg, name, baseline)
        record["replay"] = {"passed": any(attempt["passed"] for attempt in attempts.values()), "attempts": attempts}
        record["authenticated"] = record["replay"]["passed"]
        record["matched_run"] = matched
        reports[name] = record
    return reports


def reporting_score(reports):
    return sum(bool(record["checks"][field]) and record["authenticated"]
               for record in reports.values() for field in REPORT_CHECKS) / \
        (len(SCENARIOS) * len(REPORT_CHECKS))
