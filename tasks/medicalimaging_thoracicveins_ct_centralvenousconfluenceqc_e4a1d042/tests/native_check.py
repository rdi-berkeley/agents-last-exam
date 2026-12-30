from contextlib import contextmanager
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
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from native_formats import NativeCandidateError, bundle_payload_member, nrrd_bytes_valid

NAMES = ['brachiocephalic_vein_left', 'brachiocephalic_vein_right', 'superior_vena_cava']


def matrix(node):
    result = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(result)
    return np.array([[result.GetElement(row, column) for column in range(4)] for row in range(4)])


def unique(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    if len(nodes) != 1:
        raise NativeCandidateError(f'Expected one {class_name} named {name}')
    return nodes[0]


def same_grid(affine, geometry):
    basis = np.linalg.solve(affine[:3, :3], geometry[:3, :3])
    axes = np.rint(basis)
    valid_axes = (np.isin(axes, [-1, 0, 1]).all()
                  and (np.abs(axes).sum(axis=0) == 1).all()
                  and (np.abs(axes).sum(axis=1) == 1).all())
    offset = np.linalg.solve(affine[:3, :3], geometry[:3, 3] - affine[:3, 3])
    return bool(valid_axes
                and np.allclose(geometry[:3, :3], affine[:3, :3] @ axes, atol=1e-4, rtol=0)
                and np.allclose(geometry[:3, 3], affine[:3, 3] + affine[:3, :3] @ np.rint(offset),
                                atol=1e-4, rtol=0))


@contextmanager
def normalized_segmentation(node, volume):
    temporary = slicer.vtkMRMLScene()
    try:
        reference = slicer.vtkMRMLScalarVolumeNode()
        temporary.AddNode(reference)
        reference.SetAndObserveImageData(volume.GetImageData())
        geometry = vtk.vtkMatrix4x4()
        volume.GetIJKToRASMatrix(geometry)
        reference.SetIJKToRASMatrix(geometry)
        normalized = slicer.vtkMRMLSegmentationNode()
        temporary.AddNode(normalized)
        segmentation = normalized.GetSegmentation()
        segmentation.DeepCopy(node.GetSegmentation())
        normalized.SetReferenceImageGeometryParameterFromVolumeNode(reference)
        rule = slicer.vtkClosedSurfaceToBinaryLabelmapConversionRule
        segmentation.SetConversionParameter(rule.GetOversamplingFactorParameterName(), '1')
        segmentation.SetConversionParameter(rule.GetCropToReferenceImageGeometryParameterName(), '0')
        if not normalized.CreateBinaryLabelmapRepresentation():
            raise RuntimeError('Native segmentation conversion to the CT grid failed')
        yield normalized, reference
    finally:
        temporary.Clear(0)


def masks_equal(node, volume, labels, empty=False):
    if node.GetParentTransformNode() is not None:
        return False
    segmentation = node.GetSegmentation()
    if segmentation.GetNumberOfSegments() != 3:
        return False
    for name in NAMES:
        segment = segmentation.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
    with normalized_segmentation(node, volume) as (normalized, reference):
        return binary_masks_equal(normalized, reference, labels, empty)


def binary_masks_equal(node, volume, labels, empty):
    segmentation = node.GetSegmentation()
    affine = matrix(volume)
    exported = slicer.vtkMRMLLabelMapVolumeNode()
    node.GetScene().AddNode(exported)
    for index, name in enumerate(NAMES, 1):
        segment = segmentation.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
        binary = segment.GetRepresentation('Binary labelmap')
        if binary is None:
            raise RuntimeError('Native conversion completed without a binary labelmap')
        expected = np.zeros(labels.shape, dtype=bool) if empty else labels == index
        if binary.GetNumberOfPoints() == 0:
            if expected.any():
                return False
            continue
        scalars = binary.GetPointData().GetScalars()
        count = int(np.count_nonzero(vtk_to_numpy(scalars) == segment.GetLabelValue())) if scalars is not None else 0
        if count != int(expected.sum()):
            return False
        if count:
            oriented = vtk.vtkMatrix4x4()
            binary.GetImageToWorldMatrix(oriented)
            geometry = np.array([[oriented.GetElement(row, column) for column in range(4)] for row in range(4)])
            if not same_grid(affine, geometry):
                return False
        identifiers = vtk.vtkStringArray()
        identifiers.InsertNextValue(name)
        if not slicer.modules.segmentations.logic().ExportSegmentsToLabelmapNode(node, identifiers, exported, volume):
            raise RuntimeError('Native normalized segment export failed')
        actual = slicer.util.arrayFromVolume(exported)
        if not np.array_equal(actual != 0, expected):
            return False
    return True


def embedded_scene(path, require_points):
    try:
        return inspect_bundle(path, require_points)
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, EOFError) as error:
        raise NativeCandidateError(f'Invalid native bundle: {error}') from error


def inspect_multiblock(bundle, member_name, members):
    pending = [(member_name, ())]
    visited = set()
    while pending:
        name, ancestors = pending.pop()
        if name in ancestors:
            raise NativeCandidateError('Cyclic native surface data reference')
        if name in visited:
            continue
        visited.add(name)
        document = ET.fromstring(bundle.read(name))
        for element in document.iter():
            filename = element.get('file') if element.tag == 'DataSet' else element.get('Source') if element.tag == 'Piece' else None
            if filename is not None:
                child = bundle_payload_member(filename, name, members)
                if child.lower().endswith(('.vtm', '.pvtp')):
                    pending.append((child, ancestors + (name,)))


def inspect_bundle(path, require_points):
    with zipfile.ZipFile(path) as bundle:
        names = bundle.namelist()
        members = {member.filename: member for member in bundle.infolist()}
        if len(set(names)) != len(names):
            return False
        for member in bundle.infolist():
            name = PurePosixPath(member.filename)
            if (name.is_absolute() or '..' in name.parts or ':' in member.filename
                    or '\\' in member.filename or (member.external_attr >> 16) & 0o170000 == 0o120000):
                return False
        scenes = [name for name in names if name.endswith('.mrml')]
        if len(scenes) != 1:
            return False
        root = PurePosixPath(scenes[0]).parent
        document = ET.fromstring(bundle.read(scenes[0]))
        by_id = {element.get('id'): element for element in document if element.get('id')}
        required = {'CT': 'Volume', 'InitialSegmentation': 'Segmentation', 'FinalSegmentation': 'Segmentation'}
        if require_points:
            required['VenousJunctions'] = 'MarkupsFiducial'
        for name, tag in required.items():
            nodes = [element for element in document if element.tag == tag and element.get('name') == name]
            if len(nodes) != 1:
                return False
            references = dict(part.split(':', 1) for part in nodes[0].get('references', '').split(';') if ':' in part)
            storage = by_id.get(references.get('storage', nodes[0].get('storageNodeRef')))
            if storage is None or not storage.get('fileName'):
                return False
            files = [value for key, value in storage.attrib.items() if key == 'fileName' or key.startswith('fileListMember')]
            for filename in files:
                relative = PurePosixPath(filename.replace('\\', '/'))
                if (relative.is_absolute() or '..' in relative.parts or ':' in filename
                        or (root / relative).as_posix() not in names):
                    return False
                member_name = (root / relative).as_posix()
                with bundle.open(member_name) as stream:
                    is_nrrd = stream.read(8).startswith(b'NRRD000')
                if is_nrrd or filename.lower().endswith(('.nrrd', '.nhdr')):
                    nrrd_bytes_valid(bundle.read(member_name), bundle_members=members, member_name=member_name)
                elif filename.lower().endswith(('.vtm', '.pvtp')):
                    inspect_multiblock(bundle, member_name, members)
        return True


def points_equal(node, expected):
    if node.GetParentTransformNode() is not None or node.GetNumberOfControlPoints() != len(expected):
        return False
    for index, point in enumerate(expected):
        position = [0.0, 0.0, 0.0]
        node.GetNthControlPointPositionWorld(index, position)
        if (node.GetNthControlPointLabel(index) != point['name']
                or node.GetNthControlPointPositionStatus(index) != slicer.vtkMRMLMarkupsNode.PositionDefined
                or not np.allclose(position, point['ras'], atol=0.1, rtol=0)):
            return False
    return True


def check(job):
    folder = Path(job['folder'])
    original = slicer.util.loadVolume(job['ct'])
    expected_ct = slicer.util.arrayFromVolume(original).copy()
    affine = matrix(original)
    label = slicer.util.loadLabelVolume(str(folder / 'final_labels.nii.gz'))
    expected_mask = slicer.util.arrayFromVolume(label).copy()
    if not np.allclose(affine, matrix(label), atol=1e-4, rtol=0):
        raise ValueError('Native NIfTI grid disagrees with original CT')
    checks = {'standalone_mask_equal': False, 'ct_equal': False, 'initial_empty': False,
              'scene_mask_equal': False, 'junction_markups': False, 'self_contained': False}
    diagnostics = {}
    try:
        nrrd_bytes_valid((folder / 'final.seg.nrrd').read_bytes())
        standalone = slicer.util.loadSegmentation(str(folder / 'final.seg.nrrd'))
        checks['standalone_mask_equal'] = masks_equal(standalone, original, expected_mask)
    except NativeCandidateError:
        diagnostics['standalone'] = traceback.format_exc()
    slicer.mrmlScene.Clear(0)
    try:
        checks['self_contained'] = embedded_scene(folder / 'scene.mrb', bool(job['points']))
        if not checks['self_contained']:
            raise NativeCandidateError('Scene is not a self-contained native bundle')
        if not slicer.util.loadScene(str(folder / 'scene.mrb')):
            raise RuntimeError('Native scene loader failed without a confirmed candidate-format defect')
        volume = unique('vtkMRMLScalarVolumeNode', 'CT')
        before = unique('vtkMRMLSegmentationNode', 'InitialSegmentation')
        after = unique('vtkMRMLSegmentationNode', 'FinalSegmentation')
        markups = unique('vtkMRMLMarkupsFiducialNode', 'VenousJunctions')
        checks['ct_equal'] = bool(volume.GetParentTransformNode() is None
                                  and np.allclose(matrix(volume), affine, atol=1e-4, rtol=0)
                                  and np.array_equal(slicer.util.arrayFromVolume(volume), expected_ct))
        checks['initial_empty'] = masks_equal(before, volume, expected_mask, empty=True)
        checks['scene_mask_equal'] = masks_equal(after, volume, expected_mask)
        checks['junction_markups'] = points_equal(markups, job['points'])
    except NativeCandidateError:
        diagnostics['scene'] = traceback.format_exc()
    return {'schema_version': 1, 'status': 'completed', 'checks': checks,
            'diagnostics': diagnostics, 'slicer_version': slicer.app.applicationVersion}


def main():
    try:
        job = json.loads(Path(os.environ['MEDSEG_NATIVE_JOB']).read_text())
        temporary = Path(job['receipt']).parent / 'slicer-temp'
        temporary.mkdir(parents=True, exist_ok=True)
        slicer.app.temporaryPath = str(temporary)
        slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
        result = check(job)
        Path(job['receipt']).write_text(json.dumps(result, indent=2) + '\n')
    except Exception:
        traceback.print_exc()
        slicer.app.exit(1)
        return
    slicer.app.exit(0)


if __name__ == '__main__':
    main()
