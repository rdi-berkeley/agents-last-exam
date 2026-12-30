"""Features of observation records used by the Stage 2 inverse problem and its scoring.

For a channel x(tau) on a window, harmonic regression at the known forcing frequency f:
    x(tau) ~ c0 + sum_h [A_h cos(2 pi h f tau) + B_h sin(2 pi h f tau)],   h = 1, 2
    Z_h = A_h - i B_h            (so that x_h = Re(Z_h exp(i 2 pi h f tau)))
A shift of the forcing phase by dphi multiplies Z_h by exp(i h dphi).
The residual r = x - fit carries the shedding: its RMS and its dominant frequency (St units)
are phase-invariant features.

Which features are phase-invariant depends on the channel (verified on the EXP0 truth):
  * dp: the forced response dominates and the shedding contribution is small and at 2 f_shed, so
    Z1 is set by the (published) forcing phase convention -> mean, Z1, rms_res are used;
  * u, v at the wake sensors: the shedding (several m/s at St ~ 0.16) leaks into the regression at
    the forcing frequency over a few forcing periods, and that leakage depends on the unknown wake
    phase -> Z1 is NOT used; mean, rms_res and (v) the dominant residual frequency are used.
"""
from __future__ import annotations

import math

import numpy as np

SCORED = {"dp": ("mean", "Z1", "rms_res"), "u": ("mean", "rms_res"), "v": ("mean", "rms_res", "f_res_star")}


def kind(channel: str) -> str:
    return "dp" if channel == "dp_pa" else channel.rsplit("_", 1)[-1]


def harmonic_fit(tau: np.ndarray, x: np.ndarray, f: float, nh: int = 2) -> dict:
    cols = [np.ones_like(tau)]
    for h in range(1, nh + 1):
        w = 2 * math.pi * h * f
        cols += [np.cos(w * tau), np.sin(w * tau)]
    X = np.stack(cols, axis=1)
    coef, *_ = np.linalg.lstsq(X, x, rcond=None)
    fit = X @ coef
    Z = [complex(coef[2 * h - 1], -coef[2 * h]) for h in range(1, nh + 1)]
    return {"c0": float(coef[0]), "Z": Z, "residual": x - fit}


def dominant_frequency(tau: np.ndarray, r: np.ndarray, t_ref: float, fmin_star: float = 0.08) -> float:
    """Peak of the Hann-windowed, zero-padded residual spectrum, in St units."""
    dt = tau[1] - tau[0]
    y = (r - r.mean()) * np.hanning(len(r))
    nfft = 1 << int(math.ceil(math.log2(len(y) * 16)))
    P = np.abs(np.fft.rfft(y, nfft)) ** 2
    fs = np.fft.rfftfreq(nfft, dt) * t_ref
    P[fs < fmin_star] = 0
    k = int(np.argmax(P))
    if 0 < k < len(P) - 1 and P[k - 1] > 0 and P[k + 1] > 0:
        a, b, c = np.log(P[k - 1]), np.log(P[k]), np.log(P[k + 1])
        den = a - 2 * b + c
        if den != 0:
            return float(fs[k] + 0.5 * (a - c) / den * (fs[1] - fs[0]))
    return float(fs[k])


def channel_features(tau, x, f, t_ref, noise_std=0.0) -> dict:
    """Mean, first two forcing harmonics and shedding-band RMS / frequency.

    rms_res is corrected for the noise variance (sqrt(max(rms^2 - sigma^2, 0)))."""
    h = harmonic_fit(np.asarray(tau), np.asarray(x, float), f)
    r = h["residual"]
    rms = math.sqrt(max(float(np.mean(r ** 2)) - noise_std ** 2, 0.0))
    return {"mean": h["c0"], "Z1": h["Z"][0], "Z2": h["Z"][1], "rms_res": rms,
            "f_res_star": dominant_frequency(np.asarray(tau), r, t_ref)}


def rotate(feat: dict, dphi: float) -> dict:
    """Features of the same response with the forcing phase advanced by dphi."""
    out = dict(feat)
    out["Z1"] = feat["Z1"] * complex(math.cos(dphi), math.sin(dphi))
    out["Z2"] = feat["Z2"] * complex(math.cos(2 * dphi), math.sin(2 * dphi))
    return out


def scale_forcing(feat: dict, ratio: float) -> dict:
    """First-order amplitude scaling of the forced response (a -> ratio a)."""
    out = dict(feat)
    out["Z1"] = feat["Z1"] * ratio
    out["Z2"] = feat["Z2"] * ratio ** 2
    return out
