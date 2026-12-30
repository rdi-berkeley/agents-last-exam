import json
import platform
from pathlib import Path
import sys
import numpy
import scipy
import skimage
import slicer

software = {
    "name": "3D Slicer", "version": str(slicer.app.applicationVersion),
    "revision": str(slicer.app.repositoryRevision),
    "python": ".".join(map(str, sys.version_info[:3])),
    "os": platform.system(), "architecture": platform.machine(),
    "numpy": numpy.__version__, "scipy": scipy.__version__, "scikit_image": skimage.__version__,
}
assert software["version"] == "5.12.4"
assert software["numpy"] == "2.4.6"
assert software["scipy"] == "1.17.1"
assert software["scikit_image"] == "0.25.2"
Path("/home/user/workspace/ENVIRONMENT.json").write_text(json.dumps(software, indent=2) + "\n")
slicer.app.exit(0)
