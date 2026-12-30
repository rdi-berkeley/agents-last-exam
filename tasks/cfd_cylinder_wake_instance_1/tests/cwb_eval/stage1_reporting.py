from cwbench.config import derived
from cwbench.mesh import ogrid_parameters

from .common import num, rel_err


CROSSCHECK_FIELDS = ("St_crosscheck", "St_crossing", "St_lomb_scargle")
TIMESTEP_FIELDS = ("Cd_mean", "St", "Cl_rms_fluct")
REFINEMENT_COLUMNS = (
    "study", "case", "level", "n_cells", "dt_s", "span_m", "Cd_mean", "Cl_rms_fluct",
    "St", "dp_mean_pa", "Cd_steady_Re20", "dp_steady_Re20_pa",
)


def finite_number(value):
    return None if isinstance(value, bool) else num(value)


def crosscheck_results(reported, recomputed):
    expected = [finite_number(recomputed.get(field)) for field in CROSSCHECK_FIELDS[1:]]
    expected = [value for value in expected if value is not None and value > 0]
    present = [field for field in CROSSCHECK_FIELDS if field in reported]
    checks = {field: any(rel_err(finite_number(reported[field]), value) <= .005 for value in expected)
              for field in present}
    return {"checks": checks, "passed": bool(checks) and all(checks.values()),
            "reported": {field: finite_number(reported[field]) for field in present},
            "expected": expected}


def timestep_results(reported, base, half):
    reported = reported if isinstance(reported, dict) else {}
    results = {}
    for quantity in TIMESTEP_FIELDS:
        field = f"{quantity}_rel_change"
        original = finite_number(base.get(quantity))
        refined = finite_number(half.get(quantity))
        expected = abs(refined - original) / abs(original) if original and refined is not None else None
        actual = finite_number(reported.get(field))
        passed = actual is not None and actual >= 0 and expected is not None and \
            abs(actual - expected) <= .2 * expected + 2e-4
        results[field] = {"passed": passed, "reported": actual, "expected": expected}
    return results


def diagnostic_matches(reported, recomputed):
    status = recomputed.get("status")
    if status not in ("no_shedding", "insufficient_duration") or reported.get("status") != status:
        return False
    return status != "no_shedding" or all(reported.get(field) is None for field in
                                          (*CROSSCHECK_FIELDS, "St", "St_fft", "f_shed_hz"))


def refinement_checks(rows, cases, configurations, recomputed):
    """Check separate or paired mesh rows against metadata, metrics and raw statistics."""
    checks = {"columns": bool(rows) and set(REFINEMENT_COLUMNS).issubset(rows[0]),
              "cases": bool(configurations)}
    indexed = {}
    for row in rows:
        name = str(row.get("case", "")).strip()
        if name in configurations:
            indexed.setdefault(name, []).append(row)
    for name, configuration in configurations.items():
        steady = name.startswith("re020_")
        span_case = "_span" in name
        study = "span" if span_case else "dt_half" if name.endswith("_dthalf") else "mesh"
        matches = indexed.get(name, [])
        if not matches and steady and study == "mesh":
            matches = indexed.get(name.replace("re020_", "re100_", 1), [])
        checks[f"{name}.row"] = len(matches) == 1
        if len(matches) != 1:
            continue
        row = matches[0]
        raw = recomputed.get(name, {})
        reported = cases.get(name, {})
        reported = reported if isinstance(reported, dict) else {}
        checks[f"{name}.raw"] = bool(raw)
        physics = derived(configuration)
        checks[f"{name}.study"] = str(row.get("study", "")).strip() == study
        checks[f"{name}.level"] = str(row.get("level", "")).strip() == configuration["mesh"]["level"] and \
            reported.get("level") == configuration["mesh"]["level"]
        expected_metadata = {"n_cells": ogrid_parameters(configuration)["n_cells"],
                             "dt_s": physics["dt"], "span_m": physics["span"]}
        for field, expected in expected_metadata.items():
            value = finite_number(row.get(field))
            if field == "span_m" and row.get(field) in (None, "") and expected == 1 and not span_case:
                value = expected
            checks[f"{name}.{field}"] = rel_err(value, expected) <= 1e-6 and \
                rel_err(value, finite_number(reported.get(field))) <= 1e-6
        quantities = (("Cd_steady_Re20", "Cd", .002), ("dp_steady_Re20_pa", "dp_front_rear_pa", .01)) \
            if steady else (("Cd_mean", "Cd_mean", .002), ("Cl_rms_fluct", "Cl_rms_fluct", .02),
                            ("St", "St", .005), ("dp_mean_pa", "dp_front_rear_mean_pa", .01))
        for column, field, tolerance in quantities:
            expected = finite_number(raw.get(field))
            actual = finite_number(row.get(column))
            summary = finite_number(reported.get(field))
            unavailable = raw.get("status") in ("no_shedding", "insufficient_duration") and expected is None
            checks[f"{name}.{column}"] = row.get(column) in (None, "") and reported.get(field) is None \
                if unavailable else rel_err(actual, expected) <= tolerance and rel_err(actual, summary) <= tolerance
    return checks
