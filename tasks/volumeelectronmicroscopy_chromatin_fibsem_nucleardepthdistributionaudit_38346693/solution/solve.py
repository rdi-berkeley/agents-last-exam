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
    labels = np.load(Path(os.environ['VEM_ORACLE_DIR']) / 'assets/reference_labels.npy', allow_pickle=False)
    export_candidate(workspace, labels, [
        'Imported the supplied expert chromatin masks on the original image lattice.',
        'Retained the fixed NuclearDomain and unclassified material; computed observed-domain physical depths.',
        'Exported editable native and exchange masks with candidate-derived measurements using 3D Slicer.'
    ])
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
