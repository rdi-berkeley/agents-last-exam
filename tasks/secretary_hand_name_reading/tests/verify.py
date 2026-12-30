import json
from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import evaluate_path


def verify_output(answer_path, reference_path):
    expected = json.loads(Path(reference_path).read_text(encoding="utf-8"))
    report = evaluate_path(answer_path, expected)
    verification = Verification()
    for result in report["images"]:
        verification.check(
            f"image_{result['image']}",
            CheckResult(score=float(result["passed"]), diagnostic=result["reason"],
                        raw_value=result),
        )
    for name, value in report["stats"].items():
        verification.stat(name, value)
    verification.aggregate("overall")
    verification.write()
    return report


def main():
    verify_output(Path("/home/user/output/answers.json"),
                  Path(__file__).parent / "assets" / "expected.json")


if __name__ == "__main__":
    main()
