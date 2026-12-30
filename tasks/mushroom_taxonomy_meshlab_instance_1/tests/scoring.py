import csv
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import stat


RANKS = ("phylum", "class", "order", "family", "genus", "species")
WEIGHTS = dict(zip(RANKS, (1, 2, 4, 8, 16, 32)))
REQUIRED_COLUMNS = ("specimen_id", *RANKS)
MAX_CSV_BYTES = 1_048_576
BATCH_SIZE = 16
MAX_JUDGE_WORKERS = 6


def normalize(value, rank):
    tokens = value.split()
    if rank == "species":
        if len(tokens) < 2 or tokens[1].casefold().rstrip(".") in {"sp", "spp"}:
            return ""
        tokens = tokens[:2]
    return " ".join(tokens).casefold()


def load_reference(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("ranks") != list(RANKS):
        raise ValueError("Reference rank schema differs from the task")
    specimens = data["specimens"]
    if not isinstance(specimens, dict) or len(specimens) != 186:
        raise ValueError("Expected the original 186-specimen reference")
    for identifier, row in specimens.items():
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("Invalid reference specimen ID")
        for rank in RANKS:
            accepted = row[rank]
            if not isinstance(accepted, list) or not accepted:
                raise ValueError("Empty reference name list")
            if any(not isinstance(name, str) or not normalize(name, rank) for name in accepted):
                raise ValueError("Invalid reference name")
    return specimens


def read_predictions(path):
    path = Path(path)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return [], "predictions.csv is missing"
    if not stat.S_ISREG(metadata.st_mode):
        return [], "predictions.csv is not a regular file"
    if metadata.st_size > MAX_CSV_BYTES:
        return [], "predictions.csv exceeds the public 1 MiB limit"
    with path.open("rb") as handle:
        payload = handle.read(MAX_CSV_BYTES + 1)
    if len(payload) > MAX_CSV_BYTES:
        return [], "predictions.csv exceeds the public 1 MiB limit"
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], "predictions.csv is not UTF-8"
    if "\x00" in text:
        return [], "predictions.csv contains NUL characters"
    previous_limit = csv.field_size_limit(MAX_CSV_BYTES)
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(reader, None)
        if not header:
            return [], "CSV header is empty"
        if not set(REQUIRED_COLUMNS).issubset(header):
            return [], "CSV lacks one or more required columns"
        if any(header.count(column) != 1 for column in REQUIRED_COLUMNS):
            return [], "CSV header duplicates a required column"
        positions = {column: header.index(column) for column in REQUIRED_COLUMNS}
        rows = []
        for row in reader:
            if not row:
                continue
            rows.append({column: row[position] if position < len(row) else "" for column, position in positions.items()})
        return rows, None
    except csv.Error as error:
        return [], f"Malformed CSV: {error}"
    finally:
        csv.field_size_limit(previous_limit)


def evaluate(path, reference):
    rows, error = read_predictions(path)
    predictions = {}
    conflicts = set()
    duplicate_rows = 0
    unknown_rows = 0
    for row in rows:
        identifier = row["specimen_id"].strip()
        if identifier not in reference:
            unknown_rows += 1
            continue
        submitted = {rank: normalize(row[rank], rank) for rank in RANKS}
        if identifier in predictions:
            duplicate_rows += 1
            if submitted != predictions[identifier]:
                conflicts.add(identifier)
        else:
            predictions[identifier] = submitted
    matches = {rank: [] for rank in RANKS}
    alternatives = {rank: [] for rank in RANKS}
    cases = {}
    empty = dict.fromkeys(RANKS, "")
    for identifier, expected in reference.items():
        submitted = empty if identifier in conflicts else predictions.get(identifier, empty)
        cases[identifier] = {
            "specimen_id": identifier,
            "submitted": {rank: value[:128] for rank, value in submitted.items()},
            "candidate_characters": {rank: len(value) for rank, value in submitted.items()},
            "truncated_ranks": [rank for rank, value in submitted.items() if len(value) > 128],
            "reference": expected,
            "reference_matches": [],
            "candidate_species_lineages": [
                lineage for lineage in reference.values()
                if submitted["species"] in {normalize(name, "species") for name in lineage["species"]}
            ],
        }
        for rank in RANKS:
            actual = submitted[rank]
            accepted = {normalize(name, rank) for name in expected[rank]}
            if actual and actual in accepted:
                matches[rank].append(identifier)
                cases[identifier]["reference_matches"].append(rank)
            elif actual:
                alternatives[rank].append({
                    "specimen_id": identifier,
                    "candidate": actual[:128],
                    "candidate_characters": len(actual),
                    "candidate_truncated": len(actual) > 128,
                    "reference": expected,
                })
    return {
        "scores": {rank: len(matches[rank]) / len(reference) for rank in RANKS},
        "matches": matches,
        "alternatives": alternatives,
        "cases": cases,
        "expected_count": len(reference),
        "specimen_ids": sorted(reference),
        "submitted_count": len(predictions),
        "duplicate_rows": duplicate_rows,
        "conflicting_specimens": len(conflicts),
        "unknown_rows": unknown_rows,
        "error": error,
    }


def record_results(verification, result, name_resolver=None, scan_evidence=None):
    from ale_verify import CheckResult
    from batch_judge import BatchJudgeError, record_failure
    from nomenclature import NameResolver
    from taxonomy import adjudicate_specimen
    from scan_evidence import ScanEvidence

    groups = [result["specimen_ids"][offset:offset + BATCH_SIZE] for offset in range(0, result["expected_count"], BATCH_SIZE)]
    pending = sorted({case["specimen_id"] for rank in RANKS for case in result["alternatives"][rank]})
    decisions = {
        identifier: {rank: int(identifier in result["matches"][rank]) for rank in RANKS}
        for identifier in result["specimen_ids"]
    }
    judgments = {}
    if pending:
        if name_resolver is None:
            name_resolver = NameResolver()
        if scan_evidence is None:
            scan_evidence = ScanEvidence(Path(__file__).parent / "assets/scans", result["specimen_ids"])
        executor = ThreadPoolExecutor(max_workers=MAX_JUDGE_WORKERS)
        futures = [executor.submit(adjudicate_specimen, result["cases"][identifier], name_resolver, scan_evidence) for identifier in pending]
        try:
            try:
                for future in futures:
                    judgment = future.result()
                    identifier = judgment["specimen_id"]
                    decisions[identifier] = judgment["scores"]
                    judgments[identifier] = judgment
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
        except BatchJudgeError as error:
            record_failure(error)
            raise
    rank_inputs = {rank: [] for rank in RANKS}
    for rank in RANKS:
        for index, identifiers in enumerate(groups):
            name = f"{rank}_group_{index + 1:02d}"
            rank_inputs[rank].append(name)
            accepted = [identifier for identifier in identifiers if decisions[identifier][rank]]
            raw = {
                "specimen_ids": identifiers,
                "matched_specimen_ids": accepted,
                "expected_count": len(identifiers),
                "joint_decisions": {identifier: decisions[identifier] for identifier in identifiers if identifier in judgments},
                "joint_evidence_criterion": f"phylum_group_{index + 1:02d}",
            }
            if rank == "phylum":
                raw["judgments"] = [judgments[identifier] for identifier in identifiers if identifier in judgments]
            verification.check(
                name,
                CheckResult(len(accepted) / len(identifiers), result["error"] or f"{len(accepted)}/{len(identifiers)} supported {rank} identifications", raw),
                weight=len(identifiers),
            )
    for rank in RANKS:
        verification.aggregate(f"{rank}_accuracy", inputs=rank_inputs[rank])
    verification.stat("submitted_specimens", result["submitted_count"])
    verification.stat("unknown_rows", result["unknown_rows"])
    verification.stat("duplicate_rows", result["duplicate_rows"])
    verification.stat("conflicting_specimens", result["conflicting_specimens"])
    verification.aggregate("overall", inputs=[f"{rank}_accuracy" for rank in RANKS], weights={f"{rank}_accuracy": WEIGHTS[rank] for rank in RANKS})
    verification.write()
