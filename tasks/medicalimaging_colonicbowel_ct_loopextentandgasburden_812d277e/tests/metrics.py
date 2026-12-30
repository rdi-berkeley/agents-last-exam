import csv
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import json
import math
from pathlib import Path
import re

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

TASK_ID = 'MEDSEG-QC-045'
LABELS = {1: 'stomach', 2: 'small_bowel', 3: 'colon'}
FILES = {'scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv', 'qc_report.json', 'provenance.json'}
COLUMNS = ('label', 'segment_id', 'voxel_count', 'volume_ml', 'mean_hu', 'span_s_mm', 'centroid_r_mm', 'centroid_a_mm', 'centroid_s_mm')
WEIGHTS = {'stomach_dice': 5, 'stomach_surface': 3, 'small_bowel_dice': 5,
           'small_bowel_surface': 3, 'colon_dice': 40, 'colon_surface': 24,
           'native_scene': 10, 'editable_segmentation': 4, 'reports': 6}


class InvalidCandidate(ValueError):
    pass


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(folder):
    if not folder.exists():
        return False, 'Output directory is absent'
    if not folder.is_dir():
        return False, 'Output is not a directory'
    entries = list(folder.iterdir())
    names = {entry.name for entry in entries}
    invalid = sorted(entry.name for entry in entries if not entry.is_file() or entry.stat().st_size == 0)
    valid = names == FILES and not invalid
    extra = sorted(names - FILES)
    return valid, json.dumps({'missing': sorted(FILES - names), 'extra_count': len(extra),
                              'extra_sample': extra[:8], 'empty_or_nonfile_count': len(invalid),
                              'empty_or_nonfile_sample': invalid[:8]})


def labels_from_file(path, ct):
    try:
        try:
            image = nib.load(path)
            qform = image.get_qform() if image.header['qform_code'] else None
        except ValueError as error:
            raise InvalidCandidate('Invalid NIfTI header geometry: ' + str(error)) from error
        aligned = lambda affine: np.allclose(affine, ct.affine, atol=0.0001, rtol=0)
        if (image.shape != ct.shape or len(image.shape) != 3 or not aligned(image.affine)
                or image.header.get_xyzt_units()[0] != 'mm'
                or not image.header['sform_code'] or not aligned(image.get_sform())
                or qform is not None and not aligned(qform)):
            raise InvalidCandidate('Label grid, sform, qform, shape or units do not match CT')
        data = np.asarray(image.dataobj)
        if not np.isin(data, [0, 1, 2, 3]).all():
            raise InvalidCandidate('Labels must be integer-valued 0, 1, 2, 3')
        return data.astype(np.uint8)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError,
            gzip.BadGzipFile, EOFError) as error:
        raise InvalidCandidate('Unreadable NIfTI: ' + str(error)) from error
    except OSError as error:
        if error.errno is None and re.match(r'^Expected \d+ bytes, got \d+ bytes from\b', str(error)):
            raise InvalidCandidate('Truncated NIfTI samples: ' + str(error)) from error
        raise


def boundary(mask):
    return mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1), border_value=0)


def crop_union(first, second):
    combined = first | second
    slices = []
    for axis in range(3):
        occupied = np.flatnonzero(combined.any(axis=tuple(other for other in range(3) if other != axis)))
        slices.append(slice(int(occupied[0]), int(occupied[-1]) + 1))
    region = tuple(slices)
    return first[region], second[region]


def surface_coverage(first, second, affine):
    if not first.any() or not second.any():
        return 0.0
    first, second = crop_union(first, second)
    first_boundary, second_boundary = boundary(first), boundary(second)
    spatial = affine[:3, :3]
    gram = spatial.T @ spatial
    if not np.allclose(gram, np.diag(np.diag(gram)), atol=1e-10, rtol=0):
        raise RuntimeError('Reference CT grid is not orthogonal; EDT metric must be adapted')
    spacing = np.sqrt(np.diag(gram))
    distances = ndimage.distance_transform_edt(~second_boundary, sampling=spacing)
    matches = int(np.count_nonzero(distances[first_boundary] <= 3.0))
    del distances
    distances = ndimage.distance_transform_edt(~first_boundary, sampling=spacing)
    matches += int(np.count_nonzero(distances[second_boundary] <= 3.0))
    return matches / (int(first_boundary.sum()) + int(second_boundary.sum()))


def anatomy(candidate, reference, affine):
    result = {}
    for label, name in LABELS.items():
        first, second = candidate == label, reference == label
        if not second.any():
            raise RuntimeError('Empty protected reference class: ' + name)
        result[name] = {
            'dice': 2 * int(np.count_nonzero(first & second)) / (int(first.sum()) + int(second.sum())),
            'surface': surface_coverage(first, second, affine),
            'count': int(first.sum()),
        }
    return result


def band(value, full, half):
    if not math.isfinite(value):
        raise ValueError('Anatomical metric must be finite')
    zero = 2 * half - full
    if value <= zero:
        return 0.0
    if value >= full:
        return 1.0
    return (value - zero) / (full - zero)


def score_items(anatomical, native, reports):
    scores = {}
    for name in LABELS.values():
        scores[name + '_dice'] = band(anatomical[name]['dice'], 0.90, 0.78)
        scores[name + '_surface'] = band(anatomical[name]['surface'], 0.85, 0.65)
    scores['native_scene'] = float(native['scene'])
    scores['editable_segmentation'] = float(native['segmentation'])
    scores['reports'] = float(reports)
    return scores


def accepted(scores, anatomical):
    points = sum(scores[name] * weight for name, weight in WEIGHTS.items())
    return (points >= 85 and all(scores[name] == 1 for name in ('native_scene', 'editable_segmentation', 'reports'))
            and all(entry['count'] > 0 and entry['dice'] >= 0.85 and entry['surface'] >= 0.70
                    for entry in anatomical.values()))


def measurements(labels, ct, values):
    voxel_ml = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    rows, borders, components, gas_burden = [], {}, {}, {}
    for label, name in LABELS.items():
        mask = labels == label
        samples = values[mask]
        count = int(samples.size)
        positions = np.argwhere(mask)
        if count:
            centroid = nib.affines.apply_affine(ct.affine, positions.mean(axis=0)).tolist()
            superior = positions @ ct.affine[2, :3] + ct.affine[2, 3]
            span = float(np.ptp(superior))
            mean = float(samples.mean(dtype=np.float64))
        else:
            centroid, span, mean = [None, None, None], None, None
        rows.append([label, name, count, count * voxel_ml, mean, span, *centroid])
        del positions
        borders[name] = nib.affines.apply_affine(ct.affine, np.argwhere(boundary(mask)))
        connected, component_count = ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))
        components[name] = int(component_count)
        del connected
        gas = samples[(samples >= -1024) & (samples <= -300)]
        gas_count = int(gas.size)
        gas_burden[name] = {
            'gas_voxel_count': gas_count, 'gas_volume_ml': gas_count * voxel_ml,
            'gas_fraction_pct': 100 * gas_count / count if count else None,
            'mean_gas_hu': float(gas.mean(dtype=np.float64)) if gas_count else None,
        }
    gaps = {}
    for other in ('small_bowel', 'stomach'):
        first, second = borders['colon'], borders[other]
        gaps['colon__' + other] = float(cKDTree(first).query(second, workers=1)[0].min()) if len(first) and len(second) else None
    return rows, {'task_id': TASK_ID, 'components_26': components, 'pair_gaps_mm': gaps, 'gas_burden': gas_burden}


def json_object(path):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidCandidate(f'Duplicate JSON key: {key[:160]} (length {len(key)})')
            result[key] = value
        return result

    def reject_constant(value):
        raise InvalidCandidate('Non-finite JSON value: ' + value)

    try:
        return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_pairs,
                          parse_float=Decimal, parse_constant=reject_constant)
    except (UnicodeError, json.JSONDecodeError, InvalidOperation) as error:
        raise InvalidCandidate('Unreadable JSON: ' + str(error)) from error


def spatial_match(actual, expected):
    # Compare the reported decimal directly against the inclusive 0.1 mm bounds.
    try:
        value = Decimal(str(actual))
    except InvalidOperation:
        return False
    center = Decimal(str(expected))
    tolerance = Decimal('0.1')
    return value.is_finite() and center - tolerance <= value <= center + tolerance


def compare_tree(actual, expected, path=''):
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or set(actual) != set(expected):
            raise InvalidCandidate('Wrong JSON keys at ' + path)
        for key in expected:
            compare_tree(actual[key], expected[key], path + '/' + key)
    elif expected is None:
        if actual is not None:
            raise InvalidCandidate('Expected null at ' + path)
    elif type(expected) is int:
        if type(actual) not in (int, float, Decimal) or not Decimal(actual).is_finite() or actual != expected:
            raise InvalidCandidate('Wrong integer at ' + path)
    elif type(expected) is float:
        if type(actual) not in (int, float, Decimal):
            raise InvalidCandidate('Wrong number at ' + path)
        if '/pair_gaps_mm/' in path:
            if not spatial_match(actual, expected):
                raise InvalidCandidate('Wrong number at ' + path)
            return
        tolerance = 0.001 if path.endswith('_ml') else 0.01
        try:
            number = float(actual)
        except OverflowError as error:
            raise InvalidCandidate('Wrong number at ' + path) from error
        if not math.isfinite(number) or abs(number - expected) > tolerance:
            raise InvalidCandidate('Wrong number at ' + path)
    elif actual != expected:
        raise InvalidCandidate('Wrong value at ' + path)


def check_reports(folder, rows, qc, ct_hash):
    try:
        with (folder / 'measurements.csv').open(encoding='utf-8-sig', newline='') as stream:
            actual = list(csv.reader(stream, strict=True))
    except (UnicodeError, csv.Error) as error:
        raise InvalidCandidate('Unreadable CSV: ' + str(error)) from error
    if not actual or tuple(actual[0]) != COLUMNS or len(actual) != 4:
        raise InvalidCandidate('CSV header or row count mismatch')
    for got, wanted in zip(actual[1:], rows):
        if len(got) != len(COLUMNS) or got[1] != wanted[1]:
            raise InvalidCandidate('CSV columns or segment ID mismatch')
        for column in (0, 2):
            try:
                integer = Decimal(got[column])
            except InvalidOperation as error:
                raise InvalidCandidate('Noninteger CSV count/label') from error
            if not integer.is_finite() or integer != wanted[column]:
                raise InvalidCandidate('Wrong CSV count/label')
        for column in range(3, len(COLUMNS)):
            if wanted[column] is None:
                if got[column] != '':
                    raise InvalidCandidate('Expected empty CSV cell')
                continue
            if column >= 5:
                if not spatial_match(got[column], wanted[column]):
                    raise InvalidCandidate('Wrong CSV value: ' + COLUMNS[column])
                continue
            try:
                number = float(got[column])
            except ValueError as error:
                raise InvalidCandidate('Nonnumeric CSV cell') from error
            tolerance = 0.001 if column == 3 else 0.01
            if not math.isfinite(number) or abs(number - wanted[column]) > tolerance:
                raise InvalidCandidate('Wrong CSV value: ' + COLUMNS[column])
    compare_tree(json_object(folder / 'qc_report.json'), qc)
    provenance = json_object(folder / 'provenance.json')
    keys = {'task_id', 'software', 'software_version', 'ct_sha256', 'method'}
    if not isinstance(provenance, dict) or set(provenance) != keys:
        raise InvalidCandidate('Provenance schema mismatch')
    for key, value in {'task_id': TASK_ID, 'software': '3D Slicer', 'software_version': '5.12.4', 'ct_sha256': ct_hash}.items():
        if provenance[key] != value:
            raise InvalidCandidate('Provenance mismatch: ' + key)
    if not isinstance(provenance['method'], str) or not provenance['method'].strip():
        raise InvalidCandidate('Empty provenance method')
