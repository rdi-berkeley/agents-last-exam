import csv
import io
import re
from pathlib import Path


MAX_SUBMISSION_BYTES = 1024 * 1024
REQUIRED_COLUMNS = ("ligand_id", "coordinating_atoms", "denticity")


def parse_atom_list(text):
    cleaned = (text or "").strip().strip("[]()")
    tokens = [token for token in re.split(r"[\s,]+", cleaned) if token]
    if not tokens or any(re.fullmatch(r"[0-9]+", token) is None for token in tokens):
        return None
    try:
        atoms = [int(token) for token in tokens]
    except ValueError:
        return None
    if len(set(atoms)) != len(atoms):
        return None
    return frozenset(atoms)


def parse_denticity(text):
    value = (text or "").strip().lstrip("0")
    if re.fullmatch(r"[1-9][0-9]*(\.0+)?", value) is None:
        return None
    try:
        return int(value.split(".", 1)[0])
    except ValueError:
        return None


def load_reference(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    reference = {}
    for row in rows:
        ligand_id = row["ligand_id"]
        accepted = frozenset(parse_atom_list(value) for value in row["equivalent_catoms"].split("|"))
        observed = parse_atom_list(row["catoms"])
        denticity = parse_denticity(row["denticity"])
        if ligand_id in reference or None in accepted or observed not in accepted:
            raise ValueError(f"Invalid protected atom reference for {ligand_id}")
        if denticity is None or any(len(atoms) != denticity for atoms in accepted):
            raise ValueError(f"Invalid protected denticity reference for {ligand_id}")
        reference[ligand_id] = {"accepted": accepted, "denticity": denticity}
    if len(reference) != 100:
        raise ValueError("The protected reference must contain exactly 100 ligands")
    return reference


def load_predictions(path, reference):
    path = Path(path)
    if not path.is_file():
        return {}, "Submission is missing or is not a regular file"
    with path.open("rb") as handle:
        payload = handle.read(MAX_SUBMISSION_BYTES + 1)
    if len(payload) > MAX_SUBMISSION_BYTES:
        return {}, "Submission exceeds the public 1 MiB limit"
    predictions = {}
    previous_limit = csv.field_size_limit()
    try:
        csv.field_size_limit(MAX_SUBMISSION_BYTES)
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
        if reader.fieldnames is None:
            return {}, "CSV header is missing"
        reader.fieldnames = [name.strip() for name in reader.fieldnames]
        if any(reader.fieldnames.count(name) != 1 for name in REQUIRED_COLUMNS):
            return {}, "CSV must include each required column exactly once"
        for row in reader:
            ligand_id = (row.get("ligand_id") or "").strip()
            if ligand_id not in reference:
                continue
            if ligand_id in predictions:
                predictions[ligand_id] = (None, None, "duplicate ligand rows")
            elif None in row:
                predictions[ligand_id] = (None, None, "values spill beyond the CSV header")
            else:
                predictions[ligand_id] = (
                    parse_atom_list(row.get("coordinating_atoms")),
                    parse_denticity(row.get("denticity")),
                    "parsed independently",
                )
    except (UnicodeError, csv.Error):
        return {}, "Submission is not readable UTF-8 CSV"
    finally:
        csv.field_size_limit(previous_limit)
    return predictions, "CSV read successfully"


def score_submission(path, reference):
    predictions, diagnostic = load_predictions(path, reference)
    cases = []
    for ligand_id, expected in reference.items():
        atoms, denticity, status = predictions.get(ligand_id, (None, None, "missing row"))
        cases.append({
            "ligand_id": ligand_id,
            "coordinating_atoms_correct": atoms in expected["accepted"],
            "denticity_correct": denticity == expected["denticity"],
            "status": status,
        })
    atom_count = sum(case["coordinating_atoms_correct"] for case in cases)
    denticity_count = sum(case["denticity_correct"] for case in cases)
    return {
        "coordinating_atoms": atom_count / len(reference),
        "denticity": denticity_count / len(reference),
        "atom_count": atom_count,
        "denticity_count": denticity_count,
        "diagnostic": diagnostic,
        "cases": cases,
    }
