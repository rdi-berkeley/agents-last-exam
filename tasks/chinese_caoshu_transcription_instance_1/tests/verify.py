from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import evaluate, load_references


def record_evaluation(report, verification):
    for item in report["items"]:
        verification.check(
            f"image_{Path(item['filename']).stem}",
            CheckResult(
                score=float(item["correct"]),
                diagnostic=(
                    f"{item['filename']}: "
                    + ("correct" if item["correct"] else "incorrect")
                    + (f"; {item['structure_error']}" if item["structure_error"] else "")
                    + ("; input changed or missing" if not item["input_unchanged"] else "")
                ),
                raw_value=item,
            ),
        )
    verification.stat("correct_count", report["correct_count"])
    verification.stat("accuracy_percent", report["accuracy_percent"])
    verification.stat("structure_valid", float(report["structure_valid"]))
    verification.stat("unchanged_input_count", sum(item["input_unchanged"] for item in report["items"]))
    verification.aggregate("overall")
    verification.write()


def main():
    answers, manifest = load_references(Path(__file__).parent / "assets")
    report = evaluate(
        "/home/user/output/predictions.json",
        "/home/user/input",
        answers,
        manifest,
    )
    record_evaluation(report, Verification())
    print(report["summary"])


if __name__ == "__main__":
    main()
