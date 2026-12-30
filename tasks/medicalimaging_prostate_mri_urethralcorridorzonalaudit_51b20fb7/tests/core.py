import csv
import gzip
import hashlib
import io
import json
import re
import zlib
from decimal import Decimal, InvalidOperation
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

FILES = {'final.itksnap', 'mri.nii.gz', 'final_labels.nii.gz', 'final_labels.nrrd',
         'measurements.csv', 'urethra_trace.csv', 'qc_report.json', 'provenance.json'}
NAMES = ('peripheral_zone', 'transition_zone', 'urethral_corridor')
COLS = ('structure', 'label', 'voxel_count', 'volume_ml', 'mean_t2_au')
TRACE_COLS = ('k', 'voxel_count', 'area_mm2', 'center_ras_r_mm',
              'center_ras_a_mm', 'center_ras_s_mm')
WEIGHTS = {'peripheral_zone_dice': 14, 'transition_zone_dice': 14,
           'peripheral_zone_coverage': 8, 'transition_zone_coverage': 8,
           'apical_trajectory': 6, 'midgland_trajectory': 6, 'basal_trajectory': 6,
           'apical_endpoint': 5, 'basal_endpoint': 5, 'urethra_area_consistency': 8,
           'workspace': 7, 'exchange': 4, 'tables_and_qc': 7, 'provenance': 2}
PROFESSIONAL = tuple(WEIGHTS)[:10]
ROUND_OFF = 1e-10


class CandidateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CandidateError(message)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_text(path):
    raw = Path(path).read_bytes()
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        raise CandidateError(f'{Path(path).name}: not UTF-8') from error


def read_json(path):
    def pairs(entries):
        result = {}
        for key, value in entries:
            require(key not in result, f'Duplicate JSON key {key}')
            result[key] = value
        return result

    def invalid_constant(value):
        raise CandidateError(f'Non-finite JSON constant {value}')

    try:
        return json.loads(read_text(path), object_pairs_hook=pairs, parse_constant=invalid_constant)
    except json.JSONDecodeError as error:
        raise CandidateError(f'{Path(path).name}: malformed JSON') from error


def collect(folder):
    if not folder.exists():
        raise CandidateError('Output directory missing')
    require(folder.is_dir(), 'Output is not a directory')
    paths = {path.name: path for path in folder.iterdir()}
    require(set(paths) == FILES, f'Inventory mismatch: missing={sorted(FILES-set(paths))}; '
            f'extra={sorted(set(paths)-FILES)}')
    for name, path in paths.items():
        require(path.is_file() and path.stat().st_size > 0, f'{name}: not a nonempty ordinary file')


def load_labels(path, source):
    compressed = Path(path).read_bytes()
    try:
        raw = gzip.decompress(compressed)
    except (gzip.BadGzipFile, EOFError, zlib.error) as error:
        raise CandidateError('Invalid gzipped NIfTI') from error
    try:
        image_type = nib.Nifti2Image if raw[:4] in (b'\x1c\x02\0\0', b'\0\0\x02\x1c') else nib.Nifti1Image
        image = image_type.from_bytes(raw)
        require(image.shape == source.shape and len(image.shape) == 3, 'NIfTI shape')
        require(image.header.get_xyzt_units()[0] == 'mm', 'NIfTI spatial units')
        sform, scode = image.get_sform(coded=True)
        require(scode > 0 and np.allclose(sform, source.get_sform(), atol=1e-4, rtol=0), 'NIfTI sform')
        qform, qcode = image.get_qform(coded=True)
        source_qform, source_qcode = source.get_qform(coded=True)
        expected_qform = source_qform if source_qcode else source.affine
        require(not qcode or np.allclose(qform, expected_qform, atol=1e-4, rtol=0), 'NIfTI qform')
        require(np.allclose(image.affine, source.affine, atol=1e-4, rtol=0), 'NIfTI affine')
        require(np.issubdtype(image.get_data_dtype(), np.integer), 'NIfTI integer storage')
        values = np.asarray(image.dataobj)
        require(np.isin(values, [0, 1, 2, 3]).all(), 'Illegal label values')
        return values.astype(np.uint8)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError,
            ValueError, TypeError, OSError) as error:
        if isinstance(error, CandidateError):
            raise
        raise CandidateError('Invalid NIfTI in-memory header or payload') from error


def trace(mask, affine):
    cell_area = float(np.linalg.norm(np.cross(affine[:3, 0], affine[:3, 1])))
    centers, areas = {}, {}
    for native_k in np.flatnonzero(mask.any(axis=(0, 1))):
        positions = np.argwhere(mask[:, :, native_k])
        centers[int(native_k)] = nib.affines.apply_affine(affine, [*positions.mean(axis=0), native_k])
        areas[int(native_k)] = cell_area * len(positions)
    return centers, areas


def reports(labels, source):
    signal = np.asarray(source.dataobj)
    affine = source.affine
    voxel_volume = abs(float(np.linalg.det(affine[:3, :3])))
    qc = {'task_id': 'MEDSEG-QC-059', 'voxel_volume_mm3': voxel_volume,
          'nominal_corridor_diameter_mm': 6.0, 'structures': {}}
    rows = []
    for code, name in enumerate(NAMES, 1):
        mask = labels == code
        count = int(mask.sum())
        rows.append((name, code, count, count * voxel_volume / 1000,
                     float(np.mean(signal[mask], dtype=np.float64)) if count else None))
        qc['structures'][name] = {
            'voxel_count': count,
            'components_26': int(ndimage.label(mask, structure=np.ones((3, 3, 3)))[1]) if count else 0,
            'centroid_ras_mm': nib.affines.apply_affine(affine, np.argwhere(mask).mean(axis=0)).tolist() if count else None,
        }
    centers, areas = trace(labels == 3, affine)
    adjacent = [centers[native_k + 1] - center for native_k, center in centers.items() if native_k + 1 in centers]
    normal = affine[:3, 2] / np.linalg.norm(affine[:3, 2])
    first, last = (min(centers), max(centers)) if centers else (None, None)
    qc['urethra_trace'] = {
        'occupied_slice_count': len(centers), 'first_k': first, 'last_k': last,
        'internal_missing_slices': last - first + 1 - len(centers) if centers else 0,
        'adjacent_segment_length_mm': sum((float(np.linalg.norm(delta)) for delta in adjacent), 0.0),
        'max_adjacent_center_offset_mm': max((float(np.linalg.norm(delta - np.dot(delta, normal) * normal))
                                             for delta in adjacent), default=None),
        'mean_area_mm2': float(np.mean(list(areas.values()))) if areas else None,
        'median_area_mm2': float(np.median(list(areas.values()))) if areas else None,
    }
    counts = (labels == 3).sum(axis=(0, 1))
    trace_rows = [(native_k, int(count), areas.get(native_k, 0.0),
                   *(centers[native_k].tolist() if native_k in centers else [None] * 3))
                  for native_k, count in enumerate(counts)]
    return rows, trace_rows, qc


def tree_equal(expected, actual):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and list(expected) == list(actual) and all(
            tree_equal(value, actual[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            tree_equal(left, right) for left, right in zip(expected, actual, strict=True))
    if type(expected) is float:
        return type(actual) in (int, float) and np.isfinite(actual) and abs(expected - actual) <= 0.001
    return type(expected) is type(actual) and expected == actual


def check_csv(path, columns, rows):
    try:
        actual = list(csv.reader(io.StringIO(read_text(path), newline=''), strict=True))
    except csv.Error as error:
        raise CandidateError(f'{path.name}: malformed CSV') from error
    require(len(actual) == len(rows) + 1 and tuple(actual[0]) == columns, f'{path.name}: header/row count')
    for record, expected in zip(actual[1:], rows, strict=True):
        require(len(record) == len(columns), f'{path.name}: row width')
        for column, value, wanted in zip(columns, record, expected, strict=True):
            if type(wanted) is int:
                require(re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',
                                     value.strip()) is not None, f'{path.name}: nonnumeric {column}')
                try:
                    number = Decimal(value)
                except InvalidOperation as error:
                    raise CandidateError(f'{path.name}: nonnumeric {column}') from error
                require(number.is_finite() and number == wanted, f'{path.name}: {column}')
            elif type(wanted) is float:
                try:
                    number = float(value)
                except ValueError as error:
                    raise CandidateError(f'{path.name}: nonnumeric {column}') from error
                tolerance = 0.01 if column == 'mean_t2_au' else 0.001
                require(np.isfinite(number) and abs(number - wanted) <= tolerance, f'{path.name}: {column}')
            else:
                require(value == ('' if wanted is None else str(wanted)), f'{path.name}: {column}')


def check_reports(folder, labels, source):
    rows, trace_rows, qc = reports(labels, source)
    check_csv(folder / 'measurements.csv', COLS, rows)
    check_csv(folder / 'urethra_trace.csv', TRACE_COLS, trace_rows)
    require(tree_equal(qc, read_json(folder / 'qc_report.json')), 'QC schema, order, type or numerical mismatch')


def provenance(manifest, method):
    return {'task_id': manifest['task_id'], 'revision': manifest['revision'], 'case': manifest['case'],
            'software': 'ITK-SNAP', 'software_version': '4.4.0', 'build': '20250909',
            'mri_sha256': manifest['mri_sha256'], 'initial_labels_sha256': manifest['initial_labels_sha256'],
            'method': method, 'transforms': []}


def check_provenance(folder, manifest):
    actual = read_json(folder / 'provenance.json')
    require(isinstance(actual, dict), 'Provenance must be an object')
    method = actual.get('method')
    require(isinstance(method, str) and bool(method.strip()), 'Nonempty method required')
    require(tree_equal(provenance(manifest, method), actual), 'Provenance schema, identity, software, hashes or transforms')


def boundary(mask, affine):
    surface = mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1))
    return nib.affines.apply_affine(affine, np.argwhere(surface))


def coverage(left, right, affine):
    if not left.any() or not right.any():
        return 0.0
    left_points, right_points = boundary(left, affine), boundary(right, affine)
    tolerance = 2.2 + ROUND_OFF
    hits = int((cKDTree(left_points).query(right_points)[0] <= tolerance).sum())
    hits += int((cKDTree(right_points).query(left_points)[0] <= tolerance).sum())
    return hits / (len(left_points) + len(right_points))


def band(value, full, half):
    return 1.0 if value >= full else 0.5 if value >= half else 0.0


def corridor_sections(mask, affine):
    plane = affine[:3, :2]
    cell_area = float(np.linalg.norm(np.cross(plane[:, 0], plane[:, 1])))
    tolerance = float(np.linalg.norm(plane, axis=0).max())
    grid = np.moveaxis(np.indices(mask.shape[:2]), 0, -1)
    sections = {}
    for native_k in np.flatnonzero(mask.any(axis=(0, 1))):
        section = mask[:, :, native_k]
        positions = np.argwhere(section)
        center = positions.mean(axis=0)
        radius = float(np.sqrt(len(positions) * cell_area / np.pi))
        distances = np.linalg.norm((grid - center) @ plane.T, axis=-1)
        components = int(ndimage.label(section, structure=np.ones((3, 3)))[1])
        holes = int((ndimage.binary_fill_holes(section) & ~section).sum())
        missing_core = int(((distances < radius - tolerance - ROUND_OFF) & ~section).sum())
        outside_rim = int(((distances > radius + tolerance + ROUND_OFF) & section).sum())
        sections[int(native_k)] = {
            'components_8': components, 'hole_voxels': holes,
            'equivalent_radius_mm': radius, 'boundary_tolerance_mm': tolerance,
            'missing_core_voxels': missing_core, 'outside_rim_voxels': outside_rim,
            'valid_disk': components == 1 and holes == 0 and missing_core == 0 and outside_rim == 0,
        }
    return sections


def corridor_shape_score(sections, reference_indices):
    indices = sorted(set(reference_indices) | set(sections))
    valid = sum(sections.get(native_k, {}).get('valid_disk', False) for native_k in indices)
    fraction = valid / len(indices) if indices else 0.0
    return band(fraction, 0.85, 0.70), {
        'indices': indices, 'valid_slice_count': valid, 'valid_slice_fraction': fraction,
        'slices': sections,
    }


def corridor_extent_audit(mask, affine, target):
    indices = sorted(target)
    nominal_area = float(np.pi * 3.0 ** 2)
    voxel_edge = float(np.linalg.norm(affine[:3, :2], axis=0).max())
    envelope_radius = 3.0 * np.sqrt(1.40) + 3.5 + voxel_edge
    cell_area = float(np.linalg.norm(np.cross(affine[:3, 0], affine[:3, 1])))
    slice_step = abs(float(np.linalg.det(affine[:3, :3]))) / cell_area
    levels = {}
    excess_area = 0.0
    gross_levels = []
    for native_k in np.flatnonzero(mask.any(axis=(0, 1))):
        native_k = int(native_k)
        if native_k in target:
            expected = target[native_k]
        else:
            anchor = indices[0] if native_k < indices[0] else indices[-1]
            neighbor = indices[1] if native_k < indices[0] else indices[-2]
            expected = target[anchor] + (native_k - anchor) * (target[neighbor] - target[anchor]) / (neighbor - anchor)
        positions = np.argwhere(mask[:, :, native_k])
        physical = nib.affines.apply_affine(affine, np.column_stack((positions, np.full(len(positions), native_k))))
        outside_count = int((np.linalg.norm(physical - expected, axis=1) > envelope_radius + ROUND_OFF).sum())
        area = len(positions) * cell_area
        outside_area = outside_count * cell_area
        excess_area += outside_area + max(0.0, area - outside_area - 1.40 * nominal_area)
        gross = area > 2.0 * nominal_area + ROUND_OFF or outside_area > 0.25 * nominal_area + ROUND_OFF
        if gross:
            gross_levels.append(native_k)
        levels[native_k] = {'area_mm2': area, 'expected_center_ras_mm': expected.tolist(),
                            'outside_envelope_area_mm2': outside_area, 'gross_error': gross}
    excess_volume = excess_area * slice_step
    limit = nominal_area * slice_step
    return {
        'nominal_area_mm2': nominal_area, 'envelope_radius_mm': float(envelope_radius),
        'per_slice_area_limit_mm2': 2.0 * nominal_area,
        'per_slice_outside_area_limit_mm2': 0.25 * nominal_area,
        'excess_volume_mm3': excess_volume, 'excess_volume_limit_mm3': limit,
        'gross_error_indices': gross_levels, 'slices': levels,
        'score_cap': 0.0 if gross_levels or excess_volume > limit + ROUND_OFF else 1.0,
    }


def trajectory_scores(target, actual, ref_areas, actual_areas, affine):
    distances = {native_k: float(np.linalg.norm(actual[native_k] - center)) if native_k in actual else None
                 for native_k, center in target.items()}

    def recall(indices, radius):
        return sum(distances[int(native_k)] is not None and distances[int(native_k)] <= radius + ROUND_OFF
                   for native_k in indices) / len(indices)

    scores, metrics = {}, {'center_distances_mm': distances, 'thirds': {}}
    for name, indices in zip(('apical', 'midgland', 'basal'), np.array_split(sorted(target), 3), strict=True):
        tight, broad = recall(indices, 2.5), recall(indices, 3.5)
        scores[name + '_trajectory'] = 1.0 if tight >= 0.85 else 0.5 if broad >= 0.66 else 0.0
        metrics['thirds'][name] = {'indices': indices.tolist(), 'within_2p5': tight, 'within_3p5': broad}
    all_recall = recall(target, 3.5)
    metrics['path_recall_3p5'] = all_recall
    for name, select in (('apical', min), ('basal', max)):
        delta = abs(select(actual) - select(target)) if actual else None
        scores[name + '_endpoint'] = band(-delta, -1, -2) if delta is not None and all_recall >= 0.5 else 0.0
        metrics[name + '_endpoint'] = {'reference_k': select(target), 'candidate_k': select(actual) if actual else None,
                                      'error_steps': delta,
                                      'error_mm': delta * float(np.linalg.norm(affine[:3, 2])) if delta is not None else None}
    errors = {native_k: abs(actual_areas[native_k] - area) / area if native_k in actual_areas else None
              for native_k, area in ref_areas.items()}
    tight = sum(value is not None and value <= 0.25 + ROUND_OFF for value in errors.values()) / len(errors)
    broad = sum(value is not None and value <= 0.40 + ROUND_OFF for value in errors.values()) / len(errors)
    scores['urethra_area_consistency'] = (1.0 if tight >= 0.85 else 0.5 if broad >= 0.70 else 0.0) if all_recall >= 0.5 else 0.0
    metrics['area'] = {'relative_errors': errors, 'within_25pct': tight, 'within_40pct': broad}
    return scores, metrics


def anatomy(reference, candidate, affine, sections=None):
    scores, metrics = {}, {'zones': {}}
    for code, name, full, half in ((1, NAMES[0], 0.87, 0.76), (2, NAMES[1], 0.90, 0.80)):
        left, right = reference == code, candidate == code
        dice = 2 * int((left & right).sum()) / (int(left.sum()) + int(right.sum()))
        boundary_coverage = coverage(left, right, affine)
        scores[name + '_dice'] = band(dice, full, half) if right.any() else 0.0
        scores[name + '_coverage'] = band(boundary_coverage, 0.90, 0.78)
        metrics['zones'][name] = {'dice': dice, 'boundary_coverage': boundary_coverage}
    target, ref_areas = trace(reference == 3, affine)
    actual, actual_areas = trace(candidate == 3, affine)
    trajectory, trajectory_metrics = trajectory_scores(target, actual, ref_areas, actual_areas, affine)
    if sections is None:
        sections = corridor_sections(candidate == 3, affine)
    shape_score, shape_metrics = corridor_shape_score(sections, target)
    shape_metrics['area_only_score'] = trajectory['urethra_area_consistency']
    shape_metrics['score_cap'] = shape_score
    extent_metrics = corridor_extent_audit(candidate == 3, affine, target)
    trajectory['urethra_area_consistency'] = min(trajectory['urethra_area_consistency'], shape_score,
                                               extent_metrics['score_cap'])
    trajectory_metrics['corridor_shape'] = shape_metrics
    trajectory_metrics['corridor_extent'] = extent_metrics
    scores.update(trajectory)
    metrics.update(trajectory_metrics)
    return scores, metrics


def select_reader(readers):
    return max(readers, key=lambda name: (readers[name]['accepted'], readers[name]['total_points'], name == 'R1'))


def evaluate(folder, source, manifest, references, delivery_checks):
    result = {'scores': {name: 0.0 for name in WEIGHTS}, 'gate': None, 'readers': {}, 'product_accepted': False}
    try:
        collect(folder)
        labels = load_labels(folder / 'final_labels.nii.gz', source)
        require(bool(labels.any()), 'Legal blank labelmap')
    except CandidateError as error:
        result['gate'] = str(error)
        return result
    complete = set(np.unique(labels)) >= {1, 2, 3}
    delivery, failures = {}, {}
    for name, check in delivery_checks.items():
        try:
            check(folder, labels)
            delivery[name] = 1.0
        except CandidateError as error:
            delivery[name] = 0.0
            failures[name] = str(error)
    delivery_points = sum(WEIGHTS[name] * score for name, score in delivery.items())
    sections = corridor_sections(labels == 3, source.affine)
    for name, reference in references.items():
        scores, metrics = anatomy(reference, labels, source.affine, sections)
        professional_points = sum(WEIGHTS[key] * score for key, score in scores.items())
        total = professional_points + delivery_points
        result['readers'][name] = {'scores': scores, 'metrics': metrics, 'professional_points': professional_points,
                                   'total_points': total,
                                   'accepted': bool(complete and not failures and total >= 85 and all(value > 0 for value in scores.values()))}
    chosen = select_reader(result['readers'])
    result.update(scores={**result['readers'][chosen]['scores'], **delivery}, chosen_reader=chosen,
                  product_accepted=result['readers'][chosen]['accepted'], all_classes=bool(complete),
                  delivery_failures=failures, delivery_points=delivery_points)
    return result
