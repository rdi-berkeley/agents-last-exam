import csv
import json
import os
from pathlib import Path
import re
import sys
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

from native_io import native_load

AFFINE = np.diag([0.0000086, 0.0000086, 0.001, 1.0])
TOL = 5e-10
ROLES = ('Axon', 'InnerTongue', 'Myelin')


class InvalidNative(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidNative(message)


def matrix(node):
    value = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(value)
    return slicer.util.arrayFromVTKMatrix(value)


def grid(node):
    require(node is not None and not node.GetTransformNodeID(), 'Missing node or parent transform')
    require(np.allclose(matrix(node), AFFINE, atol=TOL, rtol=0), 'Wrong native volume geometry')


def tags(node):
    for key, value in (('TaskID', 'VEM-SEG-022'), ('TaskRevision', 'v2'), ('CellMapCrop', 'P03A_Frame2_roi0_x689_y49')):
        require(node.GetAttribute(key) == value, 'Incorrect node tag: ' + key)


def named(name, class_name):
    matches = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(matches) == 1, 'Missing or duplicate node: ' + name)
    return matches[0]


def extract(segmentation, expected, fiber_names=None):
    require(segmentation is not None and not segmentation.GetTransformNodeID(), 'Missing or transformed segmentation')
    segments = segmentation.GetSegmentation()
    require(segments.GetNumberOfSegments() == np.count_nonzero(np.unique(expected)), 'Wrong number of nonempty segments')
    result = np.zeros(expected.shape, dtype=np.uint16)
    used = set()
    spellings = dict(fiber_names or {})
    for index in range(segments.GetNumberOfSegments()):
        identifier = segments.GetNthSegmentID(index)
        segment = segments.GetSegment(identifier)
        title = segment.GetName()
        match = re.fullmatch(r'F([0-9]{4,})_(Axon|InnerTongue|Myelin)', title)
        require(match is not None, 'Wrong editable segment name')
        digits = match.group(1).lstrip('0') or '0'
        require(len(digits) <= 5, 'Segment number exceeds uint16 encoding')
        number = int(digits)
        require(0 < number <= 21845, 'Noncanonical segment number')
        prefix = title.split('_')[0]
        require(spellings.setdefault(number, prefix) == prefix, 'Inconsistent fiber ID spelling')
        code = 3 * number - 2 + ROLES.index(match.group(2))
        require(code not in used, 'Duplicate segment identity')
        used.add(code)
        require(segment.GetRepresentation('Binary labelmap') is not None, 'No editable binary labelmap')
        image = slicer.vtkOrientedImageData()
        require(segmentation.GetBinaryLabelmapRepresentation(identifier, image), 'Cannot read binary representation')
        transform = vtk.vtkMatrix4x4()
        image.GetImageToWorldMatrix(transform)
        affine = slicer.util.arrayFromVTKMatrix(transform)
        require(np.allclose(affine[:3, :3], AFFINE[:3, :3], atol=TOL, rtol=0), 'Segment is off the native lattice')
        steps = np.diag(AFFINE)[:3]
        shift = affine[:3, 3] / steps
        require(np.isfinite(shift).all() and np.all(np.abs(shift - np.rint(shift)) <= TOL / steps), 'Noninteger lattice offset')
        scalars = image.GetPointData().GetScalars()
        require(scalars is not None and scalars.GetNumberOfComponents() == 1, 'Missing binary mask')
        extent = image.GetExtent()
        dimensions = image.GetDimensions()
        binary = vtk_to_numpy(scalars).reshape(dimensions[::-1])
        zs, ys, xs = np.nonzero(binary)
        require(len(xs) > 0, 'Empty exported segment')
        xs = xs + extent[0] + int(round(shift[0]))
        ys = ys + extent[2] + int(round(shift[1]))
        zs = zs + extent[4] + int(round(shift[2]))
        require(np.all((xs >= 0) & (xs < 384) & (ys >= 0) & (ys < 384) & (zs == 0)), 'Segment has occupied pixels outside source')
        require(not result[zs, ys, xs].any(), 'Role masks overlap')
        result[zs, ys, xs] = code
    require(np.array_equal(result, expected), 'Editable masks differ from exchange labels')
    return True


def table(name, csv_path):
    node = named(name, 'vtkMRMLTableNode')
    tags(node)
    with csv_path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.reader(stream, strict=True))
    require(rows and node.GetNumberOfColumns() == len(rows[0]) and node.GetNumberOfRows() == len(rows) - 1,
            'Wrong native table dimensions')
    for column_index, column_name in enumerate(rows[0]):
        require(node.GetColumnName(column_index) == column_name, 'Wrong table column order')
        require(isinstance(node.GetTable().GetColumn(column_index), vtk.vtkStringArray), 'Table columns must be strings')
    require(all(len(row) == len(rows[0]) for row in rows), 'Invalid CSV row length')
    require(all(node.GetCellText(row_index, column_index) == value for row_index, row in enumerate(rows[1:])
                for column_index, value in enumerate(row)), 'Native table strings differ from CSV')
    return True


def inspect(config):
    source = Path(config['source'])
    output = Path(config['output'])
    labels = np.load(config['labels'], allow_pickle=False)
    raw = np.load(config['raw'], allow_pickle=False)
    work = Path(config['scratch'])
    slicer.app.temporaryPath = str(work)
    slicer.app.applicationLogic().SetTemporaryPath(str(work))
    if not slicer.util.loadScene(str(source / 'start.mrb')):
        raise RuntimeError('Trusted starter failed to reopen: native runtime unavailable')
    baseline = named('Optic Nerve TEM', 'vtkMRMLScalarVolumeNode')
    grid(baseline)
    if not np.array_equal(slicer.util.arrayFromVolume(baseline), raw):
        raise RuntimeError('Trusted starter differs from raw input')
    result = dict(healthy=True, errors={}, software=dict(version=str(slicer.app.applicationVersion),
                  revision=str(slicer.app.repositoryRevision), python='.'.join(map(str, sys.version_info[:3]))))
    fiber_names = {}
    identity_csv = 'measurements.csv' if config['csv_valid'] else 'fiber_sector_audit.csv' if config['sector_valid'] else None
    if identity_csv:
        with (output / identity_csv).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            for row in reader:
                prefix = row['fiber_id']
                number = int(prefix[1:].lstrip('0') or '0')
                require(fiber_names.setdefault(number, prefix) == prefix, 'Inconsistent fiber ID spelling in CSV')

    def run(name, action):
        try:
            result[name] = bool(action())
        except InvalidNative as error:
            result[name] = False
            result['errors'][name] = str(error)

    def nifti():
        node = native_load(lambda path: slicer.util.loadVolume(path, {'labelmap': True}), output / 'final_labels.nii.gz')
        grid(node)
        require(np.array_equal(slicer.util.arrayFromVolume(node), labels), 'Native NIfTI data mismatch')
        return True

    def scene():
        source_node = named('Optic Nerve TEM', 'vtkMRMLScalarVolumeNode')
        grid(source_node)
        source_array = slicer.util.arrayFromVolume(source_node)
        require(source_array.dtype == np.uint8 and np.array_equal(source_array, raw), 'Source pixels/type changed')
        template = named('StartingTemplate', 'vtkMRMLSegmentationNode')
        require(not template.GetTransformNodeID(), 'Transformed starter')
        original = template.GetSegmentation()
        require(original.GetNumberOfSegments() == 1 and original.GetNthSegment(0).GetName() == 'Empty', 'Starter not preserved')
        representation = original.GetNthSegment(0).GetRepresentation('Binary labelmap')
        scalar_data = None if representation is None else representation.GetPointData().GetScalars()
        require(scalar_data is None or not np.any(vtk_to_numpy(scalar_data)), 'Starter is not empty')
        final = named('MyelinatedFibers', 'vtkMRMLSegmentationNode')
        for node in (source_node, template, final, named('Measurements', 'vtkMRMLTableNode'), named('FiberSectorAudit', 'vtkMRMLTableNode')):
            tags(node)
        return extract(final, labels, fiber_names)

    run('nifti', nifti)
    if config['seg_readable']:
        run('seg_nrrd', lambda: extract(native_load(slicer.util.loadSegmentation, output / 'final.seg.nrrd'), labels, fiber_names))
    else:
        result['seg_nrrd'] = False
        result['errors']['seg_nrrd'] = 'Independent decoder confirmed malformed NRRD content'
    for key in ('mrb_scene', 'mrb_table', 'embedded_sectors'):
        result[key] = False
    if config['safe_mrb']:
        slicer.mrmlScene.Clear(0)
        run('scene_loaded', lambda: native_load(slicer.util.loadScene, output / 'scene.mrb'))
        if result['scene_loaded']:
            run('mrb_scene', scene)
            if config['csv_valid']:
                run('mrb_table', lambda: table('Measurements', output / 'measurements.csv'))
            if config['sector_valid']:
                run('embedded_sectors', lambda: table('FiberSectorAudit', output / 'fiber_sector_audit.csv'))
    return result


def main():
    config = json.loads(Path(os.environ['VEM_NATIVE_CONFIG']).read_text())
    result = inspect(config)
    Path(config['report']).write_text(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
