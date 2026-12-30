import argparse
import csv
import hashlib
import json
from pathlib import Path


def regenerate(input_directory, destination):
    code_directory = Path(__file__).resolve().parent
    hashes = json.loads((code_directory / "scan_hashes.json").read_text())
    for participant, expected in hashes.items():
        scan = input_directory / "scans" / f"{participant}.ply"
        with scan.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Manual annotation frame does not match scan {participant}")
    with (code_directory / "manual_selections.csv").open(newline="") as stream:
        annotations = list(csv.DictReader(stream))
    keys = {(row["participant"], int(row["electrode"])) for row in annotations}
    expected_keys = {(participant, index) for participant in hashes for index in range(1, 257)}
    if keys != expected_keys or len(annotations) != 2048:
        raise ValueError("Manual annotations are incomplete or duplicated")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["participant", "electrode", "x", "y", "z"])
        writer.writeheader()
        writer.writerows(sorted(annotations, key=lambda row: (row["participant"], int(row["electrode"]))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input_directory", type=Path)
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    regenerate(arguments.input_directory, arguments.destination)
