"""Colour fidelity of the candidate's renders against the reference renders, on model pixels.

The mask of a view is the reference render's alpha (at least one half); the candidate is drawn on
the same mesh, so it covers the same pixels. A pixel matches when its CIE76 colour difference
(CIELAB, D65, from the 8-bit sRGB render) to the reference pixel is at most 15. Colour fidelity
is the mean over the six views of the share of matching model pixels.

v1.1 masked against a scene-linear background value that the sRGB render never contains, so 99.7%
of each frame counted as model and its colour, chroma and structure scores were averages over
the background; its gate (colour and chroma scores at least 0.9, colourfulness at least 0.85)
passed seven flat colours and a texture with its hues turned by 140 degrees.

Measured (cases in calibration/): the reference, its texture as JPEG or at half resolution, every
MTL variant, the layout's other symmetric assignment and texture coordinates traced to within
1.5 pixels 0.999-1.000; the reference look re-baked onto another layout 0.9999; the six views
projected with the lighting divided out 0.94-0.97; v1.1 agent bundles 0.86-0.93; the front view
alone, de-lit and projected, 0.81. Below the gate: the six views projected with their lighting
left in 0.51, seven flat colours 0.68, a greyscale texture 0.63, the front image projected
through every face 0.59, hues turned 140 degrees 0.47, the texture flipped 0.36, one flat colour
0.22-0.27, noise 0.04.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

DELTA_E = 15.0
GATE = 0.75  # below: the textures do not reproduce the reference's colours; no appearance credit
FULL = 0.95  # at or above: full render credit


def _rgba(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"), dtype=np.float64)


def _lab(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255.0
    linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    matrix = np.array([
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ])
    xyz = linear @ matrix.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def mask(path: Path) -> np.ndarray:
    return _rgba(path)[..., 3] >= 128


def colour_fidelity(reference: dict[str, Path], candidate: dict[str, Path]) -> dict:
    per_view = {}
    diagnostics = {}
    for view, path in reference.items():
        ref = _rgba(path)
        cand = _rgba(candidate[view])
        model = ref[..., 3] >= 128
        difference = np.linalg.norm(_lab(ref[..., :3]) - _lab(cand[..., :3]), axis=-1)[model]
        per_view[view] = round(float((difference <= DELTA_E).mean()), 4)
        diagnostics[view] = {
            "model_pixels": int(difference.size),
            "pixels_over_delta_e_limit": int(np.count_nonzero(difference > DELTA_E)),
            "mean_delta_e": round(float(difference.mean()), 4),
        }
    fidelity = float(np.mean(list(per_view.values())))
    return {
        "colour_fidelity": round(fidelity, 4),
        "colour_fidelity_per_view": per_view,
        "colour_diagnostics_per_view": diagnostics,
        "colour_gate": fidelity >= GATE,
        "render_score": round(min(1.0, max(0.0, (fidelity - GATE) / (FULL - GATE))), 4),
    }
