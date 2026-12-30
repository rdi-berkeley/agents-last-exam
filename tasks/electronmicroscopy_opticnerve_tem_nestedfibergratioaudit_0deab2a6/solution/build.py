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
    labels = np.load(Path(os.environ['ORACLE_STAGE']) / 'assets/reference_labels.npy', allow_pickle=False)
    export_candidate(workspace, labels, [
        'Reconstructed paired axon, inner-tongue and compact-myelin compartments on the original calibrated plane.',
        'Kept complete eligible fiber profiles with distinct identities and computed area-equivalent morphometry.',
        'Calculated axon-centered sector counts from the exclusive role masks and retained editable native segments.',
    ])
except Exception:
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
