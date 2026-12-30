"""Verification of the rotating-wall / controller interface (benchmark infrastructure).

Checks (all at the working mesh, Re = 100):
  A vs B   stock rotatingWallVelocity kick vs cwbRotatingCylinder kick (same Function1 path)
  C_P vs D_P for P in zero / positive / negative / time-varying rotation:
           D_P: one continuous stock run whose omega table holds the kick and profile P;
           C_P: restart from B's written state at t0 with the cwbControlInterface function
                object driving the same profile through the public ramp actuator model.
  Also: zero wall-normal flux, torque/lift sign conventions, restart exactness (C_zero vs the
  uninterrupted run B over the same interval).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import math
from pathlib import Path

import numpy as np

from . import metrics, postproc, runner
from .config import deep_merge, derived, load_config


def profile(name: str, t_star: np.ndarray) -> np.ndarray:
    if name == "zero":
        return 0.0 * t_star
    if name == "positive":
        return 0.5 + 0.0 * t_star
    if name == "negative":
        return -0.5 + 0.0 * t_star
    if name == "sine":
        return 0.4 * np.sin(2 * np.pi * t_star / 5.0)
    raise ValueError(name)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", default="work/verify_interface")
    ap.add_argument("--level", default="L1")
    ap.add_argument("--t-snap", type=float, default=40.0, help="restart time (t*)")
    ap.add_argument("--t-end", type=float, default=45.0)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)

    base = load_config(overrides=[f"mesh.level={a.level}", "physics.Re=100",
                                  f"outputs.write_fields_t_star={a.t_snap}"])
    d = derived(base)
    tref, dt = d["t_ref"], d["dt"]
    n_snap = int(round(a.t_snap / d["dt_star"]))
    n_end = int(round(a.t_end / d["dt_star"]))
    t_snap, t_end = n_snap * dt, n_end * dt
    period_s = 0.014
    n_int = int(round(period_s / dt))
    kick = [(0.0, 0.0), (0.5 * 2.0 * tref, 0.5 * d["omega_per_alpha"]), (2.0 * tref, 0.0)]
    ctrl_times = t_snap + n_int * dt * np.arange(int((n_end - n_snap) / n_int) + 2)

    cfgA = deep_merge(base, {"run": {"cylinder_bc": "stock"}})
    cfgB = deep_merge(base, {"run": {"cylinder_bc": "cwb"}})
    jobs = {"A_stock": (cfgA, work / "A_stock", t_end, None, None),
            "B_cwb": (cfgB, work / "B_cwb", t_end, None, None)}

    def run(spec):
        cfg, case, tend, init, ctrl = spec
        return runner.run_case(cfg, case, end_time=tend, init_from=init, control=ctrl)

    with cf.ThreadPoolExecutor(2) as ex:
        list(ex.map(run, jobs.values()))
    snap_name = [n for v, n in runner.time_dirs(work / "B_cwb") if abs(v - t_snap) < 0.5 * dt][0]

    specs = {}
    for P in ("zero", "positive", "negative", "sine"):
        g = profile(P, ctrl_times / tref)           # alpha at the control instants
        # stock table: alpha(t_0) = 0, alpha(t_{k+1}) = command_k = g(t_{k+1})
        w = d["omega_per_alpha"]
        table = kick + [(ctrl_times[0], 0.0)] + [(t, w * gv) for t, gv in zip(ctrl_times[1:], g[1:])]
        cfgD = deep_merge(cfgA, {"run": {"omega_table": [[float(x) for x in r] for r in table],
                                         "kick_alpha": 0.0}})
        specs[f"D_{P}"] = (cfgD, work / f"D_{P}", t_end, None, None)
        cmd = [(float(t), float(gv)) for t, gv in zip(ctrl_times[:-1], g[1:])]
        control = {"mode": "function", "alpha_command_table": cmd, "interval_steps": n_int,
                   "start_time": float(t_snap), "probes": base["outputs"]["probes"][:2],
                   "surface_pressure_angles_deg": [90, 270]}
        specs[f"C_{P}"] = (cfgB, work / f"C_{P}", t_end, (work / "B_cwb", snap_name), control)
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        futs = {k: ex.submit(run, v) for k, v in specs.items()}
        for k, f in futs.items():
            f.result()

    def coeffs(name, t0=None):
        c = postproc.coefficients(work / name, base)
        m = np.ones_like(c["t"], bool) if t0 is None else (c["t"] > t0 + 0.5 * dt)
        return {k: (v[m] if isinstance(v, np.ndarray) else v) for k, v in c.items()}

    report = {"level": a.level, "t_snap_star": a.t_snap, "t_end_star": a.t_end,
              "control_interval_steps": n_int, "checks": {}}
    A, B = coeffs("A_stock"), coeffs("B_cwb")
    report["checks"]["kick_stock_vs_cwb"] = {
        k: float(np.max(np.abs(A[k] - B[k]))) for k in ("Cd", "Cl", "Cm")}
    Bseg = coeffs("B_cwb", t_snap)
    for P in ("zero", "positive", "negative", "sine"):
        C, D = coeffs(f"C_{P}", t_snap), coeffs(f"D_{P}", t_snap)
        n = min(len(C["t"]), len(D["t"]))
        row = {k: float(np.max(np.abs(C[k][:n] - D[k][:n]))) for k in ("Cd", "Cl", "Cm")}
        row["time_match"] = float(np.max(np.abs(C["t"][:n] - D["t"][:n])))
        # actuation (aligned with the force samples by time) and power over the last 2 t*
        fp = metrics.forces_and_power(work / f"C_{P}", base)
        tail = fp["t"] > fp["t"][-1] - 2.0 * tref
        row["mean_Cl_last2"] = float(fp["Cl"][tail].mean())
        row["mean_Mz_last2"] = float(fp["Mz"][tail].mean())
        row["mean_omega_last2"] = float(fp["omega"][tail].mean())
        row["mean_P_act_last2_W"] = float(fp["P_act"][tail].mean())
        wf = postproc.read_table(work / f"C_{P}", "wallFlux", "surfaceFieldValue.dat")
        row["max_wall_flux_m3s"] = float(np.abs(wf[:, 1]).max())
        if P == "zero":
            nb = min(len(C["t"]), len(Bseg["t"]))
            row["restart_vs_uninterrupted"] = {k: float(np.max(np.abs(C[k][:nb] - Bseg[k][:nb])))
                                               for k in ("Cd", "Cl", "Cm")}
        report["checks"][P] = row
    out = Path(a.out) if a.out else work / "interface_verification.json"
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
