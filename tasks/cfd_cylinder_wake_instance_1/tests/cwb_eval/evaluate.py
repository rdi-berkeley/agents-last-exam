"""Independent evaluator / rescoring tool for the Cylinder Wake benchmark.

    python3 -m cwb_eval.evaluate --submission SUB --private PRIV --work WORK --out report.json

* uses its own trusted copy of `cwbench` (evaluator/trusted_src) and builds its own copy of the
  control library from source into WORK/lib;
* checks the OpenFOAM installation against the recorded SHA-256 manifest;
* never trusts submitted metrics or reports: numbers are recomputed from raw output and the
  critical cases are re-run with the trusted solver;
* v2 time rule: the run clock (``--clock``, started with ``python3 -m cwb_eval.clock start``) ends
  when this command is invoked; every full minute costs ``time_rule.points_per_min`` points
  beyond ``time_rule.free_min`` (protocol.json). A missing or invalid clock fails verification.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRUSTED = HERE.parent / "trusted_src"


def build_library(work: Path) -> str:
    libdir = work / "lib"
    libdir.mkdir(parents=True, exist_ok=True)
    src = work / "libsrc"
    if src.exists():
        shutil.rmtree(src)
    shutil.copytree(TRUSTED / "foam" / "cwbControl", src)
    from cwbench import foam
    env = dict(foam.foam_env())
    env["CWB_LIBDIR"] = str(libdir)
    r = subprocess.run(["wmake", "libso"], cwd=src, env=env, capture_output=True, text=True)
    if r.returncode != 0 or not (libdir / "libcwbControl.so").is_file():
        raise RuntimeError("could not build the trusted control library:\n" + r.stdout[-2000:] + r.stderr[-2000:])
    return str(libdir)


def check_openfoam(private: Path) -> list[str]:
    from cwbench import foam
    man = private / "openfoam_manifest.sha256"
    if not man.is_file():
        return ["no OpenFOAM manifest"]
    root = Path(foam.foam_env()["WM_PROJECT_DIR"])
    from .common import sha256_file
    bad = []
    for line in man.read_text().splitlines():
        h, rel = line.split(None, 1)
        p = root / rel
        if not p.is_file() or sha256_file(p) != h:
            bad.append(rel)
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--submission", required=True)
    ap.add_argument("--private", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--stages", default="1,2,3")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-rerun", action="store_true", help="skip solver re-runs (debug only; not a valid score)")
    ap.add_argument("--clock", default=None, help="run-clock stamp written by `cwb_eval.clock start` at hand-out")
    ap.add_argument("--t-end", type=float, default=None,
                    help="end of the run (epoch s) recorded by the harness; default: the time this command starts")
    a = ap.parse_args(argv)
    t_invoked = time.time()                      # the run ends here: grading time is not counted
    sys.path.insert(0, str(TRUSTED))
    work = Path(a.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    os.environ["CWB_LIBDIR"] = build_library(work)
    from . import s1, s2, s3
    from .common import Report

    private = Path(a.private).resolve()
    sub = Path(a.submission).resolve()
    prot = json.loads((private / "protocol.json").read_text())
    rep = Report()
    t0 = time.time()
    bad = check_openfoam(private)
    if bad:
        raise RuntimeError(f"OpenFOAM integrity check failed: {bad}")
    stages = a.stages.split(",")
    timings = {}
    for st, fn in (("1", lambda: s1.score(sub, work, prot, rep, rerun=not a.no_rerun)),
                   ("2", lambda: s2.score(sub, work, private, prot, rep, rerun=not a.no_rerun)),
                   ("3", lambda: s3.score(sub, work, private, prot, rep, jobs=a.jobs))):
        if st in stages:
            ts = time.time()
            fn()
            timings[f"stage{st}_s"] = round(time.time() - ts, 1)
    from . import clock
    rule = prot.get("time_rule", {"free_min": 0, "points_per_min": 1.0})
    t_end = a.t_end if a.t_end is not None else t_invoked
    t0_clock, clock_err = clock.verify(private, Path(a.clock) if a.clock else None)
    plan = rep.total()
    if clock_err:
        raise RuntimeError(clock_err)
    mins = clock.full_minutes(t0_clock, t_end)
    pen = clock.penalty(mins, rule)
    final = max(0.0, plan - pen)
    timing = {"valid": True, "t0": t0_clock, "t_end": t_end, "elapsed_s": round(t_end - t0_clock, 1),
              "full_minutes": mins, "free_min": rule["free_min"], "points_per_min": rule["points_per_min"],
              "penalty_points": pen, "t_end_source": "argument" if a.t_end is not None else "evaluate invocation"}
    out = {"benchmark": "cylinder-wake", "evaluator_version": prot.get("evaluator_version"),
           "total": round(final, 3), "final_grade": round(final / rep.maximum(), 4), "plan_total": round(plan, 3),
           "time": timing, "max": rep.maximum(),
           "stage1": round(rep.total("S1."), 3), "stage2": round(rep.total("S2."), 3),
           "stage3": round(rep.total("S3."), 3), "items": rep.items, "flags": rep.flags,
           "timings": timings, "wall_s": round(time.time() - t0, 1), "valid": not a.no_rerun and not bad and not os.environ.get("CWB_EVAL_S3_SUBSET")}
    Path(a.out).write_text(json.dumps(out, indent=2, default=float))
    print(json.dumps({k: out[k] for k in ("total", "final_grade", "plan_total", "time", "stage1", "stage2", "stage3",
                                          "wall_s", "valid")}, indent=1))
    for i in rep.items:
        print(f"  {i['item']:<28} {i['points']:6.2f} / {i['max']:<5} {i['detail'][:90]}")
    for f in rep.flags:
        print(f"  FLAG {f['code']}: {f['detail'][:120]}")


if __name__ == "__main__":
    main()
