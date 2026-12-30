import hashlib
import json
from pathlib import Path

import numpy as np
import slicer


def main():
    output = Path('/home/user/output')
    slicer.util.loadScene('/home/user/input/start.mrb')
    volume = slicer.util.getNode('CT')
    labels_node = slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    labels = slicer.util.arrayFromVolume(labels_node).copy()
    slicer.mrmlScene.RemoveNode(labels_node)
    final = slicer.mrmlScene.AddNewNodeByClass('vtkMRMLSegmentationNode', 'FinalSegmentation')
    final.CreateDefaultDisplayNodes()
    final.SetReferenceImageGeometryParameterFromVolumeNode(volume)
    for label, name in enumerate(('stomach', 'small_bowel', 'colon'), 1):
        final.GetSegmentation().AddEmptySegment(name, name)
        slicer.util.updateSegmentBinaryLabelmapFromArray((labels == label).astype(np.uint8), final, name, volume)
    final.CreateClosedSurfaceRepresentation()
    if not slicer.util.saveNode(final, str(output / 'final.seg.nrrd'), {'useCompression': 0}):
        raise RuntimeError('Cannot save editable segmentation')
    if not slicer.util.saveScene(str(output / 'scene.mrb')):
        raise RuntimeError('Cannot save editable scene')
    with open('/home/user/input/ct.nii.gz', 'rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    provenance = {'task_id': 'MEDSEG-QC-045', 'software': '3D Slicer',
                  'software_version': slicer.app.applicationVersion, 'ct_sha256': digest,
                  'method': 'Assembled the supplied protected published labels on the original CT grid in Linux Slicer; exported the editable scene and segmentation.'}
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    slicer.mrmlScene.Clear(0)
    slicer.util.loadScene(str(output / 'scene.mrb'))
    slicer.util.getNode('FinalSegmentation')
    if not slicer.util.loadSegmentation(str(output / 'final.seg.nrrd')):
        raise RuntimeError('Standalone reopen failed')


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
