import json
import math
from pathlib import Path
from cwb_eval.structured_evidence import resolved_configuration, uncertainty_checks, uncertainty_context

from cwb_eval.common import load_csv, load_json, num, safe_file
from cwb_eval.s1 import expected_config, selected_case_names
from cwb_eval.stage1_reporting import CROSSCHECK_FIELDS, TIMESTEP_FIELDS, refinement_checks
from cwb_eval.reporting import REPORT_CHECKS
from cwbench.config import derived, load_config
from cwbench.mesh import ogrid_parameters
from delivery_metadata import load_metadata, mesh_report_ok
from input_manifest import check_manifest


WEIGHTS = {
    "S1.a.inputs": 1.5, "S1.a.mesh": 1.5, "S1.a.rerun": 3,
    "S1.b.postprocessing": 3, "S1.b.best_estimates": 3,
    "S1.b.transient_window": 1, "S1.b.mass_conservation": 1,
    "S1.c.mesh_study": 2, "S1.c.dt_study": 2, "S1.c.span": 2,
    "S2.a.files": 2, "S2.a.history": 2,
    "S2.a.revalidation.EXPA": 2, "S2.a.revalidation.EXPB": 2,
    "S2.b.nu.EXPA": 4, "S2.b.a.EXPA": 2, "S2.b.nu.EXPB": 4, "S2.b.a.EXPB": 2,
    "S2.c.heldout.EXPA": 5, "S2.c.heldout.EXPB": 5,
    "S3.a.runs": 3, "S3.a.actuator": 3, "S3.a.lift": 2, "S3.a.reported": 2,
    "S3.b.worst": 15, "S3.b.mean": 10, "S3.c.refined": 8,
    "S3.c.reproduce": 4, "S3.c.own_refinement": 3,
}


def time_score(points, elapsed):
    if not math.isfinite(elapsed) or elapsed < 0:
        raise ValueError("invalid trusted elapsed time")
    minutes = math.floor(elapsed / 60)
    return max(0.0, points - 1.5 * minutes) / 100, minutes


def mean_checks(checks):
    return sum(bool(value) for value in checks.values()) / len(checks) if checks else 0.0


def report_context(output):
    first = load_json(output / "stage1", "metrics.json") or {}
    convergence = first.get("convergence")
    convergence = convergence if isinstance(convergence, dict) else {}
    selected = {}
    for quantity in ("re020_Cd", "re020_dp_front_rear_pa", "re100_Cd_mean",
                     "re100_Cl_rms_fluct", "re100_St", "re100_dp_front_rear_mean_pa"):
        record = convergence.get(quantity)
        record = record if isinstance(record, dict) else {}
        selected[quantity] = {field: num(record.get(field))
                              for field in ("observed_order", "GCI_fine", "U_rel")}
        selected[quantity]["type"] = str(record.get("type", "missing"))[:80]
        for field in ("levels", "values"):
            values = record.get(field)
            selected[quantity][field] = [str(value)[:80] for value in values[:5]] if isinstance(values, list) else None
    cases = first.get("cases", {})
    cases = cases if isinstance(cases, dict) else {}
    crosschecks = {}
    for name in selected_case_names(output / "stage1"):
        record = cases.get(name, {})
        if name.startswith("re100_") and isinstance(record, dict):
            crosschecks[name] = {field: num(record.get(field)) for field in ("St", *CROSSCHECK_FIELDS)}
            crosschecks[name]["status"] = str(record.get("status", "missing"))[:80]
    timestep = first.get("dt_study", {})
    timestep = timestep if isinstance(timestep, dict) else {}
    second = load_json(output / "stage2", "estimated_parameters.json") or {}
    history = load_csv(output / "stage2", "optimization_history.csv") or []
    extents = {}
    for experiment in ("EXPA", "EXPB"):
        extents[experiment] = {}
        for field in ("Re", "nu_m2_s", "a", "phi_rad"):
            values = [num(row.get(field)) for row in history if row.get("experiment") == experiment]
            values = [value for value in values if value is not None]
            extents[experiment][field] = [min(values), max(values)] if values else None
    return {"stage1_convergence": selected,
            **uncertainty_context(first, second),
            "stage1_frequency_crosschecks": crosschecks,
            "stage1_timestep_changes": {f"{field}_rel_change": num(timestep.get(f"{field}_rel_change"))
                                       for field in TIMESTEP_FIELDS},
            "stage2_observed_search_extents_not_enforced_bounds": extents}


def documentation_evidence(output, items, checks):
    evidence = "Selected structured reporting context:\n" + json.dumps(report_context(output), indent=1)
    evidence += "\nIndependent numeric evaluation:\n" + json.dumps(safe_record([
        {key: item[key] for key in ("item", "points", "max")} for item in items]), indent=1)
    evidence += "\nScientific supporting artifact checks:\n" + json.dumps(
        {name: checks[name] for name in ("stage1", "stage2", "stage3")}, indent=1)
    return evidence


def supporting_evidence(output, stage1_results, stage3_results):
    overall = {}
    overall["stage_summaries"] = False
    overall["versions"] = False
    overall["logs"] = (output / "logs").is_dir() and any((output / "logs").iterdir())
    overall["input_hashes"], chosen = check_manifest(output)

    first = output / "stage1"
    metrics = load_json(first, "metrics.json") or {}
    cases = metrics.get("cases", {})
    cases = cases if isinstance(cases, dict) else {}
    first_checks = {}
    selected = selected_case_names(first)
    for name in selected:
        config = expected_config(name, load_config())
        physics = derived(config)
        actual = cases.get(name, {})
        actual = actual if isinstance(actual, dict) else {}
        observed = (stage1_results or {}).get(name, {})
        expected = {"Re": config["physics"]["Re"], "n_cells": observed.get("n_cells", ogrid_parameters(config)["n_cells"]),
                    "dt_s": physics["dt"], "span_m": physics["span"]}
        first_checks[f"{name}.metadata"] = bool(observed) and actual.get("level") == config["mesh"]["level"] and all(
            num(actual.get(field)) is not None and abs(num(actual[field]) - value) <= 1e-6 * max(1, abs(value))
            for field, value in expected.items()
        )
        mesh = load_metadata(first, f"mesh_checks/{name}.json") or {}
        first_checks[f"{name}.mesh_check"] = bool(observed) and mesh_report_ok(mesh, expected["n_cells"])
    refinement = load_csv(first, "refinement.csv") or []
    configurations = {name: expected_config(name, load_config()) for name in selected}
    for name, configuration in configurations.items():
        first_checks[f"{name}.config"] = all(resolved_configuration(first, name, configuration).values())
    first_checks["refinement"] = all(refinement_checks(refinement, cases, configurations, stage1_results).values())
    first_checks["raw_cases"] = bool(selected)

    second = output / "stage2"
    parameters = load_json(second, "estimated_parameters.json") or {}
    experiments = parameters.get("experiments", {})
    second_checks = {}
    uncertainties = uncertainty_checks(metrics, parameters)
    first_checks.update(uncertainties["stage1"])
    second_checks.update(uncertainties["stage2"])
    for experiment in ("EXPA", "EXPB"):
        estimate = experiments.get(experiment, {}) if isinstance(experiments, dict) else {}
        viscosity = num(estimate.get("nu_m2_s")) if isinstance(estimate, dict) else None
        reynolds = num(estimate.get("Re")) if isinstance(estimate, dict) else None
        second_checks[f"{experiment}.Re"] = viscosity is not None and viscosity > 0 and reynolds is not None and abs(reynolds * viscosity - 17) < 1e-4

    third_checks = {}
    for scenario, record in stage3_results.items():
        for field in ("actions", "power", "sampling", "metrics"):
            third_checks[f"{scenario}.{field}"] = record["checks"][field] and record["authenticated"]
        third_checks[f"{scenario}.raw_statistics"] = record["authenticated"] and all(record["checks"][field] for field in REPORT_CHECKS)
    checks = {"overall": overall, "stage1": first_checks, "stage2": second_checks, "stage3": third_checks}
    return checks, {key: mean_checks(value) for key, value in checks.items()}, chosen


def safe_record(value):
    if isinstance(value, dict):
        return {str(key): safe_record(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe_record(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if hasattr(value, "item"):
        return safe_record(value.item())
    return value
