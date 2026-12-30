import os
import sys
import traceback
from pathlib import Path

import numpy as np
import slicer

workspace = Path('/home/user/workspace')
sys.path.insert(0, str(workspace))
from ExportV2 import export_candidate

try:
    slicer.app.temporaryPath = os.environ['TMPDIR']
    labels = np.load(Path(os.environ['VEM_ORACLE_DIR']) / 'assets/reference_labels.npy', allow_pickle=False)
    export_candidate(workspace, labels, [
        'Used the supplied expert organelle segmentation on the unresampled native crop.',
        'Exported editable native segments and recomputed six-neighbor crop-aware proximity and morphometry.'
    ])
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
