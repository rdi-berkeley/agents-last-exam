import re
import stat
import xml.etree.ElementTree as ET
import zipfile
from pathlib import PurePosixPath

import nrrd
import numpy as np
from scipy import ndimage
from scipy.optimize import linear_sum_assignment

from core import (
    FILES, FIELDS, TWENTY_SIX, boundary, canonical_mito, load_json,
    proximity, read_csv, read_labels_nii, split_exchange,
)
from errors import CandidateError, compressed_content, content_errors, require

CRITERIA = {
    'R01_er_foreground_dice': 18, 'R02_er_boundary': 12,
    'R03_er_topology': 10, 'R04_mito_instances': 12,
    'R05_localized_proximity': 17, 'R06_proximity_fraction': 6,
    'R07_native_scene': 6, 'R08_editable_segmentation': 4,
    'R09_final_nifti': 3, 'R10_proximity_nifti': 3,
    'R11_embedded_proximity': 1, 'R12_embedded_table': 2,
    'R13_measurements_csv': 3, 'R14_qc_json': 2, 'R15_provenance': 1,
}


def inventory(path):
    result = {'missing': [], 'unexpected': [], 'invalid': []}
    try:
        directory_info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        result['missing'] = list(FILES)
        return result
    if not stat.S_ISDIR(directory_info.st_mode):
        result['missing'] = list(FILES)
        return result
    entries = {entry.name: entry for entry in path.iterdir()}
    result['missing'] = sorted(set(FILES) - entries.keys())
    result['unexpected'] = sorted(entries.keys() - set(FILES))
    for name, entry in entries.items():
        info = entry.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
            result['invalid'].append(name)
    return result


def archive_safe(path):
    with compressed_content(f'Invalid MRB archive {path}', zipfile.BadZipFile, UnicodeDecodeError), zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len(set(name.casefold() for name in names)) == len(names), 'Duplicate MRB paths')
        for member in archive.infolist():
            name = member.filename
            require('\\' not in name and ':' not in name and not name.startswith('/'), 'Unsafe MRB path')
            require('..' not in PurePosixPath(name).parts, 'Unsafe MRB traversal')
            mode = member.external_attr >> 16
            require(not stat.S_ISLNK(mode), 'Linked MRB member')
            require(stat.S_IFMT(mode) in (0, stat.S_IFREG, stat.S_IFDIR), 'Nonregular MRB member')
        scenes = [name for name in names if name.lower().endswith('.mrml')]
        require(len(scenes) == 1, 'Expected one MRML scene')
        scene = PurePosixPath(scenes[0])
        with content_errors('Invalid MRML XML', ET.ParseError):
            root = ET.fromstring(archive.read(str(scene)))
        for element in root.iter():
            for key, value in element.attrib.items():
                if not value or not key.lower().startswith(('filename', 'uri')):
                    continue
                storage = PurePosixPath(value)
                require(not storage.is_absolute() and '\\' not in value and ':' not in value, 'Unsafe storage path')
                require('..' not in storage.parts, 'Unsafe storage traversal')
                require(str(scene.parent / storage) in names, 'Unembedded dependency: ' + value)
    return True


def read_target(path, shape=(100, 100, 100)):
    labels = read_labels_nii(path, shape)
    er, mitochondria = split_exchange(labels)
    require(er.any() and mitochondria.any(), 'Both target families must be nonempty')
    require(np.array_equal(mitochondria, canonical_mito(mitochondria)), 'Noncanonical instance IDs')
    return labels


def segmentation_content_valid(path):
    try:
        with compressed_content(f'Invalid NRRD in {path}', UnicodeDecodeError, EOFError):
            nrrd.read(str(path), index_order='C')
    except nrrd.NRRDError as error:
        if str(error).startswith(('Unsupported encoding:', 'Unsupported NRRD file version')):
            return True
        raise CandidateError(f'Invalid NRRD in {path}: {error}') from error
    return True


def ramp(value, minimum, maximum):
    return float(np.clip((value - minimum) / (maximum - minimum), 0, 1))


def ratio_dice(candidate, reference):
    denominator = int(candidate.sum()) + int(reference.sum())
    return 2 * int(np.count_nonzero(candidate & reference)) / denominator if denominator else 1.0


def tolerant_agreement(candidate, reference, tolerance_nm=8):
    candidate_count, reference_count = int(candidate.sum()), int(reference.sum())
    if not candidate_count or not reference_count:
        return float(candidate_count == reference_count)
    reference_distance = ndimage.distance_transform_edt(~reference, sampling=8)
    candidate_distance = ndimage.distance_transform_edt(~candidate, sampling=8)
    hits = (int(np.count_nonzero(reference_distance[candidate] <= tolerance_nm))
            + int(np.count_nonzero(candidate_distance[reference] <= tolerance_nm)))
    return hits / (candidate_count + reference_count)


def components(mask, minimum=64):
    labels, count = ndimage.label(mask, structure=TWENTY_SIX)
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    kept = np.flatnonzero(sizes[1:] >= minimum) + 1
    lookup = np.zeros(count + 1, dtype=np.int32)
    lookup[kept] = np.arange(1, len(kept) + 1)
    return lookup[labels]


def match_iou(iou, threshold):
    legal = iou >= threshold
    bonus = min(iou.shape) + 1
    rows, columns = linear_sum_assignment(np.where(legal, bonus + iou, 0), maximize=True)
    return [(int(row + 1), int(column + 1), float(iou[row, column]))
            for row, column in zip(rows, columns) if legal[row, column]]


def match_instances(candidate, reference, threshold):
    candidate_count, reference_count = int(candidate.max()), int(reference.max())
    if not candidate_count or not reference_count:
        return []
    joint = np.bincount(
        (reference.astype(np.int64) * (candidate_count + 1) + candidate).ravel(),
        minlength=(reference_count + 1) * (candidate_count + 1),
    ).reshape(reference_count + 1, candidate_count + 1)
    intersection = joint[1:, 1:]
    union = joint[1:, :].sum(1)[:, None] + joint[:, 1:].sum(0)[None, :] - intersection
    iou = np.divide(intersection, union, out=np.zeros_like(intersection, dtype=float), where=union > 0)
    return match_iou(iou, threshold)


def score_professional(labels, reference):
    er, mitochondria = split_exchange(labels)
    er_reference, mitochondria_reference = split_exchange(reference)
    dice = ratio_dice(er, er_reference)
    surface = tolerant_agreement(boundary(er), boundary(er_reference))
    er_components, reference_components = components(er), components(er_reference)
    component_total = int(er_components.max()) + int(reference_components.max())
    component_matches = match_instances(er_components, reference_components, .35)
    component_f1 = 2 * len(component_matches) / component_total if component_total else 1.0
    candidate_count, reference_count = int(mitochondria.max()), int(mitochondria_reference.max())
    matches = match_instances(mitochondria, mitochondria_reference, .55)
    divisor = max(candidate_count, reference_count, 1)
    eligible, proximal = proximity(er, mitochondria)
    reference_eligible, reference_proximal = proximity(er_reference, mitochondria_reference)
    pairs = []
    for reference_id, candidate_id, iou in matches:
        reference_denominator = int(np.count_nonzero(reference_eligible == reference_id))
        denominator = int(np.count_nonzero(eligible == candidate_id))
        reference_numerator = int(np.count_nonzero(reference_proximal == reference_id))
        numerator = int(np.count_nonzero(proximal == candidate_id))
        if reference_denominator and denominator:
            coverage = min(reference_denominator, denominator) / max(reference_denominator, denominator)
            localized = tolerant_agreement(proximal == candidate_id, reference_proximal == reference_id) * coverage
            fraction_error = abs(numerator / denominator - reference_numerator / reference_denominator)
            fraction = 1 - ramp(fraction_error, .03, .10)
        else:
            localized = fraction = float(reference_denominator == denominator)
            fraction_error = None
        pairs.append({'reference_id': reference_id, 'candidate_id': candidate_id, 'iou': iou,
                      'localized': localized, 'fraction': fraction, 'fraction_error': fraction_error})
    localized_macro = sum(pair['localized'] for pair in pairs) / divisor
    fraction_macro = sum(pair['fraction'] for pair in pairs) / divisor
    scores = {
        'R01_er_foreground_dice': ramp(dice, .55, .93),
        'R02_er_boundary': ramp(surface, .62, .96),
        'R03_er_topology': component_f1,
        'R04_mito_instances': sum(pair['iou'] for pair in pairs) / divisor,
        'R05_localized_proximity': localized_macro,
        'R06_proximity_fraction': fraction_macro,
    }
    metrics = {'er_dice': dice, 'er_boundary_agreement': surface, 'er_component_f1': component_f1,
               'mito_f1': 2 * len(matches) / max(candidate_count + reference_count, 1),
               'localized_macro': localized_macro, 'fraction_macro': fraction_macro,
               'candidate_instances': candidate_count, 'reference_instances': reference_count,
               'matches': pairs}
    return scores, metrics


def csv_valid(path, expected_rows):
    fields, rows = read_csv(path)
    if fields != FIELDS or len(rows) != len(expected_rows):
        return False
    numeric = {'volume_um3': (9, 5e-10), 'mean_stored_intensity': (6, 5e-7),
               'centroid_x_nm': (3, 5e-4), 'centroid_y_nm': (3, 5e-4),
               'centroid_z_nm': (3, 5e-4), 'proximal_fraction': (9, 5e-10)}
    for actual, expected in zip(rows, expected_rows):
        if set(actual) != set(FIELDS):
            return False
        for field in FIELDS:
            if field in numeric and expected[field]:
                precision, tolerance = numeric[field]
                if not re.fullmatch(r'-?\d+\.\d{' + str(precision) + '}', actual[field] or ''):
                    return False
                if not np.isclose(float(actual[field]), float(expected[field]), atol=tolerance, rtol=0):
                    return False
            elif actual[field] != expected[field]:
                return False
    return True


def qc_valid(path, expected):
    actual = load_json(path)
    if not isinstance(actual, dict) or list(actual) != list(expected):
        return False
    for key, value in expected.items():
        candidate = actual[key]
        if isinstance(value, int):
            if type(candidate) is not int or candidate != value:
                return False
        elif isinstance(value, list):
            if not isinstance(candidate, list) or candidate != value or not all(type(item) is int for item in candidate):
                return False
        elif candidate != value or isinstance(candidate, bool):
            return False
    return True
