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
    ct_path = Path("/home/user/input/ct.nii.gz")
    ct = nib.load(ct_path)
    values = np.asanyarray(ct.dataobj)
    labels = np.asanyarray(nib.load(output / "final_labels.nii.gz").dataobj)
    names = ["iliopsoas_left", "iliopsoas_right", "autochthon_left", "autochthon_right", "vertebrae_L3"]
    voxel_volume = abs(np.linalg.det(ct.affine[:3, :3])) / 1000
    rows, boundaries, components = [], {}, {}
    landmark_positions = None
    for index, name in enumerate(names, start=1):
        mask = labels == index
        positions = np.argwhere(mask)
        physical = nib.affines.apply_affine(ct.affine, positions)
        assert len(positions)
        rows.append([index, name, len(positions), len(positions) * voxel_volume,
                     values[mask].mean(dtype=np.float64), np.ptp(physical[:, 2]), *physical.mean(axis=0)])
        boundary = mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1))
        boundaries[name] = nib.affines.apply_affine(ct.affine, np.argwhere(boundary))
        components[name] = int(ndimage.label(mask, structure=np.ones((3, 3, 3)))[1])
        if index == 5:
            landmark_positions = positions
    slice_index = int(np.floor(landmark_positions[:, 2].mean() + 0.5))
    pixel_area = float(np.linalg.norm(np.cross(ct.affine[:3, 0], ct.affine[:3, 1])))
    muscles = {}
    for index, name in enumerate(names[:4], start=1):
        samples = values[:, :, slice_index][labels[:, :, slice_index] == index]
        muscles[name] = {
            "area_mm2": int(samples.size) * pixel_area,
            "mean_hu": float(samples.mean(dtype=np.float64)) if samples.size else None,
            "muscle_density_area_mm2": int(np.count_nonzero((samples >= -29) & (samples <= 150))) * pixel_area,
        }
    pairs = [(names[0], names[2]), (names[1], names[3])]
    qc = {"task_id": "MEDSEG-QC-041", "components_26": components,
          "pair_gaps_mm": {first + "__" + second: float(cKDTree(boundaries[first]).query(boundaries[second])[0].min())
                           for first, second in pairs},
          "landmark_slice": {"k": slice_index, "muscles": muscles}}
    with (output / "measurements.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["label", "segment_id", "voxel_count", "volume_ml", "mean_hu", "span_s_mm",
                         "centroid_r_mm", "centroid_a_mm", "centroid_s_mm"])
        writer.writerows(rows)
    with ct_path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    provenance = {"task_id": "MEDSEG-QC-041", "software": "3D Slicer", "software_version": "5.12.4",
                  "ct_sha256": digest,
                  "method": "Constructed an author validation alternative by translating the supplied annotation one original I voxel; built cropped, multilayer editable native exports in Linux Slicer, recalculated measurements from original CT samples and reopened both native files."}
    for filename, document in (("qc_report.json", qc), ("provenance.json", provenance)):
        (output / filename).write_text(json.dumps(document, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
