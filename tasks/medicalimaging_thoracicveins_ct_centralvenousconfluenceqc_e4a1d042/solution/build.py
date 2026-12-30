import json
from pathlib import Path

import numpy as np
import slicer
import vtk


def build():
    output = Path('/home/user/output')
    assert slicer.util.loadScene('/home/user/input/start.mrb')
    volume = slicer.util.getNode('CT')
    label = slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    labels = slicer.util.arrayFromVolume(label).copy()
    slicer.mrmlScene.RemoveNode(label)
    final = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'FinalSegmentation')
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    names = ['brachiocephalic_vein_left', 'brachiocephalic_vein_right', 'superior_vena_cava']
    colors = [(0.25, 0.78, 0.98), (1.0, 0.48, 0.2), (0.72, 0.55, 0.95)]
    for index, name in enumerate(names, 1):
        final.GetSegmentation().AddEmptySegment(name, name, colors[index - 1])
        slicer.util.updateSegmentBinaryLabelmapFromArray(
            (labels == index).astype(np.uint8), final, name, volume)
    final.CreateClosedSurfaceRepresentation()
    markups = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLMarkupsFiducialNode', 'VenousJunctions')
    report = json.loads((output / 'venous_qc.json').read_text())
    for name in ['LeftBCV_SVC', 'RightBCV_SVC']:
        center = report['junctions'][name]['centroid_ras_mm']
        if center is not None:
            markups.AddControlPointWorld(vtk.vtkVector3d(*(center[axis] for axis in 'RAS')), name)
    assert slicer.util.saveNode(final, str(output / 'final.seg.nrrd'))
    assert slicer.util.saveScene(str(output / 'scene.mrb'))
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadScene(str(output / 'scene.mrb'))
    assert slicer.util.loadSegmentation(str(output / 'final.seg.nrrd'))


try:
    build()
except Exception:
    import traceback
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
