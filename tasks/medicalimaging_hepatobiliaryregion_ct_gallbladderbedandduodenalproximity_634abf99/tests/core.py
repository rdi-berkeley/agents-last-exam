import csv
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
from itertools import islice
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

TASK_ID = "MEDSEG-QC-043"
LABELS = {1: "liver", 2: "duodenum", 3: "gallbladder"}
FILES = {"scene.mrb", "final.seg.nrrd", "final_labels.nii.gz", "measurements.csv", "qc_report.json", "provenance.json"}
COLUMNS = ("label", "segment_id", "voxel_count", "volume_ml", "mean_hu", "span_s_mm", "centroid_r_mm", "centroid_a_mm", "centroid_s_mm")
WEIGHTS = {"liver_dice": 5, "liver_surface": 3, "duodenum_dice": 10, "duodenum_surface": 6, "gallbladder_dice": 35, "gallbladder_surface": 21, "native_scene": 10, "editable_segmentation": 4, "reports": 6}


class InvalidCandidate(ValueError):
    pass


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def strict_json(path):
    def pairs(entries):
        result = {}
        for key, value in entries:
            if key in result:
                raise InvalidCandidate("duplicate JSON key: " + key)
            result[key] = value
        return result

    def constant(value):
        raise InvalidCandidate("nonfinite JSON: " + value)

    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=pairs, parse_constant=constant)


def inventory(folder):
    folder = Path(folder)
    try:
        mode = folder.lstat().st_mode
    except FileNotFoundError:
        return {"missing": sorted(FILES), "unexpected": [], "invalid": []}
    if not stat.S_ISDIR(mode):
        return {"invalid": ["output is not an ordinary directory"]}
    entries = {path.name: path.lstat() for path in folder.iterdir()}
    return {"missing": sorted(FILES - entries.keys()), "unexpected": sorted(entries.keys() - FILES), "invalid": sorted(name for name, info in entries.items() if not stat.S_ISREG(info.st_mode) or info.st_size == 0)}


def labelmap(path, ct):
    try:
        image = nib.load(path)
        if image.shape != ct.shape:
            raise InvalidCandidate("label shape differs from CT")
        aligned = lambda affine: np.allclose(affine, ct.affine, atol=1e-4, rtol=0)
        if (not aligned(image.affine) or image.header.get_xyzt_units()[0] != "mm"
                or not image.header["sform_code"] or not aligned(image.get_sform())
                or image.header["qform_code"] and not aligned(image.get_qform())):
            raise InvalidCandidate("invalid original-grid affine, units, sform or qform")
        data = np.asanyarray(image.dataobj)
        if not np.isin(data, [0, 1, 2, 3]).all():
            raise InvalidCandidate("labels must have integer values 0, 1, 2, 3")
        return data.astype(np.uint8, copy=False)
    except (nib.filebasedimages.ImageFileError, ValueError, EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise InvalidCandidate(str(error)) from error
    except OSError as error:
        if re.match(r"Expected [0-9]+ bytes, got [0-9]+ bytes from", str(error)):
            raise InvalidCandidate(str(error)) from error
        raise


def geometry(labels, affine):
    result = {}
    for index, name in LABELS.items():
        mask = labels == index
        count = int(mask.sum())
        if not count:
            result[name] = {"count": 0, "center": None, "span": None, "boundary": np.empty((0, 3)), "components": 0}
            continue
        box = ndimage.find_objects(mask.astype(np.uint8), max_label=1)[0]
        local = mask[box]
        offset = np.array([entry.start for entry in box])
        positions = np.argwhere(local) + offset
        center = nib.affines.apply_affine(affine, positions.mean(axis=0))
        superior = positions @ affine[2, :3] + affine[2, 3]
        boundary = np.argwhere(local & ~ndimage.binary_erosion(local, structure=ndimage.generate_binary_structure(3, 1), border_value=0)) + offset
        _, components = ndimage.label(local, structure=np.ones((3, 3, 3), bool))
        result[name] = {"count": count, "center": center.tolist(), "span": float(np.ptp(superior)), "boundary": nib.affines.apply_affine(affine, boundary), "components": int(components)}
    return result


def anatomy(candidate, reference, candidate_geo, reference_geo):
    result = {}
    for index, name in LABELS.items():
        first = candidate_geo[name]
        second = reference_geo[name]
        if not second["count"]:
            raise RuntimeError("empty protected reference class: " + name)
        dice = 2 * int(np.count_nonzero((candidate == index) & (reference == index))) / (first["count"] + second["count"])
        coverage = 0.0
        if first["count"]:
            forward = cKDTree(second["boundary"]).query(first["boundary"])[0]
            reverse = cKDTree(first["boundary"]).query(second["boundary"])[0]
            coverage = (int((forward <= 3).sum()) + int((reverse <= 3).sum())) / (len(forward) + len(reverse))
        result[name] = {"dice": dice, "surface": coverage}
    return result


def expected_reports(labels, ct, values, geo):
    voxel_ml = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    rows = []
    for index, name in LABELS.items():
        item = geo[name]
        samples = values[labels == index]
        rows.append([index, name, item["count"], item["count"] * voxel_ml, float(samples.mean(dtype=np.float64)) if samples.size else None, item["span"], *(item["center"] if item["center"] is not None else [None] * 3)])
    report = {"task_id": TASK_ID, "components_26": {name: item["components"] for name, item in geo.items()}, "pair_gaps_mm": {}, "near_surface_pct": {}}
    for target in ("liver", "duodenum"):
        key = "gallbladder__" + target
        first, second = geo["gallbladder"]["boundary"], geo[target]["boundary"]
        distances = cKDTree(second).query(first)[0] if len(first) and len(second) else None
        report["pair_gaps_mm"][key] = float(distances.min()) if distances is not None else None
        report["near_surface_pct"][key] = 100 * float((distances <= 3).mean()) if distances is not None else None
    return rows, report


def close_number(actual, expected, tolerance):
    return type(actual) in (int, float) and math.isfinite(actual) and abs(actual - expected) <= tolerance + 1e-10


def integer_matches(actual, expected):
    try:
        value = Decimal(actual)
    except InvalidOperation:
        return False
    return value.is_finite() and value == expected


def reports_equal(folder, expected_rows, expected_qc, ct_hash):
    try:
        with (folder / "measurements.csv").open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if tuple(next(reader)) != COLUMNS:
                return False
            actual_rows = list(islice(reader, 4))
        if len(actual_rows) != 3:
            return False
        for actual, expected in zip(actual_rows, expected_rows):
            if len(actual) != len(COLUMNS) or actual[1] != expected[1]:
                return False
            if any(not integer_matches(actual[position], expected[position]) for position in (0, 2)):
                return False
            for position in range(3, len(COLUMNS)):
                if expected[position] is None:
                    if actual[position] != "":
                        return False
                elif not close_number(float(actual[position]), expected[position], .001 if position == 3 else .01 if position == 4 else .1):
                    return False
        actual_qc = strict_json(folder / "qc_report.json")
        if not isinstance(actual_qc, dict) or set(actual_qc) != set(expected_qc) or actual_qc["task_id"] != TASK_ID:
            return False
        for field in ("components_26", "pair_gaps_mm", "near_surface_pct"):
            actual = actual_qc[field]
            expected = expected_qc[field]
            if not isinstance(actual, dict) or set(actual) != set(expected):
                return False
            for key, value in expected.items():
                if field == "components_26":
                    if type(actual[key]) is not int or actual[key] != value:
                        return False
                elif value is None:
                    if actual[key] is not None:
                        return False
                elif not close_number(actual[key], value, .1 if field == "pair_gaps_mm" else .01):
                    return False
        provenance = strict_json(folder / "provenance.json")
        return (isinstance(provenance, dict) and set(provenance) == {"task_id", "software", "software_version", "ct_sha256", "method"}
                and provenance["task_id"] == TASK_ID and provenance["software"] == "3D Slicer"
                and provenance["software_version"] == "5.12.4" and provenance["ct_sha256"] == ct_hash
                and isinstance(provenance["method"], str) and bool(provenance["method"].strip()))
    except (ValueError, TypeError, KeyError, StopIteration, OverflowError, csv.Error):
        return False


def band(value, full, half):
    return 1.0 if value >= full else .5 if value >= half else 0.0


def scores_for(metrics, scene, segmentation, reports):
    scores = {}
    for name in LABELS.values():
        scores[name + "_dice"] = band(metrics[name]["dice"], .90, .78)
        scores[name + "_surface"] = band(metrics[name]["surface"], .85, .65)
    scores.update(native_scene=float(scene), editable_segmentation=float(segmentation), reports=float(reports))
    return scores


def acceptance(scores, metrics):
    return (sum(scores[name] * weight for name, weight in WEIGHTS.items()) >= 85
            and all(scores[name] == 1 for name in ("native_scene", "editable_segmentation", "reports"))
            and all(item["dice"] >= .85 and item["surface"] >= .70 for item in metrics.values()))
