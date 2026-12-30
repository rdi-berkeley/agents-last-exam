"""v1.1's delivery rubric (verification.py and delivery_scoring.py of the source Task), applied
to the evaluator's own native replay of the submitted family.

Changes from v1.1, each a defect the rebuild fixes:
- case_summary.csv agrees with answer.json when each response differs by at most
  CSV_TOLERANCE_MM (v1.1 required bit-equal numbers, so a CSV written with 6 decimals lost
  the summary); the responses themselves are checked against the replay as before.
- Any unreadable deliverable (bad UTF-8, a JSON list where an object belongs, malformed rows)
  counts as missing or disagreeing; v1.1 raised TypeError on some of them.
- A position whose replayed response lies within TIE_TOLERANCE_MM of the minimum is a tied best
  position (v1.1: exact ties only), since the five positions' maxima often differ by less than
  0.01 mm.
- The images and the memo keep v1.1's checks and weights (0.10, 0.06), and each item also needs
  the LLM Judge's approval (presentation.py), applied by judged_score after the Judge has run.
Comparative errors and the saved-case handoff are also checked at the original rubric weights.
"""

import csv
import io
import json
import math
import re
from itertools import combinations
from pathlib import Path

from presentation import MEMO_LIMIT_CHARS

CASES = tuple(f"pos_{position}m" for position in range(5))
QUANTITIES = ('max_settlement_mm', 'max_disp_mm')
RESPONSES = tuple(
    f"{case}_max_{quantity}_mm" for quantity in ("settlement", "disp") for case in CASES
)
DERIVED = (
    "reduction_0m_to_2m_percent",
    "increase_2m_to_4m_percent",
    "best_support_position_for_minimum_settlement_m",
    "best_support_position_for_minimum_disp_m",
)
REQUIRED_IMAGES = (
    "pos_0m_output_view.png",
    "pos_2m_output_view.png",
    "pos_4m_output_view.png",
    "settlement_vs_support_position.png",
    "lateral_disp_vs_support_position.png",
)
ROOT_DELIVERABLES = (
    "answer.json",
    "case_summary.csv",
    "support_position_engineering_memo.md",
    *REQUIRED_IMAGES,
)
FAMILY_FILES = ("family.json", "model.mdpa", "Materials.json")
RAW_TABLES = ("monitoring.csv", "monitoring.tsv", "independent_monitors.json")
# delivery_schema.md: CSV cells may be rounded; 0.005 mm is far below the 0.30 mm response
# tolerance and far above any print rounding (v1.1 runs wrote 6 to 12 digits).
CSV_TOLERANCE_MM = 0.005
# delivery_schema.md: positions within the same 0.005 mm of a response's minimum are tied best.
TIE_TOLERANCE_MM = 0.005
# The figure copies the Judge sees: RGB on white, at most this many pixels on a side.
JUDGE_IMAGE_SIDE = 2048


def parse_json(content):
    def unique_pairs(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError(f"Duplicate JSON member: {name}")
            result[name] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"Nonfinite JSON constant: {value}")

    if isinstance(content, bytes):
        content = content.decode("utf-8")
    return json.loads(content, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)


def read_answer(content):
    answer = parse_json(content)
    if not isinstance(answer, dict) or not set(RESPONSES + DERIVED).issubset(answer):
        raise ValueError("Answer must contain all fourteen required fields")
    for name in RESPONSES + DERIVED:
        value = answer[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError(f"Expected finite JSON number for {name}")
    if any(answer[name] <= 0 for name in RESPONSES):
        raise ValueError("Response magnitudes must be positive")
    if any(answer[name] not in range(5) for name in DERIVED[2:]):
        raise ValueError("Best positions must be integers from 0 through 4")
    return answer


def read_csv(content, answer):
    """Return uniquely identified rows agreeing with the answer."""
    if isinstance(content, bytes):
        content = content.decode("utf-8")
    reader = csv.DictReader(io.StringIO(content))
    required = {"case_label", "support_position_m", "max_settlement_mm", "max_disp_mm"}
    if (
        not reader.fieldnames
        or len(set(reader.fieldnames)) != len(reader.fieldnames)
        or not required.issubset(reader.fieldnames)
    ):
        raise ValueError("Missing or duplicate case-summary columns")
    rows = {}
    seen = set()
    unknown = False
    for row in reader:
        case = row["case_label"]
        if case not in CASES:
            unknown = True
            continue
        if case in seen:
            rows.pop(case, None)
            continue
        seen.add(case)
        if None in row or any(row[name] is None for name in required):
            continue
        try:
            if float(row['support_position_m']) != CASES.index(case):
                continue
            values = {key: float(row[key]) for key in QUANTITIES}
        except ValueError:
            continue
        if all(abs(value - answer[f'{case}_{key}']) <= CSV_TOLERANCE_MM + 1e-10
               for key, value in values.items()):
            rows[case] = values
    if unknown and len(rows) == len(CASES):
        raise ValueError('Extraneous case in the five-case summary')
    return rows


def reference_answer(cases):
    if set(cases) != set(CASES):
        raise ValueError("All five independently replayed cases are required")
    result = {}
    minima = {}
    for quantity in ("settlement", "disp"):
        values = [float(cases[case][f"max_{quantity}_mm"]) for case in CASES]
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError("Replay contains nonpositive or nonfinite response magnitudes")
        for case, value in zip(CASES, values):
            result[f"{case}_max_{quantity}_mm"] = value
        minimum = min(values)
        minima[f"best_support_position_for_minimum_{quantity}_m"] = [
            position
            for position, value in enumerate(values)
            if value - minimum <= TIE_TOLERANCE_MM + 1e-10
        ]
    settlement = [result[f"{case}_max_settlement_mm"] for case in CASES]
    result[DERIVED[0]] = round((settlement[0] - settlement[2]) / settlement[0] * 100, 1)
    result[DERIVED[1]] = round((settlement[4] - settlement[2]) / settlement[2] * 100, 1)
    result.update({key: positions[0] for key, positions in minima.items()})
    return result, minima


def answer_cases(answer):
    return {case: {key: answer[f"{case}_{key}"] for key in ("max_settlement_mm", "max_disp_mm")}
            for case in CASES}


def raw_maxima(table):
    return {
        "max_settlement_mm": 1000 * max(max(0, -float(row['u_m'][2])) for row in table['stations']),
        "max_disp_mm": 1000 * max(math.hypot(*map(float, row['u_m'][:2])) for row in table['profiles']),
    }


def comparison_errors(actual, replay, evidence=None):
    errors = {}
    for key in ("max_settlement_mm", "max_disp_mm"):
        residual = {case: actual[case][key] - replay[case][key] for case in actual}

        def difference(case, other):
            change = replay[case][key] - replay[other][key]
            return abs(residual[case] - residual[other]), max(TIE_TOLERANCE_MM, 0.05 * abs(change))

        def agrees(group):
            for pair in combinations(group, 2):
                error, limit = difference(*pair)
                if error > limit + 1e-10:
                    return False
            return True

        eligible = [case for case in CASES if case in actual
                    and (evidence is None or evidence[case][key])
                    and abs(residual[case]) <= max(0.30, 0.05 * replay[case][key])]
        anchors = max((group for size in range(len(eligible)+1)
                       for group in combinations(eligible, size) if agrees(group)),
                      key=lambda group: (len(group), -sum(abs(residual[case]) for case in group)))
        for case in actual:
            worst = max(((other, *difference(case, other)) for other in anchors or actual),
                        key=lambda row: row[1] / row[2])
            errors[f"{case}_{key}"] = {
                "vs": worst[0], "error_mm": worst[1], "limit_mm": worst[2],
                "level_error_mm": residual[case], "passed": case in anchors,
            }
    return errors


def normalize_monitor_table(content, suffix):
    """A raw DBC/CX table in one of native_interface.md's formats; ValueError otherwise."""
    try:
        if suffix == ".json":
            data = parse_json(content)
            result = {table: data.get(table, []) for table in ("stations", "profiles")}
            if not all(
                isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
                for rows in result.values()
            ):
                raise ValueError("Raw monitor JSON tables must be lists of row objects")
            return result
        if isinstance(content, bytes):
            content = content.decode("utf-8")
        reader = csv.DictReader(io.StringIO(content), delimiter="\t" if suffix == ".tsv" else ",")
        required = {"monitor", "x_m", "y_m", "z_m", "ux_mm", "uy_mm", "uz_mm"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("Unsupported raw monitor table columns")
        result = {"stations": [], "profiles": []}
        for row in reader:
            name = row["monitor"]
            table = "stations" if name.startswith("DBC") else "profiles"
            result[table].append(
                {
                    "monitor": name,
                    "xyz_m": [float(row[f"{axis}_m"]) for axis in "xyz"],
                    "u_m": [float(row[f"u{axis}_mm"]) / 1000 for axis in "xyz"],
                }
            )
        return result
    except ValueError:
        raise
    except Exception as error:  # any other malformation is an unsupported table (v1.1 crashed)
        raise ValueError(f"Unreadable raw monitor table: {type(error).__name__}: {error}") from error


def find_raw_table(model_root, case):
    """Prefer a readable table with both row groups to a single-group partial delivery."""
    model_root = Path(model_root)
    partial = (None, None)
    for directory in (model_root / "results" / case, model_root / case):
        for name in RAW_TABLES:
            path = directory / name
            if path.is_symlink() or not path.is_file():
                continue
            try:
                table = normalize_monitor_table(path.read_bytes(), path.suffix)
                if all(
                    isinstance(row['monitor'], str)
                    and len(row['xyz_m']) == len(row['u_m']) == 3
                    and all(math.isfinite(float(value)) for value in (*row['xyz_m'], *row['u_m']))
                    for rows in table.values() for row in rows
                ):
                    if table['stations'] and table['profiles']:
                        return path, table
                    if any(table.values()) and partial[0] is None:
                        partial = (path, table)
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                continue
    return partial


def monitor_evidence(table, native):
    """Check which registered series were delivered; accuracy is scored separately."""
    available = dict.fromkeys(QUANTITIES, False)
    if table is None:
        return available
    for key, group in zip(QUANTITIES, ('stations', 'profiles')):
        locations = {row['monitor']: row['xyz_m'] for row in native[group]}
        heights = {name: set() for name in locations}
        axes = 3 if group == 'stations' else 2
        positive = False
        for row in table[group]:
            name = row['monitor']
            point = list(map(float, row['xyz_m']))
            if name not in locations or any(abs(point[axis] - locations[name][axis]) > 1e-6
                                            for axis in range(axes)):
                break
            if group == 'stations' and heights[name]:
                break
            ux, uy, uz = map(float, row['u_m'])
            positive |= uz < 0 if group == 'stations' else ux != 0 or uy != 0
            heights[name].add(point[2])
        else:
            count = 1 if group == 'stations' else 2
            available[key] = positive and all(len(levels) >= count for levels in heights.values())
    return available


def missing_evidence(evidence):
    dependencies = {f'{case}_{key}': [(case, key)] for case in CASES for key in QUANTITIES}
    for name, positions in zip(DERIVED[:2], ((0, 2), (2, 4))):
        dependencies[name] = [(CASES[pos], QUANTITIES[0]) for pos in positions]
    for name, key in zip(DERIVED[2:], QUANTITIES):
        dependencies[name] = [(case, key) for case in CASES]
    return {name: [case for case, key in pairs if not evidence[case][key]]
            for name, pairs in dependencies.items()}


def compare_monitors(reported, native):
    """Allow different sampling densities while checking full physical profiles."""
    import numpy as np

    for table, prefix in (("stations", "DBC"), ("profiles", "CX")):
        rows = reported.get(table)
        if not isinstance(rows, list) or {row.get("monitor") for row in rows} != {
            f"{prefix}{number}" for number in range(1, 11)
        }:
            raise ValueError(f"Missing or wrong physical {prefix} monitor")
        for number in range(1, 11):
            name = f"{prefix}{number}"
            expected = [row for row in native[table] if row["monitor"] == name]
            actual = [row for row in rows if row["monitor"] == name]
            points = np.asarray([row["xyz_m"] for row in actual], dtype=float)
            values = np.asarray([row["u_m"] for row in actual], dtype=float)
            if (
                points.shape != (len(actual), 3)
                or values.shape != points.shape
                or not np.isfinite(points).all()
                or not np.isfinite(values).all()
                or not np.allclose(points[:, :2], expected[0]["xyz_m"][:2], rtol=0, atol=1e-6)
            ):
                raise ValueError(f"Wrong reported location or nonfinite values at {name}")
            expected_points = np.asarray([row["xyz_m"] for row in expected])
            expected_values = np.asarray([row["u_m"] for row in expected])
            if table == "stations":
                if len(actual) != 1 or abs(points[0, 2] - expected_points[0, 2]) > 1e-6:
                    raise ValueError(f"Wrong station height or duplicate at {name}")
                targets = expected_values
            else:
                order = np.argsort(expected_points[:, 2], kind="stable")
                levels = expected_points[order, 2]
                ordered_values = expected_values[order]
                if (
                    abs(points[:, 2].min() - levels[0]) > 1e-6
                    or abs(points[:, 2].max() - levels[-1]) > 1e-6
                ):
                    raise ValueError(f"Incomplete wall top-to-toe coverage at {name}")
                targets = []
                for elevation in points[:, 2]:
                    matches = expected_values[np.abs(expected_points[:, 2] - elevation) < 1e-8]
                    if not len(matches):
                        lower = np.flatnonzero(levels < elevation)[-1]
                        upper = np.flatnonzero(levels > elevation)[0]
                        fraction = (elevation - levels[lower]) / (levels[upper] - levels[lower])
                        matches = np.array(
                            [
                                (1 - fraction) * ordered_values[lower]
                                + fraction * ordered_values[upper]
                            ]
                        )
                    targets.append(matches)
                observed_maximum = np.linalg.norm(values[:, :2], axis=1).max() * 1000
                native_maximum = np.linalg.norm(expected_values[:, :2], axis=1).max() * 1000
                if abs(observed_maximum - native_maximum) > max(0.30, 0.05 * native_maximum):
                    raise ValueError(f"Reported profile misses the native maximum at {name}")
            if table == "stations":
                targets = [targets]
            for value, alternatives in zip(values, targets):
                tolerance = np.maximum(0.30 / 1000, 0.05 * np.abs(alternatives))
                if not np.any(np.all(np.abs(value - alternatives) <= tolerance, axis=1)):
                    raise ValueError(f"Reported physical displacement disagrees at {name}")
    return True


def monitors_disagreement(reported, native):
    """None when the reported rows agree with the evaluator's; the reason otherwise. Malformed
    rows disagree (v1.1 let TypeError and IndexError escape)."""
    try:
        compare_monitors(reported, native)
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return None


def assess_presentation(files, cases, evidence):
    """v1.1's PNG and structured-memo checks after native replay: the proxies each figure and
    memo item must pass before the Judge reviews it (presentation.py)."""
    from PIL import Image

    images = {}
    for name in REQUIRED_IMAGES:
        try:
            with Image.open(io.BytesIO(files[name])) as picture:
                picture.verify()
            with Image.open(io.BytesIO(files[name])) as picture:
                valid = picture.format == "PNG" and picture.width >= 320 and picture.height >= 240
                extrema = picture.convert("RGB").getextrema() if valid else ()
                images[name] = bool(valid and any(high - low >= 16 for low, high in extrema))
        except Exception:
            images[name] = False
    memo_checks = dict.fromkeys(
        (
            "comparisons",
            "minima",
            "recommendation",
            "assumptions",
            "limitations",
            "installation_and_rerun",
        ),
        False,
    )
    try:
        memo = files["support_position_engineering_memo.md"].decode("utf-8")
        blocks = re.findall(
            r"^```support-decision\s*\n(.*?)^```\s*$", memo, re.MULTILINE | re.DOTALL
        )
        if len(blocks) != 1:
            raise ValueError("Memo needs one support-decision JSON block")
        decision = parse_json(blocks[0])
        reference, minima = reference_answer(cases)
        reported, reported_minima = reference_answer(answer_cases(read_answer(files['answer.json'])))
        missing = missing_evidence(evidence)
        memo_checks["comparisons"] = all(
            not missing[key] and type(decision.get(key)) in (int, float)
            and math.isfinite(decision[key])
            and abs(decision[key] - reference[key]) <= max(0.3, 0.08 * abs(reference[key]))
            and abs(decision[key] - reported[key]) <= 0.100000001
            for key in DERIVED[:2]
        )
        memo_checks["minima"] = all(
            not missing[key] and type(decision.get(key)) is int and decision[key] in minima[key]
            and decision[key] in reported_minima[key] for key in DERIVED[2:]
        )
        memo_checks["recommendation"] = (
            type(decision.get("recommended_position_m")) is int
            and decision["recommended_position_m"] in range(5)
            and isinstance(decision.get("recommendation_reason"), str)
            and len(decision["recommendation_reason"].strip()) >= 40
        )
        for key in ("assumptions", "limitations"):
            memo_checks[key] = (
                isinstance(decision.get(key), str) and len(decision[key].strip()) >= 40
            )
        memo_checks["installation_and_rerun"] = all(
            isinstance(decision.get(key), str) and len(decision[key].strip()) >= 40
            for key in ("installation_tradeoff", "rerun_instructions")
        )
        memo_reviewable = len(memo) <= MEMO_LIMIT_CHARS
    except (UnicodeDecodeError, ValueError, TypeError, KeyError, AttributeError):
        memo_reviewable = False
    return {
        "images_fraction": sum(images.values()) / len(images),
        "memo_fraction": sum(memo_checks.values()) / len(memo_checks),
        "images": images,
        "memo": memo_checks,
        "memo_reviewable": memo_reviewable,
        "rerun_text": decision.get("rerun_instructions") if memo_reviewable else None,
        "scope": "Proxies: decoded PNG size and contrast, the memo's support-decision block",
    }


def judge_figures(files, images, directory):
    """Write the copy of each figure that passed its proxy for the Judge: RGB composited on
    white, scaled down to JUDGE_IMAGE_SIDE pixels on its longer side (bounded evidence size).
    Returns {name: file name in directory}; a figure that cannot be converted fails."""
    from PIL import Image

    directory = Path(directory)
    directory.mkdir(exist_ok=True)
    written = {}
    for name, passed in images.items():
        if not passed:
            continue
        try:
            with Image.open(io.BytesIO(files[name])) as picture:
                picture.load()
                rgba = picture.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            canvas.thumbnail((JUDGE_IMAGE_SIDE, JUDGE_IMAGE_SIDE), Image.LANCZOS)
            canvas.save(directory / name, format="PNG")
        except Exception:
            images[name] = False
            continue
        written[name] = name
    return written


def judged_score(record, figures, memo):
    """record (score_delivery's) with the images and memo components recomputed from the
    judged checks; the numeric fields and the other components are unchanged."""
    components = dict(record["engineering_components"])
    components["images"] = 0.10 * sum(figures.values()) / len(REQUIRED_IMAGES)
    components["memo"] = 0.06 * sum(memo.values()) / len(memo)
    numeric = sum(row["weight"] for row in record["fields"].values() if row["passed"])
    return {
        **record,
        "score": round(numeric + sum(components.values()), 4),
        "engineering_components": components,
    }


def score_delivery(answer_bytes, summary_bytes, cases, engineering):
    reference, minima = reference_answer(cases)
    try:
        answer = read_answer(answer_bytes)
    except (ValueError, TypeError, KeyError):
        return {"score": 0.0, "reason": "Invalid answer schema", "numeric_subscore": 0.0}
    fields = {}
    reported = answer_cases(answer)
    reported_derived, reported_minima = reference_answer(reported)
    evidence = engineering['raw_evidence']
    missing = missing_evidence(evidence)
    comparisons = comparison_errors(reported, cases, evidence)
    for name in RESPONSES + DERIVED:
        weight = 0.0359 if name == DERIVED[-1] else 0.0357
        if name in minima:
            passed = answer[name] in minima[name] and answer[name] in reported_minima[name]
        else:
            tolerance = max(
                0.30, (0.08 if name.endswith("_percent") else 0.05) * abs(reference[name])
            )
            passed = abs(answer[name] - reference[name]) <= tolerance
            if name.endswith("_percent"):
                passed = passed and abs(answer[name] - reported_derived[name]) <= 0.100000001
            else:
                passed = passed and comparisons[name]['passed']
        fields[name] = {"passed": bool(passed and not missing[name]), "weight": weight}
    try:
        csv_cases = read_csv(summary_bytes, answer)
    except (ValueError, TypeError, KeyError, csv.Error):
        csv_cases = {}
    raw = engineering['raw_maxima_mm']
    inconsistent = [
        f'{case}_{key}' for case, row in raw.items() for key, value in row.items()
        if abs(value - reported[case][key]) > CSV_TOLERANCE_MM + 1e-10
        or (case in csv_cases and abs(value - csv_cases[case][key]) > CSV_TOLERANCE_MM + 1e-10)
    ]
    raw_errors = comparison_errors(raw, cases)
    csv_errors = comparison_errors(csv_cases, cases, evidence)
    summary_cases = {
        case: case in raw and case in csv_cases and all(
            f'{case}_{key}' not in inconsistent and raw_errors[f'{case}_{key}']['passed']
            and csv_errors[f'{case}_{key}']['passed'] for key in QUANTITIES
        ) for case in CASES
    }
    saved = engineering['saved_cases']
    completeness = sum(2 * row['native'] + row['baseline'] + row['log'] for row in saved.values()) / 20
    numeric = sum(row["weight"] for row in fields.values() if row["passed"])
    components = {
        "schema": 0.08,
        "completeness": 0.12 * completeness,
        "native_project": 0.06 if engineering.get("native_results_agree") else 0.0,
        "summary": 0.016 * sum(summary_cases.values()),
        "images": 0.10 * engineering["images_fraction"],
        "memo": 0.06 * engineering["memo_fraction"],
    }
    return {
        "score": round(numeric + sum(components.values()), 4),
        "numeric_subscore": round(numeric, 4),
        "engineering_components": components,
        "csv_consistent_with_answer": len(csv_cases) == len(CASES),
        "comparison_checks": {"answer": comparisons, "raw": raw_errors, "csv": csv_errors,
                              "summary_cases": summary_cases,
                              "missing_raw_evidence": {key: rows for key, rows in missing.items() if rows},
                              "raw_extrema_mismatches": inconsistent, "reported_minima": reported_minima},
        "fields": fields,
        "reference": reference,
        "equal_native_minima": minima,
        "authority": "Independent native replay of this submitted source-compliant family",
    }
