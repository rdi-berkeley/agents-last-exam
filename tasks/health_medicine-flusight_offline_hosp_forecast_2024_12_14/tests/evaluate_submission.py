"""FluSight evaluator based on v1.1's reference/evaluator_only/evaluate_submission.py.

The structural rules are v1.1's and every one is a gate: the exact eight-column header, 212
rows, reference_date 2024-12-14, horizon 1-4, target_end_date = reference_date + 7 * horizon,
the (location, target_end_date) keys of the truth with no duplicate, location_name as in the
truth, and point, lower_95 and upper_95 non-negative integers (as Python's int() reads the
field) with lower_95 <= point <= upper_95. Row order, quoting and line endings are free. The
metric is v1.1's: the mean single-interval 95% WIS over the 208 non-US rows,
(0.5 |y - point| + 0.025 IS) / 1.5 with IS = (upper - lower) + 40 (lower - y)+ + 40 (y - upper)+;
the four US rows are required but not scored.

Changes from v1.1:
- Reject extra cells beyond the eight named columns instead of silently ignoring them.
- The submission is decoded as utf-8-sig, so a UTF-8 byte-order mark (pandas
  encoding="utf-8-sig", spreadsheet exports) is accepted; v1.1 read the first header as
  "\\ufeffreference_date" and rejected the whole file.
- A submission that breaks a rule, or cannot be decoded or parsed as CSV at all, does not
  raise: evaluate_bytes() returns {"ok": False, "error": ...} and the verifier scores it 0.
- WIS is summed exactly, as (20 |y - point| + IS) / 60 in integers, which is the same formula,
  so a huge integer forecast scores 0 instead of overflowing a float.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

REFERENCE_DATE = "2024-12-14"
EXPECTED_FIELDS = [
    "reference_date",
    "location",
    "location_name",
    "horizon",
    "target_end_date",
    "point",
    "lower_95",
    "upper_95",
]
VALID_HORIZONS = {1, 2, 3, 4}
REFERENCE_DATE_OBJ = date.fromisoformat(REFERENCE_DATE)
# 2 / alpha for the central 95% interval (alpha = 0.05).
PENALTY = 40


class SubmissionError(ValueError):
    """The submission breaks a structural rule; it scores 0."""


def _show(value: object) -> str:
    """A short repr of an agent value for the report."""
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


def load_truth(truth_path: Path) -> dict:
    """The finalized counts, keyed by (location, target_end_date). A bad file raises."""
    truth = {}
    with truth_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        required = ["location", "location_name", "target_end_date", "observed_final", "weekly_rate"]
        if reader.fieldnames != required:
            raise ValueError(f"Unexpected truth columns: {reader.fieldnames}")
        for row in reader:
            key = (row["location"], row["target_end_date"])
            if key in truth:
                raise ValueError(f"Duplicate truth row for key {key}.")
            observed = float(row["observed_final"])
            if observed < 0 or observed != int(observed):
                raise ValueError(f"Truth count for {key} is not a non-negative integer: {observed}")
            truth[key] = {"location_name": row["location_name"], "observed_final": int(observed)}
    dates = {expected_target_end_date(h) for h in VALID_HORIZONS}
    locations = {location for location, _ in truth}
    if len(truth) != 212 or len(locations) != 53 or "US" not in locations or {d for _, d in truth} != dates:
        raise ValueError(f"Truth must hold 53 locations x 4 target weeks, got {len(truth)} rows")
    return truth


def parse_nonnegative_int(row: dict, name: str) -> int:
    value = row.get(name, "")
    if value is None or str(value).strip() == "":
        raise SubmissionError(f"Missing required field `{name}`.")
    try:
        parsed = int(str(value))
    except ValueError as e:
        raise SubmissionError(f"Field `{name}` must be an integer, got {_show(value)}.") from e
    if parsed < 0:
        raise SubmissionError(f"Field `{name}` must be non-negative, got {_show(parsed)}.")
    return parsed


def expected_target_end_date(horizon: int) -> str:
    return (REFERENCE_DATE_OBJ + timedelta(days=7 * horizon)).isoformat()


def _rows(data: bytes) -> list[dict]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise SubmissionError(f"Submission is not UTF-8 text: {e}") from e
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        if reader.fieldnames != EXPECTED_FIELDS:
            raise SubmissionError(f"Unexpected submission columns: {_show(reader.fieldnames)}")
        return list(reader)
    except csv.Error as e:
        raise SubmissionError(f"Submission is not a readable CSV: {e}") from e


def _validated(data: bytes, truth: dict) -> dict:
    rows = _rows(data)
    if len(rows) != len(truth):
        raise SubmissionError(f"Submission must contain exactly {len(truth)} rows, got {len(rows)}.")

    seen = {}
    for row_number, row in enumerate(rows, start=1):
        if None in row:
            raise SubmissionError(f"Data row {row_number} has more than {len(EXPECTED_FIELDS)} fields.")
        if row["reference_date"] != REFERENCE_DATE:
            raise SubmissionError(f"All rows must have reference_date={REFERENCE_DATE}.")

        try:
            horizon = int(str(row["horizon"]))
        except ValueError as e:
            raise SubmissionError(f"Invalid horizon value: {_show(row['horizon'])}") from e
        if horizon not in VALID_HORIZONS:
            raise SubmissionError(f"Horizon must be one of 1,2,3,4; got {_show(horizon)}.")

        expected_ted = expected_target_end_date(horizon)
        if row["target_end_date"] != expected_ted:
            raise SubmissionError(
                f"target_end_date must equal reference_date + horizon*7 days. "
                f"For horizon={horizon}, expected {expected_ted} but got {_show(row['target_end_date'])}."
            )

        key = (row["location"], row["target_end_date"])
        if key in seen:
            raise SubmissionError(f"Duplicate row for key {_show(key)}.")
        if key not in truth:
            raise SubmissionError(f"Unexpected row key {_show(key)}; expected keys must match hidden truth.")

        if row["location_name"] != truth[key]["location_name"]:
            raise SubmissionError(
                f"location_name mismatch for {key}: expected {truth[key]['location_name']!r}, "
                f"got {_show(row['location_name'])}."
            )

        point = parse_nonnegative_int(row, "point")
        lower = parse_nonnegative_int(row, "lower_95")
        upper = parse_nonnegative_int(row, "upper_95")
        if not (lower <= point <= upper):
            raise SubmissionError(f"Interval constraint violated for {key}: lower_95 <= point <= upper is required.")

        seen[key] = (point, lower, upper)

    # 212 distinct keys, each one of the truth's 212, is the whole key set.
    return seen


def _number(value: Fraction) -> float | str:
    """A JSON-safe float; a value past the float range is reported as text."""
    try:
        return float(value)
    except OverflowError:
        return "too large for a float"


def evaluate_bytes(data: bytes, truth: dict) -> dict:
    """Check the submission and compute v1.1's metrics; a broken submission returns ok False."""
    try:
        seen = _validated(data, truth)
    except SubmissionError as e:
        return {"ok": False, "error": str(e)}

    wis_sum = Fraction(0)
    wis_sum_all = Fraction(0)
    covered = covered_all = 0
    abs_sum = abs_sum_all = 0
    below = above = width_sum = 0
    scored = 0
    for key in sorted(truth):
        location, _ = key
        y = truth[key]["observed_final"]
        m, l, u = seen[key]
        interval_score = (u - l) + PENALTY * max(l - y, 0) + PENALTY * max(y - u, 0)
        abs_error = abs(y - m)
        wis = Fraction(20 * abs_error + interval_score, 60)
        hit = 1 if l <= y <= u else 0
        wis_sum_all += wis
        covered_all += hit
        abs_sum_all += abs_error
        if location != "US":
            scored += 1
            wis_sum += wis
            covered += hit
            abs_sum += abs_error
            below += y < l
            above += y > u
            width_sum += u - l

    n_all = len(truth)
    return {
        "ok": True,
        "scored_rows_excluding_us": scored,
        "all_rows": n_all,
        "mean_wis": wis_sum / scored,
        "primary_metric_mean_wis_95_excluding_us": _number(wis_sum / scored),
        "secondary_metric_coverage_95_excluding_us": covered / scored,
        "tertiary_metric_mae_excluding_us": _number(Fraction(abs_sum, scored)),
        "diagnostics": {
            "observations_below_95_excluding_us": below,
            "observations_above_95_excluding_us": above,
            "mean_interval_width_95_excluding_us": _number(Fraction(width_sum, scored)),
            "mean_wis_95_us_only": _number((wis_sum_all - wis_sum) / (n_all - scored)),
            "mean_wis_95_all_locations": _number(wis_sum_all / n_all),
            "coverage_95_all_locations": covered_all / n_all,
            "mae_all_locations": _number(Fraction(abs_sum_all, n_all)),
        },
    }
