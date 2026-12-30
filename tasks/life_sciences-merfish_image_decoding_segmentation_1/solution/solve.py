"""Reference solution: starfish 0.3.4's MERFISH notebook recipe and Cellpose 3.1.1 nuclei, live.

Decoding: GaussianHighPass(sigma=3) -> DeconvolvePSF(15 iterations, sigma 2,
SCALE_SATURATED_BY_CHUNK) -> GaussianLowPass(sigma=1) -> each tile divided by its scale factor ->
PixelSpotDecoder (Euclidean, L2 norm, distance 0.5176 = one bit error on a unit 4-of-16
codeword, magnitude 1.77e-5, area >= 2). Each spot's 16-channel trace is the sum of the scaled,
filtered intensities over its pixels: total_magnitude is that trace's L2 norm (the spot's
brightness), and its bits are the channels of the unit trace at >= 0.25 (an on-bit of a clean
4-bit codeword is 0.5). A spot is exact at zero bit errors from its decoded codeword, kept as
1-bit corrected at one, and dropped at two or more. x and y are starfish's own (zero-based,
truncated component centroids). Segmentation: Cellpose nuclei, automatic diameter.
About 2 minutes on 4 CPUs.
"""

import json
import sys
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd
import tifffile
from cellpose import models
from starfish import Experiment
from starfish.image import Filter
from starfish.spots import DetectPixels
from starfish.types import Axes, Features, Levels

base = Path(sys.argv[1])
out = base / "output"
experiment = Experiment.from_json(str(base / "input/experiment.json"))
stack = experiment.fov().get_image("primary")
stack = Filter.GaussianHighPass(sigma=3).run(stack, in_place=False, verbose=False)
stack = Filter.DeconvolvePSF(num_iter=15, sigma=2, level_method=Levels.SCALE_SATURATED_BY_CHUNK).run(
    stack, in_place=False, verbose=False)
stack = Filter.GaussianLowPass(sigma=1).run(stack, in_place=False, verbose=False)
scale = {(t[Axes.ROUND], t[Axes.CH]): t["scale_factor"] for t in experiment.extras["scale_factors"]}
scaled = deepcopy(stack)
for selector in stack._iter_axes():
    data = scaled.get_slice(selector)[0]
    scaled.set_slice(selector, data / scale[selector[Axes.ROUND.value], selector[Axes.CH.value]], [Axes.ZPLANE])

decoder = DetectPixels.PixelSpotDecoder(
    codebook=experiment.codebook, metric="euclidean", norm_order=2, distance_threshold=0.5176,
    magnitude_threshold=1.77e-5, min_area=2, max_area=np.inf)
spots, components = decoder.run(scaled)
passes = spots[Features.PASSES_THRESHOLDS].values.astype(bool)
regions = [r for r, ok in zip(components.region_properties, passes) if ok]
passing = spots.loc[passes]
genes = passing[Features.TARGET].values.astype(str)

# per-spot trace: scaled intensities summed over the spot's pixels, (round, channel) order of the codebook
images = scaled.xarray.sel({Axes.ZPLANE.value: scaled.xarray[Axes.ZPLANE.value][0]}).transpose(
    Axes.ROUND.value, Axes.CH.value, Axes.Y.value, Axes.X.value).values
images = images.reshape(-1, images.shape[-2], images.shape[-1])
traces = np.stack([images[:, r.coords[:, -2], r.coords[:, -1]].sum(axis=1) for r in regions])
magnitude = np.linalg.norm(traces, axis=1)
unit = traces / np.where(magnitude > 0, magnitude, 1)[:, None]
bits = unit >= 0.25
codewords = experiment.codebook.stack(traces=(Axes.ROUND.value, Axes.CH.value))
words = {str(t): codewords.sel(target=t).values.astype(bool) for t in codewords[Features.TARGET].values}
errors = np.array([int((bits[i] != words[g]).sum()) for i, g in enumerate(genes)])
keep = errors <= 1
decoded = pd.DataFrame({
    "gene": genes[keep],
    "x": passing[Axes.X.value].values.astype(float)[keep],
    "y": passing[Axes.Y.value].values.astype(float)[keep],
    "is_exact": errors[keep] == 0,
    "total_magnitude": magnitude[keep],
})

dapi = tifffile.imread(base / "input/nuclei-fov_000-Z0-H0-C0.tiff")
mask, _, _, _ = models.Cellpose(gpu=False, model_type="nuclei").eval(dapi, diameter=None, channels=[0, 0])
mask = mask.astype(np.uint16)

codebook = json.loads((base / "input/codebook.json").read_text())
real = [m["target"] for m in codebook["mappings"] if not m["target"].startswith("Blank-")]
xi = np.rint(decoded["x"].to_numpy()).astype(np.int64)
yi = np.rint(decoded["y"].to_numpy()).astype(np.int64)
inside = (xi >= 0) & (xi < mask.shape[1]) & (yi >= 0) & (yi < mask.shape[0])
labels_of_rows = np.zeros(len(decoded), dtype=np.int64)
labels_of_rows[inside] = mask[yi[inside], xi[inside]]
is_real = decoded["gene"].isin(real).to_numpy()
assigned = is_real & (labels_of_rows > 0)
labels = np.unique(mask)
labels = labels[labels > 0]
matrix = pd.crosstab(labels_of_rows[assigned], decoded.loc[assigned, "gene"])
matrix = matrix.reindex(index=labels, columns=real, fill_value=0).astype(np.int64)
matrix.index.name = "cell_id"

out.mkdir(parents=True, exist_ok=True)
decoded.to_csv(out / "decoded_transcripts.csv", index=False)
tifffile.imwrite(out / "segmentation.tiff", mask)
matrix.reset_index().to_csv(out / "cell_by_gene.csv", index=False)
metrics = {
    "total_decoded_transcripts": int(len(decoded)),
    "blank_rate": float(decoded["gene"].str.startswith("Blank-").mean()),
    "exact_match_fraction": float(decoded["is_exact"].mean()),
    "n_cells": int(len(labels)),
    "assigned_fraction": float(assigned.sum() / is_real.sum()),
    "mean_transcripts_per_cell": float(matrix.to_numpy().sum() / len(labels)),
}
(out / "quality_metrics.json").write_text(json.dumps(metrics, indent=2))
print(json.dumps({**metrics, "dropped_two_or_more_bit_errors": int((~keep).sum())}))
