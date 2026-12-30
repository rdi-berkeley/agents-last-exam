import traceback

import slicer


try:
    assert slicer.app.applicationVersion == "5.12.4"
    slicer.util.loadScene("/home/user/input/start.mrb")
    assert slicer.util.getNode("CT").GetImageData().GetNumberOfPoints() == 267 * 267 * 536
    assert slicer.util.getNode("InitialSegmentation").GetSegmentation().GetNumberOfSegments() == 5
    print("SLICER_IMAGE_SMOKE_OK", flush=True)
    slicer.app.exit(0)
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
