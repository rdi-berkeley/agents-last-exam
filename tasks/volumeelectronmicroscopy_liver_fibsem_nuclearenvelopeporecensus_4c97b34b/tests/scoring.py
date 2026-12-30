import csv
from contextlib import contextmanager
import gzip
import json
from pathlib import PurePosixPath
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np
from scipy import ndimage
from scipy.optimize import linear_sum_assignment

from vem_core import (
    AFFINE_MM, AFFINE_TOL_MM, CONVENTION, DATASET, FIELDS, FILES, TASK_ID,
    VERSION, VOXEL_NM, area_faces, boundary, canonical_pores,
    census_membership, split_exchange,
)

WEIGHTS = {
    'envelope_foreground': 20, 'envelope_surface': 13,
    'pore_instance_detection': 20, 'matched_pore_geometry': 12,
    'pore_census_assignment': 6, 'pore_density': 4, 'mrb_scene': 6,
    'seg_nrrd': 4, 'nifti': 3, 'markups_exchange': 3,
    'embedded_markups': 1, 'mrb_table': 2, 'csv': 3, 'qc': 2, 'provenance': 1,
}


class CandidateContentError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise CandidateContentError(message)


@contextmanager
def decoding_errors(*exceptions):
    try:
        yield
    except exceptions as error:
        raise CandidateContentError(f'{type(error).__name__}: {error}') from error


def checked(operation):
    try:
        return bool(operation()), ''
    except CandidateContentError as error:
        return False, f'{type(error).__name__}: {error}'


def inventory(path):
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return False, 'Output directory absent'
    if not stat.S_ISDIR(mode):
        return False, 'Output directory absent or linked'
    entries = list(path.iterdir())
    if {entry.name for entry in entries} != set(FILES):
        return False, 'Expected exactly the seven contracted output files'
    for entry in entries:
        info = entry.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            return False, f'Not a nonempty ordinary single-link file: {entry.name}'
    return True, 'Exact seven-file inventory'


@contextmanager
def scene_archive(path):
    with decoding_errors(zipfile.BadZipFile, ET.ParseError, zlib.error), zipfile.ZipFile(path) as archive:
        # Resolve relative paths logically, but keep the exact ZIP entries for reads.
        members = {}
        seen = set()
        for item in archive.infolist():
            name = item.orig_filename
            require(not any(character in name for character in ('\\', ':', '\x00')), 'Invalid archive path')
            member = PurePosixPath(name)
            require(not member.is_absolute() and '..' not in member.parts, 'Unsafe archive path')
            key = str(member).casefold()
            require(key not in seen, 'Duplicate paths')
            seen.add(key)
            mode = item.external_attr >> 16
            require(not stat.S_ISLNK(mode), 'Linked archive entry')
            require(stat.S_IFMT(mode) in (0, stat.S_IFREG, stat.S_IFDIR), 'Nonordinary archive entry')
            require(not item.flag_bits & 1, 'Encrypted archive entry')
            if not item.is_dir() and not stat.S_ISDIR(mode):
                require(member.parts, 'Empty archive path')
                members[member] = item

        def read(member):
            require(member in members, f"Missing embedded member: {member}")
            with decoding_errors(KeyError):
                return archive.read(members[member])

        scenes = [member for member in members if member.name.lower().endswith('.mrml')]
        require(len(scenes) == 1, 'Expected one embedded scene')
        scene = scenes[0]
        root = ET.fromstring(read(scene))
        for element in root.iter():
            for key, value in element.attrib.items():
                if not value or not key.lower().startswith(('filename', 'uri')):
                    continue
                storage = PurePosixPath(value)
                require(not storage.is_absolute() and '\\' not in value and ':' not in value, 'External storage path')
                require('..' not in storage.parts, 'Unsafe storage path')
                require(scene.parent / storage in members, f'Missing embedded storage: {value}')
        yield scene, root, read


def archive_safe(path):
    with scene_archive(path):
        return True


def read_target(path, shape=(200, 200, 200)):
    with decoding_errors(gzip.BadGzipFile, EOFError, zlib.error), gzip.open(path, 'rb') as stream:
        header = stream.read(352)
        require(len(header) == 352, 'Incomplete NIfTI header')
        require(struct.unpack_from('<i', header)[0] == 348 and header[344:348] == b'n+1\0', 'Expected NIfTI-1')
        dimensions = struct.unpack_from('<8h', header, 40)
        require(dimensions[0] == 3 and tuple(dimensions[1:4][::-1]) == tuple(shape), 'Wrong grid')
        require(struct.unpack_from('<2h', header, 70) == (512, 16), 'Expected uint16')
        require(header[123] & 7 == 2, 'Expected mm')
        offset, slope, intercept = struct.unpack_from('<3f', header, 108)
        require(np.isfinite(offset) and offset >= 352 and offset == int(offset), 'Invalid data offset')
        require(not np.isinf(slope) and not np.isinf(intercept), 'Infinite scaling')
        require(slope == 0 or np.isnan(slope) or (slope == 1 and intercept == 0), 'Expected unscaled labels')
        require(all(code > 0 for code in struct.unpack_from('<2h', header, 252)), 'Expected qform and sform')
        sform = np.array(struct.unpack_from('<12f', header, 280)).reshape(3, 4)
        require(np.allclose(sform, AFFINE_MM[:3], atol=AFFINE_TOL_MM, rtol=0), 'Wrong sform')
        qfac, spacing_x, spacing_y, spacing_z = struct.unpack_from('<4f', header, 76)
        require(qfac in (-1, 0, 1) and min(spacing_x, spacing_y, spacing_z) > 0, 'Invalid spacing')
        quat_x, quat_y, quat_z, origin_x, origin_y, origin_z = struct.unpack_from('<6f', header, 256)
        quat_square = quat_x**2 + quat_y**2 + quat_z**2
        require(np.isfinite(quat_square) and quat_square <= 1 + 1e-7, 'Invalid quaternion')
        quat_w = np.sqrt(max(0, 1 - quat_square))
        rotation = np.array([
            [1-2*(quat_y**2+quat_z**2), 2*(quat_x*quat_y-quat_z*quat_w), 2*(quat_x*quat_z+quat_y*quat_w)],
            [2*(quat_x*quat_y+quat_z*quat_w), 1-2*(quat_x**2+quat_z**2), 2*(quat_y*quat_z-quat_x*quat_w)],
            [2*(quat_x*quat_z-quat_y*quat_w), 2*(quat_y*quat_z+quat_x*quat_w), 1-2*(quat_x**2+quat_y**2)],
        ])
        qform = np.eye(4)
        qform[:3, :3] = rotation @ np.diag([spacing_x, spacing_y, spacing_z * (-1 if qfac < 0 else 1)])
        qform[:3, 3] = [origin_x, origin_y, origin_z]
        require(np.allclose(qform, AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0), 'Wrong qform')
        stream.seek(int(offset))
        length = 2 * int(np.prod(shape))
        data = stream.read(length + 1)
        require(len(data) == length, 'Incorrect payload length')
    labels = np.frombuffer(data, dtype='<u2').reshape(shape)
    envelope, pores = split_exchange(labels)
    require(envelope.any() and pores.any(), 'Both target families must be nonempty')
    require(np.array_equal(pores, canonical_pores(pores)), 'Noncanonical instance codes')
    return labels


def ramp(value, minimum, maximum):
    return float(np.clip((value - minimum) / (maximum - minimum), 0, 1))


def surface_agreement(candidate, reference):
    count = int(candidate.sum()) + int(reference.sum())
    if not candidate.any() or not reference.any():
        return float(count == 0)
    hits = np.count_nonzero(ndimage.binary_dilation(reference, structure=ndimage.generate_binary_structure(3, 1)) & candidate)
    hits += np.count_nonzero(ndimage.binary_dilation(candidate, structure=ndimage.generate_binary_structure(3, 1)) & reference)
    return float(hits / count)


def pore_geometry(pores):
    result = []
    for ordinal, bounds in enumerate(ndimage.find_objects(pores), 1):
        coordinates = np.argwhere(pores[bounds] == ordinal)
        center = coordinates.mean(axis=0) + np.array([span.start for span in bounds])
        result.append((center, census_membership(bounds, pores.shape, center[2])))
    return result


def match_pores(candidate, reference, candidate_geometry, reference_geometry):
    candidate_count, reference_count = len(candidate_geometry), len(reference_geometry)
    joint = np.bincount(
        (reference.astype(np.int64) * (candidate_count + 1) + candidate).ravel(),
        minlength=(reference_count + 1) * (candidate_count + 1),
    ).reshape(reference_count + 1, candidate_count + 1)
    intersections = joint[1:, 1:]
    unions = joint[1:, :].sum(1)[:, None] + joint[:, 1:].sum(0)[None, :] - intersections
    overlaps = intersections / unions
    reference_centers = np.array([item[0] for item in reference_geometry]) * VOXEL_NM
    candidate_centers = np.array([item[0] for item in candidate_geometry]) * VOXEL_NM
    distances = np.linalg.norm(reference_centers[:, None, :] - candidate_centers[None, :, :], axis=2)
    legal = (overlaps >= .35) & (distances <= 24)
    reward = np.where(legal, min(candidate_count, reference_count) + 1 + overlaps, 0)
    rows, columns = linear_sum_assignment(reward, maximize=True)
    return [
        {'reference_id': int(row + 1), 'candidate_id': int(column + 1),
         'iou': float(overlaps[row, column]), 'distance_nm': float(distances[row, column]),
         'census_correct': reference_geometry[row][1] == candidate_geometry[column][1]}
        for row, column in zip(rows, columns) if legal[row, column]
    ]


def density(labels, geometry):
    area = area_faces(labels > 0) * .5 * .008**2
    included = sum(metadata[0] == 'included' for _, metadata in geometry)
    return included / area if area else None


def score_professional(labels, reference):
    envelope, pores = split_exchange(labels)
    reference_envelope, reference_pores = split_exchange(reference)
    dice = 2 * np.count_nonzero(envelope & reference_envelope) / (int(envelope.sum()) + int(reference_envelope.sum()))
    surface = surface_agreement(boundary(envelope), boundary(reference_envelope))
    geometry, reference_geometry = pore_geometry(pores), pore_geometry(reference_pores)
    matches = match_pores(pores, reference_pores, geometry, reference_geometry)
    denominator = max(len(geometry), len(reference_geometry))
    detection = 2 * len(matches) / (len(geometry) + len(reference_geometry))
    candidate_density = density(labels, geometry)
    reference_density = density(reference, reference_geometry)
    assert reference_density and reference_density > 0, 'Invalid frozen reference density'
    error = abs(candidate_density / reference_density - 1) if candidate_density is not None else None
    scores = {
        'envelope_foreground': ramp(dice, .65, .94),
        'envelope_surface': ramp(surface, .72, .97),
        'pore_instance_detection': detection,
        'matched_pore_geometry': sum(item['iou'] for item in matches) / denominator,
        'pore_census_assignment': sum(item['census_correct'] for item in matches) / denominator,
        'pore_density': 1 - ramp(error, .15, .55) if error is not None else 0,
    }
    return scores, {
        'envelope_dice': float(dice), 'surface_agreement_8nm': surface,
        'pore_f1': detection, 'matches': matches, 'candidate_count': len(geometry),
        'reference_count': len(reference_geometry), 'candidate_density': candidate_density,
        'reference_density': reference_density, 'relative_density_error': error,
    }


def parse_json(text):
    def object_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise CandidateContentError('Duplicate JSON keys')
        return result

    def invalid_constant(value):
        raise CandidateContentError(f'Nonfinite JSON constant {value}')

    with decoding_errors(UnicodeDecodeError, json.JSONDecodeError):
        return json.loads(text, object_pairs_hook=object_pairs, parse_constant=invalid_constant)


def read_json(path):
    with decoding_errors(UnicodeDecodeError):
        return parse_json(path.read_text(encoding='utf-8'))


def read_csv(path):
    with decoding_errors(UnicodeDecodeError, csv.Error), path.open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream)
        actual = list(reader)
    return tuple(reader.fieldnames or ()), actual


def decimal_integer(value):
    with decoding_errors(ValueError):
        return int(value)


def csv_valid(path, expected_rows):
    fields, actual = read_csv(path)
    if fields != FIELDS or len(actual) != len(expected_rows):
        return False
    numeric = {'volume_um3': (9, 5e-10), 'mean_stored_intensity': (6, 5e-7),
               'centroid_x_nm': (3, 5e-4), 'centroid_y_nm': (3, 5e-4), 'centroid_z_nm': (3, 5e-4)}
    for row, expected in zip(actual, expected_rows):
        if set(row) != set(FIELDS) or not all(isinstance(value, str) for value in row.values()):
            return False
        for key in FIELDS:
            if key in numeric:
                decimals, tolerance = numeric[key]
                if not re.fullmatch(r'[+-]?\d+\.\d{' + str(decimals) + '}', row[key]):
                    return False
                if not np.isclose(float(row[key]), float(expected[key]), atol=tolerance, rtol=0):
                    return False
            elif key in ('instance_id', 'voxel_count', 'components_26') and expected[key]:
                if not re.fullmatch(r'\d+', row[key]) or decimal_integer(row[key]) != int(expected[key]):
                    return False
            elif row[key] != expected[key]:
                return False
    return True


def qc_valid(actual, expected):
    if not isinstance(actual, dict) or list(actual) != list(expected):
        return False
    for key, value in expected.items():
        if isinstance(value, int) and type(actual[key]) is not int:
            return False
        if isinstance(value, list) and (not isinstance(actual[key], list) or any(type(part) is not int for part in actual[key])):
            return False
        if isinstance(value, float) and (type(actual[key]) not in (int, float) or not np.isfinite(actual[key])):
            return False
        if actual[key] != value:
            return False
    return True


def provenance_valid(data, hashes, runtime):
    keys = ['schema_version', 'task_id', 'revision', 'dataset', 'crop', 'software',
            'input_sha256', 'methods', 'resampling', 'coordinate_convention']
    if not isinstance(data, dict) or list(data) != keys:
        return False
    software = data['software']
    revisions = {runtime['revision']}
    if runtime['revision'] in ('34645', '4e21c19'):
        revisions.update(('34645', '4e21c19'))
    return (
        type(data['schema_version']) is int and data['schema_version'] == 1
        and data['task_id'] == TASK_ID and data['revision'] == VERSION
        and data['dataset'] in (DATASET, f'CellMap 2024 {DATASET}') and data['crop'] == 'crop342'
        and data['input_sha256'] == hashes and isinstance(software, dict)
        and set(software) == {'name', 'version', 'revision', 'python'}
        and all(isinstance(value, str) for value in software.values())
        and software['name'] == '3D Slicer' and software['version'] == runtime['version']
        and software['revision'] in revisions and software['python'] == runtime['python']
        and isinstance(data['methods'], list) and len(data['methods']) > 0
        and all(isinstance(method, str) and method.strip() for method in data['methods'])
        and data['resampling'] == 'none' and data['coordinate_convention'] == CONVENTION
    )


def pore_label_matches(label, ordinal):
    return bool(isinstance(label, str) and re.fullmatch(r'P\d{4,}', label) and decimal_integer(label[1:]) == ordinal)
