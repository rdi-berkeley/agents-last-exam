"""Stock Slicer Python export utility for already-segmented candidate masks."""
import os
from pathlib import Path
import tempfile
import sys

import numpy as np
import slicer
import vtk

from vem_core import (
    TASK_ID, VERSION, CONVENTION, AFFINE_MM, AFFINE_TOL_MM,
    FIELDS, VOLUME_NAME, TEMPLATE_NAME, FINAL_NAME, TABLE_NAME, DOMAIN_NAME, AUDIT_NAME, AUDIT_FIELDS, OPENING_NAME, OPENING_FIELDS, CLASSES, INPUT_FILES,
    stats, digest, csv_bytes, write_labels_nii, write_json, load_json,
)


def tag(node, crop):
    for key, value in {"TaskID": TASK_ID, "TaskRevision": VERSION, "CellMapCrop": crop}.items():
        node.SetAttribute(key, value)


def matrix(node):
    m = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(m)
    return slicer.util.arrayFromVTKMatrix(m)


def same_grid(node, error_type=ValueError):
    if node.GetTransformNodeID() or not np.allclose(matrix(node), AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0):
        raise error_type("Unexpected grid or transform on " + node.GetName())


def make_seg(name, volume, crop):
    seg = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", name)
    seg.CreateDefaultDisplayNodes()
    seg.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    tag(seg, crop)
    return seg


def add_mask(seg, volume, identifier, mask, color):
    seg.GetSegmentation().AddEmptySegment(identifier, identifier, color)
    slicer.util.updateSegmentBinaryLabelmapFromArray(mask.astype(np.uint8), seg, identifier, volume)


def short_native_temp(workspace):
    short = workspace / "work" / "t"
    short.mkdir(exist_ok=True)
    path = str(short)
    for key in ("TEMP", "TMP", "TMPDIR"):
        os.environ[key] = path
    tempfile.tempdir = path
    slicer.app.temporaryPath = path
    settings = slicer.app.settings()
    settings.setValue("TemporaryPath", path)
    settings.setValue("Cache/Path", path)
    slicer.app.applicationLogic().SetTemporaryPath(path)
    cache = slicer.mrmlScene.GetCacheManager()
    if cache:
        cache.SetRemoteCacheDirectory(path)


def make_table(rows, crop, node_name=TABLE_NAME, fields=FIELDS):
    table = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLTableNode", node_name)
    for name in fields:
        col = vtk.vtkStringArray()
        col.SetName(name)
        for row in rows:
            col.InsertNextValue(str(row[name]))
        table.AddColumn(col)
    tag(table, crop)
    return table


def export_candidate(workspace, labels_zyx, methods, *, _capture=None, _case=None):
    """Assemble editable Slicer and exchange files from an already segmented candidate."""
    workspace = Path(workspace)
    if not methods or not isinstance(methods, list) or not all(isinstance(m, str) and m.strip() for m in methods):
        raise ValueError("List the segmentation methods that you actually used")
    short_native_temp(workspace)
    source, out = workspace / "input", workspace / "output"
    if not out.is_dir():
        raise ValueError("Expected workspace/output directory")
    case = _case or load_json(source / "manifest.json")
    crop, dataset = case["crop"], case["dataset"]
    labels = np.asarray(labels_zyx)
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene(str(source / "start.mrb")):
        raise OSError("Cannot open the legal starter")
    volume = slicer.util.getNode(VOLUME_NAME)
    parent_node = slicer.util.getNode(DOMAIN_NAME)
    for node in (volume, parent_node):
        same_grid(node)
    raw = slicer.util.arrayFromVolume(volume)
    parent = slicer.util.arrayFromVolume(parent_node) != 0
    rows, qc, audit, faces = stats(labels, raw, parent)
    seg = make_seg(FINAL_NAME, volume, crop)
    for (label, name), color in zip(CLASSES, ((0.24, 0.86, 0.95), (1.0, 0.63, 0.23))):
        add_mask(seg, volume, name, labels == label, color)
        if _capture:
            _capture(name, volume, seg)
    if np.any(labels) and not seg.CreateClosedSurfaceRepresentation():
        raise RuntimeError("Cannot create the editable segmentation surface")
    tables = [(TABLE_NAME, rows, FIELDS, "measurements.csv"),
              (AUDIT_NAME, audit, AUDIT_FIELDS, "continuity_audit.csv"),
              (OPENING_NAME, faces, OPENING_FIELDS, "opening_faces.csv")]
    for name, records, fields, filename in tables:
        table = make_table(records, crop, name, fields)
        (out / filename).write_bytes(csv_bytes(records, fields))
        if _capture:
            _capture(name, volume, seg, table)
    if _capture:
        _capture("surface", volume, seg)
    slicer.util.setSliceViewerLayers(background=volume, label=None)
    if not slicer.util.saveNode(seg, str(out / "final.seg.nrrd")):
        raise OSError("Cannot save editable segmentation")
    write_labels_nii(out / "final_labels.nii.gz", labels)
    write_json(out / "qc_report.json", qc)
    write_json(out / "provenance.json", {
        "schema_version": 1, "task_id": TASK_ID, "revision": VERSION, "dataset": dataset, "crop": crop,
        "software": {"name": "3D Slicer", "version": str(slicer.app.applicationVersion),
                     "revision": str(slicer.app.repositoryRevision),
                     "python": ".".join(map(str, sys.version_info[:3]))},
        "input_sha256": {name: digest(source / name) for name in INPUT_FILES},
        "methods": methods, "resampling": "none", "coordinate_convention": CONVENTION,
    })
    collection = slicer.vtkMRMLMessageCollection()
    if not slicer.app.coreIOManager().saveNodes("SceneFile", {"fileName": str(out / "scene.mrb")}, collection):
        raise OSError("Cannot save self-contained scene: " + collection.GetAllMessagesAsString())
    return qc
