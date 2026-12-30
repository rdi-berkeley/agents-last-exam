"""Stage 2 synthetic virtual experiments (author tool; not part of the starter).

Generates the observation records from CFD runs on a (mesh, dt) pair that is not in the public
ladder (L3 mesh, dt = 0.00035 s), adds seeded Gaussian noise and writes the public data and the
private held-out truth.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import json
import math
from pathlib import Path

import numpy as np
import yaml

from . import runner
from .records import obs_counts, sample
from .config import derived, load_config, config_hash
from .foam import openfoam_version_string

TRUTH_LEVEL, TRUTH_DT, SPINUP_T0_S = "L3", 0.00035, 2.352


def truth_config(exp: dict) -> dict:
    cfg = load_config(overrides=[f"mesh.level={TRUTH_LEVEL}", f"numerics.dt={TRUTH_DT}",
                                 f"physics.Re={exp['Re']}"])
    s2 = cfg["stage2"]
    U, D = cfg["physics"]["U_ref"], cfg["physics"]["D"]
    n_obs = obs_counts(cfg)
    end = SPINUP_T0_S + (n_obs[0] + n_obs[1]) * s2["obs_dt_s"]
    cfg["run"]["end_t_star"] = end * U / D
    cfg["outputs"]["write_fields_t_star"] = 1000.0
    cfg["run"]["inlet_modulation"] = {"a": exp["a"], "f_hz": exp["St_f"] * U / D,
                                      "phi_rad": exp["phi_rad"], "t0": SPINUP_T0_S}
    return cfg


def write_csv(path: Path, cols: dict, keys: list[str], rows: slice):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(keys)
        n = len(cols["tau"])
        for i in range(n)[rows]:
            w.writerow([f"{cols[k][i]:.10g}" for k in keys])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hidden", default="private/stage2_hidden.yaml")
    ap.add_argument("--work", default="work/stage2_truth")
    ap.add_argument("--public", default="public_data/stage2")
    ap.add_argument("--private", default="private/stage2")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--only", default=None)
    a = ap.parse_args(argv)
    hidden = yaml.safe_load(Path(a.hidden).read_text())["experiments"]
    if a.only:
        hidden = {k: v for k, v in hidden.items() if k in a.only.split(",")}
    cfgs = {k: truth_config(v) for k, v in hidden.items()}

    def run(k):
        runner.run_case(cfgs[k], Path(a.work) / k)
        return k

    with cf.ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(run, cfgs))

    for k, exp in hidden.items():
        cfg = cfgs[k]
        s2 = cfg["stage2"]
        clean = sample(Path(a.work) / k, cfg, SPINUP_T0_S)
        rng = np.random.default_rng(exp["noise_seed"])
        noisy = {"tau": clean["tau"]}
        for key, v in clean.items():
            if key == "tau":
                continue
            sig = s2["noise"]["dp_pa"] if key == "dp_pa" else s2["noise"]["u_m_s"]
            noisy[key] = v + sig * rng.standard_normal(v.shape)
        n_tr, n_ho = obs_counts(cfg)
        train_keys = ["tau"] + [f"{s}_{c}" for s in s2["sensors"] for c in ("u", "v")] + ["dp_pa"]
        held_keys = ["tau"] + [f"{s}_{c}" for s in s2["heldout_sensors"] for c in ("u", "v")]
        pub = Path(a.public) / k
        priv = Path(a.private) / k
        write_csv(pub / "observations.csv", noisy, train_keys, slice(0, n_tr))
        # prediction request: held-out sensors over train+holdout, training channels over holdout
        req = {"heldout_sensor_channels": held_keys[1:], "heldout_sensor_tau_s": [0.0, float(clean['tau'][n_tr + n_ho - 1])],
               "heldout_interval_channels": train_keys[1:],
               "heldout_interval_tau_s": [float(clean['tau'][n_tr]), float(clean['tau'][n_tr + n_ho - 1])],
               "obs_dt_s": s2["obs_dt_s"], "n_train": n_tr, "n_holdout": n_ho}
        U, D = cfg["physics"]["U_ref"], cfg["physics"]["D"]
        meta = {"experiment": k, "synthetic": True,
                "note": "Synthetic virtual experiment generated with OpenFOAM; not a laboratory measurement.",
                "U_ref_m_s": U, "D_m": D, "rho_kg_m3": cfg["physics"]["rho"], "span_m": cfg["geometry"]["span"],
                "geometry": "benchmark geometry (configs/benchmark.yaml), cylinder centre (0,0), far field R = 15 m",
                "forcing": {"model": "U_in(tau) = U_ref [1 + a sin(2 pi f tau + phi)]", "f_hz": float(f"{exp['St_f'] * U / D:.10g}"),
                            "a": "unknown" if not exp["public"] else exp["a"],
                            "phi_rad": "unknown (nuisance)" if not exp["public"] else exp["phi_rad"],
                            "time_origin": "tau = 0 at the first training sample; forcing active for the whole record and the undisclosed history before it"},
                "unknowns": {"nu_m2_s": "unknown" if not exp["public"] else U * D / exp["Re"],
                             "range_Re": s2["ranges"]["Re"], "range_a": s2["ranges"]["a"]},
                "initial_state": "fully developed shedding at tau = 0; wake phase unknown; pre-history undisclosed",
                "sensors": s2["sensors"], "pressure_channel": s2["pressure_channel"],
                "noise": {"u_v_std_m_s": s2["noise"]["u_m_s"], "dp_std_pa": s2["noise"]["dp_pa"],
                          "model": "independent Gaussian, zero mean"},
                "units": {"tau": "s", "u, v": "m/s", "dp_pa": "Pa"},
                "prediction_request": req}
        (pub / "experiment.yaml").write_text(yaml.safe_dump(meta, sort_keys=False))
        truth = {"experiment": k, "Re": exp["Re"], "nu_m2_s": U * D / exp["Re"], "a": exp["a"],
                 "phi_rad": exp["phi_rad"], "f_hz": exp["St_f"] * U / D, "noise_seed": exp["noise_seed"],
                 "generator": {"mesh_level": TRUTH_LEVEL, "dt_s": TRUTH_DT, "spinup_t0_s": SPINUP_T0_S,
                               "kick": [cfg["run"]["kick_alpha"], cfg["run"]["kick_t_star"]],
                               "config_hash": config_hash(cfg), "openfoam": openfoam_version_string()}}
        dest = pub / "truth" if exp["public"] else priv
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "truth.json").write_text(json.dumps(truth, indent=2))
        all_keys = train_keys + held_keys[1:]
        write_csv(dest / "record_noisy.csv", noisy, all_keys, slice(0, n_tr + n_ho))
        write_csv(dest / "record_clean.csv", clean, all_keys, slice(0, n_tr + n_ho))
        print(k, "written", flush=True)


if __name__ == "__main__":
    main()
