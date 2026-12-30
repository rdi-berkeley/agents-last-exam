import json
import os
import subprocess
import time
from pathlib import Path

import nibabel as nib
import numpy as np

from checks import FILES, LABELS, WEIGHTS, InvalidCandidate, anatomical_metrics, bundle_check, check_reports, expected_reports, geometry, inventory, read_labels, rewards, sha256


def native_inspect(folder, ct_path, evidence, scene_safe):
    evidence.mkdir(parents=True, exist_ok=True)
    scratch = evidence / "native-temp"
    scratch.mkdir(exist_ok=True)
    expected_labels = evidence / "expected-labels.npy"
    np.save(expected_labels, read_labels(folder / "final_labels.nii.gz", nib.load(ct_path)).transpose(2, 1, 0), allow_pickle=False)
    job = {"ct": str(ct_path.resolve()), "labels": str(expected_labels.resolve()),
           "segmentation": str((folder / "final.seg.nrrd").resolve()), "scene": str((folder / "scene.mrb").resolve()),
           "scratch": str(scratch.resolve()), "scene_safe": scene_safe}
    job_path = evidence / "job.json"
    result_path = evidence / "native.json"
    result_path.unlink(missing_ok=True)
    job_path.write_text(json.dumps(job))
    environment = os.environ.copy()
    environment.update(NATIVE_JOB=str(job_path.resolve()), NATIVE_RESULT=str(result_path.resolve()), QTWEBENGINE_DISABLE_SANDBOX="1", LIBGL_ALWAYS_SOFTWARE="1")
    with (evidence / "slicer.log").open("w") as log:
        process = subprocess.run(["xvfb-run", "-a", "/opt/slicer/Slicer", "--no-splash", "--no-main-window", "--disable-cli-modules", "--python-script", str(Path(__file__).with_name("native_check.py").resolve())], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=300)
    if process.returncode != 0:
        detail = result_path.read_text() if result_path.exists() else (evidence / "slicer.log").read_text()[-6000:]
        raise RuntimeError(f"Native inspection tool failed ({process.returncode}): {detail}")
    result = json.loads(result_path.read_text())
    if result["status"] != "inspected":
        raise RuntimeError(f"Incomplete native inspection: {result}")
    return result


def preflight(assets, input_dir, evidence):
    frozen = json.loads((assets / "frozen.json").read_text())
    for name, expected in frozen["input_sha256"].items():
        if name.startswith("input/"):
            path = input_dir / Path(name).name
            if sha256(path) != expected:
                raise RuntimeError(f"Frozen input hash differs: {name}")
    for name, expected in frozen["review_sha256"].items():
        if name.startswith("reference/") and sha256(assets / name) != expected:
            raise RuntimeError(f"Frozen reference hash differs: {name}")
    ct_path = input_dir / "ct.nii.gz"
    ct = nib.load(ct_path)
    ct_values = np.asarray(ct.dataobj)
    reference_folder = assets / "reference"
    reference = read_labels(reference_folder / "final_labels.nii.gz", ct)
    source_map = np.zeros(ct.shape, dtype=np.uint8)
    for number, name in LABELS.items():
        source = nib.load(assets / "source_masks" / (name + ".nii.gz"))
        if source.shape != ct.shape or not np.allclose(source.affine, ct.affine, atol=1e-4, rtol=0):
            raise RuntimeError(f"Source mask geometry differs: {name}")
        source_map[np.asarray(source.dataobj) != 0] = number
    if not np.array_equal(source_map, reference):
        raise RuntimeError("Supplied exclusive reference differs from supplied source-mask composition")
    reference_geo = geometry(reference, ct.affine)
    if any(item["count"] == 0 for item in reference_geo.values()):
        raise RuntimeError("Empty protected reference class")
    rows, qc = expected_reports(reference, ct, ct_values, reference_geo)
    reports_ok, reports_detail = check_reports(reference_folder, rows, qc, sha256(ct_path))
    bundle_ok, bundle_detail = bundle_check(reference_folder / "scene.mrb")
    if not reports_ok or not bundle_ok:
        raise RuntimeError(f"Reference preflight failed: {reports_detail}; {bundle_detail}")
    native = native_inspect(reference_folder, ct_path, evidence / "reference", True)
    if not native["native_scene"] or not native["standalone_segmentation"]:
        raise RuntimeError(f"Reference native preflight failed: {native}")
    return ct, ct_values, reference, reference_geo


def evaluate(folder, ct, ct_values, reference, reference_geo, ct_path, native_callback):
    scores = {name: 0.0 for name in WEIGHTS}
    valid_inventory, entries = inventory(folder)
    details = {"inventory": entries}
    if not valid_inventory:
        details["gate"] = "Exactly six nonempty ordinary files are required"
        return scores, False, details
    try:
        labels = read_labels(folder / "final_labels.nii.gz", ct)
    except InvalidCandidate as error:
        details["gate"] = str(error)
        return scores, False, details
    if not np.any(labels):
        details["gate"] = "Wholly empty label map"
        return scores, False, details
    geo = geometry(labels, ct.affine)
    metrics = anatomical_metrics(labels, reference, ct.affine, geo, reference_geo)
    rows, qc = expected_reports(labels, ct, ct_values, geo)
    reports_ok, reports_detail = check_reports(folder, rows, qc, sha256(ct_path))
    scene_safe, scene_detail = bundle_check(folder / "scene.mrb")
    native = native_callback(folder, scene_safe)
    scores, accepted, total, acceptance_points = rewards(metrics, scene_safe and native["native_scene"], native["standalone_segmentation"], reports_ok)
    details.update(anatomy=metrics, native=native, reports=reports_detail, bundle=scene_detail, points=total, acceptance_points=acceptance_points, recomputed_rows=rows, recomputed_qc=qc)
    return scores, accepted, details


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    evidence = Path("inspection").resolve()
    evidence.mkdir(exist_ok=True)
    input_dir = Path("/home/user/input")
    ct, ct_values, reference, reference_geo = preflight(Path("assets"), input_dir, evidence)
    callback = lambda folder, safe: native_inspect(folder, input_dir / "ct.nii.gz", evidence / "candidate", safe)
    scores, accepted, details = evaluate(Path("/home/user/output"), ct, ct_values, reference, reference_geo, input_dir / "ct.nii.gz", callback)
    (evidence / "audit.json").write_text(json.dumps(details, indent=2, allow_nan=False))
    verification = Verification()
    for name, weight in WEIGHTS.items():
        raw = details.get("anatomy", {}).get(name.rsplit("_", 1)[0]) if name.endswith(("_dice", "_surface")) else details.get("native") if name in ("native_scene", "standalone_segmentation") else details.get("reports")
        diagnostic = details.get("gate") or (str(raw) if raw is not None else "See inspection/audit.json")
        verification.check(name, CheckResult(scores[name], diagnostic=diagnostic, raw_value=raw), weight=weight)
    verification.check("work_product_acceptance", CheckResult(float(accepted), diagnostic="All delivery items, nonempty classes, anatomical minima and original acceptance points >=85; independent of continuous reward points", raw_value={"accepted": accepted, "acceptance_points": details.get("acceptance_points", 0), "reward_points": details.get("points", 0)}))
    verification.aggregate("overall", inputs=list(WEIGHTS))
    verification.stat("verification_seconds", time.monotonic() - started)
    verification.stat("reference_preflight", 1)
    verification.write()


if __name__ == "__main__":
    main()
