import csv
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import json
import math
import re
from pathlib import Path, PurePosixPath
import stat
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np

from access_core import (
    AFFINE, CASE, COMPONENTS, CONVENTION, FINAL_FILES, INPUT_FILES,
    MEASUREMENTS, ORIGIN_MM, PITCH_MM, REVISION, SHAPE, TASK_ID, TOL_MM,
)


class InvalidCandidate(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidCandidate(message)


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(directory):
    directory = Path(directory)
    report = {'missing': [], 'unexpected': [], 'invalid': [], 'entries': {}}
    if not directory.exists():
        report['missing'] = list(FINAL_FILES)
        return report
    if not directory.is_dir() or directory.is_symlink():
        report['invalid'].append('output is not an ordinary directory')
        return report
    for entry in sorted(directory.iterdir()):
        info = entry.lstat()
        report['entries'][entry.name] = {'bytes': info.st_size, 'regular': stat.S_ISREG(info.st_mode)}
        if entry.name not in FINAL_FILES:
            report['unexpected'].append(entry.name)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            report['invalid'].append(entry.name)
    report['missing'] = [name for name in FINAL_FILES if name not in report['entries']]
    return report


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'Duplicate JSON key: ' + key)
        result[key] = value
    return result


def inventory_summary(report):
    return {
        'entry_count': len(report['entries']), 'missing': report['missing'],
        'unexpected_count': len(report['unexpected']), 'invalid_count': len(report['invalid']),
        'unexpected_examples': [name[:256] for name in report['unexpected'][:16]],
        'invalid_examples': [name[:256] for name in report['invalid'][:16]],
        'required_entries': {name: report['entries'][name] for name in FINAL_FILES if name in report['entries']},
    }


def invalid_constant(value):
    raise InvalidCandidate('Nonfinite JSON token: ' + value)


def load_json(path):
    try:
        text = Path(path).read_text(encoding='utf-8')
        require(not text.startswith('\ufeff'), 'UTF-8 BOM is not permitted')
        return json.loads(text, object_pairs_hook=unique_pairs, parse_constant=invalid_constant, parse_float=Decimal)
    except (UnicodeError, ValueError, InvalidOperation) as error:
        raise InvalidCandidate('Unreadable JSON: ' + str(error)) from error


def read_csv(path, header):
    csv.field_size_limit(sys.maxsize)
    try:
        with Path(path).open(encoding='utf-8', newline='') as stream:
            rows = list(csv.reader(stream, strict=True))
    except (UnicodeError, csv.Error) as error:
        raise InvalidCandidate('Unreadable CSV: ' + str(error)) from error
    require(bool(rows) and tuple(rows[0]) == tuple(header), 'Wrong CSV header')
    require(all(len(row) == len(header) for row in rows[1:]), 'Wrong CSV record width')
    return rows[1:]


def decimal_integer(value):
    value = value.strip()
    match = re.fullmatch(r'[+-]?([0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', value)
    if match is None:
        return None
    if not any(digit in '123456789' for digit in match.group(1)):
        return 0
    try:
        numeric = Decimal(value)
    except InvalidOperation:
        return None
    if not numeric.is_finite() or numeric < 0 or numeric > math.prod(SHAPE):
        return None
    integer = int(numeric)
    return integer if numeric == integer else None


def csv_valid(actual, expected, kind):
    if len(actual) != len(expected):
        return False
    tolerances = {3: (1e-24, 1e-6), 4: (1e-5, 0)} if kind == 'measurements' else {
        position: (1e-5 if position < 10 else 1e-7, 0) for position in range(6, 12)
    }
    for found, wanted in zip(actual, expected):
        if len(found) != len(wanted):
            return False
        for position, (value, target) in enumerate(zip(found, wanted)):
            if position in tolerances and target != '':
                try:
                    numeric = float(value)
                except ValueError:
                    return False
                absolute, relative = tolerances[position]
                if not math.isfinite(numeric) or not np.isclose(numeric, float(target), atol=absolute, rtol=relative):
                    return False
            elif isinstance(target, int):
                if decimal_integer(value) != target:
                    return False
            elif kind == 'components' and position == 4 and target:
                if not re.fullmatch(r'[0-9]+(?:;[0-9]+)*', value):
                    return False
                if [decimal_integer(token) for token in value.split(';')] != [decimal_integer(token) for token in target.split(';')]:
                    return False
            elif value != str(target):
                return False
    return True


def finite_json_number(value):
    if type(value) is int:
        return True
    if type(value) is float:
        return math.isfinite(value)
    return type(value) is Decimal and value.is_finite()


def json_valid(actual, expected, key=''):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and tuple(actual) == tuple(expected) and all(
            json_valid(actual[name], value, name) for name, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            json_valid(found, wanted, key) for found, wanted in zip(actual, expected)
        )
    if type(expected) is int:
        return finite_json_number(actual) and actual == expected
    if isinstance(expected, (bool, str)) or expected is None:
        return type(actual) is type(expected) and actual == expected
    if isinstance(expected, float):
        if not finite_json_number(actual):
            return False
        try:
            numeric = float(actual)
        except OverflowError:
            return False
        return math.isfinite(numeric) and abs(numeric - expected) <= (
            TOL_MM if key == 'ras_from_ijk_mm' else 1e-7
        )
    raise TypeError('Unsupported evaluator schema type: ' + str(type(expected)))


def provenance_valid(actual, software, input_hashes):
    expected = {
        'schema_version': 1, 'task_id': TASK_ID, 'revision': REVISION, 'case': CASE,
        'software': software, 'input_sha256': input_hashes, 'methods': [],
        'coordinate_convention': CONVENTION, 'resampling': 'none',
    }
    if not isinstance(actual, dict) or tuple(actual) != tuple(expected):
        return False
    methods = actual['methods']
    if not isinstance(methods, list) or not methods or not all(isinstance(value, str) and value.strip() for value in methods):
        return False
    expected['methods'] = methods
    return json_valid(actual, expected)


def gzip_payload(path, expected_length):
    decompressor = zlib.decompressobj(wbits=31)
    result = bytearray()
    try:
        with Path(path).open('rb') as stream:
            while chunk := stream.read(1024 * 1024):
                result.extend(decompressor.decompress(chunk, expected_length + 1 - len(result)))
                require(len(result) <= expected_length, 'Oversized NIfTI payload')
                require(not decompressor.unconsumed_tail, 'Oversized compressed NIfTI payload')
                if decompressor.eof:
                    require(not decompressor.unused_data and not stream.read(1), 'NIfTI must have one gzip member')
                    break
    except zlib.error as error:
        raise InvalidCandidate('Invalid gzip data: ' + str(error)) from error
    require(decompressor.eof and len(result) == expected_length, 'Incomplete NIfTI payload')
    return result


def read_nifti(path, kind):
    dtype, datatype, bits = (np.dtype('<u2'), 512, 16) if kind == 'labels' else (np.dtype('<f4'), 16, 32)
    data = gzip_payload(path, 352 + dtype.itemsize * math.prod(SHAPE))
    require(struct.unpack_from('<i', data)[0] == 348 and data[344:348] == b'n+1\0', 'Not little-endian NIfTI-1')
    require(struct.unpack_from('<8h', data, 40) == (3, *SHAPE[::-1], 1, 1, 1, 1), 'Wrong dimensions')
    require(struct.unpack_from('<2h', data, 70) == (datatype, bits) and data[123] == 2, 'Wrong datatype or mm units')
    require(data[348:352] == bytes(4) and struct.unpack_from('<4f', data, 92) == (0., 0., 0., 0.), 'Extensions or unused pixdims')
    require(struct.unpack_from('<3f', data, 108) in ((352., 1., 0.), (352., 0., 0.)), 'Wrong offset or scaling')
    require(struct.unpack_from('<2h', data, 252) == (1, 1), 'Wrong form codes')
    for found, expected in (
        (struct.unpack_from('<4f', data, 76), (1., PITCH_MM, PITCH_MM, PITCH_MM)),
        (struct.unpack_from('<6f', data, 256), (0., 0., 0., *ORIGIN_MM)),
        (struct.unpack_from('<12f', data, 280), AFFINE[:3].ravel()),
    ):
        require(np.allclose(found, expected, atol=TOL_MM, rtol=0), 'Wrong native affine')
    array = np.frombuffer(data, dtype=dtype, offset=352).reshape(SHAPE)
    if kind == 'labels':
        require(int(array.max()) <= 3, 'Labels must be in 0..3')
    else:
        require(bool(np.isfinite(array).all()), 'Nonfinite access field')
    return array


def access_matches(actual, expected):
    if actual.shape != expected.shape or actual.dtype != np.float32:
        return False
    fixed = expected <= 0
    return np.array_equal(actual[fixed], expected[fixed]) and np.allclose(
        actual[~fixed], expected[~fixed], atol=1e-5, rtol=0,
    )


def nrrd_embedded(path):
    with Path(path).open('rb') as stream:
        require(stream.readline().startswith(b'NRRD000'), 'Not NRRD')
        while line := stream.readline():
            if not line.strip():
                return True
            key = line.split(b':', 1)[0].strip().lower()
            require(key not in (b'data file', b'datafile'), 'Detached NRRD storage')
    raise InvalidCandidate('Incomplete NRRD header')


def archive_safe(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            require(len(set(names)) == len(names), 'Duplicate MRB member names')
            for member in archive.infolist():
                name = member.filename
                require(not ('\\' in name or ':' in name or name.startswith('/') or '..' in PurePosixPath(name).parts), 'Invalid MRB member path')
                require(not stat.S_ISLNK(member.external_attr >> 16), 'Linked MRB member')
            require(archive.testzip() is None, 'Corrupt MRB member')
            scenes = [name for name in names if name.lower().endswith('.mrml')]
            require(len(scenes) == 1, 'MRB must contain one scene')
            scene = PurePosixPath(scenes[0])
            tree = ET.fromstring(archive.read(str(scene)))
            for element in tree.iter():
                for key, value in element.attrib.items():
                    if value and key.lower().startswith(('filename', 'uri')):
                        storage = PurePosixPath(value)
                        require(not (storage.is_absolute() or '\\' in value or ':' in value), 'External MRB storage')
                        resolved = []
                        for part in (scene.parent / storage).parts:
                            if part == '..':
                                require(bool(resolved), 'MRB storage leaves the archive')
                                resolved.pop()
                            elif part != '.':
                                resolved.append(part)
                        require('/'.join(resolved) in names, 'Missing embedded MRB storage: ' + value)
            return True
    except (zipfile.BadZipFile, ET.ParseError, EOFError, zlib.error) as error:
        raise InvalidCandidate('Unreadable MRB: ' + str(error)) from error


def check_candidate(action):
    try:
        value = bool(action())
        return value, '' if value else 'Candidate does not satisfy this delivery condition'
    except InvalidCandidate as error:
        return False, str(error)[:2000]
