import configparser
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import stat
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
SEQUENCES = ("MDBK-run07", "OK-run03", "CRE-BAG2-run03", "PL1Ut-run03", "3T3-run05")


class SubmissionError(ValueError):
    pass


def sequence_length(sequence):
    config = configparser.ConfigParser()
    with (ASSETS / "gt" / sequence / "seqinfo.ini").open(encoding="utf-8") as incoming:
        config.read_file(incoming)
    return config.getint("Sequence", "seqLength")


def integer(token):
    try:
        value = Decimal(token.strip())
    except InvalidOperation as error:
        raise SubmissionError("Expected an integer") from error
    if not value.is_finite() or value != value.to_integral_value() or value <= 0:
        raise SubmissionError("Expected a positive integer")
    if value > Decimal("1e309"):
        raise SubmissionError("Integer is outside finite numeric range")
    return int(value)


def submission_mode(path):
    try:
        return path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError) as error:
        raise SubmissionError(f"Missing or nonregular path: {path.name}") from error


def regular_file(path):
    if not stat.S_ISREG(submission_mode(path)):
        raise SubmissionError(f"Missing or nonregular file: {path.name}")


def submission_lines(incoming):
    try:
        yield from incoming
    except UnicodeDecodeError as error:
        raise SubmissionError(f"{Path(incoming.name).name}: invalid UTF-8 text") from error


def normalize_submission(source, destination):
    source, destination = Path(source), Path(destination)
    if not stat.S_ISDIR(submission_mode(source)):
        raise SubmissionError("Missing or nonregular output directory")
    destination.mkdir(parents=True, exist_ok=True)
    total_rows = 0
    for sequence in SEQUENCES:
        track_path = source / f"{sequence}.txt"
        lineage_path = source / f"{sequence}_lineage.txt"
        regular_file(track_path)
        regular_file(lineage_path)
        length = sequence_length(sequence)
        first_frames, identities, seen = {}, {}, set()
        tracks = {}
        with track_path.open(encoding="utf-8-sig") as incoming:
            for line_number, line in enumerate(submission_lines(incoming), 1):
                if not line.strip():
                    continue
                fields = line.strip().split(",")
                label = f"{track_path.name}:{line_number}"
                if len(fields) != 10:
                    raise SubmissionError(f"{label}: expected 10 comma-separated numbers")
                try:
                    values = [float(field) for field in fields]
                except ValueError as error:
                    raise SubmissionError(f"{label}: nonnumeric field") from error
                if not all(math.isfinite(value) for value in values):
                    raise SubmissionError(f"{label}: nonfinite field")
                frame, identity = integer(fields[0]), integer(fields[1])
                if frame > length:
                    raise SubmissionError(f"{label}: frame outside 1..{length}")
                if values[4] <= 0 or values[5] <= 0:
                    raise SubmissionError(f"{label}: nonpositive width or height")
                if values[7:] != [-1, -1, -1]:
                    raise SubmissionError(f"{label}: trailing fields must be -1,-1,-1")
                if (frame, identity) in seen:
                    raise SubmissionError(f"{label}: duplicate (frame, id)")
                seen.add((frame, identity))
                first_frames[identity] = min(first_frames.get(identity, frame), frame)
                tracks.setdefault(identity, []).append((frame, values[2:7]))
        if not tracks:
            raise SubmissionError(f"{track_path.name}: empty tracks")
        total_rows += len(seen)
        # Break assignment ties consistently across frames. Neither row order, ID nor
        # confidence should affect the order of otherwise equivalent predictions.
        for rows in tracks.values():
            rows.sort()
        with (destination / track_path.name).open("w", encoding="utf-8") as outgoing:
            for identity in sorted(tracks, key=lambda i: [(t, v[:4]) for t, v in tracks[i]]):
                identities[identity] = len(identities) + 1
                for frame, values in tracks[identity]:
                    normalized = [str(frame), str(identities[identity]), *map(repr, values)]
                    outgoing.write(",".join(normalized + ["-1", "-1", "-1"]) + "\n")
        children = set()
        with lineage_path.open(encoding="utf-8-sig") as incoming, \
                (destination / lineage_path.name).open("w", encoding="utf-8") as outgoing:
            for line_number, line in enumerate(submission_lines(incoming), 1):
                fields = line.split()
                if not fields:
                    continue
                label = f"{lineage_path.name}:{line_number}"
                if len(fields) != 2:
                    raise SubmissionError(f"{label}: expected child_id parent_id")
                child, parent = map(integer, fields)
                if child not in identities or parent not in identities:
                    raise SubmissionError(f"{label}: ID absent from tracks")
                if child in children:
                    raise SubmissionError(f"{label}: repeated child")
                if first_frames[child] <= first_frames[parent]:
                    raise SubmissionError(f"{label}: child must start after parent starts")
                children.add(child)
                outgoing.write(f"{identities[child]} {identities[parent]}\n")
    return total_rows


def evaluate_metrics(submission):
    import numpy as np

    for name, value in (("float", float), ("int", int), ("bool", bool), ("object", object)):
        if name not in np.__dict__:
            setattr(np, name, value)
    sys.path.insert(0, str(ASSETS / "TrackEval"))
    import trackeval
    import mitosis

    class StableBoxes(trackeval.datasets.MotChallenge2DBox):
        def _calculate_similarities(self, gt_dets, tracker_dets):
            ground = np.asarray(gt_dets, dtype=np.longdouble)
            predicted = np.asarray(tracker_dets, dtype=np.longdouble)
            left = np.maximum(ground[:, None, :2], predicted[None, :, :2])
            right = np.minimum(ground[:, None, :2] + ground[:, None, 2:],
                               predicted[None, :, :2] + predicted[None, :, 2:])
            extent = np.maximum(0, right - left)
            overlap = extent[:, :, 0] * extent[:, :, 1]
            union = (ground[:, None, 2] * ground[:, None, 3]
                     + predicted[None, :, 2] * predicted[None, :, 3] - overlap)
            return np.asarray(np.divide(overlap, union, out=np.zeros_like(overlap),
                                        where=union > 0), dtype=float)

    config = trackeval.Evaluator.get_default_eval_config()
    config.update({"USE_PARALLEL": False, "PRINT_RESULTS": False, "PRINT_CONFIG": False,
                   "TIME_PROGRESS": False, "DISPLAY_LESS_PROGRESS": True,
                   "OUTPUT_SUMMARY": False, "OUTPUT_DETAILED": False, "PLOT_CURVES": False,
                   "OUTPUT_EMPTY_CLASSES": False, "LOG_ON_ERROR": None})
    dataset_config = StableBoxes.get_default_dataset_config()
    dataset_config.update({"GT_FOLDER": str(ASSETS / "gt"),
                           "TRACKERS_FOLDER": str(submission.parent),
                           "TRACKERS_TO_EVAL": [submission.name], "TRACKER_SUB_FOLDER": "",
                           "OUTPUT_FOLDER": None, "SKIP_SPLIT_FOL": True,
                           "SEQ_INFO": {sequence: None for sequence in SEQUENCES},
                           "GT_LOC_FORMAT": "{gt_folder}/{seq}/gt/gt.txt",
                           "DO_PREPROC": False, "CLASSES_TO_EVAL": ["pedestrian"],
                           "BENCHMARK": "MOT17", "PRINT_CONFIG": False})
    hota_metric = trackeval.metrics.HOTA({"PRINT_CONFIG": False})
    results, messages = trackeval.Evaluator(config).evaluate(
        [StableBoxes(dataset_config)], [hota_metric])
    tracker_results = results["StableBoxes"][submission.name]
    combined = tracker_results["COMBINED_SEQ"]["pedestrian"]["HOTA"]
    hota = 100 * float(combined["HOTA"].mean())
    detection_iou = 0.5
    precision_index = int(np.flatnonzero(np.isclose(hota_metric.array_labels, detection_iou))[0])
    detection_tp = int(combined["HOTA_TP"][precision_index])
    detection_fp = int(combined["HOTA_FP"][precision_index])
    detection_fn = int(combined["HOTA_FN"][precision_index])
    detection_precision = detection_tp / max(1, detection_tp + detection_fp)
    totals = [0, 0, 0, 0, 0]
    per_sequence = {}
    for sequence in SEQUENCES:
        reference = mitosis.load_tracks(ASSETS / "gt" / sequence / "gt/gt.txt")
        reference_events = mitosis.events(reference, mitosis.gt_parents(
            ASSETS / "gt" / sequence / "man_track.txt"))
        predicted = mitosis.load_tracks(submission / f"{sequence}.txt")
        predicted_events = mitosis.events(predicted, mitosis.read_lineage(
            submission / f"{sequence}_lineage.txt"))
        counts = mitosis.match_with_daughters(predicted_events, reference_events)
        totals = [previous + count for previous, count in zip(totals, counts)]
        per_sequence[sequence] = {
            "hota": 100 * float(tracker_results[sequence]["pedestrian"]["HOTA"]["HOTA"].mean()),
            "division_tp": counts[0], "division_fp": counts[1], "division_fn": counts[2],
            "division_matched_daughters": counts[3], "division_extra_daughters": counts[4]}
    true_positive, false_positive, false_negative, matched_daughters, extra_daughters = totals
    f1 = 2 * true_positive / max(1, 2 * true_positive + false_positive + false_negative)
    daughter_precision = matched_daughters / max(1, matched_daughters + extra_daughters)
    anchors = json.loads((ASSETS / "anchors.json").read_text())
    tracking_score = max(0.0, min(1.0, (hota - anchors["floor"]) /
                                (anchors["target"] - anchors["floor"])))
    tracking_score *= detection_precision
    division_score = max(0.0, min(1.0, (f1 - anchors["div_floor"]) /
                                (anchors["div_target"] - anchors["div_floor"])))
    division_score *= daughter_precision
    return {"tracking": tracking_score, "mitosis": division_score,
            "overall": (tracking_score + division_score) / 2,
            "format_valid": True, "hota": hota, "division_f1": f1,
            "detection_iou": detection_iou, "detection_tp": detection_tp,
            "detection_fp": detection_fp, "detection_fn": detection_fn,
            "detection_precision": detection_precision,
            "division_tp": true_positive, "division_fp": false_positive,
            "division_fn": false_negative, "division_matched_daughters": matched_daughters,
            "division_extra_daughters": extra_daughters,
            "division_daughter_precision": daughter_precision, "sequences": per_sequence}


def score_submission(source, scratch_parent=None):
    with tempfile.TemporaryDirectory(prefix="ctmc-normalized-", dir=scratch_parent) as temporary:
        normalized = Path(temporary) / "predictions"
        try:
            rows = normalize_submission(source, normalized)
        except SubmissionError as error:
            return {"tracking": 0.0, "mitosis": 0.0, "overall": 0.0,
                    "format_valid": False, "error": str(error)}
        result = evaluate_metrics(normalized)
        result["detection_rows"] = rows
        return result
