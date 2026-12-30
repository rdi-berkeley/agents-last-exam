"""Video frames, character masks and silhouette comparison.

- Frames of a video are taken at normalised positions p: frame index round(p * (n - 1)) of its
  n decoded frames (v1.1's rule), so frame rate, length and resolution are free.
- A character mask is the alpha channel of an image that has one (the verifier's renders);
  otherwise the background is the border colour (v1.1's estimate) and the pixels close to it that
  are connected to the border. "Close" is measured against the background's own noise: within
  BACKGROUND_NOISE_FACTOR times the 99th percentile of the border's distances from it, at least
  BACKGROUND_MIN and at most v1.1's 20 (RGB distance). The instruction asks for a plain, uniform
  background clearly distinct from the character; a rendered and encoded background varies by a
  few units (99th percentile at most 3.5 in the reference video and every preview checked, so
  the threshold is 6 to 14 there). v1.1's fixed 20 let shading close to the background (a lit
  white blouse on a light grey world, a dark waist seam on a grey-blue one) open the outline and
  cut the character in two.
- The remainder is made solid before the largest 4-connected piece is taken: a closing with a
  disk of CLOSING_FRACTION of the longer side (5 pixels at 500) joins pieces split along a seam,
  and enclosed holes are filled. The verifier's renders are compared with preview masks after
  the same closing and filling (solid()), so both sides of a comparison are shaped alike.
- Two mask sequences are compared after one similarity transform of the image plane (scale and
  shift, the same for every frame) maps the candidate onto the target canvas: padding, resolution
  and framing are not motion. The transform is fitted to the bounding boxes, then refined to the
  best mean IoU on coarse copies; the bounding-box fit is kept when it scores better at full size.
- Silhouette IoU tolerates one-pixel-scale edge noise: a pixel of one mask within TOLERANCE
  pixels (2 at 500 px) of the other mask is not counted as a disagreement, so antialiasing and
  renderer edge differences do not count while a displaced limb does.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

MAX_SIDE = 1024
TOLERANCE_FRACTION = 0.004
BACKGROUND_NOISE_FACTOR = 4.0
BACKGROUND_MIN, BACKGROUND_MAX = 6.0, 20.0
CLOSING_FRACTION = 0.01
INPUT_STREAM_SHA256 = "3e60a7713002be8b9303ab3d092623691f4fee3be9872025defaf67e758caa7d"


class VideoError(Exception):
    """A video that cannot be decoded."""


def stream_digest(path: Path) -> str:
    """Hash the first video stream, not the container, timestamps or audio."""
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0",
         "-c:v", "copy", "-f", "hash", "-hash", "sha256", "-"],
        capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise VideoError("cannot read video stream")
    algorithm, digest = result.stdout.strip().split("=")
    if algorithm != "SHA256" or len(digest) != 64:
        raise RuntimeError("unexpected ffmpeg hash output")
    return digest


def probe(path: Path) -> tuple[int, int, int]:
    """(decoded frame count, width, height) of the first video stream."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames,width,height", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise VideoError(f"ffprobe failed: {result.stderr.strip()[-300:]}")
    streams = json.loads(result.stdout or "{}").get("streams") or []
    if not streams:
        raise VideoError("no video stream")
    s = streams[0]
    try:
        n, w, h = int(s.get("nb_read_frames") or 0), int(s["width"]), int(s["height"])
    except (KeyError, ValueError) as error:
        raise VideoError(f"unreadable stream header: {error}") from error
    if n <= 0 or w <= 0 or h <= 0:
        raise VideoError("no decodable frames")
    return n, w, h


def read_frames(path: Path, positions: list[float]) -> list[np.ndarray]:
    """RGB frames at the normalised positions, scaled down to at most MAX_SIDE pixels."""
    n, w, h = probe(path)
    indices = [min(max(int(round(p * (n - 1))), 0), n - 1) for p in positions]
    unique = sorted(set(indices))
    scale = min(1.0, MAX_SIDE / max(w, h))
    ow, oh = max(2, int(round(w * scale / 2)) * 2), max(2, int(round(h * scale / 2)) * 2)
    select = "+".join(f"eq(n\\,{i})" for i in unique)
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0",
         "-vf", f"select='{select}',scale={ow}:{oh}:flags=area", "-vsync", "0",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=1200)
    if result.returncode != 0:
        raise VideoError(f"ffmpeg failed: {result.stderr.decode(errors='replace').strip()[-300:]}")
    size = ow * oh * 3
    if len(result.stdout) != size * len(unique):
        raise VideoError(f"decoded {len(result.stdout) // size} of {len(unique)} selected frames")
    frames = {i: np.frombuffer(result.stdout[k * size:(k + 1) * size], np.uint8).reshape(oh, ow, 3)
              for k, i in enumerate(unique)}
    return [frames[i] for i in indices]


def load_rgba(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.array(image.convert("RGBA"))


def _largest_component(mask: np.ndarray) -> np.ndarray:
    labels, n = ndimage.label(mask)
    if n == 0:
        return np.zeros_like(mask, dtype=bool)
    sizes = ndimage.sum_labels(mask, labels, index=np.arange(1, n + 1))
    return labels == (1 + int(np.argmax(sizes)))


def _disk(radius: int) -> np.ndarray:
    y, x = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return x * x + y * y <= radius * radius


def solid(mask: np.ndarray) -> np.ndarray:
    """Closing with a disk of CLOSING_FRACTION of the longer side, holes filled, largest piece."""
    radius = max(1, int(round(CLOSING_FRACTION * max(mask.shape))))
    padded = np.pad(mask, radius + 1)
    closed = ndimage.binary_closing(padded, structure=_disk(radius))[radius + 1:-radius - 1, radius + 1:-radius - 1]
    return _largest_component(ndimage.binary_fill_holes(closed))


def background_threshold(background: np.ndarray, patch: np.ndarray) -> float:
    """RGB distance within which a pixel counts as background: from the border's own noise."""
    distance = np.linalg.norm(patch - background, axis=1)
    near = distance[distance <= BACKGROUND_MAX]
    noise = float(np.percentile(near, 99)) if len(near) else BACKGROUND_MAX
    return float(np.clip(BACKGROUND_NOISE_FACTOR * noise, BACKGROUND_MIN, BACKGROUND_MAX))


def character_mask(image: np.ndarray) -> np.ndarray:
    """The alpha channel when the image has one; else the border background removed, made solid."""
    if image.ndim == 3 and image.shape[2] == 4:
        alpha = image[:, :, 3]
        coverage = float(np.mean(alpha > 8))
        if alpha.max() > 8 and 0.01 < coverage < 0.99:
            return _largest_component(alpha > 8)
    rgb = image[:, :, :3].astype(np.float32)
    patch = np.concatenate([rgb[:12].reshape(-1, 3), rgb[-12:].reshape(-1, 3),
                            rgb[:, :12].reshape(-1, 3), rgb[:, -12:].reshape(-1, 3)])
    lum = patch.mean(1)
    keep = patch[lum >= np.quantile(lum, 0.5)]
    background = np.median(keep if len(keep) else patch, axis=0)
    threshold = background_threshold(background, patch)
    similar = np.linalg.norm(rgb - background, axis=2) <= threshold
    labels, _ = ndimage.label(similar)
    border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    border = border[border > 0]
    background_mask = np.isin(labels, border)
    return solid(~background_mask)


def _bbox(mask: np.ndarray):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return xs.min(), xs.max() + 1, ys.min(), ys.max() + 1


def warp(mask: np.ndarray, s: float, tx: float, ty: float, shape: tuple[int, int]) -> np.ndarray:
    """Candidate mask mapped onto a target canvas: target (x, y) = s * candidate (x, y) + t."""
    h, w = shape
    ys, xs = np.mgrid[0:h, 0:w]
    sx = np.floor((xs + 0.5 - tx) / s).astype(np.int64)
    sy = np.floor((ys + 0.5 - ty) / s).astype(np.int64)
    inside = (sx >= 0) & (sy >= 0) & (sx < mask.shape[1]) & (sy < mask.shape[0])
    out = np.zeros(shape, dtype=bool)
    out[inside] = mask[sy[inside], sx[inside]]
    return out


def tolerant_iou(a: np.ndarray, b: np.ndarray, radius: int) -> float:
    union = a | b
    if not union.any():
        return 0.0
    if radius > 0:
        structure = ndimage.generate_binary_structure(2, 1)
        near_a = ndimage.binary_dilation(a, structure, iterations=radius)
        near_b = ndimage.binary_dilation(b, structure, iterations=radius)
        wrong = (a & ~near_b) | (b & ~near_a)
    else:
        wrong = a ^ b
    return 1.0 - float(wrong.sum()) / float(union.sum())


def tolerance(shape: tuple[int, int]) -> int:
    return max(1, int(round(TOLERANCE_FRACTION * max(shape))))


def _initial_transform(cands, targets):
    rows, rhs = [], []
    for c, t in zip(cands, targets):
        bc, bt = _bbox(c), _bbox(t)
        if bc is None or bt is None:
            continue
        rows += [[bc[0], 1, 0], [bc[1], 1, 0], [bc[2], 0, 1], [bc[3], 0, 1]]
        rhs += [bt[0], bt[1], bt[2], bt[3]]
    if not rows:
        return 1.0, 0.0, 0.0
    a, b = np.array(rows, float), np.array(rhs, float)
    sol = np.linalg.lstsq(a, b, rcond=None)[0]
    for _ in range(3):  # robust refit without the worst quarter of the edges
        res = np.abs(a @ sol - b)
        keep = res <= np.quantile(res, 0.75) + 1e-9
        if keep.sum() < 3:
            break
        sol = np.linalg.lstsq(a[keep], b[keep], rcond=None)[0]
    s = float(sol[0]) if sol[0] > 1e-3 else 1.0
    return s, float(sol[1]), float(sol[2])


def _mean_iou(cands, targets, s, tx, ty, radius):
    return float(np.mean([tolerant_iou(warp(c, s, tx, ty, t.shape), t, radius) for c, t in zip(cands, targets)]))


def align(cands: list[np.ndarray], targets: list[np.ndarray]) -> tuple[float, float, float]:
    """One similarity transform for the whole sequence, maximising the mean IoU."""
    s, tx, ty = _initial_transform(cands, targets)
    # Search on a coarse copy of the target canvas (longer side about 160 px).
    f = min(1.0, 160.0 / max(targets[0].shape))
    small_t = [np.array(Image.fromarray(t.astype(np.uint8) * 255).resize(
        (max(1, round(t.shape[1] * f)), max(1, round(t.shape[0] * f))), Image.BILINEAR)) > 127 for t in targets]
    radius = 1
    best = _mean_iou(cands, small_t, s * f, tx * f, ty * f, radius)
    steps = [0.04 * s, 6.0, 6.0]
    for _ in range(40):
        improved = False
        for k in range(3):
            for sign in (1, -1):
                trial = [s, tx, ty]
                trial[k] += sign * steps[k]
                if trial[0] <= 1e-3:
                    continue
                score = _mean_iou(cands, small_t, trial[0] * f, trial[1] * f, trial[2] * f, radius)
                if score > best + 1e-9:
                    best, (s, tx, ty), improved = score, trial, True
        if not improved:
            steps = [x / 2 for x in steps]
            if steps[1] < 0.5:
                break
    # The search runs on coarse copies; keep the bounding-box fit when it is better at full size
    # (identical sequences then align exactly).
    radius = tolerance(targets[0].shape)
    start = _initial_transform(cands, targets)
    if _mean_iou(cands, targets, *start, radius) >= _mean_iou(cands, targets, s, tx, ty, radius):
        return start
    return s, tx, ty


def compare(cands: list[np.ndarray], targets: list[np.ndarray], fit: bool = True) -> dict:
    """Per-frame tolerant IoU of candidate masks against target masks (target canvas)."""
    if fit:
        s, tx, ty = align(cands, targets)
    else:
        s, tx, ty = 1.0, 0.0, 0.0
    radius = tolerance(targets[0].shape)
    ious = [tolerant_iou(warp(c, s, tx, ty, t.shape) if fit else c, t, radius) for c, t in zip(cands, targets)]
    return {"mean_iou": float(np.mean(ious)), "ious": [round(x, 4) for x in ious],
            "transform": {"scale": s, "shift_x": tx, "shift_y": ty}}


def normalised(value: float, baseline: float, perfect: float = 1.0) -> float:
    """0 at the no-motion baseline (or below), 1 at perfect."""
    if perfect - baseline <= 1e-9:
        return 0.0
    return float(min(1.0, max(0.0, (value - baseline) / (perfect - baseline))))
