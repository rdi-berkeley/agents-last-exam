import json
import os
from pathlib import Path
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

from candidate import CandidateInvalid, candidate_result, read_csv, require
from protocol import CHECKS, validate_native_report

AFFINE = np.diag([8e-6, 8e-6, 8e-6, 1.0])
TOLERANCE = 5e-10
CLASSES = {'Heterochromatin': 1, 'Euchromatin': 2}
FIELDS = ('segment', 'label', 'voxel_count', 'volume_um3', 'mean_stored_intensity',
          'median_depth_nm', 'q90_depth_nm', 'deep_fraction_ge320')
PROFILE_FIELDS = ('shell', 'depth_min_nm', 'depth_max_nm', 'nuclear_voxels',
                  'heterochromatin_voxels', 'euchromatin_voxels',
                  'heterochromatin_occupancy', 'euchromatin_occupancy')


def matrix(node):
    value = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(value)
    return slicer.util.arrayFromVTKMatrix(value)


def same_grid(node):
    require(node is not None and node.GetImageData() is not None, 'Missing volume data')
    if node.IsA('vtkMRMLTransformableNode'):
        require(not node.GetTransformNodeID(), 'Parent transform forbidden')
    require(np.allclose(matrix(node), AFFINE, rtol=0, atol=TOLERANCE), 'Wrong native affine')
    require(tuple(node.GetImageData().GetDimensions()) == (200, 200, 200), 'Wrong native dimensions')


def named(name, class_name):
    matches = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(matches) == 1, 'Expected unique node: ' + name)
    return matches[0]


def tags(node):
    for key, value in dict(TaskID='VEM-SEG-023', TaskRevision='v1', CellMapCrop='crop195').items():
        require(node.GetAttribute(key) == value, 'Incorrect tag: ' + key)
    if node.IsA('vtkMRMLTransformableNode'):
        require(not node.GetTransformNodeID(), 'Parent transform forbidden')


def extract(segmentation_node, shape):
    require(segmentation_node and (not segmentation_node.GetTransformNodeID()))
    segmentation = segmentation_node.GetSegmentation()
    require(segmentation.GetNumberOfSegments() == 2, 'Expected exactly two classes')
    require(segmentation.ContainsRepresentation('Binary labelmap'), 'Missing editable binary labelmaps')
    labels = np.zeros(shape, dtype=np.uint16)
    found = set()
    for index in range(2):
        identifier = segmentation.GetNthSegmentID(index)
        segment = segmentation.GetSegment(identifier)
        name = segment.GetName()
        require(name in CLASSES and name not in found, 'Invalid or duplicate class name')
        found.add(name)
        binary = slicer.vtkOrientedImageData()
        if not segmentation_node.GetBinaryLabelmapRepresentation(identifier, binary):
            raise RuntimeError('Native binary-labelmap extraction failed')
        transform = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(transform)
        affine = slicer.util.arrayFromVTKMatrix(transform)
        require(np.allclose(affine[:3, :3], AFFINE[:3, :3], rtol=0, atol=TOLERANCE), 'Segmentation resampled')
        offset = affine[:3, 3] / 8e-6
        require(np.allclose(offset, np.rint(offset), rtol=0, atol=TOLERANCE / 8e-06), 'Off-lattice origin')
        extent = binary.GetExtent()
        start = np.rint(offset).astype(int) + np.array(extent[::2])
        scalars = binary.GetPointData().GetScalars()
        require(scalars is not None, 'Empty class representation')
        mask = vtk_to_numpy(scalars).reshape(binary.GetDimensions()[::-1]) != 0
        positions = np.nonzero(mask)
        require(len(positions[0]), 'Empty required class')
        positions = tuple(axis + shift for axis, shift in zip(positions, start[::-1]))
        require(all((axis.min() >= 0 and axis.max() < bound for axis, bound in zip(positions, shape))), 'Foreground beyond original lattice')
        require(not np.any(labels[positions]), 'Overlapping classes')
        labels[positions] = CLASSES[name]
    return labels


def table_matches(name, csv_path, fields):
    table = named(name, 'vtkMRMLTableNode')
    tags(table)
    require(tuple((table.GetColumnName(index) for index in range(table.GetNumberOfColumns()))) == fields)
    require(all((table.GetTable().GetColumn(index).IsA('vtkStringArray') for index in range(table.GetNumberOfColumns()))))
    header, rows = read_csv(csv_path, 5)
    require(header == fields and len(rows) == table.GetNumberOfRows())
    require(all(set(row) == set(fields) and all(isinstance(value, str) for value in row.values()) for row in rows),
            'Malformed table CSV cells')
    require(all((table.GetCellText(row_index, column) == row[field] for row_index, row in enumerate(rows) for column, field in enumerate(fields))))
    return True


def inspect(request):
    output, source = Path(request['output']), Path(request['input'])
    labels = np.load(request['labels'], allow_pickle=False)
    slicer.mrmlScene.Clear(0)
    volume = slicer.util.loadVolume(str(source / 'em_crop.nrrd'))
    same_grid(volume)
    raw = slicer.util.arrayFromVolume(volume).copy()
    domain_node = slicer.util.loadVolume(str(source / 'nuclear_domain.nrrd'), {'labelmap': True})
    same_grid(domain_node)
    domain = slicer.util.arrayFromVolume(domain_node).copy()
    result = dict.fromkeys(CHECKS, False)
    result.update({'schema_version': 1, 'healthy': False,
                   'errors': dict.fromkeys(CHECKS, 'Scene or exchange content failed structural checks'), 'software': {
        'version': str(slicer.app.applicationVersion), 'revision': str(slicer.app.repositoryRevision)}})

    def run(name, action):
        passed, reason = candidate_result(action)
        result[name] = passed
        if passed:
            result['errors'].pop(name, None)
        else:
            result['errors'][name] = reason or 'Candidate check returned false'

    def nifti():
        node = slicer.util.loadVolume(str(output / 'final_labels.nii.gz'), {'labelmap': True})
        same_grid(node)
        values = slicer.util.arrayFromVolume(node)
        require(np.array_equal(values, labels))
        return True

    def exchange():
        node = slicer.util.loadSegmentation(str(output / 'final.seg.nrrd'))
        require(np.array_equal(extract(node, labels.shape), labels))
        return True

    def scene():
        source_volume = named('Cell FIB-SEM', 'vtkMRMLScalarVolumeNode')
        same_grid(source_volume)
        source_array = slicer.util.arrayFromVolume(source_volume)
        require(source_array.dtype == np.uint8 and np.array_equal(source_array, raw))
        embedded_domain = named('NuclearDomain', 'vtkMRMLLabelMapVolumeNode')
        same_grid(embedded_domain)
        require(np.array_equal(slicer.util.arrayFromVolume(embedded_domain), domain))
        template = named('StartingTemplate', 'vtkMRMLSegmentationNode')
        segments = template.GetSegmentation()
        require(segments.GetNumberOfSegments() == 1 and segments.GetNthSegment(0).GetName() == 'Empty')
        require(segments.ContainsRepresentation('Binary labelmap'))
        try:
            geometry = np.array([float(value) for value in segments.GetConversionParameter('Reference image geometry').split(';') if value])
        except ValueError as error:
            raise CandidateInvalid('Malformed template reference geometry') from error
        require(geometry.shape == (22,), 'Missing template reference geometry')
        require(np.allclose(geometry[:16].reshape(4, 4), AFFINE, rtol=0, atol=TOLERANCE))
        require(np.array_equal(geometry[16:], [0, 199, 0, 199, 0, 199]))
        representation = segments.GetNthSegment(0).GetRepresentation('Binary labelmap')
        scalars = None if representation is None else representation.GetPointData().GetScalars()
        require(scalars is None or not np.any(vtk_to_numpy(scalars)))
        final = named('ChromatinCompartments', 'vtkMRMLSegmentationNode')
        for node in (source_volume, embedded_domain, template, final):
            tags(node)
        require(np.array_equal(extract(final, labels.shape), labels))
        require(final.GetSegmentation().ContainsRepresentation('Closed surface'), 'Missing saved surface representation')
        for index in range(2):
            surface = final.GetSegmentation().GetNthSegment(index).GetRepresentation('Closed surface')
            require(surface and surface.GetNumberOfPoints() > 0)
        return True

    run('nifti', nifti)
    if request['safe_segmentation']:
        run('seg_nrrd', exchange)
    if request['safe_scene']:
        slicer.mrmlScene.Clear(0)
        loaded = slicer.util.loadScene(str(output / 'scene.mrb'))
        if not loaded:
            raise RuntimeError('Native scene reader did not complete after structural preflight')
        run('scene_loaded', lambda: True)
        run('mrb_scene', scene)
        run('mrb_table', lambda: table_matches('Measurements', output / 'measurements.csv', FIELDS))
        run('embedded_radial_profile', lambda: table_matches('RadialProfile', output / 'radial_profile.csv', PROFILE_FIELDS))
    result['healthy'] = True
    return validate_native_report(result)


def main():
    request = json.loads(Path(os.environ['VEM_NATIVE_REQUEST']).read_text())
    temporary = Path(request['temporary'])
    temporary.mkdir(parents=True, exist_ok=True)
    slicer.app.temporaryPath = str(temporary)
    slicer.app.applicationLogic().SetTemporaryPath(str(temporary))
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    result = inspect(request)
    Path(request['report']).write_text(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        slicer.util.exit(1)
    else:
        slicer.util.exit(0)
