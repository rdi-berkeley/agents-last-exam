"""Signal analysis: stationarity window, cycle statistics, dominant frequency.

All functions take time in convective units t* = t U_ref / D unless stated otherwise.
The stationarity criterion implemented here is the public Stage-1 criterion (docs/STAGE1.md).
"""
from __future__ import annotations

import math

import numpy as np


def upward_crossings(t: np.ndarray, x: np.ndarray, level: float) -> np.ndarray:
    """Times of upward crossings of `level` (linear interpolation between samples)."""
    y = x - level
    idx = np.nonzero((y[:-1] < 0) & (y[1:] >= 0))[0]
    frac = -y[idx] / (y[idx + 1] - y[idx])
    return t[idx] + frac * (t[idx + 1] - t[idx])


def _interval_mean(t, x, a, b):
    """Time average of x over [a, b] (trapezoid on the samples, linear end interpolation)."""
    m = (t > a) & (t < b)
    tt = np.concatenate([[a], t[m], [b]])
    xx = np.concatenate([[np.interp(a, t, x)], x[m], [np.interp(b, t, x)]])
    return float(np.trapz(xx, tt) / (b - a))


def cycles(t, cl, cd=None, level=None):
    """Lift cycles between consecutive upward crossings of `level` (default: median of the
    second half of the record).  Returns per-cycle start/end, amplitude and mean C_D."""
    t = np.asarray(t, float)
    cl = np.asarray(cl, float)
    if level is None:
        level = float(np.median(cl[len(cl) // 2:]))
    tc = upward_crossings(t, cl, level)
    out = []
    for a, b in zip(tc[:-1], tc[1:]):
        m = (t >= a) & (t <= b)
        if m.sum() < 4:
            continue
        amp = 0.5 * (cl[m].max() - cl[m].min())
        row = {"t0": float(a), "t1": float(b), "period": float(b - a), "amp": float(amp),
               "cl_mean": _interval_mean(t, cl, a, b)}
        if cd is not None:
            row["cd_mean"] = _interval_mean(t, np.asarray(cd, float), a, b)
        out.append(row)
    return out, level


def stationary_window(t, cl, cd, rel_tol_amplitude=0.01, rel_tol_mean_cd=0.002,
                      ref_cycles=5, min_periods_after=10, min_amplitude=1e-3):
    """Public stationarity criterion for periodic shedding.

    1. Split the record into lift cycles (upward crossings of the late-time median of C_L).
    2. Reference amplitude A_ref and cycle-mean drag D_ref: averages over the last `ref_cycles`
       complete cycles.
    3. The analysis window starts at the earliest cycle from which *every* later cycle has
       |A_i - A_ref| <= rel_tol_amplitude A_ref and |D_i - D_ref| <= rel_tol_mean_cd D_ref.
    4. The window ends at the last complete cycle (integer number of cycles).
    Status: 'stationary' | 'insufficient_duration' (fewer than min_periods_after cycles in the
    window) | 'no_shedding' (lift amplitude below min_amplitude or fewer than 3 cycles).
    """
    cyc, level = cycles(t, cl, cd)
    if len(cyc) < 3 or max(c["amp"] for c in cyc) < min_amplitude:
        return {"status": "no_shedding", "n_cycles": len(cyc)}
    tail = cyc[-ref_cycles:]
    A_ref = float(np.mean([c["amp"] for c in tail]))
    D_ref = float(np.mean([c["cd_mean"] for c in tail]))
    if A_ref < min_amplitude:
        return {"status": "no_shedding", "n_cycles": len(cyc), "A_ref": A_ref}
    ok = [abs(c["amp"] - A_ref) <= rel_tol_amplitude * A_ref and
          abs(c["cd_mean"] - D_ref) <= rel_tol_mean_cd * abs(D_ref) for c in cyc]
    start = len(cyc)
    for i in range(len(cyc) - 1, -1, -1):
        if ok[i]:
            start = i
        else:
            break
    n_in = len(cyc) - start
    res = {"level": level, "A_ref": A_ref, "D_ref": D_ref, "n_cycles_total": len(cyc),
           "n_cycles_window": n_in}
    if n_in == 0:
        res["status"] = "insufficient_duration"
        return res
    res["t_start"] = cyc[start]["t0"]
    res["t_end"] = cyc[-1]["t1"]
    res["discarded"] = [float(t[0]), cyc[start]["t0"]]
    res["discard_reason"] = (f"cycles before t*={cyc[start]['t0']:.3f} violate the amplitude "
                             f"({rel_tol_amplitude:g}) or mean-drag ({rel_tol_mean_cd:g}) tolerance")
    res["status"] = "stationary" if n_in >= min_periods_after else "insufficient_duration"
    res["cycles"] = cyc[start:]
    return res


def steady_state(t, cd, cl, rel_change_tol=1e-5, tail=5.0):
    """Steady criterion: over the last `tail` t*, |dC_D/dt*| * 1 / |C_D| <= tol and C_L range
    below 1e-4.  Returns converged flag and final values."""
    t = np.asarray(t, float)
    m = t >= t[-1] - tail
    if m.sum() < 5:
        return {"status": "insufficient_duration"}
    slope = np.polyfit(t[m], cd[m], 1)[0]
    rel = abs(slope) / abs(cd[m].mean())
    cl_range = float(cl[m].max() - cl[m].min())
    status = "steady" if (rel <= rel_change_tol and cl_range < 1e-4) else "not_converged"
    return {"status": status, "rel_slope": float(rel), "cl_range": cl_range,
            "t_start": float(t[m][0]), "t_end": float(t[-1]),
            "Cd": float(cd[-1]), "Cl": float(cl[-1])}


def uniform_resample(t, x):
    t = np.asarray(t, float)
    dt = np.diff(t)
    if dt.size and (dt.max() - dt.min()) <= 1e-9 * max(1.0, dt.mean()):
        return t, np.asarray(x, float), False
    n = len(t)
    tu = np.linspace(t[0], t[-1], n)
    return tu, np.interp(tu, t, x), True


def spectrum_peak(t, x, fmin=0.0, pad=8):
    """Dominant frequency of a de-meaned, Hann-windowed record (zero padding + parabolic
    interpolation of the log power).  Returns f_peak, raw resolution 1/T and the spectrum."""
    tu, xu, resampled = uniform_resample(t, x)
    dt = tu[1] - tu[0]
    y = (xu - xu.mean()) * np.hanning(len(xu))
    nfft = int(2 ** math.ceil(math.log2(len(y) * pad)))
    P = np.abs(np.fft.rfft(y, nfft)) ** 2
    f = np.fft.rfftfreq(nfft, dt)
    m = f > fmin
    k = int(np.argmax(np.where(m, P, -1.0)))
    fk = f[k]
    if 0 < k < len(P) - 1 and P[k - 1] > 0 and P[k + 1] > 0:
        a, b, c = np.log(P[k - 1]), np.log(P[k]), np.log(P[k + 1])
        den = a - 2 * b + c
        if den != 0:
            fk = f[k] + 0.5 * (a - c) / den * (f[1] - f[0])
    return {"f_peak": float(fk), "resolution": 1.0 / (tu[-1] - tu[0]), "resampled": resampled,
            "f": f, "P": P}


def crossing_frequency(t, x):
    """Mean frequency from upward crossings of the mean (independent of the FFT)."""
    tc = upward_crossings(np.asarray(t, float), np.asarray(x, float), float(np.mean(x)))
    if len(tc) < 3:
        return float("nan"), 0
    return float((len(tc) - 1) / (tc[-1] - tc[0])), len(tc) - 1


def lomb_scargle_peak(t, x, f_lo, f_hi, n=4000):
    """Lomb-Scargle periodogram peak (works on non-uniform samples)."""
    from scipy.signal import lombscargle
    t = np.asarray(t, float)
    y = np.asarray(x, float) - np.mean(x)
    f = np.linspace(f_lo, f_hi, n)
    p = lombscargle(t, y, 2 * np.pi * f)
    return float(f[int(np.argmax(p))])


def window_stats(t, x, t0, t1):
    """Mean, fluctuation RMS (about the window mean) and RMS of the raw signal on [t0, t1]."""
    t = np.asarray(t, float)
    x = np.asarray(x, float)
    mean = _interval_mean(t, x, t0, t1)
    fl = _interval_mean(t, (x - mean) ** 2, t0, t1)
    raw = _interval_mean(t, x ** 2, t0, t1)
    return {"mean": mean, "rms_fluct": math.sqrt(max(fl, 0.0)), "rms_raw": math.sqrt(max(raw, 0.0))}


def batch_uncertainty(cycle_values):
    """Standard error of the mean from per-cycle batch means."""
    v = np.asarray(cycle_values, float)
    if len(v) < 2:
        return float("nan")
    return float(v.std(ddof=1) / math.sqrt(len(v)))
