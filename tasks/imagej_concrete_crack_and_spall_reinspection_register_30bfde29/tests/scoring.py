import base64
import hashlib
import json
import math
from pathlib import Path
import subprocess

import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Point, Polygon
from shapely.ops import nearest_points, unary_union
from shapely.validation import make_valid


PRECISION_EPSILON = 0.001


def evidence_name(name):
    if len(name) <= 180:
        return name
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return f"{name[:96]}… [name SHA-256: {digest}]"


def load_reference(path):
    truth = json.loads(Path(path).read_text(encoding="utf-8"))
    if len(truth) != 7 or sum(link["required"] for plate in truth for link in plate["links"]) != 23:
        raise ValueError("Protected reference inventory mismatch")
    frames = []
    for plate in truth:
        objects = {
            int(identifier): unary_union([make_valid(Polygon(ring)) for ring in obj["rings"]])
            for identifier, obj in plate["objects"].items()
        }
        pairs = []
        for link in plate["links"]:
            crack = objects[int(link["crack_id"])]
            spall = objects[int(link["spall_id"])]
            if link["gap"] > 0:
                # The control's center_xy lies on the crack, not halfway across the gap.
                a, b = nearest_points(crack, spall)
                meeting = Point((a.x + b.x) / 2, (a.y + b.y) / 2)
            else:
                meeting = crack.intersection(spall.buffer(8))
            if meeting.is_empty:
                raise ValueError("Protected reference has an empty meeting region")
            pairs.append((link, crack, spall, meeting))
        frames.append({**plate, "pairs": pairs})
    return frames


def eligible(points, pair, width, height):
    points = np.asarray(points, dtype=float)
    if points.shape != (3, 2) or not np.isfinite(points).all():
        return False
    if np.any(points < 0) or np.any(points >= (width, height)):
        return False
    crack_point, join_point, spall_point = points
    if max(np.linalg.norm(crack_point - join_point), np.linalg.norm(spall_point - join_point)) > 120 + PRECISION_EPSILON:
        return False
    _, crack, spall, meeting = pair
    return (
        crack.distance(Point(crack_point)) <= 12 + PRECISION_EPSILON
        and spall.distance(Point(spall_point)) <= 12 + PRECISION_EPSILON
        and meeting.distance(Point(join_point)) <= 35 + PRECISION_EPSILON
    )


def parse_native(text, frames):
    expected = {frame["plate"]: (frame["width"], frame["height"]) for frame in frames}
    predictions = {plate: [] for plate in expected}
    readable = set()
    issues = {}
    for line in text.splitlines():
        fields = line.split("\t")
        kind, plate = fields[:2]
        if plate not in expected:
            raise ValueError(f"Unexpected native reader output: {line}")
        if kind == "Photo":
            if tuple(map(int, fields[2:])) != expected[plate]:
                raise ValueError(f"Evaluator photograph dimension mismatch: {plate}")
            readable.add(plate)
        elif kind in {"Link", "Invalid"}:
            name = base64.b64decode(fields[2], validate=True).decode("utf-8")
            points = np.asarray(list(map(float, fields[3:])), dtype=float).reshape(3, 2) if kind == "Link" else np.empty((0, 2))
            predictions[plate].append((name, points))
        elif kind in {"Issue", "Missing"}:
            issues.setdefault(plate, []).append(" ".join(fields[2:]) or "missing")
        else:
            raise ValueError(f"Unexpected native reader output: {line}")
    readable.difference_update(issues)
    return predictions, readable, issues


def inspect_native(output, photos, jar, reader, frames):
    result = subprocess.run(
        ["java", "-Xmx1024m", "-Djava.awt.headless=true", "-cp", str(jar), str(reader), str(output), str(photos)],
        capture_output=True, text=True, check=True, timeout=120,
    )
    return parse_native(result.stdout, frames), result.stdout


def score_pairs(frames, predictions, readable, issues=None):
    totals = {"tp": 0, "fp": 0, "fn": 0, "neutral": 0}
    details = []
    for frame in frames:
        plate = frame["plate"]
        proposals = predictions[plate]
        pairs = frame["pairs"]
        weights = np.zeros((len(proposals), len(pairs)), dtype=float)
        for proposal_index, (_, points) in enumerate(proposals):
            for reference_index, pair in enumerate(pairs):
                if eligible(points, pair, frame["width"], frame["height"]):
                    weights[proposal_index, reference_index] = 1000 if pair[0]["required"] else 1
        rows, columns = linear_sum_assignment(weights, maximize=True)
        matches = [(row, column) for row, column in zip(rows, columns) if weights[row, column] > 0]
        true_positive = sum(bool(pairs[column][0]["required"]) for _, column in matches)
        counts = {
            "tp": true_positive,
            "fp": len(proposals) - len(matches),
            "fn": sum(bool(pair[0]["required"]) for pair in pairs) - true_positive,
            "neutral": len(matches) - true_positive,
        }
        for key in totals:
            totals[key] += counts[key]
        details.append({
            "plate": plate, "readable": plate in readable, **counts,
            "issues": (issues or {}).get(plate, []),
            "matches": [
                {"roi": evidence_name(proposals[row][0]), "crack_id": pairs[column][0]["crack_id"],
                 "spall_id": pairs[column][0]["spall_id"], "required": pairs[column][0]["required"]}
                for row, column in matches
            ],
        })
    denominator = 2 * totals["tp"] + totals["fp"] + totals["fn"]
    fraction = 2 * totals["tp"] / denominator if denominator else 0.0
    assert math.isfinite(fraction)
    return {"pair_f1": fraction, "native_archives": len(readable) / len(frames), **totals, "plates": details}


def notes_excerpt(path, budget=24000):
    path = Path(path)
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None, {"status": "missing"}
    if not path.is_file():
        return None, {"status": "not a regular file"}
    with path.open("rb") as handle:
        if size <= budget:
            content = handle.read()
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                return None, {"status": "not UTF-8 text"}
            return text, {"status": "complete", "bytes": size}
        fragments = []
        fragment_size = budget // 8
        for index in range(8):
            offset = (size - fragment_size) * index // 7
            handle.seek(offset)
            fragment = handle.read(fragment_size).decode("utf-8", errors="replace")
            fragments.append(f"[byte offset {offset}]\n{fragment}")
        return "\n\n".join(fragments), {
            "status": "eight evenly spaced excerpts", "bytes": size, "sampled_bytes": budget,
            "omitted_bytes": size - budget,
        }
