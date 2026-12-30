import csv
import gzip
import json
import os
import sys
import traceback
import zlib
from pathlib import Path

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from content import CandidateError, record_check, require, validate_native_report


AFFINE = np.diag([4e-6, 4e-6, 4e-6, 1.0])
TOLERANCE = 5e-10
CLASSES = {'GolgiMembrane': 1, 'GolgiLumen': 2}


def grid(node):
    require(not node.GetTransformNodeID(), 'Parent transforms are not permitted')
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    require(np.allclose(slicer.util.arrayFromVTKMatrix(matrix), AFFINE, atol=TOLERANCE, rtol=0), 'Native affine differs')


def named(name, class_name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(nodes) == 1, f'Expected one {name}, found {len(nodes)}')
    return nodes[0]


def tags(node):
    for key, value in {'TaskID': 'VEM-SEG-020', 'TaskRevision': 'v1', 'CellMapCrop': 'crop122'}.items():
        require(node.GetAttribute(key) == value, f'Incorrect {key} on {node.GetName()}')


def masks(segmentation_node, volume):
    require(segmentation_node and not segmentation_node.GetTransformNodeID(), 'Missing or transformed segmentation')
    segmentation = segmentation_node.GetSegmentation()
    require(segmentation.GetNumberOfSegments() == 2, 'Exactly two named compartments required')
    result = np.zeros((200, 200, 200), dtype=np.uint16)
    seen = set()
    for index in range(2):
        identifier = segmentation.GetNthSegmentID(index)
        segment = segmentation.GetSegment(identifier)
        name = segment.GetName()
        require(name in CLASSES and name not in seen, 'Unknown or duplicate segment name')
        seen.add(name)
        binary = slicer.vtkOrientedImageData()
        require(segmentation_node.GetBinaryLabelmapRepresentation(identifier, binary), 'Missing editable binary representation')
        transform = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(transform)
        affine = slicer.util.arrayFromVTKMatrix(transform)
        require(np.allclose(affine[:3, :3], AFFINE[:3, :3], atol=TOLERANCE, rtol=0), 'Off-grid native mask')
        shift = affine[:3, 3] / 4e-6
        require(np.isfinite(shift).all() and np.allclose(shift, np.rint(shift), atol=TOLERANCE / 4e-6, rtol=0),
                'Off-grid native mask origin')
        dimensions = binary.GetDimensions()
        scalars = binary.GetPointData().GetScalars()
        require(scalars is not None, 'Missing binary voxels')
        local = vtk_to_numpy(scalars).reshape(dimensions[::-1]) != 0
        extent = binary.GetExtent()
        for axis in (0, 1, 2):
            occupied = np.flatnonzero(local.any(axis=tuple(other for other in range(3) if other != axis)))
            require(occupied.size, 'Empty compartment')
            source_axis = 2 - axis
            first = int(round(shift[source_axis])) + extent[source_axis * 2]
            require(0 <= first + occupied[0] and first + occupied[-1] < 200, 'Foreground outside crop')
        mask = slicer.util.arrayFromSegmentBinaryLabelmap(segmentation_node, identifier, volume) != 0
        require(mask.shape == result.shape and mask.any() and not result[mask].any(), 'Empty, overlapping or wrong-sized masks')
        result[mask] = CLASSES[name]
    return result


def check_table(name, expected):
    table = named(name, 'vtkMRMLTableNode')
    tags(table)
    fields = tuple(expected[0])
    require(tuple(table.GetColumnName(index) for index in range(table.GetNumberOfColumns())) == fields, 'Wrong table columns')
    require(table.GetNumberOfRows() == len(expected), 'Wrong table row count')
    for column, field in enumerate(fields):
        require(table.GetTable().GetColumn(column).IsA('vtkStringArray'), 'Table must have string-valued columns')
        for row, values in enumerate(expected):
            require(table.GetCellText(row, column) == str(values[field]), f'Stale {name} cell {row},{field}')
    return True


def check_nrrd_encoding(path):
    with path.open('rb') as stream:
        require(stream.readline().startswith(b'NRRD'), 'Missing NRRD signature')
        encoding = None
        while True:
            line = stream.readline()
            require(bool(line), 'Incomplete NRRD header')
            if not line.strip():
                break
            if line.lower().startswith(b'encoding:'):
                encoding = line.split(b':', 1)[1].strip().lower()
        if encoding in (b'gzip', b'gz'):
            try:
                with gzip.GzipFile(fileobj=stream) as payload:
                    while payload.read(1024 * 1024):
                        pass
            except (gzip.BadGzipFile, EOFError, zlib.error) as error:
                raise CandidateError(f'Invalid NRRD gzip payload: {error}') from error


def loaded(node, description):
    if not node:
        raise RuntimeError(f'Native loader failed without a confirmed content defect: {description}')
    return node


def inspect(request):
    output = Path(request['output'])
    labels = np.load(request['labels'], allow_pickle=False)
    volume = slicer.util.loadVolume(request['raw'])
    if not volume:
        raise RuntimeError('Native reviewer cannot load protected source')
    grid(volume)
    raw = slicer.util.arrayFromVolume(volume).copy()
    if raw.shape != (200, 200, 200) or raw.dtype != np.uint8:
        raise RuntimeError('Native reviewer decoded an invalid protected source')
    result = {'errors': {}}

    def run(name, operation):
        record_check(result, name, operation)

    def nifti():
        node = loaded(slicer.util.loadVolume(str(output / 'final_labels.nii.gz'), {'labelmap': True}), 'NIfTI')
        grid(node)
        decoded = slicer.util.arrayFromVolume(node)
        return decoded.dtype == np.uint16 and np.array_equal(decoded, labels)

    def segmentation():
        check_nrrd_encoding(output / 'final.seg.nrrd')
        node = loaded(slicer.util.loadSegmentation(str(output / 'final.seg.nrrd')), 'segmentation')
        return np.array_equal(masks(node, volume), labels)

    def load_scene():
        slicer.mrmlScene.Clear(0)
        loaded(slicer.util.loadScene(str(output / 'scene.mrb')), 'scene')
        return True

    def scene():
        source = named('Cell FIB-SEM', 'vtkMRMLScalarVolumeNode')
        grid(source)
        actual_raw = slicer.util.arrayFromVolume(source)
        require(actual_raw.dtype == np.uint8 and np.array_equal(actual_raw, raw), 'Source voxels changed')
        starter = named('StartingTemplate', 'vtkMRMLSegmentationNode')
        require(not starter.GetTransformNodeID(), 'Starting template has a parent transform')
        template = starter.GetSegmentation()
        require(template.GetNumberOfSegments() == 1 and template.GetNthSegment(0).GetName() == 'Empty', 'Starting template changed')
        values = template.GetConversionParameter('Reference image geometry').split(';')
        try:
            geometry = [float(value) for value in values if value.strip()]
        except ValueError as error:
            raise CandidateError(f'Invalid starting template geometry: {error}') from error
        require(len(geometry) == 22 and np.allclose(np.array(geometry[:16]).reshape(4, 4), AFFINE, atol=TOLERANCE, rtol=0),
                'Starting template affine changed')
        require(geometry[16:] == [0, 199, 0, 199, 0, 199], 'Starting template grid changed')
        representation = template.GetNthSegment(0).GetRepresentation('Binary labelmap')
        scalars = None if representation is None else representation.GetPointData().GetScalars()
        require(scalars is None or not np.any(vtk_to_numpy(scalars)), 'Starting template is not empty')
        final = named('GolgiCompartments', 'vtkMRMLSegmentationNode')
        require(np.array_equal(masks(final, source), labels), 'Native final masks differ')
        require(final.GetSegmentation().ContainsRepresentation('Closed surface'), 'Closed surface not retained')
        for node in (source, starter, final):
            tags(node)
        return True

    def table():
        try:
            with (output / 'measurements.csv').open(encoding='utf-8', newline='') as stream:
                rows = list(csv.DictReader(stream))
        except (UnicodeDecodeError, csv.Error) as error:
            raise CandidateError(f'Invalid UTF-8 CSV: {error}') from error
        require(len(rows) == 2 and tuple(rows[0]) == tuple(request['rows'][0]), 'Wrong CSV layout')
        return check_table('Measurements', rows)

    run('nifti', nifti)
    run('seg_nrrd', segmentation)
    if request['safe_mrb']:
        run('scene_loaded', load_scene)
        if result['scene_loaded']:
            run('mrb_scene', scene)
            run('embedded_audit', lambda: check_table('InterfaceAudit', request['audit']['directions']))
            run('mrb_table', table)
    else:
        result['scene_loaded'] = False
        result['errors']['scene_loaded'] = 'MRB failed content preflight'
    if not result['scene_loaded']:
        for name in ('mrb_scene', 'embedded_audit', 'mrb_table'):
            result[name] = False
            result['errors'][name] = 'Scene unavailable: ' + result['errors']['scene_loaded']
    result['healthy'] = True
    return validate_native_report(result)


if __name__ == '__main__':
    report = Path(os.environ['VEM_NATIVE_REPORT'])
    try:
        slicer.app.temporaryPath = os.environ['TMPDIR']
        request = json.loads(Path(os.environ['VEM_NATIVE_REQUEST']).read_text())
        result = inspect(request)
        report.write_text(json.dumps(result, indent=2) + '\n')
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
