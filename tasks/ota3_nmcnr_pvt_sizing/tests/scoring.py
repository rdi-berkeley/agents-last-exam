import csv
import hashlib
import importlib.util
import math
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


LIMITS = (
    ("gain_db", "gain_min_db", True),
    ("pm_deg", "pm_min_deg", True),
    ("ugf_hz", "ugf_min_hz", True),
    ("slew_v_per_us", "slew_min_v_per_us", True),
    ("power_w", "power_max_w", False),
    ("settle_s", "settle_max_s", False),
    ("noise_vrms", "noise_max_vrms", False),
    ("area_um2", "area_max_um2", False),
)
REPORT_BYTES = 32768
# The task fingerprint excludes assets. Pin the measurement code the verifier loads.
EVALUATOR_SHA256 = "86fbee160988081c33bd29272d19b6e69f1d85dd94f7e66aa6fd8cb59eab6cbf"


def regular_file(path):
    try:
        return stat.S_ISREG(Path(path).lstat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def load_inputs(input_dir):
    input_dir = Path(input_dir).resolve()
    evaluator_path = input_dir / "evaluate.py"
    if hashlib.sha256(evaluator_path.read_bytes()).hexdigest() != EVALUATOR_SHA256:
        raise RuntimeError("Verifier asset evaluate.py does not match the expected SHA-256")
    specification = importlib.util.spec_from_file_location("official_evaluate", evaluator_path)
    evaluator = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(evaluator)
    with (input_dir / "targets.csv").open(newline="", encoding="utf-8-sig") as handle:
        targets = list(csv.DictReader(handle))
    return evaluator, targets


def read_solutions(path, variables, target_ids):
    rows, errors = {}, {}
    if not regular_file(path):
        return rows, {"file": "solutions.csv is missing or is not a regular file"}
    expected_header = ["target_id"] + [variable["name"] for variable in variables]
    csv.field_size_limit(65536)
    try:
        with Path(path).open(newline="", encoding="utf-8-sig", errors="replace") as handle:
            reader = csv.reader(handle, strict=True)
            if next(reader, None) != expected_header:
                return {}, {"file": "CSV header does not match the required variable order"}
            row_count = 0
            for values in reader:
                if not values or (len(values) == 1 and not values[0].strip()):
                    continue
                row_count += 1
                if row_count > len(target_ids):
                    return {}, {"file": "CSV contains more than one row per target"}
                target_id = values[0].strip()
                if target_id not in target_ids:
                    return {}, {"file": "CSV contains an unknown target ID"}
                if target_id in rows or target_id in errors:
                    rows.pop(target_id, None)
                    errors[target_id] = "duplicate target ID"
                elif len(values) != len(expected_header):
                    errors[target_id] = "incorrect number of CSV cells"
                else:
                    rows[target_id] = dict(zip(expected_header[1:], values[1:]))
    except csv.Error as error:
        return {}, {"file": f"cannot read CSV: {str(error)[:200]}"}
    return rows, errors


def parse_params(row, evaluator):
    try:
        params = {variable["name"]: float(row[variable["name"]])
                  for variable in evaluator.load_variables()}
    except (KeyError, ValueError, TypeError, OverflowError):
        return None, ["missing or nonnumeric design variable"]
    problems = evaluator.check_params(params)
    return (None, problems) if problems else (params, [])


def finite_number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def sanitize_measurement(measurement):
    return {key: None if isinstance(value, float) and not math.isfinite(value) else value
            for key, value in measurement.items()}


def assess_measurements(target, conditions, measurements):
    failures = []
    if len(measurements) != len(conditions) or len(conditions) != 15 or len(set(conditions)) != 15:
        failures.append("incomplete PVT coverage")
    for condition, measurement in zip(conditions, measurements):
        label = f"{condition[0]}/{condition[1]}C"
        if measurement.get("valid") is not True:
            failures.append(f"{label}: invalid: {measurement.get('reason', 'unspecified')}")
        for metric, column, lower_bound in LIMITS:
            value, limit = measurement.get(metric), float(target[column])
            if not finite_number(value):
                failures.append(f"{label}: unavailable/nonfinite {metric}")
            elif (value < limit) if lower_bound else (value > limit):
                failures.append(f"{label}: {metric}={value:.10g}, limit={limit:.10g}")
    worst = {}
    unavailable = {}
    for metric, _, lower_bound in LIMITS:
        missing = [f"{condition[0]}/{condition[1]}C"
                   for condition, measurement in zip(conditions, measurements)
                   if not finite_number(measurement.get(metric))]
        if missing or len(measurements) != len(conditions):
            worst[metric] = None
            unavailable[metric] = missing or ["incomplete PVT coverage"]
        else:
            values = [measurement[metric] for measurement in measurements]
            worst[metric] = (min if lower_bound else max)(values) if values else None
    return {
        "passed": not failures,
        "valid_conditions": sum(measurement.get("valid") is True for measurement in measurements),
        "worst_case": worst,
        "unavailable_at": unavailable,
        "failures": failures[:16],
        "failure_count": len(failures),
    }


def grade(input_dir, solutions_path, jobs=4):
    evaluator, targets = load_inputs(input_dir)
    conditions = [(corner, temperature) for corner in evaluator.CORNERS for temperature in evaluator.TEMPS]
    rows, errors = read_solutions(solutions_path, evaluator.load_variables(), {target["target_id"] for target in targets})
    results, all_measurements = {}, {}
    with ThreadPoolExecutor(max_workers=min(4, jobs)) as pool:
        for target in targets:
            target_id = target["target_id"]
            problem = errors.get("file") or errors.get(target_id)
            if problem or target_id not in rows:
                results[target_id] = {"passed": False, "failures": [problem or "missing target row"]}
                continue
            params, problems = parse_params(rows[target_id], evaluator)
            if problems:
                results[target_id] = {"passed": False, "failures": problems[:16]}
                continue
            futures = [pool.submit(evaluator.simulate, params, corner, temperature, timeout=180)
                       for corner, temperature in conditions]
            measurements = [sanitize_measurement(future.result()) for future in futures]
            all_measurements[target_id] = [dict(corner=condition[0], temp=condition[1], **measurement)
                                           for condition, measurement in zip(conditions, measurements)]
            results[target_id] = assess_measurements(target, conditions, measurements)
    return results, all_measurements


def report_excerpt(path):
    if not regular_file(path):
        return None, {"error": "report.md is missing or is not a regular file"}
    with Path(path).open("rb") as handle:
        raw = handle.read(REPORT_BYTES)
    if not raw.strip():
        return None, {"error": "report.md is empty"}
    text = raw.decode("utf-8", errors="replace")
    numbered = "\n".join(f"{line_number}: {line}" for line_number, line in enumerate(text.splitlines(), 1))
    return numbered, {"selected_bytes": len(raw), "omitted_bytes": max(0, Path(path).stat().st_size - len(raw))}


def report_reference(results):
    return {
        "units": {"gain_db": "dB", "pm_deg": "degree", "ugf_hz": "Hz", "slew_v_per_us": "V/us",
                  "power_w": "W", "settle_s": "s", "noise_vrms": "V rms", "area_um2": "um^2"},
        "targets": {target_id: {key: value for key, value in result.items()
                                if key in ("worst_case", "unavailable_at", "valid_conditions", "passed")}
                    for target_id, result in results.items()},
    }
