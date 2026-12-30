import os
import re
import sys
import traceback
from pathlib import Path

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import (
    AFFINE_MM, AFFINE_TOL_MM, CROP, ER_NAME, FIELDS, FINAL_NAME, PROX_NAME,
    TABLE_NAME, TASK_ID, TEMPLATE_NAME, VERSION, VOLUME_NAME,
    proximity, read_csv, read_labels_nii, split_exchange, write_json,
)
from errors import record_candidate_operation, require


def same_grid(node):
    matrix = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(matrix)
    require(not node.GetTransformNodeID(), 'Parent transform is not permitted')
    require(np.allclose(slicer.util.arrayFromVTKMatrix(matrix), AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0), 'Wrong native affine')
    require(slicer.util.arrayFromVolume(node).shape == (100, 100, 100), 'Wrong native shape')


def get_named(name, class_name):
    matches = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(matches) == 1, f'Expected one {class_name} named {name}; found {len(matches)}')
    return matches[0]


def check_tags(node):
    require(node.GetAttribute('TaskID') == TASK_ID, 'Wrong TaskID')
    require(node.GetAttribute('TaskRevision') == VERSION, 'Wrong TaskRevision')
    require(node.GetAttribute('CellMapCrop') == CROP, 'Wrong CellMapCrop')


def check_nifti(path, expected):
    decoded = read_labels_nii(path, expected.shape)
    node = slicer.util.loadVolume(str(path), {'labelmap': True})
    try:
        same_grid(node)
        return np.array_equal(decoded, expected) and np.array_equal(slicer.util.arrayFromVolume(node), expected)
    finally:
        if node:
            slicer.mrmlScene.RemoveNode(node)


def check_proximity_node(node, expected):
    same_grid(node)
    check_tags(node)
    return np.array_equal(slicer.util.arrayFromVolume(node), expected)


def check_table_node(table, csv_path):
    check_tags(table)
    require(tuple(table.GetColumnName(column) for column in range(table.GetNumberOfColumns())) == FIELDS, 'Wrong table columns')
    require(all(table.GetTable().GetColumn(column).IsA('vtkStringArray') for column in range(len(FIELDS))), 'Expected string columns')
    fields, rows = read_csv(csv_path)
    require(fields == FIELDS and all(set(row) == set(FIELDS) and None not in row.values() for row in rows), 'Wrong CSV schema')
    return len(rows) == table.GetNumberOfRows() and all(
        table.GetCellText(row_index, column) == row[field]
        for row_index, row in enumerate(rows) for column, field in enumerate(FIELDS))


def extract(segmentation, volume):
    require(segmentation and segmentation.IsA('vtkMRMLSegmentationNode'), 'Expected segmentation node')
    require(not segmentation.GetTransformNodeID(), 'Parent transform is not permitted')
    result = np.zeros((100, 100, 100), dtype=np.uint16)
    encoding = set()
    segments = segmentation.GetSegmentation()
    for position in range(segments.GetNumberOfSegments()):
        identifier = segments.GetNthSegmentID(position)
        name = segments.GetSegment(identifier).GetName()
        if name == ER_NAME:
            code = 1
        else:
            require(bool(re.fullmatch(r'M[0-9]{4,}', name)), f'Invalid segment name: {name}')
            digits = name[1:].lstrip('0')
            require(0 < len(digits) <= 5, f'Invalid instance ordinal: {name}')
            ordinal = int(digits)
            require(ordinal <= 65534, f'Invalid instance ordinal: {name}')
            code = ordinal + 1
        require(code not in encoding, 'Duplicate segment identity')
        encoding.add(code)
        binary = slicer.vtkOrientedImageData()
        require(segments.GetSegment(identifier).GetRepresentation('Binary labelmap') is not None, 'Missing binary labelmap')
        if not segmentation.GetBinaryLabelmapRepresentation(identifier, binary):
            raise RuntimeError('Could not copy an existing binary labelmap')
        matrix = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(matrix)
        affine = slicer.util.arrayFromVTKMatrix(matrix)
        require(np.allclose(affine[:3, :3], AFFINE_MM[:3, :3], atol=AFFINE_TOL_MM, rtol=0), 'Wrong segment affine')
        shift = affine[:3, 3] / 8e-6
        require(np.isfinite(shift).all() and np.allclose(shift, np.rint(shift), atol=AFFINE_TOL_MM / 8e-6, rtol=0), 'Off-lattice segment origin')
        scalars = binary.GetPointData().GetScalars()
        require(scalars is not None, 'Blank segment')
        values = vtk_to_numpy(scalars).reshape(binary.GetDimensions()[::-1])
        nonzero = np.argwhere(values != 0)
        require(len(nonzero), 'Blank segment')
        extent = np.array(binary.GetExtent())[::2]
        lower = nonzero.min(axis=0)[::-1] + extent + np.rint(shift)
        upper = nonzero.max(axis=0)[::-1] + extent + np.rint(shift)
        require(np.all(lower >= 0) and np.all(upper < 100), 'Material outside the supplied crop')
        mask = slicer.util.arrayFromSegmentBinaryLabelmap(segmentation, identifier, volume) != 0
        require(mask.any() and not result[mask].any(), 'Empty or overlapping segment')
        result[mask] = code
    return result


def verify_native():
    source = Path(__file__).resolve().parent / 'assets/input'
    output = Path(os.environ['VEM_OUTPUT'])
    report = Path(os.environ['VEM_NATIVE_REPORT'])
    result = {'healthy': True, 'errors': {}, 'runtime': {
        'slicer': str(slicer.app.applicationVersion),
        'revision': str(slicer.app.repositoryRevision),
        'python': '.'.join(map(str, sys.version_info[:3])),
    }}
    volume = slicer.util.loadVolume(str(source / 'em_crop.nrrd'))
    same_grid(volume)
    raw = slicer.util.arrayFromVolume(volume).copy()
    assert raw.dtype == np.uint8
    from native_preflight import run as preflight
    result['preflight'] = preflight(extract, volume, check_nifti, check_proximity_node, check_table_node)
    labels = read_labels_nii(output / 'final_labels.nii.gz', raw.shape)
    er, mitochondria = split_exchange(labels)
    _, expected_proximal = proximity(er, mitochondria)

    def run(name, operation):
        record_candidate_operation(result, name, operation)

    def load_scene():
        slicer.mrmlScene.Clear(0)
        return slicer.util.loadScene(str(output / 'scene.mrb'))

    def check_scene():
        original = get_named(VOLUME_NAME, 'vtkMRMLScalarVolumeNode')
        same_grid(original)
        original_values = slicer.util.arrayFromVolume(original)
        require(original_values.dtype == np.uint8 and np.array_equal(original_values, raw), 'Changed source volume')
        template = get_named(TEMPLATE_NAME, 'vtkMRMLSegmentationNode')
        require(not template.GetTransformNodeID(), 'Transformed starter template')
        starter = template.GetSegmentation()
        require(starter.GetNumberOfSegments() == 1 and starter.GetNthSegment(0).GetName() == 'Empty', 'Changed starter template')
        representation = starter.GetNthSegment(0).GetRepresentation('Binary labelmap')
        scalars = None if representation is None else representation.GetPointData().GetScalars()
        require(scalars is None or not np.any(vtk_to_numpy(scalars)), 'Nonempty starter template')
        final = get_named(FINAL_NAME, 'vtkMRMLSegmentationNode')
        for node in (original, template, final):
            check_tags(node)
        require(np.array_equal(extract(final, original), labels), 'Scene and exchange masks differ')
        if not final.CreateClosedSurfaceRepresentation():
            raise RuntimeError('Closed-surface generation failed for valid binary masks')
        for position in range(final.GetSegmentation().GetNumberOfSegments()):
            surface = final.GetSegmentation().GetNthSegment(position).GetRepresentation('Closed surface')
            require(surface and surface.GetNumberOfPoints() > 0, 'Missing or empty closed surface')
        return True

    def check_proximity():
        node = get_named(PROX_NAME, 'vtkMRMLLabelMapVolumeNode')
        return check_proximity_node(node, expected_proximal)

    def check_table():
        table = get_named(TABLE_NAME, 'vtkMRMLTableNode')
        return check_table_node(table, output / 'measurements.csv')

    run('nifti', lambda: check_nifti(output / 'final_labels.nii.gz', labels))
    run('proximal_exchange', lambda: check_nifti(output / 'proximal_boundary.nii.gz', expected_proximal))
    if os.environ['VEM_READABLE_SEGMENTATION'] == '1':
        run('seg_nrrd', lambda: np.array_equal(extract(
            slicer.util.loadSegmentation(str(output / 'final.seg.nrrd')), volume), labels))
    else:
        result['seg_nrrd'] = False
    if os.environ['VEM_SAFE_MRB'] == '1':
        run('scene_loaded', load_scene)
        if result['scene_loaded']:
            run('scene', check_scene)
            run('embedded_proximity', check_proximity)
            run('table', check_table)
    write_json(report, result)


if __name__ == '__main__':
    try:
        slicer.app.temporaryPath = os.environ['TMPDIR']
        verify_native()
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
