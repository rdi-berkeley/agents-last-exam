from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import load_reference, score_predictions


def verify_submission(predictions_path, reference_path, verification):
    reference = load_reference(reference_path)
    result = score_predictions(predictions_path, reference)
    verification.check(
        "top1_accuracy",
        CheckResult(
            result["score"],
            f'{result["n_correct"]} of 100 primary predictions match a reported qualifying impurity.',
            result,
        ),
    )
    verification.stat("top3_accuracy", result["top3_accuracy"])
    verification.stat("n_correct", result["n_correct"])
    verification.stat("n_cases", result["n_cases"])
    verification.aggregate("overall", inputs=["top1_accuracy"])
    verification.write()


def main():
    verify_submission(
        "/home/user/workspace/output/predictions.csv",
        Path(__file__).parent / "assets/reference_answers.csv",
        Verification(),
    )


if __name__ == "__main__":
    main()
