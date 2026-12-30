from __future__ import annotations

import csv
import importlib.util
import json
import math
import stat
import struct
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
import tifffile
import zarr
from scipy.ndimage import find_objects
from skimage.measure import label as connected_labels


# Allow rounding to the nearest 0.01 voxel on each axis, the precision a report needs. check_output.py
# (unchanged since revision 1) only checks the bounding box.
CENTROID_TOLERANCE = 0.005


def load_expert_core(reference_dir: Path):
    specification = importlib.util.spec_from_file_location(
        "expert_verify_core", reference_dir / "verify_core.py"
    )
    module = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = module
    specification.loader.exec_module(module)
    return module


class InvalidOutput(ValueError):
    pass


def output_status(path: Path):
    try:
        return path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None


def require_output(path: Path, *, directory: bool = False):
    status = output_status(path)
    if status is None:
        raise InvalidOutput(f"Missing required output: {path.name}")
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected_type(status.st_mode):
        kind = "directory" if directory else "regular file"
        raise InvalidOutput(f"{path.name} must be a {kind}, not a symbolic link or other node")


def invalid_content(message: str, error: Exception):
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (OSError, ImportError, RuntimeError, MemoryError, AttributeError,
                                zarr.errors.UnknownCodecError)):
            if not isinstance(current, zarr.errors.ArrayNotFoundError):
                raise error
        pending.extend(cause for cause in (current.__cause__, current.__context__)
                       if cause is not None)
    raise InvalidOutput(f"{message}: {error}") from error


def require_tiff_codecs(series):
    checked = set()
    for page in series.pages:
        keyframe = page.keyframe if page is not None else None
        if keyframe is None:
            continue
        signature = (keyframe.compression, keyframe.predictor)
        if signature in checked:
            continue
        checked.add(signature)
        try:
            if keyframe.compression != 1:
                tifffile.TIFF.DECOMPRESSORS[keyframe.compression]
            if keyframe.predictor != 1 and keyframe.compression not in tifffile.TIFF.IMAGE_COMPRESSIONS:
                tifffile.TIFF.UNPREDICTORS[keyframe.predictor]
        except KeyError as error:
            raise RuntimeError("Required TIFF decoder is unavailable") from error


def read_prediction(path: Path, shape: tuple[int, ...]) -> np.ndarray:
    require_output(path, directory=path.suffix != ".tif")
    try:
        if path.suffix == ".tif":
            with tifffile.TiffFile(path) as image:
                series = image.series[0]
                actual_shape = series.shape
                dtype = series.dtype
                if tuple(actual_shape) != shape:
                    raise InvalidOutput(f"Label shape {actual_shape} != {shape}")
                if dtype.kind != "u" or dtype.itemsize not in (2, 4):
                    raise InvalidOutput("Labels must have uint16 or uint32 dtype")
                require_tiff_codecs(series)
                return series.asarray(maxworkers=1)
        array = zarr.open_array(str(path), mode="r")
        if tuple(array.shape) != shape:
            raise InvalidOutput(f"Label shape {array.shape} != {shape}")
        if array.dtype.kind != "u" or array.dtype.itemsize not in (2, 4):
            raise InvalidOutput("Labels must have uint16 or uint32 dtype")
        return np.asarray(array[:])
    except (ValueError, TypeError, KeyError, IndexError, tifffile.TiffFileError, struct.error) as error:
        invalid_content("Cannot read label image", error)


def read_rows(path: Path, expected_count: int, core) -> dict:
    require_output(path)
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            if next(reader, None) != ["label", "z", "y", "x", "volume_voxels"]:
                raise InvalidOutput("Incorrect nuclei.csv header")
            rows = {}
            for row in reader:
                if len(row) != 5:
                    raise InvalidOutput("CSV rows must have five fields")
                label_id = core._as_int(row[0], "label")
                coordinates = tuple(float(value) for value in row[1:4])
                volume = core._as_int(row[4], "volume_voxels")
                if not all(math.isfinite(value) for value in coordinates):
                    raise InvalidOutput("Centroids must be finite")
                if label_id <= 0 or label_id in rows:
                    raise InvalidOutput("CSV labels must be unique and positive")
                rows[label_id] = (*coordinates, volume)
                if len(rows) > expected_count:
                    raise InvalidOutput("CSV has more rows than positive labels")
            return rows
    except (ValueError, OverflowError, csv.Error) as error:
        invalid_content("Cannot read nuclei.csv", error)


def positive_ids(prediction: np.ndarray, limit: int) -> np.ndarray:
    seen = np.empty(0, dtype=np.uint32)
    for start in range(0, prediction.shape[0], 8):
        found = np.unique(prediction[start:start + 8])
        seen = np.union1d(seen, found[found > 0])
        if len(seen) > limit:
            raise InvalidOutput(f"More than {limit} positive labels")
    return seen


def measure_centroids(compact: np.ndarray, label_ids) -> dict:
    label_count = len(label_ids) + 1
    counts = np.zeros(label_count, dtype=np.int64)
    coordinate_sums = np.zeros((label_count, 3), dtype=np.float64)
    height, width = compact.shape[1:]
    row_coordinates = np.repeat(np.arange(height, dtype=np.float64), width)
    column_coordinates = np.tile(np.arange(width, dtype=np.float64), height)
    for depth, plane in enumerate(compact):
        flat = plane.ravel()
        plane_counts = np.bincount(flat, minlength=label_count)
        counts += plane_counts
        coordinate_sums[:, 0] += depth * plane_counts
        coordinate_sums[:, 1] += np.bincount(flat, weights=row_coordinates, minlength=label_count)
        coordinate_sums[:, 2] += np.bincount(flat, weights=column_coordinates, minlength=label_count)
    means = coordinate_sums[1:] / counts[1:, None]
    return {int(label_id): tuple(mean) for label_id, mean in zip(label_ids, means)}


def check_centroids(rows: dict, centroids: dict) -> list[str]:
    bad_centroids = sum(
        any(abs(actual - expected) > CENTROID_TOLERANCE + 1e-9
            for actual, expected in zip(rows[label_id][:3], centroids[label_id]))
        for label_id in rows.keys() & centroids.keys()
    )
    if bad_centroids:
        return [f"{bad_centroids} labels with CSV centroid != voxel-coordinate mean "
                f"(absolute tolerance {CENTROID_TOLERANCE} voxels per axis)"]
    return []


def analyze_arrays(ground_truth: np.ndarray, prediction: np.ndarray, label_ids, core):
    compact = np.zeros(prediction.shape, dtype=np.uint16)
    for start in range(0, prediction.shape[0], 8):
        slab = prediction[start:start + 8]
        compact[start:start + 8] = np.where(
            slab > 0, np.searchsorted(label_ids, slab) + 1, 0
        )
    components, component_count = connected_labels(
        compact, background=0, connectivity=3, return_num=True
    )
    del components
    if component_count != len(label_ids):
        raise InvalidOutput(
            f"Connectivity: {component_count} components for {len(label_ids)} labels"
        )
    bounding_boxes = {}
    for label_id, slices in zip(label_ids, find_objects(compact, max_label=len(label_ids))):
        bounding_boxes[int(label_id)] = [
            *(section.start for section in slices),
            *(section.stop - 1 for section in slices),
        ]
    centroids = measure_centroids(compact, label_ids)
    del compact
    pair_chunks = []
    count_chunks = []
    for start in range(0, prediction.shape[0], 8):
        packed = ground_truth[start:start + 8].astype(np.int64)
        packed <<= 32
        packed |= prediction[start:start + 8].astype(np.int64)
        pairs, counts = np.unique(packed, return_counts=True)
        pair_chunks.append(pairs)
        count_chunks.append(counts)
    all_pairs = np.concatenate(pair_chunks)
    all_counts = np.concatenate(count_chunks)
    order = np.argsort(all_pairs, kind="stable")
    unique_pairs, first = np.unique(all_pairs[order], return_index=True)
    result = core.PassResult(
        pairs=unique_pairs,
        counts=np.add.reduceat(all_counts[order], first),
        pred_bbox=bounding_boxes,
        n_components={int(label_id): 1 for label_id in label_ids},
    )
    return result, centroids


def evaluate(results_dir: Path, reference_dir: Path) -> dict:
    core = load_expert_core(reference_dir)
    metadata = json.loads((reference_dir / "gt_meta.json").read_text())
    ground_truth = tifffile.imread(reference_dir / "gt_labels.tif", maxworkers=1)
    if tuple(ground_truth.shape) != tuple(metadata["shape"]):
        raise RuntimeError("Protected annotation shape disagrees with its metadata")
    thresholds = metadata["thresholds"]
    report = {"reward": 0, "checks": {}, "metrics": None}
    try:
        require_output(results_dir, directory=True)
        tiff_path = results_dir / "labels.tif"
        label_path = tiff_path if output_status(tiff_path) is not None else results_dir / "labels.zarr"
        prediction = read_prediction(label_path, tuple(ground_truth.shape))
        label_ids = positive_ids(prediction, int(thresholds["count_max"]))
        if not thresholds["count_min"] <= len(label_ids) <= thresholds["count_max"]:
            raise InvalidOutput(f"Count {len(label_ids)} outside permitted range")
        summary_path = results_dir / "summary.json"
        require_output(summary_path)
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            reported_count = core._as_int(summary["n_nuclei"], "n_nuclei")
        except (ValueError, TypeError, KeyError, OverflowError) as error:
            invalid_content("Cannot read summary.json", error)
        if reported_count != len(label_ids):
            raise InvalidOutput("summary.json does not match the positive label count")
        rows = read_rows(results_dir / "nuclei.csv", len(label_ids), core)
        result, centroids = analyze_arrays(ground_truth, prediction, label_ids, core)
        metrics, volumes = core.compute_metrics(
            result, set(metadata["scored"]), set(metadata["ignore"])
        )
        f1_denominator = metrics.n_pred_scored + metrics.n_gt_scored
        exact_f1 = Fraction(2 * metrics.matches, f1_denominator) if f1_denominator else Fraction(0)
        metrics.f1 = float(exact_f1)
        errors = core.check_csv_consistency(rows, volumes, result.pred_bbox)
        errors.extend(check_centroids(rows, centroids))
        report["metrics"] = metrics.__dict__
        report["checks"] = {
            "format": "PASS",
            "count": "PASS",
            "connectivity": "PASS",
            "csv": "FAIL: " + "; ".join(errors) if errors else "PASS",
            "f1_floor": "PASS" if exact_f1 >= Fraction(str(thresholds["f1_min"])) else "FAIL",
        }
        precondition = all(value == "PASS" for value in report["checks"].values())
        split_ok = Fraction(metrics.n_split, metrics.n_gt_scored) <= Fraction(str(thresholds["split"]))
        report["condition"] = {"split": "PASS" if split_ok else "FAIL"}
        report["reward"] = int(precondition and split_ok)
        report["labels_file"] = label_path.name
    except InvalidOutput as error:
        report["checks"]["validity"] = f"FAIL: {error}"
    return report
