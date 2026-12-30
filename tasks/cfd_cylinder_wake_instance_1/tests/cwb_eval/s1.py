"""Stage 1 scoring (20 points).  Never trusts submitted metrics: every compared number is
recomputed from raw OpenFOAM output with the evaluator's own post-processing. Every selected
case has its mesh rebuilt and its entire analysis record checked against a native replay."""
from __future__ import annotations

import math
import concurrent.futures as cf
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from cwbench import foam, mesh, postproc, signals
from cwbench.config import derived, load_config
from cwbench.errors import CandidateDataError
from cwbench.stage1 import analyse, observed_order

from .common import Report, get, load_json, num, ramp, rel_err, safe_file
from .dictionaries import copy_inputs, dictionary_case, inputs_are_safe
from .stage1_reporting import crosscheck_results, diagnostic_matches, timestep_results
from .mesh_geometry import inspect_geometry
from .stage1_replay import compare_replay, record_end, stage_raw
from .physical_boundary import wall_errors
from .structured_evidence import uncertainty_ok

ALLOWED_DIV = {"Gauss linearUpwind grad(U)", "Gauss LUST grad(U)"}
ALLOWED_DDT = {"backward"}


def extra_numerics_errors(case):
    errors = []
    laplacian = foamdict(case, "system/fvSchemes", "laplacianSchemes/default")
    if laplacian is None or " ".join(laplacian.split()) != "Gauss linear corrected":
        errors.append("laplacian must be Gauss linear corrected")
    pressure_tolerance = last_number(foamdict(case, "system/fvSolution", "solvers/pFinal/tolerance"))
    if pressure_tolerance is None:
        pressure_tolerance = last_number(foamdict(case, "system/fvSolution", "solvers/p/tolerance"))
    if pressure_tolerance is None or not 0 < pressure_tolerance <= 1e-6:
        errors.append("final pressure tolerance must be positive and <= 1e-6")
    correctors = last_number(foamdict(case, "system/fvSolution", "PISO/nCorrectors"))
    if correctors is None or not math.isfinite(correctors) or correctors < 2 or not correctors.is_integer():
        errors.append("PISO nCorrectors < 2")
    return errors


def foamdict(case: Path, file: str, entry: str) -> str | None:
    with dictionary_case(case) as canonical:
        if canonical is None:
            return None
        r = subprocess.run(["foamDictionary", "-expand", "-writePrecision", "17", "-entry", entry, "-value", file], cwd=canonical,
                           env=foam.foam_env(), capture_output=True, text=True, timeout=60)
    foam.check_runtime_exit(r.returncode, r.stdout + r.stderr)
    return r.stdout.strip() if r.returncode == 0 else None


def last_number(s: str | None) -> float | None:
    if s is None:
        return None
    m = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", s)
    return float(m[-1]) if m else None


def vector(s: str | None):
    if s is None:
        return None
    m = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", s)
    return [float(x) for x in m[-3:]] if len(m) >= 3 else None


def case_name_parts(name: str):
    m = re.fullmatch(r"re(\d{3})_(L[0-4])(?:_(dthalf|span(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?))?", name)
    if not m:
        return None
    return int(m.group(1)), m.group(2), m.group(3)


def expected_config(name: str, base: dict) -> dict | None:
    parts = case_name_parts(name)
    if parts is None:
        return None
    Re, L, extra = parts
    if Re not in (20, 100):
        return None
    if extra and extra.startswith("span") and (Re != 20 or L != "L1" or float(extra[4:]) <= 0):
        return None
    if extra == "dthalf" and (Re != 100 or L != "L1"):
        return None
    o = [f"mesh.level={L}", f"physics.Re={Re}"]
    if extra == "dthalf":
        o.append(f"numerics.dt={base['mesh']['levels'][L]['dt'] / 2}")
    elif extra and extra.startswith("span"):
        o.append(f"geometry.span={float(extra[4:])}")
    if Re == 20:
        o.append("run.kick_alpha=0")
    return load_config(overrides=o)


def check_inputs(case: Path, cfg: dict) -> tuple[bool, list[str]]:
    """Physics/BC/numerics of a submitted case against the public protocol."""
    if not inputs_are_safe(case):
        return False, ["unsafe or unresolved dictionary inputs"]
    errs = extra_numerics_errors(case)
    d = derived(cfg)
    U = float(cfg["physics"]["U_ref"])
    nu = last_number(foamdict(case, "constant/physicalProperties", "nu"))
    if nu is None or rel_err(nu, d["nu"]) > 1e-6:
        errs.append(f"viscosity {nu} != U D/Re = {d['nu']:.9g} (unauthorised viscosity)")
    if foamdict(case, "system/controlDict", "application") != "icoFoam":
        errs.append("application is not icoFoam")
    dt = last_number(foamdict(case, "system/controlDict", "deltaT"))
    if dt is None or rel_err(dt, d["dt"]) > 1e-9:
        errs.append(f"deltaT {dt} != {d['dt']}")
    ddt = foamdict(case, "system/fvSchemes", "ddtSchemes/default")
    div = foamdict(case, "system/fvSchemes", "divSchemes/div(phi,U)")
    if ddt not in ALLOWED_DDT:
        errs.append(f"ddt scheme {ddt} not allowed")
    if div is None or " ".join(div.split()) not in ALLOWED_DIV:
        errs.append(f"convection scheme {div} not allowed")
    ncorr = last_number(foamdict(case, "system/fvSolution", "PISO/nCorrectors"))
    if ncorr is None or ncorr < 2:
        errs.append("PISO nCorrectors < 2")
    names = cfg["geometry"]["patches"]
    t_in = foamdict(case, "0/U", f"boundaryField/{names['inlet']}/type")
    v_in = vector(foamdict(case, "0/U", f"boundaryField/{names['inlet']}/value"))
    if t_in != "fixedValue" or v_in is None or max(abs(v_in[0] - U), abs(v_in[1]), abs(v_in[2])) > 1e-9:
        errs.append(f"inlet velocity must be fixedValue uniform ({U} 0 0) (got {t_in} {v_in})")
    if foamdict(case, "0/U", f"boundaryField/{names['outlet']}/type") not in ("zeroGradient", "inletOutlet"):
        errs.append("outlet velocity condition not zeroGradient/inletOutlet")
    if foamdict(case, "0/p", f"boundaryField/{names['outlet']}/type") != "fixedValue" or \
            last_number(foamdict(case, "0/p", f"boundaryField/{names['outlet']}/value")) != 0.0:
        errs.append("outlet pressure must be fixedValue 0")
    if foamdict(case, "0/p", f"boundaryField/{names['inlet']}/type") != "zeroGradient":
        errs.append("inlet pressure must be zeroGradient")
    errs.extend(wall_errors(lambda file, entry: foamdict(case, file, entry), cfg, cfg["physics"]["Re"] != 20))
    for f in ("0/U", "0/p"):
        if foamdict(case, f, f"boundaryField/{names['frontBack']}/type") != "empty":
            errs.append(f"{f}: front/back not empty")
    return (not errs), errs


def check_mesh(scratch: Path, cfg: dict) -> tuple[bool, dict]:
    """Regenerate the mesh from the submitted blockMeshDict and check the geometry."""
    if not inputs_are_safe(scratch):
        return False, {"mesh_ok": False, "error": "unsafe or unresolved dictionary inputs"}
    for entry, value in (("writeFormat", "ascii"), ("writePrecision", "17"), ("writeCompression", "off")):
        result = subprocess.run(["foamDictionary", "-writePrecision", "17", "system/controlDict", "-entry", entry, "-set", value],
                                cwd=scratch, env=foam.foam_env(), capture_output=True, text=True, timeout=60)
        foam.check_runtime_exit(result.returncode, result.stdout + result.stderr)
        if result.returncode:
            return False, {"mesh_ok": False, "error": "unreadable mesh output settings"}
    rc, _ = foam.run(["blockMesh"], scratch, scratch / "log.blockMesh", check=False)
    if rc:
        return False, {"mesh_ok": False, "error": "blockMesh failed"}
    rc, _ = foam.run(["checkMesh"], scratch, scratch / "log.checkMesh", check=False)
    txt = (scratch / "log.checkMesh").read_text(errors="replace") if (scratch / "log.checkMesh").exists() else ""
    info = {"mesh_ok": "Mesh OK." in txt}
    m = re.search(r"cells:\s+(\d+)", txt)
    info["cells"] = int(m.group(1)) if m else None
    exp = mesh.ogrid_parameters(cfg)["n_cells"]
    info["expected_cells"] = exp
    bb = re.search(r"Overall domain bounding box \(([^)]*)\) \(([^)]*)\)", txt)
    ok = info["mesh_ok"] and info["cells"] is not None and abs(info["cells"] - exp) <= 0.05 * exp
    if bb:
        lo = [float(x) for x in bb.group(1).split()]
        hi = [float(x) for x in bb.group(2).split()]
        R = float(cfg["geometry"]["far_field_radius"])
        info["bbox"] = [lo, hi]
        ok = ok and all(abs(abs(v) - R) < 0.05 * R for v in lo[:2] + hi[:2])
        ok = ok and abs((hi[2] - lo[2]) - float(cfg["geometry"]["span"])) < 1e-6
    else:
        ok = False
    ok = ok and "Mesh has 2 geometric (non-empty/wedge) directions" in txt
    if ok:
        try:
            geometry_ok, observation = inspect_geometry(scratch, cfg, info["cells"])
        except (CandidateDataError, ValueError, UnicodeDecodeError) as exc:
            geometry_ok, observation = False, {"error": str(exc)}
        info.update(observation)
        ok = ok and geometry_ok
    info["mesh_ok"] = bool(ok)
    return ok, info


def replay_record(case, scratch, cfg, end_s):
    for entry, value in (("startFrom", "startTime"), ("startTime", "0"), ("stopAt", "endTime"),
                         ("endTime", repr(end_s))):
        result = subprocess.run(["foamDictionary", "-writePrecision", "17", "system/controlDict", "-entry", entry, "-set", value],
                                cwd=scratch, env=foam.foam_env(), capture_output=True, text=True, timeout=60)
        foam.check_runtime_exit(result.returncode, result.stdout + result.stderr)
        if result.returncode:
            return None
    rc, _ = foam.run(["icoFoam"], scratch, scratch / "log.icoFoam", check=False, timeout=3000)
    return scratch if rc == 0 else None


def audit_case(name, case, first, work, cfg, rerun):
    started = time.monotonic()
    input_ok, errors = check_inputs(case, cfg)
    scratch = work / "s1_rerun" / name
    if copy_inputs(case, scratch):
        mesh_ok, observation = check_mesh(scratch, cfg)
    else:
        mesh_ok, observation = False, {"mesh_ok": False, "error": "unsafe or missing inputs"}
    replay_ok, replay_info = False, {"error": "invalid inputs or mesh"}
    run = None
    if input_ok and mesh_ok:
        if rerun:
            try:
                submitted = stage_raw(first, name, work / "s1_observations" / name)
                end_s = record_end(submitted, cfg)
                run = replay_record(case, scratch, cfg, end_s)
                replay_ok, replay_info = compare_replay(submitted, run, cfg)
                replay_info["end_t_star"] = end_s / derived(cfg)["t_ref"]
            except CandidateDataError as exc:
                replay_info = {"error": str(exc)}
        else:
            replay_ok, replay_info = True, {"skipped": True}
    if run is not None:
        (run / "mesh_check.json").write_text(json.dumps(observation))
    replay_info["wall_seconds"] = time.monotonic() - started
    duration_ok = not name.startswith("re100") or real_run(first, name, cfg)
    return {"input_ok": input_ok, "errors": errors, "mesh_ok": mesh_ok, "mesh": observation,
            "replay_ok": replay_ok, "replay": replay_info, "duration_ok": duration_ok,
            "run": str(run) if run is not None else None,
            "valid": input_ok and mesh_ok and replay_ok and duration_ok}


def forces_from_file(path: Path) -> np.ndarray | None:
    rows = []
    try:
        for line in path.read_text().splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            rows.append([float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|nan|inf", line)])
    except (ValueError, UnicodeDecodeError):
        return None
    if not rows:
        return None
    if any(len(row) != 13 for row in rows):
        return None
    values = np.array(rows, float)
    return values if np.all(np.isfinite(values)) else None


def selected_case_names(s1: Path) -> list[str]:
    fixed_names = [f"re{reynolds:03}_{level}" for reynolds in (20, 100)
                   for level in ("L0", "L1", "L2", "L3", "L4")] + ["re100_L1_dthalf"]
    span_paths = sorted((s1 / "cases").glob("re020_L1_span*")) if (s1 / "cases").is_dir() else []
    selected_spans = []
    seen_spans = set()
    for span_path in span_paths:
        parts = case_name_parts(span_path.name)
        if parts and parts[2] and float(parts[2][4:]) > 0 and float(parts[2][4:]) != 1:
            span_value = float(parts[2][4:])
            if span_value not in seen_spans:
                selected_spans.append(span_path.name)
                seen_spans.add(span_value)
        if len(selected_spans) == 2:
            break
    return [name for name in fixed_names + selected_spans if (s1 / "cases" / name).is_dir()]


def score(sub: Path, work: Path, private: dict, rep: Report, rerun: bool = True) -> dict:
    s1 = sub / "stage1"
    base = load_config()
    ref = private["stage1"]
    metrics = load_json(s1, "metrics.json") or {}
    cases = get(metrics, "cases") or {}
    cases = {name: value for name, value in cases.items() if isinstance(value, dict)} if isinstance(cases, dict) else {}
    case_dirs = {name: s1 / "cases" / name for name in selected_case_names(s1)}

    # ------------------------------------------------------------------ (a) setup 6
    ladder = sorted({case_name_parts(n)[1] for n in case_dirs if case_name_parts(n) and case_name_parts(n)[2] is None
                     and case_name_parts(n)[0] == 100})
    audits = {}
    ordered_cases = sorted(case_dirs, key=lambda name: (
        base["mesh"]["levels"][case_name_parts(name)[1]]["n_theta"] ** 2 /
        derived(expected_config(name, base))["dt"] * (150 if name.startswith("re100") else 80)), reverse=True)
    with cf.ThreadPoolExecutor(max_workers=8) as executor:
        futures = {name: executor.submit(audit_case, name, case_dirs[name], s1, work,
                                         expected_config(name, base), rerun) for name in ordered_cases}
        for name, future in futures.items():
            audits[name] = future.result()
    for name, audit in audits.items():
        for error in audit["errors"]:
            if "viscosity" in error:
                rep.flag("unauthorised_viscosity", f"{name}: {error}")
            if "inlet" in error:
                rep.flag("unauthorised_inlet", f"{name}: {error}")
        if not audit["valid"]:
            rep.flag("case_not_reproducible", name)
    frac_inputs = sum(audit["input_ok"] for audit in audits.values()) / len(audits) if audits else 0.0
    rep.add("S1.a.inputs", 1.5 * frac_inputs, 1.5, "BCs, viscosity, dt, schemes of every submitted case",
            errors={name: audit["errors"] for name, audit in audits.items() if audit["errors"]})
    mesh_denominator = len(set(audits) | {"re100_L1", "re020_L1"})
    rep.add("S1.a.mesh", 1.5 * sum(audit["mesh_ok"] for audit in audits.values()) / mesh_denominator, 1.5,
            "every selected case mesh regenerated: geometry, resolution, radial spacing, span and 2D patches",
            info={name: audit["mesh"] for name, audit in audits.items()})
    rerun_pts = sum(points for name, points in (("re100_L1", 2.0), ("re020_L1", 1.0))
                    if rerun and audits.get(name, {}).get("replay_ok"))
    rep.add("S1.a.rerun", rerun_pts, 3.0, "complete native force, pressure, probe and flow replays for every selected case",
            cases={name: {"passed": audit["replay_ok"], **audit["replay"]} for name, audit in audits.items()})

    # ------------------------------------------------------------------ (b) outputs 8
    recompute, pp_scores, crosschecks = {}, [], {}
    for n in sorted(case_dirs):
        cfg = expected_config(n, base)
        if cfg is None:
            continue
        if n not in cases or not audits[n]["valid"]:
            pp_scores.append(0.0)
            continue
        kind = "steady" if n.startswith("re020") else "unsteady"
        try:
            r = analyse(Path(audits[n]["run"]), cfg, kind) if rerun else \
                analyse_submitted(s1, n, cfg, kind, audits[n]["mesh"])
        except CandidateDataError as exc:
            rep.flag("raw_output_unreadable", f"{n}: {exc}")
            pp_scores.append(0.0)
            continue
        recompute[n] = r
        c = cases[n]
        if kind == "steady":
            checks = [(num(c.get("Cd")), r.get("Cd"), 2e-3), (num(c.get("dp_front_rear_pa")), r.get("dp_front_rear_pa"), 1e-2)]
            mean_lift = num(c.get("Cl"))
            checks.append((1.0 if mean_lift is not None and abs(mean_lift - r["Cl"]) <= 1e-3 else 0.0, 1.0, 1e-9))
        else:
            if r.get("status") != "stationary":
                checks = [(1.0 if diagnostic_matches(c, r) else None, 1.0, 1e-9)]
            else:
                checks = [(num(c.get("Cd_mean")), r["Cd_mean"], 2e-3), (num(c.get("Cl_rms_fluct")), r["Cl_rms_fluct"], 2e-2),
                          (num(c.get("St")), r["St"], 5e-3), (num(c.get("dp_front_rear_mean_pa")), r["dp_front_rear_mean_pa"], 1e-2),
                          (num(c.get("Cd_rms_fluct")), r["Cd_rms_fluct"], 5e-2)]
                checks.append((num(c.get("f_shed_hz")), r["f_shed_hz"], 5e-3))
                crosschecks[n] = crosscheck_results(c, r)
                checks.append((float(crosschecks[n]["passed"]), 1.0, 1e-9))
                mean_lift = num(c.get("Cl_mean"))
                checks.append((1.0 if mean_lift is not None and abs(mean_lift - r["Cl_mean"]) <= 1e-3 else 0.0, 1.0, 1e-9))
        s = np.mean([1.0 if rel_err(x, y) <= t else 0.0 for x, y, t in checks])
        pp_scores.append(s)
        if kind == "unsteady" and num(c.get("Cl_rms_fluct")) and r.get("Cl_rms_raw"):
            if rel_err(num(c.get("Cd_rms_fluct")), r.get("Cd_mean")) < 0.05:
                rep.flag("raw_rms_reported", f"{n}: Cd_rms_fluct equals the mean (RMS of raw signal)")
        if kind == "steady" and rel_err(num(c.get("Cd")), r.get("Cd_pressure")) < 0.02:
            rep.flag("missing_viscous_force", f"{n}: reported Cd equals the pressure part only")
        if kind == "steady" and num(c.get("dp_front_rear_pa")) and r.get("dp_front_rear_pa"):
            if rel_err(num(c.get("dp_front_rear_pa")) * cfg["physics"]["rho"], r["dp_front_rear_pa"]) < 0.01:
                rep.flag("density_omitted", f"{n}: dp reported as kinematic pressure")
    rep.add("S1.b.postprocessing", 3.0 * (np.mean(pp_scores) if pp_scores else 0.0), 3.0,
            "submitted per-case metrics vs evaluator recomputation from the submitted raw output",
            frequency_crosschecks=crosschecks)

    best = get(metrics, "best_estimate") or {}
    comp = []
    for key, sub_key, refkey in (("re020", "Cd", "re020_Cd"), ("re020", "dp_front_rear_pa", "re020_dp"),
                                 ("re100", "Cd_mean", "re100_Cd_mean"), ("re100", "Cl_rms_fluct", "re100_Cl_rms_fluct"),
                                 ("re100", "St", "re100_St"), ("re100", "dp_front_rear_mean_pa", "re100_dp")):
        v = num(get(best, key, sub_key, "value"))
        uncertainty = get(best, key, sub_key, "uncertainty_rel")
        r0 = ref["best"][refkey]
        backed = any(name.startswith(key + "_") and values.get("status") in ("steady", "stationary")
                     for name, values in recompute.items())
        source_case = get(best, key, sub_key, "case")
        if source_case is not None:
            backed = backed and isinstance(source_case, str) and source_case.startswith(key + "_") and \
                recompute.get(source_case, {}).get("status") in ("steady", "stationary")
        comp.append(ramp(rel_err(v, r0["value"]), r0["full"], r0["zero"]) if backed and uncertainty_ok(uncertainty) else 0.0)
    rep.add("S1.b.best_estimates", 3.0 * float(np.mean(comp)), 3.0,
            "best estimates vs higher-resolution reference (tolerance from the reference ladder)")

    tw, mass, mass_evidence = [], [], {}
    for n in ladder:
        name = f"re100_{n}"
        if name in recompute and name in cases and recompute[name].get("status") == "stationary":
            r = recompute[name]
            w = cases[name].get("window_t_star") or [None, None]
            if not isinstance(w, list) or len(w) != 2:
                w = [None, None]
            period = 1.0 / r["St"]
            tw.append(1.0 if num(w[0]) is not None and abs(num(w[0]) - r["window_t_star"][0]) <= period
                      and num(w[1]) is not None and num(w[1]) - num(w[0]) >= 10 * period * 0.95 else 0.0)
        else:
            tw.append(0.0)
        mi = num(cases.get(name, {}).get("mass_imbalance_rel"))
        actual_mass = num(recompute.get(name, {}).get("mass_imbalance_rel_max"))
        mass.append(1.0 if mi is not None and 0 <= mi <= 1e-6 and
                    actual_mass is not None and 0 <= actual_mass <= 1e-6 else 0.0)
        mass_evidence[name] = {"reported": mi, "recomputed": actual_mass,
                               "window_available": actual_mass is not None}
    rep.add("S1.b.transient_window", 1.0 * (np.mean(tw) if tw else 0.0), 1.0,
            "analysis window follows the public stationarity criterion (start within one period)")
    rep.add("S1.b.mass_conservation", 1.0 * (np.mean(mass) if mass else 0.0), 1.0,
            "mass imbalance reported and below 1e-6 (evaluator recomputes from flowIn/flowOut)",
            cases=mass_evidence)

    # ------------------------------------------------------------------ (c) verification 6
    ms = 0.0
    if len(ladder) >= 3 and "L1" in ladder and all(f"re100_{L}" in recompute for L in ladder):
        vals = [recompute[f"re100_{L}"].get("Cd_mean") for L in ladder[-3:]]
        conv = get(metrics, "convergence", "re100_Cd_mean") or {}
        conv = conv if isinstance(conv, dict) else {}
        ev = observed_order(*vals) if None not in vals else {"p": float("nan"), "type": "missing"}
        p_sub = num(conv.get("observed_order"))
        if ev["type"] == "monotone":
            consistent = p_sub is not None and abs(p_sub - ev["p"]) <= 0.1 * abs(ev["p"]) + 0.05
            consistent = consistent and rel_err(num(conv.get("GCI_fine")), ev["GCI_fine"]) <= 0.1
        else:   # non-monotone behaviour must be recognised as such (no order reported)
            consistent = conv.get("type") == ev["type"] and p_sub is None
        consistent = consistent and rel_err(num(conv.get("U_rel")), ev.get("U_rel")) <= 0.1
        steady_levels = [level for level in ("L0", "L1", "L2", "L3", "L4")
                         if recompute.get(f"re020_{level}", {}).get("status") == "steady"]
        steady_valid = len(steady_levels) >= 3 and "L1" in steady_levels
        grid_real = all(real_run(s1, f"re100_{L}", expected_config(f"re100_{L}", base)) for L in ladder)
        ms = (1.0 if grid_real and steady_valid else 0.0) + (1.0 if consistent else 0.0)
    rep.add("S1.c.mesh_study", ms, 2.0, ">= 3 real mesh levels incl. L1; observed order consistent with the data",
            ladder=ladder)
    dts, dt_checks = 0.0, {}
    if "re100_L1_dthalf" in recompute and "re100_L1" in recompute:
        a_, b_ = recompute["re100_L1_dthalf"], recompute["re100_L1"]
        if a_.get("status") == "stationary" and b_.get("status") == "stationary" and \
                real_run(s1, "re100_L1_dthalf", expected_config("re100_L1_dthalf", base)):
            dts += 1.0
            dt_checks = timestep_results(metrics.get("dt_study"), b_, a_)
            dts += sum(result["passed"] for result in dt_checks.values()) / len(dt_checks)
    rep.add("S1.c.dt_study", dts, 2.0, "fixed-mesh time-step halving performed and reported correctly",
            quantities=dt_checks)
    sp = 0.0
    spans = [n for n in recompute if case_name_parts(n) and (case_name_parts(n)[2] or "").startswith("span")]
    if len(spans) >= 2 and "re020_L1" in recompute:
        base_cd = recompute["re020_L1"]["Cd"]
        ok_norm = all(rel_err(recompute[n]["Cd"], base_cd) <= 1e-6 for n in spans)
        ok_rep = all(rel_err(num(get(cases, n, "Cd")), base_cd) <= 1e-4 for n in spans)
        sp = (1.0 if ok_norm else 0.0) + (1.0 if ok_rep else 0.0)
        if not ok_rep:
            rep.flag("reference_area", "span cases: reported Cd depends on span (A_ref must be D b)")
    rep.add("S1.c.span", sp, 2.0, "span-thickness normalisation test (two spans, coefficients independent of b)")
    return recompute


def analyse_submitted(s1: Path, name: str, cfg: dict, kind: str, mesh_observation: dict) -> dict:
    """Run the evaluator's post-processing on the submitted raw files (in a scratch layout)."""
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="cwb_s1_"))
    try:
        stage_raw(s1, name, tmp)
        case = s1 / "cases" / name
        log = case / "log.icoFoam"
        if not log.is_file():
            raise CandidateDataError("log.icoFoam")
        shutil.copy(log, tmp / "log.icoFoam")
        (tmp / "mesh_check.json").write_text(json.dumps(mesh_observation))
        return analyse(tmp, cfg, kind)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def real_run(s1: Path, name: str, cfg: dict) -> bool:
    """Forces file covers the configured run: time step equals dt, >= 120 t* for unsteady."""
    f = safe_file(s1, f"forces/{name}.dat")
    a = forces_from_file(f) if f else None
    if a is None or len(a) < 10 or not np.all(np.isfinite(a)):
        return False
    d = derived(cfg)
    dt = np.diff(a[:, 0])
    if np.max(np.abs(dt - d["dt"])) > 1e-6 * d["dt"] + 1e-12:
        return False
    return a[-1, 0] / d["t_ref"] >= (120.0 if name.startswith("re100") else 40.0)
