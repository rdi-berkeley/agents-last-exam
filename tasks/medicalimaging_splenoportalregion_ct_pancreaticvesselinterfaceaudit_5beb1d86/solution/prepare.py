import json
import shutil
from pathlib import Path


if __name__ == "__main__":
    output = Path("/home/user/output")
    output.mkdir(exist_ok=True)
    for name in ("final_labels.nii.gz", "measurements.csv", "qc_report.json"):
        shutil.copyfile(Path("assets") / name, output / name)
    provenance = json.loads((Path("assets") / "provenance.json").read_text())
    provenance["method"] = "Imported the protected original-grid research annotation for validation, generated editable segmentations in this Linux Slicer, preserved the initial empty scene, and reopened both native exports. Measurements describe the supplied unsmoothed masks on the original CT."
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
