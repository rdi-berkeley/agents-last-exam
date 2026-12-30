from pathlib import Path

import nrrd
import numpy as np


def convert(path):
    values, header = nrrd.read(str(path))
    assert values.ndim == 3
    assert not np.any(values[[0, -1], :, :])
    lower = np.array([1, 0, 0])
    values = values[1:-1, :, :]
    header["space origin"] = header["space origin"] + header["space directions"].T @ lower
    header["Segmentation_ReferenceImageExtentOffset"] = "0 0 0"
    names = ["iliopsoas_left", "iliopsoas_right", "autochthon_left", "autochthon_right", "vertebrae_L3"]
    layers = []
    for index, name in enumerate(names):
        prefix = "Segment" + str(index) + "_"
        assert header[prefix + "ID"] == name and header[prefix + "Name"] == name
        layers.append((values == int(header[prefix + "LabelValue"])).astype(np.uint8))
        header[prefix + "Layer"] = str(index)
        header[prefix + "LabelValue"] = "1"
        header[prefix + "Extent"] = " ".join(str(bound) for extent in values.shape for bound in (0, extent - 1))
    layered = np.stack(layers)
    header["space directions"] = np.vstack([np.full((1, 3), np.nan), header["space directions"]])
    header["kinds"] = ["list", *header["kinds"]]
    header["encoding"] = "raw"
    nrrd.write(str(path), layered, header)
    reopened, updated = nrrd.read(str(path))
    assert np.array_equal(reopened, layered)
    assert all(updated["Segment" + str(index) + "_Layer"] == str(index) for index in range(5))
    return updated


if __name__ == "__main__":
    convert(Path("/home/user/output/final.seg.nrrd"))
