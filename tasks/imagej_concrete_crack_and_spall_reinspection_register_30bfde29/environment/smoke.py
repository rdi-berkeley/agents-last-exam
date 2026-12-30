from pathlib import Path
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, "/case/tools")
from probability import LocalRunner

for photo in sorted(Path("/case/photos").glob("P*.jpg")):
    with Image.open(photo) as image:
        image.load()
        print(photo.name, image.size, flush=True)
runner = LocalRunner(Path("/case/tools/model/resnet34_seed42.onnx"))
runner.setInput(np.zeros((1, 3, 378, 672), dtype=np.float32))
result = runner.forward()
assert result.shape == (1, 1, 378, 672) and np.isfinite(result).all()
print("Image and optional model smoke checks passed", flush=True)
