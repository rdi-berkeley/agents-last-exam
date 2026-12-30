"""Stock Slicer Python export utility for already-segmented candidate masks."""
import os
from pathlib import Path
import tempfile
import sys

import numpy as np
import slicer
import vtk

from vem_core import (
    DETAIL_NAME, DETAIL_FILE, DETAIL_FIELDS, detail_rows,
    TASK_ID, VERSION, CONVENTION, AFFINE_MM, AFFINE_TOL_MM,
    FIELDS, VOLUME_NAME, TEMPLATE_NAME, FINAL_NAME, TABLE_NAME, segment_name,
    validate_labels, stats, digest, csv_bytes, write_labels_nii, write_json, load_json,
)


def tag(node, crop):
    for key, value in {"TaskID": TASK_ID, "TaskRevision": VERSION, "CellMapCrop": crop}.items():
        node.SetAttribute(key, value)


def matrix(node):
    m = vtk.vtkMatrix4x4()
    node.GetIJKToRASMatrix(m)
    return slicer.util.arrayFromVTKMatrix(m)


def same_grid(node):
    if node.GetTransformNodeID() or not np.allclose(matrix(node), AFFINE_MM, atol=AFFINE_TOL_MM, rtol=0):
        raise ValueError("Unexpected grid or transform on " + node.GetName())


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
    """Load the legal start, assemble the native candidate, and write the seven outputs."""
    workspace = Path(workspace)
    if not isinstance(methods, list) or not methods or not all(isinstance(m, str) and m.strip() for m in methods):
        raise ValueError("Supply a nonempty list describing your actual segmentation methods")
    short_native_temp(workspace)
    source = workspace / "input"
    case = _case or load_json(source / "manifest.json")
    crop, dataset = case["crop"], case["dataset"]
    out = workspace / "output"
    if not out.is_dir():
        raise ValueError("Expected workspace/output directory")
    labels = np.asarray(labels_zyx)
    validate_labels(labels)
    labels = labels.astype(np.uint16, copy=False)
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene(str(source / "start.mrb")):
        raise OSError("Could not open the legal Slicer starter")
    volume = slicer.util.getNode(VOLUME_NAME)
    same_grid(volume)
    raw = slicer.util.arrayFromVolume(volume)
    if labels.shape != raw.shape:
        raise ValueError("Label shape differs from the source crop")
    rows, qc = stats(labels, raw, case["guard_pixels"])
    seg = make_seg(FINAL_NAME, volume, crop)
    palette = ((0.24, 0.78, 0.92), (0.95, 0.74, 0.27), (0.88, 0.45, 0.66))
    for code in sorted(int(n) for n in np.unique(labels) if n):
        name = segment_name(code)
        add_mask(seg, volume, name, labels == code, palette[(code - 1) % 3])
        if _capture and code <= 3:
            _capture(name.split("_")[-1], volume, seg)
    table = make_table(rows, crop)
    details = detail_rows(labels)
    detail_table = make_table(details, crop, DETAIL_NAME, DETAIL_FIELDS)
    if _capture:
        _capture("all", volume, seg)
    slicer.util.setSliceViewerLayers(background=volume, label=None)
    if not slicer.util.saveNode(seg, str(out / "final.seg.nrrd")):
        raise OSError("Cannot save editable segmentation")
    write_labels_nii(out / "final_labels.nii.gz", labels)
    (out / "measurements.csv").write_bytes(csv_bytes(rows))
    (out / DETAIL_FILE).write_bytes(csv_bytes(details, DETAIL_FIELDS))
    write_json(out / "qc_report.json", qc)
    write_json(out / "provenance.json", {
        "schema_version": 1, "task_id": TASK_ID, "revision": VERSION, "dataset": dataset, "crop": crop,
        "software": {"name": "3D Slicer", "version": str(slicer.app.applicationVersion),
                     "revision": str(slicer.app.repositoryRevision),
                     "python": ".".join(map(str, sys.version_info[:3]))},
        "input_sha256": {name: digest(source / name) for name in ("em_crop.nrrd", "start.mrb")},
        "methods": methods, "resampling": "none", "coordinate_convention": CONVENTION,
    })
    messages = slicer.vtkMRMLMessageCollection()
    if not slicer.app.coreIOManager().saveNodes("SceneFile", {"fileName": str(out / "scene.mrb")}, messages):
        raise OSError("Cannot save self-contained scene: " + messages.GetAllMessagesAsString())
    if _capture:
        _capture("table", volume, seg, table)
        _capture("detail_table", volume, seg, detail_table)
    return qc
