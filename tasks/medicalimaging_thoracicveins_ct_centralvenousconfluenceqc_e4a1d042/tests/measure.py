import hashlib
import gzip
import json
import math
from pathlib import Path
import stat
import zlib

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

LABELS = {1: 'brachiocephalic_vein_left', 2: 'brachiocephalic_vein_right', 3: 'superior_vena_cava'}
PAIRS = {'LeftBCV_SVC': (1, 3), 'RightBCV_SVC': (2, 3)}
FILES = {'scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'venous_qc.json'}
WEIGHTS = {
    'left_bcv_dice': 16, 'right_bcv_dice': 16, 'svc_dice': 16,
    'left_junction_coverage': 16, 'right_junction_coverage': 16,
    'native_scene': 10, 'standalone_segmentation': 4, 'quantitative_report': 6,
}


class CandidateError(ValueError):
    pass


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(folder):
    try:
        if not stat.S_ISDIR(folder.lstat().st_mode):
            return 'Output must be an ordinary directory'
        entries = list(folder.iterdir())
        if {entry.name for entry in entries} != FILES:
            return 'Output must contain exactly the four specified files'
        if any(not stat.S_ISREG(entry.lstat().st_mode) or entry.stat().st_size == 0 for entry in entries):
            return 'Output entries must be nonempty regular files, not links or directories'
    except (FileNotFoundError, NotADirectoryError) as error:
        return str(error)
    return None


def load_labels(path, ct):
    try:
        compressed = path.read_bytes()
    except FileNotFoundError as error:
        raise CandidateError(str(error)) from error
    try:
        payload = gzip.decompress(compressed)
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        raise CandidateError(f'Invalid NIfTI gzip: {error}') from error
    header_sizes = [int.from_bytes(payload[:4], order) for order in ('little', 'big')]
    if 348 in header_sizes:
        image_type = nib.Nifti1Image
    elif 540 in header_sizes:
        image_type = nib.Nifti2Image
    else:
        raise CandidateError('Invalid NIfTI header size')
    try:
        image = image_type.from_bytes(payload)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError, EOFError) as error:
        raise CandidateError(str(error)) from error
    try:
        if not isinstance(image, (nib.Nifti1Image, nib.Nifti2Image)) or image.shape != ct.shape:
            raise CandidateError('Expected a 3D NIfTI with the original CT shape')
        header = image.header
        aligned = lambda matrix: np.allclose(matrix, ct.affine, atol=1e-4, rtol=0)
        if (header.get_xyzt_units()[0] != 'mm' or not int(header['sform_code'])
                or not aligned(image.affine) or not aligned(image.get_sform())
                or (int(header['qform_code']) and not aligned(image.get_qform()))):
            raise CandidateError('NIfTI grid, sform, qform or mm units differ from CT')
        required = int(image.dataobj.offset) + math.prod(image.shape) * header.get_data_dtype().itemsize
        if image.dataobj.offset < header.sizeof_hdr or len(payload) < required:
            raise CandidateError('NIfTI voxel buffer is truncated or overlaps its header')
        values = np.asanyarray(image.dataobj)
        if not np.isin(values, [0, 1, 2, 3]).all():
            raise CandidateError('Expected integer-valued labels 0, 1, 2, 3')
        return values.astype(np.uint8)
    except nib.spatialimages.HeaderDataError as error:
        raise CandidateError(str(error)) from error


def face_blocks(labels, pair, affine):
    vectors = affine[:3, :3]
    for axis in range(3):
        parallel = [other for other in range(3) if other != axis]
        area = float(np.linalg.norm(np.cross(vectors[:, parallel[0]], vectors[:, parallel[1]])))
        for start in range(0, labels.shape[axis] - 1, 16):
            stop = min(start + 16, labels.shape[axis] - 1)
            head = [slice(None)] * 3
            tail = head.copy()
            head[axis] = slice(start, stop)
            tail[axis] = slice(start + 1, stop + 1)
            first, second = labels[tuple(head)], labels[tuple(tail)]
            matches = ((first == pair[0]) & (second == pair[1])) | ((first == pair[1]) & (second == pair[0]))
            indices = np.argwhere(matches)
            for offset in range(0, len(indices), 65536):
                centers = indices[offset:offset + 65536].astype(np.float64)
                centers[:, axis] += start + 0.5
                yield centers @ vectors.T + affine[:3, 3], area


def contact_reference(labels, affine):
    result = {}
    for name, pair in PAIRS.items():
        blocks = [points for points, area in face_blocks(labels, pair, affine)]
        result[name] = np.concatenate(blocks) if blocks else np.empty((0, 3))
    return result


def principal_vessels(labels):
    """Keep each label's largest 6-connected component, using shared faces as in the QC contract."""
    trunks = np.zeros_like(labels)
    structure = ndimage.generate_binary_structure(3, 1)
    for index in LABELS:
        components, count = ndimage.label(labels == index, structure)
        if count:
            sizes = np.bincount(components.ravel())[1:]
            trunks[components == sizes.argmax() + 1] = index
    return trunks


def junctions(labels, affine, reference_points=None):
    reports, coverage = {}, {}
    if reference_points is not None:
        trunks = principal_vessels(labels)
    for name, pair in PAIRS.items():
        count, total_area = 0, 0.0
        weighted_center = np.zeros(3, dtype=np.float64)
        for points, area in face_blocks(labels, pair, affine):
            count += len(points)
            total_area += len(points) * area
            weighted_center += points.sum(axis=0) * area
        center = weighted_center / total_area if count else None
        reports[name] = {
            'face_count': count, 'contact_area_mm2': total_area,
            'centroid_ras_mm': None if center is None else dict(zip('RAS', center.tolist())),
        }
        if reference_points is not None:
            # All faces enter the report and denominator. Only trunk-to-trunk
            # faces can match in either direction, even within the 4.5 mm tolerance.
            reference = reference_points[name]
            if not len(reference):
                raise RuntimeError(f'Protected reference contact is empty: {name}')
            tree = cKDTree(reference)
            reverse_matched = np.zeros(len(reference), dtype=bool)
            forward_count = 0
            for points, area in face_blocks(trunks, pair, affine):
                near = tree.query(points, workers=1)[0] <= 4.5
                forward_count += int(near.sum())
                if near.any() and not reverse_matched.all():
                    reverse_matched |= cKDTree(points[near]).query(reference, workers=1)[0] <= 4.5
            coverage[name] = (forward_count + int(reverse_matched.sum())) / (count + len(reference)) if count else 0.0
    return reports, coverage


def measurements(labels, ct, reference=None):
    values = np.asanyarray(ct.dataobj)
    voxel_ml = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    veins, dice = {}, {}
    for index, name in LABELS.items():
        mask = labels == index
        count = int(mask.sum())
        veins[name] = {
            'voxel_count': count, 'volume_ml': count * voxel_ml,
            'mean_hu': float(values[mask].mean(dtype=np.float64)) if count else None,
        }
        if reference is not None:
            expected = reference == index
            expected_count = int(expected.sum())
            if not expected_count:
                raise RuntimeError(f'Protected reference label is empty: {name}')
            dice[name] = 2 * int((mask & expected).sum()) / (count + expected_count)
    contacts, coverage = junctions(labels, ct.affine,
                                  contact_reference(reference, ct.affine) if reference is not None else None)
    return {'task_id': 'MEDSEG-QC-016', 'veins': veins, 'junctions': contacts}, {'dice': dice, 'junction_coverage': coverage}


def unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise CandidateError(f'Duplicate JSON key: {name}')
        result[name] = value
    return result


def matches(actual, expected, key=''):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and actual.keys() == expected.keys() and all(
            matches(actual[name], value, name) for name, value in expected.items())
    if isinstance(expected, float):
        tolerance = 0.001 if key == 'volume_ml' else 0.1 if key in ('R', 'A', 'S') else 0.01
        try:
            return type(actual) in (int, float) and math.isfinite(actual) and abs(actual - expected) <= tolerance + 1e-10
        except OverflowError:
            return False
    return type(actual) is type(expected) and actual == expected


def report_equal(path, expected):
    try:
        text = path.read_text(encoding='utf-8')
    except (FileNotFoundError, UnicodeError):
        return False
    try:
        actual = json.loads(text, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, CandidateError):
        return False
    return matches(actual, expected)


def band(value, full, half):
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('Quality metric must be finite and within [0, 1]')
    zero = 2 * half - full
    return min(1.0, max(0.0, (value - zero) / (full - zero)))


def score_items(metrics, scene, segmentation, report):
    result = {}
    for key, name in zip(['left_bcv_dice', 'right_bcv_dice', 'svc_dice'], LABELS.values()):
        result[key] = band(metrics['dice'][name], 0.88, 0.72)
    for key, name in zip(['left_junction_coverage', 'right_junction_coverage'], PAIRS):
        result[key] = band(metrics['junction_coverage'][name], 0.85, 0.60)
    result.update(native_scene=float(scene), standalone_segmentation=float(segmentation), quantitative_report=float(report))
    return result


def work_product_pass(scores, metrics):
    anatomy_points = sum(16 if value >= 0.88 else 8 if value >= 0.72 else 0
                         for value in metrics['dice'].values())
    anatomy_points += sum(16 if value >= 0.85 else 8 if value >= 0.60 else 0
                          for value in metrics['junction_coverage'].values())
    return (anatomy_points + 20 >= 85
            and all(scores[name] == 1 for name in ['native_scene', 'standalone_segmentation', 'quantitative_report'])
            and all(value >= 0.78 for value in metrics['dice'].values())
            and all(value >= 0.70 for value in metrics['junction_coverage'].values()))
