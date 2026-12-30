import csv
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
from xml.etree import ElementTree
import zlib

import nibabel as nib
import numpy as np
import nrrd
from scipy import ndimage
from scipy.spatial import cKDTree


FILES = {'final.itksnap', 'mri.nii.gz', 'initial_labels.nii.gz', 'final_labels.nii.gz',
         'final_labels.nrrd', 'measurements.csv', 'qc_report.json', 'provenance.json'}
DISCS = ('caudal_disc_1', 'caudal_disc_2', 'caudal_disc_3')
REGIONS = ('anterior', 'middle', 'posterior')
COLUMNS = ('structure', 'label', 'voxel_count', 'volume_ml', 'mean_mri_au')
WEIGHTS = {**{f'{disc}_{kind}': weight for disc in DISCS for kind, weight in
             [('dice', 12), ('coverage', 8), ('anterior', 2), ('middle', 2), ('posterior', 2)]},
           'minimum_middle': 2, 'workspace': 8, 'exchange': 4, 'reports': 6, 'provenance': 2}
OVERALL_WEIGHTS = {**WEIGHTS, 'provenance_schema': 1}
FACE = ndimage.generate_binary_structure(3, 1)
PALETTE = {1: ('Caudal Disc 1', (244, 111, 75)), 2: ('Caudal Disc 2', (102, 223, 148)),
           3: ('Caudal Disc 3', (82, 146, 243))}


class CandidateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CandidateError(message)


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def parse_integer(value):
    try:
        return int(value)
    except ValueError as error:
        raise CandidateError('Invalid integer') from error


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=no_duplicates,
                          parse_int=parse_integer,
                          parse_constant=lambda value: (_ for _ in ()).throw(CandidateError(f'Nonfinite {value}')))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise CandidateError(f'Invalid UTF-8 JSON: {path.name}') from error


def collection(output):
    if not output.exists():
        return 'Output directory missing'
    if not output.is_dir():
        return 'Output is not a directory'
    entries = {path.name: path for path in output.iterdir()}
    if entries.keys() != FILES:
        return f'Missing {sorted(FILES - entries.keys())}; extra {sorted(entries.keys() - FILES)}'
    for name, path in entries.items():
        if not path.is_file() or path.stat().st_size == 0:
            return f'Not a nonempty regular file: {name}'
    return None


def load_labels(path, image):
    try:
        labels_image = nib.load(path)
        require(len(labels_image.shape) == 3 and labels_image.shape == image.shape, 'Native shape required')
        require(labels_image.get_data_dtype().kind in 'iu', 'Integer scalar storage required')
        require(labels_image.header.get_xyzt_units()[0] == 'mm', 'Millimetre units required')
        sform, scode = labels_image.get_sform(coded=True)
        qform, qcode = labels_image.get_qform(coded=True)
        require(scode > 0 and np.allclose(sform, image.affine, atol=0.0001, rtol=0), 'Wrong sform')
        require(qcode == 0 or np.allclose(qform, image.affine, atol=0.0001, rtol=0), 'Wrong coded qform')
        require(np.allclose(labels_image.affine, image.affine, atol=0.0001, rtol=0), 'Wrong effective affine')
        labels = np.asarray(labels_image.dataobj)
        require(np.isin(labels, (0, 1, 2, 3)).all(), 'Illegal label value')
        return labels.astype(np.uint8)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError,
            EOFError, gzip.BadGzipFile, zlib.error, struct.error) as error:
        raise CandidateError(f'Unreadable NIfTI: {error}') from error
    except OSError as error:
        if error.errno is None and re.match(r'^Expected [0-9]+ bytes, got [0-9]+ bytes from ', str(error)):
            raise CandidateError(f'Truncated NIfTI voxel payload: {error}') from error
        raise


def longest_run(samples):
    edges = np.flatnonzero(np.diff(np.r_[False, samples, False]))
    return int(np.max(edges[1::2] - edges[::2], initial=0))


def profile(mask, affine):
    codes = nib.aff2axcodes(affine)
    axes = tuple(next(axis for axis, code in enumerate(codes) if code in pair) for pair in ('LR', 'AP', 'SI'))
    lr_axis, ap_axis, si_axis = axes
    counts = mask.sum(axis=tuple(axis for axis in range(3) if axis != lr_axis), dtype=np.int64)
    total = int(counts.sum())
    answer = {'sagittal_index': None, 'span_columns': 0,
              'profile_mm': dict.fromkeys(REGIONS), 'columns_per_region': dict.fromkeys(REGIONS, 0)}
    if total == 0:
        return answer
    cumulative = np.cumsum(counts)
    lower = int(np.searchsorted(cumulative, (total - 1) // 2 + 1))
    upper = int(np.searchsorted(cumulative, total // 2 + 1))
    sagittal = (lower + upper + 1) // 2
    answer['sagittal_index'] = sagittal
    plane = np.transpose(mask, axes)[sagittal]
    if codes[ap_axis] == 'A':
        plane = plane[::-1]
    occupied = np.flatnonzero(plane.any(axis=1))
    if not occupied.size:
        return answer
    columns = plane[occupied[0]:occupied[-1] + 1]
    span = len(columns)
    regions = np.minimum(2, 3 * (2 * np.arange(span) + 1) // (2 * span))
    heights = np.asarray([longest_run(column) for column in columns], dtype=np.float64)
    heights *= np.linalg.norm(affine[:3, si_axis])
    answer['span_columns'] = span
    for index, region in enumerate(REGIONS):
        selected = regions == index
        answer['columns_per_region'][region] = int(selected.sum())
        answer['profile_mm'][region] = float(heights[selected].mean()) if selected.any() else None
    return answer


def reports(labels, image):
    signal = np.asarray(image.dataobj)
    volume = abs(float(np.linalg.det(image.affine[:3, :3])))
    qc = {'task_id': 'MEDSEG-QC-057', 'voxel_volume_mm3': volume,
          'native_axcodes': list(nib.aff2axcodes(image.affine)), 'discs': {}}
    rows = []
    for label, disc in enumerate(DISCS, 1):
        mask = labels == label
        count = int(mask.sum())
        centroid = None
        components = 0
        if count:
            means = []
            bounds = []
            for axis in range(3):
                marginal = mask.sum(axis=tuple(other for other in range(3) if other != axis), dtype=np.int64)
                occupied = np.flatnonzero(marginal)
                bounds.append(slice(int(occupied[0]), int(occupied[-1]) + 1))
                means.append(float(np.dot(marginal, np.arange(len(marginal), dtype=np.float64)) / count))
            centroid = nib.affines.apply_affine(image.affine, means).tolist()
            components = int(ndimage.label(mask[tuple(bounds)], structure=np.ones((3, 3, 3), dtype=bool))[1])
        mean = float(np.mean(signal[mask], dtype=np.float64)) if count else None
        rows.append((disc, label, count, count * volume / 1000, mean))
        qc['discs'][disc] = {'voxel_count': count, 'components_26': components,
                             'centroid_ras_mm': centroid, **profile(mask, image.affine)}
    middles = [(qc['discs'][disc]['profile_mm']['middle'], index, disc) for index, disc in enumerate(DISCS)
               if qc['discs'][disc]['profile_mm']['middle'] is not None]
    qc['minimum_middle_thickness_level'] = min(middles)[2] if middles else None
    return rows, qc


def tree_equal(expected, actual):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and list(expected) == list(actual) and all(
            tree_equal(value, actual[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            tree_equal(left, right) for left, right in zip(expected, actual))
    if type(expected) is float:
        if type(actual) not in (float, int):
            return False
        try:
            return math.isfinite(actual) and abs(expected - actual) <= 0.001
        except OverflowError:
            return False
    return type(actual) is type(expected) and actual == expected


def check_reports(output, rows, qc):
    try:
        with (output / 'measurements.csv').open(encoding='utf-8-sig', newline='') as stream:
            data = list(csv.reader(stream, strict=True))
        require(len(data) == 4 and tuple(data[0]) == COLUMNS, 'CSV header/row count')
        for actual, expected in zip(data[1:], rows):
            require(len(actual) == 5, 'CSV row width')
            for column, text, value in zip(COLUMNS, actual, expected):
                if value is None:
                    require(text == '', 'Empty-class mean must be empty')
                elif type(value) is float:
                    number = float(text)
                    require(math.isfinite(number) and abs(number - value) <= (0.01 if column == 'mean_mri_au' else 0.001),
                            f'CSV {column} differs')
                elif type(value) is int:
                    numeric = text.strip()
                    require(re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', numeric) is not None
                            and Decimal(numeric) == value, f'CSV {column} differs')
                else:
                    require(text == value, f'CSV {column} differs')
    except (UnicodeError, csv.Error, ValueError, InvalidOperation) as error:
        raise CandidateError(f'Invalid CSV: {error}') from error
    require(tree_equal(qc, read_json(output / 'qc_report.json')), 'QC schema or recomputed values differ')


def check_provenance(output, manifest):
    actual = read_json(output / 'provenance.json')
    require(isinstance(actual, dict), 'Provenance must be an object')
    method = actual.get('method')
    require(isinstance(method, str) and bool(method.strip()), 'Documented method missing')
    expected = {'software': 'ITK-SNAP', 'software_version': '4.4.0', 'build': '20250909',
                'mri_sha256': manifest['mri_sha256'], 'initial_labels_sha256': manifest['initial_labels_sha256']}
    require(all(actual.get(key) == value for key, value in expected.items()), 'Provenance source hashes or software identity differ')
    return method


def check_provenance_schema(output, manifest):
    actual = read_json(output / 'provenance.json')
    require(isinstance(actual, dict) and isinstance(actual.get('method'), str), 'Provenance object/string types')
    expected = {key: manifest[key] for key in ('task_id', 'revision', 'case')}
    expected.update(software='ITK-SNAP', software_version='4.4.0', build='20250909',
                    mri_sha256=manifest['mri_sha256'], initial_labels_sha256=manifest['initial_labels_sha256'],
                    method=actual['method'], transforms=[])
    require(list(actual) == list(expected) and actual == expected, 'Provenance schema or identity differs')


def surface(mask):
    return mask & ~ndimage.binary_erosion(mask, structure=FACE)


def coverage(reference, candidate, affine, radius=1.75):
    reference_surface = surface(reference)
    candidate_surface = surface(candidate)
    reference_indices = np.argwhere(reference_surface)
    candidate_flat = np.flatnonzero(candidate_surface)
    if not len(reference_indices) or not len(candidate_flat):
        return 0.0
    tree = cKDTree(nib.affines.apply_affine(affine, reference_indices))
    hits = 0
    tolerance = np.nextafter(radius, np.inf)
    for start in range(0, len(candidate_flat), 250000):
        indices = np.column_stack(np.unravel_index(candidate_flat[start:start + 250000], candidate.shape))
        distances = tree.query(nib.affines.apply_affine(affine, indices), distance_upper_bound=tolerance)[0]
        hits += int(np.isfinite(distances).sum())
    inverse = np.linalg.inv(affine[:3, :3])
    limits = np.ceil(radius * np.linalg.norm(inverse, axis=1)).astype(int)
    offsets = [np.asarray(offset) for offset in itertools.product(*(range(-limit, limit + 1) for limit in limits))
               if np.linalg.norm(affine[:3, :3] @ offset) <= tolerance]
    matched = np.zeros(len(reference_indices), dtype=bool)
    shape = np.asarray(candidate.shape)
    for offset in offsets:
        indices = reference_indices + offset
        valid = ((indices >= 0) & (indices < shape)).all(axis=1)
        selected = indices[valid]
        matched[valid] |= candidate_surface[tuple(selected.T)]
    return (hits + int(matched.sum())) / (len(reference_indices) + len(candidate_flat))


def band(value, full, partial):
    if not all(math.isfinite(number) for number in (value, full, partial)) or full <= partial:
        raise ValueError('Continuous score requires finite values and ordered anchors')
    return min(1.0, max(0.0, 0.5 + (value - partial) / (2 * (full - partial))))


def thickness_score(error, dice):
    if not math.isfinite(dice) or not 0 <= dice <= 1:
        raise ValueError('Invalid Dice metric')
    if error is None:
        return 0.0
    if not math.isfinite(error) or error < 0:
        raise ValueError('Invalid thickness error')
    support = min(1.0, max(0.0, (dice - 0.70) / (0.74 - 0.70)))
    return band(-error, -1.2, -2.4) * support


def anatomy(reference, candidate, image, reference_qc, candidate_qc):
    scores, metrics = {}, {}
    for label, disc in enumerate(DISCS, 1):
        truth, submitted = reference == label, candidate == label
        dice = 2 * int((truth & submitted).sum()) / (int(truth.sum()) + int(submitted.sum()))
        cov = coverage(truth, submitted, image.affine)
        scores[f'{disc}_dice'] = band(dice, 0.90, 0.80)
        scores[f'{disc}_coverage'] = band(cov, 0.90, 0.76)
        errors = {}
        for region in REGIONS:
            expected = reference_qc['discs'][disc]['profile_mm'][region]
            actual = candidate_qc['discs'][disc]['profile_mm'][region]
            error = abs(expected - actual) if expected is not None and actual is not None else None
            errors[region] = error
            scores[f'{disc}_{region}'] = thickness_score(error, dice)
        metrics[disc] = {'dice': dice, 'coverage': cov, 'thickness_errors_mm': errors,
                         'profile_mm': candidate_qc['discs'][disc]['profile_mm']}
    return scores, metrics


def check_minimum_middle(output, candidate_qc, metrics):
    require(all(metrics[disc]['dice'] >= 0.74 and metrics[disc]['profile_mm']['middle'] is not None
                for disc in DISCS), 'Minimum-middle overlap or defined-profile prerequisite not met')
    actual = read_json(output / 'qc_report.json')
    require(isinstance(actual, dict) and 'minimum_middle_thickness_level' in actual
            and actual['minimum_middle_thickness_level'] == candidate_qc['minimum_middle_thickness_level'],
            'Reported minimum does not match the submitted contours')


def workspace_structure(output, manifest):
    for filename, key in [('mri.nii.gz', 'mri_sha256'), ('initial_labels.nii.gz', 'initial_labels_sha256')]:
        require(sha256(output / filename) == manifest[key], f'Changed original {filename}')
    try:
        text = (output / 'final.itksnap').read_text(encoding='utf-8-sig')
        root = ElementTree.fromstring(text)
    except (UnicodeError, ElementTree.ParseError) as error:
        raise CandidateError(f'Unreadable workspace XML: {error}') from error
    layers = root.find("folder[@key='Layers']")
    require(layers is not None, 'Workspace layers missing')
    layer_nodes = layers.findall('folder')
    expected = [('MainRole', 'mri.nii.gz'), ('SegmentationRole', 'initial_labels.nii.gz'),
                ('SegmentationRole', 'final_labels.nii.gz')]
    require(len(layer_nodes) == 3, 'Workspace needs exactly three layers')
    layer_indices = [re.fullmatch(r'Layer\[([0-9]+)\]', layer.get('key', '')) for layer in layer_nodes]
    require(all(match is not None for match in layer_indices), 'Invalid native layer identifiers')
    indexed = {parse_integer(match.group(1)): layer for match, layer in zip(layer_indices, layer_nodes)}
    require(set(indexed) == {0, 1, 2}, 'Native layer indices must be 0, 1, 2')
    layer_nodes = [indexed[index] for index in range(3)]
    for layer, (role, filename) in zip(layer_nodes, expected):
        entries = {entry.get('key'): entry.get('value') for entry in layer.findall('entry')}
        require(entries.get('Role') == role and entries.get('AbsolutePath', '').replace('\\', '/').split('/')[-1] == filename,
                'Incorrect layer role, filename or ordering')
    require(not any('transform' in node.get('key', '').lower() for node in root.iter()), 'Workspace includes transform')
    metadata = layer_nodes[0].find("folder[@key='ProjectMetaData']")
    require(metadata is not None, 'Main-layer project metadata missing')
    table = metadata.find("folder[@key='IRIS']/folder[@key='LabelTable']")
    require(table is not None, 'Active workspace palette missing')
    palette = {}
    try:
        dimensions = metadata.find("folder[@key='Files']/folder[@key='Grey']/entry[@key='Dimensions']")
        require(dimensions is None or tuple(map(int, dimensions.get('value', '').split())) == tuple(manifest['shape_ijk']),
                'Mismatched metadata dimensions would prevent native palette restoration')
        count_entry = table.find("entry[@key='NumberOfElements']")
        count = int(count_entry.get('value', '0')) if count_entry is not None else 0
        require(count >= 0, 'Invalid native palette element count')
        elements = {}
        for node in table.findall('folder'):
            match = re.fullmatch(r'Element\[(0|[1-9][0-9]*)\]', node.get('key', ''))
            if match is not None and int(match.group(1)) < count:
                position = int(match.group(1))
                require(position not in elements, 'Duplicate native palette element')
                elements[position] = node
        for position in sorted(elements):
            values = {entry.get('key'): entry.get('value') for entry in elements[position].findall('entry')}
            index = int(values.get('Index', '0'))
            require(index >= 0, 'Negative palette label index')
            if index > 0:
                palette[index] = values
        require(set(palette) == {1, 2, 3}, 'Loaded palette classes differ')
        for index, (name, color) in PALETTE.items():
            values = palette[index]
            flags = tuple(map(int, values.get('Flags', '0 0').split()))
            require(values.get('Label') == name and tuple(map(int, values.get('Color', '').split())) == color
                    and int(values.get('Alpha', '255')) == 255 and len(flags) == 2 and all(flag > 0 for flag in flags),
                    f'Loaded palette class {index} differs')
    except (KeyError, ValueError, TypeError) as error:
        raise CandidateError(f'Invalid workspace palette: {error}') from error


def native_command(arguments, scratch, name):
    result = subprocess.run(arguments, cwd=scratch, capture_output=True, timeout=120)
    (scratch / f'{name}.log').write_bytes(result.stdout + result.stderr)
    if result.returncode < 0 or result.returncode in (126, 127):
        raise RuntimeError(f'Native tool failed ({result.returncode}): {result.stderr.decode(errors="replace")}')
    if result.returncode:
        message = (result.stdout + result.stderr).decode(errors='replace')
        infrastructure_markers = ('input/output error', 'permission denied', 'no space left on device',
                                  'cannot allocate memory', 'bad_alloc', 'resource temporarily unavailable',
                                  'error while loading shared libraries')
        if any(marker in message.lower() for marker in infrastructure_markers):
            raise RuntimeError(f'Native execution/I/O failure in {name}: {message}')
        candidate_markers = ('Unable to read', 'Could not read', 'Failed to read', 'Error reading',
                             'Cannot read', 'Unable to load', 'No ImageIO', 'not a valid', 'Could not find')
        if any(marker.lower() in message.lower() for marker in candidate_markers):
            raise CandidateError(f'{name}: {message[:1600]}')
        raise RuntimeError(f'Unclassified native tool failure in {name}: {message}')
    return result.stdout.decode('utf-8', errors='replace')


def workspace_native(output, scratch):
    relocated = scratch / 'disjoint' / 'relocated'
    relocated.mkdir(parents=True)
    for name in ('final.itksnap', 'mri.nii.gz', 'initial_labels.nii.gz', 'final_labels.nii.gz'):
        shutil.copyfile(output / name, relocated / name)
    listing = native_command(['itksnap-wt', '-i', str(relocated / 'final.itksnap'), '-layers-list'], scratch, 'workspace_reopen')
    normalized = listing.replace('\\', '/')
    positions = []
    for filename in ('mri.nii.gz', 'initial_labels.nii.gz', 'final_labels.nii.gz'):
        require(str(relocated / filename) in normalized, f'Native relocation did not bind {filename}')
        positions.append(normalized.index(str(relocated / filename)))
    require(positions == sorted(positions), 'Native reopened layer order differs')
    native_command(['c3d', str(relocated / 'mri.nii.gz'), str(relocated / 'initial_labels.nii.gz'),
                    str(relocated / 'final_labels.nii.gz'), '-info'], scratch, 'native_layers')


def exchange_structure(output, image, labels):
    path = output / 'final_labels.nrrd'
    try:
        with path.open('rb') as stream:
            header = nrrd.read_header(stream)
        require('data file' not in header and 'datafile' not in header, 'NRRD data must be embedded')
        require(header.get('dimension') == 3 and tuple(header.get('sizes', ())) == image.shape, 'NRRD shape differs')
        values, header = nrrd.read(str(path), index_order='F')
        require(values.ndim == 3 and np.array_equal(values, labels), 'NRRD values differ')
        directions = np.asarray(header.get('space directions'), dtype=float)
        origin = np.asarray(header.get('space origin'), dtype=float)
        require(directions.shape == (3, 3) and origin.shape == (3,), 'NRRD spatial coordinates missing')
        space = str(header.get('space', '')).lower()
        spaces = {'left-posterior-superior': (-1, -1, 1), 'lps': (-1, -1, 1),
                  'right-anterior-superior': (1, 1, 1), 'ras': (1, 1, 1),
                  'left-anterior-superior': (-1, 1, 1), 'las': (-1, 1, 1),
                  'right-posterior-superior': (1, -1, 1), 'rps': (1, -1, 1)}
        if space in spaces:
            affine = np.eye(4)
            affine[:3, :3] = np.asarray(spaces[space])[:, None] * directions.T
            affine[:3, 3] = np.asarray(spaces[space]) * origin
            require(np.allclose(affine, image.affine, atol=0.0001, rtol=0), 'NRRD affine differs')
    except (nrrd.NRRDError, UnicodeError, ValueError, EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise CandidateError(f'Invalid NRRD: {error}') from error


def exchange_native(output, image, labels, scratch):
    reopened = scratch / 'exchange.nii.gz'
    native_command(['c3d', str(output / 'final_labels.nrrd'), '-o', str(reopened)], scratch, 'nrrd_reopen')
    readback = nib.load(reopened)
    require(readback.shape == image.shape and np.allclose(readback.affine, image.affine, atol=0.0001, rtol=0)
            and np.array_equal(np.asarray(readback.dataobj), labels), 'Convert3D native readback differs')


def acceptance_points(scores, metrics):
    def acceptance_band(value, full, partial):
        return 1.0 if value >= full else 0.5 if value >= partial else 0.0

    total = sum(scores[name] * WEIGHTS[name] for name in
                ('minimum_middle', 'workspace', 'exchange', 'reports', 'provenance'))
    for disc in DISCS:
        dice = metrics[disc]['dice']
        total += WEIGHTS[f'{disc}_dice'] * acceptance_band(dice, 0.90, 0.80)
        total += WEIGHTS[f'{disc}_coverage'] * acceptance_band(metrics[disc]['coverage'], 0.90, 0.76)
        for region, error in metrics[disc]['thickness_errors_mm'].items():
            if error is not None and dice >= 0.74:
                total += WEIGHTS[f'{disc}_{region}'] * acceptance_band(-error, -1.2, -2.4)
    return total


def product_pass(scores, metrics, qc):
    return (acceptance_points(scores, metrics) >= 85
            and all(scores[name] == 1 for name in ('workspace', 'exchange', 'reports', 'provenance', 'provenance_schema'))
            and all(qc['discs'][disc]['voxel_count'] > 0 and metrics[disc]['dice'] >= 0.80
                    and metrics[disc]['coverage'] >= 0.76
                    and all(error is not None and error <= 2.4 for error in metrics[disc]['thickness_errors_mm'].values())
                    for disc in DISCS))


def inspect(output, reference, manifest, scratch, native=True):
    image = nib.load(reference / 'mri.nii.gz')
    truth = load_labels(reference / 'final_labels.nii.gz', image)
    require(set(np.unique(truth)) == {0, 1, 2, 3}, 'Protected reference is incomplete')
    reference_rows, reference_qc = reports(truth, image)
    check_reports(reference, reference_rows, reference_qc)
    for filename, key in [('mri.nii.gz', 'mri_sha256'), ('initial_labels.nii.gz', 'initial_labels_sha256')]:
        require(sha256(reference / filename) == manifest[key], 'Protected source hash differs')
    require(not load_labels(reference / 'initial_labels.nii.gz', image).any(), 'Protected blank is not empty')
    if native:
        preflight = scratch / 'preflight'
        preflight.mkdir()
        exchange_structure(reference, image, truth)
        exchange_native(reference, image, truth, preflight)
        workspace_structure(reference, manifest)
        workspace_native(reference, preflight)
    scores = dict.fromkeys((*WEIGHTS, 'provenance_schema'), 0.0)
    failure = collection(output)
    if failure:
        return {'scores': scores, 'failure': failure}
    try:
        labels = load_labels(output / 'final_labels.nii.gz', image)
    except CandidateError as error:
        return {'scores': scores, 'failure': str(error)}
    if not labels.any():
        return {'scores': scores, 'failure': 'Legal all-zero mask'}
    rows, qc = reports(labels, image)
    professional, metrics = anatomy(truth, labels, image, reference_qc, qc)
    scores.update(professional)
    diagnostics = {}
    method = None
    checks = {'minimum_middle': lambda: check_minimum_middle(output, qc, metrics),
              'workspace': lambda: workspace_structure(output, manifest),
              'exchange': lambda: exchange_structure(output, image, labels),
              'reports': lambda: check_reports(output, rows, qc),
              'provenance': lambda: check_provenance(output, manifest),
              'provenance_schema': lambda: check_provenance_schema(output, manifest)}
    for name, check in checks.items():
        try:
            result = check()
            if name == 'workspace' and native:
                workspace_native(output, scratch)
            elif name == 'exchange' and native:
                exchange_native(output, image, labels, scratch)
            elif name == 'provenance':
                method = result
            scores[name] = 1.0
            diagnostics[name] = 'Verified'
        except CandidateError as error:
            diagnostics[name] = str(error)
    return {'scores': scores, 'metrics': metrics, 'qc': qc, 'method': method, 'diagnostics': diagnostics}


def method_evidence(method):
    if len(method) <= 24000:
        return {'complete': True, 'text': method}
    excerpts = [{'offset': 0, 'text': method[:8000]}, {'offset': len(method) - 4000, 'text': method[-4000:]}]
    patterns = ('disc|sacrum|椎|骶', 'thick|profil|measur|厚|测', 'export|nrrd|nifti|导出|保存')
    for pattern in patterns:
        matches = itertools.islice(re.finditer(pattern, method, flags=re.IGNORECASE), 4)
        for match in matches:
            start = max(0, match.start() - 250)
            excerpts.append({'offset': start, 'text': method[start:start + 700]})
    return {'complete': False, 'total_characters': len(method), 'excerpts': excerpts,
            'note': 'Deterministically indexed documentation. Omitted repetition/length is not a defect.'}
