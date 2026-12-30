import csv
import gzip
import hashlib
import json
import math
import stat
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from decimal import Decimal, InvalidOperation
from itertools import islice
from pathlib import Path, PurePosixPath

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from scoring import WEIGHTS, rewards


TASK_ID = "MEDSEG-QC-038"
LABELS = {1: "pancreas", 2: "spleen", 3: "portal_vein_and_splenic_vein"}
FILES = {"scene.mrb", "final.seg.nrrd", "final_labels.nii.gz", "measurements.csv", "qc_report.json", "provenance.json"}
COLUMNS = ["label", "segment_id", "voxel_count", "volume_ml", "mean_hu", "span_s_mm", "centroid_r_mm", "centroid_a_mm", "centroid_s_mm"]
PAIRS = [(LABELS[3], LABELS[1]), (LABELS[3], LABELS[2])]


class InvalidCandidate(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidCandidate(message)


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(folder):
    try:
        folder_status = folder.lstat()
    except FileNotFoundError:
        return False, {"missing": sorted(FILES)}
    if not stat.S_ISDIR(folder_status.st_mode):
        return False, {"invalid_output_directory": str(folder)}
    entries = list(folder.iterdir())
    observed = {entry.name: {"regular": stat.S_ISREG(entry.lstat().st_mode), "bytes": entry.lstat().st_size} for entry in entries}
    return set(observed) == FILES and all(item["regular"] and item["bytes"] > 0 for item in observed.values()), observed


def read_labels(path, ct):
    try:
        image = nib.load(path)
        aligned = lambda affine: np.allclose(affine, ct.affine, atol=0.0001, rtol=0)
        require(len(image.shape) == 3 and image.shape == ct.shape, "NIfTI shape/axis order differs from CT")
        require(aligned(image.affine) and aligned(image.get_sform()), "NIfTI affine/sform differs from CT")
        require(image.header.get_xyzt_units()[0] == "mm" and int(image.header["sform_code"]) > 0, "NIfTI needs mm units and sform")
        require(not image.header["qform_code"] or aligned(image.get_qform()), "NIfTI qform disagrees")
        values = np.asarray(image.dataobj)
        require(values.dtype.kind in "biufc", "NIfTI must contain scalar numeric labels, not RGB/vector records")
        require(np.isin(values, [0, 1, 2, 3]).all(), "NIfTI contains noninteger, nonfinite or unknown labels")
        return values.real.astype(np.uint8)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError, gzip.BadGzipFile, EOFError, zlib.error) as error:
        raise InvalidCandidate(f"Unreadable NIfTI: {error}") from error
    except OSError as error:
        if error.errno is None and str(error).startswith("Expected ") and "bytes" in str(error):
            raise InvalidCandidate(f"Truncated NIfTI voxel payload: {error}") from error
        raise


def geometry(labels, affine):
    result = {}
    for number, name in LABELS.items():
        mask = labels == number
        count = int(np.count_nonzero(mask))
        if not count:
            result[name] = {"count": 0, "boundary": np.empty((0, 3)), "centroid": None, "span": None, "components": 0}
            continue
        bounds = ndimage.find_objects(mask.astype(np.uint8), max_label=1)[0]
        local = mask[bounds]
        offset = np.array([section.start for section in bounds])
        coordinates = np.argwhere(local) + offset
        superior = coordinates @ affine[2, :3] + affine[2, 3]
        boundary = local & ~ndimage.binary_erosion(local, structure=ndimage.generate_binary_structure(3, 1), border_value=0)
        _, components = ndimage.label(local, structure=np.ones((3, 3, 3), dtype=bool))
        result[name] = {
            "count": count,
            "boundary": nib.affines.apply_affine(affine, np.argwhere(boundary) + offset),
            "centroid": nib.affines.apply_affine(affine, coordinates.mean(axis=0)).tolist(),
            "span": float(np.ptp(superior)),
            "components": int(components),
        }
    return result


def expected_reports(labels, ct, ct_values, geo=None):
    geo = geometry(labels, ct.affine) if geo is None else geo
    volume_per_voxel = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    rows = []
    for number, name in LABELS.items():
        item = geo[name]
        count = item["count"]
        mean = float(ct_values[labels == number].mean(dtype=np.float64)) if count else None
        rows.append([number, name, count, count * volume_per_voxel, mean, item["span"], *(item["centroid"] or [None] * 3)])
    qc = {"task_id": TASK_ID, "components_26": {name: item["components"] for name, item in geo.items()}, "pair_gaps_mm": {}, "near_surface_pct": {}}
    for first_name, second_name in PAIRS:
        first = geo[first_name]["boundary"]
        second = geo[second_name]["boundary"]
        key = first_name + "__" + second_name
        distances = cKDTree(second).query(first, workers=1)[0] if len(first) and len(second) else None
        qc["pair_gaps_mm"][key] = float(distances.min()) if distances is not None else None
        qc["near_surface_pct"][key] = float(100 * np.count_nonzero(distances <= 3.0) / len(first)) if distances is not None else None
    return rows, qc


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise InvalidCandidate(f"Nonfinite JSON number: {value}")


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=strict_object, parse_constant=invalid_constant)
    except (UnicodeError, ValueError) as error:
        raise InvalidCandidate(f"Invalid UTF-8 JSON: {error}") from error


def same_keys(value, keys, field):
    require(type(value) is dict and set(value) == set(keys), f"Wrong object keys: {field}")


def numeric(value, expected, tolerance, field):
    if expected is None:
        require(value is None, f"Expected null: {field}")
    else:
        require(type(value) in (int, float) and (type(value) is int or math.isfinite(value)), f"Expected finite JSON number: {field}")
        require(expected - tolerance - 1e-10 <= value <= expected + tolerance + 1e-10, f"Incorrect value: {field}: {value} vs {expected}")


def integer_text(value, expected, field):
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise InvalidCandidate(f"Invalid integer CSV field: {field}") from error
    require(number.is_finite() and number == expected, f"Incorrect integer: {field}")


def check_reports(folder, rows, qc, ct_hash):
    try:
        csv.field_size_limit(sys.maxsize)
        with (folder / "measurements.csv").open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            require(next(reader, None) == COLUMNS, "CSV header differs")
            actual = list(islice(reader, 4))
        require(len(actual) == 3, "CSV must have three rows")
        for supplied, expected in zip(actual, rows):
            require(len(supplied) == len(COLUMNS), "CSV column count differs")
            integer_text(supplied[0], expected[0], "label")
            require(supplied[1] == expected[1], "Wrong segment ID/order")
            integer_text(supplied[2], expected[2], "voxel_count")
            for column in range(3, len(COLUMNS)):
                if expected[column] is None:
                    require(supplied[column] == "", "Empty class requires blank cells")
                else:
                    try:
                        value = float(supplied[column])
                    except ValueError as error:
                        raise InvalidCandidate("Nonnumeric CSV measurement") from error
                    tolerance = 0.001 if column == 3 else 0.01 if column == 4 else 0.1
                    numeric(value, expected[column], tolerance, COLUMNS[column])
                    if column in (3, 5):
                        require(value >= 0, f"Negative physical quantity: {COLUMNS[column]}")
                    if column == 3 and expected[2] == 0:
                        require(value == 0, "Empty class volume must be zero")
        supplied_qc = load_json(folder / "qc_report.json")
        same_keys(supplied_qc, qc, "qc_report")
        require(supplied_qc["task_id"] == TASK_ID, "Wrong QC task_id")
        same_keys(supplied_qc["components_26"], LABELS.values(), "components_26")
        for name, expected in qc["components_26"].items():
            value = supplied_qc["components_26"][name]
            require(type(value) in (int, float) and value == expected, f"Incorrect integer component count: {name}")
        for field, tolerance in [("pair_gaps_mm", 0.1), ("near_surface_pct", 0.01)]:
            same_keys(supplied_qc[field], qc[field], field)
            for key, expected in qc[field].items():
                value = supplied_qc[field][key]
                numeric(value, expected, tolerance, field + "." + key)
                if value is not None:
                    require(value >= 0, f"Negative physical quantity: {field}")
                    if field == "near_surface_pct":
                        require(value <= 100, "Percentage exceeds 100")
        provenance = load_json(folder / "provenance.json")
        same_keys(provenance, ["task_id", "software", "software_version", "ct_sha256", "method"], "provenance")
        require(provenance["task_id"] == TASK_ID and provenance["software"] == "3D Slicer" and provenance["software_version"] == "5.12.4", "Wrong provenance identity/software")
        require(provenance["ct_sha256"] == ct_hash, "Wrong CT byte hash")
        require(isinstance(provenance["method"], str) and bool(provenance["method"].strip()), "Missing method description")
        return True, "All reports agree with candidate masks and original CT"
    except (InvalidCandidate, UnicodeError, csv.Error) as error:
        return False, str(error)


def anatomical_metrics(labels, reference, affine, candidate_geo=None, reference_geo=None):
    candidate_geo = geometry(labels, affine) if candidate_geo is None else candidate_geo
    reference_geo = geometry(reference, affine) if reference_geo is None else reference_geo
    metrics = {}
    for number, name in LABELS.items():
        candidate_count = candidate_geo[name]["count"]
        reference_count = reference_geo[name]["count"]
        if not reference_count:
            raise RuntimeError(f"Empty protected reference: {name}")
        dice = 2 * int(np.count_nonzero((labels == number) & (reference == number))) / (candidate_count + reference_count)
        first = candidate_geo[name]["boundary"]
        second = reference_geo[name]["boundary"]
        coverage = 0.0
        if len(first):
            forward = cKDTree(second).query(first, workers=1)[0]
            reverse = cKDTree(first).query(second, workers=1)[0]
            coverage = (int(np.count_nonzero(forward <= 3.0)) + int(np.count_nonzero(reverse <= 3.0))) / (len(first) + len(second))
        metrics[name] = {"dice": dice, "surface": coverage, "count": candidate_count}
    return metrics


def bundle_check(path):
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            names = {member.filename for member in members}
            require(len(names) == len(members), "Duplicate MRB member names")
            for member in members:
                member_path = PurePosixPath(member.filename)
                require(not member_path.is_absolute() and ".." not in member_path.parts and ":" not in member.filename and "\\" not in member.filename, "Unsafe MRB member path")
                require(not stat.S_ISLNK(member.external_attr >> 16), "Linked MRB member")
            scenes = [name for name in names if name.lower().endswith(".mrml")]
            require(len(scenes) == 1, "MRB needs one native scene")
            scene_root = PurePosixPath(scenes[0]).parent
            scene = ET.fromstring(archive.read(scenes[0]))
            for node in scene.iter():
                for key, value in node.attrib.items():
                    if key == "uri" or key.startswith("uriListMember"):
                        require(not value, "External scene URI")
                    if key == "fileName" or key.startswith("fileListMember"):
                        if not value:
                            continue
                        location = PurePosixPath(value.replace("\\", "/"))
                        require(not location.is_absolute() and ".." not in location.parts and ":" not in value, "External scene dependency")
                        require(str(scene_root / location) in names, f"Missing embedded dependency: {value}")
        return True, "Scene members and dependencies are embedded"
    except (InvalidCandidate, zipfile.BadZipFile, ET.ParseError, EOFError) as error:
        return False, str(error)
