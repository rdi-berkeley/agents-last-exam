import json
import os
from pathlib import Path
import sys
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import (
    archive_safe, checked, decimal_integer, pore_label_matches,
    read_csv, read_json, read_target, require,
)
from vem_core import AFFINE_MM, AFFINE_TOL_MM, FIELDS, stats


def grid(node):
    require(node is not None, 'Missing volume')
    require(not node.GetTransformNodeID(), 'Parent transform is not allowed')
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    require(np.allclose(slicer.util.arrayFromVTKMatrix(matrix), AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0), 'Wrong affine')
    image = node.GetImageData()
    require(image is not None and image.GetDimensions() == (200, 200, 200), 'Wrong image grid')


def named(name, classname):
    nodes = [node for node in slicer.util.getNodesByClass(classname) if node.GetName() == name]
    require(len(nodes) == 1, f'Expected unique {classname}: {name}')
    return nodes[0]


def tags(node):
    require(node.GetAttribute('TaskID') == 'VEM-SEG-018', 'Wrong TaskID')
    require(node.GetAttribute('TaskRevision') == 'v1', 'Wrong TaskRevision')
    require(node.GetAttribute('CellMapCrop') == 'crop342', 'Wrong CellMapCrop')


def extract(segmentation, volume):
    require(segmentation and segmentation.IsA('vtkMRMLSegmentationNode'), 'Missing segmentation')
    require(not segmentation.GetTransformNodeID(), 'Segmentation parent transform')
    values = np.zeros((200, 200, 200), dtype=np.uint16)
    encoding = set()
    segments = segmentation.GetSegmentation()
    for segment_index in range(segments.GetNumberOfSegments()):
        identifier = segments.GetNthSegmentID(segment_index)
        title = segments.GetSegment(identifier).GetName()
        if title == 'NuclearEnvelope':
            code = 1
        else:
            require(isinstance(title, str) and title.startswith('P') and title[1:].isdigit(), 'Invalid pore name')
            ordinal = decimal_integer(title[1:])
            require(pore_label_matches(title, ordinal) and 0 < ordinal <= 65534, 'Invalid pore ordinal')
            code = ordinal + 1
        require(code not in encoding, 'Duplicate segment code')
        encoding.add(code)
        binary = slicer.vtkOrientedImageData()
        require(segmentation.GetBinaryLabelmapRepresentation(identifier, binary), 'Missing binary labelmap')
        matrix = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(matrix)
        affine = slicer.util.arrayFromVTKMatrix(matrix)
        require(np.allclose(affine[:3, :3], AFFINE_MM[:3, :3], atol=AFFINE_TOL_MM, rtol=0), 'Wrong segment spacing')
        shift = affine[:3, 3] / 8e-6
        require(np.allclose(shift, np.rint(shift), atol=AFFINE_TOL_MM / 8e-6, rtol=0), 'Off-lattice segment')
        scalars = binary.GetPointData().GetScalars()
        require(scalars is not None, 'Missing segment scalars')
        native_count = np.count_nonzero(vtk_to_numpy(scalars))
        mask = slicer.util.arrayFromSegmentBinaryLabelmap(segmentation, identifier, volume) != 0
        require(mask.shape == values.shape, 'Wrong segment grid')
        require(mask.any() and not values[mask].any(), 'Empty or overlapping segment')
        require(np.count_nonzero(mask) == native_count, 'Foreground outside source crop')
        values[mask] = code
    return values


def point_values(markups):
    require(markups and markups.IsA('vtkMRMLMarkupsFiducialNode'), 'Missing Fiducial node')
    require(not markups.GetTransformNodeID(), 'Markups parent transform')
    result = []
    for index in range(markups.GetNumberOfControlPoints()):
        position = [0.0, 0.0, 0.0]
        markups.GetNthControlPointPositionWorld(index, position)
        require(markups.GetNthControlPointPositionStatus(index) == markups.PositionDefined, 'Undefined position')
        result.append((markups.GetNthControlPointLabel(index),
                       markups.GetNthControlPointDescription(index), position))
    return result


def points_match(actual, expected):
    require(len(actual) == len(expected), 'Wrong landmark count')
    for ordinal, (point, wanted) in enumerate(zip(actual, expected), 1):
        require(pore_label_matches(point[0], ordinal), 'Wrong landmark label')
        require(point[1] == wanted['description'], 'Wrong landmark description')
        require(np.allclose(point[2], wanted['xyz_mm'], atol=AFFINE_TOL_MM, rtol=0), 'Wrong landmark position')
    return True


def inspect_output(output, raw, input_volume, preflight):
    result = {key: False for key in ('scene', 'nifti', 'seg_nrrd', 'markups_exchange', 'embedded_markups', 'table')}
    result['errors'] = {}
    labels = read_target(output / 'final_labels.nii.gz')
    _, _, expected_points = stats(labels, raw)
    standalone_points = None

    def check(key, operation):
        if key in preflight and not preflight[key][0]:
            result[key], reason = preflight[key]
        else:
            result[key], reason = checked(operation)
        if reason:
            result['errors'][key] = reason

    def check_nifti():
        node = slicer.util.loadVolume(str(output / 'final_labels.nii.gz'), {'labelmap': True})
        grid(node)
        return np.array_equal(slicer.util.arrayFromVolume(node), labels)

    def check_markups():
        nonlocal standalone_points
        data = read_json(output / 'pore_centers.mrk.json')
        require(isinstance(data, dict) and isinstance(data.get('markups'), list), 'Missing markups array')
        require(len(data['markups']) == 1, 'Expected one Markups node')
        mark = data['markups'][0]
        require(isinstance(mark, dict), 'Invalid Markups object')
        require(mark.get('type') == 'Fiducial' and mark.get('coordinateSystem', 'LPS') in ('RAS', 'LPS'), 'Wrong Markups type or coordinates')
        units = mark.get('coordinateUnits', 'mm')
        require(units == 'mm' or (isinstance(units, list) and len(units) == 3 and units[:2] == ['mm', 'UCUM']), 'Wrong Markups units')
        require(isinstance(mark.get('controlPoints'), list) and len(mark['controlPoints']) == len(expected_points), 'Wrong control point inventory')
        standalone_points = point_values(slicer.util.loadMarkups(str(output / 'pore_centers.mrk.json')))
        return points_match(standalone_points, expected_points)

    def check_scene():
        volume = named('Liver FIB-SEM', 'vtkMRMLScalarVolumeNode')
        grid(volume)
        actual = slicer.util.arrayFromVolume(volume)
        require(actual.dtype == np.uint8 and np.array_equal(actual, raw), 'Changed original grayscale')
        template = named('StartingTemplate', 'vtkMRMLSegmentationNode')
        require(not template.GetTransformNodeID(), 'Starter parent transform')
        starter = template.GetSegmentation()
        require(starter.GetNumberOfSegments() == 1 and starter.GetNthSegment(0).GetName() == 'Empty', 'Changed starter segments')
        binary = starter.GetNthSegment(0).GetRepresentation('Binary labelmap')
        scalars = None if binary is None else binary.GetPointData().GetScalars()
        require(scalars is None or not np.any(vtk_to_numpy(scalars)), 'Nonempty starter')
        segmentation = named('EnvelopeAndPores', 'vtkMRMLSegmentationNode')
        for node in (volume, template, segmentation):
            tags(node)
        require(np.array_equal(extract(segmentation, volume), labels), 'Scene segmentation differs from exchange')
        require(segmentation.GetSegmentation().ContainsRepresentation('Closed surface'), 'Missing closed surfaces')
        for index in range(segmentation.GetSegmentation().GetNumberOfSegments()):
            surface = segmentation.GetSegmentation().GetNthSegment(index).GetRepresentation('Closed surface')
            require(surface is not None and surface.GetNumberOfPoints() > 0, 'Empty closed surface')
        return True

    def check_embedded_points():
        node = named('PoreCenters', 'vtkMRMLMarkupsFiducialNode')
        tags(node)
        points = point_values(node)
        points_match(points, expected_points)
        if standalone_points is not None and result.get('markups_exchange'):
            require(len(points) == len(standalone_points), 'Embedded landmark count differs')
            for embedded, standalone in zip(points, standalone_points):
                require(embedded[:2] == standalone[:2], 'Embedded landmark metadata differs')
                require(np.allclose(embedded[2], standalone[2], atol=AFFINE_TOL_MM, rtol=0), 'Embedded landmark position differs')
        return True

    def check_table():
        table = named('Measurements', 'vtkMRMLTableNode')
        tags(table)
        require(tuple(table.GetColumnName(index) for index in range(table.GetNumberOfColumns())) == FIELDS, 'Wrong table columns')
        require(all(table.GetTable().GetColumn(index).IsA('vtkStringArray') for index in range(table.GetNumberOfColumns())), 'Non-string table columns')
        fields, rows = read_csv(output / 'measurements.csv')
        require(fields == FIELDS and all(set(row) == set(FIELDS) and all(isinstance(value, str) for value in row.values()) for row in rows), 'Malformed CSV cells')
        require(len(rows) == table.GetNumberOfRows(), 'Wrong table row count')
        return all(table.GetCellText(row_index, column_index) == row[field]
                   for row_index, row in enumerate(rows) for column_index, field in enumerate(FIELDS))

    check('nifti', check_nifti)
    check('markups_exchange', check_markups)
    check('seg_nrrd', lambda: np.array_equal(
        extract(slicer.util.loadSegmentation(str(output / 'final.seg.nrrd')), input_volume), labels))
    safe, reason = preflight['scene']
    if safe:
        safe, reason = checked(lambda: archive_safe(output / 'scene.mrb'))
    if safe:
        slicer.mrmlScene.Clear(0)
        check('scene_loaded', lambda: slicer.util.loadScene(str(output / 'scene.mrb')))
        if result['scene_loaded']:
            check('scene', check_scene)
            check('embedded_markups', check_embedded_points)
            check('table', check_table)
    else:
        result['errors']['archive'] = reason
    return result


def main():
    job = read_json(Path(os.environ['VEM_NATIVE_JOB']))
    slicer.app.temporaryPath = os.environ['TMPDIR']
    slicer.app.applicationLogic().SetTemporaryPath(os.environ['TMPDIR'])
    runtime = {'version': str(slicer.app.applicationVersion),
               'revision': str(slicer.app.repositoryRevision),
               'python': '.'.join(map(str, sys.version_info[:3]))}
    reports = []
    for output, preflight in zip(job['outputs'], job['preflight'], strict=True):
        slicer.mrmlScene.Clear(0)
        volume = slicer.util.loadVolume(str(Path(job['input']) / 'em_crop.nrrd'))
        grid(volume)
        raw = slicer.util.arrayFromVolume(volume).copy()
        assert raw.dtype == np.uint8
        reports.append(inspect_output(Path(output), raw, volume, preflight))
    Path(job['report']).write_text(json.dumps({'healthy': True, 'runtime': runtime, 'outputs': reports}, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
