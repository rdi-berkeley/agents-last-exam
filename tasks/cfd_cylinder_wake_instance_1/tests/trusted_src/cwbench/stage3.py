"""Stage 3: scenario runs (spin-up + baseline, controlled continuation) and per-scenario metrics.

Public infrastructure used by the reference solution, the starter and the evaluator.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import math
from pathlib import Path

import numpy as np

from . import metrics, runner
from .config import derived, load_config, config_hash, deep_merge
from .control import host


def scenario_config(scen: dict, level: str = "L1", dt: float | None = None, numerics: dict | None = None) -> dict:
    o = [f"mesh.level={level}", f"physics.Re={scen['Re']}", "run.cylinder_bc=cwb"]
    if dt:
        o.append(f"numerics.dt={dt}")
    config = load_config(overrides=o)
    config["numerics"] = deep_merge(config["numerics"], numerics or {})
    return config


def timing(cfg: dict, scen: dict) -> dict:
    """Snapshot (control start) and end times on the solver time grid."""
    d = derived(cfg)
    s3 = cfg["stage3"]
    n_ctrl = host.control_settings(cfg)["interval_steps"]
    n_snap = int(round((s3["spinup_t_star"] + float(scen.get("phase_offset_t_star", 0.0))) / d["dt_star"]))
    n_run = int(round(s3["control_t_star"] / d["dt_star"]))
    n_run = n_ctrl * int(math.ceil(n_run / n_ctrl))
    return {"n_snap": n_snap, "t_snap": n_snap * d["dt"], "t_end": (n_snap + n_run) * d["dt"],
            "t_snap_star": n_snap * d["dt_star"], "t_end_star": (n_snap + n_run) * d["dt_star"],
            "window_star": ((n_snap + n_run) * d["dt_star"] - s3["window_t_star"], (n_snap + n_run) * d["dt_star"])}


def spinup(work: Path, name: str, scen: dict, level: str = "L1", dt: float | None = None,
           numerics: dict | None = None) -> dict:
    """Uncontrolled run: kick, spin-up, snapshot at t_snap, continuation = baseline."""
    cfg = scenario_config(scen, level, dt, numerics)
    tm = timing(cfg, scen)
    cfg["outputs"]["write_fields_t_star"] = tm["t_snap_star"]
    case = Path(work) / f"base_{name}_{level}"
    runner.run_case(cfg, case, end_time=tm["t_end"])
    snap = [n for v, n in runner.time_dirs(case) if abs(v - tm["t_snap"]) < 1e-9 + 1e-6 * tm["t_snap"]]
    if not snap:
        raise RuntimeError(f"no snapshot at t = {tm['t_snap']} in {case}")
    base = metrics.window_metrics(metrics.forces_and_power(case, cfg), cfg, *tm["window_star"])
    return {"case": str(case), "snapshot": snap[0], "timing": tm, "baseline": base,
            "config_hash": config_hash(cfg)}


def controlled(work: Path, name: str, scen: dict, sp: dict, controller_dir: Path, tag: str,
               level: str = "L1", dt: float | None = None, numerics: dict | None = None, **host_kw) -> dict:
    cfg = scenario_config(scen, level, dt, numerics)
    tm = sp["timing"]
    case = Path(work) / f"ctrl_{tag}_{name}_{level}"
    summ = host.run_controlled(cfg, case, (sp["case"], sp["snapshot"]), tm["t_end"], controller_dir,
                               {"noise_u": scen.get("noise_u", 0.0), "noise_p": scen.get("noise_p", 0.0),
                                "delay": int(scen.get("delay", 0)), "seed": int(scen.get("seed", 0))},
                               **host_kw)
    out = {"case": str(case), "host": summ}
    if summ["status"] != "complete":
        return out
    fp = metrics.forces_and_power(case, cfg)
    m = metrics.window_metrics(fp, cfg, *tm["window_star"])
    s3 = cfg["stage3"]
    J = metrics.objective(m, sp["baseline"], s3["lambda_L"])
    feasible = (abs(m["Cl_mean"]) <= s3["mean_lift_limit"] and summ["violations_bound"] == 0 and
                summ["violations_rate"] == 0 and summ["nonfinite_commands"] == 0 and m["finite"])
    out.update({"metrics": m, "J": J, "improvement": 1 - J / (1 + s3["lambda_L"]), "feasible": feasible})
    write_forces_and_power(case / "forces_and_power.csv", fp)
    return out


def write_forces_and_power(path: Path, fp: dict) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "t_star", "Cd", "Cl", "Mz_Nm", "alpha", "omega_rad_s", "P_act_W"])
        for i in range(len(fp["t"])):
            w.writerow([f"{fp['t'][i]:.8f}", f"{fp['t_star'][i]:.6f}", f"{fp['Cd'][i]:.8g}",
                        f"{fp['Cl'][i]:.8g}", f"{fp['Mz'][i]:.8g}", f"{fp['alpha'][i]:.8g}",
                        f"{fp['omega'][i]:.8g}", f"{fp['P_act'][i]:.8g}"])


def main(argv=None):
    ap = argparse.ArgumentParser(description="run a controller on the public dev scenarios")
    ap.add_argument("--controller", required=True)
    ap.add_argument("--work", default="work/stage3")
    ap.add_argument("--scenarios", default="D1,D2,D3")
    ap.add_argument("--level", default="L1")
    ap.add_argument("--tag", default="run")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    cfg0 = load_config()
    scens = {k: cfg0["stage3"]["dev_scenarios"][k] for k in a.scenarios.split(",")}
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)

    def one(k):
        sp = spinup(work, k, scens[k], a.level)
        r = controlled(work, k, scens[k], sp, Path(a.controller), a.tag, a.level)
        return k, {"scenario": scens[k], "baseline": sp["baseline"], **r}

    with cf.ThreadPoolExecutor(a.jobs) as ex:
        res = dict(ex.map(one, scens))
    txt = json.dumps(res, indent=1, default=float)
    if a.out:
        Path(a.out).write_text(txt)
    for k, r in res.items():
        print(k, r.get("J"), r.get("feasible"), r["host"]["status"], r.get("metrics", {}).get("Cd_mean"),
              r.get("metrics", {}).get("Cl_rms"))


if __name__ == "__main__":
    main()
