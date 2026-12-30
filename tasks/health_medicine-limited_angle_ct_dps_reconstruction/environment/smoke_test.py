"""Build check: the runtime imports at the pinned versions, the checkpoint loads strictly with
model_card.md's configuration, and LEAP projects and backprojects with geometry.json's convention.

usage: python smoke_test.py <task base directory>
"""

import json
import sys
import time
from pathlib import Path

import diffusers
import numpy as np
import torch
from diffusers import UNet2DModel
from leapctype import tomographicModels

base = Path(sys.argv[1])
assert torch.__version__.startswith("2.11.0"), torch.__version__
assert diffusers.__version__ == "0.37.1", diffusers.__version__
assert np.__version__ == "1.26.4", np.__version__
import matplotlib  # noqa: E402

assert matplotlib.__version__ == "3.10.8", matplotlib.__version__
import matplotlib.pyplot  # noqa: E402,F401

model = UNet2DModel(
    sample_size=512, in_channels=1, out_channels=1, layers_per_block=1,
    block_out_channels=(16, 32, 64, 128, 256, 512, 512),
    down_block_types=("DownBlock2D",) * 7, up_block_types=("UpBlock2D",) * 7, norm_num_groups=1,
)
model.load_state_dict(torch.load(base / "input/ddpm_CT.pth", map_location="cpu"), strict=True)

geo = json.loads((base / "input/geometry.json").read_text())
scenario = geo["per_scenario"]["limited_angle"]
assert scenario["poisson_noise"] is True and scenario["i0"] == 1e6
sinogram = np.load(base / "input/sinogram.npy")
assert sinogram.shape == (720, 1024) and sinogram.dtype == np.float32

ct = tomographicModels()
ct.set_fanbeam(720, 1, 1024, 0.8, 1.0, 0.0, 511.5, (-0.125 * np.arange(720)).astype(np.float32), 800.0, 1200.0)
ct.set_volume(512, 512, 1, 0.8, 0.8)
f = ct.allocate_volume()
g = np.ascontiguousarray(sinogram[:, None, :])
start = time.time()
ct.backproject(g, f)
p = ct.allocate_projections()
ct.project(p, f)
assert np.isfinite(p).all() and float(np.abs(p).max()) > 0
print(f"smoke test passed: torch {torch.__version__}, numpy {np.__version__}, "
      f"LEAP backprojection + projection {time.time() - start:.2f} s")
