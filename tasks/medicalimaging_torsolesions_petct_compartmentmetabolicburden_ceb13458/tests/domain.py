import csv
import gzip
import hashlib
import json
import math
import re
import shutil
import subprocess
import zlib
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.etree import ElementTree

import nibabel as nib
import numpy as np
import nrrd
from scipy import ndimage


FILES = frozenset(('final.itksnap', 'suv.nii.gz', 'ct_resampled.nii.gz',
                   'final_labels.nii.gz', 'final_labels.nrrd', 'measurements.csv',
                   'qc_report.json', 'provenance.json'))
ROWS = ('torso_union', 'superior_compartment', 'inferior_compartment')
COLS = ('structure', 'voxel_count', 'metabolic_tumour_volume_ml', 'mean_suvbw',
        'max_suvbw', 'total_lesion_glycolysis_suvbw_ml', 'mean_ct_hu')
WEIGHTS = {f'{compartment}_{metric}': weight
           for compartment in ('superior', 'inferior')
           for metric, weight in [('dice', 18), ('coverage', 9), ('mtv', 5), ('tlg', 5), ('suvmax', 3)]}
WEIGHTS.update(workspace=8, exchange=4, reports=6, provenance=2)
FACE = ndimage.generate_binary_structure(3, 1)


class CandidateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CandidateError(message)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def text(path):
    try:
        return Path(path).read_text(encoding='utf-8-sig')
    except UnicodeDecodeError as error:
        raise CandidateError('Not UTF-8 text') from error


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def bad_constant(value):
    raise CandidateError(f'Nonfinite JSON constant: {value}')


def read_json(path):
    try:
        return json.loads(text(path), object_pairs_hook=unique_object, parse_constant=bad_constant)
    except json.JSONDecodeError as error:
        raise CandidateError('Invalid JSON') from error


def inventory(folder):
    if not folder.exists():
        raise CandidateError('Output directory is missing')
    require(folder.is_dir(), 'Output is not a directory')
    entries = {entry.name: entry for entry in folder.iterdir()}
    require(set(entries) == FILES,
            f'Inventory mismatch; missing={sorted(FILES - entries.keys())}, '
            f'extra={sorted(entries.keys() - FILES)}')
    for name, entry in entries.items():
        require(entry.is_file() and entry.stat().st_size > 0, f'Not a positive-size file: {name}')


def nifti(path):
    try:
        image = nib.load(path)
        data = np.asanyarray(image.dataobj)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError,
            EOFError, gzip.BadGzipFile, zlib.error, ValueError) as error:
        raise CandidateError(f'Unreadable NIfTI: {error}') from error
    except OSError as error:
        if error.errno is None and 'Expected' in str(error) and 'bytes' in str(error):
            raise CandidateError('Truncated NIfTI payload') from error
        raise
    return image, data


def label_grid(path, source):
    image, labels = nifti(path)
    require(image.shape == source.shape and len(image.shape) == 3, 'NIfTI IJK shape')
    require(image.get_data_dtype().kind in 'iu', 'Label storage must be scalar integer')
    require(image.header.get_xyzt_units()[0] == 'mm', 'Label physical units must be mm')
    require(np.allclose(image.affine, source.affine, atol=0.0001, rtol=0), 'Effective affine')
    sform, code = image.get_sform(coded=True)
    require(code > 0 and np.allclose(sform, source.affine, atol=0.0001, rtol=0), 'sform')
    qform, code = image.get_qform(coded=True)
    require(code == 0 or np.allclose(qform, source.affine, atol=0.0001, rtol=0), 'qform')
    require(np.all((labels == 0) | (labels == 1) | (labels == 2)), 'Illegal label samples')
    return labels.astype(np.uint8, copy=False)


def cropped(mask):
    slices = []
    for axis in range(3):
        positions = np.flatnonzero(mask.any(axis=tuple(other for other in range(3) if other != axis)))
        if not len(positions):
            return mask[0:0, 0:0, 0:0], (0, 0, 0)
        slices.append(slice(int(positions[0]), int(positions[-1]) + 1))
    return mask[tuple(slices)], tuple(section.start for section in slices)


def statistics(labels, suv, hu, affine, plane):
    voxel_volume = abs(float(np.linalg.det(affine[:3, :3])))
    qc = {'task_id': 'MEDSEG-QC-058', 'voxel_volume_mm3': voxel_volume,
          'cut_plane_s_mm': plane, 'structures': {}}
    rows = []
    superior = side_grid(labels.shape, affine, plane)
    for code, name in enumerate(ROWS):
        mask = labels != 0 if code == 0 else labels == code
        count = int(np.count_nonzero(mask))
        volume = count * voxel_volume / 1000
        if count:
            values = suv[mask]
            mean = float(np.mean(values, dtype=np.float64))
            maximum = float(np.max(values))
            ctmean = float(np.mean(hu[mask], dtype=np.float64))
            ijk = []
            for axis in range(3):
                counts = mask.sum(axis=tuple(other for other in range(3) if other != axis), dtype=np.int64)
                ijk.append(float(np.dot(np.arange(mask.shape[axis], dtype=np.float64), counts) / count))
            centroid = nib.affines.apply_affine(affine, ijk).tolist()
            block, unused_offset = cropped(mask)
            components = int(ndimage.label(block, structure=np.ones((3, 3, 3)))[1])
        else:
            mean = maximum = ctmean = centroid = None
            components = 0
        wrong = None if code == 0 else int(np.count_nonzero(mask & (~superior if code == 1 else superior)))
        rows.append((name, count, volume, mean, maximum, 0.0 if mean is None else mean * volume, ctmean))
        qc['structures'][name] = {'voxel_count': count, 'components_26': components,
                                   'centroid_ras_mm': centroid, 'wrong_side_voxels': wrong}
    return rows, qc


def side_grid(shape, affine, plane):
    coordinates = np.ogrid[tuple(slice(0, size) for size in shape)]
    return sum(coordinates[axis] * affine[2, axis] for axis in range(3)) + affine[2, 3] >= plane


def coverage(candidate, reference, affine):
    if not candidate.any() or not reference.any():
        return 0.0
    union, offset = cropped(candidate | reference)
    box = tuple(slice(start, start + size) for start, size in zip(offset, union.shape))
    candidate = candidate[box]
    reference = reference[box]
    candidate_border = candidate & ~ndimage.binary_erosion(candidate, structure=FACE, border_value=0)
    reference_border = reference & ~ndimage.binary_erosion(reference, structure=FACE, border_value=0)
    count = int(candidate_border.sum()) + int(reference_border.sum())
    basis = affine[:3, :3]
    lengths = np.linalg.norm(basis, axis=0)
    if not np.allclose(basis.T @ basis, np.diag(lengths ** 2), rtol=0, atol=1e-8):
        raise RuntimeError('Evaluator source lattice is not orthogonal')
    distances = ndimage.distance_transform_edt(~reference_border, sampling=lengths)
    near = int(np.count_nonzero(distances[candidate_border] <= np.nextafter(4.0, np.inf)))
    del distances
    distances = ndimage.distance_transform_edt(~candidate_border, sampling=lengths)
    near += int(np.count_nonzero(distances[reference_border] <= np.nextafter(4.0, np.inf)))
    return near / count


def overlap_band(value, full, zero):
    if not math.isfinite(value):
        return 0.0
    return min(1.0, max(0.0, (value - zero) / (full - zero)))


def error_band(error, full, zero, dice):
    if error is None or not math.isfinite(error) or not math.isfinite(dice):
        return 0.0
    agreement = min(1.0, max(0.0, (zero - error) / (zero - full)))
    eligibility = min(1.0, max(0.0, dice / 0.74))
    return agreement * eligibility


def professional(labels, truth, affine, rows, reference_rows, qc, adjudicated=None):
    scores = {}
    findings = {}
    for code, prefix in enumerate(('superior', 'inferior'), 1):
        candidate = labels == code
        reference = truth == code
        denominator = int(candidate.sum()) + int(reference.sum())
        dice = 2 * int(np.count_nonzero(candidate & reference)) / denominator if denominator else 0.0
        boundary = coverage(candidate, reference, affine)
        scores[prefix + '_dice'] = overlap_band(dice, 0.88, 0.78)
        scores[prefix + '_coverage'] = overlap_band(boundary, 0.90, 0.78)
        supported = (adjudicated or {}).get(prefix, {})
        for metric in ('dice', 'coverage'):
            if supported.get(metric, False):
                scores[prefix + '_' + metric] = 1.0
        record = {'dice': dice, 'coverage': boundary,
                  'dice_image_supported': bool(supported.get('dice', False)),
                  'coverage_image_supported': bool(supported.get('coverage', False)),
                  'wrong_side_voxels': qc['structures'][ROWS[code]]['wrong_side_voxels']}
        for metric, column, full, zero in [('mtv', 2, .12, .22), ('tlg', 5, .12, .24),
                                           ('suvmax', 4, .08, .16)]:
            expected = reference_rows[code][column]
            actual = rows[code][column]
            relative = None if actual is None else abs(actual - expected) / expected
            record[metric + '_relative_error'] = relative
            eligibility = max(dice, .74) if supported.get('dice', False) else dice
            scores[prefix + '_' + metric] = error_band(relative, full, zero, eligibility)
        findings[prefix] = record
    return scores, findings


def same_tree(expected, actual):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and list(expected) == list(actual) and all(
            same_tree(value, actual[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            same_tree(left, right) for left, right in zip(expected, actual))
    if type(expected) is float:
        return type(actual) in (int, float) and math.isfinite(actual) and abs(actual - expected) <= .001
    return type(actual) is type(expected) and actual == expected


def reports(folder, rows, qc):
    try:
        actual = list(csv.reader(text(folder / 'measurements.csv').splitlines(), strict=True))
    except csv.Error as error:
        raise CandidateError('Malformed CSV') from error
    require(len(actual) == 4 and tuple(actual[0]) == COLS, 'CSV ordered schema')
    for submitted, expected in zip(actual[1:], rows):
        require(len(submitted) == len(COLS), 'CSV row width')
        for key, value, target in zip(COLS, submitted, expected):
            if target is None:
                require(value == '', f'CSV {key} must be empty')
            elif isinstance(target, str):
                require(value == target, 'CSV row key/order')
            elif key == 'voxel_count':
                require(re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',
                                     value.strip()) is not None, 'CSV numeric count notation')
                try:
                    number = Decimal(value)
                except InvalidOperation as error:
                    raise CandidateError('CSV voxel_count must be an exact integer') from error
                require(number.is_finite() and number == target, 'CSV exact voxel_count')
            else:
                require(re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',
                                     value.strip()) is not None, f'CSV numeric notation: {key}')
                try:
                    number = float(value)
                except ValueError as error:
                    raise CandidateError(f'CSV {key} must be numeric') from error
                tolerance = 0 if key == 'voxel_count' else .01 if key == 'mean_ct_hu' else .001
                require(math.isfinite(number) and abs(number - target) <= tolerance, f'CSV {key}')
    require(same_tree(qc, read_json(folder / 'qc_report.json')), 'QC schema, types, order or values')


def provenance(folder, manifest):
    actual = read_json(folder / 'provenance.json')
    require(isinstance(actual, dict), 'Provenance object')
    method = actual.get('method')
    require(isinstance(method, str) and bool(method.strip()), 'Nonempty actual method')
    expected = {key: manifest[key] for key in ('task_id', 'revision', 'case')}
    expected.update(software='ITK-SNAP', software_version='4.4.0', build='20250909')
    expected.update({key: manifest[key] for key in ('suv_sha256', 'ct_resampled_sha256', 'initial_labels_sha256')})
    expected.update(method=method, transforms=[])
    require(same_tree(expected, actual), 'Provenance ordered schema/identity/hashes/transforms')
    return method


def workspace_metadata(folder, manifest):
    for name, key in [('suv.nii.gz', 'suv_sha256'), ('ct_resampled.nii.gz', 'ct_resampled_sha256')]:
        require(sha(folder / name) == manifest[key], f'Original source hash: {name}')
    document = text(folder / 'final.itksnap')
    require('<!ENTITY' not in document.upper() and ' SYSTEM ' not in document.upper(), 'External XML resources')
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as error:
        raise CandidateError('Invalid ITK-SNAP registry XML') from error
    require(root.tag == 'registry', 'Workspace registry root')
    layers = root.find("folder[@key='Layers']")
    require(layers is not None and len(layers.findall('folder')) == 3, 'Three native layers required')
    saved = root.find("entry[@key='SaveLocation']")
    require(saved is not None and bool(saved.get('value')), 'Workspace SaveLocation')
    saved_path = saved.get('value').replace('\\', '/')
    path_type = PureWindowsPath if re.match(r'^[A-Za-z]:', saved_path) else PurePosixPath
    saved_path = path_type(saved_path)
    expected_layers = [('MainRole', 'suv.nii.gz'), ('OverlayRole', 'ct_resampled.nii.gz'),
                       ('SegmentationRole', 'final_labels.nii.gz')]
    ordered_layers = sorted(layers.findall('folder'), key=lambda layer: layer.get('key', ''))
    for index, (layer, (role, filename)) in enumerate(zip(ordered_layers, expected_layers)):
        require(layer.get('key') == f'Layer[{index:03d}]', 'Native layer ordering')
        entries = {entry.get('key'): entry.get('value') for entry in layer.findall('entry')}
        require(entries.get('Role') == role, 'Native layer role/order')
        require(bool(entries.get('AbsolutePath')), 'Layer file path')
        path = path_type(entries['AbsolutePath'].replace('\\', '/'))
        require(path.name == filename and (path.parent == saved_path or path.parent == path_type('.')),
                'Co-located layer identity')
        native_identity_transform(layer)
    segmentation_visibility(ordered_layers[0])
    tables = layers.findall(".//folder[@key='LabelTable']")
    require(len(tables) == 1, 'Native label palette')
    count_entry = tables[0].find("entry[@key='NumberOfElements']")
    require(count_entry is not None, 'Native palette length')
    try:
        count = int(count_entry.get('value', ''))
    except ValueError as error:
        raise CandidateError('Invalid native palette length') from error
    elements = tables[0].findall('folder')
    require(count == len(elements), 'Native palette length disagrees with elements')
    require({element.get('key') for element in elements} == {f'Element[{index}]' for index in range(count)},
            'Native palette element indexing')
    actual = {}
    for element in elements:
        entries = {entry.get('key'): entry.get('value') for entry in element.findall('entry')}
        try:
            index = int(entries.get('Index', ''))
        except ValueError as error:
            raise CandidateError('Invalid native palette index') from error
        if index != 0:
            require(str(index) not in actual, 'Duplicate label palette identity')
            actual[str(index)] = entries
    require(set(actual) == {'1', '2'}, 'Supplied palette label identities')
    for code, color in [('1', '235 98 70'), ('2', '79 203 224')]:
        require(code in actual, 'Both palette classes')
        entry = actual[code]
        require(entry.get('Label') == manifest['label_map'][code], 'Palette label names')
        try:
            rgb = tuple(int(value) for value in entry.get('Color', '').split())
            alpha = int(entry.get('Alpha', '255'))
            flags = tuple(int(value) for value in entry.get('Flags', '').split())
        except ValueError as error:
            raise CandidateError('Invalid native palette numeric field') from error
        require(rgb == tuple(map(int, color.split())), 'Palette colors')
        require(alpha == 255 and len(flags) == 2 and all(value > 0 for value in flags),
                'Palette opacity and visibility')
    return expected_layers


def segmentation_visibility(main_layer):
    target = 'ProjectMetaData.IRIS.LabelState.SegmentationAlpha'
    value = '0.5'
    pending = [(main_layer, '')]
    while pending:
        node, prefix = pending.pop()
        if node.tag == 'entry' and prefix + node.get('key', '') == target:
            value = node.get('value', '')
        else:
            for child in reversed(list(node)):
                if child.tag == 'folder':
                    pending.append((child, prefix + child.get('key', '') + '.'))
                elif child.tag == 'entry':
                    pending.append((child, prefix))
    try:
        alpha = float(value)
    except ValueError as error:
        raise CandidateError('Invalid native overall segmentation opacity') from error
    require(math.isfinite(alpha) and 0 < alpha <= 1,
            'Overall segmentation display must be visible (0 < SegmentationAlpha <= 1)')


def native_identity_transform(layer):
    transform = layer.find("folder[@key='ImageTransform']")
    if transform is None:
        return
    values = {}

    def collect(node, prefix=''):
        for entry in node.findall('entry'):
            values[prefix + entry.get('key', '')] = entry.get('value', '')
        for folder in node.findall('folder'):
            collect(folder, prefix + folder.get('key', '') + '.')

    collect(transform)
    flag = values.get('IsIdentity', '1').strip().lower()
    require(flag in ('0', '1', 'true', 'false'), 'Invalid native identity flag')
    if flag in ('1', 'true'):
        return
    for row in range(3):
        fields = [(f'Offset.Element[{row}]', 0)]
        fields.extend((f'Matrix.Element[{row}][{column}]', int(row == column)) for column in range(3))
        for key, expected in fields:
            try:
                value = float(values.get(key, expected))
            except ValueError as error:
                raise CandidateError('Invalid native transform coefficient') from error
            require(math.isfinite(value) and value == expected, 'Nonidentity native layer transform')


def command(arguments, directory, name, timeout=120):
    result = subprocess.run([str(value) for value in arguments], cwd=directory,
                            capture_output=True, text=True, timeout=timeout)
    (directory / f'{name}.log').write_text(result.stdout + result.stderr)
    if result.returncode:
        diagnostic = result.stdout + result.stderr
        for filename in ('gui.log', 'xvfb.log'):
            if (directory / filename).is_file():
                diagnostic += '\n' + filename + ':\n' + (directory / filename).read_text(errors='replace')[-4000:]
        raise RuntimeError(f'Native tool {name} exited {result.returncode}: {diagnostic[-10000:]}')
    return result.stdout


def native_workspace(folder, manifest, evidence):
    expected = workspace_metadata(folder, manifest)
    relocated = evidence / 'relocated'
    relocated.mkdir()
    for name in ('final.itksnap', 'suv.nii.gz', 'ct_resampled.nii.gz', 'final_labels.nii.gz'):
        shutil.copyfile(folder / name, relocated / name)
    result = command(['itksnap-wt', '-i', relocated / 'final.itksnap', '-layers-list'],
                     evidence, 'workspace-reopen')
    normalized = result.replace('\\', '/')
    require(all(str(relocated / name) in normalized for role, name in expected),
            'Relocated native layer bindings')
    return relocated / 'final.itksnap'


def exchange(folder, source, labels, evidence):
    filename = folder / 'final_labels.nrrd'
    with filename.open('rb') as stream:
        magic = stream.readline()
        require(magic.startswith(b'NRRD000'), 'NRRD magic')
        header = {}
        for line in stream:
            if not line.strip():
                break
            if line.startswith(b'#') or b':' not in line:
                continue
            key, value = line.split(b':', 1)
            header[key.strip().lower()] = value.strip()
    require(b'data file' not in header and b'datafile' not in header, 'Detached NRRD payload')
    try:
        dimensions = int(header.get(b'dimension', b''))
    except ValueError as error:
        raise CandidateError('Invalid NRRD dimension') from error
    require(dimensions == 3, 'Scalar three-dimensional NRRD')
    try:
        sizes = tuple(map(int, header.get(b'sizes', b'').split()))
    except ValueError as error:
        raise CandidateError('Invalid NRRD sizes') from error
    require(sizes == source.shape, 'NRRD source IJK shape')
    output = evidence / 'nrrd-readback.nii.gz'
    result = subprocess.run(['c3d', str(filename), '-o', str(output)], capture_output=True,
                            text=True, timeout=120)
    (evidence / 'nrrd-readback.log').write_text(result.stdout + result.stderr)
    if result.returncode:
        diagnostic = result.stdout + result.stderr
        try:
            independent_data, independent_header = nrrd.read(filename)
        except (nrrd.NRRDError, ValueError, EOFError, zlib.error) as error:
            raise CandidateError('Independently confirmed malformed NRRD: ' + str(error)) from error
        require(np.array_equal(independent_data, labels), 'Independently confirmed NRRD label mismatch')
        raise RuntimeError('Convert3D failed on independently readable candidate data: ' + diagnostic[-2000:])
    image, data = nifti(output)
    require(image.shape == source.shape and np.allclose(image.affine, source.affine, atol=.0001, rtol=0),
            'NRRD read-back lattice')
    require(np.array_equal(data, labels), 'NRRD read-back labels')


def product_pass(scores, findings, qc):
    return bool(sum(scores[name] * weight for name, weight in WEIGHTS.items()) >= 85
                and all(scores[name] == 1 for name in ('workspace', 'exchange', 'reports', 'provenance'))
                and all(qc['structures'][name]['voxel_count'] > 0 for name in ROWS[1:])
                and all((item['dice'] >= .78 or item.get('dice_image_supported', False))
                        and (item['coverage'] >= .78 or item.get('coverage_image_supported', False))
                        and item['wrong_side_voxels'] == 0
                        and item['tlg_relative_error'] is not None and item['tlg_relative_error'] <= .24
                        for item in findings.values()))


def method_evidence(method):
    if len(method) <= 24000:
        return {'method': method, 'characters': len(method), 'omitted_characters': 0}
    fragments = [(0, method[:4000]), (len(method) - 4000, method[-4000:])]
    for expression in ('pet|fdg|ct|anatom', 'physiol|urinar|artifact', 'partition|plane|ras|t12',
                       'nrrd|export|workspace|itk'):
        match = re.search(expression, method, flags=re.I)
        offset = max(0, match.start() - 1000) if match else len(method) // 2
        fragments.append((offset, method[offset:offset + 4000]))
    return {'method_fragments': [{'offset': offset, 'text': value} for offset, value in fragments],
            'characters': len(method), 'selection': 'first/last plus four topic-centered fragments',
            'omitted_characters_at_least': max(0, len(method) - 24000)}
