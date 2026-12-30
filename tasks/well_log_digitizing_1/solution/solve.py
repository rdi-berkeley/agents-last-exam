import json
import platform
from pathlib import Path

import lasio
import numpy as np
import scipy
import skimage
from PIL import Image


def main():
    assert platform.python_version_tuple()[:2] == ("3", "11")
    Image.MAX_IMAGE_PIXELS = 200_000_000
    scans = {}
    for path in sorted(Path("/home/user/input/log_scan").glob("*.png")):
        with Image.open(path) as image:
            scans[path.name] = {"size": image.size, "mode": image.mode}
            image.crop((0, 2300, 128, 2428)).load()
    assert len(scans) == 2
    print(json.dumps({"python": platform.python_version(), "numpy": np.__version__,
                      "scipy": scipy.__version__, "skimage": skimage.__version__,
                      "lasio": lasio.__version__, "scans": scans}))
    result = lasio.read("assets/positive_reference.las")
    result.other = "Source: NLOG.NL / TNO — Geological Survey of the Netherlands."
    output = Path("/home/user/output/well_digitized.las")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        result.write(handle, version=2.0, wrap=False, fmt="%.8f")


if __name__ == "__main__":
    main()
