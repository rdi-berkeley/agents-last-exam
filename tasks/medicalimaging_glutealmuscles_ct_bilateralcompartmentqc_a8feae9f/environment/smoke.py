from pathlib import Path
import shutil
import tempfile
import traceback

import qt
import slicer


try:
    workspace = Path(tempfile.mkdtemp(prefix='slicer-save-smoke-', dir=slicer.app.temporaryPath))
    widget = qt.QWidget()
    widget.setAttribute(qt.Qt.WA_DontShowOnScreen, True)
    manager = slicer.qSlicerLayoutManager(widget)
    manager.setMRMLScene(slicer.mrmlScene)
    slicer.app.setLayoutManager(manager)
    manager.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
    if not slicer.util.loadScene('/home/user/input/start.mrb'):
        raise RuntimeError('Public starting scene failed to open')
    if not slicer.util.saveScene(str(workspace / 'probe.mrb')):
        raise RuntimeError('Ordinary user cannot save a self-contained project')
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene(str(workspace / 'probe.mrb')):
        raise RuntimeError('Saved starting scene failed to reopen')
    if slicer.util.getNode('InitialSegmentation').GetSegmentation().GetNumberOfSegments() != 4:
        raise RuntimeError('Starting segments did not survive the native round trip')
    slicer.mrmlScene.Clear(0)
    shutil.rmtree(workspace)
    print('SLICER_IMAGE_READY_NATIVE_SAVE_REOPEN', slicer.app.applicationVersion)
    slicer.app.exit(0)
except BaseException:
    traceback.print_exc()
    slicer.app.exit(1)
