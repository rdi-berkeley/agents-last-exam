import hashlib
import json
import os
from pathlib import Path
import platform
import sys

import numpy as np
import scipy
import skimage
import slicer

sys.path.insert(0, '/home/user/workspace/helper')
from AccessSlicer import grid
from access_core import PARENT_NAME, RAW_NAME, SEGMENTS, START_NAME


def probe(destination):
    if os.geteuid() == 0:
        raise RuntimeError('Runtime probe must exercise the ordinary user environment')
    slicer.mrmlScene.Clear(0)
    if not slicer.util.loadScene('/home/user/workspace/input/starter_scene.mrb'):
        raise RuntimeError('Original starter does not open')
    for name in (RAW_NAME, PARENT_NAME):
        grid(slicer.util.getNode(name))
    template = slicer.util.getNode(START_NAME).GetSegmentation()
    if template.GetNumberOfSegments() != 3:
        raise RuntimeError('Original template has wrong segment count')
    for position, name in enumerate(SEGMENTS):
        if template.GetNthSegmentID(position) != name:
            raise RuntimeError('Original template has wrong segment identity')
    identity = {
        'name': '3D Slicer',
        'version': str(slicer.app.applicationVersion),
        'revision': str(slicer.app.repositoryRevision),
        'python': platform.python_version(),
        'os': platform.system(),
        'architecture': platform.machine(),
        'numpy': np.__version__,
        'scipy': scipy.__version__,
        'scikit_image': skimage.__version__,
    }
    Path(destination).write_text(json.dumps(identity, indent=2) + '\n')
    print(json.dumps(identity), flush=True)


try:
    probe(os.environ['VEM_RUNTIME_REPORT'])
except Exception:
    import traceback
    traceback.print_exc()
    slicer.util.exit(1)
else:
    slicer.util.exit(0)
