"""Score difficulty_element_log.xlsx against the reference (assets/reference.json).

Based on v1.1's scripts/verify_outputs.py (2e91edd). Kept from v1.1: the first row is the
header, which must name the four instructed columns and nothing else; there must be exactly 8
non-blank element rows; credited_value is in tenths; and the 8 (FIG_code, credited_value)
pairs must match in order. The score is 1 or 0.

Changed:
- Keep the 7.0-7.2 check before reductions. Only the disputed hold and late rotations
  allow reduced credits, and only against the corresponding reference element.
- The workbook's first worksheet is read, where the instruction says the table goes, and the
  four columns are found by their header names, in any order. v1.1 read the active sheet and
  required the names in the listed order, neither of which its instruction said.
- The reference lists the elements in the order the video shows them (assets/reference.json
  gives the times). v1.1's key put the flair third, before the helicopter (A340) and the
  straddle cut (A148). The flair row accepts A309 or A319: both are Flair elements worth 0.9,
  and the footage does not settle which of the two was performed.
- FIG codes are compared with all whitespace removed and in upper case, so the Code of Points'
  own printed form "A 309" counts.
- Empty header cells (a styled but empty E1) are ignored. A non-blank cell in a column without
  one of the four names still fails, as a fifth column did in v1.1.
- A missing output, a directory, or a file that is not a readable XLSX scores 0 with a reason,
  where v1.1 raised.
- Check the distinctive movement in element_name, not exact prose. The code identifies the
  variant. Read saved cell results only; allow storage noise, not rounding to a different value.
  Report positional pair matches independently of the other checks and the binary reward.
- meets_minimum_standard must read as yes or no and
  agree with credited_value: yes exactly when the value is above 0, since the Code of Points
  (4.5, 4.7) gives no value to an element below its minimum requirement. Accepted spellings:
  a boolean, the number 1 or 0, or text that, ignoring case, surrounding whitespace and a
  final full stop, is one of YES_WORDS or NO_WORDS.
"""

from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

EXPECTED_HEADER = (
    "element_name",
    "FIG_code",
    "credited_value",
    "meets_minimum_standard",
)
EXPECTED_ROW_COUNT = 8
MIN_TOTAL = Decimal("7.0")
MAX_TOTAL = Decimal("7.2")
TENTH = Decimal("0.1")
STORAGE_NOISE = Decimal("1e-9")
LOWER_ROTATION = {"B589": "B588", "B5118": "B5117"}
MOVEMENT_FAMILY = {lower: base for base, lower in LOWER_ROTATION.items()}
MOVEMENT_FAMILY["A319"] = "A309"

MOVEMENTS = {
    "B469": r"(?:off\s*axis|off\s*axial|oaj|oa jump)",
    "A270": r"(?:planche|planch|pl\s+.*wenson)",
    "A340": r"(?:helicopter|heli|copter)",
    "A148": r"(?:stradd?le\s*cut|strad\s+cut|cut\s+(?:in\s+)?straddle)",
    "A309": r"(?:air\s*)?fl(?:air|are)s?",
    "B589": r"(?:pike|piked|pikejump)",
    "A157": r"(?:hi(?:gh)?\s*v|explosive\s+v)",
    "B5118": r"(?:straddlejump|strad(?:dled?)?\b.*\b(?:jump|jmp|leap)|jump\b.*\bstraddle)",
}

ROTATIONS = {
    "B469": (540,), "A340": (360, 360), "A148": (180,),
    "A309": (180, 360), "B589": (360, 180), "A157": (180,), "B5118": (360,),
    "B588": (180, 180), "B5117": (180,),
}
ANGLES = {"half": 180, "1/2": 180, "0.5": 180, "full": 360, "1/1": 360,
          "1 1/2": 540, "3/2": 540, "1.5": 540, "one and a half": 540,
          "one and half": 540, "one and one half": 540, "1 and 1/2": 540, "1 and a half": 540,
          "double": 720, "2/1": 720, "2": 720}
ANGLE_PATTERN = re.compile(
    r"(?<![\w./])(" + "|".join(map(re.escape, sorted(ANGLES, key=len, reverse=True)))
    + r"|\d{2,3})(?:\s*(?:°|deg(?:rees?)?))?\s*(?:airborne\s+)?(turn|twist)s?\b"
)

YES_WORDS = {"y", "yes", "true", "t", "1", "1.0", "met", "meets", "pass", "passed", "ok", "✓", "✔"}
NO_WORDS = {"n", "no", "false", "f", "0", "0.0", "not met", "unmet", "does not meet", "fail",
            "failed", "✗", "✘"}


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _code(value: Any) -> str:
    """A FIG code without any whitespace, in upper case."""
    return "" if _is_blank(value) else re.sub(r"\s+", "", str(value)).upper()


def _credit(value: Any) -> Decimal:
    if _is_blank(value) or isinstance(value, bool):
        raise ValueError(f"credited_value is not a number: {value!r}")
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite():
            raise ValueError
        rounded = number.quantize(TENTH)
    except (InvalidOperation, ValueError):
        raise ValueError(f"credited_value is not a number: {str(value)[:40]!r}") from None
    if abs(number - rounded) > STORAGE_NOISE:
        raise ValueError("credited_value is not in tenths")
    return rounded


def _name_matches(name: Any, code: str) -> bool:
    """Recognize the principal movement and reject common explicit variant conflicts."""
    text = unicodedata.normalize("NFKC", str(name).replace("½", " 1/2")).casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"[\s_\-‐‑–—]+", " ", text.replace("⁄", "/"))
    text = re.sub(r"(?<=\d) */ *(?=\d)", "/", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    words = re.sub(r"[^a-z0-9]+", " ", text)
    family = MOVEMENT_FAMILY.get(code, code)
    if family not in MOVEMENTS:
        raise RuntimeError(f"No movement check for reference code {code}")
    found = {key for key, pattern in MOVEMENTS.items() if re.search(rf"\b{pattern}\b", words)}
    if found != {family}:
        return False
    if re.search(r"\b(?:to|into|lands? in) (?:a |the )?(?:vertical |frontal )?split\b", words):
        return False
    if code != "A270" and re.search(r"\bwenson\b", words):
        return False
    if code == "A270" and re.search(r"\b(?:frontal split|legs together) planche\b", words):
        return False
    if code == "A157":
        if re.search(r"\b(?:reverse (?:tuck )?cut|static)\b", words):
            return False
        if re.fullmatch(r"hi(?:gh)?\s*v support", words.strip()):
            return False
    air_flair = re.search(r"\bair\s*fl(?:air|are)s?\b", words)
    if code == "A309" and air_flair:
        return False
    rotations = ANGLE_PATTERN.findall(text)
    if code == "A319" and rotations and not air_flair:
        return False
    if code in ROTATIONS and rotations:
        expected = ROTATIONS[code]
        turns = [ANGLES[angle] if angle in ANGLES else int(angle) for angle, _ in rotations]
        if len(expected) == 2 and len(turns) == 1:
            component = expected[0] if rotations[0][1] == "turn" else expected[1]
            if code == "B588" and rotations[0][1] == "turn":
                return turns[0] == component
            return turns[0] in (component, sum(expected))
        if len(expected) == 2 and len(turns) == 2:
            if rotations[0][1] != rotations[1][1]:
                return tuple(turns if rotations[0][1] == "turn" else turns[::-1]) == expected
            return sorted(turns) == sorted(expected)
        return all(angle in (*expected, sum(expected)) for angle in turns)
    return True


def _flag(value: Any) -> bool | None:
    """meets_minimum_standard as yes (True) or no (False); None when it reads as neither."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return {1: True, 0: False}.get(value)
    if isinstance(value, str):
        text = re.sub(r"\s+", " ", value.strip().lower()).rstrip(".")
        if text in YES_WORDS:
            return True
        if text in NO_WORDS:
            return False
    return None


def _read_rows(path: Path) -> list[list[Any]]:
    workbook = load_workbook(path, data_only=True, keep_links=False)
    if not workbook.worksheets:
        return []
    rows = [list(row) for row in workbook.worksheets[0].iter_rows(values_only=True)]
    formulas = load_workbook(path, data_only=False, keep_links=False)
    for row in formulas.worksheets[0].iter_rows():
        for cell in row:
            if cell.data_type == "f" and _is_blank(rows[cell.row - 1][cell.column - 1]):
                rows[cell.row - 1][cell.column - 1] = MissingResult(cell.coordinate)
    while rows and all(_is_blank(cell) for cell in rows[-1]):
        rows.pop()
    return rows


class MissingResult:
    def __init__(self, address: str):
        self.address = address


def _parse(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"ok": False, "reason": "missing output"}
    if not path.is_file():
        return {"ok": False, "reason": "output is not a file"}
    try:
        rows = _read_rows(path)
    except Exception as error:  # noqa: BLE001 - any file openpyxl cannot read scores 0
        return {"ok": False, "reason": f"unreadable workbook: {type(error).__name__}"}
    if not rows:
        return {"ok": False, "reason": "workbook is empty"}

    for cell in rows[0]:
        if isinstance(cell, MissingResult):
            return {"ok": False, "reason": "formula has no saved value", "cell": cell.address}
    header = ["" if cell is None else str(cell).strip() for cell in rows[0]]
    named = [h for h in header if h != ""]
    if sorted(named) != sorted(EXPECTED_HEADER):  # each of the four names once, nothing else
        return {"ok": False, "reason": "header mismatch", "expected_header": list(EXPECTED_HEADER),
                "actual_header": [h[:60] for h in named[:10]]}
    columns = [header.index(name) for name in EXPECTED_HEADER]

    data_rows = [row for row in rows[1:] if any(not _is_blank(cell) for cell in row)]
    parsed = []
    problems = []
    for index, row in enumerate(data_rows, start=1):
        if any(not _is_blank(cell) for pos, cell in enumerate(row) if pos not in columns):
            problems.append({"reason": "data outside the four columns", "row_index": index})
        for cell in row:
            if isinstance(cell, MissingResult):
                problems.append({"reason": "formula has no saved value", "cell": cell.address})
        name, code, value, flag = (row[pos] for pos in columns)
        try:
            credit = _credit(value)
        except ValueError as error:
            problems.append({"reason": str(error), "row_index": index})
            credit = None
        if _is_blank(name):
            problems.append({"reason": "element_name is blank", "row_index": index})
        meets = _flag(flag)
        if meets is None:
            problems.append({"reason": "meets_minimum_standard is not yes or no",
                             "row_index": index, "value": str(flag)[:40]})
        elif credit is not None and meets != (credit > 0):
            problems.append({"reason": "meets_minimum_standard disagrees with credited_value",
                             "row_index": index, "credited_value": float(credit)})
        parsed.append((_code(code), credit, name))
    return {"ok": True, "rows": parsed, "problems": problems}


def load_reference(path: Path) -> list[tuple[set[str], Decimal]]:
    elements = json.loads(path.read_text(encoding="utf-8"))["elements"]
    reference = [({_code(code) for code in element["codes"]}, _credit(element["value"]))
                 for element in elements]
    if len(reference) != EXPECTED_ROW_COUNT:
        raise RuntimeError(f"reference has {len(reference)} elements")
    return reference


def _accepted_pairs(codes: set[str], expected: Decimal) -> set[tuple[str, Decimal]]:
    pairs = {(code, expected) for code in codes}
    if "A270" in codes:
        pairs.add(("A270", Decimal(0)))
    for code in codes & LOWER_ROTATION.keys():
        reduced = expected - TENTH
        pairs.update(((code, reduced), (LOWER_ROTATION[code], reduced)))
    return pairs


def score_output(output: Path, reference_path: Path) -> dict[str, Any]:
    reference = load_reference(reference_path)
    agent = _parse(output)
    if not agent["ok"]:
        return {"score": 0.0, **{k: v for k, v in agent.items() if k != "ok"}}

    rows = agent["rows"]
    matches = [(code, credit) in _accepted_pairs(codes, expected)
               for (code, credit, _), (codes, expected) in zip(rows, reference)]
    report = {"score": 0.0, "ordered_pair_matches": sum(matches),
              "expected_rows": len(reference), "actual_rows": len(rows)}
    if len(rows) != len(reference):
        return {**report, "reason": "row_count_mismatch"}
    if agent["problems"]:
        return {**report, **agent["problems"][0]}

    total = sum(credit for _, credit, _ in rows)
    report["credited_total"] = float(total)
    reductions = sum(expected - credit for matched, (_, credit, _), (_, expected)
                     in zip(matches, rows, reference) if matched)
    if not MIN_TOTAL <= total + reductions <= MAX_TOTAL:
        return {**report, "reason": "credited_total out of range"}
    if not all(matches):
        first = matches.index(False)
        code, credit, _ = rows[first]
        return {**report, "reason": "ordered_match_failed", "mismatch_index": first + 1,
                "agent_row": [code[:20], float(credit)]}
    for index, (code, _, name) in enumerate(rows, start=1):
        if not _name_matches(name, code):
            return {**report, "reason": "element_name does not identify the coded movement",
                    "row_index": index}
    return {**report, "score": 1.0, "reason": "pass", "row_count": len(rows)}
