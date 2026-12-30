from pathlib import Path
import tempfile

from ale_verify import CheckResult, Verification

from scoring import evaluate_submission


def record_result(result):
    verification = Verification()
    verification.check(
        "tracking_quality",
        CheckResult(result["score"], result["diagnostic"], result),
    )
    verification.stat("format_valid", float(result["format_valid"]))
    for name, value in result.get("metrics", {}).items():
        verification.stat(name, value)
    verification.aggregate("overall", inputs=["tracking_quality"])
    verification.write()


def main():
    with tempfile.TemporaryDirectory(prefix="dancetrack-verify-") as temporary:
        result = evaluate_submission(
            Path("/home/user/submission"),
            Path(__file__).parent / "assets",
            Path(temporary),
        )
    record_result(result)


if __name__ == "__main__":
    main()
