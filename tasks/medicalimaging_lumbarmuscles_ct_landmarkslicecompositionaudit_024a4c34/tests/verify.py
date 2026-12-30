import json
import os
import subprocess
import time
from pathlib import Path

import nibabel as nib
import numpy as np

from contract import CRITERIA, LABELS
from method_review import record_reports
from metrics import (CandidateInvalid, acceptance_points, anatomy, check_reports, geometry, inventory,
                     load_labels, product_pass, read_json, rewards, sha256)


def native(folder, ct_path, evidence, labels, selfcheck=False, probe=None):
    evidence.mkdir(parents=True, exist_ok=False)
    receipt = evidence / "native.json"
    label_array = evidence / "validated_labels_kji.npy"
    np.save(label_array, labels.transpose(2, 1, 0), allow_pickle=False)
    environment = dict(os.environ, NATIVE_RECEIPT=str(receipt.resolve()), NATIVE_CT=str(ct_path.resolve()),
                       NATIVE_LABELS=str(label_array.resolve()),
                       NATIVE_FOLDER=str(folder.resolve()), NATIVE_SELFCHECK=str(int(selfcheck)), QTWEBENGINE_DISABLE_SANDBOX="1",
                       OMP_NUM_THREADS="4", OPENBLAS_NUM_THREADS="4")
    script = "native.py"
    if probe is not None:
        environment["NATIVE_FAILURE_PROBE"] = probe
        script = "probe_native.py"
    with (evidence / "slicer.log").open("wb") as log:
        process = subprocess.run(
            ["xvfb-run", "-a", "/opt/slicer/Slicer", "--no-splash", "--no-main-window",
             "--disable-settings", "--ignore-slicerrc", "--python-script", str(Path(script).resolve())],
            env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=360, check=False)
    if not receipt.is_file():
        diagnostics = (evidence / "slicer.log").read_text(encoding="utf-8", errors="replace")[-12000:]
        raise RuntimeError(f"Native inspection did not produce a receipt (exit {process.returncode}): {diagnostics}")
    result = read_json(receipt)
    if process.returncode or result["status"] != "ok":
        raise RuntimeError(f"Native inspection failed (exit {process.returncode}): {result}")
    return result


def check_frozen(root, input_root):
    manifest = read_json(root / "assets/frozen.json")
    for relative, expected in manifest["public_input"].items():
        if sha256(input_root / relative) != expected:
            raise RuntimeError("Frozen input mismatch: " + relative)
    for relative, expected in manifest["private_assets"].items():
        if sha256(root / "assets" / relative) != expected:
            raise RuntimeError("Protected reference mismatch: " + relative)
    for relative, expected in manifest["evaluator"].items():
        if sha256(root / relative) != expected:
            raise RuntimeError("Evaluator code mismatch: " + relative)


def preflight(root, ct, values, ct_path, evidence):
    reference_folder = root / "assets/reference"
    reference = load_labels(reference_folder / "final_labels.nii.gz", ct)
    for index, name in LABELS.items():
        source_image = nib.load(root / "assets/source_masks" / (name + ".nii.gz"))
        if (source_image.shape != ct.shape or not np.allclose(source_image.affine, ct.affine, atol=1e-4, rtol=0)
                or not np.array_equal(np.asanyarray(source_image.dataobj) != 0, reference == index)):
            raise RuntimeError("Original published annotation disagrees with protected reference: " + name)
    geo = geometry(reference, ct.affine)
    metrics = anatomy(reference, reference, ct.affine, geo, geo)
    reports_ok, failures = check_reports(reference_folder, reference, ct, values, sha256(ct_path), geo)
    native_result = native(reference_folder, ct_path, evidence / "reference_native", reference, selfcheck=True)
    scores = rewards(metrics, {**native_result["checks"], "reports": reports_ok})
    record = {"scores": scores, "metrics": metrics, "reports_failures": failures,
              "native": native_result, "work_product_pass": product_pass(scores, metrics)}
    (evidence / "reference_preflight.json").write_text(json.dumps(record, indent=2, allow_nan=False))
    if not all(value == 1 for value in scores.values()) or not record["work_product_pass"]:
        raise RuntimeError("Protected reference preflight did not score 100/100: " + str(record))
    from selfchecks import delivery_failure_checks
    record["failure_path_checks"] = delivery_failure_checks(
        reference_folder, ct, values, ct_path, reference, geo, evidence / "failure_checks", score, native)
    (evidence / "reference_preflight.json").write_text(json.dumps(record, indent=2, allow_nan=False))
    return reference, geo, record


def score(folder, ct, values, ct_path, reference, reference_geo, evidence, native_runner=None):
    output_inventory = inventory(folder)
    zero = {name: 0.0 for name in CRITERIA}
    detail = {"inventory": output_inventory, "work_product_pass": False}
    if any(output_inventory.values()):
        detail["rejection"] = "Invalid six-file output inventory"
        return zero, detail
    try:
        candidate = load_labels(folder / "final_labels.nii.gz", ct)
    except CandidateInvalid as error:
        detail["rejection"] = str(error)
        return zero, detail
    if not candidate.any():
        detail["rejection"] = "Wholly empty label volume"
        return zero, detail
    candidate_geo = geometry(candidate, ct.affine)
    anatomical = anatomy(candidate, reference, ct.affine, candidate_geo, reference_geo)
    reports_ok, failures = check_reports(folder, candidate, ct, values, sha256(ct_path), candidate_geo)
    inspector = native if native_runner is None else native_runner
    native_result = inspector(folder, ct_path, evidence / "candidate_native", candidate)
    scores = rewards(anatomical, {**native_result["checks"], "reports": reports_ok})
    detail.update(metrics=anatomical, reports_failures=failures, native=native_result,
                  work_product_pass=product_pass(scores, anatomical))
    return scores, detail


def main():
    from ale_verify import Verification
    from ale_verify.checks import CheckResult

    started = time.monotonic()
    root = Path.cwd()
    input_root = Path("/home/user/input")
    ct_path = input_root / "ct.nii.gz"
    check_frozen(root, input_root)
    ct = nib.load(ct_path)
    values = np.asanyarray(ct.dataobj)
    evidence = root / "evidence"
    evidence.mkdir(exist_ok=True)
    reference, reference_geo, reference_record = preflight(root, ct, values, ct_path, evidence)
    scores, detail = score(Path("/home/user/output"), ct, values, ct_path, reference, reference_geo, evidence)
    verification = Verification()
    scores["reports"] = record_reports(verification, Path("/home/user/output"), scores["reports"] == 1,
                                        detail.get("reports_failures", [detail.get("rejection")]), evidence)
    if not scores["reports"] and not detail.get("reports_failures") and not detail.get("rejection"):
        detail["reports_failures"] = ["Provenance method does not describe an approach; see reports Judge rationale"]
    detail["work_product_pass"] = detail["work_product_pass"] and scores["reports"] == 1
    elapsed = time.monotonic() - started
    detail["elapsed_seconds"] = elapsed
    detail["weighted_points"] = sum(scores[name] * weight for name, weight in CRITERIA.items())
    detail["acceptance_points"] = acceptance_points(scores, detail.get("metrics", {}))
    (evidence / "candidate_checks.json").write_text(json.dumps(detail, indent=2, allow_nan=False))
    for name, weight in CRITERIA.items():
        if name == "reports":
            continue
        observed = detail.get("metrics", {}).get(name.removesuffix("_dice").removesuffix("_coverage"))
        if name in ("scene", "standalone"):
            observed = detail.get("native", {}).get("checks")
        elif name == "reports":
            observed = detail.get("reports_failures", [])
        if detail.get("rejection"):
            observed = {"inventory": detail["inventory"], "rejection": detail["rejection"]}
        if name == "scene":
            observed = {"candidate": observed, "reference_preflight": reference_record}
        verification.check(name, CheckResult(scores[name], detail.get("rejection", "See candidate_checks.json"), observed), weight=weight)
    verification.stat("work_product_pass", float(detail["work_product_pass"]))
    verification.stat("elapsed_seconds", elapsed)
    verification.stat("weighted_points", detail["weighted_points"])
    verification.stat("acceptance_points", detail["acceptance_points"])
    verification.aggregate("overall", inputs=list(CRITERIA))
    verification.write()


if __name__ == "__main__":
    main()
