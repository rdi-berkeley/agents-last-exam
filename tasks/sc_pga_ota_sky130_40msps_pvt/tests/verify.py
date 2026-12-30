import json
from pathlib import Path

from ale_verify import CheckResult, Verification

from grade import grade


def main():
    verification = Verification()
    anchors = json.loads(Path("assets/anchors.json").read_text())
    try:
        result = grade(Path("/output/ota.sp"), Path("measurements"), anchors, jobs=16)
    except Exception as exc:
        Path("evaluation-error.json").write_text(json.dumps({
            "type": type(exc).__name__, "reason": str(exc),
            "measurements": "measurements/", "rewards_written": False,
        }, indent=2))
        raise
    diagnostics = result
    verification.check("accuracy", CheckResult(result["accuracy_frac"],
                       "Worst-PVT accuracy with continuous supply and area retention", diagnostics), weight=0.7)
    verification.check("current_efficiency", CheckResult(result["current_efficiency_frac"],
                       "Retained accuracy times average-supply-current efficiency", diagnostics), weight=0.3)
    for name, passed in result["gates"].items():
        verification.stat("gate_" + name, float(passed))
    verification.stat("engineering_success", float(result["passed_gates"]))
    verification.stat("quality_eligible", float(result["quality_eligible"]))
    for name in ("min_bits", "mean_idd_ma", "max_pin_ua", "elapsed_seconds"):
        if name in result:
            verification.stat(name, result[name])
    verification.stat("notes_present", float(Path("/output/notes.md").is_file()))
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
