"""Stage-3 metrics: forces, actuation power and the scenario objective."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import postproc
from .config import derived


def actuation(case: Path) -> np.ndarray:
    files = sorted((Path(case) / "postProcessing" / "cwbControl").glob("*/actuation.dat"),
                   key=lambda p: float(p.parent.name))
    if not files:
        return np.zeros((0, 4))
    return np.vstack([np.loadtxt(f, ndmin=2) for f in files])


def forces_and_power(case: Path, cfg: dict) -> dict:
    """Per-time-step C_D, C_L, torque, applied alpha/omega and actuator power
    P_act = max(0, -M_fluid omega) (no energy recovery)."""
    c = postproc.coefficients(case, cfg)
    act = actuation(case)
    t = c["t"]
    alpha = np.zeros_like(t)
    if act.size:
        idx = np.searchsorted(act[:, 0], t - 1e-9)
        ok = (idx < len(act)) & (np.abs(act[np.minimum(idx, len(act) - 1), 0] - t) < 1e-9)
        alpha[ok] = act[idx[ok], 1]
    d = derived(cfg)
    omega = alpha * d["omega_per_alpha"]
    P = np.maximum(0.0, -c["Mz"] * omega)
    return {**c, "alpha": alpha, "omega": omega, "P_act": P}


def window_metrics(fp: dict, cfg: dict, t0_star: float, t1_star: float) -> dict:
    d = derived(cfg)
    ph = cfg["physics"]
    ts = fp["t_star"]
    m = (ts >= t0_star - 1e-9) & (ts <= t1_star + 1e-9)
    if m.sum() < 10:
        raise ValueError("analysis window has fewer than 10 samples")
    Cd, Cl = fp["Cd"][m], fp["Cl"][m]
    P0 = 0.5 * float(ph["rho"]) * float(ph["U_ref"]) ** 3 * float(ph["D"]) * d["span"]
    return {"t_star": [float(ts[m][0]), float(ts[m][-1])], "n": int(m.sum()),
            "Cd_mean": float(Cd.mean()), "Cl_mean": float(Cl.mean()),
            "Cl_rms": float(np.sqrt(np.mean((Cl - Cl.mean()) ** 2))),
            "CP_act": float(fp["P_act"][m].mean() / P0),
            "alpha_sq_mean": float(np.mean(fp["alpha"][m] ** 2)),
            "alpha_abs_max": float(np.abs(fp["alpha"][m]).max()),
            "finite": bool(np.all(np.isfinite(Cd)) and np.all(np.isfinite(Cl)))}


def objective(ctrl: dict, base: dict, lam: float) -> float:
    return ((ctrl["Cd_mean"] + ctrl["CP_act"]) / base["Cd_mean"]
            + lam * ctrl["Cl_rms"] / base["Cl_rms"])
