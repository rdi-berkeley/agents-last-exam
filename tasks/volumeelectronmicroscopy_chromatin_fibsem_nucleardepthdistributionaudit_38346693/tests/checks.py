import bz2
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
import nrrd
import numpy as np
from scipy.ndimage import distance_transform_edt

from candidate import CandidateInvalid, content_errors, read_csv, require

FILES = ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'radial_profile.csv',
         'measurements.csv', 'qc_report.json', 'provenance.json')
CLASSES = ((1, 'Heterochromatin'), (2, 'Euchromatin'))
FIELDS = ('segment', 'label', 'voxel_count', 'volume_um3', 'mean_stored_intensity',
          'median_depth_nm', 'q90_depth_nm', 'deep_fraction_ge320')
PROFILE_FIELDS = ('shell', 'depth_min_nm', 'depth_max_nm', 'nuclear_voxels',
                  'heterochromatin_voxels', 'euchromatin_voxels',
                  'heterochromatin_occupancy', 'euchromatin_occupancy')
SHELLS = (('0-80', '0', '80'), ('80-160', '80', '160'), ('160-320', '160', '320'), ('320+', '320', ''))
AFFINE = np.diag([8e-6, 8e-6, 8e-6, 1.0])
TOLERANCE = 5e-10
WEIGHTS = {
    'heterochromatin_overlap': 20, 'euchromatin_overlap': 20, 'depth_band_overlap': 10,
    'shell_composition': 12, 'within_class_depth_distribution': 13,
    'mrb_scene': 6, 'seg_nrrd': 4, 'nifti': 3, 'radial_profile': 3,
    'embedded_radial_profile': 1, 'mrb_table': 2, 'csv': 3, 'qc': 2, 'provenance': 1,
}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@content_errors(json.JSONDecodeError, UnicodeDecodeError)
def load_json(path):
    def integer(value):
        try:
            return int(value)
        except ValueError as error:
            raise CandidateInvalid('JSON integer exceeds parser bounds') from error

    def reject_constant(value):
        raise CandidateInvalid('Nonfinite JSON number: ' + value)

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise CandidateInvalid('Duplicate JSON key: ' + key)
            result[key] = value
        return result

    return json.loads(Path(path).read_text(encoding='utf-8'), parse_constant=reject_constant,
                      object_pairs_hook=unique_object, parse_int=integer)


def inventory(output):
    output = Path(output)
    try:
        directory = output.lstat()
    except FileNotFoundError as error:
        raise CandidateInvalid('Output directory missing') from error
    require(stat.S_ISDIR(directory.st_mode), 'Output directory missing or linked')
    entries = list(output.iterdir())
    require({entry.name for entry in entries} == set(FILES), 'Expected exactly seven named entries')
    receipt = {}
    for entry in entries:
        info = entry.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Nonregular or linked output: ' + entry.name)
        limit = 1024 ** 2 if entry.suffix in ('.csv', '.json') else 1024 ** 3
        require(0 < info.st_size <= limit, 'Empty or oversized file: ' + entry.name)
        receipt[entry.name] = info.st_size
    return receipt


@content_errors(gzip.BadGzipFile, EOFError, zlib.error, nib.spatialimages.HeaderDataError)
def read_target(path, domain):
    with gzip.open(path, 'rb') as stream:
        header_bytes = stream.read(348)
        require(len(header_bytes) == 348 and struct.unpack_from('<i', header_bytes)[0] == 348)
        require(header_bytes[344:348] == b'n+1\x00', 'Expected little-endian single-file NIfTI-1')
        header = nib.Nifti1Header(binaryblock=header_bytes, endianness='<', check=False)
        require(int(header['dim'][0]) == 3 and header.get_data_shape() == domain.shape[::-1], 'Wrong grid dimensions')
        require(int(header['datatype']) == 512 and int(header['bitpix']) == 16, 'Expected uint16')
        require(int(header['xyzt_units']) & 7 == 2, 'Spatial units must be mm')
        slope, intercept = float(header['scl_slope']), float(header['scl_inter'])
        require(slope in (0, 1) and intercept == 0, 'Slicer-compatible unscaled labels require zero intercept')
        try:
            qform = header.get_qform(coded=True)
        except ValueError as error:
            raise CandidateInvalid('Invalid NIfTI quaternion: ' + str(error)) from error
        for affine, code in (qform, header.get_sform(coded=True)):
            require(code > 0 and np.allclose(affine, AFFINE, atol=TOLERANCE, rtol=0), 'Wrong qform or sform')
        offset = float(header['vox_offset'])
        require(math.isfinite(offset) and offset >= 352 and offset.is_integer(), 'Invalid voxel offset')
        require(offset <= 1024 ** 3, 'Header exceeds file bound')
        stream.seek(int(offset))
        data = stream.read(2 * domain.size + 1)
        require(len(data) == 2 * domain.size, 'Incorrect voxel payload length')
    labels = np.frombuffer(data, dtype='<u2').reshape(domain.shape)
    validate_labels(labels, domain)
    return labels


def validate_labels(labels, domain):
    require(labels.shape == domain.shape and np.issubdtype(labels.dtype, np.integer), 'Invalid label grid')
    require(np.all((labels >= 0) & (labels <= 2)), 'Illegal label code')
    require(np.any(labels == 1) and np.any(labels == 2), 'Both classes must be nonempty')
    require(not np.any(labels[~domain]), 'Foreground outside NuclearDomain')


def depths(domain, spacing=(8, 8, 8)):
    assert domain.any() and not domain.all(), 'Domain must have observed inside and outside voxels'
    return distance_transform_edt(domain, sampling=spacing)


def shell_counts(labels, domain, depth):
    bands = np.searchsorted(np.array([80, 160, 320]), depth, side='right')
    counts = np.array([np.bincount(bands[mask], minlength=4)
                       for mask in (domain, labels == 1, labels == 2)])
    return counts, bands


def ramp(value, lower, upper):
    return float(np.clip((value - lower) / (upper - lower), 0, 1))


def dice(first, second):
    total = int(first.sum()) + int(second.sum())
    return 2 * int(np.count_nonzero(first & second)) / total if total else 1.0


def professional(labels, reference, domain, depth):
    candidate, bands = shell_counts(labels, domain, depth)
    expected, _ = shell_counts(reference, domain, depth)
    per_class = [dice(labels == code, reference == code) for code, _ in CLASSES]
    local = [dice((labels == code) & (bands == band), (reference == code) & (bands == band))
             for code, _ in CLASSES for band in range(4) if expected[code, band] > 0]
    local_mean = float(np.mean(local))
    populated = expected[0] > 0
    occupancy_error = float(np.mean(np.abs(candidate[1:, populated] - expected[1:, populated]) / expected[0, populated]))
    candidate_fraction = candidate[1:] / candidate[1:].sum(axis=1, keepdims=True)
    expected_fraction = expected[1:] / expected[1:].sum(axis=1, keepdims=True)
    variation = float(np.abs(candidate_fraction - expected_fraction).sum(axis=1).mean() / 2)
    scores = {
        'heterochromatin_overlap': ramp(per_class[0], .45, .90),
        'euchromatin_overlap': ramp(per_class[1], .45, .90),
        'depth_band_overlap': ramp(local_mean, .35, .85),
        'shell_composition': 1 - ramp(occupancy_error, .015, .18),
        'within_class_depth_distribution': 1 - ramp(variation, .04, .35),
    }
    metrics = dict(heterochromatin_dice=per_class[0], euchromatin_dice=per_class[1],
                   shell_local_dice=local_mean, shell_occupancy_mae=occupancy_error,
                   depth_distribution_tv=variation, candidate_shell_counts=candidate.tolist(),
                   reference_shell_counts=expected.tolist())
    return scores, metrics


def statistics(labels, raw, domain, depth):
    counts, _ = shell_counts(labels, domain, depth)
    measurements, means, peripheral = [], [], []
    voxel_volume = abs(float(np.linalg.det(AFFINE[:3, :3]))) * 1e9
    for code, name in CLASSES:
        selected = labels == code
        values = depth[selected]
        count = int(selected.sum())
        measurements.append(dict(zip(FIELDS, [
            name, str(code), str(count), f'{count * voxel_volume:.9f}',
            f'{raw[selected].mean():.6f}', f'{np.median(values):.6f}',
            f'{np.quantile(values, .9, method="linear"):.6f}',
            f'{np.count_nonzero(values >= 320) / count:.9f}',
        ])))
        means.append(round(float(values.mean()), 6))
        peripheral.append(round(float(np.count_nonzero(values < 80) / count), 9))
    profile = []
    for band, bounds in enumerate(SHELLS):
        domain_count, hetero_count, eu_count = map(int, counts[:, band])
        occupancy = [f'{count / domain_count:.9f}' if domain_count else '' for count in (hetero_count, eu_count)]
        profile.append(dict(zip(PROFILE_FIELDS, [*bounds, str(domain_count), str(hetero_count), str(eu_count), *occupancy])))
    domain_total, hetero_total, eu_total = map(int, counts.sum(axis=1))
    qc = dict(schema_version=1, voxel_spacing_nm_xyz=[8, 8, 8], roi_shape_xyz=list(domain.shape[::-1]),
              domain_voxels=domain_total, heterochromatin_voxels=hetero_total, euchromatin_voxels=eu_total,
              other_domain_voxels=domain_total - hetero_total - eu_total,
              heterochromatin_peripheral_fraction_lt80=peripheral[0],
              euchromatin_peripheral_fraction_lt80=peripheral[1],
              heterochromatin_mean_depth_nm=means[0], euchromatin_mean_depth_nm=means[1])
    return measurements, profile, qc


def csv_valid(path, expected, fields):
    header, rows = read_csv(path, len(expected) + 1)
    require(header == fields and len(rows) == len(expected), 'CSV schema/row count mismatch')
    precision = dict(volume_um3=9, mean_stored_intensity=6, median_depth_nm=6, q90_depth_nm=6,
                     deep_fraction_ge320=9, heterochromatin_occupancy=9, euchromatin_occupancy=9)
    for actual, correct in zip(rows, expected):
        require(set(actual) == set(fields), 'CSV row width mismatch')
        for key in fields:
            require(isinstance(actual[key], str), 'Missing CSV cell: ' + key)
            if key in precision and correct[key] != '':
                decimals = precision[key]
                require(re.fullmatch('-?\\d+\\.\\d{' + str(decimals) + '}', actual[key]), 'CSV decimal precision: ' + key)
                require(math.isclose(float(actual[key]), float(correct[key]), rel_tol=0, abs_tol=0.5 * 10 ** (-decimals)), key)
            else:
                require(actual[key] == correct[key], 'CSV cell mismatch: ' + key)
    return True


def qc_valid(path, expected):
    actual = load_json(path)
    require(isinstance(actual, dict) and list(actual) == list(expected), 'QC ordered schema mismatch')
    for key, correct in expected.items():
        value = actual[key]
        if isinstance(correct, list):
            require(isinstance(value, list) and all((type(item) is int for item in value)) and (value == correct), key)
        elif type(correct) is int:
            require(type(value) is int and value == correct, key)
        else:
            require(type(value) in (int, float), key)
            try:
                finite = math.isfinite(value)
            except OverflowError as error:
                raise CandidateInvalid('JSON number outside finite float range: ' + key) from error
            require(finite, key)
            decimals = 9 if 'fraction' in key else 6
            require(math.isclose(value, correct, rel_tol=0, abs_tol=0.5 * 10 ** (-decimals)), key)
    return True


def provenance_valid(path, hashes):
    actual = load_json(path)
    keys = ['schema_version', 'task_id', 'revision', 'dataset', 'crop', 'software', 'input_sha256',
            'methods', 'resampling', 'coordinate_convention']
    require(isinstance(actual, dict) and list(actual) == keys, 'Provenance ordered schema mismatch')
    require(type(actual['schema_version']) is int and actual['schema_version'] == 1)
    for key, expected in dict(task_id='VEM-SEG-023', revision='v1', dataset='jrc_ut21-1413-003', crop='crop195',
                             resampling='none', coordinate_convention='local RAS mm; source xyz axes; first voxel center at origin').items():
        require(actual[key] == expected, 'Provenance identity: ' + key)
    software = actual['software']
    require(isinstance(software, dict) and set(software) == {'name', 'version', 'revision', 'python'})
    require(software['name'] == '3D Slicer' and software['version'] == '5.12.4')
    require(software['revision'] in ('34645', '4e21c19') and software['python'] == '3.12.10')
    require(actual['input_sha256'] == hashes, 'Input digest mismatch')
    methods = actual['methods']
    require(isinstance(methods, list) and methods and all((isinstance(item, str) and item.strip() for item in methods)))
    return True


@content_errors(zipfile.BadZipFile, ET.ParseError, UnicodeDecodeError, EOFError, zlib.error)
def archive_safe(path):
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        require(len(set((name.casefold() for name in names))) == len(names), 'Duplicate archive paths')
        require(sum((entry.file_size for entry in entries)) <= 1024 ** 3, 'Expanded archive exceeds 1 GiB')
        for entry in entries:
            name = entry.filename
            require(not entry.flag_bits & 1, 'Encrypted archive member')
            require(not name.startswith('/') and '\\' not in name and (':' not in name))
            require('..' not in PurePosixPath(name).parts and (not stat.S_ISLNK(entry.external_attr >> 16)))
        require(archive.testzip() is None, 'Corrupt archive member')
        scenes = [name for name in names if name.lower().endswith('.mrml')]
        require(len(scenes) == 1, 'Expected one scene')
        scene = PurePosixPath(scenes[0])
        root = ET.fromstring(archive.read(str(scene)))
        require(root.tag == 'MRML', 'Invalid scene XML root')
        for element in root.iter():
            for key, value in element.attrib.items():
                if not value or not key.lower().startswith(('filename', 'uri')):
                    continue
                relative = PurePosixPath(value)
                require(not relative.is_absolute() and '..' not in relative.parts and ('\\' not in value) and (':' not in value))
                require(str(scene.parent / relative) in names, 'Unresolved scene storage: ' + value)
    return True


@content_errors(nrrd.NRRDError, gzip.BadGzipFile, EOFError, zlib.error, UnicodeDecodeError)
def segmentation_readable(path):
    content = Path(path).read_bytes()
    require(content, 'Empty NRRD file')
    stream = io.BytesIO(content)
    try:
        header = nrrd.read_header(stream)
    except ValueError as error:
        raise CandidateInvalid('Invalid NRRD header: ' + str(error)) from error
    require(not {'data file', 'datafile'}.intersection(header), 'Segmentation must contain its voxel payload')
    require({'dimension', 'type', 'encoding', 'sizes'} <= set(header), 'Missing required NRRD field')
    require(header.get('type') in nrrd.reader._TYPEMAP_NRRD2NUMPY, 'Invalid NRRD voxel type')
    require(header['dimension'] > 0 and len(header['sizes']) == header['dimension']
            and all(size > 0 for size in header['sizes']), 'Invalid NRRD dimensions')
    count = math.prod(int(size) for size in header['sizes'])
    dtype = np.dtype(nrrd.reader._TYPEMAP_NRRD2NUMPY[header['type']])
    encoding = header['encoding'].lower()
    require(encoding in ('raw', 'ascii', 'text', 'txt', 'hex', 'gzip', 'gz', 'bzip2', 'bz2'),
            'Unknown NRRD encoding')
    if dtype.itemsize > 1 and encoding not in ('ascii', 'text', 'txt'):
        require(header.get('endian') in ('little', 'big'), 'Missing or invalid NRRD byte order')
    try:
        itemsize = int(header.get('block size', header.get('blocksize', 0))) if header['type'] == 'block' else dtype.itemsize
    except ValueError as error:
        raise CandidateInvalid('Invalid NRRD block size') from error
    require(itemsize > 0, 'Invalid NRRD element size')
    needed = count * itemsize
    line_skip = header.get('lineskip', header.get('line skip', 0))
    byte_skip = header.get('byteskip', header.get('byte skip', 0))
    require(line_skip >= 0 and byte_skip >= -1, 'Invalid NRRD payload offset')
    if byte_skip != -1:
        for line_index in range(line_skip):
            require(stream.readline(), 'NRRD line offset exceeds payload')
    payload = stream.read()
    if encoding in ('gzip', 'gz'):
        payload = zlib.decompressobj(zlib.MAX_WBITS | 16).decompress(payload, 0 if byte_skip == -1 else byte_skip + needed)
    elif encoding in ('bzip2', 'bz2'):
        decoder = bz2.BZ2Decompressor()
        try:
            payload = decoder.decompress(payload, max_length=-1 if byte_skip == -1 else byte_skip + needed)
        except OSError as error:
            raise CandidateInvalid('Invalid in-memory bzip2 NRRD payload') from error
    payload = payload[-needed:] if byte_skip == -1 else payload[byte_skip:]
    if encoding == 'hex':
        encoded = re.sub(rb'[ \t\n\r\v\f]', b'', payload)[:needed * 2]
        try:
            payload = bytes.fromhex(encoded.decode('ascii'))
        except (ValueError, UnicodeDecodeError) as error:
            raise CandidateInvalid('Invalid hexadecimal NRRD payload') from error
    if encoding in ('ascii', 'text', 'txt'):
        try:
            values = np.fromstring(payload, dtype=dtype, sep=' ')
        except ValueError as error:
            raise CandidateInvalid('Invalid numeric NRRD payload') from error
        require(values.size >= count, 'Truncated NRRD payload')
    else:
        require(len(payload) >= needed, 'Truncated NRRD payload')
    return True


def read_inputs(directory):
    directory = Path(directory)
    raw, _ = nrrd.read(str(directory / 'em_crop.nrrd'), index_order='C')
    domain, _ = nrrd.read(str(directory / 'nuclear_domain.nrrd'), index_order='C')
    assert raw.shape == domain.shape == (200, 200, 200) and raw.dtype == np.uint8
    assert set(np.unique(domain)) == {0, 1}
    return raw, domain.astype(bool)
