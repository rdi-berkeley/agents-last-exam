from ale_verify import CheckResult, Verification

from inspection import inspect_output
from score_pnid import STAGES


def record_report(report, verification):
    for name in STAGES:
        verification.check(name, CheckResult(
            report["scores"][name],
            "Deterministic annotation comparison against the supplied protected reference",
            report["stages"][name],
        ))
    verification.stat("invalid_or_missing_layers", len(report["candidate_errors"]))
    verification.check("digital_twin", CheckResult(
        report["scores"]["overall"], "Product of the five layer scores",
        {"scores": report["scores"], "candidate_errors": report["candidate_errors"]},
    ))
    verification.aggregate("overall", inputs=["digital_twin"])
    verification.write()


def main():
    report = inspect_output("/home/user/output", "assets/reference")
    record_report(report, Verification())


if __name__ == "__main__":
    main()
