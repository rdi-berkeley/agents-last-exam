import json
import os
from pathlib import Path
import tempfile
import time

from ale_verify import CheckResult, Verification
from runtime import check_plan, run_program


CASES = tuple(f"H{number:02d}" for number in range(1, 11))


def record_case(verification, name, run_info, result):
    accepted = run_info["ok"] and result["pass"]
    verification.check(
        f"hidden_{name}",
        CheckResult(
            float(accepted),
            "all feasibility checks passed" if accepted else "; ".join(result["fails"])[:1800],
            {"run": run_info, "geometry": result},
        ),
    )


def evaluate(program, stage, private, verification):
    started = time.monotonic()
    for name in CASES:
        instance = stage / "assets" / "hidden_instances" / name
        for filename in ("cavity.json", "params.json"):
            json.loads((instance / filename).read_text())
    for name in CASES:
        evidence = Path(private) / name
        instance = stage / "assets" / "hidden_instances" / name
        run_info = run_program(program, instance, evidence)
        result = check_plan(instance, evidence / "plan.json", stage / "check.py") if run_info["ok"] else {
            "pass": False, "fails": [run_info["reason"]],
        }
        record_case(verification, name, run_info, result)
        print(json.dumps({"case": name, "run": run_info, "result": result}), flush=True)
    verification.stat("verify_wall_s", round(time.monotonic() - started, 3))
    verification.aggregate("overall")
    verification.write()


def main():
    verification = Verification()
    stage = Path(__file__).resolve().parent
    stage.chmod(0o700)
    Path("/home/user").chmod(0o700)
    program = Path("/home/user/base/output/mandrel")
    with tempfile.TemporaryDirectory(prefix="mandrel-private-") as private:
        evaluate(program, stage, private, verification)


if __name__ == "__main__":
    main()
