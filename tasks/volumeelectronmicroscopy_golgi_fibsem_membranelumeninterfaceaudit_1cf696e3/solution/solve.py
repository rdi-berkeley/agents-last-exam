import sys
import traceback
from pathlib import Path

import numpy as np
import slicer

try:
    workspace = Path('/home/user/workspace')
    sys.path.insert(0, str(workspace / 'helper'))
    from ExportVEM import export_candidate

    labels = np.load(Path(__file__).parent / 'assets/reference_labels.npy', allow_pickle=False)
    export_candidate(workspace, labels, [
        'Imported the supplied reference compartment masks on the original lattice without resampling.',
        'Exported editable Slicer segments and computed the directed voxel-face audit and mask measurements.'
    ])
    if not slicer.util.loadScene(str(workspace / 'output/scene.mrb')):
        raise RuntimeError('Cannot reopen oracle scene')
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
