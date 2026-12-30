import json
import os
from pathlib import Path
import subprocess
import tempfile

from ale_verify import CheckResult, Verification

def main():
    stage = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="quartz-verify-") as scratch:
        try:
            completed = subprocess.run(
                ["/usr/bin/python3", str(stage / "inspect_submission.py"),
                 "/home/user/results", str(stage / "assets"), scratch],
                env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "OPENBLAS_NUM_THREADS": "1"},
                text=True, capture_output=True, timeout=480, check=True,
            )
        except subprocess.CalledProcessError as error:
            raise RuntimeError(
                f"Native submission inspection failed (exit {error.returncode}):\n{error.stderr}"
            ) from error
        findings = json.loads(completed.stdout)
    verification = Verification()
    geometry = findings["metrics"]["geometry_f1"]
    axes = findings["metrics"]["geometry_with_axis_f1"]
    native = findings["native"]["valid"]
    verification.check("grain_instances", CheckResult(
        geometry, "One-to-one grain instance F1; strict majority of larger support.",
        findings["metrics"],
    ), weight=60)
    verification.check("grain_axes", CheckResult(
        axes, "Same assignments and inventory denominator; axial error at most 15 degrees.",
        {key: findings["metrics"][key] for key in (
            "matched_axes_within_tolerance", "counted_prediction", "reference_grains")},
    ), weight=40)
    verification.check("native_delivery", CheckResult(
        float(native), "Original native QGIS delivery check; schema diagnostics do not veto the scientific score.",
        {"project": findings["native"], "schema": findings["schema"]},
    ))
    verification.stat("inspection_seconds", findings["elapsed_seconds"])
    verification.aggregate("overall", inputs=["grain_instances", "grain_axes"],
                           weights={"grain_instances": 60, "grain_axes": 40})
    verification.write()


if __name__ == "__main__":
    main()
