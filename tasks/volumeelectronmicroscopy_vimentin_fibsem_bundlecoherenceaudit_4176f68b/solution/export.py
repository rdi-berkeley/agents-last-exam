import os
from pathlib import Path
import sys
import traceback
import numpy as np
import slicer

try:
    sys.path.insert(0, "/home/user/workspace/helper")
    from VifSlicer import export_from_array
    stage = Path(os.environ["VIF_ORACLE_STAGE"])
    labels = np.load(stage / "assets/reference_labels.npy", allow_pickle=False)
    export_from_array("/home/user/workspace", labels, [
        "Observed native-grid VIF portion masks preserve separate identities within the cropped observation.",
        "The generic Lee-thinning principal paths and weighted observed-neighborhood audit use the specified native coordinate convention.",
        "No molecular purity, physical crosslink, polarity, or outside-window continuation is inferred.",
    ])
except Exception:
    traceback.print_exc()
    slicer.app.exit(1)
else:
    slicer.app.exit(0)
