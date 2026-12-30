import sys
from pathlib import Path

import slicer

sys.path.insert(0, '/home/user/workspace/helper')
from census_core import SHAPE, read_labels_nii
from CensusSlicer import export_from_array

try:
    labels = read_labels_nii(Path(__file__).parent / 'assets' / 'reference_labels.nii.gz', SHAPE)
    export_from_array('/home/user/workspace', labels, [
        'Imported the supplied authoritative instance groups for the exact native crop.',
        'Mapped the supplied type-qualified codes to editable binary segments without changing their support.',
        'Calculated class and per-instance measurements from the original stored intensities; retained crop-face observations.',
        'Exported editable Slicer segments, the native labelmap, and matching scene tables without resampling.'
    ])
except Exception:
    import traceback
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
