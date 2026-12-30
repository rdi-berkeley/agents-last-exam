import json
import os
from pathlib import Path
import traceback

import numpy as np
import slicer
import vtk

from native_io import load


NAMES = ['gluteus_medius_left', 'gluteus_medius_right',
         'gluteus_minimus_left', 'gluteus_minimus_right']


def matrix(node):
    result = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(result)
    return np.array([[result.GetElement(row, col) for col in range(4)] for row in range(4)])


def masks_match(node, volume, expected):
    if node is None or node.GetParentTransformNode() is not None:
        return False
    segments = node.GetSegmentation()
    if segments.GetNumberOfSegments() != 4:
        return False
    for label, name in enumerate(NAMES, 1):
        segment = segments.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
        binary = segment.GetRepresentation('Binary labelmap')
        if binary is None:
            return False
        if binary.GetNumberOfPoints() == 0:
            if np.any(expected == label):
                return False
        elif not np.array_equal(
                slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume) != 0,
                expected == label):
            return False
    return True


def unique(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    return nodes[0] if len(nodes) == 1 else None


def scene_checks(volume, initial, final, affine, expected_ct, expected_mask):
    ct_equal = bool(volume.GetImageData() is not None
                    and np.allclose(matrix(volume), affine, atol=1e-4, rtol=0)
                    and np.array_equal(slicer.util.arrayFromVolume(volume), expected_ct))
    return {
        'ct_equal': ct_equal,
        'initial_empty': ct_equal and masks_match(initial, volume, np.zeros_like(expected_mask)),
        'scene_mask_equal': ct_equal and masks_match(final, volume, expected_mask),
        'untransformed': all(node.GetParentTransformNode() is None for node in [volume, initial, final]),
    }


def self_checks(volume, initial, final, affine, expected_ct, expected_mask, temporary):
    results = []

    def expect(name, actual):
        if not actual:
            raise RuntimeError('Native self-check failed: ' + name)
        results.append({'case': name, 'passed': True})

    alternate = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'Alternative')
    alternate.CreateDefaultDisplayNodes()
    alternate.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for label in reversed(range(1, 5)):
        name = NAMES[label - 1]
        alternate.GetSegmentation().AddEmptySegment(name, name, (0.5, 0.5, 0.5))
        slicer.util.updateSegmentBinaryLabelmapFromArray(
            (expected_mask == label).astype(np.uint8), alternate, name, volume)
    expect('reordered segments and changed colors accepted', masks_match(alternate, volume, expected_mask))
    saved = temporary / 'alternative.seg.nrrd'
    if not slicer.util.saveNode(alternate, str(saved)):
        raise RuntimeError('Could not save self-check SEG')
    reopened = slicer.util.loadSegmentation(str(saved))
    expect('independently saved editable SEG reopens', masks_match(reopened, volume, expected_mask))
    uncompressed = temporary / 'alternative-raw.seg.nrrd'
    if not slicer.util.saveNode(alternate, str(uncompressed), {'useCompression': False}):
        raise RuntimeError('Could not save uncompressed self-check SEG')
    reopened_raw = load(slicer.util.loadSegmentation, uncompressed)
    expect('uncompressed editable SEG reopens', masks_match(reopened_raw, volume, expected_mask))
    alternate.GetSegmentation().RemoveSegment(NAMES[0])
    alternate.GetSegmentation().AddEmptySegment('wrong_id', NAMES[0])
    expect('incorrect segment ID rejected', not masks_match(alternate, volume, expected_mask))
    segment = final.GetSegmentation().GetSegment(NAMES[0])
    segment.SetName('wrong_name')
    expect('incorrect segment name rejected', not masks_match(final, volume, expected_mask))
    segment.SetName(NAMES[0])
    modified = (expected_mask == 1).astype(np.uint8)
    modified[0, 0, 0] ^= 1
    slicer.util.updateSegmentBinaryLabelmapFromArray(modified, final, NAMES[0], volume)
    expect('one changed final voxel rejected', not masks_match(final, volume, expected_mask))
    slicer.util.updateSegmentBinaryLabelmapFromArray((expected_mask == 1).astype(np.uint8), final, NAMES[0], volume)
    slicer.util.updateSegmentBinaryLabelmapFromArray(modified, initial, NAMES[0], volume)
    expect('nonempty initial rejected', not masks_match(initial, volume, np.zeros_like(expected_mask)))
    slicer.util.updateSegmentBinaryLabelmapFromArray(np.zeros_like(modified), initial, NAMES[0], volume)
    transform = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLinearTransformNode')
    for node in [volume, initial, final]:
        node.SetAndObserveTransformNodeID(transform.GetID())
        expect('parent transform rejected: ' + node.GetName(),
               not scene_checks(volume, initial, final, affine, expected_ct, expected_mask)['untransformed'])
        node.SetAndObserveTransformNodeID(None)
    changed_ct = expected_ct.copy()
    changed_ct.flat[0] += 1
    slicer.util.updateVolumeFromArray(volume, changed_ct)
    expect('modified CT sample rejected',
           not scene_checks(volume, initial, final, affine, expected_ct, expected_mask)['ct_equal'])
    slicer.util.updateVolumeFromArray(volume, expected_ct)
    expect('restored scene accepted', all(scene_checks(volume, initial, final, affine, expected_ct, expected_mask).values()))
    invalid = temporary / 'invalid.seg.nrrd'
    invalid.write_bytes(b'not a segmentation')
    for name, filename in [('unknown native corruption', invalid),
                           ('candidate disappeared during native read', temporary / 'missing.seg.nrrd')]:
        try:
            load(slicer.util.loadSegmentation, filename)
        except RuntimeError as error:
            expect(name + ' propagates original native error', 'Failed to load' in str(error))
            results[-1]['original_error'] = str(error)
        else:
            raise RuntimeError('Native self-check did not raise: ' + name)
    bundle = temporary / 'write-failure.mrb'
    if not slicer.util.saveScene(str(bundle)):
        raise RuntimeError('Could not save native temp-write fixture')
    blocked = temporary / 'not-a-directory'
    blocked.write_text('owned native failure fixture')
    cache = slicer.mrmlScene.GetDataIOManager().GetCacheManager()
    previous = cache.GetRemoteCacheDirectory()
    cache.SetRemoteCacheDirectory(str(blocked))
    try:
        try:
            load(slicer.util.loadScene, bundle)
        except RuntimeError as error:
            expect('native temporary extraction failure propagates',
                   'Failed to load' in str(error) and 'Could not create temporary directory' in str(error))
            results[-1]['original_error'] = str(error)
        else:
            raise RuntimeError('Native temporary-write fixture unexpectedly loaded')
    finally:
        cache.SetRemoteCacheDirectory(previous)
    return results


def main():
    configuration = json.loads(Path(os.environ['NATIVE_CONFIG']).read_text())
    temporary = Path(configuration['temporary'])
    temporary.mkdir()
    slicer.app.temporaryPath = str(temporary)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    original = slicer.util.loadVolume(configuration['ct'])
    expected_ct = slicer.util.arrayFromVolume(original).copy()
    affine = matrix(original)
    labels = slicer.util.loadLabelVolume(configuration['labels'])
    expected_mask = slicer.util.arrayFromVolume(labels).copy()
    if not np.allclose(matrix(labels), affine, atol=1e-4, rtol=0):
        raise RuntimeError('Native NIfTI grid disagrees with validated grid')
    checks = {'standalone': False, 'ct_equal': False, 'initial_empty': False,
              'scene_mask_equal': False, 'untransformed': False}
    tests = []
    if configuration['segmentation_valid']:
        standalone = load(slicer.util.loadSegmentation, configuration['segmentation'])
        checks['standalone'] = masks_match(standalone, original, expected_mask)
    if configuration.get('self_checks'):
        cropped = load(slicer.util.loadSegmentation, configuration['cropped_segmentation'])
        if not masks_match(cropped, original, expected_mask):
            raise RuntimeError('Cropped segmentation did not preserve physical masks')
        tests.append({'case': 'cropped SEG preserves physical masks', 'passed': True})
    slicer.mrmlScene.Clear(0)
    if configuration['bundle_valid']:
        scene_loaded = load(slicer.util.loadScene, configuration['scene'])
        if scene_loaded:
            volume = unique('vtkMRMLScalarVolumeNode', 'CT')
            initial = unique('vtkMRMLSegmentationNode', 'InitialSegmentation')
            final = unique('vtkMRMLSegmentationNode', 'FinalSegmentation')
            if all(node is not None for node in [volume, initial, final]):
                checks.update(scene_checks(volume, initial, final, affine, expected_ct, expected_mask))
                if configuration.get('self_checks'):
                    tests.extend(self_checks(volume, initial, final, affine, expected_ct, expected_mask, temporary))
    return {'checks': checks, 'version': slicer.app.applicationVersion, 'self_checks': tests}


receipt = Path(os.environ['NATIVE_RECEIPT'])
try:
    receipt.write_text(json.dumps(main(), indent=2))
    slicer.app.exit(0)
except BaseException:
    receipt.write_text(json.dumps({'tool_error': traceback.format_exc()}))
    slicer.app.exit(1)
