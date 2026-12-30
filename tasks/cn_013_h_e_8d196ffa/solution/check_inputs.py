import csv
import json
import os
from pathlib import Path

import matplotlib
import numpy
import pandas
import scipy
import sklearn
from PIL import Image


def main():
    root = Path("/home/user/task/input")
    assert os.access("/home/user/.config/matplotlib", os.W_OK)
    assert os.access("/home/user/.cache/matplotlib", os.W_OK)
    decoded = 0
    for split in ("target", "calibration"):
        with (root / split / "images.csv").open(newline="") as stream:
            for row in csv.DictReader(stream):
                with Image.open(root / split / "images" / (row["image_id"] + ".png")) as image:
                    image.load()
                    assert image.mode == "RGB"
                    assert image.size == (int(row["width_px"]), int(row["height_px"]))
                    decoded += 1
    assert decoded == 81
    print(json.dumps({"decoded_RGB_images": decoded, "writable_matplotlib_directories": True, "imports": {
        "numpy": numpy.__version__, "scipy": scipy.__version__, "pandas": pandas.__version__,
        "sklearn": sklearn.__version__, "matplotlib": matplotlib.__version__,
    }}))


if __name__ == "__main__":
    main()
