import math

import yaml

from cwbench.config import derived, mesh_level, validate
from cwbench.case import probe_points
from cwbench.postproc import probe_order
from cwbench.errors import CandidateDataError
import numpy as np

from .common import num, safe_file
from .dictionaries import inputs_are_safe
from .numerics import case_numerics, numerical_errors, normalized_scheme
from .foam_values import numerical_equivalent
from .physical_boundary import numbers


BEST_FIELDS = {"re020": ("Cd", "dp_front_rear_pa"),
               "re100": ("Cd_mean", "Cl_rms_fluct", "St", "dp_front_rear_mean_pa")}


def uncertainty_ok(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0


def uncertainty_checks(first, second):
    checks = {"stage1": {}, "stage2": {}}
    best = first.get("best_estimate", {})
    for case, fields in BEST_FIELDS.items():
        group = best.get(case, {}) if isinstance(best, dict) else {}
        for field in fields:
            record = group.get(field, {}) if isinstance(group, dict) else {}
            checks["stage1"][f"{case}.{field}.uncertainty_rel"] = isinstance(record, dict) and uncertainty_ok(record.get("uncertainty_rel"))
    experiments = second.get("experiments", {})
    for experiment in ("EXPA", "EXPB"):
        record = experiments.get(experiment, {}) if isinstance(experiments, dict) else {}
        uncertainty = record.get("uncertainty", {}) if isinstance(record, dict) else {}
        for field in ("nu_rel", "a_rel"):
            checks["stage2"][f"{experiment}.uncertainty.{field}"] = isinstance(uncertainty, dict) and uncertainty_ok(uncertainty.get(field))
    return checks


def equivalent(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(key in actual and equivalent(actual[key], value) for key, value in expected.items())
    if isinstance(expected, (list, tuple)):
        return isinstance(actual, (list, tuple)) and len(actual) == len(expected) and all(equivalent(left, right) for left, right in zip(actual, expected))
    if isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, (float, int)) or isinstance(expected, str) and num(expected) is not None:
        expected = float(expected)
        value = num(actual)
        return value is not None and not isinstance(actual, bool) and abs(value - expected) <= 1e-8 * max(abs(expected), 1e-10)
    return actual == expected


def resolved_configuration(folder, name, expected, read=None):
    from .s1 import foamdict, last_number

    path = safe_file(folder, f"configs/{name}.yaml")
    if path is None or path.stat().st_size > 1_000_000:
        return {"resolved": False}
    try:
        submitted = yaml.safe_load(path.read_text())
        validate(submitted)
        physics = derived(submitted)
        level = mesh_level(submitted)
        numerical = submitted["numerics"]
        run = submitted["run"]
    except (yaml.YAMLError, UnicodeError, ValueError, TypeError, KeyError, AttributeError, ZeroDivisionError):
        return {"resolved": False}
    checks = {"physics": equivalent(submitted["physics"], expected["physics"]),
              "geometry": equivalent(submitted["geometry"], expected["geometry"]),
              "mesh": equivalent(level, mesh_level(expected)),
              "numerical_protocol": not numerical_errors(numerical, literal_settings=False)}
    case = folder / "cases" / name
    if read is None:
        if not inputs_are_safe(case):
            return {**checks, "safe_inputs": False}
        read = lambda file, entry: foamdict(case, file, entry)
    actual = case_numerics(read, numerical)
    for field in ("ddt", "div_U", "laplacian"):
        checks[field] = equivalent(normalized_scheme(numerical.get(field)), actual.get(field))
    for group in ("piso", "p_solver", "U_solver"):
        declared = numerical.get(group, {})
        if group == "p_solver" and isinstance(declared, dict) and isinstance(numerical.get("p_final_solver"), dict):
            declared = {**declared, "final_tolerance": numerical["p_final_solver"].get("tolerance", declared.get("final_tolerance"))}
        checks[group] = numerical_equivalent(actual.get(group), declared) and bool(declared)
    if "p_final_solver" in numerical:
        checks["p_final_solver"] = numerical_equivalent(actual.get("p_final_solver"), numerical["p_final_solver"])
    checks["dt"] = equivalent(physics["dt"], last_number(read("system/controlDict", "deltaT")))
    checks["nu"] = equivalent(physics["nu"], last_number(read("constant/physicalProperties", "nu")))
    end = num(run.get("end_t_star"))
    actual_end = last_number(read("system/controlDict", "endTime"))
    checks["duration"] = end is not None and actual_end is not None and abs(end * physics["t_ref"] - actual_end) <= physics["dt"] * .501
    checks["startup"] = equivalent(run.get("kick_alpha"), 0 if expected["physics"]["Re"] == 20 else .5) and (expected["physics"]["Re"] == 20 or equivalent(run.get("kick_t_star"), 2.0))
    checks["inlet"] = run.get("inlet_modulation") is None
    try:
        probes, taps = probe_points(submitted)
        for group, expected_points in (("probes", probes), ("surfacePressure", taps)):
            actual_points = np.array(numbers(read("system/controlDict", f"functions/{group}/probeLocations"))).reshape(-1, 3)
            probe_order(actual_points, expected_points)
        checks["outputs"] = True
    except (KeyError, TypeError, ValueError, CandidateDataError):
        checks["outputs"] = False
    return checks


def uncertainty_context(first, second):
    best = first.get("best_estimate", {})
    best = best if isinstance(best, dict) else {}
    selected = {}
    for case, fields in BEST_FIELDS.items():
        group = best.get(case, {})
        group = group if isinstance(group, dict) else {}
        selected[case] = {}
        for field in fields:
            record = group.get(field, {})
            record = record if isinstance(record, dict) else {}
            selected[case][field] = {key: num(record.get(key)) for key in ("value", "uncertainty_rel")}
            selected[case][field]["basis"] = str(record.get("basis", record.get("method", "")))[:1500]
    experiments = second.get("experiments", {})
    experiments = experiments if isinstance(experiments, dict) else {}
    parameters = {}
    for experiment in ("EXPA", "EXPB"):
        record = experiments.get(experiment, {})
        record = record if isinstance(record, dict) else {}
        uncertainty = record.get("uncertainty", {})
        uncertainty = uncertainty if isinstance(uncertainty, dict) else {}
        parameters[experiment] = {key: num(record.get(key)) for key in ("nu_m2_s", "Re", "a", "phi_rad", "t0_s")}
        parameters[experiment]["uncertainty"] = {key: num(uncertainty.get(key)) for key in ("nu_rel", "a_rel")}
        parameters[experiment]["basis"] = str(uncertainty.get("basis", uncertainty.get("method", "")))[:3000]
    return {"stage1_best_estimates": selected, "stage2_parameter_uncertainties": parameters}
