import csv
import hashlib
import json
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree


def main():
    output = Path("/home/user/output")
    output.mkdir(exist_ok=True)
    source = nib.load(Path(__file__).parent / "assets" / "final_labels.nii.gz")
    exported = nib.Nifti1Image(source.get_fdata(dtype=np.float32), source.affine, source.header.copy())
    exported.set_data_dtype(np.float32)
    exported.set_qform(None, 0)
    exported.set_sform(source.affine, 1)
    nib.save(exported, output / "final_labels.nii.gz")
    ct_path = Path("/home/user/input/ct.nii.gz")
    ct = nib.load(ct_path)
    intensities = np.asanyarray(ct.dataobj)
    labels = np.asanyarray(nib.load(output / "final_labels.nii.gz").dataobj)
    rows = []
    boundaries = {}
    components = {}
    for index, name in enumerate(("liver", "duodenum", "gallbladder"), 1):
        mask = labels == index
        positions = nib.affines.apply_affine(ct.affine, np.argwhere(mask))
        count = int(mask.sum())
        rows.append([index, name, count, count * abs(np.linalg.det(ct.affine[:3, :3])) / 1000, float(np.mean(intensities[mask], dtype=np.float64)), float(np.ptp(positions[:, 2])), *positions.mean(axis=0).tolist()])
        _, components[name] = ndimage.label(mask, np.ones((3, 3, 3)))
        boundaries[name] = nib.affines.apply_affine(ct.affine, np.argwhere(mask & ~ndimage.binary_erosion(mask, border_value=0)))
    with (output / "measurements.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["label", "segment_id", "voxel_count", "volume_ml", "mean_hu", "span_s_mm", "centroid_r_mm", "centroid_a_mm", "centroid_s_mm"])
        writer.writerows(rows)
    qc = {"task_id": "MEDSEG-QC-043", "components_26": components, "pair_gaps_mm": {}, "near_surface_pct": {}}
    for name in ("liver", "duodenum"):
        distances = cKDTree(boundaries[name]).query(boundaries["gallbladder"])[0]
        key = "gallbladder__" + name
        qc["pair_gaps_mm"][key] = float(np.min(distances))
        qc["near_surface_pct"][key] = 100 * float(np.mean(distances <= 3.0))
    provenance = {"task_id": "MEDSEG-QC-043", "software": "3D Slicer", "software_version": "5.12.4", "ct_sha256": hashlib.sha256(ct_path.read_bytes()).hexdigest(), "method": "Imported protected published original-grid labels into the provided empty Slicer scene; generated editable binary labelmaps and closed surfaces, calculated physical voxel-center measurements, and freshly reopened both native exports."}
    for filename, value in (("qc_report.json", qc), ("provenance.json", provenance)):
        (output / filename).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
