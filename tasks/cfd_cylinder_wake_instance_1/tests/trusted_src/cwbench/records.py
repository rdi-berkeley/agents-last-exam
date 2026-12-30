"""Sampling of Stage-2 observation channels from a finished run."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from . import postproc
from .errors import CandidateDataError


def obs_counts(cfg: dict) -> tuple[int, int]:
    s2 = cfg["stage2"]
    tref = cfg["physics"]["D"] / cfg["physics"]["U_ref"]
    n_tr = int(math.floor(s2["train_t_star"] * tref / s2["obs_dt_s"] + 1e-9))
    n_ho = int(math.floor(s2["holdout_t_star"] * tref / s2["obs_dt_s"] + 1e-9))
    return n_tr, n_ho


def sample(case: Path, cfg: dict, t0: float, n: int | None = None) -> dict:
    """Noise-free channels at tau_j = j obs_dt, tau = t - t0 (S*, H* sensors and dp)."""
    s2 = cfg["stage2"]
    pr = postproc.read_probes(case, "probes", "U")
    sp = postproc.surface_pressure_pa(case, cfg)
    pts = [tuple(p[:2]) for p in pr["points"]]
    if n is None:
        n = sum(obs_counts(cfg))
    tau = np.arange(n) * s2["obs_dt_s"]
    t = t0 + tau
    out = {"tau": tau}

    def at(times, series):
        idx = np.searchsorted(times, t - 1e-9)
        if np.any(idx >= len(times)) or np.any(np.abs(times[np.minimum(idx, len(times) - 1)] - t) > 1e-7):
            raise CandidateDataError("observation time not on the solver time grid (or run too short)")
        return series[idx]

    for name, xy in {**s2["sensors"], **s2["heldout_sensors"]}.items():
        k = min(range(len(pts)), key=lambda i: (pts[i][0] - xy[0]) ** 2 + (pts[i][1] - xy[1]) ** 2)
        if abs(pts[k][0] - xy[0]) + abs(pts[k][1] - xy[1]) > 1e-9:
            raise CandidateDataError(f"sensor {name} not among the probes of {case}")
        out[f"{name}_u"] = at(pr["t"], pr["values"][:, k, 0])
        out[f"{name}_v"] = at(pr["t"], pr["values"][:, k, 1])
    ang = sp["angles_deg"]
    dp = sp["p_pa"][:, ang.index(180)] - sp["p_pa"][:, ang.index(0)]
    out["dp_pa"] = at(sp["t"], dp)
    return out
