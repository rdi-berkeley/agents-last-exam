import csv
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_UP, localcontext
import math
from pathlib import Path
import sys

import numpy as np

from files import regular_file
from source_scorer import PASS_FRACTION, WITHIN_M, score_participant, umeyama


PARTICIPANTS = tuple(f"S{index}" for index in range(1, 9))
FIELDS = ("participant", "electrode", "x", "y", "z")
csv.field_size_limit(sys.maxsize)


def read_positions(path):
    positions = {participant: {} for participant in PARTICIPANTS}
    errors = {}
    global_error = None
    try:
        if not regular_file(path):
            raise ValueError("CSV is missing or is not a regular file")
        with Path(path).open("rb") as stream:
            prefix = stream.read(4)
        encoding = "utf-8-sig"
        if prefix.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            encoding = "utf-32"
        elif prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
            encoding = "utf-16"
        with Path(path).open(encoding=encoding, errors="replace", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise ValueError("CSV header is missing")
            reader.fieldnames = [field.strip() for field in reader.fieldnames]
            if not set(FIELDS).issubset(reader.fieldnames):
                raise ValueError("Required CSV columns are missing")
            if any(reader.fieldnames.count(field) != 1 for field in FIELDS):
                raise ValueError("Required CSV column names are duplicated")
            for row_number, row in enumerate(reader, 1):
                if row_number > 4096:
                    raise ValueError("CSV contains excessive rows beyond the 2048 requested keys")
                participant = (row.get("participant") or "").strip()
                if participant not in positions:
                    raise ValueError(f"Unknown participant at data row {row_number}")
                try:
                    label = Decimal(row["electrode"])
                    if not label.is_finite() or not 1 <= label <= 256 or label != label.to_integral_value():
                        raise ValueError("Electrode must denote an integer from 1 to 256")
                    electrode = int(label)
                    coordinates = tuple(Decimal(row[axis]) for axis in ("x", "y", "z"))
                    if not 1 <= electrode <= 256:
                        raise ValueError("Electrode outside 1 to 256")
                    if electrode in positions[participant]:
                        raise ValueError("Duplicate electrode")
                    if not all(value.is_finite() and math.isfinite(value) for value in coordinates):
                        raise ValueError("Nonfinite position")
                    positions[participant][electrode] = coordinates
                except (ValueError, TypeError, KeyError, InvalidOperation) as exc:
                    errors[participant] = str(exc)[:512]
    except (FileNotFoundError, NotADirectoryError, ValueError, UnicodeError, csv.Error) as exc:
        global_error = str(exc)[:512]
    arrays = {}
    for participant in PARTICIPANTS:
        if global_error:
            errors[participant] = global_error
        elif len(positions[participant]) != 256:
            errors.setdefault(participant, f"Expected 256 distinct rows; found {len(positions[participant])}")
        if participant not in errors:
            arrays[participant] = np.asarray([positions[participant][index] for index in range(1, 257)])
            arrays[participant].setflags(write=False)
    return arrays, errors


def evaluate_positions(path, truth):
    return evaluate_arrays(*read_positions(path), truth)


def numerical_quality(aligned_errors):
    aligned_errors = np.asarray(aligned_errors, dtype=float)
    if not aligned_errors.size or not np.all(np.isfinite(aligned_errors)) or np.any(aligned_errors < 0):
        raise ValueError("Aligned errors must be nonempty, finite and nonnegative")
    required = int((Decimal(str(PASS_FRACTION)) * aligned_errors.size).to_integral_value(rounding=ROUND_CEILING))
    radius = float(np.partition(aligned_errors.ravel(), required - 1)[required - 1])
    return float(1.0 - (np.clip(radius, WITHIN_M, 2 * WITHIN_M) - WITHIN_M) / WITHIN_M)


def scan_frame(points, path):
    """Compare raw metre coordinates with a trusted dossier XYZ/RGB mesh."""
    with path.open("rb") as stream:
        header = []
        for line in stream:
            if line.strip() == b"end_header":
                break
            header.append(line.strip())
        else:
            raise ValueError(f"Incomplete scan header: {path}")
        if (header[:2] != [b"ply", b"format binary_little_endian 1.0"]
                or not header[2].startswith(b"element vertex ")
                or header[3:9] != [b"property float x", b"property float y", b"property float z",
                                   b"property uchar red", b"property uchar green", b"property uchar blue"]):
            raise ValueError(f"Unexpected scan format: {path}")
        count = int(header[2].split()[-1])
        vertices = np.fromfile(stream, dtype=[("xyz", "<f4", 3), ("rgb", "u1", 3)], count=count)["xyz"]
    if count <= 0 or len(vertices) != count or not np.isfinite(vertices).all():
        raise ValueError(f"Invalid scan vertices: {path}")

    # The expert clouds cover 92.6–100% within 20 mm, including the sparse
    # S6 scan. Search only the x slab of possible neighbours, using NumPy.
    vertices = vertices[np.argsort(vertices[:, 0])].astype(float)
    center = vertices.mean(axis=0)
    radius = float(np.median(np.linalg.norm(vertices - center, axis=1)))
    supported = 0
    for point in points:
        lo, hi = np.searchsorted(vertices[:, 0], [point[0] - .020, point[0] + .020])
        delta = vertices[lo:hi] - point
        supported += int(np.any(np.einsum("ij,ij->i", delta, delta) <= .020 ** 2))
    with np.errstate(over="ignore", invalid="ignore"):
        centroid = points.mean(axis=0)
        offset = float(np.linalg.norm(centroid - center))
        extent = float(np.median(np.linalg.norm(points - centroid, axis=1)))
    # Dossier README explicitly allows equivalent global similarities. Flag
    # departures from the native frame without overriding aligned accuracy.
    support = supported / len(points)
    return {"scan_radius_m": radius,
            "net_radius_m": extent if math.isfinite(extent) else None,
            "center_offset_m": offset if math.isfinite(offset) else None,
            "fraction_near_scan_20mm": support,
            "native_frame_plausible": .5 * radius <= extent <= 1.5 * radius
                                      and offset <= radius and support >= PASS_FRACTION}


def normalized_cloud(points):
    magnitude = float(np.max(np.abs(points)))
    if magnitude == 0 or np.all(points == points[0]):
        return None
    normalized = points / magnitude
    normalized -= normalized.mean(axis=0)
    extent = float(np.max(np.abs(normalized)))
    return normalized / extent if extent else None


def evaluate_arrays(arrays, errors, truth, scans=None):
    results = {}
    for participant in PARTICIPANTS:
        if participant in errors:
            results[participant] = {"passed": False, "note": errors[participant]}
            continue
        predicted = np.asarray(arrays[participant], dtype=float)
        frame = scan_frame(predicted, scans / f"{participant}.ply") if scans is not None else None
        normalized = normalized_cloud(predicted)
        if normalized is None:
            results[participant] = {"passed": False, "note": "Coincident positions", "scan_frame": frame}
            continue
        try:
            reference = np.asarray(truth[participant], dtype=float)
            result = score_participant(normalized, reference)
            measured = np.all(np.isfinite(reference), axis=1)
            scale, rotation, translation = umeyama(normalized[measured], reference[measured])
            aligned = (scale * (rotation @ normalized[measured].T)).T + translation
            aligned_errors = np.linalg.norm(aligned - reference[measured], axis=1)
        except np.linalg.LinAlgError:
            results[participant] = {"passed": False, "note": "No stable similarity fit"}
            continue
        result.pop("scale")
        if not all(math.isfinite(result[key]) for key in ("fraction_within_5mm", "median_error_mm")):
            result = {"passed": False, "note": "Undefined similarity fit"}
        else:
            result["numerical_quality"] = numerical_quality(aligned_errors)
        if frame is not None:
            result["scan_frame"] = frame
        results[participant] = result
    quality = 0.0 if errors else sum(result.get("numerical_quality", 0.0) for result in results.values()) / len(PARTICIPANTS)
    return {"task_score": float(all(result["passed"] for result in results.values())), "numerical_quality": quality, "per_participant": results}


def compare_replay(submitted, regenerated, tolerance=1e-6):
    return compare_arrays(*read_positions(submitted), regenerated, tolerance)


def compare_arrays(first, first_errors, regenerated, tolerance=1e-6, scans=None):
    second, second_errors = read_positions(regenerated)
    if first_errors or second_errors:
        return False, {"submitted_errors": first_errors, "regenerated_errors": second_errors}
    details = {"regenerated_scan_frames": {}} if scans is not None else {}
    largest_difference = Decimal(0)
    for participant in PARTICIPANTS:
        original = np.asarray(first[participant], dtype=float)
        replay = np.asarray(second[participant], dtype=float)
        if scans is not None:
            frame = scan_frame(replay, scans / f"{participant}.ply")
            details["regenerated_scan_frames"][participant] = frame
        # Keep the CSV digits. Rounding away from zero cannot move a
        # just-outside value onto the representable inclusive limit.
        with localcontext() as context:
            context.rounding = ROUND_UP
            difference = max((Decimal(str(a)) - b).copy_abs()
                             for a, b in zip(first[participant].flat, second[participant].flat))
        largest_difference = max(largest_difference, difference)
        source = normalized_cloud(original)
        regenerated_cloud = normalized_cloud(replay)
        if source is None or regenerated_cloud is None:
            details["note"] = f"{participant}: coincident submitted or regenerated positions"
        elif scans is not None:
            # At tiny equivalent scales even unrelated nets can fit inside
            # one micrometre. Compare the two shapes at head scale using
            # the existing proper-similarity 55% / 5 mm criterion.
            reference = source * (frame["scan_radius_m"] / np.sqrt(np.mean(np.sum(source ** 2, axis=1))))
            if not score_participant(regenerated_cloud, reference)["passed"]:
                details["note"] = f"{participant}: replay did not reproduce the numbered geometry"
    if not math.isfinite(largest_difference):
        return False, {"note": "Regenerated coordinates differ beyond finite numerical range"}
    details["maximum_coordinate_difference_m"] = float(largest_difference)
    return "note" not in details and largest_difference <= Decimal(str(tolerance)), details
