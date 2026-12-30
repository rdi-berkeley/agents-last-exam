from ale_verify import CheckResult, Verification

from scoring import WEIGHTS, evaluate_file


def record_result(result, verification):
    for name, weight in WEIGHTS.items():
        verification.check(
            name,
            CheckResult(result["scores"][name], "Tile-based pathology assessment", result["details"]),
            weight=weight,
        )
    verification.aggregate("overall", inputs=list(WEIGHTS))
    verification.write()


def main():
    result = evaluate_file(
        "/home/user/output/predictions.json",
        "assets/reference_annotations.json",
        "assets/tissue_calibration.json",
    )
    record_result(result, Verification())


if __name__ == "__main__":
    main()
