import json
import time
from pathlib import Path

from ale_verify import CheckResult, Verification

from analysis import evaluate


def run_verification(results_dir: Path, reference_dir: Path, report_path: Path):
    start = time.monotonic()
    report = evaluate(results_dir, reference_dir)
    elapsed = time.monotonic() - start
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    verification = Verification()
    verification.check(
        "split_rate",
        CheckResult(
            float(report["reward"]),
            "Split rate <=3%, gated by label validity, count and instance F1 >=0.75",
            report,
        ),
    )
    verification.stat("verify_wall_seconds", elapsed)
    for name, value in (report["metrics"] or {}).items():
        verification.stat(f"metric_{name}", value)
    verification.aggregate("overall")
    verification.write()


def main():
    run_verification(Path("/home/user/results"), Path("assets/evaluator"), Path("score-report.json"))


if __name__ == "__main__":
    main()
