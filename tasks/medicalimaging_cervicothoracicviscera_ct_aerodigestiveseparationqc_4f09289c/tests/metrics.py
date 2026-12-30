import csv
import hashlib
import json
import math
from pathlib import Path
import re
import stat
import zlib

import nibabel as nib
import numpy as np
from scipy import ndimage


TASK_ID = 'MEDSEG-QC-034'
LABELS = {1: 'thyroid_gland', 2: 'trachea', 3: 'esophagus'}
FILES = {'scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv',
         'qc_report.json', 'provenance.json'}
COLUMNS = ('label', 'segment_id', 'voxel_count', 'volume_ml', 'mean_hu', 'span_s_mm',
           'centroid_r_mm', 'centroid_a_mm', 'centroid_s_mm')
WEIGHTS = {'thyroid_gland_dice': 20, 'thyroid_gland_surface': 12,
           'trachea_dice': 10, 'trachea_surface': 6,
           'esophagus_dice': 20, 'esophagus_surface': 12,
           'scene': 10, 'standalone': 4, 'reports': 6}
PAIRS = ('thyroid_gland__trachea', 'esophagus__trachea')


class InvalidCandidate(ValueError):
    pass


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(folder):
    try:
        info = folder.lstat()
    except FileNotFoundError:
        return {'missing': sorted(FILES), 'unexpected': [], 'invalid': ['output directory missing']}
    if not stat.S_ISDIR(info.st_mode):
        return {'missing': sorted(FILES), 'unexpected': [], 'invalid': ['not an ordinary directory']}
    entries = {entry.name: entry.lstat() for entry in folder.iterdir()}
    return {
        'missing': sorted(FILES - entries.keys()),
        'unexpected': sorted(entries.keys() - FILES),
        'invalid': sorted(name for name in FILES & entries.keys()
                          if not stat.S_ISREG(entries[name].st_mode) or entries[name].st_size == 0),
    }


def load_labels(path, ct):
    try:
        image = nib.load(path)
        if image.shape != ct.shape or len(image.shape) != 3:
            raise InvalidCandidate('NIfTI must have the original three-dimensional CT shape')
        aligned = lambda matrix: np.allclose(matrix, ct.affine, atol=1e-4, rtol=0)
        try:
            spatial_units = image.header.get_xyzt_units()[0]
        except KeyError as error:
            raise InvalidCandidate('NIfTI contains an invalid unit code') from error
        if (not aligned(image.affine) or spatial_units != 'mm'
                or not image.header['sform_code'] or not aligned(image.get_sform())
                or image.header['qform_code'] and not aligned(image.get_qform())):
            raise InvalidCandidate('NIfTI has invalid original-grid geometry, sform, qform or units')
        data = np.asarray(image.dataobj)
        if not np.isin(data, [0, *LABELS]).all():
            raise InvalidCandidate('NIfTI values must be integer-valued labels 0, 1, 2, 3')
        return data.astype(np.uint8, copy=False)
    except (nib.filebasedimages.ImageFileError, EOFError, ValueError, zlib.error) as error:
        raise InvalidCandidate(str(error)) from error
    except OSError as error:
        if error.errno is not None:
            raise
        raise InvalidCandidate('Truncated or corrupt NIfTI: ' + str(error)) from error


def spacing(affine):
    linear = affine[:3, :3]
    lengths = np.linalg.norm(linear, axis=0)
    if not np.allclose(linear.T @ linear, np.diag(lengths ** 2), atol=1e-8, rtol=0):
        raise RuntimeError('Private CT grid is not orthogonal; Euclidean lattice transform unavailable')
    return lengths


def boundary(mask):
    return mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1),
                                        border_value=0)


def distance_to(samples, affine):
    return ndimage.distance_transform_edt(~samples, sampling=spacing(affine))


def geometry(labels, affine):
    result = {}
    for value, name in LABELS.items():
        mask = labels == value
        count = int(np.count_nonzero(mask))
        if not count:
            result[name] = {'count': 0, 'centroid': None, 'span': None, 'components': 0,
                            'boundary': np.zeros(labels.shape, dtype=bool)}
            continue
        slices = ndimage.find_objects(mask.astype(np.uint8), max_label=1)[0]
        local = mask[slices]
        coordinates = np.argwhere(local) + np.array([part.start for part in slices])
        centroid = nib.affines.apply_affine(affine, coordinates.mean(axis=0))
        superior = coordinates @ affine[2, :3] + affine[2, 3]
        _, components = ndimage.label(local, structure=np.ones((3, 3, 3), dtype=bool))
        result[name] = {'count': count, 'centroid': centroid.tolist(), 'span': float(np.ptp(superior)),
                        'components': int(components), 'boundary': boundary(mask)}
    return result


def anatomy(candidate, reference, affine, reference_geometry=None):
    candidate_geometry = geometry(candidate, affine)
    reference_geometry = reference_geometry or geometry(reference, affine)
    result = {}
    for value, name in LABELS.items():
        actual = candidate_geometry[name]
        expected = reference_geometry[name]
        if not expected['count']:
            raise RuntimeError('Private reference has an empty class: ' + name)
        intersection = int(np.count_nonzero((candidate == value) & (reference == value)))
        dice = 2 * intersection / (actual['count'] + expected['count'])
        coverage = 0.0
        if actual['count']:
            actual_boundary, expected_boundary = actual['boundary'], expected['boundary']
            directed = int(np.count_nonzero(distance_to(expected_boundary, affine)[actual_boundary] <= 3.0))
            reverse = int(np.count_nonzero(distance_to(actual_boundary, affine)[expected_boundary] <= 3.0))
            coverage = (directed + reverse) / (int(actual_boundary.sum()) + int(expected_boundary.sum()))
        result[name] = {'dice': dice, 'coverage': coverage, 'voxel_count': actual['count']}
    return result, candidate_geometry


def accuracy_reward(value, lower, upper):
    if (not all(math.isfinite(number) for number in (value, lower, upper))
            or not 0 <= value <= 1 or not 0 <= lower < upper <= 1):
        raise RuntimeError('Invalid derived accuracy metric or reward bounds')
    if value <= lower:
        return 0.0
    if value >= upper:
        return 1.0
    return float((value - lower) / (upper - lower))


def bands(metrics):
    result = {}
    for name in LABELS.values():
        dice, coverage = metrics[name]['dice'], metrics[name]['coverage']
        result[name + '_dice'] = accuracy_reward(dice, .78, .90)
        result[name + '_surface'] = accuracy_reward(coverage, .65, .85)
    return result


def expected_reports(labels, ct, ct_values, computed=None):
    computed = computed or geometry(labels, ct.affine)
    voxel_ml = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    rows = []
    for value, name in LABELS.items():
        item = computed[name]
        count = item['count']
        mean = float(ct_values[labels == value].mean(dtype=np.float64)) if count else None
        rows.append((value, name, count, count * voxel_ml, mean, item['span'],
                     *(item['centroid'] if count else (None, None, None))))
    airway = computed['trachea']['boundary']
    airway_distances = distance_to(airway, ct.affine) if airway.any() else None
    gaps = {}
    for pair in PAIRS:
        first = computed[pair.split('__')[0]]['boundary']
        gaps[pair] = (float(airway_distances[first].min())
                      if airway_distances is not None and first.any() else None)
    qc = {'task_id': TASK_ID,
          'components_26': {name: computed[name]['components'] for name in LABELS.values()},
          'pair_gaps_mm': gaps}
    return rows, qc


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key: ' + key)
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError('Non-finite JSON token: ' + value)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_object,
                      parse_constant=invalid_constant)


def close_number(actual, expected, tolerance):
    return (type(actual) in (int, float) and math.isfinite(actual)
            and abs(actual - expected) <= tolerance + 1e-12)


def reports_equal(folder, labels, ct, ct_values, ct_hash, computed=None):
    expected_rows, expected_qc = expected_reports(labels, ct, ct_values, computed)
    failures = []
    try:
        with (folder / 'measurements.csv').open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.reader(stream, strict=True))
        if not rows or tuple(rows[0]) != COLUMNS or len(rows) != 4:
            raise ValueError('CSV header or row count')
        for row, expected in zip(rows[1:], expected_rows):
            if len(row) != len(COLUMNS) or row[1] != expected[1]:
                raise ValueError('CSV column count or segment ID')
            for column in (0, 2):
                if not re.fullmatch(r'[+]?[0-9]+', row[column]) or int(row[column]) != expected[column]:
                    raise ValueError('CSV label order or integer voxel count')
            for column in range(3, len(COLUMNS)):
                if expected[column] is None:
                    if row[column] != '':
                        raise ValueError('Empty class requires blank spatial/attenuation values')
                else:
                    tolerance = .001 if column == 3 else .01 if column == 4 else .1
                    if not close_number(float(row[column]), expected[column], tolerance):
                        raise ValueError('CSV mismatch: ' + COLUMNS[column])
    except (ValueError, UnicodeError, csv.Error, OverflowError) as error:
        failures.append(str(error))
    try:
        report = read_json(folder / 'qc_report.json')
        if type(report) is not dict or set(report) != set(expected_qc) or report['task_id'] != TASK_ID:
            raise ValueError('QC schema or task ID')
        components = report['components_26']
        if (type(components) is not dict or set(components) != set(LABELS.values())
                or any(type(components[name]) is not int or components[name] != expected_qc['components_26'][name]
                       for name in LABELS.values())):
            raise ValueError('QC 26-connected component counts')
        gaps = report['pair_gaps_mm']
        if type(gaps) is not dict or set(gaps) != set(PAIRS):
            raise ValueError('QC pair keys')
        for pair, expected in expected_qc['pair_gaps_mm'].items():
            if (gaps[pair] is not None if expected is None else not close_number(gaps[pair], expected, .1)):
                raise ValueError('QC pair gap: ' + pair)
    except (ValueError, UnicodeError, TypeError, OverflowError) as error:
        failures.append(str(error))
    try:
        report = read_json(folder / 'provenance.json')
        fields = {'task_id': TASK_ID, 'software': '3D Slicer', 'software_version': '5.12.4', 'ct_sha256': ct_hash}
        if (type(report) is not dict or set(report) != {*fields, 'method'}
                or any(report[key] != value for key, value in fields.items())
                or type(report['method']) is not str or not report['method'].strip()):
            raise ValueError('Provenance schema, fixed facts or empty method')
    except (ValueError, UnicodeError, TypeError, OverflowError) as error:
        failures.append(str(error))
    return not failures, failures


def work_product_points(scores, metrics):
    points = sum(scores[name] * WEIGHTS[name] for name in ('scene', 'standalone', 'reports'))
    for name in LABELS.values():
        dice, coverage = metrics[name]['dice'], metrics[name]['coverage']
        dice_level = 1.0 if dice >= .90 else .5 if dice >= .78 else 0.0
        surface_level = 1.0 if coverage >= .85 else .5 if coverage >= .65 else 0.0
        points += dice_level * WEIGHTS[name + '_dice'] + surface_level * WEIGHTS[name + '_surface']
    return points


def accepted(scores, metrics):
    return (scores['case_scope'] == 1
            and work_product_points(scores, metrics) >= 85
            and all(scores[name] == 1 for name in ('scene', 'standalone', 'reports'))
            and all(item['voxel_count'] > 0 and item['dice'] >= .85 and item['coverage'] >= .70
                    for item in metrics.values()))
