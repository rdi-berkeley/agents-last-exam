"""Local source-picture fidelity and the original optional name-super footprint."""

import cv2
import numpy as np


LOCAL_LIMITS = ((12, 16.0), (24, 10.0), (48, 8.0))
NAME_BOX_SOURCE = (204, 111, 342, 168)


def guide_colour_fidelity(candidate, reference, reliable):
    if candidate.shape != reference.shape or candidate.ndim != 3 or candidate.shape[2] != 3 or reliable.shape != candidate.shape[:2]:
        raise ValueError("Guide colour comparison requires aligned RGB arrays and a support mask")
    support = cv2.erode(reliable.astype(np.uint8), np.ones((7, 7), np.uint8)).astype(bool)
    rows, columns = np.nonzero(support)
    if len(rows) < 64:
        return {"ok": True, "checked": False, "pixels": int(len(rows)), "reason": "insufficient fully visible guide interior"}
    top, bottom = max(0, int(rows.min()) - 4), min(candidate.shape[0], int(rows.max()) + 5)
    left, right = max(0, int(columns.min()) - 4), min(candidate.shape[1], int(columns.max()) + 5)
    submitted = cv2.GaussianBlur(candidate.astype(np.float32), (5, 5), .7)[top:bottom, left:right]
    original = cv2.GaussianBlur(reference.astype(np.float32), (5, 5), .7)
    support = support[top:bottom, left:right]
    weights = np.array([.299, .587, .114], dtype=np.float32)
    luminance = submitted @ weights
    offsets = sorted(((vertical, horizontal) for vertical in range(-2, 3) for horizontal in range(-2, 3)),
                     key=lambda offset: offset[0] ** 2 + offset[1] ** 2)
    best = None
    for vertical, horizontal in offsets:
        sample_rows = np.clip(np.arange(top, bottom) + vertical, 0, original.shape[0] - 1)
        sample_columns = np.clip(np.arange(left, right) + horizontal, 0, original.shape[1] - 1)
        expected = original[sample_rows[:, None], sample_columns]
        expected_luminance = expected @ weights
        valid = support & (expected_luminance > 12)
        matched = expected * (luminance / np.maximum(expected_luminance, 1))[..., None]
        error = np.abs(submitted - matched).max(axis=2) * valid
        gain = float(np.median(luminance[valid] / expected_luminance[valid])) if valid.any() else 1.0
        source_error = np.abs(submitted - np.clip(expected * gain, 0, 255)).max(axis=2) * valid
        windows = []
        for size, limit, source_limit in ((8, 18.0, 24.0), (16, 12.0, 16.0), (32, 10.0, 12.0)):
            counts = cv2.boxFilter(valid.astype(np.float32), -1, (size, size), normalize=False, borderType=cv2.BORDER_CONSTANT)
            totals = cv2.boxFilter(error, -1, (size, size), normalize=False, borderType=cv2.BORDER_CONSTANT)
            eligible = counts >= max(16, size * size * .35)
            means = np.where(eligible, totals / np.maximum(counts, 1), 0)
            row, column = np.unravel_index(int(means.argmax()), means.shape)
            peak = float(means[row, column])
            source_totals = cv2.boxFilter(source_error, -1, (size, size), normalize=False, borderType=cv2.BORDER_CONSTANT)
            source_peak = float(np.where(eligible, source_totals / np.maximum(counts, 1), 0).max())
            windows.append({"size": size, "max_chroma_mae": round(peak, 4), "limit": limit,
                            "max_source_rgb_mae": round(source_peak, 4), "source_limit": source_limit,
                            "ok": peak <= limit and source_peak <= source_limit,
                            "center_xy": [int(column + left), int(row + top)], "eligible_windows": int(eligible.sum())})
        severity = max(max(window["max_chroma_mae"] / window["limit"], window["max_source_rgb_mae"] / window["source_limit"]) for window in windows)
        result = {"ok": all(window["ok"] for window in windows), "checked": True, "pixels": int(valid.sum()),
                  "shift_xy": [horizontal, vertical], "exposure_gain": gain, "windows": windows, "severity": severity}
        if best is None or severity < best["severity"]:
            best = result
        if result["ok"]:
            break
    return best


def local_picture_fidelity(candidate, reference, ignore=None):
    candidate = candidate.astype(np.float32).copy()
    reference = reference.astype(np.float32)
    if candidate.shape != reference.shape or candidate.ndim != 3 or candidate.shape[2] != 3:
        raise ValueError("Local picture comparison requires aligned RGB arrays")
    if ignore is not None:
        candidate[ignore] = reference[ignore]
    candidate = cv2.GaussianBlur(candidate, (5, 5), .7)
    reference = cv2.GaussianBlur(reference, (5, 5), .7)
    error = np.abs(candidate - reference).max(axis=2)
    if ignore is not None:
        error[ignore] = 0
    windows = []
    for size, limit in LOCAL_LIMITS:
        mean = cv2.boxFilter(error, -1, (size, size), borderType=cv2.BORDER_CONSTANT)
        row, column = np.unravel_index(int(mean.argmax()), mean.shape)
        peak = float(mean[row, column])
        windows.append({"size": size, "max_rgb_mae": round(peak, 4),
                        "center_xy": [int(column), int(row)], "limit": limit, "ok": peak <= limit})
    return {"ok": all(window["ok"] for window in windows), "windows": windows}


def original_name_footprint(source_shape, affine, output_shape):
    source = np.zeros(source_shape[:2], dtype=np.uint8)
    left, top, right, bottom = NAME_BOX_SOURCE
    source[top:bottom, left:right] = 1
    height, width = output_shape[:2]
    footprint = cv2.warpAffine(source, affine, (width, height), flags=cv2.INTER_NEAREST)
    return cv2.dilate(footprint, np.ones((3, 3), np.uint8)).astype(bool)


def original_name_pixels(candidate, source, plate, footprint):
    background = plate[footprint].astype(np.float32)
    submitted = candidate[footprint].astype(np.float32)
    rows, columns = np.nonzero(footprint)
    changed = np.abs(submitted - background).max(axis=1) > 12.0
    offsets = sorted(((vertical, horizontal) for vertical in range(-2, 3) for horizontal in range(-2, 3)),
                     key=lambda offset: offset[0] ** 2 + offset[1] ** 2)
    best = np.zeros(len(rows), dtype=bool)
    best_count = -1
    for vertical, horizontal in offsets:
        original = source[np.clip(rows + vertical, 0, source.shape[0] - 1),
                          np.clip(columns + horizontal, 0, source.shape[1] - 1)].astype(np.float32)
        direction = original - background
        length_squared = np.sum(direction * direction, axis=1)
        alpha = np.clip(np.sum((submitted - background) * direction, axis=1) / np.maximum(length_squared, 1e-6), 0, 1)
        expected = background + alpha[:, None] * direction
        compatible = np.abs(submitted - expected).max(axis=1) <= 24.0
        count = int((compatible & changed).sum())
        if count > best_count:
            best, best_count = compatible, count
        if count == int(changed.sum()):
            break
    result = np.zeros(footprint.shape, dtype=bool)
    result[footprint] = best
    return result
