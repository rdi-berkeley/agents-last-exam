"""Build check, run offline as the agent: the runtime imports at the pinned versions, the console
scripts are on PATH, the Cellpose weights in the default model directory are the expected files,
starfish's MERFISH recipe decodes a crop of the inputs, and Cellpose nuclei (automatic diameter,
size model included) and cyto3 run from that directory without a download; every entry of the task
directory has one modification time.

usage: python smoke_test.py <task base directory>
"""

import hashlib
import os
import shutil
import sys
import time
from pathlib import Path

import cellpose
import numpy as np
import pandas as pd
import skimage
import starfish
import tifffile
import torch
from cellpose import models
from starfish import Experiment
from starfish.image import Filter
from starfish.spots import DetectPixels
from starfish.types import Axes, Features, Levels

base = Path(sys.argv[1])
start = time.time()

assert starfish.__version__ == "0.3.4", starfish.__version__
assert torch.__version__ == "2.3.1+cpu", torch.__version__
assert not torch.cuda.is_available()
assert np.__version__ == "1.26.4", np.__version__
assert pd.__version__ == "2.2.3", pd.__version__
assert skimage.__version__ == "0.23.2", skimage.__version__
assert tifffile.__version__ == "2024.4.24", tifffile.__version__
from importlib.metadata import version  # noqa: E402

assert version("cellpose") == "3.1.1", version("cellpose")
assert torch.get_num_threads() == 4, torch.get_num_threads()
for program in ("python", "python3", "pip", "cellpose", "starfish", "tifffile"):
    assert shutil.which(program), f"{program} is not on PATH"

expected = {
    "nucleitorch_0": "89ca45e4a45048d5010d29621466b1274b91b3dcb9714dce9f9e90a9a8671303",
    "size_nucleitorch_0.npy": "a79107c9f284b569dd65f3a7363014d613a3403241c062822f07b6f026b4d3ef",
    "cyto3": "2dc3087a8abd7da46d1ab0ddd5824639933cc3ff63b382af3fa1939a392db93c",
    "size_cyto3.npy": "87f91feb48019b4dfb0400e7bbb89aca5873368686815aa7b4431c0faee97fc5",
}
assert "CELLPOSE_LOCAL_MODELS_PATH" not in os.environ
assert models.MODEL_DIR == Path.home() / ".cellpose" / "models", models.MODEL_DIR
for name, digest in expected.items():
    actual = hashlib.sha256((models.MODEL_DIR / name).read_bytes()).hexdigest()
    assert actual == digest, f"{name}: {actual}"

# starfish's MERFISH notebook recipe on a 256 x 256 crop
experiment = Experiment.from_json(str(base / "input/experiment.json"))
stack = experiment.fov().get_image("primary", x=slice(800, 1056), y=slice(800, 1056))
assert stack.xarray.shape == (8, 2, 1, 256, 256), stack.xarray.shape
stack = Filter.GaussianHighPass(sigma=3).run(stack, in_place=False, verbose=False)
stack = Filter.DeconvolvePSF(num_iter=15, sigma=2, level_method=Levels.SCALE_SATURATED_BY_CHUNK).run(
    stack, in_place=False, verbose=False)
stack = Filter.GaussianLowPass(sigma=1).run(stack, in_place=False, verbose=False)
scale = {(t[Axes.ROUND], t[Axes.CH]): t["scale_factor"] for t in experiment.extras["scale_factors"]}
for selector in stack._iter_axes():
    data = stack.get_slice(selector)[0]
    stack.set_slice(selector, data / scale[selector[Axes.ROUND.value], selector[Axes.CH.value]], [Axes.ZPLANE])
decoder = DetectPixels.PixelSpotDecoder(
    codebook=experiment.codebook, metric="euclidean", norm_order=2, distance_threshold=0.5176,
    magnitude_threshold=1.77e-5, min_area=2, max_area=np.inf)
spots, _ = decoder.run(stack)
passing = spots.loc[spots[Features.PASSES_THRESHOLDS]]
assert len(passing) > 50, len(passing)

# Cellpose from the default model directory: nuclei with the size model, then cyto3
dapi = tifffile.imread(base / "input/nuclei-fov_000-Z0-H0-C0.tiff")
assert dapi.shape == (2048, 2048), dapi.shape
crop = dapi[512:1536, 512:1536]
masks, _, _, diameters = models.Cellpose(gpu=False, model_type="nuclei").eval(crop, diameter=None, channels=[0, 0])
assert masks.max() >= 3, masks.max()
cyto3, _, _ = models.CellposeModel(gpu=False, model_type="cyto3").eval(crop[::4, ::4], diameter=40, channels=[0, 0])

mtimes = {os.lstat(p).st_mtime for p in [base, *base.rglob("*")]}
assert mtimes == {1793059200.0}, f"task directory entries have {len(mtimes)} different mtimes"
print(f"smoke test passed: starfish {starfish.__version__}, cellpose {version('cellpose')}, torch {torch.__version__}; "
      f"{len(passing)} spots on the crop, {int(masks.max())} nuclei (diameter {float(np.atleast_1d(diameters)[0]):.1f}), "
      f"{time.time() - start:.0f} s")
