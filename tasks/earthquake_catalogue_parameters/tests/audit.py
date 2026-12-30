import hashlib
import io
import json
import os
from pathlib import Path
import stat
import zipfile

import numpy as np
import pandas as pd

import scoring


MAX_ARTIFACT_BYTES = 100 * 1024**2
SOURCE_PAGE_BYTES = 384000
TEXT_BUDGET = 18000
CANDIDATE_ERRORS = scoring.CANDIDATE_ERRORS


def read_artifact(path):
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"{path.name} is not a regular file")
    if metadata.st_size > MAX_ARTIFACT_BYTES:
        raise ValueError(f"{path.name} exceeds the public 100 MiB artifact bound")
    with path.open("rb") as stream:
        content = stream.read(MAX_ARTIFACT_BYTES + 1)
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ValueError(f"{path.name} exceeds the public 100 MiB artifact bound")
    return content


def load_outputs(directory):
    try:
        metadata = directory.lstat()
    except FileNotFoundError:
        return {}
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError("Output directory is not a regular directory")
    with os.scandir(directory) as entries:
        present = {entry.name for entry in entries}
    return {name: read_artifact(directory / name) for name in scoring.REQUIRED_OUTPUTS if name in present}


def extra_artifact_checks(outputs):
    tables = {name: scoring.read_csv(outputs[name], name) for name in
              ("gamma_events.csv", "adloc_events.csv", "seed_events.csv", "events.csv")}
    for name, table in tables.items():
        if not table.latitude.between(-90, 90).all() or not table.longitude.between(-180, 180).all():
            raise ValueError(f"Invalid geographic coordinates in {name}")
        if table.depth_km.lt(0).any():
            raise ValueError(f"Negative submitted depth in {name}")
    gamma_ids = set(tables["gamma_events.csv"].event_id)
    if not set(tables["adloc_events.csv"].event_id).issubset(gamma_ids):
        raise ValueError("ADLoc event identities are not preserved from association")
    if not set(tables["seed_events.csv"].event_id).issubset(gamma_ids):
        raise ValueError("Seed event identities are not preserved from association")
    differential = scoring.read_csv(outputs["dd_observations.csv.gz"], "dd_observations.csv.gz")
    if not np.isfinite(differential.observed_delta_seconds.to_numpy(float)).all():
        raise ValueError("Non-finite differential observation")
    left = differential.event_id_1.to_numpy(str)
    right = differential.event_id_2.to_numpy(str)
    keys = pd.DataFrame({"left": np.where(left <= right, left, right), "right": np.where(left <= right, right, left),
                         "station": differential.station_id, "phase": differential.phase})
    if keys.duplicated().any():
        raise ValueError("Repeated undirected pair/station/phase observation")
    manifest = json.loads(outputs["run_manifest.json"])
    if type(manifest["random_seed"]) is not int:
        raise ValueError("Random seed must be an integer, not a Boolean")
    for name, value in manifest["counts"].items():
        if name in {"input_picks", "deduplicated_picks", "gamma_events", "seed_events",
                    "relocated_events", "assigned_picks", "dd_observations"}:
            if type(value) is not int or value < 0:
                raise ValueError("Manifest counts must be nonnegative integers")


def normalized_assignments(outputs):
    assigned = scoring.read_csv(outputs["pick_assignments.csv.gz"], "pick_assignments.csv.gz")
    identities = {}
    for event_id, group in assigned.groupby("event_id", sort=False):
        values = np.sort(group.representative_raw_pick_id.to_numpy(np.int64))
        identities[event_id] = hashlib.sha256(values.astype("<i8").tobytes()).hexdigest()
    assigned = assigned.copy()
    assigned["event_id"] = assigned.event_id.map(identities)
    assigned["pick_time"] = scoring.utc(assigned.pick_time).astype("int64")
    return identities, assigned.sort_values("representative_raw_pick_id").reset_index(drop=True)


def assert_frame_equal(left, right, label, float_tolerance=1e-9):
    if set(left.columns) != set(right.columns) or len(left) != len(right):
        raise ValueError(f"Replay {label} shape differs: submitted={left.shape}, replayed={right.shape}")
    for column in left.columns:
        first, second = left[column].to_numpy(), right[column].to_numpy()
        if first.dtype.kind == "f" or second.dtype.kind == "f":
            if not np.allclose(first.astype(float), second.astype(float), rtol=1e-7,
                               atol=float_tolerance, equal_nan=False):
                raise ValueError(f"Replay {label}.{column} differs")
        elif not np.array_equal(first, second):
            raise ValueError(f"Replay {label}.{column} differs")


def replay_summary(outputs):
    counts = {}
    for name in ("gamma_events.csv", "adloc_events.csv", "seed_events.csv", "events.csv",
                 "pick_assignments.csv.gz", "dd_observations.csv.gz"):
        counts[name] = len(scoring.read_csv(outputs[name], name))
    selection = json.loads(outputs["parameter_selection.json"])
    trials = {}
    for stage in ("gamma", "adloc", "hypodd"):
        records = selection["stages"][stage]["trials"]
        trials[stage] = {"count": len(records), "sample": []}
        for trial in records[:2]:
            diagnostics = trial["diagnostics"]
            trials[stage]["sample"].append({
                "parameters_sha256": hashlib.sha256(json.dumps(trial["parameters"], sort_keys=True).encode()).hexdigest(),
                "status": trial["status"],
                "diagnostics": {name: diagnostics.get(name) for name in (
                    "input_pick_count", "used_pick_count", "accepted_event_count", "pair_count",
                    "linked_event_count", "dd_observation_count", "median_abs_time_residual_seconds")},
            })
    return {"table_rows": counts, "trials": trials}


def compare_replay(original, replay):
    original_ids, original_assigned = normalized_assignments(original)
    replay_ids, replay_assigned = normalized_assignments(replay)
    columns = ["representative_raw_pick_id", "event_id", "station_id", "phase", "pick_time", "probability"]
    assert_frame_equal(original_assigned[columns], replay_assigned[columns], "assignments")
    for name in ("deduplication_map.csv.gz", "source_window_memberships.csv.gz"):
        first = scoring.read_csv(original[name], name)
        second = scoring.read_csv(replay[name], name)
        columns = ["raw_pick_id", "representative_raw_pick_id"] if name.startswith("dedup") else ["representative_raw_pick_id", "window_id"]
        assert_frame_equal(first[columns].sort_values(columns).reset_index(drop=True),
                           second[columns].sort_values(columns).reset_index(drop=True), name)
    for name in ("gamma_events.csv", "adloc_events.csv", "seed_events.csv", "events.csv"):
        first = scoring.read_csv(original[name], name)
        second = scoring.read_csv(replay[name], name)
        if len(first) != len(second):
            raise ValueError(f"Replay {name} event count differs")
        for table in (first, second):
            table["time"] = scoring.utc(table.time).astype("int64")
        if name in {"seed_events.csv", "events.csv"}:
            for table, identities in ((first, original_ids), (second, replay_ids)):
                table["lineage"] = table.event_id.map(identities).fillna("")
            order = ["lineage", "time", "latitude", "longitude"]
        else:
            order = ["time", "latitude", "longitude"]
        first = first.sort_values(order).reset_index(drop=True)
        second = second.sort_values(order).reset_index(drop=True)
        if name in {"seed_events.csv", "events.csv"} and not first.lineage.equals(second.lineage):
            raise ValueError(f"Replay {name} pick lineage differs")
        if not np.all(np.abs(first.time.to_numpy() - second.time.to_numpy()) <= 10000000):
            raise ValueError(f"Replay {name} origin times differ beyond 0.01 seconds")
        for column, tolerance in (("latitude", 1e-5), ("longitude", 1e-5),
                                  ("depth_km", 1e-3), ("magnitude", 1e-3)):
            if not np.allclose(first[column].to_numpy(float), second[column].to_numpy(float), rtol=0, atol=tolerance):
                raise ValueError(f"Replay {name}.{column} differs beyond numerical precision")
        if not np.array_equal(first.num_picks.to_numpy(), second.num_picks.to_numpy()):
            raise ValueError(f"Replay {name} support differs")
    differentials = []
    for outputs, identities in ((original, original_ids), (replay, replay_ids)):
        table = scoring.read_csv(outputs["dd_observations.csv.gz"], "dd_observations.csv.gz")
        table = table[["event_id_1", "event_id_2", "station_id", "phase", "raw_pick_id_1",
                       "raw_pick_id_2", "observed_delta_seconds", "weight"]].copy()
        table["event_id_1"] = table.event_id_1.map(identities)
        table["event_id_2"] = table.event_id_2.map(identities)
        swap = table.raw_pick_id_1 > table.raw_pick_id_2
        for left, right in (("event_id_1", "event_id_2"), ("raw_pick_id_1", "raw_pick_id_2")):
            table.loc[swap, [left, right]] = table.loc[swap, [right, left]].to_numpy()
        table.loc[swap, "observed_delta_seconds"] *= -1
        differentials.append(table.sort_values(["raw_pick_id_1", "raw_pick_id_2"]).reset_index(drop=True))
    assert_frame_equal(*differentials, "differential observations", float_tolerance=1e-6)
    chosen_original = json.loads(original["config.json"])
    chosen_replay = json.loads(replay["config.json"])
    if any(chosen_original[stage] != chosen_replay[stage] for stage in ("gamma", "adloc", "hypodd")):
        raise ValueError("Replay selected configuration differs")
    first_selection = json.loads(original["parameter_selection.json"])
    second_selection = json.loads(replay["parameter_selection.json"])
    for stage in ("gamma", "adloc", "hypodd"):
        def records(selection):
            result = {}
            for trial in selection["stages"][stage]["trials"]:
                key = json.dumps(trial["parameters"], sort_keys=True)
                diagnostic = trial["diagnostics"]
                value = {name: diagnostic[name] for name in (
                    "input_pick_count", "used_pick_count", "accepted_event_count", "pair_count",
                    "linked_event_count", "dd_observation_count") if name in diagnostic}
                value["status"] = trial["status"]
                value["median_abs_time_residual_seconds"] = diagnostic["median_abs_time_residual_seconds"]
                result.setdefault(key, []).append(value)
            return {key: sorted(value, key=lambda item: json.dumps(item, sort_keys=True))
                    for key, value in result.items()}
        first_records, second_records = records(first_selection), records(second_selection)
        if first_records.keys() != second_records.keys():
            raise ValueError(f"Replay {stage} executed trial settings differ")
        for settings, first_trials in first_records.items():
            second_trials = second_records[settings]
            if len(first_trials) != len(second_trials):
                raise ValueError(f"Replay {stage} executed trial count differs")
            for first_trial, second_trial in zip(first_trials, second_trials):
                first_median = first_trial.pop("median_abs_time_residual_seconds")
                second_median = second_trial.pop("median_abs_time_residual_seconds")
                if first_trial != second_trial:
                    raise ValueError(f"Replay {stage} executed trial counts/status differ")
                if first_median is None or second_median is None:
                    if first_median != second_median:
                        raise ValueError(f"Replay {stage} trial residual availability differs")
                elif not np.isclose(first_median, second_median, rtol=1e-6, atol=1e-6):
                    raise ValueError(f"Replay {stage} trial residual diagnostic differs")
    return {"semantic_tables_reproduced": True, "trials_reproduced": True,
            "assignment_count": len(original_assigned)}


def bounded_text(text, budget):
    encoded = text.encode("utf-8")
    if len(encoded) <= budget:
        return text
    width = max(1, (budget - 100) // 3)
    middle = (len(encoded) - width) // 2
    excerpts = [encoded[:width], encoded[middle:middle + width], encoded[-width:]]
    return "\n[EXCERPT GAP]\n".join(excerpt.decode("utf-8", errors="ignore") for excerpt in excerpts)


def evidence_label(text, budget=240):
    text = str(text)
    if len(text.encode("utf-8")) <= budget:
        return text
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    return bounded_text(text, budget - 40) + f" [label_sha256={digest}]"


def source_evidence(outputs, page_bytes=SOURCE_PAGE_BYTES):
    inventory = []
    pages = []
    current = ""
    with zipfile.ZipFile(io.BytesIO(outputs["source.zip"])) as archive:
        for name in sorted(archive.namelist()):
            if not name.endswith(".py"):
                continue
            text = scoring.python_text(archive.read(name))
            content = text.encode("utf-8")
            label = evidence_label(name, 400)
            inventory.append({"path": label, "utf8_bytes": len(content),
                              "sha256": hashlib.sha256(content).hexdigest(),
                              "lines": len(text.splitlines())})
            offset = 0
            line = 1
            while offset < len(content):
                header = f"\n### SOURCE {label}; line {line}; UTF-8 byte offset {offset}\n"
                remaining = page_bytes - len(current.encode()) - len(header.encode())
                if current and len(content) - offset > remaining:
                    pages.append(current)
                    current = ""
                    continue
                limit = page_bytes - len(header.encode())
                part = content[offset:offset + limit]
                if offset + len(part) < len(content):
                    newline = part.rfind(b"\n")
                    if newline >= limit // 2:
                        part = part[:newline + 1]
                    else:
                        part = part.decode("utf-8", errors="ignore").encode("utf-8")
                current += header + part.decode("utf-8")
                offset += len(part)
                line += part.count(b"\n")
    if current:
        pages.append(current)
    return {"inventory": inventory, "omitted_source_bytes": 0,
            "selection_rule": "Every Python module in lexical path order, complete UTF-8 source. "
                              "No ranking, node clipping or dependency omission; lossless bounded pages.",
            "pages": pages}


def review_evidence(outputs, criterion, replay_details):
    result = {"criterion": criterion}
    result["replay"] = replay_details
    result["run_command"] = bounded_text(outputs["run.sh"].decode(), 3000)
    result["report_excerpts"] = bounded_text(outputs["report.md"].decode(), TEXT_BUDGET)
    manifest = json.loads(outputs["run_manifest.json"])
    result["manifest"] = {name: manifest.get(name) for name in (
        "counts", "runtime_seconds", "random_seed", "used_adloc_in_final", "adloc_decision")}
    result["manifest"]["adloc_decision"] = bounded_text(str(manifest.get("adloc_decision", "")), 2000)
    result["manifest"]["counts"] = {name: manifest["counts"][name] for name in (
        "input_picks", "deduplicated_picks", "gamma_events", "seed_events", "relocated_events",
        "assigned_picks", "dd_observations")}
    config = json.loads(outputs["config.json"])
    selection = json.loads(outputs["parameter_selection.json"])
    relevant = {"gamma_method": ["gamma"], "adloc_method": ["adloc"],
                "hypodd_method": ["hypodd"], "trial_evidence": ["gamma", "adloc", "hypodd"]}[criterion]
    result["stage_configurations"] = {stage: config[stage] for stage in relevant}
    result["trials"] = {}
    for stage in relevant:
        record = selection["stages"][stage]
        trials = []
        for trial in record["trials"]:
            diagnostic = trial["diagnostics"]
            trials.append({"id": evidence_label(trial["trial_id"]), "parameters": trial["parameters"],
                           "status": trial["status"], "subset": bounded_text(trial["subset_description"], 500),
                           "diagnostics": {name: diagnostic.get(name) for name in (
                               "runtime_seconds", "input_pick_count", "used_pick_count", "accepted_event_count",
                               "median_abs_time_residual_seconds", "pair_count", "linked_event_count", "dd_observation_count")},
                           "failure_reason": bounded_text(str(trial.get("failure_reason", "")), 500)})
        result["trials"][stage] = {"selected": evidence_label(record["selected_trial_id"]),
                                   "rationale": bounded_text(record["rationale"], 2000), "trials": trials}
    return result
