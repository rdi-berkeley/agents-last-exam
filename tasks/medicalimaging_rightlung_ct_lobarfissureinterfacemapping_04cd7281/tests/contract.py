"""Frozen output, scoring and native-node contract for MEDSEG-QC-047."""
LABELS = {1: "lung_upper_lobe_right", 2: "lung_middle_lobe_right", 3: "lung_lower_lobe_right"}

TASK = "MEDSEG-QC-047"
REVISION = "Rev1"
RELEASE_ID = f"{TASK}_{REVISION}"
CASE = "s0481"
FILES = {"scene.mrb", "final.seg.nrrd", "final_labels.nii.gz", "measurements.csv",
         "qc_report.json", "provenance.json"}
COLUMNS = ("label", "segment_id", "voxel_count", "volume_ml", "mean_hu", "span_s_mm",
           "centroid_r_mm", "centroid_a_mm", "centroid_s_mm")
DICE_FULL = .93
DICE_HALF = .84
DICE_WEIGHTS = {1: 7, 2: 14, 3: 7}
FACE_FULL = .86
FACE_HALF = .60
AREA_FULL = .14
AREA_HALF = .35
DELIVERY_POINTS = {"grid": 4, "scene": 7, "standalone": 4, "qc": 5}

