"""Deterministic scorer for the Blender Kerry kayak finishing task."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import re
from pathlib import Path

import av
import cv2
import numpy as np
from PIL import Image, ImageCms, UnidentifiedImageError
from skimage.metrics import structural_similarity

from picture_fidelity import guide_colour_fidelity, local_picture_fidelity, original_name_footprint, original_name_pixels

W, H = 1920, 1080
X0, X1 = 420, 1500
WEIGHTS = {"edit": 0.20, "composite": 0.40, "lower_third": 0.20, "project": 0.20}
CAP = 0.25
PICTURE_PROBES = [170, 250, 330, 345, 420, 510, 520, 600, 740]
RERENDER_FRAMES = [37, 400, 363]
COMPOSITE_SAMPLES = list(range(160))
IOU_ZERO, IOU_FULL = 0.60, 0.88
# Include both shot boundaries, both sides of the midpoint and the approach
# and exit of the foreground post. Near frame 116 even the reference has no
# visible guide pixels, so a bypass there cannot establish isolation.
MASK_CHECK_FRAMES = [0, 20, 40, 55, 70, 82, 88, 140, 150, 159]
MASK_EFFECT_MIN = 0.25  # muting one mask use must change pixels within 24 px of the guide foreground, as a share of that foreground
MASK_EFFECT_PAD = 24
MASK_LOCAL_MIN = 0.35  # and at least this share of all pixels it changes (whole canvas, pillars included) must lie near the guides
MASK_LOCAL_PAD = 96
MASK_DIFF_LEVEL = 12
ENCODING = {"video_codec": "h264", "audio_codec": "aac", "audio_channels": 2}
REFERENCE_VERSION = "v3-matchmove-roll-reeds"
TRUTH_KEYS = ("frame", "plate_index", "scale", "roll_rad", "anchor_px", "gain", "affine_window")


class ReferenceDataError(RuntimeError):
    """Hidden reference data is missing or malformed: an evaluation infrastructure fault, never a candidate score."""


class EvaluationError(RuntimeError):
    """Evaluation could not establish candidate correctness; no rewards may be emitted."""


class CandidateDataError(ValueError):
    """A decoded candidate demonstrably violates the delivery contract."""


INPUT_FILES = ['clip_a.mp4', 'clip_b.mp4', 'clip_c.mp4', 'plate_path.mp4', 'lower_third_kerry.png', 'layout_marker_first_frame.png', 'client_brief.txt', 'brand_board.md']

def input_manifest(refdir: Path) -> dict:
    try:
        d = json.loads((refdir / "input_sha256.json").read_text())
        if not isinstance(d,dict) or set(d) != set(INPUT_FILES) or not all(isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h) for h in d.values()):
            raise ValueError("invalid original input inventory")
        return d
    except (OSError, ValueError, TypeError) as exc:
        raise ReferenceDataError("hidden original input manifest missing/malformed") from exc

def input_integrity(inputs: Path, refdir: Path) -> dict:
    expected = input_manifest(refdir)
    bad = []
    for name, digest in expected.items():
        p = inputs / name
        if not p.is_file() or any(x.is_symlink() for x in (p, *p.parents)) or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            bad.append(name)
    return {"ok": not bad, "changed_or_missing": bad}


def clamp01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


def ramp(err: float, full: float, zero: float) -> float:
    return clamp01((zero - err) / (zero - full)) if err > full else 1.0


# ---------- media helpers ----------

def square_pixel_stream(stream) -> bool:
    """Unspecified SAR defaults to square; all explicit stream/codec ratios must be 1:1."""
    ratios = (stream.sample_aspect_ratio, stream.codec_context.sample_aspect_ratio)
    return all(ratio is None or ratio == 0 or ratio == 1 for ratio in ratios)


def square_pixel_scene(scene: dict) -> bool:
    if not isinstance(scene, dict):
        return False
    aspect = scene.get("pixel_aspect")
    if not isinstance(aspect, list) or len(aspect) != 2:
        return False
    x, y = aspect
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and isinstance(y, (int, float)) and not isinstance(y, bool)
            and math.isfinite(x) and math.isfinite(y) and x > 0 and y > 0
            and abs(x / y - 1.0) <= 1e-6)


def decode_video(path: Path, full_res: set[int]) -> dict:
    out = {"small": [], "full": {}, "picture": {}, "fps": None, "size": None, "_path": str(path)}
    with av.open(str(path)) as c:
        vs = next((s for s in c.streams if s.type == "video"), None)
        if vs is None:
            raise CandidateDataError("no video stream")
        out["fps"] = float(vs.average_rate) if vs.average_rate else None
        out["size"] = (vs.codec_context.width, vs.codec_context.height)
        out["square_pixels"] = square_pixel_stream(vs)
        out["sample_aspect_ratio"] = str(vs.sample_aspect_ratio) if vs.sample_aspect_ratio is not None else None
        out["has_audio"] = any(s.type == "audio" for s in c.streams)
        aus = next((s for s in c.streams if s.type == "audio"), None)
        out["encoding"] = {"video_codec": vs.codec_context.name,
                           "audio_codec": aus.codec_context.name if aus is not None else None,
                           "audio_channels": aus.codec_context.channels if aus is not None else 0}
        if out["size"] != (W, H):
            raise CandidateDataError("master must be 1920x1080")
        for i, fr in enumerate(c.decode(vs)):
            if i >= 755:
                raise CandidateDataError("master exceeds the required timeline")
            rgb = fr.to_ndarray(format="rgb24")
            if i in full_res:
                out["full"][i] = rgb
            if i >= 160:
                out["picture"][i] = cv2.resize(rgb[:, X0:X1], (360, 360), interpolation=cv2.INTER_AREA)
            out["small"].append(np.asarray(Image.fromarray(rgb).resize((480, 270), Image.BOX), dtype=np.uint8))
    out["count"] = len(out["small"])
    return out


def decode_audio_channels(path: Path, rate: int = 16000) -> np.ndarray:
    """Preserve left/right instead of cancelling opposite-phase channel errors."""
    with av.open(str(path)) as c:
        st = next((s for s in c.streams if s.type == "audio"), None)
        if st is None:
            return np.zeros((2, 0), dtype=np.float32)
        rs = av.AudioResampler(format="fltp", layout="stereo", rate=rate)
        buf = []
        samples = 0
        for fr in c.decode(st):
            for out in rs.resample(fr):
                buf.append(out.to_ndarray())
                samples += out.samples
            if samples > rate * 33:
                break
        for out in rs.resample(None):
            buf.append(out.to_ndarray())
        return np.concatenate(buf, axis=1).astype(np.float32) if buf else np.zeros((2, 0), dtype=np.float32)


def stereo_alignment(candidate: np.ndarray, reference: np.ndarray, maxlag: int) -> int:
    """Find one shared lag from the sum of corresponding-channel correlations."""
    size = 1 << (candidate.shape[1] + reference.shape[1] - 2).bit_length()
    correlation = np.zeros(size, dtype=np.float64)
    for c, r in zip(candidate, reference):
        c = c.astype(np.float64) - float(c.mean())
        r = r.astype(np.float64) - float(r.mean())
        correlation += np.fft.irfft(np.fft.rfft(c, size) * np.conj(np.fft.rfft(r, size)), size)
    lags = np.arange(-maxlag, maxlag + 1)
    lags = lags[np.argsort(np.abs(lags), kind="stable")]
    return int(lags[np.argmax(correlation[lags % size])])


def score_audio_channels(candidate: np.ndarray, reference: np.ndarray) -> dict:
    if candidate.ndim != 2 or reference.ndim != 2 or candidate.shape[0] != 2 or reference.shape[0] != 2 or min(candidate.shape[1], reference.shape[1]) == 0:
        return {"score": 0.0, "channels": [], "reason": "stereo channel samples unavailable"}
    lag = stereo_alignment(candidate, reference, int(.12 * 16000))
    channels = [score_source_audio(candidate[ch], reference[ch], alignment_samples=lag) for ch in range(2)]
    return {"score": min(ch["score"] for ch in channels), "alignment_samples": lag, "channels": channels}


def native_audio_parity(candidate: np.ndarray, reference: np.ndarray, spec: dict) -> dict:
    """Compare corresponding left/right channels using one common, at-most-one-frame lag."""
    if candidate.ndim != 2 or reference.ndim != 2 or candidate.shape[0] != 2 or reference.shape[0] != 2:
        return {"ok": False, "reason": "native stereo samples unavailable"}
    maxlag = int(16000 / spec["fps"])
    if min(candidate.shape[1], reference.shape[1]) < int(.95 * spec["total_frames"] / spec["fps"] * 16000):
        return {"ok": False, "reason": "native render audio incomplete"}
    if abs(candidate.shape[1] - reference.shape[1]) > maxlag:
        return {"ok": False, "reason": "native render audio duration differs from master"}
    lag = stereo_alignment(candidate, reference, maxlag)
    rows = []
    for ch in range(2):
        c = candidate[ch, max(0, lag):].astype(np.float64)
        r = reference[ch, max(0, -lag):].astype(np.float64)
        n = min(len(c), len(r)); c, r = c[:n], r[:n]
        cc, rr, cr = float(np.dot(c, c)), float(np.dot(r, r)), float(np.dot(c, r))
        corr = cr / max(math.sqrt(cc * rr), 1e-12)
        gain_db = 20 * math.log10(max(math.sqrt(cc / max(rr, 1e-12)), 1e-12))
        rms = math.sqrt(rr / n)
        error_rms = math.sqrt(float(np.mean((c - r) ** 2)))
        ok = error_rms <= .003 if rms < .001 else corr >= .98 and abs(gain_db) <= 1.0
        rows.append({"channel": "left" if ch == 0 else "right", "correlation": corr,
                     "gain_db": gain_db, "reference_rms": rms, "error_rms": error_rms, "ok": bool(ok)})
    return {"ok": all(row["ok"] for row in rows), "lag_samples": lag, "channels": rows}


def decode_audio(path: Path, rate: int = 16000) -> np.ndarray:
    with av.open(str(path)) as c:
        st = next((s for s in c.streams if s.type == "audio"), None)
        if st is None:
            return np.zeros(0, dtype=np.float32)
        rs = av.AudioResampler(format="s16", layout="mono", rate=rate)
        buf = []
        samples = 0
        for fr in c.decode(st):
            for converted in rs.resample(fr):
                buf.append(converted.to_ndarray().reshape(-1))
                samples += converted.samples
            if samples > rate * 33:
                break
        buf += [o.to_ndarray().reshape(-1) for o in rs.resample(None)]
    return (np.concatenate(buf).astype(np.float32) / 32768.0) if buf else np.zeros(0, dtype=np.float32)


def read_frames(path: Path, wanted: set[int]) -> tuple[dict[int, np.ndarray], list[float]]:
    frames, times = {}, []
    with av.open(str(path)) as c:
        vs = c.streams.video[0]
        for i, fr in enumerate(c.decode(vs)):
            times.append(float(fr.pts * vs.time_base))
            if i in wanted:
                frames[i] = fr.to_ndarray(format="rgb24")
    return frames, times


def open_rgb(path: Path, normalize_colour: bool = False) -> np.ndarray | None:
    """Reject missing/malformed candidate images without hiding filesystem or decoder faults."""
    try:
        with Image.open(path) as im:
            if im.size != (W, H):
                return None
            if normalize_colour and im.info.get("icc_profile"):
                alpha = im.convert("RGBA").getchannel("A") if "A" in im.getbands() or "transparency" in im.info else None
                try:
                    profile = ImageCms.ImageCmsProfile(io.BytesIO(im.info["icc_profile"]))
                    im = ImageCms.profileToProfile(im.convert("RGB"), profile, ImageCms.createProfile("sRGB"), outputMode="RGB")
                except (OSError, ImageCms.PyCMSError):
                    return None
                if alpha is not None:
                    im.putalpha(alpha)
            if "A" in im.getbands() or "transparency" in im.info:
                background = Image.new("RGBA", im.size, (0, 0, 0, 255))
                im = Image.alpha_composite(background, im.convert("RGBA"))
            return np.asarray(im.convert("RGB"))
    except (FileNotFoundError, IsADirectoryError, UnidentifiedImageError, Image.DecompressionBombError, ImageCms.PyCMSError):
        return None
    except OSError as exc:
        if exc.errno is None and any(message in str(exc).lower() for message in (
            "image file is truncated", "broken data stream when reading image file", "truncated file read",
        )):
            return None
        raise


def native_rgb(path: Path) -> np.ndarray:
    image = open_rgb(path)
    if image is None:
        raise EvaluationError(f"Native probe image missing, malformed or wrong-sized: {path}")
    return image


def gray(a: np.ndarray) -> np.ndarray:
    a = a.astype(np.float32)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def ssim_rgb(a: np.ndarray, b: np.ndarray) -> float:
    return float(structural_similarity(gray(a), gray(b), data_range=255.0))


def window360(frame: np.ndarray) -> np.ndarray:
    return np.asarray(Image.fromarray(frame[:, X0:X1]).resize((360, 360), Image.BOX), dtype=np.float32)


# ---------- component scores ----------

def source_pictures(master: dict, inputs: Path, spec: dict, size: int = 270) -> dict[int, np.ndarray]:
    """Recompute the restored source pictures; cache only evaluator-decoded input pixels."""
    cache_key = f"_source_pictures_{size}"
    if cache_key in master:
        return master[cache_key]
    pictures = {}
    for name, first, length in zip(spec["order"], spec["section_first_frames"], spec["section_lengths"]):
        wanted = set(range(max(0, 160 - first), length))
        source, _ = read_frames(inputs / name, wanted)
        for local, frame in source.items():
            pictures[first + local] = np.asarray(Image.fromarray(frame).resize((size, size), Image.BOX))
    master[cache_key] = pictures
    return pictures


def score_source_audio(candidate: np.ndarray, reference: np.ndarray, rate: int = 16000, alignment_samples: int | None = None) -> dict:
    """One global alignment, followed by overlapping windows covering the entire source audio."""
    if not len(candidate) or not len(reference):
        return {"score": 0.0, "windows": [], "reason": "missing audio"}
    a = candidate.astype(np.float64) - float(candidate.mean())
    b = reference.astype(np.float64) - float(reference.mean())
    size = 1 << (len(a) + len(b) - 2).bit_length()
    correlation = np.fft.irfft(np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size)
    max_lag = int(0.12 * rate)
    lags = np.arange(-max_lag, max_lag + 1)
    lags = lags[np.argsort(np.abs(lags), kind="stable")]
    lag = int(lags[np.argmax(correlation[lags % size])]) if alignment_samples is None else alignment_samples
    span, step = int(0.20 * rate), int(0.10 * rate)
    detail = []
    for start in range(0, len(reference), step):
        stop = min(start + span, len(reference))
        r = reference[start:stop]
        lo, hi = start + lag, stop + lag
        # Preserve the full reference window. Missing aligned boundary samples are
        # silence, which is checked by the same absolute/relative error rules.
        c = np.zeros_like(r)
        left, right = max(0, lo), min(len(candidate), hi)
        if right > left:
            c[left - lo:right - lo] = candidate[left:right]
        if not len(r) or len(c) != len(r):
            detail.append({"start_s": start / rate, "end_s": stop / rate, "pass": False, "reason": "missing samples"})
            continue
        rr, cc, rc = float(np.dot(r, r)), float(np.dot(c, c)), float(np.dot(r, c))
        rms = math.sqrt(rr / len(r))
        corr = rc / max(math.sqrt(rr * cc), 1e-12)
        gain = math.sqrt(cc / max(rr, 1e-12))
        gain_db = 20 * math.log10(max(gain, 1e-12))
        error_rms = math.sqrt(float(np.mean((c - r) ** 2)))
        if rms < 0.001:
            ok = error_rms <= 0.003
        else:
            ok = corr >= 0.70 and abs(gain_db) <= 1.0 and error_rms / rms <= 0.65
        ok = ok and abs(lag) <= int(0.06 * rate) and len(c) == stop - start
        detail.append({"start_s": start / rate, "end_s": stop / rate, "corr": round(corr, 4),
                       "gain_db": round(gain_db, 4), "source_rms": round(rms, 6),
                       "error_rms": round(error_rms, 6), "pass": bool(ok)})
    duration_ok = abs(len(candidate) - len(reference)) <= int(rate / 25)
    score = sum(p["pass"] for p in detail) / len(detail) if duration_ok else 0.0
    return {"score": score, "alignment_samples": lag, "duration_ok": duration_ok,
            "covered_reference_samples": len(reference), "windows": detail}


def score_edit(master: dict, cand_audio: np.ndarray, ref_audio: np.ndarray, inputs: Path, spec: dict, channel_audio: dict | None = None) -> dict:
    starts, order = spec["section_first_frames"], spec["order"]
    source = source_pictures(master, inputs, spec)
    local_source = source_pictures(master, inputs, spec, 360)
    probes = []
    _, alpha = lower_third_template(inputs)
    overlay_alpha = alpha[:, 105:375, 0] > 0
    flags = detect_lower_third(master, inputs)
    lt = spec["lower_third"]
    with Image.open(inputs / "lower_third_kerry.png") as image:
        original_alpha = np.asarray(image.convert("RGBA"))[..., 3]
    local_overlay = cv2.resize(original_alpha[:, X0:X1], (360, 360), interpolation=cv2.INTER_AREA) > 0
    local_overlay = cv2.dilate(local_overlay.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    for f in range(160, spec["total_frames"]):
        if f >= len(master["small"]):
            probes.append({"frame": f, "pass": False, "reason": "missing frame"})
            continue
        sec = max(i for i, s in enumerate(starts) if f >= s)
        frame = master["small"][f]
        cand = frame[:, 105:375].copy()
        target = source[f].astype(np.float32)
        valid = np.ones((270, 270), dtype=bool)
        if flags[f] and lt["in_frame"] - 12 <= f < lt["in_frame"] + lt["hold_frames"] + 12:
            valid &= ~overlay_alpha
            cand[overlay_alpha] = target[overlay_alpha]
        similarity = ssim_rgb(cand, target)
        channel_mae = np.abs(cand - target)[valid].mean(axis=0)
        color_error = float(channel_mae.max())
        ignore = local_overlay if flags[f] and lt["in_frame"] - 12 <= f < lt["in_frame"] + lt["hold_frames"] + 12 else None
        local = local_picture_fidelity(master["picture"][f], local_source[f], ignore)
        pillars = float(np.concatenate([frame[:, :104].ravel(), frame[:, 376:].ravel()]).mean())
        # The supplied lower-third is allowed to paint its PNG support over the pillars.
        if flags[f] and lt["in_frame"] - 12 <= f < lt["in_frame"] + lt["hold_frames"] + 12:
            pillar_mask = np.ones(frame.shape[:2], dtype=bool)
            pillar_mask[:, 104:376] = False
            pillar_mask &= alpha[..., 0] == 0
            pillars = float(frame[pillar_mask].mean())
        probes.append({"frame": f, "source": order[sec], "ssim": round(similarity, 4),
                       "rgb_channel_mae": [round(float(e), 4) for e in channel_mae],
                       "color_max_channel_mae": round(color_error, 4), "pillar_mean": round(pillars, 2),
                       "local_picture": local,
                       "pass": similarity >= .75 and color_error <= 8.0 and pillars < 20 and local["ok"]})
    pic = sum(p["pass"] for p in probes) / len(probes)
    audio = score_source_audio(cand_audio, ref_audio)
    audio_score = min(audio["score"], channel_audio["score"]) if channel_audio is not None else audio["score"]
    return {"score": 0.5 * pic + 0.5 * audio_score, "picture": pic, "audio": audio_score,
            "stereo_audio": channel_audio, "mono_audio_score": audio["score"],
            "probes": probes, "audio_windows": audio["windows"],
            "audio_alignment_samples": audio.get("alignment_samples"),
            "audio_duration_ok": audio.get("duration_ok", False),
            "audio_covered_reference_samples": audio.get("covered_reference_samples", 0)}


def plate_window(frame: np.ndarray) -> np.ndarray:
    big = np.asarray(Image.fromarray(frame).resize((360, 480), Image.BICUBIC), dtype=np.float32)
    return big[60:420]


def score_composite(master: dict, inputs: Path, refdir: Path, spec: dict) -> dict:
    comp = spec["composite"]
    fps = spec["fps"]
    src, _ = read_frames(inputs / spec["order"][0], set(COMPOSITE_SAMPLES))
    with av.open(str(inputs / "plate_broadway_tower.mp4")) as c:
        ptimes = [float(fr.pts * c.streams.video[0].time_base) for fr in c.decode(video=0)]
    need = {}
    for f in COMPOSITE_SAMPLES:
        t = comp["plate_start_s"] + f / fps
        k = int(np.argmin([abs(pt - t) for pt in ptimes]))
        need[f] = [j for j in range(k - 2, k + 3) if 0 <= j < len(ptimes)]
    plates, _ = read_frames(inputs / "plate_broadway_tower.mp4", set(j for v in need.values() for j in v))
    x0, y0, x1, y1 = comp["super_dont_care_box_src360"]
    care = np.ones((360, 360), dtype=bool)
    care[y0:y1, x0:x1] = False
    rows = []
    for f in COMPOSITE_SAMPLES:
        cand_full = master["full"].get(f)
        if cand_full is None:
            rows.append({"frame": f, "score": 0.0, "reason": "missing frame"})
            continue
        cand = window360(cand_full)
        s = src[f].astype(np.float32)
        m_ref = np.asarray(Image.open(refdir / "work" / f"matte_{f:04d}.png").convert("L"), dtype=np.float32) / 255.0
        best = None
        for j in need[f]:
            p = plate_window(plates[j])
            d = s - p
            n2 = (d ** 2).sum(-1)
            valid = (n2 > 40.0 ** 2) & care
            m_c = np.clip(((cand - p) * d).sum(-1) / np.maximum(n2, 1e-6), 0.0, 1.0)
            a, b = m_c > 0.5, m_ref > 0.5
            inter = (a & b & valid).sum()
            union = ((a | b) & valid).sum()
            iou = float(inter / union) if union else 0.0
            bg = valid & (m_ref < 0.05)
            bg_err = float(np.abs(cand - p)[bg].mean()) if bg.any() else 255.0
            if best is None or iou > best["iou"]:
                best = {"iou": iou, "plate_frame": j, "bg_mae": round(bg_err, 2), "valid_px": int(valid.sum())}
        best["frame"] = f
        best["score"] = ramp(1.0 - best["iou"], 1.0 - IOU_FULL, 1.0 - IOU_ZERO)
        best["iou"] = round(best["iou"], 4)
        rows.append(best)
    return {"score": float(np.mean([r["score"] for r in rows])), "frames": rows}


def _half(img: np.ndarray) -> np.ndarray:
    return cv2.resize(img, (540, 540), interpolation=cv2.INTER_AREA)


def score_composite_v2(master: dict, inputs: Path, refdir: Path, spec: dict) -> dict:
    """Matchmoved roto composite: placement IoU, occluder holdout, exposure follow against the exact plate truth."""
    comp = spec["composite"]
    truth = json.loads((refdir / "matchmove_truth.json").read_text())
    tf = {r["frame"]: r for r in truth["frames"]}
    src, _ = read_frames(inputs / spec["order"][0], set(COMPOSITE_SAMPLES))
    need = {f: [j for j in range(tf[f]["plate_index"] - 2, tf[f]["plate_index"] + 3) if j >= 0] for f in COMPOSITE_SAMPLES}
    plates, _ = read_frames(inputs / truth["plate_file"], set(j for v in need.values() for j in v))
    tau = comp.get("diff_tau", 28.0)
    rows = []
    for f in COMPOSITE_SAMPLES:
        cand_full = master["full"].get(f)
        if cand_full is None:
            rows.append({"frame": f, "score": 0.0, "reason": "missing frame"})
            continue
        cand = _half(cand_full[:, X0:X1].astype(np.float32))
        r = tf[f]
        s = r["scale"] * 0.5
        M = np.array([[s, 0, (r["offset_canvas"][0] - X0) * 0.5], [0, s, r["offset_canvas"][1] * 0.5]], dtype=np.float32)
        src_w = cv2.warpAffine(src[f].astype(np.float32), M, (540, 540), flags=cv2.INTER_LINEAR)
        m_vis = _half(cv2.imread(str(refdir / "work" / f"guides_{f:04d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)) / 255.0
        m_full = _half(cv2.imread(str(refdir / "work" / f"guidesfull_{f:04d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)) / 255.0
        occ = _half(cv2.imread(str(refdir / "work" / f"occluders_{f:04d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)) / 255.0
        best = None
        for j in need[f]:
            if j not in plates:
                continue
            plate = _half(plates[j].astype(np.float32))
            refc = plate * (1 - m_vis[..., None]) + np.clip(src_w * r["gain"], 0, 255) * m_vis[..., None]
            ref_fg = m_vis > 0.5
            detectable = np.linalg.norm(refc - plate, axis=-1) > tau
            care = ~ref_fg | detectable
            cand_fg = np.linalg.norm(cand - plate, axis=-1) > tau
            a, b = cand_fg & care, ref_fg & detectable
            union = (a | b).sum()
            iou = float((a & b).sum() / union) if union else 0.0
            if best is None or iou > best["iou"]:
                region = (m_full > 0.5) & (occ > 0.5)
                occ_ok = None
                if region.sum() >= 150:
                    occ_ok = float((np.linalg.norm(cand - plate, axis=-1)[region] < tau).mean())
                core = cv2.erode(ref_fg.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & cand_fg
                ratio = float(gray(cand)[core].mean() / max(gray(refc)[core].mean(), 1e-3)) if core.sum() > 200 else None
                best = {"iou": iou, "plate_frame": j, "occlusion_ok": occ_ok, "exposure_ratio": ratio}
        best["frame"] = f
        rows.append(best)
    iou_s = float(np.mean([ramp(1.0 - r["iou"], 1.0 - comp["iou_full"], 1.0 - comp["iou_zero"]) for r in rows]))
    occ_rows = [r["occlusion_ok"] for r in rows if r.get("occlusion_ok") is not None]
    occ_s = float(np.mean([ramp(1.0 - v, 0.05, 0.40) for v in occ_rows])) if occ_rows else None
    exp_rows = [r["exposure_ratio"] for r in rows if r.get("exposure_ratio") is not None]
    exp_s = float(np.mean([ramp(abs(v - 1.0), 0.06, 0.25) for v in exp_rows])) if exp_rows else 0.0
    sw = comp.get("subweights", {"placement_roto": 0.6, "occlusion": 0.2, "exposure": 0.2})
    parts = [(sw["placement_roto"], iou_s), (sw["exposure"], exp_s)] + ([(sw["occlusion"], occ_s)] if occ_s is not None else [])
    score = sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    for r in rows:
        r["iou"] = round(r["iou"], 4)
    return {"score": score, "placement_roto": iou_s, "occlusion": occ_s, "exposure": exp_s, "frames": rows}


def _affine_half(m: list, ds: float = 1.0, dth: float = 0.0, pivot: tuple | None = None) -> np.ndarray:
    """Truth source->window affine at half resolution, optionally perturbed in scale/roll about the anchor pivot."""
    A = np.array(m, dtype=np.float64)
    if ds != 1.0 or dth:
        c, s = math.cos(dth), math.sin(dth)
        D = ds * np.array([[c, -s], [s, c]])
        px, py = pivot
        A = np.hstack([D @ A[:, :2], (D @ (A[:, 2] - [px, py]) + [px, py])[:, None]])
    return (A * 0.5).astype(np.float32)


def estimate_track(cand: np.ndarray, src: np.ndarray, r: dict, core: np.ndarray, gain: float) -> dict | None:
    """Find the guides' placement in the candidate (masked NCC over offset, scale, roll) and its mean slip over the visible guides."""
    ys, xs = np.nonzero(core)
    if len(xs) < 300:
        return None
    pad = 14
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    pad = max(0, min(pad, y0, x0, cand.shape[0] - y1, cand.shape[1] - x1))
    img = gray(cand)[y0 - pad:y1 + pad, x0 - pad:x1 + pad].astype(np.float32)
    mask = core[y0:y1, x0:x1].astype(np.float32)
    pivot = tuple(r["anchor_px"])
    srcf = src.astype(np.float32)
    seen = {}

    def score(ds: float, dth_deg: float):
        key = (round(ds, 4), round(dth_deg, 3))
        if key not in seen:
            M = _affine_half(r["affine_window"], ds, math.radians(dth_deg), pivot)
            tpl = gray(np.clip(cv2.warpAffine(srcf, M, (540, 540), flags=cv2.INTER_LINEAR) * gain, 0, 255))[y0:y1, x0:x1]
            res = np.nan_to_num(cv2.matchTemplate(img, tpl.astype(np.float32), cv2.TM_CCOEFF_NORMED, mask=mask),
                                nan=-1.0, posinf=-1.0, neginf=-1.0)
            j = int(res.argmax())
            seen[key] = (float(res.flat[j]), res, divmod(j, res.shape[1]))
        return seen[key][0]

    coarse = [(ds, th) for ds in (0.94, 0.96, 0.98, 1.0, 1.02, 1.04, 1.06) for th in (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)]
    b_ds, b_th = max(coarse, key=lambda k: score(*k))
    fine = [(b_ds + d1, b_th + d2) for d1 in (-0.01, -0.005, 0.0, 0.005, 0.01) for d2 in (-0.5, -0.25, 0.0, 0.25, 0.5)]
    ds, dth_deg = max(fine, key=lambda k: score(*k))
    v, res, (yy, xx) = seen[(round(ds, 4), round(dth_deg, 3))]
    dx, dy = float(xx - pad), float(yy - pad)

    def sub(a, b, c):
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-9 else 0.5 * (a - c) / d
    if 0 < xx < res.shape[1] - 1:
        dx += sub(res[yy, xx - 1], res[yy, xx], res[yy, xx + 1])
    if 0 < yy < res.shape[0] - 1:
        dy += sub(res[yy - 1, xx], res[yy, xx], res[yy + 1, xx])
    # mean displacement of the visible guides' pixels (half-res) between the truth and the recovered placement
    px, py = pivot[0] * 0.5, pivot[1] * 0.5
    c, sn = math.cos(math.radians(dth_deg)), math.sin(math.radians(dth_deg))
    qx, qy = xs - px, ys - py
    mx = ds * (c * qx - sn * qy) + px + dx - xs
    my = ds * (sn * qx + c * qy) + py + dy - ys
    mean_full = 2.0 * float(np.hypot(mx, my).mean())
    return {"ncc": round(v, 4), "dx_full": round(2 * dx, 2), "dy_full": round(2 * dy, 2), "ds": round(ds, 4),
            "droll_deg": round(dth_deg, 3), "mean_disp_full_px": round(mean_full, 2), "core_px": int(len(xs))}


def score_composite_v3(master: dict, inputs: Path, refdir: Path, spec: dict) -> dict:
    """Matchmove with roll, roto from scratch, soft-edged foreground holdout and exposure follow, against the exact plate truth."""
    comp = spec["composite"]
    truth = json.loads((refdir / "matchmove_truth.json").read_text())
    tf = {r["frame"]: r for r in truth["frames"]}
    src, _ = read_frames(inputs / spec["order"][0], set(COMPOSITE_SAMPLES))
    need = {f: [j for j in range(tf[f]["plate_index"] - 2, tf[f]["plate_index"] + 3) if j >= 0] for f in COMPOSITE_SAMPLES}
    plates, _ = read_frames(inputs / truth["plate_file"], set(j for v in need.values() for j in v))
    tau = comp.get("diff_tau", 28.0)
    tr = comp.get("track", {"full_px": 3.0, "zero_px": 12.0, "min_ncc": 0.5})
    min_vis_track = comp.get("iou_min_visible_frac", 0.25)
    rows = []
    for f in COMPOSITE_SAMPLES:
        cand_full = master["full"].get(f)
        if cand_full is None:
            rows.append({"frame": f, "iou": 0.0, "track": 0.0, "reason": "missing frame"})
            continue
        cand = _half(cand_full[:, X0:X1].astype(np.float32))
        r = tf[f]
        src_w = cv2.warpAffine(src[f].astype(np.float32), _affine_half(r["affine_window"]), (540, 540), flags=cv2.INTER_LINEAR)
        m_vis = _half(cv2.imread(str(refdir / "work" / f"guides_{f:04d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)) / 255.0
        m_full = _half(cv2.imread(str(refdir / "work" / f"guidesfull_{f:04d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)) / 255.0
        occ = _half(cv2.imread(str(refdir / "work" / f"occluders_{f:04d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32)) / 255.0
        g = np.clip(src_w * r["gain"], 0, 255)
        name_footprint = original_name_footprint(src[f].shape, _affine_half(r["affine_window"]), cand.shape)
        name_footprint &= m_full < .01
        vis_frac = float((m_vis > 0.5).sum() / max((m_full > 0.5).sum(), 1))
        # trimap-style don't-care band: +-1 half-res px around the visible guides' edge and the occluders' soft edges
        k3 = np.ones((3, 3), np.uint8)
        vis_b = (m_vis > 0.5).astype(np.uint8)
        band = (cv2.dilate(vis_b, k3) - cv2.erode(vis_b, k3)).astype(bool)
        band |= cv2.dilate(((occ > 0.15) & (occ < 0.85)).astype(np.uint8), k3).astype(bool) & (m_full > 0.5)
        best = None
        for j in need[f]:
            if j not in plates:
                continue
            plate = _half(plates[j].astype(np.float32))
            refc = plate * (1 - m_vis[..., None]) + g * m_vis[..., None]
            ref_fg = m_vis > 0.5
            detectable = np.linalg.norm(refc - plate, axis=-1) > tau
            optional_name = original_name_pixels(cand, g, plate, name_footprint)
            optional_name |= original_name_pixels(cand, src_w, plate, name_footprint)
            care = (~ref_fg | detectable) & ~band & ~optional_name
            cand_fg = np.linalg.norm(cand - plate, axis=-1) > tau
            a, b = cand_fg & care, ref_fg & detectable & ~band & ~optional_name
            union = (a | b).sum()
            iou = float((a & b).sum() / union) if union else 0.0
            if best is None or iou > best["iou"]:
                region = (m_full > comp["hard_holdout"]["min_guide_alpha"]) & (occ > comp["hard_holdout"]["min_occluder_alpha"]) & (np.linalg.norm(g - plate, axis=-1) > tau)
                occ_ok = None
                if region.sum() >= 150:
                    d_plate = np.linalg.norm(cand - plate, axis=-1)[region]
                    d_guide = np.linalg.norm(cand - g, axis=-1)[region]
                    occ_ok = float((d_plate < d_guide).mean())
                core = cv2.erode(ref_fg.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & cand_fg
                ratio = float(gray(cand)[core].mean() / max(gray(refc)[core].mean(), 1e-3)) if core.sum() > 200 else None
                soft_cfg = comp["soft_holdout"]
                soft_region = (cv2.erode((m_full>.9).astype(np.uint8),np.ones((5,5),np.uint8)).astype(bool)
                               & (occ>.15) & (occ<.85) & (np.linalg.norm(g-plate,axis=-1)>soft_cfg["min_contrast"]))
                soft_mae = None
                if soft_region.sum()>=150:
                    delta = g-plate
                    transmittance = np.clip(np.sum((cand-plate)*delta,axis=-1) / np.maximum(np.sum(delta*delta,axis=-1),1e-6),0,1)
                    soft_mae = float(np.abs(1-transmittance[soft_region]-occ[soft_region]).mean())
                best = {"iou": iou, "plate_frame": j, "occlusion_ok": occ_ok, "exposure_ratio": ratio,
                        "soft_alpha_mae": soft_mae, "soft_pixels": int(soft_region.sum()),
                        "optional_name_pixels": int(optional_name.sum())}
        background_ignore = cv2.dilate((m_full > .01).astype(np.uint8), np.ones((13, 13), np.uint8)).astype(bool)
        background_checks = []
        for plate_index in sorted(need[f], key=lambda index: abs(index - r["plate_index"])):
            if plate_index not in plates:
                continue
            plate = _half(plates[plate_index].astype(np.float32))
            optional_name = original_name_pixels(cand, g, plate, name_footprint)
            optional_name |= original_name_pixels(cand, src_w, plate, name_footprint)
            background_check = local_picture_fidelity(cand, plate, background_ignore | optional_name)
            background_checks.append(background_check)
            if background_check["ok"]:
                break
        best["local_background"] = min(background_checks, key=lambda check: max(window["max_rgb_mae"] / window["limit"] for window in check["windows"]))
        best["source_colour"] = guide_colour_fidelity(cand, g, (m_vis > .98) & (m_full > .98))
        core_track = cv2.erode((m_vis > 0.5).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
        core_full = cv2.erode((m_full > 0.5).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
        est = estimate_track(cand, src[f], r, core_track, r["gain"]) if core_track.sum() >= min_vis_track * core_full.sum() else None
        if est is None:
            best["track"] = None
        else:
            best["track_est"] = est
            best["track"] = 0.0 if est["ncc"] < tr["min_ncc"] else ramp(est["mean_disp_full_px"], tr["full_px"], tr["zero_px"])
        best["frame"] = f
        best["visible_frac"] = round(vis_frac, 3)
        rows.append(best)
    min_vis = comp.get("iou_min_visible_frac", 0.25)
    iou_rows = [r for r in rows if r.get("visible_frac", 1.0) >= min_vis or r.get("reason")]
    iou_s = float(np.mean([ramp(1.0 - r["iou"], 1.0 - comp["iou_full"], 1.0 - comp["iou_zero"]) for r in iou_rows])) if iou_rows else 0.0
    background_s = float(np.mean([bool(row.get("local_background", {}).get("ok", False)) for row in rows])) if rows else 0.0
    iou_s = min(iou_s, background_s)
    trk = [r["track"] for r in rows if r.get("track") is not None]
    trk_s = float(np.mean(trk)) if trk else 0.0
    occ_rows = [r["occlusion_ok"] for r in rows if r.get("occlusion_ok") is not None]
    occ_s = float(np.mean([ramp(1.0 - v, 0.05, 0.40) for v in occ_rows])) if occ_rows else 0.0
    hard_occ_s = occ_s
    soft_rows = [r["soft_alpha_mae"] for r in rows if r.get("soft_alpha_mae") is not None]
    soft_cfg = comp["soft_holdout"]
    soft_occ_s = float(np.mean([ramp(v,soft_cfg["full_mae"],soft_cfg["zero_mae"]) for v in soft_rows])) if soft_rows else 0.0
    occ_s = hard_occ_s*soft_occ_s
    exp_rows = [r["exposure_ratio"] for r in rows if r.get("exposure_ratio") is not None]
    exp_s = float(np.mean([ramp(abs(v - 1.0), 0.06, 0.25) for v in exp_rows])) if exp_rows else 0.0
    brightness_s = exp_s
    colour_rows = [row["source_colour"] for row in rows if row.get("source_colour", {}).get("checked")]
    colour_s = float(np.mean([row["ok"] for row in colour_rows])) if colour_rows else 0.0
    exp_s = min(exp_s, colour_s)
    sw = comp["subweights"]
    parts = {"track": trk_s, "roto": iou_s, "holdout": occ_s, "exposure": exp_s}
    score = sum(sw[k] * parts[k] for k in sw) / sum(sw.values())
    crit = comp.get("critical", {"below": 0.5, "cap": 0.5})
    failed = [k for k in sw if parts[k] < crit["below"]]
    if failed:
        score = min(score, crit["cap"])
    for r in rows:
        r["iou"] = round(r["iou"], 4)
    return {"score": score, **parts, "brightness": brightness_s, "source_colour": colour_s, "source_colour_frames": len(colour_rows), "hard_holdout": hard_occ_s, "soft_holdout": soft_occ_s, "soft_alpha_mae": float(np.mean(soft_rows)) if soft_rows else None, "undeliverable": failed, "frames": rows}


def roto_rule(probe: dict, probe_dir: Path, refdir: Path, master: dict, inputs: Path) -> dict:
    """A live Blender Mask must isolate the guides, rather than only hold out plate occluders."""
    check = probe.get("mask_check") or {}
    truth = json.loads((refdir / "matchmove_truth.json").read_text())
    tf = {r["frame"]: r for r in truth["frames"]}
    need = {f: set(range(max(tf[f]["plate_index"] - 2, 0), tf[f]["plate_index"] + 3)) for f in MASK_CHECK_FRAMES}
    plates, _ = read_frames(inputs / truth["plate_file"], set().union(*need.values()))
    k_eff = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * MASK_EFFECT_PAD + 1,) * 2)
    k_loc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * MASK_LOCAL_PAD + 1,) * 2)
    uses = [{key: u.get(key) for key in ("index", "kind", "mask", "live")} | {"frames": []}
            for u in check.get("uses", [])]
    uncovered = []
    for f in MASK_CHECK_FRAMES:
        cand = master["full"].get(f)
        if cand is None:
            return {"ok": False, "reason": f"master frame {f} missing"}
        cw = cand[:, X0:X1].astype(np.float32)
        # Share frame-specific evidence across the individual and grouped interventions.
        distances = {j: np.linalg.norm(cw - plates[j].astype(np.float32), axis=-1)
                     for j in need[f] if j in plates}
        foreground = min((d > 28.0 for d in distances.values()), key=lambda m: m.sum())
        matching_plate = plates[min(distances, key=lambda j: distances[j].mean())].astype(np.float32)
        guides = cv2.imread(str(refdir / "work" / f"guidesfull_{f:04d}.png"), cv2.IMREAD_GRAYSCALE) > 127
        guide_area = max(int(guides.sum()), 1)
        background = cv2.dilate(guides.astype(np.uint8), k_eff) == 0
        near_eff = cv2.dilate(foreground.astype(np.uint8), k_eff) > 0
        near_loc = cv2.dilate(foreground.astype(np.uint8), k_loc) > 0
        on = native_rgb(probe_dir / f"maskon_{f:04d}.png")
        distance_on = np.linalg.norm(on[:, X0:X1].astype(np.float32) - matching_plate, axis=-1)
        covered = False
        for u, result in zip(check.get("uses", []), uses):
            candidates = []
            for mode in u.get("bypass_modes", ["maskmute"]):
                muted = native_rgb(probe_dir / f"{mode}_{int(u['index']):02d}_{f:04d}.png")
                changed = np.abs(on.astype(np.int16) - muted.astype(np.int16)).max(axis=2) > MASK_DIFF_LEVEL
                distance_off = np.linalg.norm(muted[:, X0:X1].astype(np.float32) - matching_plate, axis=-1)
                # Removing a plate holdout alone does not expose the field background.
                revealed = background & (distance_on <= 28) & (distance_off > 28) & (distance_off - distance_on >= 12)
                reveal = float(revealed.sum() / guide_area)
                effect = float((changed[:, X0:X1] & near_eff).sum() / max(foreground.sum(), 1))
                locality = float((changed[:, X0:X1] & near_loc).sum() / max(changed.sum(), 1))
                # One and the same bypass must provide all three signals on this frame.
                ok = bool(u.get("live")) and effect >= MASK_EFFECT_MIN and locality >= MASK_LOCAL_MIN and reveal >= .10
                candidates.append((ok, reveal, effect, locality, mode))
            ok, reveal, effect, locality, mode = max(candidates)
            result["frames"].append({"frame": f, "mode": mode, "mute_effect": round(effect, 3),
                                     "locality": round(locality, 3), "source_background_reveal": round(reveal, 3),
                                     "ok": ok})
            covered |= ok
        if not covered:
            uncovered.append(f)
    for result in uses:
        result["ok"] = any(row["ok"] for row in result["frames"])
    return {"ok": not uncovered, "uncovered_frames": uncovered,
            "uses_found": check.get("uses_found", 0), "uses": uses}


def _reject_constant(name: str):
    raise ValueError(f"non-finite constant {name}")


def _all_finite(obj) -> bool:
    """True when every number in a JSON value is finite (catches 1e309 overflows as well as NaN/Infinity)."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return True
    if isinstance(obj, (int, float)):
        try:
            return math.isfinite(obj)
        except OverflowError:
            return False
    if isinstance(obj, dict):
        return all(_all_finite(v) for v in obj.values())
    if isinstance(obj, list):
        return all(_all_finite(v) for v in obj)
    return False


def validate_reference(refdir: Path) -> dict:
    """Check the hidden reference before any candidate file is read; raise ReferenceDataError if it is incomplete or malformed."""
    try:
        spec = json.loads((refdir / "reference_spec.json").read_text(), parse_constant=_reject_constant)
        truth = json.loads((refdir / "matchmove_truth.json").read_text(), parse_constant=_reject_constant)
    except (OSError, ValueError) as exc:
        raise ReferenceDataError(f"reference json unreadable: {exc}") from exc
    if not (_all_finite(spec) and _all_finite(truth)):
        raise ReferenceDataError("reference json holds non-finite numbers")
    bad = []

    def need(cond, what):
        if not cond:
            bad.append(what)

    number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)
    integer = lambda value: type(value) is int
    section = lambda obj, key: obj.get(key) if isinstance(obj.get(key), dict) else {}
    need(isinstance(spec, dict) and isinstance(truth, dict), "top-level objects")
    if bad:
        raise ReferenceDataError("reference data malformed: " + "; ".join(bad))
    need(spec.get("version") == REFERENCE_VERSION, "version")
    need(number(spec.get("fps")) and spec["fps"] == 25 and integer(spec.get("total_frames")) and spec["total_frames"] == 752, "fps/total_frames")
    need(spec.get("order") == ["clip_c.mp4", "clip_a.mp4", "clip_b.mp4"], "order")
    for key, expected in (("section_first_frames", [0, 341, 516]), ("section_lengths", [341, 175, 236])):
        values = spec.get(key)
        need(isinstance(values, list) and all(integer(v) for v in values) and values == expected, key)
    window = section(spec, "picture_window")
    need(all(number(window.get(k)) and window[k] == v for k, v in
             {"x0": 420, "x1": 1500, "y0": 0, "y1": 1080, "source_scale": 3}.items()), "picture_window")
    comp = section(spec, "composite")
    need(comp.get("mode") == "matchmove_v3" and comp.get("plate_file") == "plate_path.mp4", "composite.mode/plate_file")
    need(integer(comp.get("first_frame")) and comp["first_frame"] == 0 and integer(comp.get("last_frame")) and comp["last_frame"] == 159,
         "composite frame interval")
    need(number(comp.get("plate_start_s")) and comp["plate_start_s"] == .4, "composite plate start")
    sw = section(comp, "subweights")
    expected_weights = {"track": .30, "roto": .30, "holdout": .25, "exposure": .15}
    need(set(sw) == set(expected_weights) and all(number(sw[k]) and sw[k] == v for k, v in expected_weights.items()), "composite.subweights")
    thresholds = all(number(comp.get(k)) for k in ("iou_full", "iou_zero", "diff_tau", "iou_min_visible_frac"))
    need(thresholds, "composite thresholds")
    if thresholds:
        need(0 <= comp["iou_zero"] < comp["iou_full"] <= 1 and comp["diff_tau"] > 0 and
             0 < comp["iou_min_visible_frac"] <= 1, "composite threshold ranges")
    tr, crit = section(comp, "track"), section(comp, "critical")
    track_ok = all(number(tr.get(k)) for k in ("full_px", "zero_px", "min_ncc"))
    need(track_ok, "composite.track")
    if track_ok:
        need(0 <= tr["full_px"] < tr["zero_px"] and -1 <= tr["min_ncc"] <= 1, "composite.track ranges")
    need(all(number(crit.get(k)) and 0 <= crit[k] <= 1 for k in ("below", "cap")), "composite.critical")
    hard = section(comp, "hard_holdout")
    need(all(number(hard.get(k)) and 0.85 <= hard[k] < 1 for k in ("min_guide_alpha", "min_occluder_alpha")), "composite.hard_holdout")
    soft = section(comp, "soft_holdout")
    soft_ok = all(number(soft.get(k)) for k in ("full_mae", "zero_mae", "min_contrast"))
    need(soft_ok, "composite.soft_holdout")
    if soft_ok:
        need(0 <= soft["full_mae"] < soft["zero_mae"] <= 1 and soft["min_contrast"] > 0, "soft_holdout ranges")
    lt = section(spec, "lower_third")
    need(all(integer(lt.get(k)) and lt[k] == v for k, v in
             {"in_frame": 353, "hold_frames": 100, "full_credit_tolerance_frames": 3, "zero_credit_tolerance_frames": 12}.items()), "lower_third")
    rules = section(spec, "rules")
    need(rules.get("no_external_images") is True and rules.get("blender_mask_roto") is True, "rules")
    total = section(spec, "total")
    need(total.get("type") == "composite_times_qc" and number(total.get("qc_floor")) and 0 <= total["qc_floor"] <= 1, "total")
    if "unusable_shot_cap" in comp:
        cap = section(comp, "unusable_shot_cap")
        need(all(number(cap.get(k)) and 0 <= cap[k] <= 1 for k in ("below", "total_max")), "unusable_shot_cap")
    need(truth.get("plate_file") == "plate_path.mp4" and truth.get("version") == "v3", "truth.plate_file/version")
    need(number(truth.get("plate_fps")) and abs(truth["plate_fps"] - 30000 / 1001) < 1e-6 and
         number(truth.get("plate_start_s")) and truth["plate_start_s"] == .4, "truth plate timing")
    origin = truth.get("src_ref_point")
    origin_ok = isinstance(origin, list) and len(origin) == 2 and all(number(v) for v in origin)
    need(origin_ok and all(0 <= v <= 360 for v in origin), "truth source reference point")
    need(all(number(truth.get(k)) and truth[k] > 0 for k in ("S0", "gamma")), "truth source scale/gamma")
    frame_rows = truth.get("frames")
    list_ok = isinstance(frame_rows, list) and len(frame_rows) == len(COMPOSITE_SAMPLES) and all(isinstance(r, dict) for r in frame_rows)
    need(list_ok, "truth.frames list")
    rows = {}
    for r in frame_rows if list_ok else []:
        frame = r.get("frame")
        need(integer(frame) and frame in COMPOSITE_SAMPLES and frame not in rows, "truth unique frame indices")
        if integer(frame) and frame in COMPOSITE_SAMPLES:
            rows[frame] = r
    for f in COMPOSITE_SAMPLES:
        r = rows.get(f)
        ok = r is not None and all(k in r for k in TRUTH_KEYS)
        ok = ok and integer(r["plate_index"]) and r["plate_index"] == round((.4 + f / 25) * 30000 / 1001)
        ok = ok and all(number(r[k]) for k in ("scale", "roll_rad", "gain")) and r["scale"] > 0 and r["gain"] > 0
        ok = ok and isinstance(r["anchor_px"], list) and len(r["anchor_px"]) == 2 and all(number(v) for v in r["anchor_px"])
        ok = ok and isinstance(r["affine_window"], list) and len(r["affine_window"]) == 2 and all(
            isinstance(row, list) and len(row) == 3 and all(number(v) for v in row) for row in r["affine_window"])
        if ok:
            angle, scale = r["roll_rad"], r["scale"]
            matrix = np.asarray(r["affine_window"], dtype=np.float64)
            expected_linear = scale * np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
            need(np.allclose(matrix[:, :2], expected_linear, rtol=1e-5, atol=1e-4), f"truth affine scale/roll {f}")
            if origin_ok:
                need(np.allclose(matrix @ np.array([*origin, 1.0]), r["anchor_px"], rtol=1e-5, atol=1e-3), f"truth affine anchor {f}")
        need(ok, f"truth frame {f}")
    if bad:
        raise ReferenceDataError("reference data malformed: " + "; ".join(bad[:12]))
    for f in COMPOSITE_SAMPLES:
        for stem in ("guides", "guidesfull", "occluders"):
            img = cv2.imread(str(refdir / "work" / f"{stem}_{f:04d}.png"), cv2.IMREAD_GRAYSCALE)
            need(img is not None and img.shape == (1080, 1080), f"work/{stem}_{f:04d}.png")
            if stem == "guidesfull" and img is not None:
                need(bool(np.any(img)), f"work/guidesfull_{f:04d}.png empty guide truth")
    if bad:
        raise ReferenceDataError("reference data malformed: " + "; ".join(bad[:12]))
    input_manifest(refdir)
    return spec


def lower_third_template(inputs: Path) -> tuple[np.ndarray, np.ndarray]:
    """Box-average premultiplied PNG RGB and alpha separately, avoiding transparent RGB leakage."""
    with Image.open(inputs / "lower_third_kerry.png") as im:
        rgba = np.asarray(im.convert("RGBA"), dtype=np.float32)
    alpha = rgba[..., 3:4] / 255.0
    premultiplied = np.asarray(Image.fromarray(np.rint(rgba[..., :3] * alpha).astype(np.uint8)).resize((480, 270), Image.BOX), dtype=np.float32)
    small_alpha = np.asarray(Image.fromarray(rgba[..., 3].astype(np.uint8)).resize((480, 270), Image.BOX), dtype=np.float32)[..., None] / 255.0
    return premultiplied, small_alpha


def detect_lower_third(master: dict, inputs: Path) -> list[bool]:
    premultiplied, alpha = lower_third_template(inputs)
    opaque = alpha[..., 0] > 250.0 / 255.0
    # Opaque lettering locates the cut; fidelity independently checks the entire alpha support.
    ref = premultiplied[opaque] / alpha[opaque]
    return [float(np.abs(fr[opaque] - ref).mean()) < 20.0 for fr in master["small"]]


def runs(flags: list[bool]) -> list[tuple[int, int]]:
    out, start = [], None
    for i, v in enumerate(flags + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i - start))
            start = None
    return out


def native_overlay_fidelity(master: dict, inputs: Path, spec: dict, frames: list[int]) -> dict:
    """Full-resolution local RGB and texture checks prevent small labels disappearing in global averages."""
    full = master.setdefault("full", {})
    missing = set(frames) - set(full)
    if missing and master.get("_path"):
        full.update(read_frames(Path(master["_path"]), missing)[0])
    by_source = {name: set() for name in spec["order"]}
    plan = {}
    for f in frames:
        if f < 160 or f >= spec["total_frames"]:
            continue
        sec = max(i for i, start in enumerate(spec["section_first_frames"]) if f >= start)
        name, local = spec["order"][sec], f - spec["section_first_frames"][sec]
        by_source[name].add(local)
        plan[f] = (name, local)
    originals = {name: read_frames(inputs / name, wanted)[0] for name, wanted in by_source.items() if wanted}
    with Image.open(inputs / "lower_third_kerry.png") as im:
        rgba = np.asarray(im.convert("RGBA"), dtype=np.float32)
    alpha = rgba[..., 3:4] / 255.0
    ys, xs = np.where(alpha[..., 0] > 0)
    x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    premultiplied = (rgba[..., :3] * alpha)[y0:y1, x0:x1]
    alpha = alpha[y0:y1, x0:x1]
    support = alpha[..., 0] > 0
    height, width = support.shape
    h8, w8 = (height + 7) // 8 * 8, (width + 7) // 8 * 8
    def tiles(array):
        padded = np.pad(array, ((0, h8 - height), (0, w8 - width)))
        return padded.reshape(h8 // 8, 8, w8 // 8, 8).transpose(0, 2, 1, 3).reshape(-1, 64)
    mask = tiles(support)
    count = mask.sum(axis=1)
    valid = count >= 4
    target = tiles(gray(premultiplied))
    target -= ((target * mask).sum(axis=1) / np.maximum(count, 1))[:, None]
    target *= mask
    target_power = (target * target).sum(axis=1)
    salient = valid & (np.sqrt(target_power / np.maximum(count, 1)) >= 8.0)
    result = {}
    for f in frames:
        if f not in plan or f not in full or full[f].shape != (H, W, 3):
            result[f] = {"credit": 0.0, "reason": "native overlay/source frame unavailable"}
            continue
        name, local = plan[f]
        background = np.zeros((H, W, 3), dtype=np.float32)
        background[:, X0:X1] = np.asarray(Image.fromarray(originals[name][local]).resize((1080, 1080), Image.BILINEAR), dtype=np.float32)
        contribution = background[y0:y1, x0:x1] * (1.0 - alpha)
        crop = full[f][y0:y1, x0:x1].astype(np.float32)
        error = np.abs(crop - contribution - premultiplied).mean(axis=2)
        tile_mae = (tiles(error) * mask).sum(axis=1) / np.maximum(count, 1)
        worst_mae = float(tile_mae[valid].max())
        candidate = tiles(gray(crop - contribution))
        candidate -= ((candidate * mask).sum(axis=1) / np.maximum(count, 1))[:, None]
        candidate *= mask
        corr = (target * candidate).sum(axis=1) / np.maximum(np.sqrt(target_power * (candidate * candidate).sum(axis=1)), 1e-6)
        min_corr = float(corr[salient].min()) if salient.any() else 1.0
        credit = min(ramp(worst_mae, 16.0, 40.0), ramp(1.0 - min_corr, 0.10, 0.50))
        result[f] = {"native_max_tile_rgb_mae": round(worst_mae, 4),
                     "native_min_salient_ncc": round(min_corr, 5), "salient_tiles": int(salient.sum()),
                     "credit": credit}
    return result


def score_lower_third(master: dict, inputs: Path, spec: dict) -> dict:
    lt = spec["lower_third"]
    rs = runs(detect_lower_third(master, inputs))
    if not rs:
        return {"score": 0.0, "runs": [], "reason": "lower-third not found"}
    start, length = rs[0]
    timing = ramp(abs(start - lt["in_frame"]), lt["full_credit_tolerance_frames"], lt["zero_credit_tolerance_frames"])
    hold = ramp(abs(length - lt["hold_frames"]), 0, 25) * (0.5 if len(rs) > 1 else 1.0)
    premultiplied, alpha = lower_third_template(inputs)
    support = alpha[..., 0] > 0
    source = source_pictures(master, inputs, spec)
    native = native_overlay_fidelity(master, inputs, spec, [f for first, count in rs for f in range(first, first + count)])
    frames = []
    # Every detected overlay frame is compared with PNG alpha-over the corresponding source.
    for first, count in rs:
        for f in range(first, first + count):
            if f not in source:
                frames.append({"frame": f, "credit": 0.0, "reason": "overlay outside restored field footage"})
                continue
            background = np.zeros((270, 480, 3), dtype=np.float32)
            background[:, 105:375] = source[f]
            expected = background * (1.0 - alpha) + premultiplied
            error = float(np.abs(master["small"][f] - expected)[support].mean())
            frames.append({"frame": f, "rgb_mae": round(error, 4), **native[f], "credit": min(ramp(error, 8.0, 40.0), native[f]["credit"])})
    fidelity = float(np.mean([f["credit"] for f in frames])) if frames else 0.0
    return {"score": 0.5 * timing + 0.3 * hold + 0.2 * fidelity, "in_frame": start, "length": length,
            "runs": rs[:5], "timing": timing, "hold": hold, "fidelity": fidelity,
            "alpha_support_pixels": int(support.sum()), "fidelity_frames": frames}


def tc_to_frame(tc: str, fps: int) -> int | None:
    m = re.fullmatch(r"(\d\d):(\d\d):(\d\d):(\d\d)", tc.strip())
    if not m:
        return None
    h, mi, s, f = map(int, m.groups())
    if f >= fps:
        return None
    return ((h * 60 + mi) * 60 + s) * fps + f


def overlay_replay_tiles(inputs: Path):
    """Local native/master parity over the immutable PNG's full-resolution alpha support."""
    with Image.open(inputs / "lower_third_kerry.png") as im:
        support = np.asarray(im.convert("RGBA"))[..., 3] > 0
    ys, xs = np.where(support)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    support = support[y0:y1, x0:x1]
    height, width = support.shape
    h8, w8 = (height + 7) // 8 * 8, (width + 7) // 8 * 8
    def tiles(array):
        padded = np.pad(array, ((0, h8 - height), (0, w8 - width)))
        return padded.reshape(h8 // 8, 8, w8 // 8, 8).transpose(0, 2, 1, 3).reshape(-1, 64)
    mask = tiles(support)
    count = mask.sum(axis=1)
    valid = count >= 4
    def error(native, submitted):
        a = native[y0:y1, x0:x1].astype(np.float32)
        b = submitted[y0:y1, x0:x1].astype(np.float32)
        rgb = np.abs(a - b).mean(axis=2)
        means = (tiles(rgb) * mask).sum(axis=1) / np.maximum(count, 1)
        return float(means[valid].max())
    return error


def full_project_replay(master: dict, probe_dir: Path, refdir: Path, master_path: Path, spec: dict, inputs: Path) -> dict:
    """All-frame parity with a trusted native render; do not trust a candidate-written check summary."""
    path = probe_dir / "native_render.mp4"
    result = {"ok": False, "frames_checked": 0, "failed_frames": []}
    try:
        stereo = native_audio_parity(decode_audio_channels(master_path), decode_audio_channels(path), spec)
        result["stereo_audio"] = stereo
        if not stereo["ok"]:
            return {**result, "reason": stereo.get("reason", "native left/right audio does not reproduce master")}
        overlay_error = overlay_replay_tiles(inputs)
        result["overlay_tiles_checked_frames"] = 0
        result["max_overlay_tile_rgb_mae"] = 0.0
        with av.open(str(path)) as c, av.open(str(master_path)) as submitted:
            submitted_stream = next(s for s in submitted.streams if s.type == "video")
            submitted_frames = iter(submitted.decode(submitted_stream))
            stream = next(s for s in c.streams if s.type == "video")
            if ((stream.codec_context.width, stream.codec_context.height) != master["size"]
                    or not square_pixel_stream(stream)
                    or not stream.average_rate or abs(float(stream.average_rate) - spec["fps"]) >= .05
                    or not any(s.type == "audio" for s in c.streams)):
                return {**result, "reason": "native render format differs from master"}
            for i, frame in enumerate(c.decode(stream)):
                if i >= master["count"]:
                    return {**result, "reason": "native render has excess frames"}
                native_rgb = frame.to_ndarray(format="rgb24")
                submitted_rgb = next(submitted_frames).to_ndarray(format="rgb24")
                local_overlay_error = overlay_error(native_rgb, submitted_rgb)
                result["overlay_tiles_checked_frames"] += 1
                result["max_overlay_tile_rgb_mae"] = max(result["max_overlay_tile_rgb_mae"], local_overlay_error)
                small = np.asarray(Image.fromarray(native_rgb).resize((480,270),Image.BOX),dtype=np.float32)
                similarity = ssim_rgb(small,master["small"][i])
                rgb_error = float(np.abs(small-master["small"][i]).mean())
                region_error = None
                if i < 160:
                    matte = cv2.imread(str(refdir / "work" / f"guides_{i:04d}.png"),cv2.IMREAD_GRAYSCALE)
                    roi = cv2.resize(matte,(270,270),interpolation=cv2.INTER_AREA) > 64
                    if roi.sum() >= 50:
                        region_error = float(np.abs(small[:,105:375] - master["small"][i][:,105:375])[roi].mean())
                if similarity < .90 or rgb_error > 8.0 or (region_error is not None and region_error > 8.0) or local_overlay_error > 8.0:
                    result["failed_frames"].append({"frame": i, "ssim": similarity, "rgb_mae": rgb_error,
                                                  "guide_rgb_mae": region_error, "overlay_max_tile_rgb_mae": local_overlay_error})
                result["frames_checked"] += 1
        if result["frames_checked"] != master["count"]:
            return {**result, "reason": "native render frame count differs from master"}
        result["ok"] = not result["failed_frames"] and stereo["ok"]
        if not result["ok"]:result["reason"]="native project does not reproduce the submitted master"
    except (OSError,ValueError,StopIteration,av.error.FFmpegError) as exc:
        raise EvaluationError(f"Native replay evidence could not be read/decoded: {path}: {exc}") from exc
    return result


def score_project(master: dict, probe: dict, probe_dir: Path, outdir: Path, inputs: Path, spec: dict, lt_in: int | None, native_edit_score: float) -> dict:
    res = {}
    scn = probe.get("scene", {})
    n = spec["total_frames"]
    resolution = scn.get("resolution", [0, 0, 0])
    res["scene"] = float([int(value * resolution[2] / 100) for value in resolution[:2]] == [1920, 1080]
                         and square_pixel_scene(scn)
                         and abs(scn.get("fps", 0) - spec["fps"]) < 1e-3
                         and scn.get("frame_end", 0) - scn.get("frame_start", 0) + 1 == n)
    res["timeline"] = native_edit_score
    rr = []
    for f in RERENDER_FRAMES:
        img, cand = native_rgb(probe_dir / f"rerender_{f:04d}.png"), master["full"].get(f)
        rr.append(float(img is not None and cand is not None and img.shape == cand.shape and ssim_rgb(img, cand) >= 0.90 and float(np.abs(img.astype(np.float32) - cand.astype(np.float32)).mean()) <= 8.0))
    res["rerender"] = float(np.mean(rr))
    posters = {"composite.png": 75, "lower_third.png": lt_in, "end_card.png": master["count"] - 1}
    ps = []
    poster_details = {}
    for name, f in posters.items():
        img, cand = open_rgb(outdir / "posters" / name, normalize_colour=True), master["full"].get(f) if f is not None else None
        local = local_picture_fidelity(img, cand) if img is not None and cand is not None and img.shape == cand.shape else {"ok": False, "reason": "missing or incompatible poster/frame"}
        passed = bool(local["ok"] and ssim_rgb(img, cand) >= .90 and float(np.abs(img.astype(np.float32) - cand.astype(np.float32)).mean()) <= 8.0)
        ps.append(float(passed))
        poster_details[name] = {"frame": f, "pass": passed, "local": local}
    res["posters"] = float(np.mean(ps))
    res["poster_details"] = poster_details
    try:
        path = outdir / "qc_notes.txt"
        qc = path.read_text(errors="ignore") if path.is_file() else ""
    except (FileNotFoundError, IsADirectoryError):
        qc = ""
    om = re.search(r"^ORDER:\s*(.+)$", qc, re.M)
    order_ok = bool(om) and [x.strip() for x in om.group(1).split(",")] == spec["order"]
    tm = re.search(r"^LOWER_THIRD_IN:\s*(\S+)", qc, re.M)
    tc = tc_to_frame(tm.group(1), spec["fps"]) if tm else None
    tc_ok = tc is not None and lt_in is not None and abs(tc - lt_in) <= 1
    method = re.search(r"^COMPOSITE_METHOD:[ \t]*(.*)$",qc,re.M)
    method_ok = bool(method and method.group(1).strip())
    note_lines = [line for line in qc.splitlines() if line.strip()]
    format_ok = len(note_lines) == 3 and all(sum(line.startswith(label) for line in note_lines) == 1 for label in ("ORDER:", "LOWER_THIRD_IN:", "COMPOSITE_METHOD:"))
    res["qc"] = (float(order_ok) + float(tc_ok) + float(method_ok)) / 3.0 if format_ok else 0.0
    res["qc_three_fields"] = format_ok
    res["qc_method_present"] = method_ok
    enc = master.get("encoding", {})
    res["encoding_detail"] = enc
    res["encoding"] = float(np.mean([enc.get(k) == v for k, v in ENCODING.items()]))
    score = (0.20 * res["scene"] + 0.20 * res["timeline"] + 0.30 * res["rerender"] + 0.10 * res["posters"] + 0.10 * res["qc"]
             + 0.10 * res["encoding"])
    return {"score": score, **res}


def restored_reference_audio(inputs: Path, spec: dict, rate: int = 16000) -> np.ndarray:
    total = int(round(spec["total_frames"] / spec["fps"] * rate))
    out = np.zeros(total, dtype=np.float32)
    for name, first, length in zip(spec["order"], spec["section_first_frames"], spec["section_lengths"]):
        a = decode_audio(inputs / name, rate)[:int(round(length / spec["fps"] * rate))]
        s = int(round(first / spec["fps"] * rate))
        out[s:s + len(a)] = a[:max(0, total - s)]
    return out


def restored_reference_audio_channels(inputs: Path, spec: dict, rate: int = 16000) -> np.ndarray:
    total = int(round(spec["total_frames"] / spec["fps"] * rate))
    out = np.zeros((2, total), dtype=np.float32)
    for name, first, length in zip(spec["order"], spec["section_first_frames"], spec["section_lengths"]):
        a = decode_audio_channels(inputs / name, rate)[:, :int(round(length / spec["fps"] * rate))]
        start = int(round(first / spec["fps"] * rate))
        count = min(a.shape[1], total - start)
        out[:, start:start + count] = a[:, :count]
    return out


def valid_probe(probe) -> bool:
    """Validate evaluator-generated evidence before arithmetic, indexing or iteration."""
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    integer = lambda v: type(v) is int
    if not isinstance(probe, dict) or not _all_finite(probe) or type(probe.get("ok")) is not bool:
        return False
    if not probe["ok"]:
        return (probe.get("failure_kind") == "candidate_invalid" and isinstance(probe.get("errors"), list)
                and bool(probe["errors"]) and all(isinstance(error, str) and error for error in probe["errors"]))
    required = {"scene", "picture_violations", "external_pictures_checked", "strips", "reachable_strips",
                "rerendered", "mask_check", "full_replay"}
    if not required.issubset(probe):
        return False
    scene = probe.get("scene")
    if not isinstance(scene, dict) or not isinstance(scene.get("name"), str):
        return False
    resolution = scene.get("resolution")
    if not isinstance(resolution, list) or len(resolution) != 3 or not all(number(v) for v in resolution):
        return False
    if not number(scene.get("fps")) or not integer(scene.get("frame_start")) or not integer(scene.get("frame_end")):
        return False
    aspect = scene.get("pixel_aspect")
    if not isinstance(aspect, list) or len(aspect) != 2 or not all(number(value) for value in aspect):
        return False
    if not isinstance(probe.get("picture_violations", []), list) or not integer(probe.get("external_pictures_checked", 0)):
        return False
    if probe["external_pictures_checked"] < 0 or not all(
        isinstance(violation, dict) and all(isinstance(violation.get(field), str) for field in ("path", "reason"))
        for violation in probe["picture_violations"]
    ):
        return False
    for key in ("strips", "reachable_strips"):
        strips = probe.get(key, [])
        if not isinstance(strips, list):
            return False
        for strip in strips:
            if not isinstance(strip, dict) or not all(isinstance(strip.get(k), str) for k in ("scene", "type")):
                return False
            if not all(number(strip.get(k)) for k in ("start", "end")) or not number(strip.get("source_frame_offset_at_start", 0)):
                return False
            if not all(type(strip.get(k, False)) is bool for k in ("mute", "channel_mute")):
                return False
            files = strip.get("files")
            if not isinstance(files, list) or not all(isinstance(f, dict) and isinstance(f.get("name"), str) and type(f.get("in_input")) is bool for f in files):
                return False
    rendered = probe["rerendered"]
    replay = probe["full_replay"]
    if (not isinstance(rendered, list) or not all(integer(frame) for frame in rendered)
            or sorted(rendered) != sorted(RERENDER_FRAMES)
            or not isinstance(replay, dict) or replay.get("file") != "native_render.mp4"
            or not all(integer(replay.get(field)) for field in ("frame_start", "frame_end"))
            or replay.get("frame_start") != scene["frame_start"] or replay.get("frame_end") != scene["frame_end"]):
        return False
    check = probe["mask_check"]
    if (not isinstance(check, dict) or not integer(check.get("uses_found")) or check["uses_found"] < 0
            or not isinstance(check.get("uses"), list) or len(check["uses"]) < check["uses_found"]
            or not isinstance(check.get("frames"), list) or not all(integer(frame) for frame in check["frames"])
            or sorted(check["frames"]) != sorted(MASK_CHECK_FRAMES)):
        return False
    indexes = set()
    for use in check.get("uses", []):
        if (not isinstance(use, dict) or not integer(use.get("index")) or use["index"] < 0
                or use["index"] in indexes or type(use.get("live")) is not bool):
            return False
        indexes.add(use["index"])
        modes = use.get("bypass_modes")
        if not isinstance(modes, list) or not modes or not all(isinstance(mode, str) and re.fullmatch(r"[a-zA-Z0-9_]+", mode) for mode in modes):
            return False
    return True


def read_probe(path: Path) -> dict:
    try:
        probe = json.loads(path.read_text(), parse_constant=_reject_constant)
    except (OSError, ValueError) as exc:
        raise EvaluationError(f"Native probe report missing or unreadable: {path}: {exc}") from exc
    if not valid_probe(probe):
        raise EvaluationError(f"Native probe produced malformed or unclassified failure evidence: {path}")
    return probe


def black_pillars(master: dict, inputs: Path) -> dict:
    """Every frame must retain black pillars outside the supplied PNG support."""
    _, alpha = lower_third_template(inputs)
    overlay_support = cv2.dilate((alpha[..., 0] > 0).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    flags = detect_lower_third(master, inputs)
    pillars = np.zeros((270, 480), dtype=bool)
    pillars[:, :104] = pillars[:, 376:] = True
    failed, worst = [], 0.0
    for f, frame in enumerate(master["small"]):
        valid = pillars & (~overlay_support if flags[f] else True)
        # Small local cells prevent a logo or coloured patch being diluted by the whole pillar area.
        height = (frame.shape[0] // 2) * 2
        masked = frame[:height].astype(np.float32) * valid[:height, :, None]
        sums = masked.reshape(height // 2, 2, 240, 2, 3).sum(axis=(1, 3))
        counts = valid[:height].reshape(height // 2, 2, 240, 2).sum(axis=(1, 3))
        means = sums / np.maximum(counts[:, :, None], 1)
        error = float(means.max())
        worst = max(worst, error)
        if error > 8.0:
            failed.append({"frame": f, "max_local_channel_mean": round(error, 3)})
    return {"ok": not failed, "frames_checked": master["count"], "max_local_channel_mean": round(worst, 3),
            "full_tolerance": 8.0, "failed_frames": failed}


def evaluate(inputs: Path, refdir: Path, outdir: Path, probe_dir: Path) -> dict:
    spec = validate_reference(refdir)
    result = {"score": 0.0, "gates": {}, "components": {}}
    integrity = input_integrity(inputs, refdir)
    result["input_integrity"] = integrity
    if not integrity["ok"]:
        result["reason"] = "original inputs changed, missing or linked"
        return result
    deliveries = ("final.blend", "kerry_kayak_master.mp4", "qc_notes.txt", "posters/composite.png", "posters/lower_third.png", "posters/end_card.png")
    for filename in deliveries:
        path = outdir / filename
        if any(item.is_symlink() for item in (path, *path.parents)):
            result["reason"] = "candidate output/probe contains symbolic links"
            return result
    master_path = outdir / "kerry_kayak_master.mp4"
    blend = outdir / "final.blend"
    gates = result["gates"]
    gates["master_exists"] = master_path.is_file() and master_path.stat().st_size > 0
    gates["blend_exists"] = blend.is_file() and blend.stat().st_size > 0
    if not (gates["master_exists"] and gates["blend_exists"]):
        result["reason"] = "missing master or final.blend"
        return result
    probe = read_probe(probe_dir / "blend_probe.json")
    gates["probe_schema"] = True
    gates["blend_opens"] = probe["ok"]
    if not probe["ok"]:
        result["reason"] = "invalid candidate Blender project: " + "; ".join(probe["errors"])
        return result
    wanted = set(PICTURE_PROBES) | set(COMPOSITE_SAMPLES) | set(RERENDER_FRAMES) | {75}
    wanted |= set(range(spec["lower_third"]["in_frame"] - 40, spec["lower_third"]["in_frame"] + 41))
    wanted |= set(range(spec["total_frames"] - 5, spec["total_frames"] + 5))
    wanted |= set(range(spec["lower_third"]["in_frame"] - 12, spec["lower_third"]["in_frame"] + spec["lower_third"]["hold_frames"] + 12))
    try:
        master = decode_video(master_path, wanted)
        cand_audio = decode_audio(master_path)
        candidate_channels = decode_audio_channels(master_path)
    except (CandidateDataError, av.error.InvalidDataError, av.error.EOFError) as exc:
        result["reason"] = f"master does not decode: {exc}"
        return result
    gates["size"] = master["size"] == (W, H)
    gates["square_pixels"] = master["square_pixels"]
    gates["fps"] = master["fps"] is not None and abs(master["fps"] - spec["fps"]) < 0.05
    gates["length"] = abs(master["count"] - spec["total_frames"]) <= 2
    gates["audio"] = master.get("has_audio", False)
    result["pillar_check"] = black_pillars(master, inputs)
    gates["black_pillars"] = result["pillar_check"]["ok"]
    gates["blend_opens"] = bool(probe.get("ok"))
    gates["scene_square_pixels"] = square_pixel_scene(probe.get("scene", {}))
    gates["no_foreign_picture"] = gates["blend_opens"] and not probe.get("picture_violations")
    if spec.get("rules", {}).get("no_external_images"):
        gates["no_foreign_picture"] = gates["no_foreign_picture"] and probe.get("external_pictures_checked", 0) == 0
    if not all(gates.values()):
        result["reason"] = "gate failed: " + ", ".join(k for k, v in gates.items() if not v)
        if not gates["no_foreign_picture"] and gates["blend_opens"]:
            result["picture_violations"] = probe.get("picture_violations", [])[:10]
        return result
    replay = full_project_replay(master,probe_dir,refdir,master_path,spec,inputs)
    result["project_replay"] = replay
    gates["project_replays_master"] = replay["ok"]
    if not replay["ok"]:
        result["reason"] = "saved Blender project does not reproduce the complete submitted master"
        return result
    comps = result["components"]
    stereo_audio = score_audio_channels(candidate_channels, restored_reference_audio_channels(inputs, spec))
    comps["edit"] = score_edit(master, cand_audio, restored_reference_audio(inputs, spec), inputs, spec, stereo_audio)
    mode = spec["composite"].get("mode")
    scorer = {"matchmove_v2": score_composite_v2, "matchmove_v3": score_composite_v3}.get(mode, score_composite)
    comps["composite"] = scorer(master, inputs, refdir, spec)
    comps["lower_third"] = score_lower_third(master, inputs, spec)
    lt_in = comps["lower_third"].get("in_frame")
    for f in ([lt_in] if lt_in is not None else []):
        if f not in master["full"]:
            master["full"].update(read_frames(master_path, {f})[0])
    comps["project"] = score_project(master, probe, probe_dir, outdir, inputs, spec, lt_in, comps["edit"]["score"])
    if spec.get("total", {}).get("type") == "composite_times_qc":
        floor = spec["total"]["qc_floor"]
        qc = float(np.mean([comps[k]["score"] for k in ("edit", "lower_third", "project")]))
        result["qc_factor"] = round(floor + (1 - floor) * qc, 4)
        total = comps["composite"]["score"] * result["qc_factor"]
    else:
        weights = spec.get("weights", WEIGHTS)
        total = sum(weights[k] * comps[k]["score"] for k in weights)
    caps = []
    if comps["composite"]["score"] < 0.10:
        caps.append("no working composite")
    if comps["edit"]["audio"] < 0.50:
        caps.append("speech order, timing or unity gain failed")
    if comps["edit"]["picture"] < .5:
        caps.append("restored edit picture incomplete")
    result["roto_rule"] = roto_rule(probe, probe_dir, refdir, master, inputs)
    if not result["roto_rule"]["ok"]:
        caps.append("roto not done with Blender masks")
    cap_value = CAP if caps else 1.0
    shot_cap = spec["composite"].get("unusable_shot_cap")
    if shot_cap and comps["composite"]["score"] < shot_cap["below"]:
        caps.append("composite shot not deliverable")
        cap_value = min(cap_value, shot_cap["total_max"])
    if caps:
        total = min(total, cap_value)
        result["cap"] = "; ".join(caps)
    result["score"] = round(clamp01(total), 4)
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--reference", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--probe", type=Path, required=True)
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    res = evaluate(a.input, a.reference, a.output, a.probe)
    text = json.dumps(res, indent=1, default=float)
    if a.report:
        a.report.write_text(text)
    print(json.dumps({"score": res["score"], "reason": res.get("reason"), "cap": res.get("cap"),
                      "components": {k: round(v["score"], 4) for k, v in res.get("components", {}).items()}}))


if __name__ == "__main__":
    main()
