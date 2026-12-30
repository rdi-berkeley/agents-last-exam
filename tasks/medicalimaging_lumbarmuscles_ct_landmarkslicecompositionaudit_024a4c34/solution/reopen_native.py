from pathlib import Path

import numpy as np
import slicer


def main():
    temporary = Path("/home/user/work/oracle-reopen")
    temporary.mkdir(exist_ok=True)
    slicer.app.temporaryPath = str(temporary)
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(temporary))
    slicer.util.loadScene("/home/user/output/scene.mrb")
    volume = slicer.util.getNode("CT")
    final = slicer.util.getNode("FinalSegmentation")
    labels = slicer.util.loadLabelVolume("/home/user/output/final_labels.nii.gz")
    values = slicer.util.arrayFromVolume(labels)
    standalone = slicer.util.loadSegmentation("/home/user/output/final.seg.nrrd")
    names = ["iliopsoas_left", "iliopsoas_right", "autochthon_left", "autochthon_right", "vertebrae_L3"]
    for index, name in enumerate(names, start=1):
        for node in (final, standalone):
            assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(node, name, volume) != 0, values == index)
    with Path("/home/user/output/final.seg.nrrd").open("rb") as stream:
        header = stream.read(16384).split(b"\n\n", 1)[0].decode("utf-8")
    assert "dimension: 4" in header and "sizes: 5 " in header
    print("ALTERNATIVE_NATIVE_STORAGE " + repr(header), flush=True)
    print("ALTERNATIVE_FINAL_NATIVE_REOPEN_OK", flush=True)
    slicer.app.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        slicer.app.exit(1)
