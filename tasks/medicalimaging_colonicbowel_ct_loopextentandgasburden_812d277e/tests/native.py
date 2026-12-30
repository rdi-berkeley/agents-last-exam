import json
import os
from pathlib import Path, PurePosixPath
import traceback
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

NAMES = ('stomach', 'small_bowel', 'colon')


class InvalidNative(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidNative(message)


def matrix(node):
    value = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(value)
    return np.array([[value.GetElement(row, column) for column in range(4)] for row in range(4)])


def mask_matches(node, volume, expected):
    require(node is not None, 'Segmentation did not load')
    require(node.GetParentTransformNode() is None, 'Segmentation has a transform')
    segments = node.GetSegmentation()
    require(segments.GetNumberOfSegments() == 3, 'Expected exactly three segments')
    for label, name in enumerate(NAMES, 1):
        segment = segments.GetSegment(name)
        require(segment is not None and segment.GetName() == name, 'Wrong segment ID/name: ' + name)
        binary = segment.GetRepresentation(slicer.vtkSegmentationConverter.GetSegmentationBinaryLabelmapRepresentationName())
        require(binary is not None, 'Missing editable binary labelmap: ' + name)
        count = int(np.count_nonzero(expected == label))
        if binary.GetNumberOfPoints() == 0:
            require(count == 0, 'Empty native mask: ' + name)
            continue
        scalars = binary.GetPointData().GetScalars()
        require(scalars is not None, 'Missing binary samples')
        raw = vtk_to_numpy(scalars)
        require(int(np.count_nonzero(raw == segment.GetLabelValue())) == count, 'Native foreground count differs')
        if count == 0:
            continue
        native_matrix = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(native_matrix)
        native_affine = np.array([[native_matrix.GetElement(row, column) for column in range(4)] for row in range(4)])
        source_affine = matrix(volume)
        relative = np.linalg.inv(source_affine) @ native_affine
        lattice = np.round(relative[:3, :3])
        require(np.all(np.sum(np.abs(lattice), axis=0) == 1)
                and np.all(np.sum(np.abs(lattice), axis=1) == 1)
                and np.allclose(native_affine[:3, :3], source_affine[:3, :3] @ lattice, atol=0.0001, rtol=0), 'Resampled native mask axes')
        offset = relative[:3, 3]
        physical_error = source_affine[:3, :3] @ (offset - np.round(offset))
        require(np.max(np.abs(physical_error)) <= 0.0001, 'Off-grid native mask origin')
        actual = slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume)
        require(np.array_equal(actual != 0, expected == label), 'Native mask differs: ' + name)


def inspect_bundle(path):
    try:
        with zipfile.ZipFile(path) as bundle:
            members = bundle.namelist()
            require(len(set(members)) == len(members), 'Duplicate bundle entries')
            for info in bundle.infolist():
                entry = PurePosixPath(info.filename)
                require(not entry.is_absolute() and '..' not in entry.parts and ':' not in info.filename
                        and '\\' not in info.filename, 'Unsafe bundle path')
                require((info.external_attr >> 16) & 0o170000 != 0o120000, 'Linked bundle member')
            scenes = [name for name in members if name.lower().endswith('.mrml')]
            require(len(scenes) == 1, 'Expected one MRML scene')
            root = PurePosixPath(scenes[0]).parent
            document = ET.fromstring(bundle.read(scenes[0]))
            nodes = {element.get('id'): element for element in document if element.get('id')}
            for name in ('CT', 'InitialSegmentation', 'FinalSegmentation'):
                targets = [element for element in document if element.get('name') == name]
                require(len(targets) == 1, 'Missing/duplicate scene node: ' + name)
                references = dict(item.split(':', 1) for item in targets[0].get('references', '').split(';') if ':' in item)
                storage_id = references.get('storage')
                storage = nodes.get(storage_id)
                require(storage is not None, 'Missing storage: ' + name)
                stored = storage.get('fileName', '')
                stored_path = PurePosixPath(stored)
                require(bool(stored) and not stored_path.is_absolute() and '..' not in stored_path.parts
                        and ':' not in stored and (root / stored_path).as_posix() in members, 'Nonembedded storage: ' + name)
    except (zipfile.BadZipFile, ET.ParseError, UnicodeError) as error:
        raise InvalidNative('Unreadable scene bundle: ' + str(error)) from error


def unique(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(nodes) == 1, 'Missing/duplicate scene node: ' + name)
    return nodes[0]


def load_candidate(loader, path):
    try:
        return loader(str(path))
    except RuntimeError as error:
        if str(error).startswith('Failed to load node from file:'):
            raise InvalidNative('Native file cannot be read: ' + str(path)) from error
        raise


def main():
    if slicer.app.applicationVersion != '5.12.4':
        raise RuntimeError('Wrong installed Slicer version')
    folder = Path(os.environ['MEDSEG_SUBMISSION'])
    scratch = Path(os.environ['MEDSEG_SCRATCH'])
    scratch.mkdir(parents=True, exist_ok=True)
    slicer.app.temporaryPath = str(scratch)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(scratch))
    original = slicer.util.loadVolume(os.environ['MEDSEG_CT'])
    if original is None:
        raise RuntimeError('Verifier cannot open immutable CT')
    expected_ct = slicer.util.arrayFromVolume(original).copy()
    affine = matrix(original)
    labels = slicer.util.loadLabelVolume(str(folder / 'final_labels.nii.gz'))
    if labels is None:
        raise RuntimeError('Slicer cannot open labelmap already validated by NiBabel')
    expected = slicer.util.arrayFromVolume(labels).copy()
    result = {'scene': False, 'segmentation': False, 'errors': {}}
    try:
        standalone = load_candidate(slicer.util.loadSegmentation, folder / 'final.seg.nrrd')
        mask_matches(standalone, original, expected)
        result['segmentation'] = True
    except InvalidNative as error:
        result['errors']['segmentation'] = str(error)
    slicer.mrmlScene.Clear(0)
    try:
        inspect_bundle(folder / 'scene.mrb')
        load_candidate(slicer.util.loadScene, folder / 'scene.mrb')
        volume = unique('vtkMRMLScalarVolumeNode', 'CT')
        require(volume.GetParentTransformNode() is None, 'CT is transformed')
        require(np.allclose(matrix(volume), affine, atol=0.0001, rtol=0), 'CT geometry changed')
        require(np.array_equal(slicer.util.arrayFromVolume(volume), expected_ct), 'CT samples changed')
        mask_matches(unique('vtkMRMLSegmentationNode', 'InitialSegmentation'), volume, np.zeros_like(expected))
        mask_matches(unique('vtkMRMLSegmentationNode', 'FinalSegmentation'), volume, expected)
        result['scene'] = True
    except InvalidNative as error:
        result['errors']['scene'] = str(error)
    return result


if __name__ == '__main__':
    try:
        outcome = main()
        Path(os.environ['MEDSEG_NATIVE_RESULT']).write_text(json.dumps(outcome, indent=2) + '\n')
    except Exception:
        traceback.print_exc()
        slicer.app.exit(1)
    else:
        slicer.app.exit(0)
