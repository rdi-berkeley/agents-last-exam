#!/usr/bin/env python3
"""Grade a digitized-well-log LAS delivery against the hidden reference LAS.

Per-curve score = coverage * sqrt(accuracy * shape), evaluated after a
per-curve depth-shift search and inside a tight calibration band, then
combined by difficulty WEIGHTS:  SCORE = sum(w_i * s_i) / sum(w_i).

The score is deliberately weighted toward the parts of the log that are
objectively hard for a human digitizer -- not toward whatever a model happens
to miss (see EVALUATION.md, "Hard-zone weighting"):

* CURVE WEIGHTS (manifest `weight`): the porosity-track pile-up (density /
  neutron / PE, with the neutron off-scale over the claystones) carries most
  of the score; the isolated gamma ray and the laterolog trio carry less.
* HARD-ZONE WEIGHTS (reference/hard_zones.json): inside a curve's hard zones
  -- off-scale backup segments (neutron, density, resistivity spikes) and the
  pen crossings of the porosity-track pile-up, all derived from the truth
  curves -- every sample counts `hard_zone_weight` times an ordinary sample
  in that curve's coverage, weighted-RMS error and weighted correlation.
* Each curve is compared only with its primary reference mnemonic, representing
  the requested plotted channel.
* CURVE-SWAP detector: if a delivered curve fits a DIFFERENT reference curve
  in its swap group better than its own by `swap_margin` in score with shape
  r >= `swap_min_r`, it is a mislabel -> that curve scores 0 and the swap is
  recorded in the report. Curves sharing a plotted track are compared in INK
  space (each curve mapped through its own printed scale onto the shared
  0..1 track coordinate), so a tracer following the wrong pen is caught even
  when the two curves have different units (bulk density vs neutron porosity
  vs PE); for curves plotted on identical scales ink space equals value space.

Design:

* Hard gates: missing / unparseable file, no depth index, or zero required
  curves found -> SCORE=0.
* Both logs are resampled onto the manifest depth grid over the graded
  interval; candidate gaps > max_gap and out-of-range depths count as
  missing coverage.
* Per curve, against a given reference:
    - grid-search a depth shift within +/- shift_max;
    - weighted least-squares fit cand ~ a*ref + b in the scale domain (log10
      for resistivity). Independently clip a to [1-GAIN_TOL, 1+GAIN_TOL]
      and |b| to OFFSET_TOL*span. Use (cand - b)/a only when it reduces
      the weighted squared error at that shift;
    - accuracy = clamp((NRMSE_ZERO - nrmse)/(NRMSE_ZERO - NRMSE_FULL)),
      nrmse = weighted-rms(residual)/span; shape = clamp((r - R_ZERO) /
      (R_FULL - R_ZERO)) with r the weighted Pearson correlation (undefined
      r -> 0); coverage = weighted fraction of grid points with a valid
      candidate value;
    - curve score = coverage * sqrt(accuracy * shape).

Depth units are whatever the manifest declares (`depth_unit`, metres for this
well); the shift search, gap tolerance and hard zones are in the same unit.

Usage:
    python grade_las.py <delivered.las> [--reference REF] [--manifest MAN]
                        [--hard-zones ZON] [--json OUT]
Prints a JSON report and a final line `SCORE=<0..1>`.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import sys
from pathlib import Path

import numpy as np

try:
    import lasio
except ImportError:  # pragma: no cover
    sys.stderr.write("lasio is required: pip install lasio\n")
    raise

HERE = Path(__file__).resolve().parent
DEFAULT_REF = HERE / "assets" / "reference.las"
DEFAULT_MANIFEST = HERE / "assets" / "manifest.json"
DEFAULT_ZONES = HERE / "assets" / "hard_zones.json"

SHIFT_MAX = 1.0        # depth units, per-curve depth shift search (manifest may override)
SHIFT_STEP = 0.05      # depth units
GAIN_TOL = 0.05        # a in [0.95, 1.05]
OFFSET_TOL = 0.03      # |b| <= 3% of scale span (log10 decades for log curves)
NRMSE_FULL = 0.01      # nrmse <= 1% of span -> accuracy 1
NRMSE_ZERO = 0.15      # nrmse >= 15% of span -> accuracy 0
R_FULL = 0.95
R_ZERO = 0.60
MAX_GAP = 0.45         # candidate gaps larger than this count as missing coverage
GRID_ATOL = 0.00001    # permitted LAS depth rounding, in depth units
MIN_VALID = 20         # fewer valid comparison points than this -> curve score 0
SWAP_MARGIN = 0.15     # other-reference score must beat own score by this much...
SWAP_MIN_R = 0.90      # ...and correlate this well, to call a mislabel


def clamp01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


def load_las(path: Path):
    return lasio.read(str(path), ignore_header_errors=True, engine="normal")


class CandidateFormatError(ValueError):
    pass


def parse_candidate(text):
    if text.startswith("LASF"):
        raise CandidateFormatError("LiDAR data is not Log ASCII Standard data.")
    try:
        candidate = lasio.read(io.StringIO(text), ignore_header_errors=False, engine="normal")
    except (ValueError, KeyError, IndexError, lasio.exceptions.LASHeaderError,
            lasio.exceptions.LASDataError, lasio.exceptions.LASUnknownUnitError) as error:
        raise CandidateFormatError(f"{type(error).__name__}: {error}") from error
    for curve in candidate.curves:
        try:
            np.asarray(curve.data, dtype=float)
        except ValueError as error:
            raise CandidateFormatError(f"Non-numeric data in {curve.mnemonic}") from error
    return candidate


def curve_lookup(las) -> dict[str, np.ndarray]:
    """Map upper-cased mnemonic (unit suffix like 'GR:1' stripped) -> data."""
    out: dict[str, np.ndarray] = {}
    for c in las.curves:
        name = c.mnemonic.upper().split(":")[0].strip()
        if name and name not in out:
            out[name] = np.asarray(c.data, dtype=float)
    return out


def interp_with_gaps(grid: np.ndarray, depth: np.ndarray, val: np.ndarray,
                     max_gap: float) -> np.ndarray:
    """Linear interpolation onto grid; NaN outside support and across gaps > max_gap."""
    finite_depth = np.isfinite(depth)
    depths, values = depth[finite_depth], val[finite_depth]
    if depths.size < 2:
        return np.full_like(grid, np.nan, dtype=float)
    order = np.argsort(depths)
    unique_depths, indices = np.unique(depths[order], return_index=True)
    unique_values = values[order][indices]
    if unique_depths.size < 2:
        return np.full_like(grid, np.nan, dtype=float)
    interpolated = np.interp(grid, unique_depths, unique_values)
    positions = np.clip(np.searchsorted(unique_depths, grid), 1, unique_depths.size - 1)
    gaps = unique_depths[positions] - unique_depths[positions - 1]
    interpolated[gaps > max_gap] = np.nan
    for neighbors in (positions - 1, positions):
        exact = np.isclose(grid, unique_depths[neighbors], rtol=0, atol=1e-6)
        interpolated[exact] = unique_values[neighbors[exact]]
    outside = (grid < unique_depths[0] - 1e-6) | (grid > unique_depths[-1] + 1e-6)
    interpolated[outside] = np.nan
    return interpolated


def to_scale_domain(v: np.ndarray, scale: str) -> np.ndarray:
    if scale == "log":
        with np.errstate(invalid="ignore", divide="ignore"):
            u = np.log10(v)
        u[~np.isfinite(u)] = np.nan  # non-positive resistivity is nonsense
        return u
    return v.astype(float)


def track_position(v: np.ndarray, spec: dict) -> np.ndarray:
    """Map curve values to the printed track's ink coordinate (0 = left edge, 1 = right)."""
    left, right = float(spec["track_left"]), float(spec["track_right"])
    if spec["scale"] == "log":
        with np.errstate(invalid="ignore", divide="ignore"):
            u = np.log10(v)
        u[~np.isfinite(u)] = np.nan
        return (u - math.log10(left)) / (math.log10(right) - math.log10(left))
    return (v.astype(float) - left) / (right - left)


INK_SPEC = {"scale": "linear", "span": 1.0}   # comparison spec for track (ink) coordinates


def zone_weights(grid: np.ndarray, zones: list, hard_weight: float) -> np.ndarray:
    """Per-sample weight array: `hard_weight` inside any [start, end] zone, else 1."""
    w = np.ones_like(grid, dtype=float)
    for start, end in zones:
        w[(grid >= start - 1e-9) & (grid <= end + 1e-9)] = hard_weight
    return w


def score_curve(grid, ref_dom, cand_depth, cand_raw, spec, w, shift_max, shift_step,
                max_gap, domain: str = "value") -> dict:
    """Best per-curve score over the depth-shift search; metrics are w-weighted.

    domain="value": compare in the curve's value scale (log10 for log curves).
    domain="ink":   compare in track coordinates (spec supplies the candidate's
                    own printed scale; ref_dom must already be in ink units).
    """
    if domain == "ink":
        span, scale = 1.0, "linear"
    else:
        span, scale = float(spec["span"]), spec["scale"]
    ref_finite = np.isfinite(ref_dom)
    wsum_ref = float(w[ref_finite].sum()) or 1.0
    best = None
    shifts = np.arange(-shift_max, shift_max + 1e-9, shift_step)
    for s in shifts:
        cand = interp_with_gaps(grid, cand_depth + s, cand_raw, max_gap)
        cand_dom = track_position(cand, spec) if domain == "ink" else to_scale_domain(cand, scale)
        valid = np.isfinite(cand_dom) & ref_finite
        coverage = float(w[valid].sum()) / wsum_ref
        if valid.sum() < MIN_VALID:
            res = dict(shift=float(round(s, 3)), coverage=coverage, gain=None, offset=None,
                       nrmse=None, r=None, accuracy=0.0, shape=0.0, score=0.0)
        else:
            x, y, wv = ref_dom[valid], cand_dom[valid], w[valid]
            wn = wv / wv.sum()
            xm, ym = float(np.sum(wn * x)), float(np.sum(wn * y))
            sxx = float(np.sum(wn * (x - xm) ** 2))
            a_fit = float(np.sum(wn * (x - xm) * (y - ym)) / sxx) if sxx > 0 else 1.0
            b_fit = float(ym - a_fit * xm)
            a = float(np.clip(a_fit, 1.0 - GAIN_TOL, 1.0 + GAIN_TOL))
            b = float(np.clip(b_fit, -OFFSET_TOL * span, OFFSET_TOL * span))
            y_corr = (y - b) / a
            # Compare only the original clipped correction and the raw trace.
            raw_error = np.sum(wn * (y - x) ** 2)
            corrected_error = np.sum(wn * (y_corr - x) ** 2)
            if corrected_error < raw_error:
                error = corrected_error
            else:
                a, b, y_corr, error = 1.0, 0.0, y, raw_error
            nrmse = float(np.sqrt(error) / span)
            ym_c = float(np.sum(wn * y_corr))
            syy = float(np.sum(wn * (y_corr - ym_c) ** 2))
            if sxx > 0 and syy > 0:
                r = float(np.sum(wn * (y_corr - ym_c) * (x - xm)) / math.sqrt(sxx * syy))
            else:
                r = float("nan")
            acc = clamp01((NRMSE_ZERO - nrmse) / (NRMSE_ZERO - NRMSE_FULL))
            shape = 0.0 if not math.isfinite(r) else clamp01((r - R_ZERO) / (R_FULL - R_ZERO))
            score = coverage * math.sqrt(acc * shape)
            res = dict(shift=float(round(s, 3)), coverage=coverage, gain=a, offset=b,
                       nrmse=nrmse, r=(None if not math.isfinite(r) else r),
                       accuracy=acc, shape=shape, score=score)

        def rank(r: dict) -> tuple:
            return (round(r["score"], 9), -(r["nrmse"] if r["nrmse"] is not None else 1e9))
        if best is None or rank(res) > rank(best):
            best = res
    return best


def grade(delivered: Path, reference: Path = DEFAULT_REF, manifest_path: Path = DEFAULT_MANIFEST,
          zones_path: Path = DEFAULT_ZONES, *, candidate=None) -> dict:
    """Grade a delivered LAS; returns the JSON-clean report dict (last field `score`)."""
    return _json_clean(_grade(delivered, reference, manifest_path, zones_path, candidate))


def _grade(delivered: Path, reference: Path, manifest_path: Path, zones_path: Path,
           candidate=None) -> dict:
    manifest = json.loads(Path(manifest_path).read_text())
    top, base, step = manifest["interval_top"], manifest["interval_base"], manifest["step"]
    grid = np.round(np.arange(top, base + step / 2, step), 6)
    curves = manifest["required_curves"]
    swap_margin = float(manifest.get("swap_margin", SWAP_MARGIN))
    swap_min_r = float(manifest.get("swap_min_r", SWAP_MIN_R))
    shift_max = float(manifest.get("shift_max", SHIFT_MAX))
    shift_step = float(manifest.get("shift_step", SHIFT_STEP))
    max_gap = float(manifest.get("max_gap", MAX_GAP))

    zones = json.loads(Path(zones_path).read_text()) if Path(zones_path).exists() else {}
    hard_w = float(zones.get("hard_zone_weight", 1.0))
    zone_map = zones.get("zones", {})
    wts = {c["output_mnemonic"]: zone_weights(grid, zone_map.get(c["output_mnemonic"], []), hard_w)
           for c in curves}

    weights = {c["output_mnemonic"]: float(c.get("weight", 1.0)) for c in curves}
    wsum = sum(weights.values())
    report = {"delivered": str(delivered), "depth_unit": manifest.get("depth_unit", ""),
              "interval": [top, base], "step": step,
              "weights": weights, "hard_zone_weight": hard_w, "curves": {}, "swaps": [],
              "curves_matched": 0, "score": 0.0, "gate": None}

    if candidate is None:
        if not Path(delivered).exists():
            report["gate"] = "missing_file"
            return report
        text = Path(delivered).read_text(encoding="utf-8-sig", errors="replace")
        try:
            candidate = parse_candidate(text)
        except CandidateFormatError as error:
            report["gate"] = f"unreadable: {error}"
            return report
    if not candidate.curves:
        report["gate"] = "no_depth_index"
        return report
    cand_curves = curve_lookup(candidate)
    cand_depth = np.asarray(candidate.index, dtype=float)
    if cand_depth.size == 0:
        report["gate"] = "no_depth_index"
        return report
    # Use the requested sample positions for an accepted rounded export.
    # Keep nulls at their own samples and do this before any shift or gap checks.
    if cand_depth.shape == grid.shape and np.allclose(cand_depth, grid, rtol=0, atol=GRID_ATOL):
        cand_depth = grid

    ref = load_las(reference)
    ref_curves = curve_lookup(ref)
    ref_depth = np.asarray(ref.index, dtype=float)

    # precompute reference domains for every required curve (used by the swap check)
    ref_doms, ref_ink = {}, {}
    for spec in curves:
        name = spec["output_mnemonic"]
        vals = interp_with_gaps(grid, ref_depth, ref_curves[spec["reference_mnemonic"]], max_gap)
        ref_doms[name] = to_scale_domain(vals, spec["scale"])
        ref_ink[name] = track_position(vals, spec)

    matched = 0
    weighted = 0.0
    for spec in curves:
        out_name = spec["output_mnemonic"]
        alias_hit = next((a for a in [out_name] + spec.get("aliases", []) if a.upper() in cand_curves), None)
        if alias_hit is None:
            report["curves"][out_name] = {"matched_as": None, "score": 0.0, "weight": weights[out_name]}
            continue
        matched += 1
        cand_data = cand_curves[alias_hit.upper()]
        w = wts[out_name]

        own = score_curve(grid, ref_doms[out_name], cand_depth, cand_data, spec, w,
                          shift_max, shift_step, max_gap)
        own["reference"] = spec["reference_mnemonic"]
        own["matched_as"] = alias_hit.upper()
        own["weight"] = weights[out_name]
        own["hard_zone_fraction"] = float((w > 1.0).mean()) if hard_w > 1.0 else 0.0

        # swap check against the OTHER curves in the same swap group, in ink space:
        # this delivered trace, read through ITS OWN printed scale, vs each other
        # curve's ink position on the shared track.
        group = spec.get("swap_group")
        swapped_with = None
        if group:
            for other in curves:
                if other["output_mnemonic"] == out_name or other.get("swap_group") != group:
                    continue
                oth = score_curve(grid, ref_ink[other["output_mnemonic"]], cand_depth, cand_data,
                                  spec, wts[other["output_mnemonic"]], shift_max, shift_step,
                                  max_gap, domain="ink")
                r_oth = oth["r"] if oth["r"] is not None else 0.0
                if oth["score"] > own["score"] + swap_margin and r_oth >= swap_min_r:
                    if swapped_with is None or oth["score"] > swapped_with[1]:
                        swapped_with = (other["output_mnemonic"], oth["score"], r_oth)
        if swapped_with is not None:
            own["swap_detected"] = {"looks_like": swapped_with[0],
                                    "score_vs_that_reference": swapped_with[1],
                                    "r_vs_that_reference": swapped_with[2]}
            own["score_before_swap_penalty"] = own["score"]
            own["score"] = 0.0
            report["swaps"].append({"delivered": out_name, "looks_like": swapped_with[0]})
        report["curves"][out_name] = own
        weighted += weights[out_name] * own["score"]

    if matched == 0:
        report["gate"] = "no_required_curves_found"
        report["score"] = 0.0
        return report
    report["curves_matched"] = matched
    report["score"] = float(weighted / wsum)
    return report


def _json_clean(obj):
    """Recursively replace non-finite floats with None so the report is strict JSON."""
    if isinstance(obj, dict):
        return {k: _json_clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_clean(v) for v in obj]
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return f if math.isfinite(f) else None
    if isinstance(obj, np.integer):
        return int(obj)
    return obj


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("delivered", type=Path)
    ap.add_argument("--reference", type=Path, default=DEFAULT_REF)
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--hard-zones", dest="zones", type=Path, default=DEFAULT_ZONES)
    ap.add_argument("--json", type=Path, default=None, help="write full report here")
    args = ap.parse_args()

    report = grade(args.delivered, args.reference, args.manifest, args.zones)
    text = json.dumps(report, indent=2, allow_nan=False)
    if args.json:
        args.json.write_text(text)
    print(text)
    print(f"SCORE={report['score']:.4f}")


if __name__ == "__main__":
    main()
