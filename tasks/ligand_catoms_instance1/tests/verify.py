from pathlib import Path

from ale_verify import CheckResult, Verification
from scoring import load_reference, score_submission


def record_scores(result, verification):
    verification.check(
        "coordinating_atoms",
        CheckResult(
            result["coordinating_atoms"],
            f"{result['atom_count']}/100 exact accepted atom sets. {result['diagnostic']}",
            result["cases"],
        ),
    )
    verification.check(
        "denticity",
        CheckResult(
            result["denticity"],
            f"{result['denticity_count']}/100 independently correct denticities.",
        ),
    )
    verification.aggregate("overall", inputs=["coordinating_atoms", "denticity"])
    verification.write()


def main():
    reference = load_reference(Path(__file__).parent / "assets" / "reference_answers.csv")
    result = score_submission("/home/user/output/predictions.csv", reference)
    record_scores(result, Verification())


if __name__ == "__main__":
    main()
