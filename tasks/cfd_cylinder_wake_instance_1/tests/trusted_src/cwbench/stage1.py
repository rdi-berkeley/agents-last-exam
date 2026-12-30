"""Stage 1 (reference): verified forward simulation.

Runs the steady (Re=20) and unsteady (Re=100) cases, the mesh-refinement ladder, a fixed-mesh
time-step halving and the span-thickness normalisation test; writes metrics.json,
refinement.csv and copies raw force/probe output and mesh checks into the output directory.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import math
import shutil
import time
from pathlib import Path

import numpy as np

from . import postproc, runner, signals
from .config import deep_merge, derived, load_config, config_hash
from .errors import CandidateDataError


def analyse(case: Path, cfg: dict, kind: str) -> dict:
    """Trusted post-processing of one run (used by the reference and by the evaluator)."""
    d = derived(cfg)
    c = postproc.coefficients(case, cfg)
    sp = postproc.surface_pressure_pa(case, cfg)
    angles = sp["angles_deg"]
    i_front, i_rear = angles.index(180), angles.index(0)
    dp = sp["p_pa"][:, i_front] - sp["p_pa"][:, i_rear]
    fl = postproc.read_flow(case)
    lg = postproc.read_log(case / "log.icoFoam")
    mc = json.loads((case / "mesh_check.json").read_text())
    ts = c["t_star"]
    out = {"kind": kind, "Re": float(cfg["physics"]["Re"]), "level": cfg["mesh"]["level"],
           "n_cells": mc["cells"], "n_theta": mc["ogrid"]["n_theta"], "n_r": mc["ogrid"]["n_r"],
           "first_cell_m": mc["ogrid"]["first_cell"], "dt_s": d["dt"], "dt_star": d["dt_star"],
           "span_m": d["span"], "nu_m2s": d["nu"], "courant_max": lg["courant_max"],
           "courant_max_after_10_steps": lg["courant_max_after_10_steps"],
           "n_steps": lg["n_steps"], "cpu_s": lg["execution_time_s"],
           "continuity_cumulative": lg["continuity_cumulative_final"]}
    if kind == "steady":
        st = signals.steady_state(ts, c["Cd"], c["Cl"])
        m = ts >= st.get("t_start", ts[-1])
        out.update({"status": st["status"], "window_t_star": [st.get("t_start"), st.get("t_end")],
                    "window_method": "last 5 t*; steady criterion |dCd/dt*|/Cd <= 1e-5 and Cl range < 1e-4",
                    "Cd": float(c["Cd"][-1]), "Cd_pressure": float(c["Cd_p"][-1]),
                    "Cd_viscous": float(c["Cd_v"][-1]), "Cl": float(c["Cl"][-1]),
                    "dp_front_rear_pa": float(np.interp(ts[-1], sp["t"] / d["t_ref"], dp)),
                    "rel_slope": st.get("rel_slope")})
        mw = fl["t"] / d["t_ref"] >= ts[-1] - 5
    else:
        acfg = cfg["analysis"]["stationarity"]
        win = signals.stationary_window(ts, c["Cl"], c["Cd"], acfg["rel_tol_amplitude"],
                                        acfg["rel_tol_mean_cd"], 5, acfg["min_periods_after"])
        out["status"] = win["status"]
        if win["status"] == "no_shedding":
            out["diagnostic"] = "no identifiable shedding frequency (lift amplitude below 1e-3)"
            return out
        if "t_start" not in win:
            out["diagnostic"] = "no complete cycle satisfies the stationarity tolerances"
            return out
        t0, t1 = win["t_start"], win["t_end"]
        m = (ts >= t0) & (ts <= t1)
        cd = signals.window_stats(ts, c["Cd"], t0, t1)
        cl = signals.window_stats(ts, c["Cl"], t0, t1)
        tsp = sp["t"] / d["t_ref"]
        dps = signals.window_stats(tsp, dp, t0, t1)
        f_fft = signals.spectrum_peak(ts[m], c["Cl"][m])
        f_cross, ncyc = signals.crossing_frequency(ts[m], c["Cl"][m])
        f_ls = signals.lomb_scargle_peak(ts[m], c["Cl"][m], 0.5 * f_fft["f_peak"], 2.0 * f_fft["f_peak"])
        f_cd = signals.spectrum_peak(ts[m], c["Cd"][m])
        cyc = win["cycles"]
        out.update({
            "window_t_star": [t0, t1], "discarded_t_star": win["discarded"],
            "discard_reason": win["discard_reason"], "n_cycles": len(cyc),
            "window_method": "public stationarity criterion (cycle amplitude 1%, cycle-mean Cd 0.2%)",
            "Cd_mean": cd["mean"], "Cd_rms_fluct": cd["rms_fluct"],
            "Cl_mean": cl["mean"], "Cl_rms_fluct": cl["rms_fluct"], "Cl_rms_raw": cl["rms_raw"],
            "Cl_amplitude": win["A_ref"],
            "Cd_mean_stderr": signals.batch_uncertainty([x["cd_mean"] for x in cyc]),
            "St_fft": f_fft["f_peak"], "St_crossing": f_cross, "St_lomb_scargle": f_ls,
            "St": f_fft["f_peak"], "f_shed_hz": f_fft["f_peak"] * float(cfg["physics"]["U_ref"]) / float(cfg["physics"]["D"]),
            "St_fft_resolution": f_fft["resolution"],
            "St_methods_rel_diff": abs(f_fft["f_peak"] - f_cross) / f_fft["f_peak"],
            "Cd_peak_over_Cl_peak": f_cd["f_peak"] / f_fft["f_peak"],
            "dp_front_rear_mean_pa": dps["mean"], "dp_front_rear_rms_fluct_pa": dps["rms_fluct"]})
        mw = (fl["t"] / d["t_ref"] >= t0) & (fl["t"] / d["t_ref"] <= t1)
    qin = fl["Q_in"][mw]
    qout = fl["Q_out"][mw]
    if not len(qin) or np.any(qin == 0):
        raise CandidateDataError("missing or zero inlet flow in the analysis window")
    out["mass_imbalance_rel_max"] = float(np.max(np.abs(qin + qout) / np.abs(qin)))
    out["mass_imbalance_units"] = "|Q_in + Q_out| / |Q_in| over the analysis window (volumetric flux, m^3/s)"
    return out


def observed_order(f1, f2, f3, r=math.sqrt(2.0)):
    """Coarse f1, medium f2, fine f3 with constant refinement ratio r.

    type: 'monotone' (p > 0: Richardson extrapolation + GCI with safety factor 1.25),
          'divergent' (monotone differences growing with refinement), 'oscillatory'
          (differences change sign), 'converged_to_noise' (a zero difference).
    For every type U_rel is a relative uncertainty of the finest value: GCI when monotone,
    otherwise 1.25 x the largest difference among the three levels (conservative)."""
    e21, e32 = f2 - f1, f3 - f2
    spread = 1.25 * max(abs(e21), abs(e32), abs(f3 - f1)) / max(abs(f3), 1e-300)
    if e21 == 0 or e32 == 0:
        return {"p": float("nan"), "monotone": False, "type": "converged_to_noise", "U_rel": spread}
    if e21 * e32 < 0:
        return {"p": float("nan"), "monotone": False, "type": "oscillatory", "U_rel": spread}
    p = math.log(abs(e21 / e32)) / math.log(r)
    if p <= 0:
        return {"p": p, "monotone": True, "type": "divergent", "U_rel": spread}
    f_ext = f3 + (f3 - f2) / (r ** p - 1)
    gci = 1.25 * abs((f3 - f2) / f3) / (r ** p - 1)
    return {"p": p, "monotone": True, "type": "monotone", "extrapolated": f_ext, "GCI_fine": gci, "U_rel": gci}


def plan(levels: list[str], dt_level: str, spans: list[float], unsteady_t: float,
         steady_t: float) -> dict:
    jobs = {}
    for L in levels:
        jobs[f"re020_{L}"] = ("steady", [f"mesh.level={L}", "physics.Re=20", "run.kick_alpha=0",
                                         f"run.end_t_star={steady_t}", f"outputs.write_fields_t_star={steady_t}"])
        jobs[f"re100_{L}"] = ("unsteady", [f"mesh.level={L}", "physics.Re=100",
                                           f"run.end_t_star={unsteady_t}", f"outputs.write_fields_t_star={unsteady_t}"])
    base = load_config(overrides=[f"mesh.level={dt_level}"])
    dt_half = derived(base)["dt"] / 2
    jobs[f"re100_{dt_level}_dthalf"] = ("unsteady", [f"mesh.level={dt_level}", "physics.Re=100",
                                                    f"numerics.dt={dt_half}", f"run.end_t_star={unsteady_t}",
                                                    f"outputs.write_fields_t_star={unsteady_t}"])
    for b in spans:
        jobs[f"re020_{dt_level}_span{b:g}"] = ("steady", [f"mesh.level={dt_level}", "physics.Re=20",
                                                           "run.kick_alpha=0", f"geometry.span={b}",
                                                           f"run.end_t_star={steady_t}",
                                                           f"outputs.write_fields_t_star={steady_t}"])
    return jobs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="outputs/stage1")
    ap.add_argument("--work", default="work/stage1")
    ap.add_argument("--levels", default="L1,L2,L3")
    ap.add_argument("--dt-level", default="L1")
    ap.add_argument("--spans", default="0.1,4")
    ap.add_argument("--unsteady-t-star", type=float, default=150.0)
    ap.add_argument("--steady-t-star", type=float, default=80.0)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--smoke", action="store_true", help="short interface check only (not physics)")
    a = ap.parse_args(argv)
    if a.smoke:
        a.levels, a.unsteady_t_star, a.steady_t_star, a.spans = "L0,L1", 6.0, 3.0, "0.1"
    levels = a.levels.split(",")
    spans = [float(x) for x in a.spans.split(",") if x]
    jobs = plan(levels, a.dt_level, spans, a.unsteady_t_star, a.steady_t_star)
    work, out = Path(a.work), Path(a.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    cfgs = {k: load_config(overrides=o) for k, (_, o) in jobs.items()}

    def run(name):
        t0 = time.time()
        info = runner.run_case(cfgs[name], work / name)
        return name, time.time() - t0, info

    # most expensive first
    order = sorted(jobs, key=lambda k: -derived(cfgs[k])["dt_star"] ** -1 *
                   (cfgs[k]["mesh"]["levels"][cfgs[k]["mesh"]["level"]]["n_theta"] ** 2))
    walls = {}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for name, wall, info in ex.map(run, order):
            walls[name] = wall
            print(f"[stage1] {name} done ({wall:.0f} s)", flush=True)

    results = {}
    for name, (kind, _) in jobs.items():
        r = analyse(work / name, cfgs[name], kind)
        r["config_hash"] = config_hash(cfgs[name])
        r["wall_s"] = walls[name]
        results[name] = r
        for sub in ("cases", "configs", "mesh_checks", "forces", "probes"):
            (out / sub).mkdir(exist_ok=True)
        case = work / name
        dst = out / "cases" / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(case, dst, ignore=shutil.ignore_patterns("[1-9]*", "0.*", "polyMesh", "forces",
                                                                 "probes", "surfacePressure", "wallFlux"))
        shutil.copy(case / "cwb_config.yaml", out / "configs" / f"{name}.yaml")
        shutil.copy(case / "mesh_check.json", out / "mesh_checks" / f"{name}.json")
        shutil.copy(next((case / "postProcessing" / "forces").rglob("forces.dat")), out / "forces" / f"{name}.dat")
        for fo, fld in (("probes", "U"), ("probes", "p"), ("surfacePressure", "p")):
            src = next((case / "postProcessing" / fo).rglob(fld))
            shutil.copy(src, out / "probes" / f"{name}_{fo}_{fld}.dat")

    # refinement table
    rows = []
    for L in levels:
        u, s_ = results[f"re100_{L}"], results[f"re020_{L}"]
        rows.append({"study": "mesh", "case": f"re100_{L}", "level": L, "n_cells": u["n_cells"],
                     "dt_s": u["dt_s"], "Cd_mean": u.get("Cd_mean"), "Cl_rms_fluct": u.get("Cl_rms_fluct"),
                     "St": u.get("St"), "dp_mean_pa": u.get("dp_front_rear_mean_pa"),
                     "Cd_steady_Re20": s_.get("Cd"), "dp_steady_Re20_pa": s_.get("dp_front_rear_pa")})
    dtl = results[f"re100_{a.dt_level}_dthalf"]
    rows.append({"study": "dt_half", "case": f"re100_{a.dt_level}_dthalf", "level": a.dt_level,
                 "n_cells": dtl["n_cells"], "dt_s": dtl["dt_s"], "Cd_mean": dtl.get("Cd_mean"),
                 "Cl_rms_fluct": dtl.get("Cl_rms_fluct"), "St": dtl.get("St"),
                 "dp_mean_pa": dtl.get("dp_front_rear_mean_pa"), "Cd_steady_Re20": None,
                 "dp_steady_Re20_pa": None})
    for b in spans:
        sp = results[f"re020_{a.dt_level}_span{b:g}"]
        rows.append({"study": "span", "case": f"re020_{a.dt_level}_span{b:g}", "level": a.dt_level,
                     "n_cells": sp["n_cells"], "dt_s": sp["dt_s"], "Cd_mean": None, "Cl_rms_fluct": None,
                     "St": None, "dp_mean_pa": None, "Cd_steady_Re20": sp.get("Cd"),
                     "dp_steady_Re20_pa": sp.get("dp_front_rear_pa"), "span_m": b})
    with open(out / "refinement.csv", "w", newline="") as fh:
        keys = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 99)
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    for name, r in results.items():
        r["mass_imbalance_rel"] = r.get("mass_imbalance_rel_max")
    conv = {}
    if len(levels) >= 3:
        L1, L2, L3 = levels[-3:]
        for q in ("Cd_mean", "St", "Cl_rms_fluct", "dp_front_rear_mean_pa"):
            vals = [results[f"re100_{L}"].get(q) for L in (L1, L2, L3)]
            if None not in vals:
                o = observed_order(*vals)
                conv[f"re100_{q}"] = {"levels": [L1, L2, L3], "values": vals, "type": o["type"],
                                      "observed_order": o["p"] if o["type"] == "monotone" else None,
                                      "extrapolated": o.get("extrapolated"), "GCI_fine": o.get("GCI_fine"),
                                      "U_rel": o["U_rel"]}
        for q in ("Cd", "dp_front_rear_pa"):
            vals = [results[f"re020_{L}"][q] for L in (L1, L2, L3)]
            o = observed_order(*vals)
            conv[f"re020_{q}"] = {"levels": [L1, L2, L3], "values": vals, "type": o["type"],
                                  "observed_order": o["p"] if o["type"] == "monotone" else None,
                                  "extrapolated": o.get("extrapolated"), "GCI_fine": o.get("GCI_fine"),
                                  "U_rel": o["U_rel"]}
    finest = levels[-1]
    best = {"re020": {}, "re100": {}}
    for q in ("Cd", "dp_front_rear_pa"):
        c = conv.get(f"re020_{q}", {})
        best["re020"][q] = {"value": results[f"re020_{finest}"][q], "case": f"re020_{finest}",
                            "uncertainty_rel": c.get("U_rel"), "convergence": c.get("type")}
    for q in ("Cd_mean", "Cl_rms_fluct", "St", "dp_front_rear_mean_pa"):
        c = conv.get(f"re100_{q}", {})
        best["re100"][q] = {"value": results[f"re100_{finest}"].get(q), "case": f"re100_{finest}",
                            "uncertainty_rel": c.get("U_rel"), "convergence": c.get("type")}
    base_b = results[f"re020_{a.dt_level}"]
    span_check = {f"{b:g}": {"Cd": results[f"re020_{a.dt_level}_span{b:g}"]["Cd"],
                             "Cd_rel_diff": abs(results[f"re020_{a.dt_level}_span{b:g}"]["Cd"] - base_b["Cd"]) / base_b["Cd"]}
                  for b in spans}
    ref_u = results[f"re100_{a.dt_level}"]
    dt_check = {f"{q}_rel_change": abs(dtl[q] - ref_u[q]) / abs(ref_u[q]) for q in ("Cd_mean", "St", "Cl_rms_fluct")
                if q in dtl and q in ref_u}
    metrics = {"units": {"Cd": "-", "Cl": "-", "St": "-", "f_shed_hz": "Hz", "dp": "Pa",
                         "time": "t* = t U_ref/D", "mass_imbalance": "relative"},
               "definitions": {"C": "F / (0.5 rho U_ref^2 D b), F = pressure + viscous force on CYLINDER",
                               "Cl_rms_fluct": "sqrt(mean((Cl - mean Cl)^2)) over the analysis window",
                               "St": "f_shed D / U_ref from the lift spectrum (Hann window, zero padding, parabolic peak)",
                               "dp": "p(theta=180 deg) - p(theta=0 deg) at taps r = D/2 + 0.001 D, rho times kinematic p"},
               "cases": results, "best_estimate": best, "convergence": conv, "span_study": span_check,
               "dt_study": dt_check, "smoke": a.smoke}
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=float))
    print(json.dumps({k: v for k, v in metrics.items() if k in ("best_estimate", "convergence", "span_study", "dt_study")}, indent=1, default=float))


if __name__ == "__main__":
    main()
