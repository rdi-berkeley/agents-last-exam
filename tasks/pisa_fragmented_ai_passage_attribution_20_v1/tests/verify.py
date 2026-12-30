from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import evaluate_submission, load_reference


def record_result(result, verification):
    verification.check(
        "exact_document_accuracy",
        CheckResult(result["score"], "Complete-document exact AI-word attribution accuracy", result["details"]),
    )
    for name, value in result["stats"].items():
        verification.stat(name, value)
    verification.aggregate("overall", inputs=["exact_document_accuracy"])
    verification.write()


def main():
    texts, grouped = load_reference(Path(__file__).parent / "assets" / "reference.zip")
    result = evaluate_submission(Path("/home/user/output/submission.jsonl"), texts, grouped)
    record_result(result, Verification())


if __name__ == "__main__":
    main()
