import os
from pathlib import Path
import subprocess
import time

import nibabel as nib
import numpy as np

from core import InvalidCandidate, LABELS, WEIGHTS, acceptance, anatomy, dump, expected_reports, geometry, inventory, labelmap, reports_equal, scores_for, sha, strict_json


def native(folder, ct_path, records):
    records.mkdir(parents=True, exist_ok=False)
    receipt = records / "native.json"
    environment = dict(os.environ, MEDSEG_CT=str(ct_path), MEDSEG_SUBMISSION=str(folder), MEDSEG_NATIVE_SCRATCH=str(records / "scratch"), MEDSEG_NATIVE_RECEIPT=str(receipt))
    with (records / "slicer.log").open("wb") as log:
        result = subprocess.run(["xvfb-run", "-a", "/opt/slicer/Slicer", "--no-splash", "--no-main-window", "--disable-settings", "--ignore-slicerrc", "--python-script", str(Path(__file__).with_name("native.py"))], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    if not receipt.is_file():
        with (records / "slicer.log").open("rb") as log:
            log.seek(max(0, log.seek(0, 2) - 4000))
            cause = log.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Slicer failed without inspection receipt: returncode={result.returncode}; {cause}")
    data = strict_json(receipt)
    if result.returncode != 0 or data["status"] != "inspected":
        with (records / "slicer.log").open("rb") as log:
            log.seek(max(0, log.seek(0, 2) - 4000))
            cause = log.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Native inspection failed: {data}; Slicer log: {cause}")
    checks = data["checks"]
    return all(checks[key] for key in ("ct_equal", "initial_empty", "scene_mask_equal", "self_contained")), checks["standalone_mask_equal"], data


def score(folder, ct_path, ct, values, reference, reference_geo, records):
    zeros = {name: 0.0 for name in WEIGHTS}
    audit = {"inventory": inventory(folder)}
    if any(audit["inventory"].values()):
        audit["reason"] = "invalid output inventory"
        return zeros, audit
    try:
        candidate = labelmap(folder / "final_labels.nii.gz", ct)
    except InvalidCandidate as error:
        audit["reason"] = str(error)
        return zeros, audit
    if not np.any(candidate):
        audit["reason"] = "wholly empty labels"
        return zeros, audit
    geo = geometry(candidate, ct.affine)
    metrics = anatomy(candidate, reference, geo, reference_geo)
    rows, qc = expected_reports(candidate, ct, values, geo)
    reports = reports_equal(folder, rows, qc, sha(ct_path))
    scene, segmentation, receipt = native(folder, ct_path, records)
    scores = scores_for(metrics, scene, segmentation, reports)
    audit.update(metrics=metrics, native=receipt, reports_equal=reports, recomputed_rows=rows, recomputed_qc=qc, work_product_accepted=acceptance(scores, metrics))
    return scores, audit


def preflight(ct_path, records):
    root = Path(__file__).resolve().parent
    manifest = strict_json(root / "assets" / "asset_hashes.json")
    for relative, expected in manifest.items():
        path = root / "assets" / relative
        if sha(path) != expected:
            raise RuntimeError("Protected asset hash mismatch: " + relative)
    public = strict_json(root / "assets" / "input_hashes.json")
    for relative, expected in public.items():
        if sha(ct_path.parent / relative) != expected:
            raise RuntimeError("Frozen input hash mismatch: " + relative)
    ct = nib.load(ct_path)
    values = np.asanyarray(ct.dataobj)
    reference_folder = root / "assets" / "reference"
    reference = labelmap(reference_folder / "final_labels.nii.gz", ct)
    combined = np.zeros(reference.shape, dtype=np.uint8)
    for index, name in LABELS.items():
        source = nib.load(root / "assets" / "source_masks" / (name + ".nii.gz"))
        if source.shape != ct.shape or not np.allclose(source.affine, ct.affine, atol=1e-4, rtol=0):
            raise RuntimeError("Source reference grid differs: " + name)
        combined[np.asanyarray(source.dataobj) != 0] = index
    if not np.array_equal(combined, reference):
        raise RuntimeError("Supplied combined reference differs from published masks")
    reference_geo = geometry(reference, ct.affine)
    scores, audit = score(reference_folder, ct_path, ct, values, reference, reference_geo, records / "reference-native")
    dump(records / "reference-preflight.json", {"scores": scores, "audit": audit})
    if not all(value == 1 for value in scores.values()) or not audit["work_product_accepted"]:
        raise RuntimeError(f"Protected reference preflight did not receive 100/100: scores={scores}, native={audit.get('native')}, reports={audit.get('reports_equal')}")
    return ct, values, reference, reference_geo


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    records = Path("inspection").resolve()
    records.mkdir(exist_ok=True)
    ct_path = Path("/home/user/input/ct.nii.gz")
    ct, values, reference, reference_geo = preflight(ct_path, records)
    scores, audit = score(Path("/home/user/output"), ct_path, ct, values, reference, reference_geo, records / "candidate-native")
    preflight_record = strict_json(records / "reference-preflight.json")
    audit["reference_preflight"] = {"scores": preflight_record["scores"], "native": preflight_record["audit"]["native"]}
    elapsed = time.monotonic() - started
    dump(records / "candidate.json", {"scores": scores, "audit": audit, "elapsed_seconds": elapsed})
    verification = Verification()
    for name, weight in WEIGHTS.items():
        detail = audit.get("reason", "See inspection/candidate.json for per-class metrics, native checks and report recomputation")
        verification.check(name, CheckResult(scores[name], detail, audit), weight=weight)
    verification.aggregate("overall", inputs=list(WEIGHTS))
    verification.stat("work_product_accepted", int(audit.get("work_product_accepted", False)))
    verification.stat("verify_seconds", elapsed)
    verification.write()


if __name__ == "__main__":
    main()
