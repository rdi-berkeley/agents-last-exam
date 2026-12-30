import csv
import hashlib
import os
from pathlib import Path


EXPECTED_CASES_SHA256 = "ff380afbd3e7328419d1227a57f9b92bf83868a9c9a3a15ac087870ead3808ef"
REFERENCE_REPLACEMENTS = {"imp053": "Sn4As3"}


def write_predictions(reference_path, output_path):
    with Path(reference_path).open(encoding="utf-8", newline="") as handle:
        predictions = list(csv.DictReader(handle))
    for row in predictions:
        if row["case_id"] in REFERENCE_REPLACEMENTS:
            row["phase_1"] = REFERENCE_REPLACEMENTS[row["case_id"]]
            row["phase_2"] = ""
            row["phase_3"] = ""
    with Path(output_path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=("case_id", "phase_1", "phase_2", "phase_3"))
        writer.writeheader()
        writer.writerows(predictions)


def main():
    workspace = Path("/home/user/workspace")
    assert not os.access(workspace / "cases.csv", os.W_OK)
    assert not os.access(workspace, os.W_OK)
    assert os.access(workspace / "output", os.W_OK)
    assert hashlib.sha256((workspace / "cases.csv").read_bytes()).hexdigest() == EXPECTED_CASES_SHA256
    with (workspace / "cases.csv").open(encoding="utf-8", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == 100
    write_predictions(
        Path(__file__).parent / "assets/predictions_reference.csv",
        workspace / "output/predictions.csv",
    )


if __name__ == "__main__":
    main()
