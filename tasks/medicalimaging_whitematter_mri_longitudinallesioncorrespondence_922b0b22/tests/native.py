import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).parent))
from contract import (CORRESPONDENCE_COLUMNS, LABELS, MEASUREMENT_COLUMNS, VERSION,
                      VOLUME_FILES, VOLUME_NAMES, volume_matches)
from native_format import check_bundle
from lattice import mask_equal_on_lattice


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def matrix(node):
    value = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(value)
    return np.array([[value.GetElement(row, column) for column in range(4)] for row in range(4)])


def load_original_volume(path, label=False):
    node = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLabelMapVolumeNode' if label else 'vtkMRMLScalarVolumeNode')
    storage = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLVolumeArchetypeStorageNode')
    storage.SetForceRightHandedIJKCoordinateSystem(False)
    storage.SetFileName(str(path))
    node.SetAndObserveStorageNodeID(storage.GetID())
    if not storage.ReadData(node) or node.GetImageData() is None:
        raise RuntimeError(f'Cannot load previously validated original-grid volume: {path}')
    return node


def matches_masks(node, target_spatial, expected):
    if node is None or node.GetParentTransformNode() is not None:
        return False
    segments = node.GetSegmentation()
    identifiers = [segments.GetNthSegmentID(index) for index in range(segments.GetNumberOfSegments())]
    if len(identifiers) != 3 or set(identifiers) != set(LABELS.values()):
        return False
    for code, name in LABELS.items():
        segment = segments.GetSegment(name)
        if segment.GetName() != name:
            return False
        representation = segment.GetRepresentation(slicer.vtkSegmentationConverter.GetSegmentationBinaryLabelmapRepresentationName())
        if representation is None:
            return False
        if representation.GetNumberOfPoints() == 0:
            if (expected == code).any():
                return False
            continue
        binary = slicer.vtkOrientedImageData()
        if not node.GetBinaryLabelmapRepresentation(name, binary):
            raise RuntimeError(f'Cannot extract an existing binary segment representation: {name}')
        if binary.GetNumberOfPoints() == 0:
            if (expected == code).any():
                return False
        else:
            transform = vtk.vtkMatrix4x4()
            binary.GetImageToWorldMatrix(transform)
            spatial = np.array([[transform.GetElement(row, column) for column in range(4)] for row in range(4)])
            samples = vtk_to_numpy(binary.GetPointData().GetScalars()).reshape(binary.GetDimensions()[::-1])
            if not mask_equal_on_lattice(samples, binary.GetExtent(), spatial, target_spatial, expected == code):
                return False
    return True


def unique(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    return nodes[0] if len(nodes) == 1 else None


def table_matches(node, path, columns):
    if node is None or node.GetStorageNode() is None:
        return False
    table = node.GetTable()
    if table.GetNumberOfColumns() != len(columns):
        return False
    if tuple(table.GetColumnName(index) for index in range(len(columns))) != columns:
        return False
    try:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            if tuple(next(reader, [])) != columns:
                return False
            for row_index in range(table.GetNumberOfRows()):
                values = next(reader, [])
                if len(values) != len(columns):
                    return False
                for column_index, (name, value) in enumerate(zip(columns, values)):
                    given = node.GetCellText(row_index, column_index)
                    if name == 'volume_ml':
                        if not volume_matches(given, value):
                            return False
                        continue
                    if given == value:
                        continue
                    if not value or name in ('visit', 'group_type') or name.endswith('_id'):
                        return False
                    target, number = float(value), float(given)
                    tolerance = 0.0 if name.endswith('_count') else 1e-6
                    if name.startswith('mean_'):
                        tolerance = max(0.001, abs(target) * 1e-6)
                    elif name.startswith('centroid_'):
                        tolerance = 0.03
                    if not math.isfinite(target) or not math.isfinite(number) or abs(number - target) > tolerance:
                        return False
            return next(reader, None) is None
    except (UnicodeError, ValueError, TypeError, csv.Error):
        return False


def inspect_scene(folder, arrays, matrices, expected):
    checks = {key: False for key in ('all_sources_equal', 'initial_empty', 'scene_mask_equal',
                                     'measurement_table_equal', 'correspondence_table_equal', 'self_contained')}
    checks['scene_loaded'] = None
    checks['sources'] = {name: dict(available=None, no_parent_transform=None,
                                    matrix_equal=None, samples_equal=None) for name in VOLUME_NAMES}
    if not check_bundle(folder / 'scene.mrb'):
        return checks
    checks['scene_loaded'] = False
    try:
        loaded = slicer.util.loadScene(str(folder / 'scene.mrb'))
    except RuntimeError as error:
        print(f'Candidate scene could not be loaded: {error}', flush=True)
        return checks
    if not loaded:
        return checks
    checks['scene_loaded'] = True
    volumes = [unique('vtkMRMLScalarVolumeNode', name) for name in VOLUME_NAMES]
    for name, volume, spatial, samples in zip(VOLUME_NAMES, volumes, matrices, arrays):
        facts = checks['sources'][name]
        image = volume.GetImageData() if volume is not None else None
        facts['available'] = image is not None and image.GetPointData().GetScalars() is not None
        if not facts['available']:
            continue
        facts['no_parent_transform'] = volume.GetParentTransformNode() is None
        facts['matrix_equal'] = bool(np.allclose(matrix(volume), spatial, atol=0.0001, rtol=0))
        facts['samples_equal'] = bool(np.array_equal(slicer.util.arrayFromVolume(volume), samples))
    checks['all_sources_equal'] = all(value is True for facts in checks['sources'].values()
                                      for value in facts.values())
    initial = unique('vtkMRMLSegmentationNode', 'InitialSegmentation')
    final = unique('vtkMRMLSegmentationNode', 'FinalSegmentation')
    measurements = unique('vtkMRMLTableNode', 'Measurements')
    correspondence = unique('vtkMRMLTableNode', 'Correspondence')
    checks['initial_empty'] = matches_masks(initial, matrices[0], np.zeros_like(expected))
    checks['scene_mask_equal'] = matches_masks(final, matrices[0], expected)
    checks['measurement_table_equal'] = table_matches(measurements, folder / 'measurements.csv', MEASUREMENT_COLUMNS)
    checks['correspondence_table_equal'] = table_matches(correspondence, folder / 'lesion_correspondence.csv', CORRESPONDENCE_COLUMNS)
    checks['self_contained'] = all(node is not None and node.GetStorageNode() is not None
                                   for node in (*volumes, initial, final, measurements, correspondence))
    return checks


def inspect(inputs, folder):
    arrays, matrices = [], []
    for filename in VOLUME_FILES:
        volume = load_original_volume(inputs / filename)
        if volume is None or volume.GetImageData() is None:
            raise RuntimeError(f'Cannot load evaluator-owned input {filename}')
        arrays.append(slicer.util.arrayFromVolume(volume).copy())
        matrices.append(matrix(volume))
        slicer.mrmlScene.RemoveNode(volume)
    labels = load_original_volume(folder / 'final_labels.nii.gz', label=True)
    if labels is None or labels.GetImageData() is None:
        raise RuntimeError('Slicer could not load a labelmap already validated by nibabel')
    if not np.allclose(matrix(labels), matrices[0], atol=0.0001, rtol=0):
        raise RuntimeError('Slicer and nibabel disagree about the validated candidate grid')
    expected = slicer.util.arrayFromVolume(labels).copy()
    segment_ok = False
    try:
        segment = slicer.util.loadSegmentation(str(folder / 'final.seg.nrrd'))
    except RuntimeError as error:
        print(f'Candidate segmentation could not be loaded: {error}', flush=True)
    else:
        segment_ok = matches_masks(segment, matrices[0], expected)
    slicer.mrmlScene.Clear(0)
    checks = inspect_scene(folder, arrays, matrices, expected)
    checks['standalone_mask_equal'] = bool(segment_ok)
    return checks


def main():
    inputs = Path(os.environ['MEDSEG_INPUTS'])
    folder = Path(os.environ['MEDSEG_SUBMISSION'])
    receipt = Path(os.environ['MEDSEG_NATIVE_OUT'])
    scratch = receipt.parent / 'slicer_tmp'
    scratch.mkdir(exist_ok=True)
    slicer.app.temporaryPath = str(scratch)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(scratch))
    try:
        if slicer.app.applicationVersion != VERSION:
            raise RuntimeError(f'Unexpected installed Slicer: {slicer.app.applicationVersion}')
        result = {'status': 'complete', 'checks': inspect(inputs, folder),
                  'slicer_version': slicer.app.applicationVersion,
                  'input_sha256': {filename: sha(inputs / filename) for filename in VOLUME_FILES},
                  'sha256': {filename: sha(folder / filename) for filename in
                             ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv', 'lesion_correspondence.csv')}}
    except Exception:
        result = {'status': 'error', 'traceback': traceback.format_exc()}
    receipt.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    slicer.app.exit(0 if result['status'] == 'complete' else 2)


main()
