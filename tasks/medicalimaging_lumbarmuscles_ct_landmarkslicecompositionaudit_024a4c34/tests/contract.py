TASK_ID = "MEDSEG-QC-041"
LABELS = {
    1: "iliopsoas_left",
    2: "iliopsoas_right",
    3: "autochthon_left",
    4: "autochthon_right",
    5: "vertebrae_L3",
}
FILES = {
    "scene.mrb", "final.seg.nrrd", "final_labels.nii.gz",
    "measurements.csv", "qc_report.json", "provenance.json",
}
COLUMNS = (
    "label", "segment_id", "voxel_count", "volume_ml", "mean_hu",
    "span_s_mm", "centroid_r_mm", "centroid_a_mm", "centroid_s_mm",
)
CLASS_WEIGHTS = {name: 8 if index == 5 else 18 for index, name in LABELS.items()}
PAIRS = (("iliopsoas_left", "autochthon_left"), ("iliopsoas_right", "autochthon_right"))
CRITERIA = {
    **{name + "_dice": weight * 0.625 for name, weight in CLASS_WEIGHTS.items()},
    **{name + "_coverage": weight * 0.375 for name, weight in CLASS_WEIGHTS.items()},
    "scene": 10,
    "standalone": 4,
    "reports": 6,
}
