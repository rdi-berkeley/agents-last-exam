import json
import os
import sys
import traceback
from pathlib import Path

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle import inspect_bundle, inspect_segmentation_header
from contract import LABELS


def matrix(node):
    result = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(result)
    return np.array([[result.GetElement(row, column) for column in range(4)] for row in range(4)])


def same_masks(node, volume, expected, empty=False):
    if node.GetParentTransformNode() is not None:
        return False
    segmentation = node.GetSegmentation()
    if segmentation.GetNumberOfSegments() != 5:
        return False
    original_affine = matrix(volume)
    inverse_affine = np.linalg.inv(original_affine)
    for index, name in LABELS.items():
        segment = segmentation.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
        binary = segment.GetRepresentation("Binary labelmap")
        if binary is None:
            return False
        count = 0 if empty else int(np.count_nonzero(expected == index))
        if binary.GetNumberOfPoints() == 0:
            if count:
                return False
            continue
        scalars = binary.GetPointData().GetScalars()
        if scalars is None:
            return False
        dimensions = binary.GetDimensions()
        if scalars.GetNumberOfComponents() != 1 or scalars.GetNumberOfTuples() != int(np.prod(dimensions)):
            return False
        values = vtk_to_numpy(scalars).reshape(dimensions[::-1])
        positions = np.argwhere(values == segment.GetLabelValue())[:, ::-1]
        if len(positions) != count:
            return False
        if not count:
            continue
        transform = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(transform)
        image_affine = np.array([[transform.GetElement(row, column) for column in range(4)] for row in range(4)])
        grid_transform = inverse_affine @ image_affine
        rounded_basis = np.rint(grid_transform[:3, :3])
        if (not np.allclose(original_affine[:3, :3] @ rounded_basis, image_affine[:3, :3], atol=1e-4, rtol=0)
                or not np.array_equal(rounded_basis.T @ rounded_basis, np.eye(3))):
            return False
        rounded_origin = np.rint(grid_transform[:3, 3])
        if not np.allclose(original_affine[:3, :3] @ rounded_origin + original_affine[:3, 3],
                           image_affine[:3, 3], atol=1e-4, rtol=0):
            return False
        positions = positions + np.array(binary.GetExtent()[::2])
        positions = (positions @ rounded_basis.T + rounded_origin).astype(np.int64)
        if np.any(positions < 0) or np.any(positions >= np.array(expected.shape[::-1])):
            return False
        if not np.all(expected[positions[:, 2], positions[:, 1], positions[:, 0]] == index):
            return False
    return True


def load_candidate(loader, path, scene=False):
    loaded = loader(str(path))
    if not scene and loaded is None:
        raise RuntimeError("Native reader returned no node without diagnosing the input: " + str(path))
    return True if scene else loaded


def unique_node(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    return nodes[0] if len(nodes) == 1 else None


def same_volume(volume, affine, values):
    image = volume.GetImageData()
    if image is None or image.GetPointData().GetScalars() is None:
        return False
    if (image.GetNumberOfScalarComponents() != 1
            or tuple(reversed(image.GetDimensions())) != values.shape
            or image.GetPointData().GetScalars().GetNumberOfTuples() != values.size):
        return False
    return bool(volume.GetParentTransformNode() is None
                and np.allclose(matrix(volume), affine, atol=1e-4, rtol=0)
                and np.array_equal(slicer.util.arrayFromVolume(volume), values))


def native_selfchecks(volume, initial, expected, directory):
    cases = {}

    def record(name, observed, wanted):
        cases[name] = {"expected": wanted, "observed": bool(observed)}
        if bool(observed) != wanted:
            raise RuntimeError("Native self-check disagrees: " + name)

    original_values = slicer.util.arrayFromVolume(volume).copy()
    original_affine = matrix(volume)
    record("unchanged_ct", same_volume(volume, original_affine, original_values), True)
    empty_volume = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "EmptyCTFixture")
    original_matrix = vtk.vtkMatrix4x4()
    volume.GetIJKToRASMatrix(original_matrix)
    empty_volume.SetIJKToRASMatrix(original_matrix)
    record("missing_ct_voxel_data", same_volume(empty_volume, original_affine, original_values), False)
    slicer.util.arrayFromVolume(volume)[0, 0, 0] += 1
    record("changed_ct", same_volume(volume, original_affine, original_values), False)
    slicer.util.arrayFromVolume(volume)[0, 0, 0] = original_values[0, 0, 0]
    transform = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLLinearTransformNode")
    volume.SetAndObserveTransformNodeID(transform.GetID())
    record("transformed_ct", same_volume(volume, original_affine, original_values), False)
    volume.SetAndObserveTransformNodeID(None)
    record("empty_initial", same_masks(initial, volume, expected, empty=True), True)
    first_name = LABELS[1]
    slicer.util.updateSegmentBinaryLabelmapFromArray((expected == 1).astype(np.uint8), initial, first_name, volume)
    record("nonempty_initial", same_masks(initial, volume, expected, empty=True), False)
    slicer.util.updateSegmentBinaryLabelmapFromArray(np.zeros_like(expected), initial, first_name, volume)
    alternative = np.zeros_like(expected)
    alternative[:, :, 1:] = expected[:, :, :-1]
    node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "AlternativeFixture")
    node.CreateDefaultDisplayNodes()
    node.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for index, name in LABELS.items():
        node.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray((alternative == index).astype(np.uint8), node, name, volume)
    storage = node.CreateDefaultStorageNode()
    slicer.mrmlScene.AddNode(storage)
    node.SetAndObserveStorageNodeID(storage.GetID())
    storage.SetCropToMinimumExtent(True)
    path = directory / "alternative-cropped.seg.nrrd"
    if not slicer.util.saveNode(node, str(path)):
        raise RuntimeError("Cannot save evaluator-owned alternative fixture")
    reopened = slicer.util.loadSegmentation(str(path))
    record("distinct_contours_cropped_native_reopen", same_masks(reopened, volume, alternative), True)
    record("mismatched_native_masks", same_masks(reopened, volume, expected), False)
    reopened.SetAndObserveTransformNodeID(transform.GetID())
    record("transformed_segmentation", same_masks(reopened, volume, alternative), False)
    reopened.SetAndObserveTransformNodeID(None)
    segment = reopened.GetSegmentation().GetSegment(first_name)
    segment.SetName("wrong-name")
    record("wrong_segment_name", same_masks(reopened, volume, alternative), False)
    segment.SetName(first_name)
    binary = segment.GetRepresentation("Binary labelmap")
    original_spacing = binary.GetSpacing()
    binary.SetSpacing(original_spacing[0] * 2, original_spacing[1], original_spacing[2])
    record("resampled_voxel_lattice", same_masks(reopened, volume, alternative), False)
    binary.SetSpacing(original_spacing)
    original_origin = binary.GetOrigin()
    binary.SetOrigin(original_origin[0] + 0.25, original_origin[1], original_origin[2])
    record("fractional_grid_offset", same_masks(reopened, volume, alternative), False)
    binary.SetOrigin(original_origin)
    reopened.GetSegmentation().RemoveSegment(first_name)
    reopened.GetSegmentation().AddSegment(segment, "wrong_id")
    record("wrong_segment_id", same_masks(reopened, volume, alternative), False)
    reopened.GetSegmentation().RemoveSegment("wrong_id")
    reopened.GetSegmentation().AddSegment(segment, first_name)
    reopened.GetSegmentation().AddEmptySegment("extra", "extra")
    record("extra_segment", same_masks(reopened, volume, alternative), False)
    reopened.GetSegmentation().RemoveSegment("extra")
    overlap = (alternative == 1).astype(np.uint8)
    location = np.argwhere(alternative == 2)[0]
    overlap[tuple(location)] = 1
    slicer.util.updateSegmentBinaryLabelmapFromArray(overlap, reopened, first_name, volume)
    record("overlapping_masks", same_masks(reopened, volume, alternative), False)
    return cases


def inspect(ct_path, folder):
    if slicer.app.applicationVersion != "5.12.4":
        raise RuntimeError("Unexpected native runtime: " + slicer.app.applicationVersion)
    original = slicer.util.loadVolume(str(ct_path), {"name": "OriginalCT"})
    if original is None:
        raise RuntimeError("Cannot load evaluator-owned original CT")
    original_values = slicer.util.arrayFromVolume(original).copy()
    original_affine = matrix(original)
    expected = np.load(os.environ["NATIVE_LABELS"], allow_pickle=False)
    if expected.shape != original_values.shape:
        raise RuntimeError("Extracted label shape disagrees with original native CT")
    standalone_format_ok, standalone_reason = inspect_segmentation_header(folder / "final.seg.nrrd")
    standalone = (load_candidate(slicer.util.loadSegmentation, folder / "final.seg.nrrd")
                  if standalone_format_ok else None)
    standalone_ok = standalone is not None and same_masks(standalone, original, expected)
    slicer.mrmlScene.Clear(0)
    bundle_ok, bundle_reason = inspect_bundle(folder / "scene.mrb")
    checks = {"standalone": bool(standalone_ok), "self_contained": bundle_ok,
              "ct_equal": False, "initial_empty": False, "scene_mask_equal": False}
    if bundle_ok and load_candidate(slicer.util.loadScene, folder / "scene.mrb", scene=True):
        volume = unique_node("vtkMRMLScalarVolumeNode", "CT")
        initial = unique_node("vtkMRMLSegmentationNode", "InitialSegmentation")
        final = unique_node("vtkMRMLSegmentationNode", "FinalSegmentation")
        if volume is not None:
            checks["ct_equal"] = same_volume(volume, original_affine, original_values)
            if checks["ct_equal"]:
                checks["initial_empty"] = initial is not None and same_masks(initial, volume, expected, empty=True)
                checks["scene_mask_equal"] = final is not None and same_masks(final, volume, expected)
    checks["scene"] = all(checks[key] for key in ("self_contained", "ct_equal", "initial_empty", "scene_mask_equal"))
    result = {"status": "ok", "checks": checks, "bundle_reason": bundle_reason,
              "standalone_reason": standalone_reason,
              "slicer_version": slicer.app.applicationVersion}
    if os.environ.get("NATIVE_SELFCHECK") == "1" and checks["scene"]:
        result["selfchecks"] = native_selfchecks(volume, initial, expected, Path(slicer.app.temporaryPath))
    return result


def main():
    receipt = Path(os.environ["NATIVE_RECEIPT"])
    temporary = receipt.parent / "slicer_tmp"
    temporary.mkdir(parents=True, exist_ok=True)
    slicer.app.temporaryPath = str(temporary)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    try:
        result = inspect(Path(os.environ["NATIVE_CT"]), Path(os.environ["NATIVE_FOLDER"]))
    except Exception:
        result = {"status": "error", "traceback": traceback.format_exc()}
    receipt.write_text(json.dumps(result, allow_nan=False, indent=2), encoding="utf-8")
    slicer.app.exit(0 if result["status"] == "ok" else 1)


if __name__ == "__main__":
    main()
