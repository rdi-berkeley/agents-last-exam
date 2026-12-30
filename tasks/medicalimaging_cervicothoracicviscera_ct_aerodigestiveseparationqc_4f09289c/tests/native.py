import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import traceback
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from native_contract import BadArtifact, CHECK_KEYS, capture, require


NAMES = ('thyroid_gland', 'trachea', 'esophagus')


def matrix(node):
    value = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(value)
    return np.array([[value.GetElement(row, column) for column in range(4)] for row in range(4)])


def matches(node, affine, expected):
    require(node is not None, 'Missing segmentation')
    segments = node.GetSegmentation()
    identifiers = {segments.GetNthSegmentID(index) for index in range(segments.GetNumberOfSegments())}
    require(identifiers == set(NAMES), 'Segment IDs differ from the three-class mapping')
    inverse = np.linalg.inv(affine)
    parent = node.GetParentTransformNode()
    parent_affine = np.eye(4)
    if parent is not None and parent.IsTransformToWorldLinear():
        parent_matrix = vtk.vtkMatrix4x4()
        parent.GetMatrixTransformToWorld(parent_matrix)
        parent_affine = np.array([[parent_matrix.GetElement(row, column) for column in range(4)] for row in range(4)])
    for value, name in enumerate(NAMES, 1):
        segment = segments.GetSegment(name)
        require(segment.GetName() == name, 'Segment name differs from ID: ' + name)
        image = slicer.vtkOrientedImageData()
        require(node.GetBinaryLabelmapRepresentation(name, image), 'No editable binary labelmap: ' + name)
        expected_count = int(np.count_nonzero(expected == value))
        scalars = image.GetPointData().GetScalars()
        if scalars is None or image.GetNumberOfPoints() == 0:
            require(expected_count == 0, 'Missing nonempty binary mask: ' + name)
            continue
        require(scalars.GetNumberOfComponents() == 1, 'Binary labelmap has multiple scalar components')
        array = vtk_to_numpy(scalars).reshape(tuple(reversed(image.GetDimensions())))
        coordinates = np.argwhere(array != 0)[:, ::-1]
        require(len(coordinates) == expected_count, 'Mask voxel count differs: ' + name)
        if not len(coordinates):
            continue
        require(parent is None or parent.IsTransformToWorldLinear(), 'Nonlinear mask does not define the original CT lattice')
        oriented = vtk.vtkMatrix4x4()
        image.GetImageToWorldMatrix(oriented)
        image_affine = np.array([[oriented.GetElement(row, column) for column in range(4)] for row in range(4)])
        mapping = inverse @ parent_affine @ image_affine
        rounded = np.rint(mapping[:3, :3])
        require(np.allclose(mapping[:3, :3], rounded, atol=1e-4, rtol=0)
                and np.all(np.abs(rounded).sum(axis=0) == 1)
                and np.all(np.abs(rounded).sum(axis=1) == 1), 'Binary mask is not on the original CT lattice')
        require(np.allclose(mapping[:3, 3], np.rint(mapping[:3, 3]), atol=1e-4, rtol=0),
                'Binary mask has a fractional-voxel origin')
        coordinates += np.array(image.GetExtent()[::2])
        native = np.rint(coordinates @ mapping[:3, :3].T + mapping[:3, 3]).astype(np.int64)
        shape = np.array(expected.shape[::-1])
        require(np.all(native >= 0) and np.all(native < shape), 'Mask extends outside original CT')
        require(np.all(expected[native[:, 2], native[:, 1], native[:, 0]] == value),
                'Binary mask differs from NIfTI: ' + name)
    return True


def check_nrrd(stream, name, standalone=False):
    """Catch broken attached gzip streams even when Slicer returns no diagnostic."""
    require(stream.readline().startswith(b'NRRD'), 'Missing NRRD signature: ' + name)
    fields = {}
    for line in stream:
        if not line.rstrip(b'\r\n'):
            break
        field, separator, value = line.partition(b':')
        if separator and not value.startswith(b'=') and not line.startswith(b'#'):
            fields[field.strip().lower()] = value.strip().lower()
    else:
        require(not standalone and (b'data file' in fields or b'datafile' in fields),
                'Truncated NRRD header: ' + name)
    if b'data file' in fields or b'datafile' in fields:
        require(not standalone, 'Standalone NRRD lacks embedded voxel data')
        return
    # Nonstandard offsets and other encodings are left to the native reader.
    if any(key in fields for key in (b'line skip', b'lineskip', b'byte skip', b'byteskip')):
        return
    if fields.get(b'encoding') in (b'gzip', b'gz'):
        with gzip.GzipFile(fileobj=stream, mode='rb') as payload:
            require(payload.read(1), 'Empty NRRD voxel payload: ' + name)
            while payload.read(65536):
                pass


def read_artifact(loader, path, candidate):
    """Keep infrastructure and trusted-input failures outside candidate capture."""
    try:
        result = loader(str(path))
    except RuntimeError as error:
        # Slicer 5.12.4 util.loadNodeFromFile identifies a rejected file by path.
        message = str(error)
        first, _, detail = message.partition('\n')
        if not candidate or first != 'Failed to load node from file: ' + str(path):
            raise
        if any(marker in detail.lower() for marker in (
                'permission denied', 'out of memory', 'cannot allocate', 'bad_alloc',
                'input/output error', 'no space left', 'shared librar', 'module unavailable')):
            raise
        if detail and not any(marker in detail.lower() for marker in (
                'failed to read', 'could not read', 'cannot read', 'error reading',
                'error parsing', 'truncated', 'corrupt', 'nrrdread', 'nrrdload',
                'error unpacking', 'failed to load scene', 'failed to load segmentation')):
            raise
        raise BadArtifact(message) from error
    if not result:
        if not candidate:
            raise RuntimeError('Native reader returned no result for ' + str(path))
        raise BadArtifact('Native reader returned no result for ' + path.name)
    return result


def bundle_contract(path):
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as error:
        raise BadArtifact('Invalid MRB ZIP archive: ' + str(error)) from error
    with archive:
        names = archive.namelist()
        require(len(set(names)) == len(names), 'Duplicate archive members')
        members = set(names)
        for info in archive.infolist():
            name = info.filename
            part = PurePosixPath(name)
            require(not part.is_absolute() and '..' not in part.parts and ':' not in name and '\\' not in name,
                    'Invalid archive path')
            require((info.external_attr >> 16) & 0o170000 != 0o120000, 'Archive contains a symlink')
        scenes = [name for name in names if name.lower().endswith('.mrml')]
        require(len(scenes) == 1, 'Expected one MRML scene in bundle')
        scene_path = PurePosixPath(scenes[0])
        try:
            scene_data = archive.read(scenes[0])
        except zipfile.BadZipFile as error:
            raise BadArtifact('Corrupt MRML archive member: ' + str(error)) from error
        try:
            root = ET.fromstring(scene_data)
        except ET.ParseError as error:
            raise BadArtifact('Invalid MRML XML: ' + str(error)) from error
        nodes = {node.get('id'): node for node in root.iter() if node.get('id')}
        for name in ('CT', 'InitialSegmentation', 'FinalSegmentation'):
            selected = [node for node in root.iter() if node.get('name') == name
                        and node.tag in ('Volume', 'Segmentation')]
            require(len(selected) == 1, 'Missing or duplicate required MRML node: ' + name)
            node = selected[0]
            refs = dict(part.split(':', 1) for part in node.get('references', '').split(';') if ':' in part)
            storage_id = refs.get('storage', node.get('storageNodeRef'))
            require(storage_id in nodes, 'Required node lacks embedded storage: ' + name)
            storage = nodes[storage_id]
            require(bool(storage.get('fileName')), 'Missing storage filename: ' + name)
            for key, value in storage.attrib.items():
                if not value or not (key == 'fileName' or key.startswith('fileListMember') or key.lower().startswith('uri')):
                    continue
                part = PurePosixPath(value)
                require(not key.lower().startswith('uri') and not part.is_absolute() and '..' not in part.parts
                        and ':' not in value and '\\' not in value
                        and str(scene_path.parent / part) in members, 'Required storage is not self-contained: ' + name)
                if key == 'fileName' and value.lower().endswith('.nrrd'):
                    with archive.open(str(scene_path.parent / part)) as stream:
                        check_nrrd(stream, value)


def unique(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(nodes) == 1, 'Missing or duplicate native node: ' + name)
    return nodes[0]


def ct_matches(volume, affine, expected):
    return bool(not volume.IsA('vtkMRMLLabelMapVolumeNode') and volume.GetParentTransformNode() is None
                and volume.GetImageData() is not None
                and volume.GetImageData().GetPointData().GetScalars() is not None
                and np.allclose(matrix(volume), affine, atol=1e-4, rtol=0)
                and np.array_equal(slicer.util.arrayFromVolume(volume), expected))


def self_checks(volume, initial, final, affine, expected_ct, expected):
    result = {}

    def rejected(name, operation):
        try:
            operation()
        except BadArtifact:
            result[name] = True
        else:
            result[name] = False

    result['valid_shared_layer_masks'] = matches(final, affine, expected)
    altered = expected.copy()
    position = tuple(np.argwhere(altered == 1)[0])
    altered[position] = 0
    rejected('different_count', lambda: matches(final, affine, altered))
    altered = np.roll(expected, 2, axis=2)
    rejected('displaced_same_count', lambda: matches(final, affine, altered))
    segment = final.GetSegmentation().GetSegment(NAMES[0])
    segment.SetName('wrong_name')
    rejected('wrong_segment_name', lambda: matches(final, affine, expected))
    segment.SetName(NAMES[0])
    final.GetSegmentation().AddEmptySegment('extra', 'extra')
    rejected('extra_segment_id', lambda: matches(final, affine, expected))
    final.GetSegmentation().RemoveSegment('extra')
    transform = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLinearTransformNode')
    final.SetAndObserveTransformNodeID(transform.GetID())
    result['identity_transform_preserves_masks'] = matches(final, affine, expected)
    translation = vtk.vtkMatrix4x4()
    translation.SetElement(0, 3, 1.5)
    transform.SetMatrixTransformToParent(translation)
    rejected('transformed_segmentation', lambda: matches(final, affine, expected))
    internal = final.GetBinaryLabelmapInternalRepresentation(NAMES[0])
    original_origin = internal.GetOrigin()
    internal.SetOrigin(original_origin[0] - 1.5, original_origin[1], original_origin[2])
    result['compensating_transform_preserves_world_masks'] = matches(final, affine, expected)
    internal.SetOrigin(original_origin)
    final.SetAndObserveTransformNodeID(None)
    volume.SetAndObserveTransformNodeID(transform.GetID())
    result['transformed_ct'] = not ct_matches(volume, affine, expected_ct)
    volume.SetAndObserveTransformNodeID(None)
    slicer.mrmlScene.RemoveNode(transform)
    internal.SetOrigin(original_origin[0] + .5, original_origin[1], original_origin[2])
    rejected('fractional_voxel_lattice', lambda: matches(final, affine, expected))
    internal.SetOrigin(original_origin)
    original_spacing = internal.GetSpacing()
    internal.SetSpacing(original_spacing[0] * 2, original_spacing[1], original_spacing[2])
    rejected('resampled_voxel_lattice', lambda: matches(final, affine, expected))
    internal.SetSpacing(original_spacing)
    original_values = slicer.util.arrayFromVolume(volume)
    original_value = original_values[0, 0, 0].copy()
    original_values[0, 0, 0] += 1
    result['changed_ct_samples'] = not ct_matches(volume, affine, expected_ct)
    original_values[0, 0, 0] = original_value
    saved_origin = volume.GetOrigin()
    volume.SetOrigin(saved_origin[0] + .5, saved_origin[1], saved_origin[2])
    result['changed_ct_affine'] = not ct_matches(volume, affine, expected_ct)
    volume.SetOrigin(saved_origin)
    saved_image = vtk.vtkImageData()
    saved_image.DeepCopy(volume.GetImageData())
    volume.SetAndObserveImageData(None)
    result['missing_ct_image'] = not ct_matches(volume, affine, expected_ct)
    empty_image = vtk.vtkImageData()
    empty_image.SetDimensions(saved_image.GetDimensions())
    volume.SetAndObserveImageData(empty_image)
    result['missing_ct_scalars'] = not ct_matches(volume, affine, expected_ct)
    volume.SetAndObserveImageData(saved_image)
    storage = final.GetStorageNode()
    saved_filename = storage.GetFileName()
    saved_crop = storage.GetCropToMinimumExtent()
    saved_compression = storage.GetUseCompression()
    storage.SetCropToMinimumExtent(True)
    cropped_path = Path(slicer.app.temporaryPath) / 'cropped-alternative.seg.nrrd'
    if not slicer.util.saveNode(final, str(cropped_path), {'useCompression': 0}):
        raise RuntimeError('Native self-test serialization failed')
    cropped = slicer.util.loadSegmentation(str(cropped_path))
    result['cropped_raw_serialization'] = matches(cropped, affine, expected)
    slicer.mrmlScene.RemoveNode(cropped)
    storage.SetFileName(saved_filename)
    storage.SetCropToMinimumExtent(saved_crop)
    storage.SetUseCompression(saved_compression)
    empty = np.zeros_like(expected)
    changed_initial = empty.copy()
    changed_initial[position] = 1
    slicer.util.updateSegmentBinaryLabelmapFromArray(changed_initial, initial, NAMES[0], volume)
    rejected('nonempty_initial', lambda: matches(initial, affine, empty))
    slicer.util.updateSegmentBinaryLabelmapFromArray(empty, initial, NAMES[0], volume)
    result['restored_valid_state'] = (matches(final, affine, expected)
                                      and matches(initial, affine, empty)
                                      and ct_matches(volume, affine, expected_ct))
    if not all(result.values()):
        raise RuntimeError('Native checker self-test failed: ' + json.dumps(result))
    return result


def inspect(submission, original_ct, run_self_checks=False, candidate=False):
    original = slicer.util.loadVolume(str(original_ct))
    if original is None:
        raise RuntimeError('Original CT could not be loaded by the native tool')
    expected_ct = slicer.util.arrayFromVolume(original).copy()
    affine = matrix(original)
    label = slicer.util.loadLabelVolume(str(submission / 'final_labels.nii.gz'))
    if label is None:
        raise RuntimeError('Native reader failed on previously validated label NIfTI')
    expected = slicer.util.arrayFromVolume(label).copy()
    errors = {}
    checks = dict.fromkeys(CHECK_KEYS, False)

    def standalone():
        path = submission / 'final.seg.nrrd'
        try:
            with path.open('rb') as stream:
                check_nrrd(stream, path.name, standalone=True)
            node = read_artifact(slicer.util.loadSegmentation, path, candidate)
        except (gzip.BadGzipFile, zlib.error, EOFError, UnicodeError) as error:
            raise BadArtifact('Corrupt standalone segmentation: ' + str(error)) from error
        return matches(node, affine, expected)

    checks['standalone_mask_equal'] = capture(standalone, errors, 'standalone')
    slicer.mrmlScene.Clear(0)

    def scene():
        path = submission / 'scene.mrb'
        try:
            bundle_contract(path)
            read_artifact(slicer.util.loadScene, path, candidate)
        except (zipfile.BadZipFile, gzip.BadGzipFile, zlib.error, EOFError, UnicodeError) as error:
            raise BadArtifact('Corrupt scene data: ' + str(error)) from error
        volume = unique('vtkMRMLScalarVolumeNode', 'CT')
        before = unique('vtkMRMLSegmentationNode', 'InitialSegmentation')
        after = unique('vtkMRMLSegmentationNode', 'FinalSegmentation')
        checks['ct_equal'] = ct_matches(volume, affine, expected_ct)
        checks['initial_empty'] = capture(lambda: matches(before, affine, np.zeros_like(expected)), errors, 'initial')
        checks['scene_mask_equal'] = capture(lambda: matches(after, affine, expected), errors, 'final')
        checks['self_contained'] = True
        if run_self_checks and all(checks[key] for key in CHECK_KEYS - {'scene'}):
            checks['native_self_checks'] = self_checks(volume, before, after, affine, expected_ct, expected)
        return all(checks[key] for key in ('ct_equal', 'initial_empty', 'scene_mask_equal', 'self_contained'))

    checks['scene'] = capture(scene, errors, 'scene')
    return {'checks': checks, 'errors': errors, 'slicer_version': slicer.app.applicationVersion,
            'sha256': {name: hashlib.sha256((submission / name).read_bytes()).hexdigest()
                       for name in ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz')}}


def main():
    request = json.loads(Path(os.environ['NATIVE_REQUEST']).read_text())
    temporary = Path(request['temporary'])
    try:
        temporary.mkdir(parents=True, exist_ok=True)
        slicer.app.temporaryPath = str(temporary)
        slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
        if slicer.app.applicationVersion != '5.12.4':
            raise RuntimeError('Unexpected native Slicer version: ' + slicer.app.applicationVersion)
        result = inspect(Path(request['submission']), Path(request['ct']), request.get('self_checks', False),
                         candidate=request.get('candidate', False))
    except Exception:
        result = {'fatal': traceback.format_exc()}
    Path(request['receipt']).write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    slicer.app.exit(1 if 'fatal' in result else 0)


if __name__ == '__main__':
    main()
