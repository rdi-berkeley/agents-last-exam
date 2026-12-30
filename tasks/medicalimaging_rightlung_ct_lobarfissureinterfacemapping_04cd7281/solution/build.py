import os
from pathlib import Path
import sys
import traceback

import numpy as np
import slicer
import vtk
from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

sys.path.insert(0, os.environ['ORACLE_STAGE'])
from interface_geometry import INTERFACES, shared_faces, quads_in_world


def build():
    workspace = Path('/home/user/workspace')
    output = workspace / 'output'
    slicer.app.temporaryPath = str(workspace / 'work')
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(workspace / 'work'))
    assert slicer.util.loadScene(str(workspace / 'input/start.mrb'))
    volume = slicer.util.getNode('CT')
    volume.GetDisplayNode().AutoWindowLevelOff()
    volume.GetDisplayNode().SetWindowLevel(1450, -625)
    label = slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    labels = slicer.util.arrayFromVolume(label).copy()
    slicer.mrmlScene.RemoveNode(label)
    segmentation = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'FinalSegmentation')
    segmentation.CreateDefaultDisplayNodes()
    segmentation.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    names = ['lung_upper_lobe_right', 'lung_middle_lobe_right', 'lung_lower_lobe_right']
    colors = [(0.25, 0.78, 0.98), (1.0, 0.48, 0.2), (0.72, 0.55, 0.95)]
    for code, (name, color) in enumerate(zip(names, colors), 1):
        segmentation.GetSegmentation().AddEmptySegment(name, name, color)
        slicer.util.updateSegmentBinaryLabelmapFromArray((labels == code).astype(np.uint8), segmentation, name, volume)
    segmentation.CreateClosedSurfaceRepresentation()
    table = slicer.util.loadTable(str(output / 'measurements.csv'))
    table.SetName('Measurements')
    transform = vtk.vtkMatrix4x4()
    volume.GetIJKToRASMatrix(transform)
    affine = np.array([[transform.GetElement(row, column) for column in range(4)] for row in range(4)])
    for name, faces in shared_faces(labels.transpose(2, 1, 0)).items():
        quads = quads_in_world(faces, affine)
        points = vtk.vtkPoints()
        points.SetData(numpy_to_vtk(quads.reshape(-1, 3), deep=True))
        cells = vtk.vtkCellArray()
        cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 4 * len(quads) + 1, 4, dtype=np.int64), deep=True),
                      numpy_to_vtkIdTypeArray(np.arange(4 * len(quads), dtype=np.int64), deep=True))
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetPolys(cells)
        model = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLModelNode', INTERFACES[name]['node'])
        model.SetAndObservePolyData(poly)
        model.CreateDefaultDisplayNodes()
        model.GetDisplayNode().SetColor(*((1.0, 0.8, 0.14) if name == 'horizontal' else (0.93, 0.18, 0.86)))
    assert slicer.util.saveNode(segmentation, str(output / 'final.seg.nrrd'))
    assert slicer.util.saveScene(str(output / 'scene.mrb'))


try:
    build()
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
