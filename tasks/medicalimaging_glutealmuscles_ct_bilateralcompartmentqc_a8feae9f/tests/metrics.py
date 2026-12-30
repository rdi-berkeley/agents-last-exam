import gzip
import hashlib
import json
import math
import posixpath
import stat
import struct
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from xml.etree import ElementTree

import nibabel as nib
import numpy as np
from scipy import ndimage


LABELS = {1: 'gluteus_medius_left', 2: 'gluteus_medius_right',
          3: 'gluteus_minimus_left', 4: 'gluteus_minimus_right'}
FILES = {'scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'muscle_qc.json'}
MAX_BYTES = 2 * 1024 ** 3
SCORING_VERSION = 'continuous-anatomy-v2'
MEASUREMENTS = ('dice', 'surface_coverage')
ZERO_BOUNDARY = .75
FULL_BOUNDARY = .90


class InvalidCandidate(ValueError):
    pass


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(folder):
    try:
        mode = folder.lstat().st_mode
    except FileNotFoundError:
        return 'Missing output directory'
    if not stat.S_ISDIR(mode):
        return 'Output must be an ordinary directory'
    entries = {path.name: path.lstat() for path in folder.iterdir()}
    if set(entries) != FILES:
        return f'Wrong inventory: {sorted(entries)}'
    if any(not stat.S_ISREG(info.st_mode) or info.st_size == 0 for info in entries.values()):
        return 'All four outputs must be nonempty regular files, not links'
    if sum(info.st_size for info in entries.values()) > MAX_BYTES:
        return 'Output exceeds the public 2 GiB limit'
    return None


def labelmap(path, ct):
    try:
        aligned = lambda matrix: np.allclose(matrix, ct.affine, atol=1e-4, rtol=0)
        with Path(path).open('rb') as raw, gzip.GzipFile(fileobj=raw) as stream:
            header_size = stream.read(4)
            if len(header_size) != 4:
                raise InvalidCandidate('Truncated NIfTI header')
            sizes = {struct.unpack(order + 'i', header_size)[0] for order in ['<', '>']}
            if 348 in sizes:
                image_type = nib.Nifti1Image
            elif 540 in sizes:
                image_type = nib.Nifti2Image
            else:
                raise InvalidCandidate('Invalid NIfTI header size')
            stream.seek(0)
            image = image_type.from_file_map({'image': nib.FileHolder(fileobj=stream)})
            if (image.shape != ct.shape or len(image.shape) != 3
                    or not aligned(image.affine)
                    or image.header.get_xyzt_units()[0] != 'mm'
                    or not int(image.header['sform_code'])
                    or not aligned(image.get_sform())
                    or (int(image.header['qform_code']) and not aligned(image.get_qform()))):
                raise InvalidCandidate('NIfTI must preserve the exact CT grid and mm sform/qform')
            values = np.asanyarray(image.dataobj)
        if values.dtype.kind not in 'iuf' or not np.isin(values, [0, *LABELS]).all():
            raise InvalidCandidate('NIfTI values must be integral labels 0–4')
        return values.astype(np.uint8, copy=False)
    except (nib.filebasedimages.ImageFileError, nib.spatialimages.HeaderDataError,
            EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise InvalidCandidate(f'Invalid NIfTI: {error}') from error
    except OSError as error:
        if error.errno is None and 'Expected' in str(error):
            raise InvalidCandidate(f'Truncated NIfTI: {error}') from error
        raise


def boundary(mask):
    return mask & ~ndimage.binary_erosion(
        mask, structure=ndimage.generate_binary_structure(3, 1), border_value=0)


def occupied_slices(mask):
    slices = []
    for axis in range(3):
        occupied = np.flatnonzero(mask.any(axis=tuple(other for other in range(3) if other != axis)))
        slices.append(slice(int(occupied[0]), int(occupied[-1]) + 1))
    return tuple(slices)


def anatomy(candidate, reference, affine):
    basis = affine[:3, :3]
    spacing = np.linalg.norm(basis, axis=0)
    if not np.allclose(basis.T @ basis, np.diag(spacing ** 2), atol=1e-7):
        raise RuntimeError('Reference grid is not orthogonal')
    result = {}
    for label, name in LABELS.items():
        predicted = candidate == label
        expected = reference == label
        count = int(predicted.sum())
        reference_count = int(expected.sum())
        if reference_count == 0:
            raise RuntimeError(f'Empty protected reference: {name}')
        if count == 0:
            result[name] = {'dice': 0.0, 'surface_coverage': 0.0}
            continue
        crop = occupied_slices(predicted | expected)
        predicted = predicted[crop]
        expected = expected[crop]
        predicted_surface = boundary(predicted)
        expected_surface = boundary(expected)
        distance = ndimage.distance_transform_edt(~expected_surface, sampling=spacing)
        matches = int(np.count_nonzero(predicted_surface & (distance <= 2.5)))
        del distance
        distance = ndimage.distance_transform_edt(~predicted_surface, sampling=spacing)
        matches += int(np.count_nonzero(expected_surface & (distance <= 2.5)))
        del distance
        result[name] = {
            'dice': 2 * int(np.count_nonzero(predicted & expected)) / (count + reference_count),
            'surface_coverage': matches / int(predicted_surface.sum() + expected_surface.sum()),
        }
    return result


def qc(labels, ct, values):
    voxel_ml = abs(float(np.linalg.det(ct.affine[:3, :3]))) / 1000
    muscles = {}
    for label, name in LABELS.items():
        mask = labels == label
        count = int(mask.sum())
        components = int(ndimage.label(mask[occupied_slices(mask)], structure=np.ones((3, 3, 3)))[1]) if count else 0
        muscles[name] = {
            'voxel_count': count, 'volume_ml': count * voxel_ml,
            'median_hu': float(np.median(values[mask])) if count else None,
            'components_26': components,
        }
    asymmetry = {}
    for name in ['gluteus_medius', 'gluteus_minimus']:
        left = muscles[name + '_left']['voxel_count']
        right = muscles[name + '_right']['voxel_count']
        asymmetry[name] = 200 * (left - right) / (left + right) if left + right else None
    return {'task_id': 'MEDSEG-QC-012', 'muscles': muscles, 'signed_asymmetry_pct': asymmetry}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidCandidate(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def qc_equal(expected, path):
    if any(record['voxel_count'] == 0 for record in expected['muscles'].values()):
        return False
    try:
        actual = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        return False

    def matches(got, wanted, key=''):
        if isinstance(wanted, dict):
            return isinstance(got, dict) and set(got) == set(wanted) and all(
                matches(got[name], value, name) for name, value in wanted.items())
        if isinstance(wanted, float):
            tolerance = .001 if key == 'volume_ml' else .01
            return (type(got) in (int, float)
                    and wanted - tolerance - 1e-10 <= got <= wanted + tolerance + 1e-10)
        if isinstance(wanted, int):
            return type(got) in (int, float) and got == wanted
        return type(got) is type(wanted) and got == wanted

    return matches(actual, expected)


def embedded_reference(value, parent, members):
    for spelling in (value, unquote(value)):
        member = PurePosixPath(spelling)
        resolved = PurePosixPath(posixpath.normpath((parent / member).as_posix()))
        if (not member.is_absolute() and ':' not in spelling and '\\' not in spelling
                and '..' not in resolved.parts and resolved.as_posix() in members):
            return True
    return False


def bundle_inventory(path):
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.namelist()
            if len(set(members)) != len(members):
                raise InvalidCandidate('Duplicate bundle entries')
            for entry in archive.infolist():
                name = PurePosixPath(entry.filename)
                if entry.flag_bits & 1:
                    raise InvalidCandidate('Encrypted MRB members cannot be reopened')
                if (name.is_absolute() or '..' in name.parts or ':' in entry.filename
                        or '\\' in entry.filename or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise InvalidCandidate('Unsafe or external bundle path')
            scenes = [name for name in members if name.endswith('.mrml')]
            if len(scenes) != 1:
                raise InvalidCandidate('Expected one scene in MRB')
            if archive.testzip() is not None:
                raise InvalidCandidate('Corrupt MRB member')
            xml = ElementTree.fromstring(archive.read(scenes[0]))
            parent = PurePosixPath(scenes[0]).parent
            files = {posixpath.normpath(entry.filename) for entry in archive.infolist()
                     if not entry.is_dir()}
            for node in xml.iter():
                if node.tag.endswith('Storage'):
                    for attribute, value in node.attrib.items():
                        if (attribute.lower() in {'filename', 'uri'}
                                or attribute.lower().startswith(('filelistmember', 'urilistmember'))) and value:
                            if not embedded_reference(value, parent, files):
                                raise InvalidCandidate('Scene depends on external storage')
            return {'root': str(parent), 'members': members}
    except (zipfile.BadZipFile, ElementTree.ParseError, EOFError, UnicodeError,
            zlib.error, NotImplementedError, LookupError) as error:
        raise InvalidCandidate(f'Invalid MRB: {error}') from error


def validated_metric(value):
    if isinstance(value, (bool, np.bool_)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f'Anatomy metric must be finite and in [0, 1]: {value!r}')
    return value


def metric_reward(value):
    value = validated_metric(value)
    return max(0.0, min(1.0, (value - ZERO_BOUNDARY) / (FULL_BOUNDARY - ZERO_BOUNDARY)))


def anatomy_values(metrics):
    return {f'{name}.{measurement}': validated_metric(metrics[name][measurement]) if metrics else 0.0
            for name in LABELS.values() for measurement in MEASUREMENTS}


def rewards(metrics, scene, standalone, report):
    result = {name: metric_reward(value) for name, value in anatomy_values(metrics).items()}
    result.update(scene=float(scene), standalone=float(standalone), qc=float(report))
    return result


def product_pass(scores, metrics):
    values = anatomy_values(metrics).values()
    return (all(scores[key] == 1 for key in ['scene', 'standalone', 'qc'])
            and all(value >= .80 for value in values)
            and sum(value >= .90 for value in values) >= 5)
