import json
import os
from pathlib import Path
import sys
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, '/home/user/workspace/helper')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from AccessSlicer import cache
from access_core import (
    ACCESS_NAME, AFFINE, COMPONENTS, FINAL_NAME, IDENTITY, MEASUREMENTS, ORIGIN_MM,
    PARENT_NAME, PITCH_MM, RAW_NAME, SEGMENTS, SHAPE, START_NAME, TABLES, TOL_MM,
)
from checks import InvalidCandidate, access_matches, read_csv, read_nifti, require


def named(kind, name):
    nodes = [node for node in slicer.util.getNodesByClass(kind) if node.GetName() == name]
    require(len(nodes) == 1, 'Need exactly one ' + kind + ' named ' + name)
    require(nodes[0].GetClassName() == kind, 'Wrong native node class for ' + name)
    return nodes[0]


def identity(*nodes):
    return all(node.GetAttribute(key) == value for node in nodes for key, value in IDENTITY.items())


def grid(node):
    require(node is not None and node.GetImageData() is not None, 'Missing native image data')
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    require(not node.GetTransformNodeID(), 'Parent image transform is not permitted')
    require(tuple(node.GetImageData().GetDimensions()) == SHAPE[::-1], 'Wrong native image dimensions')
    require(np.allclose(slicer.util.arrayFromVTKMatrix(matrix), AFFINE, rtol=0, atol=TOL_MM), 'Wrong native image grid')


def label_support(node, blank=False):
    require(not node.GetTransformNodeID(), 'Parent segmentation transform is not permitted')
    segmentation = node.GetSegmentation()
    require(segmentation.GetNumberOfSegments() == 3, 'All three explicit segments are required')
    require(segmentation.GetSourceRepresentationName() == 'Binary labelmap', 'Editable binary source representation is required')
    labels = np.zeros(SHAPE, np.uint16)
    for position, name in enumerate(SEGMENTS):
        segment_id = segmentation.GetNthSegmentID(position)
        segment = segmentation.GetSegment(segment_id)
        require(segment_id == name and segment.GetName() == name, 'Wrong segment ID/name/order')
        image = slicer.vtkOrientedImageData()
        available = node.GetBinaryLabelmapRepresentation(segment_id, image)
        scalars = image.GetPointData().GetScalars() if available else None
        if scalars is None or not image.GetNumberOfPoints():
            continue
        mask = vtk_to_numpy(scalars).reshape(image.GetDimensions()[::-1]) > 0
        if not mask.any():
            continue
        require(not blank, 'StartingTemplate was modified')
        matrix = vtk.vtkMatrix4x4()
        image.GetImageToWorldMatrix(matrix)
        found = slicer.util.arrayFromVTKMatrix(matrix)
        require(np.allclose(found[:3, :3], AFFINE[:3, :3], rtol=0, atol=TOL_MM), 'Wrong segmentation lattice')
        offset = np.rint((found[:3, 3] - ORIGIN_MM) / PITCH_MM).astype(np.int64)
        require(np.allclose(ORIGIN_MM + offset * PITCH_MM, found[:3, 3], atol=TOL_MM, rtol=0), 'Fractional segmentation offset')
        extent = np.asarray(image.GetExtent()).reshape(3, 2)
        coordinates = np.argwhere(mask) + (extent[:, 0] + offset)[::-1]
        require(not np.any((coordinates < 0) | (coordinates >= np.array(SHAPE))), 'Segment extends outside original grid')
        indices = tuple(coordinates.T)
        require(not np.any(labels[indices]), 'Overlapping segments')
        labels[indices] = position + 1
    return labels


def load_native(loader, path):
    result = loader(str(path))
    if not result:
        raise RuntimeError('Native reader returned no data without a confirmed candidate diagnosis: ' + str(path))
    return result


def run(config):
    output = Path(config['output'])
    cache(Path(config['work']) / 'slicer-cache')
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene('/home/user/workspace/input/starter_scene.mrb'):
        raise RuntimeError('Protected starter cannot open: evaluator toolchain failure')
    raw = named('vtkMRMLScalarVolumeNode', RAW_NAME)
    parent = named('vtkMRMLLabelMapVolumeNode', PARENT_NAME)
    grid(raw)
    grid(parent)
    gray = slicer.util.arrayFromVolume(raw).copy()
    domain = slicer.util.arrayFromVolume(parent).copy()
    if label_support(named('vtkMRMLSegmentationNode', START_NAME), blank=True).any():
        raise RuntimeError('Protected starting template is not empty')
    report = {'healthy': True, 'checks': {}, 'errors': {}}
    if config.get('health_only'):
        return report
    labels = read_nifti(output / 'final_labels.nii.gz', 'labels')
    stored_access = read_nifti(output / 'lumen_access.nii.gz', 'access')
    expected = np.load(config['expected_access'], mmap_mode='r', allow_pickle=False)

    def test(name, action):
        try:
            result = bool(action())
            report['checks'][name] = result
            if not result:
                report['errors'][name] = 'Native data differs from the required content'
        except InvalidCandidate as error:
            report['checks'][name] = False
            report['errors'][name] = str(error)[:2000]

    def nifti():
        node = load_native(slicer.util.loadLabelVolume, output / 'final_labels.nii.gz')
        grid(node)
        return np.array_equal(slicer.util.arrayFromVolume(node), labels)

    def access_nifti():
        node = load_native(slicer.util.loadVolume, output / 'lumen_access.nii.gz')
        grid(node)
        values = slicer.util.arrayFromVolume(node)
        return np.array_equal(values, stored_access) and access_matches(values, expected)

    def standalone_segmentation():
        if not config['safe_nrrd']:
            return False
        node = load_native(slicer.util.loadSegmentation, output / 'final.seg.nrrd')
        return np.array_equal(label_support(node), labels)

    test('native_nifti', nifti)
    test('access_nifti', access_nifti)
    test('editable_seg_nrrd', standalone_segmentation)
    slicer.mrmlScene.Clear(0)

    def reopen():
        if not config['safe_mrb']:
            return False
        return load_native(slicer.util.loadScene, output / 'scene.mrb')

    test('reopen', reopen)

    def scene():
        if not report['checks']['reopen']:
            return False
        raw_node = named('vtkMRMLScalarVolumeNode', RAW_NAME)
        parent_node = named('vtkMRMLLabelMapVolumeNode', PARENT_NAME)
        final = named('vtkMRMLSegmentationNode', FINAL_NAME)
        starter = named('vtkMRMLSegmentationNode', START_NAME)
        grid(raw_node)
        grid(parent_node)
        if not identity(raw_node, parent_node, final, starter):
            return False
        raw_values = slicer.util.arrayFromVolume(raw_node)
        parent_values = slicer.util.arrayFromVolume(parent_node)
        if raw_values.dtype != np.uint8 or parent_values.dtype != np.uint8:
            return False
        if not np.array_equal(raw_values, gray) or not np.array_equal(parent_values, domain):
            return False
        if not np.array_equal(label_support(final), labels) or label_support(starter, blank=True).any():
            return False
        expected_names = {
            'vtkMRMLVolumeNode': (RAW_NAME, PARENT_NAME, ACCESS_NAME),
            'vtkMRMLSegmentationNode': (START_NAME, FINAL_NAME),
            'vtkMRMLTableNode': TABLES,
        }
        for kind, names in expected_names.items():
            if sorted(node.GetName() for node in slicer.util.getNodesByClass(kind)) != sorted(names):
                return False
        if len(slicer.util.getNodesByClass('vtkMRMLLabelMapVolumeNode')) != 1:
            return False
        for kind in ('vtkMRMLTransformNode', 'vtkMRMLModelNode', 'vtkMRMLMarkupsNode', 'vtkMRMLSequenceNode'):
            if slicer.util.getNodesByClass(kind):
                return False
        if not final.CreateClosedSurfaceRepresentation():
            raise RuntimeError('Native closed-surface generation failed without a confirmed candidate diagnosis')
        return True

    def embedded_access():
        if not report['checks']['reopen']:
            return False
        node = named('vtkMRMLScalarVolumeNode', ACCESS_NAME)
        grid(node)
        values = slicer.util.arrayFromVolume(node)
        return identity(node) and node.GetAttribute('VoxelValueUnit') == 'nm' and np.array_equal(values, stored_access) and access_matches(values, expected)

    def embedded_tables():
        if not report['checks']['reopen']:
            return False
        for name, filename, header in zip(TABLES, ('measurements.csv', 'access_components.csv'), (MEASUREMENTS, COMPONENTS)):
            node = named('vtkMRMLTableNode', name)
            found = [[node.GetCellText(row, column) for column in range(node.GetNumberOfColumns())] for row in range(node.GetNumberOfRows())]
            if not identity(node) or tuple(node.GetColumnName(column) for column in range(node.GetNumberOfColumns())) != header or found != read_csv(output / filename, header):
                return False
        return True

    test('native_scene', scene)
    test('embedded_access', embedded_access)
    test('embedded_tables', embedded_tables)
    return report


if __name__ == '__main__':
    try:
        configuration = json.loads(Path(os.environ['VEM_NATIVE_CONFIG']).read_text())
        result = run(configuration)
        Path(configuration['report']).write_text(json.dumps(result, indent=2) + '\n')
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
