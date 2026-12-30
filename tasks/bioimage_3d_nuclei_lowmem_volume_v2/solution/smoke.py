import importlib.metadata
import json
import sys
from pathlib import Path

import numpy as np
import tifffile
import torch
from cellpose import models


def main():
    assert sys.version_info[:2] == (3, 12)
    assert torch.version.cuda is None
    versions = {
        package: importlib.metadata.version(package)
        for package in ["cellpose", "torch", "numpy", "scipy", "scikit-image", "zarr", "tifffile", "pandas", "dask"]
    }
    print(json.dumps({"runtime_versions": versions}), flush=True)
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    with tifffile.TiffFile("/home/user/volume.tif") as volume:
        test_slice = volume.pages[85].asarray()[192:320, 192:320]
    for name in ["cyto3", "nucleitorch_0", "lightsheet_xy", "lightsheet_ortho"]:
        checkpoint = Path("/home/user/models") / name
        model = models.CellposeModel(gpu=False, pretrained_model=str(checkpoint))
        masks = model.eval(
            np.asarray(test_slice), channels=[0, 0], diameter=21,
            do_3D=False, batch_size=1, bsize=128,
        )[0]
        assert masks.shape == test_slice.shape
        print(f"Offline CPU checkpoint inference: {name}: OK", flush=True)
        del model


if __name__ == "__main__":
    main()
