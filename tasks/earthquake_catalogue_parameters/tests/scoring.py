"""Host-side, deterministic catalogue scoring and artifact/provenance checks.

Never executes submitted Python. Static source checks are a screening step,
not proof that a complete scientific implementation meets every method rule.
"""
from __future__ import annotations

import ast
from decimal import Decimal, InvalidOperation, ROUND_UP, localcontext
import gzip
import io
import json
import lzma
from pathlib import PurePosixPath
import stat
import tokenize
import zipfile
import zlib

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

REQUIRED_OUTPUTS = (
    "solver.py", "source.zip", "run.sh", "config.json", "run_manifest.json", "report.md",
    "gamma_events.csv", "seed_events.csv", "adloc_events.csv", "events.csv",
    "parameter_selection.json", "deduplication_map.csv.gz", "source_window_memberships.csv.gz",
    "pick_assignments.csv.gz", "dd_observations.csv.gz",
)
REQUIRED_REFERENCES = ("ground_truth.csv", "input_picks.csv.gz", "input_manifest.json",
                       "expert_deduplication_map.csv.gz", "rubric.json", "parameter_ranges.json")
FORBIDDEN_MODULES = ("gamma", "adloc", "hypodd", "ph2dt", "growclust", "seisbench",
                     "sklearn.mixture")
FUNCTIONS = {"deduplicate", "associate", "absolute_locate", "double_difference", "main"}
CANDIDATE_ERRORS = (ValueError, KeyError, TypeError, IndexError, OverflowError,
                    UnicodeError, EOFError, gzip.BadGzipFile, zlib.error, lzma.LZMAError,
                    zipfile.BadZipFile, SyntaxError,
                    pd.errors.ParserError, pd.errors.EmptyDataError)
SERIALIZED_SUFFIXES = {".pkl", ".pickle", ".joblib"}


def plain_text(content):
    encoding = "utf-8-sig"
    if content.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encoding = "utf-32"
    elif content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    try:
        text = content.decode(encoding)
    except UnicodeError:
        if encoding != "utf-8-sig":
            return False
        text = content.decode("latin-1")
    return not any((ord(character) < 32 and character not in "\t\n\r\f")
                   or 127 <= ord(character) < 160 for character in text)


def python_text(content):
    encoding, _ = tokenize.detect_encoding(io.BytesIO(content).readline)
    return content.decode(encoding)


def decimal_depth(value):
    try:
        depth = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("Invalid depth") from error
    if not depth.is_finite():
        raise ValueError("Non-finite depth")
    return depth


def read_csv(data, name):
    if len(data) > 100*1024**2:
        raise ValueError("Artifact exceeds 100 MiB")
    if name.endswith(".gz"):
        with gzip.GzipFile(fileobj=io.BytesIO(data),mode="rb") as stream:
            data = stream.read(256*1024**2+1)
        if len(data) > 256*1024**2:
            raise ValueError("CSV exceeds 256 MiB after decompression")
    return pd.read_csv(io.BytesIO(data),
                       keep_default_na=False, float_precision="round_trip",
                       # Keep written digits through the inclusive depth comparison.
                       converters={"depth_km": decimal_depth} if name in ("events.csv", "ground_truth.csv") else {},
                       dtype={"event_id": str, "event_id_1": str, "event_id_2": str,
                              "target_id": str, "station_id": str, "window_id": str})


def utc(values):
    result = pd.to_datetime(values, format="ISO8601", utc=True, errors="raise")
    if result.isna().any():
        raise ValueError("Missing timestamps")
    return result


def require(table, columns):
    missing = set(columns) - set(table.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")


def integers(values, label):
    numeric = pd.to_numeric(values, errors="raise").to_numpy(dtype=float)
    if not np.isfinite(numeric).all() or not (numeric == np.floor(numeric)).all():
        raise ValueError(f"Non-integer {label}")
    return numeric.astype(np.int64)


def scale(value, zero, full):
    if not np.isfinite(value) or not 0 <= zero < full <= 1:
        raise ValueError("Invalid score scale")
    return float(np.clip((value - zero) / (full - zero), 0, 1))


def catalogue_score(events, truth, rubric):
    columns = ["time", "latitude", "longitude", "depth_km"]
    require(events, ["event_id", *columns])
    require(truth, ["target_id", *columns])
    if len(events) > 10000:
        raise ValueError("More than 10,000 candidate events")
    if events.event_id.eq("").any() or not events.event_id.is_unique:
        raise ValueError("Empty or duplicate event IDs")
    if truth.empty or not truth.target_id.is_unique or len(truth) != rubric["recovery"]["denominator"]:
        raise RuntimeError("Invalid reference target catalogue")
    for table in [events, truth]:
        if not np.isfinite(table[["latitude", "longitude", "depth_km"]].to_numpy(float)).all():
            raise ValueError("Non-finite event coordinates")
        if not table.latitude.between(-90,90).all() or not table.longitude.between(-180,180).all():
            raise ValueError("Coordinates outside geographic ranges")
    if events.depth_km.lt(0).any():
        raise ValueError("Negative submitted event depth")
    t_ref = utc(truth.time).astype("int64").to_numpy()
    t_event = utc(events.time).astype("int64").to_numpy()
    dt = (t_event[None,:] - t_ref[:,None]) / 1e9
    lat_ref = np.radians(truth.latitude.to_numpy(float))[:,None]
    lat_event = np.radians(events.latitude.to_numpy(float))[None,:]
    dlon = np.radians(events.longitude.to_numpy(float))[None,:] - np.radians(truth.longitude.to_numpy(float))[:,None]
    hav = np.sin((lat_event-lat_ref)/2)**2 + np.cos(lat_ref)*np.cos(lat_event)*np.sin(dlon/2)**2
    distance = rubric["matching"]["earth_radius_km"] * 2 * np.arcsin(np.sqrt(np.clip(hav,0,1)))
    tg, dg = rubric["matching"]["time_seconds"], rubric["matching"]["horizontal_km"]
    valid = (np.abs(dt) <= tg) & (distance <= dg)
    dummy = 3 * (len(truth)+1)
    cost = np.full((len(truth),len(events)+len(truth)),float(dummy))
    cost[:,:len(events)] = np.where(valid,np.abs(dt)/tg+distance/dg,2*dummy)
    rows, cols = linear_sum_assignment(cost)
    keep = cols < len(events)
    rows, cols = rows[keep], cols[keep]
    horizontal, absolute_time = distance[rows,cols], np.abs(dt[rows,cols])
    accuracy = rubric["accuracy"]
    if accuracy.get("event_score") != "all_three_pass":
        raise RuntimeError("This evaluator requires the all_three_pass binary accuracy rubric")
    depth_limit = decimal_depth(accuracy["absolute_depth_km"])
    with localcontext() as context:
        # Round away from zero so even a long decimal just outside the
        # representable limit cannot round back onto the inclusive boundary.
        context.rounding = ROUND_UP
        depth_errors = [(decimal_depth(event) - decimal_depth(target)).copy_abs()
                        for event, target in zip(events.depth_km.iloc[cols], truth.depth_km.iloc[rows])]
    depth = np.asarray(depth_errors, dtype=float)
    checks = np.column_stack([horizontal <= accuracy["horizontal_km"],
                              np.array([error <= depth_limit for error in depth_errors], dtype=bool),
                              absolute_time <= accuracy["absolute_origin_time_seconds"]])
    passed_all = checks.all(axis=1)
    raw_accuracy = float(passed_all.mean()) if len(rows) else 0.
    recovery = len(rows)/len(truth)
    recovery_factor = scale(recovery,rubric["recovery"]["zero"],rubric["recovery"]["full"])
    accuracy_factor = scale(raw_accuracy,accuracy["zero"],accuracy["full"])
    matches = []
    for index, (r,c) in enumerate(zip(rows,cols)):
        matches.append({"target_id": str(truth.iloc[r].target_id), "event_id": str(events.iloc[c].event_id),
            "horizontal_error_km": float(horizontal[index]), "absolute_depth_error_km": float(depth[index]),
            "absolute_origin_time_error_seconds": float(absolute_time[index]),
            "event_score": float(passed_all[index]),
            "number_passed": int(checks[index].sum()),
            "horizontal_passed": bool(checks[index,0]), "depth_passed": bool(checks[index,1]),
            "origin_time_passed": bool(checks[index,2])})
    errors = {}
    for name, values in [("horizontal_km",horizontal),("absolute_depth_km",depth),
                          ("absolute_origin_time_seconds",absolute_time)]:
        errors[name] = {"mean": float(values.mean()) if len(values) else None,
                       "median": float(np.median(values)) if len(values) else None}
    return {"catalogue_score": recovery_factor*accuracy_factor, "matched_targets": len(rows),
            "reference_count": len(truth), "candidate_count": len(events),
            "recovery_fraction": recovery, "recovery_factor": recovery_factor,
            "raw_accuracy_score": raw_accuracy, "accuracy_factor": accuracy_factor,
            "accuracy_event_rule": accuracy["event_score"],
            "accuracy_limits": {key:accuracy[key] for key in
                                ("horizontal_km","absolute_depth_km","absolute_origin_time_seconds")},
            "matching_limits": {"time_seconds":tg,"horizontal_km":dg},
            "passed_all_three": int(passed_all.sum()),
            "metric_pass_counts": checks.sum(axis=0).astype(int).tolist(),
            "metric_pass_fractions": checks.mean(axis=0).tolist() if len(rows) else [0.,0.,0.],
            "score_scales": {"accuracy_zero": accuracy["zero"], "accuracy_full": accuracy["full"],
                             "recovery_zero": rubric["recovery"]["zero"], "recovery_full": rubric["recovery"]["full"]},
            "event_score_counts": {str(k): int((passed_all==k).sum()) for k in (0,1)},
            "number_of_passed_metrics_counts": {str(k): int((checks.sum(axis=1)==k).sum()) for k in range(4)},
            "errors": errors, "matches": matches}


def source_archive_files(data):
    files = {}
    modes = {}
    directories = set()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        python_count = sum(not entry.is_dir() and PurePosixPath(entry.filename).suffix == ".py"
                           for entry in entries)
        if python_count > 200 or sum(entry.file_size for entry in entries) > 20*1024**2:
            raise ValueError("Source archive exceeds 200 Python files or 20 MiB uncompressed")
        for info in archive.infolist():
            name = PurePosixPath(info.filename)
            if (name.is_absolute() or ".." in name.parts or "\\" in info.filename
                    or info.orig_filename != info.filename):
                raise ValueError("Unsafe source archive path")
            mode = info.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if kind not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG):
                raise ValueError("Source archive must contain regular files and directories, not links or special files")
            if info.is_dir():
                directories.add(str(name))
                continue
            if not name.parts:
                raise ValueError("Unsafe source archive path")
            if str(name) in files:
                raise ValueError("Duplicate source archive member")
            if info.flag_bits & 1 or info.compress_type not in (
                    zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
                raise ValueError("Unreadable encrypted or unsupported source archive member")
            try:
                content = archive.read(info)
            except OSError as error:
                if (info.compress_type == zipfile.ZIP_BZIP2 and error.errno is None
                        and str(error) == "Invalid data stream"):
                    raise ValueError("Corrupt BZIP2 source archive member") from error
                raise
            if name.suffix.lower() in SERIALIZED_SUFFIXES:
                raise ValueError("Source archive contains prohibited serialized data")
            if name.suffix == ".py":
                python_text(content)
            elif not plain_text(content):
                raise ValueError("Source archive contains a binary dependency rather than ordinary text")
            files[str(name)] = content
            modes[str(name)] = 0o755 if mode & 0o111 else 0o644
    for name in [*files, *directories]:
        if (name in files and name in directories
                or any(str(parent) in files for parent in PurePosixPath(name).parents)):
            raise ValueError("Conflicting source archive file/directory paths")
    return files, modes


def local_module(path, files):
    return f"{path}.py" in files or f"{path}/__init__.py" in files


def local_relative_import(node, name, files):
    # Both pkg/__init__.py and pkg/module.py have package "pkg".
    parents = PurePosixPath(name).parents
    if node.level >= len(parents):
        return False
    base = parents[node.level - 1]
    target = base.joinpath(*(node.module or "").split("."))
    # A namespace package can also supply a local child without __init__.py.
    return local_module(target, files) or any(
        local_module(target / alias.name, files) for alias in node.names)


def audit_source(outputs):
    files, _ = source_archive_files(outputs["source.zip"])
    if files.get("solver.py") != outputs["solver.py"]:
        raise ValueError("source.zip does not contain the submitted root solver.py")
    for name, content in files.items():
        if PurePosixPath(name).suffix != ".py":
            continue
        tree = ast.parse(python_text(content), filename=name)
        if name == "solver.py":
            functions = {node.name:node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
            if FUNCTIONS-set(functions):
                raise ValueError("solver.py lacks required interfaces")
            for function in FUNCTIONS:
                body = [node for node in functions[function].body if not isinstance(node,ast.Expr)
                        or not isinstance(node.value,ast.Constant) or not isinstance(node.value.value,str)]
                if not body or all(isinstance(node,(ast.Pass,ast.Raise)) for node in body):
                    raise ValueError(f"Unimplemented interface: {function}")
        for node in ast.walk(tree):
            modules = []
            if isinstance(node,ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node,ast.ImportFrom):
                if node.level and local_relative_import(node, name, files):
                    continue
                modules = [node.module or ""]
                modules.extend((node.module+"."+alias.name) for alias in node.names if node.module)
                if node.module == "sklearn.linear_model" and any(alias.name == "RANSACRegressor" for alias in node.names):
                    raise ValueError("Prohibited RANSAC implementation import")
            # A root-level namesake cannot satisfy a relative import.
            relative = isinstance(node, ast.ImportFrom) and node.level
            external_modules = [module for module in modules if
                                relative or not local_module(module.split(".")[0], files)]
            if any(module == forbidden or module.startswith(forbidden+".")
                   for module in external_modules for forbidden in FORBIDDEN_MODULES):
                raise ValueError("Prohibited solver import")
    python_count = sum(PurePosixPath(name).suffix == ".py" for name in files)
    return {"python_file_count": python_count, "text_dependency_count": len(files) - python_count,
            "static_screen_passed": True,
            "full_algorithm_compliance_certified": False}



def validate_parameter(value, rule, label):
    """Validate a declared choice; normalize numeric types for trial identity."""
    if value is None and rule.get("nullable"):
        return None
    kind = rule["type"]
    if kind == "boolean":
        if type(value) is not bool:
            raise ValueError(f"{label} must be Boolean")
        return value
    if kind in {"number", "integer"}:
        if type(value) not in (int, float) or (kind == "integer" and type(value) is not int):
            raise ValueError(f"{label} must have type {kind}")
        if not np.isfinite(value) or not rule["minimum"] <= value <= rule["maximum"]:
            raise ValueError(f"{label} is outside the public inclusive range")
        if kind == "integer":
            return int(value)
        # JSON serializes -0.0 differently although it is the same setting.
        return 0.0 if value == 0 else float(value)
    if kind == "schedule":
        if not isinstance(value, list) or not rule["minimum_blocks"] <= len(value) <= rule["maximum_blocks"]:
            raise ValueError(f"{label} has an invalid block count")
        normalized = []
        for index, block in enumerate(value):
            if not isinstance(block, dict) or set(block) != set(rule["fields"]):
                raise ValueError(f"{label}[{index}] has missing or unknown block fields")
            normalized.append({key: validate_parameter(block[key], field, f"{label}[{index}].{key}")
                               for key, field in rule["fields"].items()})
        if sum(block["iterations"] for block in normalized) > rule["maximum_total_iterations"]:
            raise ValueError(f"{label} exceeds the iteration budget")
        return normalized
    raise ValueError(f"Unsupported parameter type for {label}")


def validate_stage_parameters(stage, values, rules):
    if not isinstance(values, dict) or set(values) != set(rules):
        raise ValueError(f"{stage} configuration has missing or unknown tuning fields")
    normalized = {key: validate_parameter(values[key], rule, f"{stage}.{key}")
                  for key, rule in rules.items()}
    if stage == "hypodd" and normalized["ph2dt_max_observations"] < max(
            normalized["ph2dt_min_links"], normalized["ph2dt_min_observations"]):
        raise ValueError("HypoDD observation cap is below the required shared-observation count")
    return normalized


def audit_parameter_selection(outputs, references):
    bounds = json.loads(references["parameter_ranges.json"])
    config = json.loads(outputs["config.json"])
    evidence = json.loads(outputs["parameter_selection.json"])
    stages = set(bounds["stages"])
    if (not isinstance(config, dict) or isinstance(config.get("schema_version"), bool) or config.get("schema_version") != 1
            or not stages.issubset(config)
            or set(config) - stages - {"schema_version", "metadata"}):
        raise ValueError("config.json must contain the selected stage objects and schema_version=1")
    if "metadata" in config and not isinstance(config["metadata"], dict):
        raise ValueError("Configuration metadata must be an object")
    if (not isinstance(evidence, dict) or isinstance(evidence.get("schema_version"), bool) or evidence.get("schema_version") != 1
            or evidence.get("ground_truth_used") is not False
            or not isinstance(evidence.get("selection_method"), str)
            or not evidence["selection_method"].strip()
            or not isinstance(evidence.get("stages"), dict)
            or set(evidence["stages"]) != stages):
        raise ValueError("Invalid parameter-selection evidence or ground-truth-use declaration")
    audits = {}
    for stage, rules in bounds["stages"].items():
        chosen = validate_stage_parameters(stage, config[stage], rules)
        record = evidence["stages"][stage]
        if (not isinstance(record, dict) or not isinstance(record.get("rationale"), str)
                or not record["rationale"].strip()
                or not isinstance(record.get("trials"), list)
                or not bounds["minimum_distinct_trials_per_stage"] <= len(record["trials"]) <= bounds["maximum_trials_per_stage"]):
            raise ValueError(f"{stage} needs a rationale and bounded executed alternatives")
        trial_ids, distinct, selected = set(), set(), None
        for trial in record["trials"]:
            if (not isinstance(trial, dict) or not isinstance(trial.get("trial_id"), str)
                    or not trial["trial_id"].strip() or trial["trial_id"] in trial_ids
                    or not isinstance(trial.get("status"), str) or trial["status"] not in {"completed", "failed"}
                    or not isinstance(trial.get("subset_description"), str)
                    or not trial["subset_description"].strip()):
                raise ValueError(f"Malformed or repeated {stage} trial")
            trial_ids.add(trial["trial_id"])
            parameters = validate_stage_parameters(stage, trial.get("parameters"), rules)
            distinct.add(json.dumps(parameters, sort_keys=True, allow_nan=False))
            diagnostic = trial.get("diagnostics")
            required = bounds["selection_evidence"]["common_diagnostics"][:]
            if stage == "hypodd":
                required += bounds["selection_evidence"]["hypodd_additional_diagnostics"]
            if not isinstance(diagnostic, dict) or not set(required).issubset(diagnostic):
                raise ValueError(f"Missing {stage} selection diagnostics")
            for name in required:
                value = diagnostic[name]
                if name.endswith("_count"):
                    if type(value) is not int or value < 0:
                        raise ValueError(f"Invalid {stage} diagnostic count: {name}")
                elif name == "median_abs_time_residual_seconds" and value is None:
                    if trial["status"] == "completed" and diagnostic["used_pick_count"] != 0:
                        raise ValueError(f"{stage} completed trial omitted a defined residual median")
                elif type(value) not in (int, float) or not np.isfinite(value) or value < 0:
                    raise ValueError(f"Invalid {stage} selection diagnostic: {name}")
            if diagnostic["used_pick_count"] > diagnostic["input_pick_count"]:
                raise ValueError(f"{stage} trial uses more picks than it evaluated")
            if stage == "hypodd":
                if diagnostic["accepted_event_count"] > diagnostic["linked_event_count"]:
                    raise ValueError("HypoDD solved count exceeds linked-event count")
                if diagnostic["dd_observation_count"] < diagnostic["pair_count"]:
                    raise ValueError("HypoDD pair count exceeds differential-observation count")
            if trial["status"] == "failed" and (
                    not isinstance(trial.get("failure_reason"), str) or not trial["failure_reason"].strip()):
                raise ValueError(f"{stage} failed trial lacks its failure reason")
            if trial["trial_id"] == record.get("selected_trial_id"):
                selected = trial
                if parameters != chosen:
                    raise ValueError(f"{stage} selected trial differs from config.json")
        if len(distinct) < bounds["minimum_distinct_trials_per_stage"]:
            raise ValueError(f"{stage} alternatives do not contain distinct parameter settings")
        if selected is None or selected["status"] != "completed":
            raise ValueError(f"{stage} must select a completed declared trial")
        audits[stage] = {"trial_count": len(record["trials"]), "distinct_parameter_sets": len(distinct),
                         "selected_trial_id": selected["trial_id"]}
    return {"declared_parameters_within_ranges": True, "stages": audits,
            "actual_trial_execution_certified": False}


def artifact_gate(outputs, references):
    absent = [name for name in REQUIRED_OUTPUTS if name not in outputs]
    if absent:
        raise ValueError("Missing output artifacts: "+", ".join(absent))
    source_audit = audit_source(outputs)
    parameter_audit = audit_parameter_selection(outputs, references)
    manifest = json.loads(outputs["run_manifest.json"])
    config = json.loads(outputs["config.json"])
    expected_input = json.loads(references["input_manifest.json"])
    if not isinstance(config,dict) or not outputs["report.md"].strip() or not outputs["run.sh"].strip():
        raise ValueError("Missing configuration, run command or report")
    if not isinstance(manifest, dict):
        raise ValueError("run_manifest.json must be an object")
    if isinstance(manifest.get("schema_version"), bool) or manifest.get("schema_version") != 1 or manifest.get("implementation") != "agent_written":
        raise ValueError("Invalid implementation manifest")
    if manifest.get("input_picks_sha256") != expected_input["picks_sha256"]:
        raise ValueError("Input picks checksum does not match the task")
    if manifest.get("double_difference_executed") is not True:
        raise ValueError("Double-difference execution not declared")
    if (not isinstance(manifest.get("used_adloc_in_final"), bool)
            or not isinstance(manifest.get("adloc_decision"), str)
            or not manifest["adloc_decision"].strip()):
        raise ValueError("ADLoc decision missing")
    if type(manifest.get("random_seed")) is not int:
        raise ValueError("Random seed missing")
    runtime = manifest.get("runtime_seconds")
    if type(runtime) not in (float, int) or not np.isfinite(runtime) or runtime < 0:
        raise ValueError("Invalid runtime")
    count_names = {"input_picks", "deduplicated_picks", "gamma_events", "seed_events",
                   "relocated_events", "assigned_picks", "dd_observations"}
    counts = manifest.get("counts")
    if (not isinstance(counts, dict) or not count_names.issubset(counts)
            or any(type(counts[name]) is not int or counts[name] < 0 for name in count_names)):
        raise ValueError("Manifest counts must be nonnegative integer fields in an object")

    raw = read_csv(references["input_picks.csv.gz"],"input_picks.csv.gz").set_index("raw_pick_id")
    dedup = read_csv(outputs["deduplication_map.csv.gz"],"deduplication_map.csv.gz")
    require(dedup,["raw_pick_id","representative_raw_pick_id"])
    raw_ids = integers(dedup.raw_pick_id,"raw pick IDs")
    rep_ids = integers(dedup.representative_raw_pick_id,"representative IDs")
    if len(dedup) != len(raw) or len(np.unique(raw_ids)) != len(raw) or set(raw_ids) != set(raw.index):
        raise ValueError("Dedup map does not cover every input pick exactly once")
    mapping = pd.Series(rep_ids,index=raw_ids).sort_index()
    expected = read_csv(references["expert_deduplication_map.csv.gz"],"expert_deduplication_map.csv.gz")
    expected = expected.set_index("raw_pick_id").representative_raw_pick_id.sort_index()
    if not np.array_equal(mapping.to_numpy(),expected.to_numpy()):
        raise ValueError("Dedup map differs from the public prescribed priority NMS rule")
    representatives = set(mapping.unique())
    memberships = read_csv(outputs["source_window_memberships.csv.gz"],"source_window_memberships.csv.gz")
    require(memberships,["representative_raw_pick_id","window_id"])
    expected_memberships = set(zip(mapping.to_numpy(),raw.loc[mapping.index,"window_id"]))
    actual_memberships = set(zip(integers(memberships.representative_raw_pick_id,"membership IDs"),memberships.window_id))
    if len(memberships) != len(actual_memberships) or actual_memberships != expected_memberships:
        raise ValueError("Source-window memberships are incomplete or duplicated")

    event_columns = ["event_id","time","latitude","longitude","depth_km","magnitude","num_picks"]
    tables = {name:read_csv(outputs[name],name) for name in
              ["gamma_events.csv","seed_events.csv","adloc_events.csv","events.csv"]}
    for name, table in tables.items():
        require(table,event_columns)
        if not table.event_id.is_unique or table.event_id.eq("").any():
            raise ValueError(f"Duplicated event IDs: {name}")
        if not np.isfinite(table[["latitude","longitude","depth_km","magnitude"]].to_numpy(float)).all():
            raise ValueError(f"Non-finite event parameters: {name}")
        if (integers(table.num_picks,"event pick counts") < 0).any():
            raise ValueError(f"Negative pick counts: {name}")
        utc(table.time)
    events, seeds = tables["events.csv"],tables["seed_events.csv"]
    require(events,["relocated"])
    if events.relocated.dtype != bool or not events.relocated.all():
        raise ValueError("Scored catalogue includes non-relocated/fallback rows")
    if not set(events.event_id).issubset(seeds.event_id):
        raise ValueError("Relocated events lack seed identities")
    assigned = read_csv(outputs["pick_assignments.csv.gz"],"pick_assignments.csv.gz")
    require(assigned,["representative_raw_pick_id","event_id","station_id","phase","pick_time","probability"])
    assigned_ids = integers(assigned.representative_raw_pick_id,"assigned pick IDs")
    if len(np.unique(assigned_ids)) != len(assigned) or not set(assigned_ids).issubset(representatives):
        raise ValueError("Repeated assigned picks or assignments to non-representatives")
    if not set(assigned.event_id).issubset(seeds.event_id) or assigned.duplicated(["event_id","station_id","phase"]).any():
        raise ValueError("Unknown seed or duplicate event/station/phase assignment")
    original = raw.loc[assigned_ids]
    if not original.amplitude_metadata_valid.all() or not (original.amplitude_m_per_s.to_numpy(float)>0).all():
        raise ValueError("Assignments include invalid velocity amplitudes")
    if not np.array_equal(original.station_id.to_numpy(),assigned.station_id.to_numpy()) or not np.array_equal(original.phase.to_numpy(),assigned.phase.to_numpy()):
        raise ValueError("Assignment station/phase differs from original picks")
    if not np.array_equal(utc(original.pick_time).astype("int64"),utc(assigned.pick_time).astype("int64")):
        raise ValueError("Assigned absolute pick times were changed")
    if not np.allclose(original.probability.to_numpy(float),assigned.probability.to_numpy(float),rtol=0,atol=1e-12):
        raise ValueError("Assigned probabilities were changed")
    dd = read_csv(outputs["dd_observations.csv.gz"],"dd_observations.csv.gz")
    dd_columns = ["event_id_1","event_id_2","station_id","phase","raw_pick_id_1","raw_pick_id_2","observed_delta_seconds","weight"]
    require(dd,dd_columns)
    left_ids,right_ids = integers(dd.raw_pick_id_1,"DD left IDs"),integers(dd.raw_pick_id_2,"DD right IDs")
    assignment = assigned.set_index("representative_raw_pick_id")
    if not set(left_ids).issubset(assignment.index) or not set(right_ids).issubset(assignment.index):
        raise ValueError("DD observations reference unassigned picks")
    left,right = assignment.loc[left_ids],assignment.loc[right_ids]
    for column in ["station_id","phase"]:
        if not np.array_equal(left[column].to_numpy(),dd[column].to_numpy()) or not np.array_equal(right[column].to_numpy(),dd[column].to_numpy()):
            raise ValueError("DD station/phase mismatch")
    if not np.array_equal(left.event_id.to_numpy(),dd.event_id_1.to_numpy()) or not np.array_equal(right.event_id.to_numpy(),dd.event_id_2.to_numpy()) or dd.event_id_1.eq(dd.event_id_2).any():
        raise ValueError("DD event identities are inconsistent")
    actual_delta = (utc(left.pick_time).astype("int64").to_numpy()-utc(right.pick_time).astype("int64").to_numpy())/1e9
    if not np.allclose(actual_delta,dd.observed_delta_seconds.to_numpy(float),rtol=0,atol=1e-6):
        raise ValueError("DD observations do not preserve absolute observed arrivals")
    if not np.isfinite(dd.weight.to_numpy(float)).all() or dd.weight.lt(0).any():
        raise ValueError("Invalid exported differential weights")
    positive = dd[dd.weight.gt(0)]
    if not set(events.event_id).issubset(set(positive.event_id_1)|set(positive.event_id_2)):
        raise ValueError("A scored event has no positive-weight differential link")
    expected_counts = {"input_picks":len(raw),"deduplicated_picks":len(representatives),
        "gamma_events":len(tables["gamma_events.csv"]),"seed_events":len(seeds),
        "relocated_events":len(events),"assigned_picks":len(assigned),"dd_observations":len(dd)}
    if not isinstance(manifest.get("counts"),dict) or any(manifest["counts"].get(key)!=value for key,value in expected_counts.items()):
        raise ValueError("Manifest counts do not agree with artifacts")
    return {"counts":expected_counts,"source_audit":source_audit,
            "parameter_selection_audit":parameter_audit}


def score_submission(outputs, references, *, catalogue_only=False):
    missing_reference = [name for name in REQUIRED_REFERENCES if name not in references]
    if missing_reference:
        raise RuntimeError("Missing evaluator reference files: "+", ".join(missing_reference))
    rubric = json.loads(references["rubric.json"])
    truth = read_csv(references["ground_truth.csv"],"ground_truth.csv")
    if len(truth) != rubric["recovery"]["denominator"]:
        raise RuntimeError("Reference target count differs from rubric")
    result = {"score":0.,"artifact_gate_passed":False,"catalogue_only":catalogue_only,
              "implementation_compliance_certified":False,"failures":[]}
    try:
        if "events.csv" not in outputs:
            raise ValueError("Missing events.csv")
        result.update(catalogue_score(read_csv(outputs["events.csv"],"events.csv"),truth,rubric))
        if catalogue_only:
            result["score"] = result["catalogue_score"]
            result["artifact_gate_bypassed_for_calibration"] = True
        else:
            result["artifact_audit"] = artifact_gate(outputs,references)
            result["artifact_gate_passed"] = True
            result["score"] = result["catalogue_score"]
    except CANDIDATE_ERRORS as error:
        result["failures"].append(f"{type(error).__name__}: {error}")
        result["score"] = 0.
    return result
