import json
from pathlib import Path
import time
import tempfile

from ale_verify import CheckResult

from evidence import review_method
from failure import run_checked
from files import inspect_output_tree
from geometry import PARTICIPANTS, compare_arrays, evaluate_arrays, read_positions
from replay import execute_replay, preflight_replay
from recording import MethodVerification


def record_completion(verification, scores, structure):
    complete = float(structure["passed"] and all(value == 1.0 for value in scores.values()))
    verification.check("complete", CheckResult(complete, "All required deliverables and the output tree satisfy the contract",
                       {**scores, "output_structure": structure}))
    verification.aggregate("overall", inputs=["complete"])


def main():
    started = time.monotonic()
    output = Path("/home/user/output")
    staging = Path.cwd()
    truth = json.loads(Path("assets/truth.json").read_text())
    verification = MethodVerification()
    assess(output, Path("/home/user/dossier"), staging, truth, verification, started)


def assess(output, inputs, staging, truth, verification, started=None):
    started = time.monotonic() if started is None else started
    preflight_replay(staging, inputs)
    verification.stat("replay_environment_ready", 1)
    structure = inspect_output_tree(output)
    verification.stat("output_structure_valid", int(structure["passed"]))
    original, original_errors = read_positions(output / "electrodes.csv")
    scientific = evaluate_arrays(original, original_errors, truth, scans=inputs / "scans")
    scores = {"localization": scientific["task_score"]}
    verification.check("localization", CheckResult(scores["localization"], "Supplied all-eight similarity-aligned localization rule", scientific))
    verification.check("numerical_quality", CheckResult(scientific["numerical_quality"],
                       "Mean participant quality from the 55%-coverage error radius: full through 5 mm, linear decay to zero at 10 mm; structural hard gate", scientific))
    for participant in PARTICIPANTS:
        result = scientific["per_participant"][participant]
        verification.stat(f"{participant}_passed", int(result["passed"]))
        if "fraction_within_5mm" in result:
            verification.stat(f"{participant}_fraction_within_5mm", result["fraction_within_5mm"])
            verification.stat(f"{participant}_median_error_mm", result["median_error_mm"])
    with tempfile.TemporaryDirectory(prefix="hydrocel-replay-", dir="/home/user") as directory:
        regenerated, replay_details = execute_replay(output, inputs, staging, directory)
        if replay_details["passed"]:
            matches, comparison = compare_arrays(original, original_errors, regenerated, scans=inputs / "scans")
            replay_details.update(comparison)
            replay_details["passed"] = matches
    scores["reproducibility"] = float(replay_details["passed"])
    verification.check("reproducibility", CheckResult(scores["reproducibility"], "Offline clean replay and coordinate comparison", replay_details))
    method_result = review_method(output, staging, replay_details, verification)
    scores["method"] = verification.record_method(method_result)
    record_completion(verification, scores, structure)
    verification.stat("verify_elapsed_seconds", time.monotonic() - started)
    verification.write()


if __name__ == "__main__":
    run_checked(main)
