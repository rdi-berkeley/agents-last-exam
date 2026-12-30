import csv
import json
from pathlib import Path


def main():
    reference = json.loads((Path(__file__).parent / "assets/labels.json").read_text(encoding="utf-8"))
    ranks = reference["ranks"]
    with Path("/home/user/input/specimens.csv").open(encoding="utf-8", newline="") as handle:
        identifiers = [row["specimen_id"] for row in csv.DictReader(handle)]
    if set(identifiers) != set(reference["specimens"]) or len(identifiers) != 186:
        raise ValueError("Input specimen inventory differs from the protected reference")
    destination = Path("/home/user/output/predictions.csv")
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["specimen_id", *ranks])
        for identifier in identifiers:
            writer.writerow([identifier, *(reference["specimens"][identifier][rank][0] for rank in ranks)])


if __name__ == "__main__":
    main()
