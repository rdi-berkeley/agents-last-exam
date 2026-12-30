import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib

import nibabel as nib
import numpy as np
import nrrd
from scipy import ndimage
from scipy.optimize import linear_sum_assignment

FILES = ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv',
         'fiber_sector_audit.csv', 'qc_report.json', 'provenance.json')
FIELDS = ('fiber_id', 'axon_pixels', 'inner_tongue_pixels', 'myelin_pixels',
          'axon_area_um2', 'inner_tongue_area_um2', 'inner_cylinder_area_um2',
          'myelin_area_um2', 'fiber_area_um2', 'axon_g_ratio', 'inner_cylinder_g_ratio',
          'equivalent_myelin_thickness_um', 'mean_axon_intensity',
          'mean_inner_tongue_intensity', 'mean_myelin_intensity', 'guard_touching')
SECTOR_FIELDS = ('fiber_id', 'sector_deg', 'axon_pixels', 'inner_tongue_pixels',
                 'myelin_pixels', 'inner_cylinder_g_ratio')
ROLES = ('Axon', 'InnerTongue', 'Myelin')
AFFINE = np.diag([0.0000086, 0.0000086, 0.001, 1.0])
TOL = 5e-10
SHAPE = (1, 384, 384)
AREA = 0.0086 ** 2
GUARD = 6
TASK = 'VEM-SEG-022'
CROP = 'P03A_Frame2_roi0_x689_y49'
DATASET = 'AxonPath v1 OpticNerve_Mus_TEM_000'
CONVENTION = 'local RAS mm; source xy axes; singleton z nominal; first pixel center at origin'
WEIGHTS = dict(axon_region=6, inner_tongue_region=17, compact_myelin_region=6,
               complete_fiber_detection=6, nested_identity=12, local_tongue_distribution=15,
               axon_g_ratio=4, inner_cylinder_g_ratio=5, compact_myelin_thickness=4,
               mrb_scene=6, seg_nrrd=4, nifti=3, csv=3, mrb_table=2, qc=2,
               sector_csv=3, embedded_sectors=1, provenance=1)


class InvalidCandidate(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidCandidate(message)


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(directory):
    if not directory.exists():
        raise InvalidCandidate('Output directory is absent')
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode), 'Output must be an ordinary directory')
    entries = {entry.name: entry for entry in directory.iterdir()}
    require(set(entries) == set(FILES), f'Incorrect output inventory: {sorted(entries)}')
    for name, entry in entries.items():
        info = entry.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0,
                f'Not a nonempty ordinary unlinked file: {name}')
    return {name: entry.stat().st_size for name, entry in entries.items()}


def read_labels(path):
    try:
        with gzip.open(path, 'rb') as stream:
            header_bytes = stream.read(352)
            require(len(header_bytes) == 352, 'Truncated NIfTI header')
            require(struct.unpack_from('<i', header_bytes)[0] == 348 and
                    header_bytes[344:348] == b'n+1\0', 'Require little-endian single-file NIfTI-1')
            header = nib.Nifti1Header(header_bytes[:348], endianness='<', check=False)
            require(tuple(int(value) for value in header['dim'][:4]) == (3, 384, 384, 1), 'Wrong dimensions')
            require(int(header['datatype']) == 512 and int(header['bitpix']) == 16, 'Require uint16 labels')
            require(int(header['xyzt_units']) & 7 == 2, 'Spatial units must be mm')
            require(float(header['scl_slope']) in (0.0, 1.0) and float(header['scl_inter']) == 0,
                    'Labels must not be scaled')
            require(int(header['qform_code']) > 0 and int(header['sform_code']) > 0, 'Both forms must be enabled')
            try:
                forms = (header.get_qform(), header.get_sform())
            except ValueError as error:
                raise InvalidCandidate(f'Invalid affine encoding: {error}') from error
            for form in forms:
                require(np.isfinite(form).all() and np.allclose(form, AFFINE, atol=TOL, rtol=0), 'Wrong affine')
            offset = float(header['vox_offset'])
            require(math.isfinite(offset) and offset >= 352 and offset.is_integer(), 'Invalid data offset')
            stream.seek(int(offset))
            payload = stream.read(2 * int(np.prod(SHAPE)) + 1)
            require(len(payload) == 2 * int(np.prod(SHAPE)), 'Wrong NIfTI payload length')
            labels = np.frombuffer(payload, dtype='<u2').reshape(SHAPE).copy()
    except (gzip.BadGzipFile, EOFError, zlib.error, struct.error, nib.spatialimages.HeaderDataError) as error:
        raise InvalidCandidate(f'Unreadable NIfTI: {error}') from error
    validate_labels(labels)
    return labels


def validate_labels(labels):
    require(labels.shape == SHAPE and labels.dtype == np.uint16, 'Wrong label array')
    identifiers = (labels.astype(np.int32) + 2) // 3
    values, first = np.unique(identifiers, return_index=True)
    positive = values > 0
    values, first = values[positive], first[positive]
    require(len(values) > 0 and np.array_equal(values[np.argsort(first)], np.arange(1, len(values) + 1)),
            'Fibers must be consecutive in first occupied y,x order')
    present = set(np.unique(labels))
    require(all(3 * number - 2 in present and 3 * number in present for number in values),
            'Every fiber requires axon and compact myelin')


def load_source(source):
    case = json.loads((source / 'manifest.json').read_text())
    for name, expected in case['input_sha256'].items():
        if sha256(source / name) != expected:
            raise RuntimeError(f'Trusted input hash mismatch: {name}')
    raw_xyz, header = nrrd.read(str(source / 'em_crop.nrrd'))
    raw = raw_xyz.transpose(2, 1, 0)
    if raw.shape != SHAPE or raw.dtype != np.uint8:
        raise RuntimeError('Trusted raw volume has invalid shape/type')
    return raw, case


def records(labels, raw=None):
    identifiers = (labels.astype(np.int32) + 2) // 3
    result = []
    for number, bounds in enumerate(ndimage.find_objects(identifiers), 1):
        region = labels[bounds]
        masks = [region == 3 * number - 2 + role for role in range(3)]
        counts = np.array([np.count_nonzero(mask) for mask in masks], dtype=np.int64)
        areas = counts * AREA
        total = float(areas.sum())
        inner = float(areas[0] + areas[1])
        metrics = [math.sqrt(areas[0] / total), math.sqrt(inner / total),
                   (math.sqrt(total) - math.sqrt(inner)) / math.sqrt(math.pi)]
        coords = [np.nonzero(mask) for mask in masks]
        center_y = float(coords[0][1].mean())
        center_x = float(coords[0][2].mean())
        sectors = np.zeros((12, 3), dtype=np.int64)
        for role, (_, ys, xs) in enumerate(coords):
            angles = np.degrees(np.arctan2(ys - center_y, xs - center_x)) % 360
            bins = np.floor(angles / 30 + 1e-10).astype(int) % 12
            sectors[:, role] = np.bincount(bins, minlength=12)
        touching = any(bounds[axis].start < GUARD or bounds[axis].stop > SHAPE[axis] - GUARD
                       for axis in (1, 2))
        means = [float(raw[bounds][mask].mean()) if mask.any() else None for mask in masks] if raw is not None else None
        result.append(dict(number=number, counts=counts.tolist(), areas=areas.tolist(), total=total,
                           inner=inner, metrics=metrics, sectors=sectors, guard=touching, means=means))
    return result


def tables_and_qc(labels, raw):
    fibers = records(labels, raw)
    rows, sectors = [], []
    for fiber in fibers:
        identifier = f'F{fiber["number"]:04d}'
        axon, tongue, myelin = fiber['areas']
        numbers = [axon, tongue, fiber['inner'], myelin, fiber['total'], *fiber['metrics']]
        rows.append([identifier, *map(str, fiber['counts']), *[f'{value:.9f}' for value in numbers],
                     *['' if value is None else f'{value:.6f}' for value in fiber['means']], str(int(fiber['guard']))])
        for index, counts in enumerate(fiber['sectors']):
            total = int(counts.sum())
            ratio = f'{math.sqrt((int(counts[0]) + int(counts[1])) / total):.9f}' if total else ''
            sectors.append([identifier, str(index * 30), *map(str, counts), ratio])
    medians = np.median([fiber['metrics'] for fiber in fibers], axis=0)
    counts = np.sum([fiber['counts'] for fiber in fibers], axis=0)
    qc = dict(schema_version=1, roi_shape_xyz=[384, 384, 1], pixel_size_nm_xy=[8.6, 8.6], guard_pixels=6,
              fiber_count=len(fibers), guard_touching_fiber_count=sum(fiber['guard'] for fiber in fibers),
              missing_inner_tongue_count=sum(fiber['counts'][1] == 0 for fiber in fibers),
              median_axon_g_ratio=round(float(medians[0]), 9), median_inner_cylinder_g_ratio=round(float(medians[1]), 9),
              median_equivalent_myelin_thickness_um=round(float(medians[2]), 9),
              total_axon_pixels=int(counts[0]), total_inner_tongue_pixels=int(counts[1]), total_myelin_pixels=int(counts[2]))
    return rows, sectors, qc


def read_csv(path):
    try:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            return list(csv.reader(stream, strict=True))
    except (UnicodeError, csv.Error) as error:
        raise InvalidCandidate(f'Malformed CSV: {error}') from error


def check_csv(path, expected, fields):
    actual = read_csv(path)
    require(actual and actual[0] == list(fields) and len(actual) == len(expected) + 1, 'Wrong CSV header/row count')
    integer_fields = {'fiber_id', 'sector_deg', 'axon_pixels', 'inner_tongue_pixels', 'myelin_pixels', 'guard_touching'}
    for row_index, (row, wanted) in enumerate(zip(actual[1:], expected)):
        require(len(row) == len(fields), f'Wrong field count in row {row_index}')
        for field, value, target in zip(fields, row, wanted):
            if field == 'fiber_id':
                require(re.fullmatch(r'F[0-9]{4,}', value) is not None and value[1:].lstrip('0') == target[1:].lstrip('0'),
                        f'Wrong fiber identity at row {row_index}')
            elif field in integer_fields and field != 'guard_touching':
                require(re.fullmatch(r'[0-9]+', value) is not None and (value.lstrip('0') or '0') == target,
                        f'Wrong integer {field} at row {row_index}')
            elif field in integer_fields or target == '':
                require(value == target, f'Wrong {field} at row {row_index}')
            else:
                precision = 6 if field.startswith('mean_') else 9
                require(re.fullmatch(r'-?[0-9]+\.[0-9]{' + str(precision) + '}', value) is not None,
                        f'Wrong decimal serialization: {field}')
                require(math.isfinite(float(value)) and abs(float(value) - float(target)) <= 0.5 * 10 ** (-precision) + 1e-14,
                        f'Wrong {field} at row {row_index}')
    return actual


def read_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, f'Duplicate JSON key: {key}')
            result[key] = value
        return result

    def constant(value):
        raise InvalidCandidate('Nonfinite JSON value: ' + value)

    try:
        return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InvalidCandidate(f'Malformed JSON: {error}') from error


def equivalent_json(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and set(actual) == set(expected) and all(
            equivalent_json(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            equivalent_json(left, right) for left, right in zip(actual, expected))
    if type(expected) is int:
        return type(actual) is int and actual == expected
    if type(expected) is float:
        return type(actual) in (int, float) and math.isfinite(actual) and abs(actual - expected) <= 5e-10
    return type(actual) is type(expected) and actual == expected


def check_provenance(path, case):
    actual = read_json(path)
    expected = dict(schema_version=1, task_id=TASK, revision='v2', dataset=DATASET, crop=CROP,
                    software={}, input_sha256=case['input_sha256'], methods=[], resampling='none',
                    coordinate_convention=CONVENTION)
    require(isinstance(actual, dict) and set(actual) == set(expected), 'Wrong provenance schema')
    for key in set(expected) - {'software', 'methods'}:
        require(equivalent_json(actual[key], expected[key]), f'Wrong provenance {key}')
    software = actual['software']
    require(isinstance(software, dict) and set(software) == {'name', 'version', 'revision', 'python'}, 'Wrong software schema')
    require(software['name'] == '3D Slicer' and software['version'] == '5.12.4'
            and software['revision'] in ('34645', '4e21c19') and software['python'] == '3.12.10', 'Wrong software metadata')
    methods = actual['methods']
    require(isinstance(methods, list) and methods and all(isinstance(item, str) and item.strip() for item in methods),
            'Methods must be nonempty factual strings')
    return actual


def nrrd_content_readable(payload):
    stream = io.BytesIO(payload)
    try:
        header = nrrd.read_header(stream)
        for field in ('type', 'dimension', 'sizes', 'encoding'):
            require(field in header, f'Missing NRRD field: {field}')
        if 'data file' in header or 'datafile' in header:
            return True
        if header.get('encoding') not in ('raw', 'gzip', 'gz', 'bzip2', 'bz2', 'ASCII', 'ascii', 'text', 'txt'):
            return True
        nrrd.read_data(header, stream, index_order='C')
    except nrrd.NRRDError as error:
        if str(error).startswith('Unsupported NRRD file version'):
            return True
        raise InvalidCandidate(f'Malformed NRRD content: {error}') from error
    except (UnicodeError, ValueError, EOFError, zlib.error) as error:
        raise InvalidCandidate(f'Malformed in-memory NRRD content: {error}') from error
    except OSError as error:
        if header.get('encoding') in ('bzip2', 'bz2') and str(error) == 'Invalid data stream':
            raise InvalidCandidate(f'Malformed in-memory bzip2 content: {error}') from error
        raise
    return True


def segmentation_readable(path):
    payload = Path(path).read_bytes()
    return nrrd_content_readable(payload)


def archive_safe(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            require(len({name.casefold() for name in names}) == len(names), 'Duplicate archive names')
            for item in archive.infolist():
                name = item.filename
                require(not item.flag_bits & 1, 'Encrypted MRB dependencies cannot be reopened')
                require(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA),
                        'Unsupported MRB compression')
                require(not ('\\' in name or ':' in name or name.startswith('/') or '..' in PurePosixPath(name).parts),
                        'Unsafe MRB path')
                require(not stat.S_ISLNK(item.external_attr >> 16), 'MRB dependency is linked')
            scenes = [name for name in names if name.lower().endswith('.mrml')]
            require(len(scenes) == 1, 'MRB must contain one scene')
            scene_path = PurePosixPath(scenes[0])
            scene = ET.fromstring(archive.read(str(scene_path)))
            dependencies = set()
            for element in scene.iter():
                for key, value in element.attrib.items():
                    if not value or not key.lower().startswith(('filename', 'uri')):
                        continue
                    relative = PurePosixPath(value)
                    require(not relative.is_absolute() and '\\' not in value and ':' not in value
                            and '..' not in relative.parts, 'External scene storage')
                    dependency = str(scene_path.parent / relative)
                    require(dependency in names, f'Missing embedded dependency: {value}')
                    dependencies.add(dependency)
            require(archive.testzip() is None, 'Damaged MRB data')
            for dependency in sorted(dependencies):
                if dependency.lower().endswith(('.nrrd', '.nhdr')):
                    nrrd_content_readable(archive.read(dependency))
    except (zipfile.BadZipFile, ET.ParseError, UnicodeError, EOFError, zlib.error) as error:
        raise InvalidCandidate(f'Malformed MRB: {error}') from error
    return True


def dice(left, right):
    denominator = int(np.count_nonzero(left)) + int(np.count_nonzero(right))
    return 2 * int(np.count_nonzero(left & right)) / denominator if denominator else 1.0


def ramp(value, lower, upper):
    return float(np.clip((value - lower) / (upper - lower), 0, 1))


def professional(labels, reference):
    candidate = records(labels)
    target = records(reference)
    candidate_ids = (labels.astype(np.int32) + 2) // 3
    target_ids = (reference.astype(np.int32) + 2) // 3
    candidate_roles = np.where(labels, (labels.astype(np.int32) - 1) % 3 + 1, 0)
    target_roles = np.where(reference, (reference.astype(np.int32) - 1) % 3 + 1, 0)
    similarities = [dice(candidate_roles == role, target_roles == role) for role in (1, 2, 3)]
    candidate_count, target_count = len(candidate), len(target)
    denominator = max(candidate_count, target_count)
    joint = np.bincount((target_ids * (candidate_count + 1) + candidate_ids).ravel(),
                        minlength=(target_count + 1) * (candidate_count + 1)).reshape(target_count + 1, candidate_count + 1)
    intersections = joint[1:, 1:]
    iou = intersections / (joint[1:, :].sum(axis=1)[:, None] + joint[:, 1:].sum(axis=0)[None, :] - intersections)
    legal = (iou >= 0.35) & np.array([not fiber['guard'] for fiber in candidate])[None, :]
    target_indices, candidate_indices = linear_sum_assignment(np.where(legal, denominator + 1 + iou, 0), maximize=True)
    matches = []
    for target_index, candidate_index in zip(target_indices, candidate_indices):
        if not legal[target_index, candidate_index]:
            continue
        target_mask, candidate_mask = target_ids == target_index + 1, candidate_ids == candidate_index + 1
        inner_dice = dice(target_mask & (target_roles != 3), candidate_mask & (candidate_roles != 3))
        tongue_dice = dice(target_mask & (target_roles == 2), candidate_mask & (candidate_roles == 2))
        myelin_dice = dice(target_mask & (target_roles == 3), candidate_mask & (candidate_roles == 3))
        target_fiber, candidate_fiber = target[target_index], candidate[candidate_index]
        target_tongue, candidate_tongue = target_fiber['sectors'][:, 1], candidate_fiber['sectors'][:, 1]
        tongue_total = int(target_tongue.sum() + candidate_tongue.sum())
        overlap = 2 * int(np.minimum(target_tongue, candidate_tongue).sum()) / tongue_total if tongue_total else 1.0
        matches.append(dict(target=int(target_index + 1), candidate=int(candidate_index + 1), iou=float(iou[target_index, candidate_index]),
                            inner_dice=inner_dice, tongue_dice=tongue_dice, myelin_dice=myelin_dice,
                            # Reuse the product's compact-myelin Dice floor per matched sheath.
                            # All reference sheaths retain >0.83 Dice after one-pixel erosion.
                            nested=inner_dice >= 0.72 and tongue_dice >= 0.35 and myelin_dice >= 0.78,
                            tongue_overlap=overlap, errors=[abs(left - right) for left, right in
                            zip(target_fiber['metrics'], candidate_fiber['metrics'])]))
    nested = [match for match in matches if match['nested']]
    scores = dict(axon_region=ramp(similarities[0], .50, .92), inner_tongue_region=ramp(similarities[1], .35, .85),
                  compact_myelin_region=ramp(similarities[2], .50, .92),
                  complete_fiber_detection=2 * len(matches) / (candidate_count + target_count),
                  nested_identity=len(nested) / denominator,
                  local_tongue_distribution=sum(ramp(match['tongue_overlap'], .35, .90) for match in nested) / denominator)
    for index, (name, full, zero) in enumerate((('axon_g_ratio', .020, .10), ('inner_cylinder_g_ratio', .020, .10),
                                               ('compact_myelin_thickness', .012, .090))):
        scores[name] = sum(1 - ramp(match['errors'][index], full, zero) for match in nested) / denominator
    metrics = dict(axon_dice=similarities[0], inner_tongue_dice=similarities[1], myelin_dice=similarities[2],
                   fiber_instance_f1=scores['complete_fiber_detection'], nested_match_fraction=scores['nested_identity'],
                   candidate_guard_touching=sum(fiber['guard'] for fiber in candidate), candidate_fiber_count=candidate_count,
                   reference_fiber_count=target_count, matches=matches)
    return scores, metrics


def capture_check(action):
    try:
        return True, action(), ''
    except InvalidCandidate as error:
        return False, None, str(error)
