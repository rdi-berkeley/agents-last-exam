from pathlib import Path

from ale_verify import CheckResult, Verification

from adapter import evaluate, load_reference
from score_pnid import STAGES


def record_report(report):
    verification = Verification()
    for name in STAGES:
        verification.check(name, CheckResult(
            score=report["scores"][name],
            diagnostic="Artifact geometry/content metric; details include matching and boundary audits.",
            raw_value=report["stages"][name],
        ))
    verification.stat("candidate_error_count", len(report["candidate_errors"]))
    verification.check("digital_twin", CheckResult(
        score=report["scores"]["overall"],
        diagnostic="Product of the five independent stage scores.",
        raw_value={"stages": {name: report["scores"][name] for name in STAGES},
                   "candidate_errors": report["candidate_errors"]},
    ))
    verification.aggregate("overall", inputs=["digital_twin"])
    verification.write()


def main():
    reference = load_reference(Path("assets/reference"), Path("reference_manifest.json"))
    report = evaluate(Path("/home/user/output"), reference)
    record_report(report)


if __name__ == "__main__":
    main()
