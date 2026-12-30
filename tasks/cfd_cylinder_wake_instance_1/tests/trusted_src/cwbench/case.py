"""Write a complete OpenFOAM-12 icoFoam case from a resolved configuration."""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

from . import foam, mesh
from .config import derived, dump, config_hash


def probe_points(cfg: dict) -> list[tuple[float, float, float]]:
    """Wake probes (x, y) plus surface pressure taps at r = D/2 + 0.001 D, all at z = 0."""
    xc, yc = (float(c) for c in cfg["geometry"]["center"])
    D = float(cfg["physics"]["D"])
    pts = [(float(x), float(y), 0.0) for x, y in cfg["outputs"]["probes"]]
    r_tap = 0.5 * D + 1e-3 * D
    taps = [(xc + r_tap * math.cos(math.radians(a)), yc + r_tap * math.sin(math.radians(a)), 0.0)
            for a in cfg["outputs"]["surface_pressure_angles_deg"]]
    return pts, taps


def kick_table(cfg: dict) -> list[tuple[float, float]] | None:
    run = cfg["run"]
    a = float(run.get("kick_alpha") or 0.0)
    if a == 0.0:
        return None
    d = derived(cfg)
    T = float(run["kick_t_star"]) * d["t_ref"]
    w = a * d["omega_per_alpha"]
    t0 = float(run.get("kick_start_s", 0.0))
    return [(t0, 0.0), (t0 + 0.5 * T, w), (t0 + T, 0.0)]


def u_file(cfg: dict, control: dict | None = None) -> str:
    ph, geo = cfg["physics"], cfg["geometry"]
    names = geo["patches"]
    U = float(ph["U_ref"])
    xc, yc = (float(c) for c in geo["center"])
    run = cfg["run"]
    mod = run.get("inlet_modulation")
    if mod:
        a, f, phi = float(mod["a"]), float(mod["f_hz"]), float(mod["phi_rad"])
        t0 = float(mod.get("t0", 0.0))
        start = t0 - phi / (2.0 * math.pi * f)
        inlet = (f"        type            uniformFixedValue;\n"
                 f"        // U_in(t) = U_ref [1 + a sin(2 pi f (t - t0) + phi)]\n"
                 f"        uniformValue\n        {{\n            type        sine;\n"
                 f"            amplitude   {foam.vec((a * U, 0, 0))};\n"
                 f"            frequency   {foam.fmt(f)};\n"
                 f"            start       {foam.fmt(start)};\n"
                 f"            level       {foam.vec((U, 0, 0))};\n        }}\n"
                 f"        value           uniform {foam.vec((U, 0, 0))};\n")
    else:
        inlet = f"        type            fixedValue;\n        value           uniform {foam.vec((U, 0, 0))};\n"

    table = kick_table(cfg)
    extra = cfg["run"].get("omega_table")  # explicit open-loop table [(t, omega)], tests only
    if extra:
        table = [tuple(map(float, r)) for r in extra]
    rows = " ".join(f"({foam.fmt(t)} {foam.fmt(w)})" for t, w in table) if table else ""
    if uses_cwb_library(cfg, control):
        # same wall condition for spin-up, baseline and controlled runs; omega from the
        # controller (cwbOmega) when the cwbControlInterface function object is active
        cyl = (f"        type            cwbRotatingCylinder;\n"
               f"        origin          {foam.vec((xc, yc, 0))};\n"
               f"        axis            (0 0 1);\n"
               + (f"        omega           table ({rows});\n" if rows else "") +
               f"        value           uniform (0 0 0);\n")
    elif table:
        cyl = (f"        type            rotatingWallVelocity;\n"
               f"        origin          {foam.vec((xc, yc, 0))};\n"
               f"        axis            (0 0 1);\n"
               f"        omega           table ({rows});\n"
               f"        value           uniform (0 0 0);\n")
    else:
        cyl = "        type            noSlip;\n"
    return (foam.header("volVectorField", "U") +
            "dimensions      [0 1 -1 0 0 0 0];\n\n"
            f"internalField   uniform {foam.vec((U, 0, 0))};\n\n"
            "boundaryField\n{\n"
            f"    {names['inlet']}\n    {{\n{inlet}    }}\n"
            f"    {names['outlet']}\n    {{\n        type            zeroGradient;\n    }}\n"
            f"    {names['cylinder']}\n    {{\n{cyl}    }}\n"
            f"    {names['frontBack']}\n    {{\n        type            empty;\n    }}\n}}\n")


def uses_cwb_library(cfg: dict, control: dict | None = None) -> bool:
    return control is not None or cfg["run"].get("cylinder_bc", "stock") == "cwb"


def p_file(cfg: dict) -> str:
    names = cfg["geometry"]["patches"]
    return (foam.header("volScalarField", "p") +
            "// kinematic pressure p/rho [m^2/s^2]\n"
            "dimensions      [0 2 -2 0 0 0 0];\n\ninternalField   uniform 0;\n\n"
            "boundaryField\n{\n"
            f"    {names['inlet']}\n    {{\n        type            zeroGradient;\n    }}\n"
            f"    {names['outlet']}\n    {{\n        type            fixedValue;\n        value           uniform 0;\n    }}\n"
            f"    {names['cylinder']}\n    {{\n        type            zeroGradient;\n    }}\n"
            f"    {names['frontBack']}\n    {{\n        type            empty;\n    }}\n}}\n")


def physical_properties(cfg: dict) -> str:
    nu = derived(cfg)["nu"]
    return (foam.header("dictionary", "physicalProperties") +
            f"// Re = {cfg['physics']['Re']} with U_ref = {cfg['physics']['U_ref']} m/s, D = {cfg['physics']['D']} m\n"
            "viscosityModel  constant;\n\n"
            f"nu              [0 2 -1 0 0 0 0] {foam.fmt(nu)};\n")


def fv_schemes(cfg: dict) -> str:
    n = cfg["numerics"]
    return (foam.header("dictionary", "fvSchemes") +
            f"ddtSchemes\n{{\n    default         {n['ddt']};\n}}\n\n"
            "gradSchemes\n{\n    default         Gauss linear;\n}\n\n"
            f"divSchemes\n{{\n    default         none;\n    div(phi,U)      {n['div_U']};\n}}\n\n"
            f"laplacianSchemes\n{{\n    default         {n['laplacian']};\n}}\n\n"
            "interpolationSchemes\n{\n    default         linear;\n}\n\n"
            "snGradSchemes\n{\n    default         corrected;\n}\n")


def fv_solution(cfg: dict) -> str:
    n = cfg["numerics"]
    ps, us, piso = n["p_solver"], n["U_solver"], n["piso"]
    def literal(value):
        if isinstance(value, list):
            return "(" + " ".join(literal(item) for item in value) + ")"
        return str(value).lower() if isinstance(value, bool) else str(value)
    def options(settings, indent="        "):
        return "".join(f"{indent}{key}\n{indent}{{\n{options(value, indent + '    ')}{indent}}}\n"
                       if isinstance(value, dict) else f"{indent}{key} {literal(value)};\n"
                       for key, value in settings.items())
    pressure = {key: value for key, value in ps.items() if key != "final_tolerance"}
    final = {**pressure, "tolerance": ps["final_tolerance"], "relTol": 0, **n.get("p_final_solver", {})}
    piso = {"pRefCell": 0, "pRefValue": 0, **piso}
    return (foam.header("dictionary", "fvSolution") +
            "solvers\n{\n"
            f"    p\n    {{\n{options(pressure)}    }}\n\n"
            f"    pFinal\n    {{\n{options(final)}    }}\n\n"
            f"    U\n    {{\n{options(us)}    }}\n}}\n\n"
            f"PISO\n{{\n{options(piso, '    ')}}}\n")


def steps_for(t_star: float, cfg: dict) -> int:
    d = derived(cfg)
    return int(round(t_star / d["dt_star"]))


def control_dict(cfg: dict, end_time: float, control: dict | None = None) -> str:
    d = derived(cfg)
    names = cfg["geometry"]["patches"]
    xc, yc = (float(c) for c in cfg["geometry"]["center"])
    rho = float(cfg["physics"]["rho"])
    n_write = max(1, steps_for(float(cfg["outputs"]["write_fields_t_star"]), cfg))
    pts, taps = probe_points(cfg)
    probe_txt = "\n".join("            " + foam.vec(p) for p in pts)
    tap_txt = "\n".join("            " + foam.vec(p) for p in taps)
    fo = f"""
    forces
    {{
        type            forces;
        libs            ("libforces.so");
        patches         ({names['cylinder']});
        rho             rhoInf;
        rhoInf          {foam.fmt(rho)};
        CofR            {foam.vec((xc, yc, 0))};
        writeControl    timeStep;
        writeInterval   1;
        log             false;
    }}

    probes
    {{
        type            probes;
        libs            ("libsampling.so");
        fields          (U p);
        interpolationScheme cellPoint;
        probeLocations
        (
{probe_txt}
        );
        writeControl    timeStep;
        writeInterval   1;
    }}

    surfacePressure
    {{
        type            probes;
        libs            ("libsampling.so");
        fields          (p);
        interpolationScheme cellPoint;
        probeLocations
        (
{tap_txt}
        );
        writeControl    timeStep;
        writeInterval   1;
    }}

    flowIn
    {{
        type            surfaceFieldValue;
        libs            ("libfieldFunctionObjects.so");
        select          patch;
        patch           {names['inlet']};
        operation       sum;
        fields          (phi);
        writeFields     false;
        writeControl    timeStep;
        writeInterval   1;
        log             false;
    }}

    flowOut
    {{
        $flowIn;
        patch           {names['outlet']};
    }}

    wallFlux
    {{
        $flowIn;
        patch           {names['cylinder']};
        operation       sumMag;
    }}
"""
    if control is not None:
        fo += control_fo(cfg, control)
    return (foam.header("dictionary", "controlDict") +
            f"application     icoFoam;\n\n"
            + ('libs            ("libcwbControl.so");\n\n' if uses_cwb_library(cfg, control) else "") +
            f"startFrom       latestTime;\nstartTime       0;\n"
            f"stopAt          endTime;\nendTime         {foam.fmt(end_time)};\n"
            f"deltaT          {foam.fmt(d['dt'])};\n\n"
            f"writeControl    timeStep;\nwriteInterval   {n_write};\npurgeWrite      0;\n"
            f"writeFormat     {cfg['numerics']['write_format']};\n"
            f"writePrecision  {cfg['numerics']['write_precision']};\nwriteCompression off;\n"
            "timeFormat      general;\ntimePrecision   10;\nrunTimeModifiable false;\n\n"
            "functions\n{" + fo + "}\n")


def control_fo(cfg: dict, control: dict) -> str:
    d = derived(cfg)
    names = cfg["geometry"]["patches"]
    xc, yc = (float(c) for c in cfg["geometry"]["center"])
    pts = [(float(x), float(y), 0.0) for x, y in control["probes"]]
    D = float(cfg["physics"]["D"])
    r_tap = 0.5 * D + 1e-3 * D
    taps = [(xc + r_tap * math.cos(math.radians(a)), yc + r_tap * math.sin(math.radians(a)), 0.0)
            for a in control["surface_pressure_angles_deg"]]
    if control.get("mode", "fifo") == "function":
        rows = " ".join(f"({foam.fmt(t)} {foam.fmt(a)})" for t, a in control["alpha_command_table"])
        pipes = f"        mode            function;\n        alphaCommand    table ({rows});"
    else:
        pipes = (f"        mode            fifo;\n        obsPipe         \"{control['obs_pipe']}\";\n"
                 f"        actPipe         \"{control['act_pipe']}\";")
    plist = "\n".join("            " + foam.vec(p) for p in pts)
    tlist = "\n".join("            " + foam.vec(p) for p in taps)
    return f"""
    cwbControl
    {{
        type            cwbControlInterface;
        patch           {names['cylinder']};
        origin          {foam.vec((xc, yc, 0))};
        omegaPerAlpha   {foam.fmt(d['omega_per_alpha'])};
        controlInterval {int(control['interval_steps'])};
        controlStart    {foam.fmt(control['start_time'])};
        rho             {foam.fmt(float(cfg['physics']['rho']))};
{pipes}
        velocityProbes
        (
{plist}
        );
        pressureTaps
        (
{tlist}
        );
    }}
"""


def write_case(cfg: dict, case_dir: str | Path, end_time: float | None = None,
               control: dict | None = None, mesh_only: bool = False) -> Path:
    """Create case directory (mesh dictionaries, fields, controls). Does not run anything."""
    case = Path(case_dir)
    if case.exists():
        shutil.rmtree(case)
    (case / "system").mkdir(parents=True)
    (case / "constant").mkdir()
    (case / "0").mkdir()
    d = derived(cfg)
    if end_time is None:
        end_time = float(cfg["run"]["end_t_star"]) * d["t_ref"]
    foam.write(case / "system" / "blockMeshDict", mesh.block_mesh_dict(cfg))
    foam.write(case / "system" / "controlDict", control_dict(cfg, end_time, control))
    foam.write(case / "system" / "fvSchemes", fv_schemes(cfg))
    foam.write(case / "system" / "fvSolution", fv_solution(cfg))
    foam.write(case / "constant" / "physicalProperties", physical_properties(cfg))
    foam.write(case / "0" / "U", u_file(cfg, control))
    foam.write(case / "0" / "p", p_file(cfg))
    dump(cfg, case / "cwb_config.yaml")
    meta = {"config_hash": config_hash(cfg), "derived": d, "ogrid": mesh.ogrid_parameters(cfg),
            "end_time": end_time}
    (case / "cwb_meta.json").write_text(json.dumps(meta, indent=2))
    (case / "case.foam").touch()
    return case
