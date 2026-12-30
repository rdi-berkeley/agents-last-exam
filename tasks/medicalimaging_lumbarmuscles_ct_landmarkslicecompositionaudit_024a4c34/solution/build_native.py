from pathlib import Path

import numpy as np
import qt
import slicer


def main():
    assert slicer.app.applicationVersion == "5.12.4"
    temporary = Path("/home/user/work/oracle-native")
    temporary.mkdir(exist_ok=True)
    slicer.app.temporaryPath = str(temporary)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    widget = qt.QWidget()
    widget.setAttribute(qt.Qt.WA_DontShowOnScreen, True)
    manager = slicer.qSlicerLayoutManager(widget)
    manager.setMRMLScene(slicer.mrmlScene)
    slicer.app.setLayoutManager(manager)
    slicer.util.loadScene("/home/user/input/start.mrb")
    volume = slicer.util.getNode("CT")
    label_node = slicer.util.loadLabelVolume("/home/user/output/final_labels.nii.gz")
    values = slicer.util.arrayFromVolume(label_node).copy()
    slicer.mrmlScene.RemoveNode(label_node)
    final = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "FinalSegmentation")
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    names = ["iliopsoas_left", "iliopsoas_right", "autochthon_left", "autochthon_right", "vertebrae_L3"]
    colors = [(0.25, 0.78, 0.98), (1, 0.48, 0.2), (0.72, 0.55, 0.95), (0.4, 0.86, 0.42), (1, 0.87, 0.3)]
    for index, (name, color) in enumerate(zip(names, colors), start=1):
        final.GetSegmentation().AddEmptySegment(name, name, color)
        slicer.util.updateSegmentBinaryLabelmapFromArray((values == index).astype(np.uint8), final, name, volume)
    final.CreateClosedSurfaceRepresentation()
    storage = final.CreateDefaultStorageNode()
    slicer.mrmlScene.AddNode(storage)
    final.SetAndObserveStorageNodeID(storage.GetID())
    storage.SetUseCompression(0)
    storage.SetCropToMinimumExtent(True)
    manager.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
    slicer.util.setSliceViewerLayers(background=volume)
    volume.GetDisplayNode().AutoWindowLevelOff()
    volume.GetDisplayNode().SetWindowLevel(400, 45)
    slicer.util.resetThreeDViews()
    assert slicer.util.saveNode(final, "/home/user/output/final.seg.nrrd")
    assert slicer.util.saveScene("/home/user/output/scene.mrb")
    slicer.mrmlScene.Clear(0)
    slicer.util.loadScene("/home/user/output/scene.mrb")
    volume = slicer.util.getNode("CT")
    reopened = slicer.util.getNode("FinalSegmentation")
    standalone = slicer.util.loadSegmentation("/home/user/output/final.seg.nrrd")
    for index, name in enumerate(names, start=1):
        for node in (reopened, standalone):
            assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume) != 0, values == index)
    print("ORACLE_NATIVE_REOPEN_OK", flush=True)
    slicer.app.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        slicer.app.exit(1)
