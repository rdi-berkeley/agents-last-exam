import json
import os
import tempfile
import traceback
from pathlib import Path

import numpy as np
import slicer
import vtk

from native_loading import candidate_load


LABELS = {1: "pancreas", 2: "spleen", 3: "portal_vein_and_splenic_vein"}


def matrix(node):
    value = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(value)
    return np.array([[value.GetElement(row, column) for column in range(4)] for row in range(4)])


def matching_volume(node, affine, samples):
    return bool(node is not None and node.GetClassName() == "vtkMRMLScalarVolumeNode" and node.GetImageData() is not None
                and np.allclose(matrix(node), affine, atol=1e-4, rtol=0)
                and np.array_equal(slicer.util.arrayFromVolume(node), samples))


def stored_foreground_count(node, name):
    stored = slicer.util.arrayFromSegmentInternalBinaryLabelmap(node, name)
    label_value = node.GetSegmentation().GetSegment(name).GetLabelValue()
    return int(np.count_nonzero(stored == label_value))


def matching_segmentation(node, volume, expected):
    if node is None or node.GetParentTransformNode() is not None:
        return False
    segments = node.GetSegmentation()
    if segments.GetNumberOfSegments() != 3:
        return False
    reference_affine = matrix(volume)
    for number, name in LABELS.items():
        segment = segments.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
        binary = segment.GetRepresentation(slicer.vtkSegmentationConverter.GetSegmentationBinaryLabelmapRepresentationName())
        if binary is None or binary.GetNumberOfPoints() == 0:
            if np.any(expected == number):
                return False
            continue
        if binary.GetPointData().GetScalars() is None:
            return False
        stored_count = stored_foreground_count(node, name)
        if stored_count != int(np.count_nonzero(expected == number)):
            return False
        if stored_count == 0:
            continue
        orientation = vtk.vtkMatrix4x4()
        binary.GetImageToWorldMatrix(orientation)
        affine = np.array([[orientation.GetElement(row, column) for column in range(4)] for row in range(4)])
        axes = np.linalg.solve(reference_affine[:3, :3], affine[:3, :3])
        integer_axes = np.round(axes)
        if not (np.allclose(reference_affine[:3, :3] @ integer_axes, affine[:3, :3], atol=1e-4, rtol=0)
                and np.all(np.abs(integer_axes).sum(axis=0) == 1)
                and np.all(np.abs(integer_axes).sum(axis=1) == 1)):
            return False
        offset = np.linalg.solve(reference_affine[:3, :3], affine[:3, 3] - reference_affine[:3, 3])
        residual = reference_affine[:3, :3] @ (offset - np.round(offset))
        if not np.all(np.abs(residual) <= 1e-4):
            return False
        actual = slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume)
        if not np.array_equal(actual != 0, expected == number):
            return False
    return True


def tool_self_tests(scratch):
    results = {}
    volume = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "SelfTestCT")
    volume.SetSpacing(1.5, 2.0, 3.0)
    volume.SetOrigin(11.0, -20.0, 31.0)
    labels = np.zeros((9, 8, 7), dtype=np.uint8)
    labels[2:4, 2:5, 1:3] = 1
    labels[5:7, 1:4, 3:5] = 2
    labels[2:7, 5, 4] = 3
    slicer.util.updateVolumeFromArray(volume, np.zeros_like(labels, dtype=np.int16))
    original_samples = slicer.util.arrayFromVolume(volume).copy()
    original_affine = matrix(volume)
    results["unchanged_CT_accepted"] = matching_volume(volume, original_affine, original_samples)
    slicer.util.arrayFromVolume(volume)[0, 0, 0] = 10
    results["modified_CT_samples_rejected"] = not matching_volume(volume, original_affine, original_samples)
    slicer.util.arrayFromVolume(volume)[0, 0, 0] = 0
    volume.SetOrigin(11.1, -20.0, 31.0)
    results["modified_CT_geometry_rejected"] = not matching_volume(volume, original_affine, original_samples)
    volume.SetOrigin(11.0, -20.0, 31.0)
    unloaded = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "UnloadedCT")
    results["missing_CT_image_rejected"] = not matching_volume(unloaded, original_affine, original_samples)
    node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "SelfTestSegments")
    node.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for number, name in LABELS.items():
        node.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray((labels == number).astype(np.uint8), node, name, volume)
    results["independent_original_grid"] = matching_segmentation(node, volume, labels)
    node.GetSegmentation().GetSegment("pancreas").SetColor(0.8, 0.1, 0.2)
    results["alternative_display_accepted"] = matching_segmentation(node, volume, labels)
    node.GetSegmentation().GetSegment("pancreas").SetName("wrong")
    results["wrong_name_rejected"] = not matching_segmentation(node, volume, labels)
    node.GetSegmentation().GetSegment("pancreas").SetName("pancreas")
    node.GetSegmentation().AddEmptySegment("extra", "extra")
    results["extra_segment_rejected"] = not matching_segmentation(node, volume, labels)
    node.GetSegmentation().RemoveSegment("extra")
    transform = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLLinearTransformNode")
    node.SetAndObserveTransformNodeID(transform.GetID())
    results["identity_transform_rejected"] = not matching_segmentation(node, volume, labels)
    node.SetAndObserveTransformNodeID(None)
    altered = labels == 1
    altered[2, 2, 1] = False
    slicer.util.updateSegmentBinaryLabelmapFromArray(altered.astype(np.uint8), node, "pancreas", volume)
    results["missing_voxel_rejected"] = not matching_segmentation(node, volume, labels)
    altered[5, 1, 3] = True
    slicer.util.updateSegmentBinaryLabelmapFromArray(altered.astype(np.uint8), node, "pancreas", volume)
    results["overlap_rejected"] = not matching_segmentation(node, volume, labels)
    slicer.util.updateSegmentBinaryLabelmapFromArray((labels == 1).astype(np.uint8), node, "pancreas", volume)
    binary = node.GetSegmentation().GetSegment("pancreas").GetRepresentation("Binary labelmap")
    origin = binary.GetOrigin()
    binary.SetOrigin(origin[0] + 0.1, origin[1], origin[2])
    results["subvoxel_geometry_rejected"] = not matching_segmentation(node, volume, labels)
    binary.SetOrigin(origin)
    padded = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "PaddedGrid")
    padded.SetSpacing(volume.GetSpacing())
    padded.SetOrigin(volume.GetOrigin())
    outside = np.zeros((11, 10, 9), dtype=np.uint8)
    outside[:9, :8, :7] = labels
    outside[10, 9, 8] = 1
    slicer.util.updateVolumeFromArray(padded, np.zeros_like(outside, dtype=np.int16))
    padded_node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "PaddedSegments")
    padded_node.SetReferenceImageGeometryParameterFromVolumeNode(padded)
    for number, name in LABELS.items():
        padded_node.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray((outside == number).astype(np.uint8), padded_node, name, padded)
    if stored_foreground_count(padded_node, "pancreas") != np.count_nonzero(labels == 1) + 1:
        raise RuntimeError("Native out-of-grid test fixture was cropped during construction")
    results["outside_CT_voxel_rejected"] = not matching_segmentation(padded_node, volume, labels)
    outside[10, 9, 8] = 0
    slicer.util.updateSegmentBinaryLabelmapFromArray((outside == 1).astype(np.uint8), padded_node, "pancreas", padded)
    results["larger_empty_storage_extent_accepted"] = matching_segmentation(padded_node, volume, labels)
    node.SetNodeReferenceID(slicer.vtkMRMLSegmentationNode.GetReferenceImageGeometryReferenceRole(), None)
    results["unlinked_standalone_segments_accepted"] = matching_segmentation(node, volume, labels)
    node.GetSegmentation().CollapseBinaryLabelmaps()
    results["shared_label_layer_accepted"] = matching_segmentation(node, volume, labels)
    flipped_volume = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "FlippedStorageGrid")
    flipped_affine = vtk.vtkMatrix4x4()
    flipped_affine.DeepCopy(( -1.5, 0, 0, 20, 0, 2, 0, -20, 0, 0, 3, 31, 0, 0, 0, 1 ))
    flipped_volume.SetIJKToRASMatrix(flipped_affine)
    slicer.util.updateVolumeFromArray(flipped_volume, np.zeros_like(labels))
    flipped_node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "FlippedStorageSegments")
    flipped_node.SetReferenceImageGeometryParameterFromVolumeNode(flipped_volume)
    for number, name in LABELS.items():
        flipped_node.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray(np.ascontiguousarray((labels == number)[:, :, ::-1], dtype=np.uint8), flipped_node, name, flipped_volume)
    results["lossless_storage_axis_flip_accepted"] = matching_segmentation(flipped_node, volume, labels)
    empty = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "EmptyInitial")
    for name in LABELS.values():
        empty.GetSegmentation().AddEmptySegment(name, name)
    results["unallocated_empty_initial_accepted"] = matching_segmentation(empty, volume, np.zeros_like(labels))
    with tempfile.TemporaryDirectory(prefix="loader-self-test-", dir=scratch) as temporary:
        folder = Path(temporary)
        valid = folder / "valid.seg.nrrd"
        if not slicer.util.saveNode(node, str(valid)):
            raise RuntimeError("Could not save native loader test fixture")
        reopened = candidate_load(slicer.util.loadSegmentation, valid, (scratch,))
        results["native_loader_valid_segmentation"] = matching_segmentation(reopened, volume, labels)
        for name, payload in (("invalid_header", b"not NRRD"), ("truncated_header", b"NRRD0005\ntype: uint8\n")):
            damaged = folder / (name + ".seg.nrrd")
            damaged.write_bytes(payload)
            results["native_loader_" + name + "_rejected"] = candidate_load(slicer.util.loadSegmentation, damaged, (scratch,)) is None
        try:
            candidate_load(slicer.util.loadSegmentation, folder / "unreadable.seg.nrrd", (scratch,))
        except FileNotFoundError as error:
            results["native_read_failure_propagated"] = isinstance(error.__context__, RuntimeError)
        else:
            results["native_read_failure_propagated"] = False
        previous_cache = slicer.mrmlScene.GetCacheManager().GetRemoteCacheDirectory()
        try:
            slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory("/proc/self/fd")
            try:
                candidate_load(slicer.util.loadScene, "/home/user/input/start.mrb")
            except RuntimeError as error:
                results["native_unwritable_cache_failure_propagated"] = "Failed to load" in str(error)
            else:
                results["native_unwritable_cache_failure_propagated"] = False
        finally:
            slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(previous_cache)
    slicer.mrmlScene.Clear(0)
    if not all(results.values()):
        raise RuntimeError(f"Native checker self-test failed: {results}")
    return results


def only_node(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    return nodes[0] if len(nodes) == 1 else None


def inspect(job):
    if slicer.app.applicationVersion != "5.12.4":
        raise RuntimeError("Unexpected Slicer version")
    slicer.app.temporaryPath = job["scratch"]
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(job["scratch"])
    self_tests = tool_self_tests(job["scratch"])
    original = slicer.util.loadVolume(job["ct"])
    expected_ct = slicer.util.arrayFromVolume(original).copy()
    expected_affine = matrix(original)
    expected = np.load(job["labels"], allow_pickle=False)
    storage = (slicer.app.temporaryPath, slicer.mrmlScene.GetCacheManager().GetRemoteCacheDirectory())
    standalone = candidate_load(slicer.util.loadSegmentation, job["segmentation"], storage)
    seg_matches = matching_segmentation(standalone, original, expected)
    slicer.mrmlScene.Clear(0)
    details = {"ct_equal": False, "initial_empty": False, "final_equal": False, "untransformed_embedded_nodes": False}
    if job["scene_safe"] and candidate_load(slicer.util.loadScene, job["scene"], storage):
        volume = only_node("vtkMRMLScalarVolumeNode", "CT")
        initial = only_node("vtkMRMLSegmentationNode", "InitialSegmentation")
        final = only_node("vtkMRMLSegmentationNode", "FinalSegmentation")
        if volume is not None:
            details["ct_equal"] = matching_volume(volume, expected_affine, expected_ct)
        if details["ct_equal"]:
            details["initial_empty"] = matching_segmentation(initial, volume, np.zeros_like(expected))
            details["final_equal"] = matching_segmentation(final, volume, expected)
        details["untransformed_embedded_nodes"] = all(node is not None and node.GetParentTransformNode() is None and node.GetStorageNode() is not None and bool(node.GetStorageNode().GetFileName()) for node in (volume, initial, final))
    return {"status": "inspected", "slicer_version": slicer.app.applicationVersion, "native_scene": all(details.values()), "standalone_segmentation": bool(seg_matches), "scene_checks": details, "tool_self_tests": self_tests}


if __name__ == "__main__":
    result_path = Path(os.environ["NATIVE_RESULT"])
    try:
        configuration = json.loads(Path(os.environ["NATIVE_JOB"]).read_text())
        result = inspect(configuration)
        result_path.write_text(json.dumps(result, indent=2, allow_nan=False))
        slicer.app.exit(0)
    except Exception:
        result_path.write_text(json.dumps({"status": "inspection_error", "traceback": traceback.format_exc()}, indent=2))
        slicer.app.exit(2)
