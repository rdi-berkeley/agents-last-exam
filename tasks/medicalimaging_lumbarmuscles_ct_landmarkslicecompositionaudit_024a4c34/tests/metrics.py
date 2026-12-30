import csv
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import json
import math
import re
import stat
import zlib
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from contract import COLUMNS, CRITERIA, FILES, LABELS, PAIRS, TASK_ID


class CandidateInvalid(ValueError):
    pass


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reject_constant(value):
    raise ValueError("Nonfinite JSON constant: " + value)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key: " + key)
        result[key] = value
    return result


def read_json(path, *, parse_float=float):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return json.load(stream, object_pairs_hook=unique_object, parse_constant=reject_constant,
                         parse_float=parse_float)


def inventory(folder):
    folder = Path(folder)
    try:
        info = folder.lstat()
    except FileNotFoundError:
        return {"missing": sorted(FILES), "unexpected": [], "invalid": ["output directory absent"]}
    if not stat.S_ISDIR(info.st_mode):
        return {"missing": sorted(FILES), "unexpected": [], "invalid": ["output is not an ordinary directory"]}
    entries = {path.name: path.lstat() for path in folder.iterdir()}
    invalid = sorted(name for name, entry in entries.items()
                     if not stat.S_ISREG(entry.st_mode) or entry.st_size == 0)
    return {"missing": sorted(FILES - entries.keys()),
            "unexpected": sorted(entries.keys() - FILES), "invalid": invalid}


def aligned(actual, expected, tolerance=0.0001):
    return bool(np.allclose(actual, expected, atol=tolerance, rtol=0))


def load_labels(path, ct):
    try:
        image = nib.load(path)
        if image.get_data_dtype().kind not in "biuf":
            raise CandidateInvalid("Labels must be real scalar integer-valued data")
        if (image.shape != ct.shape or len(image.shape) != 3
                or not aligned(image.affine, ct.affine)
                or image.header.get_xyzt_units()[0] != "mm"
                or not image.header["sform_code"]
                or not aligned(image.get_sform(), ct.affine)
                or image.header["qform_code"] and not aligned(image.get_qform(), ct.affine)):
            raise CandidateInvalid("Original-grid geometry, mm units or forms differ")
        values = np.asanyarray(image.dataobj)
        if not np.isin(values, [0, *LABELS]).all():
            raise CandidateInvalid("Values must be integer-valued labels 0 through 5")
        return values.astype(np.uint8, copy=False)
    except (nib.filebasedimages.ImageFileError, ValueError, EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise CandidateInvalid(str(error)) from error
    except OSError as error:
        if "image" in locals():
            expected_bytes = image.dataobj.offset + int(np.prod(image.shape)) * image.get_data_dtype().itemsize
            observed_bytes = 0
            with nib.openers.ImageOpener(path, "rb") as stream:
                while observed_bytes < expected_bytes:
                    chunk = stream.read(min(1024 * 1024, expected_bytes - observed_bytes))
                    if not chunk:
                        raise CandidateInvalid("Confirmed truncated NIfTI voxel data") from error
                    observed_bytes += len(chunk)
        raise


def geometry(labels, affine):
    results = {}
    boxes = ndimage.find_objects(labels, max_label=5)
    for index, name in LABELS.items():
        box = boxes[index - 1]
        if box is None:
            results[name] = {"count": 0, "centroid": None, "span": None,
                             "components": 0, "boundary": np.empty((0, 3))}
            continue
        mask = labels[box] == index
        offset = np.array([part.start for part in box])
        positions = np.argwhere(mask) + offset
        centroid = nib.affines.apply_affine(affine, positions.mean(axis=0))
        superior = positions @ affine[2, :3] + affine[2, 3]
        boundary_mask = mask & ~ndimage.binary_erosion(
            mask, structure=ndimage.generate_binary_structure(3, 1), border_value=0)
        boundary = nib.affines.apply_affine(affine, np.argwhere(boundary_mask) + offset)
        components = ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))[1]
        results[name] = {"count": int(len(positions)), "centroid": centroid.tolist(),
                         "span": float(np.ptp(superior)), "components": int(components),
                         "boundary": boundary}
    return results


def near_count(source, target):
    tree = cKDTree(target)
    total = 0
    for start in range(0, len(source), 100000):
        distances = tree.query(source[start:start + 100000], workers=1)[0]
        total += int(np.count_nonzero(distances <= 3.0))
    return total


def anatomy(candidate, reference, affine, candidate_geometry=None, reference_geometry=None):
    candidate_geometry = candidate_geometry or geometry(candidate, affine)
    reference_geometry = reference_geometry or geometry(reference, affine)
    results = {}
    for index, name in LABELS.items():
        actual = candidate_geometry[name]
        expected = reference_geometry[name]
        if expected["count"] == 0:
            raise RuntimeError("Empty protected reference class: " + name)
        intersection = int(np.count_nonzero((candidate == index) & (reference == index)))
        dice = 2 * intersection / (actual["count"] + expected["count"])
        first, second = actual["boundary"], expected["boundary"]
        coverage = ((near_count(first, second) + near_count(second, first)) / (len(first) + len(second))
                    if len(first) else 0.0)
        results[name] = {"dice": dice, "coverage": coverage, "count": actual["count"]}
    return results


def validate_metric(value):
    if isinstance(value, bool) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Anatomical metric must be finite and within [0, 1]")


def continuous_reward(value, zero, full):
    validate_metric(value)
    if not 0 <= zero < full <= 1:
        raise ValueError("Reward boundaries must satisfy 0 <= zero < full <= 1")
    return min(1.0, max(0.0, (value - zero) / (full - zero)))


def acceptance_band(value, full, partial):
    validate_metric(value)
    return 1.0 if value >= full else 0.5 if value >= partial else 0.0


def rewards(anatomical, delivery):
    result = {name + "_dice": continuous_reward(value["dice"], 0.78, 0.90)
              for name, value in anatomical.items()}
    result.update({name + "_coverage": continuous_reward(value["coverage"], 0.65, 0.85)
                   for name, value in anatomical.items()})
    result.update({name: float(delivery[name]) for name in ("scene", "standalone", "reports")})
    return result


def acceptance_points(scores, anatomical):
    return (sum(CRITERIA[name + "_dice"] * acceptance_band(value["dice"], 0.90, 0.78)
                + CRITERIA[name + "_coverage"] * acceptance_band(value["coverage"], 0.85, 0.65)
                for name, value in anatomical.items())
            + sum(CRITERIA[name] * scores[name] for name in ("scene", "standalone", "reports")))


def product_pass(scores, anatomical):
    return (acceptance_points(scores, anatomical) >= 85
            and all(scores[key] == 1 for key in ("scene", "standalone", "reports"))
            and all(value["count"] > 0 and value["dice"] >= 0.85 and value["coverage"] >= 0.70
                    for value in anatomical.values()))


def expected_reports(labels, ct, values, geo=None):
    geo = geo or geometry(labels, ct.affine)
    voxel_ml = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    rows = []
    for index, name in LABELS.items():
        entry = geo[name]
        count = entry["count"]
        mean = float(values[labels == index].mean(dtype=np.float64)) if count else None
        rows.append([index, name, count, count * voxel_ml, mean, entry["span"],
                     *(entry["centroid"] if count else [None, None, None])])
    gaps = {}
    for first, second in PAIRS:
        first_boundary, second_boundary = geo[first]["boundary"], geo[second]["boundary"]
        gaps[first + "__" + second] = (
            float(cKDTree(first_boundary).query(second_boundary, workers=1)[0].min())
            if len(first_boundary) and len(second_boundary) else None)
    landmark = {"k": None, "muscles": {}}
    slice_counts = np.count_nonzero(labels == 5, axis=(0, 1))
    if slice_counts.sum():
        slice_index = int(math.floor(np.dot(np.arange(labels.shape[2]), slice_counts) / slice_counts.sum() + 0.5))
        area = float(np.linalg.norm(np.cross(ct.affine[:3, 0], ct.affine[:3, 1])))
        landmark["k"] = slice_index
        for index, name in list(LABELS.items())[:4]:
            samples = values[:, :, slice_index][labels[:, :, slice_index] == index]
            landmark["muscles"][name] = {
                "area_mm2": int(samples.size) * area,
                "mean_hu": float(samples.mean(dtype=np.float64)) if samples.size else None,
                "muscle_density_area_mm2": int(np.count_nonzero((samples >= -29) & (samples <= 150))) * area,
            }
    qc = {"task_id": TASK_ID, "components_26": {name: entry["components"] for name, entry in geo.items()},
          "pair_gaps_mm": gaps, "landmark_slice": landmark}
    return rows, qc


def numeric_equal(actual, expected, tolerance):
    if type(actual) is Decimal:
        center = Decimal(str(expected))
        margin = Decimal(str(tolerance)) + Decimal("1e-12")
        return actual.is_finite() and center - margin <= actual <= center + margin
    return (type(actual) in (int, float) and math.isfinite(actual)
            and abs(actual - expected) <= tolerance + 1e-12)


def match_qc(actual, expected, path=()):
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and set(actual) == set(expected)
                and all(match_qc(actual[key], value, (*path, key)) for key, value in expected.items()))
    if isinstance(expected, float):
        tolerance = 0.1 if path[0] == "pair_gaps_mm" else 0.01
        return numeric_equal(actual, expected, tolerance)
    if type(expected) is int:
        if type(actual) is Decimal:
            return actual.is_finite() and actual == expected
        return type(actual) in (int, float) and actual == expected
    return type(actual) is type(expected) and actual == expected


def integer_cell(text):
    text = text.strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        raise ValueError("Not an integer cell")
    try:
        number = Decimal(text)
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError("Not an exact integer value")
        return number
    except InvalidOperation as error:
        raise ValueError("Invalid decimal integer") from error


def check_reports(folder, labels, ct, values, ct_hash, geo=None):
    expected_rows, expected_qc = expected_reports(labels, ct, values, geo)
    failures = []
    try:
        with (folder / "measurements.csv").open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, None)
            actual_rows = list(reader)
        if header != list(COLUMNS) or len(actual_rows) != 5:
            failures.append("CSV header or row count")
        else:
            for actual, expected in zip(actual_rows, expected_rows):
                if (len(actual) != len(COLUMNS) or integer_cell(actual[0]) != expected[0]
                        or actual[1] != expected[1] or integer_cell(actual[2]) != expected[2]):
                    failures.append("CSV ID, count or columns")
                    continue
                for column in range(3, len(COLUMNS)):
                    if expected[column] is None:
                        valid = actual[column] == ""
                    else:
                        tolerance = 0.001 if column == 3 else 0.01 if column == 4 else 0.1
                        valid = numeric_equal(float(actual[column]), expected[column], tolerance)
                    if not valid:
                        failures.append(f"CSV label {expected[0]} {COLUMNS[column]}")
        if not match_qc(read_json(folder / "qc_report.json", parse_float=Decimal), expected_qc):
            failures.append("QC schema or recomputed quantities")
        provenance = read_json(folder / "provenance.json")
        required = {"task_id", "software", "software_version", "ct_sha256", "method"}
        if (not isinstance(provenance, dict) or set(provenance) != required
                or provenance["task_id"] != TASK_ID or provenance["software"] != "3D Slicer"
                or provenance["software_version"] != "5.12.4"
                or not isinstance(provenance["ct_sha256"], str) or provenance["ct_sha256"].lower() != ct_hash.lower()
                or not isinstance(provenance["method"], str) or not provenance["method"].strip()):
            failures.append("Provenance schema or content")
    except (ValueError, TypeError, KeyError, UnicodeError, csv.Error, OverflowError) as error:
        failures.append(f"Malformed reports: {type(error).__name__}: {error}")
    return not failures, failures
