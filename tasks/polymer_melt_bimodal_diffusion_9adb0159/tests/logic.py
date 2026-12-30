import ast
import math
import re
import statistics
from pathlib import Path


NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
IDS = [f"B{index}" for index in range(1, 6)] + [f"Q{index}" for index in range(1, 26)] + [f"C{index}" for index in range(1, 5)]
TEXT_KEYS = {"equilibration_criterion", "block_protocol", "scaling_formula", "coil_interpretation"}
WINDOW_KEYS = {"fit_window_short", "fit_window_long", "subdiffusive_window"}
UNITS = {
    "short_chains": "chains", "long_chains": "chains", "short_beads": "beads", "long_beads": "beads",
    "Mn": "beads", "Mw": "beads", "PDI": "dimensionless", "density_reduced": "dimensionless",
    "density_SI": "kg/m^3", "temperature_reduced": "dimensionless", "temperature_SI": "K",
    "Rg2_short": "sigma^2", "Rg2_long": "sigma^2", "Ree2_short": "sigma^2", "Ree2_long": "sigma^2",
    "Ree2_Rg2_short": "dimensionless", "Ree2_Rg2_long": "dimensionless", "D_short": "sigma^2/tau",
    "D_long": "sigma^2/tau", "SE_short": "sigma^2/tau", "SE_long": "sigma^2/tau",
    "D_short_SI": "m^2/s", "D_long_SI": "m^2/s", "SE_short_SI": "m^2/s", "SE_long_SI": "m^2/s",
    "mobility_ratio": "dimensionless", "subdiffusive_exponent": "dimensionless", "production_tau": "tau",
    "production_steps": "steps", "scaling_exponent": "dimensionless", "sigma_SI": "nm",
    "mass_molar": "g/mol", "epsilon_molar": "kcal/mol", "tau_SI": "ps",
}
EXACT_KEYS = {"short_chains", "long_chains", "short_beads", "long_beads", "production_steps", "sigma_SI", "mass_molar", "epsilon_molar"}
REQUIRED_FILES = ["melt_summary.txt", "msd.dat", "rg_ree.dat", "equil_check.dat", "blocks.dat", "melt.log"]
MIN_PRODUCTION_STEPS = 50_000_000
SUBDIFFUSIVE_TOLERANCE = 0.03


def finite(value):
    return isinstance(value, (float, int)) and math.isfinite(value)


def near(value, expected, relative=0.01, absolute=0.0):
    return finite(value) and finite(expected) and abs(value - expected) <= max(absolute, abs(expected) * relative) + 1e-12


def fit(points):
    if len(points) < 2:
        return None
    mean_x = statistics.fmean(point[0] for point in points)
    mean_y = statistics.fmean(point[1] for point in points)
    variance = math.fsum((point[0] - mean_x) ** 2 for point in points)
    if variance <= 0:
        return None
    return math.fsum((point[0] - mean_x) * (point[1] - mean_y) for point in points) / variance


def log_slope(rows, column, low, high):
    points = [(math.log(row[0]), math.log(row[column])) for row in rows if low <= row[0] <= high and row[0] > 0 and row[column] > 0]
    return fit(points) if len(points) >= 2 else None


class Regression:
    def __init__(self):
        self.count = 0
        self.mean_x = self.mean_y = self.variance = self.covariance = 0.0

    def add(self, time, value):
        self.count += 1
        delta_time, delta_value = time - self.mean_x, value - self.mean_y
        self.mean_x += delta_time / self.count
        self.mean_y += delta_value / self.count
        self.variance += delta_time * (time - self.mean_x)
        self.covariance += delta_time * (value - self.mean_y)

    def slope(self):
        return self.covariance / self.variance if self.count >= 2 and self.variance > 0 else None


def table_rows(path):
    with path.open(encoding="utf-8-sig") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                yield list(map(float, stripped.split()))


def window_statistics(path, windows):
    accumulators = {name: (Regression(), Regression()) for name in windows}
    bounds = {name: [None, None] for name in windows}
    for row in table_rows(path):
        for name, (column, low, high) in windows.items():
            if low <= row[0] <= high:
                linear, logarithmic = accumulators[name]
                linear.add(row[0], row[column])
                if row[0] > 0 and row[column] > 0:
                    logarithmic.add(math.log(row[0]), math.log(row[column]))
                if bounds[name][0] is None:
                    bounds[name][0] = row[0]
                bounds[name][1] = row[0]
    return {name: {"point_count": linear.count, "mean": linear.mean_y if linear.count else None,
                   "first_time": bounds[name][0], "last_time": bounds[name][1],
                   "linear_slope": linear.slope(), "log_slope": logarithmic.slope(),
                   "log_point_count": logarithmic.count}
            for name, (linear, logarithmic) in accumulators.items()}


def equilibrium_statistics(path, low, high):
    results = window_statistics(path, {species: (column, low, high) for column, species in [(1, "short"), (2, "long")]})
    count = results["short"]["point_count"]
    if count < 2:
        return results
    first, last = results["short"]["first_time"], results["short"]["last_time"]
    bins = [[Regression() for _ in range(min(5, count))] for _ in range(2)]
    for row in table_rows(path):
        if first <= row[0] <= last:
            index = min(len(bins[0]) - 1, int((row[0] - first) / (last - first) * len(bins[0])))
            for column in (1, 2):
                bins[column - 1][index].add(row[0], row[column])
    for groups, result in zip(bins, results.values()):
        result["tail_block_mean"] = statistics.fmean(group.mean_y for group in groups if group.count)
        result["bin_counts"] = [group.count for group in groups]
    return results


def subdiffusive_measurement(path, window, exponent, table, durations):
    evidence = {"window": window, "reported_exponent": exponent, "consistent": False, "absolute_tolerance": SUBDIFFUSIVE_TOLERANCE}
    if not table["valid"] or window is None:
        return {**evidence, "reason": "Missing valid MSD data or measurement window."}
    low, high = window
    if low < table["min"][0] or high > table["max"][0] or any(high > duration for duration in durations):
        return {**evidence, "reason": "Measurement window exceeds delivered lag coverage or production duration.", "lag_bounds": [table["min"][0], table["max"][0]], "production_durations": durations}
    count, mean_time, mean_msd, variance, covariance = 0, 0.0, 0.0, 0.0, 0.0
    first, last = None, None
    previous = []
    slope_min, slope_max, slope_count = math.inf, -math.inf, 0
    selected = {}

    def record_slope(point, slope):
        nonlocal slope_min, slope_max, slope_count
        if low <= point[0] <= high and finite(slope):
            slope_min = min(slope_min, slope)
            slope_max = max(slope_max, slope)
            slope_count += 1

    with path.open(encoding="utf-8-sig") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            row = list(map(float, stripped.split()))
            time, displacement = row[0], row[2]
            if time <= 0:
                continue
            if displacement <= 0:
                if low <= time <= high:
                    return {**evidence, "reason": "Nonpositive long-chain MSD in the positive-lag measurement window."}
                continue
            point = (time, math.log(time), math.log(displacement))
            if low <= time <= high:
                count += 1
                delta_time = point[1] - mean_time
                delta_msd = point[2] - mean_msd
                mean_time += delta_time / count
                mean_msd += delta_msd / count
                variance += delta_time * (point[1] - mean_time)
                covariance += delta_time * (point[2] - mean_msd)
                first = point if first is None else first
                last = point
                bucket = min(63, int(64 * (time - low) / (high - low)))
                selected[bucket] = [time, displacement]
            if len(previous) == 1:
                span = point[1] - previous[0][1]
                if span > 0:
                    record_slope(previous[0], (point[2] - previous[0][2]) / span)
            elif len(previous) == 2:
                before, center = previous
                left = center[1] - before[1]
                right = point[1] - center[1]
                if left > 0 and right > 0:
                    slope = (right * (center[2] - before[2]) / left + left * (point[2] - center[2]) / right) / (left + right)
                    record_slope(center, slope)
            previous = (previous + [point])[-2:]
            if time > high:
                break
    if len(previous) == 2:
        before, endpoint = previous
        span = endpoint[1] - before[1]
        if span > 0:
            record_slope(endpoint, (endpoint[2] - before[2]) / span)
    if count < 2 or variance <= 0 or not slope_count or last[1] <= first[1]:
        return {**evidence, "reason": "Fewer than two usable positive-lag MSD samples in the measurement window.", "point_count": count}
    regression = covariance / variance
    secant = (last[2] - first[2]) / (last[1] - first[1])
    minimum, maximum = min(slope_min, regression, secant), max(slope_max, regression, secant)
    consistent = finite(exponent) and minimum - SUBDIFFUSIVE_TOLERANCE - 1e-12 <= exponent <= maximum + SUBDIFFUSIVE_TOLERANCE + 1e-12
    return {**evidence, "consistent": consistent, "point_count": count, "window_OLS": regression, "endpoint_slope": secant, "local_slope_min": slope_min, "local_slope_max": slope_max, "local_slope_count": slope_count, "supported_exponent_range": [minimum, maximum], "sampled_curve": list(selected.values()), "sampling": "At most64 time-bin representatives; all window samples contribute to numerical slope statistics."}


def inspect_text(path):
    try:
        with path.open(encoding="utf-8-sig") as handle:
            nonempty = False
            for line in handle:
                nonempty = nonempty or bool(line.strip())
        return nonempty
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return False


def selected_text(path, limit=12000):
    try:
        with path.open(encoding="utf-8-sig") as handle:
            head = handle.read(limit // 2)
            tail = ""
            for chunk in iter(lambda: handle.read(limit), ""):
                tail = (tail + chunk)[-limit // 2:]
            return head + ("\n[deterministic head/tail selection]\n" if tail else "") + tail
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return ""


def read_summary(path):
    fields = {}
    duplicates = []
    active = None
    try:
        with path.open(encoding="utf-8-sig") as handle:
            for line in handle:
                match = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*[:=]\s*(.*?)\s*$", line)
                if match:
                    key, value = match.groups()
                    active = key if key in TEXT_KEYS else None
                    if key not in UNITS and key not in TEXT_KEYS and key not in WINDOW_KEYS:
                        continue
                    if key in fields:
                        duplicates.append(key)
                    fields[key] = value[:8000]
                elif active and line[:1].isspace():
                    fields[active] = (fields[active] + " " + line.strip())[:8000]
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return {}, {}, {}, ["missing or invalid summary"]
    values, precision, windows = {}, {}, {}
    for key, expected_unit in UNITS.items():
        value = fields.get(key, "")
        match = re.match(rf"\s*({NUMBER})", value)
        if not match:
            continue
        token = match.group(1)
        unit = value[match.end():].strip()
        if not unit:
            continue
        unit = unit.replace("²", "^2").replace("³", "^3").replace("σ", "sigma").replace("τ", "tau").replace(" ", "")
        unit = {"g/cm3": "g/cm^3", "kg/m3": "kg/m^3", "sigma2": "sigma^2", "m2/s": "m^2/s", "1": "dimensionless"}.get(unit, unit)
        factor = 1.0
        if key == "density_SI" and unit == "g/cm^3":
            factor, unit = 1000.0, expected_unit
        if key in {"Mn", "Mw"} and unit == "g/mol":
            factor, unit = 0.01, expected_unit
        number = float(token) * factor
        if unit == expected_unit and math.isfinite(number):
            values[key] = number
            mantissa = re.split("[eE]", token)[0].lstrip("+-").replace(".", "").lstrip("0")
            precision[key] = len(mantissa) >= 4 or number == 0 or key in EXACT_KEYS
    for key in WINDOW_KEYS:
        match = re.fullmatch(rf"\s*({NUMBER})\s*(?:[-–—,]|\.\.|to|\s)\s*({NUMBER})\s*(?:tau|τ)\s*", fields.get(key, ""))
        if match:
            low, high = map(float, match.groups())
            valid_start = low >= 0 if key == "subdiffusive_window" else low > 0
            if math.isfinite(low) and math.isfinite(high) and valid_start and low < high:
                windows[key] = [low, high]
    return fields, values, windows, duplicates


def read_table(path, columns, increasing=False, blend=False, chain_statistics=False):
    rows, errors, count, stride = [], [], 0, 1
    blend_violations, blend_locations = 0, []
    chain_counts, chain_means = {"short": 0, "long": 0}, {}
    consecutive_indices = True
    sums = [0.0] * columns
    sums_square = [0.0] * columns
    minima, maxima = [math.inf] * columns, [-math.inf] * columns
    previous = None
    first, last = None, None
    try:
        with path.open(encoding="utf-8-sig") as handle:
            for line_number, line in enumerate(handle, 1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                fields = stripped.split()
                try:
                    row = [float(field) for field in fields]
                except ValueError:
                    row = []
                if len(row) != columns or not all(math.isfinite(value) for value in row):
                    if len(errors) < 8:
                        errors.append(f"invalid row {line_number}")
                    continue
                if increasing and previous is not None and row[0] <= previous and len(errors) < 8:
                    errors.append(f"nonincreasing time at row {line_number}")
                previous = row[0]
                if chain_statistics and 1 <= row[0] <= 100 and row[0].is_integer():
                    species = "short" if row[0] <= 50 else "long"
                    chain_counts[species] += 1
                    for column, quantity in [(2, "Rg2"), (3, "Ree2")]:
                        key = f"{quantity}_{species}"
                        mean = chain_means.get(key, 0.0)
                        chain_means[key] = mean + (row[column] - mean) / chain_counts[species]
                if blend and not near(row[3], (row[1] + row[2]) / 2, 0.002, 2e-6):
                    blend_violations += 1
                    if len(blend_locations) < 8:
                        blend_locations.append(line_number)
                consecutive_indices = consecutive_indices and row[0] == count + 1
                if first is None:
                    first = row
                last = row
                for column, value in enumerate(row):
                    sums[column] += value
                    sums_square[column] += value * value
                    minima[column] = min(minima[column], value)
                    maxima[column] = max(maxima[column], value)
                if count % stride == 0:
                    rows.append(row)
                count += 1
                if len(rows) > 8192:
                    rows = rows[::2]
                    stride *= 2
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        errors.append("missing or invalid text table")
    if last is not None and rows[-1] != last:
        rows.append(last)
    return {"rows": rows, "count": count, "valid": count > 0 and not errors, "errors": errors, "sum": sums, "sum_square": sums_square, "min": minima if count else [], "max": maxima if count else [], "stride": stride, "consecutive_indices": consecutive_indices, "nonnegative": count > 0 and all(value >= 0 for value in minima), "blend_violations": blend_violations, "blend_locations": blend_locations, "chain_means": chain_means, "last": last}


def inspect_log(path):
    temperatures, temp_sum = 0, 0.0
    thermo_rows, invalid_temperature = 0, False
    step_column, temperature_column = None, None
    first_step, last_step, header = None, None, None
    loop_steps, wall, total_wall = 0, 0.0, 0.0
    native, atom_count, bond_count, box = False, None, None, None
    commands, command_count = [], 0
    command_names = {"units", "atom_style", "boundary", "read_data", "read_restart", "reset_timestep", "pair_style", "pair_coeff", "pair_modify", "bond_style", "bond_coeff", "special_bonds", "mass", "timestep", "fix", "unfix", "run", "variable", "comm_modify"}
    try:
        with path.open(encoding="utf-8-sig") as handle:
            for line in handle:
                stripped = line.strip()
                native = native or stripped.startswith("LAMMPS (")
                fields = stripped.split()
                if fields and fields[0] in command_names:
                    command_count += 1
                    if len(commands) < 240:
                        commands.append(stripped[:500])
                match = re.match(r"(\d+) atoms$", stripped)
                if match:
                    atom_count = int(match[1])
                match = re.match(r"(\d+) bonds$", stripped)
                if match:
                    bond_count = int(match[1])
                match = re.search(r"orthogonal box = \(([^)]+)\) to \(([^)]+)\)", stripped)
                if match:
                    low, high = [list(map(float, group.split())) for group in match.groups()]
                    box = [upper - lower for lower, upper in zip(low, high)]
                if stripped.startswith("keywords:"):
                    try:
                        labels = ast.literal_eval(stripped.partition(":")[2].strip())
                    except (SyntaxError, ValueError):
                        labels = []
                    if isinstance(labels, list) and all(isinstance(label, str) for label in labels):
                        fields = labels
                lower_labels = [field.lower() for field in fields]
                step_label = next((label for label in ("step", "timestep") if label in lower_labels), None)
                temperature_label = next((label for label in ("temp", "temperature", "t") if label in lower_labels), None)
                if step_label and temperature_label:
                    header = fields
                    step_column = lower_labels.index(step_label)
                    temperature_column = lower_labels.index(temperature_label)
                    continue
                yaml_row = re.fullmatch(r"-\s*\[(.*)\]\s*", stripped)
                if yaml_row:
                    fields = yaml_row.group(1).split(",")
                if header and len(fields) == len(header):
                    try:
                        row = list(map(float, fields))
                    except ValueError:
                        row = []
                    if row and math.isfinite(row[step_column]):
                        step, temperature = row[step_column], row[temperature_column]
                        first_step = step if first_step is None else first_step
                        last_step = step
                        thermo_rows += 1
                        if math.isfinite(temperature):
                            temp_sum += temperature
                            temperatures += 1
                        else:
                            invalid_temperature = True
                match = re.search(rf"Loop time of ({NUMBER}) on .* for (\d+) steps", stripped)
                if match:
                    wall += float(match[1])
                    loop_steps += int(match[2])
                    header = None
                match = re.search(r"Total wall time:\s*(\d+):(\d+):(\d+)", stripped)
                if match:
                    hours, minutes, seconds = map(int, match.groups())
                    total_wall += hours * 3600 + minutes * 60 + seconds
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return {"native": False, "commands": []}
    return {"native": native, "thermo_rows": thermo_rows, "temperature_count": temperatures, "temperature": temp_sum / temperatures if temperatures and math.isfinite(temp_sum) and not invalid_temperature else None, "invalid_temperature": invalid_temperature, "first_step": first_step, "last_step": last_step, "steps": loop_steps, "wall_seconds": max(wall, total_wall), "loop_seconds": wall, "atoms": atom_count, "bonds": bond_count, "box": box, "commands": commands, "command_count": command_count}


def script_evidence(root, roots):
    pending = list(roots[:8])
    selected = {}
    base = root.resolve()
    while pending and len(selected) < 16:
        path = pending.pop(0).resolve()
        if not path.is_relative_to(base):
            continue
        name = str(path.relative_to(base))
        if name in selected:
            continue
        text = selected_text(path)
        selected[name] = text
        for match in re.finditer(r'''^\s*include\s+(?:"([^"]+)"|'([^']+)'|(\S+))''', text, re.M):
            target = next(group for group in match.groups() if group is not None)
            if "$" not in target:
                child = root / target
                if not child.is_file():
                    child = path.parent / target
                pending.append(child)
    return selected


def evaluate(root):
    root = Path(root)
    scores = {key: False for key in IDS}
    details = {}
    fields, values, windows, duplicates = read_summary(root / "melt_summary.txt")
    get = values.get
    msd = read_table(root / "msd.dat", 4, True, blend=True)
    coils = read_table(root / "rg_ree.dat", 4, chain_statistics=True)
    equil = read_table(root / "equil_check.dat", 5, True)
    blocks = read_table(root / "blocks.dat", 3)
    log = inspect_log(root / "melt.log")
    scripts = sorted(root.glob("in.*"))
    scores["B1"] = all(inspect_text(root / name) for name in REQUIRED_FILES) and any(inspect_text(path) for path in scripts)
    scores["B2"] = log["native"] and log.get("thermo_rows", 0) >= 2 and log.get("steps", 0) > 0 and log.get("first_step") == 0 and log.get("last_step") == get("production_steps") == log.get("steps")
    scores["B3"] = msd["valid"] and msd["count"] >= 2
    precision_ok = any(key in fields for key in UNITS)
    for key in UNITS:
        if key not in fields:
            continue
        if key not in values:
            precision_ok = False
            continue
        token = re.match(rf"\s*({NUMBER})", fields[key]).group(1)
        mantissa = re.split("[eE]", token)[0].lstrip("+-").replace(".", "").lstrip("0")
        precision_ok &= key in EXACT_KEYS or values[key] == 0 or len(mantissa) >= 4
    scores["B4"] = precision_ok
    scores["B5"] = log.get("atoms") == 6400 and log.get("bonds") == 6300 and log.get("box") is not None and len(log["box"]) == 3 and all(near(side, 19.6, absolute=1e-5, relative=0) for side in log["box"])
    scores["Q1"] = near(get("density_reduced"), 0.850, absolute=0.005, relative=0)
    scores["Q2"] = near(get("density_SI"), 1129.0)
    scores["Q3"] = near(log.get("temperature"), 1.0, absolute=0.02, relative=0)
    scores["Q4"] = near(get("Mn"), 64, 0.03)
    scores["Q5"] = near(get("Mw"), 80, 0.03)
    scores["Q6"] = finite(get("PDI")) and round(get("PDI"), 2) == 1.25
    scores["Q7"] = all(finite(get(key)) for key in ["Rg2_short", "Rg2_long", "D_short", "D_long"])
    valid_coils = coils["valid"] and coils["count"] == 100 and sorted(row[0] for row in coils["rows"]) == list(range(1, 101)) and all(row[1] == (32 if row[0] <= 50 else 96) and row[2] >= 0 and row[3] >= 0 for row in coils["rows"])
    means = coils["chain_means"]
    have_radii = all(finite(means.get(f"Rg2_{species}")) and means[f"Rg2_{species}"] > 0 for species in ("short", "long"))
    plateau, displacement = [], []
    if equil["valid"] and have_radii:
        displacement = [equil["last"][column + 2] > means[f"Rg2_{species}"] for column, species in [(1, "short"), (2, "long")]]
    if equil["valid"] and equil["count"] >= 2 and have_radii:
        low = equil["min"][0] + 0.8 * (equil["max"][0] - equil["min"][0])
        equilibrium = equilibrium_statistics(root / "equil_check.dat", low, equil["max"][0])
        for species, result in equilibrium.items():
            if result["point_count"] >= 2:
                mean, block_mean, slope = result["mean"], result["tail_block_mean"], result["linear_slope"]
                drift = abs(slope) * (result["last_time"] - result["first_time"]) / mean if slope is not None and mean > 0 else math.inf
                plateau.append(drift < 0.05 and near(block_mean, means[f"Rg2_{species}"], 0.05))
                details[f"equilibrium_{species}"] = {**result, "drift": drift if math.isfinite(drift) else None, "tail_mean": mean, "production_mean": means[f"Rg2_{species}"]}
    scores["Q8"] = len(plateau) == 2 and all(plateau)
    scores["Q9"] = len(displacement) == 2 and all(displacement)
    scores["Q11"] = near(means.get("Rg2_short"), 8.160, 0.06)
    scores["Q12"] = near(means.get("Rg2_long"), 27.069, 0.06)
    scores["Q13"] = have_radii and all(near(means[f"Ree2_{species}"] / means[f"Rg2_{species}"], expected, 0.04) for species, expected in [("short", 5.82), ("long", 5.94)])
    scores["Q14"] = near(get("scaling_exponent"), 0.5, absolute=0.06, relative=0)
    growth = []
    measurements = {}
    if msd["valid"]:
        end = msd["max"][0]
        ranges = {f"growth_{column}": (column, end * 0.2, end) for column in (1, 2, 3)}
        ranges.update({f"tail_{column}": (column, end * 0.7, end) for column in (1, 2, 3)})
        ranges.update({f"fit_{species}": (column, *windows[f"fit_window_{species}"]) for column, species in [(1, "short"), (2, "long")] if f"fit_window_{species}" in windows})
        measurements = window_statistics(root / "msd.dat", ranges)
    if msd["valid"] and msd["count"] >= 3:
        for column in (1, 2, 3):
            slope = measurements[f"growth_{column}"]["log_slope"]
            trend = measurements[f"tail_{column}"]["linear_slope"]
            growth.append(finite(slope) and 0.8 <= slope <= 1.2 and finite(trend) and trend > 0)
            details[f"msd_tail_slope_{column}"] = slope
    scores["Q16"] = len(growth) == 3 and all(growth)
    scores["Q17"] = near(get("D_short"), 1.931e-3, 0.2)
    scores["Q18"] = near(get("D_long"), 4.543e-4, 0.2)
    fit_checks = []
    for column, species in [(1, "short"), (2, "long")]:
        window = windows.get(f"fit_window_{species}")
        if msd["valid"] and window:
            result = measurements[f"fit_{species}"]
            slope = result["log_slope"]
            fit_checks.append(window[1] / window[0] >= 5 and finite(slope) and 0.9 - 1e-12 <= slope <= 1.1 + 1e-12 and result["point_count"] >= 2 and msd["max"][0] >= window[1])
            details[f"fit_{species}"] = {"window": window, **result}
    scores["Q19"] = len(fit_checks) == 2 and all(fit_checks)
    scores["Q20"] = near(get("mobility_ratio"), 4.250, 0.15) and finite(get("D_long")) and get("D_long") > 0 and finite(get("D_short")) and near(get("mobility_ratio"), get("D_short") / get("D_long"), 0.1)
    enough_blocks = blocks["valid"] and blocks["count"] >= 5
    valid_blocks = enough_blocks and blocks["consecutive_indices"]
    block_checks, spreads = [], []
    if enough_blocks:
        for column, species in [(1, "short"), (2, "long")]:
            count = blocks["count"]
            mean = blocks["sum"][column] / count
            variance = max(0.0, (blocks["sum_square"][column] - count * mean * mean) / (count - 1))
            error = math.sqrt(variance / count)
            scale = abs(mean) or max(abs(blocks["max"][column]), abs(blocks["min"][column])) or 1
            relative_spread = (blocks["max"][column] - blocks["min"][column]) / scale
            block_checks.append(finite(get(f"D_{species}")) and get(f"D_{species}") > 0 and near(get(f"SE_{species}"), error, 0.015) and get(f"SE_{species}") <= 0.12 * get(f"D_{species}") * (1 + 1e-12))
            spreads.append(relative_spread > 0.01 + 1e-12)
            details[f"blocks_{species}"] = {"count": count, "mean": mean, "sample_standard_error": error, "relative_spread": relative_spread, "minimum": blocks["min"][column], "maximum": blocks["max"][column], "reported_D": get(f"D_{species}"), "reported_SE": get(f"SE_{species}"), "reported_matches_arithmetic_mean": near(get(f"D_{species}"), mean, 0.002)}
    scores["Q22"] = len(block_checks) == 2 and all(block_checks)
    scores["Q23"] = len(spreads) == 2 and all(spreads)
    durations = [duration for duration in [get("production_tau"), log.get("steps", 0) * 0.01 if log["native"] and log.get("steps", 0) > 0 else None] if finite(duration) and duration >= 0]
    details["subdiffusion"] = subdiffusive_measurement(root / "msd.dat", windows.get("subdiffusive_window"), get("subdiffusive_exponent"), msd, durations)
    scores["Q24"] = finite(get("subdiffusive_exponent")) and 0.3 <= get("subdiffusive_exponent") <= 0.9 and details["subdiffusion"]["consistent"]
    scores["Q25"] = log["native"] and log.get("steps", 0) >= MIN_PRODUCTION_STEPS
    details["production_minimum"] = {"native_steps": log.get("steps"), "required_steps": MIN_PRODUCTION_STEPS, "satisfied": scores["Q25"]}
    mapping_checks = []
    if all(key in values for key in UNITS) and all(key in windows for key in WINDOW_KEYS) and all(fields.get(key) for key in TEXT_KEYS) and valid_coils and have_radii:
        mass = 0.1 / 6.02214076e23
        energy = 4184.0 / 6.02214076e23
        tau = 0.5e-9 * math.sqrt(mass / energy)
        factor = (0.5e-9) ** 2 / tau
        mapping_checks = [
            get("short_chains") == get("long_chains") == 50,
            get("short_beads") == 32, get("long_beads") == 96,
            near(get("sigma_SI"), 0.5, 1e-6), near(get("mass_molar"), 100, 1e-6), near(get("epsilon_molar"), 1, 1e-6),
            near(get("tau_SI"), tau * 1e12, 0.001),
            near(get("temperature_SI"), get("temperature_reduced") * energy / 1.380649e-23, 0.002),
            near(get("temperature_reduced"), log.get("temperature") or 0, 0.002),
            near(get("density_SI"), get("density_reduced") * mass / (0.5e-9) ** 3, 0.002),
            near(get("production_tau"), get("production_steps") * 0.01, 1e-6),
            near(get("scaling_exponent"), math.log(means["Rg2_long"] / means["Rg2_short"]) / (2 * math.log(3)), 0.01),
        ]
        for species in ("short", "long"):
            mapping_checks.extend(near(get(f"{quantity}_{species}"), means[f"{quantity}_{species}"], 0.002) for quantity in ("Rg2", "Ree2"))
            mapping_checks.append(near(get(f"Ree2_Rg2_{species}"), means[f"Ree2_{species}"] / means[f"Rg2_{species}"], 0.002))
            mapping_checks.extend(near(get(f"{quantity}_{species}_SI"), get(f"{quantity}_{species}") * factor, 0.01) for quantity in ("D", "SE"))
            if f"fit_{species}" in details and details[f"fit_{species}"]["linear_slope"] is not None:
                mapping_checks.append(near(get(f"D_{species}"), details[f"fit_{species}"]["linear_slope"] / 6, 0.15))
            else:
                mapping_checks.append(False)
    scores["C2"] = bool(mapping_checks) and all(mapping_checks) and not duplicates and blocks["valid"] and blocks["nonnegative"]
    scores["C3"] = valid_coils and valid_blocks and blocks["nonnegative"] and equil["valid"] and equil["count"] >= 2 and equil["nonnegative"] and msd["valid"] and msd["nonnegative"] and not msd["blend_violations"]
    scores["C4"] = log["native"] and log.get("steps", 0) > 0 and 0 < log.get("wall_seconds", 0) < 18000
    details.update({"summary_fields": fields, "values": values, "windows": windows, "duplicates": duplicates, "log": log, "production_means": means, "block_count": blocks["count"], "enough_blocks": enough_blocks, "valid_blocks": valid_blocks, "tables": {name: {key: table[key] for key in ("count", "valid", "errors", "stride", "nonnegative", "blend_violations", "blend_locations")} for name, table in [("msd", msd), ("coils", coils), ("equil", equil), ("blocks", blocks)]}, "msd_windows": measurements, "numerical_selection": "All valid rows contribute to row constraints, species means and applicable window statistics; stride is display-only. Coil identity uses all100 rows of a valid coil table.", "scripts": script_evidence(root, scripts), "script_selection": f"first8 lexical in.* roots of {len(scripts)}, then literal include dependencies;16 files maximum,12000 characters head/tail each"})
    return scores, details


def apply_gates(scores):
    result = dict(scores)
    if not scores["Q8"] or not scores["Q9"]:
        for index in range(10, 25):
            result[f"Q{index}"] = False
    if not scores["Q21"]:
        result["Q22"] = result["Q23"] = False
    if not scores["Q16"]:
        for index in range(17, 21):
            result[f"Q{index}"] = False
    return {key: float(value) for key, value in result.items()}
