import json
from pathlib import Path
import traceback
import zipfile

import numpy as np
import slicer


def main():
    output = Path("/home/user/output")
    scratch = Path("/home/user/work/oracle-slicer")
    scratch.mkdir(exist_ok=True)
    slicer.app.temporaryPath = str(scratch)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(scratch))
    assert slicer.app.applicationVersion == "5.12.4"
    assert slicer.util.loadScene("/home/user/input/start.mrb")
    volume = slicer.util.getNode("CT")
    label = slicer.util.loadLabelVolume(str(output / "final_labels.nii.gz"))
    expected = slicer.util.arrayFromVolume(label).copy()
    slicer.mrmlScene.RemoveNode(label)
    final = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "FinalSegmentation")
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for index, name in enumerate(("liver", "duodenum", "gallbladder"), 1):
        final.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray((expected == index).astype(np.uint8), final, name, volume)
    final.CreateClosedSurfaceRepresentation()
    if slicer.app.layoutManager() is not None:
        slicer.util.setSliceViewerLayers(background=volume)
        slicer.util.resetThreeDViews()
    assert slicer.util.saveNode(final, str(output / "final.seg.nrrd"))
    final.GetStorageNode().SetUseCompression(0)
    volume.GetStorageNode().SetUseCompression(0)
    assert slicer.util.saveNode(final, str(output / "final.seg.nrrd"))
    assert slicer.util.saveScene(str(output / "scene.mrb"))
    large_bundle = scratch / "uncompressed.mrb"
    with zipfile.ZipFile(output / "scene.mrb") as source, zipfile.ZipFile(large_bundle, "w", compression=zipfile.ZIP_STORED) as destination:
        for member in source.infolist():
            destination.writestr(member.filename, source.read(member.filename))
    large_bundle.replace(output / "scene.mrb")
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadScene(str(output / "scene.mrb"))
    volume = slicer.util.getNode("CT")
    final = slicer.util.getNode("FinalSegmentation")
    for index, name in enumerate(("liver", "duodenum", "gallbladder"), 1):
        assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(final, name, volume) != 0, expected == index)
    standalone = slicer.util.loadSegmentation(str(output / "final.seg.nrrd"))
    for index, name in enumerate(("liver", "duodenum", "gallbladder"), 1):
        assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(standalone, name, volume) != 0, expected == index)
    Path("/home/user/work/oracle-native-reopen.json").write_text(json.dumps({"fresh_scene_reopen": True, "fresh_standalone_reopen": True, "slicer_version": slicer.app.applicationVersion}), encoding="utf-8")


try:
    main()
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
