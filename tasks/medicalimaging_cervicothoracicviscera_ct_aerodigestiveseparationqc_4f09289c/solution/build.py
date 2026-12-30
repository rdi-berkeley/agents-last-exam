import os
from pathlib import Path
import shutil
import traceback

import numpy as np
import slicer


def build():
    root = Path(os.environ['ORACLE_ROOT'])
    output = Path('/home/user/output')
    reference = root / 'assets/reference'
    shutil.copyfile(reference / 'final_labels.nii.gz', output / 'final_labels.nii.gz')
    slicer.app.temporaryPath = os.environ['TMPDIR']
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(os.environ['TMPDIR'])
    assert slicer.app.applicationVersion == '5.12.4'
    assert slicer.util.loadScene('/home/user/input/start.mrb')
    volume = slicer.util.getNode('CT')
    initial = slicer.util.getNode('InitialSegmentation')
    assert initial.GetSegmentation().GetNumberOfSegments() == 3
    label_node = slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    labels = slicer.util.arrayFromVolume(label_node).copy()
    slicer.mrmlScene.RemoveNode(label_node)
    final = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'FinalSegmentation')
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for value, name in enumerate(('thyroid_gland', 'trachea', 'esophagus'), 1):
        original_segment = initial.GetSegmentation().GetSegment(name)
        final.GetSegmentation().AddEmptySegment(name, name, original_segment.GetColor())
        slicer.util.updateSegmentBinaryLabelmapFromArray(
            (labels == value).astype(np.uint8), final, name, volume)
    final.CreateClosedSurfaceRepresentation()
    assert slicer.util.saveNode(final, str(output / 'final.seg.nrrd'), {'useCompression': 0})
    assert slicer.util.saveScene(str(output / 'scene.mrb'))
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadScene(str(output / 'scene.mrb'))
    assert slicer.util.getNode('FinalSegmentation').GetSegmentation().GetNumberOfSegments() == 3
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadSegmentation(str(output / 'final.seg.nrrd'))


try:
    build()
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
