import gzip
from pathlib import Path
import zipfile

import numpy as np
import qt
import slicer
import vtk


def uncompressed_nrrd(data):
    header, separator, payload = data.partition(b'\n\n')
    if separator and b'encoding: gzip' in header:
        return header.replace(b'encoding: gzip', b'encoding: raw') + separator + gzip.decompress(payload)
    return data


def large_serialization(output):
    standalone = output / 'final.seg.nrrd'
    standalone.write_bytes(uncompressed_nrrd(standalone.read_bytes()))
    workspace = Path('/home/user/oracle-work')
    workspace.mkdir(exist_ok=True)
    rewritten = workspace / 'uncompressed.mrb'
    with zipfile.ZipFile(output / 'scene.mrb') as original, zipfile.ZipFile(rewritten, 'w') as archive:
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename.endswith('.nrrd'):
                data = uncompressed_nrrd(data)
            entry.compress_type = zipfile.ZIP_STORED
            archive.writestr(entry, data)
    rewritten.replace(output / 'scene.mrb')


def main():
    output = Path('/home/user/output')
    widget = qt.QWidget()
    widget.setAttribute(qt.Qt.WA_DontShowOnScreen, True)
    manager = slicer.qSlicerLayoutManager(widget)
    manager.setMRMLScene(slicer.mrmlScene)
    slicer.app.setLayoutManager(manager)
    manager.setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
    volume = slicer.util.loadVolume('/home/user/input/ct.nii.gz', {'name': 'CT'})
    labels = slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    mask = slicer.util.arrayFromVolume(labels).copy()
    slicer.mrmlScene.RemoveNode(labels)
    names = ['gluteus_medius_left', 'gluteus_medius_right',
             'gluteus_minimus_left', 'gluteus_minimus_right']
    colors = [(0.25, 0.78, 0.98), (1., 0.48, 0.2),
              (0.72, 0.55, 0.95), (0.4, 0.86, 0.42)]
    for title in ['InitialSegmentation', 'FinalSegmentation']:
        node = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', title)
        node.CreateDefaultDisplayNodes()
        node.SetReferenceImageGeometryParameterFromVolumeNode(volume)
        for value, (name, color) in enumerate(zip(names, colors), 1):
            node.GetSegmentation().AddEmptySegment(name, name, color)
            if title == 'FinalSegmentation':
                slicer.util.updateSegmentBinaryLabelmapFromArray(
                    (mask == value).astype(np.uint8), node, name, volume)
        if title == 'FinalSegmentation':
            node.CreateClosedSurfaceRepresentation()
            if not slicer.util.saveNode(node, str(output / 'final.seg.nrrd')):
                raise RuntimeError('Could not save editable segmentation')
    volume.GetDisplayNode().AutoWindowLevelOff()
    volume.GetDisplayNode().SetWindowLevel(350, 50)
    slicer.util.setSliceViewerLayers(background=volume)
    slicer.util.resetThreeDViews()
    if not slicer.util.saveScene(str(output / 'scene.mrb')):
        raise RuntimeError('Could not save scene')
    large_serialization(output)
    slicer.app.exit(0)


try:
    main()
except BaseException:
    import traceback
    traceback.print_exc()
    slicer.app.exit(1)
