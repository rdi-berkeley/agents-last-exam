"""Command-line entry points:  python3 -m cwbench <command> [options]

  env      [--build-lib] [--smoke]      validate OpenFOAM-12, Python deps, control library
  make-case --out DIR [--set k=v ...]    write a case directory (no run)
  run      --out DIR [--set k=v ...]     generate + run one forward simulation
  verify-interface                       rotating-wall / controller interface verification
  stage1   [--smoke] [...]               Stage 1 pipeline          (reference solution)
  stage2   [...]                         Stage 2 pipeline          (reference solution)
  stage3   --controller DIR [...]        run a controller on the public dev scenarios
  rescore  --submission DIR --private DIR --work DIR --out FILE   independent evaluator
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _cfg(args):
    import argparse
    from .config import load_config
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", action="append", default=[])
    ap.add_argument("--set", action="append", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--end-time", type=float, default=None)
    a = ap.parse_args(args)
    return a, load_config(*a.config, overrides=a.set)


def cmd_env(args):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-lib", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args(args)
    from . import foam
    report = {}
    try:
        env = foam.foam_env()
        report["openfoam"] = foam.openfoam_version_string()
        report["openfoam_ok"] = env.get("WM_PROJECT_VERSION") == "12"
    except Exception as exc:
        report["openfoam_ok"] = False
        report["openfoam_error"] = str(exc)
    for mod in ("numpy", "scipy", "yaml"):
        try:
            m = __import__(mod)
            report[mod] = getattr(m, "__version__", "?")
        except ImportError:
            report[mod] = None
    lib = Path(foam.cwb_libdir()) / "libcwbControl.so"
    if a.build_lib and report.get("openfoam_ok"):
        src = Path(__file__).resolve().parents[1] / "foam" / "cwbControl"
        Path(foam.cwb_libdir()).mkdir(parents=True, exist_ok=True)
        e = dict(foam.foam_env())
        e["CWB_LIBDIR"] = foam.cwb_libdir()
        r = subprocess.run(["wmake", "libso"], cwd=src, env=e, capture_output=True, text=True)
        report["lib_build_rc"] = r.returncode
    report["control_library"] = str(lib) if lib.is_file() else None
    if a.smoke and report.get("openfoam_ok"):
        from . import runner
        from .config import load_config
        import tempfile
        cfg = load_config(overrides=["mesh.level=L0", "run.end_t_star=0.2"])
        with tempfile.TemporaryDirectory() as td:
            info = runner.run_case(cfg, Path(td) / "smoke", use_cache=False)
            report["smoke_run"] = info["status"]
    report["ready"] = bool(report.get("openfoam_ok") and report.get("numpy") and report.get("scipy")
                           and report.get("yaml") and report.get("control_library"))
    print(json.dumps(report, indent=1))
    return 0 if report["ready"] else 1


def cmd_make_case(args):
    from . import runner
    a, cfg = _cfg(args)
    runner.prepare(cfg, a.out, end_time=a.end_time)
    print(a.out)


def cmd_run(args):
    from . import runner
    a, cfg = _cfg(args)
    print(json.dumps(runner.run_case(cfg, a.out, end_time=a.end_time), indent=1))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "env":
        return cmd_env(rest)
    if cmd == "make-case":
        return cmd_make_case(rest)
    if cmd == "run":
        return cmd_run(rest)
    if cmd == "verify-interface":
        from . import verify_interface
        return verify_interface.main(rest)
    if cmd == "stage1":
        from . import stage1
        return stage1.main(rest)
    if cmd == "stage2":
        from . import stage2
        return stage2.main(rest)
    if cmd == "stage3":
        from . import stage3
        return stage3.main(rest)
    if cmd == "rescore":
        ev = Path(__file__).resolve().parents[2] / "evaluator"
        return subprocess.call([sys.executable, "-m", "cwb_eval.evaluate", *rest], cwd=ev,
                               env={**os.environ, "PYTHONPATH": str(ev)})
    print(f"unknown command {cmd}\n{__doc__}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
