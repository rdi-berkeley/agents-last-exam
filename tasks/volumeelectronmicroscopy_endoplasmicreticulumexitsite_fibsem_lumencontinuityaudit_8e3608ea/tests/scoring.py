import csv
import gzip
import io
import json
import math
from pathlib import PurePosixPath
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np
from scipy.optimize import linear_sum_assignment

from vem_core import (
    AFFINE_MM, AFFINE_TOL_MM, CLASSES, CONVENTION, FILES, FIELDS,
    INPUT_FILES, SHAPE_ZYX, TASK_ID, VERSION, digest, topology,
)


class CandidateInvalid(ValueError):
    pass


PARSE_ERRORS = (CandidateInvalid, UnicodeError, csv.Error, json.JSONDecodeError,
                struct.error, gzip.BadGzipFile, EOFError, zipfile.BadZipFile, zlib.error, ET.ParseError)


def require(condition, message):
    if not condition:
        raise CandidateInvalid(message)


def inventory(path):
    receipt = {'missing': [], 'unexpected': [], 'invalid': [], 'entries': {}}
    try:
        directory = path.lstat()
    except FileNotFoundError:
        receipt['missing'] = list(FILES)
        return receipt
    if not stat.S_ISDIR(directory.st_mode):
        receipt['invalid'].append('output is not an ordinary directory')
        return receipt
    for entry in path.iterdir():
        info = entry.lstat()
        receipt['entries'][entry.name] = {'bytes': info.st_size, 'links': info.st_nlink}
        if entry.name not in FILES:
            receipt['unexpected'].append(entry.name)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
            receipt['invalid'].append(entry.name)
    receipt['missing'] = [name for name in FILES if name not in receipt['entries']]
    return receipt


def read_labels(path):
    expected_bytes = 2 * int(np.prod(SHAPE_ZYX))
    with gzip.open(path, 'rb') as stream:
        header = stream.read(352)
        require(len(header) == 352, 'Truncated NIfTI header')
        require(struct.unpack_from('<i', header)[0] == 348 and header[344:348] == b'n+1\0', 'Expected little-endian NIfTI-1')
        dimension, size_x, size_y, size_z, *_ = struct.unpack_from('<8h', header, 40)
        require(dimension == 3 and (size_z, size_y, size_x) == SHAPE_ZYX, 'Wrong native shape')
        require(struct.unpack_from('<2h', header, 70) == (512, 16), 'Expected uint16')
        require(header[123] & 7 == 2, 'Expected millimeters')
        offset, slope, intercept = struct.unpack_from('<3f', header, 108)
        require(math.isfinite(offset) and offset >= 352 and offset == int(offset), 'Invalid voxel offset')
        require((slope in (0, 1) or math.isnan(slope)) and intercept == 0, 'Invalid scaling')
        require(all(code > 0 for code in struct.unpack_from('<2h', header, 252)), 'Enable qform and sform')
        sform = np.array(struct.unpack_from('<12f', header, 280)).reshape(3, 4)
        require(np.allclose(sform, AFFINE_MM[:3], atol=AFFINE_TOL_MM, rtol=0), 'Wrong sform')
        pixdim = struct.unpack_from('<4f', header, 76)
        quaternion = np.array(struct.unpack_from('<3f', header, 256), dtype=float)
        require(np.isfinite(quaternion).all(), 'Nonfinite quaternion')
        squared = float(quaternion @ quaternion)
        if squared > 1:
            quaternion /= np.sqrt(squared)
        scalar = np.sqrt(max(0, 1 - squared))
        quat_b, quat_c, quat_d = quaternion
        rotation = np.array([
            [scalar*scalar+quat_b*quat_b-quat_c*quat_c-quat_d*quat_d, 2*(quat_b*quat_c-scalar*quat_d), 2*(quat_b*quat_d+scalar*quat_c)],
            [2*(quat_b*quat_c+scalar*quat_d), scalar*scalar+quat_c*quat_c-quat_b*quat_b-quat_d*quat_d, 2*(quat_c*quat_d-scalar*quat_b)],
            [2*(quat_b*quat_d-scalar*quat_c), 2*(quat_c*quat_d+scalar*quat_b), scalar*scalar+quat_d*quat_d-quat_c*quat_c-quat_b*quat_b],
        ])
        qform = np.eye(4)
        qform[:3, :3] = rotation @ np.diag([pixdim[1], pixdim[2], pixdim[3] * (-1 if pixdim[0] < 0 else 1)])
        qform[:3, 3] = struct.unpack_from('<3f', header, 268)
        require(np.allclose(qform, AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0), 'Wrong qform')
        stream.seek(int(offset))
        payload = stream.read(expected_bytes + 1)
        require(len(payload) == expected_bytes, 'Incorrect voxel payload length')
    labels = np.frombuffer(payload, dtype='<u2').reshape(SHAPE_ZYX)
    require(labels.max() <= 2, 'Unexpected label code')
    return labels


def decode_storage_path(value):
    for encoded, decoded in (('%22', '"'), ('%3C', '<'), ('%3E', '>'),
                             ('%27', "'"), ('%20', ' '), ('%25', '%')):
        value = value.replace(encoded, decoded)
    return value


def inspect_nrrd_content(stream, name, *, standalone=False):
    magic = stream.readline().rstrip(b'\r\n')
    require(magic.startswith(b'NRRD') and magic[4:].isdigit(), 'Missing NRRD magic: ' + name)
    fields = {}
    terminated = False
    while True:
        line = stream.readline()
        if not line:
            break
        line = line.rstrip(b'\r\n')
        if not line:
            terminated = True
            break
        if line.startswith(b'#'):
            continue
        field, separator, value = line.partition(b':')
        require(bool(separator), 'Malformed NRRD header line: ' + name)
        if not value.startswith(b'='):
            key = field.strip().lower()
            fields[key] = value.strip().lower()
            if key in (b'data file', b'datafile'):
                require(not standalone, 'Standalone NRRD must contain its own voxel data: ' + name)
                return
    require(all(field in fields for field in (b'type', b'dimension', b'sizes', b'encoding')),
            'Missing required NRRD header field: ' + name)
    require(terminated, 'Truncated NRRD header: ' + name)
    sizes = fields[b'sizes'].split()
    dimension = fields[b'dimension']
    require(re.fullmatch(rb'\+?[0-9]+', dimension) is not None and dimension.lstrip(b'+0') == str(len(sizes)).encode(),
            'Invalid NRRD dimensions: ' + name)
    require(all(re.fullmatch(rb'\+?[0-9]+', size) is not None and size.lstrip(b'+0') for size in sizes), 'Invalid NRRD sizes: ' + name)
    if b'kinds' in fields:
        require(len(fields[b'kinds'].split()) == len(sizes), 'Wrong NRRD kinds axis count: ' + name)
    encoding = fields[b'encoding']
    require(encoding in (b'raw', b'ascii', b'text', b'txt', b'hex', b'gzip', b'gz', b'bzip2', b'bz2'),
            'Invalid NRRD encoding: ' + name)
    if any(field in fields for field in (b'line skip', b'lineskip', b'byte skip', b'byteskip')):
        require(stream.read(1), 'Missing NRRD voxel data: ' + name)
        return
    widths = {
        b'char': 1, b'signed char': 1, b'int8': 1, b'int8_t': 1,
        b'uchar': 1, b'unsigned char': 1, b'uint8': 1, b'uint8_t': 1,
        b'short': 2, b'short int': 2, b'signed short': 2, b'signed short int': 2,
        b'int16': 2, b'int16_t': 2, b'ushort': 2, b'unsigned short': 2,
        b'unsigned short int': 2, b'uint16': 2, b'uint16_t': 2,
        b'int': 4, b'signed int': 4, b'int32': 4, b'int32_t': 4,
        b'uint': 4, b'unsigned int': 4, b'uint32': 4, b'uint32_t': 4,
        b'longlong': 8, b'long long': 8, b'long long int': 8, b'signed long long': 8,
        b'signed long long int': 8, b'int64': 8, b'int64_t': 8,
        b'ulonglong': 8, b'unsigned long long': 8, b'unsigned long long int': 8,
        b'uint64': 8, b'uint64_t': 8, b'float': 4, b'double': 8,
    }
    width = widths.get(fields[b'type'])
    if width is None or encoding not in (b'raw', b'gzip', b'gz'):
        require(stream.read(1), 'Missing NRRD voxel data: ' + name)
        return
    try:
        remaining = width * math.prod(int(size.lstrip(b'+0')) for size in sizes)
    except ValueError as error:
        raise CandidateInvalid('Invalid NRRD size: ' + name) from error
    payload = gzip.GzipFile(fileobj=stream) if encoding != b'raw' else stream
    while remaining:
        block = payload.read(min(65536, remaining))
        require(bool(block), 'Truncated NRRD voxel payload: ' + name)
        remaining -= len(block)
    if encoding != b'raw':
        payload.read(1)


def nrrd_valid(path):
    with path.open('rb') as stream:
        inspect_nrrd_content(stream, path.name, standalone=True)


def archive_safe(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len({name.casefold() for name in names}) == len(names), 'Duplicate MRB paths')
        for item in archive.infolist():
            name = item.filename
            require(not name.startswith('/') and '\\' not in name and ':' not in name and '..' not in PurePosixPath(name).parts, 'Unsafe MRB path')
            require(not stat.S_ISLNK(item.external_attr >> 16), 'MRB contains a link')
        scenes = [name for name in names if name.lower().endswith('.mrml')]
        require(len(scenes) == 1, 'Expected one MRML scene')
        scene = PurePosixPath(scenes[0])
        dependencies = set()
        for element in ET.fromstring(archive.read(str(scene))).iter():
            for key, value in element.attrib.items():
                if value and key.lower().startswith(('filename', 'filelistmember', 'uri')):
                    value = decode_storage_path(value)
                    storage = PurePosixPath(value)
                    require(not storage.is_absolute() and '\\' not in value and ':' not in value and '..' not in storage.parts, 'External scene dependency')
                    require(str(scene.parent / storage) in names, 'Missing scene dependency')
                    dependencies.add(str(scene.parent / storage))
        require(archive.testzip() is None, 'Corrupt MRB data')
        for name in sorted(dependencies):
            if name.lower().endswith('.nrrd'):
                with archive.open(name) as stream:
                    inspect_nrrd_content(stream, name)
    return True


def ramp(value, minimum, maximum):
    return float(np.clip((value - minimum) / (maximum - minimum), 0, 1))


def dice(first, second):
    denominator = int(first.sum()) + int(second.sum())
    return 2 * int(np.count_nonzero(first & second)) / denominator if denominator else 1.0


def professional(labels, reference, parent):
    candidate_cc, candidate_audit, _, _, _, candidate_faces = topology(labels, parent)
    reference_cc, reference_audit, _, _, _, reference_faces = topology(reference, parent)
    stride = len(candidate_audit) + 1
    overlapping = (reference_cc > 0) & (candidate_cc > 0)
    intersection = np.bincount(reference_cc[overlapping].astype(np.int64) * stride + candidate_cc[overlapping], minlength=(len(reference_audit) + 1) * stride).reshape(len(reference_audit) + 1, stride)[1:, 1:]
    reference_sizes = np.array([row['lumen_voxels'] for row in reference_audit], dtype=float)
    candidate_sizes = np.array([row['lumen_voxels'] for row in candidate_audit], dtype=float)
    union = reference_sizes[:, None] + candidate_sizes[None, :] - intersection
    iou = intersection / union
    qualifying = iou >= .35
    reference_indices, candidate_indices = linear_sum_assignment(qualifying * (max(len(reference_audit), len(candidate_audit)) + 1 + iou), maximize=True)
    pairs = [(int(reference_index + 1), int(candidate_index + 1)) for reference_index, candidate_index in zip(reference_indices, candidate_indices) if qualifying[reference_index, candidate_index]]
    matched_reference = {reference_id for reference_id, _ in pairs}
    matched_candidate = {candidate_id for _, candidate_id in pairs}
    detection = 2 * len(pairs) / (len(reference_audit) + len(candidate_audit))
    state_scores = {}
    for status in sorted({row['opening_status'] for row in reference_audit + candidate_audit}):
        reference_ids = {row['eres_id'] for row in reference_audit if row['opening_status'] == status}
        candidate_ids = {row['eres_id'] for row in candidate_audit if row['opening_status'] == status}
        correct = sum(reference_id in reference_ids and candidate_id in candidate_ids and reference_audit[reference_id-1]['touches_crop_face'] == candidate_audit[candidate_id-1]['touches_crop_face'] for reference_id, candidate_id in pairs)
        state_scores[status] = 2 * correct / (len(reference_ids) + len(candidate_ids))
    unmatched = sum(bool(faces) for identifier, faces in reference_faces.items() if identifier not in matched_reference)
    unmatched += sum(bool(faces) for identifier, faces in candidate_faces.items() if identifier not in matched_candidate)
    face_scores, patch_scores, matches = [0.0] * unmatched, [0.0] * unmatched, []
    for reference_id, candidate_id in pairs:
        match = {'reference_id': reference_id, 'candidate_id': candidate_id, 'iou': float(iou[reference_id-1, candidate_id-1])}
        faces_reference = {face[1:] for face in reference_faces[reference_id]}
        faces_candidate = {face[1:] for face in candidate_faces[candidate_id]}
        if faces_reference or faces_candidate:
            common = faces_reference & faces_candidate
            face_score = 2 * len(common) / (len(faces_reference) + len(faces_candidate))
            expected, actual = reference_audit[reference_id-1], candidate_audit[candidate_id-1]
            area_error = abs(expected['opening_area_nm2'] - actual['opening_area_nm2']) / max(expected['opening_area_nm2'], actual['opening_area_nm2'])
            patch_correct = bool(common) and expected['patch_count'] == actual['patch_count'] and expected['parent_count'] == actual['parent_count']
            face_scores.append(face_score)
            patch_scores.append(1 - ramp(area_error, .05, .50) if patch_correct else 0.0)
            match.update(face_dice=face_score, patch_correct=patch_correct, area_error=area_error)
        matches.append(match)
    lumen_dice = dice(labels == 1, reference == 1)
    membrane_dice = dice(labels == 2, reference == 2)
    face_score = float(np.mean(face_scores)) if face_scores else 0.0
    patch_score = float(np.mean(patch_scores)) if patch_scores else 0.0
    state_score = float(np.mean(list(state_scores.values())))
    points = {
        'lumen_overlap': 12 * ramp(lumen_dice, .45, .90),
        'membrane_overlap': 9 * ramp(membrane_dice, .35, .80),
        'component_detection': 12 * ramp(detection, .30, .90),
        'opening_localization': 26 * ramp(face_score, .25, .85),
        'balanced_opening_and_censoring_state': 10 * state_score,
        'opening_patch_and_area': 6 * patch_score,
    }
    metrics = dict(lumen_dice=lumen_dice, membrane_dice=membrane_dice, component_f1=detection,
                   opening_face_macro_dice=face_score, opening_state_macro_f1=state_score,
                   opening_patch_area_macro=patch_score, state_f1=state_scores, matches=matches,
                   candidate_audited_components=len(candidate_audit))
    return points, metrics


def csv_valid(path, expected_rows, fields=FIELDS):
    numeric = {'volume_um3': 5e-10, 'mean_stored_intensity': 5e-7, 'opening_area_nm2': 1e-6, 'area_nm2': 1e-6}
    with path.open('rb') as binary:
        for block in iter(lambda: binary.read(65536), b''):
            if b'\r' in block:
                return False
    with path.open(encoding='utf-8', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        if tuple(next(reader, [])) != fields:
            return False
        for expected in expected_rows:
            actual = next(reader, [])
            if len(actual) != len(fields):
                return False
            for key, text in zip(fields, actual):
                if key in numeric and expected[key] != '':
                    try:
                        value = float(text)
                    except ValueError as error:
                        raise CandidateInvalid('Invalid numeric CSV field: ' + key) from error
                    if not math.isfinite(value) or abs(value - float(expected[key])) > numeric[key]:
                        return False
                elif isinstance(expected[key], (int, np.integer)):
                    if re.fullmatch(r'[+-]?[0-9]+', text) is None:
                        return False
                    digits = text.lstrip('+-').lstrip('0') or '0'
                    normalized = ('-' if text.startswith('-') and digits != '0' else '') + digits
                    if normalized != str(int(expected[key])):
                        return False
                elif text != str(expected[key]):
                    return False
        return next(reader, None) is None


def read_json(path):
    def pairs_hook(pairs):
        require(len(pairs) == len({key for key, _ in pairs}), 'Duplicate JSON key')
        return dict(pairs)

    def reject_constant(value):
        raise CandidateInvalid('Nonfinite JSON number ' + value)

    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=pairs_hook, parse_constant=reject_constant)


def qc_valid(path, expected):
    actual = read_json(path)
    if not isinstance(actual, dict) or list(actual) != list(expected):
        return False
    tolerances = {'opening_fraction_of_uncut': 5e-10, 'total_opening_area_nm2': 1e-6}
    for key, value in expected.items():
        if key in tolerances and value is not None:
            if type(actual[key]) not in (int, float) or not math.isfinite(actual[key]) or abs(actual[key] - value) > tolerances[key]:
                return False
        elif type(actual[key]) is not type(value) or actual[key] != value:
            return False
    return True


# The contract permits concise method names as well as descriptions. Look for
# a specific technique, or an operation/calculation tied to image data.
TECHNIQUE = re.compile(
    r'\b(?:otsu|watershed|region[ -]growing|grow from seeds|seeded grow(?:ing|th)|random walker|'
    r'graph cuts?|active contours?|level sets?|u[ -]?net|ilastik|thresholding|'
    r'connected[ -]components?|binary (?:closing|opening|dilation|erosion)|'
    r'(?:manual|hand)[ -](?:slice[ -]by[ -]slice[ -])?(?:tracing|painting|contouring|segmentation|annotation)|'
    r'segment editor (?:paint|erase|draw)|paint and erase|threshold(?: at)? [0-9]+|'
    r'fill between slices|islands removal|gaussian (?:filter|smoothing))\b|'
    r'分水岭|区域生长|种子生长|手动(?:勾画|分割|描绘|标注)|阈值分割|连通域分析')
OPERATION = re.compile(
    r'\b(?:trac|paint|draw|drew|drawn|outline|contour(?:ed|ing)|brush|edit|threshold|'
    r'grow|seed(?:ed|ing)|smooth|filter|interpolat|dilat|erod|fill|mask(?:ed|ing)|subtract|exclude|'
    r'import|split|merge|label(?:l?ed|l?ing)|count|measur|comput|calculat|enumerat|sum|'
    r'multipl|group|detect|extract|classif|reconstruct|review|correct)\w*\b|'
    r'勾画|描画|描绘|绘制|标注|阈值|提取|滤波|插值|排除|扣除|计算|统计|测量|追踪|分割')
TARGET = re.compile(
    r'\b(?:\w*lumen|\w*membrane|masks?|labels?|annotations?|components?|'
    r'intensit(?:y|ies)|gr[ae]yscale|voxels?|slices?|boundar(?:y|ies)|'
    r'contours?|faces?|openings?|patches|area|volume|spacing|pixels?|'
    r'parent|segments?|seeds?|images?|fib[ -]?sem)\b|'
    r'管腔|内腔|膜|掩膜|标签|连通域|灰度|体素|切片|边界|共享面|开口|面积|体积')


def method_evidence(methods):
    if not isinstance(methods, list) or not methods:
        return False
    found = False
    for method in methods:
        if not isinstance(method, str) or not any(char.isalpha() for char in method):
            return False
        text = method.casefold().replace('_', ' ')
        if TECHNIQUE.search(text):
            found = True
        elif TARGET.search(text):
            formula = re.search(r'\w\s*(?:[<>]=?|=)\s*\w|\d\s*[*/×]\s*\w|\w\s*[*/×]\s*\d', text)
            if OPERATION.search(text) or formula:
                found = True
    return found


def provenance_valid(path, source):
    data = read_json(path)
    keys = ['schema_version', 'task_id', 'revision', 'dataset', 'crop', 'software', 'input_sha256', 'methods', 'resampling', 'coordinate_convention']
    if not isinstance(data, dict) or list(data) != keys:
        return False
    software = data['software']
    hashes = data['input_sha256']
    return (type(data['schema_version']) is int and data['schema_version'] == 1 and data['task_id'] == TASK_ID
            and data['revision'] == VERSION and data['dataset'] == 'jrc_hela-2' and data['crop'] == 'crop8'
            and isinstance(software, dict) and list(software) == ['name', 'version', 'revision', 'python']
            and software['name'] == '3D Slicer' and software['version'] == '5.12.4'
            and software['revision'] in ('34645', '4e21c19') and software['python'] == '3.12.10'
            and isinstance(hashes, dict) and list(hashes) == list(INPUT_FILES)
            and hashes == {name: digest(source / name) for name in INPUT_FILES}
            and method_evidence(data['methods'])
            and data['resampling'] == 'none' and data['coordinate_convention'] == CONVENTION)
