import csv
import json
import os
import platform
import sys
import traceback
from pathlib import Path

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).parent))
from audit import AFFINE, ATOL, CENSUS_HEADER, CLASSES, MEAS_HEADER, SHAPE, CandidateError, read_labels, require, segment_name


def grid(node):
    require(node is not None and node.GetImageData() is not None, 'Missing volume data')
    require(not node.GetTransformNodeID(), 'Volume parent transform')
    require(node.GetImageData().GetDimensions() == SHAPE[::-1], 'Wrong native dimensions')
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    require(np.allclose(slicer.util.arrayFromVTKMatrix(matrix), AFFINE, atol=ATOL, rtol=0), 'Wrong native volume affine')


def named(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(nodes) == 1, 'Missing or duplicate node ' + name)
    return nodes[0]


def extract(node):
    require(node is not None and not node.GetTransformNodeID(), 'Missing segmentation or parent transform')
    segmentation = node.GetSegmentation()
    require(segmentation.GetNumberOfSegments() <= 2997, 'Too many segments')
    result = np.zeros(SHAPE, dtype=np.uint16)
    used = set()
    for index in range(segmentation.GetNumberOfSegments()):
        segment_id = segmentation.GetNthSegmentID(index)
        name = segmentation.GetSegment(segment_id).GetName()
        parts = name.rsplit('_', 1)
        require(len(parts) == 2 and parts[0] in CLASSES.values() and parts[1].isascii() and parts[1].isdecimal(), 'Invalid segment name')
        class_id = next(key for key, value in CLASSES.items() if value == parts[0])
        ordinal = int(parts[1])
        code = 1000 * class_id + ordinal
        require(1 <= ordinal <= 999 and name == segment_name(code) and code not in used, 'Illegal or duplicate ordinal')
        image = slicer.vtkOrientedImageData()
        require(node.GetBinaryLabelmapRepresentation(segment_id, image), 'Missing editable binary representation')
        matrix = vtk.vtkMatrix4x4()
        image.GetImageToWorldMatrix(matrix)
        affine = slicer.util.arrayFromVTKMatrix(matrix)
        require(np.allclose(affine[:3, :3], AFFINE[:3, :3], atol=ATOL, rtol=0), 'Wrong segment axes or spacing')
        require(np.isfinite(affine).all(), 'Nonfinite segment geometry')
        shift = np.rint(affine[:3, 3] / 2e-6).astype(np.int64)
        require(np.allclose(affine[:3, 3], shift * 2e-6, atol=ATOL, rtol=0), 'Noninteger origin shift')
        scalars = image.GetPointData().GetScalars()
        require(scalars is not None, 'Empty segment')
        local = np.argwhere(vtk_to_numpy(scalars).reshape(image.GetDimensions()[::-1]) > 0)
        extent = np.array(image.GetExtent()).reshape(3, 2)
        coordinates = local + (extent[:, 0] + shift)[::-1]
        require(len(local) > 0 and np.all(coordinates >= 0) and np.all(coordinates < np.array(SHAPE)), 'Empty or out-of-crop segment')
        positions = tuple(coordinates.T)
        require(not result[positions].any(), 'Overlapping segments')
        result[positions] = code
        used.add(code)
    return result


def load_candidate(loader, path):
    try:
        node = loader(str(path))
    except RuntimeError as error:
        if 'Failed to load' not in str(error) and 'failed to load' not in str(error):
            raise
        raise CandidateError('Native reader rejected ' + path.name) from error
    require(bool(node), 'Native reader rejected ' + path.name)
    return node


def table_equal(node, path, header):
    require(tuple(node.GetColumnName(index) for index in range(node.GetNumberOfColumns())) == header, 'Wrong embedded table header')
    try:
        with path.open(encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            require(tuple(next(reader, [])) == header, 'Wrong external table header')
            count = 0
            for count, row in enumerate(reader, 1):
                require(count <= node.GetNumberOfRows() and len(row) == len(header), 'Wrong embedded table shape')
                require(all(node.GetCellText(count - 1, index) == value for index, value in enumerate(row)), 'Table cell mismatch')
            require(count == node.GetNumberOfRows(), 'Wrong embedded table length')
    except (UnicodeError, csv.Error) as error:
        raise CandidateError('Unreadable table CSV') from error
    return True


def scene_equal(expected, raw):
    volume = named('vtkMRMLScalarVolumeNode', 'Cell FIB-SEM')
    grid(volume)
    image = slicer.util.arrayFromVolume(volume)
    require(image.dtype == np.uint8 and np.array_equal(image, raw), 'Original grayscale changed')
    template = named('vtkMRMLSegmentationNode', 'StartingTemplate')
    require(not template.GetTransformNodeID(), 'Template parent transform')
    segments = template.GetSegmentation()
    require(segments.GetNumberOfSegments() == 1 and segments.GetNthSegment(0).GetName() == 'Empty', 'Template is not blank starter')
    for representation_name in ('Binary labelmap', 'Fractional labelmap', 'Closed surface'):
        representation = segments.GetNthSegment(0).GetRepresentation(representation_name)
        if representation is None:
            continue
        if representation_name == 'Closed surface':
            require(representation.GetNumberOfPoints() == 0, 'Nonempty template surface')
        else:
            scalars = representation.GetPointData().GetScalars()
            require(scalars is None or not vtk_to_numpy(scalars).any(), 'Nonempty starting template')
    final = named('vtkMRMLSegmentationNode', 'EndolysosomalInstances')
    for node in (volume, template, final):
        for key, value in (('TaskID', 'VEM-SEG-027'), ('TaskRevision', 'v4'), ('BenchmarkCase', 'crop234')):
            require(node.GetAttribute(key) == value, 'Missing or wrong node attribute ' + key)
    return np.array_equal(extract(final), expected)


def run(output, source, safe_scene):
    runtime = {'name': '3D Slicer', 'version': str(slicer.app.applicationVersion),
               'revision': str(slicer.app.repositoryRevision), 'python': platform.python_version(),
               'os': platform.system(), 'architecture': platform.machine()}
    source_node = slicer.util.loadVolume(str(source / 'em_crop.nrrd'))
    grid(source_node)
    raw = slicer.util.arrayFromVolume(source_node).copy()
    if raw.dtype != np.uint8 or not slicer.util.loadScene(str(source / 'starter_scene.mrb')):
        raise RuntimeError('Original inputs failed native preflight')
    expected = read_labels(output / 'final_labels.nii.gz')
    report = {'healthy': True, 'runtime': runtime, 'errors': {},
              'nifti': False, 'seg_nrrd': False, 'scene': False, 'tables': False}

    def test(key, operation):
        try:
            report[key] = bool(operation())
        except CandidateError as error:
            report['errors'][key] = str(error)
            report[key] = False

    def nifti():
        node = load_candidate(slicer.util.loadLabelVolume, output / 'final_labels.nii.gz')
        grid(node)
        return np.array_equal(slicer.util.arrayFromVolume(node), expected)

    test('nifti', nifti)
    slicer.mrmlScene.Clear(0)
    test('seg_nrrd', lambda: np.array_equal(extract(load_candidate(slicer.util.loadSegmentation, output / 'final.seg.nrrd')), expected))
    slicer.mrmlScene.Clear(0)
    if safe_scene:
        test('reopened', lambda: load_candidate(slicer.util.loadScene, output / 'scene.mrb'))
        if report.get('reopened'):
            test('scene', lambda: scene_equal(expected, raw))
            test('tables', lambda: table_equal(named('vtkMRMLTableNode', 'Measurements'), output / 'measurements.csv', MEAS_HEADER)
                 and table_equal(named('vtkMRMLTableNode', 'InstanceCensus'), output / 'instance_census.csv', CENSUS_HEADER))
    return report


if __name__ == '__main__':
    try:
        temporary = os.environ['TMPDIR']
        slicer.app.temporaryPath = temporary
        slicer.app.applicationLogic().SetTemporaryPath(temporary)
        slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(temporary)
        result = run(Path(os.environ['VEM_OUTPUT']), Path(os.environ['VEM_SOURCE']), os.environ['VEM_SAFE_SCENE'] == '1')
        Path(os.environ['VEM_REPORT']).write_text(json.dumps(result, indent=2), encoding='utf-8')
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
