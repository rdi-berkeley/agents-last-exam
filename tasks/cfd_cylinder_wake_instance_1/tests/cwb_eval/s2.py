"""Stage 2 scoring (30 points): pipeline validity (8), parameter recovery (12), held-out
prediction (10).  Held-out metrics are the pre-declared features of features.py; no phase
alignment or refit against the truth is performed."""
from __future__ import annotations

import csv
import math
import re
import subprocess
from collections import defaultdict
from pathlib import Path

import numpy as np

from cwbench import features as F
from cwbench import foam
from cwbench.config import load_config
from cwbench.errors import CandidateDataError
from cwbench.records import obs_counts, sample

from .common import Report, get, load_csv, load_json, num, ramp, rel_err
from .dictionaries import copy_inputs, inputs_are_safe
from .physical_boundary import wall_errors
from .structured_evidence import uncertainty_ok
from .s1 import ALLOWED_DDT, ALLOWED_DIV, foamdict, last_number, vector, check_mesh, extra_numerics_errors

EXPS = ("EXPA", "EXPB")


def observations_match(rows, experiment, velocity_scale, pressure_scale):
    source = Path(__file__).resolve().parents[1] / "assets/observations" / f"{experiment}.csv"
    with source.open(newline="") as handle:
        published = list(csv.DictReader(handle))
    submitted = series(rows, experiment, "observed") or {}
    times = np.array([float(row["tau"]) for row in published])
    for channel in published[0]:
        if channel == "tau":
            continue
        values = submitted.get(channel)
        expected = np.array([float(row[channel]) for row in published])
        scale = pressure_scale if channel == "dp_pa" else velocity_scale
        if (values is None or len(values) != len(times) or np.max(np.abs(values[:, 0] - times)) > 1e-6
                or np.max(np.abs(values[:, 1] - expected)) > 1e-4 * scale):
            return False
    return True


def read_truth(private: Path, exp: str):
    import json
    t = json.loads((private / "stage2" / exp / "truth.json").read_text())
    with open(private / "stage2" / exp / "record_clean.csv") as fh:
        rows = list(csv.reader(fh))
    arr = np.array(rows[1:], float)
    rec = {h: arr[:, i] for i, h in enumerate(rows[0])}
    return t, rec


def series(rows, exp, value_key="value"):
    out = defaultdict(list)
    for r in rows:
        if r.get("experiment") != exp:
            continue
        tau, v = num(r.get("tau_s")), num(r.get(value_key))
        if tau is None or v is None:
            return None
        out[r.get("channel")].append((tau, v))
    return {c: np.array(sorted(v)) for c, v in out.items()}


def feature_errors(pred: np.ndarray, truth_tau, truth_x, f_hz, t_ref, U, q, is_dp, is_v):
    """Normalised feature errors of a predicted channel on the truth time grid."""
    if pred is None or len(pred) != len(truth_tau) or np.max(np.abs(pred[:, 0] - truth_tau)) > 1e-6:
        return None
    ft = F.channel_features(truth_tau, truth_x, f_hz, t_ref)
    fp = F.channel_features(truth_tau, pred[:, 1], f_hz, t_ref)
    s = q if is_dp else U
    # phase-invariant features only (features.SCORED): Z1 only for dp
    e = {"mean": abs(fp["mean"] - ft["mean"]) / s,
         "rms_res": abs(fp["rms_res"] - ft["rms_res"]) / max(ft["rms_res"], 0.01 * s)}
    if is_dp:
        e["Z1"] = abs(fp["Z1"] - ft["Z1"]) / max(abs(ft["Z1"]), 0.01 * s)
    if is_v:
        e["f_res"] = abs(fp["f_res_star"] - ft["f_res_star"]) / ft["f_res_star"]
    return e


def score(sub: Path, work: Path, private: Path, prot: dict, rep: Report, rerun: bool = True) -> None:
    s2 = sub / "stage2"
    cfg = load_config()
    U, D, rho = cfg["physics"]["U_ref"], cfg["physics"]["D"], cfg["physics"]["rho"]
    q, t_ref = 0.5 * rho * U * U, D / U
    rng = cfg["stage2"]["ranges"]
    est = get(load_json(s2, "estimated_parameters.json"), "experiments") or {}
    est = {name: value for name, value in est.items() if isinstance(value, dict)} if isinstance(est, dict) else {}
    hist = load_csv(s2, "optimization_history.csv") or []
    fit = load_csv(s2, "observations_fit.csv") or []
    pred = load_csv(s2, "predictions.csv") or []
    tol = prot["stage2"]

    # ------------------------------------------------------------ (a) pipeline 8
    valid = []
    complete = []
    for e in EXPS:
        p = est.get(e) or {}
        nu, a = num(p.get("nu_m2_s")), num(p.get("a"))
        ok = nu is not None and a is not None and num(p.get("phi_rad")) is not None and num(p.get("t0_s")) is not None
        if ok and nu > 0:
            Re = U * D / nu
            start = num(p.get("t0_s"))
            ok = (rng["Re"][0] <= Re <= rng["Re"][1] and rng["a"][0] <= a <= rng["a"][1]
                  and start >= 0 and abs(start / 0.007 - round(start / 0.007)) < 1e-6)
        else:
            ok = False
        uncertainty = p.get("uncertainty", {})
        valid.append(ok)
        complete.append(ok and isinstance(uncertainty, dict) and all(uncertainty_ok(uncertainty.get(field)) for field in ("nu_rel", "a_rel")))
    files_ok = bool(hist) and bool(fit) and bool(pred) and all(observations_match(fit, experiment, U, q) for experiment in EXPS)
    rep.add("S2.a.files", 2.0 * (0.5 * files_ok + 0.5 * np.mean(complete)), 2.0,
            "required files, finite estimates within the public ranges, t0_s and nonnegative uncertainties declared")
    hs = []
    for e in EXPS:
        rows = [r for r in hist if r.get("experiment") == e and num(r.get("J")) is not None
                and num(r.get("nu_m2_s")) is not None]
        final = est.get(e) or {}
        match = any(rel_err(num(r.get("nu_m2_s")), num(final.get("nu_m2_s"))) < 1e-6 and
                    rel_err(num(r.get("a")), num(final.get("a"))) < 1e-6 for r in rows)
        hs.append(float(bool(rows)) * (1.0 if match else 0.5))
    rep.add("S2.a.history", 2.0 * float(np.mean(hs)), 2.0,
            "finite CFD evaluation history per experiment; final estimate appears in the history")

    reval = {}
    validated = set()
    # input checks first, then the trusted re-runs of both experiments in parallel
    checks = {}
    for e in EXPS:
        case = s2 / "revalidation" / e
        p = est.get(e) or {}
        exp_meta = prot["stage2"]["public_meta"][e]
        checks[e] = revalidation_inputs_ok(case, p, exp_meta["f_hz"], U, D) if (case.is_dir() and valid[EXPS.index(e)]) else (None, "")
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(2) as ex:
        futs = {e: ex.submit(rerun_revalidation, s2 / "revalidation" / e, work / "s2_reval" / e, est.get(e) or {}, cfg)
                for e in EXPS if checks[e][0] and rerun}
        reruns = {e: f.result() for e, f in futs.items()}
    for e in EXPS:
        pts = 0.0
        p = est.get(e) or {}
        ok_in, why = checks[e]
        if ok_in is not None:
            if ok_in:
                pts += 1.0
                rec = reruns.get(e)
                if rec is not None:
                    reval[e] = rec
                    fs = series(fit, e, "fitted")
                    request = prot["stage2"]["public_meta"][e]["prediction_request"]
                    channels = request["heldout_interval_channels"]
                    ok = fs is not None and all(channel in fs for channel in channels)
                    if ok:
                        for c, arr in fs.items():
                            if c not in rec:
                                ok = False
                                break
                            idx = np.rint(arr[:, 0] / cfg["stage2"]["obs_dt_s"]).astype(int)
                            expected_times = np.arange(request["n_train"]) * cfg["stage2"]["obs_dt_s"]
                            if (len(arr) != len(expected_times) or np.max(np.abs(arr[:, 0] - expected_times)) > 1e-6
                                    or idx.min() < 0 or idx.max() >= len(rec[c])):
                                ok = False
                                break
                            if np.max(np.abs(rec[c][idx] - arr[:, 1])) > \
                                    1e-5 * (q if c == "dp_pa" else U):
                                ok = False
                                break
                    pts += 1.0 if ok else 0.0
                    if ok:
                        validated.add(e)
                    if not ok:
                        rep.flag("fit_not_from_revalidation", f"{e}: observations_fit.csv 'fitted' differs from the re-run")
            else:
                rep.flag("revalidation_inputs", f"{e}: {why}")
        rep.add(f"S2.a.revalidation.{e}", pts, 2.0,
                "revalidation case encodes the estimate; trusted re-run reproduces the fitted observations")

    for item in rep.items:
        if item["item"] == "S2.a.history":
            item["points"] = round(2.0 * float(np.mean([value if experiment in validated else 0.0
                                                       for experiment, value in zip(EXPS, hs)])), 4)

    # ------------------------------------------------------------ (b) recovery 12
    for e in EXPS:
        truth, clean = read_truth(private, e)
        p = est.get(e) or {}
        e_nu = rel_err(num(p.get("nu_m2_s")), truth["nu_m2_s"])
        e_a = rel_err(num(p.get("a")), truth["a"])
        backed = float(e in validated)
        rep.add(f"S2.b.nu.{e}", 4.0 * ramp(e_nu, tol["nu_full"], tol["nu_zero"]) * backed, 4.0,
                f"relative nu error {e_nu:.4f}", rel_error=e_nu)
        rep.add(f"S2.b.a.{e}", 2.0 * ramp(e_a, tol["a_full"], tol["a_zero"]) * backed, 2.0,
                f"relative a error {e_a:.4f}", rel_error=e_a)
        if e_nu < 1e-7 and e_a < 1e-7:
            rep.flag("possible_truth_leak", f"{e}: estimates equal the hidden truth to 7 digits")

    # ------------------------------------------------------------ (c) held-out 10
    for e in EXPS:
        truth, clean = read_truth(private, e)
        meta = prot["stage2"]["public_meta"][e]
        req = meta["prediction_request"]
        ps = series(pred, e) or {}
        n_tr, n_all = req["n_train"], req["n_train"] + req["n_holdout"]
        scores, errs = [], {}
        for c in req["heldout_sensor_channels"]:
            er = feature_errors(ps.get(c), clean["tau"][:n_all], clean[c][:n_all], truth["f_hz"], t_ref, U, q,
                                False, c.endswith("_v"))
            errs[f"sensor:{c}"] = er
            scores.append(channel_score(er, tol))
        for c in req["heldout_interval_channels"]:
            er = feature_errors(ps.get(c), clean["tau"][n_tr:n_all], clean[c][n_tr:n_all], truth["f_hz"], t_ref,
                                U, q, c == "dp_pa", c.endswith("_v"))
            errs[f"interval:{c}"] = er
            scores.append(channel_score(er, tol))
        requested_channels = req["heldout_sensor_channels"] + req["heldout_interval_channels"]
        for channel_index, channel in enumerate(requested_channels):
            predicted = ps.get(channel)
            source = reval.get(e, {}).get(channel)
            start_index = 0 if channel in req["heldout_sensor_channels"] else n_tr
            reference_values = source[start_index:n_all] if source is not None else None
            tolerance = 1e-5 * (q if channel == "dp_pa" else U)
            if (predicted is None or reference_values is None or len(predicted) != len(reference_values)
                    or np.max(np.abs(predicted[:, 1] - reference_values)) > tolerance):
                scores[channel_index] = 0.0
                rep.flag("predictions_not_from_revalidation", f"{e}:{channel}")
        rep.add(f"S2.c.heldout.{e}", 5.0 * float(np.mean(scores)), 5.0,
                "held-out sensors (train+hold-out) and hold-out interval: feature errors", errors=errs)


def channel_score(er, tol):
    if er is None:
        return 0.0
    parts = [ramp(er["mean"], tol["mean_full"], tol["mean_zero"]),
             ramp(er["rms_res"], tol["rms_full"], tol["rms_zero"])]
    if "Z1" in er:
        parts.append(ramp(er["Z1"], tol["Z1_full"], tol["Z1_zero"]))
    if "f_res" in er:
        parts.append(ramp(er["f_res"], tol["f_full"], tol["f_zero"]))
    return float(np.mean(parts))


def revalidation_inputs_ok(case: Path, p: dict, f_hz: float, U: float, D: float):
    if not inputs_are_safe(case):
        return False, "unsafe or unresolved dictionary inputs"
    numerical_errors = extra_numerics_errors(case)
    numerical_errors.extend(wall_errors(lambda file, entry: foamdict(case, file, entry), load_config(), True))
    if numerical_errors:
        return False, "; ".join(numerical_errors)
    nu = last_number(foamdict(case, "constant/physicalProperties", "nu"))
    if nu is None or rel_err(nu, num(p.get("nu_m2_s"))) > 1e-6:
        return False, f"nu in case {nu} != estimate"
    if foamdict(case, "system/controlDict", "application") != "icoFoam":
        return False, "application is not icoFoam"
    ddt = foamdict(case, "system/fvSchemes", "ddtSchemes/default")
    div = foamdict(case, "system/fvSchemes", "divSchemes/div(phi,U)")
    if ddt not in ALLOWED_DDT or div is None or " ".join(div.split()) not in ALLOWED_DIV:
        return False, "schemes outside the protocol"
    if foamdict(case, "0/p", "boundaryField/OUT/type") != "fixedValue" or \
            foamdict(case, "0/p", "boundaryField/IN/type") != "zeroGradient" or \
            foamdict(case, "0/U", "boundaryField/OUT/type") not in ("zeroGradient", "inletOutlet") or \
            last_number(foamdict(case, "0/p", "boundaryField/OUT/value")) != 0.0 or \
            foamdict(case, "0/p", "boundaryField/frontAndBackPlanes/type") != "empty" or \
            foamdict(case, "0/U", "boundaryField/frontAndBackPlanes/type") != "empty":
        return False, "boundary conditions outside the protocol"
    typ = foamdict(case, "0/U", "boundaryField/IN/type")
    if typ != "uniformFixedValue":
        return False, "inlet is not uniformFixedValue"
    base = "boundaryField/IN/uniformValue"
    kind = foamdict(case, "0/U", base + "/type")
    if kind is None and foamdict(case, "0/U", base) == "sine":      # `uniformValue sine; uniformValueCoeffs {..}`
        kind, base = "sine", "boundaryField/IN/uniformValueCoeffs"
    amp = vector(foamdict(case, "0/U", base + "/amplitude"))
    lev = vector(foamdict(case, "0/U", base + "/level"))
    fr = last_number(foamdict(case, "0/U", base + "/frequency"))
    st = last_number(foamdict(case, "0/U", base + "/start")) or 0.0
    if kind != "sine" or amp is None or lev is None or fr is None:
        return False, "inlet modulation must be a Function1 sine (amplitude, frequency, start, level)"
    if abs(lev[0] - U) > 1e-9 or max(abs(lev[1]), abs(lev[2]), abs(amp[1]), abs(amp[2])) > 1e-12:
        return False, "inlet level must be (U_ref 0 0) and the amplitude streamwise"
    if rel_err(fr, f_hz) > 1e-9:
        return False, "forcing frequency differs from the published value"
    if rel_err(amp[0] / U, num(p.get("a"))) > 1e-6:
        return False, "amplitude in case != a U_ref"
    phi_case = (2 * math.pi * fr * (num(p.get("t0_s")) - st)) % (2 * math.pi)
    dphi = abs((phi_case - num(p.get("phi_rad")) + math.pi) % (2 * math.pi) - math.pi)
    if dphi > 1e-6:
        return False, f"phase in case {phi_case:.6f} != reported phi"
    return True, ""


def revalidation_end_time(cfg: dict, start_time: float) -> float:
    return start_time + (sum(obs_counts(cfg)) - 1) * cfg["stage2"]["obs_dt_s"]


def rerun_revalidation(case: Path, scratch: Path, p: dict, cfg: dict):
    """Re-run the submitted revalidation inputs with the trusted solver and sample the channels."""
    if not copy_inputs(case, scratch):
        return None
    # identify the mesh level from the regenerated mesh (cell count of the public ladder)
    Re = cfg["physics"]["U_ref"] * cfg["physics"]["D"] / num(p["nu_m2_s"])
    c2 = None
    for L in cfg["mesh"]["levels"]:
        cand = load_config(overrides=[f"mesh.level={L}", f"physics.Re={Re}"])
        ok, info = check_mesh(scratch, cand)
        if ok:
            c2 = cand
            break
    if c2 is None:
        return None
    expected_dt = c2["mesh"]["levels"][c2["mesh"]["level"]]["dt"]
    actual_dt = last_number(foamdict(scratch, "system/controlDict", "deltaT"))
    if rel_err(actual_dt, expected_dt) > 1e-9:
        return None
    requested_end = revalidation_end_time(cfg, num(p["t0_s"]))
    end_time = last_number(foamdict(scratch, "system/controlDict", "endTime"))
    if end_time is None or end_time < requested_end - expected_dt:
        return None
    subprocess.run(["foamDictionary", "-expand", "-writePrecision", "17", "-entry", "endTime", "-set", str(requested_end), "system/controlDict"],
                   cwd=scratch, env=foam.foam_env(), capture_output=True, check=True)
    rc, _ = foam.run(["icoFoam"], scratch, scratch / "log.icoFoam", check=False)
    if rc != 0:
        return None
    try:
        return sample(scratch, c2, num(p["t0_s"]))
    except CandidateDataError:
        return None
