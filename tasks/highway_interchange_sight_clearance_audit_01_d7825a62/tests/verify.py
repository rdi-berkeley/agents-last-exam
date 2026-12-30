import json
import time
from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import References, WEIGHTS, evaluate


def record_result(verification, result, elapsed_seconds):
    for name, score in result["scores"].items():
        evidence = {"observations": result["details"].get(name, "Required candidate evidence is unavailable"), "vetoes": result["vetoes"], "raw_score": result["raw_scores"].get(name, score)}
        verification.check(name, CheckResult(score, f"{name}: deterministic deliverable audit; active vetoes: {result['vetoes']}", evidence), weight=WEIGHTS.get(name, 1))
    verification.stat("expert_pass", float(result["expert_passed"]))
    verification.stat("task_pass", float(result["passed"]))
    verification.stat("verify_seconds", elapsed_seconds)
    verification.aggregate("expert_overall", inputs=list(WEIGHTS))
    verification.check("contract_adjusted_score", CheckResult(result["overall"], "Expert weighted score minus bounded local-content and delivery deductions; no additional global veto", result["details"]["overall"]))
    verification.aggregate("overall", inputs=["contract_adjusted_score"])


def main():
    started = time.monotonic()
    references = References(Path("assets"))
    result = evaluate(Path("/home/user/output"), Path("/home/user/input"), references)
    Path("audit-details.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    verification = Verification()
    record_result(verification, result, time.monotonic() - started)
    verification.write()


if __name__ == "__main__":
    main()
