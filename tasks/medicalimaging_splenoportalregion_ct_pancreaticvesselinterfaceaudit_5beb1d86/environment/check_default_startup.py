import json
import os
import pwd
import tempfile
import traceback
from pathlib import Path

import numpy as np
import qt
import slicer


def check():
    assert os.geteuid() == pwd.getpwnam("user").pw_uid != 0
    assert Path.home() == Path("/home/user")
    assert slicer.app.applicationVersion == "5.12.4"
    settings = slicer.app.userSettings()
    cache = Path(slicer.mrmlScene.GetCacheManager().GetRemoteCacheDirectory())
    configuration = Path(settings.fileName())
    assert cache.is_relative_to(Path.home() / ".cache"), str(cache)
    assert configuration.is_relative_to(Path.home() / ".config"), str(configuration)
    for directory in (cache, configuration.parent, Path(slicer.app.temporaryPath)):
        with tempfile.TemporaryDirectory(dir=directory):
            pass
    settings.sync()
    assert settings.status() == qt.QSettings.NoError
    widget = qt.QWidget()
    widget.setAttribute(qt.Qt.WA_DontShowOnScreen, True)
    manager = slicer.qSlicerLayoutManager(widget)
    manager.setMRMLScene(slicer.mrmlScene)
    slicer.app.setLayoutManager(manager)
    manager.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
    assert slicer.util.loadScene("/home/user/input/start.mrb")
    original = slicer.util.arrayFromVolume(slicer.util.getNode("CT")).copy()
    with tempfile.TemporaryDirectory(prefix="default-startup-", dir="/home/user/work") as directory:
        scene = str(Path(directory) / "reopened.mrb")
        segmentation = str(Path(directory) / "reopened.seg.nrrd")
        assert slicer.util.saveNode(slicer.util.getNode("InitialSegmentation"), segmentation)
        assert slicer.util.saveScene(scene)
        slicer.mrmlScene.Clear(0)
        assert slicer.util.loadScene(scene)
        assert np.array_equal(original, slicer.util.arrayFromVolume(slicer.util.getNode("CT")))
        assert slicer.util.loadSegmentation(segmentation) is not None
        slicer.mrmlScene.Clear(0)
    result = {"uid": os.geteuid(), "cache": str(cache), "configuration": str(configuration),
              "temporary_path": slicer.app.temporaryPath, "settings_status": int(settings.status()),
              "default_open_save_reopen": True, "ct_preserved": True, "standalone_reopened": True}
    Path("/home/user/work/slicer-default-startup.json").write_text(json.dumps(result, indent=2))
    print("DEFAULT_STARTUP_CHECK " + json.dumps(result), flush=True)


try:
    check()
    slicer.app.exit(0)
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
