import gzip
import os
from pathlib import Path
import sys
import traceback

import numpy as np
import slicer

sys.path.insert(0, '/home/user/workspace/helper')
from AccessSlicer import export_from_array

try:
    with gzip.open(os.environ['VEM_ORACLE_LABELS'], 'rb') as stream:
        labels = np.load(stream, allow_pickle=False)
    export_from_array(Path('/home/user/workspace'), labels, [
        'Imported the supplied publisher-derived native code1/2/3 annotation arrays without changing their voxels.',
        'Created binary editable segments in 3D Slicer on the unchanged 2 nm lattice; computed six-face observed access and Float32 lattice detours using the provided geometry definitions and exporter.',
    ])
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene('/home/user/workspace/output/scene.mrb'):
        raise RuntimeError('Freshly exported native scene did not reopen')
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
