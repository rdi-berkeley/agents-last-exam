"""Stage 3 scoring (50 points): interface & constraints (10), control quality and robustness
on hidden scenarios (25), independent re-run on a finer mesh and reproducibility (15).

The evaluator owns the scenarios, the mesh levels, the baselines (private spin-up runs whose
snapshots are hash-checked) and the objective normalisation.  The submitted controller is run
in a separate worker process (as an unprivileged sandbox user when the evaluator runs as root).
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import math
import os
import pwd
import shutil
import stat
import time
from pathlib import Path

import numpy as np

from cwbench import metrics, runner
from cwbench import stage3 as S3
from cwbench.config import load_config

from .common import Report, get, load_csv, load_json, num, ramp, rel_err, safe_file
from .reporting import reporting_score, stage3_reports
from .stage3_quality import effectiveness_credit, refinement_credit, reproduction_credit
from .stage3_numerics import declared_numerics

def sandbox_prefix(ctrl_dir: Path) -> tuple[list[str] | None, dict | None]:
    """When the evaluator runs as root and CWB_SANDBOX_USER is set, the controller worker runs as
    that user without network; it can read only the staged controller copy and the staged
    worker script (the work directory must be traversable, private data lives elsewhere)."""
    user = os.environ.get("CWB_SANDBOX_USER")
    if os.geteuid() != 0 or not user:
        return None, None
    pw = pwd.getpwnam(user)
    for p in [ctrl_dir, *ctrl_dir.rglob("*")]:
        os.chown(p, pw.pw_uid, pw.pw_gid)
        os.chmod(p, 0o500 if p.is_dir() else 0o400)
    os.chmod(ctrl_dir.parent, 0o711)
    prefix = ["setpriv", f"--reuid={pw.pw_uid}", f"--regid={pw.pw_gid}",
              "--clear-groups", "--no-new-privs", "--"]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(ctrl_dir), "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
           "CWB_WORKER_RESTRICT": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    return prefix, env


def stage_controller(sub: Path, work: Path) -> Path | None:
    src = sub / "stage3" / "controller"
    if not (src / "controller.py").is_file():
        return None
    for p in src.rglob("*"):
        if p.is_symlink():
            return None
    dst = work / "controller"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dst


def check_snapshot(sp: dict) -> bool:
    return runner.state_hash(Path(sp["case"]), sp["snapshot"]) == sp["state_sha256"]


def run_one(work: Path, name: str, scen: dict, sp: dict, ctrl: Path, level: str, numerics: dict | None = None):
    if "case" not in sp:
        started = time.time()
        try:
            generated = S3.spinup(work, name, scen, level, numerics=numerics)
        except RuntimeError:
            failed = load_json(work / f"base_{name}_{level}", "cwb_run.json") or {}
            if (numerics is not None and failed.get("status") == "failed"
                    and num(failed.get("started")) is not None and failed["started"] >= started):
                return {"host": {"status": "invalid_numerics", "error": "Declared numerical configuration failed in icoFoam",
                                 "returncode": failed.get("returncode")}, "numerics": numerics}
            raise
        sp.update(generated)
        sp["state_sha256"] = runner.state_hash(Path(sp["case"]), sp["snapshot"])
    prefix, env = sandbox_prefix(ctrl)
    from cwbench.control import host as H
    ws = ctrl.parent / "worker.py"
    if not ws.is_file():
        shutil.copy(H.WORKER, ws)
        os.chmod(ws, 0o444)
    result = S3.controlled(work, name, scen, sp, ctrl, "eval", level, worker_prefix=prefix, worker_env=env,
                          act_timeout=10.0, worker_script=ws, numerics=numerics)
    result["baseline"] = sp["baseline"]
    result["numerics"] = S3.scenario_config(scen, level, numerics=numerics)["numerics"]
    return result


def score(sub: Path, work: Path, private: Path, prot: dict, rep: Report, jobs: int = 4) -> dict:
    p3 = prot["stage3"]
    cfg = load_config()
    lam = cfg["stage3"]["lambda_L"]
    Jmax = 1 + lam
    ctrl = stage_controller(sub, work)
    if ctrl is None:
        rep.add("S3.a.runs", 0, 3.0, "no loadable controller (stage3/controller/controller.py)")
        for k, m in (("S3.a.actuator", 3.0), ("S3.a.lift", 2.0), ("S3.a.reported", 2.0), ("S3.b.worst", 15.0),
                     ("S3.b.mean", 10.0), ("S3.c.refined", 8.0), ("S3.c.reproduce", 4.0), ("S3.c.own_refinement", 3.0)):
            rep.add(k, 0, m, "no controller")
        return stage3_reports(sub, p3, cfg, {})

    spins = {}                      # name -> {case, snapshot, state_sha256, timing, baseline, scenario, level}
    for name, sp in p3["spinups"].items():
        spins[name] = {**sp, "case": str(Path(private) / sp["case"])}
    for name in ("D2", "D3"):
        spins[name] = {"scenario": cfg["stage3"]["dev_scenarios"][name], "level": "L1"}
    declarations = {name: declared_numerics(sub, name, cfg) for name in ("D1", "D2", "D3", "D1_L2")}
    for name, declaration in declarations.items():
        if name in spins and declaration["settings"] != cfg["numerics"]:
            spins[name] = {"scenario": spins[name]["scenario"], "level": spins[name]["level"]}
    subset = os.environ.get("CWB_EVAL_S3_SUBSET")
    if subset:  # test mode only (negative controls); the report is marked invalid
        rep.flag("test_mode_subset", subset)
        spins = {k: v for k, v in spins.items() if k in subset.split(",")}
    for name, sp in spins.items():
        if "case" in sp and not check_snapshot(sp):
            rep.flag("baseline_snapshot_modified", name)
            raise RuntimeError(f"private baseline snapshot {name} failed its hash check")
    runs = {}
    from cwbench.control import host as controller_host
    worker_path = ctrl.parent / "worker.py"
    shutil.copyfile(controller_host.WORKER, worker_path)
    os.chmod(worker_path, 0o444)
    with cf.ThreadPoolExecutor(jobs) as ex:
        futs = {name: ex.submit(run_one, work, name, sp["scenario"], sp, ctrl, sp["level"],
                               declarations.get(name, {}).get("settings"))
                for name, sp in spins.items() if not declarations.get(name, {}).get("errors")}
        for name, f in futs.items():
            runs[name] = f.result()
    for name, declaration in declarations.items():
        if name in spins and declaration["errors"]:
            runs[name] = {"host": {"status": "invalid_numerics", "error": "; ".join(declaration["errors"])}}

    for n, r in runs.items():
        h = r["host"]
        if h.get("status") == "complete" and h.get("case_init_sha256") != spins[n]["state_sha256"]:
            raise RuntimeError(f"{n}: controlled run did not start from the recorded state")
    ok_runs = [n for n, r in runs.items() if r["host"]["status"] == "complete"]
    for n, r in runs.items():
        if n not in ok_runs:
            rep.flag("controller_failed", f"{n}: {str(r['host'].get('error'))[:200]}")
    rep.add("S3.a.runs", 3.0 * len(ok_runs) / len(runs), 3.0, "controller completed every evaluator run",
            failures={n: r["host"].get("error") for n, r in runs.items() if n not in ok_runs})
    viol_free = [n for n in ok_runs if runs[n]["host"]["violations_bound"] == 0 and
                 runs[n]["host"]["violations_rate"] == 0 and runs[n]["host"]["nonfinite_commands"] == 0]
    for n in ok_runs:
        if n not in viol_free:
            rep.flag("actuator_bound_violation", f"{n}: bound {runs[n]['host']['violations_bound']}, "
                     f"rate {runs[n]['host']['violations_rate']}, non-finite {runs[n]['host']['nonfinite_commands']}")
    rep.add("S3.a.actuator", 3.0 * len(viol_free) / len(runs), 3.0, "no actuator bound / rate violations")
    def I(n):
        r = runs.get(n)
        if not r or r["host"]["status"] != "complete" or not r.get("feasible"):
            return -0.5 / Jmax  # infeasible or failed: worse than no control
        return 1.0 - r["J"] / Jmax

    minimum = p3["thresholds"]["I_min_credit"]
    effective = I("D1") > minimum
    efficacy = effectiveness_credit(I("D1"), minimum)
    lift_ok = [n for n in ok_runs if abs(runs[n]["metrics"]["Cl_mean"]) <= cfg["stage3"]["mean_lift_limit"]]
    rep.add("S3.a.lift", 2.0 * len(lift_ok) / len(runs) * efficacy, 2.0,
            "|mean C_L| <= limit in every run, with continuous effective-control credit",
            effective=effective, effectiveness_credit=efficacy)

    # reported metrics consistency (dev scenarios, from the submitted raw logs)
    pcm = get(load_json(sub / "stage3", "per_case_metrics.json"), "scenarios") or {}
    pcm = {name: value for name, value in pcm.items() if isinstance(value, dict)} if isinstance(pcm, dict) else {}
    reporting = stage3_reports(sub, p3, cfg, runs)
    for name, declaration in declarations.items():
        reporting[name]["numerical_declaration"] = declaration
    rep.add("S3.a.reported", 2.0 * reporting_score(reporting), 2.0,
            "all dev scenarios: complete native histories, final-window metrics, trusted baselines and feasibility",
            reporting=reporting)

    # (b) hidden scenarios on the working mesh
    hidden = [n for n in spins if n.startswith("H") and spins[n]["level"] == "L1"]
    Is = [I(n) for n in hidden] or [-0.5 / Jmax]
    t = p3["thresholds"]
    rep.add("S3.b.worst", 15.0 * ramp(-min(Is), -t["I_worst_full"], -t["I_min_credit"]), 15.0,
            f"worst-case improvement over hidden scenarios = {min(Is):.4f}",
            improvements={n: I(n) for n in hidden})
    rep.add("S3.b.mean", 10.0 * ramp(-float(np.mean(Is)), -t["I_mean_full"], -t["I_min_credit"]), 10.0,
            f"mean improvement over hidden scenarios = {np.mean(Is):.4f}")

    # (c) refinement and reproducibility
    ref_name, twin = p3["refined"]["name"], p3["refined"]["twin"]
    if ref_name not in runs or twin not in runs:
        rep.add("S3.c.refined", 0.0, 8.0, "not run (subset)")
        ref_name = None
    if ref_name is not None:
        I_ref, I_twin = I(ref_name), I(twin)
        credit = refinement_credit(I_ref, I_twin, minimum)
        success = I_ref > minimum and I_twin > 0 and I_ref / I_twin >= 0.6
        rep.add("S3.c.refined", 8.0 * credit, 8.0,
                f"finer mesh ({spins[ref_name]['level']}), other wake phase: I = {I_ref:.4f} vs {I_twin:.4f} on the working mesh",
                success=success, refined_improvement=I_ref, twin_improvement=I_twin)
    d1 = reporting["D1"].get("matched_run")
    m1 = pcm.get("D1") or {}
    if d1 and d1["host"]["status"] == "complete" and num(m1.get("J")) is not None and reporting["D1"]["authenticated"]:
        dJ = abs(num(m1.get("J")) - d1["J"])
        improvement = 1 - d1["J"] / Jmax if d1.get("feasible") else -0.5 / Jmax
        rep.add("S3.c.reproduce", 4.0 * reproduction_credit(dJ, improvement, minimum), 4.0,
                f"evaluator re-run of D1 J = {d1['J']:.4f}, submitted {num(m1.get('J')):.4f}",
                success=improvement > minimum and dJ <= 0.01, absolute_J_error=dJ,
                improvement=improvement, numerics=d1.get("numerics"), baseline=d1.get("baseline"))
    else:
        rep.add("S3.c.reproduce", 0.0, 4.0, "D1 not reproducible (missing report, unauthenticated history or failed run)", success=False)
    d1l2 = reporting["D1_L2"].get("matched_run")
    m2 = pcm.get("D1_L2") or {}
    if d1l2 and d1l2["host"]["status"] == "complete" and num(m2.get("J")) is not None and d1l2.get("feasible") and reporting["D1_L2"]["authenticated"]:
        error = abs(num(m2.get("J")) - d1l2["J"])
        improvement = 1 - d1l2["J"] / Jmax
        rep.add("S3.c.own_refinement", 3.0 * reproduction_credit(error, improvement, minimum), 3.0,
                f"submitted D1 on L2 J = {num(m2.get('J')):.4f}; evaluator {d1l2['J']:.4f}",
                success=error <= 0.03 and improvement > minimum, absolute_J_error=error,
                improvement=improvement)
    else:
        rep.add("S3.c.own_refinement", 0.0, 3.0, "no feasible authenticated submitted L2 verification of D1", success=False)
    rep.items[-1]["runs"] = {n: {"J": r.get("J"), "feasible": r.get("feasible"),
                                 "metrics": r.get("metrics"), "host": r["host"]} for n, r in runs.items()}
    return reporting
