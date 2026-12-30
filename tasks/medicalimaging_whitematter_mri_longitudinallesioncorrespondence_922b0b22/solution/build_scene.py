import csv
import json
import os
from pathlib import Path
import shutil
import traceback

import numpy as np
import slicer
import vtk


def main():
    stage = Path(os.environ['ORACLE_STAGE_DIR'])
    reference = stage / 'assets/reference'
    workspace = Path('/home/user/workspace')
    output = workspace / 'output'
    output.mkdir(exist_ok=True)
    slicer.app.temporaryPath = str(workspace / 'work')
    slicer.mrmlScene.GetCacheManager().SetRemoteCacheDirectory(str(workspace / 'work'))
    assert slicer.util.loadScene(str(workspace / 'input/start.mrb'))
    for name, filename in (('BaselineFLAIR', 'baseline_flair.nii.gz'), ('BaselineT1', 'baseline_t1.nii.gz'),
                           ('BaselineT2', 'baseline_t2.nii.gz'), ('FollowupFLAIR', 'followup_flair.nii.gz'),
                           ('FollowupT1', 'followup_t1.nii.gz'), ('FollowupT2', 'followup_t2.nii.gz')):
        volume = slicer.util.getNode(name)
        storage = volume.GetStorageNode()
        storage.SetForceRightHandedIJKCoordinateSystem(False)
        storage.SetFileName(str(workspace / 'input' / filename))
        assert storage.ReadData(volume)
    baseline = slicer.util.getNode('BaselineFLAIR')
    slicer.util.getNode('InitialSegmentation').SetReferenceImageGeometryParameterFromVolumeNode(baseline)
    label_node = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLLabelMapVolumeNode')
    label_storage = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLVolumeArchetypeStorageNode')
    label_storage.SetForceRightHandedIJKCoordinateSystem(False)
    label_storage.SetFileName(str(output / 'final_labels.nii.gz'))
    label_node.SetAndObserveStorageNodeID(label_storage.GetID())
    assert label_storage.ReadData(label_node)
    label_data = slicer.util.arrayFromVolume(label_node).copy()
    final = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'FinalSegmentation')
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(baseline)
    for code, name, color in ((1, 'BaselineOnlyVoxel', (0.2, 0.6, 1.0)),
                              (2, 'SharedVoxel', (0.9, 0.8, 0.2)),
                              (3, 'FollowupOnlyVoxel', (1.0, 0.3, 0.2))):
        final.GetSegmentation().AddEmptySegment(name, name, color)
        slicer.util.updateSegmentBinaryLabelmapFromArray((label_data == code).astype(np.uint8), final, name, baseline)
    final.CreateClosedSurfaceRepresentation()
    assert slicer.util.saveNode(final, str(output / 'final.seg.nrrd'))
    slicer.mrmlScene.RemoveNode(label_node)
    for filename in ('measurements.csv', 'lesion_correspondence.csv', 'qc_report.json', 'provenance.json'):
        shutil.copyfile(reference / filename, output / filename)
    provenance = json.loads((output / 'provenance.json').read_text())
    provenance['method'] = 'Replayed the supplied protected visit-union mask; rebuilt and reopened editable artifacts in Linux 3D Slicer.'
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    for filename, name in (('measurements.csv', 'Measurements'), ('lesion_correspondence.csv', 'Correspondence')):
        with (output / filename).open(newline='', encoding='utf-8-sig') as stream:
            rows = list(csv.reader(stream))
        table = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLTableNode', name)
        for column_index, column_name in enumerate(rows[0]):
            column = vtk.vtkStringArray()
            column.SetName(column_name)
            for row in rows[1:]:
                column.InsertNextValue(row[column_index])
            table.AddColumn(column)
    if slicer.app.layoutManager() is not None:
        slicer.util.setSliceViewerLayers(background=baseline)
        slicer.util.resetThreeDViews()
    assert slicer.util.saveScene(str(output / 'scene.mrb'))
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadScene(str(output / 'scene.mrb'))
    assert slicer.util.loadSegmentation(str(output / 'final.seg.nrrd'))
    assert slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    slicer.app.exit(0)


try:
    main()
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
