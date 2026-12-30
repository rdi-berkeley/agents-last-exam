import csv
import gzip
import hashlib
import json
import math
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import PurePosixPath

import nibabel as nib
import numpy as np
from scipy import ndimage

from content import CandidateError, NATIVE_CHECKS, attempt, require, validate_native_report


FILES = ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'interface_audit.json',
         'measurements.csv', 'qc_report.json', 'provenance.json')
FIELDS = ('segment', 'label', 'voxel_count', 'volume_um3', 'mean_stored_intensity',
          'components_26', 'largest_component_fraction', 'face_contacts')
AUDIT_FIELDS = ('direction', 'membrane_faces', 'background_faces', 'crop_faces')
DIRECTIONS = ('X-', 'X+', 'Y-', 'Y+', 'Z-', 'Z+')
CLASSES = ((1, 'GolgiMembrane'), (2, 'GolgiLumen'))
AFFINE = np.diag([4e-6, 4e-6, 4e-6, 1.0])
TOLERANCE = 5e-10
WEIGHTS = {
    'membrane_foreground': 18, 'lumen_foreground': 19,
    'directional_membrane_contact': 22, 'directional_background_exposure': 8,
    'lumen_volume_fraction': 4, 'membrane_contact_area': 4,
    'mrb_scene': 6, 'seg_nrrd': 4, 'nifti': 3, 'audit_exchange': 3,
    'embedded_audit': 1, 'mrb_table': 2, 'csv': 3, 'qc': 2, 'provenance': 1,
}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_json(path):
    def reject_constant(value):
        raise CandidateError('Nonfinite JSON: ' + value)

    def unique_pairs(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise CandidateError('Duplicate JSON key: ' + name)
            result[name] = value
        return result

    try:
        return json.loads(path.read_text(encoding='utf-8'), parse_constant=reject_constant,
                          object_pairs_hook=unique_pairs)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise CandidateError(f'Invalid UTF-8 JSON: {error}') from error


def inventory(directory):
    try:
        mode = directory.lstat().st_mode
    except FileNotFoundError:
        return False, 'Output directory absent'
    if not stat.S_ISDIR(mode):
        return False, 'Output directory absent or linked'
    entries = list(directory.iterdir())
    if {entry.name for entry in entries} != set(FILES):
        return False, 'Expected exactly seven deliverables: ' + repr(sorted(entry.name for entry in entries))
    for entry in entries:
        information = entry.lstat()
        if not stat.S_ISREG(information.st_mode) or information.st_nlink != 1 or not information.st_size:
            return False, 'Not a nonempty ordinary unlinked file: ' + entry.name
    return True, 'Exact seven-file inventory'


def read_labels(path, shape=(200, 200, 200)):
    try:
        return decode_labels(path, shape)
    except (gzip.BadGzipFile, EOFError, zlib.error, nib.spatialimages.HeaderDataError) as error:
        raise CandidateError(f'Invalid NIfTI encoding: {error}') from error


def decode_labels(path, shape):
    with path.open('rb') as stream:
        require(stream.read(2) == b'\x1f\x8b', 'NIfTI must be gzip-compressed')
    with gzip.open(path, 'rb') as stream:
        header_bytes = stream.read(352)
        require(len(header_bytes) == 352, 'Incomplete NIfTI header')
        require(struct.unpack_from('<i', header_bytes)[0] == 348, 'Expected little-endian NIfTI-1')
        require(header_bytes[344:348] == b'n+1\0', 'Expected single-file NIfTI')
        header = nib.Nifti1Header(header_bytes[:348], endianness='<', check=False)
        require(int(header['dim'][0]) == 3 and tuple(header['dim'][1:4][::-1]) == tuple(shape), 'Wrong dimensions')
        require(int(header['datatype']) == 512 and int(header['bitpix']) == 16, 'Expected uint16')
        require(int(header['xyzt_units']) & 7 == 2, 'Expected mm units')
        slope, intercept = struct.unpack_from('<2f', header_bytes, 112)
        require(slope == 0 or math.isnan(slope) or (slope == 1 and intercept == 0), 'Labels must be unscaled')
        require(int(header['qform_code']) > 0 and int(header['sform_code']) > 0, 'Both forms must be enabled')
        try:
            affines = (header.get_qform(), header.get_sform())
        except ValueError as error:
            raise CandidateError(f'Invalid NIfTI affine encoding: {error}') from error
        for affine in affines:
            require(np.isfinite(affine).all() and np.allclose(affine, AFFINE, atol=TOLERANCE, rtol=0), 'Wrong affine')
        offset = float(header['vox_offset'])
        require(math.isfinite(offset) and offset >= 352 and offset == int(offset), 'Bad data offset')
        stream.seek(int(offset))
        expected_size = int(np.prod(shape)) * 2
        payload = stream.read(expected_size + 1)
        require(len(payload) == expected_size, 'Wrong NIfTI payload length')
    labels = np.frombuffer(payload, dtype='<u2').reshape(shape)
    require(labels.max() <= 2 and np.any(labels == 1) and np.any(labels == 2), 'Unknown label or missing compartment')
    return labels


def read_raw(path):
    with path.open('rb') as stream:
        header = bytearray()
        while not header.endswith(b'\n\n'):
            character = stream.read(1)
            if not character or len(header) > 65536:
                raise RuntimeError('Protected raw NRRD header invalid')
            header.extend(character)
        payload = gzip.decompress(stream.read())
    return np.frombuffer(payload, dtype=np.uint8).reshape((200, 200, 200))


def oriented_faces(labels):
    for axis in (2, 1, 0):
        for step in (-1, 1):
            sources = [slice(None)] * 3
            neighbors = [slice(None)] * 3
            sources[axis] = slice(1, None) if step < 0 else slice(None, -1)
            neighbors[axis] = slice(None, -1) if step < 0 else slice(1, None)
            lumen = labels[tuple(sources)] == 2
            adjacent = labels[tuple(neighbors)]
            edge = np.take(labels, 0 if step < 0 else -1, axis=axis) == 2
            yield lumen & (adjacent == 1), lumen & (adjacent == 0), edge


def measurements(labels, raw):
    rows = []
    voxel_volume = abs(float(np.linalg.det(AFFINE[:3, :3]))) * 1e9
    for code, name in CLASSES:
        mask = labels == code
        count = int(mask.sum())
        component_labels, component_count = ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))
        largest = int(np.bincount(component_labels.ravel())[1:].max())
        contacts = []
        for axis in (2, 1, 0):
            for index in (0, -1):
                contacts.append(bool(np.take(mask, index, axis=axis).any()))
        rows.append(dict(zip(FIELDS, (
            name, str(code), str(count), f'{count * voxel_volume:.9f}',
            f'{float(raw[mask].mean()):.6f}', str(component_count), f'{largest / count:.9f}',
            '|'.join(direction for direction, touched in zip(DIRECTIONS, contacts) if touched),
        ))))
    audit_rows = [dict(zip(AUDIT_FIELDS, (direction, *(int(mask.sum()) for mask in masks))))
                  for direction, masks in zip(DIRECTIONS, oriented_faces(labels))]
    audit = {'schema_version': 1, 'face_area_um2': 0.000016, 'directions': audit_rows}
    membrane, lumen = (int(row['voxel_count']) for row in rows)
    totals = [sum(row[key] for row in audit_rows) for key in AUDIT_FIELDS[1:]]
    qc = {
        'schema_version': 1, 'voxel_spacing_nm_xyz': [4, 4, 4], 'roi_shape_xyz': list(labels.shape[::-1]),
        'membrane_voxels': membrane, 'lumen_voxels': lumen,
        'lumen_volume_fraction': round(lumen / (membrane + lumen), 9),
        'luminal_faces_to_membrane': totals[0], 'luminal_faces_to_background': totals[1],
        'luminal_faces_at_crop': totals[2], 'membrane_contact_area_um2': round(totals[0] * 0.000016, 9),
    }
    return rows, audit, qc


def ramp(value, minimum, maximum):
    return min(1.0, max(0.0, (value - minimum) / (maximum - minimum)))


def dice_counts(intersection, candidate, reference):
    return 2 * intersection / (candidate + reference) if candidate + reference else 1.0


def background_score(intersection, candidate, reference, reference_boundary):
    if reference:
        return ramp(dice_counts(intersection, candidate, reference), .25, .75)
    return 1 - ramp(candidate / max(1, reference_boundary), .001, .05)


def professional_scores(labels, reference):
    voxel_dice = []
    for code, name in CLASSES:
        candidate_mask, target_mask = labels == code, reference == code
        voxel_dice.append(dice_counts(int(np.count_nonzero(candidate_mask & target_mask)),
                                      int(candidate_mask.sum()), int(target_mask.sum())))
    face_counts = [[0, 0, 0], [0, 0, 0]]
    for candidate_faces, reference_faces in zip(oriented_faces(labels), oriented_faces(reference)):
        for category in (0, 1):
            candidate_mask, target_mask = candidate_faces[category], reference_faces[category]
            face_counts[category][0] += int(np.count_nonzero(candidate_mask & target_mask))
            face_counts[category][1] += int(candidate_mask.sum())
            face_counts[category][2] += int(target_mask.sum())
    contact, background = (dice_counts(*counts) for counts in face_counts)
    fraction = int(np.count_nonzero(labels == 2)) / int(np.count_nonzero(labels))
    reference_fraction = int(np.count_nonzero(reference == 2)) / int(np.count_nonzero(reference))
    fraction_error = abs(fraction - reference_fraction)
    candidate_area, reference_area = face_counts[0][1:]
    area_error = abs(candidate_area / reference_area - 1) if reference_area else float(candidate_area != 0)
    scores = {
        'membrane_foreground': ramp(voxel_dice[0], .40, .85),
        'lumen_foreground': ramp(voxel_dice[1], .40, .85),
        'directional_membrane_contact': ramp(contact, .35, .80),
        'directional_background_exposure': background_score(*face_counts[1], sum(counts[2] for counts in face_counts)),
        'lumen_volume_fraction': 1 - ramp(fraction_error, .03, .20),
        'membrane_contact_area': 1 - ramp(area_error, .10, .40),
    }
    metrics = dict(zip(('membrane_dice', 'lumen_dice', 'contact_face_dice', 'background_face_dice',
                        'lumen_fraction_error', 'contact_area_relative_error'),
                       (*voxel_dice, contact, background, fraction_error, area_error)))
    metrics['background_exposure_fraction'] = face_counts[1][1] / max(1, sum(counts[2] for counts in face_counts))
    return scores, metrics


def typed_equal(actual, expected):
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and list(actual) == list(expected)
                and all(typed_equal(actual[key], expected[key]) for key in expected))
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            typed_equal(candidate, target) for candidate, target in zip(actual, expected))
    if isinstance(expected, float):
        return type(actual) in (int, float) and math.isfinite(actual) and actual == expected
    return type(actual) is type(expected) and actual == expected


def audit_valid(actual, expected):
    if not isinstance(actual, dict) or list(actual) != list(expected):
        return False
    area = actual['face_area_um2']
    return (type(area) in (int, float) and math.isfinite(area)
            and abs(area - expected['face_area_um2']) <= 5e-10
            and type(actual['schema_version']) is int and actual['schema_version'] == 1
            and typed_equal(actual['directions'], expected['directions']))


def csv_valid(path, expected):
    try:
        with path.open(encoding='utf-8', newline='') as stream:
            reader = csv.DictReader(stream)
            actual = list(reader)
    except (UnicodeDecodeError, csv.Error) as error:
        raise CandidateError(f'Invalid UTF-8 CSV: {error}') from error
    if tuple(reader.fieldnames or ()) != FIELDS or len(actual) != 2:
        return False
    tolerances = {'volume_um3': 5e-10, 'mean_stored_intensity': 5e-7, 'largest_component_fraction': 5e-10}
    for candidate, target in zip(actual, expected):
        if set(candidate) != set(FIELDS):
            return False
        for field in FIELDS:
            if field in tolerances:
                if candidate[field] is None:
                    return False
                try:
                    number = float(candidate[field])
                except ValueError:
                    return False
                if not math.isfinite(number) or abs(number - float(target[field])) > tolerances[field] + 1e-15:
                    return False
            elif candidate[field] != target[field]:
                return False
    return True


def provenance_valid(actual, manifest):
    keys = ('schema_version', 'task_id', 'revision', 'dataset', 'crop', 'software',
            'input_sha256', 'methods', 'resampling', 'coordinate_convention')
    if not isinstance(actual, dict) or tuple(actual) != keys:
        return False
    software = actual['software']
    return (
        type(actual['schema_version']) is int and actual['schema_version'] == 1
        and actual['task_id'] == 'VEM-SEG-020' and actual['revision'] == 'v1'
        and actual['dataset'] in ('jrc_fly-mb-1a', 'CellMap 2024 jrc_fly-mb-1a')
        and actual['crop'] == 'crop122' and actual['input_sha256'] == manifest['input_sha256']
        and isinstance(software, dict) and set(software) == {'name', 'version', 'revision', 'python'}
        and software['name'] == '3D Slicer' and software['version'] == '5.12.4'
        and software['revision'] in ('34645', '4e21c19') and software['python'] == '3.12.10'
        and isinstance(actual['methods'], list) and bool(actual['methods'])
        and all(isinstance(method, str) and method.strip() for method in actual['methods'])
        and actual['resampling'] == 'none'
        and actual['coordinate_convention'] == 'local RAS mm; source xyz axes; first voxel center at origin'
    )


def archive_safe(path):
    try:
        return inspect_archive(path)
    except (zipfile.BadZipFile, ET.ParseError, UnicodeDecodeError, zlib.error, EOFError) as error:
        raise CandidateError(f'Invalid MRB encoding: {error}') from error


def inspect_archive(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len(set(name.casefold() for name in names)) == len(names), 'Duplicate MRB paths')
        for item in archive.infolist():
            name = item.filename
            require('\\' not in name and ':' not in name and not name.startswith('/'), 'Nonlocal MRB path')
            require('..' not in PurePosixPath(name).parts, 'MRB path traversal')
            require(not stat.S_ISLNK(item.external_attr >> 16), 'Linked MRB dependency')
            require(not item.flag_bits & 1, 'Encrypted MRB dependency')
            require(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA),
                    'Unsupported MRB compression')
        scenes = [name for name in names if name.lower().endswith('.mrml')]
        require(len(scenes) == 1, 'Expected one native scene')
        scene = PurePosixPath(scenes[0])
        for element in ET.fromstring(archive.read(str(scene))).iter():
            for key, value in element.attrib.items():
                if not value or not key.lower().startswith(('filename', 'uri')):
                    continue
                storage = PurePosixPath(value)
                require(not storage.is_absolute() and '\\' not in value and ':' not in value and '..' not in storage.parts,
                        'Nonlocal MRB dependency')
                require(str(scene.parent / storage) in names, 'Missing embedded dependency: ' + value)
    return True


def evaluate(output, assets, native_review):
    scores = dict.fromkeys(WEIGHTS, 0.0)
    details = {}
    valid, message = inventory(output)
    if not valid:
        return scores, {}, {'status': 'invalid_directory', 'reason': message}
    try:
        labels = read_labels(output / 'final_labels.nii.gz')
    except CandidateError as error:
        return scores, {}, {'status': 'invalid_target_or_grid', 'reason': str(error)}
    reference = np.load(assets / 'reference_labels.npy', allow_pickle=False)
    raw = read_raw(assets / 'em_crop.nrrd')
    manifest = read_json(assets / 'manifest.json')
    professional, metrics = professional_scores(labels, reference)
    scores.update(professional)
    rows, audit, qc = measurements(labels, raw)
    operations = {
        'csv': lambda: csv_valid(output / 'measurements.csv', rows),
        'audit_exchange': lambda: audit_valid(read_json(output / 'interface_audit.json'), audit),
        'qc': lambda: typed_equal(read_json(output / 'qc_report.json'), qc),
        'provenance': lambda: provenance_valid(read_json(output / 'provenance.json'), manifest),
    }
    for name, operation in operations.items():
        passed, details[name] = attempt(operation)
        scores[name] = float(passed)
    safe, details['archive'] = attempt(lambda: archive_safe(output / 'scene.mrb'))
    native = validate_native_report(native_review(output, safe, rows, audit))
    for name in NATIVE_CHECKS:
        scores[name] = float(native[name])
        details[name] = 'Passed' if native[name] else native['errors'][name]
    scores['mrb_table'] *= scores['csv']
    total = sum(WEIGHTS[name] * value for name, value in scores.items())
    metrics['points'] = total
    metrics['product_accepted'] = int(
        total >= 85 and metrics['membrane_dice'] >= .72 and metrics['lumen_dice'] >= .72
        and metrics['contact_face_dice'] >= .65
        and all(scores[name] == 1 for name in ('mrb_scene', 'seg_nrrd', 'nifti', 'audit_exchange', 'embedded_audit'))
    )
    details['status'] = 'scored'
    details['artifact_sha256'] = {name: digest(output / name) for name in FILES}
    return scores, metrics, details
