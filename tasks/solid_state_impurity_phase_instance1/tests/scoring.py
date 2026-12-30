import csv
import stat
import sys
from collections import Counter
from pathlib import Path

from formula import formula_keys


COLUMNS = ("case_id", "phase_1", "phase_2", "phase_3")
CASE_IDS = tuple(f"imp{index:03d}" for index in range(1, 101))
REFERENCE_REPLACEMENTS = {
    "imp053": {
        "phase": "Sn4As3",
        "target": "NaSn1.8As2",
        "source_note": "assets/verification.csv:case_id=imp018",
        "source_doi": "10.7567/1347-4065/ab2eb1",
    },
}
PRODUCT_ENDPOINT_EXCLUSIONS = {
    "imp074": formula_keys("Gd3Co"),
}
ROUNDING_ALIASES = {
    "imp074": (formula_keys("Gd6Co1.6667Si3"), formula_keys("Gd18Co5Si9")),
    "imp098": (formula_keys("Fe1.6667Ge"), formula_keys("Fe5Ge3")),
}


def matches_reference(keys, accepted, case_id):
    if keys & accepted:
        return True
    alias = ROUNDING_ALIASES.get(case_id)
    return alias is not None and bool(keys & alias[0]) and bool(accepted & alias[1])


def load_reference(path):
    reference = {}
    with Path(path).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != ["case_id", "reference_phases"]:
            raise ValueError("Evaluator reference schema is invalid")
        for row in reader:
            case_id = row["case_id"]
            if case_id in reference or row.get(None) or not row["reference_phases"]:
                raise ValueError("Evaluator reference row is invalid")
            accepted = set()
            for phase in row["reference_phases"].split(";"):
                keys = formula_keys(phase)
                if not keys:
                    raise ValueError(f"Evaluator reference formula is invalid: {case_id}")
                accepted.update(keys)
            replacement = REFERENCE_REPLACEMENTS.get(case_id)
            if replacement is not None:
                accepted = set(formula_keys(replacement["phase"]))
            accepted.difference_update(PRODUCT_ENDPOINT_EXCLUSIONS.get(case_id, ()))
            if not accepted:
                raise ValueError(f"Evaluator reference has no qualifying product phase: {case_id}")
            reference[case_id] = frozenset(accepted)
    if set(reference) != set(CASE_IDS):
        raise ValueError("Evaluator reference must contain exactly imp001 through imp100")
    return reference


def read_predictions(path, reference):
    path = Path(path)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {}, Counter(), "predictions.csv is missing"
    if not stat.S_ISREG(mode):
        return {}, Counter(), "predictions.csv is not a regular file"
    predictions = {}
    seen = Counter()
    csv.field_size_limit(sys.maxsize)
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            if reader.fieldnames is None:
                return {}, Counter(), "CSV is empty"
            reader.fieldnames = [name.strip() for name in reader.fieldnames]
            if len(set(reader.fieldnames)) != len(reader.fieldnames) or not {"case_id", "phase_1"}.issubset(reader.fieldnames):
                return {}, Counter(), "CSV requires unambiguous case_id and phase_1 headers"
            for row in reader:
                case_id = (row.get("case_id") or "").strip()
                if case_id not in reference:
                    continue
                seen[case_id] += 1
                if seen[case_id] > 1:
                    predictions.pop(case_id, None)
                    continue
                predictions[case_id] = tuple((row.get(column) or "").strip() for column in COLUMNS[1:])
    except (UnicodeError, csv.Error) as error:
        return {}, Counter(), f"CSV is unreadable: {type(error).__name__}"
    return predictions, seen, None


def score_predictions(path, reference):
    predictions, seen, file_error = read_predictions(path, reference)
    cases = []
    for case_id in CASE_IDS:
        phases = predictions.get(case_id)
        if file_error:
            reason = file_error
        elif seen[case_id] == 0:
            reason = "missing row"
        elif seen[case_id] != 1:
            reason = "duplicate rows"
        elif phases is None:
            reason = "malformed row"
        else:
            reason = "evaluated"
        if reason == "evaluated":
            keys = [formula_keys(phase) for phase in phases]
            hits = [matches_reference(key, reference[case_id], case_id) for key in keys]
            if not keys[0]:
                reason = "blank or unparsable primary formula"
        else:
            hits = [False, False, False]
        cases.append({
            "case_id": case_id,
            "top1": hits[0],
            "top3": any(hits),
            "reason": reason,
            "evidence_location": f"predictions.csv:case_id={case_id}",
            "reference_source": REFERENCE_REPLACEMENTS.get(case_id, "assets/reference_answers.csv"),
        })
    correct = sum(case["top1"] for case in cases)
    correct_top3 = sum(case["top3"] for case in cases)
    return {
        "score": correct / 100,
        "top3_accuracy": correct_top3 / 100,
        "n_correct": correct,
        "n_cases": 100,
        "file_error": file_error,
        "per_case": cases,
    }
