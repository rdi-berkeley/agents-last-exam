import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import vtk_to_numpy
from vif_core import *
import native


def native_preflight(reference_root, labels, gray):
    native.O = reference_root
    native.N = int(labels.max())
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene(str(reference_root / "scene.mrb")):
        raise RuntimeError("Evaluator could not reopen the protected reference scene")
    checks = {}

    def expect(name, action):
        checks[name] = bool(action())
        if not checks[name]:
            raise RuntimeError("Native verifier self-check failed: " + name)

    expect("scene_positive", lambda: native.scene_equal(labels, gray))
    final = native.named("vtkMRMLSegmentationNode", FINAL_NAME)
    segment = final.GetSegmentation().GetNthSegment(0)
    previous_color = segment.GetColor()
    segment.SetColor(.12, .34, .56)
    expect("alternative_display_color", lambda: native.scene_equal(labels, gray))
    segment.SetColor(previous_color)
    raw = native.named("vtkMRMLScalarVolumeNode", RAW_NAME)
    channel = slicer.util.arrayFromVolume(raw)
    previous = int(channel[0, 0, 0])
    channel[0, 0, 0] = previous ^ 255
    expect("changed_source_rejected", lambda: not native.scene_equal(labels, gray))
    channel[0, 0, 0] = previous
    raw.SetAttribute("TaskRevision", "wrong")
    expect("wrong_identity_rejected", lambda: not native.scene_equal(labels, gray))
    raw.SetAttribute("TaskRevision", REVISION)
    transform = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLLinearTransformNode")
    expect("extra_transform_rejected", lambda: not native.scene_equal(labels, gray))
    slicer.mrmlScene.RemoveNode(transform)
    old_name = segment.GetName()
    segment.SetName("renamed")
    try:
        native.scene_equal(labels, gray)
    except ValueError:
        checks["wrong_segment_name_rejected"] = True
    else:
        raise RuntimeError("Native segment-name negative check failed")
    segment.SetName(old_name)
    table = native.named("vtkMRMLTableNode", TABLES[0])
    expect("embedded_table_positive", lambda: native.table_ok(TABLES[0], "measurements.csv", MEASUREMENTS))
    previous_text = table.GetCellText(0, 2)
    table.SetCellText(0, 2, "999999")
    expect("stale_table_rejected", lambda: not native.table_ok(TABLES[0], "measurements.csv", MEASUREMENTS))
    table.SetCellText(0, 2, previous_text)
    expect("embedded_relations_positive", lambda: native.table_ok(TABLES[1], "fiber_relations.csv", RELATIONS))
    model = native.named("vtkMRMLModelNode", MODEL_NAME)
    model.SetAttribute("TaskRevision", "wrong")
    expect("model_attribute_negative", lambda: not native.embedded_model_equal((None, None, None, None)))
    model.SetAttribute("TaskRevision", REVISION)
    slicer.mrmlScene.Clear(0)
    standalone = slicer.util.loadSegmentation(str(reference_root / "final.seg.nrrd"))
    expect("cropped_native_segmentation", lambda: np.array_equal(native.label_support(standalone), labels))
    slicer.mrmlScene.Clear(0)
    return checks
