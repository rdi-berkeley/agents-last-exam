import csv
import json
import math
import stat
import time
from collections import Counter, defaultdict
from pathlib import Path


MAX_FILE_BYTES = 16 * 1024 * 1024
WEIGHTS = {
    "classification_macro_f1": 55,
    "field_balanced_recall": 10,
    "composition_accuracy": 15,
    "neighborhood_accuracy": 10,
    "labels_valid": 4,
    "composition_consistent": 2,
    "neighborhood_consistent": 2,
    "atlas_consistent": 2,
}
DATA_ERRORS = (UnicodeError, ValueError, KeyError, TypeError, OverflowError, csv.Error, RecursionError)


class CandidateArtifactError(ValueError):
    pass


def read_text(path):
    try:
        metadata = path.lstat()
    except (FileNotFoundError, NotADirectoryError) as error:
        raise CandidateArtifactError("required artifact path is missing or has a non-directory component") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise CandidateArtifactError("required artifact must be a regular file")
    if metadata.st_size > MAX_FILE_BYTES:
        raise CandidateArtifactError("required artifact exceeds the public 16 MiB limit")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise CandidateArtifactError("required artifact exceeds the public 16 MiB limit")
    return data.decode("utf-8-sig")


def iter_csv(path, required):
    import io

    csv.field_size_limit(MAX_FILE_BYTES)
    reader = csv.DictReader(io.StringIO(read_text(path), newline=""), strict=True)
    headers = reader.fieldnames or []
    if any(headers.count(column) != 1 for column in required):
        raise ValueError("missing or duplicated required CSV column")
    for row in reader:
        if None in row or any(row[column] is None for column in required):
            raise ValueError("CSV row does not match its header")
        yield row


def read_csv(path, required, max_rows=None):
    rows = []
    for row in iter_csv(path, required):
        if max_rows is not None and len(rows) >= max_rows:
            raise ValueError("too many rows for the required table")
        rows.append(row)
    return rows


def finite(value):
    if isinstance(value, bool):
        raise ValueError("boolean is not a numeric coordinate or count")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("number must be finite")
    return number


def close(actual, expected, tolerance):
    return abs(finite(actual) - expected) <= tolerance + 1e-12


def unique_index(rows, keys):
    result = {}
    for row in rows:
        key = tuple(row[column] for column in keys)
        if key in result:
            raise ValueError("duplicate table key")
        result[key] = row
    return result


def build_neighbors(objects, neighbor_count=3):
    fields = defaultdict(list)
    for record in objects:
        fields[record["image_id"]].append(record)
    result = {}
    for records in fields.values():
        for center in records:
            candidates = []
            for other in records:
                if other["object_id"] == center["object_id"]:
                    continue
                distance = (float(center["x_px"]) - float(other["x_px"])) ** 2
                distance += (float(center["y_px"]) - float(other["y_px"])) ** 2
                candidates.append((distance, other["object_id"]))
            result[center["object_id"]] = [identifier for _, identifier in sorted(candidates)[:neighbor_count]]
    return result


def load_context(assets):
    public = assets / "public"
    reference = assets / "reference"
    spec = json.loads((public / "specification.json").read_text())
    classes = tuple(entry["code"] for entry in spec["classes"])
    objects = read_csv(public / "objects.csv", ("object_id", "image_id", "x_px", "y_px"))
    object_index = unique_index(objects, ("object_id",))
    truth_rows = read_csv(reference / "labels.csv", ("object_id", "class_code"))
    truth_index = unique_index(truth_rows, ("object_id",))
    assert set(truth_index) == set(object_index), "protected label/reference population mismatch"
    truth = {key[0]: row["class_code"] for key, row in truth_index.items()}
    assert set(truth.values()) <= set(classes), "protected label outside public class set"
    fields = defaultdict(list)
    for record in objects:
        fields[record["image_id"]].append(record["object_id"])
    reference_composition = unique_index(
        read_csv(reference / "composition.csv", ("image_id", "class_code", "count", "fraction")),
        ("image_id", "class_code"),
    )
    reference_neighborhood = unique_index(
        read_csv(reference / "neighborhood.csv", ("center_class", "neighbor_class", "edge_count", "fraction")),
        ("center_class", "neighbor_class"),
    )
    assert set(reference_composition) == {(image, category) for image in fields for category in classes}
    assert set(reference_neighborhood) == {(center, neighbor) for center in classes for neighbor in classes}
    return {
        "classes": classes,
        "objects": objects,
        "ids": {record["object_id"] for record in objects},
        "fields": dict(fields),
        "truth": truth,
        "neighbors": build_neighbors(objects, spec["knn_k"]),
        "reference_composition": reference_composition,
        "reference_neighborhood": reference_neighborhood,
    }


def parse_predictions(path, context):
    occurrences = Counter()
    predictions = {}
    row_count = 0
    unknown_rows = 0
    try:
        for row in iter_csv(path, ("object_id", "class_code")):
            row_count += 1
            identifier = row["object_id"]
            if identifier not in context["ids"]:
                unknown_rows += 1
                continue
            occurrences[identifier] += 1
            if occurrences[identifier] > 1:
                predictions.pop(identifier, None)
            elif row["class_code"] in context["classes"]:
                predictions[identifier] = row["class_code"]
    except DATA_ERRORS as error:
        return {}, False, {"error": type(error).__name__, "unclassified": len(context["ids"])}
    valid = row_count == len(context["ids"]) and set(predictions) == context["ids"]
    return predictions, valid, {
        "rows": row_count,
        "classified": len(predictions),
        "unclassified": len(context["ids"] - predictions.keys()),
        "unknown_rows": unknown_rows,
        "duplicate_ids": sum(count > 1 for count in occurrences.values()),
    }


def summarize(predictions, context):
    composition = {}
    for image, identifiers in context["fields"].items():
        counts = Counter(predictions.get(identifier) for identifier in identifiers)
        for category in context["classes"]:
            composition[image, category] = {
                "count": counts[category],
                "fraction": counts[category] / len(identifiers),
            }
    edges = Counter()
    denominators = Counter()
    for identifier, neighbors in context["neighbors"].items():
        center = predictions.get(identifier)
        if center not in context["classes"]:
            continue
        denominators[center] += len(neighbors)
        for neighbor_id in neighbors:
            neighbor = predictions.get(neighbor_id)
            if neighbor in context["classes"]:
                edges[center, neighbor] += 1
    neighborhood = {
        (center, neighbor): {
            "edge_count": edges[center, neighbor],
            "fraction": edges[center, neighbor] / denominators[center] if denominators[center] else 0.0,
        }
        for center in context["classes"]
        for neighbor in context["classes"]
    }
    return composition, neighborhood


def distribution_score(actual, expected, scale):
    mass = sum(actual)
    variation = 0.5 * sum(abs(predicted - reference) for predicted, reference in zip(actual, expected))
    score = max(0.0, 1.0 - max(0.0, variation - 0.005) / scale) if abs(mass - 1.0) <= 1e-4 else 0.0
    return {"score": score, "tv": variation, "mass": mass}


def check_table(path, expected, keys, values):
    rows = read_csv(path, tuple(keys) + tuple(values), max_rows=len(expected))
    index = unique_index(rows, keys)
    if set(index) != set(expected):
        return False
    return all(
        close(index[key][column], expected[key][column], tolerance)
        for key in expected
        for column, tolerance in values.items()
    )


def check_atlas(path, predictions, context):
    atlas = json.loads(read_text(path))
    if not isinstance(atlas, dict) or not isinstance(atlas.get("nodes"), list):
        return False
    index = unique_index(atlas["nodes"], ("object_id",))
    if set(index) != {(identifier,) for identifier in context["ids"]}:
        return False
    for record in context["objects"]:
        identifier = record["object_id"]
        node = index[identifier,]
        if identifier not in predictions or node["class_code"] != predictions[identifier]:
            return False
        if node["image_id"] != record["image_id"]:
            return False
        if not close(node["x_px"], float(record["x_px"]), 0.01) or not close(node["y_px"], float(record["y_px"]), 0.01):
            return False
        neighbors = node["neighbors"]
        expected = context["neighbors"][identifier]
        if not isinstance(neighbors, list) or len(neighbors) != len(expected) or set(neighbors) != set(expected):
            return False
    return True


def evaluate(output, context):
    started = time.monotonic()
    predictions, labels_valid, label_details = parse_predictions(output / "labels.csv", context)
    classes = context["classes"]
    truth = context["truth"]
    scores = {}
    details = {}
    diagnostics = {}
    class_metrics = {}
    for category in classes:
        true_positive = sum(truth[identifier] == category and predictions.get(identifier) == category for identifier in truth)
        false_positive = sum(truth[identifier] != category and predictions.get(identifier) == category for identifier in truth)
        false_negative = sum(truth[identifier] == category and predictions.get(identifier) != category for identifier in truth)
        denominator = 2 * true_positive + false_positive + false_negative
        class_metrics[category] = {
            "tp": true_positive, "fp": false_positive, "fn": false_negative,
            "f1": 2 * true_positive / denominator if denominator else 0.0,
        }
    scores["classification_macro_f1"] = sum(row["f1"] for row in class_metrics.values()) / len(classes)
    details["classification_macro_f1"] = class_metrics
    field_recall = {}
    for image, identifiers in context["fields"].items():
        present = {truth[identifier] for identifier in identifiers}
        recalls = [
            sum(truth[identifier] == category and predictions.get(identifier) == category for identifier in identifiers)
            / sum(truth[identifier] == category for identifier in identifiers)
            for category in present
        ]
        field_recall[image] = sum(recalls) / len(recalls)
    scores["field_balanced_recall"] = sum(field_recall.values()) / len(field_recall)
    details["field_balanced_recall"] = field_recall
    composition, neighborhood = summarize(predictions, context)
    for name, actual, reference, outer_keys, scale in (
        ("composition_accuracy", composition, context["reference_composition"], context["fields"], 0.35),
        ("neighborhood_accuracy", neighborhood, context["reference_neighborhood"], classes, 0.40),
    ):
        rows = {
            key: distribution_score(
                [actual[key, category]["fraction"] for category in classes],
                [finite(reference[key, category]["fraction"]) for category in classes],
                scale,
            )
            for key in outer_keys
        }
        scores[name] = sum(row["score"] for row in rows.values()) / len(rows)
        details[name] = rows
    scores["labels_valid"] = float(labels_valid)
    details["labels_valid"] = label_details
    checks = {
        "composition_consistent": lambda: check_table(
            output / "composition.csv", composition, ("image_id", "class_code"), {"count": 1e-6, "fraction": 1e-5}
        ),
        "neighborhood_consistent": lambda: check_table(
            output / "neighborhood.csv", neighborhood, ("center_class", "neighbor_class"), {"edge_count": 1e-6, "fraction": 1e-5}
        ),
        "atlas_consistent": lambda: check_atlas(output / "atlas.json", predictions, context),
    }
    for name, check in checks.items():
        try:
            scores[name] = float(check())
            details[name] = {"matches_submitted_predictions": bool(scores[name])}
        except DATA_ERRORS as error:
            scores[name] = 0.0
            details[name] = {"error": type(error).__name__}
    for name in WEIGHTS:
        diagnostics[name] = "Computed from submitted target labels and frozen public geometry."
        if name.endswith("consistent"):
            diagnostics[name] = "Self-consistency only; no protected class reference used for this item."
        elif name == "labels_valid":
            diagnostics[name] = "Every public target object exactly once with one legal class."
    overall = sum(scores[name] * weight for name, weight in WEIGHTS.items()) / sum(WEIGHTS.values())
    return {
        "scores": scores,
        "overall": overall,
        "details": details,
        "diagnostics": diagnostics,
        "elapsed_seconds": time.monotonic() - started,
    }
