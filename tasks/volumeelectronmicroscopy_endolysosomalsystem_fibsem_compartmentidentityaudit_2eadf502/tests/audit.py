import csv
import gzip
import hashlib
import json
import math
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from itertools import combinations
from pathlib import Path, PurePosixPath

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

SHAPE = (400, 400, 400)
AFFINE = np.diag([2e-6, 2e-6, 2e-6, 1.0])
ATOL = 2e-10
CLASSES = {1: 'Endosome', 2: 'Lysosome', 3: 'Vesicle'}
FILES = ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv',
         'instance_census.csv', 'qc_report.json', 'provenance.json')
MEAS_HEADER = ('class_id', 'class_name', 'voxel_count', 'volume_um3', 'volume_ml',
               'mean_stored_intensity', 'complete_instances', 'censored_instances')
CENSUS_HEADER = ('label_value', 'segment_name', 'class_id', 'class_name', 'voxel_count',
                 'volume_um3', 'centroid_x_nm', 'centroid_y_nm', 'centroid_z_nm',
                 'components_26', 'boundary_faces', 'status')
TOLERANCES = {'volume_um3': 5.1e-13, 'volume_ml': 5e-24, 'mean_stored_intensity': 5.1e-7,
              'centroid_x_nm': 5.1e-7, 'centroid_y_nm': 5.1e-7, 'centroid_z_nm': 5.1e-7}
IDENTITY = {'schema_version': 1, 'task_id': 'VEM-SEG-027', 'revision': 'v4',
            'dataset': 'jrc_cos7-1a', 'crop': 'crop234'}
CONVENTION = 'local RAS mm; source XYZ axes; first voxel center at origin'
STRUCTURE6 = ndimage.generate_binary_structure(3, 1)


class CandidateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CandidateError(message)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(path):
    if not path.exists():
        raise CandidateError('Missing output directory')
    require(not path.is_symlink() and path.is_dir(), 'Output must be an ordinary directory')
    entries = {entry.name: entry.lstat() for entry in path.iterdir()}
    require(set(entries) == set(FILES), 'Expected exactly seven output files: ' + str(sorted(entries)))
    for name, info in entries.items():
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0,
                'Not an ordinary nonempty unlinked file: ' + name)
    return {name: info.st_size for name, info in entries.items()}


def read_labels(path, shape=SHAPE):
    try:
        with gzip.open(path, 'rb') as stream:
            header = stream.read(352)
            require(len(header) == 352, 'Truncated NIfTI header')
            require(struct.unpack_from('<i', header)[0] == 348 and header[344:348] == b'n+1\0',
                    'Expected little-endian single-file NIfTI-1')
            dimensions = struct.unpack_from('<8h', header, 40)
            require(dimensions[0] == 3 and tuple(dimensions[1:4][::-1]) == tuple(shape), 'Wrong shape')
            require(struct.unpack_from('<2h', header, 70) == (512, 16), 'Expected uint16')
            require(header[123] & 7 == 2, 'Spatial units must be mm')
            offset, slope, intercept = struct.unpack_from('<3f', header, 108)
            require(math.isfinite(offset) and offset >= 352 and offset == int(offset), 'Invalid data offset')
            require(slope == 0 or math.isnan(slope) or (slope == 1 and intercept == 0), 'Nonidentity scaling')
            require(all(code > 0 for code in struct.unpack_from('<2h', header, 252)), 'Both forms must be enabled')
            sform = np.array(struct.unpack_from('<12f', header, 280)).reshape(3, 4)
            require(np.allclose(sform, AFFINE[:3], rtol=0, atol=ATOL), 'Wrong sform')
            pixdim = np.array(struct.unpack_from('<4f', header, 76))
            quaternion = np.array(struct.unpack_from('<3f', header, 256))
            origin = np.array(struct.unpack_from('<3f', header, 268))
            require(np.isfinite(pixdim).all() and np.isfinite(quaternion).all() and np.isfinite(origin).all(),
                    'Nonfinite qform')
            require(np.all(pixdim[1:] > 0), 'Nonpositive spacing')
            norm = float(quaternion @ quaternion)
            require(norm <= 1 + 1e-7, 'Invalid quaternion')
            if norm > 1:
                quaternion /= math.sqrt(norm)
                norm = 1
            scalar = math.sqrt(1 - norm)
            first, second, third = quaternion
            rotation = np.array([
                [1-2*(second*second+third*third), 2*(first*second-scalar*third), 2*(first*third+scalar*second)],
                [2*(first*second+scalar*third), 1-2*(first*first+third*third), 2*(second*third-scalar*first)],
                [2*(first*third-scalar*second), 2*(second*third+scalar*first), 1-2*(first*first+second*second)]])
            spacing = pixdim[1:].copy()
            spacing[2] *= -1 if pixdim[0] < 0 else 1
            qform = np.column_stack((rotation @ np.diag(spacing), origin))
            require(np.allclose(qform, AFFINE[:3], rtol=0, atol=ATOL), 'Wrong qform')
            remaining = int(offset) - 352
            while remaining:
                block = stream.read(min(remaining, 1024 * 1024))
                require(bool(block), 'Truncated extensions')
                remaining -= len(block)
            expected_bytes = 2 * math.prod(shape)
            payload = stream.read(expected_bytes + 1)
            require(len(payload) == expected_bytes, 'Wrong payload length')
    except (gzip.BadGzipFile, EOFError, struct.error, zlib.error) as error:
        raise CandidateError('Invalid compressed NIfTI') from error
    labels = np.frombuffer(payload, dtype='<u2').reshape(shape)
    label_counts(labels)
    return labels


def label_counts(labels):
    counts = np.bincount(labels.ravel(), minlength=4000)
    require(len(counts) <= 4000, 'Illegal instance code')
    require(not counts[1:1001].any() and not counts[2000] and not counts[3000], 'Illegal instance code')
    identifiers = np.flatnonzero(counts[1:]) + 1
    require(len(identifiers) > 0, 'No observed instances')
    return identifiers, counts


def read_raw(path):
    with path.open('rb') as stream:
        header = []
        while True:
            line = stream.readline()
            if line in (b'\n', b'\r\n'):
                break
            if not line:
                raise RuntimeError('Protected source NRRD is truncated')
            header.append(line)
        text = b''.join(header).decode('ascii')
        if 'encoding: gzip' not in text or 'type: unsigned char' not in text:
            raise RuntimeError('Unexpected protected source encoding')
        payload = gzip.decompress(stream.read())
    return np.frombuffer(payload, dtype=np.uint8).reshape(SHAPE)


def object_data(labels, raw=None):
    identifiers, counts = label_counts(labels)
    boxes = ndimage.find_objects(labels, max_label=3999)
    rows = []
    surfaces = {}
    groups = {class_id: {'complete': 0, 'censored': 0, 'voxels': 0, 'sum': 0} for class_id in CLASSES}
    for code in identifiers:
        code = int(code)
        class_id = code // 1000
        box = boxes[code - 1]
        mask = labels[box] == code
        count = int(counts[code])
        starts = np.array([axis.start for axis in box])
        faces = [name + sign for axis, name in ((2, 'X'), (1, 'Y'), (0, 'Z'))
                 for sign, touched in (('-', box[axis].start == 0), ('+', box[axis].stop == labels.shape[axis])) if touched]
        status = 'censored' if faces else 'complete'
        centroid = ((np.array(ndimage.center_of_mass(mask)) + starts) * 2)[::-1]
        components = int(ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))[1])
        rows.append([code, segment_name(code), class_id, CLASSES[class_id], count, count * 8e-9,
                     *centroid.tolist(), components, '|'.join(faces), status])
        groups[class_id][status] += 1
        groups[class_id]['voxels'] += count
        if raw is not None:
            groups[class_id]['sum'] += int(raw[box][mask].sum(dtype=np.uint64))
        surfaces[code] = (np.argwhere(mask & ~ndimage.binary_erosion(mask, structure=STRUCTURE6)) + starts).astype(np.int16)
    measurements = []
    for class_id, group in groups.items():
        count = group['voxels']
        measurements.append([class_id, CLASSES[class_id], count, count * 8e-9, count * 8e-21,
                             group['sum'] / count if count else '', group['complete'], group['censored']])
    pairs = near_pairs(surfaces)
    closest = min(pairs, key=lambda pair: (pairs[pair], pair)) if pairs else None
    qc = {**IDENTITY, 'shape_xyz': list(labels.shape[::-1]), 'spacing_nm_xyz': [2.0, 2.0, 2.0],
          'class_counts': [{'class_id': class_id, 'complete': group['complete'], 'censored': group['censored']}
                           for class_id, group in groups.items()],
          'closest_other_class': {'label_a': closest[0], 'label_b': closest[1], 'distance_nm': round(pairs[closest], 6)}
          if closest else None}
    return {'ids': identifiers, 'counts': counts, 'measurements': measurements, 'census': rows, 'qc': qc, 'pairs': pairs}


def near_pairs(surfaces):
    bounds = {code: (points.min(axis=0), points.max(axis=0)) for code, points in surfaces.items()}
    trees = {}
    result = {}
    for first, second in combinations(sorted(surfaces), 2):
        if first // 1000 == second // 1000:
            continue
        low_first, high_first = bounds[first]
        low_second, high_second = bounds[second]
        lower_gap = np.maximum(np.maximum(low_first - high_second, low_second - high_first), 0).astype(np.int32)
        if int(lower_gap @ lower_gap) > 400:
            continue
        if second not in trees:
            trees[second] = cKDTree(surfaces[second])
        minimum = math.inf
        for start in range(0, len(surfaces[first]), 65536):
            distances = trees[second].query(surfaces[first][start:start + 65536], distance_upper_bound=20.0000001)[0]
            minimum = min(minimum, float(distances.min()))
        if minimum <= 20:
            result[first, second] = minimum * 2
    return result


def segment_name(code):
    return f'{CLASSES[code // 1000]}_{code % 1000:03d}'


def csv_valid(path, header, expected):
    try:
        with path.open(encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            require(tuple(next(reader, [])) == header, 'Wrong CSV header')
            for target in expected:
                row = next(reader, [])
                require(len(row) == len(header), 'Wrong CSV row length')
                for key, value, wanted in zip(header, row, target):
                    if key in TOLERANCES and wanted != '':
                        require(re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', value) is not None,
                                'Invalid numeric serialization ' + key)
                        number = float(value)
                        require(math.isfinite(number) and abs(number - wanted) <= TOLERANCES[key], 'Wrong numeric ' + key)
                    elif isinstance(wanted, int):
                        require(value.strip() == value and value.isascii() and value.isdecimal() and int(value) == wanted,
                                'Wrong integral ' + key)
                    else:
                        require(value == wanted, 'Wrong categorical ' + key)
            require(next(reader, None) is None, 'Extra CSV rows')
        return True
    except (ValueError, UnicodeError, csv.Error):
        return False


def strict_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'Duplicate JSON key')
            result[key] = value
        return result

    def nonfinite(value):
        raise CandidateError('Nonfinite JSON value ' + value)

    try:
        return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique, parse_constant=nonfinite)
    except (ValueError, UnicodeError) as error:
        raise CandidateError('Malformed JSON') from error


def same_json(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and set(actual) == set(expected) and all(same_json(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(same_json(value, target) for value, target in zip(actual, expected))
    if isinstance(expected, float):
        return type(actual) in (int, float) and math.isfinite(actual) and actual == expected
    return type(actual) is type(expected) and actual == expected


def provenance_valid(data, hashes, runtime):
    if not isinstance(data, dict):
        return False
    supplied_hashes = data.get('input_sha256')
    if not isinstance(supplied_hashes, dict) or set(supplied_hashes) != set(hashes):
        return False
    if any(not isinstance(value, str) or value.lower() != hashes[name] for name, value in supplied_hashes.items()):
        return False
    expected = {**IDENTITY, 'input_sha256': supplied_hashes, 'software': runtime,
                'resampling': 'none', 'coordinate_convention': CONVENTION, 'methods': data.get('methods')}
    methods = data.get('methods')
    return same_json(data, expected) and isinstance(methods, list) and bool(methods) and all(isinstance(value, str) and value.strip() for value in methods)


def archive_safe(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            require(len({name.casefold() for name in names}) == len(names), 'Duplicate MRB entry')
            for entry in archive.infolist():
                name = entry.filename
                require(not ('\\' in name or ':' in name or name.startswith('/') or '..' in PurePosixPath(name).parts), 'Unsafe MRB path')
                require(not stat.S_ISLNK(entry.external_attr >> 16), 'Linked MRB entry')
            require(archive.testzip() is None, 'Corrupt MRB member')
            scenes = [name for name in names if name.lower().endswith('.mrml')]
            require(len(scenes) == 1, 'Expected one embedded scene')
            scene = PurePosixPath(scenes[0])
            for element in ET.fromstring(archive.read(str(scene))).iter():
                for key, value in element.attrib.items():
                    if not value or not key.lower().startswith(('filename', 'uri')):
                        continue
                    storage = PurePosixPath(value)
                    require(not storage.is_absolute() and '\\' not in value and ':' not in value and '..' not in storage.parts,
                            'External scene dependency')
                    require(str(scene.parent / storage) in names, 'Missing embedded dependency')
        return True
    except (CandidateError, zipfile.BadZipFile, ET.ParseError, UnicodeError, zlib.error, NotImplementedError):
        return False
    except RuntimeError as error:
        if 'encrypted' in str(error).lower() or 'password' in str(error).lower():
            return False
        raise
