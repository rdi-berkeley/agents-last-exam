import gzip
import json
import os
import pwd
import traceback
import zipfile
from pathlib import Path

import numpy as np
import slicer


def raw_nrrd(payload):
    separator = b"\n\n" if b"\n\n" in payload else b"\r\n\r\n"
    header, body = payload.split(separator, 1)
    if b"encoding: gzip" in header:
        return header.replace(b"encoding: gzip", b"encoding: raw") + separator + gzip.decompress(body)
    return payload


def uncompressed_exports(output):
    segmentation_path = output / "final.seg.nrrd"
    segmentation_path.write_bytes(raw_nrrd(segmentation_path.read_bytes()))
    scene_path = output / "scene.mrb"
    temporary = Path("/home/user/work/uncompressed-scene.mrb")
    with zipfile.ZipFile(scene_path) as source, zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as destination:
        for member in source.infolist():
            payload = source.read(member.filename)
            if member.filename.lower().endswith(".nrrd"):
                payload = raw_nrrd(payload)
            destination.writestr(member.filename, payload)
    temporary.replace(scene_path)


def build():
    import qt

    assert slicer.app.applicationVersion == "5.12.4"
    assert os.geteuid() == pwd.getpwnam("user").pw_uid != 0
    output = Path("/home/user/output")
    cache = slicer.mrmlScene.GetCacheManager().GetRemoteCacheDirectory()
    configuration = slicer.app.userSettings().fileName()
    assert Path(cache).is_relative_to(Path("/home/user/.cache")), cache
    assert Path(configuration).is_relative_to(Path("/home/user/.config")), configuration
    widget = qt.QWidget()
    widget.setAttribute(qt.Qt.WA_DontShowOnScreen, True)
    manager = slicer.qSlicerLayoutManager(widget)
    manager.setMRMLScene(slicer.mrmlScene)
    slicer.app.setLayoutManager(manager)
    manager.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
    assert slicer.util.loadScene("/home/user/input/start.mrb")
    volume = slicer.util.getNode("CT")
    labels_node = slicer.util.loadLabelVolume(str(output / "final_labels.nii.gz"))
    labels = slicer.util.arrayFromVolume(labels_node).copy()
    slicer.mrmlScene.RemoveNode(labels_node)
    final = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "FinalSegmentation")
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    names = {1: "pancreas", 2: "spleen", 3: "portal_vein_and_splenic_vein"}
    colors = [(1.0, 0.6, 0.25), (0.6, 0.25, 0.8), (0.2, 0.6, 1.0)]
    for number, name in names.items():
        final.GetSegmentation().AddEmptySegment(name, name, colors[number - 1])
        slicer.util.updateSegmentBinaryLabelmapFromArray((labels == number).astype(np.uint8), final, name, volume)
    final.CreateClosedSurfaceRepresentation()
    slicer.util.setSliceViewerLayers(background=volume)
    slicer.util.resetThreeDViews()
    assert slicer.util.saveNode(final, str(output / "final.seg.nrrd"))
    assert slicer.util.saveScene(str(output / "scene.mrb"))
    uncompressed_exports(output)
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadScene(str(output / "scene.mrb"))
    reopened_volume = slicer.util.getNode("CT")
    reopened_final = slicer.util.getNode("FinalSegmentation")
    for number, name in names.items():
        assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(reopened_final, name, reopened_volume) != 0, labels == number)
    standalone = slicer.util.loadSegmentation(str(output / "final.seg.nrrd"))
    for number, name in names.items():
        assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(standalone, name, reopened_volume) != 0, labels == number)
    evidence = {"scene": True, "segmentation": True, "slicer": slicer.app.applicationVersion,
                "uid": os.geteuid(), "default_cache": cache, "default_configuration": configuration}
    Path("/home/user/work/oracle-reopened.json").write_text(json.dumps(evidence))
    print("ORACLE_DEFAULT_STARTUP " + json.dumps(evidence), flush=True)


if __name__ == "__main__":
    try:
        build()
        slicer.app.exit(0)
    except Exception:
        traceback.print_exc()
        slicer.app.exit(1)
