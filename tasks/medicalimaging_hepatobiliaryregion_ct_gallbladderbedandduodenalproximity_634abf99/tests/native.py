import json
from itertools import product
import os
from pathlib import Path, PurePosixPath
import stat
import traceback
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import slicer
import vtk

from native_content import InvalidNativeContent, check_nrrd, open_zip_member, read_zip_member

NAMES = ("liver", "duodenum", "gallbladder")


def matrix(node, method="GetIJKToRASMatrix"):
    value = vtk.vtkMatrix4x4()
    getattr(node, method)(value)
    return np.array([[value.GetElement(row, column) for column in range(4)] for row in range(4)])


def transform_chain(node):
    chain = []
    seen = set()
    while node.GetTransformNodeID():
        identifier = node.GetTransformNodeID()
        parent = node.GetParentTransformNode()
        if identifier in seen or parent is None:
            return None
        seen.add(identifier)
        if parent.GetStorageNodeID():
            storage = parent.GetStorageNode()
            if storage is None or not storage.GetFileName():
                return None
        chain.append(parent)
        node = parent
    return chain


def original_grid(binary, parent, inverse, foreground):
    geometry = matrix(binary, "GetImageToWorldMatrix")
    if parent is None or parent.IsTransformToWorldLinear():
        world = np.eye(4) if parent is None else matrix(parent, "GetMatrixTransformToWorld")
        mapping = inverse @ world @ geometry
        axes = np.abs(mapping[:3, :3])
        return (np.allclose(axes, np.rint(axes), atol=1e-5, rtol=0)
                and np.allclose(axes.sum(axis=0), 1, atol=1e-5, rtol=0)
                and np.allclose(axes.sum(axis=1), 1, atol=1e-5, rtol=0)
                and np.allclose(mapping[:3, 3], np.rint(mapping[:3, 3]), atol=1e-4, rtol=0))
    from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

    transform = vtk.vtkGeneralTransform()
    parent.GetTransformToWorld(transform)
    positions = np.argwhere(foreground)[:, ::-1] + np.array(binary.GetExtent()[::2])
    offsets = np.array([(0, 0, 0), *product((-0.5, 0.5), repeat=3)])
    for start in range(0, len(positions), 4096):
        samples = positions[start:start + 4096, None, :] + offsets
        physical = samples.reshape(-1, 3) @ geometry[:3, :3].T + geometry[:3, 3]
        source, target = vtk.vtkPoints(), vtk.vtkPoints()
        source.SetData(numpy_to_vtk(physical, deep=True))
        target.SetDataTypeToDouble()
        transform.TransformPoints(source, target)
        mapped = vtk_to_numpy(target.GetData()) @ inverse[:3, :3].T + inverse[:3, 3]
        mapped = mapped.reshape(-1, 9, 3)
        centers = mapped[:, :1, :]
        if not np.allclose(centers, np.rint(centers), atol=1e-4, rtol=0):
            return False
        corners = mapped[:, 1:, :] - centers
        if not np.allclose(np.abs(corners), 0.5, atol=1e-4, rtol=0):
            return False
        codes = (corners > 0) @ np.array([1, 2, 4])
        if not np.all(np.sort(codes, axis=1) == np.arange(8)):
            return False
    return True


def masks_match(node, volume, expected):
    chain = transform_chain(node)
    if chain is None:
        return False
    segmentation = node.GetSegmentation()
    if segmentation.GetNumberOfSegments() != 3:
        return False
    inverse = np.linalg.inv(matrix(volume))
    for index, name in enumerate(NAMES, 1):
        segment = segmentation.GetSegment(name)
        if segment is None or segment.GetName() != name:
            return False
        binary = segment.GetRepresentation("Binary labelmap")
        if binary is None:
            return False
        if binary.GetNumberOfPoints() == 0:
            if np.any(expected == index):
                return False
            continue
        native_array = slicer.util.arrayFromSegmentInternalBinaryLabelmap(node, name)
        expected_count = np.count_nonzero(expected == index)
        foreground = native_array == segment.GetLabelValue()
        if np.count_nonzero(foreground) != expected_count:
            return False
        if expected_count == 0:
            continue
        if not original_grid(binary, chain[0] if chain else None, inverse, foreground):
            return False
        actual = slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume) != 0
        if not np.array_equal(actual, expected == index):
            return False
    return True


def xml_references(element, role):
    references = []
    for entry in element.get("references", "").split(";"):
        key, separator, value = entry.partition(":")
        if separator and key.strip() == role:
            references.extend(value.split())
    references.extend(element.get(role + "NodeRef", "").split())
    return list(dict.fromkeys(references))


def bundle_transforms_complete(document):
    nodes = {element.get("id"): element for element in document if element.get("id")}
    for node in document:
        if node.get("name") not in ("CT", "InitialSegmentation", "FinalSegmentation"):
            continue
        seen = set()
        while references := xml_references(node, "transform"):
            if len(references) != 1 or references[0] in seen or references[0] not in nodes:
                return False
            seen.add(references[0])
            node = nodes[references[0]]
            if any(identifier not in nodes for identifier in xml_references(node, "storage")):
                return False
    return True


def safe_bundle(path, destination):
    try:
        try:
            bundle = zipfile.ZipFile(path)
        except zipfile.BadZipFile as error:
            raise InvalidNativeContent(str(error)) from error
        with bundle:
            infos = bundle.infolist()
            members = {entry.filename for entry in infos}
            if len(members) != len(infos):
                return None
            for entry in infos:
                name = entry.filename
                member = PurePosixPath(name)
                if member.is_absolute() or ".." in member.parts or ":" in name or "\\" in name or stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                    return None
            scenes = [name for name in members if name.lower().endswith(".mrml")]
            if len(scenes) != 1:
                return None
            scene = scenes[0]
            root = PurePosixPath(scene).parent
            with open_zip_member(bundle, scene) as stream:
                contents = read_zip_member(stream)
            try:
                document = ET.fromstring(contents)
            except (ET.ParseError, UnicodeError) as error:
                raise InvalidNativeContent(str(error)) from error
            if not bundle_transforms_complete(document):
                return None
            referenced_files = set()
            for element in document.iter():
                for key, value in element.attrib.items():
                    if not value or not (key == "fileName" or key.startswith("fileListMember")):
                        continue
                    member = PurePosixPath(value.replace("\\", "/"))
                    if member.is_absolute() or ":" in value or ".." in member.parts or (root / member).as_posix() not in members:
                        return None
                    referenced_files.add((root / member).as_posix())
            for entry in infos:
                target = destination / entry.filename
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with open_zip_member(bundle, entry) as stream, target.open("wb") as output:
                    while chunk := read_zip_member(stream, 1024 * 1024):
                        output.write(chunk)
                if entry.filename in referenced_files and target.suffix.lower() in (".nrrd", ".nhdr"):
                    check_nrrd(target)
            return destination / scene
    except InvalidNativeContent:
        return None


def load_candidate(function, path):
    result = function(str(path))
    if result is None or result is False:
        raise RuntimeError(f"{function.__name__} returned {result!r} for {path} without a confirmed content defect; see Slicer log")
    return result


def scene_declares_data(document):
    if not bundle_transforms_complete(document):
        return False
    nodes = {element.get("id"): element for element in document if element.get("id")}
    for tag, name in (("Volume", "CT"), ("Segmentation", "InitialSegmentation"), ("Segmentation", "FinalSegmentation")):
        matches = [element for element in document if element.tag == tag and element.get("name") == name]
        if len(matches) != 1:
            return False
        storage = xml_references(matches[0], "storage")
        if not storage or any(identifier not in nodes or not nodes[identifier].get("fileName") for identifier in storage):
            return False
        node = matches[0]
        while references := xml_references(node, "transform"):
            node = nodes[references[0]]
            if any(not nodes[identifier].get("fileName") for identifier in xml_references(node, "storage")):
                return False
    return True


def named(class_name, name):
    nodes = [node for node in slicer.util.getNodesByClass(class_name) if node.GetName() == name]
    return nodes[0] if len(nodes) == 1 else None


def native_selfchecks():
    slicer.mrmlScene.Clear(0)
    volume = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "ProbeCT")
    slicer.util.updateVolumeFromArray(volume, np.zeros((6, 6, 6), dtype=np.int16))
    volume.SetSpacing(1.5, 1.5, 1.5)
    labels = np.zeros((6, 6, 6), dtype=np.uint8)
    labels[1, 1, 1], labels[2, 2, 2], labels[3, 3, 3] = 1, 2, 3
    node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "ProbeSegmentation")
    node.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for index, name in enumerate(NAMES, 1):
        node.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray((labels == index).astype(np.uint8), node, name, volume)
    results = {}

    def expect(name, actual, expected):
        if bool(actual) != expected:
            raise RuntimeError("Native toolchain self-check failed: " + name)
        results[name] = True

    expect("layered_masks_equal", masks_match(node, volume, labels), True)
    node.GetSegmentation().CollapseBinaryLabelmaps()
    expect("shared_layer_masks_equal", masks_match(node, volume, labels), True)
    node.SetNodeReferenceID(slicer.vtkMRMLSegmentationNode.GetReferenceImageGeometryReferenceRole(), None)
    expect("detached_node_masks_equal", masks_match(node, volume, labels), True)
    node.GetSegmentation().GetSegment("liver").SetName("wrong")
    expect("wrong_name_rejected", masks_match(node, volume, labels), False)
    node.GetSegmentation().GetSegment("liver").SetName("liver")
    node.GetSegmentation().AddEmptySegment("extra", "extra")
    expect("extra_segment_rejected", masks_match(node, volume, labels), False)
    node.GetSegmentation().RemoveSegment("extra")
    changed = (labels == 1).astype(np.uint8)
    changed[0, 0, 0] = 1
    slicer.util.updateSegmentBinaryLabelmapFromArray(changed, node, "liver", volume)
    expect("wrong_voxel_rejected", masks_match(node, volume, labels), False)
    slicer.util.updateSegmentBinaryLabelmapFromArray((labels == 1).astype(np.uint8), node, "liver", volume)
    transform = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLLinearTransformNode", "ProbeTransform")
    node.SetAndObserveTransformNodeID(transform.GetID())
    expect("identity_transform_accepted", masks_match(node, volume, labels), True)
    translation = vtk.vtkMatrix4x4()
    translation.SetElement(0, 3, 1.5)
    transform.SetMatrixTransformToParent(translation)
    expect("spatial_transform_rejected", masks_match(node, volume, labels), False)
    translation.SetElement(0, 3, 0.3)
    transform.SetMatrixTransformToParent(translation)
    expect("subvoxel_transform_rejected", masks_match(node, volume, labels), False)
    ancestor = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLLinearTransformNode", "ProbeAncestor")
    inverse_translation = vtk.vtkMatrix4x4()
    inverse_translation.SetElement(0, 3, -0.3)
    ancestor.SetMatrixTransformToParent(inverse_translation)
    transform.SetAndObserveTransformNodeID(ancestor.GetID())
    expect("canceling_transform_chain_accepted", masks_match(node, volume, labels), True)
    transform.SetAndObserveTransformNodeID(None)
    node.ApplyTransformMatrix(inverse_translation)
    expect("compensated_geometry_accepted", masks_match(node, volume, labels), True)
    node.ApplyTransformMatrix(translation)
    transform.SetMatrixTransformToParent(vtk.vtkMatrix4x4())
    transform.SetAndObserveTransformNodeID("MissingAncestor")
    expect("missing_transform_ancestor_rejected", masks_match(node, volume, labels), False)
    transform.SetAndObserveTransformNodeID(None)
    node.SetAndObserveTransformNodeID("MissingParent")
    expect("missing_transform_parent_rejected", masks_match(node, volume, labels), False)
    nonlinear = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTransformNode", "ProbeNonlinear")
    displacement = vtk.vtkImageData()
    displacement.SetDimensions(2, 2, 2)
    displacement.SetSpacing(20, 20, 20)
    displacement.AllocateScalars(vtk.VTK_DOUBLE, 3)
    for component in range(3):
        displacement.GetPointData().GetScalars().FillComponent(component, 0)
    grid = vtk.vtkGridTransform()
    grid.SetDisplacementGridData(displacement)
    nonlinear.SetAndObserveTransformToParent(grid)
    node.SetAndObserveTransformNodeID(nonlinear.GetID())
    expect("nonlinear_identity_accepted", masks_match(node, volume, labels), True)
    displacement.GetPointData().GetScalars().FillComponent(0, 0.3)
    displacement.Modified()
    grid.Modified()
    expect("nonlinear_subvoxel_transform_rejected", masks_match(node, volume, labels), False)
    node.SetAndObserveTransformNodeID(None)
    expect("nonempty_initial_rejected", masks_match(node, volume, np.zeros_like(labels)), False)
    for name in NAMES:
        slicer.util.updateSegmentBinaryLabelmapFromArray(np.zeros_like(labels), node, name, volume)
    expect("empty_initial_accepted", masks_match(node, volume, np.zeros_like(labels)), True)
    node.SetAndObserveTransformNodeID(transform.GetID())
    expect("empty_initial_identity_accepted", masks_match(node, volume, np.zeros_like(labels)), True)
    node.SetAndObserveTransformNodeID("MissingInitialParent")
    expect("empty_initial_missing_parent_rejected", masks_match(node, volume, np.zeros_like(labels)), False)
    empty_template = slicer.util.loadSegmentation(str(Path(os.environ["MEDSEG_CT"]).parent / "initial.seg.nrrd"))
    expect("empty_stored_template_accepted", masks_match(empty_template, volume, np.zeros_like(labels)), True)
    slicer.mrmlScene.Clear(0)
    return results


def verify(folder, scratch):
    slicer.mrmlScene.Clear(0)
    original = load_candidate(slicer.util.loadVolume, os.environ["MEDSEG_CT"])
    ct_values = slicer.util.arrayFromVolume(original).copy()
    affine = matrix(original)
    labels = load_candidate(slicer.util.loadLabelVolume, folder / "final_labels.nii.gz")
    expected = slicer.util.arrayFromVolume(labels).copy()
    try:
        check_nrrd(folder / "final.seg.nrrd")
    except InvalidNativeContent:
        standalone_ok = False
    else:
        standalone = load_candidate(slicer.util.loadSegmentation, folder / "final.seg.nrrd")
        standalone_ok = masks_match(standalone, original, expected)
    slicer.mrmlScene.Clear(0)
    scene_path = safe_bundle(folder / "scene.mrb", scratch / "bundle")
    checks = {"ct_equal": False, "initial_empty": False, "scene_mask_equal": False, "self_contained": False, "standalone_mask_equal": bool(standalone_ok)}
    if scene_path is None:
        return checks
    if not scene_declares_data(ET.parse(scene_path).getroot()):
        return checks
    load_candidate(slicer.util.loadScene, folder / "scene.mrb")
    volume = named("vtkMRMLScalarVolumeNode", "CT")
    initial = named("vtkMRMLSegmentationNode", "InitialSegmentation")
    final = named("vtkMRMLSegmentationNode", "FinalSegmentation")
    if any(node is None for node in (volume, initial, final)):
        raise RuntimeError("Slicer did not load the required nodes declared in the inspected MRML")
    if volume.GetImageData() is None:
        raise RuntimeError("Slicer did not load CT image data declared in the inspected MRML")
    checks["ct_equal"] = bool(not volume.GetTransformNodeID() and np.allclose(matrix(volume), affine, atol=1e-4, rtol=0) and np.array_equal(slicer.util.arrayFromVolume(volume), ct_values))
    checks["initial_empty"] = masks_match(initial, volume, np.zeros_like(expected))
    checks["scene_mask_equal"] = masks_match(final, volume, expected)
    checks["self_contained"] = True
    for node in (volume, initial, final):
        storage = node.GetStorageNode()
        if transform_chain(node) is None or storage is None or not storage.GetFileName():
            raise RuntimeError("Slicer did not load dependencies declared in the inspected MRML")
    return checks


def main():
    scratch = Path(os.environ["MEDSEG_NATIVE_SCRATCH"])
    scratch.mkdir(parents=True, exist_ok=True)
    slicer.app.temporaryPath = str(scratch)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(scratch))
    if slicer.app.applicationVersion != "5.12.4":
        raise RuntimeError("Unexpected Slicer version " + slicer.app.applicationVersion)
    selfchecks = native_selfchecks()
    checks = verify(Path(os.environ["MEDSEG_SUBMISSION"]), scratch)
    return {"status": "inspected", "checks": checks, "native_selfchecks": selfchecks, "slicer_version": slicer.app.applicationVersion}


if __name__ == "__main__":
    try:
        result = main()
    except Exception:
        result = {"status": "error", "traceback": traceback.format_exc()}
    Path(os.environ["MEDSEG_NATIVE_RECEIPT"]).write_text(json.dumps(result, indent=2), encoding="utf-8")
    slicer.app.exit(0 if result["status"] == "inspected" else 1)
