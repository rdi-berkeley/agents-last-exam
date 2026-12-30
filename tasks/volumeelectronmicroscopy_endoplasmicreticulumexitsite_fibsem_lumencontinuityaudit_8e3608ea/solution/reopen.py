from pathlib import Path
import sys
import traceback

import numpy as np
import slicer

workspace = Path('/home/user/workspace')
sys.path.insert(0, str(workspace / 'helper'))
from vem_core import read_labels_nii, SHAPE_ZYX

try:
    assert slicer.app.applicationVersion == '5.12.4'
    assert str(slicer.app.repositoryRevision) == '4e21c19'
    assert '.'.join(map(str, sys.version_info[:3])) == '3.12.10'
    output = workspace / 'output'
    expected = read_labels_nii(output / 'final_labels.nii.gz', SHAPE_ZYX)
    slicer.mrmlScene.Clear(0)
    assert slicer.util.loadScene(str(output / 'scene.mrb'))
    volume = slicer.util.getNode('Cell FIB-SEM')
    segment = slicer.util.getNode('ExitSiteCompartments')
    for code, name in ((1, 'ExitSiteLumen'), (2, 'ExitSiteMembrane')):
        assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(segment, name, volume) != 0, expected == code)
    slicer.mrmlScene.Clear(0)
    volume = slicer.util.loadVolume(str(workspace / 'input/em_crop.nrrd'))
    segment = slicer.util.loadSegmentation(str(output / 'final.seg.nrrd'))
    for code, name in ((1, 'ExitSiteLumen'), (2, 'ExitSiteMembrane')):
        assert np.array_equal(slicer.util.arrayFromSegmentBinaryLabelmap(segment, name, volume) != 0, expected == code)
    loaded = slicer.util.loadLabelVolume(str(output / 'final_labels.nii.gz'))
    assert np.array_equal(slicer.util.arrayFromVolume(loaded), expected)
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
