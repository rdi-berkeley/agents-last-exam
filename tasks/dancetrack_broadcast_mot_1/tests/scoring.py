import configparser
from decimal import Decimal, InvalidOperation
import math
from pathlib import Path
import re
import stat
import sys


SEQUENCES = (
    "dancetrack0004",
    "dancetrack0025",
    "dancetrack0041",
    "dancetrack0047",
    "dancetrack0073",
)
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


class SubmissionError(ValueError):
    pass


def sequence_lengths(assets):
    lengths = {}
    for sequence in SEQUENCES:
        path = assets / "gt" / sequence / "seqinfo.ini"
        metadata = configparser.ConfigParser()
        with path.open(encoding="utf-8") as source:
            metadata.read_file(source)
        lengths[sequence] = metadata.getint("Sequence", "seqLength")
        if lengths[sequence] <= 0:
            raise ValueError(f"Invalid private metadata: {sequence}")
        if not (path.parent / "gt" / "gt.txt").is_file():
            raise FileNotFoundError(f"Private ground truth missing: {sequence}")
    return lengths


def parse_record(line, frame_count, location):
    fields = [field.strip() for field in line.split(",")]
    if len(fields) != 10:
        raise SubmissionError(f"{location}: expected exactly 10 fields")
    if not all(NUMBER.fullmatch(field) for field in fields):
        raise SubmissionError(f"{location}: fields must be finite numbers")
    try:
        frame_value, identity = (Decimal(field) for field in fields[:2])
        values = [float(field) for field in fields[2:]]
    except (ValueError, InvalidOperation, OverflowError) as error:
        raise SubmissionError(f"{location}: invalid numeric field") from error
    if not all(math.isfinite(value) for value in values):
        raise SubmissionError(f"{location}: fields must be finite numbers")
    if frame_value != frame_value.to_integral_value() or not 1 <= frame_value <= frame_count:
        raise SubmissionError(f"{location}: frame must be an integer in 1..{frame_count}")
    if identity != identity.to_integral_value() or identity <= 0:
        raise SubmissionError(f"{location}: track ID must be a strictly positive integer")
    if values[2] <= 0 or values[3] <= 0:
        raise SubmissionError(f"{location}: width and height must be positive")
    if any(Decimal(field) != -1 for field in fields[7:]):
        raise SubmissionError(f"{location}: final three fields must be -1")
    return int(frame_value), identity, values


def submission_lines(path):
    try:
        with path.open(encoding="utf-8-sig") as source:
            yield from enumerate(source, 1)
    except UnicodeDecodeError as error:
        raise SubmissionError(f"{path.name}: invalid plain-text encoding") from error


def canonicalize_submission(submission, destination, lengths):
    expected = {f"{sequence}.txt" for sequence in SEQUENCES}
    try:
        submission_mode = submission.lstat().st_mode
    except FileNotFoundError as error:
        raise SubmissionError("Submission directory is missing") from error
    if not stat.S_ISDIR(submission_mode):
        raise SubmissionError("Submission must be a regular directory")
    if {entry.name for entry in submission.iterdir()} != expected:
        raise SubmissionError("Submission must contain exactly the five named tracking files")
    for filename in expected:
        if not stat.S_ISREG((submission / filename).lstat().st_mode):
            raise SubmissionError(f"{filename}: expected a regular plain-text file")
    destination.mkdir(parents=True, exist_ok=False)
    counts = {}
    for sequence in SEQUENCES:
        seen = set()
        tracks = {}
        target = destination / f"{sequence}.txt"
        with target.open("w", encoding="ascii") as normalized:
            for line_number, line in submission_lines(submission / f"{sequence}.txt"):
                if not line.strip():
                    continue
                location = f"{sequence}.txt line {line_number}"
                frame, identity, values = parse_record(line, lengths[sequence], location)
                key = (frame, identity)
                if key in seen:
                    raise SubmissionError(f"{location}: duplicate track ID in one frame")
                seen.add(key)
                tracks.setdefault(identity, []).append((frame, values))
            if not tracks:
                raise SubmissionError(f"{sequence}.txt: empty tracking file")
            counts[sequence] = len(seen)
            # TrackEval resolves tied assignments in input order. Give each whole
            # trajectory a stable position independent of its ID and row order.
            for track in tracks.values():
                track.sort()
            ordered = sorted(tracks.values(), key=lambda track: [(f, v[:4]) for f, v in track])
            for dense_id, track in enumerate(ordered, 1):
                for frame, values in track:
                    measurements = ",".join(repr(value) for value in values)
                    normalized.write(f"{frame},{dense_id},{measurements}\n")
    return counts


def load_trackeval(assets):
    import numpy as np

    for name, replacement in (("float", float), ("int", int), ("bool", bool), ("object", object)):
        if name not in np.__dict__:
            setattr(np, name, replacement)
    package_root = str((assets / "TrackEval").resolve())
    if package_root not in sys.path:
        sys.path.insert(0, package_root)
    import trackeval

    trackeval._timing.DO_TIMING = False
    return trackeval


def identity_counts(data):
    """Exact ID counts via maximum overlap assignment on the rectangular matrix."""
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    matches = np.zeros((data["num_gt_ids"], data["num_tracker_ids"]), dtype=np.int64)
    for ground_ids, predicted_ids, similarity in zip(
        data["gt_ids"], data["tracker_ids"], data["similarity_scores"]
    ):
        ground_positions, predicted_positions = np.nonzero(similarity >= 0.5)
        matches[ground_ids[ground_positions], predicted_ids[predicted_positions]] += 1
    rows, columns = linear_sum_assignment(matches, maximize=True)
    true_positive = int(matches[rows, columns].sum())
    return {
        "IDTP": true_positive,
        "IDFN": data["num_gt_dets"] - true_positive,
        "IDFP": data["num_tracker_dets"] - true_positive,
    }


def compute_metrics(canonical, assets, lengths):
    trackeval = load_trackeval(assets)
    configuration = trackeval.datasets.MotChallenge2DBox.get_default_dataset_config()
    configuration.update({
        "GT_FOLDER": str((assets / "gt").resolve()),
        "TRACKERS_FOLDER": str(canonical.parent.resolve()),
        "TRACKERS_TO_EVAL": [canonical.name],
        "TRACKER_SUB_FOLDER": "",
        "OUTPUT_FOLDER": None,
        "SKIP_SPLIT_FOL": True,
        "SEQ_INFO": lengths,
        "GT_LOC_FORMAT": "{gt_folder}/{seq}/gt/gt.txt",
        "DO_PREPROC": True,
        "CLASSES_TO_EVAL": ["pedestrian"],
        "BENCHMARK": "MOT17",
        "PRINT_CONFIG": False,
    })
    dataset = trackeval.datasets.MotChallenge2DBox(configuration)
    metric = trackeval.metrics.HOTA()
    sequence_results = {}
    details = {}
    identity = {"IDTP": 0, "IDFN": 0, "IDFP": 0}
    for sequence in SEQUENCES:
        raw = dataset.get_raw_seq_data(canonical.name, sequence)
        data = dataset.get_preprocessed_seq_data(raw, "pedestrian")
        result = metric.eval_sequence(data)
        sequence_results[sequence] = result
        details[sequence] = {
            name: float(result[name].mean()) * 100.0
            for name in ("HOTA", "DetA", "AssA")
        }
        counts = identity_counts(data)
        for name in identity:
            identity[name] += counts[name]
    combined = metric.combine_sequences(sequence_results)
    metrics = {
        name: float(combined[name].mean()) * 100.0
        for name in ("HOTA", "DetA", "AssA")
    }
    metrics["IDF1"] = 100.0 * identity["IDTP"] / max(
        1.0, identity["IDTP"] + 0.5 * identity["IDFN"] + 0.5 * identity["IDFP"]
    )
    if not all(math.isfinite(value) and 0 <= value <= 100.00000001 for value in metrics.values()):
        raise ArithmeticError("TrackEval returned invalid metrics")
    return metrics, details


def evaluate_submission(submission, assets, work_directory):
    lengths = sequence_lengths(assets)
    canonical = work_directory / "candidate"
    try:
        counts = canonicalize_submission(submission, canonical, lengths)
    except SubmissionError as error:
        return {"score": 0.0, "format_valid": False, "diagnostic": str(error)}
    metrics, details = compute_metrics(canonical, assets, lengths)
    score = max(0.0, min(1.0, metrics["HOTA"] / 100.0))
    return {
        "score": score,
        "format_valid": True,
        "diagnostic": "Valid MOT files; quality measured by official combined-sequence HOTA",
        "metrics": metrics,
        "sequences": details,
        "rows": counts,
    }
