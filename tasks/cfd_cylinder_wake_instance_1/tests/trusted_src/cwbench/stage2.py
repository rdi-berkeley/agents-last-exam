"""Stage 2 (reference): sparse-observation identification of nu and the inlet-modulation
amplitude a (forcing phase phi and the wake phase are nuisance parameters).

Method
  features   harmonic regression at the forcing frequency + shedding-band RMS and dominant
             frequency of the residual (features.py); only phase-invariant ones are used:
             u, v: mean, residual RMS, (v) shedding frequency; dp: mean, Z1, residual RMS.
  objective  J = sum over channels/features of ((F_sim - F_obs) / s)^2 with s^2 = wake-phase variance
             (training-length window slid over a simulated record) + noise variance (published
             Gaussian noise) + (0.2 % of the feature)^2; the shedding phase never enters.
  phase      phi is estimated in closed form from dp: advancing the forcing phase multiplies Z1 by
             exp(i dphi); a scales Z1 to first order (complex least squares for a e^{i phi});
             the wake (shedding) phase never enters.
  search     (1) CFD grid in Re on L1 (a = a0, phi = 0) with cubic interpolation of the features
             in Re -> (Re, a, phi);  (2) three L1 runs around the estimate (+-4), parabola in Re,
             repeated once if the minimum leaves the bracket;  (2c) three L3 runs (+-2) around it,
             parabola in Re, bracket +-3 shifted once if the minimum lies outside (the
             working-mesh discretisation error dominates the noise-limited uncertainty);  (3) revalidation run on L3 with the final
             estimate.  (An L2 space-mapping bias correction was tried and over-corrected.)
  stopping   fixed sequence above (no open-ended iteration).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import math
import time
from pathlib import Path

import numpy as np
import yaml
from scipy.interpolate import CubicSpline
from scipy.optimize import minimize_scalar

from . import features as F
from . import runner
from .config import load_config
from .records import obs_counts, sample

T0_FORWARD = 1.764          # s, spin-up before tau = 0 in forward runs (30 t*, multiple of obs_dt)
A0 = 0.075


def forward_config(Re, a, phi, f_hz, level, dt=None):
    f_hz = float(f"{float(f_hz):.10g}")        # canonical: 0.07*17 = 1.1900000000000002 -> 1.19
    o = [f"mesh.level={level}", f"physics.Re={Re}", "outputs.write_fields_t_star=1000"]
    if dt:
        o.append(f"numerics.dt={dt}")
    cfg = load_config(overrides=o)
    n = sum(obs_counts(cfg))
    end = T0_FORWARD + n * cfg["stage2"]["obs_dt_s"]
    cfg["run"]["end_t_star"] = end * cfg["physics"]["U_ref"] / cfg["physics"]["D"]
    cfg["run"]["inlet_modulation"] = {"a": float(a), "f_hz": float(f_hz), "phi_rad": float(phi),
                                      "t0": T0_FORWARD}
    return cfg


def forward(work: Path, Re, a, phi, f_hz, level):
    f_hz = float(f"{float(f_hz):.10g}")
    cfg = forward_config(Re, a, phi, f_hz, level)
    name = f"fw_f{f_hz:.4f}_{level}_Re{Re:.4f}_a{a:.5f}_phi{phi:.4f}"
    t = time.time()
    runner.run_case(cfg, work / name)
    rec = sample(work / name, cfg, T0_FORWARD)
    return name, rec, time.time() - t


def load_obs(exp_dir: Path):
    meta = yaml.safe_load((exp_dir / "experiment.yaml").read_text())
    with open(exp_dir / "observations.csv") as fh:
        rows = list(csv.reader(fh))
    head = rows[0]
    arr = np.array(rows[1:], float)
    rec = {h: arr[:, i] for i, h in enumerate(head)}
    return meta, rec


def channel_list(meta):
    return [f"{s}_{c}" for s in meta["sensors"] for c in ("u", "v")] + ["dp_pa"]


def feats(rec, chans, f_hz, t_ref, sl, noise):
    tau = rec["tau"][sl]
    return {c: F.channel_features(tau, rec[c][sl], f_hz, t_ref,
                                  noise["dp_std_pa"] if c == "dp_pa" else noise["u_v_std_m_s"])
            for c in chans}


def scales(meta, n):
    """Feature scales: noise-propagated standard error or a model-discrepancy allowance."""
    U = meta["U_ref_m_s"]
    q = 0.5 * meta["rho_kg_m3"] * U * U
    su, sp = meta["noise"]["u_v_std_m_s"], meta["noise"]["dp_std_pa"]
    return {"vel": {"mean": max(su / math.sqrt(n), 0.01 * U), "Z1": max(su * math.sqrt(2 / n), 0.01 * U),
                    "rms_res": 0.02 * U, "f_res_star": 0.002},
            "dp": {"mean": max(sp / math.sqrt(n), 0.01 * q), "Z1": max(sp * math.sqrt(2 / n), 0.01 * q),
                   "rms_res": 0.01 * q}}


def phase_noise_scales(rec, chans, f_hz, t_ref, n, noise, rel_floor=0.002):
    """Feature scales = sqrt(wake-phase variance + noise variance + (rel_floor |feature|)^2).
    The wake-phase part is the spread of each feature when the training-length window slides over a
    simulated record (the forcing phase is re-referenced to each window start, so only the unknown
    shedding phase varies); the noise part is analytic for the published Gaussian noise."""
    N = len(rec["tau"])
    vals = {}
    for s0 in range(0, N - n + 1, 12):
        for c in chans:
            ft = F.channel_features(rec["tau"][s0:s0 + n], rec[c][s0:s0 + n], f_hz, t_ref)
            ft = F.rotate(ft, -2 * math.pi * f_hz * rec["tau"][s0])
            for k in F.SCORED[F.kind(c)]:
                vals.setdefault((c, k), []).append(ft[k])
    sc = {}
    for (c, k), v in vals.items():
        v = np.array(v)
        spread = float(np.std(np.abs(v - v.mean())) * math.sqrt(2)) if k == "Z1" else float(np.std(v))
        sig = noise["dp_std_pa"] if c == "dp_pa" else noise["u_v_std_m_s"]
        sn = {"Z1": sig * math.sqrt(2 / n), "mean": sig / math.sqrt(n), "rms_res": sig / math.sqrt(2 * n)}.get(k, 1e-4)
        sc[(c, k)] = float(math.sqrt(spread ** 2 + sn ** 2 + (rel_floor * abs(v.mean())) ** 2))
    return sc


def objective(sim, obs, sc, chans):
    """Sum of squared normalised differences of the phase-invariant features (features.SCORED):
    velocity channels contribute mean, residual RMS and (v) shedding frequency; dp contributes mean,
    forced complex amplitude Z1 and residual RMS."""
    J = 0.0
    for c in chans:
        for k in F.SCORED[F.kind(c)]:
            d = abs(sim[c][k] - obs[c][k]) if k == "Z1" else sim[c][k] - obs[c][k]
            J += (d / sc[(c, k)]) ** 2
    return J


def best_amplitude_phase(sim0, obs, sc, chans, a_sim, phi_sim):
    """Complex least squares for kappa = (a/a_sim) exp(i (phi - phi_sim)) on the Z1 of the channels
    whose forced amplitude is phase-invariant (dp only; see features.SCORED)."""
    num, den = 0j, 0.0
    for c in chans:
        if "Z1" not in F.SCORED[F.kind(c)]:
            continue
        s = sc[(c, "Z1")]
        num += sim0[c]["Z1"].conjugate() * obs[c]["Z1"] / s ** 2
        den += abs(sim0[c]["Z1"]) ** 2 / s ** 2
    k = num / den
    return a_sim * abs(k), (phi_sim + math.atan2(k.imag, k.real)) % (2 * math.pi)


def adjust(sim0, a_sim, phi_sim, a, phi):
    return {c: F.rotate(F.scale_forcing(v, a / a_sim), phi - phi_sim) for c, v in sim0.items()}


def estimate_experiment(exp_dir: Path, work: Path, grid_level: str, refine_level: str,
                        Re_grid, jobs: int, history: list, bias_level: str | None = None,
                        reval_level: str = "L3", final_level: str | None = "L3"):
    meta, obs_rec = load_obs(exp_dir)
    name = meta["experiment"]
    f_hz = float(meta["forcing"]["f_hz"])
    U, D = meta["U_ref_m_s"], meta["D_m"]
    t_ref = D / U
    chans = channel_list(meta)
    n_tr = len(obs_rec["tau"])
    sl = slice(0, n_tr)
    obs = feats(obs_rec, chans, f_hz, t_ref, sl, meta["noise"])
    sc = None                     # set from a grid record (phase_noise_scales), refreshed on the fine level
    zero = {"u_v_std_m_s": 0.0, "dp_std_pa": 0.0}

    def evaluate(Re, a, phi, level, stage):
        nm, rec, wall = forward(work, Re, a, phi, f_hz, level)
        fs = feats(rec, chans, f_hz, t_ref, sl, zero)
        J = objective(fs, obs, sc, chans) if sc is not None else float("nan")
        history.append({"experiment": name, "eval": len(history), "stage": stage, "level": level,
                        "Re": Re, "nu_m2_s": U * D / Re, "a": a, "phi_rad": phi, "J": J,
                        "wall_s": round(wall, 1), "case": nm})
        return fs, rec, J

    # (1) grid in Re on the working mesh
    with cf.ThreadPoolExecutor(jobs) as ex:
        grid = list(ex.map(lambda R: evaluate(R, A0, 0.0, grid_level, "grid"), Re_grid))
    # feature scales from the wake-phase spread of the grid record closest to the data
    sc0 = phase_noise_scales(grid[len(grid) // 2][1], chans, f_hz, t_ref, n_tr, meta["noise"])
    ibest = int(np.argmin([objective(g[0], obs, sc0, chans) for g in grid]))
    sc = phase_noise_scales(grid[ibest][1], chans, f_hz, t_ref, n_tr, meta["noise"])
    for h in history:
        if h["experiment"] == name and h["stage"] == "grid" and h["Re"] in Re_grid:
            h["J"] = objective(grid[Re_grid.index(h["Re"])][0], obs, sc, chans)
    keys = [(c, k) for c in chans for k in ("mean", "Z1", "rms_res", "f_res_star")]

    def interp(Re):
        out = {c: {} for c in chans}
        for c, k in keys:
            ys = [g[0][c][k] for g in grid]
            if k == "Z1":
                re_ = CubicSpline(Re_grid, [y.real for y in ys])(Re)
                im_ = CubicSpline(Re_grid, [y.imag for y in ys])(Re)
                out[c][k] = complex(re_, im_)
            else:
                out[c][k] = float(CubicSpline(Re_grid, ys)(Re))
            out[c]["Z2"] = 0j
        return out

    def J_of_Re(Re):
        s0 = interp(Re)
        a, phi = best_amplitude_phase(s0, obs, sc, chans, A0, 0.0)
        return objective(adjust(s0, A0, 0.0, a, phi), obs, sc, chans), a, phi

    Js = [J_of_Re(R)[0] for R in Re_grid]
    i0 = int(np.argmin(Js))
    lo, hi = Re_grid[max(0, i0 - 1)], Re_grid[min(len(Re_grid) - 1, i0 + 1)]
    r = minimize_scalar(lambda R: J_of_Re(R)[0], bounds=(lo, hi), method="bounded")
    Re1 = float(r.x)
    _, a1, phi1 = J_of_Re(Re1)
    stage1 = {"Re": Re1, "a": a1, "phi": phi1, "J_interp": float(r.fun)}

    # (2) local refinement (three runs around the estimate, parabola in Re)
    def refine(Re_c, a_c, phi_c, obs_f, stage):
        dRe = 4.0
        bracket = [Re_c - dRe, Re_c, Re_c + dRe]
        for it in range(2):
            with cf.ThreadPoolExecutor(jobs) as ex:
                res = list(ex.map(lambda R: evaluate(R, a_c, phi_c, refine_level, f"{stage}{it}"), bracket))
            Jr = []
            for (fs, _, _), R in zip(res, bracket):
                a_, p_ = best_amplitude_phase(fs, obs_f, sc, chans, a_c, phi_c)
                Jr.append((objective(adjust(fs, a_c, phi_c, a_, p_), obs_f, sc, chans), a_, p_, fs))
            c2 = np.polyfit(bracket, [j[0] for j in Jr], 2)
            Rn = -c2[1] / (2 * c2[0]) if c2[0] > 0 else bracket[int(np.argmin([j[0] for j in Jr]))]
            if bracket[0] <= Rn <= bracket[2] or it == 1:
                Rn = float(min(max(Rn, bracket[0] - dRe), bracket[2] + dRe))
                break
            bracket = [Rn - dRe, Rn, Rn + dRe]
        k = int(np.argmin([abs(R - Rn) for R in bracket]))
        return Rn, Jr[k][1], Jr[k][2], Jr[k][3]

    Re2, a2, phi2, fs2 = refine(Re1, a1, phi1, obs, "refine")
    bias = None
    if bias_level:
        # (2b) discretisation-bias correction: same parameters on the finer mesh, shift the observed
        # features by (fine - working) and refine again on the working mesh (space mapping)
        fsb, _, _ = evaluate(Re2, a2, phi2, bias_level, "bias")
        fs_w, _, _ = evaluate(Re2, a2, phi2, refine_level, "bias_ref")
        obs_c = {}
        for c in chans:
            obs_c[c] = dict(obs[c])
            for k in ("mean", "Z1", "rms_res", "f_res_star"):
                obs_c[c][k] = obs[c][k] - (fsb[c][k] - fs_w[c][k])
        bias = {c: {k: (fsb[c][k] - fs_w[c][k]) for k in ("mean", "rms_res", "f_res_star")} for c in chans}
        Re2, a2, phi2, _ = refine(Re2, a2, phi2, obs_c, "refine_bc")

    # (2c) final local refinement on a fine public level (discretisation error of the working mesh
    #      is the dominant error, see identifiability study): bracket +-2 in Re, parabola in J
    if final_level:
        br = [Re2 - 3.0, Re2, Re2 + 3.0]
        for it in range(2):
            with cf.ThreadPoolExecutor(jobs) as ex:
                resf = list(ex.map(lambda R: evaluate(R, a2, phi2, final_level, f"final{it}"), br))
            if it == 0:   # fine-level feature scales from the centre record
                sc = phase_noise_scales(resf[1][1], chans, f_hz, t_ref, n_tr, meta["noise"])
            Jfl = []
            for (fs_, _, _), R in zip(resf, br):
                a_, p_ = best_amplitude_phase(fs_, obs, sc, chans, a2, phi2)
                Jfl.append((objective(adjust(fs_, a2, phi2, a_, p_), obs, sc, chans), a_, p_))
            c2 = np.polyfit(br, [j[0] for j in Jfl], 2)
            Rn = -c2[1] / (2 * c2[0]) if c2[0] > 0 else br[int(np.argmin([j[0] for j in Jfl]))]
            inside = br[0] <= Rn <= br[2]
            Rn = float(min(max(Rn, br[0] - 3.0), br[2] + 3.0))
            k = int(np.argmin([abs(R - Rn) for R in br]))
            a2, phi2 = Jfl[k][1], Jfl[k][2]
            if inside:
                break
            br = [Rn - 3.0, Rn, Rn + 3.0]
        Re2 = Rn

    # (3) revalidation with the actual solver at the final estimate
    fs, rec, Jf = evaluate(Re2, a2, phi2, reval_level, "revalidation")
    return {"experiment": name, "Re": Re2, "nu_m2_s": U * D / Re2, "a": a2, "phi_rad": phi2,
            "t0_s": T0_FORWARD, "mesh_level": reval_level, "J_final": Jf, "stage1_grid": stage1, "revalidation_case": history[-1]["case"],
            "f_hz": f_hz}, rec, obs_rec, meta, chans


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default="public_data/stage2")
    ap.add_argument("--experiments", default="EXP0,EXPA,EXPB")
    ap.add_argument("--out", default="outputs/stage2")
    ap.add_argument("--work", default="work/stage2")
    ap.add_argument("--grid-level", default="L1")
    ap.add_argument("--refine-level", default="L1")
    ap.add_argument("--bias-level", default="", help="finer mesh for a space-mapping bias correction ('' = none)")
    ap.add_argument("--final-level", default="L3", help="level of the final local refinement ('' = none)")
    ap.add_argument("--reval-level", default="L3")
    ap.add_argument("--re-grid", default="70,80,90,100,110,120,130,140")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args(argv)
    out, work = Path(a.out), Path(a.work)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    Re_grid = [float(x) for x in a.re_grid.split(",")]
    history, est = [], {}
    fit_rows, pred_rows = [], []
    exps = a.experiments.split(",")

    def one(e):
        return e, estimate_experiment(Path(a.data) / e, work, a.grid_level, a.refine_level, Re_grid, a.jobs,
                                      history, a.bias_level or None, a.reval_level, a.final_level or None)

    with cf.ThreadPoolExecutor(len(exps)) as ex:
        done = dict(ex.map(one, exps))
    import shutil
    for e in exps:
        r, rec, obs_rec, meta, chans = done[e]
        est[e] = r
        dst = out / "revalidation" / e
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(work / r["revalidation_case"], dst,
                        ignore=shutil.ignore_patterns("[1-9]*", "0.[0-9]*", "polyMesh"))
        n_tr = len(obs_rec["tau"])
        req = meta["prediction_request"]
        for c in chans:
            for i in range(n_tr):
                fit_rows.append([e, c, f"{obs_rec['tau'][i]:.6f}", obs_rec[c][i], rec[c][i]])
        n_all = req["n_train"] + req["n_holdout"]
        for c in req["heldout_sensor_channels"]:
            for i in range(n_all):
                pred_rows.append([e, c, f"{rec['tau'][i]:.6f}", rec[c][i]])
        for c in req["heldout_interval_channels"]:
            for i in range(req["n_train"], n_all):
                pred_rows.append([e, c, f"{rec['tau'][i]:.6f}", rec[c][i]])
    (out / "estimated_parameters.json").write_text(json.dumps(
        {"units": {"nu_m2_s": "m^2/s", "a": "-", "phi_rad": "rad", "Re": "U_ref D / nu"},
         "method": __doc__, "experiments": est}, indent=2))
    with open(out / "observations_fit.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["experiment", "channel", "tau_s", "observed", "fitted"])
        w.writerows(fit_rows)
    with open(out / "predictions.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["experiment", "channel", "tau_s", "value"])
        w.writerows(pred_rows)
    with open(out / "optimization_history.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(history[0]))
        w.writeheader()
        w.writerows(history)
    print(json.dumps(est, indent=1))


if __name__ == "__main__":
    main()
