"""Score an ar_full outcome: the selected filings (file half) and final_dataset.xlsx (data half).

Both halves are v1.1's: 50 points each, 5 points off per error, so ten errors empty a half.

File half: every file_list entry must be in output/downloads under its own name, byte for
byte the edition the instruction's rule selects (SHA-256 against assets/reference.json). A
missing or different file is one error.

Data half: hidden samples of (person, column) cells, each unique pair counted once, plus the
instruction's structural rules. Errors are
- a sampled cell that does not match;
- each sheet beyond the first, each required column missing and each column beyond the 21;
- each row for a person an earlier row already gives;
- each nonempty row without a key on the required or optional roster;
- each person on the required roster (all issuers, with the designating file and page)
  who has no row. A roster person may be keyed by any of the person's name forms, as above, and two
  rows for one roster person under different forms are a repeated row.
A person whose documents give both a foreign and a Chinese name (assets/reference.json
"aliases": the issuer's short name and the two names, with the file and page that print them)
may be keyed and named by either name alone, either with the other in brackets, or both run
together; a row under any of these forms is that person's row, so two rows for one person under
different forms are a repeated row.
Comparison, as the instruction states it: text is compared after Unicode NFKC and with all
whitespace removed; 识别码 and 姓名 also ignore letter case; 国籍 accepts the country alone or
followed by 籍 or 国籍 (中国, 中国籍, 中国国籍); 证券代码 compares as a number; every other
numeric column must lie within 0.01 of the reference; 简历 must equal, after the same
normalization and with a leading list number (1、 1. （1） 1） or a circled ①) and then a leading
name (and 先生/女士 and one punctuation mark) removed, one of the person's biography entries in
the listed documents. alternatives.json and disclosures.csv supplement assets/reference.json.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import unicodedata
from itertools import combinations
from pathlib import Path
from typing import Any, Sequence

COLUMNS = ["识别码", "证券代码", "股票简称", "姓名", "性别", "年龄", "国籍", "最高学历", "简历"] + [
    f"{y}{k}" for k in ("薪酬", "持股") for y in range(2019, 2025)]
NUMERIC = {"年龄", "最高学历"} | {f"{y}{k}" for k in ("薪酬", "持股") for y in range(2019, 2025)}
TOLERANCE = 0.01
POINTS, PENALTY = 50, 5
WS = re.compile(r"\s+")
HAN = re.compile(r"[\u3400-\u9fff]")
UNCACHED = "(formula without saved result)"


def norm_text(value: Any) -> str:
    return WS.sub("", unicodedata.normalize("NFKC", str(value)))


def norm_key(value: Any) -> str:
    return norm_text(value).casefold()


def name_forms(names: Sequence[str]) -> set[str]:
    """The accepted spellings of a person with a foreign and a Chinese name, as norm_key values:
    either name alone, either with the other in brackets, and both run together."""
    forms = {norm_key(name) for name in names}
    for first, second in combinations(sorted(forms), 2):
        if bool(HAN.search(first)) != bool(HAN.search(second)):
            forms.update((f"{first}({second})", f"{second}({first})", first + second, second + first))
    return forms


def strip_name(text: str, name: str, aliases: Sequence[str] = ()) -> str:
    """Drop a leading name (any accepted form, or one Latin word of it), (离任), 先生/女士 and one punctuation mark, twice."""
    alias = re.match(r"^(.*?)[(（]([^)）]+)[)）]$", str(name).strip())
    parts = [str(name)] + ([alias.group(1), alias.group(2)] if alias else []) + list(aliases)
    words = {w.casefold() for p in parts for w in p.split() if len(w) >= 3 and re.fullmatch(r"[A-Za-z\-]+", w)}
    forms = name_forms(aliases)
    variants = sorted({norm_key(p) for p in parts} | forms | words, key=len, reverse=True)
    for _ in range(2):
        low = text.casefold()
        hit = next((v for v in variants if v and low.startswith(v)), None)
        if hit is None:
            break
        text = text[len(hit):]
        text = re.sub(r"^[(（][^)）]{1,12}[)）]", "", text)
        text = re.sub(r"^(先生|女士|博士)", "", text)
        text = re.sub(r"^[：:，,、]", "", text)
    return text


CIRCLED = re.compile(r"^[①-⑳⓫-⓴⓵-⓾❶-➓㉑-㉟㊱-㊿]")
LIST_NUMBER = re.compile(r"^(?:\d{1,3}[、.)]|\(\d{1,3}\))")


def strip_list_number(value: Any) -> str:
    """norm_text of a 简历 without a leading list number such as 1、, 1., （1）, 1） or ①, which a
    prospectus prints before each person's paragraph. Circled numbers are removed before NFKC,
    which would turn ① into a bare 1; fullwidth forms become 1、 1. (1) 1) under NFKC."""
    return LIST_NUMBER.sub("", norm_text(CIRCLED.sub("", str(value).lstrip())))


def norm_bio(value: Any, name: str, aliases: Sequence[str] = ()) -> str:
    return strip_name(strip_list_number(value), name, aliases)


def nationality_forms(value: Any) -> set[str]:
    """The accepted spellings of a reference country: 中国, 中国籍 and 中国国籍."""
    v = norm_text(value)
    return {v, v + "籍", v + "国籍"}


def blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and norm_text(value).casefold() in ("", "nan", "none", "null")


def populated(value: Any) -> bool:
    return not blank(value) and value != UNCACHED


def number(value: Any) -> float | None:
    if isinstance(value, bool) or blank(value):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    text = norm_text(value).replace(",", "")
    try:
        result = float(text)
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def cell_matches(sample: dict[str, Any], actual: Any, alias: dict[str, Any] | None = None) -> bool:
    """Match a sampled value using the same documented names as the roster."""
    column = sample["column"]
    if sample.get("value") is None and column in NUMERIC:
        return blank(actual)
    if blank(actual):
        return False
    if column == "简历":
        return norm_bio(actual, sample["person_name"], alias["names"] if alias else ()) in set(sample["versions"])
    if column == "证券代码":
        got = number(actual)
        return got is not None and got == float(sample["value"])
    if column in NUMERIC:
        got = number(actual)
        return got is not None and abs(got - float(sample["value"])) < TOLERANCE
    if column == "姓名":
        return norm_key(actual) in {norm_key(sample["value"])} | (name_forms(alias["names"]) if alias else set())
    if column == "识别码":
        return norm_key(actual) in {norm_key(sample["value"])} | (alias_keys(alias) if alias else set())
    if column == "国籍":
        return norm_text(actual) in nationality_forms(sample["value"])
    return norm_text(actual) == norm_text(sample["value"])


def alias_keys(alias: dict[str, Any]) -> set[str]:
    """Every accepted 识别码 of a person with a foreign and a Chinese name, as norm_key values."""
    return {norm_key(alias["stock"]) + f for f in name_forms(alias["names"])}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def score_files(downloads: Path, files: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not files:
        raise ValueError("the reference lists no files")
    missing, different = [], []
    for name, expected in sorted(files.items()):
        path = downloads / name
        if not path.is_file() or path.is_symlink():
            missing.append(name)
        elif path.stat().st_size != expected["size"] or sha256(path) != expected["sha256"]:
            different.append(name)
    errors = len(missing) + len(different)
    return {"file_score": max(0, POINTS - PENALTY * errors), "files_expected": len(files),
            "file_errors": errors, "files_correct": len(files) - errors,
            "files_missing": len(missing), "files_different": len(different),
            "missing_examples": missing[:20], "different_examples": different[:20]}


def read_workbook(path: Path) -> tuple[list[str], list[list[Any]]]:
    """Use saved results; mark uncached formulas so they cannot pass as missing data."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        names = list(book.sheetnames)
        rows = [["" if cell.data_type == "str" and cell.value is None else cell.value for cell in row]
                for row in book[names[0]].iter_rows()] if names else []
    finally:
        book.close()
    if names:
        formulas = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            for values, cells in zip(rows, formulas[names[0]].iter_rows(), strict=True):
                for pos, cell in enumerate(cells):
                    if cell.data_type == "f" and values[pos] is None:
                        values[pos] = UNCACHED
        finally:
            formulas.close()
    return names, rows


def roster_keys(person: dict[str, Any]) -> set[str]:
    return alias_keys({"stock": person["stock"], "names": person["forms"]})


def load_reference(path: Path) -> dict[str, Any]:
    reference = json.loads(path.read_text(encoding="utf-8"))
    folder = Path(__file__).resolve().parent
    alternatives = json.loads((folder / "alternatives.json").read_text(encoding="utf-8"))
    reference["optional_roster"] = alternatives["optional_roster"]
    biographies = {sample["row_id"]: sample for sample in reference["samples"] if sample["column"] == "简历"}
    for entry in alternatives["biographies"]:
        sample = biographies[entry["row_id"]]
        sample["versions"].append(norm_bio(entry["text"], sample["person_name"]))
        sample["sources"].append(entry["file"])
    with (folder / "disclosures.csv").open(encoding="utf-8", newline="") as handle:
        for sample in csv.DictReader(handle):
            sample["value"] = sample["value"] or None
            reference["samples"].append(sample)
    return reference


def roster_index(reference: dict[str, Any]):
    required, aliases, person_of = {}, {}, {}
    for group in ("roster", "optional_roster"):
        for person in reference.get(group, []):
            label = person["stock"] + person["forms"][0]
            identity = norm_key(label)
            if group == "roster":
                required[identity] = label
            aliases[identity] = {"stock": person["stock"], "names": person["forms"]}
            for key in roster_keys(person):
                if key in person_of:
                    raise ValueError(f"ambiguous roster key: {key}")
                person_of[key] = identity
    for alias in reference.get("aliases", []):
        identity = person_of[norm_key(alias["row_id"])]
        if not alias_keys(alias) <= alias_keys(aliases[identity]):
            raise ValueError(f"alias missing from roster: {identity}")
    return required, aliases, person_of


def header_offset(rows: list[list[Any]]) -> int:
    occupied = (offset for offset, row in enumerate(rows) if any(not blank(value) for value in row))
    first = next(occupied, None)
    if first is None:
        return 0
    if sum(not blank(value) for value in rows[first]) == 1:
        second = next(occupied, None)
        if second is not None and any(norm_text(value) in COLUMNS for value in rows[second]):
            return second
    return first


def score_workbook(path: Path, reference: dict[str, Any]) -> dict[str, Any]:
    required, aliases, person_of = roster_index(reference)
    samples = {}
    for sample in reference["samples"]:
        identity = person_of[norm_key(sample["row_id"])]
        pair = (identity, sample["column"])
        if identity not in required or pair in samples:
            raise ValueError(f"invalid or duplicate reference sample: {pair}")
        samples[pair] = sample
    if not samples or not required:
        raise ValueError("the reference needs samples and a required roster")
    report = {"samples": len(samples), "negatives": len(reference["negatives"]), "roster": len(required)}
    if not path.is_file():
        return {**report, "data_score": 0, "data_note": "final_dataset.xlsx is missing"}
    try:
        sheets, rows = read_workbook(path)
    except Exception as exc:  # noqa: BLE001 - an unreadable workbook is the agent's failure
        return {**report, "data_score": 0, "data_note": f"final_dataset.xlsx is unreadable: {type(exc).__name__}"}
    while rows and all(blank(v) for v in rows[-1]):
        rows.pop()
    offset = header_offset(rows)
    header = [norm_text(value) if not blank(value) else "" for value in (rows[offset] if rows else [])]
    body = rows[offset + 1:]
    # a column with no header and no value anywhere is not a column
    used = [i for i, h in enumerate(header) if h or any(i < len(r) and not blank(r[i]) for r in body)]
    names = [header[i] for i in used]
    index = {}
    for i in used:
        index.setdefault(header[i], i)
    structural = []
    if len(sheets) > 1:
        structural += [f"extra sheet {s}" for s in sheets[1:]]
    structural += [f"missing column {c}" for c in COLUMNS if c not in index]
    seen_cols = set()
    for h in names:
        if h not in COLUMNS or h in seen_cols:
            structural.append(f"extra column {h or '(no header)'}")
        seen_cols.add(h)

    def value_at(row, column):
        position = index.get(column)
        return row[position] if row is not None and position is not None and position < len(row) else None

    by_key: dict[str, list[Any]] = {}
    duplicates = unkeyed = 0
    extra = []
    for line, row in enumerate(body, offset + 2):
        if all(blank(value) for value in row):
            continue
        identifier = value_at(row, "识别码")
        if blank(identifier):
            unkeyed += 1
            extra.append(f"(row {line}: missing identifier)")
            continue
        key = norm_key(identifier)
        identity = person_of.get(key, key)
        if identity in by_key:
            duplicates += 1
            continue
        by_key[identity] = row
        if key not in person_of:
            extra.append(str(identifier))
    structure_errors = len(structural) + duplicates
    if duplicates:
        structural.append(f"{duplicates} rows repeat an earlier row's person")
    wrong = 0
    examples = []
    disclosed = filled = 0
    for (identity, column), sample in samples.items():
        row = by_key.get(identity)
        actual = value_at(row, column)
        if column not in COLUMNS[:4] and sample.get("value") is not None:
            disclosed += 1
            filled += populated(actual)
        if row is None or column not in index or not cell_matches(sample, actual, aliases[identity]):
            wrong += 1
            if len(examples) < 30:
                shown = actual if isinstance(actual, (str, int, bool)) or actual is None else str(actual)
                examples.append({"row_id": sample["row_id"], "column": column,
                                 "actual": shown if row is not None else "(no such row)"})
    absent = [label for identity, label in required.items() if identity not in by_key]
    filled_counts = [sum(populated(value_at(by_key[identity], col)) for col in COLUMNS[4:])
                     for identity in required.keys() & by_key.keys()]
    errors = wrong + structure_errors + len(extra) + len(absent)
    return {**report, "data_score": max(0, POINTS - PENALTY * errors), "data_errors": errors,
            "samples_wrong": wrong, "samples_correct": len(samples) - wrong,
            "disclosed_samples": disclosed, "disclosed_samples_filled": filled,
            "required_nonidentity_filled": sum(filled_counts), "identity_only_rows": filled_counts.count(0),
            "uncached_formulas": sum(row.count(UNCACHED) for row in rows),
            "structural_errors": structural, "structural_error_count": structure_errors,
            "duplicate_rows": duplicates, "non_core_rows": extra[:30], "extra_rows": len(extra),
            "unkeyed_rows": unkeyed, "roster_missing": absent, "roster_present": len(required) - len(absent),
            "optional_present": len((aliases.keys() - required.keys()) & by_key.keys()),
            "rows": len(by_key) + duplicates + unkeyed, "wrong_examples": examples}


def score(output: Path, reference: dict[str, Any]) -> dict[str, Any]:
    files = score_files(output / "downloads", reference["files"])
    data = score_workbook(output / "final_dataset.xlsx", reference)
    total = (files["file_score"] + data["data_score"]) / 100
    return {"reward": min(1.0, max(0.0, total)), **files, **data}
