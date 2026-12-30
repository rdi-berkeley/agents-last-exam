from __future__ import annotations

import importlib.util
import math
from pathlib import Path

from ale_verify import CheckResult, Verification

STAGE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("trusted_forward", STAGE / "forward.py")
FORWARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FORWARD)
OUTPUT = Path("/home/user/output")
WEIGHTS = {"infidelity": 0.80, "leakage": 0.08, "omega_1": 0.06, "omega_2": 0.06}
ZERO_BOUNDARIES = {"infidelity": 1e-3, "leakage": 1e-2, "omega_1": 1e-2, "omega_2": 1e-2}


def numerical_quality(error, zero_boundary):
    if not math.isfinite(error) or error < 0:
        raise ValueError("invalid numerical residual")
    if not math.isfinite(zero_boundary) or zero_boundary <= FORWARD.TOLERANCE:
        raise ValueError("invalid numerical zero-credit boundary")
    if error <= FORWARD.TOLERANCE:
        return 1.0
    if error >= zero_boundary:
        return 0.0
    span = math.log(zero_boundary / FORWARD.TOLERANCE)
    quality = 1 - math.log1p((error - FORWARD.TOLERANCE) / FORWARD.TOLERANCE) / span
    if quality == 1.0:
        quality = math.nextafter(1.0, 0.0)
    elif quality == 0.0:
        quality = math.log1p((zero_boundary - error) / error) / span
    if not 0.0 < quality < 1.0:
        raise ArithmeticError("numerical quality outside its open decay interval")
    return quality


def scenario_quality(result):
    if not result["controls_valid"]:
        return 0.0
    quality = math.fsum(
        weight * numerical_quality(result["metrics"][metric], ZERO_BOUNDARIES[metric])
        for metric, weight in WEIGHTS.items()
    ) / math.fsum(WEIGHTS.values())
    if not math.isfinite(quality) or not 0.0 <= quality <= 1.0:
        raise ArithmeticError("scenario quality outside [0,1]")
    partial_ceiling = 1.0 - len(FORWARD.SCENARIO_IDS) * math.ulp(1.0)
    if not result["valid"] and quality > partial_ceiling:
        return partial_ceiling
    return quality


def assess(output, scenarios_path):
    scenarios = FORWARD.load_scenarios(scenarios_path)
    try:
        answers = FORWARD.load_answers(output / "answers.json")
    except FORWARD.CandidateError as error:
        results = {name: {"valid": False, "controls_valid": False, "message": str(error)}
                   for name in FORWARD.SCENARIO_IDS}
    else:
        results = {name: FORWARD.evaluate_scenario(scenario, answers.get(name))
                   for name, scenario in scenarios.items()}
    try:
        notes = FORWARD.read_candidate(output / "NOTES.md", 1024 * 1024)
        notes_valid = bool(notes.strip())
        notes_message = "working note delivered" if notes_valid else "working note is empty"
    except FORWARD.CandidateError as error:
        notes_valid, notes_message = False, str(error)
    return results, notes_valid, notes_message


def main():
    results, notes_valid, notes_message = assess(OUTPUT, STAGE / "scenarios.json")
    verification = Verification()
    weighted_total = 0.0
    scenario_scores = []
    completed = 0
    for name, result in results.items():
        score = scenario_quality(result)
        scenario_scores.append(score)
        verification.check(name, CheckResult(score, result["message"], result))
        verification.stat(f"{name}.physical_success", float(result["valid"]))
        completed += int(result["valid"])
        if result["controls_valid"]:
            metrics = result["metrics"]
            for metric, weight in WEIGHTS.items():
                error = metrics[metric]
                verification.stat(f"{name}.{metric}", error)
                quality = numerical_quality(error, ZERO_BOUNDARIES[metric])
                verification.stat(f"{name}.{metric}.quality", quality)
                weighted_total += weight * (error <= FORWARD.TOLERANCE)
    verification.check("notes_delivery", CheckResult(float(notes_valid), notes_message))
    verification.stat("weighted_diagnostic", weighted_total / 12)
    verification.stat("continuous_diagnostic", math.fsum(scenario_scores) / 12)
    verification.stat("completed_fraction", completed / 12)
    verification.aggregate("overall", inputs=list(FORWARD.SCENARIO_IDS))
    verification.write()


if __name__ == "__main__":
    main()
