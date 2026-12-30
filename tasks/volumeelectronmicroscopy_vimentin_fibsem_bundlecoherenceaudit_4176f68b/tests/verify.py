import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys

from ale_verify import Verification, CheckResult
from method_review import judge_methods


WEIGHTS = {
    "foreground": 15, "instance_identity": 20, "principal_path": 15,
    "coaligned_edges": 5, "near_pair_support": 5, "parallel_pair_support": 5,
    "local_neighbor_angle": 6, "local_neighbor_gap": 4,
    "native_scene": 5, "editable_seg_nrrd": 3, "native_nifti": 3,
    "standalone_vtp": 3, "embedded_model": 2, "measurements_csv": 2,
    "relations_csv": 2, "embedded_tables": 2, "qc_json": 2, "provenance": 1,
}


def main():
    stage = Path.cwd()
    scratch = Path(tempfile.mkdtemp(prefix="audit-", dir=stage))
    environment = dict(os.environ, VIF_VERIFY_STAGE=str(stage), VIF_VERIFY_SCRATCH=str(scratch),
                       TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
                       OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", QTWEBENGINE_DISABLE_SANDBOX="1")
    try:
        with (scratch / "native.log").open("wb") as log:
            subprocess.run([
                "xvfb-run", "-a", "/opt/slicer/Slicer", "--no-splash", "--no-main-window", "--disable-settings",
                "--ignore-slicerrc", "--python-script", str(stage / "evaluate.py"),
            ], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=1500, check=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        print((scratch / "native.log").read_text(errors="replace")[-24000:], file=sys.stderr)
        raise
    audit = json.loads((scratch / "audit.json").read_text())
    if set(audit["scores"]) != set(WEIGHTS):
        raise RuntimeError("Native audit returned an incomplete score map")
    verification = Verification()
    for name, weight in WEIGHTS.items():
        if name == "provenance" and audit["scores"][name] == 1:
            audit["scores"][name] = judge_methods(
                verification, audit["method_text"], scratch / "methods.txt", weight=weight)
        else:
            verification.check(name, CheckResult(audit["scores"][name],
                diagnostic=json.dumps(audit["diagnostics"].get(name, "Native audit")),
                raw_value=({"audit": str(scratch / "audit.json"), "metrics": audit["metrics"],
                            "inventory": audit["inventory"], "native_preflight": audit["native_preflight"]}
                           if name == "foreground" else {"audit": str(scratch / "audit.json")})), weight=weight)
    for name in ("foreground_dice", "instance_dice", "path_coverage_f1"):
        if name in audit["metrics"]:
            verification.stat(name, audit["metrics"][name])
    if "elapsed_seconds" in audit:
        verification.stat("native_audit_seconds", audit["elapsed_seconds"])
    if audit["metrics"]:
        delivery = sum(audit["scores"][name] * weight for name, weight in list(WEIGHTS.items())[8:])
        accepted = (sum(audit["scores"][name] * weight for name, weight in WEIGHTS.items()) >= 90 and
                    delivery == 25 and audit["metrics"]["foreground_dice"] >= .85 and
                    audit["metrics"]["instance_dice"] >= .80 and
                    audit["metrics"]["path_coverage_f1"] >= .90)
        verification.stat("product_acceptance", int(accepted))
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
