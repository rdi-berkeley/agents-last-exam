import os
from pathlib import Path
import sys
import traceback

import numpy as np
import slicer

workspace = Path('/home/user/workspace')
sys.path.insert(0, str(workspace / 'helper'))
from ExportVEM import export_candidate

try:
    labels = np.load(os.environ['VEM_ORACLE_LABELS'], allow_pickle=False)
    export_candidate(workspace, labels, [
        'Imported the frozen expert within-crop instance masks without changing voxels.',
        'Exported editable Slicer representations and recomputed visible-mask census statistics.'
    ])
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
