import csv
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path, PurePosixPath
import sys
import traceback
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy, numpy_to_vtk, numpy_to_vtkIdTypeArray

sys.path.insert(0, str(Path(__file__).parent))
from contract import COLUMNS, LABELS
from interface_geometry import INTERFACES, shared_faces, quads_in_world
from model_geometry import canonical_quads


class CandidateInvalid(Exception):
    pass


def require(condition, message):
    if not condition:
        raise CandidateInvalid(message)


def matrix(node):
    transform = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(transform)
    return np.array([[transform.GetElement(row, column) for column in range(4)] for row in range(4)])


def identity_parent(node):
    parent = node.GetParentTransformNode()
    if parent is None:
        return True
    transform = vtk.vtkMatrix4x4()
    return bool(parent.IsTransformToWorldLinear() and parent.GetMatrixTransformToWorld(transform)
                and np.allclose([[transform.GetElement(row, column) for column in range(4)]
                                 for row in range(4)], np.eye(4), atol=1e-8, rtol=0))


def unique(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    require(len(nodes) == 1, 'Missing or duplicate node: ' + name)
    return nodes[0]


def ct_matches(volume, affine, pixels):
    return bool(identity_parent(volume) and np.allclose(matrix(volume), affine, atol=1e-4, rtol=0)
                and np.array_equal(slicer.util.arrayFromVolume(volume), pixels))


def mask_matches(node, volume, expected):
    segments = node.GetSegmentation()
    if not identity_parent(node) or segments.GetNumberOfSegments() != 3:
        return False
    for code, name in LABELS.items():
        segment = segments.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
        binary = segment.GetRepresentation(slicer.vtkSegmentationConverter.GetSegmentationBinaryLabelmapRepresentationName())
        if binary is None:
            return False
        if binary.GetNumberOfPoints() == 0:
            if np.any(expected == code):
                return False
            continue
        transform = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(transform)
        segment_affine = np.array([[transform.GetElement(row, column) for column in range(4)] for row in range(4)])
        relative = np.linalg.solve(matrix(volume), segment_affine)
        if not (np.allclose(relative[:3, :3], np.eye(3), atol=1e-4, rtol=0)
                and np.allclose(relative[:3, 3], np.rint(relative[:3, 3]), atol=1e-4, rtol=0)):
            return False
        actual = slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume)
        if not np.array_equal(actual != 0, expected == code):
            return False
    return True


def ordered_segments(node):
    segments = node.GetSegmentation()
    return [segments.GetNthSegmentID(index) for index in range(segments.GetNumberOfSegments())] == list(LABELS.values())


def bundle_members(path):
    try:
        with zipfile.ZipFile(path) as bundle:
            names = bundle.namelist()
            require(len(set(names)) == len(names), 'Duplicate MRB members')
            for info in bundle.infolist():
                name = PurePosixPath(info.filename)
                require(not name.is_absolute() and '..' not in name.parts
                        and ':' not in info.filename and '\\' not in info.filename
                        and (info.external_attr >> 16) & 0o170000 != 0o120000,
                        'Unsafe MRB entry')
            require(bundle.testzip() is None, 'MRB CRC failure')
            scenes = [PurePosixPath(name) for name in names if name.endswith('.mrml')]
            require(len(scenes) == 1, 'MRB must contain one MRML scene')
            try:
                scene = ET.fromstring(bundle.read(str(scenes[0])))
            except ET.ParseError as error:
                raise CandidateInvalid('Unreadable MRML XML') from error
            for element in scene.iter():
                if not element.tag.endswith('Storage'):
                    continue
                for attribute, value in element.attrib.items():
                    if not value:
                        continue
                    if attribute.lower() == 'uri' or attribute.startswith('uriListMember'):
                        raise CandidateInvalid('External storage URI')
                    if attribute == 'fileName' or attribute.startswith('fileListMember'):
                        dependency = PurePosixPath(value.replace('\\', '/'))
                        require(not dependency.is_absolute() and ':' not in value and '..' not in dependency.parts,
                                'External scene dependency')
                        if attribute.startswith('fileListMember'):
                            require(str(scenes[0].parent / dependency) in names, 'Unembedded declared dependency')
            return scenes[0].parent, set(names)
    except (zipfile.BadZipFile, zlib.error, EOFError) as error:
        raise CandidateInvalid('Unreadable MRB') from error


def embedded(node, root, members):
    storage = node.GetStorageNode()
    if storage is None or not storage.GetFileName() or storage.GetURI():
        return False
    path = PurePosixPath(storage.GetFileName().replace('\\', '/'))
    return not path.is_absolute() and ':' not in str(path) and '..' not in path.parts and (root / path).as_posix() in members


def models_equal(mask, affine, root, members):
    groups = shared_faces(mask.transpose(2, 1, 0))
    for name, spec in INTERFACES.items():
        node = unique('vtkMRMLModelNode', spec['node'])
        if not identity_parent(node):
            return False
        poly = node.GetPolyData()
        expected = quads_in_world(groups[name], affine)
        if len(expected) == 0:
            if poly is not None and poly.GetNumberOfCells() != 0:
                return False
            storage = node.GetStorageNode()
            if storage is not None:
                filename = (storage.GetFileName() or '').replace('\\', '/')
                path = PurePosixPath(filename)
                if storage.GetURI() or path.is_absolute() or ':' in filename or '..' in path.parts:
                    return False
            continue
        if (not embedded(node, root, members) or poly is None
                or poly.GetNumberOfCells() != len(expected) or poly.GetNumberOfPolys() != len(expected)):
            return False
        polygons = poly.GetPolys()
        offsets = vtk_to_numpy(polygons.GetOffsetsArray())
        if not np.all(np.diff(offsets) == 4):
            return False
        indices = vtk_to_numpy(polygons.GetConnectivityArray()).reshape(-1, 4)
        if poly.GetPoints() is None:
            return False
        points = vtk_to_numpy(poly.GetPoints().GetData())
        if np.any(indices < 0) or np.any(indices >= len(points)):
            return False
        if canonical_quads(points[indices], affine) != canonical_quads(expected, affine):
            return False
    return True


def table_matches(node, path):
    try:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = [row for row in csv.reader(stream) if row]
        table = node.GetTable()
        if (len(rows) != 4 or tuple(rows[0]) != COLUMNS or table.GetNumberOfColumns() != 9
                or table.GetNumberOfRows() != 3 or tuple(table.GetColumnName(index) for index in range(9)) != COLUMNS):
            return False
        for row_index, row in enumerate(rows[1:]):
            if len(row) != 9:
                return False
            for column, expected in enumerate(row):
                actual = node.GetCellText(row_index, column)
                if actual == expected:
                    continue
                if column == 1 or not expected or not actual:
                    return False
                if column in (0, 2):
                    if Decimal(actual) != Decimal(expected):
                        return False
                elif not abs(float(actual) - float(expected)) <= (0.001 if column == 3 else 0.05):
                    return False
        return True
    except (ValueError, UnicodeError, csv.Error, InvalidOperation):
        return False


def candidate_load(loader, path):
    try:
        node = loader(str(path))
    except RuntimeError as error:
        if str(error).startswith('Failed to load node from file:'):
            raise CandidateInvalid('Native reader rejected ' + path.name) from error
        raise
    require(node, 'Native reader rejected ' + path.name)
    return node


def inspect(request):
    folder = Path(request['submission'])
    original = slicer.util.loadVolume(request['ct'])
    affine = matrix(original)
    original_pixels = slicer.util.arrayFromVolume(original).copy()
    label = candidate_load(slicer.util.loadLabelVolume, folder / 'final_labels.nii.gz')
    expected = slicer.util.arrayFromVolume(label).copy()
    require(np.allclose(matrix(label), affine, atol=1e-4, rtol=0), 'Native label affine mismatch')
    checks = {}
    try:
        standalone = candidate_load(slicer.util.loadSegmentation, folder / 'final.seg.nrrd')
        checks['standalone_mask_equal'] = mask_matches(standalone, original, expected)
        checks['standalone_segment_order'] = ordered_segments(standalone)
    except CandidateInvalid as error:
        checks['standalone_mask_equal'] = False
        checks['standalone_error'] = str(error)
    slicer.mrmlScene.Clear(0)
    try:
        root, members = bundle_members(folder / 'scene.mrb')
        candidate_load(slicer.util.loadScene, folder / 'scene.mrb')
        volume = unique('vtkMRMLScalarVolumeNode', 'CT')
        before = unique('vtkMRMLSegmentationNode', 'InitialSegmentation')
        after = unique('vtkMRMLSegmentationNode', 'FinalSegmentation')
        table = unique('vtkMRMLTableNode', 'Measurements')
        checks.update(
            ct_equal=ct_matches(volume, affine, original_pixels),
            initial_empty=mask_matches(before, volume, np.zeros_like(expected)),
            scene_mask_equal=mask_matches(after, volume, expected),
            scene_segment_order=ordered_segments(after) and ordered_segments(before),
            interface_models_equal=models_equal(expected, affine, root, members),
            measurement_table_equal=embedded(table, root, members) and table_matches(table, folder / 'measurements.csv'),
            self_contained=all(embedded(node, root, members) for node in (volume, before, after)),
        )
    except CandidateInvalid as error:
        checks['scene_error'] = str(error)
    return {'checks': checks, 'slicer_version': slicer.app.applicationVersion}


def selfchecks(request):
    folder = Path(request['submission'])
    root, members = bundle_members(folder / 'scene.mrb')
    volume = unique('vtkMRMLScalarVolumeNode', 'CT')
    after = unique('vtkMRMLSegmentationNode', 'FinalSegmentation')
    before = unique('vtkMRMLSegmentationNode', 'InitialSegmentation')
    label = slicer.util.loadLabelVolume(str(folder / 'final_labels.nii.gz'))
    expected = slicer.util.arrayFromVolume(label).copy()
    slicer.mrmlScene.RemoveNode(label)
    affine = matrix(volume)
    results = {}

    def check(name, actual, expected_result=True):
        results[name] = {'expected': expected_result, 'actual': bool(actual)}
        if bool(actual) != expected_result:
            raise RuntimeError('Native regression failed: ' + name)

    pixels = slicer.util.arrayFromVolume(volume)
    original_pixels = pixels.copy()
    pixels[0, 0, 0] = 0 if pixels[0, 0, 0] != 0 else 1
    check('modified source HU rejected', ct_matches(volume, affine, original_pixels), False)
    pixels[0, 0, 0] = original_pixels[0, 0, 0]
    original_origin = volume.GetOrigin()
    volume.SetOrigin(original_origin[0] + 0.1, original_origin[1], original_origin[2])
    check('modified source affine rejected', ct_matches(volume, affine, original_pixels), False)
    volume.SetOrigin(original_origin)
    check('frozen cropped segmentation', mask_matches(after, volume, expected))
    for code, name in LABELS.items():
        slicer.util.updateSegmentBinaryLabelmapFromArray((expected == code).astype(np.uint8), after, name, volume)
    check('full grid reconstructed segmentation', mask_matches(after, volume, expected))
    first = after.GetSegmentation().GetSegment(LABELS[1])
    binary = first.GetRepresentation(slicer.vtkSegmentationConverter.GetSegmentationBinaryLabelmapRepresentationName())
    original_origin = binary.GetOrigin()
    binary.SetOrigin(original_origin[0] + 0.1, original_origin[1], original_origin[2])
    check('subvoxel segmentation offset rejected', mask_matches(after, volume, expected), False)
    binary.SetOrigin(original_origin)
    first.SetName('incorrect')
    check('wrong segment name', mask_matches(after, volume, expected), False)
    first.SetName(LABELS[1])
    altered = (expected == 1).astype(np.uint8)
    changed = tuple(np.argwhere(expected == 2)[0])
    altered[changed] = 1
    slicer.util.updateSegmentBinaryLabelmapFromArray(altered, after, LABELS[1], volume)
    check('overlapping voxel', mask_matches(after, volume, expected), False)
    slicer.util.updateSegmentBinaryLabelmapFromArray((expected == 1).astype(np.uint8), after, LABELS[1], volume)
    transform = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLinearTransformNode')
    after.SetAndObserveTransformNodeID(transform.GetID())
    check('explicit identity parent', mask_matches(after, volume, expected))
    displacement = vtk.vtkMatrix4x4()
    displacement.SetElement(0, 3, 1.0)
    transform.SetMatrixTransformToParent(displacement)
    check('nonidentity parent', mask_matches(after, volume, expected), False)
    after.SetAndObserveTransformNodeID(None)
    slicer.mrmlScene.RemoveNode(transform)
    slicer.util.updateSegmentBinaryLabelmapFromArray((expected == 1).astype(np.uint8), before, LABELS[1], volume)
    check('initial no longer empty', mask_matches(before, volume, np.zeros_like(expected)), False)
    slicer.util.updateSegmentBinaryLabelmapFromArray(np.zeros_like(expected), before, LABELS[1], volume)
    table = unique('vtkMRMLTableNode', 'Measurements')
    check('declared table data embedded', embedded(table, root, members))
    original_text = table.GetCellText(0, 3)
    table.SetCellText(0, 3, format(float(original_text), '.12e'))
    check('table alternative numeric notation', table_matches(table, folder / 'measurements.csv'))
    table.SetCellText(0, 3, str(float(original_text) + 1))
    check('table wrong volume', table_matches(table, folder / 'measurements.csv'), False)
    table.SetCellText(0, 3, original_text)
    check('source interface models', models_equal(expected, affine, root, members))
    model = unique('vtkMRMLModelNode', INTERFACES['horizontal']['node'])
    original_poly = model.GetPolyData()
    triangulated = vtk.vtkTriangleFilter()
    triangulated.SetInputData(original_poly)
    triangulated.Update()
    model.SetAndObservePolyData(triangulated.GetOutput())
    check('triangulated interface rejected', models_equal(expected, affine, root, members), False)
    model.SetAndObservePolyData(original_poly)
    alternate = vtk.vtkPolyData()
    alternate.DeepCopy(original_poly)
    original_indices = vtk_to_numpy(alternate.GetPolys().GetConnectivityArray()).reshape(-1, 4)
    original_points = vtk_to_numpy(alternate.GetPoints().GetData())
    unique_points, inverse = np.unique(original_points, axis=0, return_inverse=True)
    new_indices = inverse[original_indices][::-1, ::-1].copy()
    points = vtk.vtkPoints()
    points.SetData(numpy_to_vtk(unique_points, deep=True))
    cells = vtk.vtkCellArray()
    cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 4 * len(new_indices) + 1, 4, dtype=np.int64), deep=True),
                  numpy_to_vtkIdTypeArray(new_indices.ravel(), deep=True))
    alternate.SetPoints(points)
    alternate.SetPolys(cells)
    model.SetAndObservePolyData(alternate)
    check('model winding order shared vertex freedom', models_equal(expected, affine, root, members))
    wrong_points = unique_points.copy()
    wrong_points[0, 0] += 0.2
    points.SetData(numpy_to_vtk(wrong_points, deep=True))
    check('model displaced corner', models_equal(expected, affine, root, members), False)
    model.SetAndObservePolyData(original_poly)
    originals = {}
    for spec in INTERFACES.values():
        current = unique('vtkMRMLModelNode', spec['node'])
        originals[spec['node']] = current.GetPolyData()
        current.SetAndObservePolyData(vtk.vtkPolyData())
    check('named zero-cell models for empty interfaces', models_equal(np.zeros_like(expected), affine, root, members))
    for name, poly in originals.items():
        unique('vtkMRMLModelNode', name).SetAndObservePolyData(poly)
    segmentation = after.GetSegmentation()
    first = segmentation.GetSegment(LABELS[1])
    segmentation.RemoveSegment(LABELS[1])
    segmentation.AddSegment(first, LABELS[1])
    check('segment order separate auxiliary check', ordered_segments(after), False)
    check('reordered masks retain original scene criterion', mask_matches(after, volume, expected))
    bundle_fixture = Path(request['receipt']).parent / 'bundle-fixture.mrb'
    for name, attributes, accepted in (
            ('declared relative dependency', 'fileName="Data/table.tsv"', True),
            ('external path rejected', 'fileName="/outside/table.tsv"', False),
            ('external URI rejected', 'fileName="Data/table.tsv" uri="https://outside/table.tsv"', False),
            ('missing declared sidecar rejected', 'fileName="Data/table.tsv" fileListMember0="Data/missing.tsv"', False)):
        with zipfile.ZipFile(bundle_fixture, 'w') as bundle:
            bundle.writestr('test/scene.mrml', '<MRML><TableStorage ' + attributes + '/></MRML>')
            bundle.writestr('test/Data/table.tsv', 'value\n1\n')
        try:
            bundle_members(bundle_fixture)
            actual = True
        except CandidateInvalid:
            actual = False
        check(name, actual, accepted)
    return results


def main():
    request_path = Path(os.environ['MEDSEG_REQUEST'])
    request = json.loads(request_path.read_text())
    temporary = request_path.parent / 'slicer-cache'
    temporary.mkdir(exist_ok=True)
    slicer.app.temporaryPath = str(temporary)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    try:
        result = inspect(request)
        if request.get('selfcheck'):
            result['native_selfchecks'] = selfchecks(request)
    except CandidateInvalid as error:
        result = {'checks': {'native_incompatible': str(error)}, 'slicer_version': slicer.app.applicationVersion}
    except Exception:
        result = {'fatal': traceback.format_exc()}
    Path(request['receipt']).write_text(json.dumps(result, indent=2))
    slicer.app.exit(1 if 'fatal' in result else 0)


main()
