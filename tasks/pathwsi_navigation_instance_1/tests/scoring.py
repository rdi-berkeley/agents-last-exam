import json
import math
import stat
from pathlib import Path


GRID_WIDTH = 377
GRID_HEIGHT = 770
GRID_COUNT = GRID_WIDTH * GRID_HEIGHT
SLIDE_ID = "patient_004_node_4"
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
WEIGHTS = {"tile_f1": 0.60, "detection": 0.20, "area_fraction": 0.20}
REQUIRED_FIELDS = {
    "slide_id", "tumor_present", "tumor_tiles", "tumor_tile_count",
    "total_tissue_tiles", "tumor_area_fraction",
}


class InvalidSubmission(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"Non-JSON numeric constant: {value}")


def decode_json(raw, maximum_bytes=MAX_OUTPUT_BYTES):
    if len(raw) > maximum_bytes:
        raise ValueError("JSON exceeds the 64 MiB delivery limit")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object, parse_constant=reject_constant)


def read_json(path, maximum_bytes=MAX_OUTPUT_BYTES):
    with Path(path).open("rb") as handle:
        raw = handle.read(maximum_bytes + 1)
    return decode_json(raw, maximum_bytes)


def read_candidate(path):
    path = Path(path)
    if not stat.S_ISDIR(path.parent.stat().st_mode):
        raise NotADirectoryError(f"Artifact directory is not accessible as a directory: {path.parent}")
    try:
        candidate_stat = path.lstat()
    except FileNotFoundError as error:
        raise InvalidSubmission(f"Required prediction file is absent: {path}") from error
    if not stat.S_ISREG(candidate_stat.st_mode):
        raise InvalidSubmission(f"Required prediction is not a regular file: {path}")
    with path.open("rb") as handle:
        raw = handle.read(MAX_OUTPUT_BYTES + 1)
    try:
        return decode_json(raw)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise InvalidSubmission(f"Invalid prediction JSON: {type(error).__name__}: {error}") from error


def tile_set(tiles):
    if not isinstance(tiles, list) or len(tiles) > GRID_COUNT:
        raise ValueError("Tiles must be a list no longer than the analysis grid")
    result = set()
    for tile in tiles:
        if not isinstance(tile, dict) or "x" not in tile or "y" not in tile:
            raise ValueError("Every tile must contain x and y")
        column, row = tile["x"], tile["y"]
        if type(column) is not int or type(row) is not int:
            raise ValueError("Tile coordinates must be integers, not booleans or floats")
        if not (0 <= column < GRID_WIDTH and 0 <= row < GRID_HEIGHT):
            raise ValueError("Tile coordinate outside the analysis grid")
        coordinates = (column, row)
        if coordinates in result:
            raise ValueError("Duplicate tumor/tissue tile")
        result.add(coordinates)
    return result


def validate_prediction(prediction):
    if not isinstance(prediction, dict) or not REQUIRED_FIELDS <= prediction.keys():
        raise ValueError("Expected an object containing all six required fields")
    if prediction["slide_id"] != SLIDE_ID:
        raise ValueError("slide_id does not match the supplied metadata")
    tiles = tile_set(prediction["tumor_tiles"])
    if type(prediction["tumor_present"]) is not bool or prediction["tumor_present"] != bool(tiles):
        raise ValueError("tumor_present must be a Boolean consistent with the tile list")
    count = prediction["tumor_tile_count"]
    tissue_count = prediction["total_tissue_tiles"]
    if type(count) is not int or count != len(tiles):
        raise ValueError("tumor_tile_count must equal the unique tile count")
    if type(tissue_count) is not int or not (max(1, count) <= tissue_count <= GRID_COUNT):
        raise ValueError("total_tissue_tiles must be a positive in-grid count covering tumor tiles")
    fraction = prediction["tumor_area_fraction"]
    if type(fraction) not in (int, float) or not (0 <= fraction <= 1) or not math.isfinite(fraction):
        raise ValueError("tumor_area_fraction must be a finite fraction between zero and one")
    if not math.isclose(fraction, count / tissue_count, rel_tol=0.0, abs_tol=0.000000500001):
        raise ValueError("tumor_area_fraction is inconsistent with the reported counts")
    return tiles


def load_reference(path):
    reference = read_json(path)
    tumor = validate_prediction(reference)
    tissue = tile_set(reference["tissue_tiles"])
    if len(tissue) != reference["total_tissue_tiles"] or not tumor <= tissue:
        raise ValueError("Protected reference tissue/count inconsistency")
    return reference, tumor, tissue


def load_calibration(path, reference_tumor):
    calibration = read_json(path)
    if calibration["schema_version"] != 1 or calibration["slide_id"] != SLIDE_ID:
        raise ValueError("Wrong tissue-calibration identity")
    if calibration["grid_width"] != GRID_WIDTH or calibration["grid_height"] != GRID_HEIGHT:
        raise ValueError("Wrong tissue-calibration grid")
    tissue = tile_set(calibration["canonical_tissue_tiles"])
    count = calibration["canonical_tissue_count"]
    if type(count) is not int or count != len(tissue) or not reference_tumor <= tissue:
        raise ValueError("Invalid canonical tissue mask or count")
    lower, upper = calibration["full_credit_tissue_interval"]
    if type(lower) is not int or type(upper) is not int or not 0 < lower <= count <= upper <= GRID_COUNT:
        raise ValueError("Invalid tissue-estimator uncertainty interval")
    return calibration


def interval_reward(value, lower, upper):
    if any(type(number) not in (int, float) or not math.isfinite(number) for number in (value, lower, upper)):
        raise ValueError("Numeric reward inputs must be finite numbers")
    if not 0 < lower <= upper:
        raise ValueError("Numeric reward bounds must be positive and ordered")
    if lower <= value <= upper:
        return 1.0
    if value < lower:
        return max(0.0, value / lower)
    return max(0.0, 2.0 - value / upper)


def empty_result(reason):
    return {"scores": {name: 0.0 for name in WEIGHTS}, "details": {"valid": False, "reason": reason}}


def score_prediction(prediction, reference, reference_tumor, calibration):
    try:
        predicted = validate_prediction(prediction)
    except (ValueError, TypeError, OverflowError) as error:
        return empty_result(str(error))
    true_positives = len(predicted & reference_tumor)
    false_positives = len(predicted - reference_tumor)
    false_negatives = len(reference_tumor - predicted)
    denominator = 2 * true_positives + false_positives + false_negatives
    f1 = 2 * true_positives / denominator if denominator else 1.0
    tile_score = max(0.0, min(1.0, (f1 - 0.40) / 0.40))
    present_matches = prediction["tumor_present"] == reference["tumor_present"]
    supported_detection = not reference["tumor_present"] or true_positives > 0
    detection_score = float(present_matches and supported_detection)
    tissue_lower, tissue_upper = calibration["full_credit_tissue_interval"]
    fraction_lower = len(reference_tumor) / tissue_upper - 0.000000500001
    fraction_upper = len(reference_tumor) / tissue_lower + 0.000000500001
    tissue_reward = interval_reward(prediction["total_tissue_tiles"], tissue_lower, tissue_upper)
    fraction_reward = interval_reward(prediction["tumor_area_fraction"], fraction_lower, fraction_upper)
    area_score = min(tissue_reward, fraction_reward)
    scores = {"tile_f1": tile_score, "detection": detection_score, "area_fraction": area_score}
    return {
        "scores": scores,
        "details": {
            "valid": True,
            "true_positives": true_positives,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "precision": true_positives / len(predicted) if predicted else float(not reference_tumor),
            "recall": true_positives / len(reference_tumor) if reference_tumor else 1.0,
            "raw_f1": f1,
            "predicted_tumor_tiles": len(predicted),
            "reference_tumor_tiles": len(reference_tumor),
            "predicted_tissue_tiles": prediction["total_tissue_tiles"],
            "canonical_tissue_tiles": calibration["canonical_tissue_count"],
            "predicted_fraction": prediction["tumor_area_fraction"],
            "canonical_fraction": len(reference_tumor) / calibration["canonical_tissue_count"],
            "full_credit_tissue_interval": [tissue_lower, tissue_upper],
            "full_credit_fraction_interval": [fraction_lower, fraction_upper],
            "tissue_accuracy_reward": tissue_reward,
            "fraction_accuracy_reward": fraction_reward,
            "numeric_accuracy_accepted": tissue_reward == 1.0 and fraction_reward == 1.0,
            "legacy_tissue_count_not_scored": reference["total_tissue_tiles"],
            "legacy_fraction_not_scored": reference["tumor_area_fraction"],
            "supported_detection": supported_detection,
        },
    }


def evaluate_file(prediction_path, reference_path, calibration_path):
    reference, reference_tumor, _reference_tissue = load_reference(reference_path)
    calibration = load_calibration(calibration_path, reference_tumor)
    try:
        prediction = read_candidate(prediction_path)
    except InvalidSubmission as error:
        return empty_result(str(error))
    return score_prediction(prediction, reference, reference_tumor, calibration)
